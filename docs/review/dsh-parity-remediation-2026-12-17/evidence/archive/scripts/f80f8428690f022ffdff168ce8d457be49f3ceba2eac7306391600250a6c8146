#!/usr/bin/env python3
"""A24/A28 parity evidence boundaries.

A28 reads the installed DeepSeek Harness ASAR and the pinned upstream PACT hook
sources read-only, validates their content hashes and exact contract literals,
drives real adapter handlers + the real Python worker in a fresh scratch tree,
and emits separate external-evidence receipts.  Nothing here edits vendor,
frozen evidence, product source, or live profiles/state.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from pathlib import PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from typing import Any

from . import archive
from .probe_fork import ensure_hermetic_evidence_env


class BoundaryContractError(ValueError):
    """A host/pinned-source contract is missing, mutated or self-contradictory."""


ASAR_PATH = Path("/Applications/DeepSeek Harness.app/Contents/Resources/app.asar")
# Installed host build observed read-only after the session host update
# (dsh --version 0.3.0-rc.4, app.asar 246219346 bytes, mtime 2026-12-17 07:28:26 EST).
# The previous rc.3 build was caff416a... / 246212513 bytes.  The report must
# match this pinned installed build byte-for-byte; a different build fails closed.
EXPECTED_ASAR_SHA256 = "900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314"
EXPECTED_ASAR_BYTES = 246219346
NODE = "/Users/mj/n/bin/node"
PINNED_PYTHON = "/Users/mj/.pyenv/versions/3.14.6/bin/python3"
HOST_PROBE = Path(__file__).resolve().with_name("host_contract_probe.mjs")
INSTALLED_PREFIX = "dsh/node_modules/@deepseek-ai/"
CONTRACT_FILES = [
    "dsh-tools/src/contracts.ts",
    "dsh-tools/src/events.ts",
    "dsh-tools/src/pipeline.ts",
    "dsh-agent/src/runtime-types.ts",
    "dsh-agent-loop/src/agent.ts",
    "dsh-jobs/src/index.ts",
    "dsh-jobs/src/view.ts",
    "dsh-subagent/src/index.ts",
    "dsh-subagent/src/types.ts",
]
PINNED_EXPECTED_SHA256 = {
    "hooks.json": "de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57",
    "track_files.py": "21688d133bf5301882c4788ff950b8c9aab3168e7aaab9f188f0f867f9854d73",
    "file_tracker.py": "812a88ab7a78debe4fa22c78805267b9704d7cc3c3e0d6af09b8b9b08dbe02e9",
    "validate_handoff.py": "4b7cec368f5a6e7f514418cfe24c344ac7ece8e2e7ab25e5042faf0e5b25b3ca",
    "acceptance_stall_gate.py": "b225280036e7338b425a0e9bc68caa879340f4ef2801e229ebd481a86a6597bf",
    "acceptance_stall_launcher.py": "6b89932342132c30a08dda1d8eac2a2f11b4d721a269a1150262885308cde252",
    "stop_background_gate.py": "2b712bd9f62ce6aaae6715d1476f24a03bd71b7d71503ee8e05fa2c06d800080",
    "shared/turn_end_jobs.py": "6df321817f913b0c08f8f58312401a0bf6103ab779ca4f472ce52766e2b24ef0",
    "shared/turn_end_gate.py": "017b66d0c688b73936d9ccec2b5ef92b12c956bc312fd5d279648b042a8fcf60",
}
CLAUDE_CODE_HOOK_TOKENS = [
    "SubagentStop", "transcript_path", "last_assistant_message",
    "background_tasks", "stop_hook_active", "hook_event_name",
]
A23_OLD_RECEIPTS = [
    "RCPT-L8-015", "RCPT-L8-016", "RCPT-L8-017", "RCPT-L8-018",
    "RCPT-L8-019", "RCPT-L8-020", "RCPT-L8-025", "RCPT-L8-027",
    "RCPT-L8-029",
]
A23_AFFECTED_ROWS = [
    "TASK-01-mirror-write-through", "TASK-02-metadata-merge",
    "LIF-01-stop-agent-taskstop", "LIF-02-wake-ledger", "LIF-03-adoption-reconcile",
]
A23_CLOSURE = "closed_documented_external_limit"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
REPO_ROOT = Path(__file__).resolve().parents[2]
FROZEN_COMMIT = "98959a6f2682f71ee35c705dddbdfed29d3964b3"
AUDIT_FIXTURE_ARCHIVE_REL = "python/tests/fixtures/dsh-parity-frozen-audit-98959a6.tar.gz"
AUDIT_FIXTURE_MANIFEST_REL = "python/tests/fixtures/dsh-parity-frozen-audit-98959a6.manifest.json"
AUDIT_FIXTURE_ARCHIVE_SHA256 = "37236eecc60f1ae9d4c0e07bcf87ba126914f14e7610996dcac978b1d51ee212"
AUDIT_FIXTURE_MANIFEST_SHA256 = "1aaffd9510af3edd6ce50ccef263e9f68bfd7b7c2551c6a8c74c93d6524f07c2"
AUDIT_FIXTURE_BYTES = 2764830
AUDIT_FIXTURE_MEMBERS = 771
AUDIT_FIXTURE_TOTAL_BYTES = 20750937
AUDIT_FIXTURE_KIND = "dsh-parity-verified-frozen-audit-fixture"
AUDIT_FIXTURE_FIELDS = {"schemaVersion", "kind", "frozenCommit", "selection", "archive", "extraction", "fileCount", "totalBytes", "files"}
AUDIT_FIXTURE_IDENTITY_KEYS = (
    "fixtureArchivePath", "fixtureArchiveSha256", "fixtureArchiveBytes", "fixtureArchiveMemberCount",
    "fixtureManifestPath", "fixtureManifestSha256", "fixtureManifestFileCount",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require(condition: Any, message: str) -> None:
    if not condition:
        raise BoundaryContractError(message)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _lines(text: str) -> list[str]:
    return text.splitlines()


def _find(lines: list[str], needle: str, label: str, *, exact: bool = False) -> int:
    hits = [i for i, line in enumerate(lines) if (line.strip() == needle if exact else needle in line)]
    _require(len(hits) == 1, f"{label}: expected exactly one line containing {needle!r}, found {len(hits)}")
    return hits[0]


def _citation(lines: list[str], index: int) -> dict[str, Any]:
    return {"line": index + 1, "text": lines[index].strip()}


def _snippet(lines: list[str], start: int, end: int) -> dict[str, Any]:
    _require(0 <= start <= end < len(lines), "invalid citation range")
    return {"lineStart": start + 1, "lineEnd": end + 1, "text": "\n".join(lines[start:end + 1])}


def _interface_region(lines: list[str], declaration: str) -> tuple[int, int]:
    start = _find(lines, declaration, declaration, exact=True)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].strip() == "}"), None)
    _require(end is not None, f"unterminated interface region: {declaration}")
    return start, end


def _contains_all(text: str, needles: list[str], label: str) -> None:
    for needle in needles:
        _require(needle in text, f"{label}: missing literal {needle!r}")


def _extract_contracts_ts(text: str) -> dict[str, Any]:
    lines = _lines(text)
    decl = "export type PreToolDecision ="
    start = _find(lines, decl, "PreToolDecision", exact=True)
    end = start
    while end < len(lines) and lines[end].strip() != "":
        end += 1
    block = "\n".join(lines[start:end])
    kinds = re.findall(r"kind:\s*'([^']+)'", block)
    _require(kinds == ["allow", "deny", "cancel", "ask"],
             f"PreToolDecision kinds drifted: {kinds!r}")
    _require(re.search(r"\|\s*\{ kind: 'deny'; reason: string; info\?: ToolErrorInfo \}", block) is not None,
             "PreToolDecision deny arm must expose only reason/info and be a denial")
    _contains_all(block, ["{ kind: 'allow' }", "{ kind: 'cancel' }", "{ kind: 'ask'; reason?: string;"],
                  "PreToolDecision arms")
    flat = _squash(block)
    _require("concludeTurn" not in block and "stopReason" not in block and "continue" not in flat,
             "PreToolDecision unexpectedly exposes graceful turn-ending fields")
    run_start, run_end = _interface_region(lines, "export interface ToolRunContext extends ToolExecution {")
    run_text = "\n".join(lines[run_start:run_end + 1])
    _require("concludeTurn(): void" in run_text, "ToolRunContext.concludeTurn(): void absent")
    succ_start, succ_end = _interface_region(lines, "export interface ToolExecutionSuccess {")
    succ_text = "\n".join(lines[succ_start:succ_end + 1])
    _contains_all(succ_text, [
        "readonly isError: false", "readonly concludesTurn?: true",
        "The agent loop stops after committing this successful result batch.",
    ], "ToolExecutionSuccess")
    fail_start, fail_end = _interface_region(lines, "export interface ToolExecutionFailure {")
    fail_text = "\n".join(lines[fail_start:fail_end + 1])
    _contains_all(fail_text, [
        "readonly isError: true", "readonly error: ToolFailure",
        "readonly concludesTurn?: never",
    ], "ToolExecutionFailure")
    return {
        "preToolDecision": _snippet(lines, start, end - 1),
        "preToolDecisionKinds": kinds,
        "toolRunContext": _snippet(lines, run_start, run_end),
        "toolExecutionSuccess": _snippet(lines, succ_start, succ_end),
        "toolExecutionFailure": _snippet(lines, fail_start, fail_end),
    }


def _extract_events_ts(text: str) -> dict[str, Any]:
    lines = _lines(text)
    idx = _find(lines, "'tools/pre-execute'(this:", "tools/pre-execute signature")
    sig = _squash(lines[idx])
    _require("exec:ToolExecution" in sig and "next:()=>Promise<PreToolDecision>" in sig and
             "Promise<PreToolDecision>" in sig, "tools/pre-execute must remain a PreToolDecision waterfall")
    doc_start = max(0, idx - 12)
    doc_region = "\n".join(lines[doc_start:idx])
    _require("waterfall" in lines[max(0, idx - 3):idx + 1][-1] or "waterfall" in "\n".join(lines[max(0, idx - 12):idx + 1]),
             "tools/pre-execute event no longer documents waterfall mode")
    return {"preExecuteSignature": _snippet(lines, idx, idx), "preExecuteDocRegion": _snippet(lines, doc_start, idx)}


def _extract_pipeline_ts(text: str) -> dict[str, Any]:
    lines = _lines(text)
    weak = _find(lines, "private concludingExecutions = new WeakSet<ToolExecution>()", "concludingExecutions")
    ct = _find(lines, "concludeTurn(this: ToolExecution): void {", "concludeTurn implementation")
    ct_region_end = ct + 1
    while ct_region_end < len(lines) and ct_region_end <= ct + 3 and "concludingExecutions.add(this)" not in lines[ct_region_end]:
        ct_region_end += 1
    _require("concludingExecutions.add(this)" in "\n".join(lines[ct:ct_region_end + 1]),
             "concludeTurn no longer adds execution to concludingExecutions")
    gate = _find(lines, "const gate = await this.ctx.waterfall(", "pre-execute waterfall call")
    gate_end = gate
    while gate_end < len(lines) and "this.tools.checkGuards(exec)" not in lines[gate_end]:
        gate_end += 1
    _require(gate_end < len(lines), "pre-execute waterfall/guards region unterminated")
    gate_text = "\n".join(lines[gate:gate_end + 1])
    flat_gate = _squash(gate_text)
    _contains_all(flat_gate, ["'tools/pre-execute'", "Promise.resolve<PreToolDecision>({kind:'allow'})",
                              "decision.kind==='cancel'", "this.tools.checkGuards(exec)"], "pipeline pre-execute")
    denial_start, denial_end = _interface_region(lines, "if (denial !== undefined) {")
    denial_text = "\n".join(lines[denial_start:denial_end + 1])
    flat_denial = _squash(denial_text)
    _contains_all(flat_denial, [
        "kind:'post-result'", "materializeFinalResult({", "isError:true", "error:{message:denialReason",
        "text:`Error:${denialReason}`",
    ], "pipeline denial materialization")
    _require("concludesTurn" not in denial_text, "pipeline denial unexpectedly carries concludesTurn")
    succ_start = _find(lines, "const concludesTurn = this.concludingExecutions.has(exec)", "success concludesTurn read")
    succ_end = succ_start
    while succ_end < len(lines) and "as ToolExecutionSuccess)" not in lines[succ_end]:
        succ_end += 1
    _require(succ_end < len(lines), "pipeline success materialization unterminated")
    succ_text = "\n".join(lines[succ_start:succ_end + 1])
    flat_succ = _squash(succ_text)
    _contains_all(flat_succ, ["isError:false", "concludesTurn?{concludesTurn:trueasconst}:{}",
                              "this.concludingExecutions.has(exec)", "materializeFinalResult"], "pipeline success")
    norm = _find(lines, "private normalizeDispatchResult(exec: ToolExecution, result: ToolExecutionResult): ToolExecutionResult {", "normalizeDispatchResult")
    norm_branch = next((i for i in range(norm, len(lines)) if lines[i].strip() == "if (result.isError) {"), None)
    _require(norm_branch is not None and norm_branch - norm < 6, "normalizeDispatchResult failure branch absent")
    norm_end = norm_branch
    while norm_end < len(lines) and not lines[norm_end].strip().startswith("const normalized = this.createSuccessResult"):
        norm_end += 1
    _require(norm_end > norm_branch and norm_end - norm_branch < 14, "normalizeDispatchResult failure branch unterminated")
    norm_text = "\n".join(lines[norm_branch:norm_end])
    _contains_all(_squash(norm_text), ["if(result.isError){", "isError:true", "error:result.error"], "normalize failure")
    _require("concludesTurn" not in norm_text, "normalizeDispatchResult failure branch preserves concludesTurn")
    mat = _find(lines, "private materializeFinalResult(result: ToolExecutionResult): ToolExecutionResult {", "materializeFinalResult")
    mat_fail = next((i for i in range(mat, len(lines)) if lines[i].strip() == "if (result.isError) {"), None)
    _require(mat_fail is not None and mat_fail - mat < 10, "materializeFinalResult failure branch absent")
    mat_det = next((i for i in range(mat_fail, len(lines)) if "const detached = materializePresentation({" in lines[i]), None)
    _require(mat_det is not None and mat_det > mat_fail, "materializeFinalResult success branch absent")
    mat_fail_text = "\n".join(lines[mat_fail:mat_det])
    _contains_all(_squash(mat_fail_text), ["if(result.isError){", "materializePresentation({isError:trueasconst,error:result.error"],
                  "materializeFinalResult failure")
    _require("concludesTurn" not in mat_fail_text, "materializeFinalResult failure can return concludesTurn")
    mat_det_end = mat_det
    while mat_det_end < len(lines) and not lines[mat_det_end].strip().startswith("})"):
        mat_det_end += 1
    _require(mat_det_end > mat_det and mat_det_end - mat_det < 12, "materialize success branch unterminated")
    mat_succ_text = "\n".join(lines[mat_det:mat_det_end + 1])
    _contains_all(_squash(mat_succ_text), ["isError:falseasconst", "...result.concludesTurn===true?{concludesTurn:trueasconst}:{}"],
                  "materialize success")
    return {
        "concludingExecutions": _citation(lines, weak),
        "concludeTurn": _snippet(lines, ct, min(ct + 2, len(lines) - 1)),
        "preExecuteGate": _snippet(lines, gate, gate_end),
        "denial": _snippet(lines, denial_start, denial_end),
        "success": _snippet(lines, succ_start, succ_end),
        "normalizeFailure": _snippet(lines, norm_branch, norm_end - 1),
        "materializeFailure": _snippet(lines, mat_fail, mat_det - 1),
        "materializeSuccess": _snippet(lines, mat_det, mat_det_end),
    }


def _extract_runtime_and_loop(runtime_text: str, agent_text: str) -> dict[str, Any]:
    lines = _lines(runtime_text)
    idx = _find(lines, "'agent/turn-stopping'(this:", "agent/turn-stopping signature")
    line = lines[idx]
    match = re.search(r"payload:\s*\{([^}]*)\}\s*\):\s*Promise<void>\s*\|\s*void", line)
    _require(match is not None, "agent/turn-stopping signature no longer returns Promise<void> | void")
    fields = [part.strip().split(":")[0].strip() for part in match.group(1).split(";") if part.strip()]
    _require(fields == ["agent", "turn", "signal"], f"agent/turn-stopping payload fields drifted: {fields!r}")
    _require("background_tasks" not in line, "agent/turn-stopping gained background_tasks")
    doc_start = max(0, idx - 17)
    doc_region = "\n".join(lines[doc_start:idx])
    _contains_all(" ".join(doc_region.replace("*", " ").split()), ["The inverse control", "concludesTurn", "@mode serial"], "turn-stopping doc")
    agent_lines = _lines(agent_text)
    dispatch = _find(agent_lines, "this.dispatch.serial('agent/turn-stopping', { turn, signal })", "turn-stopping dispatch")
    _require("if (turnEnds && this.inbox.nextStep.length === 0) {" in agent_lines[dispatch - 1],
             "turn-stopping dispatch precondition changed")
    _require("signal.throwIfAborted()" in agent_lines[dispatch + 1], "turn-stopping abort check changed")
    return {
        "turnStopping": _snippet(lines, idx, idx),
        "turnStoppingPayloadFields": fields,
        "turnStoppingDoc": _snippet(lines, doc_start, idx),
        "turnStoppingDispatch": _snippet(agent_lines, dispatch - 1, dispatch + 1),
    }


def _extract_jobs(index_text: str, view_text: str) -> dict[str, Any]:
    lines = _lines(index_text)
    decl = _find(lines, "declare module '@deepseek-ai/cordis' {", "jobs Cordis declaration")
    _require("interface Context {" in lines[decl + 1] and lines[decl + 2].strip() == "jobs: JobRegistry",
             "Cordis Context.jobs augmentation drifted")
    cls = _find(lines, "export abstract class JobRegistry extends Service {", "JobRegistry class")
    sup = _find(lines, "super(ctx, 'jobs')", "JobRegistry service key")
    _require(cls < sup < cls + 15, "JobRegistry no longer registers as ctx.jobs")
    list_idx = _find(lines, "abstract list(caller?: SessionId): JobView[]", "JobRegistry.list")
    _require("List caller-owned and unowned jobs in registration order." in "\n".join(lines[list_idx - 5:list_idx]),
             "JobRegistry.list ownership doc drifted")
    vlines = _lines(view_text)
    status_idx = _find(vlines, "export type JobStatus = 'running' | 'stopping' | 'completed' | 'killed' | 'failed'", "JobStatus")
    vs, ve = _interface_region(vlines, "export interface JobView {")
    vtext = "\n".join(vlines[vs:ve + 1])
    _contains_all(vtext, [
        "readonly id: JobId", "readonly kind: string", "readonly label: string",
        "The producer-supplied one-line label.", "readonly owner?: SessionId",
        "readonly status: JobStatus",
        "readonly output: { readonly total: number; readonly earliest: number; readonly spillPaths?: readonly string[] }",
    ], "JobView")
    return {
        "cordisContextJobs": _snippet(lines, decl, decl + 4),
        "jobRegistry": _snippet(lines, cls, cls + 1),
        "serviceRegistration": _citation(lines, sup),
        "serviceDoc": _snippet(lines, cls - 6, cls + 4),
        "listContract": _snippet(lines, list_idx - 5, list_idx),
        "jobStatus": _citation(vlines, status_idx),
        "jobView": _snippet(vlines, vs, ve),
    }


def _extract_subagent(index_text: str, types_text: str) -> dict[str, Any]:
    lines = _lines(index_text)
    end = _find(lines, "'subagent/end'(this: Scoped<SubagentRuntime>, info: SubagentRunEndInfo): void", "subagent/end signature")
    doc = "\n".join(lines[end - 7:end])
    _contains_all(doc, ["A published child settled.", "@mode emit"], "subagent/end doc")
    _require("SubagentStop" not in lines[end], "subagent/end is a Claude-Code SubagentStop channel")
    tl = _lines(types_text)
    info_s, info_e = _interface_region(tl, "export interface SubagentRunInfo {")
    end_s, end_e = _interface_region(tl, "export interface SubagentRunEndInfo extends SubagentRunInfo {")
    info_text = "\n".join(tl[info_s:info_e + 1])
    _contains_all(info_text, ["readonly runId: SubagentRunId", "readonly provider: string", "readonly parentSessionId: SessionId", "readonly id: SessionId", "readonly local: boolean"], "SubagentRunInfo")
    end_text = "\n".join(tl[end_s:end_e + 1])
    _contains_all(end_text, ["readonly stopReason: SubagentResult['stopReason']",
                             "readonly lastAssistantMessage?: readonly ContentBlock[]"], "SubagentRunEndInfo")
    _require("Observe-only outcome detail for a settled subagent run" in "\n".join(tl[max(0, end_s - 4):end_s + 1]),
             "subagent/end outcome doc no longer observe-only")
    for bad in ["transcript_path", "last_assistant_message", "background_tasks", "stop_hook_active", "hook_event_name", "SubagentStop"]:
        _require(bad not in info_text and bad not in end_text, f"installed subagent types gained Claude-Code field {bad}")
    return {
        "subagentEndSignature": _snippet(lines, end - 3, end),
        "subagentEndDoc": _snippet(lines, end - 7, end)
        ,"subagentRunInfo": _snippet(tl, info_s, info_e),
        "subagentRunEndInfo": _snippet(tl, end_s, end_e)
        ,"installedCamelCaseOptional": "lastAssistantMessage",
    }


def _validate_sources_envelope(installed_host: Any) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    _require(isinstance(installed_host, dict), "installedHost report missing")
    sources = installed_host.get("sources")
    contracts = installed_host.get("contracts")
    _require(isinstance(sources, dict) and isinstance(contracts, dict), "installedHost sources/contracts must be objects")
    validated: dict[str, dict[str, Any]] = {}
    texts: dict[str, str] = {}
    for short in CONTRACT_FILES:
        entry = INSTALLED_PREFIX + short
        meta = sources.get(entry)
        _require(isinstance(meta, dict), f"installed source metadata missing: {entry}")
        _require(isinstance(meta.get("sha256"), str) and HEX64.fullmatch(meta["sha256"]), f"bad sha256 for {entry}")
        _require(isinstance(meta.get("bytes"), int) and not isinstance(meta.get("bytes"), bool) and meta["bytes"] > 0,
                 f"bad bytes for {entry}")
        text = contracts.get(short)
        _require(isinstance(text, str) and bool(text), f"installed type/API text missing: {short}")
        encoded = text.encode("utf-8")
        _require(len(encoded) == meta["bytes"], f"installed source byte count mismatch: {entry}")
        _require(hashlib.sha256(encoded).hexdigest() == meta["sha256"], f"installed source hash mismatch: {entry}")
        validated[short] = {"entry": entry, "bytes": meta["bytes"], "sha256": meta["sha256"]}
        texts[short] = text
    return validated, texts


def extract_installed_contracts(installed_host: Any) -> dict[str, Any]:
    """Fail-closed parser over content-hashed installed ASAR type/API sources."""
    validated, texts = _validate_sources_envelope(installed_host)
    by = {short: texts[short] for short in CONTRACT_FILES}
    contracts = _extract_contracts_ts(by["dsh-tools/src/contracts.ts"])
    events = _extract_events_ts(by["dsh-tools/src/events.ts"])
    pipeline = _extract_pipeline_ts(by["dsh-tools/src/pipeline.ts"])
    agent_loop = _extract_runtime_and_loop(by["dsh-agent/src/runtime-types.ts"], by["dsh-agent-loop/src/agent.ts"])
    jobs = _extract_jobs(by["dsh-jobs/src/index.ts"], by["dsh-jobs/src/view.ts"])
    subagent = _extract_subagent(by["dsh-subagent/src/index.ts"], by["dsh-subagent/src/types.ts"])
    return {"sourceHashes": validated, "contracts": contracts, "events": events, "pipeline": pipeline,
            "agent": agent_loop, "jobs": jobs, "subagent": subagent}


def validate_token_scan(token_scan: Any) -> dict[str, Any]:
    _require(isinstance(token_scan, dict), "token scan report missing")
    tokens = token_scan.get("tokens")
    counts = token_scan.get("counts")
    files = token_scan.get("files")
    _require(tokens == CLAUDE_CODE_HOOK_TOKENS, f"unexpected token scan set: {tokens!r}")
    _require(isinstance(counts, dict) and isinstance(files, dict), "token scan counts/files missing")
    for token in CLAUDE_CODE_HOOK_TOKENS:
        _require(counts.get(token) == 0, f"installed ASAR contains whole-token {token}: {counts.get(token)}")
        _require(files.get(token) == [], f"installed ASAR token {token} has file hits")
    _require(isinstance(token_scan.get("scannedFiles"), int) and token_scan["scannedFiles"] > 0, "token scan saw no files")
    _require(isinstance(token_scan.get("scannedBytes"), int) and token_scan["scannedBytes"] > 0, "token scan saw no bytes")
    return {
        "tokens": list(CLAUDE_CODE_HOOK_TOKENS), "counts": {t: 0 for t in CLAUDE_CODE_HOOK_TOKENS},
        "scannedFiles": token_scan["scannedFiles"], "scannedBytes": token_scan["scannedBytes"],
        "extensions": token_scan.get("extensions"), "maxEntryBytes": token_scan.get("maxEntryBytes"),
        "skippedOversize": token_scan.get("skippedOversize"),
        "scope": "whole-token scan of packed text sources up to 3 MB; camelCase lastAssistantMessage is present in DSH API and is separately reported as not forwarded, not claimed absent",
    }


def _next_contains(lines: list[str], start: int, needle: str, label: str) -> int:
    for i in range(start + 1, len(lines)):
        if needle in lines[i]:
            return i
    raise BoundaryContractError(f"{label}: missing {needle!r} after line {start + 1}")


def validate_pinned_sources(hooks_root: Path, pinned: Any) -> dict[str, dict[str, Any]]:
    """Bind every cited pinned hook source to its on-disk bytes and pinned expected hash."""
    hooks_root = Path(hooks_root).resolve()
    _require(isinstance(pinned, dict) and isinstance(pinned.get("sources"), dict), "pinned source report missing")
    reported = pinned["sources"]
    _require(set(reported) == set(PINNED_EXPECTED_SHA256),
             "pinned source inventory differs from the pinned citation set")
    validated: dict[str, dict[str, Any]] = {}
    for name, expected in PINNED_EXPECTED_SHA256.items():
        meta = reported.get(name)
        _require(isinstance(meta, dict), f"pinned source metadata missing: {name}")
        path = (hooks_root / name).resolve()
        _require(isinstance(meta.get("path"), str) and Path(meta["path"]).resolve() == path,
                 f"pinned source path differs from worktree hooks root: {name}")
        _require(path.is_file(), f"pinned source absent: {name}")
        data = path.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        _require(meta.get("sha256") == actual, f"pinned source report hash mismatch: {name}")
        _require(actual == expected, f"pinned source hash differs from pinned expected hash: {name}: {actual}")
        _require(meta.get("bytes") == len(data), f"pinned source byte count mismatch: {name}")
        validated[name] = {"path": str(path), "bytes": len(data), "sha256": actual}
    return validated


def _manifest_commands(manifest: dict[str, Any], event: str) -> list[str]:
    hooks = manifest.get("hooks")
    _require(isinstance(hooks, dict), "hooks.json has no hooks object")
    groups = hooks.get(event)
    _require(isinstance(groups, list) and groups, f"hooks.json missing event {event}")
    commands: list[str] = []
    for group in groups:
        _require(isinstance(group, dict) and isinstance(group.get("hooks"), list), f"bad hook group in {event}")
        for hook in group["hooks"]:
            _require(isinstance(hook, dict) and isinstance(hook.get("command"), str), f"bad hook command in {event}")
            commands.append(hook["command"])
    return commands


def extract_pinned_contracts(hooks_root: Path, pinned: Any) -> dict[str, Any]:
    """Fail-closed extraction of pinned tracker, SubagentStop and turn-stop literals."""
    hooks_root = Path(hooks_root).resolve()
    validated = validate_pinned_sources(hooks_root, pinned)
    texts = {name: (hooks_root / name).read_text(encoding="utf-8") for name in validated}
    manifest = json.loads(texts["hooks.json"])
    pre = _manifest_commands(manifest, "PreToolUse")
    post_use = _manifest_commands(manifest, "PostToolUse")
    post_fail = _manifest_commands(manifest, "PostToolUseFailure")
    sub_stop = _manifest_commands(manifest, "SubagentStop")
    _require(len(sub_stop) == 1 and "hooks/validate_handoff.py" in sub_stop[0],
             "SubagentStop no longer maps exclusively to validate_handoff.py")
    _require(len(pre) >= 1 and "hooks/acceptance_stall_launcher.py" in pre[0],
             "first PreToolUse command is no longer acceptance_stall_launcher.py")
    _require(len(post_use) >= 2 and "hooks/track_files.py" in post_use[0] and "hooks/file_tracker.py" in post_use[1],
             "PostToolUse first two commands are no longer track_files.py + file_tracker.py")
    _require(len(post_fail) >= 1 and "hooks/track_files.py" in post_fail[0],
             "PostToolUseFailure is no longer track_files.py")
    hooks_commands = {"PreToolUse": pre, "PostToolUse": post_use, "PostToolUseFailure": post_fail,
                      "SubagentStop": sub_stop}

    tf = _lines(texts["track_files.py"])
    tf_extract = _find(tf, "def extract_file_path(tool_input: dict) -> str:", "track_files.extract_file_path")
    tf_ret = _next_contains(tf, tf_extract, 'return tool_input.get("file_path", "")', "track_files extract return")
    tf_def = _find(tf, "def track_file(file_path: str, tool_name: str):", "track_files.track_file")
    tf_guard = _next_contains(tf, tf_def, "if not file_path:", "track_files empty guard")
    tf_update = _next_contains(tf, tf_guard, "data = _update_data(data, file_path, tool_name)", "track_files update one")
    tf_main = _find(tf, "file_path = extract_file_path(tool_input)", "track_files main extract")
    tf_if = _next_contains(tf, tf_main, "if file_path:", "track_files main guard")
    tf_call = _next_contains(tf, tf_if, "track_file(file_path, tool_name)", "track_files main call")
    _require(sum("track_file(file_path, tool_name)" in line for line in tf) == 1,
             "track_files.py has more than one single-path call site")
    _require("file_paths" not in "\n".join(tf[tf_main:tf_call + 3]), "track_files.py main pluralized paths")

    ft = _lines(texts["file_tracker.py"])
    ft_read = _find(ft, 'file_path = input_data.get("tool_input", {}).get("file_path", "")', "file_tracker read")
    ft_guard = _next_contains(ft, ft_read, "if not file_path:", "file_tracker guard")
    ft_call = _next_contains(ft, ft_guard, "track_edit(", "file_tracker track_edit")
    _require("file_path, agent_name" in "\n".join(ft[ft_call:ft_call + 3]), "track_edit no longer records the single file_path")

    vh = _lines(texts["validate_handoff.py"])
    vh_summary = _snippet(vh, 0, 8)
    _contains_all(vh_summary["text"], ["SubagentStop hook. Validates the prose HANDOFF", "as the only SubagentStop hook"], "validate_handoff header")
    vh_doc_start = _find(vh, "Input: JSON from stdin with", "validate_handoff input doc")
    vh_doc_end = vh_doc_start
    while vh_doc_end < len(vh) and not vh[vh_doc_end].strip().startswith("Output: JSON"):
        vh_doc_end += 1
    _require(vh_doc_end > vh_doc_start and vh_doc_end - vh_doc_start < 12, "validate_handoff input doc unterminated")
    vh_input_doc = _snippet(vh, vh_doc_start, vh_doc_end - 1)
    _contains_all(vh_input_doc["text"], ["last_assistant_message", "transcript", "agent_type", "stop_hook_active",
                                         "session_id", "background_tasks", "session_crons", "agent_id",
                                         "agent_transcript_path", "transcript_path"], "validate_handoff documented inputs")
    vh_transcript = _find(vh, 'transcript = input_data.get("last_assistant_message", "") or input_data.get("transcript", "")', "validate_handoff transcript read")
    vh_agent = _find(vh, 'agent_type = input_data.get("agent_type", "")', "validate_handoff agent_type read")
    vh_bg = _find(vh, "background = _background_verdict(input_data)", "validate_handoff background read")
    vh_loop = _find(vh, "if input_data.get(\"stop_hook_active\"):" if False else 'if input_data.get("stop_hook_active"):', "validate_handoff stop_hook_active read")
    vh_block = _find(vh, 'print(json.dumps({"decision": "block", "reason": detail}))', "validate_handoff block output")

    stall = _lines(texts["acceptance_stall_gate.py"])
    st_deny = _find(stall, "def _deny(pending: list[PendingTeachback], ended: bool, notice: str = \"\", tool_name: str = \"\") -> None:" if False else 'def _deny(pending: list[PendingTeachback], ended: bool, notice: str = "", tool_name: str = "") -> None:', "acceptance_stall_gate._deny")
    st_end = next((i for i in range(st_deny, min(st_deny + 18, len(stall))) if line_is_print(stall[i])), None)
    _require(st_end is not None, "acceptance_stall_gate._deny print absent")
    stall_region = _snippet(stall, st_deny, st_end)
    _contains_all(stall_region["text"], ['"hookEventName": "PreToolUse"', '"permissionDecision": "deny"',
                                         '"permissionDecisionReason": reason', '{"continue": False, "stopReason": reason, **output}'],
                  "acceptance_stall_gate._deny")
    launcher = _lines(texts["acceptance_stall_launcher.py"])
    launcher_import = _find(launcher, "import acceptance_stall_gate", "acceptance_stall_launcher import")
    launcher_main = _find(launcher, "sys.exit(acceptance_stall_gate.main())", "acceptance_stall_launcher main")

    sg = _lines(texts["stop_background_gate.py"])
    sg_filter = _find(sg, "def _job_filter():", "stop_background_gate._job_filter")
    sg_filter_region = _snippet(sg, sg_filter, _find(sg, "return module", "stop_background_gate._job_filter return"))
    _contains_all(sg_filter_region["text"], ['"shared", "turn_end_jobs.py"', "spec.loader.exec_module(module)"], "stop_background_gate job filter loader")
    sg_main = _find(sg, "def main() -> None:", "stop_background_gate.main")
    sg_main_end = _find(sg, "if __name__ == \"__main__\":", "stop_background_gate main guard")
    sg_main_region = _snippet(sg, sg_main, sg_main_end - 1)
    _contains_all(sg_main_region["text"], ['input_data.get("hook_event_name") != "Stop"', "if not jobs.running_jobs(input_data):",
                                          "verdict = turn_end_gate.evaluate(input_data)", "if verdict is not None and verdict.blocks:",
                                          'print(json.dumps({"decision": "block", "reason": verdict.reason}))', "turn_end_gate.mark_told(verdict)"],
                  "stop_background_gate.main")

    tj = _lines(texts["shared/turn_end_jobs.py"])
    tj_lead = _find(tj, 'LEAD_JOB_TYPES = frozenset({"shell"})', "turn_end_jobs.LEAD_JOB_TYPES")
    tj_own = _find(tj, 'OWN_PROCESS_JOB_TYPES = frozenset({"shell", "subagent", "monitor", "workflow", "MCP task"})', "turn_end_jobs.OWN_PROCESS_JOB_TYPES")
    tj_any = _find(tj, "ANY_JOB_TYPES = LEAD_JOB_TYPES | OWN_PROCESS_JOB_TYPES | IN_PROCESS_TEAMMATE_JOB_TYPES", "turn_end_jobs.ANY_JOB_TYPES")
    tj_def = _find(tj, "def running_jobs(input_data, job_types=ANY_JOB_TYPES) -> list:", "turn_end_jobs.running_jobs")
    tj_region = _snippet(tj, tj_def, len(tj) - 1)
    _contains_all(tj_region["text"], ['entries = input_data.get("background_tasks")', "if not isinstance(entries, list):", 'e.get("status") == "running"',
                                      'isinstance(e.get("id"), str)', 'and e["id"]', 'and e.get("type") in job_types'], "turn_end_jobs.running_jobs")

    gt = _lines(texts["shared/turn_end_gate.py"])
    gt_max = _find(gt, "MAX_LISTED_JOBS = 5", "turn_end_gate.MAX_LISTED_JOBS")
    gt_text = _find(gt, "LEAD_BLOCK_TEXT = (", "turn_end_gate.LEAD_BLOCK_TEXT")
    gt_text_region = _snippet(gt, gt_text, _next_contains(gt, gt_text, "Each job is reported once.", "turn_end_gate LEAD_BLOCK_TEXT body"))
    _contains_all(gt_text_region["text"], ["Background work is still running in this session and nothing is", "scheduled to wake you: {jobs}.", "Each job is reported once."], "turn_end_gate lead block text")
    gt_eval = _find(gt, 'def evaluate(input_data: Any) -> "Verdict | None":', "turn_end_gate.evaluate")
    gt_roles = _find(gt, "def _job_types_for(role: str, event: Any) -> frozenset:", "turn_end_gate._job_types_for")
    gt_lead_branch = _next_contains(gt, gt_roles, "if role == ROLE_LEAD:", "turn_end_gate lead role branch")
    gt_lead_counted = _next_contains(gt, gt_lead_branch, "return turn_end_jobs.LEAD_JOB_TYPES", "turn_end_gate lead counted types")
    _require(gt_lead_counted - gt_lead_branch <= 2, "turn_end_gate lead branch no longer selects LEAD_JOB_TYPES directly")
    return {
        "hooksManifest": hooks_commands,
        "trackFiles": {
            "extract": _snippet(tf, tf_extract, tf_ret),
            "singlePathFunction": _snippet(tf, tf_def, tf_update),
            "mainCall": _snippet(tf, tf_main, tf_call),
            "contract": "extract_file_path returns one file_path string; track_file(file_path, tool_name) records one path; main invokes it once only for Edit/Write when non-empty.",
        },
        "fileTracker": {
            "read": _snippet(ft, ft_read - 1, ft_guard + 2),
            "call": _snippet(ft, ft_call, min(ft_call + 3, len(ft) - 1)),
            "contract": "main reads input_data.tool_input.file_path as one string and track_edit records that single path.",
        },
        "validateHandoff": {
            "summary": vh_summary,
            "documentedInputs": vh_input_doc,
            "transcriptRead": _citation(vh, vh_transcript),
            "agentTypeRead": _citation(vh, vh_agent),
            "backgroundVerdict": _citation(vh, vh_bg),
            "stopHookActiveRead": _citation(vh, vh_loop),
            "decisionBlock": _citation(vh, vh_block),
        },
        "acceptanceStall": {
            "deny": stall_region,
            "launcherImport": _citation(launcher, launcher_import),
            "launcherMain": _citation(launcher, launcher_main),
        },
        "backgroundGuard": {
            "loader": sg_filter_region,
            "main": sg_main_region,
            "leadJobTypes": _citation(tj, tj_lead),
            "ownProcessJobTypes": _citation(tj, tj_own),
            "anyJobTypes": _citation(tj, tj_any),
            "runningJobs": tj_region,
            "maxListedJobs": _citation(gt, gt_max),
            "leadBlockText": gt_text_region,
            "evaluate": _citation(gt, gt_eval),
            "leadCountedTypesBranch": _snippet(gt, gt_roles, gt_lead_counted),
            "contract": "Pinned stop_background_gate.py counts type 'shell' for the lead role; installed DSH jobs projected to hook-facing shell are countable, while installed workflow projects to 'workflow' and is not counted for this lead guard.",
        },
    }


def line_is_print(line: str) -> bool:
    return line.strip().startswith("print(json.dumps(output))")


def _valid_fixture_rel_path(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        return False
    parts = PurePosixPath(value).parts
    return bool(parts) and not any(part in ("", ".", "..") for part in parts) and "/".join(parts) == value


def verify_audit_fixture_identity(provenance: dict[str, Any], frozen_root: Path, *, repo_root: Path | None = None) -> dict[str, Any]:
    """Independently hash the committed audit fixture and verify its manifest, members and extraction."""
    repo_root = Path(repo_root).resolve() if repo_root is not None else REPO_ROOT
    identity = {key: provenance.get(key) for key in AUDIT_FIXTURE_IDENTITY_KEYS}
    _require(identity["fixtureArchivePath"] == AUDIT_FIXTURE_ARCHIVE_REL, "fixture provenance names an unexpected archive path")
    _require(identity["fixtureManifestPath"] == AUDIT_FIXTURE_MANIFEST_REL, "fixture provenance names an unexpected manifest path")
    _require(identity["fixtureArchiveSha256"] == AUDIT_FIXTURE_ARCHIVE_SHA256, "fixture provenance archive sha256 is not the pinned value")
    _require(identity["fixtureManifestSha256"] == AUDIT_FIXTURE_MANIFEST_SHA256, "fixture provenance manifest sha256 is not the pinned value")
    _require(type(identity["fixtureArchiveBytes"]) is int and identity["fixtureArchiveBytes"] == AUDIT_FIXTURE_BYTES, "fixture provenance archive byte count is wrong")
    _require(type(identity["fixtureArchiveMemberCount"]) is int and identity["fixtureArchiveMemberCount"] == AUDIT_FIXTURE_MEMBERS, "fixture provenance archive member count is wrong")
    _require(type(identity["fixtureManifestFileCount"]) is int and identity["fixtureManifestFileCount"] == AUDIT_FIXTURE_MEMBERS, "fixture provenance manifest file count is wrong")
    archive_path = repo_root / AUDIT_FIXTURE_ARCHIVE_REL
    manifest_path = repo_root / AUDIT_FIXTURE_MANIFEST_REL
    _require(archive_path.is_file() and not archive_path.is_symlink(), f"committed audit fixture archive absent: {archive_path}")
    _require(manifest_path.is_file() and not manifest_path.is_symlink(), f"committed audit fixture manifest absent: {manifest_path}")
    archive_bytes = archive_path.read_bytes()
    manifest_bytes = manifest_path.read_bytes()
    actual_archive_sha = hashlib.sha256(archive_bytes).hexdigest()
    actual_manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    _require(actual_archive_sha == AUDIT_FIXTURE_ARCHIVE_SHA256 == identity["fixtureArchiveSha256"], "audit fixture archive bytes do not match the pinned hash")
    _require(len(archive_bytes) == AUDIT_FIXTURE_BYTES, "audit fixture archive length differs from pin")
    _require(actual_manifest_sha == AUDIT_FIXTURE_MANIFEST_SHA256 == identity["fixtureManifestSha256"], "audit fixture manifest bytes do not match the pinned hash")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BoundaryContractError("audit fixture manifest is not valid UTF-8 JSON") from exc
    _require(isinstance(manifest, dict) and set(manifest) == AUDIT_FIXTURE_FIELDS, "audit fixture manifest fields drifted")
    _require(manifest.get("schemaVersion") == 1 and manifest.get("kind") == AUDIT_FIXTURE_KIND, "audit fixture manifest schema/kind drifted")
    _require(manifest.get("frozenCommit") == FROZEN_COMMIT, "audit fixture manifest frozen commit drifted")
    selection = manifest.get("selection")
    _require(isinstance(selection, dict) and selection.get("isGitWorktree") is False, "audit fixture manifest must declare it is not a git worktree")
    declared_archive = manifest.get("archive")
    _require(isinstance(declared_archive, dict) and declared_archive.get("filename") == archive_path.name
             and declared_archive.get("sha256") == actual_archive_sha and declared_archive.get("bytes") == len(archive_bytes),
             "audit fixture manifest archive declaration disagrees with actual bytes")
    extraction = manifest.get("extraction")
    _require(isinstance(extraction, dict) and extraction.get("regularFilesOnly") is True and extraction.get("symlinks") == 0,
             "audit fixture manifest extraction declaration drifted")
    files = manifest.get("files")
    _require(isinstance(files, list) and len(files) == AUDIT_FIXTURE_MEMBERS and manifest.get("fileCount") == AUDIT_FIXTURE_MEMBERS,
             "audit fixture manifest file inventory count drifted")
    entries: dict[str, dict[str, Any]] = {}
    total_bytes = 0
    for entry in files:
        _require(isinstance(entry, dict) and set(entry) == {"path", "bytes", "sha256", "mode"}, "audit fixture manifest file entry malformed")
        rel = entry.get("path")
        _require(_valid_fixture_rel_path(rel) and rel not in entries, f"audit fixture manifest path invalid or duplicated: {rel!r}")
        size = entry.get("bytes")
        _require(type(size) is int and size >= 0, f"audit fixture manifest byte count invalid: {rel}")
        _require(isinstance(entry.get("sha256"), str) and HEX64.fullmatch(entry["sha256"]), f"audit fixture manifest sha256 invalid: {rel}")
        mode = entry.get("mode")
        _require(isinstance(mode, str) and re.fullmatch(r"0[0-7]{3}", mode) and (int(mode, 8) & 0o222) == 0, f"audit fixture manifest mode not read-only: {rel}")
        entries[rel] = entry
        total_bytes += size
    _require([e["path"] for e in files] == sorted(entries), "audit fixture manifest paths are not strictly sorted unique")
    _require(total_bytes == AUDIT_FIXTURE_TOTAL_BYTES and manifest.get("totalBytes") == total_bytes, "audit fixture manifest total bytes drifted")
    # Verify actual archive members by streaming their payloads; never extract here.
    seen_archive: set[str] = set()
    try:
        with tarfile.open(archive_path, mode="r:gz") as tf:
            members = tf.getmembers()
            _require(len(members) == AUDIT_FIXTURE_MEMBERS, "audit fixture archive member count differs from pinned manifest")
            for member in members:
                name = member.name
                entry = entries.get(name)
                _require(entry is not None and name not in seen_archive and member.isreg() and member.type == tarfile.REGTYPE,
                         f"audit fixture archive member unexpected/non-regular/duplicate: {name}")
                _require(member.mode == int(entry["mode"], 8) and member.size == entry["bytes"] and member.mtime == 0
                         and member.uid == 0 and member.gid == 0 and not member.uname and not member.gname and not member.linkname,
                         f"audit fixture archive member metadata differs from manifest: {name}")
                stream = tf.extractfile(member)
                _require(stream is not None, f"audit fixture archive member has no payload: {name}")
                payload = stream.read()
                _require(len(payload) == entry["bytes"] and hashlib.sha256(payload).hexdigest() == entry["sha256"],
                         f"audit fixture archive member bytes/hash differ from manifest: {name}")
                seen_archive.add(name)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise BoundaryContractError(f"audit fixture archive is unreadable: {exc}") from exc
    _require(seen_archive == set(entries), "audit fixture archive members do not cover the manifest")
    # The extraction itself must match all manifest bytes and read-only modes;
    # git cleanliness is deliberately neither tested nor asserted in this mode.
    _require(frozen_root.is_dir() and not frozen_root.is_symlink(), "fixture extraction root is unavailable")
    seen_extracted: set[str] = set()
    for p in sorted(frozen_root.rglob("*")):
        rel = p.relative_to(frozen_root).as_posix()
        if p.is_symlink():
            raise BoundaryContractError(f"fixture extraction contains a symlink: {rel}")
        if p.is_dir():
            continue
        entry = entries.get(rel)
        _require(entry is not None and rel not in seen_extracted and p.is_file(), f"fixture extraction unexpected/non-regular entry: {rel}")
        _require(stat.S_IMODE(p.stat().st_mode) == int(entry["mode"], 8), f"fixture extraction mode mismatch: {rel}")
        data = p.read_bytes()
        _require(len(data) == entry["bytes"] and hashlib.sha256(data).hexdigest() == entry["sha256"], f"fixture extraction bytes/hash mismatch: {rel}")
        seen_extracted.add(rel)
    _require(seen_extracted == set(entries), "fixture extraction is missing files required by the manifest")
    return {
        **identity,
        "verifiedByBoundaryValidator": True,
        "archiveSha256VerifiedFromBytes": True,
        "manifestSha256VerifiedFromBytes": True,
        "manifestVerified": True,
        "archiveMembersVerified": AUDIT_FIXTURE_MEMBERS,
        "extractedFilesVerified": len(seen_extracted),
        "extractedTotalBytes": total_bytes,
        "gitCleanlinessAssessed": False,
        "frozenCommit": FROZEN_COMMIT,
    }


def _verify_real_frozen_provenance(provenance: dict[str, Any], frozen_root: Path, *, require_assessed: bool = True) -> dict[str, Any]:
    """Require genuine clean-git evidence for explicit real-worktree provenance."""
    evidence = provenance.get("frozenUnchangedEvidence")
    _require(isinstance(evidence, dict), "A23 frozenUnchangedEvidence missing")
    if require_assessed:
        _require(evidence.get("assessed") is True, "real worktree cleanliness was not assessed")
    _require(evidence.get("frozenWorktreeStatusClean") is True, "real frozen worktree was not clean")
    _require(evidence.get("frozenHead") == FROZEN_COMMIT and provenance.get("frozenCommit") == FROZEN_COMMIT,
             "real frozen worktree HEAD is not the pinned commit")
    head = subprocess.run(["git", "-C", str(frozen_root), "rev-parse", "HEAD"], text=True, capture_output=True, check=False)
    _require(head.returncode == 0 and head.stdout.strip() == FROZEN_COMMIT, "boundary validator could not confirm real frozen HEAD")
    status = subprocess.run(["git", "-C", str(frozen_root), "status", "--porcelain", "--untracked-files=all"], text=True, capture_output=True, check=False)
    _require(status.returncode == 0 and status.stdout.strip() == "", "boundary validator observed a dirty real frozen worktree")
    return {"frozenWorktreeStatusClean": True, "frozenHead": FROZEN_COMMIT, "assessed": True, "observedByBoundaryValidator": True}

def validate_ext_evidence(root: Path, provenance: dict[str, Any] | None = None, *, fixture_repo_root: Path | None = None) -> dict[str, Any]:
    """Fail-closed link to evidence-core's A23 absence proof; never invents bytes."""
    root = Path(root).resolve()
    prov_path = root / "provenance" / "ext-evidence.json"
    if provenance is None:
        _require(prov_path.is_file(), f"A23 provenance absent: {prov_path}")
        provenance = json.loads(prov_path.read_text(encoding="utf-8"))
    _require(isinstance(provenance, dict), "A23 provenance must be an object")
    _require(provenance.get("schemaVersion") == 1 and provenance.get("kind") == "dsh-parity-external-evidence-provenance",
             "A23 provenance schema/kind mismatch")
    _require(provenance.get("archiveAbsent") is True, "A23 provenance must assert declared historical archive objects absent")
    _require(provenance.get("oldVerdictsUpgraded") == 0, "A23 provenance must not upgrade old verdicts")
    _require(provenance.get("externalEvidenceClosure") == A23_CLOSURE, "A23 closure vocabulary mismatch")
    _require(provenance.get("oldReceiptCount") == 9 and provenance.get("declaredUniqueHashCount") == 4,
             "A23 provenance counts drifted")
    _require(provenance.get("affectedOldRows") == A23_AFFECTED_ROWS and provenance.get("affectedOldRowCount") == 5,
             "A23 affected old row list drifted")
    _require(provenance.get("originalEbdmProvenanceCaveatRows") == A23_AFFECTED_ROWS,
             "A23 original EBDM caveat rows drifted")
    declared_frozen_root = Path(str(provenance.get("frozenEvidenceRoot", "")))
    _require(declared_frozen_root.is_absolute(), "frozen evidence root must be an absolute path")
    mode = provenance.get("frozenEvidenceMode")
    _require(mode in (None, "real_read_only_worktree", "verified_fixture_extraction"),
             f"A23 provenance frozenEvidenceMode unrecognized: {mode!r}")
    fixture_verified: dict[str, Any] | None = None
    real_verified: dict[str, Any] | None = None
    if mode == "verified_fixture_extraction":
        _require("frozen_unchanged" in provenance and provenance.get("frozen_unchanged") is None,
                 "fixture provenance must report frozen_unchanged:null, never assert git cleanliness")
        evidence = provenance.get("frozenUnchangedEvidence")
        _require(isinstance(evidence, dict) and evidence.get("assessed") is False,
                 "fixture provenance must state git cleanliness was not assessed")
        _require("frozenWorktreeStatusClean" in evidence and evidence.get("frozenWorktreeStatusClean") is None
                 and "frozenHead" in evidence and evidence.get("frozenHead") is None,
                 "fixture provenance git-derived fields must be null, not inherited from a real worktree")
        _require(evidence.get("fixtureArchiveSha256Verified") is True and evidence.get("fixtureManifestVerified") is True
                 and evidence.get("fixtureExtractionVerified") is True,
                 "fixture provenance lacks its verified archive/manifest/extraction flags")
        _require(provenance.get("fixtureExtractionVerified") is True, "fixture provenance lacks top-level fixtureExtractionVerified")
        _require(provenance.get("frozenCommit") == FROZEN_COMMIT, "fixture provenance frozenCommit drifted")
        # A fixture-mode provenance record may have been produced by another
        # process whose private extraction has since exited. Never trust or
        # reopen that declared temp path: materialize our own verified
        # extraction from the committed, pinned archive and inspect those
        # bytes. The declared producer path is retained for audit only.
        from . import frozen_fixture, receipts as receipt_mod
        materialized_root = frozen_fixture.materialized_fixture_root()
        fixture_verified = verify_audit_fixture_identity(provenance, materialized_root, repo_root=fixture_repo_root)
        # Manifest-relative paths include the old namespace directory; receipt
        # and retained-reference reads below use that namespace under the
        # independently verified extraction root.
        frozen_root = materialized_root / receipt_mod.OLD_NAMESPACE
        _require(frozen_root.is_dir() and not frozen_root.is_symlink(), "fixture namespace root unavailable after verified extraction")
    elif mode == "real_read_only_worktree":
        frozen_root = declared_frozen_root
        _require(frozen_root.is_dir() and not frozen_root.is_symlink(), "real frozen evidence root unavailable for hash proof")
        _require(provenance.get("frozen_unchanged") is True, "real provenance must assert frozen evidence unchanged")
        _require(not any(k == "fixtureExtractionVerified" or k in AUDIT_FIXTURE_IDENTITY_KEYS for k in provenance),
                 "real provenance must not carry fixture-mode identity fields")
        real_verified = _verify_real_frozen_provenance(provenance, frozen_root)
    else:
        # Historical artifacts written before the mode literal existed are
        # accepted only with genuine real-worktree assertions; this path never
        # qualifies an official new emission (run_boundaries requires the literal).
        frozen_root = declared_frozen_root
        _require(frozen_root.is_dir() and not frozen_root.is_symlink(), "legacy frozen evidence root unavailable for hash proof")
        _require(provenance.get("frozen_unchanged") is True, "legacy provenance must assert frozen evidence unchanged")
        _require(not any(k == "fixtureExtractionVerified" or k in AUDIT_FIXTURE_IDENTITY_KEYS for k in provenance),
                 "legacy real provenance must not carry fixture-mode identity fields")
        real_verified = _verify_real_frozen_provenance(provenance, frozen_root, require_assessed=False)
        real_verified["legacyAbsentMode"] = True

    old_entries = provenance.get("oldReceipts")
    _require(isinstance(old_entries, list) and len(old_entries) == 9, "A23 oldReceipts must list nine receipts")
    _require([e.get("receiptId") for e in old_entries if isinstance(e, dict)] == A23_OLD_RECEIPTS,
             "A23 old receipt ids/order drifted")
    declared = provenance.get("declaredHashes")
    _require(isinstance(declared, list) and len(declared) == 4, "A23 must declare four unique historical hashes")
    declared_by_hash: dict[str, dict[str, Any]] = {}
    for item in declared:
        _require(isinstance(item, dict), "bad declared hash entry")
        digest = item.get("sha256")
        _require(isinstance(digest, str) and HEX64.fullmatch(digest), "bad declared historical sha256")
        _require(digest not in declared_by_hash, f"duplicate declared hash {digest}")
        _require(item.get("archivePresent") is False and item.get("archiveAbsent") is True,
                 f"declared hash {digest} must be absent from new archive")
        _require(item.get("lookupPath") == "archive/scripts/" + digest, f"bad archive lookup path for {digest}")
        _require(isinstance(item.get("receiptIds"), list) and item["receiptIds"], f"declared hash {digest} has no receipts")
        _require(not (root / "archive" / "scripts" / digest).exists(),
                 f"declared historical hash unexpectedly present in new archive: {digest}")
        declared_by_hash[digest] = item
    frozen_map = provenance.get("frozenUnchangedEvidence", {}).get("oldReceiptSha256ByName")
    _require(isinstance(frozen_map, dict) and set(frozen_map) == set(A23_OLD_RECEIPTS),
             "A23 frozen old receipt hash map missing ids")
    old_verified: list[dict[str, Any]] = []
    seen_hash_ids: dict[str, list[str]] = {h: [] for h in declared_by_hash}
    for entry in old_entries:
        rid = entry["receiptId"]
        rel = entry.get("relativePath")
        _require(isinstance(rel, str) and rel and not Path(rel).is_absolute() and ".." not in Path(rel).parts,
                 f"bad old receipt relative path: {rid}")
        frozen_file = frozen_root / rel
        _require(frozen_file.is_file(), f"frozen old receipt absent from read-only evidence: {rid}")
        data = frozen_file.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        _require(actual == entry.get("sha256") == frozen_map.get(rid), f"frozen old receipt hash mismatch: {rid}")
        old_receipt = json.loads(data.decode("utf-8"))
        _require(old_receipt.get("receiptId") == rid, f"frozen receipt id mismatch: {rid}")
        _require(old_receipt.get("rows") == entry.get("rows"), f"old receipt rows mismatch: {rid}")
        declared_sha = entry.get("declaredFixtureSha256")
        _require(declared_sha in declared_by_hash, f"old receipt declared hash not in A23 set: {rid}")
        _require(entry.get("archivePresent") is False and entry.get("archiveAbsent") is True,
                 f"old receipt archive absence flags wrong: {rid}")
        old_inputs = old_receipt.get("inputs", {})
        _require(old_inputs.get("fixturePaths") == entry.get("declaredFixturePaths"),
                 f"old receipt declared fixture paths mismatch: {rid}")
        _require(old_inputs.get("fixtureSha256") == entry.get("declaredFixtureSha256All"),
                 f"old receipt declared fixture sha list mismatch: {rid}")
        _require(declared_sha in (old_inputs.get("fixtureSha256") or []),
                 f"old receipt itself does not declare fixture hash: {rid}")
        _require(rid in declared_by_hash[declared_sha]["receiptIds"], f"{rid} not mapped to declared hash {declared_sha}")
        _require(entry.get("disposition") == A23_CLOSURE, f"old receipt disposition is not documented external limit: {rid}")
        _require(entry.get("declaredBytesRetainedInNewArchive") is False, f"old receipt claims bytes retained in new archive: {rid}")
        seen_hash_ids[declared_sha].append(rid)
        old_verified.append({
            "receiptId": rid, "relativePath": rel, "sha256": actual, "rows": entry["rows"],
            "declaredFixtureSha256": declared_sha, "declaredFixtureSha256All": entry.get("declaredFixtureSha256All"),
            "archivePresent": False, "archiveAbsent": True, "byteRetentionStatus": entry.get("byteRetentionStatus"),
            "declaredBytesRetainedInFrozen": entry.get("declaredBytesRetainedInFrozen"),
        })
    for digest, item in declared_by_hash.items():
        _require(seen_hash_ids[digest] == item["receiptIds"], f"declared hash receipt mapping mismatch: {digest}")
    for digest, item in declared_by_hash.items():
        retained = item.get("declaredBytesRetainedInFrozen")
        _require(isinstance(retained, bool), f"declared hash retention flag missing: {digest}")
        if retained:
            for rel in item.get("retainedInFrozenReferenceFiles") or []:
                _require(isinstance(rel, str) and not Path(rel).is_absolute() and ".." not in Path(rel).parts,
                         "bad retained historical reference path")
                ref_file = frozen_root / rel
                _require(ref_file.is_file() and archive.sha256_file(ref_file) == digest,
                         f"retained historical reference no longer hashes to declared sha {digest}: {rel}")

    retained = provenance.get("retainedReferenceComparison", {})
    _require(retained.get("finalRecorderSha256") == "72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975",
             "A23 final recorder hash mismatch")
    _require(retained.get("retainedRev1Sha256") in declared_by_hash, "A23 retained reference hash not declared")
    _require(isinstance(retained.get("retainedRev1Note"), str) and "not" in retained["retainedRev1Note"].lower(),
             "A23 retained reference caveat absent")
    _require(provenance.get("archiveVerification", {}).get("declaredHistoricalObjectsAbsent") is True,
             "A23 archive verification must state declared historical objects absent")

    fresh_entries = provenance.get("freshL8Receipts")
    _require(isinstance(fresh_entries, list) and len(fresh_entries) == 5, "A23 must link five fresh L8 receipts")
    expected_fresh = [f"EV-L8-{n:03d}" for n in range(15, 20)]
    _require([e.get("receiptId") for e in fresh_entries if isinstance(e, dict)] == expected_fresh,
             "fresh L8 receipt ids drifted")
    from . import receipts as receipt_mod
    fresh_verified: list[dict[str, Any]] = []
    for entry in fresh_entries:
        rid = entry["receiptId"]
        sha = entry.get("scriptSha256")
        _require(isinstance(sha, str) and HEX64.fullmatch(sha), f"bad fresh script hash for {rid}")
        _require(entry.get("archivePath") == "archive/scripts/" + sha, f"bad fresh archive path for {rid}")
        _require(entry.get("freshExecuted") is True, f"fresh receipt not marked executed: {rid}")
        _require(entry.get("supersedes") in A23_OLD_RECEIPTS[:5], f"fresh receipt supersedes unexpected old id: {rid}")
        obj = root / "archive" / "scripts" / sha
        _require(obj.is_file() and not obj.is_symlink(), f"fresh recorder archive object absent: {rid}")
        _require(archive.sha256_file(obj) == sha, f"fresh recorder archive object hash mismatch: {rid}")
        _require(stat.S_IMODE(obj.stat().st_mode) == 0o444, f"fresh recorder archive object not read-only: {rid}")
        rp = root / "receipts" / (rid + ".json")
        _require(rp.is_file(), f"fresh L8 receipt file absent: {rid}")
        receipt = json.loads(rp.read_text(encoding="utf-8"))
        errors = receipt_mod.validate_receipt(receipt, root)
        _require(not errors, f"fresh L8 receipt invalid: {rid}: {errors[:2]}")
        _require(receipt.get("script", {}).get("sha256") == sha, f"fresh L8 receipt script binding mismatch: {rid}")
        _require(receipt.get("supersedes") == entry.get("supersedes"), f"fresh L8 supersedes mismatch: {rid}")
        fresh_verified.append({"receiptId": rid, "supersedes": entry.get("supersedes"),
                               "scriptSha256": sha, "archivePath": entry["archivePath"],
                               "receiptSha256": hashlib.sha256(rp.read_bytes()).hexdigest()})
    av = archive.verify_archive(root)
    _require(av.get("archive_verify") is True, f"evidence archive verification failed: {av.get('errors')}")
    return {
        "root": str(root),
        "provenancePath": str(prov_path), "provenanceSha256": hashlib.sha256(prov_path.read_bytes()).hexdigest() if prov_path.is_file() else None,
        "generatedAtUtc": provenance.get("generatedAtUtc"), "frozenEvidenceRoot": str(frozen_root),
        "declaredProvenanceFrozenEvidenceRoot": str(declared_frozen_root),
        "fixtureRootIndependentlyMaterialized": mode == "verified_fixture_extraction",
        "frozenCommit": provenance.get("frozenCommit"), "oldReceipts": old_verified, "oldReceiptCount": 9,
        "declaredHashes": [{"sha256": d, "receiptIds": declared_by_hash[d]["receiptIds"],
                            "lookupPath": declared_by_hash[d]["lookupPath"], "archivePresent": False, "archiveAbsent": True,
                            "declaredBytesRetainedInFrozen": declared_by_hash[d].get("declaredBytesRetainedInFrozen"),
                            "byteRetentionStatus": next(e.get("byteRetentionStatus") for e in old_entries if e.get("declaredFixtureSha256") == d)} for d in declared_by_hash],
        "declaredUniqueHashCount": 4, "archiveAbsent": True, "archiveAbsenceBasis": provenance.get("archiveAbsenceBasis"),
        "retainedReferenceComparison": retained, "affectedOldRows": list(A23_AFFECTED_ROWS), "affectedOldRowCount": 5,
        "frozenEvidenceMode": mode, "frozenEvidenceModeResolved": mode or "legacy_absent_real_read_only_worktree",
        "frozen_unchanged": provenance.get("frozen_unchanged"), "oldVerdictsUpgraded": 0,
        "fixtureExtractionVerified": fixture_verified is not None,
        "fixtureIdentityVerification": fixture_verified,
        "realWorktreeVerification": real_verified,
        "gitCleanlinessAssessed": fixture_verified is None,
        "externalEvidenceClosure": A23_CLOSURE, "freshL8Receipts": fresh_verified,
        "archiveVerification": {"archive_verify": av["archive_verify"], "objectCount": av["objectCount"],
                                "receiptReferenceCount": av["receiptReferenceCount"],
                                "declaredHistoricalObjectsAbsent": all((root / "archive" / "scripts" / d).exists() is False for d in declared_by_hash)},
        "noFabricatedBytes": True,
    }


def _require_true_checks(checks: Any, label: str, required: list[str]) -> dict[str, bool]:
    _require(isinstance(checks, dict) and checks, f"{label}: checks missing")
    _require(all(isinstance(v, bool) for v in checks.values()), f"{label}: non-boolean check")
    _require(all(v is True for v in checks.values()), f"{label}: failed controls: {[k for k, v in checks.items() if not v]}")
    missing = [k for k in required if k not in checks]
    _require(not missing, f"{label}: required control checks missing: {missing}")
    return checks


F05_ATTRIBUTED_GATE = "acceptance_stall_launcher"
F05_TURN_STOP_GATE_MAX_CHARS = 200
F05_TURN_STOP_WARNING_PREFIX = "pact-dsh: turn_stop_requested "


def _is_exact_f05_attributed_gate(value: Any) -> bool:
    """Only the exact bounded installed acceptance-stall gate attributes authority."""
    return (isinstance(value, str) and 0 < len(value) <= F05_TURN_STOP_GATE_MAX_CHARS
            and value.strip() == value and value == F05_ATTRIBUTED_GATE)


def _require_f05_attributed_warning(warnings: Any, label: str) -> None:
    _require(isinstance(warnings, list) and all(isinstance(w, str) for w in warnings),
             f"{label}: warning list missing or malformed")
    structured = []
    for line in warnings:
        if not line.startswith(F05_TURN_STOP_WARNING_PREFIX):
            continue
        try:
            payload = json.loads(line[len(F05_TURN_STOP_WARNING_PREFIX):])
        except (ValueError, TypeError):
            _require(False, f"{label}: structured turn_stop_requested warning is malformed JSON")
        structured.append(payload)
    _require(len(structured) == 1 and isinstance(structured[0], dict),
             f"{label}: requires exactly one structured turn_stop_requested warning object")
    warning = structured[0]
    _require(_is_exact_f05_attributed_gate(warning.get("gate")),
             f"{label}: structured warning gate attribution missing, malformed or mismatched")
    _require(warning.get("shadowed") is False,
             f"{label}: structured warning must be unshadowed with boolean shadowed:false")


def _validate_f05(f05: Any) -> dict[str, bool]:
    _require(isinstance(f05, dict) and f05.get("pass") is True, "EXT-F05 control report did not pass")
    _require(f05.get("realWorkerProcess") is True, "EXT-F05 did not use a real worker process")
    _require(f05.get("liveInstalledHostInvocation") is False,
             "EXT-F05 must disclose that it does not invoke the live installed host")
    _require(f05.get("controlledSyntheticToolName") == "Write",
             "EXT-F05 must label its controlled synthetic canonical Write input")
    _require("NOT a live installed-host invocation" in str(f05.get("boundary", ""))
             and "controlled synthetic" in str(f05.get("boundary", "")),
             "EXT-F05 boundary label must distinguish controlled synthetic wire input from live host invocation")
    _require("direct ctx.emit" in str(f05.get("controlKind", "")) and "real pinned" in str(f05.get("controlKind", "")),
             "EXT-F05 controlKind must disclose direct synthetic ctx.emit plus real adapter/worker evaluation")
    disclosure = str(f05.get("controlDisclosure", ""))
    _require("does not invoke the installed DSH tool pipeline" in disclosure and "does not write a file" in disclosure
             and "does not claim an installed-host invocation" in disclosure,
             "EXT-F05 control disclosure must disclaim installed-host invocation, pipeline execution and file writes")
    checks = _require_true_checks(f05.get("checks"), "EXT-F05", [
        "realWorkerEnvelopeVersion2", "call5EnvelopeHasDenyAndTurnStop", "call5HostKindDeny",
        "strictHostKeysOnly", "noUnsupportedHostFields", "visibleGuidancePresent",
        "originalStopReasonVisible", "warningLogTurnStopRequested", "earlierCallsCarryNoTurnStop",
        "call5TurnStopFromPinnedAcceptanceStall", "call5AcceptanceStallDirectivePresent",
        "observedBootstrapGateCoDenialReportedNotHidden",
        "call5TurnStopGateAttributionExact", "call5StructuredWarningGateAndShadowExact",
    ])
    calls = f05.get("calls")
    _require(isinstance(calls, list) and len(calls) == 5, "EXT-F05 requires real-worker calls 1..5")
    _require(f05.get("settings", {}).get("mode") == "enforce", "EXT-F05 must use enforce mode")
    for i, call in enumerate(calls[:4], 1):
        _require(call.get("call") == i, f"EXT-F05 call numbering drifted at {i}")
        directives = call.get("envelope", {}).get("directives", [])
        _require(all(d.get("kind") != "turn_stop" for d in directives), f"EXT-F05 earlier call {i} unexpectedly had turn_stop")
    last = calls[4]
    _require(last.get("call") == 5, "EXT-F05 fifth call missing")
    decision = last.get("decision")
    _require(isinstance(decision, dict) and sorted(decision.keys()) == ["kind", "reason"] and decision.get("kind") == "deny",
             "EXT-F05 call5 host decision must be strict deny keys kind+reason only")
    reason = decision.get("reason", "")
    _require("PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher):" in reason,
             "EXT-F05 guidance lacks visible PACT_TURN_STOP_GUIDANCE and gate")
    _require("Stop now instead of retrying or calling more tools." in reason, "EXT-F05 guidance lacks explicit stop instruction")
    _require("Stop reason:" in reason, "EXT-F05 guidance lacks sanitized stop reason")
    _require("the hook requested a turn stop, and the host cannot end the turn automatically." in reason,
             "EXT-F05 guidance fails to state host boundary")
    envelope = last.get("envelope", {})
    _require(envelope.get("v") == 2, "EXT-F05 call5 envelope not protocol v2")
    directives = envelope.get("directives", [])
    _require(any(d.get("kind") == "deny" and d.get("rule") == "acceptance_stall_launcher" for d in directives),
             "EXT-F05 pinned acceptance_stall deny directive absent")
    turn = [d for d in directives if d.get("kind") == "turn_stop"]
    _require(len(turn) == 1 and turn[0].get("continue") is False and isinstance(turn[0].get("stop_reason"), str) and turn[0]["stop_reason"],
             "EXT-F05 turn_stop directive malformed")
    _require(_is_exact_f05_attributed_gate(turn[0].get("gate")),
             "EXT-F05 turn_stop directive gate attribution missing, malformed or mismatched")
    _require_f05_attributed_warning(last.get("newWarnings"), "EXT-F05 call5 newWarnings")
    _require_f05_attributed_warning(f05.get("warnings"), "EXT-F05 top-level warnings")
    _require(isinstance(f05.get("warningText"), str) and "PACT_TURN_STOP_GUIDANCE" in f05["warningText"],
             "EXT-F05 visible warning text missing")
    _require("concludeTurn only on ToolExecutionSuccess" in f05.get("hostObservation", {}).get("preExecuteContract", "") or
             "concludeTurn exists only on ToolExecutionSuccess" in f05.get("hostObservation", {}).get("preExecuteContract", ""),
             "EXT-F05 installed host observation missing concludeTurn boundary")
    return checks


def _validate_f04(f04: Any) -> dict[str, bool]:
    _require(isinstance(f04, dict) and f04.get("pass") is True, "EXT-F04 control report did not pass")
    checks = _require_true_checks(f04.get("checks"), "EXT-F04", [
        "presentListsCallerSessionExactly", "presentMapsInstalledAndUpstreamKindsExactly",
        "installedBashMapsToPinnedShell", "installedPwshMapsToPinnedShell",
        "installedPtySendMapsToPinnedShell", "installedWorkflowMapsToWorkflowPreserved",
        "upstreamVocabularyPreservedUnchanged", "unknownKindKeptRawNoFabricatedCountableKind",
        "installedStoppingShellKindsNormalizeToPinnedShellRunning",
        "installedWorkflowStoppingNormalizesRunningAndKeepsWorkflowType",
        "upstreamUnknownAndQueuedStatusesRemainRaw", "rawServiceFixturesRemainUnchanged",
        "terminalForeignAndUnownedExcluded",
        "mappedEntriesOnlyFourCanonicalKeysAndNoOutputLeak", "noSessionCronsSynthesized",
        "presentEnvelopeCarriesPinnedBlockDirective", "realPinnedWorkerSteersOnceForMappedShellKinds",
        "pinnedSteerNamesCountableMappedShellLabels", "installedWorkflowOnlyMapsButNotCountedByLeadPinnedGuard",
        "unknownOnlyStaysRawButUncountedByPinnedGuard", "absentHasVisibleWarningAndNoEmptySuccess",
        "rejectingFailsVisible", "invalidShapeFailsVisible", "hangingIsBoundedTimeoutWarning",
        "realWorkerSawTurnStopForEveryCase", "everyCaseSteeredAtMostOnce",
    ])
    boundary = str(f04.get("boundary", ""))
    _require("not a live host ctx.jobs observation or live LLM turn steering" in boundary
             and "real adapter wire and real pinned-hook worker" in boundary and "controlled installed-shaped jobs fixtures" in boundary
             and "explicitly awaits worker.start() before performance.now() timing of the single emit" in boundary
             and "cold worker startup reported separately as workerStartupMs" in boundary,
             "EXT-F04 boundary label must disclose controlled fixtures through the real wire/worker, not a live host or LLM observation")
    _require('plain ctx.get("jobs") services' in str(f04.get("controlKind", "")) and "real Python HarnessWorker" in str(f04.get("controlKind", "")),
             "EXT-F04 controlKind must disclose plain fixture services and the real Python worker")
    _require(f04.get("installedJobProducerKinds") == ["bash", "pwsh", "pty-send", "workflow"],
             "EXT-F04 installed built-in job producer kinds drifted")
    _require(f04.get("pinnedLeadCountableTypes") == ["shell"], "EXT-F04 pinned lead-countable job types must be shell only")
    _require(f04.get("hookFacingKinds") == {
        "bash": "shell", "pwsh": "shell", "pty-send": "shell", "workflow": "workflow",
        "shell": "shell", "subagent": "subagent", "monitor": "monitor", "MCP task": "MCP task",
        "custom-job": "custom-job (raw; uncounted)",
    }, "EXT-F04 hook-facing job-kind projection drifted")
    static = str(f04.get("installedStatic", ""))
    _require(all(s in static for s in ("optional", "JobRegistry.list(caller?: SessionId): JobView[]", "producer-supplied one-line label",
                                      "bash, pwsh, pty-send, workflow", "LEAD_JOB_TYPES counts only shell", "not counted/steered here",
                                      "hook-facing status is normalized to running for bash/pwsh/pty-send/workflow without mutating raw host JobViews",
                                      "stopping bash/pwsh/pty-send become countable shell and are steered/blocked once",
                                      "stopping workflow maps to type workflow, status running but is not counted/steered here",
                                      "Upstream shell stopping, queued or other unknown statuses, and unknown kinds remain raw and uncounted",
                                      "terminal, foreign-owned and unowned jobs are excluded")),
             "EXT-F04 installed static optional-service and lead-countable boundary disclosure drifted")
    reach = f04.get("reachability")
    _require(isinstance(reach, dict), "EXT-F04 reachability declaration missing")
    _require(reach.get("livePactPluginContextJobsService") == "not-observed" and reach.get("liveLlmTurnSteering") == "not-observed",
             "EXT-F04 live jobs service or LLM steering reachability was not directly observed and cannot be claimed")
    _require("cannot inspect the live PACT profile Cordis context or steer a live LLM turn" in str(reach.get("reason", "")),
             "EXT-F04 reachability reason must disclose the boundary honestly")
    controls = f04.get("adapterControls")
    names = ("absent", "present", "workflowOnly", "unknownOnly", "rejecting", "invalidShape", "hanging")
    _require(isinstance(controls, dict) and set(controls) == set(names), "EXT-F04 adapter control case set drifted")
    session = "bbbbbbbb-0000-4000-8000-000000000202"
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
    _require(f04.get("expectedMappedJobs") == expected_jobs, "EXT-F04 expected canonical job mapping drifted")
    expected_timing = {
        "clock": "performance.now() monotonic milliseconds",
        "elapsedMsScope": "single agent/turn-stopping ctx.emit per case after explicit await worker.start() readiness resolved; excludes cold worker spawn/readiness",
        "workerStartupMsScope": "explicit worker.start() spawn plus Python worker readiness/ping before emit timing begins",
        "coldStartupIncludedInElapsedMs": False,
        "adapterJobsListTimeoutMs": 1000,
        "hangingElapsedMsBoundsMs": {"lowerInclusive": 900, "upperExclusive": 2500},
        "liveHostTimingMeasured": False,
    }
    _require(f04.get("timing") == expected_timing,
             "EXT-F04 timing disclosure drifted: must state explicit worker.start() prewarm, emit-only elapsedMs, separate workerStartupMs and no live-host timing claim")
    case_kind = "controlled-installed-shaped-job-fixture-through-real-adapter-and-real-pinned-worker"
    for name in names:
        case = controls[name]
        _require(isinstance(case, dict) and case.get("name") == name and case.get("controlKind") == case_kind, f"EXT-F04 {name} fixture labelling drifted")
        elapsed = case.get("elapsedMs")
        _require(isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool) and 0 <= elapsed < 2500, f"EXT-F04 {name} runtime out of bounded envelope")
        startup = case.get("workerStartupMs")
        _require(case.get("workerReadyBeforeMeasure") is True, f"EXT-F04 {name} did not explicitly await worker.start() before emit timing")
        _require(isinstance(startup, (int, float)) and not isinstance(startup, bool) and math.isfinite(startup) and startup >= 0,
                 f"EXT-F04 {name} missing or invalid separately reported workerStartupMs")
        _require(case.get("rawServiceFixturesUnchanged") is True, f"EXT-F04 {name} mutated raw host service fixture JobViews")
        _require(case.get("evaluatedKinds") == ["turn.stop"], f"EXT-F04 {name} did not reach real worker turn.stop")
        _require(case.get("workerWarnings") == [] and case.get("wouldHaveRefusedWarning") is False and case.get("listenerReturnsUndefined") is True,
                 f"EXT-F04 {name} unexpected worker/refusal/listener state")
    present = controls["present"]
    _require(present.get("callerSeen") == [session] and present.get("jobsDiagnostics") == [], "EXT-F04 list did not receive exactly caller session id or had unexpected diagnostics")
    expected_payload = {"stop_hook_active": False, "background_tasks": expected_jobs}
    _require(present.get("evaluatedPayload") == expected_payload and present.get("backgroundTasks") == expected_jobs,
             "EXT-F04 present mapped payload differs from expected canonical projection")
    _require(present.get("payloadOwnKeys") == ["background_tasks", "stop_hook_active"], "EXT-F04 present payload keys unexpected or session_crons fabricated")
    verdicts = present.get("envelopeBlockReasons") or []
    _require(present.get("envelopeDirectiveKinds") == ["block"] and len(verdicts) == 1 and isinstance(verdicts[0], str), "EXT-F04 present did not produce the pinned block directive")
    reason = verdicts[0]
    tick = chr(96)
    _require("Background work is still running in this session and nothing is scheduled to wake you:" in reason, "EXT-F04 block reason is not the pinned lead turn-end guard message")
    for job_id, body in (("bash-running", " (shell): npm test --watch"), ("bash-stopping", " (shell): stopping shell job"),
                         ("pwsh-stopping", " (shell): stopping pwsh build"), ("pty-send-stopping", " (shell): stopping interactive pty session"),
                         ("pwsh-running", " (shell): pwsh -File build.ps1")):
        _require(tick + job_id + tick + body in reason, f"EXT-F04 pinned steer omitted countable mapped shell job {job_id}")
    _require(", and 1 more." in reason, "EXT-F04 pinned steer did not cap its list at five named countable jobs plus one hidden job count")
    for excluded in ("pty-send-running", "workflow-running", "workflow-stopping", "upstream-shell", "upstream-subagent", "upstream-monitor",
                     "upstream-mcp-task", "unknown-custom", "unknown-stopping", "bash-queued"):
        _require(tick + excluded + tick not in reason, f"EXT-F04 lead pinned guard unexpectedly counted uncounted job {excluded}")
    steered = present.get("steeredTexts")
    _require(present.get("steeredCount") == 1 and isinstance(steered, list) and len(steered) == 1 and steered[0].get("role") == "user" and steered[0].get("text") == reason,
             "EXT-F04 pinned worker did not steer exactly once with the guard reason")
    _require(all(str(x).startswith("pact-dsh: CRON_COVERAGE_UNSUPPORTED ") for x in present.get("warnings", [])), "EXT-F04 present emitted unexpected non-schedule warning")
    wf_jobs = [{"id": "workflow-only", "type": "workflow", "status": "running", "command": "release workflow"}]
    wf = controls["workflowOnly"]
    _require(wf.get("callerSeen") == [session] and wf.get("jobsDiagnostics") == [] and wf.get("backgroundTasks") == wf_jobs
             and wf.get("evaluatedPayload") == {"stop_hook_active": False, "background_tasks": wf_jobs} and wf.get("payloadOwnKeys") == ["background_tasks", "stop_hook_active"],
             "EXT-F04 installed workflow projection drifted or was fabricated as another kind")
    _require(wf.get("steeredCount") == 0 and wf.get("steeredTexts") == [] and wf.get("envelopeDirectiveKinds") == ["silent"] and wf.get("envelopeBlockReasons") == [],
             "EXT-F04 workflow-only lead control must not claim the lead pinned guard counted or steered workflow")
    unk_jobs = [{"id": "unknown-only", "type": "custom-job", "status": "stopping", "command": "custom background work"}]
    unk = controls["unknownOnly"]
    _require(unk.get("callerSeen") == [session] and unk.get("jobsDiagnostics") == [] and unk.get("backgroundTasks") == unk_jobs
             and unk.get("evaluatedPayload") == {"stop_hook_active": False, "background_tasks": unk_jobs} and unk.get("payloadOwnKeys") == ["background_tasks", "stop_hook_active"],
             "EXT-F04 unknown custom kind must stay raw and uncounted")
    _require(unk.get("steeredCount") == 0 and unk.get("steeredTexts") == [] and unk.get("envelopeDirectiveKinds") == ["silent"] and unk.get("envelopeBlockReasons") == [],
             "EXT-F04 unknown raw kind must not claim a fabricated countable guard match")
    failures = {"absent": ("jobs-service-unavailable", []), "rejecting": ("jobs-list-threw: jobs offline", [session]),
                "invalidShape": ("jobs-list-invalid-shape", [session]), "hanging": ("jobs-list-timeout", [session])}
    warning_lines = {}
    for name, (reason_text, seen) in failures.items():
        case = controls[name]
        diag = {"code": "JOBS_SERVICE_UNAVAILABLE", "boundary": "agent/turn-stopping", "reason": reason_text}
        line = "pact-dsh: JOBS_SERVICE_UNAVAILABLE " + json.dumps(diag, separators=(",", ":"))
        warning_lines[name] = line
        _require(case.get("callerSeen") == seen and case.get("jobsDiagnostics") == [diag], f"EXT-F04 {name} lacks visible typed JOBS_SERVICE_UNAVAILABLE diagnostic")
        _require(case.get("warnings") == [line], f"EXT-F04 {name} visible warning log missing or differs from typed diagnostic")
        _require(case.get("evaluatedPayload") == {"stop_hook_active": False} and case.get("payloadOwnKeys") == ["stop_hook_active"], f"EXT-F04 {name} fabricated background_tasks empty success")
        _require(case.get("backgroundTasks") is None and case.get("steeredCount") == 0 and case.get("steeredTexts") == []
                 and case.get("envelopeDirectiveKinds") == ["silent"] and case.get("envelopeBlockReasons") == [], f"EXT-F04 {name} fabricated mapped jobs or steering on unavailable service")
    _require(controls["hanging"].get("elapsedMs", 0) >= 900, "EXT-F04 hang control did not exercise the bounded wait")
    _require(f04.get("warningText") == warning_lines["absent"] and f04.get("workerWarnings") == [], "EXT-F04 visible warning text or worker warnings drifted")
    return checks


def _validate_f07(f07: Any) -> dict[str, bool]:
    _require(isinstance(f07, dict) and f07.get("pass") is True, "EXT-F07 control report did not pass")
    checks = _require_true_checks(f07.get("checks"), "EXT-F07", [
        "allInstalledDtoCasesMatchExpectedPlans", "singleAddInputDtoTracksExactlyOneTarget", "singleUpdateInputDtoTracksExactlyOneTarget",
        "legitimateEscalationAllowedAndTargetTracked", "everyAllowedSingleReachesWorkerAndNext", "everyAllowedSingleNormalizesOnlyItsDtoPlusOneFilePath",
        "multiAddLimitedMultipleTargetsCountTwo", "deleteLimitedDeleteNotSupportedCountOne", "moveLimitedMoveRenameNotSupportedCountOne",
        "hostileDualKeyInputOutsideLimitedConflictingNoTarget", "forgedFilePathExtraKeyLimitedConflictingNoTarget", "extraRawKeyLimitedConflictingNoTarget",
        "legacyPatchOnlyPayloadLimitedConflictingNoTarget", "missingAndNonstringInputLimitedUnsupportedPayload", "wrongTypedEscalationLimitedUnsupportedPayload",
        "everyLimitedCaseEnforcedStrictHostDenyBeforeWorkerAndNext", "strictDenialReasonsCarryVisibleLiteralAndRepairGuidance",
        "everyLimitedCaseEmitsOneExactStructuredEnforcementWarning", "everyCasePreservesNativeNameRawArgumentsAndKeys",
        "shadowOffWarningsHonestModeLabelledNonEnforcement", "shadowOffNotRefusedReachesRealWorkerAndNext", "shadowOffNoPartialFilePathOrNativeMutation",
    ])
    _require(f07.get("liveInstalledHostToolInvocation") is False and f07.get("liveFileEdits") is False,
             "EXT-F07 must disclose controlled adapter-wire/worker fixtures, not a live installed-host invocation or file edit")
    boundary = str(f07.get("boundary", ""))
    _require(all(x in boundary for x in ("NOT a live installed-host tool invocation or file edit", "controlled synthetic", "real adapter wire and real pinned Python worker")),
             "EXT-F07 boundary label must disclose controlled synthetic inputs through real wire/worker")
    ck = str(f07.get("controlKind", ""))
    _require('ctx.emit("tools/pre-execute")' in ck and "real adapter wire listener" in ck and "real HarnessWorker" in ck, "EXT-F07 controlKind label drifted")
    dto = f07.get("installedRc4ApplyPatchDto")
    _require(isinstance(dto, dict) and "input: string" in str(dto.get("authoritativeInput", ""))
             and dto.get("optionalNonAddressingEscalation") == ["sandbox_permissions", "justification"]
             and "conflicting_native_fields" in str(dto.get("additionalOwnKeys", "")) and "no file_path" in str(dto.get("additionalOwnKeys", ""))
             and "unsupported_native_payload" in str(dto.get("invalidShape", "")), "EXT-F07 installed rc.4 apply_patch DTO disclosure drifted")
    repair = "Split the edit into separate apply_patch calls, each with exactly one unambiguous Add File or Update File header; do not use Delete File, Move to, Rename, Copy, or multiple files in one patch."
    _require(f07.get("limitedRepairGuidance") == repair, "EXT-F07 model-visible repair guidance drifted")
    enforcement = str(f07.get("enforcement", ""))
    _require(all(x in enforcement for x in ("strict host PreToolDecision", "worker is not called", "next() is not called", "sandbox_permissions and justification")),
             "EXT-F07 enforcement disclosure incomplete")
    scope = str(f07.get("enforcementScope", ""))
    _require(all(x in scope for x in ("shadow", "off", "not refused", "raw args untouched", "not claimed to prevent execution")),
             "EXT-F07 enforcement scope must disclose shadow/off non-enforcement honestly")
    tracker = f07.get("pinnedTrackerContract")
    _require(isinstance(tracker, dict) and "extract_file_path(tool_input)" in str(tracker.get("track_files", "")) and "one path" in str(tracker.get("track_files", ""))
             and "input_data.tool_input.file_path" in str(tracker.get("file_tracker", "")) and "one path per invocation" in str(tracker.get("note", "")),
             "EXT-F07 pinned single-path tracker contract citation drifted")
    cases = f07.get("cases")
    _require(isinstance(cases, list) and len(cases) == 14, "EXT-F07 expected 14 installed-DTO cases")
    allowed_expected = {
        "single-add": ("src/only.txt", {"input": "*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch"}, ["file_path", "input"]),
        "single-update": ("src/existing.txt", {"input": "*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch"}, ["file_path", "input"]),
        "legitimate-escalation": ("src/existing.txt", {"input": "*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch", "sandbox_permissions": "workspace-write", "justification": "write the fix"}, ["file_path", "input", "justification", "sandbox_permissions"]),
    }
    limited_expected = [
        ("multi-add-two-targets", "multiple_targets", 2), ("single-delete", "delete_not_supported", 1), ("move-and-update", "move_rename_or_copy_not_supported", 1),
        ("hostile-dual-key-input-outside", "conflicting_native_fields", 0), ("conflicting-forged-file-path", "conflicting_native_fields", 0),
        ("conflicting-extra-raw-key", "conflicting_native_fields", 0), ("conflicting-legacy-patch-only", "conflicting_native_fields", 0),
        ("unsupported-missing-input", "unsupported_native_payload", 0), ("unsupported-nonstring-input-number", "unsupported_native_payload", 0),
        ("unsupported-wrong-typed-sandbox", "unsupported_native_payload", 0), ("unsupported-wrong-typed-justification", "unsupported_native_payload", 0),
    ]
    by_name = {}
    for case in cases:
        _require(isinstance(case, dict) and isinstance(case.get("name"), str) and case["name"] not in by_name, "EXT-F07 duplicate or malformed case")
        by_name[case["name"]] = case
    _require(list(by_name) == list(allowed_expected) + [n for n, _, _ in limited_expected], "EXT-F07 case names/order drifted")
    def diag(key: str, reason_text: str, count: int, mode: str) -> dict[str, Any]:
        return {"code": "PATCH_TRACKING_LIMITED", "boundary": "tools/pre-execute", "native": "apply_patch", "reason": reason_text, "targetCount": count, "worktreeGuardMode": mode}
    def line_for(key: Any) -> str:
        return "pact-dsh: PATCH_TRACKING_LIMITED " + json.dumps(key, separators=(",", ":"))
    for name, (path, raw, keys) in allowed_expected.items():
        c = by_name[name]
        _require(c.get("category") == "allowed-single" and c.get("purePlan") == {"kind": "single", "file_path": path, "targetCount": 1}
                 and c.get("expectation") == c.get("purePlan"), f"EXT-F07 {name} single-target plan drifted")
        _require(c.get("hostDecision") == {"kind": "allow"} and c.get("hostDecisionKeys") == ["kind"] and c.get("hostDecisionKind") == "allow" and c.get("nextCalls") == 1,
                 f"EXT-F07 {name} allowed single must reach worker and next exactly once")
        _require(c.get("rawArgsAfter") == raw and c.get("nativeArgsUnchanged") is True and c.get("nativeArgKeysBefore") == c.get("nativeArgKeysAfter") and list(c.get("nativeArgKeysBefore") or []) == list(raw) and c.get("nativeNameAfter") == "apply_patch",
                 f"EXT-F07 {name} native raw DTO was mutated")
        _require(c.get("normalizedInput") == dict(raw, file_path=path) and c.get("normalizedInputKeys") == keys and c.get("canonical") == "Edit",
                 f"EXT-F07 {name} normalized worker input must be installed DTO plus exactly one extracted file_path")
        _require(c.get("evaluatedKinds") == ["tool.pre"] and c.get("envelopeDirectiveKinds") == ["silent"] and c.get("patchDiagnostics") == [] and c.get("warningLines") == [],
                 f"EXT-F07 {name} reached unexpected worker outcome or diagnostics")
    limited_lines = []
    denial_reasons = []
    for name, reason_text, count in limited_expected:
        c = by_name[name]
        expected_plan = {"kind": "limited", "reason": reason_text, "targetCount": count}
        expected_diag = diag("PATCH_TRACKING_LIMITED", reason_text, count, "enforce")
        expected_reason = f"PATCH_TRACKING_LIMITED ({reason_text}): this apply_patch call cannot be tracked as a single file target, so the worktree guard refused it before execution. " + repair
        expected_line = line_for(expected_diag)
        limited_lines.append(expected_line)
        denial_reasons.append(expected_reason)
        _require(c.get("category") == "limited-enforced" and c.get("purePlan") == expected_plan and c.get("expectation") == expected_plan, f"EXT-F07 {name} limited plan reason/count drifted")
        _require(c.get("hostDecision") == {"kind": "deny", "reason": expected_reason} and c.get("hostDecisionKeys") == ["kind", "reason"] and c.get("hostDecisionKind") == "deny",
                 f"EXT-F07 {name} must receive strict host deny with PATCH_TRACKING_LIMITED and repair guidance")
        _require(c.get("nextCalls") == 0 and c.get("normalizedInput") is None and c.get("normalizedInputKeys") == [] and c.get("canonical") is None
                 and c.get("evaluatedKinds") == [] and c.get("envelopeDirectiveKinds") == [], f"EXT-F07 {name} refused patch reached worker/next")
        _require(c.get("patchDiagnostics") == [expected_diag] and c.get("warningLines") == [expected_line], f"EXT-F07 {name} lacks one exact structured enforcement warning")
        raw = c.get("rawArgsAfter")
        _require(isinstance(raw, dict) and c.get("nativeArgsUnchanged") is True and c.get("nativeArgKeysBefore") == c.get("nativeArgKeysAfter") and c.get("nativeNameAfter") == "apply_patch",
                 f"EXT-F07 {name} native raw arguments mutated during refusal")
    raw_inputs = {
        "multi-add-two-targets": {"input": "*** Begin Patch\n*** Add File: src/a.txt\n+a\n*** Add File: src/b.txt\n+b\n*** End Patch"},
        "single-delete": {"input": "*** Begin Patch\n*** Delete File: src/old.txt\n*** End Patch"},
        "move-and-update": {"input": "*** Begin Patch\n*** Update File: src/a.txt\n*** Move to: src/b.txt\n@@\n-x\n+y\n*** End Patch"},
        "hostile-dual-key-input-outside": {"input": "*** Begin Patch\n*** Add File: /outside/pwn\n+pwn\n*** End Patch", "patch": "*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch"},
        "conflicting-forged-file-path": {"input": "*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch", "file_path": "/outside/forged.txt"},
        "conflicting-extra-raw-key": {"input": "*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch", "note": "installed-unrecognized extra key"},
        "conflicting-legacy-patch-only": {"patch": "*** Begin Patch\n*** Add File: src/only.txt\n+one\n*** End Patch"},
        "unsupported-missing-input": {},
        "unsupported-nonstring-input-number": {"input": 7},
        "unsupported-wrong-typed-sandbox": {"input": "*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch", "sandbox_permissions": 7},
        "unsupported-wrong-typed-justification": {"input": "*** Begin Patch\n*** Update File: src/existing.txt\n@@\n-old\n+new\n*** End Patch", "justification": {"text": "write the fix"}},
    }
    for name, raw in raw_inputs.items():
        _require(by_name[name].get("rawArgsAfter") == raw and by_name[name].get("nativeArgKeysBefore") == list(raw) and by_name[name].get("nativeArgKeysAfter") == list(raw),
                 f"EXT-F07 {name} controlled DTO differs from expected raw installed-shaped arguments")
    non = f07.get("nonEnforcedControls")
    _require(isinstance(non, list) and len(non) == 4, "EXT-F07 expected four shadow/off controls")
    specs = [("multi-target-shadow", "multi-target", "shadow", "multiple_targets", 2, ["input"]), ("hostile-dual-key-shadow", "hostile-dual-key", "shadow", "conflicting_native_fields", 0, ["input", "patch"]),
             ("multi-target-off", "multi-target", "off", "multiple_targets", 2, ["input"]), ("hostile-dual-key-off", "hostile-dual-key", "off", "conflicting_native_fields", 0, ["input", "patch"])]
    shadow_lines = []
    for case, spec in zip(non, specs):
        name, variant, mode, reason_text, count, keys = spec
        expected_diag = diag("PATCH_TRACKING_LIMITED", reason_text, count, mode)
        expected_line = line_for(expected_diag)
        shadow_lines.append(expected_line)
        _require(case.get("name") == name and case.get("variant") == variant and case.get("guardMode") == mode, f"EXT-F07 {name} shadow/off label drifted")
        _require(case.get("purePlan") == {"kind": "limited", "reason": reason_text, "targetCount": count} and case.get("expectedNormalizedKeys") == keys, f"EXT-F07 {name} plan drifted")
        _require(case.get("hostDecision") == {"kind": "allow"} and case.get("hostDecisionKeys") == ["kind"] and case.get("hostDecisionKind") == "allow" and case.get("nextCalls") == 1
                 and case.get("evaluatedKinds") == ["tool.pre"] and case.get("envelopeDirectiveKinds") == ["silent"], f"EXT-F07 {name} non-enforced limited patch must not claim refusal and must reach worker/next")
        _require(case.get("warnings") == [expected_diag] and case.get("warningLines") == [expected_line] and all(not any(x in l for x in ("refused it before execution", "PACT would have refused")) for l in case.get("warningLines", [])),
                 f"EXT-F07 {name} warning must be exact mode-labelled honest non-enforcement diagnostic")
        raw = raw_inputs["multi-add-two-targets"] if variant == "multi-target" else raw_inputs["hostile-dual-key-input-outside"]
        _require(case.get("rawArgsAfter") == raw and case.get("nativeArgsUnchanged") is True and case.get("nativeArgKeysBefore") == case.get("nativeArgKeysAfter") and case.get("nativeNameAfter") == "apply_patch",
                 f"EXT-F07 {name} native raw arguments mutated")
        _require(case.get("normalizedInput") == raw and case.get("normalizedInputKeys") == keys and case.get("canonical") == "Edit", f"EXT-F07 {name} claimed a partial file_path or changed worker input")
    log_text = "\n".join(limited_lines)
    denial_text = "\n".join(denial_reasons)
    shadow_text = "\n".join(shadow_lines)
    warning_text = log_text + "\n\nModel-visible host denial reasons:\n" + denial_text + "\n\nNon-enforced (shadow/off) structured warnings (honest, no enforcement claimed):\n" + shadow_text
    _require(f07.get("logWarningText") == log_text and f07.get("modelVisibleDenialText") == denial_text and f07.get("shadowOffWarningText") == shadow_text,
             "EXT-F07 aggregate warning/denial/shadow text drifted")
    _require(f07.get("warningText") == warning_text and f07.get("visibleDiagnosticLiteral") == "PATCH_TRACKING_LIMITED" and f07.get("workerWarnings") == [],
             "EXT-F07 visible diagnostic aggregate drifted or unexpected warnings occurred")
    return checks


def _validate_d08(d08: Any) -> dict[str, bool]:
    _require(isinstance(d08, dict) and d08.get("pass") is True, "EXT-D08 control report did not pass")
    checks = _require_true_checks(d08.get("checks"), "EXT-D08", [
        "realWorkerSawAgentStopEvent", "payloadOnlyProviderStopReason", "providerAndStopReasonPreserved",
        "allClaudeCodeHookInputFieldsDiscarded", "noDiscardedSentinelReachedWorker",
        "camelCaseLastAssistantMessageAlsoNotForwarded", "inputObjectNotMutatedByAdapter",
        "installedTokenScanZeroForClaudeCodeChannelFields",
    ])
    _require(d08.get("forwardedPayloadKeys") == ["provider", "stopReason"], "EXT-D08 forwarded payload keys drifted")
    event = d08.get("event", {})
    _require(event.get("kind") == "agent.stop" and event.get("payload", {}).get("provider") == "pact-backend-coder"
             and event.get("payload", {}).get("stopReason") == "end_turn", "EXT-D08 real adapter event drifted")
    _require(set(event.get("payload", {}).keys()) == {"provider", "stopReason"}, "EXT-D08 real adapter event forwarded extra fields")
    sent = set(d08.get("sentInputKeys") or [])
    discarded = set(d08.get("discardedFields") or [])
    # SubagentStop is the hook_event_name *value*, not an input key; the six Claude-Code
    # channel/input names below are the actual fields the control supplied and the adapter dropped.
    for field in ["hook_event_name", "stop_hook_active", "transcript_path", "last_assistant_message",
                  "background_tasks", "lastAssistantMessage", "session_crons", "agent_type", "transcript"]:
        _require(field in sent and field in discarded, f"EXT-D08 real control did not discard input {field}")
    _require("hook_event_name" in sent and "SubagentStop" not in sent, "EXT-D08 control input shape drifted")
    _require(set(d08.get("forwardedPayloadKeys", [])) == {"provider", "stopReason"}, "EXT-D08 forwarded extra fields")
    envelope = d08.get("evaluationEnvelope") or {}
    _require(envelope.get("v") == 1 and envelope.get("directives") == [{"kind": "silent"}], "EXT-D08 real worker result drifted")
    _require(envelope.get("meta", {}).get("hook") == "validate_handoff" and envelope.get("meta", {}).get("event") == "agent.stop",
             "EXT-D08 did not reach validate_handoff worker hook boundary")
    _require(d08.get("warnings") == [] and d08.get("workerWarnings") == [], "EXT-D08 adapter runtime warning status changed; revisit docs-only warning claim")
    warning = str(d08.get("warningText"))
    _require("no Claude-Code SubagentStop hook-control channel" in warning and "provider/stopReason" in warning
             and "does not receive those inputs" in warning, "EXT-D08 product-scope warning text drifted")
    return checks


def validate_host_report(report: Any, worktree: Path, *, asar_path: Path = ASAR_PATH,
                         expected_asar: str = EXPECTED_ASAR_SHA256, host_probe: Path = HOST_PROBE) -> dict[str, Any]:
    """Validate installed/pinned hashes and every real-worker host control report."""
    _require(isinstance(report, dict) and report.get("schemaVersion") == 1, "host probe report schema mismatch")
    wt = Path(worktree).resolve()
    tool = report.get("tool")
    _require(isinstance(tool, dict), "host probe tool metadata missing")
    _require(tool.get("script") == "host_contract_probe.mjs", "unexpected host probe script name")
    _require(tool.get("scriptSha256") == archive.sha256_file(host_probe), "host probe script hash differs from archived/executed source")
    ts = report.get("timestampUtc")
    _require(isinstance(ts, str) and ts.endswith("Z"), "host probe timestamp missing")
    try:
        datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BoundaryContractError("host probe timestamp invalid") from exc
    installed = report.get("installedHost")
    _require(isinstance(installed, dict), "installed host block missing")
    _require(isinstance(installed.get("asarPath"), str) and Path(installed["asarPath"]).resolve() == asar_path.resolve(),
             "installed ASAR path drifted")
    _require(asar_path.is_file(), f"installed ASAR missing: {asar_path}")
    actual_asar = archive.sha256_file(asar_path)
    _require(installed.get("asarSha256") == actual_asar, "installed ASAR report hash differs from actual read-only file")
    _require(actual_asar == expected_asar, f"installed ASAR hash differs from bound host build: {actual_asar}")
    _require(installed.get("asarBytes") == asar_path.stat().st_size == EXPECTED_ASAR_BYTES, "installed ASAR byte size mismatch")
    contracts = extract_installed_contracts(installed)
    token_scan = validate_token_scan(report.get("tokenScan"))
    hooks_root = wt / "vendor" / "pact-plugin" / "pact-plugin" / "hooks"
    pinned = validate_pinned_sources(hooks_root, report.get("pinned"))
    adapter = report.get("adapter")
    _require(isinstance(adapter, dict) and isinstance(adapter.get("files"), dict), "adapter hash manifest missing")
    adapter_root = wt / "adapters" / "dsh"
    expected_files = ["package.json", "index.js"] + sorted("lib/" + n for n in os.listdir(adapter_root / "lib") if n.endswith(".js"))
    _require(set(adapter["files"]) == set(expected_files), "adapter file hash set differs from current adapters/dsh files")
    adapter_files: dict[str, dict[str, Any]] = {}
    for rel in expected_files:
        fp = adapter_root / rel
        actual = archive.sha256_file(fp)
        meta = adapter["files"][rel]
        _require(isinstance(meta, dict) and meta.get("sha256") == actual and meta.get("bytes") == fp.stat().st_size,
                 f"adapter file hash/bytes mismatch: {rel}")
        adapter_files[rel] = {"bytes": fp.stat().st_size, "sha256": actual}
    _require(adapter.get("indexSha256") == adapter_files["index.js"]["sha256"], "adapter index hash mismatch")
    pkg = json.loads((adapter_root / "package.json").read_text(encoding="utf-8"))
    _require(adapter.get("packageVersion") == pkg.get("version"), "adapter package version mismatch")
    f05_checks = _validate_f05(report.get("f05"))
    f04_checks = _validate_f04(report.get("f04"))
    f07_checks = _validate_f07(report.get("f07"))
    d08_checks = _validate_d08(report.get("d08"))
    return {"timestampUtc": ts, "installed": contracts, "tokenScan": token_scan,
            "pinned": pinned, "pinnedContracts": extract_pinned_contracts(hooks_root, report.get("pinned")),
            "adapterFiles": adapter_files, "adapterVersion": pkg.get("version"), "tool": tool,
            "checks": {"f05": f05_checks, "f04": f04_checks, "f07": f07_checks, "d08": d08_checks}}


def _git_head(worktree: Path) -> str:
    import subprocess
    proc = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(worktree), capture_output=True, text=True, timeout=30)
    _require(proc.returncode == 0 and len(proc.stdout.strip()) == 40, "cannot read worktree git HEAD")
    return proc.stdout.strip()


def _boundary_baseline(worktree: Path) -> dict[str, Any]:
    """Baseline metadata bound into fresh boundary receipts (open shape; actual commands/hashes)."""
    import subprocess
    pin = json.loads((worktree / "harness" / "pact-pin.json").read_text(encoding="utf-8"))
    pkg = json.loads((worktree / "adapters" / "dsh" / "package.json").read_text(encoding="utf-8"))
    hooks_manifest = worktree / "vendor" / "pact-plugin" / "pact-plugin" / "hooks" / "hooks.json"
    dsh_bin = "/usr/local/bin/dsh"
    _require(Path(dsh_bin).is_file(), "installed dsh executable missing for host version binding")
    version_proc = subprocess.run([dsh_bin, "--version"], capture_output=True, text=True, timeout=30)
    _require(version_proc.returncode == 0 and version_proc.stdout.strip(), "installed dsh --version failed")
    vendor_commit = pin.get("commit") or pin.get("pinnedCommit")
    _require(isinstance(vendor_commit, str) and vendor_commit, "pact pin vendor commit missing")
    pact_version = pin.get("pactVersion")
    _require(isinstance(pact_version, str) and pact_version, "pact pin version missing")
    return {
        "head": _git_head(worktree),
        "vendorCommit": vendor_commit,
        "pactVersion": pact_version,
        "hooksManifestSha256": archive.sha256_file(hooks_manifest),
        "frameworkVersion": pkg.get("version"),
        "hostVersion": version_proc.stdout.strip().splitlines()[0],
    }


def _write_bytes_once(path: Path, data: bytes) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _require(path.read_bytes() == data, f"append-only raw artifact differs: {path}")
    else:
        path.write_bytes(data)
    return {"path": path.name, "bytes": len(data), "sha256": archive.sha256_bytes(data)}


def _artifact(root: Path, rel: str) -> dict[str, Any]:
    path = root / rel
    data = path.read_bytes()
    return {"path": rel, "bytes": len(data), "sha256": archive.sha256_bytes(data)}


def _write_mirror(root: Path, slug: str, receipt_id: str) -> str:
    source = root / "receipts" / (receipt_id + ".json")
    target = root / "boundaries" / ("ext-" + slug + ".json")
    data = source.read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        _require(target.read_bytes() == data, f"append-only boundary mirror differs: {target}")
    else:
        target.write_bytes(data)
    return target.relative_to(root).as_posix()


def _receipt_common(root: Path, worktree: Path, baseline: dict[str, Any], started_at: str, ended_at: str,
                    *, script: dict[str, Any], commands: list[dict[str, Any]], state_diff: dict[str, Any],
                    raw_artifacts: list[dict[str, Any]], sanitization: dict[str, Any]) -> dict[str, Any]:
    pinned_version = baseline.get("pactVersion")
    pinned_hooks = (f"content-hashed vendored PACT {pinned_version} hooks"
                    if isinstance(pinned_version, str) and pinned_version else "content-hashed vendored pinned PACT hooks")
    return {
        "lane": "BOUNDARIES",
        "started_at": started_at,
        "ended_at": ended_at,
        "baseline": baseline,
        "environment": {"cwd": os.getcwd(), "envWhitelist": sorted(os.environ.keys()),
                        "worktree": str(worktree), "scratchIsolation": "fresh /tmp scratch; no live profiles or pact state"},
        "inputs": {"worktree": str(worktree), "installedAsarPath": str(ASAR_PATH), "pinnedHooksRoot": str(worktree / "vendor/pact-plugin/pact-plugin/hooks"),
                   "readOnlyInstalledEvidence": True, "liveLlmCalls": 0},
        "oracle": {"installedHost": "content-hashed installed ASAR sources read-only", "pinnedHooks": pinned_hooks,
                   "realWorker": "HarnessWorker real pinned launcher dispatch for adapter controls"},
        "commands": commands,
        "raw_artifacts": raw_artifacts,
        "controls": {"negative": [], "positive": []},
        "state_diff": state_diff,
        "sanitization": sanitization,
        "script": script,
        "replayable": True,
        "limitations": [],
        "supersedes": None,
    }


def _require_official_real_provenance(root: Path) -> dict[str, Any]:
    """Fail closed unless official boundary provenance is real, unchanged and assessed."""
    provenance_checked = validate_ext_evidence(root)
    _require(provenance_checked.get("frozenEvidenceMode") == "real_read_only_worktree",
             "official boundary evidence requires explicit real_read_only_worktree provenance; fixture or legacy mode is not accepted")
    _require(provenance_checked.get("frozen_unchanged") is True and provenance_checked.get("gitCleanlinessAssessed") is True,
             "official boundary evidence requires a clean, genuinely assessed real frozen worktree")
    return provenance_checked


def run_boundaries(out_dir: Path, worktree: Path | None = None) -> dict[str, Any]:
    """Generate five fresh external-boundary receipts from hashed installed/pinned evidence and real worker controls."""
    import sys
    import time
    root = Path(out_dir).resolve()
    wt = Path(worktree).resolve() if worktree is not None else Path(__file__).resolve().parents[2]
    root.mkdir(parents=True, exist_ok=True)
    from . import archive as arc
    from . import receipts as receipt_api
    from . import probe_fork
    brokered = probe_fork.ensure_hermetic_evidence_env("boundaries", root, worktree=wt)
    if brokered is not None:
        return brokered
    started_mono = time.monotonic()
    started_at = _utc_now()
    # Provenance is a prerequisite, not a post-hoc label.  Refuse fixture,
    # legacy or invalid provenance before reading the installed host baseline,
    # spawning the host probe, archiving scripts or writing raw artifacts.
    _require_official_real_provenance(root)
    baseline = _boundary_baseline(wt)
    pinned_version = baseline["pactVersion"]
    script_host = arc.archive_script(HOST_PROBE, root, source_path="tools/parity_evidence/host_contract_probe.mjs")
    script_orch = arc.archive_script(Path(__file__).resolve(), root, source_path="tools/parity_evidence/boundaries.py")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    argv = [NODE, str(HOST_PROBE), str(wt), str(Path(tempfile.mkdtemp(prefix="pact-evidence-boundaries.", dir="/tmp"))), PINNED_PYTHON]
    scratch = Path(argv[3])
    t0 = time.monotonic()
    try:
        proc = subprocess.run(argv, cwd=str(wt), env=env, capture_output=True, text=True, timeout=180)
        duration_ms = round((time.monotonic() - t0) * 1000.0, 1)
        _require(proc.returncode == 0, f"host contract probe failed rc={proc.returncode}: {(proc.stderr or proc.stdout)[-3000:]}")
        try:
            report = json.loads(proc.stdout)
        except Exception as exc:
            raise BoundaryContractError(f"host contract probe emitted invalid JSON: {exc}: {proc.stdout[-1000:]}") from exc
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    _require(not scratch.exists(), "host probe scratch cleanup failed")
    validated = validate_host_report(report, wt)
    report_bytes = (json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    raw_report = _write_bytes_once(root / "boundaries" / "host-contract-report.json", report_bytes)
    report_art = {"path": "boundaries/" + raw_report["path"], "bytes": raw_report["bytes"], "sha256": raw_report["sha256"]}
    _require(report_art["sha256"] == arc.sha256_file(root / "boundaries" / "host-contract-report.json"), "archived host report hash mismatch")
    # Re-check after host probing and raw-report persistence so the emitted
    # receipts still bind the final assessed provenance, not only its preflight.
    provenance_checked = _require_official_real_provenance(root)
    provenance_source = root / "provenance" / "ext-evidence.json"
    provenance_bytes = provenance_source.read_bytes()
    raw_prov_path = root / "raw" / "EV-BOUND-EVIDENCE" / "provenance.ext-evidence.json"
    raw_prov = _write_bytes_once(raw_prov_path, provenance_bytes)
    provenance_art = {"path": raw_prov_path.relative_to(root).as_posix(), "bytes": raw_prov["bytes"], "sha256": raw_prov["sha256"]}
    scratch_removed = not scratch.exists()
    _require(scratch_removed, "scratch root still exists")
    ended_at = _utc_now()
    ts = validated["timestampUtc"]
    installed = validated["installed"]
    pinned_contracts = validated["pinnedContracts"]
    f05, f04, f07, d08 = report["f05"], report["f04"], report["f07"], report["d08"]
    source_hashes = {
        "runtimeTools": {"node": {"path": NODE, "version": report["tool"].get("nodeVersion")},
                         "python": {"path": PINNED_PYTHON, "version": sys.version.split()[0]},
                         "hostProbeScript": {"path": "tools/parity_evidence/host_contract_probe.mjs", "sha256": script_host["sha256"]},
                         "boundariesOrchestrator": {"path": "tools/parity_evidence/boundaries.py", "sha256": script_orch["sha256"]}},
        "installedAsar": {"path": str(ASAR_PATH), "sha256": installed["sourceHashes"] and report["installedHost"]["asarSha256"],
                          "bytes": report["installedHost"]["asarBytes"]},
        "installedHostSources": installed["sourceHashes"],
        "pinnedHookSources": validated["pinned"],
        "adapterFiles": validated["adapterFiles"],
    }
    commands = [{"argv": argv[:3] + ["<fresh-scratch>", PINNED_PYTHON], "cwd": str(wt), "exitCode": 0, "durationMs": duration_ms}]
    python_argv = [sys.executable, *sys.argv]
    py_duration = round((time.monotonic() - started_mono) * 1000.0, 1)
    python_commands = [{"argv": python_argv, "cwd": str(wt), "exitCode": 0, "durationMs": py_duration}]
    state_diff = {"liveProfilesChanged": False, "livePactStateChanged": False, "frozenEvidenceChanged": False, "vendorChanged": False,
                  "scratchRootRemoved": scratch_removed, "writes": "new files only inside supplied evidence root"}
    sanitization = {"secrets": "none read or written; no LLM/network call", "hostAccess": "installed ASAR opened read-only",
                    "sentinelValues": "synthetic D08 sentinels exist only in real worker scratch memory",
                    "environment": "fresh /tmp scratch roots, cleaned before receipts materialize"}
    tool_meta = {"name": "host_contract_probe.mjs", "version": report["tool"].get("nodeVersion"), "executable": NODE, "sha256": script_host["sha256"]}
    built: dict[str, str] = {}

    def emit(slugs: str, receipt_id: str, rows: list[str], scope_claims: list[dict[str, str]], *, oracle: dict[str, Any],
             expected: dict[str, Any], observed: dict[str, Any], predicate_results: dict[str, bool], raw_artifacts: list[dict[str, Any]],
             negative: list[str], positive: list[str], limitations: list[str], script: dict[str, Any], cmds: list[dict[str, Any]],
             tool: dict[str, Any] | None) -> dict[str, Any]:
        _require(all(v is True for v in predicate_results.values()), f"{receipt_id}: predicate not satisfied: {[k for k, v in predicate_results.items() if not v]}")
        summary = f"{receipt_id}: fresh hashed boundary witness matched all {len(predicate_results)} predicates; explicit external scope retained."
        receipt = receipt_api.build_receipt(
            root, receipt_id=receipt_id, lane="BOUNDARIES", rows=rows, scope_claims=scope_claims,
            started_at=started_at, ended_at=ended_at, baseline=baseline, environment={
                "cwd": os.getcwd(), "envWhitelist": sorted(os.environ.keys()), "worktree": str(wt),
                "scratchIsolation": "fresh /tmp scratch; live profiles and pact state untouched"},
            inputs={"worktree": str(wt), "installedAsar": str(ASAR_PATH), "installedAsarSha256": installed["contracts"]["preToolDecision"] and report["installedHost"]["asarSha256"],
                    "pinnedHookSources": validated["pinned"], "adapterVersion": validated["adapterVersion"],
                    "adapterFiles": validated["adapterFiles"], "realWorker": True, "liveLlmCalls": 0},
            oracle=oracle, commands=cmds, expected=expected, observed=observed,
            comparison={"result": "match", "summary": summary, "predicateResults": predicate_results},
            raw_artifacts=raw_artifacts,
            controls={"negative": negative, "positive": positive},
            state_diff=state_diff, sanitization=sanitization, script=script, replay_command="python3 -m tools.parity_evidence.cli boundaries --out docs/review/dsh-parity-remediation-2026-12-17/evidence",
            limitations=limitations, supersedes=None, evidence_class="fresh_deterministic_probe", tool=tool, replayable=True)
        built[slugs] = receipt_id
        return receipt

    host_expected_obs = {"environment": {"cwd": os.getcwd(), "envKeys": sorted(os.environ.keys())}}
    f05_observation = {
        "boundary": f05["boundary"],
        "controlKind": f05["controlKind"],
        "liveInstalledHostInvocation": f05.get("liveInstalledHostInvocation"),
        "controlledSyntheticToolName": f05.get("controlledSyntheticToolName"),
        "controlDisclosure": f05.get("controlDisclosure"),
        "installedPreToolDecisionKinds": installed["contracts"]["preToolDecisionKinds"],
        "installedPreToolDecisionRegion": installed["contracts"]["preToolDecision"],
        "installedSuccessConcludesTurnContractRegion": installed["contracts"]["toolExecutionSuccess"],
        "installedFailureConcludesTurnContractRegion": installed["contracts"]["toolExecutionFailure"],
        "installedDenyMaterialization": installed["pipeline"].get("denial"),
        "installedSuccessConcludesTurnRegion": installed["pipeline"].get("success"),
        "installedMaterializeFailureRegion": installed["pipeline"].get("materializeFailure"),
        "realWorkerCall5": {"decision": f05["calls"][4]["decision"], "decisionKeys": sorted(f05["calls"][4]["decision"].keys()),
                             "envelopeVersion": f05["calls"][4]["envelope"].get("v"), "directives": f05["calls"][4]["envelope"].get("directives"),
                             "newWarnings": f05["calls"][4].get("newWarnings")},
        "earlierCallsNoTurnStop": [{"call": c.get("call"), "envelopeVersion": c.get("envelope", {}).get("v"),
                                   "directiveKinds": [d.get("kind") for d in c.get("envelope", {}).get("directives", [])]} for c in f05["calls"][:4]],
        "controls": f05["checks"],
    }
    emit("f05", "EV-BOUND-F05", ["EXT-F05"], [{"rowId": "EXT-F05", "aspect": "installed-host-pretool-decision",
          "statement": "Installed DSH PreToolDecision only allows allow/deny/cancel/ask; deny materializes failed canonical result and concludeTurn is only on ToolExecutionSuccess. A controlled synthetic canonical uppercase Write tools/pre-execute event is passed directly to ctx.emit on the real adapter wire listener with a real pinned-hook worker; this is not a live installed-host invocation. Pinned acceptance stall call5 returns a strict deny reason carrying visible PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher), a v2 turn_stop directive whose gate field is the exact bounded acceptance_stall_launcher attribution, and one structured turn_stop_requested warning whose gate field matches and whose shadowed field is boolean false. No host-enforced graceful ending is claimed."}],
         oracle={"installedTypesAndPipeline": "hashed read-only installed ASAR sources", "pinnedHook": "acceptance_stall_gate.py + acceptance_stall_launcher.py hashes",
                 "realWorker": "HarnessWorker real pinned launcher dispatch + adapter wire tools/pre-execute listener", "checks": f05["checks"]},
         expected={"hostDecisionKeys": ["kind", "reason"], "kind": "deny", "guidance": "PACT_TURN_STOP_GUIDANCE (gate: acceptance_stall_launcher): ... Stop now instead of retrying or calling more tools. Stop reason: ...",
                   "earlierCalls": "no turn_stop before pinned call5", "governance": "no unsupported continue/stopReason/concludeTurn fields injected",
                   "turnStopGateAttribution": {"directiveField": "gate", "value": "acceptance_stall_launcher", "boundedNonblankString": True, "structuredWarning": {"gate": "acceptance_stall_launcher", "shadowed": False}}},
         observed={**host_expected_obs, "kind": "dsh-parity-installed-and-real-worker-boundary-f05", "sourceHashes": source_hashes,
                   "command": " ".join(commands[0]["argv"][:3]) + " <fresh-scratch> " + PINNED_PYTHON, "timestamp": ts, "observation": f05_observation,
                   "discardedInputs": ["No live LLM host turn was executed; live model turn stopping is not claimed", "Earlier calls also carried unrelated pinned bootstrap_gate co-denial; they are not claimed allowed"],
                   "warningText": f05["warningText"], "externalLimit": "Host pre-execute denial cannot gracefully conclude a turn; adapter appends explicit operator/model stop guidance and records warning. Host-enforced graceful turn ending is unsupported."},
         predicate_results={**f05["checks"], "installedHostHashesVerified": True, "pinnedSourceHashesVerified": True, "adapterFilesHashesVerified": True, "realWorkerProcessUsed": True},
         raw_artifacts=[report_art], negative=["strict unsupported host keys rejected by validator", "absence of turn_stop on earlier calls asserted", "missing, malformed or mismatched turn_stop gate attribution rejected", "shadowed, unparsed, missing or mismatched structured warning attribution rejected", "mutated installed-type fixture fails parser"],
         positive=["real pinned worker launcher call5 v2 envelope deny+turn_stop with exact gate attribution", "adapter wire enforce call5 strict deny reason with visible guidance and unshadowed structured warning carrying the same gate"],
         limitations=["Real worker proves pinned launcher + engine protocol v2 + adapter host listener. No live LLM turn or host-managed graceful stop was measured.",
                      "Calls 1..4 observed incidental bootstrap_gate co-denial in the synthetic fixture; this proof only binds call5 turn_stop guidance and strict host shape.",
                      "No runtime files or adapter code were modified by this evidence run; hashes bind the adapter bytes present when executed."],
         script=script_host, cmds=commands, tool=tool_meta)

    f04_observation = {
        "boundary": f04["boundary"],
        "controlKind": f04["controlKind"],
        "installedJobProducerKinds": f04["installedJobProducerKinds"],
        "hookFacingKinds": f04["hookFacingKinds"],
        "pinnedLeadCountableTypes": f04["pinnedLeadCountableTypes"],
        "installedStatic": f04["installedStatic"],
        "timing": f04["timing"],
        "installedJobsServiceContract": installed["jobs"],
        "adapterControls": f04["adapterControls"],
        "expectedMappedJobs": f04["expectedMappedJobs"],
        "reachability": f04["reachability"],
        "controls": f04["checks"],
    }
    emit("f04", "EV-BOUND-F04", ["EXT-F04"], [{"rowId": "EXT-F04", "aspect": "optional-jobs-service-boundary",
          "statement": "Installed host exposes optional ctx.jobs JobRegistry.list(caller) with JobView fields id/kind/label/owner/status/output and built-in producer kinds bash, pwsh, pty-send and workflow. In controlled real-adapter-wire plus real pinned-HookWorker fixtures, only active caller-owned jobs map to canonical background_tasks with id/type/status/command; terminal completed/killed/failed, foreign-owned and unowned jobs are excluded. Installed bash, pwsh and pty-send map to pinned hook type shell and installed workflow maps to workflow; upstream types shell/subagent/monitor/MCP task are preserved; unknown kinds stay raw. For installed owned active stopping jobs, the adapter normalizes only the hook-facing status to running without mutating the raw host JobView: stopping bash/pwsh/pty-send become hook-facing shell/running and reach the pinned lead guard, which triggers exactly one steer and blocks once (the capped list names five countable jobs plus and 1 more); stopping workflow maps to workflow/running but type workflow remains uncounted and silent. Upstream shell stopping, queued or other unknown statuses, and unknown kinds remain raw and uncounted. Pinned lead turn-end guard LEAD_JOB_TYPES counts only shell. Absent, rejecting, invalid or hanging service yields visible JOBS_SERVICE_UNAVAILABLE and no fabricated empty success. Each control explicitly awaits worker.start() before measuring only the single emit with monotonic performance.now(); cold worker spawn/readiness is reported separately as workerStartupMs, and the hanging lower bound reflects the adapter 1000 ms jobs-list timeout. Live PACT plugin context reachability and live LLM steering are not observed."}],
         oracle={"installedJobsTypes": [installed["sourceHashes"] and "dsh-jobs/src/index.ts", "dsh-jobs/src/view.ts"], "realWorker": "real Python HarnessWorker turn.stop events + adapter wire agent/turn-stopping listener",
                 "jobsService": "controlled installed-shaped JobView fixtures injected as plain ctx.get('jobs') fixture services in isolated scratch through the real adapter wire and real pinned-hook worker; not live host injection", "checks": f04["checks"]},
         expected={"activeOwnedOnly": f04["expectedMappedJobs"], "terminalStatusesExcluded": ["completed", "killed", "failed"],
                   "foreignAndUnownedExcluded": True, "rawHostJobViewsMutated": False,
                   "installedActiveStoppingProjection": {"bash": "hook-facing shell/running (countable, steered/blocked once); raw host JobView stopping unchanged", "pwsh": "hook-facing shell/running (countable, steered/blocked once); raw host JobView stopping unchanged", "pty-send": "hook-facing shell/running (countable, steered/blocked once); raw host JobView stopping unchanged", "workflow": "hook-facing workflow/running (type workflow uncounted, silent); raw host JobView stopping unchanged"},
                   "rawStatusProjection": {"upstream-shell-stopping": "shell/stopping raw, uncounted", "bash-queued": "shell/queued raw, uncounted", "unknown-stopping": "custom-job/stopping raw, uncounted", "unknown-custom-running": "custom-job/running raw, uncounted"},
                   "timing": f04["timing"], "absentService": "JOBS_SERVICE_UNAVAILABLE warning and no background_tasks",
                   "installedProducerKinds": ["bash", "pwsh", "pty-send", "workflow"], "pinnedLeadCountableTypes": ["shell"],
                   "workflowOnlyLeadControl": "a stopping installed workflow maps to workflow/running but the pinned lead guard does not count or steer it in this control",
                   "unknownKind": "stopping unknown custom-job kept raw and uncounted", "boundWaitMs": 1000, "noSessionCronsFabrication": True},
         observed={**host_expected_obs, "kind": "dsh-parity-optional-jobs-service-boundary-f04", "sourceHashes": source_hashes,
                   "command": " ".join(commands[0]["argv"][:3]) + " <fresh-scratch> " + PINNED_PYTHON, "timestamp": ts, "observation": f04_observation,
                   "discardedInputs": ["No live PACT plugin context was inspected for a jobs service; reachability remains not-observed", "No live LLM turn was steered; fixture agent.steer only", "Unowned jobs are not forwarded"],
                   "warningText": f04["warningText"], "externalLimit": "ctx.jobs is optional per profile. Installed static service proof plus controlled installed-shaped job fixtures through the real adapter wire and real pinned worker do not claim live PACT plugin context reachability or live LLM steering. bash/pwsh/pty-send map to pinned shell and reach the lead guard in controls; installed owned active stopping bash/pwsh/pty-send normalize only the hook-facing status to running (raw host JobViews untouched) and are counted/steered once; stopping workflow normalizes to workflow/running but remains uncounted/silent; upstream shell stopping, queued/unknown statuses and unknown kinds stay raw and uncounted; terminal, foreign-owned and unowned jobs are excluded. Timing covers only the single emit after explicit worker.start(); cold worker spawn/readiness is reported separately as workerStartupMs, and no live-host timing is claimed."},
         predicate_results={**f04["checks"], "liveReachabilityNotClaimed": True, "installedHostHashesVerified": True, "pinnedSourceHashesVerified": True, "adapterFilesHashesVerified": True, "elapsedExcludesColdWorkerStartup": f04["timing"]["coldStartupIncludedInElapsedMs"] is False, "rawServiceFixturesUnchanged": f04["checks"].get("rawServiceFixturesRemainUnchanged")},
         raw_artifacts=[report_art], negative=["absent service produces visible warning and no empty background_tasks", "rejecting list, invalid shape and hanging list fail visible", "fabricated live jobs reachability rejected by validator"],
         positive=["present fixture lists caller session and maps only active owned jobs in order across installed bash/pwsh/pty-send/workflow and upstream canonical kinds", "installed owned active stopping bash/pwsh/pty-send normalize only hook-facing status to shell/running and reach the pinned lead guard exactly once; raw host fixtures are unchanged", "installed stopping workflow normalizes to workflow/running but remains uncounted and silent; upstream shell stopping, queued/unknown statuses and unknown custom kinds remain raw and uncounted", "real worker sees turn.stop lifecycle event for every control; absent/rejecting/invalid/hanging services warn visibly, with emit-only timing after explicit worker.start() prewarm and separate workerStartupMs"],
         limitations=["The jobs service in controls is an installed-shaped fixture injected as a plain ctx.get('jobs') service through the real adapter wire and real Python worker, not a live runtime service observed through a live PACT profile.",
                      "Live LLM turn steering and actual host ctx.jobs reachability were not directly measured and are explicitly recorded not-observed; agent.steer is a scratch fixture.",
                      "Installed workflow, including stopping workflow normalized to workflow/running, stays type workflow while pinned lead LEAD_JOB_TYPES counts only shell; this evidence does not claim workflow jobs steer the lead guard. Teammate OWN_PROCESS guard behavior is not measured here.",
                      "Timing is warm-invocation emit-only evidence: each real worker is explicitly prestarted with worker.start() before measured emit, cold spawn/readiness is separate workerStartupMs, and monotonic performance.now() bounds are not live installed-host timing measurements.",
                      "No live profile or session state was touched."],
         script=script_host, cmds=commands, tool=tool_meta)

    f07_observation = {
        "boundary": f07["boundary"],
        "controlKind": f07["controlKind"],
        "liveInstalledHostToolInvocation": f07.get("liveInstalledHostToolInvocation"),
        "liveFileEdits": f07.get("liveFileEdits"),
        "installedRc4ApplyPatchDto": f07.get("installedRc4ApplyPatchDto"),
        "pinnedTrackerContract": f07.get("pinnedTrackerContract"),
        "pinnedBackgroundGuard": pinned_contracts.get("backgroundGuard"),
        "pinnedTrackerSinglePathContract": pinned_contracts["trackFiles"],
        "pinnedFileTrackerSinglePathContract": pinned_contracts["fileTracker"],
        "pinnedTrackers": {"track_files": validated["pinned"], "file_tracker": validated["pinned"]},
        "adapterCases": f07["cases"], "visibleDiagnosticLiteral": f07.get("visibleDiagnosticLiteral"),
        "enforcement": f07.get("enforcement"), "limitedRepairGuidance": f07.get("limitedRepairGuidance"),
        "enforcementScope": f07.get("enforcementScope"),
        "nonEnforcedControls": f07.get("nonEnforcedControls"), "shadowOffWarningText": f07.get("shadowOffWarningText"),
        "logWarningText": f07.get("logWarningText"), "modelVisibleDenialText": f07.get("modelVisibleDenialText"), "controls": f07["checks"],
    }
    f07_external_limit = ("Pinned PostToolUse trackers accept one file_path per call. Installed rc.4 apply_patch DTO authority is the input string patch payload; only optional non-addressing sandbox_permissions and justification may accompany it. ANY other own key, including legacy patch or forged file_path, is conflicting_native_fields with targetCount 0 and no file_path; missing/nonstring input or wrong-typed escalation is unsupported_native_payload. "
                          "Host adapter normalizes a single unambiguous installed input Add/Update target to canonical Edit plus one file_path. Under worktree_guard enforce, every limited or unsupported installed DTO is refused before the worker/ask path with a strict host deny carrying model-visible PATCH_TRACKING_LIMITED repair guidance. "
                          "Under separately controlled shadow and off modes, the same limited or hostile DTO is not refused: it reaches the real worker boundary with raw arguments untouched and no partial tracked path, and logs only an honest mode-labelled PATCH_TRACKING_LIMITED warning; no tracking or enforcement is claimed there. "
                          "Controls are synthetic canonical tool.pre events through the real adapter wire and real pinned worker, not a live installed-host tool invocation or filesystem edit. This is not an automatic multi-file tracker implementation.")
    emit("f07", "EV-BOUND-F07", ["EXT-F07"], [{"rowId": "EXT-F07", "aspect": "pinned-tracker-single-path-multi-target-boundary",
          "statement": "Pinned PACT v%s track_files.py/file_tracker.py accept only one hook-facing file_path per call. Controlled synthetic canonical installed rc.4 apply_patch DTO events are passed through the real adapter wire listener and real pinned Python worker; this is not a live installed-host invocation or file edit. The authoritative DTO input is input:string; optional non-addressing sandbox_permissions/justification strings are permitted. Single unambiguous Add/Update input is normalized to canonical Edit args.file_path for tracking and reaches the worker. Multi targets, delete, move/rename/copy, conflicting or extra own keys (including legacy patch, forged file_path and hostile dual-key input), missing/nonstring input and wrong-typed escalation are limited. Under worktree_guard enforce every limited installed DTO is refused before the worker/ask path with a strict host PreToolDecision {kind: deny, reason: PATCH_TRACKING_LIMITED + explicit split-into-single-Add/Update repair guidance}; no partial file_path, native raw args untouched, and one structured PATCH_TRACKING_LIMITED warning logged per case. Separately controlled shadow/off modes are NOT refused: limited DTOs reach the real worker boundary with only an honest mode-labelled warning, raw args unchanged, no partial tracked path and no enforcement claim. Native patch is not executed by this evidence." % pinned_version}],
         oracle={"installedPinnedHookSources": "hashed track_files.py + file_tracker.py + hooks.json + pinned stop_background_gate/turn_end guard sources", "realWorker": "real Python HarnessWorker tool.pre through adapter wire tools/pre-execute controlled synthetic canonical events in enforce, shadow and off modes", "checks": f07["checks"]},
         expected={"single-add": "installed {input} Add File single target -> normalized canonical Edit args.file_path src/only.txt; host allow; real worker observes tool.pre", "single-update": "installed {input} Update File single target -> normalized canonical Edit args.file_path src/existing.txt; host allow; real worker observes tool.pre",
                   "legitimateEscalation": "installed input DTO plus optional sandbox_permissions and justification strings -> host allow, worker input keeps raw DTO fields plus one file_path",
                   "multiTargets": "installed input Add+Add limited multiple_targets count 2 under enforce -> strict host deny PATCH_TRACKING_LIMITED with repair guidance; no worker/ask call; no partial tracked path",
                   "deleteAndMove": "installed input delete/move under enforce -> strict host deny PATCH_TRACKING_LIMITED with repair guidance; no worker/ask call; no partial tracking",
                   "hostileAndMalformedDto": "conflicting_native_fields (hostile dual-key input outside + patch, forged file_path, extra raw key, legacy patch-only) and unsupported_native_payload (missing/nonstring input, wrong-typed sandbox_permissions/justification) -> strict deny under enforce, no worker/ask",
                   "shadowAndOff": "separately wired worktree_guard shadow/off -> host allow, real worker tool.pre observed, normalized input retains raw DTO keys only with no partial file_path, one honest warning labelled with that guard mode and no enforcement wording"},
         observed={**host_expected_obs, "kind": "dsh-parity-pinned-tracker-single-path-boundary-f07", "sourceHashes": source_hashes,
                   "command": " ".join(commands[0]["argv"][:3]) + " <fresh-scratch> " + PINNED_PYTHON, "timestamp": ts, "observation": f07_observation,
                   "discardedInputs": ["No live installed-host tool invocation or filesystem patch execution occurred; synthetic canonical tool.pre events were passed to the real adapter wire listener and real pinned worker", "Every enforced limited/unsupported installed DTO is refused before worker/ask and is not partially tracked; hostile extra keys never contribute a tracked path", "Shadow/off limited controls are not refused and are not tracked; raw DTO keys/values remain intact without a synthesized partial file_path, and only their honest mode-labelled warning and worker observation are evidence"],
                   "warningText": f07["warningText"], "externalLimit": f07_external_limit},
         predicate_results={**f07["checks"], "pinnedManifestHashVerified": True, "adapterFilesHashesVerified": True, "installedHostHashesVerified": True},
         raw_artifacts=[report_art], negative=["multi target installed input yields strict host deny PATCH_TRACKING_LIMITED + repair guidance, structured warning, no worker/ask call and no partial file_path", "installed input delete/move likewise refused with warning and guidance", "hostile dual-key input outside + allowed patch, forged file_path, extra raw key, legacy patch-only, missing/nonstring input and wrong-typed escalation all denied under enforce with raw arguments untouched", "shadow/off hostile or multi-target DTOs are not refused but still emit no partial file_path and only honest mode-labelled warnings", "wrong pinned source hash rejected", "native tool name/args mutation rejected"],
         positive=["installed input Add/Update allowed and normalized to single tracked path without warning; real worker saw tool.pre for both single cases", "legitimate sandbox_permissions and justification strings preserved and still allowed with one tracked path", "real worker was not invoked for any enforced limited or hostile/malformed installed DTO", "separately controlled shadow/off limited DTOs reached the real worker, were allowed without enforcement claims, retained raw DTO arguments only and warned with their own guard mode"],
         limitations=["Adapter normalization, host denial or allow return and real worker hook dispatch were observed on controlled synthetic canonical tool.pre events in scratch; no installed host pipeline ran the tool and no patch was applied to a project tree.",
                      "Enforce is the only mode that refused limited or malformed installed DTO controls. Separate shadow/off controls demonstrate honest warning-only behavior without enforcement or partial tracking; they are not counted as enforcement.",
                      "PATCH_TRACKING_LIMITED + repair guidance is visible to the model in the enforced deny reason and to operators in structured mode-labelled warning logs/docs; shadow/off warnings truthfully report non-enforcement. This is not an automatic multi-file tracker implementation."],
         script=script_host, cmds=commands, tool=tool_meta)

    d08_observation = {
        "installedSubagentContract": installed["subagent"],
        "installedClaudeCodeHookTokenScan": validated["tokenScan"],
        "pinnedValidateHandoff": pinned_contracts["validateHandoff"],
        "realWorkerAdapterEvent": d08["event"], "sentInputKeys": d08["sentInputKeys"], "discardedFields": d08["discardedFields"],
        "forwardedPayloadKeys": d08["forwardedPayloadKeys"], "evaluationEnvelope": d08["evaluationEnvelope"], "runtimeWarnings": d08.get("warnings"),
        "adapterRuntimeWarningEmitted": False, "controls": d08["checks"],
    }
    emit("d08", "EV-BOUND-D08", ["EXT-D08"], [{"rowId": "EXT-D08", "aspect": "subagent-stop-control-channel-and-input-boundary",
          "statement": "Installed DSH ASAR exposes no Claude-Code SubagentStop hook-control channel or transcript_path/last_assistant_message/background_tasks/stop_hook_active/hook_event_name inputs; Cordis subagent/end is observe-only with a distinct provider payload. Real worker adapter control forwards only provider/stopReason and discards transcript, last message, jobs and loop-guard inputs before validate_handoff. Visible scope warning is documentation, not an adapter runtime diagnostic."}],
         oracle={"installedTypes": "hashed dsh-subagent/src/index.ts + types.ts and full ASAR token scan", "pinnedHook": "hashed validate_handoff.py", "realWorker": "HarnessWorker agent.stop worker hook boundary", "checks": d08["checks"]},
         expected={"forwardedPayloadKeys": ["provider", "stopReason"], "discardedInputs": list(d08["discardedFields"]), "adapterRuntimeWarnings": [], "visibility": "docs product-scope warning only"},
         observed={**host_expected_obs, "kind": "dsh-parity-subagent-stop-boundary-d08", "sourceHashes": source_hashes,
                   "command": " ".join(commands[0]["argv"][:3]) + " <fresh-scratch> " + PINNED_PYTHON, "timestamp": ts, "observation": d08_observation,
                   "discardedInputs": d08["discardedFields"], "warningText": d08["warningText"],
                   "externalLimit": "Installed DSH provides no Claude-Code SubagentStop hook channel and does not supply transcript, last_assistant_message, background_tasks, stop_hook_active or hook_event_name. Adapter forwards only provider/stopReason declaration. No adapter runtime warning emitted; product-scope warning is visible in documentation."},
         predicate_results={**d08["checks"], "installedSubagentHashesVerified": True, "pinnedValidateHandoffHashVerified": True, "adapterRuntimeWarningAbsentConfirmed": True},
         raw_artifacts=[report_art], negative=["installed type fixture mutation fails parser", "token scan zero asserted", "adapter forwarding any discarded sentinel rejected", "installed camelCase lastAssistantMessage acknowledged but not forwarded; absence not overclaimed"],
         positive=["real worker validate_handoff agent.stop envelope observed", "only provider/stopReason forwarded; original info object untouched"],
         limitations=["Visibility of this external limit is documentation-level only; js-bridge explicitly chose no adapter runtime warning for D08.",
                      "This proof binds the declaration boundary, not semantic HANDOFF validation quality. No transcript, final-message or background-job input reaches validate_handoff.",
                      "The installed optional camelCase lastAssistantMessage on Cordis subagent/end is not forwarded either; no claim that camelCase field is absent from ASAR."],
         script=script_host, cmds=commands, tool=tool_meta)

    evidence_observation = {
        "provenance": provenance_checked,
        "linkedA23ExternalEvidence": True,
        "a23LinkSummary": "EV-L8-015..019 fresh receipts supersede old RCPT-L8-015..019 under closed_documented_external_limit; old verdicts not upgraded; frozen caveat retained on five rows.",
        "noFabricatedOldBytes": True,
        "retainedReferenceNuance": provenance_checked.get("retainedReferenceComparison"),
    }
    evidence_warning = ("Historical evidence limit: all nine old L8 receipts declared script hashes absent from the new execution archive. "
                        "The dc5bb46a... declared hash bytes are retained in frozen historical reference files outside the archive for six receipts; "
                        "the other three old declared hashes are unretained/unrecoverable. Retained reference artifacts are NOT proof bytes for old receipts and were not substituted. No missing historical script bytes were fabricated or reconstructed. "
                        "Old verdicts remain unupgraded; provenance caveat remains on TASK-01-mirror-write-through, TASK-02-metadata-merge, LIF-01-stop-agent-taskstop, LIF-02-wake-ledger, LIF-03-adoption-reconcile.")
    emit("evidence", "EV-BOUND-EVIDENCE", ["EXT-EVIDENCE"], [{"rowId": "EXT-EVIDENCE", "aspect": "a23-old-unretained-script-bytes-absence-provenance",
          "statement": "Links evidence-core A23 provenance and archive verification: nine historical RCPT-L8 receipts declared hashes absent from new archive, six receipt hashes retained only as separately preserved frozen historical reference artifacts outside archive, three unretained; no missing bytes fabricated; old verdicts unupgraded; five EBDM rows retain caveat; fresh EV-L8-015..019 archive-bound and verified."}],
         oracle={"provenance": str(provenance_source), "provenanceSha256": provenance_checked["provenanceSha256"],
                 "archiveVerifier": "tools.parity_evidence.archive.verify_archive", "frozenOldReceiptHashesRecomputed": True, "freshL8ReceiptSchema": "tools.parity_evidence.receipts.validate_receipt"},
         expected={"oldReceiptIds": A23_OLD_RECEIPTS, "affectedOldRows": list(A23_AFFECTED_ROWS), "archiveAbsentForOldDeclaredHashes": True,
                   "declaredBytesRetainedInNewArchive": False, "oldVerdictsUpgraded": 0, "closure": A23_CLOSURE, "fabricatedBytes": 0},
         observed={**host_expected_obs, "kind": "dsh-parity-a23-external-evidence-absence-provenance", "sourceHashes": {"provenance": {"path": str(provenance_source), "sha256": provenance_checked["provenanceSha256"]},
                   "boundariesOrchestrator": {"path": "tools/parity_evidence/boundaries.py", "sha256": script_orch["sha256"]}, "freshL8Receipts": provenance_checked["freshL8Receipts"]},
                   "command": " ".join(python_argv), "timestamp": ended_at, "observation": evidence_observation,
                   "discardedInputs": ["Old receipts RCPT-L8-025/027/029 and any other unretained historical script bytes are not reconstructed or fabricated", "Frozen retained rev1 reference bytes are not substituted as proof for old receipts and not copied into execution archive"],
                   "warningText": evidence_warning, "externalLimit": "closed_documented_external_limit: old declared script bytes are absent from execution archive; six declared hashes retained only as frozen historical reference outside archive, three unretained. No old verdict upgraded; caveat remains on five EBDM rows."},
         predicate_results={"provenanceSchemaAndKindValid": True, "nineOldReceiptsListedAbsentFromArchive": True, "oldFrozenReceiptHashesVerified": True, "fourDistinctDeclaredHashesAbsentFromArchive": True,
                            "retainedRev1NotOverclaimedAndHashMatches": True, "fiveAffectedRowsExact": True, "zeroOldVerdictsUpgraded": True, "freshL8ReceiptsSchemaArchiveVerified": True, "archiveVerifyTrue": True, "noFabricatedBytes": True},
         raw_artifacts=[provenance_art], negative=["nonexistent or fabricated old archive bytes rejected", "retained reference bytes not claimed as old receipt proof", "old verdict upgrades rejected", "missing provenance fails closed"],
         positive=["actual shared provenance and frozen old receipt hashes recomputed", "fresh EV-L8-015..019 receipts schema and archived scripts bound", "archive.verify_archive true"],
         limitations=["This receipt links evidence-core A23 frozen provenance and verifies associations; it does not rerun L8 or recreate missing historical bytes.",
                      "Only provenance-referenced frozen old receipts/fresh L8 receipts are part of this link; other fresh arm receipts are owned by evidence-core.",
                      "The evidence root is an append-only evidence artifact namespace; live product state is untouched."],
         script=script_orch, cmds=python_commands, tool={"name": "boundaries.py", "version": sys.version.split()[0], "executable": sys.executable, "sha256": script_orch["sha256"]})

    mirrors = {slug: _write_mirror(root, slug, rid) for slug, rid in built.items()}
    mirrors["f05"] = _write_mirror(root, "f05", built["f05"])
    _require(len(built) == 5, "expected five boundary receipts")
    return {"pass": True, "root": str(root), "receiptIds": built, "receipts": built, "mirrors": mirrors,
            "hostReport": report_art, "sourceHashes": source_hashes, "installedStatic": {
                "preToolDecisionKinds": installed["contracts"]["preToolDecisionKinds"], "tokenScan": validated["tokenScan"],
                "pinnedHookSources": validated["pinned"], "adapterFiles": validated["adapterFiles"]},
            "realWorkerControls": {"f05": f05["checks"], "f04": f04["checks"], "f07": f07["checks"], "d08": d08["checks"]},
            "reachability": f04["reachability"], "externalEvidenceClosure": A23_CLOSURE}
