"""Acceptance tests for fresh parity evidence, A22/A23/A27 and shared CLI.

Generation is module-scoped: one real archived probe execution supplies every
schema, provenance and CLI assertion. Negative controls mutate temporary
copies only; neither the generated archive nor frozen analysis is written.
"""
from __future__ import annotations
import ast
import copy
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.parity_evidence import archive, boundaries, cli, dispositions, frozen_fixture, receipts, verify_closure


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _run_cli(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "tools.parity_evidence.cli", *args], cwd=ROOT, text=True, errors="replace", capture_output=True, timeout=timeout)


def _frozen_evidence() -> Path:
    return dispositions.default_frozen_report().parent.parent


def _receipt(root: Path, receipt_id: str) -> dict:
    return _read_json(root / "receipts" / (receipt_id + ".json"))


def _codes(items: list[dict]) -> set[str]:
    return {x.get("code") for x in items}

@pytest.fixture(scope="module")
def fresh_root(tmp_path_factory) -> Path:
    """Run the real producer once in an isolated new evidence root."""
    out = tmp_path_factory.mktemp("parity-evidence-fresh") / "evidence"
    proc = _run_cli("generate", "--out", str(out), "--worktree", str(ROOT))
    assert proc.returncode == 0, "generate failed\nSTDOUT:\n%s\nSTDERR:\n%s" % (proc.stdout[-4000:], proc.stderr[-4000:])
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["summary"]["audit_pass"] is True
    assert payload["summary"]["errorCount"] == 0
    return out

# A22 / FCA-SCHEMA-01: complete schema, actual environment and negative controls
def test_fca_manifest_and_independent_audit_cover_all_68_fresh_runs(fresh_root):
    manifest = _read_json(fresh_root / "manifest.json")
    assert manifest["kind"] == "dsh-parity-evidence-manifest"
    assert manifest["schemaVersion"] == 2
    assert manifest["receiptCount"] == len(manifest["receipts"]) == 68
    assert manifest["freshEquivalentCount"] == 63
    assert manifest["freshL8Count"] == 5
    assert manifest["freshDeterministicProbeCount"] == 68
    assert manifest["omittedReceipts"] == []
    assert manifest["oldNamespaceArtifacts"]["oldAuditPass"] is False
    assert manifest["oldNamespaceArtifacts"]["oldRawEvidenceFrozen"] is True
    assert manifest["generator"]["l8FinalRecorderSha256"] == receipts.FINAL_L8_RECORDER_SHA256
    receipt_files = sorted((fresh_root / "receipts").glob("EV-*.json"))
    assert len(receipt_files) == 68
    assert set(manifest["receipts"]) == {p.stem for p in receipt_files}
    lanes: dict[str, int] = {}
    for rid, meta in manifest["receipts"].items():
        path = fresh_root / meta["path"]
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == meta["sha256"]
        assert len(raw) == meta["bytes"]
        rec = json.loads(raw)
        assert rid == rec["receiptId"]
        assert rec["schemaVersion"] == 2
        assert rec["evidenceClass"] == "fresh_deterministic_probe"
        assert all(k in rec for k in receipts.REQUIRED_KEYS)
        assert receipts.validate_receipt(rec, fresh_root) == []
        assert rec["supersedes"] is not None
        expected_predecessor = ("RCPT-L8-" + rid.rsplit("-", 1)[1]) if rec["lane"] == "L8" else rid.replace("EV-", "IVR-", 1)
        assert rec["supersedes"] == expected_predecessor
        assert meta["supersedes"] == expected_predecessor
        # Clean-export environments may legitimately measure a divergence (for
        # example doctor cannot find untracked review witnesses).  Require the
        # recorded outcome to be internally honest rather than assuming every
        # environment matches; the official evidence run still reports its own
        # measured counts.
        result = rec["comparison"]["result"]
        predicates = rec["comparison"]["predicateResults"]
        assert result in {"match", "divergence"}, rid
        assert predicates and all(isinstance(v, bool) for v in predicates.values()), rid
        assert rec["commands"] and all(isinstance(c["durationMs"], (int, float)) for c in rec["commands"])
        if result == "match":
            assert all(predicates.values()), rid
            assert all(c["exitCode"] == 0 for c in rec["commands"])
        else:
            assert not all(predicates.values()) or any(c["exitCode"] != 0 for c in rec["commands"]), rid
        assert rec["script"]["sha256"] == hashlib.sha256((fresh_root / rec["script"]["archivePath"]).read_bytes()).hexdigest()
        # Bind the actual dirty source state and exact interpreter binary, not only HEAD/tool name.
        assert rec["baseline"] == manifest["baseline"]
        assert len(rec["baseline"]["sourceTreeSha256"]) == 64 and rec["baseline"]["sourceTreeFileCount"] > 0
        assert rec["baseline"]["sourceTreeScope"]["excludedPrefix"] == "docs/review/dsh-parity-remediation-2026-12-17/"
        assert rec["tool"]["sha256"] == hashlib.sha256(Path(rec["tool"]["executable"]).read_bytes()).hexdigest()
        lanes[rec["lane"]] = lanes.get(rec["lane"], 0) + 1
    # The manifest exposes per-path final-source digests; they must rebuild the receipt tree digest.
    source_files = manifest["sourceTreeFiles"]
    assert len(source_files) == manifest["baseline"]["sourceTreeScope"]["trackedAndUntrackedNonIgnoredPaths"]
    assert [entry["path"] for entry in source_files] == sorted({entry["path"] for entry in source_files})
    assert sum(entry["kind"] == "file" for entry in source_files) == manifest["baseline"]["sourceTreeFileCount"]
    rebuilt = hashlib.sha256()
    for entry in source_files:
        assert set(entry) == {"path", "kind", "mode", "sha256"} and len(entry["sha256"]) == 64
        record = "\0".join((entry["kind"], entry["mode"], entry["path"], entry["sha256"])).encode("utf-8")
        rebuilt.update(str(len(record)).encode("ascii") + b":" + record + b"\n")
    assert rebuilt.hexdigest() == manifest["baseline"]["sourceTreeSha256"]
    assert manifest["ownedReceiptIds"] == sorted(manifest["receipts"])
    assert manifest["ownedReceiptCount"] == 68 and manifest["additiveReceiptCount"] == 0
    assert manifest["additiveReceiptIds"] == [] and manifest["totalReceiptCount"] == 68
    inventory = manifest["receiptInventory"]
    assert inventory["count"] == len(inventory["entries"]) == manifest["totalReceiptCount"] == 68
    assert inventory["digest"] == receipts._inventory_digest(inventory["entries"])
    for entry in inventory["entries"]:
        raw = (fresh_root / entry["path"]).read_bytes()
        assert entry["family"] == "owned_evidence_core" and entry["sha256"] == hashlib.sha256(raw).hexdigest()
        assert entry["bytes"] == len(raw) and entry["receiptId"] == Path(entry["path"]).stem
    assert manifest["separateEvidenceRoots"][0]["root"] == "runtime-witnesses"
    assert manifest["separateEvidenceRoots"][0]["includedInTotalReceiptCount"] is False
    nested_root = manifest["separateEvidenceRoots"][0]
    assert nested_root["inventory"] == {"present": False, "fileCount": 0, "totalBytes": 0, "digest": receipts._inventory_digest([]), "entries": []}
    assert nested_root["auditFile"] is None and nested_root["actualReceiptIds"] == []
    assert nested_root["missingExpectedReceiptIds"] == ["EV-RUNTIME-D7-CALLS", "EV-RUNTIME-F01-ARMS"]
    current_fp = receipts.source_tree_fingerprint(Path(__file__).resolve().parents[2])
    assert len(current_fp["sha256"]) == 64
    assert len(current_fp["files"]) == current_fp["scope"]["trackedAndUntrackedNonIgnoredPaths"]
    assert lanes == {"L1": 12, "L2": 5, "L5": 8, "L6": 7, "L7": 7, "L8": 5, "L9": 14, "L10": 10}
    audit = _read_json(fresh_root / "audit.json")
    assert audit["kind"] == "dsh-parity-evidence-audit"
    assert audit["pass"] is True and audit["audit_pass"] is True
    assert audit["schema_errors"] == 0
    assert audit["errors"] == []
    assert audit["warningCount"] == 0 and audit["warningsDispositioned"] is True
    assert audit["receiptsAudited"] == 68
    comparisons = audit["comparisonResults"]
    assert set(comparisons) <= {"match", "divergence"}
    assert comparisons.get("match", 0) + comparisons.get("divergence", 0) == 68
    assert audit["archiveVerification"]["archive_verify"] is True
    live_audit = receipts.audit_receipts(fresh_root)
    assert live_audit["pass"] is True and live_audit["receiptsAudited"] == 68
    assert live_audit["comparisonResults"] == comparisons
    assert live_audit["auditedOwnedCount"] == 68 and live_audit["auditedAdditiveCount"] == 0


def test_manifest_inventory_never_silently_omits_additive_boundary_receipts(tmp_path, fresh_root):
    integrated = tmp_path / "integrated-evidence"
    shutil.copytree(fresh_root, integrated)
    additive = copy.deepcopy(_receipt(integrated, "EV-L1-001"))
    additive["receiptId"] = "EV-BOUND-TESTADD"
    additive["lane"] = "BOUNDARIES"
    additive["supersedes"] = None
    added_path = integrated / "receipts" / "EV-BOUND-TESTADD.json"
    added_raw = (json.dumps(additive, sort_keys=True, indent=2) + "\n").encode("utf-8")
    added_path.write_bytes(added_raw)
    # A stale manifest is detected: a direct child exists that it does not inventory.
    stale = receipts.audit_receipts(integrated)
    assert stale["pass"] is False and stale["auditedAdditiveCount"] == 1
    assert "manifest_inventory_incomplete" in _codes(stale["manifestErrors"])
    # CLI audit refreshes only hashed inventory metadata, then audits all 69 receipts.
    proc = _run_cli("audit", "--root", str(integrated), "--require-pass")
    assert proc.returncode == 0, proc.stderr[-2000:] + proc.stdout[-2000:]
    result = json.loads(proc.stdout)
    assert result["pass"] is True and result["receiptsAudited"] == 69
    assert result["auditedOwnedCount"] == 68 and result["auditedAdditiveCount"] == 1
    assert result["auditedAdditiveReceiptIds"] == ["EV-BOUND-TESTADD"]
    manifest = _read_json(integrated / "manifest.json")
    assert manifest["ownedReceiptCount"] == 68 and manifest["ownedReceiptIds"] == sorted(manifest["receipts"])
    assert manifest["additiveReceiptCount"] == 1 and manifest["additiveReceiptIds"] == ["EV-BOUND-TESTADD"]
    assert manifest["totalReceiptCount"] == 69 and manifest["receiptCount"] == 68
    assert manifest["additiveReceipts"]["EV-BOUND-TESTADD"]["sha256"] == hashlib.sha256(added_raw).hexdigest()
    assert len(manifest["receiptInventory"]["entries"]) == manifest["receiptInventory"]["count"] == 69
    entry = next(e for e in manifest["receiptInventory"]["entries"] if e["receiptId"] == "EV-BOUND-TESTADD")
    assert entry["family"] == "additive" and entry["sha256"] == hashlib.sha256(added_raw).hexdigest()
    assert entry["bytes"] == len(added_raw) and entry["lane"] == "BOUNDARIES"
    assert manifest["receiptInventory"]["digest"] == receipts._inventory_digest(manifest["receiptInventory"]["entries"])
    # A second audit is idempotent when no additive children changed.
    before = (integrated / "manifest.json").read_bytes()
    assert _run_cli("audit", "--root", str(integrated), "--require-pass").returncode == 0
    assert (integrated / "manifest.json").read_bytes() == before
    # Tampering with an additive child after inventory is also caught without rerun.
    added_path.write_bytes(added_raw + b" ")
    tampered = receipts.audit_receipts(integrated)
    assert tampered["pass"] is False and "manifest_inventory_hash" in _codes(tampered["manifestErrors"])


def test_manifest_separate_runtime_root_digests_all_files_and_fails_closed(tmp_path, fresh_root):
    integrated = tmp_path / "integrated-runtime"
    shutil.copytree(fresh_root, integrated)
    runtime = integrated / "runtime-witnesses"
    (runtime / "receipts").mkdir(parents=True)
    for rid in ("EV-RUNTIME-F01-ARMS", "EV-RUNTIME-D7-CALLS"):
        nested = copy.deepcopy(_receipt(integrated, "EV-L1-001"))
        nested["receiptId"] = rid
        nested["lane"] = "runtime-witnesses"
        (runtime / "receipts" / (rid + ".json")).write_text(json.dumps(nested, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    audit_file = runtime / "audit.json"
    audit_file.write_text(json.dumps({"kind": "runtime-witness-audit", "pass": True, "receiptsAudited": 2, "receiptIds": ["EV-RUNTIME-D7-CALLS", "EV-RUNTIME-F01-ARMS"]}, sort_keys=True) + "\n", encoding="utf-8")
    (runtime / "archive").mkdir()
    (runtime / "archive" / "runner.bin").write_bytes(b"nested-runner-evidence")
    # Nested evidence is not direct root/receipts inventory; it must still be pinned.
    stale = receipts.audit_receipts(integrated)
    assert stale["pass"] is False and "manifest_separate_root_inventory" in _codes(stale["manifestErrors"])
    proc = _run_cli("audit", "--root", str(integrated), "--require-pass")
    assert proc.returncode == 0, proc.stderr[-2000:] + proc.stdout[-2000:]
    result = json.loads(proc.stdout)
    assert result["receiptsAudited"] == 68 and result["auditedOwnedCount"] == 68 and result["auditedAdditiveCount"] == 0
    assert result["pass"] is True and result["manifestErrors"] == []
    manifest = _read_json(integrated / "manifest.json")
    decl = manifest["separateEvidenceRoots"][0]
    inv = decl["inventory"]
    assert inv["present"] is True and inv["fileCount"] == 4 and len(inv["entries"]) == 4
    assert decl["actualReceiptIds"] == ["EV-RUNTIME-D7-CALLS", "EV-RUNTIME-F01-ARMS"]
    assert decl["missingExpectedReceiptIds"] == [] and decl["unexpectedReceiptIds"] == []
    assert decl["auditFile"]["path"] == "runtime-witnesses/audit.json"
    assert decl["auditFile"]["sha256"] == hashlib.sha256(audit_file.read_bytes()).hexdigest()
    assert inv["digest"] == receipts._inventory_digest(inv["entries"])
    for entry in inv["entries"]:
        raw = (integrated / entry["path"]).read_bytes()
        assert entry["bytes"] == len(raw) and entry["sha256"] == hashlib.sha256(raw).hexdigest()
    assert manifest["totalReceiptCount"] == 68 and manifest["additiveReceiptIds"] == []
    # Nested audit tampering or an expected nested receipt disappearing is detected.
    original_audit = audit_file.read_bytes()
    audit_file.write_bytes(original_audit + b" ")
    tampered = receipts.audit_receipts(integrated)
    assert tampered["pass"] is False and "manifest_separate_root_inventory" in _codes(tampered["manifestErrors"])
    audit_file.unlink()
    missing_audit = receipts.audit_receipts(integrated)
    assert missing_audit["pass"] is False and "manifest_separate_root_audit_missing" in _codes(missing_audit["manifestErrors"])
    (runtime / "receipts" / "EV-RUNTIME-D7-CALLS.json").unlink()
    missing_receipt = receipts.audit_receipts(integrated)
    assert missing_receipt["pass"] is False
    assert "manifest_separate_root_receipt_missing" in _codes(missing_receipt["manifestErrors"])


def test_fca_l7_predecessor_links_and_superseded_exclusion_are_explicit(fresh_root):
    manifest = _read_json(fresh_root / "manifest.json")
    excluded = manifest["historicalExclusions"]
    assert len(excluded) == 1
    item = excluded[0]
    assert item["receiptId"] == "RCPT-L7-002"
    assert item["disposition"] == "excluded_superseded"
    assert item["excludedFromFreshEquivalents"] is True
    assert set(item["supersededBy"]) == {"RCPT-L7-008", "IVR-L7-008", "EV-L7-008"}
    assert not (fresh_root / "receipts" / "EV-L7-002.json").exists()
    lineage = {x["receiptId"]: x for x in manifest["lineage"]}
    assert len(lineage) == 68
    for suffix in ("001", "003", "004", "005", "006", "007", "008"):
        rid = "EV-L7-" + suffix
        old = "IVR-L7-" + suffix
        rec = _receipt(fresh_root, rid)
        assert rid in lineage and lineage[rid]["supersedes"] == old
        assert lineage[rid]["freshEquivalentOf"] == old
        assert rec["supersedes"] == old and "supersedes" in rec
        assert manifest["receipts"][rid]["supersedes"] == old
        assert all(s["statement"].strip() for s in rec["scopeClaimsCovered"])
    assert lineage["EV-L7-008"]["supersedes"] == "IVR-L7-008"


def test_fca_scope_statements_and_environment_are_actual_not_placeholders(fresh_root):
    frozen = _frozen_evidence()
    allowed = set(receipts.FORWARDED_ENV_KEYS)
    assert len(allowed) == 13
    for path in sorted((fresh_root / "receipts").glob("EV-*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        rid = rec["receiptId"]
        pred = rec["supersedes"]
        if rec["lane"] == "L8":
            old = _read_json(frozen / "probes" / "l8-tasks-handoff-wake" / "receipts" / (pred + ".json"))
        else:
            old = _read_json(frozen / "verification" / "receipts" / (pred + ".json"))
        # Rows are canonicalized to first-occurrence order (old L5 listed two twice);
        # every frozen aspect is retained and each claim gets its actual canonical statement.
        assert rec["rows"] == list(dict.fromkeys(old["rows"])), rid
        assert set(rec["rows"]) == set(old["rows"]), rid
        assert len(rec["scopeClaimsCovered"]) == len(old["scopeClaimsCovered"]), rid
        matrix_rows = {row["id"]: row for row in _read_json(frozen / "architecture" / "matrix-skeleton.json")["rows"]}
        for claim, previous in zip(rec["scopeClaimsCovered"], old["scopeClaimsCovered"]):
            assert claim["rowId"] == previous["rowId"] and claim["aspect"] == previous["aspect"], rid
            assert claim["rowId"].strip() and claim["aspect"].strip() and claim["statement"].strip()
            assert claim["rowId"] in rec["rows"]
            if previous.get("statement"):
                assert claim["statement"] == previous["statement"], rid
            else:
                assert claim["statement"] == matrix_rows[claim["rowId"]]["upstreamBehavior"], rid
        env = rec["environment"]
        assert os.path.isabs(env["cwd"]) and env["cwd"].endswith(os.sep + "project")
        assert env["cwd"] == rec["observed"]["environment"]["cwd"]
        whitelist = env["envWhitelist"]
        assert whitelist == sorted(set(whitelist))
        assert allowed.issubset(whitelist)
        assert whitelist == rec["observed"]["environment"]["envKeys"]
        assert rec["observed"]["environment"]["envKeys"] == sorted(set(rec["observed"]["environment"]["envKeys"]))
        assert not Path(env["cwd"]).is_relative_to(frozen.parent)
        for cmd in rec["commands"]:
            assert os.path.isabs(cmd["cwd"])
            assert cmd["argv"] and all(isinstance(x, str) and x for x in cmd["argv"])
        for raw in rec["rawArtifacts"]:
            artifact = fresh_root / raw["path"]
            data = artifact.read_bytes()
            assert data, raw["path"]
            assert len(data) == raw["bytes"] and hashlib.sha256(data).hexdigest() == raw["sha256"]


def _audit_mutated_receipt(tmp_path: Path, fresh_root: Path, rec: dict) -> dict:
    root = tmp_path / "mutated-evidence-root"
    (root / "receipts").mkdir(parents=True)
    os.symlink(fresh_root / "archive", root / "archive", target_is_directory=True)
    os.symlink(fresh_root / "raw", root / "raw", target_is_directory=True)
    (root / "receipts" / (rec["receiptId"] + ".json")).write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    return receipts.audit_receipts(root)


def test_fca_negative_dropped_supersedes_fails_schema_audit(tmp_path, fresh_root):
    rec = copy.deepcopy(_receipt(fresh_root, "EV-L1-001"))
    del rec["supersedes"]
    result = _audit_mutated_receipt(tmp_path, fresh_root, rec)
    assert result["pass"] is False
    assert "schema_missing_keys" in _codes(result["errors"])
    assert any(e["path"] == "$.supersedes" for e in result["errors"])
    assert result["schema_errors"] >= 1


def test_fca_negative_reduced_env_whitelist_fails_even_when_observed_also_reduced(tmp_path, fresh_root):
    rec = copy.deepcopy(_receipt(fresh_root, "EV-L1-001"))
    removed = "XDG_CONFIG_HOME"
    rec["environment"]["envWhitelist"] = [k for k in rec["environment"]["envWhitelist"] if k != removed]
    rec["observed"]["environment"]["envKeys"] = [k for k in rec["observed"]["environment"]["envKeys"] if k != removed]
    direct = receipts.validate_receipt(rec, None)
    assert "envWhitelist_missing_keys" in _codes(direct)
    result = _audit_mutated_receipt(tmp_path, fresh_root, rec)
    assert result["pass"] is False
    assert "envWhitelist_missing_keys" in _codes(result["errors"])
    assert result["schema_errors"] >= 1


def test_fca_negative_wrong_declared_cwd_fails_actual_cwd_audit(tmp_path, fresh_root):
    rec = copy.deepcopy(_receipt(fresh_root, "EV-L1-001"))
    rec["environment"]["cwd"] = "/tmp/not-the-actual-probe-scratch/project"
    result = _audit_mutated_receipt(tmp_path, fresh_root, rec)
    assert result["pass"] is False
    assert "environment_cwd_mismatch" in _codes(result["errors"])
    assert result["schema_errors"] >= 1


def test_fca_negative_deleted_scope_statement_fails(tmp_path, fresh_root):
    rec = copy.deepcopy(_receipt(fresh_root, "EV-L1-001"))
    del rec["scopeClaimsCovered"][0]["statement"]
    result = _audit_mutated_receipt(tmp_path, fresh_root, rec)
    assert result["pass"] is False
    assert "scope_claim_statement" in _codes(result["errors"])
    assert result["schema_errors"] >= 1


def test_fca_negative_scope_claim_for_nondeclared_row_fails(tmp_path, fresh_root):
    rec = copy.deepcopy(_receipt(fresh_root, "EV-L1-001"))
    rec["scopeClaimsCovered"][0]["rowId"] = "NOT-A-DECLARED-ROW"
    result = _audit_mutated_receipt(tmp_path, fresh_root, rec)
    assert result["pass"] is False
    assert "scope_claim_row_not_in_rows" in _codes(result["errors"])
    assert result["schema_errors"] >= 1

# A23 / VERIFY-B-L8-PROVENANCE-01: archive, fresh final L8 and external limit
def test_provenance_fresh_l8_five_run_archived_final_recorder(fresh_root):
    final = receipts.FINAL_L8_RECORDER_SHA256
    archived = fresh_root / "archive" / "scripts" / final
    assert archived.is_file() and not archived.is_symlink()
    assert archive.sha256_file(archived) == final
    assert stat.S_IMODE(archived.stat().st_mode) == 0o444
    assert archived.read_bytes() == (_frozen_evidence() / "probes" / "l8-tasks-handoff-wake" / "scripts" / "record.mjs").read_bytes()
    expected_cases = {
        "015": ("RCPT-L8-015", "TASK-01-mirror-write-through"),
        "016": ("RCPT-L8-016", "TASK-02-metadata-merge"),
        "017": ("RCPT-L8-017", "LIF-01-stop-agent-taskstop"),
        "018": ("RCPT-L8-018", "LIF-02-wake-ledger"),
        "019": ("RCPT-L8-019", "LIF-03-adoption-reconcile"),
    }
    ext = _read_json(fresh_root / "provenance" / "ext-evidence.json")
    ext_fresh = {x["receiptId"]: x for x in ext["freshL8Receipts"]}
    assert set(ext_fresh) == {"EV-L8-" + n for n in expected_cases}
    for num, (old_id, case) in expected_cases.items():
        rid = "EV-L8-" + num
        rec = _receipt(fresh_root, rid)
        assert rec["lane"] == "L8" and rec["supersedes"] == old_id
        assert rec["evidenceClass"] == "fresh_deterministic_probe"
        assert rec["schemaVersion"] == 2
        assert receipts.validate_receipt(rec, fresh_root) == []
        assert rec["script"]["sha256"] == final
        assert rec["script"]["archivePath"] == "archive/scripts/" + final
        assert rec["script"]["path"].endswith("probes/l8-tasks-handoff-wake/scripts/record.mjs")
        assert stat.S_IMODE((fresh_root / rec["script"]["archivePath"]).stat().st_mode) == 0o444
        expected_result = "divergence" if num == "016" else "match"
        assert rec["comparison"]["result"] == expected_result
        assert rec["commands"] and rec["commands"][0]["argv"][-1] == old_id
        assert rec["commands"][0]["argv"][1].endswith("/l8-work/scripts/record.mjs")
        assert rec["commands"][0]["exitCode"] == (1 if num == "016" else 0)
        assert isinstance(rec["commands"][0]["durationMs"], (int, float))
        if num == "016":
            assert rec["comparison"]["predicateResults"] == {"recorderAllChecksPassed": False, "recorderCommandExitedZero": False}
        else:
            assert rec["comparison"]["predicateResults"] == {"recorderAllChecksPassed": True, "recorderCommandExitedZero": True}
        assert case in rec["rows"]
        assert rec["rows"] == _read_json(_frozen_evidence() / "probes" / "l8-tasks-handoff-wake" / "receipts" / (old_id + ".json"))["rows"]
        assert ext_fresh[rid]["scriptSha256"] == final and ext_fresh[rid]["archivePath"] == "archive/scripts/" + final
        assert ext_fresh[rid]["freshExecuted"] is True and ext_fresh[rid]["archiveMode"] == "0444"
        assert ext_fresh[rid]["supersedes"] == old_id and ext_fresh[rid]["comparisonResult"] == expected_result
        raw_stdout = fresh_root / "raw" / rid / "stdout.txt"
        raw_diff = fresh_root / "raw" / rid / "state-diff.txt"
        assert raw_stdout.is_file() and raw_stdout.read_text(encoding="utf-8").strip()
        assert raw_diff.is_file()
        assert (fresh_root / "raw" / rid / "recorder-stdout.txt").is_file()
        assert any("declare rev1 SHA dc5bb46a" in x for x in rec["limitations"])
        assert any("historical frozen reference files outside archive" in x for x in rec["limitations"])
    assert ext["archiveVerification"]["archive_verify"] is True
    assert ext["archiveVerification"]["finalRecorderArchivePath"] == "archive/scripts/" + final
    verified = archive.verify_archive(fresh_root)
    assert verified["archive_verify"] is True and verified["errors"] == []
    assert final in {o["name"] for o in verified["objects"]}
    assert verified["receiptReferenceCount"] == 68
    assert all(ref["archivePresent"] and ref["archiveSha256"] == ref["sha256"] for ref in verified["receiptReferences"])


def test_l8_016_divergence_is_truthful_and_bounded_to_two_legacy_projection_checks(fresh_root):
    """The frozen recorder's failure is reported, not masked; its two
    no-phantom-field alias checks are the only checks that fail.

    The installed safe DTO projection now returns only the task fields the
    in-process bridge consumes.  The historical recorder still expects old
    phantom keys (owner/task_id/status on create, keep on claim) and records
    a nonzero exit.  The receipt must preserve that outcome verbatim in raw
    evidence and expose it as a divergence, never as a passing match."""
    rec = _receipt(fresh_root, "EV-L8-016")
    old = _read_json(_frozen_evidence() / "probes" / "l8-tasks-handoff-wake" / "receipts" / "RCPT-L8-016.json")
    raw_dir = fresh_root / "raw" / "EV-L8-016"
    recorder_raw = json.loads((raw_dir / "recorder-stdout.txt").read_text(encoding="utf-8"))
    assert recorder_raw["receiptId"] == "RCPT-L8-016" and recorder_raw["result"] == "divergence"
    assert recorder_raw["exit"] == 1 and recorder_raw["threw"] is None
    checks = recorder_raw["checks"]
    assert isinstance(checks, list) and len(checks) == 32
    outcomes = {}
    for item in checks:
        name, sep, verdict = item.rpartition(":")
        assert sep and name and verdict in ("true", "false"), item
        assert name not in outcomes, name
        outcomes[name] = verdict == "true"
    failed = {name for name, passed in outcomes.items() if not passed}
    assert failed == {"create-aliases", "update-claim-aliases-and-drops-unapplied"}
    assert len(outcomes) == 32 and sum(outcomes.values()) == 30
    for still_valid in ("registration", "exact-1MiB-accepted-and-stored",
                        "patch-over-1MiB-rejected-unchanged", "merged-over-1MiB-rejected-unchanged",
                        "canonical-task_id-wins-stale-taskId", "non-task-tool-untouched"):
        assert outcomes[still_valid] is True, still_valid
    # The historical frozen receipt recorded a match under the old projection
    # and stays untouched.  The fresh run honestly records divergence: the
    # raw fresh comparison (including its terse summary) stays in observed,
    # while only the top-level normalized summary explains the failure.
    assert old["comparison"]["result"] == "match"
    assert old["comparison"]["summary"] == "All 32 deterministic metadata/alias checks passed."
    observed_fresh = rec["observed"]["recorderComparison"]
    assert observed_fresh["result"] == recorder_raw["result"] == "divergence"
    assert observed_fresh["summary"] == "Inspect failed checks for exact divergence."
    assert observed_fresh["normalisationsApplied"] == old["comparison"]["normalisationsApplied"]
    assert rec["comparison"]["result"] == "divergence"
    assert rec["comparison"]["predicateResults"] == {"recorderAllChecksPassed": False, "recorderCommandExitedZero": False}
    assert len(rec["commands"]) == 1 and rec["commands"][0]["exitCode"] == 1
    assert rec["commands"][0]["argv"][-1] == "RCPT-L8-016"
    summary = rec["comparison"]["summary"]
    assert "reported divergence (exit 1)" in summary and "30 of 32 checks passed" in summary
    assert "failed checks: create-aliases, update-claim-aliases-and-drops-unapplied" in summary
    assert "preserved without normalization" in summary
    raw_paths = {item["path"] for item in rec["rawArtifacts"]}
    assert {"raw/EV-L8-016/stdout.txt", "raw/EV-L8-016/recorder-stdout.txt", "raw/EV-L8-016/state-diff.txt"} <= raw_paths
    assert receipts.validate_receipt(rec, fresh_root) == []
    # Raw observed alias outputs independently prove why those two legacy
    # projection checks fail while all current task behavior checks pass.
    raw_observed = json.loads((raw_dir / "stdout.txt").read_text(encoding="utf-8"))
    assert raw_observed["aliasOutputs"] == rec["observed"]["aliasOutputs"]
    aliases = raw_observed["aliasOutputs"]
    assert aliases["createOut"] == {"subject": "s", "description": "d", "blocked_by": ["b1"], "addBlockedBy": ["b1"]}
    assert aliases["claimOut"] == {"task_id": "t1", "action": "claim", "blocked_by": ["b1"], "taskId": "t1", "status": "in_progress"}
    for phantom in ("owner", "task_id", "status", "id"):
        assert phantom not in aliases["createOut"]
    assert "keep" not in aliases["claimOut"]
    assert raw_observed["nearLimit"] == {"ok": True, "storedBytes": 1048576}
    assert all(value["ok"] is False for value in raw_observed["negativeControls"].values())
    # The other four retained-recorder runs remain ordinary matches with
    # every frozen check true; their original summaries are not rewritten.
    for suffix in ("015", "017", "018", "019"):
        rid = "EV-L8-" + suffix
        other = _receipt(fresh_root, rid)
        old_other = _read_json(_frozen_evidence() / "probes" / "l8-tasks-handoff-wake" / "receipts" / ("RCPT-L8-" + suffix + ".json"))
        assert other["comparison"]["result"] == "match"
        assert other["comparison"]["predicateResults"] == {"recorderAllChecksPassed": True, "recorderCommandExitedZero": True}
        assert other["comparison"]["summary"] == old_other["comparison"]["summary"]
        assert other["commands"][0]["exitCode"] == 0
        other_raw = json.loads((fresh_root / "raw" / rid / "recorder-stdout.txt").read_text(encoding="utf-8"))
        assert other_raw["result"] == "match" and other_raw["exit"] == 0 and other_raw["threw"] is None
        assert other_raw["checks"] and all(item.endswith(":true") for item in other_raw["checks"])
    # Audit maps all 68 actual comparison outcomes; the one divergence above
    # is retained rather than hidden while pass stays true.
    audit = _read_json(fresh_root / "audit.json")
    actual_results = {}
    for path in sorted((fresh_root / "receipts").glob("EV-*.json")):
        result = json.loads(path.read_text(encoding="utf-8"))["comparison"]["result"]
        actual_results[result] = actual_results.get(result, 0) + 1
    assert audit["comparisonResults"] == actual_results
    assert sum(actual_results.values()) == 68 and actual_results["match"] >= 4 and actual_results.get("divergence", 0) >= 1
    assert audit["pass"] is True and audit["audit_pass"] is True and audit["schema_errors"] == 0
    assert audit["errors"] == [] and audit["warnings"] == [] and audit["warningCount"] == 0


def test_provenance_external_limit_distinguishes_retained_rev1_from_three_absent_revisions(fresh_root):
    ext = _read_json(fresh_root / "provenance" / "ext-evidence.json")
    assert ext["kind"] == "dsh-parity-external-evidence-provenance"
    assert ext["oldReceiptCount"] == len(ext["oldReceipts"]) == 9
    assert ext["externalEvidenceClosure"] == "closed_documented_external_limit"
    assert ext["oldVerdictsUpgraded"] == 0
    assert ext["archiveAbsent"] is True
    assert ext["frozenEvidenceMode"] == "verified_fixture_extraction"
    assert ext["fixtureExtractionVerified"] is True
    assert ext["frozen_unchanged"] is None  # a verified fixture extraction asserts no live git cleanliness
    assert ext["frozenCommit"] == frozen_fixture.FROZEN_COMMIT
    unchanged = ext["frozenUnchangedEvidence"]
    assert unchanged["assessed"] is False and unchanged["frozenWorktreeStatusClean"] is None and unchanged["frozenHead"] is None
    assert unchanged["receiptHashesRecomputedFromFrozenFiles"] is True
    assert unchanged["fixtureArchiveSha256Verified"] is True and unchanged["fixtureManifestVerified"] is True
    assert unchanged["fixtureExtractionVerified"] is True
    assert ext["fixtureArchivePath"] == frozen_fixture.FIXTURE_ARCHIVE_REPO_PATH == "python/tests/fixtures/" + frozen_fixture.ARCHIVE_NAME
    assert ext["fixtureManifestPath"] == frozen_fixture.FIXTURE_MANIFEST_REPO_PATH == "python/tests/fixtures/" + frozen_fixture.MANIFEST_NAME
    assert ext["fixtureArchiveSha256"] == frozen_fixture.FIXTURE_ARCHIVE_SHA256
    assert ext["fixtureManifestSha256"] == frozen_fixture.FIXTURE_MANIFEST_SHA256
    assert ext["fixtureArchiveMemberCount"] == ext["fixtureManifestFileCount"] == 771
    archive_bytes = (ROOT / ext["fixtureArchivePath"]).read_bytes()
    manifest_bytes = (ROOT / ext["fixtureManifestPath"]).read_bytes()
    assert len(archive_bytes) == ext["fixtureArchiveBytes"] == 2764830
    assert hashlib.sha256(archive_bytes).hexdigest() == ext["fixtureArchiveSha256"]
    assert hashlib.sha256(manifest_bytes).hexdigest() == ext["fixtureManifestSha256"]
    expected_rows = {"TASK-01-mirror-write-through", "TASK-02-metadata-merge", "LIF-01-stop-agent-taskstop", "LIF-02-wake-ledger", "LIF-03-adoption-reconcile"}
    assert ext["affectedOldRowCount"] == 5 and set(ext["affectedOldRows"]) == expected_rows
    assert set(ext["originalEbdmProvenanceCaveatRows"]) == expected_rows
    # A subprocess producer materializes its own fresh temp extraction and
    # removes it on exit; its provenance names that transient execution root.
    # This process independently verifies/materializes the same pinned fixture.
    produced_from = Path(ext["frozenEvidenceRoot"])
    assert produced_from.is_absolute() and any(part.startswith(frozen_fixture.EXTRACTION_PREFIX) for part in produced_from.parts)
    assert not produced_from.is_relative_to(ROOT)
    assert Path(ext["frozenAnalysisRoot"]) == produced_from.parents[2]
    frozen = _frozen_evidence()
    assert frozen.resolve() == (frozen_fixture.materialized_fixture_root() / frozen_fixture.FROZEN_NAMESPACE).resolve()
    assert any(part.startswith(frozen_fixture.EXTRACTION_PREFIX) for part in frozen.parts)
    assert not (frozen / "archive").exists()
    fixture_analysis_root = frozen.parents[2]
    assert not (fixture_analysis_root / ".git").exists()
    git_probe = subprocess.run(["git", "-C", str(frozen), "rev-parse", "--show-toplevel"], text=True, capture_output=True)
    assert git_probe.returncode != 0  # an extraction is not a git worktree and makes no cleanliness claim
    verified_fixture = frozen_fixture.verify_extracted_fixture(fixture_analysis_root)
    assert verified_fixture["fixtureExtractionVerified"] is True and verified_fixture["fileCount"] == 771
    assert verified_fixture["archive"]["sha256"] == frozen_fixture.FIXTURE_ARCHIVE_SHA256
    old_audit = _read_json(frozen / "verification" / "ivr-audit.json")
    assert old_audit["pass"] is False
    assert "supersedes" not in _read_json(frozen / "verification" / "receipts" / "IVR-L7-004.json")
    old_ids = ["RCPT-L8-015", "RCPT-L8-016", "RCPT-L8-017", "RCPT-L8-018", "RCPT-L8-019", "RCPT-L8-020", "RCPT-L8-025", "RCPT-L8-027", "RCPT-L8-029"]
    assert [x["receiptId"] for x in ext["oldReceipts"]] == old_ids
    rev1 = "dc5bb46aa8ece0a51511b2fff7ed4f613a65ae213e07819a31e5a3612e426f7a"
    rev1_files = ["probes/l8-tasks-handoff-wake/scripts/record-rev1.mjs", "verification/second/replay-l8/source-scripts/record-rev1.mjs"]
    assert hashlib.sha256((frozen / rev1_files[0]).read_bytes()).hexdigest() == rev1
    assert hashlib.sha256((frozen / rev1_files[1]).read_bytes()).hexdigest() == rev1
    for entry in ext["oldReceipts"]:
        data = (frozen / entry["relativePath"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["sha256"]
        old = json.loads(data)
        assert entry["rows"] == old["rows"]
        assert entry["declaredFixtureSha256"] == old["inputs"]["fixtureSha256"][0]
        assert entry["archiveAbsent"] is True and entry["archivePresent"] is False
        assert not (fresh_root / "archive" / "scripts" / entry["declaredFixtureSha256"]).exists()
        assert entry["declaredBytesRetainedInNewArchive"] is False
        if int(entry["receiptId"].rsplit("-", 1)[1]) <= 20:
            assert entry["declaredFixtureSha256"] == rev1
            assert entry["declaredBytesRetainedInFrozen"] is True
            assert entry["retainedInFrozenReferenceFiles"] == rev1_files
            assert entry["byteRetentionStatus"] == "retained_as_historical_reference_outside_execution_archive"
        else:
            assert entry["declaredFixtureSha256"] != rev1
            assert entry["declaredBytesRetainedInFrozen"] is False
            assert entry["retainedInFrozenReferenceFiles"] == []
            assert entry["byteRetentionStatus"] == "unretained_intermediate_revision_bytes_absent"
    assert len(ext["declaredHashes"]) == ext["declaredUniqueHashCount"] == 4  # rev1 + three unique intermediate revisions
    retained_groups = [g for g in ext["declaredHashes"] if g["declaredBytesRetainedInFrozen"]]
    unretained_groups = [g for g in ext["declaredHashes"] if not g["declaredBytesRetainedInFrozen"]]
    assert len(retained_groups) == 1 and retained_groups[0]["sha256"] == rev1
    assert retained_groups[0]["retainedInFrozenReferenceFiles"] == rev1_files
    assert len(retained_groups[0]["receiptIds"]) == 6
    assert len(unretained_groups) == 3 and all(g["retainedInFrozenReferenceFiles"] == [] for g in unretained_groups)
    assert sorted(i for g in unretained_groups for i in g["receiptIds"]) == old_ids[6:]
    for group in ext["declaredHashes"]:
        assert group["archiveAbsent"] is True and group["archivePresent"] is False
        assert group["declaredBytesRetainedInNewArchive"] is False
        assert not (fresh_root / "archive" / "scripts" / group["sha256"]).exists()
    comparison = ext["retainedReferenceComparison"]
    assert comparison["finalRecorderSha256"] == receipts.FINAL_L8_RECORDER_SHA256 and comparison["retainedRev1Sha256"] == rev1
    assert comparison["retainedRev1Files"] == rev1_files
    summary = comparison["byteRetentionSummary"]
    assert summary["receiptsWithDeclaredBytesRetainedAsHistoricalReference"] == 6
    assert summary["receiptIdsWithDeclaredBytesRetained"] == old_ids[:6]
    assert summary["receiptIdsWhoseDeclaredBytesAreUnretained"] == old_ids[6:]
    assert summary["retainedHistoricalReferenceHashCount"] == 1 and summary["unretainedDeclaredHashCount"] == 3
    assert "outside any execution-time archive" in comparison["retainedRev1Note"]
    for digest in ("5b408569", "0178108b", "422e8960"):
        assert digest in ext["archiveAbsenceBasis"]


def test_provenance_negative_archived_byte_tamper_and_missing_object_fail(tmp_path, fresh_root):
    copied = tmp_path / "tampered-evidence-copy"
    shutil.copytree(fresh_root, copied)
    final = receipts.FINAL_L8_RECORDER_SHA256
    archived = copied / "archive" / "scripts" / final
    assert stat.S_IMODE(archived.stat().st_mode) == 0o444
    original = archived.read_bytes()
    os.chmod(archived, 0o644)
    archived.write_bytes(bytes([original[0] ^ 1]) + original[1:])
    os.chmod(archived, 0o444)
    tampered = archive.verify_archive(copied)
    assert tampered["archive_verify"] is False
    assert "archive_object_hash_mismatch" in _codes(tampered["errors"])
    assert any(e.get("path") == "archive/scripts/" + final for e in tampered["errors"])
    audit_tampered = receipts.audit_receipts(copied)
    assert audit_tampered["pass"] is False
    assert "archive_archive_object_hash_mismatch" in _codes(audit_tampered["errors"])
    runner_receipt = _receipt(copied, "EV-L1-001")
    runner_sha = runner_receipt["script"]["sha256"]
    assert runner_sha != final
    (copied / "archive" / "scripts" / runner_sha).unlink()
    missing_errors = receipts.validate_receipt(runner_receipt, copied)
    assert "script_archive_missing" in _codes(missing_errors)
    missing = archive.verify_archive(copied)
    assert missing["archive_verify"] is False
    assert "receipt_archive_missing" in _codes(missing["errors"])
    ref = next(x for x in missing["receiptReferences"] if x["receiptId"] == "EV-L1-001")
    assert ref["archivePresent"] is False and ref["archivePath"] == "archive/scripts/" + runner_sha
    audit_missing = receipts.audit_receipts(copied)
    assert audit_missing["pass"] is False
    assert "archive_receipt_archive_missing" in _codes(audit_missing["errors"])

# R32: only the generator normalizes materialized archive modes; audits stay read-only.
def test_generator_archive_normalization_repairs_only_valid_dirty_objects(tmp_path):
    root = tmp_path / "evidence"
    missing_root = tmp_path / "no-archive"
    missing_root.mkdir()
    assert archive.normalize_existing_archive_objects(missing_root) == 0
    (missing_root / "archive").mkdir()
    assert archive.normalize_existing_archive_objects(missing_root) == 0
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    dirty_payload = b"historical archived script bytes\n"
    dirty = scripts / archive.sha256_bytes(dirty_payload)
    dirty.write_bytes(dirty_payload)
    dirty.chmod(0o644)
    quiet_payload = b"already read-only archive bytes\n"
    quiet = scripts / archive.sha256_bytes(quiet_payload)
    quiet.write_bytes(quiet_payload)
    quiet.chmod(0o444)
    sibling = root / "archive" / "not-an-archive-object.txt"
    sibling.write_text("leave sibling modes alone\n", encoding="utf-8")
    sibling.chmod(0o644)
    raw = root / "raw" / "EV-L1-001" / "stdout.txt"
    raw.parent.mkdir(parents=True)
    raw.write_text("leave raw modes alone\n", encoding="utf-8")
    raw.chmod(0o644)

    assert archive.normalize_existing_archive_objects(root) == 1
    assert dirty.read_bytes() == dirty_payload
    assert stat.S_IMODE(dirty.stat().st_mode) == 0o444
    assert quiet.read_bytes() == quiet_payload and stat.S_IMODE(quiet.stat().st_mode) == 0o444
    assert stat.S_IMODE(sibling.stat().st_mode) == 0o644
    assert stat.S_IMODE(raw.stat().st_mode) == 0o644
    verified = archive.verify_archive(root)
    assert verified["archive_verify"] is True and verified["errors"] == []
    assert archive.normalize_existing_archive_objects(root) == 0


def test_archive_audit_paths_report_writable_object_without_repairing(tmp_path, fresh_root):
    copied = tmp_path / "writable-archive-audit"
    shutil.copytree(fresh_root, copied)
    archived = copied / "archive" / "scripts" / receipts.FINAL_L8_RECORDER_SHA256
    original = archived.read_bytes()
    archived.chmod(0o644)

    verified = archive.verify_archive(copied)
    assert verified["archive_verify"] is False
    assert any(e.get("code") == "archive_object_writable"
               and e.get("path") == "archive/scripts/" + receipts.FINAL_L8_RECORDER_SHA256
               for e in verified["errors"])
    assert archived.read_bytes() == original
    assert stat.S_IMODE(archived.stat().st_mode) == 0o644

    rec = _receipt(copied, "EV-L8-015")
    assert "script_archive_mode" in _codes(receipts.validate_receipt(rec, copied))
    assert archived.read_bytes() == original
    assert stat.S_IMODE(archived.stat().st_mode) == 0o644

    audited = receipts.audit_receipts(copied)
    assert audited["pass"] is False
    assert "archive_archive_object_writable" in _codes(audited["errors"])
    assert "script_archive_mode" in _codes(audited["errors"])
    assert archived.read_bytes() == original
    assert stat.S_IMODE(archived.stat().st_mode) == 0o644


@pytest.mark.parametrize("case,error_pattern", [
    ("corrupt", "corruption"),
    ("foreign", "non-content-addressed"),
    ("stray_temp", "non-content-addressed"),
    ("symlink", "symlink"),
    ("broken_symlink", "symlink"),
    ("hardlink", "unexpected hard links"),
    ("directory", "not a regular file"),
    ("fifo", "not a regular file"),
])
def test_generator_archive_normalization_fails_closed_without_partial_repair(tmp_path, case, error_pattern):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    canary_payload = b"valid dirty canary script\n"
    canary = scripts / archive.sha256_bytes(canary_payload)
    canary.write_bytes(canary_payload)
    canary.chmod(0o644)
    outside = tmp_path / "outside-target"
    outside_payload = b"outside target must keep its mode\n"
    outside.write_bytes(outside_payload)
    outside.chmod(0o644)

    if case == "corrupt":
        bad = scripts / ("f" * 64)
        bad.write_bytes(b"bytes that do not hash to the object name\n")
        bad.chmod(0o644)
    elif case == "foreign":
        bad = scripts / "~foreign.txt"
        bad.write_bytes(b"not content addressed\n")
        bad.chmod(0o644)
    elif case == "stray_temp":
        bad = scripts / ".archive-leftover"
        bad.write_bytes(b"stray temporary object\n")
        bad.chmod(0o600)
    elif case == "symlink":
        bad = scripts / ("f" * 64)
        os.symlink(outside, bad)
    elif case == "broken_symlink":
        bad = scripts / ("f" * 64)
        os.symlink(tmp_path / "missing-target", bad)
    elif case == "hardlink":
        bad = scripts / ("f" * 64)
        os.link(outside, bad)
    elif case == "directory":
        bad = scripts / ("f" * 64)
        bad.mkdir()
    else:
        bad = scripts / ("f" * 64)
        os.mkfifo(bad)

    with pytest.raises(ValueError, match=error_pattern):
        archive.normalize_existing_archive_objects(root)
    # Validation covers the whole archive before any mode changes.  The valid
    # canary sorts before the later invalid regular/nonregular entries.
    assert canary.read_bytes() == canary_payload
    assert stat.S_IMODE(canary.stat().st_mode) == 0o644
    assert outside.read_bytes() == outside_payload
    assert stat.S_IMODE(outside.stat().st_mode) == 0o644
    if case == "symlink":
        assert bad.is_symlink() and bad.exists()
    elif case == "broken_symlink":
        assert bad.is_symlink() and not bad.exists()
    elif case == "directory":
        assert bad.is_dir()
    elif case == "fifo":
        assert stat.S_ISFIFO(bad.lstat().st_mode)
    else:
        assert not bad.is_symlink()
        expected_mode = 0o600 if case == "stray_temp" else 0o644
        assert stat.S_IMODE(bad.stat().st_mode) == expected_mode


@pytest.mark.parametrize("layout", ["archive_symlink", "scripts_symlink", "archive_file", "scripts_file"])
def test_generator_archive_normalization_rejects_bad_archive_directories_without_following(tmp_path, layout):
    root = tmp_path / "evidence"
    root.mkdir()
    payload = b"external valid dirty archived script\n"
    external = tmp_path / "external"
    scripts = external / "archive" / "scripts" if layout == "archive_symlink" else external / "scripts"
    scripts.mkdir(parents=True)
    obj = scripts / archive.sha256_bytes(payload)
    obj.write_bytes(payload)
    obj.chmod(0o644)
    if layout == "archive_symlink":
        os.symlink(external / "archive", root / "archive")
    elif layout == "scripts_symlink":
        (root / "archive").mkdir()
        os.symlink(scripts, root / "archive" / "scripts")
    elif layout == "archive_file":
        (root / "archive").write_text("not a directory\n", encoding="utf-8")
    else:
        (root / "archive").mkdir()
        (root / "archive" / "scripts").write_text("not a directory\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a regular directory"):
        archive.normalize_existing_archive_objects(root)
    assert obj.read_bytes() == payload and stat.S_IMODE(obj.stat().st_mode) == 0o644


def test_archive_script_rejects_dangling_symlink_without_replacing_it(tmp_path):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payload = b"fresh archived script\n"
    target = scripts / archive.sha256_bytes(payload)
    missing = tmp_path / "missing-script-target"
    os.symlink(missing, target)
    with pytest.raises(ValueError, match="not a regular file"):
        archive.archive_script(payload, root, source_path="fresh-script.py")
    assert target.is_symlink() and not missing.exists()


# R33 SEC-R32-01/02/03: anchored dirfd operations, hardlink rejection, and truthful non-transactionality.
def test_archive_script_creates_missing_real_directories_and_returns_binding(tmp_path):
    root = tmp_path / "new-parent" / "evidence"
    payload = b"fresh archived script via missing directories\n"
    result = archive.archive_script(payload, root, source_path="fresh-script.py")
    digest = archive.sha256_bytes(payload)
    target = root / "archive" / "scripts" / digest
    assert result == {
        "path": "fresh-script.py",
        "sha256": digest,
        "archivePath": "archive/scripts/" + digest,
        "bytes": len(payload),
        "mode": "0444",
    }
    assert target.read_bytes() == payload
    assert stat.S_IMODE(target.stat().st_mode) == 0o444
    assert archive.verify_archive(root)["archive_verify"] is True


@pytest.mark.parametrize("layout", ["archive_symlink", "scripts_symlink", "archive_file", "scripts_file"])
def test_archive_script_rejects_bad_archive_directories_without_outside_writes(tmp_path, layout):
    root = tmp_path / "evidence"
    root.mkdir()
    payload = b"attempted external archive write\n"
    digest = archive.sha256_bytes(payload)
    external = tmp_path / "external"
    if layout == "archive_symlink":
        outside_scripts = external / "archive" / "scripts"
        outside_scripts.mkdir(parents=True)
        os.symlink(external / "archive", root / "archive")
    elif layout == "scripts_symlink":
        outside_scripts = external / "scripts"
        outside_scripts.mkdir(parents=True)
        (root / "archive").mkdir()
        os.symlink(outside_scripts, root / "archive" / "scripts")
    elif layout == "archive_file":
        outside_scripts = external / "scripts"
        outside_scripts.mkdir(parents=True)
        (root / "archive").write_text("not a directory\n", encoding="utf-8")
    else:
        outside_scripts = external / "scripts"
        outside_scripts.mkdir(parents=True)
        (root / "archive").mkdir()
        (root / "archive" / "scripts").write_text("not a directory\n", encoding="utf-8")
    sentinel = outside_scripts / "outside-sentinel.txt"
    sentinel.write_text("outside stays untouched\n", encoding="utf-8")
    sentinel.chmod(0o644)

    with pytest.raises(ValueError, match="not a regular directory"):
        archive.archive_script(payload, root, source_path="outside-attempt.py")
    assert not (outside_scripts / digest).exists()
    assert sorted(p.name for p in outside_scripts.iterdir()) == ["outside-sentinel.txt"]
    assert sentinel.read_text(encoding="utf-8") == "outside stays untouched\n"
    assert stat.S_IMODE(sentinel.stat().st_mode) == 0o644


def test_archive_script_normalizes_valid_existing_object_via_verified_fd(tmp_path):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payload = b"existing valid writable archive object\n"
    digest = archive.sha256_bytes(payload)
    target = scripts / digest
    target.write_bytes(payload)
    target.chmod(0o644)
    result = archive.archive_script(payload, root, source_path="existing.py")
    assert result["sha256"] == digest and result["mode"] == "0444"
    assert target.read_bytes() == payload
    assert stat.S_IMODE(target.stat().st_mode) == 0o444
    assert archive.verify_archive(root)["archive_verify"] is True
    assert archive.archive_script(payload, root, source_path="existing.py") == result
    assert stat.S_IMODE(target.stat().st_mode) == 0o444


def test_archive_script_existing_target_race_swap_cannot_chmod_outside_victim(tmp_path, monkeypatch):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payload = b"equal-content race victim bytes\n"
    digest = archive.sha256_bytes(payload)
    target = scripts / digest
    target.write_bytes(payload)
    target.chmod(0o644)
    victim = tmp_path / "outside-victim.txt"
    victim.write_bytes(payload)
    victim.chmod(0o640)
    real_hash = archive._hash_open_fd
    swapped = False

    def racing_hash(fd):
        nonlocal swapped
        actual = real_hash(fd)
        if not swapped:
            os.unlink(target)
            os.symlink(victim, target)
            swapped = True
        return actual

    monkeypatch.setattr(archive, "_hash_open_fd", racing_hash)
    with pytest.raises(ValueError, match="unlinked during normalization|changed into a symlink"):
        archive.archive_script(payload, root, source_path="race.py")
    assert swapped is True
    assert target.is_symlink()
    assert victim.read_bytes() == payload
    assert stat.S_IMODE(victim.stat().st_mode) == 0o640


def test_archive_script_rejects_existing_hardlink_without_chmodding_outside_alias(tmp_path):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payload = b"hardlinked outside archive victim\n"
    digest = archive.sha256_bytes(payload)
    target = scripts / digest
    outside = tmp_path / "outside-victim.txt"
    outside.write_bytes(payload)
    outside.chmod(0o644)
    os.link(outside, target)
    assert target.stat().st_nlink == outside.stat().st_nlink == 2

    with pytest.raises(ValueError, match="unexpected hard links"):
        archive.archive_script(payload, root, source_path="hardlink.py")
    assert target.read_bytes() == outside.read_bytes() == payload
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert stat.S_IMODE(outside.stat().st_mode) == 0o644
    assert target.stat().st_nlink == outside.stat().st_nlink == 2


def test_generator_archive_normalization_rejects_hardlink_without_chmodding_outside_alias(tmp_path):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payload = b"normalization must not chmod through a hardlink\n"
    digest = archive.sha256_bytes(payload)
    target = scripts / digest
    outside = tmp_path / "outside-victim.txt"
    outside.write_bytes(payload)
    outside.chmod(0o644)
    os.link(outside, target)

    with pytest.raises(ValueError, match="unexpected hard links"):
        archive.normalize_existing_archive_objects(root)
    assert target.read_bytes() == outside.read_bytes() == payload
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert stat.S_IMODE(outside.stat().st_mode) == 0o644
    assert target.stat().st_nlink == outside.stat().st_nlink == 2


def test_generator_archive_normalization_second_pass_failure_propagates_without_rollback(tmp_path, monkeypatch):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payloads = [b"first sorted dirty archived script\n", b"second sorted dirty archived script\n"]
    objects = sorted((archive.sha256_bytes(payload), payload) for payload in payloads)
    first = scripts / objects[0][0]
    second = scripts / objects[1][0]
    for digest, payload in objects:
        obj = scripts / digest
        obj.write_bytes(payload)
        obj.chmod(0o644)
    real_fchmod = archive.os.fchmod
    calls = []

    def fail_on_second_fchmod(fd, mode):
        calls.append((fd, mode))
        if len(calls) == 2:
            raise PermissionError("simulated later UF_IMMUTABLE failure")
        return real_fchmod(fd, mode)

    monkeypatch.setattr(archive.os, "fchmod", fail_on_second_fchmod)
    with pytest.raises(PermissionError, match="simulated later UF_IMMUTABLE failure"):
        archive.normalize_existing_archive_objects(root)
    assert len(calls) == 2
    assert first.read_bytes() == objects[0][1]
    assert second.read_bytes() == objects[1][1]
    # The sequential second pass is intentionally not a cross-file transaction:
    # the earlier object stays normalized and the later failure is surfaced.
    assert stat.S_IMODE(first.stat().st_mode) == 0o444
    assert stat.S_IMODE(second.stat().st_mode) == 0o644
    verified = archive.verify_archive(root)
    assert verified["archive_verify"] is False
    writable = [e for e in verified["errors"] if e.get("code") == "archive_object_writable"]
    assert [e["path"] for e in writable] == ["archive/scripts/" + objects[1][0]]


def test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped(tmp_path, monkeypatch):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payloads = [b"first sorted denied archived script\n", b"second sorted untouched archived script\n"]
    objects = sorted((archive.sha256_bytes(payload), payload) for payload in payloads)
    target = scripts / objects[0][0]
    untouched = scripts / objects[1][0]
    for digest, payload in objects:
        obj = scripts / digest
        obj.write_bytes(payload)
        obj.chmod(0o600)
    real_open = archive.os.open
    target_opens = 0

    def deny_second_target_open(path, flags, mode=0o777, *, dir_fd=None):
        nonlocal target_opens
        if path == objects[0][0] and dir_fd is not None:
            target_opens += 1
            if target_opens == 2:
                raise PermissionError(errno.EACCES, "simulated second-pass open denial", str(target))
        return real_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(archive.os, "open", deny_second_target_open)
    with pytest.raises(ValueError, match="archive object cannot be opened safely") as exc_info:
        archive.normalize_existing_archive_objects(root)
    assert type(exc_info.value) is ValueError
    assert type(exc_info.value.__cause__) is PermissionError
    assert exc_info.value.__cause__.errno == errno.EACCES
    assert target_opens == 2
    for obj, (_, payload) in zip((target, untouched), objects):
        assert obj.read_bytes() == payload
        assert stat.S_IMODE(obj.stat().st_mode) == 0o600
    verified = archive.verify_archive(root)
    assert verified["archive_verify"] is False
    writable = [e for e in verified["errors"] if e.get("code") == "archive_object_writable"]
    assert [e["path"] for e in writable] == ["archive/scripts/" + digest for digest, _ in objects]


def test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw(tmp_path, monkeypatch):
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payloads = [b"first sorted denied archived script\n", b"second sorted untouched archived script\n"]
    objects = sorted((archive.sha256_bytes(payload), payload) for payload in payloads)
    target = scripts / objects[0][0]
    untouched = scripts / objects[1][0]
    for digest, payload in objects:
        obj = scripts / digest
        obj.write_bytes(payload)
        obj.chmod(0o600)
    target_inode = target.stat().st_ino
    real_fchmod = archive.os.fchmod
    calls = []

    def deny_target_fchmod(fd, mode):
        if os.fstat(fd).st_ino == target_inode:
            calls.append((fd, mode))
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, "simulated direct fchmod denial", str(target))
        return real_fchmod(fd, mode)

    monkeypatch.setattr(archive.os, "fchmod", deny_target_fchmod)
    with pytest.raises(PermissionError, match="simulated direct fchmod denial") as exc_info:
        archive.normalize_existing_archive_objects(root)
    assert type(exc_info.value) is PermissionError
    assert exc_info.value.errno == errno.EACCES
    assert exc_info.value.__cause__ is None
    assert len(calls) == 1 and calls[0][1] == 0o444
    for obj, (_, payload) in zip((target, untouched), objects):
        assert obj.read_bytes() == payload
        assert stat.S_IMODE(obj.stat().st_mode) == 0o600
    verified = archive.verify_archive(root)
    assert verified["archive_verify"] is False
    writable = [e for e in verified["errors"] if e.get("code") == "archive_object_writable"]
    assert [e["path"] for e in writable] == ["archive/scripts/" + digest for digest, _ in objects]


def test_archive_script_cleans_up_anchored_temp_when_replace_fails(tmp_path, monkeypatch):
    root = tmp_path / "evidence"
    root.mkdir()
    attempted = []

    def fail_replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        attempted.append((src, dst, src_dir_fd, dst_dir_fd))
        raise OSError("simulated anchored replace failure")

    monkeypatch.setattr(archive.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated anchored replace failure"):
        archive.archive_script(b"temp cleanup payload\n", root, source_path="cleanup.py")
    assert len(attempted) == 1 and attempted[0][2] == attempted[0][3] is not None
    scripts = root / "archive" / "scripts"
    assert scripts.is_dir() and list(scripts.iterdir()) == []


def _fake_frozen_root(tmp_path: Path) -> Path:
    frozen = tmp_path / "fake-frozen"
    (frozen / receipts.OLD_NAMESPACE / "verification" / "receipts").mkdir(parents=True)
    return frozen


def test_generate_evidence_skips_normalization_when_force_guard_refuses(tmp_path, monkeypatch):
    frozen = _fake_frozen_root(tmp_path)
    monkeypatch.setattr(receipts.frozen_fixture, "resolve_frozen_analysis_root",
                        lambda *args, **kwargs: (frozen, "verified_fixture_extraction"))
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payload = b"retained script awaiting explicit regeneration\n"
    obj = scripts / archive.sha256_bytes(payload)
    obj.write_bytes(payload)
    obj.chmod(0o644)
    own = root / "receipts" / "EV-L1-001.json"
    own.parent.mkdir()
    own.write_text("{}\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        receipts.generate_evidence(root, worktree=ROOT, frozen=frozen, force=False)
    assert own.is_file() and stat.S_IMODE(obj.stat().st_mode) == 0o644


def test_generate_evidence_normalizes_valid_existing_archive_before_generation(tmp_path, monkeypatch):
    frozen = _fake_frozen_root(tmp_path)
    monkeypatch.setattr(receipts.frozen_fixture, "resolve_frozen_analysis_root",
                        lambda *args, **kwargs: (frozen, "verified_fixture_extraction"))
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    payloads = [b"first historical archived script\n", b"second historical archived script\n"]
    objects = []
    for payload in payloads:
        obj = scripts / archive.sha256_bytes(payload)
        obj.write_bytes(payload)
        obj.chmod(0o644)
        objects.append((obj, payload))
    existing = root / "receipts" / "EV-L1-001.json"
    existing.parent.mkdir()
    existing.write_text("{}\n", encoding="utf-8")

    class StopAfterPreflight(RuntimeError):
        pass

    def stop_after_preflight(_worktree):
        raise StopAfterPreflight("stop before real probes")

    monkeypatch.setattr(receipts, "_source_tree_fingerprint", stop_after_preflight)
    with pytest.raises(StopAfterPreflight):
        receipts.generate_evidence(root, worktree=ROOT, frozen=frozen, force=True)
    for obj, payload in objects:
        assert obj.read_bytes() == payload
        assert stat.S_IMODE(obj.stat().st_mode) == 0o444
    verified = archive.verify_archive(root)
    assert verified["archive_verify"] is True and verified["errors"] == []


def test_generate_evidence_refuses_invalid_archive_before_force_deletes_anything(tmp_path, monkeypatch):
    frozen = _fake_frozen_root(tmp_path)
    monkeypatch.setattr(receipts.frozen_fixture, "resolve_frozen_analysis_root",
                        lambda *args, **kwargs: (frozen, "verified_fixture_extraction"))
    root = tmp_path / "evidence"
    scripts = root / "archive" / "scripts"
    scripts.mkdir(parents=True)
    canary_payload = b"valid writable historical script\n"
    canary = scripts / archive.sha256_bytes(canary_payload)
    canary.write_bytes(canary_payload)
    canary.chmod(0o644)
    corrupt = scripts / ("f" * 64)
    corrupt.write_bytes(b"corrupt archive bytes\n")
    corrupt.chmod(0o644)
    existing = root / "receipts" / "EV-L1-001.json"
    existing.parent.mkdir()
    existing.write_text("{\"receiptId\": \"EV-L1-001\"}\n", encoding="utf-8")
    manifest = root / "manifest.json"
    manifest.write_text("{\"sentinel\": true}\n", encoding="utf-8")
    raw = root / "raw" / "EV-L1-001" / "stdout.txt"
    raw.parent.mkdir(parents=True)
    raw.write_text("keep until validated\n", encoding="utf-8")

    with pytest.raises(ValueError, match="corruption"):
        receipts.generate_evidence(root, worktree=ROOT, frozen=frozen, force=True)
    assert existing.read_text(encoding="utf-8") == "{\"receiptId\": \"EV-L1-001\"}\n"
    assert manifest.read_text(encoding="utf-8") == "{\"sentinel\": true}\n"
    assert raw.read_text(encoding="utf-8") == "keep until validated\n"
    assert canary.read_bytes() == canary_payload
    assert stat.S_IMODE(canary.stat().st_mode) == 0o644
    assert stat.S_IMODE(corrupt.stat().st_mode) == 0o644

# A27 / AF-03..AF-06 dispositions derived from frozen artifacts only
def test_dispositions_recompute_closed_counts_and_dependency_zero():
    result = dispositions.build_dispositions()
    assert result["kind"] == "dsh-parity-audit-finding-dispositions"
    assert result["closureVocabulary"] == ["closed_fixed", "closed_verified_not_a_defect", "closed_documented_external_limit", "open"]
    assert result["verdict_dependency_count"] == 0
    assert result["verdictsChanged"] is False
    assert result["summary"] == {"findingsTotal": 4, "closed": 4, "closed_verified_not_a_defect": 4,
                                 "allClosed": True, "allVerifiedNotADefect": True, "verdictChanges": 0,
                                 "existingTestResultDependencyCount": 0}
    findings = {f["id"]: f for f in result["findings"]}
    assert list(findings) == ["AF-03", "AF-04", "AF-05", "AF-06"]
    for finding in findings.values():
        assert finding["closed"] is True
        assert finding["closureStatus"] == "closed_verified_not_a_defect"
        assert finding["classification"] == "closed_verified_not_a_defect"
        assert finding["verdictChanged"] is False
    af03 = findings["AF-03"]
    assert af03["existingTestResultReceipts"] == ["IVR-L6-007"]
    assert af03["evidenceClassCounts"] == {"existing_test_result": 1, "fresh_deterministic_probe": 62}
    assert af03["verdict_dependency_count"] == 0 and af03["flaggedDependencies"] == []
    af04 = findings["AF-04"]
    assert af04["rawCatalogRowCount"] == 64
    assert af04["equivalentToolRowCount"] == 60
    assert af04["canonicalMappedEquivalentCount"] == 26
    assert af04["rawPassthroughEquivalentCount"] == 34
    assert af04["canonicalMappedEquivalentCount"] + af04["rawPassthroughEquivalentCount"] == af04["equivalentToolRowCount"]
    assert af04["unknownRawPassthroughCount"] == 2 and af04["actionableMismatchCount"] == 2
    assert len(af04["canonicalMappedRows"]) == 26 and len(af04["rawPassthroughRows"]) == 34 and len(af04["unknownRawPassthroughRows"]) == 2
    assert not set(af04["canonicalMappedRows"]) & set(af04["rawPassthroughRows"])
    af05 = findings["AF-05"]
    expected_affected = {"BYPASS-UNCATALOGED-ALIAS", "EVT-tool.fail", "HOOK-session_init", "NFR-01-state-permissions",
                         "NFR-02-path-symlink-boundaries", "STATE-PROJECT-MEMORY", "TOOL-ralph", "TOOL-workflow"}
    assert af05["intentionalDivergenceReceiptCount"] == len(af05["divergentReceipts"]) == 8
    assert af05["affectedRowCount"] == len(af05["affectedRows"]) == 8
    assert set(af05["affectedRows"]) == expected_affected
    af06 = findings["AF-06"]
    assert af06["nonzeroExitCount"] == 4 and af06["nonzeroReceiptCount"] == 4
    assert af06["unexpectedNonzeroExitCount"] == 0 and af06["otherReceiptsExitZero"] == 59
    assert [x["receiptId"] for x in af06["nonzeroExits"]] == ["IVR-L1-002", "IVR-L1-004", "IVR-L1-005", "IVR-L1-009"]
    assert sorted(x["exitCode"] for x in af06["nonzeroExits"]) == [1, 1, 1, 2]
    assert all(x["expected"] is True for x in af06["nonzeroExits"])
    frozen = Path(result["frozenEvidenceRoot"])
    assert frozen.resolve() == _frozen_evidence().resolve()
    assert len(result["frozenArtifacts"]) == 65  # report + 63 receipts + L5 raw tools
    for label, digest in result["frozenArtifacts"].items():
        if label == "verificationReport":
            artifact = frozen / "verification" / "verification-report.json"
        else:
            assert label.startswith("receipts/IVR-") or label == "l5/raw/RCPT-L5-IV-003/tools.json"
            artifact = frozen / "verification" / label
        assert hashlib.sha256(artifact.read_bytes()).hexdigest() == digest, label


def _copy_disposition_inputs(base: Path) -> tuple[Path, dict]:
    base.mkdir(parents=True)
    verification = base / "verification"
    frozen = _frozen_evidence() / "verification"
    shutil.copytree(frozen / "receipts", verification / "receipts")
    raw_rel = Path("l5/raw/RCPT-L5-IV-003/tools.json")
    (verification / raw_rel).parent.mkdir(parents=True)
    shutil.copyfile(frozen / raw_rel, verification / raw_rel)
    report = _read_json(frozen / "verification-report.json")
    _write_report(verification, report)
    return verification, report


def _write_report(verification: Path, report: dict) -> Path:
    path = verification / "verification-report.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def test_dispositions_negative_verdict_depending_on_existing_test_result_is_flagged(tmp_path):
    verification, report = _copy_disposition_inputs(tmp_path / "fixture")
    chosen = None
    for rid, row in report["rows"].items():
        if isinstance(row, dict) and row.get("verifiedVerdict") not in (None, "UNKNOWN") and "IVR-L6-007" not in json.dumps(row):
            row.setdefault("reasons", []).append("Unexpected corroboration dependency IVR-L6-007")
            chosen = rid
            break
    assert chosen is not None
    report_path = _write_report(verification, report)
    result = dispositions.build_dispositions(report_path)
    assert result["verdict_dependency_count"] == 1
    assert result["summary"]["allClosed"] is False
    assert result["summary"]["closed"] == 3 and result["summary"]["verdictChanges"] == 1
    assert result["summary"]["existingTestResultDependencyCount"] == 1
    assert result["verdictsChanged"] is False
    flagged = {f["id"]: f for f in result["findings"]}
    assert flagged["AF-03"]["closed"] is False
    assert flagged["AF-03"]["classification"] == "flagged"
    assert flagged["AF-03"]["closureStatus"] == "flagged_existing_test_result_dependency"
    assert flagged["AF-03"]["verdict_dependency_count"] == 1
    assert flagged["AF-03"]["flaggedDependencies"][0]["rowId"] == chosen
    assert flagged["AF-03"]["flaggedDependencies"][0]["verifiedVerdict"] == report["rows"][chosen]["verifiedVerdict"]
    assert "IVR-L6-007" in flagged["AF-03"]["flaggedDependencies"][0]["citedExistingTestReceipts"]
    for fid in ("AF-04", "AF-05", "AF-06"):
        assert flagged[fid]["closed"] is True


def test_dispositions_negative_inconsistent_or_absent_counts_fail_closed(tmp_path):
    bad_count, _ = _copy_disposition_inputs(tmp_path / "inconsistent-row-count")
    raw_rel = bad_count / "l5/raw/RCPT-L5-IV-003/tools.json"
    tools = _read_json(raw_rel)
    tools["rowCount"] = tools["rowCount"] + 1
    raw_rel.write_text(json.dumps(tools, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(dispositions.DispositionInputError, match="AF-04.*rowCount"):
        dispositions.build_dispositions(bad_count / "verification-report.json")
    absent, _ = _copy_disposition_inputs(tmp_path / "absent-l5-raw")
    (absent / "l5/raw/RCPT-L5-IV-003/tools.json").unlink()
    with pytest.raises(dispositions.DispositionInputError, match="tools.json"):
        dispositions.build_dispositions(absent / "verification-report.json")
    absent_receipt, _ = _copy_disposition_inputs(tmp_path / "absent-existing-receipt")
    (absent_receipt / "receipts/IVR-L6-007.json").unlink()
    with pytest.raises(dispositions.DispositionInputError, match="AF-03"):
        dispositions.build_dispositions(absent_receipt / "verification-report.json")
    with pytest.raises(dispositions.DispositionInputError):
        dispositions.build_dispositions(tmp_path / "does-not-exist" / "verification-report.json")

# Shared CLI commands and lazy boundary wiring
def test_cli_dispositions_audit_archive_and_lazy_boundary_parsing(fresh_root, tmp_path):
    out = tmp_path / "dispositions.json"
    disp = _run_cli("dispositions", "--out", str(out))
    assert disp.returncode == 0, disp.stdout + disp.stderr
    summary = json.loads(disp.stdout)
    assert summary["ok"] is True and summary["verdict_dependency_count"] == 0
    assert summary["closedFindingIds"] == ["AF-03", "AF-04", "AF-05", "AF-06"]
    assert summary["summary"]["allClosed"] is True and summary["summary"]["allVerifiedNotADefect"] is True
    written = _read_json(out)
    assert written["verdict_dependency_count"] == 0
    assert written["summary"]["closed"] == 4 and written["summary"]["verdictChanges"] == 0
    audited = _run_cli("audit", "--root", str(fresh_root), "--require-pass")
    assert audited.returncode == 0, audited.stdout + audited.stderr
    audit_payload = json.loads(audited.stdout)
    assert audit_payload["pass"] is True and audit_payload["schema_errors"] == 0 and audit_payload["receiptsAudited"] == 68
    archive_proc = _run_cli("archive", "--verify", str(fresh_root))
    assert archive_proc.returncode == 0, archive_proc.stdout + archive_proc.stderr
    archive_payload = json.loads(archive_proc.stdout)
    assert archive_payload["archive_verify"] is True and archive_payload["errors"] == []
    assert archive_payload["receiptReferenceCount"] == 68
    parser = cli.build_parser()
    commands = parser._subparsers._group_actions[0].choices
    assert set(commands) == {"generate", "audit", "archive", "dispositions", "verify-closure", "probe-fork", "boundaries"}
    shared = tmp_path / "shared-evidence"
    parsed = parser.parse_args(["probe-fork", "--out", str(shared / "af-01-probe")])
    _, root = cli._shared_root(parsed.out)
    assert parsed.command == "probe-fork" and root == shared
    parsed = parser.parse_args(["boundaries", "--out", str(shared / "boundaries")])
    _, root = cli._shared_root(parsed.out)
    assert parsed.command == "boundaries" and root == shared
    parsed = parser.parse_args(["generate", "--out", str(shared)])
    _, root = cli._shared_root(parsed.out)
    assert root == shared


# A31 / verify-closure: strict report schema, final-code binding, runtime root and frozen rehash
def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _tree_snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), stat.S_IMODE(p.stat().st_mode))
            for p in sorted(root.rglob("*")) if p.is_file()}


def _make_closure_report(root: Path) -> dict:
    audit_sha = hashlib.sha256((root / "audit.json").read_bytes()).hexdigest()
    rows = [{"closureId": cid, "status": status, "actionIds": list(actions), "scope": "Synthetic verifier fixture row", "closureEvidence": "Synthetic verifier fixture evidence"}
            for cid, (status, actions) in verify_closure.EXPECTED_REGISTER.items()]
    receipt_refs = ["EV-L1-001", "EV-BOUND-F04", "EV-RUNTIME-F01-ARMS"]
    actions_out = []
    for index, aid in enumerate(verify_closure.ACTION_IDS):
        actions_out.append({
            "actionId": aid, "status": "verified", "summary": "Synthetic verified action fixture covering " + aid,
            "evidenceRefs": [{"kind": "receipt", "id": receipt_refs[index % len(receipt_refs)]},
                             {"kind": "artifact", "path": "tools/parity_evidence/verify_closure.py"}],
            "commands": [{"argv": ["python3", "-B", "-m", "pytest", "-q", "python/tests/test_parity_evidence.py"],
                          "cwd": ".", "exitCode": 0, "summary": "Synthetic observed exit zero for verifier fixture"}],
        })
    mappings = [{"rowId": rid, "closureRowId": primary, "relatedRowIds": list(related)}
                for rid, (primary, related) in verify_closure.EXPECTED_VERDICT_MAPPINGS.items()]
    return {"closureReportSchemaVersion": 1, "kind": verify_closure.REPORT_KIND,
            "generatedAtUtc": receipts._now(), "evidenceAuditSha256": audit_sha,
            "closure_open_items": 0, "closure_rows_total": len(rows), "closure_rows": rows,
            "actions": actions_out, "frozenVerdictMappings": mappings}


@pytest.fixture(scope="module")
def closure_candidate(tmp_path_factory, fresh_root) -> dict:
    """Synthetic closure fixture on an isolated copy: 68 owned + seven additive + two runtime receipts."""
    base = tmp_path_factory.mktemp("closure-candidate")
    root = base / "evidence"
    shutil.copytree(fresh_root, root)
    template = _receipt(root, "EV-L1-001")
    source_script = root / "archive" / "scripts" / template["script"]["sha256"]
    for rid in verify_closure.BOUNDARY_ADDITIVE_IDS:
        rec = copy.deepcopy(template)
        rec["receiptId"] = rid
        rec["lane"] = "BOUNDARIES"
        rec["supersedes"] = None
        for key in ("sourceTreeSha256", "sourceTreeFileCount", "sourceTreeScope", "sourceTreeStatusEntryCount"):
            rec["baseline"].pop(key, None)
        _write_json(root / "receipts" / (rid + ".json"), rec)
    runtime = root / verify_closure.RUNTIME_ROOT
    for rid in verify_closure.RUNTIME_RECEIPT_IDS:
        rec = copy.deepcopy(template)
        rec["receiptId"] = rid
        rec["lane"] = "runtime-witnesses"
        rec["supersedes"] = None
        raw_bytes = (root / "raw" / "EV-L1-001" / "runner-stdout.txt").read_bytes()
        raw_rel = "raw/" + rid + "/stdout.txt"
        raw_path = runtime / raw_rel
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(raw_bytes)
        rec["rawArtifacts"] = [{"path": raw_rel, "bytes": len(raw_bytes), "sha256": hashlib.sha256(raw_bytes).hexdigest()}]
        rec["script"] = archive.archive_script(source_script, runtime)
        _write_json(runtime / "receipts" / (rid + ".json"), rec)
    runtime_audit = receipts.audit_receipts(runtime)
    assert runtime_audit["pass"] is True and runtime_audit["errors"] == [] and runtime_audit["receiptsAudited"] == 2
    receipts._atomic_json(runtime / "audit.json", runtime_audit)
    manifest = receipts.refresh_manifest_inventory(root)
    assert manifest["ownedReceiptCount"] == 68 and manifest["additiveReceiptCount"] == 7 and manifest["totalReceiptCount"] == 75
    assert manifest["separateEvidenceRoots"][0]["inventory"]["present"] is True
    assert manifest["separateEvidenceRoots"][0]["missingExpectedReceiptIds"] == []
    top_audit = receipts.audit_receipts(root)
    assert top_audit["pass"] is True and top_audit["errors"] == [] and top_audit["manifestErrors"] == []
    assert top_audit["receiptsAudited"] == 75 and top_audit["auditedOwnedCount"] == 68 and top_audit["auditedAdditiveCount"] == 7
    receipts._atomic_json(root / "audit.json", top_audit)
    report = _make_closure_report(root)
    report_path = base / "closure-report.json"
    _write_json(report_path, report)
    return {"root": root, "report": report, "reportPath": report_path}


def test_verify_closure_positive_readonly_schema_actions_bindings_and_frozen(closure_candidate, tmp_path):
    root, report = closure_candidate["root"], closure_candidate["report"]
    before = _tree_snapshot(root)
    result = verify_closure.verify_closure(root, closure_candidate["reportPath"])
    assert result["pass"] is True and result["ok"] is True and result["readOnly"] is True, result["errors"][:12]
    assert result["errors"] == [] and result["report_schema_errors"] == []
    assert result["report_schema_pass"] is True and result["schema_audit_pass"] is True and result["action_checks_passed"] is True
    assert result["receipts_final_code_hashes_match"] is True
    assert result["closure_open_items"] == 0 and result["closure_rows_total"] == 41
    assert result["closure_rows_checked"] == 41 and result["closure_rows_passed"] == 41
    assert result["closure_status_counts"] == {"closed_fixed": 32, "closed_verified_not_a_defect": 4, "closed_documented_external_limit": 5}
    assert len(verify_closure.EXPECTED_REGISTER) == 41 and len(verify_closure.ACTION_IDS) == 31 and len(verify_closure.EXPECTED_VERDICT_MAPPINGS) == 15
    assert len(result["action_checks"]) == 31 and all(c["pass"] is True and c["status"] == "verified" and c["evidenceRefCount"] == 2 and c["commandCount"] == 1 and c["errors"] == [] for c in result["action_checks"])
    evidence = result["evidenceAudit"]
    assert evidence["pass"] is True and evidence["schemaErrors"] == 0 and evidence["warningCount"] == 0 and evidence["warningsDispositioned"] is True
    assert evidence["receiptsAudited"] == 75 and evidence["auditedOwnedCount"] == 68 and evidence["auditedAdditiveCount"] == 7
    assert evidence["savedMatchesFresh"] is True
    assert sum(evidence["comparisonResults"].values()) == 75
    assert set(evidence["comparisonResults"]) <= {"match", "divergence"}
    assert evidence["archive"]["archive_verify"] is True and evidence["archive"]["receiptReferenceCount"] == 75 and evidence["archive"]["errors"] == 0
    runtime = result["runtimeWitnesses"]
    assert runtime["present"] is True and runtime["receiptIds"] == sorted(verify_closure.RUNTIME_RECEIPT_IDS)
    assert runtime["audit"]["pass"] is True and runtime["audit"]["matchesFresh"] is True and runtime["audit"]["receiptsAudited"] == 2
    assert runtime["archive"]["archive_verify"] is True and runtime["archive"]["receiptReferenceCount"] == 2 and runtime["archive"]["errors"] == 0
    final = result["finalCode"]
    fp = receipts.source_tree_fingerprint(ROOT)
    assert final["sourceTreeSha256"] == fp["sha256"] and final["sourceTreeFileCount"] == fp["fileCount"]
    assert final["sourceTreeScope"]["excludedPaths"] == ["docs/review/dsh-behavioral-parity-remediation-closure.md", "docs/review/dsh-behavioral-parity-remediation-closure.json"]
    assert final["receiptsBoundToFinalSourceCount"] == 70 and len(final["receiptsBoundToFinalSource"]) == 70
    assert final["additiveReceiptsWithoutSourceFingerprint"] == sorted(verify_closure.BOUNDARY_ADDITIVE_IDS) and final["additiveReceiptsWithoutSourceFingerprintCount"] == 7
    assert final["staleReceipts"] == [] and final["manifestBaselineMatchesFinalSource"] is True
    assert "not by a per-receipt final-source digest" in final["boundaryBindingDisclosure"]
    live_host = receipts.host_identity()
    assert result["receipts_final_host_matches_actual"] is True and result["host_binding_pass"] is True
    assert result["hostBinding"]["liveHost"] == live_host and result["hostBinding"]["recordedManifestHost"] == live_host
    assert result["hostBinding"]["manifestMatchesActualHost"] is True
    assert result["hostBinding"]["receiptsBoundToActualHostCount"] == 70 and result["hostBinding"]["staleHostReceipts"] == []
    manifest = _read_json(root / "manifest.json")
    assert manifest["baseline"]["hostArtifact"] == live_host and manifest["baseline"]["hostVersion"] == live_host["version"]
    assert live_host["asarSha256"] is None or (len(live_host["asarSha256"]) == 64 and live_host["asarBytes"] > 0)
    frozen = result["frozenChecked"]
    assert result["frozen_mismatches"] == 0 and result["frozenMismatches"] == []
    assert frozen["rawArtifactsDeclared"] == frozen["rawArtifactsVerified"] == 282
    assert frozen["rawBytesDeclared"] == frozen["rawBytesVerified"] == 3362876
    assert frozen["receiptFilesDeclared"] == frozen["receiptFilesVerified"] == 63
    assert len(frozen["pinnedArtifacts"]) == 3 and all(x["ok"] is True for x in frozen["pinnedArtifacts"])
    assert result["reportSha256"] == hashlib.sha256(closure_candidate["reportPath"].read_bytes()).hexdigest()
    assert result["evidenceAuditSha256"] == hashlib.sha256((root / "audit.json").read_bytes()).hexdigest()
    assert _tree_snapshot(root) == before  # verifier never refreshes manifest, rewrites receipts or touches archive modes
    out = tmp_path / "closure-verification.json"
    proc = _run_cli("verify-closure", "--evidence", str(root), "--report", str(closure_candidate["reportPath"]), "--out", str(out))
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    payload = json.loads(proc.stdout)
    assert payload["pass"] is True and payload["readOnly"] is True and payload["closure_open_items"] == 0
    assert _read_json(out)["pass"] is True and _tree_snapshot(root) == before


def _replace_recorded_host(root: Path, replacement: dict | None) -> None:
    """Synthetic fixture only: consistently replace host identity in an isolated evidence copy."""
    manifest = _read_json(root / "manifest.json")
    if replacement is None:
        manifest["baseline"].pop("hostArtifact", None)
    else:
        manifest["baseline"]["hostArtifact"] = copy.deepcopy(replacement)
        manifest["baseline"]["hostVersion"] = replacement["version"]
    _write_json(root / "manifest.json", manifest)
    for receipt_path in sorted((root / "receipts").glob("EV-*.json")):
        if receipt_path.stem in verify_closure.BOUNDARY_ADDITIVE_IDS:
            continue
        rec = _read_json(receipt_path)
        if replacement is None:
            rec["baseline"].pop("hostArtifact", None)
        else:
            rec["baseline"]["hostArtifact"] = copy.deepcopy(replacement)
            rec["baseline"]["hostVersion"] = replacement["version"]
        _write_json(receipt_path, rec)
        rewritten = receipt_path.read_bytes()
        manifest["receipts"][receipt_path.stem]["sha256"] = hashlib.sha256(rewritten).hexdigest()
        manifest["receipts"][receipt_path.stem]["bytes"] = len(rewritten)
    _write_json(root / "manifest.json", manifest)
    runtime = root / verify_closure.RUNTIME_ROOT
    for rid in verify_closure.RUNTIME_RECEIPT_IDS:
        receipt_path = runtime / "receipts" / (rid + ".json")
        rec = _read_json(receipt_path)
        if replacement is None:
            rec["baseline"].pop("hostArtifact", None)
        else:
            rec["baseline"]["hostArtifact"] = copy.deepcopy(replacement)
            rec["baseline"]["hostVersion"] = replacement["version"]
        _write_json(receipt_path, rec)
    receipts.refresh_manifest_inventory(root)
    runtime_audit = receipts.audit_receipts(runtime)
    assert runtime_audit["pass"] is True and runtime_audit["errors"] == [], runtime_audit.get("errors")
    receipts._atomic_json(runtime / "audit.json", runtime_audit)
    receipts.refresh_manifest_inventory(root)
    top_audit = receipts.audit_receipts(root)
    assert top_audit["pass"] is True and top_audit["errors"] == [] and top_audit["manifestErrors"] == [], top_audit.get("errors")
    receipts._atomic_json(root / "audit.json", top_audit)


def test_verify_closure_rejects_same_version_different_host_asar_and_missing_artifact(closure_candidate, tmp_path):
    root = tmp_path / "host-mismatch-evidence"
    shutil.copytree(closure_candidate["root"], root)
    live_host = receipts.host_identity()
    stale_host = copy.deepcopy(live_host)
    stale_host["asarSha256"] = "0" * 64  # deliberately retain the matching version string
    _replace_recorded_host(root, stale_host)
    report_path = tmp_path / "host-mismatch-report.json"
    _write_json(report_path, _make_closure_report(root))
    result = verify_closure.verify_closure(root, report_path)
    assert result["pass"] is False and result["ok"] is False
    assert result["schema_audit_pass"] is True and result["receipts_final_code_hashes_match"] is True
    assert result["receipts_final_host_matches_actual"] is False and result["host_binding_pass"] is False
    assert {"final_code_manifest_host_mismatch", "receipt_final_host_mismatch"} <= _codes(result["errors"])
    binding = result["hostBinding"]
    assert binding["liveHost"] == live_host and binding["manifestMatchesActualHost"] is False
    assert binding["recordedManifestHost"]["version"] == live_host["version"]
    assert binding["recordedManifestHost"]["asarSha256"] == "0" * 64
    assert binding["receiptsBoundToActualHostCount"] == 0 and len(binding["staleHostReceipts"]) == 70
    assert {x["family"] for x in binding["staleHostReceipts"]} == {"owned_evidence_core", "runtime_witness"}
    proc = _run_cli("verify-closure", "--evidence", str(root), "--report", str(report_path))
    assert proc.returncode == 1 and json.loads(proc.stdout)["receipts_final_host_matches_actual"] is False
    # A baseline that omits the artifact cannot silently pass either. Remove only
    # hostArtifact from manifest plus both bound families; keep the version string.
    missing_root = tmp_path / "host-missing-evidence"
    shutil.copytree(closure_candidate["root"], missing_root)
    _replace_recorded_host(missing_root, None)
    missing_report = tmp_path / "host-missing-report.json"
    _write_json(missing_report, _make_closure_report(missing_root))
    missing_result = verify_closure.verify_closure(missing_root, missing_report)
    assert missing_result["pass"] is False and missing_result["schema_audit_pass"] is True
    assert missing_result["receipts_final_code_hashes_match"] is True
    assert missing_result["receipts_final_host_matches_actual"] is False and missing_result["host_binding_pass"] is False
    assert {"final_code_manifest_host_mismatch", "receipt_final_host_mismatch"} <= _codes(missing_result["errors"])
    assert missing_result["hostBinding"]["recordedManifestHost"] is None
    assert missing_result["hostBinding"]["receiptsBoundToActualHostCount"] == 0 and len(missing_result["hostBinding"]["staleHostReceipts"]) == 70


def test_verify_closure_negative_report_statuses_actions_evidence_and_mappings(closure_candidate, tmp_path):
    root = closure_candidate["root"]
    cases = []
    def case(name, expected, mutate):
        r = copy.deepcopy(closure_candidate["report"])
        mutate(r)
        cases.append((name, expected, r))
    case("forbidden-status", "closure_row_invalid_status", lambda r: r["closure_rows"][0].__setitem__("status", "open"))
    case("wrong-allowed-status", "closure_row_status_mismatch", lambda r: r["closure_rows"][16].__setitem__("status", "closed_fixed"))
    case("unverified-action", "action_status_not_verified", lambda r: r["actions"][0].__setitem__("status", "claimed"))
    case("nonzero-command", "action_command_exit_nonzero", lambda r: r["actions"][1]["commands"][0].__setitem__("exitCode", 1))
    case("missing-artifact", "action_evidence_artifact_missing", lambda r: r["actions"][2]["evidenceRefs"].__setitem__(slice(None), [{"kind": "artifact", "path": "tools/parity_evidence/definitely-absent.json"}]))
    case("unknown-receipt", "action_evidence_receipt_unknown", lambda r: r["actions"][3]["evidenceRefs"].__setitem__(slice(None), [{"kind": "receipt", "id": "EV-NOT-A-RECEIPT"}]))
    case("audit-hash", "report_evidence_audit_hash_mismatch", lambda r: r.__setitem__("evidenceAuditSha256", "0" * 64))
    case("open-items", "report_closure_open_items", lambda r: r.__setitem__("closure_open_items", 1))
    case("missing-action", "action_missing", lambda r: r["actions"].pop())
    case("empty-evidence-refs", "action_evidence_refs_missing", lambda r: r["actions"][4].__setitem__("evidenceRefs", []))
    case("empty-commands", "action_commands_missing", lambda r: r["actions"][5].__setitem__("commands", []))
    case("missing-closure-row", "closure_row_missing", lambda r: r["closure_rows"].pop())
    case("mapping-primary", "frozen_mapping_closure_row", lambda r: r["frozenVerdictMappings"][0].__setitem__("closureRowId", "F-02"))
    case("mapping-absent", "frozen_mapping_missing_row", lambda r: r["frozenVerdictMappings"].pop())
    case("unknown-top-key", "report_unknown_keys", lambda r: r.__setitem__("unexpectedExtra", True))
    for index, (name, expected, report) in enumerate(cases):
        path = tmp_path / ("mutated-report-%02d.json" % index)
        _write_json(path, report)
        result = verify_closure.verify_closure(root, path)
        assert result["pass"] is False and result["report_schema_pass"] is False, name
        assert expected in _codes(result["errors"]), (name, expected, _codes(result["errors"]))
        if name in {"unverified-action", "nonzero-command", "missing-artifact", "unknown-receipt", "missing-action", "empty-evidence-refs", "empty-commands"}:
            assert result["action_checks_passed"] is False, name


def test_verify_closure_negative_tampered_receipt_hash_and_stale_code_fail(closure_candidate, tmp_path):
    root, report_path = closure_candidate["root"], closure_candidate["reportPath"]
    tampered = tmp_path / "tampered-evidence"
    shutil.copytree(root, tampered)
    target = tampered / "receipts" / "EV-L1-002.json"
    target.write_bytes(target.read_bytes() + b" ")
    result = verify_closure.verify_closure(tampered, report_path)
    assert result["pass"] is False and result["schema_audit_pass"] is False
    assert _codes(result["errors"]) & {"evidence_fresh_audit_failed", "evidence_saved_audit_stale_or_tampered"}
    assert result["evidenceAudit"]["savedMatchesFresh"] is False
    stale = tmp_path / "stale-code-evidence"
    shutil.copytree(root, stale)
    manifest = _read_json(stale / "manifest.json")
    manifest["baseline"]["sourceTreeSha256"] = "0" * 64
    _write_json(stale / "manifest.json", manifest)
    result2 = verify_closure.verify_closure(stale, report_path)
    assert result2["pass"] is False and result2["receipts_final_code_hashes_match"] is False
    assert "final_code_manifest_stale" in _codes(result2["errors"])
    assert len(result2["finalCode"]["staleReceipts"]) == 68 and result2["finalCode"]["manifestBaselineMatchesFinalSource"] is False
    proc = _run_cli("verify-closure", "--evidence", str(stale), "--report", str(report_path))
    assert proc.returncode == 1 and json.loads(proc.stdout)["pass"] is False


def test_verify_closure_negative_frozen_pinned_and_raw_mutation_detected(closure_candidate, tmp_path):
    real_evidence = _frozen_evidence()
    analysis_root = real_evidence.parents[2]
    fake_frozen = tmp_path / "frozen-analysis-copy"
    shutil.copytree(real_evidence / "verification", fake_frozen / verify_closure.FROZEN_VERIFICATION_PREFIX)
    for rel in verify_closure.FROZEN_PINS:
        if rel.startswith(verify_closure.FROZEN_VERIFICATION_PREFIX + "/"):
            continue
        destination = fake_frozen / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(analysis_root / rel, destination)
    report = _read_json(real_evidence / "verification" / "verification-report.json")
    rid = next(iter(report["receipts"]))
    raw_rel = next(iter(report["receipts"][rid]["rawArtifactHashes"]))
    raw_path = fake_frozen / verify_closure.FROZEN_VERIFICATION_PREFIX / raw_rel
    original_raw = raw_path.read_bytes()
    os.chmod(raw_path, 0o644)
    raw_path.write_bytes(bytes([original_raw[0] ^ 1]) + original_raw[1:])
    raw_result = verify_closure.verify_closure(closure_candidate["root"], closure_candidate["reportPath"], frozen_root=fake_frozen)
    assert raw_result["pass"] is False and raw_result["frozen_mismatches"] >= 1
    assert any(m["kind"] == "frozen_raw_artifact_mismatch" and m["path"] == raw_rel for m in raw_result["frozenMismatches"])
    assert raw_result["schema_audit_pass"] is True and raw_result["receipts_final_code_hashes_match"] is True
    assert "frozen_artifact_mismatch" in _codes(raw_result["errors"])
    raw_path.write_bytes(original_raw)  # restore only the raw fixture; now mutate a pinned frozen artifact
    md_rel = next(rel for rel in verify_closure.FROZEN_PINS if rel.endswith(".md"))
    md_path = fake_frozen / md_rel
    original_md = md_path.read_bytes()
    os.chmod(md_path, 0o644)
    md_path.write_bytes(original_md + b"\n")
    pinned_result = verify_closure.verify_closure(closure_candidate["root"], closure_candidate["reportPath"], frozen_root=fake_frozen)
    assert pinned_result["pass"] is False and pinned_result["frozen_mismatches"] >= 1
    assert any(m["kind"] == "pinned_frozen_artifact" and m["path"] == md_rel for m in pinned_result["frozenMismatches"])
    assert any(x["path"] == md_rel and x["ok"] is False for x in pinned_result["frozenChecked"]["pinnedArtifacts"])

def test_baseline_pact_version_derives_from_canonical_pin():
    from pact_harness.vendor import load_pin
    pin = load_pin(ROOT)
    baseline = receipts._baseline(ROOT)
    assert baseline["pactVersion"] == pin.pact_version == "4.9.12"


def test_baseline_pact_version_tracks_pin_not_hardcoded(monkeypatch):
    import pact_harness.vendor as vendor
    seen = []

    def fake_load_pin(harness_root):
        seen.append(Path(harness_root))
        return SimpleNamespace(pact_version="9.9.9-test")

    monkeypatch.setattr(vendor, "load_pin", fake_load_pin)
    monkeypatch.setattr(receipts, "host_identity", lambda: {"version": "stub"})
    baseline = receipts._baseline(ROOT, fingerprint={"sha256": "0" * 64, "fileCount": 0, "scope": {}})
    assert baseline["pactVersion"] == "9.9.9-test"
    assert seen == [ROOT]


def test_boundary_receipt_oracle_version_derives_from_baseline():
    common = boundaries._receipt_common(
        ROOT, ROOT, {"pactVersion": "9.9.9-test"}, "2026-01-01T00:00:00Z", "2026-01-01T00:00:01Z",
        script={}, commands=[], state_diff={}, raw_artifacts=[], sanitization={},
    )
    assert common["oracle"]["pinnedHooks"] == "content-hashed vendored PACT 9.9.9-test hooks"
    assert "4.9.5" not in "\n".join(common["oracle"].values())


def test_fresh_evidence_tooling_emits_no_stale_v495_pin_label():
    for rel in ("tools/parity_evidence/receipts.py", "tools/parity_evidence/boundaries.py",
                "tools/parity_evidence/host_contract_probe.mjs"):
        source = (ROOT / rel).read_text(encoding="utf-8")
        assert "4.9.5" not in source, f"stale hardcoded pin label in fresh tooling: {rel}"


def test_fingerprint_excludes_only_generated_closure_outputs_and_tracks_real_edits(tmp_path):
    repo = tmp_path / "fingerprint-fixture-repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True, timeout=30)
    source = repo / "src.txt"
    source.write_text("measured source one\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "src.txt"], check=True, capture_output=True, timeout=30)
    baseline = receipts.source_tree_fingerprint(repo)
    assert baseline["fileCount"] == 1 and [f["path"] for f in baseline["files"]] == ["src.txt"]
    expected_exclusions = ["docs/review/dsh-behavioral-parity-remediation-closure.md", "docs/review/dsh-behavioral-parity-remediation-closure.json"]
    assert baseline["scope"]["excludedPaths"] == expected_exclusions
    # Generated root deliverables, their E-namespace source report and raw outputs are not source.
    for rel in expected_exclusions + ["docs/review/dsh-parity-remediation-2026-12-17/closure-report.json",
                                      "docs/review/dsh-parity-remediation-2026-12-17/evidence/raw/example.txt"]:
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("generated closure output " + rel + "\n", encoding="utf-8")
    after_generated = receipts.source_tree_fingerprint(repo)
    assert after_generated["sha256"] == baseline["sha256"]
    assert after_generated["fileCount"] == baseline["fileCount"] == 1 and after_generated["files"] == baseline["files"]
    # A shorter lookalike filename is not authorized for exclusion and changes source identity.
    shorter = repo / "docs/review/dsh-parity-remediation-closure.md"
    shorter.write_text("not one of the two exact generated deliverables\n", encoding="utf-8")
    # Force-add the deliberately unauthorized lookalike so ambient git ignore rules cannot hide it.
    subprocess.run(["git", "-C", str(repo), "add", "-f", "docs/review/dsh-parity-remediation-closure.md"], check=True, capture_output=True, timeout=30)
    with_shorter = receipts.source_tree_fingerprint(repo)
    assert with_shorter["sha256"] != baseline["sha256"]
    assert "docs/review/dsh-parity-remediation-closure.md" in [f["path"] for f in with_shorter["files"]]
    subprocess.run(["git", "-C", str(repo), "rm", "--cached", "-q", "docs/review/dsh-parity-remediation-closure.md"], check=True, capture_output=True, timeout=30)
    shorter.unlink()
    assert receipts.source_tree_fingerprint(repo)["sha256"] == baseline["sha256"]
    # Editing a real source file changes the digest even while generated outputs remain excluded.
    source.write_text("measured source two\n", encoding="utf-8")
    edited = receipts.source_tree_fingerprint(repo)
    assert edited["sha256"] != baseline["sha256"] and edited["sha256"] != after_generated["sha256"]
    assert edited["fileCount"] == 1 and edited["files"][0]["path"] == "src.txt"
    assert edited["files"][0]["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()


def test_verify_closure_documents_exact_report_contract_in_help_and_module_docstring():
    proc = _run_cli("verify-closure", "--help")
    assert proc.returncode == 0, proc.stderr
    for token in ("closureReportSchemaVersion", "kind", "generatedAtUtc", "evidenceAuditSha256", "closure_open_items",
                  "closure_rows_total", "closure_rows", "actions", "frozenVerdictMappings", "evidenceRefs", "receipt", "artifact",
                  "argv", "cwd", "exitCode", "summary", "status", "verified", "closed_fixed", "closed_verified_not_a_defect",
                  "closed_documented_external_limit", "Read-only"):
        assert token in proc.stdout, token
    assert verify_closure.REPORT_HELP in proc.stdout
    doc = verify_closure.__doc__ or ""
    for phrase in ("exactly these nine keys", "closureReportSchemaVersion", "evidenceAuditSha256", "closure_open_items",
                   "closure_rows_total", "closure_rows", "actions", "A01..A31", "frozenVerdictMappings", "closed_fixed",
                   "closed_verified_not_a_defect", "closed_documented_external_limit", "Any other label", "strict integer 0",
                   "non-empty list", "existing regular", "Read-only", "Process exit is 0 only for pass true"):
        assert phrase in doc, phrase


def _git_fixture(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
    return proc.stdout.strip()


def _fingerprint_record(fingerprint: dict, relative_path: str) -> dict:
    return next(item for item in fingerprint["files"] if item["path"] == relative_path)


def _seed_fingerprint_repo(repo: Path) -> None:
    """Create a disposable committed repo with nonexec and executable sources."""
    repo.mkdir(parents=True)
    _git_fixture(repo, "init", "-q")
    _git_fixture(repo, "config", "user.email", "evidence-core-fixture@example.invalid")
    _git_fixture(repo, "config", "user.name", "Evidence Core Fixture")
    _git_fixture(repo, "config", "commit.gpgsign", "false")
    (repo / "plain.txt").write_text("nonexec source bytes\n", encoding="utf-8")
    nested = repo / "src" / "nested.py"
    nested.parent.mkdir()
    nested.write_text("VALUE = 'nonexec nested source'\n", encoding="utf-8")
    launcher = repo / "run.sh"
    launcher.write_text("#!/bin/sh\nprintf '%s\\n' executable-source\n", encoding="utf-8")
    launcher.chmod(0o755)
    _git_fixture(repo, "add", "-A")
    _git_fixture(repo, "commit", "-q", "-m", "fingerprint mode fixture")


def test_source_fingerprint_canonicalizes_regular_file_modes_without_hiding_owner_exec_changes(tmp_path):
    repo = tmp_path / "regular-mode-fixture"
    _seed_fingerprint_repo(repo)
    plain, nested, launcher = repo / "plain.txt", repo / "src" / "nested.py", repo / "run.sh"
    index = _git_fixture(repo, "ls-files", "-s", "plain.txt", "src/nested.py", "run.sh")
    assert "100644 " in index and index.count("100755 ") == 1
    baseline = receipts.source_tree_fingerprint(repo)
    assert baseline["fileCount"] == 3
    for rel in ("plain.txt", "src/nested.py"):
        record = _fingerprint_record(baseline, rel)
        assert (record["kind"], record["mode"]) == ("file", "100644")
    assert (_fingerprint_record(baseline, "run.sh")["kind"], _fingerprint_record(baseline, "run.sh")["mode"]) == ("file", "100755")
    assert "100755 iff S_IXUSR else 100644" in baseline["scope"]["algorithm"]

    # Nonexec read/write layouts (including the restricted 0600 and 0444 modes
    # observed in clean versus official worktrees) identify the same source bytes.
    for layout in (0o600, 0o640, 0o444, 0o400, 0o664, 0o666):
        plain.chmod(layout)
        observed = receipts.source_tree_fingerprint(repo)
        assert observed["sha256"] == baseline["sha256"], oct(layout)
        assert observed["files"] == baseline["files"], oct(layout)
    # Git does not treat group/other execute as an executable tree entry.
    plain.chmod(0o655)
    group_exec = receipts.source_tree_fingerprint(repo)
    assert _fingerprint_record(group_exec, "plain.txt")["mode"] == "100644"
    assert group_exec["sha256"] == baseline["sha256"]
    # An owner-execute toggle is meaningful even though other read/write/execute
    # bits are deliberately outside the canonical regular-file identity.
    plain.chmod(0o700)
    promoted = receipts.source_tree_fingerprint(repo)
    assert _fingerprint_record(promoted, "plain.txt")["mode"] == "100755"
    assert promoted["sha256"] != baseline["sha256"]
    plain.chmod(0o744)
    promoted_layout = receipts.source_tree_fingerprint(repo)
    assert promoted_layout["sha256"] == promoted["sha256"] and promoted_layout["files"] == promoted["files"]
    # Removing the owner-execute bit from a tracked executable is also meaningful.
    launcher.chmod(0o644)
    demoted = receipts.source_tree_fingerprint(repo)
    assert _fingerprint_record(demoted, "run.sh")["mode"] == "100644"
    assert demoted["sha256"] != baseline["sha256"]
    plain.chmod(0o644)
    launcher.chmod(0o700)
    restored = receipts.source_tree_fingerprint(repo)
    assert restored["sha256"] == baseline["sha256"] and restored["files"] == baseline["files"]
    # Content remains bound even for executable-class files.
    assert _fingerprint_record(restored, "run.sh")["sha256"] == hashlib.sha256(launcher.read_bytes()).hexdigest()
    assert _fingerprint_record(restored, "src/nested.py")["sha256"] == hashlib.sha256(nested.read_bytes()).hexdigest()


def test_source_fingerprint_matches_clean_checkouts_created_under_different_umasks(tmp_path):
    seed = tmp_path / "checkout-seed"
    _seed_fingerprint_repo(seed)
    source = receipts.source_tree_fingerprint(seed)
    clones = {}
    for mask in ("022", "077"):
        dest = tmp_path / ("clean-checkout-" + mask)
        proc = subprocess.run(["/bin/sh", "-c", 'umask "$1"; exec git clone -q --no-hardlinks "$2" "$3"',
                               "sh", mask, str(seed), str(dest)], text=True, capture_output=True, timeout=60)
        assert proc.returncode == 0, proc.stderr
        clones[mask] = dest
    # Real clean checkouts: umask changes raw nonexec rw and executable rwx modes.
    assert stat.S_IMODE((clones["022"] / "plain.txt").lstat().st_mode) == 0o644
    assert stat.S_IMODE((clones["077"] / "plain.txt").lstat().st_mode) == 0o600
    assert stat.S_IMODE((clones["022"] / "run.sh").lstat().st_mode) == 0o755
    assert stat.S_IMODE((clones["077"] / "run.sh").lstat().st_mode) == 0o700
    for dest in clones.values():
        observed = receipts.source_tree_fingerprint(dest)
        assert observed["sha256"] == source["sha256"]
        assert observed["files"] == source["files"]
        assert observed["fileCount"] == source["fileCount"] == 3
        assert _fingerprint_record(observed, "plain.txt")["mode"] == "100644"
        assert _fingerprint_record(observed, "run.sh")["mode"] == "100755"


def test_source_fingerprint_preserves_nonregular_and_absent_records_verbatim(tmp_path):
    repo = tmp_path / "nonregular-mode-fixture"
    repo.mkdir()
    _git_fixture(repo, "init", "-q")
    _git_fixture(repo, "config", "user.email", "evidence-core-fixture@example.invalid")
    _git_fixture(repo, "config", "user.name", "Evidence Core Fixture")
    _git_fixture(repo, "config", "commit.gpgsign", "false")
    (repo / "plain.txt").write_text("regular baseline\n", encoding="utf-8")
    removed = repo / "removed.txt"
    removed.write_text("tracked but deleted from the worktree\n", encoding="utf-8")
    link = repo / "current.link"
    link.symlink_to("plain.txt")
    _git_fixture(repo, "add", "-A")
    _git_fixture(repo, "commit", "-q", "-m", "nonregular kind fixture")
    head = _git_fixture(repo, "rev-parse", "HEAD")
    gitlink_dir = repo / "vendor" / "sub"
    gitlink_dir.mkdir(parents=True)
    gitlink_dir.chmod(0o755)
    _git_fixture(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},vendor/sub")
    removed.unlink()
    baseline = receipts.source_tree_fingerprint(repo)
    assert baseline["fileCount"] == 1
    assert [item["path"] for item in baseline["files"]] == ["current.link", "plain.txt", "removed.txt", "vendor/sub"]
    empty_sha = hashlib.sha256(b"").hexdigest()
    assert _fingerprint_record(baseline, "current.link") == {
        "path": "current.link", "kind": "symlink", "mode": oct(stat.S_IMODE(link.lstat().st_mode)),
        "sha256": hashlib.sha256(b"plain.txt").hexdigest()}
    assert _fingerprint_record(baseline, "vendor/sub") == {
        "path": "vendor/sub", "kind": "directory", "mode": oct(stat.S_IMODE(gitlink_dir.lstat().st_mode)), "sha256": empty_sha}
    assert _fingerprint_record(baseline, "removed.txt") == {
        "path": "removed.txt", "kind": "absent", "mode": "absent", "sha256": empty_sha}
    assert _fingerprint_record(baseline, "plain.txt")["mode"] == "100644"
    # A directory/gitlink mode is raw metadata, not regular-file 100644/100755.
    gitlink_dir.chmod(0o700)
    changed_dir_mode = receipts.source_tree_fingerprint(repo)
    assert _fingerprint_record(changed_dir_mode, "vendor/sub")["mode"] == "0o700"
    assert changed_dir_mode["sha256"] != baseline["sha256"]
    gitlink_dir.chmod(0o755)
    assert receipts.source_tree_fingerprint(repo)["sha256"] == baseline["sha256"]


def _synthetic_dirty_capture_repo(repo: Path) -> tuple[str, dict]:
    """Create a real git repo with final source bytes as an uncommitted dirty snapshot at h0."""
    repo.mkdir(parents=True)
    _git_fixture(repo, "init", "-q")
    _git_fixture(repo, "config", "user.email", "evidence-core-fixture@example.invalid")
    _git_fixture(repo, "config", "user.name", "Evidence Core Fixture")
    _git_fixture(repo, "config", "commit.gpgsign", "false")
    artifact = repo / "tools" / "parity_evidence" / "verify_closure.py"
    artifact.parent.mkdir(parents=True)
    artifact.write_text("# prior source snapshot\n", encoding="utf-8")
    _git_fixture(repo, "add", "-A")
    _git_fixture(repo, "commit", "-q", "-m", "base before measured final source")
    recorded_head = _git_fixture(repo, "rev-parse", "HEAD")
    assert len(recorded_head) == 40
    # Final measured bytes exist first only as a dirty tracked edit plus a new untracked file.
    artifact.write_text("# synthetic measured final source\n", encoding="utf-8")
    (repo / "source.txt").write_text("measured final source content\n", encoding="utf-8")
    status = _git_fixture(repo, "status", "--porcelain")
    assert len(status.splitlines()) == 2
    captured = receipts.source_tree_fingerprint(repo)
    assert captured["fileCount"] == 2 and captured["sha256"]
    return recorded_head, captured


def _rebase_closure_candidate(closure_candidate: dict, base: Path, *, worktree: Path, recorded_head: str,
                              fingerprint: dict) -> dict:
    """Clone synthetic evidence and consistently rebind all 68 owned + two runtime baselines.

    This is a verifier unit-test fixture only. It never touches the real evidence root.
    """
    base.mkdir(parents=True)
    root = base / "evidence"
    shutil.copytree(closure_candidate["root"], root)
    manifest = _read_json(root / "manifest.json")
    baseline = copy.deepcopy(manifest["baseline"])
    status = _git_fixture(worktree, "status", "--porcelain")
    baseline.update({
        "worktree": str(worktree.resolve()), "head": recorded_head,
        "sourceTreeDirtyAtRun": bool(status), "sourceTreeStatusEntryCount": len(status.splitlines()) if status else 0,
        "sourceTreeSha256": fingerprint["sha256"], "sourceTreeFileCount": fingerprint["fileCount"],
        "sourceTreeScope": fingerprint["scope"],
    })
    manifest["baseline"] = baseline
    manifest["sourceTreeFiles"] = copy.deepcopy(fingerprint["files"])
    _write_json(root / "manifest.json", manifest)
    for receipt_path in sorted((root / "receipts").glob("EV-*.json")):
        if receipt_path.stem in verify_closure.BOUNDARY_ADDITIVE_IDS:
            continue  # additive boundary receipts intentionally lack per-receipt source fields
        rec = _read_json(receipt_path)
        rec["baseline"] = copy.deepcopy(baseline)
        _write_json(receipt_path, rec)
        rewritten = receipt_path.read_bytes()
        manifest["receipts"][receipt_path.stem]["sha256"] = hashlib.sha256(rewritten).hexdigest()
        manifest["receipts"][receipt_path.stem]["bytes"] = len(rewritten)
    _write_json(root / "manifest.json", manifest)
    runtime = root / verify_closure.RUNTIME_ROOT
    for rid in verify_closure.RUNTIME_RECEIPT_IDS:
        receipt_path = runtime / "receipts" / (rid + ".json")
        rec = _read_json(receipt_path)
        rec["baseline"] = copy.deepcopy(baseline)
        _write_json(receipt_path, rec)
    receipts.refresh_manifest_inventory(root)
    runtime_audit = receipts.audit_receipts(runtime)
    assert runtime_audit["pass"] is True and runtime_audit["errors"] == [] and runtime_audit["manifestErrors"] == [], runtime_audit.get("errors")
    receipts._atomic_json(runtime / "audit.json", runtime_audit)
    receipts.refresh_manifest_inventory(root)
    top_audit = receipts.audit_receipts(root)
    assert top_audit["pass"] is True and top_audit["errors"] == [] and top_audit["manifestErrors"] == [], top_audit.get("errors")
    assert top_audit["receiptsAudited"] == 75 and top_audit["auditedOwnedCount"] == 68 and top_audit["auditedAdditiveCount"] == 7
    receipts._atomic_json(root / "audit.json", top_audit)
    report = copy.deepcopy(closure_candidate["report"])
    report["evidenceAuditSha256"] = hashlib.sha256((root / "audit.json").read_bytes()).hexdigest()
    report_path = base / "closure-report.json"
    _write_json(report_path, report)
    return {"root": root, "reportPath": report_path, "worktree": worktree}


def test_verify_closure_accepts_exact_dirty_capture_and_descendant_commit_with_same_snapshot(closure_candidate, tmp_path):
    frozen_root = _frozen_evidence().parents[2]
    repo = tmp_path / "recorded-dirty-repo"
    captured_head, captured = _synthetic_dirty_capture_repo(repo)
    rebased = _rebase_closure_candidate(closure_candidate, tmp_path / "recorded-at-dirty-capture",
                                        worktree=repo, recorded_head=captured_head, fingerprint=captured)
    root, report_path = rebased["root"], rebased["reportPath"]

    # 1. Exact recorded HEAD (the real dirty-capture case) passes at the recorded content.
    exact = verify_closure.verify_closure(root, report_path, worktree=repo, frozen_root=frozen_root)
    assert exact["pass"] is True and exact["ok"] is True and exact["errors"] == [], exact["errors"][:8]
    final = exact["finalCode"]
    assert final["headRelation"] == "recorded" and final["headAccepted"] is True
    assert final["baselineHead"] == final["currentHead"] == final["head"] == captured_head
    assert final["sourceTreeSha256"] == captured["sha256"] and final["sourceTreeFileCount"] == captured["fileCount"]
    assert final["receiptsBoundToFinalSourceCount"] == 70 and final["staleReceipts"] == []
    assert final["manifestBaselineMatchesFinalSource"] is True and exact["receipts_final_code_hashes_match"] is True
    assert exact["schema_audit_pass"] is True and exact["frozen_mismatches"] == 0

    # 2. Commit exactly those recorded source bytes, advancing HEAD. Identical content remains bound.
    _git_fixture(repo, "add", "-A")
    _git_fixture(repo, "commit", "-q", "-m", "commit recorded final source snapshot")
    committed_head = _git_fixture(repo, "rev-parse", "HEAD")
    assert committed_head != captured_head
    assert receipts.source_tree_fingerprint(repo)["sha256"] == captured["sha256"]
    descendant = verify_closure.verify_closure(root, report_path, worktree=repo, frozen_root=frozen_root)
    assert descendant["pass"] is True and descendant["errors"] == [], descendant["errors"][:8]
    final = descendant["finalCode"]
    assert final["headRelation"] == "descendant_commit" and final["headAccepted"] is True
    assert final["baselineHead"] == captured_head and final["currentHead"] == final["head"] == committed_head
    assert final["sourceTreeSha256"] == captured["sha256"]
    assert final["receiptsBoundToFinalSourceCount"] == 70 and final["staleReceipts"] == []
    assert final["manifestBaselineMatchesFinalSource"] is True and descendant["receipts_final_code_hashes_match"] is True

    # 3. A later final-deliverable commit may add only excluded generated closure outputs and still bind.
    docs = repo / "docs" / "review"
    docs.mkdir(parents=True)
    (docs / "dsh-behavioral-parity-remediation-closure.md").write_text("# synthetic generated closure mirror\n", encoding="utf-8")
    (docs / "dsh-behavioral-parity-remediation-closure.json").write_text("{}\n", encoding="utf-8")
    _git_fixture(repo, "add", "-f", "docs/review/dsh-behavioral-parity-remediation-closure.md",
                 "docs/review/dsh-behavioral-parity-remediation-closure.json")
    _git_fixture(repo, "commit", "-q", "-m", "add excluded generated closure deliverables")
    final_head = _git_fixture(repo, "rev-parse", "HEAD")
    assert final_head != committed_head
    assert receipts.source_tree_fingerprint(repo)["sha256"] == captured["sha256"]
    delivered = verify_closure.verify_closure(root, report_path, worktree=repo, frozen_root=frozen_root)
    assert delivered["pass"] is True and delivered["errors"] == [], delivered["errors"][:8]
    final = delivered["finalCode"]
    assert final["headRelation"] == "descendant_commit" and final["headAccepted"] is True
    assert final["baselineHead"] == captured_head and final["currentHead"] == final_head
    assert final["sourceTreeSha256"] == captured["sha256"] and final["receiptsBoundToFinalSourceCount"] == 70
    proc = _run_cli("verify-closure", "--evidence", str(root), "--report", str(report_path),
                    "--worktree", str(repo), "--frozen-root", str(frozen_root))
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    payload = json.loads(proc.stdout)
    assert payload["pass"] is True and payload["finalCode"]["headRelation"] == "descendant_commit"
    assert payload["finalCode"]["baselineHead"] == captured_head and payload["finalCode"]["currentHead"] == final_head


def test_verify_closure_rejects_diverged_unrelated_unknown_heads_and_stale_descendant_source(closure_candidate, tmp_path):
    frozen_root = _frozen_evidence().parents[2]
    repo = tmp_path / "head-relation-repo"
    captured_head, captured = _synthetic_dirty_capture_repo(repo)
    recorded = _rebase_closure_candidate(closure_candidate, tmp_path / "recorded-at-h0",
                                         worktree=repo, recorded_head=captured_head, fingerprint=captured)
    _git_fixture(repo, "add", "-A")
    _git_fixture(repo, "commit", "-q", "-m", "commit captured snapshot on original branch")
    committed_head = _git_fixture(repo, "rev-parse", "HEAD")
    assert receipts.source_tree_fingerprint(repo)["sha256"] == captured["sha256"]

    # A real sibling commit diverges from the recorded capture commit but carries the same snapshot.
    _git_fixture(repo, "checkout", "-q", "-b", "parallel-snapshot", captured_head)
    _git_fixture(repo, "checkout", "-q", committed_head, "--", "tools/parity_evidence/verify_closure.py", "source.txt")
    _git_fixture(repo, "commit", "-q", "-m", "parallel sibling with identical measured snapshot")
    diverged_head = _git_fixture(repo, "rev-parse", "HEAD")
    assert diverged_head != committed_head
    assert receipts.source_tree_fingerprint(repo)["sha256"] == captured["sha256"]
    rebased_to_committed = _rebase_closure_candidate(closure_candidate, tmp_path / "recorded-at-committed-sibling",
                                                     worktree=repo, recorded_head=committed_head, fingerprint=captured)
    diverged = verify_closure.verify_closure(rebased_to_committed["root"], rebased_to_committed["reportPath"],
                                             worktree=repo, frozen_root=frozen_root)
    assert diverged["pass"] is False and diverged["receipts_final_code_hashes_match"] is False
    final = diverged["finalCode"]
    assert final["headRelation"] == "unrelated_or_diverged" and final["headAccepted"] is False
    assert final["baselineHead"] == committed_head and final["currentHead"] == final["head"] == diverged_head
    assert final["sourceTreeSha256"] == captured["sha256"]  # same content does not forgive diverged ancestry
    assert final["manifestBaselineMatchesFinalSource"] is False
    assert "final_code_manifest_head" in _codes(diverged["errors"]) and "final_code_manifest_stale" not in _codes(diverged["errors"])
    assert final["receiptsBoundToFinalSourceCount"] == 68 and len(final["staleReceipts"]) == 2

    # A root commit with no shared ancestry is real and has identical content, yet recorded h0 is not its ancestor.
    _git_fixture(repo, "checkout", "-q", "--orphan", "unrelated-snapshot")
    _git_fixture(repo, "commit", "-q", "-m", "unrelated root with identical measured snapshot")
    unrelated_head = _git_fixture(repo, "rev-parse", "HEAD")
    assert receipts.source_tree_fingerprint(repo)["sha256"] == captured["sha256"]
    unrelated = verify_closure.verify_closure(recorded["root"], recorded["reportPath"], worktree=repo, frozen_root=frozen_root)
    assert unrelated["pass"] is False and unrelated["receipts_final_code_hashes_match"] is False
    final = unrelated["finalCode"]
    assert final["headRelation"] == "unrelated_or_diverged" and final["headAccepted"] is False
    assert final["baselineHead"] == captured_head and final["currentHead"] == final["head"] == unrelated_head
    assert final["sourceTreeSha256"] == captured["sha256"] and final["manifestBaselineMatchesFinalSource"] is False
    assert "final_code_manifest_head" in _codes(unrelated["errors"]) and "final_code_manifest_stale" not in _codes(unrelated["errors"])
    assert final["receiptsBoundToFinalSourceCount"] == 68 and len(final["staleReceipts"]) == 2

    # A syntactically valid but nonexistent recorded commit is rejected explicitly, never treated as ancestry.
    unknown_root = tmp_path / "unknown-recorded-head"
    shutil.copytree(recorded["root"], unknown_root)
    manifest = _read_json(unknown_root / "manifest.json")
    unknown_commit = "f" * 40
    manifest["baseline"]["head"] = unknown_commit
    _write_json(unknown_root / "manifest.json", manifest)
    unknown = verify_closure.verify_closure(unknown_root, recorded["reportPath"], worktree=repo, frozen_root=frozen_root)
    assert unknown["pass"] is False and unknown["receipts_final_code_hashes_match"] is False
    final = unknown["finalCode"]
    assert final["headRelation"] == "unknown_recorded_head" and final["headAccepted"] is False
    assert final["baselineHead"] == unknown_commit and final["currentHead"] == unrelated_head
    assert "final_code_manifest_head" in _codes(unknown["errors"])
    assert verify_closure._assess_recorded_head(repo, "not-a-commit-hash")["headRelation"] == "invalid_recorded_head"

    # Even a verified descendant fails when final tracked source bytes no longer match the recorded fingerprint.
    _git_fixture(repo, "checkout", "-q", committed_head)  # detached at the captured snapshot commit
    source = repo / "source.txt"
    source.write_text("measured final source content\nunreviewed post-capture source change\n", encoding="utf-8")
    _git_fixture(repo, "add", "-A")
    _git_fixture(repo, "commit", "-q", "-m", "descendant source edit after evidence capture")
    stale_head = _git_fixture(repo, "rev-parse", "HEAD")
    stale_fp = receipts.source_tree_fingerprint(repo)
    assert stale_fp["sha256"] != captured["sha256"]
    stale = verify_closure.verify_closure(recorded["root"], recorded["reportPath"], worktree=repo, frozen_root=frozen_root)
    assert stale["pass"] is False and stale["receipts_final_code_hashes_match"] is False
    final = stale["finalCode"]
    assert final["headRelation"] == "descendant_commit" and final["headAccepted"] is True
    assert final["baselineHead"] == captured_head and final["currentHead"] == final["head"] == stale_head
    assert final["sourceTreeSha256"] == stale_fp["sha256"] and final["sourceTreeSha256"] != captured["sha256"]
    assert final["manifestBaselineMatchesFinalSource"] is False
    assert final["staleReceipts"] and final["receiptsBoundToFinalSourceCount"] == 0
    assert len(final["staleReceipts"]) == 70  # all 68 owned + both runtime receipts; additive seven remain disclosed unbound
    assert {"final_code_manifest_stale", "final_code_manifest_files", "receipt_final_code_hash_mismatch"} <= _codes(stale["errors"])
    assert stale["schema_audit_pass"] is True and stale["frozen_mismatches"] == 0
    assert stale["finalCode"]["headAccepted"] is True and stale["pass"] is False  # ancestry never excuses stale content


# T2 hermetic frozen-evidence fixture: verified pins, honest modes, negative controls
def test_verified_frozen_fixture_pins_members_readonly_modes_and_tamper_rejection(tmp_path, monkeypatch):
    manifest, manifest_archive_path = frozen_fixture.load_verified_manifest()
    archive_path = ROOT / frozen_fixture.FIXTURE_ARCHIVE_REPO_PATH
    manifest_path = ROOT / frozen_fixture.FIXTURE_MANIFEST_REPO_PATH
    assert manifest_archive_path.resolve() == archive_path.resolve()
    archive_bytes = archive_path.read_bytes()
    manifest_bytes = manifest_path.read_bytes()
    assert len(archive_bytes) == manifest["archive"]["bytes"] == 2764830
    assert hashlib.sha256(archive_bytes).hexdigest() == frozen_fixture.FIXTURE_ARCHIVE_SHA256 == manifest["archive"]["sha256"]
    assert hashlib.sha256(manifest_bytes).hexdigest() == frozen_fixture.FIXTURE_MANIFEST_SHA256
    assert manifest["kind"] == frozen_fixture.FIXTURE_KIND and manifest["schemaVersion"] == 1
    assert manifest["frozenCommit"] == frozen_fixture.FROZEN_COMMIT == "98959a6f2682f71ee35c705dddbdfed29d3964b3"
    assert manifest["selection"]["isGitWorktree"] is False
    assert manifest["fileCount"] == len(manifest["files"]) == 771 and manifest["totalBytes"] == 20750937
    extracted = frozen_fixture.extract_verified_fixture()
    try:
        assert extracted.name.startswith(frozen_fixture.EXTRACTION_PREFIX) and not (extracted / ".git").exists()
        checked = frozen_fixture.verify_extracted_fixture(extracted)
        assert checked["fixtureExtractionVerified"] is True and checked["fileCount"] == 771
        all_files = [p for p in extracted.rglob("*") if p.is_file()]
        assert len(all_files) == 771
        assert all(stat.S_IMODE(p.stat().st_mode) & 0o222 == 0 for p in all_files)
        rel = frozen_fixture.FROZEN_NAMESPACE + "/verification/verification-report.json"
        report = extracted / rel
        entry = next(e for e in manifest["files"] if e["path"] == rel)
        assert stat.S_IMODE(report.stat().st_mode) == int(entry["mode"], 8) == 0o444
        original = report.read_bytes()
        assert hashlib.sha256(original).hexdigest() == entry["sha256"]
        with pytest.raises(PermissionError):
            report.write_bytes(b"must not be writable")
        os.chmod(report, 0o644)
        report.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        with pytest.raises(frozen_fixture.FrozenFixtureError, match="mode mismatch"):
            frozen_fixture.verify_extracted_fixture(extracted)
        os.chmod(report, 0o444)
        with pytest.raises(frozen_fixture.FrozenFixtureError, match="bytes/hash mismatch"):
            frozen_fixture.verify_extracted_fixture(extracted)
        os.chmod(report, 0o644)
        report.write_bytes(original)
        os.chmod(report, 0o444)
        assert frozen_fixture.verify_extracted_fixture(extracted)["fixtureExtractionVerified"] is True
        extra = extracted / "verified-fixture-unexpected.txt"
        extra.write_text("not in manifest\n", encoding="utf-8")
        with pytest.raises(frozen_fixture.FrozenFixtureError, match="unexpected file"):
            frozen_fixture.verify_extracted_fixture(extracted)
        extra.unlink()
        assert frozen_fixture.verify_extracted_fixture(extracted)["fixtureExtractionVerified"] is True
    finally:
        frozen_fixture._force_rmtree(extracted)

    # Tampered archive or manifest bytes in a copied fixture directory never verify.
    fixtures_copy = tmp_path / "fixtures-copy"
    fixtures_copy.mkdir()
    copied_archive = fixtures_copy / frozen_fixture.ARCHIVE_NAME
    copied_manifest = fixtures_copy / frozen_fixture.MANIFEST_NAME
    copied_archive.write_bytes(archive_bytes)
    copied_manifest.write_bytes(manifest_bytes)
    assert frozen_fixture.load_verified_manifest(fixtures_copy)[0]["fileCount"] == 771
    copied_archive.write_bytes(bytes([archive_bytes[0] ^ 1]) + archive_bytes[1:])
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="archive sha256"):
        frozen_fixture.load_verified_manifest(fixtures_copy)
    copied_archive.write_bytes(archive_bytes)
    copied_manifest.write_bytes(manifest_bytes + b" ")
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="manifest sha256"):
        frozen_fixture.load_verified_manifest(fixtures_copy)
    # Even if fabricated manifest bytes were somehow given a matching manifest pin,
    # a manifest that disagrees with the independently pinned archive is rejected.
    fabricated = json.loads(manifest_bytes)
    fabricated["archive"]["bytes"] += 1
    fabricated_bytes = (json.dumps(fabricated, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    copied_manifest.write_bytes(fabricated_bytes)
    monkeypatch.setattr(frozen_fixture, "FIXTURE_MANIFEST_SHA256", hashlib.sha256(fabricated_bytes).hexdigest())
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="archive declaration disagrees"):
        frozen_fixture.load_verified_manifest(fixtures_copy)
    with pytest.raises(frozen_fixture.FrozenFixtureError):
        frozen_fixture.extract_verified_fixture(fixtures_copy)


def test_real_provenance_mode_requires_pinned_clean_git_worktree_and_reports_dirty_honestly(tmp_path, monkeypatch, fresh_root):
    # Build a real, isolated git worktree from the verified extraction so this
    # positive real-mode test never depends on an ambient sibling checkout.
    real_root = frozen_fixture.extract_verified_fixture()
    try:
        _git_fixture(real_root, "init", "-q")
        _git_fixture(real_root, "config", "user.email", "evidence-core-fixture@example.invalid")
        _git_fixture(real_root, "config", "user.name", "Evidence Core Fixture")
        _git_fixture(real_root, "config", "commit.gpgsign", "false")
        _git_fixture(real_root, "add", "-A", "-f")
        _git_fixture(real_root, "commit", "-q", "-m", "isolated frozen audit fixture worktree")
        head = _git_fixture(real_root, "rev-parse", "HEAD")
        assert _git_fixture(real_root, "status", "--porcelain") == ""
        # Provenance compares the real HEAD to its frozen-commit pin. Point that
        # pin at the real synthetic commit only for this isolated test.
        monkeypatch.setattr(frozen_fixture, "FROZEN_COMMIT", head)
        assert frozen_fixture.resolve_frozen_analysis_root(real_root) == (real_root.resolve(), "real_read_only_worktree")
        out = tmp_path / "real-mode-evidence"
        result = receipts.generate_evidence(out, worktree=ROOT, frozen=real_root, force=True)
        assert result["summary"]["audit_pass"] is True and result["summary"]["errorCount"] == 0
        manifest = _read_json(out / "manifest.json")
        assert manifest["frozenEvidenceInput"] == {"mode": "real_read_only_worktree"}
        ext = _read_json(out / "provenance" / "ext-evidence.json")
        assert ext["frozenEvidenceMode"] == "real_read_only_worktree"
        assert ext["frozen_unchanged"] is True
        assert ext["frozenCommit"] == head
        assert Path(ext["frozenAnalysisRoot"]) == real_root.resolve()
        evidence = ext["frozenUnchangedEvidence"]
        assert evidence["assessed"] is True and evidence["frozenWorktreeStatusClean"] is True and evidence["frozenHead"] == head
        assert evidence["receiptHashesRecomputedFromFrozenFiles"] is True
        for key in ("fixtureArchivePath", "fixtureManifestPath", "fixtureExtractionVerified", "fixtureArchiveSha256Verified", "fixtureManifestVerified"):
            assert key not in ext and key not in evidence
        fixture_ext = _read_json(fresh_root / "provenance" / "ext-evidence.json")
        assert ext["frozenEvidenceMode"] != fixture_ext["frozenEvidenceMode"]
        assert ext["frozen_unchanged"] is True and fixture_ext["frozen_unchanged"] is None
        assert {k: v["sha256"] for k, v in [(e["receiptId"], e) for e in ext["oldReceipts"]]} == {e["receiptId"]: e["sha256"] for e in fixture_ext["oldReceipts"]}
        # The environment override selects this explicit real root for default
        # dispositions; it must not silently fall back to the fixture.
        monkeypatch.setenv(frozen_fixture.ENV_OVERRIDE, str(real_root))
        assert frozen_fixture.resolve_frozen_analysis_root() == (real_root.resolve(), "real_read_only_worktree")
        assert dispositions.default_frozen_report() == real_root.resolve() / frozen_fixture.FROZEN_NAMESPACE / "verification" / "verification-report.json"
        via_env = dispositions.build_dispositions()
        assert via_env["verdict_dependency_count"] == 0 and via_env["summary"]["allClosed"] is True
        assert Path(via_env["frozenEvidenceRoot"]) == (real_root.resolve() / frozen_fixture.FROZEN_NAMESPACE)
        # A real edit to the explicit frozen worktree is reported honestly as dirty, never papered over.
        top_md = real_root / "docs" / "review" / "dsh-behavioral-parity-2026-12-16.md"
        os.chmod(top_md, 0o644)
        with top_md.open("ab") as fh:
            fh.write(b"\n")
        assert _git_fixture(real_root, "status", "--porcelain")
        dirty_l8 = [_receipt(out, "EV-L8-%03d" % n) for n in range(15, 20)]
        dirty = receipts.build_external_evidence_provenance(out, real_root, dirty_l8, input_mode="real_read_only_worktree")
        assert dirty["frozenEvidenceMode"] == "real_read_only_worktree"
        assert dirty["frozen_unchanged"] is False and dirty["frozenCommit"] == head
        assert dirty["frozenUnchangedEvidence"]["assessed"] is True and dirty["frozenUnchangedEvidence"]["frozenWorktreeStatusClean"] is False
        assert dirty["frozenUnchangedEvidence"]["frozenHead"] == head
        # A different HEAD is rejected even when the working tree is clean.
        _git_fixture(real_root, "add", "-f", "docs/review/dsh-behavioral-parity-2026-12-16.md")
        _git_fixture(real_root, "commit", "-q", "-m", "edit after pinned frozen commit")
        assert _git_fixture(real_root, "status", "--porcelain") == ""
        with pytest.raises(ValueError, match="differs from pinned frozen commit"):
            receipts.build_external_evidence_provenance(out, real_root, dirty_l8, input_mode="real_read_only_worktree")
    finally:
        frozen_fixture._force_rmtree(real_root)


def test_fixture_provenance_refuses_tampered_extraction_and_wrong_mode_labels(tmp_path, monkeypatch, fresh_root):
    monkeypatch.delenv(frozen_fixture.ENV_OVERRIDE, raising=False)
    default_root, default_mode = frozen_fixture.resolve_frozen_analysis_root()
    assert default_mode == "verified_fixture_extraction" and default_root == frozen_fixture.materialized_fixture_root()
    assert frozen_fixture.is_cached_materialized_fixture_root(default_root) is True
    assert not default_root.is_relative_to(ROOT)  # materialized under temp, never writes repo or uses sibling
    assert frozen_fixture.verify_extracted_fixture(default_root)["fixtureExtractionVerified"] is True
    l8 = [_receipt(fresh_root, "EV-L8-%03d" % n) for n in range(15, 20)]
    extracted = frozen_fixture.extract_verified_fixture()
    try:
        top = extracted / frozen_fixture.FROZEN_NAMESPACE / "architecture" / "matrix-skeleton.json"
        original = top.read_bytes()
        os.chmod(top, 0o644)
        top.write_bytes(original + b" ")
        os.chmod(top, 0o444)
        with pytest.raises(frozen_fixture.FrozenFixtureError, match="bytes/hash mismatch"):
            receipts.build_external_evidence_provenance(fresh_root, extracted, l8, input_mode="verified_fixture_extraction")
        with pytest.raises(subprocess.CalledProcessError):
            receipts.build_external_evidence_provenance(fresh_root, extracted, l8, input_mode="real_read_only_worktree")
        with pytest.raises(ValueError, match="unknown frozen evidence input mode"):
            receipts.build_external_evidence_provenance(fresh_root, extracted, l8, input_mode="claimed_clean_fixture")
    finally:
        frozen_fixture._force_rmtree(extracted)
    # An absent explicit root and an empty override fail closed; there is no
    # silent fallback to the fixture when the caller asked for a real tree.
    nonexistent = tmp_path / "missing-explicit-frozen-root"
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="not a directory"):
        frozen_fixture.resolve_frozen_analysis_root(nonexistent)
    monkeypatch.setenv(frozen_fixture.ENV_OVERRIDE, "")
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="refusing silent fixture fallback"):
        frozen_fixture.resolve_frozen_analysis_root()
    monkeypatch.setenv(frozen_fixture.ENV_OVERRIDE, str(nonexistent))
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="not a directory"):
        frozen_fixture.resolve_frozen_analysis_root()
    # Explicit API argument wins over the ambient override and is classified as real.
    assert frozen_fixture.resolve_frozen_analysis_root(default_root) == (default_root, "real_read_only_worktree")
    monkeypatch.setenv(frozen_fixture.ENV_OVERRIDE, str(tmp_path))
    with pytest.raises(frozen_fixture.FrozenFixtureError, match="frozen verification report absent"):
        frozen_fixture.default_frozen_report()


def test_live_fingerprint_never_observes_retained_l8_staging_under_concurrent_run(tmp_path):
    """A real retained-recorder run stages below the worktree only while it
    exclusively owns the worktree fingerprint lock.  An overlapping reader
    waits for cleanup and sees exactly the unchanged source snapshot; this is
    a real cross-process execution, not a mock of the recorder or lock."""
    before = receipts.source_tree_fingerprint(ROOT)
    prefix = ".parity-evidence-l8-stage-"
    assert not list(ROOT.glob(prefix + "*")), "an earlier run left staging debris"
    out = tmp_path / "overlap-evidence"
    out.mkdir()
    frozen = _frozen_evidence()
    gate_dir = tmp_path / "live-fingerprint-sync"
    gate_dir.mkdir()
    ready = gate_dir / "recorder-staged"
    release = gate_dir / "release-recorder"
    stage_log = gate_dir / "stage-host.txt"
    child = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "root, out, frozen, ready, release, stage_log = map(Path, sys.argv[1:])\n"
        "sys.path.insert(0, str(root))\n"
        "from tools.parity_evidence import receipts\n"
        "baseline = receipts._baseline(root)\n"
        # Report the exact staging directory created by this child so failure
        # cleanup removes only this run's artifact, even before a marker probe.
        "real_mkdtemp = receipts.tempfile.mkdtemp\n"
        "def observed_mkdtemp(*args, **kwargs):\n"
        "    result = real_mkdtemp(*args, **kwargs)\n"
        "    if kwargs.get('prefix') == '.parity-evidence-l8-stage-':\n"
        "        stage_log.write_text(str(Path(result).resolve()), encoding='utf-8')\n"
        "    return result\n"
        "receipts.tempfile.mkdtemp = observed_mkdtemp\n"
        # Deterministic overlap: pause the real owned-process launch after
        # staging exists and while _run_l8 still holds the exclusive lock.
        "real_run_owned_process = receipts._run_owned_process\n"
        "def gated_run_owned_process(*args, **kwargs):\n"
        "    if not ready.exists():\n"
        "        ready.write_text('staged; owned-process launch paused by test gate', encoding='utf-8')\n"
        "        deadline = time.monotonic() + 30\n"
        "        while not release.exists():\n"
        "            if time.monotonic() >= deadline:\n"
        "                raise RuntimeError('test gate timed out while the fingerprint lock was held')\n"
        "            time.sleep(0.002)\n"
        "    return real_run_owned_process(*args, **kwargs)\n"
        "receipts._run_owned_process = gated_run_owned_process\n"
        "result = receipts._run_l8(out, root, frozen, baseline)\n"
        "assert len(result) == 5\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-B", "-c", child, str(ROOT), str(out), str(frozen),
         str(ready), str(release), str(stage_log)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    stage_host = None
    marker = None
    reader_thread = None
    stdout = stderr = ""
    try:
        deadline = time.monotonic() + 30
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.002)
        if not ready.exists():
            if proc.poll() is None:
                proc.kill()
            stdout, stderr = proc.communicate(timeout=30)
            raise AssertionError("child never exposed its retained-recorder staging (rc=%r)\nSTDOUT:\n%s\nSTDERR:\n%s" % (proc.returncode, stdout, stderr))
        recorded_stage = stage_log.read_text(encoding="utf-8").strip()
        stage_host = Path(recorded_stage).resolve()
        assert stage_host.parent == ROOT and stage_host.name.startswith(prefix), stage_host
        marker = stage_host / "a" / "b" / "c" / "l8-work" / "scripts" / "record.mjs"
        assert marker.is_file(), "child never exposed its retained-recorder staging"
        observed_alive = proc.poll() is None
        assert observed_alive is True, "recorder finished before overlap could be measured"
        staged_rel = marker.relative_to(ROOT).as_posix()
        assert staged_rel not in {entry["path"] for entry in before["files"]}
        # The reader starts while the child is paused holding the exclusive lock.
        # It must remain blocked until the recorder finishes and cleans staging.
        reader_started = threading.Event()
        reader_finished = threading.Event()
        reader = {}
        def read_during_recorder():
            started_at = time.monotonic()
            reader["started_at"] = started_at
            reader_started.set()
            try:
                reader["result"] = receipts.source_tree_fingerprint(ROOT)
            except BaseException as exc:
                reader["error"] = exc
            finally:
                reader["waited_seconds"] = time.monotonic() - started_at
                reader_finished.set()
        reader_thread = threading.Thread(target=read_during_recorder, name="live-fingerprint-reader", daemon=True)
        reader_thread.start()
        assert reader_started.wait(timeout=10), "fingerprint reader did not start"
        # Hold the gate long enough that an unblocked reader would finish. This
        # is not a race with recorder speed: the child cannot run it until release.
        hold_remaining = 0.1 - (time.monotonic() - reader["started_at"])
        if hold_remaining > 0:
            time.sleep(hold_remaining)
        assert proc.poll() is None, "recorder child exited while its staging was still locked"
        assert not reader_finished.is_set(), "fingerprint reader returned while retained staging was still locked"
        release.write_text("continue\n", encoding="utf-8")
        reader_thread.join(timeout=60)
        assert not reader_thread.is_alive(), "fingerprint reader did not return after recorder cleanup"
        assert "error" not in reader, "fingerprint reader failed: %r" % (reader.get("error"),)
        during = reader["result"]
        waited_seconds = reader["waited_seconds"]
        assert waited_seconds >= 0.05, "reader did not wait for the active recorder snapshot"
        assert not marker.exists() and not stage_host.exists()
        assert not any(entry["path"].startswith(prefix) for entry in during["files"])
        before_files = {entry["path"]: entry for entry in before["files"]}
        during_files = {entry["path"]: entry for entry in during["files"]}
        during_changed = [path for path in sorted(before_files.keys() | during_files.keys()) if before_files.get(path) != during_files.get(path)]
        # The shared worktree can receive legitimate edits from other workers.
        # Any observed difference is confined to ordinary source paths; the
        # transient staging prefix is never represented in the snapshot.
        assert all(not path.startswith(prefix) for path in during_changed)
        if not during_changed:
            assert during["sha256"] == before["sha256"] and during["fileCount"] == before["fileCount"]
        stdout, stderr = proc.communicate(timeout=60)
        assert proc.returncode == 0, (stdout, stderr)
        # The actual retained recorder outcomes survive the concurrent run.
        expected = {"015": "match", "016": "divergence", "017": "match", "018": "match", "019": "match"}
        for suffix, result in expected.items():
            rec = _receipt(out, "EV-L8-" + suffix)
            assert rec["comparison"]["result"] == result
            assert rec["commands"][0]["exitCode"] == (1 if suffix == "016" else 0)
            if suffix == "016":
                assert rec["comparison"]["predicateResults"] == {"recorderAllChecksPassed": False, "recorderCommandExitedZero": False}
                recorder_raw = json.loads((out / "raw" / "EV-L8-016" / "recorder-stdout.txt").read_text(encoding="utf-8"))
                outcomes = {item.rpartition(":")[0]: item.rpartition(":")[2] == "true" for item in recorder_raw["checks"]}
                assert len(outcomes) == 32 and sum(outcomes.values()) == 30
                assert {name for name, ok in outcomes.items() if not ok} == {"create-aliases", "update-claim-aliases-and-drops-unapplied"}
            else:
                assert rec["comparison"]["predicateResults"] == {"recorderAllChecksPassed": True, "recorderCommandExitedZero": True}
        assert not list(ROOT.glob(prefix + "*")), "recorder staging was not cleaned up"
        after = receipts.source_tree_fingerprint(ROOT)
        assert not any(entry["path"].startswith(prefix) for entry in after["files"])
        after_files = {entry["path"]: entry for entry in after["files"]}
        after_changed = [path for path in sorted(before_files.keys() | after_files.keys()) if before_files.get(path) != after_files.get(path)]
        assert all(not path.startswith(prefix) for path in after_changed)
        if not after_changed:
            assert after["sha256"] == before["sha256"] and after["fileCount"] == before["fileCount"]
    finally:
        # Release the gate only after the child is gone. A paused child has not
        # launched the recorder; killing it releases the exclusive fingerprint
        # lock and lets any blocked reader return.
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=30)
        if reader_thread is not None:
            reader_thread.join(timeout=30)
        if stage_host is None and stage_log.exists():
            recorded_stage = stage_log.read_text(encoding="utf-8").strip()
            if recorded_stage:
                candidate = Path(recorded_stage).resolve()
                if candidate.parent == ROOT and candidate.name.startswith(prefix):
                    stage_host = candidate
        if stage_host is not None and stage_host.exists() and stage_host.is_dir() and stage_host.is_relative_to(ROOT):
            frozen_fixture._force_rmtree(stage_host)
            assert not stage_host.exists(), "staged recorder artifact survived failure cleanup: %s" % stage_host


def test_source_fingerprint_never_excludes_staging_named_untracked_source(tmp_path):
    """The fix is locking, not hiding a temporary prefix.  A persistent file
    with the same staging-shaped path remains part of the source snapshot."""
    repo = tmp_path / "staging-like-source"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, capture_output=True, timeout=30)
    source = repo / "source.txt"
    source.write_text("actual tracked source\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "source.txt"], check=True, capture_output=True, timeout=30)
    before = receipts.source_tree_fingerprint(repo)
    staged_like = repo / ".parity-evidence-l8-stage-not-ephemeral" / "a" / "b" / "c" / "l8-work" / "scripts" / "record.mjs"
    staged_like.parent.mkdir(parents=True)
    staged_like.write_text("real file that must never be hidden\n", encoding="utf-8")
    after = receipts.source_tree_fingerprint(repo)
    rel = staged_like.relative_to(repo).as_posix()
    assert after["sha256"] != before["sha256"]
    assert after["fileCount"] == before["fileCount"] + 1
    entry = next(item for item in after["files"] if item["path"] == rel)
    assert entry["kind"] == "file"
    assert entry["sha256"] == hashlib.sha256(staged_like.read_bytes()).hexdigest()
    assert after["scope"]["trackedAndUntrackedNonIgnoredPaths"] == before["scope"]["trackedAndUntrackedNonIgnoredPaths"] + 1
    for unchanged in ("excludedPrefix", "algorithm", "excludedPaths"):
        assert after["scope"][unchanged] == before["scope"][unchanged]
    assert after["scope"]["excludedPaths"] == [
        "docs/review/dsh-behavioral-parity-remediation-closure.md",
        "docs/review/dsh-behavioral-parity-remediation-closure.json",
    ]
    # Ordinary source edits remain visible too; no prefix was added to exclusions.
    source.write_text("edited actual source\n", encoding="utf-8")
    edited = receipts.source_tree_fingerprint(repo)
    assert edited["sha256"] not in {before["sha256"], after["sha256"]}
    assert edited["fileCount"] == before["fileCount"] + 1
    assert rel in {item["path"] for item in edited["files"]}


# --- Ownership regressions (Round-5, extended Round-10): real descendants and explicit group scope ---

_STUBBORN_WRITER_SOURCE = """import os, signal, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
pid_path, tick_path = sys.argv[1:3]
with open(pid_path + ".tmp", "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
os.replace(pid_path + ".tmp", pid_path)
i = 0
while True:
    i += 1
    # Publish whole values atomically so a reader never observes a partial or truncated tick.
    with open(tick_path + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(str(i))
    os.replace(tick_path + ".tmp", tick_path)
    time.sleep(0.01)
"""

_STUBBORN_PARENT_SOURCE = """import os, signal, subprocess, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child_pid_path, tick_path, writer_path, parent_pid_path = sys.argv[1:5]
with open(parent_pid_path, "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
subprocess.Popen([sys.executable, writer_path, child_pid_path, tick_path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(600)
"""

_LINGERING_PARENT_SOURCE = """import os, subprocess, sys, time
child_pid_path, tick_path, writer_path, parent_pid_path = sys.argv[1:5]
with open(parent_pid_path, "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
subprocess.Popen([sys.executable, writer_path, child_pid_path, tick_path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
deadline = time.monotonic() + 60.0
while not os.path.exists(child_pid_path) and time.monotonic() < deadline:
    time.sleep(0.005)
print("parent-finished", flush=True)
"""

_DETACHED_PARENT_SOURCE = """import os, subprocess, sys, time
child_pid_path, tick_path, writer_path, parent_pid_path = sys.argv[1:5]
with open(parent_pid_path, "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
subprocess.Popen([sys.executable, writer_path, child_pid_path, tick_path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
deadline = time.monotonic() + 60.0
while not os.path.exists(child_pid_path) and time.monotonic() < deadline:
    time.sleep(0.005)
print("parent-finished", flush=True)
"""



_PIPE_HOLDER_PARENT_SOURCE = """import os, subprocess, sys, time
child_pid_path, tick_path, writer_path, parent_pid_path = sys.argv[1:5]
with open(parent_pid_path, "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
# Deliberately inherit stdout/stderr pipes into a detached new-session writer.
subprocess.Popen([sys.executable, writer_path, child_pid_path, tick_path], stdin=subprocess.DEVNULL, start_new_session=True)
deadline = time.monotonic() + 600.0
while not os.path.exists(child_pid_path) and time.monotonic() < deadline:
    time.sleep(0.005)
print("parent-finished", flush=True)
"""

# Round-15 fixtures: the writer records the instant it receives SIGTERM, then
# keeps running (ignoring TERM) so a test watcher can deliver SIGTERM to the
# supervising process while anchored cleanup is still inside its grace window.
_TERM_MARKER_WRITER_SOURCE = """import os, signal, sys, time
marker_path = os.environ["PACT_TEST_TERM_MARKER"]
pid_path, tick_path = sys.argv[1:3]
def _on_term(signum, frame):
    tmp = marker_path + "." + str(os.getpid()) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    os.replace(tmp, marker_path)
signal.signal(signal.SIGTERM, _on_term)
with open(pid_path + ".tmp", "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
os.replace(pid_path + ".tmp", pid_path)
i = 0
while True:
    i += 1
    with open(tick_path + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(str(i))
    os.replace(tick_path + ".tmp", tick_path)
    time.sleep(0.01)
"""

_TERM_MARKER_PARENT_SOURCE = """import os, subprocess, sys, time
child_pid_path, tick_path, writer_path, parent_pid_path = sys.argv[1:5]
with open(parent_pid_path + ".tmp", "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
os.replace(parent_pid_path + ".tmp", parent_pid_path)
subprocess.Popen([sys.executable, writer_path, child_pid_path, tick_path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(600)
"""

_TERM_MARKER_EXITING_PARENT_SOURCE = """import os, subprocess, sys, time
child_pid_path, tick_path, writer_path, parent_pid_path = sys.argv[1:5]
with open(parent_pid_path + ".tmp", "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
os.replace(parent_pid_path + ".tmp", parent_pid_path)
subprocess.Popen([sys.executable, writer_path, child_pid_path, tick_path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
deadline = time.monotonic() + 60.0
while (not os.path.exists(child_pid_path) or not os.path.exists(tick_path)) and time.monotonic() < deadline:
    time.sleep(0.005)
print("parent-finished", flush=True)
"""

_TERM_EXIT86_SOURCE = """import os, signal, sys, time
pid_path, tick_path, _writer_path, parent_pid_path = sys.argv[1:5]
def _exit_on_term(signum, frame):
    sys.exit(86)
signal.signal(signal.SIGTERM, _exit_on_term)
for path, value in ((parent_pid_path, str(os.getpid())), (pid_path, str(os.getpid())), (tick_path, "1")):
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        handle.write(value)
    os.replace(path + ".tmp", path)
time.sleep(600)
"""

def _owned_tree_scripts(base: Path) -> dict[str, Path]:
    base.mkdir(parents=True, exist_ok=True)
    scripts = {}
    for name, source in (("stubborn_writer.py", _STUBBORN_WRITER_SOURCE), ("stubborn_parent.py", _STUBBORN_PARENT_SOURCE), ("lingering_parent.py", _LINGERING_PARENT_SOURCE), ("detached_parent.py", _DETACHED_PARENT_SOURCE), ("pipe_holder_parent.py", _PIPE_HOLDER_PARENT_SOURCE), ("term_marker_writer.py", _TERM_MARKER_WRITER_SOURCE), ("term_marker_parent.py", _TERM_MARKER_PARENT_SOURCE), ("term_marker_exiting_parent.py", _TERM_MARKER_EXITING_PARENT_SOURCE), ("term_exit86.py", _TERM_EXIT86_SOURCE)):
        script = base / name
        script.write_text(source, encoding="utf-8")
        scripts[name] = script
    return scripts


def _owned_tree_args(scripts: dict[str, Path], parent_name: str, pid_path: Path, tick_path: Path, parent_pid_path: Path, *, writer_name: str = "stubborn_writer.py") -> list[str]:
    return [sys.executable, str(scripts[parent_name]), str(pid_path), str(tick_path), str(scripts[writer_name]), str(parent_pid_path)]


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_dead(pid: int, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while _pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.01)
    return not _pid_alive(pid)


def _force_cleanup_owned_pidfiles(*pid_paths: Path) -> None:
    for pid_path in pid_paths:
        try:
            os.kill(int(pid_path.read_text(encoding="utf-8")), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def _cleanup_owned_pidfiles(*pid_paths: Path) -> None:
    _force_cleanup_owned_pidfiles(*pid_paths)
    for pid_path in pid_paths:
        try:
            pid = int(pid_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        _wait_dead(pid)


def _tick_value(tick_path: Path) -> int | None:
    try:
        return int(tick_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _wait_for_tick(tick_path: Path, timeout: float = 30.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = _tick_value(tick_path)
        if value is not None:
            return value
        time.sleep(0.01)
    raise AssertionError("stub writer did not publish a tick: " + str(tick_path))


def _wait_tick_changes(tick_path: Path, before: int, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = _tick_value(tick_path)
        if value is not None and value > before:
            return True
        time.sleep(0.01)
    return False


def _archived_runner_ownership_namespace(scratch: Path) -> dict:
    namespace = {"__name__": "parity_runner_ownership_test"}
    saved = list(sys.argv)
    sys.argv = ["<runner-ownership-test>", "TEST", "IVR", ".", str(scratch)]
    try:
        exec(compile(receipts.RUNNER_BYTES, "<archived-runner-ownership-test>", "exec"), namespace)
    finally:
        sys.argv = saved
    namespace["ENV"] = dict(os.environ)
    return namespace


@contextmanager
def _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path: Path, tick_path: Path, parent_pid_path: Path, *, startup_timeout: float = 90.0, force_wait_for: Path | None = None, parent_names: tuple[str, ...] = ("stubborn_parent.py",)):
    """Delay the production timeout window until both fresh stub interpreters are live.

    Test-only Popen interception wraps ONLY the stubborn_parent.py stub command,
    never ps snapshots or production internals.  It waits for the parent pid,
    child pid, and first writer tick before returning the real Popen; production
    timeout cleanup then exercises real anchored SIGTERM/SIGKILL supervision.
    No Popen.poll/wait/reap occurs during readiness.  If readiness itself fails,
    the disposable test group is killed through its still-unreaped leader and
    reaped only here in the test helper.  Natural stub lifetime (600s) exceeds
    the bounded 90s readiness window so a slow-start failure cannot masquerade
    as natural parent exit.

    force_wait_for is an optional never-created sentinel used by the dedicated
    readiness-failure regression; it keeps the stub live until the wrapper
    bound expires and proves failure cleanup also removes its child writer.
    """
    real_popen = subprocess.Popen
    ready_state = {"ready_at": None}

    def ready_popen(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args")
        is_target = isinstance(argv, (list, tuple)) and any(str(part).endswith(parent_names) for part in argv)
        if not is_target:
            return real_popen(*args, **kwargs)
        proc = real_popen(*args, **kwargs)
        ready_state["proc"] = proc
        try:
            deadline = time.monotonic() + startup_timeout
            while True:
                try:
                    child_ready = int(pid_path.read_text(encoding="utf-8")) > 0
                    parent_ready = int(parent_pid_path.read_text(encoding="utf-8")) > 0
                except (OSError, ValueError):
                    child_ready = parent_ready = False
                tick_ready = _tick_value(tick_path) is not None
                if child_ready and parent_ready and tick_ready and (force_wait_for is None or force_wait_for.exists()):
                    ready_state["ready_at"] = time.monotonic()
                    return proc
                if time.monotonic() >= deadline:
                    raise AssertionError("stub parent/child readiness exceeded %.1fs" % startup_timeout)
                time.sleep(0.01)
        except BaseException:
            # Test-only disposable fixture: this Popen is fresh, was not polled,
            # and its leader is still unreaped (live or zombie).  Therefore the
            # fixture-owned PGID cannot have been recycled; SIGKILL only this
            # disposable group, then reap the leader here (never in production).
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                _, status = os.waitpid(proc.pid, 0)
                proc.returncode = os.waitstatus_to_exitcode(status)
            except ChildProcessError:
                pass
            raise

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", ready_popen)
        yield ready_state


def test_archived_runner_reaps_stubborn_owned_group_members_on_timeout_and_normal_exit(tmp_path, monkeypatch):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    timeout_pid, timeout_tick, timeout_parent_pid = tmp_path / "timeout-child.pid", scratch / "timeout-ticks.txt", tmp_path / "timeout-parent.pid"
    linger_pid, linger_tick, linger_parent_pid = tmp_path / "linger-child.pid", scratch / "linger-ticks.txt", tmp_path / "linger-parent.pid"
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["PROJECT"] = scratch
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, timeout_pid, timeout_tick, timeout_parent_pid) as ready:
            rc, out, err = namespace["run"](_owned_tree_args(scripts, "stubborn_parent.py", timeout_pid, timeout_tick, timeout_parent_pid), timeout=1.0)
        elapsed = time.monotonic() - ready["ready_at"]
        child_pid = int(timeout_pid.read_text(encoding="utf-8"))
        parent_pid = int(timeout_parent_pid.read_text(encoding="utf-8"))
        assert rc == 124 and err == "TIMEOUT after 1.0s" and out == ""
        assert namespace["COMMANDS"][-1]["exitCode"] == 124
        assert 1.0 <= elapsed < 30.0
        assert not _pid_alive(child_pid) and not _pid_alive(parent_pid)
        tick_before = timeout_tick.read_text(encoding="utf-8")
        time.sleep(0.12)
        assert timeout_tick.read_text(encoding="utf-8") == tick_before

        rc2, out2, err2 = namespace["run"](_owned_tree_args(scripts, "lingering_parent.py", linger_pid, linger_tick, linger_parent_pid), timeout=120.0)
        assert rc2 == 0 and "parent-finished" in out2 and err2 == ""
        assert namespace["COMMANDS"][-1]["exitCode"] == 0
        lingering_pid = int(linger_pid.read_text(encoding="utf-8"))
        lingering_parent = int(linger_parent_pid.read_text(encoding="utf-8"))
        assert not _pid_alive(lingering_pid) and not _pid_alive(lingering_parent)
        linger_before = linger_tick.read_text(encoding="utf-8")
        time.sleep(0.12)
        assert linger_tick.read_text(encoding="utf-8") == linger_before
    finally:
        _force_cleanup_owned_pidfiles(timeout_pid, timeout_parent_pid, linger_pid, linger_parent_pid)


def _observe_zombie_without_reaping(proc: subprocess.Popen, timeout: float = 120.0) -> None:
    """Wait until the fixture leader exits while deliberately leaving it unreaped."""
    waitid = getattr(os, "waitid", None)
    assert waitid is not None and hasattr(os, "WNOWAIT")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if status is not None:
            assert proc.returncode is None
            return
        time.sleep(0.01)
    raise AssertionError("fixture leader did not exit while unreaped")


def _dispose_disposable_test_process(proc: subprocess.Popen | None) -> None:
    """Kill/reap a fresh unreaped fixture leader only; never called by production."""
    if proc is None or proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        os.waitpid(proc.pid, 0)
    except ChildProcessError:
        pass


def test_stop_owned_process_uses_verified_zombie_anchor_and_ignores_detached_new_session_writer(tmp_path):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    attached_pid, attached_tick, attached_parent = tmp_path / "attached-child.pid", tmp_path / "attached-ticks.txt", tmp_path / "attached-parent.pid"
    detached_pid, detached_tick, detached_parent = tmp_path / "detached-child.pid", tmp_path / "detached-ticks.txt", tmp_path / "detached-parent.pid"
    attached = detached = None
    try:
        # The leader has exited (zombie) and is deliberately left unreaped as
        # the verified identity anchor for its still-live same-group writer.
        attached = subprocess.Popen(_owned_tree_args(scripts, "lingering_parent.py", attached_pid, attached_tick, attached_parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        _observe_zombie_without_reaping(attached)
        attached_anchor = receipts._capture_leader_anchor(attached)
        assert attached_anchor["pid"] == attached_anchor["pgid"] == attached.pid and attached_anchor["start"]
        attached_child = int(attached_pid.read_text(encoding="utf-8"))
        assert int(attached_parent.read_text(encoding="utf-8")) == attached.pid
        attached_before = _wait_for_tick(attached_tick)
        assert _pid_alive(attached_child) and os.getpgid(attached_child) == attached.pid
        assert receipts._stop_owned_process(attached, attached_anchor) is True
        assert _wait_dead(attached_child)
        stopped_value = _tick_value(attached_tick)
        assert stopped_value is not None and stopped_value >= attached_before
        time.sleep(0.12)
        assert _tick_value(attached_tick) == stopped_value
        assert attached.wait(timeout=15.0) == 0

        # A setsid/start_new_session descendant is outside that owned group.
        detached = subprocess.Popen(_owned_tree_args(scripts, "detached_parent.py", detached_pid, detached_tick, detached_parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        _observe_zombie_without_reaping(detached)
        detached_anchor = receipts._capture_leader_anchor(detached)
        assert detached_anchor["pid"] == detached_anchor["pgid"] == detached.pid and detached_anchor["start"]
        detached_writer = int(detached_pid.read_text(encoding="utf-8"))
        assert int(detached_parent.read_text(encoding="utf-8")) == detached.pid
        assert detached_writer != detached.pid
        detached_before = _wait_for_tick(detached_tick)
        assert _pid_alive(detached_writer) and os.getpgid(detached_writer) == detached_writer
        # Only the owned group (verified exited zombie, no live in-group member)
        # is gone; the new-session writer is untouched and keeps writing.
        assert receipts._stop_owned_process(detached, detached_anchor) is True
        assert detached.wait(timeout=15.0) == 0
        assert _pid_alive(detached_writer) and os.getpgid(detached_writer) == detached_writer
        assert _wait_tick_changes(detached_tick, detached_before), "detached writer did not continue beyond the owned-group cleanup return"
    finally:
        _dispose_disposable_test_process(attached)
        _dispose_disposable_test_process(detached)
        _cleanup_owned_pidfiles(attached_pid, attached_parent, detached_pid, detached_parent)


def test_archived_runner_normal_exit_does_not_observe_detached_new_session_writer(tmp_path):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    detached_pid, detached_tick, detached_parent = tmp_path / "detached-child.pid", scratch / "detached-ticks.txt", tmp_path / "detached-parent.pid"
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["PROJECT"] = scratch
        rc, out, err = namespace["run"](_owned_tree_args(scripts, "detached_parent.py", detached_pid, detached_tick, detached_parent), timeout=120.0)
        # The embedded runner reaps its owned group and truthfully reports the
        # command complete; only its group-scoped guarantee is claimed.
        assert rc == 0 and "parent-finished" in out and err == ""
        assert namespace["COMMANDS"][-1]["exitCode"] == 0
        parent_pid = int(detached_parent.read_text(encoding="utf-8"))
        detached_writer = int(detached_pid.read_text(encoding="utf-8"))
        assert parent_pid != detached_writer
        before = _wait_for_tick(detached_tick)
        assert not _pid_alive(parent_pid)
        assert _pid_alive(detached_writer) and os.getpgid(detached_writer) == detached_writer
        assert _wait_tick_changes(detached_tick, before), "detached writer outside the owned group kept writing after normal runner return"
    finally:
        _cleanup_owned_pidfiles(detached_pid, detached_parent)


def test_unconfirmed_owned_group_death_is_never_masked_and_preserves_producer_scratch(tmp_path, monkeypatch):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    pid_path, tick_path, parent_pid_path = tmp_path / "child.pid", tmp_path / "ticks.txt", tmp_path / "parent.pid"
    # The ordinary scratch context removes its directory only on the safe path.
    with receipts._scratch_directory("pact-parity-evidence-selftest-") as (ordinary, preserve):
        (ordinary / "marker.txt").write_text("safe cleanup\n", encoding="utf-8")
        assert preserve == [False]
    assert not ordinary.exists()
    # A real unlink/rmtree error is not swallowed by the context manager.
    real_rmtree = receipts.shutil.rmtree
    failed_path = []
    def failing_rmtree(path, *args, **kwargs):
        failed_path.append(Path(path))
        raise OSError("simulated scratch removal failure")
    try:
        monkeypatch.setattr(receipts.shutil, "rmtree", failing_rmtree)
        with pytest.raises(OSError, match="simulated scratch removal failure"):
            with receipts._scratch_directory("pact-parity-evidence-selftest-") as (unremovable, preserve):
                (unremovable / "marker.txt").write_text("must not be reported removed\n", encoding="utf-8")
        assert len(failed_path) == 1 and failed_path[0].exists()
    finally:
        monkeypatch.setattr(receipts.shutil, "rmtree", real_rmtree)
        for leftover in failed_path:
            if leftover.exists():
                real_rmtree(leftover)
    assert failed_path and not failed_path[0].exists()
    # Explicit preservation leaves both scratch and its writer-visible marker.
    with receipts._scratch_directory("pact-parity-evidence-selftest-") as (kept, preserve):
        (kept / "live-writer-marker.txt").write_text("preserved\n", encoding="utf-8")
        preserve[0] = True
    try:
        assert kept.is_dir() and (kept / "live-writer-marker.txt").read_text(encoding="utf-8") == "preserved\n"
    finally:
        shutil.rmtree(kept)
    # Fresh snapshots continue to report a live anchored member after the real
    # TERM/KILL signals, so verification cannot authorize final reap/success.
    real_snapshot = receipts._owned_group_snapshot
    def snapshot_with_survivor(proc, anchor):
        info = dict(real_snapshot(proc, anchor))
        info["leader_exited"] = False
        info["live_members"] = [{"pid": anchor["pgid"], "pgid": anchor["pgid"], "state": "S"}]
        return info
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path) as ready:
            monkeypatch.setattr(receipts, "_owned_group_snapshot", snapshot_with_survivor)
            with pytest.raises(receipts.ProcessCleanupError) as caught:
                receipts._run_owned_process(_owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path), cwd=tmp_path, env=dict(os.environ), timeout=0.5, timeout_grace=0.02, hard_timeout=0.03)
            elapsed = time.monotonic() - ready["ready_at"]
        # The disposable leader was SIGKILLed but deliberately left unreaped
        # by the failed fail-closed call; the owning test fixture reaps it.
        ready["proc"].wait(timeout=15.0)
        message = str(caught.value)
        assert "timed out after 0.5s" in message and "anchored owned process-group cleanup failed" in message
        assert 0.5 <= elapsed < 30.0
        assert not isinstance(caught.value, receipts.OwnedProcessTimeout)
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        monkeypatch.setattr(receipts, "_owned_group_snapshot", real_snapshot)
        _force_cleanup_owned_pidfiles(pid_path, parent_pid_path)
    # A producer reporting unconfirmed death must not let the scratch context
    # run rmtree; the original ProcessCleanupError propagates with the path.
    preserved = None
    try:
        def unconfirmed(*args, **kwargs):
            raise receipts.ProcessCleanupError("simulated unconfirmed descendant death")
        monkeypatch.setattr(receipts, "_run_owned_process", unconfirmed)
        with pytest.raises(receipts.ProcessCleanupError) as caught:
            receipts._run_non_l8(tmp_path / "archiveroot", ROOT, _frozen_evidence(), {}, {})
        text = str(caught.value)
        assert "simulated unconfirmed descendant death" in text and "scratch preserved at " in text and "death of the owned process group was not confirmed" in text
        preserved = Path(text.split("scratch preserved at ", 1)[1].split(" because death of the owned process group", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (tmp_path / "archiveroot" / "receipts").exists()
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)



@pytest.mark.parametrize("copy_name", ["embedded", "module"])
@pytest.mark.parametrize("handling", ["transient", "exhausted"])
def test_cleanup_wrapper_entry_interruptions_are_retried_and_bounded_then_real_cleanup_drains(tmp_path, monkeypatch, copy_name, handling):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    real_stop, error_type, timeout_type = (receipts._stop_owned_process, receipts.ProcessCleanupError, receipts.OwnedProcessTimeout) if copy_name == "module" else (namespace["_stop_owned_process"], namespace["ProcessCleanupError"], namespace["OwnedProcessTimeout"])
    owner = receipts if copy_name == "module" else namespace
    real_cleanup = receipts._cleanup_and_reap_owned_process if copy_name == "module" else namespace["_cleanup_and_reap_owned_process"]
    calls = []
    def interrupt_entry(p, anchor, *, grace, hard_timeout):
        calls.append(time.monotonic())
        if handling == "exhausted" or len(calls) <= 2:
            raise _InjectedCleanupInterruption("injected at cleanup helper entry attempt %d" % len(calls))
        return real_cleanup(p, anchor, grace=grace, hard_timeout=hard_timeout)
    pid_path, tick_path, parent_pid_path = tmp_path / "entry-child.pid", scratch / "entry-ticks.txt", tmp_path / "entry-parent.pid"
    argv = _owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path)
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path) as ready:
            with monkeypatch.context() as patch:
                if copy_name == "module":
                    patch.setattr(receipts, "_cleanup_and_reap_owned_process", interrupt_entry)
                else:
                    patch.setitem(namespace, "_cleanup_and_reap_owned_process", interrupt_entry)
                started = time.monotonic()
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=dict(os.environ), timeout=0.35, grace=0.15, hard_timeout=2.0)
                elapsed = time.monotonic() - started
            proc = ready["proc"]
        assert not isinstance(caught.value, timeout_type)
        assert any(isinstance(exc, _InjectedCleanupInterruption) for exc in _exception_cause_chain(caught.value))
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        if handling == "transient":
            assert caught.value.owned_group_verified is True
            assert len(calls) == 3 and elapsed < 5.0
            assert "cleanup is reported failed" in str(caught.value)
            assert proc.returncode is not None and proc.returncode < 0
            assert _wait_dead(child_pid) and _wait_dead(parent_pid)
        else:
            # A repeatedly interrupted entry can neither proceed nor prove death: bounded, explicitly unverified, scratch-preserving.
            assert caught.value.owned_group_verified is False
            assert len(calls) == 8 and elapsed < 4.0
            assert "entry before the cleanup helper could proceed" in str(caught.value) and "cleanup unverified" in str(caught.value)
            assert proc.returncode is None and _pid_alive(proc.pid)
            assert _pid_alive(child_pid) and _pid_alive(parent_pid)
            assert hasattr(proc, "_owned_stop_state")
            del proc._owned_stop_state
            anchor = receipts._capture_leader_anchor(proc)
            assert real_stop(proc, anchor, grace=0.15, hard_timeout=3.0) is True
            assert proc.wait(timeout=15.0) < 0
            assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_organic_real_sigterm_storm_is_bounded_and_truthfully_attributed_in_both_copies(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    real_stop, error_type, timeout_type = (receipts._stop_owned_process, receipts.ProcessCleanupError, receipts.OwnedProcessTimeout) if copy_name == "module" else (namespace["_stop_owned_process"], namespace["ProcessCleanupError"], namespace["OwnedProcessTimeout"])
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "storm-child.pid", scratch / "storm-ticks.txt", tmp_path / "storm-parent.pid", tmp_path / "storm-term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    namespace["_OWNED_TERMINATION_PENDING"] = 0
    namespace["_OWNED_TERMINATION_DEFERRED"] = False
    handler_override = namespace["_on_owned_termination"] if copy_name == "embedded" else None
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_parent.py",)) as ready:
            with _sigterm_supervisor_after_term_marker(marker_path, lambda: _InjectedCleanupInterruption("real organic storm SIGTERM"), burst=80, interval=0.01, handler_override=handler_override) as watcher:
                started = time.monotonic()
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=0.35, grace=0.45, hard_timeout=1.5)
                elapsed = time.monotonic() - started
            proc = ready["proc"]
        sent, errors = watcher
        assert errors == [] and len(sent) >= 1 and marker_path.exists()
        assert not isinstance(caught.value, timeout_type)
        assert elapsed < 5.0
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        if copy_name == "embedded":
            # The real record-only handler defers all storm signals; cleanup actually drains and reaps, never masks as success/rc1.
            assert caught.value.owned_group_verified is True
            assert isinstance(caught.value.__cause__, namespace["_OwnedTermination"])
            assert "cleanup is reported failed" in str(caught.value) and "verified drained and reaped" in str(caught.value)
            assert proc.returncode is not None
            assert _wait_dead(child_pid) and _wait_dead(parent_pid)
        else:
            # The injected real handlers exhaust a finite stage budget. Even after the storm stops, that cleanup stays explicitly unverified.
            assert caught.value.owned_group_verified is False
            assert len(sent) >= 8
            assert any(isinstance(exc, _InjectedCleanupInterruption) for exc in _exception_cause_chain(caught.value))
            assert proc.returncode is None and _pid_alive(proc.pid)
            assert _pid_alive(child_pid)
            assert hasattr(proc, "_owned_stop_state")
            del proc._owned_stop_state
            anchor = receipts._capture_leader_anchor(proc)
            assert real_stop(proc, anchor, grace=0.15, hard_timeout=3.0) is True
            assert proc.wait(timeout=15.0) < 0
            assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
@pytest.mark.parametrize("mode,parent_name,timeout", [("timeout", "term_marker_parent.py", 0.35), ("normal", "term_marker_exiting_parent.py", 20.0)])
@pytest.mark.parametrize("nested_failure", ["nested_pce_false", "raw_base_exception"])
def test_finalizer_never_upgrades_unverified_nested_cleanup_and_reaps_only_after_real_drain(tmp_path, monkeypatch, copy_name, mode, parent_name, timeout, nested_failure):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    real_stop, error_type, timeout_type = (receipts._stop_owned_process, receipts.ProcessCleanupError, receipts.OwnedProcessTimeout) if copy_name == "module" else (namespace["_stop_owned_process"], namespace["ProcessCleanupError"], namespace["OwnedProcessTimeout"])
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "attr-child.pid", scratch / "attr-ticks.txt", tmp_path / "attr-parent.pid", tmp_path / "attr-term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, parent_name, pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    calls = []
    def nested_cleanup_failure(p, anchor, *, grace, hard_timeout):
        calls.append(1)
        if nested_failure == "nested_pce_false":
            err = error_type("injected nested cleanup wrapper reports unverified")
            err.owned_group_verified = False
            raise err
        raise _InjectedCleanupInterruption("injected raw BaseException escaping nested cleanup wrapper")
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=(parent_name,)) as ready:
            with monkeypatch.context() as patch:
                if copy_name == "module":
                    patch.setattr(receipts, "_run_anchored_cleanup", nested_cleanup_failure)
                else:
                    patch.setitem(namespace, "_run_anchored_cleanup", nested_cleanup_failure)
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=timeout, grace=0.2, hard_timeout=2.0)
            proc = ready["proc"]
        assert len(calls) == 1 and not isinstance(caught.value, timeout_type)
        assert caught.value.owned_group_verified is False
        if nested_failure == "nested_pce_false":
            assert "injected nested cleanup wrapper reports unverified" in str(caught.value)
            assert isinstance(caught.value.__cause__, error_type)
        else:
            assert isinstance(caught.value.__cause__, _InjectedCleanupInterruption)
            assert "before completion; cleanup unverified" in str(caught.value)
        assert proc.returncode is None
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _pid_alive(child_pid)
        assert hasattr(proc, "_owned_stop_state") is False
        anchor = receipts._capture_leader_anchor(proc)
        assert real_stop(proc, anchor, grace=0.15, hard_timeout=3.0) is True
        reaped = proc.wait(timeout=15.0)
        assert (reaped == 0) if mode == "normal" else (reaped < 0)
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
        assert marker_path.exists()
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_inner_cleanup_failure_exit_code_and_producer_preserve_scratch(tmp_path, monkeypatch, capsys):
    # Exercise the actual embedded runner entrypoint: a cleanup failure must not
    # look like an ordinary probe result, or the producer would delete scratch.
    scratch = tmp_path / "runner-scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    namespace["main"] = lambda: namespace["run"]([sys.executable, "-c", "pass"], timeout=5.0) and None
    real_inner_stop = namespace["_stop_owned_process"]
    def unconfirmed_inner(*args, **kwargs):
        assert real_inner_stop(*args, **kwargs) is True
        assert args[0].wait(timeout=10.0) == 0
        raise namespace["ProcessCleanupError"]("simulated unreaped inner descendant")
    namespace["_stop_owned_process"] = unconfirmed_inner
    assert namespace["_main_exit_code"]() == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
    payload = json.loads(capsys.readouterr().out)
    assert payload["processCleanupFailed"] is True
    assert "owned process-group cleanup failed" in payload["runnerError"]
    assert payload["commands"] == []  # cleanup failure aborts before a success is recorded

    # Producer handling of that dedicated exit code preserves both scratch and
    # the original failure; it emits no receipt and never runs rmtree.
    root = tmp_path / "producer-cleanup-failure"
    preserved = None
    try:
        def inner_failed(argv, **kwargs):
            return receipts.subprocess.CompletedProcess(argv, receipts.RUNNER_CLEANUP_FAILURE_EXIT,
                                                       "{\"runnerError\":\"simulated unreaped inner descendant\"}\n", "")
        monkeypatch.setattr(receipts, "_run_owned_process", inner_failed)
        with pytest.raises(receipts.ProcessCleanupError) as caught:
            receipts._run_non_l8(root, ROOT, _frozen_evidence(), {}, {})
        text = str(caught.value)
        assert "could not be cleaned up (exit 86)" in text and "simulated unreaped inner descendant" in text
        assert "scratch preserved at " in text and "death of the owned process group was not confirmed" in text
        preserved = Path(text.split("scratch preserved at ", 1)[1].split(" because death of the owned process group", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (root / "receipts").exists()
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)


def test_fresh_generation_disables_real_gh_telemetry_only_for_non_l8_and_leaves_no_scratch(fresh_root):
    manifest = _read_json(fresh_root / "manifest.json")
    assert manifest["frozenEvidenceInput"]["mode"] == "verified_fixture_extraction"
    paths = sorted((fresh_root / "receipts").glob("EV-L*.json"))
    assert len(paths) == 68
    non_l8 = l8 = 0
    for receipt_path in paths:
        rec = _read_json(receipt_path)
        keys = rec["environment"]["envWhitelist"]
        observed = rec["observed"]["environment"]
        assert keys == sorted(keys) == observed["envKeys"]
        cwd = Path(observed["cwd"])
        assert cwd.name == "project" and not cwd.parent.exists(), "producer scratch leaked: " + str(cwd.parent)
        if rec["lane"] == "L8":
            l8 += 1
            assert len(keys) == 13 and "GH_TELEMETRY" not in keys
            assert "processTreeSupervised" not in rec["stateDiff"]
            assert rec["stateDiff"]["processGroupSupervised"] is True
            assert rec["stateDiff"]["processGroupAnchoring"] == "identity_anchored_non_reaping_unreaped_leader"
            assert rec["stateDiff"]["processGroupScope"] == receipts.OWNED_PROCESS_GROUP_SCOPE
            assert any("identity-anchored and non-reaping" in item and "setsid/start_new_session" in item for item in rec["limitations"])
            assert all("non-L8 probes set GH_TELEMETRY" not in item for item in rec["limitations"])
        else:
            non_l8 += 1
            assert "GH_TELEMETRY" in keys and "non-L8 gh telemetry disabled" in rec["environment"]["mode"]
            assert any("set GH_TELEMETRY=false for real gh readiness invocations only" in item for item in rec["limitations"])
            assert "processTreeSupervised" not in rec["stateDiff"]
            assert rec["stateDiff"]["processGroupSupervised"] is True
            assert rec["stateDiff"]["processGroupAnchoring"] == "identity_anchored_non_reaping_unreaped_leader"
            assert rec["stateDiff"]["processGroupScope"] == receipts.OWNED_PROCESS_GROUP_SCOPE
            assert any("identity-anchored and non-reaping" in item and "setsid/start_new_session" in item for item in rec["limitations"])
            raw = _read_json(fresh_root / "raw" / rec["receiptId"] / "runner-stdout.txt")
            assert raw["environment"]["envKeys"] == keys and "GH_TELEMETRY" in raw["environment"]["envKeys"]
            # The assertion is about supervision and truthful recorded state, not
            # forcing every live probe to pass. In a synthetic git snapshot the
            # doctor pins can legitimately diverge; raw and normalized must agree.
            assert raw["allCommandsExitZero"] == all(c["exitCode"] == 0 for c in raw["commands"])
            assert raw["passed"] is (rec["comparison"]["result"] == "match")
    assert (non_l8, l8) == (63, 5)
    # The retained recorder output for the intentional EV-L8-016 divergence
    # remains the measured outcome, not a forced global pass.
    failure = _receipt(fresh_root, "EV-L8-016")
    assert failure["comparison"]["result"] == "divergence" and failure["commands"][0]["exitCode"] == 1


def test_producer_owned_process_reaps_stubborn_group_members_on_timeout_and_normal_lingering_exit(tmp_path, monkeypatch):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    timeout_pid, timeout_tick, timeout_parent_pid = tmp_path / "child.pid", tmp_path / "timeout-ticks.txt", tmp_path / "parent.pid"
    linger_pid, linger_tick, linger_parent_pid = tmp_path / "linger-child.pid", tmp_path / "linger-ticks.txt", tmp_path / "linger-parent.pid"
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, timeout_pid, timeout_tick, timeout_parent_pid):
            with pytest.raises(receipts.OwnedProcessTimeout) as caught:
                receipts._run_owned_process(_owned_tree_args(scripts, "stubborn_parent.py", timeout_pid, timeout_tick, timeout_parent_pid), cwd=tmp_path, env=dict(os.environ), timeout=1.0, timeout_grace=0.15, hard_timeout=1.0)
        assert caught.value.timeout == 1.0
        child_pid = int(timeout_pid.read_text(encoding="utf-8"))
        parent_pid = int(timeout_parent_pid.read_text(encoding="utf-8"))
        assert not _pid_alive(child_pid) and not _pid_alive(parent_pid)
        tick_before = timeout_tick.read_text(encoding="utf-8")
        time.sleep(0.12)
        assert timeout_tick.read_text(encoding="utf-8") == tick_before

        completed = receipts._run_owned_process(_owned_tree_args(scripts, "lingering_parent.py", linger_pid, linger_tick, linger_parent_pid), cwd=tmp_path, env=dict(os.environ), timeout=120.0, timeout_grace=0.15, hard_timeout=1.0)
        assert completed.returncode == 0 and "parent-finished" in completed.stdout and completed.stderr == ""
        lingering_pid = int(linger_pid.read_text(encoding="utf-8"))
        lingering_parent = int(linger_parent_pid.read_text(encoding="utf-8"))
        assert not _pid_alive(lingering_pid) and not _pid_alive(lingering_parent)
        linger_before = linger_tick.read_text(encoding="utf-8")
        time.sleep(0.12)
        assert linger_tick.read_text(encoding="utf-8") == linger_before
    finally:
        _force_cleanup_owned_pidfiles(timeout_pid, timeout_parent_pid, linger_pid, linger_parent_pid)


# --- Round-14: identity-anchored non-reaping supervision regressions ---


def test_stub_readiness_failure_reaps_disposable_group_without_poll_or_orphan(tmp_path, monkeypatch):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    pid_path, tick_path, parent_pid_path = tmp_path / "child.pid", tmp_path / "ticks.txt", tmp_path / "parent.pid"
    never_ready = tmp_path / "readiness-sentinel-that-is-never-created"
    with pytest.raises(AssertionError, match="readiness exceeded"):
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, startup_timeout=6.0, force_wait_for=never_ready) as ready:
            receipts._run_owned_process(_owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path), cwd=tmp_path, env=dict(os.environ), timeout=120.0, timeout_grace=0.5, hard_timeout=2.0)
    # The wrapper never called Popen.poll/wait during readiness.  Its failure
    # path killed the disposable group through the still-unreaped fixture
    # leader and then reaped that leader; the child writer must also be gone.
    assert ready["proc"].returncode == -signal.SIGKILL
    parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
    child_pid = int(pid_path.read_text(encoding="utf-8"))
    assert parent_pid > 0 and child_pid > 0 and parent_pid != child_pid
    assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    before = _tick_value(tick_path)
    assert before is not None
    time.sleep(0.12)
    assert _tick_value(tick_path) == before


def test_cold_unrelated_live_victim_group_is_never_signalled_without_current_verified_anchor(tmp_path, monkeypatch):
    victim = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        assert os.getpgid(victim.pid) == victim.pid
        namespace = _archived_runner_ownership_namespace(tmp_path)
        class Foreign:
            pid = victim.pid
            returncode = None
        class AlreadyReaped:
            pid = victim.pid
            returncode = -9
        calls = []
        def spy(pgid, sig):
            calls.append((pgid, int(sig)))
            raise AssertionError("numeric PGID signal attempted without a valid current anchor")
        with monkeypatch.context() as patch:
            patch.setattr(receipts.os, "killpg", spy)
            anchor = receipts._capture_leader_anchor(victim)
            assert anchor["pid"] == anchor["pgid"] == victim.pid and anchor["start"]
            for stop, error_type in ((receipts._stop_owned_process, receipts.ProcessCleanupError), (namespace["_stop_owned_process"], namespace["ProcessCleanupError"])):
                with pytest.raises(error_type, match="without a positively captured"):
                    stop(Foreign())
                with pytest.raises(error_type, match="identity mismatch"):
                    stop(Foreign(), {"pid": victim.pid, "pgid": victim.pid, "start": "deliberately-wrong-start-token"})
                with pytest.raises(error_type, match="was reaped"):
                    stop(AlreadyReaped(), anchor)
            assert calls == [], "a foreign numeric group received a signal"
        assert victim.poll() is None and _pid_alive(victim.pid), "the unrelated live victim was harmed"
    finally:
        victim.kill()
        victim.wait(timeout=15.0)


def test_unavailable_snapshot_fails_closed_without_signal_and_verified_anchor_then_cleans_real_group(tmp_path, monkeypatch):
    proc = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    anchor = None
    try:
        anchor = receipts._capture_leader_anchor(proc)
        calls = []
        def forbidden_signal(pgid, sig):
            calls.append((pgid, int(sig)))
            raise AssertionError("must not signal when the fresh snapshot is unavailable")
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_read_process_snapshot", lambda: (None, "simulated ps snapshot unavailable"))
            patch.setattr(receipts.os, "killpg", forbidden_signal)
            with pytest.raises(receipts.ProcessCleanupError, match="cannot verify anchored owned group.*no numeric signal sent"):
                receipts._stop_owned_process(proc, anchor, grace=0.1, hard_timeout=0.2)
            assert calls == []
        # Restoring a real snapshot allows the normal anchored cleanup path.
        assert proc.poll() is None
        assert receipts._stop_owned_process(proc, anchor, grace=0.3, hard_timeout=2.0) is True
        assert proc.wait(timeout=15.0) < 0  # terminated by the anchored cleanup signal
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=15.0)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_raw_interruption_after_verified_reap_retains_true_attribution_without_resignalling(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    error_type = receipts.ProcessCleanupError if copy_name == "module" else namespace["ProcessCleanupError"]
    owner = receipts if copy_name == "module" else namespace
    real_cleanup = owner["_cleanup_and_reap_owned_process"] if copy_name == "embedded" else owner._cleanup_and_reap_owned_process
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "reap-child.pid", scratch / "reap-ticks.txt", tmp_path / "reap-parent.pid", tmp_path / "reap-term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_exiting_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    attempts = []
    def interrupt_only_after_real_reap(p, anchor, *, grace, hard_timeout):
        attempts.append(time.monotonic())
        result = real_cleanup(p, anchor, grace=grace, hard_timeout=hard_timeout)
        if len(attempts) == 1:
            raise _InjectedCleanupInterruption("injected raw escape after real verified drain and reap")
        return result
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_exiting_parent.py",)) as ready:
            with monkeypatch.context() as patch:
                if copy_name == "module":
                    patch.setattr(receipts, "_cleanup_and_reap_owned_process", interrupt_only_after_real_reap)
                else:
                    patch.setitem(namespace, "_cleanup_and_reap_owned_process", interrupt_only_after_real_reap)
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=20.0, grace=0.2, hard_timeout=2.0)
            proc = ready["proc"]
        assert len(attempts) == 2
        assert caught.value.owned_group_verified is True
        assert isinstance(caught.value.__cause__, _InjectedCleanupInterruption)
        assert "cleanup is reported failed" in str(caught.value) and "verified drained and reaped" in str(caught.value)
        assert proc.returncode == 0
        assert proc._owned_stop_state["drained_verified"] is True and proc._owned_stop_state["reaped_verified"] is True
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert marker_path.exists()
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)


# --- Round-16: record-only embedded handler, bounded interruption stages, reserved reporting/exit attribution ---


def _without_docstrings_or_annotations(node):
    node = copy.deepcopy(node)
    for child in ast.walk(node):
        if isinstance(child, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if child.body and isinstance(child.body[0], ast.Expr) and isinstance(child.body[0].value, ast.Constant) and isinstance(child.body[0].value.value, str):
                child.body = child.body[1:]
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not child.body:
                continue
            for arg in (*child.args.posonlyargs, *child.args.args, *child.args.kwonlyargs):
                arg.annotation = None
            if child.args.vararg is not None:
                child.args.vararg.annotation = None
            if child.args.kwarg is not None:
                child.args.kwarg.annotation = None
            if isinstance(child, ast.FunctionDef):
                child.returns = None
    return ast.dump(node, include_attributes=False)


def test_embedded_and_module_supervisor_helpers_are_normalized_ast_equivalent_and_runner_sha_is_dynamic():
    module_ast = ast.parse(Path(receipts.__file__).read_text(encoding="utf-8"))
    embedded_ast = ast.parse(receipts.RUNNER_BYTES.decode("utf-8"))
    def top_level(tree):
        return {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    module_nodes, embedded_nodes = top_level(module_ast), top_level(embedded_ast)
    shared = sorted((set(module_nodes) & set(embedded_nodes)) - {"_run_owned_process"})
    required = {"ProcessCleanupError", "_OwnedTermination", "_on_owned_termination", "_checkpoint_owned_termination", "_read_process_snapshot", "_capture_leader_anchor", "_owned_group_snapshot", "_signal_anchored_group", "_new_owned_stop_state", "_ensure_owned_stop_state", "_stop_owned_process_impl", "_stop_owned_process", "_cleanup_and_reap_owned_process", "_run_anchored_cleanup", "_join_readers_after_cleanup", "_finalize_owned_process"}
    assert required <= set(shared)
    assert receipts.RUNNER_SHA256 == hashlib.sha256(receipts.RUNNER_BYTES).hexdigest()
    assert receipts.RUNNER_CLEANUP_FAILURE_EXIT == 86
    for name in shared:
        assert _without_docstrings_or_annotations(module_nodes[name]) == _without_docstrings_or_annotations(embedded_nodes[name]), name


def _exception_cause_chain(exc):
    seen = []
    while exc is not None and exc not in seen:
        seen.append(exc)
        exc = exc.__cause__
    return seen


def _fixture_cleanup_unreaped_proc(proc):
    """Dispose only this fresh fixture-owned group after its leader was never reaped.

    A group that has already vanished raises ESRCH; on macOS a group with only
    zombies left raises EPERM. Both prove there is no live owned group member to
    signal, so reap the kept leader with a fixed bound instead. Unexpected cleanup
    failures raise when the test passed, or annotate the active test failure rather
    than replacing it; callers put the pidfiles sweep in a nested finally."""
    if proc is None or proc.returncode is not None:
        return
    active_failure = sys.exc_info()[1]
    cleanup_error = None
    def remember(exc):
        nonlocal cleanup_error
        if cleanup_error is None:
            cleanup_error = exc
        else:
            cleanup_error.add_note("additional fixture cleanup error: %r" % (exc,))
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    except BaseException as exc:
        remember(exc)
    try:
        proc.wait(timeout=15.0)
    except subprocess.TimeoutExpired as first_timeout:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        except BaseException as kill_exc:
            remember(kill_exc)
        try:
            proc.wait(timeout=5.0)
        except BaseException as final_exc:
            final_exc.add_note("fixture leader first reap wait also timed out after 15s")
            remember(final_exc)
    except BaseException as exc:
        remember(exc)
    if cleanup_error is not None:
        if active_failure is not None:
            active_failure.add_note("fixture cleanup also failed without masking the primary failure: %r" % (cleanup_error,))
        else:
            raise cleanup_error


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
@pytest.mark.parametrize("stage", ["pre-term", "term-delivery", "term-grace", "kill-delivery", "kill-verification"])
def test_repeated_interruption_at_every_cleanup_stage_is_bounded_unverified_then_real_cleanup_succeeds(tmp_path, monkeypatch, copy_name, stage):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    owner = receipts if copy_name == "module" else namespace
    real_stop, error_type, timeout_type = (receipts._stop_owned_process, receipts.ProcessCleanupError, receipts.OwnedProcessTimeout) if copy_name == "module" else (namespace["_stop_owned_process"], namespace["ProcessCleanupError"], namespace["OwnedProcessTimeout"])
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "child.pid", scratch / "ticks.txt", tmp_path / "parent.pid", tmp_path / "term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    real_signal = receipts._signal_anchored_group if copy_name == "module" else namespace["_signal_anchored_group"]
    real_snapshot = receipts._owned_group_snapshot if copy_name == "module" else namespace["_owned_group_snapshot"]
    interrupted = {"signals": 0}
    marked = {"term_delivered": False, "kill_delivered": False}
    def injected_boundary(p, anchor, sig):
        if stage == "term-delivery" and sig == signal.SIGTERM:
            interrupted["signals"] += 1
            raise _InjectedCleanupInterruption("injected at TERM delivery %d" % interrupted["signals"])
        if stage == "kill-delivery" and sig == signal.SIGKILL:
            interrupted["signals"] += 1
            raise _InjectedCleanupInterruption("injected at KILL delivery %d" % interrupted["signals"])
        result = real_signal(p, anchor, sig)
        if sig == signal.SIGTERM:
            marked["term_delivered"] = True
        if sig == signal.SIGKILL:
            marked["kill_delivered"] = True
        return result
    def injected_snapshot(p, anchor):
        if stage == "pre-term" and not marked["term_delivered"]:
            interrupted["signals"] += 1
            raise _InjectedCleanupInterruption("injected before TERM verification %d" % interrupted["signals"])
        if stage == "term-grace" and marked["term_delivered"]:
            interrupted["signals"] += 1
            raise _InjectedCleanupInterruption("injected in term grace snapshot %d" % interrupted["signals"])
        if stage == "kill-verification" and marked["kill_delivered"]:
            interrupted["signals"] += 1
            raise _InjectedCleanupInterruption("injected in kill verification snapshot %d" % interrupted["signals"])
        return real_snapshot(p, anchor)
    proc = None
    preserved = None
    try:
        if copy_name == "module":
            monkeypatch.setattr(receipts, "_signal_anchored_group", injected_boundary)
            monkeypatch.setattr(receipts, "_owned_group_snapshot", injected_snapshot)
        else:
            namespace["_signal_anchored_group"] = injected_boundary
            namespace["_owned_group_snapshot"] = injected_snapshot
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_parent.py",)) as ready:
            started = time.monotonic()
            with pytest.raises(error_type) as caught:
                _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=0.35, grace=0.1, hard_timeout=3.0)
            elapsed = time.monotonic() - started
            proc = ready["proc"]
            assert not isinstance(caught.value, timeout_type)
            assert caught.value.owned_group_verified is False
            assert interrupted["signals"] == 8
            assert elapsed < 4.0
            assert any(isinstance(exc, _InjectedCleanupInterruption) and ("injected before TERM verification 1" in str(exc) or "injected in term grace snapshot 1" in str(exc) or "injected at TERM delivery 1" in str(exc) or "injected at KILL delivery 1" in str(exc) or "injected in kill verification snapshot 1" in str(exc)) for exc in _exception_cause_chain(caught.value))
            # Never poll here: even a dead leader must remain unreaped until a fresh snapshot verifies the owned group.
            assert proc.returncode is None and _pid_alive(proc.pid)
            child_pid = int(pid_path.read_text(encoding="utf-8"))
            if stage in ("pre-term", "term-delivery"):
                assert not marker_path.exists()
            else:
                deadline = time.monotonic() + 5.0
                while not marker_path.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                assert marker_path.exists()
            if stage == "kill-verification":
                # SIGKILL was delivered before each verification snapshot was interrupted. The leader stays unreaped, but the writer must die; observe death with a bounded wait instead of asserting immediate liveness.
                assert _wait_dead(child_pid, timeout=5.0)
            else:
                # Every pre-KILL interruption left SIGKILL undelivered; the TERM-ignoring writer is still alive.
                assert _pid_alive(child_pid)
        if copy_name == "module":
            monkeypatch.setattr(receipts, "_signal_anchored_group", real_signal)
            monkeypatch.setattr(receipts, "_owned_group_snapshot", real_snapshot)
        else:
            namespace["_signal_anchored_group"] = real_signal
            namespace["_owned_group_snapshot"] = real_snapshot
        assert hasattr(proc, "_owned_stop_state")
        del proc._owned_stop_state
        anchor = receipts._capture_leader_anchor(proc)
        assert real_stop(proc, anchor, grace=0.15, hard_timeout=3.0) is True
        assert proc.wait(timeout=15.0) < 0
        assert _wait_dead(child_pid) and _wait_dead(int(parent_pid_path.read_text(encoding="utf-8")))
        assert marker_path.exists()
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)


class _BoundedReapStub:
    def __init__(self, *, timeout_once=True):
        self.pid = 424242
        self.returncode = None
        self.timeout_once = timeout_once
        self.timeouts = []
        self.kill_calls = 0

    def wait(self, timeout):
        self.timeouts.append(timeout)
        if self.timeout_once and len(self.timeouts) == 1:
            raise subprocess.TimeoutExpired("fixture leader", timeout)
        self.returncode = -9
        return -9

    def kill(self):
        self.kill_calls += 1


def test_fixture_cleanup_bounds_reap_and_escalates_on_timeout(monkeypatch):
    proc = _BoundedReapStub()
    signals = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: signals.append((pid, sig)))
    _fixture_cleanup_unreaped_proc(proc)
    assert signals == [(424242, signal.SIGKILL)]
    assert proc.timeouts == [15.0, 5.0] and proc.kill_calls == 1 and proc.returncode == -9


@pytest.mark.parametrize("expected_error", [ProcessLookupError, PermissionError], ids=["vanished", "zombie_only"])
def test_fixture_cleanup_tolerates_vanished_or_zombie_group_errors_and_reaps(monkeypatch, expected_error):
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    real_killpg = os.killpg
    calls = []
    def kill_then_raise(pid, sig):
        calls.append((pid, sig))
        real_killpg(pid, sig)
        raise expected_error()
    monkeypatch.setattr(os, "killpg", kill_then_raise)
    try:
        _fixture_cleanup_unreaped_proc(proc)
        assert calls == [(proc.pid, signal.SIGKILL)]
        assert proc.returncode is not None and proc.returncode < 0
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass


def test_fixture_cleanup_unexpected_error_is_not_swallowed_or_masks_primary_failure(monkeypatch):
    failure = OSError(errno.EINVAL, "unexpected fixture killpg failure")
    calls = []
    def raise_unexpected(pid, sig):
        calls.append((pid, sig))
        raise failure
    monkeypatch.setattr(os, "killpg", raise_unexpected)
    with pytest.raises(AssertionError) as caught:
        try:
            assert False, "primary assertion remains visible"
        finally:
            _fixture_cleanup_unreaped_proc(_BoundedReapStub(timeout_once=False))
    assert "primary assertion remains visible" in str(caught.value)
    assert any("fixture cleanup also failed" in note and "unexpected fixture killpg failure" in note for note in caught.value.__notes__)
    direct = _BoundedReapStub(timeout_once=False)
    with pytest.raises(OSError) as propagated:
        _fixture_cleanup_unreaped_proc(direct)
    assert propagated.value is failure
    assert calls == [(424242, signal.SIGKILL), (424242, signal.SIGKILL)]
    assert direct.returncode == -9


@contextmanager
def _record_only_embedded_sigterm(namespace: dict):
    """Install the embedded runner's real record-only handler in this test process, restoring it afterwards."""
    old_handler = signal.getsignal(signal.SIGTERM)
    namespace["_OWNED_TERMINATION_PENDING"] = 0
    namespace["_OWNED_TERMINATION_DEFERRED"] = False
    signal.signal(signal.SIGTERM, namespace["_on_owned_termination"])
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, old_handler)


def test_real_sigterm_after_spawn_and_readers_is_structured_rc86_and_group_reaped_embedded(tmp_path, monkeypatch, capsys):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api("embedded", namespace)
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "setup-child.pid", scratch / "setup-ticks.txt", tmp_path / "setup-parent.pid", tmp_path / "setup-term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    namespace["main"] = lambda: namespace["_run_owned_process"](argv, cwd=tmp_path, env=env, timeout=20.0, grace=0.25, hard_timeout=2.0)
    real_start = namespace["_start_output_reader"]
    started_readers = []
    signalled_at = {"elapsed_before_signal": None}
    def start_then_interrupt_after_both_readers(stream, sink):
        reader = real_start(stream, sink)
        started_readers.append(reader)
        if len(started_readers) == 2:
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                if _tick_value(tick_path) is not None and parent_pid_path.exists() and pid_path.exists():
                    break
                time.sleep(0.01)
            else:
                raise AssertionError("inner TERM-ignoring group did not become ready inside the post-reader setup hook")
            signalled_at["elapsed_before_signal"] = time.monotonic()
            os.kill(os.getpid(), signal.SIGTERM)
        return reader
    namespace["_start_output_reader"] = start_then_interrupt_after_both_readers
    try:
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
            elapsed = time.monotonic() - signalled_at["elapsed_before_signal"]
        out = capsys.readouterr().out
        lines = out.strip().splitlines()
        assert len(lines) == 1
        payload = json.loads(lines[0])
        assert rc == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
        assert payload["processCleanupFailed"] is True and payload["ownedGroupVerified"] is True
        assert "interrupted during setup" in payload["runnerError"] and "verified drained and reaped" in payload["runnerError"] and "cleanup is reported failed" in payload["runnerError"]
        assert len(started_readers) == 2
        assert namespace["_OWNED_TERMINATION_DEFERRED"] is True and namespace["_OWNED_TERMINATION_PENDING"] == 0
        assert marker_path.exists(), "the TERM-ignoring inner writer never observed cleanup TERM"
        assert elapsed < 5.0
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_module_interruption_during_setup_after_readers_cleans_anchored_group_and_preserves_truth(tmp_path, monkeypatch):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "module-setup-child.pid", scratch / "module-setup-ticks.txt", tmp_path / "module-setup-parent.pid", tmp_path / "module-setup-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    real_capture = receipts._capture_leader_anchor
    calls = []
    def interrupted_setup_capture(p):
        calls.append(p.pid)
        if len(calls) == 1:
            raise _InjectedCleanupInterruption("module setup after Popen and readers")
        return real_capture(p)
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_parent.py",)) as ready:
            with monkeypatch.context() as patch:
                patch.setattr(receipts, "_capture_leader_anchor", interrupted_setup_capture)
                started = time.monotonic()
                with pytest.raises(receipts.ProcessCleanupError) as caught:
                    _call_owned_supervisor("module", namespace, argv, cwd=tmp_path, env=env, timeout=20.0, grace=0.25, hard_timeout=2.0)
                elapsed = time.monotonic() - started
            proc = ready["proc"]
        assert len(calls) == 2
        assert caught.value.owned_group_verified is True
        assert isinstance(caught.value.__cause__, _InjectedCleanupInterruption)
        assert "interrupted during setup" in str(caught.value) and "verified drained and reaped" in str(caught.value)
        assert proc.returncode is not None and proc.returncode < 0
        assert elapsed < 5.0
        assert marker_path.exists()
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_real_sigterm_during_cleanup_failure_reporting_preserves_structured_rc86_and_producer_scratch(tmp_path, monkeypatch, capsys):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    pid_path, tick_path, parent_pid_path = tmp_path / "report-exit86.pid", tmp_path / "report-exit86-tick.txt", tmp_path / "report-exit86-parent.pid"
    env = dict(os.environ)
    argv = _owned_tree_args(scripts, "term_exit86.py", pid_path, tick_path, parent_pid_path)
    namespace["main"] = lambda: namespace["_run_owned_process"](argv, cwd=tmp_path, env=env, timeout=0.35, grace=0.8, hard_timeout=2.0)
    real_dumps = json.dumps
    reporting_signals = []
    def sigterm_while_formatting_failure(payload, *args, **kwargs):
        if isinstance(payload, dict) and payload.get("processCleanupFailed") is True:
            reporting_signals.append(dict(payload))
            os.kill(os.getpid(), signal.SIGTERM)
        return real_dumps(payload, *args, **kwargs)
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_exit86.py",)) as ready:
            with _record_only_embedded_sigterm(namespace):
                with monkeypatch.context() as patch:
                    patch.setattr(json, "dumps", sigterm_while_formatting_failure)
                    started = time.monotonic()
                    rc = namespace["_main_exit_code"]()
                    elapsed = time.monotonic() - started
                proc = ready["proc"]
                # The handler has been restored; the scheduling pending count is the evidence that SIGTERM landed in reporting.
                assert namespace["_OWNED_TERMINATION_PENDING"] == 1 and namespace["_OWNED_TERMINATION_DEFERRED"] is False
        out = capsys.readouterr().out
        lines = out.strip().splitlines()
        assert len(lines) == 1
        payload = json.loads(lines[0])
        assert rc == 86 and len(reporting_signals) == 1
        assert payload["processCleanupFailed"] is True and payload["ownedGroupVerified"] is True
        assert "reserved cleanup-failure exit 86" in payload["runnerError"] and "never an ordinary timeout or success" in payload["runnerError"] and payload["runnerError"].endswith(": ")
        assert proc.returncode == 86
        assert elapsed < 5.0
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid)
    finally:
        try:
            _fixture_cleanup_unreaped_proc(proc)
        finally:
            _cleanup_owned_pidfiles(pid_path, parent_pid_path)

    # A structured rc86 from the producer's supervisor path is itself a
    # cleanup-failure result even when the reported failure happened while
    # formatting output after the owned group was verified drained/reaped.
    root = tmp_path / "producer-reporting-sigterm"
    producer_argv = ["archived-runner", "TEST", "IVR-001"]
    def returned_reserved_report(*_args, **_kwargs):
        return subprocess.CompletedProcess(producer_argv, 86, json.dumps({"processCleanupFailed": True, "runnerError": "cleanup-failure exit was being reported when SIGTERM arrived"}), "")
    preserved = None
    try:
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_run_owned_process", returned_reserved_report)
            with pytest.raises(receipts.ProcessCleanupError) as caught:
                receipts._run_non_l8(root, ROOT, _frozen_evidence(), {}, {})
        text = str(caught.value)
        assert "inner owned process group could not be cleaned up (exit 86)" in text and "scratch preserved at " in text
        preserved = Path(text.split("scratch preserved at ", 1)[1].split(" because death of the owned process group", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (root / "receipts").exists()
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)



def test_anchored_supervisor_preserves_large_output_unicode_replacement_partial_timeout_and_pipe_holders(tmp_path):
    env = dict(os.environ)
    large = receipts._run_owned_process([sys.executable, "-I", "-c", "import sys; sys.stdout.write('x' * 1500000); sys.stderr.write('done-err'); sys.exit(7)"], cwd=tmp_path, env=env, timeout=20.0)
    assert large.returncode == 7 and len(large.stdout) == 1500000 and set(large.stdout) == {"x"} and large.stderr == "done-err"
    replaced = receipts._run_owned_process([sys.executable, "-I", "-c", "import sys; sys.stdout.buffer.write(bytes([97,255,98]))"], cwd=tmp_path, env=env, timeout=20.0)
    assert replaced.returncode == 0 and replaced.stdout == "a�b" and replaced.stderr == ""
    partial_code = "import sys, time; sys.stdout.buffer.write('hello-☃'.encode('utf-8') + bytes([10])); sys.stdout.buffer.flush(); sys.stderr.write('err-part'); sys.stderr.flush(); time.sleep(60)"
    started = time.monotonic()
    with pytest.raises(receipts.OwnedProcessTimeout) as caught:
        receipts._run_owned_process([sys.executable, "-I", "-c", partial_code], cwd=tmp_path, env=env, timeout=4.0, timeout_grace=0.2, hard_timeout=2.0)
    elapsed = time.monotonic() - started
    assert caught.value.timeout == 4.0 and caught.value.stdout == "hello-☃\n" and caught.value.stderr == "err-part"
    assert 4.0 <= elapsed < 20.0

    # A detached new-session descendant that inherits stdout/stderr keeps the
    # pipes open beyond the leader exit.  Cleanup only claims the owned group,
    # so supervised capture must surface a bounded timeout, never a false pass.
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    holder_pid, holder_tick, holder_parent = tmp_path / "holder-child.pid", tmp_path / "holder-ticks.txt", tmp_path / "holder-parent.pid"
    try:
        started = time.monotonic()
        with pytest.raises(receipts.OwnedProcessTimeout) as held:
            receipts._run_owned_process(_owned_tree_args(scripts, "pipe_holder_parent.py", holder_pid, holder_tick, holder_parent), cwd=tmp_path, env=env, timeout=3.0, timeout_grace=0.2, hard_timeout=2.0)
        elapsed = time.monotonic() - started
        assert held.value.timeout == 3.0 and held.value.stdout == "parent-finished\n" and held.value.stderr == ""
        assert 3.0 <= elapsed < 20.0
        writer_pid = int(holder_pid.read_text(encoding="utf-8"))
        parent_pid = int(holder_parent.read_text(encoding="utf-8"))
        assert writer_pid != parent_pid and not _pid_alive(parent_pid)
        before = _wait_for_tick(holder_tick)
        assert _pid_alive(writer_pid) and os.getpgid(writer_pid) == writer_pid
        assert _wait_tick_changes(holder_tick, before, timeout=15.0), "detached pipe holder stopped ticking unexpectedly"
    finally:
        _cleanup_owned_pidfiles(holder_pid, holder_parent)


# --- Round-15: interruption-safe anchored cleanup, truthful rc86, malformed ps bytes, zombie-only EPERM ---


class _InjectedCleanupInterruption(BaseException):
    """Disposable signal-handler interruption delivered only to this test process."""


def _call_owned_supervisor(copy_name: str, namespace: dict, argv, *, cwd: Path, env: dict, timeout: float, grace: float, hard_timeout: float):
    if copy_name == "module":
        return receipts._run_owned_process(argv, cwd=cwd, env=env, timeout=timeout, timeout_grace=grace, hard_timeout=hard_timeout)
    return namespace["_run_owned_process"](argv, cwd=cwd, env=env, timeout=timeout, grace=grace, hard_timeout=hard_timeout)


def _owned_supervisor_api(copy_name: str, namespace: dict):
    if copy_name == "module":
        return receipts._run_owned_process, receipts._stop_owned_process, receipts.ProcessCleanupError, receipts.OwnedProcessTimeout
    return namespace["_run_owned_process"], namespace["_stop_owned_process"], namespace["ProcessCleanupError"], namespace["OwnedProcessTimeout"]


@contextmanager
def _sigterm_supervisor_after_term_marker(marker_path: Path, interruption_factory, *, burst: int = 1, interval: float = 0.04, timeout: float = 20.0, handler_override=None):
    """Deliver real SIGTERM to the supervising test process once cleanup signals the child.

    The stub writer writes marker_path from its own SIGTERM handler, then ignores
    TERM and stays live until cleanup's SIGKILL.  The watcher therefore lands its
    signal(s) during the anchored grace window, never before cleanup started.
    The original test-process handler is restored only after the watcher thread
    is joined.  A context failure before the marker appears stops the watcher
    without sending any signal.
    """
    sent = []
    errors = []
    stop = threading.Event()
    old_handler = signal.getsignal(signal.SIGTERM)

    def handler(signum, frame):
        raise interruption_factory()

    signal.signal(signal.SIGTERM, handler if handler_override is None else handler_override)

    def watch():
        try:
            deadline = time.monotonic() + timeout
            while not marker_path.exists() and not stop.is_set() and time.monotonic() < deadline:
                time.sleep(0.005)
            if stop.is_set() or not marker_path.exists():
                return
            for index in range(burst):
                if index:
                    until = time.monotonic() + interval
                    while time.monotonic() < until and not stop.is_set():
                        time.sleep(0.002)
                    if stop.is_set():
                        break
                sent.append(time.monotonic())
                os.kill(os.getpid(), signal.SIGTERM)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=watch, name="test-sigterm-during-cleanup", daemon=True)
    thread.start()
    try:
        yield sent, errors
    finally:
        stop.set()
        thread.join(timeout=5.0)
        if thread.is_alive():
            raise AssertionError("test SIGTERM watcher failed to stop before handler restoration")
        signal.signal(signal.SIGTERM, old_handler)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
@pytest.mark.parametrize("mode,parent_name,timeout", [("timeout", "term_marker_parent.py", 0.35), ("normal", "term_marker_exiting_parent.py", 20.0)])
def test_cleanup_sigterm_is_shielded_for_normal_and_timeout_exit_both_copies(tmp_path, monkeypatch, copy_name, mode, parent_name, timeout):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "child.pid", scratch / "ticks.txt", tmp_path / "parent.pid", tmp_path / "term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    interruption_type = namespace["_OwnedTermination"] if copy_name == "embedded" else _InjectedCleanupInterruption
    argv = _owned_tree_args(scripts, parent_name, pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    try:
        context = _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=(parent_name,)) if mode == "timeout" else monkeypatch.context()
        with context:
            with _sigterm_supervisor_after_term_marker(marker_path, lambda: interruption_type("real SIGTERM during cleanup")) as watcher:
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=timeout, grace=0.8, hard_timeout=2.0)
        sent, errors = watcher
        assert errors == [] and len(sent) == 1 and marker_path.exists()
        assert not isinstance(caught.value, timeout_type)
        assert isinstance(caught.value.__cause__, interruption_type)
        assert caught.value.owned_group_verified is True
        text = str(caught.value)
        assert "was interrupted" in text and "cleanup is reported failed" in text and "verified drained" in text
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert child_pid > 0 and parent_pid > 0
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_repeated_sigterm_during_cleanup_records_first_cause_and_still_reaps_both_copies(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "child.pid", scratch / "ticks.txt", tmp_path / "parent.pid", tmp_path / "term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    interruption_type = namespace["_OwnedTermination"] if copy_name == "embedded" else _InjectedCleanupInterruption
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_parent.py",)):
            with _sigterm_supervisor_after_term_marker(marker_path, lambda: interruption_type("repeated real SIGTERM during cleanup"), burst=4, interval=0.05) as watcher:
                started = time.monotonic()
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=0.35, grace=0.8, hard_timeout=2.0)
                elapsed = time.monotonic() - started
        sent, errors = watcher
        assert errors == [] and len(sent) == 4 and marker_path.exists()
        assert sent[-1] - sent[0] < 0.75
        assert elapsed < 6.0
        assert not isinstance(caught.value, timeout_type)
        assert isinstance(caught.value.__cause__, interruption_type)
        assert caught.value.owned_group_verified is True
        assert "cleanup is reported failed" in str(caught.value)
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_keyboardinterrupt_during_cleanup_runs_shielded_kill_and_reports_cleanup_failure(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path = tmp_path / "child.pid", scratch / "ticks.txt", tmp_path / "parent.pid"
    calls = []
    def injected_stop(*args, **kwargs):
        calls.append((args, kwargs))
        raise KeyboardInterrupt("injected KeyboardInterrupt during cleanup")
    if copy_name == "module":
        monkeypatch.setattr(receipts, "_stop_owned_process", injected_stop)
    else:
        namespace["_stop_owned_process"] = injected_stop
    argv = _owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path)
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path):
            with pytest.raises(error_type) as caught:
                _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=dict(os.environ), timeout=0.35, grace=0.5, hard_timeout=2.0)
        assert len(calls) == 1
        assert not isinstance(caught.value, timeout_type)
        assert isinstance(caught.value.__cause__, KeyboardInterrupt)
        assert caught.value.owned_group_verified is True
        assert "cleanup is reported failed" in str(caught.value)
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_sigterm_cleanup_failure_emits_embedded_exit86_json_and_preserves_producer_scratch(tmp_path, monkeypatch, capsys):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "runner-child.pid", scratch / "runner-ticks.txt", tmp_path / "runner-parent.pid", tmp_path / "runner-term-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    namespace["main"] = lambda: namespace["_run_owned_process"](argv, cwd=tmp_path, env=env, timeout=0.35, grace=0.8, hard_timeout=2.0)
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_parent.py",)):
            with _sigterm_supervisor_after_term_marker(marker_path, lambda: namespace["_OwnedTermination"]()) as watcher:
                rc = namespace["_main_exit_code"]()
        sent, errors = watcher
        assert errors == [] and len(sent) == 1 and marker_path.exists()
        assert rc == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
        payload = json.loads(capsys.readouterr().out)
        assert payload["processCleanupFailed"] is True and payload["ownedGroupVerified"] is True
        assert "was interrupted" in payload["runnerError"] and "cleanup is reported failed" in payload["runnerError"]
        assert payload["commands"] == []
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)

    # Producer side: a real embedded-style interruption in the supervisor must
    # enter _run_non_l8's cleanup-failure path and preserve scratch even though
    # the retry has already verified the owned group dead and reaped the leader.
    producer_pid, producer_tick = tmp_path / "producer-child.pid", tmp_path / "producer-ticks.txt"
    producer_parent, producer_marker = tmp_path / "producer-parent.pid", tmp_path / "producer-term-marker.txt"
    producer_env = dict(os.environ)
    producer_env["PACT_TEST_TERM_MARKER"] = str(producer_marker)
    producer_argv = _owned_tree_args(scripts, "term_marker_parent.py", producer_pid, producer_tick, producer_parent, writer_name="term_marker_writer.py")
    real_run = receipts._run_owned_process
    def interrupted_inner(_argv, *, cwd, env, timeout, timeout_grace=4.0, hard_timeout=3.0):
        return real_run(producer_argv, cwd=tmp_path, env=producer_env, timeout=0.35, timeout_grace=0.8, hard_timeout=2.0)
    monkeypatch.setattr(receipts, "_run_owned_process", interrupted_inner)
    root = tmp_path / "producer-interrupted-cleanup"
    preserved = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, producer_pid, producer_tick, producer_parent, parent_names=("term_marker_parent.py",)):
            with _sigterm_supervisor_after_term_marker(producer_marker, lambda: _InjectedCleanupInterruption("real SIGTERM during producer cleanup")) as watcher:
                with pytest.raises(receipts.ProcessCleanupError) as caught:
                    receipts._run_non_l8(root, ROOT, _frozen_evidence(), {}, {})
        sent, errors = watcher
        assert errors == [] and len(sent) == 1 and producer_marker.exists()
        text = str(caught.value)
        assert caught.value.owned_group_verified is True
        assert "was interrupted" in text and "cleanup is reported failed" in text and "scratch preserved at " in text
        assert "with verified anchored owned-group cleanup proof" in text and "death of the owned process group was not confirmed" not in text
        preserved = Path(text.split("scratch preserved at ", 1)[1].split(" with verified anchored owned-group cleanup proof", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (root / "receipts").exists()
        child_pid = int(producer_pid.read_text(encoding="utf-8"))
        parent_pid = int(producer_parent.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)
        _cleanup_owned_pidfiles(producer_pid, producer_parent)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_reserved_child_exit86_after_parent_timeout_is_cleanup_failure_not_timeout(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path = tmp_path / "exit86.pid", tmp_path / "exit86-tick.txt", tmp_path / "exit86-parent.pid"
    argv = _owned_tree_args(scripts, "term_exit86.py", pid_path, tick_path, parent_pid_path)
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_exit86.py",)):
            with pytest.raises(error_type) as caught:
                _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=dict(os.environ), timeout=0.35, grace=1.5, hard_timeout=2.0)
        assert not isinstance(caught.value, timeout_type)
        assert getattr(caught.value, "owned_group_verified", False) is True
        text = str(caught.value)
        assert "reserved cleanup-failure exit 86" in text and "never an ordinary timeout or success" in text
        pid = int(pid_path.read_text(encoding="utf-8"))
        assert not _pid_alive(pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_reserved_child_exit86_on_normal_exit_is_never_ordinary_success(tmp_path, monkeypatch, copy_name):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    argv = [sys.executable, "-I", "-c", "import sys; sys.stdout.write('cleanup-86-detail'); sys.stdout.flush(); sys.exit(86)"]
    with pytest.raises(error_type) as caught:
        _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=dict(os.environ), timeout=20.0, grace=0.2, hard_timeout=2.0)
    assert not isinstance(caught.value, timeout_type)
    assert getattr(caught.value, "owned_group_verified", False) is True
    text = str(caught.value)
    assert "exited" in text and "reserved cleanup-failure exit 86" in text and "never an ordinary timeout or success" in text


def test_embedded_runner_structured_exit86_for_reserved_child_timeout_cleanup_failure(tmp_path, monkeypatch, capsys):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    pid_path, tick_path, parent_pid_path = tmp_path / "exit86.pid", tmp_path / "exit86-tick.txt", tmp_path / "exit86-parent.pid"
    argv = _owned_tree_args(scripts, "term_exit86.py", pid_path, tick_path, parent_pid_path)
    namespace["main"] = lambda: namespace["_run_owned_process"](argv, cwd=tmp_path, env=dict(os.environ), timeout=0.35, grace=1.5, hard_timeout=2.0)
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_exit86.py",)):
            rc = namespace["_main_exit_code"]()
        assert rc == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
        payload = json.loads(capsys.readouterr().out)
        assert payload["processCleanupFailed"] is True
        assert "reserved cleanup-failure exit 86" in payload["runnerError"]
        assert "never an ordinary timeout or success" in payload["runnerError"]
        pid = int(pid_path.read_text(encoding="utf-8"))
        assert not _pid_alive(pid)
    finally:
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_producer_preserves_scratch_when_timeout_cleanup_reports_reserved_exit86(tmp_path, monkeypatch):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    pid_path, tick_path, parent_pid_path = tmp_path / "exit86.pid", tmp_path / "exit86-tick.txt", tmp_path / "exit86-parent.pid"
    argv = _owned_tree_args(scripts, "term_exit86.py", pid_path, tick_path, parent_pid_path)
    real_run = receipts._run_owned_process
    def inner_exit86_on_cleanup(_argv, *, cwd, env, timeout, timeout_grace=4.0, hard_timeout=3.0):
        return real_run(argv, cwd=tmp_path, env=dict(os.environ), timeout=0.35, timeout_grace=1.5, hard_timeout=2.0)
    monkeypatch.setattr(receipts, "_run_owned_process", inner_exit86_on_cleanup)
    root = tmp_path / "producer-timeout-exit86"
    preserved = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_exit86.py",)):
            with pytest.raises(receipts.ProcessCleanupError) as caught:
                receipts._run_non_l8(root, ROOT, _frozen_evidence(), {}, {})
        text = str(caught.value)
        assert caught.value.owned_group_verified is True
        assert "reserved cleanup-failure exit 86" in text and "never an ordinary timeout or success" in text and "scratch preserved at " in text
        assert "with verified anchored owned-group cleanup proof" in text and "death of the owned process group was not confirmed" not in text
        preserved = Path(text.split("scratch preserved at ", 1)[1].split(" with verified anchored owned-group cleanup proof", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (root / "receipts").exists()
        pid = int(pid_path.read_text(encoding="utf-8"))
        assert not _pid_alive(pid)
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def _malformed_ps_executable(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    fake = directory / "ps"
    fake.write_text("#!" + sys.executable + "\nimport sys\nsys.stdout.buffer.write(bytes([255, 254, 128]) + b' malformed ps row\\n')\nsys.stdout.buffer.flush()\n", encoding="utf-8")
    fake.chmod(0o755)
    return fake


def test_malformed_ps_utf8_fails_closed_both_copies_without_signal_and_maps_to_exit86(tmp_path, monkeypatch, capsys):
    fake_ps = _malformed_ps_executable(tmp_path / "fake-bin")
    proc = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    anchor = None
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    try:
        anchor = receipts._capture_leader_anchor(proc)
        with monkeypatch.context() as patch:
            patch.setenv("PATH", str(fake_ps.parent) + os.pathsep + os.environ.get("PATH", ""))
            for read_snapshot in (receipts._read_process_snapshot, namespace["_read_process_snapshot"]):
                rows, error = read_snapshot()
                assert rows is None and "not valid UTF-8" in error
            calls = []
            def forbidden_signal(pgid, sig):
                calls.append((pgid, int(sig)))
                raise AssertionError("must not signal when ps output contains malformed UTF-8 bytes")
            patch.setattr(receipts.os, "killpg", forbidden_signal)
            for stop, error_type in ((receipts._stop_owned_process, receipts.ProcessCleanupError), (namespace["_stop_owned_process"], namespace["ProcessCleanupError"])):
                with pytest.raises(error_type) as caught:
                    stop(proc, anchor, grace=0.1, hard_timeout=0.2)
                text = str(caught.value)
                assert "not valid UTF-8" in text and "cannot verify anchored owned group" in text and "no numeric signal sent" in text
            assert calls == [] and proc.poll() is None and _pid_alive(proc.pid)
            namespace["main"] = lambda: namespace["_stop_owned_process"](proc, anchor, grace=0.1, hard_timeout=0.2)
            assert namespace["_main_exit_code"]() == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
            payload = json.loads(capsys.readouterr().out)
            assert payload["processCleanupFailed"] is True
            assert "not valid UTF-8" in payload["runnerError"] and "no numeric signal sent" in payload["runnerError"]
            assert calls == [] and proc.poll() is None and _pid_alive(proc.pid)
        # With real ps restored and no signal ever sent, the same anchored group
        # still cleans up normally and is reaped by its unreaped leader.
        assert receipts._stop_owned_process(proc, anchor, grace=0.2, hard_timeout=2.0) is True
        assert proc.wait(timeout=15.0) < 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=15.0)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_rt01_permission_error_on_racing_zombie_only_group_rechecks_fresh_snapshot_and_reaps(tmp_path, monkeypatch, copy_name):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    if copy_name == "module":
        stop = receipts._stop_owned_process
    else:
        stop = namespace["_stop_owned_process"]
    release = tmp_path / "release-child"
    code = "import pathlib, time\np = pathlib.Path(" + repr(str(release)) + ")\nwhile not p.exists():\n    time.sleep(0.005)"
    proc = subprocess.Popen([sys.executable, "-I", "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        anchor = receipts._capture_leader_anchor(proc)
        observed = []
        real_killpg = os.killpg
        def racing_killpg(pgid, sig):
            assert pgid == proc.pid and sig == signal.SIGTERM and proc.returncode is None
            release.write_text("exit", encoding="utf-8")
            _observe_zombie_without_reaping(proc, timeout=30.0)
            observed.append("zombie")
            try:
                real_killpg(pgid, sig)
            except OSError as exc:
                observed.append(exc.errno)
                raise
            observed.append(0)
        with monkeypatch.context() as patch:
            patch.setattr(receipts.os, "killpg", racing_killpg)
            assert stop(proc, anchor, grace=0.2, hard_timeout=1.0) is True
        assert observed.count("zombie") == 1
        if sys.platform == "darwin":
            assert errno.EPERM in observed
        assert proc.returncode is None
        assert proc.wait(timeout=15.0) == 0
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        if proc.returncode is None:
            try:
                proc.wait(timeout=15.0)
            except Exception:
                pass


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_rt01_live_unavailable_recheck_and_unexpected_killpg_oserror_fail_closed(tmp_path, monkeypatch, copy_name):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    proc = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        anchor = receipts._capture_leader_anchor(proc)
        if copy_name == "module":
            owner = receipts
            stop = receipts._stop_owned_process
            error_type = receipts.ProcessCleanupError
            real_snapshot = receipts._owned_group_snapshot
        else:
            owner = namespace
            stop = namespace["_stop_owned_process"]
            error_type = namespace["ProcessCleanupError"]
            real_snapshot = namespace["_owned_group_snapshot"]
        with monkeypatch.context() as patch:
            def deny_signal(pgid, sig):
                raise PermissionError(errno.EPERM, "Operation not permitted")
            patch.setattr(receipts.os, "killpg", deny_signal)
            with pytest.raises(error_type) as caught:
                stop(proc, anchor, grace=0.1, hard_timeout=0.2)
            text = str(caught.value)
            assert "fresh snapshot still shows live members" in text and "cleanup unverified" in text
            assert isinstance(caught.value.__cause__, PermissionError)
            assert proc.poll() is None and _pid_alive(proc.pid)
        with monkeypatch.context() as patch:
            calls = {"snapshots": 0, "signals": 0}
            def deny_unavailable(pgid, sig):
                calls["signals"] += 1
                raise PermissionError(errno.EPERM, "Operation not permitted")
            def flaky_snapshot(p, a):
                calls["snapshots"] += 1
                if calls["snapshots"] >= 3:
                    raise error_type("simulated snapshot unavailable after EPERM")
                return real_snapshot(p, a)
            patch.setattr(receipts.os, "killpg", deny_unavailable)
            if copy_name == "module":
                patch.setattr(receipts, "_owned_group_snapshot", flaky_snapshot)
            else:
                patch.setitem(namespace, "_owned_group_snapshot", flaky_snapshot)
            with pytest.raises(error_type) as caught:
                stop(proc, anchor, grace=0.1, hard_timeout=0.2)
            text = str(caught.value)
            assert "fresh ownership verification failed" in text and "simulated snapshot unavailable after EPERM" in text
            assert isinstance(caught.value.__cause__, PermissionError)
            assert calls == {"snapshots": 3, "signals": 1}
            assert proc.poll() is None and _pid_alive(proc.pid)
        with monkeypatch.context() as patch:
            def invalid_signal(pgid, sig):
                raise OSError(errno.EINVAL, "Invalid argument")
            patch.setattr(receipts.os, "killpg", invalid_signal)
            with pytest.raises(error_type) as caught:
                stop(proc, anchor, grace=0.1, hard_timeout=0.2)
            text = str(caught.value)
            assert "failed signalling anchored owned group" in text and "cleanup unverified" in text
            cause = caught.value.__cause__
            assert isinstance(cause, OSError) and cause.errno == errno.EINVAL
            assert proc.poll() is None and _pid_alive(proc.pid)
        assert receipts._stop_owned_process(proc, anchor, grace=0.2, hard_timeout=2.0) is True
        assert proc.wait(timeout=15.0) < 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=15.0)

# --- Round-17: single exit-classification/reporting authority and truthful proof propagation ---


def _assert_single_cleanup_document(captured, rc, *, verified):
    out = captured.readouterr().out
    lines = out.strip().splitlines()
    assert len(lines) == 1, out
    payload = json.loads(lines[0])
    assert rc == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
    assert payload["processCleanupFailed"] is True
    assert payload["ownedGroupVerified"] is verified
    return payload


@pytest.mark.parametrize("before_signal", ["pending", "already-deferred"])
@pytest.mark.parametrize("outcome", ["success", "error"])
def test_embedded_pending_and_already_deferred_sigterm_dominates_ordinary_success_or_error(tmp_path, capsys, before_signal, outcome):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch

    def main():
        if before_signal == "already-deferred":
            os.kill(os.getpid(), signal.SIGTERM)
            try:
                namespace["_checkpoint_owned_termination"]()
            except namespace["_OwnedTermination"]:
                pass
        print(json.dumps({"passed": True, "wouldLeak": "ordinary-success"}))
        os.kill(os.getpid(), signal.SIGTERM)
        if outcome == "error":
            raise ValueError("ordinary error must be discarded after handled SIGTERM")

    namespace["main"] = main
    with _record_only_embedded_sigterm(namespace):
        rc = namespace["_main_exit_code"]()
    payload = _assert_single_cleanup_document(capsys, rc, verified=True)
    error = payload["runnerError"]
    assert "handled SIGTERM was observed before ordinary output committed" in error
    assert ("ordinary error was discarded" if outcome == "error" else "ordinary success was discarded") in error
    assert "wouldLeak" not in json.dumps(payload) and "passed" not in payload
    if before_signal == "already-deferred":
        assert namespace["_OWNED_TERMINATION_DEFERRED"] is True and namespace["_OWNED_TERMINATION_PENDING"] == 1
    else:
        assert namespace["_OWNED_TERMINATION_DEFERRED"] is False and namespace["_OWNED_TERMINATION_PENDING"] == 1
    assert namespace["_owned_reporting_proof"]() is True


@pytest.mark.parametrize("phase", ["success-formatting", "post-check"])
def test_real_sigterm_during_normal_success_formatting_or_post_check_discards_ordinary(tmp_path, monkeypatch, capsys, phase):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    sent = []
    real_dumps = json.dumps
    real_proof = namespace["_owned_reporting_proof"]
    if phase == "success-formatting":
        def dumping_normal_success(payload, *args, **kwargs):
            if isinstance(payload, dict) and payload.get("passed") is True and not sent:
                sent.append(phase)
                os.kill(os.getpid(), signal.SIGTERM)
            return real_dumps(payload, *args, **kwargs)
        monkeypatch.setattr(json, "dumps", dumping_normal_success)
    else:
        def proof_after_sigterm():
            if not sent:
                sent.append("post-check")
                os.kill(os.getpid(), signal.SIGTERM)
            return real_proof()
        namespace["_owned_reporting_proof"] = proof_after_sigterm
    namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "ordinary-success"}))
    with _record_only_embedded_sigterm(namespace):
        rc = namespace["_main_exit_code"]()
    payload = _assert_single_cleanup_document(capsys, rc, verified=True)
    assert sent == [phase]
    assert "handled SIGTERM was observed before ordinary output committed" in payload["runnerError"]
    assert "ordinary success was discarded" in payload["runnerError"]
    assert "wouldLeak" not in json.dumps(payload)
    assert namespace["_OWNED_TERMINATION_PENDING"] == 1 and namespace["_OWNED_TERMINATION_DEFERRED"] is False


def test_real_sigterm_during_ordinary_error_staging_in_emit_runner_payload(tmp_path, capsys):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    real_emit = namespace["_emit_runner_payload"]
    staged_ordinary = []

    def sigterm_while_formatting_ordinary(payload):
        if isinstance(payload, dict) and "runnerError" in payload and payload.get("processCleanupFailed") is not True:
            staged_ordinary.append(dict(payload))
            os.kill(os.getpid(), signal.SIGTERM)
        return real_emit(payload)

    namespace["_emit_runner_payload"] = sigterm_while_formatting_ordinary
    namespace["main"] = lambda: (_ for _ in ()).throw(ValueError("ordinary probe failure that must not be emitted"))
    with _record_only_embedded_sigterm(namespace):
        rc = namespace["_main_exit_code"]()
    payload = _assert_single_cleanup_document(capsys, rc, verified=True)
    assert len(staged_ordinary) == 1
    assert "ordinary probe failure" in staged_ordinary[0]["runnerError"]
    error = payload["runnerError"]
    assert "handled SIGTERM was observed before ordinary output committed" in error
    assert "ordinary error was discarded" in error
    assert "ordinary probe failure" not in error
    assert payload.get("processCleanupFailed") is True
    assert namespace["_OWNED_TERMINATION_PENDING"] == 1 and namespace["_OWNED_TERMINATION_DEFERRED"] is False


@pytest.mark.parametrize("phase", ["main", "ordinary-format", "commit"])
def test_embedded_raw_runtimeerror_during_reporting_is_structured_rc86_without_ordinary_output(tmp_path, monkeypatch, capsys, phase):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    if phase == "main":
        def main():
            print(json.dumps({"passed": True, "wouldLeak": "ordinary-success"}))
            raise RuntimeError("raw runner failure before classification")
        namespace["main"] = main
    elif phase == "ordinary-format":
        real_emit = namespace["_emit_runner_payload"]
        def raw_failure_during_ordinary_formatting(payload):
            if isinstance(payload, dict) and "runnerError" in payload and payload.get("processCleanupFailed") is not True:
                raise RuntimeError("raw ordinary formatting failure")
            return real_emit(payload)
        namespace["_emit_runner_payload"] = raw_failure_during_ordinary_formatting
        namespace["main"] = lambda: (_ for _ in ()).throw(ValueError("ordinary probe error"))
    else:
        real_write = namespace["_write_runner_text"]
        def raw_failure_on_ordinary_commit(text):
            if "wouldLeak" in text:
                raise RuntimeError("raw ordinary commit failure")
            return real_write(text)
        namespace["_write_runner_text"] = raw_failure_on_ordinary_commit
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "ordinary-success"}))
    with _record_only_embedded_sigterm(namespace):
        rc = namespace["_main_exit_code"]()
    payload = _assert_single_cleanup_document(capsys, rc, verified=True)
    error = payload["runnerError"]
    assert "wouldLeak" not in json.dumps(payload) and "passed" not in payload
    if phase == "main":
        assert "raw RuntimeError before ordinary output was committed" in error and "raw runner failure before classification" in error
    elif phase == "ordinary-format":
        assert "while formatting an ordinary error" in error and "raw ordinary formatting failure" in error
    else:
        assert "while committing ordinary output" in error and "raw ordinary commit failure" in error
    assert namespace["_OWNED_TERMINATION_PENDING"] == 0 and namespace["_OWNED_TERMINATION_DEFERRED"] is False
    assert namespace["_owned_reporting_proof"]() is True


def test_embedded_cleanup_reporting_formatter_exhaustion_emits_one_failsafe_json_rc86(tmp_path, monkeypatch, capsys):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    real_dumps = json.dumps
    attempts = []
    def always_fail_cleanup_only(payload, *args, **kwargs):
        if isinstance(payload, dict) and payload.get("processCleanupFailed") is True:
            attempts.append(dict(payload))
            raise RuntimeError("raw cleanup formatting failure")
        return real_dumps(payload, *args, **kwargs)
    monkeypatch.setattr(json, "dumps", always_fail_cleanup_only)
    namespace["main"] = lambda: (_ for _ in ()).throw(ValueError("ordinary error"))
    namespace["_OWNED_CHILD_UNVERIFIED"] = True
    rc = namespace["_main_exit_code"]()
    payload = _assert_single_cleanup_document(capsys, rc, verified=False)
    assert len(attempts) == 8
    assert payload["runnerError"] == "runner reporting failed; cleanup failure could not be serialized"

@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_raw_runtimeerror_at_wait_enters_bounded_cleanup_both_copies(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path = tmp_path / "raw-wait.pid", tmp_path / "raw-wait-tick.txt", tmp_path / "raw-wait-parent.pid"
    argv = _owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path)
    owner = receipts if copy_name == "module" else namespace
    real_leader = owner._leader_has_exited if copy_name == "module" else owner["_leader_has_exited"]
    observed = []
    def raw_runtimeerror_once(p):
        observed.append(p.pid)
        if len(observed) == 1:
            raise RuntimeError("raw RuntimeError injected at wait boundary")
        return real_leader(p)
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path) as ready:
            with monkeypatch.context() as patch:
                if copy_name == "module":
                    patch.setattr(receipts, "_leader_has_exited", raw_runtimeerror_once)
                else:
                    patch.setitem(namespace, "_leader_has_exited", raw_runtimeerror_once)
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=dict(os.environ), timeout=20.0, grace=0.15, hard_timeout=2.0)
            proc = ready["proc"]
        assert isinstance(caught.value, error_type) and not isinstance(caught.value, timeout_type)
        assert caught.value.owned_group_verified is True
        assert type(caught.value.__cause__) is RuntimeError and caught.value.__cause__.args == ("raw RuntimeError injected at wait boundary",)
        text = str(caught.value)
        assert "was interrupted (RuntimeError)" in text and "cleanup is reported failed" in text
        assert "verified drained and reaped" in text
        assert len(observed) == 1
        assert proc.returncode is not None and proc.returncode < 0
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        if proc is not None:
            _fixture_cleanup_unreaped_proc(proc)
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_embedded_raw_runtimeerror_at_wait_is_one_structured_rc86_with_verified_proof(tmp_path, monkeypatch, capsys):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    pid_path, tick_path, parent_pid_path = tmp_path / "embedded-raw-wait.pid", tmp_path / "embedded-raw-wait-tick.txt", tmp_path / "embedded-raw-wait-parent.pid"
    argv = _owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path)
    observed = []
    real_leader = namespace["_leader_has_exited"]
    def raw_runtimeerror_once(p):
        observed.append(p.pid)
        if len(observed) == 1:
            raise RuntimeError("raw RuntimeError at embedded wait before report")
        return real_leader(p)
    namespace["main"] = lambda: namespace["_run_owned_process"](argv, cwd=tmp_path, env=dict(os.environ), timeout=20.0, grace=0.15, hard_timeout=2.0)
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path) as ready:
            with monkeypatch.context() as patch:
                patch.setitem(namespace, "_leader_has_exited", raw_runtimeerror_once)
                with _record_only_embedded_sigterm(namespace):
                    rc = namespace["_main_exit_code"]()
            proc = ready["proc"]
        payload = _assert_single_cleanup_document(capsys, rc, verified=True)
        assert len(observed) == 1
        error = payload["runnerError"]
        assert "was interrupted (RuntimeError)" in error and "cleanup is reported failed" in error and "verified drained and reaped" in error
        assert "raw RuntimeError at embedded wait before report" in payload["traceback"]
        assert payload["commands"] == [] and payload["results"] == {}
        assert namespace["_OWNED_CHILDREN_ACTIVE"] == 0 and namespace["_OWNED_CHILD_UNVERIFIED"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0 and namespace["_OWNED_TERMINATION_DEFERRED"] is False
        assert proc.returncode is not None and proc.returncode < 0
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        if proc is not None:
            _fixture_cleanup_unreaped_proc(proc)
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_raw_runtimeerror_at_finalization_is_bounded_verified_cleanup_both_copies(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "raw-final.pid", scratch / "raw-final-tick.txt", tmp_path / "raw-final-parent.pid", tmp_path / "raw-final-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_exiting_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    owner = receipts if copy_name == "module" else namespace
    real_join = owner._join_readers_after_cleanup if copy_name == "module" else owner["_join_readers_after_cleanup"]
    observed = []
    def raw_runtimeerror_before_join(*args, **kwargs):
        observed.append(len(args))
        raise RuntimeError("raw RuntimeError injected at finalization join boundary")
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_exiting_parent.py",)) as ready:
            with monkeypatch.context() as patch:
                if copy_name == "module":
                    patch.setattr(receipts, "_join_readers_after_cleanup", raw_runtimeerror_before_join)
                else:
                    patch.setitem(namespace, "_join_readers_after_cleanup", raw_runtimeerror_before_join)
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=env, timeout=20.0, grace=0.15, hard_timeout=2.0)
            proc = ready["proc"]
        assert isinstance(caught.value, error_type) and not isinstance(caught.value, timeout_type)
        assert caught.value.owned_group_verified is True
        assert type(caught.value.__cause__) is RuntimeError and caught.value.__cause__.args == ("raw RuntimeError injected at finalization join boundary",)
        text = str(caught.value)
        assert "during finalization; cleanup is reported failed" in text
        assert len(observed) == 1
        assert proc.returncode == 0 and marker_path.exists()
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        if proc is not None:
            _fixture_cleanup_unreaped_proc(proc)
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


@pytest.mark.parametrize("copy_name", ["embedded", "module"])
def test_real_sigusr1_handler_raising_runtimeerror_during_wait_cleans_owned_group_both_copies(tmp_path, monkeypatch, copy_name):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    _run, _stop, error_type, timeout_type = _owned_supervisor_api(copy_name, namespace)
    pid_path, tick_path, parent_pid_path = tmp_path / "raw-sigusr1.pid", tmp_path / "raw-sigusr1-tick.txt", tmp_path / "raw-sigusr1-parent.pid"
    argv = _owned_tree_args(scripts, "stubborn_parent.py", pid_path, tick_path, parent_pid_path)
    owner = receipts if copy_name == "module" else namespace
    real_leader = owner._leader_has_exited if copy_name == "module" else owner["_leader_has_exited"]
    sent = []
    def raw_signal_handler(signum, frame):
        raise RuntimeError("real SIGUSR1 handler raised raw RuntimeError during wait")
    def signal_self_once_then_wait(p):
        if not sent:
            sent.append("SIGUSR1")
            os.kill(os.getpid(), signal.SIGUSR1)
        return real_leader(p)
    proc = None
    old_handler = signal.getsignal(signal.SIGUSR1)
    signal.signal(signal.SIGUSR1, raw_signal_handler)
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path) as ready:
            with monkeypatch.context() as patch:
                if copy_name == "module":
                    patch.setattr(receipts, "_leader_has_exited", signal_self_once_then_wait)
                else:
                    patch.setitem(namespace, "_leader_has_exited", signal_self_once_then_wait)
                with pytest.raises(error_type) as caught:
                    _call_owned_supervisor(copy_name, namespace, argv, cwd=tmp_path, env=dict(os.environ), timeout=20.0, grace=0.15, hard_timeout=2.0)
            proc = ready["proc"]
        assert isinstance(caught.value, error_type) and not isinstance(caught.value, timeout_type)
        assert caught.value.owned_group_verified is True
        assert type(caught.value.__cause__) is RuntimeError
        assert caught.value.__cause__.args == ("real SIGUSR1 handler raised raw RuntimeError during wait",)
        assert sent == ["SIGUSR1"]
        text = str(caught.value)
        assert "was interrupted (RuntimeError)" in text and "cleanup is reported failed" in text
        assert proc.returncode is not None and proc.returncode < 0
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
    finally:
        signal.signal(signal.SIGUSR1, old_handler)
        if proc is not None:
            _fixture_cleanup_unreaped_proc(proc)
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)


def test_embedded_lost_ownership_proof_with_real_unreaped_child_discards_ordinary_success(tmp_path, monkeypatch, capsys):
    scripts = _owned_tree_scripts(tmp_path / "scripts")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    namespace = _archived_runner_ownership_namespace(scratch)
    namespace["PROJECT"] = scratch
    pid_path, tick_path, parent_pid_path, marker_path = tmp_path / "unverified.pid", scratch / "unverified-ticks.txt", tmp_path / "unverified-parent.pid", tmp_path / "unverified-marker.txt"
    env = dict(os.environ)
    env["PACT_TEST_TERM_MARKER"] = str(marker_path)
    argv = _owned_tree_args(scripts, "term_marker_parent.py", pid_path, tick_path, parent_pid_path, writer_name="term_marker_writer.py")
    def main():
        try:
            namespace["_run_owned_process"](argv, cwd=tmp_path, env=env, timeout=0.25, grace=0.15, hard_timeout=0.3)
        except namespace["ProcessCleanupError"] as exc:
            assert exc.owned_group_verified is False
        print(json.dumps({"passed": True, "wouldLeak": "ordinary-success-must-be-discarded"}))
    namespace["main"] = main
    proc = None
    try:
        with _timeout_starts_after_stubborn_stub_ready(monkeypatch, pid_path, tick_path, parent_pid_path, parent_names=("term_marker_parent.py",)) as ready:
            def unavailable_snapshot(*args, **kwargs):
                raise namespace["ProcessCleanupError"]("simulated unavailable ps ownership snapshot")
            with monkeypatch.context() as patch:
                patch.setitem(namespace, "_owned_group_snapshot", unavailable_snapshot)
                with _record_only_embedded_sigterm(namespace):
                    rc = namespace["_main_exit_code"]()
            proc = ready["proc"]
        payload = _assert_single_cleanup_document(capsys, rc, verified=False)
        error = payload["runnerError"]
        assert "owned-group ownership proof is unavailable" in error and "ordinary success was discarded" in error
        assert "wouldLeak" not in json.dumps(payload) and "passed" not in payload
        assert namespace["_OWNED_CHILD_UNVERIFIED"] is True and namespace["_owned_reporting_proof"]() is False
        assert not marker_path.exists()
        assert proc.returncode is None and _pid_alive(proc.pid)
        child_pid = int(pid_path.read_text(encoding="utf-8"))
        assert _pid_alive(child_pid)
        # With ps observation restored, a fresh bounded cleanup really kills
        # both TERM-ignoring stubs and reaps the retained unreaped leader.
        del proc._owned_stop_state
        anchor = namespace["_capture_leader_anchor"](proc)
        assert namespace["_stop_owned_process"](proc, anchor, grace=0.15, hard_timeout=3.0) is True
        assert proc.wait(timeout=15.0) < 0
        parent_pid = int(parent_pid_path.read_text(encoding="utf-8"))
        assert _wait_dead(child_pid) and _wait_dead(parent_pid)
        assert marker_path.exists()
    finally:
        _fixture_cleanup_unreaped_proc(proc)
        _cleanup_owned_pidfiles(pid_path, parent_pid_path)

@pytest.mark.parametrize("verified", [True, False])
def test_producer_preserves_cleanup_proof_when_wrapping_pce_and_keeps_scratch(tmp_path, monkeypatch, verified):
    root = tmp_path / ("producer-pce-verified-" + str(verified))
    inner = receipts.ProcessCleanupError("inner supervisor cleanup interrupted or unverified")
    inner.owned_group_verified = verified
    def fake_run(*args, **kwargs):
        raise inner
    monkeypatch.setattr(receipts, "_run_owned_process", fake_run)
    preserved = None
    try:
        with pytest.raises(receipts.ProcessCleanupError) as caught:
            receipts._run_non_l8(root, ROOT, _frozen_evidence(), {}, {})
        err = caught.value
        assert err.owned_group_verified is verified
        assert err.__cause__ is inner and inner.owned_group_verified is verified
        text = str(err)
        assert "inner supervisor cleanup interrupted or unverified" in text and "scratch preserved at " in text
        if verified:
            assert "with verified anchored owned-group cleanup proof" in text
            assert "death of the owned process group was not confirmed" not in text
            preserved = Path(text.split("; scratch preserved at ", 1)[1].split(" with verified anchored owned-group cleanup proof", 1)[0])
        else:
            assert "because death of the owned process group was not confirmed" in text
            assert "with verified anchored owned-group cleanup proof" not in text
            assert "with the runner's verified" not in text
            preserved = Path(text.split("; scratch preserved at ", 1)[1].split(" because death of the owned process group was not confirmed", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (root / "receipts").exists()
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)


@pytest.mark.parametrize("stdout_payload,expected_verified", [
    (json.dumps({"processCleanupFailed": True, "ownedGroupVerified": True}), True),
    (json.dumps({"processCleanupFailed": True, "ownedGroupVerified": False}), False),
    (json.dumps({"processCleanupFailed": True, "ownedGroupVerified": "true"}), False),
    (json.dumps({"processCleanupFailed": True, "ownedGroupVerified": None}), False),
    (json.dumps({"processCleanupFailed": True}), False),
    ("{malformed-json", False),
])
def test_producer_rc86_preserves_strict_runner_proof_and_keeps_scratch(tmp_path, monkeypatch, stdout_payload, expected_verified):
    root = tmp_path / "producer-rc86-proof"
    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 86, stdout_payload, "")
    monkeypatch.setattr(receipts, "_run_owned_process", fake_run)
    preserved = None
    try:
        with pytest.raises(receipts.ProcessCleanupError) as caught:
            receipts._run_non_l8(root, ROOT, _frozen_evidence(), {}, {})
        err = caught.value
        assert err.owned_group_verified is expected_verified
        assert err.__cause__ is None
        text = str(err)
        assert "archived runner reported that an inner owned process group could not be cleaned up (exit 86)" in text
        assert "scratch preserved at " in text
        if expected_verified:
            assert "with the runner's verified anchored owned-group cleanup proof" in text
            assert "death of the owned process group was not confirmed" not in text
            preserved = Path(text.split("; scratch preserved at ", 1)[1].split(" with the runner's verified anchored owned-group cleanup proof", 1)[0])
        else:
            assert "because death of the owned process group was not confirmed" in text
            assert "with the runner's verified anchored owned-group cleanup proof" not in text
            assert "with verified anchored owned-group cleanup proof" not in text
            preserved = Path(text.split("; scratch preserved at ", 1)[1].split(" because death of the owned process group was not confirmed", 1)[0])
        assert preserved.is_dir() and (preserved / "project").is_dir()
        assert not (root / "receipts").exists()
    finally:
        if preserved is not None and preserved.exists():
            shutil.rmtree(preserved)

def test_real_sigterm_during_ordinary_commit_seam_withholds_output_and_emits_single_cleanup(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17-commit-seam-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "ordinary-commit-must-never-print"}))
        real_write = namespace["_write_runner_text"]
        sent = []
        def signal_before_real_write(text):
            if "wouldLeak" in text and not sent:
                sent.append("ordinary commit seam")
                os.kill(os.getpid(), signal.SIGTERM)
            return real_write(text)
        namespace["_write_runner_text"] = signal_before_real_write
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        payload = _assert_single_cleanup_document(capsys, rc, verified=True)
        error = payload["runnerError"]
        assert "handled SIGTERM was observed during the ordinary output commit seam" in error
        assert "ordinary output was withheld" in error
        assert "wouldLeak" not in json.dumps(payload) and "passed" not in payload
        assert sent == ["ordinary commit seam"]
        assert namespace["_OWNED_TERMINATION_PENDING"] == 1 and namespace["_OWNED_TERMINATION_DEFERRED"] is False
        assert namespace["_OWNED_CHILDREN_ACTIVE"] == 0 and namespace["_owned_reporting_proof"]() is True
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_incomplete_ordinary_commit_without_signal_is_cleanup_failure_not_ordinary_output(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17-incomplete-commit-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "incomplete-write-must-not-commit"}))
        real_write = namespace["_write_runner_text"]
        def refuse_only_ordinary(text):
            if "wouldLeak" in text:
                return False
            return real_write(text)
        namespace["_write_runner_text"] = refuse_only_ordinary
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        payload = _assert_single_cleanup_document(capsys, rc, verified=True)
        error = payload["runnerError"]
        assert "reporting failed while committing ordinary output" in error
        assert "the staged write did not complete" in error
        assert "wouldLeak" not in json.dumps(payload) and "passed" not in payload
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0 and namespace["_OWNED_CHILDREN_ACTIVE"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("fault,expected_verified", [
    ("_owned_reporting_proof", False),
    ("_runner_termination_observed", True),
])
def test_raw_runtime_error_in_reporting_classification_helpers_emits_truthful_cleanup(capsys, fault, expected_verified):
    scratch = Path(tempfile.mkdtemp(prefix="r17-raw-classification-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "raw-classification-fault-must-discard"}))
        def raw_fault(*args, **kwargs):
            raise RuntimeError("raw reporting classification helper fault: " + fault)
        namespace[fault] = raw_fault
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        payload = _assert_single_cleanup_document(capsys, rc, verified=expected_verified)
        error = payload["runnerError"]
        assert "runner reporting failed while checking handled termination and ownership proof" in error
        assert "raw reporting classification helper fault: " + fault in error
        assert "wouldLeak" not in json.dumps(payload) and "passed" not in payload
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0 and namespace["_OWNED_CHILDREN_ACTIVE"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_cleanup_failure_writer_seam_exhaustion_still_emits_structured_failsafe_json(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17-writer-seam-failsafe-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        def ordinary_failure():
            raise ValueError("ordinary error enters cleanup reporting path")
        namespace["main"] = ordinary_failure
        def always_raw_fail(text):
            raise RuntimeError("raw writer-seam failure every attempt")
        namespace["_write_runner_text"] = always_raw_fail
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        payload = _assert_single_cleanup_document(capsys, rc, verified=False)
        assert payload["runnerError"] == "runner reporting failed; cleanup failure could not be serialized"
        assert payload["ownedGroupVerified"] is False
        assert namespace["_OWNED_CHILDREN_ACTIVE"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class _ScriptedRunnerStdout:
    """Underlying text stream whose write return can violate the TextIO contract."""

    def __init__(self, mode):
        self.mode = mode
        self.write_calls = 0
        self.flush_calls = 0
        self.forwarded = []

    def write(self, text):
        self.write_calls += 1
        if self.mode == "zero":
            return 0
        if self.mode == "short":
            chunk = text[:13]
            self.forwarded.append(chunk)
            return len(chunk)
        if self.mode == "none":
            self.forwarded.append(text)
            return None
        if self.mode == "overlong":
            self.forwarded.append(text)
            return len(text) + 1
        if self.mode == "boolean":
            chunk = text[:17]
            self.forwarded.append(chunk)
            return True
        raise AssertionError("unknown scripted stdout mode: " + self.mode)

    def flush(self):
        self.flush_calls += 1


@pytest.mark.parametrize("main_kind", ["success", "ordinary-error"])
def test_ordinary_partial_writer_result_is_explicit_rc86_and_never_appends_cleanup(capsys, main_kind):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-ordinary-partial-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        if main_kind == "success":
            def main():
                print(json.dumps({"passed": True, "wouldLeak": "ordinary-partial-must-not-pass"}))
        else:
            def main():
                raise ValueError("ordinary staged failure before partial delivery")
        namespace["main"] = main
        calls = []

        def partial_false(text):
            calls.append(text)
            written = namespace["sys"].stdout.write(text[:37])
            assert written == 37
            return False

        namespace["_write_runner_text"] = partial_false
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        captured = capsys.readouterr()
        assert rc == 86 == receipts.RUNNER_CLEANUP_FAILURE_EXIT
        assert len(calls) == 1
        assert len(captured.out) == 37
        assert captured.out == calls[0][:37]
        assert len(captured.out) < len(calls[0])
        assert "processCleanupFailed" not in captured.out
        candidate = json.loads(calls[0])
        if main_kind == "success":
            assert candidate["passed"] is True
        else:
            assert "ordinary staged failure before partial delivery" in candidate["runnerError"]
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
        assert not isinstance(namespace["sys"].stdout, namespace["_RunnerDeliveryObserver"])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_ordinary_partial_then_exception_is_explicit_rc86_without_cleanup_append(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-ordinary-partial-raise-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "partial-then-raise"}))
        calls = []

        def partial_then_raise(text):
            calls.append(text)
            chunk = text[:29]
            assert namespace["sys"].stdout.write(chunk) == len(chunk)
            raise RuntimeError("raw writer failure after forwarding ordinary prefix")

        namespace["_write_runner_text"] = partial_then_raise
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        captured = capsys.readouterr()
        assert rc == 86
        assert len(calls) == 1
        assert captured.out == calls[0][:29]
        assert "processCleanupFailed" not in captured.out
        assert json.loads(calls[0])["passed"] is True
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("mode", ["short", "none", "overlong", "boolean", "zero"])
def test_ordinary_unconfirmed_stream_counts_fail_closed_without_appending_cleanup(monkeypatch, mode):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-ordinary-stream-counts-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "unconfirmed-stream-result"}))
        fake = _ScriptedRunnerStdout(mode)
        monkeypatch.setattr(sys, "stdout", fake)
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        out = "".join(fake.forwarded)
        assert rc == 86
        assert "processCleanupFailed" not in out
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
        if mode == "zero":
            assert out == ""
            assert fake.write_calls == 17
            assert fake.flush_calls == 17
            assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is False
        else:
            assert fake.write_calls == 1
            assert fake.flush_calls == 1
            assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
            if mode == "short":
                assert len(out) == 13
            elif mode == "boolean":
                assert len(out) == 17
            else:
                assert json.loads(out)["passed"] is True
                assert "wouldLeak" in out
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("fault", ["false", "raise"])
def test_cleanup_writer_transient_pretouch_faults_are_bounded_then_healthy_emit_succeeds(capsys, fault):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-cleanup-transient-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        real_write = namespace["_write_runner_text"]
        payload = {"processCleanupFailed": True, "ownedGroupVerified": True, "runnerError": "transient pre-touch faults cleared"}
        attempts = []

        def transient(text):
            attempts.append(text)
            if len(attempts) <= 2:
                if fault == "false":
                    return False
                raise RuntimeError("pre-touch transient writer failure")
            return real_write(text)

        namespace["_write_runner_text"] = transient
        with _record_only_embedded_sigterm(namespace):
            result = namespace["_emit_cleanup_runner_payload"](payload)
        captured = capsys.readouterr()
        assert result is True
        assert len(attempts) == 3
        assert all(text == attempts[0] for text in attempts)
        assert captured.out == attempts[-1]
        assert json.loads(captured.out) == payload
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is False
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("fault", ["false", "raise"])
def test_ordinary_writer_transient_pretouch_faults_are_bounded_then_healthy_commit_succeeds(capsys, fault):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-ordinary-transient-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "sentinel": "ordinary-retry-success"}))
        real_write = namespace["_write_runner_text"]
        attempts = []

        def transient(text):
            attempts.append(text)
            if len(attempts) <= 2:
                if fault == "false":
                    return False
                raise RuntimeError("pre-touch ordinary writer transient failure")
            return real_write(text)

        namespace["_write_runner_text"] = transient
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        captured = capsys.readouterr()
        assert rc == 0
        assert len(attempts) == 3
        assert captured.out == attempts[-1]
        payload = json.loads(captured.out)
        assert payload["passed"] is True and payload["sentinel"] == "ordinary-retry-success"
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is False
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_cleanup_exhausted_pretouch_false_results_use_checked_direct_failsafe(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-cleanup-false-fallback-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        payload = {"processCleanupFailed": True, "ownedGroupVerified": False, "runnerError": "direct failsafe after false-returning seam"}
        attempts = []

        def always_false(text):
            attempts.append(text)
            return False

        namespace["_write_runner_text"] = always_false
        with _record_only_embedded_sigterm(namespace):
            result = namespace["_emit_cleanup_runner_payload"](payload)
        out = capsys.readouterr().out
        assert result is True
        assert len(attempts) == 8
        assert json.loads(out) == json.loads(namespace["_RUNNER_FAILSAFE_CLEANUP_JSON"])
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is False
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_cleanup_false_success_without_forwarding_uses_checked_direct_failsafe(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-cleanup-false-success-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        payload = {"processCleanupFailed": True, "ownedGroupVerified": True, "runnerError": "false success must not justify blind retry"}
        calls = []

        def false_success(text):
            calls.append(text)
            return True

        namespace["_write_runner_text"] = false_success
        with _record_only_embedded_sigterm(namespace):
            result = namespace["_emit_cleanup_runner_payload"](payload)
        out = capsys.readouterr().out
        assert result is True
        assert len(calls) == 1
        assert json.loads(out) == json.loads(namespace["_RUNNER_FAILSAFE_CLEANUP_JSON"])
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is False
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_ordinary_false_success_with_zero_bytes_is_rc86_with_only_structured_cleanup(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-ordinary-false-success-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "false-success-must-not-pass"}))
        calls = []

        def false_success(text):
            calls.append(text)
            return True

        namespace["_write_runner_text"] = false_success
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        out = capsys.readouterr().out
        assert rc == 86
        assert len(calls) == 2
        assert json.loads(calls[0])["passed"] is True
        assert json.loads(out) == json.loads(namespace["_RUNNER_FAILSAFE_CLEANUP_JSON"])
        assert "wouldLeak" not in out
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_cleanup_partial_then_raw_exception_is_rc86_prefix_only_without_fallback(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-cleanup-partial-raise-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)

        def raw_main_failure():
            raise RuntimeError("raw failure enters cleanup reporting")

        namespace["main"] = raw_main_failure
        calls = []

        def partial_then_raise(text):
            calls.append(text)
            chunk = text[:43]
            assert namespace["sys"].stdout.write(chunk) == len(chunk)
            raise RuntimeError("raw failure after forwarding cleanup prefix")

        namespace["_write_runner_text"] = partial_then_raise
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        captured = capsys.readouterr()
        assert rc == 86
        assert len(calls) == 1
        assert captured.out == calls[0][:43]
        assert len(captured.out) == 43 < len(calls[0])
        assert "could not be serialized" not in captured.out
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_authority_full_forward_with_false_writer_result_reports_rc86_once_without_append(capsys):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-cleanup-full-then-false-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)

        def raw_main_failure():
            raise RuntimeError("raw failure with full forwarded cleanup but false writer result")

        namespace["main"] = raw_main_failure
        real_write = namespace["_write_runner_text"]
        calls = []

        def full_then_false(text):
            calls.append(text)
            assert real_write(text) is True
            return False

        namespace["_write_runner_text"] = full_then_false
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        captured = capsys.readouterr()
        assert rc == 86
        assert len(calls) == 1
        assert captured.out == calls[0]
        payload = json.loads(captured.out)
        assert payload["processCleanupFailed"] is True
        assert payload["runnerError"]
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("mode", ["short", "none", "boolean", "overlong"])
def test_direct_failsafe_checks_return_count_and_flush_and_never_appends_cleanup(monkeypatch, mode):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-direct-failsafe-count-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)

        def raw_main_failure():
            raise RuntimeError("raw main failure requires cleanup via failsafe")

        namespace["main"] = raw_main_failure
        seam_calls = []

        def prewrite_fail(text):
            seam_calls.append(text)
            raise RuntimeError("writer seam refuses before touching stdout")

        namespace["_write_runner_text"] = prewrite_fail
        fake = _ScriptedRunnerStdout(mode)
        monkeypatch.setattr(sys, "stdout", fake)
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        fallback = namespace["_RUNNER_FAILSAFE_CLEANUP_JSON"]
        out = "".join(fake.forwarded)
        assert rc == 86
        assert len(seam_calls) == 8
        assert fake.write_calls == 1 and fake.flush_calls == 1
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        if mode == "short":
            assert out == fallback[:13]
        elif mode == "boolean":
            assert out == fallback[:17]
        else:
            assert out == fallback
        assert out.count(fallback[:13]) == 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


class _FaultingRunnerStdout:
    """Underlying stream that accepts bytes but then reports an ambiguous result."""

    def __init__(self, mode):
        self.mode = mode
        self.data = ""
        self.write_calls = 0
        self.flush_calls = 0

    def write(self, text):
        self.write_calls += 1
        if self.mode == "write_full_then_raise":
            self.data += text
            raise RuntimeError("underlying stream raised after accepting full text")
        if self.mode == "write_short_then_raise":
            chunk = text[:11]
            self.data += chunk
            raise RuntimeError("underlying stream raised after accepting a partial prefix")
        if self.mode == "partial_return_false":
            chunk = text[:11]
            self.data += chunk
            return len(chunk)
        self.data += text
        return len(text)

    def flush(self):
        self.flush_calls += 1
        if self.mode == "flush_false":
            return False
        if self.mode == "flush_raises":
            raise RuntimeError("underlying stream flush failed after accepting full text")
        return None


@pytest.mark.parametrize("mode", ["flush_false", "flush_raises", "write_full_then_raise", "write_short_then_raise", "partial_return_false"])
def test_underlying_cleanup_stream_ambiguity_never_retries_or_appends(monkeypatch, mode):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-underlying-cleanup-ambiguous-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        payload = {"processCleanupFailed": True, "ownedGroupVerified": True, "runnerError": "underlying stream ambiguity must not be retried"}
        fake = _FaultingRunnerStdout(mode)
        monkeypatch.setattr(sys, "stdout", fake)
        with _record_only_embedded_sigterm(namespace):
            result = namespace["_emit_cleanup_runner_payload"](payload)
        assert result is False
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert fake.write_calls == 1
        if mode in ("write_short_then_raise", "partial_return_false"):
            assert len(fake.data) == 11
            assert fake.flush_calls == (1 if mode == "partial_return_false" else 0)
            assert "underlying stream" not in fake.data
        else:
            parsed = json.loads(fake.data)
            assert parsed == payload
            assert fake.data.count(payload["runnerError"]) == 1
            assert fake.flush_calls == (0 if mode == "write_full_then_raise" else 1)
        assert not isinstance(namespace["sys"].stdout, namespace["_RunnerDeliveryObserver"])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


@pytest.mark.parametrize("mode", ["flush_false", "flush_raises", "write_full_then_raise", "write_short_then_raise", "partial_return_false"])
def test_ordinary_underlying_stream_ambiguity_is_explicit_rc86_without_cleanup_append(monkeypatch, mode):
    scratch = Path(tempfile.mkdtemp(prefix="r17d-underlying-ordinary-ambiguous-"))
    try:
        namespace = _archived_runner_ownership_namespace(scratch)
        namespace["main"] = lambda: print(json.dumps({"passed": True, "wouldLeak": "ordinary-underlying-ambiguity"}))
        fake = _FaultingRunnerStdout(mode)
        monkeypatch.setattr(sys, "stdout", fake)
        with _record_only_embedded_sigterm(namespace):
            rc = namespace["_main_exit_code"]()
        assert rc == 86
        assert namespace["_RUNNER_DELIVERY_UNRECOVERABLE"] is True
        assert namespace["_RUNNER_ORDINARY_COMMIT"] is False
        assert namespace["_OWNED_TERMINATION_PENDING"] == 0
        assert fake.write_calls == 1
        assert "processCleanupFailed" not in fake.data
        if mode in ("write_short_then_raise", "partial_return_false"):
            assert len(fake.data) == 11
            assert fake.flush_calls == (1 if mode == "partial_return_false" else 0)
        else:
            candidate = json.loads(fake.data)
            assert candidate["passed"] is True
            assert candidate["wouldLeak"] == "ordinary-underlying-ambiguity"
            assert fake.flush_calls == (0 if mode == "write_full_then_raise" else 1)
        assert not isinstance(namespace["sys"].stdout, namespace["_RunnerDeliveryObserver"])
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
