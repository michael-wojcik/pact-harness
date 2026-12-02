"""G-12 memory migration: the copy -> verify -> switch procedure and its refusals."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from _memory_db import make_memory_db
from pact_harness import memory_migration
from pact_harness.memory import MemoryStatus
from pact_harness.memory_migration import (
    REFUSAL_CODES,
    MemoryMigrationError,
    apply_migration,
    plan_migration,
    rollback_migration,
    sha256_file,
)

make_db = make_memory_db


class FakeBackend:
    """A backend stand-in: reports a location and fakes the vendor inspection."""

    def __init__(self, location: Path, inspection: dict | None = None) -> None:
        self.location = location
        self.inspection = inspection if inspection is not None else {
            "integrity_ok": True,
            "total_count": 0,
        }
        self.inspected: list[Path] = []

    def status(self) -> MemoryStatus:
        store = self.location / "memory.db"
        return MemoryStatus(
            backend="fake",
            location=str(self.location),
            exists=store.is_file() or store.is_symlink(),
        )

    def inspect_copy(self, path: Path) -> dict:
        self.inspected.append(Path(path))
        return dict(self.inspection)


def fixture_paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    home = tmp_path / "home"
    pinned_dir = home / ".claude" / "pact-memory"
    source = make_db(pinned_dir / "memory.db")
    return home, pinned_dir, source


def test_apply_copies_verifies_and_switches(tmp_path: Path) -> None:
    home, pinned_dir, source = fixture_paths(tmp_path)
    before = sha256_file(source)
    backend = FakeBackend(pinned_dir)
    target = tmp_path / "state" / "memory"
    report = apply_migration(target=target, backend=backend, state_root=tmp_path / "state")
    assert report.applied is True
    assert report.integrity_ok is True
    canonical = target / "memory.db"
    assert sha256_file(canonical) == before  # byte identity, the strongest proof
    assert sha256_file(source) == before  # the source bytes were not consumed
    assert (pinned_dir / "memory.db").is_symlink()
    assert (pinned_dir / "memory.db").resolve() == canonical.resolve()
    backup = Path(report.backup_dir or "")
    assert sha256_file(backup / "memory.db") == before
    manifest = json.loads((backup / "backup.json").read_text(encoding="utf-8"))
    assert manifest["sha256"] == before
    assert report.rollback_command and "--rollback" in report.rollback_command
    # The vendor inspection ran against the staging copy, which was renamed away.
    assert backend.inspected and backend.inspected[0] == target / ".memory.db.partial"
    assert not backend.inspected[0].exists()


def test_plan_writes_nothing(tmp_path: Path) -> None:
    _home, pinned_dir, source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    target = tmp_path / "state" / "memory"
    report = plan_migration(target=target, backend=backend, state_root=tmp_path / "state")
    assert report.applied is False
    assert report.sha256 == sha256_file(source)
    assert not (target / "memory.db").exists()
    assert not (target / "backups").exists()
    assert not (pinned_dir / "memory.db").is_symlink()
    assert backend.inspected == []
    assert any("dry run" in note for note in report.notes)


def test_refusal_codes_are_stable_and_unique() -> None:
    assert len(REFUSAL_CODES) == len(set(REFUSAL_CODES))
    assert {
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
    } <= set(REFUSAL_CODES)


def refusal(tmp_path: Path, **kwargs) -> str:
    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(**kwargs)
    return caught.value.code


def test_source_missing_is_refused(tmp_path: Path) -> None:
    backend = FakeBackend(tmp_path / "home" / ".claude" / "pact-memory")
    code = refusal(
        tmp_path,
        target=tmp_path / "state" / "memory",
        source_file=tmp_path / "absent.db",
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert code == "SOURCE_MISSING"


def test_a_wal_sidecar_is_refused(tmp_path: Path) -> None:
    _home, pinned_dir, source = fixture_paths(tmp_path)
    (source.with_name(source.name + "-wal")).write_bytes(b"wal")
    backend = FakeBackend(pinned_dir)
    code = refusal(
        tmp_path,
        target=tmp_path / "state" / "memory",
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert code == "SOURCE_NOT_QUIESCENT"


def test_an_existing_target_is_refused(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    target = tmp_path / "state" / "memory"
    target.mkdir(parents=True)
    (target / "memory.db").write_bytes(b"occupied")
    backend = FakeBackend(pinned_dir)
    code = refusal(tmp_path, target=target, backend=backend, state_root=tmp_path / "state")
    assert code == "TARGET_EXISTS"


def test_target_inside_the_source_directory_is_refused(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    code = refusal(tmp_path, target=pinned_dir, backend=backend, state_root=tmp_path / "state")
    assert code == "TARGET_INSIDE_SOURCE"


def test_an_unresolvable_pact_home_is_refused(tmp_path: Path) -> None:
    backend = FakeBackend(tmp_path / "home" / ".claude" / "pact-memory")
    code = refusal(
        tmp_path,
        target=None,
        backend=backend,
        state_root=tmp_path / "no-such-state",
    )
    assert code == "PACT_HOME_UNRESOLVED"


def test_the_d2_override_outside_a_temp_root_is_refused(tmp_path: Path) -> None:
    backend = FakeBackend(tmp_path / "home" / ".claude" / "pact-memory")
    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(
            target=tmp_path / "state" / "memory",
            backend=backend,
            state_root=Path("/pact-harness-durable-state"),
            env={"PACT_TEST_MEMORY_DIR": str(tmp_path / "mem")},
        )
    assert caught.value.code == "TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT"


def test_insufficient_space_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    monkeypatch.setattr(memory_migration, "_free_bytes", lambda directory: 0)
    code = refusal(
        tmp_path,
        target=tmp_path / "state" / "memory",
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert code == "INSUFFICIENT_SPACE"


def test_a_symlink_less_filesystem_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)

    def no_symlink(*args, **kwargs):
        raise OSError("operation not supported")

    monkeypatch.setattr(memory_migration.os, "symlink", no_symlink)
    code = refusal(
        tmp_path,
        target=tmp_path / "state" / "memory",
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert code == "SYMLINK_UNSUPPORTED"
    assert not (pinned_dir / "memory.db").is_symlink()


def test_source_movement_during_the_copy_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _home, pinned_dir, source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    real_copy = shutil.copy2
    calls = {"n": 0}

    def moving_copy(src, dst, *args, **kwargs):
        result = real_copy(src, dst, *args, **kwargs)
        calls["n"] += 1
        if calls["n"] == 2:  # after the staging copy, before the switch
            with open(source, "ab") as handle:
                handle.write(b"x")
        return result

    monkeypatch.setattr(memory_migration.shutil, "copy2", moving_copy)
    code = refusal(
        tmp_path,
        target=tmp_path / "state" / "memory",
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert code == "SOURCE_CHANGED"
    assert not (pinned_dir / "memory.db").is_symlink()
    assert not (tmp_path / "state" / "memory" / "memory.db").exists()


def test_a_failed_integrity_check_never_switches(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir, inspection={"integrity_ok": False, "total_count": 0})
    code = refusal(
        tmp_path,
        target=tmp_path / "state" / "memory",
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert code == "COPY_UNVERIFIED"
    assert not (pinned_dir / "memory.db").is_symlink()
    assert not (tmp_path / "state" / "memory" / "memory.db").exists()
    # The backup is the rollback artifact even when the copy is refused.
    backups = sorted((tmp_path / "state" / "memory" / "backups").iterdir())
    assert len(backups) == 1 and (backups[0] / "memory.db").is_file()


def test_rollback_restores_the_pinned_file(tmp_path: Path) -> None:
    home, pinned_dir, source = fixture_paths(tmp_path)
    original = sha256_file(source)
    backend = FakeBackend(pinned_dir)
    target = tmp_path / "state" / "memory"
    applied = apply_migration(target=target, backend=backend, state_root=tmp_path / "state")
    with open(target / "memory.db", "ab") as handle:
        handle.write(b"post-migration row")
    restored = rollback_migration(
        backup_dir=Path(applied.backup_dir or ""), backend=backend, apply=True
    )
    assert restored.applied is True
    pinned = pinned_dir / "memory.db"
    assert pinned.is_file() and not pinned.is_symlink()
    assert sha256_file(pinned) == original
    assert (target / "memory.db").is_file()  # canonical left in place


def test_rollback_without_a_backup_is_refused(tmp_path: Path) -> None:
    backend = FakeBackend(tmp_path / "home" / ".claude" / "pact-memory")
    with pytest.raises(MemoryMigrationError) as caught:
        rollback_migration(backup_dir=tmp_path / "nowhere", backend=backend, apply=True)
    assert caught.value.code == "NOTHING_TO_ROLLBACK"


def test_rollback_refuses_tampered_backup_bytes(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    applied = apply_migration(
        target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
    )
    backup = Path(applied.backup_dir or "")
    with open(backup / "memory.db", "ab") as handle:
        handle.write(b"tampered")
    with pytest.raises(MemoryMigrationError) as caught:
        rollback_migration(backup_dir=backup, backend=backend, apply=True)
    assert caught.value.code == "BACKUP_UNVERIFIED"
