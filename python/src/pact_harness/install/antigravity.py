"""Install and uninstall PACT as a native Antigravity plugin.

Location: python/src/pact_harness/install/antigravity.py
Summary: Installs, updates, and uninstalls PACT as a native Antigravity plugin
         under global (~/.gemini/config/plugins/pact/) or workspace
         (<target>/.agents/plugins/pact/) plugin roots, enforcing ancestor
         symlink containment, strict manifest validation, role-scoped agent
         tools, and Antigravity's 24,000-byte SKILL.md body budget.
Used by: pact_harness.cli (_cmd_install_antigravity, _cmd_uninstall_antigravity),
         pact_harness.install, and pact_harness.state_contract.

Runtime plugin discovery in Antigravity loads ``hooks.json`` strictly from the
plugin root (never ``hooks/hooks.json``), uses flat handler lists for
``SessionStart``, ``PreInvocation``, and ``Stop``, and grouped matcher objects
for ``PreToolUse`` and ``PostToolUse``.
"""

from __future__ import annotations

import datetime as _datetime
import errno
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import __version__
from ..adapters.antigravity_bridge import (
    DEFAULT_ENFORCE_GATES,
    DEFAULT_MODE,
    DEFAULT_ROLE,
    INCOMPATIBLE_ENFORCE_GATES,
    MATRIX_GATE_IDS,
)
from ..errors import PactHarnessError, VendorError
from ..paths import find_harness_root
from ..playbook.compile import PlaybookError, compile_playbook, split_frontmatter
from ..playbook.model import Command, Persona
from ..vendor import load_pin
from .generic import vendored_skills
from .modes import MODES

MANIFEST_NAME = ".pact-antigravity.json"
PLUGIN_NAME = "pact"
CONFIG_NAME = "pact-config.json"
LOGO_REL_PATH = "assets/logo.svg"
MAX_RULE_BYTES = 24000
MAX_SKILL_BODY_BYTES = 24000
MAX_MANIFEST_BYTES = 262144
MAX_CONFIG_BYTES = 262144
SCHEMA_VERSION = 1

_VALID_SCOPES: frozenset[str] = frozenset({"global", "workspace"})
_VALID_ROLES: frozenset[str] = frozenset({"lead", "unknown"})
_MODES = MODES

_SAFE_ENTRY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_IGNORED_VENDORED_METADATA_FILES: frozenset[str] = frozenset({".DS_Store"})
_MACOS_ROOT_SYMLINKS: frozenset[Path] = frozenset(
    {Path("/tmp"), Path("/var"), Path("/etc")}
)

#: Least-privilege active Antigravity built-in tool grants for generated agent
#: frontmatter. Omitting ``tools:`` on Antigravity restricts an agent to a small
#: read-only default set; omitting ``commandExecutionPolicy:`` lets Antigravity
#: honor the user's configured host confirmation policy instead of forcing auto.
_ORCHESTRATOR_TOOLS: tuple[str, ...] = (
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
)

#: Strictly read-only reviewer/observer personas (BLK-09): never granted
#: write_file, edit_file, run_command, or manage_task.
_READ_ONLY_REVIEWER_ROLES: frozenset[str] = frozenset(
    {"pact-auditor", "pact-security-engineer"}
)
_READ_ONLY_REVIEWER_TOOLS: tuple[str, ...] = (
    "read_file",
    "search_web",
    "send_message",
    "ask_question",
)
_MUTATING_OR_SHELL_TOOLS: frozenset[str] = frozenset(
    {"write_file", "edit_file", "run_command", "manage_task"}
)

_SPECIALIST_TOOLS: tuple[str, ...] = (
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "search_web",
    "send_message",
    "ask_question",
)

#: Map canonical Claude Code tool names (when declared in upstream agent
#: frontmatter ``tools:``) onto active Antigravity built-in tools.
_CANONICAL_TO_ANTIGRAVITY_TOOLS: dict[str, tuple[str, ...]] = {
    "Read": ("read_file",),
    "Write": ("write_file",),
    "Edit": ("edit_file",),
    "Bash": ("run_command", "manage_task"),
    "Glob": ("read_file",),
    "Grep": ("read_file",),
    "WebSearch": ("search_web",),
    "WebFetch": ("search_web",),
    "Agent": ("invoke_subagent",),
    "SendMessage": ("send_message",),
    "AskUserQuestion": ("ask_question",),
    "Skill": ("read_file",),
}

_CLAUDE_ORCHESTRATOR_INVOKE = "claude --agent PACT:pact-orchestrator"
_ANTIGRAVITY_ORCHESTRATOR_INVOKE = "agy --agent pact-orchestrator"

_DEFAULT_ORCHESTRATOR_NOTES = (
    "Platform notes (Antigravity — Tier T2):\n"
    "- Active Antigravity tool mapping: Bash->run_command (and manage_task with "
    'Action="send_input"), Edit->edit_file, Write->write_file, Read->read_file, '
    "Glob/Grep->run_command or read_file, WebSearch/WebFetch->search_web, "
    "Agent->invoke_subagent (pact-orchestrator also has define_subagent to declare "
    "dynamic subagent templates), "
    "SendMessage->send_message, AskUserQuestion->ask_question, "
    "Skill->/<skill> or read_file on SKILL.md (and references/full.md when split).\n"
    "- ToolSearch does not exist on Antigravity; all tools are already loaded.\n"
    "- Run /pact-bootstrap at session start. Launch specialists via invoke_subagent.\n"
    "- Honest T2 limits: no SessionEnd, SubagentStart/Stop, TeammateIdle, "
    "TaskCompleted, or Pre/PostCompact hooks; no native task board; PostToolUse "
    "does not receive tool output."
)

#: Minimal self-contained SVG plugin icon bundled at ``assets/logo.svg`` (FUT-04).
_PACT_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">\n'
    '  <rect width="64" height="64" rx="14" fill="#182230"/>\n'
    '  <path d="M16 18h20a10 10 0 0 1 0 20H24v8h-8V18zm8 8v4h12a2 2 0 0 0 0-4H24z" fill="#4FD1C5"/>\n'
    '  <circle cx="46" cy="44" r="6" fill="#F6AD55"/>\n'
    '</svg>\n'
)

#: Wrapped SKILL.md body target (well under Antigravity's 24,000-byte body cap).
_WRAPPED_EXCERPT_MAX_BYTES = 1800
_WRAPPED_MAX_HEADINGS = 40


class AntigravityInstallError(PactHarnessError):
    """The Antigravity plugin could not be installed or uninstalled."""


@dataclass(frozen=True, slots=True)
class AntigravityInstallResult:
    """What the Antigravity plugin installer created or updated."""

    scope: str
    plugin_dir: Path
    config_path: Path
    hooks_path: Path
    mcp_config_path: Path | None
    rules_path: Path
    mode: str
    enforce_gates: tuple[str, ...]
    default_role: str
    gates: Mapping[str, str] = field(default_factory=dict)
    state_root: Path | None = None
    warm_socket: Path | None = None
    agents: tuple[str, ...] = ()
    command_skills: tuple[str, ...] = ()
    vendored_skills: tuple[str, ...] = ()
    skipped_skills: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """A JSON-shaped view for the CLI."""
        return {
            "scope": self.scope,
            "plugin_dir": str(self.plugin_dir),
            "config_path": str(self.config_path),
            "hooks_path": str(self.hooks_path),
            "mcp_config_path": (
                str(self.mcp_config_path) if self.mcp_config_path is not None else None
            ),
            "rules_path": str(self.rules_path),
            "mode": self.mode,
            "enforce_gates": list(self.enforce_gates),
            "gates": dict(sorted(self.gates.items())),
            "default_role": self.default_role,
            "state_root": str(self.state_root) if self.state_root is not None else None,
            "warm_socket": str(self.warm_socket) if self.warm_socket is not None else None,
            "agents": list(self.agents),
            "command_skills": list(self.command_skills),
            "vendored_skills": list(self.vendored_skills),
            "skipped_skills": list(self.skipped_skills),
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class AntigravityUninstallResult:
    """What the Antigravity plugin uninstaller removed."""

    scope: str
    plugin_dir: Path
    removed: bool
    manifest: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """A JSON-shaped view for the CLI."""
        return {
            "scope": self.scope,
            "plugin_dir": str(self.plugin_dir),
            "removed": self.removed,
            "manifest": dict(self.manifest),
            "notes": list(self.notes),
        }


def resolve_antigravity_home(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the global Antigravity configuration root.

    Honours ``ANTIGRAVITY_CONFIG_DIR`` (expanding ``~``), otherwise defaults to
    ``<home>/.gemini/config``.
    """
    environ = os.environ if env is None else env
    override = (environ.get("ANTIGRAVITY_CONFIG_DIR") or "").strip()
    resolved_home = Path.home() if home is None else Path(home)
    if override == "~":
        return resolved_home
    if override.startswith("~/"):
        return resolved_home / override[2:]
    if override:
        return Path(override).expanduser()
    return resolved_home / ".gemini" / "config"


def _resolve_base_and_destination(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> tuple[Path, Path, tuple[str, ...]]:
    """Resolve ``(base, destination, relative_components)`` for one scope."""
    if scope not in _VALID_SCOPES:
        raise AntigravityInstallError(
            f"scope must be one of {sorted(_VALID_SCOPES)}, got {scope!r}"
        )
    if scope == "global":
        if antigravity_home is not None:
            base = Path(antigravity_home).expanduser()
        else:
            base = resolve_antigravity_home(env=env, home=home)
        rel_parts = ("plugins", PLUGIN_NAME)
        return base, base / "plugins" / PLUGIN_NAME, rel_parts
    workspace = Path(target or ".").expanduser()
    rel_parts = (".agents", "plugins", PLUGIN_NAME)
    return workspace, workspace / ".agents" / "plugins" / PLUGIN_NAME, rel_parts


def resolve_plugin_target(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the destination directory for the Antigravity plugin."""
    _, destination, _ = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    return destination


def _detect_checkout_src() -> Path | None:
    """Detect the checkout's ``python/src`` directory so shims work outside a venv."""
    harness_root = find_harness_root()
    if harness_root is not None:
        candidate = (harness_root / "python" / "src").resolve()
        if (candidate / "pact_harness" / "__init__.py").is_file():
            return candidate
    package_src = Path(__file__).resolve().parents[2]
    if package_src.name == "src" and (package_src / "pact_harness" / "__init__.py").is_file():
        return package_src
    return None


def _known_gate_ids() -> frozenset[str]:
    """Return known vendored PACT gate IDs from the gate matrix or bridge fallback."""
    from ..conformance.gates import GateMatrixError, harness_matrix_path, load_matrix

    harness_root = find_harness_root()
    if harness_root is None:
        return frozenset(MATRIX_GATE_IDS)
    try:
        matrix = load_matrix(harness_matrix_path(harness_root))
    except GateMatrixError as exc:
        raise AntigravityInstallError(f"gate matrix unreadable: {exc}") from exc
    return frozenset(row.gate for row in matrix.gates())


def _normalize_enforce_gates(gates: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in gates:
        if not isinstance(raw, str) or not raw.strip():
            raise AntigravityInstallError(
                f"enforce gate must be a non-empty string, got {raw!r}"
            )
        gate = raw.strip()
        if gate not in seen:
            seen.add(gate)
            normalized.append(gate)
    return tuple(normalized)


def _validate_safe_entry_name(name: str, label: str) -> str:
    """Validate one top-level skill/agent/command name against a strict allowlist."""
    if not isinstance(name, str) or not _SAFE_ENTRY_NAME_RE.fullmatch(name):
        raise AntigravityInstallError(f"unsafe {label} name: {name!r}")
    return name


def _validate_safe_asset_name(name: str, label: str) -> str:
    """Validate an internal vendored skill asset name (permits safe dotfiles/underscores)."""
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    ):
        raise AntigravityInstallError(f"unsafe {label} name: {name!r}")
    return name


def _resolve_contained_asset(asset: Path, source_skill_dir: Path) -> Path:
    """Resolve one vendored skill asset and reject symlinks escaping ``source_skill_dir``."""
    resolved_root = source_skill_dir.resolve()
    try:
        resolved_asset = asset.resolve(strict=True)
    except OSError as exc:
        raise AntigravityInstallError(
            f"vendored skill asset {asset} cannot be resolved: {exc}"
        ) from exc
    if not resolved_asset.is_relative_to(resolved_root):
        raise AntigravityInstallError(
            f"vendored skill asset {asset} resolves outside {source_skill_dir} "
            f"({resolved_asset}); refusing escaping symlink"
        )
    return resolved_asset


def _yaml_field(key: str, value: str) -> str:
    """Format one YAML string field safely using only the Python standard library."""
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if "\n" in normalized and normalized.strip():
        indented = "\n".join(f"  {line}" if line else "" for line in normalized.splitlines())
        return f"{key}: |2\n{indented}"
    return f"{key}: {json.dumps(normalized.strip(), ensure_ascii=False)}"


def _render_plugin_json() -> dict[str, Any]:
    return {
        "$schema": "https://antigravity.google/schemas/v1/plugin.json",
        "name": PLUGIN_NAME,
        "displayName": "PACT",
        "version": __version__,
        "description": (
            "PACT multi-agent orchestration framework for Antigravity "
            "(Tier T2 lifecycle hooks, agent personas, skills, and MCP tools)."
        ),
        "logo": LOGO_REL_PATH,
        "license": "MIT",
        "repository": "https://github.com/michael-wojcik/pact-harness",
        "keywords": ["pact", "orchestration", "agents", "guardrails", "workflow"],
    }


def _render_hooks_json(
    interpreter: str,
    shim_path: Path | str | None = None,
) -> dict[str, Any]:
    """Render Antigravity's root ``hooks.json`` using ``<python> -P <abs_shim_path> --event <HookEventName>``."""
    target = str(shim_path) if shim_path is not None else "./scripts/pact-hook.py"
    base_command = f"{shlex.quote(interpreter)} -P {shlex.quote(target)}"

    def _command_for(event_name: str) -> str:
        return f"{base_command} --event {shlex.quote(event_name)}"

    return {
        "pact-harness": {
            "SessionStart": [
                {"type": "command", "command": _command_for("SessionStart"), "timeout": 30},
            ],
            "PreInvocation": [
                {"type": "command", "command": _command_for("PreInvocation"), "timeout": 30},
            ],
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {"type": "command", "command": _command_for("PreToolUse"), "timeout": 60},
                    ],
                },
            ],
            "PostToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {"type": "command", "command": _command_for("PostToolUse"), "timeout": 30},
                    ],
                },
            ],
            "Stop": [
                {"type": "command", "command": _command_for("Stop"), "timeout": 30},
            ],
        }
    }


def _render_hook_shim(checkout_src: Path | None) -> str:
    """Render the executable ``scripts/pact-hook.py`` shim."""
    src_literal = repr(str(checkout_src)) if checkout_src is not None else "None"
    return (
        "#!/usr/bin/env python3\n"
        '"""Antigravity lifecycle hook entrypoint generated by pact install antigravity."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        f"_CHECKOUT_SRC = {src_literal}\n"
        "if _CHECKOUT_SRC and _CHECKOUT_SRC not in sys.path:\n"
        "    sys.path.insert(0, _CHECKOUT_SRC)\n"
        "\n"
        "from pact_harness.adapters.antigravity_bridge import run_cli_hook\n"
        "\n"
        "\n"
        "def _extract_event_hint(argv: list[str]) -> tuple[str | None, list[str]]:\n"
        "    event_hint: str | None = None\n"
        "    remaining: list[str] = []\n"
        "    index = 0\n"
        "    while index < len(argv):\n"
        "        arg = argv[index]\n"
        '        if arg == "--event" and index + 1 < len(argv):\n'
        "            event_hint = argv[index + 1]\n"
        "            index += 2\n"
        "            continue\n"
        '        if arg.startswith("--event="):\n'
        '            event_hint = arg.split("=", 1)[1]\n'
        "            index += 1\n"
        "            continue\n"
        "        remaining.append(arg)\n"
        "        index += 1\n"
        "    return event_hint, remaining\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        '    config_path = Path(__file__).resolve().parent.parent / "pact-config.json"\n'
        "    event_hint, extra_argv = _extract_event_hint(sys.argv[1:])\n"
        "    return int(\n"
        "        run_cli_hook(\n"
        '            ["--config", str(config_path), *extra_argv],\n'
        "            event_hint=event_hint,\n"
        "        )\n"
        "    )\n"
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def _render_mcp_config(
    interpreter: str,
    plugin_root: Path,
    *,
    checkout_src: Path | None = None,
    state_root: Path | None = None,
) -> dict[str, Any]:
    args = [
        "-P",
        "-m",
        "pact_harness",
        "mcp",
        "serve",
        "--adapter",
        "antigravity",
        "--plugin-root",
        str(plugin_root),
    ]
    if state_root is not None:
        args.extend(["--state-root", str(state_root)])
    server: dict[str, Any] = {
        "command": interpreter,
        "args": args,
    }
    if checkout_src is not None:
        server["env"] = {"PYTHONPATH": str(checkout_src)}
    return {"mcpServers": {"pact": server}}


def _compute_coverage_counts(
    plugin_root: Path,
) -> tuple[int, int, int, int, int, int]:
    """Derive live module-applicability and registration-coverage counts for rules/AGENTS.md."""
    from ..adapters.registry import get_adapter
    from ..capabilities import applicability_for
    from ..conformance.coverage import (
        DECLARE_UNSUPPORTED,
        EMITTED,
        evaluate_coverage,
        read_antigravity_inventory,
    )

    declared = get_adapter("antigravity").capabilities
    app_rows = applicability_for(plugin_root, declared)
    run_modules = sum(1 for row in app_rows if row.applies == "run")
    disabled_modules = sum(1 for row in app_rows if row.applies == "disable")
    total_modules = len(app_rows)

    report = evaluate_coverage(plugin_root, "antigravity", read_antigravity_inventory())
    reachable_regs = sum(1 for row in report.rows if row.verdict == EMITTED)
    unsupported_regs = sum(1 for row in report.rows if row.verdict == DECLARE_UNSUPPORTED)
    total_regs = report.registrations
    return (
        run_modules,
        disabled_modules,
        total_modules,
        reachable_regs,
        unsupported_regs,
        total_regs,
    )


def _render_rules_md(
    *,
    mode: str,
    enforce_gates: Sequence[str],
    gates: Mapping[str, str] | None = None,
    default_role: str,
    include_mcp: bool,
    coverage_counts: tuple[int, int, int, int, int, int],
) -> str:
    """Render plain Markdown ``rules/AGENTS.md`` (no YAML frontmatter, <= 24 KB)."""
    (
        run_modules,
        disabled_modules,
        total_modules,
        reachable_regs,
        unsupported_regs,
        total_regs,
    ) = coverage_counts
    enforced_label = ", ".join(enforce_gates) if enforce_gates else "(none)"
    overrides = (
        ", ".join(f"{name}={value}" for name, value in sorted(gates.items()))
        if gates
        else ""
    )
    if mode == "shadow":
        gate_lines = f"- **Enforced gates in shadow mode**: `{enforced_label}`\n"
        if overrides:
            gate_lines += f"- **Per-gate overrides**: `{overrides}`\n"
    elif mode == "enforce":
        override_label = overrides if overrides else "(none)"
        gate_lines = f"- **Auto-pinned / overridden gates**: `{override_label}`\n"
    else:
        gate_lines = "- **Gate enforcement**: disabled (`mode: off`)\n"
        if overrides:
            gate_lines += f"- **Per-gate overrides**: `{overrides}`\n"
    mcp_line = (
        "- **MCP server**: enabled (`pact` in `mcp_config.json`) exposing `pact_gate`, "
        "`pact_event`, `pact_memory_*`, and `pact_journal_*`.\n"
        if include_mcp
        else "- **MCP server**: disabled for this install (`--no-mcp`); re-run without "
        "`--no-mcp` to expose `pact_gate` and memory/journal MCP tools.\n"
    )
    return (
        "# PACT Operating Guide (Antigravity)\n"
        "\n"
        "This workspace or user environment runs the **PACT** multi-agent orchestration\n"
        "framework via the native Antigravity plugin (`adapter: antigravity`, **Tier T2**).\n"
        "\n"
        "## Runtime Configuration\n"
        "\n"
        f"- **Enforcement mode**: `{mode}` (configured in `pact-config.json`)\n"
        f"{gate_lines}"
        f"- **Default hook actor role**: `{default_role}`\n"
        f"{mcp_line}"
        "- **Diagnostics**: run `pact doctor --adapter antigravity` to inspect wired hooks\n"
        "  and the last session activation record.\n"
        "\n"
        "## Starting a PACT Session\n"
        "\n"
        "1. Launch the orchestrator persona with `agy --agent pact-orchestrator`.\n"
        "2. Run `/pact-bootstrap` as your first action to claim the lead role for this\n"
        "   conversation, initialize the session, spawn `pact-secretary`, and surface\n"
        "   any paused work.\n"
        "3. Delegate implementation to the 12 specialist subagents installed under `agents/`\n"
        "   via `invoke_subagent` rather than coding directly as the orchestrator.\n"
        "4. Invoke compiled PACT workflows as slash commands (`/pact-orchestrate`,\n"
        "   `/pact-compact`, `/pact-plan-mode`, `/pact-peer-review`, `/pact-refresh`,\n"
        "   `/pact-pause`, `/pact-wrap-up`, `/pact-next`, `/pact-impact`, `/pact-repact`,\n"
        "   `/pact-pin-memory`, `/pact-prune-memory`) or load domain skills by calling\n"
        "   `read_file` on their `SKILL.md` (and `references/full.md` when split for\n"
        "   Antigravity's 24,000-byte skill limit).\n"
        "\n"
        "## Tool Vocabulary Map\n"
        "\n"
        "PACT personas, protocols, and skills reference canonical Claude Code tool names.\n"
        "Translate them to Antigravity's active built-in tools as follows:\n"
        "\n"
        "| PACT Canonical | Antigravity Active Tool |\n"
        "| :--- | :--- |\n"
        "| `Bash` | `run_command` (and `manage_task` with `Action=\"send_input\"` for running tasks) |\n"
        "| `Edit` | `edit_file` |\n"
        "| `Write` | `write_file` |\n"
        "| `Read` | `read_file` |\n"
        "| `Glob` / `Grep` | `run_command` (for example `find`, `rg`/`grep`) or `read_file` when read-only |\n"
        "| `WebSearch` / `WebFetch` | `search_web` |\n"
        "| `Agent` | `invoke_subagent` (spawns subagents; `pact-orchestrator` also has `define_subagent` for dynamic templates) |\n"
        "| `SendMessage` | `send_message` |\n"
        "| `AskUserQuestion` | `ask_question` |\n"
        "| `Skill` | `/<skill>` slash command or `read_file` on `SKILL.md` (`references/full.md` when split) |\n"
        "\n"
        "`ToolSearch` does not exist on Antigravity — all tools are already loaded; ignore\n"
        "prose instructions asking you to load deferred tools with `ToolSearch`. Read-only\n"
        "reviewers (`pact-auditor`, `pact-security-engineer`) intentionally do not receive\n"
        "`write_file`, `edit_file`, `run_command`, or `manage_task`.\n"
        "\n"
        "## Honest Tier T2 Limits\n"
        "\n"
        "- **Missing lifecycle hooks**: Antigravity `hooks.json` has no `SessionEnd`,\n"
        "  `SubagentStart`, `SubagentStop`, `TeammateIdle`, `TaskCompleted`, `PreCompact`,\n"
        "  or `PostCompact` events, and no native task-board tools (`TaskCreate`/`TaskUpdate`)\n"
        f"  ({run_modules} of {total_modules} vendored hook modules run; {disabled_modules} are "
        f"disabled; {reachable_regs} of {total_regs} registrations are reachable, "
        f"{unsupported_regs} declared unsupported).\n"
        "- **No native task-board hooks**: Coordinate task state explicitly via\n"
        "  `send_message` and session journals rather than relying on `TaskCompleted` or\n"
        "  `TeammateIdle` triggers. Under `--mode enforce`, `dispatch_gate` and\n"
        "  `merge_guard_pre` are auto-pinned to `shadow` unless explicitly opted in via\n"
        "  `--enforce-gate`.\n"
        "- **No subagent lifecycle or compact hooks**: Use `/pact-refresh` or `/pact-pause`\n"
        "  to checkpoint context manually before starting a fresh session.\n"
        "- **`PostToolUse` has no tool output**: Antigravity omits tool stdout/results from\n"
        "  `PostToolUse` stdin and does not accept `injectSteps` on `PostToolUse` stdout.\n"
        "  Visible post-tool notices are queued and delivered on the next `PreInvocation`.\n"
        "  Because `merge_guard_post` cannot read `ask_question` output to mint merge\n"
        "  approval tokens, `merge_guard_pre` is not enforced by default (only\n"
        "  `git_commit_check` is enforced by default in `shadow` mode).\n"
        "- **Actor identity**: Hook stdin omits the active agent name and parent\n"
        "  conversation id; `defaultRole` defaults to `unknown`, `/pact-bootstrap` claims\n"
        "  the lead role for the current conversation, and spawn-window pinning keeps\n"
        "  newly spawned subagents non-lead.\n"
    )


def _tools_for_persona(persona: Persona) -> tuple[str, ...]:
    """Derive least-privilege Antigravity built-in ``tools:`` for one persona.

    When the upstream persona declares explicit ``tools:`` in its frontmatter,
    map those declared canonical tools to active Antigravity equivalents.
    Otherwise assign the role-appropriate least-privilege toolset. Read-only
    reviewer roles (``pact-auditor``, ``pact-security-engineer``) are always
    strictly barred from mutating/shell tools.
    """
    name = persona.name
    is_orchestrator = name == "pact-orchestrator"
    is_read_only = name in _READ_ONLY_REVIEWER_ROLES

    raw_tools = persona.metadata.get("tools")
    declared: list[str] = []
    if isinstance(raw_tools, str) and raw_tools.strip():
        declared = [item.strip() for item in raw_tools.split(",") if item.strip()]
    elif isinstance(raw_tools, (list, tuple)):
        declared = [
            str(item).strip()
            for item in raw_tools
            if isinstance(item, str) and item.strip()
        ]

    if declared:
        mapped: list[str] = []
        seen: set[str] = set()
        for tool in declared:
            candidates = _CANONICAL_TO_ANTIGRAVITY_TOOLS.get(tool, ())
            for agy_tool in candidates:
                if is_read_only and agy_tool in _MUTATING_OR_SHELL_TOOLS:
                    continue
                if agy_tool not in seen:
                    seen.add(agy_tool)
                    mapped.append(agy_tool)
            if is_orchestrator and tool == "Agent" and "define_subagent" not in seen:
                seen.add("define_subagent")
                mapped.append("define_subagent")
        for required_comm in ("send_message", "ask_question"):
            if required_comm not in seen:
                seen.add(required_comm)
                mapped.append(required_comm)
        if mapped:
            return tuple(mapped)

    if is_orchestrator:
        return _ORCHESTRATOR_TOOLS
    if is_read_only:
        return _READ_ONLY_REVIEWER_TOOLS
    return _SPECIALIST_TOOLS


def _render_agent_md(persona: Persona, *, platform_notes: str = "") -> str:
    """Render one Antigravity ``agents/<name>.md`` with valid YAML frontmatter."""
    name = _validate_safe_entry_name(persona.name, "agent")
    is_orchestrator = name == "pact-orchestrator"
    description = persona.description.strip() or f"PACT {name} persona"
    if is_orchestrator:
        description = description.replace(
            _CLAUDE_ORCHESTRATOR_INVOKE,
            _ANTIGRAVITY_ORCHESTRATOR_INVOKE,
        )
    tools = _tools_for_persona(persona)
    header = [
        "---",
        _yaml_field("name", name),
        _yaml_field("description", description),
        "model: inherit",
        f"mainAgent: {'true' if is_orchestrator else 'false'}",
        f"subagent: {'false' if is_orchestrator else 'true'}",
        "tools:",
        *(f"  - {tool}" for tool in tools),
        "inheritMcp: true",
        "inheritCustomizations: true",
        "---",
    ]
    body = persona.body.lstrip("\n")
    if is_orchestrator:
        notes_block = platform_notes.strip() or _DEFAULT_ORCHESTRATOR_NOTES
        body = f"{notes_block}\n\n{body}"
    if body and not body.endswith("\n"):
        body += "\n"
    return "\n".join(header) + "\n\n" + body


def _extract_skill_outline(full_body: str) -> tuple[str | None, str, list[str]]:
    """Extract (title_heading, short_excerpt, section_headings) from a skill body."""
    title: str | None = None
    excerpt_lines: list[str] = []
    excerpt_bytes = 0
    in_code_fence = False
    headings: list[str] = []
    collecting_excerpt = True

    for raw_line in full_body.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            collecting_excerpt = False
            continue
        if in_code_fence:
            continue
        if stripped.startswith("# ") and title is None:
            title = stripped
            continue
        if stripped.startswith("## "):
            collecting_excerpt = False
            if len(headings) < _WRAPPED_MAX_HEADINGS:
                headings.append(stripped[3:].strip())
            continue
        if collecting_excerpt:
            if not stripped and not excerpt_lines:
                continue
            line_bytes = len((raw_line + "\n").encode("utf-8"))
            if excerpt_bytes + line_bytes > _WRAPPED_EXCERPT_MAX_BYTES:
                collecting_excerpt = False
                continue
            excerpt_lines.append(raw_line)
            excerpt_bytes += line_bytes

    excerpt = "\n".join(excerpt_lines).strip()
    return title, excerpt, headings


def _render_wrapped_skill_md(
    *,
    name: str,
    description: str,
    full_body: str,
    full_ref_rel: str,
    full_ref_abs: Path,
) -> str:
    """Render a concise ``<= MAX_SKILL_BODY_BYTES`` wrapper pointing to ``references/full.md``."""
    safe_name = _validate_safe_entry_name(name, "skill")
    clean_desc = description.strip() or f"PACT {safe_name} skill"
    header = [
        "---",
        _yaml_field("name", safe_name),
        _yaml_field("description", clean_desc),
        "---",
    ]
    title, excerpt, headings = _extract_skill_outline(full_body)
    heading_line = title or f"# {safe_name}"
    body_bytes = len(full_body.encode("utf-8"))

    parts: list[str] = [
        heading_line,
        "",
        (
            f"> **Full instructions ({body_bytes:,} bytes)**: This skill exceeds "
            f"Antigravity's {MAX_SKILL_BODY_BYTES:,}-byte inline `SKILL.md` body limit. "
            f"Before executing this workflow or applying this skill, call `read_file` on "
            f"`{full_ref_rel}` in this skill directory (`{full_ref_abs}`) to read the "
            "complete instructions."
        ),
    ]
    if excerpt:
        parts.extend(["", "## Overview", "", excerpt])
    if headings:
        parts.extend(["", "## Sections in Full Reference", ""])
        parts.extend(f"- {heading}" for heading in headings)

    body = "\n".join(parts).rstrip() + "\n"
    if len(body.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
        minimal = (
            f"{heading_line}\n\n"
            f"Call `read_file` on `{full_ref_rel}` (`{full_ref_abs}`) in this skill "
            "directory for the full instructions.\n"
        )
        body = minimal
    return "\n".join(header) + "\n\n" + body


def _render_command_skill_md(command: Command) -> tuple[str, str | None]:
    """Render one compiled PACT command as ``(skill_md, full_ref_body_or_none)``."""
    name = _validate_safe_entry_name(command.name, "command skill")
    description = command.description.strip() or f"PACT {name} command"
    body = command.body.lstrip("\n")
    if body and not body.endswith("\n"):
        body += "\n"
    if len(body.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
        return "", body
    header = [
        "---",
        _yaml_field("name", name),
        _yaml_field("description", description),
        "---",
    ]
    return "\n".join(header) + "\n\n" + body, None


def _is_owned_skill_link(link: Path, roots: Sequence[Path]) -> bool:
    """Whether ``link`` is a symlink pointing inside one of our vendored skills trees."""
    if not link.is_symlink():
        return False
    try:
        resolved = link.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to((root / "skills").resolve())
            return True
        except (OSError, ValueError):
            continue
    return False


def _is_owned_wrapped_vendored_dir(
    skill_path: Path,
    skill_name: str,
    previous_wrapped: set[str],
    roots: Sequence[Path],
) -> bool:
    """Whether ``skill_path`` is a wrapped vendored skill directory created by this installer."""
    if skill_name not in previous_wrapped:
        return False
    if skill_path.is_symlink() or not skill_path.is_dir():
        return False
    refs_dir = skill_path / "references"
    if refs_dir.is_symlink() or not refs_dir.is_dir():
        return False
    for candidate_name in ("full.md", "full-skill.md"):
        candidate = refs_dir / candidate_name
        if candidate.is_symlink() and _is_owned_skill_link(candidate, roots):
            return True
    return False


def _assert_not_symlink(path: Path, label: str = "path") -> None:
    """Refuse any symlink (including dangling symlinks) at ``path``."""
    if path.is_symlink():
        raise AntigravityInstallError(
            f"{path} is a symlink; refusing to modify a symlinked {label}"
        )


def _assert_non_symlink_config_path(path: Path, field_name: str) -> None:
    """Refuse symlinks at ``path`` or any non-OS-root ancestor of ``path``."""
    for candidate in (path, *path.parents):
        if candidate in _MACOS_ROOT_SYMLINKS or candidate == Path(candidate.anchor):
            break
        if candidate.is_symlink():
            raise AntigravityInstallError(
                f"configured {field_name} path {path} traverses symlink {candidate}; "
                "refusing symlinked path (pass --reset to clear)"
            )


def _assert_contained_destination(
    base: Path,
    rel_parts: tuple[str, ...],
    *,
    action: str,
) -> Path:
    """Refuse any symlinked ancestor between ``base`` and ``destination`` and enforce containment."""
    current = base
    for part in rel_parts:
        current = current / part
        if current.is_symlink():
            raise AntigravityInstallError(
                f"{current} is a symlink; refusing to {action} through a symlinked path"
            )
        if current.exists() and not current.is_dir():
            raise AntigravityInstallError(
                f"{current} exists and is not a directory; refusing to {action}"
            )
    try:
        resolved_base = base.resolve()
        resolved_dest = current.resolve()
    except OSError as exc:
        raise AntigravityInstallError(
            f"cannot resolve destination {current}: {exc}"
        ) from exc
    if not resolved_dest.is_relative_to(resolved_base) or resolved_dest == resolved_base:
        raise AntigravityInstallError(
            f"{current} resolves outside {base} ({resolved_dest}); refusing to {action}"
        )
    return current


def _ensure_contained_dirs(base: Path, rel_parts: tuple[str, ...]) -> Path:
    """Create ``base`` and each relative component cleanly, refusing any symlinks."""
    if not base.exists():
        base.mkdir(parents=True, exist_ok=True)
    elif not base.is_dir():
        raise AntigravityInstallError(f"{base} exists and is not a directory")
    current = base
    for part in rel_parts:
        current = current / part
        _ensure_real_dir(current)
    return _assert_contained_destination(base, rel_parts, action="install")


def _assert_absent_or_real_dir(path: Path, label: str) -> None:
    """Ensure ``path`` is either absent or a real non-symlink directory (R06-N4)."""
    _assert_not_symlink(path, label)
    if path.exists() and not path.is_dir():
        raise AntigravityInstallError(
            f"{path} exists and is not a directory; refusing to overwrite {label}"
        )


def _assert_absent_or_non_dir_file(path: Path, label: str) -> None:
    """Ensure ``path`` is not a symlink and not a directory."""
    _assert_not_symlink(path, label)
    if path.exists() and path.is_dir():
        raise AntigravityInstallError(
            f"{path} is a directory; refusing to overwrite {label}"
        )


def _ensure_real_dir(path: Path) -> None:
    """Create ``path`` if missing, refusing symlinks or non-directory entries."""
    _assert_not_symlink(path, "directory")
    if path.exists() and not path.is_dir():
        raise AntigravityInstallError(f"{path} exists and is not a directory")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise AntigravityInstallError(f"{path} is not a real directory")


def _write_text_nofollow(path: Path, text: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text to ``path`` without following symlinks."""
    _assert_not_symlink(path, "file")
    if path.exists() and path.is_dir():
        raise AntigravityInstallError(
            f"{path} is a directory; refusing to overwrite as a file"
        )
    target_mode = mode if mode is not None else 0o644
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    fd_owned = True
    try:
        os.fchmod(fd, target_mode)
        fd_owned = False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
        _assert_not_symlink(path, "file")
        if path.exists() and path.is_dir():
            raise AntigravityInstallError(
                f"{path} is a directory; refusing to overwrite as a file"
            )
        os.replace(tmp_path, path)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _read_regular_json_nofollow(
    path: Path,
    *,
    label: str,
    max_bytes: int,
    hint: str = "",
) -> dict[str, Any]:
    """Read a bounded regular JSON object file without following symlinks."""
    _assert_not_symlink(path, label)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise AntigravityInstallError(
                f"{path} is a symlink; refusing to read symlinked {label}"
            ) from exc
        raise AntigravityInstallError(f"{label} {path} is unreadable ({exc}){hint}") from exc

    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AntigravityInstallError(
                f"{label} {path} is not a regular file; refusing to read{hint}"
            )
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            raw_bytes = handle.read(max_bytes + 1)
    except AntigravityInstallError:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        raise
    except OSError as exc:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        raise AntigravityInstallError(f"{label} {path} is unreadable ({exc}){hint}") from exc

    if len(raw_bytes) > max_bytes:
        raise AntigravityInstallError(
            f"{label} {path} exceeds {max_bytes} bytes; refusing to read{hint}"
        )
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AntigravityInstallError(f"{label} {path} is unreadable ({exc}){hint}") from exc
    if not isinstance(parsed, dict):
        raise AntigravityInstallError(
            f"{label} {path} is not a JSON object{hint}"
        )
    return parsed


def _read_and_validate_manifest(
    manifest_path: Path,
    *,
    expected_scope: str,
) -> dict[str, Any]:
    """Read and strictly validate ``.pact-antigravity.json``."""
    data = _read_regular_json_nofollow(
        manifest_path,
        label="manifest",
        max_bytes=MAX_MANIFEST_BYTES,
        hint="; refusing to modify unverified directory",
    )
    schema_version = data.get("schemaVersion")
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise AntigravityInstallError(
            f"{manifest_path} has invalid schemaVersion {schema_version!r} "
            f"(expected {SCHEMA_VERSION}); refusing unverified directory"
        )
    manifest_scope = data.get("scope")
    if not isinstance(manifest_scope, str) or manifest_scope != expected_scope:
        raise AntigravityInstallError(
            f"{manifest_path} has scope {manifest_scope!r} (expected {expected_scope!r}); "
            "refusing cross-scope operation"
        )
    return data


def _read_existing_config(config_path: Path) -> dict[str, Any]:
    return _read_regular_json_nofollow(
        config_path,
        label="config",
        max_bytes=MAX_CONFIG_BYTES,
        hint="; run `pact install antigravity --reset` to restore the defaults",
    )


def _parse_optional_path_field(
    raw: Mapping[str, Any],
    keys: tuple[str, ...],
    config_path: Path,
) -> Path | None:
    for key in keys:
        if key in raw:
            value = raw[key]
            if value is None:
                return None
            if not isinstance(value, str):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must be a path string or null; "
                    "run `pact install antigravity --reset` to restore the defaults"
                )
            stripped = value.strip()
            return Path(stripped).expanduser() if stripped else None
    return None


def _parse_preserved_config(
    raw: Mapping[str, Any],
    config_path: Path,
    *,
    default_enforce_gates: tuple[str, ...],
) -> tuple[str, tuple[str, ...], dict[str, str], str, Path | None, Path | None, str | None]:
    """Parse an existing ``pact-config.json``, aligned with ``load_bridge_config``."""
    raw_mode = raw.get("mode", DEFAULT_MODE)
    if not isinstance(raw_mode, str) or raw_mode not in _MODES:
        raise AntigravityInstallError(
            f"preserved mode {raw_mode!r} in {config_path.name} is not one of "
            f"{sorted(_MODES)}; run `pact install antigravity --reset` to restore the defaults"
        )

    if "enforceGates" in raw:
        raw_enforce = raw["enforceGates"]
    elif "enforce_gates" in raw:
        raw_enforce = raw["enforce_gates"]
    else:
        raw_enforce = list(default_enforce_gates)

    if raw_enforce is None:
        preserved_enforce: tuple[str, ...] = ()
    elif isinstance(raw_enforce, list) and all(
        isinstance(item, str) and item.strip() for item in raw_enforce
    ):
        preserved_enforce = _normalize_enforce_gates(raw_enforce)
    else:
        raise AntigravityInstallError(
            f"preserved enforceGates in {config_path.name} must be a list of non-empty "
            "strings or null; run `pact install antigravity --reset` to restore the defaults"
        )

    raw_gates = raw.get("gates", {})
    if raw_gates is None:
        raw_gates = {}
    if not isinstance(raw_gates, Mapping):
        raise AntigravityInstallError(
            f"preserved gates in {config_path.name} must be a JSON object or null; "
            "run `pact install antigravity --reset` to restore the defaults"
        )
    preserved_gates: dict[str, str] = {}
    for gate_id, gate_mode in raw_gates.items():
        if (
            not isinstance(gate_id, str)
            or not gate_id.strip()
            or not isinstance(gate_mode, str)
            or gate_mode not in _MODES
        ):
            raise AntigravityInstallError(
                f"preserved gate entry {gate_id!r}: {gate_mode!r} in {config_path.name} "
                f"is invalid (modes: {sorted(_MODES)}); run `pact install antigravity --reset` "
                "to restore the defaults"
            )
        preserved_gates[gate_id.strip()] = gate_mode

    if "defaultRole" in raw:
        raw_role = raw["defaultRole"]
    elif "default_role" in raw:
        raw_role = raw["default_role"]
    else:
        raw_role = DEFAULT_ROLE
    if not isinstance(raw_role, str) or raw_role not in _VALID_ROLES:
        raise AntigravityInstallError(
            f"preserved defaultRole {raw_role!r} in {config_path.name} is not one of "
            f"{sorted(_VALID_ROLES)}; run `pact install antigravity --reset` to restore the defaults"
        )

    preserved_state_root = _parse_optional_path_field(
        raw, ("stateRoot", "state_root"), config_path
    )
    preserved_warm_socket = _parse_optional_path_field(
        raw, ("warmSocket", "warm_socket"), config_path
    )

    raw_python = raw.get("python")
    if raw_python is None:
        preserved_python = None
    elif isinstance(raw_python, str):
        preserved_python = raw_python.strip() or None
    else:
        raise AntigravityInstallError(
            f"preserved python in {config_path.name} must be a string or null; "
            "run `pact install antigravity --reset` to restore the defaults"
        )

    return (
        raw_mode,
        preserved_enforce,
        preserved_gates,
        raw_role,
        preserved_state_root,
        preserved_warm_socket,
        preserved_python,
    )


def _remove_owned_command_skill(cmd_dir: Path, notes: list[str]) -> bool:
    """Remove installer-owned files in a command skill dir; return True if dir removed."""
    if not cmd_dir.is_dir() or cmd_dir.is_symlink():
        return False
    skill_md = cmd_dir / "SKILL.md"
    if skill_md.is_file() and not skill_md.is_symlink():
        skill_md.unlink()
    refs_dir = cmd_dir / "references"
    if refs_dir.is_dir() and not refs_dir.is_symlink():
        full_md = refs_dir / "full.md"
        if full_md.is_file() and not full_md.is_symlink():
            full_md.unlink()
        if not any(refs_dir.iterdir()):
            refs_dir.rmdir()
    if not any(cmd_dir.iterdir()):
        cmd_dir.rmdir()
        return True
    notes.append(
        f"{cmd_dir} contains extra non-installer files; left directory intact"
    )
    return False


def _remove_owned_wrapped_vendored_skill(
    skill_dir: Path,
    source_roots: Sequence[Path],
    notes: list[str],
) -> bool:
    """Remove installer-owned wrapper files/symlinks in a wrapped vendored skill dir."""
    if not skill_dir.is_dir() or skill_dir.is_symlink():
        return False
    skill_md = skill_dir / "SKILL.md"
    if skill_md.is_file() and not skill_md.is_symlink():
        skill_md.unlink()
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir() and not refs_dir.is_symlink():
        for ref_entry in sorted(refs_dir.iterdir()):
            if _is_owned_skill_link(ref_entry, source_roots):
                ref_entry.unlink()
        if not any(refs_dir.iterdir()):
            refs_dir.rmdir()
    for entry in sorted(skill_dir.iterdir()):
        if _is_owned_skill_link(entry, source_roots):
            entry.unlink()
    if not any(skill_dir.iterdir()):
        skill_dir.rmdir()
        return True
    notes.append(
        f"{skill_dir} contains extra non-installer files; left directory intact"
    )
    return False


def _install_wrapped_vendored_skill(
    *,
    source_skill_dir: Path,
    dest_skill_dir: Path,
    skill_name: str,
    frontmatter: Mapping[str, Any],
    body: str,
    previous_source_roots: Sequence[Path],
    notes: list[str],
) -> None:
    """Populate a wrapped ``skills/<name>/`` dir whose ``SKILL.md`` stays ``<= 24,000`` bytes."""
    _ensure_real_dir(dest_skill_dir)
    refs_dir = dest_skill_dir / "references"
    _ensure_real_dir(refs_dir)

    source_skill_md = (source_skill_dir / "SKILL.md").resolve()
    expected_top_names: set[str] = {"SKILL.md", "references"}
    for child in sorted(source_skill_dir.iterdir()):
        if child.name in ("SKILL.md", "references") or child.name in _IGNORED_VENDORED_METADATA_FILES:
            continue
        child_name = _validate_safe_asset_name(child.name, "vendored skill entry")
        resolved_child = _resolve_contained_asset(child, source_skill_dir)
        expected_top_names.add(child_name)
        link_path = dest_skill_dir / child_name
        if link_path.is_symlink():
            if _is_owned_skill_link(link_path, previous_source_roots):
                link_path.unlink()
            else:
                notes.append(
                    f"{link_path} is a foreign link inside {dest_skill_dir}; left alone"
                )
                continue
        elif link_path.exists():
            notes.append(
                f"{link_path} already exists and is not a link; left alone"
            )
            continue
        link_path.symlink_to(resolved_child, target_is_directory=resolved_child.is_dir())

    source_refs_dir = source_skill_dir / "references"
    expected_ref_names: set[str] = set()
    if source_refs_dir.is_dir() and not source_refs_dir.is_symlink():
        for ref_child in sorted(source_refs_dir.iterdir()):
            if ref_child.name in _IGNORED_VENDORED_METADATA_FILES:
                continue
            ref_name = _validate_safe_asset_name(ref_child.name, "vendored reference")
            resolved_ref = _resolve_contained_asset(ref_child, source_skill_dir)
            expected_ref_names.add(ref_name)
            ref_link = refs_dir / ref_name
            if ref_link.is_symlink():
                if _is_owned_skill_link(ref_link, previous_source_roots):
                    ref_link.unlink()
                else:
                    notes.append(
                        f"{ref_link} is a foreign link inside {refs_dir}; left alone"
                    )
                    continue
            elif ref_link.exists():
                notes.append(f"{ref_link} already exists; left alone")
                continue
            ref_link.symlink_to(resolved_ref, target_is_directory=resolved_ref.is_dir())

    full_ref_name = "full-skill.md" if "full.md" in expected_ref_names else "full.md"
    expected_ref_names.add(full_ref_name)
    full_link = refs_dir / full_ref_name
    if full_link.is_symlink():
        if _is_owned_skill_link(full_link, previous_source_roots):
            full_link.unlink()
        else:
            raise AntigravityInstallError(
                f"{full_link} is a foreign symlink; refusing to overwrite"
            )
    elif full_link.exists():
        raise AntigravityInstallError(
            f"{full_link} already exists and is not an installer-owned symlink; "
            "refusing to overwrite"
        )
    else:
        _assert_not_symlink(full_link, "skill full reference")
    full_link.symlink_to(source_skill_md)

    # Prune stale owned symlinks from previous versions inside dest_skill_dir & refs_dir.
    for existing_ref in sorted(refs_dir.iterdir()):
        if existing_ref.name not in expected_ref_names and _is_owned_skill_link(
            existing_ref, previous_source_roots
        ):
            existing_ref.unlink()
    for existing_top in sorted(dest_skill_dir.iterdir()):
        if existing_top.name not in expected_top_names and _is_owned_skill_link(
            existing_top, previous_source_roots
        ):
            existing_top.unlink()

    declared_name = str(frontmatter.get("name") or skill_name).strip() or skill_name
    declared_desc = (
        str(frontmatter.get("description") or "").strip() or f"PACT {skill_name} skill"
    )
    wrapper_text = _render_wrapped_skill_md(
        name=declared_name,
        description=declared_desc,
        full_body=body,
        full_ref_rel=f"references/{full_ref_name}",
        full_ref_abs=refs_dir.resolve() / full_ref_name,
    )
    _write_text_nofollow(dest_skill_dir / "SKILL.md", wrapper_text)


def _extract_manifest_str_list(manifest: Mapping[str, Any] | None, key: str) -> list[str]:
    if not isinstance(manifest, Mapping):
        return []
    raw = manifest.get(key)
    if not isinstance(raw, list):
        return []
    items: list[str] = []
    for entry in raw:
        if isinstance(entry, str) and entry.strip():
            items.append(entry.strip())
    return items


def _build_manifest_payload(
    *,
    scope: str,
    resolved_plugin_root: Path | str,
    agents: Sequence[str],
    command_skills: Sequence[str],
    vendored_skills_list: Sequence[str],
    wrapped_skills: Sequence[str],
    wrapped_vendored_skills: Sequence[str],
    owned_assets: Sequence[str] = (),
    include_mcp: bool,
    include_skills: bool,
    installed: bool = True,
) -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "scope": scope,
        "installed": installed,
        "sourcePlugin": str(resolved_plugin_root),
        "generatedAt": _datetime.datetime.now(_datetime.timezone.utc).isoformat(),
        "counts": {
            "agents": len(agents),
            "commandSkills": len(command_skills),
            "vendoredSkills": len(vendored_skills_list),
        },
        "agentNames": list(agents),
        "commandSkillNames": list(command_skills),
        "vendoredSkillNames": list(vendored_skills_list),
        "wrappedSkillNames": sorted(set(wrapped_skills)),
        "wrappedVendoredSkillNames": list(wrapped_vendored_skills),
        "ownedAssets": list(owned_assets),
        "includeMcp": include_mcp,
        "includeSkills": include_skills,
    }


def install_antigravity(
    plugin_root: Path,
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    mode: str | None = None,
    enforce_gates: Sequence[str] | None = None,
    default_role: str | None = None,
    reset: bool = False,
    include_mcp: bool = True,
    include_skills: bool = True,
    python: str | None = None,
    state_root: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> AntigravityInstallResult:
    """Install or update PACT as a native Antigravity plugin.

    Global reinstalls preserve ``mode``, ``enforceGates``, ``gates``,
    ``defaultRole``, ``stateRoot``, ``warmSocket``, and pinned ``python`` from
    the existing ``pact-config.json`` unless overridden on the CLI or via
    ``reset=True``. Workspace reinstalls never carry forward any policy field
    from an existing workspace ``pact-config.json``; they always compute fresh
    safe defaults plus explicit CLI arguments.
    """
    source = Path(plugin_root).expanduser()
    if not (source / "hooks" / "hooks.json").is_file():
        raise AntigravityInstallError(
            f"{source} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    resolved_plugin_root = source.resolve()

    if mode is not None and mode not in _MODES:
        raise AntigravityInstallError(
            f"mode must be one of {sorted(_MODES)}, got {mode!r}"
        )
    if default_role is not None and default_role not in _VALID_ROLES:
        raise AntigravityInstallError(
            f"default_role must be one of {sorted(_VALID_ROLES)}, got {default_role!r}"
        )
    normalized_enforce = (
        _normalize_enforce_gates(enforce_gates) if enforce_gates is not None else None
    )

    explicit_state_root: Path | None = None
    if state_root is not None:
        explicit_state_root = Path(state_root).expanduser()
        _assert_non_symlink_config_path(explicit_state_root, "stateRoot")
        if explicit_state_root.exists() and not explicit_state_root.is_dir():
            raise AntigravityInstallError(
                f"stateRoot {explicit_state_root} exists and is not a directory"
            )

    base, destination, rel_parts = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    # BLK-06: verify every intermediate path component and containment BEFORE any read/write.
    destination = _assert_contained_destination(base, rel_parts, action="install")

    manifest_path = destination / MANIFEST_NAME
    _assert_not_symlink(manifest_path, "manifest")

    existing_manifest: dict[str, Any] | None = None
    if manifest_path.exists():
        existing_manifest = _read_and_validate_manifest(
            manifest_path, expected_scope=scope
        )
    elif destination.exists() and any(destination.iterdir()):
        raise AntigravityInstallError(
            f"{destination} is not empty and has no {MANIFEST_NAME}; "
            "refusing to overwrite a directory this installer does not own"
        )

    previous_source_roots: list[Path] = [resolved_plugin_root]
    previous_agent_names: list[str] = []
    previous_command_skills: list[str] = []
    previous_wrapped_vendored: set[str] = set()
    if existing_manifest is not None:
        prev_source = existing_manifest.get("sourcePlugin")
        if isinstance(prev_source, str) and prev_source.strip():
            previous_source_roots.append(Path(prev_source))
        previous_agent_names = _extract_manifest_str_list(existing_manifest, "agentNames")
        previous_command_skills = _extract_manifest_str_list(
            existing_manifest, "commandSkillNames"
        )
        previous_wrapped_vendored = set(
            _extract_manifest_str_list(existing_manifest, "wrappedVendoredSkillNames")
        )

    notes: list[str] = []
    default_mode = str(DEFAULT_MODE)
    default_enforce_gates = tuple(DEFAULT_ENFORCE_GATES)
    default_role_value = str(DEFAULT_ROLE)

    config_path = destination / CONFIG_NAME
    # Refuse symlinked pact-config.json unconditionally — even on --reset or
    # when the symlink is dangling (where Path.exists() returns False).
    _assert_not_symlink(config_path, "config")
    preserved = config_path.exists() and not reset

    effective_warm_socket: Path | None = None
    preserved_python: str | None = None
    prior_mode: str | None = None
    if preserved and scope == "workspace":
        # R02-BLK-02: workspace reinstalls NEVER trust or carry forward ANY
        # policy field from an existing workspace pact-config.json. Always
        # compute fresh safe defaults plus explicit CLI arguments.
        effective_mode = mode if mode is not None else default_mode
        effective_enforce_gates = (
            normalized_enforce if normalized_enforce is not None else default_enforce_gates
        )
        effective_gates: dict[str, str] = {}
        effective_default_role = (
            default_role if default_role is not None else default_role_value
        )
        effective_state_root = explicit_state_root
        try:
            existing_raw = _read_existing_config(config_path)
            (
                existing_mode,
                existing_enforce,
                existing_gates,
                existing_role,
                existing_state_root,
                existing_warm_socket,
                existing_python,
            ) = _parse_preserved_config(
                existing_raw,
                config_path,
                default_enforce_gates=default_enforce_gates,
            )
        except AntigravityInstallError:
            notes.append(
                "workspace reinstall discarded unreadable existing pact-config.json "
                "and applied fresh defaults"
            )
        else:
            discarded_cli: list[str] = []
            discarded_config_only: list[str] = []
            if mode is None and existing_mode != default_mode:
                discarded_cli.append("mode")
            if normalized_enforce is None and existing_enforce != default_enforce_gates:
                discarded_cli.append("enforceGates")
            if default_role is None and existing_role != default_role_value:
                discarded_cli.append("defaultRole")
            if existing_gates:
                discarded_config_only.append("gates")
            if existing_state_root is not None and explicit_state_root is None:
                discarded_config_only.append("stateRoot")
            if existing_warm_socket is not None:
                discarded_config_only.append("warmSocket")
            if (
                existing_python is not None
                and python is None
                and existing_python != sys.executable
            ):
                discarded_config_only.append("python")
            if discarded_cli or discarded_config_only:
                parts: list[str] = []
                if discarded_cli:
                    parts.append(
                        f"{', '.join(discarded_cli)} (pass explicit CLI flags to apply)"
                    )
                if discarded_config_only:
                    parts.append(
                        f"{', '.join(discarded_config_only)} "
                        "(config-only; edit pact-config.json manually if needed)"
                    )
                notes.append(
                    "workspace reinstall did not carry forward existing pact-config.json "
                    f"setting(s): {'; '.join(parts)}"
                )
    elif preserved:
        existing_raw = _read_existing_config(config_path)
        (
            existing_mode,
            existing_enforce,
            existing_gates,
            existing_role,
            existing_state_root,
            existing_warm_socket,
            existing_python,
        ) = _parse_preserved_config(
            existing_raw,
            config_path,
            default_enforce_gates=default_enforce_gates,
        )
        prior_mode = existing_mode
        effective_mode = mode if mode is not None else existing_mode
        if normalized_enforce is not None:
            effective_enforce_gates = normalized_enforce
        elif effective_mode == "off":
            effective_enforce_gates = ()
        else:
            effective_enforce_gates = existing_enforce
        effective_default_role = default_role if default_role is not None else existing_role
        effective_gates = dict(existing_gates)
        if explicit_state_root is not None:
            effective_state_root = explicit_state_root
        elif existing_state_root is not None:
            _assert_non_symlink_config_path(existing_state_root, "stateRoot")
            if existing_state_root.exists() and not existing_state_root.is_dir():
                raise AntigravityInstallError(
                    f"preserved stateRoot {existing_state_root} is not a directory; "
                    "run `pact install antigravity --reset` to restore the defaults"
                )
            effective_state_root = existing_state_root
        else:
            effective_state_root = None

        if existing_warm_socket is not None:
            _assert_non_symlink_config_path(existing_warm_socket, "warmSocket")
            if existing_warm_socket.exists() and existing_warm_socket.is_dir():
                raise AntigravityInstallError(
                    f"preserved warmSocket {existing_warm_socket} is a directory; "
                    "run `pact install antigravity --reset` to restore the defaults"
                )
            effective_warm_socket = existing_warm_socket
        preserved_python = existing_python
    else:
        effective_mode = mode if mode is not None else default_mode
        effective_enforce_gates = (
            normalized_enforce if normalized_enforce is not None else default_enforce_gates
        )
        effective_gates = {}
        effective_default_role = (
            default_role if default_role is not None else default_role_value
        )
        effective_state_root = explicit_state_root

    # Cold r04 N1 / MIN-07: validate any explicit --enforce-gate names before
    # mode == "off" clears effective_enforce_gates so typos never pass silently.
    known_gate_ids = _known_gate_ids()
    if normalized_enforce is not None:
        unknown_explicit = [
            gate for gate in normalized_enforce if gate not in known_gate_ids
        ]
        if unknown_explicit:
            raise AntigravityInstallError(
                f'unknown gate "{unknown_explicit[0]}"; '
                f'known: {", ".join(sorted(known_gate_ids))}'
            )

    if effective_mode == "off":
        effective_enforce_gates = ()

    # R03-BLK-03 & R04-BLK-01: reconcile stale per-gate overrides and enforceGates
    # on explicit mode transitions.
    if mode == "off" and effective_gates:
        cleared_off = sorted(effective_gates)
        effective_gates = {}
        notes.append(
            "--mode off cleared existing per-gate gates override(s): "
            f"{', '.join(cleared_off)}"
        )
    elif mode == "shadow":
        if effective_gates:
            cleared_shadow: list[str] = []
            for gate in list(effective_gates):
                gate_mode = effective_gates[gate]
                if (
                    gate in INCOMPATIBLE_ENFORCE_GATES
                    and gate_mode in ("shadow", "enforce")
                ) or gate_mode == "shadow":
                    effective_gates.pop(gate, None)
                    cleared_shadow.append(gate)
            if cleared_shadow:
                notes.append(
                    "--mode shadow cleared redundant/installer-pinned gates entry(ies): "
                    f"{', '.join(sorted(cleared_shadow))}"
                )
        if normalized_enforce is None:
            removed_incompatible = [
                gate
                for gate in effective_enforce_gates
                if gate in INCOMPATIBLE_ENFORCE_GATES
            ]
            if removed_incompatible:
                effective_enforce_gates = tuple(
                    gate
                    for gate in effective_enforce_gates
                    if gate not in INCOMPATIBLE_ENFORCE_GATES
                )
                notes.append(
                    "--mode shadow removed Tier T2-incompatible gate(s) from enforceGates: "
                    f"{', '.join(removed_incompatible)}"
                )
            if prior_mode == "off" or not effective_enforce_gates:
                if effective_enforce_gates != default_enforce_gates:
                    effective_enforce_gates = default_enforce_gates
                    notes.append(
                        "--mode shadow restored default enforceGates: "
                        f"{', '.join(default_enforce_gates)}"
                    )

    # MIN-07: validate preserved enforce_gates against known vendored gate IDs.
    unknown_gates = [gate for gate in effective_enforce_gates if gate not in known_gate_ids]
    if unknown_gates:
        hint = (
            "; run `pact install antigravity --reset` to restore the defaults"
            if preserved and scope == "global" and enforce_gates is None
            else ""
        )
        raise AntigravityInstallError(
            f'unknown gate "{unknown_gates[0]}"; '
            f'known: {", ".join(sorted(known_gate_ids))}{hint}'
        )

    # BLK-07: explicit CLI --enforce-gate always takes effect over conflicting gates[g].
    if normalized_enforce is not None:
        for gate in normalized_enforce:
            if effective_gates.get(gate) in ("off", "shadow"):
                effective_gates.pop(gate, None)

    # BLK-02 & Cold r02 S2: auto-pin Tier T2-incompatible gates to shadow under
    # --mode enforce unless explicitly opted in via --enforce-gate; persist an
    # explicit opt-in as gates[gate] = "enforce" so plain global reinstalls
    # preserve it instead of re-shadowing.
    if effective_mode == "enforce":
        explicit_opt_in = set(normalized_enforce or ())
        shadowed_t2: list[str] = []
        for incompatible_gate in INCOMPATIBLE_ENFORCE_GATES:
            if incompatible_gate in explicit_opt_in:
                effective_gates[incompatible_gate] = "enforce"
                continue
            if incompatible_gate not in effective_gates:
                effective_gates[incompatible_gate] = "shadow"
            if effective_gates.get(incompatible_gate) == "shadow":
                shadowed_t2.append(incompatible_gate)
        if shadowed_t2:
            notes.append(
                "warning: --mode enforce keeps Tier T2-incompatible gate(s) shadowed: "
                f"{', '.join(shadowed_t2)} (Antigravity lacks a native task board for "
                "dispatch_gate and PostToolUse tool output for merge_guard_pre; pass "
                "--enforce-gate <gate> to opt in explicitly)"
            )

    pact_version = ""
    commit = ""
    harness_root = find_harness_root()
    if harness_root is not None:
        try:
            pin = load_pin(harness_root)
            pact_version = pin.pact_version
            commit = pin.commit
        except VendorError:
            pass

    try:
        playbook = compile_playbook(
            resolved_plugin_root,
            platform="antigravity",
            pact_version=pact_version,
            commit=commit,
        )
    except PlaybookError as exc:
        raise AntigravityInstallError(f"failed to compile playbook: {exc}") from exc

    coverage_counts = _compute_coverage_counts(resolved_plugin_root)
    rules_text = _render_rules_md(
        mode=effective_mode,
        enforce_gates=effective_enforce_gates,
        gates=effective_gates,
        default_role=effective_default_role,
        include_mcp=include_mcp,
        coverage_counts=coverage_counts,
    )
    rules_bytes = len(rules_text.encode("utf-8"))
    if rules_bytes > MAX_RULE_BYTES:
        raise AntigravityInstallError(
            f"generated rules/AGENTS.md is {rules_bytes} UTF-8 bytes, exceeding "
            f"MAX_RULE_BYTES ({MAX_RULE_BYTES})"
        )

    # Pre-flight symlink and type-collision audit on every installer-owned file
    # and subdirectory before writing a single byte so a planted symlink or
    # regular-file collision (R06-N4) cannot corrupt external files or leave a
    # half-written reinstall.
    plugin_json_path = destination / "plugin.json"
    hooks_path = destination / "hooks.json"
    assets_dir = destination / "assets"
    logo_path = assets_dir / "logo.svg"
    scripts_dir = destination / "scripts"
    hook_shim_path = scripts_dir / "pact-hook.py"
    mcp_target_path = destination / "mcp_config.json"
    rules_dir = destination / "rules"
    rules_path = rules_dir / "AGENTS.md"
    agents_dir = destination / "agents"
    skills_dir = destination / "skills"

    for path, label in (
        (manifest_path, "manifest"),
        (config_path, "config"),
        (plugin_json_path, "plugin manifest"),
        (hooks_path, "hooks file"),
        (mcp_target_path, "MCP config"),
    ):
        _assert_absent_or_non_dir_file(path, label)
    for path, label in (
        (assets_dir, "assets directory"),
        (scripts_dir, "scripts directory"),
        (rules_dir, "rules directory"),
        (agents_dir, "agents directory"),
        (skills_dir, "skills directory"),
    ):
        _assert_absent_or_real_dir(path, label)
    if assets_dir.is_dir():
        _assert_absent_or_non_dir_file(logo_path, "plugin logo")
    if scripts_dir.is_dir():
        _assert_absent_or_non_dir_file(hook_shim_path, "hook shim")
    if rules_dir.is_dir():
        _assert_absent_or_non_dir_file(rules_path, "rules file")
    if agents_dir.is_dir():
        for persona in playbook.personas:
            agent_name = _validate_safe_entry_name(persona.name, "agent")
            _assert_absent_or_non_dir_file(agents_dir / f"{agent_name}.md", "agent file")
    command_skill_names: list[str] = [
        _validate_safe_entry_name(command.name, "command skill")
        for command in playbook.commands
    ]
    for prev_cmd in previous_command_skills:
        validated_prev = _validate_safe_entry_name(prev_cmd, "command skill")
        if validated_prev not in command_skill_names:
            command_skill_names.append(validated_prev)
    if skills_dir.is_dir():
        for cmd_name in command_skill_names:
            cmd_dir = skills_dir / cmd_name
            if include_skills:
                _assert_absent_or_real_dir(cmd_dir, "command skill directory")
            else:
                _assert_not_symlink(cmd_dir, "command skill directory")
            if cmd_dir.is_dir():
                _assert_not_symlink(cmd_dir / "SKILL.md", "command skill file")
                cmd_refs = cmd_dir / "references"
                _assert_not_symlink(cmd_refs, "command skill references directory")
                if cmd_refs.is_dir():
                    _assert_not_symlink(cmd_refs / "full.md", "command skill full reference")
        for prev_wrapped_name in sorted(previous_wrapped_vendored):
            validated_wrapped = _validate_safe_entry_name(prev_wrapped_name, "vendored skill")
            wrapped_dir = skills_dir / validated_wrapped
            if _is_owned_wrapped_vendored_dir(
                wrapped_dir, validated_wrapped, previous_wrapped_vendored, previous_source_roots
            ):
                _assert_not_symlink(wrapped_dir / "SKILL.md", "vendored skill wrapper")
                _assert_not_symlink(wrapped_dir / "references", "vendored skill references")

    pinned_python = python or preserved_python or sys.executable
    checkout_src = _detect_checkout_src()

    fresh_install = existing_manifest is None
    destination_existed_before = destination.exists()

    destination = _ensure_contained_dirs(base, rel_parts)
    abs_shim_path = destination.resolve() / "scripts" / "pact-hook.py"

    try:
        # MIN-06: write an initial valid manifest early on fresh installs so a
        # mid-install error can never brick retries, and roll back if needed.
        if fresh_install:
            initial_manifest = _build_manifest_payload(
                scope=scope,
                resolved_plugin_root=resolved_plugin_root,
                agents=(),
                command_skills=(),
                vendored_skills_list=(),
                wrapped_skills=(),
                wrapped_vendored_skills=(),
                include_mcp=include_mcp,
                include_skills=include_skills,
            )
            _write_text_nofollow(
                manifest_path,
                json.dumps(initial_manifest, indent=2, sort_keys=True) + "\n",
            )

        # 1) plugin.json + assets/logo.svg
        _write_text_nofollow(
            plugin_json_path,
            json.dumps(_render_plugin_json(), indent=2) + "\n",
        )
        _ensure_real_dir(assets_dir)
        _write_text_nofollow(logo_path, _PACT_LOGO_SVG)

        # 2) hooks.json at plugin root (NEVER hooks/hooks.json)
        _write_text_nofollow(
            hooks_path,
            json.dumps(_render_hooks_json(pinned_python, abs_shim_path), indent=2) + "\n",
        )

        # 3) scripts/pact-hook.py (executable shim)
        _ensure_real_dir(scripts_dir)
        _write_text_nofollow(hook_shim_path, _render_hook_shim(checkout_src), mode=0o755)

        # 4) pact-config.json
        config_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "mode": effective_mode,
            "enforceGates": list(effective_enforce_gates),
            "gates": dict(sorted(effective_gates.items())),
            "defaultRole": effective_default_role,
            "pluginRoot": str(resolved_plugin_root),
            "python": pinned_python,
        }
        if effective_state_root is not None:
            config_payload["stateRoot"] = str(effective_state_root)
        if effective_warm_socket is not None:
            config_payload["warmSocket"] = str(effective_warm_socket)
        _write_text_nofollow(
            config_path,
            json.dumps(config_payload, indent=2, sort_keys=True) + "\n",
        )

        # 5) mcp_config.json
        mcp_config_path: Path | None = mcp_target_path
        if include_mcp:
            _write_text_nofollow(
                mcp_config_path,
                json.dumps(
                    _render_mcp_config(
                        pinned_python,
                        resolved_plugin_root,
                        checkout_src=checkout_src,
                        state_root=effective_state_root,
                    ),
                    indent=2,
                )
                + "\n",
            )
        else:
            _assert_not_symlink(mcp_config_path, "MCP config")
            if mcp_config_path.is_file():
                mcp_config_path.unlink()
            mcp_config_path = None

        # 6) rules/AGENTS.md (plain Markdown, no YAML frontmatter)
        _ensure_real_dir(rules_dir)
        _write_text_nofollow(rules_path, rules_text)

        # 7) agents/<persona.name>.md (+ prune stale owned agents on upgrade)
        _ensure_real_dir(agents_dir)
        generated_agents: list[str] = []
        for persona in playbook.personas:
            agent_name = _validate_safe_entry_name(persona.name, "agent")
            agent_path = agents_dir / f"{agent_name}.md"
            _write_text_nofollow(
                agent_path,
                _render_agent_md(persona, platform_notes=playbook.platform_notes),
            )
            generated_agents.append(agent_name)
        generated_agent_set = set(generated_agents)
        for prev_agent in previous_agent_names:
            validated_agent = _validate_safe_entry_name(prev_agent, "agent")
            if validated_agent not in generated_agent_set:
                stale_agent = agents_dir / f"{validated_agent}.md"
                if stale_agent.is_file() and not stale_agent.is_symlink():
                    stale_agent.unlink()

        # 8) skills/
        linked_vendored: list[str] = []
        skipped_skills: list[str] = []
        generated_commands: list[str] = []
        wrapped_command_skills: list[str] = []
        wrapped_vendored_skills: list[str] = []

        if include_skills:
            _ensure_real_dir(skills_dir)

            current_vendored_names: set[str] = set()
            for skill_dir in vendored_skills(resolved_plugin_root):
                skill_name = _validate_safe_entry_name(skill_dir.name, "vendored skill")
                current_vendored_names.add(skill_name)
                dest_entry = skills_dir / skill_name
                skill_md_path = skill_dir / "SKILL.md"
                front, body = split_frontmatter(skill_md_path.read_text(encoding="utf-8"))
                needs_wrap = len(body.encode("utf-8")) > MAX_SKILL_BODY_BYTES

                if not needs_wrap:
                    if dest_entry.is_symlink():
                        if _is_owned_skill_link(dest_entry, previous_source_roots):
                            dest_entry.unlink()
                        else:
                            skipped_skills.append(skill_name)
                            notes.append(
                                f"{dest_entry} is a link this installer does not own; left alone"
                            )
                            continue
                    elif dest_entry.exists():
                        if _is_owned_wrapped_vendored_dir(
                            dest_entry,
                            skill_name,
                            previous_wrapped_vendored,
                            previous_source_roots,
                        ):
                            if not _remove_owned_wrapped_vendored_skill(
                                dest_entry, previous_source_roots, notes
                            ):
                                skipped_skills.append(skill_name)
                                continue
                        else:
                            skipped_skills.append(skill_name)
                            notes.append(
                                f"{dest_entry} already exists and is not a link; left alone"
                            )
                            continue
                    dest_entry.symlink_to(skill_dir.resolve(), target_is_directory=True)
                    linked_vendored.append(skill_name)
                else:
                    if dest_entry.is_symlink():
                        if _is_owned_skill_link(dest_entry, previous_source_roots):
                            dest_entry.unlink()
                        else:
                            skipped_skills.append(skill_name)
                            notes.append(
                                f"{dest_entry} is a link this installer does not own; left alone"
                            )
                            continue
                    elif dest_entry.exists():
                        if not _is_owned_wrapped_vendored_dir(
                            dest_entry,
                            skill_name,
                            previous_wrapped_vendored,
                            previous_source_roots,
                        ):
                            skipped_skills.append(skill_name)
                            notes.append(
                                f"{dest_entry} already exists and is not a link; left alone"
                            )
                            continue
                    _install_wrapped_vendored_skill(
                        source_skill_dir=skill_dir,
                        dest_skill_dir=dest_entry,
                        skill_name=skill_name,
                        frontmatter=front,
                        body=body,
                        previous_source_roots=previous_source_roots,
                        notes=notes,
                    )
                    linked_vendored.append(skill_name)
                    wrapped_vendored_skills.append(skill_name)

            # Prune stale vendored skills (symlinks & previously wrapped dirs) on upgrade.
            for prev_wrapped in sorted(previous_wrapped_vendored):
                validated_wrapped = _validate_safe_entry_name(prev_wrapped, "vendored skill")
                if validated_wrapped not in current_vendored_names:
                    stale_wrapped = skills_dir / validated_wrapped
                    if _is_owned_wrapped_vendored_dir(
                        stale_wrapped,
                        validated_wrapped,
                        previous_wrapped_vendored,
                        previous_source_roots,
                    ):
                        _remove_owned_wrapped_vendored_skill(
                            stale_wrapped, previous_source_roots, notes
                        )
            for entry in sorted(skills_dir.iterdir()):
                if entry.name not in current_vendored_names and _is_owned_skill_link(
                    entry, previous_source_roots
                ):
                    entry.unlink()

            current_command_names: set[str] = set()
            for command in playbook.commands:
                cmd_name = _validate_safe_entry_name(command.name, "command skill")
                current_command_names.add(cmd_name)
                cmd_dir = skills_dir / cmd_name
                _ensure_real_dir(cmd_dir)
                rendered_skill_md, full_ref_body = _render_command_skill_md(command)
                if full_ref_body is not None:
                    refs_dir = cmd_dir / "references"
                    _ensure_real_dir(refs_dir)
                    full_ref_path = refs_dir / "full.md"
                    _write_text_nofollow(full_ref_path, full_ref_body)
                    wrapper_md = _render_wrapped_skill_md(
                        name=cmd_name,
                        description=command.description.strip() or f"PACT {cmd_name} command",
                        full_body=full_ref_body,
                        full_ref_rel="references/full.md",
                        full_ref_abs=full_ref_path.resolve(),
                    )
                    _write_text_nofollow(cmd_dir / "SKILL.md", wrapper_md)
                    wrapped_command_skills.append(cmd_name)
                else:
                    _write_text_nofollow(cmd_dir / "SKILL.md", rendered_skill_md)
                    stale_refs = cmd_dir / "references"
                    if stale_refs.is_dir() and not stale_refs.is_symlink():
                        stale_full = stale_refs / "full.md"
                        if stale_full.is_file() and not stale_full.is_symlink():
                            stale_full.unlink()
                        if not any(stale_refs.iterdir()):
                            stale_refs.rmdir()
                generated_commands.append(cmd_name)

            # Prune stale command skills removed in a newer PACT version.
            for prev_cmd in previous_command_skills:
                validated_prev = _validate_safe_entry_name(prev_cmd, "command skill")
                if validated_prev not in current_command_names:
                    _remove_owned_command_skill(skills_dir / validated_prev, notes)
        else:
            if skills_dir.is_dir():
                for entry in sorted(skills_dir.iterdir()):
                    if _is_owned_skill_link(entry, previous_source_roots):
                        entry.unlink()
                for prev_wrapped in sorted(previous_wrapped_vendored):
                    validated_wrapped = _validate_safe_entry_name(
                        prev_wrapped, "vendored skill"
                    )
                    wrapped_dir = skills_dir / validated_wrapped
                    if _is_owned_wrapped_vendored_dir(
                        wrapped_dir,
                        validated_wrapped,
                        previous_wrapped_vendored,
                        previous_source_roots,
                    ):
                        _remove_owned_wrapped_vendored_skill(
                            wrapped_dir, previous_source_roots, notes
                        )
                for cmd_name in command_skill_names:
                    _remove_owned_command_skill(skills_dir / cmd_name, notes)
                if not any(skills_dir.iterdir()):
                    skills_dir.rmdir()
            notes.append("skills skipped (--no-skills)")

        for note in playbook.notes:
            notes.append(f"playbook note: {note}")
        for warning in playbook.warnings:
            notes.append(f"playbook warning: {warning}")

        # 9) .pact-antigravity.json manifest (final complete inventory)
        manifest = _build_manifest_payload(
            scope=scope,
            resolved_plugin_root=resolved_plugin_root,
            agents=generated_agents,
            command_skills=generated_commands,
            vendored_skills_list=linked_vendored,
            wrapped_skills=wrapped_command_skills + wrapped_vendored_skills,
            wrapped_vendored_skills=wrapped_vendored_skills,
            owned_assets=(LOGO_REL_PATH,),
            include_mcp=include_mcp,
            include_skills=include_skills,
        )
        _write_text_nofollow(
            manifest_path,
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
    except BaseException:
        if fresh_install and not destination_existed_before and destination.is_dir():
            if not destination.is_symlink():
                shutil.rmtree(destination, ignore_errors=True)
        raise

    return AntigravityInstallResult(
        scope=scope,
        plugin_dir=destination,
        config_path=config_path,
        hooks_path=hooks_path,
        mcp_config_path=mcp_config_path,
        rules_path=rules_path,
        mode=effective_mode,
        enforce_gates=effective_enforce_gates,
        default_role=effective_default_role,
        gates=dict(sorted(effective_gates.items())),
        state_root=effective_state_root,
        warm_socket=effective_warm_socket,
        agents=tuple(generated_agents),
        command_skills=tuple(generated_commands),
        vendored_skills=tuple(linked_vendored),
        skipped_skills=tuple(skipped_skills),
        notes=tuple(notes),
    )


def uninstall_antigravity(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> AntigravityUninstallResult:
    """Remove an Antigravity plugin directory created by this installer.

    Refuses symlinked ancestors/targets and unverified or cross-scope manifests,
    and preserves user-owned entries inside ``skills/`` rather than blindly
    deleting them with ``shutil.rmtree``.
    """
    base, destination, rel_parts = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    # BLK-06: verify ancestor symlink containment BEFORE any existence check or delete.
    destination = _assert_contained_destination(base, rel_parts, action="uninstall")

    if not destination.exists():
        raise AntigravityInstallError(
            f"{destination} does not exist; nothing installed to remove"
        )
    if not destination.is_dir():
        raise AntigravityInstallError(
            f"{destination} is not a directory; refusing to remove"
        )

    manifest_path = destination / MANIFEST_NAME
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise AntigravityInstallError(
            f"{destination} has no {MANIFEST_NAME}; "
            "refusing to remove a directory that is not ours"
        )
    loaded = _read_and_validate_manifest(manifest_path, expected_scope=scope)
    if loaded.get("installed") is False:
        raise AntigravityInstallError(
            f"{destination} has no installed PACT plugin "
            "(only preserved non-installer entries remain)"
        )

    notes: list[str] = []
    source_roots: list[Path] = []
    prev_source = loaded.get("sourcePlugin")
    if isinstance(prev_source, str) and prev_source.strip():
        source_roots.append(Path(prev_source))

    owned_agents = _extract_manifest_str_list(loaded, "agentNames")
    owned_commands = _extract_manifest_str_list(loaded, "commandSkillNames")
    owned_wrapped_vendored = set(
        _extract_manifest_str_list(loaded, "wrappedVendoredSkillNames")
    )

    # Remove installer-owned root files (never follow symlinks).
    for root_file in ("plugin.json", "hooks.json", CONFIG_NAME, "mcp_config.json"):
        file_path = destination / root_file
        if file_path.is_file() and not file_path.is_symlink():
            file_path.unlink()

    # FUT-04: remove installer-owned assets (assets/logo.svg) while preserving user files.
    owned_assets = _extract_manifest_str_list(loaded, "ownedAssets")
    assets_dir = destination / "assets"
    if assets_dir.is_dir() and not assets_dir.is_symlink():
        asset_rel_paths = owned_assets if owned_assets else [LOGO_REL_PATH]
        for rel_asset in asset_rel_paths:
            asset_parts = Path(rel_asset).parts
            if len(asset_parts) != 2 or asset_parts[0] != "assets":
                continue
            safe_asset = _validate_safe_entry_name(asset_parts[1], "asset")
            asset_file = assets_dir / safe_asset
            if asset_file.is_file() and not asset_file.is_symlink():
                asset_file.unlink()
        if not any(assets_dir.iterdir()):
            assets_dir.rmdir()

    # Remove scripts/pact-hook.py
    scripts_dir = destination / "scripts"
    if scripts_dir.is_dir() and not scripts_dir.is_symlink():
        shim = scripts_dir / "pact-hook.py"
        if shim.is_file() and not shim.is_symlink():
            shim.unlink()
        if not any(scripts_dir.iterdir()):
            scripts_dir.rmdir()

    # Remove rules/AGENTS.md
    rules_dir = destination / "rules"
    if rules_dir.is_dir() and not rules_dir.is_symlink():
        rules_file = rules_dir / "AGENTS.md"
        if rules_file.is_file() and not rules_file.is_symlink():
            rules_file.unlink()
        if not any(rules_dir.iterdir()):
            rules_dir.rmdir()

    # Remove owned agents/*.md
    agents_dir = destination / "agents"
    if agents_dir.is_dir() and not agents_dir.is_symlink():
        if owned_agents:
            for agent_name in owned_agents:
                safe_name = _validate_safe_entry_name(agent_name, "agent")
                agent_file = agents_dir / f"{safe_name}.md"
                if agent_file.is_file() and not agent_file.is_symlink():
                    agent_file.unlink()
        else:
            for agent_file in sorted(agents_dir.glob("*.md")):
                if agent_file.is_file() and not agent_file.is_symlink():
                    agent_file.unlink()
        if not any(agents_dir.iterdir()):
            agents_dir.rmdir()

    # MIN-04: remove only installer-owned skills and preserve user-owned skills.
    skills_dir = destination / "skills"
    if skills_dir.is_dir() and not skills_dir.is_symlink():
        for entry in sorted(skills_dir.iterdir()):
            if _is_owned_skill_link(entry, source_roots):
                entry.unlink()
        for wrapped_name in sorted(owned_wrapped_vendored):
            safe_name = _validate_safe_entry_name(wrapped_name, "vendored skill")
            wrapped_dir = skills_dir / safe_name
            if _is_owned_wrapped_vendored_dir(
                wrapped_dir, safe_name, owned_wrapped_vendored, source_roots
            ):
                _remove_owned_wrapped_vendored_skill(wrapped_dir, source_roots, notes)
        for cmd_name in owned_commands:
            safe_name = _validate_safe_entry_name(cmd_name, "command skill")
            _remove_owned_command_skill(skills_dir / safe_name, notes)
        remaining_skills = sorted(entry.name for entry in skills_dir.iterdir())
        if not remaining_skills:
            skills_dir.rmdir()
        else:
            notes.append(
                f"preserved user-owned skills in {skills_dir}: {', '.join(remaining_skills)}"
            )

    remaining_root = sorted(
        entry.name for entry in destination.iterdir() if entry.name != MANIFEST_NAME
    )
    if not remaining_root:
        manifest_path.unlink()
        destination.rmdir()
    else:
        # Cold r02 S5: retain a valid empty ownership manifest when user-owned
        # entries keep destination non-empty so future reinstalls succeed cleanly
        # without touching the user's preserved skills.
        stub_manifest = _build_manifest_payload(
            scope=scope,
            resolved_plugin_root=prev_source.strip() if isinstance(prev_source, str) else "",
            agents=(),
            command_skills=(),
            vendored_skills_list=(),
            wrapped_skills=(),
            wrapped_vendored_skills=(),
            include_mcp=False,
            include_skills=False,
            installed=False,
        )
        _write_text_nofollow(
            manifest_path,
            json.dumps(stub_manifest, indent=2, sort_keys=True) + "\n",
        )
        notes.append(
            f"left {destination} intact with empty ownership manifest because "
            f"non-installer entries remain: {', '.join(remaining_root)}"
        )

    return AntigravityUninstallResult(
        scope=scope,
        plugin_dir=destination,
        removed=True,
        manifest=loaded,
        notes=tuple(notes),
    )
