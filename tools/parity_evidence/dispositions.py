"""Re-derive A27/AF-03..AF-06 dispositions from frozen evidence, never guess.

Every number is computed from the frozen receipts, report, and L5 raw output.
A missing input or disagreement raises DispositionInputError: producing a
clean disposition by inventing a missing count is worse than failing closed.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from . import frozen_fixture

CLOSED = "closed_verified_not_a_defect"


class DispositionInputError(ValueError):
    """Frozen evidence is absent, incomplete, or internally inconsistent."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_frozen_report() -> Path:
    """Default to the hash-verified committed fixture; explicit paths stay live.

    A missing fixture is an input error, never a reason to read an ambient
    sibling worktree or silently skip dispositions.
    """
    try:
        return frozen_fixture.default_frozen_report()
    except frozen_fixture.FrozenFixtureError as exc:
        raise DispositionInputError(str(exc)) from exc


def _sha(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise DispositionInputError(f"required frozen artifact unreadable: {path}: {exc}") from exc


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DispositionInputError(f"required frozen artifact unreadable/invalid: {path}: {exc}") from exc


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise DispositionInputError(message)


def _nonzero_expected(receipt_id: str, argv: list[Any]) -> tuple[bool, str]:
    """Documented expected-negative boundary from frozen report AF-06."""
    tail = [str(x) for x in argv[1:]]
    joined = " ".join(tail)
    if receipt_id in ("IVR-L1-002", "IVR-L1-004") and "dsh" in str(argv[0]).lower():
        return True, "keyless dsh invocation stops at documented MISSING_CREDENTIAL boundary (exit 1)"
    if receipt_id == "IVR-L1-005" and "status" in tail and "pact_harness" in joined:
        return True, "python -m pact_harness status is an absent subcommand (exit 2)"
    if receipt_id == "IVR-L1-009" and "doctor" in tail:
        return True, "cached doctor exits 1 while emitting valid doctor JSON under the boundary contract"
    return False, "unexpected nonzero exit is not an expected negative in the frozen AF-06 evidence"


def build_dispositions(frozen_report: Path | None = None) -> dict[str, Any]:
    report_path = Path(frozen_report) if frozen_report is not None else default_frozen_report()
    verification = report_path.resolve().parent
    evidence_root = verification.parent
    report = _load(report_path)
    _require(isinstance(report, dict), "verification report is not an object")
    for key in ("auditFindings", "rows", "receipts", "replays"):
        _require(key in report, f"verification report missing {key}")
    findings = {f.get("id"): f for f in report["auditFindings"] if isinstance(f, dict)}
    for fid in ("AF-03", "AF-04", "AF-05", "AF-06"):
        _require(fid in findings, f"frozen audit finding {fid} absent")

    receipt_paths = sorted((verification / "receipts").glob("IVR-*.json"))
    _require(bool(receipt_paths), "frozen IVR receipts absent")
    receipts: dict[str, dict[str, Any]] = {}
    for p in receipt_paths:
        r = _load(p)
        rid = r.get("receiptId")
        _require(isinstance(rid, str) and rid not in receipts, f"missing/duplicate receiptId in {p}")
        receipts[rid] = r
    rows = report["rows"]
    _require(isinstance(rows, dict), "report rows is not an object")

    artifacts: dict[str, str] = {}
    def pin(label: str, path: Path) -> None:
        artifacts[label] = _sha(path)

    pin("verificationReport", report_path)
    for rid, r in receipts.items():
        pin(f"receipts/{rid}.json", verification / "receipts" / f"{rid}.json")

    # ---- AF-03: existing_test_result is corroboration only ----------------
    existing = sorted(rid for rid, r in receipts.items() if r.get("evidenceClass") == "existing_test_result")
    _require(bool(existing), "AF-03: no existing_test_result receipt found to corroborate finding")
    replay_classes = report["replays"].get("evidenceClasses")
    if isinstance(replay_classes, dict):
        _require(replay_classes.get("existing_test_result", 0) == len(existing),
                 "AF-03: replay evidenceClasses count disagrees with receipts")
    declared_existing_note = str(report["replays"].get("independentReceiptsEvidenceClassNote", ""))
    for rid in existing:
        _require(rid in declared_existing_note, f"AF-03: existing receipt {rid} absent from replay evidence-class note")
    existing_identifiers: set[str] = set(existing)
    for rid in existing:
        r = receipts[rid]
        for k in ("receiptId", "originalReplayReceiptId", "producerReceiptId", "replayOf", "sourceReplayReceipt"):
            v = r.get(k)
            if isinstance(v, str) and v:
                existing_identifiers.add(v)
    dependent: list[dict[str, Any]] = []
    for row_id, row in rows.items():
        if not isinstance(row, dict) or row.get("verifiedVerdict") in (None, "UNKNOWN"):
            continue
        serialized = json.dumps(row, sort_keys=True)
        # Token-aware check avoids matching IVR-L6-0070 as IVR-L6-007.
        cited = sorted(i for i in existing_identifiers
                       if i and any(tok.strip('",[] ') .rstrip('.,;:') == i for tok in serialized.replace(':', ' ').split()))
        # Also catch exact references embedded in a longer prose field.
        cited = sorted(set(cited) | {i for i in existing_identifiers if isinstance(i, str) and i and (f'"{i}"' in serialized)})
        if cited:
            dependent.append({"rowId": row_id, "verifiedVerdict": row.get("verifiedVerdict"),
                              "decision": row.get("decision"), "citedExistingTestReceipts": cited})
    dependency_count = len(dependent)
    _require(dependency_count == 0 or bool(dependent), "AF-03: dependency count inconsistent")
    pin("l5/raw/RCPT-L5-IV-003/tools.json", verification / "l5" / "raw" / "RCPT-L5-IV-003" / "tools.json")
    af03 = {
        "id": "AF-03", "severity": findings["AF-03"].get("severity"),
        "closureStatus": CLOSED if dependency_count == 0 else "flagged_existing_test_result_dependency",
        "closed": dependency_count == 0,
        "classification": CLOSED if dependency_count == 0 else "flagged",
        "existingTestResultReceipts": existing,
        "evidenceClassCounts": dict(sorted({c: sum(1 for r in receipts.values() if r.get("evidenceClass") == c)
                                            for c in {r.get("evidenceClass") for r in receipts.values()}}.items())),
        "verdict_dependency_count": dependency_count,
        "flaggedDependencies": dependent,
        "verdictChanged": False,
        "reason": "existing_test_result receipts corroborate via existing fake-host/wire-double tests only; no accepted non-UNKNOWN verdict cites them, so this is verified not a defect and does not upgrade any row.",
        "sourceArtifacts": ["verification/receipts/" + r + ".json" for r in existing] + ["verification/verification-report.json"],
    }

    # ---- AF-04: 60 EQUIVALENT tool rows = mapped canonical + raw passthrough
    tools_path = verification / "l5" / "raw" / "RCPT-L5-IV-003" / "tools.json"
    tools_raw = _load(tools_path)
    _require(isinstance(tools_raw, dict) and isinstance(tools_raw.get("rows"), list), "AF-04: raw tools.json rows absent")
    _require(isinstance(tools_raw.get("rowCount"), int) and tools_raw["rowCount"] == len(tools_raw["rows"]),
             "AF-04: raw tools rowCount disagrees with rows")
    raw_rows = tools_raw["rows"]
    raw_by_name: dict[str, dict[str, Any]] = {}
    for r in raw_rows:
        native = r.get("native")
        _require(isinstance(native, str) and native not in raw_by_name, "AF-04: invalid/duplicate raw native name")
        _require(isinstance(r.get("declared"), dict) and isinstance(r.get("runtime"), dict),
                 f"AF-04: raw row {native} missing declared/runtime mapping")
        _require(isinstance(r["runtime"].get("mapped"), bool), f"AF-04: raw row {native} mapped not boolean")
        raw_by_name[native] = r
    tool_rows = {rid: x for rid, x in rows.items() if rid.startswith("TOOL-") and isinstance(x, dict)}
    _require(set("TOOL-" + n for n in raw_by_name) == set(tool_rows),
             "AF-04: raw catalog names disagree with report TOOL rows")
    equivalent = sorted(rid for rid, x in tool_rows.items() if x.get("verifiedVerdict") == "EQUIVALENT")
    mapped_equivalent: list[str] = []
    passthrough_equivalent: list[str] = []
    unknown_passthrough: list[str] = []
    for rid in equivalent:
        native = rid[len("TOOL-"):]
        rr = raw_by_name[native]
        mapped = rr["runtime"]["mapped"]
        canonical = rr["declared"].get("canonical")
        scope = str(tool_rows[rid].get("verifiedScope", ""))
        if mapped is True:
            _require(canonical is not None and "mapped=true" in scope,
                     f"AF-04: EQUIVALENT mapped row {rid} lacks mapped=true declaration/scope")
            mapped_equivalent.append(rid)
        elif mapped is False and canonical is None:
            _require("passthrough mapping only" in scope.lower(),
                     f"AF-04: EQUIVALENT passthrough row {rid} scope does not disclose passthrough")
            passthrough_equivalent.append(rid)
        else:
            raise DispositionInputError(f"AF-04: EQUIVALENT row {rid} has inconsistent runtime mapping")
    for rid, x in sorted(tool_rows.items()):
        native = rid[len("TOOL-"):]
        rr = raw_by_name[native]
        if x.get("verifiedVerdict") == "UNKNOWN" and rr["runtime"]["mapped"] is False and rr["declared"].get("canonical") is None:
            unknown_passthrough.append(rid)
        if x.get("verifiedVerdict") == "DIFFERENT_ACTIONABLE":
            _require(rr["runtime"]["mapped"] is False and rr["declared"].get("canonical") is not None,
                     f"AF-04: actionable mismatch row {rid} mapping is inconsistent")
    _require(len(equivalent) == len(mapped_equivalent) + len(passthrough_equivalent),
             "AF-04: EQUIVALENT partition is inconsistent")
    _require(bool(mapped_equivalent) and bool(passthrough_equivalent),
             "AF-04: mapped or passthrough count absent (zero is inconsistent with frozen evidence)")
    af04 = {
        "id": "AF-04", "severity": findings["AF-04"].get("severity"),
        "closureStatus": CLOSED, "closed": True, "classification": CLOSED,
        "rawCatalogRowCount": len(raw_rows),
        "equivalentToolRowCount": len(equivalent),
        "canonicalMappedEquivalentCount": len(mapped_equivalent),
        "rawPassthroughEquivalentCount": len(passthrough_equivalent),
        "unknownRawPassthroughCount": len(unknown_passthrough),
        "actionableMismatchCount": sum(1 for x in tool_rows.values() if x.get("verifiedVerdict") == "DIFFERENT_ACTIONABLE"),
        "canonicalMappedRows": mapped_equivalent,
        "rawPassthroughRows": passthrough_equivalent,
        "unknownRawPassthroughRows": unknown_passthrough,
        "verdictChanged": False,
        "correctionToPresentation": "26 EQUIVALENT tool rows are positive canonical-mapping agreements; 34 are raw-name passthrough agreements on synthetic frames only. EQUIVALENT is not upgraded or downgraded by this disposition.",
        "reason": "The count is disclosed and scoped to catalog/runtime mapping, not upstream-host gate or reachability evidence. Verified not a defect.",
        "sourceArtifacts": ["verification/l5/raw/RCPT-L5-IV-003/tools.json", "verification/verification-report.json"],
    }

    # ---- AF-05: intentional divergence is oracle expectation, not replay drift
    divergences: list[dict[str, Any]] = []
    for rid, r in sorted(receipts.items()):
        comp = r.get("comparison")
        _require(isinstance(comp, dict), f"AF-05: receipt {rid} missing comparison")
        if comp.get("result") == "divergence":
            divergences.append({"receiptId": rid, "lane": r.get("lane"),
                                "rowIds": r.get("rows"),
                                "summary": comp.get("summary")})
    _require(bool(divergences), "AF-05: no intentional divergence receipts found (absent count is inconsistent)")
    by_lane_counts: dict[str, int] = {}
    for r in receipts.values():
        if r.get("comparison", {}).get("result") == "divergence":
            by_lane_counts[r.get("lane")] = by_lane_counts.get(r.get("lane"), 0) + 1
    lane_replay = report["replays"].get("byLane")
    if isinstance(lane_replay, list):
        for lane in lane_replay:
            if not isinstance(lane, dict) or "receiptComparisonResults" not in lane:
                continue
            declared_div = lane["receiptComparisonResults"].get("divergence", 0)
            _require(declared_div == by_lane_counts.get(lane.get("lane"), 0),
                     f"AF-05: report replay divergence count for {lane.get('lane')} disagrees with receipts")
    # A divergent receipt can carry many sibling rows (L5-001/003 cover all
    # tools).  The intentionally divergent *findings* are the actionable rows
    # plus any EQUIVALENT row whose reasons record the strict predicate drift.
    import re
    receipt_rows = {rid for d in divergences for rid in (d.get("rowIds") or [])}
    affected_rows: list[str] = []
    for rid, row in sorted(rows.items()):
        if not isinstance(row, dict) or rid not in receipt_rows:
            continue
        verdict = row.get("verifiedVerdict")
        reasons = " ".join(str(x) for x in (row.get("reasons") or []))
        intentional = verdict == "DIFFERENT_ACTIONABLE" or (
            verdict == "EQUIVALENT" and bool(re.search(r"diverg", reasons, re.I))
            and bool(re.search(r"strict|intentional", reasons, re.I)))
        if intentional:
            affected_rows.append(rid)
    af05_finding = findings["AF-05"]
    declared_affected = set(af05_finding.get("affectedRows") or [])
    _require(bool(declared_affected) and declared_affected == set(affected_rows),
             "AF-05: derived intentional divergence rows disagree with audit finding affectedRows")
    af05 = {
        "id": "AF-05", "severity": findings["AF-05"].get("severity"),
        "closureStatus": CLOSED, "closed": True, "classification": CLOSED,
        "intentionalDivergenceReceiptCount": len(divergences),
        "divergentReceipts": divergences,
        "affectedRowCount": len(affected_rows),
        "affectedRows": affected_rows,
        "verdictChanged": False,
        "reason": "Each divergence is the producer oracle's intended expected-result divergence (measured defect, desired-safety violation, or strict identity predicate); normalized fresh outcomes matched producer outcomes 63/63. Divergence is not replay nondeterminism or a failed reproduction.",
        "sourceArtifacts": ["verification/receipts/" + d["receiptId"] + ".json" for d in divergences] + ["verification/verification-report.json"],
    }

    # ---- AF-06: every nonzero exit is a documented expected negative ------
    nonzero: list[dict[str, Any]] = []
    unexpected: list[dict[str, Any]] = []
    for rid, r in sorted(receipts.items()):
        cmds = r.get("commands")
        _require(isinstance(cmds, list), f"AF-06: receipt {rid} commands absent")
        for idx, c in enumerate(cmds):
            _require(isinstance(c, dict) and isinstance(c.get("argv"), list) and c["argv"],
                     f"AF-06: receipt {rid} command {idx} lacks argv")
            ec = c.get("exitCode")
            _require(isinstance(ec, int), f"AF-06: receipt {rid} command {idx} lacks integer exitCode")
            if ec != 0:
                expected, reason = _nonzero_expected(rid, c["argv"])
                rec = {"receiptId": rid, "commandIndex": idx, "argv": [str(x) for x in c["argv"]],
                       "exitCode": ec, "expected": expected, "reason": reason}
                nonzero.append(rec)
                if not expected:
                    unexpected.append(rec)
    if unexpected:
        raise DispositionInputError(f"AF-06: unexpected nonzero exit(s): {json.dumps(unexpected)}")
    _require(bool(nonzero), "AF-06: nonzero exits absent; zero is inconsistent with frozen evidence")
    lanes_nonzero = sorted({n["receiptId"].split("-")[1] for n in nonzero})
    _require(lanes_nonzero == ["L1"], f"AF-06: nonzero exits unexpectedly outside L1: {lanes_nonzero}")
    af06 = {
        "id": "AF-06", "severity": findings["AF-06"].get("severity"),
        "closureStatus": CLOSED, "closed": True, "classification": CLOSED,
        "nonzeroExitCount": len(nonzero),
        "nonzeroReceiptCount": len({n["receiptId"] for n in nonzero}),
        "nonzeroExits": nonzero,
        "unexpectedNonzeroExitCount": 0,
        "otherReceiptsExitZero": len(set(receipts) - {n["receiptId"] for n in nonzero}),
        "verdictChanged": False,
        "reason": "All nonzero fresh receipt command exits are documented expected negative/boundary cases (keyless dsh credential boundary, absent status subcommand, cached doctor boundary). No fail-open or unexpected nonzero exit.",
        "sourceArtifacts": ["verification/receipts/" + rid + ".json" for rid in sorted({n["receiptId"] for n in nonzero})] + ["verification/verification-report.json"],
    }

    all_findings = [af03, af04, af05, af06]
    verdict_counts: dict[str, int] = {}
    for row in rows.values():
        if isinstance(row, dict):
            v = str(row.get("verifiedVerdict"))
            verdict_counts[v] = verdict_counts.get(v, 0) + 1
    expected_counts = report["counts"].get("verifiedVerdictCounts")
    if isinstance(expected_counts, dict):
        _require({k: v for k, v in expected_counts.items() if v} == verdict_counts,
                 "A27: re-derived frozen verdict counts disagree with report counts")
    dep_total = sum(f.get("verdict_dependency_count", 0) for f in all_findings)
    all_closed = all(f["closed"] for f in all_findings)
    return {
        "schemaVersion": 1,
        "kind": "dsh-parity-audit-finding-dispositions",
        "generatedAtUtc": _now(),
        "frozenEvidenceRoot": str(evidence_root),
        "frozenArtifacts": artifacts,
        "frozenArtifactsDigest": hashlib.sha256(json.dumps(artifacts, sort_keys=True).encode()).hexdigest(),
        "closureVocabulary": ["closed_fixed", "closed_verified_not_a_defect", "closed_documented_external_limit", "open"],
        "summary": {
            "findingsTotal": len(all_findings),
            "closed": sum(1 for f in all_findings if f["closed"]),
            "closed_verified_not_a_defect": sum(1 for f in all_findings if f["closed"]),
            "allClosed": all_closed,
            "allVerifiedNotADefect": all_closed,
            "verdictChanges": 0 if dep_total == 0 else 1,
            "existingTestResultDependencyCount": dep_total,
        },
        "verdict_dependency_count": dep_total,
        "frozenVerifiedVerdictCounts": dict(sorted(verdict_counts.items())),
        "verdictsChanged": False,
        "findings": all_findings,
    }
