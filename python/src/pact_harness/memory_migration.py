"""G-12: migrate the home-pinned memory database into PACT_HOME (design 4).

Copy -> verify -> atomic symlink switch. The source is never moved before the
copy is verified, and the backup is the rollback artifact. The harness seam is
unchanged: this module never imports sqlite3, never composes the vendor store
location from the environment, and reads the location only from the backend.
Integrity and count verification use the declared inspect shim against the
staging copy (memory.CliMemoryBackend.inspect_copy), never the live store.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .errors import PactHarnessError
from .memory import CliMemoryBackend, MemoryBackendError
from .paths import is_temp_root, resolve_state_root

#: Stable refusal codes. INSUFFICIENT_SPACE and SWITCH_UNVERIFIED are additions
#: reported as deviations: the design lists the first twelve, and these two are
#: the preflight disk check and the post-switch inode check it describes.
REFUSAL_CODES: tuple[str, ...] = (
    "SOURCE_MISSING",
    "SOURCE_NOT_QUIESCENT",
    "SOURCE_CHANGED",
    "TARGET_EXISTS",
    "TARGET_INSIDE_SOURCE",
    "PACT_HOME_UNRESOLVED",
    "SYMLINK_UNSUPPORTED",
    "COPY_UNVERIFIED",
    "COPY_SIDECARS_LEFT",
    "BACKUP_UNVERIFIED",
    "NOTHING_TO_ROLLBACK",
    "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT",
    "INSUFFICIENT_SPACE",
    "SWITCH_UNVERIFIED",
    # Security-review additions: B1 (a --from source must not clobber a live
    # pinned store it did not come from) and S3 (pre-planted symlinks in the
    # target must be refused before any write).
    "PINNED_STORE_DIFFERS",
    "TARGET_SYMLINKED",
    # C2 (cold review): write-phase OSErrors become stable codes, never tracebacks.
    "BACKUP_WRITE_FAILED",
    "STAGING_WRITE_FAILED",
    "RESTORE_WRITE_FAILED",
    # Final hardening: restoring the bytes is not enough; the vendor must still
    # resolve the pinned path to the restored store.
    "RESTORE_UNVERIFIED",
    # Cold re-check: a production --to outside the resolved state root would be
    # rejected by the doctor later; refuse it up front (temp-root lanes allowed).
    "TARGET_OUTSIDE_STATE_ROOT",
)

#: Free space is checked against 2.2x the source: one backup plus one staging copy.
SPACE_FACTOR = 2.2


class MemoryMigrationError(PactHarnessError):
    """A stable refusal: the code is part of the CLI contract."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class MigrationReport:
    """The dry-run plan, the applied result, or a rollback result."""

    mode: str
    applied: bool
    source: str | None = None
    pinned: str | None = None
    canonical: str | None = None
    backup_dir: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    free_bytes: int | None = None
    integrity_ok: bool | None = None
    total_count: int | None = None
    rollback_command: str | None = None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "applied": self.applied,
            "source": self.source,
            "pinned": self.pinned,
            "canonical": self.canonical,
            "backup_dir": self.backup_dir,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "free_bytes": self.free_bytes,
            "integrity_ok": self.integrity_ok,
            "total_count": self.total_count,
            "rollback_command": self.rollback_command,
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class Facts:
    """Preflight facts for one migration; computed before anything is written."""

    source: Path
    resolved_source: Path
    pinned: Path
    target_dir: Path
    canonical: Path
    size: int
    mtime_ns: int
    sha256: str
    free: int | None


def sha256_file(path: Path) -> str:
    """Hash a file without loading it into memory (the store can be 100MB)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sidecars(path: Path) -> tuple[Path, Path]:
    return (path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm"))


def _free_bytes(directory: Path) -> int | None:
    probe = directory
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def _unlink_quietly(path: Path) -> None:
    """Remove a path we created, never following a symlink; ignore races (C2)."""
    try:
        path.unlink()
    except OSError:
        pass


def _require_not_symlink(path: Path, what: str) -> None:
    """Refuse a pre-planted symlink component before any write (S3)."""
    if os.path.islink(path):
        raise MemoryMigrationError(
            "TARGET_SYMLINKED",
            f"refusing to write through a symlinked {what}: {path}",
        )


def _require_contained(path: Path, root: Path, what: str) -> None:
    """Refuse a write target that resolves outside its declared root (S3)."""
    try:
        resolved = Path(path).resolve()
        anchor = Path(root).resolve()
    except OSError as exc:
        raise MemoryMigrationError(
            "TARGET_SYMLINKED",
            f"cannot resolve the {what}: {exc}",
        ) from exc
    if resolved != anchor and anchor not in resolved.parents:
        raise MemoryMigrationError(
            "TARGET_SYMLINKED",
            f"the {what} escapes its root: {resolved} is outside {anchor}",
        )


def _unique_dir(base: Path) -> Path:
    """Pick a fresh backup directory without following or reusing a symlink."""
    if os.path.islink(base):
        raise MemoryMigrationError(
            "TARGET_SYMLINKED",
            f"refusing a symlinked backup directory: {base}",
        )
    candidate = base
    index = 1
    while candidate.exists() or candidate.is_symlink():
        candidate = base.with_name(f"{base.name}-{index}")
        index += 1
    return candidate


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")


def _probe_symlinks(directory: Path) -> None:
    """Refuse early when the filesystem cannot create the compat symlink (C3).

    Read-only in the filesystem sense: it never creates the directory, uses a
    random probe name so a pre-existing file cannot collide with it, and removes
    the name ONLY after a successful os.symlink -- a failed create never
    unlinks anything it did not make. Plan/dry-run never calls this.
    """
    probe = directory / f".pact-symlink-probe-{os.getpid()}-{os.urandom(4).hex()}"
    try:
        os.symlink(str(directory), probe)
    except (OSError, NotImplementedError) as exc:
        raise MemoryMigrationError(
            "SYMLINK_UNSUPPORTED",
            f"cannot create a symlink in {directory}: {exc}",
        ) from exc
    try:
        probe.unlink()
    except OSError:
        pass


def _backend_location(backend: CliMemoryBackend) -> Path:
    """The vendor-reported store directory; the harness never composes it."""
    status = backend.status()
    return Path(status.location)


def _source_file(backend: CliMemoryBackend, source_file: Path | None) -> Path:
    if source_file is not None:
        return Path(source_file)
    return _backend_location(backend) / "memory.db"


def _pinned_file(backend: CliMemoryBackend) -> Path:
    return _backend_location(backend) / "memory.db"


def _resolve_target(target: Path | None, *, state_root: Path | None, environ: Mapping[str, str]) -> Path:
    if target is not None:
        return Path(target)
    state = Path(state_root) if state_root is not None else resolve_state_root(adapter=None, env=environ).path
    if not state.is_dir():
        raise MemoryMigrationError(
            "PACT_HOME_UNRESOLVED",
            f"cannot resolve PACT_HOME ({state} does not exist); pass --to",
        )
    return state / "memory"


def preflight(
    *,
    target: Path | None,
    source_file: Path | None,
    backend: CliMemoryBackend,
    state_root: Path | None = None,
    env: Mapping[str, str] | None = None,
    create_pinned_parent: bool = False,
) -> Facts:
    """The read-only preflight; raises a refusal code before anything is written."""
    environ = os.environ if env is None else env
    test_memory = (environ.get("PACT_TEST_MEMORY_DIR") or "").strip()
    state = Path(state_root) if state_root is not None else resolve_state_root(adapter=None, env=environ).path
    if test_memory and not is_temp_root(state):
        raise MemoryMigrationError(
            "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT",
            "PACT_TEST_MEMORY_DIR is a test-only override and is honoured only "
            f"with a throwaway state root under a temp root (resolved: {state})",
        )
    target_dir = _resolve_target(target, state_root=state_root, environ=environ)
    # D2 (cold re-check): a production target outside the resolved state root
    # would produce a store the doctor rejects; refuse it up front. A temp-root
    # target stays allowed (the throwaway lanes).
    target_resolved = Path(target_dir).resolve()
    state_resolved = Path(state).resolve()
    inside_state = target_resolved == state_resolved or state_resolved in target_resolved.parents
    if not inside_state and not is_temp_root(target_resolved):
        raise MemoryMigrationError(
            "TARGET_OUTSIDE_STATE_ROOT",
            f"refusing --to outside the resolved state root: {target_dir} is not "
            f"under {state} and is not a temp root",
        )
    source = _source_file(backend, source_file)
    if not source.is_file():
        raise MemoryMigrationError("SOURCE_MISSING", f"no memory database at {source}")
    # A-B1: once the pinned path is a compat symlink, SQLite writes its -wal/-shm
    # beside the RESOLVED canonical file, not beside the link. Quiescence must be
    # checked on both paths or a live writer's committed rows are lost.
    resolved_source = Path(source).resolve()
    sidecar_paths = (source, resolved_source) if resolved_source != Path(source) else (source,)
    leftovers = [
        sidecar
        for base in sidecar_paths
        for sidecar in _sidecars(base)
        if sidecar.exists()
    ]
    if leftovers:
        raise MemoryMigrationError(
            "SOURCE_NOT_QUIESCENT",
            "clean close required before migrating; sidecars present: "
            + ", ".join(str(path) for path in leftovers),
        )
    canonical = Path(target_dir) / "memory.db"
    try:
        if Path(target_dir).resolve() == source.parent.resolve():
            raise MemoryMigrationError(
                "TARGET_INSIDE_SOURCE",
                f"target directory {target_dir} is the source file directory",
            )
    except OSError:
        pass
    if canonical.exists() or canonical.is_symlink():
        raise MemoryMigrationError("TARGET_EXISTS", f"target already exists: {canonical}")
    pinned = _pinned_file(backend)
    if create_pinned_parent:
        try:
            pinned.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise MemoryMigrationError(
                "STAGING_WRITE_FAILED",
                f"cannot create the pinned store directory {pinned.parent}: {exc}",
            ) from exc

    # B1 (security): --from is fixture/ops-only and must not silently replace a
    # live pinned store it did not come from. The default path (source is the
    # pinned store itself) stays allowed.
    if os.path.lexists(pinned):
        try:
            same = os.path.samefile(pinned, source)
        except OSError:
            same = False
        if not same:
            raise MemoryMigrationError(
                "PINNED_STORE_DIFFERS",
                f"refusing --from: the live pinned store at {pinned} differs "
                f"from the source {source}; migrate the live store instead of a "
                "fixture, or pass a matching --from",
            )

    # S3 (security): refuse pre-planted symlinks and escapes before any write.
    # The probe moved to apply so a dry run writes nothing (N1).
    staging_path = Path(target_dir) / ".memory.db.partial"
    temporary_link = pinned.with_name(pinned.name + ".tmp")
    for path, what in (
        (Path(target_dir), "target directory"),
        (Path(target_dir) / "backups", "backups directory"),
        (staging_path, "staging path"),
        (pinned.parent, "pinned store directory"),
        (temporary_link, "pinned temp path"),
    ):
        _require_not_symlink(path, what)
    _require_contained(canonical, Path(target_dir), "canonical store")
    _require_contained(Path(target_dir) / "backups", Path(target_dir), "backups directory")
    _require_contained(staging_path, Path(target_dir), "staging path")

    stat = source.stat()
    size = int(stat.st_size)
    free = _free_bytes(Path(target_dir))
    if free is not None and free < int(size * SPACE_FACTOR):
        raise MemoryMigrationError(
            "INSUFFICIENT_SPACE",
            f"need {int(size * SPACE_FACTOR)} free bytes for backup + staging, "
            f"found {free} at {target_dir}",
        )
    return Facts(
        source=source,
        resolved_source=resolved_source,
        pinned=pinned,
        target_dir=Path(target_dir),
        canonical=canonical,
        size=size,
        mtime_ns=int(stat.st_mtime_ns),
        sha256=sha256_file(source),
        free=free,
    )


def _source_unchanged(facts: Facts) -> None:
    sidecars = [
        sidecar
        for base in (facts.source, facts.resolved_source)
        for sidecar in _sidecars(base)
        if sidecar.exists()
    ]
    if sidecars:
        raise MemoryMigrationError(
            "SOURCE_CHANGED",
            "a writer appeared during the migration (sidecars present): "
            + ", ".join(str(path) for path in sidecars),
        )
    try:
        stat = facts.resolved_source.stat()
    except OSError as exc:
        raise MemoryMigrationError("SOURCE_CHANGED", f"source disappeared: {exc}") from exc
    if int(stat.st_size) != facts.size or int(stat.st_mtime_ns) != facts.mtime_ns:
        raise MemoryMigrationError(
            "SOURCE_CHANGED",
            f"source moved during the migration: {facts.resolved_source}",
        )
    if sha256_file(facts.resolved_source) != facts.sha256:
        raise MemoryMigrationError(
            "SOURCE_CHANGED",
            f"source content changed during the migration: {facts.resolved_source}",
        )


def _verify_switch(facts: Facts) -> None:
    """The pinned path must be a symlink resolving to the canonical file."""
    if not facts.pinned.is_symlink():
        raise MemoryMigrationError(
            "SWITCH_UNVERIFIED",
            f"the pinned path is not a symlink after the switch: {facts.pinned}",
        )
    try:
        pinned_stat = facts.pinned.stat()
        canonical_stat = facts.canonical.stat()
    except OSError as exc:
        raise MemoryMigrationError("SWITCH_UNVERIFIED", f"cannot stat after switch: {exc}") from exc
    if (pinned_stat.st_dev, pinned_stat.st_ino) != (canonical_stat.st_dev, canonical_stat.st_ino):
        raise MemoryMigrationError(
            "SWITCH_UNVERIFIED",
            f"{facts.pinned} does not resolve to {facts.canonical}",
        )


def _notes(facts: Facts, backup_dir: Path) -> tuple[str, ...]:
    return (
        f"backup written before the copy: {backup_dir}",
        "the source file was not moved before the copy was verified",
        f"the pinned path is now a symlink to {facts.canonical}",
        "the source must be quiescent at migration time: a clean close with no "
        "-wal/-shm sidecars (the harness runs no SQL and does not checkpoint)",
        "pact migrate-state cannot move this store: it lives outside every state root",
    )


def plan_migration(
    *,
    target: Path | None,
    source_file: Path | None = None,
    backend: CliMemoryBackend,
    state_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> MigrationReport:
    """Read-only plan: preflight facts plus the backup path the apply would use."""
    facts = preflight(
        target=target, source_file=source_file, backend=backend, state_root=state_root, env=env
    )
    planned_backup = Path(facts.target_dir) / "backups" / _stamp()
    return MigrationReport(
        mode="migrate",
        applied=False,
        source=str(facts.source),
        pinned=str(facts.pinned),
        canonical=str(facts.canonical),
        backup_dir=str(planned_backup),
        size_bytes=facts.size,
        sha256=facts.sha256,
        free_bytes=facts.free,
        notes=(
            "dry run: nothing written",
            f"backup would be written before the copy: {planned_backup}",
            "the source file is not moved before the copy is verified",
            "the source must be quiescent at migration time: a clean close with no "
            "-wal/-shm sidecars (the harness runs no SQL and does not checkpoint)",
            f"the pinned path would become a symlink to {facts.canonical}",
            "pact migrate-state cannot move this store: it lives outside every state root",
        ),
    )


def apply_migration(
    *,
    target: Path | None,
    source_file: Path | None = None,
    backend: CliMemoryBackend,
    state_root: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> MigrationReport:
    """Copy, verify, then switch the pinned path to the canonical store."""
    facts = preflight(
        target=target,
        source_file=source_file,
        backend=backend,
        state_root=state_root,
        env=env,
        create_pinned_parent=True,
    )
    target_dir = Path(facts.target_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        facts.pinned.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MemoryMigrationError(
            "STAGING_WRITE_FAILED",
            f"cannot create the migration directories under {target_dir}: {exc}",
        ) from exc
    # N1: the symlink feasibility probe is an apply-time write, never a dry-run one.
    _probe_symlinks(facts.pinned.parent)
    backup_dir = _unique_dir(target_dir / "backups" / _stamp())
    _require_not_symlink(backup_dir, "backup directory")
    try:
        backup_dir.mkdir(parents=True, exist_ok=False)
        backup_db = backup_dir / "memory.db"
        shutil.copy2(facts.resolved_source, backup_db)
        os.chmod(backup_db, 0o600)
        if sha256_file(backup_db) != facts.sha256:
            raise MemoryMigrationError(
                "BACKUP_UNVERIFIED",
                f"backup copy does not match the source: {backup_db}",
            )
        (backup_dir / "backup.json").write_text(
            json.dumps(
                {
                    "sha256": facts.sha256,
                    "size": facts.size,
                    "source": str(facts.source),
                    "canonical": str(facts.canonical),
                    "pinned": str(facts.pinned),
                    "at": _stamp(),
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
    except MemoryMigrationError:
        raise
    except OSError as exc:
        raise MemoryMigrationError(
            "BACKUP_WRITE_FAILED",
            f"cannot write the backup under {backup_dir}: {exc}",
        ) from exc
    staging = target_dir / ".memory.db.partial"
    _require_not_symlink(staging, "staging path")
    for leftover in (staging, *_sidecars(staging)):
        try:
            leftover.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise MemoryMigrationError(
                "STAGING_WRITE_FAILED",
                f"cannot clear the staging path {leftover}: {exc}",
            ) from exc
    try:
        shutil.copy2(facts.resolved_source, staging)
    except OSError as exc:
        raise MemoryMigrationError(
            "STAGING_WRITE_FAILED",
            f"cannot write the staging copy at {staging}: {exc}",
        ) from exc
    if sha256_file(staging) != facts.sha256:
        raise MemoryMigrationError(
            "COPY_UNVERIFIED",
            f"staging copy does not match the source: {staging}",
        )
    _source_unchanged(facts)
    inspection = backend.inspect_copy(staging)
    integrity_ok = bool(inspection.get("integrity_ok"))
    total_count = inspection.get("total_count")
    if not integrity_ok:
        raise MemoryMigrationError(
            "COPY_UNVERIFIED",
            f"vendored integrity_check refused the staging copy: {staging}",
        )
    leftovers = [path for path in _sidecars(staging) if path.exists()]
    if leftovers:
        raise MemoryMigrationError(
            "COPY_SIDECARS_LEFT",
            "staging inspection left sidecars: " + ", ".join(str(path) for path in leftovers),
        )
    if sha256_file(staging) != facts.sha256:
        raise MemoryMigrationError(
            "COPY_UNVERIFIED",
            f"staging copy changed during verification: {staging}",
        )
    _source_unchanged(facts)
    try:
        if facts.canonical.exists() or facts.canonical.is_symlink():
            raise MemoryMigrationError("TARGET_EXISTS", f"target appeared during migration: {facts.canonical}")
        os.rename(staging, facts.canonical)
        temporary_link = facts.pinned.with_name(facts.pinned.name + ".tmp")
        _require_not_symlink(temporary_link, "pinned temp path")
        try:
            temporary_link.unlink()
        except FileNotFoundError:
            pass
        os.symlink(str(facts.canonical.resolve()), temporary_link)
        os.replace(temporary_link, facts.pinned)
        _verify_switch(facts)
    except MemoryMigrationError:
        raise
    except OSError as exc:
        raise MemoryMigrationError("SWITCH_UNVERIFIED", f"cannot switch the pinned path: {exc}") from exc
    status_note = ()
    try:
        status = backend.status()
    except MemoryBackendError as exc:
        status_note = (f"status verification skipped: {exc}",)
    else:
        if not status.exists:
            raise MemoryMigrationError(
                "SWITCH_UNVERIFIED",
                f"the backend does not see a store at {status.location} after the switch",
            )
        if Path(status.location).resolve() != facts.pinned.parent.resolve():
            raise MemoryMigrationError(
                "SWITCH_UNVERIFIED",
                f"the backend resolves {status.location}, expected {facts.pinned.parent}",
            )
    rollback_command = f"pact migrate-memory --rollback {backup_dir} --apply"
    return MigrationReport(
        mode="migrate",
        applied=True,
        source=str(facts.source),
        pinned=str(facts.pinned),
        canonical=str(facts.canonical),
        backup_dir=str(backup_dir),
        size_bytes=facts.size,
        sha256=facts.sha256,
        free_bytes=facts.free,
        integrity_ok=integrity_ok,
        total_count=int(total_count) if isinstance(total_count, int) else None,
        rollback_command=rollback_command,
        notes=(*_notes(facts, backup_dir), *status_note),
    )


def rollback_migration(
    *,
    backup_dir: Path,
    backend: CliMemoryBackend,
    apply: bool = False,
) -> MigrationReport:
    """Restore the pinned path from a backup; the canonical file is left in place."""
    backup_dir = Path(backup_dir)
    backup_db = backup_dir / "memory.db"
    manifest_path = backup_dir / "backup.json"
    if not backup_db.is_file() or not manifest_path.is_file():
        raise MemoryMigrationError(
            "NOTHING_TO_ROLLBACK",
            f"no backup (memory.db + backup.json) at {backup_dir}",
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MemoryMigrationError(
            "BACKUP_UNVERIFIED",
            f"cannot read the backup manifest: {exc}",
        ) from exc
    expected = str(manifest.get("sha256") or "")
    actual = sha256_file(backup_db)
    if not expected or actual != expected:
        raise MemoryMigrationError(
            "BACKUP_UNVERIFIED",
            f"backup bytes do not match backup.json: {backup_db}",
        )
    pinned = _pinned_file(backend)
    canonical = manifest.get("canonical")
    notes = (
        f"restored {backup_db} to {pinned}",
        (f"the canonical store is left in place at {canonical}; delete it after verification"
         if isinstance(canonical, str) and canonical else
         "the canonical store is left in place; delete it after verification"),
    )
    report = MigrationReport(
        mode="rollback",
        applied=False,
        source=str(backup_db),
        pinned=str(pinned),
        canonical=canonical if isinstance(canonical, str) else None,
        backup_dir=str(backup_dir),
        size_bytes=int(manifest.get("size") or 0) or backup_db.stat().st_size,
        sha256=actual,
        notes=("dry run: nothing written", *notes),
    )
    if not apply:
        return report
    _require_not_symlink(pinned.parent, "pinned store directory")
    try:
        pinned.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MemoryMigrationError(
            "RESTORE_WRITE_FAILED",
            f"cannot create the pinned store directory {pinned.parent}: {exc}",
        ) from exc
    _probe_symlinks(pinned.parent)
    staging = pinned.with_name(pinned.name + ".restore.tmp")
    _require_not_symlink(staging, "restore staging path")
    try:
        staging.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise MemoryMigrationError(
            "RESTORE_WRITE_FAILED",
            f"cannot clear the restore staging path {staging}: {exc}",
        ) from exc
    try:
        shutil.copy2(backup_db, staging)
        os.chmod(staging, 0o600)
        if sha256_file(staging) != actual:
            raise MemoryMigrationError(
                "BACKUP_UNVERIFIED",
                f"restore staging copy does not match the backup: {staging}",
            )
        os.replace(staging, pinned)
    except MemoryMigrationError:
        _unlink_quietly(staging)
        raise
    except OSError as exc:
        _unlink_quietly(staging)
        raise MemoryMigrationError(
            "RESTORE_WRITE_FAILED",
            f"cannot restore {pinned}: {exc}",
        ) from exc
    try:
        restored_sha = sha256_file(pinned)
    except OSError as exc:
        raise MemoryMigrationError(
            "RESTORE_WRITE_FAILED",
            f"cannot verify the restored store {pinned}: {exc}",
        ) from exc
    if restored_sha != actual:
        raise MemoryMigrationError(
            "BACKUP_UNVERIFIED",
            f"restored file does not match the backup: {pinned}",
        )
    # S4 (final hardening): bytes are not enough -- the vendor must still resolve
    # the pinned path to the restored store, or the rollback is not a rollback.
    try:
        status = backend.status()
    except MemoryBackendError as exc:
        raise MemoryMigrationError(
            "RESTORE_UNVERIFIED",
            f"cannot verify the restored store: {exc}",
        ) from exc
    if not status.exists or Path(status.location).resolve() != pinned.parent.resolve():
        raise MemoryMigrationError(
            "RESTORE_UNVERIFIED",
            "the backend does not resolve the restored store "
            f"(location={status.location}, exists={status.exists})",
        )
    return replace(report, applied=True, notes=notes)
