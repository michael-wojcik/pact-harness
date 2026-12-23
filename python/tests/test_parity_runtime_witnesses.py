"""Tests for fresh runtime-witness evaluators and archive/audit runner.

The fixture executes the real Node adapter driver under the isolated probe
environment once per module; mutation tests then prove the predicates reject
wrong normalized payloads, token outcomes, thresholds, and host rendering.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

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
        # The F-RC-01 discriminating control imports only this scratch copy of the
        # reviewed pre-fix tools.js blob; the worktree adapter is never modified.
        old_blob = subprocess.run(
            ["git", "show", f"{rw.LEGACY_TOOLS_COMMIT}:{rw.LEGACY_TOOLS_PATH}"],
            cwd=str(WT), capture_output=True, timeout=30,
        )
        assert old_blob.returncode == 0, old_blob.stderr[-500:]
        assert rw.sha_bytes(old_blob.stdout) == rw.LEGACY_TOOLS_SHA256
        old_copy = scratch / "archived_old_tools_d5ae.mjs"
        old_copy.write_bytes(old_blob.stdout)
        old_copy.chmod(0o644)
        for mode in ("f01", "d7"):
            argv = [node, str(WT / "tools/parity_witnesses/runtime_witness_driver.mjs"), mode, str(scratch), str(WT)]
            if mode == "f01":
                argv.append(str(old_copy))
            outcome = rw.supervise_process(
                argv, cwd=str(WT), env=env, relay_stderr=False,
                inactivity_s=rw.DEFAULT_INACTIVITY_TIMEOUT_S, hard_ceiling_s=rw.DEFAULT_HARD_CEILING_S,
            )
            assert outcome["status"] == "ok", (outcome["status"], outcome["timeoutReason"], outcome["termination"], outcome["diagnosticTails"]["stderrText"][-3000:])
            assert outcome["returncode"] == 0, outcome["diagnosticTails"]["stderrText"][-3000:]
            assert outcome["progressEventCount"] > 0 and outcome["termination"]["readersJoined"] is True
            out[mode] = json.loads(outcome["stdout"].decode("utf-8"))
            out[mode + "_watchdog"] = rw.watchdog_diagnostic(outcome, mode)
        yield out
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _arm(trace, name):
    return next(a for a in trace["arms"] if a["arm"] == name)


_MISSING = object()


def _turn_stop_from_call(call):
    stops = [d for d in call["evaluations"][0]["directives"] if isinstance(d, dict) and d.get("kind") == "turn_stop"]
    assert len(stops) == 1
    return stops[0]


def _mutate_gate(mapping, gate):
    if gate is _MISSING:
        mapping.pop("gate", None)
    else:
        mapping["gate"] = gate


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


def _expected_f01_predicate_count():
    """Derive the reviewed F-01 predicate total from the declared arm order.

    The evaluator emits 2 structure predicates, 25 archived-normalizer control
    predicates, and per-arm predicates. Most arms contribute 29. The explicit
    per-arm overrides below capture the extra retirement/terminal predicates
    and the fewer checks in typed-failure and cancel-control arms; an unknown
    arm name cannot silently inherit the default.
    """
    per_arm = {name: 29 for name in rw.ARM_ORDER}
    per_arm.update({
        "compound-merge-success-notify-failure-retires": 28,
        "conflict-failed-call-keeps-token": 28,
        "unrelated-failed-call-keeps-token": 33,
        "known-interruption-keeps-token": 28,
        "unknown-interruption-fails-closed-keeps-token": 28,
        "foreground-terminal-send-retires": 30,
        "negative-terminal-submit-false-keeps-token": 30,
        "negative-ask-cancel-does-not-mint": 18,
    })
    assert set(per_arm) == set(rw.ARM_ORDER)
    return 2 + 25 + sum(per_arm.values())


def test_f01_fresh_real_bridge_arm_matrix_all_pass(traces):
    preds, observed = rw.evaluate_f01(traces["f01"])
    assert [k for k, v in preds.items() if not v] == []
    assert len(preds) == _expected_f01_predicate_count()
    assert observed["allPredicatesPassed"] is True
    assert observed["failedPredicates"] == []
    assert [a["arm"] for a in observed["arms"]] == rw.ARM_ORDER
    assert len(observed["arms"]) == len(rw.ARM_ORDER) == 27
    by_name = {a["arm"]: a for a in observed["arms"]}
    # F-RC-01: the successful native arm must carry the real installed foreground
    # DTO shape in rawPostResult, while the normalized event payload is flat.
    native = by_name["native-foreground-dto-success-retires"]
    raw_dto = native["rawNativePostResult"]["value"]
    assert native["rawNativePostResult"] == native["expectedRawNativePostResult"]
    assert raw_dto == native["rawNativePostResult"]["value"]
    assert set(raw_dto) == {"kind", "cwd", "exitCode", "signal", "timedOut", "aborted", "timeoutMs", "stdout", "stderr"}
    assert raw_dto["kind"] == "foreground" and raw_dto["cwd"].endswith("/project")
    assert raw_dto["exitCode"] == 0 and raw_dto["signal"] is None
    assert raw_dto["timedOut"] is False and raw_dto["aborted"] is False
    assert raw_dto["stdout"] == {"text": rw.OK_LINE, "truncated": False}
    assert raw_dto["stderr"] == {"text": "", "truncated": False}
    assert native["calls"][3]["normalizedToolPayload"] == {"stdout": rw.OK_LINE, "stderr": "", "interrupted": False}
    assert "base" not in native["tokensByStage"]["afterPost"]
    assert native["tokensByStage"]["afterPost"] == ["consumed", "use-1"]
    ask_native = by_name["ask-user-question-positive-mint-control"]
    assert ask_native["rawNativePostResult"] == ask_native["expectedRawNativePostResult"]
    assert ask_native["rawNativePostResult"]["value"]["kind"] == "foreground"
    assert ask_native["calls"][3]["normalizedToolPayload"] == {"stdout": rw.OK_LINE, "stderr": "", "interrupted": False}
    # Round-8 U1/UA projection contract: the native/model-facing fixture uses
    # the authoritative rc.4 snake_case `multi_select: false`. The hook-facing
    # normalized question preserves that field and adds the projected
    # `multiSelect: false` on a fresh record; both exact fields must reach the
    # real worker event. Native-input immutability is checked separately below
    # against the actual normalizer.
    ask_arm = _arm(traces["f01"], "ask-user-question-positive-mint-control")
    question = ask_arm["calls"][1]["events"][0]["tool"]["input"]["questions"][0]
    assert question["multi_select"] is False and question["multiSelect"] is False
    # rc.4 installed terminal foreground DTO has five required fields; the raw
    # fixture is exact, while the real normalizer emits only flat Bash shape.
    terminal = by_name["foreground-terminal-send-retires"]
    raw_terminal = terminal["rawNativePostResult"]["value"]
    expected_terminal = rw.terminal_foreground_dto()
    assert raw_terminal == expected_terminal
    assert terminal["rawNativePostResult"] == terminal["expectedRawNativePostResult"]
    assert set(expected_terminal) == {"kind", "viewport", "waitReason", "sessionStatus", "truncated"}
    assert expected_terminal["waitReason"] == "session_exit"
    assert expected_terminal["sessionStatus"] == {"kind": "exited", "exitCode": 0, "signal": None}
    assert expected_terminal["truncated"] is False
    assert terminal["calls"][3]["normalizedToolPayload"] == {"stdout": rw.OK_LINE + "\r\n[exit 0]", "stderr": "", "interrupted": False}
    assert terminal["tokensByStage"]["afterPost"] == ["consumed", "use-1"]
    assert preds["f01.foreground-terminal-send-retires.terminal_submit_omitted_defaults_to_submitted"] is True
    terminal_input = _arm(traces["f01"], "foreground-terminal-send-retires")["calls"][3]["events"][0]["tool"]["input"]
    assert "submit" not in terminal_input
    assert terminal_input["text"] == rw.MERGE_COMMAND and terminal_input["command"] == rw.MERGE_COMMAND
    # Installed rc.4 terminal_send emits foreground or background only, never
    # promoted: rc.4 promoted is a bash/pwsh foreground-timeout tool-output
    # kind, not a JobStatus or terminal_send output kind. This arm is explicitly
    # a synthetic unknown-kind negative, distinct from a valid rc.4 bash/pwsh
    # promoted DTO (which requires cwd and timeoutMs), not a native-shape claim.
    promoted = by_name["promoted-terminal-send-keeps-token"]
    assert promoted["rawNativePostResult"] == {"value": {"kind": "promoted", "jobId": "job-42", "output": ""}}
    assert promoted["calls"][3]["normalizedToolPayload"] == {"value": {"kind": "promoted", "jobId": "job-42", "output": ""}}
    assert "base" not in by_name["compound-merge-success-notify-failure-retires"]["tokensByStage"]["afterPost"]
    for name in ("conflict-failed-call-keeps-token", "known-interruption-keeps-token", "unknown-interruption-fails-closed-keeps-token", "background-terminal-send-keeps-token", "promoted-terminal-send-keeps-token", *rw.UNCERTAIN_TERMINAL_ARMS, *rw.NEGATIVE_DTO_ARMS):
        assert "base" in by_name[name]["tokensByStage"]["afterPost"], name
        assert by_name[name]["tokensByStage"]["afterNextPre"] == ["consumed", "use-1", "use-2"], name
    unrelated = by_name["unrelated-failed-call-keeps-token"]
    assert unrelated["tokensByStage"]["afterPost"] == ["base"]
    assert unrelated["tokensByStage"]["afterNextPre"] == ["base", "use-1"]
    assert unrelated["calls"][3]["normalizedToolPayload"]["is_interrupt"] is False
    assert all(v == [] for v in by_name["negative-ask-cancel-does-not-mint"]["tokensByStage"].values())
    assert rw.NORMALIZED_EXPECT["unknown-interruption-fails-closed-keeps-token"]["is_interrupt"] is None
    assert rw.NORMALIZED_EXPECT["compound-merge-success-notify-failure-retires"]["is_interrupt"] is False
    # Each negative DTO arm must retain the real mutated native DTO wrapped as {value:...}.
    for name in rw.NEGATIVE_DTO_ARMS:
        arm = by_name[name]
        raw = arm["rawNativePostResult"]["value"]
        assert arm["calls"][3]["normalizedToolPayload"] == {"value": raw}, name
        assert arm["calls"][3]["expectedNormalizedToolPayload"] == {"value": raw}, name
        assert "base" in arm["tokensByStage"]["afterPost"], name
    # Round-4: success-looking terminal viewports are not affirmative completion
    # for these seven uncertain/failed/submit:false/contradictory outcomes. Each
    # raw fixture is exact, stays wrapped as {value:raw}, and keeps the token.
    for name in rw.UNCERTAIN_TERMINAL_ARMS:
        arm = by_name[name]
        raw = arm["rawNativePostResult"]["value"]
        assert raw == rw.uncertain_terminal_dto(name), name
        assert arm["rawNativePostResult"] == arm["expectedRawNativePostResult"], name
        assert arm["calls"][3]["normalizedToolPayload"] == {"value": raw}, name
        assert arm["calls"][3]["expectedNormalizedToolPayload"] == {"value": raw}, name
        assert arm["tokensByStage"]["afterPost"] == ["base", "use-1"], name
        assert preds[f"f01.{name}.terminal_uncertain_not_unwrapped"] is True, name
        assert preds[f"f01.{name}.normalized_event_payload_exact"] is True, name
        assert preds[f"f01.{name}.token_retired_iff_expected_after_post"] is True, name
    submit_false_name = "negative-terminal-submit-false-keeps-token"
    assert preds[f"f01.{submit_false_name}.terminal_submit_false_input_preserved"] is True
    submit_false_input = _arm(traces["f01"], submit_false_name)["calls"][3]["events"][0]["tool"]["input"]
    assert submit_false_input["submit"] is False
    assert submit_false_input["text"] == rw.MERGE_COMMAND and submit_false_input["command"] == rw.MERGE_COMMAND
    # The archived old normalizer control shows a real pinned downstream consequence.
    legacy = observed["legacyNormalizerControl"]
    assert legacy["oldNormalizerLoadedSha256"] == rw.LEGACY_TOOLS_SHA256
    assert legacy["nativeResult"] == raw_dto | {"cwd": legacy["nativeResult"]["cwd"]}
    assert legacy["currentNormalizerOnSameDto"] == {"stdout": rw.OK_LINE, "stderr": "", "interrupted": False}
    assert legacy["oldNormalizedOutput"] == {"value": legacy["nativeResult"]}
    assert legacy["eventSentToWorker"]["tool"]["result"] == legacy["oldNormalizedOutput"]
    assert legacy["tokensByStage"]["afterLegacyPost"] == ["base", "use-1"]
    assert legacy["tokensByStage"]["afterNextPre"] == ["consumed", "use-1", "use-2"]


def test_ask_user_question_projection_is_hook_facing_and_leaves_raw_native_untouched():
    # Normalized worker input is hook-facing, not the raw/model-facing native
    # arguments. Exercise the actual adapter normalizer with the exact native
    # fixture used by the positive bridge arm: the input stays snake_case-only
    # and unmutated, while a distinct hook-facing record carries both the
    # authoritative snake_case field and the projected camelCase boolean.
    node = shutil.which("node")
    if not node:
        pytest.skip("node runtime required for runtime-witness tests")
    raw_args = {
        "questions": [{
            "id": "merge-confirm",
            "question": "Confirm merge of PR #42 to main?",
            "header": "Merge",
            "options": [
                {"label": "Yes, merge", "description": "Run `gh pr merge 42 --squash`"},
                {"label": "Cancel", "description": "Abort the merge"},
            ],
            "multi_select": False,
        }]
    }
    tools_path = WT / "adapters" / "dsh" / "lib" / "tools.js"
    script = (
        "import { pathToFileURL } from 'node:url';\n"
        "import { readFileSync } from 'node:fs';\n"
        f"const tools = await import(pathToFileURL({json.dumps(str(tools_path))}).href);\n"
        "const raw = JSON.parse(readFileSync(0, 'utf8')).rawArgs;\n"
        "const normalized = tools.normalizeArguments('AskUserQuestion', raw, 'ask_user_question');\n"
        "process.stdout.write(JSON.stringify({rawAfter: raw, normalized, "
        "freshQuestionRecord: normalized.questions[0] !== raw.questions[0]}));\n"
    )
    probe = subprocess.run(
        [node, "--input-type=module", "--eval", script],
        input=json.dumps({"rawArgs": raw_args}),
        capture_output=True, text=True, timeout=30,
    )
    assert probe.returncode == 0, probe.stderr[-2000:]
    observed = json.loads(probe.stdout)
    assert observed["rawAfter"] == raw_args
    assert observed["rawAfter"]["questions"][0]["multi_select"] is False
    assert "multiSelect" not in observed["rawAfter"]["questions"][0]
    assert observed["freshQuestionRecord"] is True
    hook_question = observed["normalized"]["questions"][0]
    assert hook_question == raw_args["questions"][0] | {"multiSelect": False}
    assert hook_question["multi_select"] is False and hook_question["multiSelect"] is False


def test_f01_rejects_unnormalized_native_success_shape(traces):
    # Simulate pre-FRC-01 behavior: the real foreground DTO leaks through wrapped
    # as {value:DTO} instead of becoming the flat hook-facing result.
    bad = copy.deepcopy(traces["f01"])
    arm = _arm(bad, "native-foreground-dto-success-retires")
    dto = copy.deepcopy(arm["rawPostResult"]["value"])
    arm["calls"][3]["events"][0]["tool"]["result"] = {"value": dto}
    preds, observed = rw.evaluate_f01(bad)
    assert preds["f01.native-foreground-dto-success-retires.normalized_event_payload_exact"] is False
    assert observed["allPredicatesPassed"] is False


def test_f01_rejects_wrong_or_stale_native_fixture(traces):
    bad = copy.deepcopy(traces["f01"])
    arm = _arm(bad, "native-foreground-dto-success-retires")
    arm["rawPostResult"]["value"]["kind"] = "background"
    arm["calls"][3]["events"][0]["tool"]["result"] = {"stdout": rw.OK_LINE, "stderr": "", "interrupted": False}
    preds, _ = rw.evaluate_f01(bad)
    assert preds["f01.native-foreground-dto-success-retires.raw_native_post_result_exact"] is False


def test_f01_rejects_incomplete_stale_terminal_fixture(traces):
    # An earlier fixture carried only {kind,viewport}; rc.4 requires all five
    # fields. Even if the normalized payload were right, the receipt predicate
    # must reject the stale raw fixture.
    for missing in ("waitReason", "sessionStatus", "truncated"):
        bad = copy.deepcopy(traces["f01"])
        arm = _arm(bad, "foreground-terminal-send-retires")
        del arm["rawPostResult"]["value"][missing]
        preds, observed = rw.evaluate_f01(bad)
        assert preds["f01.foreground-terminal-send-retires.raw_native_post_result_exact"] is False, missing
        assert observed["allPredicatesPassed"] is False, missing


def test_f01_rejects_non_affirmative_terminal_fixture_used_as_success(traces):
    # A running, timed-out, failed, signaled, or contradictory terminal result is
    # stale/wrong for the affirmative arm even when its viewport looks like a
    # successful merge and the normalized flat result would otherwise match.
    for stale_name in (
        "negative-terminal-exited-nonzero-keeps-token",
        "negative-terminal-running-inferred-idle-keeps-token",
        "negative-terminal-timeout-running-keeps-token",
        "negative-terminal-timeout-exited-zero-keeps-token",
        "negative-terminal-nonnull-signal-keeps-token",
        "negative-terminal-exited-running-contradiction-keeps-token",
    ):
        bad = copy.deepcopy(traces["f01"])
        arm = _arm(bad, "foreground-terminal-send-retires")
        arm["rawPostResult"]["value"] = copy.deepcopy(rw.uncertain_terminal_dto(stale_name))
        preds, observed = rw.evaluate_f01(bad)
        assert preds["f01.foreground-terminal-send-retires.raw_native_post_result_exact"] is False, stale_name
        assert observed["allPredicatesPassed"] is False, stale_name


def test_f01_rejects_uncertain_terminal_unwrapped_or_input_tampering(traces):
    # Flattening any uncertain terminal result would falsely retire the real
    # pinned approval token; the exact raw/wrapped checks must reject it.
    for name in rw.UNCERTAIN_TERMINAL_ARMS:
        bad = copy.deepcopy(traces["f01"])
        arm = _arm(bad, name)
        arm["calls"][3]["events"][0]["tool"]["result"] = {"stdout": rw.OK_LINE + "\r\n[exit 0]", "stderr": "", "interrupted": False}
        preds, observed = rw.evaluate_f01(bad)
        assert preds[f"f01.{name}.normalized_event_payload_exact"] is False, name
        assert preds[f"f01.{name}.terminal_uncertain_not_unwrapped"] is False, name
        assert observed["allPredicatesPassed"] is False, name
    # Explicit submit:false remains non-submitting even with the exited-zero
    # completion DTO; changing just the real worker input must fail the witness.
    bad = copy.deepcopy(traces["f01"])
    submit_false_name = "negative-terminal-submit-false-keeps-token"
    arm = _arm(bad, submit_false_name)
    arm["calls"][3]["events"][0]["tool"]["input"]["submit"] = True
    preds, observed = rw.evaluate_f01(bad)
    assert preds[f"f01.{submit_false_name}.terminal_submit_false_input_preserved"] is False
    assert observed["allPredicatesPassed"] is False
    # Omission defaults to host submission, but an explicit false on the
    # affirmative arm contradicts the submitted-input fixture.
    bad2 = copy.deepcopy(traces["f01"])
    arm2 = _arm(bad2, "foreground-terminal-send-retires")
    arm2["calls"][3]["events"][0]["tool"]["input"]["submit"] = False
    preds2, observed2 = rw.evaluate_f01(bad2)
    assert preds2["f01.foreground-terminal-send-retires.terminal_submit_omitted_defaults_to_submitted"] is False
    assert observed2["allPredicatesPassed"] is False


def test_f01_rejects_any_negative_dto_mutated_into_flat_success(traces):
    for name in rw.NEGATIVE_DTO_ARMS:
        bad = copy.deepcopy(traces["f01"])
        arm = _arm(bad, name)
        arm["calls"][3]["events"][0]["tool"]["result"] = {"stdout": rw.OK_LINE, "stderr": "", "interrupted": False}
        preds, observed = rw.evaluate_f01(bad)
        assert preds[f"f01.{name}.normalized_event_payload_exact"] is False, name
        assert observed["allPredicatesPassed"] is False, name


def test_f01_archived_d5ae_control_discriminates_and_rejects_tampering(traces):
    good = copy.deepcopy(traces["f01"])
    preds, observed = rw.evaluate_f01(good)
    assert observed["allPredicatesPassed"] is True
    assert sum(k.startswith("f01.legacy_control.") for k in preds) == 25
    # A witness that claimed the old module flattened the DTO must fail.
    bad = copy.deepcopy(good)
    legacy = bad["legacyNormalizerControl"]
    legacy["oldNormalizedOutput"] = {"stdout": rw.OK_LINE, "stderr": "", "interrupted": False}
    preds, _ = rw.evaluate_f01(bad)
    assert preds["f01.legacy_control.old_normalizer_wraps_same_dto"] is False
    assert preds["f01.legacy_control.old_vs_current_output_discriminates"] is False
    assert preds["f01.legacy_control.worker_event_carries_old_wrapped_output"] is False
    # A witness that claimed the old normalizer retired the token must fail.
    bad2 = copy.deepcopy(good)
    legacy2 = bad2["legacyNormalizerControl"]
    paths = legacy2["tokens"]["afterLegacyPost"]
    base = next(p for p in paths if not p.endswith(".use-1"))
    legacy2["tokens"]["afterLegacyPost"] = [base + ".consumed", base + ".use-1"]
    preds2, _ = rw.evaluate_f01(bad2)
    assert preds2["f01.legacy_control.old_d5ae_normalizer_fails_to_retire_token"] is False
    # Dropping the archived control altogether must also fail.
    bad3 = copy.deepcopy(good)
    del bad3["legacyNormalizerControl"]
    preds3, observed3 = rw.evaluate_f01(bad3)
    assert preds3["f01.legacy_control.present"] is False
    assert observed3["allPredicatesPassed"] is False


def test_f01_rejects_wrongful_retirement_after_unrelated_failed_call(traces):
    bad = copy.deepcopy(traces["f01"])
    arm = _arm(bad, rw.UNRELATED_ARM)
    base = arm["tokens"]["afterPost"][0]
    arm["tokens"]["afterPost"] = [base + ".consumed", base + ".use-1"]
    preds, observed = rw.evaluate_f01(bad)
    assert preds[f"f01.{rw.UNRELATED_ARM}.token_kept_unchanged_after_unrelated_failure"] is False
    assert preds[f"f01.{rw.UNRELATED_ARM}.token_active_after_post"] is False
    assert preds[f"f01.{rw.UNRELATED_ARM}.no_consumed_token_any_stage"] is False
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
    for name in ("conflict-failed-call-keeps-token", "known-interruption-keeps-token", "unknown-interruption-fails-closed-keeps-token", "background-terminal-send-keeps-token", "promoted-terminal-send-keeps-token", *rw.UNCERTAIN_TERMINAL_ARMS, *rw.NEGATIVE_DTO_ARMS):
        bad = copy.deepcopy(traces["f01"])
        arm = _arm(bad, name)
        base = next(p for p in arm["tokens"]["afterPost"] if not p.endswith(".use-1"))
        arm["tokens"]["afterPost"] = [base + ".consumed", base + ".use-1"]
        preds, _ = rw.evaluate_f01(bad)
        assert preds[f"f01.{name}.token_retired_iff_expected_after_post"] is False, name
        assert preds[f"f01.{name}.active_after_post_matches_expectation"] is False, name


def test_f01_rejects_missing_negative_control_arm(traces):
    bad = copy.deepcopy(traces["f01"])
    bad["arms"] = [a for a in bad["arms"] if a["arm"] != "negative-dto-signal-keeps-token"]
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
    assert observed["requiredTurnStopGate"] == "acceptance_stall_launcher" == rw.TURN_STOP_GATE
    expected_gates = {mode: {"5": "acceptance_stall_launcher", "6": "acceptance_stall_launcher"} for mode in ("enforce", "shadow")}
    assert observed["turnStopGates"] == expected_gates
    assert observed["scenarios"]["enforce"]["stateSequence"] == [[1, False], [2, False], [3, True], [4, True], [5, True], [5, True]]
    assert observed["scenarios"]["shadow"]["stateSequence"] == observed["scenarios"]["enforce"]["stateSequence"]
    for mode in ("enforce", "shadow"):
        for call_no in (5, 6):
            call = traces["d7"]["scenarios"][mode]["calls"][call_no - 1]
            stop = _turn_stop_from_call(call)
            assert set(stop) == {"kind", "continue", "stop_reason", "gate"}
            assert stop["kind"] == "turn_stop" and stop["continue"] is False
            assert stop["gate"] == rw.TURN_STOP_GATE
            tlog = next(l for l in call["logs"] if l["message"].startswith(rw.TURN_LOG_PREFIX))
            payload = json.loads(tlog["message"][len(rw.TURN_LOG_PREFIX):])
            assert payload["gate"] == rw.TURN_STOP_GATE

def test_d7_allows_only_the_structured_one_time_session_export_info_log(traces):
    trace = traces["d7"]
    expected = {
        "level": "info",
        "message": "pact-dsh: exported CLAUDE_CODE_SESSION_ID=" + rw.LEAD_SESSION,
    }
    assert rw.EXPECTED_SESSION_EXPORT_LOG == expected
    enforce_logs = [c["logs"] for c in trace["scenarios"]["enforce"]["calls"]]
    shadow_logs = [c["logs"] for c in trace["scenarios"]["shadow"]["calls"]]
    assert enforce_logs[0][0] == expected
    assert len([l for logs in enforce_logs + shadow_logs for l in logs if l.get("level") == "info"]) == 1

    preds, observed = rw.evaluate_d7(trace)
    assert len(preds) == 209
    assert [k for k, v in preds.items() if not v] == []
    assert observed["allPredicatesPassed"] is True
    assert preds["d7.enforce.call1.logs_are_expected_structured_list"] is True
    assert preds["d7.enforce.call1.only_expected_session_export_info_and_bootstrap_shadow_warning"] is True
    for old in ("logs_are_warn_list", "only_unrelated_bootstrap_shadow_warning"):
        assert not any(k.endswith(old) for k in preds), old


def _mutate_d7_call1_logs(logs, mutation):
    info, boot = logs[0], logs[1]
    if mutation == "missing_export_info":
        return [boot]
    if mutation == "duplicate_export_info":
        return [info, copy.deepcopy(info), boot]
    if mutation == "wrong_session_id":
        return [{**info, "message": rw.SESSION_EXPORT_INFO_PREFIX + "aaaaaaaa-0000-4000-8000-000000000999"}, boot]
    if mutation == "prefix_only_empty_id":
        return [{"level": "info", "message": rw.SESSION_EXPORT_INFO_PREFIX}, boot]
    if mutation == "wrong_prefix":
        return [{"level": "info", "message": "pact-dsh: exported WRONG_VAR=" + rw.LEAD_SESSION}, boot]
    if mutation == "trailing_text":
        return [{**info, "message": info["message"] + " extra"}, boot]
    if mutation == "wrong_level_warn":
        return [{**info, "level": "warn"}, boot]
    if mutation == "missing_level":
        return [{"message": info["message"]}, boot]
    if mutation == "missing_message":
        return [{"level": "info"}, boot]
    if mutation == "non_string_message_int":
        return [{"level": "info", "message": 123}, boot]
    if mutation == "non_string_message_list":
        return [{"level": "info", "message": [info["message"]]}, boot]
    if mutation == "non_string_message_none":
        return [{"level": "info", "message": None}, boot]
    if mutation == "non_dict_entry_replacing_export":
        return ["pact-dsh: exported CLAUDE_CODE_SESSION_ID=" + rw.LEAD_SESSION, boot]
    if mutation == "non_list_entry_replacing_export":
        return [["info", info["message"]], boot]
    if mutation == "non_dict_entry_appended":
        return [info, boot, "string"]
    if mutation == "list_entry_appended":
        return [info, boot, ["list"]]
    if mutation == "extra_info_entry_after_export":
        return [info, {**info, "message": rw.SESSION_EXPORT_INFO_PREFIX + "other"}, boot]
    if mutation == "error_level_entry_appended":
        return [info, boot, {"level": "error", "message": "pact-dsh: boom"}]
    if mutation == "warn_bootstrap_message_non_string":
        return [info, {"level": "warn", "message": ["not", "a", "string"]}]
    raise AssertionError(mutation)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_export_info",
        "duplicate_export_info",
        "wrong_session_id",
        "prefix_only_empty_id",
        "wrong_prefix",
        "trailing_text",
        "wrong_level_warn",
        "missing_level",
        "missing_message",
        "non_string_message_int",
        "non_string_message_list",
        "non_string_message_none",
        "non_dict_entry_replacing_export",
        "non_list_entry_replacing_export",
        "non_dict_entry_appended",
        "list_entry_appended",
        "extra_info_entry_after_export",
        "error_level_entry_appended",
        "warn_bootstrap_message_non_string",
    ],
)
def test_d7_rejects_malformed_or_unexpected_forced_session_export_info(traces, mutation):
    good = traces["d7"]["scenarios"]["enforce"]["calls"][0]["logs"]
    bad = copy.deepcopy(traces["d7"])
    bad["scenarios"]["enforce"]["calls"][0]["logs"] = _mutate_d7_call1_logs(good, mutation)
    preds, observed = rw.evaluate_d7(bad)
    assert len(preds) == 209
    failed = [k for k, v in preds.items() if not v]
    assert failed == [
        "d7.enforce.call1.logs_are_expected_structured_list",
        "d7.enforce.call1.only_expected_session_export_info_and_bootstrap_shadow_warning",
    ], mutation
    assert observed["allPredicatesPassed"] is False
    assert preds["d7.enforce.call2.logs_are_expected_structured_list"] is True


def test_d7_call1_rejects_extra_warn_entry_while_structured_check_remains_typed(traces):
    logs = copy.deepcopy(traces["d7"]["scenarios"]["enforce"]["calls"][0]["logs"])
    logs.append({"level": "warn", "message": "pact-dsh: unrelated extra warning"})
    bad = copy.deepcopy(traces["d7"])
    bad["scenarios"]["enforce"]["calls"][0]["logs"] = logs
    preds, observed = rw.evaluate_d7(bad)
    assert [k for k, v in preds.items() if not v] == [
        "d7.enforce.call1.only_expected_session_export_info_and_bootstrap_shadow_warning"
    ]
    assert preds["d7.enforce.call1.logs_are_expected_structured_list"] is True
    assert observed["allPredicatesPassed"] is False


@pytest.mark.parametrize(
    "mode,call_no,existing_count_predicate",
    [
        ("enforce", 2, "only_expected_session_export_info_and_bootstrap_shadow_warning"),
        ("enforce", 3, "enforced_deny_no_logs"),
        ("enforce", 4, "enforced_deny_no_logs"),
        ("enforce", 5, "exactly_one_enforced_turn_stop_log"),
        ("enforce", 6, "exactly_one_enforced_turn_stop_log"),
        ("shadow", 1, "only_expected_session_export_info_and_bootstrap_shadow_warning"),
        ("shadow", 2, "only_expected_session_export_info_and_bootstrap_shadow_warning"),
        ("shadow", 3, "shadow_only_advisory_warning_v1"),
        ("shadow", 4, "shadow_only_advisory_warning_v1"),
        ("shadow", 5, "shadow_logs_intent_as_shadowed"),
        ("shadow", 6, "shadow_logs_intent_as_shadowed"),
    ],
)
def test_d7_rejects_session_export_info_on_every_other_call(traces, mode, call_no, existing_count_predicate):
    bad = copy.deepcopy(traces["d7"])
    call = bad["scenarios"][mode]["calls"][call_no - 1]
    call["logs"] = [copy.deepcopy(rw.EXPECTED_SESSION_EXPORT_LOG)] + list(call["logs"])
    preds, observed = rw.evaluate_d7(bad)
    p = f"d7.{mode}.call{call_no}"
    assert len(preds) == 209
    assert preds[f"{p}.logs_are_expected_structured_list"] is False
    assert preds[f"{p}.{existing_count_predicate}"] is False
    assert preds["d7.enforce.call1.logs_are_expected_structured_list"] is True
    assert observed["allPredicatesPassed"] is False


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
    turn = _turn_stop_from_call(bad["scenarios"]["enforce"]["calls"][4])
    turn["continue"] = True
    preds, _ = rw.evaluate_d7(bad)
    assert preds["d7.enforce.call5.exactly_one_valid_v2_turn_stop"] is False
    assert preds["d7.cross.call5.same_turn_stop_intent_in_both_modes"] is False

    bad2 = copy.deepcopy(traces["d7"])
    turn2 = _turn_stop_from_call(bad2["scenarios"]["enforce"]["calls"][4])
    turn2["stop_reason"] = "tampered reason"
    preds2, _ = rw.evaluate_d7(bad2)
    assert preds2["d7.enforce.call5.exactly_one_valid_v2_turn_stop"] is False
    assert preds2["d7.cross.call5.same_turn_stop_intent_in_both_modes"] is False
    assert preds2["d7.enforce.call5.enforced_deny_with_exact_stop_guidance_only"] is False


@pytest.mark.parametrize(
    "gate",
    [
        pytest.param(_MISSING, id="missing"),
        pytest.param(None, id="null"),
        pytest.param("", id="empty"),
        pytest.param("  \t\n", id="whitespace-only"),
        pytest.param("wrong_gate", id="wrong-origin"),
        pytest.param("x" * 201, id="overlong"),
        pytest.param(123, id="non-string-integer"),
        pytest.param(True, id="non-string-boolean"),
        pytest.param(["acceptance_stall_launcher"], id="non-string-list"),
    ],
)
def test_d7_rejects_missing_or_invalid_fresh_turn_stop_gate(traces, gate):
    for mode in ("enforce", "shadow"):
        for call_no in (5, 6):
            bad = copy.deepcopy(traces["d7"])
            turn = _turn_stop_from_call(bad["scenarios"][mode]["calls"][call_no - 1])
            _mutate_gate(turn, gate)
            preds, observed = rw.evaluate_d7(bad)
            p = f"d7.{mode}.call{call_no}"
            assert preds[f"{p}.exactly_one_valid_v2_turn_stop"] is False, (mode, call_no, gate)
            assert preds[f"d7.cross.call{call_no}.same_turn_stop_intent_in_both_modes"] is False, (mode, call_no, gate)
            assert observed["allPredicatesPassed"] is False
            other = "shadow" if mode == "enforce" else "enforce"
            assert preds[f"d7.{other}.call{call_no}.exactly_one_valid_v2_turn_stop"] is True


def test_turn_stop_gate_validator_is_strict_and_counts_unicode_code_points():
    assert rw.valid_turn_stop_gate("acceptance_stall_launcher") is True
    for gate in (None, "", "   ", "wrong_gate", "acceptance_stall_launcher ", "x" * 201, 1, True, ["acceptance_stall_launcher"]):
        assert rw.valid_turn_stop_gate(gate) is False, gate
    # Python counts astral characters as one Unicode code point each; a
    # 201-code-point string is still rejected and cannot spoof the 25-code-
    # point expected origin.
    assert rw.valid_turn_stop_gate("\U0001f600" * 201) is False
    assert len("\U0001f600" * 201) == 201


@pytest.mark.parametrize("mode", ["enforce", "shadow"])
@pytest.mark.parametrize("call_no", [5, 6])
def test_d7_rejects_cross_mode_turn_stop_gate_difference(traces, mode, call_no):
    bad = copy.deepcopy(traces["d7"])
    turn = _turn_stop_from_call(bad["scenarios"][mode]["calls"][call_no - 1])
    turn["gate"] = "different_gate"
    preds, observed = rw.evaluate_d7(bad)
    assert preds[f"d7.{mode}.call{call_no}.exactly_one_valid_v2_turn_stop"] is False
    other = "shadow" if mode == "enforce" else "enforce"
    assert preds[f"d7.{other}.call{call_no}.exactly_one_valid_v2_turn_stop"] is True
    assert preds[f"d7.cross.call{call_no}.same_turn_stop_intent_in_both_modes"] is False
    assert observed["allPredicatesPassed"] is False


@pytest.mark.parametrize("mode", ["enforce", "shadow"])
@pytest.mark.parametrize(
    "gate",
    [
        pytest.param(_MISSING, id="missing"),
        pytest.param(None, id="null"),
        pytest.param("", id="empty"),
        pytest.param("wrong_gate", id="wrong-origin"),
        pytest.param("x" * 201, id="overlong"),
        pytest.param(123, id="non-string"),
    ],
)
def test_d7_rejects_unattributed_or_invalid_gate_in_structured_stop_log(traces, mode, gate):
    bad = copy.deepcopy(traces["d7"])
    call = bad["scenarios"][mode]["calls"][4]
    tlog = next(l for l in call["logs"] if l["message"].startswith(rw.TURN_LOG_PREFIX))
    payload = json.loads(tlog["message"][len(rw.TURN_LOG_PREFIX):])
    _mutate_gate(payload, gate)
    tlog["message"] = rw.TURN_LOG_PREFIX + json.dumps(payload)
    preds, observed = rw.evaluate_d7(bad)
    predicate = "exactly_one_enforced_turn_stop_log" if mode == "enforce" else "shadow_logs_intent_as_shadowed"
    assert preds[f"d7.{mode}.call5.{predicate}"] is False, (mode, gate)
    assert preds[f"d7.{mode}.call5.exactly_one_valid_v2_turn_stop"] is True
    assert observed["allPredicatesPassed"] is False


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
        outcome = rw.supervise_process(
            [sys.executable, str(WT / "tools/parity_witnesses/runtime_witness_runner.py"), "--worktree", str(WT), "--evidence-root", str(root), "--tag", "PYTEST"],
            cwd=str(WT), relay_stderr=False,
            inactivity_s=rw.DEFAULT_INACTIVITY_TIMEOUT_S, hard_ceiling_s=rw.DEFAULT_HARD_CEILING_S,
        )
        stdout_text = outcome["stdout"].decode("utf-8")
        stderr_text = outcome["stderr"].decode("utf-8")
        assert outcome["status"] == "ok", (outcome["status"], outcome["timeoutReason"], outcome["termination"], stderr_text[-3000:])
        assert outcome["returncode"] == 0, (stdout_text[-3000:] + "\n" + stderr_text[-3000:], outcome["termination"])
        audit = json.loads((root / "audit.json").read_text())
        assert audit["pass"] is True
        assert audit["receiptsAudited"] == 2
        summary = json.loads(stdout_text[stdout_text.rindex("{\n  \"evidenceRoot\""):])
        assert summary["audit"]["pass"] is True
        assert all(r["comparison"] == "match" and r["failed"] == [] for r in summary["receipts"])
        for suffix in ("EV-RUNTIME-F01-ARMS-PYTEST", "EV-RUNTIME-D7-CALLS-PYTEST"):
            path = root / "receipts" / (suffix + ".json")
            rec = json.loads(path.read_text())
            assert rec["receiptId"] == suffix
            assert rec["comparison"]["result"] == "match"
            assert rec["stateDiff"]["scratchUnderTmpOnly"] is True
            assert rw.validate_scratch_containment(rec["stateDiff"]) is True
            assert rec["observed"]["runtimeWatchdog"]["status"] == "ok"
            assert rec["observed"]["runtimeWatchdog"]["progressEventCount"] > 0
            assert rec["observed"]["runtimeWatchdog"]["termination"]["groupGone"] is True
            assert rec["observed"]["runtimeWatchdog"]["termination"]["residualGroupFound"] is False
            assert not Path(rec["environment"]["scratchRoot"]).exists(), "runner must remove its supervision scratch"
            assert rec["observed"]["rawStderrArtifact"].endswith(".stderr.txt")
            raw_stderr = next(a for a in rec["rawArtifacts"] if a["path"] == rec["observed"]["rawStderrArtifact"])
            assert raw_stderr["bytes"] > 0
            if suffix.startswith("EV-RUNTIME-F01"):
                legacy_meta = rec["tool"]["legacyPreFixNormalizer"]
                assert legacy_meta["sha256"] == rw.LEGACY_TOOLS_SHA256
                legacy_archive = root / legacy_meta["archivePath"]
                assert legacy_archive.exists() and (legacy_archive.stat().st_mode & 0o777) == 0o444
                assert rw.sha_bytes(legacy_archive.read_bytes()) == rw.LEGACY_TOOLS_SHA256
                assert rec["comparison"]["predicateResults"]["f01.legacy_control.old_d5ae_normalizer_fails_to_retire_token"] is True
                assert rec["observed"]["legacyNormalizerControl"]["oldNormalizedOutput"]["value"]["kind"] == "foreground"
            else:
                assert rec["comparison"]["predicateResults"]["d7.enforce.call5.exactly_one_valid_v2_turn_stop"] is True
                assert rec["comparison"]["predicateResults"]["d7.shadow.call6.exactly_one_valid_v2_turn_stop"] is True
                assert rec["comparison"]["predicateResults"]["d7.enforce.call1.logs_are_expected_structured_list"] is True
                assert rec["comparison"]["predicateResults"]["d7.enforce.call1.only_expected_session_export_info_and_bootstrap_shadow_warning"] is True
                limitations_text = "\n".join(rec["limitations"])
                assert "one-time C2 session-identity export" in limitations_text
                assert "only on enforce call1" in limitations_text
                assert rec["observed"]["turnStopGates"] == {
                    "enforce": {"5": "acceptance_stall_launcher", "6": "acceptance_stall_launcher"},
                    "shadow": {"5": "acceptance_stall_launcher", "6": "acceptance_stall_launcher"},
                }
            script = root / rec["script"]["archivePath"]
            assert script.exists()
            assert (script.stat().st_mode & 0o777) == 0o444
            assert rw.sha_bytes(script.read_bytes()) == rec["script"]["sha256"]
            for raw in rec["rawArtifacts"]:
                p = root / raw["path"]
                assert p.exists() and rw.sha_bytes(p.read_bytes()) == raw["sha256"] and p.stat().st_size == raw["bytes"]
        assert audit["archiveVerification"]["objectCount"] == 3
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_pid_gone(pid, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.02)
    return not _pid_alive(pid)


def _kill_owned_pid_if_alive(pid):
    if pid and _pid_alive(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def test_supervisor_inactivity_resets_on_real_forward_progress():
    child = "\n".join([
        "import sys, time",
        "for i in range(6):",
        "    print('tick-%d' % i, flush=True)",
        "    print('PACT_RUNTIME_PROGRESS {\"event\":\"fixture-tick\",\"seq\":%d}' % i, file=sys.stderr, flush=True)",
        "    time.sleep(0.15)",
    ])
    outcome = rw.supervise_process(
        [sys.executable, "-u", "-c", child], cwd=str(WT), env=None,
        inactivity_s=0.60, hard_ceiling_s=5.0, grace_s=0.2, kill_reap_s=2.0,
        relay_stderr=False,
    )
    assert outcome["status"] == "ok", outcome["diagnosticTails"]
    assert outcome["timedOut"] is False and outcome["timeoutReason"] is None
    assert outcome["returncode"] == 0
    # The child remains active for ~0.9s, well beyond the 0.6s no-output
    # threshold, yet each observed tick resets inactivity and it completes.
    assert outcome["durationMs"] >= 750, outcome["durationMs"]
    assert outcome["progressEventCount"] == 6
    assert outcome["lastProgress"]["event"] == "fixture-tick"
    assert outcome["lastProgress"]["seq"] == 5
    assert outcome["stdout"].decode("utf-8").splitlines()[-1] == "tick-5"
    assert outcome["termination"]["termSent"] is False
    assert outcome["termination"]["killSent"] is False
    assert outcome["termination"]["groupGone"] is True
    assert outcome["termination"]["rootIdentityVerified"] is True
    assert outcome["termination"]["rootAnchorCaptured"] is True
    assert outcome["termination"]["rootAnchorState"] == "verified_empty"
    assert "rootUnverifiedReason" not in outcome["termination"]
    assert outcome["termination"]["residualGroupFound"] is False
    assert outcome["termination"]["reaped"] is True
    watched = outcome["termination"]["descendantObservation"]
    assert watched["intervalMs"] == 100
    assert watched["successes"] >= 1 and watched["errors"] == 0 and watched["probeErrors"] == 0
    assert not _pid_alive(outcome["rootPid"])


def test_supervisor_inactivity_wedge_kills_tree_and_preserves_diagnostic(tmp_path):
    stuck_grandchild = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    root = "\n".join([
        "import signal, subprocess, sys, time",
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
        "desc = subprocess.Popen([sys.executable, '-c', " + repr(stuck_grandchild) + "], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)",
        "print('DESCENDANT_PID=%d' % desc.pid, flush=True)",
        "print('PACT_RUNTIME_PROGRESS {\"event\":\"fixture-stuck\",\"phase\":\"waiting\"}', file=sys.stderr, flush=True)",
        "print('DIAGNOSTIC_STDERR_MARKER', file=sys.stderr, flush=True)",
        "time.sleep(30)",
    ])
    outcome = rw.supervise_process(
        [sys.executable, "-u", "-c", root], cwd=str(WT), env=None,
        inactivity_s=0.50, hard_ceiling_s=5.0, grace_s=0.25, kill_reap_s=2.0,
        relay_stderr=False,
    )
    root_pid = outcome["rootPid"]
    match = re.search(r"DESCENDANT_PID=(\d+)", outcome["stdout"].decode("utf-8"))
    descendant_pid = int(match.group(1)) if match else None
    try:
        assert match and descendant_pid != root_pid
        assert outcome["status"] == "timeout", outcome["termination"]
        assert outcome["timedOut"] is True and outcome["timeoutReason"] == "inactivity"
        term = outcome["termination"]
        assert term["termSent"] is True and term["killSent"] is True and term["forcedKill"] is True
        assert term["groupGone"] is True and term["reaped"] is True and term["readersJoined"] is True
        assert term["rootIdentityVerified"] is True and term["rootAnchorCaptured"] is True
        assert term["rootAnchorState"] == "verified_empty"
        assert term["residualGroupFound"] is False
        # Root and detached session grandchild both ignored SIGTERM; neither
        # survives the bounded escalation or lingers as an orphan.
        assert _wait_pid_gone(root_pid) and _wait_pid_gone(descendant_pid)
        assert descendant_pid in term["treeSnapshot"]["pids"]
        assert term["treeSnapshot"]["groups"] == sorted({root_pid, descendant_pid})
        assert term["descendantObservation"]["errors"] == 0
        assert term["descendantObservation"]["probeErrors"] == 0
        assert descendant_pid in term["descendantObservation"]["observedDescendantPids"]
        assert descendant_pid in term["descendantObservation"]["observedDescendantGroups"]
        assert outcome["durationMs"] < 8000
        assert outcome["progressEventCount"] == 1
        assert outcome["lastProgress"]["event"] == "fixture-stuck"
        assert "DESCENDANT_PID=" in outcome["diagnosticTails"]["stdoutText"]
        assert "DIAGNOSTIC_STDERR_MARKER" in outcome["diagnosticTails"]["stderrText"]
        diagnostic = rw.watchdog_diagnostic(outcome, "inactivity-fixture")
        target = tmp_path / "watchdog.json"
        target.write_text(json.dumps(diagnostic, indent=2), encoding="utf-8")
        restored = json.loads(target.read_text(encoding="utf-8"))
        assert restored["status"] == "timeout" and restored["timeoutReason"] == "inactivity"
        assert restored["termination"]["killSent"] is True
        assert "DESCENDANT_PID=" in restored["diagnosticTails"]["stdoutText"]
        assert "DIAGNOSTIC_STDERR_MARKER" in restored["diagnosticTails"]["stderrText"]
        assert restored["progressEventCount"] == 1
    finally:
        _kill_owned_pid_if_alive(root_pid)
        _kill_owned_pid_if_alive(descendant_pid)


def test_supervisor_fixed_hard_ceiling_bounds_talkative_wedge():
    talker = "\n".join([
        "import sys, time",
        "i = 0",
        "while True:",
        "    print('talk-%d' % i, flush=True)",
        "    i += 1",
        "    time.sleep(0.05)",
    ])
    outcome = rw.supervise_process(
        [sys.executable, "-u", "-c", talker], cwd=str(WT), env=None,
        inactivity_s=0.5, hard_ceiling_s=0.70, grace_s=0.2, kill_reap_s=2.0,
        relay_stderr=False,
    )
    try:
        # Output keeps resetting inactivity, but the fixed absolute ceiling
        # still bounds the run and terminates it.
        assert outcome["status"] == "timeout", outcome["termination"]
        assert outcome["timedOut"] is True and outcome["timeoutReason"] == "hard_ceiling"
        assert outcome["returncode"] is not None
        assert outcome["durationMs"] >= 600 and outcome["durationMs"] < 5000, outcome["durationMs"]
        assert outcome["stdout"].startswith(b"talk-0")
        assert outcome["termination"]["termSent"] is True and outcome["termination"]["groupGone"] is True
        assert outcome["termination"]["rootIdentityVerified"] is True
        assert outcome["termination"]["rootAnchorCaptured"] is True
        assert outcome["termination"]["rootAnchorState"] == "verified_empty"
        assert outcome["termination"]["readersJoined"] is True
        assert not _pid_alive(outcome["rootPid"])
    finally:
        _kill_owned_pid_if_alive(outcome["rootPid"])


def test_supervisor_reports_and_cleans_residual_children_after_leader_exit():
    child_code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    parent = "\n".join([
        "import subprocess, sys",
        "child = subprocess.Popen([sys.executable, '-c', " + repr(child_code) + "])",
        "print(child.pid, flush=True)",
    ])
    outcome = rw.supervise_process(
        [sys.executable, "-u", "-c", parent], cwd=str(WT), env=None,
        inactivity_s=5.0, hard_ceiling_s=10.0, grace_s=0.25, kill_reap_s=2.0,
        residual_wait_s=0.1, relay_stderr=False,
    )
    match = re.search(r"(\d+)", outcome["stdout"].decode("utf-8"))
    child_pid = int(match.group(1)) if match else None
    try:
        assert match and child_pid != outcome["rootPid"]
        assert outcome["returncode"] == 0
        assert outcome["status"] == "residual_children", outcome["termination"]
        assert outcome["termination"]["residualGroupFound"] is True
        assert outcome["termination"]["killSent"] is True
        assert outcome["termination"]["residualGroupCleaned"] is True
        assert outcome["termination"]["rootIdentityVerified"] is True
        assert outcome["termination"]["rootAnchorCaptured"] is True
        assert outcome["termination"]["rootAnchorState"] == "verified_empty"
        assert _wait_pid_gone(child_pid)
    finally:
        _kill_owned_pid_if_alive(outcome["rootPid"])
        _kill_owned_pid_if_alive(child_pid)


def test_supervisor_cleans_observed_detached_grandchild_after_parent_normal_exit():
    grandchild_code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    parent = "\n".join([
        "import subprocess, sys, time",
        "child = subprocess.Popen([sys.executable, '-c', " + repr(grandchild_code) + "], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)",
        "print('DETACHED_GRANDCHILD_PID=%d' % child.pid, flush=True)",
        # Stay attached well beyond several observation samples, then exit
        # normally. Reparenting to pid 1 hides the grandchild from ppid walks;
        # the continuously observed pid+start identity must still own it.
        "time.sleep(0.35)",
    ])
    outcome = rw.supervise_process(
        [sys.executable, "-u", "-c", parent], cwd=str(WT), env=None,
        inactivity_s=5.0, hard_ceiling_s=10.0, grace_s=0.25, kill_reap_s=2.0,
        residual_wait_s=0.1, descendant_poll_s=0.02, relay_stderr=False,
    )
    root_pid = outcome["rootPid"]
    match = re.search(r"DETACHED_GRANDCHILD_PID=(\d+)", outcome["stdout"].decode("utf-8"))
    grandchild_pid = int(match.group(1)) if match else None
    try:
        assert match and grandchild_pid not in (None, root_pid)
        term = outcome["termination"]
        watched = term["descendantObservation"]
        assert outcome["returncode"] == 0
        assert outcome["status"] == "residual_children", term
        assert term["residualGroupFound"] is True
        assert term["termSent"] is True and term["killSent"] is True and term["forcedKill"] is True
        assert term["groupGone"] is True and term["residualGroupCleaned"] is True and term["reaped"] is True
        assert term["rootIdentityVerified"] is True and term["rootAnchorCaptured"] is True
        assert term["rootAnchorState"] == "verified_empty"
        assert watched["intervalMs"] == 20 and watched["errors"] == 0 and watched["probeErrors"] == 0
        assert grandchild_pid in watched["observedDescendantPids"]
        assert grandchild_pid in watched["observedDescendantGroups"]
        assert term["residualObservedTargets"]["pids"] == [grandchild_pid]
        assert _wait_pid_gone(root_pid) and _wait_pid_gone(grandchild_pid)
    finally:
        _kill_owned_pid_if_alive(root_pid)
        _kill_owned_pid_if_alive(grandchild_pid)
        if grandchild_pid:
            _wait_pid_gone(grandchild_pid)


def test_supervisor_unobserved_between_sample_detached_orphan_is_explicit_limit():
    """Boundary of the guarantee: no ps snapshot can observe this descendant.

    The parent spawns a detached child only AFTER the initial sample and exits
    before the next scheduled sample. The child is then reparented to pid 1
    with no recorded pid+start identity, so the supervisor returns ok while it
    is alive. This is the documented external limit, not claimed coverage.
    """
    orphan_code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    parent = "\n".join([
        "import subprocess, sys, time",
        "time.sleep(0.25)",
        "child = subprocess.Popen([sys.executable, '-c', " + repr(orphan_code) + "], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)",
        "print('UNOBSERVED_ORPHAN_PID=%d' % child.pid, flush=True)",
    ])
    orphan_pid = None
    try:
        outcome = rw.supervise_process(
            [sys.executable, "-u", "-c", parent], cwd=str(WT), env=None,
            inactivity_s=5.0, hard_ceiling_s=10.0, grace_s=0.2, kill_reap_s=2.0,
            residual_wait_s=0.1, descendant_poll_s=5.0, relay_stderr=False,
        )
        match = re.search(r"UNOBSERVED_ORPHAN_PID=(\d+)", outcome["stdout"].decode("utf-8"))
        orphan_pid = int(match.group(1)) if match else None
        assert match and orphan_pid not in (None, outcome["rootPid"])
        assert outcome["returncode"] == 0 and outcome["status"] == "ok", outcome["termination"]
        watched = outcome["termination"]["descendantObservation"]
        assert watched["intervalMs"] == 5000 and watched["attempts"] >= 1
        assert watched["observedDescendantPids"] == []
        assert outcome["termination"]["residualGroupFound"] is False
        assert outcome["termination"]["rootIdentityVerified"] is True
        assert outcome["termination"]["rootAnchorCaptured"] is True
        assert outcome["termination"]["rootAnchorState"] == "verified_empty"
        assert _wait_pid_gone(outcome["rootPid"])
        # Deliberately demonstrate the residual external boundary truthfully.
        assert _pid_alive(orphan_pid), "boundary fixture must leave its unobserved orphan alive for this assertion"
    finally:
        _kill_owned_pid_if_alive(orphan_pid)
        if orphan_pid:
            _wait_pid_gone(orphan_pid)


def test_live_owned_targets_never_targets_reused_pid_or_unrelated_group(monkeypatch):
    root_pid = 999999
    tracker = rw._ObservedDescendantTracker(root_pid)
    tracker.identities = {
        555555: {"pid": 555555, "pgid": 555555, "start": "Thu Dec 17 10:00:00 2026"},
        556556: {"pid": 556556, "pgid": 556556, "start": "Thu Dec 17 10:00:01 2026"},
    }
    now_rows = [
        # Same pid as an observed descendant, but a new ps start identity and
        # a different group: this is unowned unrelated/reused work.
        {"pid": 555555, "ppid": 1, "pgid": 777777, "state": "S", "start": "Thu Dec 17 10:00:09 2026"},
        # The still-live, exactly matched observed detached descendant.
        {"pid": 556556, "ppid": 1, "pgid": 556556, "state": "S", "start": "Thu Dec 17 10:00:01 2026"},
    ]
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (now_rows, None))

    class ExitedProc:
        def poll(self):
            return 0

    targets, error = rw._live_owned_targets(ExitedProc(), root_pid, tracker)
    assert error is None
    assert targets == {"groups": {556556}, "pids": {556556}}
    assert 555555 not in targets["pids"] and 777777 not in targets["groups"]
    signalled = []
    monkeypatch.setattr(rw, "_signal_targets", lambda groups, pids, sig: signalled.append((set(groups), set(pids), sig)) or True)
    assert rw._signal_owned_targets(ExitedProc(), root_pid, tracker, signal.SIGKILL) is True
    assert signalled == [({556556}, {556556}, signal.SIGKILL)]


def test_supervisor_process_snapshot_failure_is_not_reported_as_clean(monkeypatch):
    def unavailable():
        return None, "synthetic ps failure"

    monkeypatch.setattr(rw, "_read_process_snapshot", unavailable)
    outcome = rw.supervise_process(
        [sys.executable, "-u", "-c", "import time; time.sleep(0.08)"], cwd=str(WT), env=None,
        inactivity_s=2.0, hard_ceiling_s=5.0, grace_s=0.2, kill_reap_s=0.5,
        residual_wait_s=0.05, descendant_poll_s=0.02, relay_stderr=False,
    )
    assert outcome["returncode"] == 0 and outcome["status"] == "observation_failed", outcome["termination"]
    term = outcome["termination"]
    assert term["groupGone"] is False and term["reaped"] is True
    assert term["observationError"] == "synthetic ps failure"
    assert term["rootIdentityVerified"] is False and term["rootAnchorCaptured"] is False
    assert term["rootAnchorState"] == "never_verified"
    assert term["rootUnverifiedReason"] == "transientSnapshotOrFastExit"
    watched = term["descendantObservation"]
    assert watched["errors"] >= 1 and watched["probeErrors"] >= 1
    assert watched["lastError"] == "synthetic ps failure"


def test_run_driver_timeout_preserves_raw_partial_and_watchdog_diagnostic(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node runtime required for runtime-witness watchdog test")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    receipts._make_scratch(scratch)
    root = tmp_path / "evidence"
    root.mkdir()
    stuck_driver = (
        b"process.stdout.write('PARTIAL_TRACE_BEFORE_WEDGE'); "
        b"process.stderr.write('PACT_RUNTIME_PROGRESS {\"event\":\"fixture-stuck\",\"seq\":1}'); "
        b"setInterval(() => {}, 1000);"
    )
    root_pid = None
    try:
        with pytest.raises(rw.RuntimeWatchdogError) as caught:
            rw.run_driver(
                WT, scratch, stuck_driver, "d7", root,
                inactivity_s=0.30, hard_ceiling_s=3.0, grace_s=0.25, kill_reap_s=2.0,
                relay_stderr=False,
            )
        error = caught.value
        root_pid = error.outcome["rootPid"]
        assert error.outcome["status"] == "timeout" and error.outcome["timeoutReason"] == "inactivity"
        assert error.outcome["termination"]["groupGone"] is True
        assert _wait_pid_gone(root_pid)
        assert (root / "raw/d7-calls.trace.json").read_bytes() == b"PARTIAL_TRACE_BEFORE_WEDGE"
        raw_err = (root / "raw/d7-calls.stderr.txt").read_bytes()
        assert b"PACT_RUNTIME_PROGRESS " in raw_err and b"fixture-stuck" in raw_err
        diagnostic = json.loads((root / "raw/d7-calls.watchdog.json").read_text(encoding="utf-8"))
        assert diagnostic["event"] == "runtime-witness-watchdog" and diagnostic["mode"] == "d7"
        assert diagnostic["status"] == "timeout" and diagnostic["timeoutReason"] == "inactivity"
        assert diagnostic["diagnosticTails"]["stdoutText"] == "PARTIAL_TRACE_BEFORE_WEDGE"
        assert "fixture-stuck" in diagnostic["diagnosticTails"]["stderrText"]
        assert diagnostic["progressEventCount"] >= 1
        assert diagnostic["termination"]["groupGone"] is True
        assert "diagnostic preserved" in str(error)
        assert not (root / "receipts").exists(), "a wedged run must never emit a receipt"
    finally:
        _kill_owned_pid_if_alive(root_pid)


def test_scratch_containment_is_truthful_and_rejects_wrong_root_mutation():
    scratch = Path(tempfile.mkdtemp(prefix="rwc.", dir="/tmp")).resolve()
    try:
        containment = rw.scratch_containment(scratch)
        assert containment["canonicalTmpRoot"] == str(Path("/tmp").resolve())
        assert containment["resolvedScratchRoot"] == str(scratch)
        assert containment["scratchUnderTmpOnly"] is True
        assert rw.scratch_is_tmp_confined(scratch) is True
        record = {"scratchRoot": str(scratch), **{k: containment[k] for k in ("canonicalTmpRoot", "resolvedScratchRoot", "scratchUnderTmpOnly")}}
        assert rw.validate_scratch_containment(record) is True
        for outside in ("/var/tmp/rw-outside-tmp", "/Users/mj/Sites/pact-harness"):
            assert rw.scratch_is_tmp_confined(outside) is False
        mutated_wrong_root = dict(record, scratchRoot="/var/tmp/rw-outside-tmp")
        with pytest.raises(ValueError):
            rw.validate_scratch_containment(mutated_wrong_root)
        mutated_false_claim = dict(record, scratchUnderTmpOnly=False)
        with pytest.raises(ValueError):
            rw.validate_scratch_containment(mutated_false_claim)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_round11_observed_detached_leader_anchors_unsampled_group_survivor_and_revokes_reuse(monkeypatch):
    root_pid, leader, survivor, unrelated = 900000, 900100, 900101, 900102
    root_start, leader_start, new_start = "Thu Dec 17 10:00:00 2026", "Thu Dec 17 10:00:01 2026", "Thu Dec 17 10:00:09 2026"
    survivor_start = "Thu Dec 17 10:00:02 2026"

    class Proc:
        def __init__(self):
            self.returncode = None

        def poll(self):
            return self.returncode

    proc = Proc()
    tracker = rw._ObservedDescendantTracker(root_pid, proc=proc)
    snapshots = {"rows": [
        {"pid": root_pid, "ppid": 1, "pgid": root_pid, "state": "S", "start": root_start},
        {"pid": leader, "ppid": root_pid, "pgid": leader, "state": "S", "start": leader_start},
    ]}
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (snapshots["rows"], None))
    assert tracker.observe() is not None
    assert tracker.root_start == root_start
    assert tracker.identities == {leader: {"pid": leader, "pgid": leader, "start": leader_start}}
    assert tracker.engaged_groups == {leader} and tracker.group_anchors == {leader: leader_start}

    # Root and verified detached leader both exit normally. This same-group
    # survivor was never a reachable descendant and is absent from identities;
    # the kernel still reserves its verified PGID while it lives.
    proc.returncode = 0
    snapshots["rows"] = [{"pid": survivor, "ppid": 1, "pgid": leader, "state": "S", "start": survivor_start}]
    targets, error = rw._live_owned_targets(proc, root_pid, tracker)
    assert error is None and targets == {"groups": {leader}, "pids": {survivor}}
    assert survivor not in tracker.identities
    assert tracker.root_start is None and tracker.group_anchors == {leader: leader_start}

    # The numeric leader PID/PGID is now owned by a different start token.
    # Revoke immediately: do not target the unrelated leader or its member.
    snapshots["rows"] = [
        {"pid": leader, "ppid": 1, "pgid": leader, "state": "S", "start": new_start},
        {"pid": unrelated, "ppid": leader, "pgid": leader, "state": "S", "start": "Thu Dec 17 10:00:10 2026"},
    ]
    calls = []
    monkeypatch.setattr(rw.os, "killpg", lambda pg, sig: calls.append(("killpg", pg, sig)))
    monkeypatch.setattr(rw.os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))
    targets, error = rw._live_owned_targets(proc, root_pid, tracker)
    assert error is None and targets == {"groups": set(), "pids": set()}
    assert tracker.engaged_groups == set() and leader not in tracker.group_anchors
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGKILL, fallback_root=True) is False
    assert calls == [], "a revoked/reused numeric group or pid must never be signalled"


def test_round11_live_owned_root_direct_pid_fallback_and_reused_root_zero_signals(monkeypatch):
    root_pid = 910000

    class Proc:
        def __init__(self, returncode=None):
            self.returncode = returncode

        def poll(self):
            return self.returncode

    proc = Proc()
    snapshots = {"rows": [{"pid": root_pid, "ppid": 1, "pgid": root_pid, "state": "S", "start": "unverified-new-process"}], "error": None}
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (snapshots["rows"], snapshots["error"]))
    calls = []
    monkeypatch.setattr(rw.os, "killpg", lambda pg, sig: calls.append(("killpg", pg, sig)))
    monkeypatch.setattr(rw.os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))

    # Without a ps-start anchor, numeric root membership alone grants no group
    # or PID target, and normal-exit cleanup has no live-root fallback.
    tracker = rw._ObservedDescendantTracker(root_pid, proc=proc)
    targets, error = rw._live_owned_targets(proc, root_pid, tracker)
    assert error is None and targets == {"groups": set(), "pids": set()}
    assert tracker.engaged_groups == set() and tracker.group_anchors == {}
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM) is False
    assert calls == []

    # poll()==None positively means this supervisor owns an unreaped live
    # root child. Timeout fallback may signal that individual PID only, never
    # its numeric PGID, even when verified ps targets are unavailable.
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM, fallback_root=True) is True
    assert calls == [("kill", root_pid, signal.SIGTERM)]

    calls.clear()
    snapshots["rows"], snapshots["error"] = None, "synthetic ps unavailable"
    assert rw._live_owned_targets(proc, root_pid, tracker) == (None, "synthetic ps unavailable")
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGKILL, fallback_root=True) is True
    assert calls == [("kill", root_pid, signal.SIGKILL)], "snapshot failure must never synthesize a numeric PGID kill"

    # Normal-exit residual cleanup stays fail-closed on snapshot failure.
    calls.clear()
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGKILL) is False
    assert calls == []
    # Direct query + timeout fallback query + normal-cleanup query.
    assert tracker.probe_errors == 3

    # A visibly mismatched anchored root is never signalled from its reused
    # numeric PID, even in the synthetic poll()==None mismatch case.
    calls.clear()
    snapshots["error"] = None
    snapshots["rows"] = [{"pid": root_pid, "ppid": 1, "pgid": root_pid, "state": "S", "start": "reused-root-start"}]
    tracker = rw._ObservedDescendantTracker(root_pid, proc=proc)
    tracker.root_start = "captured-original-start"
    tracker.root_anchor_captured = True
    tracker.root_anchor_state = "anchored"
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM, fallback_root=True) is False
    assert tracker.root_revoked is True and calls == []
    assert tracker.root_anchor_state == "revoked"
    revoked_diag = {}
    assert rw._record_root_verification(revoked_diag, tracker) is False
    assert revoked_diag == {"rootIdentityVerified": False, "rootAnchorCaptured": True, "rootAnchorState": "revoked", "rootUnverifiedReason": "rootIdentityMismatchRevoked"}

    # Once exited/reaped (poll returns a status), even a zombie row carrying
    # the old start token is not live and cannot authorize numeric signalling.
    calls.clear()
    proc.returncode = 0
    tracker = rw._ObservedDescendantTracker(root_pid, proc=proc)
    tracker.root_start = "captured-original-start"
    tracker.root_anchor_captured = True
    tracker.root_anchor_state = "anchored"
    snapshots["rows"] = [{"pid": root_pid, "ppid": 1, "pgid": root_pid, "state": "Z", "start": "captured-original-start"}]
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM, fallback_root=True) is False
    assert tracker.root_start is None and calls == []
    assert tracker.root_anchor_state == "verified_empty"
    cleared_diag = {}
    assert rw._record_root_verification(cleared_diag, tracker) is True
    assert cleared_diag == {"rootIdentityVerified": True, "rootAnchorCaptured": True, "rootAnchorState": "verified_empty"}

    # A raising poll() also blocks the fallback; it never forces a numeric
    # signal or leaks the poll exception through timeout cleanup.
    class RaisingProc:
        def poll(self):
            raise RuntimeError("synthetic poll failure")

    raising = RaisingProc()
    tracker = rw._ObservedDescendantTracker(root_pid, proc=raising)
    assert rw._signal_owned_targets(raising, root_pid, tracker, signal.SIGKILL, fallback_root=True) is False
    assert calls == []


def test_round11_timeout_wedge_with_snapshot_failure_kills_and_reaps_live_owned_root(monkeypatch):
    """REQUIRED FIX A: live timeout wedge stays terminable when ps is unavailable."""
    def unavailable():
        return None, "synthetic ps unavailable during live wedge"

    monkeypatch.setattr(rw, "_read_process_snapshot", unavailable)
    wedge_code = "\n".join([
        "import signal, time",
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
        "print('LIVE_WEDGE_READY', flush=True)",
        "time.sleep(30)",
    ])
    outcome = None
    try:
        outcome = rw.supervise_process(
            [sys.executable, "-u", "-c", wedge_code], cwd=str(WT), env=None,
            inactivity_s=0.25, hard_ceiling_s=3.0, grace_s=0.25, kill_reap_s=0.40,
            residual_wait_s=0.05, descendant_poll_s=0.05, relay_stderr=False,
        )
        root_pid = outcome["rootPid"]
        term = outcome["termination"]
        assert outcome["timeoutReason"] == "inactivity" and outcome["timedOut"] is True
        assert outcome["status"] == "termination_failed", term
        assert outcome["returncode"] == -signal.SIGKILL, "owned root must be reaped after direct SIGKILL"
        assert b"LIVE_WEDGE_READY" in outcome["stdout"]
        assert term["termSent"] is True, "direct-PID SIGTERM must be sent to the live unreaped root"
        assert term["killSent"] is True and term["forcedKill"] is True, "SIGTERM-ignoring root must receive direct-PID SIGKILL"
        assert term["groupGone"] is False and term["reaped"] is True
        assert term["rootIdentityVerified"] is False and term["rootAnchorCaptured"] is False
        assert term["rootAnchorState"] == "never_verified"
        assert term["rootUnverifiedReason"] == "transientSnapshotOrFastExit"
        assert term["observationError"] == "synthetic ps unavailable during live wedge"
        assert term["treeSnapshot"] == {"groups": [root_pid], "pids": [root_pid]}
        watched = term["descendantObservation"]
        assert watched["errors"] >= 1 and watched["probeErrors"] >= 1
        assert watched["lastError"] == "synthetic ps unavailable during live wedge"
        assert outcome["durationMs"] < 5000, "grace and kill-reap bounds must terminate the wedge promptly"
        assert _wait_pid_gone(root_pid)
    finally:
        if outcome is not None:
            _kill_owned_pid_if_alive(outcome["rootPid"])


def test_round11_reaped_or_unconfirmed_root_observation_never_attributes_reused_pid_descendants(monkeypatch):
    """REQUIRED FIX B: a reaped/unconfirmed root pid is never an ownership token."""
    root_pid, leader, member = 950000, 950100, 950101
    old_root_start = "Thu Dec 17 11:00:00 2026"
    old_leader_start = "Thu Dec 17 11:00:01 2026"

    class Proc:
        def __init__(self, returncode=None):
            self.returncode = returncode

        def poll(self):
            return self.returncode

    proc = Proc()
    snapshots = {"rows": [
        {"pid": root_pid, "ppid": 1, "pgid": root_pid, "state": "S", "start": old_root_start},
        {"pid": leader, "ppid": root_pid, "pgid": leader, "state": "S", "start": old_leader_start},
    ]}
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (snapshots["rows"], None))
    tracker = rw._ObservedDescendantTracker(root_pid, proc=proc)

    # A positively live poll()==None sample still captures the root anchor and
    # a detached leader's identity/anchor exactly as before.
    assert tracker.observe() is snapshots["rows"]
    expected_identities = {leader: {"pid": leader, "pgid": leader, "start": old_leader_start}}
    assert tracker.root_start == old_root_start
    assert tracker.identities == expected_identities
    assert tracker.engaged_groups == {leader} and tracker.group_anchors == {leader: old_leader_start}

    # poll() now returns exit status (and reaps the root). The snapshot shows
    # unrelated work reusing the root numeric PID, the old detached-leader
    # numeric PID, and adding a new same-group member/leader. observe() must
    # skip all discovery for this sample rather than attribute any of it.
    proc.returncode = 0
    snapshots["rows"] = [
        {"pid": root_pid, "ppid": 1, "pgid": root_pid, "state": "S", "start": "reused-root-start"},
        {"pid": leader, "ppid": root_pid, "pgid": leader, "state": "S", "start": "reused-detached-leader-start"},
        {"pid": member, "ppid": root_pid, "pgid": leader, "state": "S", "start": "reused-member-start"},
        {"pid": member + 1, "ppid": root_pid, "pgid": member + 1, "state": "S", "start": "reused-new-detached-leader-start"},
    ]
    assert tracker.observe() is snapshots["rows"]
    assert tracker.root_start == old_root_start, "earlier verified root anchor is retained, not replaced by reused pid"
    assert tracker.identities == expected_identities, "no reused-pid descendant may be added or overwrite an old identity"
    assert tracker.engaged_groups == {leader} and tracker.group_anchors == {leader: old_leader_start}
    assert member not in tracker.identities and (member + 1) not in tracker.identities
    assert tracker.attempts == 2 and tracker.successes == 2 and tracker.errors == 0

    # Later cleanup validation must not target the reused processes either:
    # the visible root/leader start mismatches revoke both old numeric anchors.
    calls = []
    monkeypatch.setattr(rw.os, "killpg", lambda pg, sig: calls.append(("killpg", pg, sig)))
    monkeypatch.setattr(rw.os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))
    targets, error = rw._live_owned_targets(proc, root_pid, tracker)
    assert error is None and targets == {"groups": set(), "pids": set()}
    assert tracker.root_revoked is True
    assert tracker.engaged_groups == set() and tracker.group_anchors == {}
    assert rw._signal_owned_targets(proc, root_pid, tracker, signal.SIGTERM, fallback_root=True) is False
    assert calls == [], "reused root/descendant numeric identifiers must receive zero signals"

    # A poll() that raises is likewise not positive proof of a live child:
    # skip discovery for the sample and keep the tracker clean.
    class RaisingProc:
        def poll(self):
            raise RuntimeError("synthetic poll failure")

    raising = RaisingProc()
    fresh = rw._ObservedDescendantTracker(root_pid, proc=raising)
    assert fresh.observe() is snapshots["rows"]
    assert fresh.root_start is None and fresh.identities == {}
    assert fresh.engaged_groups == set() and fresh.group_anchors == {}
    assert fresh.attempts == 1 and fresh.successes == 1 and fresh.errors == 0
    calls.clear()
    assert rw._signal_owned_targets(raising, root_pid, fresh, signal.SIGKILL, fallback_root=True) is False
    assert calls == []


def test_round11_verified_empty_group_is_cleared_but_unsampled_recycle_window_is_explicit_limit(monkeypatch):
    leader, survivor, unrelated = 920100, 920101, 920102
    proc = type("Proc", (), {"poll": lambda self: 0})()
    snapshots = {"rows": [{"pid": survivor, "ppid": 1, "pgid": leader, "state": "S", "start": "survivor-start"}]}
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (snapshots["rows"], None))
    calls = []
    monkeypatch.setattr(rw.os, "killpg", lambda pg, sig: calls.append(("killpg", pg, sig)))
    monkeypatch.setattr(rw.os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))

    # A validated anchor still owns the surviving member after its leader left.
    anchored = rw._ObservedDescendantTracker(930000, proc=proc)
    anchored.engaged_groups = {leader}
    anchored.group_anchors = {leader: "original-leader-start"}
    targets, error = rw._live_owned_targets(proc, 930000, anchored)
    assert error is None and targets == {"groups": {leader}, "pids": {survivor}}

    # DOCUMENTED RESIDUAL: suppose the verified group actually became empty and
    # its PGID was recycled to an unrelated group whose visible leader ALSO
    # exited entirely between snapshots. Only an unrelated same-PGID member is
    # visible; without a new leader there is no differing start token to revoke
    # the old anchor. Portable ps/killpg cannot distinguish this from our still-live
    # anchored member, so target selection treats it as owned. Never claim
    # absolute immunity for this verified-empty -> recycled -> leader-exited window.
    snapshots["rows"] = [{"pid": unrelated, "ppid": 1, "pgid": leader, "state": "S", "start": "unrelated-member-start"}]
    targets, error = rw._live_owned_targets(proc, 930000, anchored)
    assert error is None and targets == {"groups": {leader}, "pids": {unrelated}}

    # If a successful snapshot observes the verified group empty first, the
    # numeric anchor is cleared and later unrelated reuse is never targeted.
    cleared = rw._ObservedDescendantTracker(930000, proc=proc)
    cleared.engaged_groups = {leader}
    cleared.group_anchors = {leader: "original-leader-start"}
    snapshots["rows"] = []
    targets, error = rw._live_owned_targets(proc, 930000, cleared)
    assert error is None and targets == {"groups": set(), "pids": set()}
    assert cleared.engaged_groups == set() and cleared.group_anchors == {}
    snapshots["rows"] = [{"pid": unrelated, "ppid": 1, "pgid": leader, "state": "S", "start": "unrelated-member-start"}]
    assert rw._live_owned_targets(proc, 930000, cleared) == ({"groups": set(), "pids": set()}, None)
    assert rw._signal_owned_targets(proc, 930000, cleared, signal.SIGKILL, fallback_root=True) is False
    assert calls == []


def test_round11_root_anchor_has_same_unsampled_recycle_bound_and_clears_when_verified_empty(monkeypatch):
    root_pid, unrelated = 940000, 940001
    proc = type("Proc", (), {"poll": lambda self: 0})()
    anchored = rw._ObservedDescendantTracker(root_pid, proc=proc)
    anchored.root_start = "original-root-start"
    anchored.root_anchor_captured = True
    anchored.root_anchor_state = "anchored"
    snapshots = {"rows": [{"pid": unrelated, "ppid": 1, "pgid": root_pid, "state": "S", "start": "unrelated-member-start"}]}
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (snapshots["rows"], None))

    # DOCUMENTED RESIDUAL for the root anchor too: original root group became
    # empty, its PGID was recycled to an unrelated group, and that group's new
    # visible leader also exited entirely between snapshots. The remaining
    # same-PGID member has no visible leader with a differing start to revoke
    # the root anchor, and our own unsampled root-group survivor would look
    # identical to ps. Numeric group targeting therefore treats it as owned.
    targets, error = rw._live_owned_targets(proc, root_pid, anchored)
    assert error is None and targets == {"groups": {root_pid}, "pids": set()}
    assert anchored.root_start == "original-root-start"

    # A verified-empty snapshot clears the root anchor before the later reuse.
    snapshots["rows"] = []
    targets, error = rw._live_owned_targets(proc, root_pid, anchored)
    assert error is None and targets == {"groups": set(), "pids": set()}
    assert anchored.root_start is None
    assert anchored.root_anchor_state == "verified_empty"
    cleared_root = {}
    assert rw._record_root_verification(cleared_root, anchored) is True
    assert cleared_root == {"rootIdentityVerified": True, "rootAnchorCaptured": True, "rootAnchorState": "verified_empty"}
    snapshots["rows"] = [{"pid": unrelated, "ppid": 1, "pgid": root_pid, "state": "S", "start": "unrelated-member-start"}]
    assert rw._live_owned_targets(proc, root_pid, anchored) == ({"groups": set(), "pids": set()}, None)


def test_round11_real_anchor_cleans_unsampled_same_group_survivor_after_normal_exit(tmp_path, monkeypatch):
    """F-R10-RT-01: observed detached leader exits; never-observed member stays."""
    sync = tmp_path / "rt11"
    sync.mkdir()
    d_pid_path, e_pid_path, release = sync / "d.pid", sync / "e.pid", sync / "release"
    e_code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    # D initially waits alone. The observation hook releases it only after a
    # real snapshot recorded its start identity. D then launches same-group E
    # (default PGID = D's PID, never its own PID) and exits normally; root also
    # exits normally after reaping D. E ignores TERM and is never sampled as a
    # reachable descendant.
    d_code = "\n".join([
        "import os, subprocess, sys, time",
        "from pathlib import Path",
        "sync = Path(sys.argv[1])",
        "(sync / 'd.pid').write_text(str(os.getpid()))",
        "deadline = time.monotonic() + 10",
        "while not (sync / 'release').exists():",
        "    if time.monotonic() > deadline: os._exit(7)",
        "    time.sleep(0.005)",
        "e = subprocess.Popen([sys.executable, '-c', " + repr(e_code) + "], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
        "(sync / 'e.pid').write_text(str(e.pid))",
        "os._exit(0)",
    ])
    r_code = "\n".join([
        "import os, subprocess, sys",
        "from pathlib import Path",
        "sync = Path(sys.argv[1])",
        "d = subprocess.Popen([sys.executable, '-c', " + repr(d_code) + ", str(sync)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)",
        "d.wait()",
        "os._exit(0)",
    ])
    original_observe = rw._ObservedDescendantTracker.observe
    identities_at_release, ever_observed = {}, set()
    handshake = {"released": False, "leader": None}

    def observing(self):
        rows = original_observe(self)
        if self.identities:
            ever_observed.update(self.identities)
        if not handshake["released"] and d_pid_path.exists():
            leader_pid = int(d_pid_path.read_text())
            if leader_pid in self.identities:
                handshake["leader"] = leader_pid
                identities_at_release.update(self.identities)
                release.write_text("go")
                handshake["released"] = True
        return rows

    monkeypatch.setattr(rw._ObservedDescendantTracker, "observe", observing)
    outcome = None
    try:
        outcome = rw.supervise_process(
            [sys.executable, "-c", r_code, str(sync)], cwd=str(WT), env=None,
            inactivity_s=8.0, hard_ceiling_s=15.0, grace_s=0.25, kill_reap_s=2.0,
            residual_wait_s=0.2, descendant_poll_s=0.05, relay_stderr=False,
        )
        leader_pid = handshake["leader"]
        member_pid = int(e_pid_path.read_text()) if e_pid_path.exists() else None
        assert handshake["released"] is True and leader_pid and member_pid not in (None, leader_pid)
        assert set(identities_at_release) == {leader_pid}
        assert identities_at_release[leader_pid]["pgid"] == leader_pid
        assert identities_at_release[leader_pid]["start"]
        assert ever_observed == {leader_pid}, "the same-group survivor must never be sampled as a descendant"
        term = outcome["termination"]
        watched = term["descendantObservation"]
        assert outcome["returncode"] == 0 and outcome["status"] == "residual_children", term
        assert watched["observedDescendantPids"] == [leader_pid]
        assert watched["observedDescendantGroups"] == [leader_pid]
        assert watched["errors"] == 0 and watched["probeErrors"] == 0
        assert term["residualGroupFound"] is True and term["residualGroupCleaned"] is True
        assert term["termSent"] is True and term["killSent"] is True and term["forcedKill"] is True
        assert term["groupGone"] is True and term["reaped"] is True and term["readersJoined"] is True
        assert term["rootIdentityVerified"] is True and term["rootAnchorCaptured"] is True
        assert term["rootAnchorState"] == "verified_empty"
        assert term["residualObservedTargets"] == {"groups": [leader_pid], "pids": [member_pid]}, term
        assert _wait_pid_gone(leader_pid) and _wait_pid_gone(member_pid)
    finally:
        for pid_path in (e_pid_path, d_pid_path):
            if pid_path.exists():
                _kill_owned_pid_if_alive(int(pid_path.read_text()))
        if outcome is not None:
            _kill_owned_pid_if_alive(outcome["rootPid"])
        if e_pid_path.exists():
            _wait_pid_gone(int(e_pid_path.read_text()))

def test_round12_never_anchored_root_is_deterministically_distinct_and_cleared_anchor_stays_ok(monkeypatch):
    root_pid, survivor, other_root = 975000, 975001, 976000

    class StatusProc:
        def __init__(self):
            self.status = None

        def poll(self):
            return self.status

    proc = StatusProc()
    controlled = "controlled transient first-sample ps snapshot failure"
    snapshots = {"error": controlled, "rows": None}
    def snapshot():
        if snapshots["error"]:
            return None, snapshots["error"]
        return snapshots["rows"], None
    monkeypatch.setattr(rw, "_read_process_snapshot", snapshot)

    # Root was live at the first poll, but the transient probe failure meant
    # its pid+ps-start identity was never captured. The root then exited
    # before a later snapshot; surviving same-PGID membership alone is only a
    # numeric claim and must never be treated as owned.
    tracker = rw._ObservedDescendantTracker(root_pid, proc=proc)
    assert tracker.observe() is None
    assert tracker.root_start is None and tracker.root_anchor_captured is False
    assert tracker.root_anchor_state == "never_verified"
    assert tracker.attempts == 1 and tracker.successes == 0 and tracker.errors == 1
    assert tracker.last_error == controlled
    proc.status = 0
    snapshots["error"] = None
    snapshots["rows"] = [{"pid": survivor, "ppid": 1, "pgid": root_pid, "state": "S", "start": "unsampled-or-unrelated-survivor-start"}]
    assert tracker.observe() == snapshots["rows"]
    assert tracker.root_start is None and tracker.root_anchor_captured is False
    assert tracker.identities == {} and tracker.group_anchors == {}
    targets, error = rw._live_owned_targets(proc, root_pid, tracker)
    assert error is None and targets == {"groups": set(), "pids": set()}
    never_diag = {}
    assert rw._record_root_verification(never_diag, tracker) is False
    assert never_diag == {
        "rootIdentityVerified": False,
        "rootAnchorCaptured": False,
        "rootAnchorState": "never_verified",
        "rootUnverifiedReason": "transientSnapshotOrFastExit",
        "observationError": controlled,
    }

    # In contrast, a root anchor positively captured while live and then
    # verified empty is a clean ok outcome, even if an older transient probe
    # error remains recorded by the tracker.
    cleared = rw._ObservedDescendantTracker(other_root)
    cleared.root_start = "captured-while-live"
    cleared.root_anchor_captured = True
    cleared.root_anchor_state = "anchored"
    cleared.last_error = "older transient probe error"
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: ([], None))
    targets, error = rw._live_owned_targets(proc, other_root, cleared)
    assert error is None and targets == {"groups": set(), "pids": set()}
    assert cleared.root_start is None and cleared.root_anchor_state == "verified_empty"
    verified_diag = {}
    assert rw._record_root_verification(verified_diag, cleared) is True
    assert verified_diag == {
        "rootIdentityVerified": True,
        "rootAnchorCaptured": True,
        "rootAnchorState": "verified_empty",
    }


def test_round12_real_controlled_transient_first_sample_failure_fast_exit_is_root_group_unverified(tmp_path, monkeypatch):
    sync = tmp_path / "rt12-fast-exit"
    sync.mkdir()
    inject, survivor_pid_path = sync / "inject-first-sample-failure", sync / "survivor.pid"
    controlled = "controlled transient first-sample ps snapshot failure (injected fixture)"
    survivor_code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    root_code = "\n".join([
        "import os, subprocess, sys, time",
        "from pathlib import Path",
        "sync = Path(sys.argv[1])",
        "deadline = time.monotonic() + 8",
        "while not (sync / 'inject-first-sample-failure').exists():",
        "    if time.monotonic() > deadline: os._exit(7)",
        "    time.sleep(0.005)",
        "e = subprocess.Popen([sys.executable, '-c', " + repr(survivor_code) + "], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
        "(sync / 'survivor.pid').write_text(str(e.pid))",
        "os._exit(0)",
    ])
    original_snapshot = rw._read_process_snapshot
    calls = {"count": 0}
    def controlled_first_snapshot():
        calls["count"] += 1
        if calls["count"] == 1:
            inject.write_text("first-sample-probe-failure")
            deadline = time.monotonic() + 5
            while not survivor_pid_path.exists():
                if time.monotonic() > deadline:
                    break
                time.sleep(0.005)
            # Let the root finish its immediate normal exit. The next scheduled
            # observation is descendant_poll_s later, and poll() ends the loop.
            time.sleep(0.08)
            return None, controlled
        return original_snapshot()
    monkeypatch.setattr(rw, "_read_process_snapshot", controlled_first_snapshot)
    outcome = None
    survivor_pid = None
    try:
        outcome = rw.supervise_process(
            [sys.executable, "-c", root_code, str(sync)], cwd=str(WT), env=None,
            inactivity_s=5.0, hard_ceiling_s=10.0, grace_s=0.2, kill_reap_s=1.0,
            residual_wait_s=0.1, descendant_poll_s=1.0, relay_stderr=False,
        )
        survivor_pid = int(survivor_pid_path.read_text())
        term = outcome["termination"]
        assert calls["count"] >= 2 and survivor_pid != outcome["rootPid"]
        assert outcome["returncode"] == 0 and outcome["status"] == "root_group_unverified", term
        assert outcome["timedOut"] is False and outcome["timeoutReason"] is None
        assert term["rootIdentityVerified"] is False and term["rootAnchorCaptured"] is False
        assert term["rootAnchorState"] == "never_verified"
        assert term["rootUnverifiedReason"] == "transientSnapshotOrFastExit"
        assert term["observationError"] == controlled
        assert term["termSent"] is False and term["killSent"] is False and term["forcedKill"] is False
        assert term["residualGroupFound"] is False and term["groupGone"] is False
        assert term["reaped"] is True and term["readersJoined"] is True
        watched = term["descendantObservation"]
        assert watched["errors"] >= 1 and watched["lastError"] == controlled
        assert "verifiedResidualTargetsGone" not in term
        # No normal-exit signal/fallback was sent: this fixture deliberately
        # shows the proper-owner under-clean residual truthfully, then cleans it.
        assert _pid_alive(survivor_pid), "controlled unanchored fast-exit survivor should still be alive before test cleanup"
        assert outcome["durationMs"] < 5000
    finally:
        if survivor_pid is None and survivor_pid_path.exists():
            try:
                survivor_pid = int(survivor_pid_path.read_text())
            except ValueError:
                survivor_pid = None
        if survivor_pid:
            _kill_owned_pid_if_alive(survivor_pid)
            _wait_pid_gone(survivor_pid)
        if outcome is not None:
            _kill_owned_pid_if_alive(outcome["rootPid"])


def test_round12_real_output_limit_snapshot_unavailable_direct_pid_fallback_reaps_root(monkeypatch):
    controlled = "controlled synthetic ps unavailable during output_limit fixture"
    monkeypatch.setattr(rw, "_read_process_snapshot", lambda: (None, controlled))
    group_signals = []
    def forbidden_group_signal(pgid, sig):
        group_signals.append((pgid, sig))
        raise AssertionError("output_limit live-root fallback must never signal a numeric PGID")
    monkeypatch.setattr(rw.os, "killpg", forbidden_group_signal)
    root_code = "\n".join([
        "import signal, sys, time",
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
        "sys.stdout.write('OUTPUT_LIMIT_MARKER:' + 'x' * 8192)",
        "sys.stdout.flush()",
        "time.sleep(30)",
    ])
    outcome = None
    try:
        outcome = rw.supervise_process(
            [sys.executable, "-u", "-c", root_code], cwd=str(WT), env=None,
            inactivity_s=5.0, hard_ceiling_s=10.0, grace_s=0.25, kill_reap_s=0.5,
            residual_wait_s=0.05, descendant_poll_s=0.03, relay_stderr=False, max_capture_bytes=128,
        )
        root_pid = outcome["rootPid"]
        term = outcome["termination"]
        assert outcome["timeoutReason"] == "output_limit" and outcome["timedOut"] is False
        assert outcome["status"] == "termination_failed", term
        assert outcome["returncode"] == -signal.SIGKILL
        assert outcome["stdoutTruncated"] is True and outcome["stdout"].startswith(b"OUTPUT_LIMIT_MARKER:")
        assert group_signals == [], "only the individually owned live root PID may be signalled"
        assert term["termSent"] is True and term["killSent"] is True and term["forcedKill"] is True
        assert term["reaped"] is True and term["groupGone"] is False
        assert term["rootIdentityVerified"] is False and term["rootAnchorCaptured"] is False
        assert term["rootAnchorState"] == "never_verified"
        assert term["rootUnverifiedReason"] == "transientSnapshotOrFastExit"
        assert term["observationError"] == controlled
        watched = term["descendantObservation"]
        assert watched["errors"] >= 1 and watched["probeErrors"] >= 1 and watched["lastError"] == controlled
        assert outcome["durationMs"] < 5000
        assert _wait_pid_gone(root_pid), "direct-PID SIGKILL fallback must reap our own live root"
    finally:
        if outcome is not None:
            _kill_owned_pid_if_alive(outcome["rootPid"])
            _wait_pid_gone(outcome["rootPid"])


def test_round12_anchored_root_normal_exit_cleans_unobserved_same_group_survivor_truthfully(tmp_path, monkeypatch):
    sync = tmp_path / "rt12-root-group"
    sync.mkdir()
    release, ready = sync / "release", sync / "child.ready"
    root_pid_path, survivor_pid_path = sync / "root.pid", sync / "survivor.pid"
    child_code = "\n".join([
        "import signal, sys, time",
        "from pathlib import Path",
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
        "Path(sys.argv[1]).write_text('ready')",
        "time.sleep(30)",
    ])
    root_code = "\n".join([
        "import os, subprocess, sys, time",
        "from pathlib import Path",
        "sync = Path(sys.argv[1])",
        "(sync / 'root.pid').write_text(str(os.getpid()))",
        "deadline = time.monotonic() + 10",
        "while not (sync / 'release').exists():",
        "    if time.monotonic() > deadline: os._exit(7)",
        "    time.sleep(0.005)",
        "e = subprocess.Popen([sys.executable, '-c', " + repr(child_code) + ", str(sync / 'child.ready')], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)",
        "deadline = time.monotonic() + 10",
        "while not (sync / 'child.ready').exists():",
        "    if time.monotonic() > deadline: os._exit(8)",
        "    time.sleep(0.005)",
        "(sync / 'survivor.pid').write_text(str(e.pid))",
        "os._exit(0)",
    ])
    original_observe = rw._ObservedDescendantTracker.observe
    handshake = {"released": False, "attempts": 0, "root_start": None}
    def observing(self):
        rows = original_observe(self)
        handshake["attempts"] += 1
        if self.root_start and not handshake["released"]:
            handshake["root_start"] = self.root_start
            release.write_text("go")
            handshake["released"] = True
        return rows
    monkeypatch.setattr(rw._ObservedDescendantTracker, "observe", observing)
    outcome = None
    survivor_pid = None
    try:
        outcome = rw.supervise_process(
            [sys.executable, "-c", root_code, str(sync)], cwd=str(WT), env=None,
            inactivity_s=8.0, hard_ceiling_s=15.0, grace_s=0.25, kill_reap_s=2.0,
            residual_wait_s=0.1, descendant_poll_s=5.0, relay_stderr=False,
        )
        survivor_pid = int(survivor_pid_path.read_text())
        term = outcome["termination"]
        watched = term["descendantObservation"]
        assert handshake["released"] is True and handshake["root_start"]
        assert survivor_pid != outcome["rootPid"]
        assert outcome["returncode"] == 0 and outcome["status"] == "residual_children", term
        assert watched["attempts"] == 1 and watched["successes"] == 1
        assert watched["observedDescendantPids"] == [] and watched["errors"] == 0 and watched["probeErrors"] == 0
        assert term["rootIdentityVerified"] is True and term["rootAnchorCaptured"] is True
        assert term["rootAnchorState"] == "verified_empty" and "rootUnverifiedReason" not in term
        assert term["residualGroupFound"] is True and term["residualGroupCleaned"] is True
        assert term["termSent"] is True and term["killSent"] is True and term["forcedKill"] is True
        assert term["groupGone"] is True and term["reaped"] is True and term["readersJoined"] is True
        assert term["residualObservedTargets"]["groups"] == [outcome["rootPid"]]
        assert _wait_pid_gone(survivor_pid) and _wait_pid_gone(outcome["rootPid"])
    finally:
        if survivor_pid is None and survivor_pid_path.exists():
            try:
                survivor_pid = int(survivor_pid_path.read_text())
            except ValueError:
                survivor_pid = None
        if survivor_pid:
            _kill_owned_pid_if_alive(survivor_pid)
            _wait_pid_gone(survivor_pid)
        if outcome is not None:
            _kill_owned_pid_if_alive(outcome["rootPid"])
            _wait_pid_gone(outcome["rootPid"])
        elif root_pid_path.exists():
            try:
                _kill_owned_pid_if_alive(int(root_pid_path.read_text()))
            except ValueError:
                pass
