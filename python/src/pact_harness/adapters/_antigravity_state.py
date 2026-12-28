"""Symlink-safe dir_fd state I/O, locking, pending queues, activation, and shadow logging.

Location: python/src/pact_harness/adapters/_antigravity_state.py
Summary: Implements anchored O_NOFOLLOW directory traversal, exclusive flock
         primitives, atomic JSON state writes, line-accurate pending advisory
         queues with post-stdout-flush ack callbacks, activation records, and
         bounded shadow decision logging.
Used by: adapters/_antigravity_roles.py, adapters/_antigravity_team.py,
         adapters/_antigravity_warm.py, and adapters/antigravity_bridge.py.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import stat
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence, TextIO

try:
    import fcntl
except ImportError:  # pragma: no cover -- non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

from ..paths import is_symlink_strict
from ..runtime.decode import (
    CONTEXT_MAX_CHARS,
    SYSTEM_MESSAGE_MAX_CHARS,
    sanitize_directive_text,
)
from ._antigravity_config import (
    ACTIVATION_FILENAME,
    BridgeConfig,
    MAX_CONFIG_BYTES,
    MAX_PENDING_QUEUE_FILE_BYTES,
    MAX_QUEUE_BYTES,
    MAX_QUEUE_STEPS,
    MAX_SHADOW_LOG_BYTES,
    PENDING_LOCK_FILENAME,
    PENDING_PREFIX,
    SHADOW_LOG_FILENAME,
    UnsafeStatePathError,
    _OS_ROOT_SYMLINKS,
    _QUEUE_STREAM_CHUNK_BYTES,
    _assert_no_dot_segments,
    _is_cwd_or_home,
    _open_read_regular_safe,
    _redact_shadow_reason,
    _resolve_override,
    _role_session_key,
    _scrub_json_surrogates,
    _stderr_log,
    _utc_now_iso,
)


# ─── Symlink-safe & locked state I/O ─────────────────────────────────────────


def harness_state_dir(state_root: Path) -> Path:
    """Directory holding bridge-owned files under the state root."""
    return Path(state_root) / "pact-harness"


def _dir_open_flags() -> int:
    return (
        os.O_RDONLY
        | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _path_is_lexically_under(path: Path, anchor: Path) -> tuple[bool, tuple[str, ...]]:
    _assert_no_dot_segments(path, label="state directory")
    _assert_no_dot_segments(anchor, label="state root")
    try:
        rel = path.relative_to(anchor)
        return True, rel.parts
    except ValueError:
        return False, ()


def _assert_not_symlink_strict(path: Path, label: str) -> None:
    """Refuse symlinked or unreadable ``path`` consistently across Python 3.12-3.14+ (R114-SEC-L1)."""
    try:
        is_sym = is_symlink_strict(path)
    except (OSError, ValueError) as exc:
        raise UnsafeStatePathError(f"refusing unreadable {label} {path}: {exc}") from exc
    if is_sym:
        raise UnsafeStatePathError(f"refusing symlinked {label}: {path}")


def _resolve_os_root_prefix(target: Path) -> tuple[Path, tuple[str, ...]]:
    """Resolve OS-standard root symlinks (/var/run, macOS /tmp, /var, /etc) for unanchored paths."""
    if not target.is_absolute():
        return Path("."), target.parts
    for os_link in _resolve_override("_OS_ROOT_SYMLINKS", _OS_ROOT_SYMLINKS, _ORIG_OS_ROOT_SYMLINKS):
        if target == os_link or os_link in target.parents:
            try:
                os_link_is_sym = is_symlink_strict(os_link)
            except (OSError, ValueError):
                continue
            if os_link_is_sym:
                try:
                    return os_link.resolve(), target.relative_to(os_link).parts
                except (OSError, RuntimeError):
                    continue
    return Path(target.anchor), target.parts[1:]


def _assert_no_special_mode_bits(mode: int, label: str, path: Path) -> None:
    """Refuse sticky/setgid/setuid (``0o7000``) bits on pre-existing private dirs (R27-S2)."""
    if (mode & 0o7000) != 0:
        if mode & stat.S_ISVTX:
            raise UnsafeStatePathError(
                f"refusing sticky {label} mode {oct(mode)}: {path}"
            )
        raise UnsafeStatePathError(
            f"refusing {label} with special mode bits {oct(mode)}: {path}"
        )


def _assert_safe_regular_state_file(
    st: os.stat_result,
    label: str,
    path: Path,
    *,
    strict_mode: bool = False,
) -> None:
    """Refuse symlinked, non-regular, foreign-UID, special-bit, or overly permissive state files (R29-B1 / R33-S5)."""
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeStatePathError(f"refusing symlinked {label}: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeStatePathError(f"refusing non-regular {label}: {path}")
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        raise UnsafeStatePathError(f"refusing {label} owned by uid {st.st_uid}: {path}")
    file_mode = stat.S_IMODE(st.st_mode)
    _assert_no_special_mode_bits(file_mode, label, path)
    if strict_mode:
        if (file_mode & 0o077) != 0:
            raise UnsafeStatePathError(
                f"refusing overly permissive {label} mode {oct(file_mode)}: {path}"
            )
    elif (file_mode & 0o022) != 0:
        raise UnsafeStatePathError(
            f"refusing overly permissive group/world-writable {label} mode {oct(file_mode)}: {path}"
        )


def _validate_existing_anchored_dir(
    cur_fd: int,
    cur_st: os.stat_result,
    cur_path: Path,
    *,
    create: bool,
    allow_tighten_preexisting: bool,
    allow_legacy_read_exec_roots: frozenset[str],
    dedicated_root: str | None,
    strict_leaf_name_for_legacy_read: bool,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> None:
    """Validate (and when permitted on create=True, tighten) an existing anchored state dir (R28-B1 / R29-B1)."""
    cur_mode = stat.S_IMODE(cur_st.st_mode)
    if hasattr(os, "geteuid") and cur_st.st_uid != os.geteuid():
        raise UnsafeStatePathError(
            f"refusing state directory owned by uid {cur_st.st_uid}: {cur_path}"
        )
    _assert_no_special_mode_bits(cur_mode, "state directory", cur_path)
    if (cur_mode & 0o022) != 0:
        raise UnsafeStatePathError(
            f"refusing overly permissive group/world-writable state directory mode {oct(cur_mode)}: {cur_path}"
        )
    if (cur_mode & 0o077) == 0:
        return
    if _is_cwd_or_home(cur_path, env=env, home=home):
        raise UnsafeStatePathError(
            f"refusing overly permissive state directory (CWD or HOME) mode {oct(cur_mode)}: {cur_path}"
        )
    if create:
        if not (allow_tighten_preexisting and dedicated_root is not None):
            raise UnsafeStatePathError(
                f"refusing overly permissive state directory mode {oct(cur_mode)}: {cur_path}"
            )
        os.fchmod(cur_fd, 0o700)
        post_st = os.fstat(cur_fd)
        if stat.S_IMODE(post_st.st_mode) != 0o700:
            raise UnsafeStatePathError(
                f"unable to secure state directory to 0700: {cur_path}"
            )
        return
    if (
        dedicated_root is not None
        and dedicated_root in allow_legacy_read_exec_roots
        and (not strict_leaf_name_for_legacy_read or cur_path.name == dedicated_root)
    ):
        return
    raise UnsafeStatePathError(
        f"refusing overly permissive state directory mode {oct(cur_mode)}: {cur_path}"
    )


def _open_safe_dir_fd(
    directory: Path,
    *,
    anchor: Path | None = None,
    create: bool,
    created_leaf: list[bool] | None = None,
    allow_tighten_preexisting: bool = True,
    allow_legacy_read_exec_roots: frozenset[str] = frozenset(),
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> int | None:
    """Open (and optionally create) ``directory`` via component-by-component O_DIRECTORY|O_NOFOLLOW walk.

    Returns an open directory file descriptor on success, or ``None`` when
    ``create=False`` and the directory (or an ancestor) does not exist.
    Rejects ``.``/``..`` segments, symlinks, and non-directories at every
    component before any mkdir/chmod runs. In unanchored mode (``anchor=None``),
    only newly created directories are ``fchmod(0o700)``'d so shared system
    directories like ``/tmp`` are never modified.

    Boundary in anchored create mode (``anchor is not None`` and ``create=True``,
    R115-COD-S2): ``os.mkdir(str(start), 0o700)`` runs first to preserve
    single-hop existing mount-level symlink parents above ``start`` (such as a
    symlinked ``$HOME`` when creating ``~/.pact``, matching
    ``_warm_socket_parent_anchor()``'s contract), while ``start`` itself and
    every descendant below ``start`` must never be symlinks. Whenever
    ``start.parent`` is missing (``FileNotFoundError``), creation falls back to
    a strict recursive unanchored ``_open_safe_dir_fd(start.parent, anchor=None,
    create=True)`` walk plus ``os.mkdir(start.name, 0o700, dir_fd=parent_fd)``
    so untrusted multi-hop symlink ancestors are never blindly created through
    (only ``_OS_ROOT_SYMLINKS`` prefixes are resolved).
    """
    _assert_no_dot_segments(directory, label="state directory")
    target = Path(directory)
    if anchor is not None:
        _assert_no_dot_segments(anchor, label="state root")

    os_root_symlinks = _resolve_override(
        "_OS_ROOT_SYMLINKS", _OS_ROOT_SYMLINKS, _ORIG_OS_ROOT_SYMLINKS
    )
    if not (anchor is None and target in os_root_symlinks):
        _assert_not_symlink_strict(target, "state directory")

    dir_flags = _dir_open_flags()
    anchored = False
    rel_parts: tuple[str, ...] = ()
    start: Path

    if anchor is not None:
        base = Path(anchor)
        _assert_not_symlink_strict(base, "state root")
        is_under, rel_parts = _path_is_lexically_under(target, base)
        if is_under:
            anchored = True
            start = base
        else:
            start, rel_parts = _resolve_os_root_prefix(target)
    else:
        start, rel_parts = _resolve_os_root_prefix(target)

    created_start = False
    if anchored and create:
        try:
            os.mkdir(str(start), 0o700)
            created_start = True
        except FileExistsError:
            created_start = False
        except FileNotFoundError:
            if start.parent == start or str(start.parent) in ("", "."):
                raise
            parent_fd = _open_safe_dir_fd(
                start.parent,
                anchor=None,
                create=True,
                env=env,
                home=home,
            )
            if parent_fd is None:
                raise UnsafeStatePathError(
                    f"unable to create parent directory for state root: {start}"
                )
            try:
                try:
                    os.mkdir(start.name, 0o700, dir_fd=parent_fd)
                    created_start = True
                except FileExistsError:
                    created_start = False
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state root: {start}"
                        ) from exc
                    raise
            finally:
                os.close(parent_fd)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise UnsafeStatePathError(f"refusing unsafe state root: {start}") from exc
            raise
        _assert_not_symlink_strict(start, "state root")

    try:
        cur_fd = os.open(str(start), dir_flags)
    except FileNotFoundError:
        if not create:
            return None
        raise
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            label = f"state root: {start}" if anchored else f"state directory: {target}"
            raise UnsafeStatePathError(f"refusing unsafe {label}") from exc
        raise

    try:
        start_st = os.fstat(cur_fd)
        if not stat.S_ISDIR(start_st.st_mode):
            raise UnsafeStatePathError(
                f"state path is not a directory: {start if anchored else target}"
            )
        leaf_created = created_start
        if anchored and not rel_parts:
            if create and created_start:
                os.fchmod(cur_fd, 0o700)
                if stat.S_IMODE(os.fstat(cur_fd).st_mode) != 0o700:
                    raise UnsafeStatePathError(
                        f"unable to secure state directory to 0700: {start}"
                    )
            else:
                start_dedicated = (
                    "pact-harness"
                    if (start.name == "pact-harness" and start != Path("."))
                    else None
                )
                _validate_existing_anchored_dir(
                    cur_fd,
                    start_st,
                    start,
                    create=create,
                    allow_tighten_preexisting=allow_tighten_preexisting,
                    allow_legacy_read_exec_roots=allow_legacy_read_exec_roots,
                    dedicated_root=start_dedicated,
                    strict_leaf_name_for_legacy_read=True,
                    env=env,
                    home=home,
                )

        cur_path = start
        for part in rel_parts:
            created = False
            if create and anchored:
                try:
                    os.mkdir(part, 0o700, dir_fd=cur_fd)
                    created = True
                except FileExistsError:
                    pass
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise
            elif create:
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except FileNotFoundError:
                    try:
                        os.mkdir(part, 0o700, dir_fd=cur_fd)
                        created = True
                    except FileExistsError:
                        pass
                    try:
                        next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                    except OSError as exc:
                        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                            raise UnsafeStatePathError(
                                f"refusing unsafe state directory component {part!r} in {target}"
                            ) from exc
                        raise
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise
            else:
                try:
                    next_fd = os.open(part, dir_flags, dir_fd=cur_fd)
                except FileNotFoundError:
                    return None
                except OSError as exc:
                    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                        raise UnsafeStatePathError(
                            f"refusing unsafe state directory component {part!r} in {target}"
                        ) from exc
                    raise

            os.close(cur_fd)
            cur_fd = next_fd
            cur_path = cur_path / part
            leaf_created = created
            cur_st = os.fstat(cur_fd)
            if not stat.S_ISDIR(cur_st.st_mode):
                raise UnsafeStatePathError(f"state path is not a directory: {cur_path}")
            if create and created:
                os.fchmod(cur_fd, 0o700)
                post_st = os.fstat(cur_fd)
                if stat.S_IMODE(post_st.st_mode) != 0o700:
                    raise UnsafeStatePathError(
                        f"unable to secure state directory to 0700: {cur_path}"
                    )
            elif anchored:
                step_dedicated = (
                    rel_parts[0]
                    if (rel_parts and rel_parts[0] in ("pact-harness", "teams"))
                    else None
                )
                _validate_existing_anchored_dir(
                    cur_fd,
                    cur_st,
                    cur_path,
                    create=create,
                    allow_tighten_preexisting=allow_tighten_preexisting,
                    allow_legacy_read_exec_roots=allow_legacy_read_exec_roots,
                    dedicated_root=step_dedicated,
                    strict_leaf_name_for_legacy_read=(step_dedicated == "pact-harness"),
                    env=env,
                    home=home,
                )

        if created_leaf is not None:
            created_leaf.append(leaf_created)
        fd_to_return = cur_fd
        cur_fd = -1
        return fd_to_return
    finally:
        if cur_fd >= 0:
            try:
                os.close(cur_fd)
            except OSError:
                pass


@contextlib.contextmanager
def _safe_dir_fd(
    directory: Path,
    *,
    anchor: Path | None = None,
    create: bool,
    created_leaf: list[bool] | None = None,
    allow_tighten_preexisting: bool = True,
    allow_legacy_read_exec_roots: frozenset[str] = frozenset(),
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Iterator[int | None]:
    """Context manager yielding an open safe ``dir_fd`` (or ``None`` when absent and ``create=False``)."""
    dir_fd = _open_safe_dir_fd(
        directory,
        anchor=anchor,
        create=create,
        created_leaf=created_leaf,
        allow_tighten_preexisting=allow_tighten_preexisting,
        allow_legacy_read_exec_roots=allow_legacy_read_exec_roots,
        env=env,
        home=home,
    )
    try:
        yield dir_fd
    finally:
        if dir_fd is not None:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _verify_existing_safe_dir(directory: Path, *, anchor: Path | None = None) -> bool:
    """Verify an existing state directory chain has no symlinks (without creating anything)."""
    with _safe_dir_fd(directory, anchor=anchor, create=False) as dir_fd:
        return dir_fd is not None


def _ensure_safe_dir(directory: Path, *, anchor: Path | None = None) -> Path:
    """Create ``directory`` (0700) safely via component-by-component O_DIRECTORY|O_NOFOLLOW walk."""
    with _safe_dir_fd(directory, anchor=anchor, create=True):
        return Path(directory)


_MAX_LOCK_ATTEMPTS = 32


@contextlib.contextmanager
def _exclusive_file_lock(
    lock_path: Path, *, dir_fd: int | None = None
) -> Iterator[None]:
    """Hold an advisory exclusive lock on a symlink-checked 0600 regular file.

    Revalidates ``(st_dev, st_ino)`` against the live directory entry after
    ``fcntl.flock()`` so concurrent unlink-and-recreate (such as rollback of a
    newly created ``.legacy-projection.lock``) never leaves a waiter holding an
    advisory lock on an unlinked inode.
    """
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    open_target = lock_path.name if dir_fd is not None else str(lock_path)
    locked_fd: int | None = None
    for _attempt in range(_MAX_LOCK_ATTEMPTS):
        if dir_fd is None:
            _assert_not_symlink_strict(lock_path, "lock file")
        try:
            fd = os.open(open_target, flags, 0o600, dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise UnsafeStatePathError(f"refusing symlinked lock file: {lock_path}") from exc
            if exc.errno in (errno.ENXIO, errno.EISDIR):
                raise UnsafeStatePathError(f"refusing non-regular lock file: {lock_path}") from exc
            raise
        keep_fd = False
        try:
            fd_stat = os.fstat(fd)
            _assert_safe_regular_state_file(fd_stat, "lock file", lock_path)
            if stat.S_IMODE(fd_stat.st_mode) != 0o600:
                os.fchmod(fd, 0o600)
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                entry_stat = (
                    os.stat(lock_path.name, dir_fd=dir_fd, follow_symlinks=False)
                    if dir_fd is not None
                    else os.stat(lock_path, follow_symlinks=False)
                )
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise UnsafeStatePathError(
                    f"unable to verify lock file {lock_path}: {exc}"
                ) from exc
            if stat.S_ISLNK(entry_stat.st_mode):
                raise UnsafeStatePathError(f"refusing symlinked lock file: {lock_path}")
            if not stat.S_ISREG(entry_stat.st_mode):
                raise UnsafeStatePathError(f"refusing non-regular lock file: {lock_path}")
            if (entry_stat.st_dev, entry_stat.st_ino) != (fd_stat.st_dev, fd_stat.st_ino):
                continue
            locked_fd = fd
            keep_fd = True
            break
        finally:
            if not keep_fd:
                if fcntl is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                try:
                    os.close(fd)
                except OSError:
                    pass
    if locked_fd is None:
        raise UnsafeStatePathError(
            f"lock file replaced repeatedly during acquisition: {lock_path}"
        )
    try:
        yield
    finally:
        if fcntl is not None:
            try:
                fcntl.flock(locked_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            os.close(locked_fd)
        except OSError:
            pass


def _open_append_safe(
    path: Path, *, dir_fd: int | None = None, label: str = "state file"
) -> int:
    """Open ``path`` for 0600 append without following symlinks, blocking on FIFOs, or laundering unsafe files (COLD-R93-B1)."""
    if dir_fd is None:
        _assert_not_symlink_strict(path, label)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    open_target = path.name if dir_fd is not None else str(path)
    try:
        fd = os.open(open_target, flags, 0o600, dir_fd=dir_fd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UnsafeStatePathError(f"refusing symlinked {label}: {path}") from exc
        if exc.errno in (errno.ENXIO, errno.EISDIR):
            raise UnsafeStatePathError(f"refusing non-regular {label}: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        _assert_safe_regular_state_file(st, label, path)
        if stat.S_IMODE(st.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return fd


def _assert_target_regular_or_missing(
    target: Path, *, dir_fd: int | None = None
) -> None:
    try:
        st = (
            os.stat(target.name, dir_fd=dir_fd, follow_symlinks=False)
            if dir_fd is not None
            else os.lstat(str(target))
        )
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeStatePathError(f"refusing symlinked state file: {target}")
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeStatePathError(f"refusing non-regular state file: {target}")


def _write_json_atomic_safe(
    target: Path,
    payload: Mapping[str, Any],
    *,
    dir_fd: int | None = None,
) -> None:
    """Atomically write a JSON object to ``target`` (mode 0600), refusing symlinks/non-regulars.

    When ``dir_fd`` is supplied, opens the temp file and executes ``os.replace``
    strictly via ``dir_fd`` so ancestor-swap TOCTOU races cannot escape the
    verified directory descriptor.
    """
    _assert_target_regular_or_missing(target, dir_fd=dir_fd)
    body = json.dumps(_scrub_json_surrogates(dict(payload)), indent=2, sort_keys=False) + "\n"
    if dir_fd is not None:
        tmp_name = f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
        handle: TextIO | None = None
        try:
            os.fchmod(fd, 0o600)
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        try:
            with handle:
                handle.write(body)
                handle.flush()
            _assert_target_regular_or_missing(target, dir_fd=dir_fd)
            os.replace(tmp_name, target.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except BaseException:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
            raise
        return

    fd, tmp_full = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_full)
    handle = None
    try:
        os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    try:
        with handle:
            handle.write(body)
            handle.flush()
        _assert_target_regular_or_missing(target)
        os.replace(tmp_path, target)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def _read_json_safe(
    path: Path,
    *,
    max_bytes: int = MAX_CONFIG_BYTES,
    dir_fd: int | None = None,
) -> dict[str, Any] | None:
    """Read a regular bounded JSON object file without following symlinks, else None."""
    if dir_fd is None:
        _assert_not_symlink_strict(path, "state file")
        try:
            os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            return None
        except (OSError, ValueError) as exc:
            raise UnsafeStatePathError(
                f"refusing unreadable state file {path}: {exc}"
            ) from exc
    try:
        raw_bytes = _open_read_regular_safe(path, max_bytes=max_bytes, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    except UnsafeStatePathError:
        raise
    except (OSError, ValueError):
        return None
    try:
        parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _validate_and_sanitize_step(raw: Any) -> dict[str, Any] | None:
    """Accept ONLY strict ``systemMessage`` steps with optional ``metadata.user_markdown``.

    Allowed shapes (verified via Probe A on agy 1.6.1):
      - ``{"systemMessage": {"systemMessage": <non-empty str>}}``
      - ``{"systemMessage": {"systemMessage": <str>, "metadata": {"user_markdown": <non-empty str>}}}``
    Any unknown outer, inner, or metadata keys are rejected.
    """
    if not isinstance(raw, Mapping) or set(raw.keys()) != {"systemMessage"}:
        return None
    inner = raw.get("systemMessage")
    if not isinstance(inner, Mapping):
        return None
    inner_keys = set(inner.keys())
    if "systemMessage" not in inner_keys or not inner_keys.issubset(
        {"systemMessage", "metadata"}
    ):
        return None
    msg = inner.get("systemMessage")
    if not isinstance(msg, str):
        return None

    if "metadata" in inner:
        metadata = inner.get("metadata")
        if not isinstance(metadata, Mapping) or set(metadata.keys()) != {"user_markdown"}:
            return None
        raw_md = metadata.get("user_markdown")
        if not isinstance(raw_md, str) or not raw_md.strip():
            return None
        cleaned_md = sanitize_directive_text(raw_md, bound=SYSTEM_MESSAGE_MAX_CHARS)
        if not cleaned_md:
            return None
        cleaned_msg = (
            sanitize_directive_text(msg, bound=CONTEXT_MAX_CHARS) if msg.strip() else ""
        )
        return {
            "systemMessage": {
                "systemMessage": cleaned_msg,
                "metadata": {"user_markdown": cleaned_md},
            }
        }

    if not msg.strip():
        return None
    cleaned = sanitize_directive_text(msg, bound=CONTEXT_MAX_CHARS)
    if not cleaned:
        return None
    return {"systemMessage": {"systemMessage": cleaned}}


def pending_queue_path(state_root: Path, session_id: str) -> Path:
    """Per-session pending PostToolUse injection file path (collision-resistant via ``_role_session_key``)."""
    safe_id = _role_session_key(session_id)
    return harness_state_dir(state_root) / f"{PENDING_PREFIX}{safe_id}.jsonl"


def _pending_queue_lock_path(state_root: Path) -> Path:
    return harness_state_dir(state_root) / PENDING_LOCK_FILENAME


def enqueue_pending_steps(
    state_root: Path,
    session_id: str,
    steps: Sequence[Mapping[str, Any]],
) -> Path | None:
    """Append sanitized protojson step objects to the session's pending queue (mode 0600).

    Synchronized with ``drain_pending_steps`` via an exclusive lock so concurrent
    hook subprocesses cannot lose steps to rename-while-open races.
    """
    validated = [
        step
        for item in steps
        if (step := _validate_and_sanitize_step(item)) is not None
    ]
    if not validated:
        return None
    state_dir = harness_state_dir(state_root)
    path = pending_queue_path(state_root, session_id)
    lock_path = _pending_queue_lock_path(state_root)
    lines = "".join(
        json.dumps(
            _scrub_json_surrogates(step), ensure_ascii=False, separators=(",", ":")
        )
        + "\n"
        for step in validated
    )
    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            fd = _open_append_safe(path, dir_fd=dir_fd, label="pending queue file")
            try:
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            with handle:
                handle.write(lines)
                handle.flush()
    return path


def _drain_pending_steps_with_ack(
    state_root: Path,
    session_id: str,
    *,
    stderr: TextIO | None = None,
) -> tuple[list[dict[str, Any]], Callable[[], None] | None]:
    """Read, validate, and sanitize queued step objects and return a deferred ack callback.

    Synchronized with ``enqueue_pending_steps`` via a shared exclusive lock,
    short-circuits without creating any lock file when no queue exists, unlinks
    0-byte queues in-lock, refuses symlinks/directories/FIFOs via open ``dir_fd``,
    enforces a per-turn drain cap (``MAX_QUEUE_BYTES`` = 256 KiB, ``MAX_QUEUE_STEPS``
    = 64 steps, preserving overflow across turns) and a retained-file cap
    (``MAX_PENDING_QUEUE_FILE_BYTES`` = 1 MiB, streaming the newest complete
    newline-delimited lines with a stderr warning if unread bytes exceed 1 MiB),
    and defers unlinking/trimming ``path.name`` until the returned ``ack_cb``
    executes (after stdout flushes in ``run_cli_hook``, R68-Cold-S3 / R69-C-B1 /
    R69-Cold-S1 / R70-Cold-S1 / R71-C-N1). Verifies both ``(st_dev, st_ino)`` and the SHA-256
    digest of the consumed prefix before unlinking or trimming so Linux ext4 inode
    reuse never destroys or corrupts replacement advisories.
    """
    state_dir = harness_state_dir(state_root)
    path = pending_queue_path(state_root, session_id)
    lock_path = _pending_queue_lock_path(state_root)
    open_flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )

    with _safe_dir_fd(
        state_dir,
        anchor=Path(state_root),
        create=False,
        allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
    ) as dir_fd:
        if dir_fd is None:
            return [], None
        try:
            pre_st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
        except FileNotFoundError:
            return [], None
        _assert_safe_regular_state_file(pre_st, "pending queue file", path)

        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            try:
                fd = os.open(path.name, open_flags, dir_fd=dir_fd)
            except FileNotFoundError:
                return [], None
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise UnsafeStatePathError(
                        f"refusing symlinked pending queue file: {path}"
                    ) from exc
                if exc.errno in (errno.ENXIO, errno.EISDIR):
                    raise UnsafeStatePathError(
                        f"refusing non-regular pending queue file: {path}"
                    ) from exc
                raise
            try:
                st = os.fstat(fd)
                _assert_safe_regular_state_file(st, "pending queue file", path)
                consumed_dev = st.st_dev
                consumed_ino = st.st_ino
                file_size = st.st_size
                handle = os.fdopen(fd, "rb")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            with handle:
                raw_bytes = handle.read(MAX_QUEUE_BYTES)
            if not raw_bytes:
                # R70-Cold-S1 (Q07b): unlink 0-byte queue file in-lock so there is
                # zero lock-gap race and consumed_bytes > 0 is guaranteed below.
                try:
                    os.unlink(path.name, dir_fd=dir_fd)
                except FileNotFoundError:
                    pass
                return [], lambda: None

    # Split strictly on b"\n" so byte offsets remain exact for prefix digest &
    # overflow preservation (never splitting on stray b"\r").
    raw_lines: list[bytes] = []
    pos = 0
    raw_len = len(raw_bytes)
    while pos < raw_len:
        nl_pos = raw_bytes.find(b"\n", pos)
        if nl_pos == -1:
            raw_lines.append(raw_bytes[pos:])
            break
        raw_lines.append(raw_bytes[pos : nl_pos + 1])
        pos = nl_pos + 1

    steps: list[dict[str, Any]] = []
    consumed_bytes = 0
    last_idx = len(raw_lines) - 1
    for idx, raw_line in enumerate(raw_lines):
        if len(steps) >= MAX_QUEUE_STEPS:
            break
        if idx == last_idx and file_size > raw_len and not raw_line.endswith(b"\n"):
            if consumed_bytes > 0:
                # Leave this complete line starting at consumed_bytes intact for the next turn.
                break
            # Single line exceeds MAX_QUEUE_BYTES and can never fit: advance past
            # the capped prefix with an explicit warning so drains always make progress.
            _stderr_log(
                stderr,
                f"pact-antigravity: pending queue line exceeded {MAX_QUEUE_BYTES} bytes; "
                "truncating oversized line prefix",
            )
            consumed_bytes = raw_len
            break
        consumed_bytes += len(raw_line)
        text = raw_line.decode("utf-8", errors="replace").strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
        except (ValueError, RecursionError):
            continue
        validated = _validate_and_sanitize_step(parsed)
        if validated is not None:
            steps.append(validated)

    consumed_digest = hashlib.sha256(raw_bytes[:consumed_bytes]).digest()
    acked = False

    def _ack_pending() -> None:
        nonlocal acked
        if acked:
            return
        acked = True

        def _open_tmp_queue(ack_dir_fd: int) -> tuple[str, Any]:
            name = f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
            flags = (
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_CLOEXEC", 0)
            )
            tfd = os.open(name, flags, 0o600, dir_fd=ack_dir_fd)
            try:
                os.fchmod(tfd, 0o600)
                return name, os.fdopen(tfd, "wb")
            except BaseException:
                try:
                    os.close(tfd)
                except OSError:
                    pass
                try:
                    os.unlink(name, dir_fd=ack_dir_fd)
                except OSError:
                    pass
                raise

        try:
            with _safe_dir_fd(
                state_dir,
                anchor=Path(state_root),
                create=False,
                allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
            ) as ack_dir_fd:
                if ack_dir_fd is None:
                    return
                with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=ack_dir_fd):
                    try:
                        cur_fd = os.open(path.name, open_flags, dir_fd=ack_dir_fd)
                    except FileNotFoundError:
                        return
                    except OSError as exc:
                        if exc.errno == errno.ELOOP:
                            raise UnsafeStatePathError(
                                f"refusing symlinked pending queue file: {path}"
                            ) from exc
                        if exc.errno in (errno.ENXIO, errno.EISDIR):
                            raise UnsafeStatePathError(
                                f"refusing non-regular pending queue file: {path}"
                            ) from exc
                        raise
                    should_unlink = False
                    tmp_name: str | None = None
                    tmp_handle: Any = None
                    written_bytes = 0
                    truncated = False
                    try:
                        cur_st = os.fstat(cur_fd)
                        _assert_safe_regular_state_file(
                            cur_st, "pending queue file", path
                        )
                        if (cur_st.st_dev, cur_st.st_ino) != (
                            consumed_dev,
                            consumed_ino,
                        ) or cur_st.st_size < consumed_bytes:
                            return
                        cur_handle = os.fdopen(cur_fd, "rb")
                        cur_fd = -1
                        with cur_handle:
                            prefix = cur_handle.read(consumed_bytes)
                            if (
                                len(prefix) != consumed_bytes
                                or hashlib.sha256(prefix).digest() != consumed_digest
                            ):
                                return
                            if cur_st.st_size == consumed_bytes:
                                should_unlink = True
                            else:
                                remaining = cur_st.st_size - consumed_bytes
                                # R71-C-N1: Account for any trailing newline byte
                                # that will be appended before deciding Case A vs
                                # Case B so rewritten files never exceed 1 MiB.
                                cur_handle.seek(cur_st.st_size - 1)
                                tail_last_byte = cur_handle.read(1)
                                needs_trailing_nl = tail_last_byte != b"\n"
                                effective_remaining = remaining + (
                                    1 if needs_trailing_nl else 0
                                )
                                truncated = (
                                    effective_remaining
                                    > MAX_PENDING_QUEUE_FILE_BYTES
                                )
                                if truncated:
                                    window_bytes = MAX_PENDING_QUEUE_FILE_BYTES - (
                                        1 if needs_trailing_nl else 0
                                    )
                                    stream_start = max(
                                        consumed_bytes,
                                        cur_st.st_size - window_bytes,
                                    )
                                else:
                                    stream_start = consumed_bytes
                                # Unconditional seek: peeking cur_st.st_size - 1
                                # moved cur_handle to EOF.
                                cur_handle.seek(stream_start)
                                bytes_left = cur_st.st_size - stream_start
                                found_nl = not truncated
                                last_byte = b""
                                while bytes_left > 0:
                                    chunk = cur_handle.read(
                                        min(_QUEUE_STREAM_CHUNK_BYTES, bytes_left)
                                    )
                                    if not chunk:
                                        break
                                    bytes_left -= len(chunk)
                                    if not found_nl:
                                        nl_idx = chunk.find(b"\n")
                                        if nl_idx == -1:
                                            continue
                                        found_nl = True
                                        chunk = chunk[nl_idx + 1 :]
                                        if not chunk:
                                            continue
                                    if tmp_handle is None:
                                        tmp_name, tmp_handle = _open_tmp_queue(
                                            ack_dir_fd
                                        )
                                    tmp_handle.write(chunk)
                                    written_bytes += len(chunk)
                                    last_byte = chunk[-1:]
                                if tmp_handle is not None:
                                    if last_byte != b"\n":
                                        tmp_handle.write(b"\n")
                                        written_bytes += 1
                                    tmp_handle.flush()
                                    tmp_handle.close()
                                    tmp_handle = None
                                if written_bytes == 0:
                                    should_unlink = True
                    except BaseException:
                        if tmp_handle is not None:
                            try:
                                tmp_handle.close()
                            except OSError:
                                pass
                        if tmp_name is not None:
                            try:
                                os.unlink(tmp_name, dir_fd=ack_dir_fd)
                            except OSError:
                                pass
                        raise
                    finally:
                        if cur_fd >= 0:
                            try:
                                os.close(cur_fd)
                            except OSError:
                                pass

                    if should_unlink:
                        if truncated:
                            _stderr_log(
                                stderr,
                                "pact-antigravity: pending queue tail exceeded "
                                f"{MAX_PENDING_QUEUE_FILE_BYTES} bytes with no complete "
                                "lines in retained window; unlinking",
                            )
                        try:
                            os.unlink(path.name, dir_fd=ack_dir_fd)
                        except FileNotFoundError:
                            pass
                        return
                    if tmp_name is None:
                        return

                    if truncated:
                        _stderr_log(
                            stderr,
                            "pact-antigravity: pending queue tail exceeded "
                            f"{MAX_PENDING_QUEUE_FILE_BYTES} bytes; retaining newest "
                            "lines on newline boundary",
                        )
                    try:
                        _assert_target_regular_or_missing(path, dir_fd=ack_dir_fd)
                        os.replace(
                            tmp_name,
                            path.name,
                            src_dir_fd=ack_dir_fd,
                            dst_dir_fd=ack_dir_fd,
                        )
                    except BaseException:
                        try:
                            os.unlink(tmp_name, dir_fd=ack_dir_fd)
                        except OSError:
                            pass
                        raise
        except (OSError, UnsafeStatePathError) as exc:
            _stderr_log(stderr, f"pact-antigravity: pending queue ack skipped: {exc}")

    if not steps:
        _ack_pending()
        return [], lambda: None
    return steps, _ack_pending


def drain_pending_steps(state_root: Path, session_id: str) -> list[dict[str, Any]]:
    """Atomically drain, validate, and sanitize queued step objects for ``session_id``."""
    steps, ack_cb = _drain_pending_steps_with_ack(state_root, session_id)
    if ack_cb is not None:
        ack_cb()
    return steps


def _combine_ack_callbacks(
    *callbacks: Callable[[], None] | None,
    stderr: TextIO | None = None,
) -> Callable[[], None] | None:
    """Combine independent post-flush ack callbacks so failure in one never escapes or skips another."""
    active = [cb for cb in callbacks if cb is not None]
    if not active:
        return None

    def _run_all() -> None:
        for cb in active:
            try:
                cb()
            except Exception as exc:  # noqa: BLE001 -- post-flush acks are independent best-effort
                _stderr_log(stderr, f"pact-antigravity: post-flush ack error: {exc}")

    return _run_all


def write_activation_record(state_root: Path, config: BridgeConfig) -> Path:
    """Atomically write the Antigravity activation record (mode 0600)."""
    state_dir = harness_state_dir(state_root)
    target = state_dir / ACTIVATION_FILENAME
    record = {
        "schemaVersion": 1,
        "adapter": "antigravity",
        "mode": config.mode,
        "enforceGates": list(config.enforce_gates),
        "gates": dict(config.gates),
        "defaultRole": config.default_role,
        "activatedAt": _utc_now_iso(),
    }
    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        _write_json_atomic_safe(target, record, dir_fd=dir_fd)
    return target


def append_shadow_log(state_root: Path, entry: Mapping[str, Any]) -> Path:
    """Append one redacted shadowed verdict record to antigravity-shadow.jsonl (0600).

    Rotates to ``antigravity-shadow.jsonl.1`` once the active log reaches 2 MiB.
    """
    state_dir = harness_state_dir(state_root)
    path = state_dir / SHADOW_LOG_FILENAME
    rotated = state_dir / f"{SHADOW_LOG_FILENAME}.1"
    lock_path = state_dir / f".{SHADOW_LOG_FILENAME}.lock"

    sanitized_entry = dict(entry)
    if "reason" in sanitized_entry:
        sanitized_entry["reason"] = _redact_shadow_reason(
            str(sanitized_entry["reason"]) if sanitized_entry["reason"] is not None else ""
        )
    line = (
        json.dumps(
            _scrub_json_surrogates(sanitized_entry),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n"
    )

    with _safe_dir_fd(state_dir, anchor=Path(state_root), create=True) as dir_fd:
        assert dir_fd is not None
        with _resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=dir_fd):
            try:
                rot_st = os.stat(rotated.name, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                rot_st = None
            if rot_st is not None:
                _assert_safe_regular_state_file(rot_st, "rotated shadow log", rotated)
            try:
                st = os.stat(path.name, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st is not None:
                _assert_safe_regular_state_file(st, "shadow log", path)
                if st.st_size >= MAX_SHADOW_LOG_BYTES:
                    os.replace(path.name, rotated.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)

            fd = _open_append_safe(path, dir_fd=dir_fd, label="shadow log")
            try:
                handle = os.fdopen(fd, "w", encoding="utf-8")
            except BaseException:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise
            with handle:
                handle.write(line)
                handle.flush()
    return path


_ORIG_OS_ROOT_SYMLINKS = _OS_ROOT_SYMLINKS
_ORIG_EXCLUSIVE_FILE_LOCK = _exclusive_file_lock
