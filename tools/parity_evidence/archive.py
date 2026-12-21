"""Content-addressed, read-only storage for exact executed script bytes.

The archive is deliberately boring: SHA-256 names the object, mode 0444 makes
it immutable by accident, and every read verifies the bytes against the name.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Any


_SHA256_NAME_RE = re.compile(r"[0-9a-f]{64}")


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


def archive_script(source: Path | bytes, archive_root: Path, *, source_path: str | None = None) -> dict[str, Any]:
    """Store the exact bytes before execution and verify them after writing.

    archive_root is the evidence root; objects live at
    archive_root/archive/scripts/<sha256>.  An existing object is accepted only
    if its bytes and read-only mode are intact.  Nothing writable is left behind.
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
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    target = scripts / digest
    try:
        existing_stat = target.lstat()
    except FileNotFoundError:
        existing_stat = None
    if existing_stat is not None:
        if stat.S_ISLNK(existing_stat.st_mode) or not stat.S_ISREG(existing_stat.st_mode):
            raise ValueError(f"archive object is not a regular file: {target}")
        if sha256_file(target) != digest:
            raise ValueError(f"archive collision/corruption for {digest}")
        os.chmod(target, 0o444)
    else:
        fd, tmp_name = tempfile.mkstemp(prefix=".archive-", dir=str(scripts))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o444)
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
    # Mandatory read-after-write, not a trust-the-write check.
    if sha256_file(target) != digest:
        raise IOError(f"archived object hash mismatch after write: {target}")
    if stat.S_IMODE(target.stat().st_mode) & 0o222:
        raise IOError(f"archived object is writable: {target}")
    return {
        "path": logical,
        "sha256": digest,
        "archivePath": f"archive/scripts/{digest}",
        "bytes": len(data),
        "mode": "0444",
    }


def normalize_existing_archive_objects(archive_root: Path) -> int:
    """Restore mode 0444 on already-valid archive objects before generation.

    This is a generator-only write path.  Verification and audit must continue
    to report writable objects rather than repairing them.  Every existing
    entry is validated before any mode is changed: names must be lowercase
    SHA-256 digests, entries must be regular non-symlink files, and their
    bytes must hash to the filename.  Anything else fails closed without
    following links or normalizing foreign/corrupt entries.
    """
    root = Path(archive_root).resolve()
    archive_dir = root / "archive"
    try:
        archive_stat = archive_dir.lstat()
    except FileNotFoundError:
        return 0
    if stat.S_ISLNK(archive_stat.st_mode) or not stat.S_ISDIR(archive_stat.st_mode):
        raise ValueError(f"archive directory is not a regular directory: {archive_dir}")
    scripts = archive_dir / "scripts"
    try:
        scripts_stat = scripts.lstat()
    except FileNotFoundError:
        return 0
    if stat.S_ISLNK(scripts_stat.st_mode) or not stat.S_ISDIR(scripts_stat.st_mode):
        raise ValueError(f"archive scripts directory is not a regular directory: {scripts}")

    def read_verified(path: Path, expected_stat: os.stat_result) -> tuple[tuple[int, int], str, os.stat_result]:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(path, flags)
        except OSError as exc:
            raise ValueError(f"archive object cannot be opened safely: {path}: {exc}") from exc
        try:
            opened_stat = os.fstat(fd)
            if (not stat.S_ISREG(opened_stat.st_mode)
                    or (opened_stat.st_dev, opened_stat.st_ino) != (expected_stat.st_dev, expected_stat.st_ino)):
                raise ValueError(f"archive object changed during validation: {path}")
            digest = hashlib.sha256()
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
            if digest.hexdigest() != path.name:
                raise ValueError(f"archive collision/corruption for {path.name}")
            return (opened_stat.st_dev, opened_stat.st_ino), digest.hexdigest(), opened_stat
        finally:
            os.close(fd)

    validated: list[tuple[Path, tuple[int, int], int]] = []
    for path in sorted(scripts.iterdir(), key=lambda item: item.name):
        if not _SHA256_NAME_RE.fullmatch(path.name):
            raise ValueError(f"archive contains non-content-addressed entry: {path}")
        try:
            entry_stat = path.lstat()
        except OSError as exc:
            raise ValueError(f"archive object cannot be inspected safely: {path}: {exc}") from exc
        if stat.S_ISLNK(entry_stat.st_mode):
            raise ValueError(f"archive object is a symlink: {path}")
        if not stat.S_ISREG(entry_stat.st_mode):
            raise ValueError(f"archive object is not a regular file: {path}")
        identity, _digest, opened_stat = read_verified(path, entry_stat)
        validated.append((path, identity, stat.S_IMODE(opened_stat.st_mode)))

    changed = 0
    for path, identity, mode in validated:
        if mode == 0o444:
            continue
        entry_stat = path.lstat()
        if stat.S_ISLNK(entry_stat.st_mode) or not stat.S_ISREG(entry_stat.st_mode):
            raise ValueError(f"archive object is not a regular file: {path}")
        opened_identity, _digest, opened_stat = read_verified(path, entry_stat)
        if opened_identity != identity:
            raise ValueError(f"archive object changed before normalization: {path}")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        try:
            opened_stat = os.fstat(fd)
            if (not stat.S_ISREG(opened_stat.st_mode)
                    or (opened_stat.st_dev, opened_stat.st_ino) != identity):
                raise ValueError(f"archive object changed before normalization: {path}")
            os.fchmod(fd, 0o444)
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o444:
                raise IOError(f"archive object mode was not normalized to 0444: {path}")
            changed += 1
        finally:
            os.close(fd)
    return changed


def verify_archive(root: Path) -> dict[str, Any]:
    """Verify archive objects and every receipt's binding to them."""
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
