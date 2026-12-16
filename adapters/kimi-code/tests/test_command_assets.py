from __future__ import annotations

import re
import unittest

from support import PLUGIN_ROOT


COMMANDS = {
    "bootstrap",
    "comPACT",
    "imPACT",
    "next",
    "orchestrate",
    "pause",
    "peer-review",
    "pin-memory",
    "plan-mode",
    "prune-memory",
    "rePACT",
    "refresh",
    "telegram-setup",
    "wrap-up",
}


def bare_invocation_pattern(names: set[str]) -> str:
    alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    return rf"`/(?:{alternatives})(?:\s+[^`\n]*)?`" + rf"|(?i:invokes?|run|use|via|select)\s+/(?:{alternatives})(?![\w/-])"


def frontmatter_and_body(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        raise AssertionError("missing frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise AssertionError("unclosed frontmatter")
    fields = {}
    for line in text[4:end].splitlines():
        if line and not line[0].isspace() and ":" in line:
            key, value = line.split(":", 1)
            fields[key] = value.strip()
    return fields, text[end + 5 :]


class CommandAsSkillAssetsTest(unittest.TestCase):
    def test_every_command_has_a_flat_skill_with_the_same_prompt(self) -> None:
        command_paths = {path.stem: path for path in (PLUGIN_ROOT / "commands").glob("*.md")}
        skill_paths = {path.stem: path for path in (PLUGIN_ROOT / "skills").glob("*.md") if path.name != "README.md"}
        self.assertEqual(set(command_paths), COMMANDS)
        self.assertEqual(set(skill_paths), COMMANDS)
        for name in sorted(COMMANDS):
            command_fields, command_body = frontmatter_and_body(command_paths[name].read_text())
            skill_fields, skill_body = frontmatter_and_body(skill_paths[name].read_text())
            self.assertEqual(skill_fields.get("name"), name, name)
            self.assertEqual(skill_fields.get("description"), command_fields.get("description"), name)
            if "argument-hint" in skill_fields:
                self.assertRegex(skill_fields["argument-hint"], r'^".*"$', name)
            self.assertEqual(skill_body, command_body, name)
            self.assertIn("## Kimi Code execution contract", skill_body, name)

    def test_command_skills_are_self_contained(self) -> None:
        for name in sorted(COMMANDS):
            text = (PLUGIN_ROOT / "skills" / f"{name}.md").read_text()
            self.assertNotIn(f"Read(file_path=\"../commands/{name}.md\")", text, name)
            self.assertNotIn(f"read `{{plugin_root}}/commands/{name}.md`", text, name)
            self.assertNotIn(f"Read `{{plugin_root}}/commands/{name}.md`", text, name)
            self.assertNotRegex(text, rf"(?i)(?:fallback|instead)[^\n]{{0,80}}commands/{re.escape(name)}\.md", name)

    def test_every_command_skill_reference_resolves(self) -> None:
        ordinary_skills = {path.parent.name for path in (PLUGIN_ROOT / "skills").glob("*/SKILL.md")}
        valid = COMMANDS | ordinary_skills
        paths = [
            *(PLUGIN_ROOT / "agents").glob("*.md"),
            *(PLUGIN_ROOT / "commands").glob("*.md"),
            *(PLUGIN_ROOT / "protocols").glob("*.md"),
            *(PLUGIN_ROOT / "skills").glob("*/SKILL.md"),
            *(PLUGIN_ROOT / "skills").glob("*.md"),
        ]
        seen = set()
        for path in paths:
            text = path.read_text()
            self.assertNotRegex(text, r"Skill\([^\n]*PACT:", path)
            for match in re.finditer(r"pact-harness:([A-Za-z0-9_-]+)", text):
                target = match.group(1)
                self.assertIn(target, valid, f"{path}: {target}")
                seen.add(target)
        for required in ("bootstrap", "orchestrate", "comPACT", "peer-review", "pact-team-registration"):
            self.assertIn(required, seen, required)

    def test_no_slash_or_legacy_command_namespace_survives(self) -> None:
        paths = [
            *(PLUGIN_ROOT / "agents").glob("*.md"),
            *(PLUGIN_ROOT / "commands").glob("*.md"),
            *(PLUGIN_ROOT / "protocols").glob("*.md"),
            *(PLUGIN_ROOT / "skills").glob("*/SKILL.md"),
            *(path for path in (PLUGIN_ROOT / "skills").glob("*.md") if path.name != "README.md"),
        ]
        managed_slash = r"/\s*pact-harness\s*:\s*(?:<name>|[A-Za-z0-9_-]+)"
        legacy_namespace = r"(?:/\s*)?(?<![A-Za-z])PACT\s*:\s*(?:<name>|[A-Za-z0-9_-]+)"
        for variant in (
            "/pact-harness:wrap-up",
            "/ pact-harness: wrap-up",
            "/pact-harness : <name>",
            "/PACT:wrap-up",
            "/ PACT: wrap-up",
            "PACT:<name>",
            "PACT : wrap-up",
        ):
            pattern = legacy_namespace if "PACT" in variant else managed_slash
            self.assertRegex(variant, pattern, variant)
        for path in paths:
            text = path.read_text()
            self.assertNotRegex(text, managed_slash, path)
            self.assertNotRegex(text, legacy_namespace, path)

    def test_no_bare_command_or_skill_invocations_survive(self) -> None:
        ordinary_skills = {path.parent.name for path in (PLUGIN_ROOT / "skills").glob("*/SKILL.md")}
        command_pattern = bare_invocation_pattern(COMMANDS)
        skill_pattern = bare_invocation_pattern(ordinary_skills)
        for variant, pattern in (
            ("`/rePACT`", command_pattern),
            ("User invokes /rePACT explicitly", command_pattern),
            ("use /wrap-up", command_pattern),
            ("`/pact-memory <command> \"<args>\"`", skill_pattern),
            ("When invoked via /pact-memory <command>", skill_pattern),
        ):
            self.assertRegex(variant, pattern, variant)
        for allowed in (
            'Skill("pact-harness:rePACT")',
            'Skill("pact-harness:pact-memory")',
            'python3 "{plugin_root}/skills/pact-memory/scripts/cli.py" status',
            'Read "{plugin_root}/commands/rePACT.md"',
            '{"notes": "exposes /login, /refresh, /validate endpoints"}',
            "Run /compact now, then Skill('pact-harness:bootstrap')",
        ):
            self.assertNotRegex(allowed, command_pattern, allowed)
            self.assertNotRegex(allowed, skill_pattern, allowed)
        paths = [path for directory in ("agents", "commands", "skills", "protocols") for path in (PLUGIN_ROOT / directory).rglob("*.md")]
        for path in paths:
            text = path.read_text()
            self.assertNotRegex(text, command_pattern, path)
            self.assertNotRegex(text, skill_pattern, path)
        for filename in ("protocols/pact-scope-detection.md", "protocols/pact-protocols.md"):
            text = (PLUGIN_ROOT / filename).read_text()
            self.assertIn('Skill("pact-harness:rePACT")` with the sub-task description', text, filename)
        memory = (PLUGIN_ROOT / "skills" / "pact-memory" / "SKILL.md").read_text()
        self.assertIn('Skill("pact-harness:pact-memory")` with `<command> "<args>"` as its argument', memory)

    def test_agent_workflow_and_worktree_invocations_use_skill_form(self) -> None:
        required = {
            "agents/pact-orchestrator.md": ("orchestrate", "comPACT", "worktree-setup", "pin-memory", "wrap-up"),
            "commands/orchestrate.md": ("comPACT", "worktree-setup", "worktree-cleanup", "peer-review"),
            "commands/comPACT.md": ("worktree-setup", "peer-review", "pause", "imPACT"),
            "commands/imPACT.md": ("rePACT",),
            "commands/peer-review.md": ("comPACT", "orchestrate", "imPACT"),
            "commands/rePACT.md": ("orchestrate", "comPACT"),
            "protocols/pact-workflows.md": ("worktree-setup", "peer-review", "pause", "imPACT", "rePACT"),
            "protocols/pact-variety.md": ("comPACT", "orchestrate", "plan-mode", "rePACT", "wrap-up"),
            "protocols/pact-scope-detection.md": ("rePACT",),
            "protocols/pact-s1-autonomy.md": ("rePACT",),
            "protocols/pact-scope-phases.md": ("worktree-setup", "worktree-cleanup"),
            "protocols/pact-protocols.md": ("worktree-setup", "worktree-cleanup", "peer-review", "pause", "imPACT", "rePACT"),
            "skills/pact-testing-strategies/SKILL.md": ("pact-memory",),
        }
        for filename, names in required.items():
            text = (PLUGIN_ROOT / filename).read_text()
            for name in names:
                self.assertIn(f'Skill("pact-harness:{name}")', text, f"{filename}: {name}")
        for path in [PLUGIN_ROOT / "agents" / "pact-orchestrator.md", *(PLUGIN_ROOT / "commands").glob("*.md")]:
            self.assertNotRegex(path.read_text(), r"(?i)(?:invoke|hand off to|execute)\s+`/pact-harness:", path)

    def test_telegram_setup_never_exposes_secrets_in_tool_commands(self) -> None:
        command = (PLUGIN_ROOT / "commands" / "telegram-setup.md").read_text()
        wrapper = (PLUGIN_ROOT / "skills" / "telegram-setup.md").read_text()
        _, command_body = frontmatter_and_body(command)
        _, wrapper_body = frontmatter_and_body(wrapper)
        self.assertEqual(wrapper_body, command_body)
        for line in command_body.splitlines():
            if line.lstrip().startswith("curl "):
                self.assertIn("--config", line, line)
                self.assertNotRegex(line, r"(?i)(token|api\.telegram\.org/bot)", line)
        for forbidden in (
            "bot${",
            "bot$",
            "${TOKEN}",
            "$TOKEN",
            "paste the **bot token** here",
            "claude mcp",
            "Restart Claude",
            "CLAUDE_PLUGIN_ROOT",
        ):
            self.assertNotIn(forbidden, command_body, forbidden)
        self.assertIn("the user creates every secret-bearing file locally", command_body)
        self.assertIn("mode `600`", command_body)
        self.assertIn("/plugins reload", command_body)
        self.assertIn("separately installed and configured external `pact-telegram` MCP server", command_body)
        self.assertIn("declares only the `pact` MCP server", command_body)
        self.assertIn("UNSUPPORTED: Telegram MCP tools are not available in this Kimi Code installation", command_body)
        self.assertIn("If the server or any required tool is absent", command_body)
        self.assertIn("${KIMI_CODE_HOME:-$HOME/.kimi}/pact-telegram", command_body)
        for tool in ("telegram_notify", "telegram_ask", "telegram_check_replies", "telegram_status"):
            self.assertIn(tool, command_body)

    def test_agent_invocations_use_namespaced_skill_form(self) -> None:
        orchestrator = (PLUGIN_ROOT / "agents" / "pact-orchestrator.md").read_text()
        self.assertIn('Skill("pact-harness:bootstrap")', orchestrator)
        for path in [
            PLUGIN_ROOT / "agents" / "pact-orchestrator.md",
            *(PLUGIN_ROOT / "commands").glob("*.md"),
        ]:
            text = path.read_text()
            for match in re.finditer(r"Skill\(\\?\"pact-harness:([A-Za-z0-9_-]+)\\?\"\)", text):
                self.assertIn(match.group(1), COMMANDS | {p.parent.name for p in (PLUGIN_ROOT / "skills").glob("*/SKILL.md")}, path)
            for line in text.splitlines():
                stripped = line.lstrip()
                self.assertFalse(stripped.startswith("name=") or stripped.startswith("team_name="), f"{path}: {line}")


if __name__ == "__main__":
    unittest.main()
