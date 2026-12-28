"""Warm-worker lifecycle, detached spawning, socket validation, and protojson rendering.

Location: python/src/pact_harness/adapters/_antigravity_warm.py
Summary: Renders visible directives into strict Antigravity protojson, validates
         and pings private warm worker AF_UNIX sockets, spawns reparented
         detached workers via a short-lived stdlib launcher (_DetachedWorkerHandle),
         and evaluates EventV1 frames via warm worker with cold-engine fallback.
Used by: adapters/antigravity_bridge.py and cli.py.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import math
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence, TextIO

from ..contract import (
    TURN_STOP_CAPABILITY,
    Directive,
    EventV1,
    envelope_from_dict,
)
from ..engine import (
    config_for,
    evaluate as engine_evaluate,
)
from ..paths import (
    is_symlink_strict,
    resolve_plugin_root,
    resolve_reject_eloop,
    resolve_safe_home,
    resolve_state_root,
)
from ..runtime.decode import (
    CONTEXT_MAX_CHARS,
    SYSTEM_MESSAGE_MAX_CHARS,
    sanitize_directive_text,
    scrub_surrogates,
)
from ..runtime.transport import warm_supported
from ..runtime.warm import (
    WARM_PER_REQUEST_ENV_KEYS,
    WarmTransport,
)
from ..runtime.worker_identity import (
    identity_record_path,
    pid_owns_record,
)
from .antigravity import AntigravityAdapter
from ._antigravity_config import (
    AntigravityBridgeError,
    BridgeConfig,
    DEFAULT_WARM_TIMEOUT_S,
    MAX_CONFIG_BYTES,
    POST_INVOCATION_TERMINATION_BEHAVIORS,
    PRE_INVOCATION_TERMINATION_BEHAVIORS,
    UnsafeStatePathError,
    WARM_ENV_VAR,
    WARM_IDLE_TIMEOUT_S,
    WARM_SOCKET_FILENAME,
    WARM_SPAWN_TIMEOUT_S,
    WARM_STALE_WAIT_S,
    WARM_START_LOCK_FILENAME,
    _AF_UNIX_MAX_PATH_BYTES,
    _CONNECT_ERRNO_RE,
    _MAX_PING_RESPONSE_BYTES,
    _WARM_WORKER_ALLOWED_ENV_KEYS,
    _assert_no_control_chars_in_path,
    _assert_no_dot_segments,
    _is_cwd_or_home,
    _optional_path,
    _resolve_override,
    _stderr_log,
)
from ._antigravity_state import (
    _assert_no_special_mode_bits,
    _exclusive_file_lock,
    _path_is_lexically_under,
    _read_json_safe,
    _safe_dir_fd,
    harness_state_dir,
)


# ─── Strict Antigravity protojson step/decision helpers ──────────────────────


def directives_to_inject_steps(directives: Sequence[Directive]) -> list[dict[str, Any]]:
    """Convert visible inject/notify directives into sanitized Antigravity injectSteps.

    Verified via Probe A on agy 1.6.1 (F-21):
      - ``inject`` directives emit model-visible
        ``{"systemMessage": {"systemMessage": cleaned}}`` (``CONTEXT_MAX_CHARS`` = 8,000).
      - ``notify`` directives emit user-facing markdown via
        ``{"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": cleaned}}}``
        (``SYSTEM_MESSAGE_MAX_CHARS`` = 2,000).
    """
    steps: list[dict[str, Any]] = []
    for directive in directives:
        if directive.kind == "inject" and directive.text:
            cleaned = sanitize_directive_text(directive.text, bound=CONTEXT_MAX_CHARS)
            if cleaned:
                steps.append({"systemMessage": {"systemMessage": cleaned}})
        elif directive.kind == "notify" and directive.text:
            cleaned = sanitize_directive_text(
                directive.text, bound=SYSTEM_MESSAGE_MAX_CHARS
            )
            if cleaned:
                steps.append(
                    {
                        "systemMessage": {
                            "systemMessage": "",
                            "metadata": {"user_markdown": cleaned},
                        }
                    }
                )
    return steps


def _build_invocation_response(
    hook_event: str,
    *,
    steps: Sequence[Mapping[str, Any]] = (),
    termination_behavior: str = "",
) -> dict[str, Any]:
    """Construct a strict PreInvocation/PostInvocation response with Probe B allowlists.

    - ``PreInvocation`` accepts ONLY ``{"", "terminate"}`` (``"force_continue"`` aborts with RC=3).
    - ``PostInvocation`` accepts ONLY ``{"", "terminate", "force_continue"}``.
    Omits ``terminationBehavior`` when empty and omits ``injectSteps`` when empty.
    """
    if hook_event == "PreInvocation":
        allowed = PRE_INVOCATION_TERMINATION_BEHAVIORS
    elif hook_event == "PostInvocation":
        allowed = POST_INVOCATION_TERMINATION_BEHAVIORS
    else:
        raise ValueError(f"unsupported invocation hook event: {hook_event!r}")

    if not isinstance(termination_behavior, str) or termination_behavior not in allowed:
        raise ValueError(
            f"invalid terminationBehavior {termination_behavior!r} for {hook_event}; "
            f"allowed: {sorted(allowed)}"
        )

    response: dict[str, Any] = {}
    if steps:
        response["injectSteps"] = list(steps)
    if termination_behavior:
        response["terminationBehavior"] = termination_behavior
    return response


def default_antigravity_socket_path(
    state_root: Path, plugin_root: Path | None = None
) -> Path:
    """Default Antigravity warm worker Unix socket under ``<state_root>/pact-harness/``.

    When ``plugin_root`` is supplied, isolates the socket filename per resolved
    plugin tree (``ag-<sha256[:12]>.sock``) so concurrent worktrees or plugin
    checkouts never share a warm worker.
    """
    if plugin_root is not None:
        try:
            resolved_plugin_key = str(resolve_reject_eloop(Path(plugin_root)))
        except (OSError, RuntimeError, ValueError):
            try:
                resolved_plugin_key = os.path.normpath(
                    os.path.abspath(str(plugin_root))
                )
            except OSError:
                resolved_plugin_key = str(plugin_root)
        try:
            plugin_key_bytes = os.fsencode(resolved_plugin_key)
        except UnicodeEncodeError:
            plugin_key_bytes = scrub_surrogates(resolved_plugin_key).encode("utf-8")
        tag = hashlib.sha256(plugin_key_bytes).hexdigest()[:12]
        return harness_state_dir(state_root) / f"ag-{tag}.sock"
    return harness_state_dir(state_root) / WARM_SOCKET_FILENAME


def _socket_path_too_long(socket_path: Path) -> bool:
    """True when ``socket_path`` exceeds the portable AF_UNIX sun_path byte budget."""
    raw = str(socket_path)
    try:
        encoded = os.fsencode(raw)
    except UnicodeEncodeError:
        encoded = scrub_surrogates(raw).encode("utf-8")
    return len(encoded) > _AF_UNIX_MAX_PATH_BYTES


def _canonical_warm_socket_for_fd(
    socket_path: Path, parent_fd: int
) -> Path | None:
    """Resolve ``socket_path`` through its validated ``parent_fd`` with TOCTOU inode pinning.

    Must be called AFTER ``_safe_dir_fd`` has opened ``parent_fd`` with ``O_NOFOLLOW``
    and verified ``S_ISDIR``, ``st_uid == geteuid()``, exact ``0o700`` mode, and zero
    symlinks at/below ``state_root`` or at ``socket_path.parent`` itself. Resolves
    ``canonical_parent = Path(os.path.realpath(str(socket_path.parent), strict=True))``,
    verifies ``os.lstat(canonical_parent)`` is a real non-symlink directory matching
    ``(st_dev, st_ino)`` of the open ``parent_fd`` (raising ``UnsafeStatePathError``
    on mismatch), and returns ``canonical_parent / socket_path.name`` when it fits
    ``_AF_UNIX_MAX_PATH_BYTES`` (``<= 100`` bytes), or ``None`` if overlong.
    """
    fd_st = os.fstat(parent_fd)
    try:
        canonical_parent = Path(os.path.realpath(str(socket_path.parent), strict=True))
        canon_st = os.lstat(canonical_parent)
    except OSError as exc:
        raise UnsafeStatePathError(
            f"unable to verify canonical warm socket parent for {socket_path}: {exc}"
        ) from exc
    if stat.S_ISLNK(canon_st.st_mode) or not stat.S_ISDIR(canon_st.st_mode):
        raise UnsafeStatePathError(
            f"refusing symlinked or non-directory canonical warm socket parent: {canonical_parent}"
        )
    if (canon_st.st_dev, canon_st.st_ino) != (fd_st.st_dev, fd_st.st_ino):
        raise UnsafeStatePathError(
            f"warm socket parent changed during canonicalization: {socket_path.parent}"
        )
    canonical_socket = canonical_parent / socket_path.name
    if _socket_path_too_long(canonical_socket):
        return None
    return canonical_socket


def _canonical_existing_warm_socket(
    socket_path: Path, *, state_root: Path | None = None
) -> tuple[Path | None, str | None]:
    """Return ``(canonical_socket, reason)`` for an existing validated parent, failing closed.

    Returns:
      - ``(canonical_socket, None)`` when ``socket_path.parent`` is a verified ``0o700``
        user-owned directory and the canonical socket fits ``_AF_UNIX_MAX_PATH_BYTES``.
      - ``(None, "missing_parent")`` when ``socket_path.parent`` does not exist.
      - ``(None, "path_too_long")`` when the canonical socket path exceeds ``_AF_UNIX_MAX_PATH_BYTES``.
    Never returns an unverified raw ``socket_path``.
    """
    anchor = _warm_socket_parent_anchor(socket_path.parent, state_root)
    with _safe_dir_fd(socket_path.parent, anchor=anchor, create=False) as parent_fd:
        if parent_fd is None:
            return None, "missing_parent"
        parent_st = os.fstat(parent_fd)
        if not stat.S_ISDIR(parent_st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-directory warm socket parent: {socket_path.parent}"
            )
        if hasattr(os, "geteuid") and parent_st.st_uid != os.geteuid():
            raise UnsafeStatePathError(
                f"refusing warm socket parent owned by uid {parent_st.st_uid}: {socket_path.parent}"
            )
        parent_mode = stat.S_IMODE(parent_st.st_mode)
        _assert_no_special_mode_bits(
            parent_mode, "warm socket parent directory", socket_path.parent
        )
        if parent_mode != 0o700:
            raise UnsafeStatePathError(
                f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
            )
        canonical_socket = _canonical_warm_socket_for_fd(socket_path, parent_fd)
        if canonical_socket is None:
            return None, "path_too_long"
        return canonical_socket, None


def _warm_env_override() -> bool | None:
    raw = os.environ.get(WARM_ENV_VAR)
    if raw is None:
        return None
    cleaned = raw.strip().lower()
    if cleaned in ("0", "false", "no", "off"):
        return False
    if cleaned in ("1", "true", "yes", "on"):
        return True
    return None


def _auto_spawn_enabled(config: BridgeConfig) -> bool:
    if not warm_supported():
        return False
    override = _warm_env_override()
    if override is not None:
        return override
    return bool(config.warm_worker)


def _is_stale_tree_error(error_msg: str) -> bool:
    lowered = error_msg.strip().lower()
    return lowered == "stale-tree" or lowered.startswith(
        "warm worker outlived its plugin tree"
    )


def _is_worker_exiting_error(error_msg: str) -> bool:
    lowered = error_msg.strip().lower()
    return lowered.startswith("warm worker exiting before dispatch")


def _is_pre_dispatch_worker_exit(
    response: Mapping[str, Any], error_msg: str
) -> bool:
    """True when the warm worker reported a pre-dispatch exit (safe to respawn/fallback)."""
    return (
        response.get("status") == "stale-tree"
        or response.get("pre_dispatch") is True
        or _is_stale_tree_error(error_msg)
        or _is_worker_exiting_error(error_msg)
    )


def _is_socket_connect_failure(error_msg: str) -> bool:
    """True when WarmTransport failed to connect (portable across Linux and macOS/BSD)."""
    lowered = error_msg.lower()
    if "warm worker unreachable:" not in lowered:
        return False
    if "connection refused" in lowered or "no such file or directory" in lowered:
        return True
    return bool(_CONNECT_ERRNO_RE.search(lowered))


def _assert_no_non_ascii_whitespace(raw_text: str, label: str) -> None:
    """Reject non-ASCII-space whitespace (e.g. NBSP ``\\u00a0``) while preserving ASCII spaces (COLD-R93-B2)."""
    if any(ch != " " and ch.isspace() for ch in raw_text):
        raise UnsafeStatePathError(f"{label} contains unsafe whitespace: {raw_text!r}")


def _validate_runtime_state_root(value: str | Path, *, label: str) -> Path:
    """Validate an explicit or env-derived runtime state root (R40-C-B1 / COLD-R93-B2)."""
    raw_text = str(value)
    _assert_no_non_ascii_whitespace(raw_text, label)
    try:
        validated = _optional_path(
            value,
            label,
            reject_dot_segments=True,
            reject_symlink=True,
            require_absolute=True,
        )
    except ValueError as exc:
        raise UnsafeStatePathError(str(exc)) from exc
    if validated is None:
        raise UnsafeStatePathError(f"{label} resolved to an empty path")
    try:
        st = os.lstat(validated)
    except FileNotFoundError:
        return validated
    except OSError as exc:
        raise UnsafeStatePathError(f"cannot inspect {label} path {validated}: {exc}") from exc
    if not stat.S_ISDIR(st.st_mode):
        raise UnsafeStatePathError(f"{label} path {validated} exists and is not a directory")
    return validated


def _resolve_state_root(config: BridgeConfig) -> Path:
    if config.state_root is not None:
        return _validate_runtime_state_root(config.state_root, label="state_root")

    raw_pact_home = os.environ.get("PACT_HOME")
    if raw_pact_home is not None:
        try:
            _assert_no_control_chars_in_path(raw_pact_home, "PACT_HOME")
        except ValueError as exc:
            raise UnsafeStatePathError(str(exc)) from exc
        _assert_no_non_ascii_whitespace(raw_pact_home, "PACT_HOME")
        if raw_pact_home.strip():
            return _validate_runtime_state_root(raw_pact_home, label="PACT_HOME")

    raw_home = os.environ.get("HOME")
    if raw_home is not None:
        try:
            _assert_no_control_chars_in_path(raw_home, "HOME")
        except ValueError as exc:
            raise UnsafeStatePathError(str(exc)) from exc
        _assert_no_non_ascii_whitespace(raw_home, "HOME")

    try:
        validated_home = resolve_safe_home()
        _assert_no_control_chars_in_path(str(validated_home), "HOME")
        _assert_no_dot_segments(validated_home, error_cls=ValueError, label="HOME")
        default_root = resolve_state_root(adapter="antigravity", home=validated_home).path
    except (OSError, RuntimeError, ValueError) as exc:
        raise UnsafeStatePathError(f"cannot resolve default state root: {exc}") from exc
    return _validate_runtime_state_root(default_root, label="state_root")


def _warm_socket_parent_anchor(parent_dir: Path, state_root: Path | None) -> Path:
    """Anchor warm-socket parent walks at ``state_root`` (when inside it) or ``parent_dir``.

    Allows mount-level symlink ancestors above ``state_root`` or an explicit
    custom ``warmSocket`` parent while still refusing direct symlinks at
    ``parent_dir`` itself and any symlink inside ``state_root``.
    """
    if state_root is not None:
        is_under, _ = _path_is_lexically_under(parent_dir, Path(state_root))
        if is_under:
            return Path(state_root)
    try:
        is_sym = is_symlink_strict(parent_dir)
    except (OSError, ValueError) as exc:
        raise UnsafeStatePathError(
            f"refusing unreadable warm socket parent directory {parent_dir}: {exc}"
        ) from exc
    if is_sym:
        raise UnsafeStatePathError(
            f"refusing symlinked warm socket parent directory: {parent_dir}"
        )
    return parent_dir


def _is_tightenable_warm_parent(
    parent_dir: Path,
    *,
    same_parent: bool,
    created_parent: bool,
    parent_mode: int | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> bool:
    """True when an owned permissive warm-socket parent dir may be tightened to ``0700``.

    Mirrors ``runtime/warm.py`` and ``mcp/board_legacy.py`` (R25-C-S4): refuses
    pre-existing group/world-writable (``0o022``) directories; only newly
    created directories or user-owned legacy read/exec-only (``0o055``)
    dedicated ``pact-harness`` directories (never CWD, ``$HOME``, or arbitrary
    shared dirs) may be automatically tightened via ``fchmod(0o700)``.
    """
    if not created_parent and parent_mode is not None and (parent_mode & 0o022) != 0:
        return False
    return not _is_cwd_or_home(parent_dir, env=env, home=home) and (
        created_parent
        or same_parent
        or (parent_dir.name == "pact-harness" and parent_dir != Path("."))
    )


def _is_missing_or_legacy_private_socket(dir_fd: int, socket_name: str) -> bool:
    """True when ``socket_name`` is absent OR is a real user-owned private (0600) socket (R28-S2)."""
    try:
        st = os.stat(socket_name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return True
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISSOCK(st.st_mode):
        return False
    if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
        return False
    return (stat.S_IMODE(st.st_mode) & 0o7077) == 0


def _validate_warm_socket(
    socket_path: Path,
    *,
    state_root: Path | None = None,
    allow_missing_permissive_owned_parent: bool = False,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> bool:
    """Verify a warm socket and its parent directory are safe, same-UID, non-sticky, and ``0700``/``0600``-only.

    Returns ``True`` when the socket exists and is safe to connect, ``False``
    when the socket path or its parent directory does not exist (or when
    ``allow_missing_permissive_owned_parent`` is ``True``, the parent is a
    tightenable dedicated ``pact-harness`` directory other than CWD/``$HOME``,
    and ``socket_path.name`` does not yet exist so ``_ensure_warm_worker`` can
    tighten it to ``0700`` before spawning), and raises ``UnsafeStatePathError``
    when any parent component or the socket is a symlink,
    non-directory/non-socket, owned by another user, sticky, or group/world
    accessible.
    """
    _assert_no_dot_segments(socket_path, label="warm socket path")
    anchor = _warm_socket_parent_anchor(socket_path.parent, state_root)
    same_parent = (
        state_root is not None
        and socket_path.parent == harness_state_dir(state_root)
    )
    with _safe_dir_fd(
        socket_path.parent,
        anchor=anchor,
        create=False,
        allow_legacy_read_exec_roots=(
            frozenset({"pact-harness"})
            if allow_missing_permissive_owned_parent
            else frozenset()
        ),
        env=env,
        home=home,
    ) as parent_fd:
        if parent_fd is None:
            return False
        parent_st = os.fstat(parent_fd)
        if not stat.S_ISDIR(parent_st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-directory warm socket parent: {socket_path.parent}"
            )
        if hasattr(os, "geteuid") and parent_st.st_uid != os.geteuid():
            raise UnsafeStatePathError(
                f"refusing warm socket parent owned by uid {parent_st.st_uid}: {socket_path.parent}"
            )
        parent_mode = stat.S_IMODE(parent_st.st_mode)
        _assert_no_special_mode_bits(
            parent_mode, "warm socket parent directory", socket_path.parent
        )
        if parent_mode & 0o077 != 0:
            if (
                allow_missing_permissive_owned_parent
                and _is_tightenable_warm_parent(
                    socket_path.parent,
                    same_parent=same_parent,
                    created_parent=False,
                    parent_mode=parent_mode,
                    env=env,
                    home=home,
                )
                and _is_missing_or_legacy_private_socket(parent_fd, socket_path.name)
            ):
                return False
            raise UnsafeStatePathError(
                f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
            )
        try:
            st = os.stat(socket_path.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(st.st_mode):
            raise UnsafeStatePathError(f"refusing symlinked warm socket: {socket_path}")
        if not stat.S_ISSOCK(st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-socket warm_socket path: {socket_path}"
            )
        if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
            raise UnsafeStatePathError(
                f"refusing warm socket owned by uid {st.st_uid}: {socket_path}"
            )
        mode = stat.S_IMODE(st.st_mode)
        _assert_no_special_mode_bits(mode, "warm socket", socket_path)
        if mode & 0o077 != 0:
            raise UnsafeStatePathError(
                f"refusing overly permissive warm socket mode {oct(mode)}: {socket_path}"
            )
        return True


def _plugin_roots_match(recorded: Any, expected_plugin_root: Path) -> bool:
    if not isinstance(recorded, str) or not recorded.strip():
        return False
    try:
        expected = str(resolve_reject_eloop(Path(expected_plugin_root)))
        if recorded == expected:
            return True
        return str(resolve_reject_eloop(Path(recorded))) == expected
    except (OSError, RuntimeError, ValueError):
        return False


def _ping_warm_socket_info(
    socket_path: Path, *, timeout_s: float = 0.25
) -> tuple[str, dict[str, Any] | None]:
    """Send a short JSONL ping to ``socket_path``; return ``(status, reply)``.

    ``status`` distinguishes:
      - ``"ok"``: worker responded with a JSON object
      - ``"busy"``: socket exists and timed out or backlog-throttled (live worker)
      - ``"dead"``: socket refused connection or vanished (safe to reap if PID dead)
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        return "busy", None
    try:
        deadline = time.monotonic() + timeout_s
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            remaining = deadline - time.monotonic()
            if not (remaining > 0):
                return "busy", None
            client.settimeout(remaining)
            client.connect(str(socket_path))
            client.sendall(b'{"type":"ping"}\n')
            chunks: list[bytes] = []
            total_bytes = 0
            while True:
                remaining = deadline - time.monotonic()
                if not (remaining > 0):
                    return "busy", None
                client.settimeout(remaining)
                chunk = client.recv(4096)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > _MAX_PING_RESPONSE_BYTES:
                    newline_pos = chunk.find(b"\n")
                    if (
                        newline_pos == -1
                        or (total_bytes - len(chunk) + newline_pos)
                        > _MAX_PING_RESPONSE_BYTES
                    ):
                        return "busy", None
                    chunks.append(chunk[: newline_pos + 1])
                    break
                chunks.append(chunk)
                if b"\n" in chunk:
                    break
    except (TimeoutError, socket.timeout):
        return "busy", None
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.ETIMEDOUT):
            return "busy", None
        return "dead", None
    if not chunks:
        return "busy", None
    try:
        raw = b"".join(chunks).split(b"\n", 1)[0]
        reply = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return "busy", None
    return ("ok", reply) if isinstance(reply, dict) else ("busy", None)


def _identity_pid_state(
    socket_path: Path, *, state_root: Path | None = None
) -> tuple[int | None, bool]:
    """Read ``identity_record_path(socket_path)`` safely and return ``(pid, is_alive)``."""
    ident_path = identity_record_path(socket_path)
    record: dict[str, Any] | None = None
    canonical_socket: Path | None = None
    try:
        anchor = _warm_socket_parent_anchor(ident_path.parent, state_root)
        with _safe_dir_fd(ident_path.parent, anchor=anchor, create=False) as parent_fd:
            if parent_fd is not None:
                record = _read_json_safe(
                    ident_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=parent_fd
                )
                canonical_socket = _canonical_warm_socket_for_fd(socket_path, parent_fd)
    except (OSError, UnsafeStatePathError):
        return None, False
    if not isinstance(record, dict):
        return None, False
    raw_pid = record.get("pid")
    if (
        not isinstance(raw_pid, int)
        or isinstance(raw_pid, bool)
        or raw_pid <= 0
        or raw_pid > 2**31 - 1
    ):
        return None, False
    # Verify actual worker process ownership (socket path + cmdline) via
    # worker_identity.pid_owns_record so a recycled unrelated PID never wedges
    # dead-socket cleanup (R12-S2). Backfill canonical "socket" when absent in record.
    ownership_record: Mapping[str, Any] = record
    raw_socket = record.get("socket")
    if not isinstance(raw_socket, str) or not raw_socket.strip():
        if canonical_socket is None:
            return None, False
        ownership_record = {**record, "socket": str(canonical_socket)}
    return raw_pid, pid_owns_record(ownership_record)


def _ping_warm_socket(
    socket_path: Path,
    *,
    timeout_s: float = 0.25,
    expected_plugin_root: Path | None = None,
) -> bool:
    """Send a short JSONL ping to ``socket_path``; True iff worker replies ok (and matches plugin_root)."""
    status, reply = _ping_warm_socket_info(socket_path, timeout_s=timeout_s)
    if status != "ok" or not isinstance(reply, dict) or reply.get("status") != "ok":
        return False
    if expected_plugin_root is not None:
        return _plugin_roots_match(reply.get("plugin_root"), expected_plugin_root)
    return True


def _socket_matches_plugin_root(
    socket_path: Path,
    expected_plugin_root: Path | None,
    *,
    state_root: Path | None = None,
) -> bool | None:
    """Verify an existing warm socket serves ``expected_plugin_root``.

    Reads ``identity_record_path(socket_path)`` safely (``O_NOFOLLOW | O_NONBLOCK``)
    before connecting. If the identity record is absent, falls back to a ping
    probe:
      - ``True``: verified match
      - ``False``: verified mismatch or unverified live/busy socket (do NOT execute hooks against it)
      - ``None``: identity record absent and socket unreachable (stale/dead)
    """
    if expected_plugin_root is None:
        return True
    ident_path = identity_record_path(socket_path)
    anchor = _warm_socket_parent_anchor(ident_path.parent, state_root)
    parent_missing = False
    canonical_socket: Path | None = None
    with _safe_dir_fd(ident_path.parent, anchor=anchor, create=False) as parent_fd:
        if parent_fd is None:
            parent_missing = True
        else:
            canonical_socket = _canonical_warm_socket_for_fd(socket_path, parent_fd)
            try:
                st = os.stat(ident_path.name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st is not None:
                if stat.S_ISLNK(st.st_mode):
                    raise UnsafeStatePathError(
                        f"refusing symlinked warm worker identity: {ident_path}"
                    )
                if not stat.S_ISREG(st.st_mode):
                    raise UnsafeStatePathError(
                        f"refusing non-regular warm worker identity: {ident_path}"
                    )
                record = _read_json_safe(
                    ident_path, max_bytes=MAX_CONFIG_BYTES, dir_fd=parent_fd
                )
                if isinstance(record, dict) and _plugin_roots_match(
                    record.get("plugin_root"), expected_plugin_root
                ):
                    return True
                # Mismatched or corrupt .identity.json (R5-S1): never unlink a
                # live worker belonging to another plugin_root, but return None
                # when both PID and socket are dead so _ensure_warm_worker can
                # reap the stale custom warmSocket and spawn for expected_plugin_root.
                if canonical_socket is None:
                    return False
                rec_pid, pid_alive = _identity_pid_state(
                    canonical_socket, state_root=state_root
                )
                if rec_pid is not None and pid_alive:
                    return False
                ping_status, _ping_reply = _ping_warm_socket_info(
                    canonical_socket, timeout_s=0.2
                )
                if ping_status == "dead":
                    return None
                return False

    if parent_missing:
        return None
    if canonical_socket is None:
        return False
    status, reply = _ping_warm_socket_info(canonical_socket, timeout_s=0.2)
    if status == "dead":
        return None
    if (
        status == "ok"
        and isinstance(reply, dict)
        and reply.get("status") == "stale-tree"
    ):
        return None
    if status != "ok" or not isinstance(reply, dict) or reply.get("status") != "ok":
        return False
    return _plugin_roots_match(reply.get("plugin_root"), expected_plugin_root)


_DETACHED_LAUNCHER_CODE = (
    "import json, os, subprocess, sys\n"
    "def _stat_start(pid):\n"
    "    try:\n"
    "        with open(f'/proc/{pid}/stat', 'rb') as fh:\n"
    "            raw = fh.read()\n"
    "        rp = raw.rfind(b')')\n"
    "        if rp != -1:\n"
    "            parts = raw[rp + 1:].split()\n"
    "            if len(parts) > 19:\n"
    "                return int(parts[19])\n"
    "    except Exception:\n"
    "        pass\n"
    "    return None\n"
    "try:\n"
    "    cmd = json.loads(sys.stdin.read())\n"
    "    proc = subprocess.Popen(\n"
    "        cmd,\n"
    "        stdin=subprocess.DEVNULL,\n"
    "        stdout=subprocess.DEVNULL,\n"
    "        stderr=subprocess.DEVNULL,\n"
    "        start_new_session=True,\n"
    "        close_fds=True,\n"
    "    )\n"
    "    sys.stdout.write(\n"
    "        json.dumps({'pid': proc.pid, 'starttime': _stat_start(proc.pid)}) + '\\n'\n"
    "    )\n"
    "    sys.stdout.flush()\n"
    "    os._exit(0)\n"
    "except (OSError, ValueError) as exc:\n"
    "    sys.stdout.write(\n"
    "        json.dumps({'errno': getattr(exc, 'errno', None), 'error': str(exc)}) + '\\n'\n"
    "    )\n"
    "    sys.stdout.flush()\n"
    "    os._exit(1)\n"
)


def _read_proc_stat(pid: int) -> tuple[str, int] | None:
    """Return ``(state, starttime)`` from Linux ``/proc/<pid>/stat``, or ``None``."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    rparen = raw.rfind(b")")
    if rparen == -1:
        return None
    parts = raw[rparen + 1 :].split()
    if len(parts) <= 19:
        return None
    try:
        state = parts[0].decode("ascii", errors="replace")
        starttime = int(parts[19])
    except ValueError:
        return None
    return state, starttime


class _DetachedWorkerHandle:
    """Lightweight handle for a reparented detached warm worker (R79-Cold-B1).

    Unlike ``subprocess.Popen``, this object owns no child process or open
    pipes, so dropping it once the worker is ready emits zero
    ``ResourceWarning`` and leaves zero zombie children when the worker exits.
    """

    __slots__ = ("pid", "_starttime", "_exited")

    def __init__(self, pid: int, starttime: int | None = None) -> None:
        self.pid = int(pid)
        self._starttime = starttime
        self._exited = self.pid <= 0

    def _is_same_live_process(self) -> bool:
        if self._exited:
            return False
        try:
            os.kill(self.pid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            self._exited = True
            return False
        proc_stat = _resolve_override("_read_proc_stat", _read_proc_stat, _ORIG_READ_PROC_STAT)(self.pid)
        if proc_stat is not None:
            state, cur_starttime = proc_stat
            if state == "Z":
                self._exited = True
                return False
            if self._starttime is not None and cur_starttime != self._starttime:
                self._exited = True
                return False
        return True

    def poll(self) -> int | None:
        return None if self._is_same_live_process() else 0

    def terminate(self) -> None:
        if not self._is_same_live_process():
            return
        try:
            os.kill(self.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            self._exited = True

    def kill(self) -> None:
        if not self._is_same_live_process():
            return
        try:
            os.kill(self.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            self._exited = True

    def wait(self, timeout: float | None = None) -> int:
        deadline = None if timeout is None else time.monotonic() + max(timeout, 0.0)
        while self._is_same_live_process():
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(
                    cmd=f"detached-worker:{self.pid}", timeout=timeout
                )
            time.sleep(0.02)
        return 0


def _spawn_warm_worker_detached(
    *,
    python_exe: str,
    plugin_root: Path,
    state_root: Path,
    socket_path: Path,
) -> _DetachedWorkerHandle:
    """Spawn a reparented ``pact serve`` worker with strict env allowlist and idle timeout.

    Spawns via a short-lived stdlib launcher subprocess that starts the
    grandchild ``pact serve`` with ``stdin/stdout/stderr=DEVNULL``,
    ``start_new_session=True``, and ``close_fds=True``, prints its PID and
    Linux ``/proc/<pid>/stat`` starttime, and exits via ``os._exit(0)``. The
    parent reaps the launcher synchronously via ``communicate()``, so the
    long-lived worker immediately reparents away from the hook process with
    zero ``ResourceWarning`` and zero zombie children on exit (R79-Cold-B1),
    while constructing the environment strictly from
    ``_WARM_WORKER_ALLOWED_ENV_KEYS`` and pinning ``PYTHONPATH`` to
    ``pact_harness``'s own package root (F-06 / SEC-B2-RES / R6-B1).
    """
    cmd = [
        python_exe,
        "-P",
        "-m",
        "pact_harness",
        "serve",
        "--socket",
        str(socket_path),
        "--plugin-root",
        str(plugin_root),
        "--idle-timeout",
        str(WARM_IDLE_TIMEOUT_S),
    ]
    env: dict[str, str] = {}
    for key in _WARM_WORKER_ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PACT_HOME"] = str(state_root)
    env["CLAUDE_CONFIG_DIR"] = str(state_root)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])

    payload = json.dumps(cmd).encode("utf-8")
    with subprocess.Popen(
        [sys.executable, "-P", "-c", _DETACHED_LAUNCHER_CODE],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as launcher:
        try:
            stdout_bytes, _ = launcher.communicate(input=payload, timeout=5.0)
        except subprocess.TimeoutExpired as exc:
            launcher.kill()
            launcher.communicate()
            raise OSError("detached warm worker launcher timed out") from exc
        launcher_rc = launcher.returncode

    text = stdout_bytes.decode("utf-8", errors="replace").strip()
    try:
        info = json.loads(text) if text else {}
    except ValueError as exc:
        raise OSError(
            f"detached warm worker launcher returned invalid output: {text[:200]!r}"
        ) from exc
    if not isinstance(info, dict):
        raise OSError("detached warm worker launcher returned non-object payload")
    if launcher_rc != 0 or "error" in info:
        err_msg = str(info.get("error") or f"launcher exited {launcher_rc}")
        err_no = info.get("errno")
        if isinstance(err_no, int) and not isinstance(err_no, bool):
            raise OSError(err_no, err_msg)
        raise OSError(err_msg)
    raw_pid = info.get("pid")
    if not isinstance(raw_pid, int) or isinstance(raw_pid, bool) or raw_pid <= 0:
        raise OSError(f"detached warm worker launcher returned invalid pid: {raw_pid!r}")
    raw_start = info.get("starttime")
    starttime = (
        raw_start
        if isinstance(raw_start, int) and not isinstance(raw_start, bool)
        else None
    )
    return _DetachedWorkerHandle(raw_pid, starttime=starttime)


def _wait_for_socket_release(
    socket_path: Path,
    *,
    max_wait_s: float = WARM_STALE_WAIT_S,
    previous_inode: tuple[int, int] | None = None,
) -> None:
    """Wait briefly for an exiting warm worker to unlink or rotate ``socket_path`` (R56-C-B1)."""
    if not math.isfinite(max_wait_s) or max_wait_s <= 0:
        return
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        try:
            cur_st = os.lstat(str(socket_path))
        except FileNotFoundError:
            return
        except OSError:
            return
        if previous_inode is not None and (cur_st.st_dev, cur_st.st_ino) != previous_inode:
            return
        time.sleep(0.025)


def _ensure_warm_worker(
    socket_path: Path,
    *,
    config: BridgeConfig,
    plugin_root: Path,
    state_root: Path,
    budget_s: float = WARM_SPAWN_TIMEOUT_S,
) -> bool:
    """Ensure a live warm worker is serving ``socket_path`` via locked detached spawn."""
    if _socket_path_too_long(socket_path):
        return False
    _assert_no_dot_segments(socket_path, label="warm socket path")
    state_dir = harness_state_dir(state_root)
    lock_path = state_dir / WARM_START_LOCK_FILENAME
    python_exe = config.python or sys.executable

    same_parent = socket_path.parent == state_dir
    created_parent = False
    with contextlib.ExitStack() as stack:
        state_fd = stack.enter_context(
            _safe_dir_fd(
                state_dir,
                anchor=Path(state_root),
                create=False,
                allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
            )
        )
        if state_fd is None:
            state_created: list[bool] = []
            state_fd = stack.enter_context(
                _safe_dir_fd(
                    state_dir,
                    anchor=Path(state_root),
                    create=True,
                    created_leaf=state_created,
                )
            )
            assert state_fd is not None
            created_parent = same_parent and bool(state_created and state_created[0])
        else:
            pre_st = os.fstat(state_fd)
            if not stat.S_ISDIR(pre_st.st_mode):
                raise UnsafeStatePathError(
                    f"refusing non-directory warm socket parent: {state_dir}"
                )
            if hasattr(os, "geteuid") and pre_st.st_uid != os.geteuid():
                raise UnsafeStatePathError(
                    f"refusing warm socket parent owned by uid {pre_st.st_uid}: {state_dir}"
                )
            pre_mode = stat.S_IMODE(pre_st.st_mode)
            _assert_no_special_mode_bits(
                pre_mode, "warm socket parent directory", state_dir
            )
            if (pre_mode & 0o077) != 0:
                if not _is_tightenable_warm_parent(
                    state_dir,
                    same_parent=True,
                    created_parent=False,
                    parent_mode=pre_mode,
                ):
                    raise UnsafeStatePathError(
                        f"refusing overly permissive warm socket parent mode {oct(pre_mode)}: {state_dir}"
                    )
                if same_parent and not _is_missing_or_legacy_private_socket(
                    state_fd, socket_path.name
                ):
                    raise UnsafeStatePathError(
                        f"refusing overly permissive warm socket parent mode {oct(pre_mode)}: {state_dir}"
                    )
                os.fchmod(state_fd, 0o700)
                pre_st = os.fstat(state_fd)
                if stat.S_IMODE(pre_st.st_mode) != 0o700:
                    raise UnsafeStatePathError(
                        f"unable to secure warm socket parent directory to 0700: {state_dir}"
                    )

        stack.enter_context(_resolve_override("_exclusive_file_lock", _exclusive_file_lock, _ORIG_EXCLUSIVE_FILE_LOCK)(lock_path, dir_fd=state_fd))

        if same_parent:
            sock_parent_fd = state_fd
        else:
            sock_anchor = _warm_socket_parent_anchor(socket_path.parent, state_root)
            sock_parent_fd = stack.enter_context(
                _safe_dir_fd(
                    socket_path.parent,
                    anchor=sock_anchor,
                    create=False,
                    allow_legacy_read_exec_roots=frozenset({"pact-harness"}),
                )
            )
            if sock_parent_fd is None:
                sock_created: list[bool] = []
                sock_parent_fd = stack.enter_context(
                    _safe_dir_fd(
                        socket_path.parent,
                        anchor=sock_anchor,
                        create=True,
                        created_leaf=sock_created,
                    )
                )
                assert sock_parent_fd is not None
                created_parent = bool(sock_created and sock_created[0])

        parent_st = os.fstat(sock_parent_fd)
        if not stat.S_ISDIR(parent_st.st_mode):
            raise UnsafeStatePathError(
                f"refusing non-directory warm socket parent: {socket_path.parent}"
            )
        if hasattr(os, "geteuid") and parent_st.st_uid != os.geteuid():
            raise UnsafeStatePathError(
                f"refusing warm socket parent owned by uid {parent_st.st_uid}: {socket_path.parent}"
            )
        parent_mode = stat.S_IMODE(parent_st.st_mode)
        if not created_parent:
            _assert_no_special_mode_bits(
                parent_mode, "warm socket parent directory", socket_path.parent
            )
        elif parent_mode != 0o700:
            os.fchmod(sock_parent_fd, 0o700)
            parent_st = os.fstat(sock_parent_fd)
            parent_mode = stat.S_IMODE(parent_st.st_mode)
            if parent_mode != 0o700:
                raise UnsafeStatePathError(
                    f"unable to secure warm socket parent directory to 0700: {socket_path.parent}"
                )
        if (parent_mode & 0o077) != 0:
            if not _is_missing_or_legacy_private_socket(
                sock_parent_fd, socket_path.name
            ):
                raise UnsafeStatePathError(
                    f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
                )
            if not _is_tightenable_warm_parent(
                socket_path.parent,
                same_parent=same_parent,
                created_parent=created_parent,
                parent_mode=parent_mode,
            ):
                raise UnsafeStatePathError(
                    f"refusing overly permissive warm socket parent mode {oct(parent_mode)}: {socket_path.parent}"
                )
            os.fchmod(sock_parent_fd, 0o700)
            parent_st = os.fstat(sock_parent_fd)
            if stat.S_IMODE(parent_st.st_mode) != 0o700:
                raise UnsafeStatePathError(
                    f"unable to secure warm socket parent directory to 0700: {socket_path.parent}"
                )

        canonical_socket = _canonical_warm_socket_for_fd(socket_path, sock_parent_fd)
        if canonical_socket is None:
            return False

        if _resolve_override("_validate_warm_socket", _validate_warm_socket, _ORIG_VALIDATE_WARM_SOCKET)(socket_path, state_root=state_root):
            match = _socket_matches_plugin_root(
                canonical_socket, plugin_root, state_root=state_root
            )
            if match is False:
                return False
            try:
                cur_st = os.lstat(str(canonical_socket))
                cur_inode: tuple[int, int] | None = (cur_st.st_dev, cur_st.st_ino)
            except OSError:
                cur_inode = None
            ping_status, ping_reply = _ping_warm_socket_info(canonical_socket)
            if ping_status == "ok":
                if (
                    isinstance(ping_reply, dict)
                    and ping_reply.get("status") == "ok"
                    and _plugin_roots_match(
                        ping_reply.get("plugin_root"), plugin_root
                    )
                ):
                    return True
                if isinstance(ping_reply, dict) and ping_reply.get("status") == "stale-tree":
                    _resolve_override("_wait_for_socket_release", _wait_for_socket_release, _ORIG_WAIT_FOR_SOCKET_RELEASE)(
                        canonical_socket,
                        max_wait_s=min(WARM_STALE_WAIT_S, budget_s),
                        previous_inode=cur_inode,
                    )
                    try:
                        os.stat(
                            socket_path.name,
                            dir_fd=sock_parent_fd,
                            follow_symlinks=False,
                        )
                        socket_present = True
                    except FileNotFoundError:
                        socket_present = False
                    except OSError:
                        return False
                    if socket_present:
                        if _resolve_override("_validate_warm_socket", _validate_warm_socket, _ORIG_VALIDATE_WARM_SOCKET)(
                            socket_path, state_root=state_root
                        ) and _resolve_override("_ping_warm_socket", _ping_warm_socket, _ORIG_PING_WARM_SOCKET)(
                            canonical_socket,
                            timeout_s=0.2,
                            expected_plugin_root=plugin_root,
                        ):
                            return True
                        return False
                else:
                    return False
            elif ping_status == "busy":
                # Live worker is busy handling a >250ms hook: NEVER unlink or
                # spawn a duplicate worker; let this single hook fall back cold.
                return False
            else:
                # ping_status == "dead": only unlink if no live PID owns the identity record.
                _rec_pid, pid_alive = _identity_pid_state(
                    canonical_socket, state_root=state_root
                )
                if pid_alive:
                    return False
                try:
                    os.unlink(socket_path.name, dir_fd=sock_parent_fd)
                except FileNotFoundError:
                    pass
                ident_name = identity_record_path(socket_path).name
                try:
                    ident_st = os.stat(
                        ident_name, dir_fd=sock_parent_fd, follow_symlinks=False
                    )
                except FileNotFoundError:
                    ident_st = None
                if ident_st is not None and stat.S_ISREG(ident_st.st_mode):
                    try:
                        os.unlink(ident_name, dir_fd=sock_parent_fd)
                    except FileNotFoundError:
                        pass

        try:
            proc = _resolve_override("_spawn_warm_worker_detached", _spawn_warm_worker_detached, _ORIG_SPAWN_WARM_WORKER_DETACHED)(
                python_exe=python_exe,
                plugin_root=plugin_root,
                state_root=state_root,
                socket_path=canonical_socket,
            )
        except OSError:
            return False

        deadline = time.monotonic() + max(min(WARM_SPAWN_TIMEOUT_S, budget_s), 0.1)
        ready = False
        try:
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return False
                if _resolve_override("_validate_warm_socket", _validate_warm_socket, _ORIG_VALIDATE_WARM_SOCKET)(
                    socket_path, state_root=state_root
                ) and _resolve_override("_ping_warm_socket", _ping_warm_socket, _ORIG_PING_WARM_SOCKET)(
                    canonical_socket, timeout_s=0.2, expected_plugin_root=plugin_root
                ):
                    ready = True
                    return True
                time.sleep(0.025)
            return False
        finally:
            if not ready and proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass


def _evaluate_event(
    event: EventV1,
    config: BridgeConfig,
    *,
    state_root: Path,
    adapter: AntigravityAdapter,
    timeout_s: float = DEFAULT_WARM_TIMEOUT_S,
    stderr: TextIO | None = None,
) -> tuple[Directive, ...]:
    """Evaluate one EventV1 via lazy warm worker (with stale-tree respawn), else cold engine."""
    resolved_plugin = config.plugin_root or resolve_plugin_root()
    auto_spawn = _auto_spawn_enabled(config)

    socket_path: Path | None
    if config.warm_socket is not None:
        socket_path = config.warm_socket
    elif auto_spawn:
        socket_path = default_antigravity_socket_path(state_root, resolved_plugin)
    else:
        socket_path = None

    env_overrides = {
        key: value
        for key, value in os.environ.items()
        if key in WARM_PER_REQUEST_ENV_KEYS and isinstance(value, str)
    }

    def _call_warm(sock: Path) -> dict[str, Any]:
        return WarmTransport(sock).evaluate(
            event.to_dict(),
            adapter="antigravity",
            state_root=str(state_root),
            timeout_s=timeout_s,
            env_overrides=env_overrides,
            supported_envelope_versions=[1, 2],
            required_capabilities=[TURN_STOP_CAPABILITY],
        )

    if socket_path is not None:
        if _socket_path_too_long(socket_path):
            _stderr_log(
                stderr,
                "pact-antigravity: warm socket path exceeds AF_UNIX limit; falling back to cold engine",
            )
            socket_path = None

    if socket_path is not None:
        sock_ready = _resolve_override("_validate_warm_socket", _validate_warm_socket, _ORIG_VALIDATE_WARM_SOCKET)(
            socket_path,
            state_root=state_root,
            allow_missing_permissive_owned_parent=(
                auto_spawn and resolved_plugin is not None
            ),
        )
        if sock_ready:
            match = _resolve_override("_socket_matches_plugin_root", _socket_matches_plugin_root, _ORIG_SOCKET_MATCHES_PLUGIN_ROOT)(
                socket_path, resolved_plugin, state_root=state_root
            )
            if match is False:
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker plugin_root mismatch; falling back to cold engine",
                )
                sock_ready = False
            elif match is None:
                # Unverified dead/stale socket (absent or dead-PID .identity.json):
                # never call _call_warm() directly before verifying plugin_root under lock.
                if auto_spawn and resolved_plugin is not None:
                    sock_ready = _resolve_override("_ensure_warm_worker", _ensure_warm_worker, _ORIG_ENSURE_WARM_WORKER)(
                        socket_path,
                        config=config,
                        plugin_root=resolved_plugin,
                        state_root=state_root,
                        budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
                    )
                    if not sock_ready:
                        _stderr_log(
                            stderr,
                            "pact-antigravity: warm worker auto-spawn timed out; falling back to cold engine",
                        )
                else:
                    sock_ready = False
                    _stderr_log(
                        stderr,
                        "pact-antigravity: warm worker unreachable; falling back to cold engine",
                    )
        elif auto_spawn and resolved_plugin is not None:
            sock_ready = _resolve_override("_ensure_warm_worker", _ensure_warm_worker, _ORIG_ENSURE_WARM_WORKER)(
                socket_path,
                config=config,
                plugin_root=resolved_plugin,
                state_root=state_root,
                budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
            )
            if not sock_ready:
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker auto-spawn timed out; falling back to cold engine",
                )
        else:
            _stderr_log(
                stderr,
                "pact-antigravity: warm worker unreachable; falling back to cold engine",
            )

        if sock_ready:
            validate_fn = _resolve_override(
                "_validate_warm_socket", _validate_warm_socket, _ORIG_VALIDATE_WARM_SOCKET
            )
            if validate_fn is _ORIG_VALIDATE_WARM_SOCKET:
                connect_socket, canon_reason = _canonical_existing_warm_socket(
                    socket_path, state_root=state_root
                )
            else:
                connect_socket, canon_reason = socket_path, None
            if connect_socket is None:
                if canon_reason == "path_too_long":
                    _stderr_log(
                        stderr,
                        "pact-antigravity: canonical warm socket path exceeds AF_UNIX limit; falling back to cold engine",
                    )
                else:
                    _stderr_log(
                        stderr,
                        "pact-antigravity: warm worker socket parent missing; falling back to cold engine",
                    )
                sock_ready = False

        if sock_ready:
            assert connect_socket is not None
            try:
                pre_st = os.lstat(str(connect_socket))
                prev_inode: tuple[int, int] | None = (pre_st.st_dev, pre_st.st_ino)
            except OSError:
                prev_inode = None
            response = _call_warm(connect_socket)
            if response.get("status") == "ok" and isinstance(
                response.get("envelope"), Mapping
            ):
                return envelope_from_dict(response["envelope"]).directives

            error_msg = str(response.get("error") or "warm worker evaluation failed")
            if _is_socket_connect_failure(error_msg):
                if auto_spawn and resolved_plugin is not None:
                    if _resolve_override("_ensure_warm_worker", _ensure_warm_worker, _ORIG_ENSURE_WARM_WORKER)(
                        socket_path,
                        config=config,
                        plugin_root=resolved_plugin,
                        state_root=state_root,
                        budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
                    ):
                        if validate_fn is _ORIG_VALIDATE_WARM_SOCKET:
                            retry_sock, _retry_reason = _canonical_existing_warm_socket(
                                socket_path, state_root=state_root
                            )
                        else:
                            retry_sock = socket_path
                        if retry_sock is not None:
                            retry = _call_warm(retry_sock)
                            if retry.get("status") == "ok" and isinstance(
                                retry.get("envelope"), Mapping
                            ):
                                return envelope_from_dict(retry["envelope"]).directives
                            retry_err = str(retry.get("error") or "warm worker retry failed")
                            if not _is_socket_connect_failure(
                                retry_err
                            ) and not _is_pre_dispatch_worker_exit(retry, retry_err):
                                raise AntigravityBridgeError(retry_err)
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker unreachable; falling back to cold engine",
                )
            elif _is_pre_dispatch_worker_exit(response, error_msg):
                _resolve_override(
                    "_wait_for_socket_release",
                    _wait_for_socket_release,
                    _ORIG_WAIT_FOR_SOCKET_RELEASE,
                )(
                    connect_socket,
                    max_wait_s=min(WARM_STALE_WAIT_S, timeout_s),
                    previous_inode=prev_inode,
                )
                if auto_spawn and resolved_plugin is not None:
                    if _resolve_override("_ensure_warm_worker", _ensure_warm_worker, _ORIG_ENSURE_WARM_WORKER)(
                        socket_path,
                        config=config,
                        plugin_root=resolved_plugin,
                        state_root=state_root,
                        budget_s=min(WARM_SPAWN_TIMEOUT_S, timeout_s),
                    ):
                        if validate_fn is _ORIG_VALIDATE_WARM_SOCKET:
                            retry_sock, _retry_reason = _canonical_existing_warm_socket(
                                socket_path, state_root=state_root
                            )
                        else:
                            retry_sock = socket_path
                        if retry_sock is not None:
                            retry = _call_warm(retry_sock)
                            if retry.get("status") == "ok" and isinstance(
                                retry.get("envelope"), Mapping
                            ):
                                return envelope_from_dict(retry["envelope"]).directives
                            retry_err = str(
                                retry.get("error") or "warm worker stale-tree retry failed"
                            )
                            if not _is_socket_connect_failure(
                                retry_err
                            ) and not _is_pre_dispatch_worker_exit(retry, retry_err):
                                raise AntigravityBridgeError(retry_err)
                _stderr_log(
                    stderr,
                    "pact-antigravity: warm worker stale-tree respawn failed; falling back to cold engine",
                )
            else:
                raise AntigravityBridgeError(error_msg)

    engine_config = config_for(
        adapter_id="antigravity",
        plugin_root=resolved_plugin,
        state_root=state_root,
        python=config.python,
    )
    envelope = _resolve_override("engine_evaluate", engine_evaluate, _ORIG_ENGINE_EVALUATE)(event, engine_config, adapter=adapter)
    return envelope.directives


_ORIG_EXCLUSIVE_FILE_LOCK = _exclusive_file_lock
_ORIG_READ_PROC_STAT = _read_proc_stat
_ORIG_SPAWN_WARM_WORKER_DETACHED = _spawn_warm_worker_detached
_ORIG_WAIT_FOR_SOCKET_RELEASE = _wait_for_socket_release
_ORIG_VALIDATE_WARM_SOCKET = _validate_warm_socket
_ORIG_PING_WARM_SOCKET = _ping_warm_socket
_ORIG_SOCKET_MATCHES_PLUGIN_ROOT = _socket_matches_plugin_root
_ORIG_ENSURE_WARM_WORKER = _ensure_warm_worker
_ORIG_ENGINE_EVALUATE = engine_evaluate
