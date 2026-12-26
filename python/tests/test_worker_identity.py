"""The warm worker's identity: the tree digest, its record, and the doctor check.

The ALERT this closes: a worker spawned before a plugin-tree swap kept serving
the old imported shared modules and the old cached registry. These tests bind
the identity primitives and the doctor finding; the node witnesses exercise the
refuse-and-respawn path through the real worker.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.runtime import worker_identity


def tree(tmp_path: Path, marker: str = "A") -> Path:
    root = tmp_path / "tree"
    hooks = root / "hooks" / "shared"
    hooks.mkdir(parents=True)
    (root / "hooks" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (hooks / "__init__.py").write_text("", encoding="utf-8")
    (hooks / "version.py").write_text(f'MARKER = "{marker}"\n', encoding="utf-8")
    return root


def test_the_digest_is_stable_and_changes_with_the_tree(tmp_path: Path) -> None:
    import sys

    root = tree(tmp_path)
    first = worker_identity.tree_digest(root)
    assert worker_identity.tree_digest(root) == first
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\n', encoding="utf-8")
    second = worker_identity.tree_digest(root)
    assert second != first
    # The stat-first path must notice the change through the stamp, not a cache.
    assert worker_identity.tree_stamp(root) != ()

    # R103-SEC-N1: real POSIX non-UTF-8 surrogateescape filename under hooks/ hashes
    # deterministically via os.fsencode() without raising UnicodeEncodeError.
    bad_file: Path | None = root / "hooks" / os.fsdecode(b"bad-\xff.py")
    try:
        bad_file.write_bytes(b"# non-utf8 filename\n")
    except OSError:
        assert not sys.platform.startswith("linux")
        bad_file = None
    if bad_file is not None:
        worker_identity.clear_cache()
        non_utf8_digest_1 = worker_identity.digest_of(root)
        non_utf8_digest_2 = worker_identity.digest_of(root)
        assert non_utf8_digest_1 == non_utf8_digest_2
        assert len(non_utf8_digest_1) == 64
        assert non_utf8_digest_1 != second
        assert worker_identity.tree_digest(root) == non_utf8_digest_1
        bad_file.write_bytes(b"# updated non-utf8 filename\n")
        assert worker_identity.digest_of(root) != non_utf8_digest_1


def test_the_digest_covers_hooks_json(tmp_path: Path) -> None:
    root = tree(tmp_path)
    before = worker_identity.tree_digest(root)
    (root / "hooks" / "hooks.json").write_text('{"hooks": {"PreToolUse": []}}', encoding="utf-8")
    assert worker_identity.tree_digest(root) != before


def test_the_pin_identity_resolves_from_the_checkout(tmp_path: Path) -> None:
    root = tree(tmp_path)
    assert worker_identity.pin_identity(root) == {}
    (tmp_path / "harness").mkdir()
    (tmp_path / "harness" / "pact-pin.json").write_text(
        json.dumps({"pactVersion": "9.9.9", "commit": "a" * 40, "tag": "v9.9.9"}),
        encoding="utf-8",
    )
    pin = worker_identity.pin_identity(root)
    assert pin["pactVersion"] == "9.9.9"
    assert worker_identity.pin_label(pin).startswith("PACT 9.9.9")


def test_the_record_round_trips_and_is_removed(tmp_path: Path) -> None:
    root = tree(tmp_path)
    socket = tmp_path / "state" / "pact-harness" / "dsh-1-1.sock"
    path = worker_identity.write_identity_record(socket, root)
    assert path.is_file()
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["pid"] == os.getpid()
    assert record["digest"] == worker_identity.tree_digest(root)
    assert worker_identity.worker_records(tmp_path / "state")
    worker_identity.remove_identity_record(socket)
    assert not path.exists()
    assert worker_identity.worker_records(tmp_path / "state") == []

    # TST-B1: strict_existing=True / strict_parent=True must catch special mode bits
    # (0o2700 setgid, 0o1700 sticky) via stat.S_IMODE without mutating the directory,
    # and strict_existing=False must strip inherited setgid back to exact 0o700.
    import stat

    for sp_mode, expected_label in ((0o2700, "mode 2700, expected 0700"), (0o1700, "mode 1700, expected 0700")):
        sp_dir = tmp_path / f"special-{sp_mode:o}"
        sp_dir.mkdir(mode=0o700)
        os.chmod(sp_dir, sp_mode)
        try:
            assert stat.S_IMODE(os.lstat(sp_dir).st_mode) == sp_mode
            with pytest.raises(worker_identity.PrivateDirError) as dir_err:
                worker_identity.ensure_private_dir(sp_dir, strict_existing=True)
            assert expected_label in str(dir_err.value)
            assert "refusing to chmod it" in str(dir_err.value)
            assert stat.S_IMODE(os.lstat(sp_dir).st_mode) == sp_mode

            with pytest.raises(worker_identity.PrivateDirError) as rec_err:
                worker_identity.write_identity_record(
                    sp_dir / "worker.sock", root, strict_parent=True
                )
            assert f"mode {sp_mode:04o}" in str(rec_err.value)
            assert "refusing to chmod it" in str(rec_err.value)
            assert stat.S_IMODE(os.lstat(sp_dir).st_mode) == sp_mode
            assert not worker_identity.identity_record_path(sp_dir / "worker.sock").exists()
        finally:
            os.chmod(sp_dir, 0o700)

    sgid_parent = tmp_path / "sgid-parent"
    sgid_parent.mkdir(mode=0o700)
    os.chmod(sgid_parent, 0o2700)
    try:
        inherited_child = sgid_parent / "inherited"
        os.mkdir(inherited_child, 0o700)
        os.chmod(inherited_child, 0o2700)
        assert stat.S_IMODE(os.lstat(inherited_child).st_mode) == 0o2700
        assert worker_identity.ensure_private_dir(
            inherited_child, strict_existing=False
        ) == inherited_child.resolve()
        assert stat.S_IMODE(os.lstat(inherited_child).st_mode) == 0o700
    finally:
        os.chmod(sgid_parent, 0o700)


def test_a_live_worker_with_a_different_digest_is_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "pid_owns_record" in worker_identity.__all__
    assert worker_identity.pid_owns_record is worker_identity._pid_owns_record
    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    monkeypatch.setattr(worker_identity, "pid_owns_record", lambda record: True)
    assert worker_identity.stale_worker_findings(state, root) == []
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\n', encoding="utf-8")
    findings = worker_identity.stale_worker_findings(state, root)
    assert len(findings) == 1
    assert findings[0].startswith("stale_worker: pid ")


def test_a_dead_worker_record_is_ignored(tmp_path: Path) -> None:
    import subprocess

    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pid"] = 999_999_999
    path.write_text(json.dumps(record), encoding="utf-8")
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\n', encoding="utf-8")
    assert worker_identity.stale_worker_findings(state, root) == []


def test_the_doctor_reports_a_stale_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pact_harness import cli
    from pact_harness.paths import StateRoot

    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    if plugin is None or not plugin.is_dir():
        pytest.skip("vendored submodule not checked out")

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, plugin)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["digest"] = "0" * 64
    path.write_text(json.dumps(record), encoding="utf-8")
    # This record names the pytest process, not a pact worker; the pid-owner
    # guard is exercised separately and forced here so the doctor path is what
    # this test isolates.
    monkeypatch.setattr(worker_identity, "_pid_owns_record", lambda record: True)

    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["worker_identity"] is not None
    assert payload["worker_identity"]["findings"]
    assert payload["worker_identity"]["limit"].strip()
    assert any(item.startswith("stale_worker:") for item in payload["warnings"])
    assert code in (0, 1)


def test_the_doctor_reports_an_unreadable_tree_instead_of_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pact_harness import cli
    from pact_harness.paths import StateRoot

    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    if plugin is None or not plugin.is_dir():
        pytest.skip("vendored submodule not checked out")

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )

    def unstable(*args, **kwargs):
        raise worker_identity.TreeUnstableError("cannot read hooks/shared/version.py")

    monkeypatch.setattr(worker_identity, "stale_worker_findings", unstable)
    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["worker_identity"]["unreadable"].startswith("cannot read")
    assert any(
        item.startswith("worker_identity_unreadable:") for item in payload["warnings"]
    )
    assert code in (0, 1)


def test_an_unreadable_file_is_treated_as_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tree(tmp_path)
    worker_identity.clear_cache()

    # R103-SEC-N1: non-surrogateescape lone high surrogate in relative path raises
    # TreeUnstableError cleanly instead of raw UnicodeEncodeError.
    real_file = root / "hooks" / "hooks.json"
    with monkeypatch.context() as mp:
        mp.setattr(
            worker_identity,
            "_entries",
            lambda _root: (("hooks/bad-\ud800.py", real_file),),
        )
        with pytest.raises(
            worker_identity.TreeUnstableError, match="cannot encode relative path"
        ) as enc_exc:
            worker_identity.digest_of(root)
    assert "\ud800" not in str(enc_exc.value)

    worker_identity.clear_cache()

    def boom(self: Path) -> bytes:
        raise OSError("gone under the check")

    monkeypatch.setattr("pathlib.Path.read_bytes", boom)
    with pytest.raises(worker_identity.TreeUnstableError):
        worker_identity.tree_digest(root)


def test_a_reused_pid_is_not_mistaken_for_the_worker(tmp_path: Path) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    # The record now names this pytest process but a socket it does not own:
    # the command-line guard must treat the pid as reused and stay quiet.
    record["pid"] = os.getpid()
    record["socket"] = "/tmp/not-our-worker.sock"
    record["digest"] = "0" * 64
    path.write_text(json.dumps(record), encoding="utf-8")
    assert worker_identity.stale_worker_findings(state, root) == []


def test_a_real_worker_writes_and_removes_its_identity_record(tmp_path: Path) -> None:
    import shutil
    import subprocess
    import sys
    import tempfile
    import time

    root = tree(tmp_path)
    short_root = Path(tempfile.mkdtemp(dir="/tmp", prefix="pwi-"))
    state = short_root
    socket = state / "pact-harness" / "worker.sock"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(worker_identity.__file__).resolve().parents[2])
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pact_harness",
            "serve",
            "--socket",
            str(socket),
            "--plugin-root",
            str(root),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 20
        record = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                stderr = process.stderr.read().decode("utf-8", "replace")
                raise AssertionError(f"worker exited during startup: {stderr}")
            path = worker_identity.identity_record_path(socket)
            if path.is_file() and socket.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                break
            time.sleep(0.05)
        assert record is not None, "the worker never wrote its identity record"
        expected = worker_identity.identity_payload(root)
        assert record["pid"] == process.pid
        assert record["digest"] == expected["digest"]
        assert record["pin"] == expected["pin"]
        assert record["plugin_root"] == expected["plugin_root"]

        # The real process command contains the recorded socket, so the doctor's
        # ownership guard sees it, and a changed tree is a stale worker.
        (root / "hooks" / "shared" / "version.py").write_text(
            'MARKER = "B"\n', encoding="utf-8"
        )
        findings = worker_identity.stale_worker_findings(state, root)
        assert findings and findings[0].startswith(f"stale_worker: pid {process.pid}")
        assert "digest" in findings[0]
    finally:
        process.terminate()
        process.wait(timeout=10)
        if process.stderr is not None:
            process.stderr.close()
    assert not worker_identity.identity_record_path(socket).exists()
    assert not socket.exists()
    shutil.rmtree(short_root)


def test_sigterm_during_a_request_still_cleans_up(tmp_path: Path) -> None:
    import shutil
    import socket as socket_module
    import subprocess
    import sys
    import tempfile
    import time

    root = tree(tmp_path)
    short_root = Path(tempfile.mkdtemp(dir="/tmp", prefix="pws-"))
    state = short_root
    socket_path = state / "pact-harness" / "worker.sock"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(worker_identity.__file__).resolve().parents[2])
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pact_harness",
            "serve",
            "--socket",
            str(socket_path),
            "--plugin-root",
            str(root),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    connection = None
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                stderr = process.stderr.read().decode("utf-8", "replace")
                raise AssertionError(f"worker exited during startup: {stderr}")
            if socket_path.exists() and worker_identity.identity_record_path(socket_path).is_file():
                break
            time.sleep(0.05)
        else:
            raise AssertionError("worker never became ready")

        # Hold a connection open with no frame: the server is blocked in recv
        # inside the request handler when SIGTERM arrives. Before the re-raise,
        # SystemExit was swallowed as a request error and the worker survived.
        connection = socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_STREAM)
        connection.connect(str(socket_path))
        # Let the server accept and block in recv (inside the request handler):
        # that is the window where the old code swallowed SystemExit.
        time.sleep(0.3)
        process.terminate()
        process.wait(timeout=10)
        assert not worker_identity.identity_record_path(socket_path).exists()
        assert not socket_path.exists()
    finally:
        if connection is not None:
            connection.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        if process.stderr is not None:
            process.stderr.close()
        shutil.rmtree(short_root, ignore_errors=True)


def test_a_truncated_command_does_not_hide_a_stale_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    # The process is live and its ps line is truncated before the socket path:
    # the guard cannot prove reuse, so the stale worker must still be reported.
    truncated = "python3 -m pact_harness serve --sock"
    monkeypatch.setattr(worker_identity, "_proc_command", lambda pid: None)
    monkeypatch.setattr(
        worker_identity,
        "_ps_command",
        lambda args: None if "-ww" in args else truncated,
    )
    (root / "hooks" / "shared" / "version.py").write_text(
        'MARKER = "B"\\n', encoding="utf-8"
    )
    findings = worker_identity.stale_worker_findings(state, root)
    assert findings and findings[0].startswith(f"stale_worker: pid {os.getpid()}")
    assert "digest" in findings[0]


def test_a_full_command_proves_ownership_and_a_foreign_one_proves_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    (root / "hooks" / "shared" / "version.py").write_text(
        'MARKER = "B"\\n', encoding="utf-8"
    )
    command = f"python3 -m pact_harness serve --socket {socket}"
    monkeypatch.setattr(worker_identity, "_proc_command", lambda pid: command)
    monkeypatch.setattr(worker_identity, "_ps_command", lambda args: None)
    findings = worker_identity.stale_worker_findings(state, root)
    assert findings
    # A non-truncating command that lacks the socket proves the pid was reused.
    monkeypatch.setattr(
        worker_identity,
        "_proc_command",
        lambda pid: "python3 -m some.other.worker",
    )
    assert worker_identity.stale_worker_findings(state, root) == []


def test_a_huge_pid_is_dead_not_an_overflow(tmp_path: Path) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, root)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pid"] = 2 ** 200
    record["digest"] = "0" * 64
    path.write_text(json.dumps(record), encoding="utf-8")
    (root / "hooks" / "shared" / "version.py").write_text('MARKER = "B"\\n', encoding="utf-8")
    assert worker_identity.stale_worker_findings(state, root) == []


def test_a_huge_pid_record_does_not_crash_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pact_harness import cli
    from pact_harness.paths import StateRoot

    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    if plugin is None or not plugin.is_dir():
        pytest.skip("vendored submodule not checked out")

    state = tmp_path / "state"
    monkeypatch.setattr(
        "pact_harness.cli.resolve_state_root",
        lambda **kwargs: StateRoot(path=state, source="test"),
    )
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setattr(
        "pact_harness.install.dsh.resolve_dsh_home", lambda *args, **kwargs: tmp_path / "dsh"
    )
    socket = state / "pact-harness" / "dsh-1-1.sock"
    worker_identity.write_identity_record(socket, plugin)
    path = worker_identity.identity_record_path(socket)
    record = json.loads(path.read_text(encoding="utf-8"))
    record["pid"] = 2 ** 200
    record["digest"] = "0" * 64
    path.write_text(json.dumps(record), encoding="utf-8")

    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["worker_identity"]["findings"] == []
    assert code in (0, 1)


def test_a_record_write_failure_cleans_up_the_socket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    import sys
    import tempfile
    from pact_harness.runtime import warm

    root = tree(tmp_path)
    short_root = Path(tempfile.mkdtemp(dir="/tmp", prefix="pwf-"))
    socket_path = short_root / "pact-harness" / "worker.sock"

    def unstable(*args, **kwargs):
        raise worker_identity.TreeUnstableError("moved between identity and record")

    monkeypatch.setattr(warm, "write_identity_record", unstable)
    saved_sys_path = list(sys.path)
    saved_shared = {
        key: mod
        for key, mod in sys.modules.items()
        if key == "shared" or key.startswith("shared.")
    }
    try:
        for key in list(sys.modules):
            if key == "shared" or key.startswith("shared."):
                sys.modules.pop(key, None)
        with pytest.raises(warm.WarmTransportError):
            warm.serve(socket_path, root)
        assert not socket_path.exists()
    finally:
        sys.path[:] = saved_sys_path
        for key in list(sys.modules):
            if key == "shared" or key.startswith("shared."):
                sys.modules.pop(key, None)
        sys.modules.update(saved_shared)
        shutil.rmtree(short_root, ignore_errors=True)


def test_a_dead_identity_record_is_pruned_by_the_next_write(tmp_path: Path) -> None:
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    directory = state / "pact-harness"
    directory.mkdir(parents=True)
    # A reaped pid stands in for any worker that died without cleanup.
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = proc.pid
    proc.wait()

    dead_socket = directory / "dead.sock"
    dead_path = worker_identity.identity_record_path(dead_socket)
    dead_path.write_text(
        json.dumps({"pid": dead_pid, "socket": str(dead_socket)}), encoding="utf-8"
    )
    live_socket = directory / "live.sock"
    live_path = worker_identity.identity_record_path(live_socket)
    live_path.write_text(
        json.dumps({"pid": os.getpid(), "socket": str(live_socket)}), encoding="utf-8"
    )

    current_socket = directory / "current.sock"
    worker_identity.write_identity_record(current_socket, root)

    assert not dead_path.exists(), "the dead-pid record must be reaped"
    assert live_path.exists(), "a live-pid record must be kept"
    assert worker_identity.identity_record_path(current_socket).is_file()


def test_a_sigkilled_worker_record_is_reaped_on_the_next_write(tmp_path: Path) -> None:
    import signal
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    directory = state / "pact-harness"
    directory.mkdir(parents=True)

    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        old_socket = directory / "killed.sock"
        old_path = worker_identity.identity_record_path(old_socket)
        old_path.write_text(
            json.dumps({"pid": worker.pid, "socket": str(old_socket)}), encoding="utf-8"
        )
        os.kill(worker.pid, signal.SIGKILL)
        worker.wait(timeout=10)

        # The killed worker can never run its own cleanup; the next spawn's write
        # must reap the stale record.
        worker_identity.write_identity_record(directory / "new.sock", root)
        assert not old_path.exists()
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=10)


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    return env


def test_a_fifo_sibling_does_not_block_the_next_write(tmp_path: Path) -> None:
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from pact_harness.runtime import worker_identity\n"
        "state = Path(sys.argv[1]); tree = Path(sys.argv[2])\n"
        "directory = state / 'pact-harness'; directory.mkdir(parents=True, exist_ok=True)\n"
        "os.mkfifo(directory / 'fifo.sock.identity.json')\n"
        "worker_identity.write_identity_record(directory / 'current.sock', tree)\n"
        "print('ok')\n"
    )
    process = subprocess.run(
        [sys.executable, "-c", script, str(state), str(root)],
        env=_child_env(),
        capture_output=True,
        timeout=15,
    )
    assert process.returncode == 0, process.stderr[-500:]
    assert b"ok" in process.stdout
    assert (state / "pact-harness" / "current.sock.identity.json").is_file()


def test_a_deeply_nested_sibling_does_not_break_the_next_write(tmp_path: Path) -> None:
    import shutil
    import subprocess
    import sys

    python = shutil.which("python3.12") or sys.executable
    root = tree(tmp_path)
    state = tmp_path / "state"
    script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from pact_harness.runtime import worker_identity\n"
        "state = Path(sys.argv[1]); tree = Path(sys.argv[2])\n"
        "directory = state / 'pact-harness'; directory.mkdir(parents=True, exist_ok=True)\n"
        "deep = '{\"pid\": 1, \"padding\": ' + '[' * 10000 + ']' * 10000 + '}'\n"
        "(directory / 'deep.sock.identity.json').write_text(deep, encoding='utf-8')\n"
        "worker_identity.write_identity_record(directory / 'current.sock', tree)\n"
        "print('ok')\n"
    )
    process = subprocess.run(
        [python, "-c", script, str(state), str(root)],
        env=_child_env(),
        capture_output=True,
        timeout=20,
    )
    assert process.returncode == 0, process.stderr[-500:]
    assert (state / "pact-harness" / "current.sock.identity.json").is_file()


def test_an_unprovable_sibling_record_is_kept(tmp_path: Path) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    directory = state / "pact-harness"
    directory.mkdir(parents=True)
    contents = [
        "[1, 2]",
        '{"socket": "no pid"}',
        '{"pid": "123"}',
        '{"pid": true}',
    ]
    keep = []
    for index, text in enumerate(contents):
        path = directory / f"keep-{index}.sock.identity.json"
        path.write_text(text, encoding="utf-8")
        keep.append(path)

    worker_identity.write_identity_record(directory / "current.sock", root)
    assert all(path.exists() for path in keep), "unprovable records must be kept"


def test_a_read_failure_in_the_reaper_does_not_lose_the_current_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tree(tmp_path)
    state = tmp_path / "state"
    directory = state / "pact-harness"
    directory.mkdir(parents=True)
    (directory / "bad.sock.identity.json").write_text("{}", encoding="utf-8")

    def boom(path: Path, *, max_bytes: int):
        raise RuntimeError("boom")

    monkeypatch.setattr(worker_identity, "read_regular_file", boom)
    worker_identity.write_identity_record(directory / "current.sock", root)
    assert (directory / "current.sock.identity.json").is_file()


def test_a_swapped_in_live_record_is_not_unlinked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    directory = state / "pact-harness"
    directory.mkdir(parents=True)
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = proc.pid
    proc.wait()
    sibling = directory / "dead.sock"
    sibling_path = worker_identity.identity_record_path(sibling)
    sibling_path.write_text(
        json.dumps({"pid": dead_pid, "socket": str(sibling)}), encoding="utf-8"
    )

    real = worker_identity.read_regular_file

    def swapped(path: Path, *, max_bytes: int):
        opened = real(path, max_bytes=max_bytes)
        if opened is not None:
            replacement = path.with_name(path.name + ".swap")
            replacement.write_text(
                json.dumps({"pid": os.getpid(), "socket": str(sibling)}), encoding="utf-8"
            )
            os.replace(replacement, path)
        return opened

    monkeypatch.setattr(worker_identity, "read_regular_file", swapped)
    worker_identity.write_identity_record(directory / "current.sock", root)

    assert sibling_path.exists(), "a swapped-in live record must survive"
    assert json.loads(sibling_path.read_text(encoding="utf-8"))["pid"] == os.getpid()

    # SEC-N2: _prune_dead_identity_records re-checks via os.lstat so a path swapped
    # to a symlink pointing at the original dead-record inode is NOT unlinked.
    sym_sibling = directory / "dead-sym.sock"
    sym_path = worker_identity.identity_record_path(sym_sibling)
    sym_path.write_text(
        json.dumps({"pid": dead_pid, "socket": str(sym_sibling)}), encoding="utf-8"
    )
    moved_target = directory / "moved-dead-target.json"

    def swap_to_symlink(path: Path, *, max_bytes: int):
        opened = real(path, max_bytes=max_bytes)
        if opened is not None and path == sym_path:
            os.replace(path, moved_target)
            path.symlink_to(moved_target)
        return opened

    with monkeypatch.context() as mp_sym:
        mp_sym.setattr(worker_identity, "read_regular_file", swap_to_symlink)
        worker_identity._prune_dead_identity_records(directory / "current.sock")
    assert sym_path.is_symlink(), "lstat inode check must refuse to unlink a swapped-in symlink"
    assert moved_target.is_file()

    # TST-B1 individual-site kill guards for stat.S_IMODE at lines 90, 129, 253, 637:
    import stat
    from types import SimpleNamespace

    # Site 90: _validate_private_dir_fd refuses if special bits survive fchmod.
    s90_dir = tmp_path / "site90"
    s90_dir.mkdir(mode=0o700)
    os.chmod(s90_dir, 0o2700)
    try:
        with monkeypatch.context() as mp_s90:
            mp_s90.setattr(worker_identity.os, "chmod", lambda *_a, **_kw: None)
            mp_s90.setattr(worker_identity.os, "fchmod", lambda *_a, **_kw: None)
            with pytest.raises(worker_identity.PrivateDirError, match="could not establish mode 0700"):
                worker_identity._validate_private_dir_fd(s90_dir, os.geteuid())
    finally:
        os.chmod(s90_dir, 0o700)

    # Site 129: _validate_existing_private_dir_fd post-open fstat catches special bits.
    s129_dir = tmp_path / "site129"
    s129_dir.mkdir(mode=0o700)
    os.chmod(s129_dir, 0o700)
    real_os_open = os.open

    def _open_then_setgid(path_arg, flags, *args, **kwargs):
        fd = real_os_open(path_arg, flags, *args, **kwargs)
        if Path(path_arg) == s129_dir:
            os.fchmod(fd, 0o2700)
        return fd

    try:
        with monkeypatch.context() as mp_s129:
            mp_s129.setattr(worker_identity.os, "open", _open_then_setgid)
            with pytest.raises(worker_identity.PrivateDirError) as s129_err:
                worker_identity._validate_existing_private_dir_fd(s129_dir, os.geteuid())
        assert "mode 2700, expected 0700" in str(s129_err.value)
        assert "refusing to chmod it" in str(s129_err.value)
    finally:
        os.chmod(s129_dir, 0o700)

    # Site 253: ensure_private_dir final lstat check catches special bits.
    s253_dir = tmp_path / "site253"
    s253_dir.mkdir(mode=0o700)
    os.chmod(s253_dir, 0o2700)
    try:
        with monkeypatch.context() as mp_s253:
            mp_s253.setattr(worker_identity, "_validate_existing_private_dir_fd", lambda *_a, **_kw: None)
            with pytest.raises(
                worker_identity.PrivateDirError, match="private directory mode was not established"
            ):
                worker_identity.ensure_private_dir(s253_dir, strict_existing=True)
    finally:
        os.chmod(s253_dir, 0o700)

    # Site 637: write_identity_record temp fstat check catches special bits on 0600 temp.
    s637_dir = tmp_path / "site637"
    s637_dir.mkdir(mode=0o700)
    os.chmod(s637_dir, 0o700)
    real_fstat = os.fstat

    def _fstat_with_setgid_on_reg(fd_arg: int):
        st = real_fstat(fd_arg)
        if stat.S_ISREG(st.st_mode):
            return SimpleNamespace(st_mode=st.st_mode | 0o2000, st_uid=st.st_uid)
        return st

    with monkeypatch.context() as mp_s637:
        mp_s637.setattr(worker_identity.os, "fstat", _fstat_with_setgid_on_reg)
        with pytest.raises(
            worker_identity.PrivateDirError, match="could not establish identity temp mode 0600"
        ):
            worker_identity.write_identity_record(
                s637_dir / "temp-check.sock", root, strict_parent=True
            )
    assert list(s637_dir.iterdir()) == []

    # R105-SEC-L3 / R106-TEST-B4 (B21): ensure_private_dir rejects NUL / lone UTF-16 surrogates
    # before any directory creation and wraps ValueError as sanitized PrivateDirError;
    # write_identity_record scrubs lone surrogates.
    for bad_priv_dir in (
        Path(f"{tmp_path}/r105-sur-\ud800"),
        Path(f"{tmp_path}/r105-sur-\udcff"),
        Path(f"{tmp_path}/r105-nul-\x00"),
    ):
        with pytest.raises(
            worker_identity.PrivateDirError,
            match="NUL or lone UTF-16 surrogate characters",
        ) as priv_sur_err:
            worker_identity.ensure_private_dir(bad_priv_dir)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(priv_sur_err.value))
        if "\x00" not in str(bad_priv_dir):
            assert "\ufffd" in str(priv_sur_err.value)
            assert not bad_priv_dir.exists()

    # Pre-abspath raw surrogate guard (:190) catches raw surrogates that abspath("..") would fold away.
    with pytest.raises(
        worker_identity.PrivateDirError,
        match="NUL or lone UTF-16 surrogate characters",
    ) as raw_fold_err:
        worker_identity.ensure_private_dir(Path(f"{s637_dir}/r106-fold-\udcff/.."))
    assert "\ufffd" in str(raw_fold_err.value)
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(raw_fold_err.value))

    # R106-COD-M2 + R106-TEST-B4 (B23):
    # (a) Relative path inside a real surrogateescape CWD fails BEFORE mkdir (zero dir leak).
    r106_cwd_sur_bytes = os.fsencode(tmp_path) + b"/cwd-\xff"
    r106_cwd_sur: Path | None = None
    try:
        os.mkdir(r106_cwd_sur_bytes)
        r106_cwd_sur = Path(os.fsdecode(r106_cwd_sur_bytes))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    if r106_cwd_sur is not None:
        r106_prev_cwd = os.getcwd()
        try:
            os.chdir(r106_cwd_sur)
            with pytest.raises(
                worker_identity.PrivateDirError,
                match="NUL or lone UTF-16 surrogate characters",
            ) as rel_sur_err:
                worker_identity.ensure_private_dir(Path("rel-priv"))
            assert "\ufffd" in str(rel_sur_err.value)
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(rel_sur_err.value))
            assert not (r106_cwd_sur / "rel-priv").exists()

            # R107-SEC-L2: ensure_adapter_socket_parent rejects surrogateescape CWD on
            # relative adapter_state_root alone, relative socket_path alone, and both relative
            # BEFORE any directory creation (zero dir leak).
            with pytest.raises(
                worker_identity.PrivateDirError,
                match="lone UTF-16 surrogate characters",
            ) as asp_rel_root_err:
                worker_identity.ensure_adapter_socket_parent(
                    s637_dir / "pact-harness" / "dsh-1-1.sock",
                    Path("rel-state"),
                )
            assert "\ufffd" in str(asp_rel_root_err.value)
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(asp_rel_root_err.value))

            with pytest.raises(
                worker_identity.PrivateDirError,
                match="lone UTF-16 surrogate characters",
            ) as asp_rel_sock_err:
                worker_identity.ensure_adapter_socket_parent(
                    Path("rel-state/pact-harness/dsh-1-1.sock"),
                    s637_dir,
                )
            assert "\ufffd" in str(asp_rel_sock_err.value)
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(asp_rel_sock_err.value))

            with pytest.raises(
                worker_identity.PrivateDirError,
                match="lone UTF-16 surrogate characters",
            ) as asp_rel_both_err:
                worker_identity.ensure_adapter_socket_parent(
                    Path("rel-state/pact-harness/dsh-1-1.sock"),
                    Path("rel-state"),
                )
            assert "\ufffd" in str(asp_rel_both_err.value)
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(asp_rel_both_err.value))
            assert not (r106_cwd_sur / "rel-state").exists()
        finally:
            os.chdir(r106_prev_cwd)

        # (b) B23: clean ASCII symlink ancestor -> real-\xff (simulated root-owned platform
        # alias via st_uid=0 only on the alias link) passes :190/:195 and runs real
        # os.path.realpath to trigger :296-300 resolved_final lone-surrogate rejection.
        r106_real_sur_bytes = os.fsencode(tmp_path) + b"/real-\xff"
        os.mkdir(r106_real_sur_bytes)
        r106_priv_inside_bytes = r106_real_sur_bytes + b"/priv"
        os.mkdir(r106_priv_inside_bytes, 0o700)
        os.chmod(r106_priv_inside_bytes, 0o700)
        r106_alias_link = tmp_path / "r106-platform-alias"
        os.symlink(r106_real_sur_bytes, os.fsencode(r106_alias_link))
        r106_real_lstat = worker_identity.os.lstat

        def _root_alias_lstat(p: object, *args: object, **kwargs: object) -> object:
            st = r106_real_lstat(p, *args, **kwargs)
            if os.fspath(p) == str(r106_alias_link):
                return os.stat_result(
                    (
                        st.st_mode,
                        st.st_ino,
                        st.st_dev,
                        st.st_nlink,
                        0,
                        st.st_gid,
                        st.st_size,
                        st.st_atime,
                        st.st_mtime,
                        st.st_ctime,
                    )
                )
            return st

        with monkeypatch.context() as mp_alias:
            mp_alias.setattr(worker_identity.os, "lstat", _root_alias_lstat)
            with pytest.raises(
                worker_identity.PrivateDirError,
                match="resolved path must not contain lone UTF-16 surrogate characters",
            ) as alias_sur_err:
                worker_identity.ensure_private_dir(
                    r106_alias_link / "priv", strict_existing=True
                )
            assert "\ufffd" in str(alias_sur_err.value)
            assert not any(
                0xD800 <= ord(ch) <= 0xDFFF for ch in str(alias_sur_err.value)
            )

    with monkeypatch.context() as mp_abspath:
        mp_abspath.setattr(
            worker_identity.os.path,
            "abspath",
            lambda _p: (_ for _ in ()).throw(OSError("getcwd failed")),
        )
        with pytest.raises(worker_identity.PrivateDirError, match="getcwd failed"):
            worker_identity.ensure_private_dir(Path("rel-fail"))

    # R106-TEST-S5 (B26): _validate_private_dir_fd wraps ValueError on lone-surrogate path.
    with pytest.raises(worker_identity.PrivateDirError) as vfd_sur_err:
        worker_identity._validate_private_dir_fd(Path("/tmp/bad\ud800"), os.getuid())
    assert "\ufffd" in str(vfd_sur_err.value)
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(vfd_sur_err.value))

    # R106-TEST-S5 (B25): write_identity_record wraps ValueError from os.open on temp file.
    r106_real_open = worker_identity.os.open

    def _fail_tmp_open(path_arg: object, *args: object, **kwargs: object) -> int:
        if ".tmp" in os.fspath(path_arg):
            raise ValueError("embedded null")
        return r106_real_open(path_arg, *args, **kwargs)

    with monkeypatch.context() as mp_tmp_open:
        mp_tmp_open.setattr(worker_identity.os, "open", _fail_tmp_open)
        with pytest.raises(
            worker_identity.PrivateDirError,
            match="cannot create identity temp: embedded null",
        ):
            worker_identity.write_identity_record(
                s637_dir / "tmp-val-err.sock", root, strict_parent=True
            )

    with monkeypatch.context() as mp_val:
        mp_val.setattr(
            worker_identity.os,
            "lstat",
            lambda _p: (_ for _ in ()).throw(ValueError("bad \ud800 path")),
        )
        with pytest.raises(worker_identity.PrivateDirError) as lstat_val_err:
            worker_identity.ensure_private_dir(s637_dir)
        assert "\ud800" not in str(lstat_val_err.value)
        assert "\ufffd" in str(lstat_val_err.value)

    # R107-SEC-L2: ensure_adapter_socket_parent pre-abspath NUL / lone-surrogate guards
    # (including ..-folding paths), wrapped os.path.abspath (OSError, ValueError), and
    # _canonical_adapter_root os.lstat ValueError wrapping.
    for bad_asp_sock, bad_asp_root in (
        (Path(f"{s637_dir}/pact-harness/bad\udcff/../dsh-1-1.sock"), s637_dir),
        (Path(f"{s637_dir}/pact-harness/bad\x00/../dsh-1-1.sock"), s637_dir),
        (s637_dir / "pact-harness" / "dsh-1-1.sock", Path(f"{s637_dir}/bad\udcff/..")),
        (s637_dir / "pact-harness" / "dsh-1-1.sock", Path(f"{s637_dir}/bad\x00/..")),
    ):
        with pytest.raises(
            worker_identity.PrivateDirError,
            match="NUL or lone UTF-16 surrogate characters",
        ) as asp_raw_err:
            worker_identity.ensure_adapter_socket_parent(bad_asp_sock, bad_asp_root)
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(asp_raw_err.value))
        if "\x00" not in str(bad_asp_sock) and "\x00" not in str(bad_asp_root):
            assert "\ufffd" in str(asp_raw_err.value)

    # R108-SEC-L2: ensure_adapter_socket_parent rejects raw "." and ".." path segments
    # in BOTH socket_path and adapter_state_root BEFORE os.path.abspath() runs.
    r108_dot_root = tmp_path / "r108-dot-root"
    r108_dot_root.mkdir(mode=0o700)
    for bad_dot_sock, bad_dot_root in (
        (f"{r108_dot_root}/./pact-harness/dsh-1-1.sock", r108_dot_root),
        (f"{r108_dot_root}/pact-harness/./dsh-1-1.sock", r108_dot_root),
        (f"{r108_dot_root}/sub/../pact-harness/dsh-1-1.sock", r108_dot_root),
        (f"{r108_dot_root}/pact-harness/sub/../dsh-1-1.sock", r108_dot_root),
        (r108_dot_root / "pact-harness" / "dsh-1-1.sock", f"{r108_dot_root}/."),
        (r108_dot_root / "pact-harness" / "dsh-1-1.sock", f"{r108_dot_root}/sub/.."),
        (Path("./pact-harness/dsh-1-1.sock"), Path(".")),
        (Path("../pact-harness/dsh-1-1.sock"), Path("..")),
    ):
        with pytest.raises(
            worker_identity.PrivateDirError,
            match=r"relative '\.' or '\.\.' segments",
        ):
            worker_identity.ensure_adapter_socket_parent(bad_dot_sock, bad_dot_root)
    assert list(r108_dot_root.iterdir()) == []

    # R109-COD-S3 / R109-SEC-L2:
    # (a) Windows os.sep ("\\") normalization rejects raw "." / ".." segments.
    for fake_altsep in ("/", None):
        with monkeypatch.context() as mp_win_sep:
            mp_win_sep.setattr(worker_identity.os, "sep", "\\")
            mp_win_sep.setattr(worker_identity.os, "altsep", fake_altsep)
            with pytest.raises(
                worker_identity.PrivateDirError,
                match=r"relative '\.' or '\.\.' segments",
            ):
                worker_identity.ensure_adapter_socket_parent(
                    r"C:\state\sub\..\pact-harness\dsh-1-1.sock",
                    r"C:\state",
                )
            with pytest.raises(
                worker_identity.PrivateDirError,
                match=r"relative '\.' or '\.\.' segments",
            ):
                worker_identity.ensure_private_dir(r"C:\state\sub\..\priv")

    # (b) ensure_private_dir and write_identity_record reject raw "." / ".." segments before abspath.
    for bad_priv_dot in (
        f"{r108_dot_root}/./priv",
        f"{r108_dot_root}/sub/../priv",
        "./",
        "./priv",
        Path(".."),
    ):
        with pytest.raises(
            worker_identity.PrivateDirError,
            match=r"relative '\.' or '\.\.' segments",
        ):
            worker_identity.ensure_private_dir(bad_priv_dot)
    assert list(r108_dot_root.iterdir()) == []

    for bad_rec_sock in (
        f"{s637_dir}/./worker.sock",
        f"{s637_dir}/sub/../worker.sock",
    ):
        with pytest.raises(
            worker_identity.PrivateDirError,
            match=r"relative '\.' or '\.\.' segments",
        ):
            worker_identity.write_identity_record(bad_rec_sock, root, strict_parent=True)

    # C26-WI-05: ensure_private_dir(Path(".")) in a 0o700 CWD returns CWD's canonical realpath.
    cwd_0700 = tmp_path / "c26-wi-05-cwd"
    cwd_0700.mkdir(mode=0o700)
    os.chmod(cwd_0700, 0o700)
    with monkeypatch.context() as mp_dot_cwd:
        mp_dot_cwd.chdir(cwd_0700)
        assert worker_identity.ensure_private_dir(Path(".")) == cwd_0700.resolve(strict=True)

    # C26-WI-06a / C26-WI-06b / C26-WI-06c: write_identity_record rejects non-pathlike, bytes/empty,
    # and NUL/lone-surrogate socket_path upfront BEFORE ensure_private_dir/pruning/open and writes nothing.
    with pytest.raises(worker_identity.PrivateDirError, match="not representable"):
        worker_identity.write_identity_record(123, root, strict_parent=True)  # type: ignore[arg-type]
    for bad_empty_or_bytes in (b"/tmp/worker.sock", ""):
        with pytest.raises(worker_identity.PrivateDirError, match="non-empty text"):
            worker_identity.write_identity_record(
                bad_empty_or_bytes, root, strict_parent=True  # type: ignore[arg-type]
            )
    c26_guard_dir = tmp_path / "c26-wi-06c-dir"
    c26_guard_dir.mkdir(mode=0o700)
    os.chmod(c26_guard_dir, 0o700)
    c26_side_effects: list[str] = []
    with monkeypatch.context() as mp_wi_06c:
        mp_wi_06c.setattr(
            worker_identity,
            "ensure_private_dir",
            lambda *_a, **_kw: c26_side_effects.append("ensure_private_dir"),
        )
        mp_wi_06c.setattr(
            worker_identity,
            "_prune_dead_identity_records",
            lambda *_a, **_kw: c26_side_effects.append("prune"),
        )
        for bad_upfront_sock in (
            c26_guard_dir / "bad\ud800.sock",
            c26_guard_dir / "bad\x00.sock",
        ):
            with pytest.raises(
                worker_identity.PrivateDirError,
                match="NUL or lone UTF-16 surrogate",
            ):
                worker_identity.write_identity_record(
                    bad_upfront_sock, root, strict_parent=True
                )
    assert c26_side_effects == [], c26_side_effects
    assert list(c26_guard_dir.iterdir()) == []

    # (c) write_identity_record anchors temp creation, dead-record pruning (C26-WI-07c), and
    #     os.replace() under the canonical parent returned by ensure_private_dir while preserving
    #     identity_record_path(socket_path) spelling.
    r109_phys_parent = tmp_path / "r109-phys-parent"
    r109_phys_parent.mkdir(mode=0o700)
    os.chmod(r109_phys_parent, 0o700)
    r109_alias_root = tmp_path / "r109-alias-root"
    r109_alias_root.symlink_to(r109_phys_parent, target_is_directory=True)
    r109_alias_sock = r109_alias_root / "canon-anchor.sock"
    r109_opened_paths: list[Path] = []
    r109_replaced_pairs: list[tuple[Path, Path]] = []
    r109_pruned_paths: list[Path] = []
    r109_real_open = worker_identity.os.open
    r109_real_replace = worker_identity.os.replace
    r109_real_prune = worker_identity._prune_dead_identity_records

    def _spy_r109_open(path_arg: object, *args: object, **kwargs: object) -> int:
        p = Path(os.fspath(path_arg))
        if ".tmp-" in p.name:
            r109_opened_paths.append(p)
        return r109_real_open(path_arg, *args, **kwargs)

    def _spy_r109_replace(src_arg: object, dst_arg: object) -> None:
        r109_replaced_pairs.append((Path(os.fspath(src_arg)), Path(os.fspath(dst_arg))))
        r109_real_replace(src_arg, dst_arg)

    def _spy_r109_prune(sock_arg: Path) -> None:
        r109_pruned_paths.append(sock_arg)
        r109_real_prune(sock_arg)

    with monkeypatch.context() as mp_canon_write:
        mp_canon_write.setattr(
            worker_identity,
            "ensure_private_dir",
            lambda _p, **_kw: r109_phys_parent.resolve(),
        )
        mp_canon_write.setattr(worker_identity.os, "open", _spy_r109_open)
        mp_canon_write.setattr(worker_identity.os, "replace", _spy_r109_replace)
        mp_canon_write.setattr(
            worker_identity, "_prune_dead_identity_records", _spy_r109_prune
        )
        written_rec = worker_identity.write_identity_record(
            r109_alias_sock, root, strict_parent=True
        )
    assert written_rec == worker_identity.identity_record_path(r109_alias_sock)
    assert r109_pruned_paths == [r109_phys_parent.resolve() / "canon-anchor.sock"]
    assert len(r109_opened_paths) == 1
    assert r109_opened_paths[0].parent == r109_phys_parent.resolve()
    assert len(r109_replaced_pairs) == 1
    assert r109_replaced_pairs[0][0].parent == r109_phys_parent.resolve()
    assert r109_replaced_pairs[0][1] == r109_phys_parent.resolve() / "canon-anchor.sock.identity.json"
    assert json.loads(written_rec.read_text(encoding="utf-8"))["socket"] == str(r109_alias_sock)

    for abspath_exc in (OSError("getcwd failed"), ValueError("bad \ud800 abspath")):
        with monkeypatch.context() as mp_asp_abs:
            mp_asp_abs.setattr(
                worker_identity.os.path,
                "abspath",
                lambda _p, _e=abspath_exc: (_ for _ in ()).throw(_e),
            )
            with pytest.raises(worker_identity.PrivateDirError) as asp_abs_err:
                worker_identity.ensure_adapter_socket_parent(
                    Path("rel/pact-harness/dsh-1-1.sock"), Path("rel")
                )
            assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in str(asp_abs_err.value))
            if isinstance(abspath_exc, OSError):
                assert "getcwd failed" in str(asp_abs_err.value)
            else:
                assert "\ufffd" in str(asp_abs_err.value)

    with monkeypatch.context() as mp_canon_val:
        mp_canon_val.setattr(
            worker_identity.os,
            "lstat",
            lambda _p: (_ for _ in ()).throw(ValueError("embedded null \ud800")),
        )
        with pytest.raises(
            worker_identity.PrivateDirError,
            match="state-root ancestor cannot be inspected: embedded null",
        ) as canon_val_err:
            worker_identity._canonical_adapter_root(s637_dir)
        assert "\ud800" not in str(canon_val_err.value)
        assert "\ufffd" in str(canon_val_err.value)

    sur_rec_path = worker_identity.write_identity_record(
        s637_dir / "sur-identity.sock",
        root,
        identity={
            "plugin_root": "/tmp/plugin-\ud800",
            "digest": "dig-\udcff",
            "pin": {"k-\ud800": "v-\udcff"},
        },
        strict_parent=True,
    )
    sur_rec_raw = sur_rec_path.read_text(encoding="utf-8")
    assert "\\ud800" not in sur_rec_raw and "\\udcff" not in sur_rec_raw
    sur_rec_doc = json.loads(sur_rec_raw)
    assert sur_rec_doc["plugin_root"] == "/tmp/plugin-\ufffd"
    assert sur_rec_doc["digest"] == "dig-\ufffd"
    assert sur_rec_doc["pin"] == {"k-\ufffd": "v-\ufffd"}


def test_worker_records_ignores_a_fifo_identity_record(tmp_path: Path) -> None:
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    directory = state / "pact-harness"
    directory.mkdir(parents=True)
    os.mkfifo(directory / "fifo.sock.identity.json")
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from pact_harness.runtime import worker_identity\n"
        "state = Path(sys.argv[1]); tree = Path(sys.argv[2])\n"
        "print(len(worker_identity.worker_records(state)), len(worker_identity.stale_worker_findings(state, tree)))\n"
    )
    process = subprocess.run(
        [sys.executable, "-c", script, str(state), str(root)],
        env=_child_env(),
        capture_output=True,
        timeout=15,
    )
    assert process.returncode == 0, process.stderr[-500:]
    assert process.stdout.strip() == b"0 0"


def test_stale_findings_for_socket_guards_overflow_pid_reuse_and_detects_live_owner(
    tmp_path: Path,
) -> None:
    """R4-C3: stale_findings_for_socket guards MAX_PID overflow, filters recycled PIDs, and detects real owners."""
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    ext_dir = tmp_path / "external-sock"
    ext_dir.mkdir()
    ext_sock = ext_dir / "custom-worker.sock"
    rec_path = worker_identity.identity_record_path(ext_sock)

    # 1) Out-of-range PID (2**40) must NOT raise OverflowError, and unrelated live PIDs must return [].
    for ignored_pid in (2**40, os.getpid(), 1):
        rec_path.write_text(
            json.dumps(
                {
                    "pid": ignored_pid,
                    "socket": str(ext_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                    "plugin_root": str(root),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        assert worker_identity.stale_findings_for_socket(ext_sock, root, state_root=state) == []

    # 2) Live subprocess whose command line contains str(ext_sock) IS reported as stale.
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(ext_sock)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        rec_path.write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "socket": str(ext_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                    "plugin_root": str(root),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        findings = worker_identity.stale_findings_for_socket(ext_sock, root, state_root=state)
        assert len(findings) == 1
        assert findings[0].startswith(f"stale_worker: pid {proc.pid} ({ext_sock}):")

        # 3) Socket inside <state_root>/pact-harness is skipped when state_root is passed (deduped).
        default_dir = state / worker_identity.WORKER_DIR
        default_dir.mkdir(parents=True)
        default_sock = default_dir / "ag-dup.sock"
        default_rec = worker_identity.identity_record_path(default_sock)
        default_rec.write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "socket": str(default_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                    "plugin_root": str(root),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        assert worker_identity.stale_findings_for_socket(default_sock, root, state_root=state) == []
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_r17_n1_stale_findings_for_socket_detects_non_sock_under_worker_dir_and_dedupes_sock(
    tmp_path: Path,
) -> None:
    """R17-N1: non-.sock warmSocket under <state_root>/pact-harness is inspected while .sock is deduplicated."""
    import subprocess
    import sys

    root = tree(tmp_path)
    state = tmp_path / "state"
    worker_dir = state / worker_identity.WORKER_DIR
    worker_dir.mkdir(parents=True)

    non_sock = worker_dir / "ag-warm"
    dot_sock = worker_dir / "ag-abc.sock"
    non_sock_rec = worker_identity.identity_record_path(non_sock)
    dot_sock_rec = worker_identity.identity_record_path(dot_sock)

    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(non_sock), str(dot_sock)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for sock_path, rec_path in ((non_sock, non_sock_rec), (dot_sock, dot_sock_rec)):
            rec_path.write_text(
                json.dumps(
                    {
                        "pid": proc.pid,
                        "socket": str(sock_path),
                        "digest": "0" * 64,
                        "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                        "plugin_root": str(root),
                    }
                )
                + "\n",
                encoding="utf-8",
            )

        # worker_records / stale_worker_findings scans ONLY *.sock.identity.json (sees ag-abc.sock, not ag-warm).
        dir_findings = worker_identity.stale_worker_findings(state, root)
        assert len(dir_findings) == 1
        assert str(dot_sock) in dir_findings[0]
        assert str(non_sock) not in dir_findings[0]

        # stale_findings_for_socket detects non-.sock ag-warm under pact-harness/...
        custom_findings = worker_identity.stale_findings_for_socket(
            non_sock, root, state_root=state
        )
        assert len(custom_findings) == 1
        assert custom_findings[0].startswith(f"stale_worker: pid {proc.pid} ({non_sock}):")

        # ...while still deduplicating *.sock under pact-harness/ so ag-abc.sock is never emitted twice.
        assert worker_identity.stale_findings_for_socket(dot_sock, root, state_root=state) == []

        # C25-WI-07: embedded-NUL state_root must be caught (ValueError) in the dedupe check
        # rather than escaping, falling through to inspect dot_sock cleanly.
        nul_state_findings = worker_identity.stale_findings_for_socket(
            dot_sock, root, state_root=Path(f"{tmp_path}/bad\x00state")
        )
        assert len(nul_state_findings) == 1
        assert nul_state_findings[0].startswith(f"stale_worker: pid {proc.pid} ({dot_sock}):")
    finally:
        proc.kill()
        proc.wait(timeout=10)

    # R67-S1 / R109-COD-B1: Cyclic symlink plugin_root (direct and missing/../loop) raises
    # TreeUnstableError (never raw RuntimeError or silent Py3.14 bypass) across all 5 entrypoints.
    loop_root = tmp_path / "r67-loop"
    loop_root.mkdir()
    loop_a = loop_root / "a"
    loop_b = loop_root / "b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    cyclic_plugin = loop_a / "plugin"
    missing_dotdot_cyclic = loop_root / "missing" / ".." / "a"
    (loop_root / "okdir").mkdir()
    sym_bypass_cyclic = loop_root / "sym_bypass"
    sym_bypass_cyclic.symlink_to("missing/../a/../okdir")
    with pytest.raises((OSError, RuntimeError)):
        cyclic_plugin.resolve(strict=True)
    for bad_plugin_root in (
        cyclic_plugin,
        loop_a,
        missing_dotdot_cyclic,
        missing_dotdot_cyclic / "plugin",
        missing_dotdot_cyclic / "..",
        sym_bypass_cyclic,
    ):
        for fn in (
            worker_identity.tree_stamp,
            worker_identity.digest_of,
            worker_identity.tree_digest,
            worker_identity.pin_identity,
            worker_identity.identity_payload,
        ):
            with pytest.raises(worker_identity.TreeUnstableError):
                fn(bad_plugin_root)
    assert (
        worker_identity.stale_findings_for_socket(
            cyclic_plugin / "dsh-1-1.sock", root, state_root=loop_a
        )
        == []
    )
    assert (
        worker_identity.stale_findings_for_socket(
            missing_dotdot_cyclic / "dsh-1-1.sock", root, state_root=missing_dotdot_cyclic
        )
        == []
    )
