"""The Antigravity platform adapter.

Location: python/src/pact_harness/adapters/antigravity.py
Summary: Translates Antigravity hooks.json payloads into pact.event.v1 events
         and ABI-compliant vendored hook stdin frames without importing any
         other concrete adapter (dsh, claude_code, kimi_code, or portable).
Used by: adapters/antigravity_bridge.py, adapters/registry.py, runtime/warm.py
         (via registry), conformance/coverage.py, and unit/contract tests.

Antigravity's lifecycle hooks (hooks.json) expose six events:

  SessionStart   -> session.start
  PreInvocation  -> prompt.submit (only when invocationNum == 0 or omitted)
  PostInvocation -> delivery/drain hook (no EventV1; handled in bridge)
  PreToolUse     -> tool.pre, or agent.spawn.pre for invoke_subagent / swarm(add)
  PostToolUse    -> tool.fail on explicit error or non-zero run_command exit,
                    else tool.post (extracting run_command stdout from result)
  Stop           -> turn.stop

The capability set is strictly honest (deriving Tier.T2): Antigravity surfaces
pre/post tool observation and synchronous pre-tool veto/ask, plus turn-stop
continuation and context injection, but does not expose SessionEnd,
SubagentStart/Stop, TeammateIdle, TaskCompleted, PreCompact/PostCompact, or a
native task board. For PostToolUse, only run_command's verified result wire
format is parsed into tool.result/tool.error; other tools (including
ask_question) keep tool.result=None rather than guessing unverified formats.
"""

from __future__ import annotations

import datetime as _datetime
import errno
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..capabilities import Capability, CapabilitySet
from ..contract import (
    ACTOR_ROLES,
    ActorRef,
    Directive,
    EventV1,
    SessionRef,
    TeamRef,
    ToolRef,
)
from ..runtime.decode import scrub_surrogates
from ..runtime.env import HookEnv, build_hook_env
from ..runtime.manifest import MANIFEST_BY_KIND
from .base import AdapterContext, LegacyFrame

#: The agent_type string the vendored PACT hooks use to identify a team lead.
LEAD_AGENT_TYPE = "pact-orchestrator"

#: Accepted explicit lead agentType values.
LEAD_AGENT_TYPES: frozenset[str] = frozenset(
    {LEAD_AGENT_TYPE, f"PACT:{LEAD_AGENT_TYPE}", f"pact:{LEAD_AGENT_TYPE}"}
)

#: Teammate fallback agent_type per docs/architecture/abi.md §4.3 (byte-equal
#: with DshAdapter._agent_type_for and SpecOnlyAdapter._role_label). Live
#: spawned subagents receive their real TypeName from antigravity-roles.json.
TEAMMATE_FALLBACK_AGENT_TYPE = "pact-teammate"

#: Maximum target file size (bytes) read when building a cumulative multi-hunk
#: Edit simulation for pin_caps_gate / pin_staleness_gate.
_MAX_SIMULATION_FILE_BYTES = 256 * 1024

#: Payload fields copied into the synthesised legacy stdin frame, in ABI §4.6 order.
_PAYLOAD_FIELDS: tuple[str, ...] = (
    "source",
    "compact_summary",
    "last_assistant_message",
    "background_tasks",
    "session_crons",
    "stop_hook_active",
    "prompt",
    "subagent_type",
    "name",
    "description",
    "run_in_background",
)

_ID_ALLOWED = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
)

#: Every pact.event.v1 kind emitted by the Antigravity adapter and the
#: Antigravity hooks.json event that produces it.
EMITTED_EVENTS: tuple[dict[str, str], ...] = (
    {"kind": "session.start", "antigravity_hook": "SessionStart"},
    {"kind": "prompt.submit", "antigravity_hook": "PreInvocation"},
    {"kind": "tool.pre", "antigravity_hook": "PreToolUse"},
    {"kind": "agent.spawn.pre", "antigravity_hook": "PreToolUse"},
    {"kind": "tool.post", "antigravity_hook": "PostToolUse"},
    {"kind": "tool.fail", "antigravity_hook": "PostToolUse"},
    {"kind": "turn.stop", "antigravity_hook": "Stop"},
)

#: All 7 PACT manifest events that Antigravity hooks.json does not surface.
UNSUPPORTED_EVENTS: tuple[dict[str, str], ...] = (
    {
        "manifest": "SessionEnd",
        "capability": Capability.EVENT_SESSION_END.value,
        "reason": "Antigravity hooks.json does not expose a SessionEnd lifecycle event.",
        "warning": (
            "SessionEnd hooks (session_end.py) cannot run on Antigravity; "
            "no SessionEnd hook event exists."
        ),
    },
    {
        "manifest": "PreCompact",
        "capability": Capability.EVENT_COMPACT_PRE.value,
        "reason": (
            "Antigravity hooks.json does not expose a PreCompact event or a "
            "custom compaction instructions channel."
        ),
        "warning": (
            "PreCompact hooks (precompact_state_reminder.py) cannot run on Antigravity."
        ),
    },
    {
        "manifest": "PostCompact",
        "capability": Capability.EVENT_COMPACT_POST.value,
        "reason": "Antigravity hooks.json does not expose a PostCompact lifecycle event.",
        "warning": (
            "PostCompact hooks (postcompact_archive.py) cannot run on Antigravity."
        ),
    },
    {
        "manifest": "SubagentStart",
        "capability": Capability.EVENT_AGENT_START.value,
        "reason": "Antigravity hooks.json does not expose a SubagentStart lifecycle event.",
        "warning": (
            "SubagentStart hooks (peer_inject.py, roster_writer.py) cannot run on Antigravity."
        ),
    },
    {
        "manifest": "SubagentStop",
        "capability": Capability.EVENT_AGENT_STOP.value,
        "reason": "Antigravity hooks.json does not expose a SubagentStop lifecycle event.",
        "warning": (
            "SubagentStop hooks (validate_handoff.py) cannot run on Antigravity."
        ),
    },
    {
        "manifest": "TaskCompleted",
        "capability": Capability.EVENT_TASK_COMPLETED.value,
        "reason": "Antigravity has no native task board or TaskCompleted hook event.",
        "warning": (
            "TaskCompleted hooks (agent_handoff_emitter.py) cannot run on Antigravity."
        ),
    },
    {
        "manifest": "TeammateIdle",
        "capability": Capability.EVENT_AGENT_IDLE.value,
        "reason": "Antigravity hooks.json does not expose a TeammateIdle lifecycle event.",
        "warning": (
            "TeammateIdle hooks (teammate_idle.py) cannot run on Antigravity."
        ),
    },
)

#: Canonical PACT tool matchers on surfaced events that Antigravity has no
#: native equivalent for (no native task board).
UNSUPPORTED_TOOLS: tuple[dict[str, str], ...] = (
    {
        "tool": "TaskCreate",
        "capability": Capability.NATIVE_TASK_BOARD.value,
        "reason": "Antigravity has no native task board; no tool maps to TaskCreate.",
        "warning": (
            "TaskCreate matchers (task_lifecycle_gate.py) cannot fire on Antigravity; "
            "no native task board exists."
        ),
    },
    {
        "tool": "TaskUpdate",
        "capability": Capability.NATIVE_TASK_BOARD.value,
        "reason": "Antigravity has no native task board; no tool maps to TaskUpdate.",
        "warning": (
            "TaskUpdate matchers (handoff_ordering_gate.py, task_lifecycle_gate.py) "
            "cannot fire on Antigravity; no native task board exists."
        ),
    },
)

#: Exact 19 live built-in tools declared by agy 1.6.1 (verified via Probe E2 + generate_image).
LIVE_NATIVE_TOOLS: frozenset[str] = frozenset(
    {
        "run_command",
        "manage_task",
        "read_file",
        "write_file",
        "edit_file",
        "search_web",
        "invoke_subagent",
        "send_message",
        "ask_question",
        "define_subagent",
        "manage_subagents",
        "swarm",
        "run_workflow",
        "schedule",
        "update_steps",
        "call_mcp_tool",
        "list_resources",
        "read_resource",
        "generate_image",
    }
)

#: Unconditional Antigravity tool name -> canonical PACT tool name map.
#: Covers both active Antigravity names and legacy/extended names.
#: Note: ``manage_task`` maps conditionally to ``Bash`` (Action=="send_input")
#: or ``TaskStop`` (Action=="kill"), and ``swarm`` maps conditionally to
#: ``Agent`` (action=="add") or ``TaskStop`` (action=="kill"); see
#: :func:`canonicalize_tool`.
ANTIGRAVITY_TOOLS: dict[str, str] = {
    "run_command": "Bash",
    "send_command_input": "Bash",
    "read_file": "Read",
    "view_file": "Read",
    "write_file": "Write",
    "write_to_file": "Write",
    "edit_file": "Edit",
    "replace_file_content": "Edit",
    "multi_replace_file_content": "Edit",
    "find_by_name": "Glob",
    "list_dir": "Glob",
    "grep_search": "Grep",
    "search_web": "WebSearch",
    "google_search": "WebSearch",
    "read_url_content": "WebFetch",
    "invoke_subagent": "Agent",
    "send_message": "SendMessage",
    "ask_question": "AskUserQuestion",
    "lookup_skill": "Skill",
    "lookup_skills": "Skill",
}

#: Every canonical PACT tool name this adapter maps onto (strictly within CANONICAL_TOOLS).
CANONICAL_TOOL_NAMES: frozenset[str] = frozenset(ANTIGRAVITY_TOOLS.values()) | {"TaskStop"}

#: Verified agy 1.6.1 PostToolUse result format for run_command (Probe C),
#: tolerating truncation banners and negative signal exit codes (e.g. -1).
_RUN_COMMAND_RESULT_RE = re.compile(
    r"^(?:The tool's output was truncated[^\n]{0,400}\n(?:\n?Here is a preview[^\n]{0,200}\n)?\n?)?(?:Duration:[^\n]*\n)?"
    r"Command exited with code (-?\d+)\.(?:\n(?:\n?Command output:\n)?([\s\S]*))?$"
)

#: OS-level root symlinks (macOS /tmp, /var, /etc; Linux /var/run) skipped when
#: checking user ancestor symlinks outside the active workspace.
_OS_ROOT_SYMLINKS: frozenset[Path] = frozenset(
    {Path("/tmp"), Path("/var"), Path("/etc"), Path("/var/run")}
)


def sanitize_id(value: str, fallback: str = "unknown") -> str:
    """Force a platform identifier into the pact.event.v1 id alphabet (<=64 chars)."""
    text = "".join(character if character in _ID_ALLOWED else "_" for character in value)
    if not text:
        text = fallback
    if text[0] not in _ID_ALLOWED or not text[0].isalnum():
        text = "x" + text
    return text[:64]


def _extract_conversation_leaf(raw: str) -> str:
    """Return the final non-empty ``/``-delimited segment of a conversation ID."""
    if "/" not in raw:
        return raw.strip()
    segments = [segment.strip() for segment in raw.split("/") if segment.strip()]
    return segments[-1] if segments else ""


def sanitize_session_id(value: Any, fallback: str = "session") -> str:
    """Sanitise an Antigravity conversationId (extracting any hierarchical leaf) into <=64 chars."""
    raw = _string(value)
    if raw is None:
        return sanitize_id("", fallback=fallback)
    return sanitize_id(_extract_conversation_leaf(raw), fallback=fallback)


def root_conversation_id(frame: Mapping[str, Any]) -> str | None:
    """Return the sanitised ``rootConversationId`` when present in ``frame``, else None."""
    raw = _string(frame.get("rootConversationId"))
    return sanitize_session_id(raw) if raw is not None else None


def conversation_ids_differ(conv_id: Any, root_id: Any) -> bool:
    """True only when both IDs have non-empty leaves that differ."""
    raw_conv = _string(conv_id)
    raw_root = _string(root_id)
    conv_leaf = _extract_conversation_leaf(raw_conv) if raw_conv is not None else ""
    root_leaf = _extract_conversation_leaf(raw_root) if raw_root is not None else ""
    if not conv_leaf or not root_leaf:
        return False
    return conv_leaf != root_leaf


def is_child_conversation(frame: Mapping[str, Any]) -> bool:
    """True only when both ``conversationId`` and ``rootConversationId`` are non-empty and differ."""
    return conversation_ids_differ(frame.get("conversationId"), frame.get("rootConversationId"))


def _now() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat()


def _string(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _object(value: Any) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


def _arg_str(args: Mapping[str, Any], *keys: str) -> str | None:
    """Return the first string value present among ``keys`` (preserving empty string)."""
    for key in keys:
        value = args.get(key)
        if isinstance(value, str):
            return value
    return None


def canonicalize_tool(
    native_name: str, raw_args: Mapping[str, Any] | None = None
) -> str:
    """Map an Antigravity native tool name onto the canonical PACT vocabulary.

    Unmapped names pass through unchanged so gates treat them as unclassified
    rather than silently dropping them or emitting DECLARED_UPSTREAM_ONLY names.
    Conditional mappings:
      - ``manage_task``: ``Action``/``action == "send_input"`` -> ``"Bash"``;
        ``"kill"`` -> ``"TaskStop"``; otherwise ``"manage_task"``.
      - ``swarm``: ``action``/``Action == "add"`` -> ``"Agent"``;
        ``"kill"`` -> ``"TaskStop"``; otherwise ``"swarm"``.
    """
    if native_name == "manage_task":
        if isinstance(raw_args, Mapping):
            action = raw_args.get("Action")
            if action is None:
                action = raw_args.get("action")
            if action == "send_input":
                return "Bash"
            if action == "kill":
                return "TaskStop"
        return "manage_task"
    if native_name == "swarm":
        if isinstance(raw_args, Mapping):
            action = raw_args.get("action")
            if action is None:
                action = raw_args.get("Action")
            if action == "add":
                return "Agent"
            if action == "kill":
                return "TaskStop"
        return "swarm"
    return ANTIGRAVITY_TOOLS.get(native_name, native_name)


def _extract_subagent_specs(raw_args: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return the list of subagent spawn specs carried by an invoke_subagent call."""
    raw_list = raw_args.get("Subagents")
    if not isinstance(raw_list, list):
        raw_list = raw_args.get("subagents")
    if isinstance(raw_list, list) and raw_list:
        specs = [item for item in raw_list if isinstance(item, Mapping)]
        if specs:
            return specs
    return [raw_args]


#: Antigravity slash/skill names rewritten to PACT's canonical plugin-qualified
#: names so unmodified ``pin_marker_writer.py`` fires on Antigravity invocations
#: (including plugin-namespaced ``/pact:pact-*`` forms emitted by agy 1.6.1).
_PIN_SKILL_REWRITES: dict[str, str] = {
    "pact-pin-memory": "PACT:pin-memory",
    "pact-prune-memory": "PACT:prune-memory",
    "pact:pin-memory": "PACT:pin-memory",
    "pact:prune-memory": "PACT:prune-memory",
    "pact:pact-pin-memory": "PACT:pin-memory",
    "pact:pact-prune-memory": "PACT:prune-memory",
}
_PIN_SKILL_REWRITE_ORDER: tuple[tuple[str, str], ...] = tuple(
    sorted(_PIN_SKILL_REWRITES.items(), key=lambda item: len(item[0]), reverse=True)
)


def _normalize_newlines(text: str) -> str:
    """Normalize CRLF/CR line endings to LF to match Path.read_text() universal newlines."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _canonicalize_pin_prompt(prompt: str) -> str:
    """Rewrite leading /pact[-:]...{pin,prune}-memory commands to /PACT:{pin,prune}-memory."""
    stripped = prompt.lstrip()
    leading_ws = prompt[: len(prompt) - len(stripped)]
    lowered = stripped.lower()
    for native_cmd, canonical_cmd in _PIN_SKILL_REWRITE_ORDER:
        token = "/" + native_cmd
        if lowered.startswith(token):
            rest = stripped[len(token) :]
            if not rest or rest[0].isspace():
                return f"{leading_ws}/{canonical_cmd}{rest}"
    return prompt


def _canonicalize_pin_skill_name(skill_name: str) -> str:
    """Rewrite pact-{pin,prune}-memory skill names to PACT:{pin,prune}-memory."""
    cleaned = skill_name.strip()
    bare = cleaned[1:] if cleaned.startswith("/") else cleaned
    mapped = _PIN_SKILL_REWRITES.get(bare.lower())
    return mapped if mapped is not None else skill_name


def _is_claude_md_target(file_path: str | None) -> bool:
    """True when ``file_path`` targets a CLAUDE.md file (matching pin gate scope)."""
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    normalized = file_path.replace("\\", "/")
    return Path(normalized).name.casefold() == "claude.md"


def _strip_pact_namespace(value: str) -> str:
    """Strip one optional leading ``PACT:``/``pact:`` plugin namespace prefix."""
    return value[5:] if len(value) >= 5 and value[:5].lower() == "pact:" else value


def is_lead_agent_type(value: Any) -> bool:
    """True when ``value`` names the PACT lead agent (case/namespace-insensitive)."""
    if not isinstance(value, str):
        return False
    return _strip_pact_namespace(value.strip()).strip().lower() == LEAD_AGENT_TYPE


def _spawn_payload_from_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Extract canonical agent.spawn.pre payload fields from one subagent spec."""
    payload: dict[str, Any] = {}
    raw_subagent_type = (
        _string(spec.get("TypeName")) or _string(spec.get("subagent_type"))
        or _string(spec.get("type_name")) or _string(spec.get("agentType"))
        or _string(spec.get("agent_type"))
    )
    subagent_type = raw_subagent_type.strip() if raw_subagent_type is not None else None
    role = _string(spec.get("Role")) or _string(spec.get("role"))
    explicit_name = _string(spec.get("Name")) or _string(spec.get("name")) or _string(spec.get("agentName")) or _string(spec.get("agent_name"))
    name = explicit_name or role
    description = (
        _string(spec.get("Description"))
        or _string(spec.get("description"))
        or role
    )
    prompt = (
        _string(spec.get("Prompt"))
        or _string(spec.get("prompt"))
        or _string(spec.get("Instructions"))
        or _string(spec.get("instructions"))
        or _string(spec.get("Brief"))
        or _string(spec.get("brief"))
    )

    # Antigravity's invoke_subagent schema invites human job titles for Role
    # (e.g. "Session Secretary"), whereas bootstrap_gate/bootstrap_marker_writer
    # key on "secretary" for Role-only pact-secretary spawns; preserve explicit Name.
    is_sec = subagent_type is not None and _strip_pact_namespace(subagent_type).strip().lower() == "pact-secretary"
    if is_sec and explicit_name is None:
        name = "secretary"

    if subagent_type is not None:
        payload["subagent_type"] = subagent_type
    if name is not None:
        payload["name"] = name
    if description is not None:
        payload["description"] = description
    if prompt is not None:
        payload["prompt"] = prompt

    run_bg = spec.get("RunInBackground")
    if not isinstance(run_bg, bool):
        run_bg = spec.get("run_in_background")
    if isinstance(run_bg, bool):
        payload["run_in_background"] = run_bg
    return payload


def _extract_edit_hunks(
    native_name: str, raw_args: Mapping[str, Any]
) -> list[Mapping[str, Any]]:
    """Return multi-hunk edit specs for edit_file(Edits=...) or multi_replace_file_content."""
    if native_name == "edit_file":
        target = raw_args.get("Target")
        if isinstance(target, str) and target != "":
            return []
        edits = raw_args.get("Edits")
        if isinstance(edits, list) and edits:
            return [item for item in edits if isinstance(item, Mapping)]
        return []
    if native_name == "multi_replace_file_content":
        chunks = raw_args.get("ReplacementChunks")
        if isinstance(chunks, list) and chunks:
            return [item for item in chunks if isinstance(item, Mapping)]
        return []
    return []


def _apply_edit_hunk(
    native_name: str, args: dict[str, Any], hunk: Mapping[str, Any]
) -> None:
    """Populate canonical Edit fields on ``args`` from one edit hunk."""
    if native_name == "edit_file":
        if isinstance(hunk.get("Target"), str):
            args["old_string"] = _normalize_newlines(hunk["Target"])
        if isinstance(hunk.get("Replacement"), str):
            args["new_string"] = _normalize_newlines(hunk["Replacement"])
        args["replace_all"] = True
    elif native_name == "multi_replace_file_content":
        if isinstance(hunk.get("TargetContent"), str):
            args["old_string"] = _normalize_newlines(hunk["TargetContent"])
        if isinstance(hunk.get("ReplacementContent"), str):
            args["new_string"] = _normalize_newlines(hunk["ReplacementContent"])
        if isinstance(hunk.get("AllowMultiple"), bool):
            args["replace_all"] = hunk["AllowMultiple"]


def _safe_path_text(value: Path | str) -> str:
    """Return string form of ``value`` with lone UTF-16 surrogates replaced by ``U+FFFD``."""
    return scrub_surrogates(str(value))


def _read_regular_file_for_simulation(
    file_path: str,
    *,
    base_dir: str | None = None,
    extra_base_dirs: Sequence[str | None] = (),
    raise_on_symlink: bool = False,
    strict: bool = False,
) -> str | None:
    """Safely read a regular non-symlink file (<= 256 KiB) for CLAUDE.md simulation.

    When ``strict=True`` (Append & cumulative Edit simulation), returns ``None``
    ONLY when the target file does not exist (``ENOENT``), raising ``ValueError``
    on symlinks (leaf or ancestor), non-regular files (FIFOs/dirs), files
    exceeding ``_MAX_SIMULATION_FILE_BYTES``, unreadable files, or invalid UTF-8
    so enforced PreToolUse fails closed without a ``Path.exists()`` TOCTOU race.
    Non-``OSError`` ``BaseException``s (e.g. ``KeyboardInterrupt``) always close
    the descriptor and re-raise.
    """
    if not file_path or not file_path.strip():
        return None
    target = _prepare_simulation_target(
        file_path, base_dir=base_dir, extra_base_dirs=extra_base_dirs, raise_on_symlink=raise_on_symlink, strict=strict,
    )
    if target is None:
        return None
    safe_target = _safe_path_text(target)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(str(target), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            if raise_on_symlink or strict:
                raise ClaudeMdSimulationError(
                    f"refusing simulation on symlinked CLAUDE.md: {safe_target}"
                ) from exc
            return None
        if exc.errno == errno.ENOENT:
            return None
        if strict:
            raise ClaudeMdSimulationError(
                f"refusing simulation on unreadable/non-regular CLAUDE.md: {safe_target}: {scrub_surrogates(str(exc))}"
            ) from exc
        return None

    fd_owned = True
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            if strict:
                raise ClaudeMdSimulationError(
                    f"refusing simulation on non-regular CLAUDE.md: {safe_target}"
                )
            return None
        if st.st_size > _MAX_SIMULATION_FILE_BYTES:
            if strict:
                raise ClaudeMdSimulationError(
                    f"refusing simulation on CLAUDE.md exceeding "
                    f"{_MAX_SIMULATION_FILE_BYTES} bytes: {safe_target}"
                )
            return None
        fd_owned = False
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(_MAX_SIMULATION_FILE_BYTES + 1)
    except ValueError:
        raise
    except OSError as exc:
        if strict:
            raise ClaudeMdSimulationError(
                f"refusing simulation on unreadable CLAUDE.md: {safe_target}: {scrub_surrogates(str(exc))}"
            ) from exc
        return None
    finally:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass

    if len(raw) > _MAX_SIMULATION_FILE_BYTES:
        if strict:
            raise ClaudeMdSimulationError(
                f"refusing simulation on CLAUDE.md exceeding "
                f"{_MAX_SIMULATION_FILE_BYTES} bytes: {safe_target}"
            )
        return None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        if strict:
            raise ClaudeMdSimulationError(
                f"refusing simulation on invalid UTF-8 CLAUDE.md: {safe_target}"
            ) from exc
        return None
    # Match Path.read_text()'s universal newline normalization used by vendored
    # pin_caps_gate.py / pin_staleness_gate.py so CRLF CLAUDE.md files match.
    return _normalize_newlines(text)


def _positive_line_number(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return None


def _hunk_has_line_range(hunk: Mapping[str, Any]) -> bool:
    return hunk.get("StartLine") is not None or hunk.get("EndLine") is not None


def _find_non_overlapping_occurrences(
    haystack: str, needle: str
) -> list[tuple[int, int]]:
    """Return all non-overlapping ``(start, end)`` spans of ``needle`` in ``haystack``."""
    spans: list[tuple[int, int]] = []
    pos = 0
    step = len(needle)
    while True:
        idx = haystack.find(needle, pos)
        if idx == -1:
            break
        spans.append((idx, idx + step))
        pos = idx + step
    return spans


def _simulate_cumulative_edit(
    native_name: str,
    file_path: str | None,
    hunks: Sequence[Mapping[str, Any]],
    *,
    base_dir: str | None = None,
    extra_base_dirs: Sequence[str | None] = (),
) -> tuple[str, str] | None:
    """Apply multi-hunk or ranged edits in memory on CLAUDE.md targets.

    * ``edit_file(Edits=[...])`` matches every hunk's ``Target`` simultaneously
      against the pre-call file ``before`` (all non-overlapping occurrences),
      rejecting overlapping or unmatched edits just as Antigravity's ``edit_file``
      does.
    * ``multi_replace_file_content`` / ``replace_file_content`` resolve each
      chunk's exact pre-edit character span against the original ``before``
      content (scoped to 1-based inclusive ``StartLine``/``EndLine`` windows
      when provided, or the full file when unranged), reject unmatched,
      ambiguous (``AllowMultiple`` not ``True`` with >1 match), or genuinely
      overlapping matched spans (``a_start < b_end and b_start < a_end``), and
      apply all non-overlapping spans bottom-to-top so touching window
      boundaries and mixed unranged/ranged chunks simulate cumulatively (R7-S2).

    Scoped strictly to ``CLAUDE.md`` targets (matching ``pin_caps_gate`` /
    ``pin_staleness_gate``) so non-CLAUDE.md source files are never read from
    disk or serialized into hook stdin. Raises ``ValueError`` (``strict=True``,
    ``raise_on_symlink=True``) on symlinked, non-regular, >256 KiB, unreadable,
    or invalid-UTF-8 ``CLAUDE.md`` (fail-closed on enforced PreToolUse). Returns
    ``None`` for non-``CLAUDE.md``, missing, unmatched/overlapping, or unchanged.
    """
    if not _is_claude_md_target(file_path):
        return None
    before = _read_regular_file_for_simulation(
        str(file_path), base_dir=base_dir, extra_base_dirs=extra_base_dirs, raise_on_symlink=True, strict=True
    )
    if before is None:
        return None

    if native_name == "edit_file":
        spans: list[tuple[int, int, str]] = []
        for hunk in hunks:
            raw_target = hunk.get("Target")
            raw_replacement = hunk.get("Replacement")
            if not isinstance(raw_target, str) or not isinstance(raw_replacement, str):
                return None
            target = _normalize_newlines(raw_target)
            replacement = _normalize_newlines(raw_replacement)
            if not target:
                return None
            matches = _find_non_overlapping_occurrences(before, target)
            if not matches:
                return None
            for start, end in matches:
                spans.append((start, end, replacement))
        spans.sort(key=lambda item: (item[0], item[1]))
        for idx in range(1, len(spans)):
            if spans[idx][0] < spans[idx - 1][1] or (
                spans[idx][0] == spans[idx - 1][0]
                and spans[idx][1] == spans[idx - 1][1]
            ):
                return None
        current = before
        for start, end, replacement in reversed(spans):
            current = current[:start] + replacement + current[end:]
    elif native_name in ("multi_replace_file_content", "replace_file_content"):
        parts = before.split("\n")
        lines = [f"{p}\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
        line_offsets = [0]
        for line in lines:
            line_offsets.append(line_offsets[-1] + len(line))
        spans = []
        for hunk in hunks:
            raw_target = hunk.get("TargetContent")
            raw_replacement = hunk.get("ReplacementContent")
            if not isinstance(raw_target, str) or not isinstance(raw_replacement, str):
                return None
            target = _normalize_newlines(raw_target)
            replacement = _normalize_newlines(raw_replacement)
            if not target:
                return None
            raw_start, raw_end = hunk.get("StartLine"), hunk.get("EndLine")
            start_line = _positive_line_number(raw_start)
            end_line = _positive_line_number(raw_end)
            if (raw_start is not None and start_line is None) or (raw_end is not None and end_line is None):
                return None
            allow_multiple = hunk.get("AllowMultiple") is True
            if start_line is not None or end_line is not None:
                start_idx = (start_line - 1) if start_line is not None else 0
                end_idx = end_line if end_line is not None else len(lines)
                if start_idx < 0 or end_idx <= start_idx or start_idx >= len(lines):
                    return None
                window_start = line_offsets[start_idx]
                window_end = line_offsets[min(end_idx, len(lines))]
            else:
                window_start = 0
                window_end = len(before)

            window = before[window_start:window_end]
            matches = _find_non_overlapping_occurrences(window, target)
            if not matches:
                return None
            if not allow_multiple and len(matches) > 1:
                return None
            for match_start, match_end in matches:
                spans.append(
                    (window_start + match_start, window_start + match_end, replacement)
                )

        spans.sort(key=lambda item: (item[0], item[1]))
        for idx in range(1, len(spans)):
            prev_start, prev_end, _ = spans[idx - 1]
            cur_start, cur_end, _ = spans[idx]
            if cur_start < prev_end and prev_start < cur_end:
                return None
        current = before
        for start, end, replacement in reversed(spans):
            current = current[:start] + replacement + current[end:]
    else:
        return None

    if current == before:
        return None
    return before, current


def _has_symlink_ancestor(
    target: Path,
    base_dir: str | None,
    *,
    extra_base_dirs: Sequence[str | None] = (),
) -> bool:
    """True when any path component leading to ``target`` is a symlink.

    Allows mount-level symlinks at/above trusted roots (``base_dir``,
    ``extra_base_dirs``, or ``$HOME`` strictly for ``~/.claude/...``) matched
    top-down on canonical prefix with zero ``..`` segments; checks strictly below.
    """
    if ".." not in target.parts and target.is_absolute():
        ws_roots, raw_ws_roots = _trusted_roots((base_dir, *extra_base_dirs))
        home_root, raw_home = _home_roots()
        for anc in reversed(target.parents):
            if anc == Path(anc.anchor):
                continue
            try:
                anc_resolved = anc.resolve()
            except (OSError, RuntimeError):
                return True
            if anc_resolved in ws_roots:
                return _any_symlink_below(anc, target) or _has_untrusted_symlink_at_or_above(anc, raw_ws_roots)
            if home_root is not None and anc_resolved == home_root:
                rel = target.relative_to(anc)
                if len(rel.parts) >= 2 and rel.parts[0] == ".claude":
                    return _any_symlink_below(anc, target) or _has_untrusted_symlink_at_or_above(anc, (raw_home,) if raw_home else ())
    return _walk_strict_from_root(target)


def _apply_claude_md_append_simulation(
    raw_args: Mapping[str, Any],
    normalized_args: dict[str, Any],
    *,
    base_dir: str | None = None,
    extra_base_dirs: Sequence[str | None] = (),
) -> None:
    """For PreToolUse write_file(..., Append=True) on CLAUDE.md, synthesize post-append content.

    Opens the target directly via ``O_NOFOLLOW | O_NONBLOCK`` (no ``exists()``
    TOCTOU) and raises ``ValueError`` if ``CLAUDE.md`` (or any ancestor, inside
    or outside workspace) is a symlink, non-regular file (FIFO/dir), exceeds
    256 KiB, is unreadable, or contains invalid UTF-8 so enforced PreToolUse
    fails closed instead of passing an unsimulated tail chunk past
    ``pin_caps_gate`` / ``pin_staleness_gate``.
    """
    if raw_args.get("Append") is not True:
        return
    file_path = normalized_args.get("file_path")
    raw_content = normalized_args.get("content")
    if not isinstance(file_path, str) or not isinstance(raw_content, str):
        return
    if not _is_claude_md_target(file_path):
        return

    appended = _normalize_newlines(raw_content)
    before = _read_regular_file_for_simulation(
        file_path,
        base_dir=base_dir,
        extra_base_dirs=extra_base_dirs,
        raise_on_symlink=True,
        strict=True,
    )
    if before is None:
        # Target CLAUDE.md does not exist yet (ENOENT).
        normalized_args["content"] = appended
        return
    normalized_args["content"] = before + appended


def _post_tool_outcome(
    frame: Mapping[str, Any], *, native_name: str = ""
) -> tuple[str, Mapping[str, Any] | None, Mapping[str, Any] | None]:
    """Classify a PostToolUse frame into ``(kind, tool_result, tool_error)``.

    Probe C (``run_command``): parses ``Command exited with code N.`` in ``result``;
    unmatched/backgrounded results and other tools keep ``tool_result=None`` (R13-S2).
    """
    raw_error = frame.get("error")
    error_text = _string(raw_error)
    if error_text is not None:
        return "tool.fail", None, {"message": error_text}
    if isinstance(raw_error, Mapping) and raw_error:
        return "tool.fail", None, dict(raw_error)

    raw_result = frame.get("result")
    if native_name == "run_command" and isinstance(raw_result, str) and raw_result != "":
        norm_raw = _normalize_newlines(raw_result)
        match = _RUN_COMMAND_RESULT_RE.match(norm_raw)
        if match is not None:
            exit_code = int(match.group(1))
            body = match.group(2) if match.group(2) is not None else ""
            if exit_code != 0:
                message = body if body.strip() else norm_raw
                return "tool.fail", None, {"message": message, "exit_code": exit_code}
            return "tool.post", {"stdout": body, "interrupted": False}, None

    return "tool.post", None, None


def normalize_tool_arguments(
    native_name: str,
    raw_args: Mapping[str, Any] | None,
    canonical: str | None = None,
) -> dict[str, Any]:
    """Produce canonical PACT tool_input keys while preserving native keys.

    Always returns a fresh dictionary without mutating the caller's mapping.
    """
    args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, Mapping) else {}
    resolved = canonical if canonical is not None else canonicalize_tool(native_name, args)

    if native_name == "run_command":
        cmd = _arg_str(args, "CommandLine", "commandLine")
        if cmd is not None:
            args["command"] = cmd
        if isinstance(args.get("IsDaemon"), bool):
            args["run_in_background"] = args["IsDaemon"]
    elif native_name == "send_command_input":
        cmd = _arg_str(args, "Input", "input")
        if cmd is not None:
            args["command"] = cmd
    elif native_name == "manage_task" and resolved == "Bash":
        cmd = _arg_str(args, "Input", "input")
        if cmd is not None:
            args["command"] = cmd
    elif native_name == "manage_task" and resolved == "TaskStop":
        task_id = _arg_str(args, "TaskId", "task_id")
        if task_id is not None:
            args["task_id"] = task_id
    elif native_name == "swarm" and resolved == "Agent":
        args.update(_spawn_payload_from_spec(args))
    elif native_name == "swarm" and resolved == "TaskStop":
        task_id = _arg_str(args, "task_id", "TaskId", "name", "Name", "id", "Id")
        if task_id is not None:
            args["task_id"] = task_id
    elif native_name == "read_file":
        if isinstance(args.get("Path"), str):
            args["file_path"] = args["Path"]
    elif native_name == "view_file":
        if isinstance(args.get("AbsolutePath"), str):
            args["file_path"] = args["AbsolutePath"]
    elif native_name == "write_file":
        if isinstance(args.get("Path"), str):
            args["file_path"] = args["Path"]
        if isinstance(args.get("Content"), str):
            args["content"] = args["Content"]
    elif native_name == "write_to_file":
        if isinstance(args.get("TargetFile"), str):
            args["file_path"] = args["TargetFile"]
        if isinstance(args.get("CodeContent"), str):
            args["content"] = args["CodeContent"]
    elif native_name == "edit_file":
        if isinstance(args.get("Path"), str):
            args["file_path"] = args["Path"]
        # Antigravity's edit_file replaces every occurrence of Target in the file.
        args["replace_all"] = True
        hunks = _extract_edit_hunks("edit_file", args)
        if hunks:
            _apply_edit_hunk("edit_file", args, hunks[0])
        else:
            if isinstance(args.get("Target"), str):
                args["old_string"] = _normalize_newlines(args["Target"])
            if isinstance(args.get("Replacement"), str):
                args["new_string"] = _normalize_newlines(args["Replacement"])
    elif native_name == "replace_file_content":
        if isinstance(args.get("TargetFile"), str):
            args["file_path"] = args["TargetFile"]
        if isinstance(args.get("TargetContent"), str):
            args["old_string"] = _normalize_newlines(args["TargetContent"])
        if isinstance(args.get("ReplacementContent"), str):
            args["new_string"] = _normalize_newlines(args["ReplacementContent"])
        if isinstance(args.get("AllowMultiple"), bool):
            args["replace_all"] = args["AllowMultiple"]
    elif native_name == "multi_replace_file_content":
        if isinstance(args.get("TargetFile"), str):
            args["file_path"] = args["TargetFile"]
        hunks = _extract_edit_hunks("multi_replace_file_content", args)
        if hunks:
            _apply_edit_hunk("multi_replace_file_content", args, hunks[0])
    elif native_name == "find_by_name":
        if isinstance(args.get("Pattern"), str):
            args["pattern"] = args["Pattern"]
        if isinstance(args.get("SearchDirectory"), str):
            args["path"] = args["SearchDirectory"]
    elif native_name == "list_dir":
        if isinstance(args.get("DirectoryPath"), str):
            args["path"] = args["DirectoryPath"]
    elif native_name == "grep_search":
        if isinstance(args.get("Query"), str):
            args["pattern"] = args["Query"]
        if isinstance(args.get("SearchPath"), str):
            args["path"] = args["SearchPath"]
    elif native_name == "search_web":
        if isinstance(args.get("query"), str):
            args["query"] = args["query"]
        elif isinstance(args.get("Query"), str):
            args["query"] = args["Query"]
    elif native_name == "google_search":
        queries = args.get("queries")
        if isinstance(queries, list):
            parts = [item.strip() for item in queries if isinstance(item, str) and item.strip()]
            if parts:
                args["query"] = " ".join(parts)
        elif isinstance(queries, str) and queries.strip():
            args["query"] = queries
    elif native_name == "read_url_content":
        if isinstance(args.get("Url"), str):
            args["url"] = args["Url"]
    elif native_name == "invoke_subagent":
        specs = _extract_subagent_specs(args)
        if specs:
            args.update(_spawn_payload_from_spec(specs[0]))
    elif native_name == "send_message":
        if isinstance(args.get("Recipient"), str):
            args["to"] = args["Recipient"]
            args["recipient"] = args["Recipient"]
        if isinstance(args.get("Message"), str):
            args["message"] = args["Message"]
    elif native_name == "ask_question":
        if "questions" not in args and "Questions" in args:
            args["questions"] = args["Questions"]
    elif native_name == "lookup_skill":
        for key in ("skill_name", "name", "skill"):
            raw_skill = args.get(key)
            if isinstance(raw_skill, str) and raw_skill.strip():
                args["skill"] = _canonicalize_pin_skill_name(raw_skill)
                break
    elif native_name == "lookup_skills":
        skill_names = args.get("skill_names")
        if isinstance(skill_names, list):
            non_empty = [
                entry for entry in skill_names if isinstance(entry, str) and entry.strip()
            ]
            if non_empty:
                pin_match = next(
                    (
                        _canonicalize_pin_skill_name(entry)
                        for entry in non_empty
                        if _canonicalize_pin_skill_name(entry)
                        in _PIN_SKILL_REWRITES.values()
                    ),
                    None,
                )
                args["skill"] = pin_match or _canonicalize_pin_skill_name(non_empty[0])
        elif isinstance(skill_names, str) and skill_names.strip():
            args["skill"] = _canonicalize_pin_skill_name(skill_names)

    return args


def _session_from_frame(frame: Mapping[str, Any]) -> SessionRef:
    """Build SessionRef, resolving relative/tilde cwd against workspacePaths."""
    raw_ws = frame.get("workspacePaths")
    cwd, project_dir = _resolve_frame_session_paths(frame.get("cwd"), raw_ws)
    transcript_path = _string(frame.get("transcriptPath"))
    return SessionRef(
        id=sanitize_session_id(frame.get("conversationId")),
        cwd=cwd,
        project_dir=project_dir,
        transcript_path=transcript_path,
    )


def _session_with_run_command_cwd(
    session: SessionRef, native_name: str, raw_args: Mapping[str, Any], *, strict: bool = False
) -> SessionRef:
    """Propagate validated/resolved run_command Cwd into session.cwd (R59-B1/B2/B3)."""
    if native_name != "run_command":
        return session
    resolved_cwd = _resolve_run_command_cwd(raw_args, session, strict=strict)
    if resolved_cwd is None:
        return session
    return SessionRef(
        id=session.id,
        cwd=resolved_cwd,
        project_dir=session.project_dir,
        transcript_path=session.transcript_path,
    )


def _actor_from_frame(frame: Mapping[str, Any], *, default_role: str) -> ActorRef:
    if default_role not in ACTOR_ROLES:
        raise ValueError(f"invalid default_role: {default_role!r}")

    parent_conv_raw = _string(frame.get("parentConversationId"))
    parent_conv = parent_conv_raw.strip() if parent_conv_raw is not None else None
    is_child_by_root = is_child_conversation(frame)
    agent_type_raw = _string(frame.get("agentType"))
    agent_type = agent_type_raw.strip() if agent_type_raw is not None else None
    explicit_role_raw = _string(frame.get("role"))
    explicit_role = explicit_role_raw.strip() if explicit_role_raw is not None else None
    agent_name_raw = _string(frame.get("agentName"))
    agent_name = agent_name_raw.strip() if agent_name_raw is not None else None
    raw_agent_id = _string(frame.get("agentId"))
    actor_id = sanitize_id(raw_agent_id.strip()) if raw_agent_id else None

    if parent_conv is not None or is_child_by_root or explicit_role == "teammate":
        role = "teammate"
        resolved_type = None if _is_lead_impersonating_actor_value(agent_type) else agent_type
    elif explicit_role == "unknown":
        role = "unknown"
        resolved_type = None if _is_lead_impersonating_actor_value(agent_type) else agent_type
    elif is_lead_agent_type(agent_type):
        role = "lead"
        resolved_type = LEAD_AGENT_TYPE
    elif explicit_role == "lead":
        role = "lead"
        resolved_type = agent_type if agent_type is not None else LEAD_AGENT_TYPE
    elif agent_type is not None:
        role = "teammate"
        resolved_type = None if _is_lead_impersonating_actor_value(agent_type) else agent_type
    else:
        role = default_role
        resolved_type = LEAD_AGENT_TYPE if default_role == "lead" else None
    resolved_name = None if (role != "lead" and _is_lead_impersonating_actor_value(agent_name)) else agent_name
    return ActorRef(
        role=role,
        name=resolved_name,
        id=actor_id,
        type=resolved_type,
    )


def _team_from_frame(frame: Mapping[str, Any]) -> TeamRef | None:
    name = _string(frame.get("teamName")) or _string(frame.get("team_name"))
    return TeamRef(name=name) if name is not None else None


def _agent_type_for(event: EventV1) -> str | None:
    """Map the harness role onto the agent_type string per docs/architecture/abi.md §4.3."""
    if event.actor.role == "lead":
        return LEAD_AGENT_TYPE
    if event.actor.role == "teammate":
        raw_type, raw_name = event.actor.type, event.actor.name
        safe_type = raw_type if raw_type and not _is_lead_impersonating_actor_value(raw_type) else None
        safe_name = raw_name if raw_name and not _is_lead_impersonating_actor_value(raw_name) else None
        return safe_type or safe_name or TEAMMATE_FALLBACK_AGENT_TYPE
    return None


def _is_event_v1_dict(frame: Mapping[str, Any]) -> bool:
    if "hookEventName" in frame:
        return False
    return "v" in frame and "kind" in frame and "adapter" in frame


def _event_id(
    session_id: str,
    kind: str,
    frame: Mapping[str, Any],
    *,
    spec_index: int | None = None,
    spec: Mapping[str, Any] | None = None,
) -> str:
    tool_call = _object(frame.get("toolCall")) or {}
    is_tool_event = kind in ("tool.pre", "tool.post", "tool.fail", "agent.spawn.pre")
    if is_tool_event:
        has_deterministic_id = (
            _string(tool_call.get("id")) is not None
            or _string(frame.get("event_id")) is not None
        )
    else:
        has_deterministic_id = (
            _string(tool_call.get("id")) is not None
            or _string(frame.get("event_id")) is not None
            or _string(frame.get("timestamp")) is not None
        )
    seed: list[Any] = [
        session_id,
        kind,
        frame.get("hookEventName"),
        frame.get("conversationId"),
        frame.get("rootConversationId"),
        frame.get("stepIdx"),
        frame.get("initialNumSteps"),
        frame.get("invocationNum"),
        frame.get("executionNum"),
        frame.get("lastUserInput"),
        frame.get("terminationReason"),
        frame.get("event_id"),
        frame.get("timestamp"),
        tool_call.get("id"),
        tool_call.get("name"),
        tool_call.get("args"),
        spec_index,
        spec,
    ]
    if not has_deterministic_id:
        # Multi-turn PreInvocation/Stop frames and un-ID'd tool calls repeat
        # counters like invocationNum=0 / executionNum=0 across separate hook
        # subprocesses; fallback entropy guarantees collision-free EventV1 ids
        # while frames carrying toolCall.id / event_id / timestamp stay deterministic.
        seed.append(uuid.uuid4().hex[:12])
    digest = hashlib.sha256(
        json.dumps(seed, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]
    return "evt_" + digest


class AntigravityAdapter:
    """Translate Antigravity hook payloads into pact.event.v1 and vendored hook frames."""

    id = "antigravity"
    tool_catalog = "docs/conformance/antigravity-tool-catalog.json"
    claim_matrix = "docs/conformance/antigravity-claim-matrix.json"

    capabilities = CapabilitySet(
        frozenset(
            {
                # Events
                Capability.EVENT_SESSION_START,
                Capability.EVENT_PROMPT_SUBMIT,
                Capability.EVENT_TOOL_PRE,
                Capability.EVENT_TOOL_POST,
                Capability.EVENT_TOOL_FAIL,
                Capability.EVENT_AGENT_SPAWN_PRE,
                Capability.EVENT_TURN_STOP,
                # Control
                Capability.CONTROL_TOOL_VETO,
                Capability.CONTROL_TOOL_ASK,
                Capability.CONTROL_TURN_BLOCK,
                # Delivery
                Capability.UI_CONTEXT_INJECT,
                Capability.UI_NOTIFY,
                # Native (NATIVE_TRANSCRIPT and NATIVE_INSTRUCTION_FILE are
                # intentionally omitted: Antigravity uses its own transcript
                # schema rather than Claude Code's JSONL format and loads
                # rules/AGENTS.md / GEMINI.md rather than .claude/CLAUDE.md)
                Capability.NATIVE_MESSAGING,
                Capability.NATIVE_SKILLS,
                Capability.NATIVE_COMMANDS,
                Capability.NATIVE_SUBAGENTS_NAMED,
            }
        )
    )

    def normalize(
        self,
        native: Mapping[str, Any],
        *,
        default_role: str = "unknown",
        simulate_claude_md: bool = True,
    ) -> EventV1:
        """Turn one Antigravity hook stdin payload (or pact.event.v1 dict) into EventV1."""
        frame = dict(native)
        if _is_event_v1_dict(frame):
            return EventV1.from_dict(frame)

        hook_event_raw = _string(frame.get("hookEventName"))
        if hook_event_raw is None:
            raise ValueError("missing Antigravity hookEventName")
        hook_event = hook_event_raw.strip()

        session = _session_from_frame(frame)
        actor = _actor_from_frame(frame, default_role=default_role)
        team = _team_from_frame(frame)

        if hook_event == "SessionStart":
            payload: dict[str, Any] = {"source": _string(frame.get("source")) or "startup"}
            return EventV1(
                id=_event_id(session.id, "session.start", frame),
                kind="session.start",
                at=_now(),
                adapter=self.id,
                session=session,
                actor=actor,
                team=team,
                payload=payload,
                raw=frame,
            )

        if hook_event == "PreInvocation":
            inv_num = frame.get("invocationNum")
            if inv_num is not None:
                if isinstance(inv_num, bool) or not isinstance(inv_num, int):
                    raise ValueError(f"invalid Antigravity invocationNum: {inv_num!r}")
                if inv_num < 0:
                    raise ValueError(f"invalid Antigravity invocationNum: {inv_num!r}")
                if inv_num > 0:
                    raise ValueError(
                        f"PreInvocation with invocationNum={inv_num} is a follow-up "
                        "model call, not a new prompt.submit"
                    )
            payload = {}
            last_input = _string(frame.get("lastUserInput"))
            if last_input is not None:
                payload["prompt"] = _canonicalize_pin_prompt(last_input)
            return EventV1(
                id=_event_id(session.id, "prompt.submit", frame),
                kind="prompt.submit",
                at=_now(),
                adapter=self.id,
                session=session,
                actor=actor,
                team=team,
                payload=payload,
                raw=frame,
            )

        if hook_event == "PostInvocation":
            raise ValueError(
                "PostInvocation is a delivery hook and does not emit an EventV1"
            )

        if hook_event == "PreToolUse":
            tool_call = _object(frame.get("toolCall"))
            if tool_call is None:
                raise ValueError("PreToolUse payload requires toolCall object")
            native_name = _string(tool_call.get("name"))
            if native_name is None:
                raise ValueError("PreToolUse payload requires toolCall.name")
            raw_args = _object(tool_call.get("args")) or {}
            canonical = canonicalize_tool(native_name, raw_args)

            if canonical == "Agent":
                specs = _extract_subagent_specs(raw_args)
                first_spec = specs[0]
                return EventV1(
                    id=_event_id(
                        session.id,
                        "agent.spawn.pre",
                        frame,
                        spec_index=0,
                        spec=first_spec,
                    ),
                    kind="agent.spawn.pre",
                    at=_now(),
                    adapter=self.id,
                    session=session,
                    actor=actor,
                    team=team,
                    payload=_spawn_payload_from_spec(first_spec),
                    raw=frame,
                )

            if native_name == "run_command":
                has_upper_cwd = (
                    "Cwd" in raw_args
                    and raw_args["Cwd"] is not None
                    and raw_args["Cwd"] != ""
                )
                has_lower_cwd = (
                    "cwd" in raw_args
                    and raw_args["cwd"] is not None
                    and raw_args["cwd"] != ""
                )
                explicit_cwd = (
                    raw_args["Cwd"]
                    if has_upper_cwd
                    else (raw_args["cwd"] if has_lower_cwd else None)
                )
                has_self_contained_cwd = isinstance(explicit_cwd, str) and (
                    explicit_cwd.startswith("~")
                    or os.path.isabs(explicit_cwd)
                    or Path(explicit_cwd).is_absolute()
                )
                if not has_self_contained_cwd:
                    _assert_safe_frame_session_paths(
                        frame,
                        error_cls=RunCommandCwdError,
                        context_label="run_command",
                    )

            session = _session_with_run_command_cwd(
                session, native_name, raw_args, strict=True
            )

            call_id = (
                sanitize_id(tool_call["id"]) if _string(tool_call.get("id")) else None
            )
            normalized_args = normalize_tool_arguments(native_name, raw_args, canonical)
            if canonical == "Write" and simulate_claude_md:
                _assert_safe_claude_md_frame_cwd(
                    frame, normalized_args.get("file_path")
                )
                _apply_claude_md_append_simulation(
                    raw_args,
                    normalized_args,
                    base_dir=session.cwd,
                    extra_base_dirs=(session.project_dir,),
                )
            elif canonical == "Edit" and simulate_claude_md:
                _assert_safe_claude_md_frame_cwd(
                    frame, normalized_args.get("file_path")
                )
                cumulative_args, _sim_hunks = self._simulate_claude_md_edit_args(
                    native_name,
                    raw_args,
                    base_dir=session.cwd,
                    extra_base_dirs=(session.project_dir,),
                )
                if cumulative_args is not None:
                    normalized_args = cumulative_args
            return EventV1(
                id=_event_id(session.id, "tool.pre", frame),
                kind="tool.pre",
                at=_now(),
                adapter=self.id,
                session=session,
                actor=actor,
                team=team,
                tool=ToolRef(
                    canonical=canonical,
                    native=native_name,
                    input=normalized_args,
                    call_id=call_id,
                ),
                raw=frame,
            )

        if hook_event == "PostToolUse":
            tool_call = _object(frame.get("toolCall"))
            if tool_call is None:
                raise ValueError("PostToolUse payload requires toolCall object")
            native_name = _string(tool_call.get("name"))
            if native_name is None:
                raise ValueError("PostToolUse payload requires toolCall.name")
            raw_args = _object(tool_call.get("args")) or {}
            canonical = canonicalize_tool(native_name, raw_args)
            session = _session_with_run_command_cwd(
                session, native_name, raw_args, strict=False
            )
            normalized_args = normalize_tool_arguments(native_name, raw_args, canonical)
            call_id = (
                sanitize_id(tool_call["id"]) if _string(tool_call.get("id")) else None
            )

            kind, tool_result, tool_error = _post_tool_outcome(
                frame, native_name=native_name
            )

            return EventV1(
                id=_event_id(session.id, kind, frame),
                kind=kind,
                at=_now(),
                adapter=self.id,
                session=session,
                actor=actor,
                team=team,
                tool=ToolRef(
                    canonical=canonical,
                    native=native_name,
                    input=normalized_args,
                    result=tool_result,
                    error=tool_error,
                    call_id=call_id,
                ),
                raw=frame,
            )

        if hook_event == "Stop":
            # Never fabricate background_tasks from boolean fullyIdle (F-03):
            # only forward explicit structured task/cron lists if present.
            payload = {"stop_hook_active": frame.get("continuationActive") is True}
            if "background_tasks" in frame:
                payload["background_tasks"] = frame["background_tasks"]
            if "session_crons" in frame:
                payload["session_crons"] = frame["session_crons"]
            last_msg = _string(frame.get("last_assistant_message"))
            if last_msg is not None:
                payload["last_assistant_message"] = last_msg
            return EventV1(
                id=_event_id(session.id, "turn.stop", frame),
                kind="turn.stop",
                at=_now(),
                adapter=self.id,
                session=session,
                actor=actor,
                team=team,
                payload=payload,
                raw=frame,
            )

        raise ValueError(f"unsupported Antigravity hookEventName: {hook_event!r}")

    def normalize_events(
        self,
        native: Mapping[str, Any],
        *,
        default_role: str = "unknown",
        simulate_claude_md: bool = True,
    ) -> list[EventV1]:
        """Normalise one Antigravity hook payload into zero, one, or many EventV1s.

        * ``PreInvocation`` with ``invocationNum > 0`` returns ``[]`` (follow-up
          model call after tool execution, not a new user prompt).
        * ``PreToolUse`` on ``invoke_subagent`` with multiple ``Subagents``
          entries returns one ``agent.spawn.pre`` event per spec, each with a
          unique event id.
        * ``PreToolUse`` on ``CLAUDE.md`` edits (multi-hunk ``edit_file`` /
          ``multi_replace_file_content``, or ranged ``replace_file_content`` /
          1-chunk ``multi_replace_file_content`` carrying ``StartLine``/``EndLine``)
          simulates the edit against the existing regular ``CLAUDE.md`` file
          (<= 256 KiB) into one ``Edit(before -> after)`` ``tool.pre`` event so
          ``pin_caps_gate`` / ``pin_staleness_gate`` see cumulative pin growth
          and exact line-slice targets; multi-hunk ``CLAUDE.md`` edits that
          cannot be simulated fall back to one ``tool.pre`` event per hunk,
          while non-``CLAUDE.md`` edits emit one normalized ``tool.pre`` event
          without reading disk.
        * ``PostToolUse`` on ``invoke_subagent`` with multiple ``Subagents``
          entries returns one ``tool.post`` (or ``tool.fail``) event per spec,
          each with a unique event id and its own normalized ``tool.input``.
        * Everything else returns ``[normalize(native, default_role=default_role)]``.
        """
        frame = dict(native)
        if _is_event_v1_dict(frame):
            return [EventV1.from_dict(frame)]

        hook_event_raw = _string(frame.get("hookEventName"))
        hook_event = hook_event_raw.strip() if hook_event_raw is not None else None
        if hook_event == "PostInvocation":
            return []

        if hook_event == "PreInvocation":
            inv_num = frame.get("invocationNum")
            if isinstance(inv_num, int) and not isinstance(inv_num, bool) and inv_num > 0:
                return []

        if hook_event == "PreToolUse":
            tool_call = _object(frame.get("toolCall"))
            if tool_call is not None:
                native_name = _string(tool_call.get("name"))
                raw_args = _object(tool_call.get("args")) or {}
                if native_name is not None:
                    canonical = canonicalize_tool(native_name, raw_args)
                    if canonical == "Agent":
                        specs = _extract_subagent_specs(raw_args)
                        if len(specs) > 1:
                            session = _session_from_frame(frame)
                            actor = _actor_from_frame(frame, default_role=default_role)
                            team = _team_from_frame(frame)
                            now = _now()
                            return [
                                EventV1(
                                    id=_event_id(
                                        session.id,
                                        "agent.spawn.pre",
                                        frame,
                                        spec_index=index,
                                        spec=spec,
                                    ),
                                    kind="agent.spawn.pre",
                                    at=now,
                                    adapter=self.id,
                                    session=session,
                                    actor=actor,
                                    team=team,
                                    payload=_spawn_payload_from_spec(spec),
                                    raw=frame,
                                )
                                for index, spec in enumerate(specs)
                            ]
                    elif canonical == "Edit" and simulate_claude_md:
                        target_file_str, sim_hunks = self._claude_md_sim_hunks(
                            native_name, raw_args
                        )
                        if sim_hunks:
                            _assert_safe_claude_md_frame_cwd(frame, target_file_str)
                            session = _session_from_frame(frame)
                            actor = _actor_from_frame(frame, default_role=default_role)
                            team = _team_from_frame(frame)
                            call_id = (
                                sanitize_id(tool_call["id"])
                                if _string(tool_call.get("id"))
                                else None
                            )
                            now = _now()
                            cumulative_args, _ = self._simulate_claude_md_edit_args(
                                native_name,
                                raw_args,
                                base_dir=session.cwd,
                                extra_base_dirs=(session.project_dir,),
                                precomputed=(target_file_str, sim_hunks),
                            )
                            if cumulative_args is not None:
                                return [
                                    EventV1(
                                        id=_event_id(session.id, "tool.pre", frame),
                                        kind="tool.pre",
                                        at=now,
                                        adapter=self.id,
                                        session=session,
                                        actor=actor,
                                        team=team,
                                        tool=ToolRef(
                                            canonical="Edit",
                                            native=native_name,
                                            input=cumulative_args,
                                            call_id=call_id,
                                        ),
                                        raw=frame,
                                    )
                                ]
                            if len(sim_hunks) > 1:
                                edit_events: list[EventV1] = []
                                for index, hunk in enumerate(sim_hunks):
                                    per_hunk_args = dict(raw_args)
                                    if native_name == "edit_file":
                                        if isinstance(per_hunk_args.get("Path"), str):
                                            per_hunk_args["file_path"] = per_hunk_args["Path"]
                                    elif native_name == "multi_replace_file_content":
                                        if isinstance(per_hunk_args.get("TargetFile"), str):
                                            per_hunk_args["file_path"] = per_hunk_args[
                                                "TargetFile"
                                            ]
                                    _apply_edit_hunk(native_name, per_hunk_args, hunk)
                                    edit_events.append(
                                        EventV1(
                                            id=_event_id(
                                                session.id,
                                                "tool.pre",
                                                frame,
                                                spec_index=index,
                                                spec=hunk,
                                            ),
                                            kind="tool.pre",
                                            at=now,
                                            adapter=self.id,
                                            session=session,
                                            actor=actor,
                                            team=team,
                                            tool=ToolRef(
                                                canonical="Edit",
                                                native=native_name,
                                                input=per_hunk_args,
                                                call_id=call_id,
                                            ),
                                            raw=frame,
                                        )
                                    )
                                return edit_events
                            # Single-hunk simulation returned None (e.g. missing file or
                            # non-matching hunk): fall back without re-reading disk.
                            return [
                                self.normalize(
                                    frame,
                                    default_role=default_role,
                                    simulate_claude_md=False,
                                )
                            ]

        if hook_event == "PostToolUse":
            tool_call = _object(frame.get("toolCall"))
            if tool_call is not None:
                native_name = _string(tool_call.get("name"))
                raw_args = _object(tool_call.get("args")) or {}
                if native_name is not None and canonicalize_tool(native_name, raw_args) == "Agent":
                    specs = _extract_subagent_specs(raw_args)
                    if len(specs) > 1:
                        session = _session_from_frame(frame)
                        actor = _actor_from_frame(frame, default_role=default_role)
                        team = _team_from_frame(frame)
                        call_id = (
                            sanitize_id(tool_call["id"])
                            if _string(tool_call.get("id"))
                            else None
                        )
                        kind, tool_result, tool_error = _post_tool_outcome(
                            frame, native_name=native_name
                        )
                        now = _now()
                        results: list[EventV1] = []
                        for index, spec in enumerate(specs):
                            per_spec_args = dict(raw_args)
                            per_spec_args.update(_spawn_payload_from_spec(spec))
                            results.append(
                                EventV1(
                                    id=_event_id(
                                        session.id,
                                        kind,
                                        frame,
                                        spec_index=index,
                                        spec=spec,
                                    ),
                                    kind=kind,
                                    at=now,
                                    adapter=self.id,
                                    session=session,
                                    actor=actor,
                                    team=team,
                                    tool=ToolRef(
                                        canonical="Agent",
                                        native=native_name,
                                        input=per_spec_args,
                                        result=tool_result,
                                        error=tool_error,
                                        call_id=call_id,
                                    ),
                                    raw=frame,
                                )
                            )
                        return results

        return [
            self.normalize(
                frame,
                default_role=default_role,
                simulate_claude_md=simulate_claude_md,
            )
        ]

    @staticmethod
    def _scrub_legacy_value(value: Any) -> Any:
        """Recursively scrub lone surrogates using runtime.decode.scrub_surrogates locally (avoids _antigravity_config import cycle)."""
        if isinstance(value, str):
            return scrub_surrogates(value)
        if isinstance(value, Mapping):
            return {
                (scrub_surrogates(k) if isinstance(k, str) else k): AntigravityAdapter._scrub_legacy_value(v)
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [AntigravityAdapter._scrub_legacy_value(item) for item in value]
        if isinstance(value, tuple):
            return [AntigravityAdapter._scrub_legacy_value(item) for item in value]
        return value

    def legacy_stdin(self, event: EventV1) -> LegacyFrame:
        """Synthesise the vendored hook stdin frame per docs/architecture/abi.md §4."""
        frame: dict[str, Any] = {
            "hook_event_name": MANIFEST_BY_KIND[event.kind],
            "session_id": event.session.id,
            "cwd": event.session.cwd,
            "project_dir": event.session.project_dir,
            "transcript_path": event.session.transcript_path,
            "team_name": event.team.name if event.team else None,
            "agent_type": _agent_type_for(event),
            "agent_name": (
                None
                if event.actor.role != "lead"
                and _is_lead_impersonating_actor_value(event.actor.name)
                else event.actor.name
            ),
            "agent_id": event.actor.id,
        }

        if event.kind == "agent.spawn.pre":
            frame["tool_name"] = "Agent"
            frame["tool_input"] = {
                key: event.payload[key]
                for key in (
                    "subagent_type",
                    "name",
                    "prompt",
                    "description",
                    "run_in_background",
                )
                if key in event.payload
            }
        elif event.tool is not None:
            frame["tool_name"] = event.tool.canonical
            frame["tool_input"] = dict(event.tool.input)
            if event.tool.result is not None:
                frame["tool_response"] = dict(event.tool.result)
            if event.tool.error is not None:
                error = event.tool.error
                message = error.get("message") if isinstance(error, Mapping) else None
                if isinstance(message, str):
                    frame["error"] = message
                    interrupt = error.get("is_interrupt")
                    frame["is_interrupt"] = interrupt if isinstance(interrupt, bool) else True
            frame["tool_use_id"] = event.tool.call_id

        if event.task is not None:
            frame["task_id"] = event.task.id
            frame["task_subject"] = event.task.subject
            frame["team_name"] = event.task.team_name or frame["team_name"]
            frame["teammate_name"] = event.task.teammate_name
            frame["task_status"] = event.task.status
            frame["task_owner"] = event.task.owner

        for field in _PAYLOAD_FIELDS:
            if field in event.payload:
                frame[field] = event.payload[field]

        clean = {key: value for key, value in frame.items() if value is not None}
        scrubbed = self._scrub_legacy_value(clean)
        data = json.dumps(scrubbed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return LegacyFrame(data=data, source="antigravity-synthesized")

    def hook_env(self, event: EventV1, context: AdapterContext) -> HookEnv:
        """Build the child environment for one hook invocation per ABI §5."""
        raw_proj = event.session.project_dir or event.session.cwd
        safe_proj = (
            raw_proj
            if (
                isinstance(raw_proj, str)
                and not any(
                    ord(ch) < 32
                    or ord(ch) == 127
                    or 0xD800 <= ord(ch) <= 0xDFFF
                    for ch in raw_proj
                )
            )
            else None
        )
        return build_hook_env(
            state_root=context.state_root,
            plugin_root=context.plugin_root,
            session_id=event.session.id,
            project_dir=safe_proj,
            harness_pid=context.harness_pid,
            base_env=context.env_values(),
        )

    def render(
        self, directives: Sequence[Directive], event: EventV1
    ) -> list[Directive]:
        """The Antigravity bridge renders directives into protojson; pass through."""
        return list(directives)

    @staticmethod
    def _claude_md_sim_hunks(
        native_name: str, raw_args: Mapping[str, Any]
    ) -> tuple[str | None, list[Mapping[str, Any]]]:
        """Return ``(target_file_str, sim_hunks)`` when an Edit targets CLAUDE.md and needs simulation."""
        target_file = (
            raw_args.get("Path")
            if native_name == "edit_file"
            else raw_args.get("TargetFile")
        )
        target_file_str = target_file if isinstance(target_file, str) else None
        if not _is_claude_md_target(target_file_str):
            return target_file_str, []
        if native_name == "replace_file_content":
            sim_hunks: list[Mapping[str, Any]] = (
                [raw_args] if _hunk_has_line_range(raw_args) else []
            )
            return target_file_str, sim_hunks
        extracted = _extract_edit_hunks(native_name, raw_args)
        if len(extracted) > 1 or (
            native_name == "multi_replace_file_content"
            and len(extracted) == 1
            and _hunk_has_line_range(extracted[0])
        ):
            return target_file_str, extracted
        return target_file_str, []

    @classmethod
    def _simulate_claude_md_edit_args(
        cls,
        native_name: str,
        raw_args: Mapping[str, Any],
        *,
        base_dir: str | None,
        extra_base_dirs: Sequence[str | None] = (),
        precomputed: tuple[str | None, list[Mapping[str, Any]]] | None = None,
    ) -> tuple[dict[str, Any] | None, list[Mapping[str, Any]]]:
        """Simulate multi-hunk / ranged ``CLAUDE.md`` edit into ``(cumulative_args_or_None, sim_hunks)`` (R48-C-S1)."""
        target_file_str, sim_hunks = (
            precomputed
            if precomputed is not None
            else cls._claude_md_sim_hunks(native_name, raw_args)
        )
        if not sim_hunks:
            return None, []
        cumulative = _simulate_cumulative_edit(
            native_name,
            target_file_str,
            sim_hunks,
            base_dir=base_dir,
            extra_base_dirs=extra_base_dirs,
        )
        if cumulative is None:
            return None, sim_hunks
        before_text, after_text = cumulative
        cumulative_args = dict(raw_args)
        if target_file_str is not None:
            cumulative_args["file_path"] = target_file_str
        cumulative_args["old_string"] = before_text
        cumulative_args["new_string"] = after_text
        cumulative_args["replace_all"] = False
        return cumulative_args, sim_hunks


def _assert_safe_frame_session_paths(
    frame: Mapping[str, Any],
    *,
    error_cls: type[ValueError],
    context_label: str,
) -> None:
    """Fail closed when PreToolUse frame cwd or fallback workspacePaths are malformed (R107-SEC-M1 / R108-COD-B1 / R108-SEC-M1)."""
    def _is_malformed(text: str) -> bool:
        return any(
            ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF
            for ch in text
        ) or (
            text.startswith("~")
            and _resolve_cwd_candidate(text, None, resolve_dotdot=False) is None
        )

    raw_frame_cwd = frame.get("cwd")
    if raw_frame_cwd is not None and not isinstance(raw_frame_cwd, str):
        raise error_cls(
            f"invalid {context_label} frame cwd: expected string, got {type(raw_frame_cwd).__name__}"
        )
    has_nonempty_cwd = isinstance(raw_frame_cwd, str) and raw_frame_cwd != ""
    if has_nonempty_cwd and (
        not raw_frame_cwd.strip() or _is_malformed(raw_frame_cwd)
    ):
        raise error_cls(
            f"invalid {context_label} frame cwd: {_safe_path_text(raw_frame_cwd)!r}"
        )
    has_valid_abs_cwd = (
        has_nonempty_cwd
        and _resolve_cwd_candidate(raw_frame_cwd, None, resolve_dotdot=False)
        is not None
    )
    if has_valid_abs_cwd:
        return
    raw_ws = frame.get("workspacePaths")
    if raw_ws is None:
        ws_entries: tuple[Any, ...] = ()
    elif isinstance(raw_ws, str):
        ws_entries = (raw_ws,) if raw_ws != "" else ()
    elif isinstance(raw_ws, (list, tuple)):
        ws_entries = tuple(raw_ws)
    else:
        raise error_cls(
            f"invalid {context_label} workspacePaths: expected list or string, got {type(raw_ws).__name__}"
        )
    if not ws_entries:
        if has_nonempty_cwd:
            raise error_cls(
                f"invalid {context_label} frame cwd: relative cwd {_safe_path_text(raw_frame_cwd)!r} requires a valid workspacePaths base"
            )
        return
    for entry in ws_entries:
        if isinstance(entry, str) and _is_malformed(entry):
            raise error_cls(
                f"invalid {context_label} workspacePaths entry: {_safe_path_text(entry)!r}"
            )
    if _first_valid_workspace_path(ws_entries) is None:
        raise error_cls(
            f"invalid {context_label} workspacePaths: no valid workspace path"
        )


def _assert_safe_claude_md_frame_cwd(
    frame: Mapping[str, Any], file_path: Any
) -> None:
    """Refuse relative CLAUDE.md simulation when frame cwd or fallback workspacePaths are invalid (R106-SEC-M2 / R107-SEC-M1)."""
    if not isinstance(file_path, str) or not _is_claude_md_target(file_path):
        return
    if (
        file_path.startswith("~")
        or os.path.isabs(file_path)
        or Path(file_path).is_absolute()
    ):
        return
    _assert_safe_frame_session_paths(
        frame,
        error_cls=ClaudeMdSimulationError,
        context_label="CLAUDE.md simulation",
    )


def _resolve_simulation_target(file_path: str, base_dir: str | None) -> Path:
    """Resolve a CLAUDE.md simulation path against ``~`` and ``base_dir`` without following symlinks (R53-C-S2 / R105-SEC-M1)."""
    if "\x00" in file_path:
        raise ClaudeMdSimulationError(
            f"refusing simulation on CLAUDE.md path containing NUL byte: {_safe_path_text(file_path)!r}"
        )
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in file_path):
        raise ClaudeMdSimulationError(
            f"refusing simulation on CLAUDE.md path containing lone UTF-16 surrogates: {_safe_path_text(file_path)!r}"
        )
    if isinstance(base_dir, str) and "\x00" in base_dir:
        raise ClaudeMdSimulationError(
            f"refusing simulation on CLAUDE.md base_dir containing NUL byte: {_safe_path_text(base_dir)!r}"
        )
    if isinstance(base_dir, str) and any(
        0xD800 <= ord(ch) <= 0xDFFF for ch in base_dir
    ):
        raise ClaudeMdSimulationError(
            f"refusing simulation on CLAUDE.md base_dir containing lone UTF-16 surrogates: {_safe_path_text(base_dir)!r}"
        )
    if file_path.startswith("~"):
        from ..paths import expand_tilde_path_strict

        try:
            expanded_target = expand_tilde_path_strict(file_path)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ClaudeMdSimulationError(
                f"refusing simulation on unexpandable home path: {_safe_path_text(file_path)!r}: {scrub_surrogates(str(exc))}"
            ) from exc
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(expanded_target)):
            raise ClaudeMdSimulationError(
                f"refusing simulation on CLAUDE.md path containing lone UTF-16 surrogates: {_safe_path_text(expanded_target)!r}"
            )
        return expanded_target
    target = Path(file_path)
    if not target.is_absolute() and isinstance(base_dir, str) and base_dir.strip():
        if base_dir.startswith("~"):
            from ..paths import expand_tilde_path_strict

            try:
                base_path = expand_tilde_path_strict(base_dir)
            except (OSError, ValueError, RuntimeError) as exc:
                raise ClaudeMdSimulationError(
                    f"refusing simulation on unexpandable base_dir path: {_safe_path_text(base_dir)!r}: {scrub_surrogates(str(exc))}"
                ) from exc
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(base_path)):
                raise ClaudeMdSimulationError(
                    f"refusing simulation on CLAUDE.md base_dir containing lone UTF-16 surrogates: {_safe_path_text(base_path)!r}"
                )
        else:
            base_path = Path(base_dir)
        target = base_path / target
    return target


def _prepare_simulation_target(
    file_path: str,
    *,
    base_dir: str | None,
    extra_base_dirs: Sequence[str | None],
    raise_on_symlink: bool,
    strict: bool,
) -> Path | None:
    """Resolve and validate ``file_path`` for CLAUDE.md simulation, wrapping NUL/surrogate/tilde/symlink errors (R53-C-S2 / R105-SEC-M1)."""
    for extra in extra_base_dirs:
        if isinstance(extra, str) and "\x00" in extra:
            if strict:
                raise ClaudeMdSimulationError(
                    f"refusing simulation on CLAUDE.md extra_base_dir containing NUL byte: {_safe_path_text(extra)!r}"
                )
            return None
        if isinstance(extra, str) and any(
            0xD800 <= ord(ch) <= 0xDFFF for ch in extra
        ):
            if strict:
                raise ClaudeMdSimulationError(
                    f"refusing simulation on CLAUDE.md extra_base_dir containing lone UTF-16 surrogates: {_safe_path_text(extra)!r}"
                )
            return None
    try:
        target = _resolve_simulation_target(file_path, base_dir)
    except ClaudeMdSimulationError:
        if strict:
            raise
        return None
    safe_target = _safe_path_text(target)
    try:
        is_sym = _is_symlink_strict_path(target) or _has_symlink_ancestor(
            target, base_dir, extra_base_dirs=extra_base_dirs
        )
    except (OSError, ValueError) as exc:
        if strict:
            detail = (
                "path encoding invalid"
                if isinstance(exc, UnicodeEncodeError)
                else scrub_surrogates(str(exc))
            )
            raise ClaudeMdSimulationError(
                f"refusing simulation on invalid CLAUDE.md path: {safe_target}: {detail}"
            ) from exc
        return None
    if is_sym:
        if raise_on_symlink or strict:
            raise ClaudeMdSimulationError(
                f"refusing simulation on symlinked CLAUDE.md: {safe_target}"
            )
        return None
    return target


def _collapse_dot_segments_only(path_str: str) -> str:
    """Collapse redundant ``.`` segments and repeated ``/`` without folding ``..`` or stripping spaces (R59-B1/B3)."""
    parts = [part for part in path_str.split("/") if part not in ("", ".")]
    return "/" + "/".join(parts) if parts else "/"


def _resolve_cwd_candidate(
    raw_cwd: str,
    base_cwd: str | None,
    *,
    resolve_dotdot: bool = False,
    strict: bool = False,
) -> str | None:
    """Resolve an Antigravity cwd/Cwd string safely against ``base_cwd`` (R58-C-B1 / R59-B1/B2/B3).

    Never strips leading or trailing whitespace from valid paths (preserving POSIX
    ``chdir(2)`` semantics for leading-space relative paths and trailing-space dirs).
    Rejects empty/whitespace-only strings and NUL/CR/LF control characters. Expands
    leading ``~`` strictly via ``expand_tilde_path_strict()`` without lexically
    collapsing ``..`` over symlinks or missing components: when ``resolve_dotdot=True``
    and ``..`` is present, follows kernel symlink-before-``..`` resolution via
    ``os.path.realpath(..., strict=True)`` (keeping ``..`` intact on ``ENOENT``/
    ``ENOTDIR`` so kernel ``chdir(2)`` fails closed, and raising ``RunCommandCwdError``
    on ``ELOOP`` when ``strict=True``).
    """
    if (
        not isinstance(raw_cwd, str)
        or not raw_cwd.strip()
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_cwd)
    ):
        return None
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_cwd):
        if strict:
            raise RunCommandCwdError(
                f"invalid run_command Cwd containing lone UTF-16 surrogates: {_safe_path_text(raw_cwd)!r}"
            )
        return None
    from ..paths import expand_tilde_path_strict

    candidate_abs: str
    if raw_cwd.startswith("~"):
        try:
            expanded = expand_tilde_path_strict(raw_cwd)
        except (OSError, ValueError, RuntimeError):
            return None
        if not expanded.is_absolute():
            return None
        candidate_abs = str(expanded)
    elif os.path.isabs(raw_cwd) or Path(raw_cwd).is_absolute():
        candidate_abs = raw_cwd
    else:
        if (
            not isinstance(base_cwd, str)
            or not base_cwd.strip()
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in base_cwd)
        ):
            return None
        if base_cwd.startswith("~"):
            try:
                base_expanded = expand_tilde_path_strict(base_cwd)
            except (OSError, ValueError, RuntimeError):
                return None
            if not base_expanded.is_absolute():
                return None
            base_resolved = str(base_expanded)
        elif os.path.isabs(base_cwd) or Path(base_cwd).is_absolute():
            base_resolved = base_cwd
        else:
            return None
        candidate_abs = os.path.join(base_resolved, raw_cwd)

    joined = _collapse_dot_segments_only(candidate_abs)
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in joined):
        if strict:
            raise RunCommandCwdError(
                f"invalid run_command Cwd containing lone UTF-16 surrogates: {_safe_path_text(joined)!r}"
            )
        return None
    if resolve_dotdot:
        resolved_realpath: str | None = None
        try:
            st = os.stat(joined)
            if ".." in joined.split("/"):
                if not stat.S_ISDIR(st.st_mode):
                    return joined
                resolved_realpath = os.path.realpath(joined, strict=True)
        except (OSError, ValueError) as exc:
            if isinstance(exc, ValueError):
                if strict:
                    raise RunCommandCwdError(
                        f"invalid run_command Cwd: {_safe_path_text(raw_cwd)!r}: {scrub_surrogates(str(exc))}"
                    ) from exc
                return None
            if exc.errno == errno.ELOOP:
                if strict:
                    raise RunCommandCwdError(
                        f"symlink loop in run_command Cwd: {_safe_path_text(raw_cwd)!r}"
                    ) from exc
                return None
            # ENOENT / ENOTDIR / EACCES / ENAMETOOLONG / ESTALE:
            # Never lexically fold '..' past missing, non-dir, or inaccessible segments.
            return joined
        if resolved_realpath is not None:
            if any(
                ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF
                for ch in resolved_realpath
            ):
                if strict:
                    raise RunCommandCwdError(
                        f"invalid resolved run_command Cwd: {_safe_path_text(resolved_realpath)!r}"
                    )
                return None
            return resolved_realpath
    return joined


def _first_valid_workspace_path(workspace_paths: Any) -> str | None:
    """Return the first valid resolved path in ``workspacePaths`` (R60-C-S2)."""
    if isinstance(workspace_paths, str):
        return _resolve_cwd_candidate(workspace_paths, None, resolve_dotdot=False)
    if isinstance(workspace_paths, (list, tuple)):
        for item in workspace_paths:
            if isinstance(item, str):
                resolved = _resolve_cwd_candidate(item, None, resolve_dotdot=False)
                if resolved is not None:
                    return resolved
    return None


def _resolve_frame_session_paths(
    raw_cwd_val: Any, workspace_paths: Any
) -> tuple[str, str]:
    """Resolve ``(cwd, project_dir)`` from a raw Antigravity hook frame (R58-C-B1 / R59-B1/B3 / R60-C-S2)."""
    raw_cwd = _string(raw_cwd_val)
    resolved_ws = _first_valid_workspace_path(workspace_paths)
    if resolved_ws is not None:
        if raw_cwd is not None:
            resolved_cwd = _resolve_cwd_candidate(
                raw_cwd, resolved_ws, resolve_dotdot=False
            )
            cwd = resolved_cwd if resolved_cwd is not None else resolved_ws
        else:
            cwd = resolved_ws
        return cwd, resolved_ws
    if raw_cwd is not None:
        resolved_cwd = _resolve_cwd_candidate(raw_cwd, None, resolve_dotdot=False)
        if resolved_cwd is not None:
            return resolved_cwd, resolved_cwd
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_cwd):
            return ".", "."
        safe_proj = (
            "."
            if (
                any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_cwd)
                or raw_cwd.startswith("~")
            )
            else raw_cwd
        )
        return raw_cwd, safe_proj
    return ".", "."


def resolve_frame_project_dir(frame: Mapping[str, Any]) -> str | None:
    """Return the first validated absolute workspace/cwd project directory from ``frame`` (R60-C-S2)."""
    ws = _first_valid_workspace_path(frame.get("workspacePaths"))
    if ws is not None:
        return ws
    raw_cwd = _string(frame.get("cwd"))
    if raw_cwd is not None:
        return _resolve_cwd_candidate(raw_cwd, None, resolve_dotdot=False)
    return None


def _resolve_run_command_cwd(
    raw_args: Mapping[str, Any], session: SessionRef, *, strict: bool = False
) -> str | None:
    """Resolve ``run_command`` ``Cwd``/``cwd`` against ``session`` (R59-B1/B2/B3)."""
    has_upper = (
        "Cwd" in raw_args and raw_args["Cwd"] is not None and raw_args["Cwd"] != ""
    )
    has_lower = (
        "cwd" in raw_args and raw_args["cwd"] is not None and raw_args["cwd"] != ""
    )
    if not has_upper and not has_lower:
        return None
    raw_val = raw_args["Cwd"] if has_upper else raw_args["cwd"]
    if not isinstance(raw_val, str):
        if strict:
            raise RunCommandCwdError(
                f"invalid run_command Cwd: expected string, got {type(raw_val).__name__}"
            )
        return None
    base_cwd = (
        _resolve_cwd_candidate(session.cwd, None, resolve_dotdot=False)
        if isinstance(session.cwd, str)
        else None
    )
    if base_cwd is None:
        base_cwd = session.project_dir
    resolved = _resolve_cwd_candidate(
        raw_val, base_cwd, resolve_dotdot=True, strict=strict
    )
    if resolved is None:
        if strict:
            raise RunCommandCwdError(
                f"invalid or unresolvable run_command Cwd: {_safe_path_text(raw_val)!r}"
            )
        return None
    return resolved


def _trusted_roots(roots: Sequence[str | None]) -> tuple[set[Path], tuple[Path, ...]]:
    """Return ``(canonical_roots, raw_roots)`` for non-empty non-root workspace dirs (R32-S2 / R52-B1)."""
    from ..paths import expand_tilde_path_strict

    resolved_set: set[Path] = set()
    raw_list: list[Path] = []
    for raw in roots:
        if not isinstance(raw, str) or not raw.strip():
            continue
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
            continue
        try:
            expanded = expand_tilde_path_strict(raw)
        except (OSError, ValueError, RuntimeError):
            continue
        if (
            expanded.is_absolute()
            and ".." not in expanded.parts
            and expanded != Path(expanded.anchor)
        ):
            raw_list.append(expanded)
        if ".." in expanded.parts:
            try:
                st = os.stat(expanded)
                if not stat.S_ISDIR(st.st_mode):
                    continue
                candidate = expanded.resolve(strict=True)
            except (OSError, ValueError, RuntimeError):
                continue
        else:
            try:
                candidate = expanded.resolve()
            except (OSError, ValueError, RuntimeError):
                continue
        if candidate != Path(candidate.anchor):
            resolved_set.add(candidate)
    return resolved_set, tuple(raw_list)


def _canonical_trusted_roots(roots: Sequence[str | None]) -> set[Path]:
    """Return canonical resolved paths for non-empty non-root workspace directories."""
    return _trusted_roots(roots)[0]


def _home_roots() -> tuple[Path | None, Path | None]:
    """Return ``(canonical_home, raw_home)`` for ``~/.claude/...`` mount matching (R32-S2 / R52-B1)."""
    from ..paths import resolve_safe_home

    try:
        raw_home = resolve_safe_home()
    except (OSError, ValueError, RuntimeError):
        return None, None
    if raw_home == Path(raw_home.anchor):
        return None, None
    raw_clean = (
        raw_home
        if (raw_home.is_absolute() and ".." not in raw_home.parts)
        else None
    )
    try:
        resolved = raw_home.resolve()
    except (OSError, ValueError, RuntimeError):
        return None, raw_clean
    resolved_clean = resolved if resolved != Path(resolved.anchor) else None
    return resolved_clean, raw_clean


def _canonical_home_root() -> Path | None:
    """Return canonical resolved user home directory (for ``~/.claude/...`` mount matching)."""
    return _home_roots()[0]


def _ancestors_root_owned_and_unwritable(path: Path) -> bool:
    """True when every ancestor strictly above ``path`` is root-owned and non-0o022."""
    parent = Path(os.path.abspath(str(path))).parent
    parts = parent.parts
    if not parts:
        return False
    cur = Path(parts[0])
    chain = [cur]
    for part in parts[1:]:
        cur = cur / part
        chain.append(cur)
    for anc in chain:
        try:
            lst = os.lstat(anc)
            if stat.S_ISLNK(lst.st_mode):
                if lst.st_uid != 0:
                    return False
                st = os.stat(anc)
            else:
                st = lst
        except OSError:
            return False
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_uid != 0
            or (stat.S_IMODE(st.st_mode) & 0o022) != 0
        ):
            return False
    return True


def _is_root_owned_os_root_symlink(path: Path) -> bool:
    """True when ``path`` is in ``_OS_ROOT_SYMLINKS``, root-owned, and points to a root-owned dir."""
    if path not in _OS_ROOT_SYMLINKS:
        return False
    try:
        lst = os.lstat(path)
        if not stat.S_ISLNK(lst.st_mode) or lst.st_uid != 0:
            return False
        if not _ancestors_root_owned_and_unwritable(path):
            return False
        st = os.stat(path)
        return stat.S_ISDIR(st.st_mode) and st.st_uid == 0
    except OSError:
        return False


def _is_trusted_os_mount_symlink(path: Path) -> bool:
    """True when ``path`` is a root-owned OS mount symlink with root-owned non-0o022 ancestors/target (R32-S2)."""
    try:
        lst = os.lstat(path)
        if not stat.S_ISLNK(lst.st_mode) or lst.st_uid != 0:
            return False
        if not _ancestors_root_owned_and_unwritable(path):
            return False
        st = os.stat(path)
        if (
            not stat.S_ISDIR(st.st_mode)
            or st.st_uid != 0
            or (stat.S_IMODE(st.st_mode) & 0o022) != 0
        ):
            return False
        resolved = path.resolve()
        return _ancestors_root_owned_and_unwritable(resolved)
    except (OSError, RuntimeError):
        return False


def _is_symlink_strict_path(path: Path) -> bool:
    """Delegate to ``paths.is_symlink_strict`` without modifying locked header imports."""
    from ..paths import is_symlink_strict

    return is_symlink_strict(path)


def _has_untrusted_symlink_at_or_above(
    anchor: Path, raw_roots: Sequence[Path]
) -> bool:
    """True when any symlink at/above ``anchor`` is neither a configured raw root prefix nor a trusted OS mount symlink (R32-S2)."""
    if not anchor.is_absolute():
        return True
    current = Path(anchor.anchor)
    for part in anchor.parts[1:]:
        current = current / part
        if not _is_symlink_strict_path(current):
            continue
        if any(current == root or current in root.parents for root in raw_roots):
            continue
        if _is_root_owned_os_root_symlink(current) or _is_trusted_os_mount_symlink(current):
            continue
        return True
    return False


def _any_symlink_below(anchor: Path, target: Path) -> bool:
    """True when any path component strictly below ``anchor`` down to ``target`` is a symlink."""
    rel = target.relative_to(anchor)
    if ".." in rel.parts:
        return True
    current = anchor
    for part in rel.parts:
        current = current / part
        if _is_symlink_strict_path(current):
            return True
    return False


def _walk_strict_from_root(target: Path) -> bool:
    """Walk ``target`` from filesystem root or CWD, skipping only root-owned OS root symlinks."""
    if target.is_absolute():
        current = Path(target.anchor)
        parts = target.parts[1:]
    else:
        current = Path(".")
        parts = target.parts
    for part in parts:
        current = current / part
        if _is_root_owned_os_root_symlink(current):
            continue
        if _is_symlink_strict_path(current):
            return True
    return False


class ClaudeMdSimulationError(ValueError):
    """Raised when pre-tool CLAUDE.md disk simulation refuses a symlink, non-regular, unreadable, or >256 KiB target (R30-S2)."""


class RunCommandCwdError(ValueError):
    """Raised when PreToolUse run_command Cwd/cwd is invalid, unresolvable, or hits a symlink loop (R59-B2)."""


def _is_lead_impersonating_actor_value(value: Any) -> bool:
    """Return True if ``value`` impersonates a lead persona across NFKC/namespace/slug forms (R51-C-S1 / R52 SSOT)."""
    from ..mcp.board import is_lead_impersonating_value

    return is_lead_impersonating_value(value)


def normalize_events(
    native: Mapping[str, Any],
    *,
    default_role: str = "unknown",
    simulate_claude_md: bool = True,
) -> list[EventV1]:
    """Module-level convenience wrapper around AntigravityAdapter.normalize_events."""
    return AntigravityAdapter().normalize_events(
        native,
        default_role=default_role,
        simulate_claude_md=simulate_claude_md,
    )


__all__ = [
    "ANTIGRAVITY_TOOLS",
    "CANONICAL_TOOL_NAMES",
    "EMITTED_EVENTS",
    "LEAD_AGENT_TYPE",
    "LEAD_AGENT_TYPES",
    "LIVE_NATIVE_TOOLS",
    "TEAMMATE_FALLBACK_AGENT_TYPE",
    "UNSUPPORTED_EVENTS",
    "UNSUPPORTED_TOOLS",
    "AntigravityAdapter",
    "ClaudeMdSimulationError",
    "RunCommandCwdError",
    "canonicalize_tool",
    "conversation_ids_differ",
    "is_child_conversation",
    "is_lead_agent_type",
    "normalize_events",
    "normalize_tool_arguments",
    "resolve_frame_project_dir",
    "root_conversation_id",
    "sanitize_id",
    "sanitize_session_id",
]
