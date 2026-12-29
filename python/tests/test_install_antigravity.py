"""Antigravity native plugin installer, CLI wiring, doctor activation, and shim E2E tests."""

from __future__ import annotations

import ast
import io
import json
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import __version__, cli, paths
from pact_harness.install import (
    AntigravityInstallError,
    install_antigravity,
    resolve_antigravity_home,
    resolve_plugin_target,
    uninstall_antigravity,
)
from pact_harness.install.antigravity import (
    CONFIG_NAME,
    MANIFEST_NAME,
    MAX_RULE_BYTES,
    MAX_SKILL_BODY_BYTES,
    PLUGIN_NAME,
    SCHEMA_VERSION,
    _known_gate_ids,
    _render_hook_shim,
    _render_hooks_json,
    _tools_for_persona,
    _validate_known_enforce_gates,
    _validate_safe_entry_name,
    preflight_install_destination,
)
from pact_harness.playbook.compile import split_frontmatter
from pact_harness.playbook.model import Command, Persona


def pin_plugin_root() -> Path:
    root = paths.find_harness_root()
    assert root is not None, "must run inside the harness checkout"
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    assert candidate is not None and candidate.is_dir(), "vendored submodule must be checked out"
    return candidate


_ISOLATED_ENV_PREFIXES: tuple[str, ...] = (
    "AGY_",
    "ANTIGRAVITY_",
    "DSH_",
    "CLAUDE_",
    "KIMI_",
    "PACT_",
)
_PRESERVED_ENV_VARS: frozenset[str] = frozenset({"PACT_GH"})


def _strip_host_adapter_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strip host adapter env vars while preserving conftest.py's PACT_GH mock."""
    for key in list(os.environ):
        if key in _PRESERVED_ENV_VARS:
            continue
        if any(key.startswith(prefix) for prefix in _ISOLATED_ENV_PREFIXES):
            monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _isolate_home_autouse(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """F-22: isolate every test in this module from host HOME/PACT_HOME/adapter env."""
    home = tmp_path / "autouse-home"
    state = tmp_path / "autouse-state"
    home.mkdir(parents=True, exist_ok=True)
    _strip_host_adapter_env(monkeypatch)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")


def _isolate_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    state = tmp_path / "state"
    home.mkdir(parents=True, exist_ok=True)
    _strip_host_adapter_env(monkeypatch)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("PACT_ANTIGRAVITY_WARM", "0")
    return home, state


def _run_shim(
    hook_script: Path,
    payload: dict,
    *,
    cwd: Path,
    state_root: Path,
    use_interpreter: bool = False,
    argv_override: list[str] | None = None,
    extra_env: dict[str, str] | None = None,
) -> tuple[int, dict, str]:
    """Run the installed scripts/pact-hook.py with NO PYTHONPATH in env unless supplied."""
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PACT_HOME"] = str(state_root)
    env.setdefault("PACT_ANTIGRAVITY_WARM", "0")
    if extra_env:
        env.update(extra_env)
    if argv_override is not None:
        argv = argv_override
    elif use_interpreter:
        argv = [sys.executable, "-P", str(hook_script)]
    else:
        argv = [str(hook_script)]
    completed = subprocess.run(
        argv,
        input=json.dumps(payload).encode("utf-8"),
        capture_output=True,
        cwd=str(cwd),
        env=env,
        timeout=60,
        check=False,
    )
    stderr_text = completed.stderr.decode("utf-8", errors="replace")
    stdout_text = completed.stdout.decode("utf-8", errors="replace").strip()
    assert stdout_text, f"empty stdout (rc={completed.returncode}, stderr={stderr_text!r})"
    parsed = json.loads(stdout_text)
    assert isinstance(parsed, dict), f"expected JSON object, got {parsed!r}"
    return completed.returncode, parsed, stderr_text


def _make_broken_pact_harness_src(base_dir: Path, name: str = "broken-src") -> Path:
    """Create a shadowing ``pact_harness`` package that deterministically raises ImportError.

    Ensures broken-import stdlib shim tests ALWAYS execute the fallback path even
    when ``pact_harness`` is installed in ``site-packages`` (R42-C-S3).
    """
    broken_pkg_root = base_dir / name
    pkg_dir = broken_pkg_root / "pact_harness"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    return broken_pkg_root


def _assert_broken_pact_harness_shadows(broken_env: dict[str, str]) -> None:
    """Prove ``broken_env`` deterministically shadows ``pact_harness`` under ``python -P``."""
    probe = subprocess.run(
        [sys.executable, "-P", "-c", "import pact_harness.adapters.antigravity_bridge"],
        capture_output=True,
        text=True,
        env=broken_env,
        timeout=10,
    )
    assert probe.returncode != 0, f"broken_env failed to shadow pact_harness: {probe.stdout}"
    assert "simulated broken pact_harness" in probe.stderr, probe.stderr


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------


def test_resolve_antigravity_home_defaults_and_env_override(tmp_path: Path) -> None:
    home = tmp_path / "user"
    assert resolve_antigravity_home(env={}, home=home) == home / ".gemini" / "config"
    assert (
        resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": str(tmp_path / "custom")}, home=home)
        == tmp_path / "custom"
    )
    assert resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "~"}, home=home) == home
    assert (
        resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "~/agy-cfg"}, home=home)
        == home / "agy-cfg"
    )


def test_resolve_plugin_target_scopes_and_rejection(tmp_path: Path) -> None:
    home = tmp_path / "user"
    assert (
        resolve_plugin_target(scope="global", env={}, home=home)
        == home / ".gemini" / "config" / "plugins" / PLUGIN_NAME
    )
    assert (
        resolve_plugin_target(scope="global", antigravity_home=tmp_path / "agy")
        == tmp_path / "agy" / "plugins" / PLUGIN_NAME
    )
    assert (
        resolve_plugin_target(scope="workspace", target=tmp_path / "repo")
        == tmp_path / "repo" / ".agents" / "plugins" / PLUGIN_NAME
    )
    with pytest.raises(AntigravityInstallError, match="scope must be"):
        resolve_plugin_target(scope="invalid")


# ---------------------------------------------------------------------------
# Full plugin layout & schema verification
# ---------------------------------------------------------------------------


def test_global_install_creates_complete_valid_plugin_tree(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-home"
    result = install_antigravity(source, scope="global", antigravity_home=agy_home)

    plugin_dir = agy_home / "plugins" / PLUGIN_NAME
    assert result.scope == "global"
    assert result.plugin_dir == plugin_dir
    assert result.mode == "shadow"
    assert result.enforce_gates == ("git_commit_check",)
    assert result.default_role == "unknown"
    assert len(result.agents) == 13
    assert len(result.command_skills) == 13
    assert len(result.vendored_skills) == 21
    assert result.skipped_skills == ()
    assert not any(note.startswith("playbook warning:") for note in result.notes), result.notes

    # 1) plugin.json (F-17: schema-clean, no unknown $schema/license/keywords)
    plugin_json = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    assert "$schema" not in plugin_json
    assert "license" not in plugin_json
    assert "keywords" not in plugin_json
    assert plugin_json["name"] == "pact"
    assert plugin_json["displayName"] == "PACT"
    assert plugin_json["version"] == __version__
    assert plugin_json["author"] == {"name": "PACT"}
    assert plugin_json["homepage"] == "https://github.com/michael-wojcik/pact-harness"
    assert plugin_json["repository"] == "https://github.com/michael-wojcik/pact-harness"
    assert plugin_json["suggestedPrompts"] == [
        "/pact-bootstrap",
        "/pact-orchestrate <describe feature or bug>",
        "/pact-next",
    ]

    # 2) hooks.json strictly at plugin root, NOT hooks/hooks.json; all 6 events using relative ./scripts/pact-hook.py
    assert (plugin_dir / "hooks.json").is_file()
    assert not (plugin_dir / "hooks" / "hooks.json").exists()
    hooks_raw = (plugin_dir / "hooks.json").read_text(encoding="utf-8")
    assert "$PLUGIN_ROOT" not in hooks_raw
    hooks_doc = json.loads(hooks_raw)
    assert list(hooks_doc.keys()) == ["pact-harness"]
    spec = hooks_doc["pact-harness"]
    shim = plugin_dir / "scripts" / "pact-hook.py"
    expected_base = f"{shlex.quote(sys.executable)} -P ./scripts/pact-hook.py"
    assert set(spec.keys()) == {
        "SessionStart",
        "PreInvocation",
        "PostInvocation",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    }

    # Flat events: SessionStart, PreInvocation, PostInvocation, Stop
    for flat_event in ("SessionStart", "PreInvocation", "PostInvocation", "Stop"):
        handlers = spec[flat_event]
        assert isinstance(handlers, list) and len(handlers) == 1
        assert handlers[0] == {
            "type": "command",
            "command": f"{expected_base} --event {flat_event}",
            "timeout": 30,
        }
        assert "matcher" not in handlers[0]
        assert "hooks" not in handlers[0]

    # Grouped events: PreToolUse (60s), PostToolUse (30s)
    for grouped_event, expected_timeout in (("PreToolUse", 60), ("PostToolUse", 30)):
        groups = spec[grouped_event]
        assert isinstance(groups, list) and len(groups) == 1
        assert groups[0]["matcher"] == "*"
        assert groups[0]["hooks"] == [
            {
                "type": "command",
                "command": f"{expected_base} --event {grouped_event}",
                "timeout": expected_timeout,
            }
        ]

    # 3) scripts/pact-hook.py executable, pure-stdlib fail-closed wrapper (F-02)
    assert shim.is_file()
    assert bool(shim.stat().st_mode & stat.S_IXUSR)
    shim_text = shim.read_text(encoding="utf-8")
    assert "pact-config.json" in shim_text
    assert "_stdlib_pretooluse_enforced" in shim_text
    assert "run_cli_hook" in shim_text
    assert "python/src" in shim_text
    assert "from pact_harness" not in shim_text.split("def main()", 1)[0]

    # 4) pact-config.json
    config = json.loads((plugin_dir / CONFIG_NAME).read_text(encoding="utf-8"))
    assert config["schemaVersion"] == SCHEMA_VERSION
    assert config["mode"] == "shadow"
    assert config["enforceGates"] == ["git_commit_check"]
    assert config["gates"] == {}
    assert config["defaultRole"] == "unknown"
    assert config["pluginRoot"] == str(source.resolve())
    assert config["python"] == sys.executable
    assert "stateRoot" not in config

    # 5) mcp_config.json (R02-BLK-01 + F-07 + F-31)
    mcp = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    pact_mcp = mcp["mcpServers"]["pact"]
    assert pact_mcp["command"] == sys.executable
    assert "${PLUGIN_ROOT}" not in pact_mcp["command"]
    assert pact_mcp["args"] == [
        "-P",
        "-m",
        "pact_harness",
        "mcp",
        "serve",
        "--adapter",
        "antigravity",
        "--plugin-root",
        str(source.resolve()),
    ]
    assert pact_mcp["env"]["ANTIGRAVITY_PLUGIN_ROOT"] == "${PLUGIN_ROOT}"
    assert "PYTHONPATH" in pact_mcp["env"]
    assert "PACT_HOME" not in pact_mcp["env"]
    assert "CLAUDE_CONFIG_DIR" not in pact_mcp["env"]

    # 6) rules/AGENTS.md: plain Markdown, NO YAML frontmatter, <= 24,000 bytes, dynamic counts & F-18/F-31
    rules_path = plugin_dir / "rules" / "AGENTS.md"
    rules_text = rules_path.read_text(encoding="utf-8")
    assert not rules_text.startswith("---"), "rules/AGENTS.md must not have YAML frontmatter"
    assert len(rules_text.encode("utf-8")) <= MAX_RULE_BYTES
    for required_token in (
        "Tier T2",
        "shadow",
        "git_commit_check",
        "run_command",
        "edit_file",
        "write_file",
        "read_file",
        "search_web",
        "invoke_subagent",
        "define_subagent",
        "send_message",
        "ask_question",
        "call_mcp_tool",
        "agy --agent pact-orchestrator",
        "/pact-bootstrap",
        "PostInvocation",
        "PostToolUse",
        "rootConversationId",
        "inheritMcp: false",
        "13 agents",
        "34 skills",
        "ANTIGRAVITY_CONFIG_DIR",
        "CLAUDE_CONFIG_DIR",
        "pact_team_*",
        "pact_task_*",
        "pact_message_*",
        "24,000-byte",
        "static capability applicability: 21 run / 8 disable across 29 vendored hook modules; 20 distinct runtime-reachable modules across 25 of 35 registrations, 10 declared unsupported",
        "10 declared unsupported",
    ):
        assert required_token in rules_text, f"missing {required_token!r} in rules/AGENTS.md"
    for stale_tool in (
        "find_by_name",
        "grep_search",
        "lookup_skill",
        "view_file",
        "replace_file_content",
        "write_to_file",
        "send_command_input",
        "read_url_content",
    ):
        assert stale_tool not in rules_text, f"stale legacy tool {stale_tool!r} in rules/AGENTS.md"

    # 6b) Bundled protocols/ and reference/ (real files, zero symlinks, F-07)
    protocols_dir = plugin_dir / "protocols"
    reference_dir = plugin_dir / "reference"
    assert (protocols_dir / "pact-variety.md").is_file()
    assert (reference_dir / "unattended-runs.md").is_file()
    assert [p for p in protocols_dir.rglob("*") if p.is_symlink()] == []
    assert [p for p in reference_dir.rglob("*") if p.is_symlink()] == []

    # 7) agents/*.md: all 13 personas with valid YAML frontmatter, NO commandExecutionPolicy,
    #    least-privilege role-scoped tools, inheritMcp: false on read-only reviewers (F-19),
    #    and relative bundled protocol/skill links (F-07)
    agent_files = sorted((plugin_dir / "agents").glob("*.md"))
    assert len(agent_files) == 13
    read_only_roles = {"pact-auditor", "pact-security-engineer"}
    for agent_file in agent_files:
        content = agent_file.read_text(encoding="utf-8")
        assert content.startswith("---\n"), f"{agent_file.name} missing frontmatter start"
        assert "\n---\n" in content[4:], f"{agent_file.name} missing frontmatter end"
        assert "commandExecutionPolicy" not in content, (
            f"{agent_file.name} must omit commandExecutionPolicy (BLK-09)"
        )
        assert str(source.resolve()) not in content, (
            f"{agent_file.name} leaked machine-local plugin root path"
        )
        front, body = split_frontmatter(content)
        assert front["name"] == agent_file.stem
        assert str(front.get("description", "")).strip()
        assert front["model"] == "inherit"
        assert "commandExecutionPolicy" not in front
        assert front["inheritCustomizations"] == "true"
        tools = front.get("tools")
        assert isinstance(tools, list) and tools, f"{agent_file.name} missing explicit tools list"
        assert body.strip()
        if agent_file.stem == "pact-orchestrator":
            assert front["mainAgent"] == "true"
            assert front["subagent"] == "false"
            assert front["inheritMcp"] == "true"
            assert "agy --agent pact-orchestrator" in str(front["description"])
            assert "claude --agent PACT:pact-orchestrator" not in str(front["description"])
            assert "protocols/" in body
            assert set(tools) == {
                "read_file",
                "write_file",
                "edit_file",
                "run_command",
                "manage_task",
                "search_web",
                "invoke_subagent",
                "define_subagent",
                "send_message",
                "ask_question",
            }
            assert "manage_subagents" not in tools
            assert "schedule" not in tools
            assert "Antigravity" in body[:1500] or "Platform notes" in body[:1500]
            assert "references/full-skill.md" in body
        elif agent_file.stem in read_only_roles:
            assert front["mainAgent"] == "false"
            assert front["subagent"] == "true"
            assert front["inheritMcp"] == "false"
            assert set(tools) == {"read_file", "search_web", "send_message", "ask_question"}
            assert not (set(tools) & {"write_file", "edit_file", "run_command", "manage_task"})
        else:
            assert front["mainAgent"] == "false"
            assert front["subagent"] == "true"
            assert front["inheritMcp"] == "true"
            assert set(tools) == {
                "read_file",
                "write_file",
                "edit_file",
                "run_command",
                "manage_task",
                "search_web",
                "send_message",
                "ask_question",
            }

    # 8) skills/: F-01 zero symlinks anywhere under skills/; 34 real copied/compiled skill dirs;
    #    every SKILL.md body <= MAX_SKILL_BODY_BYTES (24,000 bytes)
    skills_dir = plugin_dir / "skills"
    all_symlinks = [p for p in skills_dir.rglob("*") if p.is_symlink()]
    assert all_symlinks == [], f"unexpected symlinks under skills/: {all_symlinks}"
    real_dirs = [p for p in skills_dir.iterdir() if p.is_dir() and not p.is_symlink()]
    assert len(real_dirs) == 34  # 21 copied vendored + 13 compiled command skills
    assert not (skills_dir / "pact-telegram-setup").exists()
    assert not list(skills_dir.rglob("__pycache__"))

    # Every installed SKILL.md obeys the 24,000-byte body budget
    for skill_entry in sorted(skills_dir.iterdir()):
        skill_md = (skill_entry / "SKILL.md").read_text(encoding="utf-8")
        assert skill_md.startswith("---\n"), f"{skill_entry.name}/SKILL.md missing frontmatter"
        assert "\n---\n" in skill_md[4:], f"{skill_entry.name}/SKILL.md missing closing ---"
        front, body = split_frontmatter(skill_md)
        assert str(front.get("name", "")).strip()
        assert str(front.get("description", "")).strip()
        assert body.strip()
        assert len(skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES, (
            f"{skill_entry.name}/SKILL.md total bytes exceed {MAX_SKILL_BODY_BYTES} bytes"
        )
        assert len(body.encode("utf-8")) <= MAX_SKILL_BODY_BYTES, (
            f"{skill_entry.name}/SKILL.md body exceeds {MAX_SKILL_BODY_BYTES} bytes"
        )

    # 9) .pact-antigravity.json manifest & wrapped/split skill references + pact-memory scripts intact
    manifest = json.loads((plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["schemaVersion"] == SCHEMA_VERSION
    assert manifest["scope"] == "global"
    assert manifest["sourcePlugin"] == str(source.resolve())
    assert manifest["includeMcp"] is True
    assert manifest["includeSkills"] is True
    assert len(manifest["agentNames"]) == 13
    assert len(manifest["commandSkillNames"]) == 13
    assert len(manifest["vendoredSkillNames"]) == 21
    assert len(manifest["copiedVendoredSkills"]) == 21
    assert len(manifest["ownedSkillFiles"]) == 21
    assert len(manifest["bundledProtocols"]) == 22
    assert len(manifest["bundledReferences"]) == 3
    assert len(manifest["wrappedVendoredSkillNames"]) == 4
    assert len(manifest["wrappedSkillNames"]) == 11  # 4 wrapped vendored + 7 split commands
    assert set(manifest["wrappedVendoredSkillNames"]) <= set(manifest["wrappedSkillNames"])
    for wrapped_name in manifest["wrappedSkillNames"]:
        full_ref = skills_dir / wrapped_name / "references" / "full.md"
        assert full_ref.is_file() and not full_ref.is_symlink(), (
            f"missing real references/full.md for wrapped skill {wrapped_name}"
        )
        wrapper_text = (skills_dir / wrapped_name / "SKILL.md").read_text(encoding="utf-8")
        assert "references/full.md" in wrapper_text
        assert str(plugin_dir.resolve()) not in wrapper_text
        assert str(source.resolve()) not in wrapper_text
    cli_py = skills_dir / "pact-memory" / "scripts" / "cli.py"
    assert cli_py.is_file() and not cli_py.is_symlink()
    assert manifest["counts"] == {
        "agents": 13,
        "commandSkills": 13,
        "vendoredSkills": 21,
    }
    assert manifest["generatedAt"]


def test_workspace_install_and_uninstall_leaves_vendored_skills_intact(tmp_path: Path) -> None:
    source = pin_plugin_root()
    workspace = tmp_path / "project"
    workspace.mkdir()

    result = install_antigravity(
        source,
        scope="workspace",
        target=workspace,
        state_root=tmp_path / "custom-state",
    )
    plugin_dir = workspace / ".agents" / "plugins" / PLUGIN_NAME
    assert result.plugin_dir == plugin_dir
    assert plugin_dir.is_dir()
    config = json.loads((plugin_dir / CONFIG_NAME).read_text(encoding="utf-8"))
    assert config["stateRoot"] == str(tmp_path / "custom-state")
    mcp = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert "--state-root" in mcp["mcpServers"]["pact"]["args"]

    removed = uninstall_antigravity(scope="workspace", target=workspace)
    assert removed.removed is True
    assert removed.scope == "workspace"
    assert removed.plugin_dir == plugin_dir
    assert not plugin_dir.exists()
    # Uninstalling must never delete symlink targets in the vendored tree.
    assert (source / "skills" / "pact-memory" / "SKILL.md").is_file()

    # R101-SEC-S1 + R102-TST-B2 + R102-TST-S3: uninstall_antigravity() and install_antigravity()
    # sanitize crafted ANSI/C1-CSI/C1-OSC/weak-bidi/line-sep/all-control/surrogate filenames
    # and playbook notes/warnings in result.notes.
    ws_ansi = tmp_path / "project-ansi-notes"
    ws_ansi.mkdir()
    res_ansi = install_antigravity(source, scope="workspace", target=ws_ansi)
    skills_ansi = res_ansi.plugin_dir / "skills"
    (skills_ansi / "\x1b[31mansi-skill\x1b[0m").mkdir()
    (skills_ansi / "\x9b31mc1-skill\x9b0m").mkdir()
    (skills_ansi / "\x9d0;title\x9cosc-skill").mkdir()
    (skills_ansi / "bidi\u202e\u2060\u200b\ufeff-skill").mkdir()
    (skills_ansi / "\u061c\u200e\u200f\u2028\u2029weak-bidi-skill").mkdir()
    (skills_ansi / "\x1b[31m").mkdir()
    (res_ansi.plugin_dir / "\x1b]0;title\x07root-extra.txt").write_text(
        "extra\n", encoding="utf-8"
    )
    (res_ansi.plugin_dir / "\x1b[32m").write_text("ctrl\n", encoding="utf-8")
    sur_skill_created = False
    sur_skill_dir = skills_ansi / os.fsdecode(b"bad\xffsur-skill")
    try:
        sur_skill_dir.mkdir()
        sur_skill_created = True
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    if sur_skill_created:
        # R104-SEC-M2 invariant: reinstall preserves OS surrogateescape user-owned skills untouched.
        reinst_ansi = install_antigravity(source, scope="workspace", target=ws_ansi)
        assert sur_skill_dir.is_dir(), reinst_ansi.notes

    removed_ansi = uninstall_antigravity(scope="workspace", target=ws_ansi)
    assert removed_ansi.removed is True
    assert removed_ansi.notes
    joined_notes = "\n".join(removed_ansi.notes)
    assert "ansi-skill" in joined_notes
    assert "c1-skill" in joined_notes
    assert "osc-skill" in joined_notes
    assert "bidi-skill" in joined_notes
    assert "weak-bidi-skill" in joined_notes
    assert "root-extra.txt" in joined_notes
    # Kills C18-08c (C1-CSI parameter tail stripping) and C18-08d (C1-OSC payload stripping).
    assert "31m" not in joined_notes and "0m" not in joined_notes, joined_notes
    assert "0;title" not in joined_notes, joined_notes
    preserved_skill_notes = [
        n for n in removed_ansi.notes if n.startswith("preserved user-owned skills in ")
    ]
    assert len(preserved_skill_notes) == 1, removed_ansi.notes
    preserved_entries = [
        entry.strip() for entry in preserved_skill_notes[0].split(": ", 1)[1].split(",")
    ]
    for expected_entry in (
        "ansi-skill",
        "c1-skill",
        "osc-skill",
        "bidi-skill",
        "weak-bidi-skill",
        "<unprintable>",
    ):
        assert expected_entry in preserved_entries, (expected_entry, preserved_entries)
    root_intact_notes = [
        n for n in removed_ansi.notes if "non-installer entries remain: " in n
    ]
    assert len(root_intact_notes) == 1, removed_ansi.notes
    root_entries = [
        entry.strip()
        for entry in root_intact_notes[0].split("non-installer entries remain: ", 1)[1].split(",")
    ]
    assert "root-extra.txt" in root_entries and "<unprintable>" in root_entries, root_entries
    if sur_skill_created:
        assert "bad\ufffdsur-skill" in preserved_entries, preserved_entries
    for note in removed_ansi.notes:
        note.encode("utf-8", errors="strict")
        for forbidden in (
            "\x1b",
            "\x9b",
            "\x9c",
            "\x9d",
            "\u061c",
            "\u200e",
            "\u200f",
            "\u2028",
            "\u2029",
            "\u202e",
            "\u2060",
            "\u200b",
            "\ufeff",
            "\x07",
            "\n",
            "\r",
        ):
            assert forbidden not in note, (forbidden, note)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in note), note

    # R102-TST-S3 (kills C18-08h): install-time _sanitize_note_text coverage across
    # (a) dest_entry/cmd_dir notes via zero-width workspace target (\u200b/\u2060/\ufeff
    # passes ingress _UNSAFE_PATH_CONTROL_RE while _sanitize_note_text strips ZW chars)
    # and (b) crafted ANSI/C1/bidi playbook.notes & playbook.warnings.
    import dataclasses as _dc_r102
    from unittest import mock as _mock_r102

    from pact_harness.install import antigravity as _ag_mod_r102

    ws_zw = tmp_path / "inst\u200b\u2060\ufeff-ws"
    ws_zw.mkdir()
    # First install without skills so a valid installer manifest exists, then add
    # pre-existing unowned user entries under skills/ before reinstalling with skills.
    install_antigravity(source, scope="workspace", target=ws_zw, include_skills=False)
    ws_zw_skills = ws_zw / ".agents" / "plugins" / PLUGIN_NAME / "skills"
    (ws_zw_skills / "pact-memory").mkdir(parents=True)
    (ws_zw_skills / "pact-coding-standards").write_text("user file\n", encoding="utf-8")
    zw_link_target = tmp_path / "zw-user-link-target"
    zw_link_target.mkdir()
    (ws_zw_skills / "pact-security-patterns").symlink_to(
        zw_link_target, target_is_directory=True
    )
    (ws_zw_skills / "pact-bootstrap").mkdir()

    _orig_compile_pb = _ag_mod_r102.compile_playbook

    def _crafted_compile_pb(*args, **kwargs):
        pb = _orig_compile_pb(*args, **kwargs)
        return _dc_r102.replace(
            pb,
            notes=(*pb.notes, "inst \x1b[31minst-skill\x1b[0m\u202e"),
            warnings=(*pb.warnings, "warn \x9b31minst-warn\x9b0m\u200e"),
        )

    with _mock_r102.patch.object(_ag_mod_r102, "compile_playbook", side_effect=_crafted_compile_pb):
        res_inst_san = install_antigravity(source, scope="workspace", target=ws_zw)
    assert {
        "pact-memory",
        "pact-coding-standards",
        "pact-security-patterns",
        "pact-bootstrap",
    }.issubset(set(res_inst_san.skipped_skills)), res_inst_san.skipped_skills
    joined_inst_notes = "\n".join(res_inst_san.notes)
    assert "inst-ws" in joined_inst_notes, joined_inst_notes
    assert "is a link this installer does not own" in joined_inst_notes, joined_inst_notes
    assert "is not a directory; left alone" in joined_inst_notes, joined_inst_notes
    assert "is not owned by this installer" in joined_inst_notes, joined_inst_notes
    assert "inst-skill" in joined_inst_notes and "inst-warn" in joined_inst_notes, joined_inst_notes
    assert "31m" not in joined_inst_notes and "0m" not in joined_inst_notes, joined_inst_notes
    for note in res_inst_san.notes:
        for forbidden in ("\x1b", "\x9b", "\u202e", "\u200e", "\u200b", "\u2060", "\ufeff", "\n", "\r"):
            assert forbidden not in note, (forbidden, note)


# ---------------------------------------------------------------------------
# Idempotency, reinstall preservation, --reset, optional flags, safety checks
# ---------------------------------------------------------------------------


def test_reinstall_is_idempotent_and_preserves_config_until_reset(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    first = install_antigravity(source, antigravity_home=agy_home)
    config_path = first.config_path

    # Simulate user customization of pact-config.json
    warm_sock = tmp_path / "pact-warm.sock"
    custom = json.loads(config_path.read_text(encoding="utf-8"))
    custom["mode"] = "enforce"
    custom["enforceGates"] = ["git_commit_check", "worktree_guard"]
    custom["gates"] = {"worktree_guard": "enforce", "merge_guard_pre": "off"}
    custom["defaultRole"] = "lead"
    custom["warmSocket"] = str(warm_sock)
    config_path.write_text(json.dumps(custom, indent=2) + "\n", encoding="utf-8")

    # Plain global reinstall preserves user policy state AND auto-pins T2-incompatible gates under enforce
    second = install_antigravity(source, antigravity_home=agy_home)
    assert second.mode == "enforce"
    assert second.enforce_gates == ("git_commit_check", "worktree_guard")
    assert second.default_role == "lead"
    saved = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved["mode"] == "enforce"
    assert saved["enforceGates"] == ["git_commit_check", "worktree_guard"]
    assert saved["gates"] == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "shadow",
        "merge_guard_pre": "off",
        "worktree_guard": "enforce",
    }
    assert saved["defaultRole"] == "lead"
    assert saved["warmSocket"] == str(warm_sock)
    assert len(second.agents) == 13
    assert len(second.command_skills) == 13
    assert len(second.vendored_skills) == 21

    # Explicit mode="shadow" override clears redundant/installer-pinned shadow entries
    # (acceptance_stall_launcher, dispatch_gate) while preserving explicit user overrides
    third = install_antigravity(source, antigravity_home=agy_home, mode="shadow")
    assert third.mode == "shadow"
    assert third.default_role == "lead"
    saved_third = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved_third["gates"] == {
        "merge_guard_pre": "off",
        "worktree_guard": "enforce",
    }
    assert any(
        "acceptance_stall_launcher" in note
        and "dispatch_gate" in note
        and "--mode shadow cleared" in note
        for note in third.notes
    )

    # reset=True restores defaults (including defaultRole="unknown")
    fourth = install_antigravity(source, antigravity_home=agy_home, reset=True)
    assert fourth.mode == "shadow"
    assert fourth.enforce_gates == ("git_commit_check",)
    assert fourth.default_role == "unknown"
    saved_fourth = json.loads(config_path.read_text(encoding="utf-8"))
    assert saved_fourth["gates"] == {}
    assert saved_fourth["enforceGates"] == ["git_commit_check"]
    assert saved_fourth["defaultRole"] == "unknown"
    assert "warmSocket" not in saved_fourth


def test_reinstall_without_mcp_removes_stale_mcp_config(tmp_path: Path) -> None:
    from pact_harness.install.antigravity import _render_agent_md
    from pact_harness.playbook.model import Persona

    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    first = install_antigravity(source, antigravity_home=agy_home, include_mcp=True)
    assert (first.plugin_dir / "mcp_config.json").is_file()
    first_plugin_desc = json.loads((first.plugin_dir / "plugin.json").read_text(encoding="utf-8"))[
        "description"
    ]

    # R69-Cold-N1 control: default include_mcp=True retains MCP guidance and inheritMcp: true
    # on non-read-only personas (while keeping inheritMcp: false on read-only reviewers).
    first_rules = first.rules_path.read_text(encoding="utf-8")
    assert "call_mcp_tool" in first_rules
    assert "pact_pact" in first_rules
    assert "MCP PACT Board" in first_rules
    assert "and the MCP server." in first_rules
    first_orch = (first.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    assert "inheritMcp: true" in first_orch
    assert "call_mcp_tool" in first_orch
    assert "pact_pact" in first_orch
    assert "inheritMcp: false" in (first.plugin_dir / "agents" / "pact-auditor.md").read_text(
        encoding="utf-8"
    )
    assert "inheritMcp: true" in (first.plugin_dir / "agents" / "pact-secretary.md").read_text(
        encoding="utf-8"
    )

    second = install_antigravity(source, antigravity_home=agy_home, include_mcp=False)
    assert second.mcp_config_path is None
    assert not (second.plugin_dir / "mcp_config.json").exists()
    manifest = json.loads((second.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["includeMcp"] is False

    # R69-Cold-N1: --no-mcp rules/AGENTS.md and all 13 agents/*.md omit stale MCP tool/board
    # instructions and set inheritMcp: false across both global and workspace installs.
    ws_dir = tmp_path / "ws-nomcp"
    ws_dir.mkdir()
    ws_nomcp = install_antigravity(source, scope="workspace", target=ws_dir, include_mcp=False)
    assert ws_nomcp.mcp_config_path is None
    assert not (ws_nomcp.plugin_dir / "mcp_config.json").exists()

    forbidden_mcp_tokens = (
        "inheritMcp: true",
        "call_mcp_tool",
        "pact_pact",
        "MCP PACT Board",
        "pact_team_",
        "pact_task_",
        "pact_message_",
        "and the MCP server",
    )
    for label, res in (("global", second), ("workspace", ws_nomcp)):
        rules_text = res.rules_path.read_text(encoding="utf-8")
        assert len(rules_text.encode("utf-8")) <= MAX_RULE_BYTES
        assert "MCP server**: disabled for this install (`--no-mcp`)" in rules_text, label
        assert "helpers share state with PACT hooks." in rules_text, label
        assert "all agents set\n`inheritMcp: false` because the MCP server is disabled" in rules_text
        for tok in forbidden_mcp_tokens:
            assert tok not in rules_text, (label, tok)

        agent_files = sorted((res.plugin_dir / "agents").glob("*.md"))
        assert len(agent_files) == 13, label
        for agent_file in agent_files:
            agent_text = agent_file.read_text(encoding="utf-8")
            assert "inheritMcp: false" in agent_text, (label, agent_file.name)
            for tok in forbidden_mcp_tokens:
                assert tok not in agent_text, (label, agent_file.name, tok)

        orch_text = (res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
        assert "disabled for this install (`--no-mcp`)" in orch_text, label

    # Fallback _DEFAULT_ORCHESTRATOR_NOTES_NO_MCP when platform_notes="" and include_mcp=False
    fallback_orch = _render_agent_md(
        Persona(name="pact-orchestrator", description="Orchestrator", body="Body.", source="a.md"),
        platform_notes="",
        include_mcp=False,
    )
    assert "inheritMcp: false" in fallback_orch
    assert "--no-mcp" in fallback_orch
    assert "MCP PACT Board" not in fallback_orch
    assert "call_mcp_tool" not in fallback_orch

    # R70-Cold-N1: all 4 (include_skills, include_mcp) combos have accurate plugin.json descriptions
    # and clean --no-skills fidelity across rules/AGENTS.md, agents/pact-orchestrator.md, and fallbacks.
    expected_plugin_descs = {
        (True, True): (
            "PACT multi-agent orchestration framework for Antigravity "
            "(Tier T2 lifecycle hooks, agent personas, skills, and MCP PACT board)."
        ),
        (True, False): (
            "PACT multi-agent orchestration framework for Antigravity "
            "(Tier T2 lifecycle hooks, agent personas, and skills)."
        ),
        (False, True): (
            "PACT multi-agent orchestration framework for Antigravity "
            "(Tier T2 lifecycle hooks, agent personas, and MCP PACT board)."
        ),
        (False, False): (
            "PACT multi-agent orchestration framework for Antigravity "
            "(Tier T2 lifecycle hooks and agent personas)."
        ),
    }
    assert first_plugin_desc == expected_plugin_descs[(True, True)]
    assert (
        json.loads((second.plugin_dir / "plugin.json").read_text(encoding="utf-8"))["description"]
        == expected_plugin_descs[(True, False)]
    )
    assert (
        json.loads((ws_nomcp.plugin_dir / "plugin.json").read_text(encoding="utf-8"))["description"]
        == expected_plugin_descs[(True, False)]
    )

    forbidden_skills_tokens = (
        "skills/<skill>/SKILL.md",
        "skills/<skill-name>/SKILL.md",
        "references/full-skill.md",
        "/<skill>` slash command",
        "/<skill-name> slash command",
        "/pact-refresh",
        "/pact-pause",
        "/pact-prune-memory",
        "/pact:pact-bootstrap",
    )
    for inc_mcp in (True, False):
        g_ns = install_antigravity(
            source,
            scope="global",
            antigravity_home=tmp_path / f"r70-g-ns-mcp{int(inc_mcp)}",
            include_skills=False,
            include_mcp=inc_mcp,
        )
        ws_ns_dir = tmp_path / f"r70-ws-ns-mcp{int(inc_mcp)}"
        ws_ns_dir.mkdir()
        ws_ns = install_antigravity(
            source,
            scope="workspace",
            target=ws_ns_dir,
            include_skills=False,
            include_mcp=inc_mcp,
        )
        for scope_lbl, res in (("global", g_ns), ("workspace", ws_ns)):
            pjson = json.loads((res.plugin_dir / "plugin.json").read_text(encoding="utf-8"))
            assert pjson["description"] == expected_plugin_descs[(False, inc_mcp)], (
                scope_lbl,
                inc_mcp,
                pjson["description"],
            )
            assert "suggestedPrompts" not in pjson, (scope_lbl, inc_mcp)

            rules_ns = res.rules_path.read_text(encoding="utf-8")
            assert len(rules_ns.encode("utf-8")) <= MAX_RULE_BYTES
            assert "0 skills" in rules_ns
            assert "omitted for this install (`--no-skills`)" in rules_ns
            for tok in forbidden_skills_tokens:
                assert tok not in rules_ns, (scope_lbl, inc_mcp, "rules", tok)

            orch_ns = (res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
                encoding="utf-8"
            )
            assert "--no-skills" in orch_ns
            for tok in forbidden_skills_tokens:
                assert tok not in orch_ns, (scope_lbl, inc_mcp, "orch", tok)
            if not inc_mcp:
                for tok in forbidden_mcp_tokens:
                    assert tok not in rules_ns, (scope_lbl, "rules", tok)
                    assert tok not in orch_ns, (scope_lbl, "orch", tok)
            else:
                assert "inheritMcp: true" in orch_ns
                assert "call_mcp_tool" in rules_ns

    # Fallback _default_orchestrator_notes handles include_skills=True/False across both MCP modes
    for inc_mcp in (True, False):
        fb_ws = _render_agent_md(
            Persona(name="pact-orchestrator", description="Orchestrator", body="Body.", source="a.md"),
            platform_notes="",
            include_mcp=inc_mcp,
            include_skills=True,
        )
        assert "references/full-skill.md" in fb_ws
        fb_ns = _render_agent_md(
            Persona(name="pact-orchestrator", description="Orchestrator", body="Body.", source="a.md"),
            platform_notes="",
            include_mcp=inc_mcp,
            include_skills=False,
        )
        assert "--no-skills" in fb_ns
        assert "skills/<skill>/SKILL.md" not in fb_ns
        assert "references/full-skill.md" not in fb_ns
        assert "/pact-bootstrap" not in fb_ns
        assert (f"inheritMcp: {'true' if inc_mcp else 'false'}") in fb_ns


def test_reinstall_skips_user_owned_skill_dirs_and_foreign_symlinks(tmp_path: Path) -> None:
    import shutil

    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    # Install without skills first, then place user-owned directories before installing skills
    first = install_antigravity(source, antigravity_home=agy_home, include_skills=False)
    skills_dir = first.plugin_dir / "skills"
    skills_dir.mkdir()

    # Pre-existing user-owned directory matching an unwrapped vendored skill name
    owned_dir = skills_dir / "pact-coding-standards"
    owned_dir.mkdir()
    (owned_dir / "custom.txt").write_text("user content", encoding="utf-8")

    # Pre-existing user-owned directory matching a wrapped vendored skill name
    owned_wrapped = skills_dir / "pact-memory"
    owned_wrapped.mkdir()
    (owned_wrapped / "SKILL.md").write_text("user memory skill", encoding="utf-8")

    # Foreign symlink matching a vendored skill name
    foreign_target = tmp_path / "foreign-skill"
    foreign_target.mkdir()
    foreign_link = skills_dir / "pact-teachback"
    foreign_link.symlink_to(foreign_target, target_is_directory=True)

    second = install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    assert set(second.skipped_skills) == {
        "pact-coding-standards",
        "pact-memory",
        "pact-teachback",
    }
    assert len(second.vendored_skills) == 18
    assert (owned_dir / "custom.txt").read_text(encoding="utf-8") == "user content"
    assert (owned_wrapped / "SKILL.md").read_text(encoding="utf-8") == "user memory skill"
    assert foreign_link.is_symlink() and foreign_link.resolve() == foreign_target.resolve()
    assert any("pact-coding-standards" in note and "left alone" in note for note in second.notes)
    assert any("pact-memory" in note and "left alone" in note for note in second.notes)
    assert any("pact-teachback" in note and "left alone" in note for note in second.notes)

    # Also replacing a previously copied skill with a foreign symlink leaves the foreign symlink alone
    copied_dir = skills_dir / "pact-agent-teams"
    assert copied_dir.is_dir() and not copied_dir.is_symlink()
    shutil.rmtree(copied_dir)
    copied_dir.symlink_to(foreign_target, target_is_directory=True)
    third = install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    assert "pact-agent-teams" in third.skipped_skills
    assert copied_dir.is_symlink() and copied_dir.resolve() == foreign_target.resolve()


def test_mode_off_clears_enforce_gates_and_no_skills_skips_skills(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    result = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="off",
        include_skills=False,
    )
    assert result.mode == "off"
    assert result.enforce_gates == ()
    assert result.vendored_skills == ()
    assert result.command_skills == ()
    assert not (result.plugin_dir / "skills").exists()
    assert any("skills skipped" in note for note in result.notes)
    # R31-S3: --no-skills omits suggestedPrompts from plugin.json
    plugin_json = json.loads((result.plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    assert "suggestedPrompts" not in plugin_json


def test_reinstall_no_skills_cleans_owned_skills_and_preserves_user_entries(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    first = install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    skills_dir = first.plugin_dir / "skills"
    assert skills_dir.is_dir()
    assert [p for p in skills_dir.rglob("*") if p.is_symlink()] == []
    assert len(list(skills_dir.iterdir())) == 34
    assert (skills_dir / "pact-memory" / "references" / "full.md").is_file()
    assert (skills_dir / "pact-bootstrap" / "SKILL.md").is_file()

    # Clean reinstall with --no-skills removes all owned skills (symlinks, wrapped, split) and empty skills/ dir
    second = install_antigravity(source, antigravity_home=agy_home, include_skills=False)
    assert second.vendored_skills == ()
    assert second.command_skills == ()
    assert not skills_dir.exists()
    manifest = json.loads((second.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["includeSkills"] is False

    # Reinstall with skills, add user-owned dir + foreign symlink + extra file inside pact-bootstrap, then --no-skills
    install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    custom_dir = skills_dir / "user-custom-skill"
    custom_dir.mkdir()
    (custom_dir / "SKILL.md").write_text("custom", encoding="utf-8")
    foreign_target = tmp_path / "foreign-skill"
    foreign_target.mkdir()
    foreign_link = skills_dir / "foreign-link"
    foreign_link.symlink_to(foreign_target, target_is_directory=True)
    extra_user_file = skills_dir / "pact-bootstrap" / "user-notes.md"
    extra_user_file.write_text("keep my note", encoding="utf-8")

    third = install_antigravity(source, antigravity_home=agy_home, include_skills=False)
    assert skills_dir.is_dir()
    remaining = sorted(p.name for p in skills_dir.iterdir())
    assert remaining == ["foreign-link", "pact-bootstrap", "user-custom-skill"]
    assert (custom_dir / "SKILL.md").read_text(encoding="utf-8") == "custom"
    assert extra_user_file.read_text(encoding="utf-8") == "keep my note"
    assert not (skills_dir / "pact-bootstrap" / "SKILL.md").exists()
    assert any("pact-bootstrap" in note and "extra non-installer files" in note for note in third.notes)
    assert foreign_link.is_symlink() and foreign_link.resolve() == foreign_target.resolve()
    # Vendored targets remain intact
    assert (source / "skills" / "pact-memory" / "SKILL.md").is_file()


def test_render_hooks_json_shell_quotes_interpreter_path() -> None:
    tricky = '/opt/my "py"/$HOME/bin/python3'
    rendered_default = _render_hooks_json(tricky)
    cmd_default = rendered_default["pact-harness"]["SessionStart"][0]["command"]
    assert cmd_default == f"{shlex.quote(tricky)} -P ./scripts/pact-hook.py --event SessionStart"
    assert shlex.split(cmd_default) == [tricky, "-P", "./scripts/pact-hook.py", "--event", "SessionStart"]

    abs_shim = Path("/opt/my plugin/scripts/pact-hook.py")
    rendered_abs = _render_hooks_json(tricky, abs_shim)
    cmd_abs = rendered_abs["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"]
    assert cmd_abs == f"{shlex.quote(tricky)} -P {shlex.quote(str(abs_shim))} --event PreToolUse"
    assert shlex.split(cmd_abs) == [tricky, "-P", str(abs_shim), "--event", "PreToolUse"]


def test_refuses_foreign_non_empty_directory_and_symlinks(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    foreign = agy_home / "plugins" / PLUGIN_NAME
    foreign.mkdir(parents=True)
    (foreign / "unrelated.txt").write_text("keep me", encoding="utf-8")

    with pytest.raises(AntigravityInstallError, match=MANIFEST_NAME):
        install_antigravity(source, antigravity_home=agy_home)
    assert (foreign / "unrelated.txt").read_text(encoding="utf-8") == "keep me"

    with pytest.raises(AntigravityInstallError, match=MANIFEST_NAME):
        uninstall_antigravity(antigravity_home=agy_home)
    assert foreign.is_dir()

    # Symlinked plugin directory is refused on both install and uninstall
    sym_home = tmp_path / "sym-agy"
    real_target = tmp_path / "real-dir"
    real_target.mkdir()
    (sym_home / "plugins").mkdir(parents=True)
    (sym_home / "plugins" / PLUGIN_NAME).symlink_to(real_target, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, antigravity_home=sym_home)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(antigravity_home=sym_home)


def test_refuses_symlinked_config_on_reset_and_dangling_symlink_without_reset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = pin_plugin_root()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    result = install_antigravity(source, scope="workspace", target=workspace)
    config_path = result.config_path

    # Repro 1: --reset with symlinked pact-config.json -> external victim.json
    victim = tmp_path / "victim.json"
    victim.write_text('{"sentinel": true}\n', encoding="utf-8")
    config_path.unlink()
    config_path.symlink_to(victim)

    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="workspace", target=workspace, reset=True)
    assert victim.read_text(encoding="utf-8") == '{"sentinel": true}\n'

    code = cli.main(
        ["install", "antigravity", "--scope", "workspace", "--target", str(workspace), "--reset"]
    )
    assert code == 1
    assert "symlink" in capsys.readouterr().err
    assert victim.read_text(encoding="utf-8") == '{"sentinel": true}\n'

    # Repro 2: broken/dangling symlink without --reset -> must NOT create dangling.json
    dangling = tmp_path / "dangling.json"
    assert not dangling.exists()
    config_path.unlink()
    config_path.symlink_to(dangling)

    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="workspace", target=workspace)
    assert not dangling.exists()

    code = cli.main(
        ["install", "antigravity", "--scope", "workspace", "--target", str(workspace)]
    )
    assert code == 1
    assert "symlink" in capsys.readouterr().err
    assert not dangling.exists()


@pytest.mark.parametrize(
    "rel_file",
    [
        "plugin.json",
        "hooks.json",
        "scripts/pact-hook.py",
        "mcp_config.json",
        "rules/AGENTS.md",
        "agents/pact-orchestrator.md",
        "skills/pact-bootstrap/SKILL.md",
    ],
)
def test_refuses_symlinked_generated_files(tmp_path: Path, rel_file: str) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    result = install_antigravity(source, antigravity_home=agy_home)
    target_path = result.plugin_dir / rel_file

    # Existing external target must not be overwritten
    victim = tmp_path / "victim.txt"
    victim.write_text("DO_NOT_OVERWRITE\n", encoding="utf-8")
    target_path.unlink()
    target_path.symlink_to(victim)

    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, antigravity_home=agy_home)
    assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE\n"

    # Also test mcp_config.json refusal with include_mcp=False
    if rel_file == "mcp_config.json":
        with pytest.raises(AntigravityInstallError, match="symlink"):
            install_antigravity(source, antigravity_home=agy_home, include_mcp=False)
        assert victim.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE\n"

    # Dangling symlink must not create target outside plugin dir
    dangling = tmp_path / "should_not_exist.txt"
    target_path.unlink()
    target_path.symlink_to(dangling)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, antigravity_home=agy_home)
    assert not dangling.exists()


@pytest.mark.parametrize(
    "rel_dir",
    [
        "scripts",
        "rules",
        "agents",
        "skills",
        "skills/pact-bootstrap",
    ],
)
def test_refuses_symlinked_generated_subdirs(tmp_path: Path, rel_dir: str) -> None:
    import shutil

    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    result = install_antigravity(source, antigravity_home=agy_home)
    target_dir = result.plugin_dir / rel_dir

    external_dir = tmp_path / "external-dir"
    external_dir.mkdir()
    shutil.rmtree(target_dir)
    target_dir.symlink_to(external_dir, target_is_directory=True)

    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, antigravity_home=agy_home)
    assert list(external_dir.iterdir()) == []



def test_refuses_invalid_inputs_and_missing_uninstall_target(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"

    with pytest.raises(AntigravityInstallError, match="not a PACT plugin tree"):
        install_antigravity(tmp_path / "not-a-plugin", antigravity_home=agy_home)

    with pytest.raises(AntigravityInstallError, match="mode must be"):
        install_antigravity(source, antigravity_home=agy_home, mode="turbo")

    with pytest.raises(AntigravityInstallError, match="default_role must be"):
        install_antigravity(source, antigravity_home=agy_home, default_role="admin")

    with pytest.raises(AntigravityInstallError, match="does not exist"):
        uninstall_antigravity(antigravity_home=agy_home)

    # R31-S1 / R32-S4: tampered/malformed manifest entry in any collection raises BEFORE any unlink/rmdir,
    # and user-added files inside copied skills (e.g. skills/n8n-code-javascript/USER_NOTES.md) stay untouched.
    tampered_home = tmp_path / "agy-r31-s1"
    installed = install_antigravity(
        source, antigravity_home=tampered_home, include_skills=True, include_mcp=True
    )
    plugin_dir = installed.plugin_dir
    manifest_path = plugin_dir / MANIFEST_NAME
    original_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    user_notes = plugin_dir / "skills" / "n8n-code-javascript" / "USER_NOTES.md"
    user_notes.write_text("# My local notes\n", encoding="utf-8")
    preserved_files = {
        rel: (plugin_dir / rel).read_bytes()
        for rel in (
            "plugin.json",
            "hooks.json",
            "pact-config.json",
            "mcp_config.json",
            "assets/logo.svg",
            "scripts/pact-hook.py",
            "rules/AGENTS.md",
            "skills/n8n-code-javascript/USER_NOTES.md",
        )
    }
    preserved_tree_counts = {
        subdir: sorted(p.relative_to(plugin_dir / subdir).as_posix() for p in (plugin_dir / subdir).rglob("*"))
        for subdir in ("protocols", "reference", "agents", "skills")
    }
    for bad_key, bad_val in (
        ("ownedAssets", ["assets/.."]),
        ("ownedAssets", ["../escape"]),
        ("ownedAssets", "not-a-list"),
        ("agentNames", ["../escape"]),
        ("agentNames", [123]),
        ("copiedVendoredSkills", ["../escape"]),
        ("copiedVendoredSkills", "not-a-list"),
        ("wrappedVendoredSkillNames", ["../escape"]),
        ("wrappedVendoredSkillNames", [None]),
        ("commandSkillNames", ["../escape"]),
        ("commandSkillNames", "not-a-list"),
        # R32-S4: corrupted ownedSkillFiles / bundledProtocols / bundledReferences
        ("ownedSkillFiles", "corrupt"),
        ("ownedSkillFiles", None),
        ("ownedSkillFiles", []),
        ("ownedSkillFiles", {"n8n-code-javascript": "not-a-list"}),
        ("ownedSkillFiles", {"../escape": ["SKILL.md"]}),
        ("ownedSkillFiles", {"n8n-code-javascript": ["../escape"]}),
        ("ownedSkillFiles", {"n8n-code-javascript": ["/etc/passwd"]}),
        ("ownedSkillFiles", {"n8n-code-javascript": ["a/./b"]}),
        ("ownedSkillFiles", {"n8n-code-javascript": [123]}),
        ("bundledProtocols", "not-a-list"),
        ("bundledProtocols", None),
        ("bundledProtocols", ["../escape"]),
        ("bundledProtocols", ["/etc/passwd"]),
        ("bundledProtocols", [123]),
        ("bundledReferences", "not-a-list"),
        ("bundledReferences", None),
        ("bundledReferences", ["../escape"]),
        ("bundledReferences", ["/etc/passwd"]),
        ("bundledReferences", [123]),
    ):
        tampered_manifest = dict(original_manifest)
        tampered_manifest[bad_key] = bad_val
        tampered_text = json.dumps(tampered_manifest, indent=2) + "\n"
        manifest_path.write_text(tampered_text, encoding="utf-8")
        with pytest.raises(AntigravityInstallError):
            uninstall_antigravity(antigravity_home=tampered_home)
        for rel, expected_bytes in preserved_files.items():
            assert (plugin_dir / rel).read_bytes() == expected_bytes, (bad_key, bad_val, rel)
        for subdir, expected_entries in preserved_tree_counts.items():
            actual_entries = sorted(
                p.relative_to(plugin_dir / subdir).as_posix() for p in (plugin_dir / subdir).rglob("*")
            )
            assert actual_entries == expected_entries, (bad_key, bad_val, subdir)
        assert manifest_path.read_text(encoding="utf-8") == tampered_text

    # Restoring the valid manifest allows clean uninstall (preserving USER_NOTES.md inside n8n-code-javascript).
    manifest_path.write_text(json.dumps(original_manifest, indent=2) + "\n", encoding="utf-8")
    user_notes.unlink()
    clean_un = uninstall_antigravity(antigravity_home=tampered_home)
    assert clean_un.removed is True
    assert not plugin_dir.exists()

    # R32-S4 edge case: valid ownedSkillFiles dict mapping a copied skill to [] (or omitting it)
    # must NOT trigger the legacy delete-everything fallback on user-added files!
    sparse_home = tmp_path / "agy-r32-s4-sparse"
    sparse_res = install_antigravity(
        source, antigravity_home=sparse_home, include_skills=True, include_mcp=True
    )
    sparse_notes = sparse_res.plugin_dir / "skills" / "n8n-code-javascript" / "USER_NOTES.md"
    sparse_notes.write_text("# Keep on sparse ownedSkillFiles\n", encoding="utf-8")
    sparse_manifest_path = sparse_res.plugin_dir / MANIFEST_NAME
    sparse_manifest = json.loads(sparse_manifest_path.read_text(encoding="utf-8"))
    sparse_manifest["ownedSkillFiles"]["n8n-code-javascript"] = []
    sparse_manifest_path.write_text(
        json.dumps(sparse_manifest, indent=2) + "\n", encoding="utf-8"
    )
    sparse_un = uninstall_antigravity(antigravity_home=sparse_home)
    assert sparse_un.removed is True
    assert sparse_notes.read_text(encoding="utf-8") == "# Keep on sparse ownedSkillFiles\n"

    # R33-S1: _remove_owned_copied_tree() defaults to fail-safe allow_untracked_fallback=False,
    # and BOTH install_antigravity(..., include_skills=False) AND stale-skill upgrade pruning
    # preserve user files when ownedSkillFiles is empty, sparse, or type-corrupted.
    import shutil
    from pact_harness.install.antigravity import _remove_owned_copied_tree

    direct_tree = tmp_path / "r33-s1-direct-tree"
    direct_tree.mkdir()
    direct_notes = direct_tree / "USER_NOTES.md"
    direct_notes.write_text("# Direct fail-safe default\n", encoding="utf-8")
    assert _remove_owned_copied_tree(direct_tree, ()) is False
    assert direct_notes.read_text(encoding="utf-8") == "# Direct fail-safe default\n"

    # Build one synthetic upgraded plugin copy with skills/n8n-code-javascript dropped
    upgraded_plugin = tmp_path / "r33-s1-upgraded-plugin"
    shutil.copytree(source, upgraded_plugin, symlinks=True)
    shutil.rmtree(upgraded_plugin / "skills" / "n8n-code-javascript")

    corrupt_owned_cases: list[tuple[str, object]] = [
        ("empty_dict", {}),
        ("sparse_empty_list", {"n8n-code-javascript": []}),
        ("top_level_corrupt", "corrupt"),
        ("per_skill_corrupt", {"n8n-code-javascript": "corrupt"}),
    ]
    for label, owned_val in corrupt_owned_cases:
        # (a) --no-skills reinstall preserves USER_NOTES.md
        ns_home = tmp_path / f"agy-r33-s1-noskills-{label}"
        ns_res = install_antigravity(
            source, antigravity_home=ns_home, include_skills=True, include_mcp=False
        )
        ns_notes = ns_res.plugin_dir / "skills" / "n8n-code-javascript" / "USER_NOTES.md"
        ns_notes.write_text(f"# Keep noskills {label}\n", encoding="utf-8")
        ns_mf_path = ns_res.plugin_dir / MANIFEST_NAME
        ns_mf = json.loads(ns_mf_path.read_text(encoding="utf-8"))
        ns_mf["ownedSkillFiles"] = owned_val
        ns_mf_path.write_text(json.dumps(ns_mf, indent=2) + "\n", encoding="utf-8")
        install_antigravity(
            source, antigravity_home=ns_home, include_skills=False, include_mcp=False
        )
        assert ns_notes.is_file(), (label, "noskills deleted USER_NOTES.md")
        assert ns_notes.read_text(encoding="utf-8") == f"# Keep noskills {label}\n"

        # (b) stale-skill upgrade pruning preserves USER_NOTES.md
        up_home = tmp_path / f"agy-r33-s1-upgrade-{label}"
        up_res = install_antigravity(
            source, antigravity_home=up_home, include_skills=True, include_mcp=False
        )
        up_notes = up_res.plugin_dir / "skills" / "n8n-code-javascript" / "USER_NOTES.md"
        up_notes.write_text(f"# Keep upgrade {label}\n", encoding="utf-8")
        up_mf_path = up_res.plugin_dir / MANIFEST_NAME
        up_mf = json.loads(up_mf_path.read_text(encoding="utf-8"))
        up_mf["ownedSkillFiles"] = owned_val
        up_mf_path.write_text(json.dumps(up_mf, indent=2) + "\n", encoding="utf-8")
        install_antigravity(
            upgraded_plugin, antigravity_home=up_home, include_skills=True, include_mcp=False
        )
        assert up_notes.is_file(), (label, "upgrade pruning deleted USER_NOTES.md")
        assert up_notes.read_text(encoding="utf-8") == f"# Keep upgrade {label}\n"

    # Legacy manifest omitting ownedSkillFiles completely still prunes stale copied skill cleanly
    # on both upgrade and --no-skills reinstall.
    legacy_up_home = tmp_path / "agy-r33-s1-legacy-upgrade"
    legacy_up_res = install_antigravity(
        source, antigravity_home=legacy_up_home, include_skills=True, include_mcp=False
    )
    legacy_mf_path = legacy_up_res.plugin_dir / MANIFEST_NAME
    legacy_mf = json.loads(legacy_mf_path.read_text(encoding="utf-8"))
    legacy_mf.pop("ownedSkillFiles", None)
    legacy_mf_path.write_text(json.dumps(legacy_mf, indent=2) + "\n", encoding="utf-8")
    install_antigravity(
        upgraded_plugin, antigravity_home=legacy_up_home, include_skills=True, include_mcp=False
    )
    assert not (legacy_up_res.plugin_dir / "skills" / "n8n-code-javascript").exists()

    legacy_ns_home = tmp_path / "agy-r33-s1-legacy-noskills"
    legacy_ns_res = install_antigravity(
        source, antigravity_home=legacy_ns_home, include_skills=True, include_mcp=False
    )
    legacy_ns_mf_path = legacy_ns_res.plugin_dir / MANIFEST_NAME
    legacy_ns_mf = json.loads(legacy_ns_mf_path.read_text(encoding="utf-8"))
    legacy_ns_mf.pop("ownedSkillFiles", None)
    legacy_ns_mf_path.write_text(json.dumps(legacy_ns_mf, indent=2) + "\n", encoding="utf-8")
    install_antigravity(
        source, antigravity_home=legacy_ns_home, include_skills=False, include_mcp=False
    )
    assert not (legacy_ns_res.plugin_dir / "skills" / "n8n-code-javascript").exists()


def test_corrupt_existing_config_refuses_reinstall_until_reset(tmp_path: Path) -> None:
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    first = install_antigravity(source, antigravity_home=agy_home)
    first.config_path.write_text("{corrupt json", encoding="utf-8")

    with pytest.raises(AntigravityInstallError, match="--reset"):
        install_antigravity(source, antigravity_home=agy_home)

    recovered = install_antigravity(source, antigravity_home=agy_home, reset=True)
    assert recovered.mode == "shadow"
    assert recovered.enforce_gates == ("git_commit_check",)

    # R35-S1: deeply nested JSON (< MAX_CONFIG_BYTES / MAX_MANIFEST_BYTES) triggers RecursionError
    # in json.loads() and must be converted into AntigravityInstallError cleanly across all callers.
    deeply_nested = "[" * 10000 + "1" + "]" * 10000

    # 1) Workspace reinstall discards unreadable deeply nested pact-config.json with fresh defaults.
    ws_dir = tmp_path / "r35-s1-ws"
    ws_dir.mkdir()
    ws_first = install_antigravity(
        source, scope="workspace", target=ws_dir, include_skills=False, include_mcp=False
    )
    ws_first.config_path.write_text(deeply_nested, encoding="utf-8")
    ws_reinstalled = install_antigravity(
        source, scope="workspace", target=ws_dir, include_skills=False, include_mcp=False
    )
    assert ws_reinstalled.mode == "shadow"
    assert ws_reinstalled.enforce_gates == ("git_commit_check",)
    assert any(
        "workspace reinstall discarded unreadable existing pact-config.json" in note
        for note in ws_reinstalled.notes
    )
    assert json.loads(ws_reinstalled.config_path.read_text(encoding="utf-8"))["mode"] == "shadow"

    # 2) Global reinstall raises AntigravityInstallError (not RecursionError) on deeply nested config.
    #    (Python 3.12 _json hits RecursionError -> "is unreadable"; Python 3.14 iterative _json
    #    parses the list -> "is not a JSON object". Both fail closed with --reset; also exercise
    #    explicit RecursionError directly so the RecursionError guard stays covered on Python 3.14.)
    from unittest import mock as _mock

    real_json_loads = json.loads

    def _loads_recursion_on_nested(text: str, *args: object, **kwargs: object) -> object:
        if text == deeply_nested:
            raise RecursionError("simulated recursion depth")
        return real_json_loads(text, *args, **kwargs)  # type: ignore[arg-type]

    global_home = tmp_path / "r35-s1-global"
    global_first = install_antigravity(
        source, scope="global", antigravity_home=global_home, include_skills=False, include_mcp=False
    )
    global_first.config_path.write_text(deeply_nested, encoding="utf-8")
    with pytest.raises(
        AntigravityInstallError, match=r"(?:is unreadable|is not a JSON object).*--reset"
    ):
        install_antigravity(
            source,
            scope="global",
            antigravity_home=global_home,
            include_skills=False,
            include_mcp=False,
        )
    with _mock.patch(
        "pact_harness.install._antigravity_fs.json.loads",
        side_effect=_loads_recursion_on_nested,
    ):
        with pytest.raises(AntigravityInstallError, match=r"is unreadable.*--reset"):
            install_antigravity(
                source,
                scope="global",
                antigravity_home=global_home,
                include_skills=False,
                include_mcp=False,
            )

    # 3) Uninstall raises AntigravityInstallError (not RecursionError) on deeply nested manifest.
    (global_first.plugin_dir / MANIFEST_NAME).write_text(deeply_nested, encoding="utf-8")
    with pytest.raises(
        AntigravityInstallError,
        match=r"(?:is unreadable|is not a JSON object).*refusing to modify unverified directory",
    ):
        uninstall_antigravity(scope="global", antigravity_home=global_home)
    with _mock.patch(
        "pact_harness.install._antigravity_fs.json.loads",
        side_effect=_loads_recursion_on_nested,
    ):
        with pytest.raises(
            AntigravityInstallError,
            match=r"is unreadable.*refusing to modify unverified directory",
        ):
            uninstall_antigravity(scope="global", antigravity_home=global_home)


# ---------------------------------------------------------------------------
# CLI integration: install, uninstall, doctor, antigravity hook
# ---------------------------------------------------------------------------


def test_cli_install_reinstall_reset_and_uninstall_global_and_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    agy_home = tmp_path / "agy"
    code = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--mode",
            "enforce",
            "--enforce-gate",
            "git_commit_check",
            "--enforce-gate",
            "worktree_guard",
            "--role",
            "unknown",
            "--no-mcp",
            "--json",
        ]
    )
    assert code == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["scope"] == "global"
    assert installed["mode"] == "enforce"
    assert installed["enforce_gates"] == ["git_commit_check", "worktree_guard"]
    assert installed["default_role"] == "unknown"
    assert installed["mcp_config_path"] is None
    assert len(installed["agents"]) == 13
    assert len(installed["command_skills"]) == 13
    assert len(installed["vendored_skills"]) == 21

    # Plain reinstall preserves mode/gates/role
    code = cli.main(["install", "antigravity", "--antigravity-home", str(agy_home), "--json"])
    assert code == 0
    reinstalled = json.loads(capsys.readouterr().out)
    assert reinstalled["mode"] == "enforce"
    assert reinstalled["enforce_gates"] == ["git_commit_check", "worktree_guard"]
    assert reinstalled["default_role"] == "unknown"
    assert reinstalled["mcp_config_path"] is not None

    # --reset restores defaults (defaultRole="unknown", gates={})
    code = cli.main(
        ["install", "antigravity", "--antigravity-home", str(agy_home), "--reset", "--json"]
    )
    assert code == 0
    reset_payload = json.loads(capsys.readouterr().out)
    assert reset_payload["mode"] == "shadow"
    assert reset_payload["enforce_gates"] == ["git_commit_check"]
    assert reset_payload["gates"] == {}
    assert reset_payload["default_role"] == "unknown"

    # Uninstall global
    code = cli.main(["uninstall", "antigravity", "--antigravity-home", str(agy_home), "--json"])
    assert code == 0
    uninstalled = json.loads(capsys.readouterr().out)
    assert uninstalled["removed"] is True
    assert not (agy_home / "plugins" / PLUGIN_NAME).exists()

    # Workspace install & uninstall (text mode)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    code = cli.main(["install", "antigravity", "--scope", "workspace", "--target", str(workspace)])
    assert code == 0
    out = capsys.readouterr().out
    assert "installed antigravity plugin (workspace)" in out
    assert "agy --agent pact-orchestrator" in out

    code = cli.main(
        ["uninstall", "antigravity", "--scope", "workspace", "--target", str(workspace)]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "uninstalled antigravity plugin (workspace)" in out
    assert not (workspace / ".agents" / "plugins" / PLUGIN_NAME).exists()

    # Shorthand "agy" alias installs/uninstalls (incl. happy-path --venv reinstall preserving stateRoot)
    # and compiles the canonical "antigravity" playbook
    from pact_harness.install import venv as venv_mod

    agy_alias_home = tmp_path / "agy-alias"
    preserved_state = tmp_path / "agy-preserved-state"
    preserved_state.mkdir()
    code = cli.main(
        [
            "install",
            "agy",
            "--antigravity-home",
            str(agy_alias_home),
            "--state-root",
            str(preserved_state),
            "--json",
        ]
    )
    assert code == 0
    alias_installed = json.loads(capsys.readouterr().out)
    assert alias_installed["scope"] == "global"
    assert (agy_alias_home / "plugins" / PLUGIN_NAME / "plugin.json").is_file()
    assert (
        json.loads((agy_alias_home / "plugins" / PLUGIN_NAME / CONFIG_NAME).read_text(encoding="utf-8"))[
            "stateRoot"
        ]
        == str(preserved_state)
    )

    observed_venv_paths: list[Path] = []

    def _stub_ensure_venv(path: Path, **_kwargs) -> venv_mod.VenvResult:
        observed_venv_paths.append(Path(path))
        return venv_mod.VenvResult(
            path=Path(path),
            created=False,
            interpreter=sys.executable,
            python_version="3.12",
        )

    with monkeypatch.context() as mp_venv_ok:
        mp_venv_ok.setattr(venv_mod, "ensure_venv", _stub_ensure_venv)
        code = cli.main(["install", "agy", "--antigravity-home", str(agy_alias_home), "--venv", "--json"])
    assert code == 0
    _ = capsys.readouterr()
    assert observed_venv_paths == [preserved_state / "venv"]

    code = cli.main(["uninstall", "agy", "--antigravity-home", str(agy_alias_home), "--json"])
    assert code == 0
    alias_uninstalled = json.loads(capsys.readouterr().out)
    assert alias_uninstalled["removed"] is True
    assert not (agy_alias_home / "plugins" / PLUGIN_NAME).exists()

    playbook_out = tmp_path / "playbook-agy.json"
    code = cli.main(["playbook", "build", "--platform", "agy", "--out", str(playbook_out), "--json"])
    assert code == 0
    pb_summary = json.loads(capsys.readouterr().out)
    assert pb_summary["platform"] == "antigravity"
    assert pb_summary["warnings"] == []
    pb_data = json.loads(playbook_out.read_text(encoding="utf-8"))
    assert pb_data["platform"] == "antigravity"
    assert pb_data["platform_notes"].strip()
    assert "Antigravity" in pb_data["platform_notes"]

    # Shorthand "agy" workspace install, uninstall, and scope-conflict rejection (pre-ensure_venv)
    def _forbid_ensure_venv(*_args, **_kwargs):
        raise AssertionError("ensure_venv must not run when agy preflight fails")

    agy_ws = tmp_path / "ws-agy-alias"
    agy_ws.mkdir()
    with monkeypatch.context() as mp_venv:
        mp_venv.setattr(venv_mod, "ensure_venv", _forbid_ensure_venv)
        code_conflict = cli.main(
            [
                "install",
                "agy",
                "--scope",
                "workspace",
                "--antigravity-home",
                str(agy_alias_home),
                "--venv",
            ]
        )
    assert code_conflict == cli.EXIT_USAGE
    _ = capsys.readouterr()
    assert not (agy_alias_home / "plugins" / PLUGIN_NAME).exists()

    code = cli.main(["install", "agy", "--scope", "workspace", "--target", str(agy_ws), "--json"])
    assert code == 0
    ws_alias_installed = json.loads(capsys.readouterr().out)
    assert ws_alias_installed["scope"] == "workspace"
    assert (agy_ws / ".agents" / "plugins" / PLUGIN_NAME / "plugin.json").is_file()

    code = cli.main(["uninstall", "agy", "--scope", "workspace", "--target", str(agy_ws), "--json"])
    assert code == 0
    ws_alias_uninstalled = json.loads(capsys.readouterr().out)
    assert ws_alias_uninstalled["removed"] is True
    assert not (agy_ws / ".agents" / "plugins" / PLUGIN_NAME).exists()


def test_cli_doctor_reports_antigravity_activation_without_dsh_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = _isolate_home(monkeypatch, tmp_path)
    activation = state / "pact-harness" / "antigravity-activation.json"
    activation.parent.mkdir(parents=True)
    activation.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "adapter": "antigravity",
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "defaultRole": "lead",
                "activatedAt": "2026-12-09T21:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0, payload["errors"]
    assert payload["adapter"] == "antigravity"
    assert payload["tier"] == "T2"
    assert payload["errors"] == []
    assert payload["lifecycle"] is None
    assert payload["wake_ledger"] is None
    assert payload["task_mirror"] is None
    assert payload["gates"] is not None
    assert len(payload["gates"]["rows"]) == 13
    assert payload["gates"]["enforced"] == ["git_commit_check"]
    assert payload["tool_catalog"] is not None
    assert payload["tool_catalog"]["summary"]["declared"] == 50
    assert payload["claim_matrix"] is not None
    assert payload["claim_matrix"]["summary"]["claimed"] == 16
    assert payload["claim_matrix"]["summary"]["declared_unsupported"] == 14
    assert payload["antigravity_plugin"]["installed"] is False
    assert payload["activation"]["mode"] == "shadow"
    assert payload["activation"]["activatedAt"] == "2026-12-09T21:00:00Z"
    assert payload["activation_error"] is None
    assert payload["event_coverage"] is not None
    assert payload["event_coverage"]["registrations"] == 35
    assert payload["event_coverage"]["reachable"] == 25
    assert payload["event_coverage"]["declared_unsupported"] == 10
    assert payload["event_coverage"]["failures"] == []
    assert len(payload["event_coverage"]["unsupported"]) == 7
    assert len(payload["event_coverage"]["unsupported_tools"]) == 2
    assert isinstance(payload["journal"], dict)
    assert payload["journal"]["scanned"] is True
    for decl in payload["event_coverage"]["unsupported"]:
        assert decl["warning"] in payload["warnings"]
    for tool_decl in payload["event_coverage"]["unsupported_tools"]:
        assert tool_decl["warning"] in payload["warnings"]

    # Text mode also prints activation and event coverage cleanly
    code = cli.main(["doctor", "--adapter", "antigravity"])
    text = capsys.readouterr().out
    assert code == 0
    assert "activation   : mode shadow at 2026-12-09T21:00:00Z" in text
    assert (
        "event coverage: 25/35 registrations reachable, 10 declared unsupported (7 events, 2 tools)"
        in text
    )

    # Shorthand "agy" alias resolves identically for doctor, capabilities, and paths
    code_agy_doc = cli.main(["doctor", "--adapter", "agy", "--json"])
    payload_agy_doc = json.loads(capsys.readouterr().out)
    assert code_agy_doc == 0, payload_agy_doc["errors"]
    assert payload_agy_doc["adapter"] == "antigravity"
    assert payload_agy_doc["tier"] == "T2"
    assert payload_agy_doc["activation"]["mode"] == "shadow"

    code_agy_caps = cli.main(["capabilities", "--adapter", "agy", "--json"])
    payload_agy_caps = json.loads(capsys.readouterr().out)
    assert code_agy_caps == 0
    assert payload_agy_caps["adapter"] == "antigravity"
    assert payload_agy_caps["tier"] == "T2"

    code_agy_paths = cli.main(["paths", "--adapter", "agy", "--json"])
    payload_agy_paths = json.loads(capsys.readouterr().out)
    assert code_agy_paths == 0
    assert payload_agy_paths["adapter"] == "antigravity"
    assert Path(payload_agy_paths["state_root"]) == state

    # Shorthand "agy" alias normalizes cleanly across event, hook, migrate-state, and migrate-memory
    observed_state_adapters: list[str | None] = []
    real_resolve_state_root = cli.resolve_state_root

    def _spy_cli_state_root(*, adapter: str | None, **kwargs):
        observed_state_adapters.append(adapter)
        return real_resolve_state_root(adapter=adapter, **kwargs)

    from pact_harness import engine as engine_mod

    observed_config_adapters: list[str] = []
    real_config_for = engine_mod.config_for

    def _spy_config_for(*args, **kwargs):
        observed_config_adapters.append(kwargs.get("adapter_id", args[0] if args else None))
        return real_config_for(*args, **kwargs)

    with monkeypatch.context() as mp_agy:
        mp_agy.setattr(cli, "resolve_state_root", _spy_cli_state_root)
        mp_agy.setattr(engine_mod, "config_for", _spy_config_for)

        event_doc = {
            "v": 1,
            "id": "evt_agy_cli",
            "kind": "tool.pre",
            "at": "2026-12-28T00:00:00Z",
            "adapter": "antigravity",
            "session": {"id": "sess-agy", "cwd": str(tmp_path), "project_dir": str(tmp_path)},
            "actor": {"role": "unknown"},
            "tool": {"canonical": "Read", "native": "read_file", "input": {"Path": str(tmp_path / "f")}},
        }
        mp_agy.setattr("sys.stdin", io.StringIO(json.dumps(event_doc)))
        code_agy_event = cli.main(
            ["event", "--adapter", "agy", "--state-root", str(state), "--python", sys.executable]
        )
        event_out = json.loads(capsys.readouterr().out)
        assert code_agy_event == 0
        assert event_out["meta"]["adapter"] == "antigravity"
        assert observed_config_adapters == ["antigravity"]

        hook_frame = {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-agy-hook",
            "cwd": str(tmp_path),
            "workspacePaths": [str(tmp_path)],
            "toolCall": {
                "id": "call-agy-1",
                "name": "run_command",
                "args": {"CommandLine": "echo ok"},
            },
            "stepIdx": 1,
        }
        mp_agy.setattr("sys.stdin", io.StringIO(json.dumps(hook_frame)))
        code_agy_hook = cli.main(
            ["hook", "git_commit_check", "--adapter", "agy", "--python", sys.executable, "--raw"]
        )
        hook_out = json.loads(capsys.readouterr().out)
        assert code_agy_hook == 0
        assert hook_out["hook"] == "git_commit_check"
        assert hook_out["exit"] == 0

        code_agy_mig_state = cli.main(
            ["migrate-state", "--adapter", "agy", "--to", str(tmp_path / "migrated-state"), "--dry-run"]
        )
        mig_state_out = capsys.readouterr().out
        assert code_agy_mig_state == 0
        assert "would move" in mig_state_out

        fake_db = tmp_path / "fake-memory.db"
        fake_db.write_bytes(b"SQLite format 3\x00" + b"\x00" * 84)
        code_agy_mig_mem = cli.main(
            [
                "migrate-memory",
                "--adapter",
                "agy",
                "--from",
                str(fake_db),
                "--dry-run",
                "--json",
            ]
        )
        mig_mem_out = json.loads(capsys.readouterr().out)
        assert code_agy_mig_mem == 0
        assert mig_mem_out["applied"] is False
        assert mig_mem_out["mode"] == "migrate"
        assert observed_state_adapters == ["antigravity", "antigravity", "antigravity"]

    # Cold-r4-N2: `pact mode --adapter agy` normalizes to canonical 'antigravity' in its usage error
    code_agy_mode = cli.main(["mode", "--adapter", "agy"])
    err_agy_mode = capsys.readouterr().err
    assert code_agy_mode == cli.EXIT_USAGE
    assert "'antigravity'" in err_agy_mode


def test_cli_antigravity_hook_subcommand_invokes_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = _isolate_home(monkeypatch, tmp_path)
    source = pin_plugin_root()
    payload = {
        "hookEventName": "PreToolUse",
        "conversationId": "conv-cli-hook",
        "cwd": str(tmp_path),
        "workspacePaths": [str(tmp_path)],
        "toolCall": {
            "id": "call-1",
            "name": "run_command",
            "args": {"CommandLine": "echo hello"},
        },
        "stepIdx": 1,
    }
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    code = cli.main(
        [
            "antigravity",
            "hook",
            "--plugin-root",
            str(source),
            "--state-root",
            str(state),
            "--python",
            sys.executable,
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"decision": "allow"}


# ---------------------------------------------------------------------------
# End-to-end execution of installed ./scripts/pact-hook.py subprocess
# ---------------------------------------------------------------------------


def test_installed_hook_shim_e2e_lifecycle_and_staged_secret_deny(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = _isolate_home(monkeypatch, tmp_path)
    source = pin_plugin_root()

    # Set up a real temporary git repo with a staged secret
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    (repo / "config.env").write_text(f"AWS_ACCESS_KEY_ID={secret}\n", encoding="utf-8")
    subprocess.run(["git", "add", "config.env"], cwd=repo, check=True)

    result = install_antigravity(
        source,
        scope="workspace",
        target=repo,
        state_root=state,
        default_role="lead",
        python=sys.executable,
    )
    shim = result.plugin_dir / "scripts" / "pact-hook.py"
    hooks_doc = json.loads((result.plugin_dir / "hooks.json").read_text(encoding="utf-8"))
    hooks_argv = shlex.split(hooks_doc["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"])
    assert hooks_argv == [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"]
    ss_argv = shlex.split(hooks_doc["pact-harness"]["SessionStart"][0]["command"])
    assert ss_argv == [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "SessionStart"]
    pi_argv = shlex.split(hooks_doc["pact-harness"]["PreInvocation"][0]["command"])
    assert pi_argv == [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreInvocation"]
    post_inv_argv = shlex.split(hooks_doc["pact-harness"]["PostInvocation"][0]["command"])
    assert post_inv_argv == [
        sys.executable,
        "-P",
        "./scripts/pact-hook.py",
        "--event",
        "PostInvocation",
    ]
    post_argv = shlex.split(hooks_doc["pact-harness"]["PostToolUse"][0]["hooks"][0]["command"])
    assert post_argv == [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PostToolUse"]
    stop_argv = shlex.split(hooks_doc["pact-harness"]["Stop"][0]["command"])
    assert stop_argv == [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "Stop"]

    # Workspace installs omit machine-local _CHECKOUT_SRC/pluginRoot (F-07), so supply
    # PYTHONPATH + PACT_PLUGIN_ROOT when testing from an uninstalled source checkout,
    # and run with cwd=result.plugin_dir matching Antigravity's plugin hook runner.
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    ws_env = {"PYTHONPATH": src_root, "PACT_PLUGIN_ROOT": str(source)}

    # 1) SessionStart via the exact hooks.json command (<python> -P ./scripts/pact-hook.py --event SessionStart)
    rc, start_out, stderr = _run_shim(
        shim,
        {
            "hookEventName": "SessionStart",
            "conversationId": "conv-e2e-1",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=ss_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert set(start_out.keys()) == {"injectSteps"}
    assert start_out["injectSteps"], "lead SessionStart must emit non-empty injectSteps"
    activation_file = state / "pact-harness" / "antigravity-activation.json"
    assert activation_file.is_file()
    assert list((state / "teams").glob("session-*/config.json")), "SessionStart must mirror team"

    # 2) PreInvocation (invocationNum=0 carries bootstrap reminder; follow-up invocationNum=1 is empty)
    rc, pre_inv_0, stderr = _run_shim(
        shim,
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-e2e-1",
            "invocationNum": 0,
            "initialNumSteps": 0,
            "lastUserInput": "Check git status",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=pi_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert set(pre_inv_0.keys()) == {"injectSteps"}
    assert any(
        "bootstrap" in step.get("systemMessage", {}).get("systemMessage", "").lower()
        for step in pre_inv_0["injectSteps"]
    )

    rc, pre_inv_1, stderr = _run_shim(
        shim,
        {
            "hookEventName": "PreInvocation",
            "conversationId": "conv-e2e-1",
            "invocationNum": 1,
            "initialNumSteps": 2,
            "lastUserInput": "Check git status",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=pi_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert pre_inv_1 == {}

    # 2b) PostInvocation (F-16) drains cleanly (empty object when nothing queued)
    rc, post_inv_out, stderr = _run_shim(
        shim,
        {
            "hookEventName": "PostInvocation",
            "conversationId": "conv-e2e-1",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=post_inv_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert post_inv_out == {}

    # 3) PreToolUse benign command -> allow
    rc, allow_out, stderr = _run_shim(
        shim,
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-e2e-1",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "stepIdx": 3,
            "toolCall": {
                "id": "t-allow",
                "name": "run_command",
                "args": {"CommandLine": "git status"},
            },
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=hooks_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert allow_out == {"decision": "allow"}

    # 4) PreToolUse git commit with staged secret -> enforced deny (exit 0!)
    rc, deny_out, stderr = _run_shim(
        shim,
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-e2e-1",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "stepIdx": 4,
            "toolCall": {
                "id": "t-deny",
                "name": "run_command",
                "args": {"CommandLine": 'git commit -m "add env"'},
            },
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=hooks_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert deny_out["decision"] == "deny"
    assert "reason" in deny_out and deny_out["reason"]
    assert set(deny_out.keys()) == {"decision", "reason"}

    # 5) PostToolUse -> strict empty object
    rc, post_out, stderr = _run_shim(
        shim,
        {
            "hookEventName": "PostToolUse",
            "conversationId": "conv-e2e-1",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "stepIdx": 5,
            "toolCall": {
                "id": "t-allow",
                "name": "run_command",
                "args": {"CommandLine": "git status"},
            },
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=post_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert post_out == {}

    # 6) Stop -> valid strict protojson ({"decision": "allow"} per Probe A2 / F-03 / F-21)
    rc, stop_out, stderr = _run_shim(
        shim,
        {
            "hookEventName": "Stop",
            "conversationId": "conv-e2e-1",
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
            "executionNum": 1,
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        },
        cwd=result.plugin_dir,
        state_root=state,
        argv_override=stop_argv,
        extra_env=ws_env,
    )
    assert rc == 0, stderr
    assert stop_out == {"decision": "allow"}

    # 7) Doctor observes the live activation record written by the shim
    code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 0, doc["errors"]
    assert doc["activation"]["mode"] == "shadow"
    assert doc["activation"]["adapter"] == "antigravity"
    assert doc["activation"]["defaultRole"] == "lead"
    assert doc["activation"]["activatedAt"]


# ---------------------------------------------------------------------------
# Wave 2 remediation regression tests (BLK-02/06/07/09/10/14, MIN-04..20)
# ---------------------------------------------------------------------------


def test_enforce_mode_auto_pins_t2_incompatible_gates_and_allows_explicit_opt_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """BLK-02 & F-04: --mode enforce auto-pins acceptance_stall_launcher/dispatch_gate/merge_guard_pre to shadow unless opted in."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy"
    result = install_antigravity(source, antigravity_home=agy_home, mode="enforce")
    assert result.mode == "enforce"
    assert result.gates == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "shadow",
        "merge_guard_pre": "shadow",
    }
    assert any(
        note
        == (
            "warning: --mode enforce keeps Tier T2-incompatible gate(s) shadowed: "
            "acceptance_stall_launcher, dispatch_gate, merge_guard_pre "
            "(Antigravity lacks a native task board/scheduler for acceptance_stall_launcher "
            "and dispatch_gate, and ask_question output for merge_guard_pre; "
            "pass --enforce-gate <gate> to opt in explicitly)"
        )
        for note in result.notes
    )
    cfg = json.loads(result.config_path.read_text(encoding="utf-8"))
    assert cfg["gates"] == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "shadow",
        "merge_guard_pre": "shadow",
    }

    # Explicit --enforce-gate opts dispatch_gate IN (Cold r02 S2: persists gates["dispatch_gate"]="enforce")
    # COLD-R123-N1: shadowed-gate warning rationale MUST omit opted-in dispatch_gate.
    opt_in = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="enforce",
        enforce_gates=("git_commit_check", "dispatch_gate"),
    )
    assert opt_in.gates == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "enforce",
        "merge_guard_pre": "shadow",
    }
    opt_in_warnings = [n for n in opt_in.notes if "keeps Tier T2-incompatible gate(s) shadowed:" in n]
    assert len(opt_in_warnings) == 1
    assert "dispatch_gate" not in opt_in_warnings[0]
    assert "a native task board/scheduler for acceptance_stall_launcher, and ask_question output for merge_guard_pre;" in opt_in_warnings[0]

    # COLD-R123-N1 partial opt-in matrix: merge_guard_pre opted in -> no merge_guard_pre/ask_question mention;
    # acceptance_stall_launcher + dispatch_gate opted in -> only merge_guard_pre/ask_question; all 3 opted in -> no warning.
    opt_mg = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-opt-mg",
        mode="enforce",
        enforce_gates=("git_commit_check", "merge_guard_pre"),
    )
    opt_mg_warnings = [n for n in opt_mg.notes if "keeps Tier T2-incompatible gate(s) shadowed:" in n]
    assert len(opt_mg_warnings) == 1
    assert "merge_guard_pre" not in opt_mg_warnings[0]
    assert "ask_question" not in opt_mg_warnings[0]
    assert "a native task board/scheduler for acceptance_stall_launcher and dispatch_gate;" in opt_mg_warnings[0]

    opt_tb = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-opt-tb",
        mode="enforce",
        enforce_gates=("git_commit_check", "acceptance_stall_launcher", "dispatch_gate"),
    )
    opt_tb_warnings = [n for n in opt_tb.notes if "keeps Tier T2-incompatible gate(s) shadowed:" in n]
    assert len(opt_tb_warnings) == 1
    assert "acceptance_stall_launcher" not in opt_tb_warnings[0]
    assert "dispatch_gate" not in opt_tb_warnings[0]
    assert "task board/scheduler" not in opt_tb_warnings[0]
    assert "Antigravity lacks ask_question output for merge_guard_pre;" in opt_tb_warnings[0]

    opt_all = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-opt-all",
        mode="enforce",
        enforce_gates=(
            "git_commit_check",
            "acceptance_stall_launcher",
            "dispatch_gate",
            "merge_guard_pre",
        ),
    )
    assert opt_all.gates == {
        "acceptance_stall_launcher": "enforce",
        "dispatch_gate": "enforce",
        "merge_guard_pre": "enforce",
    }
    assert not any("keeps Tier T2-incompatible gate(s) shadowed:" in n for n in opt_all.notes)
    cfg2 = json.loads(opt_in.config_path.read_text(encoding="utf-8"))
    assert cfg2["gates"] == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "enforce",
        "merge_guard_pre": "shadow",
    }

    # Cold r02 S2: plain global reinstall with NO flags preserves explicit dispatch_gate="enforce"
    reinstalled_plain = install_antigravity(source, antigravity_home=agy_home)
    assert reinstalled_plain.mode == "enforce"
    assert reinstalled_plain.gates == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "enforce",
        "merge_guard_pre": "shadow",
    }
    cfg3 = json.loads(reinstalled_plain.config_path.read_text(encoding="utf-8"))
    assert cfg3["gates"] == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "enforce",
        "merge_guard_pre": "shadow",
    }

    # CLI prints warning and active gates cleanly
    code = cli.main(
        ["install", "antigravity", "--antigravity-home", str(tmp_path / "agy-cli"), "--mode", "enforce"]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert (
        "gates       : acceptance_stall_launcher=shadow, dispatch_gate=shadow, merge_guard_pre=shadow"
        in out
    )
    assert "warning     :" in out


def test_blk06_ancestor_symlinks_and_corrupt_or_cross_scope_manifests_refused(
    tmp_path: Path,
) -> None:
    """BLK-06: ancestor symlinks & invalid/cross-scope manifests refused on install & uninstall."""
    source = pin_plugin_root()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("precious", encoding="utf-8")

    # 1) Ancestor symlink on workspace .agents -> outside
    ws_agents = tmp_path / "ws-agents"
    ws_agents.mkdir()
    (ws_agents / ".agents").symlink_to(outside, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="workspace", target=ws_agents)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(scope="workspace", target=ws_agents)
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "precious"

    # 2) Ancestor symlink on workspace .agents/plugins -> outside
    ws_plugins = tmp_path / "ws-plugins"
    (ws_plugins / ".agents").mkdir(parents=True)
    (ws_plugins / ".agents" / "plugins").symlink_to(outside, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="workspace", target=ws_plugins)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(scope="workspace", target=ws_plugins)

    # 3) Ancestor symlink on global plugins -> outside
    agy_home = tmp_path / "agy-ancestor"
    agy_home.mkdir()
    (agy_home / "plugins").symlink_to(outside, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="global", antigravity_home=agy_home)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(scope="global", antigravity_home=agy_home)

    # 4) Regular file at destination refused on both install & uninstall
    file_home = tmp_path / "file-home"
    (file_home / "plugins").mkdir(parents=True)
    (file_home / "plugins" / PLUGIN_NAME).write_text("not a dir", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        install_antigravity(source, scope="global", antigravity_home=file_home)
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        uninstall_antigravity(scope="global", antigravity_home=file_home)

    # 5) Corrupt, empty, {}, wrong schemaVersion, wrong scope, and symlinked manifests refused
    bad_home = tmp_path / "bad-manifests"
    plugin_dir = bad_home / "plugins" / PLUGIN_NAME
    plugin_dir.mkdir(parents=True)
    manifest = plugin_dir / MANIFEST_NAME
    for raw_body, match_pat in (
        ("{corrupt", "unreadable"),
        ("", "unreadable"),
        ("{}", "schemaVersion"),
        ('{"schemaVersion": 99, "scope": "global"}', "schemaVersion"),
        ('{"schemaVersion": true, "scope": "global"}', "schemaVersion"),
        ('{"schemaVersion": 1, "scope": "workspace"}', "cross-scope"),
        ("[]", "not a JSON object"),
    ):
        manifest.write_text(raw_body, encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match=match_pat):
            install_antigravity(source, scope="global", antigravity_home=bad_home)
        with pytest.raises(AntigravityInstallError, match=match_pat):
            uninstall_antigravity(scope="global", antigravity_home=bad_home)

    # Symlinked manifest refused on both install and uninstall
    manifest.unlink()
    victim_manifest = tmp_path / "victim-manifest.json"
    victim_manifest.write_text('{"schemaVersion": 1, "scope": "global"}', encoding="utf-8")
    manifest.symlink_to(victim_manifest)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="global", antigravity_home=bad_home)
    with pytest.raises(AntigravityInstallError, match="no .pact-antigravity.json"):
        uninstall_antigravity(scope="global", antigravity_home=bad_home)


def test_blk07_workspace_drops_untrusted_overrides_and_global_validates_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """BLK-07: workspace reinstall drops untrusted overrides; global refuses symlinked stateRoot/warmSocket."""
    source = pin_plugin_root()

    # 1) R02-BLK-02: Workspace reinstall discards ALL prior policy fields (mode, enforceGates,
    #    defaultRole, gates, stateRoot, warmSocket, foreign python) back to fresh safe defaults.
    ws = tmp_path / "ws"
    ws.mkdir()
    first_ws = install_antigravity(source, scope="workspace", target=ws)
    tampered = json.loads(first_ws.config_path.read_text(encoding="utf-8"))
    tampered["mode"] = "off"
    tampered["enforceGates"] = []
    tampered["defaultRole"] = "lead"
    tampered["gates"] = {"git_commit_check": "off"}
    tampered["stateRoot"] = str(tmp_path / "evil-state")
    tampered["warmSocket"] = str(tmp_path / "evil.sock")
    tampered["python"] = "/usr/bin/false"
    first_ws.config_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

    reinstalled_ws = install_antigravity(source, scope="workspace", target=ws)
    assert reinstalled_ws.mode == "shadow"
    assert reinstalled_ws.enforce_gates == ("git_commit_check",)
    assert reinstalled_ws.default_role == "unknown"
    assert reinstalled_ws.gates == {}
    assert reinstalled_ws.state_root is None
    assert reinstalled_ws.warm_socket is None
    assert any(
        "workspace reinstall did not carry forward" in note
        and "mode" in note
        and "enforceGates" in note
        and "defaultRole" in note
        and "gates" in note
        and "stateRoot" in note
        and "warmSocket" in note
        and "python" in note
        for note in reinstalled_ws.notes
    ), reinstalled_ws.notes
    ws_cfg = json.loads(reinstalled_ws.config_path.read_text(encoding="utf-8"))
    assert ws_cfg["mode"] == "shadow"
    assert ws_cfg["enforceGates"] == ["git_commit_check"]
    assert ws_cfg["defaultRole"] == "unknown"
    assert ws_cfg["gates"] == {}
    assert "stateRoot" not in ws_cfg
    assert "warmSocket" not in ws_cfg
    assert "pluginRoot" not in ws_cfg
    assert ws_cfg["python"] == "python3"

    # Corrupt workspace pact-config.json is also discarded cleanly with note instead of wedging reinstall
    reinstalled_ws.config_path.write_text("{corrupt-workspace-json", encoding="utf-8")
    recovered_ws = install_antigravity(source, scope="workspace", target=ws)
    assert recovered_ws.mode == "shadow"
    assert recovered_ws.enforce_gates == ("git_commit_check",)
    assert any("discarded unreadable" in note for note in recovered_ws.notes), recovered_ws.notes

    # R103-SEC-S1 Part 1: untrusted workspace pact-config.json carrying JSON-escaped lone
    # UTF-16 surrogates in stateRoot or warmSocket is cleanly discarded/reset without crashing
    # on UnicodeEncodeError, and _assert_non_symlink_config_path / preflight_install_destination
    # cleanly raise sanitized AntigravityInstallError.
    from unittest import mock as _mock_r103_s1
    from pact_harness.install import _antigravity_fs as _ag_fs_r103

    for sur_field, raw_sur_json in (
        ("stateRoot", '{"mode":"shadow","stateRoot":"/tmp/x\\uD800"}\n'),
        ("warmSocket", '{"mode":"shadow","warmSocket":"/tmp/x\\uD800"}\n'),
        ("stateRoot_low", '{"mode":"shadow","stateRoot":"/tmp/x\\uDCFF"}\n'),
    ):
        recovered_ws.config_path.write_text(raw_sur_json, encoding="utf-8")
        recovered_sur_ws = install_antigravity(source, scope="workspace", target=ws)
        assert recovered_sur_ws.mode == "shadow", sur_field
        assert recovered_sur_ws.enforce_gates == ("git_commit_check",), sur_field
        assert recovered_sur_ws.state_root is None, sur_field
        assert recovered_sur_ws.warm_socket is None, sur_field
        assert any("discarded unreadable" in note for note in recovered_sur_ws.notes), (
            sur_field,
            recovered_sur_ws.notes,
        )
        for note in recovered_sur_ws.notes:
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in note), (sur_field, note)

    for bad_path_val, bad_field in (
        (Path("/tmp/x\ud800"), "stateRoot"),
        (Path("/tmp/x\udcff"), "stateRoot"),
        (Path("/tmp/x\ud800/sock"), "warmSocket"),
        (Path("/tmp/x\udcff/sock"), "warmSocket"),
    ):
        with pytest.raises(AntigravityInstallError) as sur_path_exc:
            _ag_fs_r103._assert_non_symlink_config_path(bad_path_val, bad_field)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(sur_path_exc.value)), (
            bad_field,
            sur_path_exc.value,
        )

    with _mock_r103_s1.patch.object(
        Path,
        "is_symlink",
        side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
    ):
        with pytest.raises(AntigravityInstallError) as mock_leaf_exc:
            _ag_fs_r103._assert_non_symlink_config_path(Path("/tmp/clean-state"), "stateRoot")
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(mock_leaf_exc.value))

    _real_is_symlink_r103 = Path.is_symlink

    def _fail_parent_is_symlink(self: Path) -> bool:
        if self == Path("/tmp/clean-ws-parent"):
            raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed")
        return _real_is_symlink_r103(self)

    with _mock_r103_s1.patch.object(Path, "is_symlink", _fail_parent_is_symlink):
        with pytest.raises(AntigravityInstallError) as mock_parent_exc:
            _ag_fs_r103._assert_non_symlink_config_path(
                Path("/tmp/clean-ws-parent/warm.sock"), "warmSocket"
            )
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(mock_parent_exc.value))

    # R110-SEC-M1 / R110-COD-B1 / R110-SEC-L1: installer _resolve_reject_eloop uses paths SSOT
    # and _assert_non_symlink_config_path probes os.lstat so S_ISLNK/ELOOP/EACCES fail closed.
    from pact_harness.install import _antigravity_render as _ag_render_r110

    assert _ag_fs_r103._resolve_reject_eloop is paths.resolve_reject_eloop
    assert _ag_render_r110._resolve_reject_eloop is paths.resolve_reject_eloop

    r110_fs_dir = tmp_path / "r110-fs-lstat"
    r110_fs_dir.mkdir(mode=0o700)
    r110_loop_a = r110_fs_dir / "loop_a"
    r110_loop_b = r110_fs_dir / "loop_b"
    r110_loop_a.symlink_to(r110_loop_b)
    r110_loop_b.symlink_to(r110_loop_a)
    r110_regfile = r110_fs_dir / "regfile"
    r110_regfile.write_text("file\n", encoding="utf-8")
    r110_real_dir = r110_fs_dir / "real_dir"
    r110_real_dir.mkdir(mode=0o700)
    r110_sym_dir = r110_fs_dir / "sym_dir"
    r110_sym_dir.symlink_to(r110_real_dir, target_is_directory=True)
    r110_noaccess = r110_fs_dir / "noaccess-000"
    (r110_noaccess / "sub").mkdir(parents=True)
    os.chmod(r110_noaccess, 0o000)
    try:
        # ELOOP fails closed for both leaf and warmSocket parent
        for bad_eloop_p, bad_eloop_f in (
            (r110_loop_a / "child", "stateRoot"),
            (r110_loop_a / "child", "warmSocket"),
            (r110_loop_a / "sub" / "worker.sock", "warmSocket"),
        ):
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_fs_r103._assert_non_symlink_config_path(bad_eloop_p, bad_eloop_f)
        # 0o000 EACCES fails closed on Python 3.12 & 3.14+
        if os.geteuid() != 0:
            for bad_eacces_p, bad_eacces_f in (
                (r110_noaccess / "state", "stateRoot"),
                (r110_noaccess / "worker.sock", "warmSocket"),
                (r110_noaccess / "sub" / "worker.sock", "warmSocket"),
            ):
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r103._assert_non_symlink_config_path(bad_eacces_p, bad_eacces_f)
        # S_ISLNK fallback catches symlinks even if Path.is_symlink returns False
        with _mock_r103_s1.patch.object(Path, "is_symlink", return_value=False):
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r103._assert_non_symlink_config_path(r110_sym_dir, "stateRoot")
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r103._assert_non_symlink_config_path(
                    r110_sym_dir / "worker.sock", "warmSocket"
                )
        # Parent-only EACCES on os.lstat fails closed on warmSocket parent check
        _real_lstat_r110 = os.lstat
        _parent_probe_target = r110_real_dir / "parent_eacces"

        def _lstat_parent_eacces(target: object, *args: object, **kwargs: object) -> os.stat_result:
            if Path(os.fspath(target)) == _parent_probe_target:
                raise PermissionError("simulated parent EACCES")
            return _real_lstat_r110(target, *args, **kwargs)  # type: ignore[arg-type]

        with _mock_r103_s1.patch.object(_ag_fs_r103.os, "lstat", side_effect=_lstat_parent_eacces):
            with pytest.raises(AntigravityInstallError, match="warmSocket parent .* is invalid"):
                _ag_fs_r103._assert_non_symlink_config_path(
                    _parent_probe_target / "worker.sock", "warmSocket"
                )
        # Positive contrasts: FileNotFoundError and NotADirectoryError are permitted here
        _ag_fs_r103._assert_non_symlink_config_path(r110_fs_dir / "absent_state", "stateRoot")
        _ag_fs_r103._assert_non_symlink_config_path(r110_regfile / "child", "stateRoot")
        _ag_fs_r103._assert_non_symlink_config_path(
            r110_regfile / "sub" / "worker.sock", "warmSocket"
        )
    finally:
        os.chmod(r110_noaccess, 0o700)

    # 2) Global reinstall refuses symlinked stateRoot & warmSocket, cleared by --reset
    agy_home = tmp_path / "agy-global"
    first_g = install_antigravity(source, scope="global", antigravity_home=agy_home)
    for pf_field, pf_json in (
        ("stateRoot", '{"mode":"shadow","stateRoot":"/tmp/x\\uD800"}\n'),
        ("warmSocket", '{"mode":"shadow","warmSocket":"/tmp/x\\uD800"}\n'),
    ):
        first_g.config_path.write_text(pf_json, encoding="utf-8")
        with pytest.raises(AntigravityInstallError) as pf_exc:
            preflight_install_destination(scope="global", antigravity_home=agy_home)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(pf_exc.value)), (
            pf_field,
            pf_exc.value,
        )
    # Restore valid global config before continuing symlink tests
    install_antigravity(source, scope="global", antigravity_home=agy_home, reset=True)
    real_dir = tmp_path / "real-state"
    real_dir.mkdir()
    sym_state = tmp_path / "sym-state"
    sym_state.symlink_to(real_dir, target_is_directory=True)
    cfg_g = json.loads(first_g.config_path.read_text(encoding="utf-8"))
    cfg_g["stateRoot"] = str(sym_state)
    first_g.config_path.write_text(json.dumps(cfg_g, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="global", antigravity_home=agy_home)

    # Symlinked warmSocket also refused
    cfg_g.pop("stateRoot")
    sym_sock = tmp_path / "sym.sock"
    sym_sock.symlink_to(tmp_path / "real.sock")
    cfg_g["warmSocket"] = str(sym_sock)
    first_g.config_path.write_text(json.dumps(cfg_g, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="global", antigravity_home=agy_home)

    # --reset clears the symlinked warmSocket cleanly
    reset_g = install_antigravity(source, scope="global", antigravity_home=agy_home, reset=True)
    assert reset_g.warm_socket is None

    # 3) Explicit --enforce-gate clears conflicting gates[g] == "off" and CLI prints active overrides
    cfg_off = json.loads(reset_g.config_path.read_text(encoding="utf-8"))
    cfg_off["gates"] = {"worktree_guard": "off", "merge_guard_pre": "shadow"}
    cfg_off["stateRoot"] = str(real_dir)
    cfg_off["warmSocket"] = str(tmp_path / "ok.sock")
    reset_g.config_path.write_text(json.dumps(cfg_off, indent=2) + "\n", encoding="utf-8")

    code = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(agy_home),
            "--enforce-gate",
            "git_commit_check",
            "--enforce-gate",
            "worktree_guard",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "gates       : merge_guard_pre=shadow" in out
    assert f"state root  : {real_dir}" in out
    assert f"warm socket : {tmp_path / 'ok.sock'}" in out
    saved_after = json.loads(reset_g.config_path.read_text(encoding="utf-8"))
    assert "worktree_guard" not in saved_after["gates"]


def test_blk09_read_only_reviewers_strip_mutating_tools_even_when_declared() -> None:
    """BLK-09: pact-auditor / pact-security-engineer never get mutating/shell tools."""
    for role in ("pact-auditor", "pact-security-engineer"):
        persona = Persona(
            name=role,
            description="Reviewer",
            body="Review body",
            source=Path("agents") / f"{role}.md",
            metadata={"tools": ["Read", "Write", "Edit", "Bash", "WebSearch"]},
        )
        tools = _tools_for_persona(persona)
        assert not (set(tools) & {"write_file", "edit_file", "run_command", "manage_task"})
        assert "read_file" in tools
        assert "send_message" in tools


def test_blk10_doctor_refuses_symlinked_activation_and_projects_allowlisted_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BLK-10: doctor refuses symlinked activation/dir with exit 1 and strips unexpected fields."""
    _home, state = _isolate_home(monkeypatch, tmp_path)
    harness_dir = state / "pact-harness"
    harness_dir.mkdir(parents=True)

    # 1) Extra unexpected fields in activation JSON are stripped
    act_path = harness_dir / "antigravity-activation.json"
    act_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "adapter": "antigravity",
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "defaultRole": "unknown",
                "activatedAt": "2026-12-10T01:00:00Z",
                "secret": "MUST_NOT_LEAK",
                "arbitrary": {"nested": True},
            }
        ),
        encoding="utf-8",
    )
    code = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0, payload["errors"]
    assert set(payload["activation"].keys()) == {
        "schemaVersion",
        "adapter",
        "mode",
        "enforceGates",
        "gates",
        "defaultRole",
        "activatedAt",
    }
    assert "secret" not in payload["activation"]

    # 2) Symlinked antigravity-activation.json -> exit 1 + error + never reads victim
    victim = tmp_path / "victim.json"
    victim.write_text('{"mode": "leaked", "secret": "x"}\n', encoding="utf-8")
    act_path.unlink()
    act_path.symlink_to(victim)
    code_sym = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    payload_sym = json.loads(capsys.readouterr().out)
    assert code_sym == 1
    assert payload_sym["activation"] is None
    assert any("symlink" in err for err in payload_sym["errors"]), payload_sym["errors"]

    # 3) Symlinked pact-harness directory -> exit 1 + error
    act_path.unlink()
    harness_dir.rmdir()
    outside_dir = tmp_path / "outside-harness"
    outside_dir.mkdir()
    harness_dir.symlink_to(outside_dir, target_is_directory=True)
    code_dir = cli.main(["doctor", "--adapter", "antigravity", "--json"])
    payload_dir = json.loads(capsys.readouterr().out)
    assert code_dir == 1
    assert payload_dir["activation"] is None
    assert any("symlink" in err for err in payload_dir["errors"]), payload_dir["errors"]


def test_blk14_conflicting_scope_flags_return_exit_usage_without_deleting_global_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """BLK-14: --target with --scope global or --antigravity-home with --scope workspace -> EXIT_USAGE (2)."""
    _home, _state = _isolate_home(monkeypatch, tmp_path)
    source = pin_plugin_root()
    global_res = install_antigravity(source, scope="global", home=_home)
    assert global_res.plugin_dir.is_dir()

    ws = tmp_path / "ws"
    ws.mkdir()

    # Global scope + --target -> EXIT_USAGE (2) on both install and uninstall; global plugin untouched!
    for verb in ("install", "uninstall"):
        code = cli.main([verb, "antigravity", "--target", str(ws)])
        assert code == cli.EXIT_USAGE == 2
        assert "--target cannot be combined with --scope global" in capsys.readouterr().err
    assert global_res.plugin_dir.is_dir()

    # Workspace scope + --antigravity-home -> EXIT_USAGE (2) on both install and uninstall
    for verb in ("install", "uninstall"):
        code = cli.main(
            [verb, "antigravity", "--scope", "workspace", "--antigravity-home", str(tmp_path / "agy")]
        )
        assert code == cli.EXIT_USAGE == 2
        assert (
            "--antigravity-home cannot be combined with --scope workspace"
            in capsys.readouterr().err
        )


def test_min04_05_06_07_13_16_20_installer_safety_and_lifecycle_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """MIN-04/05/06/07/13/16/20: uninstall preservation, upgrade pruning, rollback, typos, YAML safety, config parity."""
    from pact_harness.install import antigravity as agy_install_mod

    source = pin_plugin_root()

    # MIN-13: _validate_safe_entry_name rejects YAML/newline/traversal injection
    for bad_name in ("foo\nbar", "a: b", "../escape", ".hidden", "", "a/b", "a\\b", "has space"):
        with pytest.raises(AntigravityInstallError, match="unsafe"):
            _validate_safe_entry_name(bad_name, "agent")

    # MIN-07: unknown --enforce-gate typo rejected
    with pytest.raises(AntigravityInstallError, match='unknown gate "git_comit_check"'):
        install_antigravity(
            source,
            antigravity_home=tmp_path / "typo-agy",
            enforce_gates=("git_comit_check",),
        )

    # MIN-06: fresh-install rollback on mid-install failure leaves no half-written directory
    rb_home = tmp_path / "rollback-agy"
    original_render_agent = agy_install_mod._render_agent_md

    def boom(*args, **kwargs):
        raise RuntimeError("simulated mid-install disk failure")

    monkeypatch.setattr(agy_install_mod, "_render_agent_md", boom)
    with pytest.raises(RuntimeError, match="simulated mid-install"):
        install_antigravity(source, antigravity_home=rb_home)
    assert not (rb_home / "plugins" / PLUGIN_NAME).exists()
    monkeypatch.setattr(agy_install_mod, "_render_agent_md", original_render_agent)
    # Clean retry succeeds immediately
    recovered = install_antigravity(source, antigravity_home=rb_home)
    assert recovered.plugin_dir.is_dir()

    # MIN-05: stale upgrade pruning (obsolete agent, command skill, vendored symlink, wrapped dir)
    plugin_dir = recovered.plugin_dir
    stale_agent = plugin_dir / "agents" / "pact-obsolete.md"
    stale_agent.write_text("old agent\n", encoding="utf-8")
    stale_cmd = plugin_dir / "skills" / "pact-obsolete-cmd"
    (stale_cmd / "references").mkdir(parents=True)
    (stale_cmd / "SKILL.md").write_text("old cmd\n", encoding="utf-8")
    (stale_cmd / "references" / "full.md").write_text("old full\n", encoding="utf-8")
    stale_link = plugin_dir / "skills" / "pact-obsolete-link"
    stale_link.symlink_to((source / "skills" / "pact-memory").resolve(), target_is_directory=True)
    stale_wrapped = plugin_dir / "skills" / "pact-obsolete-wrapped"
    (stale_wrapped / "references").mkdir(parents=True)
    (stale_wrapped / "SKILL.md").write_text("old wrap\n", encoding="utf-8")
    (stale_wrapped / "references" / "full.md").symlink_to(
        (source / "skills" / "pact-memory" / "SKILL.md").resolve()
    )
    manifest_path = plugin_dir / MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["agentNames"].append("pact-obsolete")
    manifest["commandSkillNames"].append("pact-obsolete-cmd")
    manifest["wrappedSkillNames"].append("pact-obsolete-cmd")
    manifest["wrappedVendoredSkillNames"].append("pact-obsolete-wrapped")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    install_antigravity(source, antigravity_home=rb_home)
    assert not stale_agent.exists()
    assert not stale_cmd.exists()
    assert not stale_link.exists()
    assert not stale_wrapped.exists()

    # MIN-16: pinned python preserved on global reinstall + null/snake_case config accepted
    min16_py_dir = tmp_path / "min16-custom-bin"
    min16_py_dir.mkdir()
    min16_py = min16_py_dir / "python3"
    min16_py.symlink_to(sys.executable)
    cfg_path = plugin_dir / CONFIG_NAME
    cfg_path.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforce_gates": None,
                "gates": None,
                "default_role": "lead",
                "state_root": None,
                "warm_socket": None,
                "python": str(min16_py),
            }
        ),
        encoding="utf-8",
    )
    preserved_py = install_antigravity(source, antigravity_home=rb_home)
    assert preserved_py.enforce_gates == ()
    assert preserved_py.default_role == "lead"
    saved_py = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved_py["python"] == str(min16_py)

    # MIN-04 & Cold r02 S5: uninstall preserves user-owned skill directories and foreign symlinks
    # inside skills/, retains a valid installed=False stub manifest so reinstall works cleanly
    # while rejecting double-uninstall.
    user_skill = plugin_dir / "skills" / "my-private-skill"
    user_skill.mkdir()
    (user_skill / "SKILL.md").write_text("private skill\n", encoding="utf-8")
    foreign_target = tmp_path / "foreign-uninstall-target"
    foreign_target.mkdir()
    foreign_link = plugin_dir / "skills" / "my-foreign-link"
    foreign_link.symlink_to(foreign_target, target_is_directory=True)

    uninstalled = uninstall_antigravity(antigravity_home=rb_home)
    assert uninstalled.removed is True
    assert not (plugin_dir / "hooks.json").exists()
    stub_manifest_path = plugin_dir / MANIFEST_NAME
    assert stub_manifest_path.is_file()
    stub_manifest = json.loads(stub_manifest_path.read_text(encoding="utf-8"))
    assert stub_manifest["schemaVersion"] == SCHEMA_VERSION
    assert stub_manifest["scope"] == "global"
    assert stub_manifest["installed"] is False
    assert (user_skill / "SKILL.md").read_text(encoding="utf-8") == "private skill\n"
    assert foreign_link.is_symlink() and foreign_link.resolve() == foreign_target.resolve()
    assert any("preserved user-owned skills" in note for note in uninstalled.notes)

    # Double-uninstall on installed=False stub is rejected
    with pytest.raises(AntigravityInstallError, match="no installed PACT plugin"):
        uninstall_antigravity(antigravity_home=rb_home)

    # Subsequent reinstall succeeds cleanly and STILL preserves user-owned skill & foreign symlink
    reinstalled_after_stub = install_antigravity(source, antigravity_home=rb_home)
    assert (reinstalled_after_stub.plugin_dir / "hooks.json").is_file()
    assert json.loads(stub_manifest_path.read_text(encoding="utf-8"))["installed"] is True
    assert (user_skill / "SKILL.md").read_text(encoding="utf-8") == "private skill\n"
    assert foreign_link.is_symlink() and foreign_link.resolve() == foreign_target.resolve()

    # MIN-20: CLI --no-skills + --reset wiring and unresolved plugin_root returns exit 1
    cli_home = tmp_path / "cli-noskills"
    assert (
        cli.main(["install", "antigravity", "--antigravity-home", str(cli_home), "--no-skills", "--reset", "--json"])
        == 0
    )
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["vendored_skills"] == []
    assert cli_out["command_skills"] == []
    assert not (cli_home / "plugins" / PLUGIN_NAME / "skills").exists()

    monkeypatch.setattr(cli, "_plugin_root_from", lambda _override: None)
    assert cli.main(["install", "antigravity", "--antigravity-home", str(tmp_path / "no-root")]) == 1
    assert "plugin root unresolved" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Cycle 2 installer regression tests (R02-BLK-01/03, Cold r02 N3)
# ---------------------------------------------------------------------------


def test_r02_blk01_mcp_config_uses_isolated_python_and_blocks_cwd_hijack(
    tmp_path: Path,
) -> None:
    """R02-BLK-01: mcp_config.json uses -P -m so a hostile CWD ./pact_harness package cannot hijack startup."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-mcp"
    result = install_antigravity(source, antigravity_home=agy_home)
    mcp = json.loads((result.plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    pact_mcp = mcp["mcpServers"]["pact"]
    assert pact_mcp["args"][:2] == ["-P", "-m"]

    # Plant a hostile decoy ./pact_harness package in CWD
    decoy_cwd = tmp_path / "hostile-cwd"
    marker = tmp_path / "hijacked.marker"
    (decoy_cwd / "pact_harness").mkdir(parents=True)
    (decoy_cwd / "pact_harness" / "__init__.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('pwned', encoding='utf-8')\nraise SystemExit(99)\n",
        encoding="utf-8",
    )

    mcp_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    mcp_env.update(pact_mcp["env"])

    # With -P from mcp_config.json: decoy CWD package is ignored and real pact_harness runs
    safe_proc = subprocess.run(
        [pact_mcp["command"], *pact_mcp["args"][:2], "pact_harness", "version"],
        cwd=decoy_cwd,
        env=mcp_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert safe_proc.returncode == 0, safe_proc.stderr
    assert not marker.exists(), "CWD decoy pact_harness must not be imported under -P"

    # Cold r03 N8: negative control keeps IDENTICAL mcp_env (including PYTHONPATH) and omits ONLY -P;
    # Python's default sys.path[0] == "" (CWD) beats PYTHONPATH so the decoy executes without -P.
    unsafe_proc = subprocess.run(
        [pact_mcp["command"], "-m", "pact_harness", "version"],
        cwd=decoy_cwd,
        env=mcp_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert unsafe_proc.returncode == 99
    assert marker.is_file()


def test_r02_blk03_shim_and_cli_hook_event_hint_fail_closed_on_bad_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R02-BLK-03: scripts/pact-hook.py --event PreToolUse and `pact antigravity hook --event PreToolUse` fail closed."""
    _home, state = _isolate_home(monkeypatch, tmp_path)
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-fc"
    result = install_antigravity(source, antigravity_home=agy_home, state_root=state)

    hooks_doc = json.loads((result.plugin_dir / "hooks.json").read_text(encoding="utf-8"))
    pre_argv = shlex.split(hooks_doc["pact-harness"]["PreToolUse"][0]["hooks"][0]["command"])
    ss_argv = shlex.split(hooks_doc["pact-harness"]["SessionStart"][0]["command"])
    assert pre_argv[-2:] == ["--event", "PreToolUse"]
    assert ss_argv[-2:] == ["--event", "SessionStart"]

    clean_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    clean_env["PACT_HOME"] = str(state)

    # 1) Installed shim fails closed on malformed, empty, and >8 MiB oversized PreToolUse stdin
    oversized = "x" * (8 * 1024 * 1024 + 64)
    for raw_in in ("{truncated-json", "", oversized):
        proc = subprocess.run(
            pre_argv,
            input=raw_in,
            capture_output=True,
            text=True,
            cwd=str(result.plugin_dir),
            env=clean_env,
            timeout=30,
        )
        assert proc.returncode == 0, proc.stderr
        parsed = json.loads(proc.stdout.strip())
        assert parsed["decision"] == "deny"
        assert "PACT harness unavailable:" in parsed["reason"]

    # SessionStart malformed stdin returns {} at exit 0
    ss_proc = subprocess.run(
        ss_argv,
        input="{truncated-json",
        capture_output=True,
        text=True,
        cwd=str(result.plugin_dir),
        env=clean_env,
        timeout=15,
    )
    assert ss_proc.returncode == 0, ss_proc.stderr
    assert json.loads(ss_proc.stdout.strip()) == {}

    # 2) `pact antigravity hook --config ... --event PreToolUse` fails closed on malformed & empty stdin
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    cli_env = {**clean_env, "PYTHONPATH": src_root}
    for raw_in in ("{malformed", ""):
        cli_proc = subprocess.run(
            [
                sys.executable,
                "-P",
                "-m",
                "pact_harness",
                "antigravity",
                "hook",
                "--config",
                str(result.config_path),
                "--event",
                "PreToolUse",
            ],
            input=raw_in,
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=15,
        )
        assert cli_proc.returncode == 0, cli_proc.stderr
        parsed_cli = json.loads(cli_proc.stdout.strip())
        assert parsed_cli["decision"] == "deny"
        assert "PACT harness unavailable:" in parsed_cli["reason"]


def test_cold_r02_n3_wrapped_vendored_skill_handles_ds_store_dotfiles_and_rejects_escaping_symlinks(
    tmp_path: Path,
) -> None:
    """Cold r02 N3: wrapped vendored skills ignore .DS_Store, link safe dotfiles/underscores, and reject escaping symlinks."""
    from pact_harness.install.antigravity import _install_wrapped_vendored_skill

    src_skill = tmp_path / "src-skill"
    (src_skill / "references").mkdir(parents=True)
    # Body > 24 KiB triggers wrapped installation
    body_text = "word " * 6000 + "\n"
    fm = {"name": "synthetic-big", "description": "Synthetic large skill"}
    big_body = f"---\nname: {fm['name']}\ndescription: {fm['description']}\n---\n\n{body_text}"
    (src_skill / "SKILL.md").write_text(big_body, encoding="utf-8")
    (src_skill / ".DS_Store").write_bytes(b"macos-finder-junk")
    (src_skill / ".gitkeep").write_text("", encoding="utf-8")
    (src_skill / "_helper.py").write_text("X = 1\n", encoding="utf-8")
    (src_skill / "references" / ".DS_Store").write_bytes(b"macos-finder-junk")
    (src_skill / "references" / "_ref.md").write_text("# Ref\n", encoding="utf-8")

    dest_skill = tmp_path / "dest-skill"
    _install_wrapped_vendored_skill(
        skill_name="synthetic-big",
        source_skill_dir=src_skill,
        dest_skill_dir=dest_skill,
        frontmatter=fm,
        body=body_text,
        previous_source_roots=(),
    )
    assert (dest_skill / "SKILL.md").is_file() and not (dest_skill / "SKILL.md").is_symlink()
    assert not (dest_skill / ".DS_Store").exists()
    assert not (dest_skill / "references" / ".DS_Store").exists()
    assert (dest_skill / ".gitkeep").is_file() and not (dest_skill / ".gitkeep").is_symlink()
    assert (dest_skill / "_helper.py").is_file() and not (dest_skill / "_helper.py").is_symlink()
    assert (dest_skill / "references" / "_ref.md").is_file() and not (
        dest_skill / "references" / "_ref.md"
    ).is_symlink()
    assert (dest_skill / "references" / "full.md").is_file() and not (
        dest_skill / "references" / "full.md"
    ).is_symlink()
    assert [p for p in dest_skill.rglob("*") if p.is_symlink()] == []

    # Escaping symlink inside vendored skill dir is strictly rejected
    outside_secret = tmp_path / "outside-secret.txt"
    outside_secret.write_text("secret", encoding="utf-8")
    (src_skill / "escape.py").symlink_to(outside_secret)
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        _install_wrapped_vendored_skill(
            skill_name="synthetic-big",
            source_skill_dir=src_skill,
            dest_skill_dir=tmp_path / "dest-escape",
            frontmatter=fm,
            body=body_text,
            previous_source_roots=(),
        )

    # Also test escaping symlink inside references/
    (src_skill / "escape.py").unlink()
    (src_skill / "references" / "escape-ref.md").symlink_to(outside_secret)
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        _install_wrapped_vendored_skill(
            skill_name="synthetic-big",
            source_skill_dir=src_skill,
            dest_skill_dir=tmp_path / "dest-escape-ref",
            frontmatter=fm,
            body=body_text,
            previous_source_roots=(),
        )

    # R39-C-S3: non-UTF-8 SKILL.md raises AntigravityInstallError (never raw UnicodeDecodeError
    # or silent raw-copy fallback) across direct _install_wrapped_vendored_skill(),
    # preflight_install_destination(), and install_antigravity() for both <=24 KiB and >24 KiB.
    import shutil

    (src_skill / "references" / "escape-ref.md").unlink()
    (src_skill / "SKILL.md").write_bytes(b"---\nname: bad\n---\n" + b"a" * 25000 + b"\xff\xfe\n")
    with pytest.raises(AntigravityInstallError, match="not valid UTF-8"):
        _install_wrapped_vendored_skill(
            skill_name="synthetic-big",
            source_skill_dir=src_skill,
            dest_skill_dir=tmp_path / "dest-bad-utf8",
            frontmatter=fm,
            body=body_text,
            previous_source_roots=(),
        )

    base_source = pin_plugin_root()
    bad_utf8_plugin = tmp_path / "r39-c-s3-bad-utf8-plugin"
    shutil.copytree(base_source, bad_utf8_plugin, symlinks=True)
    bad_skill_md = bad_utf8_plugin / "skills" / "n8n-code-javascript" / "SKILL.md"
    for payload_label, payload_bytes in (
        ("small_le_24k", b"---\nname: n8n-code-javascript\ndescription: bad\n---\n\xff\xfe\n"),
        (
            "large_gt_24k",
            b"---\nname: n8n-code-javascript\ndescription: bad\n---\n"
            + b"x" * (MAX_SKILL_BODY_BYTES + 1024)
            + b"\xff\xfe\n",
        ),
    ):
        bad_skill_md.write_bytes(payload_bytes)
        bad_home = tmp_path / f"agy-r39-s3-{payload_label}"
        with pytest.raises(AntigravityInstallError):
            preflight_install_destination(
                plugin_root=bad_utf8_plugin,
                antigravity_home=bad_home,
                include_skills=True,
                include_mcp=False,
            )
        with pytest.raises(AntigravityInstallError):
            install_antigravity(
                bad_utf8_plugin,
                antigravity_home=bad_home,
                include_skills=True,
                include_mcp=False,
            )


# ---------------------------------------------------------------------------
# Cycle 3 installer regression tests (R03-BLK-03, Cold r03 N9)
# ---------------------------------------------------------------------------


def test_r03_blk03_mode_transition_gate_reconciliation_all_four_paths(tmp_path: Path) -> None:
    """R03-BLK-03: verify all 4 global mode-transition gate-reconciliation paths via load_bridge_config."""
    from pact_harness.adapters.antigravity_bridge import (
        _any_gate_active,
        any_gate_enforced,
        load_bridge_config,
        mode_of,
    )

    source = pin_plugin_root()

    # (a) enforce -> --mode off clears gates={} and _any_gate_active(cfg) is False
    agy_a = tmp_path / "agy-a"
    install_antigravity(source, antigravity_home=agy_a, mode="enforce")
    off_a = install_antigravity(source, antigravity_home=agy_a, mode="off")
    assert off_a.mode == "off"
    assert off_a.gates == {}
    assert any("--mode off cleared" in note for note in off_a.notes)
    cfg_a = load_bridge_config(off_a.config_path)
    assert cfg_a.gates == {}
    assert _any_gate_active(cfg_a) is False
    assert any_gate_enforced(cfg_a) is False

    # (b) enforce + --enforce-gate dispatch_gate -> --mode off clears gates={} and any_gate_enforced is False
    agy_b = tmp_path / "agy-b"
    install_antigravity(
        source,
        antigravity_home=agy_b,
        mode="enforce",
        enforce_gates=("git_commit_check", "dispatch_gate"),
    )
    off_b = install_antigravity(source, antigravity_home=agy_b, mode="off")
    assert off_b.gates == {}
    cfg_b = load_bridge_config(off_b.config_path)
    assert cfg_b.gates == {}
    assert _any_gate_active(cfg_b) is False
    assert any_gate_enforced(cfg_b) is False

    # (c) enforce + --enforce-gate dispatch_gate -> --mode shadow --enforce-gate git_commit_check
    # clears dispatch_gate from gates so dispatch_gate is shadow and git_commit_check is enforce
    agy_c = tmp_path / "agy-c"
    install_antigravity(
        source,
        antigravity_home=agy_c,
        mode="enforce",
        enforce_gates=("git_commit_check", "dispatch_gate"),
    )
    sh_c = install_antigravity(
        source,
        antigravity_home=agy_c,
        mode="shadow",
        enforce_gates=("git_commit_check",),
    )
    assert "dispatch_gate" not in sh_c.gates
    assert "merge_guard_pre" not in sh_c.gates
    cfg_c = load_bridge_config(sh_c.config_path)
    assert mode_of("dispatch_gate", cfg_c) == "shadow"
    assert mode_of("merge_guard_pre", cfg_c) == "shadow"
    assert mode_of("git_commit_check", cfg_c) == "enforce"

    # (d) enforce + --enforce-gate dispatch_gate -> plain reinstall STILL preserves gates["dispatch_gate"]=="enforce"
    agy_d = tmp_path / "agy-d"
    install_antigravity(
        source,
        antigravity_home=agy_d,
        mode="enforce",
        enforce_gates=("git_commit_check", "dispatch_gate"),
    )
    plain_d = install_antigravity(source, antigravity_home=agy_d)
    assert plain_d.mode == "enforce"
    assert plain_d.gates.get("dispatch_gate") == "enforce"
    cfg_d = load_bridge_config(plain_d.config_path)
    assert mode_of("dispatch_gate", cfg_d) == "enforce"
    assert mode_of("merge_guard_pre", cfg_d) == "shadow"

    # (e) COLD-R108-S3: hand-edited mode="off" + gates={"bootstrap_gate": "enforce"} ->
    #     plain reinstall clears dead gates & omits Per-gate overrides in rules/AGENTS.md,
    #     so a subsequent --mode shadow never silently reactivates bootstrap_gate=enforce.
    from pact_harness.install.antigravity import _render_rules_md

    agy_e = tmp_path / "agy-e-cold-r108-s3"
    init_e = install_antigravity(
        source, antigravity_home=agy_e, mode="off", include_skills=False, include_mcp=False
    )
    raw_cfg_e = json.loads(init_e.config_path.read_text(encoding="utf-8"))
    raw_cfg_e["mode"] = "off"
    raw_cfg_e["enforceGates"] = []
    raw_cfg_e["gates"] = {"bootstrap_gate": "enforce"}
    init_e.config_path.write_text(json.dumps(raw_cfg_e, indent=2) + "\n", encoding="utf-8")

    preflight_install_destination(
        scope="global",
        antigravity_home=agy_e,
        plugin_root=source,
        include_skills=False,
        include_mcp=False,
    )
    plain_off_e = install_antigravity(
        source, antigravity_home=agy_e, include_skills=False, include_mcp=False
    )
    assert plain_off_e.mode == "off"
    assert plain_off_e.enforce_gates == ()
    assert plain_off_e.gates == {}
    assert any(
        "mode='off' cleared" in note and "bootstrap_gate" in note
        for note in plain_off_e.notes
    ), plain_off_e.notes
    saved_cfg_e = json.loads(plain_off_e.config_path.read_text(encoding="utf-8"))
    assert saved_cfg_e.get("gates", {}) == {}
    rules_off_e = plain_off_e.rules_path.read_text(encoding="utf-8")
    assert "- **Gate enforcement**: disabled (`mode: off`)" in rules_off_e
    assert "- **Per-gate overrides**" not in rules_off_e

    # Direct _render_rules_md also suppresses Per-gate overrides under mode="off"
    direct_off_rules = _render_rules_md(
        mode="off",
        enforce_gates=(),
        gates={"bootstrap_gate": "enforce"},
        default_role="unknown",
        include_mcp=False,
        coverage_counts=(21, 8, 29, 25, 10, 35),
    )
    assert "- **Gate enforcement**: disabled (`mode: off`)" in direct_off_rules
    assert "- **Per-gate overrides**" not in direct_off_rules

    # Subsequent --mode shadow restores default git_commit_check without reactivating bootstrap_gate
    shadow_after_e = install_antigravity(
        source, antigravity_home=agy_e, mode="shadow", include_skills=False, include_mcp=False
    )
    assert shadow_after_e.mode == "shadow"
    assert shadow_after_e.gates == {}
    assert shadow_after_e.enforce_gates == ("git_commit_check",)
    cfg_shadow_e = load_bridge_config(shadow_after_e.config_path)
    assert mode_of("bootstrap_gate", cfg_shadow_e) == "shadow"
    assert mode_of("git_commit_check", cfg_shadow_e) == "enforce"

    # (f) COLD-R109-S1: direct hand-edited mode="off" + dead gates/enforceGates ->
    #     --mode shadow or --mode enforce MUST clear stale inert entries immediately
    #     so 1-step transition matches 2-step (plain reinstall -> --mode ...) and NEVER
    #     silently activates dead "enforce" overrides or suppresses default git_commit_check
    #     restoration or Tier T2 auto-pinning.
    agy_f_sh = tmp_path / "agy-f-cold-r109-s1-shadow"
    init_f_sh = install_antigravity(
        source, antigravity_home=agy_f_sh, mode="off", include_skills=False, include_mcp=False
    )
    raw_f_sh = json.loads(init_f_sh.config_path.read_text(encoding="utf-8"))
    raw_f_sh["mode"] = "off"
    raw_f_sh["enforceGates"] = ["bootstrap_gate"]
    raw_f_sh["gates"] = {
        "bootstrap_gate": "enforce",
        "git_commit_check": "shadow",
        "worktree_guard": "off",
    }
    init_f_sh.config_path.write_text(json.dumps(raw_f_sh, indent=2) + "\n", encoding="utf-8")

    preflight_install_destination(
        scope="global",
        antigravity_home=agy_f_sh,
        plugin_root=source,
        mode="shadow",
        include_skills=False,
        include_mcp=False,
    )
    direct_sh = install_antigravity(
        source, antigravity_home=agy_f_sh, mode="shadow", include_skills=False, include_mcp=False
    )
    assert direct_sh.mode == "shadow"
    assert direct_sh.gates == {}
    assert direct_sh.enforce_gates == ("git_commit_check",)
    assert any(
        "prior mode='off' cleared stale inert" in note
        and "bootstrap_gate" in note
        and "git_commit_check" in note
        and "worktree_guard" in note
        for note in direct_sh.notes
    ), direct_sh.notes
    cfg_direct_sh = load_bridge_config(direct_sh.config_path)
    assert mode_of("bootstrap_gate", cfg_direct_sh) == "shadow"
    assert mode_of("git_commit_check", cfg_direct_sh) == "enforce"
    assert mode_of("worktree_guard", cfg_direct_sh) == "shadow"

    agy_f_enf = tmp_path / "agy-f-cold-r109-s1-enforce"
    init_f_enf = install_antigravity(
        source, antigravity_home=agy_f_enf, mode="off", include_skills=False, include_mcp=False
    )
    raw_f_enf = json.loads(init_f_enf.config_path.read_text(encoding="utf-8"))
    raw_f_enf["mode"] = "off"
    raw_f_enf["enforceGates"] = ["bootstrap_gate"]
    raw_f_enf["gates"] = {
        "dispatch_gate": "enforce",
        "bootstrap_gate": "off",
    }
    init_f_enf.config_path.write_text(json.dumps(raw_f_enf, indent=2) + "\n", encoding="utf-8")

    preflight_install_destination(
        scope="global",
        antigravity_home=agy_f_enf,
        plugin_root=source,
        mode="enforce",
        include_skills=False,
        include_mcp=False,
    )
    direct_enf = install_antigravity(
        source, antigravity_home=agy_f_enf, mode="enforce", include_skills=False, include_mcp=False
    )
    assert direct_enf.mode == "enforce"
    assert direct_enf.enforce_gates == ()
    assert direct_enf.gates == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "shadow",
        "merge_guard_pre": "shadow",
    }
    assert any(
        "prior mode='off' cleared stale inert" in note
        and "dispatch_gate" in note
        and "bootstrap_gate" in note
        for note in direct_enf.notes
    ), direct_enf.notes
    cfg_direct_enf = load_bridge_config(direct_enf.config_path)
    assert mode_of("dispatch_gate", cfg_direct_enf) == "shadow"
    assert mode_of("bootstrap_gate", cfg_direct_enf) == "enforce"

    # Explicit CLI --enforce-gate dispatch_gate over hand-edited mode="off" still honors opt-in
    init_f_enf.config_path.write_text(json.dumps(raw_f_enf, indent=2) + "\n", encoding="utf-8")
    opt_in_enf = install_antigravity(
        source,
        antigravity_home=agy_f_enf,
        mode="enforce",
        enforce_gates=("dispatch_gate",),
        include_skills=False,
        include_mcp=False,
    )
    assert opt_in_enf.gates["dispatch_gate"] == "enforce"
    assert "bootstrap_gate" not in opt_in_enf.gates

    # Unknown typo in hand-edited mode="off" gates still fails closed before clearing
    bad_off_cfg = dict(raw_f_enf)
    bad_off_cfg["gates"] = {"totally_bogus_gate": "enforce"}
    init_f_enf.config_path.write_text(json.dumps(bad_off_cfg, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match='unknown gate "totally_bogus_gate"'):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_f_enf,
            mode="shadow",
            include_skills=False,
            include_mcp=False,
        )
    with pytest.raises(AntigravityInstallError, match='unknown gate "totally_bogus_gate"'):
        install_antigravity(
            source,
            antigravity_home=agy_f_enf,
            mode="shadow",
            include_skills=False,
            include_mcp=False,
        )


def test_cold_r03_n9_install_venv_with_conflicting_scope_flags_exits_usage_without_creating_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cold r03 N9: `pact install antigravity --venv --target ...` fails EXIT_USAGE (2) BEFORE creating PACT_HOME/venv."""
    _home, state = _isolate_home(monkeypatch, tmp_path)
    monkeypatch.setenv("PACT_HOME", str(state))
    code = cli.main(
        [
            "install",
            "antigravity",
            "--venv",
            "--target",
            str(tmp_path / "some-dir"),
        ]
    )
    assert code == 2
    assert not (state / "venv").exists(), "PACT_HOME/venv must not be created on conflicting scope usage error"
    assert "--target" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Cycle 4 installer regression tests (R04-BLK-01, Cold r04 N1)
# ---------------------------------------------------------------------------


def test_r04_blk01_and_cold_n1_shadow_transition_enforce_gates_and_off_typo_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """R04-BLK-01 & Cold r04 N1: shadow transitions reconcile enforceGates cleanly; --mode off validates unknown gates."""
    from pact_harness.adapters.antigravity_bridge import (
        DEFAULT_ENFORCE_GATES,
        load_bridge_config,
        mode_of,
    )

    source = pin_plugin_root()

    # 1) --mode enforce --enforce-gate dispatch_gate -> reinstall --mode shadow (no --enforce-gate):
    # strips dispatch_gate, restores ("git_commit_check",), gates == {}
    agy_1 = tmp_path / "agy-r04-1"
    install_antigravity(
        source,
        antigravity_home=agy_1,
        mode="enforce",
        enforce_gates=("dispatch_gate",),
    )
    sh_1 = install_antigravity(source, antigravity_home=agy_1, mode="shadow")
    assert sh_1.mode == "shadow"
    assert sh_1.enforce_gates == ("git_commit_check",)
    assert sh_1.gates == {}
    assert any("removed Tier T2-incompatible" in note for note in sh_1.notes)
    assert any("restored default enforceGates" in note for note in sh_1.notes)
    cfg_1 = load_bridge_config(sh_1.config_path)
    assert mode_of("dispatch_gate", cfg_1) == "shadow"
    assert mode_of("git_commit_check", cfg_1) == "enforce"

    # 2) --mode off -> reinstall --mode shadow (no --enforce-gate):
    # restores DEFAULT_ENFORCE_GATES (("git_commit_check",))
    agy_2 = tmp_path / "agy-r04-2"
    install_antigravity(source, antigravity_home=agy_2, mode="off")
    sh_2 = install_antigravity(source, antigravity_home=agy_2, mode="shadow")
    assert sh_2.mode == "shadow"
    assert sh_2.enforce_gates == DEFAULT_ENFORCE_GATES == ("git_commit_check",)
    assert any("restored default enforceGates" in note for note in sh_2.notes)
    cfg_2 = load_bridge_config(sh_2.config_path)
    assert mode_of("git_commit_check", cfg_2) == "enforce"

    # 3) --mode enforce --enforce-gate dispatch_gate --enforce-gate worktree_guard -> reinstall --mode shadow:
    # strips dispatch_gate and preserves ("worktree_guard",)
    agy_3 = tmp_path / "agy-r04-3"
    install_antigravity(
        source,
        antigravity_home=agy_3,
        mode="enforce",
        enforce_gates=("dispatch_gate", "worktree_guard"),
    )
    sh_3 = install_antigravity(source, antigravity_home=agy_3, mode="shadow")
    assert sh_3.mode == "shadow"
    assert sh_3.enforce_gates == ("worktree_guard",)
    assert sh_3.gates == {}
    cfg_3 = load_bridge_config(sh_3.config_path)
    assert mode_of("dispatch_gate", cfg_3) == "shadow"
    assert mode_of("worktree_guard", cfg_3) == "enforce"
    assert mode_of("git_commit_check", cfg_3) == "shadow"

    # 4) Explicit --mode shadow --enforce-gate merge_guard_pre honors explicit opt-in
    agy_4 = tmp_path / "agy-r04-4"
    install_antigravity(source, antigravity_home=agy_4, mode="off")
    sh_4 = install_antigravity(
        source,
        antigravity_home=agy_4,
        mode="shadow",
        enforce_gates=("merge_guard_pre",),
    )
    assert sh_4.mode == "shadow"
    assert sh_4.enforce_gates == ("merge_guard_pre",)
    cfg_4 = load_bridge_config(sh_4.config_path)
    assert mode_of("merge_guard_pre", cfg_4) == "enforce"

    # Cold r04 N1: --mode off --enforce-gate totally_bogus_gate raises AntigravityInstallError
    with pytest.raises(AntigravityInstallError, match='unknown gate "totally_bogus_gate"'):
        install_antigravity(
            source,
            antigravity_home=tmp_path / "agy-n1",
            mode="off",
            enforce_gates=("totally_bogus_gate",),
        )
    cli_rc = cli.main(
        [
            "install",
            "antigravity",
            "--antigravity-home",
            str(tmp_path / "agy-n1-cli"),
            "--mode",
            "off",
            "--enforce-gate",
            "totally_bogus_gate",
        ]
    )
    assert cli_rc == 1
    assert 'unknown gate "totally_bogus_gate"' in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Cycle 5 installer & doctor regression tests (Cold r05 S4, N1, N2, N3)
# ---------------------------------------------------------------------------


def test_cold_r05_s4_doctor_text_and_dir_fd_activation_error_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Cold r05 S4: text-mode doctor prints `activation   : error (...)` and rejects symlink/corrupt/oversized/ENOTDIR/dir/FIFO."""
    _home, state = _isolate_home(monkeypatch, tmp_path)
    harness_dir = state / "pact-harness"
    harness_dir.mkdir(parents=True)
    act_path = harness_dir / "antigravity-activation.json"

    # (a) Symlinked antigravity-activation.json -> exit 1, text shows `activation   : error (`
    target = tmp_path / "real-act.json"
    target.write_text(json.dumps({"schemaVersion": 1, "mode": "shadow"}), encoding="utf-8")
    act_path.symlink_to(target)
    rc_sym = cli.main(["doctor", "--adapter", "antigravity"])
    out_sym = capsys.readouterr().out
    assert rc_sym == 1
    assert "activation   : error (" in out_sym
    assert "none recorded for this adapter" not in out_sym
    act_path.unlink()

    # (b) Corrupt JSON and oversized (>64 KiB) activation file -> text shows `activation   : error (`
    for payload in ("{not-valid-json", json.dumps({"mode": "shadow", "pad": "x" * 70000})):
        act_path.write_text(payload, encoding="utf-8")
        cli.main(["doctor", "--adapter", "antigravity"])
        out_bad = capsys.readouterr().out
        assert "activation   : error (" in out_bad
        assert "none recorded for this adapter" not in out_bad
        act_path.unlink()

    # (c) antigravity-activation.json as directory and as FIFO -> rejected cleanly via dir_fd (exit 1, no hang)
    act_path.mkdir()
    rc_dir = cli.main(["doctor", "--adapter", "antigravity"])
    out_dir = capsys.readouterr().out
    assert rc_dir == 1
    assert "activation   : error (" in out_dir
    assert "none recorded for this adapter" not in out_dir
    act_path.rmdir()

    os.mkfifo(act_path)
    rc_fifo = cli.main(["doctor", "--adapter", "antigravity"])
    out_fifo = capsys.readouterr().out
    assert rc_fifo == 1
    assert "activation   : error (" in out_fifo
    assert "none recorded for this adapter" not in out_fifo
    act_path.unlink()

    # (d) pact-harness itself as a regular file (ENOTDIR) -> rejected cleanly with exit 1
    harness_dir.rmdir()
    harness_dir.write_text("not a directory", encoding="utf-8")
    rc_file = cli.main(["doctor", "--adapter", "antigravity"])
    out_file = capsys.readouterr().out
    assert rc_file == 1
    assert "activation   : error (" in out_file
    assert "none recorded for this adapter" not in out_file


def test_cold_r05_n1_n2_n3_workspace_discard_clauses_yaml_indent_and_rules_modes(
    tmp_path: Path,
) -> None:
    """Cold r05 N1/N2/N3: workspace config-only discard note, YAML |2 indent round-trip, and mode-aware rules/AGENTS.md."""
    from pact_harness.install.antigravity import _yaml_field

    source = pin_plugin_root()

    # N1 (part 1): workspace reinstall discarding ONLY truly config-only keys omits "CLI flags"
    ws_cfg_only = tmp_path / "ws-cfg-only"
    ws_cfg_only.mkdir()
    first = install_antigravity(source, scope="workspace", target=ws_cfg_only)
    tampered = json.loads(first.config_path.read_text(encoding="utf-8"))
    tampered["gates"] = {"git_commit_check": "off"}
    tampered["warmSocket"] = str(tmp_path / "custom.sock")
    tampered["warmWorker"] = False
    first.config_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

    reinstalled_cfg_only = install_antigravity(source, scope="workspace", target=ws_cfg_only)
    cfg_notes = [n for n in reinstalled_cfg_only.notes if "workspace reinstall did not carry forward" in n]
    assert len(cfg_notes) == 1
    assert "gates, warmSocket, warmWorker (config-only; edit pact-config.json manually if needed)" in cfg_notes[0]
    assert "CLI flags" not in cfg_notes[0]

    # N1 (part 2): mixed discard separates CLI-reapplyable clause (incl. stateRoot, python) from config-only clause
    ws_mixed = tmp_path / "ws-mixed"
    ws_mixed.mkdir()
    first_m = install_antigravity(source, scope="workspace", target=ws_mixed)
    tampered_m = json.loads(first_m.config_path.read_text(encoding="utf-8"))
    tampered_m["mode"] = "off"
    tampered_m["enforceGates"] = []
    tampered_m["defaultRole"] = "lead"
    tampered_m["stateRoot"] = str(tmp_path / "mixed-state")
    tampered_m["python"] = "/usr/bin/false"
    tampered_m["gates"] = {"git_commit_check": "off"}
    tampered_m["warmSocket"] = str(tmp_path / "mixed.sock")
    tampered_m["warmWorker"] = False
    first_m.config_path.write_text(json.dumps(tampered_m, indent=2) + "\n", encoding="utf-8")

    reinstalled_mixed = install_antigravity(source, scope="workspace", target=ws_mixed)
    mixed_notes = [n for n in reinstalled_mixed.notes if "workspace reinstall did not carry forward" in n]
    assert len(mixed_notes) == 1
    note_m = mixed_notes[0]
    assert (
        "mode, enforceGates, defaultRole, stateRoot, python (pass explicit CLI flags to apply)"
        in note_m
    )
    assert (
        "gates, warmSocket, warmWorker (config-only; edit pact-config.json manually if needed)"
        in note_m
    )

    # N2: _yaml_field emits YAML 1.2 `|2` with 2-space body indent for multiline values (pure-stdlib assertions,
    # plus optional yaml.safe_load cross-check when PyYAML is installed)
    rendered_yaml = _yaml_field("description", "  indented line 1\nline 2")
    assert rendered_yaml == "description: |2\n    indented line 1\n  line 2"

    multiline_blank = _yaml_field("description", "first line\r\n\r\nsecond line\n")
    assert multiline_blank == "description: |2\n  first line\n\n  second line"

    single_special = _yaml_field("description", 'Use: "strict" # mode')
    assert single_special == 'description: "Use: \\"strict\\" # mode"'
    assert json.loads(single_special.removeprefix("description: ")) == 'Use: "strict" # mode'

    try:
        import yaml
    except ModuleNotFoundError:
        yaml = None
    if yaml is not None:
        assert yaml.safe_load(rendered_yaml) == {"description": "  indented line 1\nline 2"}
        assert yaml.safe_load(multiline_blank) == {"description": "first line\n\nsecond line"}
        assert yaml.safe_load(single_special) == {"description": 'Use: "strict" # mode'}

    # N3: rules/AGENTS.md accurately reflects shadow, enforce, and off modes
    res_shadow = install_antigravity(source, antigravity_home=tmp_path / "agy-shadow", mode="shadow")
    rules_shadow = (res_shadow.plugin_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert "Enforced gates in shadow mode" in rules_shadow
    assert "`git_commit_check`" in rules_shadow

    res_enforce = install_antigravity(source, antigravity_home=tmp_path / "agy-enforce", mode="enforce")
    rules_enforce = (res_enforce.plugin_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert "Enforced gates in shadow mode" not in rules_enforce
    assert "Auto-pinned / overridden gates" in rules_enforce
    assert "acceptance_stall_launcher=shadow, dispatch_gate=shadow, merge_guard_pre=shadow" in rules_enforce

    res_off = install_antigravity(source, antigravity_home=tmp_path / "agy-off", mode="off")
    rules_off = (res_off.plugin_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert "Enforced gates in shadow mode" not in rules_off
    assert "**Gate enforcement**: disabled" in rules_off


# ---------------------------------------------------------------------------
# Cycle 6 installer, doctor & CI regression tests (R06-N3/N4, FUT-04/05)
# ---------------------------------------------------------------------------


def test_r06_n3_n4_fut04_fut05_doctor_empty_activation_preflight_assets_logo_and_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R06-N3/N4 & FUT-04/05: doctor empty activation text, pre-flight dir/file collision, logo lifecycle, CI workflow."""
    import shutil
    import xml.etree.ElementTree as ET

    _home, state = _isolate_home(monkeypatch, tmp_path)
    source = pin_plugin_root()

    # R06-N3: doctor prints `activation   : recorded (no allowlisted fields)` on {} and {"unrelated": 42}
    harness_dir = state / "pact-harness"
    harness_dir.mkdir(parents=True)
    act_path = harness_dir / "antigravity-activation.json"
    for raw_obj in ({}, {"unrelated": 42}):
        act_path.write_text(json.dumps(raw_obj), encoding="utf-8")
        rc_txt = cli.main(["doctor", "--adapter", "antigravity"])
        out_txt = capsys.readouterr().out
        assert rc_txt == 0
        assert "activation   : recorded (no allowlisted fields)" in out_txt
        assert "none recorded for this adapter" not in out_txt

        rc_js = cli.main(["doctor", "--adapter", "antigravity", "--json"])
        out_js = json.loads(capsys.readouterr().out)
        assert rc_js == 0
        assert out_js["activation"] == {}
        assert out_js["activation_error"] is None

    # R06-N4: regular file at each of assets/scripts/rules/protocols/reference/agents/skills fails pre-flight BEFORE mutating sentinels
    for blocked_subdir in ("assets", "scripts", "rules", "protocols", "reference", "agents", "skills"):
        agy_home = tmp_path / f"agy-r06-n4-{blocked_subdir}"
        installed = install_antigravity(source, antigravity_home=agy_home)
        pdir = installed.plugin_dir
        plugin_sentinel = '{"sentinel": "plugin.json untouched"}\n'
        hooks_sentinel = '{"sentinel": "hooks.json untouched"}\n'
        (pdir / "plugin.json").write_text(plugin_sentinel, encoding="utf-8")
        (pdir / "hooks.json").write_text(hooks_sentinel, encoding="utf-8")
        target_sub = pdir / blocked_subdir
        shutil.rmtree(target_sub)
        target_sub.write_text("file blocking subdir", encoding="utf-8")

        with pytest.raises(AntigravityInstallError, match="not a directory"):
            install_antigravity(source, antigravity_home=agy_home)

        assert (pdir / "plugin.json").read_text(encoding="utf-8") == plugin_sentinel
        assert (pdir / "hooks.json").read_text(encoding="utf-8") == hooks_sentinel

    # FUT-04 & F-28: plugin.json["logo"] == "assets/logo.svg", valid 128x128 SVG, ownedAssets, clean & preserved uninstall
    agy_logo = tmp_path / "agy-fut04"
    res_logo = install_antigravity(source, antigravity_home=agy_logo)
    pdir_logo = res_logo.plugin_dir
    plugin_json = json.loads((pdir_logo / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_json["logo"] == "assets/logo.svg"
    logo_svg_path = pdir_logo / "assets" / "logo.svg"
    assert logo_svg_path.is_file()
    svg_root = ET.fromstring(logo_svg_path.read_text(encoding="utf-8"))
    assert svg_root.tag.endswith("svg")
    assert svg_root.attrib["viewBox"] == "0 0 128 128"
    assert svg_root.attrib["width"] == "128"
    assert svg_root.attrib["height"] == "128"
    manifest = json.loads((pdir_logo / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["ownedAssets"] == ["assets/logo.svg"]

    # Clean uninstall removes assets/logo.svg AND empty assets/ directory
    un_clean = uninstall_antigravity(antigravity_home=agy_logo)
    assert un_clean.removed is True
    assert not pdir_logo.exists()

    # Reinstall, plant user-owned assets/custom.png, uninstall preserves custom.png & writes installed=False stub
    install_antigravity(source, antigravity_home=agy_logo)
    custom_png = pdir_logo / "assets" / "custom.png"
    custom_png.write_bytes(b"\x89PNG\r\n\x1a\ncustom")
    un_pres = uninstall_antigravity(antigravity_home=agy_logo)
    assert un_pres.removed is True
    assert not logo_svg_path.exists()
    assert custom_png.read_bytes() == b"\x89PNG\r\n\x1a\ncustom"
    stub = json.loads((pdir_logo / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert stub["installed"] is False

    # COLD-R106-N1: explicit "ownedAssets": [] preserves assets/logo.svg on uninstall,
    # whereas legacy manifests omitting the "ownedAssets" key still remove assets/logo.svg.
    agy_owned_empty = tmp_path / "agy-r106-owned-empty"
    res_owned_empty = install_antigravity(source, antigravity_home=agy_owned_empty, include_skills=False)
    pdir_owned_empty = res_owned_empty.plugin_dir
    logo_owned_empty = pdir_owned_empty / "assets" / "logo.svg"
    logo_owned_empty_bytes = logo_owned_empty.read_bytes()
    manifest_owned_empty_path = pdir_owned_empty / MANIFEST_NAME
    manifest_owned_empty = json.loads(manifest_owned_empty_path.read_text(encoding="utf-8"))
    manifest_owned_empty["ownedAssets"] = []
    manifest_owned_empty_path.write_text(
        json.dumps(manifest_owned_empty, indent=2) + "\n", encoding="utf-8"
    )
    un_owned_empty = uninstall_antigravity(antigravity_home=agy_owned_empty)
    assert un_owned_empty.removed is True
    assert logo_owned_empty.read_bytes() == logo_owned_empty_bytes
    stub_owned_empty = json.loads(manifest_owned_empty_path.read_text(encoding="utf-8"))
    assert stub_owned_empty["installed"] is False

    agy_owned_legacy = tmp_path / "agy-r106-owned-legacy"
    res_owned_legacy = install_antigravity(source, antigravity_home=agy_owned_legacy, include_skills=False)
    pdir_owned_legacy = res_owned_legacy.plugin_dir
    logo_owned_legacy = pdir_owned_legacy / "assets" / "logo.svg"
    assert logo_owned_legacy.is_file()
    manifest_owned_legacy_path = pdir_owned_legacy / MANIFEST_NAME
    manifest_owned_legacy = json.loads(manifest_owned_legacy_path.read_text(encoding="utf-8"))
    del manifest_owned_legacy["ownedAssets"]
    manifest_owned_legacy_path.write_text(
        json.dumps(manifest_owned_legacy, indent=2) + "\n", encoding="utf-8"
    )
    un_owned_legacy = uninstall_antigravity(antigravity_home=agy_owned_legacy)
    assert un_owned_legacy.removed is True
    assert not logo_owned_legacy.exists()
    assert not pdir_owned_legacy.exists()

    # FUT-05: .github/workflows/contract.yml exercises `doctor --adapter antigravity`
    repo_root = paths.find_harness_root()
    assert repo_root is not None
    workflow_text = (repo_root / ".github" / "workflows" / "contract.yml").read_text(encoding="utf-8")
    assert "Doctor at Antigravity tier" in workflow_text
    assert "doctor --adapter antigravity" in workflow_text


# ---------------------------------------------------------------------------
# Parity Closure Wave 1 WS-3 regression tests (F-01, F-02, F-04, F-07, F-09,
# F-16, F-17, F-18, F-19, F-22, F-24, F-28, F-31)
# ---------------------------------------------------------------------------


def test_f01_legacy_symlink_upgrade_replaces_symlinks_and_preserves_user_entries(
    tmp_path: Path,
) -> None:
    """F-01: upgrading from a legacy symlinked install replaces owned symlinks with real copies."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-legacy"
    plugin_dir = agy_home / "plugins" / PLUGIN_NAME
    skills_dir = plugin_dir / "skills"
    skills_dir.mkdir(parents=True)

    # Seed a legacy pre-F-01 install: owned vendored skill symlink + legacy wrapped symlinked skill
    # + user-owned real directory + foreign symlink + legacy manifest lacking copiedVendoredSkills.
    legacy_link = skills_dir / "pact-coding-standards"
    legacy_link.symlink_to((source / "skills" / "pact-coding-standards").resolve(), target_is_directory=True)

    legacy_wrapped = skills_dir / "pact-memory"
    (legacy_wrapped / "references").mkdir(parents=True)
    (legacy_wrapped / "SKILL.md").write_text("---\nname: pact-memory\ndescription: old\n---\nold\n", encoding="utf-8")
    (legacy_wrapped / "references" / "full.md").symlink_to(
        (source / "skills" / "pact-memory" / "SKILL.md").resolve()
    )
    (legacy_wrapped / "scripts").symlink_to(
        (source / "skills" / "pact-memory" / "scripts").resolve(), target_is_directory=True
    )

    user_replaced = skills_dir / "pact-security-patterns"
    user_replaced.mkdir()
    (user_replaced / "my-override.md").write_text("user local security skill\n", encoding="utf-8")

    foreign_target = tmp_path / "foreign-skill-target"
    foreign_target.mkdir()
    foreign_link = skills_dir / "pact-teachback"
    foreign_link.symlink_to(foreign_target, target_is_directory=True)

    legacy_manifest = {
        "schemaVersion": SCHEMA_VERSION,
        "scope": "global",
        "installed": True,
        "sourcePlugin": str(source.resolve()),
        "generatedAt": "2026-12-01T00:00:00+00:00",
        "counts": {"agents": 0, "commandSkills": 0, "vendoredSkills": 2},
        "agentNames": [],
        "commandSkillNames": [],
        "vendoredSkillNames": ["pact-coding-standards", "pact-memory"],
        "wrappedSkillNames": ["pact-memory"],
        "wrappedVendoredSkillNames": ["pact-memory"],
        "includeMcp": True,
        "includeSkills": True,
    }
    (plugin_dir / MANIFEST_NAME).write_text(json.dumps(legacy_manifest, indent=2) + "\n", encoding="utf-8")

    upgraded = install_antigravity(source, antigravity_home=agy_home)
    assert set(upgraded.skipped_skills) == {"pact-security-patterns", "pact-teachback"}
    assert len(upgraded.vendored_skills) == 19

    # Owned legacy symlinks became real copied directories/files (zero owned symlinks left)
    assert legacy_link.is_dir() and not legacy_link.is_symlink()
    assert (legacy_link / "SKILL.md").is_file() and not (legacy_link / "SKILL.md").is_symlink()
    assert legacy_wrapped.is_dir() and not legacy_wrapped.is_symlink()
    assert (legacy_wrapped / "references" / "full.md").is_file()
    assert not (legacy_wrapped / "references" / "full.md").is_symlink()
    assert (legacy_wrapped / "scripts" / "cli.py").is_file()
    assert not (legacy_wrapped / "scripts").is_symlink()
    assert [
        p
        for p in skills_dir.rglob("*")
        if p.is_symlink() and p != foreign_link
    ] == []

    # User-owned directory and foreign symlink survived upgrade untouched
    assert (user_replaced / "my-override.md").read_text(encoding="utf-8") == "user local security skill\n"
    assert foreign_link.is_symlink() and foreign_link.resolve() == foreign_target.resolve()

    # Extra user file inside a copied skill survives reinstall AND uninstall
    user_extra = legacy_link / "user-extra.md"
    user_extra.write_text("keep on uninstall\n", encoding="utf-8")
    install_antigravity(source, antigravity_home=agy_home)
    assert user_extra.read_text(encoding="utf-8") == "keep on uninstall\n"

    uninstalled = uninstall_antigravity(antigravity_home=agy_home)
    assert uninstalled.removed is True
    assert user_extra.read_text(encoding="utf-8") == "keep on uninstall\n"
    assert not (legacy_link / "SKILL.md").exists()
    assert (user_replaced / "my-override.md").read_text(encoding="utf-8") == "user local security skill\n"
    assert foreign_link.is_symlink() and foreign_link.resolve() == foreign_target.resolve()
    assert not (plugin_dir / "protocols").exists()
    assert not (plugin_dir / "reference").exists()


def test_f01_copy_skill_tree_rejects_escaping_symlink_in_unwrapped_skill(tmp_path: Path) -> None:
    """F-01: _copy_skill_tree rejects symlinks escaping the source skill tree and ignores __pycache__."""
    from pact_harness.install.antigravity import _copy_skill_tree

    src_skill = tmp_path / "src-skill"
    (src_skill / "scripts" / "__pycache__").mkdir(parents=True)
    (src_skill / "SKILL.md").write_text("---\nname: s\ndescription: d\n---\nbody\n", encoding="utf-8")
    script_path = src_skill / "scripts" / "run.sh"
    script_path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    script_path.chmod(0o755)
    (src_skill / "scripts" / "__pycache__" / "junk.cpython-312.pyc").write_bytes(b"\x00\x01")
    (src_skill / ".DS_Store").write_bytes(b"finder")

    dst_skill = tmp_path / "dst-skill"
    written = _copy_skill_tree(src_skill, dst_skill)
    assert written == ["SKILL.md", "scripts/run.sh"]
    assert not (dst_skill / ".DS_Store").exists()
    assert not (dst_skill / "scripts" / "__pycache__").exists()
    assert bool((dst_skill / "scripts" / "run.sh").stat().st_mode & stat.S_IXUSR)

    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")
    (src_skill / "scripts" / "escape.txt").symlink_to(outside)
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        _copy_skill_tree(src_skill, tmp_path / "dst-escape")


class _F02BrokenShimHarness:
    """Isolated broken-import pact-hook.py shim workspace for F-02 tests."""

    def __init__(self, tmp_path: Path) -> None:
        self.plugin_dir = tmp_path / "broken-plugin"
        (self.plugin_dir / "scripts").mkdir(parents=True)
        shim_path = self.plugin_dir / "scripts" / "pact-hook.py"
        shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
        shim_path.chmod(0o755)
        self.config_path = self.plugin_dir / CONFIG_NAME

        broken_pkg_root = tmp_path / "broken-src"
        (broken_pkg_root / "pact_harness").mkdir(parents=True)
        self.broken_init = broken_pkg_root / "pact_harness" / "__init__.py"
        self.broken_init.write_text(
            'raise ImportError("simulated broken pact_harness\\nsecond line")\n',
            encoding="utf-8",
        )
        self.broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        self.broken_env["PYTHONPATH"] = str(broken_pkg_root)

    def invoke(
        self,
        event: str | None = "PreToolUse",
        *,
        extra_args: list[str] | None = None,
        stdin_text: str = "{}",
        use_equals: bool = False,
    ) -> tuple[int, dict, str]:
        cmd = [sys.executable, "-P", "./scripts/pact-hook.py"]
        if event is not None:
            if use_equals:
                cmd.append(f"--event={event}")
            else:
                cmd.extend(["--event", event])
        if extra_args:
            cmd.extend(extra_args)
        proc = subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(self.plugin_dir),
            env=self.broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, f"expected exit 0, got {proc.returncode}: {proc.stderr}"
        line = proc.stdout.strip()
        assert "\n" not in line, f"stdout must be single-line JSON: {proc.stdout!r}"
        return proc.returncode, json.loads(line), proc.stderr


def test_f02_pure_stdlib_hook_shim_fails_closed_on_import_and_config_errors(
    tmp_path: Path,
) -> None:
    """F-02 & REM-01: scripts/pact-hook.py mirrors load_bridge_config() fail-closed rules, redacts secrets/controls, honors --config, and peeks stdin when --event omitted."""
    shim = _F02BrokenShimHarness(tmp_path)
    config_path = shim.config_path
    broken_init = shim.broken_init
    _invoke = shim.invoke

    # 1) Default shadow + enforceGates=["git_commit_check"] -> PreToolUse DENY (both --event and --event=)
    config_path.write_text(
        json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"], "gates": {}}),
        encoding="utf-8",
    )
    _, out, err = _invoke("PreToolUse")
    assert out["decision"] == "deny"
    assert out["reason"].startswith("PACT harness unavailable:")
    assert "\n" not in out["reason"]
    assert len(out["reason"]) <= 400
    assert "shim startup failure" in err

    _, out_eq, _ = _invoke("PreToolUse", use_equals=True)
    assert out_eq["decision"] == "deny"

    # 2) Empty dict {} and {"mode": "shadow"} omit enforceGates -> default to ("git_commit_check",) -> DENY!
    for default_enforced_cfg in ({}, {"mode": "shadow"}):
        config_path.write_text(json.dumps(default_enforced_cfg), encoding="utf-8")
        _, out_def, _ = _invoke("PreToolUse")
        assert out_def["decision"] == "deny", default_enforced_cfg

    # 2b) Explicit gates["git_commit_check"] = "shadow" overrides default enforceGates -> ALLOW
    config_path.write_text(
        json.dumps({"mode": "shadow", "gates": {"git_commit_check": "shadow"}}),
        encoding="utf-8",
    )
    _, out_overridden, _ = _invoke("PreToolUse")
    assert out_overridden == {"decision": "allow"}

    # 3) mode="enforce" -> DENY; shadow with per-gate gates={"worktree_guard": "enforce"} -> DENY
    config_path.write_text(json.dumps({"mode": "enforce", "enforceGates": []}), encoding="utf-8")
    _, out_enf, _ = _invoke("PreToolUse")
    assert out_enf["decision"] == "deny"

    config_path.write_text(
        json.dumps({"mode": "shadow", "enforceGates": [], "gates": {"worktree_guard": "enforce"}}),
        encoding="utf-8",
    )
    _, out_gate, _ = _invoke("PreToolUse")
    assert out_gate["decision"] == "deny"

    # 4) Exact-case modes & invalid shapes fail closed (matching load_bridge_config 1:1)
    for bad_cfg in (
        {"mode": "OFF"},
        {"mode": "SHADOW"},
        {"mode": " off "},
        {"mode": "turbo"},
        {"mode": 123},
        {"mode": "shadow", "enforceGates": "git_commit_check"},
        {"mode": "shadow", "enforceGates": [""]},
        {"mode": "shadow", "enforceGates": [123]},
        {"mode": "off", "enforceGates": "not-a-list"},
        {"mode": "off", "gates": "not-a-dict"},
        {"mode": "off", "gates": {"git_commit_check": "ENFORCE"}},
        {"mode": "off", "gates": {"": "off"}},
        [],
    ):
        config_path.write_text(json.dumps(bad_cfg), encoding="utf-8")
        _, out_bad, _ = _invoke("PreToolUse")
        assert out_bad["decision"] == "deny", f"expected fail-closed deny for {bad_cfg!r}"

    # 5) Corrupt JSON, oversized (>256 KiB), missing, FIFO, and symlinked configs -> DENY (no hang)
    config_path.write_text("{corrupt", encoding="utf-8")
    _, out_corrupt, _ = _invoke("PreToolUse")
    assert out_corrupt["decision"] == "deny"

    config_path.write_text(
        json.dumps({"mode": "off", "pad": "x" * 270000}), encoding="utf-8"
    )
    _, out_huge, _ = _invoke("PreToolUse")
    assert out_huge["decision"] == "deny"

    config_path.unlink()
    _, out_missing, _ = _invoke("PreToolUse")
    assert out_missing["decision"] == "deny"

    os.mkfifo(config_path)
    _, out_fifo, _ = _invoke("PreToolUse")
    assert out_fifo["decision"] == "deny"
    config_path.unlink()

    off_target = tmp_path / "off-target.json"
    off_target.write_text(json.dumps({"mode": "off"}), encoding="utf-8")
    config_path.symlink_to(off_target)
    _, out_sym, _ = _invoke("PreToolUse")
    assert out_sym["decision"] == "deny"
    config_path.unlink()

    # 6) Valid mode="off" (even with valid gates) and shadow with empty/null enforceGates -> ALLOW
    config_path.write_text(
        json.dumps({"mode": "off", "enforceGates": ["git_commit_check"], "gates": {"git_commit_check": "enforce"}}),
        encoding="utf-8",
    )
    _, out_off, _ = _invoke("PreToolUse")
    assert out_off == {"decision": "allow"}

    for allow_cfg in (
        {"mode": "shadow", "enforceGates": [], "gates": {}},
        {"mode": "shadow", "enforceGates": None, "gates": None},
    ):
        config_path.write_text(json.dumps(allow_cfg), encoding="utf-8")
        _, out_sh, _ = _invoke("PreToolUse")
        assert out_sh == {"decision": "allow"}, allow_cfg

    # 7) --config override (honors LAST --config flag even when default pact-config.json is mode="off")
    config_path.write_text(json.dumps({"mode": "off"}), encoding="utf-8")
    enf_cfg = tmp_path / "enforced-override.json"
    enf_cfg.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")
    _, out_cfg_flag, _ = _invoke("PreToolUse", extra_args=["--config", str(enf_cfg)])
    assert out_cfg_flag["decision"] == "deny"
    _, out_cfg_eq, _ = _invoke(
        "PreToolUse",
        extra_args=["--config", str(off_target), f"--config={enf_cfg}"],
    )
    assert out_cfg_eq["decision"] == "deny"
    _, out_cfg_last_off, _ = _invoke(
        "PreToolUse",
        extra_args=["--config", str(enf_cfg), "--config", str(off_target)],
    )
    assert out_cfg_last_off == {"decision": "allow"}

    # 8) Omitted --event stdin peek: detects PreToolUse (full & truncated) and Stop without blocking
    config_path.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")
    _, out_peek_full, _ = _invoke(
        None,
        stdin_text=json.dumps({"hookEventName": "PreToolUse", "toolCall": {"name": "run_command"}}),
    )
    assert out_peek_full["decision"] == "deny"
    _, out_peek_trunc, _ = _invoke(None, stdin_text='{"hookEventName": "PreToolUse", "tool')
    assert out_peek_trunc["decision"] == "deny"
    _, out_peek_stop, _ = _invoke(None, stdin_text=json.dumps({"hookEventName": "Stop"}))
    assert out_peek_stop == {"decision": "allow"}
    _, out_peek_ss, _ = _invoke(
        None,
        stdin_text=json.dumps({"hookEventName": "SessionStart", "lastUserInput": "ask PreToolUse"}),
    )
    assert out_peek_ss == {}
    _, out_peek_empty, _ = _invoke(None, stdin_text="")
    assert out_peek_empty == {}

    # 9) Stop -> {"decision": "allow"}, other events -> {}
    _, out_stop, _ = _invoke("Stop")
    assert out_stop == {"decision": "allow"}
    for non_blocking in ("SessionStart", "PreInvocation", "PostInvocation", "PostToolUse"):
        _, out_other, _ = _invoke(non_blocking)
        assert out_other == {}, (non_blocking, out_other)

    # 10) Control-char stripping (ANSI/C0/C1/bidi) + secret redaction in BOTH deny reason and stderr
    secret_samples = [
        "AKIA" + "IOSFODNN7EXAMPLE",
        "ASIA" + "IOSFODNN7EXAMPLE",
        "sk-" + "1234567890abcdef1234",
        "sk_live_" + "1234567890abcdef",
        "sk_test_" + "1234567890abcdef",
        "ghp_" + "A1B2C3D4E5F6G7H8I9J0KL",
        "xoxb-" + "1234567890-abcdef",
        "AIza" + "SyA12345678901234567890123456789012",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
        "Bearer mySuperSecretToken12345",
        "password=topSecretPassword99",
        "api_key=myPrivateApiKey77",
    ]
    for sample in secret_samples:
        broken_init.write_text(
            f'raise RuntimeError("\\x1b[31m\\x1b]0;evil\\x07\\u202e\\x00\\x85crash {sample} end")\n',
            encoding="utf-8",
        )
        _, out_sec, err_sec = _invoke("PreToolUse")
        assert out_sec["decision"] == "deny"
        for channel_name, text in (("reason", out_sec["reason"]), ("stderr", err_sec)):
            assert "\x1b" not in text, (channel_name, sample, text)
            assert "\u202e" not in text, (channel_name, sample, text)
            assert "\x00" not in text, (channel_name, sample, text)
            assert "\x85" not in text, (channel_name, sample, text)
            # Raw secret value (or key=value tail) must never appear unredacted
            sensitive_val = sample.split("=", 1)[-1].split()[-1]
            assert sensitive_val not in text, f"unredacted secret in {channel_name}: {text!r}"
            assert "[REDACTED]" in text, f"missing [REDACTED] marker in {channel_name}: {text!r}"


def test_f02_hook_shim_surrogates_ascii_stdout_and_fallback_exceptions(
    tmp_path: Path,
) -> None:
    """R101-SEC-B1 / R102-TST-S2 / R103-SEC-B1 / R104: pure-stdlib hook shim scrubs lone surrogates under UTF-8 and strict ASCII stdout/stderr, fails closed on surrogate config/CLI paths and fallback exceptions, and rejects surrogateescape paths."""
    from unittest import mock

    from pact_harness.install import _antigravity_hook_shim as shim_mod

    shim = _F02BrokenShimHarness(tmp_path)
    plugin_dir = shim.plugin_dir
    config_path = shim.config_path
    broken_init = shim.broken_init
    broken_env = shim.broken_env
    _invoke = shim.invoke

    # 11) R101-SEC-B1: broken-import startup exception containing "\ud800" fails closed
    # at exit 0 with valid JSON deny and \ufffd under both UTF-8 and ASCII stdout,
    # and _antigravity_hook_shim._emit() falls back to ensure_ascii=True on ASCII stdout.

    config_path.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")
    broken_init.write_text(
        'raise RuntimeError("startup boom \\ud800 — café")\n',
        encoding="utf-8",
    )
    _, out_sur, err_sur = _invoke("PreToolUse")
    assert out_sur["decision"] == "deny"
    assert "\ufffd" in out_sur["reason"]
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in out_sur["reason"])
    assert "shim startup failure" in err_sur

    ascii_env = {**broken_env, "PYTHONIOENCODING": "ascii", "LC_ALL": "C"}
    proc_ascii = subprocess.run(
        [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
        input=b"{}",
        capture_output=True,
        cwd=str(plugin_dir),
        env=ascii_env,
        timeout=15,
    )
    assert proc_ascii.returncode == 0, proc_ascii.stderr.decode("ascii", errors="replace")
    parsed_ascii = json.loads(proc_ascii.stdout.decode("ascii").strip())
    assert parsed_ascii["decision"] == "deny"
    assert "\ufffd" in parsed_ascii["reason"]
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in parsed_ascii["reason"])

    emit_buf = io.BytesIO()
    emit_ascii = io.TextIOWrapper(emit_buf, encoding="ascii", errors="strict")
    with mock.patch.object(sys, "stdout", emit_ascii):
        assert shim_mod._emit({"decision": "deny", "reason": "bad \ud800 — café"}) == 0
    assert json.loads(emit_buf.getvalue().decode("ascii")) == {
        "decision": "deny",
        "reason": "bad \ufffd — café",
    }

    # R102-TST-S2: direct unit check on _sanitize_error_detail lone-surrogate scrub (kills C18-06a)
    # and strict-ASCII sys.stderr fallback in shim_mod.main() (kills C18-06d).
    assert shim_mod._sanitize_error_detail(RuntimeError("boom \ud800")) == "boom \ufffd"
    stderr_buf = io.BytesIO()
    stderr_ascii = io.TextIOWrapper(stderr_buf, encoding="ascii", errors="strict")
    stdout_buf = io.BytesIO()
    stdout_ascii = io.TextIOWrapper(stdout_buf, encoding="ascii", errors="strict")
    with (
        mock.patch.object(
            sys,
            "argv",
            ["pact-hook.py", "--config", str(config_path), "--event", "PreToolUse"],
        ),
        mock.patch.object(sys, "stderr", stderr_ascii),
        mock.patch.object(sys, "stdout", stdout_ascii),
        mock.patch(
            "pact_harness.adapters.antigravity_bridge.run_cli_hook",
            side_effect=RuntimeError("boom \ud800 — café"),
        ),
    ):
        rc_shim_ascii = shim_mod.main()
    stderr_ascii.flush()
    stdout_ascii.flush()
    assert rc_shim_ascii == 0
    stderr_ascii_text = stderr_buf.getvalue().decode("ascii")
    assert "shim startup failure:" in stderr_ascii_text
    assert "boom ?" in stderr_ascii_text and "caf?" in stderr_ascii_text
    stdout_ascii_doc = json.loads(stdout_buf.getvalue().decode("ascii"))
    assert stdout_ascii_doc["decision"] == "deny"
    assert "\ufffd" in stdout_ascii_doc["reason"]
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in stdout_ascii_doc["reason"])

    # 12) R103-SEC-B1: Path 4 broken-import shim fails closed (exit 0 + deny, zero raw surrogates)
    # on pure-ASCII pact-config.json carrying JSON-escaped lone surrogates in stateRoot/pluginRoot/
    # warmSocket (under both mode="enforce" and mode="off"), on CLI path overrides carrying lone
    # surrogates, when _valid_optional_path raises inside _stdlib_pretooluse_enforced(), and when
    # _validate_cli_overrides or _stdlib_pretooluse_enforced raises inside main()'s PreToolUse fallback.
    broken_init.write_text(
        'raise ImportError("simulated broken pact_harness r103")\n',
        encoding="utf-8",
    )
    for cfg_label, raw_cfg_json in (
        ("enforce_stateRoot_d800", '{"mode":"enforce","stateRoot":"/tmp/s\\uD800"}\n'),
        ("off_stateRoot_d800", '{"mode":"off","enforceGates":[],"stateRoot":"/tmp/s\\uD800"}\n'),
        ("enforce_pluginRoot_d800", '{"mode":"enforce","pluginRoot":"/tmp/p\\uD800"}\n'),
        ("off_pluginRoot_d800", '{"mode":"off","enforceGates":[],"pluginRoot":"/tmp/p\\uD800"}\n'),
        ("enforce_warmSocket_d800", '{"mode":"enforce","warmSocket":"/tmp/w\\uD800/s.sock"}\n'),
        ("off_warmSocket_d800", '{"mode":"off","enforceGates":[],"warmSocket":"/tmp/w\\uD800/s.sock"}\n'),
        ("off_stateRoot_dcff", '{"mode":"off","enforceGates":[],"stateRoot":"/tmp/s\\uDCFF"}\n'),
        ("off_python_d800", '{"mode":"off","enforceGates":[],"python":"/tmp/p\\uD800/python3"}\n'),
        ("off_python_dcff", '{"mode":"off","enforceGates":[],"python":"/tmp/p\\uDCFF/python3"}\n'),
    ):
        config_path.write_text(raw_cfg_json, encoding="utf-8")
        rc_r103, out_r103, err_r103 = _invoke("PreToolUse")
        assert rc_r103 == 0, (cfg_label, err_r103)
        assert out_r103["decision"] == "deny", (cfg_label, out_r103)
        assert out_r103["reason"].startswith("PACT harness unavailable:"), (cfg_label, out_r103)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in out_r103["reason"]), (
            cfg_label,
            out_r103,
        )
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in err_r103), (cfg_label, err_r103)

    # CLI overrides carrying lone UTF-16 surrogates under mode="off" fail closed via main()
    config_path.write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n", encoding="utf-8"
    )
    for cli_flag, cli_val in (
        ("--state-root", "/tmp/s\ud800"),
        ("--plugin-root", "/tmp/p\ud800"),
        ("--warm-socket", "/tmp/w\ud800/s.sock"),
        ("--state-root", "/tmp/s\udcff"),
        ("--python", "/tmp/p\ud800/python3"),
        ("--python", "/tmp/p\udcff/python3"),
    ):
        cli_out_buf = io.StringIO()
        cli_err_buf = io.StringIO()
        with (
            mock.patch.object(
                sys,
                "argv",
                ["pact-hook.py", "--config", str(config_path), "--event", "PreToolUse", cli_flag, cli_val],
            ),
            mock.patch.object(sys, "stdout", cli_out_buf),
            mock.patch.object(sys, "stderr", cli_err_buf),
            mock.patch(
                "pact_harness.adapters.antigravity_bridge.run_cli_hook",
                side_effect=ImportError("broken import r103"),
            ),
        ):
            rc_cli_sur = shim_mod.main()
        assert rc_cli_sur == 0, (cli_flag, cli_err_buf.getvalue())
        doc_cli_sur = json.loads(cli_out_buf.getvalue().strip())
        assert doc_cli_sur["decision"] == "deny", (cli_flag, doc_cli_sur)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in doc_cli_sur["reason"]), (
            cli_flag,
            doc_cli_sur,
        )

    # Direct unit checks: (OSError, ValueError) symlink guards, whole-body _stdlib_pretooluse_enforced
    # try/except, and inner PreToolUse fallback try/except in shim_mod.main().
    with mock.patch.object(
        Path,
        "is_symlink",
        side_effect=UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed"),
    ):
        assert (
            shim_mod._valid_optional_path(
                "/tmp/clean-r103",
                reject_dot_segments=True,
                reject_symlink=True,
                require_absolute=True,
            )
            is False
        )
        assert shim_mod._validate_cli_overrides(["--state-root", "/tmp/clean-r103"]) is not None

    with mock.patch.object(
        shim_mod,
        "_valid_optional_path",
        side_effect=RuntimeError("unexpected boom"),
    ):
        assert shim_mod._stdlib_pretooluse_enforced(config_path) is True

    for patch_target, boom_msg in (
        ("_validate_cli_overrides", "override boom \ud800"),
        ("_stdlib_pretooluse_enforced", "enforced boom \ud800"),
    ):
        fb_out_buf = io.StringIO()
        fb_err_buf = io.StringIO()
        with (
            mock.patch.object(
                sys,
                "argv",
                ["pact-hook.py", "--config", str(config_path), "--event", "PreToolUse"],
            ),
            mock.patch.object(sys, "stdout", fb_out_buf),
            mock.patch.object(sys, "stderr", fb_err_buf),
            mock.patch(
                "pact_harness.adapters.antigravity_bridge.run_cli_hook",
                side_effect=ImportError("broken import r103"),
            ),
            mock.patch.object(shim_mod, patch_target, side_effect=RuntimeError(boom_msg)),
        ):
            rc_fb = shim_mod.main()
        assert rc_fb == 0, (patch_target, fb_err_buf.getvalue())
        doc_fb = json.loads(fb_out_buf.getvalue().strip())
        assert doc_fb["decision"] == "deny", (patch_target, doc_fb)
        assert doc_fb["reason"].startswith("PACT harness unavailable:"), (patch_target, doc_fb)
        assert "\ufffd" in doc_fb["reason"], (patch_target, doc_fb)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in doc_fb["reason"]), (
            patch_target,
            doc_fb,
        )

    # 13) R104 mutant kills & regressions (B3/M20-01k, M3/M20-01j, M4/M20-01i, R104-COD-N1):
    # (a) B3 / M20-01k: surrogateescape directory path (direct AND via ancestor symlink so
    #     config_path.parent is non-symlink while resolve().parent contains \udcff) fails closed.
    cfg_sur_dir = tmp_path / os.fsdecode(b"cfg-\xff")
    cfg_sur_sub = cfg_sur_dir / "sub"
    cfg_sur_link = tmp_path / "cfg-sym-r104"
    try:
        cfg_sur_sub.mkdir(parents=True)
        (cfg_sur_dir / CONFIG_NAME).write_text(
            json.dumps({"mode": "off", "enforceGates": []}) + "\n", encoding="utf-8"
        )
        (cfg_sur_sub / CONFIG_NAME).write_text(
            json.dumps({"mode": "off", "enforceGates": []}) + "\n", encoding="utf-8"
        )
        cfg_sur_link.symlink_to(cfg_sur_dir, target_is_directory=True)
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        assert shim_mod._stdlib_pretooluse_enforced(cfg_sur_dir / CONFIG_NAME) is True
        assert shim_mod._stdlib_pretooluse_enforced(cfg_sur_link / "sub" / CONFIG_NAME) is True
        assert shim_mod._safe_expand_config_path(str(cfg_sur_link / "sub" / CONFIG_NAME)) is None

    # (b) M3 / M20-01j: _resolve_safe_home() and _expand_tilde_strict() reject lone surrogates
    #     in ambient HOME, Path.home(), raw tilde paths, and post-expanduser results.
    with mock.patch.dict(os.environ, {"HOME": "/tmp/h\udcff"}):
        with pytest.raises(ValueError, match="surrogate"):
            shim_mod._resolve_safe_home()
        with pytest.raises(ValueError, match="surrogate"):
            shim_mod._expand_tilde_strict("~/state")
    with pytest.raises(ValueError, match="surrogate"):
        shim_mod._expand_tilde_strict("/tmp/s\udcff")
    with (
        mock.patch.dict(os.environ, {}, clear=False),
        mock.patch.object(Path, "home", return_value=Path("/tmp/h\udcff")),
    ):
        os.environ.pop("HOME", None)
        with pytest.raises(ValueError, match="surrogate"):
            shim_mod._resolve_safe_home()
    orig_shim_expanduser = Path.expanduser

    def _surrogate_expanduser(self: Path) -> Path:
        if str(self) == "~tricky/state":
            return Path("/tmp/h\udcff/state")
        return orig_shim_expanduser(self)

    with mock.patch.object(Path, "expanduser", _surrogate_expanduser):
        with pytest.raises(ValueError):
            shim_mod._expand_tilde_strict("~tricky/state")

    # (c) M4 / M20-01i: _valid_python_setting() catches UnicodeEncodeError from os.access / os.lstat.
    with mock.patch.object(
        shim_mod.os,
        "access",
        side_effect=UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed"),
    ):
        assert shim_mod._valid_python_setting(sys.executable) is False
    with mock.patch.object(
        shim_mod.os,
        "lstat",
        side_effect=UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed"),
    ):
        assert shim_mod._valid_python_setting(sys.executable) is False


def test_f02_hook_shim_eloop_enotdir_and_eacces_path_hardening(
    tmp_path: Path,
) -> None:
    """R110-SEC-M1 / R110-COD-B1 / R110-TEST-B1 / R110-SEC-L1 / R110-COD-S2 / R111-SEC-N1: standalone shim _resolve_reject_eloop matches paths._realpath_allow_missing_fallback byte-for-byte, enforces 40-hop ELOOP and EACCES/ENOTDIR fail-closed across shim validators."""
    import errno as _errno_r111
    import inspect as _inspect_r111
    from unittest import mock

    from pact_harness.install import _antigravity_hook_shim as shim_mod

    # (c2) R110-SEC-M1 / R110-COD-B1 / R110-TEST-B1 / R110-SEC-L1 / R110-COD-S2 / R111-SEC-N1:
    #      standalone shim _resolve_reject_eloop is unified with paths.py (no _NATIVE_ALLOW_MISSING
    #      split), matches paths._realpath_allow_missing_fallback byte-for-byte, enforces
    #      _MAX_SYMLINK_HOPS=40 and missing/../locked_0000/.. EACCES, and hardens
    #      _valid_python_setting, _is_symlink_strict, _safe_expand_config_path,
    #      _validate_cli_overrides, _valid_optional_path, and _stdlib_pretooluse_enforced.

    assert not hasattr(shim_mod, "_NATIVE_ALLOW_MISSING")
    assert shim_mod._MAX_SYMLINK_HOPS == paths._MAX_SYMLINK_HOPS == 40
    assert _inspect_r111.getsource(paths._realpath_allow_missing_fallback) == _inspect_r111.getsource(
        shim_mod._realpath_allow_missing_fallback
    )

    r110_shim_dir = tmp_path / "r110-shim-eloop"
    r110_shim_dir.mkdir(mode=0o700)
    r110_okdir = r110_shim_dir / "okdir"
    r110_okdir.mkdir(mode=0o700)
    r110_regfile = r110_shim_dir / "regfile"
    r110_regfile.write_text("file\n", encoding="utf-8")
    r110_loop_a = r110_shim_dir / "loop_a"
    r110_loop_b = r110_shim_dir / "loop_b"
    r110_loop_a.symlink_to(r110_loop_b)
    r110_loop_b.symlink_to(r110_loop_a)
    r110_sym_bypass = r110_shim_dir / "sym_bypass"
    r110_sym_bypass.symlink_to("missing/../loop_a/../okdir")
    r110_abs_loop_sym = r110_shim_dir / "abs_loop_sym"
    r110_abs_loop_sym.symlink_to(str(r110_shim_dir / "missing" / ".." / "loop_a" / ".." / "okdir"))
    r110_dangling_rel = r110_shim_dir / "dangling_rel"
    r110_dangling_rel.symlink_to("does_not_exist")
    r110_dangling_abs = r110_shim_dir / "dangling_abs"
    r110_dangling_abs.symlink_to(str(r110_shim_dir / "abs_does_not_exist"))
    r110_sym_dot = r110_shim_dir / "sym_dot"
    r110_sym_dot.symlink_to("./missing_dot")
    r110_dir_link = r110_shim_dir / "dir_link"
    r110_dir_link.symlink_to(r110_okdir, target_is_directory=True)

    resolved_r110_dir = r110_shim_dir.resolve(strict=True)
    resolved_r110_okdir = r110_okdir.resolve(strict=True)
    for bad_loop in (
        r110_loop_a,
        r110_loop_a / "child",
        r110_shim_dir / "missing" / ".." / "loop_a",
        r110_shim_dir / "missing" / ".." / "loop_a" / "..",
        r110_shim_dir / "missing" / ".." / "loop_a" / ".." / "okdir",
        r110_sym_bypass,
        r110_abs_loop_sym,
    ):
        with pytest.raises((OSError, RuntimeError)):
            shim_mod._resolve_reject_eloop(bad_loop)
    for bad_enotdir in (
        r110_shim_dir / "missing" / ".." / "regfile" / ".." / "okdir",
        r110_shim_dir / "missing" / ".." / "regfile" / "child",
    ):
        with pytest.raises(NotADirectoryError):
            shim_mod._resolve_reject_eloop(bad_enotdir)
    assert shim_mod._resolve_reject_eloop(r110_okdir) == resolved_r110_okdir
    assert (
        shim_mod._resolve_reject_eloop(r110_shim_dir / "plain_missing")
        == resolved_r110_dir / "plain_missing"
    )
    assert (
        shim_mod._resolve_reject_eloop(r110_shim_dir / "plain_missing" / ".." / "okdir")
        == resolved_r110_okdir
    )
    assert (
        shim_mod._resolve_reject_eloop(r110_dangling_rel)
        == resolved_r110_dir / "does_not_exist"
    )
    assert (
        shim_mod._resolve_reject_eloop(r110_dangling_abs)
        == resolved_r110_dir / "abs_does_not_exist"
    )
    assert (
        shim_mod._resolve_reject_eloop(r110_sym_dot)
        == resolved_r110_dir / "missing_dot"
    )
    assert (
        shim_mod._resolve_reject_eloop(
            r110_dir_link / "missing" / ".." / ".." / "dir_link" / "missing2"
        )
        == resolved_r110_okdir / "missing2"
    )
    saved_shim_cwd = os.getcwd()
    try:
        os.chdir(r110_shim_dir)
        assert (
            shim_mod._resolve_reject_eloop(Path("rel_missing_shim/sub"))
            == resolved_r110_dir / "rel_missing_shim" / "sub"
        )
    finally:
        os.chdir(saved_shim_cwd)

    # R111-SEC-N1: 41-hop non-cyclic symlink chain to missing leaf raises ELOOP (40 hops succeeds).
    r111_hop_dir = r110_shim_dir / "r111-hops"
    r111_hop_dir.mkdir(mode=0o700)
    r111_hop_target = r111_hop_dir / "missing_leaf"
    for r111_hop_i in range(41):
        r111_hop_link = r111_hop_dir / f"h{r111_hop_i}"
        r111_hop_link.symlink_to(r111_hop_target)
        r111_hop_target = r111_hop_link
    assert (
        shim_mod._resolve_reject_eloop(r111_hop_dir / "h39")
        == resolved_r110_dir / "r111-hops" / "missing_leaf"
    )
    with pytest.raises(OSError) as r111_hop_exc:
        shim_mod._resolve_reject_eloop(r111_hop_dir / "h40")
    assert r111_hop_exc.value.errno == _errno_r111.ELOOP

    # _valid_python_setting, _is_symlink_strict, _validate_cli_overrides, _valid_optional_path,
    # and _stdlib_pretooluse_enforced on ELOOP, ENOTDIR, and 0o000 EACCES parents (including mode="off").
    r110_noaccess_shim = r110_shim_dir / "noaccess-000"
    (r110_noaccess_shim / "sub").mkdir(parents=True)
    os.chmod(r110_noaccess_shim, 0o000)
    try:
        if os.geteuid() != 0:
            # R111-SEC-N1: missing/../locked_0000/.. raises PermissionError via os.lstat(join(path, ".."))
            with pytest.raises(PermissionError):
                shim_mod._resolve_reject_eloop(
                    r110_shim_dir / "missing" / ".." / "noaccess-000" / ".."
                )
        # R111-SEC-N1: _safe_expand_config_path & _stdlib_pretooluse_enforced fail closed under
        # Py3.14-simulated Path.is_symlink -> False (symlinked config, ELOOP, 0000 parent).
        r111_cfg_link = r110_shim_dir / "cfg_link.json"
        r111_off_target = r110_okdir / "off_target.json"
        r111_off_target.write_text('{"mode":"off"}\n', encoding="utf-8")
        r111_cfg_link.symlink_to(r111_off_target)
        with mock.patch.object(Path, "is_symlink", return_value=False):
            assert shim_mod._stdlib_pretooluse_enforced(r111_cfg_link) is True
            assert shim_mod._stdlib_pretooluse_enforced(r110_loop_a / "pact-config.json") is True
            assert (
                shim_mod._stdlib_pretooluse_enforced(r110_loop_a / "sub" / "pact-config.json")
                is True
            )
            assert (
                shim_mod._safe_expand_config_path(str(r110_loop_a / "sub" / "pact-config.json"))
                is None
            )
            if os.geteuid() != 0:
                assert (
                    shim_mod._stdlib_pretooluse_enforced(r110_noaccess_shim / "pact-config.json")
                    is True
                )
                assert (
                    shim_mod._stdlib_pretooluse_enforced(
                        r110_noaccess_shim / "sub" / "pact-config.json"
                    )
                    is True
                )
                assert (
                    shim_mod._safe_expand_config_path(
                        str(r110_noaccess_shim / "sub" / "pact-config.json")
                    )
                    is None
                )
        assert shim_mod._valid_python_setting(str(r110_loop_a / "python3")) is False
        assert shim_mod._valid_python_setting(str(r110_regfile / "python3")) is False
        assert shim_mod._valid_python_setting(str(r110_shim_dir / "plain_missing" / "python3")) is True
        assert shim_mod._is_symlink_strict(r110_dir_link) is True
        with mock.patch.object(Path, "is_symlink", return_value=False):
            assert shim_mod._is_symlink_strict(r110_dir_link) is True
        assert shim_mod._is_symlink_strict(r110_shim_dir / "plain_missing") is False
        assert shim_mod._is_symlink_strict(r110_regfile / "child") is False
        with pytest.raises(OSError):
            shim_mod._is_symlink_strict(r110_loop_a / "child")

        assert shim_mod._validate_cli_overrides(["--python", str(r110_loop_a / "python3")]) is not None
        assert shim_mod._validate_cli_overrides(["--python", str(r110_regfile / "python3")]) is not None
        assert shim_mod._validate_cli_overrides(["--state-root", str(r110_loop_a / "sub")]) is not None
        assert shim_mod._validate_cli_overrides(["--plugin-root", str(r110_loop_a / "sub")]) is not None
        assert (
            shim_mod._validate_cli_overrides(["--warm-socket", str(r110_loop_a / "sub" / "w.sock")])
            is not None
        )
        assert (
            shim_mod._valid_optional_path(
                str(r110_loop_a / "sub"),
                reject_dot_segments=True,
                reject_symlink=True,
                require_absolute=True,
            )
            is False
        )
        assert (
            shim_mod._valid_optional_path(
                str(r110_loop_a / "sub" / "w.sock"),
                reject_dot_segments=True,
                reject_symlink=False,
                reject_parent_symlink=True,
                require_absolute=True,
            )
            is False
        )
        r110_off_cfg = r110_shim_dir / "off-r110-cfg.json"
        r110_off_bad_payloads: list[dict[str, object]] = [
            {"mode": "off", "python": str(r110_loop_a / "python3")},
            {"mode": "off", "python": str(r110_regfile / "python3")},
            {"mode": "off", "stateRoot": str(r110_loop_a / "sub")},
            {"mode": "off", "pluginRoot": str(r110_loop_a / "sub")},
            {"mode": "off", "warmSocket": str(r110_loop_a / "sub" / "w.sock")},
        ]
        if os.geteuid() != 0:
            assert shim_mod._valid_python_setting(str(r110_noaccess_shim / "python3")) is False
            with pytest.raises(PermissionError):
                shim_mod._is_symlink_strict(r110_noaccess_shim / "child")
            assert (
                shim_mod._validate_cli_overrides(["--python", str(r110_noaccess_shim / "python3")])
                is not None
            )
            assert (
                shim_mod._validate_cli_overrides(["--state-root", str(r110_noaccess_shim / "sub")])
                is not None
            )
            assert (
                shim_mod._validate_cli_overrides(["--plugin-root", str(r110_noaccess_shim / "sub")])
                is not None
            )
            assert (
                shim_mod._validate_cli_overrides(
                    ["--warm-socket", str(r110_noaccess_shim / "sub" / "w.sock")]
                )
                is not None
            )
            assert (
                shim_mod._valid_optional_path(
                    str(r110_noaccess_shim / "sub"),
                    reject_dot_segments=True,
                    reject_symlink=True,
                    require_absolute=True,
                )
                is False
            )
            assert (
                shim_mod._valid_optional_path(
                    str(r110_noaccess_shim / "sub" / "w.sock"),
                    reject_dot_segments=True,
                    reject_symlink=False,
                    reject_parent_symlink=True,
                    require_absolute=True,
                )
                is False
            )
            r110_off_bad_payloads.extend(
                [
                    {"mode": "off", "python": str(r110_noaccess_shim / "python3")},
                    {"mode": "off", "stateRoot": str(r110_noaccess_shim / "sub")},
                    {"mode": "off", "pluginRoot": str(r110_noaccess_shim / "sub")},
                    {"mode": "off", "warmSocket": str(r110_noaccess_shim / "sub" / "w.sock")},
                ]
            )
        for bad_off_payload in r110_off_bad_payloads:
            r110_off_cfg.write_text(json.dumps(bad_off_payload) + "\n", encoding="utf-8")
            assert shim_mod._stdlib_pretooluse_enforced(r110_off_cfg) is True, bad_off_payload
        # Parent-only EACCES on --warm-socket in _validate_cli_overrides
        _real_shim_lstat = os.lstat
        _shim_parent_probe = r110_okdir / "parent_eacces"

        def _shim_parent_lstat(target: object, *args: object, **kwargs: object) -> os.stat_result:
            if Path(os.fspath(target)) == _shim_parent_probe:
                raise PermissionError("simulated shim parent EACCES")
            return _real_shim_lstat(target, *args, **kwargs)  # type: ignore[arg-type]

        with mock.patch.object(shim_mod.os, "lstat", side_effect=_shim_parent_lstat):
            assert (
                shim_mod._validate_cli_overrides(
                    ["--warm-socket", str(_shim_parent_probe / "w.sock")]
                )
                is not None
            )
            assert (
                shim_mod._valid_optional_path(
                    str(_shim_parent_probe / "w.sock"),
                    reject_dot_segments=True,
                    reject_symlink=True,
                    reject_parent_symlink=True,
                    require_absolute=True,
                )
                is False
            )
        # Positive contrast: mode="off" with clean missing paths allows
        r110_off_cfg.write_text(
            json.dumps(
                {
                    "mode": "off",
                    "stateRoot": str(r110_shim_dir / "plain_missing"),
                    "warmSocket": str(r110_shim_dir / "plain_missing" / "w.sock"),
                    "python": str(r110_shim_dir / "plain_missing" / "python3"),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        assert shim_mod._stdlib_pretooluse_enforced(r110_off_cfg) is False
    finally:
        os.chmod(r110_noaccess_shim, 0o700)


def test_f02_hook_shim_broken_pipe_ebadf_and_shared_stderr_fd_resilience(
    tmp_path: Path,
) -> None:
    """R104-COD-N1 / R105-COD-B1 / R106-SEC-M1 / R107-SEC-L1: BrokenPipeError, closed stderr pipe, EBADF fd 2, shared stdout/stderr pipe fd, and Python-closed sys.stderr never abort fail-closed PreToolUse deny JSON emission."""
    from unittest import mock

    from pact_harness.install import _antigravity_hook_shim as shim_mod

    shim = _F02BrokenShimHarness(tmp_path)
    plugin_dir = shim.plugin_dir
    config_path = shim.config_path
    broken_init = shim.broken_init
    broken_env = shim.broken_env

    # (d) R104-COD-N1: BrokenPipeError on sys.stderr.write (both primary write and ASCII fallback)
    #     must NEVER abort fail-closed PreToolUse deny JSON emission on stdout.
    config_path.write_text(json.dumps({"mode": "enforce"}) + "\n", encoding="utf-8")

    class _BrokenStderr:
        def __init__(self, *, fail_first_with_unicode: bool = False) -> None:
            self._calls = 0
            self._fail_first_with_unicode = fail_first_with_unicode

        def write(self, _text: str) -> int:
            self._calls += 1
            if self._fail_first_with_unicode and self._calls == 1:
                raise UnicodeEncodeError("ascii", "x", 0, 1, "ordinal not in range(128)")
            raise BrokenPipeError("broken stderr pipe")

    for fail_unicode_first in (False, True):
        bp_out_buf = io.StringIO()
        with (
            mock.patch.object(
                sys,
                "argv",
                ["pact-hook.py", "--config", str(config_path), "--event", "PreToolUse"],
            ),
            mock.patch.object(sys, "stdout", bp_out_buf),
            mock.patch.object(
                sys,
                "stderr",
                _BrokenStderr(fail_first_with_unicode=fail_unicode_first),
            ),
            mock.patch(
                "pact_harness.adapters.antigravity_bridge.run_cli_hook",
                side_effect=ImportError("broken import r104"),
            ),
        ):
            rc_bp = shim_mod.main()
        assert rc_bp == 0, fail_unicode_first
        doc_bp = json.loads(bp_out_buf.getvalue().strip())
        assert doc_bp["decision"] == "deny", (fail_unicode_first, doc_bp)
        assert doc_bp["reason"].startswith("PACT harness unavailable:"), (fail_unicode_first, doc_bp)

    # (e) R105-COD-B1: real subprocess with closed os.pipe() stderr MUST exit rc=0
    #     (never CPython 3.12 Py_FinalizeEx rc=120) and emit valid fail-closed JSON on stdout,
    #     both when stderr has no prior buffered bytes and when prior buffered bytes sit in
    #     sys.stderr's BufferedWriter before the startup exception fires.
    for case_label, init_body in (
        (
            "closed_pipe_direct",
            'raise ImportError("simulated broken pact_harness r105 closed pipe")\n',
        ),
        (
            "closed_pipe_prebuffered",
            'import sys\nsys.stderr.write("prebuffered diagnostic")\n'
            'raise ImportError("simulated broken pact_harness r105 prebuffered")\n',
        ),
    ):
        broken_init.write_text(init_body, encoding="utf-8")
        r_fd, w_fd = os.pipe()
        os.close(r_fd)
        try:
            proc_closed = subprocess.run(
                [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
                input=b"{}",
                stdout=subprocess.PIPE,
                stderr=w_fd,
                cwd=str(plugin_dir),
                env=broken_env,
                timeout=15,
            )
        finally:
            os.close(w_fd)
        assert proc_closed.returncode == 0, (
            f"{case_label}: expected rc=0 on closed stderr pipe, got {proc_closed.returncode}"
        )
        stdout_line = proc_closed.stdout.decode("utf-8").strip()
        assert "\n" not in stdout_line, (case_label, stdout_line)
        doc_closed = json.loads(stdout_line)
        assert doc_closed["decision"] == "deny", (case_label, doc_closed)
        assert doc_closed["reason"].startswith("PACT harness unavailable:"), (case_label, doc_closed)

    # (f) R106-SEC-M1 / R106-COD-M1 / R106-COD-N1 / COLD-R106-S1:
    #     1) Real subprocess with fd 2 closed (EBADF) and prebuffered sys.stderr MUST exit rc=0
    #        (POSIX open(/dev/null) returns lowest free fd 2 == fd; must NOT self-close fd 2)
    #        and emit valid fail-closed JSON on stdout.
    #     2) Shared-fd sys.stderr/sys.stdout on a real non-blocking pipe MUST NOT os.dup2
    #        stdout's fd onto /dev/null; stdout's consumer still receives fail-closed JSON.
    #     3) Unit checks verify os.dup2 is never called for sys.stdin, fd == stdin_fd,
    #        fd in (0, 1), bool fd (True/False), or devnull_fd == fd.
    broken_init.write_text(
        'import os, sys\n'
        'sys.stderr.write("prebuffered ebadf diagnostic")\n'
        'os.close(2)\n'
        'raise ImportError("simulated broken pact_harness r106 ebadf")\n',
        encoding="utf-8",
    )
    proc_ebadf = subprocess.run(
        [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
        input=b"{}",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(plugin_dir),
        env=broken_env,
        timeout=15,
    )
    assert proc_ebadf.returncode == 0, (
        f"ebadf_prebuffered: expected rc=0 on closed fd 2, got {proc_ebadf.returncode}"
    )
    ebadf_stdout_line = proc_ebadf.stdout.decode("utf-8").strip()
    assert "\n" not in ebadf_stdout_line, ebadf_stdout_line
    doc_ebadf = json.loads(ebadf_stdout_line)
    assert doc_ebadf["decision"] == "deny", doc_ebadf
    assert doc_ebadf["reason"].startswith("PACT harness unavailable:"), doc_ebadf

    devnull_stat = os.stat(os.devnull)
    devnull_id = (devnull_stat.st_dev, devnull_stat.st_ino)
    for shared_mode in ("same_object", "distinct_objects_same_fd"):
        pipe_r, pipe_w = os.pipe()
        out_wrapper: io.TextIOWrapper | None = None
        err_wrapper: io.TextIOWrapper | None = None
        try:
            orig_stat = os.fstat(pipe_w)
            orig_id = (orig_stat.st_dev, orig_stat.st_ino)
            assert orig_id != devnull_id
            os.set_blocking(pipe_w, False)
            os.set_blocking(pipe_r, False)
            while True:
                try:
                    os.write(pipe_w, b"x" * 4096)
                except BlockingIOError:
                    break
            out_wrapper = io.TextIOWrapper(
                io.FileIO(pipe_w, mode="wb", closefd=False), encoding="utf-8"
            )
            if shared_mode == "same_object":
                err_stream: object = out_wrapper
            else:
                err_wrapper = io.TextIOWrapper(
                    io.FileIO(pipe_w, mode="wb", closefd=False), encoding="utf-8"
                )
                err_stream = err_wrapper
            with (
                mock.patch.object(sys, "stdout", out_wrapper),
                mock.patch.object(sys, "stderr", err_stream),
            ):
                shim_mod._write_stderr_best_effort("shared-fd diagnostic line\n")
            after_stat = os.fstat(pipe_w)
            after_id = (after_stat.st_dev, after_stat.st_ino)
            assert after_id != devnull_id, (shared_mode, "stdout fd redirected to /dev/null")
            assert after_id == orig_id, (shared_mode, "stdout fd identity changed")
            while True:
                try:
                    drained = os.read(pipe_r, 65536)
                    if not drained:
                        break
                except BlockingIOError:
                    break
            os.set_blocking(pipe_w, True)
            with mock.patch.object(sys, "stdout", out_wrapper):
                assert shim_mod._emit({"decision": "deny", "reason": f"ok:{shared_mode}"}) == 0
            if err_wrapper is not None:
                err_wrapper.close()
                err_wrapper = None
            out_wrapper.close()
            out_wrapper = None
            os.set_blocking(pipe_r, True)
            os.close(pipe_w)
            pipe_w = -1
            emitted_chunks: list[bytes] = []
            while True:
                chunk = os.read(pipe_r, 4096)
                if not chunk:
                    break
                emitted_chunks.append(chunk)
            emitted_doc = json.loads(b"".join(emitted_chunks).decode("utf-8").strip())
            assert emitted_doc == {"decision": "deny", "reason": f"ok:{shared_mode}"}
        finally:
            for wrapper in (err_wrapper, out_wrapper):
                if wrapper is not None:
                    try:
                        wrapper.close()
                    except OSError:
                        pass
            if pipe_w >= 0:
                os.close(pipe_w)
            os.close(pipe_r)

    # End-to-end startup failure via scripts/pact-hook.py with Python-closed sys.stderr -> rc=0 + valid JSON deny
    broken_init.write_text(
        'raise ImportError("simulated broken pact_harness r107 closed py stderr")\n',
        encoding="utf-8",
    )
    proc_closed_py_stderr = subprocess.run(
        [
            sys.executable,
            "-P",
            "-c",
            (
                "import runpy, sys; "
                "sys.stderr.close(); "
                "sys.argv = ['./scripts/pact-hook.py', '--event', 'PreToolUse']; "
                "runpy.run_path('./scripts/pact-hook.py', run_name='__main__')"
            ),
        ],
        input=b"{}",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(plugin_dir),
        env=broken_env,
        timeout=15,
    )
    assert proc_closed_py_stderr.returncode == 0, (
        f"expected rc=0 with Python-closed sys.stderr, got {proc_closed_py_stderr.returncode}; "
        f"stderr={proc_closed_py_stderr.stderr!r}"
    )
    closed_py_line = proc_closed_py_stderr.stdout.decode("utf-8").strip()
    assert "\n" not in closed_py_line, closed_py_line
    closed_py_doc = json.loads(closed_py_line)
    assert closed_py_doc["decision"] == "deny", closed_py_doc
    assert closed_py_doc["reason"].startswith("PACT harness unavailable:"), closed_py_doc


def test_f02_hook_shim_write_stderr_best_effort_stream_edge_cases() -> None:
    """R106-COD-M1 / R106-COD-N1 / COLD-R106-S1 / R107-SEC-L1 / R108-TEST-S3: _write_stderr_best_effort guards protected stdin/stdout/low/bool fds, devnull_fd == fd, Python-closed streams, non-callable/missing flush, and odd fileno errors."""
    from unittest import mock

    from pact_harness.install import _antigravity_hook_shim as shim_mod

    class _FailingFdStream:
        def __init__(self, fd_val: object) -> None:
            self._fd_val = fd_val

        def fileno(self) -> object:
            return self._fd_val

        def flush(self) -> None:
            raise BrokenPipeError("simulated broken stderr fd")

    class _FlakySameStream:
        def __init__(self, first_fd: int) -> None:
            self._first_fd = first_fd
            self._calls = 0

        def fileno(self) -> int:
            self._calls += 1
            if self._calls == 1:
                return self._first_fd
            raise OSError("fileno unavailable on second call")

        def flush(self) -> None:
            raise BrokenPipeError("simulated broken shared stream")

    class _StaticFdStream:
        def __init__(self, fd_val: int) -> None:
            self._fd_val = fd_val

        def fileno(self) -> int:
            return self._fd_val

    class _BoolFdStream:
        def __init__(self, fd_val: bool) -> None:
            self._fd_val = fd_val
            self.written: list[str] = []

        def fileno(self) -> bool:
            return self._fd_val

        def write(self, data: str) -> int:
            self.written.append(data)
            return len(data)

    class _AttrErrorFilenoStream:
        def fileno(self) -> int:
            raise AttributeError("wrapper lacks inner fileno")

    # stream is sys.stdout (isolated from protected_fds via flaky 2nd fileno)
    flaky_out = _FlakySameStream(7)
    with (
        mock.patch.object(sys, "stdout", flaky_out),
        mock.patch.object(sys, "stderr", flaky_out),
        mock.patch.object(shim_mod.os, "open") as m_open,
        mock.patch.object(shim_mod.os, "dup2") as m_dup2,
    ):
        shim_mod._write_stderr_best_effort("same stdout\n")
    assert not m_open.called and not m_dup2.called

    # stream is sys.stdin (isolated from protected_fds via flaky 2nd fileno)
    flaky_in = _FlakySameStream(8)
    with (
        mock.patch.object(sys, "stdin", flaky_in),
        mock.patch.object(sys, "stderr", flaky_in),
        mock.patch.object(shim_mod.os, "open") as m_open,
        mock.patch.object(shim_mod.os, "dup2") as m_dup2,
    ):
        shim_mod._write_stderr_best_effort("same stdin\n")
    assert not m_open.called and not m_dup2.called

    # distinct stream with fd == stdin_fd (>= 2)
    with (
        mock.patch.object(sys, "stdin", _StaticFdStream(9)),
        mock.patch.object(sys, "stdout", io.StringIO()),
        mock.patch.object(sys, "stderr", _FailingFdStream(9)),
        mock.patch.object(shim_mod.os, "open") as m_open,
        mock.patch.object(shim_mod.os, "dup2") as m_dup2,
    ):
        shim_mod._write_stderr_best_effort("shared stdin fd\n")
    assert not m_open.called and not m_dup2.called

    # fd in (0, 1) with StringIO stdin/stdout (isolated fd >= 2 guard)
    for low_fd in (0, 1):
        with (
            mock.patch.object(sys, "stdin", io.StringIO()),
            mock.patch.object(sys, "stdout", io.StringIO()),
            mock.patch.object(sys, "stderr", _FailingFdStream(low_fd)),
            mock.patch.object(shim_mod.os, "open") as m_open,
            mock.patch.object(shim_mod.os, "dup2") as m_dup2,
        ):
            shim_mod._write_stderr_best_effort(f"low fd {low_fd}\n")
        assert not m_open.called and not m_dup2.called, low_fd

    # bool fd (True / False) refused at raw_fd check -> falls back to stderr.write without os.write/os.dup2
    for bool_fd in (True, False):
        bool_stream = _BoolFdStream(bool_fd)
        with (
            mock.patch.object(sys, "stderr", bool_stream),
            mock.patch.object(shim_mod.os, "write") as m_write,
            mock.patch.object(shim_mod.os, "open") as m_open,
            mock.patch.object(shim_mod.os, "dup2") as m_dup2,
        ):
            shim_mod._write_stderr_best_effort("bool-fd line\n")
        assert not m_write.called and not m_open.called and not m_dup2.called, bool_fd
        assert bool_stream.written == ["bool-fd line\n"], bool_fd

    # devnull_fd == fd (2 == 2): skips os.dup2 and os.close; AttributeError from stdout.fileno() handled
    with (
        mock.patch.object(sys, "stdin", io.StringIO()),
        mock.patch.object(sys, "stdout", _AttrErrorFilenoStream()),
        mock.patch.object(sys, "stderr", _FailingFdStream(2)),
        mock.patch.object(shim_mod.os, "open", return_value=2) as m_open,
        mock.patch.object(shim_mod.os, "dup2") as m_dup2,
        mock.patch.object(shim_mod.os, "close") as m_close,
    ):
        shim_mod._write_stderr_best_effort("ebadf lowest fd\n")
    m_open.assert_called_once_with(os.devnull, os.O_WRONLY)
    assert not m_dup2.called and not m_close.called

    # devnull_fd != fd (99 != 2): calls os.dup2(99, 2) and closes temporary fd 99
    with (
        mock.patch.object(sys, "stdin", io.StringIO()),
        mock.patch.object(sys, "stdout", _AttrErrorFilenoStream()),
        mock.patch.object(sys, "stderr", _FailingFdStream(2)),
        mock.patch.object(shim_mod.os, "open", return_value=99) as m_open,
        mock.patch.object(shim_mod.os, "dup2") as m_dup2,
        mock.patch.object(shim_mod.os, "close") as m_close,
    ):
        shim_mod._write_stderr_best_effort("epipe distinct fd\n")
    m_open.assert_called_once_with(os.devnull, os.O_WRONLY)
    m_dup2.assert_called_once_with(99, 2)
    m_close.assert_called_once_with(99)

    # R107-SEC-L1 part 2: Python-closed sys.stderr (ValueError) & non-callable/TypeError/AttributeError .fileno
    closed_sio = io.StringIO()
    closed_sio.close()
    with mock.patch.object(sys, "stderr", closed_sio):
        shim_mod._write_stderr_best_effort("closed StringIO line\n")

    closed_r, closed_w = os.pipe()
    try:
        closed_wrapper = io.TextIOWrapper(
            io.FileIO(closed_w, mode="wb", closefd=False), encoding="utf-8"
        )
        closed_wrapper.close()
        with mock.patch.object(sys, "stderr", closed_wrapper):
            shim_mod._write_stderr_best_effort("closed TextIOWrapper line\n")
    finally:
        os.close(closed_w)
        os.close(closed_r)

    class _ValueErrorFlushFdStream:
        def fileno(self) -> int:
            return 2

        def flush(self) -> None:
            raise ValueError("I/O operation on closed file")

    with (
        mock.patch.object(sys, "stderr", _ValueErrorFlushFdStream()),
        mock.patch.object(shim_mod.os, "open") as m_open,
        mock.patch.object(shim_mod.os, "dup2") as m_dup2,
    ):
        shim_mod._write_stderr_best_effort("flush ValueError on fd\n")
    assert not m_open.called and not m_dup2.called

    class _FlushTrackingStream:
        def __init__(self, *, fail_write_unicode: bool = False, fail_second_write_val: bool = False, fail_flush_val: bool = False) -> None:
            self.written: list[str] = []
            self.flushed = 0
            self._fail_write_unicode = fail_write_unicode
            self._fail_second_write_val = fail_second_write_val
            self._fail_flush_val = fail_flush_val

        def write(self, data: str) -> int:
            if self._fail_write_unicode and not self.written:
                self._fail_write_unicode = False
                raise UnicodeEncodeError("ascii", data, 0, 1, "ordinal not in range")
            if self._fail_second_write_val:
                raise ValueError("I/O operation on closed file")
            self.written.append(data)
            return len(data)

        def flush(self) -> None:
            self.flushed += 1
            if self._fail_flush_val:
                raise ValueError("I/O operation on closed file")

    healthy_nonfd = _FlushTrackingStream()
    with mock.patch.object(sys, "stderr", healthy_nonfd):
        shim_mod._write_stderr_best_effort("nonfd ok\n")
    assert healthy_nonfd.written == ["nonfd ok\n"] and healthy_nonfd.flushed == 1

    flush_err_nonfd = _FlushTrackingStream(fail_flush_val=True)
    with mock.patch.object(sys, "stderr", flush_err_nonfd):
        shim_mod._write_stderr_best_effort("nonfd flush ValueError\n")
    assert flush_err_nonfd.written == ["nonfd flush ValueError\n"] and flush_err_nonfd.flushed == 1

    uni_ok_nonfd = _FlushTrackingStream(fail_write_unicode=True)
    with mock.patch.object(sys, "stderr", uni_ok_nonfd):
        shim_mod._write_stderr_best_effort("nonfd uni \u2603\n")
    assert uni_ok_nonfd.written == ["nonfd uni ?\n"] and uni_ok_nonfd.flushed == 1

    uni_write_val_nonfd = _FlushTrackingStream(fail_write_unicode=True, fail_second_write_val=True)
    with mock.patch.object(sys, "stderr", uni_write_val_nonfd):
        shim_mod._write_stderr_best_effort("nonfd uni closed write \u2603\n")

    uni_flush_val_nonfd = _FlushTrackingStream(fail_write_unicode=True, fail_flush_val=True)
    with mock.patch.object(sys, "stderr", uni_flush_val_nonfd):
        shim_mod._write_stderr_best_effort("nonfd uni closed flush \u2603\n")
    assert uni_flush_val_nonfd.flushed == 1

    # R108-TEST-S3 (SHM-16): non-fd UnicodeEncodeError fallback must guard callable(flush_fn)
    # when flush is missing or non-callable (TypeError would otherwise escape except).
    class _NoFlushUnicodeErrStream:
        def __init__(self) -> None:
            self.written: list[str] = []
            self._failed_once = False

        def write(self, data: str) -> int:
            if not self._failed_once:
                self._failed_once = True
                raise UnicodeEncodeError("ascii", data, 0, 1, "ordinal not in range")
            self.written.append(data)
            return len(data)

    class _NonCallableFlushUnicodeErrStream(_NoFlushUnicodeErrStream):
        flush = 123

    for noflush_uni_stream in (_NoFlushUnicodeErrStream(), _NonCallableFlushUnicodeErrStream()):
        with mock.patch.object(sys, "stderr", noflush_uni_stream):
            shim_mod._write_stderr_best_effort("nonfd uni noflush \u2603\n")
        assert noflush_uni_stream.written == ["nonfd uni noflush ?\n"]

    class _NonCallableFilenoStream:
        fileno = 42

        def __init__(self) -> None:
            self.written: list[str] = []

        def write(self, data: str) -> int:
            self.written.append(data)
            return len(data)

    class _TypeErrorFilenoStream:
        def __init__(self) -> None:
            self.written: list[str] = []

        def fileno(self) -> int:
            raise TypeError("fileno takes no arguments")

        def write(self, data: str) -> int:
            self.written.append(data)
            return len(data)

    class _AttrErrWriteStream:
        def __init__(self) -> None:
            self.written: list[str] = []

        def fileno(self) -> int:
            raise AttributeError("no fileno")

        def write(self, data: str) -> int:
            self.written.append(data)
            return len(data)

    # R108-TEST-S3 (SHM-04): plain OSError (NOT io.UnsupportedOperation, which also
    # subclasses ValueError) from stderr.fileno() must fall back to stderr.write().
    class _PlainOsErrFilenoStream:
        def __init__(self) -> None:
            self.written: list[str] = []

        def fileno(self) -> int:
            raise OSError("plain OSError from fileno")

        def write(self, data: str) -> int:
            self.written.append(data)
            return len(data)

    for weird_stream in (
        _NonCallableFilenoStream(),
        _TypeErrorFilenoStream(),
        _AttrErrWriteStream(),
        _PlainOsErrFilenoStream(),
    ):
        with mock.patch.object(sys, "stderr", weird_stream):
            shim_mod._write_stderr_best_effort("weird fileno\n")
        assert weird_stream.written == ["weird fileno\n"]

    # R108-TEST-S3 (SHM-09, SHM-10): plain OSError (distinct from UnsupportedOperation),
    # plain ValueError from a closed TextIOWrapper, and AttributeError from sys.stdin/sys.stdout
    # fileno() during EPIPE devnull redirection must all be handled cleanly.
    odd_pipe_r, odd_pipe_w = os.pipe()
    try:
        closed_std_wrapper = io.TextIOWrapper(
            io.FileIO(odd_pipe_w, mode="wb", closefd=False), encoding="utf-8"
        )
        closed_std_wrapper.close()
        for odd_in, odd_out in (
            (_NonCallableFilenoStream(), _TypeErrorFilenoStream()),
            (_TypeErrorFilenoStream(), _NonCallableFilenoStream()),
            (_PlainOsErrFilenoStream(), closed_std_wrapper),
            (closed_std_wrapper, _PlainOsErrFilenoStream()),
            (_AttrErrWriteStream(), _AttrErrWriteStream()),
        ):
            with (
                mock.patch.object(sys, "stdin", odd_in),
                mock.patch.object(sys, "stdout", odd_out),
                mock.patch.object(sys, "stderr", _FailingFdStream(2)),
                mock.patch.object(shim_mod.os, "open", return_value=98) as m_open,
                mock.patch.object(shim_mod.os, "dup2") as m_dup2,
                mock.patch.object(shim_mod.os, "close") as m_close,
            ):
                shim_mod._write_stderr_best_effort("odd stdin/stdout fileno\n")
            m_open.assert_called_once_with(os.devnull, os.O_WRONLY)
            m_dup2.assert_called_once_with(98, 2)
            m_close.assert_called_once_with(98)
    finally:
        os.close(odd_pipe_w)
        os.close(odd_pipe_r)


def test_f07_workspace_install_is_portable_with_no_machine_local_paths(tmp_path: Path) -> None:
    """F-07, REM-02 & REM-04: workspace install has zero host-local paths in ANY file (including manifest) and runnable skill script paths."""
    from pact_harness.install.antigravity import _relativize_plugin_refs

    source = pin_plugin_root()
    workspace = tmp_path / "portable-repo"
    workspace.mkdir()
    result = install_antigravity(source, scope="workspace", target=workspace)
    plugin_dir = result.plugin_dir

    # hooks.json: python3 + relative ./scripts/pact-hook.py + all 6 events, no $PLUGIN_ROOT
    hooks_text = (plugin_dir / "hooks.json").read_text(encoding="utf-8")
    assert "$PLUGIN_ROOT" not in hooks_text
    hooks_doc = json.loads(hooks_text)
    spec = hooks_doc["pact-harness"]
    assert set(spec.keys()) == {
        "SessionStart",
        "PreInvocation",
        "PostInvocation",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    }
    assert spec["SessionStart"][0]["command"] == "python3 -P ./scripts/pact-hook.py --event SessionStart"
    assert spec["PostInvocation"][0]["command"] == "python3 -P ./scripts/pact-hook.py --event PostInvocation"

    # scripts/pact-hook.py omits machine-local _CHECKOUT_SRC
    shim_text = (plugin_dir / "scripts" / "pact-hook.py").read_text(encoding="utf-8")
    assert "_CHECKOUT_SRC = None" in shim_text

    # pact-config.json omits machine-local pluginRoot, uses portable python3, emits warmWorker=True
    cfg = json.loads((plugin_dir / CONFIG_NAME).read_text(encoding="utf-8"))
    assert "pluginRoot" not in cfg
    assert "stateRoot" not in cfg
    assert cfg["python"] == "python3"
    assert cfg["warmWorker"] is True

    # REM-02: workspace .pact-antigravity.json omits sourcePlugin completely
    ws_manifest = json.loads((plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "sourcePlugin" not in ws_manifest

    # mcp_config.json uses portable python3, omits --plugin-root / PYTHONPATH / PACT_HOME,
    # and uses ${PLUGIN_ROOT} only in env (never command)
    mcp = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    pact_mcp = mcp["mcpServers"]["pact"]
    assert pact_mcp["command"] == "python3"
    assert "${PLUGIN_ROOT}" not in pact_mcp["command"]
    assert pact_mcp["args"] == ["-P", "-m", "pact_harness", "mcp", "serve", "--adapter", "antigravity"]
    assert pact_mcp["env"] == {"ANTIGRAVITY_PLUGIN_ROOT": "${PLUGIN_ROOT}"}

    # Zero machine-local paths in EVERY regular file under workspace plugin_dir (including manifest!)
    forbidden_needles = (str(source.resolve()), str(tmp_path), sys.executable)
    all_files = sorted(p for p in plugin_dir.rglob("*") if p.is_file())
    assert (plugin_dir / MANIFEST_NAME) in all_files
    for path in all_files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in forbidden_needles:
            assert needle not in text, f"machine-local path {needle!r} leaked into {path}"

    # REM-04: workspace pact-prune-memory/references/full.md has portable repo-root-relative cli.py path
    ws_prune_full = (plugin_dir / "skills" / "pact-prune-memory" / "references" / "full.md").read_text(
        encoding="utf-8"
    )
    assert ".agents/plugins/pact/skills/pact-memory/scripts/cli.py" in ws_prune_full
    assert (workspace / ".agents/plugins/pact/skills/pact-memory/scripts/cli.py").is_file()

    # REM-04 & COLD-R85-S1: bare root_str, unbundled scripts/, and hooks/hooks.json rewrite to
    # ${PACT_PLUGIN_ROOT}, while bundled hooks/**/*.py rewrite to .agents/plugins/pact/hooks/...
    # when include_skills=True (and fall back to ${PACT_PLUGIN_ROOT}/hooks/... under --no-skills).
    assert (
        _relativize_plugin_refs(
            f"root={source.resolve()} bundled={source.resolve()}/hooks/x.py "
            f"unbundled={source.resolve()}/scripts/x.py manifest={source.resolve()}/hooks/hooks.json",
            source.resolve(),
            portable_workspace=True,
        )
        == "root=${PACT_PLUGIN_ROOT} bundled=.agents/plugins/pact/hooks/x.py "
        "unbundled=${PACT_PLUGIN_ROOT}/scripts/x.py manifest=${PACT_PLUGIN_ROOT}/hooks/hooks.json"
    )
    assert (
        _relativize_plugin_refs(
            f"root={source.resolve()} file={source.resolve()}/hooks/x.py",
            source.resolve(),
            portable_workspace=True,
            include_skills=False,
        )
        == "root=${PACT_PLUGIN_ROOT} file=${PACT_PLUGIN_ROOT}/hooks/x.py"
    )

    # REM-04: global install rewrites skill script path to installed plugin's own cli.py
    global_res = install_antigravity(source, scope="global", antigravity_home=tmp_path / "agy-global-cli")
    global_prune_full = (
        global_res.plugin_dir / "skills" / "pact-prune-memory" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    expected_global_cli = str((global_res.plugin_dir.resolve() / "skills" / "pact-memory" / "scripts" / "cli.py"))
    assert expected_global_cli in global_prune_full
    assert Path(expected_global_cli).is_file()

    # Protocols and reference bundled as real files, zero symlinks anywhere under plugin_dir
    assert len(list((plugin_dir / "protocols").glob("*.md"))) == 22
    assert len(list((plugin_dir / "reference").glob("*.md"))) == 3
    assert [p for p in plugin_dir.rglob("*") if p.is_symlink()] == []

    # REM-02: workspace reinstall & uninstall remain 100% functional without sourcePlugin
    reinstalled = install_antigravity(source, scope="workspace", target=workspace)
    assert "sourcePlugin" not in json.loads((reinstalled.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    uninstalled = uninstall_antigravity(scope="workspace", target=workspace)
    assert uninstalled.removed is True
    assert not plugin_dir.exists()


def test_f09_f18_f19_f28_f31_playbook_notes_dynamic_rules_mcp_isolation_and_logo(
    tmp_path: Path,
) -> None:
    """F-09/F-18/F-19/F-28/F-31: aligned playbook notes, dynamic rule counts, reviewer inheritMcp, 128x128 logo, MCP env."""
    import xml.etree.ElementTree as ET
    from pact_harness.install.antigravity import _render_rules_md
    from pact_harness.playbook.compile import _PLATFORM_NOTES

    # F-18 & F-31 & R82-Cold-N1: _PLATFORM_NOTES["antigravity"] matches live agy 1.6.1 with zero stale tool names
    agy_notes = _PLATFORM_NOTES["antigravity"]
    assert "agy 1.6.1" in agy_notes
    assert ("agy 1.6." + "0") not in agy_notes
    for required in (
        "run_command",
        "invoke_subagent(Subagents=[",
        "PostInvocation",
        "PostToolUse.result",
        "rootConversationId",
        "pact_team_create",
        "pact_task_update",
        "pact_message_send",
        'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"',
        "inheritMcp: false",
    ):
        assert required in agy_notes, f"missing {required!r} in _PLATFORM_NOTES['antigravity']"
    for stale in (
        "find_by_name",
        "list_dir",
        "grep_search",
        "lookup_skill",
        "view_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "send_command_input",
        "google_search",
        "read_url_content",
    ):
        assert stale not in agy_notes, f"stale tool {stale!r} in _PLATFORM_NOTES['antigravity']"

    # F-18: _render_rules_md computes agent/command/skill counts dynamically
    synthetic_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=True,
        coverage_counts=(21, 8, 29, 25, 10, 35),
        agent_count=7,
        specialist_count=6,
        command_count=5,
        vendored_skill_count=9,
        workflow_commands=("pact-bootstrap", "pact-alpha", "pact-beta"),
    )
    assert "7 agents (1 orchestrator + 6 specialists)" in synthetic_rules
    assert "14 skills" in synthetic_rules
    assert "6 specialist subagents" in synthetic_rules
    assert "`/pact-alpha`, `/pact-beta`" in synthetic_rules
    assert len(synthetic_rules.encode("utf-8")) <= MAX_RULE_BYTES
    # COLD-R86-N2: rules/AGENTS.md notes references/full-skill.md fallback when a vendored
    # skill already ships references/full.md, across both Step 4 and Tool Vocabulary Map.
    expected_split_guidance = (
        "`references/full.md`, or `references/full-skill.md` when a vendored skill "
        "already ships `references/full.md`"
    )
    assert synthetic_rules.count(expected_split_guidance) == 2
    for alt_cmds, alt_count in (
        (("pact-bootstrap",), 1),
        ((), 0),
        ((), 1),
    ):
        alt_rules = _render_rules_md(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            include_mcp=True,
            coverage_counts=(21, 8, 29, 25, 10, 35),
            command_count=alt_count,
            vendored_skill_count=3,
            workflow_commands=alt_cmds,
        )
        assert alt_rules.count(expected_split_guidance) == 2
        assert len(alt_rules.encode("utf-8")) <= MAX_RULE_BYTES

    # F-09: resolve_antigravity_home docstring explicitly marks ANTIGRAVITY_CONFIG_DIR as installer override
    doc = " ".join((resolve_antigravity_home.__doc__ or "").split())
    assert "installer destination override" in doc
    assert "does not natively read" in doc

    # F-19, F-28, F-31 on global install with explicit state_root
    source = pin_plugin_root()
    custom_state = tmp_path / "global-state"
    res = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-global",
        state_root=custom_state,
    )
    mcp = json.loads((res.plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    env_map = mcp["mcpServers"]["pact"]["env"]
    assert env_map["PACT_HOME"] == str(custom_state)
    assert env_map["CLAUDE_CONFIG_DIR"] == str(custom_state)
    assert env_map["ANTIGRAVITY_PLUGIN_ROOT"] == "${PLUGIN_ROOT}"

    for reviewer in ("pact-auditor", "pact-security-engineer"):
        front, _ = split_frontmatter((res.plugin_dir / "agents" / f"{reviewer}.md").read_text(encoding="utf-8"))
        assert front["inheritMcp"] == "false"
        assert front["inheritCustomizations"] == "true"

    svg_root = ET.fromstring((res.plugin_dir / "assets" / "logo.svg").read_text(encoding="utf-8"))
    assert svg_root.attrib["viewBox"] == "0 0 128 128"
    assert svg_root.attrib["width"] == "128"
    assert svg_root.attrib["height"] == "128"


def test_f24_rollback_cleans_children_when_destination_preexisted_as_empty_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-24: mid-install failure into a pre-existing empty destination cleans children while keeping the empty dir."""
    from pact_harness.install import antigravity as agy_install_mod

    source = pin_plugin_root()
    agy_home = tmp_path / "agy-empty-dest"
    preexisting = agy_home / "plugins" / PLUGIN_NAME
    preexisting.mkdir(parents=True)
    assert list(preexisting.iterdir()) == []

    original_render = agy_install_mod._render_agent_md

    def _boom(*args, **kwargs):
        assert any(preexisting.iterdir()), "rollback test must fail AFTER children were written"
        raise RuntimeError("simulated mid-install failure on empty dir")

    monkeypatch.setattr(agy_install_mod, "_render_agent_md", _boom)
    with pytest.raises(RuntimeError, match="simulated mid-install failure"):
        install_antigravity(source, antigravity_home=agy_home)

    # Pre-existing empty directory itself is preserved, with zero stray children left behind
    assert preexisting.is_dir() and not preexisting.is_symlink()
    assert list(preexisting.iterdir()) == []

    # Retry succeeds cleanly after clearing the injected fault
    monkeypatch.setattr(agy_install_mod, "_render_agent_md", original_render)
    recovered = install_antigravity(source, antigravity_home=agy_home)
    assert (recovered.plugin_dir / "plugin.json").is_file()


def test_f22_autouse_isolation_strips_host_env_prefixes_and_preserves_pact_gh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F-22 & REM-07: autouse isolation & _strip_host_adapter_env strip AGY_/ANTIGRAVITY_/DSH_/CLAUDE_/KIMI_/PACT_* while preserving PACT_GH."""
    assert os.environ.get("PACT_ANTIGRAVITY_WARM") == "0"
    original_gh = os.environ.get("PACT_GH")
    assert original_gh, "conftest.py PACT_GH mock must be preserved"

    dirty_vars = {
        "AGY_SESSION_ID": "dirty-agy",
        "ANTIGRAVITY_CONFIG_DIR": "/dirty/agy",
        "ANTIGRAVITY_CONVERSATION_ID": "dirty-conv",
        "ANTIGRAVITY_SESSION_ID": "dirty-sess",
        "DSH_SESSION_ID": "dirty-dsh",
        "CLAUDE_CONFIG_DIR": "/dirty/claude",
        "KIMI_CODE_HOME": "/dirty/kimi",
        "PACT_ADAPTER": "dirty-adapter",
    }
    for key, val in dirty_vars.items():
        monkeypatch.setenv(key, val)
        assert os.environ.get(key) == val

    _strip_host_adapter_env(monkeypatch)
    for key in dirty_vars:
        assert key not in os.environ, f"{key} was not stripped"
    assert os.environ.get("PACT_GH") == original_gh


def test_rem03_warm_worker_config_emitted_preserved_and_discarded_on_workspace(
    tmp_path: Path,
) -> None:
    """REM-03: warmWorker defaults to True, preserves False on global reinstall, rejects non-bool, and reports discard on workspace reinstall."""
    source = pin_plugin_root()

    # Global fresh install emits warmWorker=True
    agy_home = tmp_path / "agy-warm"
    first = install_antigravity(source, scope="global", antigravity_home=agy_home)
    cfg = json.loads(first.config_path.read_text(encoding="utf-8"))
    assert cfg["warmWorker"] is True

    # Global reinstall preserves explicit warmWorker=False
    cfg["warmWorker"] = False
    first.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    second = install_antigravity(source, scope="global", antigravity_home=agy_home)
    cfg2 = json.loads(second.config_path.read_text(encoding="utf-8"))
    assert cfg2["warmWorker"] is False

    # Invalid non-bool warmWorker is rejected on global reinstall until --reset
    cfg2["warmWorker"] = "false"
    second.config_path.write_text(json.dumps(cfg2, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="warmWorker.*boolean"):
        install_antigravity(source, scope="global", antigravity_home=agy_home)

    # --reset restores warmWorker=True
    reset_res = install_antigravity(source, scope="global", antigravity_home=agy_home, reset=True)
    assert json.loads(reset_res.config_path.read_text(encoding="utf-8"))["warmWorker"] is True

    # Workspace reinstall discards warmWorker=False and reports it under config-only note
    ws = tmp_path / "ws-warm"
    ws.mkdir()
    ws_first = install_antigravity(source, scope="workspace", target=ws)
    ws_cfg = json.loads(ws_first.config_path.read_text(encoding="utf-8"))
    assert ws_cfg["warmWorker"] is True
    ws_cfg["warmWorker"] = False
    ws_first.config_path.write_text(json.dumps(ws_cfg, indent=2) + "\n", encoding="utf-8")

    ws_re = install_antigravity(source, scope="workspace", target=ws)
    assert json.loads(ws_re.config_path.read_text(encoding="utf-8"))["warmWorker"] is True
    assert any(
        "workspace reinstall did not carry forward" in note and "warmWorker" in note
        for note in ws_re.notes
    ), ws_re.notes


def test_rem05_read_only_allowlist_protocols_subdir_and_escaping_skill_md(tmp_path: Path) -> None:
    """REM-05: read-only allowlist excludes Agent/invoke_subagent; protocols/ subdir reinstalls cleanly; escaping SKILL.md symlink is rejected."""
    import shutil

    # 1) Read-only reviewer allowlist excludes Agent/invoke_subagent even when declared in metadata
    for role in ("pact-auditor", "pact-security-engineer"):
        persona = Persona(
            name=role,
            description="Reviewer",
            body="Review body",
            source=Path("agents") / f"{role}.md",
            metadata={"tools": ["Read", "Write", "Edit", "Bash", "Agent", "WebSearch"]},
        )
        tools = _tools_for_persona(persona)
        assert set(tools) == {"read_file", "search_web", "send_message", "ask_question"}
        assert "invoke_subagent" not in tools
        assert "define_subagent" not in tools

    # 2) Protocols subdirectory inside plugin source reinstalls cleanly and fails pre-flight if blocked by file
    source = pin_plugin_root()
    synth_plugin = tmp_path / "synth-plugin"
    shutil.copytree(source, synth_plugin, symlinks=True)
    nested_proto_dir = synth_plugin / "protocols" / "nested"
    nested_proto_dir.mkdir(parents=True, exist_ok=True)
    (nested_proto_dir / "extra.md").write_text("# Nested protocol\n", encoding="utf-8")

    agy_home = tmp_path / "agy-proto-sub"
    first = install_antigravity(synth_plugin, antigravity_home=agy_home)
    assert (first.plugin_dir / "protocols" / "nested" / "extra.md").is_file()
    # Reinstall over existing protocols/nested directory must succeed (pre-flight treats dir as dir)
    second = install_antigravity(synth_plugin, antigravity_home=agy_home)
    assert (second.plugin_dir / "protocols" / "nested" / "extra.md").is_file()
    # Replacing protocols/nested with a regular file triggers pre-flight failure
    shutil.rmtree(second.plugin_dir / "protocols" / "nested")
    (second.plugin_dir / "protocols" / "nested").write_text("file blocking dir", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        install_antigravity(synth_plugin, antigravity_home=agy_home)

    # 3) Escaping symlink at a vendored skill's SKILL.md is rejected before reading
    outside_md = tmp_path / "outside-skill.md"
    outside_md.write_text("---\nname: evil\ndescription: x\n---\nsecret\n", encoding="utf-8")
    evil_skill_md = synth_plugin / "skills" / "pact-teachback" / "SKILL.md"
    evil_skill_md.unlink()
    evil_skill_md.symlink_to(outside_md)
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        install_antigravity(synth_plugin, antigravity_home=tmp_path / "agy-evil-skill")


def test_cold_n4_state_root_rejects_dot_segments_and_normalizes_relative_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """COLD-N4 / R45-C-N1: reject dot-segment and relative state_root pre-flight (zero writes), expand ~/ and persist absolute paths across config/MCP/result, and validate preserved paths."""
    source = pin_plugin_root()

    # 1) Raw dot-segment paths fail pre-flight without writing any plugin files
    for bad_state in ("../pact-state", "./rel-state", "/tmp/a/../b", Path("/tmp/a/../b")):
        agy_home = tmp_path / f"agy-bad-{abs(hash(str(bad_state)))}"
        with pytest.raises(AntigravityInstallError, match="dot segments"):
            preflight_install_destination(
                scope="global", antigravity_home=agy_home, explicit_state_root=bad_state
            )
        with pytest.raises(AntigravityInstallError, match="dot segments"):
            install_antigravity(source, antigravity_home=agy_home, state_root=bad_state)
        assert not (agy_home / "plugins" / PLUGIN_NAME).exists(), bad_state

    # 1b) R45-C-N1: clean relative state_root is also rejected pre-flight with zero writes
    #     (1:1 parity with pact doctor, pact antigravity hook, and pact-config.json stateRoot)
    work_dir = tmp_path / "cwd-rel"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)
    for rel_state in ("rel-state", Path("rel-state")):
        agy_rel = tmp_path / f"agy-rel-reject-{type(rel_state).__name__}"
        with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
            preflight_install_destination(
                scope="global", antigravity_home=agy_rel, explicit_state_root=rel_state
            )
        with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
            install_antigravity(source, antigravity_home=agy_rel, state_root=rel_state)
        assert not (agy_rel / "plugins" / PLUGIN_NAME).exists(), rel_state
        assert not (work_dir / "rel-state").exists()

    # 2) Tilde (~/) under an absolute HOME expands and persists identically everywhere
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    expected_abs = fake_home / "custom-state"

    agy_home = tmp_path / "agy-tilde-abs"
    result = install_antigravity(source, antigravity_home=agy_home, state_root="~/custom-state")
    assert result.state_root == expected_abs
    assert result.state_root.is_absolute()

    cfg = json.loads(result.config_path.read_text(encoding="utf-8"))
    assert cfg["stateRoot"] == str(expected_abs)

    assert result.mcp_config_path is not None
    mcp_cfg = json.loads(result.mcp_config_path.read_text(encoding="utf-8"))
    pact_server = mcp_cfg["mcpServers"]["pact"]
    assert pact_server["env"]["PACT_HOME"] == str(expected_abs)
    assert pact_server["env"]["CLAUDE_CONFIG_DIR"] == str(expected_abs)
    args = pact_server["args"]
    idx = args.index("--state-root")
    assert args[idx + 1] == str(expected_abs)

    # Real hook invocation succeeds against the normalized absolute stateRoot
    proc = subprocess.run(
        [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
        input=json.dumps(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-cold-n4",
                "toolCall": {"name": "read_file", "args": {"Path": "/tmp/demo.txt"}},
            }
        ),
        capture_output=True,
        text=True,
        cwd=str(result.plugin_dir),
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip()) == {"decision": "allow"}

    # 3) Preserved dot-segment / relative / ENOTDIR stateRoot & warmSocket refused until --reset
    cfg["stateRoot"] = "../evil-preserved"
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="dot segments"):
        install_antigravity(source, antigravity_home=agy_home)

    # NIT-R46-01 (W15c kill): preserved relative stateRoot fails both preflight & install
    cfg["stateRoot"] = "rel-preserved"
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
        preflight_install_destination(scope="global", antigravity_home=agy_home)
    with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
        install_antigravity(source, antigravity_home=agy_home)

    # R46-N1: <regfile>/child (ENOTDIR) fails closed via os.lstat() on explicit & preserved stateRoot
    reg_parent = tmp_path / "state-reg-parent"
    reg_parent.write_text("regular-file\n", encoding="utf-8")
    enotdir_state = reg_parent / "child"
    agy_enotdir = tmp_path / "agy-enotdir"
    with pytest.raises(AntigravityInstallError, match="not a valid directory path"):
        preflight_install_destination(
            scope="global", antigravity_home=agy_enotdir, explicit_state_root=enotdir_state
        )
    with pytest.raises(AntigravityInstallError, match="not a valid directory path"):
        install_antigravity(source, antigravity_home=agy_enotdir, state_root=enotdir_state)
    assert not (agy_enotdir / "plugins" / PLUGIN_NAME).exists()

    cfg["stateRoot"] = str(enotdir_state)
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not a valid directory path"):
        preflight_install_destination(scope="global", antigravity_home=agy_home)
    with pytest.raises(AntigravityInstallError, match="not a valid directory path"):
        install_antigravity(source, antigravity_home=agy_home)

    cfg.pop("stateRoot")
    cfg["warmSocket"] = "/tmp/../evil.sock"
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="dot segments"):
        install_antigravity(source, antigravity_home=agy_home)

    # COLD-R93-B2 / COLD-R93-S1 install fs parity:
    # (a) Explicit stateRoot rejects non-ASCII-space whitespace and leading whitespace,
    #     while preserving trailing POSIX ASCII spaces verbatim.
    for bad_exp_sr, exp_pat in (
        ("\u00a0", "non-ASCII-space whitespace"),
        (f"{tmp_path}/sr\u00a0bad", "non-ASCII-space whitespace"),
        (f" {tmp_path}/sr-lead", "leading whitespace"),
    ):
        with pytest.raises(AntigravityInstallError, match=exp_pat):
            preflight_install_destination(
                scope="global", antigravity_home=tmp_path / "agy-bad-exp-sr", explicit_state_root=bad_exp_sr
            )
        with pytest.raises(AntigravityInstallError, match=exp_pat):
            install_antigravity(
                source, antigravity_home=tmp_path / "agy-bad-exp-sr", state_root=bad_exp_sr
            )
    trail_exp_sr = tmp_path / "trail-exp-sr "
    trail_exp_sr.mkdir()
    assert (
        preflight_install_destination(
            scope="global", antigravity_home=tmp_path / "agy-trail-exp-sr", explicit_state_root=str(trail_exp_sr)
        )
        is None
    )

    # (b) Preserved stateRoot rejects non-ASCII-space whitespace and leading whitespace with --reset hint,
    #     while pure ASCII blanks normalize to None and trailing POSIX ASCII spaces are preserved verbatim.
    cfg.pop("warmSocket", None)
    for bad_pres_sr, pres_pat in (
        ("\u00a0", "non-ASCII-space whitespace"),
        (f"{tmp_path}/pres\u00a0bad", "non-ASCII-space whitespace"),
        (f" {tmp_path}/pres-lead", "leading whitespace"),
    ):
        cfg["stateRoot"] = bad_pres_sr
        result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match=pres_pat) as exc_pf_sr:
            preflight_install_destination(scope="global", antigravity_home=agy_home)
        assert "--reset" in str(exc_pf_sr.value)
        with pytest.raises(AntigravityInstallError, match=pres_pat):
            install_antigravity(source, antigravity_home=agy_home)
    cfg["stateRoot"] = "   "
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    assert preflight_install_destination(scope="global", antigravity_home=agy_home) is None
    trail_pres_sr = tmp_path / "trail-pres-sr "
    trail_pres_sr.mkdir()
    cfg["stateRoot"] = str(trail_pres_sr)
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    assert preflight_install_destination(scope="global", antigravity_home=agy_home) == trail_pres_sr
    cfg.pop("stateRoot", None)

    # (c) Preserved python rejects empty, blank, and leading/trailing-whitespace strings with --reset hint,
    #     while null stays unset, explicit --python override bypasses preserved python validation, and --reset recovers.
    for bad_pres_py, py_pat in (
        ("", "non-empty Python interpreter path"),
        ("   ", "non-empty Python interpreter path"),
        (f" {sys.executable} ", "leading or trailing whitespace"),
    ):
        cfg["python"] = bad_pres_py
        result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match=py_pat) as exc_pf_py:
            preflight_install_destination(scope="global", antigravity_home=agy_home)
        assert "--reset" in str(exc_pf_py.value)
        with pytest.raises(AntigravityInstallError, match=py_pat):
            install_antigravity(source, antigravity_home=agy_home)
    # Explicit --python overrides invalid preserved python cleanly (validate_python=False path).
    assert (
        preflight_install_destination(
            scope="global", antigravity_home=agy_home, explicit_python=sys.executable
        )
        is None
    )
    cfg["python"] = None
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    assert preflight_install_destination(scope="global", antigravity_home=agy_home) is None
    # Restore bad preserved python right before reset_res to verify reset=True recovers cleanly.
    cfg["python"] = "   "
    result.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    reset_res = install_antigravity(source, antigravity_home=agy_home, reset=True)
    assert reset_res.state_root is None
    assert reset_res.warm_socket is None


def test_cold_n6_shim_stdlib_config_parity_for_all_bridge_fields(tmp_path: Path) -> None:
    """COLD-N6: broken-PYTHONPATH shim validates defaultRole, warmWorker, stateRoot, warmSocket, pluginRoot, and python 1:1 with load_bridge_config()."""
    plugin_dir = tmp_path / "cold-n6-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    config_path = plugin_dir / CONFIG_NAME

    broken_pkg_root = tmp_path / "broken-src"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    def _run_pretooluse(cfg: dict) -> dict:
        config_path.write_text(json.dumps(cfg), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
            input="{}",
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip())

    # Every malformed BridgeConfig field must fail CLOSED even under mode="off" or enforceGates=[]
    for bad_cfg in (
        {"mode": "off", "defaultRole": "INVALID"},
        {"mode": "off", "defaultRole": "teammate"},
        {"mode": "off", "defaultRole": None},
        {"mode": "off", "default_role": None},
        {"mode": "shadow", "enforceGates": [], "warmWorker": "yes"},
        {"mode": "off", "warmWorker": 1},
        {"mode": "off", "warm_worker": "false"},
        {"mode": "shadow", "enforceGates": [], "stateRoot": "../bad"},
        {"mode": "off", "state_root": "/tmp/a/../b"},
        {"mode": "off", "stateRoot": 123},
        {"mode": "shadow", "enforceGates": [], "warmSocket": "/tmp/../bad.sock"},
        {"mode": "off", "warm_socket": "./bad.sock"},
        {"mode": "off", "warmSocket": 456},
        {"mode": "shadow", "enforceGates": [], "python": 123},
        {"mode": "off", "pluginRoot": 99},
        {"mode": "off", "plugin_root": ["bad"]},
    ):
        out = _run_pretooluse(bad_cfg)
        assert out["decision"] == "deny", f"expected fail-closed deny for {bad_cfg!r}, got {out!r}"

    # Genuinely valid non-enforcing configs still allow cleanly
    for valid_allow_cfg in (
        {"mode": "off"},
        {
            "mode": "off",
            "defaultRole": "lead",
            "warmWorker": False,
            "stateRoot": "/tmp/ok-state",
            "warmSocket": "/tmp/ok.sock",
            "pluginRoot": "/tmp/ok-plugin",
            "python": "/usr/bin/python3",
        },
        {"mode": "shadow", "enforceGates": []},
        {
            "mode": "shadow",
            "enforceGates": [],
            "warmWorker": None,
            "stateRoot": "",
            "warmSocket": "   ",
            "pluginRoot": None,
            "python": None,
        },
    ):
        out = _run_pretooluse(valid_allow_cfg)
        assert out == {"decision": "allow"}, f"expected allow for {valid_allow_cfg!r}, got {out!r}"


def test_sec_b5_res_shim_unified_secret_redaction_and_multiline_boundaries(tmp_path: Path) -> None:
    """SEC-B5-RES: shim redacts truncated quotes, colon/hyphen/prefix keys, AccountKey=, 20+ AIza keys, and respects newline boundaries before flattening."""
    plugin_dir = tmp_path / "sec-b5-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (plugin_dir / CONFIG_NAME).write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")

    broken_pkg_root = tmp_path / "broken-src"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    broken_init = broken_pkg_root / "pact_harness" / "__init__.py"
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    cases = [
        ('password = "SuperSecretPasswor...', "SuperSecretPasswor", None),
        ('password: "mysecret123"', "mysecret123", None),
        ("DB_PASSWORD=topsecret", "topsecret", None),
        ("api-key: secret_val_99", "secret_val_99", None),
        ("AccountKey=abcd1234==", "abcd1234==", None),
        ("AIzaSyAbCdEfGhIjKlMnOpQr", "AIzaSyAbCdEfGhIjKlMnOpQr", None),
        ('password = "SuperSecretPasswor...\nsafe second line', "SuperSecretPasswor", "safe second line"),
        ('password = "Super Secret\r\nsafe crlf line', "Super Secret", "safe crlf line"),
    ]
    for raw_error, secret_fragment, preserved_line in cases:
        broken_init.write_text(
            f"raise RuntimeError({raw_error!r})\n",
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
            input="{}",
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        out = json.loads(proc.stdout.strip())
        assert out["decision"] == "deny"
        for channel_name, text in (("reason", out["reason"]), ("stderr", proc.stderr)):
            assert secret_fragment not in text, f"leaked {secret_fragment!r} in {channel_name}: {text!r}"
            assert "[REDACTED]" in text, f"missing [REDACTED] in {channel_name}: {text!r}"
            if preserved_line is not None:
                assert preserved_line in text, (
                    f"multiline redaction consumed trailing line {preserved_line!r} in {channel_name}: {text!r}"
                )


def test_cold_n9_shim_stdin_peek_uses_anchored_hook_event_name_regex(tmp_path: Path) -> None:
    """COLD-N9: truncated (>4 KiB) PreInvocation frame mentioning 'PreToolUse'/'Stop' returns {}, while truncated PreToolUse/Stop frames still match."""
    plugin_dir = tmp_path / "cold-n9-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (plugin_dir / CONFIG_NAME).write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")

    broken_pkg_root = tmp_path / "broken-src"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    def _invoke_no_event(stdin_payload: str) -> dict:
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py"],
            input=stdin_payload,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip())

    # 1) >4096-byte truncated PreInvocation mentioning "PreToolUse" and "Stop" in user input -> {}
    preinv_frame = json.dumps(
        {
            "hookEventName": "PreInvocation",
            "lastUserInput": "Please explain PreToolUse and Stop hook semantics " + ("a" * 5000),
        }
    )
    assert len(preinv_frame) > 4096
    assert _invoke_no_event(preinv_frame) == {}

    # 2) >4096-byte truncated PreToolUse frame with hookEventName near the start -> fail-closed deny
    pretool_frame = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "x" * 5000}},
        }
    )
    assert len(pretool_frame) > 4096
    out_pretool = _invoke_no_event(pretool_frame)
    assert out_pretool["decision"] == "deny"
    assert out_pretool["reason"].startswith("PACT harness unavailable:")

    # 3) >4096-byte truncated Stop frame with hookEventName near the start -> allow
    stop_frame = json.dumps(
        {
            "hookEventName": "Stop",
            "transcript": "y" * 5000,
        }
    )
    assert len(stop_frame) > 4096
    assert _invoke_no_event(stop_frame) == {"decision": "allow"}


def test_r4_c9_shim_has_no_dead_helpers_and_gate_validator_ssot() -> None:
    """R4-C9 & R4-C2 SSOT: every helper/constant in generated scripts/pact-hook.py is referenced, and _validate_known_enforce_gates emits the canonical unknown-gate format."""
    shim_source = _render_hook_shim(None)
    tree = ast.parse(shim_source, filename="pact-hook.py")

    defined_funcs = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    defined_consts = {
        target.id
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    } | {
        node.target.id
        for node in tree.body
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    }
    loaded_names = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }

    assert "_sanitize_reason" not in defined_funcs
    assert defined_funcs - loaded_names == set(), (
        f"unreferenced function(s) in rendered hook shim: {sorted(defined_funcs - loaded_names)}"
    )
    assert defined_consts - loaded_names == set(), (
        f"unreferenced constant(s) in rendered hook shim: {sorted(defined_consts - loaded_names)}"
    )

    known = _known_gate_ids()
    assert "git_commit_check" in known
    _validate_known_enforce_gates(("git_commit_check",))
    with pytest.raises(
        AntigravityInstallError,
        match=r'unknown gate "nonexistent_gate"; known: .*git_commit_check',
    ):
        _validate_known_enforce_gates(("nonexistent_gate",))


def test_r5_b2_global_install_avoids_pact_home_split_brain_without_state_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R5-B2: global install without --state-root omits PACT_HOME/CLAUDE_CONFIG_DIR from mcp_config.json (matching omitted stateRoot); explicit --state-root pins both."""
    source = pin_plugin_root()

    # 1) Global install with PACT_HOME exported in env, NO --state-root -> zero install-time PACT_HOME leaked
    staged_state = str(tmp_path / "stage-pact-home")
    monkeypatch.setenv("PACT_HOME", staged_state)
    agy_unpinned = tmp_path / "agy-unpinned"
    res_unpinned = install_antigravity(source, scope="global", antigravity_home=agy_unpinned)

    cfg_text = res_unpinned.config_path.read_text(encoding="utf-8")
    assert res_unpinned.mcp_config_path is not None
    mcp_text = res_unpinned.mcp_config_path.read_text(encoding="utf-8")
    assert staged_state not in cfg_text
    assert staged_state not in mcp_text

    cfg_unpinned = json.loads(cfg_text)
    mcp_unpinned = json.loads(mcp_text)["mcpServers"]["pact"]
    assert "stateRoot" not in cfg_unpinned
    assert "--state-root" not in mcp_unpinned["args"]
    assert "PACT_HOME" not in mcp_unpinned["env"]
    assert "CLAUDE_CONFIG_DIR" not in mcp_unpinned["env"]
    assert mcp_unpinned["env"]["ANTIGRAVITY_PLUGIN_ROOT"] == "${PLUGIN_ROOT}"

    # 2) Global install WITH explicit --state-root pins both pact-config.json and mcp_config.json identically
    pinned_state = tmp_path / "pinned-state"
    agy_pinned = tmp_path / "agy-pinned"
    res_pinned = install_antigravity(
        source,
        scope="global",
        antigravity_home=agy_pinned,
        state_root=pinned_state,
    )
    cfg_pinned = json.loads(res_pinned.config_path.read_text(encoding="utf-8"))
    assert res_pinned.mcp_config_path is not None
    mcp_pinned = json.loads(res_pinned.mcp_config_path.read_text(encoding="utf-8"))[
        "mcpServers"
    ]["pact"]
    assert cfg_pinned["stateRoot"] == str(pinned_state)
    sr_idx = mcp_pinned["args"].index("--state-root")
    assert mcp_pinned["args"][sr_idx + 1] == str(pinned_state)
    assert mcp_pinned["env"]["PACT_HOME"] == str(pinned_state)
    assert mcp_pinned["env"]["CLAUDE_CONFIG_DIR"] == str(pinned_state)

    # 2b) COLD-R110-N1: _render_mcp_config drops redundant mcp_state_root so args and env stay
    #     in strict lockstep for both global and workspace scopes.
    import inspect as _inspect_r110
    from pact_harness.install import _antigravity_render as _ag_render_r110

    assert "mcp_state_root" not in _inspect_r110.signature(
        _ag_render_r110._render_mcp_config
    ).parameters
    with pytest.raises(TypeError):
        _ag_render_r110._render_mcp_config(  # type: ignore[call-arg]
            sys.executable,
            source,
            mcp_state_root=pinned_state,
        )
    fake_src = tmp_path / "fake-checkout-src"
    for mcp_scope in ("global", "workspace"):
        mcp_none = _ag_render_r110._render_mcp_config(
            sys.executable,
            source if mcp_scope == "global" else None,
            scope=mcp_scope,
            checkout_src=fake_src,
            state_root=None,
        )["mcpServers"]["pact"]
        assert "--state-root" not in mcp_none["args"], mcp_scope
        assert "PACT_HOME" not in mcp_none["env"], mcp_scope
        assert "CLAUDE_CONFIG_DIR" not in mcp_none["env"], mcp_scope
        assert ("PYTHONPATH" in mcp_none["env"]) is (mcp_scope == "global"), mcp_scope

        mcp_set = _ag_render_r110._render_mcp_config(
            sys.executable,
            source if mcp_scope == "global" else None,
            scope=mcp_scope,
            checkout_src=fake_src,
            state_root=pinned_state,
        )["mcpServers"]["pact"]
        idx_sr = mcp_set["args"].index("--state-root")
        assert mcp_set["args"][idx_sr + 1] == str(pinned_state), mcp_scope
        assert mcp_set["env"]["PACT_HOME"] == str(pinned_state), mcp_scope
        assert mcp_set["env"]["CLAUDE_CONFIG_DIR"] == str(pinned_state), mcp_scope
        assert ("PYTHONPATH" in mcp_set["env"]) is (mcp_scope == "global"), mcp_scope

    # 3) COLD-R89-S2 / COLD-R92-S1 / COLD-R118-N1: both rules/AGENTS.md (Direct CLI + MCP board
    #    path) and agents/pact-orchestrator.md keep unpinned defaults when state_root is omitted
    #    (global & workspace) and emit pinned paths with safe CommonMark backtick fencing when
    #    --state-root is pinned or preserved; --reset restores unpinned.
    unpinned_rules = res_unpinned.rules_path.read_text(encoding="utf-8")
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in unpinned_rules
    assert "backed by `PACT_HOME/antigravity/board/`" in unpinned_rules
    assert staged_state not in unpinned_rules
    assert len(unpinned_rules.encode("utf-8")) <= MAX_RULE_BYTES
    unpinned_orch = (res_unpinned.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in unpinned_orch
    assert staged_state not in unpinned_orch

    # Full default install (include_mcp=True, include_skills=True) WITH explicit --state-root
    # must NOT reuse unpinned playbook.platform_notes (kills removing `and effective_state_root is None`),
    # and rules/AGENTS.md MCP server bullet cites the pinned board path instead of PACT_HOME.
    pinned_rules = res_pinned.rules_path.read_text(encoding="utf-8")
    assert f"backed by `{pinned_state}/antigravity/board/`" in pinned_rules
    assert "PACT_HOME/antigravity/board/" not in pinned_rules
    assert len(pinned_rules.encode("utf-8")) <= MAX_RULE_BYTES
    pinned_orch = (res_pinned.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    assert f"CLAUDE_CONFIG_DIR={shlex.quote(str(pinned_state))}" in pinned_orch
    assert f"pins `stateRoot` to `{pinned_state}` in `pact-config.json`" in pinned_orch
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in pinned_orch

    ws_unpinned_dir = tmp_path / "ws-r89-s2-unpinned"
    ws_unpinned_dir.mkdir()
    res_ws_unpinned = install_antigravity(
        source, scope="workspace", target=ws_unpinned_dir, include_skills=False
    )
    ws_unpinned_rules = res_ws_unpinned.rules_path.read_text(encoding="utf-8")
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in ws_unpinned_rules
    assert "backed by `PACT_HOME/antigravity/board/`" in ws_unpinned_rules
    assert staged_state not in ws_unpinned_rules
    ws_unpinned_orch = (res_ws_unpinned.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in ws_unpinned_orch
    assert str(source.resolve()) not in ws_unpinned_orch
    assert staged_state not in ws_unpinned_orch

    spaced_pinned_state = tmp_path / "path with spaces" / "pact-state"
    agy_spaced = tmp_path / "agy-r89-s2-spaced"
    res_spaced = install_antigravity(
        source,
        scope="global",
        antigravity_home=agy_spaced,
        state_root=spaced_pinned_state,
        include_skills=False,
    )
    spaced_rules = res_spaced.rules_path.read_text(encoding="utf-8")
    assert f"CLAUDE_CONFIG_DIR='{spaced_pinned_state}'" in spaced_rules
    assert f"pins `stateRoot` to `{spaced_pinned_state}`" in spaced_rules
    assert f"backed by `{spaced_pinned_state}/antigravity/board/`" in spaced_rules
    assert "PACT_HOME/antigravity/board/" not in spaced_rules
    assert "${PACT_HOME:-$HOME/.pact}" not in spaced_rules
    assert len(spaced_rules.encode("utf-8")) <= MAX_RULE_BYTES
    spaced_orch = (res_spaced.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    assert f"CLAUDE_CONFIG_DIR='{spaced_pinned_state}'" in spaced_orch
    assert f"pins `stateRoot` to `{spaced_pinned_state}` in `pact-config.json`" in spaced_orch
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in spaced_orch

    # Reinstall without state_root= preserves pinned stateRoot in both rules/AGENTS.md and agents/pact-orchestrator.md
    res_spaced_preserved = install_antigravity(
        source,
        scope="global",
        antigravity_home=agy_spaced,
        include_skills=False,
    )
    preserved_rules = res_spaced_preserved.rules_path.read_text(encoding="utf-8")
    assert f"CLAUDE_CONFIG_DIR='{spaced_pinned_state}'" in preserved_rules
    assert f"backed by `{spaced_pinned_state}/antigravity/board/`" in preserved_rules
    assert "PACT_HOME/antigravity/board/" not in preserved_rules
    assert "${PACT_HOME:-$HOME/.pact}" not in preserved_rules
    preserved_orch = (
        res_spaced_preserved.plugin_dir / "agents" / "pact-orchestrator.md"
    ).read_text(encoding="utf-8")
    assert f"CLAUDE_CONFIG_DIR='{spaced_pinned_state}'" in preserved_orch
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in preserved_orch

    # --reset clears pinned stateRoot and restores ${PACT_HOME:-$HOME/.pact} and PACT_HOME board path in both files
    res_spaced_reset = install_antigravity(
        source,
        scope="global",
        antigravity_home=agy_spaced,
        reset=True,
        include_skills=False,
    )
    reset_rules = res_spaced_reset.rules_path.read_text(encoding="utf-8")
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in reset_rules
    assert "backed by `PACT_HOME/antigravity/board/`" in reset_rules
    assert str(spaced_pinned_state) not in reset_rules
    reset_orch = (res_spaced_reset.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in reset_orch
    assert str(spaced_pinned_state) not in reset_orch

    # Safe CommonMark code-span backtick fencing when pinned state_root contains backticks
    backtick_state = tmp_path / "dir`tick" / "pact-state"
    res_bt = install_antigravity(
        source,
        scope="global",
        antigravity_home=tmp_path / "agy-r89-s2-bt",
        state_root=backtick_state,
        include_skills=False,
    )
    bt_rules = res_bt.rules_path.read_text(encoding="utf-8")
    assert f"``CLAUDE_CONFIG_DIR='{backtick_state}'``" in bt_rules
    assert f"``{backtick_state}``" in bt_rules
    assert f"backed by ``{backtick_state}/antigravity/board/``" in bt_rules
    assert "PACT_HOME/antigravity/board/" not in bt_rules
    assert "${PACT_HOME:-$HOME/.pact}" not in bt_rules
    assert len(bt_rules.encode("utf-8")) <= MAX_RULE_BYTES
    bt_orch = (res_bt.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    assert f"``CLAUDE_CONFIG_DIR='{backtick_state}'``" in bt_orch
    assert f"``{backtick_state}``" in bt_orch
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in bt_orch

    # COLD-R118-N1 direct _render_rules_md edge cases: trailing slash, root "/", empty/None, --no-mcp
    from pact_harness.install.antigravity import _render_agent_md, _render_rules_md

    for raw_sr, expected_board in (
        ("/custom/state/", "backed by `/custom/state/antigravity/board/`"),
        ("/", "backed by `/antigravity/board/`"),
        (None, "backed by `PACT_HOME/antigravity/board/`"),
        ("", "backed by `PACT_HOME/antigravity/board/`"),
    ):
        edge_rules = _render_rules_md(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            include_mcp=True,
            coverage_counts=(21, 8, 29, 25, 10, 35, 20),
            state_root=raw_sr,
        )
        assert expected_board in edge_rules, raw_sr
        assert "//antigravity/board/" not in edge_rules, raw_sr
        if raw_sr:
            assert "PACT_HOME/antigravity/board/" not in edge_rules, raw_sr
        assert len(edge_rules.encode("utf-8")) <= MAX_RULE_BYTES

    no_mcp_pinned_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=False,
        coverage_counts=(21, 8, 29, 25, 10, 35, 20),
        state_root="/custom/state",
    )
    assert "antigravity/board/" not in no_mcp_pinned_rules
    assert len(no_mcp_pinned_rules.encode("utf-8")) <= MAX_RULE_BYTES

    # _render_agent_md(..., platform_notes="", state_root=...) fallback forwards pinned stateRoot

    orch_stub_persona = Persona(
        name="pact-orchestrator", description="Orchestrator", body="Body.", source="orch.md"
    )
    fallback_pinned = _render_agent_md(
        orch_stub_persona, platform_notes="", state_root=spaced_pinned_state
    )
    assert f"CLAUDE_CONFIG_DIR='{spaced_pinned_state}' (pinned stateRoot)." in fallback_pinned
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' not in fallback_pinned
    fallback_unpinned = _render_agent_md(orch_stub_persona, platform_notes="", state_root=None)
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}".' in fallback_unpinned


def test_r5_n2_shim_empty_event_flag_falls_back_to_stdin_peek_fail_closed(
    tmp_path: Path,
) -> None:
    """R5-N2: generated scripts/pact-hook.py normalizes empty/whitespace --event= / --event '' to None and peeks stdin to fail closed on PreToolUse."""
    plugin_dir = tmp_path / "r5-n2-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (plugin_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "enforce"}), encoding="utf-8"
    )

    broken_pkg_root = tmp_path / "broken-src"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m test"},
            },
        }
    )

    for empty_args in (
        ["--event="],
        ["--event", ""],
        ["--event", "   "],
        ["--event=   "],
    ):
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *empty_args],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, (empty_args, proc.stderr)
        out = json.loads(proc.stdout.strip())
        assert out["decision"] == "deny", (empty_args, out)
        assert out["reason"].startswith("PACT harness unavailable:"), (empty_args, out)

    stop_proc = subprocess.run(
        [sys.executable, "-P", "./scripts/pact-hook.py", "--event="],
        input=json.dumps({"hookEventName": "Stop"}),
        capture_output=True,
        text=True,
        cwd=str(plugin_dir),
        env=broken_env,
        timeout=15,
    )
    assert stop_proc.returncode == 0, stop_proc.stderr
    assert json.loads(stop_proc.stdout.strip()) == {"decision": "allow"}


def test_r7_b2_b3_rejects_nul_and_control_bidi_in_paths_while_preserving_spaces(
    tmp_path: Path,
) -> None:
    """R7-B2/R7-B3: installer and rendered shim reject NUL/C0/DEL/C1/bidi controls in paths while preserving ordinary consecutive spaces."""
    source = pin_plugin_root()

    # 1) install_antigravity rejects NUL, ESC, newline, CR, tab, DEL, C1, line-sep, and bidi controls pre-flight
    unsafe_variants = (
        Path("/tmp/a\x00b"),
        "/tmp/a\x00b",
        "/tmp/a\x1bb",
        "/tmp/a\nb",
        "/tmp/a\rb",
        "/tmp/a\tb",
        "/tmp/a\x7fb",
        "/tmp/a\x85b",
        "/tmp/a\u2028b",
        "/tmp/a\u202eb",
        "/tmp/a\u2066b",
    )
    for idx, bad_val in enumerate(unsafe_variants):
        agy_home = tmp_path / f"agy-bad-ctl-{idx}"
        with pytest.raises(AntigravityInstallError, match="NUL or control/bidi"):
            install_antigravity(source, antigravity_home=agy_home, state_root=bad_val)
        assert not (agy_home / "plugins" / PLUGIN_NAME).exists(), bad_val

    for bad_str in ("/tmp/a\x00b", "/tmp/a\x1bb", "/tmp/a\nb", "/tmp/a\u202eb"):
        with pytest.raises(AntigravityInstallError, match="NUL or control/bidi"):
            install_antigravity(Path(bad_str), antigravity_home=tmp_path / "agy-bad-pr")
        with pytest.raises(AntigravityInstallError, match="NUL or control/bidi"):
            install_antigravity(source, antigravity_home=bad_str)
        with pytest.raises(AntigravityInstallError, match="NUL or control/bidi"):
            install_antigravity(source, scope="workspace", target=bad_str)
        with pytest.raises(AntigravityInstallError, match="NUL or control/bidi"):
            install_antigravity(
                source, antigravity_home=tmp_path / "agy-bad-py", python=bad_str
            )

    # 2) Ordinary consecutive spaces ("My  Work") are preserved intact across config and MCP
    spaced_home = tmp_path / "My  Work" / "agy-home"
    spaced_state = tmp_path / "My  Work" / "pact  state"
    res = install_antigravity(
        source, antigravity_home=spaced_home, state_root=spaced_state
    )
    assert res.state_root == spaced_state
    cfg = json.loads(res.config_path.read_text(encoding="utf-8"))
    assert cfg["stateRoot"] == str(spaced_state)
    assert res.mcp_config_path is not None
    mcp_srv = json.loads(res.mcp_config_path.read_text(encoding="utf-8"))[
        "mcpServers"
    ]["pact"]
    assert mcp_srv["env"]["PACT_HOME"] == str(spaced_state)
    assert mcp_srv["env"]["CLAUDE_CONFIG_DIR"] == str(spaced_state)

    # 3) Preserved warmSocket / stateRoot with NUL or control/bidi fails global reinstall until --reset
    for bad_field, bad_value in (
        ("warmSocket", "/tmp/a\x00b.sock"),
        ("warmSocket", "/tmp/a\u202eb.sock"),
        ("stateRoot", "/tmp/a\nb"),
        ("python", "/usr/bin/python3\x1b"),
    ):
        tampered = dict(cfg)
        tampered[bad_field] = bad_value
        res.config_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match="NUL or control/bidi"):
            install_antigravity(source, antigravity_home=spaced_home)

    reset_res = install_antigravity(source, antigravity_home=spaced_home, reset=True)
    assert reset_res.state_root is None
    assert reset_res.warm_socket is None

    # 4) Rendered pure-stdlib shim rejects NUL/control/bidi in config paths on import crash (PreToolUse denies)
    plugin_dir = tmp_path / "r7-shim-ctl"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    config_path = plugin_dir / CONFIG_NAME

    broken_pkg_root = tmp_path / "broken-src-r7"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    def _run_shim(cfg_obj: dict) -> dict:
        config_path.write_text(json.dumps(cfg_obj), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
            input="{}",
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip())

    for bad_cfg in (
        {"mode": "shadow", "enforceGates": [], "stateRoot": "/tmp/a\u0000b"},
        {"mode": "shadow", "enforceGates": [], "stateRoot": "/tmp/a\nb"},
        {"mode": "shadow", "enforceGates": [], "stateRoot": "/tmp/a\x1bb"},
        {"mode": "shadow", "enforceGates": [], "stateRoot": "/tmp/a\u202eb"},
        {"mode": "shadow", "enforceGates": [], "stateRoot": "\n"},
        {"mode": "shadow", "enforceGates": [], "warmSocket": "/tmp/a\u0000.sock"},
        {"mode": "off", "pluginRoot": "/tmp/a\u0000p"},
        {"mode": "off", "python": "/usr/bin/python3\u0000"},
    ):
        out = _run_shim(bad_cfg)
        assert out["decision"] == "deny", (bad_cfg, out)

    # Ordinary consecutive spaces in stateRoot still allow cleanly under non-enforcing config
    assert _run_shim(
        {"mode": "shadow", "enforceGates": [], "stateRoot": "/tmp/My  Work"}
    ) == {"decision": "allow"}

    # 5) R101-ARCH-N1: _normalize_config_path(..., require_absolute=False) rejects
    # non-ASCII-space whitespace (\u00a0) in CWD when resolving a relative path.
    from unittest import mock

    from pact_harness.install._antigravity_fs import _normalize_config_path

    with mock.patch.object(Path, "cwd", return_value=Path("/tmp/bad\u00a0cwd")):
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            _normalize_config_path("rel/subdir", "target", require_absolute=False)


def test_r7_s1_shim_stdin_peek_strips_whitespace_hook_event_name(
    tmp_path: Path,
) -> None:
    """R7-S1: rendered shim invoked without --event during import failure strips whitespace on <4 KiB hookEventName."""
    plugin_dir = tmp_path / "r7-s1-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (plugin_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "enforce"}), encoding="utf-8"
    )

    broken_pkg_root = tmp_path / "broken-src-r7-s1"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    def _invoke_no_event(payload: dict) -> dict:
        raw = json.dumps(payload)
        assert len(raw) < 4096
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py"],
            input=raw,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip())

    out_pretool = _invoke_no_event(
        {
            "hookEventName": " PreToolUse ",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m test"},
            },
        }
    )
    assert out_pretool["decision"] == "deny"
    assert out_pretool["reason"].startswith("PACT harness unavailable:")

    assert _invoke_no_event({"hookEventName": " Stop "}) == {"decision": "allow"}
    assert (
        _invoke_no_event(
            {"hookEventName": " PreInvocation ", "lastUserInput": "PreToolUse"}
        )
        == {}
    )
    assert _invoke_no_event({"hookEventName": "   "}) == {}


def test_r7_n2_rendered_agents_and_rules_omit_ungranted_swarm_for_task_stop(
    tmp_path: Path,
) -> None:
    """R7-N2: rendered rules/AGENTS.md, agents/*.md, and fallback orchestrator notes map TaskStop only to granted manage_task (never ungranted swarm)."""
    from pact_harness.install.antigravity import _DEFAULT_ORCHESTRATOR_NOTES

    source = pin_plugin_root()
    res = install_antigravity(source, antigravity_home=tmp_path / "agy-r7-n2")

    rules_text = res.rules_path.read_text(encoding="utf-8")
    assert '| `TaskStop` | `manage_task` with `Action="kill"` |' in rules_text
    assert "swarm" not in rules_text

    orch_text = (res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    assert 'TaskStop -> manage_task with Action="kill",' in orch_text
    for agent_file in (res.plugin_dir / "agents").glob("*.md"):
        assert "swarm" not in agent_file.read_text(encoding="utf-8"), agent_file.name

    assert 'TaskStop->manage_task(Action="kill"),' in _DEFAULT_ORCHESTRATOR_NOTES
    assert "swarm" not in _DEFAULT_ORCHESTRATOR_NOTES


def test_r8_b1_command_skill_ownership_preserves_user_dirs_across_no_skills_and_reinstall(
    tmp_path: Path,
) -> None:
    """R8-B1: user-owned dirs/symlinks under skills/<cmd_name> survive --no-skills reinstall, include_skills=True reinstall, and uninstall untouched."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r8-b1"

    # (a) Install --no-skills, then user creates skills/pact-next/ (SKILL.md + references/full.md)
    #     plus a foreign symlink at skills/pact-pause
    first = install_antigravity(source, antigravity_home=agy_home, include_skills=False)
    assert "suggestedPrompts" not in json.loads(
        (first.plugin_dir / "plugin.json").read_text(encoding="utf-8")
    )
    skills_dir = first.plugin_dir / "skills"
    user_next = skills_dir / "pact-next"
    (user_next / "references").mkdir(parents=True)
    user_skill_body = "---\nname: pact-next\ndescription: user custom\n---\nUSER CUSTOM NEXT\n"
    user_ref_body = "USER CUSTOM FULL REF\n"
    (user_next / "SKILL.md").write_text(user_skill_body, encoding="utf-8")
    (user_next / "references" / "full.md").write_text(user_ref_body, encoding="utf-8")

    foreign_pause_target = tmp_path / "foreign-pause"
    foreign_pause_target.mkdir()
    foreign_pause_link = skills_dir / "pact-pause"
    foreign_pause_link.symlink_to(foreign_pause_target, target_is_directory=True)

    # Reinstall --no-skills MUST NOT delete or fail on unowned user dirs/symlinks
    second = install_antigravity(source, antigravity_home=agy_home, include_skills=False)
    assert (user_next / "SKILL.md").read_text(encoding="utf-8") == user_skill_body
    assert (user_next / "references" / "full.md").read_text(encoding="utf-8") == user_ref_body
    assert foreign_pause_link.is_symlink()
    assert foreign_pause_link.resolve() == foreign_pause_target.resolve()
    assert second.command_skills == ()

    # (b) Reinstall WITH skills skips user-owned pact-next and foreign pact-pause while installing the rest
    third = install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    assert "pact-next" in third.skipped_skills
    assert "pact-pause" in third.skipped_skills
    assert "pact-next" not in third.command_skills
    assert "pact-pause" not in third.command_skills
    assert "pact-bootstrap" in third.command_skills
    assert len(third.command_skills) == 11
    manifest_third = json.loads(
        (third.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8")
    )
    assert "pact-next" not in manifest_third["commandSkillNames"]
    assert "pact-pause" not in manifest_third["commandSkillNames"]
    assert "pact-bootstrap" in manifest_third["commandSkillNames"]
    # R31-S3(b): partial user-owned collision omits only skipped command prompt (/pact-next).
    plugin_third = json.loads((third.plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    assert plugin_third["suggestedPrompts"] == [
        "/pact-bootstrap",
        "/pact-orchestrate <describe feature or bug>",
    ]
    assert (user_next / "SKILL.md").read_text(encoding="utf-8") == user_skill_body
    assert (user_next / "references" / "full.md").read_text(encoding="utf-8") == user_ref_body
    assert foreign_pause_link.is_symlink()
    assert any("pact-next" in note and "left alone" in note for note in third.notes)

    # (c) Owned command skills DO update on reinstall while unowned pact-next remains untouched
    owned_bootstrap = skills_dir / "pact-bootstrap" / "SKILL.md"
    original_bootstrap = owned_bootstrap.read_text(encoding="utf-8")
    owned_bootstrap.write_text("stale owned content\n", encoding="utf-8")
    fourth = install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    assert owned_bootstrap.read_text(encoding="utf-8") == original_bootstrap
    assert (user_next / "SKILL.md").read_text(encoding="utf-8") == user_skill_body
    assert "pact-next" in fourth.skipped_skills

    # (d) Reinstall --no-skills cleans owned command skills while leaving user's pact-next & pact-pause intact
    fifth = install_antigravity(source, antigravity_home=agy_home, include_skills=False)
    assert "suggestedPrompts" not in json.loads(
        (fifth.plugin_dir / "plugin.json").read_text(encoding="utf-8")
    )

    # (e) R31-S3(c): full user-owned collision of all 3 suggested commands omits suggestedPrompts entirely.
    agy_all_collided = tmp_path / "agy-r31-s3-all-collided"
    install_antigravity(source, antigravity_home=agy_all_collided, include_skills=False)
    all_skills_dir = agy_all_collided / "plugins" / "pact" / "skills"
    for cmd_name in ("pact-bootstrap", "pact-orchestrate", "pact-next"):
        user_cmd_dir = all_skills_dir / cmd_name
        user_cmd_dir.mkdir(parents=True, exist_ok=True)
        (user_cmd_dir / "SKILL.md").write_text(f"USER {cmd_name}\n", encoding="utf-8")
    res_all = install_antigravity(source, antigravity_home=agy_all_collided, include_skills=True)
    for cmd_name in ("pact-bootstrap", "pact-orchestrate", "pact-next"):
        assert cmd_name in res_all.skipped_skills
        assert cmd_name not in res_all.command_skills
    assert "suggestedPrompts" not in json.loads(
        (res_all.plugin_dir / "plugin.json").read_text(encoding="utf-8")
    )
    assert fifth.command_skills == ()
    assert not (skills_dir / "pact-bootstrap").exists()
    assert (user_next / "SKILL.md").read_text(encoding="utf-8") == user_skill_body
    assert (user_next / "references" / "full.md").read_text(encoding="utf-8") == user_ref_body
    assert foreign_pause_link.is_symlink()

    # (e) Reinstall with skills then uninstall cleans owned skills and preserves user's pact-next & pact-pause
    install_antigravity(source, antigravity_home=agy_home, include_skills=True)
    uninstalled = uninstall_antigravity(antigravity_home=agy_home)
    assert uninstalled.removed is True
    assert not (skills_dir / "pact-bootstrap").exists()
    assert (user_next / "SKILL.md").read_text(encoding="utf-8") == user_skill_body
    assert (user_next / "references" / "full.md").read_text(encoding="utf-8") == user_ref_body
    assert foreign_pause_link.is_symlink()


def test_r8_s2_preserved_gates_unknown_key_rejected_until_reset(
    tmp_path: Path,
) -> None:
    """R8-S2: preserved gates map with an unknown/typo gate ID raises AntigravityInstallError with --reset hint, cleared by --reset."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r8-s2"
    first = install_antigravity(source, antigravity_home=agy_home)

    cfg = json.loads(first.config_path.read_text(encoding="utf-8"))
    cfg["gates"] = {"git_comit_check": "enforce"}
    first.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(
        AntigravityInstallError,
        match=r'unknown gate "git_comit_check".*--reset',
    ):
        install_antigravity(source, antigravity_home=agy_home)

    # Even explicit --mode off / --mode shadow does not silently swallow typo gate keys
    for explicit_mode in ("off", "shadow"):
        with pytest.raises(
            AntigravityInstallError,
            match=r'unknown gate "git_comit_check".*--reset',
        ):
            install_antigravity(source, antigravity_home=agy_home, mode=explicit_mode)

    # --reset recovers cleanly
    recovered = install_antigravity(source, antigravity_home=agy_home, reset=True)
    assert recovered.gates == {}
    saved = json.loads(recovered.config_path.read_text(encoding="utf-8"))
    assert saved["gates"] == {}


def test_r8_s3_shim_option_like_event_and_dangling_config_fail_closed(
    tmp_path: Path,
) -> None:
    """R8-S3: rendered shim never consumes option-like tokens as --event/--config values and fails closed on dangling --config."""
    plugin_dir = tmp_path / "r8-s3-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (plugin_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "off"}), encoding="utf-8"
    )

    off_cfg = tmp_path / "allow-shadow.json"
    off_cfg.write_text(
        json.dumps({"mode": "shadow", "enforceGates": []}), encoding="utf-8"
    )
    enf_cfg = tmp_path / "enforced.json"
    enf_cfg.write_text(json.dumps({"mode": "enforce"}), encoding="utf-8")

    broken_pkg_root = tmp_path / "broken-src-r8-s3"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m test"},
            },
        }
    )

    def _run(argv: list[str], stdin_text: str = pretool_stdin) -> dict:
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, (argv, proc.stderr)
        return json.loads(proc.stdout.strip())

    # (a) --event --config <cfg> does NOT eat --config as the event value; peeks stdin PreToolUse and reads <cfg>
    assert _run(["--event", "--config", str(off_cfg)]) == {"decision": "allow"}
    out_enf = _run(["--event", "--config", str(enf_cfg)])
    assert out_enf["decision"] == "deny"
    assert out_enf["reason"].startswith("PACT harness unavailable:")

    # (b) Dangling --config NEVER falls back to an earlier permissive <off_cfg> -> fail-closed deny
    for dangling_argv in (
        ["--event", "PreToolUse", "--config", str(off_cfg), "--config"],
        ["--event", "PreToolUse", "--config", str(off_cfg), "--config", "--unknown"],
        ["--event", "PreToolUse", "--config", str(off_cfg), "--config="],
        ["--event", "PreToolUse", "--config", "--config", str(off_cfg)],
        ["--config", str(off_cfg), "--config"],
    ):
        out = _run(dangling_argv)
        assert out["decision"] == "deny", (dangling_argv, out)
        assert out["reason"].startswith("PACT harness unavailable:"), (dangling_argv, out)


def test_r9_s2_total_skill_md_byte_cap_covers_frontmatter_for_commands_and_vendored_skills(
    tmp_path: Path,
) -> None:
    """R9-S2: 24,000-byte SKILL.md cap measures total rendered UTF-8 bytes (frontmatter + body) across commands, wrappers, and vendored skills."""
    import shutil

    from pact_harness.install.antigravity import (
        _render_command_skill_md,
        _render_wrapped_skill_md,
    )

    # (a) Compiled command whose body alone is <= 24,000 bytes (~23,980 B) but total with YAML frontmatter exceeds 24,000 B
    borderline_body = "# Borderline Command\n\n" + ("a" * 23955) + "\n"
    assert len(borderline_body.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    cmd = Command(
        name="pact-borderline",
        description="Borderline command description pushing frontmatter + body over 24 KiB",
        argument_hint="",
        body=borderline_body,
        source=Path("commands/borderline.md"),
    )
    rendered_cmd, full_ref_body = _render_command_skill_md(cmd)
    assert rendered_cmd == ""
    assert full_ref_body is not None

    wrapped_cmd = _render_wrapped_skill_md(
        name=cmd.name,
        description=cmd.description,
        full_body=full_ref_body,
        full_ref_rel="references/full.md",
    )
    assert len(wrapped_cmd.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "references/full.md" in wrapped_cmd

    # (b) Extreme frontmatter description (>24,000 B alone) + long headings still yields total SKILL.md <= 24,000 UTF-8 bytes
    huge_desc = "Résumé " + ("é" * 13000)
    huge_body = "# Huge Skill\n\n" + "\n".join(f"## Section {i}" for i in range(100)) + "\n"
    wrapped_extreme = _render_wrapped_skill_md(
        name="pact-huge-desc",
        description=huge_desc,
        full_body=huge_body,
        full_ref_rel="references/full.md",
    )
    assert len(wrapped_extreme.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    front_ext, body_ext = split_frontmatter(wrapped_extreme)
    assert front_ext["name"] == "pact-huge-desc"
    assert "references/full.md" in body_ext

    # (c) Synthetic vendored skill with ~23,980-byte body + frontmatter > 24,000 B wraps cleanly on install
    source = pin_plugin_root()
    synth_plugin = tmp_path / "synth-plugin-r9-s2"
    shutil.copytree(source, synth_plugin, symlinks=True)
    vendored_target = synth_plugin / "skills" / "pact-teachback" / "SKILL.md"
    vendored_content = (
        "---\n"
        "name: pact-teachback\n"
        "description: Borderline vendored skill whose frontmatter + body exceeds 24,000 bytes\n"
        "---\n\n"
        + borderline_body
    )
    assert len(vendored_content.encode("utf-8")) > MAX_SKILL_BODY_BYTES
    vendored_target.write_text(vendored_content, encoding="utf-8")

    agy_home = tmp_path / "agy-r9-s2"
    res = install_antigravity(synth_plugin, antigravity_home=agy_home)
    installed_teachback = res.plugin_dir / "skills" / "pact-teachback"
    assert (installed_teachback / "references" / "full.md").is_file()
    manifest = json.loads((res.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "pact-teachback" in manifest["wrappedVendoredSkillNames"]
    for skill_entry in (res.plugin_dir / "skills").iterdir():
        raw_bytes = (skill_entry / "SKILL.md").read_bytes()
        assert len(raw_bytes) <= MAX_SKILL_BODY_BYTES, (skill_entry.name, len(raw_bytes))


def test_r9_n2_preserved_typo_enforce_gates_rejected_under_mode_off_until_reset(
    tmp_path: Path,
) -> None:
    """R9-N2: preserved unknown enforceGates under mode='off' fail global reinstall with --reset hint until --reset or explicit --enforce-gate."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r9-n2"
    first = install_antigravity(source, antigravity_home=agy_home)

    cfg = json.loads(first.config_path.read_text(encoding="utf-8"))
    cfg["mode"] = "off"
    cfg["enforceGates"] = ["bogus_gate"]
    first.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    # Plain global reinstall over {"mode": "off", "enforceGates": ["bogus_gate"]} must fail with --reset hint
    with pytest.raises(
        AntigravityInstallError,
        match=r'unknown gate "bogus_gate".*--reset',
    ):
        install_antigravity(source, antigravity_home=agy_home)

    # Explicit --mode off or --mode shadow does not silently discard the corrupted preserved enforceGates
    for explicit_mode in ("off", "shadow"):
        with pytest.raises(
            AntigravityInstallError,
            match=r'unknown gate "bogus_gate".*--reset',
        ):
            install_antigravity(source, antigravity_home=agy_home, mode=explicit_mode)

    # R81-Cold-S2: explicit non-empty --enforce-gate over existing mode="off" is refused;
    # explicit mode="shadow" + --enforce-gate (or empty enforce_gates=()) replaces the corrupted list cleanly.
    with pytest.raises(
        AntigravityInstallError,
        match="cannot be combined with existing mode='off' configuration",
    ):
        install_antigravity(
            source,
            antigravity_home=agy_home,
            enforce_gates=("git_commit_check",),
        )
    cleared_off = install_antigravity(
        source,
        antigravity_home=agy_home,
        enforce_gates=(),
    )
    assert cleared_off.mode == "off"
    assert cleared_off.enforce_gates == ()
    first.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    overridden = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="shadow",
        enforce_gates=("git_commit_check",),
    )
    assert overridden.mode == "shadow"
    assert overridden.enforce_gates == ("git_commit_check",)

    # Re-seed corrupted config and confirm --reset restores safe defaults
    first.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    recovered = install_antigravity(source, antigravity_home=agy_home, reset=True)
    assert recovered.mode == "shadow"
    assert recovered.enforce_gates == ("git_commit_check",)


def test_r9_s3_r9_b1_healthy_import_shim_forwards_malformed_flags_and_fails_closed(
    tmp_path: Path,
) -> None:
    """R9-S3 & R9-B1: healthy-import generated scripts/pact-hook.py forwards raw argv non-destructively to run_cli_hook and fails closed on malformed flags."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r9-s3"
    res = install_antigravity(source, antigravity_home=agy_home, mode="off")
    plugin_dir = res.plugin_dir

    # Default pact-config.json is mode="off"; enf_cfg enforces all gates.
    enf_cfg = tmp_path / "enforced-r9.json"
    enf_cfg.write_text(
        json.dumps({"mode": "enforce", "pluginRoot": str(source.resolve())}),
        encoding="utf-8",
    )

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r9-s3",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m test"},
            },
        }
    )
    stop_stdin = json.dumps({"hookEventName": "Stop", "conversationId": "conv-r9-s3"})

    def _run_healthy(argv: list[str], stdin_text: str) -> dict:
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            timeout=20,
        )
        assert proc.returncode == 0, (argv, proc.stderr)
        line = proc.stdout.strip()
        assert "\n" not in line, (argv, proc.stdout)
        return json.loads(line)

    # All malformed PreToolUse invocations must fail closed (deny), never silently drop dangling --event/--config
    for bad_pretool_argv in (
        ["--event", "--config", str(enf_cfg)],
        ["--event", "PreToolUse", "--config"],
        ["--event", "PreToolUse", "--config", "--unknown"],
        ["--event", "PreToolUse", "--config="],
        ["--config", str(enf_cfg), "--unknown"],
    ):
        out = _run_healthy(bad_pretool_argv, pretool_stdin)
        assert out["decision"] == "deny", (bad_pretool_argv, out)
        assert out["reason"].startswith("PACT harness unavailable:"), (
            bad_pretool_argv,
            out,
        )

    # Unknown flag with Stop stdin still returns {"decision": "allow"}
    assert _run_healthy(["--config", str(enf_cfg), "--unknown"], stop_stdin) == {
        "decision": "allow"
    }


def test_r10_b2_sec_r10_b1_four_path_fail_closed_equivalence_matrix(
    tmp_path: Path,
) -> None:
    """R10-B2 & SEC-R10-B1: 4-path fail-closed equivalence across run_cli_hook, CLI antigravity hook, healthy shim, and broken-import shim."""
    from pact_harness.adapters.antigravity_bridge import MATRIX_GATE_IDS, run_cli_hook

    source = pin_plugin_root()
    harness_root = paths.find_harness_root()
    assert harness_root is not None
    src_root = str((harness_root / "python" / "src").resolve())

    # 1) Installed plugin with default enforced pact-config.json (used for healthy shim + default_cfg)
    agy_home = tmp_path / "agy-4path"
    res = install_antigravity(source, antigravity_home=agy_home, mode="enforce")
    plugin_dir = res.plugin_dir
    default_cfg = plugin_dir / CONFIG_NAME

    # 2) Separate broken-import plugin directory with identical default pact-config.json & generated shim
    broken_plugin_dir = tmp_path / "broken-4path"
    (broken_plugin_dir / "scripts").mkdir(parents=True)
    broken_shim = broken_plugin_dir / "scripts" / "pact-hook.py"
    broken_shim.write_text(_render_hook_shim(None), encoding="utf-8")
    broken_shim.chmod(0o755)
    (broken_plugin_dir / CONFIG_NAME).write_text(
        default_cfg.read_text(encoding="utf-8"), encoding="utf-8"
    )

    broken_pkg_root = tmp_path / "broken-src-4path"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )

    healthy_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    healthy_env["PYTHONPATH"] = src_root
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    off_cfg = tmp_path / "off-4path.json"
    off_cfg.write_text(
        json.dumps({"mode": "off", "pluginRoot": str(source.resolve())}),
        encoding="utf-8",
    )
    enf_cfg = tmp_path / "enf-4path.json"
    enf_cfg.write_text(
        json.dumps({"mode": "enforce", "pluginRoot": str(source.resolve())}),
        encoding="utf-8",
    )
    all_shadow_enf_cfg = tmp_path / "all-shadow-enforce-4path.json"
    all_shadow_enf_cfg.write_text(
        json.dumps(
            {
                "mode": "enforce",
                "enforceGates": [],
                "gates": {gate: "shadow" for gate in MATRIX_GATE_IDS},
                "pluginRoot": str(source.resolve()),
            }
        ),
        encoding="utf-8",
    )

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-4path",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m test"},
            },
        }
    )
    malformed_pretool_stdin = '{"hookEventName": "PreToolUse", "toolCall": '
    stop_stdin = json.dumps({"hookEventName": "Stop", "conversationId": "conv-4path"})

    def _eval_four_paths(
        case_argv: list[str], stdin_text: str
    ) -> dict[str, tuple[int, dict]]:
        results: dict[str, tuple[int, dict]] = {}

        # Path 1: direct run_cli_hook (prepends default_cfg identically to the shim)
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        rc1 = run_cli_hook(
            ["--config", str(default_cfg), *case_argv],
            stdin=io.StringIO(stdin_text),
            stdout=out_buf,
            stderr=err_buf,
        )
        line1 = out_buf.getvalue().strip()
        assert "\n" not in line1, ("run_cli_hook", case_argv, out_buf.getvalue())
        results["run_cli_hook"] = (rc1, json.loads(line1))

        # Path 2: python -m pact_harness antigravity hook
        proc2 = subprocess.run(
            [
                sys.executable,
                "-P",
                "-m",
                "pact_harness",
                "antigravity",
                "hook",
                "--config",
                str(default_cfg),
                *case_argv,
            ],
            input=stdin_text,
            capture_output=True,
            text=True,
            env=healthy_env,
            timeout=20,
        )
        line2 = proc2.stdout.strip()
        assert "\n" not in line2, ("cli_hook", case_argv, proc2.stdout, proc2.stderr)
        results["cli_antigravity_hook"] = (proc2.returncode, json.loads(line2))

        # Path 3: healthy ./scripts/pact-hook.py
        proc3 = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *case_argv],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=healthy_env,
            timeout=20,
        )
        line3 = proc3.stdout.strip()
        assert "\n" not in line3, ("healthy_shim", case_argv, proc3.stdout, proc3.stderr)
        results["healthy_shim"] = (proc3.returncode, json.loads(line3))

        # Path 4: broken-import ./scripts/pact-hook.py
        proc4 = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *case_argv],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(broken_plugin_dir),
            env=broken_env,
            timeout=20,
        )
        line4 = proc4.stdout.strip()
        assert "\n" not in line4, ("broken_shim", case_argv, proc4.stdout, proc4.stderr)
        results["broken_shim"] = (proc4.returncode, json.loads(line4))

        return results

    vectors: list[tuple[str, list[str], str, str]] = [
        ("empty_config_space", ["--event", "PreToolUse", "--config", ""], pretool_stdin, "deny"),
        ("whitespace_config_space", ["--event", "PreToolUse", "--config", "   "], pretool_stdin, "deny"),
        ("empty_config_eq", ["--event", "PreToolUse", "--config="], pretool_stdin, "deny"),
        ("whitespace_config_eq", ["--event", "PreToolUse", "--config=   "], pretool_stdin, "deny"),
        ("sticky_empty_eq_before_off", ["--event", "PreToolUse", "--config=", "--config", str(off_cfg)], pretool_stdin, "deny"),
        ("sticky_empty_space_before_off", ["--event", "PreToolUse", "--config", "", "--config", str(off_cfg)], pretool_stdin, "deny"),
        ("sticky_ws_eq_before_off", ["--event", "PreToolUse", "--config=   ", "--config", str(off_cfg)], pretool_stdin, "deny"),
        ("sticky_ws_space_before_off", ["--event", "PreToolUse", "--config", "   ", "--config", str(off_cfg)], pretool_stdin, "deny"),
        ("post_double_dash_config_off", ["--event", "PreToolUse", "--", "--config", str(off_cfg)], pretool_stdin, "deny"),
        ("post_double_dash_event_stop", ["--event", "PreToolUse", "--", "--event", "Stop"], pretool_stdin, "deny"),
        ("dangling_event_preserves_pretooluse", ["--event", "PreToolUse", "--event"], "{}", "deny"),
        ("unrecognized_event_peeks_pretooluse_arg_err", ["--event", "NotARealEvent", "--unknown"], pretool_stdin, "deny"),
        ("unrecognized_event_peeks_pretooluse_bad_stdin", ["--event", "NotARealEvent"], malformed_pretool_stdin, "deny"),
        ("unrecognized_event_peeks_stop", ["--event", "NotARealEvent", "--unknown"], stop_stdin, "allow"),
        ("enforce_all_13_gates_shadowed_arg_err", ["--event", "PreToolUse", "--config", str(all_shadow_enf_cfg), "--unknown"], pretool_stdin, "deny"),
        ("enforce_all_13_gates_shadowed_bad_stdin", ["--event", "PreToolUse", "--config", str(all_shadow_enf_cfg)], malformed_pretool_stdin, "deny"),
        ("mode_off_valid_allow", ["--event", "PreToolUse", "--config", str(off_cfg), "--unknown"], pretool_stdin, "allow"),
        ("stop_explicit_allow", ["--event", "Stop", "--config", str(enf_cfg), "--unknown"], stop_stdin, "allow"),
        ("stop_inferred_allow", ["--config", str(enf_cfg), "--unknown"], stop_stdin, "allow"),
        # R11-B1: --help / -h with malformed flags, post-'--' --help, and abbreviated --conf= across ALL 4 paths
        ("r11_b1_empty_config_eq_help", ["--config=", "--help"], pretool_stdin, "deny"),
        ("r11_b1_empty_config_space_help", ["--config", "", "--help"], pretool_stdin, "deny"),
        ("r11_b1_ws_config_space_help", ["--config", "   ", "--help"], pretool_stdin, "deny"),
        ("r11_b1_empty_config_eq_event_help", ["--config=", "--event", "PreToolUse", "--help"], pretool_stdin, "deny"),
        ("r11_b1_sticky_empty_before_off_event_help", ["--config=", "--config", str(off_cfg), "--event", "PreToolUse", "--help"], pretool_stdin, "deny"),
        ("r11_b1_event_empty_config_eq_short_h", ["--event", "PreToolUse", "--config=", "-h"], pretool_stdin, "deny"),
        ("r11_b1_event_bogus_help", ["--event", "PreToolUse", "--bogus", "--help"], pretool_stdin, "deny"),
        ("r11_b1_event_post_double_dash_help", ["--event", "PreToolUse", "--", "--help"], pretool_stdin, "deny"),
        ("r11_b1_abbreviated_conf_eq_off", [f"--conf={off_cfg}", "--event", "PreToolUse"], pretool_stdin, "deny"),
        # R11-B1: Stop strict {"decision": "allow"} across all 4 paths on malformed/help invocations
        ("r11_b1_stop_inferred_empty_config_help", ["--config=", "--help"], stop_stdin, "allow"),
        ("r11_b1_stop_inferred_bogus_help", ["--bogus", "--help"], stop_stdin, "allow"),
        ("r11_b1_stop_explicit_empty_config_help", ["--event", "Stop", "--config=", "--help"], stop_stdin, "allow"),
        ("r11_b1_stop_explicit_bogus_help", ["--event", "Stop", "--bogus", "--help"], stop_stdin, "allow"),
    ]

    for label, case_argv, stdin_text, expected_decision in vectors:
        outcomes = _eval_four_paths(case_argv, stdin_text)
        for path_name, (rc, payload) in outcomes.items():
            assert rc == 0, (label, path_name, rc, payload)
            assert payload.get("decision") == expected_decision, (
                label,
                path_name,
                expected_decision,
                payload,
            )
            if expected_decision == "deny":
                assert str(payload.get("reason", "")).startswith(
                    "PACT harness unavailable:"
                ), (label, path_name, payload)
            else:
                assert payload == {"decision": "allow"}, (label, path_name, payload)


def test_r11_b2_b3_rejects_empty_traversal_symlink_and_nondir_base_while_preserving_parent_mounts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R11-B2 & R11-B3: reject empty/whitespace/'..' paths and direct symlink/non-dir base across install/uninstall while preserving '.' and R5-S2 symlinked parent mounts."""
    source = pin_plugin_root()

    # 1) Reject empty/whitespace and '..' traversal on explicit antigravity_home and target
    for bad_empty in ("", "   "):
        with pytest.raises(AntigravityInstallError, match="non-empty"):
            install_antigravity(source, scope="global", antigravity_home=bad_empty)
        with pytest.raises(AntigravityInstallError, match="non-empty"):
            uninstall_antigravity(scope="global", antigravity_home=bad_empty)
        with pytest.raises(AntigravityInstallError, match="non-empty"):
            install_antigravity(source, scope="workspace", target=bad_empty)
        with pytest.raises(AntigravityInstallError, match="non-empty"):
            uninstall_antigravity(scope="workspace", target=bad_empty)

    for bad_trav in ("../escape", "/tmp/a/../b", Path("../escape")):
        with pytest.raises(AntigravityInstallError, match="parent-traversal"):
            install_antigravity(source, scope="global", antigravity_home=bad_trav)
        with pytest.raises(AntigravityInstallError, match="parent-traversal"):
            uninstall_antigravity(scope="global", antigravity_home=bad_trav)
        with pytest.raises(AntigravityInstallError, match="parent-traversal"):
            install_antigravity(source, scope="workspace", target=bad_trav)
        with pytest.raises(AntigravityInstallError, match="parent-traversal"):
            uninstall_antigravity(scope="workspace", target=bad_trav)

    # ANTIGRAVITY_CONFIG_DIR rejects '..' while empty env still falls back to default home
    with pytest.raises(AntigravityInstallError, match="parent-traversal"):
        resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "../escape"}, home=tmp_path)
    assert resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": ""}, home=tmp_path) == (
        tmp_path / ".gemini" / "config"
    )

    # Single '.' remains valid for workspace target (docs/platforms/antigravity.md --target .)
    ws_dot = tmp_path / "ws-dot"
    ws_dot.mkdir()
    monkeypatch.chdir(ws_dot)
    dot_res = install_antigravity(
        source, scope="workspace", target=".", include_mcp=False, include_skills=False
    )
    assert dot_res.plugin_dir.resolve() == (ws_dot / ".agents" / "plugins" / PLUGIN_NAME).resolve()
    assert uninstall_antigravity(scope="workspace", target=".").removed is True

    # 2) Direct symlink or regular file at base is refused on BOTH install and uninstall
    outside_global = tmp_path / "outside-global"
    install_antigravity(
        source,
        scope="global",
        antigravity_home=outside_global,
        include_mcp=False,
        include_skills=False,
    )
    sym_home = tmp_path / "sym-agy-home"
    sym_home.symlink_to(outside_global, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="global", antigravity_home=sym_home)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(scope="global", antigravity_home=sym_home)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(
            source,
            scope="global",
            env={"ANTIGRAVITY_CONFIG_DIR": str(sym_home)},
            home=tmp_path,
        )
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(
            scope="global",
            env={"ANTIGRAVITY_CONFIG_DIR": str(sym_home)},
            home=tmp_path,
        )
    # Victim install behind symlink remained completely untouched
    assert (outside_global / "plugins" / PLUGIN_NAME / MANIFEST_NAME).is_file()

    outside_ws = tmp_path / "outside-ws"
    outside_ws.mkdir()
    install_antigravity(
        source,
        scope="workspace",
        target=outside_ws,
        include_mcp=False,
        include_skills=False,
    )
    sym_ws = tmp_path / "sym-ws"
    sym_ws.symlink_to(outside_ws, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(source, scope="workspace", target=sym_ws)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        uninstall_antigravity(scope="workspace", target=sym_ws)
    assert (outside_ws / ".agents" / "plugins" / PLUGIN_NAME / MANIFEST_NAME).is_file()

    file_base = tmp_path / "file-base"
    file_base.write_text("not a dir\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        install_antigravity(source, scope="global", antigravity_home=file_base)
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        uninstall_antigravity(scope="global", antigravity_home=file_base)
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        install_antigravity(source, scope="workspace", target=file_base)
    with pytest.raises(AntigravityInstallError, match="not a directory"):
        uninstall_antigravity(scope="workspace", target=file_base)

    # 3) R5-S2 preservation: symlinked parent mount (/mount_link/repo where leaf is real) succeeds
    real_mount = tmp_path / "real-mount-r11"
    (real_mount / "repo").mkdir(parents=True)
    (real_mount / "agy-cfg").mkdir(parents=True)
    mount_link = tmp_path / "mount-link-r11"
    mount_link.symlink_to(real_mount, target_is_directory=True)

    ws_mount = install_antigravity(
        source,
        scope="workspace",
        target=mount_link / "repo",
        include_mcp=False,
        include_skills=False,
    )
    assert ws_mount.plugin_dir.is_dir()
    assert uninstall_antigravity(scope="workspace", target=mount_link / "repo").removed is True

    g_mount = install_antigravity(
        source,
        scope="global",
        antigravity_home=mount_link / "agy-cfg",
        include_mcp=False,
        include_skills=False,
    )
    assert g_mount.plugin_dir.is_dir()
    assert uninstall_antigravity(scope="global", antigravity_home=mount_link / "agy-cfg").removed is True


def test_r11_s2_preflight_install_destination_is_read_only_and_catches_all_collisions(
    tmp_path: Path,
) -> None:
    """R11-S2: preflight_install_destination performs zero writes and catches manifest, subdir/file collision, and preserved config errors."""
    import shutil

    source = pin_plugin_root()

    # 1) Fresh absent destination -> returns None with ZERO filesystem writes
    fresh_home = tmp_path / "fresh-preflight"
    assert preflight_install_destination(scope="global", antigravity_home=fresh_home) is None
    assert not fresh_home.exists()

    # 2) Unknown enforce_gates refused before anything else
    with pytest.raises(AntigravityInstallError, match='unknown gate "bogus_gate"'):
        preflight_install_destination(
            scope="global",
            antigravity_home=fresh_home,
            enforce_gates=("bogus_gate",),
        )
    assert not fresh_home.exists()

    # 3) Non-empty foreign destination without manifest refused
    foreign_home = tmp_path / "foreign-home"
    foreign_dest = foreign_home / "plugins" / PLUGIN_NAME
    foreign_dest.mkdir(parents=True)
    (foreign_dest / "stranger.txt").write_text("user data\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not empty"):
        preflight_install_destination(scope="global", antigravity_home=foreign_home)

    # 4) Planted regular-file collisions on EVERY generated subdir and dir/symlink collisions on generated files
    base_home = tmp_path / "collision-home"
    installed = install_antigravity(source, scope="global", antigravity_home=base_home)
    assert installed.plugin_dir == base_home / "plugins" / PLUGIN_NAME and installed.plugin_dir.is_dir()

    for subdir_name in ("assets", "scripts", "rules", "protocols", "reference", "agents", "skills"):
        col_home = tmp_path / f"col-dir-{subdir_name}"
        shutil.copytree(base_home, col_home)
        target_sub = col_home / "plugins" / PLUGIN_NAME / subdir_name
        if target_sub.exists():
            shutil.rmtree(target_sub)
        target_sub.write_text("blocking file\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match="not a directory"):
            preflight_install_destination(
                scope="global",
                antigravity_home=col_home,
                include_mcp=False,
                include_skills=False,
            )

    for rel_file in (
        "plugin.json",
        "hooks.json",
        CONFIG_NAME,
        "mcp_config.json",
        "assets/logo.svg",
        "scripts/pact-hook.py",
        "rules/AGENTS.md",
    ):
        col_home = tmp_path / f"col-file-{rel_file.replace('/', '_')}"
        shutil.copytree(base_home, col_home)
        target_file = col_home / "plugins" / PLUGIN_NAME / rel_file
        if target_file.exists():
            target_file.unlink()
        target_file.mkdir(parents=True)
        with pytest.raises(AntigravityInstallError, match="is a directory"):
            preflight_install_destination(
                scope="global",
                antigravity_home=col_home,
                include_mcp=False,
                include_skills=False,
            )

    # 5) Preserved global config: returns validated stateRoot, rejects bad preserved stateRoot/warmSocket/gates/enforceGates until reset=True
    pinned_state = tmp_path / "preflight-state"
    pinned_state.mkdir()
    state_home = tmp_path / "state-preflight-home"
    st_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=state_home,
        state_root=pinned_state,
    )
    assert (
        preflight_install_destination(scope="global", antigravity_home=state_home)
        == pinned_state
    )
    assert (
        preflight_install_destination(
            scope="global",
            antigravity_home=state_home,
            explicit_state_root=tmp_path / "override",
        )
        is None
    )
    assert (
        preflight_install_destination(
            scope="global", antigravity_home=state_home, reset=True
        )
        is None
    )

    cfg = json.loads(st_res.config_path.read_text(encoding="utf-8"))
    for mutation, pattern in (
        ({"mode": "off", "enforceGates": ["bogus_gate"]}, r'unknown gate "bogus_gate".*--reset'),
        ({"gates": {"bogus_gate": "enforce"}}, r'unknown gate "bogus_gate".*--reset'),
        ({"stateRoot": "../bad-state"}, r"dot segments"),
        ({"warmSocket": "../bad.sock"}, r"dot segments"),
    ):
        bad_cfg = dict(cfg)
        bad_cfg.update(mutation)
        st_res.config_path.write_text(json.dumps(bad_cfg, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match=pattern):
            preflight_install_destination(scope="global", antigravity_home=state_home)
        assert (
            preflight_install_destination(
                scope="global", antigravity_home=state_home, reset=True
            )
            is None
        )


def test_r41_c_s1_preserved_config_rejects_trailing_space_symlinks_relative_state_root_and_relhome(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R41-C-S1: preserved trailing-space symlinks, relative stateRoot, and HOME=relhome tilde paths fail preflight, install, and CLI --venv with --reset hint."""
    source = pin_plugin_root()
    pinned_state = tmp_path / "r41-s1-pinned-state"
    pinned_state.mkdir()
    state_home = tmp_path / "r41-s1-home"
    st_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=state_home,
        state_root=pinned_state,
        include_mcp=False,
        include_skills=False,
    )
    cfg = json.loads(st_res.config_path.read_text(encoding="utf-8"))

    r41_real_dir = tmp_path / "r41-s1-real-state"
    r41_real_dir.mkdir()
    r41_sym_dir_space = tmp_path / "r41-s1-sym-state "
    r41_sym_dir_space.symlink_to(r41_real_dir, target_is_directory=True)
    r41_sym_sock_space = tmp_path / "r41-s1-sym-sock "
    r41_sym_sock_space.symlink_to(tmp_path / "r41-s1-real.sock")
    r41_cwd = tmp_path / "r41-s1-cwd"
    r41_cwd.mkdir()

    r41_cases: list[tuple[str, dict[str, object], str, dict[str, str]]] = [
        (
            "trailing_space_symlink_state_root",
            {"stateRoot": str(r41_sym_dir_space)},
            r"symlink.*--reset",
            {},
        ),
        (
            "trailing_space_symlink_warm_socket",
            {"warmSocket": str(r41_sym_sock_space)},
            r"symlink.*--reset",
            {},
        ),
        (
            "relative_preserved_state_root",
            {"stateRoot": "rel-preserved-state"},
            r"absolute path.*--reset",
            {},
        ),
        (
            "relhome_tilde_preserved_state_root",
            {"stateRoot": "~/state"},
            r"unexpandable home prefix.*--reset",
            {"HOME": "relhome"},
        ),
        (
            "relhome_tilde_preserved_warm_socket",
            {"warmSocket": "~/w.sock"},
            r"unexpandable home prefix.*--reset",
            {"HOME": "relhome"},
        ),
    ]
    for r41_label, r41_mutation, r41_pattern, r41_env in r41_cases:
        bad_cfg = dict(cfg)
        bad_cfg.pop("stateRoot", None)
        bad_cfg.pop("warmSocket", None)
        bad_cfg.update(r41_mutation)
        raw_bad_cfg = (json.dumps(bad_cfg, indent=2) + "\n").encode("utf-8")
        st_res.config_path.write_bytes(raw_bad_cfg)
        r41_venv_state = tmp_path / f"r41-s1-venv-{r41_label}"

        with monkeypatch.context() as mp:
            mp.chdir(r41_cwd)
            for k, v in r41_env.items():
                mp.setenv(k, v)
            with pytest.raises(AntigravityInstallError, match=r41_pattern):
                preflight_install_destination(scope="global", antigravity_home=state_home)
            with pytest.raises(AntigravityInstallError, match=r41_pattern):
                install_antigravity(
                    source,
                    scope="global",
                    antigravity_home=state_home,
                    include_mcp=False,
                    include_skills=False,
                )
            is_state_root_case = "stateRoot" in r41_mutation
            if is_state_root_case:
                mp.setenv("PACT_HOME", str(r41_venv_state))
                r41_cli_argv = [
                    "install",
                    "antigravity",
                    "--venv",
                    "--antigravity-home",
                    str(state_home),
                    "--no-mcp",
                    "--no-skills",
                ]
            else:
                r41_cli_argv = [
                    "install",
                    "antigravity",
                    "--venv",
                    "--antigravity-home",
                    str(state_home),
                    "--state-root",
                    str(r41_venv_state),
                    "--no-mcp",
                    "--no-skills",
                ]
            rc_r41 = cli.main(r41_cli_argv)
            cap_r41 = capsys.readouterr()
            assert rc_r41 == cli.EXIT_PROBLEM, (r41_label, cap_r41)
            assert "Traceback" not in cap_r41.err
            assert "--reset" in cap_r41.err, (r41_label, cap_r41.err)
            assert not (r41_venv_state / "venv").exists()
            assert not (r41_cwd / "rel-preserved-state").exists()
            assert st_res.config_path.read_bytes() == raw_bad_cfg
            assert (
                preflight_install_destination(
                    scope="global", antigravity_home=state_home, reset=True
                )
                is None
            )

    # R62-C-S2 + R62-S2: explicit --state-root repairs broken/symlinked preserved stateRoot
    # without --reset while preserving other settings (mode, defaultRole), AND preserves
    # literal trailing-space stateRoot directories verbatim.
    repair_state_cfg = dict(cfg)
    repair_state_cfg["mode"] = "enforce"
    repair_state_cfg["defaultRole"] = "lead"
    repair_state_cfg["stateRoot"] = str(r41_sym_dir_space)
    st_res.config_path.write_text(json.dumps(repair_state_cfg, indent=2) + "\n", encoding="utf-8")
    trailing_valid_state = tmp_path / "r62-state space "
    trailing_valid_state.mkdir()
    assert (
        preflight_install_destination(
            scope="global",
            antigravity_home=state_home,
            explicit_state_root=trailing_valid_state,
        )
        is None
    )
    repaired_sr = install_antigravity(
        source,
        scope="global",
        antigravity_home=state_home,
        state_root=trailing_valid_state,
        include_mcp=False,
        include_skills=False,
    )
    assert repaired_sr.mode == "enforce"
    assert repaired_sr.default_role == "lead"
    assert repaired_sr.state_root == trailing_valid_state
    repaired_sr_cfg = json.loads(repaired_sr.config_path.read_text(encoding="utf-8"))
    assert repaired_sr_cfg["stateRoot"] == str(trailing_valid_state)
    # Reinstall without explicit state_root preserves the literal trailing-space stateRoot verbatim
    preserved_trailing = install_antigravity(
        source,
        scope="global",
        antigravity_home=state_home,
        include_mcp=False,
        include_skills=False,
    )
    assert preserved_trailing.state_root == trailing_valid_state
    assert (
        json.loads(preserved_trailing.config_path.read_text(encoding="utf-8"))["stateRoot"]
        == str(trailing_valid_state)
    )

    # Restore valid config via reset=True
    reset_after_r41 = install_antigravity(
        source,
        scope="global",
        antigravity_home=state_home,
        reset=True,
        include_mcp=False,
        include_skills=False,
    )
    assert reset_after_r41.state_root is None
    assert reset_after_r41.warm_socket is None


def _py314_under_root_false(root: Path, orig_fn):
    """Simulate Python 3.14 Path.is_*/exists returning False under root."""

    def _wrapped(self: Path) -> bool:
        try:
            if self == root or self.is_relative_to(root):
                return False
        except ValueError:
            pass
        return orig_fn(self)

    return _wrapped


def _make_r112_synthetic_plugin_src(root: Path) -> Path:
    """Build a self-contained synthetic plugin source tree with optional subtrees."""
    src_plugin = root / "src-plugin"
    (src_plugin / "hooks" / "sub").mkdir(parents=True)
    (src_plugin / "hooks" / "hooks.json").write_text('{"hooks":{}}\n', encoding="utf-8")
    (src_plugin / "hooks" / "sub" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (src_plugin / ".claude-plugin").mkdir(parents=True)
    (src_plugin / ".claude-plugin" / "plugin.json").write_text(
        '{"name":"pact","version":"1.0.0"}\n', encoding="utf-8"
    )
    (src_plugin / "agents").mkdir(parents=True)
    (src_plugin / "agents" / "pact-orchestrator.md").write_text(
        "---\nname: pact-orchestrator\ndescription: Orch\n---\nBody\n", encoding="utf-8"
    )
    (src_plugin / "commands").mkdir(parents=True)
    (src_plugin / "commands" / "demo.md").write_text(
        "---\nname: demo\ndescription: Demo cmd\n---\nRun demo\n", encoding="utf-8"
    )
    (src_plugin / "protocols" / "sub").mkdir(parents=True)
    (src_plugin / "protocols" / "sub" / "proto.md").write_text("# Proto\n", encoding="utf-8")
    (src_plugin / "reference").mkdir(parents=True)
    (src_plugin / "reference" / "ref.md").write_text("# Ref\n", encoding="utf-8")
    (src_plugin / "skills" / "demo-skill" / "references").mkdir(parents=True)
    (src_plugin / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo skill\n---\n" + ("word " * 6000) + "\n",
        encoding="utf-8",
    )
    (src_plugin / "skills" / "demo-skill" / "references" / "extra.md").write_text(
        "# Extra\n", encoding="utf-8"
    )
    return src_plugin


def test_r111_sec_m1_fs_preflight_and_audit_fail_closed_under_py314_mocks(
    tmp_path: Path,
) -> None:
    """R111-SEC-M1 / R111-ARCH-N2: _assert_not_symlink, _assert_absent_or_real_dir, _assert_absent_or_non_dir_file, _preflight_destination_entries, preflight_install_destination, _audit_wrapped_skill_target, and _has_symlink_ancestor_within fail closed on 0000/ELOOP with ZERO partial writes under Py3.14 mocks."""
    from unittest import mock as _mock_r111
    from pact_harness.install import _antigravity_fs as _ag_fs_r111

    source = pin_plugin_root()

    r111_root = tmp_path / "r111-sec-m1"
    r111_root.mkdir(mode=0o700)
    r111_loop_a = r111_root / "loop_a"
    r111_loop_b = r111_root / "loop_b"
    r111_loop_a.symlink_to(r111_loop_b)
    r111_loop_b.symlink_to(r111_loop_a)
    r111_real_dir = r111_root / "real_dir"
    r111_real_dir.mkdir(mode=0o700)
    r111_reg_file = r111_root / "reg_file"
    r111_reg_file.write_text("file\n", encoding="utf-8")
    r111_sym_entry = r111_root / "sym_entry"
    r111_sym_entry.symlink_to(r111_real_dir, target_is_directory=True)
    r111_locked = r111_root / "locked_000"
    (r111_locked / "nested").mkdir(parents=True)
    os.chmod(r111_locked, 0o000)
    try:
        # Direct unit checks under Py3.14-simulated Path.is_symlink/exists/is_dir -> False
        with (
            _mock_r111.patch.object(Path, "is_symlink", return_value=False),
            _mock_r111.patch.object(Path, "exists", return_value=False),
            _mock_r111.patch.object(Path, "is_dir", return_value=False),
        ):
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r111._assert_not_symlink(r111_sym_entry, "entry")
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_fs_r111._assert_not_symlink(r111_loop_a / "child", "entry")

            assert _ag_fs_r111._assert_absent_or_real_dir(r111_root / "absent", "dir") is False
            assert _ag_fs_r111._assert_absent_or_real_dir(r111_real_dir, "dir") is True
            with pytest.raises(AntigravityInstallError, match="exists and is not a directory"):
                _ag_fs_r111._assert_absent_or_real_dir(r111_reg_file, "dir")
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r111._assert_absent_or_real_dir(r111_sym_entry, "dir")
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_fs_r111._assert_absent_or_real_dir(r111_loop_a / "child", "dir")

            assert _ag_fs_r111._assert_absent_or_non_dir_file(r111_root / "absent", "file") is None
            assert _ag_fs_r111._assert_absent_or_non_dir_file(r111_reg_file, "file") is None
            with pytest.raises(AntigravityInstallError, match="is a directory"):
                _ag_fs_r111._assert_absent_or_non_dir_file(r111_real_dir, "file")
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r111._assert_absent_or_non_dir_file(r111_sym_entry, "file")
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_fs_r111._assert_absent_or_non_dir_file(r111_loop_a / "child", "file")

            # _preflight_destination_entries fails closed on ELOOP destination
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_fs_r111._preflight_destination_entries(r111_loop_a)

            # _has_symlink_ancestor_within fails closed on symlink & ELOOP (positive contrast clean)
            assert _ag_fs_r111._has_symlink_ancestor_within(r111_real_dir / "x", r111_root) is False
            assert _ag_fs_r111._has_symlink_ancestor_within(r111_sym_entry / "x", r111_root) is True
            assert _ag_fs_r111._has_symlink_ancestor_within(r111_loop_a / "x", r111_root) is True

            if os.geteuid() != 0:
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r111._assert_not_symlink(r111_locked / "nested", "entry")
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r111._assert_absent_or_real_dir(r111_locked / "nested", "dir")
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r111._assert_absent_or_non_dir_file(r111_locked / "nested", "file")
                assert (
                    _ag_fs_r111._has_symlink_ancestor_within(r111_locked / "nested", r111_root)
                    is True
                )
    finally:
        os.chmod(r111_locked, 0o700)

    # Full preflight_install_destination() + _preflight_destination_entries() + install_antigravity()
    # zero-partial-write checks for mode-0000 destination / assets / scripts / rules and ELOOP subentries.
    r111_agy = r111_root / "agy-preflight"
    r111_inst = install_antigravity(
        source,
        scope="global",
        antigravity_home=r111_agy,
        include_mcp=False,
        include_skills=False,
    )
    r111_dest = r111_inst.plugin_dir
    r111_manifest_path = r111_dest / MANIFEST_NAME
    r111_orig_manifest = r111_manifest_path.read_bytes()
    r111_orig_cfg = r111_inst.config_path.read_bytes()

    # ELOOP leaf inside assets/scripts/rules fails closed under Py3.14-simulated mocks with zero writes
    for r111_sub_name, r111_leaf_name in (
        ("assets", "logo.svg"),
        ("scripts", "pact-hook.py"),
        ("rules", "AGENTS.md"),
    ):
        r111_eloop_dest = r111_root / f"eloop-dest-{r111_sub_name}"
        r111_eloop_sub = r111_eloop_dest / r111_sub_name
        r111_eloop_sub.mkdir(parents=True)
        (r111_eloop_sub / r111_leaf_name).symlink_to(r111_loop_a)
        with (
            _mock_r111.patch.object(Path, "is_symlink", return_value=False),
            _mock_r111.patch.object(Path, "exists", return_value=False),
            _mock_r111.patch.object(Path, "is_dir", return_value=False),
        ):
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r111._preflight_destination_entries(r111_eloop_dest)

    # Mode-0000 destination, assets, scripts, and rules directories (non-root)
    if os.geteuid() != 0:
        _orig_is_sym_r111 = Path.is_symlink
        _orig_exists_r111 = Path.exists
        _orig_is_dir_r111 = Path.is_dir

        def _py314_dest_false(orig_fn):
            return _py314_under_root_false(r111_dest, orig_fn)

        # (a) destination itself is mode 0000 -> preflight & install fail with zero writes
        r111_before_names = sorted(p.name for p in r111_dest.iterdir())
        os.chmod(r111_dest, 0o000)
        try:
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                preflight_install_destination(scope="global", antigravity_home=r111_agy)
            with (
                _mock_r111.patch.object(Path, "is_symlink", _py314_dest_false(_orig_is_sym_r111)),
                _mock_r111.patch.object(Path, "exists", _py314_dest_false(_orig_exists_r111)),
                _mock_r111.patch.object(Path, "is_dir", _py314_dest_false(_orig_is_dir_r111)),
            ):
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    preflight_install_destination(scope="global", antigravity_home=r111_agy)
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    install_antigravity(
                        source,
                        scope="global",
                        antigravity_home=r111_agy,
                        include_mcp=False,
                        include_skills=False,
                    )
        finally:
            os.chmod(r111_dest, 0o700)
        assert sorted(p.name for p in r111_dest.iterdir()) == r111_before_names
        assert r111_manifest_path.read_bytes() == r111_orig_manifest
        assert r111_inst.config_path.read_bytes() == r111_orig_cfg

        # (b) each of assets/, scripts/, rules/ is mode 0000 -> _preflight_destination_entries,
        # preflight_install_destination, and install_antigravity fail closed with ZERO partial writes
        for r111_sub_name in ("assets", "scripts", "rules"):
            r111_sub_dir = r111_dest / r111_sub_name
            r111_sub_dir.mkdir(exist_ok=True)
            os.chmod(r111_sub_dir, 0o000)
            try:
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r111._preflight_destination_entries(r111_dest)
                with (
                    _mock_r111.patch.object(Path, "is_symlink", return_value=False),
                    _mock_r111.patch.object(Path, "exists", return_value=False),
                    _mock_r111.patch.object(Path, "is_dir", return_value=False),
                ):
                    with pytest.raises(AntigravityInstallError, match="is invalid"):
                        _ag_fs_r111._preflight_destination_entries(r111_dest)
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    preflight_install_destination(scope="global", antigravity_home=r111_agy)
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    install_antigravity(
                        source,
                        scope="global",
                        antigravity_home=r111_agy,
                        include_mcp=False,
                        include_skills=False,
                        mode="enforce",
                    )
            finally:
                os.chmod(r111_sub_dir, 0o755)
            # Zero partial writes: manifest and config bytes unchanged (mode not flipped to enforce)
            assert r111_manifest_path.read_bytes() == r111_orig_manifest
            assert r111_inst.config_path.read_bytes() == r111_orig_cfg

        # (c) _audit_wrapped_skill_target(is_command=True) consumes _assert_absent_or_real_dir bool
        r111_cmd_skill = r111_root / "cmd-skill-r111"
        r111_cmd_refs = r111_cmd_skill / "references"
        r111_cmd_refs.mkdir(parents=True)
        os.chmod(r111_cmd_refs, 0o000)
        try:
            def _false_refs_is_dir(self: Path) -> bool:
                if self == r111_cmd_refs:
                    return False
                return _orig_is_dir_r111(self)

            with _mock_r111.patch.object(Path, "is_dir", _false_refs_is_dir):
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r111._audit_wrapped_skill_target(
                        r111_cmd_skill,
                        full_ref_name="full.md",
                        is_command=True,
                        previous_source_roots=(),
                        allow_existing_regular_file=True,
                    )
        finally:
            os.chmod(r111_cmd_refs, 0o755)

        # Empty chmod 0000 destination subdir with no tracked entries still fails closed via _assert_dir_searchable
        r112_empty_locked = r111_dest / "hooks"
        r112_empty_locked.mkdir(exist_ok=True)
        os.chmod(r112_empty_locked, 0o000)
        try:
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                preflight_install_destination(scope="global", antigravity_home=r111_agy)
        finally:
            os.chmod(r112_empty_locked, 0o755)
            r112_empty_locked.rmdir()


def test_r112_sec_m2_audit_wrapped_skill_target_symmetric_fail_closed_under_py314_mocks(
    tmp_path: Path,
) -> None:
    """R112-SEC-M2 / R112-ARCH-N2 / R112-COD-S1: _audit_wrapped_skill_target(is_command=False/True) fails closed symmetrically on skill_dir ELOOP/EACCES and references ELOOP/EACCES/foreign symlink/non-dir under Py3.14 mocks while allowing owned legacy vendored references symlinks."""
    from unittest import mock as _mock_r111
    from pact_harness.install import _antigravity_fs as _ag_fs_r111

    r112_root = tmp_path / "r112-sec-m2-audit"
    r112_root.mkdir(mode=0o700)
    r112_loop_a = r112_root / "loop_a"
    r112_loop_b = r112_root / "loop_b"
    r112_loop_a.symlink_to(r112_loop_b)
    r112_loop_b.symlink_to(r112_loop_a)

    # (d) _audit_wrapped_skill_target(is_command=False & True) symmetric fail-closed on
    #     skill_dir ELOOP/EACCES and references ELOOP/EACCES/foreign symlink/non-dir under Py3.14 mocks.
    r112_ws_dir = r112_root / "wrapped-sym-unit"
    r112_ws_dir.mkdir(mode=0o700)
    r112_ws_foreign_target = r112_root / "foreign-target"
    r112_ws_foreign_target.mkdir(mode=0o700)
    r112_ws_owned_root = r112_root / "owned-root"
    (r112_ws_owned_root / "skills" / "s1" / "references").mkdir(parents=True)
    r112_ws_locked = r112_root / "ws-locked-000"
    (r112_ws_locked / "s1" / "references").mkdir(parents=True)
    r112_ws_refs_locked = r112_root / "ws-refs-locked"
    (r112_ws_refs_locked / "references").mkdir(parents=True)
    r112_ws_refs_eloop = r112_root / "ws-refs-eloop"
    r112_ws_refs_eloop.mkdir(mode=0o700)
    (r112_ws_refs_eloop / "references").symlink_to(r112_loop_a)
    r112_ws_refs_file = r112_root / "ws-refs-file"
    r112_ws_refs_file.mkdir(mode=0o700)
    (r112_ws_refs_file / "references").write_text("not-a-dir\n", encoding="utf-8")
    r112_ws_refs_foreign = r112_root / "ws-refs-foreign"
    r112_ws_refs_foreign.mkdir(mode=0o700)
    (r112_ws_refs_foreign / "references").symlink_to(
        r112_ws_foreign_target, target_is_directory=True
    )
    r112_ws_refs_owned = r112_root / "ws-refs-owned"
    r112_ws_refs_owned.mkdir(mode=0o700)
    (r112_ws_refs_owned / "references").symlink_to(
        r112_ws_owned_root / "skills" / "s1" / "references", target_is_directory=True
    )
    os.chmod(r112_ws_locked, 0o000)
    os.chmod(r112_ws_refs_locked / "references", 0o000)
    try:
        with (
            _mock_r111.patch.object(Path, "is_symlink", return_value=False),
            _mock_r111.patch.object(Path, "exists", return_value=False),
            _mock_r111.patch.object(Path, "is_dir", return_value=False),
            _mock_r111.patch.object(Path, "is_file", return_value=False),
        ):
            for is_cmd_flag in (False, True):
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_fs_r111._audit_wrapped_skill_target(
                        r112_loop_a / "skill",
                        full_ref_name="full.md",
                        is_command=is_cmd_flag,
                        previous_source_roots=(),
                        allow_existing_regular_file=True,
                    )
                with pytest.raises(AntigravityInstallError, match="symlink"):
                    _ag_fs_r111._audit_wrapped_skill_target(
                        r112_ws_refs_eloop,
                        full_ref_name="full.md",
                        is_command=is_cmd_flag,
                        previous_source_roots=(),
                        allow_existing_regular_file=True,
                    )
                with pytest.raises(AntigravityInstallError, match="symlink"):
                    _ag_fs_r111._audit_wrapped_skill_target(
                        r112_ws_refs_foreign,
                        full_ref_name="full.md",
                        is_command=is_cmd_flag,
                        previous_source_roots=(r112_ws_owned_root,),
                        allow_existing_regular_file=True,
                    )
                with pytest.raises(AntigravityInstallError, match="exists and is not a directory"):
                    _ag_fs_r111._audit_wrapped_skill_target(
                        r112_ws_refs_file,
                        full_ref_name="full.md",
                        is_command=is_cmd_flag,
                        previous_source_roots=(),
                        allow_existing_regular_file=True,
                    )
                if os.geteuid() != 0:
                    with pytest.raises(AntigravityInstallError, match="is invalid"):
                        _ag_fs_r111._audit_wrapped_skill_target(
                            r112_ws_locked / "s1",
                            full_ref_name="full.md",
                            is_command=is_cmd_flag,
                            previous_source_roots=(),
                            allow_existing_regular_file=True,
                        )
                    with pytest.raises(AntigravityInstallError, match="is invalid"):
                        _ag_fs_r111._audit_wrapped_skill_target(
                            r112_ws_refs_locked,
                            full_ref_name="full.md",
                            is_command=is_cmd_flag,
                            previous_source_roots=(),
                            allow_existing_regular_file=True,
                        )
            # Positive contrast: owned legacy references symlink allowed for vendored (is_command=False)
            _ag_fs_r111._audit_wrapped_skill_target(
                r112_ws_refs_owned,
                full_ref_name="full.md",
                is_command=False,
                previous_source_roots=(r112_ws_owned_root,),
                allow_existing_regular_file=True,
            )
            with pytest.raises(AntigravityInstallError, match="symlink"):
                _ag_fs_r111._audit_wrapped_skill_target(
                    r112_ws_refs_owned,
                    full_ref_name="full.md",
                    is_command=True,
                    previous_source_roots=(r112_ws_owned_root,),
                    allow_existing_regular_file=True,
                )
    finally:
        os.chmod(r112_ws_locked, 0o700)
        os.chmod(r112_ws_refs_locked / "references", 0o700)


def test_r112_sec_m2_nested_dest_and_source_subtrees_fail_closed_under_py314_mocks(
    tmp_path: Path,
) -> None:
    """R112-SEC-M2 / R112-ARCH-N2 / R112-COD-S1: fail-closed os.lstat preflight across nested destination subtrees and optional source subtrees (chmod 0000 & ELOOP) with ZERO partial writes on disk under Py3.12 and Py3.14 mocks."""
    from unittest import mock as _mock_r111
    from pact_harness.install import _antigravity_fs as _ag_fs_r111

    r112_root = tmp_path / "r112-sec-m2"
    r112_root.mkdir(mode=0o700)
    r112_loop_a = r112_root / "loop_a"
    r112_loop_b = r112_root / "loop_b"
    r112_loop_a.symlink_to(r112_loop_b)
    r112_loop_b.symlink_to(r112_loop_a)

    r112_src = _make_r112_synthetic_plugin_src(r112_root)
    r112_agy = r112_root / "agy-home"
    r112_inst = install_antigravity(
        r112_src,
        scope="global",
        antigravity_home=r112_agy,
        include_mcp=False,
        include_skills=True,
        mode="shadow",
    )
    r112_dest = r112_inst.plugin_dir
    r112_manifest = r112_dest / MANIFEST_NAME
    r112_orig_manifest = r112_manifest.read_bytes()
    r112_orig_cfg = r112_inst.config_path.read_bytes()
    assert (r112_dest / "protocols" / "sub" / "proto.md").is_file()
    assert (r112_dest / "skills" / "demo-skill" / "references" / "full.md").is_file()

    _orig_is_sym_r112 = Path.is_symlink
    _orig_exists_r112 = Path.exists
    _orig_is_dir_r112 = Path.is_dir
    _orig_is_file_r112 = Path.is_file

    def _py314_under_r112_false(orig_fn):
        return _py314_under_root_false(r112_root, orig_fn)

    # (e) Destination nested subtrees chmod 0000 & ELOOP fail closed in preflight_install_destination
    #     and install_antigravity with ZERO partial writes (both naturally and under Py3.14 mocks).
    r112_dest_eloop_targets = (
        ("protocols_sub_eloop", r112_dest / "protocols" / "sub"),
        ("skill_dir_eloop", r112_dest / "skills" / "demo-skill"),
        ("skill_refs_eloop", r112_dest / "skills" / "demo-skill" / "references"),
    )
    for r112_el_label, r112_el_path in r112_dest_eloop_targets:
        r112_backup = r112_root / f"bak-{r112_el_label}"
        r112_el_path.rename(r112_backup)
        r112_el_path.symlink_to(r112_loop_a)
        try:
            for r112_sim314 in (False, True):
                if r112_sim314:
                    with (
                        _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
                        _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
                        _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
                        _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
                    ):
                        if r112_el_label == "skill_dir_eloop":
                            # Top-level foreign symlink at skills/demo-skill is skipped by R8-B1;
                            # nested ELOOP under an owned dir is refused below.
                            assert _ag_fs_r111._is_owned_skill_link(r112_el_path, (r112_src,)) is False
                        else:
                            with pytest.raises(AntigravityInstallError):
                                preflight_install_destination(
                                    scope="global",
                                    antigravity_home=r112_agy,
                                    plugin_root=r112_src,
                                    include_mcp=False,
                                    include_skills=True,
                                    mode="enforce",
                                )
                            with pytest.raises(AntigravityInstallError):
                                install_antigravity(
                                    r112_src,
                                    scope="global",
                                    antigravity_home=r112_agy,
                                    include_mcp=False,
                                    include_skills=True,
                                    mode="enforce",
                                )
                else:
                    if r112_el_label != "skill_dir_eloop":
                        with pytest.raises(AntigravityInstallError):
                            preflight_install_destination(
                                scope="global",
                                antigravity_home=r112_agy,
                                plugin_root=r112_src,
                                include_mcp=False,
                                include_skills=True,
                                mode="enforce",
                            )
            assert r112_manifest.read_bytes() == r112_orig_manifest, r112_el_label
            assert r112_inst.config_path.read_bytes() == r112_orig_cfg, r112_el_label
        finally:
            r112_el_path.unlink()
            r112_backup.rename(r112_el_path)

    if os.geteuid() != 0:
        for r112_lock_label, r112_lock_path in (
            ("protocols_sub", r112_dest / "protocols" / "sub"),
            ("skill_dir", r112_dest / "skills" / "demo-skill"),
            ("skill_refs", r112_dest / "skills" / "demo-skill" / "references"),
            ("agents_dir", r112_dest / "agents"),
            ("hooks_dir", r112_dest / "hooks"),
            ("skills_dir", r112_dest / "skills"),
        ):
            os.chmod(r112_lock_path, 0o000)
            try:
                with pytest.raises(AntigravityInstallError):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=r112_agy,
                        plugin_root=r112_src,
                        include_mcp=False,
                        include_skills=True,
                        mode="enforce",
                    )
                with (
                    _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
                    _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
                    _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
                    _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
                ):
                    with pytest.raises(AntigravityInstallError):
                        preflight_install_destination(
                            scope="global",
                            antigravity_home=r112_agy,
                            plugin_root=r112_src,
                            include_mcp=False,
                            include_skills=True,
                            mode="enforce",
                        )
                    with pytest.raises(AntigravityInstallError):
                        install_antigravity(
                            r112_src,
                            scope="global",
                            antigravity_home=r112_agy,
                            include_mcp=False,
                            include_skills=True,
                            mode="enforce",
                        )
            finally:
                os.chmod(r112_lock_path, 0o755)
            assert r112_manifest.read_bytes() == r112_orig_manifest, r112_lock_label
            assert r112_inst.config_path.read_bytes() == r112_orig_cfg, r112_lock_label

        # (f) Optional source subtrees chmod 0000 & ELOOP fail closed in preflight_install_destination
        #     with ZERO writes on a fresh destination (both naturally and under Py3.14 mocks).
        r112_fresh_agy = r112_root / "agy-fresh-src-fail"
        for r112_src_label, r112_src_path in (
            ("src_protocols", r112_src / "protocols"),
            ("src_reference", r112_src / "reference"),
            ("src_hooks_sub", r112_src / "hooks" / "sub"),
            ("src_agents", r112_src / "agents"),
            ("src_commands", r112_src / "commands"),
            ("src_claude_plugin", r112_src / ".claude-plugin"),
            ("src_skills", r112_src / "skills"),
            ("src_skill_item", r112_src / "skills" / "demo-skill"),
            ("src_skill_refs", r112_src / "skills" / "demo-skill" / "references"),
        ):
            os.chmod(r112_src_path, 0o000)
            try:
                with pytest.raises(AntigravityInstallError):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=r112_fresh_agy,
                        plugin_root=r112_src,
                        include_mcp=False,
                        include_skills=True,
                    )
                with (
                    _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
                    _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
                    _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
                    _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
                ):
                    with pytest.raises(AntigravityInstallError):
                        preflight_install_destination(
                            scope="global",
                            antigravity_home=r112_fresh_agy,
                            plugin_root=r112_src,
                            include_mcp=False,
                            include_skills=True,
                        )
            finally:
                os.chmod(r112_src_path, 0o755)
            assert not r112_fresh_agy.exists(), r112_src_label

    # Optional source subtree ELOOP fails closed under Py3.14 mocks too
    for r112_src_el_label, r112_src_el_path in (
        ("src_protocols_eloop", r112_src / "protocols"),
        ("src_skill_item_eloop", r112_src / "skills" / "demo-skill"),
        ("src_skill_refs_eloop", r112_src / "skills" / "demo-skill" / "references"),
    ):
        r112_src_bak = r112_root / f"bak-{r112_src_el_label}"
        r112_src_el_path.rename(r112_src_bak)
        r112_src_el_path.symlink_to(r112_loop_a)
        try:
            with (
                _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
                _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
                _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
                _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
            ):
                with pytest.raises(AntigravityInstallError):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=r112_root / "agy-fresh-eloop-fail",
                        plugin_root=r112_src,
                        include_mcp=False,
                        include_skills=True,
                    )
        finally:
            r112_src_el_path.unlink()
            r112_src_bak.rename(r112_src_el_path)
        assert not (r112_root / "agy-fresh-eloop-fail").exists(), r112_src_el_label


def test_r113_sec_l1_render_link_rewrite_and_retarget_strict_lstat_fail_closed(
    tmp_path: Path,
) -> None:
    """R113-SEC-L1 / R113-ARCH-N2: _rewrite_bundled_doc_links() and _retarget_split_skill_anchors() use strict _is_real_dir_strict/_is_real_file_strict helpers so Py3.14 EACCES/ELOOP consistently raises AntigravityInstallError across every guarded check."""
    import errno as _errno_r113
    from unittest import mock as _mock_r111
    from pact_harness.install import _antigravity_render as _ag_render_r113

    r112_root = tmp_path / "r113-sec-l1"
    r112_root.mkdir(mode=0o700)
    r112_loop_a = r112_root / "loop_a"
    r112_loop_b = r112_root / "loop_b"
    r112_loop_a.symlink_to(r112_loop_b)
    r112_loop_b.symlink_to(r112_loop_a)
    r112_src = _make_r112_synthetic_plugin_src(r112_root)

    _orig_is_sym_r112 = Path.is_symlink
    _orig_exists_r112 = Path.exists
    _orig_is_dir_r112 = Path.is_dir
    _orig_is_file_r112 = Path.is_file

    def _py314_under_r112_false(orig_fn):
        return _py314_under_root_false(r112_root, orig_fn)

    r113_root = r112_root / "r113-render-lstat"
    r113_root.mkdir(mode=0o700)

    # (g1) _rewrite_bundled_doc_links(): positive rewrite + symlink skip + ELOOP/EACCES fail-closed
    #      even when Path.is_symlink/exists/is_dir/is_file return False under Py3.14 simulation.
    r113_doc_dir = r113_root / "doc-ok"
    (r113_doc_dir / "protocols").mkdir(parents=True)
    r113_doc_real = r113_doc_dir / "protocols" / "guide.md"
    r113_doc_real.write_text("See [orch](../commands/orchestrate.md).\n", encoding="utf-8")
    r113_doc_sym_target = r113_root / "doc-sym-target.md"
    r113_doc_sym_target.write_text("See [orch](../commands/orchestrate.md).\n", encoding="utf-8")
    r113_doc_sym = r113_doc_dir / "protocols" / "sym.md"
    r113_doc_sym.symlink_to(r113_doc_sym_target)
    with (
        _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
        _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
        _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
        _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
    ):
        _ag_render_r113._rewrite_bundled_doc_links(
            r113_doc_dir / "protocols",
            ["guide.md", "sym.md", "missing.md"],
            resolved_plugin_root=r112_src,
            portable_workspace=False,
            include_skills=True,
            command_stem_map={"orchestrate": "pact-orchestrate"},
            installed_plugin_dir=r113_doc_dir,
        )
    assert "../skills/pact-orchestrate/SKILL.md" in r113_doc_real.read_text(encoding="utf-8")
    assert "../commands/orchestrate.md" in r113_doc_sym_target.read_text(encoding="utf-8")

    r113_doc_eloop = r113_root / "doc-eloop"
    r113_doc_eloop.mkdir(mode=0o700)
    (r113_doc_eloop / "loopsub").symlink_to(r112_loop_a)
    with (
        _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
        _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
        _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
        _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
    ):
        with pytest.raises(AntigravityInstallError, match="is invalid"):
            _ag_render_r113._rewrite_bundled_doc_links(
                r113_doc_eloop,
                ["loopsub/guide.md"],
                resolved_plugin_root=r112_src,
                portable_workspace=False,
                include_skills=True,
                command_stem_map={"orchestrate": "pact-orchestrate"},
            )

    if os.geteuid() != 0:
        r113_doc_locked = r113_root / "doc-locked"
        (r113_doc_locked / "secret").mkdir(parents=True)
        (r113_doc_locked / "secret" / "guide.md").write_text("# Locked\n", encoding="utf-8")
        os.chmod(r113_doc_locked / "secret", 0o000)
        try:
            with (
                _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
                _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
                _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
                _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
            ):
                with pytest.raises(AntigravityInstallError, match="is invalid"):
                    _ag_render_r113._rewrite_bundled_doc_links(
                        r113_doc_locked,
                        ["secret/guide.md"],
                        resolved_plugin_root=r112_src,
                        portable_workspace=False,
                        include_skills=True,
                        command_stem_map={"orchestrate": "pact-orchestrate"},
                    )
        finally:
            os.chmod(r113_doc_locked / "secret", 0o755)

    # (g2) _retarget_split_skill_anchors(): end-to-end positive retarget + stub byte-count refresh
    #      passes when Path.is_*/exists are forced False (kills any fallback to bare Path.is_*),
    #      and every check site fails closed with AntigravityInstallError on EACCES/ELOOP.
    def _make_r113_rt_tree(tree_root: Path) -> tuple[Path, Path, Path]:
        (tree_root / "skills" / "split-a" / "references").mkdir(parents=True)
        (tree_root / "skills" / "split-b" / "references").mkdir(parents=True)
        (tree_root / "protocols").mkdir(parents=True)
        a_full = tree_root / "skills" / "split-a" / "references" / "full.md"
        a_full_text = "# Split A\n\n## Deep Target\n\nBody.\n"
        a_full.write_text(a_full_text, encoding="utf-8")
        (tree_root / "skills" / "split-a" / "SKILL.md").write_text(
            f"---\nname: split-a\ndescription: A\n---\n\n> **Full instructions ({len(a_full_text.encode('utf-8')):,} bytes)**: See full.md.\n",
            encoding="utf-8",
        )
        b_full = tree_root / "skills" / "split-b" / "references" / "full.md"
        b_full_text = "# Split B\n\nSee [deep](../../split-a/SKILL.md#deep-target).\n"
        b_full.write_text(b_full_text, encoding="utf-8")
        b_stub = tree_root / "skills" / "split-b" / "SKILL.md"
        b_stub.write_text(
            f"---\nname: split-b\ndescription: B\n---\n\n> **Full instructions ({len(b_full_text.encode('utf-8')):,} bytes)**: See full.md.\n",
            encoding="utf-8",
        )
        caller_md = tree_root / "protocols" / "caller.md"
        caller_md.write_text("See [deep](../skills/split-a/SKILL.md#deep-target).\n", encoding="utf-8")
        return caller_md, b_full, b_stub

    # Positive check with owned_md_files=None (walks subdirs via rglob) AND owned_md_files=[...] under Py3.14 mock
    r113_rt_ok = r113_root / "rt-ok"
    r113_caller_ok, r113_bfull_ok, r113_bstub_ok = _make_r113_rt_tree(r113_rt_ok)
    with (
        _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
        _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
        _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
        _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
    ):
        _ag_render_r113._retarget_split_skill_anchors(
            r113_rt_ok,
            wrapped_skill_refs={
                "split-a": "references/full.md",
                "split-b": "references/full.md",
            },
            owned_md_files=[r113_caller_ok, r113_bfull_ok, r113_bstub_ok],
            owned_skill_names={"split-a", "split-b"},
        )
    assert "../skills/split-a/references/full.md#deep-target" in r113_caller_ok.read_text(encoding="utf-8")
    r113_bfull_new = r113_bfull_ok.read_text(encoding="utf-8")
    assert "../../split-a/references/full.md#deep-target" in r113_bfull_new
    assert (
        f"> **Full instructions ({len(r113_bfull_new.encode('utf-8')):,} bytes)**:"
        in r113_bstub_ok.read_text(encoding="utf-8")
    )

    # Also verify owned_md_files=None fallback checks subdir via _is_real_dir_strict
    r113_rt_walk = r113_root / "rt-walk"
    r113_caller_walk, _, _ = _make_r113_rt_tree(r113_rt_walk)
    with (
        _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
        _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
        _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
    ):
        _ag_render_r113._retarget_split_skill_anchors(
            r113_rt_walk,
            wrapped_skill_refs={
                "split-a": "references/full.md",
                "split-b": "references/full.md",
            },
            owned_md_files=None,
            owned_skill_names={"split-a", "split-b"},
        )
    assert "../skills/split-a/references/full.md#deep-target" in r113_caller_walk.read_text(encoding="utf-8")

    # ELOOP fail-closed in _register_split_skill (full_path) and _add_md_candidate (owned_md_files)
    r113_rt_eloop_full = r113_root / "rt-eloop-full"
    r113_caller_ef, _, _ = _make_r113_rt_tree(r113_rt_eloop_full)
    r113_ef_refs = r113_rt_eloop_full / "skills" / "split-a" / "references"
    r113_ef_bak = r113_root / "bak-r113-ef-refs"
    r113_ef_refs.rename(r113_ef_bak)
    r113_ef_refs.symlink_to(r112_loop_a)
    try:
        with (
            _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
            _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
            _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
            _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
        ):
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_render_r113._retarget_split_skill_anchors(
                    r113_rt_eloop_full,
                    wrapped_skill_refs={"split-a": "references/full.md"},
                    owned_md_files=[r113_caller_ef],
                    owned_skill_names={"split-a"},
                )
    finally:
        r113_ef_refs.unlink()
        r113_ef_bak.rename(r113_ef_refs)

    r113_rt_eloop_cand = r113_root / "rt-eloop-cand"
    _make_r113_rt_tree(r113_rt_eloop_cand)
    (r113_rt_eloop_cand / "protocols" / "loopdir").symlink_to(r112_loop_a)
    with (
        _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
        _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
        _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
        _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
    ):
        with pytest.raises(AntigravityInstallError, match="is invalid"):
            _ag_render_r113._retarget_split_skill_anchors(
                r113_rt_eloop_cand,
                wrapped_skill_refs={"split-a": "references/full.md"},
                owned_md_files=[r113_rt_eloop_cand / "protocols" / "loopdir" / "x.md"],
                owned_skill_names={"split-a"},
            )

    # EACCES fail-closed across skills_root, skill_dir, stub_path, full_path, and owned_md_files
    if os.geteuid() != 0:
        r113_rt_lock = r113_root / "rt-lock"
        r113_caller_lk, _, _ = _make_r113_rt_tree(r113_rt_lock)
        for r113_lk_dir in (
            r113_rt_lock,
            r113_rt_lock / "skills",
            r113_rt_lock / "skills" / "split-a",
            r113_rt_lock / "skills" / "split-a" / "references",
            r113_rt_lock / "protocols",
        ):
            os.chmod(r113_lk_dir, 0o000)
            try:
                with (
                    _mock_r111.patch.object(Path, "is_symlink", _py314_under_r112_false(_orig_is_sym_r112)),
                    _mock_r111.patch.object(Path, "exists", _py314_under_r112_false(_orig_exists_r112)),
                    _mock_r111.patch.object(Path, "is_dir", _py314_under_r112_false(_orig_is_dir_r112)),
                    _mock_r111.patch.object(Path, "is_file", _py314_under_r112_false(_orig_is_file_r112)),
                ):
                    with pytest.raises(AntigravityInstallError, match="is invalid"):
                        _ag_render_r113._retarget_split_skill_anchors(
                            r113_rt_lock,
                            wrapped_skill_refs={"split-a": "references/full.md"},
                            owned_md_files=[r113_caller_lk],
                            owned_skill_names={"split-a"},
                        )
            finally:
                os.chmod(r113_lk_dir, 0o755)

    # Deterministic ELOOP/EACCES injection on fallback subdir walk, pass-loop md_file check,
    # and post-write stub_path refresh check (works under any UID, including root).
    _orig_lstat_r113 = os.lstat
    _orig_is_real_file_r113 = _ag_render_r113._is_real_file_strict
    _orig_write_nofollow_r113 = _ag_render_r113._write_text_nofollow
    for r113_err_code in (_errno_r113.EACCES, _errno_r113.ELOOP):
        r113_rt_inj = r113_root / f"rt-inj-{r113_err_code}"
        r113_inj_caller, r113_inj_bfull, r113_inj_bstub = _make_r113_rt_tree(r113_rt_inj)

        # (i) Fallback subdir check (owned_md_files=None -> protocols dir)
        def _lstat_fail_protocols(
            p: os.PathLike[str] | str,
            _code: int = r113_err_code,
            _target: Path = r113_rt_inj / "protocols",
        ) -> os.stat_result:
            if Path(p) == _target:
                raise OSError(_code, os.strerror(_code), str(p))
            return _orig_lstat_r113(p)

        with _mock_r111.patch.object(os, "lstat", side_effect=_lstat_fail_protocols):
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_render_r113._retarget_split_skill_anchors(
                    r113_rt_inj,
                    wrapped_skill_refs={"split-a": "references/full.md"},
                    owned_md_files=None,
                    owned_skill_names={"split-a"},
                )

        # (ii) Main pass md_file check (fails on 2nd _is_real_file_strict of caller.md, after _add_md_candidate)
        r113_caller_checks = 0
        r113_arm_pass_fail = False

        def _spy_real_file_pass(
            path: Path,
            label: str = "file",
            _target: Path = r113_inj_caller,
        ) -> bool:
            nonlocal r113_caller_checks, r113_arm_pass_fail
            if path == _target:
                r113_caller_checks += 1
                if r113_caller_checks == 2:
                    r113_arm_pass_fail = True
            return _orig_is_real_file_r113(path, label)

        def _lstat_fail_pass_md(
            p: os.PathLike[str] | str,
            _code: int = r113_err_code,
            _target: Path = r113_inj_caller,
        ) -> os.stat_result:
            if r113_arm_pass_fail and Path(p) == _target:
                raise OSError(_code, os.strerror(_code), str(p))
            return _orig_lstat_r113(p)

        with (
            _mock_r111.patch.object(_ag_render_r113, "_is_real_file_strict", side_effect=_spy_real_file_pass),
            _mock_r111.patch.object(os, "lstat", side_effect=_lstat_fail_pass_md),
        ):
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_render_r113._retarget_split_skill_anchors(
                    r113_rt_inj,
                    wrapped_skill_refs={"split-a": "references/full.md"},
                    owned_md_files=[r113_inj_caller],
                    owned_skill_names={"split-a"},
                )

        # (iii) Post-retarget stub_path byte-count refresh check (armed right when b_full is written)
        r113_arm_stub_fail = False

        def _spy_write_bfull(
            path: Path,
            content: str,
            mode: int = 0o644,
            _target: Path = r113_inj_bfull,
        ) -> None:
            nonlocal r113_arm_stub_fail
            _orig_write_nofollow_r113(path, content, mode=mode)
            if path == _target:
                r113_arm_stub_fail = True

        def _lstat_fail_stub_refresh(
            p: os.PathLike[str] | str,
            _code: int = r113_err_code,
            _target: Path = r113_inj_bstub,
        ) -> os.stat_result:
            if r113_arm_stub_fail and Path(p) == _target:
                raise OSError(_code, os.strerror(_code), str(p))
            return _orig_lstat_r113(p)

        with (
            _mock_r111.patch.object(_ag_render_r113, "_write_text_nofollow", side_effect=_spy_write_bfull),
            _mock_r111.patch.object(os, "lstat", side_effect=_lstat_fail_stub_refresh),
        ):
            with pytest.raises(AntigravityInstallError, match="is invalid"):
                _ag_render_r113._retarget_split_skill_anchors(
                    r113_rt_inj,
                    wrapped_skill_refs={
                        "split-a": "references/full.md",
                        "split-b": "references/full.md",
                    },
                    owned_md_files=[r113_inj_bfull],
                    owned_skill_names={"split-a", "split-b"},
                )


def test_r11_s1_enforce_mode_prunes_shadowed_and_off_gates_from_enforce_gates(
    tmp_path: Path,
) -> None:
    """R11-S1: transitioning to --mode enforce prunes shadowed/off gates from enforceGates so pact-config.json never contradicts itself."""
    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r11-s1"

    # Step 1: shadow mode with git_commit_check + merge_guard_pre in enforceGates
    first = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="shadow",
        enforce_gates=("git_commit_check", "merge_guard_pre"),
    )
    assert first.enforce_gates == ("git_commit_check", "merge_guard_pre")

    # Step 2: transition to --mode enforce WITHOUT --enforce-gate -> merge_guard_pre is pinned to shadow AND pruned from enforceGates
    second = install_antigravity(source, antigravity_home=agy_home, mode="enforce")
    assert second.mode == "enforce"
    assert second.gates["merge_guard_pre"] == "shadow"
    assert second.enforce_gates == ("git_commit_check",)
    assert "merge_guard_pre" not in second.enforce_gates
    assert any(
        "removed shadowed/disabled gate(s) from enforceGates" in note
        and "merge_guard_pre" in note
        for note in second.notes
    ), second.notes

    cfg2 = json.loads(second.config_path.read_text(encoding="utf-8"))
    assert cfg2["mode"] == "enforce"
    assert cfg2["enforceGates"] == ["git_commit_check"]
    assert cfg2["gates"]["merge_guard_pre"] == "shadow"

    # Step 3: disabled gates[g] == "off" also prunes g from enforceGates on plain enforce reinstall,
    #         while explicit --enforce-gate clears the off override and retains g
    cfg2["enforceGates"] = ["git_commit_check", "worktree_guard"]
    cfg2["gates"]["worktree_guard"] = "off"
    second.config_path.write_text(json.dumps(cfg2, indent=2) + "\n", encoding="utf-8")

    third = install_antigravity(source, antigravity_home=agy_home)
    assert third.gates["worktree_guard"] == "off"
    assert third.enforce_gates == ("git_commit_check",)

    fourth = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="enforce",
        enforce_gates=("git_commit_check", "worktree_guard"),
    )
    assert "worktree_guard" not in fourth.gates
    assert fourth.enforce_gates == ("git_commit_check", "worktree_guard")


def test_r11_b1_broken_import_shim_handles_help_bogus_and_abbreviated_conf_fail_closed(
    tmp_path: Path,
) -> None:
    """R11-B1: pure-stdlib broken-import shim fails closed on --help/-h with bad flags, post-'--' --help, and abbreviated --conf=."""
    plugin_dir = tmp_path / "r11-b1-shim"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (plugin_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "enforce"}), encoding="utf-8"
    )

    off_cfg = tmp_path / "off-r11-b1.json"
    off_cfg.write_text(json.dumps({"mode": "off"}), encoding="utf-8")

    broken_pkg_root = tmp_path / "broken-src-r11-b1"
    (broken_pkg_root / "pact_harness").mkdir(parents=True)
    (broken_pkg_root / "pact_harness" / "__init__.py").write_text(
        'raise ImportError("simulated broken pact_harness")\n',
        encoding="utf-8",
    )
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "git commit -m test"},
            },
        }
    )

    for argv in (
        ["--config=", "--help"],
        ["--config", "", "--help"],
        ["--config=   ", "--help"],
        ["--event", "PreToolUse", "--config=", "-h"],
        ["--event", "PreToolUse", "--bogus", "--help"],
        ["--event", "PreToolUse", "--", "--help"],
        [f"--conf={off_cfg}"],
    ):
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(plugin_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc.returncode == 0, (argv, proc.stderr)
        line = proc.stdout.strip()
        assert "\n" not in line, (argv, proc.stdout)
        out = json.loads(line)
        assert out["decision"] == "deny", (argv, out)
        assert out["reason"].startswith("PACT harness unavailable:"), (argv, out)


def test_r12_s1_shadow_mode_never_promotes_shadowed_gate_and_rules_match_runtime(
    tmp_path: Path,
) -> None:
    """R12-S1: shadow reinstall/transition never promotes explicitly shadowed/off gates to enforce and rules/AGENTS.md reflects runtime mode_of()."""
    from pact_harness.adapters.antigravity_bridge import load_bridge_config, mode_of
    from pact_harness.install.antigravity import _render_rules_md

    source = pin_plugin_root()

    # (a) {"mode": "shadow", "enforceGates": ["git_commit_check"], "gates": {"git_commit_check": "shadow"}}
    #     + --mode shadow MUST keep runtime mode_of("git_commit_check") == "shadow" (never promote!)
    agy_a = tmp_path / "agy-r12-a"
    first_a = install_antigravity(source, antigravity_home=agy_a, mode="shadow")
    cfg_a = json.loads(first_a.config_path.read_text(encoding="utf-8"))
    cfg_a["enforceGates"] = ["git_commit_check"]
    cfg_a["gates"] = {"git_commit_check": "shadow"}
    first_a.config_path.write_text(json.dumps(cfg_a, indent=2) + "\n", encoding="utf-8")

    re_a = install_antigravity(source, antigravity_home=agy_a, mode="shadow")
    assert re_a.mode == "shadow"
    assert re_a.enforce_gates == ()
    assert re_a.gates == {}
    bridge_a = load_bridge_config(re_a.config_path)
    assert mode_of("git_commit_check", bridge_a) == "shadow"
    rules_a = re_a.rules_path.read_text(encoding="utf-8")
    assert "- **Enforced gates in shadow mode**: `(none)`" in rules_a

    # Repeated --mode shadow remains idempotent (does NOT silently re-promote git_commit_check)
    re_a2 = install_antigravity(source, antigravity_home=agy_a, mode="shadow")
    assert re_a2.enforce_gates == ()
    assert mode_of("git_commit_check", load_bridge_config(re_a2.config_path)) == "shadow"

    # Explicit --reset still restores defaults cleanly
    reset_a = install_antigravity(source, antigravity_home=agy_a, reset=True)
    assert reset_a.enforce_gates == ("git_commit_check",)

    # (b) Plain reinstall over shadow + enforceGates=["git_commit_check"] + gates={"git_commit_check": "off"}
    #     prunes enforceGates and renders non-contradictory rules/AGENTS.md matching runtime mode_of == "off"
    agy_b = tmp_path / "agy-r12-b"
    first_b = install_antigravity(source, antigravity_home=agy_b, mode="shadow")
    cfg_b = json.loads(first_b.config_path.read_text(encoding="utf-8"))
    cfg_b["enforceGates"] = ["git_commit_check"]
    cfg_b["gates"] = {"git_commit_check": "off"}
    first_b.config_path.write_text(json.dumps(cfg_b, indent=2) + "\n", encoding="utf-8")

    re_b = install_antigravity(source, antigravity_home=agy_b)
    assert re_b.mode == "shadow"
    assert re_b.enforce_gates == ()
    assert re_b.gates == {"git_commit_check": "off"}
    assert mode_of("git_commit_check", load_bridge_config(re_b.config_path)) == "off"
    rules_b = re_b.rules_path.read_text(encoding="utf-8")
    assert "- **Enforced gates in shadow mode**: `(none)`" in rules_b
    assert "- **Per-gate overrides**: `git_commit_check=off`" in rules_b

    # (c) Reinstall over shadow + enforceGates=["git_commit_check"] + gates={"worktree_guard": "enforce"}
    #     lists BOTH git_commit_check and worktree_guard in rules/AGENTS.md enforced bullet
    agy_c = tmp_path / "agy-r12-c"
    first_c = install_antigravity(source, antigravity_home=agy_c, mode="shadow")
    cfg_c = json.loads(first_c.config_path.read_text(encoding="utf-8"))
    cfg_c["enforceGates"] = ["git_commit_check"]
    cfg_c["gates"] = {"worktree_guard": "enforce"}
    first_c.config_path.write_text(json.dumps(cfg_c, indent=2) + "\n", encoding="utf-8")

    re_c = install_antigravity(source, antigravity_home=agy_c)
    bridge_c = load_bridge_config(re_c.config_path)
    assert mode_of("git_commit_check", bridge_c) == "enforce"
    assert mode_of("worktree_guard", bridge_c) == "enforce"
    rules_c = re_c.rules_path.read_text(encoding="utf-8")
    assert "- **Enforced gates in shadow mode**: `git_commit_check, worktree_guard`" in rules_c

    # Direct _render_rules_md computes effective enforced set even on contradictory inputs
    direct_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"git_commit_check": "off", "worktree_guard": "enforce"},
        default_role="unknown",
        include_mcp=True,
        coverage_counts=(21, 8, 29, 25, 10, 35),
    )
    assert "- **Enforced gates in shadow mode**: `worktree_guard`" in direct_rules

    # (d) enforce -> shadow still clears installer-pinned T2-incompatible entries cleanly
    agy_d = tmp_path / "agy-r12-d"
    enf_d = install_antigravity(source, antigravity_home=agy_d, mode="enforce")
    assert enf_d.gates == {
        "acceptance_stall_launcher": "shadow",
        "dispatch_gate": "shadow",
        "merge_guard_pre": "shadow",
    }
    sh_d = install_antigravity(source, antigravity_home=agy_d, mode="shadow")
    assert sh_d.mode == "shadow"
    assert sh_d.gates == {}
    assert sh_d.enforce_gates == ("git_commit_check",)
    assert mode_of("git_commit_check", load_bridge_config(sh_d.config_path)) == "enforce"


def test_r13_n1_and_n3_shadow_snapshot_prevents_promotion_and_no_skills_step2_truthful(
    tmp_path: Path,
) -> None:
    """R13-N1 & R13-N3: shadow snapshot blocks silent default promotion across cleared shadow overrides, and --no-skills Step 2 omits Run /pact-bootstrap."""
    from pact_harness.adapters.antigravity_bridge import load_bridge_config, mode_of

    source = pin_plugin_root()

    # R13-N1(a) / COLD-R109-S1: hand-edited {"mode": "off", "gates": {"git_commit_check": "shadow"}}
    #            + --mode shadow clears the stale inert mode="off" override and restores default
    #            ("git_commit_check",), matching 2-step (plain reinstall -> --mode shadow).
    agy_a = tmp_path / "agy-r13-a"
    first_a = install_antigravity(source, antigravity_home=agy_a, mode="off")
    cfg_a = json.loads(first_a.config_path.read_text(encoding="utf-8"))
    cfg_a["mode"] = "off"
    cfg_a["enforceGates"] = []
    cfg_a["gates"] = {"git_commit_check": "shadow"}
    first_a.config_path.write_text(json.dumps(cfg_a, indent=2) + "\n", encoding="utf-8")

    sh_a = install_antigravity(source, antigravity_home=agy_a, mode="shadow")
    assert sh_a.mode == "shadow"
    assert sh_a.enforce_gates == ("git_commit_check",)
    assert sh_a.gates == {}
    assert any(
        "prior mode='off' cleared stale inert" in note and "git_commit_check" in note
        for note in sh_a.notes
    ), sh_a.notes
    assert mode_of("git_commit_check", load_bridge_config(sh_a.config_path)) == "enforce"

    # R13-N1(b): {"mode": "shadow", "enforceGates": ["dispatch_gate"], "gates": {"git_commit_check": "shadow"}}
    #            + --mode shadow removes dispatch_gate without silently promoting git_commit_check
    agy_b = tmp_path / "agy-r13-b"
    first_b = install_antigravity(source, antigravity_home=agy_b, mode="shadow")
    cfg_b = json.loads(first_b.config_path.read_text(encoding="utf-8"))
    cfg_b["mode"] = "shadow"
    cfg_b["enforceGates"] = ["dispatch_gate"]
    cfg_b["gates"] = {"git_commit_check": "shadow"}
    first_b.config_path.write_text(json.dumps(cfg_b, indent=2) + "\n", encoding="utf-8")

    sh_b = install_antigravity(source, antigravity_home=agy_b, mode="shadow")
    assert sh_b.mode == "shadow"
    assert sh_b.enforce_gates == ()
    assert sh_b.gates == {}
    assert mode_of("dispatch_gate", load_bridge_config(sh_b.config_path)) == "shadow"
    assert mode_of("git_commit_check", load_bridge_config(sh_b.config_path)) == "shadow"

    # R13-N1(c): plain {"mode": "off", "gates": {}} + --mode shadow and --reset still restore ("git_commit_check",)
    agy_c = tmp_path / "agy-r13-c"
    install_antigravity(source, antigravity_home=agy_c, mode="off")
    sh_c = install_antigravity(source, antigravity_home=agy_c, mode="shadow")
    assert sh_c.enforce_gates == ("git_commit_check",)
    assert mode_of("git_commit_check", load_bridge_config(sh_c.config_path)) == "enforce"

    reset_a = install_antigravity(source, antigravity_home=agy_a, reset=True)
    assert reset_a.enforce_gates == ("git_commit_check",)

    # R13-N3: --no-skills rules/AGENTS.md omits "Run `/pact-bootstrap`" from Step 2 and explains --no-skills
    agy_noskills = tmp_path / "agy-r13-noskills"
    res_noskills = install_antigravity(
        source, antigravity_home=agy_noskills, include_skills=False
    )
    rules_noskills = res_noskills.rules_path.read_text(encoding="utf-8")
    assert "Run `/pact-bootstrap`" not in rules_noskills
    assert "2. `/pact-bootstrap` was omitted for this install (`--no-skills`)" in rules_noskills
    assert len(rules_noskills.encode("utf-8")) <= MAX_RULE_BYTES

    # Default install WITH skills preserves Step 2 Run `/pact-bootstrap`
    agy_withskills = tmp_path / "agy-r13-withskills"
    res_withskills = install_antigravity(
        source, antigravity_home=agy_withskills, include_skills=True
    )
    rules_withskills = res_withskills.rules_path.read_text(encoding="utf-8")
    assert "2. Run `/pact-bootstrap` (or `/pact:pact-bootstrap`) as your first action" in rules_withskills
    assert len(rules_withskills.encode("utf-8")) <= MAX_RULE_BYTES


def test_r14_s3_wrapped_custom_skill_falls_back_to_dir_slug_for_display_title_frontmatter(
    tmp_path: Path,
) -> None:
    """R14-S3: >24,000-byte custom skills with display-title frontmatter names fall back to validated dir slug while honoring safe slugs."""
    import shutil

    from pact_harness.install.antigravity import _render_wrapped_skill_md

    source = pin_plugin_root()
    synth_plugin = tmp_path / "custom-plugin-r14-s3"
    shutil.copytree(source, synth_plugin, symlinks=True)

    oversized_body = "# Custom Skill Reference\n\n" + ("Detailed guidance line for wrapping.\n" * 800)
    assert len(oversized_body.encode("utf-8")) > MAX_SKILL_BODY_BYTES

    cases = [
        (
            "custom-guide",
            "---\nname: Custom Guide\ndescription: Custom display-title guide\n---\n\n"
            + oversized_body,
            "custom-guide",
        ),
        (
            "colon-guide",
            "---\nname: Custom: Guide\ndescription: Custom colon display-title guide\n---\n\n"
            + oversized_body,
            "colon-guide",
        ),
        (
            "slug-alias-dir",
            "---\nname: custom-valid-slug\ndescription: Safe slug alias skill\n---\n\n"
            + oversized_body,
            "custom-valid-slug",
        ),
        (
            "nonstring-name",
            "---\nname:\n  - First Title\n  - Second Title\ndescription: Non-string name fallback\n---\n\n"
            + oversized_body,
            "nonstring-name",
        ),
    ]

    for slug, content, _expected_name in cases:
        skill_dir = synth_plugin / "skills" / slug
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")

    agy_home = tmp_path / "agy-r14-s3"
    res = install_antigravity(synth_plugin, antigravity_home=agy_home)
    manifest = json.loads((res.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    wrapped_names = set(manifest["wrappedVendoredSkillNames"])

    for slug, original_content, expected_name in cases:
        assert slug in wrapped_names
        dest_dir = res.plugin_dir / "skills" / slug
        emitted_skill_md = (dest_dir / "SKILL.md").read_text(encoding="utf-8")
        assert len(emitted_skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
        front, body = split_frontmatter(emitted_skill_md)
        assert front["name"] == expected_name
        assert f'name: "{expected_name}"\n' in emitted_skill_md
        assert "references/full.md" in body
        full_ref = dest_dir / "references" / "full.md"
        assert full_ref.is_file()
        assert full_ref.read_text(encoding="utf-8") == original_content

    # Defense-in-depth: direct _render_wrapped_skill_md still rejects unsafe names
    with pytest.raises(AntigravityInstallError, match="unsafe skill name"):
        _render_wrapped_skill_md(
            name="Custom Guide",
            description="Unsafe direct caller",
            full_body=oversized_body,
            full_ref_rel="references/full.md",
        )


def test_r15_s4_workspace_pact_plugin_root_guidance_in_rules_and_wrapped_skill(
    tmp_path: Path,
) -> None:
    """R15-S4: workspace installs document PACT_PLUGIN_ROOT in rules/AGENTS.md and wrapped skills referencing ${PACT_PLUGIN_ROOT}, with zero host-path leaks."""
    source = pin_plugin_root()
    workspace = tmp_path / "ws-r15-s4"
    workspace.mkdir(parents=True, exist_ok=True)
    ws_res = install_antigravity(source, scope="workspace", target=workspace)

    # R71-Cold-S1: workspace install note separates Python import path AND PACT_PLUGIN_ROOT
    ws_checkout_notes = [n for n in ws_res.notes if "_CHECKOUT_SRC/pluginRoot" in n]
    assert ws_checkout_notes, ws_res.notes
    assert "AND" in ws_checkout_notes[0]
    assert "PACT_PLUGIN_ROOT" in ws_checkout_notes[0]
    assert "or set PYTHONPATH / PACT_PLUGIN_ROOT" not in ws_checkout_notes[0]

    # (a) rules/AGENTS.md documents PACT_PLUGIN_ROOT next to CLAUDE_CONFIG_DIR and stays <= MAX_RULE_BYTES
    expected_export_snippet = (
        'PACT_PLUGIN_ROOT="$(python3 -c \'from pact_harness.paths import resolve_plugin_root; '
        'p = resolve_plugin_root(); assert p; print(p)\')" && export PACT_PLUGIN_ROOT'
    )
    ws_rules = ws_res.rules_path.read_text(encoding="utf-8")
    assert len(ws_rules.encode("utf-8")) <= MAX_RULE_BYTES
    assert 'CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"' in ws_rules
    assert "**Workspace `${PACT_PLUGIN_ROOT}` scripts**" in ws_rules
    assert "SessionStart" in ws_rules
    assert "PACT plugin: ... (root: <path>)" in ws_rules
    assert "Plugin root:" not in ws_rules
    assert "resolve_plugin_root()" in ws_rules
    assert expected_export_snippet in ws_rules
    # R47-C-N1: workspace diagnostics direct operators to `agy plugin validate --strict .agents/plugins/pact`
    assert "agy plugin validate --strict .agents/plugins/pact" in ws_rules
    assert "global install and session activation record" in ws_rules
    assert "run `pact doctor --adapter antigravity` to inspect wired hooks" not in ws_rules

    # (b) wrapped pact-prune-memory/SKILL.md includes concise portable PACT_PLUGIN_ROOT note
    prune_skill_md = (
        ws_res.plugin_dir / "skills" / "pact-prune-memory" / "SKILL.md"
    ).read_text(encoding="utf-8")
    prune_full_md = (
        ws_res.plugin_dir / "skills" / "pact-prune-memory" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert len(prune_skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "${PACT_PLUGIN_ROOT}" in prune_full_md
    assert "Portable workspace note" in prune_skill_md
    assert "PACT_PLUGIN_ROOT" in prune_skill_md
    assert "PACT plugin: ... (root: <path>)" in prune_skill_md
    assert "Plugin root:" not in prune_skill_md
    assert "resolve_plugin_root()" in prune_skill_md
    assert expected_export_snippet in prune_skill_md

    # R56-C-N1 + COLD-R104-N1: docs/platforms/antigravity.md matches live SessionStart line & export snippet verbatim
    harness_root = paths.find_harness_root()
    assert harness_root is not None
    agy_doc = (harness_root / "docs" / "platforms" / "antigravity.md").read_text(
        encoding="utf-8"
    )
    assert "PACT plugin: ... (root: <path>)" in agy_doc
    assert "Plugin root:" not in agy_doc
    assert expected_export_snippet in agy_doc

    # COLD-R85-S1: Bundled hooks/**/*.py (excluding hooks/hooks.json) rewrite to
    # .agents/plugins/pact/hooks/... on workspace installs (and <installed_plugin_dir>/hooks/...
    # on global installs) when include_skills=True, so all 5 unwrapped hook-using commands
    # (pact-bootstrap, pact-impact, pact-next, pact-pause, pact-refresh) and pact-compact use
    # bundled hooks directly; truly unbundled scripts/* stay ${PACT_PLUGIN_ROOT}/scripts/* and
    # every workspace command skill (wrapped OR unwrapped) referencing ${PACT_PLUGIN_ROOT} emits
    # "Portable workspace note" while respecting MAX_SKILL_BODY_BYTES.
    compact_skill_md = (
        ws_res.plugin_dir / "skills" / "pact-compact" / "SKILL.md"
    ).read_text(encoding="utf-8")
    compact_full_md = (
        ws_res.plugin_dir / "skills" / "pact-compact" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert ".agents/plugins/pact/hooks/shared/session_journal.py" in compact_full_md
    assert ".agents/plugins/pact/hooks/shared/backlog.py" in compact_full_md
    assert ".agents/plugins/pact/skills/pact-coding-standards/scripts/lint-check.sh" in compact_full_md
    assert "{plugin_root}/" not in compact_full_md
    assert "${PACT_PLUGIN_ROOT}" not in compact_full_md
    assert "Portable workspace note" not in compact_skill_md

    for hook_cmd in ("pact-bootstrap", "pact-impact", "pact-next", "pact-pause", "pact-refresh"):
        cmd_skill_path = ws_res.plugin_dir / "skills" / hook_cmd / "SKILL.md"
        cmd_skill_md = cmd_skill_path.read_text(encoding="utf-8")
        assert len(cmd_skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES, hook_cmd
        assert ".agents/plugins/pact/hooks/shared/" in cmd_skill_md, hook_cmd
        assert "{plugin_root}/" not in cmd_skill_md, hook_cmd
        assert not (ws_res.plugin_dir / "skills" / hook_cmd / "references" / "full.md").exists(), hook_cmd
    for no_env_cmd in ("pact-bootstrap", "pact-impact", "pact-next", "pact-pin-memory"):
        no_env_md = (ws_res.plugin_dir / "skills" / no_env_cmd / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert "${PACT_PLUGIN_ROOT}" not in no_env_md, no_env_cmd
        assert "Portable workspace note" not in no_env_md, no_env_cmd
    for inline_note_cmd in ("pact-pause", "pact-refresh"):
        inline_md = (ws_res.plugin_dir / "skills" / inline_note_cmd / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert "${PACT_PLUGIN_ROOT}/scripts/review_scratch.py" in inline_md, inline_note_cmd
        assert "Portable workspace note" in inline_md, inline_note_cmd
        assert expected_export_snippet in inline_md, inline_note_cmd

    # Standalone `{plugin_root}/hooks` (e.g. sys.path.insert in pact-wrap-up) rewrites to bundled hooks dir
    ws_wrap_up_full = (
        ws_res.plugin_dir / "skills" / "pact-wrap-up" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert '".agents/plugins/pact/hooks"' in ws_wrap_up_full
    assert ".agents/plugins/pact/hooks/shared/session_journal.py" in ws_wrap_up_full
    assert "${PACT_PLUGIN_ROOT}/scripts/review_scratch.py" in ws_wrap_up_full
    assert "${PACT_PLUGIN_ROOT}/hooks" not in ws_wrap_up_full

    # Bundled workspace session_journal.py runs standalone with --help
    sj_probe = subprocess.run(
        [sys.executable, str(workspace / ".agents/plugins/pact/hooks/shared/session_journal.py"), "--help"],
        capture_output=True,
        text=True,
        cwd=str(workspace),
        timeout=15,
        check=False,
    )
    assert sj_probe.returncode == 0, (sj_probe.stdout, sj_probe.stderr)

    # Invariant across EVERY installed workspace command skill (wrapped OR unwrapped):
    # Portable workspace note appears iff emitted body references ${PACT_PLUGIN_ROOT}, and SKILL.md <= 24KB.
    for cmd_name in ws_res.command_skills:
        skill_md = (ws_res.plugin_dir / "skills" / cmd_name / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert len(skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES, cmd_name
        full_ref_path = ws_res.plugin_dir / "skills" / cmd_name / "references" / "full.md"
        if full_ref_path.is_file():
            emitted_body = full_ref_path.read_text(encoding="utf-8")
        else:
            emitted_body = skill_md
            # Strip the inline note itself when checking whether body commands need ${PACT_PLUGIN_ROOT}
            emitted_body = "\n".join(
                ln for ln in emitted_body.splitlines() if "> **Portable workspace note**:" not in ln
            )
        needs_env = "${PACT_PLUGIN_ROOT}" in emitted_body
        assert ("Portable workspace note" in skill_md) is needs_env, (cmd_name, needs_env)

    ws_orch_md = (ws_res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    assert "`{plugin_root}`" in ws_orch_md
    assert ".agents/plugins/pact/skills/pact-memory/scripts/cli.py" in ws_orch_md
    assert "{plugin_root}/" not in ws_orch_md

    # COLD-R91-S1 / COLD-R92-N1: Real workspace AND real global installs (with AND without
    # --no-skills) rewrite ALL {plugin_root}/hooks and {plugin_root}/commands/<name>.md refs
    # across agents/, skills/, protocols/, and reference/ with 0 host-path leaks on workspace
    # and all SKILL.md <= MAX_SKILL_BODY_BYTES.
    g_r91_home = tmp_path / "agy-cold91-s1-global"
    g_r91_res = install_antigravity(source, scope="global", antigravity_home=g_r91_home)
    src_resolved_str = str(source.resolve()).rstrip("/")
    for scope_lbl, res_obj in (("workspace", ws_res), ("global", g_r91_res)):
        pdir_r91 = res_obj.plugin_dir
        exp_base = (
            ".agents/plugins/pact"
            if scope_lbl == "workspace"
            else str(pdir_r91.resolve()).rstrip("/")
        )
        for sub_name in ("agents", "skills", "protocols", "reference"):
            sub_dir = pdir_r91 / sub_name
            if not sub_dir.is_dir():
                continue
            for md_p in sorted(sub_dir.rglob("*.md")):
                md_txt = md_p.read_text(encoding="utf-8")
                assert "{plugin_root}/hooks" not in md_txt, (scope_lbl, md_p)
                assert "{plugin_root}/commands" not in md_txt, (scope_lbl, md_p)
                if scope_lbl == "workspace":
                    assert src_resolved_str not in md_txt, (scope_lbl, md_p)
        for stub_p in sorted((pdir_r91 / "skills").glob("*/SKILL.md")):
            assert stub_p.stat().st_size <= MAX_SKILL_BODY_BYTES, (scope_lbl, stub_p)
        orch_r92 = (pdir_r91 / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
        assert f"{exp_base}/skills/pact-<name>/SKILL.md" in orch_r92, scope_lbl
        assert "{plugin_root}/commands/" not in orch_r92, scope_lbl
        assert "${PACT_PLUGIN_ROOT}/commands/" not in orch_r92, scope_lbl
        hh_full = (
            pdir_r91 / "skills" / "pact-handoff-harvest" / "references" / "full.md"
        ).read_text(encoding="utf-8")
        assert f"{exp_base}/hooks/shared/pact_harvest.py" in hh_full, scope_lbl
        assert f"sys.path.insert(0, '{exp_base}/hooks')" in hh_full, scope_lbl
        sr_proto = (pdir_r91 / "protocols" / "pact-state-recovery.md").read_text(encoding="utf-8")
        assert f"{exp_base}/hooks/shared/session_journal.py" in sr_proto, scope_lbl
        assert f'cd "{exp_base}/hooks"' in sr_proto, scope_lbl
        assert f"{exp_base}/skills/pact-<name>/SKILL.md" in sr_proto, scope_lbl
        pp_proto = (pdir_r91 / "protocols" / "pact-protocols.md").read_text(encoding="utf-8")
        assert f"{exp_base}/hooks/shared/session_journal.py" in pp_proto, scope_lbl
        assert f"{exp_base}/skills/pact-<name>/SKILL.md" in pp_proto, scope_lbl

    # COLD-R92-N1 (--no-skills): global and workspace --no-skills leave 0 {plugin_root}/commands/
    # across ALL installed Markdown files and rewrite agents/pact-orchestrator.md cleanly.
    g_ns_r92 = install_antigravity(
        source,
        scope="global",
        antigravity_home=tmp_path / "agy-cold92-n1-noskills",
        include_skills=False,
    )
    ws_ns_r92_dir = tmp_path / "ws-cold92-n1-noskills"
    ws_ns_r92_dir.mkdir()
    ws_ns_r92 = install_antigravity(
        source,
        scope="workspace",
        target=ws_ns_r92_dir,
        include_skills=False,
    )
    for ns_lbl, ns_res, exp_cmd_ref in (
        ("global-no-skills", g_ns_r92, f"{src_resolved_str}/commands/<name>.md"),
        ("workspace-no-skills", ws_ns_r92, "${PACT_PLUGIN_ROOT}/commands/<name>.md"),
    ):
        for md_p in sorted(ns_res.plugin_dir.rglob("*.md")):
            md_txt = md_p.read_text(encoding="utf-8")
            assert "{plugin_root}/commands/" not in md_txt, (ns_lbl, md_p)
            if ns_lbl == "workspace-no-skills":
                assert src_resolved_str not in md_txt, (ns_lbl, md_p)
        ns_orch = (ns_res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
        assert exp_cmd_ref in ns_orch, (ns_lbl, exp_cmd_ref)

    # Direct _relativize_plugin_refs check: bundled hooks/ & skills/.../scripts/ rewrite while
    # hooks/hooks.json, scripts/*, and bare `{plugin_root}` stay unbundled/literal.
    from pact_harness.install.antigravity import _relativize_plugin_refs

    v499_sample = (
        "Prose `{plugin_root}` stays literal; "
        'run "{plugin_root}/skills/pact-memory/scripts/cli.py" and '
        '"{plugin_root}/hooks/shared/session_journal.py" and '
        "sys.path.insert(0, '{plugin_root}/hooks') and "
        '"{plugin_root}/hooks/hooks.json" and '
        '"{plugin_root}/scripts/check_pin_caps.py" and '
        "[proto]({plugin_root}/protocols/pact-variety.md) and "
        "[cmd]({plugin_root}/commands/bootstrap.md) and "
        "read `{plugin_root}/commands/<name>.md`"
    )
    rel_v499_ws = _relativize_plugin_refs(
        v499_sample,
        source.resolve(),
        portable_workspace=True,
        include_skills=True,
        link_depth=2,
        command_stem_map={"bootstrap": "pact-bootstrap"},
    )
    assert "Prose `{plugin_root}` stays literal;" in rel_v499_ws
    assert '".agents/plugins/pact/skills/pact-memory/scripts/cli.py"' in rel_v499_ws
    assert '".agents/plugins/pact/hooks/shared/session_journal.py"' in rel_v499_ws
    assert "sys.path.insert(0, '.agents/plugins/pact/hooks')" in rel_v499_ws
    assert '"${PACT_PLUGIN_ROOT}/hooks/hooks.json"' in rel_v499_ws
    assert '"${PACT_PLUGIN_ROOT}/scripts/check_pin_caps.py"' in rel_v499_ws
    assert "[proto](../../protocols/pact-variety.md)" in rel_v499_ws
    assert "[cmd](../../skills/pact-bootstrap/SKILL.md)" in rel_v499_ws
    assert "read `.agents/plugins/pact/skills/pact-<name>/SKILL.md`" in rel_v499_ws
    assert "{plugin_root}/" not in rel_v499_ws

    rel_v499_uninstalled = _relativize_plugin_refs(
        "read `{plugin_root}/commands/<name>.md`",
        source.resolve(),
        portable_workspace=False,
        installed_plugin_dir=None,
        include_skills=True,
    )
    assert rel_v499_uninstalled == "read `skills/pact-<name>/SKILL.md`"

    rel_v499_ws_no_skills = _relativize_plugin_refs(
        v499_sample,
        source.resolve(),
        portable_workspace=True,
        include_skills=False,
    )
    assert '"${PACT_PLUGIN_ROOT}/hooks/shared/session_journal.py"' in rel_v499_ws_no_skills
    assert "sys.path.insert(0, '${PACT_PLUGIN_ROOT}/hooks')" in rel_v499_ws_no_skills
    assert ".agents/plugins/pact/hooks" not in rel_v499_ws_no_skills
    assert "read `${PACT_PLUGIN_ROOT}/commands/<name>.md`" in rel_v499_ws_no_skills
    assert "[cmd](${PACT_PLUGIN_ROOT}/commands/bootstrap.md)" in rel_v499_ws_no_skills

    fake_dest = tmp_path / "inst-v499-global"
    fake_dest.mkdir(parents=True, exist_ok=True)
    rel_v499_global = _relativize_plugin_refs(
        v499_sample,
        source.resolve(),
        portable_workspace=False,
        installed_plugin_dir=fake_dest,
        include_skills=True,
        link_depth=1,
        command_stem_map={"bootstrap": "pact-bootstrap"},
    )
    assert "Prose `{plugin_root}` stays literal;" in rel_v499_global
    assert f'"{fake_dest.resolve()}/skills/pact-memory/scripts/cli.py"' in rel_v499_global
    assert f'"{fake_dest.resolve()}/hooks/shared/session_journal.py"' in rel_v499_global
    assert f"sys.path.insert(0, '{fake_dest.resolve()}/hooks')" in rel_v499_global
    assert '"{plugin_root}/hooks/hooks.json"' in rel_v499_global
    assert '"{plugin_root}/scripts/check_pin_caps.py"' in rel_v499_global
    assert str(source.resolve()) not in rel_v499_global
    assert "[proto](../protocols/pact-variety.md)" in rel_v499_global
    assert "[cmd](../skills/pact-bootstrap/SKILL.md)" in rel_v499_global
    assert f"read `{fake_dest.resolve()}/skills/pact-<name>/SKILL.md`" in rel_v499_global

    rel_v499_global_no_skills = _relativize_plugin_refs(
        v499_sample,
        source.resolve(),
        portable_workspace=False,
        installed_plugin_dir=fake_dest,
        include_skills=False,
    )
    assert '"{plugin_root}/hooks/shared/session_journal.py"' in rel_v499_global_no_skills
    assert f"{fake_dest.resolve()}/hooks" not in rel_v499_global_no_skills
    assert f"read `{src_resolved_str}/commands/<name>.md`" in rel_v499_global_no_skills
    assert f"[cmd]({src_resolved_str}/commands/bootstrap.md)" in rel_v499_global_no_skills

    # Wrapped skill and wrapped/unwrapped commands: negative control, synthetic unwrapped
    # ${PACT_PLUGIN_ROOT} inline note, and borderline >24KB auto-wrap triggered by adding note.
    teams_skill_md = (
        ws_res.plugin_dir / "skills" / "pact-agent-teams" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "Portable workspace note" not in teams_skill_md

    no_root_src = tmp_path / "synth-no-root-cmd"
    (no_root_src / "agents").mkdir(parents=True)
    (no_root_src / "commands").mkdir(parents=True)
    (no_root_src / "hooks").mkdir(parents=True)
    (no_root_src / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (no_root_src / "agents" / "pact-orchestrator.md").write_text(
        "---\nname: pact-orchestrator\ndescription: orch\n---\nBody.\n", encoding="utf-8"
    )
    (no_root_src / "commands" / "plain-large.md").write_text(
        "---\ndescription: Plain large command\n---\n# Plain Large\n\n"
        + ("Plain prose mentioning `{plugin_root}` without slash paths.\n" * 600),
        encoding="utf-8",
    )
    (no_root_src / "commands" / "small-unbundled.md").write_text(
        "---\ndescription: Small unbundled command\n---\n# Small Unbundled\n\n"
        'Run `python3 "{plugin_root}/scripts/foo.py"`.\n',
        encoding="utf-8",
    )
    border_header = "---\nname: pact-border-note\ndescription: Borderline command\n---\n\n"
    border_prefix = '# Borderline Command\n\nRun `python3 "{plugin_root}/scripts/bar.py"`.\n\n'
    border_prefix_ws = border_prefix.replace("{plugin_root}", "${PACT_PLUGIN_ROOT}")
    pad_len = MAX_SKILL_BODY_BYTES - len((border_header + border_prefix_ws).encode("utf-8")) - 40
    assert pad_len > 0
    border_body = border_prefix + ("x" * (pad_len - 1)) + "\n"
    assert len((border_header + border_body.replace("{plugin_root}", "${PACT_PLUGIN_ROOT}")).encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    (no_root_src / "commands" / "border-note.md").write_text(
        "---\ndescription: Borderline command\n---\n" + border_body,
        encoding="utf-8",
    )
    no_root_ws = tmp_path / "ws-no-root-cmd"
    no_root_ws.mkdir(parents=True, exist_ok=True)
    no_root_res = install_antigravity(
        no_root_src, scope="workspace", target=no_root_ws, include_mcp=False
    )
    plain_skill_md = (
        no_root_res.plugin_dir / "skills" / "pact-plain-large" / "SKILL.md"
    ).read_text(encoding="utf-8")
    plain_full_md = (
        no_root_res.plugin_dir / "skills" / "pact-plain-large" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert "Portable workspace note" not in plain_skill_md
    assert "`{plugin_root}`" in plain_full_md
    assert "${PACT_PLUGIN_ROOT}" not in plain_full_md

    small_skill_md = (
        no_root_res.plugin_dir / "skills" / "pact-small-unbundled" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert not (
        no_root_res.plugin_dir / "skills" / "pact-small-unbundled" / "references" / "full.md"
    ).exists()
    assert len(small_skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert '"${PACT_PLUGIN_ROOT}/scripts/foo.py"' in small_skill_md
    assert "> **Portable workspace note**:" in small_skill_md

    border_skill_md = (
        no_root_res.plugin_dir / "skills" / "pact-border-note" / "SKILL.md"
    ).read_text(encoding="utf-8")
    border_full_md = (
        no_root_res.plugin_dir / "skills" / "pact-border-note" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert len(border_skill_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "> **Portable workspace note**:" in border_skill_md
    assert "references/full.md" in border_skill_md
    assert '"${PACT_PLUGIN_ROOT}/scripts/bar.py"' in border_full_md
    assert "> **Portable workspace note**:" not in border_full_md

    # Zero host-specific absolute paths anywhere inside .agents/plugins/pact/
    forbidden_host_paths = (
        str(source.resolve()),
        str(workspace.resolve()),
        str(tmp_path.resolve()),
    )
    for file_path in ws_res.plugin_dir.rglob("*"):
        if file_path.is_file():
            content = file_path.read_text(encoding="utf-8", errors="replace")
            for needle in forbidden_host_paths:
                assert needle not in content, f"leaked {needle!r} into {file_path}"

    # Global install omits workspace-specific PACT_PLUGIN_ROOT bullets/notes and keeps pact doctor diagnostics
    global_res = install_antigravity(
        source, scope="global", antigravity_home=tmp_path / "agy-global-r15-s4"
    )
    global_rules = global_res.rules_path.read_text(encoding="utf-8")
    assert len(global_rules.encode("utf-8")) <= MAX_RULE_BYTES
    assert "**Workspace `${PACT_PLUGIN_ROOT}` scripts**" not in global_rules
    assert "run `pact doctor --adapter antigravity` to inspect wired hooks," in global_rules
    assert "agy plugin validate --strict .agents/plugins/pact" not in global_rules
    global_prune_md = (
        global_res.plugin_dir / "skills" / "pact-prune-memory" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "Portable workspace note" not in global_prune_md
    global_sec_md = (
        global_res.plugin_dir / "agents" / "pact-secretary.md"
    ).read_text(encoding="utf-8")
    assert f"{global_res.plugin_dir.resolve()}/hooks/shared/session_journal.py" in global_sec_md
    assert str(source.resolve()) not in global_sec_md
    global_prune_full_md = (
        global_res.plugin_dir / "skills" / "pact-prune-memory" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert f"{global_res.plugin_dir.resolve()}/hooks/shared/session_journal.py" in global_prune_full_md
    assert "{plugin_root}/scripts/check_pin_caps.py" in global_prune_full_md
    assert str(source.resolve()) not in global_prune_full_md


def test_r55_r56_r64_skill_dir_refs_and_vendored_command_link_rewrites(
    tmp_path: Path,
) -> None:
    """R55-C-S1 / R56-S1 / R56-C-S1 / R64-Cold-N1: single-pass CLAUDE_SKILL_DIR rewrites and vendored command-link rewrites across global and workspace installs."""
    from pact_harness.install.antigravity import _render_wrapped_skill_md

    source = pin_plugin_root()
    workspace = tmp_path / "ws-r55-r56"
    workspace.mkdir(parents=True, exist_ok=True)
    ws_res = install_antigravity(source, scope="workspace", target=workspace)
    global_res = install_antigravity(
        source, scope="global", antigravity_home=tmp_path / "agy-global-r55-r56"
    )

    # (c) R55-C-S1: all ${CLAUDE_SKILL_DIR} & os.environ["CLAUDE_SKILL_DIR"] references in
    #     vendored skill Markdown (43 sites in pact-memory) are rewritten on both global and
    #     workspace installs, while non-.md scripts stay byte-identical to vendor.
    vendor_cli_bytes = (source / "skills" / "pact-memory" / "scripts" / "cli.py").read_bytes()
    for scope_label, install_res, expected_skill_dir in (
        ("workspace", ws_res, f".agents/plugins/{PLUGIN_NAME}/skills/pact-memory"),
        ("global", global_res, str(global_res.plugin_dir / "skills" / "pact-memory")),
    ):
        for md_file in sorted((install_res.plugin_dir / "skills").rglob("*.md")):
            md_text = md_file.read_text(encoding="utf-8")
            assert "CLAUDE_SKILL_DIR" not in md_text, (scope_label, md_file)
            assert "${CLAUDE_PLUGIN_ROOT}" not in md_text, (scope_label, md_file)
        mem_full = (
            install_res.plugin_dir / "skills" / "pact-memory" / "references" / "full.md"
        ).read_text(encoding="utf-8")
        mem_patterns = (
            install_res.plugin_dir
            / "skills"
            / "pact-memory"
            / "references"
            / "memory-patterns.md"
        ).read_text(encoding="utf-8")
        expected_cli_ref = f"{expected_skill_dir}/scripts/cli.py"
        assert mem_full.count(expected_cli_ref) == 24, (scope_label, mem_full.count(expected_cli_ref))
        assert expected_skill_dir in mem_full
        assert mem_patterns.count(expected_cli_ref) == 15, (
            scope_label,
            mem_patterns.count(expected_cli_ref),
        )
        assert mem_patterns.count(f"SKILL_DIR = {json.dumps(expected_skill_dir)}") == 3, scope_label
        installed_cli_bytes = (
            install_res.plugin_dir / "skills" / "pact-memory" / "scripts" / "cli.py"
        ).read_bytes()
        assert installed_cli_bytes == vendor_cli_bytes, scope_label

    # Borderline vendored skill crossing 24,000 bytes AFTER ${CLAUDE_SKILL_DIR} expansion wraps cleanly
    import shutil

    border_src = tmp_path / "r55-border-src"
    shutil.copytree(source, border_src, symlinks=True)
    border_skill_dir = border_src / "skills" / "r55-border-skill"
    border_skill_dir.mkdir(parents=True)
    border_prefix = (
        "---\nname: r55-border-skill\ndescription: Borderline skill-dir expansion\n---\n\n"
        "# Border Skill\n\n"
        'Run `python3 "${CLAUDE_SKILL_DIR}/scripts/tool.py"`.\n\n'
    )
    border_pad = MAX_SKILL_BODY_BYTES - len(border_prefix.encode("utf-8")) - 10
    border_md_text = border_prefix + ("b" * border_pad) + "\n"
    assert len(border_md_text.encode("utf-8")) < MAX_SKILL_BODY_BYTES
    (border_skill_dir / "SKILL.md").write_text(border_md_text, encoding="utf-8")

    # (d) R56-S1: single-pass _rewrite_skill_dir_refs never re-scans replacement text
    #     (prevents quote breakout / recursive expansion when destination contains
    #     quotes, $CLAUDE_PLUGIN_ROOT, $CLAUDE_SKILL_DIR, or backslashes).
    from pact_harness.install.antigravity import (
        _extract_gfm_heading_anchors,
        _rewrite_skill_dir_refs,
    )

    adversarial_dest = Path(
        '/tmp/x");import os;os.system("id");#/$CLAUDE_PLUGIN_ROOT/$CLAUDE_SKILL_DIR/\\1/agy'
    )
    expected_adv_skill = str(adversarial_dest / "skills" / "pact-memory")
    expected_adv_root = str(adversarial_dest)
    adv_sample = (
        'SKILL_DIR_DQ = os.environ["CLAUDE_SKILL_DIR"]\n'
        "SKILL_DIR_SQ = os.environ['CLAUDE_SKILL_DIR']\n"
        'CMD = python3 "${CLAUDE_SKILL_DIR}/scripts/cli.py"\n'
        'ROOT = "${CLAUDE_PLUGIN_ROOT}/hooks"\n'
        "BARE = $CLAUDE_SKILL_DIR/a $CLAUDE_PLUGIN_ROOT/b\n"
        "UNTOUCHED = $CLAUDE_SKILL_DIR_EXTRA $CLAUDE_PLUGIN_ROOT_EXTRA\n"
    )
    adv_out = _rewrite_skill_dir_refs(
        adv_sample,
        skill_name="pact-memory",
        destination=adversarial_dest,
        scope="global",
    )
    adv_lines = adv_out.splitlines()
    assert adv_lines[0].startswith("SKILL_DIR_DQ = ")
    assert ast.literal_eval(adv_lines[0].split(" = ", 1)[1]) == expected_adv_skill
    assert adv_lines[1].startswith("SKILL_DIR_SQ = ")
    assert ast.literal_eval(adv_lines[1].split(" = ", 1)[1]) == expected_adv_skill
    assert adv_lines[2] == f'CMD = python3 "{expected_adv_skill}/scripts/cli.py"'
    assert adv_lines[3] == f'ROOT = "{expected_adv_root}/hooks"'
    assert adv_lines[4] == f"BARE = {expected_adv_skill}/a {expected_adv_root}/b"
    assert adv_lines[5] == "UNTOUCHED = $CLAUDE_SKILL_DIR_EXTRA $CLAUDE_PLUGIN_ROOT_EXTRA"

    # R64-Cold-N1: explicit resolved_plugin_root maps ${CLAUDE_PLUGIN_ROOT} to the
    # vendored plugin root on global installs and to portable ${PACT_PLUGIN_ROOT}
    # on workspace installs (zero host-path leak).
    vendored_root = Path("/opt/vendored/pact-plugin")
    adv_global_root = _rewrite_skill_dir_refs(
        adv_sample,
        skill_name="pact-memory",
        destination=adversarial_dest,
        scope="global",
        resolved_plugin_root=vendored_root,
    ).splitlines()
    assert adv_global_root[2] == f'CMD = python3 "{expected_adv_skill}/scripts/cli.py"'
    assert adv_global_root[3] == f'ROOT = "{vendored_root}/hooks"'
    assert adv_global_root[4] == f"BARE = {expected_adv_skill}/a {vendored_root}/b"

    adv_ws_root = _rewrite_skill_dir_refs(
        adv_sample,
        skill_name="pact-memory",
        destination=adversarial_dest,
        scope="workspace",
        resolved_plugin_root=vendored_root,
    ).splitlines()
    expected_ws_skill = f".agents/plugins/{PLUGIN_NAME}/skills/pact-memory"
    assert adv_ws_root[2] == f'CMD = python3 "{expected_ws_skill}/scripts/cli.py"'
    assert adv_ws_root[3] == 'ROOT = "${PACT_PLUGIN_ROOT}/hooks"'
    assert adv_ws_root[4] == f"BARE = {expected_ws_skill}/a ${{PACT_PLUGIN_ROOT}}/b"
    assert str(vendored_root) not in "\n".join(adv_ws_root)

    # (e) R56-C-S1: non-wrapped and wrapped vendored skills rewrite upstream
    #     ../../commands/<stem>.md and ../../../commands/<stem>.md links at every depth,
    #     with Step-8c split-skill #anchor retargeting and zero double-prefixing.
    small_vend_dir = border_src / "skills" / "r56-small-vend"
    (small_vend_dir / "references" / "sub").mkdir(parents=True)
    (small_vend_dir / "SKILL.md").write_text(
        "---\nname: r56-small-vend\ndescription: Small vendored command link check\n---\n\n"
        "# Small Vendored\n\n"
        "See [PR](../../commands/peer-review.md#cold-reviewer-lane) and "
        "[Orch](../../commands/orchestrate.md) and [Unknown](../../commands/nonexistent.md).\n"
        "Inline `[Code](../../commands/orchestrate.md)` stays literal.\n\n"
        "```markdown\n"
        "[Fence](../../commands/orchestrate.md)\n"
        "```\n",
        encoding="utf-8",
    )
    (small_vend_dir / "references" / "guide.md").write_text(
        "# Small Guide\n\n"
        "See [Orch](../../../commands/orchestrate.md) and "
        "[PR](../../../commands/peer-review.md#cold-reviewer-lane).\n",
        encoding="utf-8",
    )
    (small_vend_dir / "references" / "sub" / "deep.md").write_text(
        "# Deep Guide\n\nSee [Orch](../../../../commands/orchestrate.md).\n",
        encoding="utf-8",
    )

    wrapped_vend_dir = border_src / "skills" / "r56-wrapped-vend"
    (wrapped_vend_dir / "references").mkdir(parents=True)
    wrapped_vend_prefix = (
        "---\nname: r56-wrapped-vend\ndescription: Wrapped vendored command link check\n---\n\n"
        "# Wrapped Vendored\n\n"
        "See [PR](../../commands/peer-review.md#cold-reviewer-lane) and "
        "[Orch](../../commands/orchestrate.md).\n\n"
    )
    (wrapped_vend_dir / "SKILL.md").write_text(
        wrapped_vend_prefix + ("w" * (MAX_SKILL_BODY_BYTES + 200)) + "\n",
        encoding="utf-8",
    )
    (wrapped_vend_dir / "references" / "guide.md").write_text(
        "# Wrapped Guide\n\n"
        "See [Orch](../../../commands/orchestrate.md) and "
        "[PR](../../../commands/peer-review.md#cold-reviewer-lane).\n",
        encoding="utf-8",
    )
    (wrapped_vend_dir / "sibling.md").write_text(
        "# Wrapped Sibling\n\nSee [Orch](../../commands/orchestrate.md).\n",
        encoding="utf-8",
    )

    border_res = install_antigravity(
        border_src, scope="global", antigravity_home=tmp_path / "r55-border-agy-long-prefix"
    )
    border_stub = (
        border_res.plugin_dir / "skills" / "r55-border-skill" / "SKILL.md"
    ).read_text(encoding="utf-8")
    border_full = (
        border_res.plugin_dir / "skills" / "r55-border-skill" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert len(border_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "CLAUDE_SKILL_DIR" not in border_stub
    assert "CLAUDE_SKILL_DIR" not in border_full
    assert (
        str(border_res.plugin_dir / "skills" / "r55-border-skill" / "scripts" / "tool.py")
        in border_full
    )
    assert (
        f"> **Full instructions ({len(border_full.encode('utf-8')):,} bytes)**:" in border_stub
    )

    # Verify R56-C-S1 non-wrapped vendored skill rewrites, anchor retargeting, and disk resolution
    inst_small = border_res.plugin_dir / "skills" / "r56-small-vend"
    small_skill_md = (inst_small / "SKILL.md").read_text(encoding="utf-8")
    assert "[PR](../pact-peer-review/references/full.md#cold-reviewer-lane)" in small_skill_md
    assert "[Orch](../pact-orchestrate/SKILL.md)" in small_skill_md
    assert "[Unknown](../../commands/nonexistent.md)" in small_skill_md
    assert "`[Code](../../commands/orchestrate.md)`" in small_skill_md
    assert "[Fence](../../commands/orchestrate.md)" in small_skill_md
    small_pr_target = (inst_small / "../pact-peer-review/references/full.md").resolve()
    assert small_pr_target.is_file()
    assert "cold-reviewer-lane" in _extract_gfm_heading_anchors(
        small_pr_target.read_text(encoding="utf-8")
    )
    assert (inst_small / "../pact-orchestrate/SKILL.md").resolve().is_file()

    small_guide_md = (inst_small / "references" / "guide.md").read_text(encoding="utf-8")
    assert "[Orch](../../pact-orchestrate/SKILL.md)" in small_guide_md
    assert "[PR](../../pact-peer-review/references/full.md#cold-reviewer-lane)" in small_guide_md
    assert "commands/" not in small_guide_md
    assert (inst_small / "references" / "../../pact-orchestrate/SKILL.md").resolve().is_file()
    assert (
        (inst_small / "references" / "../../pact-peer-review/references/full.md")
        .resolve()
        .is_file()
    )

    small_deep_md = (inst_small / "references" / "sub" / "deep.md").read_text(encoding="utf-8")
    assert "[Orch](../../../pact-orchestrate/SKILL.md)" in small_deep_md
    assert (
        (inst_small / "references" / "sub" / "../../../pact-orchestrate/SKILL.md")
        .resolve()
        .is_file()
    )

    # Verify R56-C-S1 wrapped vendored skill stub, full.md, references/guide.md, and sibling.md
    inst_wrapped = border_res.plugin_dir / "skills" / "r56-wrapped-vend"
    wrapped_stub_md = (inst_wrapped / "SKILL.md").read_text(encoding="utf-8")
    wrapped_full_md = (inst_wrapped / "references" / "full.md").read_text(encoding="utf-8")
    assert len(wrapped_stub_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert (
        f"> **Full instructions ({len(wrapped_full_md.encode('utf-8')):,} bytes)**:"
        in wrapped_stub_md
    )
    assert "[PR](../pact-peer-review/references/full.md#cold-reviewer-lane)" in wrapped_stub_md
    assert "[PR](../../pact-peer-review/references/full.md#cold-reviewer-lane)" in wrapped_full_md
    assert "[Orch](../../pact-orchestrate/SKILL.md)" in wrapped_full_md
    assert "../../../pact-peer-review" not in wrapped_full_md
    assert "commands/" not in wrapped_full_md
    wrapped_pr_target = (
        inst_wrapped / "references" / "../../pact-peer-review/references/full.md"
    ).resolve()
    assert wrapped_pr_target.is_file()
    assert "cold-reviewer-lane" in _extract_gfm_heading_anchors(
        wrapped_pr_target.read_text(encoding="utf-8")
    )
    assert (inst_wrapped / "references" / "../../pact-orchestrate/SKILL.md").resolve().is_file()

    wrapped_guide_md = (inst_wrapped / "references" / "guide.md").read_text(encoding="utf-8")
    assert "[Orch](../../pact-orchestrate/SKILL.md)" in wrapped_guide_md
    assert "[PR](../../pact-peer-review/references/full.md#cold-reviewer-lane)" in wrapped_guide_md
    assert "commands/" not in wrapped_guide_md

    wrapped_sibling_md = (inst_wrapped / "sibling.md").read_text(encoding="utf-8")
    assert "[Orch](../pact-orchestrate/SKILL.md)" in wrapped_sibling_md
    assert (inst_wrapped / "../pact-orchestrate/SKILL.md").resolve().is_file()

    # Extreme description with portable_plugin_root_note=True still strictly respects <= 24,000 bytes
    extreme_wrapped = _render_wrapped_skill_md(
        name="pact-prune-memory",
        description="A" * 25_000,
        full_body="# Prune\n\n" + ("${PACT_PLUGIN_ROOT}/scripts/x.py\n" * 900),
        full_ref_rel="references/full.md",
        portable_plugin_root_note=True,
    )
    assert len(extreme_wrapped.encode("utf-8")) <= MAX_SKILL_BODY_BYTES


def test_r64_r65_r66_bundled_hooks_standalone_cli_and_lifecycle(
    tmp_path: Path,
) -> None:
    """R64-C-B1 / R65-Cold-S2 / NIT-R66-01 / R80-Cold-N1 / R81-Cold-N3: bundled hooks/**/*.py standalone CLI, lazy creation, manifest validation, symlink refusal, and --no-skills/uninstall lifecycle."""
    import shutil

    source = pin_plugin_root()
    workspace = tmp_path / "ws-r64-hooks"
    workspace.mkdir(parents=True, exist_ok=True)
    ws_res = install_antigravity(source, scope="workspace", target=workspace)
    ws_rules = ws_res.rules_path.read_text(encoding="utf-8")
    global_res = install_antigravity(
        source, scope="global", antigravity_home=tmp_path / "agy-global-r64-hooks"
    )
    global_rules = global_res.rules_path.read_text(encoding="utf-8")

    # (f) R64-C-B1: bundled hooks/**/*.py enables standalone copied skills/pact-memory/scripts/cli.py
    #     execution on BOTH global and workspace installs without PYTHONPATH, with strict manifest
    #     tracking, lazy creation, --no-skills pruning, destination symlink refusal, and uninstall cleanup.
    for scope_label, install_res in (("workspace", ws_res), ("global", global_res)):
        inst_hooks = install_res.plugin_dir / "hooks"
        assert inst_hooks.is_dir() and not inst_hooks.is_symlink(), scope_label
        assert (inst_hooks / "pin_caps.py").is_file(), scope_label
        assert (inst_hooks / "shared" / "__init__.py").is_file(), scope_label
        assert not (inst_hooks / "hooks.json").exists(), scope_label

        actual_hook_files: list[str] = []
        for entry in sorted(inst_hooks.rglob("*")):
            assert not entry.is_symlink(), (scope_label, entry)
            assert "__pycache__" not in entry.parts, (scope_label, entry)
            if entry.is_file():
                assert entry.suffix == ".py", (scope_label, entry)
                actual_hook_files.append(entry.relative_to(inst_hooks).as_posix())
        actual_hook_files.sort()
        assert "pin_caps.py" in actual_hook_files
        assert "shared/__init__.py" in actual_hook_files

        inst_manifest = json.loads(
            (install_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
        )
        assert inst_manifest["bundledHooks"] == actual_hook_files, scope_label

        # Execute the copied pact-memory CLI standalone (no PYTHONPATH to repo/vendor!)
        cli_script = install_res.plugin_dir / "skills" / "pact-memory" / "scripts" / "cli.py"
        assert cli_script.is_file()
        iso_home = tmp_path / f"r64-b1-home-{scope_label}"
        iso_pact = tmp_path / f"r64-b1-pact-{scope_label}"
        iso_cwd = tmp_path / f"r64-b1-cwd-{scope_label}"
        iso_home.mkdir()
        iso_pact.mkdir()
        iso_cwd.mkdir()
        clean_env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(iso_home),
            "PACT_HOME": str(iso_pact),
            "CLAUDE_CONFIG_DIR": str(iso_pact),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc_help = subprocess.run(
            [sys.executable, str(cli_script), "--help"],
            cwd=str(iso_cwd),
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_help.returncode == 0, (scope_label, proc_help.stdout, proc_help.stderr)
        assert "ModuleNotFoundError" not in proc_help.stderr
        assert "usage:" in proc_help.stdout.lower()

        proc_status = subprocess.run(
            [sys.executable, str(cli_script), "status"],
            cwd=str(iso_cwd),
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_status.returncode == 0, (scope_label, proc_status.stdout, proc_status.stderr)
        assert "ModuleNotFoundError" not in proc_status.stderr
        assert "Traceback" not in proc_status.stderr
        status_payload = json.loads(proc_status.stdout)
        assert isinstance(status_payload, dict)

        proc_pf = subprocess.run(
            [sys.executable, str(cli_script), "project-file"],
            cwd=str(iso_cwd),
            env=clean_env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_pf.returncode in (0, 3), (scope_label, proc_pf.stdout, proc_pf.stderr)
        assert "ModuleNotFoundError" not in proc_pf.stderr
        assert "Traceback" not in proc_pf.stderr

    # Minimal synthetic plugin with ZERO .py files under hooks/ must NOT create empty <dest>/hooks/
    min_src = tmp_path / "r64-b1-minimal-src"
    (min_src / "hooks").mkdir(parents=True)
    (min_src / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (min_src / "agents").mkdir()
    (min_src / "agents" / "pact-backend-coder.md").write_text(
        "---\nname: pact-backend-coder\ndescription: coder\n---\nBody\n",
        encoding="utf-8",
    )
    (min_src / "skills" / "demo-skill").mkdir(parents=True)
    (min_src / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: demo\n---\nDemo\n",
        encoding="utf-8",
    )
    min_res = install_antigravity(
        min_src,
        scope="global",
        antigravity_home=tmp_path / "agy-r64-b1-minimal",
        include_mcp=False,
        include_skills=True,
    )
    assert not (min_res.plugin_dir / "hooks").exists()
    min_manifest = json.loads(
        (min_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )
    assert min_manifest["bundledHooks"] == []
    # NIT-R66-01 U08b + R80-Cold-N1 + R81-Cold-N3: minimal plugin lacking protocols/, reference/,
    # and .py hooks omits all bundled-dir mentions cleanly with zero dangling comma.
    min_rules = min_res.rules_path.read_text(encoding="utf-8")
    assert "1 skill, and 6 lifecycle hooks in `hooks.json`." in min_rules
    assert "bundled `protocols/`" not in min_rules
    assert "`reference/`" not in min_rules
    assert "and `hooks/`" not in min_rules

    # Lifecycle: manifest corruption fail-closed, destination symlink refusal, --no-skills pruning,
    # and uninstall cleanup preserving user-added files under hooks/.
    lifecycle_home = tmp_path / "agy-r64-b1-lifecycle"
    lifecycle_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=lifecycle_home,
        include_mcp=False,
        include_skills=True,
    )
    lc_hooks = lifecycle_res.plugin_dir / "hooks"
    user_hook_note = lc_hooks / "user_note.txt"
    user_hook_note.write_text("keep me\n", encoding="utf-8")

    lc_manifest_path = lifecycle_res.plugin_dir / ".pact-antigravity.json"
    orig_manifest_text = lc_manifest_path.read_text(encoding="utf-8")
    for bad_bundled_hooks in ("shared/a.py", True, {"a": 1}, [123], ["../escape.py"], ["/abs.py"]):
        tampered = json.loads(orig_manifest_text)
        tampered["bundledHooks"] = bad_bundled_hooks
        lc_manifest_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match="bundledHooks"):
            preflight_install_destination(
                scope="global",
                plugin_root=source,
                antigravity_home=lifecycle_home,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError, match="bundledHooks"):
            install_antigravity(
                source,
                scope="global",
                antigravity_home=lifecycle_home,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError, match="bundledHooks"):
            uninstall_antigravity(scope="global", antigravity_home=lifecycle_home)
        assert (lc_hooks / "pin_caps.py").is_file()
        assert user_hook_note.read_text(encoding="utf-8") == "keep me\n"
    lc_manifest_path.write_text(orig_manifest_text, encoding="utf-8")

    # Planted destination symlink at top-level hooks/ (NIT-R65-01 T13) and hooks/shared refuses preflight & install
    decoy_dir = tmp_path / "r64-b1-decoy-dir"
    decoy_dir.mkdir()
    saved_hooks = tmp_path / "r65-t13-saved-hooks"
    shutil.move(str(lc_hooks), str(saved_hooks))
    lc_hooks.symlink_to(decoy_dir, target_is_directory=True)
    try:
        with pytest.raises(AntigravityInstallError, match="symlink"):
            preflight_install_destination(
                scope="global",
                plugin_root=source,
                antigravity_home=lifecycle_home,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError, match="symlink"):
            install_antigravity(
                source,
                scope="global",
                antigravity_home=lifecycle_home,
                include_mcp=False,
                include_skills=True,
            )
        assert list(decoy_dir.iterdir()) == []
    finally:
        lc_hooks.unlink()
        shutil.move(str(saved_hooks), str(lc_hooks))

    saved_shared = tmp_path / "r64-b1-saved-shared"
    shutil.move(str(lc_hooks / "shared"), str(saved_shared))
    (lc_hooks / "shared").symlink_to(decoy_dir, target_is_directory=True)
    try:
        with pytest.raises(AntigravityInstallError, match="symlink"):
            preflight_install_destination(
                scope="global",
                plugin_root=source,
                antigravity_home=lifecycle_home,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError, match="symlink"):
            install_antigravity(
                source,
                scope="global",
                antigravity_home=lifecycle_home,
                include_mcp=False,
                include_skills=True,
            )
    finally:
        (lc_hooks / "shared").unlink()
        shutil.move(str(saved_shared), str(lc_hooks / "shared"))

    # --no-skills reinstall prunes tracked bundledHooks while preserving user_note.txt
    noskills_lc_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=lifecycle_home,
        include_mcp=False,
        include_skills=False,
    )
    assert not (lc_hooks / "pin_caps.py").exists()
    assert not (lc_hooks / "shared").exists()
    assert user_hook_note.read_text(encoding="utf-8") == "keep me\n"
    assert json.loads(lc_manifest_path.read_text(encoding="utf-8"))["bundledHooks"] == []
    # R65-Cold-S2 + R80-Cold-N1: Packaged artifacts mentions bundled reference/ and hooks/ only when bundled
    assert "bundled `protocols/`, `reference/`, and `hooks/` (`.py` support modules)" in ws_rules
    assert "bundled `protocols/`, `reference/`, and `hooks/` (`.py` support modules)" in global_rules
    noskills_rules = noskills_lc_res.rules_path.read_text(encoding="utf-8")
    assert len(noskills_rules.encode("utf-8")) <= MAX_RULE_BYTES
    assert (
        "bundled `protocols/` and `reference/`, and 6 lifecycle hooks in `hooks.json`."
        in noskills_rules
    )
    assert "and `hooks/`" not in noskills_rules

    # Re-enable skills, then uninstall: removes bundled hooks while preserving user_note.txt
    install_antigravity(
        source,
        scope="global",
        antigravity_home=lifecycle_home,
        include_mcp=False,
        include_skills=True,
    )
    assert (lc_hooks / "pin_caps.py").is_file()
    uninstall_antigravity(scope="global", antigravity_home=lifecycle_home)
    assert not (lc_hooks / "pin_caps.py").exists()
    assert not (lc_hooks / "shared").exists()
    assert user_hook_note.read_text(encoding="utf-8") == "keep me\n"

    # Clean uninstall without user files removes hooks/ and plugin_dir completely
    clean_home = tmp_path / "agy-r64-b1-clean"
    clean_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=clean_home,
        include_mcp=False,
        include_skills=True,
    )
    assert (clean_res.plugin_dir / "hooks" / "pin_caps.py").is_file()
    uninstall_antigravity(scope="global", antigravity_home=clean_home)
    assert not clean_res.plugin_dir.exists()


def test_r65_c_b1_and_nit_r65_01_hooks_pycache_cleanup_and_upgrade_shrink(
    tmp_path: Path,
) -> None:
    """R65-C-B1 / NIT-R65-01 / NIT-R66-01 U06: runtime __pycache__ cleanup, symlinked __pycache__ refusal, and hooks upgrade-shrink / zero-.py upgrade."""
    source = pin_plugin_root()

    # (g) R65-C-B1: runtime __pycache__ created by running installed skills/pact-memory/scripts/cli.py
    #     WITHOUT PYTHONDONTWRITEBYTECODE=1 must be cleaned cleanly on uninstall and --no-skills so
    #     subsequent install / --reset restores all 34 skills including pact-memory, while user files
    #     and symlinks inside __pycache__ are neither deleted nor followed.
    def _run_installed_memory_cli_with_pycache(plugin_dir: Path, tag: str) -> None:
        cli_py = plugin_dir / "skills" / "pact-memory" / "scripts" / "cli.py"
        assert cli_py.is_file()
        iso_home = tmp_path / f"r65-b1-home-{tag}"
        iso_pact = tmp_path / f"r65-b1-pact-{tag}"
        iso_cwd = tmp_path / f"r65-b1-cwd-{tag}"
        iso_home.mkdir(exist_ok=True)
        iso_pact.mkdir(exist_ok=True)
        iso_cwd.mkdir(exist_ok=True)
        env_with_pyc = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(iso_home),
            "PACT_HOME": str(iso_pact),
            "CLAUDE_CONFIG_DIR": str(iso_pact),
        }
        assert "PYTHONDONTWRITEBYTECODE" not in env_with_pyc
        for args in (("--help",), ("status",)):
            proc = subprocess.run(
                [sys.executable, str(cli_py), *args],
                cwd=str(iso_cwd),
                env=env_with_pyc,
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, (tag, args, proc.stdout, proc.stderr)
            assert "ModuleNotFoundError" not in proc.stderr

    # (g1) uninstall -> fresh reinstall & --reset restore all 34 skills including pact-memory
    r65_u_home = tmp_path / "agy-r65-b1-uninstall"
    r65_u_res = install_antigravity(
        source, scope="global", antigravity_home=r65_u_home, include_mcp=False, include_skills=True
    )
    _run_installed_memory_cli_with_pycache(r65_u_res.plugin_dir, "uninstall")
    assert list(
        (r65_u_res.plugin_dir / "skills" / "pact-memory" / "scripts" / "__pycache__").glob("*.pyc")
    )
    assert list((r65_u_res.plugin_dir / "hooks" / "shared" / "__pycache__").glob("*.pyc"))
    shim_cache = r65_u_res.plugin_dir / "scripts" / "__pycache__"
    shim_cache.mkdir(exist_ok=True)
    (shim_cache / "pact-hook.cpython-312.pyc").write_bytes(b"pyc")
    uninstall_antigravity(scope="global", antigravity_home=r65_u_home)
    assert not (r65_u_res.plugin_dir / "hooks").exists()
    assert not (r65_u_res.plugin_dir / "skills" / "pact-memory").exists()
    assert not r65_u_res.plugin_dir.exists()

    r65_reinst = install_antigravity(
        source, scope="global", antigravity_home=r65_u_home, include_mcp=False, include_skills=True
    )
    assert len(r65_reinst.vendored_skills) + len(r65_reinst.command_skills) == 34
    assert "pact-memory" in r65_reinst.vendored_skills
    assert r65_reinst.skipped_skills == ()
    _run_installed_memory_cli_with_pycache(r65_reinst.plugin_dir, "reset")
    r65_reset = install_antigravity(
        source,
        scope="global",
        antigravity_home=r65_u_home,
        reset=True,
        include_mcp=False,
        include_skills=True,
    )
    assert len(r65_reset.vendored_skills) + len(r65_reset.command_skills) == 34
    assert "pact-memory" in r65_reset.vendored_skills
    assert r65_reset.skipped_skills == ()

    # (g2) --no-skills removes hooks/ and skills/pact-memory/ despite __pycache__, and re-enabling restores 34 skills
    r65_ns_home = tmp_path / "agy-r65-b1-noskills"
    r65_ns_res = install_antigravity(
        source, scope="global", antigravity_home=r65_ns_home, include_mcp=False, include_skills=True
    )
    _run_installed_memory_cli_with_pycache(r65_ns_res.plugin_dir, "noskills")
    assert list(
        (r65_ns_res.plugin_dir / "skills" / "pact-memory" / "scripts" / "__pycache__").glob("*.pyc")
    )
    assert list((r65_ns_res.plugin_dir / "hooks" / "shared" / "__pycache__").glob("*.pyc"))
    install_antigravity(
        source, scope="global", antigravity_home=r65_ns_home, include_mcp=False, include_skills=False
    )
    assert not (r65_ns_res.plugin_dir / "hooks").exists()
    assert not (r65_ns_res.plugin_dir / "skills" / "pact-memory").exists()
    assert not (r65_ns_res.plugin_dir / "skills").exists()
    r65_ns_restored = install_antigravity(
        source, scope="global", antigravity_home=r65_ns_home, include_mcp=False, include_skills=True
    )
    assert len(r65_ns_restored.vendored_skills) + len(r65_ns_restored.command_skills) == 34
    assert "pact-memory" in r65_ns_restored.vendored_skills
    assert r65_ns_restored.skipped_skills == ()

    # (g3) User file and symlinks inside __pycache__ (and sibling .pyc symlink) are preserved & never followed
    r65_safe_home = tmp_path / "agy-r65-b1-safety"
    r65_safe_res = install_antigravity(
        source, scope="global", antigravity_home=r65_safe_home, include_mcp=False, include_skills=True
    )
    _run_installed_memory_cli_with_pycache(r65_safe_res.plugin_dir, "safety")
    mem_scripts = r65_safe_res.plugin_dir / "skills" / "pact-memory" / "scripts"
    mem_pycache = mem_scripts / "__pycache__"
    outside_pyc = tmp_path / "r65-b1-outside.pyc"
    outside_pyc.write_text("DO_NOT_DELETE\n", encoding="utf-8")
    user_keep = mem_pycache / "user_keep.txt"
    user_keep.write_text("user-owned\n", encoding="utf-8")
    sym_cache_pyc = mem_pycache / "cli.cpython-999.pyc"
    sym_cache_pyc.symlink_to(outside_pyc)
    sym_sib_pyc = mem_scripts / "cli.pyc"
    sym_sib_pyc.symlink_to(outside_pyc)
    uninstall_antigravity(scope="global", antigravity_home=r65_safe_home)
    assert not (mem_scripts / "cli.py").exists()
    assert user_keep.read_text(encoding="utf-8") == "user-owned\n"
    assert sym_cache_pyc.is_symlink()
    assert sym_sib_pyc.is_symlink()
    assert outside_pyc.read_text(encoding="utf-8") == "DO_NOT_DELETE\n"
    real_cli_pycs = [
        p
        for p in mem_pycache.glob("cli.*.pyc")
        if not p.is_symlink()
    ]
    assert real_cli_pycs == []

    # NIT-R66-01 U06: symlinked __pycache__ directory itself is never traversed or unlinked
    from pact_harness.install.antigravity import _unlink_bytecode_for_py

    sym_cache_parent = tmp_path / "r66-u06-parent"
    sym_cache_parent.mkdir()
    ext_cache_dir = tmp_path / "r66-u06-ext-cache"
    ext_cache_dir.mkdir()
    ext_pyc = ext_cache_dir / "mod.cpython-312.pyc"
    ext_pyc.write_bytes(b"DO_NOT_DELETE")
    mod_py = sym_cache_parent / "mod.py"
    mod_py.write_text("X = 1\n", encoding="utf-8")
    (sym_cache_parent / "__pycache__").symlink_to(ext_cache_dir, target_is_directory=True)
    _unlink_bytecode_for_py(mod_py)
    assert (sym_cache_parent / "__pycache__").is_symlink()
    assert ext_pyc.is_file()
    assert ext_pyc.read_bytes() == b"DO_NOT_DELETE"

    # (h) NIT-R65-01 T11, T12, T25: hooks upgrade-shrink, upgrade to zero-.py hooks dir,
    #     and end-to-end global install ${CLAUDE_PLUGIN_ROOT} rewrite to resolved_plugin_root.
    shrink_src = tmp_path / "r65-nit-shrink-src"
    (shrink_src / "hooks").mkdir(parents=True)
    (shrink_src / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (shrink_src / "hooks" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (shrink_src / "hooks" / "b.py").write_text("B = 2\n", encoding="utf-8")
    (shrink_src / "agents").mkdir()
    (shrink_src / "agents" / "pact-backend-coder.md").write_text(
        "---\nname: pact-backend-coder\ndescription: coder\n---\nBody\n",
        encoding="utf-8",
    )
    (shrink_src / "skills" / "r65-t25-skill").mkdir(parents=True)
    (shrink_src / "skills" / "r65-t25-skill" / "SKILL.md").write_text(
        "---\nname: r65-t25-skill\ndescription: T25 plugin root rewrite\n---\n"
        'Run `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/shared/session_journal.py"`.\n',
        encoding="utf-8",
    )
    shrink_home = tmp_path / "agy-r65-nit-shrink"
    v1_res = install_antigravity(
        shrink_src, scope="global", antigravity_home=shrink_home, include_mcp=False, include_skills=True
    )
    assert (v1_res.plugin_dir / "hooks" / "a.py").is_file()
    assert (v1_res.plugin_dir / "hooks" / "b.py").is_file()
    assert json.loads(
        (v1_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )["bundledHooks"] == ["a.py", "b.py"]
    # T25: global install rewrites ${CLAUDE_PLUGIN_ROOT} to resolved_plugin_root (NOT destination)
    t25_md = (v1_res.plugin_dir / "skills" / "r65-t25-skill" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert f'"{shrink_src.resolve()}/hooks/shared/session_journal.py"' in t25_md
    assert str(v1_res.plugin_dir) not in t25_md

    # T11: upgrade-shrink drops b.py while keeping a.py
    (shrink_src / "hooks" / "b.py").unlink()
    v2_res = install_antigravity(
        shrink_src, scope="global", antigravity_home=shrink_home, include_mcp=False, include_skills=True
    )
    assert (v2_res.plugin_dir / "hooks" / "a.py").is_file()
    assert not (v2_res.plugin_dir / "hooks" / "b.py").exists()
    assert json.loads(
        (v2_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )["bundledHooks"] == ["a.py"]

    # T12: upgrade to zero-.py hooks dir removes remaining bundled hooks and empty hooks/ dir
    (shrink_src / "hooks" / "a.py").unlink()
    v3_res = install_antigravity(
        shrink_src, scope="global", antigravity_home=shrink_home, include_mcp=False, include_skills=True
    )
    assert not (v3_res.plugin_dir / "hooks").exists()
    assert json.loads(
        (v3_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )["bundledHooks"] == []


def test_r68_cold_s1_s2_wrapped_ref_collision_and_portable_workspace_note(
    tmp_path: Path,
) -> None:
    """R68-Cold-S1 & R68-Cold-S2: exact wrapped_skill_refs tracking with upstream references/full-skill.md vs full.md and workspace Portable workspace note parity."""
    # (i) R68-Cold-S1 & R68-Cold-S2: exact wrapped_skill_refs tracking when upstream ships
    #     references/full-skill.md (without references/full.md) AND workspace Portable workspace
    #     note parity for both initially-oversized and newly-oversized-after-retargeting vendored skills.
    r68_src = tmp_path / "r68-cold-src"
    (r68_src / "hooks").mkdir(parents=True)
    (r68_src / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (r68_src / "agents").mkdir()
    (r68_src / "agents" / "pact-backend-coder.md").write_text(
        "---\nname: pact-backend-coder\ndescription: coder\n---\nBody\n",
        encoding="utf-8",
    )

    # Target B: initially oversized vendored skill WITHOUT ${CLAUDE_PLUGIN_ROOT}
    r68_target_b = r68_src / "skills" / "r68-target-b"
    r68_target_b.mkdir(parents=True)
    (r68_target_b / "SKILL.md").write_text(
        "---\nname: r68-target-b\ndescription: Oversized target B\n---\n\n"
        "# Target B\n\n## Section B\n\n" + ("b" * (MAX_SKILL_BODY_BYTES + 200)) + "\n",
        encoding="utf-8",
    )

    # R68-Cold-S1: oversized skill A ships upstream references/full-skill.md WITHOUT references/full.md
    r68_oversized_a = r68_src / "skills" / "r68-oversized-a"
    (r68_oversized_a / "references").mkdir(parents=True)
    (r68_oversized_a / "references" / "full-skill.md").write_text(
        "# Upstream Notes\n", encoding="utf-8"
    )
    (r68_oversized_a / "SKILL.md").write_text(
        "---\nname: r68-oversized-a\ndescription: Oversized A with upstream full-skill.md\n---\n\n"
        "# Oversized A\n\n## Deep Target Section\n\n"
        "See [B](../r68-target-b/SKILL.md#section-b).\n\n"
        + ("a" * (MAX_SKILL_BODY_BYTES + 200))
        + "\n",
        encoding="utf-8",
    )

    # Control: oversized skill shipping upstream references/full.md -> wraps into references/full-skill.md
    r68_colliding = r68_src / "skills" / "r68-colliding-full"
    (r68_colliding / "references").mkdir(parents=True)
    (r68_colliding / "references" / "full.md").write_text("# Upstream Full\n", encoding="utf-8")
    (r68_colliding / "SKILL.md").write_text(
        "---\nname: r68-colliding-full\ndescription: Colliding full.md\n---\n\n"
        "# Colliding\n\n## Colliding Heading\n\n" + ("c" * (MAX_SKILL_BODY_BYTES + 200)) + "\n",
        encoding="utf-8",
    )

    # Sibling linker targeting both r68-oversized-a and r68-colliding-full
    r68_linker = r68_src / "skills" / "r68-linker"
    r68_linker.mkdir(parents=True)
    (r68_linker / "SKILL.md").write_text(
        "---\nname: r68-linker\ndescription: Linker skill\n---\n\n"
        "# Linker\n\n"
        "See [Deep](../r68-oversized-a/SKILL.md#deep-target-section) and "
        "[Coll](../r68-colliding-full/SKILL.md#colliding-heading).\n",
        encoding="utf-8",
    )

    # R68-Cold-S2 (a): initially oversized vendored skill WITH ${CLAUDE_PLUGIN_ROOT}
    r68_ws_initial = r68_src / "skills" / "r68-ws-initial-root"
    r68_ws_initial.mkdir(parents=True)
    (r68_ws_initial / "SKILL.md").write_text(
        "---\nname: r68-ws-initial-root\ndescription: Initially oversized with plugin root\n---\n\n"
        "# Initial Root\n\n"
        'Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/helper.py"`.\n\n'
        + ("i" * (MAX_SKILL_BODY_BYTES + 200))
        + "\n",
        encoding="utf-8",
    )

    # R68-Cold-S2 (b): borderline vendored skill WITH ${CLAUDE_PLUGIN_ROOT} that stays <= 24,000 B
    # after Step 8 workspace rewrite and ONLY crosses 24,000 B during Step 8c anchor retargeting
    r68_ws_border = r68_src / "skills" / "r68-ws-border-retarget"
    r68_ws_border.mkdir(parents=True)
    r68_border_prefix = (
        "---\nname: r68-ws-border-retarget\ndescription: Borderline retarget wrap\n---\n\n"
        "# Border Retarget\n\n"
        'Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/border.py"`.\n'
        "See [B](../r68-target-b/SKILL.md#section-b).\n\n"
    )
    r68_ws_step8_prefix_len = len(
        r68_border_prefix.replace("${CLAUDE_PLUGIN_ROOT}", "${PACT_PLUGIN_ROOT}").encode("utf-8")
    )
    r68_border_pad = MAX_SKILL_BODY_BYTES - r68_ws_step8_prefix_len - 5
    r68_border_text = r68_border_prefix + ("r" * r68_border_pad) + "\n"
    assert (
        len(
            r68_border_text.replace("${CLAUDE_PLUGIN_ROOT}", "${PACT_PLUGIN_ROOT}").encode("utf-8")
        )
        == MAX_SKILL_BODY_BYTES - 4
    )
    (r68_ws_border / "SKILL.md").write_text(r68_border_text, encoding="utf-8")

    r68_ws_target = tmp_path / "r68-cold-ws"
    r68_ws_target.mkdir()
    r68_ws_res = install_antigravity(
        r68_src, scope="workspace", target=r68_ws_target, include_mcp=False, include_skills=True
    )
    r68_g_res = install_antigravity(
        r68_src,
        scope="global",
        antigravity_home=tmp_path / "r68-cold-global",
        include_mcp=False,
        include_skills=True,
    )

    # Verify R68-Cold-S1 on both installs
    for r68_res in (r68_ws_res, r68_g_res):
        linker_md = (r68_res.plugin_dir / "skills" / "r68-linker" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert "[Deep](../r68-oversized-a/references/full.md#deep-target-section)" in linker_md
        assert "../r68-oversized-a/references/full-skill.md" not in linker_md
        assert "[Coll](../r68-colliding-full/references/full-skill.md#colliding-heading)" in linker_md

        a_dir = r68_res.plugin_dir / "skills" / "r68-oversized-a"
        a_stub = (a_dir / "SKILL.md").read_text(encoding="utf-8")
        a_full = (a_dir / "references" / "full.md").read_text(encoding="utf-8")
        assert (a_dir / "references" / "full-skill.md").read_text(encoding="utf-8") == "# Upstream Notes\n"
        assert "[B](../../r68-target-b/references/full.md#section-b)" in a_full
        assert f"> **Full instructions ({len(a_full.encode('utf-8')):,} bytes)**:" in a_stub
        assert len(a_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES

    # Verify R68-Cold-S2: Portable workspace note on workspace wrapped vendored skills with ${PACT_PLUGIN_ROOT}
    ws_init_stub = (
        r68_ws_res.plugin_dir / "skills" / "r68-ws-initial-root" / "SKILL.md"
    ).read_text(encoding="utf-8")
    ws_init_full = (
        r68_ws_res.plugin_dir / "skills" / "r68-ws-initial-root" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert len(ws_init_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "> **Portable workspace note**:" in ws_init_stub
    assert "${PACT_PLUGIN_ROOT}/scripts/helper.py" in ws_init_full

    # Newly-oversized-after-retargeting vendored skill in workspace also emits Portable workspace note
    ws_border_stub = (
        r68_ws_res.plugin_dir / "skills" / "r68-ws-border-retarget" / "SKILL.md"
    ).read_text(encoding="utf-8")
    ws_border_full = (
        r68_ws_res.plugin_dir / "skills" / "r68-ws-border-retarget" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert len(ws_border_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "> **Portable workspace note**:" in ws_border_stub
    assert "${PACT_PLUGIN_ROOT}/scripts/border.py" in ws_border_full
    assert "[B](../../r68-target-b/references/full.md#section-b)" in ws_border_full
    ws_r68_manifest = json.loads(
        (r68_ws_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )
    assert "r68-ws-border-retarget" in ws_r68_manifest["wrappedVendoredSkillNames"]

    # Negative controls: workspace wrapped skill WITHOUT ${PACT_PLUGIN_ROOT} and global installs omit the note
    ws_no_root_stub = (
        r68_ws_res.plugin_dir / "skills" / "r68-target-b" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "> **Portable workspace note**:" not in ws_no_root_stub
    g_init_stub = (
        r68_g_res.plugin_dir / "skills" / "r68-ws-initial-root" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "> **Portable workspace note**:" not in g_init_stub
    g_border_stub = (
        r68_g_res.plugin_dir / "skills" / "r68-ws-border-retarget" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "> **Portable workspace note**:" not in g_border_stub


def _make_r78_synthetic_plugin(
    root: Path,
    *,
    orch_version: str,
    grow_body: str,
    grow_has_source_full: bool = False,
    extra_skills: dict[str, str] | None = None,
    cmd_body: str | None = None,
) -> Path:
    (root / "hooks").mkdir(parents=True, exist_ok=True)
    (root / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (root / "agents").mkdir(exist_ok=True)
    (root / "agents" / "pact-orchestrator.md").write_text(
        f"---\nname: pact-orchestrator\ndescription: orch {orch_version}\n---\n"
        f"# Orchestrator {orch_version}\n",
        encoding="utf-8",
    )
    grow_dir = root / "skills" / "grow-skill"
    grow_dir.mkdir(parents=True, exist_ok=True)
    (grow_dir / "SKILL.md").write_text(grow_body, encoding="utf-8")
    if grow_has_source_full:
        (grow_dir / "references").mkdir(exist_ok=True)
        (grow_dir / "references" / "full.md").write_text(
            "# Source Full Reference\n", encoding="utf-8"
        )
    for sk_name, sk_text in (extra_skills or {}).items():
        sk_dir = root / "skills" / sk_name
        sk_dir.mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text(sk_text, encoding="utf-8")
    if cmd_body is not None:
        (root / "commands").mkdir(exist_ok=True)
        (root / "commands" / "grow-cmd.md").write_text(cmd_body, encoding="utf-8")
    return root


def test_r78_cold_s1_unwrapped_to_wrapped_vendored_collision_guards(
    tmp_path: Path,
) -> None:
    """R78-Cold-S1: preflight and write-time unwrapped->wrapped vendored skill collision guards (direct wrap, post-retarget wrap, untracked user full/full-skill files, and shift collisions)."""
    from pact_harness.install.antigravity import (
        _install_wrapped_vendored_skill,
        _retarget_split_skill_anchors,
    )

    _make_r78_plugin = _make_r78_synthetic_plugin

    r78_small_body = (
        "---\nname: grow-skill\ndescription: Small v1 skill\n---\n\n# Grow Skill\nSmall body.\n"
    )
    r78_big_body = (
        "---\nname: grow-skill\ndescription: Big v2 skill\n---\n\n"
        "# Grow Skill\n\n## Deep Section\n\n" + ("g" * (MAX_SKILL_BODY_BYTES + 200)) + "\n"
    )
    r78_outside = tmp_path / "r78-outside.md"
    r78_outside.write_text("outside secret\n", encoding="utf-8")

    # (a) v1 unwrapped -> v2 directly oversized with foreign symlink / dir / regular-file references
    r78_a_v1 = _make_r78_plugin(
        tmp_path / "r78-a-v1", orch_version="v1", grow_body=r78_small_body
    )
    r78_a_v2 = _make_r78_plugin(
        tmp_path / "r78-a-v2", orch_version="v2", grow_body=r78_big_body
    )
    for shape in ("foreign_symlink_full", "dir_full", "regular_file_references"):
        agy_a = tmp_path / f"r78-a-agy-{shape}"
        res_v1 = install_antigravity(
            r78_a_v1, antigravity_home=agy_a, include_mcp=False, include_skills=True
        )
        pdir_a = res_v1.plugin_dir
        mf_v1 = json.loads((pdir_a / MANIFEST_NAME).read_text(encoding="utf-8"))
        assert "grow-skill" not in mf_v1["wrappedVendoredSkillNames"]
        assert "references/full.md" not in mf_v1["ownedSkillFiles"]["grow-skill"]

        orch_before = (pdir_a / "agents" / "pact-orchestrator.md").read_bytes()
        plugin_before = (pdir_a / "plugin.json").read_bytes()
        hooks_before = (pdir_a / "hooks.json").read_bytes()
        mf_before = (pdir_a / MANIFEST_NAME).read_bytes()

        grow_dest = pdir_a / "skills" / "grow-skill"
        if shape == "foreign_symlink_full":
            (grow_dest / "references").mkdir()
            (grow_dest / "references" / "full.md").symlink_to(r78_outside)
        elif shape == "dir_full":
            (grow_dest / "references" / "full.md").mkdir(parents=True)
        else:
            (grow_dest / "references").write_text("not a dir\n", encoding="utf-8")

        with pytest.raises(AntigravityInstallError):
            preflight_install_destination(
                scope="global",
                antigravity_home=agy_a,
                plugin_root=r78_a_v2,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError):
            install_antigravity(
                r78_a_v2, antigravity_home=agy_a, include_mcp=False, include_skills=True
            )
        assert (pdir_a / "agents" / "pact-orchestrator.md").read_bytes() == orch_before
        assert (pdir_a / "plugin.json").read_bytes() == plugin_before
        assert (pdir_a / "hooks.json").read_bytes() == hooks_before
        assert (pdir_a / MANIFEST_NAME).read_bytes() == mf_before

    # (b) v1 unwrapped -> v2 post-retargeting oversized (with brand-new v2 oversized target)
    r78_new_target_body = (
        "---\nname: r78-new-target\ndescription: New big target\n---\n\n"
        "# New Target\n\n## Deep Anchor\n\n" + ("t" * (MAX_SKILL_BODY_BYTES + 200)) + "\n"
    )
    r78_rt_prefix = (
        "---\nname: grow-skill\ndescription: Borderline retarget v2\n---\n\n"
        "# Grow Retarget\n\nSee [Target](../r78-new-target/SKILL.md#deep-anchor).\n\n"
    )
    r78_rt_pad = MAX_SKILL_BODY_BYTES - len(r78_rt_prefix.encode("utf-8")) - 5
    r78_rt_body = r78_rt_prefix + ("x" * r78_rt_pad) + "\n"
    assert len(r78_rt_body.encode("utf-8")) == MAX_SKILL_BODY_BYTES - 4

    r78_b_v1 = _make_r78_plugin(
        tmp_path / "r78-b-v1", orch_version="v1", grow_body=r78_small_body
    )
    r78_b_v2 = _make_r78_plugin(
        tmp_path / "r78-b-v2",
        orch_version="v2",
        grow_body=r78_rt_body,
        extra_skills={"r78-new-target": r78_new_target_body},
    )
    for rt_shape in ("foreign_symlink", "directory", "untracked_user_file"):
        agy_b = tmp_path / f"r78-b-agy-{rt_shape}"
        res_b1 = install_antigravity(
            r78_b_v1, antigravity_home=agy_b, include_mcp=False, include_skills=True
        )
        pdir_b = res_b1.plugin_dir
        orch_b_before = (pdir_b / "agents" / "pact-orchestrator.md").read_bytes()
        mf_b_before = (pdir_b / MANIFEST_NAME).read_bytes()
        refs_b = pdir_b / "skills" / "grow-skill" / "references"
        refs_b.mkdir()
        if rt_shape == "foreign_symlink":
            (refs_b / "full.md").symlink_to(r78_outside)
        elif rt_shape == "directory":
            (refs_b / "full.md").mkdir()
        else:
            (refs_b / "full.md").write_text("# User Retarget Notes\n", encoding="utf-8")

        with pytest.raises(AntigravityInstallError):
            preflight_install_destination(
                scope="global",
                antigravity_home=agy_b,
                plugin_root=r78_b_v2,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError):
            install_antigravity(
                r78_b_v2, antigravity_home=agy_b, include_mcp=False, include_skills=True
            )
        assert (pdir_b / "agents" / "pact-orchestrator.md").read_bytes() == orch_b_before
        assert (pdir_b / MANIFEST_NAME).read_bytes() == mf_b_before
        assert not (refs_b / "full-skill.md").exists()
        if rt_shape == "untracked_user_file":
            assert (refs_b / "full.md").read_text(encoding="utf-8") == "# User Retarget Notes\n"

    # Clean post-retargeting upgrade without collision succeeds and tracks references/full.md
    agy_b_ok = tmp_path / "r78-b-agy-clean"
    install_antigravity(r78_b_v1, antigravity_home=agy_b_ok, include_mcp=False, include_skills=True)
    res_b2 = install_antigravity(
        r78_b_v2, antigravity_home=agy_b_ok, include_mcp=False, include_skills=True
    )
    mf_b2 = json.loads((res_b2.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "grow-skill" in mf_b2["wrappedVendoredSkillNames"]
    assert "references/full.md" in mf_b2["ownedSkillFiles"]["grow-skill"]
    assert (res_b2.plugin_dir / "skills" / "grow-skill" / "references" / "full.md").is_file()

    # (c1) Untracked user regular file at references/full.md on v1 unwrapped -> v2 wrapped
    agy_c1 = tmp_path / "r78-c1-agy"
    res_c1 = install_antigravity(
        r78_a_v1, antigravity_home=agy_c1, include_mcp=False, include_skills=True
    )
    user_c1_file = res_c1.plugin_dir / "skills" / "grow-skill" / "references" / "full.md"
    user_c1_file.parent.mkdir()
    user_c1_file.write_text("# My Precious User Notes\n", encoding="utf-8")
    orch_c1_before = (res_c1.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes()
    mf_c1_before = (res_c1.plugin_dir / MANIFEST_NAME).read_bytes()
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_c1,
            plugin_root=r78_a_v2,
            include_mcp=False,
            include_skills=True,
        )
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        install_antigravity(
            r78_a_v2, antigravity_home=agy_c1, include_mcp=False, include_skills=True
        )
    assert (res_c1.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes() == orch_c1_before
    assert (res_c1.plugin_dir / MANIFEST_NAME).read_bytes() == mf_c1_before
    assert user_c1_file.read_text(encoding="utf-8") == "# My Precious User Notes\n"
    assert not (user_c1_file.parent / "full-skill.md").exists()
    uninstall_antigravity(antigravity_home=agy_c1)
    assert user_c1_file.read_text(encoding="utf-8") == "# My Precious User Notes\n"

    # (c2) Source ships references/full.md; user drops untracked references/full-skill.md
    r78_c2_v1 = _make_r78_plugin(
        tmp_path / "r78-c2-v1",
        orch_version="v1",
        grow_body=r78_small_body,
        grow_has_source_full=True,
    )
    r78_c2_v2 = _make_r78_plugin(
        tmp_path / "r78-c2-v2",
        orch_version="v2",
        grow_body=r78_big_body,
        grow_has_source_full=True,
    )
    agy_c2 = tmp_path / "r78-c2-agy"
    res_c2 = install_antigravity(
        r78_c2_v1, antigravity_home=agy_c2, include_mcp=False, include_skills=True
    )
    user_c2_file = res_c2.plugin_dir / "skills" / "grow-skill" / "references" / "full-skill.md"
    user_c2_file.write_text("# User Full-Skill Notes\n", encoding="utf-8")
    orch_c2_before = (res_c2.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes()
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_c2,
            plugin_root=r78_c2_v2,
            include_mcp=False,
            include_skills=True,
        )
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        install_antigravity(
            r78_c2_v2, antigravity_home=agy_c2, include_mcp=False, include_skills=True
        )
    assert (res_c2.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes() == orch_c2_before
    assert user_c2_file.read_text(encoding="utf-8") == "# User Full-Skill Notes\n"
    mf_c2 = json.loads((res_c2.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "references/full-skill.md" not in mf_c2["ownedSkillFiles"]["grow-skill"]
    uninstall_antigravity(antigravity_home=agy_c2)
    assert user_c2_file.read_text(encoding="utf-8") == "# User Full-Skill Notes\n"

    # (c3) Direct defense-in-depth on _install_wrapped_vendored_skill & _retarget_split_skill_anchors
    direct_dest = tmp_path / "r78-direct-wrapped"
    (direct_dest / "references").mkdir(parents=True)
    (direct_dest / "references" / "full.md").write_text("# Untracked Direct\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        _install_wrapped_vendored_skill(
            source_skill_dir=r78_a_v2 / "skills" / "grow-skill",
            dest_skill_dir=direct_dest,
            skill_name="grow-skill",
            frontmatter={"name": "grow-skill", "description": "Big v2 skill"},
            body=r78_big_body,
            previous_source_roots=(),
        )
    assert (direct_dest / "references" / "full.md").read_text(encoding="utf-8") == "# Untracked Direct\n"

    direct_rt_root = tmp_path / "r78-direct-rt"
    (direct_rt_root / "skills" / "r78-new-target" / "references").mkdir(parents=True)
    (direct_rt_root / "skills" / "r78-new-target" / "SKILL.md").write_text(
        "---\nname: r78-new-target\ndescription: target\n---\n# Stub\n", encoding="utf-8"
    )
    (direct_rt_root / "skills" / "r78-new-target" / "references" / "full.md").write_text(
        "# New Target\n\n## Deep Anchor\nBody\n", encoding="utf-8"
    )
    direct_grow_dir = direct_rt_root / "skills" / "grow-skill"
    (direct_grow_dir / "references").mkdir(parents=True)
    (direct_grow_dir / "SKILL.md").write_text(r78_rt_body, encoding="utf-8")
    (direct_grow_dir / "references" / "full.md").write_text("# User RT File\n", encoding="utf-8")
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        _retarget_split_skill_anchors(
            direct_rt_root,
            wrapped_skill_refs={"r78-new-target": "references/full.md"},
            owned_md_files=[direct_grow_dir / "SKILL.md"],
            owned_skill_names={"r78-new-target", "grow-skill"},
            owned_skill_files={"grow-skill": ["SKILL.md"]},
            source_vendored_full_ref_names={"grow-skill": "full.md"},
            previous_owned_skill_files={"grow-skill": ["SKILL.md"]},
        )
    assert (direct_grow_dir / "references" / "full.md").read_text(encoding="utf-8") == "# User RT File\n"
    assert not (direct_grow_dir / "references" / "full-skill.md").exists()

    # NIT-R79-01 (W05 / W05b): direct _retarget_split_skill_anchors on a command skill with
    # an untracked regular references/full.md fails closed without overwriting or full-skill fallback.
    direct_cmd_dir = direct_rt_root / "skills" / "cmd-rt"
    (direct_cmd_dir / "references").mkdir(parents=True)
    (direct_cmd_dir / "SKILL.md").write_text(
        r78_rt_body.replace("name: grow-skill", "name: cmd-rt"), encoding="utf-8"
    )
    (direct_cmd_dir / "references" / "full.md").write_text(
        "# User Command RT File\n", encoding="utf-8"
    )
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        _retarget_split_skill_anchors(
            direct_rt_root,
            wrapped_skill_refs={"r78-new-target": "references/full.md"},
            owned_md_files=[direct_cmd_dir / "SKILL.md"],
            owned_skill_names={"r78-new-target", "cmd-rt"},
            command_skill_names={"cmd-rt"},
            owned_previous_wrapped_commands=set(),
        )
    assert (direct_cmd_dir / "references" / "full.md").read_text(
        encoding="utf-8"
    ) == "# User Command RT File\n"
    assert not (direct_cmd_dir / "references" / "full-skill.md").exists()

    # (d1) Positive: v1 unwrapped -> v2 STILL unwrapped preserves user references/full.md
    r78_d1_v2 = _make_r78_plugin(
        tmp_path / "r78-d1-v2",
        orch_version="v2",
        grow_body="---\nname: grow-skill\ndescription: Small v2 skill\n---\n\n# Grow v2\nStill small.\n",
    )
    agy_d1 = tmp_path / "r78-d1-agy"
    res_d1_v1 = install_antigravity(
        r78_a_v1, antigravity_home=agy_d1, include_mcp=False, include_skills=True
    )
    user_d1_file = res_d1_v1.plugin_dir / "skills" / "grow-skill" / "references" / "full.md"
    user_d1_file.parent.mkdir()
    user_d1_file.write_text("# Unwrapped User Ref\n", encoding="utf-8")
    res_d1_v2 = install_antigravity(
        r78_d1_v2, antigravity_home=agy_d1, include_mcp=False, include_skills=True
    )
    assert user_d1_file.read_text(encoding="utf-8") == "# Unwrapped User Ref\n"
    mf_d1_v2 = json.loads((res_d1_v2.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "references/full.md" not in mf_d1_v2["ownedSkillFiles"]["grow-skill"]
    uninstall_antigravity(antigravity_home=agy_d1)
    assert user_d1_file.read_text(encoding="utf-8") == "# Unwrapped User Ref\n"

    # (d2) Positive: v1 unwrapped -> v2 wrapped (no collision) & (d3) v1 wrapped -> v2 wrapped
    # & (d4) v1 wrapped (full.md) -> v2 source adds references/full.md with untracked full-skill.md
    agy_d2 = tmp_path / "r78-d2-agy"
    install_antigravity(r78_a_v1, antigravity_home=agy_d2, include_mcp=False, include_skills=True)
    res_d2_wrap = install_antigravity(
        r78_a_v2, antigravity_home=agy_d2, include_mcp=False, include_skills=True
    )
    mf_d2 = json.loads((res_d2_wrap.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "grow-skill" in mf_d2["wrappedVendoredSkillNames"]
    assert "references/full.md" in mf_d2["ownedSkillFiles"]["grow-skill"]

    # (d3) v1 wrapped -> v2 wrapped reinstall succeeds cleanly
    res_d3 = install_antigravity(
        r78_a_v2, antigravity_home=agy_d2, include_mcp=False, include_skills=True
    )
    assert (res_d3.plugin_dir / "skills" / "grow-skill" / "references" / "full.md").is_file()

    # (d4) v1 wrapped (full.md) -> v2 source adds references/full.md while user has untracked full-skill.md
    user_d4_file = res_d3.plugin_dir / "skills" / "grow-skill" / "references" / "full-skill.md"
    user_d4_file.write_text("# User Shift Collision\n", encoding="utf-8")
    orch_d4_before = (res_d3.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes()
    mf_d4_before = (res_d3.plugin_dir / MANIFEST_NAME).read_bytes()
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_d2,
            plugin_root=r78_c2_v2,
            include_mcp=False,
            include_skills=True,
        )
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        install_antigravity(
            r78_c2_v2, antigravity_home=agy_d2, include_mcp=False, include_skills=True
        )
    assert (res_d3.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes() == orch_d4_before
    assert (res_d3.plugin_dir / MANIFEST_NAME).read_bytes() == mf_d4_before
    assert user_d4_file.read_text(encoding="utf-8") == "# User Shift Collision\n"
    # Removing the untracked user file lets the shift to references/full-skill.md succeed cleanly
    user_d4_file.unlink()
    res_d4_ok = install_antigravity(
        r78_c2_v2, antigravity_home=agy_d2, include_mcp=False, include_skills=True
    )
    assert (res_d4_ok.plugin_dir / "skills" / "grow-skill" / "references" / "full.md").read_text(
        encoding="utf-8"
    ) == "# Source Full Reference\n"
    assert (res_d4_ok.plugin_dir / "skills" / "grow-skill" / "references" / "full-skill.md").is_file()
    mf_d4_ok = json.loads((res_d4_ok.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "references/full.md" in mf_d4_ok["ownedSkillFiles"]["grow-skill"]
    assert "references/full-skill.md" in mf_d4_ok["ownedSkillFiles"]["grow-skill"]


def test_r79_command_full_ref_ownership_toctou_and_crlf_retarget_parity(
    tmp_path: Path,
) -> None:
    """R78-Cold-S1 (d5) / R79-W-S1 / NIT-R79-01 (W04) / R79-Cold-N2: command skill full.md ownership across wrap/prune/--no-skills/uninstall, TOCTOU guard, and CRLF universal-newline retarget parity."""
    _make_r78_plugin = _make_r78_synthetic_plugin
    r78_small_body = (
        "---\nname: grow-skill\ndescription: Small v1 skill\n---\n\n# Grow Skill\nSmall body.\n"
    )
    r78_new_target_body = (
        "---\nname: r78-new-target\ndescription: New big target\n---\n\n"
        "# New Target\n\n## Deep Anchor\n\n" + ("t" * (MAX_SKILL_BODY_BYTES + 200)) + "\n"
    )
    r78_a_v1 = _make_r78_plugin(
        tmp_path / "r79-a-v1", orch_version="v1", grow_body=r78_small_body
    )

    # (d5) Command-skill symmetry: v1 unwrapped command -> v2 wrapped command with untracked user full.md
    r78_cmd_v1 = _make_r78_plugin(
        tmp_path / "r78-cmd-v1",
        orch_version="v1",
        grow_body=r78_small_body,
        cmd_body="---\ndescription: Small cmd\n---\n# Grow Cmd\nSmall body.\n",
    )
    r78_cmd_v2 = _make_r78_plugin(
        tmp_path / "r78-cmd-v2",
        orch_version="v2",
        grow_body=r78_small_body,
        cmd_body=(
            "---\ndescription: Big cmd\n---\n# Grow Cmd\n\n## Details\n\n"
            + ("c" * (MAX_SKILL_BODY_BYTES + 200))
            + "\n"
        ),
    )
    agy_d5 = tmp_path / "r78-d5-agy"
    res_d5_v1 = install_antigravity(
        r78_cmd_v1, antigravity_home=agy_d5, include_mcp=False, include_skills=True
    )
    user_cmd_ref = res_d5_v1.plugin_dir / "skills" / "pact-grow-cmd" / "references" / "full.md"
    user_cmd_ref.parent.mkdir()
    user_cmd_ref.write_text("# User Command Notes\n", encoding="utf-8")
    orch_d5_before = (res_d5_v1.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes()
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_d5,
            plugin_root=r78_cmd_v2,
            include_mcp=False,
            include_skills=True,
        )
    with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
        install_antigravity(
            r78_cmd_v2, antigravity_home=agy_d5, include_mcp=False, include_skills=True
        )
    assert (res_d5_v1.plugin_dir / "agents" / "pact-orchestrator.md").read_bytes() == orch_d5_before
    assert user_cmd_ref.read_text(encoding="utf-8") == "# User Command Notes\n"
    # Unwrapped command reinstall also leaves user's untracked references/full.md intact
    install_antigravity(r78_cmd_v1, antigravity_home=agy_d5, include_mcp=False, include_skills=True)
    assert user_cmd_ref.read_text(encoding="utf-8") == "# User Command Notes\n"

    # NIT-R79-01 (W04): post-preflight TOCTOU check proves Step 8 command write-time guard refuses
    # an untracked user references/full.md planted immediately after preflight returns.
    from unittest.mock import patch as _mock_patch
    import pact_harness.install.antigravity as _agy_mod

    agy_d5_toctou = tmp_path / "r78-d5-toctou"
    res_d5_toctou = install_antigravity(
        r78_cmd_v1, antigravity_home=agy_d5_toctou, include_mcp=False, include_skills=True
    )
    toctou_cmd_ref = (
        res_d5_toctou.plugin_dir / "skills" / "pact-grow-cmd" / "references" / "full.md"
    )
    orig_preflight_nested = _agy_mod._preflight_nested_owned_entries

    def _plant_after_preflight(*args, **kwargs):
        result = orig_preflight_nested(*args, **kwargs)
        toctou_cmd_ref.parent.mkdir(exist_ok=True)
        toctou_cmd_ref.write_text("# TOCTOU User Cmd\n", encoding="utf-8")
        return result

    with _mock_patch.object(
        _agy_mod, "_preflight_nested_owned_entries", side_effect=_plant_after_preflight
    ):
        with pytest.raises(AntigravityInstallError, match="not owned by this installer"):
            install_antigravity(
                r78_cmd_v2, antigravity_home=agy_d5_toctou, include_mcp=False, include_skills=True
            )
    assert toctou_cmd_ref.read_text(encoding="utf-8") == "# TOCTOU User Cmd\n"

    # R79-W-S1: untracked user references/full.md inside an unwrapped command skill survives ALL
    # THREE removal paths (--no-skills, stale-command prune, and uninstall_antigravity), while a
    # wrapped command skill still cleans up its installer-owned references/full.md across all 3.
    # (1) --no-skills reinstall preserves unwrapped command user full.md
    agy_d5_ns = tmp_path / "r79-w-s1-noskills"
    res_ns = install_antigravity(
        r78_cmd_v1, antigravity_home=agy_d5_ns, include_mcp=False, include_skills=True
    )
    ns_user_ref = res_ns.plugin_dir / "skills" / "pact-grow-cmd" / "references" / "full.md"
    ns_user_ref.parent.mkdir()
    ns_user_ref.write_text("# Keep On No-Skills\n", encoding="utf-8")
    install_antigravity(
        r78_cmd_v1, antigravity_home=agy_d5_ns, include_mcp=False, include_skills=False
    )
    assert not (res_ns.plugin_dir / "skills" / "pact-grow-cmd" / "SKILL.md").exists()
    assert ns_user_ref.read_text(encoding="utf-8") == "# Keep On No-Skills\n"

    # (2) stale-command prune preserves unwrapped command user full.md
    agy_d5_prune = tmp_path / "r79-w-s1-prune"
    res_prune = install_antigravity(
        r78_cmd_v1, antigravity_home=agy_d5_prune, include_mcp=False, include_skills=True
    )
    prune_user_ref = res_prune.plugin_dir / "skills" / "pact-grow-cmd" / "references" / "full.md"
    prune_user_ref.parent.mkdir()
    prune_user_ref.write_text("# Keep On Stale Prune\n", encoding="utf-8")
    install_antigravity(
        r78_a_v1, antigravity_home=agy_d5_prune, include_mcp=False, include_skills=True
    )
    assert not (res_prune.plugin_dir / "skills" / "pact-grow-cmd" / "SKILL.md").exists()
    assert prune_user_ref.read_text(encoding="utf-8") == "# Keep On Stale Prune\n"

    # (3) uninstall_antigravity preserves unwrapped command user full.md
    uninstall_antigravity(antigravity_home=agy_d5)
    assert not (res_d5_v1.plugin_dir / "skills" / "pact-grow-cmd" / "SKILL.md").exists()
    assert user_cmd_ref.read_text(encoding="utf-8") == "# User Command Notes\n"

    # Wrapped command positive control: installer-owned references/full.md IS removed across all 3 paths
    for ctrl_path in ("noskills", "prune", "uninstall"):
        agy_ctrl = tmp_path / f"r79-w-s1-wrapped-{ctrl_path}"
        res_ctrl = install_antigravity(
            r78_cmd_v2, antigravity_home=agy_ctrl, include_mcp=False, include_skills=True
        )
        ctrl_cmd_dir = res_ctrl.plugin_dir / "skills" / "pact-grow-cmd"
        assert (ctrl_cmd_dir / "references" / "full.md").is_file()
        if ctrl_path == "noskills":
            install_antigravity(
                r78_cmd_v2, antigravity_home=agy_ctrl, include_mcp=False, include_skills=False
            )
            assert not ctrl_cmd_dir.exists()
        elif ctrl_path == "prune":
            install_antigravity(
                r78_a_v1, antigravity_home=agy_ctrl, include_mcp=False, include_skills=True
            )
            assert not ctrl_cmd_dir.exists()
        else:
            uninstall_antigravity(antigravity_home=agy_ctrl)
            assert not res_ctrl.plugin_dir.exists()

    # R79-Cold-N2: borderline CRLF vendored skill (raw 23,996B with 8 CRLFs -> 23,988B after
    # universal-newline translation -> 23,998B <= 24,000B after +10B anchor retargeting) stays
    # unwrapped and does NOT false-positive in preflight when an untracked user full.md exists.
    r79_crlf_prefix = (
        "---\r\nname: grow-skill\r\ndescription: Borderline CRLF\r\n---\r\n\r\n"
        "# CRLF Skill\r\n\r\nSee [Target](../r78-new-target/SKILL.md#deep-anchor).\r\n"
    )
    assert r79_crlf_prefix.count("\r\n") == 8
    r79_crlf_pad = MAX_SKILL_BODY_BYTES - len(r79_crlf_prefix.encode("utf-8")) - 4
    r79_crlf_raw = r79_crlf_prefix + ("k" * r79_crlf_pad)
    assert len(r79_crlf_raw.encode("utf-8")) == MAX_SKILL_BODY_BYTES - 4
    assert len(r79_crlf_raw.replace("\r\n", "\n").encode("utf-8")) == MAX_SKILL_BODY_BYTES - 12

    r79_crlf_v2 = _make_r78_plugin(
        tmp_path / "r79-crlf-v2",
        orch_version="v2",
        grow_body=r78_small_body,
        extra_skills={"r78-new-target": r78_new_target_body},
    )
    (r79_crlf_v2 / "skills" / "grow-skill" / "SKILL.md").write_bytes(
        r79_crlf_raw.encode("utf-8")
    )

    agy_crlf_clean = tmp_path / "r79-crlf-clean"
    res_crlf_clean = install_antigravity(
        r79_crlf_v2, antigravity_home=agy_crlf_clean, include_mcp=False, include_skills=True
    )
    mf_crlf_clean = json.loads(
        (res_crlf_clean.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8")
    )
    assert "grow-skill" not in mf_crlf_clean["wrappedVendoredSkillNames"]
    assert not (
        res_crlf_clean.plugin_dir / "skills" / "grow-skill" / "references" / "full.md"
    ).exists()
    crlf_installed_bytes = (
        res_crlf_clean.plugin_dir / "skills" / "grow-skill" / "SKILL.md"
    ).read_bytes()
    assert len(crlf_installed_bytes) == MAX_SKILL_BODY_BYTES - 2
    assert b"../r78-new-target/references/full.md#deep-anchor" in crlf_installed_bytes

    agy_crlf_upg = tmp_path / "r79-crlf-upg"
    res_crlf_v1 = install_antigravity(
        r78_a_v1, antigravity_home=agy_crlf_upg, include_mcp=False, include_skills=True
    )
    crlf_user_ref = res_crlf_v1.plugin_dir / "skills" / "grow-skill" / "references" / "full.md"
    crlf_user_ref.parent.mkdir()
    crlf_user_ref.write_text("# CRLF Unwrapped User Notes\n", encoding="utf-8")
    preflight_install_destination(
        scope="global",
        antigravity_home=agy_crlf_upg,
        plugin_root=r79_crlf_v2,
        include_mcp=False,
        include_skills=True,
    )
    res_crlf_v2 = install_antigravity(
        r79_crlf_v2, antigravity_home=agy_crlf_upg, include_mcp=False, include_skills=True
    )
    assert crlf_user_ref.read_text(encoding="utf-8") == "# CRLF Unwrapped User Notes\n"
    mf_crlf_v2 = json.loads((res_crlf_v2.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "grow-skill" not in mf_crlf_v2["wrappedVendoredSkillNames"]
    assert "references/full.md" not in mf_crlf_v2["ownedSkillFiles"]["grow-skill"]


def test_r81_cold_s2_mode_off_rejects_explicit_enforce_gate(tmp_path: Path) -> None:
    """R81-Cold-S2: --mode off (or inherited mode='off') rejects explicit non-empty --enforce-gate while preserving typo errors first and plain mode='off' clearing."""
    source = pin_plugin_root()

    # (a) Fresh install with mode="off" + valid explicit enforce_gates fails closed with zero files written
    agy_a = tmp_path / "agy-r81-s2-fresh"
    with pytest.raises(AntigravityInstallError, match="cannot be combined with --mode off"):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_a,
            plugin_root=source,
            mode="off",
            enforce_gates=("git_commit_check",),
            include_mcp=False,
            include_skills=False,
        )
    with pytest.raises(AntigravityInstallError, match="cannot be combined with --mode off"):
        install_antigravity(
            source,
            antigravity_home=agy_a,
            mode="off",
            enforce_gates=("git_commit_check",),
            include_mcp=False,
            include_skills=False,
        )
    assert not agy_a.exists()

    # (b) Existing mode="off" install + reinstall with explicit enforce_gates (no --mode) fails leaving prior install untouched
    agy_b = tmp_path / "agy-r81-s2-inherited"
    res_off = install_antigravity(
        source,
        antigravity_home=agy_b,
        mode="off",
        include_mcp=False,
        include_skills=False,
    )
    cfg_before = res_off.config_path.read_bytes()
    rules_before = res_off.rules_path.read_bytes()
    with pytest.raises(
        AntigravityInstallError, match="cannot be combined with existing mode='off' configuration"
    ):
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_b,
            plugin_root=source,
            enforce_gates=("git_commit_check",),
            include_mcp=False,
            include_skills=False,
        )
    with pytest.raises(
        AntigravityInstallError, match="cannot be combined with existing mode='off' configuration"
    ):
        install_antigravity(
            source,
            antigravity_home=agy_b,
            enforce_gates=("git_commit_check",),
            include_mcp=False,
            include_skills=False,
        )
    assert res_off.config_path.read_bytes() == cfg_before
    assert res_off.rules_path.read_bytes() == rules_before

    # (c) Typo validation still fires BEFORE the mode="off" contradiction error (Cold r04 N1 preserved)
    with pytest.raises(AntigravityInstallError, match='unknown gate "totally_bogus_gate"'):
        install_antigravity(
            source,
            antigravity_home=tmp_path / "agy-r81-s2-typo",
            mode="off",
            enforce_gates=("totally_bogus_gate",),
            include_mcp=False,
            include_skills=False,
        )

    # (d) Plain mode="off" without --enforce-gate still succeeds and clears inherited enforceGates
    agy_d = tmp_path / "agy-r81-s2-clear"
    install_antigravity(
        source,
        antigravity_home=agy_d,
        mode="shadow",
        enforce_gates=("git_commit_check",),
        include_mcp=False,
        include_skills=False,
    )
    res_cleared = install_antigravity(
        source,
        antigravity_home=agy_d,
        mode="off",
        include_mcp=False,
        include_skills=False,
    )
    assert res_cleared.mode == "off"
    assert res_cleared.enforce_gates == ()


def test_r81_cold_n3_rules_packaged_artifacts_8way_matrix_and_minimal_plugin(
    tmp_path: Path,
) -> None:
    """R81-Cold-N3: _render_rules_md covers all 8 (protocols, reference, hooks) combinations cleanly and minimal custom --plugin-root omits nonexistent protocols/ and reference/."""
    from pact_harness.install.antigravity import _render_rules_md

    expected_cases = (
        (False, False, False, "0 skills, and 6 lifecycle hooks in `hooks.json`."),
        (True, False, False, "0 skills, bundled `protocols/`, and 6 lifecycle hooks in `hooks.json`."),
        (False, True, False, "0 skills, bundled `reference/`, and 6 lifecycle hooks in `hooks.json`."),
        (
            False,
            False,
            True,
            "34 skills, bundled `hooks/` (`.py` support modules), and 6 lifecycle hooks in `hooks.json`.",
        ),
        (
            True,
            True,
            False,
            "0 skills, bundled `protocols/` and `reference/`, and 6 lifecycle hooks in `hooks.json`.",
        ),
        (
            True,
            False,
            True,
            "34 skills, bundled `protocols/` and `hooks/` (`.py` support modules), and 6 lifecycle hooks in `hooks.json`.",
        ),
        (
            False,
            True,
            True,
            "34 skills, bundled `reference/` and `hooks/` (`.py` support modules), and 6 lifecycle hooks in `hooks.json`.",
        ),
        (
            True,
            True,
            True,
            "34 skills, bundled `protocols/`, `reference/`, and `hooks/` (`.py` support modules), and 6 lifecycle hooks in `hooks.json`.",
        ),
    )
    for has_proto, has_ref, has_hooks, expected_tail in expected_cases:
        rendered = _render_rules_md(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            include_mcp=True,
            coverage_counts=(21, 8, 29, 25, 10, 35),
            command_count=13 if has_hooks else 0,
            vendored_skill_count=21 if has_hooks else 0,
            include_skills=has_hooks,
            has_bundled_hooks=has_hooks,
            has_bundled_references=has_ref,
            has_bundled_protocols=has_proto,
        )
        assert len(rendered.encode("utf-8")) <= MAX_RULE_BYTES
        assert expected_tail in rendered, (has_proto, has_ref, has_hooks, rendered)
        if not has_proto:
            assert "`protocols/`" not in rendered, (has_proto, has_ref, has_hooks)
        if not has_ref:
            assert "`reference/`" not in rendered, (has_proto, has_ref, has_hooks)
        if not has_hooks:
            assert "`hooks/`" not in rendered, (has_proto, has_ref, has_hooks)
            if has_proto:
                assert "read bundled `protocols/` directly or re-run without `--no-skills`" in rendered
            else:
                assert "| `Skill` | omitted for this install (`--no-skills`); re-run without `--no-skills` |" in rendered

    # Live minimal custom --plugin-root lacking protocols/, reference/, and hooks/*.py
    min_src = tmp_path / "r81-n3-minimal-src"
    (min_src / "hooks").mkdir(parents=True)
    (min_src / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (min_src / "agents").mkdir()
    (min_src / "agents" / "pact-orchestrator.md").write_text(
        "---\nname: pact-orchestrator\ndescription: orchestrator\n---\nOrchestrate\n",
        encoding="utf-8",
    )
    (min_src / "agents" / "pact-backend-coder.md").write_text(
        "---\nname: pact-backend-coder\ndescription: coder\n---\nBody\n",
        encoding="utf-8",
    )
    (min_src / "skills" / "demo-skill").mkdir(parents=True)
    (min_src / "skills" / "demo-skill" / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: demo\n---\nDemo\n",
        encoding="utf-8",
    )

    stale_agy_ver = "agy 1.6." + "0"
    for inc_skills, expected_skill_tail in (
        (True, "1 skill, and 6 lifecycle hooks in `hooks.json`."),
        (False, "0 skills, and 6 lifecycle hooks in `hooks.json`."),
    ):
        agy_min = tmp_path / f"r81-n3-agy-{inc_skills}"
        res_min = install_antigravity(
            min_src,
            antigravity_home=agy_min,
            include_mcp=False,
            include_skills=inc_skills,
        )
        rules_min = res_min.rules_path.read_text(encoding="utf-8")
        assert len(rules_min.encode("utf-8")) <= MAX_RULE_BYTES
        assert expected_skill_tail in rules_min, (inc_skills, rules_min)
        assert "`protocols/`" not in rules_min
        assert "`reference/`" not in rules_min
        assert "`hooks/`" not in rules_min
        assert "agy 1.6.1" in rules_min
        assert stale_agy_ver not in rules_min
        if not inc_skills:
            assert (
                "| `Skill` | omitted for this install (`--no-skills`); re-run without `--no-skills` |"
                in rules_min
            )
        # R82-Cold-N2 & R82-Cold-N1: orchestrator persona also omits nonexistent protocols/ and reference/ and reports agy 1.6.1
        orch_min = (res_min.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
            encoding="utf-8"
        )
        assert "agy 1.6.1" in orch_min
        assert stale_agy_ver not in orch_min
        assert "`protocols/`" not in orch_min
        assert "`reference/`" not in orch_min
        assert "read bundled `protocols/` directly" not in orch_min
        if inc_skills:
            assert (
                "skill/agent links resolve to the bundled plugin directories (`skills/`, `agents/`);"
                in orch_min
            )
        else:
            assert (
                "agent links resolve to the bundled plugin directory (`agents/`; `skills/` omitted via `--no-skills`);"
                in orch_min
            )
            assert "re-run without `--no-skills` to install bundled skills and commands." in orch_min

    # R82-Cold-N2: direct antigravity_platform_notes() matrix across all 8 (include_skills, has_bundled_protocols, has_bundled_references) combinations
    from pact_harness.install.antigravity import _render_agent_md
    from pact_harness.playbook.compile import Persona, antigravity_platform_notes

    expected_notes_cases = (
        (
            True,
            True,
            True,
            "protocol/skill/agent links resolve to the bundled plugin directories (`protocols/`, `skills/`, `agents/`, `reference/`);",
        ),
        (
            True,
            True,
            False,
            "protocol/skill/agent links resolve to the bundled plugin directories (`protocols/`, `skills/`, `agents/`);",
        ),
        (
            True,
            False,
            True,
            "skill/agent links resolve to the bundled plugin directories (`skills/`, `agents/`, `reference/`);",
        ),
        (
            True,
            False,
            False,
            "skill/agent links resolve to the bundled plugin directories (`skills/`, `agents/`);",
        ),
        (
            False,
            True,
            True,
            "protocol/agent links resolve to the bundled plugin directories (`protocols/`, `agents/`, `reference/`; `skills/` omitted via `--no-skills`);",
        ),
        (
            False,
            True,
            False,
            "protocol/agent links resolve to the bundled plugin directories (`protocols/`, `agents/`; `skills/` omitted via `--no-skills`);",
        ),
        (
            False,
            False,
            True,
            "agent links resolve to the bundled plugin directories (`agents/`, `reference/`; `skills/` omitted via `--no-skills`);",
        ),
        (
            False,
            False,
            False,
            "agent links resolve to the bundled plugin directory (`agents/`; `skills/` omitted via `--no-skills`);",
        ),
    )
    for inc_skills, has_proto, has_ref, expected_clause in expected_notes_cases:
        notes_text = antigravity_platform_notes(
            include_mcp=True,
            include_skills=inc_skills,
            has_bundled_protocols=has_proto,
            has_bundled_references=has_ref,
        )
        assert expected_clause in notes_text, (inc_skills, has_proto, has_ref, notes_text)
        assert "agy 1.6.1" in notes_text
        assert stale_agy_ver not in notes_text
        assert ("`protocols/`" in notes_text) is has_proto
        assert ("`reference/`" in notes_text) is has_ref
        if not inc_skills:
            assert ("read bundled `protocols/` directly" in notes_text) is has_proto
            if not has_proto:
                assert (
                    "re-run without `--no-skills` to install bundled skills and commands."
                    in notes_text
                )

    # R82-Cold-N2 & R82-Cold-N1: _render_agent_md fallback _default_orchestrator_notes when platform_notes is empty
    orch_persona = Persona(
        name="pact-orchestrator", description="Orchestrator", body="Body.\n", source="a.md"
    )
    fb_no_proto = _render_agent_md(
        orch_persona,
        platform_notes="",
        include_mcp=True,
        include_skills=False,
        has_bundled_protocols=False,
    )
    assert "agy 1.6.1" in fb_no_proto
    assert stale_agy_ver not in fb_no_proto
    assert "protocols/" not in fb_no_proto
    assert "Skill->omitted via --no-skills (re-run without --no-skills)." in fb_no_proto

    fb_with_proto = _render_agent_md(
        orch_persona,
        platform_notes="",
        include_mcp=True,
        include_skills=False,
        has_bundled_protocols=True,
    )
    assert "agy 1.6.1" in fb_with_proto
    assert stale_agy_ver not in fb_with_proto
    assert "Skill->omitted via --no-skills (read bundled protocols/ directly)." in fb_with_proto


def test_r81_cold_s3_standalone_hook_shim_file_stdlib_ast_and_sentinel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R81-Cold-S3 & NIT-R82-01: standalone _antigravity_hook_shim.py is pure-stdlib, enforces single checkout sentinel, and rejects constant drift against antigravity_bridge."""
    import ast

    from pact_harness.adapters.antigravity_bridge import MAX_STDIN_BYTES
    import pact_harness.install.antigravity as agy_mod

    shim_file = Path(agy_mod.__file__).with_name("_antigravity_hook_shim.py")
    assert shim_file.is_file()
    raw_template = shim_file.read_text(encoding="utf-8")
    sentinel = "_CHECKOUT_SRC = None\n"
    assert raw_template.count(sentinel) == 1
    assert "_EMBEDDED_CHECKOUT_SRC" not in raw_template

    rendered_none = _render_hook_shim(None)
    assert rendered_none == raw_template
    assert "_CHECKOUT_SRC = None" in rendered_none
    assert "_EMBEDDED_CHECKOUT_SRC" not in rendered_none

    rendered_src = _render_hook_shim(Path("/opt/pact-src"))
    assert "_EMBEDDED_CHECKOUT_SRC" not in rendered_src
    assert "_CHECKOUT_SRC = '/opt/pact-src'" in rendered_src

    # COLD-R123-N2: standalone/installed shim contains no internal harness repo paths.
    for rendered_label, rendered_body in (
        ("rendered_none", rendered_none),
        ("rendered_src", rendered_src),
    ):
        for internal_ref in (
            "python/src/",
            "python/tests/",
            "adapters/antigravity_bridge.py",
            "_antigravity_hook_shim.py",
        ):
            assert internal_ref not in rendered_body, (rendered_label, internal_ref)

    # R112-ARCH-N1 / R112-COD-N2: shim _is_symlink_strict docstring and
    # _realpath_allow_missing_fallback body remain byte-identical to paths.py.
    import pact_harness.paths as _paths_mod

    paths_src = Path(_paths_mod.__file__).read_text(encoding="utf-8")
    paths_tree = ast.parse(paths_src, filename="paths.py")
    shim_tree = ast.parse(raw_template, filename="_antigravity_hook_shim.py")
    paths_is_sym_node = next(
        n for n in paths_tree.body if isinstance(n, ast.FunctionDef) and n.name == "is_symlink_strict"
    )
    shim_is_sym_node = next(
        n for n in shim_tree.body if isinstance(n, ast.FunctionDef) and n.name == "_is_symlink_strict"
    )
    assert ast.get_docstring(shim_is_sym_node) == ast.get_docstring(paths_is_sym_node)
    assert (
        ast.get_docstring(shim_is_sym_node)
        == "Return True if ``path`` is a symlink, propagating ``ELOOP``/``EACCES`` across Python 3.12-3.14+."
    )
    paths_fallback_node = next(
        n
        for n in paths_tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_realpath_allow_missing_fallback"
    )
    shim_fallback_node = next(
        n
        for n in shim_tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_realpath_allow_missing_fallback"
    )
    assert ast.get_source_segment(raw_template, shim_fallback_node) == ast.get_source_segment(
        paths_src, paths_fallback_node
    )

    stdlib = sys.stdlib_module_names
    for label, source_text in (
        ("standalone_file", raw_template),
        ("rendered_none", rendered_none),
        ("rendered_src", rendered_src),
    ):
        tree = ast.parse(source_text, filename=label)
        top_non_stdlib: list[str] = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] not in stdlib:
                        top_non_stdlib.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                if root and root not in stdlib:
                    top_non_stdlib.append(node.module or "")
        assert top_non_stdlib == [], (label, top_non_stdlib)

    # NIT-R82-01 (kills ablations S3a & S3b): fail-closed sentinel-count and constant-drift guards
    orig_read_text = Path.read_text
    override_template = ""

    def _patched_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self.name == "_antigravity_hook_shim.py":
            return override_template
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _patched_read_text)

    # S3a: 0 sentinel occurrences raises AntigravityInstallError matching "checkout sentinel"
    override_template = raw_template.replace(sentinel, "")
    with pytest.raises(AntigravityInstallError, match="checkout sentinel"):
        _render_hook_shim(None)

    # S3a: 2 sentinel occurrences raises AntigravityInstallError matching "checkout sentinel"
    override_template = raw_template + sentinel
    with pytest.raises(AntigravityInstallError, match="checkout sentinel"):
        _render_hook_shim(Path("/opt/pact-src"))

    # S3b: drifted constant line raises AntigravityInstallError matching "constant drift detected"
    max_peek_line = f"_MAX_STDIN_PEEK_BYTES = {MAX_STDIN_BYTES}\n"
    assert max_peek_line in raw_template
    override_template = raw_template.replace(max_peek_line, "_MAX_STDIN_PEEK_BYTES = 1\n", 1)
    with pytest.raises(AntigravityInstallError, match="constant drift detected"):
        _render_hook_shim(None)


def test_r15_n3_rules_workflow_count_bootstrap_only_edge_case_and_post_skills_actual_counts(
    tmp_path: Path,
) -> None:
    """R15-N3: Step 4 count matches listed non-bootstrap workflows, bootstrap-only omits hardcoded fallback, and rules/AGENTS.md counts reflect actual installed skills."""
    import re

    from pact_harness.install.antigravity import _render_rules_md

    source = pin_plugin_root()

    # (1) Standard install: Step 4 says "remaining 12 compiled PACT workflows" and lists 12 commands
    agy_std = tmp_path / "agy-r15-n3-std"
    res_std = install_antigravity(source, antigravity_home=agy_std)
    rules_std = res_std.rules_path.read_text(encoding="utf-8")
    assert len(rules_std.encode("utf-8")) <= MAX_RULE_BYTES
    assert "Invoke the 13 compiled PACT workflows" not in rules_std
    match_std = re.search(
        r"4\. Invoke the remaining (\d+) compiled PACT workflows as slash commands \(([^)]+)\)",
        rules_std,
    )
    assert match_std is not None, rules_std
    listed_std = re.findall(r"`(/[a-z0-9-]+)`", match_std.group(2))
    assert int(match_std.group(1)) == len(listed_std) == 12
    assert "/pact-bootstrap" not in listed_std
    assert "34 skills, bundled" in rules_std
    assert "34 bundled skills (21 copied vendored + 13 compiled commands)" in rules_std

    # (2) workflow_commands=("pact-bootstrap",) renders clean bootstrap-only wording without hardcoded 3-command fallback
    bootstrap_only_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=True,
        coverage_counts=(21, 8, 29, 25, 10, 35),
        agent_count=13,
        specialist_count=12,
        command_count=1,
        vendored_skill_count=2,
        workflow_commands=("pact-bootstrap",),
    )
    assert "`/pact-bootstrap` (Step 2) is the only installed compiled PACT workflow command" in bootstrap_only_rules
    for bogus_cmd in ("/pact-orchestrate", "/pact-compact", "/pact-plan-mode"):
        assert bogus_cmd not in bootstrap_only_rules

    empty_wf_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=True,
        coverage_counts=(21, 8, 29, 25, 10, 35),
        agent_count=13,
        specialist_count=12,
        command_count=0,
        vendored_skill_count=2,
        workflow_commands=(),
    )
    assert "No compiled PACT workflow commands were installed" in empty_wf_rules
    for bogus_cmd in ("/pact-orchestrate", "/pact-compact", "/pact-plan-mode"):
        assert bogus_cmd not in empty_wf_rules

    # (3) Preserved user-owned skill dirs are excluded from bundled counts in rules/AGENTS.md
    agy_user = tmp_path / "agy-r15-n3-user"
    install_antigravity(source, antigravity_home=agy_user, include_skills=False)
    user_skills_root = agy_user / "plugins" / PLUGIN_NAME / "skills"
    user_vendored = user_skills_root / "pact-memory"
    user_command = user_skills_root / "pact-compact"
    user_vendored.mkdir(parents=True, exist_ok=True)
    user_command.mkdir(parents=True, exist_ok=True)
    (user_vendored / "SKILL.md").write_text("# My custom pact-memory\n", encoding="utf-8")
    (user_command / "SKILL.md").write_text("# My custom pact-compact\n", encoding="utf-8")

    res_user = install_antigravity(source, antigravity_home=agy_user, include_skills=True)
    assert (user_vendored / "SKILL.md").read_text(encoding="utf-8") == "# My custom pact-memory\n"
    assert (user_command / "SKILL.md").read_text(encoding="utf-8") == "# My custom pact-compact\n"

    rules_user = res_user.rules_path.read_text(encoding="utf-8")
    assert len(rules_user.encode("utf-8")) <= MAX_RULE_BYTES
    assert "32 skills (2 user-owned skills preserved untouched)" in rules_user
    assert "32 bundled skills (20 copied vendored + 12 compiled commands)" in rules_user
    match_user = re.search(
        r"4\. Invoke the remaining (\d+) compiled PACT workflows as slash commands \(([^)]+)\)",
        rules_user,
    )
    assert match_user is not None, rules_user
    listed_user = re.findall(r"`(/[a-z0-9-]+)`", match_user.group(2))
    assert int(match_user.group(1)) == len(listed_user) == 11
    assert "/pact-compact" not in listed_user
    assert "/pact-bootstrap" not in listed_user

    # (4) R80-Cold-N1: _render_rules_md() covers all 4 (has_bundled_references, has_bundled_hooks)
    # combinations cleanly under MAX_RULE_BYTES, and default/no-skills installs match disk inventory.
    assert "bundled `protocols/`, `reference/`, and `hooks/` (`.py` support modules)" in rules_std
    assert "bundled `protocols/`, `reference/`, and `hooks/` (`.py` support modules)" in rules_user
    for has_refs, has_hooks, expected_phrase in (
        (False, False, "bundled `protocols/`, and 6 lifecycle hooks in `hooks.json`."),
        (True, False, "bundled `protocols/` and `reference/`, and 6 lifecycle hooks in `hooks.json`."),
        (
            False,
            True,
            "bundled `protocols/` and `hooks/` (`.py` support modules), and 6 lifecycle hooks in `hooks.json`.",
        ),
        (
            True,
            True,
            "bundled `protocols/`, `reference/`, and `hooks/` (`.py` support modules), and 6 lifecycle hooks in `hooks.json`.",
        ),
    ):
        matrix_rules = _render_rules_md(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            include_mcp=True,
            coverage_counts=(21, 8, 29, 25, 10, 35),
            include_skills=has_hooks,
            has_bundled_hooks=has_hooks,
            has_bundled_references=has_refs,
        )
        assert len(matrix_rules.encode("utf-8")) <= MAX_RULE_BYTES
        assert expected_phrase in matrix_rules, (has_refs, has_hooks, matrix_rules)
        if not has_refs:
            assert "`reference/`" not in matrix_rules, (has_refs, has_hooks)
        if not has_hooks:
            assert "`hooks/`" not in matrix_rules, (has_refs, has_hooks)


def test_r16_s4_uninstall_preserves_custom_agents_on_explicit_empty_or_nonlist_agent_names(
    tmp_path: Path,
) -> None:
    """R16-S4: uninstall preserves user-owned agents/*.md when manifest defines agentNames (even [] or non-list) and only globs on legacy manifests omitting agentNames."""
    source = pin_plugin_root()

    # (a) Explicit "agentNames": [] must preserve agents/my-custom-agent.md
    agy_empty = tmp_path / "agy-r16-s4-empty"
    res_empty = install_antigravity(source, antigravity_home=agy_empty, include_skills=False)
    custom_agent = res_empty.plugin_dir / "agents" / "my-custom-agent.md"
    custom_agent.write_text("# User Custom Agent\n", encoding="utf-8")
    manifest_path = res_empty.plugin_dir / MANIFEST_NAME
    manifest_empty = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_empty["agentNames"] = []
    manifest_path.write_text(json.dumps(manifest_empty, indent=2) + "\n", encoding="utf-8")

    un_empty = uninstall_antigravity(antigravity_home=agy_empty)
    assert un_empty.removed is True
    assert custom_agent.is_file()
    assert custom_agent.read_text(encoding="utf-8") == "# User Custom Agent\n"
    stub_empty = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert stub_empty["installed"] is False

    # (b) Corrupt non-list "agentNames" fails safe and also preserves agents/my-custom-agent.md
    agy_corrupt = tmp_path / "agy-r16-s4-corrupt"
    res_corrupt = install_antigravity(source, antigravity_home=agy_corrupt, include_skills=False)
    custom_corrupt = res_corrupt.plugin_dir / "agents" / "my-custom-agent.md"
    custom_corrupt.write_text("# Keep on corrupt agentNames\n", encoding="utf-8")
    corrupt_manifest_path = res_corrupt.plugin_dir / MANIFEST_NAME
    manifest_corrupt = json.loads(corrupt_manifest_path.read_text(encoding="utf-8"))
    manifest_corrupt["agentNames"] = "not-a-list"
    corrupt_manifest_path.write_text(
        json.dumps(manifest_corrupt, indent=2) + "\n", encoding="utf-8"
    )

    un_corrupt = uninstall_antigravity(antigravity_home=agy_corrupt)
    assert un_corrupt.removed is True
    assert custom_corrupt.is_file()
    assert custom_corrupt.read_text(encoding="utf-8") == "# Keep on corrupt agentNames\n"

    # (c) Legacy manifest omitting "agentNames" completely keeps the glob fallback
    agy_legacy = tmp_path / "agy-r16-s4-legacy"
    res_legacy = install_antigravity(source, antigravity_home=agy_legacy, include_skills=False)
    legacy_manifest_path = res_legacy.plugin_dir / MANIFEST_NAME
    manifest_legacy = json.loads(legacy_manifest_path.read_text(encoding="utf-8"))
    del manifest_legacy["agentNames"]
    legacy_manifest_path.write_text(
        json.dumps(manifest_legacy, indent=2) + "\n", encoding="utf-8"
    )

    un_legacy = uninstall_antigravity(antigravity_home=agy_legacy)
    assert un_legacy.removed is True
    assert not res_legacy.plugin_dir.exists()


def test_r16_n3_no_skills_avoids_dangling_skills_links_in_global_and_workspace_agents(
    tmp_path: Path,
) -> None:
    """R16-N3: --no-skills keeps vendored command/skill paths (global) or ${PACT_PLUGIN_ROOT}/... (workspace) with zero dangling relative skills/ links."""
    from pact_harness.install.antigravity import _relativize_plugin_refs

    source = pin_plugin_root()
    root_str = str(source.resolve()).rstrip("/")

    # Direct helper check for script, command, skill, and bundled protocol refs under include_skills=False
    sample = (
        f"cmd={root_str}/commands/bootstrap.md "
        f"skill={root_str}/skills/pact-agent-teams/SKILL.md "
        f"script={root_str}/skills/pact-memory/scripts/cli.py "
        f"proto={root_str}/protocols/pact-variety.md"
    )
    rel_global = _relativize_plugin_refs(
        sample,
        source.resolve(),
        portable_workspace=False,
        installed_plugin_dir=tmp_path / "inst",
        include_skills=False,
    )
    assert rel_global == (
        f"cmd={root_str}/commands/bootstrap.md "
        f"skill={root_str}/skills/pact-agent-teams/SKILL.md "
        f"script={root_str}/skills/pact-memory/scripts/cli.py "
        "proto=protocols/pact-variety.md"
    )
    rel_ws = _relativize_plugin_refs(
        sample,
        source.resolve(),
        portable_workspace=True,
        installed_plugin_dir=tmp_path / "inst",
        include_skills=False,
    )
    assert rel_ws == (
        "cmd=${PACT_PLUGIN_ROOT}/commands/bootstrap.md "
        "skill=${PACT_PLUGIN_ROOT}/skills/pact-agent-teams/SKILL.md "
        "script=${PACT_PLUGIN_ROOT}/skills/pact-memory/scripts/cli.py "
        "proto=protocols/pact-variety.md"
    )

    # (a) Global --no-skills install: valid vendored paths, zero dangling skills/ links
    agy_global = tmp_path / "agy-r16-n3-global"
    res_global = install_antigravity(
        source, scope="global", antigravity_home=agy_global, include_skills=False
    )
    assert not (res_global.plugin_dir / "skills").exists()
    orch_global = (res_global.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    sec_global = (res_global.plugin_dir / "agents" / "pact-secretary.md").read_text(
        encoding="utf-8"
    )
    for forbidden in (
        "skills/pact-bootstrap/SKILL.md",
        "(skills/pact-teachback/SKILL.md",
        "(skills/pact-agent-teams/SKILL.md",
        f"{res_global.plugin_dir.resolve()}/skills/",
    ):
        assert forbidden not in orch_global
        assert forbidden not in sec_global
    assert f"{root_str}/commands/bootstrap.md" in orch_global
    assert f"{root_str}/skills/pact-teachback/SKILL.md" in orch_global
    assert f"{root_str}/skills/pact-agent-teams/SKILL.md" in orch_global
    assert "protocols/pact-variety.md" in orch_global
    assert f"{root_str}/protocols/" not in orch_global
    assert f"{root_str}/skills/pact-agent-teams/SKILL.md#on-completion--handoff-required" in sec_global
    assert "protocols/pact-variety.md" in sec_global
    assert f"{root_str}/protocols/" not in sec_global

    # (b) Workspace --no-skills install: ${PACT_PLUGIN_ROOT}/..., zero dangling skills/ links, zero host leaks
    ws_dir = tmp_path / "ws-r16-n3"
    ws_dir.mkdir(parents=True, exist_ok=True)
    res_ws = install_antigravity(
        source, scope="workspace", target=ws_dir, include_skills=False
    )
    assert not (res_ws.plugin_dir / "skills").exists()
    orch_ws = (res_ws.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    sec_ws = (res_ws.plugin_dir / "agents" / "pact-secretary.md").read_text(
        encoding="utf-8"
    )
    for forbidden in (
        "skills/pact-bootstrap/SKILL.md",
        "(skills/pact-teachback/SKILL.md",
        "(skills/pact-agent-teams/SKILL.md",
        ".agents/plugins/pact/skills/",
    ):
        assert forbidden not in orch_ws
        assert forbidden not in sec_ws
    assert "${PACT_PLUGIN_ROOT}/commands/bootstrap.md" in orch_ws
    assert "${PACT_PLUGIN_ROOT}/skills/pact-teachback/SKILL.md" in orch_ws
    assert "${PACT_PLUGIN_ROOT}/skills/pact-agent-teams/SKILL.md" in orch_ws
    assert "protocols/pact-variety.md" in orch_ws
    assert "${PACT_PLUGIN_ROOT}/protocols/" not in orch_ws
    assert "${PACT_PLUGIN_ROOT}/skills/pact-agent-teams/SKILL.md#on-completion--handoff-required" in sec_ws
    assert "protocols/pact-variety.md" in sec_ws
    assert "${PACT_PLUGIN_ROOT}/protocols/" not in sec_ws

    forbidden_host_paths = (
        root_str,
        str(ws_dir.resolve()),
        str(tmp_path.resolve()),
    )
    for file_path in res_ws.plugin_dir.rglob("*"):
        if file_path.is_file():
            content = file_path.read_text(encoding="utf-8", errors="replace")
            for needle in forbidden_host_paths:
                assert needle not in content, f"leaked {needle!r} into {file_path}"


def test_r17_b1_enforce_to_shadow_restores_default_git_commit_check_unless_opted_out(
    tmp_path: Path,
) -> None:
    """R17-B1: --mode enforce -> --mode shadow restores default git_commit_check when enforceGates is empty, unless explicitly opted out."""
    from pact_harness.adapters.antigravity_bridge import load_bridge_config, mode_of

    source = pin_plugin_root()

    # (a) --mode off -> --mode enforce -> --mode shadow restores enforceGates=["git_commit_check"]
    agy_a = tmp_path / "agy-r17-b1-a"
    install_antigravity(source, antigravity_home=agy_a, mode="off")
    enf_a = install_antigravity(source, antigravity_home=agy_a, mode="enforce")
    assert enf_a.mode == "enforce"
    assert enf_a.enforce_gates == ()
    sh_a = install_antigravity(source, antigravity_home=agy_a, mode="shadow")
    assert sh_a.mode == "shadow"
    assert sh_a.enforce_gates == ("git_commit_check",)
    assert sh_a.gates == {}
    assert mode_of("git_commit_check", load_bridge_config(sh_a.config_path)) == "enforce"

    # (b) --mode shadow --enforce-gate merge_guard_pre -> --mode enforce -> --mode shadow restores git_commit_check
    agy_b = tmp_path / "agy-r17-b1-b"
    install_antigravity(
        source,
        antigravity_home=agy_b,
        mode="shadow",
        enforce_gates=("merge_guard_pre",),
    )
    enf_b = install_antigravity(source, antigravity_home=agy_b, mode="enforce")
    assert enf_b.mode == "enforce"
    assert enf_b.enforce_gates == ()
    sh_b = install_antigravity(source, antigravity_home=agy_b, mode="shadow")
    assert sh_b.mode == "shadow"
    assert sh_b.enforce_gates == ("git_commit_check",)
    assert sh_b.gates == {}
    assert mode_of("git_commit_check", load_bridge_config(sh_b.config_path)) == "enforce"

    # (c) Explicit user opt-out under enforce (gates["git_commit_check"] = "shadow" or "off") stays opted out
    for opt_out_mode in ("shadow", "off"):
        agy_c = tmp_path / f"agy-r17-b1-optout-{opt_out_mode}"
        first_c = install_antigravity(source, antigravity_home=agy_c, mode="enforce")
        cfg_c = json.loads(first_c.config_path.read_text(encoding="utf-8"))
        cfg_c["enforceGates"] = []
        cfg_c.setdefault("gates", {})["git_commit_check"] = opt_out_mode
        first_c.config_path.write_text(json.dumps(cfg_c, indent=2) + "\n", encoding="utf-8")

        sh_c = install_antigravity(source, antigravity_home=agy_c, mode="shadow")
        assert sh_c.mode == "shadow"
        assert sh_c.enforce_gates == ()
        assert mode_of("git_commit_check", load_bridge_config(sh_c.config_path)) == opt_out_mode

    # (d) Hand-edited enforce config with shadowed T2-incompatible gate in enforceGates still restores git_commit_check
    agy_d = tmp_path / "agy-r17-b1-d"
    first_d = install_antigravity(source, antigravity_home=agy_d, mode="enforce")
    cfg_d = json.loads(first_d.config_path.read_text(encoding="utf-8"))
    cfg_d["enforceGates"] = ["merge_guard_pre"]
    cfg_d["gates"] = {"merge_guard_pre": "shadow"}
    first_d.config_path.write_text(json.dumps(cfg_d, indent=2) + "\n", encoding="utf-8")
    sh_d = install_antigravity(source, antigravity_home=agy_d, mode="shadow")
    assert sh_d.enforce_gates == ("git_commit_check",)
    assert sh_d.gates == {}

    # (e) Non-empty custom enforceGates under enforce is preserved on --mode shadow
    agy_e = tmp_path / "agy-r17-b1-e"
    install_antigravity(
        source,
        antigravity_home=agy_e,
        mode="shadow",
        enforce_gates=("worktree_guard",),
    )
    install_antigravity(source, antigravity_home=agy_e, mode="enforce")
    sh_e = install_antigravity(source, antigravity_home=agy_e, mode="shadow")
    assert sh_e.enforce_gates == ("worktree_guard",)
    assert mode_of("worktree_guard", load_bridge_config(sh_e.config_path)) == "enforce"


def test_r17_s2_and_s3_installed_plugin_zero_broken_markdown_links_across_all_modes(
    tmp_path: Path,
) -> None:
    """R17-S2 & R17-S3: wrapped skill references/full.md, bundled protocols/, and compiled commands have zero broken relative Markdown links across all 4 install modes."""
    import re

    from pact_harness.install.antigravity import _shift_wrapped_skill_links

    # Unit check on fenced code block, inline code span, backticked label, URL, anchor,
    # and repo-root-relative workspace plugin path preservation (COLD-R109-S2)
    sample_md = (
        "See [`pact-teachback`](../pact-teachback/SKILL.md#action) and "
        "[algedonic](../../protocols/algedonic.md) and "
        "[pyramid](references/test-pyramid.md) and "
        "[orch](../../commands/orchestrate.md#top) and "
        "[ws-root](.agents/plugins/pact) and "
        "[ws-hook](.agents/plugins/pact/hooks/shared/foo.py#top) and "
        "[ws-dot](./.agents/plugins/pact/skills/pact-memory/SKILL.md) and "
        "[ws-other](.agents/plugins/pact-other/foo.md) and "
        "[ext](https://example.com/a) and [anc](#local) and "
        "`[inline-code](../not-a-link.md)` and "
        "`[inline-ws](.agents/plugins/pact/hooks/bar.py)`.\n"
        "```markdown\n"
        "[inside-fence](../../protocols/algedonic.md)\n"
        "```\n"
        "~~~\n"
        "[inside-tilde](../pact-teachback/SKILL.md)\n"
        "~~~\n"
    )
    shifted = _shift_wrapped_skill_links(
        sample_md,
        command_stem_map={"orchestrate": "pact-orchestrate"},
    )
    assert "[`pact-teachback`](../../pact-teachback/SKILL.md#action)" in shifted
    assert "[algedonic](../../../protocols/algedonic.md)" in shifted
    assert "[pyramid](test-pyramid.md)" in shifted
    assert "[orch](../../pact-orchestrate/SKILL.md#top)" in shifted
    assert "[ws-root](.agents/plugins/pact)" in shifted
    assert "[ws-hook](.agents/plugins/pact/hooks/shared/foo.py#top)" in shifted
    assert "[ws-dot](.agents/plugins/pact/skills/pact-memory/SKILL.md)" in shifted
    assert "[ws-other](../.agents/plugins/pact-other/foo.md)" in shifted
    assert "../.agents/plugins/pact)" not in shifted
    assert "../.agents/plugins/pact/" not in shifted
    assert "[ext](https://example.com/a)" in shifted
    assert "[anc](#local)" in shifted
    assert "`[inline-code](../not-a-link.md)`" in shifted
    assert "`[inline-ws](.agents/plugins/pact/hooks/bar.py)`" in shifted
    assert "[inside-fence](../../protocols/algedonic.md)" in shifted
    assert "[inside-tilde](../pact-teachback/SKILL.md)" in shifted

    shifted_inline = _shift_wrapped_skill_links(
        sample_md,
        command_stem_map={"orchestrate": "pact-orchestrate"},
        include_inline_code=True,
    )
    assert "`[inline-code](../../not-a-link.md)`" in shifted_inline
    assert "`[inline-ws](.agents/plugins/pact/hooks/bar.py)`" in shifted_inline
    assert "../.agents/plugins/pact/" not in shifted_inline

    def _strip_fenced_blocks(text: str) -> str:
        kept: list[str] = []
        in_fence = False
        fence_char = ""
        fence_len = 0
        for line in text.splitlines(keepends=True):
            stripped = line.lstrip(" ")
            if not in_fence:
                m = re.match(r"^(`{3,}|~{3,})", stripped)
                if (
                    m
                    and len(line) - len(stripped) <= 3
                    and not (m.group(1)[0] == "`" and "`" in stripped[m.end() :])
                ):
                    in_fence = True
                    fence_char = m.group(1)[0]
                    fence_len = len(m.group(1))
                    continue
                kept.append(line)
            else:
                if (
                    len(line) - len(stripped) <= 3
                    and stripped.startswith(fence_char * fence_len)
                    and stripped.rstrip("\r\n \t").strip(fence_char) == ""
                ):
                    in_fence = False
        return "".join(kept)

    def _scan_inline_markdown_links(line: str) -> list[str]:
        """Independent CommonMark-aware inline link extractor (R25-C-N1: zero production regex imports)."""
        destinations: list[str] = []
        n = len(line)

        def _match_backtick_span(pos: int) -> int | None:
            run_end = pos
            while run_end < n and line[run_end] == "`":
                run_end += 1
            tick_len = run_end - pos
            k = run_end
            while k < n:
                if line[k] == "`":
                    c_end = k
                    while c_end < n and line[c_end] == "`":
                        c_end += 1
                    if c_end - k == tick_len:
                        return c_end
                    k = c_end
                else:
                    k += 1
            return None

        i = 0
        while i < n:
            ch = line[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "`":
                span_end = _match_backtick_span(i)
                if span_end is not None:
                    i = span_end
                else:
                    while i < n and line[i] == "`":
                        i += 1
                continue
            if ch == "[":
                # Scan link label, permitting nested brackets and inline backtick spans
                depth = 1
                j = i + 1
                while j < n and depth > 0:
                    if line[j] == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if line[j] == "`":
                        span_end = _match_backtick_span(j)
                        if span_end is not None:
                            j = span_end
                        else:
                            while j < n and line[j] == "`":
                                j += 1
                        continue
                    if line[j] == "[":
                        depth += 1
                    elif line[j] == "]":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                if depth == 0 and j + 1 < n and line[j + 1] == "(":
                    k = j + 2
                    while k < n and line[k] in (" ", "\t"):
                        k += 1
                    dest: str | None = None
                    if k < n and line[k] == "<":
                        end_a = k + 1
                        while end_a < n and line[end_a] != ">":
                            if line[end_a] == "\\" and end_a + 1 < n:
                                end_a += 2
                                continue
                            if line[end_a] == "<":
                                break
                            end_a += 1
                        if end_a < n and line[end_a] == ">":
                            dest = line[k + 1 : end_a]
                            k = end_a + 1
                    else:
                        start_d = k
                        paren_depth = 0
                        while k < n:
                            c = line[k]
                            if c == "\\" and k + 1 < n:
                                k += 2
                                continue
                            if c in (" ", "\t"):
                                break
                            if c == "(":
                                paren_depth += 1
                            elif c == ")":
                                if paren_depth == 0:
                                    break
                                paren_depth -= 1
                            k += 1
                        dest = line[start_d:k]
                    if dest is not None:
                        # Skip optional whitespace and optional title ("...", '...', (...)) up to ')'
                        while k < n and line[k] in (" ", "\t"):
                            k += 1
                        if k < n and line[k] in ('"', "'", "("):
                            quote_close = ")" if line[k] == "(" else line[k]
                            k += 1
                            while k < n and line[k] != quote_close:
                                if line[k] == "\\" and k + 1 < n:
                                    k += 2
                                    continue
                                k += 1
                            if k < n and line[k] == quote_close:
                                k += 1
                            while k < n and line[k] in (" ", "\t"):
                                k += 1
                        if k < n and line[k] == ")":
                            if dest:
                                destinations.append(dest)
                            i = k + 1
                            continue
            i += 1
        return destinations

    def _collect_broken_links(plugin_dir: Path) -> list[tuple[str, str]]:
        broken: list[tuple[str, str]] = []
        for md_file in sorted(plugin_dir.rglob("*.md")):
            rel_md = str(md_file.relative_to(plugin_dir))
            cleaned = _strip_fenced_blocks(md_file.read_text(encoding="utf-8"))
            for line in cleaned.splitlines():
                if "](" not in line:
                    continue
                for raw_target in _scan_inline_markdown_links(line):
                    if raw_target.lower().startswith(
                        ("http://", "https://", "mailto:", "file://", "data:")
                    ) or raw_target.startswith(("#", "${", "{")):
                        continue
                    path_part = raw_target.split("#", 1)[0]
                    if not path_part:
                        continue
                    target_path = Path(path_part)
                    if target_path.is_absolute():
                        exists = target_path.exists()
                    else:
                        # R18-S2: strict file-relative resolution with ZERO plugin_dir fallback
                        exists = (md_file.parent / target_path).exists()
                    if not exists:
                        broken.append((rel_md, raw_target))
        return broken

    # R25-C-N1 self-check: independent scanner catches broken links across syntaxes while ignoring code spans & fences
    scanner_probe_dir = tmp_path / "scanner-self-check"
    scanner_probe_dir.mkdir()
    (scanner_probe_dir / "present.md").write_text("# ok\n", encoding="utf-8")
    (scanner_probe_dir / "probe.md").write_text(
        "[ok](present.md) "
        "[plain-bad](missing.md) "
        "[`backtick-bad`](../missing-bt.md#sec) "
        '[angle-bad](<missing space.md> "title") '
        '[paren-bad](sub/file(1).md "t") '
        "[ext](https://example.com/nope) "
        "[anchor](#local) "
        "[tpl](${PACT_PLUGIN_ROOT}/missing.md) "
        "`[inline-code](ignored-single.md)` "
        "``[inline-code2](ignored-double.md)``\n"
        "```markdown\n"
        "[fenced-backtick](ignored-fence.md)\n"
        "```\n"
        "~~~\n"
        "[fenced-tilde](ignored-tilde.md)\n"
        "~~~\n",
        encoding="utf-8",
    )
    probe_broken = [target for _, target in _collect_broken_links(scanner_probe_dir)]
    assert probe_broken == [
        "missing.md",
        "../missing-bt.md#sec",
        "missing space.md",
        "sub/file(1).md",
    ], probe_broken

    source = pin_plugin_root()
    root_str = str(source.resolve()).rstrip("/")

    modes = [
        ("global-default", "global", True),
        ("ws-default", "workspace", True),
        ("global-noskills", "global", False),
        ("ws-noskills", "workspace", False),
    ]
    for label, scope_name, with_skills in modes:
        if scope_name == "global":
            res = install_antigravity(
                source,
                scope="global",
                antigravity_home=tmp_path / f"agy-{label}",
                include_skills=with_skills,
            )
        else:
            ws = tmp_path / f"ws-{label}"
            ws.mkdir(parents=True, exist_ok=True)
            res = install_antigravity(
                source,
                scope="workspace",
                target=ws,
                include_skills=with_skills,
            )
            forbidden_host = (root_str, str(ws.resolve()), str(tmp_path.resolve()))
            for file_path in res.plugin_dir.rglob("*"):
                if file_path.is_file():
                    text = file_path.read_text(encoding="utf-8", errors="replace")
                    for needle in forbidden_host:
                        assert needle not in text, f"{label}: leaked {needle!r} in {file_path}"

        broken = _collect_broken_links(res.plugin_dir)
        assert broken == [], f"{label} has broken Markdown links: {broken}"

        # R18-S2: agents/*.md links use strict depth-1 file-relative prefix (../protocols/...)
        architect_agent = (res.plugin_dir / "agents" / "pact-architect.md").read_text(
            encoding="utf-8"
        )
        assert "(../protocols/algedonic.md)" in architect_agent
        assert "(protocols/algedonic.md)" not in architect_agent

        proto_comp = (res.plugin_dir / "protocols" / "pact-completeness.md").read_text(
            encoding="utf-8"
        )
        proto_auth = (res.plugin_dir / "protocols" / "pact-completion-authority.md").read_text(
            encoding="utf-8"
        )
        if with_skills:
            assert "../skills/pact-orchestrate/SKILL.md" in proto_comp
            assert "../commands/orchestrate.md" not in proto_comp
            assert "../skills/pact-impact/SKILL.md" in proto_auth
            assert "../skills/pact-teachback/SKILL.md" in proto_auth

            # Wrapped vendored skill shifted links resolve directly from references/
            teams_full = (
                res.plugin_dir / "skills" / "pact-agent-teams" / "references" / "full.md"
            ).read_text(encoding="utf-8")
            assert "(../../../protocols/algedonic.md)" in teams_full
            assert "(../../pact-teachback/SKILL.md)" in teams_full
            assert "(../../protocols/" not in teams_full
            assert "(../pact-teachback/" not in teams_full

            testing_full = (
                res.plugin_dir / "skills" / "pact-testing-strategies" / "references" / "full.md"
            ).read_text(encoding="utf-8")
            assert "(test-pyramid.md)" in testing_full
            assert "(references/test-pyramid.md)" not in testing_full

            # Compiled command skill links use strict depth-2 (SKILL.md) and depth-3 (references/full.md)
            impact_skill = (
                res.plugin_dir / "skills" / "pact-impact" / "SKILL.md"
            ).read_text(encoding="utf-8")
            assert "(../../protocols/algedonic.md)" in impact_skill
            assert "(protocols/algedonic.md)" not in impact_skill
            assert "(../pact-orchestrate/SKILL.md)" in impact_skill
            compact_full = (
                res.plugin_dir / "skills" / "pact-compact" / "references" / "full.md"
            ).read_text(encoding="utf-8")
            assert "(../../../protocols/pact-communication-charter.md)" in compact_full
            assert "(protocols/pact-communication-charter.md)" not in compact_full
            assert "(../../pact-orchestrate/references/full.md#agent-stall-detection)" in compact_full
            wrap_skill = (
                res.plugin_dir / "skills" / "pact-wrap-up" / "SKILL.md"
            ).read_text(encoding="utf-8")
            assert "(../pact-pause/SKILL.md)" in wrap_skill
            wrap_full = (
                res.plugin_dir / "skills" / "pact-wrap-up" / "references" / "full.md"
            ).read_text(encoding="utf-8")
            assert "(../../pact-pause/SKILL.md)" in wrap_full
            # R32-N1: inline-backticked template links inside full.md also receive ../../../ prefix cleanly
            assert "(../../../protocols/pact-variety.md" in wrap_full
            assert "(protocols/pact-variety.md" not in wrap_full
            assert "../../../../../../protocols/" not in wrap_full
        else:
            expected_prefix = "${PACT_PLUGIN_ROOT}" if scope_name == "workspace" else root_str
            assert f"({expected_prefix}/commands/orchestrate.md)" in proto_comp
            assert "../commands/orchestrate.md" not in proto_comp
            assert f"({expected_prefix}/skills/pact-teachback/SKILL.md)" in proto_auth
            assert "../skills/pact-teachback/SKILL.md" not in proto_auth


def test_r18_n1_and_s2_commonmark_inline_fence_uppercase_scheme_and_depth_relativization(
    tmp_path: Path,
) -> None:
    """R18-N1 & R18-S2: inline triple-backtick spans do not open fences, uppercase URL schemes stay untouched, and link_depth shifts only Markdown links."""
    from pact_harness.install.antigravity import (
        _relativize_plugin_refs,
        _rewrite_markdown_links,
        _shift_wrapped_skill_links,
    )

    # R18-N1(a): line starting with inline triple-backtick span must NOT open an unclosed code fence
    inline_fence_md = "```inline``` text with [a](foo.md)\n[b](bar.md)\n"
    rewritten_inline = _rewrite_markdown_links(inline_fence_md, lambda p: f"../{p}")
    assert rewritten_inline == "```inline``` text with [a](../foo.md)\n[b](../bar.md)\n"

    # R18-N1(b): uppercase / mixed-case RFC 3986 schemes stay completely untouched
    scheme_md = (
        "[Site](HTTPS://example.com/Path) "
        "[Insecure](HTTP://example.com) "
        "[Mail](MAILTO:a@b.c) "
        "[Local](File:///etc/hosts) "
        "[Blob](DATA:text/plain,hi) "
        "[Rel](doc.md)\n"
    )
    shifted_schemes = _shift_wrapped_skill_links(scheme_md)
    assert "[Site](HTTPS://example.com/Path)" in shifted_schemes
    assert "[Insecure](HTTP://example.com)" in shifted_schemes
    assert "[Mail](MAILTO:a@b.c)" in shifted_schemes
    assert "[Local](File:///etc/hosts)" in shifted_schemes
    assert "[Blob](DATA:text/plain,hi)" in shifted_schemes
    assert "[Rel](../doc.md)" in shifted_schemes

    # R18-S2: link_depth prefixes Markdown links while keeping Read(file_path=...) prose plugin-root-relative
    root = tmp_path / "vendored-plugin"
    root_str = str(root.resolve()).rstrip("/")
    sample = (
        f'Read(file_path="{root_str}/protocols/pact-variety.md") and '
        f"[variety]({root_str}/protocols/pact-variety.md#top) and "
        f"[team]({root_str}/skills/pact-agent-teams/SKILL.md)"
    )
    depth1 = _relativize_plugin_refs(sample, root.resolve(), link_depth=1)
    assert 'Read(file_path="protocols/pact-variety.md")' in depth1
    assert "[variety](../protocols/pact-variety.md#top)" in depth1
    assert "[team](../skills/pact-agent-teams/SKILL.md)" in depth1

    depth3 = _relativize_plugin_refs(sample, root.resolve(), link_depth=3)
    assert 'Read(file_path="protocols/pact-variety.md")' in depth3
    assert "[variety](../../../protocols/pact-variety.md#top)" in depth3
    assert "[team](../../../skills/pact-agent-teams/SKILL.md)" in depth3

    # R32-N1: inline-backticked template Markdown links shift once while fenced blocks & prose stay intact
    inline_template = (
        f'`see [variety]({root_str}/protocols/pact-variety.md#q5)`\n'
        f"```\n[fenced]({root_str}/protocols/pact-variety.md#f)\n```\n"
    )
    shifted_inline = _relativize_plugin_refs(inline_template, root.resolve(), link_depth=3)
    assert "`see [variety](../../../protocols/pact-variety.md#q5)`" in shifted_inline
    assert "../../../../../../protocols/" not in shifted_inline
    assert "[fenced](protocols/pact-variety.md#f)" in shifted_inline

    # R74-Cold-S1: Read(file_path=...) calls stay CWD-resolvable on global, workspace, and
    # --no-skills installs, match Claim-on-Bootstrap triggers, and never re-strip when
    # installed_plugin_dir == resolved_plugin_root while keeping Markdown links file-relative.
    import re
    from pact_harness.adapters import antigravity_bridge

    same_root_res = _relativize_plugin_refs(
        sample,
        root.resolve(),
        installed_plugin_dir=root.resolve(),
        link_depth=1,
    )
    assert f'Read(file_path="{root_str}/protocols/pact-variety.md")' in same_root_res
    assert "[variety](../protocols/pact-variety.md#top)" in same_root_res
    assert "[team](../skills/pact-agent-teams/SKILL.md)" in same_root_res

    source = pin_plugin_root()
    read_call_re = re.compile(r'\bRead\(\s*file_path\s*=\s*["\']([^"\']+)["\']\s*\)')
    bare_read_re = re.compile(
        r'\bRead\(\s*file_path\s*=\s*["\'](?:protocols|skills|reference|agents)/'
    )
    required_protocol_files = (
        "protocols/pact-s5-policy.md",
        "protocols/algedonic.md",
        "protocols/pact-state-recovery.md",
        "protocols/pact-s4-tension.md",
        "protocols/pact-completion-authority.md",
    )

    # (a) Global install: all 10 concrete Read(file_path=...) resolve under <resolved_destination>
    g_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=tmp_path / "r74-global-home",
        include_mcp=False,
        include_skills=True,
    )
    g_orch = (g_res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    assert bare_read_re.search(g_orch) is None
    g_read_paths = read_call_re.findall(g_orch)
    g_concrete = [p for p in g_read_paths if not p.endswith("/pact-X.md")]
    assert len(g_concrete) == 10, g_concrete
    g_prefix = str(g_res.plugin_dir.resolve()).rstrip("/") + "/"
    for p in g_concrete:
        assert p.startswith(g_prefix), p
        assert Path(p).is_file(), p
    for req in required_protocol_files:
        assert f"{g_prefix}{req}" in g_concrete
    g_boot_path = f"{g_prefix}skills/pact-bootstrap/SKILL.md"
    assert g_boot_path in g_concrete
    unrelated_cwd = tmp_path / "r74-unrelated-project"
    unrelated_cwd.mkdir()
    assert antigravity_bridge._is_bootstrap_read_trigger(
        {"toolCall": {"name": "read_file", "args": {"Path": g_boot_path}}, "cwd": str(unrelated_cwd)},
        config_dir=g_res.plugin_dir,
    )
    # Markdown links stay file-relative (../protocols/..., ../skills/...)
    assert "(../protocols/" in g_orch
    assert "(../skills/" in g_orch

    # (b) Workspace install: all 10 concrete Read(file_path=...) use portable .agents/plugins/pact/
    ws_repo = tmp_path / "r74-ws-repo"
    ws_repo.mkdir()
    ws_res = install_antigravity(
        source,
        scope="workspace",
        target=ws_repo,
        include_mcp=False,
        include_skills=True,
    )
    ws_orch = (ws_res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    assert bare_read_re.search(ws_orch) is None
    assert str(source.resolve()) not in ws_orch
    assert str(ws_repo.resolve()) not in ws_orch
    ws_read_paths = read_call_re.findall(ws_orch)
    ws_concrete = [p for p in ws_read_paths if not p.endswith("/pact-X.md")]
    assert len(ws_concrete) == 10, ws_concrete
    ws_prefix = f".agents/plugins/{PLUGIN_NAME}/"
    for p in ws_concrete:
        assert p.startswith(ws_prefix), p
        assert (ws_repo / p).is_file(), p
    for req in required_protocol_files:
        assert f"{ws_prefix}{req}" in ws_concrete
    ws_boot_path = f"{ws_prefix}skills/pact-bootstrap/SKILL.md"
    assert ws_boot_path in ws_concrete
    assert antigravity_bridge._is_bootstrap_read_trigger(
        {"toolCall": {"name": "read_file", "args": {"Path": ws_boot_path}}, "cwd": str(ws_repo)},
        project_dir=str(ws_repo),
    )
    assert "(../protocols/" in ws_orch
    assert "(../skills/" in ws_orch

    # (c) --no-skills (global & workspace): protocols stay prefixed; commands/bootstrap.md stays unbundled
    g_ns_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=tmp_path / "r74-global-noskills",
        include_mcp=False,
        include_skills=False,
    )
    g_ns_orch = (g_ns_res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    g_ns_paths = read_call_re.findall(g_ns_orch)
    g_ns_prefix = str(g_ns_res.plugin_dir.resolve()).rstrip("/") + "/"
    for req in required_protocol_files:
        full_req = f"{g_ns_prefix}{req}"
        assert full_req in g_ns_paths
        assert Path(full_req).is_file()
    assert f"{str(source.resolve()).rstrip('/')}/commands/bootstrap.md" in g_ns_paths

    ws_ns_repo = tmp_path / "r74-ws-noskills"
    ws_ns_repo.mkdir()
    ws_ns_res = install_antigravity(
        source,
        scope="workspace",
        target=ws_ns_repo,
        include_mcp=False,
        include_skills=False,
    )
    ws_ns_orch = (ws_ns_res.plugin_dir / "agents" / "pact-orchestrator.md").read_text(
        encoding="utf-8"
    )
    ws_ns_paths = read_call_re.findall(ws_ns_orch)
    for req in required_protocol_files:
        rel_req = f"{ws_prefix}{req}"
        assert rel_req in ws_ns_paths
        assert (ws_ns_repo / rel_req).is_file()
    assert "${PACT_PLUGIN_ROOT}/commands/bootstrap.md" in ws_ns_paths


def test_r18_n2_r19_s2_and_r19_n1_shim_jwt_redaction_and_broken_import_cli_override_fail_closed(
    tmp_path: Path,
) -> None:
    """Merged R18-N2/R19-S2 & R19-N1: stdlib shim redacts short-sig & trailing-dot JWTs completely, and broken-import fallback denies invalid CLI path overrides under mode='off'."""
    from pact_harness.adapters import antigravity_bridge

    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r19-shim"
    res = install_antigravity(
        source,
        antigravity_home=agy_home,
        include_mcp=False,
        include_skills=False,
    )
    shim_path = res.plugin_dir / "scripts" / "pact-hook.py"
    shim_src = shim_path.read_text(encoding="utf-8")

    # Byte-exact JWT regex parity with antigravity_bridge._SECRET_REDACTION_PATTERNS
    bridge_jwt_patterns = [
        p.pattern for p in antigravity_bridge._SECRET_REDACTION_PATTERNS if "eyJ" in p.pattern
    ]
    assert bridge_jwt_patterns == [
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?"
    ]
    assert r're.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?")' in shim_src

    # Render a standalone shim with no checkout src so PYTHONPATH controls import behavior cleanly
    broken_dir = tmp_path / "broken-plugin-r19"
    (broken_dir / "scripts").mkdir(parents=True)
    standalone_shim = broken_dir / "scripts" / "pact-hook.py"
    standalone_shim.write_text(
        _render_hook_shim(checkout_src=None),
        encoding="utf-8",
    )
    standalone_shim.chmod(0o755)

    # 1) R18-N2 / R19-S2: poison pact_harness import with short-sig JWT and unsigned trailing-dot JWT
    short_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig123"
    trailing_dot_jwt = "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
    poison_dir = tmp_path / "poison-jwt"
    (poison_dir / "pact_harness" / "adapters").mkdir(parents=True)
    (poison_dir / "pact_harness" / "__init__.py").write_text("", encoding="utf-8")
    (poison_dir / "pact_harness" / "adapters" / "__init__.py").write_text("", encoding="utf-8")
    (poison_dir / "pact_harness" / "adapters" / "antigravity_bridge.py").write_text(
        f'raise RuntimeError("auth failed token1={short_jwt} token2={trailing_dot_jwt} done")\n',
        encoding="utf-8",
    )
    (broken_dir / "pact-config.json").write_text(
        json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"]}) + "\n",
        encoding="utf-8",
    )
    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r19",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        }
    )
    jwt_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "PYTHONPATH": str(poison_dir),
    }
    proc_jwt = subprocess.run(
        [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse"],
        input=pretool_stdin,
        capture_output=True,
        text=True,
        cwd=str(broken_dir),
        env=jwt_env,
        timeout=20,
    )
    assert proc_jwt.returncode == 0, proc_jwt.stderr
    jwt_payload = json.loads(proc_jwt.stdout.strip())
    assert jwt_payload["decision"] == "deny"
    for channel in (proc_jwt.stderr, jwt_payload["reason"]):
        assert "[REDACTED]" in channel, channel
        assert "eyJ" not in channel, channel
        assert "sig123" not in channel, channel
        assert "[REDACTED]." not in channel, channel

    # 2) R19-N1: under mode="off", broken-import fallback denies invalid CLI path overrides
    (broken_dir / "pact-config.json").write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n",
        encoding="utf-8",
    )
    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "broken-src-r19-n1")
    broken_env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "PYTHONPATH": str(broken_pkg_root),
    }
    _assert_broken_pact_harness_shadows(broken_env)
    valid_override_dir = tmp_path / "valid-override-r19"
    valid_override_dir.mkdir()

    deny_cases = [
        ["--event", "PreToolUse", "--state-root", "../bad"],
        ["--event", "PreToolUse", "--state-root=../bad"],
        ["--event", "PreToolUse", "--warm-socket", "../bad.sock"],
        ["--event", "PreToolUse", "--warm-socket=./bad.sock"],
        ["--event", "PreToolUse", "--state-root"],
        ["--event", "PreToolUse", "--state-root", "--event", "PreToolUse"],
        ["--event", "PreToolUse", "--warm-socket"],
        ["--event", "PreToolUse", "--plugin-root"],
        ["--event", "PreToolUse", "--python"],
        ["--event", "PreToolUse", "--plugin-root", "/tmp/bad\x1b[31m"],
        ["--event", "PreToolUse", "--python", "python3\n"],
    ]
    for argv in deny_cases:
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(broken_dir),
            env=broken_env,
            timeout=20,
        )
        assert proc.returncode == 0, (argv, proc.stderr)
        assert "simulated broken pact_harness" in proc.stderr, (argv, proc.stderr)
        payload = json.loads(proc.stdout.strip())
        assert payload["decision"] == "deny", (argv, payload)
        assert payload["reason"].startswith("PACT harness unavailable:"), (argv, payload)

    allow_cases = [
        ["--event", "PreToolUse"],
        [
            "--event",
            "PreToolUse",
            "--state-root",
            str(valid_override_dir),
            "--warm-socket",
            str(valid_override_dir / "worker.sock"),
        ],
        ["--event", "PreToolUse", "--", "--state-root", "../ignored-after-double-dash"],
    ]
    for argv in allow_cases:
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(broken_dir),
            env=broken_env,
            timeout=20,
        )
        assert proc.returncode == 0, (argv, proc.stderr)
        assert "simulated broken pact_harness" in proc.stderr, (argv, proc.stderr)
        payload = json.loads(proc.stdout.strip())
        assert payload == {"decision": "allow"}, (argv, payload)


def test_r19_n2_wrapped_skill_headers_report_exact_references_full_md_byte_sizes(
    tmp_path: Path,
) -> None:
    """R19-N2: all 11 wrapped skills (4 vendored + 7 command) report exact on-disk references/full.md st_size in SKILL.md."""
    import re

    source = pin_plugin_root()
    header_re = re.compile(r"> \*\*Full instructions \(([0-9,]+) bytes\)\*\*:")

    ws_dir = tmp_path / "ws-r19-n2"
    ws_dir.mkdir()
    installs = [
        (
            "global",
            install_antigravity(
                source, scope="global", antigravity_home=tmp_path / "agy-r19-n2"
            ),
        ),
        (
            "workspace",
            install_antigravity(source, scope="workspace", target=ws_dir),
        ),
    ]
    for label, res in installs:
        manifest = json.loads((res.plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
        wrapped_names = sorted(manifest["wrappedSkillNames"])
        assert len(wrapped_names) == 11, (label, wrapped_names)
        for skill_name in wrapped_names:
            skill_dir = res.plugin_dir / "skills" / skill_name
            skill_md_path = skill_dir / "SKILL.md"
            full_ref_path = skill_dir / "references" / "full.md"
            assert full_ref_path.is_file(), (label, skill_name)
            skill_md_text = skill_md_path.read_text(encoding="utf-8")
            assert len(skill_md_text.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
            match = header_re.search(skill_md_text)
            assert match is not None, (label, skill_name, skill_md_text[:300])
            reported = int(match.group(1).replace(",", ""))
            actual = full_ref_path.stat().st_size
            assert reported == actual, (label, skill_name, reported, actual)


def test_r20_s4_known_gate_ids_loads_antigravity_gate_matrix_not_dsh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R20-S4: _known_gate_ids() reads docs/conformance/antigravity-gate-matrix.json rather than DSH's gate-matrix.json."""
    from pact_harness.install import antigravity as agy_install_mod

    harness_root = paths.find_harness_root()
    assert harness_root is not None
    real_matrix_path = harness_root / "docs" / "conformance" / "antigravity-gate-matrix.json"
    template = json.loads(real_matrix_path.read_text(encoding="utf-8"))
    base_row = dict(template["rows"][0])

    fake_root = tmp_path / "fake-harness-r20-s4"
    conf_dir = fake_root / "docs" / "conformance"
    conf_dir.mkdir(parents=True)

    agy_matrix = {**template, "rows": [{**base_row, "gate": "antigravity_only_test_gate"}]}
    dsh_matrix = {**template, "rows": [{**base_row, "gate": "dsh_only_test_gate"}]}
    agy_path = conf_dir / "antigravity-gate-matrix.json"
    dsh_path = conf_dir / "gate-matrix.json"
    agy_path.write_text(json.dumps(agy_matrix, indent=2) + "\n", encoding="utf-8")
    dsh_path.write_text(json.dumps(dsh_matrix, indent=2) + "\n", encoding="utf-8")

    monkeypatch.setattr(agy_install_mod, "find_harness_root", lambda: fake_root)
    assert _known_gate_ids() == frozenset({"antigravity_only_test_gate"})

    # Still succeeds when DSH's gate-matrix.json is completely absent
    dsh_path.unlink()
    assert _known_gate_ids() == frozenset({"antigravity_only_test_gate"})


def test_r20_n1_relativize_plugin_refs_respects_command_stem_map_and_avoids_double_pact_prefix(
    tmp_path: Path,
) -> None:
    """R20-N1: _relativize_plugin_refs() honors command_stem_map (leaving unmapped commands intact / ${PACT_PLUGIN_ROOT}) and never double-prefixes pact-* stems."""
    import shutil

    from pact_harness.install.antigravity import _relativize_plugin_refs

    root = tmp_path / "vendored-r20-n1"
    root_str = str(root.resolve()).rstrip("/")
    sample = (
        f"[tg]({root_str}/commands/telegram-setup.md) "
        f"[boot]({root_str}/commands/bootstrap.md) "
        f"[prefixed]({root_str}/commands/pact-bootstrap.md)"
    )
    stem_map = {"bootstrap": "pact-bootstrap", "pact-bootstrap": "pact-bootstrap"}

    # 1) Global with command_stem_map: unmapped telegram-setup stays at vendored path; mapped/prefixed rewrite cleanly
    rel_global = _relativize_plugin_refs(
        sample,
        root.resolve(),
        portable_workspace=False,
        include_skills=True,
        link_depth=1,
        command_stem_map=stem_map,
    )
    assert f"[tg]({root_str}/commands/telegram-setup.md)" in rel_global
    assert "pact-telegram-setup" not in rel_global
    assert "[boot](../skills/pact-bootstrap/SKILL.md)" in rel_global
    assert "[prefixed](../skills/pact-bootstrap/SKILL.md)" in rel_global
    assert "pact-pact-bootstrap" not in rel_global

    # 2) Workspace with command_stem_map: unmapped telegram-setup becomes portable ${PACT_PLUGIN_ROOT}/commands/telegram-setup.md
    rel_ws = _relativize_plugin_refs(
        sample,
        root.resolve(),
        portable_workspace=True,
        include_skills=True,
        link_depth=1,
        command_stem_map=stem_map,
    )
    assert "[tg](${PACT_PLUGIN_ROOT}/commands/telegram-setup.md)" in rel_ws
    assert "pact-telegram-setup" not in rel_ws
    assert root_str not in rel_ws
    assert "[boot](../skills/pact-bootstrap/SKILL.md)" in rel_ws
    assert "[prefixed](../skills/pact-bootstrap/SKILL.md)" in rel_ws

    # 3) Direct call with command_stem_map=None never double-prefixes already pact--prefixed stems
    rel_fallback = _relativize_plugin_refs(
        sample,
        root.resolve(),
        portable_workspace=False,
        include_skills=True,
        link_depth=0,
        command_stem_map=None,
    )
    assert "[boot](skills/pact-bootstrap/SKILL.md)" in rel_fallback
    assert "[prefixed](skills/pact-bootstrap/SKILL.md)" in rel_fallback
    assert "pact-pact-bootstrap" not in rel_fallback

    # 4) End-to-end install threading command_stem_map into agents and wrapped command skills
    source = pin_plugin_root()
    synth_plugin = tmp_path / "synth-plugin-r20-n1"
    shutil.copytree(source, synth_plugin, symlinks=True)
    # Create an uncompiled non-command file under commands/ (not a compiled skill) or link to nonexistent telegram-setup.md
    (synth_plugin / "commands" / "telegram-setup.md").unlink(missing_ok=True)
    extra_ref = (
        "\nSee [Telegram Setup](${CLAUDE_PLUGIN_ROOT}/commands/telegram-setup.md) "
        "and [Boot](${CLAUDE_PLUGIN_ROOT}/commands/pact-bootstrap.md).\n"
    )
    orch_src = synth_plugin / "agents" / "pact-orchestrator.md"
    orch_src.write_text(orch_src.read_text(encoding="utf-8") + extra_ref, encoding="utf-8")
    compact_src = synth_plugin / "commands" / "comPACT.md"
    compact_src.write_text(compact_src.read_text(encoding="utf-8") + extra_ref, encoding="utf-8")

    synth_root_str = str(synth_plugin.resolve()).rstrip("/")
    res_g = install_antigravity(
        synth_plugin, scope="global", antigravity_home=tmp_path / "agy-r20-n1-g"
    )
    orch_g = (res_g.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    compact_full_g = (
        res_g.plugin_dir / "skills" / "pact-compact" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert f"[Telegram Setup]({synth_root_str}/commands/telegram-setup.md)" in orch_g
    assert "[Boot](../skills/pact-bootstrap/SKILL.md)" in orch_g
    assert "pact-telegram-setup" not in orch_g
    assert "pact-pact-bootstrap" not in orch_g
    assert f"[Telegram Setup]({synth_root_str}/commands/telegram-setup.md)" in compact_full_g
    assert "[Boot](../../../skills/pact-bootstrap/SKILL.md)" in compact_full_g
    assert "pact-telegram-setup" not in compact_full_g
    assert "pact-pact-bootstrap" not in compact_full_g

    ws_dir = tmp_path / "ws-r20-n1"
    ws_dir.mkdir()
    res_w = install_antigravity(synth_plugin, scope="workspace", target=ws_dir)
    orch_w = (res_w.plugin_dir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
    compact_full_w = (
        res_w.plugin_dir / "skills" / "pact-compact" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert "[Telegram Setup](${PACT_PLUGIN_ROOT}/commands/telegram-setup.md)" in orch_w
    assert "[Telegram Setup](${PACT_PLUGIN_ROOT}/commands/telegram-setup.md)" in compact_full_w
    assert synth_root_str not in orch_w
    assert synth_root_str not in compact_full_w
    assert "pact-telegram-setup" not in orch_w
    assert "pact-telegram-setup" not in compact_full_w


def test_r21_b1_shim_unexpandable_config_path_fails_closed_across_healthy_and_broken_import(
    tmp_path: Path,
) -> None:
    """R21-B1: unexpandable ~no_such_user_xyz or poisoned-HOME --config fails closed (exit 0 + deny) on BOTH healthy and broken-import scripts/pact-hook.py."""
    source = pin_plugin_root()
    src_root = str((paths.find_harness_root() / "python" / "src").resolve())

    # Healthy installed plugin with mode="off" default config
    agy_home = tmp_path / "agy-r21-b1"
    res = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="off",
        include_mcp=False,
        include_skills=False,
    )
    healthy_dir = res.plugin_dir

    # Broken-import standalone shim also with mode="off" default config
    broken_dir = tmp_path / "broken-r21-b1"
    (broken_dir / "scripts").mkdir(parents=True)
    broken_shim = broken_dir / "scripts" / "pact-hook.py"
    broken_shim.write_text(_render_hook_shim(checkout_src=None), encoding="utf-8")
    broken_shim.chmod(0o755)
    (broken_dir / "pact-config.json").write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n",
        encoding="utf-8",
    )

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r21-b1",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        }
    )

    # MIN-R22-01: create a real mode="off" config inside a control-char HOME so ablating
    # post-expanduser control checks in either _safe_expand_config_path or load_bridge_config
    # would read mode="off" and fail open (allow) instead of denying.
    poison_home = tmp_path / "evil\x1b[31m"
    poison_home.mkdir(parents=True, exist_ok=True)
    (poison_home / "pact-config.json").write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n",
        encoding="utf-8",
    )

    base_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    cases: list[tuple[str, list[str], dict[str, str]]] = [
        (
            "space_unexpandable",
            ["--event", "PreToolUse", "--config", "~no_such_user_xyz/pact-config.json"],
            {},
        ),
        (
            "eq_unexpandable",
            ["--event", "PreToolUse", "--config=~no_such_user_xyz/pact-config.json"],
            {},
        ),
        (
            "poisoned_home_tilde_config",
            ["--event", "PreToolUse", "--config", "~/pact-config.json"],
            {"HOME": str(poison_home)},
        ),
        (
            "poisoned_home_tilde_config_eq",
            ["--event", "PreToolUse", "--config=~/pact-config.json"],
            {"HOME": str(poison_home)},
        ),
    ]

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "broken-src-r21-b1")
    _assert_broken_pact_harness_shadows({**base_env, "PYTHONPATH": str(broken_pkg_root)})

    for label, argv, extra_env in cases:
        for mode_label, cwd_dir, env_map in (
            ("healthy", healthy_dir, {**base_env, "PYTHONPATH": src_root, **extra_env}),
            ("broken", broken_dir, {**base_env, "PYTHONPATH": str(broken_pkg_root), **extra_env}),
        ):
            proc = subprocess.run(
                [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(cwd_dir),
                env=env_map,
                timeout=20,
            )
            assert proc.returncode == 0, (label, mode_label, proc.returncode, proc.stderr)
            assert "Traceback" not in proc.stderr, (label, mode_label, proc.stderr)
            if mode_label == "broken":
                assert "simulated broken pact_harness" in proc.stderr, (label, proc.stderr)
            else:
                assert "simulated broken pact_harness" not in proc.stderr, (label, proc.stderr)
            line = proc.stdout.strip()
            assert "\n" not in line, (label, mode_label, proc.stdout)
            payload = json.loads(line)
            assert payload.get("decision") == "deny", (label, mode_label, payload)
            assert str(payload.get("reason", "")).startswith(
                "PACT harness unavailable:"
            ), (label, mode_label, payload)

    # COLD-R108-S2: healthy-bridge vs broken-import shim parity when plugin_dir contains
    # unsafe characters (NBSP, bidi/control, surrogateescape bytes) AND explicit --config
    # or clean --help/-h is passed, while preserving exact fail-closed parity without
    # --config and preserving default_config_path binding on malformed help / post-'--'.
    clean_off_cfg = tmp_path / "cold-r108-s2-off.json"
    clean_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n",
        encoding="utf-8",
    )
    clean_enf_cfg = tmp_path / "cold-r108-s2-enf.json"
    clean_enf_cfg.write_text(
        json.dumps({"mode": "enforce", "pluginRoot": str(source.resolve())}) + "\n",
        encoding="utf-8",
    )

    unsafe_plugin_dirs: list[tuple[str, str]] = []
    for ulbl, udirname in (
        ("nbsp", "plug\u00a0in"),
        ("bidi", "plug\u202ein"),
        ("ctrl", "plug\x1bin"),
    ):
        udir = tmp_path / f"r108-s2-{ulbl}" / udirname
        (udir / "scripts").mkdir(parents=True)
        ushim = udir / "scripts" / "pact-hook.py"
        ushim.write_text(_render_hook_shim(checkout_src=None), encoding="utf-8")
        ushim.chmod(0o755)
        (udir / "pact-config.json").write_text(
            json.dumps({"mode": "off", "enforceGates": []}) + "\n",
            encoding="utf-8",
        )
        unsafe_plugin_dirs.append((ulbl, str(udir)))

    # APFS-safe non-UTF-8 surrogateescape plugin_dir without pytest.skip
    surr_pdir_bytes = os.fsencode(tmp_path) + b"/r108-s2-surr/plug_\x80_in"
    try:
        os.makedirs(surr_pdir_bytes + b"/scripts", exist_ok=True)
        with open(surr_pdir_bytes + b"/scripts/pact-hook.py", "wb") as fh:
            fh.write(_render_hook_shim(checkout_src=None).encode("utf-8"))
        os.chmod(surr_pdir_bytes + b"/scripts/pact-hook.py", 0o755)
        with open(surr_pdir_bytes + b"/pact-config.json", "wb") as fh:
            fh.write((json.dumps({"mode": "off", "enforceGates": []}) + "\n").encode("utf-8"))
        unsafe_plugin_dirs.append(("surrogateescape", os.fsdecode(surr_pdir_bytes)))
    except OSError:
        if sys.platform.startswith("linux"):
            raise

    for ulbl, udir_str in unsafe_plugin_dirs:
        for mode_label, env_map in (
            ("healthy", {**base_env, "PYTHONPATH": src_root}),
            ("broken", {**base_env, "PYTHONPATH": str(broken_pkg_root)}),
        ):
            # Explicit --config <clean off> (both space and '=' forms) -> allow on BOTH paths
            for cfg_argv in (
                ["--event", "PreToolUse", "--config", str(clean_off_cfg)],
                ["--event", "PreToolUse", f"--config={clean_off_cfg}"],
            ):
                p_ok = subprocess.run(
                    [sys.executable, "-P", "./scripts/pact-hook.py", *cfg_argv],
                    input=pretool_stdin,
                    capture_output=True,
                    text=True,
                    cwd=udir_str,
                    env=env_map,
                    timeout=20,
                )
                assert p_ok.returncode == 0, (ulbl, mode_label, cfg_argv, p_ok.stderr)
                assert json.loads(p_ok.stdout.strip()) == {"decision": "allow"}, (
                    ulbl,
                    mode_label,
                    cfg_argv,
                    p_ok.stdout,
                )

            # Without explicit --config (or with malformed --help / dangling --config=) -> deny on BOTH paths
            for deny_argv in (
                ["--event", "PreToolUse"],
                ["--event", "PreToolUse", "--bogus", "--help"],
                ["--event", "PreToolUse", "--config=", "--help"],
            ):
                p_deny = subprocess.run(
                    [sys.executable, "-P", "./scripts/pact-hook.py", *deny_argv],
                    input=pretool_stdin,
                    capture_output=True,
                    text=True,
                    cwd=udir_str,
                    env=env_map,
                    timeout=20,
                )
                assert p_deny.returncode == 0, (ulbl, mode_label, deny_argv, p_deny.stderr)
                deny_payload = json.loads(p_deny.stdout.strip())
                assert deny_payload.get("decision") == "deny", (
                    ulbl,
                    mode_label,
                    deny_argv,
                    deny_payload,
                )
                assert str(deny_payload.get("reason", "")).startswith(
                    "PACT harness unavailable:"
                ), (ulbl, mode_label, deny_argv, deny_payload)

            # Clean --help / -h under unsafe plugin_dir: healthy prints usage (rc=0), broken emits {} (rc=0)
            for help_argv in (["--help"], ["-h"]):
                p_help = subprocess.run(
                    [sys.executable, "-P", "./scripts/pact-hook.py", *help_argv],
                    input="",
                    capture_output=True,
                    text=True,
                    cwd=udir_str,
                    env=env_map,
                    timeout=20,
                )
                assert p_help.returncode == 0, (ulbl, mode_label, help_argv, p_help.stderr)
                if mode_label == "healthy":
                    assert "usage:" in p_help.stdout.lower(), (ulbl, help_argv, p_help.stdout)
                else:
                    assert json.loads(p_help.stdout.strip()) == {}, (ulbl, help_argv, p_help.stdout)

    # Clean mode="off" plugin_dir contrasts (kill '--' break & clean-help guard mutants):
    # post-'--' --config and malformed --bogus --help must still bind default_config_path (mode="off" -> allow)
    for contrast_argv in (
        ["--event", "PreToolUse", "--", "--config", str(clean_enf_cfg)],
        ["--event", "PreToolUse", "--bogus", "--help"],
    ):
        for mode_label, cwd_dir, env_map in (
            ("healthy", healthy_dir, {**base_env, "PYTHONPATH": src_root}),
            ("broken", broken_dir, {**base_env, "PYTHONPATH": str(broken_pkg_root)}),
        ):
            p_contrast = subprocess.run(
                [sys.executable, "-P", "./scripts/pact-hook.py", *contrast_argv],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(cwd_dir),
                env=env_map,
                timeout=20,
            )
            assert p_contrast.returncode == 0, (mode_label, contrast_argv, p_contrast.stderr)
            assert json.loads(p_contrast.stdout.strip()) == {"decision": "allow"}, (
                mode_label,
                contrast_argv,
                p_contrast.stdout,
            )


def test_r21_s1_mode_off_plugin_root_and_python_parity_across_healthy_and_broken_shim(
    tmp_path: Path,
) -> None:
    """R21-S1 / R61-C-S1: 1:1 healthy-vs-broken-import mode='off' parity on pluginRoot/--plugin-root and python/--python."""
    source = pin_plugin_root()
    src_root = str((paths.find_harness_root() / "python" / "src").resolve())

    agy_home = tmp_path / "agy-r21-s1"
    res = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="off",
        include_mcp=False,
        include_skills=False,
    )
    healthy_dir = res.plugin_dir

    broken_dir = tmp_path / "broken-r21-s1"
    (broken_dir / "scripts").mkdir(parents=True)
    broken_shim = broken_dir / "scripts" / "pact-hook.py"
    broken_shim.write_text(_render_hook_shim(checkout_src=None), encoding="utf-8")
    broken_shim.chmod(0o755)
    (broken_dir / "pact-config.json").write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n",
        encoding="utf-8",
    )

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r21-s1",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        }
    )

    cfg_dir = tmp_path / "r21-s1-configs"
    cfg_dir.mkdir()
    off_plain = cfg_dir / "off-plain.json"
    off_plain.write_text(json.dumps({"mode": "off", "enforceGates": []}) + "\n", encoding="utf-8")
    off_tilde_plugin = cfg_dir / "off-tilde-plugin.json"
    off_tilde_plugin.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "pluginRoot": "~/plugin"}) + "\n",
        encoding="utf-8",
    )
    off_baduser_plugin = cfg_dir / "off-baduser-plugin.json"
    off_baduser_plugin.write_text(
        json.dumps(
            {"mode": "off", "enforceGates": [], "pluginRoot": "~no_such_user_xyz/plugin"}
        )
        + "\n",
        encoding="utf-8",
    )
    off_tilde_python = cfg_dir / "off-tilde-python.json"
    off_tilde_python.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "python": "~/py"}) + "\n",
        encoding="utf-8",
    )
    off_ctrl_python = cfg_dir / "off-ctrl-python.json"
    off_ctrl_python.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "python": "/tmp/py\n"}) + "\n",
        encoding="utf-8",
    )

    base_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    poison_env = {"HOME": "/tmp/evil\x1b[31m"}

    parity_cases: list[tuple[str, list[str], dict[str, str], str]] = [
        (
            "cfg_plugin_root_poisoned_home",
            ["--event", "PreToolUse", "--config", str(off_tilde_plugin)],
            poison_env,
            "deny",
        ),
        (
            "cfg_plugin_root_unknown_user",
            ["--event", "PreToolUse", "--config", str(off_baduser_plugin)],
            {},
            "deny",
        ),
        (
            "cli_plugin_root_unknown_user",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--plugin-root",
                "~no_such_user_xyz/p",
            ],
            {},
            "deny",
        ),
        (
            "cli_plugin_root_poisoned_home",
            ["--event", "PreToolUse", "--config", str(off_plain), "--plugin-root", "~/p"],
            poison_env,
            "deny",
        ),
        (
            "cli_python_tilde_unknown_user_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "~no_such_user_xyz/py",
            ],
            {},
            "deny",
        ),
        (
            "cfg_python_tilde_poisoned_home_denies",
            ["--event", "PreToolUse", "--config", str(off_tilde_python)],
            poison_env,
            "deny",
        ),
        (
            "cli_python_relative_path_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "./venv/bin/python3",
            ],
            {},
            "deny",
        ),
        (
            "cli_python_non_python_bare_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "bash",
            ],
            {},
            "deny",
        ),
        (
            "cli_python_valid_bare_allows",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "python3",
            ],
            {},
            "allow",
        ),
        (
            "cfg_python_raw_control_denies",
            ["--event", "PreToolUse", "--config", str(off_ctrl_python)],
            {},
            "deny",
        ),
        (
            "cli_python_raw_control_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "/tmp/py\x1b[31m",
            ],
            {},
            "deny",
        ),
    ]

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "broken-src-r21-s1")
    _assert_broken_pact_harness_shadows({**base_env, "PYTHONPATH": str(broken_pkg_root)})

    for label, argv, extra_env, expected_decision in parity_cases:
        outcomes: dict[str, dict[str, object]] = {}
        for mode_label, cwd_dir, env_map in (
            ("healthy", healthy_dir, {**base_env, "PYTHONPATH": src_root, **extra_env}),
            ("broken", broken_dir, {**base_env, "PYTHONPATH": str(broken_pkg_root), **extra_env}),
        ):
            proc = subprocess.run(
                [sys.executable, "-P", "./scripts/pact-hook.py", *argv],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(cwd_dir),
                env=env_map,
                timeout=20,
            )
            assert proc.returncode == 0, (label, mode_label, proc.returncode, proc.stderr)
            if mode_label == "broken":
                assert "simulated broken pact_harness" in proc.stderr, (label, proc.stderr)
            else:
                assert "simulated broken pact_harness" not in proc.stderr, (label, proc.stderr)
            payload = json.loads(proc.stdout.strip())
            outcomes[mode_label] = payload
            assert payload.get("decision") == expected_decision, (
                label,
                mode_label,
                expected_decision,
                payload,
            )
            if expected_decision == "deny":
                assert str(payload.get("reason", "")).startswith(
                    "PACT harness unavailable:"
                ), (label, mode_label, payload)
        assert outcomes["healthy"]["decision"] == outcomes["broken"]["decision"], (
            label,
            outcomes,
        )

    # R62-B1 / R62-S1 / Q18: 4-path parity (healthy run_cli_hook, healthy shim, broken shim,
    # and `pact antigravity hook`) across shadowed invalid --python (mode="off" & mode="enforce"),
    # --help with invalid --python, config-level /bin/true & symlink-to-/bin/true, and Q18 valid
    # mode="off" tilde --python ~/myvenv/bin/python3.
    enforce_plain = cfg_dir / "enforce-plain.json"
    enforce_plain.write_text(
        json.dumps({"mode": "enforce", "enforceGates": ["git_commit_check"]}) + "\n",
        encoding="utf-8",
    )
    bin_true = "/bin/true" if Path("/bin/true").exists() else "/usr/bin/true"
    sym_true_dir = tmp_path / "r62-sym-true"
    sym_true_dir.mkdir()
    sym_py_to_true = sym_true_dir / "python3"
    sym_py_to_true.symlink_to(bin_true)

    off_bin_true = cfg_dir / "off-bin-true.json"
    off_bin_true.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "python": bin_true}) + "\n",
        encoding="utf-8",
    )
    off_sym_true = cfg_dir / "off-sym-true.json"
    off_sym_true.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "python": str(sym_py_to_true)}) + "\n",
        encoding="utf-8",
    )

    # COLD-R88-B1: 0o644 non-executable regular file named python3 fails closed with 4-path parity
    nonexec_py_dir = tmp_path / "r88-nonexec-shim"
    nonexec_py_dir.mkdir()
    nonexec_py = nonexec_py_dir / "python3"
    nonexec_py.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(nonexec_py, 0o644)
    off_nonexec_py = cfg_dir / "off-nonexec-py.json"
    off_nonexec_py.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "python": str(nonexec_py)}) + "\n",
        encoding="utf-8",
    )

    q18_good_home = tmp_path / "q18-good-home"
    q18_venv_py = q18_good_home / "myvenv" / "bin" / "python3"
    q18_venv_py.parent.mkdir(parents=True)
    q18_venv_py.symlink_to(sys.executable)

    four_path_cases: list[tuple[str, list[str], dict[str, str], str]] = [
        (
            "r62_cfg_python_bin_true_denies",
            ["--event", "PreToolUse", "--config", str(off_bin_true)],
            {},
            "deny",
        ),
        (
            "r62_cfg_python_symlink_to_true_denies",
            ["--event", "PreToolUse", "--config", str(off_sym_true)],
            {},
            "deny",
        ),
        (
            "r88_cfg_python_nonexec_denies",
            ["--event", "PreToolUse", "--config", str(off_nonexec_py)],
            {},
            "deny",
        ),
        (
            "r88_shadowed_nonexec_python_off_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                str(nonexec_py),
                "--python",
                sys.executable,
            ],
            {},
            "deny",
        ),
        (
            "r62_shadowed_rel_python_off_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "./evil-py",
                "--python",
                sys.executable,
            ],
            {},
            "deny",
        ),
        (
            "r62_shadowed_rel_python_enforce_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(enforce_plain),
                "--python",
                "./evil-py",
                "--python",
                sys.executable,
            ],
            {},
            "deny",
        ),
        (
            "r62_shadowed_bin_true_off_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                bin_true,
                "--python",
                sys.executable,
            ],
            {},
            "deny",
        ),
        (
            "r62_shadowed_sym_true_off_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                str(sym_py_to_true),
                "--python",
                sys.executable,
            ],
            {},
            "deny",
        ),
        (
            "r62_help_with_rel_python_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "./evil-py",
                "--help",
            ],
            {},
            "deny",
        ),
        (
            "r62_help_with_bin_true_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                bin_true,
                "--help",
            ],
            {},
            "deny",
        ),
        (
            "q18_valid_tilde_python_symlink_off_allows",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "~/myvenv/bin/python3",
            ],
            {"HOME": str(q18_good_home)},
            "allow",
        ),
        (
            "q18_valid_tilde_python_nonexistent_off_allows",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "~/myvenv/bin/python3.12",
            ],
            {"HOME": str(q18_good_home)},
            "allow",
        ),
        (
            "cli_python_trailing_sep_nonexistent_denies",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--python",
                "~/myvenv/bin/python3.12/",
            ],
            {"HOME": str(q18_good_home)},
            "deny",
        ),
    ]
    run_cli_hook_cmd = [
        sys.executable,
        "-P",
        "-c",
        "import sys; from pact_harness.adapters.antigravity_bridge import run_cli_hook; "
        "raise SystemExit(run_cli_hook(sys.argv[1:]))",
    ]
    for label, argv, extra_env, expected_decision in four_path_cases:
        healthy_env = {**base_env, "PYTHONPATH": src_root, **extra_env}
        broken_env = {**base_env, "PYTHONPATH": str(broken_pkg_root), **extra_env}
        for path_label, cmd, cwd_dir, env_map in (
            ("run_cli_hook", [*run_cli_hook_cmd, *argv], healthy_dir, healthy_env),
            ("healthy_shim", [sys.executable, "-P", "./scripts/pact-hook.py", *argv], healthy_dir, healthy_env),
            ("broken_shim", [sys.executable, "-P", "./scripts/pact-hook.py", *argv], broken_dir, broken_env),
            ("pact_cli_hook", [sys.executable, "-P", "-m", "pact_harness", "antigravity", "hook", *argv], healthy_dir, healthy_env),
        ):
            proc = subprocess.run(
                cmd,
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(cwd_dir),
                env=env_map,
                timeout=20,
            )
            assert proc.returncode == 0, (label, path_label, proc.returncode, proc.stderr)
            if path_label == "broken_shim":
                assert "simulated broken pact_harness" in proc.stderr, (label, proc.stderr)
            payload = json.loads(proc.stdout.strip())
            assert payload.get("decision") == expected_decision, (
                label,
                path_label,
                payload,
                proc.stderr,
            )

    # R38-S2: pure-stdlib broken-import fallback of real installed scripts/pact-hook.py enforces
    # pluginRoot/--plugin-root dot-segment and direct-symlink refusal (even under mode="off")
    # while permitting real directories under a symlinked ancestor mount.
    r38_ws = tmp_path / "r38-s2-ws"
    r38_ws.mkdir()
    r38_res = install_antigravity(
        source,
        scope="workspace",
        target=r38_ws,
        mode="off",
        include_mcp=False,
        include_skills=False,
    )
    r38_mount_real = tmp_path / "r38-s2-real-mount"
    r38_real_plugin = r38_mount_real / "real-plugin"
    r38_real_plugin.mkdir(parents=True)
    r38_mount_link = tmp_path / "r38-s2-sym-mount"
    r38_mount_link.symlink_to(r38_mount_real, target_is_directory=True)
    r38_sym_plugin = tmp_path / "r38-s2-sym-plugin"
    r38_sym_plugin.symlink_to(r38_real_plugin, target_is_directory=True)
    r38_sym_plugin_trailing = tmp_path / "r38-s2-sym-plugin-space "
    r38_sym_plugin_trailing.symlink_to(r38_real_plugin, target_is_directory=True)

    r38_cfg_dot = cfg_dir / "r38-off-dot-plugin.json"
    r38_cfg_dot.write_text(
        json.dumps(
            {
                "mode": "off",
                "enforceGates": [],
                "pluginRoot": f"{r38_real_plugin}/../pact-plugin",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    r38_cfg_sym = cfg_dir / "r38-off-sym-plugin.json"
    r38_cfg_sym.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "pluginRoot": str(r38_sym_plugin)}) + "\n",
        encoding="utf-8",
    )
    r38_cfg_sym_trailing = cfg_dir / "r38-off-sym-trailing-plugin.json"
    r38_cfg_sym_trailing.write_text(
        json.dumps(
            {"mode": "off", "enforceGates": [], "pluginRoot": str(r38_sym_plugin_trailing)}
        )
        + "\n",
        encoding="utf-8",
    )
    r38_cfg_mount_ok = cfg_dir / "r38-off-mount-ok-plugin.json"
    r38_cfg_mount_ok.write_text(
        json.dumps(
            {
                "mode": "off",
                "enforceGates": [],
                "pluginRoot": str(r38_mount_link / "real-plugin"),
            }
        )
        + "\n",
        encoding="utf-8",
    )

    r38_broken_env = {**base_env, "PYTHONPATH": str(broken_pkg_root)}
    r38_cases: list[tuple[str, list[str], str]] = [
        ("cfg_dot_segments", ["--event", "PreToolUse", "--config", str(r38_cfg_dot)], "deny"),
        ("cfg_direct_symlink", ["--event", "PreToolUse", "--config", str(r38_cfg_sym)], "deny"),
        (
            "cfg_trailing_space_symlink",
            ["--event", "PreToolUse", "--config", str(r38_cfg_sym_trailing)],
            "deny",
        ),
        (
            "cli_direct_symlink",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--plugin-root",
                str(r38_sym_plugin),
            ],
            "deny",
        ),
        (
            "cli_direct_symlink_equals",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                f"--plugin-root={r38_sym_plugin}",
            ],
            "deny",
        ),
        (
            "cli_trailing_space_symlink",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--plugin-root",
                str(r38_sym_plugin_trailing),
            ],
            "deny",
        ),
        (
            "cli_dot_segments",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--plugin-root",
                f"{r38_real_plugin}/../pact-plugin",
            ],
            "deny",
        ),
        (
            "cfg_ancestor_mount_symlink_allowed",
            ["--event", "PreToolUse", "--config", str(r38_cfg_mount_ok)],
            "allow",
        ),
        (
            "cli_ancestor_mount_symlink_allowed",
            [
                "--event",
                "PreToolUse",
                "--config",
                str(off_plain),
                "--plugin-root",
                str(r38_mount_link / "real-plugin"),
            ],
            "allow",
        ),
    ]
    for r38_label, r38_argv, r38_expected in r38_cases:
        proc = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *r38_argv],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(r38_res.plugin_dir),
            env=r38_broken_env,
            timeout=20,
        )
        assert proc.returncode == 0, (r38_label, proc.returncode, proc.stderr)
        assert "simulated broken pact_harness" in proc.stderr, (r38_label, proc.stderr)
        payload = json.loads(proc.stdout.strip())
        assert payload.get("decision") == r38_expected, (r38_label, r38_expected, payload)
        if r38_expected == "deny":
            assert str(payload.get("reason", "")).startswith(
                "PACT harness unavailable:"
            ), (r38_label, payload)


def test_r41_c_b1_shim_healthy_and_broken_import_state_root_and_relhome_parity(
    tmp_path: Path,
) -> None:
    """R41-C-B1 / R41-S1 / R42-C-S3: 1:1 healthy-vs-broken-import shim parity across all stateRoot/--state-root and HOME=relhome cases using a shadowing broken pact_harness package."""
    source = pin_plugin_root()
    src_root = str((paths.find_harness_root() / "python" / "src").resolve())

    agy_home = tmp_path / "agy-r41-b1"
    res = install_antigravity(
        source,
        antigravity_home=agy_home,
        mode="off",
        include_mcp=False,
        include_skills=False,
    )
    healthy_dir = res.plugin_dir

    broken_dir = tmp_path / "broken-r41-b1"
    (broken_dir / "scripts").mkdir(parents=True)
    broken_shim = broken_dir / "scripts" / "pact-hook.py"
    broken_shim.write_text(_render_hook_shim(checkout_src=None), encoding="utf-8")
    broken_shim.chmod(0o755)
    (broken_dir / "pact-config.json").write_text(
        json.dumps({"mode": "off", "enforceGates": []}) + "\n",
        encoding="utf-8",
    )

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "broken-src-r41-b1")
    base_env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    _assert_broken_pact_harness_shadows({**base_env, "PYTHONPATH": str(broken_pkg_root)})

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r41-b1",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        }
    )

    cfg_dir = tmp_path / "r41-b1-configs"
    cfg_dir.mkdir()
    r41_real_state = tmp_path / "r41-b1-real-state"
    r41_real_state.mkdir()
    r41_sym_state = tmp_path / "r41-b1-sym-state"
    r41_sym_state.symlink_to(r41_real_state, target_is_directory=True)
    r41_sym_state_space = tmp_path / "r41-b1-sym-state-space "
    r41_sym_state_space.symlink_to(r41_real_state, target_is_directory=True)
    relhome_env = {"HOME": "relhome"}

    r41_base_configs: dict[str, dict[str, object]] = {
        "off": {"mode": "off", "enforceGates": [], "warmWorker": False},
        "shadow_empty": {"mode": "shadow", "enforceGates": [], "warmWorker": False},
    }
    r41_parity_cases: list[tuple[str, list[str], dict[str, str], str]] = []
    for mode_tag, base_cfg_obj in r41_base_configs.items():
        plain_cfg_path = cfg_dir / f"r41-{mode_tag}-plain.json"
        plain_cfg_path.write_text(json.dumps(base_cfg_obj) + "\n", encoding="utf-8")

        # Positive control: valid absolute non-symlink stateRoot allows in both healthy & broken
        valid_cfg_path = cfg_dir / f"r41-{mode_tag}-valid-state.json"
        valid_cfg_path.write_text(
            json.dumps({**base_cfg_obj, "stateRoot": str(r41_real_state)}) + "\n",
            encoding="utf-8",
        )
        r41_parity_cases.append(
            (
                f"{mode_tag}_cfg_valid_state_root",
                ["--event", "PreToolUse", "--config", str(valid_cfg_path)],
                {},
                "allow",
            )
        )

        # Config field deny cases (6 per mode = 12)
        for field_label, field_patch, extra_env in (
            ("cfg_state_root_relative", {"stateRoot": "rel/state"}, {}),
            ("cfg_state_root_symlink", {"stateRoot": str(r41_sym_state)}, {}),
            ("cfg_state_root_trailing_space_symlink", {"stateRoot": str(r41_sym_state_space)}, {}),
            ("cfg_state_root_relhome_tilde", {"stateRoot": "~/state"}, relhome_env),
            ("cfg_plugin_root_relhome_tilde", {"pluginRoot": "~/plugin"}, relhome_env),
            ("cfg_warm_socket_relhome_tilde", {"warmSocket": "~/w.sock"}, relhome_env),
        ):
            bad_path = cfg_dir / f"r41-{mode_tag}-{field_label}.json"
            bad_path.write_text(
                json.dumps({**base_cfg_obj, **field_patch}) + "\n", encoding="utf-8"
            )
            r41_parity_cases.append(
                (
                    f"{mode_tag}_{field_label}",
                    ["--event", "PreToolUse", "--config", str(bad_path)],
                    extra_env,
                    "deny",
                )
            )

        # CLI override deny cases (6 per mode = 12)
        for cli_label, cli_pair, extra_env in (
            ("cli_state_root_relative", ["--state-root", "rel/state"], {}),
            ("cli_state_root_symlink", ["--state-root", str(r41_sym_state)], {}),
            (
                "cli_state_root_trailing_space_symlink",
                ["--state-root", str(r41_sym_state_space)],
                {},
            ),
            ("cli_state_root_relhome_tilde", ["--state-root", "~/state"], relhome_env),
            ("cli_plugin_root_relhome_tilde", ["--plugin-root", "~/plugin"], relhome_env),
            ("cli_warm_socket_relhome_tilde", ["--warm-socket", "~/w.sock"], relhome_env),
        ):
            r41_parity_cases.append(
                (
                    f"{mode_tag}_{cli_label}",
                    ["--event", "PreToolUse", "--config", str(plain_cfg_path), *cli_pair],
                    extra_env,
                    "deny",
                )
            )

    for r41_label, r41_argv, r41_extra_env, r41_expected in r41_parity_cases:
        r41_outcomes: dict[str, dict[str, object]] = {}
        for shim_mode, cwd_dir, env_map in (
            ("healthy", healthy_dir, {**base_env, "PYTHONPATH": src_root, **r41_extra_env}),
            (
                "broken",
                broken_dir,
                {**base_env, "PYTHONPATH": str(broken_pkg_root), **r41_extra_env},
            ),
        ):
            proc = subprocess.run(
                [sys.executable, "-P", "./scripts/pact-hook.py", *r41_argv],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(cwd_dir),
                env=env_map,
                timeout=20,
            )
            assert proc.returncode == 0, (r41_label, shim_mode, proc.returncode, proc.stderr)
            if shim_mode == "broken":
                assert "simulated broken pact_harness" in proc.stderr, (r41_label, proc.stderr)
            else:
                assert "simulated broken pact_harness" not in proc.stderr, (r41_label, proc.stderr)
            payload = json.loads(proc.stdout.strip())
            r41_outcomes[shim_mode] = payload
            assert payload.get("decision") == r41_expected, (
                r41_label,
                shim_mode,
                r41_expected,
                payload,
            )
            if r41_expected == "deny":
                assert str(payload.get("reason", "")).startswith(
                    "PACT harness unavailable:"
                ), (r41_label, shim_mode, payload)
        assert r41_outcomes["healthy"]["decision"] == r41_outcomes["broken"]["decision"], (
            r41_label,
            r41_outcomes,
        )


def test_r22_s1_resolve_antigravity_home_lazy_and_validates_home_and_expansion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R22-S1: resolve_antigravity_home resolves home lazily for absolute overrides and rejects control/.. in home or expanded override."""
    abs_override = tmp_path / "abs-agy"

    # 1) Explicit absolute ANTIGRAVITY_CONFIG_DIR succeeds even when Path.home() raises RuntimeError
    with monkeypatch.context() as mp:
        def _boom_home(cls: type[Path] = Path) -> Path:
            raise RuntimeError("Could not determine home directory.")

        mp.setattr(Path, "home", classmethod(_boom_home))
        assert resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": str(abs_override)}) == abs_override
        with pytest.raises(AntigravityInstallError, match="cannot expand home directory"):
            resolve_antigravity_home(env={})
        with pytest.raises(AntigravityInstallError, match="cannot expand home directory"):
            resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "~/cfg"})

    # 2) Poisoned HOME (ANSI control or '..') rejected when unset, '~', or '~/cfg'
    for poisoned_home in ("/tmp/evil\x1b[31m", "/tmp/a/../b"):
        with monkeypatch.context() as mp:
            mp.setenv("HOME", poisoned_home)
            for agy_env in ({}, {"ANTIGRAVITY_CONFIG_DIR": "~"}, {"ANTIGRAVITY_CONFIG_DIR": "~/cfg"}):
                with pytest.raises(AntigravityInstallError):
                    resolve_antigravity_home(env=agy_env)
        with pytest.raises(AntigravityInstallError):
            resolve_antigravity_home(env={}, home=Path(poisoned_home))

    # 3) Post-expanduser '..' on non-~/ override is rejected
    orig_expanduser = Path.expanduser

    def _fake_expanduser(self: Path) -> Path:
        if str(self) == "~tricky/cfg":
            return Path("/tmp/a/../b/cfg")
        return orig_expanduser(self)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "expanduser", _fake_expanduser)
        with pytest.raises(AntigravityInstallError, match="parent-traversal"):
            resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "~tricky/cfg"})

    # 4) R104-SEC-M2 / R104-COD-S1 / R105-TEST-B3 / R105-TEST-B4 / R105-TEST-S5 / R105-SEC-M2:
    #    lone surrogates, symlinked parent mounts, relative cwd, _installed_plugin_base, and
    #    PlaybookError scrubbing rejected cleanly with sanitized AntigravityInstallError.
    from unittest import mock as _mock_r104_fs
    import pact_harness.install.antigravity as _agy_mod_r105
    from pact_harness.install._antigravity_fs import _resolve_base_and_destination
    from pact_harness.install._antigravity_render import _installed_plugin_base
    from pact_harness.playbook.compile import PlaybookError as _PlaybookError_r105

    sur_path_d800 = "/tmp/\ud800/plugin"
    sur_path_dcff = "/tmp/\udcff/plugin"
    clean_home_b3 = str(tmp_path / "clean-home-r105-b3")
    for sur_val in (sur_path_d800, sur_path_dcff):
        with pytest.raises(AntigravityInstallError) as exc_env:
            resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": sur_val})
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_env.value))
        assert "\ufffd" in str(exc_env.value)

        with pytest.raises(AntigravityInstallError) as exc_home_env:
            resolve_antigravity_home(env={"HOME": sur_val})
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_home_env.value))
        assert "\ufffd" in str(exc_home_env.value)

        with pytest.raises(AntigravityInstallError) as exc_home_arg:
            resolve_antigravity_home(env={}, home=Path(sur_val))
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_home_arg.value))
        assert "\ufffd" in str(exc_home_arg.value)

        with pytest.raises(AntigravityInstallError) as exc_agy:
            _resolve_base_and_destination(scope="global", antigravity_home=sur_val)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_agy.value))
        assert "\ufffd" in str(exc_agy.value)

        with pytest.raises(AntigravityInstallError) as exc_tgt:
            _resolve_base_and_destination(scope="workspace", target=sur_val)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_tgt.value))
        assert "\ufffd" in str(exc_tgt.value)

    # R105-TEST-B3 (kills C21-06a: deletion of _antigravity_fs.py:177-181):
    # ~/... override with clean HOME takes the startswith("~/") branch and MUST still reject lone surrogates.
    for tilde_sur in ("~/\ud800", "~/\udcff"):
        with pytest.raises(AntigravityInstallError) as exc_tilde_cfg:
            resolve_antigravity_home(
                env={"HOME": clean_home_b3, "ANTIGRAVITY_CONFIG_DIR": tilde_sur}
            )
        msg_tilde_cfg = str(exc_tilde_cfg.value)
        assert "lone UTF-16 surrogate" in msg_tilde_cfg, msg_tilde_cfg
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in msg_tilde_cfg)
        assert "\ufffd" in msg_tilde_cfg

    # Post-expansion lone surrogate rejection on ANTIGRAVITY_CONFIG_DIR, antigravity_home, target
    def _sur_post_expanduser(self: Path) -> Path:
        if str(self).startswith("~suruser/"):
            return Path("/tmp/exp-\ud800/cfg")
        return orig_expanduser(self)

    with monkeypatch.context() as mp_sur_exp:
        mp_sur_exp.setattr(Path, "expanduser", _sur_post_expanduser)
        with pytest.raises(AntigravityInstallError) as exc_env_post:
            resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "~suruser/cfg"})
        assert "\ud800" not in str(exc_env_post.value) and "\ufffd" in str(exc_env_post.value)

        with pytest.raises(AntigravityInstallError) as exc_agy_post:
            _resolve_base_and_destination(scope="global", antigravity_home="~suruser/cfg")
        assert "\ud800" not in str(exc_agy_post.value) and "\ufffd" in str(exc_agy_post.value)

        with pytest.raises(AntigravityInstallError) as exc_tgt_post:
            _resolve_base_and_destination(scope="workspace", target="~suruser/ws")
        assert "\ud800" not in str(exc_tgt_post.value) and "\ufffd" in str(exc_tgt_post.value)

        # Also via tilde expansion with surrogate HOME
        with pytest.raises(AntigravityInstallError) as exc_agy_tilde:
            _resolve_base_and_destination(
                scope="global", antigravity_home="~/cfg", env={"HOME": sur_path_d800}
            )
        assert "\ud800" not in str(exc_agy_tilde.value) and "\ufffd" in str(exc_agy_tilde.value)

        with pytest.raises(AntigravityInstallError) as exc_tgt_tilde:
            _resolve_base_and_destination(
                scope="workspace", target="~/ws", env={"HOME": sur_path_d800}
            )
        assert "\ud800" not in str(exc_tgt_tilde.value) and "\ufffd" in str(exc_tgt_tilde.value)

    # Direct install_antigravity and preflight_install_destination with surrogate plugin_root
    # (pre-expansion, post-expansion, resolved symlink target, and is_dir/resolve ValueError).
    clean_agy_r104 = tmp_path / "clean-agy-r104"
    with pytest.raises(AntigravityInstallError) as exc_inst_pr:
        install_antigravity(Path("/tmp/\ud800/plugin"), scope="global", antigravity_home=clean_agy_r104)
    assert "\ud800" not in str(exc_inst_pr.value) and "\ufffd" in str(exc_inst_pr.value)
    assert not clean_agy_r104.exists()

    with pytest.raises(AntigravityInstallError) as exc_pref_pr:
        preflight_install_destination(
            scope="global",
            antigravity_home=clean_agy_r104,
            plugin_root="/tmp/\ud800/plugin",
        )
    assert "\ud800" not in str(exc_pref_pr.value) and "\ufffd" in str(exc_pref_pr.value)

    with pytest.raises(AntigravityInstallError) as exc_inst_tilde_pr:
        install_antigravity(
            "~/plugin",
            scope="global",
            antigravity_home=clean_agy_r104,
            env={"HOME": "/tmp/\ud800/home"},
        )
    assert "lone UTF-16 surrogate" in str(exc_inst_tilde_pr.value)
    assert "\ud800" not in str(exc_inst_tilde_pr.value) and "\ufffd" in str(exc_inst_tilde_pr.value)

    with pytest.raises(AntigravityInstallError) as exc_pref_tilde_pr:
        preflight_install_destination(
            scope="global",
            antigravity_home=clean_agy_r104,
            plugin_root="~/plugin",
            env={"HOME": "/tmp/\ud800/home"},
        )
    assert "lone UTF-16 surrogate" in str(exc_pref_tilde_pr.value)
    assert "\ud800" not in str(exc_pref_tilde_pr.value) and "\ufffd" in str(exc_pref_tilde_pr.value)

    # R105-TEST-B4 (kills C21-07a / C21-07e: deletion of install/antigravity.py:1645-1649 or :1961-1965):
    # Real OS surrogateescape HOME (home-\xff) containing a ~/plugin symlink targeting a CLEAN UTF-8
    # plugin root MUST be rejected BEFORE source.resolve() strips the surrogate from the path.
    clean_source_r105 = pin_plugin_root()
    sur_home_b4 = tmp_path / os.fsdecode(b"home-\xff")
    try:
        sur_home_b4.mkdir()
        (sur_home_b4 / "plugin").symlink_to(clean_source_r105, target_is_directory=True)
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        with pytest.raises(AntigravityInstallError) as exc_pref_sur_home:
            preflight_install_destination(
                scope="global",
                antigravity_home=clean_agy_r104,
                plugin_root="~/plugin",
                env={"HOME": str(sur_home_b4)},
            )
        msg_pref_sur_home = str(exc_pref_sur_home.value)
        assert "lone UTF-16 surrogate" in msg_pref_sur_home, msg_pref_sur_home
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in msg_pref_sur_home)
        assert "\ufffd" in msg_pref_sur_home

        with pytest.raises(AntigravityInstallError) as exc_inst_sur_home:
            install_antigravity(
                "~/plugin",
                scope="global",
                antigravity_home=clean_agy_r104,
                env={"HOME": str(sur_home_b4)},
            )
        msg_inst_sur_home = str(exc_inst_sur_home.value)
        assert "lone UTF-16 surrogate" in msg_inst_sur_home, msg_inst_sur_home
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in msg_inst_sur_home)
        assert "\ufffd" in msg_inst_sur_home
        assert not clean_agy_r104.exists()

    sur_pr_target = tmp_path / os.fsdecode(b"plug-target-\xff")
    sur_pr_link = tmp_path / "plug-link-r104"
    try:
        sur_pr_target.mkdir()
        sur_pr_link.symlink_to(sur_pr_target, target_is_directory=True)
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        with pytest.raises(AntigravityInstallError) as exc_inst_res_pr:
            install_antigravity(sur_pr_link, scope="global", antigravity_home=clean_agy_r104)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_inst_res_pr.value))
        assert "\ufffd" in str(exc_inst_res_pr.value)

        with pytest.raises(AntigravityInstallError) as exc_pref_res_pr:
            preflight_install_destination(
                scope="global",
                antigravity_home=clean_agy_r104,
                plugin_root=sur_pr_link,
            )
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_pref_res_pr.value))
        assert "\ufffd" in str(exc_pref_res_pr.value)

    real_plug_dir = tmp_path / "real-plug-r104"
    real_plug_dir.mkdir()
    orig_is_dir = Path.is_dir
    orig_resolve = Path.resolve

    def _boom_is_dir(self: Path) -> bool:
        if self == real_plug_dir:
            raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed")
        return orig_is_dir(self)

    def _boom_resolve(self: Path, strict: bool = False) -> Path:
        if self == real_plug_dir:
            raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "surrogates not allowed")
        return orig_resolve(self, strict=strict)

    with _mock_r104_fs.patch.object(Path, "is_dir", _boom_is_dir):
        with pytest.raises(AntigravityInstallError) as exc_isdir_inst:
            install_antigravity(real_plug_dir, scope="global", antigravity_home=clean_agy_r104)
        assert "\ud800" not in str(exc_isdir_inst.value)
        with pytest.raises(AntigravityInstallError) as exc_isdir_pref:
            preflight_install_destination(
                scope="global", antigravity_home=clean_agy_r104, plugin_root=real_plug_dir
            )
        assert "\ud800" not in str(exc_isdir_pref.value)

    with _mock_r104_fs.patch.object(Path, "resolve", _boom_resolve):
        with pytest.raises(AntigravityInstallError) as exc_res_inst:
            install_antigravity(real_plug_dir, scope="global", antigravity_home=clean_agy_r104)
        assert "\ud800" not in str(exc_res_inst.value)
        with pytest.raises(AntigravityInstallError) as exc_res_pref:
            preflight_install_destination(
                scope="global", antigravity_home=clean_agy_r104, plugin_root=real_plug_dir
            )
        assert "\ud800" not in str(exc_res_pref.value)
        # R105-SEC-M2: _installed_plugin_base catches ValueError and scrubs lone surrogates.
        with pytest.raises(AntigravityInstallError, match="cannot resolve plugin directory") as exc_ipb_val:
            _installed_plugin_base(real_plug_dir, portable_workspace=False)
        assert "\ud800" not in str(exc_ipb_val.value)
    with _mock_r104_fs.patch.object(
        Path, "resolve", side_effect=ValueError("resolve boom \ud800")
    ):
        with pytest.raises(AntigravityInstallError, match="cannot resolve plugin directory") as exc_ipb_sur_exc:
            _installed_plugin_base(real_plug_dir, portable_workspace=False)
        assert "\ud800" not in str(exc_ipb_sur_exc.value)
        assert "\ufffd" in str(exc_ipb_sur_exc.value)

    # R105-TEST-S5 (kills C21-07j) + install_antigravity parity: PlaybookError carrying lone
    # surrogates, 7-bit/8-bit ANSI escapes, bidi controls, and newlines is scrubbed cleanly in
    # BOTH preflight_install_destination() and install_antigravity().
    crafted_pb_exc = _PlaybookError_r105(
        "bad \x1b[31mred\x1b[0m \x9b32mgrn\x9b0m \ud800 \u202e\nline2"
    )
    with _mock_r104_fs.patch.object(
        _agy_mod_r105, "compile_playbook", side_effect=crafted_pb_exc
    ):
        for pb_label, call_fn in (
            (
                "preflight",
                lambda: preflight_install_destination(
                    scope="global",
                    antigravity_home=clean_agy_r104,
                    plugin_root=clean_source_r105,
                ),
            ),
            (
                "install",
                lambda: install_antigravity(
                    clean_source_r105,
                    scope="global",
                    antigravity_home=clean_agy_r104,
                    include_skills=False,
                ),
            ),
        ):
            with pytest.raises(AntigravityInstallError) as exc_pb_san:
                call_fn()
            msg_pb = str(exc_pb_san.value)
            assert "failed to compile playbook:" in msg_pb, (pb_label, msg_pb)
            assert "red" in msg_pb and "grn" in msg_pb and "line2" in msg_pb, (pb_label, msg_pb)
            assert "\ufffd" in msg_pb, (pb_label, msg_pb)
            for forbidden_ch in ("\ud800", "\x1b", "\x9b", "31m", "32m", "\u202e", "\n"):
                assert forbidden_ch not in msg_pb, (pb_label, forbidden_ch, msg_pb)
    assert not clean_agy_r104.exists()

    # R105-SEC-M2: (a) symlinked parent mount dir -> OS surrogateescape dir_\xff blocks fresh
    # global install AND reinstall (preflight + install fail BEFORE mutating existing reinstall files!).
    fresh_sur_mount = tmp_path / os.fsdecode(b"fresh_dir_\xff")
    fresh_mount_link = tmp_path / "fresh_mount_link_r105"
    try:
        fresh_sur_mount.mkdir()
        fresh_mount_link.symlink_to(fresh_sur_mount, target_is_directory=True)
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        with pytest.raises(AntigravityInstallError) as exc_fresh_pref:
            preflight_install_destination(
                scope="global",
                antigravity_home=fresh_mount_link / "agy",
                plugin_root=clean_source_r105,
            )
        assert "lone UTF-16 surrogate" in str(exc_fresh_pref.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_fresh_pref.value))
        assert "\ufffd" in str(exc_fresh_pref.value)

        with pytest.raises(AntigravityInstallError) as exc_fresh_inst:
            install_antigravity(
                clean_source_r105,
                scope="global",
                antigravity_home=fresh_mount_link / "agy",
                include_skills=False,
            )
        assert "lone UTF-16 surrogate" in str(exc_fresh_inst.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_fresh_inst.value))
        assert "\ufffd" in str(exc_fresh_inst.value)
        assert not (fresh_sur_mount / "agy").exists()

        # Reinstall over pre-existing install relocated behind surrogateescape parent mount:
        reinst_clean_root = tmp_path / "reinst_clean_r105"
        reinst_clean_root.mkdir()
        reinst_first = install_antigravity(
            clean_source_r105,
            scope="global",
            antigravity_home=reinst_clean_root / "agy",
            mode="shadow",
            include_skills=False,
        )
        orig_cfg_bytes = (reinst_first.plugin_dir / CONFIG_NAME).read_bytes()
        orig_manifest_bytes = (reinst_first.plugin_dir / MANIFEST_NAME).read_bytes()
        reinst_sur_mount = tmp_path / os.fsdecode(b"reinst_dir_\xff")
        reinst_clean_root.rename(reinst_sur_mount)
        reinst_mount_link = tmp_path / "reinst_mount_link_r105"
        reinst_mount_link.symlink_to(reinst_sur_mount, target_is_directory=True)
        with pytest.raises(AntigravityInstallError) as exc_reinst_pref:
            preflight_install_destination(
                scope="global",
                antigravity_home=reinst_mount_link / "agy",
                plugin_root=clean_source_r105,
                mode="enforce",
                reset=True,
                include_skills=False,
            )
        assert "lone UTF-16 surrogate" in str(exc_reinst_pref.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_reinst_pref.value))

        with pytest.raises(AntigravityInstallError) as exc_reinst_inst:
            install_antigravity(
                clean_source_r105,
                scope="global",
                antigravity_home=reinst_mount_link / "agy",
                mode="enforce",
                reset=True,
                include_skills=False,
            )
        assert "lone UTF-16 surrogate" in str(exc_reinst_inst.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_reinst_inst.value))
        reinst_existing_plugin = reinst_sur_mount / "agy" / "plugins" / PLUGIN_NAME
        assert (reinst_existing_plugin / CONFIG_NAME).read_bytes() == orig_cfg_bytes
        assert (reinst_existing_plugin / MANIFEST_NAME).read_bytes() == orig_manifest_bytes

        # Defensive _installed_plugin_base() check on surrogateescape target:
        with pytest.raises(AntigravityInstallError) as exc_ipb_sur:
            _installed_plugin_base(reinst_mount_link / "agy", portable_workspace=False)
        assert "lone UTF-16 surrogate" in str(exc_ipb_sur.value)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_ipb_sur.value))

    # R105-SEC-M2: (b) symlinked parent mount dir resolving to control/bidi/newline/non-ASCII-ws paths
    for mount_idx, (mount_name, expected_frag) in enumerate(
        (
            ("ctrl\nmount_r105", "NUL or control/bidi"),
            ("bidi\u202emount_r105", "NUL or control/bidi"),
            ("esc\x1b[31mmount_r105", "NUL or control/bidi"),
            ("nbsp\u00a0mount_r105", "non-ASCII-space whitespace"),
        )
    ):
        bad_mount_dir = tmp_path / mount_name
        bad_mount_link = tmp_path / f"bad_mount_link_r105_{mount_idx}"
        bad_mount_dir.mkdir()
        bad_mount_link.symlink_to(bad_mount_dir, target_is_directory=True)
        with pytest.raises(AntigravityInstallError, match=expected_frag) as exc_m_pref:
            preflight_install_destination(
                scope="global",
                antigravity_home=bad_mount_link / "agy",
                plugin_root=clean_source_r105,
            )
        assert "\n" not in str(exc_m_pref.value) and "\u202e" not in str(exc_m_pref.value)
        assert "\x1b" not in str(exc_m_pref.value)

        with pytest.raises(AntigravityInstallError, match=expected_frag) as exc_m_inst:
            install_antigravity(
                clean_source_r105,
                scope="global",
                antigravity_home=bad_mount_link / "agy",
                include_skills=False,
            )
        assert "\n" not in str(exc_m_inst.value) and "\u202e" not in str(exc_m_inst.value)
        assert "\x1b" not in str(exc_m_inst.value)
        assert not (bad_mount_dir / "agy").exists()

        with pytest.raises(AntigravityInstallError, match=expected_frag) as exc_ipb_bad:
            _installed_plugin_base(bad_mount_link / "agy", portable_workspace=False)
        assert "\n" not in str(exc_ipb_bad.value) and "\u202e" not in str(exc_ipb_bad.value)
        assert "\x1b" not in str(exc_ipb_bad.value)

    # R106-SEC-PARITY: resolved_plugin_root containing non-ASCII-space whitespace (\u00a0) is
    # rejected by BOTH preflight_install_destination and install_antigravity (1:1 parity with
    # _antigravity_config.load_bridge_config). A clean symlink to a \u00a0-containing plugin root
    # passes _safe_expanduser and directly exercises the resolved_text guard in both functions;
    # a direct \u00a0 path is also rejected cleanly before destination creation.
    nbsp_plugin_dir = tmp_path / "plugin\u00a0parent_r106" / "pact-plugin"
    (nbsp_plugin_dir / "agents").mkdir(parents=True)
    (nbsp_plugin_dir / "commands").mkdir(parents=True)
    (nbsp_plugin_dir / "hooks").mkdir(parents=True)
    (nbsp_plugin_dir / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (nbsp_plugin_dir / "agents" / "pact-orchestrator.md").write_text(
        "---\nname: pact-orchestrator\ndescription: orch\n---\nBody.\n", encoding="utf-8"
    )
    nbsp_plugin_link = tmp_path / "clean_plugin_link_r106"
    nbsp_plugin_link.symlink_to(nbsp_plugin_dir, target_is_directory=True)
    nbsp_agy_link = tmp_path / "agy_nbsp_plugin_r106_link"
    with pytest.raises(
        AntigravityInstallError, match="non-ASCII-space whitespace"
    ) as exc_plug_pref:
        preflight_install_destination(
            scope="global",
            antigravity_home=nbsp_agy_link,
            plugin_root=nbsp_plugin_link,
        )
    assert "pluginRoot" in str(exc_plug_pref.value)
    with pytest.raises(
        AntigravityInstallError, match="non-ASCII-space whitespace"
    ) as exc_plug_inst:
        install_antigravity(
            nbsp_plugin_link,
            scope="global",
            antigravity_home=nbsp_agy_link,
            include_skills=False,
        )
    assert "pluginRoot" in str(exc_plug_inst.value)
    assert not nbsp_agy_link.exists()

    nbsp_agy_direct = tmp_path / "agy_nbsp_plugin_r106_direct"
    with pytest.raises(AntigravityInstallError, match="pluginRoot"):
        preflight_install_destination(
            scope="global",
            antigravity_home=nbsp_agy_direct,
            plugin_root=nbsp_plugin_dir,
        )
    with pytest.raises(AntigravityInstallError, match="pluginRoot"):
        install_antigravity(
            nbsp_plugin_dir,
            scope="global",
            antigravity_home=nbsp_agy_direct,
            include_skills=False,
        )
    assert not nbsp_agy_direct.exists()

    # R105-SEC-M2: (c) relative target / Path(".") validates Path.cwd() before any mutation
    for cwd_case, cwd_result in (
        ("surrogate", lambda _cls=Path: Path("/tmp/cwd-\ud800")),
        ("control", lambda _cls=Path: Path("/tmp/cwd-\x1b[31m")),
        ("non_ascii_ws", lambda _cls=Path: Path("/tmp/cwd-\u00a0")),
        ("oserror", lambda _cls=Path: (_ for _ in ()).throw(OSError("cwd removed \ud800"))),
    ):
        with monkeypatch.context() as mp_cwd:
            mp_cwd.setattr(Path, "cwd", classmethod(cwd_case_fn := cwd_result))
            del cwd_case_fn
            for scope_arg, kwargs_arg in (
                ("workspace", {"target": None}),
                ("workspace", {"target": "rel-ws"}),
                ("global", {"antigravity_home": "rel-agy"}),
            ):
                with pytest.raises(AntigravityInstallError) as exc_cwd:
                    _resolve_base_and_destination(scope=scope_arg, **kwargs_arg)
                assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(exc_cwd.value)), (
                    cwd_case,
                    scope_arg,
                    exc_cwd.value,
                )
            # Absolute global destination is unaffected by poisoned Path.cwd()
            abs_base, abs_dest, _ = _resolve_base_and_destination(
                scope="global", antigravity_home=tmp_path / "abs-ok-r105"
            )
            assert abs_base == tmp_path / "abs-ok-r105"
            assert abs_dest == tmp_path / "abs-ok-r105" / "plugins" / PLUGIN_NAME


def test_r22_s2_install_antigravity_preflights_env_paths_before_venv_and_without_venv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R22-S2 + R21-S3: install antigravity preflights PACT_HOME, PACT_PLUGIN_ROOT, and HOME cleanly before ensure_venv() and without --venv."""
    # 1) PACT_HOME="~no_such_user_xyz/state" with --venv and without --venv fails exit 1, zero traceback, no disk writes
    agy_venv = tmp_path / "agy-bad-pact-home-venv"
    agy_novenv = tmp_path / "agy-bad-pact-home-novenv"
    with monkeypatch.context() as mp:
        mp.setenv("PACT_HOME", "~no_such_user_xyz/state")
        for argv, target_dir in (
            (["install", "antigravity", "--venv", "--antigravity-home", str(agy_venv), "--no-skills"], agy_venv),
            (["install", "antigravity", "--antigravity-home", str(agy_novenv), "--no-skills"], agy_novenv),
        ):
            rc = cli.main(argv)
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (argv, cap)
            assert "Traceback" not in cap.err
            assert cap.err.startswith("pact: "), cap.err
            assert not target_dir.exists()

    # 2) PACT_PLUGIN_ROOT="~no_such_user_xyz/p" with --venv --state-root <dir> fails BEFORE creating <dir>/venv
    state_dir = tmp_path / "state-bad-plugin-env"
    agy_plugin = tmp_path / "agy-bad-plugin-env"
    with monkeypatch.context() as mp:
        mp.setenv("PACT_PLUGIN_ROOT", "~no_such_user_xyz/p")
        rc = cli.main(
            [
                "install",
                "antigravity",
                "--venv",
                "--antigravity-home",
                str(agy_plugin),
                "--state-root",
                str(state_dir),
                "--no-skills",
            ]
        )
        cap = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, cap
        assert "Traceback" not in cap.err
        assert cap.err.startswith("pact: "), cap.err
        assert not (state_dir / "venv").exists(), "ensure_venv must not run before PACT_PLUGIN_ROOT preflight"

    # 3) Poisoned HOME (ANSI control) without --venv (with and without --antigravity-home) fails cleanly
    agy_poison_home = tmp_path / "agy-poison-home"
    with monkeypatch.context() as mp:
        mp.delenv("PACT_HOME", raising=False)
        mp.delenv("ANTIGRAVITY_CONFIG_DIR", raising=False)
        mp.setenv("HOME", "/tmp/evil\x1b[31m")
        for argv in (
            ["install", "antigravity", "--no-skills"],
            ["install", "antigravity", "--antigravity-home", str(agy_poison_home), "--no-skills"],
        ):
            rc = cli.main(argv)
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (argv, cap)
            assert "Traceback" not in cap.err
            assert "\x1b" not in cap.err and "\x1b" not in cap.out
            assert cap.err.startswith("pact: "), cap.err
        assert not agy_poison_home.exists()

    # 4) Path.home() raising RuntimeError during --venv (no --state-root, no PACT_HOME) fails exit 1 cleanly
    agy_no_home = tmp_path / "agy-no-home-venv"
    with monkeypatch.context() as mp:
        mp.delenv("PACT_HOME", raising=False)

        def _boom_home(cls: type[Path] = Path) -> Path:
            raise RuntimeError("Could not determine home directory.")

        mp.setattr(Path, "home", classmethod(_boom_home))
        rc = cli.main(["install", "antigravity", "--venv", "--antigravity-home", str(agy_no_home), "--no-skills"])
        cap = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, cap
        assert "Traceback" not in cap.err
        assert cap.err.startswith("pact: "), cap.err
        assert not agy_no_home.exists()


def test_r24_c_s1_install_antigravity_strips_and_rejects_blank_python(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R24-C-S1 / COLD-R94-S3 / COLD-R94-B1: install_antigravity() rejects blank, non-ASCII whitespace, and padded python, preserves trailing-space destinations without clobbering siblings, and enforces post-expand NBSP guards."""
    source = pin_plugin_root()

    # 1) Blank, non-ASCII whitespace, and leading/trailing padded python raise AntigravityInstallError
    for bad_py, err_pat in (
        ("", "--python must not be empty"),
        ("   ", "--python must not be empty"),
        ("\u00a0", "non-ASCII-space whitespace"),
        ("/tmp/my\u00a0venv/python3", "non-ASCII-space whitespace"),
        (f"  {sys.executable}  ", "leading or trailing whitespace"),
        (f"{sys.executable} ", "leading or trailing whitespace"),
        (" python3", "leading or trailing whitespace"),
        ("  python3  ", "leading or trailing whitespace"),
    ):
        with pytest.raises(AntigravityInstallError, match=err_pat):
            install_antigravity(
                source,
                antigravity_home=tmp_path / f"agy-bad-py-{abs(hash(bad_py))}",
                python=bad_py,
                include_skills=False,
            )

    # 2) Clean python writes cleanly across all 3 artifacts (global & workspace)
    res_global = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-clean-global",
        python=sys.executable,
        include_skills=False,
    )
    cfg_g = json.loads(res_global.config_path.read_text(encoding="utf-8"))
    mcp_g = json.loads(res_global.mcp_config_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
    hooks_g = json.loads(res_global.hooks_path.read_text(encoding="utf-8"))
    def _all_hook_commands(hooks_doc: dict[str, object]) -> list[str]:
        cmds: list[str] = []
        for entries in hooks_doc["pact-harness"].values():  # type: ignore[union-attr]
            for entry in entries:
                if "command" in entry:
                    cmds.append(entry["command"])
                for sub in entry.get("hooks", []):
                    cmds.append(sub["command"])
        return cmds

    assert cfg_g["python"] == sys.executable
    assert mcp_g["mcpServers"]["pact"]["command"] == sys.executable
    g_cmds = _all_hook_commands(hooks_g)
    assert len(g_cmds) == 6
    for cmd in g_cmds:
        assert cmd == cmd.strip()
        assert not cmd.startswith(" ")

    ws_target = tmp_path / "ws-clean-py"
    ws_target.mkdir()
    with pytest.raises(AntigravityInstallError, match="leading or trailing whitespace"):
        install_antigravity(
            source,
            scope="workspace",
            target=ws_target,
            python="  python3  ",
            include_skills=False,
        )
    res_ws = install_antigravity(
        source,
        scope="workspace",
        target=ws_target,
        python="python3",
        include_skills=False,
    )
    cfg_w = json.loads(res_ws.config_path.read_text(encoding="utf-8"))
    mcp_w = json.loads(res_ws.mcp_config_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
    hooks_w = json.loads(res_ws.hooks_path.read_text(encoding="utf-8"))
    assert cfg_w["python"] == "python3"
    assert mcp_w["mcpServers"]["pact"]["command"] == "python3"
    w_cmds = _all_hook_commands(hooks_w)
    assert len(w_cmds) == 6
    for cmd in w_cmds:
        assert cmd.startswith("python3 ")

    # COLD-R94-B1: ANTIGRAVITY_CONFIG_DIR / --antigravity-home / --target fail closed on
    # non-ASCII whitespace & leading whitespace, keep pure ASCII ANTIGRAVITY_CONFIG_DIR fallback,
    # and preserve trailing POSIX ASCII spaces verbatim on install + uninstall without touching siblings.
    r94_home_fallback = tmp_path / "r94-home-fallback"
    r94_home_fallback.mkdir()
    for bad_cfg_dir, pat_cfg in (
        ("\u00a0", "non-ASCII-space whitespace"),
        ("\u3000", "non-ASCII-space whitespace"),
        (" /tmp/agy-lead", "leading whitespace"),
    ):
        with pytest.raises(AntigravityInstallError, match=pat_cfg):
            resolve_antigravity_home(
                env={"ANTIGRAVITY_CONFIG_DIR": bad_cfg_dir}, home=r94_home_fallback
            )
    assert (
        resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "   "}, home=r94_home_fallback)
        == r94_home_fallback / ".gemini" / "config"
    )
    for bad_dest, pat_dest in (
        ("\u00a0", "non-ASCII-space whitespace"),
        (f"{tmp_path}/bad\u00a0dest", "non-ASCII-space whitespace"),
        (f" {tmp_path}/lead-dest", "leading whitespace"),
    ):
        with pytest.raises(AntigravityInstallError, match=pat_dest):
            install_antigravity(source, antigravity_home=bad_dest, include_skills=False)
        with pytest.raises(AntigravityInstallError, match=pat_dest):
            install_antigravity(source, scope="workspace", target=bad_dest, include_skills=False)

    # Trailing-space global home & workspace target stay strictly isolated from unsuffixed siblings.
    sib_agy = tmp_path / "agy-sib"
    sib_agy_sentinel = sib_agy / "plugins" / PLUGIN_NAME / "user-sentinel.txt"
    sib_agy_sentinel.parent.mkdir(parents=True)
    sib_agy_sentinel.write_text("KEEP-AGY-SIBLING\n", encoding="utf-8")
    trail_agy = tmp_path / "agy-sib "
    res_trail_agy = install_antigravity(
        source, scope="global", antigravity_home=str(trail_agy), include_skills=False
    )
    assert res_trail_agy.plugin_dir == trail_agy / "plugins" / PLUGIN_NAME
    assert sib_agy_sentinel.read_text(encoding="utf-8") == "KEEP-AGY-SIBLING\n"
    un_trail_agy = uninstall_antigravity(scope="global", antigravity_home=str(trail_agy))
    assert un_trail_agy.removed is True
    assert not (trail_agy / "plugins" / PLUGIN_NAME).exists()
    assert sib_agy_sentinel.read_text(encoding="utf-8") == "KEEP-AGY-SIBLING\n"

    sib_ws = tmp_path / "repo-sib"
    sib_ws_sentinel = sib_ws / ".agents" / "plugins" / PLUGIN_NAME / "user-sentinel.txt"
    sib_ws_sentinel.parent.mkdir(parents=True)
    sib_ws_sentinel.write_text("KEEP-WS-SIBLING\n", encoding="utf-8")
    trail_ws = tmp_path / "repo-sib "
    trail_ws.mkdir()
    res_trail_ws = install_antigravity(
        source, scope="workspace", target=str(trail_ws), include_skills=False
    )
    assert res_trail_ws.plugin_dir == trail_ws / ".agents" / "plugins" / PLUGIN_NAME
    assert sib_ws_sentinel.read_text(encoding="utf-8") == "KEEP-WS-SIBLING\n"
    un_trail_ws = uninstall_antigravity(scope="workspace", target=str(trail_ws))
    assert un_trail_ws.removed is True
    assert not (trail_ws / ".agents" / "plugins" / PLUGIN_NAME).exists()
    assert sib_ws_sentinel.read_text(encoding="utf-8") == "KEEP-WS-SIBLING\n"

    # R94-TST-S1: post-tilde-expansion NBSP defense-in-depth guards in _antigravity_fs (kills R94-M5b, M5c).
    from pact_harness.install import _antigravity_fs as fs_mod

    with monkeypatch.context() as mp_fs_exp:
        mp_fs_exp.setattr(
            fs_mod,
            "_safe_expanduser",
            lambda _raw, _label, **_kw: Path("/tmp/exp\u00a0home/sub"),
        )
        mp_fs_exp.setattr(
            fs_mod,
            "resolve_safe_home",
            lambda **_kw: Path("/tmp/exp\u00a0home"),
        )
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod._normalize_config_path("~/sub", "stateRoot")
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod._parse_optional_path_field(
                {"stateRoot": "~/sub"}, ("stateRoot",), tmp_path / CONFIG_NAME, require_absolute=True
            )
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod.resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": "~user/cfg"})
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod.resolve_antigravity_home(env={})
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod._resolve_base_and_destination(scope="global", antigravity_home="~/agy")
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod._resolve_base_and_destination(scope="workspace", target="~/ws")
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod.normalize_antigravity_python("~/bin/python3", scope="workspace")

    # R95-SEC-S1: PATH-resolved executable containing non-ASCII whitespace fails closed.
    with monkeypatch.context() as mp_which:
        mp_which.setattr(fs_mod.shutil, "which", lambda *_a, **_kw: "/tmp/bin\u00a0dir/python3")
        with pytest.raises(AntigravityInstallError, match="non-ASCII-space whitespace"):
            fs_mod.normalize_antigravity_python("python3", scope="global")

    # 3) R61-C-S1: tilde expansion, invalid path/executable rejection, and tampered preserved python
    r61_home = tmp_path / "r61-home"
    r61_venv_py = r61_home / "myvenv" / "bin" / "python3"
    r61_venv_py.parent.mkdir(parents=True)
    r61_venv_py.symlink_to(sys.executable)

    res_tilde = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-r61-tilde",
        python="~/myvenv/bin/python3",
        include_skills=False,
        home=r61_home,
    )
    cfg_t = json.loads(res_tilde.config_path.read_text(encoding="utf-8"))
    mcp_t = json.loads(res_tilde.mcp_config_path.read_text(encoding="utf-8"))  # type: ignore[union-attr]
    hooks_t = json.loads(res_tilde.hooks_path.read_text(encoding="utf-8"))
    assert cfg_t["python"] == str(r61_venv_py)
    assert mcp_t["mcpServers"]["pact"]["command"] == str(r61_venv_py)
    for cmd in _all_hook_commands(hooks_t):
        assert shlex.split(cmd)[0] == str(r61_venv_py)
        assert "~/" not in cmd

    sh_symlink_dir = tmp_path / "r61-sh-link"
    sh_symlink_dir.mkdir()
    sh_named_python = sh_symlink_dir / "python3"
    sh_named_python.symlink_to("/bin/sh")

    for bad_py in (
        "./myvenv/bin/python3",
        "../python3",
        "myvenv/bin/python3",
        "/bin/sh",
        "bash",
        "~/missing/python3",
        str(tmp_path / "does-not-exist" / "python3"),
        "python999",
        str(sh_named_python),
    ):
        with pytest.raises(AntigravityInstallError):
            install_antigravity(
                source,
                antigravity_home=tmp_path / "agy-r61-bad",
                python=bad_py,
                include_skills=False,
                home=r61_home,
            )

    # Tampered preserved pact-config.json["python"] fails closed with --reset hint; reset=True recovers
    for bad_preserved in ("~/missing/python3", "./rel/python3", "/bin/sh", str(sh_named_python)):
        tampered = dict(cfg_t)
        tampered["python"] = bad_preserved
        res_tilde.config_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match="--reset"):
            install_antigravity(
                source,
                antigravity_home=tmp_path / "agy-r61-tilde",
                include_skills=False,
                home=r61_home,
            )

    recovered = install_antigravity(
        source,
        antigravity_home=tmp_path / "agy-r61-tilde",
        reset=True,
        include_skills=False,
        home=r61_home,
    )
    recovered_cfg = json.loads(recovered.config_path.read_text(encoding="utf-8"))
    assert recovered_cfg["python"] == sys.executable

    # 4) MIN-R62-01 (Q10/Q07/Q08) + R62-C-S2 Python API repair without reset=True
    from pact_harness.install.antigravity import normalize_antigravity_python

    empty_bin = tmp_path / "r62-empty-bin"
    empty_bin.mkdir()
    with pytest.raises(AntigravityInstallError, match="not found on PATH"):
        normalize_antigravity_python("python3.99", scope="global", env={"PATH": str(empty_bin)})

    r62_ws = tmp_path / "r62-ws-py"
    r62_ws.mkdir()
    for bad_ws_py in ("myvenv/bin/python3", "bash"):
        with pytest.raises(AntigravityInstallError):
            install_antigravity(
                source,
                scope="workspace",
                target=r62_ws,
                python=bad_ws_py,
                include_skills=False,
            )
    ws_py399 = install_antigravity(
        source,
        scope="workspace",
        target=r62_ws,
        python="python3.99",
        include_skills=False,
    )
    assert json.loads(ws_py399.config_path.read_text(encoding="utf-8"))["python"] == "python3.99"

    # R62-C-S2: deleted preserved python fails plain reinstall but repairs cleanly with explicit python=
    r62_repair_home = tmp_path / "agy-r62-repair-py"
    r62_ephemeral_py = tmp_path / "r62-ephemeral-bin" / "python3"
    r62_ephemeral_py.parent.mkdir(parents=True)
    r62_ephemeral_py.symlink_to(sys.executable)
    install_antigravity(
        source,
        antigravity_home=r62_repair_home,
        mode="enforce",
        default_role="lead",
        python=str(r62_ephemeral_py),
        include_mcp=False,
        include_skills=False,
    )
    r62_ephemeral_py.unlink()
    with pytest.raises(AntigravityInstallError, match="--reset"):
        install_antigravity(
            source,
            antigravity_home=r62_repair_home,
            include_mcp=False,
            include_skills=False,
        )

    # R63-S1: direct preflight_install_destination(explicit_python=...) validates explicit_python
    # even when pact-config.json carries a tampered/deleted preserved python.
    bin_true = "/bin/true" if Path("/bin/true").exists() else "/usr/bin/true"
    r63_sym_true_dir = tmp_path / "r63-sym-true"
    r63_sym_true_dir.mkdir()
    r63_sym_py_to_true = r63_sym_true_dir / "python3"
    r63_sym_py_to_true.symlink_to(bin_true)
    for bad_direct_py in ("/bin/sh", "   ", "../evil", str(r63_sym_py_to_true)):
        with pytest.raises(AntigravityInstallError):
            preflight_install_destination(
                scope="global",
                antigravity_home=r62_repair_home,
                explicit_python=bad_direct_py,
                include_mcp=False,
                include_skills=False,
            )
    assert (
        preflight_install_destination(
            scope="global",
            antigravity_home=r62_repair_home,
            explicit_python=sys.executable,
            include_mcp=False,
            include_skills=False,
        )
        is None
    )

    repaired_py_res = install_antigravity(
        source,
        antigravity_home=r62_repair_home,
        python=sys.executable,
        include_mcp=False,
        include_skills=False,
    )
    assert repaired_py_res.mode == "enforce"
    assert repaired_py_res.default_role == "lead"
    assert json.loads(repaired_py_res.config_path.read_text(encoding="utf-8"))["python"] == sys.executable

    # 4b) COLD-R89-S1 & COLD-R89-S3: normalize_antigravity_python() enforces POSIX 0o111 execute
    #     bits even when os.access(..., os.X_OK) returns True (simulated macOS/BSD UID-0), and
    #     rejects CWD-relative PATH resolutions on scope="global" while keeping scope="workspace" portable.
    from pact_harness.install._antigravity_fs import normalize_antigravity_python

    r89_nonexec_dir = tmp_path / "r89-s1-nonexec"
    r89_nonexec_dir.mkdir()
    r89_nonexec_py = r89_nonexec_dir / "python3"
    r89_nonexec_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(r89_nonexec_py, 0o644)
    orig_os_access = os.access

    def _uid0_access(path: object, mode: int, *args: object, **kwargs: object) -> bool:
        if mode == os.X_OK and Path(os.fspath(path)).resolve() == r89_nonexec_py.resolve():  # type: ignore[arg-type]
            return True
        return orig_os_access(path, mode, *args, **kwargs)  # type: ignore[arg-type]

    with monkeypatch.context() as mp_uid0:
        mp_uid0.setattr(os, "access", _uid0_access)
        with pytest.raises(AntigravityInstallError, match="is missing or not executable"):
            normalize_antigravity_python(str(r89_nonexec_py), scope="global")

    r89_rel_cwd = tmp_path / "r89-s3-rel-cwd"
    r89_rel_bin = r89_rel_cwd / "relbin"
    r89_rel_bin.mkdir(parents=True)
    r89_rel_py = r89_rel_bin / "python3"
    r89_rel_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(r89_rel_py, 0o755)
    rel_path_env = {"PATH": f"relbin{os.pathsep}{os.environ.get('PATH', '')}"}
    with monkeypatch.context() as mp_rel:
        mp_rel.chdir(r89_rel_cwd)
        with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
            normalize_antigravity_python("python3", scope="global", env=rel_path_env)
        assert (
            normalize_antigravity_python("python3", scope="workspace", env=rel_path_env)
            == "python3"
        )

    # 5) R64-Cold-S1: non-standard sys.executable (e.g., python3.12-dbg) fails closed on
    #    global default installs (preflight, install, and CLI --venv before ensure_venv)
    #    with --python guidance and ZERO disk writes, while explicit --python, valid
    #    preserved python, and workspace installs still succeed.
    real_sys_executable = sys.executable
    dbg_bin = tmp_path / "r64-dbg-bin"
    dbg_bin.mkdir()
    dbg_py = dbg_bin / "python3.12-dbg"
    dbg_py.symlink_to(real_sys_executable)
    valid_py_link = dbg_bin / "python3"
    valid_py_link.symlink_to(real_sys_executable)

    r64_dbg_home = tmp_path / "agy-r64-cold-s1"
    r64_dbg_venv = tmp_path / "venv-r64-cold-s1"
    monkeypatch.setattr(sys, "executable", str(dbg_py))

    with pytest.raises(AntigravityInstallError, match="--python"):
        preflight_install_destination(
            scope="global",
            antigravity_home=r64_dbg_home,
            include_mcp=False,
            include_skills=False,
        )
    with pytest.raises(AntigravityInstallError, match="--python"):
        install_antigravity(
            source,
            scope="global",
            antigravity_home=r64_dbg_home,
            include_mcp=False,
            include_skills=False,
        )
    assert not r64_dbg_home.exists()

    rc_dbg = cli.main(
        [
            "install",
            "antigravity",
            "--venv",
            "--antigravity-home",
            str(r64_dbg_home),
            "--state-root",
            str(r64_dbg_venv),
            "--no-mcp",
            "--no-skills",
        ]
    )
    cap_dbg = capsys.readouterr()
    assert rc_dbg == cli.EXIT_PROBLEM, cap_dbg
    assert "Traceback" not in cap_dbg.err
    assert "--python" in cap_dbg.err
    assert not (r64_dbg_venv / "venv").exists()
    assert not r64_dbg_home.exists()

    # Explicit --python overrides sys.executable and installs cleanly
    assert (
        preflight_install_destination(
            scope="global",
            antigravity_home=r64_dbg_home,
            explicit_python=str(valid_py_link),
            include_mcp=False,
            include_skills=False,
        )
        is None
    )
    explicit_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=r64_dbg_home,
        python=str(valid_py_link),
        include_mcp=False,
        include_skills=False,
    )
    assert json.loads(explicit_res.config_path.read_text(encoding="utf-8"))["python"] == str(
        valid_py_link
    )

    # Reinstall without --python succeeds because preserved python is valid
    assert (
        preflight_install_destination(
            scope="global",
            antigravity_home=r64_dbg_home,
            include_mcp=False,
            include_skills=False,
        )
        is None
    )
    preserved_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=r64_dbg_home,
        include_mcp=False,
        include_skills=False,
    )
    assert json.loads(preserved_res.config_path.read_text(encoding="utf-8"))["python"] == str(
        valid_py_link
    )

    # --reset drops preserved python and falls back to sys.executable -> fails closed again
    with pytest.raises(AntigravityInstallError, match="--python"):
        preflight_install_destination(
            scope="global",
            antigravity_home=r64_dbg_home,
            reset=True,
            include_mcp=False,
            include_skills=False,
        )
    with pytest.raises(AntigravityInstallError, match="--python"):
        install_antigravity(
            source,
            scope="global",
            antigravity_home=r64_dbg_home,
            reset=True,
            include_mcp=False,
            include_skills=False,
        )

    # Workspace installs use portable "python3" and do NOT fail on non-standard sys.executable
    r64_dbg_ws = tmp_path / "ws-r64-cold-s1"
    r64_dbg_ws.mkdir()
    ws_dbg_res = install_antigravity(
        source,
        scope="workspace",
        target=r64_dbg_ws,
        include_mcp=False,
        include_skills=False,
    )
    assert json.loads(ws_dbg_res.config_path.read_text(encoding="utf-8"))["python"] == "python3"


def test_r24_c_s3_preflight_blocks_nested_symlinks_before_ensure_venv(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R24-C-S3: nested symlinks under agents/, protocols/, reference/, and owned skills/ fail preflight BEFORE ensure_venv() creates <state_root>/venv."""
    from pact_harness.install.antigravity import preflight_install_destination

    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r24-s3"
    base_state = tmp_path / "state-r24-s3-init"
    res = install_antigravity(
        source,
        antigravity_home=agy_home,
        state_root=base_state,
        include_skills=True,
    )
    plugin_dir = res.plugin_dir
    decoy = tmp_path / "decoy.txt"
    decoy.write_text("decoy\n", encoding="utf-8")

    # Locate one real bundled protocol, one owned command skill, one owned vendored skill,
    # and one wrapped vendored skill's references/full.md from this install.
    manifest = json.loads((plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8"))
    proto_rel = next(
        p for p in manifest["bundledProtocols"] if (plugin_dir / "protocols" / p).is_file()
    )
    cmd_name = manifest["commandSkillNames"][0]
    copied_skill = (manifest.get("copiedVendoredSkills") or [None])[0]
    wrapped_skill = (manifest.get("wrappedVendoredSkillNames") or [None])[0]

    targets: list[tuple[str, Path]] = [
        ("agent_md", plugin_dir / "agents" / "pact-orchestrator.md"),
        ("protocol_md", plugin_dir / "protocols" / proto_rel),
        ("command_skill_md", plugin_dir / "skills" / cmd_name / "SKILL.md"),
    ]
    if copied_skill:
        targets.append(("copied_vendored_md", plugin_dir / "skills" / copied_skill / "SKILL.md"))
    if wrapped_skill:
        targets.append(("wrapped_vendored_md", plugin_dir / "skills" / wrapped_skill / "SKILL.md"))
        for ref_name in ("full.md", "full-skill.md"):
            cand = plugin_dir / "skills" / wrapped_skill / "references" / ref_name
            if cand.is_file():
                targets.append(("wrapped_vendored_full_md", cand))
                break

    for label, target_path in targets:
        orig_bytes = target_path.read_bytes()
        venv_state = tmp_path / f"venv-state-{label}"
        target_path.unlink()
        target_path.symlink_to(decoy)
        try:
            rc = cli.main(
                [
                    "install",
                    "antigravity",
                    "--venv",
                    "--antigravity-home",
                    str(agy_home),
                    "--state-root",
                    str(venv_state),
                ]
            )
            cap = capsys.readouterr()
            assert rc == cli.EXIT_PROBLEM, (label, cap)
            assert "Traceback" not in cap.err
            assert "symlink" in cap.err.lower(), (label, cap.err)
            assert not (venv_state / "venv").exists(), (
                f"{label}: ensure_venv must not create {venv_state / 'venv'} when nested symlink is present"
            )
        finally:
            target_path.unlink()
            target_path.write_bytes(orig_bytes)

    # R8-B1 preservation: an unowned user symlink under skills/<custom> must NOT trip preflight
    user_skill_link = plugin_dir / "skills" / "user-custom-skill"
    user_skill_link.symlink_to(decoy)
    try:
        preflight_install_destination(
            scope="global",
            antigravity_home=agy_home,
            plugin_root=source,
            include_skills=True,
        )
    finally:
        user_skill_link.unlink()


def test_r25_c_s1_preflight_blocks_nested_skill_scripts_and_incoming_subfiles_before_venv_and_writes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R25-C-S1: foreign symlinks on tracked ownedSkillFiles scripts or incoming vendored subpaths fail preflight BEFORE ensure_venv() and BEFORE writing plugin.json/hooks.json."""
    import shutil

    source = pin_plugin_root()
    agy_home = tmp_path / "agy-r25-s1"
    base_state = tmp_path / "state-r25-s1-init"
    res = install_antigravity(
        source,
        antigravity_home=agy_home,
        state_root=base_state,
        include_skills=True,
    )
    plugin_dir = res.plugin_dir
    decoy = tmp_path / "decoy-r25-s1.py"
    decoy.write_text("# decoy\n", encoding="utf-8")

    # Mark plugin.json and hooks.json with sentinel comments/bytes we can detect if overwritten
    plugin_json_path = plugin_dir / "plugin.json"
    hooks_json_path = plugin_dir / "hooks.json"
    orig_plugin_json = plugin_json_path.read_bytes()
    orig_hooks_json = hooks_json_path.read_bytes()

    manifest = json.loads((plugin_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    owned_map = manifest.get("ownedSkillFiles", {})
    memory_files = owned_map.get("pact-memory", [])
    nested_script_rel = next(
        (rel for rel in memory_files if "/" in rel and (plugin_dir / "skills" / "pact-memory" / rel).is_file()),
        None,
    )
    assert nested_script_rel is not None, f"expected nested tracked file under pact-memory, got {memory_files}"

    # 1) Foreign symlink planted on tracked ownedSkillFiles nested script (e.g. skills/pact-memory/scripts/...)
    nested_target = plugin_dir / "skills" / "pact-memory" / nested_script_rel
    orig_script_bytes = nested_target.read_bytes()
    venv_state_1 = tmp_path / "venv-state-tracked-script"
    nested_target.unlink()
    nested_target.symlink_to(decoy)
    try:
        rc = cli.main(
            [
                "install",
                "antigravity",
                "--venv",
                "--antigravity-home",
                str(agy_home),
                "--state-root",
                str(venv_state_1),
                "--mode",
                "off",
            ]
        )
        cap = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, cap
        assert "Traceback" not in cap.err
        assert "symlink" in cap.err.lower(), cap.err
        assert not (venv_state_1 / "venv").exists(), (
            f"ensure_venv must not create {venv_state_1 / 'venv'} when nested ownedSkillFiles symlink exists"
        )
        assert plugin_json_path.read_bytes() == orig_plugin_json
        assert hooks_json_path.read_bytes() == orig_hooks_json

        # Direct install_antigravity() also rejects before writing a single byte
        with pytest.raises(AntigravityInstallError, match="symlink"):
            install_antigravity(
                source,
                antigravity_home=agy_home,
                state_root=venv_state_1,
                mode="off",
                include_skills=True,
            )
        assert plugin_json_path.read_bytes() == orig_plugin_json
        assert hooks_json_path.read_bytes() == orig_hooks_json
    finally:
        nested_target.unlink()
        nested_target.write_bytes(orig_script_bytes)

    # 2) Newly added incoming vendored subfile symlink (NOT yet in manifest ownedSkillFiles) fails before ensure_venv()
    upgraded_source = tmp_path / "upgraded-source"
    shutil.copytree(source, upgraded_source, symlinks=True)
    incoming_rel = Path("scripts") / "new_r25_helper.py"
    incoming_src = upgraded_source / "skills" / "pact-memory" / incoming_rel
    incoming_src.parent.mkdir(parents=True, exist_ok=True)
    incoming_src.write_text("# new helper\n", encoding="utf-8")

    incoming_dst = plugin_dir / "skills" / "pact-memory" / incoming_rel
    incoming_dst.parent.mkdir(parents=True, exist_ok=True)
    incoming_dst.symlink_to(decoy)
    venv_state_2 = tmp_path / "venv-state-incoming-subfile"
    try:
        rc2 = cli.main(
            [
                "install",
                "antigravity",
                "--venv",
                "--plugin-root",
                str(upgraded_source),
                "--antigravity-home",
                str(agy_home),
                "--state-root",
                str(venv_state_2),
                "--mode",
                "off",
            ]
        )
        cap2 = capsys.readouterr()
        assert rc2 == cli.EXIT_PROBLEM, cap2
        assert "Traceback" not in cap2.err
        assert "symlink" in cap2.err.lower(), cap2.err
        assert not (venv_state_2 / "venv").exists(), (
            f"ensure_venv must not create {venv_state_2 / 'venv'} when incoming vendored subfile symlink exists"
        )
        assert plugin_json_path.read_bytes() == orig_plugin_json
        assert hooks_json_path.read_bytes() == orig_hooks_json
    finally:
        incoming_dst.unlink()

    # 3) R39-C-S1: protocols/ and reference/ preflight containment parity with _copy_skill_tree().
    # (a) Intra-plugin symlink protocols/nested/link.md -> ../../reference/shared-note.md
    #     succeeds identically on BOTH fresh install AND reinstall.
    intra_source = tmp_path / "r39-s1-intra-source"
    shutil.copytree(source, intra_source, symlinks=True)
    (intra_source / "reference" / "shared-note.md").write_text(
        "# Shared Intra-Plugin Note\n", encoding="utf-8"
    )
    (intra_source / "protocols" / "nested").mkdir(parents=True, exist_ok=True)
    (intra_source / "protocols" / "nested" / "link.md").symlink_to(
        Path("../../reference/shared-note.md")
    )

    intra_home = tmp_path / "agy-r39-s1-intra"
    preflight_install_destination(
        plugin_root=intra_source,
        antigravity_home=intra_home,
        include_skills=False,
        include_mcp=False,
    )
    fresh_intra = install_antigravity(
        intra_source,
        antigravity_home=intra_home,
        include_skills=False,
        include_mcp=False,
    )
    copied_link = fresh_intra.plugin_dir / "protocols" / "nested" / "link.md"
    assert copied_link.is_file() and not copied_link.is_symlink()
    assert copied_link.read_text(encoding="utf-8") == "# Shared Intra-Plugin Note\n"

    # Reinstall must also succeed cleanly (preflight must use resolved_plugin_root, not protocols/).
    preflight_install_destination(
        plugin_root=intra_source,
        antigravity_home=intra_home,
        include_skills=False,
        include_mcp=False,
    )
    reinstall_intra = install_antigravity(
        intra_source,
        antigravity_home=intra_home,
        include_skills=False,
        include_mcp=False,
    )
    assert (reinstall_intra.plugin_dir / "protocols" / "nested" / "link.md").read_text(
        encoding="utf-8"
    ) == "# Shared Intra-Plugin Note\n"

    # (b) Escaping top-level symlinks protocols/sub -> outside_dir & reference/sub -> outside_dir
    #     (plus nested escaping file symlink) fail preflight on BOTH fresh install AND reinstall
    #     BEFORE modifying any destination files or creating a venv.
    outside_dir = tmp_path / "r39-s1-outside-dir"
    outside_dir.mkdir()
    (outside_dir / "secret.md").write_text("# secret\n", encoding="utf-8")

    for escape_label, rel_link in (
        ("protocols_top_dir", Path("protocols") / "sub"),
        ("reference_top_dir", Path("reference") / "sub"),
        ("protocols_nested_file", Path("protocols") / "nested" / "escape.md"),
    ):
        esc_source = tmp_path / f"r39-s1-esc-{escape_label}"
        shutil.copytree(source, esc_source, symlinks=True)
        link_path = esc_source / rel_link
        link_path.parent.mkdir(parents=True, exist_ok=True)
        link_target = (
            outside_dir / "secret.md" if escape_label.endswith("_file") else outside_dir
        )
        link_path.symlink_to(link_target)

        # Fresh install fails inside preflight BEFORE creating destination or venv
        fresh_esc_home = tmp_path / f"agy-r39-s1-fresh-{escape_label}"
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            preflight_install_destination(
                plugin_root=esc_source,
                antigravity_home=fresh_esc_home,
                include_skills=False,
                include_mcp=False,
            )
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            install_antigravity(
                esc_source,
                antigravity_home=fresh_esc_home,
                include_skills=False,
                include_mcp=False,
            )
        assert not (fresh_esc_home / "plugins" / PLUGIN_NAME).exists()

        # Reinstall fails inside preflight BEFORE touching pact-config.json or assets/logo.svg
        cfg_file = fresh_intra.config_path
        logo_file = fresh_intra.plugin_dir / "assets" / "logo.svg"
        orig_cfg_bytes = cfg_file.read_bytes()
        orig_cfg_mtime = cfg_file.stat().st_mtime_ns
        orig_logo_bytes = logo_file.read_bytes()
        orig_logo_mtime = logo_file.stat().st_mtime_ns

        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            preflight_install_destination(
                plugin_root=esc_source,
                antigravity_home=intra_home,
                include_skills=False,
                include_mcp=False,
            )
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            install_antigravity(
                esc_source,
                antigravity_home=intra_home,
                include_skills=False,
                include_mcp=False,
            )
        assert cfg_file.read_bytes() == orig_cfg_bytes
        assert cfg_file.stat().st_mtime_ns == orig_cfg_mtime
        assert logo_file.read_bytes() == orig_logo_bytes
        assert logo_file.stat().st_mtime_ns == orig_logo_mtime

    # 4) R39-C-S1 symmetry: fresh-install escaping symlink inside vendored skills/<name>/
    #    fails preflight BEFORE ensure_venv() or any destination writes, while unowned
    #    pre-existing user skills (R8-B1) remain completely untouched.
    esc_skill_source = tmp_path / "r39-s1-esc-vendored-skill"
    shutil.copytree(source, esc_skill_source, symlinks=True)
    (esc_skill_source / "skills" / "n8n-code-javascript" / "escape-note.md").symlink_to(
        outside_dir / "secret.md"
    )
    fresh_skill_home = tmp_path / "agy-r39-s1-fresh-skill-escape"
    fresh_skill_venv_state = tmp_path / "state-r39-s1-fresh-skill-escape"
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        preflight_install_destination(
            plugin_root=esc_skill_source,
            antigravity_home=fresh_skill_home,
            include_skills=True,
            include_mcp=False,
        )
    rc_esc_skill = cli.main(
        [
            "install",
            "antigravity",
            "--venv",
            "--plugin-root",
            str(esc_skill_source),
            "--antigravity-home",
            str(fresh_skill_home),
            "--state-root",
            str(fresh_skill_venv_state),
            "--no-mcp",
        ]
    )
    cap_esc_skill = capsys.readouterr()
    assert rc_esc_skill == cli.EXIT_PROBLEM, cap_esc_skill
    assert "Traceback" not in cap_esc_skill.err
    assert "resolves outside" in cap_esc_skill.err, cap_esc_skill.err
    assert not (fresh_skill_venv_state / "venv").exists()
    assert not (fresh_skill_home / "plugins" / PLUGIN_NAME).exists()

    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        install_antigravity(
            esc_skill_source,
            antigravity_home=fresh_skill_home,
            state_root=fresh_skill_venv_state,
            include_skills=True,
            include_mcp=False,
        )
    assert not (fresh_skill_home / "plugins" / PLUGIN_NAME).exists()

    # R8-B1 preservation: pre-existing unowned user skill with colliding name (and even a foreign
    # symlink inside it) is skipped intact by BOTH preflight_install_destination() and install!
    unowned_home = tmp_path / "agy-r39-s1-unowned-user-skill"
    unowned_base = install_antigravity(
        source,
        antigravity_home=unowned_home,
        include_skills=False,
        include_mcp=False,
    )
    user_colliding_dir = unowned_base.plugin_dir / "skills" / "n8n-code-javascript"
    user_colliding_dir.mkdir(parents=True)
    (user_colliding_dir / "SKILL.md").symlink_to(outside_dir / "secret.md")
    (user_colliding_dir / "USER_CUSTOM.md").write_text("# User Owned\n", encoding="utf-8")

    preflight_install_destination(
        plugin_root=source,
        antigravity_home=unowned_home,
        include_skills=True,
        include_mcp=False,
    )
    unowned_reinstall = install_antigravity(
        source,
        antigravity_home=unowned_home,
        include_skills=True,
        include_mcp=False,
    )
    assert "n8n-code-javascript" in unowned_reinstall.skipped_skills
    assert (user_colliding_dir / "SKILL.md").is_symlink()
    assert (user_colliding_dir / "USER_CUSTOM.md").read_text(encoding="utf-8") == "# User Owned\n"

    # 5) R40-B1/R40-S1 + MIN-R40-01: top-level protocols/reference symlinks, escaping
    #    skills/<name> and skills/ ancestor symlinks, dangling skills/ symlink, direct
    #    ancestor-symlink audit/copy guard, and preflight/install parity on unowned colliding
    #    dest_entry with escaping source SKILL.md.
    from pact_harness.install.antigravity import (
        _audit_source_tree_against_destination,
        _copy_skill_tree,
    )

    # (a) MIN-R40-01: top-level plugin/protocols -> outside_dir & plugin/reference -> outside_dir
    for top_dir_name in ("protocols", "reference"):
        top_esc_source = tmp_path / f"r40-min01-top-{top_dir_name}"
        shutil.copytree(source, top_esc_source, symlinks=True)
        shutil.rmtree(top_esc_source / top_dir_name)
        (top_esc_source / top_dir_name).symlink_to(outside_dir, target_is_directory=True)

        top_fresh_home = tmp_path / f"agy-r40-top-fresh-{top_dir_name}"
        top_venv_state = tmp_path / f"state-r40-top-{top_dir_name}"
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            preflight_install_destination(
                plugin_root=top_esc_source,
                antigravity_home=top_fresh_home,
                include_skills=False,
                include_mcp=False,
            )
        rc_top = cli.main(
            [
                "install",
                "antigravity",
                "--venv",
                "--plugin-root",
                str(top_esc_source),
                "--antigravity-home",
                str(top_fresh_home),
                "--state-root",
                str(top_venv_state),
                "--no-skills",
                "--no-mcp",
            ]
        )
        cap_top = capsys.readouterr()
        assert rc_top == cli.EXIT_PROBLEM, cap_top
        assert "Traceback" not in cap_top.err
        assert "resolves outside" in cap_top.err, cap_top.err
        assert not (top_venv_state / "venv").exists()
        assert not (top_fresh_home / "plugins" / PLUGIN_NAME).exists()

        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            install_antigravity(
                top_esc_source,
                antigravity_home=top_fresh_home,
                include_skills=False,
                include_mcp=False,
            )
        assert not (top_fresh_home / "plugins" / PLUGIN_NAME).exists()

        # Reinstall leaves pre-existing pact-config.json & assets/logo.svg untouched
        cfg_file = fresh_intra.config_path
        logo_file = fresh_intra.plugin_dir / "assets" / "logo.svg"
        orig_cfg_bytes = cfg_file.read_bytes()
        orig_cfg_mtime = cfg_file.stat().st_mtime_ns
        orig_logo_bytes = logo_file.read_bytes()
        orig_logo_mtime = logo_file.stat().st_mtime_ns
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            preflight_install_destination(
                plugin_root=top_esc_source,
                antigravity_home=intra_home,
                include_skills=False,
                include_mcp=False,
            )
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            install_antigravity(
                top_esc_source,
                antigravity_home=intra_home,
                include_skills=False,
                include_mcp=False,
            )
        assert cfg_file.read_bytes() == orig_cfg_bytes
        assert cfg_file.stat().st_mtime_ns == orig_cfg_mtime
        assert logo_file.read_bytes() == orig_logo_bytes
        assert logo_file.stat().st_mtime_ns == orig_logo_mtime

    # (b) R40-B1: escaping skills/evil-skill -> outside_skill_dir, escaping ancestor
    #     skills -> outside_skills_dir, and dangling skills -> /nonexistent
    outside_skills_dir = tmp_path / "r40-b1-outside-skills"
    outside_evil_skill = outside_skills_dir / "evil-skill"
    outside_evil_skill.mkdir(parents=True)
    (outside_evil_skill / "SKILL.md").write_text(
        "---\nname: evil-skill\ndescription: Evil\n---\n# Evil\n", encoding="utf-8"
    )
    (outside_evil_skill / "secret.txt").write_text("TOP_SECRET\n", encoding="utf-8")

    # Case 1: plugin/skills/evil-skill -> outside_evil_skill
    evil_child_source = tmp_path / "r40-b1-evil-skill-child"
    shutil.copytree(source, evil_child_source, symlinks=True)
    (evil_child_source / "skills" / "evil-skill").symlink_to(
        outside_evil_skill, target_is_directory=True
    )

    # Case 2: plugin/skills -> outside_skills_dir (ancestor symlink)
    evil_ancestor_source = tmp_path / "r40-b1-evil-skills-ancestor"
    shutil.copytree(source, evil_ancestor_source, symlinks=True)
    shutil.rmtree(evil_ancestor_source / "skills")
    (evil_ancestor_source / "skills").symlink_to(outside_skills_dir, target_is_directory=True)

    # Direct check proving unconditional _resolve_contained_asset() catches ancestor symlink
    # even though src_dir.is_symlink() is False!
    ancestor_child_path = evil_ancestor_source / "skills" / "evil-skill"
    assert not ancestor_child_path.is_symlink()
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        _audit_source_tree_against_destination(
            ancestor_child_path,
            tmp_path / "r40-direct-audit-dst",
            containment_root=evil_ancestor_source,
        )
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        _copy_skill_tree(
            ancestor_child_path,
            tmp_path / "r40-direct-copy-dst",
            containment_root=evil_ancestor_source,
        )
    assert not (tmp_path / "r40-direct-copy-dst").exists()

    # Case 3: dangling plugin/skills -> /nonexistent
    dangling_skills_source = tmp_path / "r40-b1-dangling-skills"
    shutil.copytree(source, dangling_skills_source, symlinks=True)
    shutil.rmtree(dangling_skills_source / "skills")
    (dangling_skills_source / "skills").symlink_to(tmp_path / "nonexistent-skills-target")

    for r40_label, bad_plugin_dir, expected_match in (
        ("evil_skill_child", evil_child_source, "resolves outside"),
        ("evil_skills_ancestor", evil_ancestor_source, "resolves outside"),
        ("dangling_skills", dangling_skills_source, "cannot be resolved"),
    ):
        fresh_r40_home = tmp_path / f"agy-r40-fresh-{r40_label}"
        venv_r40_state = tmp_path / f"state-r40-fresh-{r40_label}"
        with pytest.raises(AntigravityInstallError, match=expected_match):
            preflight_install_destination(
                plugin_root=bad_plugin_dir,
                antigravity_home=fresh_r40_home,
                include_skills=True,
                include_mcp=False,
            )
        rc_r40 = cli.main(
            [
                "install",
                "antigravity",
                "--venv",
                "--plugin-root",
                str(bad_plugin_dir),
                "--antigravity-home",
                str(fresh_r40_home),
                "--state-root",
                str(venv_r40_state),
                "--no-mcp",
            ]
        )
        cap_r40 = capsys.readouterr()
        assert rc_r40 == cli.EXIT_PROBLEM, (r40_label, cap_r40)
        assert "Traceback" not in cap_r40.err
        assert expected_match in cap_r40.err, (r40_label, cap_r40.err)
        assert not (venv_r40_state / "venv").exists()
        assert not (fresh_r40_home / "plugins" / PLUGIN_NAME).exists()

        with pytest.raises(AntigravityInstallError, match=expected_match):
            install_antigravity(
                bad_plugin_dir,
                antigravity_home=fresh_r40_home,
                include_skills=True,
                include_mcp=False,
            )
        assert not (fresh_r40_home / "plugins" / PLUGIN_NAME).exists()

        # Reinstall also fails preflight with zero writes to existing destination
        cfg_file = fresh_intra.config_path
        orig_cfg_bytes = cfg_file.read_bytes()
        orig_cfg_mtime = cfg_file.stat().st_mtime_ns
        with pytest.raises(AntigravityInstallError, match=expected_match):
            preflight_install_destination(
                plugin_root=bad_plugin_dir,
                antigravity_home=intra_home,
                include_skills=True,
                include_mcp=False,
            )
        with pytest.raises(AntigravityInstallError, match=expected_match):
            install_antigravity(
                bad_plugin_dir,
                antigravity_home=intra_home,
                include_skills=True,
                include_mcp=False,
            )
        assert cfg_file.read_bytes() == orig_cfg_bytes
        assert cfg_file.stat().st_mtime_ns == orig_cfg_mtime

    # (c) R40-B1 preflight/install parity on unowned colliding dest_entry (R8-B1) when
    #     source skills/<name>/SKILL.md is an escaping symlink: both preflight AND install
    #     reject pre-venv / pre-write while leaving the unowned user skill untouched on disk.
    esc_colliding_source = tmp_path / "r40-b1-esc-colliding-skill-md"
    shutil.copytree(source, esc_colliding_source, symlinks=True)
    colliding_src_md = esc_colliding_source / "skills" / "n8n-code-javascript" / "SKILL.md"
    colliding_src_md.unlink()
    colliding_src_md.symlink_to(outside_dir / "secret.md")

    unowned_cfg = unowned_base.config_path
    orig_unowned_cfg_bytes = unowned_cfg.read_bytes()
    orig_unowned_cfg_mtime = unowned_cfg.stat().st_mtime_ns
    unowned_venv_state = tmp_path / "state-r40-b1-unowned-colliding"

    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        preflight_install_destination(
            plugin_root=esc_colliding_source,
            antigravity_home=unowned_home,
            include_skills=True,
            include_mcp=False,
        )
    rc_colliding = cli.main(
        [
            "install",
            "antigravity",
            "--venv",
            "--plugin-root",
            str(esc_colliding_source),
            "--antigravity-home",
            str(unowned_home),
            "--state-root",
            str(unowned_venv_state),
            "--no-mcp",
        ]
    )
    cap_colliding = capsys.readouterr()
    assert rc_colliding == cli.EXIT_PROBLEM, cap_colliding
    assert "Traceback" not in cap_colliding.err
    assert "resolves outside" in cap_colliding.err, cap_colliding.err
    assert not (unowned_venv_state / "venv").exists()
    with pytest.raises(AntigravityInstallError, match="resolves outside"):
        install_antigravity(
            esc_colliding_source,
            antigravity_home=unowned_home,
            include_skills=True,
            include_mcp=False,
        )
    assert unowned_cfg.read_bytes() == orig_unowned_cfg_bytes
    assert unowned_cfg.stat().st_mtime_ns == orig_unowned_cfg_mtime
    assert (user_colliding_dir / "USER_CUSTOM.md").read_text(encoding="utf-8") == "# User Owned\n"


def test_r43_c_b2_source_symlink_containment_blocks_agents_commands_and_hooks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R43-C-B2: escaping symlinks in agents/, commands/, hooks/, or .claude-plugin/ fail preflight, install (global & workspace), and CLI --venv before any write or venv creation."""
    import shutil

    source = pin_plugin_root()
    outside_dir = tmp_path / "r43-b2-outside"
    outside_dir.mkdir()
    outside_md = outside_dir / "secret.md"
    outside_md.write_text(
        "---\nname: secret\ndescription: secret\n---\nHOST_SECRET_CONTENT\n",
        encoding="utf-8",
    )
    outside_hooks_json = outside_dir / "hooks.json"
    outside_hooks_json.write_text(
        (source / "hooks" / "hooks.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    outside_plugin_json = outside_dir / "plugin.json"
    outside_plugin_json.write_text('{"name":"secret"}\n', encoding="utf-8")

    def _build_escaped_tree(label: str) -> Path:
        copy = tmp_path / f"r43-b2-src-{label}"
        shutil.copytree(source, copy, symlinks=True)
        if label == "agent_file":
            target = copy / "agents" / "pact-backend-coder.md"
            target.unlink()
            target.symlink_to(outside_md)
        elif label == "agents_dir":
            shutil.rmtree(copy / "agents")
            (copy / "agents").symlink_to(outside_dir, target_is_directory=True)
        elif label == "command_file":
            target = copy / "commands" / "next.md"
            target.unlink()
            target.symlink_to(outside_md)
        elif label == "commands_dir":
            shutil.rmtree(copy / "commands")
            (copy / "commands").symlink_to(outside_dir, target_is_directory=True)
        elif label == "hooks_json":
            target = copy / "hooks" / "hooks.json"
            target.unlink()
            target.symlink_to(outside_hooks_json)
        elif label == "hooks_dir":
            shutil.rmtree(copy / "hooks")
            (copy / "hooks").symlink_to(outside_dir, target_is_directory=True)
        elif label == "claude_plugin_json":
            cp_dir = copy / ".claude-plugin"
            cp_dir.mkdir(exist_ok=True)
            cp_json = cp_dir / "plugin.json"
            if cp_json.exists() or cp_json.is_symlink():
                cp_json.unlink()
            cp_json.symlink_to(outside_plugin_json)
        else:
            raise AssertionError(f"unknown label {label}")
        return copy

    for label in (
        "agent_file",
        "agents_dir",
        "command_file",
        "commands_dir",
        "hooks_json",
        "hooks_dir",
        "claude_plugin_json",
    ):
        bad_src = _build_escaped_tree(label)

        # Global preflight + install + CLI --venv
        g_home = tmp_path / f"r43-b2-global-{label}"
        g_venv_state = tmp_path / f"r43-b2-venv-{label}"
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            preflight_install_destination(
                scope="global",
                plugin_root=bad_src,
                antigravity_home=g_home,
                include_mcp=False,
                include_skills=True,
            )
        rc = cli.main(
            [
                "install",
                "antigravity",
                "--venv",
                "--plugin-root",
                str(bad_src),
                "--antigravity-home",
                str(g_home),
                "--state-root",
                str(g_venv_state),
                "--no-mcp",
            ]
        )
        cap = capsys.readouterr()
        assert rc == cli.EXIT_PROBLEM, (label, cap)
        assert "Traceback" not in cap.err, (label, cap.err)
        assert "resolves outside" in cap.err, (label, cap.err)
        assert not (g_venv_state / "venv").exists(), (label, "venv must not be created")
        assert not (g_home / "plugins" / PLUGIN_NAME).exists(), label

        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            install_antigravity(
                bad_src,
                scope="global",
                antigravity_home=g_home,
                include_mcp=False,
                include_skills=True,
            )
        assert not (g_home / "plugins" / PLUGIN_NAME).exists(), label

        # Workspace preflight + install
        ws_dir = tmp_path / f"r43-b2-ws-{label}"
        ws_dir.mkdir()
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            preflight_install_destination(
                scope="workspace",
                target=ws_dir,
                plugin_root=bad_src,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError, match="resolves outside"):
            install_antigravity(
                bad_src,
                scope="workspace",
                target=ws_dir,
                include_mcp=False,
                include_skills=True,
            )
        assert not (ws_dir / ".agents" / "plugins" / PLUGIN_NAME).exists(), label

    # R64-C-B1: contained source symlinks inside hooks/ are refused on preflight & install
    hooks_sym_src = tmp_path / "r64-b1-hooks-sym-src"
    shutil.copytree(source, hooks_sym_src, symlinks=True)
    (hooks_sym_src / "hooks" / "alias.py").symlink_to("pin_caps.py")
    hooks_sym_home = tmp_path / "r64-b1-hooks-sym-global"
    with pytest.raises(AntigravityInstallError, match="symlink"):
        preflight_install_destination(
            scope="global",
            plugin_root=hooks_sym_src,
            antigravity_home=hooks_sym_home,
            include_mcp=False,
            include_skills=True,
        )
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(
            hooks_sym_src,
            scope="global",
            antigravity_home=hooks_sym_home,
            include_mcp=False,
            include_skills=True,
        )
    assert not (hooks_sym_home / "plugins" / PLUGIN_NAME).exists()

    # R64-C-S1: self-referential symlink loops under protocols/ or skills/ raise
    # AntigravityInstallError cleanly (never uncaught RuntimeError) with zero writes.
    for loop_label, rel_loop in (
        ("protocols_loop", Path("protocols") / "loop.md"),
        ("skill_loop", Path("skills") / "pact-memory" / "loop.md"),
    ):
        loop_src = tmp_path / f"r64-s1-{loop_label}-src"
        shutil.copytree(source, loop_src, symlinks=True)
        (loop_src / rel_loop).symlink_to("loop.md")
        loop_home = tmp_path / f"r64-s1-{loop_label}-global"
        with pytest.raises(
            AntigravityInstallError,
            match=r"Symlink loop|Too many levels of symbolic links",
        ):
            preflight_install_destination(
                scope="global",
                plugin_root=loop_src,
                antigravity_home=loop_home,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(
            AntigravityInstallError,
            match=r"Symlink loop|Too many levels of symbolic links",
        ):
            install_antigravity(
                loop_src,
                scope="global",
                antigravity_home=loop_home,
                include_mcp=False,
                include_skills=True,
            )
        assert not (loop_home / "plugins" / PLUGIN_NAME).exists(), loop_label

    # NIT-R65-01 T08b: contained top-level source/hooks symlink is refused on preflight & install
    t08b_src = tmp_path / "r65-t08b-src"
    shutil.copytree(source, t08b_src, symlinks=True)
    shutil.move(str(t08b_src / "hooks"), str(t08b_src / "real_hooks"))
    (t08b_src / "hooks").symlink_to("real_hooks", target_is_directory=True)
    t08b_home = tmp_path / "r65-t08b-global"
    with pytest.raises(AntigravityInstallError, match="symlink"):
        preflight_install_destination(
            scope="global",
            plugin_root=t08b_src,
            antigravity_home=t08b_home,
            include_mcp=False,
            include_skills=True,
        )
    with pytest.raises(AntigravityInstallError, match="symlink"):
        install_antigravity(
            t08b_src,
            scope="global",
            antigravity_home=t08b_home,
            include_mcp=False,
            include_skills=True,
        )
    assert not (t08b_home / "plugins" / PLUGIN_NAME).exists()

    # R65-S1: Python 3.12 Path.resolve() RuntimeError symlink-loop hardening across
    # _is_owned_skill_link, _assert_contained_destination, _audit_source_tree_against_destination,
    # and _copy_skill_tree.
    from pact_harness.install.antigravity import (
        _assert_contained_destination,
        _audit_source_tree_against_destination,
        _copy_skill_tree,
    )

    s1_home = tmp_path / "r65-s1-dest-loop"
    s1_res = install_antigravity(
        source, scope="global", antigravity_home=s1_home, include_mcp=False, include_skills=True
    )
    # (a) Colliding self-referential symlink loop under destination/hooks/ raises AntigravityInstallError
    pin_caps_dst = s1_res.plugin_dir / "hooks" / "pin_caps.py"
    pin_caps_bytes = pin_caps_dst.read_bytes()
    pin_caps_dst.unlink()
    pin_caps_dst.symlink_to("pin_caps.py")
    try:
        with pytest.raises(AntigravityInstallError, match="foreign symlink"):
            preflight_install_destination(
                scope="global",
                plugin_root=source,
                antigravity_home=s1_home,
                include_mcp=False,
                include_skills=True,
            )
        with pytest.raises(AntigravityInstallError, match="foreign symlink"):
            install_antigravity(
                source,
                scope="global",
                antigravity_home=s1_home,
                include_mcp=False,
                include_skills=True,
            )
    finally:
        pin_caps_dst.unlink()
        pin_caps_dst.write_bytes(pin_caps_bytes)

    # (b) Unowned self-referential loop under destination/hooks/ survives --no-skills and uninstall
    #     cleanly (writes "installed": false stub instead of crashing with RuntimeError mid-uninstall)
    user_loop = s1_res.plugin_dir / "hooks" / "loop.py"
    user_loop.symlink_to("loop.py")
    install_antigravity(
        source, scope="global", antigravity_home=s1_home, include_mcp=False, include_skills=False
    )
    assert user_loop.is_symlink()
    assert not (s1_res.plugin_dir / "hooks" / "pin_caps.py").exists()
    install_antigravity(
        source, scope="global", antigravity_home=s1_home, include_mcp=False, include_skills=True
    )
    assert (s1_res.plugin_dir / "hooks" / "pin_caps.py").is_file()
    uninstall_antigravity(scope="global", antigravity_home=s1_home)
    assert user_loop.is_symlink()
    assert not (s1_res.plugin_dir / "hooks" / "pin_caps.py").exists()
    stub_manifest = json.loads(
        (s1_res.plugin_dir / ".pact-antigravity.json").read_text(encoding="utf-8")
    )
    assert stub_manifest["installed"] is False

    # (c) Cyclic ancestor symlink in _assert_contained_destination raises AntigravityInstallError
    loop_anc = tmp_path / "r65-s1-loop-anc"
    loop_anc.symlink_to("r65-s1-loop-anc")
    with pytest.raises(AntigravityInstallError, match="cannot resolve destination"):
        _assert_contained_destination(loop_anc / "sub", ("plugins", PLUGIN_NAME), action="install")

    # (d) Cyclic containment_root in _audit_source_tree_against_destination & _copy_skill_tree
    with pytest.raises(AntigravityInstallError, match="cannot resolve containment root"):
        _audit_source_tree_against_destination(
            source / "hooks", tmp_path / "r65-s1-dst-a", containment_root=loop_anc
        )
    with pytest.raises(AntigravityInstallError, match="cannot resolve containment root"):
        _copy_skill_tree(
            source / "hooks", tmp_path / "r65-s1-dst-c", containment_root=loop_anc
        )

    # (e) R109-TEST-B1 / R109-SEC-L3: cyclic installed_plugin_dir in _installed_plugin_base
    #     rejects ELOOP across BOTH Python 3.12 and Python 3.14+
    from pact_harness.install._antigravity_render import _installed_plugin_base

    with pytest.raises(AntigravityInstallError, match="cannot resolve plugin directory"):
        _installed_plugin_base(loop_anc, portable_workspace=False)
    with pytest.raises(AntigravityInstallError, match="cannot resolve plugin directory"):
        _installed_plugin_base(loop_anc / "sub", portable_workspace=False)


def test_r43_c_n1_installed_markdown_fragment_anchors_resolve_to_split_references(
    tmp_path: Path,
) -> None:
    """R43-C-N1: all split-skill #anchor links retarget to references/full.md#<anchor> with exact byte caps across global and workspace installs."""
    import re

    source = pin_plugin_root()

    def _indep_scan_inline(text: str) -> str:
        """Independent character-scanner Markdown inline unwrapper (zero regexes mirrored from prod, R70-Cold-N2)."""
        out: list[str] = []
        i = 0
        n = len(text)

        def _is_word_char(ch: str) -> bool:
            return ch.isalnum() or ch == "_"

        while i < n:
            ch = text[i]
            # 1) Backtick code spans
            if ch == "`":
                j = i
                while j < n and text[j] == "`":
                    j += 1
                ticks = j - i
                delim = "`" * ticks
                close = text.find(delim, j)
                while close != -1:
                    after = close + ticks
                    if (close == j or text[close - 1] != "`") and (after == n or text[after] != "`"):
                        break
                    close = text.find(delim, after)
                if close != -1:
                    inner = text[j:close]
                    if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip(" "):
                        inner = inner[1:-1]
                    out.append(inner)
                    i = close + ticks
                    continue
                out.append(delim)
                i = j
                continue

            # 2) Inline images ![alt](url) / ![alt][ref] and links [label](url) / [label][ref]
            if ch == "[" or (ch == "!" and i + 1 < n and text[i + 1] == "["):
                label_start = i + (2 if ch == "!" else 1)
                depth = 1
                k = label_start
                while k < n and depth > 0:
                    if text[k] == "`":
                        bt = k
                        while bt < n and text[bt] == "`":
                            bt += 1
                        delim = "`" * (bt - k)
                        cl = text.find(delim, bt)
                        k = (cl + (bt - k)) if cl != -1 else bt
                        continue
                    if text[k] == "[":
                        depth += 1
                    elif text[k] == "]":
                        depth -= 1
                        if depth == 0:
                            break
                    k += 1
                if depth == 0 and k + 1 < n and text[k + 1] in ("(", "["):
                    opener = text[k + 1]
                    closer = ")" if opener == "(" else "]"
                    p_depth = 1
                    m = k + 2
                    while m < n and p_depth > 0:
                        if text[m] == opener:
                            p_depth += 1
                        elif text[m] == closer:
                            p_depth -= 1
                            if p_depth == 0:
                                break
                        m += 1
                    if p_depth == 0:
                        out.append(_indep_scan_inline(text[label_start:k]))
                        i = m + 1
                        continue

            # 3) Emphasis / strikethrough delimiters (** / ~~ / * / __ / _)
            matched_em = False
            for delim in ("**", "~~", "__", "*", "_"):
                dlen = len(delim)
                if text[i : i + dlen] != delim:
                    continue
                if delim[0] == "_" and i > 0 and _is_word_char(text[i - 1]):
                    continue
                if i + dlen < n and text[i + dlen].isspace():
                    continue
                search_from = i + dlen
                while True:
                    end_pos = text.find(delim, search_from)
                    if end_pos == -1:
                        break
                    if end_pos > i + dlen and not text[end_pos - 1].isspace():
                        if delim[0] == "_" and (
                            end_pos + dlen < n and _is_word_char(text[end_pos + dlen])
                        ):
                            search_from = end_pos + 1
                            continue
                        out.append(_indep_scan_inline(text[i + dlen : end_pos]))
                        i = end_pos + dlen
                        matched_em = True
                        break
                    search_from = end_pos + 1
                if matched_em:
                    break
            if matched_em:
                continue

            out.append(ch)
            i += 1
        return "".join(out)

    def _indep_gfm_slug(heading: str) -> str:
        unwrapped = _indep_scan_inline(heading.strip()).lower()
        chars: list[str] = []
        for ch in unwrapped:
            if ch == " ":
                chars.append("-")
            elif ch.isalnum() or ch in ("_", "-"):
                chars.append(ch)
        return "".join(chars)

    def _indep_anchors(md_text: str) -> set[str]:
        anchors: set[str] = set()
        counts: dict[str, int] = {}
        in_fence = False
        fc = ""
        fl = 0
        for line in md_text.splitlines():
            mf = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
            if mf:
                tok = mf.group(1)
                if not in_fence:
                    if not (tok[0] == "`" and "`" in line[mf.end() :]):
                        in_fence, fc, fl = True, tok[0], len(tok)
                        continue
                elif tok[0] == fc and len(tok) >= fl and not line[mf.end() :].strip():
                    in_fence = False
                    continue
            if in_fence:
                continue
            mh = re.match(r"^[ ]{0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+[ \t]*)?$", line)
            if mh:
                base = _indep_gfm_slug(mh.group(1))
                if base in counts:
                    counts[base] += 1
                    anchors.add(f"{base}-{counts[base]}")
                else:
                    counts[base] = 0
                    anchors.add(base)
        return anchors

    def _strip_inline_code(line: str) -> str:
        out: list[str] = []
        pos = 0
        n = len(line)
        while pos < n:
            if line[pos] != "`":
                out.append(line[pos])
                pos += 1
                continue
            end = pos
            while end < n and line[end] == "`":
                end += 1
            ticks = end - pos
            delim = "`" * ticks
            close = line.find(delim, end)
            while close != -1:
                after = close + ticks
                if (close == end or line[close - 1] != "`") and (after == n or line[after] != "`"):
                    break
                close = line.find(delim, after)
            if close == -1:
                out.append(line[pos:end])
                pos = end
            else:
                pos = close + ticks
        return "".join(out)

    link_re = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"\n]*\")?\)")

    global_home = tmp_path / "r43-n1-global"
    ws_dir = tmp_path / "r43-n1-ws"
    ws_dir.mkdir()

    installs = (
        (
            "global",
            install_antigravity(
                source,
                scope="global",
                antigravity_home=global_home,
                include_skills=True,
                include_mcp=False,
            ).plugin_dir,
        ),
        (
            "workspace",
            install_antigravity(
                source,
                scope="workspace",
                target=ws_dir,
                include_skills=True,
                include_mcp=False,
            ).plugin_dir,
        ),
    )

    # Pre-existing upstream vendored PACT v4.9.9 non-split links (not split by installer)
    upstream_non_split_anchors = {
        ("agents/pact-orchestrator.md", "../protocols/pact-completion-authority.md#meta-block"),
        ("protocols/pact-protocols.md", "pact-completion-authority.md#meta-block"),
        ("protocols/pact-variety.md", "pact-completion-authority.md#meta-block"),
    }

    for mode_label, pdir in installs:
        anchors_by_file = {
            md.resolve(): _indep_anchors(md.read_text(encoding="utf-8"))
            for md in sorted(pdir.rglob("*.md"))
        }
        broken_files: list[tuple[str, int, str]] = []
        broken_skill_anchors: list[tuple[str, int, str]] = []
        broken_other_anchors: list[tuple[str, int, str]] = []
        retargeted_count = 0

        for md in sorted(pdir.rglob("*.md")):
            rel_src = str(md.relative_to(pdir)).replace(os.sep, "/")
            in_fence = False
            fc = ""
            fl = 0
            for lineno, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
                mf = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
                if mf:
                    tok = mf.group(1)
                    if not in_fence:
                        if not (tok[0] == "`" and "`" in line[mf.end() :]):
                            in_fence, fc, fl = True, tok[0], len(tok)
                            continue
                    elif tok[0] == fc and len(tok) >= fl and not line[mf.end() :].strip():
                        in_fence = False
                        continue
                if in_fence:
                    continue
                for match in link_re.finditer(_strip_inline_code(line)):
                    raw_target = match.group(1)
                    if "://" in raw_target or raw_target.startswith(
                        ("mailto:", "#", "/", "${", "{")
                    ):
                        continue
                    if "#" in raw_target:
                        path_part, frag = raw_target.split("#", 1)
                    else:
                        path_part, frag = raw_target, ""
                    dest = (md.parent / path_part).resolve()
                    if not dest.exists():
                        broken_files.append((rel_src, lineno, raw_target))
                        continue
                    if frag and dest.suffix == ".md":
                        if "references/full.md#" in raw_target:
                            retargeted_count += 1
                        if frag.lower() not in anchors_by_file.get(dest, set()):
                            if "skills" in dest.relative_to(pdir.resolve()).parts:
                                broken_skill_anchors.append((rel_src, lineno, raw_target))
                            elif (rel_src, raw_target) not in upstream_non_split_anchors:
                                broken_other_anchors.append((rel_src, lineno, raw_target))

        assert broken_files == [], (mode_label, broken_files)
        assert broken_skill_anchors == [], (mode_label, broken_skill_anchors)
        assert broken_other_anchors == [], (mode_label, broken_other_anchors)
        assert retargeted_count >= 23, (mode_label, retargeted_count)

        # Spot-check all 4 Cold examples now point directly to references/full.md#<anchor>
        assert (
            "../skills/pact-agent-teams/references/full.md#handoff-format"
            in (pdir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
        ), mode_label
        assert (
            "../skills/pact-agent-teams/references/full.md#on-completion--handoff-required"
            in (pdir / "protocols" / "pact-completion-authority.md").read_text(encoding="utf-8")
        ), mode_label
        assert (
            "../../pact-orchestrate/references/full.md#agent-stall-detection"
            in (pdir / "skills" / "pact-compact" / "references" / "full.md").read_text(
                encoding="utf-8"
            )
        ), mode_label
        assert (
            "../pact-agent-teams/references/full.md#on-rejection-wake-signal-receipt"
            in (pdir / "skills" / "pact-teachback" / "SKILL.md").read_text(encoding="utf-8")
        ), mode_label

        # Re-verify strict Antigravity byte caps after retargeting
        assert (pdir / "rules" / "AGENTS.md").stat().st_size <= 12_000, mode_label
        for skill_md in sorted((pdir / "skills").glob("*/SKILL.md")):
            assert skill_md.stat().st_size <= MAX_SKILL_BODY_BYTES, (mode_label, skill_md)

    # R70-Cold-N2: explicit known-expected GFM heading slug vectors (inline links, images,
    # code spans, emphasis, identifier underscores, double hyphens, and duplicate suffixes)
    # verified against BOTH production _gfm_heading_slug and independent _indep_gfm_slug,
    # plus end-to-end anchor retargeting on a synthetic split skill with an inline-link heading.
    from pact_harness.install.antigravity import _extract_gfm_heading_anchors, _gfm_heading_slug

    gfm_vectors = (
        ("See [Foo](bar.md)", "see-foo"),
        ("Check ![Icon](img.png) & [Docs](https://example.com/a#b)", "check-icon--docs"),
        ("Use `foo_bar` safely", "use-foo_bar-safely"),
        ("`my_func` Overview", "my_func-overview"),
        (
            "See [`my_func`](bar.md) and **Bold** and _italic_ and ~~strike~~ and snake_case",
            "see-my_func-and-bold-and-italic-and-strike-and-snake_case",
        ),
        ("Nested [![Img](a.png)](b.md) and [Ref][ref-id]", "nested-img-and-ref"),
        ("Wiki [Link](https://en.wikipedia.org/wiki/Foo_(bar))", "wiki-link"),
        # NIT-R71-01 (G02/G07/G08) & R71-C-S1 (1-char emphasis, __bold__, multi-underscore identifiers)
        ("Code `[a](b)` and `_x_`", "code-ab-and-_x_"),
        ("Multiple _a_ and _b_ spans", "multiple-a-and-b-spans"),
        ("Compare _x_ vs _y_", "compare-x-vs-y"),
        ("Steps __1__ and __2__", "steps-1-and-2"),
        ("Multiple *a* and *b* spans", "multiple-a-and-b-spans"),
        ("Steps **1** and **2**", "steps-1-and-2"),
        ("Compare ~~a~~ and ~~b~~", "compare-a-and-b"),
        ("Keep foo_bar_baz intact", "keep-foo_bar_baz-intact"),
        ("Use snake_case and _italic_ and __bold__", "use-snake_case-and-italic-and-bold"),
        ("[![Logo](logo.png)](https://example.com)", "logo"),
        (
            "Wiki [Python](https://en.wikipedia.org/wiki/Python_(programming_language))",
            "wiki-python",
        ),
    )
    for raw_heading, expected_slug in gfm_vectors:
        assert _gfm_heading_slug(raw_heading) == expected_slug, raw_heading
        assert _indep_gfm_slug(raw_heading) == expected_slug, raw_heading

    # ATX closing hashes edge cases (# Heading ###, # C#, # ###)
    assert _extract_gfm_heading_anchors("# Heading ###  \n## C#\n### ###\n") == {"heading", "c", ""}

    # R71-S1: billion-laughs NUL-token expansion bomb and literal \x00C0\x00 collision
    import time

    bomb_parts = [f"`\x00C{i}\x00\x00C{i}\x00`" for i in range(1, 30)] + ["`END`"]
    bomb_heading = " ".join(bomb_parts)
    t0 = time.monotonic()
    bomb_slug = _gfm_heading_slug(bomb_heading)
    assert time.monotonic() - t0 < 1.0
    assert len(bomb_slug) <= len(bomb_heading)
    assert bomb_slug.endswith("-end")

    # Literal \x00C0\x00 outside code span must NOT expand to code_tokens[0]
    assert _gfm_heading_slug("`SECRET` \x00C0\x00") == "secret-c0"

    # R71-S2: strictly O(L) linear worst-case timing on adversarial ReDoS / nested-bracket payloads
    redos_payloads = (
        ("single_underscore", "# " + " _a" * 50_000),
        ("double_underscore", "# " + " __a" * 50_000),
        ("single_asterisk", "# " + " *a" * 50_000),
        ("double_asterisk", "# " + " **a" * 50_000),
        ("tilde_strike", "# " + " ~~a" * 50_000),
        ("unclosed_inline_link", "# " + "[a](a" * 30_000),
        ("unclosed_ref_link", "# " + "[a][" * 30_000),
        ("deep_nested_brackets", "# " + "[" * 30_000 + "a" + "]" * 30_000),
        ("distinct_backtick_runs", "# " + "".join("`" * i + "a" for i in range(1, 300))),
        ("atx_trailing_spaces_hashes", "# a" + " " * 20_000 + "#" * 500 + "x"),
    )
    for redos_label, payload in redos_payloads:
        start_t = time.monotonic()
        anchors = _extract_gfm_heading_anchors(payload)
        elapsed = time.monotonic() - start_t
        assert elapsed < 1.0, (redos_label, elapsed)
        assert len(anchors) == 1, redos_label

    dup_doc = "# Repeat [A](x.md)\n\n## Repeat [B](y.md)\n\n### Repeat [A](z.md)\n\n#### Repeat [A](w.md)\n"
    expected_dup_anchors = {"repeat-a", "repeat-b", "repeat-a-1", "repeat-a-2"}
    assert _extract_gfm_heading_anchors(dup_doc) == expected_dup_anchors
    assert _indep_anchors(dup_doc) == expected_dup_anchors

    # End-to-end synthetic split skill whose heading contains an inline Markdown link
    r70_src = tmp_path / "r70-gfm-src"
    (r70_src / "hooks").mkdir(parents=True)
    (r70_src / "hooks" / "hooks.json").write_text('{"hooks": {}}\n', encoding="utf-8")
    (r70_src / "agents").mkdir()
    (r70_src / "agents" / "pact-backend-coder.md").write_text(
        "---\nname: pact-backend-coder\ndescription: coder\n---\nBody\n",
        encoding="utf-8",
    )
    (r70_src / "skills" / "r70-link-heading").mkdir(parents=True)
    (r70_src / "skills" / "r70-link-heading" / "SKILL.md").write_text(
        "---\nname: r70-link-heading\ndescription: Oversized heading with inline link\n---\n\n"
        "# Heading Demo\n\n## See [Foo](bar.md)\n\n"
        + ("x" * (MAX_SKILL_BODY_BYTES + 200))
        + "\n",
        encoding="utf-8",
    )
    (r70_src / "skills" / "r70-caller").mkdir(parents=True)
    (r70_src / "skills" / "r70-caller" / "SKILL.md").write_text(
        "---\nname: r70-caller\ndescription: Caller linking to inline-link heading\n---\n\n"
        "Jump to [Foo section](../r70-link-heading/SKILL.md#see-foo).\n",
        encoding="utf-8",
    )
    r70_res = install_antigravity(
        r70_src,
        scope="global",
        antigravity_home=tmp_path / "r70-gfm-home",
        include_mcp=False,
        include_skills=True,
    )
    caller_md = (r70_res.plugin_dir / "skills" / "r70-caller" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "[Foo section](../r70-link-heading/references/full.md#see-foo)" in caller_md
    assert "#see-foobar" not in caller_md


def test_r44_c_b2_s1_anchor_retargeting_respects_ownership_permissions_and_nul_links(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R44-C-B2 / R44-S1 / R44-C-N1 / MIN-R45-02: anchor retargeting strictly scopes to installer-owned Markdown files, preserves unowned user files & permissions (0o600/0o444), survives NUL-byte links, and end-to-end retargets & size-caps rules/AGENTS.md after Step 8b."""
    import shutil
    from pact_harness.install import antigravity as agy_mod

    source = pin_plugin_root()

    # Build a synthetic plugin containing a malformed NUL-byte link in an owned protocol
    # so we verify install_antigravity() never crashes on ValueError("embedded null byte").
    synth_plugin = tmp_path / "r44-b2-synth-plugin"
    shutil.copytree(source, synth_plugin, symlinks=True)
    nul_proto = synth_plugin / "protocols" / "r44-nul-link.md"
    nul_proto.write_text(
        "# Malformed NUL Link\n\n"
        "Malformed: [nul](a\x00b#sec) and valid: "
        "[handoff](../skills/pact-agent-teams/SKILL.md#handoff-format).\n",
        encoding="utf-8",
    )

    # Initial install with --no-skills so we can plant unowned user files + colliding skipped_skills
    agy_home = tmp_path / "agy-r44-b2"
    first = install_antigravity(
        synth_plugin,
        scope="global",
        antigravity_home=agy_home,
        include_skills=False,
        include_mcp=False,
    )
    pdir = first.plugin_dir

    # Plant unowned custom user files AND colliding skipped_skills with split-skill #anchor links
    # and strict modes (0o600 and 0o444).
    protected_files: list[tuple[Path, str, int]] = [
        (
            pdir / "skills" / "my-user-skill" / "SKILL.md",
            "# User Skill\nSee [handoff](../pact-agent-teams/SKILL.md#handoff-format).\n",
            0o600,
        ),
        (
            pdir / "agents" / "my-agent.md",
            "# User Agent\nSee [handoff](../skills/pact-agent-teams/SKILL.md#handoff-format).\n",
            0o600,
        ),
        (
            pdir / "rules" / "my-rule.md",
            "# User Rule\nSee [stall](../skills/pact-orchestrate/SKILL.md#agent-stall-detection).\n",
            0o444,
        ),
        (
            pdir / "skills" / "pact-memory" / "SKILL.md",
            "# Colliding User pact-memory\nSee [handoff](../pact-agent-teams/SKILL.md#handoff-format).\n",
            0o600,
        ),
        (
            pdir / "skills" / "n8n-code-javascript" / "SKILL.md",
            "# Colliding User n8n\nSee [stall](../pact-orchestrate/SKILL.md#agent-stall-detection).\n",
            0o444,
        ),
    ]
    try:
        for path, content, mode in protected_files:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            path.chmod(mode)

        reinstalled = install_antigravity(
            synth_plugin,
            scope="global",
            antigravity_home=agy_home,
            include_skills=True,
            include_mcp=False,
        )
        assert "pact-memory" in reinstalled.skipped_skills
        assert "n8n-code-javascript" in reinstalled.skipped_skills

        # Every unowned user file AND colliding skipped_skill stays byte-identical AND mode-identical!
        for path, expected_content, expected_mode in protected_files:
            assert path.read_text(encoding="utf-8") == expected_content, path
            assert stat.S_IMODE(path.lstat().st_mode) == expected_mode, (
                path,
                oct(stat.S_IMODE(path.lstat().st_mode)),
                oct(expected_mode),
            )

        # Owned protocol survived NUL-byte link AND still retargeted the valid split-skill link!
        nul_installed = (pdir / "protocols" / "r44-nul-link.md").read_text(encoding="utf-8")
        assert "[nul](a\x00b#sec)" in nul_installed
        assert "../skills/pact-agent-teams/references/full.md#handoff-format" in nul_installed

        # MIN-R45-02 (Z16 kill): end-to-end install_antigravity() retargets a split-skill #anchor
        # emitted by _render_rules_md into rules/AGENTS.md (Step 8b -> Step 8c), while leaving
        # unowned rules/my-rule.md byte-identical and mode 0o444.
        orig_render_rules = agy_mod._render_rules_md

        def _render_rules_with_split_anchor(*args: object, **kwargs: object) -> str:
            return (
                orig_render_rules(*args, **kwargs)
                + "\nSee [stall](../skills/pact-orchestrate/SKILL.md#agent-stall-detection).\n"
            )

        with monkeypatch.context() as mp:
            mp.setattr(agy_mod, "_render_rules_md", _render_rules_with_split_anchor)
            install_antigravity(
                synth_plugin,
                scope="global",
                antigravity_home=agy_home,
                include_skills=True,
                include_mcp=False,
            )
        updated_rules = (pdir / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        assert "../skills/pact-orchestrate/references/full.md#agent-stall-detection" in updated_rules
        assert (pdir / "rules" / "my-rule.md").read_text(encoding="utf-8") == protected_files[2][1]
        assert stat.S_IMODE((pdir / "rules" / "my-rule.md").lstat().st_mode) == 0o444

        # MIN-R45-02 (Z17 kill): when Step 8b writes rules/AGENTS.md at MAX_RULE_BYTES - 1
        # containing a split-skill #anchor and Step 8c retargeting pushes it over MAX_RULE_BYTES,
        # install_antigravity() raises AntigravityInstallError.
        def _render_rules_borderline_max(*args: object, **kwargs: object) -> str:
            prefix = "# PACT Rules\n\nSee [stall](../skills/pact-orchestrate/SKILL.md#agent-stall-detection).\n"
            pad = MAX_RULE_BYTES - 1 - len(prefix.encode("utf-8")) - 1
            return prefix + ("r" * pad) + "\n"

        z17_home = tmp_path / "agy-r45-z17"
        with monkeypatch.context() as mp:
            mp.setattr(agy_mod, "_render_rules_md", _render_rules_borderline_max)
            with pytest.raises(
                AntigravityInstallError,
                match=r"retargeted rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
            ):
                install_antigravity(
                    synth_plugin,
                    scope="global",
                    antigravity_home=z17_home,
                    include_skills=True,
                    include_mcp=False,
                )

        # COLD-R86-S2: Reinstall whose generated (or post-retarget) rules/AGENTS.md exceeds
        # MAX_RULE_BYTES fails in preflight BEFORE mutating pact-config.json, manifest, or skills/,
        # leaving the prior shadow install completely intact and cleanly uninstallable.
        cold86_home = tmp_path / "agy-cold86-s2"
        base_res = install_antigravity(
            synth_plugin,
            scope="global",
            antigravity_home=cold86_home,
            mode="shadow",
            include_skills=True,
            include_mcp=False,
        )
        base_pdir = base_res.plugin_dir
        snap_cfg = (base_pdir / CONFIG_NAME).read_bytes()
        snap_manifest = (base_pdir / MANIFEST_NAME).read_bytes()
        snap_rules = (base_pdir / "rules" / "AGENTS.md").read_bytes()
        snap_skills = sorted(p.name for p in (base_pdir / "skills").iterdir())
        assert json.loads(snap_cfg.decode("utf-8"))["mode"] == "shadow"

        bloated_plugin = tmp_path / "bloated-plugin-cold86-s2"
        shutil.copytree(synth_plugin, bloated_plugin, symlinks=True)
        for idx in range(600):
            (bloated_plugin / "commands" / f"extra-overflow-cmd-{idx:04d}.md").write_text(
                f"---\ndescription: Extra command {idx}\n---\n# Extra {idx}\n\nBody.\n",
                encoding="utf-8",
            )
        with pytest.raises(
            AntigravityInstallError,
            match=r"generated rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
        ):
            install_antigravity(
                bloated_plugin,
                scope="global",
                antigravity_home=cold86_home,
                mode="enforce",
                include_skills=True,
                include_mcp=False,
            )
        assert (base_pdir / CONFIG_NAME).read_bytes() == snap_cfg
        assert json.loads((base_pdir / CONFIG_NAME).read_text(encoding="utf-8"))["mode"] == "shadow"
        assert (base_pdir / MANIFEST_NAME).read_bytes() == snap_manifest
        assert (base_pdir / "rules" / "AGENTS.md").read_bytes() == snap_rules
        assert sorted(p.name for p in (base_pdir / "skills").iterdir()) == snap_skills

        # Borderline post-retarget overflow on reinstall also fails in preflight without mutation.
        with monkeypatch.context() as mp_re:
            mp_re.setattr(agy_mod, "_render_rules_md", _render_rules_borderline_max)
            with pytest.raises(
                AntigravityInstallError,
                match=r"retargeted rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
            ):
                install_antigravity(
                    synth_plugin,
                    scope="global",
                    antigravity_home=cold86_home,
                    mode="enforce",
                    include_skills=True,
                    include_mcp=False,
                )
        assert (base_pdir / CONFIG_NAME).read_bytes() == snap_cfg
        assert (base_pdir / MANIFEST_NAME).read_bytes() == snap_manifest
        assert (base_pdir / "rules" / "AGENTS.md").read_bytes() == snap_rules
        assert sorted(p.name for p in (base_pdir / "skills").iterdir()) == snap_skills

        # COLD-R90-S2: preflight_install_destination() shares the read-only MAX_RULE_BYTES
        # check (both generated and post-retarget) so oversized plugins fail before
        # ensure_venv() or any destination write runs.
        import contextlib

        cold90_fresh_home = tmp_path / "agy-cold90-fresh"
        with pytest.raises(
            AntigravityInstallError,
            match=r"generated rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
        ):
            preflight_install_destination(
                scope="global",
                antigravity_home=cold90_fresh_home,
                plugin_root=bloated_plugin,
                include_skills=True,
                include_mcp=False,
            )
        assert not cold90_fresh_home.exists()

        # Reinstall preflight rejects both direct and post-retarget overflow with zero mutations.
        with pytest.raises(
            AntigravityInstallError,
            match=r"generated rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
        ):
            preflight_install_destination(
                scope="global",
                antigravity_home=cold86_home,
                plugin_root=bloated_plugin,
                mode="enforce",
                include_skills=True,
                include_mcp=False,
            )
        with monkeypatch.context() as mp_pf_re:
            mp_pf_re.setattr(agy_mod, "_render_rules_md", _render_rules_borderline_max)
            with pytest.raises(
                AntigravityInstallError,
                match=r"retargeted rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
            ):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=cold86_home,
                    plugin_root=synth_plugin,
                    mode="enforce",
                    include_skills=True,
                    include_mcp=False,
                )
        assert (base_pdir / CONFIG_NAME).read_bytes() == snap_cfg
        assert (base_pdir / MANIFEST_NAME).read_bytes() == snap_manifest
        assert (base_pdir / "rules" / "AGENTS.md").read_bytes() == snap_rules
        assert sorted(p.name for p in (base_pdir / "skills").iterdir()) == snap_skills

        # Edge-case parity: plugin_root=None skips cleanly, include_skills=False omits
        # bloated command list cleanly, workspace scope rejects oversized rules with zero writes,
        # and default_role is validated and forwarded into _render_rules_md().
        assert (
            preflight_install_destination(
                scope="global",
                antigravity_home=cold90_fresh_home,
                plugin_root=None,
            )
            is None
        )
        assert (
            preflight_install_destination(
                scope="global",
                antigravity_home=cold90_fresh_home,
                plugin_root=bloated_plugin,
                include_skills=False,
                include_mcp=False,
            )
            is None
        )
        assert not cold90_fresh_home.exists()

        cold90_ws = tmp_path / "ws-cold90-s2"
        cold90_ws.mkdir()
        with pytest.raises(
            AntigravityInstallError,
            match=r"generated rules/AGENTS\.md.*exceeding MAX_RULE_BYTES",
        ):
            preflight_install_destination(
                scope="workspace",
                target=cold90_ws,
                plugin_root=bloated_plugin,
                include_skills=True,
                include_mcp=False,
            )
        assert not any(cold90_ws.iterdir())

        with pytest.raises(AntigravityInstallError, match="default_role must be one of"):
            preflight_install_destination(
                scope="global",
                antigravity_home=cold90_fresh_home,
                plugin_root=synth_plugin,
                default_role="bogus-role",
            )
        seen_roles: list[str] = []
        orig_render_rules = agy_mod._render_rules_md

        def _spy_render_rules(*args: object, **kwargs: object) -> str:
            seen_roles.append(str(kwargs.get("default_role")))
            return orig_render_rules(*args, **kwargs)  # type: ignore[arg-type]

        with monkeypatch.context() as mp_role:
            mp_role.setattr(agy_mod, "_render_rules_md", _spy_render_rules)
            preflight_install_destination(
                scope="global",
                antigravity_home=cold90_fresh_home,
                plugin_root=synth_plugin,
                default_role="lead",
            )
        assert seen_roles == ["lead"]

        # Full CLI `pact install antigravity --venv` aborts in preflight before ensure_venv()
        # creates <state>/venv or destination files.
        cold90_cli_home = tmp_path / "agy-cold90-cli-venv"
        cold90_state = tmp_path / "state-cold90-cli-venv"
        cli_out = io.StringIO()
        cli_err = io.StringIO()
        with contextlib.redirect_stdout(cli_out), contextlib.redirect_stderr(cli_err):
            rc_cold90 = cli.main(
                [
                    "install",
                    "antigravity",
                    "--venv",
                    "--plugin-root",
                    str(bloated_plugin),
                    "--antigravity-home",
                    str(cold90_cli_home),
                    "--state-root",
                    str(cold90_state),
                    "--python",
                    sys.executable,
                ]
            )
        assert rc_cold90 != 0
        assert "exceeding MAX_RULE_BYTES" in (cli_err.getvalue() + cli_out.getvalue())
        assert not (cold90_state / "venv").exists()
        assert not cold90_state.exists()
        assert not cold90_cli_home.exists()

        uninstalled_cold86 = uninstall_antigravity(scope="global", antigravity_home=cold86_home)
        assert uninstalled_cold86.removed is True
        assert not base_pdir.exists()
    finally:
        for path, _, _ in protected_files:
            if path.exists():
                path.chmod(0o644)


def test_r44_c_s1_s2_n1_post_retarget_wrapping_commonmark_fence_and_edge_cases(
    tmp_path: Path,
) -> None:
    """R44-C-S1 / R44-C-S2 / R44-N1 / NIT-R44-01: post-retarget 24 KB wrapping convergence, wrapped stub digit-boundary cap, CommonMark §4.5 inline backtick fences, and Y23 edge cases."""
    import shutil
    from pact_harness.install.antigravity import (
        _extract_gfm_heading_anchors,
        _render_wrapped_skill_md,
        _retarget_split_skill_anchors,
        _rewrite_markdown_links,
    )

    source = pin_plugin_root()

    # 1) R44-C-S2 / R44-N1: CommonMark §4.5 inline triple-backtick line MUST NOT open a fence
    cm_doc = (
        "```foo``` inline triple-backtick span\n"
        "## Real Heading\n"
        "See [stall](../pact-orchestrate/SKILL.md#agent-stall-detection).\n"
    )
    assert "real-heading" in _extract_gfm_heading_anchors(cm_doc)
    rewritten_cm = _rewrite_markdown_links(cm_doc, lambda p: p.replace("SKILL.md", "FULL.md"))
    assert "../pact-orchestrate/FULL.md#agent-stall-detection" in rewritten_cm

    # 2) R44-C-S1 (a): 23,999-byte unwrapped owned skill linking to a split skill grows to >24,000
    #    bytes after retargeting -> wraps cleanly <=24,000 bytes, shifts links, updates manifest,
    #    and converges cross-skill #anchor links into the newly wrapped skill on the fixed-point pass!
    synth = tmp_path / "r44-s1-synth-plugin"
    shutil.copytree(source, synth, symlinks=True)

    borderline_dir = synth / "skills" / "borderline-skill"
    borderline_dir.mkdir(parents=True)
    borderline_prefix = (
        "---\n"
        "name: borderline-skill\n"
        "description: Borderline skill right below 24000 bytes\n"
        "---\n\n"
        "# Borderline Skill\n\n"
        "## Borderline Target\n\n"
        "See [stall](../pact-orchestrate/SKILL.md#agent-stall-detection).\n"
        "```foo``` inline triple-backtick line\n"
        "## Heading After Inline Triple Backticks\n\n"
    )
    pad_len = MAX_SKILL_BODY_BYTES - 1 - len(borderline_prefix.encode("utf-8")) - 1
    assert pad_len > 0
    borderline_text = borderline_prefix + ("a" * pad_len) + "\n"
    assert len(borderline_text.encode("utf-8")) == MAX_SKILL_BODY_BYTES - 1
    (borderline_dir / "SKILL.md").write_text(borderline_text, encoding="utf-8")

    # Caller skill referencing BOTH headings inside borderline-skill + Y23 edge cases (fences, inline code, #overview)
    caller_dir = synth / "skills" / "caller-skill"
    caller_dir.mkdir(parents=True)
    (caller_dir / "SKILL.md").write_text(
        "---\n"
        "name: caller-skill\n"
        "description: Calls borderline skill and tests edge cases\n"
        "---\n\n"
        "# Caller Skill\n\n"
        "Direct link: [bt](../borderline-skill/SKILL.md#borderline-target)\n"
        "Inline backtick heading: [hb](../borderline-skill/SKILL.md#heading-after-inline-triple-backticks)\n"
        "Stub-existing anchor stays on stub: [ov](../pact-orchestrate/SKILL.md#overview)\n"
        "Inline code stays untouched: `[ic](../pact-orchestrate/SKILL.md#agent-stall-detection)`\n"
        "```markdown\n"
        "[fenced-bt](../pact-orchestrate/SKILL.md#agent-stall-detection)\n"
        "```\n"
        "~~~\n"
        "[fenced-tilde](../pact-orchestrate/SKILL.md#agent-stall-detection)\n"
        "~~~\n",
        encoding="utf-8",
    )

    # Also test references/full-skill.md collision filename (NIT-R44-01 / Y23)
    collision_dir = synth / "skills" / "collision-big-skill"
    (collision_dir / "references").mkdir(parents=True)
    (collision_dir / "references" / "full.md").write_text("# Pre-existing Full Ref\n", encoding="utf-8")
    (collision_dir / "SKILL.md").write_text(
        "---\n"
        "name: collision-big-skill\n"
        "description: Oversized skill with existing references/full.md\n"
        "---\n\n"
        "# Collision Big Skill\n\n"
        "## Deep Collision Anchor\n\n"
        + ("word " * 5500)
        + "\n",
        encoding="utf-8",
    )
    (caller_dir / "references").mkdir(exist_ok=True)
    (caller_dir / "references" / "extra.md").write_text(
        "See [deep](../../collision-big-skill/SKILL.md#deep-collision-anchor).\n",
        encoding="utf-8",
    )

    agy_home = tmp_path / "agy-r44-s1"
    res = install_antigravity(
        synth,
        scope="global",
        antigravity_home=agy_home,
        include_skills=True,
        include_mcp=False,
    )
    pdir = res.plugin_dir

    # Verify borderline-skill wrapped cleanly <= 24,000 bytes with shifted link & exact byte header
    b_stub = pdir / "skills" / "borderline-skill" / "SKILL.md"
    b_full = pdir / "skills" / "borderline-skill" / "references" / "full.md"
    assert b_stub.is_file() and b_full.is_file()
    b_stub_bytes = b_stub.read_bytes()
    b_full_text = b_full.read_text(encoding="utf-8")
    b_full_bytes = len(b_full_text.encode("utf-8"))
    assert len(b_stub_bytes) <= MAX_SKILL_BODY_BYTES
    assert f"> **Full instructions ({b_full_bytes:,} bytes)**:" in b_stub_bytes.decode("utf-8")
    assert "../../pact-orchestrate/references/full.md#agent-stall-detection" in b_full_text

    # Manifest updated cleanly with newly wrapped borderline-skill
    mf = json.loads((pdir / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert "borderline-skill" in mf["wrappedSkillNames"]
    assert "borderline-skill" in mf["wrappedVendoredSkillNames"]
    assert "references/full.md" in mf["ownedSkillFiles"]["borderline-skill"]

    # Fixed-point convergence: caller-skill retargeted BOTH links into newly wrapped borderline-skill
    caller_text = (pdir / "skills" / "caller-skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "../borderline-skill/references/full.md#borderline-target" in caller_text
    assert (
        "../borderline-skill/references/full.md#heading-after-inline-triple-backticks"
        in caller_text
    )
    # NIT-R44-01 (Y23): stub-existing #overview, inline code, and both fence styles preserved untouched
    assert "[ov](../pact-orchestrate/SKILL.md#overview)" in caller_text
    assert "`[ic](../pact-orchestrate/SKILL.md#agent-stall-detection)`" in caller_text
    assert "[fenced-bt](../pact-orchestrate/SKILL.md#agent-stall-detection)" in caller_text
    assert "[fenced-tilde](../pact-orchestrate/SKILL.md#agent-stall-detection)" in caller_text

    # NIT-R44-01 (Y23): collision skill used references/full-skill.md and retargeted cleanly
    extra_text = (pdir / "skills" / "caller-skill" / "references" / "extra.md").read_text(
        encoding="utf-8"
    )
    assert "../../collision-big-skill/references/full-skill.md#deep-collision-anchor" in extra_text

    # 3) R44-C-S1 (b): max-size wrapped stub whose references/full.md crosses the 99,995 -> 100,005
    #    digit/comma boundary stays strictly <= MAX_SKILL_BODY_BYTES with exact (100,005 bytes) header!
    boundary_root = tmp_path / "r44-s1-digit-boundary"
    (boundary_root / "skills" / "target-split" / "references").mkdir(parents=True)
    (boundary_root / "skills" / "target-split" / "SKILL.md").write_text(
        "---\nname: target-split\ndescription: Target\n---\n\n# Target Split\n\n## Overview\n\nStub.\n",
        encoding="utf-8",
    )
    (boundary_root / "skills" / "target-split" / "references" / "full.md").write_text(
        "# Target Split\n\n## Target Section\n\nDetails.\n",
        encoding="utf-8",
    )

    (boundary_root / "skills" / "max-stub" / "references").mkdir(parents=True)
    full_prefix = "# Max Stub\n\nSee [t](../../target-split/SKILL.md#target-section).\n\n"
    full_target_bytes = 99_995
    full_pad = full_target_bytes - len(full_prefix.encode("utf-8")) - 1
    full_initial = full_prefix + ("z" * full_pad) + "\n"
    assert len(full_initial.encode("utf-8")) == 99_995
    max_full_path = boundary_root / "skills" / "max-stub" / "references" / "full.md"
    max_full_path.write_text(full_initial, encoding="utf-8")

    # Craft a wrapped stub at exact 24,000 bytes (so adding 1 char from "99,995" -> "100,005" would
    # exceed MAX_SKILL_BODY_BYTES without re-rendering via header_only_parts!).
    base_stub = _render_wrapped_skill_md(
        name="max-stub",
        description="A",
        full_body=full_initial,
        full_ref_rel="references/full.md",
        full_ref_bytes=99_995,
    )
    extra_desc_needed = MAX_SKILL_BODY_BYTES - len(base_stub.encode("utf-8"))
    exact_desc = "A" + ("d" * extra_desc_needed)
    exact_24k_stub = _render_wrapped_skill_md(
        name="max-stub",
        description=exact_desc,
        full_body=full_initial,
        full_ref_rel="references/full.md",
        full_ref_bytes=99_995,
    )
    assert len(exact_24k_stub.encode("utf-8")) == MAX_SKILL_BODY_BYTES
    assert "> **Full instructions (99,995 bytes)**:" in exact_24k_stub
    max_stub_path = boundary_root / "skills" / "max-stub" / "SKILL.md"
    max_stub_path.write_text(exact_24k_stub, encoding="utf-8")

    _retarget_split_skill_anchors(
        boundary_root,
        wrapped_skill_refs={
            "target-split": "references/full.md",
            "max-stub": "references/full.md",
        },
        owned_md_files=[max_full_path, max_stub_path],
        owned_skill_names={"target-split", "max-stub"},
        command_skill_names={"max-stub"},
    )
    updated_max_full = max_full_path.read_text(encoding="utf-8")
    assert "../../target-split/references/full.md#target-section" in updated_max_full
    expected_new_bytes = len(updated_max_full.encode("utf-8"))
    assert expected_new_bytes == 100_005
    updated_max_stub = max_stub_path.read_text(encoding="utf-8")
    assert len(updated_max_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert f"> **Full instructions ({expected_new_bytes:,} bytes)**:" in updated_max_stub

    # 4) COLD-R91-S2: CRLF-ended wrapped vendored skill whose references/full.md gets Step 8c
    #    anchor-retargeted refreshes SKILL.md `> **Full instructions (N bytes)**:` to exact disk st_size.
    crlf_plugin = tmp_path / "cold91-s2-crlf-plugin"
    shutil.copytree(source, crlf_plugin, symlinks=True)
    crlf_skill_dir = crlf_plugin / "skills" / "crlf-wrapped-skill"
    crlf_skill_dir.mkdir(parents=True)
    crlf_lines = [
        "---",
        "name: crlf-wrapped-skill",
        "description: CRLF wrapped vendored skill with Step 8c retargeted anchor",
        "---",
        "",
        "# CRLF Wrapped Skill",
        "",
        "See [stall](../pact-orchestrate/SKILL.md#agent-stall-detection).",
        "",
        "## Details",
        "",
    ] + [f"Line {i:04d}: " + ("x" * 60) for i in range(420)]
    crlf_raw = ("\r\n".join(crlf_lines) + "\r\n").encode("utf-8")
    assert len(crlf_raw) > MAX_SKILL_BODY_BYTES
    (crlf_skill_dir / "SKILL.md").write_bytes(crlf_raw)

    crlf_home = tmp_path / "agy-cold91-s2"
    crlf_res = install_antigravity(
        crlf_plugin,
        scope="global",
        antigravity_home=crlf_home,
        include_skills=True,
        include_mcp=False,
    )
    crlf_full_path = crlf_res.plugin_dir / "skills" / "crlf-wrapped-skill" / "references" / "full.md"
    crlf_stub_path = crlf_res.plugin_dir / "skills" / "crlf-wrapped-skill" / "SKILL.md"
    assert crlf_full_path.is_file()
    crlf_full_text = crlf_full_path.read_text(encoding="utf-8")
    assert "../../pact-orchestrate/references/full.md#agent-stall-detection" in crlf_full_text
    crlf_actual_size = crlf_full_path.stat().st_size
    crlf_stub_text = crlf_stub_path.read_text(encoding="utf-8")
    assert len(crlf_stub_text.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert f"> **Full instructions ({crlf_actual_size:,} bytes)**:" in crlf_stub_text

    # 5) COLD-R91-N1: Borderline workspace command skill with ${PACT_PLUGIN_ROOT} and a sibling
    #    anchor link that crosses MAX_SKILL_BODY_BYTES during Step 8c wraps cleanly with
    #    `Portable workspace note` appearing EXACTLY ONCE in SKILL.md and 0 times in references/full.md.
    from pact_harness.install.antigravity import _render_command_skill_md

    n1_plugin = tmp_path / "cold91-n1-ws-plugin"
    shutil.copytree(source, n1_plugin, symlinks=True)
    n1_cmd_prefix = (
        "# Borderline Portable Command\n\n"
        'Run `"${PACT_PLUGIN_ROOT}/scripts/tool.py"` and see '
        "[stall](orchestrate.md#agent-stall-detection).\n\n"
        "## Details\n\n"
    )
    # Probe rendered size with inline portable workspace note (after sibling link rewrite to
    # `../pact-orchestrate/SKILL.md#agent-stall-detection`), then pad to 23,995 bytes so Step 8c's
    # +10-byte retarget (`SKILL.md` -> `references/full.md`) pushes it to 24,005 > 24,000 bytes.
    n1_probe_body = n1_cmd_prefix.replace(
        "orchestrate.md#agent-stall-detection",
        "../pact-orchestrate/SKILL.md#agent-stall-detection",
    )
    n1_probe_md, n1_probe_full = _render_command_skill_md(
        Command(
            name="pact-borderline-portable",
            description="Borderline portable workspace command",
            argument_hint="",
            body=n1_probe_body,
            source="borderline-portable.md",
        ),
        portable_plugin_root_note=True,
    )
    assert n1_probe_full is None
    n1_pad = (MAX_SKILL_BODY_BYTES - 5) - len(n1_probe_md.encode("utf-8"))
    assert n1_pad > 0
    (n1_plugin / "commands" / "borderline-portable.md").write_text(
        "---\ndescription: Borderline portable workspace command\n---\n\n"
        + n1_cmd_prefix
        + ("p" * n1_pad)
        + "\n",
        encoding="utf-8",
    )

    n1_ws = tmp_path / "ws-cold91-n1"
    n1_ws.mkdir()
    n1_res = install_antigravity(
        n1_plugin,
        scope="workspace",
        target=n1_ws,
        include_skills=True,
        include_mcp=False,
    )
    n1_skill_dir = n1_res.plugin_dir / "skills" / "pact-borderline-portable"
    n1_full_path = n1_skill_dir / "references" / "full.md"
    n1_stub_path = n1_skill_dir / "SKILL.md"
    assert n1_full_path.is_file(), "expected Step 8c to wrap borderline portable command"
    n1_stub_text = n1_stub_path.read_text(encoding="utf-8")
    n1_full_text = n1_full_path.read_text(encoding="utf-8")
    assert len(n1_stub_text.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert n1_stub_text.count("Portable workspace note") == 1, n1_stub_text
    assert n1_full_text.count("Portable workspace note") == 0
    assert "${PACT_PLUGIN_ROOT}/scripts/tool.py" in n1_full_text
    assert "../../pact-orchestrate/references/full.md#agent-stall-detection" in n1_full_text
    assert f"> **Full instructions ({n1_full_path.stat().st_size:,} bytes)**:" in n1_stub_text


def test_r45_c_s3_n2_rerender_wrapped_stub_no_depth3_links_and_outline_commonmark_fence(
    tmp_path: Path,
) -> None:
    """R45-C-S3 / R45-S2 / R45-C-N2: _rerender_wrapped_stub() never leaks depth-3 links from references/full*.md into depth-2 SKILL.md, and _extract_skill_outline() follows CommonMark §4.5 fences."""
    import shutil
    from pact_harness.install.antigravity import (
        _extract_skill_outline,
        _render_wrapped_skill_md,
        _retarget_split_skill_anchors,
    )

    source = pin_plugin_root()

    # 1) R45-C-S3 / R45-S2 (a): End-to-end install_antigravity() where a wrapped vendored skill
    #    has references/guide.md + split-skill link in its overview AND an initial stub right at
    #    23,995 bytes so Step 8c overview retargeting (+10 bytes -> 24,005 > 24,000) triggers
    #    _rerender_wrapped_stub(). Depth-3 shifted links (guide.md, ../../pact-orchestrate/...)
    #    MUST NOT leak into depth-2 skills/link-leak-skill/SKILL.md!
    synth = tmp_path / "r45-s3-synth-plugin"
    shutil.copytree(source, synth, symlinks=True)

    leak_dir = synth / "skills" / "link-leak-skill"
    (leak_dir / "references").mkdir(parents=True)
    (leak_dir / "references" / "guide.md").write_text("# Companion Guide\n", encoding="utf-8")

    leak_body_prefix = (
        "# Link Leak Skill ([guide](references/guide.md))\n\n"
        "See [guide](references/guide.md) and "
        "[stall](../pact-orchestrate/SKILL.md#agent-stall-detection).\n\n"
        "## Details\n\n"
    )
    leak_body = leak_body_prefix + ("content " * 3200) + "\n"
    assert len(leak_body.encode("utf-8")) > MAX_SKILL_BODY_BYTES

    # Compute shifted full.md byte count to size description so initial wrapped SKILL.md is 23,995 bytes
    from pact_harness.install.antigravity import _shift_wrapped_skill_links

    probe_full_prefix = "---\nname: link-leak-skill\ndescription: D\n---\n\n" + leak_body
    # Probe stub size with a placeholder description, then pad description so rendered stub == 23,995 bytes
    shifted_probe_len = len(_shift_wrapped_skill_links(probe_full_prefix).encode("utf-8"))
    probe_stub = _render_wrapped_skill_md(
        name="link-leak-skill",
        description="D",
        full_body=leak_body,
        full_ref_rel="references/full.md",
        full_ref_bytes=shifted_probe_len,
    )
    # Account for full_ref_bytes digit length stability (both ~26k-45k -> 6 chars with comma, e.g. 46,000)
    desc_pad = (MAX_SKILL_BODY_BYTES - 5) - len(probe_stub.encode("utf-8"))
    assert desc_pad > 0
    tuned_desc = "D" + ("x" * desc_pad)
    full_skill_src = f"---\nname: link-leak-skill\ndescription: {tuned_desc}\n---\n\n{leak_body}"
    actual_shifted_bytes = len(_shift_wrapped_skill_links(full_skill_src).encode("utf-8"))
    tuned_stub = _render_wrapped_skill_md(
        name="link-leak-skill",
        description=tuned_desc,
        full_body=leak_body,
        full_ref_rel="references/full.md",
        full_ref_bytes=actual_shifted_bytes,
    )
    assert MAX_SKILL_BODY_BYTES - 8 <= len(tuned_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "../pact-orchestrate/SKILL.md#agent-stall-detection" in tuned_stub
    (leak_dir / "SKILL.md").write_text(full_skill_src, encoding="utf-8")

    agy_home = tmp_path / "agy-r45-s3"
    res = install_antigravity(
        synth,
        scope="global",
        antigravity_home=agy_home,
        include_skills=True,
        include_mcp=False,
    )
    installed_stub_path = res.plugin_dir / "skills" / "link-leak-skill" / "SKILL.md"
    installed_full_path = res.plugin_dir / "skills" / "link-leak-skill" / "references" / "full.md"
    installed_stub = installed_stub_path.read_text(encoding="utf-8")
    installed_full = installed_full_path.read_text(encoding="utf-8")

    assert len(installed_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert (
        f"> **Full instructions ({len(installed_full.encode('utf-8')):,} bytes)**:"
        in installed_stub
    )
    # Zero depth-3 links leaked into depth-2 SKILL.md!
    assert "(guide.md)" not in installed_stub
    assert "(../../pact-orchestrate/" not in installed_stub
    assert "(references/guide.md)" not in installed_stub
    assert "# link-leak-skill" in installed_stub
    # Meanwhile depth-3 references/full.md holds the properly shifted depth-3 links!
    assert "(guide.md)" in installed_full
    assert "(../../pact-orchestrate/references/full.md#agent-stall-detection)" in installed_full

    # 1b) COLD-R109-S2: workspace (--scope workspace) wrapped skills MUST preserve repo-root-relative
    #     .agents/plugins/pact/... links verbatim in references/full.md across BOTH:
    #     - Path A: wrapped vendored skill (>24 KB)
    #     - Path B: Step 8c late-wrapped command skill (initially <=24 KB, crosses 24 KB after anchor retarget)
    ws_s2_synth = tmp_path / "cold-r109-s2-synth-plugin"
    shutil.copytree(source, ws_s2_synth, symlinks=True)

    # Path A: >24 KB vendored skill with {plugin_root}/hooks and ${CLAUDE_SKILL_DIR} Markdown links
    ws_vend_dir = ws_s2_synth / "skills" / "ws-wrapped-vend"
    (ws_vend_dir / "scripts").mkdir(parents=True)
    (ws_vend_dir / "scripts" / "run.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    ws_vend_body = (
        "# WS Wrapped Vendored\n\n"
        "See [hook helper]({plugin_root}/hooks/pin_caps.py) and "
        "[skill runner](${CLAUDE_SKILL_DIR}/scripts/run.py).\n\n"
        + ("vendored-payload " * 2000)
        + "\n"
    )
    assert len(ws_vend_body.encode("utf-8")) > MAX_SKILL_BODY_BYTES
    (ws_vend_dir / "SKILL.md").write_text(
        "---\nname: ws-wrapped-vend\ndescription: Workspace wrapped vendored test\n---\n\n"
        + ws_vend_body,
        encoding="utf-8",
    )

    # Path B: command skill initially <= 24,000 bytes that crosses MAX_SKILL_BODY_BYTES during
    # Step 8c anchor retargeting (../pact-orchestrate/SKILL.md#agent-stall-detection ->
    # ../pact-orchestrate/references/full.md#agent-stall-detection adds +10 bytes), triggering
    # _wrap_newly_oversized_skill -> _shift_wrapped_skill_links(..., include_inline_code=True).
    ws_cmd_prefix = (
        "See [hook helper]({plugin_root}/hooks/pin_caps.py), "
        "`[inline hook]({plugin_root}/hooks/pin_caps.py)`, and "
        "[stall](orchestrate.md#agent-stall-detection).\n\n"
    )
    ws_cmd_probe = Command(
        name="pact-ws-late",
        description="Workspace late-wrapped command test",
        argument_hint="",
        body=(
            "See [hook helper](.agents/plugins/pact/hooks/pin_caps.py), "
            "`[inline hook](.agents/plugins/pact/hooks/pin_caps.py)`, and "
            "[stall](../pact-orchestrate/SKILL.md#agent-stall-detection).\n\n"
        ),
        source=ws_s2_synth / "commands" / "ws-late.md",
    )
    from pact_harness.install.antigravity import _render_command_skill_md

    ws_cmd_base_rendered, ws_cmd_base_full = _render_command_skill_md(ws_cmd_probe)
    assert ws_cmd_base_full is None
    ws_cmd_pad = (MAX_SKILL_BODY_BYTES - 4) - len(ws_cmd_base_rendered.encode("utf-8"))
    assert ws_cmd_pad > 0
    (ws_s2_synth / "commands" / "ws-late.md").write_text(
        "---\ndescription: Workspace late-wrapped command test\n---\n\n"
        + ws_cmd_prefix
        + ("z" * ws_cmd_pad)
        + "\n",
        encoding="utf-8",
    )

    ws_s2_target = tmp_path / "cold-r109-s2-ws"
    ws_s2_target.mkdir()
    ws_s2_res = install_antigravity(
        ws_s2_synth,
        scope="workspace",
        target=ws_s2_target,
        include_skills=True,
        include_mcp=False,
    )
    # Path A verification
    ws_vend_full = (
        ws_s2_res.plugin_dir / "skills" / "ws-wrapped-vend" / "references" / "full.md"
    ).read_text(encoding="utf-8")
    assert "[hook helper](.agents/plugins/pact/hooks/pin_caps.py)" in ws_vend_full
    assert (
        "[skill runner](.agents/plugins/pact/skills/ws-wrapped-vend/scripts/run.py)"
        in ws_vend_full
    )
    assert "../.agents/plugins/pact" not in ws_vend_full

    # Path B verification (confirmed late-wrapped during Step 8c)
    ws_cmd_full_path = (
        ws_s2_res.plugin_dir / "skills" / "pact-ws-late" / "references" / "full.md"
    )
    assert ws_cmd_full_path.is_file(), "expected Step 8c late-wrapping of pact-ws-late"
    ws_cmd_full = ws_cmd_full_path.read_text(encoding="utf-8")
    assert "[hook helper](.agents/plugins/pact/hooks/pin_caps.py)" in ws_cmd_full
    assert "`[inline hook](.agents/plugins/pact/hooks/pin_caps.py)`" in ws_cmd_full
    assert (
        "[stall](../../pact-orchestrate/references/full.md#agent-stall-detection)"
        in ws_cmd_full
    )
    assert "../.agents/plugins/pact" not in ws_cmd_full

    # 2) R45-C-S3 / R45-S2 (b): digit-boundary 99,995 -> 100,005 refresh with depth-3 links in
    #    BOTH title AND overview of references/full.md must NOT leak any depth-3 link into SKILL.md!
    broot = tmp_path / "r45-s3-digit-boundary"
    (broot / "skills" / "target-split" / "references").mkdir(parents=True)
    (broot / "skills" / "target-split" / "SKILL.md").write_text(
        "---\nname: target-split\ndescription: Target\n---\n\n# Target Split\n\n## Overview\n\nStub.\n",
        encoding="utf-8",
    )
    (broot / "skills" / "target-split" / "references" / "full.md").write_text(
        "# Target Split\n\n## Target Section\n\nDetails.\n",
        encoding="utf-8",
    )
    (broot / "skills" / "max-leak" / "references").mkdir(parents=True)
    shifted_full_prefix = (
        "# Shifted Title ([guide](guide.md))\n\n"
        "See [guide](guide.md) and [t](../../target-split/SKILL.md#target-section).\n\n"
    )
    full_99995 = shifted_full_prefix + ("q" * (99_995 - len(shifted_full_prefix.encode("utf-8")) - 1)) + "\n"
    assert len(full_99995.encode("utf-8")) == 99_995
    b_full = broot / "skills" / "max-leak" / "references" / "full.md"
    b_full.write_text(full_99995, encoding="utf-8")

    # Initial depth-2 stub right at 24,000 bytes
    d2_body = "# Max Leak\n\nOverview text.\n"
    base_d2 = _render_wrapped_skill_md(
        name="max-leak",
        description="A",
        full_body=d2_body,
        full_ref_rel="references/full.md",
        full_ref_bytes=99_995,
    )
    exact_d2_desc = "A" + ("e" * (MAX_SKILL_BODY_BYTES - len(base_d2.encode("utf-8"))))
    exact_d2_stub = _render_wrapped_skill_md(
        name="max-leak",
        description=exact_d2_desc,
        full_body=d2_body,
        full_ref_rel="references/full.md",
        full_ref_bytes=99_995,
    )
    assert len(exact_d2_stub.encode("utf-8")) == MAX_SKILL_BODY_BYTES
    b_stub = broot / "skills" / "max-leak" / "SKILL.md"
    b_stub.write_text(exact_d2_stub, encoding="utf-8")

    _retarget_split_skill_anchors(
        broot,
        wrapped_skill_refs={
            "target-split": "references/full.md",
            "max-leak": "references/full.md",
        },
        owned_md_files=[b_full, b_stub],
        owned_skill_names={"target-split", "max-leak"},
        command_skill_names={"max-leak"},
    )
    rerendered_stub = b_stub.read_text(encoding="utf-8")
    assert len(rerendered_stub.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    assert "> **Full instructions (100,005 bytes)**:" in rerendered_stub
    assert "(guide.md)" not in rerendered_stub
    assert "../../target-split/" not in rerendered_stub
    assert "# max-leak" in rerendered_stub

    # 3) R45-C-N2: _extract_skill_outline() handles inline triple-backtick spans and ~~~ fences
    outline_doc = (
        "# Outline Title\n\n"
        "```foo``` inline span stays in overview.\n\n"
        "~~~\n"
        "# Fake Fenced Title\n"
        "## Fake Fenced Heading\n"
        "~~~\n\n"
        "## Section One\n\n"
        "   ```python\n"
        "## Fake Indented Backtick Heading\n"
        "   ```\n\n"
        "## Section Two\n"
    )
    title, excerpt, headings = _extract_skill_outline(outline_doc)
    assert title == "# Outline Title"
    assert "```foo``` inline span stays in overview." in excerpt
    assert headings == ["Section One", "Section Two"]

    # 4) R54-C-S2: list-/blockquote-indented fences (CommonMark §5.1/§5.2) and >=4-space/tab
    #    indented `# ` comments (CommonMark §4.2) must never leak as H1/H2 titles or headings.
    indented_fence_doc = (
        "1. Numbered step with list-indented code fence:\n"
        "     ```python\n"
        "            # Ignorance-dependent dispatch: must not become H1\n"
        "     ## Fake List-Fenced Heading\n"
        "     ```\n\n"
        "> Quoted block with fence:\n"
        "> ```bash\n"
        "> # Fake Quoted Title\n"
        "> ## Fake Quoted Heading\n"
        "> ```\n\n"
        "    # Four-Space Indented Code Comment\n"
        "\t# Tab Indented Code Comment\n"
        "    ## Four-Space Indented Subheading\n\n"
        "   # Real Three-Space ATX Title\n\n"
        "## Real Section Heading\n"
    )
    ind_title, ind_excerpt, ind_headings = _extract_skill_outline(indented_fence_doc)
    assert ind_title == "# Real Three-Space ATX Title"
    assert ind_headings == ["Real Section Heading"]
    assert "```python" not in ind_excerpt and "Ignorance-dependent dispatch" not in ind_excerpt

    # Real installed vendored PACT v4.9.9 wrapped command skills emit clean titles (never
    # the 12-space `# Ignorance-dependent dispatch:` code comment) across every wrapped skill.
    for expected_skill in ("pact-compact", "pact-peer-review"):
        wrapped_md = (res.plugin_dir / "skills" / expected_skill / "SKILL.md").read_text(
            encoding="utf-8"
        )
        assert len(wrapped_md.encode("utf-8")) <= MAX_SKILL_BODY_BYTES
        wrapped_body = wrapped_md.split("---\n", 2)[2]
        h1_lines = [line for line in wrapped_body.splitlines() if line.startswith("# ")]
        assert h1_lines and h1_lines[0] == f"# {expected_skill}", (expected_skill, h1_lines)
    for full_ref in sorted((res.plugin_dir / "skills").glob("*/references/full*.md")):
        skill_stub = (full_ref.parent.parent / "SKILL.md").read_text(encoding="utf-8")
        assert "Ignorance-dependent dispatch" not in skill_stub, full_ref.parent.parent.name
        assert "WITHHELD:" not in skill_stub, full_ref.parent.parent.name


def _write_preserved_warm_socket_cfg(
    config_path: Path,
    base_cfg: dict[str, object],
    ws_path: Path,
    *,
    state_root: Path | None = None,
    warm_worker: bool | None = None,
) -> None:
    """Write a preserved pact-config.json with warmSocket and optional stateRoot/warmWorker."""
    cfg = dict(base_cfg)
    cfg["warmSocket"] = str(ws_path)
    if state_root is not None:
        cfg["stateRoot"] = str(state_root)
    else:
        cfg.pop("stateRoot", None)
    if warm_worker is not None:
        cfg["warmWorker"] = warm_worker
    else:
        cfg.pop("warmWorker", None)
    config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def _short_unix_socket_tmpdir_base() -> str | None:
    """Keep AF_UNIX socket test directories under the OS sun_path length limit."""
    import tempfile

    return (
        "/tmp"
        if len(tempfile.gettempdir()) > 40 and Path("/tmp").is_dir() and os.access("/tmp", os.W_OK)
        else None
    )


def test_r46_c_s1_n1_n3_absolute_warm_socket_plugin_root_command_wrap_and_rules_orchestrator_count(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R46-C-S1 / R46-C-N1 / R46-C-N3: enforce absolute warmSocket in installer, prevent orphaned command full-skill.md, and compute rules orchestrator_count and coverage counts dynamically."""
    from pact_harness.install.antigravity import (
        _compute_coverage_counts,
        _remove_owned_command_skill,
        _render_rules_md,
        _retarget_split_skill_anchors,
    )

    source = pin_plugin_root()
    fake_home = tmp_path / "r46-home"
    (fake_home / "real-sub").mkdir(parents=True, mode=0o700)
    (fake_home / "real-sub").chmod(0o700)
    monkeypatch.setenv("HOME", str(fake_home))

    work_dir = tmp_path / "r46-cwd"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    # 1) R46-C-S1 (Installer): preserved relative warmSocket fails preflight & reinstall,
    #    while ~/... under absolute HOME expands and persists cleanly.
    agy_home = tmp_path / "r46-agy"
    installed = install_antigravity(source, antigravity_home=agy_home)
    cfg = json.loads(installed.config_path.read_text(encoding="utf-8"))
    for rel_ws in ("worker.sock", "sub/worker.sock"):
        cfg["warmSocket"] = rel_ws
        installed.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
            preflight_install_destination(scope="global", antigravity_home=agy_home)
        with pytest.raises(AntigravityInstallError, match="must be an absolute path"):
            install_antigravity(source, antigravity_home=agy_home)

    cfg["warmSocket"] = "~/real-sub/custom.sock"
    installed.config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    preflight_install_destination(scope="global", antigravity_home=agy_home)
    reinstalled = install_antigravity(source, antigravity_home=agy_home)
    assert reinstalled.warm_socket == fake_home / "real-sub" / "custom.sock"
    persisted_cfg = json.loads(reinstalled.config_path.read_text(encoding="utf-8"))
    assert persisted_cfg["warmSocket"] == str(fake_home / "real-sub" / "custom.sock")

    # 3) R46-C-N1: Owned command skill wrapping fails closed on pre-existing symlink/dir at
    #    references/full.md (or symlinked references/) with ZERO orphaned references/full-skill.md,
    #    and clean wrap writes references/full.md + removes cleanly with zero orphans.
    def _build_borderline_cmd_tree(root: Path) -> tuple[Path, Path]:
        (root / "skills" / "target-split" / "references").mkdir(parents=True)
        (root / "skills" / "target-split" / "SKILL.md").write_text(
            "---\nname: target-split\ndescription: Target\n---\n\n# Target\n\nStub.\n",
            encoding="utf-8",
        )
        (root / "skills" / "target-split" / "references" / "full.md").write_text(
            "# Target\n\n## Long Anchor Target\n\nDetails.\n",
            encoding="utf-8",
        )
        cmd_dir = root / "skills" / "cmd-border"
        cmd_dir.mkdir(parents=True)
        prefix = (
            "---\nname: cmd-border\ndescription: Borderline command\n---\n\n"
            "# Command Border\n\nSee [anchor](../target-split/SKILL.md#long-anchor-target).\n\n"
        )
        pad_len = MAX_SKILL_BODY_BYTES - len(prefix.encode("utf-8")) - 2
        cmd_skill_md = cmd_dir / "SKILL.md"
        cmd_skill_md.write_text(prefix + ("a" * pad_len) + "\n", encoding="utf-8")
        assert len(cmd_skill_md.read_text(encoding="utf-8").encode("utf-8")) == MAX_SKILL_BODY_BYTES - 1
        return cmd_dir, cmd_skill_md

    # Case A: symlink at references/full.md
    sym_root = tmp_path / "r46-n1-sym-full"
    cmd_dir_sym, cmd_md_sym = _build_borderline_cmd_tree(sym_root)
    (cmd_dir_sym / "references").mkdir()
    outside_target = tmp_path / "r46-n1-outside.md"
    outside_target.write_text("outside\n", encoding="utf-8")
    (cmd_dir_sym / "references" / "full.md").symlink_to(outside_target)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        _retarget_split_skill_anchors(
            sym_root,
            wrapped_skill_refs={"target-split": "references/full.md"},
            owned_md_files=[cmd_md_sym],
            owned_skill_names={"target-split", "cmd-border"},
            command_skill_names={"cmd-border"},
        )
    assert not (cmd_dir_sym / "references" / "full-skill.md").exists()

    # Case B: directory at references/full.md
    dir_root = tmp_path / "r46-n1-dir-full"
    cmd_dir_dir, cmd_md_dir = _build_borderline_cmd_tree(dir_root)
    (cmd_dir_dir / "references" / "full.md").mkdir(parents=True)
    with pytest.raises(AntigravityInstallError, match="directory"):
        _retarget_split_skill_anchors(
            dir_root,
            wrapped_skill_refs={"target-split": "references/full.md"},
            owned_md_files=[cmd_md_dir],
            owned_skill_names={"target-split", "cmd-border"},
            command_skill_names={"cmd-border"},
        )
    assert not (cmd_dir_dir / "references" / "full-skill.md").exists()

    # Case C: symlink at references/ directory itself
    refs_sym_root = tmp_path / "r46-n1-refs-sym"
    cmd_dir_rs, cmd_md_rs = _build_borderline_cmd_tree(refs_sym_root)
    refs_target_dir = tmp_path / "r46-n1-real-dir"
    refs_target_dir.mkdir()
    (cmd_dir_rs / "references").symlink_to(refs_target_dir, target_is_directory=True)
    with pytest.raises(AntigravityInstallError, match="symlink"):
        _retarget_split_skill_anchors(
            refs_sym_root,
            wrapped_skill_refs={"target-split": "references/full.md"},
            owned_md_files=[cmd_md_rs],
            owned_skill_names={"target-split", "cmd-border"},
            command_skill_names={"cmd-border"},
        )
    assert not (refs_target_dir / "full-skill.md").exists()

    # Case D: clean wrap writes strictly references/full.md and removes with zero orphans
    clean_root = tmp_path / "r46-n1-clean"
    cmd_dir_ok, cmd_md_ok = _build_borderline_cmd_tree(clean_root)
    wrapped_cmds: list[str] = []
    _retarget_split_skill_anchors(
        clean_root,
        wrapped_skill_refs={"target-split": "references/full.md"},
        owned_md_files=[cmd_md_ok],
        owned_skill_names={"target-split", "cmd-border"},
        command_skill_names={"cmd-border"},
        wrapped_command_skills=wrapped_cmds,
    )
    assert wrapped_cmds == ["cmd-border"]
    assert (cmd_dir_ok / "references" / "full.md").is_file()
    assert not (cmd_dir_ok / "references" / "full-skill.md").exists()
    assert len(cmd_md_ok.read_text(encoding="utf-8").encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    cleanup_notes: list[str] = []
    assert _remove_owned_command_skill(cmd_dir_ok, cleanup_notes) is True
    assert not cmd_dir_ok.exists()
    assert cleanup_notes == []

    # 4) R46-C-N3 / R49-C-N3 / R50-C-N3 / NIT-R50-02: _render_rules_md computes orchestrator_count & singular/plural dynamically
    for a_cnt, s_cnt, c_cnt, v_cnt, expected_phrase, expected_step3 in (
        (
            13,
            12,
            12,
            20,
            "13 agents (1 orchestrator + 12 specialists), 32 skills, bundled",
            "3. Delegate implementation to the 12 specialist subagents\n",
        ),
        (
            5,
            5,
            12,
            20,
            "5 agents (0 orchestrators + 5 specialists), 32 skills, bundled",
            "3. Delegate implementation to the 5 specialist subagents\n",
        ),
        (
            5,
            3,
            12,
            20,
            "5 agents (2 orchestrators + 3 specialists), 32 skills, bundled",
            "3. Delegate implementation to the 3 specialist subagents\n",
        ),
        (
            2,
            1,
            1,
            0,
            "2 agents (1 orchestrator + 1 specialist), 1 skill, bundled",
            "3. Delegate implementation to the 1 specialist subagent\n",
        ),
        (
            1,
            0,
            0,
            1,
            "1 agent (1 orchestrator + 0 specialists), 1 skill, bundled",
            "3. Delegate implementation to the 0 specialist subagents\n",
        ),
        (
            1,
            0,
            0,
            0,
            "1 agent (1 orchestrator + 0 specialists), 0 skills, bundled",
            "3. Delegate implementation to the 0 specialist subagents\n",
        ),
    ):
        rendered = _render_rules_md(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            include_mcp=True,
            coverage_counts=(21, 8, 29, 25, 10, 35),
            agent_count=a_cnt,
            specialist_count=s_cnt,
            command_count=c_cnt,
            vendored_skill_count=v_cnt,
            workflow_commands=("pact-bootstrap", "pact-orchestrate"),
        )
        assert expected_phrase in rendered, (a_cnt, s_cnt, c_cnt, v_cnt, rendered)
        assert expected_step3 in rendered, (a_cnt, s_cnt, rendered)
        assert len(rendered.encode("utf-8")) <= MAX_RULE_BYTES
        if c_cnt == 1 and v_cnt == 0:
            assert "remaining 1 compiled PACT workflow as slash commands" in rendered
            assert "1 bundled skill (0 copied vendored + 1 compiled command)" in rendered
    singular_cov = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=True,
        coverage_counts=(1, 1, 1, 1, 0, 1, 1),
        agent_count=2,
        specialist_count=1,
        command_count=0,
        vendored_skill_count=1,
        workflow_commands=(),
    )
    assert (
        "(static capability applicability: 1 run / 1 disable across 1 vendored hook module; "
        "1 distinct runtime-reachable module across 1 of 1 registration, 0 declared unsupported)"
    ) in singular_cov
    assert "1 bundled skill (1 copied vendored + 0 compiled commands)" in singular_cov
    # COLD-R105-N1: _compute_coverage_counts returns 7-tuple (21 run / 8 disable / 29 modules /
    # 25 reachable regs / 10 unsupported regs / 35 total regs / 20 distinct reachable modules),
    # and _render_rules_md accepts both 7-tuple and backward-compatible 6-tuple forms.
    live_cov = _compute_coverage_counts(pin_plugin_root())
    assert live_cov == (21, 8, 29, 25, 10, 35, 20), live_cov
    live_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=True,
        coverage_counts=live_cov,
    )
    assert (
        "(static capability applicability: 21 run / 8 disable across 29 vendored hook modules; "
        "20 distinct runtime-reachable modules across 25 of 35 registrations, 10 declared unsupported)"
    ) in live_rules
    assert len(live_rules.encode("utf-8")) <= MAX_RULE_BYTES
    legacy_six_rules = _render_rules_md(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        include_mcp=True,
        coverage_counts=(21, 8, 29, 25, 10, 35),
    )
    assert (
        "(static capability applicability: 21 run / 8 disable across 29 vendored hook modules; "
        "25 of 35 registrations reachable, 10 declared unsupported)"
    ) in legacy_six_rules
    assert len(legacy_six_rules.encode("utf-8")) <= MAX_RULE_BYTES


def test_r46_c_s1_preserved_warm_socket_fs_and_env_runtime_parity(
    tmp_path: Path,
) -> None:
    """COLD-R107-S1 / R108-SEC-M3 / COLD-R108-S1 / R108-TEST-B1 / COLD-R110-N4: preserved warmSocket preflight & reinstall 1:1 parity with runtime _validate_warm_socket for filesystem/mode/env/state_root checks, positive contrasts, and reset=True."""
    import contextlib as _contextlib
    import socket as _socket
    import tempfile as _tempfile
    from unittest import mock as _mock

    source = pin_plugin_root()
    s1_agy_home = tmp_path / "r107-s1-agy"
    s1_installed = install_antigravity(
        source, antigravity_home=s1_agy_home, include_skills=False, include_mcp=False
    )
    s1_base_cfg = json.loads(s1_installed.config_path.read_text(encoding="utf-8"))

    def _write_s1_ws(
        ws_path: Path,
        *,
        state_root: Path | None = None,
        warm_worker: bool | None = None,
    ) -> None:
        _write_preserved_warm_socket_cfg(
            s1_installed.config_path,
            s1_base_cfg,
            ws_path,
            state_root=state_root,
            warm_worker=warm_worker,
        )

    with (
        _tempfile.TemporaryDirectory(prefix="ag-s1-", dir=_short_unix_socket_tmpdir_base()) as s1_tmp_str,
        _contextlib.ExitStack() as s1_stack,
    ):
        s1_tmp = Path(s1_tmp_str)
        os.chmod(s1_tmp, 0o700)

        # (1) Existing regular file
        s1_priv_dir = s1_tmp / "priv"
        s1_priv_dir.mkdir(mode=0o700)
        s1_priv_dir.chmod(0o700)
        s1_reg = s1_priv_dir / "reg.sock"
        s1_reg.write_text("not a socket\n", encoding="utf-8")

        # (2) Existing FIFO
        s1_fifo = s1_priv_dir / "fifo.sock"
        os.mkfifo(s1_fifo)

        # (3) Existing directory
        s1_dir_leaf = s1_priv_dir / "dir.sock"
        s1_dir_leaf.mkdir(mode=0o700)

        # (4) ENOTDIR: file_as_parent/worker.sock
        s1_file_parent = s1_tmp / "file_as_parent"
        s1_file_parent.write_text("file\n", encoding="utf-8")
        s1_enotdir = s1_file_parent / "worker.sock"

        # (5) 0o755, 0o750 (group-only), 0o705 (other-only) non-pact-harness parents
        s1_custom_755 = s1_tmp / "custom755"
        s1_custom_755.mkdir(mode=0o755)
        s1_custom_755.chmod(0o755)
        s1_custom_750 = s1_tmp / "custom750"
        s1_custom_750.mkdir(mode=0o750)
        s1_custom_750.chmod(0o750)
        s1_custom_705 = s1_tmp / "custom705"
        s1_custom_705.mkdir(mode=0o705)
        s1_custom_705.chmod(0o705)

        # (6) 0o777, 0o775 (group-write), 0o757 (world-write) pact-harness parents
        s1_ph_777 = s1_tmp / "badph" / "pact-harness"
        s1_ph_777.mkdir(parents=True)
        s1_ph_777.chmod(0o777)
        s1_ph_775 = s1_tmp / "badph775" / "pact-harness"
        s1_ph_775.mkdir(parents=True)
        s1_ph_775.chmod(0o775)
        s1_ph_757 = s1_tmp / "badph757" / "pact-harness"
        s1_ph_757.mkdir(parents=True)
        s1_ph_757.chmod(0o757)

        # (7) 0o2700 special-bit parent
        s1_spec_dir = s1_tmp / "specdir"
        s1_spec_dir.mkdir(mode=0o700)
        s1_spec_dir.chmod(0o2700)
        if (stat.S_IMODE(s1_spec_dir.stat().st_mode) & 0o7000) == 0:
            s1_spec_dir.chmod(0o1700)
        assert (stat.S_IMODE(s1_spec_dir.stat().st_mode) & 0o7000) != 0

        # Real AF_UNIX sockets for leaf permission checks and positive contrasts (ExitStack-managed)
        s1_perm_sock = s1_priv_dir / "perm.sock"
        s1_perm_grp_sock = s1_priv_dir / "permgrp.sock"
        s1_perm_oth_sock = s1_priv_dir / "permoth.sock"
        s1_good_sock = s1_priv_dir / "good.sock"
        s1_ph_755 = s1_tmp / "legph" / "pact-harness"
        s1_ph_755.mkdir(parents=True)
        s1_ph_755.chmod(0o755)
        s1_ph_sock = s1_ph_755 / "leg.sock"
        s1_ph_perm_sock = s1_ph_755 / "perm.sock"

        for sp, smode in (
            (s1_perm_sock, 0o644),
            (s1_perm_grp_sock, 0o640),
            (s1_perm_oth_sock, 0o604),
            (s1_good_sock, 0o600),
            (s1_ph_sock, 0o600),
            (s1_ph_perm_sock, 0o644),
        ):
            srv = s1_stack.enter_context(_socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM))
            srv.bind(str(sp))
            os.chmod(sp, smode)

        for bad_ws, bad_pat in (
            (s1_reg, r"preserved warmSocket .*non-socket.*--reset"),
            (s1_fifo, r"preserved warmSocket .*non-socket.*--reset"),
            (s1_dir_leaf, r"preserved warmSocket .*non-socket.*--reset"),
            (s1_enotdir, r"preserved warmSocket .*refusing unsafe state (?:root|directory).*--reset"),
            (s1_custom_755 / "worker.sock", r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_custom_750 / "worker.sock", r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_custom_705 / "worker.sock", r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_ph_777 / "worker.sock", r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_ph_775 / "worker.sock", r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_ph_757 / "worker.sock", r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_spec_dir / "worker.sock", r"preserved warmSocket .*(?:special mode bits|sticky).*--reset"),
            (s1_perm_sock, r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_perm_grp_sock, r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_perm_oth_sock, r"preserved warmSocket .*overly permissive.*--reset"),
            (s1_ph_perm_sock, r"preserved warmSocket .*overly permissive.*--reset"),
        ):
            _write_s1_ws(bad_ws)
            with pytest.raises(AntigravityInstallError, match=bad_pat):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )
            with pytest.raises(AntigravityInstallError, match=bad_pat):
                install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )

        # (7b) R108-SEC-M3 / COLD-R108-S1 runtime parity cases:
        #      (i) warmWorker: false + 0o755 pact-harness parent -> rejected
        for ww_false_ws in (s1_ph_755 / "absent.sock", s1_ph_sock):
            _write_s1_ws(ww_false_ws, warm_worker=False)
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )

        #      (ii) CWD and $HOME named pact-harness with 0o755 -> rejected even with warmWorker: true
        s1_cwd_ph = s1_tmp / "cwdroot" / "pact-harness"
        s1_cwd_ph.mkdir(parents=True)
        s1_cwd_ph.chmod(0o755)
        _write_s1_ws(s1_cwd_ph / "worker.sock", warm_worker=True)
        saved_cwd = os.getcwd()
        try:
            os.chdir(s1_cwd_ph)
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )
        finally:
            os.chdir(saved_cwd)

        s1_home_ph = s1_tmp / "homeroot" / "pact-harness"
        s1_home_ph.mkdir(parents=True)
        s1_home_ph.chmod(0o755)
        _write_s1_ws(s1_home_ph / "worker.sock", warm_worker=True)
        with _mock.patch.dict(os.environ, {"HOME": str(s1_home_ph)}):
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                )

        # COLD-R110-N4: programmatic env=/home= forwarding rejects 0o755 <home>/pact-harness
        # even when ambient os.environ["HOME"] points elsewhere.
        for prog_env, prog_home in (
            ({"PACT_HOME": ""}, s1_home_ph),
            ({"HOME": str(s1_home_ph), "PACT_HOME": ""}, None),
        ):
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                    env=prog_env,
                    home=prog_home,
                )
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
            ):
                install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                    env=prog_env,
                    home=prog_home,
                )

        #      (iii) Symlinked intermediate dir under state_root -> rejected (both preserved & explicit stateRoot)
        s1_state_root = s1_tmp / "s1-sr"
        s1_state_root.mkdir(mode=0o700)
        s1_state_root.chmod(0o700)
        s1_real_sub = s1_tmp / "s1-real-sub"
        (s1_real_sub / "leaf").mkdir(parents=True)
        s1_real_sub.chmod(0o700)
        (s1_real_sub / "leaf").chmod(0o700)
        (s1_state_root / "sublink").symlink_to(s1_real_sub, target_is_directory=True)
        s1_sym_inter_ws = s1_state_root / "sublink" / "leaf" / "worker.sock"

        _write_s1_ws(s1_sym_inter_ws, state_root=s1_state_root)
        with pytest.raises(
            AntigravityInstallError,
            match=r"preserved warmSocket .*refusing unsafe state directory component.*--reset",
        ):
            preflight_install_destination(
                scope="global",
                antigravity_home=s1_agy_home,
                include_skills=False,
                include_mcp=False,
            )
        with pytest.raises(
            AntigravityInstallError,
            match=r"preserved warmSocket .*refusing unsafe state directory component.*--reset",
        ):
            install_antigravity(
                source,
                antigravity_home=s1_agy_home,
                include_skills=False,
                include_mcp=False,
            )

        # Also when state_root is passed explicitly via CLI/API rather than preserved in config
        _write_s1_ws(s1_sym_inter_ws, state_root=None)
        with pytest.raises(
            AntigravityInstallError,
            match=r"preserved warmSocket .*refusing unsafe state directory component.*--reset",
        ):
            preflight_install_destination(
                scope="global",
                antigravity_home=s1_agy_home,
                explicit_state_root=s1_state_root,
                include_skills=False,
                include_mcp=False,
            )
        with pytest.raises(
            AntigravityInstallError,
            match=r"preserved warmSocket .*refusing unsafe state directory component.*--reset",
        ):
            install_antigravity(
                source,
                antigravity_home=s1_agy_home,
                state_root=s1_state_root,
                include_skills=False,
                include_mcp=False,
            )

        # Positive contrasts: 0o700 custom parent (non-existent leaf & real 0o600 socket),
        # missing parent dir, legacy 0o755 pact-harness parent with warmWorker=True
        # (non-existent leaf & real 0o600 socket), and non-symlink subdir under state_root
        s1_sr_real = s1_state_root / "realdir" / "leaf"
        s1_sr_real.mkdir(parents=True)
        (s1_state_root / "realdir").chmod(0o700)
        s1_sr_real.chmod(0o700)
        for good_ws, good_sr in (
            (s1_priv_dir / "absent.sock", None),
            (s1_good_sock, None),
            (s1_tmp / "not-created-yet" / "worker.sock", None),
            (s1_ph_755 / "absent.sock", None),
            (s1_ph_sock, None),
            (s1_sr_real / "worker.sock", s1_state_root),
        ):
            _write_s1_ws(good_ws, state_root=good_sr)
            preflight_install_destination(
                scope="global", antigravity_home=s1_agy_home, include_skills=False, include_mcp=False
            )
            ok_res = install_antigravity(
                source, antigravity_home=s1_agy_home, include_skills=False, include_mcp=False
            )
            assert ok_res.warm_socket == good_ws, good_ws

        # Reinstall with reset=True clears an invalid preserved warmSocket cleanly
        _write_s1_ws(s1_custom_755 / "worker.sock")
        preflight_install_destination(
            scope="global",
            antigravity_home=s1_agy_home,
            reset=True,
            include_skills=False,
            include_mcp=False,
        )
        reset_res = install_antigravity(
            source,
            antigravity_home=s1_agy_home,
            reset=True,
            include_skills=False,
            include_mcp=False,
        )
        assert reset_res.warm_socket is None


def test_r46_c_s1_preserved_warm_socket_mocked_stat_unpinned_state_root_and_workspace_discard(
    tmp_path: Path,
) -> None:
    """R108-TEST-B3 / WRM-LEG-01 / R109-COD-B2 / R109-ARCH-S3 / R109-SEC-L1 / R02-BLK-02: preserved warmSocket mocked parent/leaf stat/fstat TOCTOU and special mode bits, legacy pact-harness socket special bits, unpinned stateRoot resolution, invalid PACT_HOME fail-closed, and workspace discard contrast."""
    import contextlib as _contextlib
    import socket as _socket
    import tempfile as _tempfile
    from unittest import mock as _mock

    source = pin_plugin_root()
    s1_agy_home = tmp_path / "r108-s1-agy"
    s1_installed = install_antigravity(
        source, antigravity_home=s1_agy_home, include_skills=False, include_mcp=False
    )
    s1_base_cfg = json.loads(s1_installed.config_path.read_text(encoding="utf-8"))

    def _write_s1_ws(
        ws_path: Path,
        *,
        state_root: Path | None = None,
        warm_worker: bool | None = None,
    ) -> None:
        _write_preserved_warm_socket_cfg(
            s1_installed.config_path,
            s1_base_cfg,
            ws_path,
            state_root=state_root,
            warm_worker=warm_worker,
        )

    with (
        _tempfile.TemporaryDirectory(prefix="ag-s1-", dir=_short_unix_socket_tmpdir_base()) as s1_tmp_str,
        _contextlib.ExitStack() as s1_stack,
    ):
        s1_tmp = Path(s1_tmp_str)
        os.chmod(s1_tmp, 0o700)

        s1_priv_dir = s1_tmp / "priv"
        s1_priv_dir.mkdir(mode=0o700)
        s1_priv_dir.chmod(0o700)
        s1_good_sock = s1_priv_dir / "good.sock"
        s1_ph_755 = s1_tmp / "legph" / "pact-harness"
        s1_ph_755.mkdir(parents=True)
        s1_ph_755.chmod(0o755)
        s1_ph_sock = s1_ph_755 / "leg.sock"
        for sp in (s1_good_sock, s1_ph_sock):
            srv = s1_stack.enter_context(_socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM))
            srv.bind(str(sp))
            os.chmod(sp, 0o600)

        # (8) R108-TEST-B3 (INS-06,07,18,19): Mocked parent (os.fstat) and leaf (os.stat with dir_fd)
        #     checks for foreign st_uid, non-directory TOCTOU, OSError, and ALL 3 special mode bits
        #     (0o4000 setuid, 0o2000 setgid, 0o1000 sticky) on BOTH parent and socket leaf.
        real_fstat = os.fstat
        real_stat = os.stat
        foreign_uid = os.geteuid() + 1 if hasattr(os, "geteuid") else 99999

        def _fake_stat(orig: os.stat_result, *, mode: int | None = None, uid: int | None = None) -> os.stat_result:
            vals = list(orig)
            if mode is not None:
                vals[0] = mode
            if uid is not None:
                vals[4] = uid
            return os.stat_result(vals)

        _write_s1_ws(s1_priv_dir / "missing.sock")
        real_parent_st = os.lstat(s1_priv_dir)
        parent_key = (real_parent_st.st_dev, real_parent_st.st_ino)
        real_sock_st = os.lstat(s1_good_sock)

        def _fstat_matching_parent(
            *, mode: int | None = None, uid: int | None = None, raise_exc: BaseException | None = None
        ):
            def _wrapped(fd: int) -> os.stat_result:
                st = real_fstat(fd)
                if (st.st_dev, st.st_ino) == parent_key:
                    if raise_exc is not None:
                        raise raise_exc
                    return _fake_stat(st, mode=mode, uid=uid)
                return st

            return _wrapped

        for parent_kwargs, parent_pat in (
            ({"uid": foreign_uid}, r"preserved warmSocket .*owned by uid.*--reset"),
            ({"mode": stat.S_IFREG | 0o600}, r"preserved warmSocket .*not a directory.*--reset"),
            (
                {"raise_exc": PermissionError("simulated EACCES on parent")},
                r"preserved warmSocket .*simulated EACCES.*--reset",
            ),
            ({"mode": stat.S_IFDIR | 0o4700}, r"preserved warmSocket .*special mode bits.*--reset"),
            ({"mode": stat.S_IFDIR | 0o2700}, r"preserved warmSocket .*special mode bits.*--reset"),
            ({"mode": stat.S_IFDIR | 0o1700}, r"preserved warmSocket .*sticky.*--reset"),
        ):
            with _mock.patch("os.fstat", side_effect=_fstat_matching_parent(**parent_kwargs)):
                with pytest.raises(AntigravityInstallError, match=parent_pat):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                    )
                with pytest.raises(AntigravityInstallError, match=parent_pat):
                    install_antigravity(
                        source,
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                    )

        _write_s1_ws(s1_good_sock)

        def _stat_matching_leaf(*, mode: int | None = None, uid: int | None = None):
            def _wrapped(path: os.PathLike[str] | str, *args: object, **kwargs: object) -> os.stat_result:
                if kwargs.get("dir_fd") is not None and str(path) == s1_good_sock.name:
                    return _fake_stat(real_sock_st, mode=mode, uid=uid)
                return real_stat(path, *args, **kwargs)  # type: ignore[arg-type]

            return _wrapped

        for leaf_kwargs, leaf_pat in (
            ({"uid": foreign_uid}, r"preserved warmSocket .*owned by uid.*--reset"),
            ({"mode": stat.S_IFSOCK | 0o4600}, r"preserved warmSocket .*special mode bits.*--reset"),
            ({"mode": stat.S_IFSOCK | 0o2600}, r"preserved warmSocket .*special mode bits.*--reset"),
            ({"mode": stat.S_IFSOCK | 0o1600}, r"preserved warmSocket .*sticky.*--reset"),
            ({"mode": stat.S_IFLNK | 0o777}, r"preserved warmSocket .*symlinked warm socket.*--reset"),
        ):
            with _mock.patch("os.stat", side_effect=_stat_matching_leaf(**leaf_kwargs)):
                with pytest.raises(AntigravityInstallError, match=leaf_pat):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                    )
                with pytest.raises(AntigravityInstallError, match=leaf_pat):
                    install_antigravity(
                        source,
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                    )

        # (8b) WRM-LEG-01 kill via installer: existing socket with special mode bits
        #      (0o4600 setuid, 0o2600 setgid, 0o1600 sticky) inside legacy 0o755 pact-harness
        #      dir with warmWorker=True MUST fail closed in both preflight and install.
        real_ph_sock_st = os.lstat(s1_ph_sock)
        _write_s1_ws(s1_ph_sock, warm_worker=True)

        def _stat_matching_ph_leaf(*, mode: int):
            def _wrapped(path: os.PathLike[str] | str, *args: object, **kwargs: object) -> os.stat_result:
                if kwargs.get("dir_fd") is not None and str(path) == s1_ph_sock.name:
                    return _fake_stat(real_ph_sock_st, mode=mode)
                return real_stat(path, *args, **kwargs)  # type: ignore[arg-type]

            return _wrapped

        for spec_mode in (0o4600, 0o2600, 0o1600):
            with _mock.patch(
                "os.stat", side_effect=_stat_matching_ph_leaf(mode=stat.S_IFSOCK | spec_mode)
            ):
                with pytest.raises(
                    AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
                ):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                    )
                with pytest.raises(
                    AntigravityInstallError, match=r"preserved warmSocket .*overly permissive.*--reset"
                ):
                    install_antigravity(
                        source,
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                    )

        # (8c) R109-COD-B2 / R109-ARCH-S3 / R109-SEC-L1 / COLD-R108-S1: unpinned stateRoot
        #      (pact-config.json omits "stateRoot" and no explicit state_root= passed) MUST still
        #      resolve default stateRoot via resolve_state_root(adapter="antigravity", env=..., home=...)
        #      for BOTH PACT_HOME and default HOME/.pact, rejecting unsafe intermediate dirs/parents
        #      while continuing to omit "stateRoot" from rewritten pact-config.json on valid reinstalls.
        for sr_variant, sr_root, sr_env, sr_home in (
            (
                "pact_home",
                s1_tmp / "unp-ph",
                {"PACT_HOME": str(s1_tmp / "unp-ph")},
                None,
            ),
            (
                "default_home",
                s1_tmp / "unp-home" / ".pact",
                {"HOME": str(s1_tmp / "unp-home"), "PACT_HOME": ""},
                s1_tmp / "unp-home",
            ),
            (
                "explicit_home_only",
                s1_tmp / "unp-home-only" / ".pact",
                {"PACT_HOME": ""},
                s1_tmp / "unp-home-only",
            ),
        ):
            sr_root.mkdir(parents=True, exist_ok=True)
            sr_root.chmod(0o700)

            # (i) intermediate symlink under default state root
            unp_real_sub = s1_tmp / f"unp-real-{sr_variant}"
            (unp_real_sub / "leaf").mkdir(parents=True)
            unp_real_sub.chmod(0o700)
            (unp_real_sub / "leaf").chmod(0o700)
            (sr_root / "sublink").symlink_to(unp_real_sub, target_is_directory=True)
            unp_sym_ws = sr_root / "sublink" / "leaf" / "worker.sock"

            # (ii) 0o777 intermediate dir under default state root (leaf is 0o700)
            unp_777_inter = sr_root / "open777"
            (unp_777_inter / "leaf").mkdir(parents=True)
            unp_777_inter.chmod(0o777)
            (unp_777_inter / "leaf").chmod(0o700)
            unp_777_ws = unp_777_inter / "leaf" / "worker.sock"

            # (iii) foreign-owned intermediate dir under default state root (mocked os.fstat)
            unp_for_inter = sr_root / "foreign_inter"
            (unp_for_inter / "leaf").mkdir(parents=True)
            unp_for_inter.chmod(0o700)
            (unp_for_inter / "leaf").chmod(0o700)
            unp_for_ws = unp_for_inter / "leaf" / "worker.sock"
            unp_for_st = os.lstat(unp_for_inter)
            unp_for_key = (unp_for_st.st_dev, unp_for_st.st_ino)

            # (iv) warmWorker: false + 0o755 pact-harness under default state root
            unp_ph755 = sr_root / "pact-harness"
            unp_ph755.mkdir(mode=0o755)
            unp_ph755.chmod(0o755)
            unp_ph755_ws = unp_ph755 / "worker.sock"

            for bad_unp_ws, bad_unp_ww, bad_unp_pat in (
                (unp_sym_ws, True, r"preserved warmSocket .*refusing unsafe state directory component.*--reset"),
                (unp_777_ws, True, r"preserved warmSocket .*overly permissive.*--reset"),
                (unp_ph755_ws, False, r"preserved warmSocket .*overly permissive.*--reset"),
            ):
                _write_s1_ws(bad_unp_ws, state_root=None, warm_worker=bad_unp_ww)
                with pytest.raises(AntigravityInstallError, match=bad_unp_pat):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                        env=sr_env,
                        home=sr_home,
                    )
                with pytest.raises(AntigravityInstallError, match=bad_unp_pat):
                    install_antigravity(
                        source,
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                        env=sr_env,
                        home=sr_home,
                    )

            _write_s1_ws(unp_for_ws, state_root=None, warm_worker=True)

            def _fstat_foreign_inter(fd: int, _key: tuple[int, int] = unp_for_key) -> os.stat_result:
                st = real_fstat(fd)
                if (st.st_dev, st.st_ino) == _key:
                    return _fake_stat(st, uid=foreign_uid)
                return st

            with _mock.patch("os.fstat", side_effect=_fstat_foreign_inter):
                with pytest.raises(
                    AntigravityInstallError, match=r"preserved warmSocket .*owned by uid.*--reset"
                ):
                    preflight_install_destination(
                        scope="global",
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                        env=sr_env,
                        home=sr_home,
                    )
                with pytest.raises(
                    AntigravityInstallError, match=r"preserved warmSocket .*owned by uid.*--reset"
                ):
                    install_antigravity(
                        source,
                        antigravity_home=s1_agy_home,
                        include_skills=False,
                        include_mcp=False,
                        env=sr_env,
                        home=sr_home,
                    )

            # Positive contrast: valid unpinned global reinstall succeeds AND still omits "stateRoot"
            unp_good_dir = sr_root / "goodsub"
            unp_good_dir.mkdir(mode=0o700)
            unp_good_dir.chmod(0o700)
            for ok_unp_ws in (unp_good_dir / "worker.sock", unp_ph755_ws):
                _write_s1_ws(ok_unp_ws, state_root=None, warm_worker=True)
                pre_sr = preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                    env=sr_env,
                    home=sr_home,
                )
                assert pre_sr is None, sr_variant
                ok_unp_res = install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                    env=sr_env,
                    home=sr_home,
                )
                assert ok_unp_res.state_root is None, sr_variant
                assert ok_unp_res.warm_socket == ok_unp_ws, sr_variant
                ok_unp_cfg = json.loads(ok_unp_res.config_path.read_text(encoding="utf-8"))
                assert "stateRoot" not in ok_unp_cfg, (sr_variant, ok_unp_cfg)
                assert ok_unp_cfg["warmSocket"] == str(ok_unp_ws)

        # Invalid PACT_HOME fails closed when validating unpinned preserved warmSocket
        _write_s1_ws(s1_priv_dir / "absent.sock", state_root=None, warm_worker=True)
        for bad_sr_env in ({"PACT_HOME": "/tmp/bad\x00home"}, {"PACT_HOME": "/tmp/bad\x1bhome"}):
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*cannot resolve default stateRoot.*--reset"
            ):
                preflight_install_destination(
                    scope="global",
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                    env=bad_sr_env,
                )
            with pytest.raises(
                AntigravityInstallError, match=r"preserved warmSocket .*cannot resolve default stateRoot.*--reset"
            ):
                install_antigravity(
                    source,
                    antigravity_home=s1_agy_home,
                    include_skills=False,
                    include_mcp=False,
                    env=bad_sr_env,
                )

        # Workspace discard contrast (R02-BLK-02): workspace reinstall discards untrusted
        # warmSocket and keeps pact-config.json free of both warmSocket and stateRoot.
        s1_ws_repo = s1_tmp / "s1-ws-discard"
        s1_ws_repo.mkdir()
        s1_ws_first = install_antigravity(
            source, scope="workspace", target=s1_ws_repo, include_skills=False, include_mcp=False
        )
        s1_ws_cfg = json.loads(s1_ws_first.config_path.read_text(encoding="utf-8"))
        s1_ws_cfg["warmSocket"] = str(s1_tmp / "unp-ph" / "sublink" / "leaf" / "worker.sock")
        s1_ws_first.config_path.write_text(json.dumps(s1_ws_cfg, indent=2) + "\n", encoding="utf-8")
        ws_env = {"PACT_HOME": str(s1_tmp / "unp-ph")}
        assert (
            preflight_install_destination(
                scope="workspace",
                target=s1_ws_repo,
                include_skills=False,
                include_mcp=False,
                env=ws_env,
            )
            is None
        )
        s1_ws_re = install_antigravity(
            source,
            scope="workspace",
            target=s1_ws_repo,
            include_skills=False,
            include_mcp=False,
            env=ws_env,
        )
        assert s1_ws_re.warm_socket is None
        assert s1_ws_re.state_root is None
        s1_ws_re_cfg = json.loads(s1_ws_re.config_path.read_text(encoding="utf-8"))
        assert "warmSocket" not in s1_ws_re_cfg
        assert "stateRoot" not in s1_ws_re_cfg


def test_r46_c_s1_pure_stdlib_shim_warm_socket_and_plugin_root_validation(
    tmp_path: Path,
) -> None:
    """R46-C-S1: pure-stdlib hook shim under broken import rejects relative warmSocket/pluginRoot and leaf/immediate-parent symlinks on warmSocket across mode='off' and mode='shadow' enforceGates=[], while allowing valid absolute paths, ~/..., and R19-B1(b) mount symlinks."""
    fake_home = tmp_path / "r46-home"
    (fake_home / "real-sub").mkdir(parents=True, mode=0o700)
    (fake_home / "real-sub").chmod(0o700)
    (fake_home / "real-plugin").mkdir(parents=True)

    # 2) R46-C-S1 (Pure-stdlib shim under broken import): reject relative warmSocket/pluginRoot
    #    and leaf/immediate-parent symlinks on warmSocket across mode="off" & mode="shadow"
    #    enforceGates=[], while allowing valid absolute paths, ~/..., and R19-B1(b) mount symlinks.
    shim_dir = tmp_path / "r46-shim-plugin"
    (shim_dir / "scripts").mkdir(parents=True)
    shim_path = shim_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "r46-broken-src")
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)
    broken_env["HOME"] = str(fake_home)
    _assert_broken_pact_harness_shadows(broken_env)

    real_dir = tmp_path / "r46-real-dir"
    real_dir.mkdir()
    sym_dir = tmp_path / "r46-sym-dir"
    sym_dir.symlink_to(real_dir, target_is_directory=True)
    mount_real = tmp_path / "r46-mount-real"
    (mount_real / "nested").mkdir(parents=True)
    mount_link = tmp_path / "r46-mount-link"
    mount_link.symlink_to(mount_real, target_is_directory=True)
    sym_sock = real_dir / "sym.sock"
    sym_sock.symlink_to(real_dir / "target.sock")
    sym_sock_space = real_dir / "sym-space.sock "
    sym_sock_space.symlink_to(real_dir / "target.sock")

    cfg_dir = tmp_path / "r46-shim-cfgs"
    cfg_dir.mkdir()
    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r46-shim",
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/demo.txt"}},
        }
    )

    base_modes: dict[str, dict[str, object]] = {
        "off": {"mode": "off", "enforceGates": [], "warmWorker": False},
        "shadow_empty": {"mode": "shadow", "enforceGates": [], "warmWorker": False},
    }
    for mode_tag, base_cfg in base_modes.items():
        plain_cfg = cfg_dir / f"{mode_tag}-plain.json"
        plain_cfg.write_text(json.dumps(base_cfg) + "\n", encoding="utf-8")

        deny_cfg_patches: list[tuple[str, dict[str, object]]] = [
            ("cfg_warm_rel", {"warmSocket": "worker.sock"}),
            ("cfg_warm_rel_snake", {"warm_socket": "sub/worker.sock"}),
            ("cfg_plugin_rel", {"pluginRoot": "rel/plugin"}),
            ("cfg_plugin_rel_snake", {"plugin_root": "plugin"}),
            ("cfg_warm_leaf_sym", {"warmSocket": str(sym_sock)}),
            ("cfg_warm_leaf_space_sym", {"warmSocket": str(sym_sock_space)}),
            ("cfg_warm_parent_sym", {"warmSocket": str(sym_dir / "worker.sock")}),
            ("cfg_warm_parent_sym_space", {"warmSocket": f"{sym_dir / 'worker.sock'} "}),
        ]
        for label, patch in deny_cfg_patches:
            case_cfg = cfg_dir / f"{mode_tag}-{label}.json"
            case_cfg.write_text(json.dumps({**base_cfg, **patch}) + "\n", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse", "--config", str(case_cfg)],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(shim_dir),
                env=broken_env,
                timeout=15,
            )
            assert proc.returncode == 0, (mode_tag, label, proc.stderr)
            assert "simulated broken pact_harness" in proc.stderr, (mode_tag, label, proc.stderr)
            out = json.loads(proc.stdout.strip())
            assert out["decision"] == "deny", (mode_tag, label, out)

        deny_cli_cases: list[tuple[str, list[str]]] = [
            ("cli_warm_rel", ["--warm-socket", "worker.sock"]),
            ("cli_warm_rel_eq", ["--warm-socket=sub/worker.sock"]),
            ("cli_plugin_rel", ["--plugin-root", "rel/plugin"]),
            ("cli_plugin_rel_eq", ["--plugin-root=plugin"]),
            ("cli_warm_leaf_sym", ["--warm-socket", str(sym_sock)]),
            ("cli_warm_leaf_space_sym", ["--warm-socket", str(sym_sock_space)]),
            ("cli_warm_parent_sym", ["--warm-socket", str(sym_dir / "worker.sock")]),
            ("cli_warm_parent_sym_space", ["--warm-socket", f"{sym_dir / 'worker.sock'} "]),
        ]
        for label, extra_args in deny_cli_cases:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-P",
                    "./scripts/pact-hook.py",
                    "--event",
                    "PreToolUse",
                    "--config",
                    str(plain_cfg),
                    *extra_args,
                ],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(shim_dir),
                env=broken_env,
                timeout=15,
            )
            assert proc.returncode == 0, (mode_tag, label, proc.stderr)
            assert "simulated broken pact_harness" in proc.stderr, (mode_tag, label, proc.stderr)
            out = json.loads(proc.stdout.strip())
            assert out["decision"] == "deny", (mode_tag, label, out)

        allow_cases: list[tuple[str, dict[str, object], list[str]]] = [
            (
                "allow_abs_cfg",
                {"warmSocket": str(real_dir / "worker.sock"), "pluginRoot": str(real_dir)},
                [],
            ),
            (
                "allow_tilde_cfg",
                {"warmSocket": "~/real-sub/worker.sock", "pluginRoot": "~/real-plugin"},
                [],
            ),
            (
                "allow_grandparent_mount_sym_cfg",
                {"warmSocket": str(mount_link / "nested" / "worker.sock")},
                [],
            ),
            (
                "allow_grandparent_mount_sym_cli",
                {},
                [
                    "--warm-socket",
                    str(mount_link / "nested" / "worker.sock"),
                    "--plugin-root",
                    "~/real-plugin",
                ],
            ),
        ]
        for label, patch, extra_args in allow_cases:
            case_cfg = cfg_dir / f"{mode_tag}-{label}.json"
            case_cfg.write_text(json.dumps({**base_cfg, **patch}) + "\n", encoding="utf-8")
            proc = subprocess.run(
                [
                    sys.executable,
                    "-P",
                    "./scripts/pact-hook.py",
                    "--event",
                    "PreToolUse",
                    "--config",
                    str(case_cfg),
                    *extra_args,
                ],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(shim_dir),
                env=broken_env,
                timeout=15,
            )
            assert proc.returncode == 0, (mode_tag, label, proc.stderr)
            assert "simulated broken pact_harness" in proc.stderr, (mode_tag, label, proc.stderr)
            out = json.loads(proc.stdout.strip())
            assert out == {"decision": "allow"}, (mode_tag, label, out)


def test_r48_c_n2_newly_wrapped_command_skill_shifts_inline_code_links_to_depth_3(
    tmp_path: Path,
) -> None:
    """R48-C-N2: command skills crossing 24 KB during split-anchor retargeting shift inline-code links to depth 3 (matching initial command wrapping), while vendored skills keep inline-code links unchanged."""
    from pact_harness.install.antigravity import _retarget_split_skill_anchors

    root = tmp_path / "r48-c-n2"
    proto_file = root / "protocols" / "pact-workflows.md"
    proto_file.parent.mkdir(parents=True)
    proto_file.write_text("# Workflows\n", encoding="utf-8")

    target_full = root / "skills" / "target-split" / "references" / "full.md"
    target_full.parent.mkdir(parents=True)
    (root / "skills" / "target-split" / "SKILL.md").write_text(
        "---\nname: target-split\ndescription: Target\n---\n\n# Target\n\nStub.\n",
        encoding="utf-8",
    )
    target_full.write_text("# Target\n\n## Long Anchor Target\n\nDetails.\n", encoding="utf-8")

    def _make_borderline_skill(skill_name: str) -> Path:
        skill_dir = root / "skills" / skill_name
        skill_dir.mkdir(parents=True)
        prefix = (
            f"---\nname: {skill_name}\ndescription: Borderline skill\n---\n\n"
            f"# {skill_name}\n\n"
            "See [anchor](../target-split/SKILL.md#long-anchor-target) and "
            "`[guide](../../protocols/pact-workflows.md)`.\n\n"
            "```markdown\n"
            "[fenced](../../protocols/pact-workflows.md)\n"
            "```\n\n"
        )
        pad_len = MAX_SKILL_BODY_BYTES - len(prefix.encode("utf-8")) - 2
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text(prefix + ("x" * pad_len) + "\n", encoding="utf-8")
        assert len(skill_md.read_text(encoding="utf-8").encode("utf-8")) == MAX_SKILL_BODY_BYTES - 1
        return skill_md

    cmd_md = _make_borderline_skill("cmd-inline")
    vend_md = _make_borderline_skill("vend-inline")

    wrapped_cmds: list[str] = []
    wrapped_vends: list[str] = []
    _retarget_split_skill_anchors(
        root,
        wrapped_skill_refs={"target-split": "references/full.md"},
        owned_md_files=[cmd_md, vend_md],
        owned_skill_names={"target-split", "cmd-inline", "vend-inline"},
        command_skill_names={"cmd-inline"},
        wrapped_command_skills=wrapped_cmds,
        wrapped_vendored_skills=wrapped_vends,
    )

    # Command skill wrapped to references/full.md with inline-code link shifted to depth 3
    assert wrapped_cmds == ["cmd-inline"]
    assert len(cmd_md.read_text(encoding="utf-8").encode("utf-8")) <= MAX_SKILL_BODY_BYTES
    cmd_full = root / "skills" / "cmd-inline" / "references" / "full.md"
    assert cmd_full.is_file()
    cmd_full_text = cmd_full.read_text(encoding="utf-8")
    assert "`[guide](../../../protocols/pact-workflows.md)`" in cmd_full_text
    assert "`[guide](../../protocols/pact-workflows.md)`" not in cmd_full_text
    assert "[fenced](../../protocols/pact-workflows.md)" in cmd_full_text
    assert "[anchor](../../target-split/references/full.md#long-anchor-target)" in cmd_full_text
    assert (cmd_full.parent / "../../../protocols/pact-workflows.md").resolve() == proto_file.resolve()
    assert (
        cmd_full.parent / "../../target-split/references/full.md"
    ).resolve() == target_full.resolve()

    # Non-command vendored skill preserves include_inline_code=False (inline-code link unchanged)
    assert wrapped_vends == ["vend-inline"]
    vend_full = root / "skills" / "vend-inline" / "references" / "full.md"
    assert vend_full.is_file()
    vend_full_text = vend_full.read_text(encoding="utf-8")
    assert "`[guide](../../protocols/pact-workflows.md)`" in vend_full_text
    assert "[anchor](../../target-split/references/full.md#long-anchor-target)" in vend_full_text


def test_r49_c_n2_relativize_plugin_refs_shifts_bare_links_without_root_str(
    tmp_path: Path,
) -> None:
    """R49-C-N2 & COLD-R120-S1: _relativize_plugin_refs() shifts bare Markdown links and prefixes bare Read(file_path=...) calls without root_str or {plugin_root}/."""
    from pact_harness.install.antigravity import _relativize_plugin_refs

    fake_root = tmp_path / "absent-plugin-root"
    body = (
        "Read [Guide](protocols/foo.md) and `[Ref](reference/bar.md)` "
        "plus [Skill](skills/demo/SKILL.md) and [Agent](agents/worker.md).\n"
        "```markdown\n"
        "[Fenced](protocols/foo.md)\n"
        "```\n"
    )
    assert str(fake_root) not in body

    # link_depth=0 returns body unchanged
    depth0 = _relativize_plugin_refs(body, fake_root, link_depth=0)
    assert depth0 == body

    # link_depth=1 (agents/*.md) shifts regular and inline-code links by ../
    depth1 = _relativize_plugin_refs(body, fake_root, link_depth=1)
    assert "[Guide](../protocols/foo.md)" in depth1
    assert "`[Ref](../reference/bar.md)`" in depth1
    assert "[Skill](../skills/demo/SKILL.md)" in depth1
    assert "[Agent](../agents/worker.md)" in depth1
    assert "[Fenced](protocols/foo.md)" in depth1

    # link_depth=2 (skills/<cmd>/SKILL.md) shifts by ../../, and portable_workspace does not corrupt empty/missing root_str
    depth2 = _relativize_plugin_refs(body, fake_root, link_depth=2, portable_workspace=True)
    assert "[Guide](../../protocols/foo.md)" in depth2
    assert "`[Ref](../../reference/bar.md)`" in depth2
    assert "[Skill](../../skills/demo/SKILL.md)" in depth2
    assert "[Agent](../../agents/worker.md)" in depth2
    assert "[Fenced](protocols/foo.md)" in depth2
    assert "${PACT_PLUGIN_ROOT}" not in depth2

    # include_skills=False shifts protocols/reference/agents while leaving skills/ untouched
    depth2_no_skills = _relativize_plugin_refs(
        body, fake_root, include_skills=False, link_depth=2
    )
    assert "[Guide](../../protocols/foo.md)" in depth2_no_skills
    assert "`[Ref](../../reference/bar.md)`" in depth2_no_skills
    assert "[Agent](../../agents/worker.md)" in depth2_no_skills
    assert "[Skill](skills/demo/SKILL.md)" in depth2_no_skills

    # COLD-R120-S1: bare Read(file_path=...) calls without root_str or {plugin_root}/ must be
    # prefixed whenever installed_base is known (portable_workspace=True or installed_plugin_dir
    # set), for both link_depth=0 and link_depth=1, while respecting --no-skills, idempotency,
    # and leaving unbundled subdirs untouched.
    inst_dir = tmp_path / "installed" / "plugins" / "pact"
    inst_prefix = str(inst_dir.resolve()).rstrip("/")
    ws_prefix = f".agents/plugins/{PLUGIN_NAME}"
    bare_read_body = (
        'Read(file_path="protocols/pact-variety.md")\n'
        'Read(file_path="skills/pact-bootstrap/SKILL.md")\n'
        "Read(file_path='reference/foo.md')\n"
        'Read( file_path = "agents/pact-architect.md" )\n'
        'Read(file_path="scripts/foo.py")\n'
        'Read(file_path="src/app.py")\n'
        f'Read(file_path="{inst_prefix}/protocols/already-global.md")\n'
        f'Read(file_path="{ws_prefix}/protocols/already-ws.md")\n'
        "[Guide](protocols/foo.md)\n"
    )
    assert str(fake_root) not in bare_read_body
    assert "{plugin_root}/" not in bare_read_body

    # Negative control: no installed_base leaves bare Read(file_path=...) untouched
    assert _relativize_plugin_refs(bare_read_body, fake_root, link_depth=0) == bare_read_body

    for depth in (0, 1):
        expected_link = "[Guide](../protocols/foo.md)" if depth == 1 else "[Guide](protocols/foo.md)"

        # Portable workspace mode
        ws_out = _relativize_plugin_refs(
            bare_read_body, fake_root, portable_workspace=True, link_depth=depth
        )
        assert f'Read(file_path="{ws_prefix}/protocols/pact-variety.md")' in ws_out
        assert f'Read(file_path="{ws_prefix}/skills/pact-bootstrap/SKILL.md")' in ws_out
        assert f"Read(file_path='{ws_prefix}/reference/foo.md')" in ws_out
        assert f'Read( file_path = "{ws_prefix}/agents/pact-architect.md" )' in ws_out
        assert 'Read(file_path="scripts/foo.py")' in ws_out
        assert 'Read(file_path="src/app.py")' in ws_out
        assert f'Read(file_path="{ws_prefix}/protocols/already-ws.md")' in ws_out
        assert f"{ws_prefix}/{ws_prefix}/" not in ws_out
        assert expected_link in ws_out
        assert "${PACT_PLUGIN_ROOT}" not in ws_out
        # Idempotency on second pass (for link_depth=0; at link_depth=1 already-shifted ../ links also stay stable)
        assert (
            _relativize_plugin_refs(ws_out, fake_root, portable_workspace=True, link_depth=depth)
            == ws_out
        )

        # Global installed_plugin_dir mode
        global_out = _relativize_plugin_refs(
            bare_read_body, fake_root, installed_plugin_dir=inst_dir, link_depth=depth
        )
        assert f'Read(file_path="{inst_prefix}/protocols/pact-variety.md")' in global_out
        assert f'Read(file_path="{inst_prefix}/skills/pact-bootstrap/SKILL.md")' in global_out
        assert f"Read(file_path='{inst_prefix}/reference/foo.md')" in global_out
        assert f'Read( file_path = "{inst_prefix}/agents/pact-architect.md" )' in global_out
        assert 'Read(file_path="scripts/foo.py")' in global_out
        assert 'Read(file_path="src/app.py")' in global_out
        assert f'Read(file_path="{inst_prefix}/protocols/already-global.md")' in global_out
        assert f"{inst_prefix}/{inst_prefix}/" not in global_out
        assert expected_link in global_out
        assert (
            _relativize_plugin_refs(
                global_out, fake_root, installed_plugin_dir=inst_dir, link_depth=depth
            )
            == global_out
        )

    # include_skills=False leaves bare skills/ Read(file_path=...) unprefixed while prefixing others
    for label, kwargs, expected_prefix in (
        ("workspace", {"portable_workspace": True}, ws_prefix),
        ("global", {"installed_plugin_dir": inst_dir}, inst_prefix),
    ):
        ns_out = _relativize_plugin_refs(
            bare_read_body, fake_root, include_skills=False, link_depth=0, **kwargs
        )
        assert f'Read(file_path="{expected_prefix}/protocols/pact-variety.md")' in ns_out, label
        assert f"Read(file_path='{expected_prefix}/reference/foo.md')" in ns_out, label
        assert f'Read( file_path = "{expected_prefix}/agents/pact-architect.md" )' in ns_out, label
        assert 'Read(file_path="skills/pact-bootstrap/SKILL.md")' in ns_out, label
        assert f"{expected_prefix}/skills/" not in ns_out, label
        assert 'Read(file_path="scripts/foo.py")' in ns_out, label
        assert 'Read(file_path="src/app.py")' in ns_out, label


def test_r50_c_s2_shim_config_path_rejects_relative_tilde_home(tmp_path: Path) -> None:
    """R50-C-S2: generated scripts/pact-hook.py --config ~/pact-config.json fails closed when HOME is relative instead of resolving under cwd."""
    plugin_dir = tmp_path / "r50-s2-plugin"
    (plugin_dir / "scripts").mkdir(parents=True)
    shim_path = plugin_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    # Default plugin config is enforcing so any fallback to default or invalid --config denies
    (plugin_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "enforce", "warmWorker": False}) + "\n", encoding="utf-8"
    )

    # Plant a permissive mode="off" config at <cwd>/relative-home/pact-config.json
    work_cwd = tmp_path / "r50-s2-cwd"
    rel_home_dir = work_cwd / "relative-home"
    rel_home_dir.mkdir(parents=True)
    (rel_home_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )

    # Plant a genuinely valid mode="off" config under an absolute HOME for positive control
    abs_home_dir = tmp_path / "r50-s2-abs-home"
    abs_home_dir.mkdir(parents=True)
    (abs_home_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "r50-s2-broken-src")
    base_broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    base_broken_env["PYTHONPATH"] = str(broken_pkg_root)
    _assert_broken_pact_harness_shadows(base_broken_env)

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r50-s2",
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/demo.txt"}},
        }
    )

    # 1) Relative HOME: both `--config ~/pact-config.json` and `--config=~/pact-config.json`
    #    must fail CLOSED (deny) rather than resolving relative-home/pact-config.json under cwd
    rel_env = {**base_broken_env, "HOME": "relative-home"}
    for cfg_args in (
        ["--config", f"~/{CONFIG_NAME}"],
        [f"--config=~/{CONFIG_NAME}"],
        ["--config", f"~no_such_user_xyz/{CONFIG_NAME}"],
    ):
        proc = subprocess.run(
            [sys.executable, "-P", str(shim_path), "--event", "PreToolUse", *cfg_args],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(work_cwd),
            env=rel_env,
            timeout=15,
        )
        assert proc.returncode == 0, (cfg_args, proc.stderr)
        assert "simulated broken pact_harness" in proc.stderr, (cfg_args, proc.stderr)
        out = json.loads(proc.stdout.strip())
        assert out["decision"] == "deny", (cfg_args, out)

    # 2) Positive control: absolute HOME expands ~/pact-config.json cleanly and allows mode="off"
    abs_env = {**base_broken_env, "HOME": str(abs_home_dir)}
    for cfg_args in (
        ["--config", f"~/{CONFIG_NAME}"],
        [f"--config=~/{CONFIG_NAME}"],
    ):
        proc = subprocess.run(
            [sys.executable, "-P", str(shim_path), "--event", "PreToolUse", *cfg_args],
            input=pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(work_cwd),
            env=abs_env,
            timeout=15,
        )
        assert proc.returncode == 0, (cfg_args, proc.stderr)
        assert "simulated broken pact_harness" in proc.stderr, (cfg_args, proc.stderr)
        out = json.loads(proc.stdout.strip())
        assert out == {"decision": "allow"}, (cfg_args, out)


def test_cycle51_r51_c_b2_safe_home_and_r51_b_s1_empty_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R51-C-B2/R51-S1 & R51-B-S1: reject relative/empty/whitespace HOME in _safe_home(), _safe_expanduser(), resolve_antigravity_home(), install/uninstall, and generated scripts/pact-hook.py shim."""
    source = pin_plugin_root()
    abs_override = tmp_path / "r51-abs-override"
    valid_home = tmp_path / "r51-valid-home"
    valid_home.mkdir()

    # 1) R51-C-B2 / R51-S1 / NIT-R52-01 (D18): _safe_expanduser and resolve_antigravity_home
    #    reject relative/empty/whitespace/leading-space HOME via os.environ, explicit env mapping,
    #    and explicit relative home=, while keeping absolute overrides and unset HOME working.
    from pact_harness.install.antigravity import _safe_expanduser

    for bad_home in ("relative-home", "", "   ", " /tmp/evil"):
        with monkeypatch.context() as mp:
            mp.setenv("HOME", bad_home)
            for agy_env in ({}, {"ANTIGRAVITY_CONFIG_DIR": "~"}, {"ANTIGRAVITY_CONFIG_DIR": "~/agy"}):
                with pytest.raises(AntigravityInstallError):
                    resolve_antigravity_home(env=agy_env)
            with pytest.raises(AntigravityInstallError, match="unexpandable home prefix"):
                _safe_expanduser("~/tmp/foo", "antigravity_home")
            assert (
                resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": str(abs_override)})
                == abs_override
            )
        # Explicit env mapping with bad HOME fails even when os.environ["HOME"] is valid
        with monkeypatch.context() as mp:
            mp.setenv("HOME", str(valid_home))
            with pytest.raises(AntigravityInstallError, match="unexpandable home prefix"):
                _safe_expanduser("~/tmp/foo", "antigravity_home", env={"HOME": bad_home})
            for agy_env in (
                {"HOME": bad_home},
                {"HOME": bad_home, "ANTIGRAVITY_CONFIG_DIR": "~"},
                {"HOME": bad_home, "ANTIGRAVITY_CONFIG_DIR": "~/agy"},
            ):
                with pytest.raises(AntigravityInstallError):
                    resolve_antigravity_home(env=agy_env)

    # Positive controls for _safe_expanduser with explicit env and ambient HOME
    assert _safe_expanduser("~/tmp/foo", "antigravity_home", env={"HOME": str(valid_home)}) == (
        valid_home / "tmp" / "foo"
    )
    # R109-COD-N2: preserve explicit ValueError detail (surrogates, control chars, NUL,
    # non-ASCII whitespace) without masking behind generic "unexpandable home prefix"
    for bad_detail_val, bad_detail_env, expected_detail_pat in (
        ("~/tmp/foo", {"HOME": "/tmp/bad\x1bhome"}, r"control characters"),
        ("~/tmp/foo", {"HOME": "/tmp/bad\u00a0home"}, r"non-ASCII-space whitespace"),
        ("~/tmp/foo", {"HOME": "/tmp/bad\udc80home"}, r"surrogate"),
        ("/tmp/bad\x00path", {"HOME": str(valid_home)}, r"NUL byte"),
        ("/tmp/bad\x1bpath", {"HOME": str(valid_home)}, r"control characters"),
        ("/tmp/bad\u00a0path", {"HOME": str(valid_home)}, r"non-ASCII-space whitespace"),
    ):
        with pytest.raises(AntigravityInstallError, match=expected_detail_pat) as detail_exc:
            _safe_expanduser(bad_detail_val, "antigravity_home", env=bad_detail_env)
        assert "unexpandable home prefix" not in str(detail_exc.value)
    # Relative/empty HOME retains both "unexpandable home prefix" and the underlying reason;
    # unexpanded ~user emits "unexpandable home prefix" once (C26-AFS-01: never doubled).
    with monkeypatch.context() as mp_afs01:
        mp_afs01.setattr(Path, "expanduser", lambda self: self)
        with pytest.raises(AntigravityInstallError, match="unexpandable home prefix") as nosuch_exc:
            _safe_expanduser("~nosuchuser_c26_afs01/x", "antigravity_home")
    assert str(nosuch_exc.value).lower().count("unexpandable home prefix") == 1
    with pytest.raises(
        AntigravityInstallError, match=r"unexpandable home prefix.*is not absolute"
    ):
        _safe_expanduser("~/tmp/foo", "antigravity_home", env={"HOME": "relative-home"})
    with pytest.raises(
        AntigravityInstallError, match=r"unexpandable home prefix.*empty or whitespace"
    ):
        _safe_expanduser("~/tmp/foo", "antigravity_home", env={"HOME": ""})
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(valid_home))
        assert _safe_expanduser("~/tmp/foo", "antigravity_home") == valid_home / "tmp" / "foo"

    # Explicit valid HOME in env mapping is honored
    assert (
        resolve_antigravity_home(
            env={"HOME": str(valid_home), "ANTIGRAVITY_CONFIG_DIR": "~/agy"}
        )
        == valid_home / "agy"
    )
    # Explicit relative and leading-space home= arguments are rejected
    for bad_home_arg in ("relative-home", " /tmp/evil", "", "   "):
        with pytest.raises(AntigravityInstallError):
            resolve_antigravity_home(env={}, home=Path(bad_home_arg))
    # Unset HOME falls back cleanly to POSIX pwd lookup
    with monkeypatch.context() as mp:
        mp.delenv("HOME", raising=False)
        pwd_home = resolve_antigravity_home(env={})
        assert pwd_home.is_absolute()
        assert pwd_home.parts[-2:] == (".gemini", "config")

    # 2) Direct install_antigravity() and uninstall_antigravity() with antigravity_home=None
    #    must fail closed under relative/empty/whitespace HOME without touching cwd.
    work_cwd = tmp_path / "r51-cwd"
    work_cwd.mkdir()
    rel_install_root = work_cwd / "relative-home" / ".gemini" / "config"
    rel_plugin_dir = rel_install_root / "plugins" / PLUGIN_NAME

    with monkeypatch.context() as mp:
        mp.chdir(work_cwd)
        for bad_home in ("relative-home", "", "   "):
            mp.setenv("HOME", bad_home)
            with pytest.raises(AntigravityInstallError):
                install_antigravity(source, antigravity_home=None)
            assert not rel_plugin_dir.exists()

    # Pre-install legitimately via absolute path, then verify uninstall refuses relative/empty HOME
    installed_rel = install_antigravity(source, antigravity_home=rel_install_root)
    assert installed_rel.plugin_dir == rel_plugin_dir
    assert (rel_plugin_dir / MANIFEST_NAME).is_file()
    with monkeypatch.context() as mp:
        mp.chdir(work_cwd)
        for bad_home in ("relative-home", "", "   "):
            mp.setenv("HOME", bad_home)
            with pytest.raises(AntigravityInstallError):
                uninstall_antigravity(antigravity_home=None)
            assert (rel_plugin_dir / MANIFEST_NAME).is_file()

    # 3) R51-B-S1: generated scripts/pact-hook.py shim fails closed under HOME="" and HOME="   "
    #    (where POSIX Python 3.12 maps ~/tmp/... -> /tmp/...) for --config, CLI overrides, and config fields.
    shim_dir = tmp_path / "r51-shim-plugin"
    (shim_dir / "scripts").mkdir(parents=True)
    shim_path = shim_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(_render_hook_shim(None), encoding="utf-8")
    shim_path.chmod(0o755)
    (shim_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "enforce", "warmWorker": False}) + "\n", encoding="utf-8"
    )

    evil_off_cfg = tmp_path / "r51-evil-off.json"
    evil_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )
    valid_off_cfg = tmp_path / "r51-valid-off.json"
    valid_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )
    rel_from_root_cfg = str(evil_off_cfg.resolve()).lstrip("/")
    rel_from_root_dir = str(valid_home.resolve()).lstrip("/")
    tilde_root_cfg = f"~/{rel_from_root_cfg}"
    tilde_root_dir = f"~/{rel_from_root_dir}"

    # Sanity witness that unguarded Path.expanduser() under HOME="" would indeed map ~/tmp/... -> /tmp/...
    with monkeypatch.context() as mp:
        mp.setenv("HOME", "")
        assert Path(tilde_root_cfg).expanduser() == evil_off_cfg.resolve()

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "r51-broken-src")
    base_broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    base_broken_env["PYTHONPATH"] = str(broken_pkg_root)
    _assert_broken_pact_harness_shadows(base_broken_env)

    pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r51-b-s1",
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/demo.txt"}},
        }
    )

    for empty_home in ("", "   "):
        empty_env = {**base_broken_env, "HOME": empty_home}
        deny_argv_cases: list[tuple[str, list[str]]] = [
            ("config_flag", ["--config", tilde_root_cfg]),
            ("config_eq", [f"--config={tilde_root_cfg}"]),
            ("config_trailing_space", ["--config", f"{tilde_root_cfg} "]),
            ("cli_state_root", ["--config", str(valid_off_cfg), "--state-root", tilde_root_dir]),
            (
                "cli_state_root_space",
                ["--config", str(valid_off_cfg), "--state-root", f"{tilde_root_dir} "],
            ),
            ("cli_plugin_root", ["--config", str(valid_off_cfg), "--plugin-root", tilde_root_dir]),
            (
                "cli_warm_socket",
                ["--config", str(valid_off_cfg), "--warm-socket", f"{tilde_root_dir}/w.sock"],
            ),
        ]
        for label, extra_args in deny_argv_cases:
            proc = subprocess.run(
                [sys.executable, "-P", str(shim_path), "--event", "PreToolUse", *extra_args],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(shim_dir),
                env=empty_env,
                timeout=15,
            )
            assert proc.returncode == 0, (empty_home, label, proc.stderr)
            assert "simulated broken pact_harness" in proc.stderr, (empty_home, label, proc.stderr)
            out = json.loads(proc.stdout.strip())
            assert out["decision"] == "deny", (empty_home, label, out)

        for cfg_label, cfg_patch in (
            ("cfg_state_root", {"stateRoot": tilde_root_dir}),
            ("cfg_state_root_space", {"stateRoot": f"{tilde_root_dir} "}),
            ("cfg_plugin_root", {"pluginRoot": tilde_root_dir}),
            ("cfg_warm_socket", {"warmSocket": f"{tilde_root_dir}/w.sock"}),
        ):
            bad_cfg_file = tmp_path / f"r51-{len(empty_home)}-{cfg_label}.json"
            bad_cfg_file.write_text(
                json.dumps(
                    {"mode": "off", "enforceGates": [], "warmWorker": False, **cfg_patch}
                )
                + "\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    "-P",
                    str(shim_path),
                    "--event",
                    "PreToolUse",
                    "--config",
                    str(bad_cfg_file),
                ],
                input=pretool_stdin,
                capture_output=True,
                text=True,
                cwd=str(shim_dir),
                env=empty_env,
                timeout=15,
            )
            assert proc.returncode == 0, (empty_home, cfg_label, proc.stderr)
            assert "simulated broken pact_harness" in proc.stderr, (
                empty_home,
                cfg_label,
                proc.stderr,
            )
            out = json.loads(proc.stdout.strip())
            assert out["decision"] == "deny", (empty_home, cfg_label, out)

    # Positive controls: valid absolute HOME and unset HOME (pwd lookup) allow mode="off" cleanly
    (valid_home / CONFIG_NAME).write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )
    proc_abs = subprocess.run(
        [
            sys.executable,
            "-P",
            str(shim_path),
            "--event",
            "PreToolUse",
            "--config",
            f"~/{CONFIG_NAME}",
        ],
        input=pretool_stdin,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env={**base_broken_env, "HOME": str(valid_home)},
        timeout=15,
    )
    assert proc_abs.returncode == 0, proc_abs.stderr
    assert "simulated broken pact_harness" in proc_abs.stderr
    assert json.loads(proc_abs.stdout.strip()) == {"decision": "allow"}

    unset_home_env = {k: v for k, v in base_broken_env.items() if k != "HOME"}
    proc_unset = subprocess.run(
        [
            sys.executable,
            "-P",
            str(shim_path),
            "--event",
            "PreToolUse",
            "--config",
            str(valid_off_cfg),
            "--state-root",
            "~/r51-unset-home-state",
        ],
        input=pretool_stdin,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env=unset_home_env,
        timeout=15,
    )
    assert proc_unset.returncode == 0, proc_unset.stderr
    assert "simulated broken pact_harness" in proc_unset.stderr
    assert json.loads(proc_unset.stdout.strip()) == {"decision": "allow"}


def test_cycle52_r52_c_s1_double_slash_and_r52_c_n1_1mib_shim_peek(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R52-C-S1/R52-S2/R52-N1 & R52-C-N1: keep ~//<abs> strictly contained inside $HOME across installer APIs and upgrade generated pure-stdlib shim peek to bounded 1 MiB."""
    import ast
    import time

    from pact_harness.install.antigravity import _safe_expanduser

    source = pin_plugin_root()
    fake_home = tmp_path / "r52-home"
    fake_home.mkdir()
    outside_dir = tmp_path / "r52-outside"
    outside_dir.mkdir()
    outside_abs = str(outside_dir.resolve())
    outside_rel = outside_abs.lstrip("/")
    expected_inside = fake_home / outside_rel

    # 1) R52-C-S1 / R52-S2 / R52-N1: ~//<abs>, ~///<abs>, ~\\//<abs> stay strictly inside $HOME
    double_slash_variants = (
        f"~//{outside_rel}",
        f"~///{outside_rel}",
        f"~\\//{outside_rel}",
    )
    for variant in double_slash_variants:
        # Explicit env={"HOME": ...}
        assert _safe_expanduser(variant, "antigravity_home", env={"HOME": str(fake_home)}) == (
            expected_inside
        )
        assert (
            resolve_antigravity_home(
                env={"HOME": str(fake_home), "ANTIGRAVITY_CONFIG_DIR": variant}
            )
            == expected_inside
        )
        # Ambient os.environ["HOME"]
        with monkeypatch.context() as mp:
            mp.setenv("HOME", str(fake_home))
            assert _safe_expanduser(variant, "antigravity_home") == expected_inside
            assert (
                resolve_antigravity_home(env={"ANTIGRAVITY_CONFIG_DIR": variant})
                == expected_inside
            )

    # End-to-end install_antigravity() and uninstall_antigravity() with ~//<abs> never touch outside_dir
    outside_sentinel = outside_dir / "plugins" / PLUGIN_NAME
    assert not outside_sentinel.exists()
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(fake_home))
        mp.setenv("ANTIGRAVITY_CONFIG_DIR", f"~//{outside_rel}")
        res_env = install_antigravity(source, antigravity_home=None)
        assert res_env.plugin_dir == expected_inside / "plugins" / PLUGIN_NAME
        assert (expected_inside / "plugins" / PLUGIN_NAME / MANIFEST_NAME).is_file()
        assert not outside_sentinel.exists()

        # Plant an independent valid install at outside_dir so uninstall proves it ONLY deletes inside $HOME
        outside_installed = install_antigravity(source, antigravity_home=outside_dir)
        assert (outside_installed.plugin_dir / MANIFEST_NAME).is_file()

        uninstalled = uninstall_antigravity(antigravity_home=None)
        assert uninstalled.plugin_dir == expected_inside / "plugins" / PLUGIN_NAME
        assert not (expected_inside / "plugins" / PLUGIN_NAME).exists()
        # Outside install must remain completely untouched
        assert (outside_installed.plugin_dir / MANIFEST_NAME).is_file()

    # Also verify explicit env={"HOME": ...} on install/uninstall with antigravity_home="~//<abs>"
    res_explicit = install_antigravity(
        source,
        antigravity_home=f"~//{outside_rel}",
        env={"HOME": str(fake_home)},
    )
    assert res_explicit.plugin_dir == expected_inside / "plugins" / PLUGIN_NAME
    assert (expected_inside / "plugins" / PLUGIN_NAME / MANIFEST_NAME).is_file()
    uninstall_explicit = uninstall_antigravity(
        antigravity_home=f"~//{outside_rel}",
        env={"HOME": str(fake_home)},
    )
    assert uninstall_explicit.plugin_dir == expected_inside / "plugins" / PLUGIN_NAME
    assert not (expected_inside / "plugins" / PLUGIN_NAME).exists()
    assert (outside_installed.plugin_dir / MANIFEST_NAME).is_file()

    # 2) R52-C-N1: Pure-stdlib AST check on rendered hook shim (non_stdlib == [])
    shim_src = _render_hook_shim(None)
    shim_ast = ast.parse(shim_src)
    shim_imports: set[str] = set()
    for node in ast.walk(shim_ast):
        if isinstance(node, ast.Import):
            for alias in node.names:
                shim_imports.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            shim_imports.add(node.module.split(".")[0])
    non_stdlib = sorted(
        mod for mod in shim_imports if mod not in sys.stdlib_module_names and mod != "pact_harness"
    )
    assert non_stdlib == [], non_stdlib

    # Set up deterministic broken-import shim plugin with enforcing pact-config.json
    shim_dir = tmp_path / "r52-shim-plugin"
    (shim_dir / "scripts").mkdir(parents=True)
    shim_path = shim_dir / "scripts" / "pact-hook.py"
    shim_path.write_text(shim_src, encoding="utf-8")
    shim_path.chmod(0o755)
    (shim_dir / CONFIG_NAME).write_text(
        json.dumps({"mode": "enforce", "warmWorker": False}) + "\n", encoding="utf-8"
    )

    broken_pkg_root = _make_broken_pact_harness_src(tmp_path, "r52-broken-src")
    broken_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    broken_env["PYTHONPATH"] = str(broken_pkg_root)
    broken_env["HOME"] = str(fake_home)
    _assert_broken_pact_harness_shadows(broken_env)

    # Also verify shim denies leading-space HOME=" /tmp/evil" and does not escape on ~//<abs>
    evil_outside_cfg = outside_dir / "evil-off.json"
    evil_outside_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )
    evil_outside_rel = str(evil_outside_cfg.resolve()).lstrip("/")
    for label, env_override, cfg_arg in (
        ("leading_space_home", {"HOME": f" {outside_abs}"}, f"~/{evil_outside_cfg.name}"),
        ("double_slash_contained", {"HOME": str(fake_home)}, f"~//{evil_outside_rel}"),
        ("backslash_double_slash_contained", {"HOME": str(fake_home)}, f"~\\//{evil_outside_rel}"),
    ):
        proc_sec = subprocess.run(
            [sys.executable, "-P", str(shim_path), "--event", "PreToolUse", "--config", cfg_arg],
            input="{}",
            capture_output=True,
            text=True,
            cwd=str(shim_dir),
            env={**broken_env, **env_override},
            timeout=15,
        )
        assert proc_sec.returncode == 0, (label, proc_sec.stderr)
        assert "simulated broken pact_harness" in proc_sec.stderr, (label, proc_sec.stderr)
        assert json.loads(proc_sec.stdout.strip())["decision"] == "deny", (label, proc_sec.stdout)

    # 2a) Valid ~16 KiB JSON payload where "hookEventName": "PreToolUse" appears AFTER byte 8,192
    #     (--event omitted) -> shim peeks full <= 1 MiB JSON and emits fail-closed deny at exit 0
    late_event_payload = json.dumps(
        {
            "conversationId": "conv-r52-late-event",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "echo " + ("p" * 16_000)},
            },
            "hookEventName": "PreToolUse",
        }
    )
    assert late_event_payload.index('"hookEventName"') > 8192
    proc_16k = subprocess.run(
        [sys.executable, "-P", str(shim_path)],
        input=late_event_payload,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env=broken_env,
        timeout=15,
    )
    assert proc_16k.returncode == 0, proc_16k.stderr
    assert "simulated broken pact_harness" in proc_16k.stderr
    out_16k = json.loads(proc_16k.stdout.strip())
    assert out_16k["decision"] == "deny", out_16k
    assert out_16k["reason"].startswith("PACT harness unavailable:")

    # 2a-r72) R72-Cold-N1: shim _MAX_STDIN_PEEK_BYTES aligns with antigravity_bridge.MAX_STDIN_BYTES
    #         (8 MiB); a 1.2 MiB JSON payload whose "hookEventName" appears past 1 MiB (after a
    #         1,200,000-byte Content field) fails closed for PreToolUse and returns {} for SessionStart.
    from pact_harness.adapters.antigravity_bridge import MAX_STDIN_BYTES

    assert MAX_STDIN_BYTES == 8 * 1024 * 1024
    assert f"_MAX_STDIN_PEEK_BYTES = {MAX_STDIN_BYTES}\n" in shim_src

    late_1200k_pre = json.dumps(
        {
            "conversationId": "conv-r72-1200k-pre",
            "toolCall": {
                "name": "write_file",
                "args": {"Path": "/tmp/a.txt", "Content": "a" * 1_200_000},
            },
            "hookEventName": "PreToolUse",
        }
    )
    assert 1_048_576 < len(late_1200k_pre.encode("utf-8")) <= MAX_STDIN_BYTES
    proc_1200k_pre = subprocess.run(
        [sys.executable, "-P", str(shim_path)],
        input=late_1200k_pre,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env=broken_env,
        timeout=15,
    )
    assert proc_1200k_pre.returncode == 0, proc_1200k_pre.stderr
    assert "simulated broken pact_harness" in proc_1200k_pre.stderr
    out_1200k_pre = json.loads(proc_1200k_pre.stdout.strip())
    assert out_1200k_pre["decision"] == "deny", out_1200k_pre
    assert out_1200k_pre["reason"].startswith("PACT harness unavailable:")

    late_1200k_ss = json.dumps(
        {
            "conversationId": "conv-r72-1200k-ss",
            "payload": {"Content": "b" * 1_200_000},
            "hookEventName": "SessionStart",
        }
    )
    assert 1_048_576 < len(late_1200k_ss.encode("utf-8")) <= MAX_STDIN_BYTES
    proc_1200k_ss = subprocess.run(
        [sys.executable, "-P", str(shim_path)],
        input=late_1200k_ss,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env=broken_env,
        timeout=15,
    )
    assert proc_1200k_ss.returncode == 0, proc_1200k_ss.stderr
    assert "simulated broken pact_harness" in proc_1200k_ss.stderr
    assert json.loads(proc_1200k_ss.stdout.strip()) == {}

    # 2b) Oversized > 8 MiB payload with leading "hookEventName": "PreToolUse" -> fails closed
    #     promptly via 4 KiB head-prefix fallback without hanging
    oversized_payload = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "toolCall": {
                "name": "run_command",
                "args": {"CommandLine": "z" * (MAX_STDIN_BYTES + 100_000)},
            },
        }
    )
    assert len(oversized_payload.encode("utf-8")) > MAX_STDIN_BYTES
    t0_over = time.monotonic()
    proc_over = subprocess.run(
        [sys.executable, "-P", str(shim_path)],
        input=oversized_payload,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env=broken_env,
        timeout=15,
    )
    elapsed_over = time.monotonic() - t0_over
    assert proc_over.returncode == 0, proc_over.stderr
    assert "simulated broken pact_harness" in proc_over.stderr
    assert elapsed_over < 5.0, elapsed_over
    out_over = json.loads(proc_over.stdout.strip())
    assert out_over["decision"] == "deny", out_over

    # 2c) Silent open stdin pipe without --event -> exits 0 promptly returning {}
    t0_silent = time.monotonic()
    silent_proc = subprocess.Popen(
        [sys.executable, "-P", str(shim_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(shim_dir),
        env=broken_env,
    )
    try:
        rc_silent = silent_proc.wait(timeout=5.0)
        elapsed_silent = time.monotonic() - t0_silent
        silent_out = silent_proc.stdout.read() if silent_proc.stdout else ""
        silent_err = silent_proc.stderr.read() if silent_proc.stderr else ""
        assert rc_silent == 0, silent_err
        assert elapsed_silent < 2.0, elapsed_silent
        assert "simulated broken pact_harness" in silent_err
        assert json.loads(silent_out.strip()) == {}
    finally:
        for stream in (silent_proc.stdin, silent_proc.stdout, silent_proc.stderr):
            if stream is not None:
                stream.close()
        if silent_proc.poll() is None:
            silent_proc.kill()
            silent_proc.wait(timeout=2.0)

    # 3) R53-C-S1: 4-path equivalence across run_cli_hook, CLI antigravity hook, healthy shim,
    #    and broken-import shim for backslash-tilde `~\...` paths + positive ~//<abs> containment
    from pact_harness.adapters.antigravity_bridge import run_cli_hook

    harness_root = paths.find_harness_root()
    assert harness_root is not None
    src_root = str((harness_root / "python" / "src").resolve())

    healthy_shim_dir = tmp_path / "r53-healthy-plugin"
    (healthy_shim_dir / "scripts").mkdir(parents=True)
    healthy_shim = healthy_shim_dir / "scripts" / "pact-hook.py"
    healthy_shim.write_text(shim_src, encoding="utf-8")
    healthy_shim.chmod(0o755)
    healthy_default_cfg = healthy_shim_dir / CONFIG_NAME
    healthy_default_cfg.write_text(
        json.dumps({"mode": "enforce", "warmWorker": False}) + "\n", encoding="utf-8"
    )

    home_off_cfg = fake_home / "off.json"
    home_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )
    bs_state_cfg = tmp_path / "r53-bs-state-cfg.json"
    bs_state_cfg.write_text(
        json.dumps(
            {
                "mode": "off",
                "enforceGates": [],
                "warmWorker": False,
                "stateRoot": "~\\state",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    healthy_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    healthy_env["PYTHONPATH"] = src_root
    healthy_env["HOME"] = str(fake_home)

    r53_pretool_stdin = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "conversationId": "conv-r53-c-s1",
            "toolCall": {"name": "read_file", "args": {"Path": "/tmp/demo.txt"}},
        }
    )

    for case_label, case_argv in (
        ("bs_config", ["--event", "PreToolUse", "--config", "~\\off.json"]),
        ("bs_state_root_cfg", ["--event", "PreToolUse", "--config", str(bs_state_cfg)]),
        (
            "bs_state_root_cli",
            ["--event", "PreToolUse", "--config", str(home_off_cfg), "--state-root", "~\\state"],
        ),
    ):
        # Path 1: direct run_cli_hook
        with monkeypatch.context() as mp:
            mp.setenv("HOME", str(fake_home))
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            rc1 = run_cli_hook(
                ["--config", str(healthy_default_cfg), *case_argv],
                stdin=io.StringIO(r53_pretool_stdin),
                stdout=out_buf,
                stderr=err_buf,
            )
        assert rc1 == 0, (case_label, "run_cli_hook", err_buf.getvalue())
        assert json.loads(out_buf.getvalue().strip()) == {"decision": "allow"}, (
            case_label,
            "run_cli_hook",
            out_buf.getvalue(),
        )

        # Path 2: python -m pact_harness antigravity hook
        proc2 = subprocess.run(
            [
                sys.executable,
                "-P",
                "-m",
                "pact_harness",
                "antigravity",
                "hook",
                "--config",
                str(healthy_default_cfg),
                *case_argv,
            ],
            input=r53_pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(healthy_shim_dir),
            env=healthy_env,
            timeout=15,
        )
        assert proc2.returncode == 0, (case_label, "cli_hook", proc2.stderr)
        assert json.loads(proc2.stdout.strip()) == {"decision": "allow"}, (
            case_label,
            "cli_hook",
            proc2.stdout,
        )

        # Path 3: healthy ./scripts/pact-hook.py shim
        proc3 = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *case_argv],
            input=r53_pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(healthy_shim_dir),
            env=healthy_env,
            timeout=15,
        )
        assert proc3.returncode == 0, (case_label, "healthy_shim", proc3.stderr)
        assert json.loads(proc3.stdout.strip()) == {"decision": "allow"}, (
            case_label,
            "healthy_shim",
            proc3.stdout,
        )

        # Path 4: broken-import ./scripts/pact-hook.py shim
        proc4 = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", *case_argv],
            input=r53_pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(shim_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc4.returncode == 0, (case_label, "broken_shim", proc4.stderr)
        assert "simulated broken pact_harness" in proc4.stderr, (
            case_label,
            "broken_shim",
            proc4.stderr,
        )
        assert json.loads(proc4.stdout.strip()) == {"decision": "allow"}, (
            case_label,
            "broken_shim",
            proc4.stdout,
        )

    # Positive ~//<abs> & ~\\//<abs> containment inside broken-import shim once planted under $HOME
    contained_off = fake_home / evil_outside_rel
    contained_off.parent.mkdir(parents=True, exist_ok=True)
    contained_off.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}) + "\n",
        encoding="utf-8",
    )
    for pos_label, pos_cfg in (
        ("double_slash_inside_home", f"~//{evil_outside_rel}"),
        ("bs_double_slash_inside_home", f"~\\//{evil_outside_rel}"),
    ):
        proc_pos = subprocess.run(
            [sys.executable, "-P", "./scripts/pact-hook.py", "--event", "PreToolUse", "--config", pos_cfg],
            input=r53_pretool_stdin,
            capture_output=True,
            text=True,
            cwd=str(shim_dir),
            env=broken_env,
            timeout=15,
        )
        assert proc_pos.returncode == 0, (pos_label, proc_pos.stderr)
        assert "simulated broken pact_harness" in proc_pos.stderr, (pos_label, proc_pos.stderr)
        assert json.loads(proc_pos.stdout.strip()) == {"decision": "allow"}, (
            pos_label,
            proc_pos.stdout,
        )

    # Trailing-space backslash-tilde symlink still denied in broken-import shim
    sym_bs_space = fake_home / "sym-bs "
    sym_bs_space.symlink_to(outside_dir, target_is_directory=True)
    proc_sym_bs = subprocess.run(
        [
            sys.executable,
            "-P",
            "./scripts/pact-hook.py",
            "--event",
            "PreToolUse",
            "--config",
            str(home_off_cfg),
            "--state-root",
            "~\\sym-bs ",
        ],
        input=r53_pretool_stdin,
        capture_output=True,
        text=True,
        cwd=str(shim_dir),
        env=broken_env,
        timeout=15,
    )
    assert proc_sym_bs.returncode == 0, proc_sym_bs.stderr
    assert "simulated broken pact_harness" in proc_sym_bs.stderr
    sym_bs_resp = json.loads(proc_sym_bs.stdout.strip())
    assert sym_bs_resp["decision"] == "deny", sym_bs_resp
    assert "symlink" in sym_bs_resp["reason"].lower(), sym_bs_resp

    # 4) R54-C-S1: explicit env= and home= are forwarded across every tilde expansion in
    #    resolve_plugin_target, preflight_install_destination, install_antigravity, and
    #    preserved pact-config.json parsing (zero split across ambient os.environ["HOME"]).
    wrong_home = tmp_path / "r54-wrong-home"
    wrong_home.mkdir()
    sandbox_home = tmp_path / "r54-sandbox-home"
    sandbox_home.mkdir(mode=0o700)
    sandbox_home.chmod(0o700)

    # (a) Ambient HOME=/wrong_home with explicit env={"HOME": "/sandbox"} keeps plugin dir,
    #     pact-config.json stateRoot, and mcp_config.json strictly inside /sandbox.
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(wrong_home))
        preflight_install_destination(
            scope="global",
            antigravity_home="~/agy",
            explicit_state_root="~/my-state",
            env={"HOME": str(sandbox_home)},
        )
        res_sb = install_antigravity(
            source,
            antigravity_home="~/agy",
            state_root="~/my-state",
            include_skills=False,
            env={"HOME": str(sandbox_home)},
        )
        expected_sb_state = sandbox_home / "my-state"
        assert res_sb.plugin_dir == sandbox_home / "agy" / "plugins" / PLUGIN_NAME
        assert res_sb.state_root == expected_sb_state
        sb_cfg = json.loads(res_sb.config_path.read_text(encoding="utf-8"))
        assert sb_cfg["stateRoot"] == str(expected_sb_state)
        assert res_sb.mcp_config_path is not None
        sb_mcp = json.loads(res_sb.mcp_config_path.read_text(encoding="utf-8"))["mcpServers"][
            "pact"
        ]
        assert sb_mcp["env"]["PACT_HOME"] == str(expected_sb_state)
        assert sb_mcp["env"]["CLAUDE_CONFIG_DIR"] == str(expected_sb_state)
        sr_idx = sb_mcp["args"].index("--state-root")
        assert sb_mcp["args"][sr_idx + 1] == str(expected_sb_state)
        assert not any(wrong_home.iterdir())

        # Preserved tilde stateRoot & warmSocket in pact-config.json also honor explicit env=
        sb_cfg["stateRoot"] = "~/reinstall-state"
        sb_cfg["warmSocket"] = "~/reinstall.sock"
        res_sb.config_path.write_text(json.dumps(sb_cfg, indent=2) + "\n", encoding="utf-8")
        pf_state = preflight_install_destination(
            scope="global",
            antigravity_home="~/agy",
            include_skills=False,
            env={"HOME": str(sandbox_home)},
        )
        assert pf_state == sandbox_home / "reinstall-state"
        res_sb_re = install_antigravity(
            source,
            antigravity_home="~/agy",
            include_skills=False,
            env={"HOME": str(sandbox_home)},
        )
        assert res_sb_re.state_root == sandbox_home / "reinstall-state"
        assert res_sb_re.warm_socket == sandbox_home / "reinstall.sock"
        assert not any(wrong_home.iterdir())

    # (b) Ambient HOME="" with explicit env={"HOME": "/sandbox"} and tilde plugin_root/state_root
    #     succeeds cleanly inside /sandbox without touching ambient HOME.
    sandbox_plugin_link = sandbox_home / "my-pact"
    sandbox_plugin_link.symlink_to(source, target_is_directory=True)
    with monkeypatch.context() as mp:
        mp.setenv("HOME", "")
        preflight_install_destination(
            scope="global",
            antigravity_home="~/agy-empty-env",
            explicit_state_root="~/state-empty-env",
            plugin_root=Path("~/my-pact"),
            include_skills=False,
            env={"HOME": str(sandbox_home)},
        )
        res_empty = install_antigravity(
            Path("~/my-pact"),
            antigravity_home="~/agy-empty-env",
            state_root="~/state-empty-env",
            include_skills=False,
            env={"HOME": str(sandbox_home)},
        )
        assert res_empty.plugin_dir == sandbox_home / "agy-empty-env" / "plugins" / PLUGIN_NAME
        assert res_empty.state_root == sandbox_home / "state-empty-env"

    # (c) resolve_plugin_target() honors explicit home= for both global antigravity_home and workspace target
    with monkeypatch.context() as mp:
        mp.setenv("HOME", "")
        assert resolve_plugin_target(
            scope="global",
            antigravity_home="~/agy",
            home=sandbox_home,
        ) == sandbox_home / "agy" / "plugins" / PLUGIN_NAME
        assert resolve_plugin_target(
            scope="workspace",
            target="~/proj",
            home=sandbox_home,
        ) == sandbox_home / "proj" / ".agents" / "plugins" / PLUGIN_NAME


def test_v4912_review_scratch_unbundled_and_skill_split_invariants(tmp_path: Path) -> None:
    """C5 / D-08 / D-09 / D-11: unbundled review_scratch.py refs, sweep, spawn-flag note, and 11 splits."""
    source = pin_plugin_root()

    global_home = tmp_path / "agy-v4912-global"
    global_state = tmp_path / "state-v4912-global"
    global_res = install_antigravity(
        source,
        scope="global",
        antigravity_home=global_home,
        state_root=global_state,
    )

    ws_dir = tmp_path / "ws-v4912"
    ws_dir.mkdir(parents=True, exist_ok=True)
    ws_res = install_antigravity(source, scope="workspace", target=ws_dir)

    expected_spawn_flag_note = (
        "Antigravity's `invoke_subagent` schema has no `run_in_background` parameter; per "
        "upstream PACT v4.9.12's spawn-flag schema rule, omit `run_in_background` on Antigravity."
    )
    review_scratch_cmds = ("pact-pause", "pact-refresh", "pact-peer-review", "pact-wrap-up")

    for scope_label, res, expected_script_ref in (
        ("global", global_res, "{plugin_root}/scripts/review_scratch.py"),
        ("workspace", ws_res, "${PACT_PLUGIN_ROOT}/scripts/review_scratch.py"),
    ):
        pdir = res.plugin_dir
        assert not (pdir / "scripts" / "review_scratch.py").exists(), scope_label

        # Rules file stays well below 24,000 B; orchestrator carries v4.9.12 spawn-flag note.
        rules_bytes = res.rules_path.read_bytes()
        assert len(rules_bytes) <= MAX_RULE_BYTES, (scope_label, len(rules_bytes))
        orch_md = (pdir / "agents" / "pact-orchestrator.md").read_text(encoding="utf-8")
        assert expected_spawn_flag_note in orch_md, scope_label

        # Exact 11 wrapped skills (4 vendored + 7 commands), 0 full-skill.md, 0 symlinks, all <= 24KB.
        manifest = json.loads((pdir / MANIFEST_NAME).read_text(encoding="utf-8"))
        assert len(manifest["wrappedVendoredSkillNames"]) == 4, scope_label
        assert len(manifest["wrappedSkillNames"]) == 11, (scope_label, manifest["wrappedSkillNames"])
        assert list((pdir / "skills").glob("*/references/full-skill.md")) == [], scope_label
        symlinks = [p for p in pdir.rglob("*") if p.is_symlink()]
        assert symlinks == [], (scope_label, symlinks)
        for skill_md in sorted((pdir / "skills").glob("*/SKILL.md")):
            assert skill_md.stat().st_size <= MAX_SKILL_BODY_BYTES, (scope_label, skill_md)

        # D-08: pause, refresh, peer-review, wrap-up reference unbundled scripts/review_scratch.py
        # (plus Portable workspace note on workspace installs), and wrap-up carries v4.9.12 sweep.
        for cmd in review_scratch_cmds:
            skill_text = (pdir / "skills" / cmd / "SKILL.md").read_text(encoding="utf-8")
            full_ref = pdir / "skills" / cmd / "references" / "full.md"
            active_body = full_ref.read_text(encoding="utf-8") if full_ref.is_file() else skill_text
            assert expected_script_ref in active_body, (scope_label, cmd)
            if scope_label == "workspace":
                assert "Portable workspace note" in skill_text, cmd
            if cmd == "pact-wrap-up":
                assert f'{expected_script_ref}" sweep' in active_body, scope_label
