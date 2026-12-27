"""Per-conversation role pinning, child-UUID persona resolution, and bootstrap triggers.

Location: python/src/pact_harness/adapters/_antigravity_roles.py
Summary: Persists deterministic rootConversationId teammate pinning, parses
         parent PostToolUse(invoke_subagent/swarm) child conversation IDs with
         Lead-Authoritative Spec Identity matching, manages legacy spawn-window
         fallbacks, and detects Claim-on-Bootstrap prompt/read triggers.
Used by: adapters/antigravity_bridge.py (and re-exported for unit tests).
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..errors import PactHarnessError
from ..mcp.board import is_lead_impersonating_value
from ..paths import (
    is_symlink_strict,
    plugin_dir,
    resolve_plugin_root,
    resolve_reject_eloop,
    resolve_safe_home,
)
from .antigravity import (
    LEAD_AGENT_TYPE,
    TEAMMATE_FALLBACK_AGENT_TYPE,
    _extract_conversation_leaf,
    conversation_ids_differ,
    normalize_tool_arguments,
    resolve_frame_project_dir,
    sanitize_session_id,
)
from ._antigravity_config import (
    DEFAULT_ROLE,
    DEFAULT_SPAWN_WINDOW_SECONDS,
    MAX_CONFIG_BYTES,
    MAX_ROLES_ENTRIES,
    ROLES_FILENAME,
    _BOOTSTRAP_PROMPT_RE,
    _BOOTSTRAP_SKILL_NAMES,
    _CANONICAL_UUID_RE,
    _NON_CHILD_ID_PLACEHOLDERS,
    _SECRETARY_AGENT_TYPE,
    _SECRETARY_MEMBER_NAME,
    _SPAWN_CHILD_JSON_ID_RE,
    _SPAWN_CHILD_TEXT_ID_RE,
    _SPAWN_ENVELOPE_LINE_RE,
    _TEXT_CHILD_ID_SHAPE_RE,
    _expand_path_strict,
    _is_synthetic_session_key,
    _normalize_member_name,
    _resolve_override,
    _role_session_key,
    _sanitize_project_dir,
    _strip_pact_namespace,
)
from ._antigravity_state import (
    _assert_safe_regular_state_file,
    _exclusive_file_lock,
    _read_json_safe,
    _resolve_os_root_prefix,
    _safe_dir_fd,
    _write_json_atomic_safe,
    harness_state_dir,
)


# ─── Per-conversation role pinning & spawn-window state (BLK-12) ─────────────


def roles_state_path(state_root: Path) -> Path:
    """Path to ``antigravity-roles.json`` under ``<state_root>/pact-harness/``."""
    return harness_state_dir(state_root) / ROLES_FILENAME


def _roles_lock_path(state_root: Path) -> Path:
    return harness_state_dir(state_root) / f".{ROLES_FILENAME}.lock"


def _normalize_project_key(project_dir: str | None) -> str | None:
    """Return a canonicalized, validated absolute project key without unsafe controls/surrogates, ``..``, or symlink loops (COLD-R121-S1)."""
    sanitized = _sanitize_project_dir(project_dir)
    if sanitized is None:
        return None
    try:
        resolved = resolve_reject_eloop(Path(sanitized))
    except (OSError, RuntimeError, ValueError):
        return None
    return _sanitize_project_dir(str(resolved))


def _project_dir_was_supplied(project_dir: Any) -> bool:
    """Return True when caller supplied a non-empty ``project_dir`` (including whitespace/non-str) (R122-SEC-H1)."""
    return project_dir is not None and (not isinstance(project_dir, str) or bool(project_dir))


def _projects_match(window_project: str | None, incoming_project: str | None) -> bool:
    """Match when projects agree or either side is unscoped."""
    if not window_project or not incoming_project:
        return True
    return window_project == incoming_project


def _empty_roles_state() -> dict[str, Any]:
    return {"schemaVersion": 1, "sessions": {}, "spawnWindows": []}


def _load_roles_state_locked(
    path: Path, *, dir_fd: int | None = None
) -> dict[str, Any]:
    try:
        st = (
            os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
            if dir_fd is not None
            else os.lstat(path)
        )
    except FileNotFoundError:
        return _empty_roles_state()
    _assert_safe_regular_state_file(st, "roles state file", path)
    data = _read_json_safe(path, max_bytes=MAX_CONFIG_BYTES, dir_fd=dir_fd)
    if not isinstance(data, dict):
        return _empty_roles_state()
    sessions = data.get("sessions")
    windows = data.get("spawnWindows")
    return {
        "schemaVersion": 1,
        "sessions": dict(sessions) if isinstance(sessions, dict) else {},
        "spawnWindows": list(windows) if isinstance(windows, list) else [],
    }


def _finite_number(value: Any) -> float | None:
    """Return finite ``float(value)`` for non-bool int/float JSON values, else ``None``."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except OverflowError:
        return None
    return num if math.isfinite(num) else None


def _session_updated_at(item: tuple[str, dict[str, Any]]) -> float:
    updated = _finite_number(item[1].get("updatedAt"))
    return updated if updated is not None else float("-inf")


def _prune_roles_state(state: dict[str, Any], now: float) -> None:
    windows: list[dict[str, Any]] = []
    for win in state.get("spawnWindows", []):
        if not isinstance(win, dict):
            continue
        until = _finite_number(win.get("until"))
        if (
            until is not None
            and until >= now
            and isinstance(win.get("leadSessionId"), str)
            and win["leadSessionId"]
        ):
            windows.append(win)
    state["spawnWindows"] = windows[-32:]

    sessions = state.get("sessions")
    if isinstance(sessions, dict) and len(sessions) > MAX_ROLES_ENTRIES:
        ordered = sorted(
            (
                (sid, entry)
                for sid, entry in sessions.items()
                if isinstance(sid, str) and isinstance(entry, dict)
            ),
            key=_session_updated_at,
            reverse=True,
        )
        state["sessions"] = dict(ordered[:MAX_ROLES_ENTRIES])


def _sanitize_teammate_agent_type(value: Any) -> str | None:
    """Return a safe non-lead specialist agentType, or None if absent/lead-typed."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or is_lead_impersonating_value(cleaned):
        return None
    return cleaned


@dataclass(frozen=True, slots=True)
class _ResolvedIdentity:
    """Internal resolved actor identity for one hook invocation.

    ``root_session_id`` always carries the contract/board/team session ID
    (``sanitize_session_id``), whereas ``root_role_key`` carries the
    collision-resistant ``antigravity-roles.json`` key (``_role_session_key``).
    ``project_dir`` carries the persisted root/spawn project directory from
    ``antigravity-roles.json`` so worktree/subdirectory teammates can fall back
    to their parent's board and session context cleanly (R36-S2).
    """

    role: str
    agent_type: str | None = None
    agent_name: str | None = None
    agent_name_source: str | None = None
    root_session_id: str | None = None
    root_role_key: str | None = None
    project_dir: str | None = None
    bootstrapped: bool = False
    resolved: bool = True
    identity_source: str = "direct"


def _entry_root_role_key(entry: Mapping[str, Any]) -> str | None:
    raw = entry.get("rootRoleKey") or entry.get("rootSessionId") or entry.get("leadSessionId")
    if isinstance(raw, str) and raw.strip():
        key = _role_session_key(raw)
        if not _is_synthetic_session_key(raw, key):
            return key
    return None


def _entry_root_session_id(entry: Mapping[str, Any]) -> str | None:
    raw = entry.get("rootSessionId") or entry.get("leadSessionId")
    if isinstance(raw, str) and raw.strip():
        key = _role_session_key(raw)
        if not _is_synthetic_session_key(raw, key):
            return sanitize_session_id(raw)
    return None


def _window_lead_role_key(win: Mapping[str, Any]) -> str | None:
    raw = win.get("leadRoleKey") or win.get("leadSessionId")
    if isinstance(raw, str) and raw.strip():
        return _role_session_key(raw)
    return None


_AGENT_NAME_SOURCES: frozenset[str] = frozenset(
    {"explicit", "explicit_blocked", "role", "default_secretary"}
)


_PERSISTED_IDENTITY_SOURCES: frozenset[str] = frozenset(
    {"lead_claim", "post_tool_use", "spawn_window", "placeholder", "unresolved"}
)


_AUTHORITATIVE_PROFILE_DRAIN_SOURCES: frozenset[str] = frozenset(
    {"post_tool_use", "stdin_explicit", "direct"}
)


def _sanitize_agent_name_source(value: Any) -> str | None:
    """Return a valid ``agentNameSource`` provenance tag, or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if cleaned in _AGENT_NAME_SOURCES else None


def _sanitize_persisted_identity_source(value: Any) -> str | None:
    """Return a valid persisted ``identitySource`` tag, or None (R47-C-B1/R47-C-B2)."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned if cleaned in _PERSISTED_IDENTITY_SOURCES else None


def _is_lead_impersonating_name(value: Any) -> bool:
    """Return True if ``value`` impersonates a lead persona across NFKC/namespace/slug forms (R52 Cluster A SSOT)."""
    return is_lead_impersonating_value(value)


def _sanitize_teammate_agent_name(value: Any) -> str | None:
    """Return a safe non-lead teammate display/member name for hook projection, or None."""
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned or is_lead_impersonating_value(cleaned):
        return None
    return cleaned


def _read_persisted_teammate_identity(
    existing: Mapping[str, Any] | None,
) -> tuple[str | None, str | None, str | None, bool]:
    """Return ``(agent_type, agent_name, agent_name_source, blocked)`` for a persisted teammate record (R52-C-B2 SSOT).

    Inspects raw persisted ``agentType`` and ``agentName`` with ``is_lead_impersonating_value``
    BEFORE sanitizing so tampered on-disk lead-impersonating values fail closed with
    ``blocked=True`` and ``agent_name_source="explicit_blocked"`` instead of degrading
    into ``TEAMMATE_FALLBACK_AGENT_TYPE`` or unique-profile fallback.
    """
    if not isinstance(existing, Mapping):
        return None, None, None, False
    raw_stored_type = existing.get("agentType")
    raw_stored_name = existing.get("agentName")
    raw_stored_source = _sanitize_agent_name_source(existing.get("agentNameSource"))
    stored_type_blocked = is_lead_impersonating_value(raw_stored_type)
    stored_name_blocked = is_lead_impersonating_value(raw_stored_name)
    blocked = (
        stored_type_blocked
        or stored_name_blocked
        or raw_stored_source == "explicit_blocked"
    )
    if blocked:
        safe_type = (
            None if stored_type_blocked else _sanitize_teammate_agent_type(raw_stored_type)
        )
        return safe_type, None, "explicit_blocked", True
    agent_type = _sanitize_teammate_agent_type(raw_stored_type)
    agent_name = _sanitize_teammate_agent_name(raw_stored_name)
    agent_name_source = raw_stored_source if agent_name is not None else None
    return agent_type, agent_name, agent_name_source, False


@dataclass(frozen=True, slots=True)
class _SpawnedChildSlot:
    """One extracted spawn result entry carrying optional explicit identity metadata (R40-C-S1 / R44-C-B1 / R52-C-B1)."""

    child_id: str | None
    agent_name: str | None = None
    agent_type: str | None = None
    structured: bool = False
    from_prose_fallback: bool = False
    name_blocked: bool = False
    type_blocked: bool = False


def _result_type_and_name(
    mapping: Mapping[str, Any],
) -> tuple[str | None, str | None, bool, bool]:
    """Extract sanitized ``(agent_type, agent_name, name_blocked, type_blocked)`` from a structured spawn result mapping."""
    raw_type = _first_nonblank(
        mapping,
        ("TypeName", "typeName", "subagent_type", "type_name", "agentType", "agent_type"),
    )
    type_blocked = bool(raw_type is not None and is_lead_impersonating_value(raw_type))
    agent_type = None if type_blocked else _sanitize_teammate_agent_type(raw_type)
    raw_explicit = _first_nonblank(mapping, ("Name", "name", "agentName", "agent_name"))
    if raw_explicit is not None:
        if is_lead_impersonating_value(raw_explicit):
            return agent_type, None, True, type_blocked
        return agent_type, raw_explicit.strip(), False, type_blocked
    raw_role = _first_nonblank(mapping, ("Role", "role"))
    if raw_role is not None and is_lead_impersonating_value(raw_role):
        return agent_type, None, True, type_blocked
    if (
        agent_type is not None
        and _strip_pact_namespace(agent_type).strip().lower() == _SECRETARY_AGENT_TYPE
    ):
        return agent_type, _SECRETARY_MEMBER_NAME, False, type_blocked
    if raw_role is not None:
        return agent_type, raw_role.strip(), False, type_blocked
    return agent_type, None, False, type_blocked


def _extract_spawned_child_slots(
    result_value: Any, *, exclude_id: str | None = None, _depth: int = 0
) -> list[_SpawnedChildSlot]:
    """Extract child spawn entries with optional explicit identity metadata from PostToolUse results.

    Carries optional structured ``agent_name`` / ``agent_type`` hints and distinguishes
    Tier 2 prose regex fallback entries (``from_prose_fallback=True``) from explicit
    Tier 1a/1b/1c host outputs so ``record_spawned_children()`` can enforce strict
    explicit-only matching on heterogeneous multi-spec batches (S5 Option A / R44-C-B1).
    """
    exclude_key = _role_session_key(exclude_id) if exclude_id else None

    def _classify_candidate(raw: str) -> tuple[str | None, bool]:
        """Return ``(valid_child_key, is_excluded_slot)`` for one raw ID string (R37-S1)."""
        raw_clean = raw.strip()
        if not raw_clean:
            return None, False
        raw_leaf = _extract_conversation_leaf(raw_clean)
        if (
            raw_clean.lower() in _NON_CHILD_ID_PLACEHOLDERS
            or raw_leaf.lower() in _NON_CHILD_ID_PLACEHOLDERS
        ):
            return None, False
        child_key = _role_session_key(raw_clean)
        if not child_key or child_key.lower() in _NON_CHILD_ID_PLACEHOLDERS:
            return None, False
        if exclude_key is not None and child_key == exclude_key:
            return None, True
        return child_key, False

    def _filter_flat_candidates(
        raw_candidates: Sequence[str], *, from_prose_fallback: bool = False
    ) -> list[_SpawnedChildSlot]:
        ordered: list[_SpawnedChildSlot] = []
        for raw in raw_candidates:
            child_key, _ = _classify_candidate(raw)
            if child_key is None:
                continue
            ordered.append(
                _SpawnedChildSlot(
                    child_id=child_key,
                    structured=False,
                    from_prose_fallback=from_prose_fallback,
                )
            )
        return ordered

    def _collect_from_mapping(
        obj: Mapping[str, Any],
        dest: list[_SpawnedChildSlot],
        *,
        depth: int = 0,
        emit_empty_slot: bool = False,
    ) -> bool:
        # Inspect nested child containers first (R36-S1 / R37-S1 / R40-C-S1): buffer
        # nested slots and only commit them (suppressing outer wrapper IDs) when at
        # least one nested container carried a valid or excluded ID slot.
        nested_saw_id_slot = False
        nested_slots: list[_SpawnedChildSlot] = []
        if depth + 1 < 8:
            for list_key in ("subagents", "Subagents", "workers", "agents"):
                nested = obj.get(list_key)
                if isinstance(nested, list):
                    key_slots: list[_SpawnedChildSlot] = []
                    if _collect_from_json_value(
                        nested, key_slots, depth=depth + 1, allow_bare_uuid_str=True
                    ):
                        nested_slots.extend(key_slots)
                        nested_saw_id_slot = True
        if nested_saw_id_slot:
            dest.extend(nested_slots)
            return True
        # On a leaf child object, emit at most ONE slot in priority order so multi-ID
        # dicts never shift slots, while tracking excluded/failed slots cleanly.
        res_type, res_name, res_name_blocked, res_type_blocked = _result_type_and_name(obj)
        saw_excluded = False
        for key in (
            "childConversationId",
            "child_conversation_id",
            "conversationId",
            "conversation_id",
            "sessionId",
            "session_id",
            "agent_id",
        ):
            val = obj.get(key)
            if isinstance(val, str):
                valid_key, is_excluded = _classify_candidate(val)
                if valid_key is not None:
                    dest.append(
                        _SpawnedChildSlot(
                            child_id=valid_key,
                            agent_name=res_name,
                            agent_type=res_type,
                            structured=True,
                            name_blocked=res_name_blocked,
                            type_blocked=res_type_blocked,
                        )
                    )
                    return True
                if is_excluded:
                    saw_excluded = True
        if emit_empty_slot:
            dest.append(
                _SpawnedChildSlot(
                    child_id=None,
                    agent_name=res_name,
                    agent_type=res_type,
                    structured=True,
                    name_blocked=res_name_blocked,
                    type_blocked=res_type_blocked,
                )
            )
        return saw_excluded

    def _collect_from_json_value(
        parsed: Any,
        dest: list[_SpawnedChildSlot],
        *,
        depth: int,
        allow_bare_uuid_str: bool = False,
    ) -> bool:
        if isinstance(parsed, Mapping):
            return _collect_from_mapping(parsed, dest, depth=depth, emit_empty_slot=False)
        if isinstance(parsed, list) and depth < 8:
            saw_slot = False
            for item in parsed:
                if isinstance(item, Mapping):
                    if _collect_from_mapping(
                        item, dest, depth=depth + 1, emit_empty_slot=True
                    ):
                        saw_slot = True
                elif isinstance(item, str):
                    stripped_item = item.strip()
                    if not stripped_item:
                        dest.append(_SpawnedChildSlot(child_id=None, structured=True))
                    elif allow_bare_uuid_str and _CANONICAL_UUID_RE.fullmatch(stripped_item):
                        valid_key, is_excluded = _classify_candidate(stripped_item)
                        if valid_key is not None:
                            dest.append(_SpawnedChildSlot(child_id=valid_key, structured=True))
                            saw_slot = True
                        else:
                            dest.append(_SpawnedChildSlot(child_id=None, structured=True))
                            if is_excluded:
                                saw_slot = True
                    else:
                        # Inside a JSON array, a non-list string element represents AT MOST ONE
                        # batch slot (R42-C-B1(b)) so multiple IDs inside one string never shift
                        # subsequent array elements out of their slot indices.
                        parsed_nested_list = False
                        if stripped_item[:1] == "[":
                            try:
                                parsed_nested_list = isinstance(json.loads(stripped_item), list)
                            except (ValueError, RecursionError):
                                parsed_nested_list = False
                        sub_slots, sub_saw_slot = _extract_with_slot(
                            stripped_item, depth=depth + 1
                        )
                        if sub_slots:
                            if parsed_nested_list:
                                dest.extend(sub_slots)
                            else:
                                first_slot = next(
                                    (s for s in sub_slots if s.child_id is not None),
                                    sub_slots[0],
                                )
                                dest.append(
                                    _SpawnedChildSlot(
                                        child_id=first_slot.child_id,
                                        agent_name=first_slot.agent_name,
                                        agent_type=first_slot.agent_type,
                                        structured=first_slot.structured,
                                        from_prose_fallback=False,
                                        name_blocked=first_slot.name_blocked,
                                        type_blocked=first_slot.type_blocked,
                                    )
                                )
                        else:
                            dest.append(_SpawnedChildSlot(child_id=None, structured=True))
                        if sub_saw_slot:
                            saw_slot = True
                elif isinstance(item, list):
                    if _collect_from_json_value(
                        item,
                        dest,
                        depth=depth + 1,
                        allow_bare_uuid_str=allow_bare_uuid_str,
                    ):
                        saw_slot = True
                else:
                    dest.append(_SpawnedChildSlot(child_id=None, structured=True))
            return saw_slot
        return False

    def _extract_with_slot(val: Any, *, depth: int) -> tuple[list[_SpawnedChildSlot], bool]:
        local_slots: list[_SpawnedChildSlot] = []
        if isinstance(val, Mapping):
            saw_slot = _collect_from_mapping(val, local_slots, depth=depth)
            has_valid = any(slot.child_id is not None for slot in local_slots)
            return local_slots, has_valid or saw_slot
        if isinstance(val, list):
            saw_slot = _collect_from_json_value(val, local_slots, depth=depth)
            has_valid = any(slot.child_id is not None for slot in local_slots)
            return local_slots, has_valid or saw_slot
        if isinstance(val, str) and val.strip():
            stripped_result = val.strip()
            # Tier 1a: whole-string JSON object or array.
            parsed_whole: Any = None
            if stripped_result[:1] in ("{", "["):
                try:
                    parsed_whole = json.loads(stripped_result)
                except (ValueError, RecursionError):
                    parsed_whole = None
            if isinstance(parsed_whole, (Mapping, list)):
                whole_slots: list[_SpawnedChildSlot] = []
                saw_slot = _collect_from_json_value(parsed_whole, whole_slots, depth=depth)
                has_valid = any(slot.child_id is not None for slot in whole_slots)
                return whole_slots, has_valid or saw_slot

            # Tier 1b (explicit host spawn-envelope lines) strictly precedes
            # Tier 1c (standalone JSON/NDJSON lines) in multiline non-JSON text (R23-C-N1).
            envelope_candidates: list[str] = []
            envelope_saw_excluded = False
            json_line_slots: list[_SpawnedChildSlot] = []
            json_line_saw_slot = False
            saw_non_empty = False
            all_lines_structured_json = True
            for line in val.splitlines():
                stripped_line = line.strip()
                if not stripped_line:
                    continue
                saw_non_empty = True
                if stripped_line[:1] in ("{", "["):
                    try:
                        parsed_line = json.loads(stripped_line)
                    except (ValueError, RecursionError):
                        parsed_line = None
                    if isinstance(parsed_line, Mapping):
                        if _collect_from_mapping(
                            parsed_line,
                            json_line_slots,
                            depth=depth,
                            emit_empty_slot=True,
                        ):
                            json_line_saw_slot = True
                        continue
                    if isinstance(parsed_line, list):
                        if _collect_from_json_value(
                            parsed_line, json_line_slots, depth=depth
                        ):
                            json_line_saw_slot = True
                        continue
                all_lines_structured_json = False
                env_match = _SPAWN_ENVELOPE_LINE_RE.match(stripped_line)
                if env_match is not None:
                    env_val = env_match.group(1)
                    if _TEXT_CHILD_ID_SHAPE_RE.search(env_val):
                        valid_key, is_excluded = _classify_candidate(env_val)
                        if valid_key is not None:
                            envelope_candidates.append(env_val)
                        elif is_excluded:
                            envelope_saw_excluded = True

            envelope_ordered = _filter_flat_candidates(
                envelope_candidates, from_prose_fallback=False
            )
            if envelope_ordered:
                return envelope_ordered, True
            json_line_has_valid = any(slot.child_id is not None for slot in json_line_slots)
            if json_line_has_valid or (saw_non_empty and all_lines_structured_json):
                return json_line_slots, json_line_has_valid or json_line_saw_slot

            # Tier 2: embedded prose regex fallback when Tiers 1a-1c yield nothing.
            positioned: list[tuple[int, str]] = []
            tier2_saw_excluded = False
            for match in _SPAWN_CHILD_JSON_ID_RE.finditer(val):
                m_val = match.group(1)
                valid_key, is_excluded = _classify_candidate(m_val)
                if valid_key is not None:
                    positioned.append((match.start(), m_val))
                elif is_excluded:
                    tier2_saw_excluded = True
            for match in _SPAWN_CHILD_TEXT_ID_RE.finditer(val):
                m_val = match.group(1)
                if _TEXT_CHILD_ID_SHAPE_RE.search(m_val):
                    valid_key, is_excluded = _classify_candidate(m_val)
                    if valid_key is not None:
                        positioned.append((match.start(), m_val))
                    elif is_excluded:
                        tier2_saw_excluded = True
            positioned.sort(key=lambda item: item[0])
            ordered = _filter_flat_candidates(
                [m_val for _, m_val in positioned], from_prose_fallback=True
            )
            return ordered, (
                bool(ordered)
                or envelope_saw_excluded
                or json_line_saw_slot
                or tier2_saw_excluded
            )

        return [], False

    return _extract_with_slot(result_value, depth=_depth)[0]


def _extract_spawned_child_ids(
    result_value: Any, *, exclude_id: str | None = None, _depth: int = 0
) -> list[str]:
    """Extract deduplicated spawned child conversation IDs from PostToolUse(invoke_subagent|swarm) result.

    Applies strict 4-tier precedence on string results (R22-C-S1 / R23-C-N1 / R32-S3 / R33-S4)
    backed by :func:`_extract_spawned_child_slots`.
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for slot in _extract_spawned_child_slots(
        result_value, exclude_id=exclude_id, _depth=_depth
    ):
        if slot.child_id is None or slot.child_id in seen:
            continue
        seen.add(slot.child_id)
        ordered.append(slot.child_id)
    return ordered


def _first_nonblank(mapping: Mapping[str, Any], keys: Sequence[str]) -> str | None:
    """Return the first non-blank string value for ``keys`` in ``mapping`` (R37-N1)."""
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return None


def _spec_type_name_and_source(
    spec: Mapping[str, Any],
) -> tuple[str | None, str | None, str | None]:
    """Extract sanitized ``(agent_type, agent_name, agent_name_source)`` from one spawn spec.

    Records explicit provenance (R46-C-B1 / R47-C-B2) so ``_drain_board_messages`` never
    allows an explicit ``Name`` (even non-slug like ``"Backend 1"`` or ``"secretary"``) or
    lead-impersonating ``Name``/``Role`` (tagged ``"explicit_blocked"`` BEFORE sanitizing)
    to fall back to profile-only board draining, while display ``Role`` and synthesized
    ``default_secretary`` names continue to fall back cleanly to a unique active board member.
    """
    raw_type = _first_nonblank(
        spec, ("TypeName", "subagent_type", "type_name", "agentType", "agent_type")
    )
    if raw_type is not None and is_lead_impersonating_value(raw_type):
        return None, None, "explicit_blocked"
    agent_type = _sanitize_teammate_agent_type(raw_type)
    raw_explicit = _first_nonblank(spec, ("Name", "name", "agentName", "agent_name"))
    if raw_explicit is not None:
        if is_lead_impersonating_value(raw_explicit):
            return agent_type, None, "explicit_blocked"
        return agent_type, raw_explicit.strip(), "explicit"
    raw_role = _first_nonblank(spec, ("Role", "role"))
    if raw_role is not None and is_lead_impersonating_value(raw_role):
        return agent_type, None, "explicit_blocked"
    if (
        agent_type is not None
        and _strip_pact_namespace(agent_type).strip().lower() == _SECRETARY_AGENT_TYPE
    ):
        return agent_type, _SECRETARY_MEMBER_NAME, "default_secretary"
    if raw_role is not None:
        return agent_type, raw_role.strip(), "role"
    return agent_type, None, None


def _spec_type_and_name(spec: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Extract sanitized (agent_type, agent_name) from one spawn spec."""
    agent_type, agent_name, _source = _spec_type_name_and_source(spec)
    return agent_type, agent_name


def record_spawned_children(
    state_root: Path,
    *,
    root_session_id: str,
    child_specs: Sequence[Mapping[str, Any]],
    result_text: Any,
    project_dir: str | None = None,
    now: float | None = None,
) -> list[str]:
    """Persist spawned child UUID -> (agentType, agentName) mappings in antigravity-roles.json.

    Enforces Lead-Authoritative Spec Identity (R45-C-B1 / R45-S1 / R49-C-S2) and
    strict explicit-only attribution for ALL multi-spec batches (S5 Option A):
      - Every resolved ``(agentType, agentName)`` persisted comes strictly from the
        lead-authored ``child_specs`` — untrusted ``PostToolUse.result`` hints are
        NEVER adopted or promoted into ``antigravity-roles.json``.
      - Empty ``child_specs`` pins every extracted child safely as unresolved
        non-lead (``agentType="pact-teammate"``, ``agentName=None``, ``resolved=False``).
      - Single-spec spawns (``len(child_specs) == 1``) bind deterministically when
        a single child is returned (unless an explicit ``typeName`` or self-conflict
        triggers an unresolved pin); when ``>1`` child slots appear on a single-spec
        spawn with structured names/types, disambiguates strictly by unique matching
        slot and refuses positional ``pos == 0`` misattribution on conflicting names.
      - ALL multi-spec batches (``len(child_specs) > 1``, including identical
        nameless or duplicate-name specs) bind a child to a lead-authored spec IF
        AND ONLY IF its structured result carries an explicit, unambiguous, globally
        1-to-1 ``agentName`` or ``agentType`` match (rejecting self-conflicting
        duplicate events and cross-field named+nameless fallbacks). Unnamed or
        ambiguous children are never guessed by array index and are pinned safely as
        unresolved non-lead teammates.

    Merges cleanly into any placeholder entry written earlier during the ~23ms
    child SessionStart / parent PostToolUse race (Probe D2 / F-08) without ever
    demoting an existing lead record.
    """
    raw_root_key = _role_session_key(root_session_id)
    if _is_synthetic_session_key(root_session_id, raw_root_key):
        # Never persist synthetic "session" as rootSessionId/rootRoleKey/leadSessionId (R9-S1).
        root_key: str | None = None
        root_clean: str | None = None
    else:
        root_key = raw_root_key
        root_clean = sanitize_session_id(root_session_id)
    raw_slots = _extract_spawned_child_slots(result_text, exclude_id=root_key)
    slots_by_key: dict[str, list[_SpawnedChildSlot]] = {}
    canonical_id_by_key: dict[str, str] = {}
    for slot in raw_slots:
        if slot.child_id is None:
            continue
        child_key = _role_session_key(slot.child_id)
        if not child_key:
            continue
        if child_key not in slots_by_key:
            slots_by_key[child_key] = []
            canonical_id_by_key[child_key] = slot.child_id
        slots_by_key[child_key].append(slot)
    if not slots_by_key:
        return []

    def _type_norm(val: str | None) -> str | None:
        return _strip_pact_namespace(val).strip().lower() if val else None

    def _names_match_exact(a: str | None, b: str | None) -> bool:
        return bool(a and b and a.strip().lower() == b.strip().lower())

    def _names_match_slug(a: str | None, b: str | None) -> bool:
        return bool(a and b and _normalize_member_name(a) == _normalize_member_name(b))

    def _names_conflict(a: str | None, b: str | None) -> bool:
        return bool(
            a and b and not _names_match_exact(a, b) and not _names_match_slug(a, b)
        )

    def _types_conflict(a: str | None, b: str | None) -> bool:
        na, nb = _type_norm(a), _type_norm(b)
        return bool(na and nb and na != nb)

    def _merge_child_hints(
        key_slots: Sequence[_SpawnedChildSlot],
    ) -> tuple[str | None, str | None, bool, bool, bool, bool, bool]:
        """Merge explicit identity hints across all events for one child_key."""
        merged_type: str | None = None
        merged_name: str | None = None
        conflicted = False
        name_blocked = False
        type_blocked = False
        has_structured = any(s.structured for s in key_slots)
        only_prose = all(s.from_prose_fallback for s in key_slots)
        for slot in key_slots:
            if not slot.structured:
                continue
            if slot.name_blocked:
                name_blocked = True
            if slot.type_blocked:
                type_blocked = True
            if slot.agent_name is not None:
                if merged_name is not None and _names_conflict(merged_name, slot.agent_name):
                    conflicted = True
                elif merged_name is None:
                    merged_name = slot.agent_name
            if slot.agent_type is not None:
                if merged_type is not None and _types_conflict(merged_type, slot.agent_type):
                    conflicted = True
                elif merged_type is None:
                    merged_type = slot.agent_type
        if conflicted:
            return None, None, True, has_structured, only_prose, name_blocked, type_blocked
        return (
            merged_type,
            merged_name,
            False,
            has_structured,
            only_prose,
            name_blocked,
            type_blocked,
        )

    spec_infos: list[tuple[str | None, str | None, str | None]] = [
        _spec_type_name_and_source(spec) if isinstance(spec, Mapping) else (None, None, None)
        for spec in child_specs
    ]

    def _match_explicit_spec(
        hint_type: str | None, hint_name: str | None
    ) -> tuple[int | None, bool, bool]:
        """Return ``(unique_spec_idx_or_None, explicit_conflict, matched_by_name)`` for ``(hint_type, hint_name)``."""
        if hint_name is not None:
            exact = [
                s_idx
                for s_idx, (s_type, s_name, _s_src) in enumerate(spec_infos)
                if _names_match_exact(hint_name, s_name)
                and not _types_conflict(hint_type, s_type)
            ]
            candidates = exact or [
                s_idx
                for s_idx, (s_type, s_name, _s_src) in enumerate(spec_infos)
                if _names_match_slug(hint_name, s_name)
                and not _types_conflict(hint_type, s_type)
            ]
            if candidates:
                return (
                    (candidates[0] if len(candidates) == 1 else None),
                    False,
                    len(candidates) == 1,
                )
            if hint_type is not None:
                # R45-S1: if hint_name matches any named spec in child_specs, this child
                # carries a cross-field conflict (named Spec A + conflicting typeName B)
                # and must NOT fall back onto a nameless spec or poison spec_claim_counts.
                hint_claims_named_spec = any(
                    _names_match_exact(hint_name, s_name)
                    or _names_match_slug(hint_name, s_name)
                    for _s_type, s_name, _s_src in spec_infos
                )
                if hint_claims_named_spec:
                    return None, True, False
                # Never steal a spec whose Name explicitly differs from hint_name or was
                # tagged explicit_blocked; allow type-only fallback strictly against
                # genuinely nameless specs (s_name is None and s_src is None).
                candidates = [
                    s_idx
                    for s_idx, (s_type, s_name, s_src) in enumerate(spec_infos)
                    if s_name is None
                    and s_src is None
                    and s_type is not None
                    and not _types_conflict(hint_type, s_type)
                ]
                if not candidates and all(
                    s_type is not None and _types_conflict(hint_type, s_type)
                    for s_type, _s_name, _s_src in spec_infos
                ):
                    return None, True, False
                return (candidates[0] if len(candidates) == 1 else None), False, False
            return None, False, False
        if hint_type is not None:
            candidates = [
                s_idx
                for s_idx, (s_type, _s_name, _s_src) in enumerate(spec_infos)
                if s_type is not None and not _types_conflict(hint_type, s_type)
            ]
            if not candidates and all(
                s_type is not None and _types_conflict(hint_type, s_type)
                for s_type, _s_name, _s_src in spec_infos
            ):
                return None, True, False
            return (candidates[0] if len(candidates) == 1 else None), False, False
        return None, False, False

    def _collect_bad_child_claims(
        key_slots: Sequence[_SpawnedChildSlot],
    ) -> tuple[set[int], set[int]]:
        """Return ``(strong_contested, type_contested)`` spec indices claimed by a bad child (R60-A-S1/C-S3)."""
        strong_contested: set[int] = set()
        type_contested: set[int] = set()
        for raw_slot in key_slots:
            if not raw_slot.structured:
                continue
            matched_named_spec = False
            if raw_slot.agent_name is not None:
                for s_idx, (_s_type, s_name, _s_src) in enumerate(spec_infos):
                    if s_name is not None and (
                        _names_match_exact(raw_slot.agent_name, s_name)
                        or _names_match_slug(raw_slot.agent_name, s_name)
                    ):
                        strong_contested.add(s_idx)
                        type_contested.add(s_idx)
                        matched_named_spec = True
            if raw_slot.agent_type is not None:
                if raw_slot.agent_name is None and not raw_slot.name_blocked:
                    for s_idx, (s_type, _s_name, _s_src) in enumerate(spec_infos):
                        if s_type is not None and not _types_conflict(
                            raw_slot.agent_type, s_type
                        ):
                            strong_contested.add(s_idx)
                            type_contested.add(s_idx)
                elif not matched_named_spec:
                    for s_idx, (s_type, _s_name, _s_src) in enumerate(spec_infos):
                        if s_type is not None and not _types_conflict(
                            raw_slot.agent_type, s_type
                        ):
                            type_contested.add(s_idx)
        return strong_contested, type_contested

    # Each entry: (child_id, lead_spec_type, lead_spec_name, lead_name_source, is_conflict)
    resolved_assignments: list[tuple[str, str | None, str | None, str | None, bool]] = []
    if not spec_infos:
        # Lead-Authoritative Spec Identity (R45-C-B1): empty child_specs NEVER adopts
        # untrusted agentType/agentName from PostToolUse.result.
        for child_key in slots_by_key:
            resolved_assignments.append((canonical_id_by_key[child_key], None, None, None, False))
    else:
        single_spec = len(spec_infos) == 1
        if single_spec:
            # Single-spec spawn (len(spec_infos) == 1, R49-C-S2):
            # - Single extracted child: bind strictly to lead-authored
            #   (shared_type, shared_name, shared_source) unless conflicted or explicit
            #   m_type conflicts (preserving benign single-child domain JSON "name" fields).
            # - Multiple extracted children (>1 slots): disambiguate structured named/typed
            #   results cleanly and refuse positional pos==0 misattribution when structured
            #   names are present without a unique match to shared_name!
            shared_type, shared_name, shared_source = spec_infos[0]
            merged_single: dict[
                str, tuple[str | None, str | None, bool, bool, bool, bool, bool]
            ] = {
                child_key: _merge_child_hints(key_slots)
                for child_key, key_slots in slots_by_key.items()
            }
            if len(merged_single) == 1:
                child_key, (
                    m_type,
                    _m_name,
                    conflicted,
                    _has_struct,
                    _only_prose,
                    name_blocked,
                    type_blocked,
                ) = next(iter(merged_single.items()))
                cid = canonical_id_by_key[child_key]
                if (
                    conflicted
                    or name_blocked
                    or type_blocked
                    or (m_type is not None and _types_conflict(m_type, shared_type))
                ):
                    resolved_assignments.append((cid, None, None, None, True))
                else:
                    resolved_assignments.append(
                        (cid, shared_type, shared_name, shared_source, False)
                    )
            else:
                # R50-S1 / R52-C-B1: compute any_named / any_typed from PRE-MERGE structured
                # entries in slots_by_key (including name_blocked / type_blocked) plus
                # any_conflicted because _merge_child_hints clears hints on conflict.
                any_named = any(
                    s.structured and (s.agent_name is not None or s.name_blocked)
                    for key_slots in slots_by_key.values()
                    for s in key_slots
                )
                any_typed = any(
                    s.structured and (s.agent_type is not None or s.type_blocked)
                    for key_slots in slots_by_key.values()
                    for s in key_slots
                )
                any_conflicted = any(
                    has_struct and (conflicted or name_blocked or type_blocked)
                    for _mt, _mn, conflicted, has_struct, _op, name_blocked, type_blocked in merged_single.values()
                )
                single_strong_contested: set[int] = set()
                single_type_contested: set[int] = set()
                for ck, (
                    m_type,
                    m_name,
                    conflicted,
                    has_struct,
                    _op,
                    name_blocked,
                    type_blocked,
                ) in merged_single.items():
                    if has_struct and (conflicted or name_blocked or type_blocked):
                        s_strong, s_type_c = _collect_bad_child_claims(slots_by_key[ck])
                        single_strong_contested.update(s_strong)
                        single_type_contested.update(s_type_c)
                    elif (
                        has_struct
                        and shared_name is not None
                        and m_name is not None
                        and m_type is not None
                        and _types_conflict(m_type, shared_type)
                        and (
                            _names_match_exact(m_name, shared_name)
                            or _names_match_slug(m_name, shared_name)
                        )
                    ):
                        # R62-S3: A clean cross-field sibling that explicitly claims the
                        # single spec's name with a conflicting type contests the named
                        # spec strongly (symmetric with multi-spec strong_contested_specs).
                        single_strong_contested.add(0)
                        single_type_contested.add(0)
                winner_key: str | None = None
                use_winner_mode = False
                if shared_name is not None and any_named:
                    use_winner_mode = True
                    exact_matches = [
                        ck
                        for ck, (
                            m_type,
                            m_name,
                            conflicted,
                            has_struct,
                            _only_prose,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                        if has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_name is not None
                        and not (m_type is not None and _types_conflict(m_type, shared_type))
                        and _names_match_exact(m_name, shared_name)
                    ]
                    matched_keys = exact_matches or [
                        ck
                        for ck, (
                            m_type,
                            m_name,
                            conflicted,
                            has_struct,
                            _only_prose,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                        if has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_name is not None
                        and not (m_type is not None and _types_conflict(m_type, shared_type))
                        and _names_match_slug(m_name, shared_name)
                    ]
                    other_clean_nameless_claims_type = any(
                        has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_name is None
                        and m_type is not None
                        and shared_type is not None
                        and not _types_conflict(m_type, shared_type)
                        for _ck, (
                            m_type,
                            m_name,
                            conflicted,
                            has_struct,
                            _op,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                    )
                    if (
                        len(matched_keys) == 1
                        and 0 not in single_strong_contested
                        and not other_clean_nameless_claims_type
                    ):
                        winner_key = matched_keys[0]
                elif shared_type is not None and any_typed:
                    use_winner_mode = True
                    type_matched = [
                        ck
                        for ck, (
                            m_type,
                            _m_name,
                            conflicted,
                            has_struct,
                            _only_prose,
                            name_blocked,
                            type_blocked,
                        ) in merged_single.items()
                        if has_struct
                        and not conflicted
                        and not name_blocked
                        and not type_blocked
                        and m_type is not None
                        and not _types_conflict(m_type, shared_type)
                    ]
                    if len(type_matched) == 1 and 0 not in single_type_contested:
                        winner_key = type_matched[0]
                elif any_named or any_typed or any_conflicted:
                    # Nameless single-spec spawn returned >1 children carrying structured
                    # names/types without a disambiguating match, or any structured slot
                    # self-conflicted/blocked: refuse positional pos==0 guessing (R50-S1 / R52-C-B1).
                    use_winner_mode = True

                for pos, (
                    child_key,
                    (
                        m_type,
                        _m_name,
                        conflicted,
                        _has_struct,
                        only_prose,
                        name_blocked,
                        type_blocked,
                    ),
                ) in enumerate(merged_single.items()):
                    cid = canonical_id_by_key[child_key]
                    is_slot_conflict = (
                        conflicted
                        or name_blocked
                        or type_blocked
                        or (m_type is not None and _types_conflict(m_type, shared_type))
                    )
                    if use_winner_mode:
                        if child_key == winner_key:
                            resolved_assignments.append(
                                (cid, shared_type, shared_name, shared_source, False)
                            )
                        elif not only_prose or pos < 1:
                            resolved_assignments.append(
                                (cid, None, None, None, is_slot_conflict)
                            )
                    elif pos < 1:
                        if is_slot_conflict:
                            resolved_assignments.append((cid, None, None, None, True))
                        else:
                            resolved_assignments.append(
                                (cid, shared_type, shared_name, shared_source, False)
                            )
                    elif not only_prose:
                        # Excess explicit Tier 1a/1b/1c spawned child: pin as unresolved
                        # non-lead teammate while keeping Tier 2 prose regex bounded to 1.
                        resolved_assignments.append((cid, None, None, None, is_slot_conflict))
        else:
            # Multi-spec batch (len(spec_infos) > 1, S5 Option A / R45-C-B1 / R45-S1 /
            # R47-C-B2 / R49-C-S2 / R52-C-B1): Pass 1 ONLY (strict explicit unambiguous
            # identity match with global 1-to-1 uniqueness and self-conflict/lead-impersonation
            # rejection), including identical nameless or duplicate-name batches. Every
            # unmatched or ambiguous child pins safely as unresolved non-lead.
            merged_by_key: dict[
                str, tuple[str | None, str | None, bool, bool, bool, bool, bool]
            ] = {
                child_key: _merge_child_hints(key_slots)
                for child_key, key_slots in slots_by_key.items()
            }
            proposed_spec_by_key: dict[str, tuple[int, bool]] = {}
            spec_conflict_by_key: dict[str, bool] = {}
            spec_claim_counts: dict[int, int] = {}
            strong_contested_specs: set[int] = set()
            type_contested_specs: set[int] = set()
            for child_key, (
                m_type,
                m_name,
                conflicted,
                has_struct,
                _only_prose,
                name_blocked,
                type_blocked,
            ) in merged_by_key.items():
                if not has_struct:
                    continue
                if conflicted or name_blocked or type_blocked:
                    if name_blocked or type_blocked:
                        # R47-C-B2 / R52-C-B1: lead-impersonating Name/Role/TypeName in result
                        # MUST NOT strip hint_name/hint_type to None and fall back to spec matching.
                        spec_conflict_by_key[child_key] = True
                    # R59-C-B1 / R60-A-S1 / R60-C-S3: Unified two-tier pre-merge claim
                    # contestation matching single-spec semantics.
                    s_strong, s_type_c = _collect_bad_child_claims(slots_by_key[child_key])
                    strong_contested_specs.update(s_strong)
                    type_contested_specs.update(s_type_c)
                    continue
                matched_idx, spec_conflict, matched_by_name = _match_explicit_spec(
                    m_type, m_name
                )
                if spec_conflict:
                    spec_conflict_by_key[child_key] = True
                if matched_idx is not None:
                    proposed_spec_by_key[child_key] = (matched_idx, matched_by_name)
                    spec_claim_counts[matched_idx] = spec_claim_counts.get(matched_idx, 0) + 1
                else:
                    # R61-C-S2: Clean unmatched-named or cross-field sibling still contests
                    # matching NAMED specs via type_contested_specs (blocking nameless type-only
                    # siblings from stealing that spec while keeping matched_by_name=True winners
                    # and nameless specs such as R45-S1 unaffected).
                    if m_type is not None:
                        for s_idx, (s_type, s_name, _s_src) in enumerate(spec_infos):
                            if (
                                s_name is not None
                                and s_type is not None
                                and not _types_conflict(m_type, s_type)
                            ):
                                type_contested_specs.add(s_idx)
                    if m_name is not None:
                        for s_idx, (_s_type, s_name, _s_src) in enumerate(spec_infos):
                            if s_name is not None and (
                                _names_match_exact(m_name, s_name)
                                or _names_match_slug(m_name, s_name)
                            ):
                                # R62-S3: An explicit duplicate-name claim by a clean
                                # unmatched/cross-field sibling contests the named spec
                                # strongly (symmetric with _collect_bad_child_claims).
                                strong_contested_specs.add(s_idx)
                                type_contested_specs.add(s_idx)

            for pos, (
                child_key,
                (
                    _m_type,
                    _m_name,
                    conflicted,
                    _has_struct,
                    only_prose,
                    _name_blocked,
                    _type_blocked,
                ),
            ) in enumerate(merged_by_key.items()):
                cid = canonical_id_by_key[child_key]
                proposed = proposed_spec_by_key.get(child_key)
                if proposed is not None:
                    matched_idx, matched_by_name = proposed
                    is_contested = (
                        matched_idx in strong_contested_specs
                        if matched_by_name
                        else matched_idx in type_contested_specs
                    )
                else:
                    matched_idx = None
                    is_contested = False
                if (
                    not conflicted
                    and matched_idx is not None
                    and spec_claim_counts.get(matched_idx, 0) == 1
                    and not is_contested
                ):
                    s_type, s_name, s_src = spec_infos[matched_idx]
                    resolved_assignments.append((cid, s_type, s_name, s_src, False))
                elif not only_prose or pos < len(spec_infos):
                    is_child_conflict = conflicted or spec_conflict_by_key.get(child_key, False)
                    resolved_assignments.append((cid, None, None, None, is_child_conflict))

    if not resolved_assignments:
        return []

    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)

    recorded_ids: list[str] = []
    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            sessions = state["sessions"]
            for (
                child_id,
                spec_type,
                spec_name,
                spec_name_source,
                is_conflict,
            ) in resolved_assignments:
                child_key = _role_session_key(child_id)
                existing = sessions.get(child_key)
                if isinstance(existing, dict):
                    if existing.get("role") == "lead":
                        continue
                    existing_root_key = _entry_root_role_key(existing)
                    if (
                        existing.get("role") == "teammate"
                        and existing_root_key is not None
                        and existing_root_key != root_key
                    ):
                        # Refuse cross-root overwrite of another root session's teammate.
                        continue
                existing_identity_source = (
                    _sanitize_persisted_identity_source(existing.get("identitySource"))
                    if isinstance(existing, dict)
                    else None
                )
                prev_type, prev_name, prev_name_source, prev_blocked = (
                    _read_persisted_teammate_identity(
                        existing if isinstance(existing, dict) else None
                    )
                )
                if prev_type == TEAMMATE_FALLBACK_AGENT_TYPE:
                    prev_type = None
                was_resolved = (
                    (not prev_blocked)
                    and bool(isinstance(existing, dict) and existing.get("resolved", False))
                    and existing_identity_source != "spawn_window"
                )
                was_authoritative = (
                    existing_identity_source == "post_tool_use" and was_resolved
                ) or (
                    existing_identity_source is None
                    and was_resolved
                    and prev_name is not None
                )
                spec_type_blocked = (
                    (not is_conflict)
                    and spec_type is None
                    and spec_name is None
                    and spec_name_source == "explicit_blocked"
                )
                has_spec_binding = (not is_conflict) and (
                    spec_type is not None or spec_name is not None
                )
                if spec_type_blocked:
                    # R52-C-B2(b),(e): lead-impersonating TypeName spec (or typeless
                    # lead-impersonating Name spec) fails closed with BOTH resolved=False
                    # AND agentNameSource="explicit_blocked" so Gates 2.1 & 2.2 refuse drain.
                    effective_type = TEAMMATE_FALLBACK_AGENT_TYPE
                    effective_name = None
                    effective_name_source = "explicit_blocked"
                    effective_identity_source = "unresolved"
                    resolved_now = False
                elif has_spec_binding:
                    # Case T1 (R47-C-B1 / R47-C-B2): authoritative spec binding; zero
                    # provisional carryover from spawn_window / placeholder / unresolved.
                    if was_authoritative:
                        effective_type = spec_type or prev_type or TEAMMATE_FALLBACK_AGENT_TYPE
                        if spec_name is not None or spec_name_source == "explicit_blocked":
                            effective_name = spec_name
                            effective_name_source = spec_name_source
                        else:
                            effective_name = prev_name
                            effective_name_source = prev_name_source
                    else:
                        effective_type = spec_type or TEAMMATE_FALLBACK_AGENT_TYPE
                        effective_name = spec_name
                        effective_name_source = spec_name_source
                    effective_identity_source = "post_tool_use"
                    resolved_now = True
                elif was_authoritative and (
                    not is_conflict or (prev_name is not None and not prev_blocked)
                ):
                    # Case T2a: preserve an already-authoritative committed teammate.
                    effective_type = prev_type or TEAMMATE_FALLBACK_AGENT_TYPE
                    effective_name = prev_name
                    effective_name_source = prev_name_source
                    effective_identity_source = existing_identity_source or "post_tool_use"
                    resolved_now = True
                else:
                    # Case T2b (R47-C-B1 Path B): unconditionally reset ALL non-authoritative
                    # entries (spawn_window, placeholder, unresolved, nameless legacy) and
                    # conflicted nameless/blocked entries regardless of is_conflict.
                    effective_type = TEAMMATE_FALLBACK_AGENT_TYPE
                    effective_name = None
                    effective_name_source = None
                    effective_identity_source = "unresolved"
                    resolved_now = False
                existing_pinned = (
                    _finite_number(existing.get("pinnedAt"))
                    if isinstance(existing, dict)
                    else None
                )
                pinned_at = existing_pinned if existing_pinned is not None else ts
                root_entry = sessions.get(root_key) if root_key else None
                root_proj = (
                    _sanitize_project_dir(root_entry.get("projectDir"))
                    if isinstance(root_entry, dict)
                    else None
                )
                existing_proj = (
                    _sanitize_project_dir(existing.get("projectDir"))
                    if isinstance(existing, dict)
                    else None
                )
                sessions[child_key] = {
                    "role": "teammate",
                    "agentType": effective_type,
                    "agentName": effective_name,
                    "agentNameSource": effective_name_source,
                    "identitySource": effective_identity_source,
                    "rootSessionId": root_clean,
                    "rootRoleKey": root_key,
                    "leadSessionId": root_clean,
                    "projectDir": proj_key or root_proj or existing_proj,
                    "pinnedAt": pinned_at,
                    "updatedAt": ts,
                    "resolved": resolved_now,
                    "bootstrappedSessionInit": False,
                }
                recorded_ids.append(child_key)
            if recorded_ids:
                _prune_roles_state(state, ts)
                _write_json_atomic_safe(path, state, dir_fd=dir_fd)
    return recorded_ids


def record_spawn_window(
    state_root: Path,
    *,
    lead_session_id: str,
    project_dir: str | None = None,
    agent_type: str | None = None,
    window_seconds: float = DEFAULT_SPAWN_WINDOW_SECONDS,
    now: float | None = None,
    project_dir_rejected: bool = False,
) -> Path:
    """Record an active lead spawn window so newly starting subagents pin as teammates."""
    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lead_key = _role_session_key(lead_session_id)
    if _is_synthetic_session_key(lead_session_id, lead_key):
        return path
    lock_path = _roles_lock_path(state_root)
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)
    supplied_rejected = bool(project_dir_rejected) or (
        _project_dir_was_supplied(project_dir) and proj_key is None
    )
    lead_clean = sanitize_session_id(lead_session_id)

    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            lead_entry = state["sessions"].get(lead_key)
            lead_proj: str | None = None
            lead_proj_rejected = False
            if isinstance(lead_entry, dict):
                lead_entry["updatedAt"] = ts
                raw_lead_proj = lead_entry.get("projectDir")
                lead_proj = _normalize_project_key(raw_lead_proj)
                lead_proj_rejected = raw_lead_proj is not None and lead_proj is None
            _prune_roles_state(state, ts)
            if supplied_rejected:
                if lead_proj is None:
                    # R122-SEC-H1: fail closed instead of recording a wildcard projectDir=None window.
                    if isinstance(lead_entry, dict):
                        _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                    return path
                window_proj: str | None = lead_proj
            else:
                if proj_key is None and lead_proj_rejected:
                    # R123-SEC-N1: tampered/unresolvable persisted lead projectDir fails closed instead of wildcarding.
                    if isinstance(lead_entry, dict):
                        _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                    return path
                window_proj = proj_key or lead_proj
            win_seconds = _finite_number(window_seconds)
            effective_window_s = max(win_seconds, 0.0) if win_seconds is not None else 0.0
            state["spawnWindows"].append(
                {
                    "leadSessionId": lead_clean,
                    "leadRoleKey": lead_key,
                    "projectDir": window_proj,
                    "agentType": _sanitize_teammate_agent_type(agent_type),
                    "until": ts + effective_window_s,
                }
            )
            _prune_roles_state(state, ts)
            _write_json_atomic_safe(path, state, dir_fd=dir_fd)
    return path


def _resolve_conversation_identity(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    default_role: str = DEFAULT_ROLE,
    root_session_id: str | None = None,
    now: float | None = None,
    project_dir_rejected: bool = False,
) -> _ResolvedIdentity:
    """Resolve full conversation identity using rootConversationId + antigravity-roles.json.

    Precedence (F-08):
      1. Deterministic child check: when ``root_session_id`` is present and
         ``session_id != root_session_id``, role is deterministically ``teammate``,
         treating host-supplied ``root_session_id`` as authoritative over any
         stale/foreign stored root, re-reading ``antigravity-roles.json`` for
         upgraded persona/name from parent ``PostToolUse(invoke_subagent|swarm)``,
         refreshing ``updatedAt`` on activity, and persisting a placeholder entry
         if child hooks arrive during the ~23ms race window.
      2. Known root session (``root_session_id == session_id``): consults persisted
         role entry (never hijacked by another session's 5s spawn window), else
         falls back to ``default_role``.
      3. Legacy frame without ``rootConversationId``: preserves any existing
         persisted role entry without overwriting it; only unpinned sessions
         consult the 5s spawn window fallback.
    """
    session_key = _role_session_key(session_id)
    root_key = _role_session_key(root_session_id) if root_session_id else None
    root_clean = sanitize_session_id(root_session_id) if root_session_id else None
    if _is_synthetic_session_key(session_id, session_key):
        # Never read or persist the synthetic "session" fallback key in
        # antigravity-roles.json (R6-S2); still honor deterministic child check.
        if conversation_ids_differ(session_id, root_session_id):
            return _ResolvedIdentity(
                role="teammate",
                agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                agent_name=None,
                root_session_id=root_clean,
                root_role_key=root_key,
                bootstrapped=False,
                resolved=False,
                identity_source="unresolved",
            )
        return _ResolvedIdentity(
            role=default_role,
            root_session_id=root_clean,
            root_role_key=root_key,
            resolved=False,
            identity_source="unresolved",
        )
    ts = time.time() if now is None else float(now)
    proj_key = _normalize_project_key(project_dir)
    incoming_rejected = bool(project_dir_rejected) or (
        _project_dir_was_supplied(project_dir) and proj_key is None
    )
    state_dir = harness_state_dir(state_root)

    # 1. Deterministic subagent: unified leaf + sanitized comparison (COLD-N10)
    if conversation_ids_differ(session_id, root_session_id):
        path = state_dir / ROLES_FILENAME
        lock_path = _roles_lock_path(state_root)
        with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
            assert dir_fd is not None
            with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
                state = _load_roles_state_locked(path, dir_fd=dir_fd)
                sessions = state["sessions"]
                existing = sessions.get(session_key)
                root_entry = sessions.get(root_key) if root_key else None
                root_proj = (
                    _sanitize_project_dir(root_entry.get("projectDir"))
                    if isinstance(root_entry, dict)
                    else None
                )
                if isinstance(existing, dict) and existing.get("role") == "teammate":
                    existing_root_key = _entry_root_role_key(existing)
                    # Host-supplied root_key is authoritative over stored rootRoleKey.
                    if existing_root_key is None or existing_root_key == root_key:
                        (
                            stored_type,
                            stored_name,
                            stored_name_source,
                            stored_blocked,
                        ) = _read_persisted_teammate_identity(existing)
                        stored_identity_source = (
                            _sanitize_persisted_identity_source(existing.get("identitySource"))
                            or "legacy_untagged"
                        )
                        is_resolved = (
                            False
                            if (stored_blocked or stored_identity_source == "spawn_window")
                            else bool(existing.get("resolved", False))
                        )
                        entry_proj = _sanitize_project_dir(existing.get("projectDir"))
                        resolved_proj = (
                            (entry_proj or root_proj)
                            if is_resolved
                            else (root_proj or entry_proj)
                        )
                        prev_updated = existing.get("updatedAt")
                        dirty = False
                        if (
                            existing.get("rootRoleKey") != root_key
                            or existing.get("rootSessionId") != root_clean
                            or existing.get("leadSessionId") != root_clean
                        ):
                            existing["rootRoleKey"] = root_key
                            existing["rootSessionId"] = root_clean
                            existing["leadSessionId"] = root_clean
                            dirty = True
                        if not is_resolved and root_proj and entry_proj != root_proj:
                            existing["projectDir"] = root_proj
                            dirty = True
                        prev_updated_ts = _finite_number(prev_updated)
                        if prev_updated_ts is None or (ts - prev_updated_ts) > 60.0:
                            existing["updatedAt"] = ts
                            dirty = True
                        if dirty:
                            _prune_roles_state(state, ts)
                            _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                        return _ResolvedIdentity(
                            role="teammate",
                            agent_type=stored_type or TEAMMATE_FALLBACK_AGENT_TYPE,
                            agent_name=stored_name,
                            agent_name_source=stored_name_source,
                            root_session_id=root_clean,
                            root_role_key=root_key,
                            project_dir=resolved_proj,
                            bootstrapped=False,
                            resolved=is_resolved,
                            identity_source=stored_identity_source,
                        )

                placeholder_proj = root_proj or _sanitize_project_dir(proj_key)
                if isinstance(existing, dict) and existing.get("role") == "lead":
                    # Defense-in-depth (R42-C-S1): never overwrite or demote a pinned lead record.
                    return _ResolvedIdentity(
                        role="teammate",
                        agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                        agent_name=None,
                        root_session_id=root_clean,
                        root_role_key=root_key,
                        project_dir=placeholder_proj,
                        bootstrapped=False,
                        resolved=False,
                        identity_source="unresolved",
                    )
                sessions[session_key] = {
                    "role": "teammate",
                    "agentType": TEAMMATE_FALLBACK_AGENT_TYPE,
                    "agentName": None,
                    "agentNameSource": None,
                    "identitySource": "placeholder",
                    "rootSessionId": root_clean,
                    "rootRoleKey": root_key,
                    "leadSessionId": root_clean,
                    "projectDir": placeholder_proj or proj_key,
                    "pinnedAt": ts,
                    "updatedAt": ts,
                    "resolved": False,
                    "bootstrappedSessionInit": False,
                }
                _prune_roles_state(state, ts)
                _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                return _ResolvedIdentity(
                    role="teammate",
                    agent_type=TEAMMATE_FALLBACK_AGENT_TYPE,
                    agent_name=None,
                    root_session_id=root_clean,
                    root_role_key=root_key,
                    project_dir=placeholder_proj,
                    bootstrapped=False,
                    resolved=False,
                    identity_source="placeholder",
                )

    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return _ResolvedIdentity(
                role=default_role,
                root_session_id=root_clean,
                root_role_key=root_key,
                resolved=False,
                identity_source="unresolved",
            )
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return _ResolvedIdentity(
                role=default_role,
                root_session_id=root_clean,
                root_role_key=root_key,
                resolved=False,
                identity_source="unresolved",
            )
        _assert_safe_regular_state_file(pre_st, "roles state file", path)

        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            sessions = state["sessions"]
            existing = sessions.get(session_key)
            if isinstance(existing, dict) and existing.get("role") in ("lead", "teammate"):
                role = str(existing["role"])
                stored_type = existing.get("agentType")
                raw_ident_src = _sanitize_persisted_identity_source(
                    existing.get("identitySource")
                )
                if role == "teammate":
                    (
                        agent_type,
                        agent_name,
                        agent_name_source,
                        stored_blocked,
                    ) = _read_persisted_teammate_identity(existing)
                    stored_identity_source = raw_ident_src or "legacy_untagged"
                    default_resolved = False if agent_name is None else True
                    is_resolved = (
                        False
                        if (stored_blocked or stored_identity_source == "spawn_window")
                        else bool(existing.get("resolved", default_resolved))
                    )
                else:
                    agent_type = (
                        stored_type.strip()
                        if isinstance(stored_type, str) and stored_type.strip()
                        else None
                    )
                    agent_name = None
                    agent_name_source = None
                    stored_identity_source = raw_ident_src or "lead_claim"
                    is_resolved = bool(existing.get("resolved", True))
                stored_root_clean = _entry_root_session_id(existing) or root_clean
                stored_root_key = _entry_root_role_key(existing) or root_key
                root_entry = sessions.get(stored_root_key) if stored_root_key else None
                root_proj = (
                    _sanitize_project_dir(root_entry.get("projectDir"))
                    if isinstance(root_entry, dict)
                    else None
                )
                entry_proj = _sanitize_project_dir(existing.get("projectDir"))
                resolved_proj = (
                    ((entry_proj or root_proj) if is_resolved else (root_proj or entry_proj))
                    if role == "teammate"
                    else entry_proj
                )
                bootstrapped = bool(existing.get("bootstrappedSessionInit", False))
                prev_updated = existing.get("updatedAt")
                prev_updated_ts = _finite_number(prev_updated)
                if prev_updated_ts is None or (ts - prev_updated_ts) > 60.0:
                    existing["updatedAt"] = ts
                    _prune_roles_state(state, ts)
                    _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                return _ResolvedIdentity(
                    role=role,
                    agent_type=agent_type,
                    agent_name=agent_name,
                    agent_name_source=agent_name_source,
                    root_session_id=stored_root_clean,
                    root_role_key=stored_root_key,
                    project_dir=resolved_proj,
                    bootstrapped=bootstrapped,
                    resolved=is_resolved,
                    identity_source=stored_identity_source,
                )

            # Known root session (conversationId == rootConversationId) is NEVER
            # misclassified by another session's legacy 5s spawn window.
            if root_key is not None and root_key == session_key:
                return _ResolvedIdentity(
                    role=default_role,
                    root_session_id=root_clean,
                    root_role_key=root_key,
                    resolved=False,
                    identity_source="unresolved",
                )

            # Legacy fallback when rootConversationId is absent: only pin if no entry exists.
            # R122-SEC-H1 / R123-COD-N2: never match any spawn window when incoming caller supplied a rejected
            # project_dir, and validate non-None on-disk win["projectDir"] with _normalize_project_key.
            if existing is None and not incoming_rejected:
                matching_windows: list[tuple[dict[str, Any], str | None]] = []
                for win in state["spawnWindows"]:
                    if not isinstance(win, dict):
                        continue
                    until = _finite_number(win.get("until"))
                    if (
                        until is None
                        or until < ts
                        or not isinstance(win.get("leadSessionId"), str)
                        or _window_lead_role_key(win) == session_key
                    ):
                        continue
                    raw_win_proj = win.get("projectDir")
                    if raw_win_proj is not None:
                        cand_win_proj = _normalize_project_key(raw_win_proj)
                        if cand_win_proj is None:
                            continue
                    else:
                        cand_win_proj = None
                    if _projects_match(cand_win_proj, proj_key):
                        matching_windows.append((win, cand_win_proj))
                if matching_windows:
                    window_types = [
                        _sanitize_teammate_agent_type(win.get("agentType"))
                        for win, _ in matching_windows
                    ]
                    if all(t is not None for t in window_types) and len(set(window_types)) == 1:
                        inferred_type = window_types[0]
                    else:
                        inferred_type = None
                    latest, win_proj = matching_windows[-1]
                    latest_lead_clean = sanitize_session_id(latest["leadSessionId"])
                    latest_lead_key = _window_lead_role_key(latest) or _role_session_key(
                        latest["leadSessionId"]
                    )
                    lead_entry = sessions.get(latest_lead_key)
                    lead_proj = (
                        _normalize_project_key(lead_entry.get("projectDir"))
                        if isinstance(lead_entry, dict)
                        else None
                    )
                    resolved_proj = lead_proj or win_proj or proj_key
                    sessions[session_key] = {
                        "role": "teammate",
                        "agentType": inferred_type,
                        "agentName": None,
                        "agentNameSource": None,
                        "identitySource": "spawn_window",
                        "rootSessionId": latest_lead_clean,
                        "rootRoleKey": latest_lead_key,
                        "leadSessionId": latest_lead_clean,
                        "projectDir": resolved_proj,
                        "pinnedAt": ts,
                        "updatedAt": ts,
                        "resolved": False,
                        "bootstrappedSessionInit": False,
                    }
                    _prune_roles_state(state, ts)
                    _write_json_atomic_safe(path, state, dir_fd=dir_fd)
                    return _ResolvedIdentity(
                        role="teammate",
                        agent_type=inferred_type,
                        agent_name=None,
                        root_session_id=latest_lead_clean,
                        root_role_key=latest_lead_key,
                        project_dir=resolved_proj,
                        bootstrapped=False,
                        resolved=False,
                        identity_source="spawn_window",
                    )

    return _ResolvedIdentity(
        role=default_role,
        root_session_id=root_clean,
        root_role_key=root_key,
        resolved=False,
        identity_source="unresolved",
    )


def resolve_conversation_role(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    default_role: str = DEFAULT_ROLE,
    root_session_id: str | None = None,
    now: float | None = None,
    project_dir_rejected: bool = False,
) -> tuple[str, str | None, bool]:
    """Resolve ``(role, agent_type, bootstrapped_session_init)`` for an untyped conversation."""
    ident = _resolve_conversation_identity(
        state_root,
        session_id=session_id,
        project_dir=project_dir,
        default_role=default_role,
        root_session_id=root_session_id,
        now=now,
        project_dir_rejected=project_dir_rejected,
    )
    return ident.role, ident.agent_type, ident.bootstrapped


def _lookup_pinned_role(
    state_root: Path, session_id: str
) -> tuple[str | None, str | None, bool]:
    """Read an already-persisted role without consulting or consuming spawn windows."""
    session_key = _role_session_key(session_id)
    if _is_synthetic_session_key(session_id, session_key):
        return None, None, False
    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return None, None, False
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None, None, False
        _assert_safe_regular_state_file(pre_st, "roles state file", path)

        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            existing = state["sessions"].get(session_key)
            if isinstance(existing, dict) and existing.get("role") in ("lead", "teammate"):
                role = str(existing["role"])
                stored_type = existing.get("agentType")
                if role == "teammate":
                    agent_type = _sanitize_teammate_agent_type(stored_type)
                else:
                    agent_type = (
                        stored_type.strip()
                        if isinstance(stored_type, str) and stored_type.strip()
                        else None
                    )
                bootstrapped = bool(existing.get("bootstrappedSessionInit", False))
                return role, agent_type, bootstrapped
    return None, None, False


def _lookup_session_project_dir(
    state_root: Path, role_key: str | None
) -> str | None:
    """Read an already-persisted sanitized ``projectDir`` for ``role_key`` without creating state (R36-S2)."""
    if not role_key or role_key == "session":
        return None
    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return None
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        _assert_safe_regular_state_file(pre_st, "roles state file", path)
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            entry = state["sessions"].get(role_key)
            if isinstance(entry, dict):
                return _sanitize_project_dir(entry.get("projectDir"))
    return None


def claim_lead_role(
    state_root: Path,
    *,
    session_id: str,
    project_dir: str | None = None,
    mark_session_init: bool = True,
    root_session_id: str | None = None,
    now: float | None = None,
) -> tuple[str, bool]:
    """Promote an unpinned root conversation to ``lead``; NEVER promotes a teammate.

    Returns ``(effective_role, should_run_late_session_init)``. When
    ``mark_session_init=False``, promotes to ``lead`` while leaving
    ``bootstrappedSessionInit`` unchanged so the caller only marks it ``True``
    after late ``SessionStart`` succeeds.
    """
    session_key = _role_session_key(session_id)
    session_clean = sanitize_session_id(session_id)
    if conversation_ids_differ(session_id, root_session_id):
        return "teammate", False
    if _is_synthetic_session_key(session_id, session_key):
        return "unknown", False

    state_dir = harness_state_dir(state_root)
    path = state_dir / ROLES_FILENAME
    lock_path = _roles_lock_path(state_root)
    proj_key = _normalize_project_key(project_dir)
    ts = time.time() if now is None else float(now)

    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            state = _load_roles_state_locked(path, dir_fd=dir_fd)
            sessions = state["sessions"]
            existing = sessions.get(session_key)
            if isinstance(existing, dict) and existing.get("role") == "teammate":
                # Immutability invariant: a pinned teammate can NEVER become lead.
                return "teammate", False

            already_init = bool(
                isinstance(existing, dict) and existing.get("bootstrappedSessionInit", False)
            )
            existing_proj = (
                _sanitize_project_dir(existing.get("projectDir"))
                if isinstance(existing, dict)
                else None
            )
            should_run = not already_init
            existing_pinned = (
                _finite_number(existing.get("pinnedAt"))
                if isinstance(existing, dict)
                else None
            )
            sessions[session_key] = {
                "role": "lead",
                "agentType": LEAD_AGENT_TYPE,
                "identitySource": "lead_claim",
                "leadSessionId": None,
                "rootSessionId": session_clean,
                "rootRoleKey": session_key,
                "projectDir": proj_key or existing_proj,
                "pinnedAt": existing_pinned if existing_pinned is not None else ts,
                "updatedAt": ts,
                "resolved": True,
                "bootstrappedSessionInit": already_init or mark_session_init,
            }
            _prune_roles_state(state, ts)
            _write_json_atomic_safe(path, state, dir_fd=dir_fd)
            return "lead", should_run


def _frame_has_explicit_identity(payload: Mapping[str, Any]) -> bool:
    for key in ("parentConversationId", "agentType", "role"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return True
    return False


def _project_dir_from_payload(payload: Mapping[str, Any]) -> str | None:
    return resolve_frame_project_dir(payload)


def _is_bootstrap_prompt_trigger(payload: Mapping[str, Any]) -> bool:
    inv_num = payload.get("invocationNum")
    if inv_num is not None and (
        isinstance(inv_num, bool) or not isinstance(inv_num, int) or inv_num != 0
    ):
        return False
    text = payload.get("lastUserInput")
    if not isinstance(text, str) or not text.strip():
        return False
    return bool(_BOOTSTRAP_PROMPT_RE.match(text.strip()))


def _normalize_compare_path(path: Path) -> str:
    return os.path.normpath(str(path).replace("\\", "/")).replace("\\", "/")


def _bootstrap_allowed_plugin_roots(
    payload: Mapping[str, Any],
    *,
    plugin_root: Path | None = None,
    project_dir: str | None = None,
    config_dir: Path | None = None,
) -> list[Path]:
    """Return the trusted PACT plugin roots eligible for Read-based bootstrap claim."""
    roots: list[Path] = []

    def _add(candidate: Path | str | None, *, expand: bool = True) -> None:
        if candidate is None:
            return
        text = str(candidate)
        if not text.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            return
        if expand:
            try:
                path = _expand_path_strict(text.replace("\\", "/"), label="plugin_root")
            except ValueError:
                return
        else:
            path = Path(text)
        path_text = str(path)
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in path_text) or not path.is_absolute():
            return
        if path not in roots:
            roots.append(path)

    if plugin_root is not None:
        _add(plugin_root)
    else:
        raw_pact_pr = os.environ.get("PACT_PLUGIN_ROOT")
        if isinstance(raw_pact_pr, str) and raw_pact_pr.strip():
            # Validate raw PACT_PLUGIN_ROOT without .strip() so leading-space values
            # like " /tmp/x" stay relative and are rejected (R61-S1 / NIT-R62-01 Q25).
            if not any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_pact_pr):
                try:
                    raw_pr_path = _expand_path_strict(
                        raw_pact_pr.replace("\\", "/"), label="plugin_root"
                    )
                    if raw_pr_path.is_absolute():
                        _add(plugin_dir(raw_pr_path), expand=False)
                except (OSError, ValueError, RuntimeError):
                    pass
        else:
            try:
                resolved = resolve_plugin_root()
            except (OSError, ValueError, RuntimeError, PactHarnessError):
                resolved = None
            _add(resolved, expand=False)

    _add(config_dir)
    _add(os.environ.get("PLUGIN_ROOT"))
    _add(os.environ.get("ANTIGRAVITY_PLUGIN_ROOT"))
    try:
        home_path = resolve_safe_home()
        _add(home_path / ".gemini" / "config" / "plugins" / "pact", expand=False)
    except (OSError, ValueError, RuntimeError):
        pass
    ag_cfg_dir = os.environ.get("ANTIGRAVITY_CONFIG_DIR")
    if (
        isinstance(ag_cfg_dir, str)
        and ag_cfg_dir.strip()
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in ag_cfg_dir)
    ):
        try:
            expanded_cfg = _expand_path_strict(
                ag_cfg_dir.replace("\\", "/"), label="ANTIGRAVITY_CONFIG_DIR"
            )
        except ValueError:
            expanded_cfg = None
        if expanded_cfg is not None and expanded_cfg.is_absolute():
            _add(expanded_cfg / "plugins" / "pact", expand=False)

    for base in (payload.get("cwd"), project_dir):
        if (
            isinstance(base, str)
            and base.strip()
            and not any(ord(ch) < 32 or ord(ch) == 127 for ch in base)
        ):
            base_norm_sep = base.replace("\\", "/")
            if ".." in base_norm_sep.split("/"):
                continue
            try:
                expanded_base = _expand_path_strict(
                    base_norm_sep, label="project_dir"
                )
            except ValueError:
                continue
            if not expanded_base.is_absolute() or ".." in expanded_base.parts:
                continue
            ws_agents = expanded_base / ".agents"
            ws_plugins = ws_agents / "plugins"
            ws_pact = ws_plugins / "pact"
            try:
                if any(is_symlink_strict(p) for p in (ws_agents, ws_plugins, ws_pact)):
                    continue
            except (OSError, ValueError, RuntimeError):
                continue
            _add(ws_pact, expand=False)
    return roots


def _os_prefix_normalized(path: Path) -> str:
    """Normalize a path while resolving only OS-standard root symlinks (/tmp, /var, /etc, /var/run)."""
    norm = Path(_normalize_compare_path(path))
    if not norm.is_absolute():
        return _normalize_compare_path(norm)
    start, rel = _resolve_os_root_prefix(norm)
    return _normalize_compare_path(start.joinpath(*rel) if rel else start)


def _is_bootstrap_skill_name(value: Any) -> bool:
    """Return True if value names a PACT bootstrap skill (with optional single leading '/')."""
    return (
        isinstance(value, str)
        and value.strip().removeprefix("/").lower() in _BOOTSTRAP_SKILL_NAMES
    )


def _is_bootstrap_read_trigger(
    payload: Mapping[str, Any],
    *,
    plugin_root: Path | None = None,
    project_dir: str | None = None,
    config_dir: Path | None = None,
) -> bool:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, Mapping):
        return False
    native_name = tool_call.get("name")
    if not isinstance(native_name, str):
        return False
    raw_args = tool_call.get("args")
    if not isinstance(raw_args, Mapping):
        return False
    if native_name == "lookup_skill":
        for key in ("skill_name", "name", "skill"):
            if _is_bootstrap_skill_name(raw_args.get(key)):
                return True
        return False
    if native_name == "lookup_skills":
        names = raw_args.get("skill_names")
        if _is_bootstrap_skill_name(names):
            return True
        if isinstance(names, list):
            for entry in names:
                if _is_bootstrap_skill_name(entry):
                    return True
        return False
    if native_name not in ("read_file", "view_file"):
        return False
    normalized_args = normalize_tool_arguments(native_name, raw_args, "Read")
    file_path = normalized_args.get("file_path")
    if not isinstance(file_path, str) or not file_path.strip():
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in file_path):
        return False
    cleaned = file_path.replace("\\", "/")
    cleaned_parts = cleaned.split("/")
    if cleaned_parts[-1] in ("", ".") or ".." in cleaned_parts:
        return False
    try:
        raw_path = _expand_path_strict(cleaned, label="file_path")
    except ValueError:
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(raw_path)) or ".." in raw_path.parts:
        return False
    if not raw_path.is_absolute():
        base_dir = payload.get("cwd")
        if not isinstance(base_dir, str) or not base_dir.strip():
            base_dir = project_dir
        if not isinstance(base_dir, str) or not base_dir.strip():
            return False
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in base_dir):
            return False
        base_cleaned = base_dir.replace("\\", "/")
        if ".." in base_cleaned.split("/"):
            return False
        try:
            expanded_base = _expand_path_strict(base_cleaned, label="cwd")
        except ValueError:
            return False
        if not expanded_base.is_absolute() or ".." in expanded_base.parts:
            return False
        raw_path = expanded_base / raw_path
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in str(raw_path)) or ".." in raw_path.parts:
            return False

    norm_path = Path(_normalize_compare_path(raw_path))
    if len(norm_path.parts) < 4 or norm_path.parts[-3:] != (
        "skills",
        "pact-bootstrap",
        "SKILL.md",
    ):
        return False

    candidate_root = norm_path.parents[2]
    # R63-C-S1: Refuse symlinks on SKILL.md, pact-bootstrap, skills, candidate_root,
    # and (for workspace-local .agents/plugins/pact roots) .agents/plugins and .agents
    # without rejecting benign OS-level prefix symlinks (e.g. /var -> /private/var).
    symlink_check_paths: list[Path] = [
        norm_path,
        norm_path.parent,
        norm_path.parents[1],
        candidate_root,
    ]
    if len(candidate_root.parts) >= 4 and candidate_root.parts[-3:] == (
        ".agents",
        "plugins",
        "pact",
    ):
        symlink_check_paths.append(candidate_root.parent)
        symlink_check_paths.append(candidate_root.parents[1])
    try:
        if any(is_symlink_strict(p) for p in symlink_check_paths):
            return False
        candidate_norm = _normalize_compare_path(candidate_root)
        candidate_os_norm = _os_prefix_normalized(candidate_root)
    except (OSError, ValueError, RuntimeError):
        return False

    for allowed_root in _bootstrap_allowed_plugin_roots(
        payload,
        plugin_root=plugin_root,
        project_dir=project_dir,
        config_dir=config_dir,
    ):
        try:
            if candidate_norm == _normalize_compare_path(allowed_root):
                return True
            if candidate_os_norm == _os_prefix_normalized(allowed_root):
                return True
        except (OSError, ValueError, RuntimeError):
            continue
        try:
            allowed_resolved = _normalize_compare_path(allowed_root.resolve())
        except (OSError, ValueError, RuntimeError):
            allowed_resolved = None
        if allowed_resolved and candidate_os_norm == allowed_resolved:
            return True
    return False


def _with_resolved_role(
    payload: Mapping[str, Any],
    role: str,
    agent_type: str | None = None,
    *,
    agent_name: str | None = None,
    team_name: str | None = None,
) -> dict[str, Any]:
    updated = dict(payload)
    updated["role"] = role
    if role == "teammate":
        safe_type = _sanitize_teammate_agent_type(agent_type)
        if safe_type:
            updated["agentType"] = safe_type
        elif is_lead_impersonating_value(updated.get("agentType")):
            updated.pop("agentType", None)
        safe_name = _sanitize_teammate_agent_name(agent_name)
        if safe_name:
            updated["agentName"] = safe_name
        else:
            updated.pop("agentName", None)
    elif role != "lead":
        if is_lead_impersonating_value(updated.get("agentType")):
            updated.pop("agentType", None)
        if is_lead_impersonating_value(updated.get("agentName")):
            updated.pop("agentName", None)
        safe_type = _sanitize_teammate_agent_type(agent_type)
        if safe_type:
            updated["agentType"] = safe_type
    elif agent_type:
        updated["agentType"] = agent_type
    if (
        team_name
        and not (isinstance(updated.get("teamName"), str) and updated["teamName"].strip())
        and not (isinstance(updated.get("team_name"), str) and updated["team_name"].strip())
    ):
        updated["teamName"] = team_name
    return updated


def _synthesize_session_start_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    synthesized: dict[str, Any] = {
        "hookEventName": "SessionStart",
        "source": "startup",
        "role": "lead",
    }
    for key in ("conversationId", "cwd", "workspacePaths", "transcriptPath", "teamName", "team_name"):
        if key in payload:
            synthesized[key] = payload[key]
    return synthesized


_ORIG_EXCLUSIVE_FILE_LOCK = _exclusive_file_lock
