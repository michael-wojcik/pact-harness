"""Identity of one plugin tree, for the warm worker.

Location: python/src/pact_harness/runtime/worker_identity.py
Used by: runtime.warm (the worker records and checks its tree), cli doctor (the
stale-worker finding), python tests.

A warm worker imports <plugin_root>/hooks once and the engine caches the hook
registry per plugin root, so a tree that changes under a live host is served
with stale modules and a stale registry. The identity below is what lets the
worker notice that: a stat-first content digest over hooks/** (hooks.json and
the shared modules included).

The boundary is deliberate and must be stated wherever this identity is used:
a gate whose behaviour changes from an input OUTSIDE hooks/** (an environment
read, adapter code, the installed Python package) is not visible to this digest.
The doctor check reports records it can see under its own resolved state root;
a worker started under a different state root is out of view.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from ..errors import PactHarnessError
from .record_read import RecordReadError, read_regular_file

#: The state-root subdirectory the DSH bridge keeps its worker sockets in.
#: Mirrors adapters/dsh/lib/worker.js; the two must stay one convention.
WORKER_DIR = "pact-harness"

#: Identity records are tiny; the same bounded, type-guarded read as the doctor.
WORKER_RECORD_MAX_BYTES = 64 * 1024

#: PACT's pin file, relative to the harness checkout that contains the tree.
PIN_RELATIVE = Path("harness") / "pact-pin.json"


class TreeUnstableError(PactHarnessError):
    """The tree could not be read as one consistent observation.

    A vanishing or unreadable file means the identity cannot be trusted: it is
    treated as changed, never as stable. The worker refuses the request and the
    doctor reports the identity as unreadable rather than crashing.
    """

_DIGEST_CACHE: dict[Path, tuple[tuple[tuple[str, int, int], ...], str]] = {}
_FILES_CACHE: dict[Path, tuple[tuple[tuple[str, int], ...], tuple[tuple[str, Path], ...]]] = {}


def _walk(root: Path) -> tuple[tuple[tuple[str, int], ...], tuple[tuple[str, Path], ...]]:
    """List the identity files plus a directory signature for the list cache.

    The walk skips the __pycache__ directory and .pyc files: they are import
    artifacts, not gate code, and they churn without changing behaviour. The
    directory signature (path, mtime_ns) changes when a file is added or
    removed, which is what lets the stamp skip rebuilding relative paths on
    every request.
    """
    hooks = root / "hooks"
    if not hooks.is_dir():
        return (), ()
    directories: list[tuple[str, int]] = []
    files: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(hooks):
        dirnames[:] = sorted(name for name in dirnames if name != "__pycache__")
        try:
            directory_mtime = os.stat(dirpath).st_mtime_ns
        except OSError:
            directory_mtime = 0
        directories.append((dirpath, directory_mtime))
        for name in sorted(filenames):
            if name.endswith(".pyc"):
                continue
            path = Path(dirpath) / name
            files.append((path.relative_to(root).as_posix(), path))
    return tuple(directories), tuple(files)


def _entries(root: Path) -> tuple[tuple[str, Path], ...]:
    signature, files = _walk(root)
    cached = _FILES_CACHE.get(root)
    if cached is not None and cached[0] == signature:
        return cached[1]
    _FILES_CACHE[root] = (signature, files)
    return files


def _resolve_plugin_root(plugin_root: Path) -> Path:
    """Resolve ``plugin_root``, converting OS/loop/NUL errors into ``TreeUnstableError``."""
    try:
        return Path(plugin_root).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise TreeUnstableError(f"cannot resolve plugin root {plugin_root}: {exc}") from exc


def tree_stamp(plugin_root: Path) -> tuple[tuple[str, int, int], ...]:
    """The cheap identity check: every hooks file's path, size and mtime."""
    root = _resolve_plugin_root(plugin_root)
    stamp: list[tuple[str, int, int]] = []
    for relative, path in _entries(root):
        try:
            stat = path.stat()
        except OSError as exc:
            # A tree vanishing under the check is a change, never a stable tree.
            raise TreeUnstableError(f"cannot stat {relative}: {exc}") from exc
        stamp.append((relative, stat.st_size, stat.st_mtime_ns))
    return tuple(stamp)


def digest_of(plugin_root: Path) -> str:
    """Hash the tree's content. Callers use tree_digest, not this per call."""
    root = _resolve_plugin_root(plugin_root)
    hasher = hashlib.sha256()
    for relative, path in _entries(root):
        try:
            stat = path.stat()
            content = path.read_bytes()
        except OSError as exc:
            # Unreadable is a change, not a stable tree: fail the observation.
            raise TreeUnstableError(f"cannot read {relative}: {exc}") from exc
        hasher.update(relative.encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(str(stat.st_size).encode("ascii"))
        hasher.update(b"\0")
        hasher.update(content)
        hasher.update(b"\0")
    return hasher.hexdigest()


def tree_digest(plugin_root: Path) -> str:
    """The tree's content digest, stat-first.

    The stat pass (path, size, mtime_ns) runs on every call so a swapped tree is
    noticed even when the caller keeps the process. The content hash runs only
    when the stamp changes, which is what keeps the per-request cost to a walk
    of stat calls in the steady state. The mtime_ns granularity is the honest
    limit: a content change that preserves both size and mtime_ns is not seen.
    """
    root = _resolve_plugin_root(plugin_root)
    stamp = tree_stamp(root)
    cached = _DIGEST_CACHE.get(root)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    digest = digest_of(root)
    _DIGEST_CACHE[root] = (stamp, digest)
    return digest


def clear_cache() -> None:
    """Drop the per-process digest and file-list caches."""
    _DIGEST_CACHE.clear()
    _FILES_CACHE.clear()


def pin_identity(plugin_root: Path) -> dict[str, str]:
    """The pin that describes this tree, when a harness checkout is above it."""
    root = _resolve_plugin_root(plugin_root)
    for candidate in (root, *root.parents):
        pin_path = candidate / PIN_RELATIVE
        if not pin_path.is_file():
            continue
        try:
            data = json.loads(pin_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict):
            continue
        pin = {
            key: str(value)
            for key in ("pactVersion", "commit", "tag")
            if isinstance(value := data.get(key), str) and value
        }
        if pin:
            return pin
    return {}


def pin_label(pin: Mapping[str, str]) -> str:
    """A short human label for a pin identity."""
    version = pin.get("pactVersion") or "unknown"
    commit = (pin.get("commit") or "")[:8]
    return f"PACT {version}" + (f" ({commit})" if commit else "")


def identity_payload(plugin_root: Path) -> dict[str, Any]:
    """The worker's identity: tree digest plus the pin describing it."""
    root = _resolve_plugin_root(plugin_root)
    return {
        "digest": tree_digest(root),
        "pin": pin_identity(root),
        "plugin_root": str(root),
    }


def identity_record_path(socket_path: Path) -> Path:
    """The identity record written beside one worker socket."""
    return Path(str(socket_path) + ".identity.json")


def _prune_dead_identity_records(socket_path: Path) -> None:
    """Best-effort removal of identity records whose recorded pid is dead.

    A SIGKILLed worker cannot run its own cleanup, so its record would otherwise
    live forever. The next bridge write reaps dead-pid records; a live pid
    (including a concurrently starting worker) is never touched. The doctor stays
    read-only.

    Every candidate is read through the same bounded, non-blocking, handle-typed
    read the doctor uses. The whole body is guarded: a FIFO, a device symlink, a
    deeply nested record (RecursionError on 3.12) or any other unreadable sibling
    must never prevent the CURRENT record from landing. A candidate is unlinked
    only when it is a readable dict with a provable int pid that is dead AND the
    path still names the inode we read (a swapped-in live record survives).
    """
    directory = socket_path.parent
    current = identity_record_path(socket_path)
    try:
        candidates = list(directory.glob("*.sock.identity.json"))
    except OSError:
        return
    for path in candidates:
        if path == current:
            continue
        try:
            opened = read_regular_file(path, max_bytes=WORKER_RECORD_MAX_BYTES)
            if opened is None:
                continue
            raw, info = opened
            try:
                record = json.loads(raw.decode("utf-8"))
            except (RecursionError, ValueError, OSError):
                continue
            if not isinstance(record, dict):
                continue
            pid = record.get("pid")
            # S2: only a provable int pid counts; bool is an int subclass.
            if not isinstance(pid, int) or isinstance(pid, bool):
                continue
            if _pid_alive(pid):
                continue
            # S3: a live writer may have replaced the path after our read.
            try:
                fresh = path.stat()
            except OSError:
                continue
            if (fresh.st_dev, fresh.st_ino) != (info.st_dev, info.st_ino):
                continue
            try:
                path.unlink()
            except OSError:
                continue
        except Exception:  # noqa: BLE001 - the reaper must never throw
            continue


def write_identity_record(
    socket_path: Path,
    plugin_root: Path,
    *,
    identity: Mapping[str, Any] | None = None,
) -> Path:
    """Record this process's identity for the doctor to compare later.

    Serve passes the identity it validated after the import (its stamp was
    taken before it and re-checked after), so the record describes the tree the
    worker actually imported rather than a second, later read.
    """
    payload = dict(identity) if identity is not None else identity_payload(plugin_root)
    payload.update(
        {
            "pid": os.getpid(),
            "socket": str(socket_path),
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )
    path = identity_record_path(socket_path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A SIGKILLed worker cannot remove its own record; reap dead siblings now.
    _prune_dead_identity_records(socket_path)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    fd = -1
    created = False
    try:
        fd = os.open(str(temporary), flags, 0o600)
        created = True
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(temporary, path)
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if created:
            try:
                temporary.unlink()
            except OSError:
                pass
        raise
    return path


def remove_identity_record(
    socket_path: Path, *, expected_pid: int | None = None
) -> None:
    """Remove the record when the worker exits; absence is not an error.

    When ``expected_pid`` is supplied, unlinks the identity file ONLY when its
    recorded ``pid`` matches ``expected_pid`` and the inode has not changed, so
    an older or orphaned worker never removes a replacement worker's record.
    """
    path = identity_record_path(socket_path)
    if expected_pid is not None:
        try:
            opened = read_regular_file(path, max_bytes=WORKER_RECORD_MAX_BYTES)
        except (RecordReadError, OSError):
            return
        if opened is None:
            return
        raw, info = opened
        try:
            record = json.loads(raw.decode("utf-8"))
        except (RecursionError, ValueError, OSError):
            return
        if not isinstance(record, dict):
            return
        recorded_pid = record.get("pid")
        if (
            not isinstance(recorded_pid, int)
            or isinstance(recorded_pid, bool)
            or recorded_pid != expected_pid
        ):
            return
        try:
            fresh = os.lstat(str(path))
        except OSError:
            return
        if (fresh.st_dev, fresh.st_ino) != (info.st_dev, info.st_ino):
            return
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def worker_records(state_root: Path) -> list[dict[str, Any]]:
    """Every readable identity record under a state root, in filename order.

    The order is stable, not chronological: the doctor reports all findings, so
    it does not depend on which record is newest.
    """
    directory = Path(state_root) / WORKER_DIR
    if not directory.is_dir():
        return []
    records: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.sock.identity.json")):
        try:
            opened = read_regular_file(path, max_bytes=WORKER_RECORD_MAX_BYTES)
        except (RecordReadError, OSError):
            continue
        if opened is None:
            continue
        raw, _ = opened
        try:
            record = json.loads(raw.decode("utf-8"))
        except (RecursionError, ValueError, OSError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


#: The largest value the kernel's pid type can hold. A record above it is
#: garbage from a broken writer, not a live process; os.kill would raise
#: OverflowError and take the whole doctor output down with it.
MAX_PID = 2**31 - 1


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid > MAX_PID:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _proc_command(pid: int) -> str | None:
    """The full command line from /proc (Linux), or None where absent."""
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    return raw.replace(b"\x00", b" ").decode("utf-8", "replace").strip() or None


def _ps_command(args: list[str]) -> str | None:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip() or None


def _process_command(pid: int) -> tuple[str | None, bool]:
    """Best-effort command line plus whether the source cannot truncate it.

    /proc/<pid>/cmdline and wide ps (-ww) report the full argv; the plain ps
    fallback may cut the line before the socket path, so its absence of a path
    proves nothing. The caller must not treat such a truncated line as reuse.
    """
    command = _proc_command(pid)
    if command is not None:
        return command, True
    for args in (
        ["ps", "-ww", "-p", str(pid), "-o", "command="],
        ["ps", "-ww", "-p", str(pid), "-o", "args="],
    ):
        command = _ps_command(args)
        if command is not None:
            return command, True
    for args in (
        ["ps", "-p", str(pid), "-o", "args="],
        ["ps", "-p", str(pid), "-o", "command="],
    ):
        command = _ps_command(args)
        if command is not None:
            return command, False
    return None, False


def _pid_owns_record(record: Mapping[str, Any]) -> bool:
    """Whether a live pid still belongs to the worker that wrote this record.

    A bare kill(0) cannot distinguish our worker from a reused pid. The record
    carries its socket path and the worker command line contains it, so the
    command is the ownership check. A NON-truncating source (procfs, wide ps)
    that lacks the socket proves reuse; a truncated or absent command proves
    nothing, so the record is kept rather than silently dropped: a real stale
    worker must not become invisible because ps cut the line.
    """
    pid = record.get("pid")
    if not _pid_alive(pid):
        return False
    socket = record.get("socket")
    if not isinstance(socket, str) or not socket:
        return True
    command, reliable = _process_command(pid)
    if command is None:
        return True
    if socket in command:
        return True
    return not reliable


def _short_digest(value: Any) -> str:
    return value[:12] if isinstance(value, str) and value else "unreadable"


def _stale_finding_for_record(
    record: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    fallback_socket: str = "unknown socket",
) -> str | None:
    """Inspect one identity record against ``current``; return a finding or None.

    Enforces ``_pid_owns_record`` (which checks ``MAX_PID`` to prevent
    ``OverflowError``, liveness, and non-truncating command-line socket
    ownership to filter reused PIDs).
    """
    ownership_record = record
    raw_socket = record.get("socket")
    if (
        (not isinstance(raw_socket, str) or not raw_socket)
        and fallback_socket
        and fallback_socket != "unknown socket"
    ):
        ownership_record = dict(record)
        ownership_record["socket"] = fallback_socket
    if not _pid_owns_record(ownership_record):
        return None
    pid = record.get("pid")
    started_digest = record.get("digest")
    started_pin = record.get("pin") if isinstance(record.get("pin"), dict) else {}
    recorded_root = record.get("plugin_root")
    current_digest = current["digest"]
    current_pin = current["pin"]
    current_root = current["plugin_root"]
    reasons: list[str] = []
    if started_digest != current_digest:
        reasons.append(
            f"digest {_short_digest(started_digest)} -> {_short_digest(current_digest)}"
        )
    if started_pin != current_pin:
        reasons.append(
            f"pin {pin_label(started_pin)} -> {pin_label(current_pin)}"
        )
    if isinstance(recorded_root, str) and recorded_root != current_root:
        reasons.append(f"plugin root {recorded_root} -> {current_root}")
    if not reasons:
        return None
    if started_digest == current_digest:
        reasons.insert(0, "digest matches")
    socket_label = raw_socket if isinstance(raw_socket, str) and raw_socket else fallback_socket
    return f"stale_worker: pid {pid} ({socket_label}): " + "; ".join(reasons)


def stale_worker_findings(state_root: Path, plugin_root: Path) -> list[str]:
    """Report live workers whose identity differs from this tree.

    A worker is stale when its recorded digest, pin or plugin root differs from
    the current tree's (a pin change that does not alter hooks/** is still a
    different contract). Dead pids, reused pids and records whose process cannot
    be tied to the recorded socket are ignored; unreadable tree identity raises
    TreeUnstableError for the doctor to report.
    """
    current = identity_payload(plugin_root)
    findings: list[str] = []
    for record in worker_records(state_root):
        finding = _stale_finding_for_record(record, current)
        if finding is not None:
            findings.append(finding)
    return findings


def stale_findings_for_socket(
    socket_path: Path,
    plugin_root: Path,
    *,
    state_root: Path | None = None,
) -> list[str]:
    """Report a stale live worker for one explicit socket path (e.g. custom ``warmSocket``).

    Skips ``*.sock`` sockets inside ``<state_root>/<WORKER_DIR>`` when
    ``state_root`` is supplied (already covered by :func:`stale_worker_findings`),
    while still inspecting non-``.sock`` custom sockets under that directory
    (R17-N1). Enforces the exact same bounded symlink-safe file read,
    ``MAX_PID`` guard, and PID-reuse command-line ownership check as
    :func:`stale_worker_findings`.
    """
    rec_path = identity_record_path(socket_path)
    if state_root is not None:
        try:
            if (
                rec_path.parent.resolve() == (Path(state_root) / WORKER_DIR).resolve()
                and rec_path.name.endswith(".sock.identity.json")
            ):
                return []
        except (OSError, RuntimeError):
            pass
    try:
        opened = read_regular_file(rec_path, max_bytes=WORKER_RECORD_MAX_BYTES)
    except (RecordReadError, OSError):
        return []
    if opened is None:
        return []
    raw, _ = opened
    try:
        record = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return []
    if not isinstance(record, dict):
        return []
    current = identity_payload(plugin_root)
    finding = _stale_finding_for_record(
        record, current, fallback_socket=str(socket_path)
    )
    return [finding] if finding is not None else []


def worker_identity_limit() -> str:
    """The honest limit of both the digest and the doctor check."""
    return (
        "worker identity covers <plugin root>/hooks/** (hooks.json and the shared "
        "modules): a gate whose behaviour changes from an input outside that tree "
        "(environment read, adapter code, the installed package) is not visible to "
        "it. The identity is a point-in-time observation: the worker captures it "
        "before importing and re-checks after, and a tree that moves after the "
        "record is written is served until the next request notices. The doctor "
        "sees identity records under its own resolved state root "
        f"(<state root>/{WORKER_DIR}/*.sock.identity.json); a worker started under a "
        "different PACT_HOME is out of view, a caller-configured socket path is "
        "recorded but its namespace is the caller's, and pid ownership is checked "
        "through the recorded socket in a non-truncating command source (procfs or "
        "wide ps): a truncated or absent command is treated as owned and reported, "
        "never as reuse, and liveness is the fallback where no command can be read."
    )


__all__ = [
    "WORKER_DIR",
    "TreeUnstableError",
    "clear_cache",
    "digest_of",
    "identity_payload",
    "identity_record_path",
    "pin_identity",
    "pin_label",
    "remove_identity_record",
    "stale_findings_for_socket",
    "stale_worker_findings",
    "tree_digest",
    "tree_stamp",
    "worker_identity_limit",
    "worker_records",
    "write_identity_record",
]
