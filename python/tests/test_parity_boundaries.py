"""A24/A28 acceptance tests: corrected AF-01 probe fork and host-boundary proofs.

Real executions use fresh scratch roots. Mutated fixtures exist only in memory
or under pytest tmp_path; frozen analysis bytes, live profiles and the shared
evidence root are never written by these tests.
"""
from __future__ import annotations

import copy
import hashlib
import json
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
    assert "forgeAbsent" in probe_fork.CORRECTED_DRIVER and "normalized_forge_state" in probe_fork.CORRECTED_DRIVER
    assert probe_fork.ORIGINAL_RECEIPT_ID == "EV-AF01-ORIGINAL"
    assert probe_fork.RETRY_RECEIPT_ID == "EV-AF01-RETRY"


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
    for controlled_receipt in (original, retry):
        assert controlled_receipt["baseline"]["head"] == probe_fork.FIXTURE_BASELINE_HEAD
        assert controlled_receipt["baseline"]["hostVersion"] == "0.3.0-rc.3"
        assert controlled_receipt["inputs"]["controlledEvidence"]["liveHostTimingMeasured"] is False
    assert original["baseline"]["worktree"].startswith("committed-fixture://")
    assert "AF-01" in original["rows"] and "ROADMAP-G58-forge-readiness" in original["rows"]
    err = original["observed"]["observed_error"]
    assert err["type"] == "AttributeError" and "'NoneType' object has no attribute 'get'" in err["message"]
    assert "probe_g58" in err["traceback"] and "scenarios_a.py" in err["traceback"]
    assert original["observed"]["forgePresent"] is False and original["observed"]["activationPresent"] is True
    original_observed = original["observed"]
    assert original_observed["forgeInputWasNone"] is True and original_observed["liveHostTimingMeasured"] is False
    assert original_observed["controlledEvidence"]["controlledEvidence"] is True
    assert "no live DSH host invocation" in original_observed["controlledEvidence"]["input"]
    assert original_observed["controlledEvidence"]["fixture"]["archiveSha256"] == probe_fork.FIXTURE_ARCHIVE_SHA256
    assert original_observed["lineage"] == {"role": "original", "predecessor": None, "successorReceiptId": "EV-AF01-RETRY"}
    assert original_observed["environment"]["cwd"] == os.getcwd()
    raw_original = _json(root / "raw/EV-AF01-ORIGINAL/report.json")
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
    root = tmp_path_factory.mktemp("boundary-proof-a28") / "evidence"
    _seed_a23_links(root)
    result = boundaries.run_boundaries(root)
    assert result["pass"] is True
    return root, result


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
        assert receipt["baseline"]["hostVersion"] == "0.3.0-rc.3"
    # Host build pin is the current installed rc.3 artifact; receipts bind it.
    assert boundaries.EXPECTED_ASAR_SHA256 == "caff416a44872491d48cc7262b440cf116c1dba18608e34d370f2e1472876988"
    assert boundaries.EXPECTED_ASAR_BYTES == 246212513
    f07_observed = _json(root / "receipts/EV-BOUND-F07.json")["observed"]
    repair = ("Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; "
              "do not use Delete File, Move to, Rename, Copy, or multiple files in one patch.")
    assert "strict host PreToolDecision" in f07_observed["observation"]["enforcement"]
    assert repair in f07_observed["warningText"] and "worktree guard refused it before execution" in f07_observed["warningText"]
    assert '"worktreeGuardMode":"enforce"' in f07_observed["warningText"]
    assert f07_observed["observation"]["modelVisibleDenialText"] == _json(root / "boundaries/host-contract-report.json")["f07"]["modelVisibleDenialText"]
    assert all(c["evaluatedKinds"] == [] for c in f07_observed["observation"]["adapterCases"] if c["purePlan"]["kind"] == "limited")
    # The receipt carries both the enforced refusals and the separately controlled
    # shadow/off warnings. It must not claim shadow/off enforced anything.
    scope = f07_observed["observation"]["enforcementScope"]
    assert "shadow" in scope.lower() and "off" in scope.lower() and "separately" in scope.lower()
    shadow_off = f07_observed["observation"]["nonEnforcedControls"]
    assert [c["name"] for c in shadow_off] == ["limited-shadow", "limited-off"]
    for case, mode in zip(shadow_off, ("shadow", "off")):
        assert case["hostDecision"] == {"kind": "allow"} and case["canonical"] == "Edit"
        assert case["normalizedInput"] == {"patch": case["normalizedInput"]["patch"]}
        assert case["evaluatedKinds"] == ["tool.pre"] and case["envelopeDirectiveKinds"] == ["silent"]
        assert case["warnings"][0]["worktreeGuardMode"] == mode and len(case["warningLines"]) == 1
        assert "refused it before execution" not in case["warningLines"][0]
    assert f07_observed["observation"]["shadowOffWarningText"] in f07_observed["warningText"]
    assert "separately controlled shadow and off modes" in f07_observed["externalLimit"]
    assert "not refused" in f07_observed["externalLimit"] and "reaches the real worker boundary" in f07_observed["externalLimit"]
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
    for call in f05["calls"][:4]:
        assert sorted(call["decision"]) == ["kind", "reason"]
        assert all(d.get("kind") != "turn_stop" for d in call["envelope"]["directives"])
    last = f05["calls"][4]
    assert sorted(last["decision"]) == ["kind", "reason"] and last["decision"]["kind"] == "deny"
    assert "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher):" in last["decision"]["reason"]
    assert "Stop now instead of retrying or calling more tools." in last["decision"]["reason"]
    assert last["envelope"]["v"] == 2
    assert any(d == {"kind": "turn_stop", "continue": False, "stop_reason": f05["calls"][4]["envelope"]["directives"][2]["stop_reason"]} for d in last["envelope"]["directives"] if d.get("kind") == "turn_stop")
    assert any(d.get("kind") == "deny" and d.get("rule") == "acceptance_stall_launcher" for d in last["envelope"]["directives"])
    assert any("pact-dsh: turn_stop_requested " in w and '"shadowed":false' in w for w in last["newWarnings"])
    assert "PACT_TURN_STOP_GUIDANCE" in f05["warningText"]
    # Real worker F04: present vs absent optional jobs service; no fabricated success.
    f04 = report["f04"]
    assert f04["pass"] is True
    expected_jobs = [{"id": "job-running", "type": "terminal", "status": "running", "command": "npm test --watch"},
                     {"id": "job-stopping", "type": "agent", "status": "stopping", "command": "coder subagent"},
                     {"id": "job-unknown-status", "type": "custom", "status": "queued", "command": "queued label"}]
    assert f04["expectedMappedJobs"] == expected_jobs
    controls = f04["adapterControls"]
    assert controls["present"]["evaluatedPayload"]["background_tasks"] == expected_jobs
    assert controls["present"]["callerSeen"] == ["bbbbbbbb-0000-4000-8000-000000000202"]
    assert sorted(controls["present"]["payloadOwnKeys"]) == ["background_tasks", "stop_hook_active"]
    assert "session_crons" not in controls["present"]["evaluatedPayload"]
    assert f04["reachability"]["livePactPluginContextJobsService"] == "not-observed"
    assert f04["reachability"]["liveLlmTurnSteering"] == "not-observed"
    for name in ("absent", "rejecting", "invalidShape", "hanging"):
        case = controls[name]
        assert "background_tasks" not in case["evaluatedPayload"]
        assert any(d.get("code") == "JOBS_SERVICE_UNAVAILABLE" and d.get("boundary") == "agent/turn-stopping" for d in case["jobsDiagnostics"])
        assert any("JOBS_SERVICE_UNAVAILABLE" in w for w in case["warnings"])
        assert case["steeredCount"] == 0
    assert controls["hanging"]["elapsedMs"] < 2500
    assert any("jobs-list-timeout" == d.get("reason") for d in controls["hanging"]["jobsDiagnostics"])
    assert "JOBS_SERVICE_UNAVAILABLE" in f04["warningText"]
    # Real worker F07: single unambiguous targets normalize and reach the worker;
    # limited multi/delete/move calls are refused by strict host deny under enforce
    # before worker/ask, with model-visible repair guidance and structured warning.
    f07 = report["f07"]
    cases = {case["name"]: case for case in f07["cases"]}
    assert f07["pass"] is True and all(f07["checks"].values())
    repair = ("Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; "
              "do not use Delete File, Move to, Rename, Copy, or multiple files in one patch.")
    assert f07["limitedRepairGuidance"] == repair
    assert "strict host PreToolDecision" in f07["enforcement"] and "worker is not called" in f07["enforcement"]
    for name, path in (("single-add", "src/only.txt"), ("single-update", "src/existing.txt")):
        single = cases[name]
        assert single["purePlan"] == {"kind": "single", "file_path": path, "targetCount": 1}
        assert single["normalizedInput"]["file_path"] == path and set(single["normalizedInput"]) == {"patch", "file_path"}
        assert single["canonical"] == "Edit" and single["hostDecision"] == {"kind": "allow"} and single["hostDecisionKeys"] == ["kind"]
        assert single["patchDiagnostics"] == [] and single["warningLines"] == []
        assert single["evaluatedKinds"] == ["tool.pre"] and single["envelopeDirectiveKinds"] == ["silent"]
    for name, reason, count in (("multi-add-two-targets", "multiple_targets", 2), ("single-delete", "delete_not_supported", 1), ("move-and-update", "move_rename_or_copy_not_supported", 1)):
        limited = cases[name]
        assert limited["purePlan"] == {"kind": "limited", "reason": reason, "targetCount": count}
        assert limited["normalizedInput"] is None and limited["canonical"] is None
        expected_reason = (f"PATCH_TRACKING_LIMITED ({reason}): this apply_patch call cannot be tracked as a single file target, "
                           "so the worktree guard refused it before execution. " + repair)
        assert limited["hostDecision"] == {"kind": "deny", "reason": expected_reason} and limited["hostDecisionKeys"] == ["kind", "reason"]
        assert limited["patchDiagnostics"] == [{"code": "PATCH_TRACKING_LIMITED", "boundary": "tools/pre-execute", "native": "apply_patch", "reason": reason, "targetCount": count, "worktreeGuardMode": "enforce"}]
        line = "pact-dsh: PATCH_TRACKING_LIMITED " + limited["warningLines"][0][len("pact-dsh: PATCH_TRACKING_LIMITED "):]
        assert len(limited["warningLines"]) == 1 and limited["warningLines"][0].startswith("pact-dsh: PATCH_TRACKING_LIMITED {")
        assert '"code":"PATCH_TRACKING_LIMITED"' in line and '"worktreeGuardMode":"enforce"' in line and '"reason":"' + reason + '"' in line
        assert json.loads(limited["warningLines"][0][len("pact-dsh: PATCH_TRACKING_LIMITED "):]) == limited["patchDiagnostics"][0]
        assert limited["evaluatedKinds"] == [] and limited["envelopeDirectiveKinds"] == []
        assert expected_reason in f07["warningText"] and repair in f07["modelVisibleDenialText"]
    assert all(c["nativeNameAfter"] == "apply_patch" and c["nativeArgsUnchanged"] and c["nativeArgsStillOnlyPatch"] for c in cases.values())
    assert f07["logWarningText"] == "\n".join(cases[name]["warningLines"][0] for name in ("multi-add-two-targets", "single-delete", "move-and-update"))
    assert "PATCH_TRACKING_LIMITED" in f07["warningText"] and "multiple_targets" in f07["warningText"] and repair in f07["warningText"]
    # Shadow/off are separate real-worker controls. They are never refused, still
    # emit no fabricated tracked path, and carry an honest mode-labelled warning.
    scope = f07["enforcementScope"]
    assert "separately" in scope.lower() and "not refused" in scope.lower() and "shadow" in scope and "off" in scope
    unenforced = f07["nonEnforcedControls"]
    assert [case["name"] for case in unenforced] == ["limited-shadow", "limited-off"]
    for case, mode in zip(unenforced, ("shadow", "off")):
        assert case["guardMode"] == mode and case["purePlan"] == {"kind": "limited", "reason": "multiple_targets", "targetCount": 2}
        assert case["hostDecision"] == {"kind": "allow"} and case["hostDecisionKind"] == "allow" and case["hostDecisionKeys"] == ["kind"]
        assert set(case["normalizedInput"]) == {"patch"} and "file_path" not in case["normalizedInput"] and case["canonical"] == "Edit"
        expected_diag = {"code": "PATCH_TRACKING_LIMITED", "boundary": "tools/pre-execute", "native": "apply_patch",
                         "reason": "multiple_targets", "targetCount": 2, "worktreeGuardMode": mode}
        assert case["warnings"] == [expected_diag] and len(case["warningLines"]) == 1
        assert case["warningLines"][0].startswith("pact-dsh: PATCH_TRACKING_LIMITED {")
        assert json.loads(case["warningLines"][0][len("pact-dsh: PATCH_TRACKING_LIMITED "):]) == expected_diag
        assert "refused it before execution" not in case["warningLines"][0] and "worktree guard refused" not in case["warningLines"][0]
        assert case["evaluatedKinds"] == ["tool.pre"] and case["envelopeDirectiveKinds"] == ["silent"]
        assert case["nativeNameAfter"] == "apply_patch" and case["nativeArgsUnchanged"] and case["nativeArgsStillOnlyPatch"]
        assert case["warningLines"][0] in f07["warningText"]
    assert f07["shadowOffWarningText"] == "\n".join(case["warningLines"][0] for case in unenforced)
    assert f07["logWarningText"] not in f07["shadowOffWarningText"] and f07["modelVisibleDenialText"] not in f07["shadowOffWarningText"]
    assert f07["warningText"].index("Model-visible host denial reasons:") < f07["warningText"].index("Non-enforced (shadow/off) structured warnings")
    assert f07["workerWarnings"] == []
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


def test_boundary_rejects_fabricated_live_reachability_host_concludeTurn_and_bad_pinned_hashes(boundary_run):
    root, _ = boundary_run
    report = _json(root / "boundaries/host-contract-report.json")
    assert boundaries.validate_host_report(report, ROOT)["checks"]["f04"]
    fabricated = copy.deepcopy(report)
    fabricated["f04"]["reachability"]["livePactPluginContextJobsService"] = "observed-live"
    with pytest.raises(boundaries.BoundaryContractError, match="directly observed|must not be claimed|not-observed"):
        boundaries.validate_host_report(fabricated, ROOT)
    fabricated_steer = copy.deepcopy(report)
    fabricated_steer["f04"]["reachability"]["liveLlmTurnSteering"] = "observed-live"
    with pytest.raises(boundaries.BoundaryContractError):
        boundaries.validate_host_report(fabricated_steer, ROOT)
    grace = copy.deepcopy(report)
    grace["f05"]["calls"][4]["decision"]["concludeTurn"] = True
    with pytest.raises(boundaries.BoundaryContractError, match="strict deny keys"):
        boundaries.validate_host_report(grace, ROOT)
    early = copy.deepcopy(report)
    early["f05"]["calls"][1]["envelope"]["directives"].append({"kind": "turn_stop", "continue": False, "stop_reason": "forged"})
    with pytest.raises(boundaries.BoundaryContractError, match="earlier call 2 unexpectedly had turn_stop"):
        boundaries.validate_host_report(early, ROOT)
    partial = copy.deepcopy(report)
    partial["f07"]["cases"][2]["normalizedInput"] = {"file_path": "src/a.txt", "patch": "forged"}
    with pytest.raises(boundaries.BoundaryContractError, match="partial tracked path"):
        boundaries.validate_host_report(partial, ROOT)
    hidden_worker = copy.deepcopy(report)
    hidden_worker["f07"]["cases"][2]["evaluatedKinds"] = ["tool.pre"]
    with pytest.raises(boundaries.BoundaryContractError, match="still invoked worker/ask|still invoked the worker"):
        boundaries.validate_host_report(hidden_worker, ROOT)
    extra_deny_field = copy.deepcopy(report)
    extra_deny_field["f07"]["cases"][2]["hostDecision"]["concludeTurn"] = True
    with pytest.raises(boundaries.BoundaryContractError, match="strict host deny|host denial"):
        boundaries.validate_host_report(extra_deny_field, ROOT)
    no_guidance = copy.deepcopy(report)
    no_guidance["f07"]["cases"][2]["hostDecision"]["reason"] = "PATCH_TRACKING_LIMITED (multiple_targets)"
    with pytest.raises(boundaries.BoundaryContractError, match="repair guidance|denial"):
        boundaries.validate_host_report(no_guidance, ROOT)
    single_denied = copy.deepcopy(report)
    single_denied["f07"]["cases"][0]["hostDecision"] = {"kind": "deny", "reason": "forged deny"}
    with pytest.raises(boundaries.BoundaryContractError, match="host did not allow"):
        boundaries.validate_host_report(single_denied, ROOT)
    # Shadow/off controls are honest warnings, not enforcement. Reject fabricated
    # refusal, partial paths, mislabeled modes, enforcement wording or missing worker.
    shadow_refused = copy.deepcopy(report)
    shadow_refused["f07"]["nonEnforcedControls"][0]["hostDecision"] = {"kind": "deny", "reason": "forged refusal"}
    with pytest.raises(boundaries.BoundaryContractError, match="falsely refused under non-enforced mode"):
        boundaries.validate_host_report(shadow_refused, ROOT)
    shadow_partial = copy.deepcopy(report)
    shadow_partial["f07"]["nonEnforcedControls"][0]["normalizedInput"]["file_path"] = "src/a.txt"
    with pytest.raises(boundaries.BoundaryContractError, match="fabricated a partial tracked path"):
        boundaries.validate_host_report(shadow_partial, ROOT)
    shadow_mislabeled = copy.deepcopy(report)
    shadow_mislabeled["f07"]["nonEnforcedControls"][1]["warnings"][0]["worktreeGuardMode"] = "enforce"
    with pytest.raises(boundaries.BoundaryContractError, match="warning lacks honest guard mode"):
        boundaries.validate_host_report(shadow_mislabeled, ROOT)
    shadow_fake_enforcement = copy.deepcopy(report)
    shadow_fake_enforcement["f07"]["nonEnforcedControls"][0]["warningLines"][0] += " worktree guard refused it before execution"
    with pytest.raises(boundaries.BoundaryContractError, match="warning log falsely claims enforcement"):
        boundaries.validate_host_report(shadow_fake_enforcement, ROOT)
    shadow_hidden_worker = copy.deepcopy(report)
    shadow_hidden_worker["f07"]["nonEnforcedControls"][1]["evaluatedKinds"] = []
    with pytest.raises(boundaries.BoundaryContractError, match="did not reach the real worker boundary"):
        boundaries.validate_host_report(shadow_hidden_worker, ROOT)
    shadow_missing_warning = copy.deepcopy(report)
    shadow_missing_warning["f07"]["warningText"] = report["f07"]["warningText"].replace(report["f07"]["shadowOffWarningText"], "")
    with pytest.raises(boundaries.BoundaryContractError, match="warningText omitted shadow/off honest warnings"):
        boundaries.validate_host_report(shadow_missing_warning, ROOT)
    with pytest.raises(boundaries.BoundaryContractError, match="installed ASAR hash differs"):
        boundaries.validate_host_report(report, ROOT, expected_asar="0" * 64)
    wrong_report_host = copy.deepcopy(report)
    wrong_report_host["installedHost"]["asarSha256"] = "1" * 64
    with pytest.raises(boundaries.BoundaryContractError, match="report hash differs from actual"):
        boundaries.validate_host_report(wrong_report_host, ROOT)
    fake_warning = copy.deepcopy(report)
    fake_warning["d08"]["warnings"] = ["pact-dsh: claimed runtime warning"]
    with pytest.raises(boundaries.BoundaryContractError, match="runtime warning status changed"):
        boundaries.validate_host_report(fake_warning, ROOT)
    wrong_pinned = copy.deepcopy(report)
    wrong_pinned["pinned"]["sources"]["track_files.py"]["sha256"] = "0" * 64
    with pytest.raises(boundaries.BoundaryContractError, match="pinned source report hash mismatch"):
        boundaries.validate_host_report(wrong_pinned, ROOT)
    forged_expected = copy.deepcopy(report)
    forged_expected["pinned"]["sources"]["validate_handoff.py"]["sha256"] = hashlib.sha256((HOOKS / "validate_handoff.py").read_bytes()).hexdigest() + "0"
    with pytest.raises(boundaries.BoundaryContractError):
        boundaries.extract_pinned_contracts(HOOKS, forged_expected["pinned"])
    bad_hash = copy.deepcopy(report["installedHost"])
    bad_hash["sources"][boundaries.INSTALLED_PREFIX + "dsh-jobs/src/index.ts"]["sha256"] = "f" * 64
    with pytest.raises(boundaries.BoundaryContractError):
        boundaries.extract_installed_contracts(bad_hash)
    assert report["installedHost"]["sources"][boundaries.INSTALLED_PREFIX + "dsh-jobs/src/index.ts"]["sha256"] != "f" * 64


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
