"""Durable, project-isolated PACT teams, tasks, and message inboxes.

Location: python/src/pact_harness/mcp/board.py
Summary: Namespace-isolated executable PACT board engine storing canonical
         project state under ``<state_root>/<namespace>/board/projects/<hash>/``
         with strict 0700/0600 O_NOFOLLOW containment, flock locking, teachback
         and HANDOFF validation, and bound hook inbox drain/acknowledgement.
Used by: pact_harness.mcp.board_tools, pact_harness.mcp.board_legacy,
         pact_harness.mcp, Kimi Code board worker, and Antigravity hook bridge.
"""

from __future__ import annotations

import copy
import datetime as dt
import errno
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import unicodedata
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from ..runtime.decode import scrub_surrogates
from . import board_journal
from .board_journal import _is_foreign_owner, _scrub_json_surrogates

FILE_MODE = 0o600
DIR_MODE = 0o700
_VALID_NAMESPACES: frozenset[str] = board_journal.VALID_NAMESPACES
MAX_STATE_BYTES = 32 * 1024 * 1024
HOST_MESSAGE_MAX_BYTES = 256 * 1024
HOST_DRAIN_MAX_BYTES = 8 * 1024 * 1024
HOST_MESSAGE_FIELDS = ("id", "from", "message", "text", "payload", "task_id", "timestamp")
STATE_VERSION = 1
NAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
LEAD_AGENT_TYPE = "pact-orchestrator"
LEAD_IMPERSONATING_TOKENS: frozenset[str] = frozenset(
    {LEAD_AGENT_TYPE, "team-lead", "lead", "orchestrator"}
)
RESERVED_NAMES = frozenset(
    {
        "team-lead",
        "main",
        "lead",
        "orchestrator",
        "pact-orchestrator",
        "user",
        "peer",
        "external",
        "unknown",
        "solo",
    }
)
TEACHBACK_FIELDS = (
    "understanding",
    "most_likely_wrong",
    "least_confident_item",
    "first_action",
)
RECONSTRUCTION_FIELDS = {
    "decision_attribution",
    "assumption_trace",
    "contingency_clause",
}
HANDOFF_REQUIRED_FIELDS = (
    "produced",
    "decisions",
    "uncertainty",
    "integration",
    "open_questions",
)
TEACHBACK_SUBJECT_PATTERN = re.compile(r"^[a-z0-9-]+: TEACHBACK\b")
SPECIALIST_AGENT_TYPES = frozenset({
    "pact-preparer",
    "pact-architect",
    "pact-backend-coder",
    "pact-frontend-coder",
    "pact-database-engineer",
    "pact-devops-engineer",
    "pact-n8n",
    "pact-test-engineer",
    "pact-security-engineer",
    "pact-qa-engineer",
    "pact-auditor",
    "pact-secretary",
})
TEACHBACK_EXEMPT_AGENT_TYPES = frozenset({"pact-secretary"})


class BoardError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def strip_pact_namespace(value: str) -> str:
    """Strip one optional leading ``PACT:``/``pact:`` plugin namespace prefix."""
    return value[5:] if len(value) >= 5 and value[:5].lower() == "pact:" else value


def is_lead_impersonating_value(value: Any) -> bool:
    """Return True if ``value`` impersonates a lead persona across NFKC/namespace/slug forms.

    Matches all four canonical lead persona tokens (``pact-orchestrator``,
    ``team-lead``, ``lead``, ``orchestrator``) after NFKC normalization,
    optional ``PACT:``/``pact:`` namespace stripping, casefolding, and
    non-alphanumeric-to-hyphen slug collapse (covering underscore, space,
    punctuation, mixed-case, and fullwidth Unicode variants).
    """
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if not cleaned:
        return False
    nfkc = unicodedata.normalize("NFKC", cleaned).strip()
    if not nfkc:
        return False
    for candidate in (nfkc, strip_pact_namespace(nfkc).strip()):
        if not candidate:
            continue
        folded = candidate.casefold()
        if folded in LEAD_IMPERSONATING_TOKENS:
            return True
        slug = re.sub(r"[^a-z0-9-]+", "-", folded)
        slug = re.sub(r"-+", "-", slug).strip("-")
        if slug in LEAD_IMPERSONATING_TOKENS:
            return True
    return False


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _serialized_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("utf-8"))


def _digest(*parts: str) -> str:
    return hashlib.sha256(scrub_surrogates("\0".join(parts)).encode("utf-8")).hexdigest()


def _slug(value: str, *, allow_lead: bool = False) -> str:
    if not isinstance(value, str) or not value or len(value) > 64:
        raise BoardError("invalid_name", "names must contain 1 to 64 characters")
    normalized = unicodedata.normalize("NFKC", value)
    if not NAME_PATTERN.fullmatch(normalized):
        raise BoardError(
            "invalid_name",
            "names must use lowercase alphanumerics with hyphens between them after NFKC normalization",
        )
    if normalized in RESERVED_NAMES and not (allow_lead and normalized in {"team-lead", "main"}):
        raise BoardError("reserved_name", f"name is reserved: {normalized}")
    return normalized


def _agent_type(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 128:
        raise BoardError("invalid_agent_type", "agent_type must contain 1 to 128 characters")
    normalized = unicodedata.normalize("NFKC", value)
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", normalized):
        raise BoardError("invalid_agent_type", "agent_type must be a lowercase hyphenated identifier")
    return normalized


def _session_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise BoardError("invalid_session", "session_id must contain 1 to 256 characters")
    for character in value:
        code = ord(character)
        if code < 0x20 or 0x7F <= code <= 0x9F:
            raise BoardError("invalid_session", "session_id cannot contain control characters")
        if 0xD800 <= code <= 0xDFFF:
            raise BoardError(
                "invalid_session",
                "session_id cannot contain lone UTF-16 surrogates",
            )
    return value


def _is_teachback_subject(value: Any) -> bool:
    return isinstance(value, str) and TEACHBACK_SUBJECT_PATTERN.match(value) is not None


def _token_hash(identity: str, token: str) -> str:
    return _digest("pact-board-token", identity, token)


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _has_lone_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _validate_namespace(namespace: str) -> str:
    if not isinstance(namespace, str) or namespace not in _VALID_NAMESPACES:
        safe_namespace = _scrub_json_surrogates(namespace)
        raise BoardError("invalid_namespace", f"unsupported board namespace: {safe_namespace!r}")
    return namespace


def _domain_prefix(namespace: str) -> str:
    validated = _validate_namespace(namespace)
    # Preserve Kimi Code's historical digest prefix byte-for-byte.
    return "pact-kimi-board" if validated == "kimi-code" else f"pact-{validated}-board"


def _canonical_project(
    project_dir: str | Path, *, namespace: str = "kimi-code"
) -> tuple[str, str]:
    prefix = _domain_prefix(namespace)
    if isinstance(project_dir, Path):
        project_dir = str(project_dir)
    if not isinstance(project_dir, str) or not project_dir:
        raise BoardError("invalid_project", "project_dir is required")
    if _has_lone_surrogate(project_dir):
        raise BoardError(
            "invalid_project",
            "project_dir must be valid UTF-8 without lone surrogates",
        )
    path = Path(project_dir)
    if not path.is_absolute():
        raise BoardError("invalid_project", "project_dir must be absolute")
    try:
        canonical = path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise BoardError("invalid_project", "project_dir must name an existing directory") from exc
    if not canonical.is_dir():
        raise BoardError("invalid_project", "project_dir must name an existing directory")
    text = str(canonical)
    if _has_lone_surrogate(text):
        raise BoardError(
            "invalid_project",
            "project_dir must be valid UTF-8 without lone surrogates",
        )
    encoded_path = text.encode("utf-8")
    project_id = hashlib.sha256(
        f"{prefix}-project\0".encode("utf-8") + encoded_path
    ).hexdigest()
    return text, project_id


def _team_identity(
    project_id: str, session_id: str, team_name: str, *, namespace: str = "kimi-code"
) -> tuple[str, str]:
    prefix = _domain_prefix(namespace)
    normalized = _slug(team_name)
    return normalized, _digest(f"{prefix}-team", project_id, session_id, normalized)


def _member_identity(
    team_id: str, name: str, role: str, *, namespace: str = "kimi-code"
) -> str:
    prefix = _domain_prefix(namespace)
    return "mem_" + _digest(f"{prefix}-member", team_id, name, role)[:24]


def _message_identity(
    team_id: str, sequence: int, *, namespace: str = "kimi-code"
) -> str:
    prefix = _domain_prefix(namespace)
    return "msg_" + _digest(f"{prefix}-message", team_id, str(sequence))[:24]


def _hook_binding_key(
    session_id: str, profile: str, member_name: str, *, namespace: str = "kimi-code"
) -> str:
    prefix = _domain_prefix(namespace)
    return _digest(f"{prefix}-hook", session_id, profile, member_name)


def _empty_state(canonical_path: str, project_id: str) -> dict[str, Any]:
    return {
        "v": STATE_VERSION,
        "project": {"id": project_id, "canonical_path": canonical_path, "legacy_root": None},
        "revision": 0,
        "teams": {},
        "hook_bindings": {},
        "pending_journal": [],
    }


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BoardError("malformed_state", f"{label} must be an object")
    return value


def _require_text(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise BoardError("malformed_state", f"{label} must be a non-empty string")
    return value


def _require_integer(value: Any, label: str, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise BoardError("malformed_state", f"{label} must be an integer >= {minimum}")
    return value


def _require_boolean(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise BoardError("malformed_state", f"{label} must be boolean")
    return value


def _require_string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise BoardError("malformed_state", f"{label} must be an array of non-empty strings")
    return value


def _validate_actor_record(value: Any, label: str) -> None:
    actor = _require_mapping(value, label)
    for field in ("id", "name", "role", "agent_type", "token_hash"):
        _require_text(actor.get(field), f"{label}.{field}")
    if actor["role"] not in {"lead", "teammate"}:
        raise BoardError("malformed_state", f"{label}.role is invalid")
    if actor["role"] == "teammate":
        if is_lead_impersonating_value(actor["name"]):
            raise BoardError("malformed_state", f"{label}.name cannot impersonate lead")
        if is_lead_impersonating_value(actor["agent_type"]):
            raise BoardError("malformed_state", f"{label}.agent_type cannot impersonate lead")
    _require_boolean(actor.get("active"), f"{label}.active")
    if actor.get("joined_at") is not None:
        _require_text(actor["joined_at"], f"{label}.joined_at")


def _validate_task_record(task_id: str, value: Any) -> None:
    task = _require_mapping(value, f"task {task_id}")
    if task.get("id") != task_id:
        raise BoardError("malformed_state", f"task {task_id} identity does not match its key")
    for field in ("subject", "description", "created_at", "updated_at", "created_by"):
        _require_text(task.get(field), f"task {task_id}.{field}")
    if task.get("status") not in {"pending", "in_progress", "completed", "deleted"}:
        raise BoardError("malformed_state", f"task {task_id}.status is invalid")
    if task.get("owner") is not None:
        _require_text(task["owner"], f"task {task_id}.owner")
    metadata = _require_mapping(task.get("metadata"), f"task {task_id}.metadata")
    if "revision_number" in metadata:
        _require_integer(metadata["revision_number"], f"task {task_id}.metadata.revision_number", minimum=1)
    for rejection_key in ("teachback_rejection", "handoff_rejection"):
        if rejection_key in metadata:
            rejection = _require_mapping(metadata[rejection_key], f"task {task_id}.{rejection_key}")
            _require_integer(
                rejection.get("revision_number"),
                f"task {task_id}.{rejection_key}.revision_number",
                minimum=1,
            )
    _require_string_list(task.get("blockedBy"), f"task {task_id}.blockedBy")
    _require_string_list(task.get("blocks"), f"task {task_id}.blocks")
    if task.get("accepted_by") is not None:
        _require_text(task["accepted_by"], f"task {task_id}.accepted_by")
    if task.get("accepted_at") is not None:
        _require_text(task["accepted_at"], f"task {task_id}.accepted_at")
    _require_integer(task.get("rejection_cycles"), f"task {task_id}.rejection_cycles")
    _require_integer(task.get("update_sequence"), f"task {task_id}.update_sequence")


def _validate_message_record(message_id: str, value: Any) -> None:
    message = _require_mapping(value, f"message {message_id}")
    if message.get("id") != message_id:
        raise BoardError("malformed_state", f"message {message_id} identity does not match its key")
    for field in ("from", "from_id", "to", "to_id", "text", "timestamp", "type"):
        _require_text(message.get(field), f"message {message_id}.{field}")
    _require_text(message.get("message"), f"message {message_id}.message", allow_empty=True)
    if message.get("summary") is not None and not isinstance(message["summary"], str):
        raise BoardError("malformed_state", f"message {message_id}.summary must be a string or null")
    if message.get("task_id") is not None:
        _require_text(message["task_id"], f"message {message_id}.task_id")
    _require_mapping(message.get("payload"), f"message {message_id}.payload")
    if message.get("acknowledged_at") is not None:
        _require_text(message["acknowledged_at"], f"message {message_id}.acknowledged_at")
    _require_integer(message.get("sequence"), f"message {message_id}.sequence", minimum=1)


def _validate_pending_journal(value: Any) -> None:
    if not isinstance(value, list):
        raise BoardError("malformed_state", "pending_journal must be an array")
    for index, event_value in enumerate(value):
        event = _require_mapping(event_value, f"pending_journal[{index}]")
        _require_integer(event.get("v"), f"pending_journal[{index}].v", minimum=1)
        for field in ("type", "ts", "event_id", "session_id"):
            _require_text(event.get(field), f"pending_journal[{index}].{field}")
        if event["type"] == "task_created":
            for field in ("task_id", "team", "subject"):
                _require_text(event.get(field), f"pending_journal[{index}].{field}")
        elif event["type"] == "agent_handoff":
            for field in ("agent", "task_id", "task_subject", "team"):
                _require_text(event.get(field), f"pending_journal[{index}].{field}")
            _require_mapping(event.get("handoff"), f"pending_journal[{index}].handoff")
        else:
            raise BoardError("malformed_state", f"pending_journal[{index}].type is unsupported")


def _validate_state(
    state: Any, canonical_path: str, project_id: str, *, namespace: str = "kimi-code"
) -> dict[str, Any]:
    root = _require_mapping(state, "board state")
    if root.get("v") != STATE_VERSION:
        raise BoardError("malformed_state", "unsupported board state version")
    project = _require_mapping(root.get("project"), "project")
    if project.get("id") != project_id or project.get("canonical_path") != canonical_path:
        raise BoardError("project_mismatch", "board state belongs to a different canonical project")
    legacy_root = project.get("legacy_root")
    if legacy_root is not None:
        _require_text(legacy_root, "project.legacy_root")
        if _has_lone_surrogate(legacy_root):
            raise BoardError(
                "malformed_state",
                "project.legacy_root must be valid UTF-8 without lone surrogates",
            )
        if not Path(legacy_root).is_absolute():
            raise BoardError("malformed_state", "project.legacy_root must be absolute")
    _require_integer(root.get("revision"), "board revision")
    teams = _require_mapping(root.get("teams"), "teams")
    bindings = _require_mapping(root.get("hook_bindings"), "hook_bindings")
    pending = root.setdefault("pending_journal", [])
    _validate_pending_journal(pending)
    for team_id, team_value in teams.items():
        team = _require_mapping(team_value, f"team {team_id}")
        if team.get("id") != team_id:
            raise BoardError("malformed_state", "team identity does not match its storage key")
        for field in ("name", "session_id", "created_at"):
            _require_text(team.get(field), f"team {team_id}.{field}")
        _validate_actor_record(team.get("lead"), f"team {team_id}.lead")
        members = _require_mapping(team.get("members"), f"team {team_id}.members")
        for member_id, member in members.items():
            _validate_actor_record(member, f"member {member_id}")
            if member["id"] != member_id:
                raise BoardError("malformed_state", f"member {member_id} identity does not match its key")
        tasks = _require_mapping(team.get("tasks"), f"team {team_id}.tasks")
        for task_id, task in tasks.items():
            _validate_task_record(task_id, task)
            for dependency in (*task["blockedBy"], *task["blocks"]):
                if dependency not in tasks:
                    raise BoardError("malformed_state", f"task {task_id} has an unresolved dependency")
        messages = _require_mapping(team.get("messages"), f"team {team_id}.messages")
        for sequence, (message_id, message_value) in enumerate(messages.items(), start=1):
            message = _require_mapping(message_value, f"message {message_id}")
            message.setdefault("sequence", sequence)
            if message.get("payload") is None:
                message["payload"] = {}
            _validate_message_record(message_id, message)
        used = _require_mapping(team.get("used_task_ids"), f"team {team_id}.used_task_ids")
        for task_id, tombstone_value in used.items():
            tombstone = _require_mapping(tombstone_value, f"task tombstone {task_id}")
            _require_text(tombstone.get("created_at"), f"task tombstone {task_id}.created_at")
            _require_text(tombstone.get("created_by"), f"task tombstone {task_id}.created_by")
        events = team.get("events")
        if not isinstance(events, list):
            raise BoardError("malformed_state", f"team {team_id}.events must be an array")
        for index, event_value in enumerate(events):
            event = _require_mapping(event_value, f"team {team_id}.events[{index}]")
            _require_integer(event.get("sequence"), "event.sequence", minimum=1)
            _require_text(event.get("type"), "event.type")
            _require_text(event.get("at"), "event.at")
            event_actor = _require_mapping(event.get("actor"), "event.actor")
            for field in ("id", "name", "role"):
                _require_text(event_actor.get(field), f"event.actor.{field}")
        for numeric in ("next_task_sequence", "next_message_sequence", "next_event_sequence"):
            _require_integer(team.get(numeric), f"team {team_id}.{numeric}", minimum=1)
        max_message = max((message["sequence"] for message in messages.values()), default=0)
        if team["next_message_sequence"] <= max_message:
            raise BoardError("malformed_state", f"team {team_id} message sequence is not monotonic")
        max_event = max((event["sequence"] for event in events), default=0)
        if team["next_event_sequence"] <= max_event:
            raise BoardError("malformed_state", f"team {team_id} event sequence is not monotonic")
    rebound: dict[str, Any] = {}
    for old_key, binding_value in bindings.items():
        binding = dict(_require_mapping(binding_value, f"hook binding {old_key}"))
        team = teams.get(binding.get("team_id"))
        if team is None:
            raise BoardError("malformed_state", "hook binding names an unknown team")
        actor_id = binding.get("actor_id")
        actor = team["lead"] if team["lead"]["id"] == actor_id else team["members"].get(actor_id)
        if actor is None:
            raise BoardError("malformed_state", "hook binding names an unknown actor")
        _require_text(binding.get("token"), f"hook binding {old_key}.token")
        binding.update({
            "session_id": team["session_id"],
            "profile": actor["agent_type"],
            "member_name": actor["name"],
        })
        key = _hook_binding_key(
            binding["session_id"],
            binding["profile"],
            binding["member_name"],
            namespace=namespace,
        )
        if key in rebound:
            raise BoardError("malformed_state", "duplicate canonical hook binding")
        rebound[key] = binding
    root["hook_bindings"] = rebound
    return dict(root)


def _repair_joined_at(state: dict[str, Any]) -> bool:
    repaired = False
    for team in state["teams"].values():
        for member in team["members"].values():
            if not member.get("active", True) or member.get("joined_at"):
                continue
            latest_add = max(
                (
                    event["sequence"]
                    for event in team["events"]
                    if event.get("type") == "member_added"
                    and isinstance(event.get("detail"), Mapping)
                    and event["detail"].get("member_id") == member["id"]
                ),
                default=0,
            )
            live_evidence = []
            for event in team["events"]:
                detail = event.get("detail")
                if (
                    event["sequence"] > latest_add
                    and event["actor"]["id"] == member["id"]
                    and event.get("type") in {"task_updated", "task_completed", "completion_disputed"}
                    and isinstance(detail, Mapping)
                    and detail.get("status") in {"in_progress", "completed"}
                ):
                    live_evidence.append(event["at"])
            if live_evidence:
                member["joined_at"] = min(live_evidence)
                repaired = True
    return repaired


def _dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _file_flags(extra: int) -> int:
    return extra | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


def _check_regular(fd: int, label: str) -> None:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise BoardError("unsafe_state", f"{label} must be a regular file")
    if _is_foreign_owner(info):
        raise BoardError("unsafe_state", f"{label} must be owned by the current user")
    if stat.S_IMODE(info.st_mode) & 0o7077:
        raise BoardError("unsafe_state", f"{label} permissions must be 0600")


@contextmanager
def _project_directory(
    root: Path, project_id: str, *, create: bool, namespace: str = "kimi-code"
) -> Iterator[int]:
    validated = _validate_namespace(namespace)
    root_text = str(root)
    if "\x00" in root_text or _has_lone_surrogate(root_text):
        raise BoardError(
            "unsafe_state",
            "PACT state root must be valid UTF-8 without NUL or lone surrogates",
        )
    try:
        if create:
            root.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
        root_fd = os.open(root_text, _dir_flags())
    except (OSError, ValueError) as exc:
        raise BoardError("unsafe_state", scrub_surrogates(str(exc))) from exc
    fds = [root_fd]
    try:
        fd = root_fd
        for part in (validated, "board", "projects", project_id):
            created_part = False
            if create:
                try:
                    os.mkdir(part, DIR_MODE, dir_fd=fd)
                    created_part = True
                except FileExistsError:
                    pass
            try:
                next_fd = os.open(part, _dir_flags(), dir_fd=fd)
            except OSError as exc:
                code = "state_not_found" if exc.errno == errno.ENOENT and not create else "unsafe_state"
                raise BoardError(code, f"board directory component is unavailable: {part}") from exc
            try:
                info = os.fstat(next_fd)
                if not stat.S_ISDIR(info.st_mode):
                    raise BoardError("unsafe_state", f"board component is not a directory: {part}")
                if _is_foreign_owner(info):
                    raise BoardError(
                        "unsafe_state", f"board directory must be owned by the current user: {part}"
                    )
                if created_part and stat.S_IMODE(info.st_mode) != DIR_MODE:
                    try:
                        os.fchmod(next_fd, DIR_MODE)
                        info = os.fstat(next_fd)
                    except OSError as exc:
                        raise BoardError(
                            "unsafe_state", f"board directory permissions must be 0700: {part}"
                        ) from exc
                if (
                    stat.S_IMODE(info.st_mode) != DIR_MODE
                    if created_part
                    else bool(stat.S_IMODE(info.st_mode) & 0o7077)
                ):
                    raise BoardError("unsafe_state", f"board directory permissions must be 0700: {part}")
            except BaseException:
                os.close(next_fd)
                raise
            fds.append(next_fd)
            fd = next_fd
        yield fd
    finally:
        for descriptor in reversed(fds):
            os.close(descriptor)


def _read_state(
    directory_fd: int,
    canonical_path: str,
    project_id: str,
    *,
    namespace: str = "kimi-code",
) -> dict[str, Any]:
    try:
        fd = os.open("state.json", _file_flags(os.O_RDONLY), dir_fd=directory_fd)
    except FileNotFoundError as exc:
        raise BoardError("state_not_found", "project board has not been created") from exc
    except OSError as exc:
        raise BoardError("unsafe_state", "state.json must be a regular non-symlink file") from exc
    try:
        _check_regular(fd, "state.json")
        stream = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with stream:
        data = stream.read(MAX_STATE_BYTES + 1)
    if len(data) > MAX_STATE_BYTES:
        raise BoardError("malformed_state", "board state exceeds the 32 MiB limit")
    try:
        decoded = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise BoardError("malformed_state", "board state is not valid UTF-8 JSON") from exc
    return _validate_state(decoded, canonical_path, project_id, namespace=namespace)


def _write_state(directory_fd: int, state: Mapping[str, Any]) -> None:
    encoded = (
        json.dumps(
            _scrub_json_surrogates(state),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    if len(encoded) > MAX_STATE_BYTES:
        raise BoardError("state_too_large", "board state exceeds the 32 MiB limit")
    temporary = f".state.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    fd = os.open(
        temporary,
        _file_flags(os.O_WRONLY | os.O_CREAT | os.O_EXCL),
        FILE_MODE,
        dir_fd=directory_fd,
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, "state.json", src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    except BaseException:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except OSError:
            pass
        raise


class Board:
    def __init__(self, state_root: str | Path, *, namespace: str = "kimi-code") -> None:
        self.namespace = _validate_namespace(namespace)
        self.state_root = Path(state_root).absolute()

    def _transaction(
        self,
        project_dir: str | Path,
        operation: Callable[[dict[str, Any]], Any],
        *,
        create: bool = False,
        write: bool = False,
        legacy: bool = False,
        legacy_root: str | None = None,
    ) -> Any:
        canonical_path, project_id = _canonical_project(project_dir, namespace=self.namespace)
        with _project_directory(
            self.state_root, project_id, create=create, namespace=self.namespace
        ) as directory_fd:
            try:
                lock_fd = os.open(
                    "state.lock",
                    _file_flags(os.O_RDWR | os.O_CREAT),
                    FILE_MODE,
                    dir_fd=directory_fd,
                )
            except OSError as exc:
                raise BoardError("unsafe_state", "state.lock must be a regular non-symlink file") from exc
            try:
                _check_regular(lock_fd, "state.lock")
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                try:
                    try:
                        state = _read_state(
                            directory_fd,
                            canonical_path,
                            project_id,
                            namespace=self.namespace,
                        )
                    except BoardError as exc:
                        if not (create and exc.code == "state_not_found"):
                            raise
                        state = _empty_state(canonical_path, project_id)
                    if state["pending_journal"]:
                        board_journal.flush_pending(directory_fd, state)
                        state["pending_journal"] = []
                        _write_state(directory_fd, state)
                    repaired_joined_at = _repair_joined_at(state)
                    result = operation(state)

                    def commit() -> None:
                        if write or repaired_joined_at:
                            state["revision"] += 1
                            _write_state(directory_fd, state)
                            if legacy:
                                projection.retain()
                        if state["pending_journal"]:
                            board_journal.flush_pending(directory_fd, state)
                            state["pending_journal"] = []
                            _write_state(directory_fd, state)
                        if not write and legacy:
                            projection.retain()

                    if legacy:
                        from .board_legacy import LegacyTransaction

                        with LegacyTransaction(
                            self.state_root, state, legacy_root, namespace=self.namespace
                        ) as projection:
                            projection.project()
                            commit()
                    else:
                        commit()
                    return result
                finally:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    def _team(self, state: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
        session_id = _session_id(context["session_id"])
        team_name, team_id = _team_identity(
            state["project"]["id"], session_id, context["team"], namespace=self.namespace
        )
        team = state["teams"].get(team_id)
        if team is None or team["session_id"] != session_id or team["name"] != team_name:
            raise BoardError("team_not_found", "team does not exist in this project and session")
        return team

    def _actor(self, team: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
        actor = context["actor"]
        role = actor["role"]
        name = actor["name"]
        token = actor["token"]
        if role == "lead":
            record = team["lead"]
        elif role == "teammate":
            expected_name = _slug(name)
            record = next(
                (
                    member
                    for member in team["members"].values()
                    if member["name"] == expected_name and member["role"] == "teammate"
                ),
                None,
            )
            if record is None:
                raise BoardError("actor_not_found", "teammate is not a member of this team")
        else:
            raise BoardError("invalid_role", "actor role must be lead or teammate")
        if record["name"] != name or not record.get("active", True):
            raise BoardError("actor_not_found", "actor identity is not active in this team")
        expected = _token_hash(record["id"], token)
        if not hmac.compare_digest(record["token_hash"], expected):
            raise BoardError("permission_denied", "actor token does not authorize this role and member")
        return dict(record)

    def _authenticated_team(
        self, state: Mapping[str, Any], context: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        team = self._team(state, context)
        return team, self._actor(team, context)

    def _record(
        self,
        team: dict[str, Any],
        event_type: str,
        actor: Mapping[str, Any],
        *,
        task_id: str | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        sequence = team["next_event_sequence"]
        team["next_event_sequence"] += 1
        event = {
            "sequence": sequence,
            "type": event_type,
            "at": _now(),
            "actor": {"id": actor["id"], "name": actor["name"], "role": actor["role"]},
        }
        if task_id is not None:
            event["task_id"] = task_id
        if detail:
            event["detail"] = copy.deepcopy(dict(detail))
        team["events"].append(event)

    def _record_submission(
        self,
        state: dict[str, Any],
        team: dict[str, Any],
        task: Mapping[str, Any],
        actor: Mapping[str, Any],
        kind: str,
    ) -> None:
        key = "teachback_submit" if kind == "teachback" else "handoff"
        if key not in task["metadata"]:
            return
        event_type = "teachback_submitted" if kind == "teachback" else "agent_handoff"
        self._record(
            team,
            event_type,
            actor,
            task_id=task["id"],
            detail={
                "owner": task.get("owner"),
                "revision_number": task["metadata"].get("revision_number", 1),
                key: copy.deepcopy(task["metadata"][key]),
            },
        )
        if kind == "handoff" and task.get("owner") and not _is_teachback_subject(task["subject"]) and not self._is_signal(task):
            event_id = f"{team['id']}:{team['next_event_sequence'] - 1}"
            state["pending_journal"].append(board_journal.agent_handoff_event(team, task, event_id))

    def _public_actor(self, actor: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "id": actor["id"],
            "name": actor["name"],
            "role": actor["role"],
            "agent_type": actor["agent_type"],
            "active": actor.get("active", True),
        }

    def _team_view(self, team: Mapping[str, Any], *, include_evidence: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": team["id"],
            "name": team["name"],
            "session_id": team["session_id"],
            "created_at": team["created_at"],
            "lead": self._public_actor(team["lead"]),
            "members": [
                self._public_actor(member)
                for member in sorted(team["members"].values(), key=lambda item: item["name"])
            ],
            "task_count": len(team["tasks"]),
        }
        if include_evidence:
            result["events"] = copy.deepcopy(team["events"])
        return result

    def create_team(
        self,
        project_dir: str | Path,
        session_id: str,
        team: str,
        lead_name: str = "team-lead",
        legacy_root: str | None = None,
    ) -> dict[str, Any]:
        session = _session_id(session_id)
        _slug(team)
        normalized_lead = _slug(lead_name, allow_lead=True)
        if normalized_lead != "team-lead":
            raise BoardError("unsupported_lead_name", "host lead identity must be team-lead")
        token = _new_token()

        def create(state: dict[str, Any]) -> dict[str, Any]:
            name, team_id = _team_identity(
                state["project"]["id"], session, team, namespace=self.namespace
            )
            if team_id in state["teams"]:
                raise BoardError("team_exists", "team already exists in this project and session")
            lead_id = _member_identity(
                team_id, normalized_lead, "lead", namespace=self.namespace
            )
            lead = {
                "id": lead_id,
                "name": normalized_lead,
                "role": "lead",
                "agent_type": "pact-orchestrator",
                "token_hash": _token_hash(lead_id, token),
                "active": True,
                "joined_at": _now(),
            }
            record = {
                "id": team_id,
                "name": name,
                "session_id": session,
                "created_at": _now(),
                "lead": lead,
                "members": {},
                "tasks": {},
                "used_task_ids": {},
                "messages": {},
                "events": [],
                "next_task_sequence": 1,
                "next_message_sequence": 1,
                "next_event_sequence": 1,
            }
            binding_key = _hook_binding_key(
                session, "pact-orchestrator", normalized_lead, namespace=self.namespace
            )
            existing_binding = state["hook_bindings"].get(binding_key)
            if existing_binding is not None:
                raise BoardError("session_team_conflict", "this session/profile is already bound to a team")
            state["hook_bindings"][binding_key] = {
                "team_id": team_id,
                "actor_id": lead_id,
                "token": token,
                "session_id": session,
                "profile": "pact-orchestrator",
                "member_name": normalized_lead,
            }
            state["teams"][team_id] = record
            self._record(record, "team_created", lead)
            return {
                "project_id": state["project"]["id"],
                "canonical_project_dir": state["project"]["canonical_path"],
                "team": self._team_view(record),
                "actor": self._public_actor(lead),
                "token": token,
            }

        return self._transaction(
            project_dir,
            create,
            create=True,
            write=True,
            legacy=True,
            legacy_root=legacy_root,
        )

    def get_team(self, context: Mapping[str, Any], include_evidence: bool = False) -> dict[str, Any]:
        def read(state: dict[str, Any]) -> dict[str, Any]:
            team, _actor = self._authenticated_team(state, context)
            return {"team": self._team_view(team, include_evidence=include_evidence)}

        return self._transaction(context["project_dir"], read, legacy=True)

    def add_member(
        self, context: Mapping[str, Any], name: str, agent_type: str
    ) -> dict[str, Any]:
        normalized = _slug(name)
        normalized_type = _agent_type(agent_type)
        if is_lead_impersonating_value(normalized):
            raise BoardError("reserved_name", f"name is reserved: {normalized}")
        if is_lead_impersonating_value(normalized_type):
            raise BoardError(
                "invalid_agent_type",
                "teammates cannot bind a lead-impersonating profile",
            )
        token = _new_token()

        def add(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            if actor["role"] != "lead":
                raise BoardError("lead_only", "only the team lead can add members")
            if normalized == team["lead"]["name"]:
                raise BoardError("member_exists", "member name is already used by the lead")
            existing = next(
                (member for member in team["members"].values() if member["name"] == normalized),
                None,
            )
            member_id = _member_identity(
                team["id"], normalized, "teammate", namespace=self.namespace
            )
            if existing is not None and existing.get("active", True):
                raise BoardError("member_exists", "an active member already has this name")
            member = {
                "id": member_id,
                "name": normalized,
                "role": "teammate",
                "agent_type": normalized_type,
                "token_hash": _token_hash(member_id, token),
                "active": True,
                "joined_at": None,
            }
            binding_key = _hook_binding_key(
                team["session_id"], normalized_type, normalized, namespace=self.namespace
            )
            existing_binding = state["hook_bindings"].get(binding_key)
            if existing_binding is not None and existing_binding.get("actor_id") != member_id:
                raise BoardError("session_team_conflict", "this session/profile/member is already bound")
            team["members"][member_id] = member
            state["hook_bindings"][binding_key] = {
                "team_id": team["id"],
                "actor_id": member_id,
                "token": token,
                "session_id": team["session_id"],
                "profile": normalized_type,
                "member_name": normalized,
            }
            self._record(team, "member_added", actor, detail={"member_id": member_id})
            return {"team_id": team["id"], "actor": self._public_actor(member), "token": token}

        return self._transaction(context["project_dir"], add, write=True, legacy=True)

    def remove_member(self, context: Mapping[str, Any], name: str) -> dict[str, Any]:
        normalized = _slug(name)

        def remove(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            if actor["role"] != "lead":
                raise BoardError("lead_only", "only the team lead can remove members")
            member = next(
                (
                    member
                    for member in team["members"].values()
                    if member["name"] == normalized and member.get("active", True)
                ),
                None,
            )
            if member is None:
                raise BoardError("actor_not_found", "active teammate does not exist")
            member["active"] = False
            binding_key = _hook_binding_key(
                team["session_id"], member["agent_type"], normalized, namespace=self.namespace
            )
            binding = state["hook_bindings"].get(binding_key)
            if binding is not None and binding.get("actor_id") == member["id"]:
                del state["hook_bindings"][binding_key]
            self._record(team, "member_removed", actor, detail={"member_id": member["id"]})
            return {"removed": self._public_actor(member)}

        return self._transaction(context["project_dir"], remove, write=True, legacy=True)

    def _owner(self, team: Mapping[str, Any], name: str | None) -> Mapping[str, Any] | None:
        if name is None:
            return None
        if team["lead"]["name"] == name and team["lead"].get("active", True):
            return team["lead"]
        return next(
            (
                member
                for member in team["members"].values()
                if member["name"] == name and member.get("active", True)
            ),
            None,
        )

    def _task(self, team: Mapping[str, Any], task_id: str) -> dict[str, Any]:
        task = team["tasks"].get(task_id)
        if task is None:
            safe_id = scrub_surrogates(task_id) if isinstance(task_id, str) else task_id
            raise BoardError("task_not_found", f"task does not exist: {safe_id}")
        return task

    def _is_signal(self, task: Mapping[str, Any]) -> bool:
        metadata = task["metadata"]
        return metadata.get("completion_type") == "signal" and metadata.get("type") in {
            "blocker",
            "algedonic",
        }

    def _resolved(self, task: Mapping[str, Any]) -> bool:
        if task["status"] == "deleted":
            return True
        return bool(
            task["status"] == "completed"
            and task.get("accepted_by") is not None
            and "completion_disputed" not in task["metadata"]
        )

    def _requires_teachback(self, team: Mapping[str, Any], task: Mapping[str, Any]) -> bool:
        owner = self._owner(team, task.get("owner"))
        return bool(
            owner is not None
            and owner["role"] == "teammate"
            and owner["agent_type"] in SPECIALIST_AGENT_TYPES
            and owner["agent_type"] not in TEACHBACK_EXEMPT_AGENT_TYPES
            and not _is_teachback_subject(task["subject"])
        )

    def _submission_current(self, metadata: Mapping[str, Any], key: str) -> bool:
        if key not in metadata:
            return False
        revision = metadata.get("revision_number", 1)
        rejection_key = "teachback_rejection" if key == "teachback_submit" else "handoff_rejection"
        rejection = metadata.get(rejection_key)
        if isinstance(rejection, Mapping):
            rejected_revision = rejection.get("revision_number", 1)
            if not isinstance(rejected_revision, int) or isinstance(rejected_revision, bool):
                return False
            if not isinstance(revision, int) or isinstance(revision, bool) or revision <= rejected_revision:
                return False
        return True

    def _teachback_pair(self, team: Mapping[str, Any], task: Mapping[str, Any]) -> Mapping[str, Any]:
        gates = [
            team["tasks"][blocker]
            for blocker in task["blockedBy"]
            if blocker in team["tasks"]
            and team["tasks"][blocker]["status"] != "deleted"
            and _is_teachback_subject(team["tasks"][blocker]["subject"])
        ]
        if len(gates) != 1:
            raise BoardError("teachback_required", "specialist work requires exactly one teachback Task A")
        gate = gates[0]
        if gate.get("owner") != task.get("owner") or task["id"] not in gate["blocks"]:
            raise BoardError("teachback_wiring", "Task A and Task B must have matching owners and two-sided wiring")
        return gate

    def _assert_teachback_review_current(self, team: Mapping[str, Any], gate: Mapping[str, Any]) -> None:
        for work_id in gate["blocks"]:
            work = team["tasks"][work_id]
            if work["status"] == "deleted" or _is_teachback_subject(work["subject"]):
                continue
            if work.get("owner") != gate.get("owner") or gate["id"] not in work["blockedBy"]:
                raise BoardError("teachback_wiring", "every linked Task B must retain matching owners and two-sided wiring")
        total = self._variety_total(gate, team)
        teachback = gate["metadata"].get("teachback_submit", {})
        reconstruction = teachback.get("reasoning_reconstruction") if isinstance(teachback, Mapping) else None
        if total is not None and total >= 11 and reconstruction is None:
            raise BoardError(
                "missing_reasoning_reconstruction",
                "every currently linked high-variety Task B requires reasoning_reconstruction",
            )

    def _teachback_review_current(self, team: Mapping[str, Any], gate: Mapping[str, Any]) -> bool:
        try:
            self._assert_teachback_review_current(team, gate)
        except BoardError:
            return False
        return True

    def _accepted_teachback(self, team: Mapping[str, Any], task: Mapping[str, Any]) -> bool:
        if not self._requires_teachback(team, task):
            return True
        try:
            gate = self._teachback_pair(team, task)
        except BoardError:
            return False
        return bool(
            gate["status"] == "completed"
            and gate.get("accepted_by") == team["lead"]["id"]
            and "completion_disputed" not in gate["metadata"]
            and self._submission_current(gate["metadata"], "teachback_submit")
            and self._teachback_review_current(team, gate)
        )

    def _assert_work_allowed(self, team: Mapping[str, Any], task: Mapping[str, Any]) -> None:
        if not self._requires_teachback(team, task):
            return
        gate = self._teachback_pair(team, task)
        if not self._accepted_teachback(team, task):
            raise BoardError("teachback_not_accepted", f"Task A {gate['id']} must be accepted with a current teachback")

    def _open_blockers(self, team: Mapping[str, Any], task: Mapping[str, Any]) -> list[str]:
        return [
            blocker
            for blocker in task["blockedBy"]
            if blocker in team["tasks"] and not self._resolved(team["tasks"][blocker])
        ]

    def _task_view(self, team: Mapping[str, Any], task: Mapping[str, Any]) -> dict[str, Any]:
        result = copy.deepcopy(task)
        open_blockers = self._open_blockers(team, task)
        result["blocked"] = bool(open_blockers)
        result["openBlockedBy"] = open_blockers
        result["claimable"] = (
            task["status"] == "pending"
            and not open_blockers
            and self._accepted_teachback(team, task)
            and not result.get("deleted", False)
        )
        result["accepted"] = task.get("accepted_by") is not None and not result["metadata"].get(
            "completion_disputed"
        )
        return result

    def _validate_dependencies(self, team: Mapping[str, Any]) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(task_id: str) -> None:
            if task_id in visiting:
                raise BoardError("dependency_cycle", "task dependencies cannot contain a cycle")
            if task_id in visited:
                return
            visiting.add(task_id)
            for blocker in team["tasks"][task_id]["blockedBy"]:
                visit(blocker)
            visiting.remove(task_id)
            visited.add(task_id)

        for task_id in team["tasks"]:
            visit(task_id)

    def create_task(
        self,
        context: Mapping[str, Any],
        *,
        subject: str,
        description: str,
        task_id: str | None = None,
        owner: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        blocked_by: list[str] | None = None,
        blocks: list[str] | None = None,
    ) -> dict[str, Any]:
        safe_subject = scrub_surrogates(subject)
        safe_description = scrub_surrogates(description)
        if not safe_subject.strip() or not safe_description.strip():
            raise BoardError("invalid_task", "subject and description must be non-empty")
        requested_id = _slug(task_id) if task_id is not None else None
        safe_owner = scrub_surrogates(owner) if isinstance(owner, str) else owner
        safe_metadata = (
            _scrub_json_surrogates(copy.deepcopy(dict(metadata)))
            if metadata is not None
            else {}
        )

        def create(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            if actor["role"] != "lead":
                raise BoardError("lead_only", "only the team lead can create tasks")
            if requested_id is None:
                sequence = team["next_task_sequence"]
                while str(sequence) in team["used_task_ids"]:
                    sequence += 1
                try:
                    identifier = _slug(str(sequence))
                except BoardError as exc:
                    raise BoardError("numeric_id_exhausted", "automatic numeric task ID space is exhausted") from exc
                team["next_task_sequence"] = sequence + 1
            else:
                identifier = requested_id
                if identifier.isascii() and identifier.isdecimal():
                    team["next_task_sequence"] = max(team["next_task_sequence"], int(identifier) + 1)
            if identifier in team["used_task_ids"]:
                raise BoardError("task_id_reused", "task IDs are never reused, including after deletion")
            owner_record = self._owner(team, safe_owner)
            if safe_owner is not None and owner_record is None:
                raise BoardError("owner_not_found", "task owner must be an active team member")
            dependencies = list(dict.fromkeys((blocked_by or []) + (blocks or [])))
            if identifier in dependencies:
                raise BoardError("dependency_cycle", "a task cannot depend on itself")
            for dependency in dependencies:
                self._task(team, dependency)
            timestamp = _now()
            task = {
                "id": identifier,
                "subject": safe_subject,
                "description": safe_description,
                "status": "pending",
                "owner": safe_owner,
                "metadata": copy.deepcopy(safe_metadata),
                "blockedBy": list(dict.fromkeys(blocked_by or [])),
                "blocks": list(dict.fromkeys(blocks or [])),
                "created_at": timestamp,
                "updated_at": timestamp,
                "created_by": actor["id"],
                "accepted_by": None,
                "accepted_at": None,
                "rejection_cycles": 0,
                "update_sequence": 0,
            }
            self._validate_metadata(task, team, actor, previous=None, status=task["status"])
            team["tasks"][identifier] = task
            team["used_task_ids"][identifier] = {"created_at": timestamp, "created_by": actor["id"]}
            for blocker in task["blockedBy"]:
                if identifier not in team["tasks"][blocker]["blocks"]:
                    team["tasks"][blocker]["blocks"].append(identifier)
            for blocked in task["blocks"]:
                if identifier not in team["tasks"][blocked]["blockedBy"]:
                    team["tasks"][blocked]["blockedBy"].append(identifier)
            self._validate_dependencies(team)
            self._record(team, "task_created", actor, task_id=identifier)
            event_id = f"{team['id']}:{team['next_event_sequence'] - 1}"
            state["pending_journal"].append(board_journal.task_created_event(team, task, event_id))
            self._record_submission(state, team, task, actor, "teachback")
            self._record_submission(state, team, task, actor, "handoff")
            return {"task": self._task_view(team, task)}

        return self._transaction(context["project_dir"], create, write=True, legacy=True)

    def _metadata_variety_total(self, metadata: Mapping[str, Any]) -> int | None:
        variety = metadata.get("variety")
        if not isinstance(variety, Mapping):
            variety = {}
        total = variety.get("total")
        if isinstance(total, int) and not isinstance(total, bool) and 4 <= total <= 16:
            return total
        score = variety.get("score")
        if isinstance(score, int) and not isinstance(score, bool) and 4 <= score <= 16:
            return score
        sibling = metadata.get("variety_score")
        if isinstance(sibling, int) and not isinstance(sibling, bool) and 4 <= sibling <= 16:
            return sibling
        dimensions = [variety.get(key) for key in ("novelty", "scope", "uncertainty", "risk")]
        if all(isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 4 for value in dimensions):
            return sum(dimensions)
        return None

    def _variety_total(self, task: Mapping[str, Any], team: Mapping[str, Any]) -> int | None:
        work_tasks = [
            team["tasks"][blocked_id]
            for blocked_id in task.get("blocks", [])
            if blocked_id in team["tasks"]
            and team["tasks"][blocked_id]["status"] != "deleted"
            and not _is_teachback_subject(team["tasks"][blocked_id]["subject"])
        ]
        candidates = [*(work_task["metadata"] for work_task in work_tasks), task["metadata"]]
        totals = [self._metadata_variety_total(metadata) for metadata in candidates]
        valid_totals = [total for total in totals if total is not None]
        return max(valid_totals) if valid_totals else None

    def _validate_teachback(self, value: Any, task: Mapping[str, Any], team: Mapping[str, Any]) -> None:
        if not isinstance(value, Mapping):
            raise BoardError("invalid_teachback", "metadata.teachback_submit must be an object")
        missing = [field for field in (*TEACHBACK_FIELDS, "variety_acknowledgment") if field not in value]
        if missing:
            raise BoardError("invalid_teachback", f"teachback is missing fields: {', '.join(missing)}")
        empty = [field for field in TEACHBACK_FIELDS if not isinstance(value[field], str) or not value[field].strip()]
        if empty:
            raise BoardError("invalid_teachback", f"teachback fields must be non-empty strings: {', '.join(empty)}")
        acknowledgment = value["variety_acknowledgment"]
        if not isinstance(acknowledgment, Mapping):
            raise BoardError("invalid_teachback", "variety_acknowledgment must be an object")
        verdict = acknowledgment.get("rationale_articulates_this_dispatch")
        if verdict not in {"yes", "no", "concern"}:
            raise BoardError("invalid_teachback", "variety acknowledgment has an invalid verdict")
        if verdict != "yes" and (
            not isinstance(acknowledgment.get("concern"), str) or not acknowledgment["concern"].strip()
        ):
            raise BoardError("invalid_teachback", "variety concern is required for no/concern verdicts")
        reconstruction = value.get("reasoning_reconstruction")
        total = self._variety_total(task, team)
        if reconstruction is None and total is not None and total >= 11:
            raise BoardError("missing_reasoning_reconstruction", "variety 11+ requires reasoning_reconstruction")
        if reconstruction is not None:
            if not isinstance(reconstruction, Mapping) or set(reconstruction) != RECONSTRUCTION_FIELDS:
                raise BoardError("invalid_teachback", "reasoning_reconstruction must have exactly its three canonical fields")
            if any(not isinstance(reconstruction[field], str) or not reconstruction[field].strip() for field in RECONSTRUCTION_FIELDS):
                raise BoardError("invalid_teachback", "reasoning_reconstruction fields must be non-empty strings")

    def _validate_handoff(self, value: Any) -> None:
        if not isinstance(value, Mapping):
            raise BoardError("invalid_handoff", "metadata.handoff must be an object")
        missing = [field for field in HANDOFF_REQUIRED_FIELDS if field not in value]
        if missing:
            raise BoardError("invalid_handoff", f"HANDOFF is missing fields: {', '.join(missing)}")
        if not isinstance(value["produced"], str) or not value["produced"].strip():
            raise BoardError("invalid_handoff", "HANDOFF produced must be a non-empty string")

    def _validate_wait(self, value: Any) -> None:
        if not isinstance(value, Mapping):
            raise BoardError("invalid_wait", "intentional_wait must be an object or null")
        for field in ("reason", "expected_resolver", "since", "covers_since"):
            if not isinstance(value.get(field), str) or not value[field].strip():
                raise BoardError("invalid_wait", f"intentional_wait.{field} must be a non-empty string")
        for field in ("since", "covers_since"):
            try:
                parsed = dt.datetime.fromisoformat(value[field].replace("Z", "+00:00"))
            except ValueError as exc:
                raise BoardError("invalid_wait", f"intentional_wait.{field} must be ISO-8601") from exc
            if parsed.tzinfo is None:
                raise BoardError("invalid_wait", f"intentional_wait.{field} must be timezone-aware")

    def _validate_rejection(
        self,
        kind: str,
        value: Any,
        task: Mapping[str, Any],
        actor: Mapping[str, Any],
    ) -> None:
        if actor["role"] != "lead":
            raise BoardError("lead_only", "only the team lead can reject a submission")
        if not isinstance(value, Mapping):
            raise BoardError("invalid_rejection", f"{kind}_rejection must be an object")
        if not isinstance(value.get("reason"), str) or not value["reason"].strip():
            raise BoardError("invalid_rejection", "rejection reason must be a non-empty string")
        corrections = value.get("corrections")
        if not isinstance(corrections, list) or not corrections or any(
            not isinstance(item, str) or not item.strip() for item in corrections
        ):
            raise BoardError("invalid_rejection", "rejection corrections must be non-empty strings")
        if not isinstance(value.get("since"), str):
            raise BoardError("invalid_rejection", "rejection since must be an ISO-8601 string")
        try:
            parsed = dt.datetime.fromisoformat(value["since"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise BoardError("invalid_rejection", "rejection since must be ISO-8601") from exc
        if parsed.tzinfo is None:
            raise BoardError("invalid_rejection", "rejection since must be timezone-aware")
        current_revision = task["metadata"].get("revision_number", 1)
        if value.get("revision_number") != current_revision:
            raise BoardError("revision_mismatch", "rejection revision_number must match the current submission")
        submission_key = "teachback_submit" if kind == "teachback" else "handoff"
        if submission_key not in task["metadata"]:
            raise BoardError("invalid_rejection", f"cannot reject a task without {submission_key}")

    def _validate_metadata(
        self,
        task: dict[str, Any],
        team: Mapping[str, Any],
        actor: Mapping[str, Any],
        *,
        previous: Mapping[str, Any] | None,
        status: str,
    ) -> None:
        metadata = task["metadata"]
        if not isinstance(metadata, dict):
            raise BoardError("invalid_metadata", "metadata must be an object")
        revision = metadata.get("revision_number", 1)
        if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
            raise BoardError("invalid_revision", "metadata.revision_number must be a positive integer")
        if "teachback_submit" in metadata:
            self._validate_teachback(metadata["teachback_submit"], task, team)
        if "handoff" in metadata:
            self._validate_handoff(metadata["handoff"])
        if "intentional_wait" in metadata:
            self._validate_wait(metadata["intentional_wait"])
        for kind in ("teachback", "handoff"):
            rejection_key = f"{kind}_rejection"
            if rejection_key in metadata and (
                previous is None
                or rejection_key not in previous["metadata"]
                or metadata[rejection_key] != previous["metadata"][rejection_key]
            ):
                self._validate_rejection(kind, metadata[rejection_key], task, actor)
        if previous is not None:
            old_revision = previous["metadata"].get("revision_number", 1)
            submissions_changed = False
            for submission_key in ("teachback_submit", "handoff"):
                old_value = previous["metadata"].get(submission_key)
                new_value = metadata.get(submission_key)
                if new_value != old_value:
                    submissions_changed = True
                if old_value is not None and new_value != old_value:
                    if revision != old_revision + 1:
                        raise BoardError(
                            "revision_required",
                            f"rewriting {submission_key} requires revision_number {old_revision + 1}",
                        )
            if revision != old_revision and not submissions_changed:
                raise BoardError(
                    "revision_content_required",
                    "revision_number can increase only with a changed teachback or HANDOFF",
                )
        if status == "completed" and actor["role"] == "lead" and task.get("owner") != actor["name"]:
            if not self._is_signal(task):
                if _is_teachback_subject(task["subject"]):
                    if not self._submission_current(metadata, "teachback_submit"):
                        raise BoardError(
                            "revision_required",
                            "lead acceptance requires a teachback revision above any rejection",
                        )
                    self._assert_teachback_review_current(team, task)
                else:
                    if not self._submission_current(metadata, "handoff"):
                        raise BoardError(
                            "revision_required",
                            "lead acceptance requires a HANDOFF revision above any rejection",
                        )
                    if not self._accepted_teachback(team, task):
                        raise BoardError(
                            "teachback_not_accepted",
                            "specialist HANDOFF acceptance requires an accepted, correctly wired Task A",
                        )

    def _completion_exempt(self, team: Mapping[str, Any], task: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        if self._is_signal(task):
            return True
        if task.get("owner") != actor["name"]:
            return False
        owner = self._owner(team, actor["name"])
        return owner is not None and owner["agent_type"] == "pact-secretary"

    def _assert_task_access(
        self,
        team: Mapping[str, Any],
        task: Mapping[str, Any],
        actor: Mapping[str, Any],
        *,
        owner: str | None,
        metadata: Mapping[str, Any] | None,
        subject: str | None,
        description: str | None,
        status: str | None,
        add_blocked_by: list[str] | None,
        add_blocks: list[str] | None,
    ) -> None:
        if actor["role"] == "lead" or task.get("owner") == actor["name"]:
            return
        dispute_only = (
            status == "completed"
            and owner is None
            and metadata is None
            and subject is None
            and description is None
            and not add_blocked_by
            and not add_blocks
        )
        if dispute_only:
            return
        if (
            task.get("owner") is None
            and owner == actor["name"]
            and metadata is None
            and not add_blocked_by
            and not add_blocks
        ):
            return
        raise BoardError("not_task_owner", "a teammate can update only an owned task or claim an unowned task")

    def update_task(
        self,
        context: Mapping[str, Any],
        task_id: str,
        *,
        subject: str | None = None,
        description: str | None = None,
        owner: str | None = None,
        owner_present: bool = False,
        status: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        add_blocked_by: list[str] | None = None,
        add_blocks: list[str] | None = None,
    ) -> dict[str, Any]:
        safe_subject = scrub_surrogates(subject) if subject is not None else None
        safe_description = scrub_surrogates(description) if description is not None else None
        safe_owner = scrub_surrogates(owner) if isinstance(owner, str) else owner
        safe_metadata = (
            _scrub_json_surrogates(copy.deepcopy(dict(metadata)))
            if metadata is not None
            else None
        )

        def update(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            task = self._task(team, task_id)
            previous = copy.deepcopy(task)
            self._assert_task_access(
                team,
                task,
                actor,
                owner=safe_owner if owner_present else None,
                metadata=safe_metadata,
                subject=safe_subject,
                description=safe_description,
                status=status,
                add_blocked_by=add_blocked_by,
                add_blocks=add_blocks,
            )
            rejection_write = safe_metadata is not None and any(
                key in safe_metadata for key in ("teachback_rejection", "handoff_rejection")
            )
            if previous["status"] == "deleted" and (status is not None or rejection_write):
                raise BoardError("terminal_state", "deleted tasks cannot be reopened or rejected")
            if status == "deleted" and rejection_write:
                raise BoardError("terminal_state", "a task cannot be deleted and rejected in one update")
            if status is not None:
                if (
                    actor["role"] != "lead"
                    and previous["status"] == "completed"
                    and previous.get("accepted_by") is not None
                    and "completion_disputed" not in previous["metadata"]
                ):
                    raise BoardError("accepted_terminal", "teammates cannot overwrite a lead-accepted task")
            if safe_subject is not None:
                if actor["role"] != "lead" and safe_subject != previous["subject"]:
                    raise BoardError("subject_immutable", "teammates cannot change task classification or subject")
                if not safe_subject.strip():
                    raise BoardError("invalid_task", "subject must be non-empty")
                task["subject"] = safe_subject
            if safe_description is not None:
                if not safe_description.strip():
                    raise BoardError("invalid_task", "description must be non-empty")
                task["description"] = safe_description
            if owner_present:
                if actor["role"] != "lead":
                    if task.get("owner") is not None or safe_owner != actor["name"]:
                        raise BoardError("not_task_owner", "a teammate can only claim an unowned task for itself")
                if safe_owner is not None and self._owner(team, safe_owner) is None:
                    raise BoardError("owner_not_found", "task owner must be an active team member")
                task["owner"] = safe_owner
            if safe_metadata is not None:
                rejection_keys = {"teachback_rejection", "handoff_rejection"}
                if actor["role"] != "lead" and rejection_keys.intersection(safe_metadata):
                    raise BoardError("lead_only", "teammates cannot write or erase lead rejection records")
                if any(safe_metadata.get(key, "missing") is None for key in rejection_keys):
                    raise BoardError("rejection_immutable", "lead rejection records cannot be erased")
                if actor["role"] != "lead" and "completion_disputed" in safe_metadata:
                    raise BoardError("system_metadata", "completion_disputed is reserved for board completion authority")
                if actor["role"] != "lead":
                    for classification_key in ("completion_type", "type"):
                        if classification_key in safe_metadata and safe_metadata[classification_key] != previous["metadata"].get(classification_key):
                            raise BoardError("classification_immutable", "teammates cannot reclassify task completion semantics")
                    if previous["status"] == "completed" and previous.get("accepted_by") is not None:
                        for submission_key in ("teachback_submit", "handoff"):
                            if submission_key in safe_metadata and safe_metadata[submission_key] != previous["metadata"].get(submission_key):
                                raise BoardError("accepted_submission", "accepted submissions require renewed lead review before change")
                for key, value in safe_metadata.items():
                    if value is None:
                        task["metadata"].pop(key, None)
                    else:
                        task["metadata"][key] = copy.deepcopy(value)
            for blocker in add_blocked_by or []:
                linked_task = self._task(team, blocker)
                if actor["role"] != "lead" and linked_task.get("owner") != task.get("owner"):
                    raise BoardError("cross_owner_wiring", "cross-owner dependency wiring requires the team lead")
                if blocker not in task["blockedBy"]:
                    task["blockedBy"].append(blocker)
                if task_id not in team["tasks"][blocker]["blocks"]:
                    team["tasks"][blocker]["blocks"].append(task_id)
            for blocked in add_blocks or []:
                linked_task = self._task(team, blocked)
                if actor["role"] != "lead" and linked_task.get("owner") != task.get("owner"):
                    raise BoardError("cross_owner_wiring", "cross-owner dependency wiring requires the team lead")
                if blocked not in task["blocks"]:
                    task["blocks"].append(blocked)
                if task_id not in team["tasks"][blocked]["blockedBy"]:
                    team["tasks"][blocked]["blockedBy"].append(task_id)
            if task_id in task["blockedBy"] or task_id in task["blocks"]:
                raise BoardError("dependency_cycle", "a task cannot depend on itself")
            self._validate_dependencies(team)
            if status is not None:
                if status not in {"pending", "in_progress", "completed", "deleted"}:
                    raise BoardError("invalid_status", "invalid task status")
                if status == "deleted":
                    if actor["role"] != "lead" or previous["status"] != "pending":
                        raise BoardError("lead_only", "only the lead can delete a pending task")
                    task["status"] = "deleted"
                elif status == "in_progress":
                    if task.get("owner") != actor["name"] and actor["role"] != "lead":
                        raise BoardError("not_task_owner", "only the owner can start a task")
                    blockers = self._open_blockers(team, task)
                    if blockers:
                        raise BoardError("task_blocked", f"task is blocked by: {', '.join(blockers)}")
                    self._assert_work_allowed(team, task)
                    task["status"] = status
                elif status == "completed":
                    if actor["role"] == "lead" or self._completion_exempt(team, task, actor):
                        task["status"] = "completed"
                        task["accepted_by"] = actor["id"]
                        task["accepted_at"] = _now()
                        task["metadata"].pop("completion_disputed", None)
                    else:
                        task["status"] = "completed"
                        task["accepted_by"] = None
                        task["accepted_at"] = None
                        reason = "self_completion" if task.get("owner") == actor["name"] else "non_lead_completion"
                        task["metadata"]["completion_disputed"] = {
                            "reason": reason,
                            "actor_id": actor["id"],
                            "since": _now(),
                            "revision_number": task["metadata"].get("revision_number", 1),
                        }
                else:
                    task["status"] = status
                    task["accepted_by"] = None
                    task["accepted_at"] = None
            if task["status"] in {"in_progress", "completed"} and task.get("owner"):
                owner_record = self._owner(team, task["owner"])
                if (
                    owner_record is not None
                    and owner_record["role"] == "teammate"
                    and actor["role"] == "teammate"
                    and actor["id"] == owner_record["id"]
                    and not owner_record.get("joined_at")
                ):
                    owner_record["joined_at"] = _now()
            self._validate_metadata(task, team, actor, previous=previous, status=task["status"])
            for kind in ("teachback", "handoff"):
                key = f"{kind}_rejection"
                if key in task["metadata"] and (
                    key not in previous["metadata"] or task["metadata"][key] != previous["metadata"][key]
                ):
                    previous_rejection = previous["metadata"].get(key)
                    previous_rejected_revision = (
                        previous_rejection.get("revision_number", 0)
                        if isinstance(previous_rejection, Mapping)
                        else 0
                    )
                    current_revision = task["metadata"].get("revision_number", 1)
                    if not isinstance(previous_rejected_revision, int) or isinstance(previous_rejected_revision, bool):
                        raise BoardError("malformed_state", "stored rejection revision must be an integer")
                    if current_revision > previous_rejected_revision:
                        task["rejection_cycles"] += 1
                    task["status"] = "in_progress"
                    task["accepted_by"] = None
                    task["accepted_at"] = None
            task["updated_at"] = _now()
            task["update_sequence"] += 1
            event_type = "task_updated"
            if status == "completed":
                event_type = "task_completed" if task.get("accepted_by") else "completion_disputed"
            self._record(
                team,
                event_type,
                actor,
                task_id=task_id,
                detail={"metadata_keys": sorted(task["metadata"]), "status": task["status"]},
            )
            for kind, key in (("teachback", "teachback_submit"), ("handoff", "handoff")):
                if key in task["metadata"] and task["metadata"][key] != previous["metadata"].get(key):
                    self._record_submission(state, team, task, actor, kind)
            result = {
                "task": self._task_view(team, task),
                "disputed": "completion_disputed" in task["metadata"],
                "wake_required": status == "completed" or any(
                    f"{kind}_rejection" in task["metadata"]
                    and task["metadata"][f"{kind}_rejection"]
                    != previous["metadata"].get(f"{kind}_rejection")
                    for kind in ("teachback", "handoff")
                ),
                "wake_recipient": task.get("owner"),
                "rejection_cycles": task["rejection_cycles"],
                "meta_block": task["rejection_cycles"] >= 3,
            }
            return result

        return self._transaction(context["project_dir"], update, write=True, legacy=True)

    def get_task(self, context: Mapping[str, Any], task_id: str) -> dict[str, Any]:
        def read(state: dict[str, Any]) -> dict[str, Any]:
            team, _actor = self._authenticated_team(state, context)
            task = self._task(team, task_id)
            journal_dir = board_journal.session_directory(
                self.state_root,
                state["project"]["id"],
                team["session_id"],
                namespace=self.namespace,
            )
            return {
                "task": self._task_view(team, task),
                "journal_path": str(journal_dir / "session-journal.jsonl"),
                "evidence": [
                    copy.deepcopy(event) for event in team["events"] if event.get("task_id") == task_id
                ],
            }

        return self._transaction(context["project_dir"], read, legacy=True)

    def list_tasks(
        self,
        context: Mapping[str, Any],
        *,
        owner: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        def read(state: dict[str, Any]) -> dict[str, Any]:
            team, _actor = self._authenticated_team(state, context)
            tasks = []
            for task in team["tasks"].values():
                if owner is not None and task.get("owner") != owner:
                    continue
                if status is not None and task["status"] != status:
                    continue
                view = self._task_view(team, task)
                view.pop("metadata", None)
                tasks.append(view)
            tasks.sort(key=lambda task: (task["created_at"], task["id"]))
            return {"tasks": tasks, "count": len(tasks)}

        return self._transaction(context["project_dir"], read, legacy=True)

    def _recipient(self, team: Mapping[str, Any], name: str) -> Mapping[str, Any]:
        if name in {"team-lead", "main"}:
            return team["lead"]
        recipient = self._owner(team, name)
        if recipient is None:
            raise BoardError("recipient_not_found", "message recipient must be an active team member")
        return recipient

    def _message_view(self, message: Mapping[str, Any]) -> dict[str, Any]:
        return copy.deepcopy(dict(message))

    def _message_page(
        self,
        team: Mapping[str, Any],
        actor: Mapping[str, Any],
        messages: list[Mapping[str, Any]],
        *,
        limit: int,
    ) -> dict[str, Any]:
        ordered = sorted(messages, key=lambda message: message["sequence"])
        selected = [self._message_view(message) for message in ordered[:limit]]
        return {
            "messages": selected,
            "count": len(selected),
            "unread": sum(1 for message in ordered if message["acknowledged_at"] is None),
            "drain": {
                "acknowledgement": "explicit",
                "context_injection": "acknowledge IDs only after successful additionalContext injection",
                "durable_state_authoritative": True,
            },
        }

    def _assert_host_delivery(
        self,
        team: Mapping[str, Any],
        recipient: Mapping[str, Any],
        record: Mapping[str, Any],
    ) -> None:
        context_document = {key: record[key] for key in HOST_MESSAGE_FIELDS}
        if _serialized_size(context_document) > HOST_MESSAGE_MAX_BYTES:
            raise BoardError("message_too_large", "serialized message exceeds the 256 KiB host context limit")
        unread = [
            message
            for message in team["messages"].values()
            if message["to_id"] == recipient["id"] and message["acknowledged_at"] is None
        ]
        unread.append(record)
        result = self._message_page(team, recipient, unread, limit=100)
        result.update({
            "team": team["name"],
            "recipient": recipient["name"],
            "profile": recipient["agent_type"],
            "member_name": recipient["name"],
        })
        if _serialized_size(result) > HOST_DRAIN_MAX_BYTES - 1:
            raise BoardError("inbox_limit", "serialized unread inbox exceeds the framed 8 MiB host drain limit")

    def send_message(
        self,
        context: Mapping[str, Any],
        *,
        to: str,
        message: str,
        summary: str | None = None,
        task_id: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_message = scrub_surrogates(message)
        if not safe_message.strip():
            raise BoardError("invalid_message", "message must be non-empty")
        safe_summary = scrub_surrogates(summary) if isinstance(summary, str) else summary
        safe_payload = (
            _scrub_json_surrogates(copy.deepcopy(dict(payload)))
            if payload is not None
            else {}
        )

        def send(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            recipient = self._recipient(team, to)
            if task_id is not None:
                self._task(team, task_id)
            sequence = team["next_message_sequence"]
            team["next_message_sequence"] += 1
            identifier = _message_identity(team["id"], sequence, namespace=self.namespace)
            record = {
                "id": identifier,
                "sequence": sequence,
                "from": actor["name"],
                "from_id": actor["id"],
                "to": recipient["name"],
                "to_id": recipient["id"],
                "message": safe_message,
                "text": safe_message,
                "summary": safe_summary,
                "task_id": task_id,
                "payload": safe_payload,
                "timestamp": _now(),
                "type": "message",
                "acknowledged_at": None,
            }
            self._assert_host_delivery(team, recipient, record)
            team["messages"][identifier] = record
            self._record(
                team,
                "message_sent",
                actor,
                task_id=task_id,
                detail={"message_id": identifier, "recipient_id": recipient["id"]},
            )
            return {"message": self._message_view(record)}

        return self._transaction(context["project_dir"], send, write=True)

    def list_messages(
        self,
        context: Mapping[str, Any],
        *,
        unread_only: bool = True,
        limit: int = 100,
    ) -> dict[str, Any]:
        def read(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            messages = [
                message
                for message in team["messages"].values()
                if message["to_id"] == actor["id"]
                and (not unread_only or message["acknowledged_at"] is None)
            ]
            return self._message_page(team, actor, messages, limit=limit)

        return self._transaction(context["project_dir"], read)

    def acknowledge_messages(
        self, context: Mapping[str, Any], message_ids: list[str]
    ) -> dict[str, Any]:
        def acknowledge(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            unique_ids = list(dict.fromkeys(message_ids))
            records = []
            for identifier in unique_ids:
                message = team["messages"].get(identifier)
                if message is None or message["to_id"] != actor["id"]:
                    raise BoardError("message_not_found", "message is absent or addressed to another actor")
                records.append(message)
            timestamp = _now()
            acknowledged = []
            for message in records:
                if message["acknowledged_at"] is None:
                    message["acknowledged_at"] = timestamp
                acknowledged.append(message["id"])
            self._record(team, "messages_acknowledged", actor, detail={"message_ids": acknowledged})
            return {"acknowledged": acknowledged, "count": len(acknowledged)}

        return self._transaction(context["project_dir"], acknowledge, write=True)


def _session_context(
    board: Board,
    project_dir: str | Path,
    session_id: str,
    profile: str,
    *,
    member_name: str | None = None,
) -> dict[str, Any]:
    session = _session_id(session_id)
    normalized_profile = _agent_type(profile)
    normalized_member = _slug(member_name, allow_lead=True) if member_name is not None else None

    def binding_context(state: dict[str, Any]) -> dict[str, Any]:
        candidates = [
            binding
            for binding in state["hook_bindings"].values()
            if binding["session_id"] == session and binding["profile"] == normalized_profile
        ]
        if normalized_member is not None:
            candidates = [binding for binding in candidates if binding["member_name"] == normalized_member]
        if not candidates:
            raise BoardError("hook_binding_not_found", "no active board binding for this session/profile/member")
        if len(candidates) > 1:
            raise BoardError(
                "hook_binding_ambiguous",
                "multiple board members match this session/profile; member_name is required",
            )
        binding = candidates[0]
        team = state["teams"].get(binding["team_id"])
        if team is None or team["session_id"] != session:
            raise BoardError("malformed_state", "hook binding names an invalid team")
        if team["lead"]["id"] == binding["actor_id"]:
            actor = team["lead"]
        else:
            actor = team["members"].get(binding["actor_id"])
        if actor is None or not actor.get("active", True):
            raise BoardError("hook_binding_not_found", "the bound board actor is inactive")
        return {
            "project_dir": state["project"]["canonical_path"],
            "session_id": session,
            "team": team["name"],
            "actor": {
                "role": actor["role"],
                "name": actor["name"],
                "token": binding["token"],
            },
        }

    return board._transaction(project_dir, binding_context)


def drain_session(
    state_root: str | Path,
    project_dir: str | Path,
    session_id: str,
    profile: str,
    *,
    member_name: str | None = None,
    limit: int = 100,
    namespace: str = "kimi-code",
) -> dict[str, Any]:
    """Read a native hook's bound inbox without exposing its credential to MCP."""
    board = Board(state_root, namespace=namespace)
    context = _session_context(board, project_dir, session_id, profile, member_name=member_name)
    result = board.list_messages(context, unread_only=True, limit=limit)
    result["team"] = context["team"]
    result["recipient"] = context["actor"]["name"]
    result["profile"] = profile
    result["member_name"] = context["actor"]["name"]
    return result


def acknowledge_session(
    state_root: str | Path,
    project_dir: str | Path,
    session_id: str,
    profile: str,
    message_ids: Sequence[str],
    *,
    member_name: str | None = None,
    namespace: str = "kimi-code",
) -> dict[str, Any]:
    """Acknowledge hook-injected messages after the host emits their context."""
    board = Board(state_root, namespace=namespace)
    context = _session_context(board, project_dir, session_id, profile, member_name=member_name)
    return board.acknowledge_messages(context, list(message_ids))
