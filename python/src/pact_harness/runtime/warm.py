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
import json
import math
import os
import select
import signal
import socket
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
from .launch import HookResult

from .transport import warm_supported
from ..contract import DIRECTIVE_CAPABILITIES, ENVELOPE_VERSIONS, TURN_STOP_CAPABILITY
from .worker_identity import (
    PrivateDirError,
    TreeUnstableError,
    ensure_adapter_socket_parent,
    ensure_private_dir,
    identity_payload,
    pin_identity,
    remove_identity_record,
    tree_digest,
    tree_stamp,
    write_identity_record,
)

#: Frame cap, mirroring the decoder's document bound.
MAX_FRAME_BYTES = 8 * 1024 * 1024

#: How long one accepted connection may take to deliver its complete request.
#: The worker is serial, so a partial or trickling frame must not hold the
#: accept loop indefinitely. Local clients send tiny frames immediately.
REQUEST_IO_TIMEOUT_S = 2.0

#: How long a client waits for a worker to accept before giving up.
WORKER_START_TIMEOUT_S = 15.0

#: How long a client waits for one hook response beyond the hook's own timeout.
RESPONSE_GRACE_S = 5.0

#: The capability banner every successful evaluation response carries.
WORKER_DIRECTIVES = (TURN_STOP_CAPABILITY,)
_DIRECTIVE_CAPABILITY = {"turn_stop": TURN_STOP_CAPABILITY}


def worker_protocol() -> dict[str, list[Any]]:
    """The capabilities this worker advertises on every successful evaluation."""
    return {"envelopeVersions": list(ENVELOPE_VERSIONS), "directives": list(WORKER_DIRECTIVES)}


def _capability_error(message: str) -> dict[str, Any]:
    return {
        "type": "evaluate",
        "status": "error",
        "code": "envelope_capability_required",
        "error": message,
    }


def _client_capabilities(request: Mapping[str, Any]) -> tuple[tuple[int, ...], tuple[str, ...]]:
    """Read the opt-in capability advertisement; absence is the legacy client."""
    supported: Any = request.get("supported_envelope_versions", [1])
    required: Any = request.get("required_capabilities", [])
    if not isinstance(supported, list) or any(type(item) is not int for item in supported):
        raise ValueError("supported_envelope_versions must be a list of integers")
    if not isinstance(required, list) or any(not isinstance(item, str) for item in required):
        raise ValueError("required_capabilities must be a list of strings")
    return tuple(supported), tuple(required)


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

    in_r, in_w = os.pipe()
    out_r, out_w = os.pipe()
    err_r, err_w = os.pipe()
    started = time.monotonic()

    sys.stdout.flush()
    sys.stderr.flush()
    _debug(f"hook begin {script.name} timeout={timeout_s}")
    pid = os.fork()
    if pid == 0:  # pragma: no cover -- child process
        code = 1
        try:
            os.close(in_w)
            os.close(out_r)
            os.close(err_r)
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
            os._exit(code)

    os.close(in_r)
    os.close(out_w)
    os.close(err_w)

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
    open_fds = {out_r, err_r}
    deadline = None if timeout_s is None else started + timeout_s
    timed_out = False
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
                (out_chunks if fd == out_r else err_chunks).append(chunk)
            else:
                open_fds.discard(fd)

    if timed_out:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass

    for fd in (out_r, err_r):
        try:
            os.close(fd)
        except OSError:
            pass

    _, status = os.waitpid(pid, 0)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    _debug(f"hook end {script.name} timed_out={timed_out} ms={elapsed_ms}")
    exit_code = None if timed_out else os.waitstatus_to_exitcode(status)
    return {
        "exit": exit_code,
        "stdout": b"".join(out_chunks),
        "stderr": b"".join(err_chunks),
        "duration_ms": elapsed_ms,
        "timed_out": timed_out,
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
        )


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
            client.sendall(data)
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
        supported_envelope_versions: list[int] | None = None,
        required_capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        """Evaluate one normalised event inside the worker."""
        try:
            payload: dict[str, Any] = {
                "type": "evaluate",
                "adapter": adapter,
                "event": dict(event),
                "state_root": state_root,
            }
            if supported_envelope_versions is not None:
                payload["supported_envelope_versions"] = list(supported_envelope_versions)
            if required_capabilities is not None:
                payload["required_capabilities"] = list(required_capabilities)
            response = self._roundtrip(payload, timeout_s)
        except (OSError, socket.timeout, json.JSONDecodeError, WarmTransportError) as exc:
            return {"type": "evaluate", "status": "error", "error": f"warm worker unreachable: {exc}"}
        if response.get("status") == "stale-tree":
            # The DSH bridge respawns; this Python transport has no respawn
            # policy, so it reports the condition explicitly instead of
            # returning a stale success.
            return {
                "type": "evaluate",
                "status": "error",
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
        except (OSError, socket.timeout, json.JSONDecodeError) as exc:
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
            return HookResult(
                hook=registration_script.stem,
                script=registration_script,
                exit=None,
                stdout=b"",
                stderr=b"",
                duration_ms=0,
                launch_error="warm worker outlived its plugin tree; start a new worker",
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
    except ValueError:
        return False


def serve(
    socket_path: Path,
    plugin_root: Path,
    *,
    strict_parent: bool = True,
    adapter_state_root: Path | str | None = None,
) -> None:
    """Run the warm worker until interrupted.

    ``adapter_state_root`` is an explicit opt-in used only by HarnessWorker's
    default derived socket path. The canonical adapter-owned parent is checked
    before hooks are imported, revalidated just before unlink/bind, and again
    before the identity record is written. It must stay the same private
    physical directory; the original raw spelling is kept for bind/cleanup so
    a short operator alias still fits AF_UNIX. This is a point-in-time check
    for cooperating same-UID agents, not privilege separation or an openat2
    atomicity guarantee. Direct CLI/default serve leaves it unset.
    """
    if not warm_supported():
        raise WarmTransportError("the warm transport requires os.fork")

    # Validate the socket directory before importing hooks or binding anything.
    # Operator/CLI paths are strict by default: an existing parent must already
    # be real, owned and exact 0700 and is never chmod'd; missing directories are
    # created 0700. Adapter-owned callers may pass strict_parent=False for the
    # legacy private repair used by spawn_worker's default. The validated spelling is kept for
    # bind() so a platform alias such as macOS /var does not lengthen the
    # path past the AF_UNIX sun_path limit; the helper already proved the
    # final component is a real owned 0700 directory, never a symlink.
    validated_adapter_parent: Path | None = None
    if adapter_state_root is not None:
        validated_adapter_parent = ensure_adapter_socket_parent(socket_path, adapter_state_root)
    else:
        ensure_private_dir(socket_path.parent, strict_existing=strict_parent)
    hooks_dir = plugin_root / "hooks"
    if not hooks_dir.is_dir():
        raise WarmTransportError(f"plugin root has no hooks directory: {plugin_root}")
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

    if adapter_state_root is not None:
        current_adapter_parent = ensure_adapter_socket_parent(socket_path, adapter_state_root)
        if current_adapter_parent != validated_adapter_parent:
            raise PrivateDirError(
                f"pact-harness: unsafe private directory {socket_path.parent}: adapter socket parent changed before bind"
            )

    try:
        socket_path.unlink()
    except FileNotFoundError:
        pass

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(socket_path))
    os.chmod(socket_path, 0o600)
    server.listen(16)
    # SIGTERM must run the cleanup: an unhandled signal skips finally blocks and
    # would leave the identity record (and the socket) behind, which the doctor
    # would then read as a live worker. Raising SystemExit unwinds the finally.
    previous_term = None
    try:
        try:
            previous_term = signal.signal(signal.SIGTERM, _terminate_worker)
        except (ValueError, OSError):
            previous_term = None
        # Carry the validated post-import identity into the record: the stamp
        # was taken before the import and re-checked after it, so this payload
        # describes the tree the worker actually imported. Reusing it (instead
        # of a second read) also keeps a failure inside the cleanup below.
        try:
            write_identity_record(
                socket_path,
                plugin_root,
                identity=started,
                strict_parent=strict_parent,
                adapter_state_root=adapter_state_root,
                expected_parent=validated_adapter_parent,
            )
        except TreeUnstableError as exc:
            raise WarmTransportError(
                f"identity record could not be written: {exc}"
            ) from exc
        while True:
            try:
                connection, _ = server.accept()
            except InterruptedError:
                continue
            with connection:
                try:
                    # Bound the complete frame read, not just each recv: a peer
                    # that trickles bytes within the idle timeout would otherwise
                    # hold this serial worker indefinitely without a newline.
                    deadline = time.monotonic() + REQUEST_IO_TIMEOUT_S
                    # Buffer with a bytearray and scan only each newly received
                    # chunk: re-scanning the growing frame on every small read
                    # made a legal large frame hit the deadline before its cap.
                    data = bytearray()
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise TimeoutError("warm worker request read timed out")
                        connection.settimeout(remaining)
                        chunk = connection.recv(65536)
                        if not chunk:
                            break
                        data.extend(chunk)
                        if len(data) > MAX_FRAME_BYTES:
                            # Never parse an oversized frame: a complete JSON
                            # document without a trailing newline used to slip
                            # past the old break-and-parse path.
                            raise ValueError("warm worker request exceeds the frame cap")
                        if b"\n" in chunk:
                            break
                    request = json.loads(data.split(b"\n", 1)[0])
                    response = _handle(request, plugin_root, started)
                except SystemExit:
                    # SIGTERM delivers SystemExit; swallowing it as a request
                    # error would keep the worker (and its record/socket) alive.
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
                try:
                    # A peer that stops reading its response is bounded too.
                    connection.settimeout(REQUEST_IO_TIMEOUT_S)
                    connection.sendall((json.dumps(response) + "\n").encode("utf-8"))
                except OSError:
                    pass
                if response.get("status") == "stale-tree":
                    # The tree changed under us; the imports and the cached
                    # registry are stale, so stop serving and let the client
                    # start a worker on the new tree.
                    break
    finally:
        if previous_term is not None:
            try:
                signal.signal(signal.SIGTERM, previous_term)
            except (ValueError, OSError):
                pass
        server.close()
        remove_identity_record(socket_path)
        try:
            socket_path.unlink()
        except FileNotFoundError:
            pass


def _handle(
    request: Mapping[str, Any],
    plugin_root: Path,
    started: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Dispatch one worker request, refusing one that outlived its tree."""
    if started is not None:
        current_pin = pin_identity(plugin_root)
        try:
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
        return {
            "type": "ping",
            "status": "ok",
            "digest": (started or {}).get("digest") or tree_digest(plugin_root),
            "pin": (started or {}).get("pin") or pin_identity(plugin_root),
        }
    if request.get("type") == "evaluate":
        return _evaluate(request, plugin_root)
    if request.get("type") == "resolve_project_memory":
        return _resolve_project_memory(request, plugin_root)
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
        "launch_error": None,
    }


#: How long one evaluation may take before the worker kills it.
DEFAULT_EVALUATE_TIMEOUT_S = 120.0
DEFAULT_RESOLVER_TIMEOUT_S = 15.0
MAX_RESOLVER_TIMEOUT_S = 120.0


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


def _fork_call(
    func,
    timeout_s: float | None,
    *,
    response_type: str = "evaluate",
    error_code: str | None = None,
) -> dict[str, Any]:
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
                failure: dict[str, Any] = {
                    "type": response_type,
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                }
                if error_code is not None:
                    failure.update(ok=False, code=error_code, message=failure["error"])
                payload = json.dumps(failure)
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
            message = (
                f"evaluation exceeded {timeout_s:g}s and was killed"
                if response_type == "evaluate"
                else f"project-memory resolution exceeded {timeout_s:g}s and was killed"
            )
            failure = {"type": response_type, "status": "error", "error": message}
            if error_code is not None:
                failure.update(ok=False, code=error_code, message=message)
            return failure
        with open(path, "r", encoding="utf-8") as result_file:
            parsed = json.loads(result_file.read())
    except (OSError, json.JSONDecodeError, ValueError):
        message = (
            "unreadable evaluation result"
            if response_type == "evaluate"
            else "unreadable project-memory resolution result"
        )
        failure = {"type": response_type, "status": "error", "error": message}
        if error_code is not None:
            failure.update(ok=False, code=error_code, message=message)
        return failure
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    if not isinstance(parsed, dict):
        message = (
            "evaluation returned a non-object"
            if response_type == "evaluate"
            else "project-memory resolution returned a non-object"
        )
        failure = {"type": response_type, "status": "error", "error": message}
        if error_code is not None:
            failure.update(ok=False, code=error_code, message=message)
        return failure
    if error_code is not None:
        parsed.setdefault("type", response_type)
        if parsed.get("status") != "ok":
            parsed.setdefault("ok", False)
            parsed.setdefault("code", error_code)
            parsed.setdefault("message", str(parsed.get("error") or "project-memory resolver failed"))
    return parsed


def _evaluate(request: Mapping[str, Any], plugin_root: Path) -> dict[str, Any]:
    """Evaluate one normalised event inside the warm worker.

    The worker already holds the imported shared tree, so the hooks run as forks
    of this process rather than as fresh interpreters. That is the whole point
    of routing evaluation through the worker: a tool call pays one socket round
    trip and one fork per hook, not one interpreter start per hook.
    """
    timeout = request.get("timeout_s")
    timeout_s = float(timeout) if timeout else DEFAULT_EVALUATE_TIMEOUT_S
    try:
        supported, required = _client_capabilities(request)
    except ValueError as exc:
        return {
            "type": "evaluate",
            "status": "error",
            "code": "invalid_worker_capabilities",
            "error": f"WorkerCapabilityRequestError: {exc}",
        }
    return _fork_call(
        lambda: _evaluate_now(
            request,
            plugin_root,
            supported_envelope_versions=supported,
            required_capabilities=required,
        ),
        timeout_s,
    )


def _evaluate_now(
    request: Mapping[str, Any],
    plugin_root: Path,
    *,
    supported_envelope_versions: tuple[int, ...] | None = None,
    required_capabilities: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """The evaluation body, run inside the watchdog child."""
    try:
        from ..adapters.registry import get_adapter
        from ..contract import EventV1
        from ..engine import EngineConfig, evaluate

        # Missing advertisement fields mean a legacy client: envelope v1 only,
        # no optional directive capabilities. New JS explicitly advertises
        # [1, 2] and ["turn_stop"].
        supported = tuple(supported_envelope_versions) if supported_envelope_versions is not None else (1,)
        required = tuple(required_capabilities) if required_capabilities is not None else ()
        # A required capability must both exist here and be deliverable by an
        # envelope version the client advertises; otherwise the negotiation is
        # unsatisfiable and must fail explicitly before any evaluation runs.
        advertisable: set[str] = set()
        for candidate in supported:
            advertisable.update(DIRECTIVE_CAPABILITIES.get(candidate, frozenset()))
        if required:
            unavailable = [
                name for name in required
                if name not in WORKER_DIRECTIVES or name not in advertisable
            ]
            if unavailable:
                return _capability_error(
                    "client requires capabilities that are unavailable in the advertised "
                    "envelope versions: "
                    + ", ".join(repr(name) for name in unavailable)
                    + f"; this worker provides: {list(WORKER_DIRECTIVES)!r}; "
                    + f"supported_envelope_versions={sorted(set(supported))!r}"
                )
        adapter_id = str(request.get("adapter") or "dsh")
        adapter = get_adapter(adapter_id)
        event = EventV1.from_dict(request.get("event"))
        state_root = request.get("state_root")
        config = EngineConfig(
            adapter_id=adapter_id,
            plugin_root=plugin_root,
            state_root=Path(str(state_root)) if state_root else _default_state_root(),
            python=sys.executable,
            transport=_FORK_TRANSPORT,
            base_env=dict(os.environ),
        )
        envelope = evaluate(event, config, adapter=adapter)
        payload = envelope.to_dict()
        version = payload["v"]
        advertised_caps: set[str] = set()
        for candidate in supported:
            advertised_caps.update(DIRECTIVE_CAPABILITIES.get(candidate, frozenset()))
        needed_caps = sorted(
            {
                _DIRECTIVE_CAPABILITY[d["kind"]]
                for d in payload["directives"]
                if d["kind"] in _DIRECTIVE_CAPABILITY
            }
        )
        missing_caps = [cap for cap in needed_caps if cap not in advertised_caps]
        if version not in supported or missing_caps:
            missing_text = ", ".join(repr(cap) for cap in missing_caps) or repr(TURN_STOP_CAPABILITY)
            return _capability_error(
                f"envelope v{version} requires capability {missing_text}, which the client did not advertise "
                f"(supported_envelope_versions={sorted(set(supported))!r})"
            )
        return {
            "type": "evaluate",
            "status": "ok",
            "protocol": worker_protocol(),
            "envelope": payload,
        }
    except BaseException as exc:  # noqa: BLE001 -- report, never kill the worker
        return {
            "type": "evaluate",
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }


_FORK_TRANSPORT = ForkTransport()


def _resolve_project_memory(request: Mapping[str, Any], plugin_root: Path) -> dict[str, Any]:
    """Resolve one pinned project-memory target inside a bounded fork."""
    from .project_memory import error_response, resolve_project_memory

    raw_timeout = request.get("timeout_s", DEFAULT_RESOLVER_TIMEOUT_S)
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
        return error_response("invalid_resolver_request", "timeout_s must be a positive number")
    timeout_s = float(raw_timeout)
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        return error_response("invalid_resolver_request", "timeout_s must be a positive number")
    timeout_s = min(timeout_s, MAX_RESOLVER_TIMEOUT_S)
    return _fork_call(
        lambda: resolve_project_memory(plugin_root, request),
        timeout_s,
        response_type="resolve_project_memory",
        error_code="resolver_unavailable",
    )


def _default_state_root() -> Path:
    override = (os.environ.get("PACT_HOME") or "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".pact"


@dataclass
class WarmWorkerProcess:
    """A worker subprocess plus the transport that talks to it."""

    process: subprocess.Popen[bytes]
    socket_path: Path
    transport: WarmTransport

    def stop(self) -> None:
        """Ask the worker to exit and reap it."""
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)


def spawn_worker(
    *,
    python: str,
    plugin_root: Path,
    socket_path: Path,
    base_env: Mapping[str, str] | None = None,
    start_timeout_s: float = WORKER_START_TIMEOUT_S,
    strict_parent: bool = False,
) -> WarmWorkerProcess:
    """Start a warm worker and wait until it accepts a connection."""
    # Validate the private parent before spawning so both the socket and the
    # identity record live in a real, owned 0700 directory. The default is
    # adapter-owned legacy repair; operator-configured callers pass
    # strict_parent=True so an existing non-0700 parent is refused unchanged.
    ensure_private_dir(socket_path.parent, strict_existing=strict_parent)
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
                stderr = process.stderr.read() or b""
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
    process.kill()
    process.wait(timeout=5)
    raise WarmTransportError("warm worker did not accept a connection in time")


def default_socket_path(state_root: Path) -> Path:
    """A per-user socket path under the state root."""
    return state_root / "pact-harness" / "worker.sock"
