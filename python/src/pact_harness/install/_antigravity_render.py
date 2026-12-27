"""Markdown, JSON, agent, skill-wrapper, and standalone hook-shim renderers for Antigravity install.

Location: python/src/pact_harness/install/_antigravity_render.py
Summary: Renders ``plugin.json``, ``hooks.json``, ``scripts/pact-hook.py`` (from
         standalone ``_antigravity_hook_shim.py``), ``mcp_config.json``,
         ``rules/AGENTS.md``, ``agents/*.md``, and 24 KB-bounded wrapped skills,
         along with CommonMark/GFM heading slugging and split-skill anchor
         retargeting.
Used by: pact_harness.install.antigravity.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
from pathlib import Path
from typing import Any, Callable, Collection, Mapping, Sequence

from .. import __version__
from ..adapters.antigravity_bridge import (
    DEFAULT_ENFORCE_GATES,
    DEFAULT_ROLES,
    HARNESS_FAILURE_RULE,
    INCOMPATIBLE_ENFORCE_GATES,
    MATRIX_GATE_IDS,
    MAX_STDIN_BYTES,
)
from ..paths import resolve_reject_eloop as _resolve_reject_eloop
from ..playbook.compile import split_frontmatter
from ..playbook.model import Command, Persona
from ._antigravity_fs import (
    AntigravityInstallError,
    LOGO_REL_PATH,
    PLUGIN_NAME,
    _SAFE_ENTRY_NAME_RE,
    _audit_wrapped_skill_target,
    _copy_skill_tree,
    _ensure_real_dir,
    _file_mode_or_default,
    _is_owned_skill_link,
    _is_real_dir_strict,
    _is_real_file_strict,
    _lstat_or_none,
    _prune_stale_tracked_files,
    _read_regular_file_bytes,
    _resolve_contained_asset,
    _safe_resolve_within,
    _stat_is_dir_strict,
    _validate_safe_entry_name,
    _vendored_skill_full_ref_name,
    _write_text_nofollow,
)


MAX_RULE_BYTES = 24000


MAX_SKILL_BODY_BYTES = 24000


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
    has_bundled_protocols: bool = True,
    state_root: str | Path | None = None,
) -> str:
    """Fallback Antigravity orchestrator notes when compiled platform_notes is empty (R69-Cold-N1, R70-Cold-N1, R82-Cold-N2, COLD-R92-S1)."""
    if include_skills:
        skill_map = (
            "Skill->/<skill> or read_file on skills/<skill>/SKILL.md "
            "(and references/full.md, or references/full-skill.md when a vendored skill already "
            "ships references/full.md, when split).\n"
        )
    elif has_bundled_protocols:
        skill_map = "Skill->omitted via --no-skills (read bundled protocols/ directly).\n"
    else:
        skill_map = "Skill->omitted via --no-skills (re-run without --no-skills).\n"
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
    pinned_state_str = str(state_root) if state_root is not None else ""
    cli_helper_line = (
        "- Prefix direct python3 helper CLI calls (pact_harvest.py, session_journal.py, pact-memory) "
        f"with CLAUDE_CONFIG_DIR={shlex.quote(pinned_state_str)} (pinned stateRoot).\n"
        if pinned_state_str
        else "- Prefix direct python3 helper CLI calls (pact_harvest.py, session_journal.py, pact-memory) "
        'with CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}".\n'
    )
    coord_hint = (
        "(use the 11 MCP PACT Board tools or send_message)."
        if include_mcp
        else "(coordinate task state via send_message and session journals)."
    )
    return (
        "Platform notes (Antigravity — Tier T2):\n"
        "- Active Antigravity (agy 1.6.1) tool mapping: Bash->run_command (and manage_task with "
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
        f"{cli_helper_line}"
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


_SHIM_CHECKOUT_SENTINEL = "_CHECKOUT_SRC = None\n"


def _render_hook_shim(checkout_src: Path | None) -> str:
    """Render the pure-stdlib fail-closed executable ``scripts/pact-hook.py`` shim.

    Loads the standalone pure-stdlib template ``_antigravity_hook_shim.py``,
    verifies its checkout sentinel and constant parity with
    ``antigravity_bridge``, and embeds ``checkout_src`` when provided.
    """
    shim_template_path = Path(__file__).with_name("_antigravity_hook_shim.py")
    template = shim_template_path.read_text(encoding="utf-8")
    sentinel_count = template.count(_SHIM_CHECKOUT_SENTINEL)
    if sentinel_count != 1:
        raise AntigravityInstallError(
            f"{shim_template_path} must contain the checkout sentinel exactly once "
            f"(found {sentinel_count})"
        )
    expected_constants = (
        f"_DEFAULT_ENFORCE_GATES = {tuple(DEFAULT_ENFORCE_GATES)!r}\n",
        f"_MATRIX_GATE_IDS = {tuple(MATRIX_GATE_IDS)!r}\n",
        f"_HARNESS_FAILURE_RULE = {HARNESS_FAILURE_RULE!r}\n",
        f"_VALID_ROLES = {tuple(sorted(DEFAULT_ROLES))!r}\n",
        f"_MAX_STDIN_PEEK_BYTES = {MAX_STDIN_BYTES}\n",
    )
    for expected_line in expected_constants:
        if expected_line not in template:
            raise AntigravityInstallError(
                f"{shim_template_path} constant drift detected; missing {expected_line.strip()!r}"
            )
    if checkout_src is None:
        return template
    src_literal = repr(str(checkout_src))
    return template.replace(
        _SHIM_CHECKOUT_SENTINEL,
        f"_CHECKOUT_SRC = {src_literal}\n",
        1,
    )


def _render_mcp_config(
    interpreter: str,
    plugin_root: Path | None,
    *,
    scope: str = "global",
    checkout_src: Path | None = None,
    state_root: Path | None = None,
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
    if state_root is not None:
        env_map["PACT_HOME"] = str(state_root)
        env_map["CLAUDE_CONFIG_DIR"] = str(state_root)
    if scope == "global" and checkout_src is not None:
        env_map["PYTHONPATH"] = str(checkout_src)

    server: dict[str, Any] = {
        "command": interpreter,
        "args": args,
        "env": env_map,
    }
    return {"mcpServers": {"pact": server}}


def _compute_coverage_counts(
    plugin_root: Path,
) -> tuple[int, int, int, int, int, int, int]:
    """Derive live module-applicability, distinct runtime-reachable module, and registration-coverage counts for rules/AGENTS.md."""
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
    reachable_modules = len(
        {row.hook for row in report.rows if row.verdict == EMITTED}
    )
    return (
        run_modules,
        disabled_modules,
        total_modules,
        reachable_regs,
        unsupported_regs,
        total_regs,
        reachable_modules,
    )


def _inline_code_span(text: str) -> str:
    """Wrap ``text`` in a CommonMark inline code span safe against embedded backticks."""
    longest_run = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    fence = "`" * (longest_run + 1)
    needs_pad = (
        text.startswith("`")
        or text.endswith("`")
        or (text.startswith(" ") and text.endswith(" ") and text.strip() != "")
    )
    if needs_pad:
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def _render_rules_md(
    *,
    mode: str,
    enforce_gates: Sequence[str],
    gates: Mapping[str, str] | None = None,
    default_role: str,
    include_mcp: bool,
    coverage_counts: (
        tuple[int, int, int, int, int, int]
        | tuple[int, int, int, int, int, int, int]
    ),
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
    has_bundled_protocols: bool = True,
    state_root: str | Path | None = None,
) -> str:
    """Render plain Markdown ``rules/AGENTS.md`` (no YAML frontmatter, <= 24 KB)."""
    if len(coverage_counts) == 7:
        (
            run_modules,
            disabled_modules,
            total_modules,
            reachable_regs,
            unsupported_regs,
            total_regs,
            reachable_modules,
        ) = coverage_counts
    else:
        (
            run_modules,
            disabled_modules,
            total_modules,
            reachable_regs,
            unsupported_regs,
            total_regs,
        ) = coverage_counts
        reachable_modules = None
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
    pinned_state_str = str(state_root) if state_root is not None else ""
    board_path_span = (
        _inline_code_span(f"{pinned_state_str.rstrip('/')}/antigravity/board/")
        if pinned_state_str
        else "`PACT_HOME/antigravity/board/`"
    )
    mcp_line = (
        "- **MCP server**: enabled (`pact` in `mcp_config.json`, invoked via "
        "`call_mcp_tool` on `pact_pact`) exposing 19 tools: core (`pact_gate`, "
        "`pact_event`, `pact_status`, `pact_journal_*`, `pact_memory_*`) and the "
        "11 PACT Board tools (`pact_team_*`, `pact_member_*`, `pact_task_*`, "
        f"`pact_message_*`, backed by {board_path_span}).\n"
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
    reg_word = "registration" if total_regs == 1 else "registrations"
    if reachable_modules is not None:
        reachable_module_word = "module" if reachable_modules == 1 else "modules"
        coverage_clause = (
            f"  (static capability applicability: {run_modules} run / {disabled_modules} disable "
            f"across {total_modules} vendored hook {module_word}; "
            f"{reachable_modules} distinct runtime-reachable {reachable_module_word} across "
            f"{reachable_regs} of {total_regs} {reg_word}, "
            f"{unsupported_regs} declared unsupported).\n"
        )
    else:
        coverage_clause = (
            f"  (static capability applicability: {run_modules} run / {disabled_modules} disable "
            f"across {total_modules} vendored hook {module_word}; "
            f"{reachable_regs} of {total_regs} {reg_word} reachable, "
            f"{unsupported_regs} declared unsupported).\n"
        )
    if skills_enabled:
        bootstrap_step = (
            "2. Run `/pact-bootstrap` (or `/pact:pact-bootstrap`) as your first action to\n"
            "   claim the lead role for this conversation, initialize the session, spawn\n"
            "   `pact-secretary`, and surface any paused work.\n"
        )
        split_ref_clause = (
            "(and `references/full.md`, or `references/full-skill.md` when a vendored "
            "skill already ships `references/full.md`, when split for Antigravity's "
            "24,000-byte skill limit).\n"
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
                f"{split_ref_clause}"
            )
        elif "pact-bootstrap" in workflow_commands:
            skills_step = (
                "4. `/pact-bootstrap` (Step 2) is the only installed compiled PACT "
                f"workflow command; load any of the {total_skill_count} bundled "
                f"{skill_word} ({vendored_skill_count} copied vendored + {command_count} "
                f"compiled {command_word}) by calling `read_file` on "
                f"`skills/<name>/SKILL.md` {split_ref_clause}"
            )
        elif command_count == 0:
            skills_step = (
                "4. No compiled PACT workflow commands were installed; load any of the "
                f"{total_skill_count} bundled {skill_word} ({vendored_skill_count} copied "
                "vendored + 0 compiled commands) by calling `read_file` on "
                f"`skills/<name>/SKILL.md` {split_ref_clause}"
            )
        else:
            skills_step = (
                "4. Invoke installed compiled PACT workflows as slash commands or load "
                f"any of the {total_skill_count} bundled {skill_word} "
                f"({vendored_skill_count} copied vendored + {command_count} compiled "
                f"{command_word}) by calling `read_file` on `skills/<name>/SKILL.md` "
                f"{split_ref_clause}"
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
        "  `PACT_PLUGIN_ROOT=\"$(python3 -c 'from pact_harness.paths import resolve_plugin_root; p = resolve_plugin_root(); assert p; print(p)')\" && export PACT_PLUGIN_ROOT`.\n"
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
    bundled_parts: list[str] = []
    if has_bundled_protocols:
        bundled_parts.append("`protocols/`")
    if has_bundled_references:
        bundled_parts.append("`reference/`")
    if effective_has_bundled_hooks:
        bundled_parts.append("`hooks/` (`.py` support modules)")
    if not bundled_parts:
        bundled_artifacts_clause = ""
    elif len(bundled_parts) == 1:
        bundled_artifacts_clause = f", bundled {bundled_parts[0]}"
    elif len(bundled_parts) == 2:
        bundled_artifacts_clause = f", bundled {bundled_parts[0]} and {bundled_parts[1]}"
    else:
        bundled_artifacts_clause = (
            f", bundled {bundled_parts[0]}, {bundled_parts[1]}, and {bundled_parts[2]}"
        )
    cli_state_share_line = (
        "  helpers share state with PACT hooks and the MCP server.\n"
        if include_mcp
        else "  helpers share state with PACT hooks.\n"
    )
    if pinned_state_str:
        pinned_path_span = _inline_code_span(pinned_state_str)
        pinned_cmd_span = _inline_code_span(
            f"CLAUDE_CONFIG_DIR={shlex.quote(pinned_state_str)}"
        )
        cli_state_root_block = (
            f"- **Direct CLI state root**: this install pins `stateRoot` to {pinned_path_span}\n"
            "  in `pact-config.json`; when running `pact_harvest.py`, `session_journal.py`,\n"
            "  or `pact-memory` scripts via `run_command`, prefix the command with\n"
            f"  {pinned_cmd_span} so CLI\n"
            f"{cli_state_share_line}"
        )
    else:
        cli_state_root_block = (
            "- **Direct CLI state root**: when running `pact_harvest.py`,\n"
            "  `session_journal.py`, or `pact-memory` scripts via `run_command`, prefix\n"
            '  the command with `CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"` so CLI\n'
            f"{cli_state_share_line}"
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
        "| `Skill` | `/<skill>` slash command or `read_file` on `skills/<skill>/SKILL.md` "
        "(`references/full.md`, or `references/full-skill.md` when a vendored skill already "
        "ships `references/full.md`, when split) |\n"
        if skills_enabled
        else (
            "| `Skill` | omitted for this install (`--no-skills`); read bundled `protocols/` directly or re-run without `--no-skills` |\n"
            if has_bundled_protocols
            else "| `Skill` | omitted for this install (`--no-skills`); re-run without `--no-skills` |\n"
        )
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
        f"{skipped_skills_note}{bundled_artifacts_clause}, and 6 lifecycle hooks in `hooks.json`.\n"
        "- **Install path note**: `ANTIGRAVITY_CONFIG_DIR` is a PACT installer\n"
        "  destination override only — `agy` itself does not read it natively and\n"
        "  loads global plugins from `~/.gemini/config/plugins/` unless registered\n"
        "  in `~/.gemini/config/plugins.json`.\n"
        f"{cli_state_root_block}"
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
        "Translate them to Antigravity's active built-in tools (`agy 1.6.1`) as follows:\n"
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
        f"{coverage_clause}"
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
    has_bundled_protocols: bool = True,
    state_root: str | Path | None = None,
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
            include_mcp=include_mcp,
            include_skills=include_skills,
            has_bundled_protocols=has_bundled_protocols,
            state_root=state_root,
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
        "`PACT_PLUGIN_ROOT=\"$(python3 -c 'from pact_harness.paths import resolve_plugin_root; p = resolve_plugin_root(); assert p; print(p)')\" && export PACT_PLUGIN_ROOT`."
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


def _inline_portable_plugin_root_note() -> str:
    """Return the inline portable workspace note for unwrapped command skills."""
    return (
        "> **Portable workspace note**: Before running `${PACT_PLUGIN_ROOT}/...` "
        "commands in this skill via `run_command`, export `PACT_PLUGIN_ROOT` "
        "from the `SessionStart` `PACT plugin: ... (root: <path>)` line or "
        "`PACT_PLUGIN_ROOT=\"$(python3 -c 'from pact_harness.paths import resolve_plugin_root; p = resolve_plugin_root(); assert p; print(p)')\" && export PACT_PLUGIN_ROOT`."
    )


def _strip_inline_portable_plugin_root_note(body: str) -> str:
    """Strip a previously injected inline portable workspace note before wrapping (COLD-R91-N1)."""
    inline_note = _inline_portable_plugin_root_note()
    if inline_note not in body:
        return body
    cleaned = body.lstrip("\n")
    if cleaned.startswith(f"{inline_note}\n\n"):
        return cleaned[len(inline_note) + 2 :]
    if cleaned.startswith(f"{inline_note}\n"):
        return cleaned[len(inline_note) + 1 :]
    if cleaned == inline_note:
        return ""
    first_line, sep, rest = cleaned.partition("\n")
    if first_line.startswith("# ") and sep:
        rest_l = rest.lstrip("\n")
        if rest_l.startswith(f"{inline_note}\n\n"):
            return f"{first_line}\n\n{rest_l[len(inline_note) + 2 :]}"
        if rest_l.startswith(f"{inline_note}\n"):
            tail = rest_l[len(inline_note) + 1 :].lstrip("\n")
            return f"{first_line}\n\n{tail}" if tail else f"{first_line}\n"
        if rest_l == inline_note:
            return f"{first_line}\n"
    return body


_PLUGIN_ROOT_HOOKS_RE = re.compile(
    r"\{plugin_root\}/hooks(?:/(?!hooks\.json\b)|(?=['\"`\s)]|$))"
)


_PLUGIN_ROOT_CMD_RE = re.compile(r"\{plugin_root\}/commands/([A-Za-z0-9_-]+)\.md")


_RENDER_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def _installed_plugin_base(
    installed_plugin_dir: Path | None,
    *,
    portable_workspace: bool,
) -> str:
    """Return the installed plugin base path (portable repo-relative or resolved global path)."""
    if portable_workspace:
        return f".agents/plugins/{PLUGIN_NAME}"
    if installed_plugin_dir is not None:
        def _scrub_local(value: object) -> str:
            text = "".join(
                "\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch
                for ch in str(value)
            )
            return _RENDER_UNSAFE_PATH_CONTROL_RE.sub("", text)

        try:
            resolved_inst_dir = _resolve_reject_eloop(installed_plugin_dir)
        except (OSError, RuntimeError, ValueError) as exc:
            raise AntigravityInstallError(
                f"cannot resolve plugin directory {_scrub_local(installed_plugin_dir)}: "
                f"{_scrub_local(exc)}"
            ) from exc
        resolved_text = str(resolved_inst_dir)
        if _RENDER_UNSAFE_PATH_CONTROL_RE.search(resolved_text):
            raise AntigravityInstallError(
                "installed plugin directory must not contain NUL or control/bidi characters: "
                f"{_scrub_local(resolved_text)}"
            )
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in resolved_text):
            raise AntigravityInstallError(
                "installed plugin directory must not contain lone UTF-16 surrogate characters: "
                f"{_scrub_local(resolved_text)}"
            )
        if any(ch != " " and ch.isspace() for ch in resolved_text):
            raise AntigravityInstallError(
                "installed plugin directory must not contain non-ASCII-space whitespace: "
                f"{_scrub_local(resolved_text)!r}"
            )
        return resolved_text.rstrip("/")
    return ""


def _rewrite_plugin_root_hooks(text: str, *, hooks_base: str) -> str:
    """Rewrite ``{plugin_root}/hooks`` (excluding ``hooks/hooks.json``) to ``<hooks_base>/hooks`` (COLD-R91-S1)."""
    if "{plugin_root}/hooks" not in text or not hooks_base:
        return text

    def _replace(match: re.Match[str]) -> str:
        suffix = "/" if match.group(0).endswith("/") else ""
        return f"{hooks_base}/hooks{suffix}"

    return _PLUGIN_ROOT_HOOKS_RE.sub(_replace, text)


def _rewrite_plugin_root_commands(
    text: str,
    *,
    installed_base: str,
    root_str: str,
    portable_workspace: bool,
    include_skills: bool,
    command_stem_map: Mapping[str, str] | None,
) -> str:
    """Rewrite ``{plugin_root}/commands/<name>.md`` and concrete command refs in bundled docs/skills (COLD-R91-S1)."""
    if "{plugin_root}/commands/" not in text:
        return text
    rewritten = text
    if include_skills:
        skill_prefix = f"{installed_base}/skills" if installed_base else "skills"

        def _replace_cmd(match: re.Match[str]) -> str:
            stem_l = match.group(1).lower()
            if command_stem_map is not None:
                mapped = command_stem_map.get(stem_l)
                if mapped:
                    return f"{skill_prefix}/{mapped}/SKILL.md"
                return match.group(0)
            skill_name = stem_l if stem_l.startswith("pact-") else f"pact-{stem_l}"
            return f"{skill_prefix}/{skill_name}/SKILL.md"

        rewritten = _PLUGIN_ROOT_CMD_RE.sub(_replace_cmd, rewritten)
        rewritten = rewritten.replace(
            "{plugin_root}/commands/<name>.md",
            f"{skill_prefix}/pact-<name>/SKILL.md",
        )
    else:
        cmd_base = "${PACT_PLUGIN_ROOT}" if portable_workspace else root_str
        rewritten = _PLUGIN_ROOT_CMD_RE.sub(
            lambda match: f"{cmd_base}/commands/{match.group(1)}.md",
            rewritten,
        )
        rewritten = rewritten.replace(
            "{plugin_root}/commands/<name>.md",
            f"{cmd_base}/commands/<name>.md",
        )
    return rewritten


def _render_command_skill_md(
    command: Command,
    *,
    portable_plugin_root_note: bool = False,
) -> tuple[str, str | None]:
    """Render one compiled PACT command as ``(skill_md, full_ref_body_or_none)``.

    When ``portable_plugin_root_note`` is True (portable workspace command whose
    body still references unbundled ``${PACT_PLUGIN_ROOT}/...`` paths), an
    inline workspace export note is inserted right after the initial ``# ``
    heading (or right after the YAML frontmatter) BEFORE enforcing the
    ``MAX_SKILL_BODY_BYTES`` cap. If adding the note pushes a borderline skill
    over the cap, ``("", body)`` is returned so the caller wraps the skill into
    ``references/full.md`` with a wrapped ``Portable workspace note`` stub.
    """
    name = _validate_safe_entry_name(command.name, "command skill")
    description = command.description.strip() or f"PACT {name} command"
    body = command.body.lstrip("\n")
    if body and not body.endswith("\n"):
        body += "\n"
    rendered_body = body
    if portable_plugin_root_note:
        inline_note = _inline_portable_plugin_root_note()
        first_line, _sep, rest = body.partition("\n")
        if first_line.startswith("# "):
            tail = rest.lstrip("\n")
            rendered_body = (
                f"{first_line}\n\n{inline_note}\n\n{tail}"
                if tail
                else f"{first_line}\n\n{inline_note}\n"
            )
        elif body:
            rendered_body = f"{inline_note}\n\n{body}"
        else:
            rendered_body = f"{inline_note}\n"
    header = [
        "---",
        _yaml_field("name", name),
        _yaml_field("description", description),
        "---",
    ]
    rendered = "\n".join(header) + "\n\n" + rendered_body
    if len(rendered.encode("utf-8")) > MAX_SKILL_BODY_BYTES:
        return "", body
    return rendered, None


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
    """Apply Step 8 ``CLAUDE_SKILL_DIR``, ``{plugin_root}/hooks``, and command-link rewrites to a vendored skill Markdown file."""
    portable_ws = scope == "workspace"
    installed_base = _installed_plugin_base(destination, portable_workspace=portable_ws)
    rewritten = _rewrite_skill_dir_refs(
        text,
        skill_name=skill_name,
        destination=destination,
        scope=scope,
        resolved_plugin_root=resolved_plugin_root,
    )
    rewritten = _rewrite_plugin_root_hooks(rewritten, hooks_base=installed_base)
    rewritten = _rewrite_plugin_root_commands(
        rewritten,
        installed_base=installed_base,
        root_str=str(resolved_plugin_root).rstrip("/"),
        portable_workspace=portable_ws,
        include_skills=True,
        command_stem_map=command_stem_map,
    )
    return _rewrite_vendored_skill_command_links(
        rewritten,
        command_stem_map=command_stem_map,
        rel_depth=rel_depth,
    )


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
    when the command is installed, repo-root-relative workspace plugin paths
    (``.agents/plugins/pact`` and ``.agents/plugins/pact/...``) are preserved
    verbatim, and all other relative targets shift up one directory level
    (``../``). Pass ``include_inline_code=True`` for compiled command skills so
    inline-code Markdown links match initial depth-3 wrapping.
    """
    cmd_map = command_stem_map or {}
    ws_plugin_prefix = f".agents/plugins/{PLUGIN_NAME}"

    def _transform(path_part: str) -> str:
        clean = path_part[2:] if path_part.startswith("./") else path_part
        if clean == ws_plugin_prefix or clean.startswith(f"{ws_plugin_prefix}/"):
            return clean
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
    installed_plugin_dir: Path | None = None,
) -> None:
    """Rewrite ``../commands/``, ``{plugin_root}/hooks``, ``{plugin_root}/commands/`` (and under ``--no-skills``, ``../skills/``) refs in bundled ``protocols/`` and ``reference/``."""
    root_str = str(resolved_plugin_root).rstrip("/")
    installed_base = _installed_plugin_base(
        installed_plugin_dir if installed_plugin_dir is not None else root_dir.parent,
        portable_workspace=portable_workspace,
    )
    hooks_base = (
        installed_base
        if include_skills
        else ("${PACT_PLUGIN_ROOT}" if portable_workspace else root_str)
    )
    for rel in written_files:
        if not rel.endswith(".md"):
            continue
        file_path = root_dir / rel
        if not _is_real_file_strict(file_path, "bundled documentation file"):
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
        rewritten = _rewrite_plugin_root_hooks(rewritten, hooks_base=hooks_base)
        rewritten = _rewrite_plugin_root_commands(
            rewritten,
            installed_base=installed_base,
            root_str=root_str,
            portable_workspace=portable_workspace,
            include_skills=include_skills,
            command_stem_map=command_stem_map,
        )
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
        resolved_dest = _resolve_reject_eloop(destination)
    except (OSError, ValueError, RuntimeError):
        return
    skills_root = destination / "skills"
    if not _is_real_dir_strict(skills_root, "skills directory"):
        return
    resolved_skills_root = _safe_resolve_within(skills_root, resolved_dest, destination)
    if resolved_skills_root is None:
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
        if not _is_real_dir_strict(skill_dir, "split skill directory"):
            return
        stub_path = skill_dir / "SKILL.md"
        full_path = skill_dir / full_ref_rel
        if not _is_real_file_strict(
            stub_path, "split skill SKILL.md"
        ) or not _is_real_file_strict(full_path, "split skill full reference"):
            return
        resolved_stub = _safe_resolve_within(stub_path, resolved_dest, destination)
        resolved_full = _safe_resolve_within(full_path, resolved_dest, destination)
        if resolved_stub is None or resolved_full is None:
            return
        try:
            stub_text = stub_path.read_text(encoding="utf-8")
            raw_full_bytes = full_path.read_bytes()
            full_text = raw_full_bytes.decode("utf-8")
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
            len(raw_full_bytes),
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
        if not _is_real_file_strict(candidate, "markdown file"):
            return
        resolved_cand = _safe_resolve_within(candidate, resolved_dest, destination)
        if resolved_cand is None or resolved_cand in seen_md:
            return
        seen_md.add(resolved_cand)
        md_files.append(candidate)

    if owned_md_files is not None:
        for candidate in owned_md_files:
            _add_md_candidate(candidate)
    else:
        for subdir_name in ("agents", "protocols", "reference", "rules", "skills"):
            subdir = destination / subdir_name
            if not _is_real_dir_strict(subdir, f"{subdir_name} directory"):
                continue
            if _safe_resolve_within(subdir, resolved_dest, destination) is None:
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
            refs_st = _lstat_or_none(refs_dir, "vendored skill references directory", action="modify")
            if refs_st is not None and stat.S_ISLNK(refs_st.st_mode):
                if _is_owned_skill_link(refs_dir, previous_source_roots):
                    refs_dir.unlink()
                else:
                    raise AntigravityInstallError(
                        f"{refs_dir} is a foreign symlink; refusing to overwrite"
                    )
            _ensure_real_dir(refs_dir)
            os.chmod(refs_dir, 0o755)
            full_dest = refs_dir / full_ref_name
            full_st = _lstat_or_none(full_dest, "vendored skill full reference", action="modify")
            if full_st is not None and stat.S_ISLNK(full_st.st_mode):
                if _is_owned_skill_link(full_dest, previous_source_roots):
                    full_dest.unlink()
                else:
                    raise AntigravityInstallError(
                        f"{full_dest} is a foreign symlink; refusing to overwrite"
                    )
        front, body = split_frontmatter(updated_text)
        if is_cmd:
            body = _strip_inline_portable_plugin_root_note(body)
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
            if not _is_real_file_strict(md_file, "markdown file"):
                continue
            resolved_cand = _safe_resolve_within(md_file, resolved_dest, destination)
            if resolved_cand is None:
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
                    resolved_target = _resolve_reject_eloop(_parent / path_part)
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
                        full_text = w_full_path.read_bytes().decode("utf-8")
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
                    if new_bytes != old_bytes and _is_real_file_strict(
                        stub_path, "split skill SKILL.md"
                    ):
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
    """Rewrite compiled vendored-tree links and ``{plugin_root}/...`` paths in installed agents/commands.

    Handles both resolved ``resolved_plugin_root`` paths (from ``compile_playbook``)
    and PACT v4.9.9's literal ``{plugin_root}/...`` path prefixes while leaving
    bare prose mentions of ``{plugin_root}`` (not followed by ``/``) untouched.
    When ``include_skills`` is True, executable skill script paths
    (``skills/<skill>/scripts/...``) and bundled ``hooks/**/*.py`` support paths
    (``hooks/`` excluding ``hooks/hooks.json``, plus standalone ``hooks`` dir
    refs when ``installed_base`` is known) are rewritten so CLI commands stay
    runnable from any project cwd (installed plugin path on global installs;
    portable ``.agents/plugins/pact/skills/...`` and
    ``.agents/plugins/pact/hooks/...`` on workspace installs) and command/skill
    doc links become plugin-relative. Truly unbundled ``{plugin_root}/...``
    paths (such as ``scripts/`` — plus ``hooks/`` when ``include_skills`` is
    False) rewrite to ``${PACT_PLUGIN_ROOT}/...`` on portable workspace installs
    and remain runtime ``{plugin_root}/...`` placeholders on global installs
    (avoiding machine-local checkout path leaks into installed ``agents/*.md``
    per F-07). When an installed base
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
    has_placeholder_path = "{plugin_root}/" in body
    if not has_root and not has_placeholder_path and link_depth <= 0:
        return body

    relativized_subdirs = (
        ("protocols", "reference", "skills", "agents")
        if include_skills
        else ("protocols", "reference", "agents")
    )
    rewritten = body
    if has_root or has_placeholder_path:
        installed_base = _installed_plugin_base(
            installed_plugin_dir, portable_workspace=portable_workspace
        )

        prefixes: list[str] = []
        if has_root:
            prefixes.append(root_str)
        if has_placeholder_path and "{plugin_root}" not in prefixes:
            prefixes.append("{plugin_root}")
        prefixes.sort(key=len, reverse=True)
        prefix_alt = "|".join(re.escape(prefix) for prefix in prefixes)

        if include_skills:
            script_re = re.compile(
                rf"(?:{prefix_alt})/skills/([A-Za-z0-9][A-Za-z0-9._-]*)/scripts/"
            )
            script_prefix = f"{installed_base}/skills" if installed_base else "skills"
            rewritten = script_re.sub(
                lambda match: f"{script_prefix}/{match.group(1)}/scripts/",
                rewritten,
            )

            if installed_base:
                hooks_re = re.compile(
                    rf"(?:{prefix_alt})/hooks(?:/(?!hooks\.json\b)|(?=['\"`\s)]|$))"
                )

                def _replace_hooks_ref(match: re.Match[str]) -> str:
                    suffix = "/" if match.group(0).endswith("/") else ""
                    return f"{installed_base}/hooks{suffix}"

                rewritten = hooks_re.sub(_replace_hooks_ref, rewritten)

            cmd_re = re.compile(rf"(?:{prefix_alt})/commands/([A-Za-z0-9_-]+)\.md")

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
            cmd_skill_prefix = f"{installed_base}/skills" if installed_base else "skills"
            cmd_placeholder_re = re.compile(rf"(?:{prefix_alt})/commands/<name>\.md")
            rewritten = cmd_placeholder_re.sub(
                lambda _match: f"{cmd_skill_prefix}/pact-<name>/SKILL.md",
                rewritten,
            )
        else:
            cmd_base = "${PACT_PLUGIN_ROOT}" if portable_workspace else root_str
            if cmd_base:
                cmd_noskills_re = re.compile(
                    rf"(?:{prefix_alt})/commands/([A-Za-z0-9_-]+|<name>)\.md"
                )
                rewritten = cmd_noskills_re.sub(
                    lambda match: f"{cmd_base}/commands/{match.group(1)}.md",
                    rewritten,
                )
        for subdir in relativized_subdirs:
            if has_root:
                rewritten = rewritten.replace(f"{root_str}/{subdir}/", f"{subdir}/")
            if has_placeholder_path:
                rewritten = rewritten.replace(f"{{plugin_root}}/{subdir}/", f"{subdir}/")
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
    if portable_workspace:
        if has_root:
            rewritten = rewritten.replace(f"{root_str}/", "${PACT_PLUGIN_ROOT}/")
            rewritten = rewritten.replace(root_str, "${PACT_PLUGIN_ROOT}")
        if has_placeholder_path:
            rewritten = rewritten.replace("{plugin_root}/", "${PACT_PLUGIN_ROOT}/")
    return rewritten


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
    refs_st = _lstat_or_none(refs_dir, "vendored skill references directory", action="modify")
    if refs_st is not None and stat.S_ISLNK(refs_st.st_mode):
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
    src_refs_st = _lstat_or_none(source_refs_dir, "vendored skill references directory")
    if src_refs_st is not None and stat.S_ISLNK(src_refs_st.st_mode):
        resolved_refs = _resolve_contained_asset(source_refs_dir, source_skill_dir)
        if _stat_is_dir_strict(resolved_refs, "vendored skill references directory"):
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
    elif src_refs_st is not None and stat.S_ISDIR(src_refs_st.st_mode):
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
    full_dest_st = _lstat_or_none(full_dest, "vendored skill full reference", action="modify")
    if full_dest_st is not None and stat.S_ISLNK(full_dest_st.st_mode):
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
