"""Durable, project-isolated PACT teams, tasks, and message inboxes."""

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
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_STATE_BYTES = 32 * 1024 * 1024
STATE_VERSION = 1
NAME_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
RESERVED_NAMES = frozenset(
    {"team-lead", "main", "lead", "user", "peer", "external", "unknown", "solo"}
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


class BoardError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _digest(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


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
    if any(ord(character) < 32 for character in value):
        raise BoardError("invalid_session", "session_id cannot contain control characters")
    return value


def _token_hash(identity: str, token: str) -> str:
    return _digest("pact-board-token", identity, token)


def _new_token() -> str:
    return secrets.token_urlsafe(32)


def _canonical_project(project_dir: str) -> tuple[str, str]:
    if not isinstance(project_dir, str) or not project_dir:
        raise BoardError("invalid_project", "project_dir is required")
    path = Path(project_dir)
    if not path.is_absolute():
        raise BoardError("invalid_project", "project_dir must be absolute")
    try:
        canonical = path.resolve(strict=True)
    except OSError as exc:
        raise BoardError("invalid_project", "project_dir must name an existing directory") from exc
    if not canonical.is_dir():
        raise BoardError("invalid_project", "project_dir must name an existing directory")
    text = str(canonical)
    return text, _digest("pact-kimi-board-project", text)


def _team_identity(project_id: str, session_id: str, team_name: str) -> tuple[str, str]:
    normalized = _slug(team_name)
    return normalized, _digest("pact-kimi-board-team", project_id, session_id, normalized)


def _member_identity(team_id: str, name: str, role: str) -> str:
    return "mem_" + _digest("pact-kimi-board-member", team_id, name, role)[:24]


def _message_identity(team_id: str, sequence: int) -> str:
    return "msg_" + _digest("pact-kimi-board-message", team_id, str(sequence))[:24]


def _hook_binding_key(session_id: str, profile: str) -> str:
    return _digest("pact-kimi-board-hook", session_id, profile)


def _empty_state(canonical_path: str, project_id: str) -> dict[str, Any]:
    return {
        "v": STATE_VERSION,
        "project": {"id": project_id, "canonical_path": canonical_path},
        "revision": 0,
        "teams": {},
        "hook_bindings": {},
    }


def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BoardError("malformed_state", f"{label} must be an object")
    return value


def _validate_state(state: Any, canonical_path: str, project_id: str) -> dict[str, Any]:
    root = _require_mapping(state, "board state")
    if root.get("v") != STATE_VERSION:
        raise BoardError("malformed_state", "unsupported board state version")
    project = _require_mapping(root.get("project"), "project")
    if project.get("id") != project_id or project.get("canonical_path") != canonical_path:
        raise BoardError("project_mismatch", "board state belongs to a different canonical project")
    if not isinstance(root.get("revision"), int) or isinstance(root.get("revision"), bool):
        raise BoardError("malformed_state", "board revision must be an integer")
    teams = _require_mapping(root.get("teams"), "teams")
    _require_mapping(root.get("hook_bindings"), "hook_bindings")
    for team_id, team_value in teams.items():
        team = _require_mapping(team_value, f"team {team_id}")
        if team.get("id") != team_id:
            raise BoardError("malformed_state", "team identity does not match its storage key")
        for field in ("name", "session_id", "created_at"):
            if not isinstance(team.get(field), str):
                raise BoardError("malformed_state", f"team field {field} must be a string")
        _require_mapping(team.get("lead"), "team lead")
        for field in ("members", "tasks", "messages", "used_task_ids"):
            if not isinstance(team.get(field), dict):
                raise BoardError("malformed_state", f"team field {field} must be an object")
        if not isinstance(team.get("events"), list):
            raise BoardError("malformed_state", "team events must be an array")
        for numeric in ("next_task_sequence", "next_message_sequence", "next_event_sequence"):
            if not isinstance(team.get(numeric), int) or isinstance(team.get(numeric), bool):
                raise BoardError("malformed_state", f"team field {numeric} must be an integer")
    return dict(root)


def _dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _file_flags(extra: int) -> int:
    return extra | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _check_regular(fd: int, label: str) -> None:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise BoardError("unsafe_state", f"{label} must be a regular file")
    if stat.S_IMODE(info.st_mode) & 0o077:
        raise BoardError("unsafe_state", f"{label} permissions must be 0600")


@contextmanager
def _project_directory(root: Path, project_id: str, *, create: bool) -> Iterator[int]:
    if create:
        root.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    try:
        root_fd = os.open(str(root), _dir_flags())
    except OSError as exc:
        raise BoardError("unsafe_state", "PACT state root must be a real directory, not a symlink") from exc
    fds = [root_fd]
    try:
        fd = root_fd
        for part in ("kimi-code", "board", "projects", project_id):
            if create:
                try:
                    os.mkdir(part, DIR_MODE, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                next_fd = os.open(part, _dir_flags(), dir_fd=fd)
            except OSError as exc:
                code = "state_not_found" if exc.errno == errno.ENOENT and not create else "unsafe_state"
                raise BoardError(code, f"board directory component is unavailable: {part}") from exc
            info = os.fstat(next_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise BoardError("unsafe_state", f"board component is not a directory: {part}")
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise BoardError("unsafe_state", f"board directory permissions must be 0700: {part}")
            fds.append(next_fd)
            fd = next_fd
        yield fd
    finally:
        for descriptor in reversed(fds):
            os.close(descriptor)


def _read_state(directory_fd: int, canonical_path: str, project_id: str) -> dict[str, Any]:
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
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BoardError("malformed_state", "board state is not valid UTF-8 JSON") from exc
    return _validate_state(decoded, canonical_path, project_id)


def _write_state(directory_fd: int, state: Mapping[str, Any]) -> None:
    encoded = (json.dumps(state, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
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
    def __init__(self, state_root: Path) -> None:
        self.state_root = Path(state_root).absolute()

    def _transaction(
        self,
        project_dir: str,
        operation: Callable[[dict[str, Any]], Any],
        *,
        create: bool = False,
        write: bool = False,
    ) -> Any:
        canonical_path, project_id = _canonical_project(project_dir)
        with _project_directory(self.state_root, project_id, create=create) as directory_fd:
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
                        state = _read_state(directory_fd, canonical_path, project_id)
                    except BoardError as exc:
                        if not (create and exc.code == "state_not_found"):
                            raise
                        state = _empty_state(canonical_path, project_id)
                    result = operation(state)
                    if write:
                        state["revision"] += 1
                        _write_state(directory_fd, state)
                    return result
                finally:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)

    def _team(self, state: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
        session_id = _session_id(context["session_id"])
        team_name, team_id = _team_identity(state["project"]["id"], session_id, context["team"])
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
        self, project_dir: str, session_id: str, team: str, lead_name: str = "team-lead"
    ) -> dict[str, Any]:
        session = _session_id(session_id)
        _slug(team)
        normalized_lead = _slug(lead_name, allow_lead=True)
        token = _new_token()

        def create(state: dict[str, Any]) -> dict[str, Any]:
            name, team_id = _team_identity(state["project"]["id"], session, team)
            if team_id in state["teams"]:
                raise BoardError("team_exists", "team already exists in this project and session")
            lead_id = _member_identity(team_id, normalized_lead, "lead")
            lead = {
                "id": lead_id,
                "name": normalized_lead,
                "role": "lead",
                "agent_type": "pact-orchestrator",
                "token_hash": _token_hash(lead_id, token),
                "active": True,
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
            binding_key = _hook_binding_key(session, "pact-orchestrator")
            existing_binding = state["hook_bindings"].get(binding_key)
            if existing_binding is not None:
                raise BoardError("session_team_conflict", "this session/profile is already bound to a team")
            state["hook_bindings"][binding_key] = {
                "team_id": team_id,
                "actor_id": lead_id,
                "token": token,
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

        return self._transaction(project_dir, create, create=True, write=True)

    def get_team(self, context: Mapping[str, Any], include_evidence: bool = False) -> dict[str, Any]:
        def read(state: dict[str, Any]) -> dict[str, Any]:
            team, _actor = self._authenticated_team(state, context)
            return {"team": self._team_view(team, include_evidence=include_evidence)}

        return self._transaction(context["project_dir"], read)

    def add_member(
        self, context: Mapping[str, Any], name: str, agent_type: str
    ) -> dict[str, Any]:
        normalized = _slug(name)
        normalized_type = _agent_type(agent_type)
        if normalized_type == "pact-orchestrator":
            raise BoardError("invalid_agent_type", "teammates cannot bind the orchestrator profile")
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
            member_id = _member_identity(team["id"], normalized, "teammate")
            if existing is not None and existing.get("active", True):
                raise BoardError("member_exists", "an active member already has this name")
            member = {
                "id": member_id,
                "name": normalized,
                "role": "teammate",
                "agent_type": normalized_type,
                "token_hash": _token_hash(member_id, token),
                "active": True,
            }
            team["members"][member_id] = member
            state["hook_bindings"][_hook_binding_key(team["session_id"], normalized_type)] = {
                "team_id": team["id"],
                "actor_id": member_id,
                "token": token,
            }
            self._record(team, "member_added", actor, detail={"member_id": member_id})
            return {"team_id": team["id"], "actor": self._public_actor(member), "token": token}

        return self._transaction(context["project_dir"], add, write=True)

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
            binding_key = _hook_binding_key(team["session_id"], member["agent_type"])
            binding = state["hook_bindings"].get(binding_key)
            if binding is not None and binding.get("actor_id") == member["id"]:
                del state["hook_bindings"][binding_key]
            self._record(team, "member_removed", actor, detail={"member_id": member["id"]})
            return {"removed": self._public_actor(member)}

        return self._transaction(context["project_dir"], remove, write=True)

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
            raise BoardError("task_not_found", f"task does not exist: {task_id}")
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
        return task["status"] == "completed" and "completion_disputed" not in task["metadata"]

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
            task["status"] == "pending" and not open_blockers and not result.get("deleted", False)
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
        if not subject.strip() or not description.strip():
            raise BoardError("invalid_task", "subject and description must be non-empty")
        requested_id = _slug(task_id) if task_id is not None else None

        def create(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            if actor["role"] != "lead":
                raise BoardError("lead_only", "only the team lead can create tasks")
            identifier = requested_id or str(team["next_task_sequence"])
            if identifier in team["used_task_ids"]:
                raise BoardError("task_id_reused", "task IDs are never reused, including after deletion")
            if requested_id is None:
                team["next_task_sequence"] += 1
            owner_record = self._owner(team, owner)
            if owner is not None and owner_record is None:
                raise BoardError("owner_not_found", "task owner must be an active team member")
            dependencies = list(dict.fromkeys((blocked_by or []) + (blocks or [])))
            if identifier in dependencies:
                raise BoardError("dependency_cycle", "a task cannot depend on itself")
            for dependency in dependencies:
                self._task(team, dependency)
            timestamp = _now()
            task = {
                "id": identifier,
                "subject": subject,
                "description": description,
                "status": "pending",
                "owner": owner,
                "metadata": copy.deepcopy(dict(metadata or {})),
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
            self._record_submission(team, task, actor, "teachback")
            self._record_submission(team, task, actor, "handoff")
            return {"task": self._task_view(team, task)}

        return self._transaction(context["project_dir"], create, write=True)

    def _variety_total(self, task: Mapping[str, Any], team: Mapping[str, Any]) -> int | None:
        candidates = [task["metadata"]]
        for blocked_id in task.get("blocks", []):
            blocked = team["tasks"].get(blocked_id)
            if blocked is not None:
                candidates.append(blocked["metadata"])
        for metadata in candidates:
            variety = metadata.get("variety")
            if isinstance(variety, Mapping):
                total = variety.get("total", variety.get("score"))
                if isinstance(total, int) and not isinstance(total, bool) and 4 <= total <= 16:
                    return total
                dimensions = [variety.get(key) for key in ("novelty", "scope", "uncertainty", "risk")]
                if all(isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 4 for value in dimensions):
                    return sum(dimensions)
            total = metadata.get("variety_score")
            if isinstance(total, int) and not isinstance(total, bool) and 4 <= total <= 16:
                return total
        return None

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
            for submission_key in ("teachback_submit", "handoff"):
                if submission_key not in metadata:
                    continue
                old_value = previous["metadata"].get(submission_key)
                new_value = metadata[submission_key]
                if old_value is not None and new_value != old_value:
                    old_revision = previous["metadata"].get("revision_number", 1)
                    if revision != old_revision + 1:
                        raise BoardError(
                            "revision_required",
                            f"rewriting {submission_key} requires revision_number {old_revision + 1}",
                        )
        if status == "completed" and actor["role"] == "lead" and task.get("owner") != actor["name"]:
            if not self._is_signal(task):
                if "teachback_submit" not in metadata and "handoff" not in metadata:
                    raise BoardError("handoff_required", "lead acceptance requires a teachback or HANDOFF submission")

    def _completion_exempt(self, team: Mapping[str, Any], task: Mapping[str, Any], actor: Mapping[str, Any]) -> bool:
        if task.get("owner") != actor["name"]:
            return False
        if self._is_signal(task):
            return True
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
    ) -> None:
        if actor["role"] == "lead" or task.get("owner") == actor["name"]:
            return
        dispute_only = (
            status == "completed"
            and owner is None
            and metadata is None
            and subject is None
            and description is None
        )
        if dispute_only:
            return
        if task.get("owner") is None and owner == actor["name"] and metadata is None:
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
        def update(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            task = self._task(team, task_id)
            previous = copy.deepcopy(task)
            self._assert_task_access(
                team,
                task,
                actor,
                owner=owner if owner_present else None,
                metadata=metadata,
                subject=subject,
                description=description,
                status=status,
            )
            if subject is not None:
                if not subject.strip():
                    raise BoardError("invalid_task", "subject must be non-empty")
                task["subject"] = subject
            if description is not None:
                if not description.strip():
                    raise BoardError("invalid_task", "description must be non-empty")
                task["description"] = description
            if owner_present:
                if actor["role"] != "lead":
                    if task.get("owner") is not None or owner != actor["name"]:
                        raise BoardError("not_task_owner", "a teammate can only claim an unowned task for itself")
                if owner is not None and self._owner(team, owner) is None:
                    raise BoardError("owner_not_found", "task owner must be an active team member")
                task["owner"] = owner
            if metadata is not None:
                for key, value in metadata.items():
                    if value is None:
                        task["metadata"].pop(key, None)
                    else:
                        task["metadata"][key] = copy.deepcopy(value)
            for blocker in add_blocked_by or []:
                self._task(team, blocker)
                if blocker not in task["blockedBy"]:
                    task["blockedBy"].append(blocker)
                if task_id not in team["tasks"][blocker]["blocks"]:
                    team["tasks"][blocker]["blocks"].append(task_id)
            for blocked in add_blocks or []:
                self._task(team, blocked)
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
            self._validate_metadata(task, team, actor, previous=previous, status=task["status"])
            for kind in ("teachback", "handoff"):
                key = f"{kind}_rejection"
                if key in task["metadata"] and (
                    key not in previous["metadata"] or task["metadata"][key] != previous["metadata"][key]
                ):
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
                    self._record_submission(team, task, actor, kind)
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

        return self._transaction(context["project_dir"], update, write=True)

    def get_task(self, context: Mapping[str, Any], task_id: str) -> dict[str, Any]:
        def read(state: dict[str, Any]) -> dict[str, Any]:
            team, _actor = self._authenticated_team(state, context)
            task = self._task(team, task_id)
            return {
                "task": self._task_view(team, task),
                "evidence": [
                    copy.deepcopy(event) for event in team["events"] if event.get("task_id") == task_id
                ],
            }

        return self._transaction(context["project_dir"], read)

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

        return self._transaction(context["project_dir"], read)

    def _recipient(self, team: Mapping[str, Any], name: str) -> Mapping[str, Any]:
        if name in {"team-lead", "main"}:
            return team["lead"]
        recipient = self._owner(team, name)
        if recipient is None:
            raise BoardError("recipient_not_found", "message recipient must be an active team member")
        return recipient

    def _message_view(self, message: Mapping[str, Any]) -> dict[str, Any]:
        return copy.deepcopy(dict(message))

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
        if not message.strip():
            raise BoardError("invalid_message", "message must be non-empty")

        def send(state: dict[str, Any]) -> dict[str, Any]:
            team, actor = self._authenticated_team(state, context)
            recipient = self._recipient(team, to)
            if task_id is not None:
                self._task(team, task_id)
            sequence = team["next_message_sequence"]
            team["next_message_sequence"] += 1
            identifier = _message_identity(team["id"], sequence)
            record = {
                "id": identifier,
                "from": actor["name"],
                "from_id": actor["id"],
                "to": recipient["name"],
                "to_id": recipient["id"],
                "message": message,
                "text": message,
                "summary": summary,
                "task_id": task_id,
                "payload": copy.deepcopy(dict(payload)) if payload is not None else None,
                "timestamp": _now(),
                "type": "message",
                "acknowledged_at": None,
            }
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
            messages.sort(key=lambda message: (message["timestamp"], message["id"]))
            selected = [self._message_view(message) for message in messages[:limit]]
            return {
                "messages": selected,
                "count": len(selected),
                "unread": sum(1 for message in messages if message["acknowledged_at"] is None),
                "drain": {
                    "acknowledgement": "explicit",
                    "context_injection": "acknowledge IDs only after successful additionalContext injection",
                    "durable_state_authoritative": True,
                },
            }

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
    board: Board, project_dir: str, session_id: str, profile: str
) -> dict[str, Any]:
    session = _session_id(session_id)
    normalized_profile = _agent_type(profile)

    def binding_context(state: dict[str, Any]) -> dict[str, Any]:
        binding = state["hook_bindings"].get(_hook_binding_key(session, normalized_profile))
        if binding is None:
            raise BoardError("hook_binding_not_found", "no active board binding for this session/profile")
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
    state_root: Path,
    project_dir: str,
    session_id: str,
    profile: str,
    *,
    limit: int = 100,
) -> dict[str, Any]:
    """Read a native hook's bound inbox without exposing its credential to MCP."""
    board = Board(state_root)
    context = _session_context(board, project_dir, session_id, profile)
    result = board.list_messages(context, unread_only=True, limit=limit)
    result["team"] = context["team"]
    result["recipient"] = context["actor"]["name"]
    result["profile"] = profile
    return result


def acknowledge_session(
    state_root: Path,
    project_dir: str,
    session_id: str,
    profile: str,
    message_ids: list[str],
) -> dict[str, Any]:
    """Acknowledge hook-injected messages after the host emits their context."""
    board = Board(state_root)
    context = _session_context(board, project_dir, session_id, profile)
    return board.acknowledge_messages(context, message_ids)
