"""Authoritative, containment-safe projection of board state for vendored hooks.

Location: python/src/pact_harness/mcp/board_legacy.py
Summary: Atomically projects canonical MCP board teams and tasks into
         ``teams/<team>/config.json`` and ``tasks/<team>/<id>.json`` with
         ``<namespace>/legacy-project.json`` ownership binding, rollback, and
         Antigravity-only safe adoption of bridge-mirrored team configs.
Used by: pact_harness.mcp.board (LegacyTransaction).
"""

from __future__ import annotations

import copy
import datetime as dt
import errno
import fcntl
import json
import os
import re
import secrets
import stat
import unicodedata
from pathlib import Path
from typing import Any, Mapping

from ..paths import is_cwd_or_home, resolve_reject_eloop
from .board import (
    BoardError,
    _validate_namespace,
    is_lead_impersonating_value,
)
from .board_journal import VALID_NAMESPACES, _is_foreign_owner, _scrub_json_surrogates

FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_LEGACY_BYTES = 32 * 1024 * 1024
BINDING_VERSION = 1
ANTIGRAVITY_BRIDGE_MARKER = "antigravity-bridge"
SHARED_LOCK_DIR = "pact-harness"
SHARED_LOCK_FILE = ".legacy-projection.lock"
_LOCK_ACQUIRE_MAX_ATTEMPTS = 16
_BRIDGE_TEAM_ALLOWED_ENTRIES: frozenset[str] = frozenset(
    {"config.json", ".config.lock", "inboxes"}
)
SAFE_COMPONENT = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_VENDORED_SESSION_TEAM_RE = re.compile(r"^session-[a-f0-9-]{1,56}$")
CONFLICT_MESSAGE = (
    "this legacy root is bound to another canonical project; pass an empty absolute "
    "legacy_root for this project and set the vendored hooks' CLAUDE_CONFIG_DIR to it"
)


def _dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _file_flags(extra: int) -> int:
    return extra | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)


def _safe_component(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 64:
        raise BoardError("malformed_state", f"{label} is not a safe storage component")
    normalized = unicodedata.normalize("NFKC", value)
    if normalized != value or SAFE_COMPONENT.fullmatch(value) is None:
        raise BoardError("malformed_state", f"{label} is not a safe storage component")
    return value


_is_cwd_or_home = is_cwd_or_home


_UNSAFE_PATH_CONTROL_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)


def _has_lone_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _has_unsafe_control_char(text: str) -> bool:
    """Return True when ``text`` contains NUL, C0, DEL/C1, line-separator, or bidi controls."""
    return bool(_UNSAFE_PATH_CONTROL_RE.search(text))


def _has_relative_dot_segment(raw_text: str) -> bool:
    """Return True when ``raw_text`` contains any raw ``.`` or ``..`` path segment."""
    normalized = raw_text
    if os.sep and os.sep != "/":
        normalized = normalized.replace(os.sep, "/")
    if os.altsep and os.altsep != "/":
        normalized = normalized.replace(os.altsep, "/")
    return any(segment in (".", "..") for segment in normalized.split("/"))


def _is_real_dir_lstat(path: Path) -> bool:
    """Return True only when ``path`` is a real non-symlink directory via ``os.lstat``."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _encoded(value: Any) -> bytes:
    return (
        json.dumps(
            _scrub_json_surrogates(value),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def _joined_at(value: str) -> int:
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise BoardError("malformed_state", "legacy member joined_at must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise BoardError("malformed_state", "legacy member joined_at must be timezone-aware")
    return int(parsed.timestamp() * 1000)


def _team_config(state: Mapping[str, Any], team: Mapping[str, Any]) -> dict[str, Any]:
    canonical_path = state["project"]["canonical_path"]
    team_name = _safe_component(team["name"], "team name")
    created_at = team["created_at"]
    lead = team["lead"]
    members = [
        {
            "agentId": f"{lead['name']}@{team_name}",
            "name": lead["name"],
            "agentType": lead["agent_type"],
            "cwd": canonical_path,
            "joinedAt": _joined_at(lead.get("joined_at") or created_at),
            "backendType": "in-process",
        }
    ]
    for member in sorted(team["members"].values(), key=lambda item: item["name"]):
        if not member.get("active", True) or not member.get("joined_at"):
            continue
        name = _safe_component(member["name"], "member name")
        members.append(
            {
                "agentId": f"{name}@{team_name}",
                "name": name,
                "agentType": member["agent_type"],
                "cwd": canonical_path,
                "joinedAt": _joined_at(member["joined_at"]),
                "backendType": "in-process",
            }
        )
    return {
        "name": team_name,
        "description": f"PACT board team for session {team['session_id']}",
        "createdAt": created_at,
        "leadAgentId": f"{lead['name']}@{team_name}",
        "leadSessionId": team["session_id"],
        "members": members,
    }


def _resolve_contained_bridge_cwd(
    cwd: Any,
    canonical_project_path: Path,
    *,
    relative: str,
) -> Path:
    """Resolve an Antigravity bridge member cwd without requiring deleted worktrees to exist (R14-B2/R15-S1/R60-C-S1).

    Walks components top-down with ``os.lstat`` and ``Path.resolve(strict=True)``
    so deleted git worktrees and legitimate POSIX trailing-space directories
    under the project stay valid while raw ``.``/``..`` segments, leading
    whitespace, ASCII control characters, relative paths, file prefixes,
    symlink loops (self or multi-hop), and all dangling symlinks fail closed.
    """
    if (
        not isinstance(cwd, str)
        or not cwd.strip()
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cwd)
        or not cwd.startswith("/")
    ):
        raise BoardError("malformed_state", f"legacy bridge member cwd is invalid: {relative}")
    raw_segments = cwd.split("/")
    if any(segment in (".", "..") for segment in raw_segments):
        raise BoardError(
            "malformed_state",
            f"legacy bridge member cwd must not contain '.' or '..' segments: {relative}",
        )
    parts = [segment for segment in raw_segments if segment]
    cur = Path("/")
    for idx, part in enumerate(parts):
        candidate = cur / part
        try:
            st = os.lstat(candidate)
        except FileNotFoundError:
            try:
                cur_resolved = cur.resolve(strict=True)
            except (OSError, RuntimeError, ValueError) as exc:
                raise BoardError(
                    "malformed_state",
                    f"legacy bridge member cwd cannot be resolved: {relative}",
                ) from exc
            if not _is_real_dir_lstat(cur_resolved):
                raise BoardError(
                    "malformed_state",
                    f"legacy bridge member cwd prefix is not a directory: {relative}",
                )
            if cur_resolved != canonical_project_path and not cur_resolved.is_relative_to(
                canonical_project_path
            ):
                raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
            return cur_resolved.joinpath(*parts[idx:])
        except (OSError, ValueError) as exc:
            raise BoardError(
                "malformed_state",
                f"legacy bridge member cwd cannot be inspected: {relative}",
            ) from exc

        if stat.S_ISLNK(st.st_mode):
            try:
                resolved_link = candidate.resolve(strict=True)
            except FileNotFoundError as exc:
                try:
                    nonstrict_target = resolve_reject_eloop(candidate)
                except (OSError, RuntimeError, ValueError):
                    nonstrict_target = None
                if (
                    nonstrict_target is not None
                    and nonstrict_target != canonical_project_path
                    and not nonstrict_target.is_relative_to(canonical_project_path)
                ):
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE) from exc
                raise BoardError(
                    "malformed_state",
                    f"legacy bridge member cwd contains a dangling symlink: {relative}",
                ) from exc
            except (OSError, RuntimeError, ValueError) as exc:
                raise BoardError(
                    "malformed_state",
                    f"legacy bridge member cwd cannot be resolved: {relative}",
                ) from exc
            if not _is_real_dir_lstat(resolved_link):
                raise BoardError(
                    "malformed_state",
                    f"legacy bridge member cwd symlink target is not a directory: {relative}",
                )
            cur = resolved_link
        else:
            if not stat.S_ISDIR(st.st_mode):
                raise BoardError(
                    "malformed_state",
                    f"legacy bridge member cwd must be a directory: {relative}",
                )
            cur = candidate

    try:
        cur_resolved = cur.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise BoardError(
            "malformed_state",
            f"legacy bridge member cwd cannot be resolved: {relative}",
        ) from exc
    if not _is_real_dir_lstat(cur_resolved):
        raise BoardError(
            "malformed_state",
            f"legacy bridge member cwd must be a directory: {relative}",
        )
    if cur_resolved != canonical_project_path and not cur_resolved.is_relative_to(
        canonical_project_path
    ):
        raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
    return cur_resolved


class LegacyTransaction:
    def __init__(
        self,
        state_root: str | Path,
        state: dict[str, Any],
        requested_root: str | None = None,
        *,
        namespace: str = "kimi-code",
    ) -> None:
        self.namespace = _validate_namespace(namespace)
        self._marker_relative = f"{self.namespace}/legacy-project.json"
        self.state_root = Path(state_root)
        self.state = state
        self.requested_root = requested_root
        self._explicit_root = requested_root is not None
        self._is_custom_explicit_root = False
        self._validated_root_id: tuple[int, int] | None = None
        self._created_root_ancestors: list[Path] = []
        self.root: Path | None = None
        self.root_open_path: Path | None = None
        self.retained = False
        self.root_fd = -1
        self.shared_control_fd = -1
        self.shared_lock_fd = -1
        self.control_fd = -1
        self.lock_fd = -1
        self.marker: dict[str, Any] | None = None
        self._marker_preexisted = False
        self.snapshots: dict[str, bytes | None] = {}
        self.written: set[str] = set()
        self.created_directories: set[str] = set()
        self._created_shared_lock = False
        self._created_ns_lock = False
        self._locked_shared = False
        self._locked_ns = False
        self._shared_dir_needs_tighten = False
        self._had_legacy_root = "legacy_root" in state["project"]
        self._previous_legacy_root: Any = state["project"].get("legacy_root")
        self._preserved_bridge_members: dict[str, list[dict[str, Any]]] = {}
        self._projected_team_configs: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}

    def __enter__(self) -> LegacyTransaction:
        try:
            self.root = self._select_root()
            try:
                self.root_fd = os.open(str(self.root_open_path), _dir_flags())
            except OSError as exc:
                raise BoardError("unsafe_state", "legacy root and lock must be real non-symlink paths") from exc
            if self._explicit_root:
                self._verify_explicit_root_fd()
            # COLD-R86-S1: Read-only pre-check BEFORE creating or fchmod'ing any
            # lock directories/files inside legacy_root so refused foreign roots
            # suffer zero on-disk mutations.
            self._preflight_ownership_readonly()
            try:
                # Acquire cross-adapter/bridge shared lock BEFORE namespace lock.
                self.shared_control_fd = self._open_shared_lock_directory()
            except OSError as exc:
                raise BoardError("unsafe_state", "legacy root and lock must be real non-symlink paths") from exc
            self.shared_lock_fd, self._created_shared_lock = self._acquire_verified_lock(
                self.shared_control_fd,
                SHARED_LOCK_FILE,
                strict_mode=True,
                check_owner=True,
            )
            self._locked_shared = True
            try:
                self.control_fd = self._open_directory((self.namespace,), create=True)
            except OSError as exc:
                raise BoardError("unsafe_state", "legacy root and lock must be real non-symlink paths") from exc
            self.lock_fd, self._created_ns_lock = self._acquire_verified_lock(
                self.control_fd,
                "legacy.lock",
            )
            self._locked_ns = True
            self.marker = self._read_marker()
            self._bind_marker()
            # Tighten a pre-existing owner-owned 0755 pact-harness/ only AFTER
            # ownership is confirmed under both locks.
            self._tighten_shared_lock_directory()
            return self
        except BaseException:
            self._rollback_enter()
            raise

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        try:
            if exc_type is not None and not self.retained:
                self._rollback()
        finally:
            self._close()
        return False

    def retain(self) -> None:
        self.retained = True
        self._created_root_ancestors.clear()

    def _close(self) -> None:
        fds = (
            self.lock_fd,
            self.control_fd,
            self.shared_lock_fd,
            self.shared_control_fd,
            self.root_fd,
        )
        self.lock_fd = self.control_fd = -1
        self.shared_lock_fd = self.shared_control_fd = -1
        self.root_fd = -1
        self._locked_ns = False
        self._locked_shared = False
        for descriptor in fds:
            if descriptor >= 0:
                try:
                    os.close(descriptor)
                except OSError:
                    pass

    def _unlink_locked_if_same_inode(self, dir_fd: int, lock_fd: int, name: str) -> None:
        """Unlink ``name`` only while ``lock_fd`` is held and matches the live directory inode."""
        try:
            fd_stat = os.fstat(lock_fd)
            entry_stat = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        except OSError:
            return
        if not stat.S_ISREG(entry_stat.st_mode):
            return
        if (entry_stat.st_dev, entry_stat.st_ino) != (fd_stat.st_dev, fd_stat.st_ino):
            return
        try:
            os.unlink(name, dir_fd=dir_fd)
        except OSError:
            pass

    def _cleanup_locks_and_root(self) -> None:
        """Unlink newly created lock files while locked, prune empty lock dirs, restore legacy_root, close fds, and rmdir created root ancestors."""
        try:
            if (
                self._created_ns_lock
                and self._locked_ns
                and self.lock_fd >= 0
                and self.control_fd >= 0
            ):
                self._unlink_locked_if_same_inode(self.control_fd, self.lock_fd, "legacy.lock")
            if self.lock_fd >= 0:
                try:
                    os.close(self.lock_fd)
                except OSError:
                    pass
                self.lock_fd = -1
            self._locked_ns = False
            self._created_ns_lock = False
            if self.control_fd >= 0:
                try:
                    os.close(self.control_fd)
                except OSError:
                    pass
                self.control_fd = -1
            if self.namespace in self.created_directories and self.root_fd >= 0:
                try:
                    os.rmdir(self.namespace, dir_fd=self.root_fd)
                except OSError:
                    pass
                self.created_directories.discard(self.namespace)
            if (
                self._created_shared_lock
                and self._locked_shared
                and self.shared_lock_fd >= 0
                and self.shared_control_fd >= 0
            ):
                self._unlink_locked_if_same_inode(
                    self.shared_control_fd, self.shared_lock_fd, SHARED_LOCK_FILE
                )
            if self.shared_lock_fd >= 0:
                try:
                    os.close(self.shared_lock_fd)
                except OSError:
                    pass
                self.shared_lock_fd = -1
            self._locked_shared = False
            self._created_shared_lock = False
            if self.shared_control_fd >= 0:
                try:
                    os.close(self.shared_control_fd)
                except OSError:
                    pass
                self.shared_control_fd = -1
            if SHARED_LOCK_DIR in self.created_directories and self.root_fd >= 0:
                try:
                    os.rmdir(SHARED_LOCK_DIR, dir_fd=self.root_fd)
                except OSError:
                    pass
                self.created_directories.discard(SHARED_LOCK_DIR)
            if self._had_legacy_root:
                self.state["project"]["legacy_root"] = self._previous_legacy_root
            elif "legacy_root" in self.state["project"]:
                self.state["project"].pop("legacy_root", None)
        finally:
            self._created_ns_lock = False
            self._created_shared_lock = False
            self._locked_ns = False
            self._locked_shared = False
            self._shared_dir_needs_tighten = False
            self._close()
            for created_dir in reversed(self._created_root_ancestors):
                try:
                    os.rmdir(created_dir)
                except OSError:
                    pass
            self._created_root_ancestors.clear()

    def _rollback_enter(self) -> None:
        """Roll back ONLY lock files, empty lock dirs, and created root ancestors from __enter__."""
        self._cleanup_locks_and_root()

    def _acquire_verified_lock(
        self,
        dir_fd: int,
        name: str,
        *,
        strict_mode: bool = False,
        check_owner: bool = True,
    ) -> tuple[int, bool]:
        """Acquire LOCK_EX on ``name`` and verify the locked fd matches the live directory inode.

        Closes the POSIX flock+unlink split-brain race: if a blocked waiter wakes
        up on an unlinked/replaced inode, it closes that stale fd and retries up
        to ``_LOCK_ACQUIRE_MAX_ATTEMPTS`` times. Returns ``(fd, created)`` where
        ``created`` reflects strictly whether the final winning lock inode was
        newly created via ``O_CREAT | O_EXCL``.
        """
        for _attempt in range(_LOCK_ACQUIRE_MAX_ATTEMPTS):
            try:
                descriptor, created = self._open_lock_file(dir_fd, name)
            except OSError as exc:
                raise BoardError(
                    "unsafe_state",
                    "legacy root and lock must be real non-symlink paths",
                ) from exc
            keep_open = False
            try:
                self._check_regular(
                    descriptor,
                    name,
                    strict_mode=strict_mode,
                    check_owner=check_owner,
                )
                fd_stat = os.fstat(descriptor)
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                try:
                    entry_stat = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        "legacy root and lock must be real non-symlink paths",
                    ) from exc
                if not stat.S_ISREG(entry_stat.st_mode):
                    raise BoardError(
                        "unsafe_state",
                        f"{name} must be a regular non-symlink file",
                    )
                if (entry_stat.st_dev, entry_stat.st_ino) != (fd_stat.st_dev, fd_stat.st_ino):
                    continue
                keep_open = True
                return descriptor, created
            finally:
                if not keep_open:
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass
        raise BoardError(
            "unsafe_state",
            f"could not acquire stable lock inode after {_LOCK_ACQUIRE_MAX_ATTEMPTS} attempts: {name}",
        )

    def _open_lock_file(self, dir_fd: int, name: str) -> tuple[int, bool]:
        """Open a lock file via dir_fd and report whether this call newly created it."""
        for _ in range(4):
            try:
                descriptor = os.open(
                    name,
                    _file_flags(os.O_RDWR | os.O_CREAT | os.O_EXCL),
                    FILE_MODE,
                    dir_fd=dir_fd,
                )
                return descriptor, True
            except FileExistsError:
                try:
                    descriptor = os.open(
                        name,
                        _file_flags(os.O_RDWR),
                        dir_fd=dir_fd,
                    )
                    return descriptor, False
                except FileNotFoundError:
                    continue
        descriptor = os.open(
            name,
            _file_flags(os.O_RDWR | os.O_CREAT),
            FILE_MODE,
            dir_fd=dir_fd,
        )
        return descriptor, False

    def _expected_marker(self) -> dict[str, Any]:
        project = self.state["project"]
        assert self.root is not None
        return {
            "v": BINDING_VERSION,
            "project_id": project["id"],
            "canonical_path": project["canonical_path"],
            "legacy_root": str(self.root),
        }

    def _preflight_ownership_readonly(self) -> None:
        """Verify legacy_root ownership read-only before creating or tightening lock artifacts."""
        self._assert_no_peer_namespace_binding()
        try:
            control_fd = self._open_directory((self.namespace,), create=False)
        except FileNotFoundError:
            self._assert_unowned_root(pre_lock=True)
            return
        try:
            raw = self._read_bytes(control_fd, "legacy-project.json")
        finally:
            os.close(control_fd)
        if raw is None:
            self._assert_unowned_root(pre_lock=True)
            return
        try:
            marker = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise BoardError("malformed_state", "legacy project binding is invalid JSON") from exc
        if not isinstance(marker, dict):
            raise BoardError("malformed_state", "legacy project binding must be an object")
        if marker != self._expected_marker():
            raise BoardError("legacy_project_conflict", CONFLICT_MESSAGE)

    def _check_explicit_root_stat(self, info: os.stat_result) -> None:
        """Verify explicit legacy_root fstat is an owned, non-group/world-writable directory."""
        if not stat.S_ISDIR(info.st_mode):
            raise BoardError("unsafe_state", "legacy root must be a directory")
        if _is_foreign_owner(info):
            raise BoardError("unsafe_state", "legacy root must be owned by the current user")
        if stat.S_IMODE(info.st_mode) & 0o022:
            raise BoardError(
                "unsafe_state",
                "legacy root must not be group- or world-writable",
            )

    def _verify_explicit_root_fd(self) -> None:
        """Verify self.root_fd matches the validated explicit legacy_root inode, owner, and mode."""
        info = os.fstat(self.root_fd)
        self._check_explicit_root_stat(info)
        if (
            self._validated_root_id is not None
            and (info.st_dev, info.st_ino) != self._validated_root_id
        ):
            raise BoardError("unsafe_state", "legacy root changed during inspection")

    def _open_platform_alias_ancestor(self, candidate: Path, *, euid: int) -> tuple[Path, int]:
        """Resolve and safely open a root-owned OS platform-alias directory ancestor."""
        try:
            resolved_alias = Path(os.path.realpath(candidate, strict=True))
            alias_lstat = os.lstat(resolved_alias)
        except (OSError, RuntimeError, ValueError) as exc:
            raise BoardError(
                "unsafe_state",
                "legacy_root platform alias ancestor cannot be resolved",
            ) from exc
        if _has_lone_surrogate(str(resolved_alias)):
            raise BoardError(
                "invalid_legacy_root",
                "legacy_root must be valid UTF-8 without lone surrogates",
            )
        if stat.S_ISLNK(alias_lstat.st_mode) or not stat.S_ISDIR(alias_lstat.st_mode):
            raise BoardError(
                "unsafe_state",
                "legacy_root platform alias ancestor is not a real directory",
            )
        if alias_lstat.st_uid not in (0, euid):
            raise BoardError(
                "unsafe_state",
                "legacy_root platform alias ancestor is owned by another user",
            )
        try:
            next_fd = os.open(str(resolved_alias), _dir_flags())
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                "legacy_root platform alias ancestor cannot be opened safely",
            ) from exc
        try:
            alias_fstat = os.fstat(next_fd)
            if (
                not stat.S_ISDIR(alias_fstat.st_mode)
                or (alias_fstat.st_dev, alias_fstat.st_ino)
                != (alias_lstat.st_dev, alias_lstat.st_ino)
                or alias_fstat.st_uid not in (0, euid)
            ):
                raise BoardError(
                    "unsafe_state",
                    "legacy_root platform alias ancestor changed during inspection",
                )
        except BaseException:
            os.close(next_fd)
            raise
        return resolved_alias, next_fd

    def _resolve_explicit_root_readonly(self, raw_path: Path) -> Path | None:
        """Read-only walk of ``raw_path`` resolving ONLY root-owned platform-alias ancestors.

        Creates zero directories. Refuses leaf symlinks and user-owned/foreign
        symlink ancestors with ``unsafe_state``. Returns the safely resolved path
        (including any uncreated lexical suffix) or ``None`` if a non-symlink
        component cannot be traversed.
        """
        parts = raw_path.parts[1:]
        if not parts:
            return None
        is_posix = os.name == "posix" and hasattr(os, "geteuid")
        euid = os.geteuid() if is_posix else None
        try:
            cur_fd = os.open(raw_path.anchor, _dir_flags())
        except OSError:
            return None
        cur = Path(raw_path.anchor)
        try:
            for index, name in enumerate(parts):
                is_final = index == len(parts) - 1
                candidate = cur / name
                try:
                    entry_stat = os.stat(name, dir_fd=cur_fd, follow_symlinks=False)
                except FileNotFoundError:
                    return cur.joinpath(*parts[index:])
                except OSError:
                    return None

                if stat.S_ISLNK(entry_stat.st_mode):
                    if (
                        not is_final
                        and is_posix
                        and euid is not None
                        and euid != 0
                        and entry_stat.st_uid == 0
                    ):
                        resolved_alias, next_fd = self._open_platform_alias_ancestor(
                            candidate, euid=euid
                        )
                        os.close(cur_fd)
                        cur_fd = next_fd
                        cur = resolved_alias
                        continue
                    raise BoardError(
                        "unsafe_state",
                        "legacy_root must not traverse or target symlinks",
                    )

                if is_final:
                    return candidate

                if not stat.S_ISDIR(entry_stat.st_mode):
                    return None

                try:
                    next_fd = os.open(name, _dir_flags(), dir_fd=cur_fd)
                except OSError:
                    return None
                try:
                    info = os.fstat(next_fd)
                except OSError:
                    os.close(next_fd)
                    return None
                if not stat.S_ISDIR(info.st_mode) or (
                    is_posix and info.st_uid not in (0, euid)
                ):
                    os.close(next_fd)
                    return None
                os.close(cur_fd)
                cur_fd = next_fd
                cur = candidate
            return cur
        finally:
            os.close(cur_fd)

    def _walk_and_create_explicit_root(self, raw_path: Path) -> tuple[Path, tuple[int, int]]:
        """Walk explicit legacy_root ancestors with dir_fd+O_NOFOLLOW and create missing leaves 0700.

        Refuses leaf symlinks and user-owned/foreign symlink ancestors BEFORE any
        ``mkdir`` runs. Only root-owned platform alias ancestors (for example macOS
        ``/tmp`` -> ``/private/tmp`` or ``/var`` -> ``/private/var``) are
        canonicalized when ``euid != 0``.
        """
        parts = raw_path.parts[1:]
        if not parts:
            raise BoardError("unsafe_state", "legacy_root must not be the filesystem root")
        is_posix = os.name == "posix" and hasattr(os, "geteuid")
        euid = os.geteuid() if is_posix else None
        created_paths: list[Path] = []
        try:
            cur_fd = os.open(raw_path.anchor, _dir_flags())
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                "legacy root must be an existing real directory",
            ) from exc
        cur = Path(raw_path.anchor)
        try:
            for index, name in enumerate(parts):
                is_final = index == len(parts) - 1
                candidate = cur / name
                created = False
                try:
                    entry_stat = os.stat(name, dir_fd=cur_fd, follow_symlinks=False)
                except FileNotFoundError:
                    try:
                        os.mkdir(name, DIR_MODE, dir_fd=cur_fd)
                        created = True
                        created_paths.append(candidate)
                    except FileExistsError:
                        pass
                    except OSError as exc:
                        raise BoardError(
                            "unsafe_state",
                            "legacy root must be an existing real directory",
                        ) from exc
                    try:
                        entry_stat = os.stat(name, dir_fd=cur_fd, follow_symlinks=False)
                    except OSError as exc:
                        raise BoardError(
                            "unsafe_state",
                            "legacy root must be an existing real directory",
                        ) from exc
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        "legacy root must be an existing real directory",
                    ) from exc

                if stat.S_ISLNK(entry_stat.st_mode):
                    if (
                        not is_final
                        and is_posix
                        and euid is not None
                        and euid != 0
                        and entry_stat.st_uid == 0
                    ):
                        resolved_alias, next_fd = self._open_platform_alias_ancestor(
                            candidate, euid=euid
                        )
                        os.close(cur_fd)
                        cur_fd = next_fd
                        cur = resolved_alias
                        continue
                    raise BoardError(
                        "unsafe_state",
                        "legacy_root must not traverse or target symlinks",
                    )

                if not stat.S_ISDIR(entry_stat.st_mode):
                    raise BoardError("unsafe_state", "legacy root must be a directory")

                try:
                    next_fd = os.open(name, _dir_flags(), dir_fd=cur_fd)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        "legacy root and lock must be real non-symlink paths",
                    ) from exc
                try:
                    info = os.fstat(next_fd)
                    if not stat.S_ISDIR(info.st_mode):
                        raise BoardError("unsafe_state", "legacy root must be a directory")
                    if created:
                        if _is_foreign_owner(info):
                            raise BoardError(
                                "unsafe_state",
                                "legacy root must be owned by the current user",
                            )
                        if stat.S_IMODE(info.st_mode) != DIR_MODE:
                            try:
                                os.fchmod(next_fd, DIR_MODE)
                                info = os.fstat(next_fd)
                            except OSError as exc:
                                raise BoardError(
                                    "unsafe_state",
                                    "legacy root permissions could not be set to 0700",
                                ) from exc
                            if stat.S_IMODE(info.st_mode) != DIR_MODE:
                                raise BoardError(
                                    "unsafe_state",
                                    "legacy root permissions could not be set to 0700",
                                )
                    if is_final:
                        self._check_explicit_root_stat(info)
                    elif is_posix and info.st_uid not in (0, euid):
                        raise BoardError(
                            "unsafe_state",
                            "legacy root ancestor must be owned by the current user or root",
                        )
                except BaseException:
                    os.close(next_fd)
                    raise
                os.close(cur_fd)
                cur_fd = next_fd
                cur = candidate

            final_info = os.fstat(cur_fd)
            self._check_explicit_root_stat(final_info)
            self._created_root_ancestors.extend(created_paths)
            return cur, (final_info.st_dev, final_info.st_ino)
        except BaseException:
            for created_dir in reversed(created_paths):
                try:
                    os.rmdir(created_dir)
                except OSError:
                    pass
            raise
        finally:
            os.close(cur_fd)

    def _select_root(self) -> Path:
        stored = self.state["project"].get("legacy_root")
        self._is_custom_explicit_root = False
        self._validated_root_id = None
        if self._explicit_root:
            selected = self.requested_root
            if not isinstance(selected, str) or not selected:
                raise BoardError(
                    "invalid_legacy_root",
                    "legacy_root must be a non-empty absolute path",
                )
            if _has_lone_surrogate(selected):
                raise BoardError(
                    "invalid_legacy_root",
                    "legacy_root must be valid UTF-8 without lone surrogates",
                )
            if _has_unsafe_control_char(selected):
                raise BoardError(
                    "invalid_legacy_root",
                    "legacy_root must not contain NUL or control characters",
                )
            if _has_relative_dot_segment(selected):
                raise BoardError(
                    "invalid_legacy_root",
                    "legacy_root must not contain '.' or '..' segments",
                )
            path = Path(selected)
            if not path.is_absolute() or (
                os.name == "posix"
                and (not selected.startswith("/") or path.anchor != os.sep)
            ):
                raise BoardError("invalid_legacy_root", "legacy_root must be absolute")
            if stored and Path(stored) != path:
                resolved_readonly = self._resolve_explicit_root_readonly(path)
                if resolved_readonly != Path(stored):
                    raise BoardError(
                        "legacy_root_mismatch",
                        "legacy_root is fixed at team creation and cannot be changed later",
                    )
            try:
                pre_resolved = resolve_reject_eloop(path)
            except (OSError, RuntimeError, ValueError):
                pre_resolved = None
            if pre_resolved is not None:
                if _has_lone_surrogate(str(pre_resolved)):
                    raise BoardError(
                        "invalid_legacy_root",
                        "legacy_root must be valid UTF-8 without lone surrogates",
                    )
                if _is_cwd_or_home(path):
                    raise BoardError(
                        "unsafe_state",
                        "legacy_root must not be the filesystem root, current working directory, or user home directory",
                    )
            prior_created = len(self._created_root_ancestors)
            walked_path, validated_id = self._walk_and_create_explicit_root(path)
            try:
                try:
                    canonical = walked_path.resolve(strict=True)
                except (OSError, RuntimeError, ValueError) as exc:
                    raise BoardError(
                        "unsafe_state",
                        "legacy root must be an existing real directory",
                    ) from exc
                if not _is_real_dir_lstat(canonical):
                    raise BoardError("unsafe_state", "legacy root must be a directory")
                if stored and canonical != Path(stored):
                    raise BoardError(
                        "legacy_root_mismatch",
                        "legacy_root is fixed at team creation and cannot be changed later",
                    )
                canonical_text = str(canonical)
                if _has_lone_surrogate(canonical_text):
                    raise BoardError(
                        "invalid_legacy_root",
                        "legacy_root must be valid UTF-8 without lone surrogates",
                    )
                if _is_cwd_or_home(canonical):
                    raise BoardError(
                        "unsafe_state",
                        "legacy_root must not be the filesystem root, current working directory, or user home directory",
                    )
            except BaseException:
                for created_dir in reversed(self._created_root_ancestors[prior_created:]):
                    try:
                        os.rmdir(created_dir)
                    except OSError:
                        pass
                del self._created_root_ancestors[prior_created:]
                raise
            self.root_open_path = canonical
            self._validated_root_id = validated_id
            try:
                resolved_state_root = resolve_reject_eloop(self.state_root)
            except (OSError, RuntimeError, ValueError):
                resolved_state_root = None
            self._is_custom_explicit_root = (
                resolved_state_root is None or canonical != resolved_state_root
            )
            self.state["project"]["legacy_root"] = canonical_text
            return canonical

        selected = stored or str(self.state_root)
        if not isinstance(selected, str) or not selected:
            raise BoardError("invalid_legacy_root", "legacy_root must be a non-empty absolute path")
        if _has_lone_surrogate(selected):
            raise BoardError(
                "invalid_legacy_root",
                "legacy_root must be valid UTF-8 without lone surrogates",
            )
        path = Path(selected)
        self.root_open_path = path
        if not path.is_absolute():
            raise BoardError("invalid_legacy_root", "legacy_root must be absolute")
        try:
            pre_resolved = resolve_reject_eloop(path)
        except (OSError, RuntimeError, ValueError):
            pre_resolved = None
        if pre_resolved is not None and _has_lone_surrogate(str(pre_resolved)):
            raise BoardError(
                "invalid_legacy_root",
                "legacy_root must be valid UTF-8 without lone surrogates",
            )
        try:
            path.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
            canonical = path.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise BoardError("unsafe_state", "legacy root must be an existing real directory") from exc
        if not _is_real_dir_lstat(canonical):
            raise BoardError("unsafe_state", "legacy root must be a directory")
        canonical_text = str(canonical)
        if _has_lone_surrogate(canonical_text):
            raise BoardError(
                "invalid_legacy_root",
                "legacy_root must be valid UTF-8 without lone surrogates",
            )
        self.state["project"]["legacy_root"] = canonical_text
        return canonical

    def _check_regular(
        self,
        descriptor: int,
        label: str,
        *,
        strict_mode: bool = False,
        check_owner: bool = True,
    ) -> None:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise BoardError("unsafe_state", f"{label} must be a regular non-symlink file")
        if check_owner and _is_foreign_owner(info):
            raise BoardError("unsafe_state", f"{label} must be owned by the current user")
        if strict_mode and stat.S_IMODE(info.st_mode) & 0o7077:
            raise BoardError("unsafe_state", f"{label} permissions must be 0600")

    def _open_shared_lock_directory(self) -> int:
        """Open or create SHARED_LOCK_DIR safely, tightening owner-only 0755 to 0700."""
        _safe_component(SHARED_LOCK_DIR, "legacy directory")
        created = False
        try:
            os.mkdir(SHARED_LOCK_DIR, DIR_MODE, dir_fd=self.root_fd)
            self.created_directories.add(SHARED_LOCK_DIR)
            created = True
        except FileExistsError:
            pass
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real non-symlink directory: {SHARED_LOCK_DIR}",
            ) from exc
        try:
            descriptor = os.open(SHARED_LOCK_DIR, _dir_flags(), dir_fd=self.root_fd)
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real non-symlink directory: {SHARED_LOCK_DIR}",
            ) from exc
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISDIR(info.st_mode):
                raise BoardError(
                    "unsafe_state",
                    f"legacy directory must be a real non-symlink directory: {SHARED_LOCK_DIR}",
                )
            if _is_foreign_owner(info):
                raise BoardError(
                    "unsafe_state",
                    f"legacy directory must be owned by the current user: {SHARED_LOCK_DIR}",
                )
            mode = stat.S_IMODE(info.st_mode)
            if not created:
                if mode & 0o7000:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must not have special mode bits: {SHARED_LOCK_DIR}",
                    )
                if mode & 0o022:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must not be group- or world-writable: {SHARED_LOCK_DIR}",
                    )
                if mode & 0o077:
                    assert self.root is not None
                    if _is_cwd_or_home(self.root / SHARED_LOCK_DIR):
                        raise BoardError(
                            "unsafe_state",
                            f"legacy directory must be a real 0700 directory: {SHARED_LOCK_DIR}",
                        )
                    # Defer fchmod until _bind_marker() confirms ownership under lock.
                    self._shared_dir_needs_tighten = True
            elif mode != DIR_MODE:
                try:
                    os.fchmod(descriptor, DIR_MODE)
                    info = os.fstat(descriptor)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must be a real 0700 directory: {SHARED_LOCK_DIR}",
                    ) from exc
                if stat.S_IMODE(info.st_mode) != DIR_MODE:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must be a real 0700 directory: {SHARED_LOCK_DIR}",
                    )
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    def _tighten_shared_lock_directory(self) -> None:
        """Tighten a pre-existing owner-owned 0755 SHARED_LOCK_DIR after ownership is verified."""
        if not self._shared_dir_needs_tighten or self.shared_control_fd < 0:
            return
        try:
            os.fchmod(self.shared_control_fd, DIR_MODE)
            info = os.fstat(self.shared_control_fd)
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real 0700 directory: {SHARED_LOCK_DIR}",
            ) from exc
        if stat.S_IMODE(info.st_mode) != DIR_MODE:
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real 0700 directory: {SHARED_LOCK_DIR}",
            )
        self._shared_dir_needs_tighten = False

    def _open_directory(self, parts: tuple[str, ...], *, create: bool) -> int:
        descriptor = os.dup(self.root_fd)
        walked: list[str] = []
        try:
            for part in parts:
                _safe_component(part, "legacy directory")
                walked.append(part)
                created_part = False
                if create:
                    try:
                        os.mkdir(part, DIR_MODE, dir_fd=descriptor)
                        self.created_directories.add("/".join(walked))
                        created_part = True
                    except FileExistsError:
                        pass
                try:
                    next_descriptor = os.open(part, _dir_flags(), dir_fd=descriptor)
                except FileNotFoundError:
                    raise
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must be a real non-symlink directory: {'/'.join(walked)}",
                    ) from exc
                info = os.fstat(next_descriptor)
                if not stat.S_ISDIR(info.st_mode):
                    os.close(next_descriptor)
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must be a real 0700 directory: {'/'.join(walked)}",
                    )
                if _is_foreign_owner(info):
                    os.close(next_descriptor)
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must be owned by the current user: {'/'.join(walked)}",
                    )
                if created_part and stat.S_IMODE(info.st_mode) != DIR_MODE:
                    try:
                        os.fchmod(next_descriptor, DIR_MODE)
                        info = os.fstat(next_descriptor)
                    except OSError as exc:
                        os.close(next_descriptor)
                        raise BoardError(
                            "unsafe_state",
                            f"legacy directory must be a real 0700 directory: {'/'.join(walked)}",
                        ) from exc
                if (
                    stat.S_IMODE(info.st_mode) != DIR_MODE
                    if created_part
                    else bool(stat.S_IMODE(info.st_mode) & 0o7077)
                ):
                    os.close(next_descriptor)
                    raise BoardError(
                        "unsafe_state",
                        f"legacy directory must be a real 0700 directory: {'/'.join(walked)}",
                    )
                os.close(descriptor)
                descriptor = next_descriptor
            return descriptor
        except BaseException:
            os.close(descriptor)
            raise

    def _read_bytes(
        self,
        descriptor: int,
        name: str,
        *,
        missing_ok: bool = True,
        strict_mode: bool = False,
    ) -> bytes | None:
        try:
            file_descriptor = os.open(name, _file_flags(os.O_RDONLY), dir_fd=descriptor)
        except FileNotFoundError:
            if missing_ok:
                return None
            raise
        except OSError as exc:
            raise BoardError("unsafe_state", f"{name} must be a regular non-symlink file") from exc
        try:
            self._check_regular(file_descriptor, name, strict_mode=strict_mode)
            stream = os.fdopen(file_descriptor, "rb")
        except BaseException:
            os.close(file_descriptor)
            raise
        with stream:
            data = stream.read(MAX_LEGACY_BYTES + 1)
        if len(data) > MAX_LEGACY_BYTES:
            raise BoardError("malformed_state", f"{name} exceeds the legacy size limit")
        return data

    def _read_marker(self) -> dict[str, Any] | None:
        raw = self._read_bytes(self.control_fd, "legacy-project.json")
        if raw is None:
            return None
        self.snapshots[self._marker_relative] = raw
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise BoardError("malformed_state", "legacy project binding is invalid JSON") from exc
        if not isinstance(value, dict):
            raise BoardError("malformed_state", "legacy project binding must be an object")
        self._marker_preexisted = True
        return value

    def _assert_no_peer_namespace_binding(self) -> None:
        """Refuse binding if any peer namespace already owns this legacy_root."""
        for peer_namespace in sorted(VALID_NAMESPACES):
            if peer_namespace == self.namespace:
                continue
            try:
                peer_fd = self._open_directory((peer_namespace,), create=False)
            except FileNotFoundError:
                continue
            try:
                raw = self._read_bytes(peer_fd, "legacy-project.json", missing_ok=True)
            finally:
                os.close(peer_fd)
            if raw is None:
                continue
            try:
                peer_marker = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError) as exc:
                raise BoardError(
                    "malformed_state",
                    f"legacy project binding is invalid JSON: {peer_namespace}/legacy-project.json",
                ) from exc
            if not isinstance(peer_marker, dict):
                raise BoardError(
                    "malformed_state",
                    f"legacy project binding must be an object: {peer_namespace}/legacy-project.json",
                )
            raise BoardError("legacy_project_conflict", CONFLICT_MESSAGE)

    def _bind_marker(self) -> None:
        self._assert_no_peer_namespace_binding()
        expected = self._expected_marker()
        if self.marker is None:
            self._assert_unowned_root()
            self.marker = expected
            return
        if self.marker != expected:
            raise BoardError("legacy_project_conflict", CONFLICT_MESSAGE)

    def _is_valid_antigravity_bridge_config(
        self,
        value: Any,
        team_name: str,
        *,
        require_same_project: bool = True,
    ) -> bool:
        """Verify config.json is a valid antigravity-bridge team mirror."""
        if not isinstance(value, dict):
            return False
        if value.get("mirroredBy") != ANTIGRAVITY_BRIDGE_MARKER:
            return False
        if value.get("name") != team_name:
            return False
        members = value.get("members")
        if not isinstance(members, list) or not members:
            return False
        canonical_project_path = Path(self.state["project"]["canonical_path"])
        for member in members:
            if not isinstance(member, dict):
                return False
            cwd = member.get("cwd")
            if (
                not isinstance(cwd, str)
                or not cwd.strip()
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in cwd)
            ):
                return False
            cwd_path = Path(cwd)
            if not require_same_project:
                # Untouched sibling mirrors may reference deleted git worktrees or
                # historical "." fallback cwds; skip strict existence checks.
                if cwd != "." and not cwd_path.is_absolute():
                    return False
                continue
            try:
                _resolve_contained_bridge_cwd(
                    cwd,
                    canonical_project_path,
                    relative=f"teams/{team_name}/config.json",
                )
            except BoardError:
                return False
        return True

    def _assert_antigravity_bridge_inboxes(self, entry_fd: int, team_name: str) -> None:
        """Verify inboxes/ is a 0700 dir containing only 0600 empty-message JSON witnesses."""
        try:
            inboxes_fd = os.open("inboxes", _dir_flags(), dir_fd=entry_fd)
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                f"legacy bridge inboxes must be a real non-symlink directory: teams/{team_name}/inboxes",
            ) from exc
        try:
            info = os.fstat(inboxes_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise BoardError(
                    "unsafe_state",
                    f"legacy bridge inboxes must be a real 0700 directory: teams/{team_name}/inboxes",
                )
            if _is_foreign_owner(info):
                raise BoardError(
                    "unsafe_state",
                    f"legacy bridge inboxes must be owned by the current user: teams/{team_name}/inboxes",
                )
            if stat.S_IMODE(info.st_mode) & 0o7077:
                raise BoardError(
                    "unsafe_state",
                    f"legacy bridge inboxes must be a real 0700 directory: teams/{team_name}/inboxes",
                )
            for inbox_name in os.listdir(inboxes_fd):
                try:
                    inbox_stat = os.stat(inbox_name, dir_fd=inboxes_fd, follow_symlinks=False)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy bridge inbox cannot be inspected: teams/{team_name}/inboxes/{inbox_name}",
                    ) from exc
                if stat.S_ISLNK(inbox_stat.st_mode):
                    raise BoardError(
                        "unsafe_state",
                        f"legacy bridge inbox must not be a symlink: teams/{team_name}/inboxes/{inbox_name}",
                    )
                if stat.S_ISDIR(inbox_stat.st_mode):
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
                if not stat.S_ISREG(inbox_stat.st_mode):
                    raise BoardError(
                        "unsafe_state",
                        f"legacy bridge inbox must be a regular file: teams/{team_name}/inboxes/{inbox_name}",
                    )
                if not inbox_name.endswith(".json"):
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
                try:
                    inbox_fd = os.open(inbox_name, _file_flags(os.O_RDONLY), dir_fd=inboxes_fd)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy bridge inbox must be a regular non-symlink file: teams/{team_name}/inboxes/{inbox_name}",
                    ) from exc
                try:
                    self._check_regular(
                        inbox_fd,
                        f"teams/{team_name}/inboxes/{inbox_name}",
                        strict_mode=True,
                    )
                    stream = os.fdopen(inbox_fd, "rb")
                except BaseException:
                    os.close(inbox_fd)
                    raise
                with stream:
                    raw = stream.read(MAX_LEGACY_BYTES + 1)
                if len(raw) > MAX_LEGACY_BYTES:
                    raise BoardError(
                        "malformed_state",
                        f"teams/{team_name}/inboxes/{inbox_name} exceeds the legacy size limit",
                    )
                try:
                    inbox_doc = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError, RecursionError) as exc:
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE) from exc
                if (
                    not isinstance(inbox_doc, dict)
                    or not isinstance(inbox_doc.get("messages"), list)
                    or len(inbox_doc["messages"]) != 0
                ):
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
        finally:
            os.close(inboxes_fd)

    def _assert_antigravity_bridge_team(
        self,
        teams_fd: int,
        entry: str,
        *,
        require_same_project: bool = True,
    ) -> None:
        """Verify that an existing teams/ entry is a real antigravity-bridge mirror."""
        try:
            link_info = os.stat(entry, dir_fd=teams_fd, follow_symlinks=False)
        except OSError as exc:
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real non-symlink directory: teams/{entry}",
            ) from exc
        if stat.S_ISLNK(link_info.st_mode):
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real non-symlink directory: teams/{entry}",
            )
        if stat.S_ISREG(link_info.st_mode):
            raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
        if not stat.S_ISDIR(link_info.st_mode):
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real non-symlink directory: teams/{entry}",
            )
        try:
            _safe_component(entry, "legacy team")
        except BoardError as exc:
            if not (
                not require_same_project
                and isinstance(entry, str)
                and len(entry) <= 64
                and unicodedata.normalize("NFKC", entry) == entry
                and _VENDORED_SESSION_TEAM_RE.fullmatch(entry) is not None
            ):
                raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE) from exc
        try:
            entry_fd = os.open(entry, _dir_flags(), dir_fd=teams_fd)
        except OSError as exc:
            if exc.errno == errno.ENOTDIR:
                raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE) from exc
            raise BoardError(
                "unsafe_state",
                f"legacy directory must be a real non-symlink directory: teams/{entry}",
            ) from exc
        try:
            info = os.fstat(entry_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise BoardError(
                    "unsafe_state",
                    f"legacy directory must be a real 0700 directory: teams/{entry}",
                )
            if _is_foreign_owner(info):
                raise BoardError(
                    "unsafe_state",
                    f"legacy directory must be owned by the current user: teams/{entry}",
                )
            if stat.S_IMODE(info.st_mode) & 0o7077:
                raise BoardError(
                    "unsafe_state",
                    f"legacy directory must be a real 0700 directory: teams/{entry}",
                )
            for child in os.listdir(entry_fd):
                try:
                    child_info = os.stat(child, dir_fd=entry_fd, follow_symlinks=False)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        f"legacy bridge entry cannot be inspected: teams/{entry}/{child}",
                    ) from exc
                if stat.S_ISLNK(child_info.st_mode):
                    raise BoardError(
                        "unsafe_state",
                        f"legacy bridge team must not contain symlinks: teams/{entry}/{child}",
                    )
                if child not in _BRIDGE_TEAM_ALLOWED_ENTRIES:
                    if not stat.S_ISREG(child_info.st_mode) and not stat.S_ISDIR(child_info.st_mode):
                        raise BoardError(
                            "unsafe_state",
                            f"legacy bridge team contains non-regular entry: teams/{entry}/{child}",
                        )
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
                if child == ".config.lock":
                    try:
                        lock_fd = os.open(child, _file_flags(os.O_RDONLY), dir_fd=entry_fd)
                    except OSError as exc:
                        raise BoardError(
                            "unsafe_state",
                            f"legacy bridge lock must be a regular non-symlink file: teams/{entry}/{child}",
                        ) from exc
                    try:
                        self._check_regular(lock_fd, f"teams/{entry}/{child}", strict_mode=True)
                    finally:
                        os.close(lock_fd)
                elif child == "inboxes":
                    self._assert_antigravity_bridge_inboxes(entry_fd, entry)
            raw = self._read_bytes(
                entry_fd, "config.json", missing_ok=True, strict_mode=True
            )
        finally:
            os.close(entry_fd)
        if raw is None:
            raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE) from exc
        if not self._is_valid_antigravity_bridge_config(
            value, entry, require_same_project=require_same_project
        ):
            raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)

    def _assert_unowned_root(self, *, pre_lock: bool = False) -> None:
        if self._is_custom_explicit_root:
            try:
                root_entries = os.listdir(self.root_fd)
            except OSError as exc:
                raise BoardError(
                    "unsafe_state",
                    "legacy root could not be inspected",
                ) from exc
            if pre_lock:
                if root_entries:
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
                return
            if self._shared_dir_needs_tighten:
                raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
            allowed_root_entries = {SHARED_LOCK_DIR, self.namespace}
            if any(entry not in allowed_root_entries for entry in root_entries):
                raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
            if self.shared_control_fd >= 0:
                try:
                    shared_entries = os.listdir(self.shared_control_fd)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        "legacy shared lock directory could not be inspected",
                    ) from exc
                if any(entry != SHARED_LOCK_FILE for entry in shared_entries):
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
            if self.control_fd >= 0:
                try:
                    control_entries = os.listdir(self.control_fd)
                except OSError as exc:
                    raise BoardError(
                        "unsafe_state",
                        "legacy namespace directory could not be inspected",
                    ) from exc
                if any(entry != "legacy.lock" for entry in control_entries):
                    raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
            return

        for name in ("teams", "tasks"):
            try:
                descriptor = self._open_directory((name,), create=False)
            except OSError as exc:
                if exc.errno == errno.ENOENT:
                    continue
                raise
            try:
                entries = os.listdir(descriptor)
                if not entries:
                    continue
                if self.namespace == "antigravity" and name == "teams":
                    projected_teams = {
                        team["name"]
                        for team in self.state["teams"].values()
                        if isinstance(team, Mapping) and isinstance(team.get("name"), str)
                    }
                    for entry in entries:
                        self._assert_antigravity_bridge_team(
                            descriptor,
                            entry,
                            require_same_project=(entry in projected_teams),
                        )
                    continue
                raise BoardError("legacy_root_unowned", CONFLICT_MESSAGE)
            finally:
                os.close(descriptor)

    def _normalize_bridge_member(
        self,
        entry: Any,
        *,
        team_name: str,
        lead_name: str,
        canonical_project_path: Path,
        relative: str,
    ) -> dict[str, Any]:
        """Strictly validate and normalize one Antigravity bridge-mirrored member (R13-S3)."""
        if not isinstance(entry, dict):
            raise BoardError("malformed_state", f"legacy bridge member must be an object: {relative}")
        raw_name = entry.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise BoardError("malformed_state", f"legacy bridge member name is invalid: {relative}")
        name = _safe_component(raw_name, "member name")
        if (
            name == lead_name
            or is_lead_impersonating_value(raw_name)
            or is_lead_impersonating_value(name)
        ):
            raise BoardError("malformed_state", f"legacy bridge member cannot impersonate lead: {relative}")
        agent_type = entry.get("agentType")
        if not isinstance(agent_type, str) or not agent_type.strip():
            raise BoardError("malformed_state", f"legacy bridge member agentType is invalid: {relative}")
        if is_lead_impersonating_value(agent_type):
            raise BoardError(
                "malformed_state",
                f"legacy bridge member agentType cannot impersonate lead: {relative}",
            )
        joined_at = entry.get("joinedAt")
        if type(joined_at) is not int or joined_at < 0:
            raise BoardError("malformed_state", f"legacy bridge member joinedAt is invalid: {relative}")
        _resolve_contained_bridge_cwd(
            entry.get("cwd"),
            canonical_project_path,
            relative=relative,
        )
        return {
            "agentId": f"{name}@{team_name}",
            "name": name,
            "agentType": agent_type.strip(),
            "cwd": str(canonical_project_path),
            "joinedAt": joined_at,
            "backendType": "in-process",
            "mirroredBy": ANTIGRAVITY_BRIDGE_MARKER,
        }

    def _extract_preserved_bridge_members(
        self,
        value: dict[str, Any],
        *,
        team_name: str,
        relative: str,
        top_level_mirrored: bool,
    ) -> list[dict[str, Any]]:
        """Extract and validate Antigravity bridge-mirrored non-lead members from config.json."""
        members = value.get("members")
        if members is None:
            return []
        if not isinstance(members, list):
            raise BoardError("malformed_state", f"legacy team members must be a list: {relative}")
        team_entry = self._projected_team_configs.get(relative)
        lead_name = str(team_entry[0]["lead"]["name"]) if team_entry is not None else "team-lead"
        canonical_project_path = Path(self.state["project"]["canonical_path"])
        preserved: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for entry in members:
            if not isinstance(entry, dict):
                raise BoardError("malformed_state", f"legacy team member must be an object: {relative}")
            if top_level_mirrored:
                if entry.get("name") == lead_name:
                    continue
                if "mirroredBy" in entry and entry.get("mirroredBy") != ANTIGRAVITY_BRIDGE_MARKER:
                    raise BoardError(
                        "malformed_state",
                        f"legacy bridge member mirroredBy is invalid: {relative}",
                    )
            else:
                if "mirroredBy" not in entry:
                    continue
                if entry.get("mirroredBy") != ANTIGRAVITY_BRIDGE_MARKER:
                    raise BoardError(
                        "malformed_state",
                        f"legacy bridge member mirroredBy is invalid: {relative}",
                    )
            normalized = self._normalize_bridge_member(
                entry,
                team_name=team_name,
                lead_name=lead_name,
                canonical_project_path=canonical_project_path,
                relative=relative,
            )
            if normalized["name"] in seen_names:
                raise BoardError(
                    "malformed_state",
                    f"duplicate legacy bridge member {normalized['name']}: {relative}",
                )
            seen_names.add(normalized["name"])
            preserved.append(normalized)
        return preserved

    def _merge_preserved_bridge_members(
        self,
        team: Mapping[str, Any],
        config: dict[str, Any],
        preserved: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Merge validated bridge-mirrored members into an Antigravity team config (R13-S3)."""
        lead_name = str(team["lead"]["name"])
        board_members_by_name = {
            member["name"]: member
            for member in team["members"].values()
            if isinstance(member, Mapping) and isinstance(member.get("name"), str)
        }
        non_lead_by_name: dict[str, dict[str, Any]] = {
            member["name"]: member for member in config["members"][1:]
        }
        for mirrored in preserved:
            member_name = mirrored["name"]
            if member_name == lead_name:
                continue
            board_member = board_members_by_name.get(member_name)
            if board_member is not None:
                if not board_member.get("active", True):
                    continue
                if board_member.get("joined_at"):
                    continue
            if member_name not in non_lead_by_name:
                non_lead_by_name[member_name] = mirrored
        merged = dict(config)
        merged["members"] = [
            config["members"][0],
            *(non_lead_by_name[name] for name in sorted(non_lead_by_name)),
        ]
        return merged

    def _validate_existing(self, relative: str, identity: tuple[str, str]) -> None:
        parts = tuple(relative.split("/"))
        is_antigravity_team_config = (
            self.namespace == "antigravity"
            and len(parts) == 3
            and parts[0] == "teams"
            and parts[2] == "config.json"
        )
        descriptor = self._open_directory(parts[:-1], create=True)
        try:
            raw = self._read_bytes(
                descriptor,
                parts[-1],
                strict_mode=is_antigravity_team_config,
            )
            self.snapshots[relative] = raw
        finally:
            os.close(descriptor)
        if raw is None:
            return
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise BoardError("malformed_state", f"legacy file is invalid JSON: {relative}") from exc
        if not isinstance(value, dict) or value.get(identity[0]) != identity[1]:
            raise BoardError("malformed_state", f"legacy file identity is invalid: {relative}")
        if is_antigravity_team_config:
            top_level_mirrored = value.get("mirroredBy") == ANTIGRAVITY_BRIDGE_MARKER
            if top_level_mirrored:
                teams_fd = self._open_directory(("teams",), create=False)
                try:
                    self._assert_antigravity_bridge_team(
                        teams_fd,
                        parts[1],
                        require_same_project=True,
                    )
                finally:
                    os.close(teams_fd)
            preserved = self._extract_preserved_bridge_members(
                value,
                team_name=parts[1],
                relative=relative,
                top_level_mirrored=top_level_mirrored,
            )
            if preserved:
                self._preserved_bridge_members[relative] = preserved

    def _validate_task_population(self, team_name: str, tasks: Mapping[str, Any]) -> None:
        descriptor = self._open_directory(("tasks", team_name), create=True)
        try:
            expected = {f"{_safe_component(task_id, 'task id')}.json" for task_id in tasks}
            for name in os.listdir(descriptor):
                if name.startswith(".") or not name.endswith(".json"):
                    continue
                if name not in expected:
                    raise BoardError(
                        "legacy_state_drift",
                        f"unknown legacy task is preserved and blocks projection: tasks/{team_name}/{name}",
                    )
        finally:
            os.close(descriptor)

    def project(self) -> None:
        plans: list[tuple[str, bytes, tuple[str, str]]] = []
        owners: dict[str, str] = {}
        self._preserved_bridge_members.clear()
        self._projected_team_configs.clear()
        assert self.root is not None and self.marker is not None
        marker_relative = self._marker_relative
        if marker_relative not in self.snapshots:
            plans.append((marker_relative, _encoded(self.marker), ("project_id", self.marker["project_id"])))
        for team in self.state["teams"].values():
            team_name = _safe_component(team["name"], "team name")
            config = _team_config(self.state, team)
            config_relative = f"teams/{team_name}/config.json"
            self._projected_team_configs[config_relative] = (team, config)
            task_relatives = [
                f"tasks/{team_name}/{_safe_component(task_id, 'task id')}.json"
                for task_id in team["tasks"]
            ]
            for relative in (config_relative, *task_relatives):
                if relative in owners:
                    raise BoardError(
                        "legacy_team_conflict",
                        f"legacy team name is already bound to another session: {team_name}",
                    )
                owners[relative] = team["id"]
            plans.append(
                (
                    config_relative,
                    _encoded(config),
                    ("leadSessionId", config["leadSessionId"]),
                )
            )
            self._validate_task_population(team_name, team["tasks"])
            for task_id, task in team["tasks"].items():
                identifier = _safe_component(task_id, "task id")
                plans.append(
                    (
                        f"tasks/{team_name}/{identifier}.json",
                        _encoded(copy.deepcopy(task)),
                        ("id", identifier),
                    )
                )
        for relative, _data, identity in plans:
            self._validate_existing(relative, identity)
        final_plans: list[tuple[str, bytes, tuple[str, str]]] = []
        for relative, data, identity in plans:
            preserved = (
                self._preserved_bridge_members.get(relative)
                if self.namespace == "antigravity"
                else None
            )
            if preserved:
                team, config = self._projected_team_configs[relative]
                merged_config = self._merge_preserved_bridge_members(team, config, preserved)
                data = _encoded(merged_config)
            final_plans.append((relative, data, identity))
        for relative, data, _identity in final_plans:
            self._atomic_write(relative, data)

    def _atomic_write(self, relative: str, data: bytes) -> None:
        parts = tuple(relative.split("/"))
        descriptor = self._open_directory(parts[:-1], create=True)
        temporary = f".{parts[-1]}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
        try:
            file_descriptor = os.open(
                temporary,
                _file_flags(os.O_WRONLY | os.O_CREAT | os.O_EXCL),
                FILE_MODE,
                dir_fd=descriptor,
            )
            try:
                with os.fdopen(file_descriptor, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, parts[-1], src_dir_fd=descriptor, dst_dir_fd=descriptor)
                self.written.add(relative)
                os.fsync(descriptor)
            except BaseException:
                try:
                    os.unlink(temporary, dir_fd=descriptor)
                except OSError:
                    pass
                raise
        finally:
            os.close(descriptor)

    def _rollback(self) -> None:
        failures: list[str] = []
        for relative in sorted(self.written, reverse=True):
            previous = self.snapshots.get(relative)
            try:
                if previous is None:
                    parts = tuple(relative.split("/"))
                    descriptor = self._open_directory(parts[:-1], create=False)
                    try:
                        os.unlink(parts[-1], dir_fd=descriptor)
                    finally:
                        os.close(descriptor)
                else:
                    self._atomic_write(relative, previous)
            except OSError:
                failures.append(relative)
        lock_dirs = {SHARED_LOCK_DIR, self.namespace}
        for relative in sorted(
            (item for item in self.created_directories if item not in lock_dirs),
            key=lambda item: item.count("/"),
            reverse=True,
        ):
            parts = tuple(relative.split("/"))
            try:
                descriptor = (
                    self._open_directory(parts[:-1], create=False)
                    if parts[:-1]
                    else os.dup(self.root_fd)
                )
                try:
                    os.rmdir(parts[-1], dir_fd=descriptor)
                finally:
                    os.close(descriptor)
                self.created_directories.discard(relative)
            except OSError:
                pass
        if failures:
            raise BoardError(
                "legacy_rollback_failed",
                f"legacy projection rollback failed for: {', '.join(failures)}",
            )
        if not self._marker_preexisted:
            self._cleanup_locks_and_root()
