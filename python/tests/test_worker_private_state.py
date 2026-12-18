"""Private worker socket/state guarantees exercised through real child processes (A21 / F-10)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime import warm, worker_identity
from pact_harness.runtime.worker_identity import (
    PrivateDirError,
    ensure_adapter_socket_parent,
    ensure_private_dir,
    identity_record_path,
    write_identity_record,
)


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def package_env() -> dict[str, str]:
    env = dict(os.environ)
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def short_root(prefix: str) -> Path:
    # AF_UNIX sun_path is bounded; keep the real socket path short on macOS.
    return Path(tempfile.mkdtemp(dir="/tmp", prefix=prefix))


def spawn(
    socket_path: Path, mask: int | None = None, *, strict_parent: bool = False
) -> warm.WarmWorkerProcess:
    previous = os.umask(mask) if mask is not None else None
    try:
        handle = warm.spawn_worker(
            python=sys.executable,
            plugin_root=plugin_root(),
            socket_path=socket_path,
            base_env=package_env(),
            strict_parent=strict_parent,
        )
        try:
            wait_until_ready(handle, socket_path)
        except BaseException:
            handle.stop()
            raise
        return handle
    finally:
        if previous is not None:
            os.umask(previous)


def wait_until_ready(handle: warm.WarmWorkerProcess, socket_path: Path, timeout_s: float = 20.0) -> Path:
    """Wait until this child has published its own identity record.

    spawn_worker returns once the child is launched; binding the socket and
    atomically publishing the identity record happen in the serving child.
    Reading the record before the publish races startup and is not a mode
    regression: the file simply does not exist yet.
    """
    record = identity_record_path(socket_path)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        returncode = handle.process.poll()
        if returncode is not None:
            raise AssertionError(f"worker exited with {returncode} before publishing its identity record")
        if record.is_file():
            try:
                payload = json.loads(record.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                payload = {}
            if payload.get("pid") == handle.process.pid and payload.get("socket") == str(socket_path):
                return record
        time.sleep(0.02)
    raise AssertionError("worker did not publish its identity record before the startup deadline")


def assert_worker_state(socket: Path, state: Path, pid: int) -> Path:
    assert mode(state) == 0o700, "adapter state root must be private"
    assert mode(socket.parent) == 0o700, "socket parent must be 0700"
    assert stat.S_ISDIR(os.lstat(socket.parent).st_mode)
    socket_stat = os.lstat(socket)
    assert stat.S_ISSOCK(socket_stat.st_mode)
    assert stat.S_IMODE(socket_stat.st_mode) == 0o600, "socket must be 0600"
    record = identity_record_path(socket)
    assert mode(record) == 0o600, "identity record must be 0600"
    payload = json.loads(record.read_text(encoding="utf-8"))
    assert payload["pid"] == pid
    assert payload["socket"] == str(socket)
    leftovers = [entry.name for entry in socket.parent.iterdir() if ".tmp-" in entry.name]
    assert leftovers == [], f"temporary identity files leaked: {leftovers}"
    return record


@pytest.mark.parametrize("mask", [0o022, 0o000], ids=["umask0022", "umask0000"])
def test_modes_under_umask_0022_and_0000(mask: int) -> None:
    root = short_root("pwu-")
    state = root / f"state-{mask:o}"
    socket = state / "pact-harness" / "worker.sock"
    try:
        handle = spawn(socket, mask=mask)
        try:
            assert handle.process.poll() is None
            record = assert_worker_state(socket, state, handle.process.pid)
        finally:
            handle.stop()
        assert not socket.exists() and not record.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_direct_python_serve_and_spawn_private() -> None:
    root = short_root("pws-")
    try:
        for mask in (0o022, 0o000):
            state = root / f"direct-{mask:o}"
            socket = state / "pact-harness" / "worker.sock"
            record = identity_record_path(socket)

            def set_umask(value: int = mask) -> None:
                os.umask(value)

            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "pact_harness",
                    "serve",
                    "--socket",
                    str(socket),
                    "--plugin-root",
                    str(plugin_root()),
                ],
                env=package_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                preexec_fn=set_umask,
            )
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        stderr = (process.stderr.read() if process.stderr else b"").decode("utf-8", "replace")
                        raise AssertionError(f"direct serve exited during startup: {stderr}")
                    if socket.exists() and record.is_file():
                        break
                    time.sleep(0.05)
                else:
                    raise AssertionError("direct serve never became ready")
                assert_worker_state(socket, state, process.pid)
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
            assert not socket.exists(), "cleanup removes the socket"
            assert not record.exists(), "cleanup removes the identity record"

        # The in-process spawn entry point uses the same private parent helper.
        state = root / "spawned"
        socket = state / "pact-harness" / "worker.sock"
        handle = spawn(socket, mask=0o000)
        try:
            record = assert_worker_state(socket, state, handle.process.pid)
        finally:
            handle.stop()
        assert not socket.exists() and not record.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_identity_temp_never_broader_than_0600(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = short_root("pwi-")
    socket = root / "state" / "pact-harness" / "worker.sock"
    record = identity_record_path(socket)
    real_open = os.open
    real_fchmod = os.fchmod
    real_replace = os.replace
    opens: list[dict[str, object]] = []
    chmods: list[int] = []
    replaced: dict[str, object] = {}

    def spy_open(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if ".tmp-" in os.fspath(path):
            opens.append({
                "path": str(path),
                "requested": args[0] if args else kwargs.get("mode"),
                "flags": flags,
                "observed": stat.S_IMODE(os.fstat(fd).st_mode),
            })
        return fd

    def spy_fchmod(fd, bits):
        chmods.append(bits)
        return real_fchmod(fd, bits)

    def spy_replace(src, dst):
        assert Path(dst) == record
        replaced["name"] = Path(src).name
        replaced["mode"] = mode(Path(src))
        replaced["inode"] = os.lstat(src).st_ino
        return real_replace(src, dst)

    monkeypatch.setattr(os, "open", spy_open)
    monkeypatch.setattr(os, "fchmod", spy_fchmod)
    monkeypatch.setattr(os, "replace", spy_replace)
    previous = os.umask(0o000)
    try:
        written = write_identity_record(socket, Path("/unused"), identity={"digest": "d"})
    finally:
        os.umask(previous)
        monkeypatch.undo()
    try:
        assert written == record
        assert len(opens) == 1
        opened = opens[0]
        assert opened["requested"] == 0o600
        assert opened["observed"] == 0o600, "temp inode must never be observable broader than 0600"
        assert int(opened["flags"]) & os.O_CREAT and int(opened["flags"]) & os.O_EXCL
        assert chmods.count(0o600) == 1
        assert replaced["mode"] == 0o600, "publish must replace an already-0600 inode"
        assert str(opened["path"]).endswith(str(replaced["name"]))
        assert mode(record) == 0o600
        assert os.lstat(record).st_ino == replaced["inode"]
        leftovers = [p.name for p in record.parent.iterdir() if ".tmp-" in p.name]
        assert leftovers == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_broad_existing_repaired_next_start() -> None:
    root = short_root("pwr-")
    try:
        state = root / "state"
        state.mkdir()
        os.chmod(state, 0o700)
        parent = state / "pact-harness"
        parent.mkdir()
        os.chmod(parent, 0o777)
        socket = parent / "worker.sock"
        record = identity_record_path(socket)
        record.write_text('{"old": true}\n', encoding="utf-8")
        os.chmod(record, 0o644)
        old_inode = os.lstat(record).st_ino
        handle = spawn(socket, mask=0o000)
        try:
            assert mode(parent) == 0o700, "existing broad socket parent must be repaired"
            assert mode(record) == 0o600, "existing broad identity record must be replaced 0600"
            assert os.lstat(record).st_ino != old_inode
            payload = json.loads(record.read_text(encoding="utf-8"))
            assert payload["pid"] == handle.process.pid
            assert payload.get("old") is None
            assert_worker_state(socket, state, handle.process.pid)
        finally:
            handle.stop()
        assert not socket.exists() and not record.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_symlink_or_foreign_parent_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = short_root("pwv-")
    try:
        victim_dir = root / "victim-dir"
        victim_dir.mkdir()
        os.chmod(victim_dir, 0o755)
        victim_file = root / "victim-file"
        victim_file.write_text("VICTIM", encoding="utf-8")
        os.chmod(victim_file, 0o644)

        # Symlinked socket parent.
        state = root / "state-symlink"
        state.mkdir()
        os.chmod(state, 0o700)
        parent = state / "pact-harness"
        parent.symlink_to(victim_dir, target_is_directory=True)
        socket = parent / "worker.sock"
        with pytest.raises(PrivateDirError, match="symlink"):
            warm.spawn_worker(python=sys.executable, plugin_root=plugin_root(), socket_path=socket, base_env=package_env())
        with pytest.raises(PrivateDirError, match="symlink"):
            warm.serve(socket, plugin_root())
        assert list(victim_dir.iterdir()) == []
        assert mode(victim_dir) == 0o755

        # Non-directory socket parent (both a plain file and symlink to file).
        state_file = root / "state-file"
        state_file.mkdir()
        os.chmod(state_file, 0o700)
        parent_file = state_file / "pact-harness"
        parent_file.write_text("not a directory", encoding="utf-8")
        os.chmod(parent_file, 0o600)
        socket_file = parent_file / "worker.sock"
        with pytest.raises(PrivateDirError, match="not a directory"):
            warm.spawn_worker(python=sys.executable, plugin_root=plugin_root(), socket_path=socket_file, base_env=package_env())
        with pytest.raises(PrivateDirError, match="not a directory"):
            warm.serve(socket_file, plugin_root())
        assert parent_file.read_text(encoding="utf-8") == "not a directory"
        assert mode(parent_file) == 0o600

        link_file = root / "parent-link-file"
        state_link = root / "state-link-file"
        state_link.mkdir()
        os.chmod(state_link, 0o700)
        link_file = state_link / "pact-harness"
        link_file.symlink_to(victim_file)
        with pytest.raises(PrivateDirError, match="symlink"):
            warm.spawn_worker(python=sys.executable, plugin_root=plugin_root(), socket_path=link_file / "worker.sock", base_env=package_env())
        assert victim_file.read_text(encoding="utf-8") == "VICTIM"
        assert mode(victim_file) == 0o644

        # Foreign-owned socket parent: validation fails explicitly before spawn/bind.
        state_foreign = root / "state-foreign"
        state_foreign.mkdir()
        os.chmod(state_foreign, 0o700)
        foreign_parent = state_foreign / "pact-harness"
        foreign_parent.mkdir()
        os.chmod(foreign_parent, 0o755)
        foreign_socket = foreign_parent / "worker.sock"
        real_uid = os.geteuid()
        monkeypatch.setattr(os, "geteuid", lambda: real_uid + 4242)
        with pytest.raises(PrivateDirError, match="another user"):
            warm.spawn_worker(python=sys.executable, plugin_root=plugin_root(), socket_path=foreign_socket, base_env=package_env())
        with pytest.raises(PrivateDirError, match="another user"):
            warm.serve(foreign_socket, plugin_root())
        monkeypatch.setattr(os, "geteuid", lambda: real_uid)
        assert mode(foreign_parent) == 0o755, "refusal must not chmod a foreign-owned directory"
        assert list(foreign_parent.iterdir()) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_concurrent_starts_preserve_modes() -> None:
    root = short_root("pwc-")
    try:
        state = root / "shared-state"
        parent = state / "pact-harness"
        sockets = [parent / f"worker-{index}.sock" for index in range(4)]
        previous = os.umask(0o000)
        try:
            with ThreadPoolExecutor(max_workers=len(sockets)) as pool:
                handles = list(pool.map(spawn, sockets))
        finally:
            os.umask(previous)
        try:
            assert len({handle.process.pid for handle in handles}) == len(sockets)
            assert all(handle.process.poll() is None for handle in handles)
            records = [
                assert_worker_state(socket, state, handle.process.pid)
                for socket, handle in zip(sockets, handles)
            ]
            assert mode(parent) == 0o700
            assert len({json.loads(record.read_text(encoding="utf-8"))["pid"] for record in records}) == len(sockets)
            assert len(list(parent.iterdir())) == len(sockets) * 2
        finally:
            for handle in handles:
                handle.stop()
        for socket, record in zip(sockets, records):
            assert not socket.exists() and not record.exists()
        assert mode(parent) == 0o700
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cleanup_removes_state() -> None:
    root = short_root("pwz-")
    try:
        state = root / "state"
        socket = state / "pact-harness" / "worker.sock"
        handle = spawn(socket, mask=0o022)
        record = assert_worker_state(socket, state, handle.process.pid)
        handle.stop()
        assert handle.process.poll() is not None
        assert not socket.exists(), "socket removed on cleanup"
        assert not record.exists(), "identity record removed on cleanup"
        parent_names = [entry.name for entry in socket.parent.iterdir()]
        assert parent_names == [], f"worker state leaked: {parent_names}"
        assert mode(socket.parent) == 0o700
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_strict_spawn_accepts_existing_0700_parent_without_repair() -> None:
    root = short_root("pwstrict-")
    try:
        state = root / "state"
        state.mkdir()
        os.chmod(state, 0o700)
        parent = root / "operator-private"
        parent.mkdir()
        os.chmod(parent, 0o700)
        before = os.lstat(parent)
        socket = parent / "worker.sock"
        handle = spawn(socket, mask=0o000, strict_parent=True)
        try:
            record = assert_worker_state(socket, state, handle.process.pid)
            after = os.lstat(parent)
            assert mode(parent) == 0o700
            assert after.st_ino == before.st_ino
            assert stat.S_IMODE(after.st_mode) == stat.S_IMODE(before.st_mode)
            assert mode(socket) == 0o600 and mode(record) == 0o600
        finally:
            handle.stop()
        assert not socket.exists() and not record.exists()
        assert mode(parent) == 0o700
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_strict_configured_parent_refuses_broad_directory_unchanged() -> None:
    root = short_root("pwref-")
    try:
        for bits in (0o755, 0o777, 0o750):
            parent = root / f"broad-{bits:o}"
            parent.mkdir()
            os.chmod(parent, bits)
            sentinel = parent / "operator-sentinel.txt"
            sentinel.write_text("leave me alone", encoding="utf-8")
            os.chmod(sentinel, 0o640)
            socket = parent / "worker.sock"
            record = identity_record_path(socket)
            record.write_text('{"old": true}\n', encoding="utf-8")
            os.chmod(record, 0o644)
            before = os.lstat(parent)
            before_record = record.read_bytes()
            with pytest.raises(PrivateDirError, match="existing directory is not private") as refusal:
                spawn(socket, mask=0o000, strict_parent=True)
            assert "expected 0700" in str(refusal.value)
            assert "refusing to chmod it" in str(refusal.value)
            assert "choose or create a private directory" in str(refusal.value)
            after = os.lstat(parent)
            assert stat.S_IMODE(after.st_mode) == bits, "refusal must not change the configured parent mode"
            assert after.st_ctime_ns == before.st_ctime_ns, "refusal must not chmod or touch the parent"
            assert after.st_ino == before.st_ino
            assert mode(sentinel) == 0o640
            assert sentinel.read_text(encoding="utf-8") == "leave me alone"
            assert record.read_bytes() == before_record and mode(record) == 0o644
            assert not socket.exists(), "refusal must happen before binding a socket"
            assert sorted(entry.name for entry in parent.iterdir()) == ["operator-sentinel.txt", record.name]
            # The low-level legacy entry point still repairs when explicitly used for
            # adapter-owned paths; only its default remains in force for spawn_worker.
            with pytest.raises(PrivateDirError, match="refusing to chmod it"):
                warm.serve(socket, plugin_root(), strict_parent=True)
            assert not socket.exists() and record.read_bytes() == before_record
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_direct_cli_strict_parent_accepts_0700_and_refuses_broad() -> None:
    root = short_root("pwcli-")
    try:
        state = root / "state"
        state.mkdir()
        os.chmod(state, 0o700)
        private = root / "operator-private"
        private.mkdir()
        os.chmod(private, 0o700)
        socket = private / "worker.sock"
        record = identity_record_path(socket)

        def set_umask() -> None:
            os.umask(0o000)

        command = [
            sys.executable,
            "-m",
            "pact_harness",
            "serve",
            "--socket",
            str(socket),
            "--plugin-root",
            str(plugin_root()),
        ]
        process = subprocess.Popen(
            command,
            env=package_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            preexec_fn=set_umask,
        )
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not (socket.exists() and record.is_file()):
                if process.poll() is not None:
                    stderr = (process.stderr.read() if process.stderr else b"").decode("utf-8", "replace")
                    raise AssertionError(f"direct strict serve exited during startup: {stderr}")
                time.sleep(0.05)
            assert socket.exists() and record.is_file(), "CLI strict serve did not become ready on an existing 0700 parent"
            assert_worker_state(socket, state, process.pid)
            assert mode(private) == 0o700
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)
        assert not socket.exists() and not record.exists()

        broad = root / "operator-broad"
        broad.mkdir()
        os.chmod(broad, 0o755)
        refused_socket = broad / "worker.sock"
        refused_record = identity_record_path(refused_socket)
        before = os.lstat(broad)
        refused = subprocess.run(
            [
                sys.executable,
                "-m",
                "pact_harness",
                "serve",
                "--socket",
                str(refused_socket),
                "--plugin-root",
                str(plugin_root()),
            ],
            env=package_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            preexec_fn=set_umask,
        )
        assert refused.returncode != 0, "CLI serve must fail on an existing non-private configured parent"
        for needle in ("existing directory is not private", "expected 0700", "refusing to chmod it", "choose or create a private directory"):
            assert needle in refused.stderr, refused.stderr
        after = os.lstat(broad)
        assert mode(broad) == 0o755 and after.st_ctime_ns == before.st_ctime_ns and after.st_ino == before.st_ino
        assert list(broad.iterdir()) == []
        assert not refused_socket.exists() and not refused_record.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_strict_missing_parents_created_0700_under_both_umasks() -> None:
    root = short_root("pwnew-")
    try:
        for mask in (0o022, 0o000):
            operator = root / f"operator-{mask:o}"
            operator.mkdir()
            os.chmod(operator, 0o755)
            operator_inode = os.lstat(operator).st_ino
            state = root / f"state-{mask:o}"
            state.mkdir()
            os.chmod(state, 0o700)
            socket = operator / "configured" / "nested" / "worker.sock"
            handle = spawn(socket, mask=mask, strict_parent=True)
            try:
                record = assert_worker_state(socket, state, handle.process.pid)
                assert mode(operator / "configured") == 0o700
                assert mode(socket.parent) == 0o700
                assert os.lstat(operator).st_ino == operator_inode
                assert mode(operator) == 0o755, "existing operator directory was not chmod'd"
                assert mode(socket) == 0o600 and mode(record) == 0o600
            finally:
                handle.stop()
            assert not socket.exists() and not record.exists()
            assert mode(socket.parent) == 0o700
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _adapter_socket(state: Path, pid: int = 4242, counter: int = 1) -> Path:
    return state / "pact-harness" / f"dsh-{pid}-{counter}.sock"


def _snapshot_directory(root: Path) -> tuple:
    """Record root metadata and child metadata/content without following links."""
    info = os.lstat(root)
    entries: list[tuple] = []
    for entry in sorted(os.scandir(root), key=lambda item: item.name):
        child = Path(entry.path)
        st = entry.stat(follow_symlinks=False)
        if stat.S_ISLNK(st.st_mode):
            value = "link->" + os.readlink(child)
        elif stat.S_ISREG(st.st_mode):
            value = "file:" + child.read_bytes().hex()
        elif stat.S_ISDIR(st.st_mode):
            value = "dir"
        else:
            value = f"other:{stat.S_IFMT(st.st_mode)}"
        entries.append((entry.name, stat.S_IMODE(st.st_mode), st.st_ino, st.st_ctime_ns, value))
    return (
        info.st_ino,
        stat.S_IMODE(info.st_mode),
        info.st_ctime_ns,
        info.st_mtime_ns,
        tuple(entries),
    )


def test_r22_adapter_socket_parent_accepts_private_root_alias_and_creates_missing_0700(tmp_path: Path) -> None:
    missing_root = tmp_path / "new-adapter-state"
    socket = _adapter_socket(missing_root, pid=7001, counter=2)
    parent = ensure_adapter_socket_parent(socket, missing_root)
    assert parent == (missing_root / "pact-harness").resolve(strict=True)
    assert mode(missing_root) == 0o700 and mode(parent) == 0o700
    assert os.lstat(missing_root).st_uid == os.geteuid()
    assert os.lstat(parent).st_uid == os.geteuid()
    assert list(parent.iterdir()) == [] and not socket.exists()

    physical = tmp_path / "physical-private-state"
    physical.mkdir()
    os.chmod(physical, 0o700)
    alias = tmp_path / "short-alias-state"
    alias.symlink_to(physical, target_is_directory=True)
    alias_socket = _adapter_socket(alias, pid=7002, counter=3)
    alias_parent = ensure_adapter_socket_parent(alias_socket, alias)
    assert alias_parent == (physical / "pact-harness").resolve(strict=True)
    assert mode(alias_parent) == 0o700
    assert alias.is_symlink() and os.readlink(alias) == str(physical)
    assert list(alias_parent.iterdir()) == []


def test_r22_missing_root_under_root_owned_platform_prefix_is_created_0700() -> None:
    platform_root = None
    for candidate in (Path("/private/tmp"), Path("/tmp")):
        try:
            info = os.lstat(candidate)
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode) and info.st_uid == 0:
            platform_root = candidate
            break
    if platform_root is None:
        pytest.skip("no root-owned platform temporary prefix available")
    unique = platform_root / f"pact-r22-{os.getpid()}-{os.urandom(8).hex()}.state"
    assert not os.path.lexists(unique)
    try:
        socket = _adapter_socket(unique, pid=7003, counter=4)
        parent = ensure_adapter_socket_parent(socket, unique)
        assert parent == (unique / "pact-harness").resolve(strict=True)
        assert mode(unique) == 0o700 and mode(parent) == 0o700
        assert os.lstat(unique).st_uid == os.geteuid()
        assert os.lstat(parent).st_uid == os.geteuid()
        assert list(parent.iterdir()) == []
    finally:
        if os.path.lexists(unique):
            shutil.rmtree(unique, ignore_errors=True)


def test_r22_existing_root_owned_foreign_root_and_foreign_missing_ancestor_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    platform_root = None
    for candidate in (Path("/private/tmp"), Path("/tmp")):
        try:
            info = os.lstat(candidate)
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode) and info.st_uid == 0:
            platform_root = candidate
            break
    if platform_root is None:
        pytest.skip("no root-owned platform temporary prefix available")
    platform_leaf = platform_root / "pact-harness"
    before_leaf = os.lstat(platform_leaf) if os.path.lexists(platform_leaf) else None
    real_uid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: real_uid + 4242)
    with pytest.raises(PrivateDirError, match="existing adapter state root is not owned by the current user"):
        ensure_adapter_socket_parent(_adapter_socket(platform_root, pid=7004), platform_root)
    after_leaf = os.lstat(platform_leaf) if os.path.lexists(platform_leaf) else None
    if before_leaf is None:
        assert after_leaf is None, "root-owned adapter root refusal must not create pact-harness"
    else:
        assert after_leaf is not None and (after_leaf.st_ino, after_leaf.st_ctime_ns, after_leaf.st_mode) == (
            before_leaf.st_ino, before_leaf.st_ctime_ns, before_leaf.st_mode
        )

    existing = tmp_path / "existing-owned-state"
    existing.mkdir()
    os.chmod(existing, 0o755)
    before_existing = os.lstat(existing)
    with pytest.raises(PrivateDirError, match="existing adapter state root is not owned by the current user"):
        ensure_adapter_socket_parent(_adapter_socket(existing, pid=7005), existing)
    after_existing = os.lstat(existing)
    assert (after_existing.st_ino, after_existing.st_ctime_ns, mode(existing)) == (
        before_existing.st_ino, before_existing.st_ctime_ns, 0o755
    )
    assert list(existing.iterdir()) == []

    missing = tmp_path / "missing-under-foreign-simulated-ancestor"
    before_parent = os.lstat(tmp_path)
    with pytest.raises(PrivateDirError, match="state-root ancestor is not owned by the current user or root"):
        ensure_adapter_socket_parent(_adapter_socket(missing, pid=7006), missing)
    assert not missing.exists()
    after_parent = os.lstat(tmp_path)
    assert (after_parent.st_ino, after_parent.st_ctime_ns) == (before_parent.st_ino, before_parent.st_ctime_ns)


def test_r22_adapter_socket_parent_refuses_root_non_dir_dangling_and_loop_aliases(
    tmp_path: Path,
) -> None:
    state = tmp_path / "own-private-state"
    state.mkdir()
    os.chmod(state, 0o700)
    for bad_socket in (
        state / "pact-harness" / "worker.sock",
        state / "elsewhere" / "dsh-1-1.sock",
        state / "pact-harness" / "dsh-1-1.sock.extra",
        state / "pact-harness" / "dsh-x-1.sock",
    ):
        with pytest.raises(PrivateDirError, match="refusing a socket outside the derived adapter-owned pact-harness path"):
            ensure_adapter_socket_parent(bad_socket, state)
    assert list(state.iterdir()) == []

    good_socket = _adapter_socket(state, pid=7010)
    for bad in (None, 17, b"/tmp/not-text", "", [], object()):
        with pytest.raises(PrivateDirError):
            ensure_adapter_socket_parent(bad, state)
        with pytest.raises(PrivateDirError):
            ensure_adapter_socket_parent(good_socket, bad)
    assert list(state.iterdir()) == []

    with pytest.raises(PrivateDirError, match="refusing the filesystem root as an adapter state root"):
        ensure_adapter_socket_parent(Path("/pact-harness/dsh-1-1.sock"), "/")
    slash_alias = tmp_path / "slash-alias"
    slash_alias.symlink_to("/", target_is_directory=True)
    with pytest.raises(PrivateDirError, match="refusing the filesystem root as an adapter state root"):
        ensure_adapter_socket_parent(_adapter_socket(slash_alias, pid=7011), slash_alias)
    assert slash_alias.is_symlink() and os.readlink(slash_alias) == "/"

    file_root = tmp_path / "file-root"
    file_root.write_text("not a directory", encoding="utf-8")
    os.chmod(file_root, 0o640)
    before_file = os.lstat(file_root)
    with pytest.raises(PrivateDirError, match="state-root alias does not resolve to a directory"):
        ensure_adapter_socket_parent(_adapter_socket(file_root, pid=7012), file_root)
    assert file_root.read_text(encoding="utf-8") == "not a directory"
    assert mode(file_root) == 0o640 and os.lstat(file_root).st_ino == before_file.st_ino

    dangling = tmp_path / "dangling-root-alias"
    dangling_target = tmp_path / "missing-alias-target"
    dangling.symlink_to(dangling_target, target_is_directory=True)
    with pytest.raises(PrivateDirError, match="state-root alias cannot be resolved to an existing directory"):
        ensure_adapter_socket_parent(_adapter_socket(dangling, pid=7013), dangling)
    assert dangling.is_symlink() and os.readlink(dangling) == str(dangling_target)
    assert not dangling_target.exists()

    loop_a = tmp_path / "loop-root-a"
    loop_b = tmp_path / "loop-root-b"
    loop_a.symlink_to(loop_b.name, target_is_directory=True)
    loop_b.symlink_to(loop_a.name, target_is_directory=True)
    with pytest.raises(PrivateDirError, match="state-root alias cannot be resolved to an existing directory"):
        ensure_adapter_socket_parent(_adapter_socket(loop_a, pid=7014), loop_a)
    assert loop_a.is_symlink() and loop_b.is_symlink()
    assert os.readlink(loop_a) == loop_b.name and os.readlink(loop_b) == loop_a.name
    assert list(state.iterdir()) == []


def test_r22_adapter_socket_parent_rejects_mismatched_raw_parent_without_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    physical = tmp_path / "physical-adapter-state"
    physical.mkdir()
    os.chmod(physical, 0o700)
    parent = physical / "pact-harness"
    parent.mkdir()
    os.chmod(parent, 0o700)
    alias = tmp_path / "alias-adapter-state"
    alias.symlink_to(physical, target_is_directory=True)
    raw_socket = _adapter_socket(alias, pid=7020)
    raw_parent = alias / "pact-harness"
    other = tmp_path / "diverted-parent"
    other.mkdir()
    os.chmod(other, 0o700)
    real_realpath = os.path.realpath

    def diverted(candidate, *args, **kwargs):
        if os.fspath(candidate) == str(raw_parent) and kwargs.get("strict") is True:
            return str(other)
        return real_realpath(candidate, *args, **kwargs)

    monkeypatch.setattr(worker_identity.os.path, "realpath", diverted)
    with pytest.raises(PrivateDirError, match="raw socket parent does not resolve to the validated private directory"):
        ensure_adapter_socket_parent(raw_socket, alias)
    assert alias.is_symlink() and list(parent.iterdir()) == []


def _identity_fixture(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    state = tmp_path / "adapter-state"
    state.mkdir()
    os.chmod(state, 0o700)
    parent = state / "pact-harness"
    parent.mkdir()
    os.chmod(parent, 0o700)
    socket = _adapter_socket(state, pid=31337, counter=7)
    dead = parent / "dsh-999999-1.sock.identity.json"
    dead.write_text(
        json.dumps({"pid": 99999999, "socket": "/dead/adapter/socket", "started_at": "2020-01-01T00:00:00+00:00"}),
        encoding="utf-8",
    )
    os.chmod(dead, 0o640)
    return state, parent, socket, dead


def test_r22_write_identity_record_refuses_mismatched_expected_parent_before_prune_or_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, parent, socket, dead = _identity_fixture(tmp_path)
    other = tmp_path / "other-private"
    other.mkdir()
    os.chmod(other, 0o700)
    root = plugin_root()
    before = _snapshot_directory(parent)

    def prune_forbidden(*args, **kwargs):
        raise AssertionError("dead-record pruning must not run before revalidation")

    def token_forbidden(*args, **kwargs):
        raise AssertionError("identity temp allocation must not run before revalidation")

    monkeypatch.setattr(worker_identity, "_prune_dead_identity_records", prune_forbidden)
    monkeypatch.setattr(worker_identity.secrets, "token_hex", token_forbidden)
    with pytest.raises(PrivateDirError, match="adapter socket parent changed after validation"):
        write_identity_record(socket, root, identity={"fixture": "r22"}, adapter_state_root=state, expected_parent=other)
    assert _snapshot_directory(parent) == before
    assert not identity_record_path(socket).exists()
    assert sorted(os.listdir(parent)) == [dead.name]


@pytest.mark.parametrize("change_kind", ["real_chmod", "different_parent"])
def test_r22_write_identity_record_revalidates_parent_before_prune_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change_kind: str
) -> None:
    state, parent, socket, dead = _identity_fixture(tmp_path)
    other = tmp_path / "other-private"
    other.mkdir()
    os.chmod(other, 0o700)
    other_before = os.lstat(other)
    root = plugin_root()
    before_dead = os.lstat(dead)
    dead_bytes = dead.read_bytes()
    real_validate = worker_identity.ensure_adapter_socket_parent
    calls = 0

    def changing(socket_arg, root_arg):
        nonlocal calls
        calls += 1
        if calls == 1:
            result = real_validate(socket_arg, root_arg)
            if change_kind == "real_chmod":
                os.chmod(parent, 0o755)
            return result
        if change_kind == "real_chmod":
            return real_validate(socket_arg, root_arg)
        return other

    def prune_forbidden(*args, **kwargs):
        raise AssertionError("dead-record pruning must not run before revalidation")

    def token_forbidden(*args, **kwargs):
        raise AssertionError("identity temp allocation must not run before revalidation")

    monkeypatch.setattr(worker_identity, "ensure_adapter_socket_parent", changing)
    monkeypatch.setattr(worker_identity, "_prune_dead_identity_records", prune_forbidden)
    monkeypatch.setattr(worker_identity.secrets, "token_hex", token_forbidden)
    with pytest.raises(PrivateDirError) as raised:
        write_identity_record(socket, root, identity={"fixture": "r22"}, adapter_state_root=state)
    assert calls == 2
    if change_kind == "real_chmod":
        assert "existing directory is not private" in str(raised.value)
        assert "refusing to chmod it" in str(raised.value)
        assert mode(parent) == 0o755, "refusal must not repair a broadened parent"
        os.chmod(parent, 0o700)
    else:
        assert "adapter socket parent changed before writing the identity record" in str(raised.value)
    after_dead = os.lstat(dead)
    assert dead.read_bytes() == dead_bytes
    assert (after_dead.st_ino, after_dead.st_ctime_ns, stat.S_IMODE(after_dead.st_mode)) == (
        before_dead.st_ino, before_dead.st_ctime_ns, 0o640
    )
    assert sorted(os.listdir(parent)) == [dead.name]
    assert not identity_record_path(socket).exists()
    assert not any(".tmp-" in name for name in os.listdir(parent))
    other_after = os.lstat(other)
    assert (other_after.st_ino, other_after.st_ctime_ns, mode(other)) == (
        other_before.st_ino, other_before.st_ctime_ns, 0o700
    )


def test_r22_warm_serve_initial_adapter_validation_refuses_before_import_or_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not warm.warm_supported():
        pytest.skip("warm worker transport unavailable on this platform")
    state, parent, socket, _dead = _identity_fixture(tmp_path)
    sentinel = b"existing path sentinel that must survive validation refusal\n"
    socket.write_bytes(sentinel)
    os.chmod(socket, 0o640)
    before_socket = os.lstat(socket)
    before_parent = _snapshot_directory(parent)
    root = plugin_root()
    imported: list[Path] = []

    def forbidden_import(hooks_dir):
        imported.append(Path(hooks_dir))
        raise AssertionError("hooks must not be imported before initial adapter validation")

    def refusing(socket_arg, root_arg):
        raise PrivateDirError("pact-harness: unsafe private directory injected adapter validation refusal")

    monkeypatch.setattr(warm, "ensure_adapter_socket_parent", refusing)
    monkeypatch.setattr(warm, "warm_import", forbidden_import)
    with pytest.raises(PrivateDirError, match="injected adapter validation refusal"):
        warm.serve(socket, root, adapter_state_root=state)
    assert imported == []
    assert socket.read_bytes() == sentinel and mode(socket) == 0o640
    after_socket = os.lstat(socket)
    assert (after_socket.st_ino, after_socket.st_ctime_ns) == (before_socket.st_ino, before_socket.st_ctime_ns)
    assert _snapshot_directory(parent) == before_parent
    assert not identity_record_path(socket).exists()


@pytest.mark.parametrize("change_kind", ["real_chmod", "different_parent"])
def test_r22_warm_serve_revalidation_blocks_unlink_bind_and_identity_after_parent_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change_kind: str
) -> None:
    if not warm.warm_supported():
        pytest.skip("warm worker transport unavailable on this platform")
    state, parent, socket, dead = _identity_fixture(tmp_path)
    sentinel = b"existing socket path sentinel; unlink or bind must not happen\n"
    socket.write_bytes(sentinel)
    os.chmod(socket, 0o640)
    other = tmp_path / "other-private"
    other.mkdir()
    os.chmod(other, 0o700)
    other_before = os.lstat(other)
    root = plugin_root()
    before_socket = os.lstat(socket)
    before_parent = _snapshot_directory(parent)
    real_validate = warm.ensure_adapter_socket_parent
    calls = 0
    imported: list[Path] = []
    forbidden_writes: list[str] = []

    def changing(socket_arg, root_arg):
        nonlocal calls
        calls += 1
        if calls == 1:
            result = real_validate(socket_arg, root_arg)
            if change_kind == "real_chmod":
                os.chmod(parent, 0o755)
            return result
        if change_kind == "real_chmod":
            return real_validate(socket_arg, root_arg)
        return other

    def spy_import(hooks_dir):
        imported.append(Path(hooks_dir))
        return 1

    def forbidden_write(*args, **kwargs):
        forbidden_writes.append("write_identity_record")
        raise AssertionError("identity write must not happen after pre-bind revalidation failure")

    monkeypatch.setattr(warm, "ensure_adapter_socket_parent", changing)
    monkeypatch.setattr(warm, "warm_import", spy_import)
    monkeypatch.setattr(warm, "tree_stamp", lambda plugin_root: "r22-stable-stamp")
    monkeypatch.setattr(warm, "identity_payload", lambda plugin_root: {"fixture": "r22-started"})
    monkeypatch.setattr(warm, "write_identity_record", forbidden_write)
    with pytest.raises(PrivateDirError) as raised:
        warm.serve(socket, root, adapter_state_root=state)
    assert calls == 2
    assert len(imported) == 1, "initial validation passed; changed-parent refusal is before unlink/bind"
    assert forbidden_writes == []
    if change_kind == "real_chmod":
        assert "existing directory is not private" in str(raised.value)
        assert "refusing to chmod it" in str(raised.value)
        assert mode(parent) == 0o755, "refusal must not repair a broadened parent"
    else:
        assert "adapter socket parent changed before bind" in str(raised.value)
    assert socket.read_bytes() == sentinel and mode(socket) == 0o640
    after_socket = os.lstat(socket)
    assert (after_socket.st_ino, after_socket.st_ctime_ns) == (before_socket.st_ino, before_socket.st_ctime_ns)
    assert sorted(os.listdir(parent)) == sorted(item[0] for item in before_parent[4])
    assert dead.exists() and not identity_record_path(socket).exists()
    assert not any(".tmp-" in name for name in os.listdir(parent))
    other_after = os.lstat(other)
    assert (other_after.st_ino, other_after.st_ctime_ns, mode(other)) == (
        other_before.st_ino, other_before.st_ctime_ns, 0o700
    )
    if change_kind == "real_chmod":
        os.chmod(parent, 0o700)
