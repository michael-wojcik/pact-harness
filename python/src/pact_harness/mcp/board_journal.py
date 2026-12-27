"""Canonical vendored PACT journal events contained by one board project.

Location: python/src/pact_harness/mcp/board_journal.py
Summary: Builds canonical session-journal event records and appends pending
         journal entries safely under ``<state_root>/<namespace>/board/projects/``
         using dir_fd/O_NOFOLLOW containment and event_id deduplication.
Used by: pact_harness.mcp.board (task_created_event, agent_handoff_event,
         flush_pending, session_directory, VALID_NAMESPACES, _is_foreign_owner,
         _scrub_json_surrogates),
         pact_harness.mcp.board_legacy (_is_foreign_owner,
         _scrub_json_surrogates, VALID_NAMESPACES),
         pact_harness.mcp.board_tools (_scrub_json_surrogates),
         pact_harness.mcp.server (_scrub_json_surrogates).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Mapping

from ..runtime.decode import scrub_surrogates

FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_JOURNAL_BYTES = 32 * 1024 * 1024
VALID_NAMESPACES: frozenset[str] = frozenset({"kimi-code", "antigravity"})
PROJECT_ID_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _scrub_json_surrogates(value: Any) -> Any:
    """Recursively replace lone UTF-16 surrogates in JSON-like payloads with ``U+FFFD``."""
    if isinstance(value, str):
        return scrub_surrogates(value)
    if isinstance(value, Mapping):
        return {
            (scrub_surrogates(k) if isinstance(k, str) else k): _scrub_json_surrogates(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_json_surrogates(item) for item in value]
    if isinstance(value, tuple):
        return [_scrub_json_surrogates(item) for item in value]
    return value


def _validate_namespace(namespace: str) -> str:
    if not isinstance(namespace, str) or namespace not in VALID_NAMESPACES:
        raise ValueError(f"unsupported board namespace: {namespace!r}")
    return namespace


def _validate_project_id(project_id: str) -> str:
    if not isinstance(project_id, str) or PROJECT_ID_PATTERN.fullmatch(project_id) is None:
        from .board import BoardError

        raise BoardError("invalid_project", f"invalid board project_id: {project_id!r}")
    return project_id


def session_component(session_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", session_id).strip("_")[:64] or "session"
    suffix = hashlib.sha256(scrub_surrogates(session_id).encode("utf-8")).hexdigest()[:12]
    return f"{safe}-{suffix}"


def session_directory(
    root: str | Path,
    project_id: str,
    session_id: str,
    *,
    namespace: str = "kimi-code",
) -> Path:
    validated_namespace = _validate_namespace(namespace)
    validated_project_id = _validate_project_id(project_id)
    return (
        Path(root)
        / validated_namespace
        / "board"
        / "projects"
        / validated_project_id
        / "sessions"
        / session_component(session_id)
    )


def task_created_event(team: Mapping[str, Any], task: Mapping[str, Any], event_id: str) -> dict[str, Any]:
    return {
        "v": 1,
        "type": "task_created",
        "ts": task["created_at"],
        "event_id": event_id,
        "session_id": team["session_id"],
        "task_id": task["id"],
        "team": team["name"],
        "subject": task["subject"],
    }


def agent_handoff_event(
    team: Mapping[str, Any],
    task: Mapping[str, Any],
    event_id: str,
) -> dict[str, Any]:
    return {
        "v": 1,
        "type": "agent_handoff",
        "ts": task["updated_at"],
        "event_id": event_id,
        "session_id": team["session_id"],
        "agent": task["owner"],
        "task_id": task["id"],
        "task_subject": task["subject"],
        "handoff": task["metadata"]["handoff"],
        "team": team["name"],
        "revision_number": task["metadata"].get("revision_number", 1),
    }


def _dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _file_flags(extra: int) -> int:
    return extra | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


def _is_foreign_owner(info: os.stat_result) -> bool:
    """Return True on POSIX when ``info.st_uid`` does not match the effective UID."""
    return os.name == "posix" and hasattr(os, "geteuid") and info.st_uid != os.geteuid()


def _open_session_directory(project_fd: int, session_id: str) -> int:
    created_sessions = False
    try:
        os.mkdir("sessions", DIR_MODE, dir_fd=project_fd)
        created_sessions = True
    except FileExistsError:
        pass
    try:
        sessions_fd = os.open("sessions", _dir_flags(), dir_fd=project_fd)
    except OSError as exc:
        raise OSError("journal sessions directory must be a real non-symlink directory") from exc
    try:
        info = os.fstat(sessions_fd)
        if not stat.S_ISDIR(info.st_mode):
            raise OSError("journal sessions directory permissions must be 0700")
        if _is_foreign_owner(info):
            raise OSError("journal sessions directory must be owned by the current user")
        if created_sessions and stat.S_IMODE(info.st_mode) != DIR_MODE:
            os.fchmod(sessions_fd, DIR_MODE)
            info = os.fstat(sessions_fd)
        if (
            stat.S_IMODE(info.st_mode) != DIR_MODE
            if created_sessions
            else bool(stat.S_IMODE(info.st_mode) & 0o7077)
        ):
            raise OSError("journal sessions directory permissions must be 0700")
        component = session_component(session_id)
        created_session = False
        try:
            os.mkdir(component, DIR_MODE, dir_fd=sessions_fd)
            created_session = True
        except FileExistsError:
            pass
        try:
            session_fd = os.open(component, _dir_flags(), dir_fd=sessions_fd)
        except OSError as exc:
            raise OSError("journal session directory must be a real non-symlink directory") from exc
        try:
            info = os.fstat(session_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise OSError("journal session directory permissions must be 0700")
            if _is_foreign_owner(info):
                raise OSError("journal session directory must be owned by the current user")
            if created_session and stat.S_IMODE(info.st_mode) != DIR_MODE:
                os.fchmod(session_fd, DIR_MODE)
                info = os.fstat(session_fd)
            if (
                stat.S_IMODE(info.st_mode) != DIR_MODE
                if created_session
                else bool(stat.S_IMODE(info.st_mode) & 0o7077)
            ):
                raise OSError("journal session directory permissions must be 0700")
        except BaseException:
            os.close(session_fd)
            raise
        return session_fd
    finally:
        os.close(sessions_fd)


def _read_event_ids(fd: int) -> set[str]:
    stream = os.fdopen(os.dup(fd), "rb")
    with stream:
        data = stream.read(MAX_JOURNAL_BYTES + 1)
    if len(data) > MAX_JOURNAL_BYTES:
        raise OSError("journal exceeds the 32 MiB limit")
    try:
        lines = data.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise OSError("journal is not valid UTF-8") from exc
    identifiers: set[str] = set()
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError) as exc:
            raise OSError("journal contains malformed JSON") from exc
        if not isinstance(event, dict):
            raise OSError("journal entries must be objects")
        event_id = event.get("event_id")
        if isinstance(event_id, str):
            identifiers.add(event_id)
    return identifiers


def _append_events(session_fd: int, events: list[Mapping[str, Any]]) -> None:
    flags = _file_flags(os.O_RDWR | os.O_APPEND | os.O_CREAT)
    try:
        fd = os.open("session-journal.jsonl", flags, FILE_MODE, dir_fd=session_fd)
    except OSError as exc:
        raise OSError("session journal must be a regular non-symlink file") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("session journal permissions must be 0600")
        if _is_foreign_owner(info):
            raise OSError("session journal must be owned by the current user")
        if stat.S_IMODE(info.st_mode) & 0o7077:
            raise OSError("session journal permissions must be 0600")
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            identifiers = _read_event_ids(fd)
            missing = [event for event in events if event["event_id"] not in identifiers]
            if missing:
                payload = "".join(
                    json.dumps(
                        _scrub_json_surrogates(event),
                        ensure_ascii=False,
                        sort_keys=True,
                        allow_nan=False,
                    )
                    + "\n"
                    for event in missing
                ).encode("utf-8")
                total = 0
                while total < len(payload):
                    written = os.write(fd, payload[total:])
                    if written <= 0:
                        raise OSError("short session journal append")
                    total += written
                os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def flush_pending(project_fd: int, state: Mapping[str, Any]) -> None:
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for event in state["pending_journal"]:
        grouped.setdefault(event["session_id"], []).append(event)
    for session_id, events in grouped.items():
        session_fd = _open_session_directory(project_fd, session_id)
        try:
            _append_events(session_fd, events)
        finally:
            os.close(session_fd)
