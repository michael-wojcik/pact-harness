from __future__ import annotations

import fcntl
import hashlib
import os
import re
import stat
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .jsonutil import JsonError, dumps, loads, object_value, string


# Parity with runtime/decode.py::DENY_REASON_MAX_CHARS and render.MAX_REFUSAL_CHARS
# (v4.9.12 wait_filler_gate Tier-3 lead max: 4,806 chars).
MAX_DEFERRED_REASON_CHARS = 8000

# Serialized session state byte ceiling and deferred-list JSON budget.
# Reserving >=192 KiB inside MAX_STATE_BYTES guarantees agents (<=64),
# pending (<=16), active, and last_finished always fit under ensure_ascii=True.
MAX_STATE_BYTES = 256 * 1024
MAX_DEFERRED_JSON_BYTES = 64 * 1024

_TRUNCATION_MARKER_RE = re.compile(r"\n\[text truncated; showing first (\d+) characters\]\Z")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# Align with runtime/decode.py G-63 targeted bidi/zero-width set: preserve
# ZWNJ (U+200C) and ZWJ (U+200D) for Arabic/Indic shaping and ZWJ emoji.
_TARGETED_FORMAT_CONTROLS = frozenset(
    "\u200b\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff"
)


class IdentityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class IdentityDecision:
    actor: dict[str, Any]
    issue: str | None = None
    parent_call_id: str | None = None
    board_member: str | None = None


class IdentityStore:
    def __init__(self, state_root: Path, *, main_agent: str | None = None):
        self.state_root = state_root
        self.main_agent = main_agent
        self._directory_fd: int | None = None

    def close(self) -> None:
        if self._directory_fd is not None:
            os.close(self._directory_fd)
            self._directory_fd = None

    def __enter__(self) -> "IdentityStore":
        self._directory_fd = self._open_directory()
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def resolve(self, native: Mapping[str, Any], *, deadline: float | None = None) -> IdentityDecision:
        session_id = string(native.get("session_id"), "session_id")
        cwd = string(native.get("cwd"), "cwd")
        event = string(native.get("hook_event_name"), "hook_event_name")
        key = self._key(session_id, cwd)
        with self._locked(key, deadline) as state:
            return self._resolve_locked(state, event, native)

    def defer(self, native: Mapping[str, Any], reasons: list[str], *, deadline: float | None = None) -> None:
        if not reasons:
            return
        key = self._key(
            string(native.get("session_id"), "session_id"),
            string(native.get("cwd"), "cwd"),
        )
        with self._locked(key, deadline) as state:
            deferred = list(state["deferred"])
            for reason in reasons:
                bounded = _bound_deferred_reason(reason)
                if not bounded:
                    continue
                bounded = _fit_deferred_item(bounded, MAX_DEFERRED_JSON_BYTES)
                if not bounded or bounded in deferred:
                    continue
                deferred.append(bounded)
                deferred = deferred[-16:]
                while len(deferred) > 1 and _json_byte_length(deferred) > MAX_DEFERRED_JSON_BYTES:
                    deferred.pop(0)
            while len(deferred) > 1 and _json_byte_length(deferred) > MAX_DEFERRED_JSON_BYTES:
                deferred.pop(0)
            if len(deferred) == 1 and _json_byte_length(deferred) > MAX_DEFERRED_JSON_BYTES:
                deferred[0] = _fit_deferred_item(deferred[0], MAX_DEFERRED_JSON_BYTES)
            state["deferred"] = deferred

    def deferred(self, native: Mapping[str, Any], *, deadline: float | None = None) -> list[str]:
        key = self._key(
            string(native.get("session_id"), "session_id"),
            string(native.get("cwd"), "cwd"),
        )
        with self._locked(key, deadline) as state:
            return list(state["deferred"])

    def consume_deferred(self, native: Mapping[str, Any], *, deadline: float | None = None) -> None:
        key = self._key(
            string(native.get("session_id"), "session_id"),
            string(native.get("cwd"), "cwd"),
        )
        with self._locked(key, deadline) as state:
            state["deferred"] = []

    def _resolve_locked(
        self,
        state: dict[str, Any],
        event: str,
        native: Mapping[str, Any],
    ) -> IdentityDecision:
        if event == "SessionStart":
            if state["active"] is not None or state["pending"]:
                return self._ambiguous(state, "session start overlaps an active specialist")
            profile = native.get("profile")
            if profile is not None and not isinstance(profile, str):
                raise IdentityError("SessionStart.profile must be a string when present")
            lead_agents = {"pact-orchestrator", "pact-harness:pact-orchestrator"}
            configured_lead = self.main_agent in lead_agents
            native_lead = profile in lead_agents
            generic_profile = profile in {None, "agent", "default"}
            state["lead"] = native_lead or (configured_lead and generic_profile)
            state["pending"] = []
            state["active"] = None
            state["last_finished"] = None
            state["ambiguous"] = None
            if configured_lead and not generic_profile and not native_lead:
                return IdentityDecision(
                    {"role": "unknown"},
                    f"native main profile {profile!r} contradicts the orchestrator configuration",
                )
            return self._main(state)
        if event == "SessionEnd":
            decision = self._main(state)
            state["pending"] = []
            state["active"] = None
            state["last_finished"] = None
            state["ambiguous"] = None
            state["deferred"] = []
            return decision
        if event == "UserPromptSubmit":
            return self._main(state)
        if event in {"PreCompact", "PostCompact", "TurnStarted"}:
            if state["active"] is not None or state["pending"]:
                return self._ambiguous(state, "compaction or task origin overlaps a specialist")
            return self._main(state)
        if event == "PreToolUse" and native.get("tool_name") == "AgentSwarm":
            return self._ambiguous(
                state,
                "AgentSwarm is forbidden by the single-specialist contract",
                actor=self._main(state),
            )
        if event == "PreToolUse" and native.get("tool_name") == "Agent":
            return self._spawn(state, native)
        if event in {"PostToolUse", "PostToolUseFailure"} and native.get("tool_name") == "Agent":
            return self._finish_spawn(state, native)
        if event == "SubagentStart":
            return self._start_agent(state, native)
        if event == "SubagentStop":
            return self._stop_agent(state, native)
        if event == "Stop":
            return self._stop_turn(state, native)
        if event in {"PreToolUse", "PostToolUse", "PostToolUseFailure"}:
            return self._tool(state)
        return self._main(state)

    def _spawn(self, state: dict[str, Any], native: Mapping[str, Any]) -> IdentityDecision:
        tool_input = object_value(native.get("tool_input"), "tool_input")
        try:
            string(tool_input.get("description"), "tool_input.description")
        except JsonError as exc:
            raise IdentityError(str(exc)) from exc
        prompt = string(tool_input.get("prompt"), "tool_input.prompt", allow_empty=True)
        prompt_member = board_member_from_prompt(prompt)
        resume_id = tool_input.get("resume")
        if resume_id is not None:
            resume_id = string(resume_id, "tool_input.resume")
            if "subagent_type" in tool_input:
                raise IdentityError("Agent resume must not set subagent_type")
            previous = state["agents"].get(resume_id)
            if previous is None:
                return self._ambiguous(
                    state,
                    f"Agent resume id {resume_id!r} has no persisted completed binding",
                    actor=self._main(state),
                )
            agent_name = previous["agent_name"]
        else:
            agent_name = string(tool_input.get("subagent_type"), "tool_input.subagent_type")
        previous_member = previous.get("board_member") if resume_id is not None else None
        if prompt_member is not None and previous_member is not None and prompt_member != previous_member:
            raise IdentityError("Agent resume board member contradicts the persisted binding")
        candidate = {
            "call_id": string(native.get("tool_call_id"), "tool_call_id"),
            "agent_name": agent_name,
            "prompt_digest": _digest(prompt),
            "stop_seen": False,
        }
        board_member = prompt_member or previous_member
        if board_member is not None:
            candidate["board_member"] = board_member
        if resume_id is not None:
            candidate["resume_id"] = resume_id
        if any(item["call_id"] == candidate["call_id"] for item in state["pending"]):
            raise IdentityError("duplicate Agent tool_call_id")
        active = state["active"]
        if active is not None and active["call_id"] == candidate["call_id"]:
            raise IdentityError("duplicate active Agent tool_call_id")
        background = tool_input.get("run_in_background", False)
        if not isinstance(background, bool):
            raise IdentityError("Agent run_in_background must be a boolean")
        state["pending"].append(candidate)
        if background:
            return self._ambiguous(
                state,
                "background Agent dispatch is forbidden by the single-specialist contract",
                actor=self._main(state),
            )
        if active is not None or len(state["pending"]) > 1:
            return self._ambiguous(
                state,
                "parallel or nested Agent dispatch is forbidden by the single-specialist contract",
                actor=self._main(state),
            )
        return self._main(state)

    def _start_agent(self, state: dict[str, Any], native: Mapping[str, Any]) -> IdentityDecision:
        if state["ambiguous"]:
            return self._ambiguous(state, "specialist start is ambiguous after overlapping dispatch")
        agent_name = string(native.get("agent_name"), "agent_name")
        prompt = string(native.get("prompt"), "prompt", allow_empty=True)
        active = state["active"]
        candidate = active
        if candidate is None and len(state["pending"]) == 1:
            candidate = state["pending"][0]
        finished = state.get("last_finished")
        current_matches = candidate is not None and (
            candidate["agent_name"] == agent_name
            and _prompt_matches(candidate["prompt_digest"], prompt)
        )
        finished_matches = finished is not None and (
            finished["agent_name"] == agent_name
            and _prompt_matches(finished["prompt_digest"], prompt)
        )
        if finished_matches and not current_matches:
            return self._specialist(finished)
        if active is not None or len(state["pending"]) > 1 or candidate is None:
            return self._ambiguous(state, "specialist start has no unique pending Agent call")
        if not current_matches:
            return self._ambiguous(state, "specialist start does not match the pending Agent call")
        state["active"] = candidate
        state["pending"] = []
        return self._specialist(candidate)

    def _stop_agent(self, state: dict[str, Any], native: Mapping[str, Any]) -> IdentityDecision:
        if state["ambiguous"]:
            return self._ambiguous(state, "specialist stop has no single active binding")
        active = state["active"]
        if active is None and len(state["pending"]) == 1:
            active = state["pending"][0]
        finished = state.get("last_finished")
        if (
            finished is not None
            and finished["agent_name"] == native.get("agent_name")
            and (active is None or active["agent_name"] != native.get("agent_name"))
        ):
            return self._specialist(finished)
        if active is None:
            return self._ambiguous(state, "specialist stop has no single active binding")
        if active["stop_seen"] or active["agent_name"] != native.get("agent_name"):
            return self._ambiguous(state, "specialist stop does not match the active binding")
        active["stop_seen"] = True
        return self._specialist(active)

    def _finish_spawn(self, state: dict[str, Any], native: Mapping[str, Any]) -> IdentityDecision:
        call_id = string(native.get("tool_call_id"), "tool_call_id")
        active = state["active"]
        matched = active is not None and active["call_id"] == call_id
        remaining = [item for item in state["pending"] if item["call_id"] != call_id]
        matched = matched or len(remaining) != len(state["pending"])
        if not matched:
            return self._ambiguous(state, "Agent result has no matching dispatch")
        binding = active if active is not None and active["call_id"] == call_id else next(
            (item for item in state["pending"] if item["call_id"] == call_id),
            None,
        )
        state["last_finished"] = None
        if binding is not None:
            agent_id = _agent_id_from_result(native.get("tool_output"))
            if agent_id is not None:
                if (
                    binding.get("resume_id") not in {None, agent_id}
                    or binding.get("agent_id") not in {None, agent_id}
                ):
                    return self._ambiguous(state, "Agent result changed the persisted agent id")
                state["agents"][agent_id] = {
                    "agent_name": binding["agent_name"],
                    "board_member": binding.get("board_member"),
                }
                state["last_finished"] = {**binding, "agent_id": agent_id}
                if len(state["agents"]) > 64:
                    oldest = next(iter(state["agents"]))
                    del state["agents"][oldest]
        state["pending"] = remaining
        if active is not None and active["call_id"] == call_id:
            state["active"] = None
        if not state["pending"] and state["active"] is None:
            state["ambiguous"] = None
        return self._main(state)

    def _tool(self, state: dict[str, Any]) -> IdentityDecision:
        if state["ambiguous"]:
            return self._ambiguous(state, "tool frame has ambiguous role inheritance")
        active = state["active"]
        if active is not None:
            return self._specialist(active)
        if len(state["pending"]) == 1:
            return self._specialist(state["pending"][0])
        if state["pending"]:
            return self._ambiguous(state, "tool frame has multiple pending specialist bindings")
        return self._main(state)

    def _stop_turn(self, state: dict[str, Any], native: Mapping[str, Any]) -> IdentityDecision:
        transcript = native.get("transcript_path")
        is_main = isinstance(transcript, str) and "/agents/main/" in transcript
        is_child = isinstance(transcript, str) and "/agents/agent-" in transcript
        if is_main:
            return self._main(state)
        active = state["active"]
        if active is None and len(state["pending"]) == 1:
            active = state["pending"][0]
        match = re.search(r"/agents/(agent-[A-Za-z0-9_-]{1,58})/", transcript) if is_child else None
        agent_id = match.group(1) if match is not None else None
        finished = state.get("last_finished")
        if is_child and not state["ambiguous"]:
            expected_id = (
                active.get("agent_id") or active.get("resume_id")
                if active is not None
                else None
            )
            if active is not None and expected_id == agent_id and agent_id is not None:
                return self._specialist(active)
            if finished is not None and agent_id == finished["agent_id"]:
                return self._specialist(finished)
            if active is not None and expected_id is None and agent_id is not None:
                active["agent_id"] = agent_id
                return self._specialist(active)
            if active is not None:
                return self._ambiguous(state, "child Stop agent id contradicts the specialist binding")
        if is_child and finished is not None and agent_id == finished["agent_id"]:
            return self._specialist(finished)
        if is_child:
            return self._ambiguous(state, "child Stop has no active specialist binding")
        return self._ambiguous(state, "Stop transcript does not establish main or active-child identity")

    def _main(self, state: Mapping[str, Any]) -> IdentityDecision:
        if state["lead"]:
            return IdentityDecision(
                {"role": "lead", "type": "pact-orchestrator"},
                board_member="team-lead",
            )
        return IdentityDecision({"role": "unknown"})

    def _specialist(self, active: Mapping[str, Any]) -> IdentityDecision:
        name = active["agent_name"]
        return IdentityDecision(
            {"role": "teammate", "name": name, "type": name},
            parent_call_id=active["call_id"],
            board_member=active.get("board_member"),
        )

    def _ambiguous(
        self,
        state: dict[str, Any],
        reason: str,
        *,
        actor: IdentityDecision | None = None,
    ) -> IdentityDecision:
        state["ambiguous"] = reason
        if actor is not None:
            return IdentityDecision(actor.actor, reason, actor.parent_call_id, actor.board_member)
        return IdentityDecision({"role": "unknown"}, reason)

    def _key(self, session_id: str, cwd: str) -> str:
        return _digest(session_id + "\x00" + cwd)

    def _open_directory(self) -> int:
        root = self.state_root
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        root_stat = root.lstat()
        if not stat.S_ISDIR(root_stat.st_mode) or stat.S_ISLNK(root_stat.st_mode):
            raise IdentityError("PACT_HOME must be a real directory")
        if root_stat.st_uid != os.geteuid():
            raise IdentityError("PACT_HOME is not owned by the current user")
        if root_stat.st_mode & 0o077:
            raise IdentityError("PACT_HOME must not be accessible by group or other users")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        try:
            for name in ("pact-harness", "kimi-code", "sessions"):
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(name, flags, dir_fd=fd)
                child_stat = os.fstat(child)
                if not stat.S_ISDIR(child_stat.st_mode) or child_stat.st_uid != os.geteuid():
                    raise IdentityError("identity state directory is unsafe")
                if child_stat.st_mode & 0o077:
                    raise IdentityError("identity state directory permissions are unsafe")
                os.close(fd)
                fd = child
            return fd
        except Exception:
            os.close(fd)
            raise

    def _locked(self, key: str, deadline: float | None) -> "_LockedState":
        if self._directory_fd is None:
            raise IdentityError("identity store is not open")
        return _LockedState(self._directory_fd, key, deadline)


class _LockedState:
    def __init__(self, directory_fd: int, key: str, deadline: float | None):
        self.directory_fd = directory_fd
        self.key = key
        self.deadline = deadline
        self.lock_fd: int | None = None
        self.state: dict[str, Any] | None = None

    def __enter__(self) -> dict[str, Any]:
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        self.lock_fd = os.open(f"{self.key}.lock", flags, 0o600, dir_fd=self.directory_fd)
        try:
            lock_stat = os.fstat(self.lock_fd)
            if not stat.S_ISREG(lock_stat.st_mode) or lock_stat.st_uid != os.geteuid():
                raise IdentityError("identity lock is not a regular user-owned file")
            if lock_stat.st_mode & 0o077:
                raise IdentityError("identity lock permissions are unsafe")
            if self.deadline is None:
                fcntl.flock(self.lock_fd, fcntl.LOCK_EX)
            else:
                while True:
                    try:
                        fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        remaining = self.deadline - time.monotonic()
                        if remaining <= 0:
                            raise IdentityError("identity lock deadline exceeded")
                        time.sleep(min(0.05, remaining))
            if self.deadline is not None and time.monotonic() >= self.deadline:
                raise IdentityError("identity lock deadline exceeded")
            self.state = self._read()
            return self.state
        except Exception:
            os.close(self.lock_fd)
            self.lock_fd = None
            raise

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        try:
            if self.state is not None and exc_type is None:
                self._write(self.state)
        finally:
            if self.lock_fd is not None:
                fcntl.flock(self.lock_fd, fcntl.LOCK_UN)
                os.close(self.lock_fd)

    def _read(self) -> dict[str, Any]:
        try:
            fd = os.open(
                f"{self.key}.json",
                os.O_RDONLY | os.O_NOFOLLOW,
                dir_fd=self.directory_fd,
            )
        except FileNotFoundError:
            return _empty_state()
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise IdentityError("identity state is not a private regular file")
            if info.st_size > MAX_STATE_BYTES:
                raise IdentityError("identity state exceeds its size bound")
            data = b""
            while len(data) <= MAX_STATE_BYTES:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                data += chunk
            if len(data) > MAX_STATE_BYTES:
                raise IdentityError("identity state exceeds its size bound")
        finally:
            os.close(fd)
        try:
            value = object_value(loads(data, maximum=MAX_STATE_BYTES), "identity state")
            _validate_state(value)
            return value
        except (JsonError, ValueError) as exc:
            raise IdentityError(f"invalid identity state: {exc}") from exc

    def _write(self, state: Mapping[str, Any]) -> None:
        data = dumps(state, maximum=MAX_STATE_BYTES)
        temporary = f"{self.key}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(temporary, flags, 0o600, dir_fd=self.directory_fd)
        try:
            offset = 0
            while offset < len(data):
                offset += os.write(fd, data[offset:])
            os.fsync(fd)
            os.close(fd)
            fd = -1
            target = f"{self.key}.json"
            try:
                info = os.stat(target, dir_fd=self.directory_fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
                    raise IdentityError("identity replacement target is unsafe")
            except FileNotFoundError:
                pass
            os.replace(temporary, target, src_dir_fd=self.directory_fd, dst_dir_fd=self.directory_fd)
        finally:
            if fd >= 0:
                os.close(fd)
            try:
                os.unlink(temporary, dir_fd=self.directory_fd)
            except FileNotFoundError:
                pass


def _empty_state() -> dict[str, Any]:
    return {
        "v": 1,
        "lead": False,
        "pending": [],
        "active": None,
        "last_finished": None,
        "ambiguous": None,
        "deferred": [],
        "agents": {},
    }


def _validate_state(value: dict[str, Any]) -> None:
    value.setdefault("agents", {})
    required = {"v", "lead", "pending", "active", "ambiguous", "deferred", "agents"}
    if not required <= set(value) or set(value) - required - {"last_finished"}:
        raise ValueError("identity state keys differ from the schema")
    if value["v"] != 1 or not isinstance(value["lead"], bool):
        raise ValueError("identity state version or lead flag is invalid")
    if not isinstance(value["pending"], list) or len(value["pending"]) > 16:
        raise ValueError("identity pending list is invalid")
    for item in value["pending"]:
        _validate_binding(item)
    if value["active"] is not None:
        _validate_binding(value["active"])
    if value.get("last_finished") is not None:
        _validate_binding(value["last_finished"])
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value["last_finished"].get("agent_id", "")):
            raise ValueError("identity finished agent id is invalid")
    if not isinstance(value["agents"], dict) or len(value["agents"]) > 64:
        raise ValueError("identity agent registry is invalid")
    for agent_id, record in value["agents"].items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", agent_id):
            raise ValueError("persisted agent id is invalid")
        if not isinstance(record, dict) or set(record) - {"agent_name", "board_member"} or "agent_name" not in record:
            raise ValueError("persisted agent record is invalid")
        if not isinstance(record["agent_name"], str) or not record["agent_name"]:
            raise ValueError("persisted agent name is invalid")
        if record.get("board_member") is not None and not _valid_board_member(record["board_member"]):
            raise ValueError("persisted board member is invalid")
    if value["ambiguous"] is not None and not isinstance(value["ambiguous"], str):
        raise ValueError("identity ambiguity marker is invalid")
    if (
        not isinstance(value["deferred"], list)
        or len(value["deferred"]) > 16
        or any(not _valid_deferred_item(item) for item in value["deferred"])
    ):
        raise ValueError("deferred refusal list is invalid")


def _validate_binding(value: Any) -> None:
    required = {"call_id", "agent_name", "prompt_digest", "stop_seen"}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - {"resume_id", "board_member", "agent_id"}:
        raise ValueError("identity binding is invalid")
    if any(not isinstance(value[key], str) or not value[key] for key in required - {"stop_seen"}):
        raise ValueError("identity binding strings are invalid")
    for key in ("resume_id", "agent_id"):
        if key in value and (
            not isinstance(value[key], str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value[key])
        ):
            raise ValueError(f"identity {key.replace('_', ' ')} is invalid")
    if "board_member" in value and not _valid_board_member(value["board_member"]):
        raise ValueError("identity board member is invalid")
    if not isinstance(value["stop_seen"], bool):
        raise ValueError("identity binding stop flag is invalid")


def _valid_board_member(value: Any) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", value)) and len(value) <= 64


def board_member_from_prompt(prompt: str) -> str | None:
    markers = re.findall(r"(?m)^PACT_BOARD_MEMBER=(.*)$", prompt)
    if not markers:
        return None
    if len(markers) != 1 or not _valid_board_member(markers[0]):
        raise IdentityError("PACT_BOARD_MEMBER must be one safe board member name")
    return markers[0]


def _agent_id_from_result(output: Any) -> str | None:
    if not isinstance(output, str):
        return None
    match = re.search(r"(?m)^agent_id: ([A-Za-z0-9_-]{1,64})$", output)
    return match.group(1) if match else None


def _format_truncation_marker(count: int) -> str:
    return f"\n[text truncated; showing first {count} characters]"


def _split_truncation_marker(value: str) -> tuple[str, int | None]:
    match = _TRUNCATION_MARKER_RE.search(value)
    if match is None:
        return value, None
    return value[: match.start()], int(match.group(1))


def _valid_deferred_item(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    head, marker_count = _split_truncation_marker(value)
    if marker_count is not None:
        return len(head) <= MAX_DEFERRED_REASON_CHARS and marker_count == len(head)
    return len(value) <= MAX_DEFERRED_REASON_CHARS


def _sanitize_deferred_text(value: str) -> str:
    cleaned = _ANSI_CSI_RE.sub("", _ANSI_OSC_RE.sub("", value))
    out: list[str] = []
    for character in cleaned:
        code = ord(character)
        if character in ("\n", "\t"):
            out.append(character)
        elif code < 0x20 or 0x7F <= code <= 0x9F:
            continue
        elif 0xD800 <= code <= 0xDFFF:
            out.append("\ufffd")
        elif character in _TARGETED_FORMAT_CONTROLS:
            continue
        else:
            out.append(character)
    return "".join(out)


def _bound_deferred_reason(reason: str) -> str:
    clean = _sanitize_deferred_text(reason).strip()
    if not clean:
        return ""
    head, marker_count = _split_truncation_marker(clean)
    if marker_count is not None:
        if len(head) <= MAX_DEFERRED_REASON_CHARS:
            if marker_count == len(head):
                return clean
            return f"{head}{_format_truncation_marker(len(head))}"
        trimmed = head[:MAX_DEFERRED_REASON_CHARS]
        return f"{trimmed}{_format_truncation_marker(len(trimmed))}"
    if len(clean) <= MAX_DEFERRED_REASON_CHARS:
        return clean
    trimmed = clean[:MAX_DEFERRED_REASON_CHARS]
    return f"{trimmed}{_format_truncation_marker(len(trimmed))}"


def _json_byte_length(value: Any) -> int:
    # Measure serialized UTF-8/ASCII JSON length with headroom above MAX_STATE_BYTES
    # so pre-eviction measurement never raises on an oversized transient list;
    # _LockedState._write still enforces maximum=MAX_STATE_BYTES strictly.
    return len(dumps(value, maximum=MAX_STATE_BYTES * 8))


def _fit_deferred_item(value: str, max_json_bytes: int) -> str:
    if _json_byte_length([value]) <= max_json_bytes:
        return value
    body, _ = _split_truncation_marker(value)
    if _json_byte_length([_format_truncation_marker(0)]) > max_json_bytes:
        # Artificially tiny byte budget: fall back to bare head without marker.
        low = 0
        high = len(body)
        while low < high:
            mid = (low + high + 1) // 2
            if _json_byte_length([body[:mid]]) <= max_json_bytes:
                low = mid
            else:
                high = mid - 1
        return body[:low]
    low = 0
    high = len(body)
    while low < high:
        mid = (low + high + 1) // 2
        candidate = f"{body[:mid]}{_format_truncation_marker(mid)}"
        if _json_byte_length([candidate]) <= max_json_bytes:
            low = mid
        else:
            high = mid - 1
    return f"{body[:low]}{_format_truncation_marker(low)}"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _prompt_matches(expected_digest: str, native_prompt: str) -> bool:
    if _digest(native_prompt) == expected_digest:
        return True
    prefix, separator, prompt = native_prompt.partition("\n\n")
    return bool(
        separator
        and prefix.startswith("<git-context")
        and prefix.endswith(">")
        and _digest(prompt) == expected_digest
    )
