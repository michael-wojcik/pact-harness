"""A24/A28 acceptance tests: corrected AF-01 probe fork and host-boundary proofs.

Real executions use fresh scratch roots. Mutated fixtures exist only in memory
or under pytest tmp_path; frozen analysis bytes, live profiles and the shared
evidence root are never written by these tests.
"""
from __future__ import annotations

import copy
import hashlib
import os
from pathlib import Path
import shutil
import stat
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.parity_evidence import archive, boundaries, frozen_fixture, probe_fork, receipts

_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))
import parity_boundary_support
from parity_boundary_support import (
    REAL_HOST_PREREQUISITE_ERROR_PREFIX,
    _assert_a23_absence_contract,
    _json,
    _missing_prerequisites,
    _require_prerequisites,
    _seed_a23_links,
)

_MOCK_REAL_HOST_PREREQUISITES = (
    ("installed-host ASAR", "/mock/installed-host.asar"),
    ("installed-host dsh executable", "/mock/dsh"),
    ("runtime node executable", "/mock/node"),
    ("runtime pinned Python executable", "/mock/python"),
    ("read-only frozen analysis worktree", "/mock/frozen-analysis"),
)


def _require_prerequisites_runtime_error(required) -> RuntimeError:
    try:
        _require_prerequisites(required)
    except RuntimeError as exc:
        return exc
    except BaseException as exc:
        pytest.fail(f"expected RuntimeError, got {type(exc).__name__}: {exc}")
    pytest.fail("missing prerequisites must raise RuntimeError")


def test_missing_real_host_prerequisites_raise_runtime_error_never_skip(monkeypatch):
    monkeypatch.setattr(parity_boundary_support, "_path_exists", lambda path: False)
    missing = [name for name, _path in _MOCK_REAL_HOST_PREREQUISITES]
    assert len(missing) == 5
    assert _missing_prerequisites(_MOCK_REAL_HOST_PREREQUISITES) == missing
    error = _require_prerequisites_runtime_error(_MOCK_REAL_HOST_PREREQUISITES)
    assert str(error) == REAL_HOST_PREREQUISITE_ERROR_PREFIX + ", ".join(missing)


def test_each_real_host_prerequisite_is_checked_and_reported_individually(monkeypatch):
    for name, absent_path in _MOCK_REAL_HOST_PREREQUISITES:
        monkeypatch.setattr(
            parity_boundary_support,
            "_path_exists",
            lambda candidate, absent_path=absent_path: candidate != absent_path,
        )
        assert _missing_prerequisites(_MOCK_REAL_HOST_PREREQUISITES) == [name]
        error = _require_prerequisites_runtime_error(_MOCK_REAL_HOST_PREREQUISITES)
        assert str(error) == REAL_HOST_PREREQUISITE_ERROR_PREFIX + name
    monkeypatch.setattr(parity_boundary_support, "_path_exists", lambda path: True)
    assert _missing_prerequisites(_MOCK_REAL_HOST_PREREQUISITES) == []
    _require_prerequisites(_MOCK_REAL_HOST_PREREQUISITES)


def test_seed_a23_links_rejects_invalid_mode_and_bad_real_root(tmp_path):
    target = tmp_path / "evidence"
    with pytest.raises(ValueError, match="invalid provenance mode"):
        _seed_a23_links(target, mode="bogus")
    with pytest.raises(ValueError, match="frozen_root is required"):
        _seed_a23_links(target, mode="real_read_only_worktree")
    with pytest.raises(ValueError, match="frozen_root must be an existing directory"):
        _seed_a23_links(
            target,
            mode="real_read_only_worktree",
            frozen_root=tmp_path / "missing-frozen-root",
        )
    not_a_directory = tmp_path / "frozen-root-file"
    not_a_directory.write_text("not a directory\n", encoding="utf-8")
    with pytest.raises(ValueError, match="frozen_root must be an existing directory"):
        _seed_a23_links(
            target,
            mode="real_read_only_worktree",
            frozen_root=not_a_directory,
        )


# ---------------------------------------------------------------- A24 unit controls
def test_forge_frozen_inputs_immutable_and_lineage_bug_retained():
    parsed = probe_fork.verify_frozen_inputs()
    assert set(parsed) == {"l1_core.py", "scenarios_a.py", "probe_l1.py"}
    fixture = probe_fork.FIXTURE_ARCHIVE_PATH
    assert fixture == ROOT / probe_fork.FIXTURE_ARCHIVE_REL
    raw_archive = fixture.read_bytes()
    assert len(raw_archive) == probe_fork.FIXTURE_ARCHIVE_BYTES == 1550908
    assert hashlib.sha256(raw_archive).hexdigest() == probe_fork.FIXTURE_ARCHIVE_SHA256
    for name, data in parsed.items():
        assert hashlib.sha256(data).hexdigest() == probe_fork.FROZEN_HASHES[name]
    assert fixture.read_bytes() == raw_archive, "fixture must be immutable across verification"
    text = parsed["scenarios_a.py"].decode("utf-8")
    # The immutable original still dereferences forge independently of isinstance.
    assert "record_ok = (" in text and "isinstance(forge, dict)" in text
    assert "or str((forge.get(\"session\") or {}).get(\"cwd\", \"\")).startswith(str(ROOT))" in text
    assert "forge-service-absent" in text
    assert probe_fork.FORK_VERSION == "af-01-probe-fork-v2"
    assert "a.host_evidence(" not in probe_fork.ORIGINAL_DRIVER and "No host_evidence() or live install is run." in probe_fork.ORIGINAL_DRIVER
    assert '\"forge\": None' in probe_fork.ORIGINAL_DRIVER
    assert "liveHostTimingMeasured" in probe_fork.ORIGINAL_DRIVER and "liveHostTimingMeasured" in probe_fork.CORRECTED_DRIVER
    original_driver = probe_fork.ORIGINAL_DRIVER
    binding = "a.PINNED_PYTHON = sys.executable"
    probe_call = "a.probe_g58(ev)"
    assert original_driver.count(binding) == 1 and original_driver.count(probe_call) == 1
    assert original_driver.index(binding) < original_driver.index(probe_call)
    assert '"frozenModuleInterpreter": sys.executable' in original_driver
    assert binding not in probe_fork.CORRECTED_DRIVER
    assert "forgeAbsent" in probe_fork.CORRECTED_DRIVER and "normalized_forge_state" in probe_fork.CORRECTED_DRIVER
    assert probe_fork.ORIGINAL_RECEIPT_ID == "EV-AF01-ORIGINAL"
    assert probe_fork.RETRY_RECEIPT_ID == "EV-AF01-RETRY"


def test_forge_controlled_baseline_is_deterministic_without_ambient_host(monkeypatch):
    members, fixture = probe_fork.load_fixture()

    def forbidden_host_invocation(*args, **kwargs):
        raise AssertionError("controlled fixture baseline must not invoke an installed host")

    monkeypatch.setattr(probe_fork.subprocess, "run", forbidden_host_invocation)
    first = probe_fork._l1_baseline(members, fixture)
    second = probe_fork._l1_baseline(members, fixture)
    assert first == second
    assert first["hostVersion"] == probe_fork.FIXTURE_HOST_VERSION == "not-observed-controlled-fixture"
    assert first["head"] == probe_fork.FIXTURE_BASELINE_HEAD
    assert first["frameworkVersion"] == "0.11.1" and first["pactVersion"] == "4.9.5"
    assert first["worktree"].startswith("committed-fixture://")


def test_forge_interpreter_and_restricted_path_use_existing_runtime_dirs_only(tmp_path, monkeypatch):
    selected = tmp_path / "existing-python"
    selected.write_bytes(b"presence-only policy fixture; present but invalid must not fall back")
    monkeypatch.setattr(probe_fork, "PINNED_PYTHON", str(selected))
    assert probe_fork._controlled_python() == (str(selected), "pinned-existing-path")
    # A present pinned path is authoritative: if it is broken, fail rather than
    # silently substituting another interpreter.
    with pytest.raises(OSError):
        probe_fork._observe_interpreter(str(selected), "pinned-existing-path", dict(os.environ))
    monkeypatch.setattr(probe_fork, "PINNED_PYTHON", str(tmp_path / "absent-python"))
    expected = (str(Path(sys.executable).resolve()), "current-sys-executable-fallback")
    assert probe_fork._controlled_python() == expected
    # A controlled PATH contains only directories that exist, including the
    # active runtime and discoverable current-PATH directories; ambient
    # nonexistent macOS-only entries never masquerade as installed tools.
    search = probe_fork._runtime_search_path(os.pathsep.join([
        str(tmp_path / "missing-bin"), str(Path(sys.executable).resolve().parent), "/usr/bin", "/definitely/absent/bin",
    ]))
    entries = search.split(os.pathsep)
    assert entries and all(entry and os.path.isabs(entry) and os.path.isdir(entry) for entry in entries)
    assert str(Path(sys.executable).resolve().parent) in entries and "/usr/bin" in entries
    assert len(entries) == len(set(entries))
    assert str(tmp_path / "missing-bin") not in entries and "/definitely/absent/bin" not in entries


def test_forge_missing_pinned_runtime_falls_back_and_records_actual_driver(tmp_path, monkeypatch):
    monkeypatch.setattr(probe_fork, "PINNED_PYTHON", str(tmp_path / "absent-pinned-python"))
    members, fixture = probe_fork.load_fixture()
    frozen = {name: members[(probe_fork.FROZEN_SCRIPTS_REL / name).as_posix()] for name in probe_fork.FROZEN_HASHES}
    result = probe_fork._run_driver("corrected", tmp_path, frozen, members, fixture)
    report = result["report"]
    executable = str(Path(sys.executable).resolve())
    assert result["command"]["exitCode"] == 0 and report.get("ok") is True
    assert result["command"]["argv"][0] == executable
    assert report["driverRuntime"]["path"] == executable
    assert report["driverRuntime"]["version"].startswith("Python ")
    assert report["driverRuntime"]["selection"] == "current-sys-executable-fallback"
    assert report["fixtureHostVersionObserved"] is False


def test_forge_original_driver_missing_pinned_runtime_binds_frozen_module_and_records_match(tmp_path, monkeypatch):
    executable = str(Path(sys.executable).resolve())
    monkeypatch.setattr(probe_fork, "PINNED_PYTHON", str(tmp_path / "absent-pinned-python"))
    # Complete the required evidence environment with scratch values so the
    # full run stays in-process and both drivers observe the monkeypatched
    # missing-pinned-path selection instead of being re-brokered in a child.
    hermetic_fallbacks = {
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "DSH_HOME": str(tmp_path / "dsh-home"),
        "PACT_HOME": str(tmp_path / "pact-home"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-config"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "XDG_STATE_HOME": str(tmp_path / "xdg-state"),
        "XDG_CACHE_HOME": str(tmp_path / "xdg-cache"),
        "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
        "LANG": "C.UTF-8",
        "PATH": os.environ.get("PATH") or "/usr/bin:/bin",
        "PYTHONPATH": f"{ROOT / 'python/src'}{os.pathsep}{ROOT}",
        "PACT_PLUGIN_ROOT": str(ROOT / "vendor/pact-plugin/pact-plugin"),
    }
    for key, fallback in hermetic_fallbacks.items():
        if not os.environ.get(key):
            monkeypatch.setenv(key, fallback)
    fixture_bytes_before = probe_fork.FIXTURE_ARCHIVE_PATH.read_bytes()
    root = tmp_path / "evidence"
    result = probe_fork.run_probe_fork(root)
    original = _json(root / "receipts/EV-AF01-ORIGINAL.json")
    retry = _json(root / "receipts/EV-AF01-RETRY.json")
    raw_original = _json(root / "raw/EV-AF01-ORIGINAL/report.json")
    raw_retry = _json(root / "raw/EV-AF01-RETRY/report.json")
    command = raw_original["driverCommand"]
    assert command["exitCode"] == 4 and command["exitCode"] != 5
    assert command["argv"][0] == executable
    assert raw_original["driverRuntime"]["path"] == executable
    assert raw_original["driverRuntime"]["selection"] == "current-sys-executable-fallback"
    assert raw_original["frozenModuleInterpreter"] == executable
    error = raw_original["observed_error"]
    assert error["type"] == "AttributeError"
    assert "'NoneType' object has no attribute 'get'" in error["message"]
    assert "line 313, in probe_g58" in error["traceback"] and "scenarios_a.py" in error["traceback"]
    snapshot_files = raw_original["snapshot"]["treeFiles"]
    for name in probe_fork.FROZEN_HASHES:
        assert snapshot_files[name] == probe_fork.FROZEN_HASHES[name]
    assert raw_original["snapshot"]["fixtureSha256"] == probe_fork.FIXTURE_ARCHIVE_SHA256
    assert original["comparison"]["result"] == "match"
    assert original["comparison"]["predicateResults"] and all(original["comparison"]["predicateResults"].values())
    assert original["comparison"]["predicateResults"]["frozenModuleInterpreterMatchesDriverRuntime"] is True
    assert original["observed"]["frozenModuleInterpreter"] == executable
    assert original["observed"]["frozenHashUnchanged"] is True
    assert original["observed"]["controlledEvidence"]["driverRuntime"]["selection"] == "current-sys-executable-fallback"
    assert "sys.executable" in original["expected"]["frozenRuntimeBinding"]
    assert any(
        "PINNED_PYTHON to sys.executable" in item
        and "hardcoded development-interpreter prerequisite" in item
        and "frozen scenarios_a.py bytes and the constant on disk are unchanged" in item
        for item in original["limitations"]
    )
    assert retry["comparison"]["result"] == "match"
    assert raw_retry["driverRuntime"]["selection"] == "current-sys-executable-fallback"
    assert "frozenModuleInterpreter" not in raw_retry
    assert probe_fork.FIXTURE_ARCHIVE_PATH.read_bytes() == fixture_bytes_before
    assert hashlib.sha256(fixture_bytes_before).hexdigest() == probe_fork.FIXTURE_ARCHIVE_SHA256
    for name, data in probe_fork.verify_frozen_inputs().items():
        assert hashlib.sha256(data).hexdigest() == probe_fork.FROZEN_HASHES[name]
    assert result["original"]["comparison"]["result"] == "match" and result["retry"]["comparison"]["result"] == "match"


def test_forge_changed_frozen_script_fails_closed(tmp_path, monkeypatch):
    import io
    import tarfile
    members, _info = probe_fork.load_fixture()
    assert len(members) == 211
    assert probe_fork.verify_frozen_inputs()
    missing = tmp_path / "absent.tar.gz"
    with pytest.raises(RuntimeError, match="fixture archive missing"):
        probe_fork.load_fixture(missing)
    corrupt = tmp_path / "corrupt.tar.gz"
    corrupt.write_bytes(probe_fork.FIXTURE_ARCHIVE_PATH.read_bytes() + b"x")
    with pytest.raises(RuntimeError, match="fixture mismatch"):
        probe_fork.load_fixture(corrupt)
    # Build an archive that passes the outer archive pin but carries mutated frozen bytes.
    changed = dict(members)
    script = (probe_fork.FROZEN_SCRIPTS_REL / "scenarios_a.py").as_posix()
    changed[script] += b"\n# mutation must not run\n"
    mutated = tmp_path / "mutated-members.tar.gz"
    with open(mutated, "wb") as raw:
        with tarfile.open(fileobj=raw, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
            for name in sorted(changed):
                payload = changed[name]
                item = tarfile.TarInfo(name)
                item.size = len(payload); item.mtime = 0; item.uid = 0; item.gid = 0; item.mode = 0o644
                tf.addfile(item, io.BytesIO(payload))
    mutated_bytes = mutated.read_bytes()
    monkeypatch.setattr(probe_fork, "FIXTURE_ARCHIVE_SHA256", hashlib.sha256(mutated_bytes).hexdigest())
    monkeypatch.setattr(probe_fork, "FIXTURE_ARCHIVE_BYTES", len(mutated_bytes))
    with pytest.raises(RuntimeError, match="frozen input hash mismatch for scenarios_a.py"):
        probe_fork.load_fixture(mutated)
    # A missing frozen member is also rejected, never defaulted.
    changed = dict(members); del changed[script]
    pruned = tmp_path / "pruned-members.tar.gz"
    with open(pruned, "wb") as raw:
        with tarfile.open(fileobj=raw, mode="w:gz", format=tarfile.PAX_FORMAT) as tf:
            for name in sorted(changed):
                payload = changed[name]
                item = tarfile.TarInfo(name)
                item.size = len(payload); item.mtime = 0; item.uid = 0; item.gid = 0; item.mode = 0o644
                tf.addfile(item, io.BytesIO(payload))
    pruned_bytes = pruned.read_bytes()
    monkeypatch.setattr(probe_fork, "FIXTURE_ARCHIVE_SHA256", hashlib.sha256(pruned_bytes).hexdigest())
    # Keep the pinned count: a pruned archive is rejected before any member is trusted.
    monkeypatch.setattr(probe_fork, "FIXTURE_ARCHIVE_BYTES", len(pruned_bytes))
    with pytest.raises(RuntimeError, match="member count mismatch"):
        probe_fork.load_fixture(pruned)


def test_forge_none_is_explicit_absent_typed_never_exception(tmp_path):
    root = tmp_path / "scratch"
    cwd = root / "project"
    cwd.mkdir(parents=True)
    activation = {"sessionId": "session-absence"}
    ctx = {"cwd": str(cwd)}
    readiness = {"status": "timeout", "timedOut": True, "reason": "forge-readiness-record-not-observed-within-bound"}
    state = probe_fork.normalized_forge_state(None, readiness=readiness, activation=activation, ctx=ctx, root=root)
    assert state["forgeAbsent"] is True
    assert state["observedAt"] == "explicit-forge-None-branch"
    assert state["typedState"] == {"status": "not_applicable", "reason": "forge-service-absent", "source": "explicit-absent-observation"}
    assert state["record"] is None and state["recordOk"] is False
    # Invalid non-None records are typed errors/false predicates, not exceptions.
    for bogus in (True, 7, "record", ["x"], {"schemaVersion": 1, "status": "ready", "session": "bad"}):
        assert probe_fork.corrected_record_ok(bogus, activation=activation, ctx=ctx, root=root) is False
    invalid = probe_fork.normalized_forge_state([], readiness=readiness, activation=activation, ctx=ctx, root=root)
    assert invalid["forgeAbsent"] is False and invalid["observedAt"] == "invalid-record"
    assert invalid["typedState"] == {"status": "error", "reason": "forge-record-not-object"} and invalid["recordOk"] is False


def _record(session: str, cwd: Path, *, status: str, detail, reason=None) -> dict:
    return {"schemaVersion": 1, "kind": "forge-readiness", "source": "dsh-bridge", "checkedAt": "2026-12-17T00:00:00Z",
            "service": {"mounted": False, "pluginVersion": None}, "repository": None, "repositorySource": None,
            "session": {"id": session, "cwd": str(cwd)}, "status": status, "message": None, "detail": detail, "reason": reason}


def test_forge_ready_record_observed_within_bound_and_absence_validated(tmp_path):
    root = tmp_path / "scratch"
    cwd = root / "project"
    cwd.mkdir(parents=True)
    activation = {"sessionId": "session-ready"}
    ctx = {"cwd": str(cwd)}
    ready = _record("session-ready", cwd, status="ready", detail=None, reason="forge-service-ready")
    seen = []
    readiness = probe_fork.await_forge_readiness(lambda: (seen.append(1), ready)[1], timeout_s=0.25, poll_interval=0.05)
    assert readiness["status"] == "ready" and readiness["timedOut"] is False
    assert readiness["reason"] == "forge-service-ready" and readiness["attempts"] == 1 and seen == [1]
    state = probe_fork.normalized_forge_state(ready, readiness=readiness, activation=activation, ctx=ctx, root=root)
    assert state["forgeAbsent"] is False and state["typedState"]["status"] == "ready" and state["readinessStatus"] == "ready"
    assert state["observedAt"] == "forge-readiness-record" and state["record"] is ready
    # The recordOk predicate itself validates the absent observation shape only.
    assert state["recordOk"] is False
    absent = _record("session-ready", cwd, status="not-applicable", detail="forge-service-absent")
    assert probe_fork.corrected_record_ok(absent, activation=activation, ctx=ctx, root=root) is True
    wrong_cwd = _record("session-ready", tmp_path / "outside", status="not-applicable", detail="forge-service-absent")
    assert probe_fork.corrected_record_ok(wrong_cwd, activation=activation, ctx=ctx, root=root) is False
    wrong_session = _record("other-session", cwd, status="not-applicable", detail="forge-service-absent")
    assert probe_fork.corrected_record_ok(wrong_session, activation=activation, ctx=ctx, root=root) is False
    absent_state = probe_fork.normalized_forge_state(absent, readiness={"status": "not_applicable"}, activation=activation, ctx=ctx, root=root)
    assert absent_state["forgeAbsent"] is False and absent_state["recordOk"] is True
    assert absent_state["typedState"] == {"status": "not_applicable", "reason": "forge-service-absent"}
    # Persisted runtime records use provider/kebab vocabulary; projection is total and fail-closed.
    cases = [
        ({"status": "ready"}, "ready", "ready"),
        ({"status": "not-applicable", "detail": "no-provider-for-remote"}, "not_applicable", "no-provider-for-remote"),
        ({"status": "unknown", "detail": "probe-timeout"}, "timeout", "probe-timeout"),
        ({"status": "unknown", "detail": "probe-error"}, "unavailable", "probe-error"),
        ({"status": "unauthenticated"}, "unavailable", "unauthenticated"),
        ({"status": "unavailable", "detail": "provider-down"}, "unavailable", "provider-down"),
        ({"status": "new-runtime-state"}, "error", "new-runtime-state"),
        ({}, "error", "unclassified"),
    ]
    for raw_record, typed_status, typed_reason in cases:
        projected = probe_fork.normalized_forge_state(raw_record, readiness={"status": typed_status}, activation=activation, ctx=ctx, root=root)
        assert projected["typedState"] == {"status": typed_status, "reason": typed_reason}
        assert projected["readinessStatus"] == typed_status
        observed = probe_fork.await_forge_readiness(lambda r=raw_record: r, timeout_s=0.1, poll_interval=0.01)
        assert observed["status"] == typed_status and observed["reason"] == typed_reason and observed["timedOut"] is False
    # A ready record is still never mistaken for the validated absent record.
    assert probe_fork.corrected_record_ok(ready, activation=activation, ctx=ctx, root=root) is False

def test_forge_bounded_wait_ready_late_and_hang_timeout_typed():
    class Clock:
        def __init__(self):
            self.now = 0.0
            self.slept = []
        def monotonic(self):
            return self.now
        def sleep(self, seconds):
            self.slept.append(seconds)
            self.now += seconds
    clock = Clock()
    ready = {"status": "ready", "reason": "late-ready"}
    polls = iter([None, None, ready])
    seen = probe_fork.await_forge_readiness(lambda: next(polls), timeout_s=0.25, poll_interval=0.05, monotonic=clock.monotonic, sleep=clock.sleep)
    assert seen["status"] == "ready" and seen["timedOut"] is False and seen["attempts"] == 3
    assert seen["elapsedMs"] == 100 and clock.now == pytest.approx(0.10)
    hang_clock = Clock()
    hung = probe_fork.await_forge_readiness(lambda: None, timeout_s=0.25, poll_interval=0.05, monotonic=hang_clock.monotonic, sleep=hang_clock.sleep)
    assert hung["status"] == "timeout" and hung["timedOut"] is True and hung["record"] is None
    assert hung["reason"] == "forge-readiness-record-not-observed-within-bound"
    assert hung["attempts"] == 6 and hung["elapsedMs"] <= 250 and sum(hang_clock.slept) == pytest.approx(0.25)
    error = probe_fork.await_forge_readiness(lambda: (_ for _ in ()).throw(OSError("disk unavailable")), timeout_s=0.25, poll_interval=0.05)
    assert error["status"] == "error" and error["timedOut"] is False and error["reason"] == "readiness-read-failed" and "disk unavailable" in error["message"]
    with pytest.raises(ValueError):
        probe_fork.await_forge_readiness(lambda: None, timeout_s=-1)
    with pytest.raises(ValueError):
        probe_fork.await_forge_readiness(lambda: None, poll_interval=0)


@pytest.fixture(scope="module")
def fork_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("boundary-proof-af01") / "evidence"
    result = probe_fork.run_probe_fork(root)
    return root, result


def test_forge_real_run_original_attributeerror_then_corrected_absent_with_lineage(fork_run):
    root, result = fork_run
    original = _json(root / "receipts/EV-AF01-ORIGINAL.json")
    retry = _json(root / "receipts/EV-AF01-RETRY.json")
    assert receipts.validate_receipt(original, root) == []
    assert receipts.validate_receipt(retry, root) == []
    assert original["receiptId"] == "EV-AF01-ORIGINAL" and retry["receiptId"] == "EV-AF01-RETRY"
    assert original["comparison"]["result"] == "match" and retry["comparison"]["result"] == "match"
    assert original["supersedes"] is None and retry["supersedes"] == "EV-AF01-ORIGINAL"
    # Controlled fixture receipts never borrow an ambient installed-host identity.
    for controlled_receipt in (original, retry):
        assert controlled_receipt["baseline"]["head"] == probe_fork.FIXTURE_BASELINE_HEAD
        assert controlled_receipt["baseline"]["hostVersion"] == probe_fork.FIXTURE_HOST_VERSION
        assert controlled_receipt["baseline"]["hostVersion"] == "not-observed-controlled-fixture"
        assert controlled_receipt["inputs"]["controlledEvidence"]["liveHostTimingMeasured"] is False
        assert controlled_receipt["inputs"]["controlledEvidence"]["hostVersion"]["value"] == "not-observed-controlled-fixture"
        assert "no installed host or dsh executable" in controlled_receipt["inputs"]["controlledEvidence"]["hostVersion"]["observation"]
        runtime = controlled_receipt["inputs"]["controlledEvidence"]["driverRuntime"]
        driver_command = controlled_receipt["commands"][0]
        assert runtime["path"] == driver_command["argv"][0]
        assert runtime["version"].startswith("Python ") and runtime["versionObservationExitCode"] == 0
        assert runtime["selection"] in ("pinned-existing-path", "current-sys-executable-fallback")
    assert original["baseline"]["worktree"].startswith("committed-fixture://")
    assert "AF-01" in original["rows"] and "ROADMAP-G58-forge-readiness" in original["rows"]
    err = original["observed"]["observed_error"]
    assert err["type"] == "AttributeError" and "'NoneType' object has no attribute 'get'" in err["message"]
    assert "probe_g58" in err["traceback"] and "scenarios_a.py" in err["traceback"]
    assert "line 313, in probe_g58" in err["traceback"]
    assert original["observed"]["forgePresent"] is False and original["observed"]["activationPresent"] is True
    original_observed = original["observed"]
    assert original_observed["forgeInputWasNone"] is True and original_observed["liveHostTimingMeasured"] is False
    assert original_observed["controlledEvidence"]["controlledEvidence"] is True
    assert "no live DSH host invocation" in original_observed["controlledEvidence"]["input"]
    assert original_observed["controlledEvidence"]["fixture"]["archiveSha256"] == probe_fork.FIXTURE_ARCHIVE_SHA256
    assert original_observed["lineage"] == {"role": "original", "predecessor": None, "successorReceiptId": "EV-AF01-RETRY"}
    assert original_observed["environment"]["cwd"] == os.getcwd()
    raw_original = _json(root / "raw/EV-AF01-ORIGINAL/report.json")
    assert raw_original["driverRuntime"]["path"] == raw_original["driverCommand"]["argv"][0]
    assert raw_original["driverRuntime"]["version"].startswith("Python ")
    assert raw_original["frozenModuleInterpreter"] == raw_original["driverRuntime"]["path"]
    assert original_observed["frozenModuleInterpreter"] == raw_original["frozenModuleInterpreter"]
    assert "sys.executable" in original["expected"]["frozenRuntimeBinding"]
    assert any("PINNED_PYTHON to sys.executable" in item and "on disk are unchanged" in item for item in original["limitations"])
    assert raw_original["fixtureHostVersionObserved"] is False
    assert raw_original["observed_error"]["type"] == "AttributeError"
    assert raw_original["forgeInputWasNone"] is True and raw_original["forgePathExists"] is False
    assert raw_original["activationSource"] == "controlled-explicit-absent-input"
    assert raw_original["controlledSessionId"] == "af01-controlled-explicit-absent-session"
    assert raw_original["liveHostTimingMeasured"] is False and raw_original["driver"] == "original"
    assert "snapshot" in raw_original
    fixed = retry["observed"]
    assert fixed["observed_error"] is None and fixed["forge_absent"] is True
    assert fixed["recordOk"] is False and fixed["forgePresent"] is False and "forge" not in fixed
    assert fixed["corrected_record_ok_none"] is False and fixed["no_unhandled_rejection"] is True
    assert fixed["mode"] == "corrected-fork" and fixed["liveHostTimingMeasured"] is False
    assert fixed["controlledInput"]["forge"] == "explicit Python None"
    assert fixed["controlledInput"]["forgePathExists"] is False
    assert fixed["controlledEvidence"]["liveHostTimingMeasured"] is False
    disclosure = fixed["controlledEvidence"]["input"].lower()
    assert "no live" in disclosure and "no measurement" in disclosure
    assert any("controlled" in item.lower() and "does not claim live" in item.lower() for item in retry["limitations"])
    assert fixed["typed_state"]["status"] == "not_applicable" and fixed["typed_state"]["reason"] == "forge-service-absent"
    assert fixed["typed_state"]["source"] == "explicit-absent-observation"
    assert fixed["readiness"]["status"] == "timeout" and fixed["readiness"]["timedOut"] is True
    assert fixed["readiness"]["reason"] == "forge-readiness-record-not-observed-within-bound"
    assert fixed["readiness"]["timeoutMs"] == 1000 and fixed["readinessTimeoutSeconds"] == 1.0
    assert fixed["readiness"]["attempts"] >= 2 and fixed["readiness"]["elapsedMs"] >= 1000
    lineage = fixed["lineage"]
    assert lineage["forkVersion"] == probe_fork.FORK_VERSION
    assert lineage["predecessorReceiptId"] == "EV-AF01-ORIGINAL" and lineage["successorReceiptId"] == "EV-AF01-RETRY"
    assert lineage["predecessorReceiptSha256"] == archive.sha256_file(root / "receipts/EV-AF01-ORIGINAL.json")
    assert lineage["originalErrorType"] == "AttributeError" and lineage["correctedExplicitAbsent"] is True
    assert lineage["frozenScenariosSha256"] == probe_fork.FROZEN_HASHES["scenarios_a.py"]
    assert lineage["fixtureArchiveSha256"] == probe_fork.FIXTURE_ARCHIVE_SHA256 and lineage["controlledEvidence"] is True
    raw_retry = _json(root / "raw/EV-AF01-RETRY/report.json")
    assert raw_retry["driverRuntime"]["path"] == raw_retry["driverCommand"]["argv"][0]
    assert raw_retry["driverRuntime"]["version"].startswith("Python ")
    assert raw_retry["fixtureHostVersionObserved"] is False
    assert fixed["observed_error"] is None and "observed_error" not in raw_retry["observed"]
    assert raw_retry["observed"]["forge_absent"] is True and "forge" not in raw_retry["observed"]
    assert raw_retry["observed"]["typed_state"]["status"] == "not_applicable"
    assert raw_retry["driver"] == "corrected" and raw_retry["liveHostTimingMeasured"] is False
    assert raw_retry["controlledEvidence"] is True and raw_retry["ok"] is True
    assert "unhandled" not in (raw_retry.get("driverStderr") or "").lower()
    archives = fixed["toolArchives"]
    for key in ("probe_fork.py", "frozen/l1_core.py", "frozen/scenarios_a.py", "frozen/probe_l1.py", "driver_original.py", "driver_corrected.py"):
        entry = archives[key]
        path = root / entry["archivePath"]
        assert path.is_file() and archive.sha256_file(path) == entry["sha256"]
        assert entry["mode"] == "0444" and path.stat().st_size == entry["bytes"]
        assert stat.S_IMODE(path.stat().st_mode) == 0o444
    assert archives["frozen/scenarios_a.py"]["sha256"] == probe_fork.FROZEN_HASHES["scenarios_a.py"]
    assert archives["frozen/l1_core.py"]["sha256"] == probe_fork.FROZEN_HASHES["l1_core.py"]
    assert archives["frozen/probe_l1.py"]["sha256"] == probe_fork.FROZEN_HASHES["probe_l1.py"]
    assert probe_fork.verify_frozen_inputs()
    lineage_raw = _json(root / "raw/EV-AF01-RETRY/lineage.json")
    assert lineage_raw["predecessorReceiptSha256"] == lineage["predecessorReceiptSha256"]
    assert lineage_raw["predecessorReceiptId"] == "EV-AF01-ORIGINAL" and lineage_raw["successorReceiptId"] == "EV-AF01-RETRY"
    assert original["inputs"]["controlledEvidence"]["liveHostTimingMeasured"] is False
    assert original["comparison"]["predicateResults"] and all(original["comparison"]["predicateResults"].values())
    assert retry["comparison"]["predicateResults"] and all(retry["comparison"]["predicateResults"].values())
    assert result["original"]["receiptId"] == "EV-AF01-ORIGINAL" and result["retry"]["receiptId"] == "EV-AF01-RETRY"
    assert archive.verify_archive(root)["archive_verify"] is True


def test_official_boundary_provenance_refuses_before_any_host_or_archive_work(tmp_path, monkeypatch):
    cases = (
        ("verified_fixture_extraction", None, False, "real_read_only_worktree"),
        ("real_read_only_worktree", False, True, "clean, genuinely assessed real frozen worktree"),
        ("real_read_only_worktree", True, False, "clean, genuinely assessed real frozen worktree"),
    )
    monkeypatch.setattr(probe_fork, "ensure_hermetic_evidence_env", lambda *args, **kwargs: None)

    def forbidden_prerequisite(*args, **kwargs):
        raise AssertionError("provenance refusal must precede baseline/probe/archive work")

    monkeypatch.setattr(boundaries, "_boundary_baseline", forbidden_prerequisite)
    monkeypatch.setattr(boundaries.subprocess, "run", forbidden_prerequisite)
    for index, (mode, unchanged, assessed, pattern) in enumerate(cases):
        root = tmp_path / ("early-refusal-%d" % index)
        root.mkdir()
        provenance = {"frozenEvidenceMode": mode, "frozen_unchanged": unchanged, "gitCleanlinessAssessed": assessed}
        monkeypatch.setattr(boundaries, "validate_ext_evidence", lambda checked, provenance=provenance: provenance)
        with pytest.raises(boundaries.BoundaryContractError, match=pattern):
            boundaries.run_boundaries(root)
        assert list(root.iterdir()) == []


def test_boundary_fixture_provenance_honest_nulls_and_independent_identity(tmp_path):
    root = tmp_path / "fixture-evidence"
    provenance = _seed_a23_links(root, mode="verified_fixture_extraction")
    propagated = _json(root / "provenance/ext-evidence.json")
    assert propagated == provenance
    validated = boundaries.validate_ext_evidence(root)
    _assert_a23_absence_contract(validated, propagated)
    assert propagated["frozenEvidenceMode"] == "verified_fixture_extraction" and validated["frozenEvidenceMode"] == "verified_fixture_extraction"
    assert propagated["frozen_unchanged"] is None and validated["frozen_unchanged"] is None and "frozen_unchanged" in propagated
    assert propagated["frozenCommit"] == frozen_fixture.FROZEN_COMMIT and validated["gitCleanlinessAssessed"] is False
    evidence = propagated["frozenUnchangedEvidence"]
    assert evidence["assessed"] is False and evidence["frozenWorktreeStatusClean"] is None and evidence["frozenHead"] is None
    assert evidence["fixtureArchiveSha256Verified"] is True and evidence["fixtureManifestVerified"] is True and evidence["fixtureExtractionVerified"] is True
    assert propagated["fixtureExtractionVerified"] is True and validated["fixtureExtractionVerified"] is True
    assert validated["fixtureRootIndependentlyMaterialized"] is True and validated["realWorktreeVerification"] is None
    assert validated["declaredProvenanceFrozenEvidenceRoot"] == str(frozen_fixture.materialized_fixture_root() / receipts.OLD_NAMESPACE)
    fixture_validation = validated["fixtureIdentityVerification"]
    assert fixture_validation["verifiedByBoundaryValidator"] is True
    assert fixture_validation["archiveSha256VerifiedFromBytes"] is True
    assert fixture_validation["manifestSha256VerifiedFromBytes"] is True
    assert fixture_validation["fixtureArchiveSha256"] == frozen_fixture.FIXTURE_ARCHIVE_SHA256
    assert fixture_validation["fixtureManifestSha256"] == frozen_fixture.FIXTURE_MANIFEST_SHA256
    assert fixture_validation["manifestVerified"] is True and fixture_validation["archiveMembersVerified"] == 771 and fixture_validation["extractedFilesVerified"] == 771
    assert fixture_validation["gitCleanlinessAssessed"] is False and fixture_validation["frozenCommit"] == frozen_fixture.FROZEN_COMMIT
    assert propagated["fixtureArchivePath"] == frozen_fixture.FIXTURE_ARCHIVE_REPO_PATH and propagated["fixtureManifestPath"] == frozen_fixture.FIXTURE_MANIFEST_REPO_PATH
    assert propagated["fixtureArchiveBytes"] == 2764830 and propagated["fixtureArchiveMemberCount"] == 771 and propagated["fixtureManifestFileCount"] == 771
    assert propagated["fixtureArchiveSha256"] == frozen_fixture.FIXTURE_ARCHIVE_SHA256 and propagated["fixtureManifestSha256"] == frozen_fixture.FIXTURE_MANIFEST_SHA256
    # Fabricated fixture assertions are rejected even though the real committed files exist.
    for key, bad, pattern in (("frozen_unchanged", True, "frozen_unchanged|null"), ("fixtureExtractionVerified", False, "fixtureExtractionVerified"),
                              ("fixtureArchiveSha256", "0" * 64, "fixture"), ("fixtureManifestSha256", "1" * 64, "fixture"),
                              ("fixtureArchiveBytes", 771, "fixture"), ("fixtureArchiveMemberCount", 211, "fixture"),
                              ("fixtureArchivePath", "/tmp/forged.tar.gz", "fixture"), ("fixtureManifestFileCount", 770, "fixture")):
        mutated = copy.deepcopy(propagated); mutated[key] = bad
        with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, mutated)
    for key, bad in (("assessed", True), ("frozenWorktreeStatusClean", True), ("frozenHead", frozen_fixture.FROZEN_COMMIT),
                     ("fixtureArchiveSha256Verified", False), ("fixtureManifestVerified", False), ("fixtureExtractionVerified", False)):
        mutated = copy.deepcopy(propagated); mutated["frozenUnchangedEvidence"][key] = bad
        with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, mutated)
    # A real-mode validation call with a fixture-shaped record is rejected.
    mixed = copy.deepcopy(propagated); mixed["frozenEvidenceMode"] = "real_read_only_worktree"
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, mixed)
    # The validator hashes the actual committed fixture; a byte-mismatched archive
    # or manifest supplied as the fixture repo fails closed before trusting flags.
    fake_repo = tmp_path / "fake-repo"
    for rel in (boundaries.AUDIT_FIXTURE_ARCHIVE_REL, boundaries.AUDIT_FIXTURE_MANIFEST_REL):
        dest = fake_repo / rel; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(ROOT / rel, dest)
    (fake_repo / boundaries.AUDIT_FIXTURE_ARCHIVE_REL).write_bytes((ROOT / boundaries.AUDIT_FIXTURE_ARCHIVE_REL).read_bytes() + b"x")
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, fixture_repo_root=fake_repo)
    fake_repo2 = tmp_path / "fake-repo-manifest"
    for rel in (boundaries.AUDIT_FIXTURE_ARCHIVE_REL, boundaries.AUDIT_FIXTURE_MANIFEST_REL):
        dest = fake_repo2 / rel; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(ROOT / rel, dest)
    manifest = fake_repo2 / boundaries.AUDIT_FIXTURE_MANIFEST_REL
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, fixture_repo_root=fake_repo2)
    # Official emission refuses fixture/legacy mode: only the genuine real mode
    # can back final EV-BOUND evidence in the shared evidence namespace.
    official_root = tmp_path / "official-refuses-fixture"
    _seed_a23_links(official_root, mode="verified_fixture_extraction")
    # Missing forwarded env triggers the CLI hermetic broker, which surfaces the
    # child failure (same fail-closed refusal) as RuntimeError; accept either carrier.
    with pytest.raises((RuntimeError, boundaries.BoundaryContractError), match="real_read_only_worktree"):
        boundaries.run_boundaries(official_root)
