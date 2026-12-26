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
import re
import secrets
import stat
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


class PrivateDirError(PactHarnessError):
    """A worker private directory is not a real, current-user-owned directory."""


def _scrub_surrogates(text: str) -> str:
    """Replace lone UTF-16 surrogates (``U+D800..U+DFFF``) with ``U+FFFD`` (module-local)."""
    if not any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        return text
    return "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text)


def _scrub_json_surrogates(value: Any) -> Any:
    """Recursively replace lone UTF-16 surrogates in JSON payloads with ``U+FFFD`` (module-local)."""
    if isinstance(value, str):
        return _scrub_surrogates(value)
    if isinstance(value, Mapping):
        return {
            (_scrub_surrogates(k) if isinstance(k, str) else k): _scrub_json_surrogates(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_json_surrogates(item) for item in value]
    if isinstance(value, tuple):
        return [_scrub_json_surrogates(item) for item in value]
    return value


def _private_dir_error(path: Path, reason: str, cause: BaseException | None = None) -> PrivateDirError:
    error = PrivateDirError(
        f"pact-harness: unsafe private directory {_scrub_surrogates(str(path))}: {_scrub_surrogates(reason)}"
    )
    if cause is not None:
        error.__cause__ = cause
    return error


def _validate_private_dir_fd(path: Path, expected_uid: int) -> None:
    """Open one already-lstat-validated directory and make its mode exactly 0700.

    Callers have established that the path is a non-symlink directory owned by
    the current user. chmod by path first recovers a restrictive (even 0000)
    inherited mode; the no-follow directory descriptor then pins the inode whose
    owner, type and resulting mode are verified.
    """
    try:
        os.chmod(path, 0o700)
        flags = os.O_RDONLY
        flags |= getattr(os, "O_DIRECTORY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_CLOEXEC", 0)
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode):
                raise _private_dir_error(path, "not a directory")
            if info.st_uid != expected_uid:
                raise _private_dir_error(path, "directory is owned by another user")
            os.fchmod(fd, 0o700)
            info = os.fstat(fd)
            if stat.S_IMODE(info.st_mode) != 0o700:
                raise _private_dir_error(path, "could not establish mode 0700")
        finally:
            os.close(fd)
    except PrivateDirError:
        raise
    except (OSError, ValueError) as exc:
        raise _private_dir_error(path, str(exc), exc) from exc


def _validate_existing_private_dir_fd(path: Path, expected_uid: int) -> None:
    """Validate an existing final directory at exact 0700 without chmod."""
    def refuse_mode(mode: int) -> PrivateDirError:
        actual = stat.S_IMODE(mode)
        return _private_dir_error(
            path,
            f"existing directory is not private (mode {actual:04o}, expected 0700); "
            "refusing to chmod it; choose or create a private directory with mode 0700",
        )

    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise _private_dir_error(path, "not a real directory")
        if st.st_uid != expected_uid:
            raise _private_dir_error(path, "directory is owned by another user")
        if stat.S_IMODE(st.st_mode) != 0o700:
            raise refuse_mode(st.st_mode)
        flags = os.O_RDONLY
        flags |= getattr(os, "O_DIRECTORY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        flags |= getattr(os, "O_CLOEXEC", 0)
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISDIR(info.st_mode):
                raise _private_dir_error(path, "not a directory")
            if info.st_uid != expected_uid:
                raise _private_dir_error(path, "directory is owned by another user")
            if stat.S_IMODE(info.st_mode) != 0o700:
                raise refuse_mode(info.st_mode)
        finally:
            os.close(fd)
    except PrivateDirError:
        raise
    except (OSError, ValueError) as exc:
        raise _private_dir_error(path, str(exc), exc) from exc


def _resolve_reject_eloop(candidate: Path) -> Path:
    """Resolve ``candidate`` while failing closed on symlink loops across Python 3.12-3.14."""
    try:
        return candidate.resolve(strict=True)
    except FileNotFoundError:
        resolved = candidate.resolve(strict=False)
        if hasattr(os.path, "ALLOW_MISSING"):
            return Path(os.path.realpath(resolved, strict=os.path.ALLOW_MISSING))
        return resolved


def _has_relative_dot_segment(raw_text: str) -> bool:
    """Return True when ``raw_text`` contains any raw ``.`` or ``..`` path segment."""
    normalized = raw_text
    if os.sep and os.sep != "/":
        normalized = normalized.replace(os.sep, "/")
    if os.altsep and os.altsep != "/":
        normalized = normalized.replace(os.altsep, "/")
    return any(seg in (".", "..") for seg in normalized.split("/"))


def ensure_private_dir(path: Path, *, strict_existing: bool = False) -> Path:
    """Create or validate a private worker directory and return its real path.

    Missing components are created one at a time and set to mode 0700
    explicitly, independent of the process umask. Every visited component is
    lstat'ed and must be a real directory: symlinks are refused, except for
    root-owned platform alias ancestors (for example /tmp or /var on macOS),
    which are canonicalised once and are never chmod'd. Existing owned
    intermediate directories are left at their existing mode; newly created
    components and the final directory are set exactly to 0700. By default
    (adapter-owned paths) an existing final directory is repaired to exactly
    0700. With strict_existing=True (operator-configured paths) an existing
    final directory is never chmod'd: it must already be real, owned by the
    current effective uid and mode 0700, else PrivateDirError explains how to
    choose or create a private directory. Missing components are still created
    0700 independent of umask. The final directory must be real, owned and
    non-symlink in both modes.
    """
    if not isinstance(strict_existing, bool):
        raise TypeError("strict_existing must be a bool")
    try:
        raw = os.fspath(path)
    except TypeError as exc:
        raise _private_dir_error(Path(str(path)), "path is not representable", exc) from exc
    if not isinstance(raw, str) or not raw:
        raise _private_dir_error(Path(str(path)), "empty or non-text path")
    if "\x00" in raw or any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw):
        raise _private_dir_error(
            Path(_scrub_surrogates(raw)),
            "path must not contain NUL or lone UTF-16 surrogate characters",
        )
    if raw != "." and _has_relative_dot_segment(raw):
        raise _private_dir_error(
            Path(raw),
            "path must not contain relative '.' or '..' segments",
        )
    try:
        abs_raw = os.path.abspath(raw)
    except (OSError, ValueError) as exc:
        raise _private_dir_error(Path(_scrub_surrogates(raw)), str(exc), exc) from exc
    if "\x00" in abs_raw or any(0xD800 <= ord(ch) <= 0xDFFF for ch in abs_raw):
        raise _private_dir_error(
            Path(_scrub_surrogates(abs_raw)),
            "path must not contain NUL or lone UTF-16 surrogate characters",
        )
    target = Path(abs_raw)
    if target.anchor != os.sep:
        raise _private_dir_error(target, "expected an absolute POSIX path")
    euid = os.geteuid()
    parts = target.parts[1:]
    if not parts:
        # "/" itself is never an adapter-owned private directory.
        raise _private_dir_error(target, "refusing the filesystem root as a private directory")
    cur = Path(os.sep)
    index = 0
    while index < len(parts):
        name = parts[index]
        candidate = cur / name
        is_final = index == len(parts) - 1
        created = False
        try:
            st = os.lstat(candidate)
        except FileNotFoundError:
            try:
                os.mkdir(candidate, 0o700)
                created = True
                st = os.lstat(candidate)
            except FileExistsError:
                try:
                    st = os.lstat(candidate)
                except (OSError, ValueError) as exc:
                    raise _private_dir_error(candidate, str(exc), exc) from exc
            except (OSError, ValueError) as exc:
                raise _private_dir_error(candidate, str(exc), exc) from exc
        except (OSError, ValueError) as exc:
            raise _private_dir_error(candidate, str(exc), exc) from exc

        if stat.S_ISLNK(st.st_mode):
            # Only a root-owned platform alias ancestor is canonicalised, and
            # only when the current user is not root (root could create it).
            if not is_final and euid != 0 and st.st_uid == 0:
                try:
                    resolved = Path(os.path.realpath(candidate, strict=True))
                    rst = os.lstat(resolved)
                except (OSError, RuntimeError, ValueError) as exc:
                    raise _private_dir_error(candidate, "unresolvable platform alias", exc) from exc
                if stat.S_ISLNK(rst.st_mode) or not stat.S_ISDIR(rst.st_mode):
                    raise _private_dir_error(candidate, "platform alias does not resolve to a directory")
                if rst.st_uid not in (0, euid):
                    raise _private_dir_error(candidate, "platform alias resolves to a foreign-owned directory")
                cur = resolved
                index += 1
                continue
            raise _private_dir_error(candidate, "symlinked component refused")

        if not stat.S_ISDIR(st.st_mode):
            raise _private_dir_error(candidate, "not a directory")
        if st.st_uid != euid:
            # Root-owned system ancestors are traversed read-only; the final
            # directory and every adapter-owned component must be ours.
            if not is_final and st.st_uid == 0:
                index += 1
                cur = candidate
                continue
            raise _private_dir_error(candidate, "directory is owned by another user")

        if created:
            _validate_private_dir_fd(candidate, euid)
        elif is_final:
            try:
                if os.path.realpath(candidate, strict=True) != str(candidate):
                    raise _private_dir_error(candidate, "directory realpath differs from the validated path")
            except PrivateDirError:
                raise
            except (OSError, ValueError) as exc:
                raise _private_dir_error(candidate, str(exc), exc) from exc
            if strict_existing:
                _validate_existing_private_dir_fd(candidate, euid)
            else:
                _validate_private_dir_fd(candidate, euid)
        else:
            # Existing intermediate owned directories are realpath-checked but
            # not chmod'd (they may be shared parents such as the user's home).
            try:
                if os.path.realpath(candidate, strict=True) != str(candidate):
                    raise _private_dir_error(candidate, "intermediate realpath differs from the validated path")
            except PrivateDirError:
                raise
            except (OSError, ValueError) as exc:
                raise _private_dir_error(candidate, str(exc), exc) from exc
        cur = candidate
        index += 1

    final = cur
    try:
        fst = os.lstat(final)
    except (OSError, ValueError) as exc:
        raise _private_dir_error(final, str(exc), exc) from exc
    if not stat.S_ISDIR(fst.st_mode) or stat.S_ISLNK(fst.st_mode) or fst.st_uid != euid:
        raise _private_dir_error(final, "final directory is not a private owned directory")
    if stat.S_IMODE(fst.st_mode) != 0o700:
        raise _private_dir_error(final, "private directory mode was not established")
    try:
        resolved_final = os.path.realpath(final, strict=True)
    except (OSError, ValueError) as exc:
        raise _private_dir_error(final, str(exc), exc) from exc
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in resolved_final):
        raise _private_dir_error(
            Path(_scrub_surrogates(resolved_final)),
            "resolved path must not contain lone UTF-16 surrogate characters",
        )
    return Path(resolved_final)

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
        return _resolve_reject_eloop(Path(plugin_root))
    except (OSError, RuntimeError, ValueError) as exc:
        raise TreeUnstableError(f"cannot resolve plugin root {plugin_root}: {exc}") from exc


def tree_stamp(plugin_root: Path) -> tuple[tuple[str, int, int], ...]:
    """The cheap identity check: every hooks file's path, size and mtime."""
    root = _resolve_plugin_root(plugin_root)
    stamp: list[tuple[str, int, int]] = []
    for relative, path in _entries(root):
        try:
            info = path.stat()
        except OSError as exc:
            # A tree vanishing under the check is a change, never a stable tree.
            raise TreeUnstableError(f"cannot stat {relative}: {exc}") from exc
        stamp.append((relative, info.st_size, info.st_mtime_ns))
    return tuple(stamp)


def digest_of(plugin_root: Path) -> str:
    """Hash the tree's content. Callers use tree_digest, not this per call."""
    root = _resolve_plugin_root(plugin_root)
    hasher = hashlib.sha256()
    for relative, path in _entries(root):
        try:
            info = path.stat()
            content = path.read_bytes()
        except OSError as exc:
            # Unreadable is a change, not a stable tree: fail the observation.
            raise TreeUnstableError(f"cannot read {relative}: {exc}") from exc
        try:
            relative_bytes = os.fsencode(relative)
        except UnicodeEncodeError as exc:
            raise TreeUnstableError(
                f"cannot encode relative path {relative!r}: {exc}"
            ) from exc
        hasher.update(relative_bytes)
        hasher.update(b"\0")
        hasher.update(str(info.st_size).encode("ascii"))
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
            # S3: a live writer (or symlink swap) may have replaced the path after our read.
            try:
                fresh = os.lstat(str(path))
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


_DERIVED_SOCKET_NAME = re.compile(r"dsh-[0-9]+-[0-9]+\.sock")


def _canonical_adapter_root(raw_root: Path) -> Path:
    """Resolve an operator state-root spelling to its physical directory.

    The alias itself (for example a short `/tmp` symlink in front of a long
    physical path) is allowed because it is the operator's explicit adapter
    state root. Missing suffixes beneath an existing alias retain their
    canonical prefix; dangling aliases, loops and non-directory ancestors are
    refused without creating or changing anything. An existing canonical
    root must be a real directory owned by this process's effective uid
    (root-owned or foreign existing roots are refused). When the root itself
    is missing, its nearest existing physical ancestor must be owned by this
    effective uid or by root, matching JS resolveStateRoot's platform-prefix
    policy; foreign ancestors are refused before any directory is created.
    """
    cursor = raw_root
    missing: list[str] = []
    while True:
        try:
            os.lstat(cursor)
        except FileNotFoundError:
            if cursor.parent == cursor:
                raise _private_dir_error(raw_root, "cannot locate an existing state-root ancestor")
            missing.insert(0, cursor.name)
            cursor = cursor.parent
            continue
        except (OSError, ValueError) as exc:
            raise _private_dir_error(raw_root, f"state-root ancestor cannot be inspected: {exc}", exc) from exc
        break
    try:
        physical = Path(os.path.realpath(cursor, strict=True))
        resolved_info = os.lstat(physical)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _private_dir_error(raw_root, "state-root alias cannot be resolved to an existing directory", exc) from exc
    if stat.S_ISLNK(resolved_info.st_mode) or not stat.S_ISDIR(resolved_info.st_mode):
        raise _private_dir_error(raw_root, "state-root alias does not resolve to a directory")
    if physical == Path(physical.anchor):
        raise _private_dir_error(raw_root, "refusing the filesystem root as an adapter state root")
    euid = os.geteuid()
    if missing:
        if resolved_info.st_uid not in (euid, 0):
            raise _private_dir_error(physical, "state-root ancestor is not owned by the current user or root")
    elif resolved_info.st_uid != euid:
        raise _private_dir_error(physical, "existing adapter state root is not owned by the current user")
    resolved = physical.joinpath(*missing) if missing else physical
    return resolved


def ensure_adapter_socket_parent(socket_path: Path, adapter_state_root: Path | str) -> Path:
    """Validate the opt-in HarnessWorker default socket parent; return its canonical path.

    This is an explicit adapter-owned trust mode, not a relaxation of generic
    private-directory validation. The raw socket must be exactly
    ``<raw state root>/pact-harness/dsh-<pid>-<counter>.sock``. The raw root
    may be an operator-controlled short alias (for example to keep bind()
    within AF_UNIX's sun_path limit), while the existing physical
    ``pact-harness`` leaf must already be a real, current-user-owned 0700
    directory. It is never repaired or chmod'd here. Missing directories are
    created 0700 only beneath the resolved physical prefix. The original raw
    spelling remains the caller's bind and identity-record spelling.

    This is a point-in-time pathname check for cooperating same-UID agents,
    not privilege separation: without openat2-style resolution there is no
    atomic guarantee against a concurrent same-UID rename between validation
    and bind/write. Callers therefore revalidate before sensitive steps.
    """
    try:
        raw_socket_text = os.fspath(socket_path)
        raw_root_text = os.fspath(adapter_state_root)
    except TypeError as exc:
        raise _private_dir_error(Path(str(socket_path)), "socket path or adapter state root is not representable", exc) from exc
    if not isinstance(raw_socket_text, str) or not raw_socket_text or not isinstance(raw_root_text, str) or not raw_root_text:
        raise _private_dir_error(Path(str(socket_path)), "socket path and adapter state root must be non-empty text")
    for raw_text in (raw_socket_text, raw_root_text):
        if "\x00" in raw_text or any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_text):
            raise _private_dir_error(
                Path(_scrub_surrogates(raw_text)),
                "path must not contain NUL or lone UTF-16 surrogate characters",
            )
        if _has_relative_dot_segment(raw_text):
            raise _private_dir_error(
                Path(raw_text),
                "path must not contain relative '.' or '..' segments",
            )
    try:
        abs_socket_text = os.path.abspath(raw_socket_text)
        abs_root_text = os.path.abspath(raw_root_text)
    except (OSError, ValueError) as exc:
        raise _private_dir_error(Path(_scrub_surrogates(raw_socket_text)), str(exc), exc) from exc
    for abs_text in (abs_socket_text, abs_root_text):
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in abs_text):
            raise _private_dir_error(
                Path(_scrub_surrogates(abs_text)),
                "path must not contain lone UTF-16 surrogate characters",
            )
    raw_socket = Path(abs_socket_text)
    raw_root = Path(abs_root_text)
    raw_parent = raw_root / WORKER_DIR
    if raw_socket.parent != raw_parent or _DERIVED_SOCKET_NAME.fullmatch(raw_socket.name) is None:
        raise _private_dir_error(raw_socket, "refusing a socket outside the derived adapter-owned pact-harness path")
    canonical_root = _canonical_adapter_root(raw_root)
    if canonical_root == Path(canonical_root.anchor):
        raise _private_dir_error(raw_root, "refusing the filesystem root as an adapter state root")
    expected_parent = canonical_root / WORKER_DIR
    canonical_parent = ensure_private_dir(expected_parent, strict_existing=True)
    if canonical_parent != expected_parent:
        raise _private_dir_error(raw_parent, "physical socket parent does not match the resolved adapter state root")
    try:
        observed_parent = Path(os.path.realpath(raw_parent, strict=True))
    except (OSError, RuntimeError, ValueError) as exc:
        raise _private_dir_error(raw_parent, "raw socket parent cannot be resolved", exc) from exc
    if observed_parent != canonical_parent:
        raise _private_dir_error(raw_parent, "raw socket parent does not resolve to the validated private directory")
    return canonical_parent


def write_identity_record(
    socket_path: Path,
    plugin_root: Path,
    *,
    identity: Mapping[str, Any] | None = None,
    strict_parent: bool = False,
    adapter_state_root: Path | str | None = None,
    expected_parent: Path | None = None,
) -> Path:
    """Record this process's identity for the doctor to compare later.

    Serve passes the identity it validated after the import (its stamp was
    taken before it and re-checked after), so the record describes the tree the
    worker actually imported rather than a second, later read. With the
    explicit ``adapter_state_root`` opt-in, the canonical adapter-owned parent
    is revalidated before any dead-record pruning or temporary creation (and
    checked against ``expected_parent`` when supplied); ordinary callers keep
    ``strict_parent`` validation unchanged.
    """
    if expected_parent is not None and adapter_state_root is None:
        raise TypeError("expected_parent requires adapter_state_root")
    try:
        raw_socket_text = os.fspath(socket_path)
    except TypeError as exc:
        raise _private_dir_error(
            Path(str(socket_path)), "socket path is not representable", exc
        ) from exc
    if not isinstance(raw_socket_text, str) or not raw_socket_text:
        raise _private_dir_error(Path(str(socket_path)), "socket path must be non-empty text")
    if "\x00" in raw_socket_text or any(0xD800 <= ord(ch) <= 0xDFFF for ch in raw_socket_text):
        raise _private_dir_error(
            Path(_scrub_surrogates(raw_socket_text)),
            "path must not contain NUL or lone UTF-16 surrogate characters",
        )
    if _has_relative_dot_segment(raw_socket_text):
        raise _private_dir_error(
            Path(raw_socket_text),
            "path must not contain relative '.' or '..' segments",
        )
    validated_parent: Path | None = None
    if adapter_state_root is not None:
        validated_parent = ensure_adapter_socket_parent(socket_path, adapter_state_root)
        if expected_parent is not None and validated_parent != expected_parent:
            raise _private_dir_error(Path(str(socket_path)), "adapter socket parent changed after validation")
    payload = dict(identity) if identity is not None else identity_payload(plugin_root)
    payload.update(
        {
            "pid": os.getpid(),
            "socket": str(socket_path),
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )
    path = identity_record_path(socket_path)
    # Validate the private parent before creating any temp in it. Adapter-owned
    # callers revalidate the canonical socket parent explicitly above; ordinary
    # callers keep the legacy repair default, while operator-configured paths
    # opt in to strict validation that never chmods an existing directory.
    if adapter_state_root is not None:
        canonical_parent = ensure_adapter_socket_parent(socket_path, adapter_state_root)
        if validated_parent is not None and canonical_parent != validated_parent:
            raise _private_dir_error(path.parent, "adapter socket parent changed before writing the identity record")
    else:
        canonical_parent = ensure_private_dir(path.parent, strict_existing=strict_parent)
    target_path = canonical_parent / path.name
    # A SIGKILLed worker cannot remove its own record; reap dead siblings now.
    _prune_dead_identity_records(canonical_parent / Path(socket_path).name)
    safe_payload = _scrub_json_surrogates(payload)
    data = (json.dumps(safe_payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    euid = os.geteuid()
    base_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    base_flags |= getattr(os, "O_NOFOLLOW", 0)
    base_flags |= getattr(os, "O_CLOEXEC", 0)
    temporary: Path | None = None
    fd: int | None = None
    for _attempt in range(32):
        candidate = canonical_parent / f"{path.name}.tmp-{os.getpid()}-{secrets.token_hex(8)}"
        try:
            fd = os.open(candidate, base_flags, 0o600)
            temporary = candidate
            break
        except FileExistsError:
            continue
        except (OSError, ValueError) as exc:
            raise _private_dir_error(candidate, f"cannot create identity temp: {exc}", exc) from exc
    if fd is None or temporary is None:
        raise PrivateDirError("pact-harness: could not allocate a unique identity temp file")
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise _private_dir_error(temporary, "identity temp is not a regular file")
        if info.st_uid != euid:
            raise _private_dir_error(temporary, "identity temp is owned by another user")
        os.fchmod(fd, 0o600)
        info = os.fstat(fd)
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise _private_dir_error(temporary, "could not establish identity temp mode 0600")
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError("short write of identity record")
            view = view[written:]
        os.fsync(fd)
        os.close(fd)
        fd = None
        os.replace(temporary, target_path)
        temporary = None
    except BaseException:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if temporary is not None:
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


def pid_owns_record(record: Mapping[str, Any]) -> bool:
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


_DEFAULT_PID_OWNS_RECORD = pid_owns_record
#: Backward-compatible alias for callers/tests referencing the private name.
_pid_owns_record = pid_owns_record


def _short_digest(value: Any) -> str:
    return value[:12] if isinstance(value, str) and value else "unreadable"


def _stale_finding_for_record(
    record: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    fallback_socket: str = "unknown socket",
) -> str | None:
    """Inspect one identity record against ``current``; return a finding or None.

    Enforces ``pid_owns_record`` (which checks ``MAX_PID`` to prevent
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
    owner_check = (
        _pid_owns_record
        if pid_owns_record is _DEFAULT_PID_OWNS_RECORD
        and _pid_owns_record is not _DEFAULT_PID_OWNS_RECORD
        else pid_owns_record
    )
    if not owner_check(ownership_record):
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
            resolved_rec_parent = _resolve_reject_eloop(rec_path.parent)
            resolved_worker_dir = _resolve_reject_eloop(Path(state_root) / WORKER_DIR)
            if (
                resolved_rec_parent == resolved_worker_dir
                and rec_path.name.endswith(".sock.identity.json")
            ):
                return []
        except (OSError, RuntimeError, ValueError):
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
    "PrivateDirError",
    "TreeUnstableError",
    "clear_cache",
    "digest_of",
    "ensure_adapter_socket_parent",
    "ensure_private_dir",
    "identity_payload",
    "identity_record_path",
    "pid_owns_record",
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
