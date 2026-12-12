from __future__ import annotations

import ast
import json
import re
import sys
import unittest

from support import PLUGIN_ROOT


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

    def test_orchestrator_assets_are_complete_and_contained(self) -> None:
        self.assertEqual(len(list((PLUGIN_ROOT / "agents").glob("*.md"))), 13)
        self.assertEqual(len(list((PLUGIN_ROOT / "commands").glob("*.md"))), 14)
        self.assertEqual(len(list((PLUGIN_ROOT / "skills").glob("*/SKILL.md"))), 21)
        self.assertEqual(len(list((PLUGIN_ROOT / "protocols").glob("*.md"))), 22)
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

    def test_every_behavioral_markdown_file_uses_the_real_execution_contract(self) -> None:
        paths = [
            *(PLUGIN_ROOT / "agents").glob("*.md"),
            *(PLUGIN_ROOT / "commands").glob("*.md"),
            *(PLUGIN_ROOT / "protocols").glob("*.md"),
            *(PLUGIN_ROOT / "skills").glob("*/SKILL.md"),
        ]
        self.assertEqual(len(paths), 70)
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
        )
        for path in paths:
            text = path.read_text()
            self.assertIn("## Kimi Code execution contract", path.read_text(), path)
            for phrase in forbidden:
                self.assertNotIn(phrase, text, f"{path}: {phrase}")

    def test_all_behavioral_files_have_serial_agent_and_metadata_contracts(self) -> None:
        paths = [
            *(PLUGIN_ROOT / "agents").glob("*.md"),
            *(PLUGIN_ROOT / "commands").glob("*.md"),
            *(PLUGIN_ROOT / "protocols").glob("*.md"),
            *(PLUGIN_ROOT / "skills").glob("*/SKILL.md"),
        ]
        self.assertEqual(len(paths), 70)
        imperative_parallel = (
            "Spawn multiple coders in parallel",
            "Spawn all specialists in parallel",
            "dispatch multiple specialists together in a single response",
            "DEFAULT TO CONCURRENT",
            "invoke concurrently",
            "dispatch concurrently",
            "multiple `Agent` calls in one response",
            "multiple specialists together in a single response",
        )
        legacy_metadata = (
            "metadata-blind",
            "does NOT surface metadata",
            "does not surface metadata",
            "doesn't surface metadata",
            "does not expose metadata",
            ".claude/tasks/",
            "{config_dir}/tasks/",
        )
        for path in paths:
            text = path.read_text()
            self.assertIn("## Kimi Code execution contract", text, path)
            for phrase in imperative_parallel + legacy_metadata:
                self.assertNotIn(phrase, text, f"{path}: {phrase}")
            self.assertNotRegex(text, r"(?i)(spawn|dispatch|invoke|delegate)[^\n]*(?:in parallel|concurrently)")
            self.assertNotRegex(text, r"(?i)(?:read|cat|grep)[^\n]*tasks/.*\.json")
            if re.search(r"\bpact_task_get\(", text):
                self.assertIn("task.metadata", text, path)
        for required in ("agents/pact-orchestrator.md", "skills/pact-agent-teams/SKILL.md", "protocols/pact-completion-authority.md"):
            text = (PLUGIN_ROOT / required).read_text()
            self.assertIn("pact_task_get", text, required)
            self.assertIn("task.metadata", text, required)

    def test_real_schemas_helpers_and_wake_choreography(self) -> None:
        self.assertTrue((PLUGIN_ROOT / "scripts" / "review_scratch.py").is_file())
        self.assertTrue((PLUGIN_ROOT / "hooks" / "shared" / "session_journal.py").is_file())
        orchestrator = (PLUGIN_ROOT / "agents" / "pact-orchestrator.md").read_text()
        bootstrap = (PLUGIN_ROOT / "commands" / "bootstrap.md").read_text()
        peer_review = (PLUGIN_ROOT / "commands" / "peer-review.md").read_text()
        self.assertIn("pact_team_create", bootstrap)
        self.assertNotIn("provisioned automatically", bootstrap)
        self.assertIn("Durable board messages do not natively wake an idled Agent", peer_review)
        self.assertIn("Agent(description=\"Wake reviewer for work\"", peer_review)
        self.assertIn("PACT_BOARD_MEMBER=<bound-member-name>", orchestrator)
        self.assertIn('subagents: "*"', orchestrator)
        for path in [PLUGIN_ROOT / "agents" / "pact-orchestrator.md", *(PLUGIN_ROOT / "commands").glob("*.md")]:
            text = path.read_text()
            self.assertNotIn("taskId", text, path)
            for line in text.splitlines():
                self.assertFalse(line.lstrip().startswith("team_name="), f"{path}: {line}")
                if path.parent.name == "commands":
                    self.assertFalse(line.lstrip().startswith("name="), f"{path}: {line}")

    def test_board_and_serial_review_choreography_is_aligned(self) -> None:
        orchestrator = (PLUGIN_ROOT / "agents" / "pact-orchestrator.md").read_text()
        peer_review = (PLUGIN_ROOT / "commands" / "peer-review.md").read_text()
        for path in [PLUGIN_ROOT / "agents" / "pact-orchestrator.md", *(PLUGIN_ROOT / "commands").glob("*.md")]:
            text = path.read_text()
            for unavailable in ("TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "SendMessage"):
                self.assertNotIn(unavailable, text, path)
        for tool in ("pact_team_create", "pact_member_add", "pact_task_create", "pact_task_update", "pact_message_send", "pact_message_list", "pact_message_ack"):
            self.assertIn(tool, orchestrator)
        self.assertIn("Agent(description=..., prompt=..., resume=", orchestrator)
        self.assertIn("Agent(description=\"Cold re-check\"", peer_review)
        self.assertIn("serially", peer_review)
        self.assertNotIn("general-purpose", peer_review)
        self.assertIn("Agent(description=..., prompt=..., resume=", peer_review)
        self.assertTrue((PLUGIN_ROOT / "fixtures" / "agent-resume.jsonl").is_file())

    def test_serialization_contract_is_documented(self) -> None:
        system = (PLUGIN_ROOT / "SYSTEM.md").read_text()
        readme = (PLUGIN_ROOT / "README.md").read_text()
        self.assertIn("exactly one specialist", system)
        self.assertIn("not parallel identity parity", readme)
        self.assertIn("pact-harness:<command>", system)
        self.assertIn("AgentSwarm", system)


if __name__ == "__main__":
    unittest.main()
