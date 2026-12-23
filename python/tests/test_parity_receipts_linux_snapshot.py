"""Focused Linux process-snapshot regressions for owned-process supervision.

On Linux, ``ps -axo ...`` also lists kernel threads whose PGID is 0.  They
cannot belong to a positive owned process group, so their presence must not
make the whole snapshot unavailable.  These tests exercise both the module and
the embedded archived-runner copy without needing a Linux host or real kernel
threads, while retaining fail-closed checks for invalid identities and signals.
"""
from __future__ import annotations
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.parity_evidence import receipts


LEADER_PID = 2_000_000
MEMBER_PID = 2_000_001
START = "Mon Dec 15 10:00:03 2025"


@pytest.fixture(scope="module")
def runner_namespace(tmp_path_factory):
    namespace = {"__name__": "parity_runner_linux_snapshot_test"}
    scratch = tmp_path_factory.mktemp("runner-linux-snapshot") / "scratch"
    saved = list(sys.argv)
    sys.argv = ["<runner-linux-snapshot-test>", "TEST", "IVR", str(ROOT), str(scratch)]
    try:
        exec(compile(receipts.RUNNER_BYTES, "<archived-runner-linux-snapshot-test>", "exec"), namespace)
    finally:
        sys.argv = saved
    return namespace


def _fake_ps(tmp_path: Path, monkeypatch, output: bytes) -> Path:
    directory = tmp_path / "fake-bin"
    directory.mkdir(parents=True, exist_ok=True)
    fake = directory / "ps"
    source = "#!" + sys.executable + "\nimport sys\nsys.stdout.buffer.write(" + repr(output) + ")\nsys.stdout.buffer.flush()\n"
    fake.write_text(source, encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory) + os.pathsep + os.environ.get("PATH", ""))
    return fake


def _linux_rows() -> list[str]:
    return [
        "      1       0       1 Ss   Mon Dec 15 10:00:01 2025",
        "      2       0       0 S    Mon Dec 15 10:00:01 2025",
        "    311       2       0 S<   Mon Dec 15 10:00:02 2025",
        "%7d       1 %7d Ss   %s" % (LEADER_PID, LEADER_PID, START),
        "%7d %7d %7d S    Mon Dec 15 10:00:04 2025" % (MEMBER_PID, LEADER_PID, LEADER_PID),
    ]


def _api(copy_name: str, namespace: dict):
    if copy_name == "module":
        return receipts._read_process_snapshot, receipts._capture_leader_anchor, receipts._owned_group_snapshot, receipts._stop_owned_process, receipts.ProcessCleanupError
    return namespace["_read_process_snapshot"], namespace["_capture_leader_anchor"], namespace["_owned_group_snapshot"], namespace["_stop_owned_process"], namespace["ProcessCleanupError"]


@pytest.mark.parametrize("copy_name", ["module", "embedded"])
def test_linux_zero_pgid_kernel_rows_do_not_invalidate_snapshot_or_owned_group(tmp_path, monkeypatch, runner_namespace, copy_name):
    _fake_ps(tmp_path, monkeypatch, ("\n".join(_linux_rows()) + "\n").encode("utf-8"))
    read_snapshot, capture_anchor, owned_group_snapshot, _stop, _error = _api(copy_name, runner_namespace)
    rows, error = read_snapshot()
    assert error is None and rows is not None
    by_pid = {row["pid"]: row for row in rows}
    assert by_pid[2]["pgid"] == 0 and by_pid[311]["pgid"] == 0
    assert by_pid[311]["ppid"] == 2 and by_pid[311]["state"] == "S<"
    assert by_pid[LEADER_PID]["pgid"] == LEADER_PID
    leader_handle = SimpleNamespace(pid=LEADER_PID, returncode=None)
    anchor = capture_anchor(leader_handle)
    assert anchor == {"pid": LEADER_PID, "pgid": LEADER_PID, "start": START}
    info = owned_group_snapshot(leader_handle, anchor)
    assert info["leader_exited"] is False
    assert [row["pid"] for row in info["live_members"]] == [MEMBER_PID]


@pytest.mark.parametrize("copy_name", ["module", "embedded"])
def test_zero_pgid_kernel_row_can_never_anchor_or_authorize_owned_signal(tmp_path, monkeypatch, runner_namespace, copy_name):
    output = ("\n".join(_linux_rows()[:3]) + "\n").encode("utf-8")
    _fake_ps(tmp_path, monkeypatch, output)
    _read, capture_anchor, _snapshot, stop_owned_process, error_type = _api(copy_name, runner_namespace)
    kernel_leader = SimpleNamespace(pid=2, returncode=None)
    with pytest.raises(error_type) as caught:
        capture_anchor(kernel_leader)
    assert "not verified as the fresh session/process-group leader" in str(caught.value)
    calls = []
    def forbidden_killpg(pgid, sig):
        calls.append((pgid, int(sig)))
        raise AssertionError("a PGID-zero kernel row must never authorize a numeric signal")
    monkeypatch.setattr(receipts.os, "killpg", forbidden_killpg)
    forged_anchor = {"pid": 2, "pgid": 2, "start": "Mon Dec 15 10:00:01 2025"}
    with pytest.raises(error_type) as caught:
        stop_owned_process(kernel_leader, forged_anchor, grace=0.05, hard_timeout=0.1)
    assert "anchored leader identity mismatch" in str(caught.value)
    assert calls == []


@pytest.mark.parametrize("copy_name", ["module", "embedded"])
@pytest.mark.parametrize("bad_row", [
    "    900       1    -900 S    Mon Dec 15 10:00:03 2025",
    "    900      -1     900 S    Mon Dec 15 10:00:03 2025",
    "      0       0       1 S    Mon Dec 15 10:00:03 2025",
    "    900       1     900 S",
])
def test_negative_or_missing_process_identity_still_fails_closed(tmp_path, monkeypatch, runner_namespace, copy_name, bad_row):
    _fake_ps(tmp_path, monkeypatch, (bad_row + "\n").encode("utf-8"))
    read_snapshot = receipts._read_process_snapshot if copy_name == "module" else runner_namespace["_read_process_snapshot"]
    rows, error = read_snapshot()
    assert rows is None and error is not None
    assert error in {"incomplete process identity in snapshot", "malformed process snapshot row"}


def _fake_real_ps_with_kernel_rows(tmp_path: Path, monkeypatch, kernel_rows: list[str]) -> None:
    real_ps = shutil.which("ps") or "/bin/ps"
    directory = tmp_path / "fake-real-bin"
    directory.mkdir(parents=True, exist_ok=True)
    fake = directory / "ps"
    lines = [
        "#!" + sys.executable,
        "import subprocess, sys",
        "REAL_PS = " + repr(real_ps),
        "KERNEL_ROWS = " + repr(("\n".join(kernel_rows) + "\n").encode("utf-8")),
        "cp = subprocess.run([REAL_PS, *sys.argv[1:]], stdout=subprocess.PIPE, stderr=subprocess.PIPE)",
        "sys.stdout.buffer.write(KERNEL_ROWS + cp.stdout)",
        "sys.stdout.buffer.flush()",
        "sys.stderr.buffer.write(cp.stderr)",
        "sys.stderr.buffer.flush()",
        "sys.exit(cp.returncode)",
    ]
    fake.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(directory) + os.pathsep + os.environ.get("PATH", ""))


@pytest.mark.parametrize("copy_name", ["module", "embedded"])
def test_real_supervisor_cleanup_succeeds_when_ps_output_contains_linux_kernel_rows(tmp_path, monkeypatch, runner_namespace, copy_name):
    kernel_rows = [
        "%7d       0       0 S    Mon Dec 15 10:00:01 2025" % 3_000_001,
        "%7d %7d       0 S<   Mon Dec 15 10:00:02 2025" % (3_000_002, 3_000_001),
    ]
    _fake_real_ps_with_kernel_rows(tmp_path, monkeypatch, kernel_rows)
    argv = [sys.executable, "-c", "import sys; sys.stdout.write('ok\\n'); sys.exit(7)"]
    if copy_name == "module":
        completed = receipts._run_owned_process(argv, cwd=tmp_path, env=dict(os.environ), timeout=5.0, timeout_grace=0.1, hard_timeout=2.0)
    else:
        completed = runner_namespace["_run_owned_process"](argv, cwd=tmp_path, env=dict(os.environ), timeout=5.0, grace=0.1, hard_timeout=2.0)
    assert completed.returncode == 7 and completed.stdout == "ok\n" and completed.stderr == ""