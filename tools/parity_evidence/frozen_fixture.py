"""Verified frozen-evidence fixture for hermetic tests and offline consumers.

The committed gzipped tar holds a selected, byte-exact subset of the frozen
audit tree at git commit 98959a6f2682f71ee35c705dddbdfed29d3964b3.  It is a
fixture, not a git worktree: materializing it proves only that its pinned
archive and manifest hashes, every file hash and byte count, and every
read-only file mode match.  It never proves or asserts that a live analysis
worktree is git-clean.

Resolution contract:
* explicit path argument (tools APIs), or PACT_FROZEN_AUDIT_ROOT environment
  variable (CLI), names a real frozen audit worktree; callers keep their real
  git-status checks for that mode;
* otherwise consumers use a freshly materialized, cached, hash-verified,
  read-only extraction under the system temp directory.

This module's default resolution and extraction perform no writes inside the
repository.  build_fixture() is an explicit maintainer write operation only.
"""
from __future__ import annotations

import atexit
from functools import lru_cache
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
from typing import Any

FROZEN_COMMIT = "98959a6f2682f71ee35c705dddbdfed29d3964b3"
FROZEN_NAMESPACE = "docs/review/dsh-behavioral-parity-2026-12-16"
FIXTURE_BASENAME = "dsh-parity-frozen-audit-98959a6"
ARCHIVE_NAME = FIXTURE_BASENAME + ".tar.gz"
MANIFEST_NAME = FIXTURE_BASENAME + ".manifest.json"
FIXTURE_ARCHIVE_REPO_PATH = "python/tests/fixtures/" + ARCHIVE_NAME
FIXTURE_MANIFEST_REPO_PATH = "python/tests/fixtures/" + MANIFEST_NAME
FIXTURE_KIND = "dsh-parity-verified-frozen-audit-fixture"
ENV_OVERRIDE = "PACT_FROZEN_AUDIT_ROOT"
EXTRACTION_PREFIX = "pact-dsh-parity-frozen-audit-"
# Filled from the committed bytes produced by build_fixture() from the clean
# frozen commit above.  A changed byte in either file is rejected before use.
FIXTURE_ARCHIVE_SHA256 = "37236eecc60f1ae9d4c0e07bcf87ba126914f14e7610996dcac978b1d51ee212"
FIXTURE_MANIFEST_SHA256 = "1aaffd9510af3edd6ce50ccef263e9f68bfd7b7c2551c6a8c74c93d6524f07c2"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MODE = re.compile(r"^0[0-7]{3}$")
_FILES_FIELDS = {"path", "bytes", "sha256", "mode"}
_MANIFEST_FIELDS = {"schemaVersion", "kind", "frozenCommit", "selection", "archive", "extraction", "fileCount", "totalBytes", "files"}


class FrozenFixtureError(RuntimeError):
    """The verified fixture or an explicitly selected frozen root is unusable."""


def _fixture_paths(fixtures_dir: Path | None = None) -> tuple[Path, Path]:
    base = Path(fixtures_dir) if fixtures_dir is not None else Path(__file__).resolve().parents[2] / "python" / "tests" / "fixtures"
    return base / ARCHIVE_NAME, base / MANIFEST_NAME


def _selected_source_paths(analysis_root: Path) -> list[Path]:
    """Return exact source files needed by A22/A23/A27/A31; fail if absent."""
    ns = analysis_root / FROZEN_NAMESPACE
    selected: list[Path] = []
    for name in ("dsh-behavioral-parity-2026-12-16.md", "dsh-behavioral-parity-2026-12-16.json"):
        selected.append(analysis_root / "docs" / "review" / name)
    selected.append(ns / "architecture" / "matrix-skeleton.json")
    selected.extend(p for p in sorted((ns / "verification").rglob("*")) if p.is_file() and not p.is_symlink())
    l8 = ns / "probes" / "l8-tasks-handoff-wake"
    selected.extend(p for p in sorted((l8 / "scripts").rglob("*")) if p.is_file() and not p.is_symlink())
    selected.extend(p for p in sorted((l8 / "receipts").rglob("RCPT-L8-*.json")) if p.is_file() and not p.is_symlink())
    # Older Python probes and the historical rev1 reference are required too:
    # verification contains the retained rev1 reference and historical audit;
    # the selected set stays closed over every path these consumers read.
    expected_digests = {
        "dsh-behavioral-parity-2026-12-16.md": "47197b71130cf7f1ff3e64db7dd66afdbcbf60c6bc028b2566aa7630f400e8d7",
        "dsh-behavioral-parity-2026-12-16.json": "9f225323efa7fda8860a8c994d3d8fa3c8c8ae4d97e1bbaddf1977e3434bc878",
    }
    for p in selected:
        if not p.is_file() or p.is_symlink():
            raise FrozenFixtureError("selected frozen source file absent/not regular: " + str(p))
    for name, expected in expected_digests.items():
        p = analysis_root / "docs" / "review" / name
        if hashlib.sha256(p.read_bytes()).hexdigest() != expected:
            raise FrozenFixtureError("top-level frozen source pin mismatch: " + name)
    return selected


def _valid_rel_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        return False
    parts = PurePosixPath(value).parts
    if not parts or any(part in ("", ".", "..") for part in parts) or "/".join(parts) != value:
        return False
    if value == "docs/review/dsh-behavioral-parity-2026-12-16.md" or value == "docs/review/dsh-behavioral-parity-2026-12-16.json":
        return True
    return value.startswith(FROZEN_NAMESPACE + "/")


def _force_rmtree(path: Path) -> None:
    def repair_and_retry(func, name, exc):
        try:
            os.chmod(name, 0o700)
            func(name)
        except OSError:
            pass
    if path.exists():
        shutil.rmtree(path, onerror=repair_and_retry)


def build_fixture(analysis_root: Path, fixtures_dir: Path | None = None) -> dict[str, Any]:
    """Maintainer-only deterministic writer. Requires the genuine clean frozen worktree."""
    analysis_root = Path(analysis_root).resolve()
    head = subprocess.run(["git", "-C", str(analysis_root), "rev-parse", "HEAD"], text=True, capture_output=True, check=True).stdout.strip()
    status = subprocess.run(["git", "-C", str(analysis_root), "status", "--porcelain"], text=True, capture_output=True, check=True).stdout.strip()
    if head != FROZEN_COMMIT:
        raise FrozenFixtureError("builder requires frozen commit " + FROZEN_COMMIT + ", got " + head)
    if status:
        raise FrozenFixtureError("builder requires a clean frozen worktree")
    files: list[dict[str, Any]] = []
    payloads: dict[str, bytes] = {}
    for p in _selected_source_paths(analysis_root):
        rel = p.relative_to(analysis_root).as_posix()
        if not _valid_rel_path(rel):
            raise FrozenFixtureError("source escaped the selected frozen paths: " + rel)
        data = p.read_bytes()
        normalized = stat.S_IMODE(p.stat().st_mode) & 0o555
        entry = {"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "mode": format(normalized, "04o")}
        files.append(entry)
        payloads[rel] = data
    files.sort(key=lambda e: e["path"])
    if len({e["path"] for e in files}) != len(files):
        raise FrozenFixtureError("duplicate selected frozen path")
    raw = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as tf:
            for entry in files:
                data = payloads[entry["path"]]
                info = tarfile.TarInfo(name=entry["path"])
                info.size = len(data)
                info.mode = int(entry["mode"], 8)
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.type = tarfile.REGTYPE
                tf.addfile(info, io.BytesIO(data))
    archive_bytes = raw.getvalue()
    manifest = {
        "schemaVersion": 1,
        "kind": FIXTURE_KIND,
        "frozenCommit": FROZEN_COMMIT,
        "selection": {
            "basis": "Selected frozen audit artifacts read by tools/parity_evidence receipts, dispositions and closure verification; not the full audit namespace.",
            "namespace": FROZEN_NAMESPACE,
            "includes": ["docs/review/dsh-behavioral-parity-2026-12-16.md", "docs/review/dsh-behavioral-parity-2026-12-16.json", FROZEN_NAMESPACE + "/architecture/matrix-skeleton.json", FROZEN_NAMESPACE + "/verification/**", FROZEN_NAMESPACE + "/probes/l8-tasks-handoff-wake/scripts/**", FROZEN_NAMESPACE + "/probes/l8-tasks-handoff-wake/receipts/RCPT-L8-*.json"],
            "isGitWorktree": False,
        },
        "archive": {"filename": ARCHIVE_NAME, "sha256": hashlib.sha256(archive_bytes).hexdigest(), "bytes": len(archive_bytes), "format": "deterministic gzip mtime=0 of GNU tar regular-file entries; uid/gid=0, names and entry mtimes=0"},
        "extraction": {"fileModePolicy": "each regular file is archived and extracted with source permission bits & 0555 (write bits removed); extracted directories are private runtime dirs", "regularFilesOnly": True, "symlinks": 0},
        "fileCount": len(files),
        "totalBytes": sum(e["bytes"] for e in files),
        "files": files,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    archive_path, manifest_path = _fixture_paths(fixtures_dir)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    for dest, data in ((archive_path, archive_bytes), (manifest_path, manifest_bytes)):
        tmp = dest.with_name(dest.name + ".tmp-" + str(os.getpid()))
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    return {"archiveSha256": manifest["archive"]["sha256"], "archiveBytes": len(archive_bytes), "manifestSha256": hashlib.sha256(manifest_bytes).hexdigest(), "manifestBytes": len(manifest_bytes), "fileCount": len(files), "totalBytes": manifest["totalBytes"]}


def load_verified_manifest(fixtures_dir: Path | None = None) -> tuple[dict[str, Any], Path]:
    """Authenticate the pinned manifest and archive before trusting any member."""
    if not _HEX64.fullmatch(FIXTURE_ARCHIVE_SHA256) or not _HEX64.fullmatch(FIXTURE_MANIFEST_SHA256):
        raise FrozenFixtureError("fixture pins are not initialized")
    archive_path, manifest_path = _fixture_paths(fixtures_dir)
    try:
        manifest_bytes = manifest_path.read_bytes()
    except OSError as exc:
        raise FrozenFixtureError("fixture manifest unreadable: " + str(exc)) from exc
    if hashlib.sha256(manifest_bytes).hexdigest() != FIXTURE_MANIFEST_SHA256:
        raise FrozenFixtureError("fixture manifest sha256 does not match the pinned manifest")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FrozenFixtureError("fixture manifest is not valid JSON: " + str(exc)) from exc
    if not isinstance(manifest, dict) or set(manifest) != _MANIFEST_FIELDS:
        raise FrozenFixtureError("fixture manifest fields do not match schemaVersion 1")
    if manifest.get("schemaVersion") != 1 or manifest.get("kind") != FIXTURE_KIND or manifest.get("frozenCommit") != FROZEN_COMMIT:
        raise FrozenFixtureError("fixture manifest schema/kind/commit mismatch")
    if manifest.get("selection", {}).get("isGitWorktree") is not False:
        raise FrozenFixtureError("fixture manifest must declare it is not a git worktree")
    try:
        archive_file = archive_path.read_bytes()
    except OSError as exc:
        raise FrozenFixtureError("fixture archive unreadable: " + str(exc)) from exc
    if hashlib.sha256(archive_file).hexdigest() != FIXTURE_ARCHIVE_SHA256:
        raise FrozenFixtureError("fixture archive sha256 does not match the pinned archive")
    decl = manifest.get("archive", {})
    if not isinstance(decl, dict) or decl.get("filename") != ARCHIVE_NAME or decl.get("sha256") != FIXTURE_ARCHIVE_SHA256 or decl.get("bytes") != len(archive_file):
        raise FrozenFixtureError("fixture manifest archive declaration disagrees with pinned archive bytes")
    files = manifest.get("files")
    if not isinstance(files, list) or not files or manifest.get("fileCount") != len(files):
        raise FrozenFixtureError("fixture manifest file list/count malformed")
    paths: list[str] = []
    total = 0
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != _FILES_FIELDS or not _valid_rel_path(entry.get("path")):
            raise FrozenFixtureError("fixture manifest file entry/path malformed")
        if not isinstance(entry.get("bytes"), int) or isinstance(entry.get("bytes"), bool) or entry["bytes"] < 0:
            raise FrozenFixtureError("fixture manifest byte count malformed")
        if not isinstance(entry.get("sha256"), str) or not _HEX64.fullmatch(entry["sha256"]):
            raise FrozenFixtureError("fixture manifest file hash malformed")
        mode = entry.get("mode")
        if not isinstance(mode, str) or not _MODE.fullmatch(mode) or int(mode, 8) & 0o222:
            raise FrozenFixtureError("fixture file mode must be read-only 04xx/05xx")
        paths.append(entry["path"])
        total += entry["bytes"]
    if paths != sorted(set(paths)):
        raise FrozenFixtureError("fixture manifest paths are not strictly sorted unique")
    if manifest.get("totalBytes") != total:
        raise FrozenFixtureError("fixture manifest totalBytes disagrees with member sizes")
    return manifest, archive_path


def extract_verified_fixture(fixtures_dir: Path | None = None) -> Path:
    """Return a fresh temp root whose files match the pinned manifest byte-for-byte."""
    manifest, archive_path = load_verified_manifest(fixtures_dir)
    entries = {e["path"]: e for e in manifest["files"]}
    target = Path(tempfile.mkdtemp(prefix=EXTRACTION_PREFIX, dir=tempfile.gettempdir()))
    try:
        seen: set[str] = set()
        with tarfile.open(archive_path, mode="r:gz") as tf:
            members = tf.getmembers()
            if len(members) != len(entries):
                raise FrozenFixtureError("fixture tar member count differs from manifest")
            for member in members:
                name = member.name
                entry = entries.get(name)
                if entry is None or name in seen or not member.isreg() or member.type != tarfile.REGTYPE:
                    raise FrozenFixtureError("unexpected/non-regular/duplicate fixture tar member: " + name)
                if member.mode != int(entry["mode"], 8) or member.size != entry["bytes"] or member.mtime != 0 or member.uid != 0 or member.gid != 0 or member.uname or member.gname or member.linkname:
                    raise FrozenFixtureError("fixture tar metadata differs from immutable manifest: " + name)
                seen.add(name)
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise FrozenFixtureError("fixture tar member has no regular-file payload: " + name)
                data = extracted.read()
                if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
                    raise FrozenFixtureError("fixture tar member bytes/hash differ from manifest: " + name)
                dest = target.joinpath(*PurePosixPath(name).parts)
                if not dest.resolve().is_relative_to(target.resolve()):
                    raise FrozenFixtureError("fixture tar extraction path escaped temp root: " + name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    view = memoryview(data)
                    while view:
                        written = os.write(fd, view)
                        view = view[written:]
                finally:
                    os.close(fd)
                os.chmod(dest, int(entry["mode"], 8))
                if stat.S_IMODE(dest.stat().st_mode) != int(entry["mode"], 8) or hashlib.sha256(dest.read_bytes()).hexdigest() != entry["sha256"]:
                    raise FrozenFixtureError("extracted fixture read-back verification failed: " + name)
        if seen != set(entries):
            raise FrozenFixtureError("fixture tar members do not cover the manifest")
        actual_files = sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file() and not p.is_symlink())
        extras = [p for p in target.rglob("*") if p.is_symlink() or (not p.is_file() and not p.is_dir())]
        if actual_files != sorted(entries) or extras:
            raise FrozenFixtureError("extracted fixture tree differs from manifest inventory")
        return target
    except BaseException:
        _force_rmtree(target)
        raise


_CACHE_LOCK = threading.Lock()
_CACHED_ROOT: Path | None = None


def materialized_fixture_root() -> Path:
    """Process-cached read-only extraction used only when no explicit root is given."""
    global _CACHED_ROOT
    with _CACHE_LOCK:
        if _CACHED_ROOT is None or not _CACHED_ROOT.is_dir():
            root = extract_verified_fixture()
            _CACHED_ROOT = root.resolve()
            atexit.register(_force_rmtree, root)
        return _CACHED_ROOT


def is_cached_materialized_fixture_root(path: Path) -> bool:
    """Whether path is this process's verified extraction (not a real worktree)."""
    with _CACHE_LOCK:
        return _CACHED_ROOT is not None and Path(path).resolve() == _CACHED_ROOT


def verify_extracted_fixture(root: Path, fixtures_dir: Path | None = None) -> dict[str, Any]:
    """Recheck an existing extraction against the pinned manifest, including modes."""
    manifest, _archive_path = load_verified_manifest(fixtures_dir)
    root = Path(root).resolve()
    if not root.is_dir():
        raise FrozenFixtureError("fixture extraction root is not a directory: " + str(root))
    entries = {e["path"]: e for e in manifest["files"]}
    seen: set[str] = set()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise FrozenFixtureError("fixture extraction contains a non-regular entry: " + rel)
        if p.is_dir():
            continue
        entry = entries.get(rel)
        if entry is None or rel in seen:
            raise FrozenFixtureError("fixture extraction contains an unexpected file: " + rel)
        if stat.S_IMODE(p.stat().st_mode) != int(entry["mode"], 8):
            raise FrozenFixtureError("fixture extraction file mode mismatch: " + rel)
        data = p.read_bytes()
        if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise FrozenFixtureError("fixture extraction bytes/hash mismatch: " + rel)
        seen.add(rel)
    if seen != set(entries):
        raise FrozenFixtureError("fixture extraction is missing %d manifest files" % (len(entries) - len(seen)))
    return {"fixtureExtractionVerified": True, "fileCount": len(seen), "totalBytes": manifest["totalBytes"],
            "archive": dict(manifest["archive"]), "frozenCommit": manifest["frozenCommit"]}


def resolve_frozen_analysis_root(frozen: Path | str | None = None) -> tuple[Path, str]:
    """Return (analysis-root, mode). Only explicit paths may be real worktrees."""
    if frozen is not None:
        p = Path(frozen).expanduser().resolve()
        if not p.is_dir():
            raise FrozenFixtureError("explicit frozen analysis root is not a directory: " + str(p))
        return p, "real_read_only_worktree"
    override = os.environ.get(ENV_OVERRIDE)
    if override is not None:
        if not override.strip():
            raise FrozenFixtureError(ENV_OVERRIDE + " is set but empty; refusing silent fixture fallback")
        p = Path(override).expanduser().resolve()
        if not p.is_dir():
            raise FrozenFixtureError("explicit " + ENV_OVERRIDE + " is not a directory: " + str(p))
        return p, "real_read_only_worktree"
    return materialized_fixture_root(), "verified_fixture_extraction"


def default_frozen_analysis_root() -> Path:
    return resolve_frozen_analysis_root()[0]


def default_frozen_report() -> Path:
    root, _mode = resolve_frozen_analysis_root()
    report = root / FROZEN_NAMESPACE / "verification" / "verification-report.json"
    if not report.is_file():
        raise FrozenFixtureError("frozen verification report absent under resolved root: " + str(report))
    return report
