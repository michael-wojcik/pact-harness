"""Tests for fresh runtime-witness evaluators and archive/audit runner.

The fixture executes the real Node adapter driver under the isolated probe
environment once per module; mutation tests then prove the predicates reject
wrong normalized payloads, token outcomes, thresholds, and host rendering.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT))
sys.path.insert(0, str(WT / "python" / "src"))
from tools.parity_evidence import receipts  # noqa: E402
from tools.parity_witnesses import runtime_witness_runner as rw  # noqa: E402


def _node(env):
    return shutil.which("node", path=env.get("PATH"))


@pytest.fixture(scope="module")
def traces():
    node = shutil.which("node")
    if not node:
        pytest.skip("node runtime required for runtime-witness tests")
    scratch = Path(tempfile.mkdtemp(prefix="rwt.", dir="/tmp")).resolve()
    receipts._make_scratch(scratch)
    env = receipts._probe_env(WT, scratch)
    out = {}
    try:
        for mode in ("f01", "d7"):
            proc = subprocess.run(
                [node, str(WT / "tools/parity_witnesses/runtime_witness_driver.mjs"), mode, str(scratch), str(WT)],
                cwd=str(WT), env=env, capture_output=True, text=True, timeout=180,
            )
            assert proc.returncode == 0, proc.stderr[-3000:]
            out[mode] = json.loads(proc.stdout)
        yield out
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _arm(trace, name):
    return next(a for a in trace["arms"] if a["arm"] == name)


def test_token_roles_and_strict_decision_helpers():
    base = "merge-authorized-100-abcd"
    assert rw.roles(["/x/" + base, "/x/" + base + ".use-1", "/x/" + base + ".consumed"]) == ["base", "consumed", "use-1"]
    assert rw.roles(["/x/" + base + ".use-12"]) == ["use-12"]
    assert rw.roles(["/x/" + base + ".unexpected"]) == ["unrecognized:" + base + ".unexpected"]
    assert rw.active_token(["base", "use-1"]) is True
    assert rw.active_token(["consumed", "use-1"]) is False
    assert rw.strict_decision({"kind": "__next__"}) == "next"
    assert rw.strict_decision({"kind": "deny", "reason": "pinned"}) == "deny"
    assert rw.strict_decision({"kind": "deny", "reason": "pinned", "continue": False}) == "invalid"
    assert rw.strict_decision({"kind": "deny", "reason": ""}) == "invalid"
    assert rw.strict_decision({"kind": "allow"}) == "invalid"
    assert rw.strict_decision(None) == "invalid"


def test_fingerprint_changes_reports_changed_added_and_removed_paths():
    def entry(path, sha, mode="0o644"):
        return {"path": path, "kind": "file", "mode": mode, "sha256": sha}
    before = {"files": [entry("same.py", "a"), entry("edited.js", "old"), entry("removed.py", "r"), entry("mode.sh", "m", "0o644")]}
    after = {"files": [entry("same.py", "a"), entry("edited.js", "new"), entry("added.mjs", "n"), entry("mode.sh", "m", "0o755")]}
    assert rw.fingerprint_changes(before, after) == ["added.mjs", "edited.js", "mode.sh", "removed.py"]
    assert rw.fingerprint_changes(before, before) == []


def test_f01_fresh_real_bridge_arm_matrix_all_pass(traces):
    preds, observed = rw.evaluate_f01(traces["f01"])
    assert [k for k, v in preds.items() if not v] == []
    assert len(preds) == 379
    assert observed["allPredicatesPassed"] is True
    assert observed["failedPredicates"] == []
    assert [a["arm"] for a in observed["arms"]] == rw.ARM_ORDER
    by_name = {a["arm"]: a for a in observed["arms"]}
    assert "base" not in by_name["native-success-retires"]["tokensByStage"]["afterPost"]
    assert "base" not in by_name["compound-merge-success-notify-failure-retires"]["tokensByStage"]["afterPost"]
    for name in ("conflict-failed-call-keeps-token", "known-interruption-keeps-token", "unknown-interruption-fails-closed-keeps-token", "background-terminal-send-keeps-token", "promoted-terminal-send-keeps-token"):
        assert "base" in by_name[name]["tokensByStage"]["afterPost"]
        assert by_name[name]["tokensByStage"]["afterNextPre"] == ["consumed", "use-1", "use-2"]
    assert all(v == [] for v in by_name["negative-ask-cancel-does-not-mint"]["tokensByStage"].values())
    assert rw.NORMALIZED_EXPECT["unknown-interruption-fails-closed-keeps-token"]["is_interrupt"] is None
    assert rw.NORMALIZED_EXPECT["compound-merge-success-notify-failure-retires"]["is_interrupt"] is False


def test_f01_rejects_unnormalized_native_success_shape(traces):
    bad = copy.deepcopy(traces["f01"])
    call = _arm(bad, "native-success-retires")["calls"][3]
    call["events"][0]["tool"]["result"] = {"value": {"stdout": rw.OK_LINE, "stderr": "", "exitCode": 0}}
    preds, observed = rw.evaluate_f01(bad)
    assert preds["f01.native-success-retires.normalized_event_payload_exact"] is False
    assert observed["allPredicatesPassed"] is False


def test_f01_rejects_wrong_failure_interrupt_classification(traces):
    bad = copy.deepcopy(traces["f01"])
    a2 = _arm(bad, "compound-merge-success-notify-failure-retires")["calls"][3]
    a2["events"][0]["tool"]["error"]["is_interrupt"] = True
    preds, _ = rw.evaluate_f01(bad)
    assert preds["f01.compound-merge-success-notify-failure-retires.normalized_event_payload_exact"] is False
    bad2 = copy.deepcopy(traces["f01"])
    a5 = _arm(bad2, "unknown-interruption-fails-closed-keeps-token")["calls"][3]
    a5["events"][0]["tool"]["error"]["is_interrupt"] = True
    preds2, _ = rw.evaluate_f01(bad2)
    assert preds2["f01.unknown-interruption-fails-closed-keeps-token.normalized_event_payload_exact"] is False


def test_f01_rejects_wrongful_retirement_for_conflict_and_interruption(traces):
    for name in ("conflict-failed-call-keeps-token", "known-interruption-keeps-token", "unknown-interruption-fails-closed-keeps-token", "background-terminal-send-keeps-token", "promoted-terminal-send-keeps-token"):
        bad = copy.deepcopy(traces["f01"])
        arm = _arm(bad, name)
        base = next(p for p in arm["tokens"]["afterPost"] if not p.endswith(".use-1"))
        arm["tokens"]["afterPost"] = [base + ".consumed", base + ".use-1"]
        preds, _ = rw.evaluate_f01(bad)
        assert preds[f"f01.{name}.token_retired_iff_expected_after_post"] is False, name
        assert preds[f"f01.{name}.active_after_post_matches_expectation"] is False, name


def test_f01_rejects_missing_negative_control_arm(traces):
    bad = copy.deepcopy(traces["f01"])
    bad["arms"] = [a for a in bad["arms"] if a["arm"] != "negative-unormalized-signal-present-keeps-token"]
    preds, observed = rw.evaluate_f01(bad)
    assert preds["f01.structure.arm_order"] is False
    assert observed["allPredicatesPassed"] is False


def test_d7_fresh_real_bridge_threshold_and_rendering_all_pass(traces):
    preds, observed = rw.evaluate_d7(traces["d7"])
    assert [k for k, v in preds.items() if not v] == []
    assert len(preds) == 209
    assert observed["allPredicatesPassed"] is True
    assert observed["enforceReturned"] == ["__next__", "__next__", "deny", "deny", "deny", "deny"]
    assert observed["shadowReturned"] == ["__next__"] * 6
    assert observed["pinnedStopReasonLength"] == 1265
    assert observed["scenarios"]["enforce"]["stateSequence"] == [[1, False], [2, False], [3, True], [4, True], [5, True], [5, True]]
    assert observed["scenarios"]["shadow"]["stateSequence"] == observed["scenarios"]["enforce"]["stateSequence"]


def test_d7_rejects_early_turn_stop_at_call4(traces):
    bad = copy.deepcopy(traces["d7"])
    c4 = bad["scenarios"]["enforce"]["calls"][3]
    c5 = bad["scenarios"]["enforce"]["calls"][4]
    c4["evaluations"][0]["v"] = 2
    c4["evaluations"][0]["directives"].append(copy.deepcopy(c5["evaluations"][0]["directives"][-1]))
    preds, _ = rw.evaluate_d7(bad)
    assert preds["d7.enforce.call4.no_turn_stop_before_fifth_call"] is False
    assert preds["d7.enforce.call4.envelope_v1_v2_exact"] is False


def test_d7_rejects_missing_or_tampered_guidance_and_extra_host_fields(traces):
    bad = copy.deepcopy(traces["d7"])
    c5 = bad["scenarios"]["enforce"]["calls"][4]
    pinned = next(d for d in c5["evaluations"][0]["directives"] if d.get("rule") == "acceptance_stall_launcher")["reason"]
    c5["result"] = {"kind": "deny", "reason": pinned}
    preds, _ = rw.evaluate_d7(bad)
    assert preds["d7.enforce.call5.enforced_deny_with_exact_stop_guidance_only"] is False

    bad2 = copy.deepcopy(traces["d7"])
    c5 = bad2["scenarios"]["enforce"]["calls"][4]
    c5["result"]["continue"] = False
    preds2, _ = rw.evaluate_d7(bad2)
    assert preds2["d7.enforce.call5.no_unsupported_host_decision_fields"] is False
    assert preds2["d7.enforce.call5.returned_shape_strict"] is False
    assert preds2["d7.enforce.call5.enforced_deny_with_exact_stop_guidance_only"] is False


def test_d7_rejects_invalid_turn_stop_continue_or_reason(traces):
    bad = copy.deepcopy(traces["d7"])
    turn = next(d for d in bad["scenarios"]["enforce"]["calls"][4]["evaluations"][0]["directives"] if d.get("kind") == "turn_stop")
    turn["continue"] = True
    preds, _ = rw.evaluate_d7(bad)
    assert preds["d7.enforce.call5.exactly_one_valid_v2_turn_stop"] is False
    assert preds["d7.cross.call5.same_turn_stop_intent_in_both_modes"] is False

    bad2 = copy.deepcopy(traces["d7"])
    turn2 = next(d for d in bad2["scenarios"]["enforce"]["calls"][4]["evaluations"][0]["directives"] if d.get("kind") == "turn_stop")
    turn2["stop_reason"] = "tampered reason"
    preds2, _ = rw.evaluate_d7(bad2)
    assert preds2["d7.enforce.call5.exactly_one_valid_v2_turn_stop"] is False
    assert preds2["d7.enforce.call5.enforced_deny_with_exact_stop_guidance_only"] is False


def test_d7_rejects_shadow_steering_and_false_shadow_log(traces):
    bad = copy.deepcopy(traces["d7"])
    c5 = bad["scenarios"]["shadow"]["calls"][4]
    c5["result"] = {"kind": "deny", "reason": "must never steer in shadow"}
    preds, observed = rw.evaluate_d7(bad)
    assert preds["d7.shadow.call5.shadow_never_blocks_or_steers"] is False
    assert observed["allPredicatesPassed"] is False

    bad2 = copy.deepcopy(traces["d7"])
    logs = bad2["scenarios"]["shadow"]["calls"][4]["logs"]
    tlog = next(l for l in logs if l["message"].startswith(rw.TURN_LOG_PREFIX))
    payload = json.loads(tlog["message"][len(rw.TURN_LOG_PREFIX):])
    payload["shadowed"] = False
    tlog["message"] = rw.TURN_LOG_PREFIX + json.dumps(payload)
    preds2, _ = rw.evaluate_d7(bad2)
    assert preds2["d7.shadow.call5.shadow_logs_intent_as_shadowed"] is False


def test_d7_rejects_wrong_stall_threshold_or_state(traces):
    bad = copy.deepcopy(traces["d7"])
    c3 = bad["scenarios"]["enforce"]["calls"][2]
    c3["stallAfter"]["count"] = 2
    c3["stateAfter"]["pact-orchestrator"]["acceptance_stall"]["count"] = 2
    preds, _ = rw.evaluate_d7(bad)
    assert preds["d7.enforce.call3.stall_state_persisted"] is False
    assert preds["d7.enforce.call3.stateAfter_matches_observed"] is False
    assert preds["d7.cross.enforce_state_sequence_exact"] is False

    bad2 = copy.deepcopy(traces["d7"])
    bad2["scenarios"]["shadow"]["calls"][1]["stateBefore"] = {"wrong": True}
    preds2, _ = rw.evaluate_d7(bad2)
    assert preds2["d7.shadow.call2.state_sequence_continues_from_previous"] is False


def test_runner_archives_and_audits_fresh_receipts_end_to_end():
    if not shutil.which("node"):
        pytest.skip("node runtime required for runtime-witness runner test")
    root = Path(tempfile.mkdtemp(prefix="rwe.", dir="/tmp")).resolve()
    try:
        proc = subprocess.run(
            [sys.executable, str(WT / "tools/parity_witnesses/runtime_witness_runner.py"), "--worktree", str(WT), "--evidence-root", str(root), "--tag", "PYTEST"],
            cwd=str(WT), capture_output=True, text=True, timeout=240,
        )
        assert proc.returncode == 0, (proc.stdout[-3000:] + "\n" + proc.stderr[-3000:])
        audit = json.loads((root / "audit.json").read_text())
        assert audit["pass"] is True
        assert audit["receiptsAudited"] == 2
        summary = json.loads(proc.stdout[proc.stdout.rindex("{\n  \"evidenceRoot\""):])
        assert summary["audit"]["pass"] is True
        assert all(r["comparison"] == "match" and r["failed"] == [] for r in summary["receipts"])
        for suffix in ("EV-RUNTIME-F01-ARMS-PYTEST", "EV-RUNTIME-D7-CALLS-PYTEST"):
            path = root / "receipts" / (suffix + ".json")
            rec = json.loads(path.read_text())
            assert rec["receiptId"] == suffix
            assert rec["comparison"]["result"] == "match"
            script = root / rec["script"]["archivePath"]
            assert script.exists()
            assert (script.stat().st_mode & 0o777) == 0o444
            assert rw.sha_bytes(script.read_bytes()) == rec["script"]["sha256"]
            for raw in rec["rawArtifacts"]:
                p = root / raw["path"]
                assert p.exists() and rw.sha_bytes(p.read_bytes()) == raw["sha256"] and p.stat().st_size == raw["bytes"]
    finally:
        shutil.rmtree(root, ignore_errors=True)
