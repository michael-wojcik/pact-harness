from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import PLUGIN_ROOT


def behavioral_paths() -> list:
    return [
        *(PLUGIN_ROOT / "agents").glob("*.md"),
        *(PLUGIN_ROOT / "commands").glob("*.md"),
        *(PLUGIN_ROOT / "protocols").glob("*.md"),
        *(PLUGIN_ROOT / "skills").glob("*/SKILL.md"),
        *(path for path in (PLUGIN_ROOT / "skills").glob("*.md") if path.name != "README.md"),
    ]


class ManagedAssetsTest(unittest.TestCase):
    def test_manifest_covers_native_and_bridged_events(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "kimi.plugin.json").read_text())
        self.assertEqual(manifest["name"], "pact-harness")
        events = {hook["event"] for hook in manifest["hooks"]}
        self.assertEqual(
            events,
            {
                "SessionStart",
                "UserPromptSubmit",
                "PreToolUse",
                "PostToolUse",
                "PostToolUseFailure",
                "Stop",
                "SessionEnd",
                "SubagentStart",
                "SubagentStop",
                "PreCompact",
                "PostCompact",
                "TurnStarted",
            },
        )
        self.assertNotIn("TaskCompleted", events)
        self.assertNotIn("TeammateIdle", events)
        for hook in manifest["hooks"]:
            self.assertEqual(hook["command"], "python3 -P -S ./hooks/pact_kimi_hook.py")
            self.assertLessEqual(hook["timeout"], 20)
        self.assertEqual(manifest["mcpServers"]["pact"]["command"], "python3")
        self.assertEqual(manifest["mcpServers"]["pact"]["args"][:2], ["-P", "-S"])
        self.assertEqual(manifest["skills"], "./skills/")
        self.assertEqual(manifest["commands"], "./commands/")

    def test_orchestrator_assets_are_complete_and_contained(self) -> None:
        self.assertEqual(len(list((PLUGIN_ROOT / "agents").glob("*.md"))), 13)
        self.assertEqual(len(list((PLUGIN_ROOT / "commands").glob("*.md"))), 14)
        self.assertEqual(len(list((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))), 21)
        self.assertEqual(len([path for path in (PLUGIN_ROOT / "skills").glob("*.md") if path.name != "README.md"]), 14)
        self.assertEqual(len(list((PLUGIN_ROOT / "protocols").glob("*.md"))), 22)
        self.assertEqual(len(behavioral_paths()), 84)
        for path in PLUGIN_ROOT.rglob("*"):
            self.assertFalse(path.is_symlink(), path)
        manifest_text = (PLUGIN_ROOT / "kimi.plugin.json").read_text()
        self.assertNotIn("/Users/", manifest_text)
        self.assertNotIn(".tower/worktrees", manifest_text)

    def test_host_python_is_stdlib_only(self) -> None:
        paths = list((PLUGIN_ROOT / "pact_kimi").rglob("*.py")) + [PLUGIN_ROOT / "hooks" / "pact_kimi_hook.py"]
        for path in paths:
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                for name in names:
                    self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"pact_kimi", "pact_harness"}, f"{path}: {name}")

    def test_every_behavioral_file_uses_native_execution_contract(self) -> None:
        forbidden = (
            "TaskCreate",
            "TaskUpdate",
            "TaskList",
            "TaskGet",
            "SendMessage",
            "taskId",
            "TeamCreate",
            "TeamDelete",
            "two-call",
            "provisioned automatically",
            "platform-provisioned",
            "platform pre-creates",
            "platform provisions",
            "Agent resume does not work",
            "general-purpose",
            "TeammateIdle",
            "tmux",
            "teammateMode",
            "teammateModes",
            "task-file-mtime",
            "CLAUDE_CODE_TASK_LIST_ID",
            "CLAUDE_PROJECT_DIR",
            "~/.claude/pact-memory",
            "$HOME/.claude/pact-telegram",
            "Claude Code's Task",
            "Claude Code Task",
            "Claude Code's Bash permission",
            "you wake on the inbound",
            "inbound message wakes",
            "message wakes the teammate",
            "wakes the reviewer on",
            "wake-signal pact_message_send",
            "CLAUDE_*",
        )
        for path in behavioral_paths():
            text = path.read_text()
            self.assertIn("## Kimi Code execution contract", text, path)
            self.assertIn("serial", text, path)
            self.assertIn("resume=<agent-id>", text, path)
            self.assertIn("pact_member_add", text, path)
            for phrase in forbidden:
                self.assertNotIn(phrase, text, f"{path}: {phrase}")

    def test_no_parallel_or_overlapping_specialist_variants_survive(self) -> None:
        phrases = (
            "DEFAULT TO CONCURRENT",
            "dispatch multiple specialists together",
            "invoke multiple specialists together",
            "multiple specialists together in a single response",
            "multiple `Agent` calls in one response",
            "multiple `Agent` calls in a single response",
            "at once with clear",
            "cheap to invoke together",
            "Sequential dispatch is only",
            "Sequential requires explicit",
            "unless proven dependent",
            "unless tasks share files",
            "alongside coders",
            "multiple agents are running",
            "still running in serial",
            "Do NOT wait for it here",
            "did NOT block on it",
            "serially (default)",
            "wakes to claim B",
            "three-step acceptance-and-wake",
            "agents self-manage their task status",
            "Preparer completes, updates task to completed",
            "resurrects its stale",
            "resurrects stopped transcripts",
        )
        patterns = (
            r"(?i)(?:spawn|dispatch|invoke|delegate)[^\n]{0,140}(?:in parallel|concurrently|simultaneously|together|in a single response|in one response)",
            r"(?i)(?:in parallel|concurrently|simultaneously)[^\n]{0,100}(?:spawn|dispatch|invoke|delegate)",
            r"(?i)(?:spawn|dispatch|invoke|delegate)[^\n]{0,100}(?:multiple (?:specialists|coders|preparers|reviewers|test engineers)|all (?:specialists|coders))[^\n]{0,60}(?:at once|together)",
        )
        for path in behavioral_paths():
            text = path.read_text()
            for phrase in phrases:
                self.assertNotIn(phrase, text, f"{path}: {phrase}")
            for pattern in patterns:
                self.assertNotRegex(text, pattern, path)
            self.assertNotIn("Agent(resume=", text, path)
            self.assertNotIn("Agent(subagent_type=...)", text, path)

    def test_metadata_contract_is_exact_and_raw_task_stores_are_absent(self) -> None:
        canonical = "pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata"
        forbidden = (
            ".metadata..",
            "returns task.metadata",
            "metadata-blind",
            "does NOT surface metadata",
            "does not surface metadata",
            "doesn't surface metadata",
            "does not expose metadata",
            "do not call pact_task_get",
            "read_task_json",
            ".claude/tasks/",
            "{config_dir}/tasks/",
            "tasks/{team_name}/",
            "tasks/{from}/",
            "inboxes/{your-name}.json",
            "Team config:",
            "raw `cat ... | jq .metadata.handoff`",
            ".task.metadata.'.metadata",
            "pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata)",
            "read the task JSON",
            "task's file",
            "cat` piped to `jq",
            "raw JSON read",
            ".task.metadata.\n",
            ".task.metadata.\"",
        )
        for path in behavioral_paths():
            text = path.read_text()
            for phrase in forbidden:
                self.assertNotIn(phrase, text, f"{path}: {phrase}")
            if "pact_task_get(" in text:
                self.assertIn(canonical, text, path)
            self.assertNotRegex(text, r"(?i)(?:read|cat|grep)[^\n]{0,120}(?:tasks/|task-store|task store)[^\n]{0,80}\.json", path)
            self.assertNotRegex(text, r"\.task\.metadata\.\s*(?:\n|$)", path)
            self.assertNotRegex(text, r"pact_task_update\([^)]*\)\.task\.metadata", path)
        for required in (
            "agents/pact-orchestrator.md",
            "skills/pact-agent-teams/SKILL.md",
            "skills/pact-handoff-harvest/SKILL.md",
            "protocols/pact-completion-authority.md",
            "protocols/pact-state-recovery.md",
            "protocols/pact-protocols.md",
            "protocols/pact-scope-contract.md",
            "protocols/pact-agent-stall.md",
        ):
            self.assertIn(canonical, (PLUGIN_ROOT / required).read_text(), required)

    def test_native_parent_result_resume_and_board_sequence_contract(self) -> None:
        for filename in (
            "agents/pact-orchestrator.md",
            "skills/pact-agent-teams/SKILL.md",
            "protocols/pact-agent-stall.md",
            "protocols/pact-completion-authority.md",
            "protocols/pact-protocols.md",
        ):
            text = (PLUGIN_ROOT / filename).read_text()
            self.assertIn("parent result", text, filename)
            self.assertIn("resume=<persisted-agent-id>", text, filename)
            self.assertIn("update_sequence", text, filename)
            self.assertNotRegex(text, r"(?i)(?:wake|wakes|woken)\s+on\s+(?:the\s+)?inbound", filename)
        completion = (PLUGIN_ROOT / "protocols" / "pact-completion-authority.md").read_text()
        self.assertIn("update → message → same-id resume → parent result", completion)
        self.assertIn("signal and secretary carve-outs", completion)

    def test_managed_plugin_and_board_team_lifecycle(self) -> None:
        forbidden = (
            "CLAUDE_CONFIG_DIR",
            "claude --resume",
            "claude --agent",
            "{config_dir}",
            "teams/{team_name}/config.json",
            "re-provision",
            "reprovision",
            "pact-plugin/",
            "plugins/…",
            "plugin.json[\"version\"]",
            "CLAUDE_PLUGIN_ROOT",
            "CLAUDE_SKILL_DIR",
            "claude mcp",
            "Restart Claude",
            "CLAUDE_PROJECT_DIR/.claude",
            "persists the working directory",
            "cwd persists",
            "working directory between calls",
        )
        for path in behavioral_paths():
            text = path.read_text()
            for phrase in forbidden:
                self.assertNotIn(phrase, text, f"{path}: {phrase}")
        expected = {
            "commands/bootstrap.md": ("pact_team_get", "pact_team_create", "pact_member_add", "plugins/managed/pact-harness", "kimi.plugin.json"),
            "skills/pact-team-registration/SKILL.md": ("pact_team_get", "pact_member_add"),
            "protocols/pact-state-recovery.md": ("pact_team_get", "pact_team_create", "pact_member_add"),
            "commands/wrap-up.md": ("pact_team_get", "pact_member_remove"),
            "commands/pause.md": ("pact_team_get", "pact_member_add", "pact_member_remove"),
            "commands/refresh.md": ("pact_team_get", "pact_member_add", "pact_member_remove"),
        }
        for filename, phrases in expected.items():
            text = (PLUGIN_ROOT / filename).read_text()
            for phrase in phrases:
                self.assertIn(phrase, text, f"{filename}: {phrase}")

    def test_audit_result_requires_lead_acceptance_and_parent_result(self) -> None:
        for filename in (
            "agents/pact-auditor.md",
            "agents/pact-orchestrator.md",
            "commands/orchestrate.md",
            "commands/comPACT.md",
            "protocols/pact-audit.md",
            "protocols/pact-completion-authority.md",
            "protocols/pact-workflows.md",
            "protocols/pact-protocols.md",
        ):
            text = (PLUGIN_ROOT / filename).read_text()
            self.assertIn("audit_summary", text, filename)
            self.assertIn("parent Agent result", text, filename)
            for forbidden in (
                "Self-complete anyway",
                "auditors self-complete",
                "auditor self-completes",
                "auditor marks task completed",
                "they self-complete as documented practice",
                "never hold the workflow waiting for its verdict",
            ):
                self.assertNotIn(forbidden, text, f"{filename}: {forbidden}")
        audit = (PLUGIN_ROOT / "protocols" / "pact-audit.md").read_text()
        self.assertIn("required before TEST", audit)
        self.assertIn("update → message → same-id resume → parent result", audit)

    def test_real_schemas_helpers_and_wake_choreography(self) -> None:
        self.assertTrue((PLUGIN_ROOT / "scripts" / "review_scratch.py").is_file())
        self.assertTrue((PLUGIN_ROOT / "hooks" / "shared" / "session_journal.py").is_file())
        orchestrator = (PLUGIN_ROOT / "agents" / "pact-orchestrator.md").read_text()
        peer_review = (PLUGIN_ROOT / "commands" / "peer-review.md").read_text()
        self.assertIn("Durable board messages do not natively wake an idled Agent", peer_review)
        self.assertIn("Agent(description=\"Cold re-check\"", peer_review)
        self.assertIn("PACT_BOARD_MEMBER=<bound-member-name>", orchestrator)
        self.assertIn('subagents: "*"', orchestrator)
        for tool in ("pact_team_create", "pact_member_add", "pact_task_create", "pact_task_update", "pact_message_send", "pact_message_list", "pact_message_ack"):
            self.assertIn(tool, orchestrator)
        self.assertIn("Agent(description=..., prompt=..., resume=", orchestrator)
        self.assertIn("serially", peer_review)
        self.assertIn("pact_member_remove", peer_review)
        self.assertTrue((PLUGIN_ROOT / "fixtures" / "agent-resume.jsonl").is_file())
        for path in [PLUGIN_ROOT / "agents" / "pact-orchestrator.md", *(PLUGIN_ROOT / "commands").glob("*.md")]:
            text = path.read_text()
            self.assertNotIn("taskId", text, path)
            for line in text.splitlines():
                self.assertFalse(line.lstrip().startswith("team_name="), f"{path}: {line}")
                if path.parent.name == "commands":
                    self.assertFalse(line.lstrip().startswith("name="), f"{path}: {line}")

    def test_serialization_contract_is_documented(self) -> None:
        system = (PLUGIN_ROOT / "SYSTEM.md").read_text()
        readme = (PLUGIN_ROOT / "README.md").read_text()
        self.assertIn("exactly one specialist", system)
        self.assertIn("not parallel identity parity", readme)
        self.assertIn("pact-harness:<command>", system)
        self.assertIn("AgentSwarm", system)

    def test_review_scratch_script_is_byte_identical_to_vendored_upstream(self) -> None:
        vendor_script = PLUGIN_ROOT.parents[1] / "vendor" / "pact-plugin" / "pact-plugin" / "scripts" / "review_scratch.py"
        kimi_script = PLUGIN_ROOT / "scripts" / "review_scratch.py"
        self.assertTrue(vendor_script.is_file(), vendor_script)
        self.assertTrue(kimi_script.is_file(), kimi_script)
        self.assertEqual(kimi_script.read_bytes(), vendor_script.read_bytes())

    def test_v4912_review_scratch_and_kimi_safe_updates_present(self) -> None:
        for command in ("pause", "refresh", "peer-review", "wrap-up"):
            for directory in ("commands", "skills"):
                text = (PLUGIN_ROOT / directory / f"{command}.md").read_text()
                self.assertIn("8 lowercase hex characters", text, f"{directory}/{command}.md")
                self.assertIn("session-e", text, f"{directory}/{command}.md")
                self.assertIn("^[0-9a-f]{8}$", text, f"{directory}/{command}.md")
                self.assertNotIn(
                    "when the team name carries no `session-` prefix",
                    text,
                    f"{directory}/{command}.md",
                )

        for command in ("pause", "refresh"):
            text = (PLUGIN_ROOT / "commands" / f"{command}.md").read_text()
            self.assertIn("shell timeout of at least 10 minutes", text, command)
            self.assertIn("another review-scratch command is working in root", text, command)
            self.assertIn("PACT_REVIEW_ORPHAN_HOURS", text, command)
            self.assertIn("kept=", text, command)

        wrap_up = (PLUGIN_ROOT / "commands" / "wrap-up.md").read_text()
        self.assertIn("--keep 99", wrap_up)
        self.assertIn('review_scratch.py" sweep', wrap_up)
        self.assertIn("sync_status", wrap_up)
        self.assertIn("Deactivate it LAST", wrap_up)
        self.assertIn("BEFORE deactivation below", wrap_up)
        self.assertIn("The secretary is already inactive in `pact_team_get`:", wrap_up)

        peer_review = (PLUGIN_ROOT / "commands" / "peer-review.md").read_text()
        for phrase in (
            "Dispatch: running the sweep",
            "Dispatch: re-run limits",
            "Review scratch: round recreated",
            "Never set the sticky bit on {scratch_dir} itself",
        ):
            self.assertIn(phrase, peer_review)
        self.assertNotIn("run_in_background", peer_review)

        secretary = (PLUGIN_ROOT / "agents" / "pact-secretary.md").read_text()
        self.assertIn("Do not run this in the turn that delivers the briefing", secretary)
        self.assertIn("report its `sync_status` to the team-lead", secretary)
        self.assertNotIn("If your Task tools are still missing", secretary)

        compact = (PLUGIN_ROOT / "commands" / "comPACT.md").read_text()
        for phrase in (
            "Serial-audit coverage check",
            "audit_summary_authored",
            "before dispatching TEST",
            "parent Agent result",
        ):
            self.assertIn(phrase, compact)
        self.assertNotIn("run_in_background", compact)
        self.assertNotIn("Concurrent-audit", compact)

        for protocol_rel in ("protocols/pact-audit.md", "protocols/pact-protocols.md"):
            audit = (PLUGIN_ROOT / protocol_rel).read_text()
            for phrase in (
                "before you close a comPACT in which coders worked and their work was committed",
                "Auditor skipped",
                "audit_summary_authored",
            ):
                self.assertIn(phrase, audit, f"{protocol_rel}: {phrase}")

        for auditor_rel in (
            "agents/pact-auditor.md",
            "protocols/pact-audit.md",
            "protocols/pact-protocols.md",
        ):
            text = (PLUGIN_ROOT / auditor_rel).read_text()
            self.assertNotIn("poll `git status --porcelain`", text, auditor_rel)
            for phrase in ("intentional_wait", "awaiting_coder_output", "return control immediately"):
                self.assertIn(phrase, text, f"{auditor_rel}: {phrase}")

        for directory in ("commands", "skills"):
            orch = (PLUGIN_ROOT / directory / "orchestrate.md").read_text()
            self.assertIn(
                "before dispatching TEST (unless you output the **Auditor skipped** line and its reason is still valid)",
                orch,
                f"{directory}/orchestrate.md",
            )

    def test_review_scratch_cli_help_and_sweep_dry_run_smoke(self) -> None:
        script = PLUGIN_ROOT / "scripts" / "review_scratch.py"
        env = {
            key: val
            for key, val in os.environ.items()
            if not key.startswith(("PACT_", "CLAUDE_", "DSH_", "ANTIGRAVITY_"))
        }
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        help_res = subprocess.run(
            [sys.executable, str(script), "--help"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        for subcommand in ("begin", "end", "prune", "sweep"):
            self.assertIn(subcommand, help_res.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "parent"
            parent.mkdir(mode=0o700)
            parent.chmod(0o700)
            sweep_res = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "sweep",
                    "--dry-run",
                    "--session",
                    "3f2a9c1e",
                    "--parent",
                    str(parent),
                ],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(sweep_res.returncode, 0, sweep_res.stderr)
            self.assertEqual(
                json.loads(sweep_res.stdout.strip()),
                {"swept": [], "skipped": [], "failed": [], "dry_run": True},
            )


if __name__ == "__main__":
    unittest.main()
