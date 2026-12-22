"""Install and uninstall PACT as a native Antigravity plugin.

Location: python/src/pact_harness/install/antigravity.py
Summary: Installs, updates, and uninstalls PACT as a native Antigravity plugin
         under global (~/.gemini/config/plugins/pact/) or workspace
         (<target>/.agents/plugins/pact/) plugin roots, copying all skills and
         protocols as real self-contained files (zero symlinks), enforcing
         ancestor symlink containment, pure-stdlib fail-closed hook startup,
         strict manifest validation, role-scoped agent tools and MCP isolation,
         and Antigravity's 24,000-byte SKILL.md body budget.
Used by: pact_harness.cli (_cmd_install_antigravity, _cmd_uninstall_antigravity),
         pact_harness.install, and pact_harness.state_contract.

Runtime plugin discovery in Antigravity loads ``hooks.json`` strictly from the
plugin root (never ``hooks/hooks.json``), uses flat handler lists for
``SessionStart``, ``PreInvocation``, ``PostInvocation``, and ``Stop``, and
grouped matcher objects for ``PreToolUse`` and ``PostToolUse``.

Note: ``ANTIGRAVITY_CONFIG_DIR`` is a PACT installer destination override only;
``agy`` itself does not natively read ``ANTIGRAVITY_CONFIG_DIR`` and loads
global plugins from ``~/.gemini/config/plugins/`` unless registered in
``~/.gemini/config/plugins.json``.
"""

from __future__ import annotations

import datetime as _datetime
import errno
import json
import os
import posixpath
import re
import shlex
import shutil
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Mapping, Sequence

from .. import __version__
from ..adapters.antigravity_bridge import (
    DEFAULT_ENFORCE_GATES,
    DEFAULT_MODE,
    DEFAULT_ROLE,
    DEFAULT_ROLES,
    HARNESS_FAILURE_RULE,
    INCOMPATIBLE_ENFORCE_GATES,
    MATRIX_GATE_IDS,
    MAX_STDIN_BYTES,
)
from ..errors import PactHarnessError, VendorError
from ..paths import expand_tilde_path_strict, find_harness_root, resolve_safe_home
from ..playbook.compile import (
    PlaybookError,
    antigravity_platform_notes,
    compile_playbook,
    split_frontmatter,
)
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
_VALID_ROLES: frozenset[str] = DEFAULT_ROLES
_MODES = MODES

_SAFE_ENTRY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_IGNORED_VENDORED_METADATA_FILES: frozenset[str] = frozenset({".DS_Store", "__pycache__"})
_IGNORED_VENDORED_SUFFIXES: frozenset[str] = frozenset({".pyc", ".pyo"})
_WORKSPACE_DEFAULT_PYTHON = "python3"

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

#: Strictly read-only reviewer/observer personas (BLK-09 / REM-05): filtered
#: strictly against an explicit read-only allowlist so mutating, shell,
#: subagent-spawning, or MCP-bridging tools can never slip in.
_READ_ONLY_REVIEWER_ROLES: frozenset[str] = frozenset(
    {"pact-auditor", "pact-security-engineer"}
)
_READ_ONLY_REVIEWER_TOOLS: tuple[str, ...] = (
    "read_file",
    "search_web",
    "send_message",
    "ask_question",
)
_READ_ONLY_REVIEWER_TOOL_ALLOWLIST: frozenset[str] = frozenset(
    _READ_ONLY_REVIEWER_TOOLS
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

def _default_orchestrator_notes(
    *,
    include_mcp: bool = True,
    include_skills: bool = True,
) -> str:
    """Fallback Antigravity orchestrator notes when compiled platform_notes is empty (R69-Cold-N1, R70-Cold-N1)."""
    skill_map = (
        "Skill->/<skill> or read_file on skills/<skill>/SKILL.md (and references/full.md when split).\n"
        if include_skills
        else "Skill->omitted via --no-skills (read bundled protocols/ directly).\n"
    )
    mcp_note = (
        ""
        if include_mcp
        else "- MCP server is disabled for this install (--no-mcp); all agents set inheritMcp: false.\n"
    )
    startup_line = (
        "- Run /pact-bootstrap at session start. Launch specialists via invoke_subagent.\n"
        if include_skills
        else "- Bundled skills/commands were omitted (--no-skills); initialize session state manually and launch specialists via invoke_subagent.\n"
    )
    coord_hint = (
        "(use the 11 MCP PACT Board tools or send_message)."
        if include_mcp
        else "(coordinate task state via send_message and session journals)."
    )
    return (
        "Platform notes (Antigravity — Tier T2):\n"
        "- Active Antigravity (agy 1.6.0) tool mapping: Bash->run_command (and manage_task with "
        'Action="send_input"), TaskStop->manage_task(Action="kill"), '
        "Edit->edit_file, Write->write_file, Read->read_file, "
        "Glob/Grep->run_command or read_file, WebSearch/WebFetch->search_web, "
        'Agent->invoke_subagent(Subagents=[{"TypeName": "<persona>", "Name": "<name>", "Prompt": "<task>"}]) '
        "(pact-orchestrator also has define_subagent for dynamic subagent templates), "
        "SendMessage->send_message, AskUserQuestion->ask_question, "
        f"{skill_map}"
        "- ToolSearch does not exist on Antigravity; all tools are already loaded.\n"
        f"{mcp_note}"
        f"{startup_line}"
        "- Prefix direct python3 helper CLI calls (pact_harvest.py, session_journal.py, pact-memory) "
        'with CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}".\n'
        "- Honest T2 limits: hooks.json wires all 6 host hooks (SessionStart, PreInvocation, "
        "PostInvocation, PreToolUse, PostToolUse, Stop); PostToolUse.result supplies run_command "
        "stdout/exit code while ask_question output stays unexposed; rootConversationId vs "
        "conversationId identifies teammates deterministically; SessionEnd, SubagentStart/Stop, "
        "TeammateIdle, TaskCompleted, Pre/PostCompact, and native TaskCreate/TaskUpdate remain "
        f"declared unsupported {coord_hint}"
    )


_DEFAULT_ORCHESTRATOR_NOTES = _default_orchestrator_notes(include_mcp=True, include_skills=True)
_DEFAULT_ORCHESTRATOR_NOTES_NO_MCP = _default_orchestrator_notes(
    include_mcp=False, include_skills=True
)

#: Self-contained 128x128 SVG plugin icon bundled at ``assets/logo.svg`` with ~10% margin (F-28).
_PACT_LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">\n'
    '  <rect x="12" y="12" width="104" height="104" rx="22" fill="#182230"/>\n'
    '  <path d="M36 38h34a18 18 0 0 1 0 36H50v16H36V38zm14 14v8h20a4 4 0 0 0 0-8H50z" fill="#4FD1C5"/>\n'
    '  <circle cx="88" cy="84" r="10" fill="#F6AD55"/>\n'
    "</svg>\n"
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


def _safe_home(
    field_name: str = "home",
    *,
    hint: str = "",
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve user home directory strictly via ``paths.resolve_safe_home`` (R51-C-B2/R52-C-S1/R54-C-S1)."""
    try:
        return resolve_safe_home(env=env, home=home)
    except (OSError, RuntimeError, ValueError) as exc:
        raise AntigravityInstallError(
            f"cannot expand home directory in {field_name}: {exc}{hint}"
        ) from exc


def _safe_expanduser(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Expand ``~`` strictly via ``paths.expand_tilde_path_strict`` without escaping ``$HOME`` (R51-B-S1/R52-C-S1/R54-C-S1)."""
    raw_text = os.fspath(raw_value)
    try:
        return expand_tilde_path_strict(raw_value, env=env, home=home)
    except ValueError as exc:
        raise AntigravityInstallError(
            f"cannot expand home directory in {field_name}: "
            f"unexpandable home prefix {raw_text!r}{hint}"
        ) from exc
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot expand home directory in {field_name}: {exc}{hint}"
        ) from exc


def resolve_antigravity_home(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the global Antigravity plugin destination root.

    Honours ``ANTIGRAVITY_CONFIG_DIR`` (expanding ``~``) as a **PACT installer
    destination override** (note: ``agy`` itself does not natively read
    ``ANTIGRAVITY_CONFIG_DIR``; by default ``agy`` loads global plugins from
    ``~/.gemini/config/plugins/`` unless registered in
    ``~/.gemini/config/plugins.json``). Defaults to ``<home>/.gemini/config``.
    """
    environ = os.environ if env is None else env
    raw_override = environ.get("ANTIGRAVITY_CONFIG_DIR") or ""
    if raw_override:
        _assert_no_unsafe_path_control(raw_override, "ANTIGRAVITY_CONFIG_DIR")
    override = raw_override.strip()
    if override:
        _assert_no_parent_traversal(override, "ANTIGRAVITY_CONFIG_DIR")

    def _validated_home() -> Path:
        try:
            candidate = resolve_safe_home(env=env, home=home)
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot expand home directory in home: {exc}"
            ) from exc
        _assert_no_unsafe_path_control(candidate, "home")
        _assert_no_parent_traversal(candidate, "home")
        return candidate

    if override == "~":
        return _validated_home()
    if override.startswith(("~/", "~\\")):
        tail = override[2:].lstrip("/\\")
        return _validated_home() / tail if tail else _validated_home()
    if override:
        expanded_override = _safe_expanduser(
            override, "ANTIGRAVITY_CONFIG_DIR", env=env, home=home
        )
        _assert_no_unsafe_path_control(str(expanded_override), "ANTIGRAVITY_CONFIG_DIR")
        _assert_no_parent_traversal(str(expanded_override), "ANTIGRAVITY_CONFIG_DIR")
        return expanded_override
    return _validated_home() / ".gemini" / "config"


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
            raw_home = _assert_no_unsafe_path_control(antigravity_home, "antigravity_home")
            stripped_home = raw_home.strip()
            if not stripped_home:
                raise AntigravityInstallError("antigravity_home must be a non-empty path")
            _assert_no_parent_traversal(stripped_home, "antigravity_home")
            base = _safe_expanduser(stripped_home, "antigravity_home", env=env, home=home)
            _assert_no_unsafe_path_control(str(base), "antigravity_home")
            _assert_no_parent_traversal(str(base), "antigravity_home")
        else:
            base = resolve_antigravity_home(env=env, home=home)
        rel_parts = ("plugins", PLUGIN_NAME)
        return base, base / "plugins" / PLUGIN_NAME, rel_parts
    if target is not None:
        raw_target = _assert_no_unsafe_path_control(target, "target")
        stripped_target = raw_target.strip()
        if not stripped_target:
            raise AntigravityInstallError("target must be a non-empty path")
        _assert_no_parent_traversal(stripped_target, "target")
        workspace = _safe_expanduser(stripped_target, "target", env=env, home=home)
        _assert_no_unsafe_path_control(str(workspace), "target")
        _assert_no_parent_traversal(str(workspace), "target")
    else:
        workspace = Path(".")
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
        try:
            candidate = (harness_root / "python" / "src").resolve()
        except (OSError, RuntimeError):
            candidate = None
        if candidate is not None and (candidate / "pact_harness" / "__init__.py").is_file():
            return candidate
    try:
        package_src = Path(__file__).resolve().parents[2]
    except (OSError, RuntimeError, IndexError):
        return None
    if package_src.name == "src" and (package_src / "pact_harness" / "__init__.py").is_file():
        return package_src
    return None


def _known_gate_ids() -> frozenset[str]:
    """Return known vendored PACT gate IDs from the Antigravity gate matrix or bridge fallback."""
    from ..conformance.gates import GateMatrixError, harness_matrix_path, load_matrix

    harness_root = find_harness_root()
    if harness_root is None:
        return frozenset(MATRIX_GATE_IDS)
    try:
        matrix = load_matrix(harness_matrix_path(harness_root, "antigravity"))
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


def _validate_known_enforce_gates(
    gates: Sequence[str],
    *,
    known_gate_ids: frozenset[str] | None = None,
    hint: str = "",
) -> None:
    """Validate normalized gate IDs against the vendored gate matrix SSOT."""
    resolved_known = _known_gate_ids() if known_gate_ids is None else known_gate_ids
    unknown = [gate for gate in gates if gate not in resolved_known]
    if unknown:
        raise AntigravityInstallError(
            f'unknown gate "{unknown[0]}"; '
            f'known: {", ".join(sorted(resolved_known))}{hint}'
        )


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
    try:
        resolved_root = source_skill_dir.resolve()
        resolved_asset = asset.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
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


_SUGGESTED_COMMAND_PROMPTS: tuple[tuple[str, str], ...] = (
    ("pact-bootstrap", "/pact-bootstrap"),
    ("pact-orchestrate", "/pact-orchestrate <describe feature or bug>"),
    ("pact-next", "/pact-next"),
)


def _render_plugin_json(
    installed_commands: Sequence[str] | None = None,
    *,
    include_skills: bool = True,
    include_mcp: bool = True,
) -> dict[str, Any]:
    if include_skills and include_mcp:
        features = "Tier T2 lifecycle hooks, agent personas, skills, and MCP PACT board"
    elif include_skills:
        features = "Tier T2 lifecycle hooks, agent personas, and skills"
    elif include_mcp:
        features = "Tier T2 lifecycle hooks, agent personas, and MCP PACT board"
    else:
        features = "Tier T2 lifecycle hooks and agent personas"
    payload: dict[str, Any] = {
        "name": PLUGIN_NAME,
        "displayName": "PACT",
        "version": __version__,
        "description": f"PACT multi-agent orchestration framework for Antigravity ({features}).",
        "author": {"name": "PACT"},
        "homepage": "https://github.com/michael-wojcik/pact-harness",
        "repository": "https://github.com/michael-wojcik/pact-harness",
        "logo": LOGO_REL_PATH,
    }
    if installed_commands is None:
        prompts = [prompt for _, prompt in _SUGGESTED_COMMAND_PROMPTS]
    else:
        installed_set = set(installed_commands)
        prompts = [
            prompt
            for cmd_name, prompt in _SUGGESTED_COMMAND_PROMPTS
            if cmd_name in installed_set
        ]
    if prompts:
        payload["suggestedPrompts"] = prompts
    return payload


def _render_hooks_json(
    interpreter: str,
    shim_path: Path | str | None = None,
) -> dict[str, Any]:
    """Render Antigravity's root ``hooks.json`` for all 6 host lifecycle events.

    Uses relative ``./scripts/pact-hook.py`` by default because Antigravity runs
    plugin hook commands with ``cwd = <plugin_root>`` and warns on ``$PLUGIN_ROOT``
    inside ``hooks.json``.
    """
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
            "PostInvocation": [
                {"type": "command", "command": _command_for("PostInvocation"), "timeout": 30},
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
    """Render the pure-stdlib fail-closed executable ``scripts/pact-hook.py`` shim."""
    src_literal = repr(str(checkout_src)) if checkout_src is not None else "None"
    default_enforce_literal = repr(tuple(DEFAULT_ENFORCE_GATES))
    matrix_gates_literal = repr(tuple(MATRIX_GATE_IDS))
    valid_roles_literal = repr(tuple(sorted(_VALID_ROLES)))
    return (
        "#!/usr/bin/env python3\n"
        '"""Antigravity lifecycle hook entrypoint generated by pact install antigravity."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "import json\n"
        "import os\n"
        "import re\n"
        "import select\n"
        "import stat\n"
        "import sys\n"
        "import time\n"
        "from pathlib import Path\n"
        "\n"
        f"_CHECKOUT_SRC = {src_literal}\n"
        f"_DEFAULT_ENFORCE_GATES = {default_enforce_literal}\n"
        f"_MATRIX_GATE_IDS = {matrix_gates_literal}\n"
        f"_HARNESS_FAILURE_RULE = {HARNESS_FAILURE_RULE!r}\n"
        '_VALID_MODES = ("off", "shadow", "enforce")\n'
        '_VALID_EVENTS = ("SessionStart", "PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop")\n'
        f"_VALID_ROLES = {valid_roles_literal}\n"
        "_MAX_CONFIG_BYTES = 262144\n"
        "_MAX_REASON_CHARS = 400\n"
        f"_MAX_STDIN_PEEK_BYTES = {MAX_STDIN_BYTES}\n"
        "_STDIN_PREFIX_BYTES = 4096\n"
        "_STDIN_READ_CHUNK_BYTES = 65536\n"
        "\n"
        "_ANSI_CSI_RE = re.compile(r\"\\x1b\\[[0-?]*[ -/]*[@-~]\")\n"
        "_ANSI_OSC_RE = re.compile(r\"\\x1b\\][^\\x07\\x1b]*(?:\\x07|\\x1b\\\\)?\")\n"
        "_ANSI_DCS_RE = re.compile(r\"\\x1b[PX^_][^\\x1b]*(?:\\x1b\\\\)?\")\n"
        "_ANSI_ESC_RE = re.compile(r\"\\x1b.?\")\n"
        "_CONTROL_BIDI_RE = re.compile(\n"
        '    r"[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f-\\x9f"\n'
        '    r"\\u061c\\u200b\\u200e\\u200f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069\\ufeff]"\n'
        ")\n"
        "_UNSAFE_PATH_CONTROL_RE = re.compile(\n"
        '    r"[\\x00-\\x1f\\x7f-\\x9f\\u061c\\u200e\\u200f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069]"\n'
        ")\n"
        "_PRETOOLUSE_HINT_RE = re.compile(r'\"hookEventName\"\\s*:\\s*\"\\s*PreToolUse\\s*\"')\n"
        "_STOP_HINT_RE = re.compile(r'\"hookEventName\"\\s*:\\s*\"\\s*Stop\\s*\"')\n"
        "_SECRET_REDACTION_PATTERNS = (\n"
        "    re.compile(\n"
        '        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\\s\\S]*?"\n'
        '        r"(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"\n'
        "    ),\n"
        '    re.compile(r"\\b(?:AKIA|ASIA)[0-9A-Z]{16}\\b"),\n'
        '    re.compile(r"\\bsk(?:-[A-Za-z0-9_-]{16,}|_(?:live|test)_[A-Za-z0-9]{12,})"),\n'
        '    re.compile(r"\\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),\n'
        '    re.compile(r"\\bxox[baprs]-[A-Za-z0-9-]{10,}"),\n'
        '    re.compile(r"\\bAIza[0-9A-Za-z_-]{20,}"),\n'
        '    re.compile(r"\\beyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}(?:\\.[A-Za-z0-9_-]*)?"),\n'
        '    re.compile(r"\\bBearer\\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),\n'
        "    re.compile(\n"
        '        r"(?im)\\b([A-Za-z0-9_-]*(?:password|passwd|secret|token|api[_-]?key|account[_-]?key)[A-Za-z0-9_-]*)"\n'
        '        r"\\s*([=:])\\s*"\n'
        '        r"(?:\'[^\'\\r\\n]*(?:\'|$)|\\"[^\\"\\r\\n]*(?:\\"|$)|[^\\s,;\\]})]+)"\n'
        "    ),\n"
        ")\n"
        "\n"
        "\n"
        "def _extract_event_hint(argv: list[str]) -> str | None:\n"
        "    event_hint: str | None = None\n"
        "    index = 0\n"
        "    while index < len(argv):\n"
        "        arg = argv[index]\n"
        '        if arg == "--":\n'
        "            break\n"
        '        if arg == "--event":\n'
        '            if index + 1 < len(argv) and not argv[index + 1].startswith("-"):\n'
        "                cleaned = argv[index + 1].strip()\n"
        "                event_hint = cleaned or None\n"
        "                index += 2\n"
        "                continue\n"
        "            index += 1\n"
        "            continue\n"
        '        if arg.startswith("--event="):\n'
        '            cleaned = arg.split("=", 1)[1].strip()\n'
        "            event_hint = cleaned or None\n"
        "            index += 1\n"
        "            continue\n"
        "        index += 1\n"
        "    return event_hint\n"
        "\n"
        "\n"
        "def _resolve_safe_home() -> Path:\n"
        '    os_home = os.environ.get("HOME")\n'
        "    if os_home is not None:\n"
        "        if not os_home.strip():\n"
        '            raise ValueError("HOME is empty or whitespace")\n'
        '        if "\\x00" in os_home or _UNSAFE_PATH_CONTROL_RE.search(os_home):\n'
        '            raise ValueError("HOME contains unsafe control characters")\n'
        "        if not Path(os_home).is_absolute():\n"
        '            raise ValueError(f"home directory {os_home!r} is not absolute")\n'
        "    resolved = Path.home()\n"
        "    resolved_str = str(resolved)\n"
        '    if "\\x00" in resolved_str or _UNSAFE_PATH_CONTROL_RE.search(resolved_str):\n'
        '        raise ValueError("home directory contains unsafe control characters")\n'
        "    if not resolved.is_absolute():\n"
        '        raise ValueError(f"home directory {resolved_str!r} is not absolute")\n'
        "    return resolved\n"
        "\n"
        "\n"
        "def _expand_tilde_strict(raw_val: str) -> Path:\n"
        '    if "\\x00" in raw_val or _UNSAFE_PATH_CONTROL_RE.search(raw_val):\n'
        '        raise ValueError("path contains unsafe control characters")\n'
        '    if raw_val == "~":\n'
        "        return _resolve_safe_home()\n"
        '    if raw_val.startswith(("~/", "~\\\\")):\n'
        "        resolved_home = _resolve_safe_home()\n"
        '        tail = raw_val[2:].lstrip("/\\\\")\n'
        "        return resolved_home / tail if tail else resolved_home\n"
        '    if raw_val.startswith("~"):\n'
        "        expanded = Path(raw_val).expanduser()\n"
        "        expanded_str = str(expanded)\n"
        "        if (\n"
        '            "\\x00" in expanded_str\n'
        "            or _UNSAFE_PATH_CONTROL_RE.search(expanded_str)\n"
        '            or expanded_str.startswith("~")\n'
        "            or not expanded.is_absolute()\n"
        "        ):\n"
        '            raise ValueError(f"unexpandable home prefix {raw_val!r}")\n'
        "        return expanded\n"
        "    return Path(raw_val)\n"
        "\n"
        "\n"
        "def _safe_expand_config_path(raw_val: str) -> Path | None:\n"
        "    try:\n"
        "        expanded = _expand_tilde_strict(raw_val)\n"
        "        expanded_str = str(expanded)\n"
        "    except (OSError, RuntimeError, ValueError):\n"
        "        return None\n"
        "    if _UNSAFE_PATH_CONTROL_RE.search(expanded_str):\n"
        "        return None\n"
        "    return expanded\n"
        "\n"
        "\n"
        "def _extract_config_path(argv: list[str], default_path: Path) -> Path | None:\n"
        '    """Honor the last --config flag in argv, returning None on any dangling/blank/unexpandable --config."""\n'
        "    chosen: Path | None = None\n"
        "    seen_config = False\n"
        "    dangling = False\n"
        "    index = 0\n"
        "    while index < len(argv):\n"
        "        arg = argv[index]\n"
        '        if arg == "--":\n'
        "            break\n"
        '        if arg == "--config":\n'
        "            seen_config = True\n"
        '            if index + 1 < len(argv) and not argv[index + 1].startswith("-"):\n'
        "                raw_val = argv[index + 1]\n"
        "                if not raw_val.strip():\n"
        "                    dangling = True\n"
        "                    chosen = None\n"
        "                elif not dangling:\n"
        "                    expanded_cfg = _safe_expand_config_path(raw_val)\n"
        "                    if expanded_cfg is None:\n"
        "                        dangling = True\n"
        "                        chosen = None\n"
        "                    else:\n"
        "                        chosen = expanded_cfg\n"
        "                index += 2\n"
        "                continue\n"
        "            dangling = True\n"
        "            chosen = None\n"
        "            index += 1\n"
        "            continue\n"
        '        if arg.startswith("--config="):\n'
        "            seen_config = True\n"
        '            raw_val = arg.split("=", 1)[1]\n'
        "            if not raw_val.strip():\n"
        "                dangling = True\n"
        "                chosen = None\n"
        "            elif not dangling:\n"
        "                expanded_cfg = _safe_expand_config_path(raw_val)\n"
        "                if expanded_cfg is None:\n"
        "                    dangling = True\n"
        "                    chosen = None\n"
        "                else:\n"
        "                    chosen = expanded_cfg\n"
        "            index += 1\n"
        "            continue\n"
        "        index += 1\n"
        "    if dangling:\n"
        "        return None\n"
        "    return chosen if seen_config else default_path\n"
        "\n"
        "\n"
        "def _peek_event_from_stdin() -> str | None:\n"
        '    """Non-blocking bounded 8 MiB peek of stdin when --event was omitted."""\n'
        "    try:\n"
        "        if sys.stdin.isatty():\n"
        "            return None\n"
        "    except Exception:\n"
        "        pass\n"
        "    try:\n"
        "        fd = sys.stdin.fileno()\n"
        "    except Exception:\n"
        "        return None\n"
        "    limit = _MAX_STDIN_PEEK_BYTES + 1\n"
        "    deadline = time.monotonic() + 0.50\n"
        "    chunks: list[bytes] = []\n"
        "    total = 0\n"
        "    while total < limit:\n"
        "        remaining_time = deadline - time.monotonic()\n"
        "        if remaining_time <= 0.0:\n"
        "            break\n"
        "        wait_s = min(0.05 if not chunks else 0.02, remaining_time)\n"
        "        try:\n"
        "            ready, _, _ = select.select([fd], [], [], wait_s)\n"
        "        except Exception:\n"
        "            break\n"
        "        if not ready:\n"
        "            break\n"
        "        try:\n"
        "            chunk = os.read(fd, min(_STDIN_READ_CHUNK_BYTES, limit - total))\n"
        "        except Exception:\n"
        "            break\n"
        "        if not chunk:\n"
        "            break\n"
        "        chunks.append(chunk)\n"
        "        total += len(chunk)\n"
        "    if not chunks:\n"
        "        return None\n"
        '    raw_bytes = b"".join(chunks)\n'
        '    head_prefix = raw_bytes[:_STDIN_PREFIX_BYTES].decode("utf-8", errors="replace")\n'
        "    if len(raw_bytes) <= _MAX_STDIN_PEEK_BYTES:\n"
        '        text = raw_bytes.decode("utf-8", errors="replace")\n'
        "        try:\n"
        "            parsed = json.loads(text)\n"
        "        except Exception:\n"
        "            parsed = None\n"
        "        if isinstance(parsed, dict):\n"
        '            hook_name = parsed.get("hookEventName")\n'
        "            if isinstance(hook_name, str) and hook_name.strip():\n"
        "                return hook_name.strip()\n"
        "    if _PRETOOLUSE_HINT_RE.search(head_prefix):\n"
        '        return "PreToolUse"\n'
        "    if _STOP_HINT_RE.search(head_prefix):\n"
        '        return "Stop"\n'
        "    return None\n"
        "\n"
        "\n"
        "def _has_dot_segments(raw_path: str) -> bool:\n"
        '    segments = [seg for seg in raw_path.replace("\\\\", "/").split("/") if seg]\n'
        '    return any(seg in {".", ".."} for seg in segments) or any(\n'
        '        part in {".", ".."} for part in Path(raw_path).parts\n'
        "    )\n"
        "\n"
        "\n"
        "_BARE_PYTHON_EXE_RE = re.compile(\n"
        '    r"^python(?:3(?:\\.\\d+)*[a-z]?)?(?:\\.exe)?$", re.IGNORECASE\n'
        ")\n"
        "\n"
        "\n"
        "def _valid_python_setting(value: object) -> bool:\n"
        '    """Mirror antigravity_bridge._normalize_python_setting() in pure stdlib (R61-C-S1 / R62-B1)."""\n'
        "    if value is None:\n"
        "        return True\n"
        "    if not isinstance(value, str):\n"
        "        return False\n"
        "    if _UNSAFE_PATH_CONTROL_RE.search(value):\n"
        "        return False\n"
        "    cleaned = value.strip()\n"
        "    if not cleaned:\n"
        "        return True\n"
        '    if cleaned.endswith(("/", "\\\\")):\n'
        "        return False\n"
        "    if _has_dot_segments(cleaned):\n"
        "        return False\n"
        "    is_explicit_path = False\n"
        '    if cleaned.startswith("~"):\n'
        "        try:\n"
        "            expanded = _expand_tilde_strict(cleaned)\n"
        "            expanded_str = str(expanded)\n"
        "        except (OSError, RuntimeError, ValueError):\n"
        "            return False\n"
        "        if _UNSAFE_PATH_CONTROL_RE.search(expanded_str):\n"
        "            return False\n"
        '        if expanded_str.endswith(("/", "\\\\")):\n'
        "            return False\n"
        "        if _has_dot_segments(expanded_str) or not expanded.is_absolute():\n"
        "            return False\n"
        "        candidate = expanded_str\n"
        "        is_explicit_path = True\n"
        "    elif Path(cleaned).is_absolute():\n"
        "        candidate = cleaned\n"
        "        is_explicit_path = True\n"
        "    else:\n"
        '        if "/" in cleaned or "\\\\" in cleaned:\n'
        "            return False\n"
        "        candidate = cleaned\n"
        "    if not _BARE_PYTHON_EXE_RE.fullmatch(Path(candidate).name):\n"
        "        return False\n"
        "    if is_explicit_path:\n"
        "        try:\n"
        "            exists_on_disk = os.path.lexists(candidate)\n"
        "        except (OSError, ValueError):\n"
        "            return False\n"
        "        if exists_on_disk:\n"
        "            try:\n"
        "                resolved = Path(candidate).resolve()\n"
        "                resolved_st = os.lstat(resolved)\n"
        "            except (OSError, ValueError, RuntimeError):\n"
        "                return False\n"
        "            if not stat.S_ISREG(resolved_st.st_mode) or not _BARE_PYTHON_EXE_RE.fullmatch(\n"
        "                resolved.name\n"
        "            ):\n"
        "                return False\n"
        "    return True\n"
        "\n"
        "\n"
        "def _validate_cli_overrides(argv: list[str]) -> str | None:\n"
        '    """Validate CLI path/python overrides matching BridgeConfig.__post_init__."""\n'
        "    override_flags = {\n"
        '        "--state-root": ("state_root", True, True, True, False),\n'
        '        "--warm-socket": ("warm_socket", True, True, True, True),\n'
        '        "--plugin-root": ("plugin_root", True, True, True, False),\n'
        '        "--python": ("python", False, False, False, False),\n'
        "    }\n"
        "    index = 0\n"
        "    while index < len(argv):\n"
        "        arg = argv[index]\n"
        '        if arg == "--":\n'
        "            break\n"
        "        flag: str | None = None\n"
        "        raw_val: str | None = None\n"
        "        if arg in override_flags:\n"
        "            flag = arg\n"
        '            if index + 1 < len(argv) and not argv[index + 1].startswith("-"):\n'
        "                raw_val = argv[index + 1]\n"
        "                index += 2\n"
        "            else:\n"
        '                return f"missing value for {flag}"\n'
        "        else:\n"
        "            for candidate in override_flags:\n"
        '                prefix = candidate + "="\n'
        "                if arg.startswith(prefix):\n"
        "                    flag = candidate\n"
        "                    raw_val = arg[len(prefix) :]\n"
        "                    break\n"
        "            index += 1\n"
        "        if flag is None or raw_val is None:\n"
        "            continue\n"
        "        (\n"
        "            label,\n"
        "            reject_dots,\n"
        "            reject_symlink,\n"
        "            require_absolute,\n"
        "            reject_parent_symlink,\n"
        "        ) = override_flags[flag]\n"
        "        if _UNSAFE_PATH_CONTROL_RE.search(raw_val):\n"
        '            return f"{label} contains unsafe control characters"\n'
        "        if not raw_val.strip():\n"
        "            continue\n"
        '        if flag == "--python":\n'
        "            if not _valid_python_setting(raw_val):\n"
        '                return f"invalid {label} setting"\n'
        "            continue\n"
        "        if reject_dots and _has_dot_segments(raw_val):\n"
        '            return f"refusing relative dot segment in {label}"\n'
        "        try:\n"
        "            expanded = _expand_tilde_strict(raw_val)\n"
        "            expanded_str = str(expanded)\n"
        "        except (OSError, RuntimeError, ValueError):\n"
        '            return f"invalid {label} path"\n'
        "        if _UNSAFE_PATH_CONTROL_RE.search(expanded_str):\n"
        '            return f"refusing unsafe expanded {label} path"\n'
        "        if reject_dots and _has_dot_segments(expanded_str):\n"
        '            return f"refusing relative dot segment in expanded {label}"\n'
        "        if require_absolute and not expanded.is_absolute():\n"
        '            return f"{label} must be an absolute path"\n'
        "        if reject_symlink:\n"
        "            try:\n"
        "                if expanded.is_symlink():\n"
        '                    return f"{label} path is a symlink"\n'
        "                if reject_parent_symlink and expanded.parent.is_symlink():\n"
        '                    return f"{label} parent path is a symlink"\n'
        "            except OSError:\n"
        '                return f"invalid {label} path"\n'
        "    return None\n"
        "\n"
        "\n"
        "def _valid_optional_path(\n"
        "    value: object,\n"
        "    *,\n"
        "    reject_dot_segments: bool,\n"
        "    reject_symlink: bool = False,\n"
        "    require_absolute: bool = False,\n"
        "    reject_parent_symlink: bool = False,\n"
        ") -> bool:\n"
        '    """Mirror antigravity_bridge._optional_path() validation in pure stdlib."""\n'
        "    if value is None:\n"
        "        return True\n"
        "    if not isinstance(value, str):\n"
        "        return False\n"
        "    if _UNSAFE_PATH_CONTROL_RE.search(value):\n"
        "        return False\n"
        "    if not value.strip():\n"
        "        return True\n"
        "    if reject_dot_segments and _has_dot_segments(value):\n"
        "        return False\n"
        "    try:\n"
        "        expanded = _expand_tilde_strict(value)\n"
        "        expanded_str = str(expanded)\n"
        "    except (OSError, RuntimeError, ValueError):\n"
        "        return False\n"
        "    if _UNSAFE_PATH_CONTROL_RE.search(expanded_str):\n"
        "        return False\n"
        "    if reject_dot_segments and _has_dot_segments(expanded_str):\n"
        "        return False\n"
        "    if require_absolute and not expanded.is_absolute():\n"
        "        return False\n"
        "    if reject_symlink:\n"
        "        try:\n"
        "            if expanded.is_symlink():\n"
        "                return False\n"
        "            if reject_parent_symlink and expanded.parent.is_symlink():\n"
        "                return False\n"
        "        except OSError:\n"
        "            return False\n"
        "    return True\n"
        "\n"
        "\n"
        "def _stdlib_pretooluse_enforced(config_path: Path) -> bool:\n"
        '    """Fail-closed stdlib check of pact-config.json mirroring load_bridge_config()."""\n'
        "    try:\n"
        "        if config_path.is_symlink():\n"
        "            return True\n"
        "        flags = (\n"
        "            os.O_RDONLY\n"
        '            | getattr(os, "O_NOFOLLOW", 0)\n'
        '            | getattr(os, "O_NONBLOCK", 0)\n'
        "        )\n"
        "        fd = os.open(str(config_path), flags)\n"
        "        try:\n"
        "            st = os.fstat(fd)\n"
        "            if not stat.S_ISREG(st.st_mode):\n"
        "                return True\n"
        "            if st.st_size > _MAX_CONFIG_BYTES:\n"
        "                return True\n"
        '            with os.fdopen(fd, "rb") as handle:\n'
        "                fd = -1\n"
        "                raw_bytes = handle.read(_MAX_CONFIG_BYTES + 1)\n"
        "        finally:\n"
        "            if fd >= 0:\n"
        "                try:\n"
        "                    os.close(fd)\n"
        "                except OSError:\n"
        "                    pass\n"
        "        if len(raw_bytes) > _MAX_CONFIG_BYTES:\n"
        "            return True\n"
        '        raw = json.loads(raw_bytes.decode("utf-8"))\n'
        "    except Exception:\n"
        "        return True\n"
        "    if not isinstance(raw, dict):\n"
        "        return True\n"
        '    raw_mode = raw.get("mode", "shadow")\n'
        "    if not isinstance(raw_mode, str) or raw_mode not in _VALID_MODES:\n"
        "        return True\n"
        "\n"
        '    if "defaultRole" in raw:\n'
        '        raw_role = raw["defaultRole"]\n'
        '    elif "default_role" in raw:\n'
        '        raw_role = raw["default_role"]\n'
        "    else:\n"
        '        raw_role = "unknown"\n'
        "    if not isinstance(raw_role, str) or raw_role not in _VALID_ROLES:\n"
        "        return True\n"
        "\n"
        '    raw_gates = raw.get("gates")\n'
        "    if raw_gates is None:\n"
        "        raw_gates = {}\n"
        "    if not isinstance(raw_gates, dict):\n"
        "        return True\n"
        "    normalized_gates: dict[str, str] = {}\n"
        "    for gate_name, gate_mode in raw_gates.items():\n"
        "        if (\n"
        "            not isinstance(gate_name, str)\n"
        "            or not gate_name.strip()\n"
        "            or not isinstance(gate_mode, str)\n"
        "            or gate_mode not in _VALID_MODES\n"
        "        ):\n"
        "            return True\n"
        "        normalized_gates[gate_name.strip()] = gate_mode\n"
        "\n"
        '    if "enforceGates" in raw:\n'
        '        raw_enforced = raw["enforceGates"]\n'
        '    elif "enforce_gates" in raw:\n'
        '        raw_enforced = raw["enforce_gates"]\n'
        "    else:\n"
        "        raw_enforced = list(_DEFAULT_ENFORCE_GATES)\n"
        "    if raw_enforced is None:\n"
        "        normalized_enforced: tuple[str, ...] = ()\n"
        "    elif isinstance(raw_enforced, list):\n"
        "        enforced_items: list[str] = []\n"
        "        for gate_item in raw_enforced:\n"
        "            if not isinstance(gate_item, str) or not gate_item.strip():\n"
        "                return True\n"
        "            enforced_items.append(gate_item.strip())\n"
        "        normalized_enforced = tuple(enforced_items)\n"
        "    else:\n"
        "        return True\n"
        "\n"
        '    raw_plugin_root = raw["pluginRoot"] if "pluginRoot" in raw else raw.get("plugin_root")\n'
        "    if not _valid_optional_path(\n"
        "        raw_plugin_root,\n"
        "        reject_dot_segments=True,\n"
        "        reject_symlink=True,\n"
        "        require_absolute=True,\n"
        "    ):\n"
        "        return True\n"
        '    raw_state_root = raw["stateRoot"] if "stateRoot" in raw else raw.get("state_root")\n'
        "    if not _valid_optional_path(\n"
        "        raw_state_root,\n"
        "        reject_dot_segments=True,\n"
        "        reject_symlink=True,\n"
        "        require_absolute=True,\n"
        "    ):\n"
        "        return True\n"
        '    raw_warm_socket = raw["warmSocket"] if "warmSocket" in raw else raw.get("warm_socket")\n'
        "    if not _valid_optional_path(\n"
        "        raw_warm_socket,\n"
        "        reject_dot_segments=True,\n"
        "        reject_symlink=True,\n"
        "        require_absolute=True,\n"
        "        reject_parent_symlink=True,\n"
        "    ):\n"
        "        return True\n"
        '    raw_python = raw.get("python")\n'
        "    if not _valid_python_setting(raw_python):\n"
        "        return True\n"
        '    if "warmWorker" in raw:\n'
        '        raw_warm_worker = raw["warmWorker"]\n'
        '    elif "warm_worker" in raw:\n'
        '        raw_warm_worker = raw["warm_worker"]\n'
        "    else:\n"
        "        raw_warm_worker = True\n"
        "    if raw_warm_worker is not None and not isinstance(raw_warm_worker, bool):\n"
        "        return True\n"
        "\n"
        '    if raw_mode == "off":\n'
        "        return False\n"
        "    candidates = (\n"
        "        set(_MATRIX_GATE_IDS)\n"
        "        | set(normalized_gates)\n"
        "        | set(normalized_enforced)\n"
        "        | {_HARNESS_FAILURE_RULE}\n"
        "    )\n"
        "    for gate in candidates:\n"
        "        if gate in normalized_gates:\n"
        "            effective = normalized_gates[gate]\n"
        '        elif raw_mode == "enforce":\n'
        '            effective = "enforce"\n'
        "        elif gate in normalized_enforced:\n"
        '            effective = "enforce"\n'
        "        else:\n"
        '            effective = "shadow"\n'
        '        if effective == "enforce":\n'
        "            return True\n"
        "    return False\n"
        "\n"
        "\n"
        "def _sanitize_error_detail(exc: BaseException) -> str:\n"
        '    """Strip ANSI/C0/C1/bidi controls and redact secret patterns from failure text."""\n'
        "    text = str(exc)\n"
        '    text = _ANSI_CSI_RE.sub("", text)\n'
        '    text = _ANSI_OSC_RE.sub("", text)\n'
        '    text = _ANSI_DCS_RE.sub("", text)\n'
        '    text = _ANSI_ESC_RE.sub("", text)\n'
        '    text = text.replace("\\r\\n", "\\n").replace("\\r", "\\n")\n'
        '    text = _CONTROL_BIDI_RE.sub("", text)\n'
        "    for index, pattern in enumerate(_SECRET_REDACTION_PATTERNS):\n"
        "        if index == len(_SECRET_REDACTION_PATTERNS) - 1:\n"
        '            text = pattern.sub(r"\\1\\2[REDACTED]", text)\n'
        "        else:\n"
        '            text = pattern.sub("[REDACTED]", text)\n'
        '    text = text.replace("\\n", " ").replace("\\t", " ")\n'
        '    detail = " ".join(text.split())\n'
        "    if not detail:\n"
        "        detail = type(exc).__name__\n"
        "    return detail\n"
        "\n"
        "\n"
        "def _emit(payload: dict[str, object]) -> int:\n"
        '    sys.stdout.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\\n")\n'
        "    sys.stdout.flush()\n"
        "    return 0\n"
        "\n"
        "\n"
        "def main() -> int:\n"
        "    raw_argv = sys.argv[1:]\n"
        "    event_hint = _extract_event_hint(raw_argv)\n"
        "    effective_config_path: Path | None = None\n"
        "    try:\n"
        "        plugin_dir = Path(__file__).resolve().parent.parent\n"
        '        default_config_path = plugin_dir / "pact-config.json"\n'
        "        effective_config_path = _extract_config_path(raw_argv, default_config_path)\n"
        "        if _CHECKOUT_SRC and _CHECKOUT_SRC not in sys.path:\n"
        "            sys.path.insert(0, _CHECKOUT_SRC)\n"
        "        from pact_harness.adapters.antigravity_bridge import run_cli_hook\n"
        "\n"
        "        return int(\n"
        "            run_cli_hook(\n"
        '                ["--config", str(default_config_path), *raw_argv],\n'
        "            )\n"
        "        )\n"
        "    except BaseException as exc:\n"
        "        if isinstance(exc, KeyboardInterrupt):\n"
        "            raise\n"
        "        safe_detail = _sanitize_error_detail(exc)\n"
        '        sys.stderr.write(f"pact-antigravity: shim startup failure: {safe_detail[:_MAX_REASON_CHARS]}\\n")\n'
        "        resolved_event = (\n"
        "            event_hint if event_hint in _VALID_EVENTS else _peek_event_from_stdin()\n"
        "        )\n"
        '        if resolved_event == "PreToolUse":\n'
        "            override_error = _validate_cli_overrides(raw_argv)\n"
        "            if (\n"
        "                effective_config_path is None\n"
        "                or override_error is not None\n"
        "                or _stdlib_pretooluse_enforced(effective_config_path)\n"
        "            ):\n"
        "                detail_text = (\n"
        '                    f"{override_error} ({safe_detail})"\n'
        "                    if override_error is not None\n"
        "                    else safe_detail\n"
        "                )\n"
        "                return _emit(\n"
        "                    {\n"
        '                        "decision": "deny",\n'
        '                        "reason": f"PACT harness unavailable: {detail_text}"[:_MAX_REASON_CHARS],\n'
        "                    }\n"
        "                )\n"
        '            return _emit({"decision": "allow"})\n'
        '        if resolved_event == "Stop":\n'
        '            return _emit({"decision": "allow"})\n'
        "        return _emit({})\n"
        "\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n"
    )


def _render_mcp_config(
    interpreter: str,
    plugin_root: Path | None,
    *,
    scope: str = "global",
    checkout_src: Path | None = None,
    state_root: Path | None = None,
    mcp_state_root: Path | None = None,
) -> dict[str, Any]:
    """Render ``mcp_config.json`` for the PACT MCP server.

    Antigravity expands ``${PLUGIN_ROOT}`` only in ``args``, ``env``, and
    ``cwd`` (never in ``command``) and warns on undeclared ``${VAR}`` tokens.
    When an explicit ``state_root`` is configured, ``mcp_config.json`` pins
    ``--state-root``, ``PACT_HOME``, and ``CLAUDE_CONFIG_DIR`` to match
    ``pact-config.json``'s ``stateRoot``. When no explicit ``state_root`` is
    configured, ``PACT_HOME`` and ``CLAUDE_CONFIG_DIR`` are omitted so both
    hooks and ``pact mcp serve`` dynamically follow runtime ``PACT_HOME``
    without install-time split-brain; workspace installs also omit
    machine-local ``--plugin-root`` and ``PYTHONPATH``.
    """
    args = [
        "-P",
        "-m",
        "pact_harness",
        "mcp",
        "serve",
        "--adapter",
        "antigravity",
    ]
    if plugin_root is not None:
        args.extend(["--plugin-root", str(plugin_root)])
    if state_root is not None:
        args.extend(["--state-root", str(state_root)])

    env_map: dict[str, str] = {"ANTIGRAVITY_PLUGIN_ROOT": "${PLUGIN_ROOT}"}
    if scope == "global":
        resolved_env_state = mcp_state_root if mcp_state_root is not None else state_root
        if resolved_env_state is not None:
            env_map["PACT_HOME"] = str(resolved_env_state)
            env_map["CLAUDE_CONFIG_DIR"] = str(resolved_env_state)
        if checkout_src is not None:
            env_map["PYTHONPATH"] = str(checkout_src)
    elif state_root is not None:
        env_map["PACT_HOME"] = str(state_root)
        env_map["CLAUDE_CONFIG_DIR"] = str(state_root)

    server: dict[str, Any] = {
        "command": interpreter,
        "args": args,
        "env": env_map,
    }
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
    agent_count: int = 13,
    specialist_count: int = 12,
    command_count: int = 13,
    vendored_skill_count: int = 21,
    workflow_commands: Sequence[str] = (),
    scope: str = "global",
    skipped_skill_count: int = 0,
    include_skills: bool | None = None,
    has_bundled_hooks: bool | None = None,
    has_bundled_references: bool = False,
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
    total_skill_count = command_count + vendored_skill_count
    gate_overrides = gates or {}
    overrides = (
        ", ".join(f"{name}={value}" for name, value in sorted(gate_overrides.items()))
        if gate_overrides
        else ""
    )
    if mode == "shadow":
        effective_enforced = sorted(
            (
                set(enforce_gates)
                - {g for g, m in gate_overrides.items() if m in ("shadow", "off")}
            )
            | {g for g, m in gate_overrides.items() if m == "enforce"}
        )
        enforced_label = ", ".join(effective_enforced) if effective_enforced else "(none)"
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
        "- **MCP server**: enabled (`pact` in `mcp_config.json`, invoked via "
        "`call_mcp_tool` on `pact_pact`) exposing 19 tools: core (`pact_gate`, "
        "`pact_event`, `pact_status`, `pact_journal_*`, `pact_memory_*`) and the "
        "11 PACT Board tools (`pact_team_*`, `pact_member_*`, `pact_task_*`, "
        "`pact_message_*`, backed by `PACT_HOME/antigravity/board/`).\n"
        if include_mcp
        else "- **MCP server**: disabled for this install (`--no-mcp`); re-run without "
        "`--no-mcp` to expose `pact_gate`, PACT Board, and memory/journal MCP tools.\n"
    )
    skills_enabled = (
        include_skills
        if include_skills is not None
        else (total_skill_count > 0 or skipped_skill_count > 0)
    )
    slash_commands = [
        f"/{name}" for name in workflow_commands if name != "pact-bootstrap"
    ]
    workflow_list = ", ".join(f"`{cmd}`" for cmd in slash_commands)
    incompatible_label = ", ".join(f"`{gate}`" for gate in INCOMPATIBLE_ENFORCE_GATES)
    orchestrator_count = max(0, agent_count - specialist_count)
    agent_word = "agent" if agent_count == 1 else "agents"
    orchestrator_word = "orchestrator" if orchestrator_count == 1 else "orchestrators"
    specialist_word = "specialist" if specialist_count == 1 else "specialists"
    subagent_word = "subagent" if specialist_count == 1 else "subagents"
    skill_word = "skill" if total_skill_count == 1 else "skills"
    command_word = "command" if command_count == 1 else "commands"
    remaining_workflow_word = "workflow" if len(slash_commands) == 1 else "workflows"
    module_word = "module" if total_modules == 1 else "modules"
    run_verb = "runs" if run_modules == 1 else "run"
    disabled_verb = "is" if disabled_modules == 1 else "are"
    reg_word = "registration" if total_regs == 1 else "registrations"
    reachable_verb = "is" if reachable_regs == 1 else "are"
    if skills_enabled:
        bootstrap_step = (
            "2. Run `/pact-bootstrap` (or `/pact:pact-bootstrap`) as your first action to\n"
            "   claim the lead role for this conversation, initialize the session, spawn\n"
            "   `pact-secretary`, and surface any paused work.\n"
        )
        if total_skill_count == 0:
            skills_step = (
                "4. All matching skill directories were pre-existing user-owned skills "
                "and left untouched by the installer; load them via `read_file` on "
                "`skills/<name>/SKILL.md`.\n"
            )
        elif slash_commands:
            skills_step = (
                f"4. Invoke the remaining {len(slash_commands)} compiled PACT "
                f"{remaining_workflow_word} as slash commands ({workflow_list}) or load "
                f"any of the {total_skill_count} bundled {skill_word} "
                f"({vendored_skill_count} copied vendored + {command_count} compiled "
                f"{command_word}) by calling `read_file` on `skills/<name>/SKILL.md` "
                "(and `references/full.md` when split for Antigravity's 24,000-byte "
                "skill limit).\n"
            )
        elif "pact-bootstrap" in workflow_commands:
            skills_step = (
                "4. `/pact-bootstrap` (Step 2) is the only installed compiled PACT "
                f"workflow command; load any of the {total_skill_count} bundled "
                f"{skill_word} ({vendored_skill_count} copied vendored + {command_count} "
                f"compiled {command_word}) by calling `read_file` on "
                "`skills/<name>/SKILL.md` (and `references/full.md` when split for "
                "Antigravity's 24,000-byte skill limit).\n"
            )
        elif command_count == 0:
            skills_step = (
                "4. No compiled PACT workflow commands were installed; load any of the "
                f"{total_skill_count} bundled {skill_word} ({vendored_skill_count} copied "
                "vendored + 0 compiled commands) by calling `read_file` on "
                "`skills/<name>/SKILL.md` (and `references/full.md` when split for "
                "Antigravity's 24,000-byte skill limit).\n"
            )
        else:
            skills_step = (
                "4. Invoke installed compiled PACT workflows as slash commands or load "
                f"any of the {total_skill_count} bundled {skill_word} "
                f"({vendored_skill_count} copied vendored + {command_count} compiled "
                f"{command_word}) by calling `read_file` on `skills/<name>/SKILL.md` "
                "(and `references/full.md` when split for Antigravity's 24,000-byte "
                "skill limit).\n"
            )
    else:
        bootstrap_step = (
            "2. `/pact-bootstrap` was omitted for this install (`--no-skills`); re-run\n"
            "   without `--no-skills` to install the session bootstrap skill, or\n"
            "   initialize session state and spawn `pact-secretary` manually.\n"
        )
        skills_step = (
            "4. Skills were omitted for this install (`--no-skills`); re-run without "
            "`--no-skills` to bundle PACT workflow commands and vendored skills.\n"
        )
    skipped_skills_note = (
        f" ({skipped_skill_count} user-owned skill"
        f"{'s' if skipped_skill_count != 1 else ''} preserved untouched)"
        if skipped_skill_count > 0
        else ""
    )
    workspace_helper_example = (
        " (such as `/pact-prune-memory`\n  scripts)"
        if skills_enabled
        else ""
    )
    workspace_plugin_root_line = (
        "- **Workspace `${PACT_PLUGIN_ROOT}` scripts**: portable workspace installs\n"
        f"  rewrite unbundled vendored helper paths{workspace_helper_example} to `${{PACT_PLUGIN_ROOT}}/...`. Before running those commands via\n"
        "  `run_command`, export `PACT_PLUGIN_ROOT` from the `SessionStart`\n"
        "  `PACT plugin: ... (root: <path>)` line or:\n"
        "  `PACT_PLUGIN_ROOT=\"$(python3 -c 'from pact_harness.paths import resolve_plugin_root; p = resolve_plugin_root(); assert p; print(p)')\"`.\n"
        if scope == "workspace"
        else ""
    )
    diagnostics_line = (
        "- **Diagnostics**: run `agy plugin validate --strict .agents/plugins/pact` to\n"
        "  verify workspace plugin health (`pact doctor --adapter antigravity` inspects\n"
        "  the global install and session activation record).\n"
        if scope == "workspace"
        else "- **Diagnostics**: run `pact doctor --adapter antigravity` to inspect wired hooks,\n"
        "  plugin health, warm worker state, and the last session activation record.\n"
    )
    effective_has_bundled_hooks = (
        has_bundled_hooks if has_bundled_hooks is not None else skills_enabled
    )
    if has_bundled_references and effective_has_bundled_hooks:
        bundled_dirs_label = "`protocols/`, `reference/`, and `hooks/` (`.py` support modules)"
    elif has_bundled_references:
        bundled_dirs_label = "`protocols/` and `reference/`"
    elif effective_has_bundled_hooks:
        bundled_dirs_label = "`protocols/` and `hooks/` (`.py` support modules)"
    else:
        bundled_dirs_label = "`protocols/`"
    cli_state_share_line = (
        "  helpers share state with PACT hooks and the MCP server.\n"
        if include_mcp
        else "  helpers share state with PACT hooks.\n"
    )
    mcp_tool_map_row = (
        "| MCP tools | `call_mcp_tool` on `pact_pact` (core harness + 11 PACT Board tools) |\n"
        if include_mcp
        else ""
    )
    readonly_inherit_mcp_note = (
        "Read-only\n"
        "reviewers (`pact-auditor`, `pact-security-engineer`) intentionally do not receive\n"
        "`write_file`, `edit_file`, `run_command`, or `manage_task`, and set\n"
        "`inheritMcp: false`.\n"
        if include_mcp
        else "Read-only\n"
        "reviewers (`pact-auditor`, `pact-security-engineer`) intentionally do not receive\n"
        "`write_file`, `edit_file`, `run_command`, or `manage_task`, and all agents set\n"
        "`inheritMcp: false` because the MCP server is disabled (`--no-mcp`).\n"
    )
    task_board_coord_lines = (
        "- **No native task-board hooks**: Coordinate task state via the MCP PACT Board\n"
        "  (`pact_team_*`, `pact_task_*`, `pact_message_*`), `send_message`, and session\n"
        "  journals rather than relying on `TaskCompleted` or `TeammateIdle` triggers.\n"
        if include_mcp
        else "- **No native task-board hooks**: Coordinate task state via `send_message` and\n"
        "  session journals rather than relying on `TaskCompleted` or `TeammateIdle`\n"
        "  triggers.\n"
    )
    skill_tool_map_row = (
        "| `Skill` | `/<skill>` slash command or `read_file` on `skills/<skill>/SKILL.md` (`references/full.md` when split) |\n"
        if skills_enabled
        else "| `Skill` | omitted for this install (`--no-skills`); read bundled `protocols/` directly or re-run without `--no-skills` |\n"
    )
    compact_checkpoint_lines = (
        "- **No subagent lifecycle or compact hooks**: Use `/pact-refresh` or `/pact-pause`\n"
        "  to checkpoint context manually before starting a fresh session.\n"
        if skills_enabled
        else "- **No subagent lifecycle or compact hooks**: Checkpoint context manually via\n"
        "  session journals and `send_message` before starting a fresh session (workflow\n"
        "  checkpoint commands were omitted via `--no-skills`).\n"
    )
    actor_identity_tail = (
        "  defaults to `unknown`, and `/pact-bootstrap` (or `/pact:pact-bootstrap`) claims\n"
        "  the lead role for the root conversation.\n"
        if skills_enabled
        else "  defaults to `unknown`; because workflow commands were omitted (`--no-skills`),\n"
        "  configure `defaultRole` or re-run without `--no-skills` to claim the lead role\n"
        "  via the bootstrap skill.\n"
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
        f"- **Packaged artifacts**: {agent_count} {agent_word} ({orchestrator_count} {orchestrator_word} + "
        f"{specialist_count} {specialist_word}), {total_skill_count} {skill_word}"
        f"{skipped_skills_note}, bundled "
        f"{bundled_dirs_label}, and 6 lifecycle hooks in `hooks.json`.\n"
        "- **Install path note**: `ANTIGRAVITY_CONFIG_DIR` is a PACT installer\n"
        "  destination override only — `agy` itself does not read it natively and\n"
        "  loads global plugins from `~/.gemini/config/plugins/` unless registered\n"
        "  in `~/.gemini/config/plugins.json`.\n"
        "- **Direct CLI state root**: when running `pact_harvest.py`,\n"
        "  `session_journal.py`, or `pact-memory` scripts via `run_command`, prefix\n"
        '  the command with `CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"` so CLI\n'
        f"{cli_state_share_line}"
        f"{workspace_plugin_root_line}"
        f"{diagnostics_line}"
        "\n"
        "## Starting a PACT Session\n"
        "\n"
        "1. Launch the orchestrator persona with `agy --agent pact-orchestrator`.\n"
        f"{bootstrap_step}"
        f"3. Delegate implementation to the {specialist_count} specialist {subagent_word}\n"
        "   installed under `agents/` via `invoke_subagent` rather than coding directly\n"
        "   as the orchestrator.\n"
        f"{skills_step}"
        "\n"
        "## Tool Vocabulary Map\n"
        "\n"
        "PACT personas, protocols, and skills reference canonical Claude Code tool names.\n"
        "Translate them to Antigravity's active built-in tools (`agy 1.6.0`) as follows:\n"
        "\n"
        "| PACT Canonical | Antigravity Active Tool |\n"
        "| :--- | :--- |\n"
        '| `Bash` | `run_command` (and `manage_task` with `Action="send_input"` for running tasks) |\n'
        '| `TaskStop` | `manage_task` with `Action="kill"` |\n'
        "| `Edit` | `edit_file` |\n"
        "| `Write` | `write_file` |\n"
        "| `Read` | `read_file` |\n"
        "| `Glob` / `Grep` | `run_command` (for example `find`, `rg`/`grep`) or `read_file` when read-only |\n"
        "| `WebSearch` / `WebFetch` | `search_web` |\n"
        '| `Agent` | `invoke_subagent(Subagents=[{"TypeName": "...", "Name": "...", "Prompt": "..."}])` (`pact-orchestrator` also has `define_subagent`) |\n'
        "| `SendMessage` | `send_message` |\n"
        "| `AskUserQuestion` | `ask_question` |\n"
        f"{skill_tool_map_row}"
        f"{mcp_tool_map_row}"
        "\n"
        "`ToolSearch` does not exist on Antigravity — all tools are already loaded; ignore\n"
        "prose instructions asking you to load deferred tools with `ToolSearch`. "
        f"{readonly_inherit_mcp_note}"
        "\n"
        "## Honest Tier T2 Limits\n"
        "\n"
        "- **Missing lifecycle hooks**: Antigravity `hooks.json` wires all 6 host events\n"
        "  (`SessionStart`, `PreInvocation`, `PostInvocation`, `PreToolUse`, `PostToolUse`,\n"
        "  `Stop`), and declares `SessionEnd`, `SubagentStart`, `SubagentStop`,\n"
        "  `TeammateIdle`, `TaskCompleted`, `PreCompact`, and `PostCompact` unsupported,\n"
        "  with no native task-board tools (`TaskCreate`/`TaskUpdate`)\n"
        f"  ({run_modules} of {total_modules} vendored hook {module_word} {run_verb}; "
        f"{disabled_modules} {disabled_verb} disabled; {reachable_regs} of {total_regs} "
        f"{reg_word} {reachable_verb} reachable, {unsupported_regs} declared unsupported).\n"
        f"{task_board_coord_lines}"
        f"  Under `--mode enforce`, {incompatible_label} are auto-pinned to `shadow`\n"
        "  unless explicitly opted in via `--enforce-gate`.\n"
        f"{compact_checkpoint_lines}"
        "- **`PostToolUse` output & `PostInvocation` drain**: `PostToolUse.result` supplies\n"
        "  `run_command` stdout and exit code (enabling `PostToolUse:Bash` stdout parsing\n"
        "  and `PostToolUseFailure:Bash` synthesis), while `ask_question` replies remain\n"
        "  unexposed (so `merge_guard_pre` is not enforced by default; only\n"
        "  `git_commit_check` is enforced by default in `shadow` mode). `PostToolUse`\n"
        "  stdout does not accept `injectSteps`, so post-tool notices queue and drain\n"
        "  on `PostInvocation` / the next `PreInvocation`.\n"
        "- **Actor identity**: `conversationId` vs `rootConversationId` deterministically\n"
        "  identifies child subagents as `teammate` alongside parent\n"
        "  `PostToolUse(invoke_subagent)` child-UUID persona mapping; `defaultRole`\n"
        f"{actor_identity_tail}"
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
                if is_read_only and agy_tool not in _READ_ONLY_REVIEWER_TOOL_ALLOWLIST:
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


def _render_agent_md(
    persona: Persona,
    *,
    platform_notes: str = "",
    include_mcp: bool = True,
    include_skills: bool = True,
) -> str:
    """Render one Antigravity ``agents/<name>.md`` with valid YAML frontmatter."""
    name = _validate_safe_entry_name(persona.name, "agent")
    is_orchestrator = name == "pact-orchestrator"
    is_read_only = name in _READ_ONLY_REVIEWER_ROLES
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
        f"inheritMcp: {'false' if (is_read_only or not include_mcp) else 'true'}",
        "inheritCustomizations: true",
        "---",
    ]
    body = persona.body.lstrip("\n")
    if is_orchestrator:
        default_notes = _default_orchestrator_notes(
            include_mcp=include_mcp, include_skills=include_skills
        )
        notes_block = platform_notes.strip() or default_notes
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
    fence_char = ""
    fence_len = 0
    headings: list[str] = []
    collecting_excerpt = True

    for raw_line in full_body.splitlines():
        if not in_code_fence:
            fence_tok = _fence_open_token(raw_line)
            if fence_tok is not None:
                in_code_fence = True
                fence_char = fence_tok[0]
                fence_len = len(fence_tok)
                collecting_excerpt = False
                continue
        else:
            if _is_fence_close(raw_line, fence_char, fence_len):
                in_code_fence = False
            continue
        lstrip_spaces = raw_line.lstrip(" ")
        leading_spaces = len(raw_line) - len(lstrip_spaces)
        is_atx_indent = leading_spaces <= 3 and not raw_line.startswith("\t")
        stripped = raw_line.strip()
        if is_atx_indent and lstrip_spaces.startswith("# ") and title is None:
            title = lstrip_spaces.strip()
            continue
        if is_atx_indent and lstrip_spaces.startswith("## "):
            collecting_excerpt = False
            if len(headings) < _WRAPPED_MAX_HEADINGS:
                headings.append(lstrip_spaces[3:].strip())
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
    full_ref_abs: Path | None = None,
    portable_plugin_root_note: bool = False,
    full_ref_bytes: int | None = None,
    include_outline: bool = True,
) -> str:
    """Render a concise ``<= MAX_SKILL_BODY_BYTES`` total-UTF-8 wrapper pointing to relative ``references/full.md``.

    ``full_ref_abs`` is accepted solely for backward signature compatibility and
    is never written into the generated Markdown (F-07 portability). When
    ``include_outline`` is False (used when re-rendering a depth-2 stub from a
    depth-3 ``references/full*.md`` file, R45-C-S3/R45-S2), no title, excerpt,
    or heading text is extracted from ``full_body`` so depth-3 relative links
    cannot leak into depth-2 ``SKILL.md``.
    """
    del full_ref_abs
    safe_name = _validate_safe_entry_name(name, "skill")
    clean_desc = description.strip() or f"PACT {safe_name} skill"

    def _build_header(desc_text: str) -> str:
        return (
            "\n".join(
                [
                    "---",
                    _yaml_field("name", safe_name),
                    _yaml_field("description", desc_text),
                    "---",
                ]
            )
            + "\n\n"
        )

    reported_bytes = (
        full_ref_bytes if full_ref_bytes is not None else len(full_body.encode("utf-8"))
    )
    plugin_root_note = (
        f"> **Portable workspace note**: Before running `${{PACT_PLUGIN_ROOT}}/...` "
        f"commands in `{full_ref_rel}` via `run_command`, export `PACT_PLUGIN_ROOT` "
        "from the `SessionStart` `PACT plugin: ... (root: <path>)` line or "
        "`PACT_PLUGIN_ROOT=\"$(python3 -c 'from pact_harness.paths import resolve_plugin_root; p = resolve_plugin_root(); assert p; print(p)')\"`."
        if portable_plugin_root_note
        else ""
    )
    header_prefix = _build_header(clean_desc)

    if include_outline:
        title, excerpt, headings = _extract_skill_outline(full_body)
        heading_line = title or f"# {safe_name}"
        parts: list[str] = [
            heading_line,
            "",
            (
                f"> **Full instructions ({reported_bytes:,} bytes)**: This skill exceeds "
                f"Antigravity's {MAX_SKILL_BODY_BYTES:,}-byte inline `SKILL.md` limit. "
                f"Before executing this workflow or applying this skill, call `read_file` on "
                f"`{full_ref_rel}` in this skill directory to read the complete instructions."
            ),
        ]
        if plugin_root_note:
            parts.extend(["", plugin_root_note])
        if excerpt:
            parts.extend(["", "## Overview", "", excerpt])
        if headings:
            parts.extend(["", "## Sections in Full Reference", ""])
            parts.extend(f"- {heading}" for heading in headings)

        body = "\n".join(parts).rstrip() + "\n"
        rendered = header_prefix + body
        if len(rendered.encode("utf-8")) <= MAX_SKILL_BODY_BYTES:
            return rendered
    else:
        heading_line = f"# {safe_name}"

    header_only_parts: list[str] = [
        heading_line,
        "",
        (
            f"> **Full instructions ({reported_bytes:,} bytes)**: This skill exceeds "
            f"Antigravity's {MAX_SKILL_BODY_BYTES:,}-byte inline `SKILL.md` limit. "
            f"Before executing this workflow or applying this skill, call `read_file` on "
            f"`{full_ref_rel}` in this skill directory to read the complete instructions."
        ),
    ]
    if plugin_root_note:
        header_only_parts.extend(["", plugin_root_note])
    rendered = header_prefix + "\n".join(header_only_parts).rstrip() + "\n"
    if len(rendered.encode("utf-8")) <= MAX_SKILL_BODY_BYTES:
        return rendered

    if plugin_root_note:
        minimal_with_note = (
            f"{heading_line}\n\n"
            f"Call `read_file` on `{full_ref_rel}` in this skill "
            "directory for the full instructions.\n\n"
            f"{plugin_root_note}\n"
        )
        rendered = header_prefix + minimal_with_note
        if len(rendered.encode("utf-8")) <= MAX_SKILL_BODY_BYTES:
            return rendered

    minimal_body = (
        f"{heading_line}\n\n"
        f"Call `read_file` on `{full_ref_rel}` in this skill "
        "directory for the full instructions.\n"
    )
    rendered = header_prefix + minimal_body
    if len(rendered.encode("utf-8")) <= MAX_SKILL_BODY_BYTES:
        return rendered

    minimal_body = (
        f"# {safe_name}\n\n"
        f"Call `read_file` on `{full_ref_rel}` in this skill "
        "directory for the full instructions.\n"
    )
    rendered = header_prefix + minimal_body
    if len(rendered.encode("utf-8")) <= MAX_SKILL_BODY_BYTES:
        return rendered

    # R9-S2: binary-search the longest description prefix keeping total UTF-8
    # rendered SKILL.md (YAML frontmatter + minimal body) <= MAX_SKILL_BODY_BYTES.
    minimal_bytes = len(minimal_body.encode("utf-8"))
    low, high = 0, len(clean_desc)
    best_desc = ""
    while low <= high:
        mid = (low + high) // 2
        candidate_desc = (
            (clean_desc[:mid].rstrip() + "...")
            if mid < len(clean_desc)
            else clean_desc
        )
        candidate_total = len(_build_header(candidate_desc).encode("utf-8")) + minimal_bytes
        if candidate_total <= MAX_SKILL_BODY_BYTES:
            best_desc = candidate_desc
            low = mid + 1
        else:
            high = mid - 1
    rendered = _build_header(best_desc) + minimal_body
    if len(rendered.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
        rendered = _build_header("") + minimal_body
    return rendered


def _render_command_skill_md(command: Command) -> tuple[str, str | None]:
    """Render one compiled PACT command as ``(skill_md, full_ref_body_or_none)``."""
    name = _validate_safe_entry_name(command.name, "command skill")
    description = command.description.strip() or f"PACT {name} command"
    body = command.body.lstrip("\n")
    if body and not body.endswith("\n"):
        body += "\n"
    header = [
        "---",
        _yaml_field("name", name),
        _yaml_field("description", description),
        "---",
    ]
    rendered = "\n".join(header) + "\n\n" + body
    if len(rendered.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
        return "", body
    return rendered, None


def _is_owned_skill_link(link: Path, roots: Sequence[Path]) -> bool:
    """Whether ``link`` is a symlink pointing inside one of our vendored skills trees."""
    if not link.is_symlink():
        return False
    try:
        resolved = link.resolve()
    except (OSError, RuntimeError):
        return False
    for root in roots:
        try:
            resolved.relative_to((root / "skills").resolve())
            return True
        except (OSError, ValueError, RuntimeError):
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


def _assert_no_dot_segments(
    raw_value: str,
    field_name: str,
    *,
    hint: str = "",
) -> None:
    """Refuse ``.`` and ``..`` segments in ``raw_value`` before expansion/resolution."""
    normalized = raw_value.replace("\\", "/")
    segments = [seg for seg in normalized.split("/") if seg]
    if any(seg in {".", ".."} for seg in segments) or any(
        part in {".", ".."} for part in Path(raw_value).parts
    ):
        raise AntigravityInstallError(
            f"{field_name} path {raw_value!r} must not contain relative dot segments "
            f"('.' or '..'){hint}"
        )


def _assert_no_parent_traversal(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
) -> None:
    """Refuse ``..`` parent-traversal segments while preserving single ``.`` (R11-B2)."""
    raw_text = os.fspath(raw_value)
    if not isinstance(raw_text, str):
        raise AntigravityInstallError(f"{field_name} must be a path string{hint}")
    normalized = raw_text.replace("\\", "/")
    segments = [seg for seg in normalized.split("/") if seg]
    if any(seg == ".." for seg in segments) or any(
        part == ".." for part in Path(raw_text).parts
    ):
        raise AntigravityInstallError(
            f"{field_name} path {raw_text!r} must not contain parent-traversal "
            f"segments ('..'){hint}"
        )


def _assert_non_symlink_config_path(
    path: Path,
    field_name: str,
    *,
    hint: str = "",
) -> None:
    """Refuse direct symlinks at ``path`` (and immediate parent for ``warmSocket``).

    Symlinked parent mount directories (for example ``/home -> /var/home`` or
    ``sym-home/alice/.pact``) are permitted, matching
    ``_assert_contained_destination`` and ``cli._validate_antigravity_cli_path``.
    ``warmSocket`` additionally refuses a symlinked immediate parent directory
    to match ``warm.serve()`` and ``_validate_warm_socket()``.
    """
    try:
        is_leaf_symlink = path.is_symlink()
    except OSError as exc:
        raise AntigravityInstallError(
            f"{field_name} path {path} is invalid ({exc}){hint}"
        ) from exc
    if is_leaf_symlink:
        raise AntigravityInstallError(
            f"{field_name} path {path} is a symlink; refusing symlinked path{hint}"
        )
    if field_name in ("warmSocket", "warm_socket", "--warm-socket"):
        try:
            is_parent_symlink = path.parent.is_symlink()
        except OSError as exc:
            raise AntigravityInstallError(
                f"{field_name} parent {path.parent} is invalid ({exc}){hint}"
            ) from exc
        if is_parent_symlink:
            raise AntigravityInstallError(
                f"{field_name} parent {path.parent} is a symlink; refusing symlinked path{hint}"
            )


def _has_unsafe_path_control(value: str) -> bool:
    """Return True if ``value`` contains NUL, C0/DEL/C1, line-separator, or bidi controls."""
    return bool(_UNSAFE_PATH_CONTROL_RE.search(value))


def _assert_no_unsafe_path_control(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
) -> str:
    """Refuse NUL or control/bidi characters in a path/executable string (R7-B2/R7-B3)."""
    raw_text = os.fspath(raw_value)
    if not isinstance(raw_text, str):
        raise AntigravityInstallError(f"{field_name} must be a path string{hint}")
    if _has_unsafe_path_control(raw_text):
        raise AntigravityInstallError(
            f"{field_name} must not contain NUL or control/bidi characters{hint}"
        )
    return raw_text


def _normalize_config_path(
    raw_value: Path | str,
    field_name: str,
    *,
    hint: str = "",
    require_absolute: bool = True,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Validate and normalize a configured path (reject controls, dot segments, symlinks; R62-S2)."""
    raw_text = _assert_no_unsafe_path_control(raw_value, field_name, hint=hint)
    if not raw_text.strip():
        raise AntigravityInstallError(f"{field_name} must not be empty{hint}")
    _assert_no_dot_segments(raw_text, field_name, hint=hint)
    expanded = _safe_expanduser(raw_text, field_name, hint=hint, env=env, home=home)
    _assert_no_unsafe_path_control(str(expanded), field_name, hint=hint)
    _assert_no_dot_segments(str(expanded), field_name, hint=hint)
    if not expanded.is_absolute():
        if require_absolute:
            raise AntigravityInstallError(
                f"{field_name} must be an absolute path: {raw_text!r}{hint}"
            )
        cwd = Path.cwd()
        _assert_no_unsafe_path_control(str(cwd), field_name, hint=hint)
        _assert_no_dot_segments(str(cwd), field_name, hint=hint)
        expanded = cwd / expanded
    _assert_non_symlink_config_path(expanded, field_name, hint=hint)
    return expanded


ANTIGRAVITY_PYTHON_BASENAME_RE = re.compile(
    r"^python(?:3(?:\.\d+)*[a-z]?)?(?:\.exe)?$", re.IGNORECASE
)


def normalize_antigravity_python(
    raw_python: str,
    *,
    scope: str = "global",
    label: str = "--python",
    hint: str = "",
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> str:
    """Validate and normalize an Antigravity ``--python`` / preserved ``python`` interpreter value (R61-C-S1).

    Rejects control/bidi characters (before stripping), empty/blank values,
    trailing path separators, ``.``/``..`` segments, relative paths containing
    path separators, non-Python basenames, and (for explicit absolute/tilde
    paths across both scopes, plus bare ``PATH`` names on ``scope="global"``)
    missing, non-executable, non-regular, or non-Python resolved targets (such
    as a symlink named ``python3`` pointing to ``/bin/sh``). Expands leading
    ``~`` strictly via ``_safe_expanduser()`` so generated ``hooks.json``,
    ``mcp_config.json``, and ``pact-config.json`` carry a real absolute path.
    """
    raw_text = _assert_no_unsafe_path_control(raw_python, label, hint=hint)
    cleaned = raw_text.strip()
    if not cleaned:
        raise AntigravityInstallError(f"{label} must not be empty{hint}")
    if cleaned.endswith(("/", "\\")):
        raise AntigravityInstallError(
            f"{label} {cleaned!r} must name a Python executable, not a directory{hint}"
        )
    _assert_no_dot_segments(cleaned, label, hint=hint)

    is_explicit_path = False
    if cleaned.startswith("~"):
        expanded = _safe_expanduser(cleaned, label, hint=hint, env=env, home=home)
        expanded_str = _assert_no_unsafe_path_control(str(expanded), label, hint=hint)
        if expanded_str.endswith(("/", "\\")):
            raise AntigravityInstallError(
                f"{label} {cleaned!r} must name a Python executable, not a directory{hint}"
            )
        _assert_no_dot_segments(expanded_str, label, hint=hint)
        if not expanded.is_absolute():
            raise AntigravityInstallError(
                f"{label} {cleaned!r} must resolve to an absolute path{hint}"
            )
        normalized = expanded_str
        is_explicit_path = True
    elif Path(cleaned).is_absolute():
        normalized = cleaned
        is_explicit_path = True
    else:
        if "/" in cleaned or "\\" in cleaned:
            raise AntigravityInstallError(
                f"relative path {label} {cleaned!r} is not allowed; "
                f"pass a bare Python executable name or an absolute path{hint}"
            )
        normalized = cleaned

    if not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(Path(normalized).name):
        raise AntigravityInstallError(
            f"{label} {cleaned!r} is not an allowed Python interpreter{hint}"
        )

    def _verify_executable_python(candidate_path: str) -> None:
        if not os.path.isfile(candidate_path) or not os.access(candidate_path, os.X_OK):
            raise AntigravityInstallError(
                f"{label} {candidate_path!r} is missing or not executable{hint}"
            )
        try:
            resolved = Path(candidate_path).resolve()
            resolved_st = os.lstat(resolved)
        except (OSError, ValueError, RuntimeError) as exc:
            raise AntigravityInstallError(
                f"cannot resolve {label} {candidate_path!r}: {exc}{hint}"
            ) from exc
        if not stat.S_ISREG(
            resolved_st.st_mode
        ) or not ANTIGRAVITY_PYTHON_BASENAME_RE.fullmatch(resolved.name):
            raise AntigravityInstallError(
                f"{label} {candidate_path!r} does not resolve to a Python interpreter{hint}"
            )

    if is_explicit_path:
        _verify_executable_python(normalized)
    elif scope == "global":
        effective_path = (
            env.get("PATH")
            if env is not None and "PATH" in env
            else os.environ.get("PATH")
        )
        located = shutil.which(normalized, path=effective_path)
        if located is None:
            raise AntigravityInstallError(
                f"{label} {normalized!r} not found on PATH{hint}"
            )
        _assert_no_unsafe_path_control(located, label, hint=hint)
        _assert_no_dot_segments(located, label, hint=hint)
        _verify_executable_python(located)

    return normalized


def _assert_state_root_dir_or_missing(
    path: Path,
    field_name: str = "stateRoot",
    *,
    hint: str = "",
) -> None:
    """Verify ``path`` is either missing or a real directory via ``os.lstat()`` (R46-N1)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise AntigravityInstallError(
            f"{field_name} {path} is not a valid directory path ({exc}){hint}"
        ) from exc
    if not stat.S_ISDIR(st.st_mode):
        raise AntigravityInstallError(
            f"{field_name} {path} exists and is not a directory{hint}"
        )


def _assert_contained_destination(
    base: Path,
    rel_parts: tuple[str, ...],
    *,
    action: str,
) -> Path:
    """Refuse symlinked/non-directory ``base`` and symlinked ancestors down to ``destination``."""
    if base.is_symlink():
        raise AntigravityInstallError(
            f"{base} is a symlink; refusing to {action} through a symlinked path"
        )
    if base.exists() and not base.is_dir():
        raise AntigravityInstallError(
            f"{base} exists and is not a directory; refusing to {action}"
        )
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
    except (OSError, RuntimeError) as exc:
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


def _preflight_destination_entries(
    destination: Path,
    *,
    include_mcp: bool = True,
    include_skills: bool = True,
) -> None:
    """Audit generated plugin root files and subdirs for symlinks or type collisions (R11-S2)."""
    del include_mcp, include_skills
    manifest_path = destination / MANIFEST_NAME
    config_path = destination / CONFIG_NAME
    plugin_json_path = destination / "plugin.json"
    hooks_path = destination / "hooks.json"
    mcp_target_path = destination / "mcp_config.json"
    assets_dir = destination / "assets"
    logo_path = assets_dir / "logo.svg"
    scripts_dir = destination / "scripts"
    hook_shim_path = scripts_dir / "pact-hook.py"
    rules_dir = destination / "rules"
    rules_path = rules_dir / "AGENTS.md"
    protocols_dir = destination / "protocols"
    reference_dir = destination / "reference"
    hooks_dir = destination / "hooks"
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
        (protocols_dir, "protocols directory"),
        (reference_dir, "reference directory"),
        (hooks_dir, "hooks directory"),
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


def _is_python_rel_path(rel_posix: str) -> bool:
    """Return True for POSIX relative paths targeting a Python source module (``.py``)."""
    return rel_posix.endswith(".py")


def _audit_source_tree_against_destination(
    src_dir: Path,
    dst_dir: Path,
    *,
    containment_root: Path | None = None,
    previous_source_roots: Sequence[Path] = (),
    label: str = "vendored entry",
    file_filter: Callable[[str], bool] | None = None,
    reject_source_symlinks: bool = False,
) -> None:
    """Pure read-only preflight walk mirroring ``_copy_skill_tree()`` (R25-C-S1, R64-C-B1).

    Refuses destination foreign symlinks and dir/file type collisions across all
    incoming source subpaths before ``ensure_venv()`` or any destination write,
    while allowing owned legacy symlinks (``_is_owned_skill_link``) to be
    replaced cleanly during upgrade. When ``file_filter`` is provided, only
    destination ancestors and leaves for matching relative file paths are
    audited. When ``reject_source_symlinks`` is True, any symlink at or inside
    ``src_dir`` (ignoring OS/bytecode metadata) is refused.
    """
    raw_bound = containment_root if containment_root is not None else src_dir
    try:
        bound_root = raw_bound.resolve()
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve containment root {raw_bound}: {exc}"
        ) from exc
    resolved_src = _resolve_contained_asset(src_dir, bound_root)
    if reject_source_symlinks and src_dir.is_symlink():
        raise AntigravityInstallError(
            f"vendored source directory {src_dir} is a symlink; refusing to copy"
        )
    try:
        root_stat = os.stat(resolved_src)
    except OSError as exc:
        raise AntigravityInstallError(f"cannot stat source directory {src_dir}: {exc}") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise AntigravityInstallError(f"source path {src_dir} is not a directory")

    visited_dirs: set[tuple[int, int]] = {(root_stat.st_dev, root_stat.st_ino)}
    initial_dst = dst_dir if dst_dir.is_dir() and not dst_dir.is_symlink() else None

    def _audit_filtered_dst_path(rel_parts: tuple[str, ...]) -> None:
        if initial_dst is None or not rel_parts:
            return
        current = initial_dst
        last_idx = len(rel_parts) - 1
        for idx, part in enumerate(rel_parts):
            current = current / part
            if current.is_symlink():
                if not _is_owned_skill_link(current, previous_source_roots):
                    raise AntigravityInstallError(
                        f"{current} is a foreign symlink; refusing to overwrite"
                    )
                return
            if idx < last_idx:
                if current.exists() and not current.is_dir():
                    raise AntigravityInstallError(
                        f"{current} exists and is not a directory"
                    )
                if not current.exists():
                    return
            else:
                if current.exists() and current.is_dir():
                    raise AntigravityInstallError(
                        f"{current} is a directory; refusing to overwrite {label}"
                    )

    def _walk(cur_src: Path, cur_dst: Path | None, rel_parts: tuple[str, ...]) -> None:
        for child in sorted(cur_src.iterdir(), key=lambda entry: entry.name):
            if _is_ignored_vendored_entry(child.name):
                continue
            child_name = _validate_safe_asset_name(child.name, label)
            child_parts = (*rel_parts, child_name)
            child_rel = "/".join(child_parts)
            dst_child = cur_dst / child_name if cur_dst is not None else None

            try:
                child_lstat = os.lstat(child)
            except OSError as exc:
                raise AntigravityInstallError(
                    f"cannot inspect vendored entry {child}: {exc}"
                ) from exc

            if stat.S_ISLNK(child_lstat.st_mode):
                resolved_child = _resolve_contained_asset(child, bound_root)
                if reject_source_symlinks:
                    raise AntigravityInstallError(
                        f"vendored source entry {child} is a symlink; refusing to copy"
                    )
                try:
                    target_stat = os.stat(resolved_child)
                except OSError as exc:
                    raise AntigravityInstallError(
                        f"cannot stat resolved symlink {child} -> {resolved_child}: {exc}"
                    ) from exc
                source_target = resolved_child
            else:
                target_stat = child_lstat
                source_target = child

            if stat.S_ISDIR(target_stat.st_mode):
                dir_key = (target_stat.st_dev, target_stat.st_ino)
                if dir_key in visited_dirs:
                    raise AntigravityInstallError(
                        f"cyclic directory symlink detected in vendored tree: {child}"
                    )
                next_dst: Path | None = None
                if file_filter is None and dst_child is not None:
                    if dst_child.is_symlink():
                        if not _is_owned_skill_link(dst_child, previous_source_roots):
                            raise AntigravityInstallError(
                                f"{dst_child} is a foreign symlink; refusing to overwrite"
                            )
                    elif dst_child.exists() and not dst_child.is_dir():
                        raise AntigravityInstallError(
                            f"{dst_child} exists and is not a directory"
                        )
                    elif dst_child.is_dir():
                        next_dst = dst_child
                visited_dirs.add(dir_key)
                try:
                    _walk(source_target, next_dst, child_parts)
                finally:
                    visited_dirs.discard(dir_key)
            elif stat.S_ISREG(target_stat.st_mode):
                if file_filter is not None:
                    if not file_filter(child_rel):
                        continue
                    _audit_filtered_dst_path(child_parts)
                elif dst_child is not None:
                    if dst_child.is_symlink():
                        if not _is_owned_skill_link(dst_child, previous_source_roots):
                            raise AntigravityInstallError(
                                f"{dst_child} is a foreign symlink; refusing to overwrite"
                            )
                    elif dst_child.exists() and dst_child.is_dir():
                        raise AntigravityInstallError(
                            f"{dst_child} is a directory; refusing to overwrite {label}"
                        )
            else:
                raise AntigravityInstallError(
                    f"vendored entry {child} is not a regular file or directory; refusing to copy"
                )

    _walk(resolved_src, initial_dst, ())


def _validated_source_vendored_skills(
    resolved_plugin_root: Path,
) -> list[tuple[str, Path]]:
    """Validate and return ``(skill_name, resolved_skill_dir)`` contained inside ``resolved_plugin_root``.

    Rejects escaping or dangling ``skills/`` symlinks, non-directory ``skills``
    entries, escaping ``skills/<name>`` symlinks, and escaping
    ``skills/<name>/SKILL.md`` symlinks BEFORE ``compile_playbook()`` or any
    install write can read through them (R40-B1/R40-S1).
    """
    source_skills_dir = resolved_plugin_root / "skills"
    if not source_skills_dir.is_symlink() and not source_skills_dir.exists():
        return []
    resolved_skills_dir = _resolve_contained_asset(source_skills_dir, resolved_plugin_root)
    if not resolved_skills_dir.is_dir():
        raise AntigravityInstallError(
            f"vendored skills path {source_skills_dir} is not a directory"
        )
    validated: list[tuple[str, Path]] = []
    for src_skill_dir in vendored_skills(resolved_plugin_root):
        skill_name = _validate_safe_entry_name(src_skill_dir.name, "vendored skill")
        resolved_skill_dir = _resolve_contained_asset(src_skill_dir, resolved_plugin_root)
        if not resolved_skill_dir.is_dir():
            raise AntigravityInstallError(
                f"vendored skill path {src_skill_dir} is not a directory"
            )
        _resolve_contained_asset(resolved_skill_dir / "SKILL.md", resolved_skill_dir)
        validated.append((skill_name, resolved_skill_dir))
    return validated


def _validate_source_plugin_tree(
    resolved_plugin_root: Path,
    *,
    display_source: Path | None = None,
) -> list[tuple[str, Path]]:
    """Enforce complete symlink containment across every source path under ``resolved_plugin_root`` (R43-C-B2).

    Validates ``hooks/``, ``hooks/hooks.json``, optional ``.claude-plugin/`` &
    ``.claude-plugin/plugin.json``, ``agents/`` & ``agents/*.md``, ``commands/``
    & ``commands/*.md``, ``protocols/``, ``reference/``, and ``skills/`` BEFORE
    ``compile_playbook()``, ``_compute_coverage_counts()``, ``ensure_venv()``,
    or any destination write.
    """
    source_label = display_source if display_source is not None else resolved_plugin_root

    hooks_dir = resolved_plugin_root / "hooks"
    if not hooks_dir.is_symlink() and not hooks_dir.exists():
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    resolved_hooks_dir = _resolve_contained_asset(hooks_dir, resolved_plugin_root)
    if not resolved_hooks_dir.is_dir():
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (hooks is not a directory)"
        )
    hooks_json = resolved_hooks_dir / "hooks.json"
    if not hooks_json.is_symlink() and not hooks_json.exists():
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    resolved_hooks_json = _resolve_contained_asset(hooks_json, resolved_plugin_root)
    if not resolved_hooks_json.is_file():
        raise AntigravityInstallError(
            f"{source_label} is not a PACT plugin tree (hooks/hooks.json is not a regular file)"
        )

    claude_plugin_dir = resolved_plugin_root / ".claude-plugin"
    if claude_plugin_dir.is_symlink() or claude_plugin_dir.exists():
        resolved_cp_dir = _resolve_contained_asset(claude_plugin_dir, resolved_plugin_root)
        if not resolved_cp_dir.is_dir():
            raise AntigravityInstallError(
                f"plugin metadata path {claude_plugin_dir} is not a directory"
            )
        cp_json = resolved_cp_dir / "plugin.json"
        if cp_json.is_symlink() or cp_json.exists():
            resolved_cp_json = _resolve_contained_asset(cp_json, resolved_plugin_root)
            if not resolved_cp_json.is_file():
                raise AntigravityInstallError(
                    f"plugin metadata file {cp_json} is not a regular file"
                )

    for md_dir_name, entry_label in (("agents", "agent"), ("commands", "command")):
        src_md_dir = resolved_plugin_root / md_dir_name
        if src_md_dir.is_symlink() or src_md_dir.exists():
            resolved_md_dir = _resolve_contained_asset(src_md_dir, resolved_plugin_root)
            if not resolved_md_dir.is_dir():
                raise AntigravityInstallError(
                    f"plugin {entry_label}s path {src_md_dir} is not a directory"
                )
            for entry in sorted(resolved_md_dir.iterdir(), key=lambda p: p.name):
                if entry.name.endswith(".md"):
                    resolved_entry = _resolve_contained_asset(entry, resolved_plugin_root)
                    if not resolved_entry.is_file():
                        raise AntigravityInstallError(
                            f"plugin {entry_label} file {entry} is not a regular file"
                        )

    for doc_dir_name in ("protocols", "reference"):
        src_doc_dir = resolved_plugin_root / doc_dir_name
        if src_doc_dir.is_symlink() or src_doc_dir.exists():
            resolved_doc_dir = _resolve_contained_asset(src_doc_dir, resolved_plugin_root)
            if not resolved_doc_dir.is_dir():
                raise AntigravityInstallError(
                    f"plugin {doc_dir_name} path {src_doc_dir} is not a directory"
                )

    return _validated_source_vendored_skills(resolved_plugin_root)


def _build_command_stem_map(playbook: Any | None) -> dict[str, str]:
    """Map compiled command source stems and names to their canonical command skill names."""
    command_stem_map: dict[str, str] = {}
    if playbook is None:
        return command_stem_map
    for cmd in playbook.commands:
        safe_cmd_name = _validate_safe_entry_name(cmd.name, "command skill")
        command_stem_map[Path(cmd.source).stem.lower()] = safe_cmd_name
        command_stem_map[safe_cmd_name.lower()] = safe_cmd_name
    return command_stem_map


def _vendored_skill_full_ref_name(source_skill_dir: Path) -> str:
    """Return ``'full-skill.md'`` iff contained ``source_skill_dir/references`` ships a ``full.md`` entry."""
    source_refs_dir = source_skill_dir / "references"
    resolved_refs: Path | None = None
    if source_refs_dir.is_symlink():
        candidate = _resolve_contained_asset(source_refs_dir, source_skill_dir)
        if candidate.is_dir():
            resolved_refs = candidate
    elif source_refs_dir.is_dir():
        resolved_refs = source_refs_dir
    if resolved_refs is not None:
        ref_full = resolved_refs / "full.md"
        if ref_full.is_symlink() or ref_full.exists():
            return "full-skill.md"
    return "full.md"


def _resolve_owned_previous_wrapped_commands(
    existing_manifest: Mapping[str, Any] | None,
    *,
    previous_command_skills: Sequence[str],
    previous_wrapped_vendored: set[str],
) -> set[str]:
    """Return previously installed command skills whose ``references/full.md`` is installer-owned."""
    if existing_manifest is None:
        return set()
    prev_cmd_set = {
        _validate_safe_entry_name(cmd_name, "command skill")
        for cmd_name in previous_command_skills
    }
    if "wrappedSkillNames" not in existing_manifest:
        # Legacy manifest omitting wrappedSkillNames: preserve backward-compatible ownership.
        return prev_cmd_set
    prev_wrapped_all = set(_extract_manifest_str_list(existing_manifest, "wrappedSkillNames"))
    return (prev_wrapped_all - previous_wrapped_vendored) & prev_cmd_set


def _transform_vendored_skill_md(
    text: str,
    *,
    skill_name: str,
    destination: Path,
    scope: str,
    resolved_plugin_root: Path,
    command_stem_map: Mapping[str, str],
    rel_depth: int = 0,
) -> str:
    """Apply Step 8 ``CLAUDE_SKILL_DIR`` and command-link rewrites to a vendored skill Markdown file."""
    rewritten = _rewrite_skill_dir_refs(
        text,
        skill_name=skill_name,
        destination=destination,
        scope=scope,
        resolved_plugin_root=resolved_plugin_root,
    )
    return _rewrite_vendored_skill_command_links(
        rewritten,
        command_stem_map=command_stem_map,
        rel_depth=rel_depth,
    )


def _audit_wrapped_skill_target(
    skill_dir: Path,
    *,
    full_ref_name: str,
    is_command: bool,
    previous_source_roots: Sequence[Path],
    allow_existing_regular_file: bool,
) -> None:
    """Fail closed before writing a wrapped skill's ``references/{full_ref_name}`` (R78-Cold-S1).

    Skips missing or top-level symlinked skill directories (owned legacy
    symlinks are unlinked before fresh directory creation; foreign symlinks
    are skipped by R8-B1). For existing real skill directories:
    - Refuses foreign symlinks or non-directory entries at ``references/``
      (while returning without traversing owned vendored ``references/``
      symlinks that Step 8 unlinks before creating a real directory).
    - Refuses foreign symlinks (or any symlink on command skills), directories,
      non-regular files (FIFO/socket/device), AND untracked pre-existing
      regular user files (when ``allow_existing_regular_file`` is False) at
      ``references/{full_ref_name}``.
    """
    if skill_dir.is_symlink() or not skill_dir.exists() or not skill_dir.is_dir():
        return

    refs_dir = skill_dir / "references"
    if is_command:
        _assert_absent_or_real_dir(refs_dir, "command skill references directory")
    else:
        if refs_dir.is_symlink():
            if _is_owned_skill_link(refs_dir, previous_source_roots):
                return
            raise AntigravityInstallError(
                f"{refs_dir} is a foreign symlink; refusing to overwrite"
            )
        if refs_dir.exists() and not refs_dir.is_dir():
            raise AntigravityInstallError(f"{refs_dir} exists and is not a directory")

    if not refs_dir.is_dir():
        return

    label = "command skill full reference" if is_command else "vendored skill full reference"
    full_dest = refs_dir / full_ref_name
    try:
        st_full = os.lstat(full_dest)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise AntigravityInstallError(
            f"{full_dest} is invalid ({exc}); refusing to overwrite {label}"
        ) from exc

    if stat.S_ISLNK(st_full.st_mode):
        if is_command or not _is_owned_skill_link(full_dest, previous_source_roots):
            raise AntigravityInstallError(
                f"{full_dest} is a foreign symlink; refusing to overwrite {label}"
            )
        return
    if stat.S_ISDIR(st_full.st_mode):
        raise AntigravityInstallError(
            f"{full_dest} is a directory; refusing to overwrite {label}"
        )
    if not stat.S_ISREG(st_full.st_mode):
        raise AntigravityInstallError(
            f"{full_dest} is not a regular file; refusing to overwrite {label}"
        )
    if not allow_existing_regular_file:
        raise AntigravityInstallError(
            f"{full_dest} already exists and is not owned by this installer; "
            f"refusing to overwrite {label}"
        )


def _predict_wrapped_skills(
    destination: Path,
    *,
    resolved_plugin_root: Path,
    playbook: Any | None,
    skill_entries: Sequence[tuple[str, Path]],
    previous_command_set: set[str],
    previous_copied_vendored: set[str],
    previous_wrapped_vendored: set[str],
    previous_source_roots: Sequence[Path],
    scope: str,
    command_stem_map: Mapping[str, str],
) -> dict[str, tuple[str, bool]]:
    """Pure read-only in-memory prediction of every owned skill that will wrap in Step 8 or Step 8c.

    Returns ``{skill_name: (full_ref_name, is_command)}`` without writing a
    single byte to disk, faithfully mirroring Step 8 transformations and
    Step 8c fixed-point ``#anchor`` retargeting (R78-Cold-S1).
    """
    skills_dir = destination / "skills"
    if not skills_dir.is_dir():
        return {}
    portable_ws = scope == "workspace"

    owned_vendored_to_install: list[tuple[str, Path]] = []
    has_existing_real_owned_dir = False
    for skill_name, resolved_skill_dir in skill_entries:
        dest_entry = skills_dir / skill_name
        if dest_entry.is_symlink():
            if not _is_owned_skill_link(dest_entry, previous_source_roots):
                continue
        elif dest_entry.exists():
            if not dest_entry.is_dir():
                continue
            is_owned_dest = (
                skill_name in previous_copied_vendored
                or _is_owned_wrapped_vendored_dir(
                    dest_entry,
                    skill_name,
                    previous_wrapped_vendored,
                    previous_source_roots,
                )
            )
            if not is_owned_dest:
                continue
            has_existing_real_owned_dir = True
        owned_vendored_to_install.append((skill_name, resolved_skill_dir))

    owned_commands_to_install: list[tuple[str, Any]] = []
    if playbook is not None:
        for command in playbook.commands:
            cmd_name = _validate_safe_entry_name(command.name, "command skill")
            cmd_dir = skills_dir / cmd_name
            is_owned_cmd = cmd_name in previous_command_set
            if not is_owned_cmd and (cmd_dir.is_symlink() or cmd_dir.exists()):
                continue
            if cmd_dir.is_dir() and not cmd_dir.is_symlink():
                has_existing_real_owned_dir = True
            owned_commands_to_install.append((cmd_name, command))

    if not has_existing_real_owned_dir:
        return {}

    split_targets: dict[str, tuple[str, set[str], set[str]]] = {}
    predicted_wraps: dict[str, tuple[str, bool]] = {}
    unwrapped_skills: dict[str, tuple[str, str, bool]] = {}

    for skill_name, resolved_skill_dir in owned_vendored_to_install:
        full_ref_name = _vendored_skill_full_ref_name(resolved_skill_dir)
        full_ref_rel = f"references/{full_ref_name}"
        skill_md_path = _resolve_contained_asset(
            resolved_skill_dir / "SKILL.md", resolved_skill_dir
        )
        skill_md_bytes, _ = _read_regular_file_bytes(
            skill_md_path, allow_verified_symlink=False
        )
        try:
            skill_md_text = skill_md_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AntigravityInstallError(
                f"vendored skill file {skill_md_path} is not valid UTF-8: {exc}"
            ) from exc
        rewritten = _transform_vendored_skill_md(
            skill_md_text,
            skill_name=skill_name,
            destination=destination,
            scope=scope,
            resolved_plugin_root=resolved_plugin_root,
            command_stem_map=command_stem_map,
            rel_depth=0,
        )
        if len(rewritten.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
            front, body = split_frontmatter(rewritten)
            shifted_full = _shift_wrapped_skill_links(
                rewritten,
                command_stem_map=command_stem_map,
            )
            raw_declared = front.get("name")
            cand_name = raw_declared.strip() if isinstance(raw_declared, str) else ""
            declared_name = (
                cand_name
                if cand_name and _SAFE_ENTRY_NAME_RE.fullmatch(cand_name)
                else skill_name
            )
            declared_desc = (
                str(front.get("description") or "").strip() or f"PACT {skill_name} skill"
            )
            wrapper_md = _render_wrapped_skill_md(
                name=declared_name,
                description=declared_desc,
                full_body=body,
                full_ref_rel=full_ref_rel,
                portable_plugin_root_note=(
                    portable_ws and "${PACT_PLUGIN_ROOT}" in shifted_full
                ),
                full_ref_bytes=len(shifted_full.encode("utf-8")),
            )
            predicted_wraps[skill_name] = (full_ref_name, False)
            split_targets[skill_name] = (
                full_ref_rel,
                _extract_gfm_heading_anchors(wrapper_md),
                _extract_gfm_heading_anchors(shifted_full),
            )
        else:
            # R79-Cold-N2: Step 8c reads installed SKILL.md via Path.read_text(encoding="utf-8")
            # (universal newlines translating CRLF/CR -> LF) before checking MAX_SKILL_BODY_BYTES.
            unwrapped_skills[skill_name] = (
                rewritten.replace("\r\n", "\n").replace("\r", "\n"),
                full_ref_name,
                False,
            )

    for cmd_name, command in owned_commands_to_install:
        skill_relativized_body = _relativize_plugin_refs(
            command.body,
            resolved_plugin_root,
            portable_workspace=portable_ws,
            installed_plugin_dir=destination,
            link_depth=2,
            command_stem_map=command_stem_map,
        )
        skill_depth_body = _rewrite_command_sibling_links(
            skill_relativized_body,
            command_stem_map=command_stem_map,
            parent_prefix="../",
        )
        relativized_cmd = Command(
            name=command.name,
            description=command.description,
            argument_hint=command.argument_hint,
            body=skill_depth_body,
            source=command.source,
        )
        rendered_skill_md, full_ref_body = _render_command_skill_md(relativized_cmd)
        if full_ref_body is not None:
            full_ref_relativized = _relativize_plugin_refs(
                command.body,
                resolved_plugin_root,
                portable_workspace=portable_ws,
                installed_plugin_dir=destination,
                link_depth=3,
                command_stem_map=command_stem_map,
            )
            full_ref_disk_body = _rewrite_command_sibling_links(
                full_ref_relativized.lstrip("\n"),
                command_stem_map=command_stem_map,
                parent_prefix="../../",
            )
            if full_ref_disk_body and not full_ref_disk_body.endswith("\n"):
                full_ref_disk_body += "\n"
            wrapper_md = _render_wrapped_skill_md(
                name=cmd_name,
                description=command.description.strip() or f"PACT {cmd_name} command",
                full_body=full_ref_body,
                full_ref_rel="references/full.md",
                portable_plugin_root_note=(
                    portable_ws and "${PACT_PLUGIN_ROOT}" in full_ref_disk_body
                ),
                full_ref_bytes=len(full_ref_disk_body.encode("utf-8")),
            )
            predicted_wraps[cmd_name] = ("full.md", True)
            split_targets[cmd_name] = (
                "references/full.md",
                _extract_gfm_heading_anchors(wrapper_md),
                _extract_gfm_heading_anchors(full_ref_disk_body),
            )
        else:
            unwrapped_skills[cmd_name] = (
                rendered_skill_md.replace("\r\n", "\n").replace("\r", "\n"),
                "full.md",
                True,
            )

    if split_targets and unwrapped_skills:
        max_passes = len(unwrapped_skills) + 2
        for _ in range(max_passes):
            newly_wrapped = False
            for skill_name in list(unwrapped_skills):
                current_text, full_ref_name, is_cmd = unwrapped_skills[skill_name]
                virtual_parent = f"skills/{skill_name}"

                def _virtual_transform_pair(
                    path_part: str,
                    fragment: str,
                    _parent: str = virtual_parent,
                ) -> str:
                    if not path_part or path_part.startswith("/"):
                        return path_part
                    norm = posixpath.normpath(posixpath.join(_parent, path_part))
                    parts = norm.split("/")
                    if len(parts) != 3 or parts[0] != "skills" or parts[2] != "SKILL.md":
                        return path_part
                    target_skill = parts[1]
                    entry = split_targets.get(target_skill)
                    if entry is None:
                        return path_part
                    target_full_rel, stub_anchors, full_anchors = entry
                    frag_key = fragment.lower()
                    if frag_key in stub_anchors or frag_key not in full_anchors:
                        return path_part
                    return posixpath.relpath(
                        f"skills/{target_skill}/{target_full_rel}",
                        start=_parent,
                    )

                updated = _rewrite_markdown_links_with_fragments(
                    current_text, _virtual_transform_pair
                )
                if updated == current_text:
                    continue
                if len(updated.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
                    full_ref_rel = f"references/{full_ref_name}"
                    front, body = split_frontmatter(updated)
                    if is_cmd:
                        full_ref_text = _shift_wrapped_skill_links(
                            body.lstrip("\n"),
                            command_stem_map=command_stem_map,
                            include_inline_code=True,
                        )
                        if full_ref_text and not full_ref_text.endswith("\n"):
                            full_ref_text += "\n"
                    else:
                        full_ref_text = _shift_wrapped_skill_links(
                            updated,
                            command_stem_map=command_stem_map,
                        )
                    raw_name = front.get("name")
                    cand_name = raw_name.strip() if isinstance(raw_name, str) else ""
                    declared_name = (
                        cand_name
                        if cand_name and _SAFE_ENTRY_NAME_RE.fullmatch(cand_name)
                        else skill_name
                    )
                    declared_desc = (
                        str(front.get("description") or "").strip()
                        or f"PACT {skill_name} skill"
                    )
                    wrapper_md = _render_wrapped_skill_md(
                        name=declared_name,
                        description=declared_desc,
                        full_body=body,
                        full_ref_rel=full_ref_rel,
                        portable_plugin_root_note=(
                            portable_ws and "${PACT_PLUGIN_ROOT}" in full_ref_text
                        ),
                        full_ref_bytes=len(full_ref_text.encode("utf-8")),
                    )
                    predicted_wraps[skill_name] = (full_ref_name, is_cmd)
                    split_targets[skill_name] = (
                        full_ref_rel,
                        _extract_gfm_heading_anchors(wrapper_md),
                        _extract_gfm_heading_anchors(full_ref_text),
                    )
                    del unwrapped_skills[skill_name]
                    newly_wrapped = True
                else:
                    unwrapped_skills[skill_name] = (updated, full_ref_name, is_cmd)
            if not newly_wrapped:
                break

    return predicted_wraps


def _preflight_nested_owned_entries(
    destination: Path,
    *,
    resolved_plugin_root: Path | None,
    playbook: Any | None,
    previous_agent_names: Sequence[str],
    previous_command_skills: Sequence[str],
    previous_wrapped_vendored: set[str],
    previous_copied_vendored: set[str],
    previous_owned_skill_files: Mapping[str, Sequence[str]] | None = None,
    owned_previous_wrapped_commands: Collection[str] | None = None,
    previous_bundled_protocols: Sequence[str],
    previous_bundled_references: Sequence[str],
    previous_bundled_hooks: Sequence[str] = (),
    previous_source_roots: Sequence[Path],
    include_skills: bool,
    validated_vendored_skills: Sequence[tuple[str, Path]] | None = None,
    scope: str = "global",
    command_stem_map: Mapping[str, str] | None = None,
) -> None:
    """Audit installer-owned nested files/dirs under protocols/, reference/, hooks/, agents/, and skills/ (R24-C-S3/R25-C-S1/R64-C-B1).

    Shared SSOT between ``preflight_install_destination()`` (before ``ensure_venv()``)
    and ``install_antigravity()`` so pre-existing symlinks or file/dir type collisions
    fail before any external or destination writes while preserving unowned user skills
    (R8-B1) and legacy F-01 upgrades.
    """
    protocols_dir = destination / "protocols"
    reference_dir = destination / "reference"
    hooks_dir = destination / "hooks"
    agents_dir = destination / "agents"
    skills_dir = destination / "skills"

    def _audit_relative_asset_no_symlink(
        root_dir: Path, rel_path: str, label: str
    ) -> None:
        parts = rel_path.replace("\\", "/").split("/")
        current = root_dir
        for part in parts:
            safe_part = _validate_safe_asset_name(part, label)
            current = current / safe_part
            _assert_not_symlink(current, label)
            if not current.exists():
                break

    def _audit_tracked_skill_rel_path(
        skill_dir: Path,
        rel_path: str,
        label: str,
        *,
        refuse_type_collisions: bool,
    ) -> None:
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        if not parts:
            return
        current = skill_dir
        last_idx = len(parts) - 1
        for idx, part in enumerate(parts):
            safe_part = _validate_safe_asset_name(part, label)
            current = current / safe_part
            if current.is_symlink():
                if not _is_owned_skill_link(current, previous_source_roots):
                    _assert_not_symlink(current, label)
                return
            if idx < last_idx:
                if refuse_type_collisions and current.exists() and not current.is_dir():
                    raise AntigravityInstallError(
                        f"{current} exists and is not a directory"
                    )
                if not current.exists():
                    return
            else:
                if refuse_type_collisions and current.is_dir():
                    raise AntigravityInstallError(
                        f"{current} is a directory; refusing to overwrite {label}"
                    )

    def _audit_full_ref_entry(
        full_ref: Path, label: str, *, refuse_dir: bool
    ) -> None:
        if full_ref.is_symlink():
            if not _is_owned_skill_link(full_ref, previous_source_roots):
                _assert_not_symlink(full_ref, label)
            return
        if refuse_dir and full_ref.is_dir():
            raise AntigravityInstallError(
                f"{full_ref} is a directory; refusing to overwrite {label}"
            )

    if resolved_plugin_root is not None:
        source_protocols_dir = resolved_plugin_root / "protocols"
        if source_protocols_dir.is_symlink() or source_protocols_dir.is_dir():
            _audit_source_tree_against_destination(
                source_protocols_dir,
                protocols_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                label="protocol entry",
            )
    if protocols_dir.is_dir():
        for prev_proto in sorted(set(previous_bundled_protocols)):
            _audit_relative_asset_no_symlink(
                protocols_dir, prev_proto, "protocol entry"
            )

    if resolved_plugin_root is not None:
        source_reference_dir = resolved_plugin_root / "reference"
        if source_reference_dir.is_symlink() or source_reference_dir.is_dir():
            _audit_source_tree_against_destination(
                source_reference_dir,
                reference_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                label="reference entry",
            )
    if reference_dir.is_dir():
        for prev_ref in sorted(set(previous_bundled_references)):
            _audit_relative_asset_no_symlink(
                reference_dir, prev_ref, "reference entry"
            )

    if include_skills and resolved_plugin_root is not None:
        source_hooks_dir = resolved_plugin_root / "hooks"
        if source_hooks_dir.is_symlink() or source_hooks_dir.is_dir():
            _audit_source_tree_against_destination(
                source_hooks_dir,
                hooks_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                label="hook entry",
                file_filter=_is_python_rel_path,
                reject_source_symlinks=True,
            )
    if hooks_dir.is_dir():
        for prev_hook in sorted(set(previous_bundled_hooks)):
            _audit_relative_asset_no_symlink(
                hooks_dir, prev_hook, "hook entry"
            )

    if agents_dir.is_dir():
        checked_agents: set[str] = set()
        if playbook is not None:
            for persona in playbook.personas:
                agent_name = _validate_safe_entry_name(persona.name, "agent")
                checked_agents.add(agent_name)
                _assert_absent_or_non_dir_file(agents_dir / f"{agent_name}.md", "agent file")
        for prev_agent in sorted(set(previous_agent_names)):
            agent_name = _validate_safe_entry_name(prev_agent, "agent")
            if agent_name not in checked_agents:
                _assert_not_symlink(agents_dir / f"{agent_name}.md", "agent file")

    previous_command_set: set[str] = {
        _validate_safe_entry_name(prev_cmd, "command skill")
        for prev_cmd in previous_command_skills
    }
    compiled_command_names: list[str] = (
        [
            _validate_safe_entry_name(command.name, "command skill")
            for command in playbook.commands
        ]
        if playbook is not None
        else []
    )
    if skills_dir.is_dir():
        preflight_command_names = (
            sorted(previous_command_set | set(compiled_command_names))
            if include_skills
            else sorted(previous_command_set)
        )
        for cmd_name in preflight_command_names:
            cmd_dir = skills_dir / cmd_name
            is_owned_cmd = cmd_name in previous_command_set
            if include_skills:
                # R8-B1: unowned pre-existing user entries under skills/<cmd_name>
                # will be skipped intact (matching vendored skills); only audit
                # installer-owned command skill directories we will write or prune.
                if not is_owned_cmd and (cmd_dir.is_symlink() or cmd_dir.exists()):
                    continue
                _assert_absent_or_real_dir(cmd_dir, "command skill directory")
            else:
                _assert_not_symlink(cmd_dir, "command skill directory")
            if cmd_dir.is_dir():
                if include_skills:
                    _assert_absent_or_non_dir_file(cmd_dir / "SKILL.md", "command skill file")
                    cmd_refs = cmd_dir / "references"
                    _assert_absent_or_real_dir(cmd_refs, "command skill references directory")
                    if cmd_refs.is_dir():
                        _assert_absent_or_non_dir_file(
                            cmd_refs / "full.md", "command skill full reference"
                        )
                else:
                    _assert_not_symlink(cmd_dir / "SKILL.md", "command skill file")
                    cmd_refs = cmd_dir / "references"
                    _assert_not_symlink(cmd_refs, "command skill references directory")
                    if cmd_refs.is_dir():
                        _assert_not_symlink(
                            cmd_refs / "full.md", "command skill full reference"
                        )
        for prev_wrapped_name in sorted(previous_wrapped_vendored):
            validated_wrapped = _validate_safe_entry_name(prev_wrapped_name, "vendored skill")
            wrapped_dir = skills_dir / validated_wrapped
            if _is_owned_wrapped_vendored_dir(
                wrapped_dir, validated_wrapped, previous_wrapped_vendored, previous_source_roots
            ):
                if include_skills:
                    _assert_absent_or_non_dir_file(
                        wrapped_dir / "SKILL.md", "vendored skill wrapper"
                    )
                    wrapped_refs = wrapped_dir / "references"
                    _assert_absent_or_real_dir(wrapped_refs, "vendored skill references")
                    if wrapped_refs.is_dir():
                        for full_ref_name in ("full.md", "full-skill.md"):
                            _audit_full_ref_entry(
                                wrapped_refs / full_ref_name,
                                "vendored skill full reference",
                                refuse_dir=True,
                            )
                else:
                    _assert_not_symlink(wrapped_dir / "SKILL.md", "vendored skill wrapper")
                    wrapped_refs = wrapped_dir / "references"
                    _assert_not_symlink(wrapped_refs, "vendored skill references")
                    if wrapped_refs.is_dir():
                        for full_ref_name in ("full.md", "full-skill.md"):
                            _audit_full_ref_entry(
                                wrapped_refs / full_ref_name,
                                "vendored skill full reference",
                                refuse_dir=False,
                            )
        owned_files_map = previous_owned_skill_files or {}
        for prev_copied_name in sorted(previous_copied_vendored):
            validated_copied = _validate_safe_entry_name(prev_copied_name, "vendored skill")
            copied_dir = skills_dir / validated_copied
            if copied_dir.is_dir() and not copied_dir.is_symlink():
                if include_skills:
                    _assert_absent_or_non_dir_file(
                        copied_dir / "SKILL.md", "vendored skill file"
                    )
                else:
                    _assert_not_symlink(copied_dir / "SKILL.md", "vendored skill file")
                if validated_copied in previous_wrapped_vendored:
                    copied_refs = copied_dir / "references"
                    if include_skills:
                        _assert_absent_or_real_dir(copied_refs, "vendored skill references")
                    else:
                        _assert_not_symlink(copied_refs, "vendored skill references")
                    if copied_refs.is_dir():
                        for full_ref_name in ("full.md", "full-skill.md"):
                            _audit_full_ref_entry(
                                copied_refs / full_ref_name,
                                "vendored skill full reference",
                                refuse_dir=include_skills,
                            )
                for tracked_rel in sorted(set(owned_files_map.get(validated_copied, ()))):
                    _audit_tracked_skill_rel_path(
                        copied_dir,
                        tracked_rel,
                        "vendored skill file",
                        refuse_type_collisions=include_skills,
                    )

    if resolved_plugin_root is not None and include_skills:
        skill_entries = (
            validated_vendored_skills
            if validated_vendored_skills is not None
            else _validated_source_vendored_skills(resolved_plugin_root)
        )
        for skill_name, resolved_skill_dir in skill_entries:
            dest_entry = skills_dir / skill_name
            if dest_entry.is_symlink():
                if not _is_owned_skill_link(dest_entry, previous_source_roots):
                    continue
            elif dest_entry.exists():
                if not dest_entry.is_dir():
                    continue
                is_owned_dest = (
                    skill_name in previous_copied_vendored
                    or _is_owned_wrapped_vendored_dir(
                        dest_entry,
                        skill_name,
                        previous_wrapped_vendored,
                        previous_source_roots,
                    )
                )
                if not is_owned_dest:
                    continue
            _audit_source_tree_against_destination(
                resolved_skill_dir,
                dest_entry,
                containment_root=resolved_skill_dir,
                previous_source_roots=previous_source_roots,
                label="vendored skill file",
            )

        # R78-Cold-S1: audit synthesized wrapper targets (references/full*.md) before any
        # disk write for every owned skill predicted to wrap directly or after Step 8c
        # fixed-point anchor retargeting.
        if skills_dir.is_dir():
            owned_files_map = previous_owned_skill_files or {}
            owned_wrapped_cmd_set = (
                set(owned_previous_wrapped_commands)
                if owned_previous_wrapped_commands is not None
                else set(previous_command_set)
            )
            effective_cmd_map = (
                command_stem_map
                if command_stem_map is not None
                else _build_command_stem_map(playbook)
            )
            predicted_wraps = _predict_wrapped_skills(
                destination,
                resolved_plugin_root=resolved_plugin_root,
                playbook=playbook,
                skill_entries=skill_entries,
                previous_command_set=previous_command_set,
                previous_copied_vendored=previous_copied_vendored,
                previous_wrapped_vendored=previous_wrapped_vendored,
                previous_source_roots=previous_source_roots,
                scope=scope,
                command_stem_map=effective_cmd_map,
            )
            for wrapped_name, (full_ref_name, is_cmd) in sorted(predicted_wraps.items()):
                if is_cmd:
                    allow_existing = wrapped_name in owned_wrapped_cmd_set
                else:
                    full_ref_rel = f"references/{full_ref_name}"
                    prev_tracked = set(owned_files_map.get(wrapped_name, ()))
                    allow_existing = (
                        full_ref_rel in prev_tracked
                        or (
                            wrapped_name in previous_wrapped_vendored
                            and wrapped_name not in owned_files_map
                        )
                    )
                _audit_wrapped_skill_target(
                    skills_dir / wrapped_name,
                    full_ref_name=full_ref_name,
                    is_command=is_cmd,
                    previous_source_roots=previous_source_roots,
                    allow_existing_regular_file=allow_existing,
                )


def preflight_install_destination(
    *,
    scope: str = "global",
    target: Path | str | None = None,
    antigravity_home: Path | str | None = None,
    plugin_root: Path | str | None = None,
    reset: bool = False,
    enforce_gates: Sequence[str] | None = None,
    explicit_state_root: Path | str | None = None,
    explicit_python: str | None = None,
    include_mcp: bool = True,
    include_skills: bool = True,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path | None:
    """Pure read-only destination and preserved-config preflight before external writes (R11-S2/R24-C-S3/R63-S1).

    Performs zero filesystem writes. Validates ``enforce_gates``,
    ``explicit_state_root``, ``explicit_python``, destination containment,
    manifest ownership / non-empty foreign destination refusal, generated
    root-file, subdirectory, and nested owned-entry collision safety, and
    preserved global ``pact-config.json`` (``enforceGates``, ``gates``,
    ``stateRoot``, ``warmSocket``, ``python`` unless overridden by
    ``explicit_state_root`` / ``explicit_python``). Returns the validated
    preserved ``stateRoot`` on global reinstall when ``explicit_state_root`` is
    None and ``reset`` is False; otherwise returns None.
    """
    normalized_enforce = (
        _normalize_enforce_gates(enforce_gates) if enforce_gates is not None else None
    )
    known_gate_ids = _known_gate_ids()
    if normalized_enforce is not None:
        _validate_known_enforce_gates(
            normalized_enforce, known_gate_ids=known_gate_ids
        )
    if explicit_state_root is not None:
        normalized_explicit_state = _normalize_config_path(
            explicit_state_root,
            "stateRoot",
            require_absolute=True,
            env=env,
            home=home,
        )
        _assert_state_root_dir_or_missing(normalized_explicit_state, "stateRoot")
    if explicit_python is not None:
        normalize_antigravity_python(
            explicit_python,
            scope=scope,
            label="--python",
            env=env,
            home=home,
        )

    resolved_plugin_root: Path | None = None
    compiled_playbook: Any | None = None
    validated_skills: list[tuple[str, Path]] | None = None
    if plugin_root is not None:
        _assert_no_unsafe_path_control(plugin_root, "pluginRoot")
        source = _safe_expanduser(plugin_root, "pluginRoot", env=env, home=home)
        _assert_no_unsafe_path_control(str(source), "pluginRoot")
        if not source.is_dir():
            raise AntigravityInstallError(
                f"{source} is not a PACT plugin tree (missing hooks/hooks.json)"
            )
        try:
            resolved_plugin_root = source.resolve()
        except (OSError, RuntimeError) as exc:
            raise AntigravityInstallError(
                f"cannot resolve pluginRoot {source}: {exc}"
            ) from exc
        _assert_no_unsafe_path_control(str(resolved_plugin_root), "pluginRoot")
        validated_skills = _validate_source_plugin_tree(
            resolved_plugin_root, display_source=source
        )
        try:
            compiled_playbook = compile_playbook(
                resolved_plugin_root,
                platform="antigravity",
            )
        except (PlaybookError, UnicodeDecodeError) as exc:
            raise AntigravityInstallError(f"failed to compile playbook: {exc}") from exc

    base, destination, rel_parts = _resolve_base_and_destination(
        scope=scope,
        target=target,
        antigravity_home=antigravity_home,
        env=env,
        home=home,
    )
    destination = _assert_contained_destination(base, rel_parts, action="install")

    manifest_path = destination / MANIFEST_NAME
    _assert_not_symlink(manifest_path, "manifest")
    existing_manifest: dict[str, Any] | None = None
    if manifest_path.exists():
        existing_manifest = _read_and_validate_manifest(manifest_path, expected_scope=scope)
    elif destination.exists() and any(destination.iterdir()):
        raise AntigravityInstallError(
            f"{destination} is not empty and has no {MANIFEST_NAME}; "
            "refusing to overwrite a directory this installer does not own"
        )

    _preflight_destination_entries(
        destination,
        include_mcp=include_mcp,
        include_skills=include_skills,
    )

    previous_source_roots: list[Path] = (
        [resolved_plugin_root] if resolved_plugin_root is not None else []
    )
    previous_agent_names: list[str] = []
    previous_command_skills: list[str] = []
    previous_wrapped_vendored: set[str] = set()
    previous_copied_vendored: set[str] = set()
    previous_owned_skill_files: dict[str, list[str]] = {}
    previous_bundled_protocols: list[str] = []
    previous_bundled_references: list[str] = []
    previous_bundled_hooks: list[str] = []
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
        previous_copied_vendored = set(
            _extract_manifest_str_list(existing_manifest, "copiedVendoredSkills")
        )
        previous_owned_skill_files = _extract_manifest_file_map(
            existing_manifest, "ownedSkillFiles"
        )
        previous_bundled_protocols = _extract_manifest_str_list(
            existing_manifest, "bundledProtocols"
        )
        previous_bundled_references = _extract_manifest_str_list(
            existing_manifest, "bundledReferences"
        )
        previous_bundled_hooks = _validate_manifest_rel_path_list(
            existing_manifest, "bundledHooks"
        )

    owned_previous_wrapped_commands = _resolve_owned_previous_wrapped_commands(
        existing_manifest,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
    )
    _preflight_nested_owned_entries(
        destination,
        resolved_plugin_root=resolved_plugin_root,
        playbook=compiled_playbook,
        previous_agent_names=previous_agent_names,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
        previous_copied_vendored=previous_copied_vendored,
        previous_owned_skill_files=previous_owned_skill_files,
        owned_previous_wrapped_commands=owned_previous_wrapped_commands,
        previous_bundled_protocols=previous_bundled_protocols,
        previous_bundled_references=previous_bundled_references,
        previous_bundled_hooks=previous_bundled_hooks,
        previous_source_roots=previous_source_roots,
        include_skills=include_skills,
        validated_vendored_skills=validated_skills,
        scope=scope,
    )

    config_path = destination / CONFIG_NAME
    preserved_state_root: Path | None = None
    preserved_python_for_preflight: str | None = None
    if scope == "global" and not reset and config_path.exists():
        existing_raw = _read_existing_config(config_path)
        (
            _existing_mode,
            existing_enforce,
            existing_gates,
            _existing_role,
            existing_state_root,
            existing_warm_socket,
            existing_python,
            _existing_warm_worker,
        ) = _parse_preserved_config(
            existing_raw,
            config_path,
            default_enforce_gates=tuple(DEFAULT_ENFORCE_GATES),
            env=env,
            home=home,
            validate_python=(explicit_python is None),
            validate_state_root=(explicit_state_root is None),
        )
        preserved_python_for_preflight = existing_python
        preserved_hint = (
            "; run `pact install antigravity --reset` to restore the defaults"
        )
        if normalized_enforce is None and existing_enforce:
            _validate_known_enforce_gates(
                existing_enforce,
                known_gate_ids=known_gate_ids,
                hint=preserved_hint,
            )
        if existing_gates:
            _validate_known_enforce_gates(
                sorted(existing_gates),
                known_gate_ids=known_gate_ids,
                hint=preserved_hint,
            )
        if explicit_state_root is None and existing_state_root is not None:
            preserved_state_root = _normalize_config_path(
                existing_state_root,
                "stateRoot",
                hint=preserved_hint,
                require_absolute=True,
                env=env,
                home=home,
            )
            _assert_state_root_dir_or_missing(
                preserved_state_root,
                "preserved stateRoot",
                hint=preserved_hint,
            )
        if existing_warm_socket is not None:
            normalized_warm = _normalize_config_path(
                existing_warm_socket,
                "warmSocket",
                hint=preserved_hint,
                require_absolute=True,
                env=env,
                home=home,
            )
            if normalized_warm.exists() and normalized_warm.is_dir():
                raise AntigravityInstallError(
                    f"preserved warmSocket {normalized_warm} is a directory; "
                    "run `pact install antigravity --reset` to restore the defaults"
                )
    if (
        scope == "global"
        and explicit_python is None
        and preserved_python_for_preflight is None
    ):
        normalize_antigravity_python(
            sys.executable,
            scope="global",
            label="default python",
            hint="; pass --python <path-to-python3> to select a supported Python interpreter",
            env=env,
            home=home,
        )
    return preserved_state_root


def _ensure_real_dir(path: Path) -> None:
    """Create ``path`` if missing, refusing symlinks or non-directory entries."""
    _assert_not_symlink(path, "directory")
    if path.exists() and not path.is_dir():
        raise AntigravityInstallError(f"{path} exists and is not a directory")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise AntigravityInstallError(f"{path} is not a real directory")


def _write_bytes_nofollow(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    """Atomically write raw bytes to ``path`` without following symlinks."""
    _assert_not_symlink(path, "file")
    if path.exists() and path.is_dir():
        raise AntigravityInstallError(
            f"{path} is a directory; refusing to overwrite as a file"
        )
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    fd_owned = True
    try:
        os.fchmod(fd, mode)
        fd_owned = False
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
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


def _write_text_nofollow(path: Path, text: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text to ``path`` without following symlinks."""
    _write_bytes_nofollow(
        path,
        text.encode("utf-8"),
        mode=mode if mode is not None else 0o644,
    )


def _is_ignored_vendored_entry(name: str) -> bool:
    """Whether a vendored tree entry is OS/bytecode metadata that must not be packaged."""
    return name in _IGNORED_VENDORED_METADATA_FILES or any(
        name.endswith(suffix) for suffix in _IGNORED_VENDORED_SUFFIXES
    )


def _read_regular_file_bytes(
    path: Path,
    *,
    allow_verified_symlink: bool = False,
) -> tuple[bytes, int]:
    """Read a regular source file safely and return ``(bytes, target_mode)``."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    if not allow_verified_symlink:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise AntigravityInstallError(
            f"vendored asset {path} is unreadable: {exc}"
        ) from exc
    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AntigravityInstallError(
                f"vendored asset {path} is not a regular file; refusing to copy"
            )
        file_mode = 0o755 if bool(st.st_mode & 0o111) else 0o644
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            data = handle.read()
        return data, file_mode
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        raise


def _copy_skill_tree(
    src_dir: Path,
    dst_dir: Path,
    *,
    containment_root: Path | None = None,
    skip_top_names: frozenset[str] = frozenset(),
    previous_source_roots: Sequence[Path] = (),
    md_transform: Callable[[str, int], str] | None = None,
    base_depth: int = 0,
    file_filter: Callable[[str], bool] | None = None,
    reject_source_symlinks: bool = False,
) -> list[str]:
    """Recursively copy ``src_dir`` into ``dst_dir`` as real files and directories (zero symlinks).

    Uses ``os.lstat`` on every source entry, rejects symlinks escaping
    ``containment_root`` (defaulting to ``src_dir``), detects directory cycles,
    and refuses foreign symlinks at the destination while replacing owned legacy
    symlinks cleanly. When ``file_filter`` is provided, destination directories
    are created lazily only when a matching file is written. When
    ``reject_source_symlinks`` is True, any symlink at or inside ``src_dir``
    (ignoring OS/bytecode metadata) is refused. Returns sorted POSIX relative
    file paths written under ``dst_dir``.
    """
    raw_bound = containment_root if containment_root is not None else src_dir
    try:
        bound_root = raw_bound.resolve()
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve containment root {raw_bound}: {exc}"
        ) from exc
    resolved_src = _resolve_contained_asset(src_dir, bound_root)
    if reject_source_symlinks and src_dir.is_symlink():
        raise AntigravityInstallError(
            f"vendored source directory {src_dir} is a symlink; refusing to copy"
        )
    try:
        root_stat = os.stat(resolved_src)
    except OSError as exc:
        raise AntigravityInstallError(f"cannot stat source directory {src_dir}: {exc}") from exc
    if not stat.S_ISDIR(root_stat.st_mode):
        raise AntigravityInstallError(f"source path {src_dir} is not a directory")

    ensured_dirs: set[Path] = set()
    if file_filter is None:
        _ensure_real_dir(dst_dir)
        os.chmod(dst_dir, 0o755)
        ensured_dirs.add(dst_dir)
    written_rel_files: list[str] = []
    visited_dirs: set[tuple[int, int]] = {(root_stat.st_dev, root_stat.st_ino)}

    def _ensure_dir_chain(rel_prefix: str) -> None:
        if dst_dir not in ensured_dirs:
            _ensure_real_dir(dst_dir)
            os.chmod(dst_dir, 0o755)
            ensured_dirs.add(dst_dir)
        if not rel_prefix:
            return
        anc = dst_dir
        for part in rel_prefix.split("/"):
            anc = anc / part
            if anc in ensured_dirs:
                continue
            if anc.is_symlink():
                if _is_owned_skill_link(anc, previous_source_roots):
                    anc.unlink()
                else:
                    raise AntigravityInstallError(
                        f"{anc} is a foreign symlink; refusing to overwrite"
                    )
            _ensure_real_dir(anc)
            os.chmod(anc, 0o755)
            ensured_dirs.add(anc)

    def _walk(cur_src: Path, cur_dst: Path, rel_prefix: str, is_top: bool) -> None:
        for child in sorted(cur_src.iterdir(), key=lambda entry: entry.name):
            if _is_ignored_vendored_entry(child.name):
                continue
            if is_top and child.name in skip_top_names:
                continue
            child_name = _validate_safe_asset_name(child.name, "vendored skill entry")
            child_rel = f"{rel_prefix}/{child_name}" if rel_prefix else child_name
            dst_child = cur_dst / child_name

            try:
                child_lstat = os.lstat(child)
            except OSError as exc:
                raise AntigravityInstallError(
                    f"cannot inspect vendored entry {child}: {exc}"
                ) from exc

            if stat.S_ISLNK(child_lstat.st_mode):
                resolved_child = _resolve_contained_asset(child, bound_root)
                if reject_source_symlinks:
                    raise AntigravityInstallError(
                        f"vendored source entry {child} is a symlink; refusing to copy"
                    )
                try:
                    target_stat = os.stat(resolved_child)
                except OSError as exc:
                    raise AntigravityInstallError(
                        f"cannot stat resolved symlink {child} -> {resolved_child}: {exc}"
                    ) from exc
                source_target = resolved_child
            else:
                target_stat = child_lstat
                source_target = child

            if stat.S_ISDIR(target_stat.st_mode):
                dir_key = (target_stat.st_dev, target_stat.st_ino)
                if dir_key in visited_dirs:
                    raise AntigravityInstallError(
                        f"cyclic directory symlink detected in vendored tree: {child}"
                    )
                if file_filter is None:
                    if dst_child.is_symlink():
                        if _is_owned_skill_link(dst_child, previous_source_roots):
                            dst_child.unlink()
                        else:
                            raise AntigravityInstallError(
                                f"{dst_child} is a foreign symlink; refusing to overwrite"
                            )
                    _ensure_real_dir(dst_child)
                    os.chmod(dst_child, 0o755)
                    ensured_dirs.add(dst_child)
                visited_dirs.add(dir_key)
                try:
                    _walk(source_target, dst_child, child_rel, False)
                finally:
                    visited_dirs.discard(dir_key)
            elif stat.S_ISREG(target_stat.st_mode):
                if file_filter is not None and not file_filter(child_rel):
                    continue
                if file_filter is not None:
                    _ensure_dir_chain(rel_prefix)
                if dst_child.is_symlink():
                    if _is_owned_skill_link(dst_child, previous_source_roots):
                        dst_child.unlink()
                    else:
                        raise AntigravityInstallError(
                            f"{dst_child} is a foreign symlink; refusing to overwrite"
                        )
                data, file_mode = _read_regular_file_bytes(
                    source_target,
                    allow_verified_symlink=False,
                )
                if md_transform is not None and child_name.lower().endswith(".md"):
                    try:
                        decoded = data.decode("utf-8")
                    except UnicodeDecodeError as exc:
                        raise AntigravityInstallError(
                            f"vendored skill file {source_target} is not valid UTF-8: {exc}"
                        ) from exc
                    transformed = md_transform(decoded, base_depth + child_rel.count("/"))
                    if transformed != decoded:
                        data = transformed.encode("utf-8")
                _write_bytes_nofollow(dst_child, data, mode=file_mode)
                written_rel_files.append(child_rel)
            else:
                raise AntigravityInstallError(
                    f"vendored entry {child} is not a regular file or directory; refusing to copy"
                )

    _walk(resolved_src, dst_dir, "", True)
    return sorted(written_rel_files)


def _prune_empty_subdirs(root_dir: Path) -> None:
    """Remove empty real subdirectories under ``root_dir`` bottom-up without following symlinks."""
    if not root_dir.is_dir() or root_dir.is_symlink():
        return
    for entry in sorted(root_dir.iterdir(), key=lambda p: p.name):
        if entry.is_symlink() or not entry.is_dir():
            continue
        _prune_empty_subdirs(entry)
        try:
            if not any(entry.iterdir()):
                entry.rmdir()
        except OSError:
            pass


def _unlink_bytecode_for_py(py_path: Path) -> None:
    """Safely unlink Python bytecode caches for an installer-owned ``.py`` file (R65-C-B1).

    Removes only regular (``S_ISREG`` via ``os.lstat``, never following symlinks)
    sibling ``<stem>.pyc``/``.pyo`` files and ``__pycache__/<stem>.*.pyc``/``.pyo``
    entries under a real (non-symlink ``S_ISDIR``) ``__pycache__`` directory,
    then ``rmdir()``s ``__pycache__`` if empty. User files and symlinks inside
    ``__pycache__`` are left completely untouched.
    """
    if py_path.suffix != ".py":
        return
    stem = py_path.stem
    if not stem or stem in (".", ".."):
        return
    parent = py_path.parent
    for ext in (".pyc", ".pyo"):
        sibling = parent / f"{stem}{ext}"
        try:
            sib_st = os.lstat(sibling)
        except OSError:
            continue
        if stat.S_ISREG(sib_st.st_mode):
            try:
                sibling.unlink()
            except OSError:
                pass

    pycache_dir = parent / "__pycache__"
    try:
        cache_st = os.lstat(pycache_dir)
    except OSError:
        return
    if not stat.S_ISDIR(cache_st.st_mode):
        return
    prefix = f"{stem}."
    try:
        entries = sorted(pycache_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return
    for entry in entries:
        name = entry.name
        if not (name.startswith(prefix) and name.endswith((".pyc", ".pyo"))):
            continue
        try:
            entry_st = os.lstat(entry)
        except OSError:
            continue
        if stat.S_ISREG(entry_st.st_mode):
            try:
                entry.unlink()
            except OSError:
                pass
    try:
        if not any(pycache_dir.iterdir()):
            pycache_dir.rmdir()
    except OSError:
        pass


def _unlink_tracked_rel_file(base_dir: Path, rel_posix: str) -> None:
    """Safely unlink one manifest-tracked relative file under ``base_dir`` without following symlinks."""
    parts = [part for part in rel_posix.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return
    current = base_dir
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink() or not current.is_dir():
            return
    target = current / parts[-1]
    if target.is_symlink():
        return
    if target.is_file():
        target.unlink()
    if target.suffix == ".py":
        _unlink_bytecode_for_py(target)


def _prune_stale_tracked_files(
    base_dir: Path,
    previous_files: Sequence[str],
    current_files: Sequence[str],
) -> None:
    """Remove manifest-tracked files from a previous install that are no longer emitted."""
    current_set = set(current_files)
    for rel_path in sorted(set(previous_files) - current_set):
        _unlink_tracked_rel_file(base_dir, rel_path)
    _prune_empty_subdirs(base_dir)


def _remove_owned_copied_tree(
    target_dir: Path,
    tracked_rel_files: Sequence[str],
    *,
    source_roots: Sequence[Path] = (),
    notes: list[str] | None = None,
    allow_untracked_fallback: bool = False,
) -> bool:
    """Remove installer-owned copied files inside ``target_dir``, preserving user files."""
    if not target_dir.is_dir() or target_dir.is_symlink():
        return False
    if tracked_rel_files:
        for rel_path in tracked_rel_files:
            _unlink_tracked_rel_file(target_dir, rel_path)
    elif allow_untracked_fallback:
        # Fallback when a legacy manifest omits ownedSkillFiles completely:
        # remove real non-symlink files inside target_dir without following symlinks.
        def _clear_real(cur: Path) -> None:
            for item in sorted(cur.iterdir(), key=lambda p: p.name):
                if item.is_symlink():
                    if _is_owned_skill_link(item, source_roots):
                        item.unlink()
                elif item.is_dir():
                    _clear_real(item)
                elif item.is_file():
                    item.unlink()

        _clear_real(target_dir)

    # Also clean any legacy owned symlinks inside target_dir and target_dir/references.
    for entry in sorted(target_dir.iterdir(), key=lambda p: p.name):
        if _is_owned_skill_link(entry, source_roots):
            entry.unlink()
    refs_dir = target_dir / "references"
    if refs_dir.is_dir() and not refs_dir.is_symlink():
        for ref_entry in sorted(refs_dir.iterdir(), key=lambda p: p.name):
            if _is_owned_skill_link(ref_entry, source_roots):
                ref_entry.unlink()

    _prune_empty_subdirs(target_dir)
    if not any(target_dir.iterdir()):
        target_dir.rmdir()
        return True
    if notes is not None:
        notes.append(
            f"{target_dir} contains extra non-installer files; left directory intact"
        )
    return False


_MD_LINK_RE = re.compile(r"(!?\[[^\]\n]*\]\()([^)\s]+)((?:\s+\"[^\"\n]*\")?\))")
_FENCE_OPEN_RE = re.compile(r"^[ \t>]*(`{3,}|~{3,})")
_FENCE_CLOSE_PREFIX_RE = re.compile(r"^[ \t>]*")
_WRAPPED_CMD_LINK_RE = re.compile(r"^\.\./\.\./commands/([A-Za-z0-9_-]+)\.md$")


def _fence_open_token(line: str) -> str | None:
    """Return the CommonMark §4.5/§5.1-§5.2 opening fence token on ``line``, or None.

    Accepts top-level as well as list- or blockquote-indented fenced code blocks.
    Backtick fence info strings cannot contain backticks (CommonMark §4.5), so
    an inline triple-backtick code span such as `` ```foo``` `` does not open a
    fenced code block.
    """
    open_match = _FENCE_OPEN_RE.match(line)
    if open_match is None:
        return None
    tok = open_match.group(1)
    if tok[0] == "`" and "`" in line[open_match.end() :]:
        return None
    return tok


def _is_fence_close(line: str, fence_char: str, fence_len: int) -> bool:
    """Return True if ``line`` closes an open fenced code block (CommonMark §4.5/§5.1-§5.2)."""
    rest = _FENCE_CLOSE_PREFIX_RE.sub("", line, count=1)
    return (
        rest.startswith(fence_char * fence_len)
        and rest.rstrip("\r\n \t").strip(fence_char) == ""
    )


def _inline_code_ranges(line: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` spans for CommonMark inline backtick code spans."""
    ranges: list[tuple[int, int]] = []
    pos = 0
    length = len(line)
    while pos < length:
        if line[pos] != "`":
            pos += 1
            continue
        run_end = pos
        while run_end < length and line[run_end] == "`":
            run_end += 1
        tick_len = run_end - pos
        delim = "`" * tick_len
        close = line.find(delim, run_end)
        while close != -1:
            after = close + tick_len
            before_ok = close == run_end or line[close - 1] != "`"
            after_ok = after == length or line[after] != "`"
            if before_ok and after_ok:
                break
            close = line.find(delim, after)
        if close == -1:
            pos = run_end
            continue
        span_end = close + tick_len
        ranges.append((pos, span_end))
        pos = span_end
    return ranges


def _rewrite_markdown_links(
    text: str,
    transform: Callable[[str], str],
    *,
    include_inline_code: bool = False,
) -> str:
    """Rewrite relative Markdown link targets outside fenced code blocks (and inline code by default).

    External URLs, fragment-only anchors, absolute paths, and template/env-var
    references (``${...}``, ``{...}``) are untouched. ``#anchor`` fragments are
    preserved verbatim while ``transform`` operates on the path component only.
    """
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines(keepends=True):
        if not in_fence:
            fence_tok = _fence_open_token(line)
            if fence_tok is not None:
                in_fence = True
                fence_char = fence_tok[0]
                fence_len = len(fence_tok)
                out.append(line)
                continue
            if "](" not in line:
                out.append(line)
                continue
            code_ranges = [] if include_inline_code else _inline_code_ranges(line)

            def _replace_match(
                match: re.Match[str],
                *,
                _ranges: list[tuple[int, int]] = code_ranges,
            ) -> str:
                target_start = match.start(2)
                for c_start, c_end in _ranges:
                    if c_start <= target_start < c_end:
                        return match.group(0)
                prefix, raw_target, suffix = (
                    match.group(1),
                    match.group(2),
                    match.group(3),
                )
                if raw_target.lower().startswith(
                    ("http://", "https://", "mailto:", "file://", "data:")
                ) or raw_target.startswith(("#", "/", "${", "{")):
                    return match.group(0)
                if "#" in raw_target:
                    path_part, fragment = raw_target.split("#", 1)
                    fragment_suffix = f"#{fragment}"
                else:
                    path_part = raw_target
                    fragment_suffix = ""
                if not path_part:
                    return match.group(0)
                new_path = transform(path_part)
                if new_path == path_part:
                    return match.group(0)
                return f"{prefix}{new_path}{fragment_suffix}{suffix}"

            out.append(_MD_LINK_RE.sub(_replace_match, line))
        else:
            out.append(line)
            if _is_fence_close(line, fence_char, fence_len):
                in_fence = False
    return "".join(out)


def _shift_wrapped_skill_links(
    text: str,
    *,
    command_stem_map: Mapping[str, str] | None = None,
    include_inline_code: bool = False,
) -> str:
    """Shift relative Markdown links in a wrapped skill ``SKILL.md`` moved into ``references/full.md``.

    Because ``references/full.md`` sits one directory deeper than ``SKILL.md``,
    relative links into ``references/<file>`` become sibling ``<file>`` links,
    links to ``../../commands/<stem>.md`` map to ``../../<cmd_name>/SKILL.md``
    when the command is installed, and all other relative targets shift up one
    directory level (``../``). Pass ``include_inline_code=True`` for compiled
    command skills so inline-code Markdown links match initial depth-3 wrapping.
    """
    cmd_map = command_stem_map or {}

    def _transform(path_part: str) -> str:
        clean = path_part[2:] if path_part.startswith("./") else path_part
        cmd_match = _WRAPPED_CMD_LINK_RE.match(clean)
        if cmd_match:
            mapped = cmd_map.get(cmd_match.group(1).lower())
            if mapped:
                return f"../../{mapped}/SKILL.md"
        if clean.startswith("references/"):
            return clean[len("references/") :]
        return f"../{clean}"

    return _rewrite_markdown_links(
        text, _transform, include_inline_code=include_inline_code
    )


def _rewrite_command_sibling_links(
    text: str,
    *,
    command_stem_map: Mapping[str, str],
    parent_prefix: str,
) -> str:
    """Rewrite bare sibling ``<command>.md`` links in compiled command skills to file-relative ``SKILL.md`` paths."""
    if not command_stem_map:
        return text

    def _transform(path_part: str) -> str:
        clean = path_part[2:] if path_part.startswith("./") else path_part
        if "/" in clean or not clean.endswith(".md"):
            return path_part
        mapped = command_stem_map.get(clean[:-3].lower())
        if mapped:
            return f"{parent_prefix}{mapped}/SKILL.md"
        return path_part

    return _rewrite_markdown_links(text, _transform)


def _rewrite_bundled_doc_links(
    root_dir: Path,
    written_files: Sequence[str],
    *,
    resolved_plugin_root: Path,
    portable_workspace: bool,
    include_skills: bool,
    command_stem_map: Mapping[str, str],
) -> None:
    """Rewrite ``../commands/`` (and under ``--no-skills``, ``../skills/``) links in bundled ``protocols/`` and ``reference/``."""
    root_str = str(resolved_plugin_root).rstrip("/")
    for rel in written_files:
        if not rel.endswith(".md"):
            continue
        file_path = root_dir / rel
        if file_path.is_symlink() or not file_path.is_file():
            continue
        try:
            original = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        depth = 1 + rel.count("/")
        parent_prefix = "../" * depth
        commands_prefix = f"{parent_prefix}commands/"
        skills_prefix = f"{parent_prefix}skills/"

        def _transform(
            path_part: str,
            *,
            _parent: str = parent_prefix,
            _cmds: str = commands_prefix,
            _skills: str = skills_prefix,
        ) -> str:
            if path_part.startswith(_cmds) and path_part.endswith(".md"):
                stem = path_part[len(_cmds) : -3]
                if "/" not in stem:
                    if include_skills:
                        mapped = command_stem_map.get(stem.lower())
                        if mapped:
                            return f"{_parent}skills/{mapped}/SKILL.md"
                    else:
                        if portable_workspace:
                            return f"${{PACT_PLUGIN_ROOT}}/commands/{stem}.md"
                        return f"{root_str}/commands/{stem}.md"
            if not include_skills and path_part.startswith(_skills):
                rest = path_part[len(_skills) :]
                if portable_workspace:
                    return f"${{PACT_PLUGIN_ROOT}}/skills/{rest}"
                return f"{root_str}/skills/{rest}"
            return path_part

        rewritten = _rewrite_markdown_links(original, _transform)
        if rewritten != original:
            _write_text_nofollow(file_path, rewritten, mode=0o644)


_ATX_HEADING_RE = re.compile(r"^[ ]{0,3}#{1,6}[ \t]+(.*)$")
_GFM_CODE_TOKEN_RE = re.compile(r"\x00C(\d+)\x00")
_GFM_SLUG_STRIP_RE = re.compile(r"[^\w\s-]")


def _is_ascii_word_char(ch: str) -> bool:
    """Return True if ``ch`` is an ASCII alphanumeric character or underscore."""
    return bool(ch) and ch.isascii() and (ch.isalnum() or ch == "_")


def _stash_gfm_code_spans(text: str) -> tuple[str, list[str]]:
    """Replace Markdown backtick code spans with ``\\x00C<idx>\\x00`` placeholders in O(L) time (R71-S1/R71-S2)."""
    if "`" not in text:
        return text, []
    n = len(text)
    runs: list[tuple[int, int]] = []
    by_len: dict[int, list[int]] = {}
    i = 0
    while i < n:
        if text[i] == "`":
            start = i
            while i < n and text[i] == "`":
                i += 1
            length = i - start
            run_idx = len(runs)
            runs.append((start, length))
            by_len.setdefault(length, []).append(run_idx)
        else:
            i += 1

    cursors: dict[int, int] = {length: 0 for length in by_len}
    out: list[str] = []
    code_tokens: list[str] = []
    emit_pos = 0
    for run_idx, (start, length) in enumerate(runs):
        if start < emit_pos:
            continue
        bucket = by_len[length]
        cur = cursors[length]
        while cur < len(bucket) and bucket[cur] <= run_idx:
            cur += 1
        cursors[length] = cur
        if cur < len(bucket):
            close_run_idx = bucket[cur]
            close_start, _ = runs[close_run_idx]
            cursors[length] = cur + 1
            if start > emit_pos:
                out.append(text[emit_pos:start])
            inner = text[start + length : close_start]
            if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip(" "):
                inner = inner[1:-1]
            out.append(f"\x00C{len(code_tokens)}\x00")
            code_tokens.append(inner)
            emit_pos = close_start + length
    if emit_pos < n:
        out.append(text[emit_pos:])
    return "".join(out), code_tokens


def _unwrap_gfm_links(text: str) -> str:
    """Unwrap Markdown inline/reference links and images in strictly O(L) time (R71-S2)."""
    if "[" not in text:
        return text
    n = len(text)
    paren_match: dict[int, int] = {}
    paren_stack: list[int] = []
    ref_bracket_match: dict[int, int] = {}
    last_open_bracket = -1
    for idx, ch in enumerate(text):
        if ch == "\n":
            paren_stack.clear()
            last_open_bracket = -1
        elif ch == "(":
            paren_stack.append(idx)
        elif ch == ")":
            if paren_stack:
                paren_match[paren_stack.pop()] = idx
        elif ch == "[":
            last_open_bracket = idx
        elif ch == "]":
            if last_open_bracket != -1:
                ref_bracket_match[last_open_bracket] = idx
                last_open_bracket = -1

    # Append nested lists in O(1) and flatten once iteratively so even 30k-deep '[' runs stay O(L).
    frames: list[tuple[bool, list[Any]]] = [(False, [])]
    i = 0
    while i < n:
        ch = text[i]
        if ch == "!" and i + 1 < n and text[i + 1] == "[":
            frames.append((True, []))
            i += 2
        elif ch == "[":
            frames.append((False, []))
            i += 1
        elif ch == "]" and len(frames) > 1:
            is_img, label_parts = frames.pop()
            parent_parts = frames[-1][1]
            if i + 1 < n and text[i + 1] == "(" and (i + 1) in paren_match:
                parent_parts.append(label_parts)
                i = paren_match[i + 1] + 1
            elif i + 1 < n and text[i + 1] == "[" and (i + 1) in ref_bracket_match:
                parent_parts.append(label_parts)
                i = ref_bracket_match[i + 1] + 1
            else:
                parent_parts.append("![" if is_img else "[")
                parent_parts.append(label_parts)
                parent_parts.append("]")
                i += 1
        else:
            frames[-1][1].append(ch)
            i += 1

    root_parts = frames[0][1]
    for is_img, parts in frames[1:]:
        root_parts.append("![" if is_img else "[")
        root_parts.append(parts)

    flat: list[str] = []
    walk_stack: list[Any] = [root_parts]
    while walk_stack:
        item = walk_stack.pop()
        if isinstance(item, str):
            flat.append(item)
        else:
            for sub in reversed(item):
                walk_stack.append(sub)
    return "".join(flat)


def _unwrap_gfm_delimiter(
    text: str,
    delim: str,
    *,
    word_boundary: bool = False,
) -> str:
    """Strip matched Markdown emphasis/strikethrough delimiters in strictly O(L) time (R71-S2/R71-C-S1)."""
    if delim not in text:
        return text
    ch = delim[0]
    dlen = len(delim)
    n = len(text)
    runs: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if text[i] == ch:
            start = i
            while i < n and text[i] == ch:
                i += 1
            rlen = i - start
            if (dlen == 1 and rlen == 1) or (dlen == 2 and rlen >= 2):
                runs.append((start, rlen))
        else:
            i += 1
    if len(runs) < 2:
        return text

    openers: list[int] = []
    closers: list[int] = []
    for run_idx, (r_start, r_len) in enumerate(runs):
        prev_ch = text[r_start - 1] if r_start > 0 else ""
        next_ch = text[r_start + r_len] if r_start + r_len < n else ""
        can_open = (
            bool(next_ch)
            and not next_ch.isspace()
            and (not word_boundary or not _is_ascii_word_char(prev_ch))
        )
        can_close = (
            bool(prev_ch)
            and not prev_ch.isspace()
            and (not word_boundary or not _is_ascii_word_char(next_ch))
        )
        if can_open:
            openers.append(run_idx)
        if can_close:
            closers.append(run_idx)

    if not openers or not closers:
        return text

    strip_spans: list[tuple[int, int]] = []
    c_ptr = 0
    last_closed = -1
    for o_run in openers:
        if o_run <= last_closed:
            continue
        while c_ptr < len(closers) and closers[c_ptr] <= o_run:
            c_ptr += 1
        if c_ptr >= len(closers):
            break
        c_run = closers[c_ptr]
        c_ptr += 1
        last_closed = c_run
        o_start, _ = runs[o_run]
        c_start, c_len = runs[c_run]
        strip_spans.append((o_start, o_start + dlen))
        strip_spans.append((c_start + c_len - dlen, c_start + c_len))

    if not strip_spans:
        return text

    out: list[str] = []
    emit = 0
    for s_start, s_end in strip_spans:
        if s_start > emit:
            out.append(text[emit:s_start])
        emit = s_end
    if emit < n:
        out.append(text[emit:])
    return "".join(out)


def _strip_markdown_inline_for_slug(heading_text: str) -> str:
    """Unwrap Markdown inline code, links/images, and emphasis in O(L) time (R70-Cold-N2/R71-S1/R71-S2/R71-C-S1)."""
    text = heading_text.replace("\x00", "")
    text, code_tokens = _stash_gfm_code_spans(text)
    text = _unwrap_gfm_links(text)
    text = _unwrap_gfm_delimiter(text, "**", word_boundary=False)
    text = _unwrap_gfm_delimiter(text, "*", word_boundary=False)
    text = _unwrap_gfm_delimiter(text, "~~", word_boundary=False)
    text = _unwrap_gfm_delimiter(text, "__", word_boundary=True)
    text = _unwrap_gfm_delimiter(text, "_", word_boundary=True)
    if code_tokens:
        text = _GFM_CODE_TOKEN_RE.sub(lambda m: code_tokens[int(m.group(1))], text)
    return text


def _gfm_heading_slug(heading_text: str) -> str:
    """Compute a GitHub Flavored Markdown heading anchor slug (stripping Markdown inline syntax, R70-Cold-N2)."""
    unwrapped = _strip_markdown_inline_for_slug(heading_text)
    cleaned = _GFM_SLUG_STRIP_RE.sub("", unwrapped.strip().lower())
    return cleaned.replace(" ", "-")


def _extract_gfm_heading_anchors(md_text: str) -> set[str]:
    """Extract all GFM heading anchor slugs (with ``-1``, ``-2`` duplicates), skipping fences."""
    anchors: set[str] = set()
    counts: dict[str, int] = {}
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in md_text.splitlines():
        if not in_fence:
            fence_tok = _fence_open_token(line)
            if fence_tok is not None:
                in_fence = True
                fence_char = fence_tok[0]
                fence_len = len(fence_tok)
                continue
            heading_match = _ATX_HEADING_RE.match(line)
            if heading_match:
                raw_heading = heading_match.group(1).strip(" \t")
                trimmed = raw_heading.rstrip("#")
                if len(trimmed) < len(raw_heading) and (not trimmed or trimmed[-1] in " \t"):
                    raw_heading = trimmed.rstrip(" \t")
                base = _gfm_heading_slug(raw_heading)
                if base in counts:
                    counts[base] += 1
                    anchors.add(f"{base}-{counts[base]}")
                else:
                    counts[base] = 0
                    anchors.add(base)
        else:
            if _is_fence_close(line, fence_char, fence_len):
                in_fence = False
    return anchors


def _rewrite_markdown_links_with_fragments(
    text: str,
    transform: Callable[[str, str], str],
) -> str:
    """Apply ``transform(path_part, fragment) -> new_path_part`` outside fences and inline code."""
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in text.splitlines(keepends=True):
        if not in_fence:
            fence_tok = _fence_open_token(line)
            if fence_tok is not None:
                in_fence = True
                fence_char = fence_tok[0]
                fence_len = len(fence_tok)
                out.append(line)
                continue
            code_ranges = _inline_code_ranges(line)

            def _replace_match(
                match: re.Match[str],
                _ranges: list[tuple[int, int]] = code_ranges,
            ) -> str:
                target_start = match.start(2)
                for c_start, c_end in _ranges:
                    if c_start <= target_start < c_end:
                        return match.group(0)
                prefix, raw_target, suffix = (
                    match.group(1),
                    match.group(2),
                    match.group(3),
                )
                if prefix.startswith("!"):
                    return match.group(0)
                if raw_target.lower().startswith(
                    ("http://", "https://", "mailto:", "file://", "data:")
                ) or raw_target.startswith(("#", "/", "${", "{")):
                    return match.group(0)
                if "#" not in raw_target:
                    return match.group(0)
                path_part, fragment = raw_target.split("#", 1)
                if not path_part or not fragment:
                    return match.group(0)
                new_path = transform(path_part, fragment)
                if new_path == path_part:
                    return match.group(0)
                return f"{prefix}{new_path}#{fragment}{suffix}"

            out.append(_MD_LINK_RE.sub(_replace_match, line))
        else:
            out.append(line)
            if _is_fence_close(line, fence_char, fence_len):
                in_fence = False
    return "".join(out)


def _has_symlink_ancestor_within(path: Path, root: Path) -> bool:
    """Return True if ``path`` or any intermediate component below ``root`` is a symlink."""
    cur = path
    while cur != root:
        try:
            if cur.is_symlink():
                return True
        except OSError:
            return True
        parent = cur.parent
        if parent == cur:
            return True
        cur = parent
    return False


def _safe_resolve_within(path: Path, resolved_root: Path, root: Path) -> Path | None:
    """Resolve ``path`` safely within ``root`` with zero symlink ancestors, or return None."""
    if _has_symlink_ancestor_within(path, root):
        return None
    try:
        resolved = path.resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    if not resolved.is_relative_to(resolved_root):
        return None
    return resolved


def _file_mode_or_default(path: Path, default: int = 0o644) -> int:
    """Return existing permission bits of ``path`` without following symlinks."""
    try:
        return stat.S_IMODE(path.lstat().st_mode)
    except OSError:
        return default


def _retarget_split_skill_anchors(
    destination: Path,
    *,
    wrapped_skill_refs: dict[str, str],
    owned_md_files: Sequence[Path] | None = None,
    owned_skill_names: Collection[str] | None = None,
    owned_skill_files: dict[str, list[str]] | None = None,
    wrapped_command_skills: list[str] | None = None,
    wrapped_vendored_skills: list[str] | None = None,
    command_skill_names: Collection[str] | None = None,
    command_stem_map: Mapping[str, str] | None = None,
    portable_workspace: bool = False,
    previous_source_roots: Sequence[Path] = (),
    source_vendored_full_ref_names: Mapping[str, str] | None = None,
    previous_owned_skill_files: Mapping[str, Sequence[str]] | None = None,
    previous_wrapped_vendored: Collection[str] | None = None,
    owned_previous_wrapped_commands: Collection[str] | None = None,
) -> None:
    """Retarget ``.../SKILL.md#<anchor>`` links pointing at split skills to ``references/full*.md#<anchor>`` (R43-C-N1 / R44-C-B2 / R44-C-S1).

    Operates strictly on installer-owned Markdown files (when ``owned_md_files``
    is provided), never mutates unowned user files or skipped skills, guards
    every ``.resolve()`` against NUL/symlink-loop errors, wraps any owned skill
    whose ``SKILL.md`` crosses ``MAX_SKILL_BODY_BYTES`` after retargeting (with
    fixed-point convergence across cross-skill links and manifest tracking), and
    keeps wrapped ``SKILL.md`` headers strictly ``<= MAX_SKILL_BODY_BYTES`` with
    exact ``Full instructions (N bytes)`` counts (R19-N2).
    """
    if not wrapped_skill_refs:
        return
    try:
        resolved_dest = destination.resolve()
    except (OSError, ValueError, RuntimeError):
        return
    skills_root = destination / "skills"
    resolved_skills_root = _safe_resolve_within(skills_root, resolved_dest, destination)
    if resolved_skills_root is None or not skills_root.is_dir():
        return

    owned_skill_set: set[str] | None = (
        set(owned_skill_names) if owned_skill_names is not None else None
    )
    cmd_skill_set: set[str] = (
        set(command_skill_names) if command_skill_names is not None else set()
    )

    # Map resolved SKILL.md -> (resolved_full_ref_path, stub_anchors, full_anchors)
    split_targets: dict[Path, tuple[Path, set[str], set[str]]] = {}
    # Map resolved full_ref_path -> (skill_name, full_ref_rel, stub_path, original_utf8_bytes)
    full_ref_wrappers: dict[Path, tuple[str, str, Path, int]] = {}
    # Map resolved stub SKILL.md -> (skill_name, full_ref_rel, full_path)
    stub_to_full: dict[Path, tuple[str, str, Path]] = {}

    def _register_split_skill(skill_name: str, full_ref_rel: str) -> None:
        if owned_skill_set is not None and skill_name not in owned_skill_set:
            return
        skill_dir = skills_root / skill_name
        if skill_dir.is_symlink() or not skill_dir.is_dir():
            return
        stub_path = skill_dir / "SKILL.md"
        full_path = skill_dir / full_ref_rel
        resolved_stub = _safe_resolve_within(stub_path, resolved_dest, destination)
        resolved_full = _safe_resolve_within(full_path, resolved_dest, destination)
        if (
            resolved_stub is None
            or resolved_full is None
            or not stub_path.is_file()
            or not full_path.is_file()
        ):
            return
        try:
            stub_text = stub_path.read_text(encoding="utf-8")
            full_text = full_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return
        split_targets[resolved_stub] = (
            resolved_full,
            _extract_gfm_heading_anchors(stub_text),
            _extract_gfm_heading_anchors(full_text),
        )
        full_ref_wrappers[resolved_full] = (
            skill_name,
            full_ref_rel,
            stub_path,
            len(full_text.encode("utf-8")),
        )
        stub_to_full[resolved_stub] = (skill_name, full_ref_rel, full_path)

    for skill_name, full_ref_rel in list(wrapped_skill_refs.items()):
        _register_split_skill(skill_name, full_ref_rel)

    if not split_targets:
        return

    md_files: list[Path] = []
    seen_md: set[Path] = set()

    def _add_md_candidate(candidate: Path) -> None:
        if candidate.suffix != ".md":
            return
        resolved_cand = _safe_resolve_within(candidate, resolved_dest, destination)
        if resolved_cand is None or not candidate.is_file() or resolved_cand in seen_md:
            return
        seen_md.add(resolved_cand)
        md_files.append(candidate)

    if owned_md_files is not None:
        for candidate in owned_md_files:
            _add_md_candidate(candidate)
    else:
        for subdir_name in ("agents", "protocols", "reference", "rules", "skills"):
            subdir = destination / subdir_name
            if _safe_resolve_within(subdir, resolved_dest, destination) is None:
                continue
            if not subdir.is_dir():
                continue
            for candidate in sorted(subdir.rglob("*.md")):
                _add_md_candidate(candidate)

    def _rerender_wrapped_stub(
        skill_name: str,
        full_ref_rel: str,
        stub_path: Path,
        full_text: str,
    ) -> str:
        existing_stub = stub_path.read_text(encoding="utf-8")
        stub_front, _ = split_frontmatter(existing_stub)
        raw_name = stub_front.get("name")
        cand_name = raw_name.strip() if isinstance(raw_name, str) else ""
        declared_name = (
            cand_name
            if cand_name and _SAFE_ENTRY_NAME_RE.fullmatch(cand_name)
            else skill_name
        )
        declared_desc = (
            str(stub_front.get("description") or "").strip() or f"PACT {skill_name} skill"
        )
        needs_note = (
            "> **Portable workspace note**:" in existing_stub
            or (portable_workspace and "${PACT_PLUGIN_ROOT}" in full_text)
        )
        return _render_wrapped_skill_md(
            name=declared_name,
            description=declared_desc,
            full_body="",
            full_ref_rel=full_ref_rel,
            portable_plugin_root_note=needs_note,
            full_ref_bytes=len(full_text.encode("utf-8")),
            include_outline=False,
        )

    def _wrap_newly_oversized_skill(
        skill_name: str,
        skill_md_path: Path,
        updated_text: str,
    ) -> Path:
        skill_dir = skill_md_path.parent
        refs_dir = skill_dir / "references"
        is_cmd = skill_name in cmd_skill_set
        if is_cmd:
            # R46-C-N1 / R78-Cold-S1: Owned command skills have no vendored references/
            # files and exclusively own references/full.md; fail closed on symlinks,
            # non-regular entries, or untracked user files rather than overwriting or
            # falling back to references/full-skill.md.
            full_ref_name = "full.md"
            full_ref_rel = f"references/{full_ref_name}"
            allow_existing_cmd = (
                owned_previous_wrapped_commands is not None
                and skill_name in owned_previous_wrapped_commands
            )
            _audit_wrapped_skill_target(
                skill_dir,
                full_ref_name=full_ref_name,
                is_command=True,
                previous_source_roots=previous_source_roots,
                allow_existing_regular_file=allow_existing_cmd,
            )
            _ensure_real_dir(refs_dir)
            os.chmod(refs_dir, 0o755)
            full_dest = refs_dir / full_ref_name
        else:
            # R78-Cold-S1: determine full_ref_name strictly from whether the source
            # skill ships references/full.md (never from untracked files on disk),
            # and fail closed on symlinks, non-regular entries, or untracked user files.
            if (
                source_vendored_full_ref_names is not None
                and skill_name in source_vendored_full_ref_names
            ):
                full_ref_name = source_vendored_full_ref_names[skill_name]
            else:
                tracked_current = set((owned_skill_files or {}).get(skill_name, ()))
                full_ref_name = (
                    "full-skill.md" if "references/full.md" in tracked_current else "full.md"
                )
            full_ref_rel = f"references/{full_ref_name}"
            prev_owned_map = previous_owned_skill_files or {}
            prev_wrapped_vend = set(previous_wrapped_vendored or ())
            allow_existing_vend = (
                full_ref_rel in set(prev_owned_map.get(skill_name, ()))
                or (skill_name in prev_wrapped_vend and skill_name not in prev_owned_map)
            )
            _audit_wrapped_skill_target(
                skill_dir,
                full_ref_name=full_ref_name,
                is_command=False,
                previous_source_roots=previous_source_roots,
                allow_existing_regular_file=allow_existing_vend,
            )
            if refs_dir.is_symlink():
                if _is_owned_skill_link(refs_dir, previous_source_roots):
                    refs_dir.unlink()
                else:
                    raise AntigravityInstallError(
                        f"{refs_dir} is a foreign symlink; refusing to overwrite"
                    )
            _ensure_real_dir(refs_dir)
            os.chmod(refs_dir, 0o755)
            full_dest = refs_dir / full_ref_name
            if full_dest.is_symlink():
                if _is_owned_skill_link(full_dest, previous_source_roots):
                    full_dest.unlink()
                else:
                    raise AntigravityInstallError(
                        f"{full_dest} is a foreign symlink; refusing to overwrite"
                    )
        front, body = split_frontmatter(updated_text)
        if is_cmd:
            full_ref_text = _shift_wrapped_skill_links(
                body.lstrip("\n"),
                command_stem_map=command_stem_map,
                include_inline_code=True,
            )
            if full_ref_text and not full_ref_text.endswith("\n"):
                full_ref_text += "\n"
        else:
            full_ref_text = _shift_wrapped_skill_links(
                updated_text,
                command_stem_map=command_stem_map,
            )
        _write_text_nofollow(full_dest, full_ref_text, mode=0o644)

        raw_name = front.get("name")
        cand_name = raw_name.strip() if isinstance(raw_name, str) else ""
        declared_name = (
            cand_name
            if cand_name and _SAFE_ENTRY_NAME_RE.fullmatch(cand_name)
            else skill_name
        )
        declared_desc = (
            str(front.get("description") or "").strip() or f"PACT {skill_name} skill"
        )
        needs_note = portable_workspace and "${PACT_PLUGIN_ROOT}" in full_ref_text
        wrapper_md = _render_wrapped_skill_md(
            name=declared_name,
            description=declared_desc,
            full_body=body,
            full_ref_rel=full_ref_rel,
            portable_plugin_root_note=needs_note,
            full_ref_bytes=len(full_ref_text.encode("utf-8")),
        )
        _write_text_nofollow(
            skill_md_path,
            wrapper_md,
            mode=_file_mode_or_default(skill_md_path),
        )
        wrapped_skill_refs[skill_name] = full_ref_rel
        if is_cmd:
            if wrapped_command_skills is not None and skill_name not in wrapped_command_skills:
                wrapped_command_skills.append(skill_name)
        else:
            if (
                wrapped_vendored_skills is not None
                and skill_name not in wrapped_vendored_skills
            ):
                wrapped_vendored_skills.append(skill_name)
            if owned_skill_files is not None:
                tracked = set(owned_skill_files.get(skill_name, ()))
                tracked.add(full_ref_rel)
                tracked.add("SKILL.md")
                owned_skill_files[skill_name] = sorted(tracked)
        _register_split_skill(skill_name, full_ref_rel)
        return full_dest

    max_passes = (
        len(owned_skill_set) if owned_skill_set is not None else len(wrapped_skill_refs)
    ) + 2
    for _ in range(max_passes):
        changed_any = False
        newly_wrapped_any = False
        for md_file in list(md_files):
            resolved_cand = _safe_resolve_within(md_file, resolved_dest, destination)
            if resolved_cand is None or not md_file.is_file():
                continue
            md_parent = _safe_resolve_within(md_file.parent, resolved_dest, destination)
            if md_parent is None:
                continue
            try:
                original = md_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue

            def _transform_pair(
                path_part: str,
                fragment: str,
                _parent: Path = md_parent,
            ) -> str:
                try:
                    resolved_target = (_parent / path_part).resolve()
                except (OSError, ValueError, RuntimeError):
                    return path_part
                if not resolved_target.is_relative_to(resolved_dest):
                    return path_part
                entry = split_targets.get(resolved_target)
                if entry is None:
                    return path_part
                full_ref_path, stub_anchors, full_anchors = entry
                frag_key = fragment.lower()
                if frag_key in stub_anchors or frag_key not in full_anchors:
                    return path_part
                return os.path.relpath(full_ref_path, start=_parent).replace(os.sep, "/")

            updated = _rewrite_markdown_links_with_fragments(original, _transform_pair)
            if updated == original:
                continue
            changed_any = True

            file_mode = _file_mode_or_default(md_file)
            is_top_skill_md = (
                md_file.name == "SKILL.md"
                and md_parent.parent == resolved_skills_root
                and (owned_skill_set is None or md_file.parent.name in owned_skill_set)
            )
            if resolved_cand in stub_to_full:
                w_skill, w_rel, w_full_path = stub_to_full[resolved_cand]
                if len(updated.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
                    try:
                        full_text = w_full_path.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        full_text = ""
                    updated = _rerender_wrapped_stub(w_skill, w_rel, md_file, full_text)
                _write_text_nofollow(md_file, updated, mode=file_mode)
                _register_split_skill(w_skill, w_rel)
            elif is_top_skill_md and len(updated.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
                new_full_dest = _wrap_newly_oversized_skill(
                    md_file.parent.name, md_file, updated
                )
                _add_md_candidate(new_full_dest)
                newly_wrapped_any = True
            else:
                _write_text_nofollow(md_file, updated, mode=file_mode)
                wrapper_info = full_ref_wrappers.get(resolved_cand)
                if wrapper_info is not None:
                    w_skill, w_rel, stub_path, old_bytes = wrapper_info
                    new_bytes = len(updated.encode("utf-8"))
                    if new_bytes != old_bytes and stub_path.is_file() and not stub_path.is_symlink():
                        stub_text = stub_path.read_text(encoding="utf-8")
                        old_hdr = f"> **Full instructions ({old_bytes:,} bytes)**:"
                        new_hdr = f"> **Full instructions ({new_bytes:,} bytes)**:"
                        if old_hdr in stub_text:
                            refreshed = stub_text.replace(old_hdr, new_hdr, 1)
                            if len(refreshed.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
                                refreshed = _rerender_wrapped_stub(
                                    w_skill, w_rel, stub_path, updated
                                )
                            _write_text_nofollow(
                                stub_path,
                                refreshed,
                                mode=_file_mode_or_default(stub_path),
                            )
                        _register_split_skill(w_skill, w_rel)
        if not newly_wrapped_any and not changed_any:
            break


def _relativize_plugin_refs(
    body: str,
    resolved_plugin_root: Path,
    *,
    portable_workspace: bool = False,
    installed_plugin_dir: Path | None = None,
    include_skills: bool = True,
    link_depth: int = 0,
    command_stem_map: Mapping[str, str] | None = None,
) -> str:
    """Rewrite compiled vendored-tree links in installed agents/commands.

    When ``include_skills`` is True, executable skill script paths
    (``skills/<skill>/scripts/...``) are rewritten so CLI commands stay runnable
    from any project cwd (installed plugin path on global installs; portable
    ``.agents/plugins/pact/skills/<skill>/scripts/...`` on workspace installs)
    and command/skill doc links become plugin-relative. When an installed base
    is known (``portable_workspace=True`` or ``installed_plugin_dir`` is set),
    ``Read(file_path=...)`` calls targeting bundled plugin subdirectories
    (``protocols/``, ``reference/``, ``agents/``, plus ``skills/`` when
    ``include_skills`` is True) are similarly prefixed so imperative Read
    instructions stay resolvable from any project cwd and match
    Claim-on-Bootstrap triggers (R74-Cold-S1). When ``link_depth > 0``,
    Markdown ``[label](target)`` links pointing at bundled plugin subdirectories
    are additionally prefixed with ``"../" * link_depth`` so every Markdown link
    resolves strictly relative to the emitting file's parent directory. When
    ``include_skills`` is False (``--no-skills``), command and skill paths are
    left pointing at the vendored source tree (global) or
    ``${PACT_PLUGIN_ROOT}/...`` (workspace) so no dangling relative
    ``skills/...`` links are emitted.
    """
    root_str = str(resolved_plugin_root).rstrip("/")
    has_root = bool(root_str and root_str in body)
    if not has_root and link_depth <= 0:
        return body

    relativized_subdirs = (
        ("protocols", "reference", "skills", "agents")
        if include_skills
        else ("protocols", "reference", "agents")
    )
    rewritten = body
    if has_root:
        if portable_workspace:
            installed_base = f".agents/plugins/{PLUGIN_NAME}"
        elif installed_plugin_dir is not None:
            try:
                resolved_inst_dir = installed_plugin_dir.resolve()
            except (OSError, RuntimeError) as exc:
                raise AntigravityInstallError(
                    f"cannot resolve plugin directory {installed_plugin_dir}: {exc}"
                ) from exc
            installed_base = str(resolved_inst_dir).rstrip("/")
        else:
            installed_base = ""

        if include_skills:
            script_re = re.compile(
                re.escape(root_str) + r"/skills/([A-Za-z0-9][A-Za-z0-9._-]*)/scripts/"
            )
            script_prefix = f"{installed_base}/skills" if installed_base else "skills"
            rewritten = script_re.sub(
                lambda match: f"{script_prefix}/{match.group(1)}/scripts/",
                rewritten,
            )

            cmd_re = re.compile(re.escape(root_str) + r"/commands/([A-Za-z0-9_-]+)\.md")

            def _replace_cmd_ref(match: re.Match[str]) -> str:
                stem_l = match.group(1).lower()
                if command_stem_map is not None:
                    mapped = command_stem_map.get(stem_l)
                    if mapped:
                        return f"skills/{mapped}/SKILL.md"
                    return match.group(0)
                skill_name = stem_l if stem_l.startswith("pact-") else f"pact-{stem_l}"
                return f"skills/{skill_name}/SKILL.md"

            rewritten = cmd_re.sub(_replace_cmd_ref, rewritten)
        for subdir in relativized_subdirs:
            rewritten = rewritten.replace(f"{root_str}/{subdir}/", f"{subdir}/")
        if installed_base:
            read_file_re = re.compile(
                r"""(\bRead\(\s*file_path\s*=\s*["'])("""
                + "|".join(relativized_subdirs)
                + r")/"
            )
            rewritten = read_file_re.sub(
                lambda match: f"{match.group(1)}{installed_base}/{match.group(2)}/",
                rewritten,
            )
    if link_depth > 0:
        depth_prefix = "../" * link_depth
        dir_prefixes = tuple(f"{subdir}/" for subdir in relativized_subdirs)

        def _shift_plugin_root_link(path_part: str) -> str:
            if path_part.startswith(dir_prefixes):
                return f"{depth_prefix}{path_part}"
            return path_part

        rewritten = _rewrite_markdown_links(
            rewritten,
            _shift_plugin_root_link,
            include_inline_code=True,
        )
    if has_root and portable_workspace:
        rewritten = rewritten.replace(f"{root_str}/", "${PACT_PLUGIN_ROOT}/")
        rewritten = rewritten.replace(root_str, "${PACT_PLUGIN_ROOT}")
    return rewritten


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
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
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
    *,
    reject_symlink: bool = False,
    require_absolute: bool = False,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path | None:
    reset_hint = "; run `pact install antigravity --reset` to restore the defaults"
    for key in keys:
        if key in raw:
            value = raw[key]
            if value is None:
                return None
            if not isinstance(value, str):
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must be a path string or null"
                    f"{reset_hint}"
                )
            _assert_no_unsafe_path_control(value, key, hint=reset_hint)
            if not value.strip():
                return None
            _assert_no_dot_segments(value, key, hint=reset_hint)
            expanded_preserved = _safe_expanduser(
                value, key, hint=reset_hint, env=env, home=home
            )
            _assert_no_unsafe_path_control(
                str(expanded_preserved), key, hint=reset_hint
            )
            _assert_no_dot_segments(str(expanded_preserved), key, hint=reset_hint)
            if require_absolute and not expanded_preserved.is_absolute():
                raise AntigravityInstallError(
                    f"preserved {key} in {config_path.name} must be an absolute path: "
                    f"{value!r}{reset_hint}"
                )
            if reject_symlink:
                _assert_non_symlink_config_path(
                    expanded_preserved, key, hint=reset_hint
                )
            return expanded_preserved
    return None


def _parse_preserved_config(
    raw: Mapping[str, Any],
    config_path: Path,
    *,
    default_enforce_gates: tuple[str, ...],
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    validate_python: bool = True,
    validate_state_root: bool = True,
) -> tuple[str, tuple[str, ...], dict[str, str], str, Path | None, Path | None, str | None, bool]:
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

    preserved_state_root = (
        _parse_optional_path_field(
            raw,
            ("stateRoot", "state_root"),
            config_path,
            reject_symlink=True,
            require_absolute=True,
            env=env,
            home=home,
        )
        if validate_state_root
        else None
    )
    preserved_warm_socket = _parse_optional_path_field(
        raw,
        ("warmSocket", "warm_socket"),
        config_path,
        reject_symlink=True,
        require_absolute=True,
        env=env,
        home=home,
    )

    raw_python = raw.get("python")
    if not validate_python:
        preserved_python = (
            raw_python.strip() or None if isinstance(raw_python, str) else None
        )
    elif raw_python is None:
        preserved_python = None
    elif isinstance(raw_python, str):
        reset_hint = "; run `pact install antigravity --reset` to restore the defaults"
        _assert_no_unsafe_path_control(
            raw_python,
            "python",
            hint=reset_hint,
        )
        if raw_python.strip():
            preserved_python = normalize_antigravity_python(
                raw_python,
                scope="global",
                label="preserved python",
                hint=reset_hint,
                env=env,
                home=home,
            )
        else:
            preserved_python = None
    else:
        raise AntigravityInstallError(
            f"preserved python in {config_path.name} must be a string or null; "
            "run `pact install antigravity --reset` to restore the defaults"
        )

    if "warmWorker" in raw:
        raw_warm_worker = raw["warmWorker"]
    elif "warm_worker" in raw:
        raw_warm_worker = raw["warm_worker"]
    else:
        raw_warm_worker = True

    if raw_warm_worker is None:
        preserved_warm_worker = True
    elif isinstance(raw_warm_worker, bool):
        preserved_warm_worker = raw_warm_worker
    else:
        raise AntigravityInstallError(
            f"preserved warmWorker in {config_path.name} must be a boolean or null; "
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
        preserved_warm_worker,
    )


def _remove_owned_command_skill(
    cmd_dir: Path,
    notes: list[str],
    *,
    remove_full_ref: bool = True,
) -> bool:
    """Remove installer-owned files in a command skill dir; return True if dir removed."""
    if not cmd_dir.is_dir() or cmd_dir.is_symlink():
        return False
    skill_md = cmd_dir / "SKILL.md"
    if skill_md.is_file() and not skill_md.is_symlink():
        skill_md.unlink()
    refs_dir = cmd_dir / "references"
    if remove_full_ref and refs_dir.is_dir() and not refs_dir.is_symlink():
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


_CLAUDE_SKILL_REF_RE = re.compile(
    r"""(?P<skill_env>os\.environ\[(?:"CLAUDE_SKILL_DIR"|'CLAUDE_SKILL_DIR')\])"""
    r"""|(?P<skill_var>\$\{CLAUDE_SKILL_DIR\}|\$CLAUDE_SKILL_DIR(?![A-Za-z0-9_]))"""
    r"""|(?P<plugin_var>\$\{CLAUDE_PLUGIN_ROOT\}|\$CLAUDE_PLUGIN_ROOT(?![A-Za-z0-9_]))"""
)
_VENDORED_CMD_STEM_RE = re.compile(r"[A-Za-z0-9_-]+")


def _rewrite_skill_dir_refs(
    text: str,
    *,
    skill_name: str,
    destination: Path,
    scope: str,
    resolved_plugin_root: Path | None = None,
) -> str:
    """Rewrite ``${CLAUDE_SKILL_DIR}`` / ``os.environ["CLAUDE_SKILL_DIR"]`` in vendored skill Markdown (R55-C-S1, R56-S1, R64-Cold-N1).

    Global installs substitute the installed absolute skill path under
    ``destination`` and the vendored ``resolved_plugin_root`` (falling back to
    ``destination`` when omitted) for ``${CLAUDE_PLUGIN_ROOT}``; workspace
    installs substitute the portable repo-relative
    ``.agents/plugins/pact/skills/<skill>`` path and ``${PACT_PLUGIN_ROOT}``
    (zero host-path leaks).
    Uses a single combined regex pass so replacement values containing literal
    ``$CLAUDE_PLUGIN_ROOT``, ``$CLAUDE_SKILL_DIR``, quotes, or backslashes are
    never re-scanned or double-expanded.
    """
    if "CLAUDE_SKILL_DIR" not in text and "CLAUDE_PLUGIN_ROOT" not in text:
        return text
    if scope == "workspace":
        skill_dir_ref = f".agents/plugins/{PLUGIN_NAME}/skills/{skill_name}"
        plugin_root_ref = "${PACT_PLUGIN_ROOT}"
    else:
        skill_dir_ref = str(destination / "skills" / skill_name)
        plugin_root_ref = (
            str(resolved_plugin_root) if resolved_plugin_root is not None else str(destination)
        )
    skill_dir_json = json.dumps(skill_dir_ref)

    def _replace(match: re.Match[str]) -> str:
        if match.group("skill_env") is not None:
            return skill_dir_json
        if match.group("skill_var") is not None:
            return skill_dir_ref
        return plugin_root_ref

    return _CLAUDE_SKILL_REF_RE.sub(_replace, text)


def _rewrite_vendored_skill_command_links(
    text: str,
    *,
    command_stem_map: Mapping[str, str] | None,
    rel_depth: int,
) -> str:
    """Rewrite upstream ``../../commands/<stem>.md`` links in vendored skills to installed command skills (R56-C-S1).

    At ``rel_depth=0`` (``skills/<skill>/SKILL.md``), upstream ``../../commands/<stem>.md``
    rewrites to ``../<mapped>/SKILL.md``; at ``rel_depth=1``
    (``skills/<skill>/references/<file>.md``), ``../../../commands/<stem>.md``
    rewrites to ``../../<mapped>/SKILL.md`` (scaling by one ``../`` per level).
    """
    if not command_stem_map or "commands/" not in text:
        return text
    src_prefix = ("../" * (rel_depth + 2)) + "commands/"
    dst_prefix = "../" * (rel_depth + 1)

    def _transform(path_part: str) -> str:
        clean = path_part
        while clean.startswith("./"):
            clean = clean[2:]
        if not clean.startswith(src_prefix):
            return path_part
        rest = clean[len(src_prefix) :]
        if "/" in rest or not rest.lower().endswith(".md"):
            return path_part
        stem = rest[:-3]
        if not _VENDORED_CMD_STEM_RE.fullmatch(stem):
            return path_part
        mapped = command_stem_map.get(stem.lower())
        if not mapped:
            return path_part
        return f"{dst_prefix}{mapped}/SKILL.md"

    return _rewrite_markdown_links(text, _transform)


def _install_wrapped_vendored_skill(
    *,
    source_skill_dir: Path,
    dest_skill_dir: Path,
    skill_name: str,
    frontmatter: Mapping[str, Any],
    body: str,
    previous_source_roots: Sequence[Path],
    previous_tracked_files: Sequence[str] = (),
    command_stem_map: Mapping[str, str] | None = None,
    md_transform: Callable[[str, int], str] | None = None,
    portable_workspace: bool = False,
    wrapped_ref_out: dict[str, str] | None = None,
    allow_existing_full_ref: bool = False,
) -> list[str]:
    """Populate a zero-symlink wrapped ``skills/<name>/`` dir whose ``SKILL.md`` stays ``<= 24,000`` bytes.

    Copies sibling assets, ``references/`` contents, and the full upstream
    ``SKILL.md`` into ``references/full.md`` (or ``references/full-skill.md``)
    as real regular files, unlinking any owned legacy symlinks on upgrade.
    Returns sorted POSIX relative file paths written inside ``dest_skill_dir``.
    """
    full_ref_name = _vendored_skill_full_ref_name(source_skill_dir)
    _audit_wrapped_skill_target(
        dest_skill_dir,
        full_ref_name=full_ref_name,
        is_command=False,
        previous_source_roots=previous_source_roots,
        allow_existing_regular_file=allow_existing_full_ref,
    )
    _ensure_real_dir(dest_skill_dir)
    os.chmod(dest_skill_dir, 0o755)
    refs_dir = dest_skill_dir / "references"
    if refs_dir.is_symlink():
        if _is_owned_skill_link(refs_dir, previous_source_roots):
            refs_dir.unlink()
        else:
            raise AntigravityInstallError(
                f"{refs_dir} is a foreign symlink; refusing to overwrite"
            )
    _ensure_real_dir(refs_dir)
    os.chmod(refs_dir, 0o755)

    written_files: list[str] = _copy_skill_tree(
        source_skill_dir,
        dest_skill_dir,
        containment_root=source_skill_dir,
        skip_top_names=frozenset({"SKILL.md", "references"}),
        previous_source_roots=previous_source_roots,
        md_transform=md_transform,
        base_depth=0,
    )

    source_refs_dir = source_skill_dir / "references"
    copied_ref_top_names: set[str] = set()
    if source_refs_dir.is_symlink():
        resolved_refs = _resolve_contained_asset(source_refs_dir, source_skill_dir)
        if resolved_refs.is_dir():
            ref_files = _copy_skill_tree(
                resolved_refs,
                refs_dir,
                containment_root=source_skill_dir,
                previous_source_roots=previous_source_roots,
                md_transform=md_transform,
                base_depth=1,
            )
            for rel_file in ref_files:
                written_files.append(f"references/{rel_file}")
                copied_ref_top_names.add(rel_file.split("/", 1)[0])
    elif source_refs_dir.is_dir():
        ref_files = _copy_skill_tree(
            source_refs_dir,
            refs_dir,
            containment_root=source_skill_dir,
            previous_source_roots=previous_source_roots,
            md_transform=md_transform,
            base_depth=1,
        )
        for rel_file in ref_files:
            written_files.append(f"references/{rel_file}")
            copied_ref_top_names.add(rel_file.split("/", 1)[0])

    full_dest = refs_dir / full_ref_name
    if full_dest.is_symlink():
        if _is_owned_skill_link(full_dest, previous_source_roots):
            full_dest.unlink()
        else:
            raise AntigravityInstallError(
                f"{full_dest} is a foreign symlink; refusing to overwrite"
            )
    source_skill_md = _resolve_contained_asset(source_skill_dir / "SKILL.md", source_skill_dir)
    full_bytes, _ = _read_regular_file_bytes(
        source_skill_md,
        allow_verified_symlink=False,
    )
    try:
        full_text = full_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AntigravityInstallError(
            f"vendored skill file {source_skill_md} is not valid UTF-8: {exc}"
        ) from exc
    if md_transform is not None:
        full_text = md_transform(full_text, 0)
    shifted_full = _shift_wrapped_skill_links(
        full_text,
        command_stem_map=command_stem_map,
    )
    written_full_bytes = len(shifted_full.encode("utf-8"))
    _write_text_nofollow(full_dest, shifted_full, mode=0o644)
    written_files.append(f"references/{full_ref_name}")

    # Prune stale owned legacy symlinks and stale previously tracked files.
    expected_top_names = {"SKILL.md", "references"} | {
        rel.split("/", 1)[0] for rel in written_files
    }
    expected_ref_names = {full_ref_name} | copied_ref_top_names
    for existing_ref in sorted(refs_dir.iterdir(), key=lambda p: p.name):
        if existing_ref.name not in expected_ref_names and _is_owned_skill_link(
            existing_ref, previous_source_roots
        ):
            existing_ref.unlink()
    for existing_top in sorted(dest_skill_dir.iterdir(), key=lambda p: p.name):
        if existing_top.name not in expected_top_names and _is_owned_skill_link(
            existing_top, previous_source_roots
        ):
            existing_top.unlink()

    raw_declared_name = frontmatter.get("name")
    candidate_name = raw_declared_name.strip() if isinstance(raw_declared_name, str) else ""
    declared_name = (
        candidate_name
        if candidate_name and _SAFE_ENTRY_NAME_RE.fullmatch(candidate_name)
        else skill_name
    )
    declared_desc = (
        str(frontmatter.get("description") or "").strip() or f"PACT {skill_name} skill"
    )
    full_ref_rel = f"references/{full_ref_name}"
    wrapper_text = _render_wrapped_skill_md(
        name=declared_name,
        description=declared_desc,
        full_body=body,
        full_ref_rel=full_ref_rel,
        portable_plugin_root_note=(portable_workspace and "${PACT_PLUGIN_ROOT}" in shifted_full),
        full_ref_bytes=written_full_bytes,
    )
    _write_text_nofollow(dest_skill_dir / "SKILL.md", wrapper_text)
    written_files.append("SKILL.md")
    if wrapped_ref_out is not None:
        wrapped_ref_out[skill_name] = full_ref_rel

    final_files = sorted(set(written_files))
    if previous_tracked_files:
        _prune_stale_tracked_files(dest_skill_dir, previous_tracked_files, final_files)
    return final_files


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


def _extract_manifest_file_map(
    manifest: Mapping[str, Any] | None, key: str
) -> dict[str, list[str]]:
    if not isinstance(manifest, Mapping):
        return {}
    raw = manifest.get(key)
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, list[str]] = {}
    for entry_key, entry_val in raw.items():
        if not isinstance(entry_key, str) or not entry_key.strip() or not isinstance(entry_val, list):
            continue
        files = [item.strip() for item in entry_val if isinstance(item, str) and item.strip()]
        result[entry_key.strip()] = files
    return result


def _build_manifest_payload(
    *,
    scope: str,
    resolved_plugin_root: Path | str,
    agents: Sequence[str],
    command_skills: Sequence[str],
    vendored_skills_list: Sequence[str],
    copied_vendored_skills: Sequence[str] = (),
    owned_skill_files: Mapping[str, Sequence[str]] | None = None,
    wrapped_skills: Sequence[str],
    wrapped_vendored_skills: Sequence[str],
    bundled_protocols: Sequence[str] = (),
    bundled_references: Sequence[str] = (),
    bundled_hooks: Sequence[str] = (),
    owned_assets: Sequence[str] = (),
    include_mcp: bool,
    include_skills: bool,
    installed: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "scope": scope,
        "installed": installed,
        "generatedAt": _datetime.datetime.now(_datetime.timezone.utc).isoformat(),
        "counts": {
            "agents": len(agents),
            "commandSkills": len(command_skills),
            "vendoredSkills": len(vendored_skills_list),
        },
        "agentNames": list(agents),
        "commandSkillNames": list(command_skills),
        "vendoredSkillNames": list(vendored_skills_list),
        "copiedVendoredSkills": sorted(set(copied_vendored_skills)),
        "ownedSkillFiles": {
            key: sorted(set(values))
            for key, values in sorted((owned_skill_files or {}).items())
        },
        "wrappedSkillNames": sorted(set(wrapped_skills)),
        "wrappedVendoredSkillNames": list(wrapped_vendored_skills),
        "bundledProtocols": sorted(set(bundled_protocols)),
        "bundledReferences": sorted(set(bundled_references)),
        "bundledHooks": sorted(set(bundled_hooks)),
        "ownedAssets": list(owned_assets),
        "includeMcp": include_mcp,
        "includeSkills": include_skills,
    }
    if scope != "workspace":
        payload["sourcePlugin"] = str(resolved_plugin_root)
    return payload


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
    _assert_no_unsafe_path_control(plugin_root, "pluginRoot")
    source = _safe_expanduser(plugin_root, "pluginRoot", env=env, home=home)
    _assert_no_unsafe_path_control(str(source), "pluginRoot")
    if not source.is_dir():
        raise AntigravityInstallError(
            f"{source} is not a PACT plugin tree (missing hooks/hooks.json)"
        )
    try:
        resolved_plugin_root = source.resolve()
    except (OSError, RuntimeError) as exc:
        raise AntigravityInstallError(
            f"cannot resolve pluginRoot {source}: {exc}"
        ) from exc
    _assert_no_unsafe_path_control(str(resolved_plugin_root), "pluginRoot")
    validated_vendored_skills = _validate_source_plugin_tree(
        resolved_plugin_root, display_source=source
    )

    cleaned_python: str | None = None
    if python is not None:
        cleaned_python = normalize_antigravity_python(
            python,
            scope=scope,
            label="--python",
            env=env,
            home=home,
        )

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
        explicit_state_root = _normalize_config_path(
            state_root,
            "stateRoot",
            require_absolute=True,
            env=env,
            home=home,
        )
        _assert_state_root_dir_or_missing(explicit_state_root, "stateRoot")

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
    previous_copied_vendored: set[str] = set()
    previous_owned_skill_files: dict[str, list[str]] = {}
    has_previous_owned_skill_files = (
        existing_manifest is not None and "ownedSkillFiles" in existing_manifest
    )
    previous_bundled_protocols: list[str] = []
    previous_bundled_references: list[str] = []
    previous_bundled_hooks: list[str] = []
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
        previous_copied_vendored = set(
            _extract_manifest_str_list(existing_manifest, "copiedVendoredSkills")
        )
        previous_owned_skill_files = _extract_manifest_file_map(
            existing_manifest, "ownedSkillFiles"
        )
        previous_bundled_protocols = _extract_manifest_str_list(
            existing_manifest, "bundledProtocols"
        )
        previous_bundled_references = _extract_manifest_str_list(
            existing_manifest, "bundledReferences"
        )
        previous_bundled_hooks = _validate_manifest_rel_path_list(
            existing_manifest, "bundledHooks"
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
    effective_warm_worker: bool = True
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
                existing_warm_worker,
            ) = _parse_preserved_config(
                existing_raw,
                config_path,
                default_enforce_gates=default_enforce_gates,
                env=env,
                home=home,
                validate_python=False,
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
            if existing_state_root is not None and explicit_state_root is None:
                discarded_cli.append("stateRoot")
            if (
                existing_python is not None
                and python is None
                and existing_python != _WORKSPACE_DEFAULT_PYTHON
            ):
                discarded_cli.append("python")
            if existing_gates:
                discarded_config_only.append("gates")
            if existing_warm_socket is not None:
                discarded_config_only.append("warmSocket")
            if existing_warm_worker is not True:
                discarded_config_only.append("warmWorker")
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
            existing_warm_worker,
        ) = _parse_preserved_config(
            existing_raw,
            config_path,
            default_enforce_gates=default_enforce_gates,
            env=env,
            home=home,
            validate_python=(cleaned_python is None),
            validate_state_root=(explicit_state_root is None),
        )
        prior_mode = existing_mode
        effective_mode = mode if mode is not None else existing_mode
        if normalized_enforce is not None:
            effective_enforce_gates = normalized_enforce
        else:
            effective_enforce_gates = existing_enforce
        effective_default_role = default_role if default_role is not None else existing_role
        effective_gates = dict(existing_gates)
        if explicit_state_root is not None:
            effective_state_root = explicit_state_root
        elif existing_state_root is not None:
            effective_state_root = _normalize_config_path(
                existing_state_root,
                "stateRoot",
                hint="; run `pact install antigravity --reset` to restore the defaults",
                require_absolute=True,
                env=env,
                home=home,
            )
            _assert_state_root_dir_or_missing(
                effective_state_root,
                "preserved stateRoot",
                hint="; run `pact install antigravity --reset` to restore the defaults",
            )
        else:
            effective_state_root = None

        if existing_warm_socket is not None:
            effective_warm_socket = _normalize_config_path(
                existing_warm_socket,
                "warmSocket",
                hint="; run `pact install antigravity --reset` to restore the defaults",
                require_absolute=True,
                env=env,
                home=home,
            )
            if effective_warm_socket.exists() and effective_warm_socket.is_dir():
                raise AntigravityInstallError(
                    f"preserved warmSocket {effective_warm_socket} is a directory; "
                    "run `pact install antigravity --reset` to restore the defaults"
                )
        effective_warm_worker = existing_warm_worker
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
        _validate_known_enforce_gates(
            normalized_enforce, known_gate_ids=known_gate_ids
        )

    # R9-N2 / MIN-07: validate preserved enforceGates BEFORE effective_mode == "off"
    # wipes effective_enforce_gates so typos never pass silently (symmetric with R8-S2).
    preserved_hint = (
        "; run `pact install antigravity --reset` to restore the defaults"
        if preserved and scope == "global"
        else ""
    )
    if normalized_enforce is None and effective_enforce_gates:
        _validate_known_enforce_gates(
            effective_enforce_gates,
            known_gate_ids=known_gate_ids,
            hint=preserved_hint,
        )

    # R8-S2: validate preserved per-gate override keys against known vendored gate IDs.
    if effective_gates:
        _validate_known_enforce_gates(
            sorted(effective_gates),
            known_gate_ids=known_gate_ids,
            hint=preserved_hint,
        )

    if effective_mode == "off":
        effective_enforce_gates = ()

    # R12-S1: in shadow mode (without explicit --enforce-gate), prune any gate
    # from enforceGates whose preserved gates entry explicitly sets "shadow" or
    # "off" so plain reinstalls and `--mode shadow` never contradict or silently
    # promote a demoted gate back to enforce.
    demoted_from_enforce = False
    if effective_mode == "shadow" and normalized_enforce is None and effective_gates:
        pruned_shadow_or_off = [
            gate
            for gate in effective_enforce_gates
            if effective_gates.get(gate) in ("shadow", "off")
        ]
        if pruned_shadow_or_off:
            effective_enforce_gates = tuple(
                gate
                for gate in effective_enforce_gates
                if effective_gates.get(gate) not in ("shadow", "off")
            )
            if prior_mode == "shadow" and any(
                gate not in INCOMPATIBLE_ENFORCE_GATES for gate in pruned_shadow_or_off
            ):
                demoted_from_enforce = True
            notes.append(
                "shadow mode removed shadowed/disabled gate(s) from enforceGates: "
                f"{', '.join(pruned_shadow_or_off)}"
            )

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
        # R13-N1: snapshot explicitly shadowed/off overrides BEFORE clearing
        # redundant shadow entries so default-restoration below cannot silently
        # promote a gate the user explicitly set to "shadow" or "off".
        preserved_shadow_or_off = {
            gate
            for gate, gate_mode in effective_gates.items()
            if gate_mode in ("shadow", "off")
        }
        if effective_gates:
            cleared_shadow: list[str] = []
            for gate in list(effective_gates):
                gate_mode = effective_gates[gate]
                if (
                    gate in INCOMPATIBLE_ENFORCE_GATES
                    and gate_mode in ("shadow", "enforce")
                ) or (
                    gate_mode == "shadow" and gate not in effective_enforce_gates
                ):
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
            should_restore_defaults = (
                prior_mode == "off"
                or (prior_mode == "enforce" and not effective_enforce_gates)
                or (bool(removed_incompatible) and not effective_enforce_gates)
            )
            if should_restore_defaults and not demoted_from_enforce:
                restorable = tuple(
                    gate
                    for gate in default_enforce_gates
                    if gate not in preserved_shadow_or_off
                )
                if restorable and effective_enforce_gates != restorable:
                    effective_enforce_gates = restorable
                    notes.append(
                        "--mode shadow restored default enforceGates: "
                        f"{', '.join(restorable)}"
                    )

    # MIN-07: validate preserved enforce_gates against known vendored gate IDs.
    hint = (
        "; run `pact install antigravity --reset` to restore the defaults"
        if preserved and scope == "global" and enforce_gates is None
        else ""
    )
    _validate_known_enforce_gates(
        effective_enforce_gates, known_gate_ids=known_gate_ids, hint=hint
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
                f"{', '.join(shadowed_t2)} (Antigravity lacks a native task board/scheduler "
                "for acceptance_stall_launcher and dispatch_gate, and ask_question output "
                "for merge_guard_pre; pass --enforce-gate <gate> to opt in explicitly)"
            )
        # R11-S1: prune any gate from enforceGates whose effective gates entry is
        # shadowed or off so pact-config.json and CLI summaries never contradict.
        pruned_contradictory = [
            gate
            for gate in effective_enforce_gates
            if effective_gates.get(gate) in ("shadow", "off")
        ]
        if pruned_contradictory:
            effective_enforce_gates = tuple(
                gate
                for gate in effective_enforce_gates
                if effective_gates.get(gate) not in ("shadow", "off")
            )
            notes.append(
                "--mode enforce removed shadowed/disabled gate(s) from enforceGates: "
                f"{', '.join(pruned_contradictory)}"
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
    except (PlaybookError, UnicodeDecodeError) as exc:
        raise AntigravityInstallError(f"failed to compile playbook: {exc}") from exc

    source_vendored_skills = validated_vendored_skills if include_skills else []
    coverage_counts = _compute_coverage_counts(resolved_plugin_root)
    command_stem_map = _build_command_stem_map(playbook)
    owned_previous_wrapped_commands = _resolve_owned_previous_wrapped_commands(
        existing_manifest,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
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
    protocols_dir = destination / "protocols"
    reference_dir = destination / "reference"
    hooks_dir = destination / "hooks"
    agents_dir = destination / "agents"
    skills_dir = destination / "skills"

    _preflight_destination_entries(
        destination,
        include_mcp=include_mcp,
        include_skills=include_skills,
    )
    _preflight_nested_owned_entries(
        destination,
        resolved_plugin_root=resolved_plugin_root,
        playbook=playbook,
        previous_agent_names=previous_agent_names,
        previous_command_skills=previous_command_skills,
        previous_wrapped_vendored=previous_wrapped_vendored,
        previous_copied_vendored=previous_copied_vendored,
        previous_owned_skill_files=previous_owned_skill_files,
        owned_previous_wrapped_commands=owned_previous_wrapped_commands,
        previous_bundled_protocols=previous_bundled_protocols,
        previous_bundled_references=previous_bundled_references,
        previous_bundled_hooks=previous_bundled_hooks,
        previous_source_roots=previous_source_roots,
        include_skills=include_skills,
        validated_vendored_skills=validated_vendored_skills,
        scope=scope,
        command_stem_map=command_stem_map,
    )
    source_protocols_dir = resolved_plugin_root / "protocols"
    source_reference_dir = resolved_plugin_root / "reference"
    source_hooks_dir = resolved_plugin_root / "hooks"
    previous_command_set: set[str] = {
        _validate_safe_entry_name(prev_cmd, "command skill")
        for prev_cmd in previous_command_skills
    }

    detected_checkout_src = _detect_checkout_src()
    if scope == "workspace":
        pinned_python = cleaned_python or _WORKSPACE_DEFAULT_PYTHON
        effective_checkout_src: Path | None = None
        if detected_checkout_src is not None:
            notes.append(
                "workspace install omitted machine-local checkout paths "
                "(_CHECKOUT_SRC/pluginRoot); ensure pact-harness is installed "
                "in the target Python environment (or PYTHONPATH is set) AND "
                "PACT_PLUGIN_ROOT (or a local harness checkout / pact dev link) "
                "is configured"
            )
    else:
        if cleaned_python is not None:
            pinned_python = cleaned_python
        elif preserved_python is not None:
            pinned_python = preserved_python
        else:
            pinned_python = normalize_antigravity_python(
                sys.executable,
                scope="global",
                label="default python",
                hint="; pass --python <path-to-python3> to select a supported Python interpreter",
                env=env,
                home=home,
            )
        effective_checkout_src = detected_checkout_src

    fresh_install = existing_manifest is None
    destination_existed_before = destination.exists()
    destination_was_empty = (
        destination_existed_before
        and destination.is_dir()
        and not destination.is_symlink()
        and not any(destination.iterdir())
    )

    destination = _ensure_contained_dirs(base, rel_parts)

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
                copied_vendored_skills=(),
                owned_skill_files={},
                wrapped_skills=(),
                wrapped_vendored_skills=(),
                bundled_protocols=(),
                bundled_references=(),
                bundled_hooks=(),
                include_mcp=include_mcp,
                include_skills=include_skills,
            )
            _write_text_nofollow(
                manifest_path,
                json.dumps(initial_manifest, indent=2, sort_keys=True) + "\n",
            )

        # 1) assets/logo.svg (plugin.json is written at 8a after skills/ populates generated_commands)
        _ensure_real_dir(assets_dir)
        _write_text_nofollow(logo_path, _PACT_LOGO_SVG)

        # 2) hooks.json at plugin root (NEVER hooks/hooks.json); relative ./scripts/pact-hook.py
        _write_text_nofollow(
            hooks_path,
            json.dumps(_render_hooks_json(pinned_python), indent=2) + "\n",
        )

        # 3) scripts/pact-hook.py (pure-stdlib fail-closed executable shim)
        _ensure_real_dir(scripts_dir)
        _write_text_nofollow(
            hook_shim_path,
            _render_hook_shim(effective_checkout_src),
            mode=0o755,
        )

        # 4) pact-config.json (omit machine-local pluginRoot on workspace scope)
        config_payload: dict[str, Any] = {
            "schemaVersion": SCHEMA_VERSION,
            "mode": effective_mode,
            "enforceGates": list(effective_enforce_gates),
            "gates": dict(sorted(effective_gates.items())),
            "defaultRole": effective_default_role,
            "python": pinned_python,
            "warmWorker": effective_warm_worker,
        }
        if scope == "global":
            config_payload["pluginRoot"] = str(resolved_plugin_root)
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
            if scope == "global":
                mcp_payload = _render_mcp_config(
                    pinned_python,
                    resolved_plugin_root,
                    scope="global",
                    checkout_src=effective_checkout_src,
                    state_root=effective_state_root,
                    mcp_state_root=effective_state_root,
                )
            else:
                mcp_payload = _render_mcp_config(
                    pinned_python,
                    None,
                    scope="workspace",
                    checkout_src=None,
                    state_root=effective_state_root,
                    mcp_state_root=None,
                )
            _write_text_nofollow(
                mcp_config_path,
                json.dumps(mcp_payload, indent=2) + "\n",
            )
        else:
            _assert_not_symlink(mcp_config_path, "MCP config")
            if mcp_config_path.is_file():
                mcp_config_path.unlink()
            mcp_config_path = None

        # 6) Bundled protocols/ and reference/ (real files, zero symlinks, F-07)
        portable_ws = scope == "workspace"
        bundled_protocols: list[str] = []
        if source_protocols_dir.is_dir():
            bundled_protocols = _copy_skill_tree(
                source_protocols_dir,
                protocols_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
            )
            _rewrite_bundled_doc_links(
                protocols_dir,
                bundled_protocols,
                resolved_plugin_root=resolved_plugin_root,
                portable_workspace=portable_ws,
                include_skills=include_skills,
                command_stem_map=command_stem_map,
            )
            if previous_bundled_protocols:
                _prune_stale_tracked_files(
                    protocols_dir, previous_bundled_protocols, bundled_protocols
                )
        elif previous_bundled_protocols and protocols_dir.is_dir():
            _remove_owned_copied_tree(
                protocols_dir,
                previous_bundled_protocols,
                source_roots=previous_source_roots,
                notes=notes,
            )

        bundled_references: list[str] = []
        if source_reference_dir.is_dir():
            bundled_references = _copy_skill_tree(
                source_reference_dir,
                reference_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
            )
            _rewrite_bundled_doc_links(
                reference_dir,
                bundled_references,
                resolved_plugin_root=resolved_plugin_root,
                portable_workspace=portable_ws,
                include_skills=include_skills,
                command_stem_map=command_stem_map,
            )
            if previous_bundled_references:
                _prune_stale_tracked_files(
                    reference_dir, previous_bundled_references, bundled_references
                )
        elif previous_bundled_references and reference_dir.is_dir():
            _remove_owned_copied_tree(
                reference_dir,
                previous_bundled_references,
                source_roots=previous_source_roots,
                notes=notes,
            )

        # 6b) Bundled hooks/**/*.py (real regular files, zero symlinks, R64-C-B1)
        # Copied skill scripts (e.g., skills/pact-memory/scripts/pact_session.py)
        # resolve <plugin_dir>/hooks on sys.path to import shared.* and pin_caps.
        bundled_hooks: list[str] = []
        if include_skills and source_hooks_dir.is_dir():
            bundled_hooks = _copy_skill_tree(
                source_hooks_dir,
                hooks_dir,
                containment_root=resolved_plugin_root,
                previous_source_roots=previous_source_roots,
                file_filter=_is_python_rel_path,
                reject_source_symlinks=True,
            )
            if bundled_hooks:
                if previous_bundled_hooks:
                    _prune_stale_tracked_files(
                        hooks_dir, previous_bundled_hooks, bundled_hooks
                    )
            elif previous_bundled_hooks and hooks_dir.is_dir() and not hooks_dir.is_symlink():
                _remove_owned_copied_tree(
                    hooks_dir,
                    previous_bundled_hooks,
                    source_roots=previous_source_roots,
                    notes=notes,
                )
        elif previous_bundled_hooks and hooks_dir.is_dir() and not hooks_dir.is_symlink():
            _remove_owned_copied_tree(
                hooks_dir,
                previous_bundled_hooks,
                source_roots=previous_source_roots,
                notes=notes,
            )

        # 7) agents/<persona.name>.md (+ prune stale owned agents on upgrade)
        _ensure_real_dir(agents_dir)
        agent_platform_notes = (
            playbook.platform_notes
            if (include_mcp and include_skills)
            else antigravity_platform_notes(
                include_mcp=include_mcp, include_skills=include_skills
            )
        )
        generated_agents: list[str] = []
        for persona in playbook.personas:
            agent_name = _validate_safe_entry_name(persona.name, "agent")
            agent_path = agents_dir / f"{agent_name}.md"
            relativized_persona = Persona(
                name=persona.name,
                description=persona.description,
                body=_relativize_plugin_refs(
                    persona.body,
                    resolved_plugin_root,
                    portable_workspace=portable_ws,
                    installed_plugin_dir=destination,
                    include_skills=include_skills,
                    link_depth=1,
                    command_stem_map=command_stem_map,
                ),
                source=persona.source,
                metadata=persona.metadata,
            )
            _write_text_nofollow(
                agent_path,
                _render_agent_md(
                    relativized_persona,
                    platform_notes=agent_platform_notes,
                    include_mcp=include_mcp,
                    include_skills=include_skills,
                ),
            )
            generated_agents.append(agent_name)
        generated_agent_set = set(generated_agents)
        for prev_agent in previous_agent_names:
            validated_agent = _validate_safe_entry_name(prev_agent, "agent")
            if validated_agent not in generated_agent_set:
                stale_agent = agents_dir / f"{validated_agent}.md"
                if stale_agent.is_file() and not stale_agent.is_symlink():
                    stale_agent.unlink()

        # 8) skills/ (zero symlinks: real copied vendored skills + compiled command skills)
        copied_vendored: list[str] = []
        owned_skill_files: dict[str, list[str]] = {}
        skipped_skills: list[str] = []
        generated_commands: list[str] = []
        wrapped_command_skills: list[str] = []
        wrapped_vendored_skills: list[str] = []
        wrapped_vendored_refs: dict[str, str] = {}
        source_vendored_full_ref_names: dict[str, str] = {}

        if include_skills:
            _ensure_real_dir(skills_dir)

            current_vendored_names: set[str] = set()
            for skill_name, resolved_skill_dir in source_vendored_skills:
                current_vendored_names.add(skill_name)
                source_vendored_full_ref_names[skill_name] = _vendored_skill_full_ref_name(
                    resolved_skill_dir
                )
                dest_entry = skills_dir / skill_name

                is_tracked_copied = skill_name in previous_copied_vendored
                is_legacy_wrapped = _is_owned_wrapped_vendored_dir(
                    dest_entry,
                    skill_name,
                    previous_wrapped_vendored,
                    previous_source_roots,
                )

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
                    if not dest_entry.is_dir():
                        skipped_skills.append(skill_name)
                        notes.append(
                            f"{dest_entry} already exists and is not a directory; left alone"
                        )
                        continue
                    if not is_tracked_copied and not is_legacy_wrapped:
                        skipped_skills.append(skill_name)
                        notes.append(
                            f"{dest_entry} already exists and is not owned by this installer; "
                            "left alone"
                        )
                        continue

                skill_md_path = _resolve_contained_asset(
                    resolved_skill_dir / "SKILL.md", resolved_skill_dir
                )
                skill_md_bytes, _ = _read_regular_file_bytes(
                    skill_md_path, allow_verified_symlink=False
                )
                try:
                    skill_md_text = skill_md_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise AntigravityInstallError(
                        f"vendored skill file {skill_md_path} is not valid UTF-8: {exc}"
                    ) from exc
                def _skill_md_transform(
                    text: str,
                    rel_depth: int = 0,
                    *,
                    _skill_name: str = skill_name,
                ) -> str:
                    return _transform_vendored_skill_md(
                        text,
                        skill_name=_skill_name,
                        destination=destination,
                        scope=scope,
                        resolved_plugin_root=resolved_plugin_root,
                        command_stem_map=command_stem_map,
                        rel_depth=rel_depth,
                    )

                rewritten_skill_md_text = _skill_md_transform(skill_md_text, 0)
                front, body = split_frontmatter(rewritten_skill_md_text)
                needs_wrap = len(rewritten_skill_md_text.encode("utf-8")) > MAX_SKILL_BODY_BYTES

                prev_files = previous_owned_skill_files.get(skill_name, ())
                if not needs_wrap:
                    if is_legacy_wrapped:
                        _remove_owned_wrapped_vendored_skill(
                            dest_entry, previous_source_roots, notes
                        )
                    written = _copy_skill_tree(
                        resolved_skill_dir,
                        dest_entry,
                        containment_root=resolved_skill_dir,
                        previous_source_roots=previous_source_roots,
                        md_transform=_skill_md_transform,
                    )
                    if prev_files:
                        _prune_stale_tracked_files(dest_entry, prev_files, written)
                    copied_vendored.append(skill_name)
                    owned_skill_files[skill_name] = written
                else:
                    full_ref_rel = f"references/{source_vendored_full_ref_names[skill_name]}"
                    allow_existing_full_ref = (
                        full_ref_rel in set(prev_files)
                        or (
                            skill_name in previous_wrapped_vendored
                            and skill_name not in previous_owned_skill_files
                        )
                    )
                    written = _install_wrapped_vendored_skill(
                        source_skill_dir=resolved_skill_dir,
                        dest_skill_dir=dest_entry,
                        skill_name=skill_name,
                        frontmatter=front,
                        body=body,
                        previous_source_roots=previous_source_roots,
                        previous_tracked_files=prev_files,
                        command_stem_map=command_stem_map,
                        md_transform=_skill_md_transform,
                        portable_workspace=portable_ws,
                        wrapped_ref_out=wrapped_vendored_refs,
                        allow_existing_full_ref=allow_existing_full_ref,
                    )
                    copied_vendored.append(skill_name)
                    wrapped_vendored_skills.append(skill_name)
                    owned_skill_files[skill_name] = written

            # Prune stale vendored skills (copied dirs, legacy symlinks & legacy wrapped dirs).
            for prev_copied in sorted(previous_copied_vendored):
                validated_copied = _validate_safe_entry_name(prev_copied, "vendored skill")
                if validated_copied not in current_vendored_names:
                    _remove_owned_copied_tree(
                        skills_dir / validated_copied,
                        previous_owned_skill_files.get(prev_copied, ()),
                        source_roots=previous_source_roots,
                        notes=notes,
                        allow_untracked_fallback=not has_previous_owned_skill_files,
                    )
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
            for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
                if entry.name not in current_vendored_names and _is_owned_skill_link(
                    entry, previous_source_roots
                ):
                    entry.unlink()

            current_command_names: set[str] = set()
            for command in playbook.commands:
                cmd_name = _validate_safe_entry_name(command.name, "command skill")
                current_command_names.add(cmd_name)
                cmd_dir = skills_dir / cmd_name
                is_owned_cmd = cmd_name in previous_command_set
                if not is_owned_cmd and (cmd_dir.is_symlink() or cmd_dir.exists()):
                    skipped_skills.append(cmd_name)
                    if cmd_dir.is_symlink():
                        notes.append(
                            f"{cmd_dir} is a link this installer does not own; left alone"
                        )
                    elif not cmd_dir.is_dir():
                        notes.append(
                            f"{cmd_dir} already exists and is not a directory; left alone"
                        )
                    else:
                        notes.append(
                            f"{cmd_dir} already exists and is not owned by this installer; "
                            "left alone"
                        )
                    continue
                _ensure_real_dir(cmd_dir)
                skill_relativized_body = _relativize_plugin_refs(
                    command.body,
                    resolved_plugin_root,
                    portable_workspace=portable_ws,
                    installed_plugin_dir=destination,
                    link_depth=2,
                    command_stem_map=command_stem_map,
                )
                skill_depth_body = _rewrite_command_sibling_links(
                    skill_relativized_body,
                    command_stem_map=command_stem_map,
                    parent_prefix="../",
                )
                relativized_cmd = Command(
                    name=command.name,
                    description=command.description,
                    argument_hint=command.argument_hint,
                    body=skill_depth_body,
                    source=command.source,
                )
                rendered_skill_md, full_ref_body = _render_command_skill_md(relativized_cmd)
                if full_ref_body is not None:
                    _audit_wrapped_skill_target(
                        cmd_dir,
                        full_ref_name="full.md",
                        is_command=True,
                        previous_source_roots=previous_source_roots,
                        allow_existing_regular_file=(
                            cmd_name in owned_previous_wrapped_commands
                        ),
                    )
                    refs_dir = cmd_dir / "references"
                    _ensure_real_dir(refs_dir)
                    full_ref_path = refs_dir / "full.md"
                    full_ref_relativized = _relativize_plugin_refs(
                        command.body,
                        resolved_plugin_root,
                        portable_workspace=portable_ws,
                        installed_plugin_dir=destination,
                        link_depth=3,
                        command_stem_map=command_stem_map,
                    )
                    full_ref_disk_body = _rewrite_command_sibling_links(
                        full_ref_relativized.lstrip("\n"),
                        command_stem_map=command_stem_map,
                        parent_prefix="../../",
                    )
                    if full_ref_disk_body and not full_ref_disk_body.endswith("\n"):
                        full_ref_disk_body += "\n"
                    _write_text_nofollow(full_ref_path, full_ref_disk_body)
                    needs_plugin_root_note = (
                        portable_ws and "${PACT_PLUGIN_ROOT}" in full_ref_disk_body
                    )
                    wrapper_md = _render_wrapped_skill_md(
                        name=cmd_name,
                        description=command.description.strip() or f"PACT {cmd_name} command",
                        full_body=full_ref_body,
                        full_ref_rel="references/full.md",
                        portable_plugin_root_note=needs_plugin_root_note,
                        full_ref_bytes=len(full_ref_disk_body.encode("utf-8")),
                    )
                    _write_text_nofollow(cmd_dir / "SKILL.md", wrapper_md)
                    wrapped_command_skills.append(cmd_name)
                else:
                    _write_text_nofollow(cmd_dir / "SKILL.md", rendered_skill_md)
                    stale_refs = cmd_dir / "references"
                    if (
                        cmd_name in owned_previous_wrapped_commands
                        and stale_refs.is_dir()
                        and not stale_refs.is_symlink()
                    ):
                        stale_full = stale_refs / "full.md"
                        if stale_full.is_file() and not stale_full.is_symlink():
                            stale_full.unlink()
                        if not any(stale_refs.iterdir()):
                            stale_refs.rmdir()
                generated_commands.append(cmd_name)

            # Prune stale command skills removed in a newer PACT version.
            for prev_cmd in sorted(previous_command_set):
                if prev_cmd not in current_command_names:
                    _remove_owned_command_skill(
                        skills_dir / prev_cmd,
                        notes,
                        remove_full_ref=(prev_cmd in owned_previous_wrapped_commands),
                    )
        else:
            if skills_dir.is_dir():
                for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
                    if _is_owned_skill_link(entry, previous_source_roots):
                        entry.unlink()
                for prev_copied in sorted(previous_copied_vendored):
                    validated_copied = _validate_safe_entry_name(prev_copied, "vendored skill")
                    _remove_owned_copied_tree(
                        skills_dir / validated_copied,
                        previous_owned_skill_files.get(prev_copied, ()),
                        source_roots=previous_source_roots,
                        notes=notes,
                        allow_untracked_fallback=not has_previous_owned_skill_files,
                    )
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
                for cmd_name in sorted(previous_command_set):
                    _remove_owned_command_skill(
                        skills_dir / cmd_name,
                        notes,
                        remove_full_ref=(cmd_name in owned_previous_wrapped_commands),
                    )
                if not any(skills_dir.iterdir()):
                    skills_dir.rmdir()
            notes.append("skills skipped (--no-skills)")

        for note in playbook.notes:
            notes.append(f"playbook note: {note}")
        for warning in playbook.warnings:
            notes.append(f"playbook warning: {warning}")

        # 8a) plugin.json (rendered after skills/ so suggestedPrompts only lists installed commands)
        _write_text_nofollow(
            plugin_json_path,
            json.dumps(
                _render_plugin_json(
                    installed_commands=generated_commands,
                    include_skills=include_skills,
                    include_mcp=include_mcp,
                ),
                indent=2,
            )
            + "\n",
        )

        # 8b) rules/AGENTS.md (rendered after skills/ so packaged counts reflect actual installed skills)
        rules_text = _render_rules_md(
            mode=effective_mode,
            enforce_gates=effective_enforce_gates,
            gates=effective_gates,
            default_role=effective_default_role,
            include_mcp=include_mcp,
            coverage_counts=coverage_counts,
            agent_count=len(generated_agents),
            specialist_count=sum(
                1 for agent_name in generated_agents if agent_name != "pact-orchestrator"
            ),
            command_count=len(generated_commands),
            vendored_skill_count=len(copied_vendored),
            workflow_commands=generated_commands,
            scope=scope,
            skipped_skill_count=len(skipped_skills),
            include_skills=include_skills,
            has_bundled_hooks=bool(bundled_hooks),
            has_bundled_references=bool(bundled_references),
        )
        rules_bytes = len(rules_text.encode("utf-8"))
        if rules_bytes > MAX_RULE_BYTES:
            raise AntigravityInstallError(
                f"generated rules/AGENTS.md is {rules_bytes} UTF-8 bytes, exceeding "
                f"MAX_RULE_BYTES ({MAX_RULE_BYTES})"
            )
        _ensure_real_dir(rules_dir)
        _write_text_nofollow(rules_path, rules_text)

        # 8c) R43-C-N1 / R44-C-B2 / R44-C-S1 / R44-C-N1: retarget #anchor links pointing at
        # split SKILL.md stubs to references/full*.md strictly across installer-owned Markdown
        # files (including rules/AGENTS.md written in 8b, excluding unowned/skipped user files).
        if include_skills:
            wrapped_skill_refs: dict[str, str] = {
                cmd_name: "references/full.md" for cmd_name in wrapped_command_skills
            }
            for vend_name in wrapped_vendored_skills:
                wrapped_skill_refs[vend_name] = wrapped_vendored_refs.get(
                    vend_name, "references/full.md"
                )
            if wrapped_skill_refs:
                owned_md_files: list[Path] = []
                for rel_proto in bundled_protocols:
                    if rel_proto.endswith(".md"):
                        owned_md_files.append(protocols_dir / rel_proto)
                for rel_ref in bundled_references:
                    if rel_ref.endswith(".md"):
                        owned_md_files.append(reference_dir / rel_ref)
                for agent_name in generated_agents:
                    owned_md_files.append(agents_dir / f"{agent_name}.md")
                for vend_name in copied_vendored:
                    for rel_skill_file in owned_skill_files.get(vend_name, ()):
                        if rel_skill_file.endswith(".md"):
                            owned_md_files.append(skills_dir / vend_name / rel_skill_file)
                for cmd_name in generated_commands:
                    owned_md_files.append(skills_dir / cmd_name / "SKILL.md")
                    if cmd_name in wrapped_command_skills:
                        owned_md_files.append(skills_dir / cmd_name / "references" / "full.md")
                owned_md_files.append(rules_path)
                _retarget_split_skill_anchors(
                    destination,
                    wrapped_skill_refs=wrapped_skill_refs,
                    owned_md_files=owned_md_files,
                    owned_skill_names=set(copied_vendored) | set(generated_commands),
                    owned_skill_files=owned_skill_files,
                    wrapped_command_skills=wrapped_command_skills,
                    wrapped_vendored_skills=wrapped_vendored_skills,
                    command_skill_names=generated_commands,
                    command_stem_map=command_stem_map,
                    portable_workspace=portable_ws,
                    previous_source_roots=previous_source_roots,
                    source_vendored_full_ref_names=source_vendored_full_ref_names,
                    previous_owned_skill_files=previous_owned_skill_files,
                    previous_wrapped_vendored=previous_wrapped_vendored,
                    owned_previous_wrapped_commands=owned_previous_wrapped_commands,
                )
                post_rules_bytes = len(rules_path.read_bytes())
                if post_rules_bytes > MAX_RULE_BYTES:
                    raise AntigravityInstallError(
                        f"retargeted rules/AGENTS.md is {post_rules_bytes} UTF-8 bytes, "
                        f"exceeding MAX_RULE_BYTES ({MAX_RULE_BYTES})"
                    )

        # 9) .pact-antigravity.json manifest (final complete inventory)
        manifest = _build_manifest_payload(
            scope=scope,
            resolved_plugin_root=resolved_plugin_root,
            agents=generated_agents,
            command_skills=generated_commands,
            vendored_skills_list=copied_vendored,
            copied_vendored_skills=copied_vendored,
            owned_skill_files=owned_skill_files,
            wrapped_skills=wrapped_command_skills + wrapped_vendored_skills,
            wrapped_vendored_skills=wrapped_vendored_skills,
            bundled_protocols=bundled_protocols,
            bundled_references=bundled_references,
            bundled_hooks=bundled_hooks,
            owned_assets=(LOGO_REL_PATH,),
            include_mcp=include_mcp,
            include_skills=include_skills,
        )
        _write_text_nofollow(
            manifest_path,
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        )
    except BaseException:
        if fresh_install and destination.is_dir() and not destination.is_symlink():
            if not destination_existed_before:
                shutil.rmtree(destination, ignore_errors=True)
            elif destination_was_empty:
                for child in list(destination.iterdir()):
                    try:
                        if child.is_symlink() or not child.is_dir():
                            child.unlink()
                        else:
                            shutil.rmtree(child, ignore_errors=True)
                    except OSError:
                        pass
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
        vendored_skills=tuple(copied_vendored),
        skipped_skills=tuple(skipped_skills),
        notes=tuple(notes),
    )


def _validate_safe_rel_posix_path(entry: Any, label: str) -> str:
    """Validate one manifest-tracked relative POSIX file path (R32-S4)."""
    if (
        not isinstance(entry, str)
        or not entry
        or entry != entry.strip()
        or entry.startswith("/")
        or entry.endswith("/")
        or "\\" in entry
        or "\x00" in entry
        or "//" in entry
    ):
        raise AntigravityInstallError(
            f"manifest {label} contains invalid relative path: {entry!r}"
        )
    for part in entry.split("/"):
        _validate_safe_asset_name(part, label)
    return entry


def _validate_manifest_rel_path_list(
    manifest: Mapping[str, Any] | None, key: str
) -> list[str]:
    """Strictly validate a manifest relative-POSIX-path list when ``key`` is present (R64-C-B1)."""
    if not isinstance(manifest, Mapping) or key not in manifest:
        return []
    raw_items = manifest[key]
    if not isinstance(raw_items, list):
        raise AntigravityInstallError(f"manifest {key} must be a list")
    return [_validate_safe_rel_posix_path(entry, key) for entry in raw_items]


def _validate_uninstall_manifest_entries(
    loaded: Mapping[str, Any],
) -> tuple[
    list[str],
    list[str],
    list[str],
    set[str],
    list[str],
    dict[str, list[str]],
    list[str],
    list[str],
    list[str],
]:
    """Pre-validate all uninstall manifest entry collections before any filesystem mutation (R31-S1 / R32-S4 / R64-C-B1)."""
    validated_assets: list[str] = []
    if "ownedAssets" in loaded:
        raw_assets = loaded["ownedAssets"]
        if not isinstance(raw_assets, list):
            raise AntigravityInstallError("manifest ownedAssets must be a list")
        for entry in raw_assets:
            if not isinstance(entry, str) or not entry or "\\" in entry or "\x00" in entry:
                raise AntigravityInstallError(
                    f"manifest ownedAssets contains invalid asset path: {entry!r}"
                )
            asset_parts = Path(entry).parts
            if len(asset_parts) != 2 or asset_parts[0] != "assets":
                raise AntigravityInstallError(
                    f"manifest ownedAssets contains invalid asset path: {entry!r}"
                )
            validated_assets.append(_validate_safe_entry_name(asset_parts[1], "asset"))
    if not validated_assets:
        validated_assets = [_validate_safe_entry_name(Path(LOGO_REL_PATH).parts[1], "asset")]

    validated_agents: list[str] = []
    if "agentNames" in loaded:
        raw_agents = loaded["agentNames"]
        # R16-S4: non-list agentNames fails safe by preserving user-owned agents/*.md;
        # list entries are strictly validated before any file is unlinked (R31-S1).
        if isinstance(raw_agents, list):
            for entry in raw_agents:
                validated_agents.append(_validate_safe_entry_name(entry, "agent"))

    def _validate_name_list(key: str, label: str) -> list[str]:
        if key not in loaded:
            return []
        raw_items = loaded[key]
        if not isinstance(raw_items, list):
            raise AntigravityInstallError(f"manifest {key} must be a list")
        return [_validate_safe_entry_name(entry, label) for entry in raw_items]

    validated_copied = _validate_name_list("copiedVendoredSkills", "vendored skill")
    validated_wrapped = set(_validate_name_list("wrappedVendoredSkillNames", "vendored skill"))
    validated_commands = _validate_name_list("commandSkillNames", "command skill")

    validated_owned_skill_files: dict[str, list[str]] = {}
    if "ownedSkillFiles" in loaded:
        raw_skill_files = loaded["ownedSkillFiles"]
        if not isinstance(raw_skill_files, Mapping):
            raise AntigravityInstallError("manifest ownedSkillFiles must be an object")
        for skill_key, rel_list in raw_skill_files.items():
            safe_skill = _validate_safe_entry_name(skill_key, "owned skill")
            if not isinstance(rel_list, list):
                raise AntigravityInstallError(
                    f"manifest ownedSkillFiles[{safe_skill!r}] must be a list"
                )
            validated_owned_skill_files[safe_skill] = [
                _validate_safe_rel_posix_path(rel, f"ownedSkillFiles[{safe_skill!r}]")
                for rel in rel_list
            ]

    validated_protocols = _validate_manifest_rel_path_list(loaded, "bundledProtocols")
    validated_references = _validate_manifest_rel_path_list(loaded, "bundledReferences")
    validated_hooks = _validate_manifest_rel_path_list(loaded, "bundledHooks")
    return (
        validated_assets,
        validated_agents,
        validated_copied,
        validated_wrapped,
        validated_commands,
        validated_owned_skill_files,
        validated_protocols,
        validated_references,
        validated_hooks,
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

    has_agent_names_field = "agentNames" in loaded
    has_owned_skill_files_field = "ownedSkillFiles" in loaded
    (
        owned_asset_names,
        owned_agents,
        owned_copied_vendored,
        owned_wrapped_vendored,
        owned_commands,
        owned_skill_files,
        owned_protocols,
        owned_references,
        owned_hooks,
    ) = _validate_uninstall_manifest_entries(loaded)
    owned_wrapped_commands = _resolve_owned_previous_wrapped_commands(
        loaded,
        previous_command_skills=owned_commands,
        previous_wrapped_vendored=owned_wrapped_vendored,
    )

    # Remove installer-owned root files (never follow symlinks).
    for root_file in ("plugin.json", "hooks.json", CONFIG_NAME, "mcp_config.json"):
        file_path = destination / root_file
        if file_path.is_file() and not file_path.is_symlink():
            file_path.unlink()

    # FUT-04: remove installer-owned assets (assets/logo.svg) while preserving user files.
    assets_dir = destination / "assets"
    if assets_dir.is_dir() and not assets_dir.is_symlink():
        for safe_asset in owned_asset_names:
            asset_file = assets_dir / safe_asset
            if asset_file.is_file() and not asset_file.is_symlink():
                asset_file.unlink()
        if not any(assets_dir.iterdir()):
            assets_dir.rmdir()

    # Remove scripts/pact-hook.py (+ any runtime bytecode cache)
    scripts_dir = destination / "scripts"
    if scripts_dir.is_dir() and not scripts_dir.is_symlink():
        shim = scripts_dir / "pact-hook.py"
        if not shim.is_symlink():
            if shim.is_file():
                shim.unlink()
            _unlink_bytecode_for_py(shim)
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
        if has_agent_names_field:
            for safe_name in owned_agents:
                agent_file = agents_dir / f"{safe_name}.md"
                if agent_file.is_file() and not agent_file.is_symlink():
                    agent_file.unlink()
        else:
            for agent_file in sorted(agents_dir.glob("*.md")):
                if agent_file.is_file() and not agent_file.is_symlink():
                    agent_file.unlink()
        if not any(agents_dir.iterdir()):
            agents_dir.rmdir()

    # Remove bundled protocols/ and reference/ while preserving user-added files.
    protocols_dir = destination / "protocols"
    if owned_protocols and protocols_dir.is_dir() and not protocols_dir.is_symlink():
        _remove_owned_copied_tree(
            protocols_dir,
            owned_protocols,
            source_roots=source_roots,
            notes=notes,
        )
    reference_dir = destination / "reference"
    if owned_references and reference_dir.is_dir() and not reference_dir.is_symlink():
        _remove_owned_copied_tree(
            reference_dir,
            owned_references,
            source_roots=source_roots,
            notes=notes,
        )
    hooks_dir = destination / "hooks"
    if owned_hooks and hooks_dir.is_dir() and not hooks_dir.is_symlink():
        _remove_owned_copied_tree(
            hooks_dir,
            owned_hooks,
            source_roots=source_roots,
            notes=notes,
        )

    # MIN-04 & F-01: remove only installer-owned skills (copied + legacy links + wrapped + commands)
    # and preserve user-owned skills.
    skills_dir = destination / "skills"
    if skills_dir.is_dir() and not skills_dir.is_symlink():
        for entry in sorted(skills_dir.iterdir(), key=lambda p: p.name):
            if _is_owned_skill_link(entry, source_roots):
                entry.unlink()
        for safe_name in sorted(set(owned_copied_vendored)):
            _remove_owned_copied_tree(
                skills_dir / safe_name,
                owned_skill_files.get(safe_name, ()),
                source_roots=source_roots,
                notes=notes,
                allow_untracked_fallback=not has_owned_skill_files_field,
            )
        for safe_name in sorted(owned_wrapped_vendored):
            wrapped_dir = skills_dir / safe_name
            if _is_owned_wrapped_vendored_dir(
                wrapped_dir, safe_name, owned_wrapped_vendored, source_roots
            ):
                _remove_owned_wrapped_vendored_skill(wrapped_dir, source_roots, notes)
        for safe_name in owned_commands:
            _remove_owned_command_skill(
                skills_dir / safe_name,
                notes,
                remove_full_ref=(safe_name in owned_wrapped_commands),
            )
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
