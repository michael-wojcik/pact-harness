"""Bridge-side team config mirroring and board-ownership coordination for Antigravity.

Location: python/src/pact_harness/adapters/_antigravity_team.py
Summary: Resolves session team names, detects Kimi/Antigravity board-owned
         teams safely without clobbering foreign state, mirrors session lead
         and spawned specialist rosters into PACT_HOME/teams/<team>/config.json,
         and wraps best-effort pending queue enqueueing.
Used by: adapters/antigravity_bridge.py and tests/test_antigravity_board.py.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence, TextIO

from ..contract import EventV1
from ..errors import PactHarnessError
from ..mcp.board import is_lead_impersonating_value
from ..paths import is_symlink_strict, resolve_reject_eloop
from .antigravity import TEAMMATE_FALLBACK_AGENT_TYPE
from ._antigravity_config import (
    AntigravityBridgeError,
    LEGACY_PROJECTION_LOCK_FILENAME,
    MAX_CONFIG_BYTES,
    MIRRORED_BY_TAG,
    UnsafeStatePathError,
    _BOARD_SLUG_RE,
    _SAFE_PATH_COMPONENT_RE,
    _SECRETARY_AGENT_TYPE,
    _SECRETARY_MEMBER_NAME,
    _UNSAFE_SLUG_CHARS_RE,
    _VENDORED_SESSION_TEAM_RE,
    _expand_path_strict,
    _has_unsafe_path_chars,
    _is_synthetic_session_key,
    _normalize_member_name,
    _open_read_regular_safe,
    _resolve_override,
    _role_session_key,
    _sanitize_project_dir,
    _stderr_log,
    _strip_pact_namespace,
)
from ._antigravity_state import (
    _assert_safe_regular_state_file,
    _exclusive_file_lock,
    _read_json_safe,
    _safe_dir_fd,
    _write_json_atomic_safe,
    enqueue_pending_steps,
    harness_state_dir,
)


# ─── Team & specialist mirroring (BLK-10, BLK-13, MIN-03) ────────────────────


def _normalize_team_name(raw_name: str) -> str:
    """Validate path safety and normalize a team name for bridge/vendored parity.

    Refuses unsafe path components (``/``, ``..``, control chars, etc.) with
    ``ValueError``. Preserves already-valid ``board_legacy.py`` SAFE_COMPONENT
    slugs (``^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$``, <= 64 chars) AND vendored
    ``generate_team_name()`` outputs (``^session-[a-f0-9-]{1,56}$``, e.g.
    ``session--e-`` for non-UUID session IDs) verbatim so bridge mirroring never
    diverges from vendored hooks (R22-C-B1 / R24-C-S2). Real UUID team names
    (``session-xxxxxxxx``) satisfy both vendored ``generate_team_name()`` and
    ``board_legacy.SAFE_COMPONENT``. Non-conforming safe identifiers (e.g.
    ``Session_ABC_123`` -> ``session-abc-123``) normalize to ``_BOARD_SLUG_RE``
    (COLD-N8).
    """
    if (
        not isinstance(raw_name, str)
        or not raw_name
        or not _SAFE_PATH_COMPONENT_RE.fullmatch(raw_name)
    ):
        raise ValueError(f"unsafe team name: {raw_name!r}")
    if len(raw_name) <= 64 and (
        _BOARD_SLUG_RE.fullmatch(raw_name)
        or _VENDORED_SESSION_TEAM_RE.fullmatch(raw_name)
    ):
        return raw_name
    slug = re.sub(r"[^a-z0-9-]+", "-", raw_name.lower()).strip("-")[:64].rstrip("-")
    if slug and _BOARD_SLUG_RE.fullmatch(slug):
        return slug
    digest = hashlib.sha256(raw_name.encode("utf-8")).hexdigest()[:8]
    return f"session-{digest}"


def team_name_for_session(session_id: str) -> str:
    """Derive the session team name matching vendored ``generate_team_name`` (R22-C-B1 / R24-C-S2).

    Matches ``pact_context.py::generate_team_name()`` character-for-character
    for all non-empty ``[a-f0-9-]`` prefixes (including non-UUID trailing-hyphen
    names such as ``my-test-1`` -> ``session--e-``); real UUIDs (``session-xxxxxxxx``)
    satisfy both vendored hooks and ``board_legacy.SAFE_COMPONENT``.
    """
    cleaned = str(session_id or "")
    suffix = re.sub(r"[^a-f0-9-]", "", cleaned[:8])
    return f"session-{suffix}" if suffix else "session-00000000"


def _project_slug(project_dir: str | None) -> str:
    if not project_dir:
        return ""
    try:
        name = Path(project_dir).resolve().name
    except (OSError, RuntimeError, ValueError):
        name = Path(project_dir).name
    return _UNSAFE_SLUG_CHARS_RE.sub("_", name) if name else ""


def _path_chain_has_symlink(root: Path, *parts: str) -> bool:
    """Return True if any intermediate component below ``root`` is a symlink or unreadable."""
    current = Path(root)
    for part in parts:
        current = current / part
        try:
            if is_symlink_strict(current):
                return True
        except (OSError, ValueError):
            return True
    return False


def resolve_session_team_name(
    state_root: Path,
    session_id: str,
    project_dir: str | None = None,
    *,
    fallback_project_dir: str | None = None,
) -> str:
    """Return the session's persisted ``team_name`` when available, else derive it.

    Verifies every intermediate path component under ``<state_root>/pact-sessions``
    is not a symlink before reading ``pact-session-context.json``. Checks
    ``fallback_project_dir`` (R36-S2) when ``project_dir`` has no session context.
    """
    safe_sid = _UNSAFE_SLUG_CHARS_RE.sub("_", str(session_id or ""))
    if safe_sid:
        root = Path(state_root)
        seen_slugs: set[str] = set()
        for candidate_dir in (project_dir, _sanitize_project_dir(fallback_project_dir)):
            slug = _project_slug(candidate_dir)
            if not slug or slug in seen_slugs:
                continue
            seen_slugs.add(slug)
            if _path_chain_has_symlink(
                root, "pact-sessions", slug, safe_sid, "pact-session-context.json"
            ):
                continue
            ctx_path = (
                root
                / "pact-sessions"
                / slug
                / safe_sid
                / "pact-session-context.json"
            )
            try:
                data = _read_json_safe(ctx_path)
            except UnsafeStatePathError:
                data = None
            if isinstance(data, dict):
                persisted = data.get("team_name")
                if (
                    isinstance(persisted, str)
                    and persisted
                    and _SAFE_PATH_COMPONENT_RE.fullmatch(persisted)
                ):
                    return _normalize_team_name(persisted)
    return team_name_for_session(session_id)


def _is_kimi_legacy_owned(state_root: Path) -> bool:
    """True when the Kimi Code MCP board owns legacy PACT_HOME/teams & tasks."""
    root = Path(state_root)
    if is_symlink_strict(root):
        return False
    kimi_dir = root / "kimi-code"
    if is_symlink_strict(kimi_dir):
        return False
    marker = kimi_dir / "legacy-project.json"
    if is_symlink_strict(marker):
        return False
    try:
        os.lstat(marker)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _is_team_board_owned(state_root: Path, normalized_team: str) -> bool:
    """Per-team ownership check for Antigravity bridge writes (R5-B3(a)).

    Must be called while holding ``_acquire_legacy_projection_lock(state_root)``.
    1. If ``<state_root>/kimi-code/legacy-project.json`` exists -> True (preserve
       Kimi Code full yield untouched).
    2. Inspect ``<state_root>/teams/<normalized_team>/config.json`` via
       ``O_NOFOLLOW`` / ``dir_fd``:
       - Missing team dir or missing ``config.json`` -> False (new session team
         not yet owned by MCP Board; allow bridge mirroring for ``/pact-bootstrap``).
       - Regular JSON dict carrying ``mirroredBy == "antigravity-bridge"`` -> False
         (still owned by the bridge).
       - Symlink or non-regular file (e.g. FIFO) -> raises ``UnsafeStatePathError``.
       - Corrupt/unreadable non-empty file -> returns False so ``_ensure_team_locked``
         raises ``AntigravityBridgeError`` without clobbering it.
       - Valid JSON dict WITHOUT ``mirroredBy == "antigravity-bridge"`` -> True
         (owned by MCP Board ``pact_team_create`` or Claude Code; YIELD).
    """
    root = Path(state_root)
    if _is_kimi_legacy_owned(root):
        return True

    team_dir = root / "teams" / normalized_team
    config_path = team_dir / "config.json"
    with _safe_dir_fd(
        team_dir,
        anchor=root,
        create=False,
        allow_legacy_read_exec_roots=frozenset({"teams"}),
    ) as team_fd:
        if team_fd is None:
            return False
        try:
            st = os.stat(config_path.name, dir_fd=team_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        _assert_safe_regular_state_file(st, "team config", config_path)
        if st.st_size == 0:
            return False
        try:
            raw_bytes = _open_read_regular_safe(
                config_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=team_fd
            )
            doc = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except UnsafeStatePathError:
            raise
        except (OSError, ValueError, RecursionError):
            # Preserve fail-closed behavior in _ensure_team_locked (raises
            # AntigravityBridgeError without clobbering corrupt/oversized files).
            return False
        if not isinstance(doc, dict):
            return False
        return doc.get("mirroredBy") != MIRRORED_BY_TAG


def _is_same_session_antigravity_board_team(
    state_root: Path,
    normalized_team: str,
    *,
    session_id: str,
    cwd: str,
) -> Path | None:
    """Verify ``teams/<normalized_team>`` belongs to this project & session's Antigravity MCP board (R13-S3 / R14-B2 / R14-N1).

    Must be called while holding ``_acquire_legacy_projection_lock(state_root)``.
    Returns the verified canonical project ``Path`` on success, or ``None`` (fail
    closed) on Kimi/Claude-owned teams, missing/malformed ``antigravity/legacy-project.json``
    (including missing or mismatched mandatory ``legacy_root``), permissive directory/file
    modes (>0700 / >0600), foreign UID, symlinks, non-existent/non-directory/cross-project
    ``cwd``, or mismatched ``leadSessionId``.
    """
    session_id_str = str(session_id or "").strip()
    if not session_id_str or _is_synthetic_session_key(
        session_id_str, _role_session_key(session_id_str)
    ):
        return None

    root = Path(state_root)
    euid = os.geteuid() if hasattr(os, "geteuid") else None

    # 1. Validate <state_root>/antigravity (0700, non-symlink, same UID) and
    #    legacy-project.json (0600, regular non-symlink, same UID, project match).
    ag_dir = root / "antigravity"
    marker_path = ag_dir / "legacy-project.json"
    try:
        with _safe_dir_fd(ag_dir, anchor=root, create=False) as ag_fd:
            if ag_fd is None:
                return None
            ag_st = os.fstat(ag_fd)
            if not stat.S_ISDIR(ag_st.st_mode) or stat.S_IMODE(ag_st.st_mode) & 0o7077:
                return None
            if euid is not None and ag_st.st_uid != euid:
                return None
            try:
                m_st = os.stat(marker_path.name, dir_fd=ag_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if (
                stat.S_ISLNK(m_st.st_mode)
                or not stat.S_ISREG(m_st.st_mode)
                or stat.S_IMODE(m_st.st_mode) & 0o7077
            ):
                return None
            if euid is not None and m_st.st_uid != euid:
                return None
            marker_bytes = _open_read_regular_safe(
                marker_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=ag_fd
            )
            marker = json.loads(marker_bytes.decode("utf-8"))
    except (OSError, ValueError, RecursionError, UnsafeStatePathError):
        return None

    if not isinstance(marker, dict):
        return None
    marker_v = marker.get("v")
    if isinstance(marker_v, bool) or marker_v != 1:
        return None
    project_id = marker.get("project_id")
    if not isinstance(project_id, str) or not project_id.strip():
        return None
    if marker.get("namespace") not in (None, "antigravity"):
        return None
    canonical_raw = marker.get("canonical_path")
    if (
        not isinstance(canonical_raw, str)
        or not canonical_raw.strip()
        or _has_unsafe_path_chars(canonical_raw)
        or not Path(canonical_raw).is_absolute()
    ):
        return None
    legacy_root_raw = marker.get("legacy_root")
    if (
        not isinstance(legacy_root_raw, str)
        or not legacy_root_raw.strip()
        or _has_unsafe_path_chars(legacy_root_raw)
        or not Path(legacy_root_raw).is_absolute()
    ):
        return None
    if cwd is not None and not isinstance(cwd, str):
        return None
    raw_cwd = "" if cwd is None else cwd
    if _has_unsafe_path_chars(raw_cwd):
        return None
    try:
        if Path(legacy_root_raw).resolve(strict=True) != root.resolve(strict=True):
            return None
        canonical_project = Path(canonical_raw).resolve(strict=True)
        if _has_unsafe_path_chars(str(canonical_project)):
            return None
        if not raw_cwd.strip():
            resolved_cwd = Path.cwd().resolve(strict=True)
        else:
            expanded_cwd = _expand_path_strict(raw_cwd, label="cwd")
            if (
                _has_unsafe_path_chars(str(expanded_cwd))
                or not expanded_cwd.is_absolute()
                or ".." in expanded_cwd.parts
            ):
                return None
            resolved_cwd = expanded_cwd.resolve(strict=True)
        if _has_unsafe_path_chars(str(resolved_cwd)):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    if not canonical_project.is_dir() or not resolved_cwd.is_dir():
        return None
    if not resolved_cwd.is_relative_to(canonical_project):
        return None

    # 2. Validate <state_root>/teams/<normalized_team> (0700, non-symlink, same UID)
    #    and config.json (0600, regular non-symlink, same UID, same team & leadSessionId).
    team_dir = root / "teams" / normalized_team
    config_path = team_dir / "config.json"
    try:
        with _safe_dir_fd(team_dir, anchor=root, create=False) as team_fd:
            if team_fd is None:
                return None
            t_st = os.fstat(team_fd)
            if not stat.S_ISDIR(t_st.st_mode) or stat.S_IMODE(t_st.st_mode) & 0o7077:
                return None
            if euid is not None and t_st.st_uid != euid:
                return None
            try:
                c_st = os.stat(config_path.name, dir_fd=team_fd, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if (
                stat.S_ISLNK(c_st.st_mode)
                or not stat.S_ISREG(c_st.st_mode)
                or stat.S_IMODE(c_st.st_mode) & 0o7077
            ):
                return None
            if euid is not None and c_st.st_uid != euid:
                return None
            cfg_bytes = _open_read_regular_safe(
                config_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=team_fd
            )
            doc = json.loads(cfg_bytes.decode("utf-8"))
    except (OSError, ValueError, RecursionError, UnsafeStatePathError):
        return None

    if not isinstance(doc, dict):
        return None
    if doc.get("mirroredBy") == MIRRORED_BY_TAG:
        return None
    if doc.get("name") != normalized_team:
        return None
    if doc.get("leadSessionId") != session_id_str:
        return None
    return canonical_project if isinstance(doc.get("members"), list) else None


@contextlib.contextmanager
def _acquire_legacy_projection_lock(state_root: Path) -> Iterator[None]:
    """Acquire ``<state_root>/pact-harness/.legacy-projection.lock`` shared with ``mcp/board_legacy.py``."""
    root = Path(state_root)
    state_dir = harness_state_dir(root)
    lock_path = state_dir / LEGACY_PROJECTION_LOCK_FILENAME
    with _safe_dir_fd(state_dir, anchor=root, create=True) as state_fd:
        assert state_fd is not None
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=state_fd):
            yield


def _safe_cwd_fallback() -> str:
    """Return a validated canonical ``Path.cwd()`` or ``"."`` if process cwd is unsafe or unresolvable (R122-ARCH-N2)."""
    try:
        resolved = resolve_reject_eloop(Path.cwd())
    except (OSError, ValueError, RuntimeError):
        return "."
    return _sanitize_project_dir(str(resolved)) or "."


def _normalize_team_cwd(cwd: str | None) -> str:
    """Resolve empty or relative team member ``cwd`` to a validated absolute path without stripping spaces (R6-B2 / R60-C-S1 / COLD-R121-N1 / R122-ARCH-N2)."""
    raw = cwd if isinstance(cwd, str) else ""
    if not raw.strip() or _has_unsafe_path_chars(raw):
        return _safe_cwd_fallback()
    try:
        expanded = _expand_path_strict(raw, label="cwd")
        expanded_str = str(expanded)
        if not expanded_str.strip() or _has_unsafe_path_chars(expanded_str):
            return _safe_cwd_fallback()
        resolved = resolve_reject_eloop(expanded)
    except (OSError, ValueError, RuntimeError):
        return _safe_cwd_fallback()
    return _sanitize_project_dir(str(resolved)) or _safe_cwd_fallback()


def _ensure_team_locked(
    team_dir: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
    dir_fd: int | None = None,
) -> dict[str, Any] | None:
    """Create or read ``config.json`` under an already-held team lock.

    Refuses to overwrite an existing non-empty ``config.json`` on read/parse error
    so transient failures or manual edits cannot wipe an active roster.
    Returns ``None`` when an existing ``config.json`` belongs to a different
    ``leadSessionId`` or team name so colliding 8-hex session prefixes never
    corrupt another session's mirror (R22-C-B1).
    Omits ephemeral hook ``leadProcess`` (F-20) and tags ``mirroredBy`` (§4.6).
    """
    config_path = team_dir / "config.json"
    existing_size: int | None = None
    try:
        st = (
            os.stat(config_path.name, dir_fd=dir_fd, follow_symlinks=False)
            if dir_fd is not None
            else os.lstat(str(config_path))
        )
    except FileNotFoundError:
        st = None
    if st is not None:
        if stat.S_ISLNK(st.st_mode):
            raise UnsafeStatePathError(f"refusing symlinked team config: {config_path}")
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeStatePathError(f"refusing non-regular team config: {config_path}")
        existing_size = st.st_size

    existing = _read_json_safe(config_path, dir_fd=dir_fd)
    if existing is not None and isinstance(existing.get("members"), list):
        expected_sid = str(session_id or "").strip()
        existing_sid = (
            existing.get("leadSessionId").strip()
            if isinstance(existing.get("leadSessionId"), str)
            else ""
        )
        if (
            not expected_sid
            or not existing_sid
            or existing.get("name") != team_name
            or existing_sid != expected_sid
        ):
            return None
        return existing
    if existing_size is not None and existing_size > 0:
        raise AntigravityBridgeError(
            f"refusing to overwrite unreadable existing team config: {config_path}"
        )

    clean_session_id = str(session_id or "").strip()
    now_ms = int(time.time() * 1000)
    config: dict[str, Any] = {
        "name": team_name,
        "createdAt": now_ms,
        "leadAgentId": f"team-lead@{team_name}",
        "leadSessionId": clean_session_id,
        "mirroredBy": MIRRORED_BY_TAG,
        "members": [
            {
                "agentId": f"team-lead@{team_name}",
                "name": "team-lead",
                "agentType": "team-lead",
                "joinedAt": now_ms,
                "tmuxPaneId": "leader",
                "cwd": _normalize_team_cwd(cwd),
                "subscriptions": [],
                "backendType": "in-process",
                "leadSessionId": clean_session_id,
            }
        ],
    }
    _write_json_atomic_safe(config_path, config, dir_fd=dir_fd)
    return config


def ensure_team(
    state_root: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
) -> dict[str, Any] | None:
    """Create the Claude-shaped session team mirror if absent (locked & idempotent).

    Acquires ``<state_root>/pact-harness/.legacy-projection.lock`` (shared with
    ``mcp/board_legacy.py``) and yields ownership without writing when
    ``<state_root>/kimi-code/legacy-project.json`` exists, when
    ``teams/<team_name>/config.json`` already exists without
    ``mirroredBy == "antigravity-bridge"`` (R5-B3(a) / §4.6), or when an
    existing bridge-mirrored config belongs to a different ``leadSessionId``
    (R22-C-B1).
    """
    if not team_name:
        return None
    normalized_team = _normalize_team_name(team_name)
    root = Path(state_root)
    with _acquire_legacy_projection_lock(root):
        if _is_team_board_owned(root, normalized_team):
            return None
        team_dir = root / "teams" / normalized_team
        inboxes_dir = team_dir / "inboxes"
        with _safe_dir_fd(team_dir, anchor=root, create=True) as team_fd:
            assert team_fd is not None
            lock_path = team_dir / ".config.lock"
            with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=team_fd):
                with _safe_dir_fd(
                    inboxes_dir,
                    anchor=root,
                    create=False,
                    allow_legacy_read_exec_roots=frozenset({"teams"}),
                ):
                    pass
                config = _ensure_team_locked(
                    team_dir,
                    team_name=normalized_team,
                    session_id=session_id,
                    cwd=cwd,
                    dir_fd=team_fd,
                )
                if config is None:
                    return None
                with _safe_dir_fd(inboxes_dir, anchor=root, create=True):
                    pass
                return config


def record_team_member(
    state_root: Path,
    *,
    team_name: str,
    session_id: str,
    cwd: str,
    name: str,
    agent_type: str,
) -> dict[str, Any] | None:
    """Mirror one spawned specialist into ``config.json`` and ``inboxes/<name>.json``.

    Acquires ``<state_root>/pact-harness/.legacy-projection.lock`` (shared with
    ``mcp/board_legacy.py``) and holds an exclusive team lock across
    read-modify-write so concurrent ``PostToolUse`` subprocesses never drop
    sibling members from ``config.json``. Normalizes ``name`` to a strict
    board-safe slug (``R14-B1``) and refuses to overwrite or duplicate the team
    lead. On same-session, same-project Antigravity MCP board-owned teams
    (``R13-S3`` / ``R14-B2``), appends per-member ``"mirroredBy": "antigravity-bridge"``
    entries using the verified canonical project ``cwd`` and ensures
    ``inboxes/<name>.json`` while leaving top-level ``config.json`` board-owned.
    Yields without writing on Kimi Code, Claude Code, cross-session, or
    cross-project board-owned teams.
    """
    raw_name = str(name or "").strip()
    if not team_name or not raw_name:
        return None
    normalized_team = _normalize_team_name(team_name)
    member_name = _normalize_member_name(raw_name)
    if (
        member_name == "team-lead"
        or is_lead_impersonating_value(raw_name)
        or is_lead_impersonating_value(member_name)
    ):
        return None
    raw_agent_type = str(agent_type or "").strip()
    clean_agent_type = (
        _strip_pact_namespace(raw_agent_type).strip() if raw_agent_type else ""
    )
    if is_lead_impersonating_value(raw_agent_type) or is_lead_impersonating_value(
        clean_agent_type
    ):
        clean_agent_type = TEAMMATE_FALLBACK_AGENT_TYPE
    effective_agent_type = clean_agent_type or (
        TEAMMATE_FALLBACK_AGENT_TYPE
        if is_lead_impersonating_value(member_name)
        else member_name
    )

    root = Path(state_root)
    with _acquire_legacy_projection_lock(root):
        board_owned = _is_team_board_owned(root, normalized_team)
        board_canonical_project: Path | None = None
        if board_owned:
            if _is_kimi_legacy_owned(root):
                return None
            board_canonical_project = _is_same_session_antigravity_board_team(
                root, normalized_team, session_id=session_id, cwd=cwd
            )
            if board_canonical_project is None:
                return None
        team_dir = root / "teams" / normalized_team
        inboxes_dir = team_dir / "inboxes"
        config_path = team_dir / "config.json"
        lock_path = team_dir / ".config.lock"

        with _safe_dir_fd(team_dir, anchor=root, create=not board_owned) as team_fd:
            if team_fd is None:
                return None
            with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=team_fd):
                if board_owned:
                    config = _read_json_safe(config_path, dir_fd=team_fd)
                    if (
                        not isinstance(config, dict)
                        or config.get("name") != normalized_team
                        or config.get("leadSessionId") != str(session_id or "").strip()
                        or not isinstance(config.get("members"), list)
                    ):
                        return None
                else:
                    # Pre-validate any already-existing inboxes/ dir before creating
                    # a brand-new config.json so tampered inboxes/ never leaves partial state.
                    with _safe_dir_fd(
                        inboxes_dir,
                        anchor=root,
                        create=False,
                        allow_legacy_read_exec_roots=frozenset({"teams"}),
                    ):
                        pass
                    config = _ensure_team_locked(
                        team_dir,
                        team_name=normalized_team,
                        session_id=session_id,
                        cwd=cwd,
                        dir_fd=team_fd,
                    )
                    if config is None:
                        return None
                lead_agent_id = config.get("leadAgentId")
                lead_prefix = (
                    lead_agent_id.split("@", 1)[0].strip().lower()
                    if isinstance(lead_agent_id, str) and "@" in lead_agent_id
                    else ""
                )
                if lead_prefix and member_name == lead_prefix:
                    return None
                members = config.get("members")
                if not isinstance(members, list):
                    members = []
                    config["members"] = members
                known = any(
                    isinstance(member, dict) and member.get("name") == member_name
                    for member in members
                )
                if not known:
                    member_cwd = (
                        str(board_canonical_project)
                        if board_owned and board_canonical_project is not None
                        else _normalize_team_cwd(cwd)
                    )
                    member_entry: dict[str, Any] = {
                        "agentId": f"{member_name}@{normalized_team}",
                        "name": member_name,
                        "agentType": effective_agent_type,
                        "joinedAt": int(time.time() * 1000),
                        "cwd": member_cwd,
                        "subscriptions": [],
                        "backendType": "in-process",
                    }
                    if board_owned:
                        member_entry["mirroredBy"] = MIRRORED_BY_TAG
                    members.append(member_entry)
                    stopped = config.get("stopped")
                    if isinstance(stopped, list):
                        remaining = [
                            entry
                            for entry in stopped
                            if not (
                                isinstance(entry, dict)
                                and entry.get("name") == member_name
                            )
                        ]
                        if remaining:
                            config["stopped"] = remaining
                        else:
                            config.pop("stopped", None)

                # Validate/open inboxes/ and any pre-existing inbox file BEFORE writing
                # config.json so tampered inboxes/ or inbox files never leave partial mutation (R29-B1).
                with _safe_dir_fd(
                    inboxes_dir,
                    anchor=root,
                    create=True,
                    allow_tighten_preexisting=not board_owned,
                ) as inboxes_fd:
                    assert inboxes_fd is not None
                    inbox_path = inboxes_dir / f"{member_name}.json"
                    try:
                        inbox_st = os.stat(
                            inbox_path.name, dir_fd=inboxes_fd, follow_symlinks=False
                        )
                    except FileNotFoundError:
                        inbox_st = None
                    if inbox_st is not None:
                        _assert_safe_regular_state_file(
                            inbox_st, "inbox file", inbox_path, strict_mode=True
                        )
                    if not known:
                        _write_json_atomic_safe(config_path, config, dir_fd=team_fd)
                    if inbox_st is None:
                        _write_json_atomic_safe(
                            inbox_path,
                            {"name": member_name, "team": normalized_team, "messages": []},
                            dir_fd=inboxes_fd,
                        )
                return config


def _team_name_for_event(state_root: Path, event: EventV1) -> str:
    """Honor explicit ``event.team.name`` when safe, else resolve session team name."""
    if (
        event.team is not None
        and isinstance(event.team.name, str)
        and event.team.name
        and _SAFE_PATH_COMPONENT_RE.fullmatch(event.team.name)
    ):
        return _normalize_team_name(event.team.name)
    project_dir = event.session.project_dir or event.session.cwd
    return resolve_session_team_name(state_root, event.session.id, project_dir)


def _mirror_session_team(
    state_root: Path,
    event: EventV1,
    *,
    stderr: TextIO | None = None,
) -> None:
    if event.actor.role != "lead":
        return
    project_dir = event.session.project_dir or event.session.cwd
    team_name = _team_name_for_event(state_root, event)
    try:
        ensure_team(
            state_root,
            team_name=team_name,
            session_id=event.session.id,
            cwd=project_dir,
        )
    except (OSError, RuntimeError, ValueError, PactHarnessError) as exc:
        _stderr_log(stderr, f"pact-antigravity: team mirror skipped: {exc}")


def _mirror_spawned_member(
    state_root: Path,
    event: EventV1,
    *,
    stderr: TextIO | None = None,
) -> None:
    if (
        event.kind != "tool.post"
        or event.actor.role != "lead"
        or event.tool is None
        or event.tool.canonical != "Agent"
    ):
        return
    tool_input = event.tool.input
    raw_type = tool_input.get("subagent_type")
    subagent_type = raw_type.strip() if isinstance(raw_type, str) and raw_type.strip() else ""
    raw_name = tool_input.get("name")
    member_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else ""
    if member_name and is_lead_impersonating_value(member_name):
        return
    type_was_lead = bool(subagent_type and is_lead_impersonating_value(subagent_type))
    if type_was_lead:
        subagent_type = TEAMMATE_FALLBACK_AGENT_TYPE
        if not member_name:
            return

    stripped_type = _strip_pact_namespace(subagent_type).strip() if subagent_type else ""
    stripped_type_lower = stripped_type.lower()
    # Do not mirror anonymous/cold-reviewer general-purpose subagents into the PACT roster.
    if stripped_type_lower == "general-purpose" or (
        not stripped_type_lower and member_name.lower() == "general-purpose"
    ):
        return

    if not member_name:
        member_name = (
            _SECRETARY_MEMBER_NAME
            if stripped_type_lower == _SECRETARY_AGENT_TYPE
            else stripped_type
        )
    if not member_name:
        return

    project_dir = event.session.project_dir or event.session.cwd
    team_name = _team_name_for_event(state_root, event)
    try:
        record_team_member(
            state_root,
            team_name=team_name,
            session_id=event.session.id,
            cwd=project_dir,
            name=member_name,
            agent_type=subagent_type or member_name,
        )
    except (OSError, RuntimeError, ValueError, PactHarnessError) as exc:
        _stderr_log(stderr, f"pact-antigravity: specialist mirror skipped: {exc}")


def _enqueue_pending_safe(
    state_root: Path,
    session_id: str,
    steps: Sequence[Mapping[str, Any]],
    *,
    stderr: TextIO | None = None,
) -> None:
    if not steps:
        return
    try:
        enqueue_pending_steps(state_root, session_id, steps)
    except Exception as exc:  # noqa: BLE001 -- advisory side effect must never break hook decisions
        _stderr_log(stderr, f"pact-antigravity: pending queue skipped: {exc}")


_ORIG_EXCLUSIVE_FILE_LOCK = _exclusive_file_lock
