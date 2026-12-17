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
import stat
import tempfile
from typing import Any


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
    if target.exists():
        if not target.is_file() or target.is_symlink():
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
