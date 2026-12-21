"""Content-addressed archive storage for exact executed script bytes.

The archive is deliberately boring: SHA-256 names each object, published
objects are normalized to mode 0444 as accident protection rather than a
security boundary, and verification checks bytes against their names.

Generator writes and normalization use POSIX dir_fd-relative descriptor checks
below the resolved archive root. They are not a concurrency or same-user
rename guarantee. Verification and audit remain read-only and report defects
without repairing them.
"""
from __future__ import annotations

from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
from typing import Any


_SHA256_NAME_RE = re.compile(r"[0-9a-f]{64}")
_NOT_DIRECTORY_ERRNOS = frozenset({errno.ELOOP, errno.ENOTDIR})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dir_open_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_directory_at(parent_fd: int, name: str, *, display_path: Path,
                       description: str, create: bool) -> int:
    flags = _dir_open_flags()
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except FileNotFoundError:
        if not create:
            raise
    except OSError as exc:
        if exc.errno in _NOT_DIRECTORY_ERRNOS:
            raise ValueError(f"{description} is not a regular directory: {display_path}: {exc}") from exc
        raise
    try:
        os.mkdir(name, 0o755, dir_fd=parent_fd)
    except FileExistsError:
        pass
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        if exc.errno in _NOT_DIRECTORY_ERRNOS:
            raise ValueError(f"{description} is not a regular directory: {display_path}: {exc}") from exc
        raise


def _open_resolved_directory(path: Path, *, create: bool, description: str) -> int:
    """Walk an absolute resolved path from / with anchored POSIX dir_fd opens."""
    if not path.is_absolute():
        raise ValueError(f"{description} must be an absolute resolved path: {path}")
    fd = os.open("/", _dir_open_flags())
    try:
        current = Path("/")
        for part in path.parts[1:]:
            if part in ("", ".", "/"):
                continue
            if part == "..":
                raise ValueError(f"{description} contains an unresolved parent component: {path}")
            current = current / part
            next_fd = _open_directory_at(fd, part, display_path=current,
                                         description=description, create=create)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _hash_open_fd(fd: int) -> str:
    os.lseek(fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
    return digest.hexdigest()


def _object_identity(entry_stat: os.stat_result) -> tuple[int, int]:
    return entry_stat.st_dev, entry_stat.st_ino


def _open_checked_object(scripts_fd: int, name: str, display_path: str,
                         expected_identity: tuple[int, int]) -> tuple[int, os.stat_result]:
    """Open via scripts dirfd, then check the opened inode and its content."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(name, flags, dir_fd=scripts_fd)
    except OSError as exc:
        if exc.errno in _NOT_DIRECTORY_ERRNOS:
            raise ValueError(f"archive object is a symlink or not a regular file: {display_path}: {exc}") from exc
        raise ValueError(f"archive object cannot be opened safely: {display_path}: {exc}") from exc
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise ValueError(f"archive object is not a regular file: {display_path}")
        if opened.st_nlink != 1:
            raise ValueError(f"archive object has unexpected hard links: {display_path}")
        if _object_identity(opened) != expected_identity:
            raise ValueError(f"archive object changed during validation: {display_path}")
        if _hash_open_fd(fd) != name:
            raise ValueError(f"archive collision/corruption for {name}")
        return fd, opened
    except BaseException:
        os.close(fd)
        raise


def _assert_anchored_object(scripts_fd: int, name: str, display_path: str,
                            expected_identity: tuple[int, int], *,
                            expected_mode: int | None = None) -> os.stat_result:
    """Check at this point that the anchored pathname names the verified inode."""
    try:
        entry = os.stat(name, dir_fd=scripts_fd, follow_symlinks=False)
    except OSError as exc:
        raise ValueError(f"archive object changed during validation: {display_path}: {exc}") from exc
    if stat.S_ISLNK(entry.st_mode):
        raise ValueError(f"archive object changed into a symlink: {display_path}")
    if not stat.S_ISREG(entry.st_mode):
        raise ValueError(f"archive object is not a regular file: {display_path}")
    if entry.st_nlink != 1:
        raise ValueError(f"archive object has unexpected hard links: {display_path}")
    if _object_identity(entry) != expected_identity:
        raise ValueError(f"archive object changed during validation: {display_path}")
    if expected_mode is not None and stat.S_IMODE(entry.st_mode) != expected_mode:
        raise IOError(f"archive object mode is not {expected_mode:04o}: {display_path}")
    return entry


def _archive_existing_object(scripts_fd: int, digest: str, entry_stat: os.stat_result,
                             display_path: str) -> None:
    identity = _object_identity(entry_stat)
    fd, _opened = _open_checked_object(scripts_fd, digest, display_path, identity)
    try:
        os.fchmod(fd, 0o444)
        after = os.fstat(fd)
        if not stat.S_ISREG(after.st_mode):
            raise ValueError(f"archive object is not a regular file: {display_path}")
        if _object_identity(after) != identity:
            raise ValueError(f"archive object changed during normalization: {display_path}")
        if after.st_nlink == 0:
            raise ValueError(f"archive object was unlinked during normalization: {display_path}")
        if after.st_nlink != 1:
            raise ValueError(f"archive object has unexpected hard links: {display_path}")
        if stat.S_IMODE(after.st_mode) != 0o444:
            raise IOError(f"archive object mode was not normalized to 0444: {display_path}")
        if _hash_open_fd(fd) != digest:
            raise IOError(f"archived object hash mismatch after read-only normalization: {display_path}")
        _assert_anchored_object(scripts_fd, digest, display_path, identity, expected_mode=0o444)
    finally:
        os.close(fd)


def _archive_new_object(scripts_fd: int, digest: str, data: bytes, display_path: str) -> None:
    create_flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    tmp_name: str | None = None
    fd: int | None = None
    for _attempt in range(128):
        candidate = f".archive-{secrets.token_hex(12)}.tmp"
        try:
            fd = os.open(candidate, create_flags, 0o600, dir_fd=scripts_fd)
        except FileExistsError:
            continue
        tmp_name = candidate
        break
    if fd is None or tmp_name is None:
        raise OSError("unable to allocate a unique archive temporary object")
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise OSError(f"short write creating archive object: {display_path}")
            view = view[written:]
        os.fsync(fd)
        os.fchmod(fd, 0o444)
        temp_stat = os.fstat(fd)
        if not stat.S_ISREG(temp_stat.st_mode) or temp_stat.st_nlink != 1:
            raise IOError(f"archive temporary object is not a single-link regular file: {display_path}")
        if stat.S_IMODE(temp_stat.st_mode) != 0o444:
            raise IOError(f"archive temporary object mode was not normalized to 0444: {display_path}")
        if _hash_open_fd(fd) != digest:
            raise IOError(f"archived object hash mismatch after write: {display_path}")
        identity = _object_identity(temp_stat)
        os.replace(tmp_name, digest, src_dir_fd=scripts_fd, dst_dir_fd=scripts_fd)
        # The temporary name is consumed by replace; do not unlink this name on
        # a later verification error, because it now names the published object.
        tmp_name = None
        _assert_anchored_object(scripts_fd, digest, display_path, identity, expected_mode=0o444)
        target_fd, _opened = _open_checked_object(scripts_fd, digest, display_path, identity)
        try:
            target_stat = os.fstat(target_fd)
            if target_stat.st_nlink != 1:
                raise IOError(f"archive object has unexpected hard links: {display_path}")
            if stat.S_IMODE(target_stat.st_mode) != 0o444:
                raise IOError(f"archive object mode was not normalized to 0444: {display_path}")
            if _hash_open_fd(target_fd) != digest:
                raise IOError(f"archived object hash mismatch after write: {display_path}")
            _assert_anchored_object(scripts_fd, digest, display_path, identity, expected_mode=0o444)
        finally:
            os.close(target_fd)
    finally:
        if fd is not None:
            os.close(fd)
        if tmp_name is not None:
            try:
                os.unlink(tmp_name, dir_fd=scripts_fd)
            except FileNotFoundError:
                pass


def archive_script(source: Path | bytes, archive_root: Path, *, source_path: str | None = None) -> dict[str, Any]:
    """Store exact bytes in the archive and verify them after writing.

    archive_root is the evidence root; objects live at
    archive_root/archive/scripts/<sha256>. The resolved root path is walked
    from / and missing real directories on that path and below it, including
    archive and scripts, are created with anchored mkdir. Directory opens use
    POSIX dir_fd-relative O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC; a symlinked or
    nonregular directory component raises ValueError. An existing target is
    lstat-checked and opened anchored with O_NOFOLLOW; the opened inode must
    be a single-link regular file with the expected identity and bytes hashing
    to its lowercase digest name. Only that checked descriptor is fchmodded to
    0444, followed by identity, link count, exact-mode, content and
    anchored-pathname checks.
    A new object is first written completely to a same-directory exclusive
    temporary, fsynced, fchmodded to 0444 on its descriptor, and checked for
    single-link regularity, exact mode and digest, then published by anchored
    replace and rechecked at the digest name. Only an unpublished temporary is
    unlinked on failure; a published object is not removed by that cleanup.
    Existing hardlinked, symlinked or corrupt targets are rejected without
    replacement.

    fchmod applies to the checked descriptor, so a swapped pathname or symlink
    is not followed. These checks are point-in-time and POSIX-only; this
    implementation was exercised only on macOS Python 3.14.6 and Windows
    behavior is unclaimed. No concurrency or same-user rename guarantee is
    made. Verification and audit remain read-only and neither use this writer
    nor repair objects. Failures are not rolled back, and no universal
    no-writable-left-behind guarantee is made after failure or concurrent
    change; see normalize_existing_archive_objects for its sequential
    non-transactional limits.
    """
    root = Path(archive_root).resolve()
    if isinstance(source, (bytes, bytearray)):
        data = bytes(source)
        logical = source_path or "inline-script"
    else:
        src = Path(source)
        data = src.read_bytes()
        logical = source_path or src.name
    digest = sha256_bytes(data)
    scripts_display = str(root / "archive" / "scripts")
    target_display = str(root / "archive" / "scripts" / digest)
    root_fd = _open_resolved_directory(root, create=True, description="archive root directory")
    try:
        archive_fd = _open_directory_at(root_fd, "archive", display_path=root / "archive",
                                        description="archive directory", create=True)
        try:
            scripts_fd = _open_directory_at(archive_fd, "scripts", display_path=Path(scripts_display),
                                            description="archive scripts directory", create=True)
            try:
                try:
                    existing_stat = os.stat(digest, dir_fd=scripts_fd, follow_symlinks=False)
                except FileNotFoundError:
                    existing_stat = None
                if existing_stat is not None:
                    if stat.S_ISLNK(existing_stat.st_mode) or not stat.S_ISREG(existing_stat.st_mode):
                        raise ValueError(f"archive object is not a regular file: {target_display}")
                    if existing_stat.st_nlink != 1:
                        raise ValueError(f"archive object has unexpected hard links: {target_display}")
                    _archive_existing_object(scripts_fd, digest, existing_stat, target_display)
                else:
                    _archive_new_object(scripts_fd, digest, data, target_display)
                # Mandatory anchored read-after-write, not a trust-the-write check.
                final_stat = os.stat(digest, dir_fd=scripts_fd, follow_symlinks=False)
                if stat.S_ISLNK(final_stat.st_mode) or not stat.S_ISREG(final_stat.st_mode):
                    raise ValueError(f"archive object is not a regular file: {target_display}")
                if final_stat.st_nlink != 1:
                    raise IOError(f"archive object has unexpected hard links: {target_display}")
                if stat.S_IMODE(final_stat.st_mode) & 0o222:
                    raise IOError(f"archived object is writable: {target_display}")
                final_fd, _final_opened = _open_checked_object(scripts_fd, digest, target_display,
                                                               _object_identity(final_stat))
                try:
                    if _hash_open_fd(final_fd) != digest:
                        raise IOError(f"archived object hash mismatch after write: {target_display}")
                finally:
                    os.close(final_fd)
            finally:
                os.close(scripts_fd)
        finally:
            os.close(archive_fd)
    finally:
        os.close(root_fd)
    return {
        "path": logical,
        "sha256": digest,
        "archivePath": f"archive/scripts/{digest}",
        "bytes": len(data),
        "mode": "0444",
    }


def normalize_existing_archive_objects(archive_root: Path) -> int:
    """Normalize already-valid archive objects to exact mode 0444 before generation.

    This is a generator-only write path; verification and audit never call it
    and continue to report writable objects. The first pass validates every
    entry in the sorted scripts directory read-only through its anchored
    descriptor: names must be lowercase SHA-256 digests, each entry must be a
    regular non-symlink single-link file, and bytes read from an anchored
    no-follow fd must match the name. A failed validation on any entry aborts
    before any chmod (invalid, corrupt or changed entries raise ValueError),
    so even earlier valid dirty entries are not modified by that failed
    whole-set prevalidation.

    Only after whole-set prevalidation succeeds does a sequential second pass
    consider validated entries whose initial mode was not exactly 0444. Each
    such entry is reopened and freshly checked for anchored regular single-link
    identity and digest, fchmodded on that verified descriptor to exact 0444,
    and postchecked for identity, regularity, link count, exact mode, content
    and anchored pathname. Already-0444 entries are skipped untouched without
    a second-pass reopen or chmod. This is not a cross-file transaction and
    there is no rollback. Exception behavior is bounded, not a blanket
    raw-exception guarantee. Checked wrappers translate OSError into a
    cause-chained ValueError: the second-pass os.stat OSError becomes
    ValueError("archive object changed during normalization: ...") from the
    original exception; _open_checked_object turns os.open OSError into a
    ValueError ("archive object cannot be opened safely: ..." or its
    symlink/non-regular-file form) from that exception; and
    _assert_anchored_object turns os.stat OSError into a cause-chained
    ValueError. Explicit validation and postcheck mismatches raise ValueError
    or IOError (IOError is an OSError alias in Python 3). Direct descriptor
    operations such as os.fchmod, os.fstat, reads/seeks and os.close are not
    translated by those wrappers and may surface a raw OSError such as
    PermissionError. This is not an exhaustive mapping of every failure.
    After any failure, earlier entries already normalized remain at 0444,
    entries not yet processed are not modified by this pass, and the failing
    entry itself may already have been chmodded when a later postcheck raises.
    Hardlinks (st_nlink != 1) are rejected because changing one inode's mode
    would also change any outside hardlink alias.

    This POSIX dir_fd implementation was exercised only on macOS Python 3.14.6;
    Windows behavior is unclaimed. It provides no concurrency guarantee: a
    same-user process that renames the originally opened inode away after open
    is not prevented, so that inode may already be normalized under its new
    name even though the anchored pathname post-check fails.
    """
    root = Path(archive_root).resolve()
    archive_dir = root / "archive"
    scripts = archive_dir / "scripts"
    try:
        root_fd = _open_resolved_directory(root, create=False, description="archive root directory")
    except FileNotFoundError:
        return 0
    try:
        try:
            archive_fd = _open_directory_at(root_fd, "archive", display_path=archive_dir,
                                            description="archive directory", create=False)
        except FileNotFoundError:
            return 0
        try:
            try:
                scripts_fd = _open_directory_at(archive_fd, "scripts", display_path=scripts,
                                                description="archive scripts directory", create=False)
            except FileNotFoundError:
                return 0
            try:
                validated: list[tuple[str, tuple[int, int], int]] = []
                for name in sorted(os.listdir(scripts_fd)):
                    display_path = str(scripts / name)
                    if not _SHA256_NAME_RE.fullmatch(name):
                        raise ValueError(f"archive contains non-content-addressed entry: {display_path}")
                    try:
                        entry_stat = os.stat(name, dir_fd=scripts_fd, follow_symlinks=False)
                    except OSError as exc:
                        raise ValueError(f"archive object cannot be inspected safely: {display_path}: {exc}") from exc
                    if stat.S_ISLNK(entry_stat.st_mode):
                        raise ValueError(f"archive object is a symlink: {display_path}")
                    if not stat.S_ISREG(entry_stat.st_mode):
                        raise ValueError(f"archive object is not a regular file: {display_path}")
                    if entry_stat.st_nlink != 1:
                        raise ValueError(f"archive object has unexpected hard links: {display_path}")
                    identity = _object_identity(entry_stat)
                    fd, opened = _open_checked_object(scripts_fd, name, display_path, identity)
                    os.close(fd)
                    validated.append((name, identity, stat.S_IMODE(opened.st_mode)))

                changed = 0
                for name, identity, mode in validated:
                    if mode == 0o444:
                        continue
                    display_path = str(scripts / name)
                    try:
                        entry_stat = os.stat(name, dir_fd=scripts_fd, follow_symlinks=False)
                    except OSError as exc:
                        raise ValueError(f"archive object changed during normalization: {display_path}: {exc}") from exc
                    if stat.S_ISLNK(entry_stat.st_mode):
                        raise ValueError(f"archive object is a symlink: {display_path}")
                    if not stat.S_ISREG(entry_stat.st_mode):
                        raise ValueError(f"archive object is not a regular file: {display_path}")
                    if entry_stat.st_nlink != 1:
                        raise ValueError(f"archive object has unexpected hard links: {display_path}")
                    if _object_identity(entry_stat) != identity:
                        raise ValueError(f"archive object changed during normalization: {display_path}")
                    fd, _opened = _open_checked_object(scripts_fd, name, display_path, identity)
                    try:
                        os.fchmod(fd, 0o444)
                        after = os.fstat(fd)
                        if not stat.S_ISREG(after.st_mode):
                            raise ValueError(f"archive object is not a regular file: {display_path}")
                        if _object_identity(after) != identity:
                            raise ValueError(f"archive object changed during normalization: {display_path}")
                        if after.st_nlink == 0:
                            raise ValueError(f"archive object was unlinked during normalization: {display_path}")
                        if after.st_nlink != 1:
                            raise ValueError(f"archive object has unexpected hard links: {display_path}")
                        if stat.S_IMODE(after.st_mode) != 0o444:
                            raise IOError(f"archive object mode was not normalized to 0444: {display_path}")
                        if _hash_open_fd(fd) != name:
                            raise IOError(f"archive object content changed during normalization: {display_path}")
                        _assert_anchored_object(scripts_fd, name, display_path, identity, expected_mode=0o444)
                        changed += 1
                    finally:
                        os.close(fd)
                return changed
            finally:
                os.close(scripts_fd)
        finally:
            os.close(archive_fd)
    finally:
        os.close(root_fd)


def verify_archive(root: Path) -> dict[str, Any]:
    """Verify archive objects and every receipt's binding to them, read-only.

    This verifier reports defects such as archive_object_writable and
    archive_object_hash_mismatch without chmodding, replacing or repairing
    objects or receipts. This function is neither an anchored writer nor a
    concurrency-safe inspection boundary; its reads are path-based.
    """
    root = Path(root).resolve()
    scripts = root / "archive" / "scripts"
    errors: list[dict[str, Any]] = []
    objects: list[dict[str, Any]] = []
    present: dict[str, Path] = {}
    if not scripts.is_dir():
        errors.append({"code": "archive_missing", "path": "archive/scripts"})
    else:
        for p in sorted(scripts.iterdir()):
            rel = p.relative_to(root).as_posix()
            if p.name.startswith("."):
                errors.append({"code": "archive_stray_temp", "path": rel})
                continue
            if not p.is_file() or p.is_symlink():
                errors.append({"code": "archive_not_regular_file", "path": rel})
                continue
            actual = sha256_file(p)
            mode = stat.S_IMODE(p.stat().st_mode)
            obj = {"path": rel, "name": p.name, "sha256": actual,
                   "bytes": p.stat().st_size, "mode": f"{mode:04o}",
                   "hashMatchesName": actual == p.name,
                   "readOnly": not bool(mode & 0o222)}
            objects.append(obj)
            if actual != p.name:
                errors.append({"code": "archive_object_hash_mismatch", "path": rel,
                               "expected": p.name, "actual": actual})
            if mode & 0o222:
                errors.append({"code": "archive_object_writable", "path": rel})
            present[p.name] = p
    refs: list[dict[str, Any]] = []
    receipts_dir = root / "receipts"
    if receipts_dir.is_dir():
        for rp in sorted(receipts_dir.glob("*.json")):
            try:
                receipt = json.loads(rp.read_text(encoding="utf-8"))
            except Exception as exc:
                errors.append({"code": "receipt_unreadable", "path": rp.relative_to(root).as_posix(), "message": str(exc)})
                continue
            script = receipt.get("script") if isinstance(receipt, dict) else None
            rid = receipt.get("receiptId") if isinstance(receipt, dict) else None
            if not isinstance(script, dict):
                errors.append({"code": "receipt_missing_script", "receiptId": rid})
                continue
            sha = script.get("sha256")
            ap = script.get("archivePath")
            ref = {"receiptId": rid, "sha256": sha, "archivePath": ap,
                   "archivePresent": False, "archiveSha256": None}
            if not isinstance(sha, str) or not isinstance(ap, str) or ap != f"archive/scripts/{sha}":
                errors.append({"code": "receipt_bad_archive_binding", "receiptId": rid})
            else:
                target = root / ap
                # Must be the real archived object, never a path outside it.
                if Path(ap).is_absolute() or ".." in Path(ap).parts or target.is_symlink():
                    errors.append({"code": "receipt_archive_path_invalid", "receiptId": rid})
                elif target.is_file():
                    actual = sha256_file(target)
                    ref["archivePresent"] = True
                    ref["archiveSha256"] = actual
                    if actual != sha:
                        errors.append({"code": "receipt_script_hash_mismatch", "receiptId": rid,
                                       "expected": sha, "actual": actual})
                else:
                    errors.append({"code": "receipt_archive_missing", "receiptId": rid,
                                   "archivePath": ap})
            refs.append(ref)
    return {
        "schemaVersion": 1,
        "kind": "parity-evidence-archive-verification",
        "verifiedAtUtc": _now(),
        "archiveRoot": str(root),
        "archive_verify": not errors,
        "objectCount": len(objects),
        "receiptReferenceCount": len(refs),
        "objects": objects,
        "receiptReferences": refs,
        "errors": errors,
    }
