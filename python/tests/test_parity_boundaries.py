"""A24/A28 acceptance tests: corrected AF-01 probe fork and host-boundary proofs.

Real executions use fresh scratch roots. Mutated fixtures exist only in memory
or under pytest tmp_path; frozen analysis bytes, live profiles and the shared
evidence root are never written by these tests.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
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

REAL_FROZEN_ANALYSIS = Path("/Users/mj/Sites/pact-harness/.worktrees/dsh-behavioral-parity-analysis-2026-12-16")
HOOKS = ROOT / "vendor/pact-plugin/pact-plugin/hooks"
REAL_HOST_SKIP_REASON_PREFIX = "real installed-host parity prerequisites unavailable: "


def _missing_real_host_prerequisites() -> list[str]:
    """Name only absent prerequisites; content/hash/execution faults must fail tests."""
    required = (
        ("installed-host ASAR", boundaries.ASAR_PATH),
        ("installed-host dsh executable", Path("/usr/local/bin/dsh")),
        ("runtime node executable", Path(boundaries.NODE)),
        ("runtime pinned Python executable", Path(boundaries.PINNED_PYTHON)),
        ("read-only frozen analysis worktree", REAL_FROZEN_ANALYSIS),
    )
    return [name for name, path in required if not os.path.exists(path)]


def _require_real_host_prerequisites() -> None:
    missing = _missing_real_host_prerequisites()
    if missing:
        pytest.skip(REAL_HOST_SKIP_REASON_PREFIX + ", ".join(missing))


def test_real_host_prerequisite_gate_skips_only_when_paths_are_absent(monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "_missing_real_host_prerequisites", lambda: [])
    _require_real_host_prerequisites()
    monkeypatch.setattr(sys.modules[__name__], "_missing_real_host_prerequisites", lambda: ["runtime node executable"])
    with pytest.raises(pytest.skip.Exception, match=REAL_HOST_SKIP_REASON_PREFIX + "runtime node executable"):
        _require_real_host_prerequisites()


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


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


# ---------------------------------------------------------------- A28 real producer
def _seed_a23_links(target: Path, *, mode: str = "real_read_only_worktree") -> dict:
    """Seed a hermetic root with synthetic L8 link receipts and real provenance.

    The five EV-L8 receipts here are deliberately marked synthetic test fixtures:
    they exercise only the A28 -> A23 provenance linkage. They are never official
    evidence and the shared evidence root is never read or written by the tests.
    Provenance is derived by the real evidence-core builder from the verified
    audit fixture or from the genuine read-only frozen worktree (git inspected).
    """
    if mode not in ("verified_fixture_extraction", "real_read_only_worktree"):
        raise ValueError(mode)
    if mode == "verified_fixture_extraction":
        frozen = frozen_fixture.materialized_fixture_root()
    else:
        frozen = REAL_FROZEN_ANALYSIS
        assert frozen.is_dir(), "read-only frozen analysis worktree must be available for real-mode tests"
    namespace = frozen / receipts.OLD_NAMESPACE / "probes/l8-tasks-handoff-wake"
    recorder = namespace / "scripts/record.mjs"
    archived = archive.archive_script(recorder.read_bytes(), target, source_path="frozen/scripts/record.mjs")
    assert archived["sha256"] == receipts.FINAL_L8_RECORDER_SHA256
    raw = target / "raw/EV-L8-TEST-LINK/marker.json"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_bytes(b"{\"syntheticTestFixture\": true}\n")
    raw_artifacts = [{"path": "raw/EV-L8-TEST-LINK/marker.json", "bytes": raw.stat().st_size,
                      "sha256": archive.sha256_file(raw)}]
    # Synthetic link receipts live only in pytest tmp_path; ensure their declared
    # forwarded key set is the complete 13-key contract even under a hermetic test
    # runner. No official receipt is produced here.
    env_keys = sorted(set(os.environ.keys()) | set(receipts.FORWARDED_ENV_KEYS))
    environment = {"cwd": os.getcwd(), "envWhitelist": env_keys}
    baseline = {"head": "0" * 40, "vendorCommit": "1" * 40, "pactVersion": "test-fixture",
                "hooksManifestSha256": "2" * 64, "frameworkVersion": "test-fixture", "hostVersion": "test-fixture"}
    fresh = []
    for number in range(15, 20):
        rid = f"EV-L8-{number:03d}"
        old_id = f"RCPT-L8-{number:03d}"
        old = _json(namespace / "receipts" / f"{old_id}.json")
        fresh.append(receipts.build_receipt(
            target, receipt_id=rid, lane="L8", rows=list(old["rows"]),
            scope_claims=[{"rowId": row, "aspect": "synthetic test link only",
                           "statement": "Placeholder fixture receipt for boundary provenance-link tests; not execution evidence."} for row in old["rows"]],
            started_at="2026-12-17T00:00:00Z", ended_at="2026-12-17T00:00:00Z", baseline=baseline,
            environment=environment,
            inputs={"syntheticTestFixture": True}, oracle={"fixture": "synthetic-link-only"},
            commands=[{"argv": ["synthetic-fixture-not-executed"], "cwd": os.getcwd(), "exitCode": 0, "durationMs": 0}],
            expected={"syntheticTestFixture": True},
            observed={"environment": {"cwd": os.getcwd(), "envKeys": env_keys}, "syntheticTestFixture": True},
            comparison={"result": "match", "summary": "Synthetic link fixture only; no L8 probe was executed.", "predicateResults": {"fixtureOnly": True}},
            raw_artifacts=copy.deepcopy(raw_artifacts), controls={"negative": [], "positive": []}, state_diff={}, sanitization={},
            script=archived, replay_command="synthetic-test-fixture-not-a-replay",
            limitations=["Synthetic receipt created only to test A28 linkage to A23; it is not fresh L8 evidence."],
            supersedes=old_id))
    provenance = receipts.build_external_evidence_provenance(target, frozen, fresh, input_mode=mode)
    dest = target / "provenance/ext-evidence.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    return provenance


@pytest.fixture(scope="module")
def boundary_run(tmp_path_factory):
    # Real installed-host boundary observations are meaningful only where the
    # pinned host/runtimes/oracle exist.  Absence skips precisely these tests;
    # any present-but-corrupt prerequisite still runs and fails closed.
    _require_real_host_prerequisites()
    root = tmp_path_factory.mktemp("boundary-proof-a28") / "evidence"
    _seed_a23_links(root)
    result = boundaries.run_boundaries(root)
    assert result["pass"] is True
    return root, result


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


def test_boundary_generated_receipts_mirrors_schema_and_honest_limits(boundary_run):
    root, result = boundary_run
    assert result["receiptIds"] == {"f04": "EV-BOUND-F04", "f05": "EV-BOUND-F05", "f07": "EV-BOUND-F07",
                                    "d08": "EV-BOUND-D08", "evidence": "EV-BOUND-EVIDENCE"}
    assert result["externalEvidenceClosure"] == "closed_documented_external_limit"
    assert result["reachability"]["liveLlmTurnSteering"] == "not-observed"
    assert result["reachability"]["livePactPluginContextJobsService"] == "not-observed"
    for slug in ("f04", "f05", "f07", "d08", "evidence"):
        rid = result["receiptIds"][slug]
        path = root / "receipts" / f"{rid}.json"
        receipt = _json(path)
        assert receipts.validate_receipt(receipt, root) == []
        mirror = root / "boundaries" / f"ext-{slug}.json"
        assert mirror.read_bytes() == path.read_bytes(), f"mirror drift for {slug}"
        assert result["receipts"][slug] == rid and result["mirrors"][slug] == f"boundaries/ext-{slug}.json"
        assert receipt["schemaVersion"] == 2 and receipt["lane"] == "BOUNDARIES"
        assert receipt["comparison"]["result"] == "match" and all(receipt["comparison"]["predicateResults"].values())
        assert receipt["rows"] and all(row.startswith("EXT-") for row in receipt["rows"])
        assert receipt["script"]["archivePath"].startswith("archive/scripts/")
        observed = receipt["observed"]
        for key in ("environment", "kind", "sourceHashes", "command", "timestamp", "observation", "discardedInputs", "warningText", "externalLimit"):
            assert key in observed, f"{rid} missing observed.{key}"
        assert os.path.isabs(observed["environment"]["cwd"]) and observed["environment"]["cwd"] == receipt["environment"]["cwd"]
        assert observed["environment"]["envKeys"] == receipt["environment"]["envWhitelist"]
        assert len(receipt["environment"]["envWhitelist"]) >= 13
        assert isinstance(observed["sourceHashes"], dict) and observed["sourceHashes"]
        assert isinstance(observed["command"], (str, list)) and observed["command"]
        assert isinstance(observed["discardedInputs"], list) and observed["discardedInputs"]
        assert isinstance(observed["warningText"], str) and observed["warningText"]
        assert isinstance(observed["externalLimit"], str) and observed["externalLimit"]
        assert observed["timestamp"].endswith("Z")
        assert all((root / a["path"]).is_file() for a in receipt["rawArtifacts"])
        assert receipt["baseline"]["hostVersion"] == "0.3.0-rc.4"
    # Host build pin is the current installed rc.4 artifact; receipts bind it.
    assert boundaries.EXPECTED_ASAR_SHA256 == "900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314"
    assert boundaries.EXPECTED_ASAR_BYTES == 246219346
    f07_observed = _json(root / "receipts/EV-BOUND-F07.json")["observed"]
    f07_obs = f07_observed["observation"]
    repair = ("Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; "
              "do not use Delete File, Move to, Rename, Copy, or multiple files in one patch.")
    # Round-two receipts must label these as controlled synthetic canonical
    # adapter-wire/real-worker controls, never as installed-host invocations.
    assert "NOT a live installed-host tool invocation or file edit" in f07_obs["boundary"]
    assert "controlled synthetic" in f07_obs["boundary"] and "real adapter wire and real pinned Python worker" in f07_obs["boundary"]
    assert f07_obs["controlKind"].startswith("controlled synthetic canonical apply_patch inputs")
    assert f07_obs["liveInstalledHostToolInvocation"] is False and f07_obs["liveFileEdits"] is False
    dto = f07_obs["installedRc4ApplyPatchDto"]
    assert dto["authoritativeInput"] == "input: string (patch grammar)"
    assert dto["optionalNonAddressingEscalation"] == ["sandbox_permissions", "justification"]
    assert "conflicting_native_fields" in dto["additionalOwnKeys"] and "no file_path" in dto["additionalOwnKeys"]
    assert "unsupported_native_payload" in dto["invalidShape"]
    assert "strict host PreToolDecision" in f07_obs["enforcement"]
    assert "legitimate sandbox_permissions and justification" in f07_obs["enforcement"]
    assert f07_obs["limitedRepairGuidance"] == repair
    assert repair in f07_observed["warningText"] and "worktree guard refused it before execution" in f07_observed["warningText"]
    assert '"worktreeGuardMode":"enforce"' in f07_observed["warningText"]
    assert f07_obs["modelVisibleDenialText"] == _json(root / "boundaries/host-contract-report.json")["f07"]["modelVisibleDenialText"]
    adapter_cases = f07_obs["adapterCases"]
    assert len(adapter_cases) == 14
    assert all(c["evaluatedKinds"] == [] and c["normalizedInput"] is None and c["hostDecision"]["kind"] == "deny"
               and "NOT a live installed-host tool invocation or file edit" not in c["name"]
               for c in adapter_cases if c["category"] == "limited-enforced")
    allowed_cases = [c for c in adapter_cases if c["category"] == "allowed-single"]
    assert [c["name"] for c in allowed_cases] == ["single-add", "single-update", "legitimate-escalation"]
    assert allowed_cases[2]["normalizedInput"]["sandbox_permissions"] == "workspace-write"
    assert allowed_cases[2]["normalizedInput"]["justification"] == "write the fix"
    # The receipt carries both the enforced refusals and the separately controlled
    # shadow/off warnings. It must not claim shadow/off enforced anything.
    scope = f07_obs["enforcementScope"]
    assert "shadow" in scope.lower() and "off" in scope.lower() and "separately" in scope.lower()
    assert "not refused" in scope and "not claimed to prevent execution" in scope
    shadow_off = f07_obs["nonEnforcedControls"]
    assert [c["name"] for c in shadow_off] == ["multi-target-shadow", "hostile-dual-key-shadow", "multi-target-off", "hostile-dual-key-off"]
    for case in shadow_off:
        mode = case["guardMode"]
        assert mode in ("shadow", "off") and case["hostDecision"] == {"kind": "allow"} and case["canonical"] == "Edit"
        assert set(case["normalizedInput"]) == ({"input"} if case["variant"] == "multi-target" else {"input", "patch"})
        assert "file_path" not in case["normalizedInput"] and case["normalizedInput"] == case["rawArgsAfter"]
        assert case["evaluatedKinds"] == ["tool.pre"] and case["envelopeDirectiveKinds"] == ["silent"]
        assert case["warnings"][0]["worktreeGuardMode"] == mode and len(case["warningLines"]) == 1
        assert "refused it before execution" not in case["warningLines"][0] and "PACT would have refused" not in case["warningLines"][0]
    assert f07_obs["shadowOffWarningText"] in f07_observed["warningText"]
    assert "separately controlled shadow and off modes" in f07_observed["externalLimit"]
    assert "not refused" in f07_observed["externalLimit"] and "reaches the real worker boundary" in f07_observed["externalLimit"]
    assert "not a live installed-host tool invocation or filesystem edit" in f07_observed["externalLimit"]
    # F04/F05 receipts carry the same truthful boundary labels as the host report.
    f04_observed = _json(root / "receipts/EV-BOUND-F04.json")["observed"]
    assert f04_observed["observation"]["installedJobProducerKinds"] == ["bash", "pwsh", "pty-send", "workflow"]
    assert f04_observed["observation"]["pinnedLeadCountableTypes"] == ["shell"]
    assert "not a live host ctx.jobs observation" in f04_observed["observation"]["boundary"]
    assert f04_observed["observation"]["reachability"]["livePactPluginContextJobsService"] == "not-observed"
    assert f04_observed["observation"]["reachability"]["liveLlmTurnSteering"] == "not-observed"
    f05_receipt = _json(root / "receipts/EV-BOUND-F05.json")
    f05_observed = f05_receipt["observed"]
    assert f05_observed["observation"]["liveInstalledHostInvocation"] is False
    assert "NOT a live installed-host invocation" in f05_observed["observation"]["boundary"]
    assert "PACT_TURN_STOP_GUIDANCE" in f05_observed["warningText"]
    f05_predicates = f05_receipt["comparison"]["predicateResults"]
    assert len(f05_predicates) == 18 and all(f05_predicates.values())
    assert f05_predicates["call5TurnStopGateAttributionExact"] is True
    assert f05_predicates["call5StructuredWarningGateAndShadowExact"] is True
    f05_controls = f05_observed["observation"]["controls"]
    assert len(f05_controls) == 14 and all(f05_controls.values())
    raw_call5 = f05_observed["observation"]["realWorkerCall5"]
    raw_turn_stop = [d for d in raw_call5["directives"] if d.get("kind") == "turn_stop"]
    assert len(raw_turn_stop) == 1 and raw_turn_stop[0]["gate"] == "acceptance_stall_launcher"
    warning_prefix = "pact-dsh: turn_stop_requested "
    warning_lines = [line for line in raw_call5["newWarnings"] if line.startswith(warning_prefix)]
    assert len(warning_lines) == 1
    raw_warning = json.loads(warning_lines[0][len(warning_prefix):])
    assert raw_warning["gate"] == raw_turn_stop[0]["gate"] == "acceptance_stall_launcher"
    assert raw_warning["shadowed"] is False
    ext = _json(root / "receipts/EV-BOUND-EVIDENCE.json")["observed"]
    assert ext["externalLimit"].startswith("closed_documented_external_limit:")
    assert "not" in ext["warningText"].lower() and "fabricat" in ext["warningText"].lower()
    assert archive.verify_archive(root)["archive_verify"] is True


def test_boundary_installed_host_contracts_and_worker_controls_validated(boundary_run):
    root, result = boundary_run
    report = _json(root / "boundaries/host-contract-report.json")
    validated = boundaries.validate_host_report(report, ROOT)
    assert validated["tokenScan"]["counts"] == {token: 0 for token in boundaries.CLAUDE_CODE_HOOK_TOKENS}
    assert validated["tokenScan"]["scannedFiles"] > 1000 and validated["tokenScan"]["scannedBytes"] > 1000000
    for checks in validated["checks"].values():
        assert checks and all(value is True for value in checks.values())
    installed = validated["installed"]
    assert installed["contracts"]["preToolDecisionKinds"] == ["allow", "deny", "cancel", "ask"]
    assert installed["contracts"]["preToolDecision"]["text"].startswith("export type PreToolDecision =")
    success = installed["contracts"]["toolExecutionSuccess"]["text"]
    failure = installed["contracts"]["toolExecutionFailure"]["text"]
    assert "readonly concludesTurn?: true" in success and "readonly isError: false" in success
    assert "readonly concludesTurn?: never" in failure and "readonly isError: true" in failure
    assert "concludeTurn(): void" in installed["contracts"]["toolRunContext"]["text"]
    denial = installed["pipeline"]["denial"]["text"]
    assert "isError: true" in denial and "Error: ${denialReason}" in denial and "concludesTurn" not in denial
    assert "concludesTurn: true as const" in installed["pipeline"]["success"]["text"]
    assert "concludesTurn" not in installed["pipeline"]["materializeFailure"]["text"]
    assert installed["agent"]["turnStoppingPayloadFields"] == ["agent", "turn", "signal"]
    assert "background_tasks" not in installed["agent"]["turnStopping"]["text"]
    assert "concludesTurn" in installed["agent"]["turnStoppingDoc"]["text"]
    assert installed["jobs"]["jobStatus"]["text"] == "export type JobStatus = 'running' | 'stopping' | 'completed' | 'killed' | 'failed'"
    assert "The producer-supplied one-line label." in installed["jobs"]["jobView"]["text"]
    assert "List caller-owned and unowned jobs in registration order." in installed["jobs"]["listContract"]["text"]
    assert "abstract list(caller?: SessionId): JobView[]" in installed["jobs"]["listContract"]["text"]
    assert installed["subagent"]["installedCamelCaseOptional"] == "lastAssistantMessage"
    assert "@mode emit" in installed["subagent"]["subagentEndSignature"]["text"]
    assert "readonly lastAssistantMessage?: readonly ContentBlock[]" in installed["subagent"]["subagentRunEndInfo"]["text"]
    # Pinned single-path hooks and SubagentStop input literals come from hashed disk bytes.
    pinned_dir = ROOT / "vendor/pact-plugin/pact-plugin/hooks"
    pinned = boundaries.extract_pinned_contracts(pinned_dir, report["pinned"])
    assert pinned["trackFiles"]["contract"].startswith("extract_file_path returns one file_path string")
    assert "return tool_input.get(\"file_path\", \"\")" in pinned["trackFiles"]["extract"]["text"]
    assert "def track_file(file_path: str, tool_name: str):" in pinned["trackFiles"]["singlePathFunction"]["text"]
    assert "track_file(file_path, tool_name)" in pinned["trackFiles"]["mainCall"]["text"]
    assert "input_data.get(\"tool_input\", {}).get(\"file_path\", \"\")" in pinned["fileTracker"]["read"]["text"]
    assert "track_edit(" in pinned["fileTracker"]["call"]["text"] and "file_path" in pinned["fileTracker"]["call"]["text"]
    assert pinned["validateHandoff"]["summary"]["text"].find("SubagentStop hook") >= 0
    assert "last_assistant_message" in pinned["validateHandoff"]["documentedInputs"]["text"]
    assert "input_data.get(\"last_assistant_message\", \"\")" in pinned["validateHandoff"]["transcriptRead"]["text"]
    assert "input_data.get(\"stop_hook_active\")" in pinned["validateHandoff"]["stopHookActiveRead"]["text"]
    assert "{\"decision\": \"block\"" in pinned["validateHandoff"]["decisionBlock"]["text"]
    assert "\"continue\": False" in pinned["acceptanceStall"]["deny"]["text"] and "\"stopReason\": reason" in pinned["acceptanceStall"]["deny"]["text"]
    # Real worker F05: strict host keys at call 5 only; visible stop guidance.
    f05 = report["f05"]
    assert f05["pass"] is True and f05["realWorkerProcess"] is True and len(f05["calls"]) == 5
    # Direct ctx.emit of a synthetic uppercase Write fixture is a controlled
    # adapter-wire/real-worker event, NOT an installed-host tool invocation.
    assert f05["liveInstalledHostInvocation"] is False and f05["controlledSyntheticToolName"] == "Write"
    assert "controlled synthetic canonical tools/pre-execute" in f05["boundary"] and "NOT a live installed-host invocation" in f05["boundary"]
    assert "direct ctx.emit" in f05["controlKind"] and "real pinned-hook worker" in f05["controlKind"]
    assert len(f05["checks"]) == 14
    assert f05["checks"]["call5TurnStopGateAttributionExact"] is True
    assert f05["checks"]["call5StructuredWarningGateAndShadowExact"] is True
    disclosure = f05["controlDisclosure"]
    assert "does not invoke the installed DSH tool pipeline" in disclosure and "does not write a file" in disclosure
    assert "does not claim an installed-host invocation or live host turn termination" in disclosure
    for call in f05["calls"][:4]:
        assert sorted(call["decision"]) == ["kind", "reason"]
        assert all(d.get("kind") != "turn_stop" for d in call["envelope"]["directives"])
    last = f05["calls"][4]
    assert sorted(last["decision"]) == ["kind", "reason"] and last["decision"]["kind"] == "deny"
    assert "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher):" in last["decision"]["reason"]
    assert "Stop now instead of retrying or calling more tools." in last["decision"]["reason"]
    assert last["envelope"]["v"] == 2
    assert any(d == {"kind": "turn_stop", "continue": False, "stop_reason": f05["calls"][4]["envelope"]["directives"][2]["stop_reason"], "gate": "acceptance_stall_launcher"} for d in last["envelope"]["directives"] if d.get("kind") == "turn_stop")
    turn_stops = [d for d in last["envelope"]["directives"] if d.get("kind") == "turn_stop"]
    assert len(turn_stops) == 1 and turn_stops[0]["gate"] == "acceptance_stall_launcher"
    assert any(d.get("kind") == "deny" and d.get("rule") == "acceptance_stall_launcher" for d in last["envelope"]["directives"])
    assert any("pact-dsh: turn_stop_requested " in w and '"shadowed":false' in w for w in last["newWarnings"])
    # Origin attribution comes only from the exact gate field in the validated
    # turn_stop intent; parse the structured warning independently of key order.
    warning_prefix = "pact-dsh: turn_stop_requested "
    structured = [json.loads(w[len(warning_prefix):]) for w in last["newWarnings"] if w.startswith(warning_prefix)]
    assert len(structured) == 1
    assert structured[0]["gate"] == turn_stops[0]["gate"] == "acceptance_stall_launcher"
    assert structured[0]["shadowed"] is False
    top_level = [json.loads(w[len(warning_prefix):]) for w in f05["warnings"] if w.startswith(warning_prefix)]
    assert top_level == structured
    assert "PACT_TURN_STOP_GUIDANCE" in f05["warningText"]
    # Real worker F04: controlled installed-shaped job fixtures traverse the real
    # adapter wire and real pinned-hook worker; no live ctx.jobs or LLM steering is claimed.
    f04 = report["f04"]
    assert f04["pass"] is True and len(f04["checks"]) == 26 and all(f04["checks"].values())
    assert f04["installedJobProducerKinds"] == ["bash", "pwsh", "pty-send", "workflow"]
    assert f04["hookFacingKinds"] == {"bash": "shell", "pwsh": "shell", "pty-send": "shell", "workflow": "workflow",
                                      "shell": "shell", "subagent": "subagent", "monitor": "monitor", "MCP task": "MCP task",
                                      "custom-job": "custom-job (raw; uncounted)"}
    assert f04["pinnedLeadCountableTypes"] == ["shell"]
    assert "not a live host ctx.jobs observation or live LLM turn steering" in f04["boundary"]
    assert "explicitly awaits worker.start() before performance.now() timing of the single emit" in f04["boundary"]
    assert "cold worker startup reported separately as workerStartupMs" in f04["boundary"]
    assert "plain ctx.get(\"jobs\")" in f04["controlKind"] and "real Python HarnessWorker" in f04["controlKind"]
    expected_jobs = [
        {"id": "bash-running", "type": "shell", "status": "running", "command": "npm test --watch"},
        {"id": "bash-stopping", "type": "shell", "status": "running", "command": "stopping shell job"},
        {"id": "pwsh-stopping", "type": "shell", "status": "running", "command": "stopping pwsh build"},
        {"id": "pty-send-stopping", "type": "shell", "status": "running", "command": "stopping interactive pty session"},
        {"id": "pwsh-running", "type": "shell", "status": "running", "command": "pwsh -File build.ps1"},
        {"id": "pty-send-running", "type": "shell", "status": "running", "command": "interactive pty session"},
        {"id": "workflow-running", "type": "workflow", "status": "running", "command": "release workflow"},
        {"id": "workflow-stopping", "type": "workflow", "status": "running", "command": "stopping workflow job"},
        {"id": "upstream-shell", "type": "shell", "status": "stopping", "command": "upstream shell command"},
        {"id": "upstream-subagent", "type": "subagent", "status": "running", "command": "upstream subagent job"},
        {"id": "upstream-monitor", "type": "monitor", "status": "running", "command": "upstream monitor job"},
        {"id": "upstream-mcp-task", "type": "MCP task", "status": "running", "command": "upstream MCP task job"},
        {"id": "unknown-custom", "type": "custom-job", "status": "running", "command": "unknown custom job"},
        {"id": "unknown-stopping", "type": "custom-job", "status": "stopping", "command": "stopping custom job"},
        {"id": "bash-queued", "type": "shell", "status": "queued", "command": "unknown future status shell"},
    ]
    assert f04["expectedMappedJobs"] == expected_jobs
    assert f04["timing"] == {
        "clock": "performance.now() monotonic milliseconds",
        "elapsedMsScope": "single agent/turn-stopping ctx.emit per case after explicit await worker.start() readiness resolved; excludes cold worker spawn/readiness",
        "workerStartupMsScope": "explicit worker.start() spawn plus Python worker readiness/ping before emit timing begins",
        "coldStartupIncludedInElapsedMs": False,
        "adapterJobsListTimeoutMs": 1000,
        "hangingElapsedMsBoundsMs": {"lowerInclusive": 900, "upperExclusive": 2500},
        "liveHostTimingMeasured": False,
    }
    controls = f04["adapterControls"]
    assert sorted(controls) == ["absent", "hanging", "invalidShape", "present", "rejecting", "unknownOnly", "workflowOnly"]
    for case in controls.values():
        assert case["workerReadyBeforeMeasure"] is True
        assert isinstance(case["workerStartupMs"], (int, float)) and not isinstance(case["workerStartupMs"], bool)
        assert math.isfinite(case["workerStartupMs"]) and case["workerStartupMs"] >= 0
        assert case["rawServiceFixturesUnchanged"] is True
    present = controls["present"]
    assert present["evaluatedPayload"]["background_tasks"] == expected_jobs
    assert present["callerSeen"] == ["bbbbbbbb-0000-4000-8000-000000000202"]
    assert present["payloadOwnKeys"] == ["background_tasks", "stop_hook_active"]
    assert "session_crons" not in present["evaluatedPayload"]
    assert "PRIVATE_JOB_OUTPUT_SENTINEL" not in json.dumps(present["evaluatedPayload"])
    assert all(set(job) == {"id", "type", "status", "command"} for job in present["backgroundTasks"])
    assert present["envelopeDirectiveKinds"] == ["block"] and len(present["envelopeBlockReasons"]) == 1
    reason = present["envelopeBlockReasons"][0]
    assert reason.startswith("Background work is still running in this session")
    for listed, label in (("bash-running", "npm test --watch"), ("bash-stopping", "stopping shell job"),
                          ("pwsh-stopping", "stopping pwsh build"), ("pty-send-stopping", "stopping interactive pty session"),
                          ("pwsh-running", "pwsh -File build.ps1")):
        assert f"`{listed}` (shell): {label}" in reason
    assert ", and 1 more." in reason
    for unlisted in ("pty-send-running", "workflow-running", "workflow-stopping", "upstream-shell", "upstream-subagent", "upstream-monitor",
                     "upstream-mcp-task", "unknown-custom", "unknown-stopping", "bash-queued"):
        assert f"`{unlisted}`" not in reason
    assert present["steeredCount"] == 1 and present["steeredTexts"] == [{"role": "user", "text": reason}]
    assert all(w.startswith("pact-dsh: CRON_COVERAGE_UNSUPPORTED ") for w in present["warnings"])
    # A stopping installed workflow normalizes its hook-facing status to running
    # while staying type workflow, uncounted by pinned LEAD_JOB_TYPES (shell only).
    workflow_only = controls["workflowOnly"]
    only_job = [{"id": "workflow-only", "type": "workflow", "status": "running", "command": "release workflow"}]
    assert workflow_only["evaluatedPayload"]["background_tasks"] == only_job and workflow_only["backgroundTasks"] == only_job
    assert workflow_only["envelopeDirectiveKinds"] == ["silent"] and workflow_only["envelopeBlockReasons"] == []
    assert workflow_only["steeredCount"] == 0 and workflow_only["steeredTexts"] == [] and workflow_only["wouldHaveRefusedWarning"] is False
    # Unknown custom kind and its stopping status stay raw and uncounted by the pinned lead guard.
    unknown_only = controls["unknownOnly"]
    unknown_job = [{"id": "unknown-only", "type": "custom-job", "status": "stopping", "command": "custom background work"}]
    assert unknown_only["evaluatedPayload"]["background_tasks"] == unknown_job and unknown_only["backgroundTasks"] == unknown_job
    assert unknown_only["envelopeDirectiveKinds"] == ["silent"] and unknown_only["envelopeBlockReasons"] == []
    assert unknown_only["steeredCount"] == 0 and unknown_only["steeredTexts"] == [] and unknown_only["wouldHaveRefusedWarning"] is False
    assert f04["reachability"]["livePactPluginContextJobsService"] == "not-observed"
    assert f04["reachability"]["liveLlmTurnSteering"] == "not-observed"
    failure_reasons = {"absent": "jobs-service-unavailable", "rejecting": "jobs-list-threw: jobs offline",
                       "invalidShape": "jobs-list-invalid-shape", "hanging": "jobs-list-timeout"}
    for name, why in failure_reasons.items():
        case = controls[name]
        diag = {"code": "JOBS_SERVICE_UNAVAILABLE", "boundary": "agent/turn-stopping", "reason": why}
        line = "pact-dsh: JOBS_SERVICE_UNAVAILABLE " + json.dumps(diag, separators=(",", ":"))
        assert case["jobsDiagnostics"] == [diag] and case["warnings"] == [line]
        assert case["evaluatedPayload"] == {"stop_hook_active": False} and case["payloadOwnKeys"] == ["stop_hook_active"]
        assert case["backgroundTasks"] is None and "background_tasks" not in case["evaluatedPayload"]
        assert case["steeredCount"] == 0 and case["steeredTexts"] == [] and case["envelopeDirectiveKinds"] == ["silent"]
        assert case["evaluatedKinds"] == ["turn.stop"] and case["workerWarnings"] == []
    assert controls["absent"]["callerSeen"] == []
    assert controls["hanging"]["callerSeen"] == ["bbbbbbbb-0000-4000-8000-000000000202"]
    # With the real worker explicitly prestarted before monotonic emit timing,
    # only the bounded hanging wait has a causal lower bound. Rejecting has no
    # cold-start-sensitive wallclock gate; its typed diagnostics are asserted above.
    bounds = f04["timing"]["hangingElapsedMsBoundsMs"]
    assert bounds["lowerInclusive"] <= controls["hanging"]["elapsedMs"] < bounds["upperExclusive"]
    assert f04["warningText"].startswith("pact-dsh: JOBS_SERVICE_UNAVAILABLE ") and f04["workerWarnings"] == []
    # Real worker F07 (round two): installed rc.4 apply_patch DTO authority is the
    # input string payload plus optional non-addressing escalation. Tests drive
    # controlled synthetic canonical events through the real wire/worker only.
    f07 = report["f07"]
    cases = {case["name"]: case for case in f07["cases"]}
    assert f07["pass"] is True and len(f07["checks"]) == 22 and all(f07["checks"].values())
    assert f07["liveInstalledHostToolInvocation"] is False and f07["liveFileEdits"] is False
    assert "NOT a live installed-host tool invocation or file edit" in f07["boundary"]
    assert "controlled synthetic" in f07["boundary"] and "real adapter wire and real pinned Python worker" in f07["boundary"]
    assert f07["controlKind"].startswith("controlled synthetic canonical apply_patch inputs")
    assert 'ctx.emit("tools/pre-execute")' in f07["controlKind"] and "real HarnessWorker" in f07["controlKind"]
    dto = f07["installedRc4ApplyPatchDto"]
    assert dto["authoritativeInput"] == "input: string (patch grammar)"
    assert dto["optionalNonAddressingEscalation"] == ["sandbox_permissions", "justification"]
    assert "conflicting_native_fields" in dto["additionalOwnKeys"] and "targetCount 0" in dto["additionalOwnKeys"]
    assert "unsupported_native_payload" in dto["invalidShape"]
    repair = ("Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; "
              "do not use Delete File, Move to, Rename, Copy, or multiple files in one patch.")
    assert f07["limitedRepairGuidance"] == repair
    assert "strict host PreToolDecision" in f07["enforcement"] and "worker is not called" in f07["enforcement"]
    assert "next() is not called" in f07["enforcement"] and "sandbox_permissions and justification" in f07["enforcement"]
    single_add = "*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch"
    single_update = "*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch"
    multi_add = "*** Begin Patch\n*** Add File: src/a.txt\n+a\n*** Add File: src/b.txt\n+b\n*** End Patch"
    outside_pwn = "*** Begin Patch\n*** Add File: /outside/pwn\n+pwn\n*** End Patch"
    allowed_specs = {
        "single-add": ("src/only.txt", {"input": single_add}, ["file_path", "input"]),
        "single-update": ("src/existing.txt", {"input": single_update}, ["file_path", "input"]),
        "legitimate-escalation": ("src/existing.txt", {"input": single_update, "sandbox_permissions": "workspace-write", "justification": "write the fix"},
                                   ["file_path", "input", "justification", "sandbox_permissions"]),
    }
    assert list(cases)[:3] == list(allowed_specs)
    for name, (path, raw, normalized_keys) in allowed_specs.items():
        single = cases[name]
        assert single["category"] == "allowed-single" and single["purePlan"] == {"kind": "single", "file_path": path, "targetCount": 1}
        assert single["normalizedInput"] == dict(raw, file_path=path) and single["normalizedInputKeys"] == normalized_keys
        assert single["canonical"] == "Edit" and single["hostDecision"] == {"kind": "allow"} and single["hostDecisionKeys"] == ["kind"]
        assert single["nextCalls"] == 1 and single["patchDiagnostics"] == [] and single["warningLines"] == []
        assert single["evaluatedKinds"] == ["tool.pre"] and single["envelopeDirectiveKinds"] == ["silent"]
        assert single["nativeNameAfter"] == "apply_patch" and single["nativeArgsUnchanged"] is True
        assert single["nativeArgKeysBefore"] == single["nativeArgKeysAfter"] == list(raw) and single["rawArgsAfter"] == raw
    # Extra escalation-only fields are preserved and do not become tracked paths.
    assert cases["legitimate-escalation"]["normalizedInput"]["sandbox_permissions"] == "workspace-write"
    assert cases["legitimate-escalation"]["normalizedInput"]["justification"] == "write the fix"
    limited_specs = [
        ("multi-add-two-targets", "multiple_targets", 2, {"input": multi_add}),
        ("single-delete", "delete_not_supported", 1, {"input": "*** Begin Patch\n*** Delete File: src/old.txt\n*** End Patch"}),
        ("move-and-update", "move_rename_or_copy_not_supported", 1,
         {"input": "*** Begin Patch\n*** Update File: src/a.txt\n*** Move to: src/b.txt\n@@\n-x\n+y\n*** End Patch"}),
        # Hostile dual-key: an outside path in authoritative input must never be
        # rescued by an allowed-looking legacy patch key or a forged file_path.
        ("hostile-dual-key-input-outside", "conflicting_native_fields", 0, {"input": outside_pwn, "patch": single_add}),
        ("conflicting-forged-file-path", "conflicting_native_fields", 0, {"input": single_add, "file_path": "/outside/forged.txt"}),
        ("conflicting-extra-raw-key", "conflicting_native_fields", 0, {"input": single_add, "note": "installed-unrecognized extra key"}),
        ("conflicting-legacy-patch-only", "conflicting_native_fields", 0, {"patch": single_add}),
        ("unsupported-missing-input", "unsupported_native_payload", 0, {}),
        ("unsupported-nonstring-input-number", "unsupported_native_payload", 0, {"input": 7}),
        ("unsupported-wrong-typed-sandbox", "unsupported_native_payload", 0, {"input": single_update, "sandbox_permissions": 7}),
        ("unsupported-wrong-typed-justification", "unsupported_native_payload", 0, {"input": single_update, "justification": {"text": "write the fix"}}),
    ]
    assert list(cases)[3:] == [name for name, _, _, _ in limited_specs]
    enforced_lines = []
    for name, reason, count, raw in limited_specs:
        limited = cases[name]
        assert limited["category"] == "limited-enforced" and limited["purePlan"] == {"kind": "limited", "reason": reason, "targetCount": count}
        assert limited["normalizedInput"] is None and limited["normalizedInputKeys"] == [] and limited["canonical"] is None
        expected_reason = (f"PATCH_TRACKING_LIMITED ({reason}): this apply_patch call cannot be tracked as a single file target, "
                           "so the worktree guard refused it before execution. " + repair)
        diag = {"code": "PATCH_TRACKING_LIMITED", "boundary": "tools/pre-execute", "native": "apply_patch", "reason": reason, "targetCount": count, "worktreeGuardMode": "enforce"}
        assert limited["hostDecision"] == {"kind": "deny", "reason": expected_reason} and limited["hostDecisionKeys"] == ["kind", "reason"]
        assert limited["patchDiagnostics"] == [diag] and len(limited["warningLines"]) == 1
        expected_line = "pact-dsh: PATCH_TRACKING_LIMITED " + json.dumps(diag, separators=(",", ":"))
        assert limited["warningLines"] == [expected_line]
        enforced_lines.append(expected_line)
        assert limited["evaluatedKinds"] == [] and limited["envelopeDirectiveKinds"] == [] and limited["nextCalls"] == 0
        assert expected_reason in f07["modelVisibleDenialText"] and repair in expected_reason
        assert limited["nativeNameAfter"] == "apply_patch" and limited["nativeArgsUnchanged"] is True
        assert limited["nativeArgKeysBefore"] == limited["nativeArgKeysAfter"] == list(raw) and limited["rawArgsAfter"] == raw
    assert f07["logWarningText"] == "\n".join(enforced_lines)
    # Shadow/off are separate real-worker controls. They are never refused, keep
    # raw DTO keys/values with no partial tracked path, and warn with their mode.
    scope = f07["enforcementScope"]
    assert "separately" in scope.lower() and "not refused" in scope.lower() and "shadow" in scope and "off" in scope
    unenforced = f07["nonEnforcedControls"]
    assert [case["name"] for case in unenforced] == ["multi-target-shadow", "hostile-dual-key-shadow", "multi-target-off", "hostile-dual-key-off"]
    shadow_lines = []
    for case in unenforced:
        mode = case["guardMode"]
        variant = case["variant"]
        raw = {"input": multi_add} if variant == "multi-target" else {"input": outside_pwn, "patch": single_add}
        reason, count = ("multiple_targets", 2) if variant == "multi-target" else ("conflicting_native_fields", 0)
        assert mode in ("shadow", "off") and case["purePlan"] == {"kind": "limited", "reason": reason, "targetCount": count}
        assert case["hostDecision"] == {"kind": "allow"} and case["hostDecisionKind"] == "allow" and case["hostDecisionKeys"] == ["kind"]
        assert case["nextCalls"] == 1 and case["normalizedInput"] == raw and case["normalizedInputKeys"] == sorted(raw)
        assert "file_path" not in case["normalizedInput"] and case["canonical"] == "Edit"
        expected_diag = {"code": "PATCH_TRACKING_LIMITED", "boundary": "tools/pre-execute", "native": "apply_patch",
                         "reason": reason, "targetCount": count, "worktreeGuardMode": mode}
        line = "pact-dsh: PATCH_TRACKING_LIMITED " + json.dumps(expected_diag, separators=(",", ":"))
        assert case["warnings"] == [expected_diag] and case["warningLines"] == [line]
        assert "refused it before execution" not in line and "PACT would have refused" not in line
        assert case["evaluatedKinds"] == ["tool.pre"] and case["envelopeDirectiveKinds"] == ["silent"]
        assert case["nativeNameAfter"] == "apply_patch" and case["nativeArgsUnchanged"] is True
        assert case["nativeArgKeysBefore"] == case["nativeArgKeysAfter"] == list(raw) and case["rawArgsAfter"] == raw
        shadow_lines.append(line)
    assert f07["shadowOffWarningText"] == "\n".join(shadow_lines)
    assert f07["logWarningText"] not in f07["shadowOffWarningText"] and f07["modelVisibleDenialText"] not in f07["shadowOffWarningText"]
    expected_warning_text = f07["logWarningText"] + "\n\nModel-visible host denial reasons:\n" + f07["modelVisibleDenialText"] + "\n\nNon-enforced (shadow/off) structured warnings (honest, no enforcement claimed):\n" + f07["shadowOffWarningText"]
    assert f07["warningText"] == expected_warning_text and f07["visibleDiagnosticLiteral"] == "PATCH_TRACKING_LIMITED"
    assert f07["workerWarnings"] == [] and "legitimate sandbox_permissions and justification" in f07["enforcement"]
    assert "one path per invocation" in f07["pinnedTrackerContract"]["note"]
    # D08: declaration-only event, discarded inputs, docs-only product-scope warning.
    d08 = report["d08"]
    assert d08["pass"] is True and d08["forwardedPayloadKeys"] == ["provider", "stopReason"]
    assert d08["event"]["kind"] == "agent.stop" and d08["event"]["payload"] == {"provider": "pact-backend-coder", "stopReason": "end_turn"}
    assert set(d08["sentInputKeys"]) >= {"hook_event_name", "stop_hook_active", "transcript_path", "last_assistant_message", "background_tasks", "lastAssistantMessage", "session_crons", "agent_type", "transcript"}
    assert "SubagentStop" not in d08["sentInputKeys"] and d08["evaluationEnvelope"]["v"] == 1
    assert d08["evaluationEnvelope"]["directives"] == [{"kind": "silent"}]
    assert d08["evaluationEnvelope"]["meta"]["hook"] == "validate_handoff" and d08["evaluationEnvelope"]["meta"]["event"] == "agent.stop"
    assert d08["warnings"] == [] and d08["workerWarnings"] == []
    assert "no Claude-Code SubagentStop hook-control channel" in d08["warningText"]
    assert "does not receive those inputs" in d08["warningText"] and "provider/stopReason" in d08["warningText"]
    d08_receipt = _json(root / "receipts/EV-BOUND-D08.json")["observed"]
    assert "documented product limit" in d08_receipt["warningText"] and "does not receive those inputs" in d08_receipt["warningText"]
    assert "lastAssistantMessage" in d08_receipt["observation"]["installedSubagentContract"]["installedCamelCaseOptional"]
    assert d08_receipt["observation"]["adapterRuntimeWarningEmitted"] is False


def _self_consistent_mutation(report: dict, short: str, transform) -> dict:
    mutated = copy.deepcopy(report)
    old = mutated["installedHost"]["contracts"][short]
    new = transform(old)
    assert new != old
    entry = boundaries.INSTALLED_PREFIX + short
    encoded = new.encode("utf-8")
    mutated["installedHost"]["contracts"][short] = new
    mutated["installedHost"]["sources"][entry] = {"bytes": len(encoded), "sha256": hashlib.sha256(encoded).hexdigest()}
    return mutated


def test_boundary_installed_type_parser_fails_closed_on_missing_or_hash_mismatched_sources(boundary_run):
    root, _ = boundary_run
    report = _json(root / "boundaries/host-contract-report.json")
    installed = report["installedHost"]
    assert boundaries.extract_installed_contracts(installed)["contracts"]["preToolDecisionKinds"] == ["allow", "deny", "cancel", "ask"]
    missing = copy.deepcopy(installed)
    del missing["contracts"]["dsh-tools/src/contracts.ts"]
    with pytest.raises(boundaries.BoundaryContractError, match="text missing"):
        boundaries.extract_installed_contracts(missing)
    missing_meta = copy.deepcopy(installed)
    del missing_meta["sources"][boundaries.INSTALLED_PREFIX + "dsh-jobs/src/view.ts"]
    with pytest.raises(boundaries.BoundaryContractError, match="metadata missing"):
        boundaries.extract_installed_contracts(missing_meta)
    mismatched = copy.deepcopy(installed)
    text = mismatched["contracts"]["dsh-tools/src/contracts.ts"]
    mismatched["contracts"]["dsh-tools/src/contracts.ts"] = text.replace("'cancel'", "'pausex'")  # same byte length, changed bytes
    with pytest.raises(boundaries.BoundaryContractError, match="hash mismatch"):
        boundaries.extract_installed_contracts(mismatched)
    short = "dsh-jobs/src/view.ts"
    changed = copy.deepcopy(installed)
    changed["contracts"][short] = changed["contracts"][short].replace("'running'", "'runingx'")  # same byte length
    with pytest.raises(boundaries.BoundaryContractError, match="hash mismatch"):
        boundaries.extract_installed_contracts(changed)


def test_boundary_mutated_installed_types_fail_parser_even_with_rehashed_fixture(boundary_run):
    root, _ = boundary_run
    report = _json(root / "boundaries/host-contract-report.json")
    no_cancel = _self_consistent_mutation(report, "dsh-tools/src/contracts.ts", lambda s: s.replace("| { kind: 'cancel' }\n", ""))
    with pytest.raises(boundaries.BoundaryContractError, match="PreToolDecision kinds drifted"):
        boundaries.extract_installed_contracts(no_cancel["installedHost"])
    stop_arm = _self_consistent_mutation(report, "dsh-tools/src/contracts.ts", lambda s: s.replace("| { kind: 'cancel' }", "| { kind: 'stop'; concludeTurn: true }"))
    with pytest.raises(boundaries.BoundaryContractError, match="PreToolDecision kinds drifted"):
        boundaries.extract_installed_contracts(stop_arm["installedHost"])
    graceful = _self_consistent_mutation(report, "dsh-tools/src/contracts.ts", lambda s: s.replace("| { kind: 'cancel' }", "| { kind: 'cancel' } | { stopReason: string }"))
    with pytest.raises(boundaries.BoundaryContractError, match="graceful turn-ending"):
        boundaries.extract_installed_contracts(graceful["installedHost"])
    failure_turns = _self_consistent_mutation(report, "dsh-tools/src/contracts.ts", lambda s: s.replace("readonly concludesTurn?: never", "readonly concludesTurn?: true"))
    with pytest.raises(boundaries.BoundaryContractError, match="ToolExecutionFailure"):
        boundaries.extract_installed_contracts(failure_turns["installedHost"])
    payload_drift = _self_consistent_mutation(report, "dsh-agent/src/runtime-types.ts", lambda s: s.replace("payload: { agent: Agent; turn: number; signal: AbortSignal }", "payload: { agent: Agent; turn: number; signal: AbortSignal; background_tasks: [] }"))
    with pytest.raises(boundaries.BoundaryContractError):
        boundaries.extract_installed_contracts(payload_drift["installedHost"])
    with pytest.raises(boundaries.BoundaryContractError, match="graceful"):
        boundaries.validate_host_report(graceful, ROOT)


def test_f04_rejects_invented_status_mapping_unmapping_and_timing_overclaims(boundary_run):
    """Round-three F04 guards: stopping normalization applies only to installed
    owned active kinds, and timing must disclose explicit worker prestart."""
    root, _ = boundary_run
    report = _json(root / "boundaries/host-contract-report.json")

    def reject(mutated, match):
        with pytest.raises(boundaries.BoundaryContractError, match=match):
            boundaries.validate_host_report(mutated, ROOT)

    def forge_projection(job_id, changes):
        forged = copy.deepcopy(report)
        present = forged["f04"]["adapterControls"]["present"]
        for jobs in (forged["f04"]["expectedMappedJobs"], present["backgroundTasks"],
                     present["evaluatedPayload"]["background_tasks"]):
            next(job for job in jobs if job["id"] == job_id).update(changes)
        return forged

    # A forged canonical expectation cannot unmask installed stopping shell kinds,
    # map an installed workflow to a countable kind, normalize upstream/unknown
    # kinds, or turn an unknown status into a countable one.
    for job_id in ("bash-stopping", "pwsh-stopping", "pty-send-stopping"):
        reject(forge_projection(job_id, {"status": "stopping"}), "expected canonical job mapping drifted")
    for changes in ({"status": "stopping"}, {"type": "shell"}, {"type": "shell", "status": "stopping"}):
        reject(forge_projection("workflow-stopping", changes), "expected canonical job mapping drifted")
    for job_id, changes in (("upstream-shell", {"status": "running"}),
                            ("bash-queued", {"status": "running"}),
                            ("unknown-stopping", {"status": "running"}),
                            ("unknown-stopping", {"type": "shell", "status": "running"}),
                            ("unknown-custom", {"type": "shell"})):
        reject(forge_projection(job_id, changes), "expected canonical job mapping drifted")

    # Terminal, foreign-session and unowned fixtures cannot be added to the list.
    for extra in ({"id": "bash-completed", "type": "shell", "status": "completed", "command": "terminal shell job"},
                  {"id": "bash-killed", "type": "shell", "status": "killed", "command": "killed shell job"},
                  {"id": "foreign-running", "type": "shell", "status": "running", "command": "foreign session job"},
                  {"id": "unowned-running", "type": "shell", "status": "running", "command": "unowned job"}):
        forged = copy.deepcopy(report)
        f04 = forged["f04"]
        present = f04["adapterControls"]["present"]
        for jobs in (f04["expectedMappedJobs"], present["backgroundTasks"], present["evaluatedPayload"]["background_tasks"]):
            jobs.append(copy.deepcopy(extra))
        reject(forged, "expected canonical job mapping drifted")

    # Even with expectations untouched, observed projections cannot drift: an
    # adapter cannot leave installed stopping raw or invent a running mapping.
    for job_id, changes in (("bash-stopping", {"status": "stopping"}), ("pwsh-stopping", {"status": "stopping"}),
                            ("pty-send-stopping", {"status": "stopping"}), ("workflow-stopping", {"status": "stopping"}),
                            ("workflow-stopping", {"type": "shell"}), ("upstream-shell", {"status": "running"}),
                            ("bash-queued", {"status": "running"}), ("unknown-stopping", {"status": "running"}),
                            ("unknown-stopping", {"type": "shell", "status": "running"})):
        forged = copy.deepcopy(report)
        present = forged["f04"]["adapterControls"]["present"]
        for jobs in (present["backgroundTasks"], present["evaluatedPayload"]["background_tasks"]):
            next(job for job in jobs if job["id"] == job_id).update(changes)
        reject(forged, "present mapped payload differs from expected canonical projection")

    # The isolated lead controls must also retain exact status/type projections.
    for changes in ({"status": "stopping"}, {"type": "shell"}, {"type": "shell", "status": "stopping"}):
        forged = copy.deepcopy(report)
        wf = forged["f04"]["adapterControls"]["workflowOnly"]
        for jobs in (wf["backgroundTasks"], wf["evaluatedPayload"]["background_tasks"]):
            jobs[0].update(changes)
        reject(forged, "installed workflow projection drifted")
    for changes in ({"status": "running"}, {"type": "shell"}, {"type": "shell", "status": "running"}):
        forged = copy.deepcopy(report)
        unk = forged["f04"]["adapterControls"]["unknownOnly"]
        for jobs in (unk["backgroundTasks"], unk["evaluatedPayload"]["background_tasks"]):
            jobs[0].update(changes)
        reject(forged, "unknown custom kind must stay raw and uncounted")

    # Every installed stopping shell kind must be named as countable; removing the
    # sixth-job cap or sneaking an uncounted id into the pinned steer is rejected.
    for job_id, label in (("bash-running", "npm test --watch"), ("bash-stopping", "stopping shell job"),
                          ("pwsh-stopping", "stopping pwsh build"), ("pty-send-stopping", "stopping interactive pty session"),
                          ("pwsh-running", "pwsh -File build.ps1")):
        forged = copy.deepcopy(report)
        present = forged["f04"]["adapterControls"]["present"]
        listed = f"`{job_id}` (shell): {label}"
        mutated = present["envelopeBlockReasons"][0].replace(listed, "")
        assert mutated != present["envelopeBlockReasons"][0]
        present["envelopeBlockReasons"][0] = mutated
        present["steeredTexts"][0]["text"] = mutated
        reject(forged, f"pinned steer omitted countable mapped shell job {job_id}")
    forged = copy.deepcopy(report)
    present = forged["f04"]["adapterControls"]["present"]
    uncapped = present["envelopeBlockReasons"][0].replace(", and 1 more.", "")
    assert uncapped != present["envelopeBlockReasons"][0]
    present["envelopeBlockReasons"][0] = uncapped
    present["steeredTexts"][0]["text"] = uncapped
    reject(forged, "did not cap its list at five")
    forged = copy.deepcopy(report)
    present = forged["f04"]["adapterControls"]["present"]
    overcounted = present["envelopeBlockReasons"][0].replace(", and 1 more.", ", `unknown-stopping` (custom-job): stopping custom job, and 1 more.")
    present["envelopeBlockReasons"][0] = overcounted
    present["steeredTexts"][0]["text"] = overcounted
    reject(forged, "unexpectedly counted uncounted job unknown-stopping")

    # Static disclosure must not claim installed stopping statuses stay raw.
    forged = copy.deepcopy(report)
    forged["f04"]["installedStatic"] = forged["f04"]["installedStatic"].replace(
        "hook-facing status is normalized to running for bash/pwsh/pty-send/workflow without mutating raw host JobViews",
        "stopping status stays raw for every installed kind")
    reject(forged, "installed static optional-service and lead-countable boundary disclosure drifted")

    # Timing claims: emit latency must explicitly exclude cold worker startup and
    # report startup separately; no cold-inclusive or live-host timing is accepted.
    for key, value in (("coldStartupIncludedInElapsedMs", True), ("liveHostTimingMeasured", True),
                       ("clock", "Date.now() wall-clock milliseconds"),
                       ("elapsedMsScope", "emit including cold worker spawn and readiness"),
                       ("workerStartupMsScope", "not separately measured"),
                       ("adapterJobsListTimeoutMs", 500),
                       ("hangingElapsedMsBoundsMs", {"lowerInclusive": 0, "upperExclusive": 2500})):
        forged = copy.deepcopy(report)
        forged["f04"]["timing"][key] = value
        reject(forged, "timing disclosure drifted")
    forged = copy.deepcopy(report)
    del forged["f04"]["timing"]
    reject(forged, "timing disclosure drifted")
    forged = copy.deepcopy(report)
    forged["f04"]["boundary"] = forged["f04"]["boundary"].replace(
        "explicitly awaits worker.start() before performance.now() timing of the single emit",
        "measures cold worker startup inside elapsedMs")
    reject(forged, "boundary label must disclose")
    for value in (False, None):
        forged = copy.deepcopy(report)
        forged["f04"]["adapterControls"]["present"]["workerReadyBeforeMeasure"] = value
        reject(forged, "present did not explicitly await worker.start")
    forged = copy.deepcopy(report)
    del forged["f04"]["adapterControls"]["present"]["workerReadyBeforeMeasure"]
    reject(forged, "present did not explicitly await worker.start")
    for value in ("MISSING", True, -1, float("inf"), float("nan")):
        forged = copy.deepcopy(report)
        present = forged["f04"]["adapterControls"]["present"]
        if value == "MISSING":
            del present["workerStartupMs"]
        else:
            present["workerStartupMs"] = value
        reject(forged, "missing or invalid separately reported workerStartupMs")
    for value in (False, None):
        forged = copy.deepcopy(report)
        forged["f04"]["adapterControls"]["present"]["rawServiceFixturesUnchanged"] = value
        reject(forged, "mutated raw host service fixture JobViews")
    forged = copy.deepcopy(report)
    del forged["f04"]["adapterControls"]["present"]["rawServiceFixturesUnchanged"]
    reject(forged, "mutated raw host service fixture JobViews")
    for value in (2500, float("inf"), -1, float("nan"), True):
        forged = copy.deepcopy(report)
        forged["f04"]["adapterControls"]["rejecting"]["elapsedMs"] = value
        reject(forged, "rejecting runtime out of bounded envelope")


def test_boundary_rejects_fabricated_live_reachability_host_concludeTurn_and_bad_pinned_hashes(boundary_run):
    """Round-two adversarial controls: every reassuring overclaim must fail closed."""
    root, _ = boundary_run
    report = _json(root / "boundaries/host-contract-report.json")
    assert boundaries.validate_host_report(report, ROOT)["checks"]["f04"]

    def bad(mutated):
        with pytest.raises(boundaries.BoundaryContractError):
            boundaries.validate_host_report(mutated, ROOT)

    # F04: no fabricated live reachability, countable workflow/unknown kinds,
    # empty success, leaked job output, skipped bound, or live-host relabeling.
    forged = copy.deepcopy(report)
    forged["f04"]["reachability"]["livePactPluginContextJobsService"] = "observed-live"
    with pytest.raises(boundaries.BoundaryContractError, match="cannot be claimed"):
        boundaries.validate_host_report(forged, ROOT)
    forged = copy.deepcopy(report)
    forged["f04"]["reachability"]["liveLlmTurnSteering"] = "observed-live"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["adapterControls"]["workflowOnly"]["steeredCount"] = 1
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["pinnedLeadCountableTypes"] = ["shell", "workflow"]
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["hookFacingKinds"]["custom-job"] = "shell"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["expectedMappedJobs"][8]["status"] = "running"  # upstream shell stopping stays raw
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["adapterControls"]["present"]["evaluatedPayload"]["background_tasks"][0]["output"] = "PRIVATE_JOB_OUTPUT_SENTINEL"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["adapterControls"]["workflowOnly"]["backgroundTasks"][0]["command"] = "forged workflow command"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["adapterControls"]["unknownOnly"]["backgroundTasks"][0]["type"] = "shell"
    bad(forged)
    forged = copy.deepcopy(report)
    absent = forged["f04"]["adapterControls"]["absent"]
    absent["evaluatedPayload"]["background_tasks"] = []
    absent["backgroundTasks"] = []
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["adapterControls"]["hanging"]["elapsedMs"] = 1
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["boundary"] = "live installed-host ctx.jobs observation"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["controlKind"] = "live host observation, no fixtures"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["workerWarnings"] = ["pact-dsh: unexpected"]
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f04"]["checks"]["installedWorkflowMapsToWorkflowPreserved"] = False
    bad(forged)

    # F05: direct synthetic event is not an installed-host invocation. Strict host
    # keys and earlier-call turn-stop absence remain enforced.
    for field, value in (("liveInstalledHostInvocation", True), ("controlledSyntheticToolName", "Bash"),
                         ("boundary", "live installed-host tool invocation"), ("controlKind", "installed host pipeline")):
        forged = copy.deepcopy(report)
        forged["f05"][field] = value
        bad(forged)
    grace = copy.deepcopy(report)
    grace["f05"]["calls"][4]["decision"]["concludeTurn"] = True
    with pytest.raises(boundaries.BoundaryContractError, match="strict deny keys"):
        boundaries.validate_host_report(grace, ROOT)
    early = copy.deepcopy(report)
    early["f05"]["calls"][1]["envelope"]["directives"].append({"kind": "turn_stop", "continue": False, "stop_reason": "forged"})
    with pytest.raises(boundaries.BoundaryContractError, match="earlier call 2 unexpectedly had turn_stop"):
        boundaries.validate_host_report(early, ROOT)
    forged = copy.deepcopy(report)
    forged["f05"]["calls"][4]["decision"]["reason"] = "hook asked to stop"
    bad(forged)

    # F05 additive B-1 attribution: the bounded directive gate and the
    # structured warning gate must be exact, with a strictly false boolean
    # shadowed flag. Raw payload mutation must fail even when check booleans
    # remain true, and each new check must also be required and true.
    attributed_gate = "acceptance_stall_launcher"
    warning_prefix = "pact-dsh: turn_stop_requested "

    def turn_stop_directive(mutated):
        return next(d for d in mutated["f05"]["calls"][4]["envelope"]["directives"] if d.get("kind") == "turn_stop")

    for check_name in ("call5TurnStopGateAttributionExact", "call5StructuredWarningGateAndShadowExact"):
        for omit in (False, True):
            forged = copy.deepcopy(report)
            if omit:
                del forged["f05"]["checks"][check_name]
            else:
                forged["f05"]["checks"][check_name] = False
            bad(forged)
    forged = copy.deepcopy(report)
    del turn_stop_directive(forged)["gate"]
    bad(forged)
    for malformed_gate in (None, "", "   ", "wrong_gate", "acceptance_stall_launcher ", "acceptance_stall_launcher\n",
                           "x" * 201, 1, True, [attributed_gate], {"gate": attributed_gate}):
        forged = copy.deepcopy(report)
        turn_stop_directive(forged)["gate"] = malformed_gate
        bad(forged)

    original_warning_line = next(w for w in report["f05"]["calls"][4]["newWarnings"] if w.startswith(warning_prefix))
    original_warning = json.loads(original_warning_line[len(warning_prefix):])
    assert original_warning["gate"] == attributed_gate and original_warning["shadowed"] is False

    def mutated_warning_lines(**changes):
        payload = copy.deepcopy(original_warning)
        for key, value in changes.items():
            if value is _DELETE:
                payload.pop(key)
            else:
                payload[key] = value
        return [warning_prefix + json.dumps(payload, separators=(",", ":"))]

    _DELETE = object()
    bad_warning_lists = [
        [], ["pact-dsh: another warning"], [warning_prefix + "not-json"], [warning_prefix + "null"],
        [warning_prefix + "[]"], [original_warning_line, original_warning_line],
    ]
    for key, malformed_values in (
        ("gate", (None, "", "   ", "wrong_gate", "acceptance_stall_launcher ", "acceptance_stall_launcher\n",
                  "x" * 201, 1, True, [attributed_gate], {"gate": attributed_gate})),
        ("shadowed", (None, True, 0, 1, "false", [], {})),
    ):
        bad_warning_lists.append(mutated_warning_lines(**{key: _DELETE}))
        bad_warning_lists.extend(mutated_warning_lines(**{key: value}) for value in malformed_values)
    for surface in ("newWarnings", "warnings"):
        for mutated_lines in bad_warning_lists:
            forged = copy.deepcopy(report)
            if surface == "newWarnings":
                forged["f05"]["calls"][4]["newWarnings"] = copy.deepcopy(mutated_lines)
            else:
                forged["f05"]["warnings"] = copy.deepcopy(mutated_lines)
            bad(forged)

    # F07: truthful controlled-synthetic disclosure; installed rc.4 DTO authority.
    for field, value in (("liveInstalledHostToolInvocation", True), ("liveFileEdits", True),
                         ("boundary", "live installed-host invocation and file edit"),
                         ("controlKind", "live host apply_patch invocation"),
                         ("limitedRepairGuidance", "Split the edit."),
                         ("enforcement", "strict host PreToolDecision only"),
                         ("enforcementScope", "shadow and off are refused too"),
                         ("workerWarnings", ["pact-dsh: unexpected"])):
        forged = copy.deepcopy(report)
        forged["f07"][field] = value
        bad(forged)
    for key, value in (("authoritativeInput", "patch: string"), ("optionalNonAddressingEscalation", ["file_path"]),
                       ("additionalOwnKeys", "legacy patch is accepted"), ("invalidShape", "accepted")):
        forged = copy.deepcopy(report)
        forged["f07"]["installedRc4ApplyPatchDto"][key] = value
        bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["pinnedTrackerContract"]["note"] = "multi-file tracking supported"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"].pop()
    bad(forged)

    # Allowed singles: fabricated denial, missing file_path, lost legitimate
    # escalation fields, or extra invented file_path must not pass as normalized.
    single_denied = copy.deepcopy(report)
    single_denied["f07"]["cases"][0]["hostDecision"] = {"kind": "deny", "reason": "forged deny"}
    with pytest.raises(boundaries.BoundaryContractError, match="allowed single must reach worker"):
        boundaries.validate_host_report(single_denied, ROOT)
    forged = copy.deepcopy(report)
    del forged["f07"]["cases"][0]["normalizedInput"]["file_path"]
    forged["f07"]["cases"][0]["normalizedInputKeys"] = ["input"]
    bad(forged)
    forged = copy.deepcopy(report)
    del forged["f07"]["cases"][2]["normalizedInput"]["sandbox_permissions"]
    forged["f07"]["cases"][2]["normalizedInputKeys"] = ["file_path", "input", "justification"]
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][2]["normalizedInput"]["file_path"] = "/outside/forged.txt"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][0]["evaluatedKinds"] = []
    bad(forged)

    # Limited/conflicting DTO cases: cannot be allowed, reach worker/next, receive
    # partial tracked paths, lose raw fidelity, or drop repair guidance.
    for category, normalized_input in (("allow", None), ("deny-with-partial", {"input": "forged", "file_path": "src/a.txt"})):
        forged = copy.deepcopy(report)
        target = forged["f07"]["cases"][3]  # multi-target Add+Add under enforce
        if category == "allow":
            target["hostDecision"] = {"kind": "allow"}
        else:
            target["normalizedInput"] = normalized_input
            target["normalizedInputKeys"] = ["file_path", "input"]
        bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][3]["evaluatedKinds"] = ["tool.pre"]
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][3]["nextCalls"] = 1
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][3]["nativeArgsUnchanged"] = False
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][7]["rawArgsAfter"]["file_path"] = "/outside/other.txt"
    bad(forged)

    # The installed input DTO is authoritative: hostile dual-key input, forged
    # file_path, extra raw key and legacy patch-only cannot be rescued/allowed.
    hostile_cases = {name: idx for idx, name in enumerate(
        ("single-add", "single-update", "legitimate-escalation", "multi-add-two-targets", "single-delete",
         "move-and-update", "hostile-dual-key-input-outside", "conflicting-forged-file-path", "conflicting-extra-raw-key",
         "conflicting-legacy-patch-only", "unsupported-missing-input", "unsupported-nonstring-input-number",
         "unsupported-wrong-typed-sandbox", "unsupported-wrong-typed-justification"))}
    for name in ("hostile-dual-key-input-outside", "conflicting-forged-file-path", "conflicting-extra-raw-key",
                 "conflicting-legacy-patch-only", "unsupported-missing-input", "unsupported-nonstring-input-number",
                 "unsupported-wrong-typed-sandbox", "unsupported-wrong-typed-justification"):
        idx = hostile_cases[name]
        forged = copy.deepcopy(report)
        forged["f07"]["cases"][idx]["hostDecision"] = {"kind": "allow"}
        bad(forged)
        forged = copy.deepcopy(report)
        forged["f07"]["cases"][idx]["purePlan"] = {"kind": "single", "file_path": "src/forced.txt", "targetCount": 1}
        forged["f07"]["cases"][idx]["expectation"] = forged["f07"]["cases"][idx]["purePlan"]
        bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][hostile_cases["conflicting-legacy-patch-only"]]["category"] = "allowed-single"
    forged["f07"]["cases"][hostile_cases["conflicting-legacy-patch-only"]]["hostDecision"] = {"kind": "allow"}
    bad(forged)
    forged = copy.deepcopy(report)
    target = forged["f07"]["cases"][7]  # forged file_path case
    target["patchDiagnostics"][0]["reason"] = "multiple_targets"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["cases"][3]["hostDecision"]["concludeTurn"] = True
    bad(forged)

    # Shadow/off non-enforced controls: honest warnings, never refusal or a
    # partial path, but they must still reach the real worker with raw DTO intact.
    for mutation in ("refused", "partial", "mislabeled", "fake_enforcement", "hidden_worker", "missing_warning"):
        forged = copy.deepcopy(report)
        case = forged["f07"]["nonEnforcedControls"][0]
        if mutation == "refused":
            case["hostDecision"] = {"kind": "deny", "reason": "forged refusal"}
        elif mutation == "partial":
            case["normalizedInput"]["file_path"] = "src/a.txt"
        elif mutation == "mislabeled":
            case["guardMode"] = "enforce"
        elif mutation == "fake_enforcement":
            case["warningLines"][0] += " worktree guard refused it before execution"
        elif mutation == "hidden_worker":
            case["evaluatedKinds"] = []
        elif mutation == "missing_warning":
            forged["f07"]["warningText"] = report["f07"]["warningText"].replace(report["f07"]["shadowOffWarningText"], "")
        bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["nonEnforcedControls"][1]["normalizedInput"]["sandbox_permissions"] = "workspace-write"
    bad(forged)
    forged = copy.deepcopy(report)
    forged["f07"]["nonEnforcedControls"][3]["nativeArgKeysBefore"] = ["patch", "input"]
    bad(forged)

    # Installed/pinned hashes: wrong expected ASAR, forged report hash, missing
    # or wrong pinned source including the newly bound background-guard hooks.
    with pytest.raises(boundaries.BoundaryContractError, match="installed ASAR hash differs"):
        boundaries.validate_host_report(report, ROOT, expected_asar="0" * 64)
    wrong_report_host = copy.deepcopy(report)
    wrong_report_host["installedHost"]["asarSha256"] = "1" * 64
    with pytest.raises(boundaries.BoundaryContractError, match="report hash differs from actual"):
        boundaries.validate_host_report(wrong_report_host, ROOT)
    assert {"stop_background_gate.py", "shared/turn_end_jobs.py", "shared/turn_end_gate.py"} <= set(report["pinned"]["sources"])
    for pinned_rel in ("stop_background_gate.py", "shared/turn_end_jobs.py", "shared/turn_end_gate.py"):
        forged = copy.deepcopy(report)
        forged["pinned"]["sources"][pinned_rel]["sha256"] = "0" * 64
        bad(forged)
        forged = copy.deepcopy(report)
        del forged["pinned"]["sources"][pinned_rel]
        bad(forged)
    # D08 remains docs-only: no fabricated adapter runtime warning.
    fake_warning = copy.deepcopy(report)
    fake_warning["d08"]["warnings"] = ["pact-dsh: claimed runtime warning"]
    with pytest.raises(boundaries.BoundaryContractError, match="runtime warning status changed"):
        boundaries.validate_host_report(fake_warning, ROOT)


def _assert_a23_absence_contract(validated: dict, provenance: dict) -> None:
    assert validated["noFabricatedBytes"] is True and validated["archiveAbsent"] is True
    assert validated["oldReceiptCount"] == 9 and validated["declaredUniqueHashCount"] == 4
    assert validated["affectedOldRows"] == boundaries.A23_AFFECTED_ROWS and validated["affectedOldRowCount"] == 5
    assert validated["oldVerdictsUpgraded"] == 0
    assert validated["externalEvidenceClosure"] == "closed_documented_external_limit"
    assert [r["receiptId"] for r in provenance["oldReceipts"]] == boundaries.A23_OLD_RECEIPTS
    for entry in provenance["oldReceipts"]:
        assert entry["archivePresent"] is False and entry["archiveAbsent"] is True and entry["disposition"] == "closed_documented_external_limit"
        assert len(entry["declaredFixtureSha256"]) == 64
        assert entry["declaredBytesRetainedInNewArchive"] is False
        assert entry["declaredBytesRetainedInFrozen"] is (entry["receiptId"] in ("RCPT-L8-015", "RCPT-L8-016", "RCPT-L8-017", "RCPT-L8-018", "RCPT-L8-019", "RCPT-L8-020"))
    assert provenance["affectedOldRows"] == ["TASK-01-mirror-write-through", "TASK-02-metadata-merge", "LIF-01-stop-agent-taskstop", "LIF-02-wake-ledger", "LIF-03-adoption-reconcile"]
    for declared in provenance["declaredHashes"]:
        assert declared["archivePresent"] is False and declared["archiveAbsent"] is True
        assert declared["declaredBytesRetainedInNewArchive"] is False
        assert declared["lookupPath"] == "archive/scripts/" + declared["sha256"]
        assert not (Path(validated["root"]) / declared["lookupPath"]).exists(), "absent declared hash materialized in new archive"
    # Nuance: six declared bytes survive only as a frozen historical reference outside the archive; three are unretained.
    note = validated["retainedReferenceComparison"]["retainedRev1Note"]
    assert "not counted as archive objects" in note and "do not prove pre-run retention" in note
    summary = validated["retainedReferenceComparison"]["byteRetentionSummary"]
    assert summary["receiptIdsWithDeclaredBytesRetained"] == ["RCPT-L8-015", "RCPT-L8-016", "RCPT-L8-017", "RCPT-L8-018", "RCPT-L8-019", "RCPT-L8-020"]
    assert summary["receiptIdsWhoseDeclaredBytesAreUnretained"] == ["RCPT-L8-025", "RCPT-L8-027", "RCPT-L8-029"]
    assert [r["receiptId"] for r in validated["freshL8Receipts"]] == ["EV-L8-015", "EV-L8-016", "EV-L8-017", "EV-L8-018", "EV-L8-019"]


def test_boundary_ext_evidence_links_a23_absence_without_fabricating_bytes(boundary_run, tmp_path):
    root, result = boundary_run
    original = _json(root / "provenance/ext-evidence.json")
    validated = boundaries.validate_ext_evidence(root)
    _assert_a23_absence_contract(validated, original)
    # Official emission uses the durable explicit real-worktree mode and actually
    # observes git cleanliness/HEAD; a caller assertion alone is insufficient.
    assert validated["root"] == str(root.resolve())
    assert original["frozenEvidenceMode"] == "real_read_only_worktree"
    assert original["frozenEvidenceRoot"] == str(REAL_FROZEN_ANALYSIS / receipts.OLD_NAMESPACE)
    assert original["frozen_unchanged"] is True and validated["frozen_unchanged"] is True
    assert validated["frozenEvidenceMode"] == "real_read_only_worktree" and validated["gitCleanlinessAssessed"] is True
    assert validated["fixtureRootIndependentlyMaterialized"] is False and validated["declaredProvenanceFrozenEvidenceRoot"] == original["frozenEvidenceRoot"]
    assert validated["realWorktreeVerification"]["observedByBoundaryValidator"] is True
    assert validated["realWorktreeVerification"]["frozenHead"] == frozen_fixture.FROZEN_COMMIT
    assert validated["realWorktreeVerification"]["frozenWorktreeStatusClean"] is True and validated["realWorktreeVerification"]["assessed"] is True
    assert "fixtureArchiveSha256" not in original and "fixtureExtractionVerified" not in original
    receipt = _json(root / "receipts/EV-BOUND-EVIDENCE.json")["observed"]["observation"]
    assert receipt["noFabricatedOldBytes"] is True and receipt["linkedA23ExternalEvidence"] is True
    assert receipt["provenance"]["oldReceiptCount"] == 9 and receipt["provenance"]["declaredUniqueHashCount"] == 4
    assert receipt["provenance"]["frozenEvidenceMode"] == "real_read_only_worktree"
    assert receipt["provenance"]["gitCleanlinessAssessed"] is True
    # In-memory overclaims and fabricated real-mode flags are rejected.
    claimed_present = copy.deepcopy(original); claimed_present["oldReceipts"][0]["archivePresent"] = True
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, claimed_present)
    claimed_upgrade = copy.deepcopy(original); claimed_upgrade["oldVerdictsUpgraded"] = 1
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, claimed_upgrade)
    claimed_retained_archive = copy.deepcopy(original); claimed_retained_archive["declaredHashes"][0]["archiveAbsent"] = False
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, claimed_retained_archive)
    uncleaned = copy.deepcopy(original); uncleaned["frozen_unchanged"] = False
    with pytest.raises(boundaries.BoundaryContractError, match="real provenance must assert|real_read_only_worktree|frozen_unchanged"): boundaries.validate_ext_evidence(root, uncleaned)
    unassessed = copy.deepcopy(original); unassessed["frozenUnchangedEvidence"]["assessed"] = False
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, unassessed)
    fake_clean = copy.deepcopy(original); fake_clean["frozenUnchangedEvidence"]["frozenWorktreeStatusClean"] = "M file"
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, fake_clean)
    wrong_head = copy.deepcopy(original); wrong_head["frozenCommit"] = "0" * 40
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, wrong_head)
    unknown_mode = copy.deepcopy(original); unknown_mode["frozenEvidenceMode"] = "trust-me"
    with pytest.raises(boundaries.BoundaryContractError): boundaries.validate_ext_evidence(root, unknown_mode)
    # Historical legacy shape (mode key absent) remains readable only through the
    # narrower legacy branch; it never becomes a fixture-mode record.
    legacy = copy.deepcopy(original); del legacy["frozenEvidenceMode"]
    legacy_validated = boundaries.validate_ext_evidence(root, legacy)
    assert legacy_validated["frozenEvidenceModeResolved"] == "legacy_absent_real_read_only_worktree" and legacy_validated["frozen_unchanged"] is True
    # A fabricated declared old-hash object in a fresh archive is rejected.
    forged = tmp_path / "forged-archive"
    target = forged / "archive/scripts" / original["declaredHashes"][0]["sha256"]
    target.parent.mkdir(parents=True)
    target.write_bytes(b"fabricated script bytes posing as the missing declared hash")
    with pytest.raises(boundaries.BoundaryContractError, match="unexpectedly present|absent"):
        boundaries.validate_ext_evidence(forged, copy.deepcopy(original))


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
