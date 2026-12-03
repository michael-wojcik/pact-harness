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
    assert any("quiescent" in note for note in report.notes)  # N5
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
        "INSUFFICIENT_SPACE",
        "SWITCH_UNVERIFIED",
        "PINNED_STORE_DIFFERS",
        "TARGET_SYMLINKED",
        "BACKUP_WRITE_FAILED",
        "STAGING_WRITE_FAILED",
        "RESTORE_WRITE_FAILED",
        "RESTORE_UNVERIFIED",
        "TARGET_OUTSIDE_STATE_ROOT",
    } == set(REFUSAL_CODES)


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


def test_from_is_refused_when_the_live_pinned_store_differs(tmp_path: Path) -> None:
    _home, pinned_dir, live = fixture_paths(tmp_path)
    live_before = live.read_bytes()
    fixture = make_db(tmp_path / "fixture" / "memory.db")
    with open(fixture, "ab") as handle:
        handle.write(b"fixture-only")
    backend = FakeBackend(pinned_dir)
    target = tmp_path / "state" / "memory"
    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(
            target=target,
            source_file=fixture,
            backend=backend,
            state_root=tmp_path / "state",
        )
    assert caught.value.code == "PINNED_STORE_DIFFERS"
    assert live.read_bytes() == live_before
    assert not (target / "memory.db").exists()
    assert not (target / "backups").exists()  # nothing written, no backup claiming the fixture


def test_from_equal_to_the_pinned_store_is_allowed(tmp_path: Path) -> None:
    _home, pinned_dir, live = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    report = apply_migration(
        target=tmp_path / "state" / "memory",
        source_file=live,
        backend=backend,
        state_root=tmp_path / "state",
    )
    assert report.applied is True
    assert (pinned_dir / "memory.db").is_symlink()


def test_a_planted_backups_symlink_is_refused(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    target = tmp_path / "state" / "memory"
    target.mkdir(parents=True)
    victim = tmp_path / "victim"
    victim.mkdir()
    (target / "backups").symlink_to(victim, target_is_directory=True)
    backend = FakeBackend(pinned_dir)
    code = refusal(tmp_path, target=target, backend=backend, state_root=tmp_path / "state")
    assert code == "TARGET_SYMLINKED"
    assert list(victim.iterdir()) == []


def test_a_planted_staging_symlink_is_refused(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    target = tmp_path / "state" / "memory"
    target.mkdir(parents=True)
    victim = tmp_path / "victim.db"
    victim.write_bytes(b"do not touch")
    (target / ".memory.db.partial").symlink_to(victim)
    backend = FakeBackend(pinned_dir)
    code = refusal(tmp_path, target=target, backend=backend, state_root=tmp_path / "state")
    assert code == "TARGET_SYMLINKED"
    assert victim.read_bytes() == b"do not touch"  # the pre-planted victim is untouched


def test_a_dry_run_writes_nothing_against_a_read_only_pinned_dir(tmp_path: Path) -> None:
    # N1: the symlink feasibility probe used to run in preflight, so a dry run
    # tried to create a link inside the live pinned directory.
    _home, pinned_dir, source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    target = tmp_path / "state" / "memory"
    pinned_dir.chmod(0o500)
    try:
        report = plan_migration(
            target=target, backend=backend, state_root=tmp_path / "state"
        )
    finally:
        pinned_dir.chmod(0o700)
    assert report.applied is False
    assert report.sha256 == sha256_file(source)
    assert not (target / "memory.db").exists()
    assert not (pinned_dir / "memory.db").is_symlink()
    assert sorted(path.name for path in pinned_dir.iterdir()) == ["memory.db"]


def test_unique_dir_refuses_a_dangling_symlink_cleanly(tmp_path: Path) -> None:
    # N3: a dangling backup symlink must refuse with a code, not a traceback.
    base = tmp_path / "backups-2026-01-01T000000Z"
    base.symlink_to(tmp_path / "does-not-exist")
    with pytest.raises(MemoryMigrationError) as caught:
        memory_migration._unique_dir(base)
    assert caught.value.code == "TARGET_SYMLINKED"


def test_a_backup_permission_failure_is_a_stable_code(tmp_path: Path) -> None:
    # C2: a write-phase OSError must surface as a code, never a traceback.
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    target = tmp_path / "state" / "memory"
    target.mkdir(parents=True)
    backups = target / "backups"
    backups.mkdir()
    backups.chmod(0o500)
    backend = FakeBackend(pinned_dir)
    try:
        code = refusal(tmp_path, target=target, backend=backend, state_root=tmp_path / "state")
    finally:
        backups.chmod(0o700)
    assert code == "BACKUP_WRITE_FAILED"


def test_a_rollback_write_failure_is_a_stable_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    applied = apply_migration(
        target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
    )
    real_copy = shutil.copy2

    def failing_copy(src, dst, *args, **kwargs):
        if str(dst).endswith(".restore.tmp"):
            raise OSError(28, "No space left on device")
        return real_copy(src, dst, *args, **kwargs)

    monkeypatch.setattr(memory_migration.shutil, "copy2", failing_copy)
    with pytest.raises(MemoryMigrationError) as caught:
        rollback_migration(
            backup_dir=Path(applied.backup_dir or ""), backend=backend, apply=True
        )
    assert caught.value.code == "RESTORE_WRITE_FAILED"
    assert not (pinned_dir / "memory.db.restore.tmp").exists()


def test_rollback_verifies_the_store_resolution(tmp_path: Path) -> None:
    # Final hardening: restoring the bytes is not enough; the vendor must still
    # resolve the pinned path. A stubbed status that reports nothing must fail.
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    applied = apply_migration(
        target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
    )

    class UnresolvedBackend(FakeBackend):
        def status(self) -> MemoryStatus:
            return MemoryStatus(backend="fake", location=str(self.location), exists=False)

    with pytest.raises(MemoryMigrationError) as caught:
        rollback_migration(
            backup_dir=Path(applied.backup_dir or ""),
            backend=UnresolvedBackend(pinned_dir),
            apply=True,
        )
    assert caught.value.code == "RESTORE_UNVERIFIED"


def test_a_directory_creation_failure_is_a_stable_code(tmp_path: Path) -> None:
    # D1: the target directory mkdir is a write; a PermissionError must not
    # escape as a traceback.
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    parent = tmp_path / "readonly-parent"
    parent.mkdir()
    parent.chmod(0o500)
    target = parent / "memory"
    try:
        code = refusal(tmp_path, target=target, backend=backend, state_root=tmp_path / "state")
    finally:
        parent.chmod(0o700)
    assert code == "STAGING_WRITE_FAILED"
    assert not (parent / "memory").exists()


def test_a_production_target_outside_the_state_root_is_refused(tmp_path: Path) -> None:
    # D2: a --to outside the resolved state root would produce a store the
    # doctor rejects; refuse it up front. Temp-root lanes stay allowed.
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(
            target=Path("/pact-harness-outside-store/memory"),
            backend=backend,
            state_root=tmp_path / "state",
        )
    assert caught.value.code == "TARGET_OUTSIDE_STATE_ROOT"
    assert not Path("/pact-harness-outside-store").exists()


def test_a_temp_target_outside_a_durable_state_root_is_allowed(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    facts = memory_migration.preflight(
        target=tmp_path / "elsewhere" / "memory",
        source_file=None,
        backend=backend,
        state_root=Path("/pact-harness-durable-state"),
    )
    assert facts.target_dir == tmp_path / "elsewhere" / "memory"


def test_a_pre_existing_probe_named_file_is_never_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # C3: the old finally-block unlinked a probe-named file even when the
    # symlink create failed, so a pre-existing file could be destroyed.
    import os

    _home, pinned_dir, _source = fixture_paths(tmp_path)
    legacy = pinned_dir / f".pact-symlink-probe-{os.getpid()}"
    legacy.write_bytes(b"keep me")

    def no_symlink(*args, **kwargs):
        raise OSError("operation not supported")

    monkeypatch.setattr(memory_migration.os, "symlink", no_symlink)
    backend = FakeBackend(pinned_dir)
    code = refusal(
        tmp_path, target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
    )
    assert code == "SYMLINK_UNSUPPORTED"
    assert legacy.read_bytes() == b"keep me"


def test_the_symlink_probe_uses_a_random_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    names: list[str] = []
    real_symlink = os.symlink

    def recording_symlink(src, dst, *args, **kwargs):
        names.append(Path(dst).name)
        return real_symlink(src, dst, *args, **kwargs)

    monkeypatch.setattr(memory_migration.os, "symlink", recording_symlink)
    memory_migration._probe_symlinks(tmp_path)
    memory_migration._probe_symlinks(tmp_path)
    assert len(names) == 2
    assert names[0] != names[1]
    assert sorted(path.name for path in tmp_path.iterdir()) == []


def test_switch_verification_bites(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # T-S1: with os.replace neutered the switch does not happen; _verify_switch
    # must refuse. Removing that call makes this test fail (apply returns).
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    monkeypatch.setattr(memory_migration.os, "replace", lambda src, dst, *a, **k: None)
    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(
            target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
        )
    assert caught.value.code == "SWITCH_UNVERIFIED"


def test_copy_sidecar_check_bites(tmp_path: Path) -> None:
    # T-S1: if the staging sidecar check is removed, the migration would proceed;
    # this witness then fails because no COPY_SIDECARS_LEFT is raised.
    _home, pinned_dir, _source = fixture_paths(tmp_path)

    class SidecarBackend(FakeBackend):
        def inspect_copy(self, path: Path) -> dict:
            result = super().inspect_copy(path)
            Path(str(path) + "-wal").write_bytes(b"wal")
            return result

    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(
            target=tmp_path / "state" / "memory",
            backend=SidecarBackend(pinned_dir),
            state_root=tmp_path / "state",
        )
    assert caught.value.code == "COPY_SIDECARS_LEFT"


def test_wal_sidecar_beside_the_resolved_canonical_is_refused(tmp_path: Path) -> None:
    # A-B1: after a migration the pinned path is a symlink; SQLite writes its
    # -wal/-shm beside the RESOLVED canonical file, so quiescence must be
    # checked there or a live writer rows are lost.
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    first = apply_migration(
        target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
    )
    assert first.applied is True
    canonical = tmp_path / "state" / "memory" / "memory.db"
    canonical.with_name(canonical.name + "-wal").write_bytes(b"wal")
    with pytest.raises(MemoryMigrationError) as caught:
        apply_migration(
            target=tmp_path / "state2" / "memory", backend=backend, state_root=tmp_path / "state2"
        )
    assert caught.value.code == "SOURCE_NOT_QUIESCENT"
    # The pin still resolves to the first store, whose bytes were not replaced.
    assert (pinned_dir / "memory.db").resolve() == canonical.resolve()


def test_a_quiescent_retarget_copies_the_resolved_canonical(tmp_path: Path) -> None:
    _home, pinned_dir, _source = fixture_paths(tmp_path)
    backend = FakeBackend(pinned_dir)
    apply_migration(
        target=tmp_path / "state" / "memory", backend=backend, state_root=tmp_path / "state"
    )
    canonical = tmp_path / "state" / "memory" / "memory.db"
    before = sha256_file(canonical)
    second = apply_migration(
        target=tmp_path / "state2" / "memory", backend=backend, state_root=tmp_path / "state2"
    )
    assert second.applied is True
    moved = tmp_path / "state2" / "memory" / "memory.db"
    assert sha256_file(moved) == before  # copied the resolved canonical, byte for byte
    assert (pinned_dir / "memory.db").resolve() == moved.resolve()


def test_migrate_state_repoints_the_compat_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A-B2: moving the state root must re-point the pinned compat link and keep
    # `pact memory status` resolving at the new root.
    from pact_harness import cli

    home = tmp_path / "home"
    state = tmp_path / "state"
    moved = tmp_path / "state-moved"
    make_db(state / "memory" / "memory.db")
    (state / "pact-sessions" / "s1").mkdir(parents=True)
    (state / "pact-sessions" / "s1" / "session-journal.jsonl").write_text("{}\n")
    pinned = home / ".claude" / "pact-memory" / "memory.db"
    pinned.parent.mkdir(parents=True)
    pinned.symlink_to(state / "memory" / "memory.db")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.delenv("PACT_TEST_MEMORY_DIR", raising=False)
    code = cli.main(["migrate-state", "--to", str(moved)])
    assert code == 0
    moved_store = moved / "memory" / "memory.db"
    assert moved_store.is_file()
    assert not (state / "memory" / "memory.db").exists()
    assert pinned.is_symlink()
    assert pinned.resolve() == moved_store.resolve()
    capsys.readouterr()  # discard the migrate-state text output
    status_code = cli.main(["memory", "status", "--json"])
    assert status_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["exists"] is True
    assert Path(payload["location"]).resolve() == pinned.parent.resolve()
