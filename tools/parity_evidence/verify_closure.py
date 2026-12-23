"""Read-only A31 closure verifier: report schema, final-code binding, frozen evidence.

The closure report is an assertion file authored by the team. This module does not
trust it: it validates every row/action/mapping against the plan register, checks
every cited artifact and receipt exists, recomputes the evidence audit, checks the
archived script objects, binds final receipts to a fresh dirty-tree fingerprint,
and independently rehashes the frozen forensic artifacts and every raw file they
declare. It never refreshes the manifest, rewrites receipts, or writes evidence.

CLOSURE REPORT JSON CONTRACT (strict; exact keys, unknown keys are rejected)
---------------------------------------------------------------------------
Top-level object has exactly these nine keys (JSON spelling is case-sensitive):

* closureReportSchemaVersion -- integer 1.
* kind -- literal "dsh-parity-remediation-closure-report".
* generatedAtUtc -- ISO-8601 UTC timestamp string ending in Z.
* evidenceAuditSha256 -- 64 lowercase hex chars, sha256 of the COMPLETE final
  evidence/audit.json bytes; a stale pin fails.
* closure_open_items -- strict integer 0 (booleans rejected).
* closure_rows_total -- strict integer 41, equal to len(closure_rows); this is
  the measured row count of plan section 8, not a caller-supplied estimate.
* closure_rows -- exactly 41 objects, one per unique plan register closureId.
  Required keys: closureId (exact plan ID); status (required value below);
  actionIds (non-empty list, exact set and count required for that row).
  Optional keys only: scope, closureEvidence (if present, non-empty strings).
  Allowed status strings and exact required counts/row expectations:
    "closed_fixed" (32 rows), "closed_verified_not_a_defect" (4 rows: AF-03,
    AF-04, AF-05, AF-06), "closed_documented_external_limit" (5 rows:
    EXT-F04, EXT-F05, EXT-F07, EXT-EVIDENCE, EXT-D08).
  Any other label (open/deferred/residual/follow-up/failed/skipped/etc.) is
  rejected; a permitted label on the wrong row is also rejected.
* actions -- exactly 31 objects with unique actionId A01..A31. Exact keys:
  actionId; status (must be literal "verified"); summary (non-empty string);
  evidenceRefs (non-empty list; every item is exactly one of
    {"kind":"receipt","id":KNOWN_ID} where KNOWN_ID is one of the 68 owned
    EV-L receipts, seven additive EV-BOUND/EV-AF receipts, or two runtime EV-RUNTIME
    receipts actually present in the final audited evidence root; or
    {"kind":"artifact","path":REPO_RELATIVE_PATH} naming an existing regular
    non-symlink file inside the worktree with canonical POSIX path);
  commands (non-empty list of observed accepted commands, each exact keys:
    argv (non-empty list of non-empty strings),
    cwd (existing directory inside worktree; absolute or relative to worktree),
    exitCode (strict integer 0; nonzero fails),
    summary (non-empty description of observed outcome)).
* frozenVerdictMappings -- exactly 15 objects, one per frozen
  DIFFERENT_ACTIONABLE row. Exact keys: rowId (the frozen row ID);
  closureRowId (exact primary closure row); relatedRowIds (exact list of
  boundary/governance disclosure rows, possibly empty). The verifier pins all
  15 row names and their expected primary/related rows; missing, duplicate or
  remapped rows fail.

Final-code binding and committed HEAD
--------------------------------------
Receipts capture a dirty source snapshot at a recorded baseline HEAD h0. Final
deliverables may then be committed, advancing HEAD to h1 without changing the
measured source bytes. The manifest, all 68 owned receipts, and both runtime
receipts must match the freshly computed final source fingerprint and per-file
digests. In addition, recorded h0 is accepted ONLY when it is the current HEAD
(headRelation "recorded") or a verified ancestor of current HEAD
("descendant_commit", proved by git merge-base --is-ancestor with both full
hashes resolving to real commits). Unrelated, diverged, malformed, or unknown
recorded commits fail ("unrelated_or_diverged", "invalid_recorded_head",
"unknown_recorded_head", or another rejecting relation). finalCode always
reports baselineHead, currentHead, headRelation, and headAccepted explicitly;
moving HEAD is never silently ignored, and ancestry alone cannot excuse stale
source content.

Host artifact binding
---------------------
The manifest and all 68 owned plus both runtime receipts also carry
baseline.hostArtifact, measured live by receipts.host_identity(): the resolved
dsh command/executable, reported version, CLI byte length/SHA-256, and (when the
CLI is shipped inside the Electron bundle) app.asar path/byte length/SHA-256.
verify_closure measures the installed host afresh and requires those recorded
artifacts to equal it. A matching version string with a different asar digest
is stale. receipts_final_host_matches_actual, host_binding_pass and hostBinding
report the live and recorded identities explicitly. The seven boundary additive
receipts are authored by another owner and are disclosed as not covered by this
core host-artifact field; their own evidence binds the host they measured.

Exit and output contract
------------------------
verify-closure emits one structured JSON object. pass/ok are true only when all
row, action, evidence reference, audit, archive, final-code and frozen checks
pass; closure_open_items must be 0. Process exit is 0 only for pass true, 1 for
a completed verification with failed checks, and 2 for malformed/unreadable
input. --out writes a copy of the result only; no evidence/frozen file is ever
written. Run with --help on verify-closure for a concise summary of this contract.
"""
from __future__ import annotations

from collections import Counter
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

from . import archive, receipts

SCHEMA_VERSION = 1
REPORT_KIND = "dsh-parity-remediation-closure-report"
RESULT_KIND = "dsh-parity-closure-verification"

CLOSED_FIXED = "closed_fixed"
CLOSED_NOT_DEFECT = "closed_verified_not_a_defect"
CLOSED_EXTERNAL = "closed_documented_external_limit"
ALLOWED_ROW_STATUSES = (CLOSED_FIXED, CLOSED_NOT_DEFECT, CLOSED_EXTERNAL)

# Exact plan section 8 register: closureId -> (required status, required action set).
EXPECTED_REGISTER = {
    "F-01": (CLOSED_FIXED, ("A05", "A08", "A10", "A29")),
    "F-02": (CLOSED_FIXED, ("A11", "A12", "A29")),
    "F-03": (CLOSED_FIXED, ("A06",)),
    "F-04": (CLOSED_FIXED, ("A13", "A28")),
    "EXT-F04": (CLOSED_EXTERNAL, ("A13", "A28")),
    "F-05": (CLOSED_FIXED, ("A01", "A02", "A03", "A04", "A11", "A14", "A29")),
    "EXT-F05": (CLOSED_EXTERNAL, ("A14", "A28")),
    "F-06": (CLOSED_FIXED, ("A08", "A09")),
    "F-07": (CLOSED_FIXED, ("A07", "A09", "A28")),
    "EXT-F07": (CLOSED_EXTERNAL, ("A07", "A28")),
    "F-08": (CLOSED_FIXED, ("A16", "A17", "A18")),
    "F-09": (CLOSED_FIXED, ("A19",)),
    "F-10": (CLOSED_FIXED, ("A21",)),
    "L10-ADJ-01": (CLOSED_FIXED, ("A20",)),
    "FCA-SCHEMA-01 / AF-02": (CLOSED_FIXED, ("A22",)),
    "AF-01": (CLOSED_FIXED, ("A15", "A24")),
    "AF-03": (CLOSED_NOT_DEFECT, ("A27",)),
    "AF-04": (CLOSED_NOT_DEFECT, ("A27",)),
    "AF-05": (CLOSED_NOT_DEFECT, ("A27",)),
    "AF-06": (CLOSED_NOT_DEFECT, ("A27",)),
    "VERIFY-B-L8-PROVENANCE-01": (CLOSED_FIXED, ("A23",)),
    "EXT-EVIDENCE": (CLOSED_EXTERNAL, ("A23", "A28")),
    "D1": (CLOSED_FIXED, ("A29",)),
    "D2": (CLOSED_FIXED, ("A29",)),
    "D3": (CLOSED_FIXED, ("A29",)),
    "D4": (CLOSED_FIXED, ("A29",)),
    "D5": (CLOSED_FIXED, ("A29",)),
    "D6": (CLOSED_FIXED, ("A29",)),
    "D7": (CLOSED_FIXED, ("A29",)),
    "D8": (CLOSED_FIXED, ("A29",)),
    "T-01": (CLOSED_FIXED, ("A30",)),
    "T-02": (CLOSED_FIXED, ("A30",)),
    "T-03": (CLOSED_FIXED, ("A30",)),
    "T-04": (CLOSED_FIXED, ("A30",)),
    "T-05": (CLOSED_FIXED, ("A30",)),
    "T-06": (CLOSED_FIXED, ("A30",)),
    "T-07": (CLOSED_FIXED, ("A30",)),
    "T-08": (CLOSED_FIXED, ("A30",)),
    "F1": (CLOSED_FIXED, ("A25",)),
    "F2": (CLOSED_FIXED, ("A26",)),
    "EXT-D08": (CLOSED_EXTERNAL, ("A28", "A29")),
}

# Frozen DIFFERENT_ACTIONABLE rows and the closure rows that own their disposition.
EXPECTED_VERDICT_MAPPINGS = {
    "EVT-tool.fail": ("F-01", ()),
    "GATE-merge_guard_pre": ("F-01", ("D2",)),
    "GATE-dispatch_gate": ("F-02", ()),
    "GATE-task_claim_gate": ("F-02", ()),
    "GATE-handoff_ordering_gate": ("F-02", ()),
    "GATE-stop_background_gate": ("F-04", ("EXT-F04",)),
    "GATE-acceptance_stall_launcher": ("F-05", ("EXT-F05",)),
    "HOOK-merge_guard_post": ("F-01", ()),
    "HOOK-pin_marker_writer": ("F-03", ()),
    "TOOL-ralph": ("F-06", ()),
    "TOOL-workflow": ("F-06", ()),
    "BYPASS-UNCATALOGED-ALIAS": ("F-07", ("EXT-F07",)),
    "STATE-PROJECT-MEMORY": ("F-08", ()),
    "NFR-01-state-permissions": ("F-10", ()),
    "NFR-02-path-symlink-boundaries": ("F-09", ()),
}

ACTION_IDS = tuple("A%02d" % n for n in range(1, 32))
REPORT_KEYS = (
    "closureReportSchemaVersion", "kind", "generatedAtUtc", "evidenceAuditSha256",
    "closure_open_items", "closure_rows_total", "closure_rows", "actions",
    "frozenVerdictMappings",
)
ROW_REQUIRED = {"closureId", "status", "actionIds"}
ROW_OPTIONAL = {"scope", "closureEvidence"}
ACTION_KEYS = {"actionId", "status", "summary", "evidenceRefs", "commands"}
COMMAND_KEYS = {"argv", "cwd", "exitCode", "summary"}
MAPPING_KEYS = {"rowId", "closureRowId", "relatedRowIds"}

# The only additive receipts permitted alongside evidence-core's 68 owned receipts.
BOUNDARY_ADDITIVE_IDS = (
    "EV-AF01-ORIGINAL", "EV-AF01-RETRY", "EV-BOUND-D08", "EV-BOUND-EVIDENCE",
    "EV-BOUND-F04", "EV-BOUND-F05", "EV-BOUND-F07",
)
RUNTIME_RECEIPT_IDS = ("EV-RUNTIME-D7-CALLS", "EV-RUNTIME-F01-ARMS")
RUNTIME_ROOT = "runtime-witnesses"

FROZEN_EVIDENCE_NAMESPACE = "docs/review/dsh-behavioral-parity-2026-12-16"
FROZEN_VERIFICATION_PREFIX = FROZEN_EVIDENCE_NAMESPACE + "/verification"
# Independently confirmed by fresh hashing of the read-only analysis worktree.
FROZEN_PINS = {
    FROZEN_EVIDENCE_NAMESPACE + ".md": {
        "bytes": 1007763, "sha256": "47197b71130cf7f1ff3e64db7dd66afdbcbf60c6bc028b2566aa7630f400e8d7"},
    FROZEN_EVIDENCE_NAMESPACE + ".json": {
        "bytes": 2433717, "sha256": "9f225323efa7fda8860a8c994d3d8fa3c8c8ae4d97e1bbaddf1977e3434bc878"},
    FROZEN_VERIFICATION_PREFIX + "/verification-report.json": {
        "bytes": 545575, "sha256": "aea0ba1e72ad3dc96113b6ba75c0c0c6a82e91f023516cd40bc223656e9c5a9e"},
}
HEX64 = re.compile(r"^[0-9a-f]{64}$")

# Concise contract shown by CLI --help. The module docstring is the full reference.
REPORT_HELP = """closure report JSON (strict exact keys; see verify_closure.py docstring):
  report = {
    "closureReportSchemaVersion": 1,
    "kind": "dsh-parity-remediation-closure-report",
    "generatedAtUtc": "ISO-8601 UTC ending Z",
    "evidenceAuditSha256": "<sha256 of complete E/audit.json bytes>",
    "closure_open_items": 0,
    "closure_rows_total": 41,
    "closure_rows": [{"closureId": "F-01", "status": "closed_fixed",
                      "actionIds": ["A05", "A08", "A10", "A29"],
                      "scope": "optional", "closureEvidence": "optional"}, ...],
    "actions": [{"actionId": "A01", "status": "verified", "summary": "...",
                 "evidenceRefs": [{"kind": "receipt", "id": "EV-..."},
                                  {"kind": "artifact", "path": "repo/relative/path"}],
                 "commands": [{"argv": ["python3", "..."], "cwd": ".",
                               "exitCode": 0, "summary": "observed outcome"}]}, ...],
    "frozenVerdictMappings": [{"rowId": "EVT-tool.fail", "closureRowId": "F-01",
                               "relatedRowIds": []}, ...]
  }

  closure_rows: exactly 41 unique plan section 8 rows (32 closed_fixed,
    4 closed_verified_not_a_defect, 5 closed_documented_external_limit);
    status must be one of those three exact values and match its row.
  actions: exactly 31 unique A01..A31, each status verified, evidenceRefs
    non-empty with existing receipt IDs or existing regular worktree files,
    commands non-empty with exitCode 0 and existing cwd inside worktree.
  frozenVerdictMappings: exactly the 15 frozen DIFFERENT_ACTIONABLE row mappings.
  Final-code HEAD: manifest/receipt baselines record h0. h0 passes only when it
    equals current HEAD (finalCode.headRelation="recorded") or is a verified
    ancestor of current HEAD ("descendant_commit", git merge-base --is-ancestor,
    both real commits). Fresh source fingerprint/per-file digests must still
    equal the recorded values for manifest, 68 owned and two runtime receipts.
    Unrelated/diverged/unknown h0 or stale source content fails. finalCode
    exposes baselineHead, currentHead, headRelation and headAccepted.
  Installed-host binding: manifest, all 68 owned and two runtime receipts carry
    baseline.hostArtifact (resolved executable, reported version, CLI hash,
    app.asar path/hash/bytes when bundled). The verifier measures the live host
    afresh and requires exact equality; same version with a different asar hash
    is stale. receipts_final_host_matches_actual and hostBinding disclose it.
    Boundary additive receipts do not carry this core field and are disclosed.
  Unknown/missing keys, stale audit/evidence/source hashes or frozen mutations fail.
  Exit 0 only when pass:true; 1 when verification fails; 2 on malformed input.
  Read-only on evidence/frozen; optional --out writes only the result JSON.
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _nonempty_str(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _err(code: str, path: str, detail=None, **extra) -> dict:
    value = {"code": code, "path": path}
    if detail is not None:
        value["detail"] = detail
    value.update(extra)
    return value


def _safe_parts(value) -> tuple[str, ...] | None:
    """Canonical repo-relative POSIX path only: no absolute, dot, dotdot, backslash."""
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value or value.startswith("/"):
        return None
    parts = tuple(value.split("/"))
    if any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def _artifact_problem(value, worktree: Path) -> tuple[bool, str | None]:
    parts = _safe_parts(value)
    if parts is None:
        return False, "artifact path must be canonical repo-relative POSIX without dot segments"
    candidate = worktree.joinpath(*parts)
    try:
        if candidate.is_symlink():
            return False, "artifact must be a regular file, not a symlink"
        if not candidate.is_file():
            return False, "artifact does not exist as a regular file"
        candidate.resolve().relative_to(worktree)
    except (OSError, ValueError) as exc:
        return False, "artifact is missing or resolves outside worktree: %s" % exc
    return True, None


def _cwd_problem(value, worktree: Path) -> tuple[bool, str | None]:
    if not _nonempty_str(value) or "\x00" in value:
        return False, "command cwd must be a non-empty existing directory inside worktree"
    try:
        raw = Path(value)
        candidate = raw if raw.is_absolute() else worktree / raw
        if not candidate.exists() or not candidate.is_dir():
            return False, "command cwd does not exist or is not a directory"
        candidate.resolve().relative_to(worktree)
    except (OSError, ValueError) as exc:
        return False, "command cwd is outside worktree or unresolvable: %s" % exc
    return True, None


def _validate_report(report, actual_audit_sha: str | None, worktree: Path, known_receipt_ids: set[str]):
    """Strictly validate the nine-key report. Returns (errors, action_checks, summary)."""
    errors: list[dict] = []

    def add(code: str, path: str, detail=None, **extra):
        entry = _err(code, path, detail, **extra)
        errors.append(entry)
        return entry

    checks_by_id = {aid: {"actionId": aid, "pass": False, "status": None,
                          "evidenceRefCount": 0, "commandCount": 0, "errors": []}
                    for aid in ACTION_IDS}
    summary = {"closure_status_counts": {}, "closure_rows_passed": 0,
               "closure_rows_checked": 0, "actions_checked": 0, "action_checks_passed": False}
    if not isinstance(report, dict):
        add("report_not_object", "$", "closure report must be a JSON object")
        return errors, [checks_by_id[a] for a in ACTION_IDS], summary

    actual_keys = set(report)
    expected_keys = set(REPORT_KEYS)
    missing = sorted(expected_keys - actual_keys)
    extra = sorted(actual_keys - expected_keys)
    if missing:
        add("report_missing_keys", "$", "missing required top-level keys", missingKeys=missing)
    if extra:
        add("report_unknown_keys", "$", "unknown top-level keys are forbidden", unknownKeys=extra)

    version = report.get("closureReportSchemaVersion")
    if not (_is_int(version) and version == SCHEMA_VERSION):
        add("report_schema_version", "$.closureReportSchemaVersion", "must be integer 1", actual=version)
    if report.get("kind") != REPORT_KIND:
        add("report_kind", "$.kind", "must equal " + REPORT_KIND, actual=report.get("kind"))
    generated = report.get("generatedAtUtc")
    if not isinstance(generated, str) or not generated.endswith("Z") or not receipts._iso(generated):
        add("report_generated_at", "$.generatedAtUtc", "must be an ISO-8601 UTC timestamp ending Z")

    audit_pin = report.get("evidenceAuditSha256")
    if not isinstance(audit_pin, str) or not HEX64.fullmatch(audit_pin):
        add("report_evidence_audit_sha256_invalid", "$.evidenceAuditSha256", "must be 64 lowercase hex characters")
    elif actual_audit_sha is not None and audit_pin != actual_audit_sha:
        add("report_evidence_audit_hash_mismatch", "$.evidenceAuditSha256",
            "evidenceAuditSha256 does not equal the actual complete audit.json bytes", expected=audit_pin, actual=actual_audit_sha)

    open_items = report.get("closure_open_items")
    if not _is_int(open_items) or open_items != 0:
        add("report_closure_open_items", "$.closure_open_items", "closure_open_items must be integer zero", actual=open_items)

    rows_total = report.get("closure_rows_total")
    if not (_is_int(rows_total) and rows_total == len(EXPECTED_REGISTER)):
        add("report_closure_rows_total", "$.closure_rows_total", "must be integer 41", actual=rows_total)

    # ---- exact 41-row register ----
    rows = report.get("closure_rows")
    if not isinstance(rows, list):
        add("report_closure_rows_type", "$.closure_rows", "must be a list of 41 rows")
        rows = []
    else:
        if len(rows) != len(EXPECTED_REGISTER):
            add("report_closure_rows_length", "$.closure_rows", "must contain exactly 41 rows", actual=len(rows))
        if _is_int(rows_total) and rows_total != len(rows):
            add("report_closure_rows_total_mismatch", "$.closure_rows_total", "declared total differs from rows length", declared=rows_total, actual=len(rows))
    seen_rows: set[str] = set()
    row_passed = 0
    status_counts: Counter = Counter()
    for index, row in enumerate(rows):
        p = "$.closure_rows[%d]" % index
        if not isinstance(row, dict):
            add("closure_row_not_object", p, "row must be object")
            continue
        cid = row.get("closureId")
        if not _nonempty_str(cid) or cid not in EXPECTED_REGISTER:
            add("closure_row_unknown_id", p + ".closureId", "closureId is absent or outside the plan register", closureId=cid)
            continue
        if cid in seen_rows:
            add("closure_row_duplicate_id", p + ".closureId", "duplicate closureId", closureId=cid)
            continue
        seen_rows.add(cid)
        before = len(errors)
        keys = set(row)
        row_missing = sorted(ROW_REQUIRED - keys)
        row_extra = sorted(keys - ROW_REQUIRED - ROW_OPTIONAL)
        if row_missing:
            add("closure_row_missing_keys", p, "row lacks required keys", closureId=cid, missingKeys=row_missing)
        if row_extra:
            add("closure_row_unknown_keys", p, "row contains unknown keys", closureId=cid, unknownKeys=row_extra)
        for optional in sorted(ROW_OPTIONAL):
            if optional in row and not _nonempty_str(row.get(optional)):
                add("closure_row_optional_text", p + "." + optional, "optional field must be a non-empty string when present", closureId=cid)
        expected_status, expected_actions = EXPECTED_REGISTER[cid]
        status = row.get("status")
        if not isinstance(status, str) or status not in ALLOWED_ROW_STATUSES:
            add("closure_row_invalid_status", p + ".status", "status is not one of the three allowed closure values", closureId=cid, actual=status, allowed=list(ALLOWED_ROW_STATUSES))
        elif status != expected_status:
            add("closure_row_status_mismatch", p + ".status", "status differs from the plan register for this closureId", closureId=cid, expected=expected_status, actual=status)
        action_ids = row.get("actionIds")
        if not isinstance(action_ids, list) or not action_ids or not all(_nonempty_str(x) for x in action_ids):
            add("closure_row_action_ids_invalid", p + ".actionIds", "actionIds must be a non-empty list of action IDs", closureId=cid)
        elif sorted(action_ids) != sorted(expected_actions) or len(action_ids) != len(expected_actions):
            add("closure_row_actions_mismatch", p + ".actionIds", "actionIds must be exactly the plan set for this closureId", closureId=cid, expected=list(expected_actions), actual=action_ids)
        if len(errors) == before:
            row_passed += 1
            status_counts[status] += 1
    for cid in EXPECTED_REGISTER:
        if cid not in seen_rows:
            add("closure_row_missing", "$.closure_rows", "required closure row absent", closureId=cid)
    summary["closure_rows_checked"] = len(rows)
    summary["closure_rows_passed"] = row_passed
    summary["closure_status_counts"] = dict(sorted(status_counts.items()))

    # ---- exactly A01..A31, each verified with concrete refs and observed commands ----
    actions_start = len(errors)
    actions = report.get("actions")
    if not isinstance(actions, list):
        add("report_actions_type", "$.actions", "must be a list of 31 actions")
        actions = []
    else:
        if len(actions) != len(ACTION_IDS):
            add("report_actions_length", "$.actions", "must contain exactly 31 actions", actual=len(actions))
    seen_actions: set[str] = set()
    for index, action in enumerate(actions):
        p = "$.actions[%d]" % index
        if not isinstance(action, dict):
            add("action_not_object", p, "action must be object")
            continue
        aid = action.get("actionId")
        if not _nonempty_str(aid):
            add("action_id_missing", p + ".actionId", "actionId must be a non-empty string")
            continue
        if aid not in checks_by_id:
            add("action_unknown_id", p + ".actionId", "actionId outside A01..A31", actionId=aid)
            continue
        check = checks_by_id[aid]
        before = len(errors)
        if aid in seen_actions:
            add("action_duplicate_id", p + ".actionId", "duplicate actionId", actionId=aid)
            check["errors"].extend(errors[before:])
            continue
        seen_actions.add(aid)
        check["status"] = action.get("status")
        keys = set(action)
        missing_a = sorted(ACTION_KEYS - keys)
        extra_a = sorted(keys - ACTION_KEYS)
        if missing_a:
            add("action_missing_keys", p, "action lacks required keys", actionId=aid, missingKeys=missing_a)
        if extra_a:
            add("action_unknown_keys", p, "action contains unknown keys", actionId=aid, unknownKeys=extra_a)
        if action.get("status") != "verified":
            add("action_status_not_verified", p + ".status", "action status must be exactly verified", actionId=aid, actual=action.get("status"))
        if not _nonempty_str(action.get("summary")):
            add("action_summary", p + ".summary", "action summary must be non-empty text", actionId=aid)
        refs = action.get("evidenceRefs")
        if not isinstance(refs, list) or not refs:
            add("action_evidence_refs_missing", p + ".evidenceRefs", "each action needs at least one concrete evidence reference", actionId=aid)
            refs = []
        check["evidenceRefCount"] = len(refs)
        for j, ref in enumerate(refs):
            rp = p + ".evidenceRefs[%d]" % j
            if not isinstance(ref, dict):
                add("action_evidence_ref_not_object", rp, "evidence reference must be an object", actionId=aid)
                continue
            kind = ref.get("kind")
            if kind == "receipt":
                if set(ref) != {"kind", "id"}:
                    add("action_evidence_ref_keys", rp, "receipt reference requires exact keys kind,id", actionId=aid)
                rid = ref.get("id")
                if not _nonempty_str(rid) or rid not in known_receipt_ids:
                    add("action_evidence_receipt_unknown", rp + ".id", "receipt reference is not a final owned/additive/runtime receipt ID", actionId=aid, receiptId=rid)
            elif kind == "artifact":
                if set(ref) != {"kind", "path"}:
                    add("action_evidence_ref_keys", rp, "artifact reference requires exact keys kind,path", actionId=aid)
                ok, problem = _artifact_problem(ref.get("path"), worktree)
                if not ok:
                    add("action_evidence_artifact_missing", rp + ".path", problem, actionId=aid, artifact=ref.get("path"))
            else:
                add("action_evidence_ref_kind", rp + ".kind", "evidence reference kind must be receipt or artifact", actionId=aid, actual=kind)
        commands = action.get("commands")
        if not isinstance(commands, list) or not commands:
            add("action_commands_missing", p + ".commands", "each action needs at least one non-empty observed command list", actionId=aid)
            commands = []
        check["commandCount"] = len(commands)
        for j, command in enumerate(commands):
            cp = p + ".commands[%d]" % j
            if not isinstance(command, dict):
                add("action_command_not_object", cp, "command must be an object", actionId=aid)
                continue
            ck = set(command)
            missing_c = sorted(COMMAND_KEYS - ck)
            extra_c = sorted(ck - COMMAND_KEYS)
            if missing_c:
                add("action_command_missing_keys", cp, "command lacks required keys", actionId=aid, missingKeys=missing_c)
            if extra_c:
                add("action_command_unknown_keys", cp, "command contains unknown keys", actionId=aid, unknownKeys=extra_c)
            argv = command.get("argv")
            if not isinstance(argv, list) or not argv or not all(_nonempty_str(x) for x in argv):
                add("action_command_argv", cp + ".argv", "argv must be a non-empty list of non-empty strings", actionId=aid)
            ok, problem = _cwd_problem(command.get("cwd"), worktree)
            if not ok:
                add("action_command_cwd", cp + ".cwd", problem, actionId=aid, cwd=command.get("cwd"))
            exit_code = command.get("exitCode")
            if not _is_int(exit_code):
                add("action_command_exit_type", cp + ".exitCode", "exitCode must be integer zero", actionId=aid, actual=exit_code)
            elif exit_code != 0:
                add("action_command_exit_nonzero", cp + ".exitCode", "observed command must have exitCode zero", actionId=aid, actual=exit_code)
            if not _nonempty_str(command.get("summary")):
                add("action_command_summary", cp + ".summary", "command summary must describe the observed outcome", actionId=aid)
        check["errors"].extend(errors[before:])
        check["pass"] = len(errors) == before
    for aid in ACTION_IDS:
        if aid not in seen_actions:
            entry = add("action_missing", "$.actions", "required action absent", actionId=aid)
            checks_by_id[aid]["errors"].append(entry)
    action_checks = [checks_by_id[a] for a in ACTION_IDS]
    summary["actions_checked"] = len(seen_actions)
    summary["action_checks_passed"] = all(c["pass"] for c in action_checks) and len(errors) == actions_start

    # ---- exact 15 frozen DIFFERENT_ACTIONABLE verdict mappings ----
    mappings = report.get("frozenVerdictMappings")
    if not isinstance(mappings, list):
        add("report_frozen_mappings_type", "$.frozenVerdictMappings", "must be a list of 15 mappings")
        mappings = []
    else:
        if len(mappings) != len(EXPECTED_VERDICT_MAPPINGS):
            add("report_frozen_mappings_length", "$.frozenVerdictMappings", "must contain exactly 15 frozen verdict mappings", actual=len(mappings))
    seen_mapping_rows: set[str] = set()
    for index, mapping in enumerate(mappings):
        p = "$.frozenVerdictMappings[%d]" % index
        if not isinstance(mapping, dict):
            add("frozen_mapping_not_object", p, "mapping must be object")
            continue
        row_id = mapping.get("rowId")
        if not _nonempty_str(row_id) or row_id not in EXPECTED_VERDICT_MAPPINGS:
            add("frozen_mapping_unknown_row", p + ".rowId", "rowId is not one of the 15 frozen DIFFERENT_ACTIONABLE rows", rowId=row_id)
            continue
        if row_id in seen_mapping_rows:
            add("frozen_mapping_duplicate_row", p + ".rowId", "duplicate frozen row mapping", rowId=row_id)
            continue
        seen_mapping_rows.add(row_id)
        keys = set(mapping)
        if keys != MAPPING_KEYS:
            add("frozen_mapping_keys", p, "mapping requires exact keys rowId,closureRowId,relatedRowIds", rowId=row_id, missingKeys=sorted(MAPPING_KEYS - keys), unknownKeys=sorted(keys - MAPPING_KEYS))
        expected_primary, expected_related = EXPECTED_VERDICT_MAPPINGS[row_id]
        if mapping.get("closureRowId") != expected_primary:
            add("frozen_mapping_closure_row", p + ".closureRowId", "primary closureRowId differs from frozen disposition register", rowId=row_id, expected=expected_primary, actual=mapping.get("closureRowId"))
        related = mapping.get("relatedRowIds")
        if not isinstance(related, list) or not all(_nonempty_str(x) for x in related) or sorted(related) != sorted(expected_related) or len(related) != len(expected_related):
            add("frozen_mapping_related_rows", p + ".relatedRowIds", "relatedRowIds must equal the exact related closure row list", rowId=row_id, expected=list(expected_related), actual=related)
    for row_id in EXPECTED_VERDICT_MAPPINGS:
        if row_id not in seen_mapping_rows:
            add("frozen_mapping_missing_row", "$.frozenVerdictMappings", "frozen verdict row mapping absent", rowId=row_id)
    return errors, action_checks, summary


def _git_text(worktree: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(worktree)] + list(args), text=True, capture_output=True, check=True)
        return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


HEX_COMMIT = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


def _resolve_commit(worktree: Path, revision: str) -> str | None:
    """Resolve a revision to a full real commit object ID, or return None."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "--verify", "--quiet", revision + "^{commit}"],
            text=True, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    resolved = proc.stdout.strip()
    if proc.returncode != 0 or not HEX_COMMIT.fullmatch(resolved):
        return None
    return resolved


def _assess_recorded_head(worktree: Path, recorded_head) -> dict:
    """Classify recorded baseline HEAD versus current HEAD without hiding a move.

    Returns baselineHead, currentHead, headRelation and headAccepted. Only an
    exact current full commit ("recorded") or a real commit proved by
    git merge-base --is-ancestor of current HEAD ("descendant_commit") is
    accepted. This is an ancestry gate only: callers must still require exact
    fresh source fingerprint/content equality.
    """
    current = _resolve_commit(worktree, "HEAD")
    assessment = {
        "baselineHead": recorded_head if isinstance(recorded_head, str) else None,
        "currentHead": current,
        "headRelation": "unresolvable",
        "headAccepted": False,
    }
    if current is None:
        assessment["headRelation"] = "invalid_current_head"
        return assessment
    if not isinstance(recorded_head, str) or not HEX_COMMIT.fullmatch(recorded_head):
        assessment["headRelation"] = "invalid_recorded_head"
        return assessment
    if recorded_head == current:
        assessment["headRelation"] = "recorded"
        assessment["headAccepted"] = True
        return assessment
    resolved = _resolve_commit(worktree, recorded_head)
    if resolved is None or resolved != recorded_head:
        assessment["headRelation"] = "unknown_recorded_head"
        return assessment
    try:
        proc = subprocess.run(
            ["git", "-C", str(worktree), "merge-base", "--is-ancestor", recorded_head, current],
            text=True, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        assessment["headRelation"] = "ancestry_unverifiable"
        return assessment
    if proc.returncode == 0:
        assessment["headRelation"] = "descendant_commit"
        assessment["headAccepted"] = True
    elif proc.returncode == 1:
        assessment["headRelation"] = "unrelated_or_diverged"
    else:
        assessment["headRelation"] = "ancestry_unverifiable"
    return assessment


def _verify_frozen(frozen_root: Path):
    """Rehash pinned frozen artifacts and every raw artifact the report declares."""
    result = {"frozenRoot": str(frozen_root), "pinnedArtifacts": [], "rawArtifactsDeclared": 0,
              "rawArtifactsVerified": 0, "rawBytesDeclared": 0, "rawBytesVerified": 0,
              "receiptFilesDeclared": 0, "receiptFilesVerified": 0, "byLane": {},
              "mismatches": []}
    mismatches: list[dict] = result["mismatches"]

    def mismatch(kind: str, path: str, **extra):
        entry = {"kind": kind, "path": path}
        entry.update(extra)
        mismatches.append(entry)

    report_obj = None
    for rel, pin in FROZEN_PINS.items():
        path = frozen_root / rel
        check = {"path": rel, "expectedBytes": pin["bytes"], "expectedSha256": pin["sha256"],
                 "actualBytes": None, "actualSha256": None, "ok": False}
        try:
            raw = path.read_bytes()
            check["actualBytes"], check["actualSha256"] = len(raw), _sha(raw)
            check["ok"] = check["actualBytes"] == pin["bytes"] and check["actualSha256"] == pin["sha256"]
        except OSError as exc:
            check["error"] = str(exc)
        result["pinnedArtifacts"].append(check)
        if not check["ok"]:
            mismatch("pinned_frozen_artifact", rel, expectedBytes=pin["bytes"], expectedSha256=pin["sha256"],
                     actualBytes=check["actualBytes"], actualSha256=check["actualSha256"])
        if rel == FROZEN_VERIFICATION_PREFIX + "/verification-report.json" and check["actualBytes"] is not None:
            try:
                parsed = json.loads(raw.decode("utf-8"))
                report_obj = parsed if isinstance(parsed, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                report_obj = None
    if report_obj is None:
        if not any(m.get("kind") == "pinned_frozen_artifact" and m.get("path") == FROZEN_VERIFICATION_PREFIX + "/verification-report.json" for m in mismatches):
            mismatch("frozen_report_unparseable", FROZEN_VERIFICATION_PREFIX + "/verification-report.json")
        return result

    verification = frozen_root / FROZEN_VERIFICATION_PREFIX
    # Report receipt paths (for example verification/receipts/IVR-*.json) are
    # relative to the frozen review evidence root, not the analysis worktree.
    frozen_evidence_root = frozen_root / FROZEN_EVIDENCE_NAMESPACE
    declared_receipts = report_obj.get("receipts")
    if not isinstance(declared_receipts, dict) or not declared_receipts:
        mismatch("frozen_report_structure", FROZEN_VERIFICATION_PREFIX + "/verification-report.json", detail="receipts mapping missing/empty")
        return result
    result["receiptFilesDeclared"] = len(declared_receipts)
    lanes: dict[str, dict] = {}
    for rid, meta in sorted(declared_receipts.items()):
        if not isinstance(meta, dict):
            mismatch("frozen_receipt_structure", str(rid), detail="receipt manifest entry not object")
            continue
        lane = meta.get("lane")
        lane_stats = lanes.setdefault(str(lane), {"receiptIds": [], "rawCount": 0, "rawBytes": 0})
        lane_stats["receiptIds"].append(rid)
        rel = meta.get("path")
        parts = _safe_parts(rel)
        receipt_ok = False
        if parts is None:
            mismatch("frozen_receipt_path_invalid", str(rid), declaredPath=rel)
        else:
            receipt_path = frozen_evidence_root.joinpath(*parts)
            try:
                raw_receipt = receipt_path.read_bytes()
                actual_sha, actual_bytes = _sha(raw_receipt), len(raw_receipt)
                if actual_sha == meta.get("sha256") and actual_bytes == meta.get("bytes"):
                    receipt_ok = True
                    result["receiptFilesVerified"] += 1
                else:
                    mismatch("frozen_receipt_file_mismatch", rel, receiptId=rid, expectedSha256=meta.get("sha256"),
                             expectedBytes=meta.get("bytes"), actualSha256=actual_sha, actualBytes=actual_bytes)
            except OSError as exc:
                mismatch("frozen_receipt_file_missing", str(rel), receiptId=rid, detail=str(exc))
        raw_hashes = meta.get("rawArtifactHashes")
        if not isinstance(raw_hashes, dict):
            mismatch("frozen_receipt_raw_manifest", str(rid), detail="rawArtifactHashes mapping absent")
            continue
        local_count = len(raw_hashes)
        local_bytes = 0
        structure_ok = True
        for raw_rel, spec in sorted(raw_hashes.items()):
            result["rawArtifactsDeclared"] += 1
            lane_stats["rawCount"] += 1
            if not isinstance(spec, dict) or not _is_int(spec.get("bytes")) or spec.get("bytes") < 0 or not isinstance(spec.get("sha256"), str) or not HEX64.fullmatch(spec["sha256"]):
                structure_ok = False
                mismatch("frozen_raw_declaration_invalid", str(raw_rel), receiptId=rid)
                continue
            declared_bytes, declared_sha = spec["bytes"], spec["sha256"]
            local_bytes += declared_bytes
            result["rawBytesDeclared"] += declared_bytes
            lane_stats["rawBytes"] += declared_bytes
            raw_parts = _safe_parts(raw_rel)
            if raw_parts is None:
                mismatch("frozen_raw_path_invalid", str(raw_rel), receiptId=rid)
                continue
            raw_path = verification.joinpath(*raw_parts)
            try:
                raw_path.resolve().relative_to(verification.resolve())
            except (OSError, ValueError):
                mismatch("frozen_raw_path_escape", str(raw_rel), receiptId=rid)
                continue
            try:
                actual_raw = raw_path.read_bytes()
            except OSError as exc:
                mismatch("frozen_raw_artifact_missing", str(raw_rel), receiptId=rid, detail=str(exc))
                continue
            actual_sha, actual_bytes = _sha(actual_raw), len(actual_raw)
            if actual_sha == declared_sha and actual_bytes == declared_bytes:
                result["rawArtifactsVerified"] += 1
                result["rawBytesVerified"] += actual_bytes
            else:
                mismatch("frozen_raw_artifact_mismatch", str(raw_rel), receiptId=rid, expectedSha256=declared_sha,
                         expectedBytes=declared_bytes, actualSha256=actual_sha, actualBytes=actual_bytes)
        if not structure_ok:
            continue
        # The per-receipt report claims must agree with the manifest actually declared.
        if meta.get("rawArtifactCount") != local_count or meta.get("rawBytes") != local_bytes or meta.get("rawArtifactsVerified") is not True:
            mismatch("frozen_receipt_metadata_inconsistent", str(rid), declaredArtifactCount=meta.get("rawArtifactCount"),
                     derivedArtifactCount=local_count, declaredRawBytes=meta.get("rawBytes"), derivedRawBytes=local_bytes,
                     declaredVerified=meta.get("rawArtifactsVerified"))

    result["byLane"] = {lane: {"receiptIds": sorted(stats["receiptIds"]), "rawArtifacts": stats["rawCount"],
                                "rawBytes": stats["rawBytes"]} for lane, stats in sorted(lanes.items())}
    integrity = report_obj.get("integrity") if isinstance(report_obj.get("integrity"), dict) else {}
    replays = report_obj.get("replays") if isinstance(report_obj.get("replays"), dict) else {}
    derived_receipt_count = len(declared_receipts)
    derived_raw_count = result["rawArtifactsDeclared"]
    derived_raw_bytes = result["rawBytesDeclared"]

    def claim_matches(value, expected, name: str):
        if value != expected:
            mismatch("frozen_report_aggregate_inconsistent", name, declared=value, derived=expected)

    claim_matches(integrity.get("independentReceipts"), derived_receipt_count, "integrity.independentReceipts")
    claim_matches(integrity.get("independentRawArtifactsListed"), derived_raw_count, "integrity.independentRawArtifactsListed")
    claim_matches(integrity.get("independentRawArtifactsExistBytesSha256Pass"), derived_raw_count, "integrity.independentRawArtifactsExistBytesSha256Pass")
    claim_matches(integrity.get("independentRawArtifactsFailed"), 0, "integrity.independentRawArtifactsFailed")
    claim_matches(integrity.get("independentRawBytesTotal"), derived_raw_bytes, "integrity.independentRawBytesTotal")
    claim_matches(replays.get("independentReplayReceipts"), derived_receipt_count, "replays.independentReplayReceipts")
    claim_matches(replays.get("independentRawArtifactsHashVerified"), derived_raw_count, "replays.independentRawArtifactsHashVerified")
    claim_matches(replays.get("independentRawBytesVerified"), derived_raw_bytes, "replays.independentRawBytesVerified")
    by_lane = replays.get("byLane")
    if not isinstance(by_lane, list):
        mismatch("frozen_report_aggregate_inconsistent", "replays.byLane", declared=None, derived=sorted(lanes))
    else:
        seen_lanes: set[str] = set()
        sum_artifacts = 0
        sum_bytes = 0
        for lane_row in by_lane:
            if not isinstance(lane_row, dict) or lane_row.get("lane") not in lanes:
                mismatch("frozen_report_aggregate_inconsistent", "replays.byLane", detail="unknown or malformed lane", lane=lane_row.get("lane") if isinstance(lane_row, dict) else None)
                continue
            lane_id = lane_row["lane"]
            if lane_id in seen_lanes:
                mismatch("frozen_report_aggregate_inconsistent", "replays.byLane", detail="duplicate lane", lane=lane_id)
                continue
            seen_lanes.add(lane_id)
            expected_lane = lanes[lane_id]
            if sorted(lane_row.get("ivrReceiptIds") or []) != sorted(expected_lane["receiptIds"]) or lane_row.get("freshReceiptCount") != len(expected_lane["receiptIds"]):
                mismatch("frozen_report_aggregate_inconsistent", "replays.byLane[%s].receipts" % lane_id, declared=lane_row.get("freshReceiptCount"), derived=len(expected_lane["receiptIds"]))
            if lane_row.get("rawArtifactsVerified") != expected_lane["rawCount"]:
                mismatch("frozen_report_aggregate_inconsistent", "replays.byLane[%s].rawArtifactsVerified" % lane_id, declared=lane_row.get("rawArtifactsVerified"), derived=expected_lane["rawCount"])
            if lane_row.get("rawBytesVerified") != expected_lane["rawBytes"]:
                mismatch("frozen_report_aggregate_inconsistent", "replays.byLane[%s].rawBytesVerified" % lane_id, declared=lane_row.get("rawBytesVerified"), derived=expected_lane["rawBytes"])
            if _is_int(lane_row.get("rawArtifactsVerified")):
                sum_artifacts += lane_row["rawArtifactsVerified"]
            if _is_int(lane_row.get("rawBytesVerified")):
                sum_bytes += lane_row["rawBytesVerified"]
        for lane_id in sorted(set(lanes) - seen_lanes):
            mismatch("frozen_report_aggregate_inconsistent", "replays.byLane", detail="lane declaration missing", lane=lane_id)
        claim_matches(sum_artifacts, derived_raw_count, "replays.byLane.rawArtifactsVerified(sum)")
        claim_matches(sum_bytes, derived_raw_bytes, "replays.byLane.rawBytesVerified(sum)")
    return result


def _normalize_audit(audit: dict) -> dict:
    normalized = copy.deepcopy(audit)
    normalized.pop("generatedAtUtc", None)
    if isinstance(normalized.get("archiveVerification"), dict):
        normalized["archiveVerification"].pop("verifiedAtUtc", None)
    return normalized


def _read_bytes(path: Path):
    try:
        return path.read_bytes()
    except OSError:
        return None


def verify_closure(evidence_root: Path, report_path: Path, *, worktree: Path | None = None,
                   frozen_root: Path | None = None) -> dict:
    """Verify closure report and evidence without writing anything. Stable CLI API."""
    w = Path(worktree).resolve() if worktree is not None else receipts.ROOT.resolve()
    raw_evidence = Path(evidence_root)
    e = (raw_evidence if raw_evidence.is_absolute() else w / raw_evidence).resolve()
    raw_report = Path(report_path)
    report_file = (raw_report if raw_report.is_absolute() else w / raw_report).resolve()
    if frozen_root is not None:
        f = Path(frozen_root).expanduser().resolve()
    else:
        from . import frozen_fixture
        f, _frozen_mode = frozen_fixture.resolve_frozen_analysis_root()

    errors: list[dict] = []
    result = {
        "schemaVersion": SCHEMA_VERSION, "kind": RESULT_KIND, "verifiedAtUtc": _now(),
        "readOnly": True, "pass": False, "ok": False,
        "worktree": str(w), "evidenceRoot": str(e), "reportPath": str(report_file),
        "frozenRoot": str(f), "closure_open_items": None, "closure_rows_total": None,
        "closure_rows_checked": 0, "closure_rows_passed": 0, "closure_status_counts": {},
        "action_checks": [], "action_checks_passed": False,
        "schema_audit_pass": False, "report_schema_pass": False,
        "receipts_final_code_hashes_match": False,
        "receipts_final_host_matches_actual": False, "host_binding_pass": False,
        "frozen_mismatches": 0, "frozenMismatches": [], "frozenChecked": {},
    }

    # Fresh source fingerprint first. Only reads git's index/worktree.
    try:
        fingerprint = receipts.source_tree_fingerprint(w)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        errors.append(_err("final_source_fingerprint_failed", str(w), str(exc)))
        fingerprint = None

    # ---- saved audit and report inputs ----
    audit_bytes = _read_bytes(e / "audit.json")
    actual_audit_sha = _sha(audit_bytes) if audit_bytes is not None else None
    saved_audit = None
    if audit_bytes is None:
        errors.append(_err("evidence_audit_unreadable", "audit.json", "saved evidence audit is absent/unreadable"))
    else:
        try:
            parsed = json.loads(audit_bytes.decode("utf-8"))
            if isinstance(parsed, dict):
                saved_audit = parsed
            else:
                errors.append(_err("evidence_audit_unreadable", "audit.json", "saved audit is not a JSON object"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(_err("evidence_audit_unreadable", "audit.json", str(exc)))
    result["reportSha256"] = None
    result["evidenceAuditSha256"] = actual_audit_sha
    report_bytes = _read_bytes(report_file)
    report = None
    if report_bytes is None:
        errors.append(_err("report_unreadable", str(report_file), "closure report is absent/unreadable"))
    else:
        result["reportSha256"] = _sha(report_bytes)
        try:
            report = json.loads(report_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(_err("report_unreadable", str(report_file), str(exc)))

    owned_ids = sorted(receipts._own_ids())
    additive_ids = sorted(BOUNDARY_ADDITIVE_IDS)
    runtime_ids = sorted(RUNTIME_RECEIPT_IDS)
    expected_direct_ids = sorted(set(owned_ids) | set(additive_ids))
    known_receipt_ids = set(expected_direct_ids) | set(runtime_ids)
    if len(expected_direct_ids) != 75:
        errors.append(_err("verifier_inventory_definition", "tools/parity_evidence", "owned+additive identity sets must contain 75 unique IDs"))

    # ---- strict report schema, rows, actions, mappings ----
    if report is not None:
        schema_errors, action_checks, report_summary = _validate_report(report, actual_audit_sha, w, known_receipt_ids)
        result["action_checks"] = action_checks
        result.update(report_summary)
        result["report_schema_pass"] = not schema_errors
        result["report_schema_errors"] = schema_errors
        if isinstance(report, dict):
            result["closure_open_items"] = report.get("closure_open_items") if _is_int(report.get("closure_open_items")) else None
            result["closure_rows_total"] = report.get("closure_rows_total") if _is_int(report.get("closure_rows_total")) else None
        errors.extend(schema_errors)
    else:
        result["report_schema_errors"] = [_err("report_unavailable", str(report_file))]

    # ---- independent top-level evidence audit + archive ----
    fresh_audit = None
    try:
        fresh_audit = receipts.audit_receipts(e)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        errors.append(_err("evidence_audit_error", str(e), "%s: %s" % (type(exc).__name__, exc)))
    top_archive = archive.verify_archive(e)
    manifest = None
    manifest_bytes = _read_bytes(e / "manifest.json")
    if manifest_bytes is None:
        errors.append(_err("evidence_manifest_missing", "manifest.json", "manifest absent/unreadable"))
    else:
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
            if not isinstance(manifest, dict):
                manifest = None
                errors.append(_err("evidence_manifest_malformed", "manifest.json", "manifest is not an object"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(_err("evidence_manifest_malformed", "manifest.json", str(exc)))
    audit_ok = fresh_audit is not None
    if fresh_audit is not None:
        if fresh_audit.get("pass") is not True or fresh_audit.get("audit_pass") is not True:
            audit_ok = False
            errors.append(_err("evidence_fresh_audit_failed", "audit-recomputed", "fresh read-only audit did not pass", errorCount=len(fresh_audit.get("errors") or [])))
        if fresh_audit.get("schema_errors") != 0 or fresh_audit.get("errors") or fresh_audit.get("manifestErrors"):
            audit_ok = False
        if fresh_audit.get("warningsDispositioned") is not True:
            audit_ok = False
            errors.append(_err("evidence_warnings_not_dispositioned", "audit-recomputed", "warnings must have reviewed dispositions"))
        if fresh_audit.get("receiptsAudited") != 75 or fresh_audit.get("receiptIds") != expected_direct_ids:
            audit_ok = False
            errors.append(_err("evidence_receipt_coverage", "receipts", "shared root must audit exactly 68 owned + 7 additive receipts", expected=expected_direct_ids, actual=fresh_audit.get("receiptIds")))
        if fresh_audit.get("auditedOwnedCount") != 68 or fresh_audit.get("auditedOwnedReceiptIds") != owned_ids:
            audit_ok = False
            errors.append(_err("evidence_owned_coverage", "receipts", "owned receipt IDs/count differ from evidence-core's 68"))
        if fresh_audit.get("auditedAdditiveCount") != 7 or fresh_audit.get("auditedAdditiveReceiptIds") != additive_ids:
            audit_ok = False
            errors.append(_err("evidence_additive_coverage", "receipts", "additive receipt IDs/count differ from boundary-proof's final seven"))
        if saved_audit is not None and _normalize_audit(saved_audit) != _normalize_audit(fresh_audit):
            audit_ok = False
            differing = sorted(k for k in set(saved_audit) | set(fresh_audit) if _normalize_audit(saved_audit).get(k) != _normalize_audit(fresh_audit).get(k))
            errors.append(_err("evidence_saved_audit_stale_or_tampered", "audit.json", "saved audit differs from fresh read-only recomputation beyond timestamps", differingKeys=differing))
        if saved_audit is not None and saved_audit.get("pass") is not True:
            audit_ok = False
    top_objects = top_archive.get("objects", [])
    top_refs = top_archive.get("receiptReferences", [])
    archive_ok = (top_archive.get("archive_verify") is True and not top_archive.get("errors")
                  and len(top_refs) == 75 and sorted(r.get("receiptId") for r in top_refs) == expected_direct_ids
                  and all(r.get("archivePresent") is True and r.get("archiveSha256") == r.get("sha256") for r in top_refs)
                  and all(o.get("readOnly") is True and o.get("hashMatchesName") is True and o.get("mode") == "0444" for o in top_objects))
    if not archive_ok:
        errors.append(_err("evidence_archive_failed", "archive/scripts", "archive objects or receipt bindings failed", archiveErrors=len(top_archive.get("errors") or []), referenceCount=len(top_refs), objectCount=len(top_objects)))
    result["schema_audit_pass"] = bool(audit_ok and archive_ok)
    result["evidenceAudit"] = {
        "pass": bool(fresh_audit.get("pass")) if fresh_audit else False,
        "schemaErrors": fresh_audit.get("schema_errors") if fresh_audit else None,
        "warningCount": fresh_audit.get("warningCount") if fresh_audit else None,
        "warningsDispositioned": fresh_audit.get("warningsDispositioned") if fresh_audit else None,
        "receiptsAudited": fresh_audit.get("receiptsAudited") if fresh_audit else None,
        "auditedOwnedCount": fresh_audit.get("auditedOwnedCount") if fresh_audit else None,
        "auditedAdditiveCount": fresh_audit.get("auditedAdditiveCount") if fresh_audit else None,
        "comparisonResults": fresh_audit.get("comparisonResults") if fresh_audit else None,
        "savedMatchesFresh": bool(saved_audit is not None and fresh_audit is not None and _normalize_audit(saved_audit) == _normalize_audit(fresh_audit)),
        "archive": {"archive_verify": top_archive.get("archive_verify"), "objectCount": len(top_objects),
                    "receiptReferenceCount": len(top_refs), "errors": len(top_archive.get("errors") or [])},
    }

    # ---- runtime-witness separate nested root: inventory + independent audit + archive + binding ----
    runtime_dir = e / RUNTIME_ROOT
    runtime_summary = {"root": RUNTIME_ROOT, "present": runtime_dir.is_dir(), "receiptIds": [], "files": {}, "audit": {}, "archive": {}}
    runtime_baseline_ok = False
    runtime_absent_or_invalid = False
    if not runtime_dir.is_dir():
        runtime_summary["error"] = "separate runtime-witnesses evidence root absent"
        errors.append(_err("runtime_evidence_missing", RUNTIME_ROOT, "real-worker runtime witness root is required"))
        runtime_absent_or_invalid = True
    else:
        try:
            fresh_runtime_audit = receipts.audit_receipts(runtime_dir)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            fresh_runtime_audit = None
            errors.append(_err("runtime_audit_error", RUNTIME_ROOT, "%s: %s" % (type(exc).__name__, exc)))
        runtime_archive = archive.verify_archive(runtime_dir)
        runtime_audit_bytes = _read_bytes(runtime_dir / "audit.json")
        runtime_saved = None
        if runtime_audit_bytes is not None:
            try:
                parsed_runtime = json.loads(runtime_audit_bytes.decode("utf-8"))
                runtime_saved = parsed_runtime if isinstance(parsed_runtime, dict) else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                runtime_saved = None
        runtime_summary["audit"] = {"savedSha256": _sha(runtime_audit_bytes) if runtime_audit_bytes is not None else None,
                                    "root": str(runtime_dir)}
        r_ok = fresh_runtime_audit is not None and fresh_runtime_audit.get("pass") is True and fresh_runtime_audit.get("audit_pass") is True and fresh_runtime_audit.get("schema_errors") == 0 and not fresh_runtime_audit.get("errors") and not fresh_runtime_audit.get("manifestErrors") and fresh_runtime_audit.get("warningsDispositioned") is True
        r_ok = r_ok and fresh_runtime_audit.get("receiptsAudited") == 2 and fresh_runtime_audit.get("receiptIds") == runtime_ids and fresh_runtime_audit.get("auditedOwnedCount") == 0 and fresh_runtime_audit.get("auditedAdditiveCount") == 2 and fresh_runtime_audit.get("auditedAdditiveReceiptIds") == runtime_ids
        r_ok = r_ok and runtime_saved is not None and saved_audit is not None and _normalize_audit(runtime_saved) == _normalize_audit(fresh_runtime_audit)
        r_archive_ok = runtime_archive.get("archive_verify") is True and not runtime_archive.get("errors") and len(runtime_archive.get("receiptReferences", [])) == 2 and sorted(r.get("receiptId") for r in runtime_archive.get("receiptReferences", [])) == runtime_ids and all(r.get("archivePresent") is True and r.get("archiveSha256") == r.get("sha256") for r in runtime_archive.get("receiptReferences", []))
        runtime_summary["audit"].update({"pass": bool(fresh_runtime_audit.get("pass")) if fresh_runtime_audit else False,
                                         "matchesFresh": bool(runtime_saved is not None and fresh_runtime_audit is not None and _normalize_audit(runtime_saved) == _normalize_audit(fresh_runtime_audit)),
                                         "receiptsAudited": fresh_runtime_audit.get("receiptsAudited") if fresh_runtime_audit else None})
        runtime_summary["archive"] = {"archive_verify": runtime_archive.get("archive_verify"), "objectCount": runtime_archive.get("objectCount"), "receiptReferenceCount": runtime_archive.get("receiptReferenceCount"), "errors": len(runtime_archive.get("errors") or [])}
        if not r_ok:
            errors.append(_err("runtime_audit_failed", RUNTIME_ROOT + "/audit.json", "separate runtime audit failed or differs from independent recomputation"))
            runtime_absent_or_invalid = True
        if not r_archive_ok:
            errors.append(_err("runtime_archive_failed", RUNTIME_ROOT + "/archive/scripts", "runtime archive objects/bindings invalid"))
            runtime_absent_or_invalid = True
        runtime_summary["receiptIds"] = sorted(p.stem for p in (runtime_dir / "receipts").glob("*.json"))
        if runtime_summary["receiptIds"] != runtime_ids:
            errors.append(_err("runtime_receipt_coverage", RUNTIME_ROOT + "/receipts", "runtime receipt IDs differ from expected two", expected=runtime_ids, actual=runtime_summary["receiptIds"]))
            runtime_absent_or_invalid = True
        # The top manifest must explicitly declare and hash this nested root, including its audit.
        separate = manifest.get("separateEvidenceRoots") if isinstance(manifest, dict) else None
        if not isinstance(separate, list) or len(separate) != 1 or not isinstance(separate[0], dict) or separate[0].get("root") != RUNTIME_ROOT:
            errors.append(_err("runtime_manifest_declaration", "manifest.json", "manifest must declare exactly the runtime-witnesses nested evidence root"))
            runtime_absent_or_invalid = True
        else:
            declared = separate[0]
            actual_nested = receipts._separate_root_inventory(e, declared)
            inventory = actual_nested.get("inventory") or {}
            runtime_summary["files"] = {"fileCount": inventory.get("fileCount"), "totalBytes": inventory.get("totalBytes"), "digest": inventory.get("digest")}
            if declared.get("inventory") != inventory:
                errors.append(_err("runtime_inventory_mismatch", RUNTIME_ROOT, "nested file inventory differs from manifest digests"))
                runtime_absent_or_invalid = True
            if declared.get("owner") != "runtime-witness" or declared.get("audit") != RUNTIME_ROOT + "/audit.json" or declared.get("includedInTotalReceiptCount") is not False or sorted(declared.get("receiptIds") or []) != runtime_ids:
                errors.append(_err("runtime_manifest_declaration", "manifest.json", "runtime declaration metadata differs from fixed ownership contract"))
                runtime_absent_or_invalid = True
            if sorted(declared.get("actualReceiptIds") or []) != runtime_ids or declared.get("missingExpectedReceiptIds") or declared.get("unexpectedReceiptIds"):
                errors.append(_err("runtime_inventory_coverage", RUNTIME_ROOT, "nested inventory receipt coverage differs from expected two"))
                runtime_absent_or_invalid = True
            if not isinstance(declared.get("auditFile"), dict) or declared["auditFile"].get("sha256") != runtime_summary["audit"]["savedSha256"] or declared["auditFile"].get("path") != RUNTIME_ROOT + "/audit.json":
                errors.append(_err("runtime_audit_inventory_binding", RUNTIME_ROOT + "/audit.json", "nested audit is absent from manifest inventory or its digest differs"))
                runtime_absent_or_invalid = True
    result["runtimeWitnesses"] = runtime_summary

    # ---- final-code binding: manifest + 68 owned + 2 runtime, boundary additive disclosed ----
    binding_errors: list[dict] = []
    host_binding_errors: list[dict] = []
    bound_ids: list[str] = []
    unbound_ids: list[str] = []
    stale: list[dict] = []
    host_bound_ids: list[str] = []
    host_mismatches: list[dict] = []
    manifest_baseline = manifest.get("baseline") if isinstance(manifest, dict) and isinstance(manifest.get("baseline"), dict) else None
    head_state = _assess_recorded_head(w, manifest_baseline.get("head") if manifest_baseline is not None else None)
    current_head = head_state["currentHead"]
    recorded_head = head_state["baselineHead"]
    head_ok = head_state["headAccepted"]
    try:
        live_host = receipts.host_identity()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        live_host = None
        host_binding_errors.append(_err("final_code_host_unresolvable", "dsh", str(exc)))
    if live_host is not None and manifest_baseline is not None and manifest_baseline.get("hostArtifact") != live_host:
        host_binding_errors.append(_err("final_code_manifest_host_mismatch", "manifest.json", "manifest baseline hostArtifact differs from the actual installed DSH host", recordedHost=manifest_baseline.get("hostArtifact"), liveHost=live_host))
    if fingerprint is None:
        binding_errors.append(_err("final_code_unresolvable", str(w), "cannot compute source fingerprint"))
    else:
        if manifest_baseline is None:
            binding_errors.append(_err("final_code_manifest_baseline", "manifest.json", "manifest baseline is absent"))
        else:
            if manifest_baseline.get("sourceTreeSha256") != fingerprint["sha256"] or manifest_baseline.get("sourceTreeFileCount") != fingerprint["fileCount"]:
                binding_errors.append(_err("final_code_manifest_stale", "manifest.json", "manifest baseline source fingerprint differs from the actual final worktree", expectedSha256=fingerprint["sha256"], expectedFileCount=fingerprint["fileCount"], actualSha256=manifest_baseline.get("sourceTreeSha256"), actualFileCount=manifest_baseline.get("sourceTreeFileCount")))
            if not head_ok:
                binding_errors.append(_err("final_code_manifest_head", "manifest.json", "manifest recorded baseline HEAD is neither current HEAD nor a verified ancestor of current HEAD", baselineHead=recorded_head, currentHead=current_head, headRelation=head_state["headRelation"]))
            if manifest.get("sourceTreeFiles") != fingerprint["files"]:
                binding_errors.append(_err("final_code_manifest_files", "manifest.json", "manifest per-file source digests differ from the freshly computed final source tree"))
        for rid in owned_ids:
            rp = e / "receipts" / (rid + ".json")
            raw = _read_bytes(rp)
            try:
                rec = json.loads(raw.decode("utf-8")) if raw is not None else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                rec = None
            baseline = rec.get("baseline") if isinstance(rec, dict) and isinstance(rec.get("baseline"), dict) else {}
            if live_host is not None and baseline.get("hostArtifact") == live_host:
                host_bound_ids.append(rid)
            else:
                host_mismatches.append({"receiptId": rid, "family": "owned_evidence_core"})
                host_binding_errors.append(_err("receipt_final_host_mismatch", "receipts/" + rid + ".json", "owned receipt hostArtifact is absent or differs from the actual installed DSH host", receiptId=rid, recordedHost=baseline.get("hostArtifact"), liveHost=live_host))
            if baseline.get("sourceTreeSha256") == fingerprint["sha256"] and baseline.get("sourceTreeFileCount") == fingerprint["fileCount"] and manifest_baseline is not None and baseline == manifest_baseline:
                bound_ids.append(rid)
            else:
                stale.append({"receiptId": rid, "family": "owned_evidence_core", "reason": "baseline source fingerprint differs from actual final code or manifest baseline"})
                binding_errors.append(_err("receipt_final_code_hash_mismatch", "receipts/" + rid + ".json", "owned receipt not bound to actual final code and manifest baseline", receiptId=rid, actualSha256=baseline.get("sourceTreeSha256"), expectedSha256=fingerprint["sha256"]))
        for rid in additive_ids:
            rp = e / "receipts" / (rid + ".json")
            raw = _read_bytes(rp)
            try:
                rec = json.loads(raw.decode("utf-8")) if raw is not None else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                rec = None
            baseline = rec.get("baseline") if isinstance(rec, dict) and isinstance(rec.get("baseline"), dict) else {}
            if "sourceTreeSha256" in baseline or "sourceTreeFileCount" in baseline:
                if baseline.get("sourceTreeSha256") == fingerprint["sha256"] and baseline.get("sourceTreeFileCount") == fingerprint["fileCount"]:
                    bound_ids.append(rid)
                else:
                    stale.append({"receiptId": rid, "family": "additive_boundary", "reason": "declared source fingerprint differs from actual final code"})
                    binding_errors.append(_err("receipt_final_code_hash_mismatch", "receipts/" + rid + ".json", "additive receipt declared a stale source fingerprint", receiptId=rid, actualSha256=baseline.get("sourceTreeSha256"), expectedSha256=fingerprint["sha256"]))
            else:
                unbound_ids.append(rid)
        if not runtime_absent_or_invalid:
            for rid in runtime_ids:
                rp = runtime_dir / "receipts" / (rid + ".json")
                raw = _read_bytes(rp)
                try:
                    rec = json.loads(raw.decode("utf-8")) if raw is not None else None
                except (UnicodeDecodeError, json.JSONDecodeError):
                    rec = None
                baseline = rec.get("baseline") if isinstance(rec, dict) and isinstance(rec.get("baseline"), dict) else {}
                if live_host is not None and baseline.get("hostArtifact") == live_host:
                    host_bound_ids.append(rid)
                else:
                    host_mismatches.append({"receiptId": rid, "family": "runtime_witness"})
                    host_binding_errors.append(_err("receipt_final_host_mismatch", RUNTIME_ROOT + "/receipts/" + rid + ".json", "runtime receipt hostArtifact is absent or differs from the actual installed DSH host", receiptId=rid, recordedHost=baseline.get("hostArtifact"), liveHost=live_host))
                if head_ok and baseline.get("sourceTreeSha256") == fingerprint["sha256"] and baseline.get("sourceTreeFileCount") == fingerprint["fileCount"] and baseline.get("head") == recorded_head:
                    bound_ids.append(rid)
                else:
                    stale.append({"receiptId": rid, "family": "runtime_witness", "reason": "runtime baseline source fingerprint/HEAD differs from actual final code"})
                    binding_errors.append(_err("receipt_final_code_hash_mismatch", RUNTIME_ROOT + "/receipts/" + rid + ".json", "runtime receipt not bound to actual final code", receiptId=rid, actualSha256=baseline.get("sourceTreeSha256"), expectedSha256=fingerprint["sha256"]))
        if set(unbound_ids) - set(additive_ids):
            binding_errors.append(_err("receipt_final_code_unbound_unexpected", "receipts", "a receipt other than boundary additive seven lacks a source fingerprint", unboundIds=sorted(set(unbound_ids) - set(additive_ids))))
    binding_ok = not binding_errors and fingerprint is not None and len(bound_ids) == 70 and sorted(unbound_ids) == additive_ids and not runtime_absent_or_invalid
    errors.extend(binding_errors)
    result["receipts_final_code_hashes_match"] = bool(binding_ok)
    manifest_host_ok = bool(live_host is not None and manifest_baseline is not None and manifest_baseline.get("hostArtifact") == live_host)
    host_binding_ok = bool(not host_binding_errors and manifest_host_ok and sorted(host_bound_ids) == sorted(set(owned_ids) | set(runtime_ids)))
    result["receipts_final_host_matches_actual"] = host_binding_ok
    result["host_binding_pass"] = host_binding_ok
    errors.extend(host_binding_errors)
    result["hostBinding"] = {
        "liveHost": live_host,
        "recordedManifestHost": manifest_baseline.get("hostArtifact") if manifest_baseline is not None else None,
        "manifestMatchesActualHost": manifest_host_ok,
        "receiptsBoundToActualHost": sorted(set(host_bound_ids)), "receiptsBoundToActualHostCount": len(set(host_bound_ids)),
        "expectedReceiptCount": 70, "staleHostReceipts": sorted(host_mismatches, key=lambda x: x["receiptId"]),
        "boundaryAdditiveDisclosure": "The seven boundary additive receipts are authored by boundary-proof and do not carry this core baseline.hostArtifact field; the final manifest and all 68 evidence-core receipts plus both runtime-witness receipts must bind the actual installed host measured afresh.",
    }
    result["finalCode"] = {
        "worktree": str(w), "head": current_head,
        "baselineHead": recorded_head, "currentHead": current_head,
        "headRelation": head_state["headRelation"], "headAccepted": bool(head_ok),
        "sourceTreeSha256": fingerprint.get("sha256") if fingerprint else None,
        "sourceTreeFileCount": fingerprint.get("fileCount") if fingerprint else None,
        "sourceTreeScope": fingerprint.get("scope") if fingerprint else None,
        "receiptsBoundToFinalSource": sorted(bound_ids), "receiptsBoundToFinalSourceCount": len(bound_ids),
        "additiveReceiptsWithoutSourceFingerprint": sorted(unbound_ids), "additiveReceiptsWithoutSourceFingerprintCount": len(unbound_ids),
        "staleReceipts": stale,
        "boundaryBindingDisclosure": "The seven additive boundary receipts predate/omit baseline.sourceTreeSha256. They are verified by strict inventory + owned independent audit + archive bindings and their owner's canonical pre/post hash evidence, not by a per-receipt final-source digest. All 68 owned and two runtime receipts must match the fresh final source fingerprint.",
        "manifestBaselineMatchesFinalSource": manifest_baseline is not None and fingerprint is not None and manifest_baseline.get("sourceTreeSha256") == fingerprint["sha256"] and manifest_baseline.get("sourceTreeFileCount") == fingerprint["fileCount"] and manifest.get("sourceTreeFiles") == fingerprint["files"] and head_ok,
    }

    # ---- frozen forensic artifacts and declared raw manifest ----
    frozen = _verify_frozen(f)
    frozen_mismatches = frozen["mismatches"]
    result["frozenChecked"] = {
        "pinnedArtifacts": frozen["pinnedArtifacts"],
        "rawArtifactsDeclared": frozen["rawArtifactsDeclared"], "rawArtifactsVerified": frozen["rawArtifactsVerified"],
        "rawBytesDeclared": frozen["rawBytesDeclared"], "rawBytesVerified": frozen["rawBytesVerified"],
        "receiptFilesDeclared": frozen["receiptFilesDeclared"], "receiptFilesVerified": frozen["receiptFilesVerified"],
        "byLane": frozen["byLane"],
    }
    result["frozenMismatches"] = frozen_mismatches
    result["frozen_mismatches"] = len(frozen_mismatches)
    for item in frozen_mismatches:
        errors.append({"code": "frozen_artifact_mismatch", **item})

    result["errors"] = errors
    passed = (report is not None and result["report_schema_pass"] and result["schema_audit_pass"]
              and result["action_checks_passed"] and result["receipts_final_code_hashes_match"]
              and result["receipts_final_host_matches_actual"]
              and result["frozen_mismatches"] == 0 and not errors
              and result["closure_open_items"] == 0 and result["closure_rows_total"] == 41)
    result["pass"] = bool(passed)
    result["ok"] = bool(passed)
    return result
