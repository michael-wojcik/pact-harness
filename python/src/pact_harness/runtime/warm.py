"""The warm transport: import once, fork per hook.

A cold process pays an interpreter start plus an import of the shared tree on
every call. For the five hooks on a PreToolUse Edit when this was measured
(six since the v4.9.4 absorb added `acceptance_stall_launcher`), that is 4.1 to
4.8 seconds, which is not a latency a person will tolerate before their file edit
runs.

The warm worker pays the import once (0.8 to 0.9 seconds for 55 shared
modules), then forks a child per hook. A fork inherits the imported modules, so
the child is isolated exactly as a fresh process is -- same stdin, same exit
code, same stderr -- and the work it does is the hook body plus its own
imports, which are already resident. Measured: 261 ms for the same five hooks
(the sixth post-absorb hook was not part of that measurement).

Two fork hazards were measured rather than assumed, and both are handled here:

- The child must flush stdout and stderr before os._exit. os._exit skips
  interpreter shutdown, so a buffered decision is otherwise discarded and the
  hook looks silent.
- The parent must flush before forking. Anything buffered in the parent's
  streams at fork time is inherited by the child and flushed into the child's
  captured output, corrupting the decision.

The worker is serial. At 35 to 90 ms per fork, serial is fast enough that
concurrency would add failure modes for no felt benefit, and a caller that
wants parallel groups still gets them: its threads queue on the socket.
"""

from __future__ import annotations

import base64
import errno
import json
import math
import os
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import runpy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..errors import PactHarnessError
from ..paths import expand_tilde_path_strict, is_cwd_or_home, resolve_safe_home
from .launch import HookResult
import signal

from .transport import warm_supported
from .worker_identity import (
    TreeUnstableError,
    identity_payload,
    pin_identity,
    remove_identity_record,
    tree_digest,
    tree_stamp,
    write_identity_record,
)

#: Frame cap, mirroring the decoder's document bound.
MAX_FRAME_BYTES = 8 * 1024 * 1024

#: How long a client waits for a worker to accept before giving up.
WORKER_START_TIMEOUT_S = 15.0

#: How long a client waits for one hook response beyond the hook's own timeout.
RESPONSE_GRACE_S = 5.0

#: Maximum per-client socket I/O window (request read or response write) in
#: ``serve()``. Scaled down when ``idle_timeout_s`` is shorter so a stalled or
#: slowloris client cannot starve queued callers or block idle shutdown.
DEFAULT_CLIENT_IO_TIMEOUT_S = 5.0

#: Bounded shutdown backlog-drain limits in ``serve()`` (R56-C-B1 / R57-C-B1): after
#: unlinking the socket path, drain already-queued pre-dispatch connections with
#: an ABI-compatible ``stale-tree`` frame before closing.
DRAIN_BUDGET_S = 1.0
DRAIN_MAX_CONNECTIONS = 64

#: Strict allowlist of per-request hook policy environment variables that a warm
#: worker client may forward on ``evaluate`` calls (R5-B1). Never includes
#: execution/search-path/state-root/credential variables (PYTHONPATH, LD_PRELOAD,
#: PYTHONSTARTUP, PATH, HOME, PACT_HOME, CLAUDE_CONFIG_DIR, secrets, etc.).
WARM_PER_REQUEST_ENV_KEYS: frozenset[str] = frozenset(
    {
        "PACT_WORKTREE_PATH",
        "PACT_PR_GREEDY_FIX",
        "PACT_AUTONOMOUS_SCOPE_DETECTION",
        "PACT_DISPATCH_INLINE_MISSION_MODE",
        "PACT_DISPATCH_VARIETY_MODE",
        "GIT_CEILING_DIRECTORIES",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    }
)


class WarmTransportError(PactHarnessError):
    """The worker could not be reached, started, or trusted."""


def _b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64decode(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def warm_import(hooks_dir: Path) -> int:
    """Import the shared tree once, returning how many modules loaded."""
    import importlib
    import pkgutil

    hooks_text = str(hooks_dir)
    if hooks_text not in sys.path:
        sys.path.insert(0, hooks_text)
    import shared  # noqa: PLC0415 -- deliberately after sys.path is prepared

    loaded = 0
    for module in pkgutil.iter_modules(shared.__path__):
        try:
            importlib.import_module("shared." + module.name)
            loaded += 1
        except BaseException:  # noqa: BLE001 -- one broken module must not stop the rest
            continue
    return loaded


def run_forked(
    script: Path,
    stdin: bytes,
    *,
    env: Mapping[str, str],
    cwd: str | None = None,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    """Run one script in a forked child of the current process.

    Exposed so the fork mechanics can be tested without a socket, and so the
    timeout path can be exercised against a script of the test's choosing.
    """
    if not warm_supported():
        raise WarmTransportError("the warm transport requires os.fork")

    pipes: list[int] = []
    try:
        in_r, in_w = os.pipe()
        pipes.extend((in_r, in_w))
        out_r, out_w = os.pipe()
        pipes.extend((out_r, out_w))
        err_r, err_w = os.pipe()
        pipes.extend((err_r, err_w))
        launch_r, launch_w = os.pipe()
        pipes.extend((launch_r, launch_w))
        os.set_inheritable(launch_r, False)
        os.set_inheritable(launch_w, False)
        started = time.monotonic()

        sys.stdout.flush()
        sys.stderr.flush()
        _debug(f"hook begin {script.name} timeout={timeout_s}")
        pid = os.fork()
    except BaseException:
        for fd in pipes:
            try:
                os.close(fd)
            except OSError:
                pass
        raise

    if pid == 0:  # pragma: no cover -- child process
        code = 1
        launch_w_open = True
        try:
            os.close(in_w)
            os.close(out_r)
            os.close(err_r)
            os.close(launch_r)
            try:
                os.dup2(in_r, 0)
                os.dup2(out_w, 1)
                os.dup2(err_w, 2)
                os.close(in_r)
                os.close(out_w)
                os.close(err_w)
                os.environ.clear()
                os.environ.update(env)
                if cwd:
                    os.chdir(cwd)
                # Rebind the Python-level streams to the descriptors this child just
                # received. Inheriting the parent's stream objects is wrong whenever
                # the parent replaced them -- a test harness, an embedder, a host
                # that wraps stdout for logging -- because then a hook's print goes
                # into that object instead of the pipe, and the decision is lost
                # while the exit code still says the hook ran.
                sys.stdin = os.fdopen(0, "r", closefd=False)
                sys.stdout = os.fdopen(1, "w", closefd=False)
                sys.stderr = os.fdopen(2, "w", closefd=False)
            except (OSError, ValueError) as exc:
                payload = (str(exc).strip() or "hook launch failed").encode(
                    "utf-8", errors="replace"
                )[:4096]
                try:
                    sent = 0
                    while sent < len(payload):
                        written = os.write(launch_w, payload[sent:])
                        if written <= 0:
                            break
                        sent += written
                except OSError:
                    pass
                try:
                    os.close(launch_w)
                except OSError:
                    pass
                launch_w_open = False
                os._exit(1)
            # Close the launch-error channel unconditionally before running the hook
            # so the parent sees immediate EOF and no grandchild can inherit it.
            try:
                os.close(launch_w)
            except OSError:
                pass
            launch_w_open = False
            try:
                runpy.run_path(str(script), run_name="__main__")
                code = 0
            except SystemExit as exc:
                value = exc.code
                code = 0 if value is None else (int(value) if isinstance(value, int) else 1)
            except BaseException:
                traceback.print_exc()
                code = 1
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except BaseException:
                pass
        finally:
            if launch_w_open:
                try:
                    os.close(launch_w)
                except OSError:
                    pass
            os._exit(code)

    os.close(in_r)
    os.close(out_w)
    os.close(err_w)
    os.close(launch_w)

    try:
        os.write(in_w, stdin)
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            os.close(in_w)
        except OSError:
            pass

    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    launch_chunks: list[bytes] = []
    launch_bytes = 0
    max_launch_error_bytes = 4096
    open_fds = {out_r, err_r, launch_r}
    deadline = None if timeout_s is None else started + timeout_s
    timed_out = False
    try:
        while open_fds:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                timed_out = True
                break
            ready, _, _ = select.select(list(open_fds), [], [], remaining)
            if not ready:
                timed_out = True
                break
            for fd in ready:
                chunk = os.read(fd, 65536)
                if chunk:
                    if fd == out_r:
                        out_chunks.append(chunk)
                    elif fd == err_r:
                        err_chunks.append(chunk)
                    elif launch_bytes < max_launch_error_bytes:
                        piece = chunk[: max_launch_error_bytes - launch_bytes]
                        launch_chunks.append(piece)
                        launch_bytes += len(piece)
                else:
                    open_fds.discard(fd)

        if timed_out:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    finally:
        for fd in (out_r, err_r, launch_r):
            try:
                os.close(fd)
            except OSError:
                pass

    _, status = os.waitpid(pid, 0)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    _debug(f"hook end {script.name} timed_out={timed_out} ms={elapsed_ms}")
    launch_raw = b"".join(launch_chunks)
    if launch_raw:
        launch_error = launch_raw.decode("utf-8", errors="replace").strip() or "hook launch failed"
        return {
            "exit": None,
            "stdout": b"",
            "stderr": b"",
            "duration_ms": elapsed_ms,
            "timed_out": False,
            "launch_error": launch_error,
        }
    exit_code = None if timed_out else os.waitstatus_to_exitcode(status)
    return {
        "exit": exit_code,
        "stdout": b"".join(out_chunks),
        "stderr": b"".join(err_chunks),
        "duration_ms": elapsed_ms,
        "timed_out": timed_out,
        "launch_error": None,
    }


@dataclass(frozen=True, slots=True)
class ForkTransport:
    """A transport that forks from the current process.

    This is what the worker uses to evaluate an event: the hooks run as forked
    children of the warm worker, so they keep process isolation and inherit the
    imported modules. It is not useful outside a process that has already paid
    the warm import, which is exactly the worker.
    """

    name: str = "fork"
    # Forking from a worker thread can deadlock the child on a lock held at the
    # moment of the fork, so this transport never runs a group concurrently.
    supports_parallel: bool = False

    def run(
        self,
        registration_script: Path,
        stdin: bytes,
        *,
        env: Mapping[str, str],
        python: str,
        timeout_s: float | None = None,
        cwd: str | None = None,
    ) -> HookResult:
        result = run_forked(
            registration_script, stdin, env=env, cwd=cwd, timeout_s=timeout_s
        )
        return HookResult(
            hook=registration_script.stem,
            script=registration_script,
            exit=result["exit"],
            stdout=result["stdout"],
            stderr=result["stderr"],
            duration_ms=int(result["duration_ms"]),
            timed_out=bool(result["timed_out"]),
            launch_error=result.get("launch_error"),
        )


def _normalize_evaluate_timeout(raw: Any) -> float:
    """Validate and clamp an evaluate timeout_s to ``(0, DEFAULT_EVALUATE_TIMEOUT_S]`` (R39-S1/R40-N1)."""
    if raw is None:
        return DEFAULT_EVALUATE_TIMEOUT_S
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("timeout_s must be a positive finite number")
    if isinstance(raw, int):
        if raw <= 0:
            raise ValueError("timeout_s must be a positive finite number")
        if raw >= DEFAULT_EVALUATE_TIMEOUT_S:
            return DEFAULT_EVALUATE_TIMEOUT_S
        return float(raw)
    if not math.isfinite(raw) or raw <= 0:
        raise ValueError("timeout_s must be a positive finite number")
    return min(raw, DEFAULT_EVALUATE_TIMEOUT_S)


@dataclass(frozen=True, slots=True)
class WarmTransport:
    """A client of one warm worker."""

    socket_path: Path
    name: str = "warm"
    supports_parallel: bool = False

    def _roundtrip(self, payload: Mapping[str, Any], timeout_s: float | None) -> dict[str, Any]:
        """Send one request and read one JSON response."""
        data = (json.dumps(payload) + "\n").encode("utf-8")
        if len(data) > MAX_FRAME_BYTES:
            raise WarmTransportError("request exceeds the warm transport frame cap")
        deadline = time.monotonic() + (timeout_s or 0) + RESPONSE_GRACE_S
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(max(deadline - time.monotonic(), 1.0))
            client.connect(str(self.socket_path))
            try:
                client.sendall(data)
            except (BrokenPipeError, ConnectionResetError):
                # R56-C-B1 / R57-C-B1 / R57-S1: if the worker already wrote a
                # pre-dispatch ``stale-tree`` exit frame before shutting down,
                # recover it rather than treating graceful exit as a hard crash.
                buffered = b""
                try:
                    client.settimeout(0.25)
                    while b"\n" not in buffered and len(buffered) < MAX_FRAME_BYTES:
                        chunk = client.recv(65536)
                        if not chunk:
                            break
                        buffered += chunk
                except OSError:
                    buffered = b""
                if buffered:
                    try:
                        recovered = json.loads(buffered.split(b"\n", 1)[0])
                    except (ValueError, UnicodeDecodeError, RecursionError):
                        recovered = None
                    if isinstance(recovered, dict) and recovered.get("status") == "stale-tree":
                        return recovered
                raise
            chunks: list[bytes] = []
            while True:
                chunk = client.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break
        response = json.loads(b"".join(chunks).split(b"\n", 1)[0])
        if not isinstance(response, dict):
            raise WarmTransportError("warm worker sent a non-object response")
        return response

    def evaluate(
        self,
        event: Mapping[str, Any],
        *,
        adapter: str = "dsh",
        state_root: str | None = None,
        timeout_s: float | None = None,
        env_overrides: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Evaluate one normalised event inside the worker."""
        effective_timeout: float | None = None
        if timeout_s is not None:
            try:
                effective_timeout = _normalize_evaluate_timeout(timeout_s)
            except ValueError as exc:
                return {"type": "evaluate", "status": "error", "error": str(exc)}
        request: dict[str, Any] = {
            "type": "evaluate",
            "adapter": adapter,
            "event": dict(event),
            "state_root": state_root,
        }
        if effective_timeout is not None:
            request["timeout_s"] = effective_timeout
        if env_overrides is not None:
            request["env"] = {
                key: value
                for key, value in env_overrides.items()
                if key in WARM_PER_REQUEST_ENV_KEYS and isinstance(value, str)
            }
        try:
            response = self._roundtrip(request, effective_timeout)
        except (
            OSError,
            socket.timeout,
            json.JSONDecodeError,
            RecursionError,
            WarmTransportError,
        ) as exc:
            return {"type": "evaluate", "status": "error", "error": f"warm worker unreachable: {exc}"}
        if response.get("status") == "stale-tree":
            # Both DSH and Kimi Code recognize "stale-tree" as the published
            # pre-dispatch respawn wire status (R57-C-B1). Distinguish graceful
            # shutdown exits via the reason prefix while marking pre_dispatch.
            reason = str(response.get("reason") or "")
            if reason.startswith("warm worker exiting"):
                return {
                    "type": "evaluate",
                    "status": "error",
                    "pre_dispatch": True,
                    "error": "warm worker exiting before dispatch; start a new worker",
                }
            return {
                "type": "evaluate",
                "status": "error",
                "pre_dispatch": True,
                "error": "warm worker outlived its plugin tree; start a new worker",
            }
        return response

    def run(
        self,
        registration_script: Path,
        stdin: bytes,
        *,
        env: Mapping[str, str],
        python: str,
        timeout_s: float | None = None,
        cwd: str | None = None,
    ) -> HookResult:
        request = {
            "script": str(registration_script),
            "stdin": _b64encode(stdin),
            "env": dict(env),
            "cwd": cwd,
            "timeout_s": timeout_s,
        }
        try:
            response = self._roundtrip(request, timeout_s)
        except WarmTransportError as exc:
            return HookResult(
                hook=registration_script.stem,
                script=registration_script,
                exit=None,
                stdout=b"",
                stderr=b"",
                duration_ms=0,
                launch_error=str(exc),
            )
        except (OSError, socket.timeout, json.JSONDecodeError, RecursionError) as exc:
            return HookResult(
                hook=registration_script.stem,
                script=registration_script,
                exit=None,
                stdout=b"",
                stderr=b"",
                duration_ms=0,
                launch_error=f"warm worker unreachable: {exc}",
            )
        if response.get("status") == "stale-tree":
            reason = str(response.get("reason") or "")
            launch_err = (
                "warm worker exiting before dispatch; start a new worker"
                if reason.startswith("warm worker exiting")
                else "warm worker outlived its plugin tree; start a new worker"
            )
            return HookResult(
                hook=registration_script.stem,
                script=registration_script,
                exit=None,
                stdout=b"",
                stderr=b"",
                duration_ms=0,
                launch_error=launch_err,
            )
        return HookResult(
            hook=registration_script.stem,
            script=registration_script,
            exit=response.get("exit"),
            stdout=_b64decode(response.get("stdout", "")),
            stderr=_b64decode(response.get("stderr", "")),
            duration_ms=int(response.get("duration_ms", 0)),
            timed_out=bool(response.get("timed_out", False)),
            launch_error=response.get("launch_error"),
        )


def _terminate_worker(signum: int, frame: Any) -> None:
    """Turn SIGTERM into an unwind so the worker's cleanup runs."""
    raise SystemExit(0)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, RuntimeError, ValueError):
        return False


_is_cwd_or_home = is_cwd_or_home


def _validate_or_prepare_socket_parent(
    socket_path: Path | str, *, create_and_unlink: bool
) -> None:
    """Validate (and optionally create/tighten/unlink) ``socket_path`` safely.

    Rejects raw ``.``/``..`` segments (before ``Path`` normalization), empty names,
    NUL bytes, trailing separators, direct symlink parents/targets, non-sockets,
    foreign-owned parents/sockets, sticky/setgid/setuid (``0o7000``) parents,
    pre-existing group/world-writable (``0o022``) dirs, and arbitrary
    pre-existing permissive directories (such as CWD or ``$HOME``) while
    allowing mount-level symlink ancestors (e.g., ``/home -> /var/home`` or
    ``/var/run``) and stripping inherited setgid bits on newly created dirs.
    """
    raw_socket_path = os.fspath(socket_path)
    if not isinstance(raw_socket_path, str):
        raise PermissionError(
            f"refusing relative dot segment or empty name in warm socket path: {socket_path!r}"
        )
    if (
        not raw_socket_path
        or "\x00" in raw_socket_path
        or raw_socket_path.endswith("/")
        or (os.altsep is not None and raw_socket_path.endswith(os.altsep))
    ):
        raise PermissionError(
            f"refusing relative dot segment or empty name in warm socket path: {raw_socket_path!r}"
        )
    raw_parts = (
        raw_socket_path.replace(os.altsep, "/").split("/")
        if os.altsep
        else raw_socket_path.split("/")
    )
    if any(seg in (".", "..") for seg in raw_parts):
        raise PermissionError(
            f"refusing relative dot segment or empty name in warm socket path: {raw_socket_path}"
        )
    socket_path_obj = Path(raw_socket_path)
    if (
        not socket_path_obj.name
        or socket_path_obj.name in (".", "..")
        or ".." in socket_path_obj.parts
    ):
        raise PermissionError(
            f"refusing relative dot segment or empty name in warm socket path: {socket_path_obj}"
        )
    socket_parent = socket_path_obj.parent
    if socket_parent.is_symlink():
        raise PermissionError(
            f"refusing symlinked warm socket parent directory: {socket_parent}"
        )

    created_parent = False
    if not create_and_unlink:
        if not os.path.lexists(str(socket_parent)):
            return
    else:
        try:
            os.mkdir(str(socket_parent), 0o700)
            created_parent = True
        except FileExistsError:
            created_parent = False
        except FileNotFoundError:
            socket_parent.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                os.mkdir(str(socket_parent), 0o700)
                created_parent = True
            except FileExistsError:
                created_parent = False
        if socket_parent.is_symlink():
            raise PermissionError(
                f"refusing symlinked warm socket parent directory: {socket_parent}"
            )

    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        parent_fd = os.open(str(socket_parent), open_flags)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise PermissionError(
                f"refusing symlinked or non-directory warm socket parent: {socket_parent}"
            ) from exc
        raise
    try:
        parent_st = os.fstat(parent_fd)
        if not stat.S_ISDIR(parent_st.st_mode):
            raise PermissionError(
                f"refusing non-directory warm socket parent: {socket_parent}"
            )
        if hasattr(os, "getuid") and parent_st.st_uid != os.getuid():
            raise PermissionError(
                f"refusing warm socket parent owned by uid {parent_st.st_uid}: {socket_parent}"
            )
        parent_mode = stat.S_IMODE(parent_st.st_mode)
        if not created_parent and (parent_mode & 0o7000) != 0:
            if parent_mode & stat.S_ISVTX:
                raise PermissionError(
                    f"refusing sticky warm socket parent directory mode {oct(parent_mode)}: {socket_parent}"
                )
            raise PermissionError(
                f"refusing warm socket parent directory with special mode bits {oct(parent_mode)}: {socket_parent}"
            )
        if created_parent and parent_mode != 0o700:
            os.fchmod(parent_fd, 0o700)
            parent_st = os.fstat(parent_fd)
            parent_mode = stat.S_IMODE(parent_st.st_mode)
            if parent_mode != 0o700:
                raise PermissionError(
                    f"unable to secure warm socket parent directory to 0700: {socket_parent}"
                )
        try:
            existing_st = os.stat(
                socket_path_obj.name, dir_fd=parent_fd, follow_symlinks=False
            )
        except FileNotFoundError:
            existing_st = None
        is_dedicated_pact_dir = (
            socket_parent.name == "pact-harness"
            and socket_parent != Path(".")
            and not _is_cwd_or_home(socket_parent)
        )
        if existing_st is not None:
            if stat.S_ISLNK(existing_st.st_mode):
                raise PermissionError(
                    f"refusing symlinked warm socket path: {socket_path_obj}"
                )
            if not stat.S_ISSOCK(existing_st.st_mode):
                raise PermissionError(
                    f"refusing non-socket path at warm socket destination: {socket_path_obj}"
                )
            if hasattr(os, "getuid") and existing_st.st_uid != os.getuid():
                raise PermissionError(
                    f"refusing warm socket owned by uid {existing_st.st_uid}: {socket_path_obj}"
                )
            if (parent_mode & 0o077) != 0:
                existing_mode = stat.S_IMODE(existing_st.st_mode)
                is_legacy_private_socket_upgrade = (
                    not created_parent
                    and is_dedicated_pact_dir
                    and (parent_mode & 0o7000) == 0
                    and (parent_mode & 0o022) == 0
                    and (existing_mode & 0o077) == 0
                )
                if not is_legacy_private_socket_upgrade:
                    raise PermissionError(
                        f"refusing existing warm socket in overly permissive parent mode {oct(parent_mode)}: {socket_parent}"
                    )
                if create_and_unlink:
                    os.fchmod(parent_fd, 0o700)
                    parent_st = os.fstat(parent_fd)
                    if stat.S_IMODE(parent_st.st_mode) != 0o700:
                        raise PermissionError(
                            f"unable to secure warm socket parent directory to 0700: {socket_parent}"
                        )
            if create_and_unlink:
                os.unlink(socket_path_obj.name, dir_fd=parent_fd)
        elif (parent_mode & 0o077) != 0:
            if not created_parent and (parent_mode & 0o022) != 0:
                raise PermissionError(
                    f"refusing overly permissive group/world-writable warm socket parent mode {oct(parent_mode)}: {socket_parent}"
                )
            if not (created_parent or is_dedicated_pact_dir):
                raise PermissionError(
                    f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_parent}"
                )
            if create_and_unlink:
                os.fchmod(parent_fd, 0o700)
                parent_st = os.fstat(parent_fd)
                if stat.S_IMODE(parent_st.st_mode) != 0o700:
                    raise PermissionError(
                        f"unable to secure warm socket parent directory to 0700: {socket_parent}"
                    )
    finally:
        os.close(parent_fd)


def _reply_pre_dispatch_exit(
    connection: socket.socket,
    *,
    data: bytes = b"",
    request: Any = None,
    exit_reason: str = "sigterm",
    timeout_s: float = 0.2,
    mask_sigterm: bool = True,
) -> None:
    """Send an ABI-compatible pre-dispatch ``stale-tree`` frame on an accepted socket (R58-C-S1).

    Called ONLY when ``SIGTERM`` interrupts a request strictly BEFORE ``_handle()``
    dispatches any hook. Masks re-entrant ``SIGTERM`` when requested (the outer
    ``serve()`` ``finally:`` unconditionally restores ``previous_term``), drains
    already-buffered client bytes non-blockingly to prevent ``ECONNRESET`` on close,
    and writes the published ``stale-tree`` frame with a bounded timeout.
    """
    if mask_sigterm:
        try:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        except (ValueError, OSError):
            pass
    buf = data
    eof_empty = False
    if not isinstance(request, dict) and b"\n" not in buf and len(buf) <= MAX_FRAME_BYTES:
        try:
            connection.setblocking(False)
            while b"\n" not in buf and len(buf) <= MAX_FRAME_BYTES:
                try:
                    chunk = connection.recv(65536)
                except InterruptedError:
                    continue
                except BlockingIOError:
                    break
                if not chunk:
                    if not buf:
                        eof_empty = True
                    break
                buf += chunk
        except OSError:
            pass
    if eof_empty:
        return
    req_type = "evaluate"
    if (
        isinstance(request, dict)
        and isinstance(request.get("type"), str)
        and request["type"].strip()
    ):
        req_type = request["type"].strip()
    elif buf:
        try:
            req_obj = json.loads(buf.split(b"\n", 1)[0])
            if (
                isinstance(req_obj, dict)
                and isinstance(req_obj.get("type"), str)
                and req_obj["type"].strip()
            ):
                req_type = req_obj["type"].strip()
        except (ValueError, UnicodeDecodeError, RecursionError):
            pass
    reply = {
        "type": req_type,
        "status": "stale-tree",
        "reason": f"warm worker exiting ({exit_reason}) before dispatch",
    }
    payload = (json.dumps(reply) + "\n").encode("utf-8")
    write_deadline = time.monotonic() + max(timeout_s, 0.01)
    try:
        with memoryview(payload) as view:
            sent = 0
            while sent < len(payload):
                rem = write_deadline - time.monotonic()
                if rem <= 0:
                    break
                connection.settimeout(rem)
                written = connection.send(view[sent:])
                if written <= 0:
                    break
                sent += written
    except (TimeoutError, socket.timeout, OSError):
        pass
    try:
        connection.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def _drain_backlog(
    server: socket.socket,
    *,
    exit_reason: str,
    started: Mapping[str, Any] | None = None,
    stale_response: Mapping[str, Any] | None = None,
    max_connections: int = DRAIN_MAX_CONNECTIONS,
    budget_s: float = DRAIN_BUDGET_S,
) -> int:
    """Drain queued listen-backlog connections with an explicit pre-dispatch exit frame (R56-C-B1).

    Called strictly AFTER unlinking ``socket_path`` so no new callers can enter
    this socket's backlog. Reads each queued client's request line first so the
    kernel receive buffer is consumed (preventing ``ECONNRESET`` on close) and
    replies with an ABI-compatible ``stale-tree`` frame without running any hook.
    """
    _ = started  # reserved for callers passing worker identity metadata
    try:
        server.setblocking(False)
    except OSError:
        return 0
    overall_deadline = time.monotonic() + max(budget_s, 0.0)
    drained = 0
    for _ in range(max_connections):
        remaining_total = overall_deadline - time.monotonic()
        if remaining_total <= 0:
            break
        conn: socket.socket | None = None
        while True:
            try:
                conn, _ = server.accept()
                break
            except InterruptedError:
                continue
            except (BlockingIOError, OSError):
                conn = None
                break
        if conn is None:
            break
        with conn:
            read_deadline = time.monotonic() + min(0.25, max(remaining_total, 0.01))
            data = b""
            eof_empty = False
            try:
                while b"\n" not in data:
                    rem = read_deadline - time.monotonic()
                    if rem <= 0:
                        break
                    conn.settimeout(rem)
                    chunk = conn.recv(65536)
                    if not chunk:
                        if not data:
                            eof_empty = True
                        break
                    data += chunk
                    if len(data) > MAX_FRAME_BYTES:
                        break
            except (TimeoutError, socket.timeout, OSError):
                pass
            if eof_empty:
                continue
            req_type = "evaluate"
            if data:
                try:
                    req_obj = json.loads(data.split(b"\n", 1)[0])
                    if (
                        isinstance(req_obj, dict)
                        and isinstance(req_obj.get("type"), str)
                        and req_obj["type"].strip()
                    ):
                        req_type = req_obj["type"].strip()
                except (ValueError, UnicodeDecodeError, RecursionError):
                    pass
            if exit_reason == "stale-tree" and isinstance(stale_response, Mapping):
                reply: dict[str, Any] = dict(stale_response)
                reply["type"] = req_type
            else:
                reply = {
                    "type": req_type,
                    "status": "stale-tree",
                    "reason": f"warm worker exiting ({exit_reason}) before dispatch",
                }
            payload = (json.dumps(reply) + "\n").encode("utf-8")
            write_rem = overall_deadline - time.monotonic()
            write_deadline = time.monotonic() + min(0.1, max(write_rem, 0.01))
            try:
                with memoryview(payload) as view:
                    sent = 0
                    while sent < len(payload):
                        rem = write_deadline - time.monotonic()
                        if rem <= 0:
                            break
                        conn.settimeout(rem)
                        written = conn.send(view[sent:])
                        if written <= 0:
                            break
                        sent += written
            except (TimeoutError, socket.timeout, OSError):
                pass
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            drained += 1
    return drained


def serve(
    socket_path: Path | str,
    plugin_root: Path,
    *,
    idle_timeout_s: float | None = None,
) -> None:
    """Run the warm worker until interrupted or idle for ``idle_timeout_s`` seconds."""
    if not warm_supported():
        raise WarmTransportError("the warm transport requires os.fork")
    idle_timeout_val: float | None = None
    if idle_timeout_s is not None:
        if isinstance(idle_timeout_s, bool) or not isinstance(idle_timeout_s, (int, float)):
            raise ValueError(
                f"idle_timeout_s must be a positive finite number or None, got {idle_timeout_s!r}"
            )
        try:
            idle_timeout_val = float(idle_timeout_s)
        except OverflowError as exc:
            raise ValueError(
                f"idle_timeout_s must be a positive finite number or None, got {idle_timeout_s!r}"
            ) from exc
        if not math.isfinite(idle_timeout_val) or idle_timeout_val <= 0:
            raise ValueError(
                f"idle_timeout_s must be a positive finite number or None, got {idle_timeout_s!r}"
            )

    hooks_dir = plugin_root / "hooks"
    if not hooks_dir.is_dir():
        raise WarmTransportError(f"plugin root has no hooks directory: {plugin_root}")
    # Validate socket_path/parent BEFORE the 55-module warm_import so invalid
    # destinations fail fast without importing hooks or mutating pre-existing dirs.
    _validate_or_prepare_socket_parent(socket_path, create_and_unlink=False)
    # Capture the tree BEFORE the import and re-check after: an identity taken
    # only afterwards could describe a tree whose first half was already
    # imported. A move during the import means this process is mixed, so it
    # refuses to serve and the client starts a worker on the settled tree.
    try:
        before = tree_stamp(plugin_root)
        warm_import(hooks_dir)
        started = identity_payload(plugin_root)
        if tree_stamp(plugin_root) != before:
            raise WarmTransportError(
                "plugin tree changed while the warm worker imported it; restart the worker"
            )
    except TreeUnstableError as exc:
        raise WarmTransportError(f"plugin tree is not readable as one observation: {exc}") from exc

    # Re-validate via O_NOFOLLOW right before bind() (zero TOCTOU across warm_import).
    _validate_or_prepare_socket_parent(socket_path, create_and_unlink=True)
    socket_path = Path(socket_path)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bound = False
    listening = False
    bound_stat: os.stat_result | None = None
    previous_term = None
    exit_reason = "shutdown"
    stale_response: dict[str, Any] | None = None
    try:
        # Create the socket inode atomically at 0600 (umask 0177) so concurrent
        # _validate_warm_socket() calls never observe a transient 0755 window.
        old_umask = os.umask(0o177)
        try:
            server.bind(str(socket_path))
            bound = True
        finally:
            os.umask(old_umask)
        bound_stat = os.lstat(str(socket_path))
        os.chmod(socket_path, 0o600)
        server.listen(16)
        listening = True
        if idle_timeout_val is not None:
            server.settimeout(idle_timeout_val)
        client_timeout_s = DEFAULT_CLIENT_IO_TIMEOUT_S
        if idle_timeout_val is not None:
            client_timeout_s = min(
                DEFAULT_CLIENT_IO_TIMEOUT_S,
                max(0.05, idle_timeout_val * 0.5),
            )
        # SIGTERM must run the cleanup: an unhandled signal skips finally blocks and
        # would leave the identity record (and the socket) behind, which the doctor
        # would then read as a live worker. Raising SystemExit unwinds the finally.
        try:
            previous_term = signal.signal(signal.SIGTERM, _terminate_worker)
        except (ValueError, OSError):
            previous_term = None
        # Carry the validated post-import identity into the record: the stamp
        # was taken before the import and re-checked after it, so this payload
        # describes the tree the worker actually imported. Reusing it (instead
        # of a second read) also keeps a failure inside the cleanup below.
        try:
            write_identity_record(socket_path, plugin_root, identity=started)
        except TreeUnstableError as exc:
            raise WarmTransportError(
                f"identity record could not be written: {exc}"
            ) from exc
        try:
            while True:
                data = b""
                request: Any = None
                timed_out_or_disconnected = False
                parse_error: BaseException | None = None
                try:
                    connection, _ = server.accept()
                except InterruptedError:
                    continue
                except (TimeoutError, socket.timeout):
                    exit_reason = "idle-timeout"
                    break
                with connection:
                    try:
                        read_deadline = time.monotonic() + client_timeout_s
                        try:
                            while b"\n" not in data:
                                remaining = read_deadline - time.monotonic()
                                if remaining <= 0:
                                    timed_out_or_disconnected = True
                                    break
                                connection.settimeout(remaining)
                                chunk = connection.recv(65536)
                                if not chunk:
                                    if not data:
                                        timed_out_or_disconnected = True
                                    break
                                data += chunk
                                if len(data) > MAX_FRAME_BYTES:
                                    break
                        except (TimeoutError, socket.timeout, OSError):
                            timed_out_or_disconnected = True
                        if timed_out_or_disconnected:
                            continue
                        try:
                            request = json.loads(data.split(b"\n", 1)[0])
                        except SystemExit:
                            raise
                        except BaseException as exc:  # noqa: BLE001 -- a bad request must not kill the worker
                            parse_error = exc
                    except SystemExit:
                        if not timed_out_or_disconnected:
                            _reply_pre_dispatch_exit(
                                connection,
                                data=data,
                                request=request,
                                exit_reason="sigterm",
                                mask_sigterm=previous_term is not None,
                            )
                        raise
                    if parse_error is not None:
                        response = {
                            "exit": None,
                            "stdout": "",
                            "stderr": "",
                            "duration_ms": 0,
                            "timed_out": False,
                            "launch_error": f"warm worker rejected the request: {type(parse_error).__name__}: {parse_error}",
                        }
                    else:
                        try:
                            response = _handle(request, plugin_root, started)
                        except SystemExit:
                            # SIGTERM delivers SystemExit; swallowing it as a request
                            # error would keep the worker (and its record/socket) alive.
                            # Strictly post-dispatch: never emit pre-dispatch stale-tree.
                            raise
                        except BaseException as exc:  # noqa: BLE001 -- a bad request must not kill the worker
                            response = {
                                "exit": None,
                                "stdout": "",
                                "stderr": "",
                                "duration_ms": 0,
                                "timed_out": False,
                                "launch_error": f"warm worker rejected the request: {type(exc).__name__}: {exc}",
                            }
                    payload = (json.dumps(response) + "\n").encode("utf-8")
                    write_deadline = time.monotonic() + client_timeout_s
                    try:
                        with memoryview(payload) as view:
                            sent = 0
                            while sent < len(payload):
                                remaining = write_deadline - time.monotonic()
                                if remaining <= 0:
                                    break
                                connection.settimeout(remaining)
                                written = connection.send(view[sent:])
                                if written <= 0:
                                    break
                                sent += written
                    except (TimeoutError, socket.timeout, OSError):
                        pass
                    if response.get("status") == "stale-tree":
                        # The tree changed under us; the imports and the cached
                        # registry are stale, so stop serving and let the client
                        # start a worker on the new tree.
                        exit_reason = "stale-tree"
                        stale_response = dict(response)
                        break
        except SystemExit:
            exit_reason = "sigterm"
            raise
    finally:
        # Ignore re-entrant SIGTERM during shutdown so unlink + backlog drain +
        # close always run to completion before restoring the previous handler.
        if previous_term is not None:
            try:
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
            except (ValueError, OSError):
                pass
        try:
            # Unlink socket_path FIRST (before removing the identity record and
            # before draining the backlog) so no new caller can enqueue on this
            # worker or observe a socket without its identity record, and a
            # replacement worker's record is protected by expected_pid + inode.
            if bound:
                try:
                    cur_stat = os.lstat(str(socket_path))
                except OSError:
                    cur_stat = None
                if cur_stat is not None and (
                    (
                        bound_stat is not None
                        and (cur_stat.st_dev, cur_stat.st_ino)
                        == (bound_stat.st_dev, bound_stat.st_ino)
                    )
                    or (
                        bound_stat is None
                        and stat.S_ISSOCK(cur_stat.st_mode)
                        and (not hasattr(os, "getuid") or cur_stat.st_uid == os.getuid())
                    )
                ):
                    try:
                        socket_path.unlink()
                    except OSError:
                        pass
            remove_identity_record(socket_path, expected_pid=os.getpid())
            try:
                if listening:
                    _drain_backlog(
                        server,
                        exit_reason=exit_reason,
                        started=started,
                        stale_response=stale_response,
                    )
            finally:
                server.close()
        finally:
            if previous_term is not None:
                try:
                    signal.signal(signal.SIGTERM, previous_term)
                except (ValueError, OSError):
                    pass


def _handle(
    request: Mapping[str, Any],
    plugin_root: Path,
    started: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch one worker request, refusing one that outlived its tree."""
    if started is not None:
        current_pin: dict[str, str] = {}
        try:
            current_pin = pin_identity(plugin_root)
            current = tree_digest(plugin_root)
        except TreeUnstableError as exc:
            return {
                "type": str(request.get("type") or "script"),
                "status": "stale-tree",
                "started_digest": started.get("digest"),
                "current_digest": "unreadable",
                "pin": started.get("pin") or current_pin,
                "current_pin": current_pin,
                "reason": str(exc),
            }
        if current != started.get("digest") or current_pin != (started.get("pin") or {}):
            # The pin is compared too: a pin file that changed without changing
            # hooks/** is still a different contract than the one this worker
            # imported under.
            return {
                "type": str(request.get("type") or "script"),
                "status": "stale-tree",
                "started_digest": started.get("digest"),
                "current_digest": current,
                "pin": started.get("pin") or current_pin,
                "current_pin": current_pin,
                "reason": "tree digest or pin changed",
            }
    if request.get("type") == "ping":
        ping_digest = (started or {}).get("digest")
        ping_pin = (started or {}).get("pin")
        ping_root = (started or {}).get("plugin_root")
        if ping_digest is None:
            try:
                ping_digest = tree_digest(plugin_root)
            except (TreeUnstableError, OSError, RuntimeError, ValueError):
                ping_digest = "unreadable"
        if ping_pin is None:
            try:
                ping_pin = pin_identity(plugin_root)
            except (TreeUnstableError, OSError, RuntimeError, ValueError):
                ping_pin = {}
        if ping_root is None:
            try:
                ping_root = str(plugin_root.resolve())
            except (OSError, RuntimeError, ValueError):
                ping_root = str(plugin_root)
        return {
            "type": "ping",
            "status": "ok",
            "digest": ping_digest,
            "pin": ping_pin,
            "plugin_root": ping_root,
        }
    if request.get("type") == "evaluate":
        return _evaluate(request, plugin_root)
    script = Path(str(request.get("script", "")))
    if not _inside(script, plugin_root):
        return {
            "exit": None,
            "stdout": "",
            "stderr": "",
            "duration_ms": 0,
            "timed_out": False,
            "launch_error": f"script is outside the plugin root: {script}",
        }
    result = run_forked(
        script,
        _b64decode(str(request.get("stdin", ""))),
        env={str(key): str(value) for key, value in (request.get("env") or {}).items()},
        cwd=request.get("cwd"),
        timeout_s=request.get("timeout_s"),
    )
    return {
        "exit": result["exit"],
        "stdout": _b64encode(result["stdout"]),
        "stderr": _b64encode(result["stderr"]),
        "duration_ms": result["duration_ms"],
        "timed_out": result["timed_out"],
        "launch_error": result.get("launch_error"),
    }


#: How long one evaluation may take before the worker kills it.
DEFAULT_EVALUATE_TIMEOUT_S = 120.0


def _debug(message: str) -> None:
    """Append a diagnostic line when PACT_WARM_DEBUG names a file."""
    path = (os.environ.get("PACT_WARM_DEBUG") or "").strip()
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{os.getpid()} {time.monotonic():.3f} {message}\n")
    except OSError:
        pass


def _fork_call(func, timeout_s: float | None) -> dict[str, Any]:
    """Run a callable in a forked child and read back its JSON result.

    The evaluation gets its own child so a hung hook cannot wedge the worker;
    without it, one blocked fork inside a serial worker stops every later
    request for the life of the plugin.

    The result crosses the boundary through a temporary file rather than a
    pipe. A pipe must reach end-of-file before the parent can read, and
    end-of-file waits for every process that inherited the write end -- which
    includes any descendant a hook leaves behind. That produced an intermittent
    hang whose only symptom was a caller timeout. A file plus a polled waitpid
    has no such dependency, and the deadline is enforced by the same loop that
    collects the result.
    """
    handle, path = tempfile.mkstemp(prefix="pact-eval-", suffix=".json")
    os.close(handle)
    sys.stdout.flush()
    sys.stderr.flush()
    _debug(f"fork_call begin timeout={timeout_s}")
    pid = os.fork()
    if pid == 0:  # pragma: no cover -- child process
        try:
            try:
                payload = json.dumps(func())
            except BaseException as exc:  # noqa: BLE001 -- reported to the parent
                payload = json.dumps(
                    {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
                )
            with open(path, "w", encoding="utf-8") as out:
                out.write(payload)
        finally:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except BaseException:
                pass
            os._exit(0)

    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    timed_out = False
    while True:
        finished, _ = os.waitpid(pid, os.WNOHANG)
        if finished == pid:
            break
        if deadline is not None and time.monotonic() >= deadline:
            timed_out = True
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            os.waitpid(pid, 0)
            break
        time.sleep(0.002)
    _debug(f"fork_call parent done pid={pid} timed_out={timed_out}")

    try:
        if timed_out:
            return {
                "type": "evaluate",
                "status": "error",
                "error": f"evaluation exceeded {timeout_s:g}s and was killed",
            }
        with open(path, "r", encoding="utf-8") as result_file:
            parsed = json.loads(result_file.read())
    except (OSError, json.JSONDecodeError, ValueError, RecursionError):
        return {"type": "evaluate", "status": "error", "error": "unreadable evaluation result"}
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    if not isinstance(parsed, dict):
        return {"type": "evaluate", "status": "error", "error": "evaluation returned a non-object"}
    return parsed


def _evaluate(request: Mapping[str, Any], plugin_root: Path) -> dict[str, Any]:
    """Evaluate one normalised event inside the warm worker.

    The worker already holds the imported shared tree, so the hooks run as forks
    of this process rather than as fresh interpreters. That is the whole point
    of routing evaluation through the worker: a tool call pays one socket round
    trip and one fork per hook, not one interpreter start per hook.
    """
    try:
        timeout_s = _normalize_evaluate_timeout(request.get("timeout_s"))
    except ValueError as exc:
        return {"type": "evaluate", "status": "error", "error": str(exc)}
    return _fork_call(lambda: _evaluate_now(request, plugin_root), timeout_s)


def _evaluate_now(request: Mapping[str, Any], plugin_root: Path) -> dict[str, Any]:
    """The evaluation body, run inside the watchdog child."""
    try:
        from ..adapters.registry import get_adapter
        from ..contract import EventV1
        from ..engine import EngineConfig, evaluate

        adapter_id = str(request.get("adapter") or "dsh")
        adapter = get_adapter(adapter_id)
        event = EventV1.from_dict(request.get("event"))
        state_root = request.get("state_root")
        base_env = dict(os.environ)
        req_env = request.get("env")
        if isinstance(req_env, Mapping):
            for key in WARM_PER_REQUEST_ENV_KEYS:
                base_env.pop(key, None)
            for key, value in req_env.items():
                if key in WARM_PER_REQUEST_ENV_KEYS and isinstance(value, str):
                    base_env[key] = value
        config = EngineConfig(
            adapter_id=adapter_id,
            plugin_root=plugin_root,
            state_root=Path(str(state_root)) if state_root else _default_state_root(),
            python=sys.executable,
            transport=_FORK_TRANSPORT,
            base_env=base_env,
        )
        envelope = evaluate(event, config, adapter=adapter)
        return {"type": "evaluate", "status": "ok", "envelope": envelope.to_dict()}
    except BaseException as exc:  # noqa: BLE001 -- report, never kill the worker
        return {
            "type": "evaluate",
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }


_FORK_TRANSPORT = ForkTransport()


def _default_state_root() -> Path:
    override = (os.environ.get("PACT_HOME") or "").strip()
    try:
        if override:
            return expand_tilde_path_strict(override)
        return resolve_safe_home() / ".pact"
    except (OSError, ValueError, RuntimeError) as exc:
        raise WarmTransportError(f"cannot resolve default state root: {exc}") from exc


@dataclass
class WarmWorkerProcess:
    """A worker subprocess plus the transport that talks to it."""

    process: subprocess.Popen[bytes]
    socket_path: Path
    transport: WarmTransport

    def stop(self) -> None:
        """Ask the worker to exit, reap it, and close stdio pipes."""
        try:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
        finally:
            for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


def spawn_worker(
    *,
    python: str,
    plugin_root: Path,
    socket_path: Path | str,
    base_env: Mapping[str, str] | None = None,
    start_timeout_s: float = WORKER_START_TIMEOUT_S,
) -> WarmWorkerProcess:
    """Start a warm worker and wait until it accepts a connection."""
    _validate_or_prepare_socket_parent(socket_path, create_and_unlink=True)
    socket_path = Path(socket_path)
    env = dict(os.environ if base_env is None else base_env)
    env.setdefault("PYTHONUNBUFFERED", "1")
    # A worker started from a checkout must find the package it is asked to
    # serve, so the package's own parent directory is prepended. An installed
    # distribution ignores this because its modules are already importable.
    package_src = str(Path(__file__).resolve().parents[2])
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = package_src + (os.pathsep + existing if existing else "")
    process = subprocess.Popen(
        [
            python,
            "-m",
            "pact_harness",
            "serve",
            "--socket",
            str(socket_path),
            "--plugin-root",
            str(plugin_root),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + start_timeout_s
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stderr = b""
            if process.stderr is not None:
                try:
                    stderr = process.stderr.read() or b""
                finally:
                    process.stderr.close()
            raise WarmTransportError(
                "warm worker exited during startup: "
                + stderr.decode("utf-8", errors="replace").strip()
            )
        if socket_path.exists():
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                    probe.settimeout(0.2)
                    probe.connect(str(socket_path))
                return WarmWorkerProcess(
                    process=process,
                    socket_path=socket_path,
                    transport=WarmTransport(socket_path=socket_path),
                )
            except OSError:
                pass
        time.sleep(0.05)
    try:
        process.kill()
        process.wait(timeout=5)
    finally:
        if process.stderr is not None:
            process.stderr.close()
    raise WarmTransportError("warm worker did not accept a connection in time")


def default_socket_path(state_root: Path) -> Path:
    """A per-user socket path under the state root."""
    return state_root / "pact-harness" / "worker.sock"
