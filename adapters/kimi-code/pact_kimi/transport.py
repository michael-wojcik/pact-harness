from __future__ import annotations

import errno
import fcntl
import os
import signal
import socket
import stat
import time
from pathlib import Path
from typing import Any, Mapping

from .config import HostConfig, scrubbed_env
from .jsonutil import (
    JsonError,
    boolean,
    dumps,
    exact_keys,
    loads,
    object_value,
    string,
)


class TransportError(ValueError):
    pass


_CORE_FIELDS = {
    "deny": ({"reason"}, {"rule", "info"}),
    "ask": (set(), {"reason"}),
    "cancel": (set(), set()),
    "allow": (set(), set()),
    "inject": ({"text", "target", "source"}, {"gate"}),
    "notify": ({"text", "level"}, {"gate"}),
    "block": ({"reason"}, {"gate"}),
    "compact_instructions": ({"text"}, set()),
    "silent": (set(), set()),
    "hook_error": ({"hook", "stage", "message"}, {"fatal"}),
}


class WorkerClient:
    def __init__(self, config: HostConfig):
        self.config = config

    def health(self) -> dict[str, Any]:
        deadline = time.monotonic() + self.config.timeout_s
        self.ensure_started(deadline)
        response = self._roundtrip({"type": "ping"}, deadline=deadline)
        if response.get("type") != "ping" or response.get("status") != "ok":
            raise TransportError("warm worker health response is not ok")
        return response

    def evaluate(self, event: Mapping[str, Any], *, deadline: float | None = None) -> dict[str, Any]:
        if deadline is None:
            deadline = time.monotonic() + self.config.timeout_s
        self.ensure_started(deadline)
        request = {
            "type": "evaluate",
            "adapter": "kimi-code",
            "event": dict(event),
            "state_root": str(self.config.state_root),
            "timeout_s": self.config.timeout_s,
        }
        response = self._roundtrip(request, deadline=deadline)
        validated = validate_evaluation_response(response)
        _validate_applicability(validated, str(event["kind"]))
        return validated

    def ensure_started(self, deadline: float) -> None:
        if self.config.socket_path.exists():
            try:
                health = self.health_without_start(deadline)
                if health.get("status") == "ok":
                    return
                if health.get("status") != "stale-tree":
                    raise TransportError("warm worker ping returned an unhealthy response")
            except TransportError as exc:
                if not _is_connection_refused(exc):
                    raise
        with _StartupLock(self.config, deadline):
            if self.config.socket_path.exists():
                try:
                    health = self.health_without_start(deadline)
                    if health.get("status") == "ok":
                        return
                except TransportError as exc:
                    if not _is_connection_refused(exc):
                        raise
            self._start_worker(deadline)

    def health_without_start(self, deadline: float) -> dict[str, Any]:
        return self._roundtrip({"type": "ping"}, deadline=deadline)

    def _start_worker(self, deadline: float) -> None:
        parent_fd = _secure_parent(self.config.state_root, self.config.socket_path.parent)
        try:
            os.unlink(self.config.socket_path.name, dir_fd=parent_fd)
        except FileNotFoundError:
            pass
        finally:
            os.close(parent_fd)
        env = scrubbed_env()
        env.update(
            {
                "PACT_HOME": str(self.config.state_root),
                "CLAUDE_CONFIG_DIR": str(self.config.state_root),
                "PACT_PLUGIN_ROOT": str(self.config.plugin_root),
            }
        )
        arguments = [
            self.config.python,
            "-P",
            "-S",
            "-m",
            "pact_harness",
            "serve",
            "--socket",
            str(self.config.socket_path),
            "--plugin-root",
            str(self.config.plugin_root),
        ]
        pid = os.posix_spawnp(
            self.config.python,
            arguments,
            env,
            file_actions=[
                (os.POSIX_SPAWN_OPEN, 0, os.devnull, os.O_RDONLY, 0),
                (os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0),
                (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0),
            ],
            setsid=True,
        )
        startup_deadline = min(deadline, time.monotonic() + self.config.start_timeout_s)
        try:
            while time.monotonic() < startup_deadline:
                if _process_exited(pid):
                    raise TransportError("warm worker exited during startup")
                if self.config.socket_path.exists():
                    try:
                        response = self.health_without_start(startup_deadline)
                        if response.get("status") == "ok":
                            return
                        if response.get("status") != "stale-tree":
                            raise TransportError("warm worker startup ping failed")
                    except TransportError:
                        pass
                time.sleep(min(0.05, max(0.001, startup_deadline - time.monotonic())))
            raise TransportError("warm worker deadline exceeded during startup")
        except Exception:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            _wait_for_exit(pid, 0.1)
            raise

    def _validate_socket(self) -> None:
        parent_fd = _secure_parent(self.config.state_root, self.config.socket_path.parent)
        try:
            info = os.stat(
                self.config.socket_path.name,
                dir_fd=parent_fd,
                follow_symlinks=False,
            )
        finally:
            os.close(parent_fd)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
            raise TransportError("warm worker socket is not a user-owned Unix socket")
        if info.st_mode & 0o077:
            raise TransportError("warm worker socket permissions are unsafe")

    def _roundtrip(self, payload: Mapping[str, Any], *, deadline: float) -> dict[str, Any]:
        data = dumps(payload, maximum=self.config.max_input_bytes) + b"\n"
        self._validate_socket()
        _remaining(deadline)
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(_remaining(deadline))
                client.connect(str(self.config.socket_path))
                client.settimeout(_remaining(deadline))
                client.sendall(data)
                _remaining(deadline)
                chunks: list[bytes] = []
                size = 0
                while True:
                    client.settimeout(_remaining(deadline))
                    chunk = client.recv(65536)
                    _remaining(deadline)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > self.config.max_response_bytes:
                        raise TransportError("warm worker response exceeds its byte bound")
                raw = b"".join(chunks)
        except (OSError, TimeoutError) as exc:
            raise TransportError(f"warm worker transport failed: {exc}") from exc
        if raw.count(b"\n") != 1 or not raw.endswith(b"\n"):
            raise TransportError("warm worker response must be exactly one JSON line")
        try:
            response = object_value(
                loads(raw[:-1], maximum=self.config.max_response_bytes),
                "warm worker response",
            )
        except JsonError as exc:
            raise TransportError(f"warm worker response is not strict JSON: {exc}") from exc
        return response


class _StartupLock:
    def __init__(self, config: HostConfig, deadline: float):
        self.config = config
        self.deadline = deadline
        self.fd: int | None = None

    def __enter__(self) -> None:
        parent_fd = _secure_parent(self.config.state_root, self.config.socket_path.parent)
        try:
            self.fd = os.open(
                "kimi-code-worker.start.lock",
                os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent_fd,
            )
            info = os.fstat(self.fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise TransportError("worker startup lock is unsafe")
            while True:
                try:
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(min(0.05, _remaining(self.deadline)))
            _remaining(self.deadline)
        except Exception:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
            raise
        finally:
            os.close(parent_fd)

    def __exit__(self, *args: Any) -> None:
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TransportError("warm worker deadline exceeded")
    return remaining


def _process_exited(pid: int) -> bool:
    try:
        finished, _ = os.waitpid(pid, os.WNOHANG)
        return finished == pid
    except ChildProcessError:
        return True


def _wait_for_exit(pid: int, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _process_exited(pid):
            return True
        time.sleep(0.02)
    return False


def _secure_parent(state_root: Path, parent: Path) -> int:
    try:
        relative = parent.relative_to(state_root)
    except ValueError as exc:
        raise TransportError("worker socket parent escapes PACT_HOME") from exc
    if ".." in relative.parts:
        raise TransportError("worker socket parent contains a parent component")
    try:
        parent.resolve(strict=False).relative_to(state_root.resolve(strict=False))
    except ValueError as exc:
        raise TransportError("worker socket parent canonically escapes PACT_HOME") from exc
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = state_root.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
        raise TransportError("PACT_HOME must be a real directory")
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise TransportError("PACT_HOME ownership or permissions are unsafe")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(state_root, flags)
    try:
        for part in relative.parts:
            try:
                os.mkdir(part, 0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, flags, dir_fd=fd)
            child_info = os.fstat(child)
            if not stat.S_ISDIR(child_info.st_mode) or child_info.st_uid != os.geteuid():
                raise TransportError("worker socket directory is unsafe")
            if child_info.st_mode & 0o077:
                raise TransportError("worker socket directory permissions are unsafe")
            os.close(fd)
            fd = child
        return fd
    except Exception:
        os.close(fd)
        raise


def _is_connection_refused(error: TransportError) -> bool:
    return f"Errno {errno.ECONNREFUSED}" in str(error) or "Connection refused" in str(error)


def validate_evaluation_response(value: Mapping[str, Any]) -> dict[str, Any]:
    response = dict(value)
    status = response.get("status")
    if status == "error" or status == "stale-tree":
        exact_keys(
            response,
            "worker error",
            required={"type", "status"},
            optional={"error", "code", "started_digest", "current_digest", "pin", "current_pin", "reason"},
        )
        code = string(response["code"], "worker error code") if "code" in response else None
        reason = string(response.get("error") or response.get("reason") or status, "worker error")[:1000]
        if code is not None:
            raise TransportError(f"warm worker evaluation failed ({code[:100]}): {reason}")
        raise TransportError(f"warm worker evaluation failed: {reason}")
    exact_keys(
        response,
        "worker response",
        required={"type", "status", "envelope"},
        optional={"host", "protocol"},
    )
    if response["type"] != "evaluate" or status != "ok":
        raise TransportError("warm worker response has an invalid type or status")
    if "protocol" in response:
        _validate_protocol(object_value(response["protocol"], "worker protocol"))
    envelope = object_value(response["envelope"], "envelope")
    exact_keys(envelope, "envelope", required={"v", "directives", "meta"})
    if envelope["v"] != 1 or not isinstance(envelope["directives"], list):
        raise TransportError("worker envelope version or directives are invalid")
    _validate_meta(object_value(envelope["meta"], "envelope.meta"))
    for index, directive in enumerate(envelope["directives"]):
        _validate_core_directive(object_value(directive, f"directive[{index}]"), index)
    host = response.get("host", {"directives": []})
    host = object_value(host, "host")
    exact_keys(host, "host", required={"directives"})
    if not isinstance(host["directives"], list):
        raise TransportError("host.directives must be an array")
    for index, directive in enumerate(host["directives"]):
        _validate_host_directive(object_value(directive, f"host.directive[{index}]"), index)
    return response


def _validate_applicability(response: Mapping[str, Any], event_kind: str) -> None:
    if response["envelope"]["meta"]["event"] != event_kind:
        raise TransportError("worker envelope event does not match the request")
    for directive in response.get("host", {}).get("directives", []):
        if directive["kind"] == "update_input" and event_kind not in {"tool.pre", "agent.spawn.pre"}:
            raise TransportError("update_input is only valid for Kimi PreToolUse")
        if directive["kind"] == "update_tool_output" and event_kind != "tool.post":
            raise TransportError("update_tool_output is only valid for Kimi PostToolUse")


def _validate_protocol(protocol: dict[str, Any]) -> None:
    exact_keys(
        protocol,
        "worker protocol",
        required={"envelopeVersions", "directives"},
    )
    versions = protocol["envelopeVersions"]
    if (
        not isinstance(versions, list)
        or not versions
        or any(not isinstance(version, int) or isinstance(version, bool) or version < 1 for version in versions)
    ):
        raise TransportError("worker protocol envelopeVersions must be a non-empty list of positive integers")
    directives = protocol["directives"]
    if not isinstance(directives, list):
        raise TransportError("worker protocol directives must be an array")
    for index, directive in enumerate(directives):
        string(directive, f"worker protocol directives[{index}]")


def _validate_meta(meta: dict[str, Any]) -> None:
    exact_keys(
        meta,
        "envelope.meta",
        required={"hook", "event", "adapter", "tier"},
        optional={"exit", "elapsed_ms", "raw_stdout_bytes", "gate_skips"},
    )
    for key in ("hook", "event", "adapter"):
        string(meta[key], f"meta.{key}", allow_empty=True)
    string(meta["tier"], "meta.tier")
    if meta["tier"] not in {"T0", "T1", "T2", "T3"}:
        raise TransportError("meta.tier is invalid")
    if meta["adapter"] != "kimi-code":
        raise TransportError("worker envelope adapter does not match kimi-code")
    for key in ("elapsed_ms", "raw_stdout_bytes"):
        if key in meta and (not isinstance(meta[key], int) or isinstance(meta[key], bool) or meta[key] < 0):
            raise TransportError(f"meta.{key} is invalid")
    if "exit" in meta and (not isinstance(meta["exit"], int) or isinstance(meta["exit"], bool)):
        raise TransportError("meta.exit is invalid")
    if "gate_skips" in meta:
        if not isinstance(meta["gate_skips"], list):
            raise TransportError("meta.gate_skips must be an array")
        for skip in meta["gate_skips"]:
            skip = object_value(skip, "gate skip")
            exact_keys(skip, "gate skip", required={"gate", "reason"})
            string(skip["gate"], "gate skip gate")
            string(skip["reason"], "gate skip reason")


def _validate_core_directive(directive: dict[str, Any], index: int) -> None:
    kind = string(directive.get("kind"), f"directive[{index}].kind")
    if kind not in _CORE_FIELDS:
        raise TransportError(f"unknown core directive kind: {kind}")
    required, optional = _CORE_FIELDS[kind]
    exact_keys(directive, f"directive[{index}]", required={"kind", *required}, optional=optional)
    for key in required | optional:
        if key not in directive:
            continue
        if key == "info":
            object_value(directive[key], f"directive[{index}].info")
        elif key == "fatal":
            boolean(directive[key], f"directive[{index}].fatal")
        else:
            string(directive[key], f"directive[{index}].{key}", allow_empty=key == "reason")
    if kind == "inject" and directive["target"] not in {"step", "turn", "user"}:
        raise TransportError("inject.target is invalid")
    if kind == "notify" and directive["level"] not in {"info", "warning"}:
        raise TransportError("notify.level is invalid")
    if kind == "hook_error" and directive["stage"] not in {"launch", "exit", "decode"}:
        raise TransportError("hook_error.stage is invalid")


def _validate_host_directive(directive: dict[str, Any], index: int) -> None:
    kind = string(directive.get("kind"), f"host.directive[{index}].kind")
    if kind == "update_input":
        exact_keys(directive, f"host.directive[{index}]", required={"kind", "input"})
        object_value(directive["input"], f"host.directive[{index}].input")
    elif kind == "update_tool_output":
        exact_keys(directive, f"host.directive[{index}]", required={"kind", "output"})
        output = directive["output"]
        if not isinstance(output, (str, list)):
            raise TransportError("updated tool output must be a string or content-part array")
        if isinstance(output, list):
            for part in output:
                part = object_value(part, "updated tool output content part")
                exact_keys(part, "updated tool output content part", required={"type", "text"})
                if part["type"] != "text":
                    raise TransportError("updated tool output supports text content parts")
                string(part["text"], "updated tool output text", allow_empty=True)
    else:
        raise TransportError(f"unknown host directive kind: {kind}")
