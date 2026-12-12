from __future__ import annotations

import ast
import json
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
        roots = [PLUGIN_ROOT / "pact_kimi", PLUGIN_ROOT / "hooks"]
        for root in roots:
            for path in root.rglob("*.py"):
                tree = ast.parse(path.read_text())
                for node in ast.walk(tree):
                    names = []
                    if isinstance(node, ast.Import):
                        names = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                        names = [node.module]
                    for name in names:
                        self.assertIn(name.split(".")[0], sys.stdlib_module_names | {"pact_kimi", "pact_harness"}, f"{path}: {name}")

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
