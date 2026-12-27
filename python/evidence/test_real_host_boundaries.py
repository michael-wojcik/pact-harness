"""Explicit real-installed-host boundary evidence lane.

This module is deliberately outside python/tests (and pyproject testpaths) so the
default Python regression suite stays hermetic and never depends on the ambient
auto-updating DSH desktop install. It is opt-in evidence reproduction, not
default CI: prerequisites must exist and be valid. Missing prerequisites raise a
fail-closed RuntimeError during fixture setup (never pytest.skip). A present
but mismatched installed ASAR hash is rejected by the direct boundary validator
with the existing BoundaryContractError; the documented pytest lane fails
closed and may surface that error carried by the probe_fork broker's RuntimeError.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
for _entry in (ROOT, ROOT / "python" / "src", ROOT / "python" / "tests"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from tools.parity_evidence import archive, boundaries, frozen_fixture, receipts
import parity_boundary_support
from parity_boundary_support import (
    REAL_HOST_PREREQUISITE_ERROR_PREFIX,
    _assert_a23_absence_contract,
    _json,
    _require_prerequisites,
    _seed_a23_links,
)

REAL_FROZEN_ANALYSIS = Path("/Users/mj/Sites/pact-harness/.worktrees/dsh-behavioral-parity-analysis-2026-12-16")
REAL_HOST_PREREQUISITES = (
    ("installed-host ASAR", boundaries.ASAR_PATH),
    ("installed-host dsh executable", Path("/usr/local/bin/dsh")),
    ("runtime node executable", Path(boundaries.NODE)),
    ("runtime pinned Python executable", Path(boundaries.PINNED_PYTHON)),
    ("read-only frozen analysis worktree", REAL_FROZEN_ANALYSIS),
)


def _require_real_host_prerequisites() -> None:
    _require_prerequisites(REAL_HOST_PREREQUISITES)


def test_real_host_prerequisite_gate_fails_closed_when_paths_are_missing(monkeypatch):
    monkeypatch.setattr(parity_boundary_support, "_path_exists", lambda path: True)
    _require_real_host_prerequisites()
    monkeypatch.setattr(parity_boundary_support, "_path_exists", lambda path: False)
    missing = [name for name, _path in REAL_HOST_PREREQUISITES]
    assert len(missing) == 5
    with pytest.raises(RuntimeError) as raised:
        _require_real_host_prerequisites()
    assert str(raised.value) == REAL_HOST_PREREQUISITE_ERROR_PREFIX + ", ".join(missing)


@pytest.fixture(scope="module")
def boundary_run(tmp_path_factory):
    # Explicit evidence lane: absence must fail closed as a setup error, never
    # skip. Present-but-invalid prerequisites run and fail closed: the direct
    # validator raises BoundaryContractError, while the probe_fork CLI broker
    # may surface that refusal as RuntimeError.
    _require_real_host_prerequisites()
    root = tmp_path_factory.mktemp("boundary-proof-a28") / "evidence"
    _seed_a23_links(root, mode="real_read_only_worktree", frozen_root=REAL_FROZEN_ANALYSIS)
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
