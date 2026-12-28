"""Runtime hook bridge between Antigravity hooks.json and the PACT harness.

Location: python/src/pact_harness/adapters/antigravity_bridge.py
Summary: Public facade and hook-dispatch/CLI entrypoint for Antigravity hooks.
         Translates Antigravity lifecycle hook stdin payloads into pact.event.v1
         events, evaluates them via lazy detached warm worker or cold engine,
         coordinates MCP board drain/ack, emits strict Antigravity protojson,
         and re-exports all config, state, role, team, and warm helpers from
         private _antigravity_*.py submodules for backward compatibility.
Used by: scripts/pact-hook.py shim (installed by install/antigravity.py),
         `pact antigravity hook` CLI subcommand (cli.py), install/antigravity.py,
         and unit/integration tests.

Antigravity executes command hooks synchronously on stdin/stdout using strict
protojson schemas:

  SessionStart   -> {} or {"injectSteps": [...]}
  PreInvocation  -> {} or {"injectSteps": [...]} (plus "terminationBehavior": "terminate" on block)
  PostInvocation -> {} or {"injectSteps": [...]} (allows "terminate" | "force_continue" when set)
  PreToolUse     -> {"decision": "allow" | "deny" | "ask", "reason": ...}
  PostToolUse    -> {} (never injectSteps; visible injections are queued for next invocation)
  Stop           -> {"decision": "allow"} or {"decision": "continue", "reason": ...}

Antigravity fails open if a user/workspace hook exits non-zero or emits an
unrecognised top-level JSON key. Therefore the CLI entrypoint always emits
strict, single-line protojson to stdout and exits 0 for valid hook handling,
failing closed on PreToolUse via an explicit ``{"decision": "deny", ...}``
response whenever any gate is enforced and evaluation or argument parsing fails.
"""

from __future__ import annotations

import argparse
import json
import os  # noqa: F401  # re-export: bridge facade compat
import stat
import subprocess  # noqa: F401  # re-export: bridge facade compat
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence, TextIO

from ..contract import (
    TURN_STOP_GATE_MAX_CHARS,
    TURN_STOP_REASON_MAX_CHARS,
    Directive,
    EventV1,
)
from ..contract.directives import isBlankTurnStopGate
from ..engine import (
    evaluate as engine_evaluate,  # noqa: F401  # re-export: bridge facade compat
)
from ..errors import PactHarnessError
from ..mcp.board import is_lead_impersonating_value
from ..paths import (
    is_symlink_strict as _is_symlink_strict,
    resolve_reject_eloop as _resolve_reject_eloop,
)
from ..runtime.decode import (
    BLOCK_REASON_MAX_CHARS,
    CONTEXT_MAX_CHARS,
    DENY_REASON_MAX_CHARS,
    sanitize_directive_text,
)
from ..runtime.transport import (
    warm_supported,  # noqa: F401  # re-export: bridge facade compat
)
from ..runtime.warm import (
    WarmTransport,  # noqa: F401  # re-export: bridge facade compat
)
from ..runtime.worker_identity import (
    identity_record_path,  # noqa: F401  # re-export: bridge facade compat
)
from .antigravity import (
    AntigravityAdapter,
    ClaudeMdSimulationError,
    LEAD_AGENT_TYPE,
    TEAMMATE_FALLBACK_AGENT_TYPE,
    _extract_subagent_specs,
    canonicalize_tool,
    is_child_conversation,
    is_lead_agent_type,
    root_conversation_id,
    sanitize_session_id,
)

from ._antigravity_config import (
    ACTIVATION_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    AntigravityBridgeError,  # noqa: F401  # re-export: backward-compatible bridge facade
    BridgeConfig,
    BridgeConfigFieldError,  # noqa: F401  # re-export: backward-compatible bridge facade
    DEFAULT_ENFORCE_GATES,  # noqa: F401  # re-export: backward-compatible bridge facade
    DEFAULT_MODE,  # noqa: F401  # re-export: backward-compatible bridge facade
    DEFAULT_ROLE,  # noqa: F401  # re-export: backward-compatible bridge facade
    DEFAULT_ROLES,  # noqa: F401  # re-export: backward-compatible bridge facade
    DEFAULT_SPAWN_WINDOW_SECONDS,  # noqa: F401  # re-export: backward-compatible bridge facade
    DEFAULT_WARM_TIMEOUT_S,
    Evaluator,
    GATE_MODES,  # noqa: F401  # re-export: backward-compatible bridge facade
    HARNESS_FAILURE_RULE,
    INCOMPATIBLE_ENFORCE_GATES,  # noqa: F401  # re-export: backward-compatible bridge facade
    LEGACY_PROJECTION_LOCK_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    MATRIX_GATE_IDS,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_CONFIG_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_PENDING_QUEUE_FILE_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_QUEUE_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_QUEUE_STEPS,
    MAX_ROLES_ENTRIES,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_SHADOW_LOG_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_SHADOW_REASON_CHARS,  # noqa: F401  # re-export: backward-compatible bridge facade
    MAX_STDIN_BYTES,
    MIRRORED_BY_TAG,  # noqa: F401  # re-export: backward-compatible bridge facade
    PENDING_LOCK_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    PENDING_PREFIX,  # noqa: F401  # re-export: backward-compatible bridge facade
    POST_INVOCATION_TERMINATION_BEHAVIORS,  # noqa: F401  # re-export: backward-compatible bridge facade
    PRE_INVOCATION_TERMINATION_BEHAVIORS,  # noqa: F401  # re-export: backward-compatible bridge facade
    PRE_TOOL_WARM_TIMEOUT_S,
    ROLES_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    SHADOW_LOG_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    UnsafeStatePathError,
    WARM_ENV_VAR,  # noqa: F401  # re-export: backward-compatible bridge facade
    WARM_IDLE_TIMEOUT_S,  # noqa: F401  # re-export: backward-compatible bridge facade
    WARM_SOCKET_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    WARM_SPAWN_TIMEOUT_S,  # noqa: F401  # re-export: backward-compatible bridge facade
    WARM_STALE_WAIT_S,  # noqa: F401  # re-export: backward-compatible bridge facade
    WARM_START_LOCK_FILENAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    _AF_UNIX_MAX_PATH_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    _ASSIGNMENT_REDACTION_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _BARE_PYTHON_EXE_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _BOARD_SLUG_RE,
    _BOOTSTRAP_PROMPT_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _BOOTSTRAP_SKILL_NAMES,  # noqa: F401  # re-export: backward-compatible bridge facade
    _CANONICAL_UUID_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _CONNECT_ERRNO_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _FORBIDDEN_PATH_UNICODE_CONTROLS,  # noqa: F401  # re-export: backward-compatible bridge facade
    _MAX_PING_RESPONSE_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    _NON_CHILD_ID_PLACEHOLDERS,  # noqa: F401  # re-export: backward-compatible bridge facade
    _OS_ROOT_SYMLINKS,  # noqa: F401  # re-export: backward-compatible bridge facade
    _PRETOOLUSE_HINT_RE,
    _QUEUE_STREAM_CHUNK_BYTES,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SAFE_PATH_COMPONENT_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SECRETARY_AGENT_TYPE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SECRETARY_MEMBER_NAME,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SECRET_REDACTION_PATTERNS,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SPAWN_CHILD_JSON_ID_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SPAWN_CHILD_TEXT_ID_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _SPAWN_ENVELOPE_LINE_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _STDIN_PREFIX_BYTES,
    _STOP_CONTINUE_REASONS,
    _STOP_HINT_RE,
    _TEXT_CHILD_ID_SHAPE_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _UNSAFE_SLUG_CHARS_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _VENDORED_SESSION_TEAM_RE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _WARM_WORKER_ALLOWED_ENV_KEYS,  # noqa: F401  # re-export: backward-compatible bridge facade
    _any_gate_active,
    _assert_no_control_chars_in_path,
    _assert_no_dot_segments,  # noqa: F401  # re-export: backward-compatible bridge facade
    _expand_path_strict,
    _is_cwd_or_home,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_synthetic_session_key,  # noqa: F401  # re-export: backward-compatible bridge facade
    _normalize_member_name,
    _normalize_python_setting,
    _open_read_regular_safe,  # noqa: F401  # re-export: backward-compatible bridge facade
    _optional_path,
    _redact_secrets,
    _redact_shadow_reason,
    _role_session_key,
    _sanitize_project_dir,
    _sanitize_reason,
    _scrub_json_surrogates,
    _stderr_log,
    _strip_pact_namespace,
    _utc_now_iso,
    any_gate_enforced,
    directive_gate,
    load_bridge_config,
    mode_of,
    parse_bridge_config,  # noqa: F401  # re-export: backward-compatible bridge facade
    should_enforce,
    visible_directives,
)
from ._antigravity_state import (
    _assert_no_special_mode_bits,  # noqa: F401  # re-export: backward-compatible bridge facade
    _assert_safe_regular_state_file,
    _assert_target_regular_or_missing,  # noqa: F401  # re-export: backward-compatible bridge facade
    _combine_ack_callbacks,
    _dir_open_flags,  # noqa: F401  # re-export: backward-compatible bridge facade
    _drain_pending_steps_with_ack,
    _ensure_safe_dir,  # noqa: F401  # re-export: backward-compatible bridge facade
    _exclusive_file_lock,  # noqa: F401  # re-export: backward-compatible bridge facade
    _open_append_safe,  # noqa: F401  # re-export: backward-compatible bridge facade
    _open_safe_dir_fd,  # noqa: F401  # re-export: backward-compatible bridge facade
    _path_is_lexically_under,  # noqa: F401  # re-export: backward-compatible bridge facade
    _pending_queue_lock_path,  # noqa: F401  # re-export: backward-compatible bridge facade
    _read_json_safe,  # noqa: F401  # re-export: backward-compatible bridge facade
    _resolve_os_root_prefix,  # noqa: F401  # re-export: backward-compatible bridge facade
    _safe_dir_fd,  # noqa: F401  # re-export: backward-compatible bridge facade
    _validate_and_sanitize_step,  # noqa: F401  # re-export: backward-compatible bridge facade
    _validate_existing_anchored_dir,  # noqa: F401  # re-export: backward-compatible bridge facade
    _verify_existing_safe_dir,  # noqa: F401  # re-export: backward-compatible bridge facade
    _write_json_atomic_safe,  # noqa: F401  # re-export: backward-compatible bridge facade
    append_shadow_log,
    drain_pending_steps,  # noqa: F401  # re-export: backward-compatible bridge facade
    enqueue_pending_steps,  # noqa: F401  # re-export: backward-compatible bridge facade
    harness_state_dir,  # noqa: F401  # re-export: backward-compatible bridge facade
    pending_queue_path,  # noqa: F401  # re-export: backward-compatible bridge facade
    write_activation_record,
)
from ._antigravity_roles import (
    _AGENT_NAME_SOURCES,  # noqa: F401  # re-export: backward-compatible bridge facade
    _AUTHORITATIVE_PROFILE_DRAIN_SOURCES,
    _PERSISTED_IDENTITY_SOURCES,  # noqa: F401  # re-export: backward-compatible bridge facade
    _ResolvedIdentity,
    _SpawnedChildSlot,  # noqa: F401  # re-export: backward-compatible bridge facade
    _bootstrap_allowed_plugin_roots,  # noqa: F401  # re-export: backward-compatible bridge facade
    _empty_roles_state,  # noqa: F401  # re-export: backward-compatible bridge facade
    _entry_root_role_key,  # noqa: F401  # re-export: backward-compatible bridge facade
    _entry_root_session_id,  # noqa: F401  # re-export: backward-compatible bridge facade
    _extract_spawned_child_ids,  # noqa: F401  # re-export: backward-compatible bridge facade
    _extract_spawned_child_slots,  # noqa: F401  # re-export: backward-compatible bridge facade
    _first_nonblank,
    _frame_has_explicit_identity,
    _is_bootstrap_prompt_trigger,
    _is_bootstrap_read_trigger,
    _is_lead_impersonating_name,  # noqa: F401  # re-export: backward-compatible bridge facade
    _load_roles_state_locked,  # noqa: F401  # re-export: backward-compatible bridge facade
    _lookup_pinned_role,
    _lookup_session_project_dir,
    _normalize_compare_path,  # noqa: F401  # re-export: backward-compatible bridge facade
    _normalize_project_key,
    _os_prefix_normalized,  # noqa: F401  # re-export: backward-compatible bridge facade
    _project_dir_from_payload,
    _projects_match,  # noqa: F401  # re-export: backward-compatible bridge facade
    _prune_roles_state,  # noqa: F401  # re-export: backward-compatible bridge facade
    _read_persisted_teammate_identity,  # noqa: F401  # re-export: backward-compatible bridge facade
    _resolve_conversation_identity,
    _result_type_and_name,  # noqa: F401  # re-export: backward-compatible bridge facade
    _roles_lock_path,  # noqa: F401  # re-export: backward-compatible bridge facade
    _sanitize_agent_name_source,
    _sanitize_persisted_identity_source,  # noqa: F401  # re-export: backward-compatible bridge facade
    _sanitize_teammate_agent_name,  # noqa: F401  # re-export: backward-compatible bridge facade
    _sanitize_teammate_agent_type,
    _spec_type_and_name,  # noqa: F401  # re-export: backward-compatible bridge facade
    _spec_type_name_and_source,  # noqa: F401  # re-export: backward-compatible bridge facade
    _synthesize_session_start_payload,
    _window_lead_role_key,  # noqa: F401  # re-export: backward-compatible bridge facade
    _with_resolved_role,
    claim_lead_role,
    record_spawn_window,
    record_spawned_children,
    resolve_conversation_role,  # noqa: F401  # re-export: backward-compatible bridge facade
    roles_state_path,  # noqa: F401  # re-export: backward-compatible bridge facade
)
from ._antigravity_team import (
    _acquire_legacy_projection_lock,  # noqa: F401  # re-export: backward-compatible bridge facade
    _enqueue_pending_safe,
    _ensure_team_locked,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_kimi_legacy_owned,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_same_session_antigravity_board_team,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_team_board_owned,  # noqa: F401  # re-export: backward-compatible bridge facade
    _mirror_session_team,
    _mirror_spawned_member,
    _normalize_team_cwd,  # noqa: F401  # re-export: backward-compatible bridge facade
    _normalize_team_name,  # noqa: F401  # re-export: backward-compatible bridge facade
    _path_chain_has_symlink,  # noqa: F401  # re-export: backward-compatible bridge facade
    _project_slug,  # noqa: F401  # re-export: backward-compatible bridge facade
    _team_name_for_event,  # noqa: F401  # re-export: backward-compatible bridge facade
    ensure_team,  # noqa: F401  # re-export: backward-compatible bridge facade
    record_team_member,  # noqa: F401  # re-export: backward-compatible bridge facade
    resolve_session_team_name,
    team_name_for_session,  # noqa: F401  # re-export: backward-compatible bridge facade
)
from ._antigravity_warm import (
    _DETACHED_LAUNCHER_CODE,  # noqa: F401  # re-export: backward-compatible bridge facade
    _DetachedWorkerHandle,  # noqa: F401  # re-export: backward-compatible bridge facade
    _auto_spawn_enabled,  # noqa: F401  # re-export: backward-compatible bridge facade
    _build_invocation_response,
    _ensure_warm_worker,  # noqa: F401  # re-export: backward-compatible bridge facade
    _evaluate_event,
    _identity_pid_state,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_missing_or_legacy_private_socket,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_pre_dispatch_worker_exit,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_socket_connect_failure,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_stale_tree_error,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_tightenable_warm_parent,  # noqa: F401  # re-export: backward-compatible bridge facade
    _is_worker_exiting_error,  # noqa: F401  # re-export: backward-compatible bridge facade
    _ping_warm_socket,  # noqa: F401  # re-export: backward-compatible bridge facade
    _ping_warm_socket_info,  # noqa: F401  # re-export: backward-compatible bridge facade
    _plugin_roots_match,  # noqa: F401  # re-export: backward-compatible bridge facade
    _read_proc_stat,  # noqa: F401  # re-export: backward-compatible bridge facade
    _resolve_state_root,
    _socket_matches_plugin_root,  # noqa: F401  # re-export: backward-compatible bridge facade
    _socket_path_too_long,  # noqa: F401  # re-export: backward-compatible bridge facade
    _spawn_warm_worker_detached,  # noqa: F401  # re-export: backward-compatible bridge facade
    _validate_runtime_state_root,  # noqa: F401  # re-export: backward-compatible bridge facade
    _validate_warm_socket,
    _wait_for_socket_release,  # noqa: F401  # re-export: backward-compatible bridge facade
    _warm_env_override,  # noqa: F401  # re-export: backward-compatible bridge facade
    _warm_socket_parent_anchor,  # noqa: F401  # re-export: backward-compatible bridge facade
    default_antigravity_socket_path,  # noqa: F401  # re-export: backward-compatible bridge facade
    directives_to_inject_steps,
)


def validate_warm_socket(
    socket_path: Path,
    *,
    state_root: Path | None = None,
    allow_missing_permissive_owned_parent: bool = False,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> bool:
    """Public facade for warm-socket validation (delegates to ``_validate_warm_socket``)."""
    return _validate_warm_socket(
        socket_path,
        state_root=state_root,
        allow_missing_permissive_owned_parent=allow_missing_permissive_owned_parent,
        env=env,
        home=home,
    )


def assert_safe_regular_state_file(
    st: os.stat_result,
    label: str,
    path: Path,
    *,
    strict_mode: bool = False,
) -> None:
    """Public facade for state-file safety verification (delegates to ``_assert_safe_regular_state_file``)."""
    _assert_safe_regular_state_file(st, label, path, strict_mode=strict_mode)


def _turn_stop_origin_mode(
    directive: Directive, config: BridgeConfig
) -> str | None:
    """Resolve the effective mode of a ``turn_stop`` directive's origin gate (fail closed).

    NEVER passes ``None`` or a blank gate into :func:`mode_of` because
    ``mode_of(None, config)`` returns ``config.mode``, which would falsely
    enforce an unattributed stop under ``mode="enforce"``. Returns ``None`` when
    unattributed so callers treat it as diagnostic-only.
    """
    gate = directive.gate
    if not isinstance(gate, str) or not gate.strip() or isBlankTurnStopGate(gate):
        return None
    # Policy lookup uses the raw gate key while display rendering (_turn_stop_clean_gate)
    # strips/sanitizes it; this intentionally matches DSH (adapters/dsh/index.js:3142)
    # and runtime/decode.py:548.
    return mode_of(gate, config)


def _extract_turn_stop(
    directives: Sequence[Directive], config: BridgeConfig
) -> tuple[Directive | None, str | None]:
    """Extract the governing ``turn_stop`` directive and its origin mode before ``visible_directives``."""
    turn_stops = [d for d in directives if d.kind == "turn_stop"]
    if not turn_stops:
        return None, None
    first_diag: tuple[Directive, str | None] | None = None
    for candidate in turn_stops:
        origin_mode = _turn_stop_origin_mode(candidate, config)
        if origin_mode == "enforce":
            return candidate, origin_mode
        if origin_mode != "off" and first_diag is None:
            first_diag = (candidate, origin_mode)
    if first_diag is not None:
        return first_diag
    return turn_stops[0], "off"


def _turn_stop_clean_reason(
    directive: Directive,
    *,
    bound: int = TURN_STOP_REASON_MAX_CHARS,
    fallback: str = "",
) -> str:
    return _sanitize_reason(directive.stop_reason, bound=bound, fallback=fallback)


def _turn_stop_clean_gate(directive: Directive) -> str:
    gate = directive.gate
    if not isinstance(gate, str):
        return ""
    return _sanitize_reason(gate.strip(), bound=TURN_STOP_GATE_MAX_CHARS, fallback="")


def _format_turn_stop_guidance(directive: Directive) -> str:
    gate = _turn_stop_clean_gate(directive) or "unknown"
    stop_reason = _turn_stop_clean_reason(
        directive,
        bound=TURN_STOP_REASON_MAX_CHARS,
        fallback="Turn stopped by PACT policy.",
    )
    return f"Turn stop requested by {gate}: {stop_reason}"


def _append_turn_stop_guidance(
    base_reason: str, directive: Directive, *, bound: int
) -> str:
    guidance = _format_turn_stop_guidance(directive)
    combined = f"{base_reason}\n\n{guidance}" if base_reason else guidance
    return _sanitize_reason(combined, bound=bound, fallback=base_reason)


def _log_turn_stop_diagnostic(
    turn_stop: Directive | None,
    origin_mode: str | None,
    *,
    hook_event: str,
    stderr: TextIO | None,
) -> None:
    """Log ``turn_stop`` diagnostics to ``stderr``; completely silent when origin is ``off``."""
    if turn_stop is None or origin_mode == "off":
        return
    reason = _turn_stop_clean_reason(
        turn_stop,
        bound=TURN_STOP_REASON_MAX_CHARS,
        fallback="(no stopReason supplied)",
    )
    if origin_mode is None:
        _stderr_log(
            stderr,
            f"pact-antigravity: turn_stop_unattributed ({hook_event}): {reason}",
        )
        return
    gate = _turn_stop_clean_gate(turn_stop) or "unknown"
    if origin_mode == "shadow":
        _stderr_log(
            stderr,
            f"pact-antigravity: turn_stop_requested (shadowed) ({hook_event}, gate={gate}): {reason}",
        )
        return
    if origin_mode == "enforce":
        _stderr_log(
            stderr,
            f"pact-antigravity: turn_stop_requested ({hook_event}, gate={gate}): {reason}",
        )


def _log_shadow_safe(
    state_root: Path,
    *,
    hook_event: str,
    session_id: str,
    directive: Directive,
    tool_name: str | None = None,
    stderr: TextIO | None = None,
) -> None:
    entry: dict[str, Any] = {
        "at": _utc_now_iso(),
        "event": hook_event,
        "sessionId": session_id,
        "gate": directive_gate(directive) or "unknown",
        "kind": directive.kind,
        "reason": _redact_shadow_reason(directive.reason or ""),
    }
    if tool_name is not None:
        entry["tool"] = tool_name
    try:
        append_shadow_log(state_root, entry)
    except Exception as exc:  # noqa: BLE001 -- audit log side effect never breaks decisions
        _stderr_log(stderr, f"pact-antigravity: shadow log skipped: {exc}")


def _unambiguous_spawn_agent_type(events: Sequence[EventV1]) -> str | None:
    if not events:
        return None
    types: set[str] = set()
    for event in events:
        if event.kind == "agent.spawn.pre":
            raw = event.payload.get("subagent_type")
        elif event.tool is not None:
            raw = event.tool.input.get("subagent_type")
        else:
            raw = None
        cleaned = _sanitize_teammate_agent_type(raw)
        if cleaned is None:
            return None
        types.add(cleaned)
    return next(iter(types)) if len(types) == 1 else None


def _frame_supplied_project_dir(payload: Mapping[str, Any]) -> bool:
    """Return True when raw hook ``payload`` supplied a non-empty ``workspacePaths`` or ``cwd`` value (R122-SEC-H1)."""
    ws = payload.get("workspacePaths")
    if ws is not None:
        if isinstance(ws, (list, tuple)):
            if any(item is not None and item != "" for item in ws):
                return True
        elif ws != "":
            return True
    raw_cwd = payload.get("cwd")
    return raw_cwd is not None and raw_cwd != ""


def _record_spawn_window_safe(
    state_root: Path,
    *,
    lead_session_id: str,
    project_dir: str | None,
    agent_type: str | None,
    project_dir_rejected: bool = False,
    stderr: TextIO | None = None,
) -> None:
    try:
        record_spawn_window(
            state_root,
            lead_session_id=lead_session_id,
            project_dir=project_dir,
            agent_type=agent_type,
            project_dir_rejected=project_dir_rejected,
        )
    except Exception as exc:  # noqa: BLE001 -- role tracking failure must not break hook execution
        _stderr_log(stderr, f"pact-antigravity: spawn window record skipped: {exc}")


def _record_spawned_children_safe(
    state_root: Path,
    *,
    root_session_id: str,
    child_specs: Sequence[Mapping[str, Any]],
    result_text: Any,
    project_dir: str | None,
    stderr: TextIO | None = None,
) -> list[str]:
    try:
        return record_spawned_children(
            state_root,
            root_session_id=root_session_id,
            child_specs=child_specs,
            result_text=result_text,
            project_dir=project_dir,
        )
    except Exception as exc:  # noqa: BLE001 -- child role mapping must not break hook execution
        _stderr_log(stderr, f"pact-antigravity: child role mapping skipped: {exc}")
        return []


def _board_projects_dir_exists(state_root: Path) -> bool:
    """Fast-path check avoiding mcp.board import when no Antigravity board exists (§4.4.5)."""
    root = Path(state_root)
    if _is_symlink_strict(root):
        return False
    ag_dir = root / "antigravity"
    if _is_symlink_strict(ag_dir):
        return False
    board_dir = ag_dir / "board"
    if _is_symlink_strict(board_dir):
        return False
    projects_dir = board_dir / "projects"
    if _is_symlink_strict(projects_dir):
        return False
    try:
        st = os.lstat(projects_dir)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISDIR(st.st_mode)


_QUIET_BOARD_DRAIN_CODES: frozenset[str] = frozenset(
    {"hook_binding_not_found", "state_not_found"}
)


def _drain_board_messages(
    state_root: Path,
    *,
    project_dir: str | None,
    fallback_project_dir: str | None = None,
    board_session_id: str | None,
    role: str,
    agent_type: str | None,
    agent_name: str | None,
    agent_name_source: str | None = None,
    resolved: bool = True,
    identity_source: str = "direct",
    stderr: TextIO | None = None,
) -> tuple[list[dict[str, Any]], Callable[[], None] | None]:
    """Drain unread Antigravity MCP board messages and return ``(steps, ack_callback)``.

    Lazily imports ``pact_harness.mcp.board`` only when
    ``<state_root>/antigravity/board/projects`` exists. Enforces the 5-gate
    fail-closed teammate identity isolation contract (R47-C-B1 / R47-C-B2 / R47-S1)
    so provisional spawn-window/placeholder/unresolved records, lead-impersonating
    names/types, untagged legacy nameless/reserved records, and explicit names can
    never fall back to ``member_name=None`` and steal or ack a sibling's inbox.
    """
    # Gate 0: quiet non-PACT / missing context short-circuit
    safe_fallback = _sanitize_project_dir(fallback_project_dir)
    if (
        role == "unknown"
        or (not project_dir and not safe_fallback)
        or not board_session_id
    ):
        return [], None
    try:
        if not _board_projects_dir_exists(state_root):
            return [], None
    except (OSError, ValueError) as exc:
        _stderr_log(stderr, f"pact-antigravity: board drain skipped: {exc}")
        return [], None

    from ..mcp.board import RESERVED_NAMES, BoardError, acknowledge_session, drain_session

    fallback_to_profile = False
    if role == "lead":
        actor_profile = LEAD_AGENT_TYPE
        member_name: str | None = "team-lead"
    else:
        # Gate 2.1: block unresolved or provisional teammate identities unconditionally
        if not resolved or identity_source in ("spawn_window", "placeholder", "unresolved"):
            return [], None
        # Gate 2.2: block explicit_blocked unconditionally (no fallthrough to None/role/secretary)
        normalized_source = _sanitize_agent_name_source(agent_name_source)
        if normalized_source == "explicit_blocked":
            return [], None
        # Gate 2.3: block lead-impersonating agent_type unconditionally (NFKC/namespace/slug SSOT)
        if isinstance(agent_type, str) and agent_type.strip() and is_lead_impersonating_value(agent_type):
            return [], None
        raw_profile = _sanitize_teammate_agent_type(agent_type) or TEAMMATE_FALLBACK_AGENT_TYPE
        stripped_profile = _strip_pact_namespace(raw_profile).strip().lower()
        actor_profile = (
            stripped_profile
            if stripped_profile != LEAD_AGENT_TYPE
            and not is_lead_impersonating_value(stripped_profile)
            and _BOARD_SLUG_RE.fullmatch(stripped_profile)
            and len(stripped_profile) <= 128
            else TEAMMATE_FALLBACK_AGENT_TYPE
        )
        # Gate 2.4 (Root Invariant): profile-only drain allowed IFF all 3 hold
        profile_only_allowed = (
            resolved
            and identity_source in _AUTHORITATIVE_PROFILE_DRAIN_SOURCES
            and actor_profile != TEAMMATE_FALLBACK_AGENT_TYPE
        )
        # Gate 2.5: inspect RAW agent_name BEFORE sanitization!
        raw_name_stripped = (
            agent_name.strip()
            if isinstance(agent_name, str) and agent_name.strip()
            else None
        )
        if raw_name_stripped is not None:
            # Gate 2.5A: lead-impersonating raw name fails closed unconditionally (BEFORE RESERVED_NAMES/role)
            if is_lead_impersonating_value(raw_name_stripped):
                return [], None
            slug_member = _normalize_member_name(raw_name_stripped)
            if slug_member in RESERVED_NAMES or is_lead_impersonating_value(slug_member):
                if normalized_source != "role" or not profile_only_allowed:
                    return [], None
                member_name = None
            else:
                member_name = slug_member
                fallback_to_profile = (
                    normalized_source in ("role", "default_secretary")
                    and profile_only_allowed
                )
        else:
            # Gate 2.5B: nameless drain requires authoritative profile-only permission
            if not profile_only_allowed:
                return [], None
            member_name = None

    candidate_dirs: list[str] = []
    seen_proj_keys: set[str] = set()
    for cand in (project_dir, safe_fallback):
        if not isinstance(cand, str) or not cand.strip():
            continue
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cand):
            continue
        strict_key: str | None = None
        if _sanitize_project_dir(cand) is not None:
            try:
                strict_key = str(Path(cand).resolve(strict=True))
            except (OSError, RuntimeError, ValueError):
                strict_key = None
        if strict_key is not None:
            if strict_key in seen_proj_keys:
                continue
            seen_proj_keys.add(strict_key)
        candidate_dirs.append(cand)

    drained: Any = None
    effective_project_dir: str | None = None
    effective_member_name: str | None = member_name
    for idx, cand_dir in enumerate(candidate_dirs):
        has_fallback = idx + 1 < len(candidate_dirs)
        attempt_member = member_name
        try:
            drained = drain_session(
                state_root,
                cand_dir,
                board_session_id,
                actor_profile,
                member_name=attempt_member,
                namespace="antigravity",
            )
            effective_project_dir = cand_dir
            resolved_member = (
                drained.get("member_name") if isinstance(drained, Mapping) else None
            )
            effective_member_name = (
                resolved_member.strip()
                if isinstance(resolved_member, str) and resolved_member.strip()
                else attempt_member
            )
            break
        except BoardError as exc:
            exc_code = getattr(exc, "code", "")
            if (
                fallback_to_profile
                and attempt_member is not None
                and exc_code == "hook_binding_not_found"
            ):
                try:
                    drained = drain_session(
                        state_root,
                        cand_dir,
                        board_session_id,
                        actor_profile,
                        member_name=None,
                        namespace="antigravity",
                    )
                    effective_project_dir = cand_dir
                    resolved_member = (
                        drained.get("member_name") if isinstance(drained, Mapping) else None
                    )
                    effective_member_name = (
                        resolved_member.strip()
                        if isinstance(resolved_member, str) and resolved_member.strip()
                        else None
                    )
                    break
                except BoardError as retry_exc:
                    retry_code = getattr(retry_exc, "code", "")
                    if retry_code in _QUIET_BOARD_DRAIN_CODES or (
                        retry_code == "invalid_project" and has_fallback
                    ):
                        continue
                    _stderr_log(stderr, f"pact-antigravity: board drain skipped: {retry_exc}")
                    return [], None
                except (OSError, ValueError) as retry_exc:
                    _stderr_log(stderr, f"pact-antigravity: board drain skipped: {retry_exc}")
                    return [], None
            if exc_code in _QUIET_BOARD_DRAIN_CODES or (
                exc_code == "invalid_project" and has_fallback
            ):
                continue
            _stderr_log(stderr, f"pact-antigravity: board drain skipped: {exc}")
            return [], None
        except (OSError, ValueError) as exc:
            _stderr_log(stderr, f"pact-antigravity: board drain skipped: {exc}")
            return [], None

    if effective_project_dir is None:
        return [], None

    if isinstance(drained, Mapping):
        raw_messages = drained.get("messages") or []
    elif isinstance(drained, Sequence) and not isinstance(drained, (str, bytes)):
        raw_messages = list(drained)
    else:
        raw_messages = []

    steps: list[dict[str, Any]] = []
    ack_ids: list[str] = []
    for item in raw_messages:
        if len(steps) >= MAX_QUEUE_STEPS:
            break
        if not isinstance(item, Mapping):
            continue
        msg_id = str(item.get("id") or "").strip()
        sender = str(item.get("from") or "unknown").strip() or "unknown"
        task_id = str(item.get("task_id") or "").strip()
        timestamp = str(item.get("timestamp") or "").strip()
        summary = str(item.get("summary") or "").strip()

        body_raw = item.get("message")
        if not isinstance(body_raw, str) or not body_raw.strip():
            body_raw = item.get("text")
        if not isinstance(body_raw, str) or not body_raw.strip():
            body_raw = item.get("body")
        body_text = str(body_raw or "").strip()

        payload_obj = item.get("payload")
        payload_text = ""
        if payload_obj is not None and payload_obj != {} and payload_obj != []:
            try:
                payload_text = json.dumps(
                    payload_obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True
                )
            except (TypeError, ValueError):
                payload_text = str(payload_obj)

        content_parts: list[str] = []
        if summary and summary != body_text:
            content_parts.append(f"summary={summary}")
        if body_text:
            content_parts.append(body_text)
        if payload_text:
            content_parts.append(f"payload={payload_text}")
        if not content_parts:
            continue

        meta_parts: list[str] = []
        if msg_id:
            meta_parts.append(f"id={msg_id}")
        if task_id:
            meta_parts.append(f"task_id={task_id}")
        if timestamp:
            meta_parts.append(f"at={timestamp}")
        meta_suffix = (" " + " ".join(meta_parts)) if meta_parts else ""
        header = f"[PACT Board Message from {sender}{meta_suffix}]: "
        cleaned = sanitize_directive_text(
            header + " | ".join(content_parts), bound=CONTEXT_MAX_CHARS
        )
        if not cleaned:
            continue
        steps.append({"systemMessage": {"systemMessage": cleaned}})
        if msg_id:
            ack_ids.append(msg_id)

    if not ack_ids:
        return steps, None

    def _ack_after_stdout() -> None:
        try:
            acknowledge_session(
                state_root,
                effective_project_dir,
                board_session_id,
                actor_profile,
                ack_ids,
                member_name=effective_member_name,
                namespace="antigravity",
            )
        except (BoardError, OSError, ValueError) as exc:
            _stderr_log(stderr, f"pact-antigravity: board ack skipped: {exc}")

    return steps, _ack_after_stdout


def _handle_hook_with_ack(
    payload: Mapping[str, Any],
    config: BridgeConfig,
    *,
    evaluator: Evaluator | None = None,
    stderr: TextIO | None = None,
    event_hint: str = "",
) -> tuple[dict[str, Any], Callable[[], None] | None]:
    """Process one Antigravity hook stdin JSON payload; return ``(protojson, post_stdout_ack)``."""
    err_stream = stderr if stderr is not None else sys.stderr
    raw_hook_event = payload.get("hookEventName")
    if not isinstance(raw_hook_event, str) or not raw_hook_event.strip():
        _stderr_log(err_stream, "pact-antigravity: missing hookEventName in stdin payload")
        hint_name = event_hint.strip() if isinstance(event_hint, str) else ""
        if hint_name == "PreToolUse":
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return (
                    {
                        "decision": "deny",
                        "reason": "PACT harness unavailable: missing hookEventName in stdin payload.",
                    },
                    None,
                )
            return {"decision": "allow"}, None
        return _empty_response_for(hint_name), None
    hook_event = raw_hook_event.strip()

    adapter = AntigravityAdapter()
    raw_conv_val = payload.get("conversationId")
    raw_conv_for_role = (
        raw_conv_val if isinstance(raw_conv_val, str) and raw_conv_val.strip() else ""
    )
    raw_root_val = payload.get("rootConversationId")
    raw_root_for_role = (
        raw_root_val if isinstance(raw_root_val, str) and raw_root_val.strip() else None
    )
    session_id = sanitize_session_id(raw_conv_val)
    pending_session_id = raw_conv_for_role or session_id
    root_id = root_conversation_id(payload)
    is_deterministic_subagent = is_child_conversation(payload)
    project_dir = _project_dir_from_payload(payload)
    project_dir_rejected = project_dir is None and _frame_supplied_project_dir(payload)

    try:
        state_root = _resolve_state_root(config)
    except Exception as exc:  # noqa: BLE001 -- fail closed on PreToolUse when enforced
        _stderr_log(err_stream, f"pact-antigravity: state root error: {exc}")
        if hook_event == "PreToolUse":
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return (
                    {
                        "decision": "deny",
                        "reason": _sanitize_reason(
                            f"PACT harness unavailable: {exc}",
                            fallback="PACT harness unavailable.",
                        ),
                    },
                    None,
                )
            return {"decision": "allow"}, None
        if hook_event == "Stop":
            return {"decision": "allow"}, None
        return {}, None

    warm_timeout = (
        PRE_TOOL_WARM_TIMEOUT_S if hook_event == "PreToolUse" else DEFAULT_WARM_TIMEOUT_S
    )

    def run_eval(event: EventV1, *, timeout_s: float = warm_timeout) -> Sequence[Directive]:
        if evaluator is not None:
            return evaluator(event)
        return _evaluate_event(
            event,
            config,
            state_root=state_root,
            adapter=adapter,
            timeout_s=timeout_s,
            stderr=err_stream,
        )

    def resolve_effective_payload() -> tuple[dict[str, Any], _ResolvedIdentity]:
        """Return ``(payload_for_normalize, resolved_identity)``."""
        if is_deterministic_subagent:
            try:
                ident = _resolve_conversation_identity(
                    state_root,
                    session_id=raw_conv_for_role,
                    project_dir=project_dir,
                    default_role=config.default_role,
                    root_session_id=raw_root_for_role,
                    project_dir_rejected=project_dir_rejected,
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
                ident = _ResolvedIdentity(
                    role="teammate",
                    agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                    root_session_id=root_id,
                    root_role_key=_role_session_key(raw_root_for_role)
                    if raw_root_for_role
                    else None,
                    resolved=False,
                    identity_source="unresolved",
                )
            raw_stdin_type = _first_nonblank(payload, ("agentType",))
            raw_stdin_name = _first_nonblank(payload, ("agentName",))
            stdin_type_lead = bool(
                raw_stdin_type and is_lead_impersonating_value(raw_stdin_type)
            )
            stdin_name_blocked = bool(
                raw_stdin_name and is_lead_impersonating_value(raw_stdin_name)
            )
            explicit_type = None if stdin_type_lead else _sanitize_teammate_agent_type(raw_stdin_type)
            explicit_name = (
                None
                if stdin_name_blocked
                else (raw_stdin_name.strip() if raw_stdin_name else None)
            )
            # R51-C-B1: lead-authoritative persisted ident.agent_type ALWAYS wins over
            # untrusted stdin agentType; only truly unpersisted/unresolved fallback
            # placeholders adopt explicit_type (and remain blocked by Gate 2.1).
            persisted_type = (
                ident.agent_type
                if (
                    ident.resolved
                    or (ident.agent_type and ident.agent_type != TEAMMATE_FALLBACK_AGENT_TYPE)
                )
                else None
            )
            if stdin_name_blocked or stdin_type_lead:
                eff_type = persisted_type or TEAMMATE_FALLBACK_AGENT_TYPE
                eff_name: str | None = None
                eff_name_source: str | None = "explicit_blocked"
                eff_resolved = False
                eff_identity_source = "unresolved"
            elif ident.agent_name_source == "explicit_blocked":
                # R49-C-S1: preserve persisted fail-closed explicit_blocked unconditionally;
                # stdin agentName MUST NEVER clear or override it.
                eff_type = (
                    persisted_type
                    or explicit_type
                    or ident.agent_type
                    or TEAMMATE_FALLBACK_AGENT_TYPE
                )
                eff_name = None
                eff_name_source = "explicit_blocked"
                eff_resolved = False
                eff_identity_source = ident.identity_source
            elif explicit_name is not None and ident.agent_name is None:
                # R49-C-S1: align Branch 1 with Branch 3 — adopt explicit stdin name only
                # when persisted agent_name is absent, preserving ident.resolved and
                # ident.identity_source so unresolved/spawn_window/placeholder entries
                # remain blocked by Gate 2.1 while resolved nameless post_tool_use
                # records adopt the explicit name cleanly.
                eff_type = (
                    persisted_type
                    or explicit_type
                    or ident.agent_type
                    or TEAMMATE_FALLBACK_AGENT_TYPE
                )
                eff_name = explicit_name
                eff_name_source = "explicit"
                eff_resolved = ident.resolved
                eff_identity_source = ident.identity_source
            else:
                eff_type = (
                    persisted_type
                    or explicit_type
                    or ident.agent_type
                    or TEAMMATE_FALLBACK_AGENT_TYPE
                )
                eff_name = ident.agent_name
                eff_name_source = ident.agent_name_source
                eff_resolved = ident.resolved
                eff_identity_source = ident.identity_source
            root_for_team = ident.root_session_id or root_id or session_id
            root_role_key = ident.root_role_key or (
                _role_session_key(raw_root_for_role) if raw_root_for_role else None
            )
            root_team = resolve_session_team_name(
                state_root,
                root_for_team,
                project_dir,
                fallback_project_dir=ident.project_dir,
            )
            resolved_ident = _ResolvedIdentity(
                role="teammate",
                agent_type=eff_type,
                agent_name=eff_name,
                agent_name_source=eff_name_source,
                root_session_id=root_for_team,
                root_role_key=root_role_key,
                project_dir=ident.project_dir,
                bootstrapped=False,
                resolved=eff_resolved,
                identity_source=eff_identity_source,
            )
            return (
                _with_resolved_role(
                    payload,
                    "teammate",
                    eff_type,
                    agent_name=eff_name,
                    team_name=root_team,
                ),
                resolved_ident,
            )

        def _scrub_non_lead_payload(
            raw_frame: Mapping[str, Any], target_role: str
        ) -> dict[str, Any]:
            cleaned_frame = dict(raw_frame)
            if target_role != "lead":
                if is_lead_impersonating_value(cleaned_frame.get("agentType")):
                    cleaned_frame.pop("agentType", None)
                if is_lead_impersonating_value(cleaned_frame.get("agentName")):
                    cleaned_frame.pop("agentName", None)
            return cleaned_frame

        if _frame_has_explicit_identity(payload):
            # Preserve explicit stdin identity fields without overriding them,
            # while filling in default teamName for teammate frames when omitted (R33-N1).
            def _explicit_fallback_proj(role_key: str | None) -> str | None:
                if not role_key:
                    return None
                try:
                    return _lookup_session_project_dir(state_root, role_key)
                except (OSError, ValueError, PactHarnessError):
                    return None

            def _payload_with_default_team(
                team_root: str | None, fallback_proj: str | None = None
            ) -> dict[str, Any]:
                updated = dict(payload)
                type_lead_in_frame = is_lead_impersonating_value(
                    updated.get("agentType")
                )
                if type_lead_in_frame or is_lead_impersonating_value(
                    updated.get("agentName")
                ):
                    updated.pop("agentName", None)
                if type_lead_in_frame:
                    updated.pop("agentType", None)
                    if not (
                        isinstance(updated.get("role"), str)
                        and updated["role"].strip()
                    ):
                        updated["role"] = "teammate"
                if (
                    team_root
                    and not (
                        isinstance(updated.get("teamName"), str)
                        and updated["teamName"].strip()
                    )
                    and not (
                        isinstance(updated.get("team_name"), str)
                        and updated["team_name"].strip()
                    )
                ):
                    updated["teamName"] = resolve_session_team_name(
                        state_root,
                        team_root,
                        project_dir,
                        fallback_project_dir=fallback_proj,
                    )
                return updated

            parent_conv = payload.get("parentConversationId")
            agent_type = payload.get("agentType")
            explicit_role = payload.get("role")
            raw_stdin_name = _first_nonblank(payload, ("agentName",))
            if raw_stdin_name is not None and is_lead_impersonating_value(raw_stdin_name):
                explicit_name = None
                explicit_name_source: str | None = "explicit_blocked"
            elif raw_stdin_name is not None:
                explicit_name = raw_stdin_name.strip()
                explicit_name_source = "explicit"
            else:
                explicit_name = None
                explicit_name_source = None
            type_is_lead = bool(
                isinstance(agent_type, str)
                and agent_type.strip()
                and is_lead_impersonating_value(agent_type)
            )
            sanitized_explicit_type = (
                None if type_is_lead else _sanitize_teammate_agent_type(agent_type)
            )

            def _teammate_explicit_ident(
                *,
                t_root: str | None,
                t_role_key: str | None,
                t_proj: str | None,
            ) -> _ResolvedIdentity:
                if type_is_lead:
                    return _ResolvedIdentity(
                        role="teammate",
                        agent_type=None,
                        agent_name=None,
                        agent_name_source="explicit_blocked",
                        root_session_id=t_root,
                        root_role_key=t_role_key,
                        project_dir=t_proj,
                        resolved=False,
                        identity_source="unresolved",
                    )
                return _ResolvedIdentity(
                    role="teammate",
                    agent_type=sanitized_explicit_type,
                    agent_name=explicit_name,
                    agent_name_source=explicit_name_source,
                    root_session_id=t_root,
                    root_role_key=t_role_key,
                    project_dir=t_proj,
                    resolved=(
                        False
                        if explicit_name_source == "explicit_blocked"
                        else bool(sanitized_explicit_type or explicit_name)
                    ),
                    identity_source="stdin_explicit",
                )

            explicit_root_role_key = (
                _role_session_key(raw_root_for_role) if raw_root_for_role else None
            )
            conv_role_key = _role_session_key(raw_conv_for_role or session_id)
            if isinstance(parent_conv, str) and parent_conv.strip():
                p_root = sanitize_session_id(parent_conv)
                p_role_key = _role_session_key(parent_conv)
                p_proj = _explicit_fallback_proj(p_role_key)
                return (
                    _payload_with_default_team(p_root, p_proj),
                    _teammate_explicit_ident(
                        t_root=p_root, t_role_key=p_role_key, t_proj=p_proj
                    ),
                )
            if isinstance(explicit_role, str) and explicit_role.strip() == "teammate":
                t_proj = _explicit_fallback_proj(explicit_root_role_key)
                return (
                    _payload_with_default_team(root_id, t_proj),
                    _teammate_explicit_ident(
                        t_root=root_id,
                        t_role_key=explicit_root_role_key,
                        t_proj=t_proj,
                    ),
                )
            if isinstance(explicit_role, str) and explicit_role.strip() == "unknown":
                return (
                    _scrub_non_lead_payload(payload, "unknown"),
                    _ResolvedIdentity(
                        role="unknown",
                        agent_type=None,
                        root_session_id=root_id or session_id,
                        root_role_key=explicit_root_role_key or conv_role_key,
                        resolved=False,
                        identity_source="unresolved",
                    ),
                )
            if is_lead_agent_type(agent_type):
                return (
                    dict(payload),
                    _ResolvedIdentity(
                        role="lead",
                        agent_type=LEAD_AGENT_TYPE,
                        root_session_id=root_id or session_id,
                        root_role_key=explicit_root_role_key or conv_role_key,
                        resolved=True,
                        identity_source="stdin_explicit",
                    ),
                )
            if isinstance(explicit_role, str) and explicit_role.strip() == "lead":
                return (
                    dict(payload),
                    _ResolvedIdentity(
                        role="lead",
                        agent_type=LEAD_AGENT_TYPE,
                        root_session_id=root_id or session_id,
                        root_role_key=explicit_root_role_key or conv_role_key,
                        resolved=True,
                        identity_source="stdin_explicit",
                    ),
                )
            if isinstance(agent_type, str) and agent_type.strip():
                a_proj = _explicit_fallback_proj(explicit_root_role_key)
                return (
                    _payload_with_default_team(root_id, a_proj),
                    _teammate_explicit_ident(
                        t_root=root_id,
                        t_role_key=explicit_root_role_key,
                        t_proj=a_proj,
                    ),
                )
            return (
                _scrub_non_lead_payload(payload, config.default_role),
                _ResolvedIdentity(
                    role=config.default_role,
                    root_session_id=root_id,
                    root_role_key=explicit_root_role_key,
                    resolved=False,
                    identity_source="unresolved",
                ),
            )

        try:
            ident = _resolve_conversation_identity(
                state_root,
                session_id=raw_conv_for_role,
                project_dir=project_dir,
                default_role=config.default_role,
                root_session_id=raw_root_for_role,
                project_dir_rejected=project_dir_rejected,
            )
        except (OSError, ValueError, PactHarnessError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
            return (
                _scrub_non_lead_payload(payload, config.default_role),
                _ResolvedIdentity(
                    role=config.default_role,
                    root_session_id=root_id,
                    root_role_key=_role_session_key(raw_root_for_role)
                    if raw_root_for_role
                    else None,
                    resolved=False,
                    identity_source="unresolved",
                ),
            )
        if ident.role == "teammate":
            raw_stdin_name = _first_nonblank(payload, ("agentName",))
            if raw_stdin_name is not None and is_lead_impersonating_value(raw_stdin_name):
                ident = replace(ident, agent_name=None, agent_name_source="explicit_blocked")
            elif (
                raw_stdin_name is not None
                and ident.agent_name is None
                and ident.agent_name_source != "explicit_blocked"
            ):
                ident = replace(
                    ident, agent_name=raw_stdin_name.strip(), agent_name_source="explicit"
                )
        session_role_key = _role_session_key(raw_conv_for_role or session_id)
        is_distinct_root = (
            ident.root_role_key != session_role_key
            if ident.root_role_key is not None
            else ident.root_session_id != session_id
        )
        team_hint = (
            resolve_session_team_name(
                state_root,
                ident.root_session_id,
                project_dir,
                fallback_project_dir=ident.project_dir,
            )
            if ident.role == "teammate"
            and ident.root_session_id is not None
            and is_distinct_root
            else None
        )
        return (
            _with_resolved_role(
                payload,
                ident.role,
                ident.agent_type,
                agent_name=ident.agent_name,
                team_name=team_hint,
            ),
            ident,
        )

    def _mark_session_init_complete() -> None:
        try:
            claim_lead_role(
                state_root,
                session_id=raw_conv_for_role,
                project_dir=project_dir,
                mark_session_init=True,
                root_session_id=raw_root_for_role,
            )
        except (OSError, ValueError, PactHarnessError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: role pin skipped: {exc}")

    def run_late_session_start() -> tuple[list[dict[str, Any]], bool]:
        """Run late SessionStart once after Claim-on-Bootstrap promotes a conversation.

        Returns ``(inject_steps, succeeded)`` so callers only persist
        ``bootstrappedSessionInit=True`` after evaluation succeeds.
        """
        ss_payload = _synthesize_session_start_payload(payload)
        try:
            ss_events = adapter.normalize_events(ss_payload, default_role="lead")
            ss_directives: list[Directive] = []
            for ss_event in ss_events:
                ss_directives.extend(run_eval(ss_event, timeout_s=DEFAULT_WARM_TIMEOUT_S))
        except Exception as exc:  # noqa: BLE001 -- late SessionStart fails open
            _stderr_log(
                err_stream,
                f"pact-antigravity: late SessionStart evaluation error: {exc}",
            )
            return [], False
        for ss_event in ss_events:
            _mirror_session_team(state_root, ss_event, stderr=err_stream)
        ss_turn_stop, ss_turn_stop_mode = _extract_turn_stop(ss_directives, config)
        _log_turn_stop_diagnostic(
            ss_turn_stop,
            ss_turn_stop_mode,
            hook_event="SessionStart",
            stderr=err_stream,
        )
        ss_visible = visible_directives(ss_directives, config)
        return directives_to_inject_steps(ss_visible), True

    # ── SessionStart ─────────────────────────────────────────────────────────
    if hook_event == "SessionStart":
        try:
            write_activation_record(state_root, config)
        except (OSError, PactHarnessError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: activation record error: {exc}")

        if not _any_gate_active(config):
            return {}, None

        effective_payload, ident = resolve_effective_payload()
        effective_role = ident.role

        # Quiet non-PACT SessionStart: when resolved role is "unknown", do not
        # invoke session_init (avoids _UNKNOWN_ROLE_NOTICE spam and avoids
        # touching .claude/CLAUDE.md or mirroring a team).
        if effective_role == "unknown":
            return {}, None

        should_pin_lead_init = (
            effective_role == "lead"
            and not is_deterministic_subagent
        )
        if should_pin_lead_init:
            try:
                claim_lead_role(
                    state_root,
                    session_id=raw_conv_for_role,
                    project_dir=project_dir,
                    mark_session_init=False,
                    root_session_id=raw_root_for_role,
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role pin skipped: {exc}")

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives: list[Directive] = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- SessionStart fails open
            _stderr_log(err_stream, f"pact-antigravity: SessionStart evaluation error: {exc}")
            return {}, None

        if should_pin_lead_init:
            _mark_session_init_complete()

        # Mirror the session team after session_init has persisted
        # pact-session-context.json so the mirrored team name aligns with SSOT.
        for event in events:
            _mirror_session_team(state_root, event, stderr=err_stream)

        turn_stop, turn_stop_mode = _extract_turn_stop(directives, config)
        _log_turn_stop_diagnostic(
            turn_stop, turn_stop_mode, hook_event=hook_event, stderr=err_stream
        )
        visible = visible_directives(directives, config)
        steps = directives_to_inject_steps(visible)
        board_steps, ack_cb = _drain_board_messages(
            state_root,
            project_dir=project_dir,
            fallback_project_dir=ident.project_dir,
            board_session_id=ident.root_session_id or session_id,
            role=effective_role,
            agent_type=ident.agent_type,
            agent_name=ident.agent_name,
            agent_name_source=ident.agent_name_source,
            resolved=ident.resolved,
            identity_source=ident.identity_source,
            stderr=err_stream,
        )
        steps.extend(board_steps)
        return ({"injectSteps": steps} if steps else {}), ack_cb

    # ── PreInvocation ────────────────────────────────────────────────────────
    if hook_event == "PreInvocation":
        if not _any_gate_active(config):
            return {}, None

        # Claim-on-Bootstrap (prompt trigger): check /pact-bootstrap BEFORE
        # resolve_effective_payload() consults spawn windows so a direct
        # PreInvocation("/pact-bootstrap") without prior teammate pinning is not
        # misclassified by another session's active spawn window. Deterministic
        # subagents (conversationId != rootConversationId) and already-pinned
        # teammates are NEVER promoted to lead.
        late_steps: list[dict[str, Any]] = []
        bootstrap_prompt_claimed = False
        ident: _ResolvedIdentity
        if (
            not is_deterministic_subagent
            and not _frame_has_explicit_identity(payload)
            and _is_bootstrap_prompt_trigger(payload)
        ):
            try:
                pinned_role, _pinned_type, _already_init = _lookup_pinned_role(
                    state_root, raw_conv_for_role or session_id
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
                pinned_role = None
            if pinned_role != "teammate":
                try:
                    promoted_role, should_run_init = claim_lead_role(
                        state_root,
                        session_id=raw_conv_for_role,
                        project_dir=project_dir,
                        mark_session_init=False,
                        root_session_id=raw_root_for_role,
                    )
                except (OSError, ValueError, PactHarnessError) as exc:
                    _stderr_log(err_stream, f"pact-antigravity: bootstrap claim skipped: {exc}")
                    promoted_role, should_run_init = "unknown", False
                if promoted_role == "lead":
                    bootstrap_prompt_claimed = True
                    preserved_proj: str | None = _normalize_project_key(project_dir)
                    if preserved_proj is None:
                        try:
                            preserved_proj = _lookup_session_project_dir(
                                state_root,
                                _role_session_key(raw_conv_for_role or session_id),
                            )
                        except (OSError, ValueError, PactHarnessError):
                            preserved_proj = None
                    ident = _ResolvedIdentity(
                        role="lead",
                        agent_type=LEAD_AGENT_TYPE,
                        root_session_id=root_id or session_id,
                        root_role_key=_role_session_key(
                            raw_root_for_role or raw_conv_for_role or session_id
                        ),
                        project_dir=preserved_proj,
                        resolved=True,
                        identity_source="lead_claim",
                    )
                    effective_payload = _with_resolved_role(payload, "lead")
                    if should_run_init:
                        init_steps, late_ok = run_late_session_start()
                        late_steps.extend(init_steps)
                        if late_ok:
                            _mark_session_init_complete()

        if not bootstrap_prompt_claimed:
            effective_payload, ident = resolve_effective_payload()

        def _drain_turn_delivery_steps() -> tuple[
            list[dict[str, Any]], Callable[[], None] | None
        ]:
            # R47-C-S1 / R68-Cold-S3: defer both pending-queue drain and MCP board
            # drain until the turn is known NOT to terminate, and defer acknowledging
            # both until stdout flushes in run_cli_hook().
            pending_ack: Callable[[], None] | None = None
            try:
                pending_steps, pending_ack = _drain_pending_steps_with_ack(
                    state_root, pending_session_id, stderr=err_stream
                )
            except UnsafeStatePathError as exc:
                _stderr_log(err_stream, f"pact-antigravity: pending queue refused: {exc}")
                pending_steps = []
            except (OSError, ValueError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: pending queue error: {exc}")
                pending_steps = []
            board_steps, board_ack = _drain_board_messages(
                state_root,
                project_dir=project_dir,
                fallback_project_dir=ident.project_dir,
                board_session_id=ident.root_session_id or session_id,
                role=ident.role,
                agent_type=ident.agent_type,
                agent_name=ident.agent_name,
                agent_name_source=ident.agent_name_source,
                resolved=ident.resolved,
                identity_source=ident.identity_source,
                stderr=err_stream,
            )
            return (
                [*pending_steps, *late_steps, *board_steps],
                _combine_ack_callbacks(pending_ack, board_ack, stderr=err_stream),
            )

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
        except Exception as exc:  # noqa: BLE001 -- PreInvocation fails open
            _stderr_log(err_stream, f"pact-antigravity: PreInvocation normalize error: {exc}")
            combined_steps, ack_cb = _drain_turn_delivery_steps()
            return _build_invocation_response("PreInvocation", steps=combined_steps), ack_cb

        if not events:
            # invocationNum > 0: drained PostToolUse/PreToolUse + board steps only
            combined_steps, ack_cb = _drain_turn_delivery_steps()
            return _build_invocation_response("PreInvocation", steps=combined_steps), ack_cb

        try:
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- PreInvocation fails open
            _stderr_log(err_stream, f"pact-antigravity: PreInvocation evaluation error: {exc}")
            combined_steps, ack_cb = _drain_turn_delivery_steps()
            return _build_invocation_response("PreInvocation", steps=combined_steps), ack_cb

        turn_stop, turn_stop_mode = _extract_turn_stop(directives, config)
        _log_turn_stop_diagnostic(
            turn_stop, turn_stop_mode, hook_event=hook_event, stderr=err_stream
        )
        enforced_turn_stop = turn_stop if turn_stop_mode == "enforce" else None

        visible = visible_directives(directives, config)
        directive_steps = directives_to_inject_steps(visible)

        refusals = [d for d in visible if d.kind in ("deny", "block")]
        enforced = next(
            (d for d in refusals if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced is not None:
            reason = _sanitize_reason(
                enforced.reason,
                bound=BLOCK_REASON_MAX_CHARS,
                fallback="Blocked by PACT policy.",
            )
            if enforced_turn_stop is not None:
                reason = _append_turn_stop_guidance(
                    reason, enforced_turn_stop, bound=BLOCK_REASON_MAX_CHARS
                )
            # When terminating the invocation, the model never executes this turn:
            # neither drain_pending_steps nor _drain_board_messages ran, leaving
            # antigravity-pending-<session>.jsonl and unread board messages intact
            # on disk; re-queue any late SessionStart steps for the next active turn.
            if late_steps:
                _enqueue_pending_safe(
                    state_root, pending_session_id, late_steps, stderr=err_stream
                )
            terminate_steps = [
                *directive_steps,
                {"errorMessage": {"userMessage": reason}},
            ]
            return (
                _build_invocation_response(
                    "PreInvocation", steps=terminate_steps, termination_behavior="terminate"
                ),
                None,
            )

        if enforced_turn_stop is not None:
            reason = _turn_stop_clean_reason(
                enforced_turn_stop,
                bound=BLOCK_REASON_MAX_CHARS,
                fallback="Turn stopped by PACT policy.",
            )
            if late_steps:
                _enqueue_pending_safe(
                    state_root, pending_session_id, late_steps, stderr=err_stream
                )
            terminate_steps = [
                *directive_steps,
                {"errorMessage": {"userMessage": reason}},
            ]
            return (
                _build_invocation_response(
                    "PreInvocation", steps=terminate_steps, termination_behavior="terminate"
                ),
                None,
            )

        for shadowed in refusals:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                stderr=err_stream,
            )

        combined_steps, ack_cb = _drain_turn_delivery_steps()
        return (
            _build_invocation_response(
                "PreInvocation", steps=[*combined_steps, *directive_steps]
            ),
            ack_cb,
        )

    # ── PostInvocation (F-16) ────────────────────────────────────────────────
    if hook_event == "PostInvocation":
        if not _any_gate_active(config):
            return {}, None

        _effective_payload, ident = resolve_effective_payload()
        pending_ack: Callable[[], None] | None = None
        try:
            steps, pending_ack = _drain_pending_steps_with_ack(
                state_root, pending_session_id, stderr=err_stream
            )
        except UnsafeStatePathError as exc:
            _stderr_log(err_stream, f"pact-antigravity: pending queue refused: {exc}")
            steps = []
        except (OSError, ValueError) as exc:
            _stderr_log(err_stream, f"pact-antigravity: pending queue error: {exc}")
            steps = []

        board_steps, board_ack = _drain_board_messages(
            state_root,
            project_dir=project_dir,
            fallback_project_dir=ident.project_dir,
            board_session_id=ident.root_session_id or session_id,
            role=ident.role,
            agent_type=ident.agent_type,
            agent_name=ident.agent_name,
            agent_name_source=ident.agent_name_source,
            resolved=ident.resolved,
            identity_source=ident.identity_source,
            stderr=err_stream,
        )
        steps.extend(board_steps)
        return (
            _build_invocation_response(
                "PostInvocation", steps=steps, termination_behavior=""
            ),
            _combine_ack_callbacks(pending_ack, board_ack, stderr=err_stream),
        )

    # ── PreToolUse ───────────────────────────────────────────────────────────
    if hook_event == "PreToolUse":
        if not _any_gate_active(config):
            return {"decision": "allow"}, None

        tool_call = payload.get("toolCall")
        native_tool = (
            tool_call.get("name")
            if isinstance(tool_call, Mapping) and isinstance(tool_call.get("name"), str)
            else None
        )
        raw_tool_args = (
            tool_call.get("args")
            if isinstance(tool_call, Mapping) and isinstance(tool_call.get("args"), Mapping)
            else {}
        )

        # Claim-on-Bootstrap (skills/pact-bootstrap/SKILL.md or lookup_skill
        # trigger): check BEFORE resolve_effective_payload() consults spawn
        # windows (symmetric with PreInvocation) so an unpinned lead tab is not
        # misclassified by another session's active 5s spawn window. Deterministic
        # subagents and already-persisted immutable teammates are never promoted.
        bootstrap_read_claimed = False
        if (
            not is_deterministic_subagent
            and not _frame_has_explicit_identity(payload)
            and _is_bootstrap_read_trigger(
                payload,
                plugin_root=config.plugin_root,
                project_dir=project_dir,
                config_dir=config.config_dir,
            )
        ):
            try:
                pinned_role, _pinned_type, _already_init = _lookup_pinned_role(
                    state_root, raw_conv_for_role or session_id
                )
            except (OSError, ValueError, PactHarnessError) as exc:
                _stderr_log(err_stream, f"pact-antigravity: role lookup skipped: {exc}")
                pinned_role = None
            if pinned_role != "teammate":
                try:
                    promoted_role, should_run_init = claim_lead_role(
                        state_root,
                        session_id=raw_conv_for_role,
                        project_dir=project_dir,
                        mark_session_init=False,
                        root_session_id=raw_root_for_role,
                    )
                except (OSError, ValueError, PactHarnessError) as exc:
                    _stderr_log(err_stream, f"pact-antigravity: bootstrap claim skipped: {exc}")
                    promoted_role, should_run_init = "unknown", False
                if promoted_role == "lead":
                    bootstrap_read_claimed = True
                    effective_payload = _with_resolved_role(payload, "lead")
                    if should_run_init:
                        late_steps, late_ok = run_late_session_start()
                        _enqueue_pending_safe(
                            state_root, pending_session_id, late_steps, stderr=err_stream
                        )
                        if late_ok:
                            _mark_session_init_complete()

        if not bootstrap_read_claimed:
            effective_payload, _ident = resolve_effective_payload()

        pin_enforced = should_enforce("pin_caps_gate", config) or should_enforce(
            "pin_staleness_gate", config
        )
        pin_shadowed = (
            mode_of("pin_caps_gate", config) == "shadow"
            or mode_of("pin_staleness_gate", config) == "shadow"
        )
        want_claude_sim = pin_enforced or pin_shadowed
        try:
            try:
                events = adapter.normalize_events(
                    effective_payload,
                    default_role=config.default_role,
                    simulate_claude_md=want_claude_sim,
                )
            except ClaudeMdSimulationError as exc:
                _stderr_log(
                    err_stream, f"pact-antigravity: PreToolUse evaluation error: {exc}"
                )
                if pin_enforced:
                    return (
                        {
                            "decision": "deny",
                            "reason": _sanitize_reason(
                                f"PACT harness unavailable: {exc}",
                                fallback="PACT harness unavailable.",
                            ),
                        },
                        None,
                    )
                if pin_shadowed:
                    shadow_rule = (
                        "pin_caps_gate"
                        if mode_of("pin_caps_gate", config) == "shadow"
                        else "pin_staleness_gate"
                    )
                    _log_shadow_safe(
                        state_root,
                        hook_event=hook_event,
                        session_id=session_id,
                        directive=Directive.deny(
                            f"PACT harness unavailable: {exc}", rule=shadow_rule
                        ),
                        tool_name=native_tool,
                        stderr=err_stream,
                    )
                events = adapter.normalize_events(
                    effective_payload,
                    default_role=config.default_role,
                    simulate_claude_md=False,
                )
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- fail-closed if any gate is enforced
            _stderr_log(err_stream, f"pact-antigravity: PreToolUse evaluation error: {exc}")
            if should_enforce(HARNESS_FAILURE_RULE, config):
                return (
                    {
                        "decision": "deny",
                        "reason": _sanitize_reason(
                            f"PACT harness unavailable: {exc}",
                            fallback="PACT harness unavailable.",
                        ),
                    },
                    None,
                )
            if mode_of(HARNESS_FAILURE_RULE, config) == "shadow":
                _log_shadow_safe(
                    state_root,
                    hook_event=hook_event,
                    session_id=session_id,
                    directive=Directive.deny(
                        f"PACT harness unavailable: {exc}", rule=HARNESS_FAILURE_RULE
                    ),
                    tool_name=native_tool,
                    stderr=err_stream,
                )
            return {"decision": "allow"}, None

        turn_stop, turn_stop_mode = _extract_turn_stop(directives, config)
        _log_turn_stop_diagnostic(
            turn_stop, turn_stop_mode, hook_event=hook_event, stderr=err_stream
        )
        enforced_turn_stop = turn_stop if turn_stop_mode == "enforce" else None

        visible = visible_directives(directives, config)

        # Return enforced denials BEFORE optional side-effect writes so disk/queue
        # faults can never delay or disrupt a hard denial.
        denials = [d for d in visible if d.kind == "deny"]
        enforced_deny = next(
            (d for d in denials if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced_deny is not None:
            reason = _sanitize_reason(
                enforced_deny.reason,
                bound=DENY_REASON_MAX_CHARS,
                fallback="Blocked by PACT policy.",
            )
            if enforced_turn_stop is not None:
                reason = _append_turn_stop_guidance(
                    reason, enforced_turn_stop, bound=DENY_REASON_MAX_CHARS
                )
            return (
                {
                    "decision": "deny",
                    "reason": reason,
                },
                None,
            )

        is_lead_spawn = (
            native_tool in ("invoke_subagent", "swarm")
            and canonicalize_tool(native_tool, raw_tool_args) == "Agent"
            and any(event.actor.role == "lead" for event in events)
        )

        # Render any visible Directive(kind="ask") directly without gating on
        # should_enforce (Directive.ask carries no gate/rule, and per DSH G-16 /
        # W-APR-2 an ask is never downgraded to allow when PACT is active).
        # Do NOT open a spawn window on "ask": the user may reject the prompt.
        asks = [d for d in visible if d.kind == "ask"]
        if asks:
            pending_steps = directives_to_inject_steps(visible)
            _enqueue_pending_safe(
                state_root, pending_session_id, pending_steps, stderr=err_stream
            )
            for shadowed in denials:
                _log_shadow_safe(
                    state_root,
                    hook_event=hook_event,
                    session_id=session_id,
                    directive=shadowed,
                    tool_name=native_tool,
                    stderr=err_stream,
                )
            result: dict[str, Any] = {"decision": "ask"}
            if asks[0].reason:
                cleaned_reason = _sanitize_reason(
                    asks[0].reason, bound=DENY_REASON_MAX_CHARS
                )
                if cleaned_reason:
                    result["reason"] = cleaned_reason
            return result, None

        # Allowed call: record spawn window if lead is invoking invoke_subagent or swarm(add),
        # queue advisories, and log shadowed denials.
        if is_lead_spawn:
            _record_spawn_window_safe(
                state_root,
                lead_session_id=raw_conv_for_role or session_id,
                project_dir=project_dir,
                agent_type=_unambiguous_spawn_agent_type(events),
                project_dir_rejected=project_dir_rejected,
                stderr=err_stream,
            )

        pending_steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(
            state_root, pending_session_id, pending_steps, stderr=err_stream
        )

        for shadowed in denials:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                tool_name=native_tool,
                stderr=err_stream,
            )

        return {"decision": "allow"}, None

    # ── PostToolUse ──────────────────────────────────────────────────────────
    if hook_event == "PostToolUse":
        if not _any_gate_active(config):
            return {}, None

        effective_payload, ident = resolve_effective_payload()

        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
        except Exception as exc:  # noqa: BLE001 -- PostToolUse fails open
            _stderr_log(err_stream, f"pact-antigravity: PostToolUse normalize error: {exc}")
            return {}, None

        # Extract child conversation UUIDs from parent PostToolUse(invoke_subagent|swarm(add))
        # result and upgrade antigravity-roles.json for lazy child re-resolution (F-08 / Probe D2).
        post_tool_call = payload.get("toolCall")
        post_native = (
            post_tool_call.get("name")
            if isinstance(post_tool_call, Mapping) and isinstance(post_tool_call.get("name"), str)
            else None
        )
        post_raw_args = (
            post_tool_call.get("args")
            if isinstance(post_tool_call, Mapping) and isinstance(post_tool_call.get("args"), Mapping)
            else {}
        )
        if (
            post_native in ("invoke_subagent", "swarm")
            and canonicalize_tool(post_native, post_raw_args) == "Agent"
            and any(event.kind == "tool.post" and event.actor.role == "lead" for event in events)
        ):
            _record_spawned_children_safe(
                state_root,
                root_session_id=(
                    raw_root_for_role
                    or raw_conv_for_role
                    or ident.root_session_id
                    or session_id
                ),
                child_specs=_extract_subagent_specs(post_raw_args),
                result_text=payload.get("result"),
                project_dir=project_dir,
                stderr=err_stream,
            )

        # Mirror newly spawned specialists BEFORE running PostToolUse hooks so
        # unmodified bootstrap_marker_writer observes `secretary` in members[] /
        # inboxes/ and stamps bootstrap-complete. Do NOT refresh the spawn window
        # post-completion so a finished subagent call cannot hijack a subsequent
        # top-level conversation in the same workspace.
        for event in events:
            _mirror_spawned_member(state_root, event, stderr=err_stream)

        try:
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- PostToolUse fails open
            _stderr_log(err_stream, f"pact-antigravity: PostToolUse evaluation error: {exc}")
            return {}, None

        turn_stop, turn_stop_mode = _extract_turn_stop(directives, config)
        _log_turn_stop_diagnostic(
            turn_stop, turn_stop_mode, hook_event=hook_event, stderr=err_stream
        )
        visible = visible_directives(directives, config)
        steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, pending_session_id, steps, stderr=err_stream)
        return {}, None

    # ── Stop ─────────────────────────────────────────────────────────────────
    if hook_event == "Stop":
        if not _any_gate_active(config):
            return {"decision": "allow"}, None

        continuation_active = payload.get("continuationActive") is True
        raw_reason = payload.get("terminationReason")
        termination_reason = raw_reason.strip() if isinstance(raw_reason, str) else ""
        effective_payload, _ident = resolve_effective_payload()
        try:
            events = adapter.normalize_events(
                effective_payload, default_role=config.default_role
            )
            directives = []
            for event in events:
                directives.extend(run_eval(event))
        except Exception as exc:  # noqa: BLE001 -- Stop fails open
            _stderr_log(err_stream, f"pact-antigravity: Stop evaluation error: {exc}")
            return {"decision": "allow"}, None

        turn_stop, turn_stop_mode = _extract_turn_stop(directives, config)
        _log_turn_stop_diagnostic(
            turn_stop, turn_stop_mode, hook_event=hook_event, stderr=err_stream
        )
        enforced_turn_stop = turn_stop if turn_stop_mode == "enforce" else None

        visible = visible_directives(directives, config)
        # Queue any inject/notify advisories emitted on Stop for the next invocation.
        steps = directives_to_inject_steps(visible)
        _enqueue_pending_safe(state_root, pending_session_id, steps, stderr=err_stream)

        if enforced_turn_stop is not None:
            return {"decision": "allow"}, None

        # Gate {"decision": "continue"} strictly on not continuationActive AND
        # terminationReason in ("", "NO_TOOL_CALL") (F-03 / Probe B).
        if continuation_active or termination_reason not in _STOP_CONTINUE_REASONS:
            return {"decision": "allow"}, None

        blocks = [d for d in visible if d.kind == "block"]
        enforced_block = next(
            (d for d in blocks if should_enforce(directive_gate(d), config)),
            None,
        )
        if enforced_block is not None:
            return (
                {
                    "decision": "continue",
                    "reason": _sanitize_reason(
                        enforced_block.reason,
                        bound=BLOCK_REASON_MAX_CHARS,
                        fallback="PACT requires continuation.",
                    ),
                },
                None,
            )

        for shadowed in blocks:
            _log_shadow_safe(
                state_root,
                hook_event=hook_event,
                session_id=session_id,
                directive=shadowed,
                stderr=err_stream,
            )
        return {"decision": "allow"}, None

    # Unknown / unsupported event -> safe empty protojson
    _stderr_log(
        err_stream, f"pact-antigravity: ignoring unsupported hookEventName {hook_event!r}"
    )
    return {}, None


def handle_hook_payload(
    payload: Mapping[str, Any],
    config: BridgeConfig,
    *,
    evaluator: Evaluator | None = None,
    stderr: TextIO | None = None,
) -> dict[str, Any]:
    """Process one Antigravity hook stdin JSON payload and return strict protojson."""
    err_stream = stderr if stderr is not None else sys.stderr
    result, ack_cb = _handle_hook_with_ack(
        payload, config, evaluator=evaluator, stderr=err_stream
    )
    if ack_cb is not None:
        try:
            ack_cb()
        except Exception as exc:  # noqa: BLE001 -- never discard result on best-effort ack failure
            _stderr_log(err_stream, f"pact-antigravity: post-stdout ack error: {exc}")
    return result


# ─── CLI entrypoint ──────────────────────────────────────────────────────────


_CLI_EVENT_HINTS: frozenset[str] = frozenset(
    {
        "SessionStart",
        "PreInvocation",
        "PostInvocation",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    }
)


class _BridgeArgumentParser(argparse.ArgumentParser):
    """ArgumentParser routing usage/errors to injected streams without touching sys.stderr (R9-N1)."""

    def __init__(
        self,
        *args: Any,
        out_stream: TextIO,
        err_stream: TextIO,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._out_stream = out_stream
        self._err_stream = err_stream

    def _print_message(self, message: str, file: Any = None) -> None:
        if not message:
            return
        if file is sys.stdout or file is self._out_stream:
            self._out_stream.write(message)
            self._out_stream.flush()
            return
        for line in message.splitlines():
            cleaned = sanitize_directive_text(
                _redact_secrets(line), bound=DENY_REASON_MAX_CHARS
            )
            if cleaned:
                _stderr_log(self._err_stream, cleaned)


def _build_cli_parser(
    *,
    out_stream: TextIO | None = None,
    err_stream: TextIO | None = None,
) -> argparse.ArgumentParser:
    parser = _BridgeArgumentParser(
        prog="pact-antigravity-hook",
        description="Run one Antigravity hooks.json event through the PACT harness.",
        allow_abbrev=False,
        out_stream=out_stream if out_stream is not None else sys.stdout,
        err_stream=err_stream if err_stream is not None else sys.stderr,
    )
    parser.add_argument("--config", metavar="PATH", help="path to pact-config.json")
    parser.add_argument("--plugin-root", metavar="DIR", help="override vendored PACT root")
    parser.add_argument("--state-root", metavar="DIR", help="override PACT state root")
    parser.add_argument("--python", metavar="PATH", help="override Python interpreter")
    parser.add_argument("--warm-socket", metavar="PATH", help="override warm worker socket path")
    parser.add_argument(
        "--event",
        metavar="NAME",
        help="optional Antigravity hookEventName hint for fail-closed stdin handling",
    )
    return parser


def _write_json_line(stream: TextIO, obj: Mapping[str, Any]) -> None:
    safe_obj = _scrub_json_surrogates(obj)
    line = json.dumps(safe_obj, ensure_ascii=False, separators=(",", ":")) + "\n"
    try:
        stream.write(line)
    except UnicodeEncodeError:
        ascii_line = (
            json.dumps(safe_obj, ensure_ascii=True, separators=(",", ":")) + "\n"
        )
        stream.write(ascii_line)
    stream.flush()


def _normalized_hook_event_name(payload: Mapping[str, Any]) -> str:
    raw = payload.get("hookEventName")
    return raw.strip() if isinstance(raw, str) else ""


def _prefix_indicates_pretooluse(prefix: str) -> bool:
    """Return True when the leading stdin prefix identifies a PreToolUse frame."""
    return bool(_PRETOOLUSE_HINT_RE.search(prefix))


def _prefix_indicates_stop(prefix: str) -> bool:
    """Return True when the leading stdin prefix identifies a Stop frame."""
    return bool(_STOP_HINT_RE.search(prefix))


def _empty_response_for(event_name: str) -> dict[str, Any]:
    """Return the safe empty protojson response for a hook event (R81-Cold-S1)."""
    if event_name in ("PreToolUse", "Stop"):
        return {"decision": "allow"}
    return {}


_CLI_VALUE_OPTIONS: dict[str, str] = {
    "--config": "config",
    "--plugin-root": "plugin_root",
    "--state-root": "state_root",
    "--python": "python",
    "--warm-socket": "warm_socket",
    "--event": "event",
}


_CLI_OVERRIDE_SPECS: dict[str, tuple[str, bool, bool, bool, bool]] = {
    "--state-root": ("state_root", True, True, False, True),
    "--warm-socket": ("warm_socket", True, True, True, True),
    "--plugin-root": ("plugin_root", True, True, False, True),
    "--python": ("python", False, False, False, False),
}


def _validate_cli_override_value(flag: str, raw_val: str) -> str | None:
    """Validate one CLI path/python override value; return error string or None."""
    spec = _CLI_OVERRIDE_SPECS.get(flag)
    if spec is None:
        return None
    label, reject_dots, reject_sym, reject_parent_sym, require_abs = spec
    try:
        _assert_no_control_chars_in_path(raw_val, label)
        if any(ch != " " and ch.isspace() for ch in raw_val):
            raise ValueError(
                f"{label} must not contain non-ASCII-space whitespace: {raw_val!r}"
            )
        if raw_val.strip():
            if flag == "--python":
                _normalize_python_setting(raw_val)
            else:
                _optional_path(
                    raw_val,
                    label,
                    reject_dot_segments=reject_dots,
                    reject_symlink=reject_sym,
                    reject_parent_symlink=reject_parent_sym,
                    require_absolute=require_abs,
                )
    except (OSError, ValueError, RuntimeError) as exc:
        return str(exc)
    return None


def _validate_cli_config_value(raw_val: str) -> str | None:
    """Validate one CLI ``--config`` path identically to ``load_bridge_config`` (R22-B1 / R50-C-S2 / COLD-R95-B2)."""
    if any(ch != " " and ch.isspace() for ch in raw_val):
        return (
            f"invalid --config path: config must not contain non-ASCII-space whitespace: {_scrub_json_surrogates(raw_val)!r}"
        )
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_val):
        return (
            f"invalid --config path: config must not contain lone UTF-16 surrogates: {_scrub_json_surrogates(raw_val)!r}"
        )
    if not raw_val.strip():
        return "missing or empty --config path"
    try:
        _assert_no_control_chars_in_path(raw_val, "config")
        expanded = _expand_path_strict(raw_val, label="config")
        expanded_str = str(expanded)
        _assert_no_control_chars_in_path(expanded_str, "config")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in expanded_str):
            return (
                f"invalid --config path: config must not contain lone UTF-16 surrogates: {_scrub_json_surrogates(expanded_str)!r}"
            )
        if any(ch != " " and ch.isspace() for ch in expanded_str):
            return (
                f"invalid --config path: config must not contain non-ASCII-space whitespace: {_scrub_json_surrogates(raw_val)!r}"
            )
        parent_str = str(expanded.parent)
        _assert_no_control_chars_in_path(parent_str, "config")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in parent_str):
            return (
                f"invalid --config path: config parent must not contain lone UTF-16 surrogates: {_scrub_json_surrogates(parent_str)!r}"
            )
        if any(ch != " " and ch.isspace() for ch in parent_str):
            return (
                f"invalid --config path: config parent must not contain non-ASCII-space whitespace: {_scrub_json_surrogates(parent_str)!r}"
            )
        if not _is_symlink_strict(expanded.parent):
            resolved_parent_str = str(_resolve_reject_eloop(expanded).parent)
            _assert_no_control_chars_in_path(resolved_parent_str, "config")
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in resolved_parent_str):
                return (
                    f"invalid --config path: config parent must not contain lone UTF-16 surrogates: {_scrub_json_surrogates(resolved_parent_str)!r}"
                )
            if any(ch != " " and ch.isspace() for ch in resolved_parent_str):
                return (
                    f"invalid --config path: config parent must not contain non-ASCII-space whitespace: {_scrub_json_surrogates(resolved_parent_str)!r}"
                )
    except (OSError, ValueError, RuntimeError) as exc:
        return f"invalid --config path: {_scrub_json_surrogates(str(exc))}"
    return None


@dataclass(frozen=True, slots=True)
class _CliArgvScan:
    """Single-pass strict scan result for Antigravity hook CLI argv (R11-B1 / R20-S3 / R22-B1 SSOT)."""

    found: dict[str, str | None]
    config_dangling: bool
    saw_help: bool
    has_error: bool
    override_error: str | None = None
    config_error: str | None = None


def _is_option_like_token(token: str, option_map: Mapping[str, str]) -> bool:
    if token in option_map or token.startswith("-"):
        return True
    return any(token.startswith(flag + "=") for flag in option_map)


def _scan_cli_argv(raw_argv: Sequence[str]) -> _CliArgvScan:
    """Single-pass strict scanner for Antigravity hook argv (F-25 / R9-B1 / R11-B1 / R20-S3 / R22-B1).

    Never consumes another option-like token starting with ``"-"`` as the value
    of a preceding option (e.g. ``--config --event PreToolUse``,
    ``--state-root --event PreToolUse``, ``--config --help``). Any dangling,
    empty/blank, unexpandable, or control-char-contaminated ``--config``
    anywhere in ``raw_argv`` (even if followed by ``--help`` or a later valid
    ``--config``) sets sticky ``config_dangling = True``, clears ``config``,
    records ``config_error``, and marks ``has_error = True``.
    Any dangling or invalid ``--state-root`` / ``--warm-socket`` / ``--plugin-root``
    / ``--python`` occurrence before ``"--"`` (even if shadowed by a later valid
    occurrence) sets sticky ``override_error`` and ``has_error = True`` so healthy
    ``run_cli_hook`` matches the pure-stdlib shim 1:1 even under ``mode="off"``.
    """
    found: dict[str, str | None] = {dest: None for dest in _CLI_VALUE_OPTIONS.values()}
    config_dangling = False
    config_error: str | None = None
    saw_help = False
    has_error = False
    override_error: str | None = None
    idx = 0
    total = len(raw_argv)
    while idx < total:
        token = raw_argv[idx]
        if token == "--":
            if idx + 1 < total:
                has_error = True
            break
        if token in ("-h", "--help"):
            saw_help = True
            idx += 1
            continue
        if token in _CLI_VALUE_OPTIONS:
            dest = _CLI_VALUE_OPTIONS[token]
            if idx + 1 < total and not _is_option_like_token(
                raw_argv[idx + 1], _CLI_VALUE_OPTIONS
            ):
                val = raw_argv[idx + 1]
                if dest == "config":
                    cfg_err = _validate_cli_config_value(val)
                    if cfg_err is not None:
                        config_dangling = True
                        found["config"] = None
                        has_error = True
                        if config_error is None:
                            config_error = cfg_err
                    elif not config_dangling:
                        found["config"] = val
                else:
                    found[dest] = val
                    err = _validate_cli_override_value(token, val)
                    if err is not None:
                        has_error = True
                        if override_error is None:
                            override_error = err
                idx += 2
                continue
            has_error = True
            if dest == "config":
                config_dangling = True
                found["config"] = None
                if config_error is None:
                    config_error = "missing or empty --config path"
            elif token in _CLI_OVERRIDE_SPECS and override_error is None:
                override_error = f"missing value for {token}"
            idx += 1
            continue
        matched_eq = False
        for flag, dest in _CLI_VALUE_OPTIONS.items():
            prefix = flag + "="
            if token.startswith(prefix):
                matched_eq = True
                val = token[len(prefix) :]
                if dest == "config":
                    cfg_err = _validate_cli_config_value(val)
                    if cfg_err is not None:
                        config_dangling = True
                        found["config"] = None
                        has_error = True
                        if config_error is None:
                            config_error = cfg_err
                    elif not config_dangling:
                        found["config"] = val
                else:
                    found[dest] = val
                    err = _validate_cli_override_value(flag, val)
                    if err is not None:
                        has_error = True
                        if override_error is None:
                            override_error = err
                break
        if not matched_eq:
            has_error = True
        idx += 1

    if config_dangling:
        found["config"] = None
    return _CliArgvScan(
        found=found,
        config_dangling=config_dangling,
        saw_help=saw_help,
        has_error=has_error,
        override_error=override_error,
        config_error=config_error,
    )


def is_clean_hook_help_request(raw_argv: Sequence[str]) -> bool:
    """Return True iff ``raw_argv`` requests ``-h``/``--help`` with zero CLI option errors (R11-B1)."""
    scan = _scan_cli_argv(raw_argv)
    return bool(scan.saw_help and not scan.has_error)


def _extract_pre_parse_hints(
    raw_argv: Sequence[str], *, event_hint: str | None = None
) -> tuple[str, argparse.Namespace]:
    """Scan ``raw_argv`` before argparse runs so errors and malformed help fail closed (F-25 / R9-B1 / R11-B1 / R20-S3 / R22-B1)."""
    scan = _scan_cli_argv(raw_argv)
    ns_dict: dict[str, Any] = dict(scan.found)
    ns_dict["config_dangling"] = scan.config_dangling
    ns_dict["config_error"] = scan.config_error
    ns_dict["saw_help"] = scan.saw_help
    ns_dict["has_error"] = scan.has_error
    ns_dict["override_error"] = scan.override_error

    raw_hint = event_hint if event_hint is not None else scan.found["event"]
    resolved_hint = (
        raw_hint.strip() if isinstance(raw_hint, str) and raw_hint.strip() else ""
    )
    return resolved_hint, argparse.Namespace(**ns_dict)


def _peek_event_hint_from_stdin(
    in_stream: TextIO, *, stdin_explicit: bool
) -> str:
    """Safely peek bounded stdin on argparse failure to infer PreToolUse / Stop (R9-B1)."""
    if not stdin_explicit:
        try:
            if in_stream.isatty():
                return ""
        except Exception:  # noqa: BLE001 -- defensive against custom stream objects
            pass

    raw_buf = getattr(in_stream, "buffer", None)
    text_for_json: str | None = None
    head_prefix = ""
    if raw_buf is not None and callable(getattr(raw_buf, "read", None)):
        try:
            raw_bytes = raw_buf.read(MAX_STDIN_BYTES + 1)
        except OSError:
            return ""
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raw_bytes = str(raw_bytes).encode("utf-8", errors="replace")
        head_prefix = bytes(raw_bytes[:_STDIN_PREFIX_BYTES]).decode(
            "utf-8", errors="replace"
        )
        if len(raw_bytes) <= MAX_STDIN_BYTES:
            text_for_json = bytes(raw_bytes).decode("utf-8", errors="replace")
    else:
        try:
            raw_text = in_stream.read(MAX_STDIN_BYTES + 1)
        except (OSError, UnicodeError, ValueError):
            return ""
        if not isinstance(raw_text, str):
            raw_text = str(raw_text)
        head_prefix = raw_text[:_STDIN_PREFIX_BYTES]
        if len(raw_text) <= MAX_STDIN_BYTES:
            text_for_json = raw_text

    if text_for_json and text_for_json.strip():
        try:
            parsed = json.loads(text_for_json)
        except (ValueError, RecursionError):
            parsed = None
        if isinstance(parsed, dict):
            ev_name = _normalized_hook_event_name(parsed)
            if ev_name:
                return ev_name

    if _prefix_indicates_pretooluse(head_prefix):
        return "PreToolUse"
    if _prefix_indicates_stop(head_prefix):
        return "Stop"
    return ""


def _resolve_cli_override(
    cli_value: Any, base_value: Any, *, label: str
) -> Any:
    """Resolve one CLI path/python override, preserving valid POSIX trailing spaces."""
    if cli_value is None:
        return base_value
    raw_text = str(cli_value)
    _assert_no_control_chars_in_path(raw_text, label)
    if any(ch != " " and ch.isspace() for ch in raw_text):
        raise ValueError(
            f"{label} must not contain non-ASCII-space whitespace: {raw_text!r}"
        )
    if not raw_text.strip():
        return base_value
    return raw_text


def _load_effective_config(args: argparse.Namespace) -> BridgeConfig:
    if getattr(args, "config_dangling", False):
        raise ValueError(
            str(getattr(args, "config_error", None) or "missing or empty --config path")
        )
    override_err = getattr(args, "override_error", None)
    if override_err:
        raise ValueError(str(override_err))
    if args.config is not None:
        if not isinstance(args.config, str) or not args.config.strip():
            raise ValueError("empty --config path")
        base = load_bridge_config(args.config)
    else:
        base = BridgeConfig()
    return BridgeConfig(
        mode=base.mode,
        enforce_gates=base.enforce_gates,
        gates=base.gates,
        default_role=base.default_role,
        plugin_root=_resolve_cli_override(
            args.plugin_root, base.plugin_root, label="plugin_root"
        ),
        state_root=_resolve_cli_override(
            args.state_root, base.state_root, label="state_root"
        ),
        python=_resolve_cli_override(args.python, base.python, label="python"),
        warm_socket=_resolve_cli_override(
            args.warm_socket, base.warm_socket, label="warm_socket"
        ),
        warm_worker=base.warm_worker,
        config_dir=base.config_dir,
    )


def _emit_pretooluse_stdin_failure(
    args: argparse.Namespace,
    reason_detail: str,
    *,
    out_stream: TextIO,
    err_stream: TextIO,
) -> int:
    """Emit fail-closed deny on PreToolUse stdin failures whenever any gate is enforced."""
    try:
        config = _load_effective_config(args)
    except Exception as exc:  # noqa: BLE001 -- fail closed on any config/recursion error
        _stderr_log(err_stream, f"pact-antigravity: configuration error: {exc}")
        exc_text = str(exc)
        reason_text = (
            f"PACT harness unavailable: {reason_detail}"
            if exc_text == reason_detail
            else f"PACT harness unavailable: {reason_detail} ({exc_text})"
        )
        _write_json_line(
            out_stream,
            {
                "decision": "deny",
                "reason": _sanitize_reason(
                    reason_text,
                    fallback="PACT harness unavailable.",
                ),
            },
        )
        return 0
    if any_gate_enforced(config) or should_enforce(HARNESS_FAILURE_RULE, config):
        _write_json_line(
            out_stream,
            {
                "decision": "deny",
                "reason": _sanitize_reason(
                    f"PACT harness unavailable: {reason_detail}",
                    fallback="PACT harness unavailable.",
                ),
            },
        )
        return 0
    _write_json_line(out_stream, {"decision": "allow"})
    return 0


def run_cli_hook(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    event_hint: str | None = None,
) -> int:
    """CLI entrypoint for Antigravity hooks.json command handlers.

    Reads one bounded JSON hook payload from ``stdin``, evaluates it through the
    bridge, writes strict single-line protojson to ``stdout``, and returns 0 so
    Antigravity applies explicit decisions rather than failing open on non-zero
    exit codes. When ``PreToolUse`` is identified via ``event_hint`` / ``--event``
    or the leading stdin prefix, oversized or malformed stdin fails closed with
    ``{"decision": "deny", ...}`` whenever any gate is enforced.
    """
    in_stream = stdin if stdin is not None else sys.stdin
    out_stream = stdout if stdout is not None else sys.stdout
    err_stream = stderr if stderr is not None else sys.stderr

    raw_argv = list(sys.argv[1:] if argv is None else argv)
    pre_event_hint, pre_hint_ns = _extract_pre_parse_hints(
        raw_argv, event_hint=event_hint
    )

    if (
        pre_hint_ns.config_dangling
        or pre_hint_ns.override_error
        or (pre_hint_ns.saw_help and pre_hint_ns.has_error)
    ):
        detail = (
            str(
                getattr(pre_hint_ns, "config_error", None)
                or "missing or empty --config path"
            )
            if pre_hint_ns.config_dangling
            else (
                str(pre_hint_ns.override_error)
                if pre_hint_ns.override_error
                else "invalid hook arguments"
            )
        )
        _stderr_log(err_stream, f"pact-antigravity: {detail}")
        effective_pre_event = pre_event_hint
        if effective_pre_event not in _CLI_EVENT_HINTS:
            peeked_event = _peek_event_hint_from_stdin(
                in_stream, stdin_explicit=stdin is not None
            )
            if peeked_event:
                effective_pre_event = peeked_event
        if effective_pre_event == "PreToolUse":
            return _emit_pretooluse_stdin_failure(
                pre_hint_ns,
                detail,
                out_stream=out_stream,
                err_stream=err_stream,
            )
        _write_json_line(out_stream, _empty_response_for(effective_pre_event))
        return 0

    parser = _build_cli_parser(out_stream=out_stream, err_stream=err_stream)
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        if code == 0:
            return 0
        effective_pre_event = pre_event_hint
        if effective_pre_event not in _CLI_EVENT_HINTS:
            peeked_event = _peek_event_hint_from_stdin(
                in_stream, stdin_explicit=stdin is not None
            )
            if peeked_event:
                effective_pre_event = peeked_event
        if effective_pre_event == "PreToolUse":
            return _emit_pretooluse_stdin_failure(
                pre_hint_ns,
                "invalid hook arguments",
                out_stream=out_stream,
                err_stream=err_stream,
            )
        _write_json_line(out_stream, _empty_response_for(effective_pre_event))
        return 0

    setattr(args, "config_dangling", bool(getattr(pre_hint_ns, "config_dangling", False)))
    setattr(args, "config_error", getattr(pre_hint_ns, "config_error", None))
    setattr(args, "override_error", getattr(pre_hint_ns, "override_error", None))

    raw_hint = event_hint if event_hint is not None else getattr(args, "event", None)
    resolved_event_hint = (
        raw_hint.strip() if isinstance(raw_hint, str) and raw_hint.strip() else ""
    )

    def _effective_non_pretool_event(prefix: str) -> str:
        if resolved_event_hint in _CLI_EVENT_HINTS:
            return resolved_event_hint
        if _prefix_indicates_stop(prefix):
            return "Stop"
        return resolved_event_hint

    raw_buf = getattr(in_stream, "buffer", None)
    if raw_buf is not None and callable(getattr(raw_buf, "read", None)):
        try:
            raw_bytes = raw_buf.read(MAX_STDIN_BYTES + 1)
        except OSError as exc:
            detail = f"stdin read error: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if resolved_event_hint == "PreToolUse":
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, _empty_response_for(resolved_event_hint))
            return 0
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raw_bytes = str(raw_bytes).encode("utf-8", errors="replace")
        head_prefix = bytes(raw_bytes[:_STDIN_PREFIX_BYTES]).decode(
            "utf-8", errors="replace"
        )
        is_pretooluse_hint = resolved_event_hint == "PreToolUse" or (
            resolved_event_hint not in _CLI_EVENT_HINTS
            and _prefix_indicates_pretooluse(head_prefix)
        )
        if len(raw_bytes) > MAX_STDIN_BYTES:
            detail = f"stdin payload exceeds {MAX_STDIN_BYTES} bytes"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0
        try:
            raw_stdin = bytes(raw_bytes).decode("utf-8")
        except UnicodeError as exc:
            detail = f"invalid UTF-8 in stdin payload: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0
    else:
        try:
            raw_stdin = in_stream.read(MAX_STDIN_BYTES + 1)
        except (OSError, UnicodeError) as exc:
            detail = f"stdin read error: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if resolved_event_hint == "PreToolUse":
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(out_stream, _empty_response_for(resolved_event_hint))
            return 0

        head_prefix = raw_stdin[:_STDIN_PREFIX_BYTES]
        is_pretooluse_hint = resolved_event_hint == "PreToolUse" or (
            resolved_event_hint not in _CLI_EVENT_HINTS
            and _prefix_indicates_pretooluse(head_prefix)
        )

        try:
            encoded_len = len(raw_stdin.encode("utf-8"))
        except UnicodeError as exc:
            detail = f"invalid UTF-8 in stdin payload: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0

        if len(raw_stdin) > MAX_STDIN_BYTES or encoded_len > MAX_STDIN_BYTES:
            detail = f"stdin payload exceeds {MAX_STDIN_BYTES} bytes"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0

    if not raw_stdin.strip():
        if resolved_event_hint == "PreToolUse":
            detail = "empty PreToolUse stdin payload"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            return _emit_pretooluse_stdin_failure(
                args, detail, out_stream=out_stream, err_stream=err_stream
            )
        if resolved_event_hint == "Stop":
            _write_json_line(out_stream, _empty_response_for("Stop"))
            return 0
        payload: Any = {}
    else:
        try:
            payload = json.loads(raw_stdin)
        except (ValueError, RecursionError) as exc:
            detail = f"malformed stdin JSON: {exc}"
            _stderr_log(err_stream, f"pact-antigravity: {detail}")
            if is_pretooluse_hint:
                return _emit_pretooluse_stdin_failure(
                    args, detail, out_stream=out_stream, err_stream=err_stream
                )
            _write_json_line(
                out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
            )
            return 0

    if not isinstance(payload, dict):
        detail = "stdin payload must be a JSON object"
        _stderr_log(err_stream, f"pact-antigravity: {detail}")
        if is_pretooluse_hint:
            return _emit_pretooluse_stdin_failure(
                args, detail, out_stream=out_stream, err_stream=err_stream
            )
        _write_json_line(
            out_stream, _empty_response_for(_effective_non_pretool_event(head_prefix))
        )
        return 0

    payload_hook_event = _normalized_hook_event_name(payload)
    if resolved_event_hint == "PreToolUse" and payload_hook_event != "PreToolUse":
        detail = (
            "missing hookEventName in PreToolUse stdin payload"
            if not payload_hook_event
            else f"mismatched hookEventName {payload_hook_event!r} for PreToolUse hook"
        )
        _stderr_log(err_stream, f"pact-antigravity: {detail}")
        return _emit_pretooluse_stdin_failure(
            args, detail, out_stream=out_stream, err_stream=err_stream
        )
    hook_event = payload_hook_event or resolved_event_hint

    try:
        config = _load_effective_config(args)
    except Exception as exc:  # noqa: BLE001 -- fail closed on PreToolUse config/recursion error
        _stderr_log(err_stream, f"pact-antigravity: configuration error: {exc}")
        if hook_event == "PreToolUse":
            _write_json_line(
                out_stream,
                {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        f"PACT harness unavailable: {exc}",
                        fallback="PACT harness unavailable.",
                    ),
                },
            )
        else:
            _write_json_line(out_stream, _empty_response_for(hook_event))
        return 0

    ack_cb: Callable[[], None] | None = None
    try:
        result, ack_cb = _handle_hook_with_ack(
            payload, config, stderr=err_stream, event_hint=hook_event
        )
    except Exception as exc:  # noqa: BLE001 -- top-level fail-closed safety net
        _stderr_log(err_stream, f"pact-antigravity: unexpected bridge error: {exc}")
        if hook_event == "PreToolUse":
            if should_enforce(HARNESS_FAILURE_RULE, config):
                result = {
                    "decision": "deny",
                    "reason": _sanitize_reason(
                        f"PACT harness unavailable: {exc}",
                        fallback="PACT harness unavailable.",
                    ),
                }
            else:
                result = {"decision": "allow"}
        else:
            result = _empty_response_for(hook_event)
    _write_json_line(out_stream, result)
    if ack_cb is not None:
        try:
            ack_cb()
        except Exception as exc:  # noqa: BLE001 -- never emit a second JSON line after stdout flush
            _stderr_log(err_stream, f"pact-antigravity: post-stdout ack error: {exc}")
    return 0


#: Public non-underscored aliases for cross-package callers (ARC-S2); keep
#: `_`-prefixed names exported above for backward compatibility.
assert_no_control_chars_in_path = _assert_no_control_chars_in_path
assert_no_dot_segments = _assert_no_dot_segments
optional_path = _optional_path


__all__ = [
    "ACTIVATION_FILENAME",
    "DEFAULT_ENFORCE_GATES",
    "DEFAULT_MODE",
    "DEFAULT_ROLE",
    "DEFAULT_ROLES",
    "DEFAULT_SPAWN_WINDOW_SECONDS",
    "DEFAULT_WARM_TIMEOUT_S",
    "GATE_MODES",
    "HARNESS_FAILURE_RULE",
    "INCOMPATIBLE_ENFORCE_GATES",
    "LEGACY_PROJECTION_LOCK_FILENAME",
    "MATRIX_GATE_IDS",
    "MAX_CONFIG_BYTES",
    "MAX_PENDING_QUEUE_FILE_BYTES",
    "MAX_QUEUE_BYTES",
    "MAX_QUEUE_STEPS",
    "MAX_ROLES_ENTRIES",
    "MAX_SHADOW_LOG_BYTES",
    "MAX_SHADOW_REASON_CHARS",
    "MAX_STDIN_BYTES",
    "MIRRORED_BY_TAG",
    "PENDING_LOCK_FILENAME",
    "PENDING_PREFIX",
    "POST_INVOCATION_TERMINATION_BEHAVIORS",
    "PRE_INVOCATION_TERMINATION_BEHAVIORS",
    "PRE_TOOL_WARM_TIMEOUT_S",
    "ROLES_FILENAME",
    "SHADOW_LOG_FILENAME",
    "WARM_ENV_VAR",
    "WARM_IDLE_TIMEOUT_S",
    "WARM_SOCKET_FILENAME",
    "WARM_SPAWN_TIMEOUT_S",
    "WARM_STALE_WAIT_S",
    "WARM_START_LOCK_FILENAME",
    "AntigravityBridgeError",
    "BridgeConfig",
    "BridgeConfigFieldError",
    "UnsafeStatePathError",
    "any_gate_enforced",
    "append_shadow_log",
    "assert_no_control_chars_in_path",
    "assert_no_dot_segments",
    "assert_safe_regular_state_file",
    "claim_lead_role",
    "default_antigravity_socket_path",
    "directive_gate",
    "directives_to_inject_steps",
    "drain_pending_steps",
    "enqueue_pending_steps",
    "ensure_team",
    "handle_hook_payload",
    "harness_state_dir",
    "is_clean_hook_help_request",
    "load_bridge_config",
    "mode_of",
    "optional_path",
    "parse_bridge_config",
    "pending_queue_path",
    "record_spawn_window",
    "record_spawned_children",
    "record_team_member",
    "resolve_conversation_role",
    "resolve_session_team_name",
    "roles_state_path",
    "run_cli_hook",
    "should_enforce",
    "team_name_for_session",
    "validate_warm_socket",
    "visible_directives",
    "write_activation_record",
]
