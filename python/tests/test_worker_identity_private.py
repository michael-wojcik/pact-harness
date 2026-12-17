"""Private worker directory and identity-record write guarantees (F-10 Python half)."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from pact_harness.runtime import worker_identity
from pact_harness.runtime.worker_identity import (
    PrivateDirError,
    ensure_private_dir,
    identity_record_path,
    write_identity_record,
)


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def test_ensure_private_dir_creates_nested_0700_under_any_umask(tmp_path: Path) -> None:
    old = os.umask(0o000)
    try:
        first = tmp_path / "umask000" / "a" / "b"
        result = ensure_private_dir(first)
        assert result == first.resolve()
        assert mode(first) == 0o700
        assert mode(first.parent) == 0o700
        assert mode(first.parent.parent) == 0o700
        assert mode(tmp_path) == 0o700  # tmp_path fixture itself is private
        os.umask(0o022)
        second = tmp_path / "umask022" / "c" / "d"
        assert ensure_private_dir(second) == second.resolve()
        assert mode(second) == 0o700
        assert mode(second.parent) == 0o700
        assert mode(second.parent.parent) == 0o700
        os.umask(0o077)
        third = tmp_path / "umask077" / "e"
        assert ensure_private_dir(third) == third.resolve()
        assert mode(third) == 0o700
    finally:
        os.umask(old)


def test_ensure_private_dir_repairs_final_but_not_existing_shared_parents(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o755)
    # Wider than allowed and restrictive both repair to exactly 0700.
    for bad in (0o755, 0o777, 0o750, 0o700, 0o600, 0o500, 0o000):
        final = shared / f"private-{bad:o}"
        final.mkdir()
        os.chmod(final, bad)
        assert ensure_private_dir(final) == final.resolve()
        assert mode(final) == 0o700
        assert mode(shared) == 0o755
    # Creating a leaf below an existing owned intermediate leaves that parent alone.
    parent = shared / "existing-parent"
    parent.mkdir()
    os.chmod(parent, 0o755)
    leaf = parent / "new-leaf"
    assert ensure_private_dir(leaf) == leaf.resolve()
    assert mode(leaf) == 0o700
    assert mode(parent) == 0o755


def test_ensure_private_dir_refuses_symlinks_without_touching_targets(tmp_path: Path) -> None:
    victim = tmp_path / "victim-dir"
    victim.mkdir()
    os.chmod(victim, 0o755)
    victim_file = tmp_path / "victim-file"
    victim_file.write_text("VICTIM", encoding="utf-8")
    link = tmp_path / "link-dir"
    link.symlink_to(victim, target_is_directory=True)
    with pytest.raises(PrivateDirError) as info:
        ensure_private_dir(link)
    assert "symlink" in str(info.value)
    assert mode(victim) == 0o755
    # Nested final beneath a symlinked user-owned parent is refused too.
    nested = link / "sub" / "leaf"
    with pytest.raises(PrivateDirError):
        ensure_private_dir(nested)
    assert not (victim / "sub").exists()
    # Dangling final and intermediate symlinks are refused.
    dangling = tmp_path / "dangling"
    dangling.symlink_to(tmp_path / "does-not-exist", target_is_directory=True)
    with pytest.raises(PrivateDirError):
        ensure_private_dir(dangling)
    link_file = tmp_path / "link-file"
    link_file.symlink_to(victim_file)
    with pytest.raises(PrivateDirError):
        ensure_private_dir(link_file)
    assert victim_file.read_text(encoding="utf-8") == "VICTIM"
    assert mode(victim) == 0o755


def test_ensure_private_dir_refuses_non_directories(tmp_path: Path) -> None:
    file_path = tmp_path / "plain-file"
    file_path.write_text("not a directory", encoding="utf-8")
    with pytest.raises(PrivateDirError) as info:
        ensure_private_dir(file_path)
    assert "not a directory" in str(info.value)
    with pytest.raises(PrivateDirError):
        ensure_private_dir(file_path / "child")
    assert not (tmp_path / "child").exists()
    assert file_path.read_text(encoding="utf-8") == "not a directory"


def test_ensure_private_dir_refuses_foreign_owned_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    final = tmp_path / "owned-by-someone-else"
    final.mkdir()
    os.chmod(final, 0o755)
    real_uid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: real_uid + 4242)
    with pytest.raises(PrivateDirError) as info:
        ensure_private_dir(final)
    assert "another user" in str(info.value)
    monkeypatch.setattr(os, "geteuid", lambda: real_uid)
    assert mode(final) == 0o755  # refusal did not chmod the directory
    missing = tmp_path / "foreign-would-create" / "leaf"
    monkeypatch.setattr(os, "geteuid", lambda: real_uid + 4242)
    with pytest.raises(PrivateDirError):
        ensure_private_dir(missing)
    monkeypatch.setattr(os, "geteuid", lambda: real_uid)
    assert not (tmp_path / "foreign-would-create").exists()


def test_identity_write_exclusive_temp_exact_mode_and_inode_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    socket = tmp_path / "state" / "pact-harness" / "worker.sock"
    record_path = identity_record_path(socket)
    record_path.parent.mkdir(parents=True)
    os.chmod(record_path.parent, 0o755)
    record_path.write_text("{\"old\": true}\n", encoding="utf-8")
    os.chmod(record_path, 0o644)
    old = record_path.parent / "prior-broad.identity.json"
    os.link(record_path, old)  # keep the prior inode observable after replacement
    old_inode = record_path.stat().st_ino
    # Make the fixed legacy temp name a symlink to a victim: the new writer must
    # never open or chmod it, and must choose a unique O_EXCL temp instead.
    victim = tmp_path / "victim.json"
    victim.write_text("VICTIM", encoding="utf-8")
    os.chmod(victim, 0o644)
    legacy_temp = record_path.with_name(record_path.name + ".tmp")
    legacy_temp.symlink_to(victim)
    opens: list[tuple[tuple[object, ...], object]] = []
    real_open = os.open
    real_replace = os.replace
    real_fchmod = os.fchmod
    observed: dict[str, object] = {}
    fchmod_modes: list[int] = []

    def spy_open(path, flags, *args, **kwargs):
        opens.append((str(path), flags, args))
        return real_open(path, flags, *args, **kwargs)

    def spy_fchmod(fd, bits):
        fchmod_modes.append(bits)
        return real_fchmod(fd, bits)

    def spy_replace(src, dst):
        src_path = Path(src)
        assert Path(dst) == record_path
        observed["src"] = src_path
        observed["src_mode"] = stat.S_IMODE(os.lstat(src_path).st_mode)
        observed["temps"] = sorted(p.name for p in record_path.parent.iterdir() if ".tmp-" in p.name)
        observed["final_inode_before"] = os.lstat(record_path).st_ino
        return real_replace(src, dst)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "fchmod", spy_fchmod)
    monkeypatch.setattr(os, "replace", spy_replace)
    old_umask = os.umask(0o000)
    try:
        written = write_identity_record(socket, tmp_path, identity={"digest": "abc"})
    finally:
        os.umask(old_umask)
    assert written == record_path
    assert mode(record_path.parent) == 0o700
    assert mode(record_path) == 0o600
    assert observed["final_inode_before"] == old_inode
    assert record_path.stat().st_ino != old_inode
    assert old.stat().st_ino == old_inode
    assert mode(old) == 0o644
    assert old.read_text(encoding="utf-8") == "{\"old\": true}\n"
    assert observed["src_mode"] == 0o600
    src_name = observed["src"].name
    assert src_name.startswith(record_path.name + ".tmp-") and src_name != record_path.name + ".tmp"
    assert src_name in observed["temps"]
    assert len(observed["temps"]) == 1
    # No broad temp remains after publish; legacy planted symlink/victim intact.
    leftovers = [p.name for p in record_path.parent.iterdir() if ".tmp-" in p.name or p.name.endswith(".tmp")]
    assert leftovers == [legacy_temp.name]
    assert legacy_temp.is_symlink()
    assert victim.read_text(encoding="utf-8") == "VICTIM"
    assert mode(victim) == 0o644
    # The temp creator used O_CREAT|O_EXCL|O_NOFOLLOW with mode 0600.
    temp_opens = [(p, flags, args) for (p, flags, args) in opens if ".tmp-" in p]
    assert len(temp_opens) == 1
    _, flags, fargs = temp_opens[0]
    assert flags & os.O_CREAT and flags & os.O_EXCL
    assert getattr(os, "O_NOFOLLOW", 0) == 0 or flags & os.O_NOFOLLOW
    assert fargs and fargs[0] == 0o600
    assert fchmod_modes.count(0o600) == 1
    parsed = json.loads(record_path.read_text(encoding="utf-8"))
    assert parsed["digest"] == "abc" and parsed["pid"] == os.getpid()
    assert parsed["socket"] == str(socket)
    worker_identity.remove_identity_record(socket)
    assert not record_path.exists()


def test_identity_write_failure_cleans_temp_and_keeps_previous_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    socket = tmp_path / "state" / "pact-harness" / "worker.sock"
    record_path = identity_record_path(socket)
    record_path.parent.mkdir(parents=True, mode=0o700)
    os.chmod(record_path.parent, 0o700)
    record_path.write_text("{\"previous\": true}\n", encoding="utf-8")
    os.chmod(record_path, 0o600)
    before = record_path.read_bytes()
    old_inode = record_path.stat().st_ino
    real_open = os.open
    opened: list[Path] = []

    def spy_open(path, flags, *args, **kwargs):
        opened.append(Path(path))
        return real_open(path, flags, *args, **kwargs)

    def failing_replace(src, dst):
        raise OSError("injected replace failure")

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="injected replace failure"):
        write_identity_record(socket, tmp_path, identity={"digest": "new"})
    assert record_path.read_bytes() == before
    assert record_path.stat().st_ino == old_inode
    temps = [p for p in opened if ".tmp-" in p.name]
    assert len(temps) == 1
    assert not temps[0].exists()
    assert sorted(p.name for p in record_path.parent.iterdir()) == [record_path.name]
