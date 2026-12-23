"""Fresh-run receipts: schema validation, independent audit and generation.

The frozen 2026-12-16 verification namespace is read-only input.  This module
writes only below the caller's new evidence root.  Every non-L8 receipt here is
backed by an archived standalone runner actually executed under a fresh scratch
environment; the five L8 receipts execute the retained final recorder bytes.
"""
from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

from . import archive, frozen_fixture
from .dispositions import build_dispositions, default_frozen_report

ROOT = Path(__file__).resolve().parents[2]
FINAL_L8_RECORDER_SHA256 = "72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975"
OLD_NAMESPACE = "docs/review/dsh-behavioral-parity-2026-12-16"
NEW_NAMESPACE = "docs/review/dsh-parity-remediation-2026-12-17/evidence"
REQUIRED_KEYS = [
    "schemaVersion", "receiptId", "lane", "rows", "scopeClaimsCovered",
    "evidenceClass", "startedAtUtc", "endedAtUtc", "baseline", "environment",
    "inputs", "oracle", "commands", "expected", "observed", "comparison",
    "rawArtifacts", "controls", "stateDiff", "sanitization", "replayable",
    "replayCommand", "limitations", "supersedes", "script",
]
CORE_ENV_KEYS = ["HOME", "TMPDIR", "LANG", "PATH", "PYTHONPATH", "PACT_PLUGIN_ROOT", "PACT_HOME", "DSH_HOME"]
# The complete standard forwarded environment (the 13 keys every fresh probe
# receives).  Requiring the full set, not merely the core subset, keeps a
# reduced declaration from passing when both declared and observed lists shrink.
FORWARDED_ENV_KEYS = sorted(["HOME", "TMPDIR", "DSH_HOME", "PACT_HOME",
    "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
    "XDG_DATA_HOME", "LANG", "PATH", "PYTHONPATH", "PACT_PLUGIN_ROOT"])
BASELINE_KEYS = ["head", "vendorCommit", "pactVersion", "hooksManifestSha256", "frameworkVersion", "hostVersion"]
ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]*$")
LANE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
HEX_RE = re.compile(r"^[0-9a-f]{64}$")
NON_L8 = {"L1": range(1, 13), "L2": range(1, 6), "L5": range(1, 9), "L6": range(1, 8),
          "L7": [1, 3, 4, 5, 6, 7, 8], "L9": range(1, 15), "L10": range(1, 11)}

# m/s times are always UTC; tolerate a Z suffix in producer payloads.
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _iso(value) -> bool:
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False

def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)

def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)

def _nonempty_str(v) -> bool:
    return isinstance(v, str) and bool(v.strip())

def _err(code: str, path: str, detail: str) -> dict:
    return {"code": code, "path": path, "detail": detail}

def validate_receipt(receipt, root: Path | None = None) -> list[dict]:
    """Return schema/binding errors; an empty list means valid."""
    e: list[dict] = []
    if not isinstance(receipt, dict):
        return [_err("not_object", "$", "receipt must be a JSON object")]
    for key in REQUIRED_KEYS:
        if key not in receipt:
            e.append(_err("schema_missing_keys", "$." + key, "required key missing: " + key))
    if receipt.get("schemaVersion") != 2:
        e.append(_err("schema_version", "$.schemaVersion", "new-namespace receipts require schemaVersion 2"))
    rid = receipt.get("receiptId")
    if not isinstance(rid, str) or not ID_RE.fullmatch(rid):
        e.append(_err("receipt_id", "$.receiptId", "invalid receiptId"))
    lane = receipt.get("lane")
    if not isinstance(lane, str) or not LANE_RE.fullmatch(lane):
        e.append(_err("lane", "$.lane", "invalid lane"))
    rows = receipt.get("rows")
    if not isinstance(rows, list) or not rows or not all(_nonempty_str(r) for r in rows):
        e.append(_err("rows", "$.rows", "rows must be a non-empty array of strings"))
    scopes = receipt.get("scopeClaimsCovered")
    if not isinstance(scopes, list) or not scopes:
        e.append(_err("scope_claims", "$.scopeClaimsCovered", "scopeClaimsCovered must be non-empty"))
    else:
        for i, s in enumerate(scopes):
            if not isinstance(s, dict):
                e.append(_err("scope_claim", "$.scopeClaimsCovered[%d]" % i, "scope claim must be object"))
                continue
            for k in ("rowId", "aspect", "statement"):
                if not _nonempty_str(s.get(k)):
                    e.append(_err("scope_claim_" + k, "$.scopeClaimsCovered[%d].%s" % (i, k), "actual non-empty statement required"))
            if isinstance(rows, list) and _nonempty_str(s.get("rowId")) and s["rowId"] not in rows:
                e.append(_err("scope_claim_row_not_in_rows", "$.scopeClaimsCovered[%d].rowId" % i, "scope claim rowId is not a declared receipt row"))
    if not _nonempty_str(receipt.get("evidenceClass")):
        e.append(_err("evidence_class", "$.evidenceClass", "evidenceClass required"))
    for k in ("startedAtUtc", "endedAtUtc"):
        if not _iso(receipt.get(k)):
            e.append(_err("timestamp", "$." + k, "UTC ISO timestamp required"))
    base = receipt.get("baseline")
    if not isinstance(base, dict):
        e.append(_err("baseline", "$.baseline", "baseline object required"))
    else:
        for k in BASELINE_KEYS:
            if not _nonempty_str(base.get(k)):
                e.append(_err("baseline_" + k, "$.baseline." + k, "current baseline field required"))
    env = receipt.get("environment")
    obs = receipt.get("observed")
    if not isinstance(env, dict):
        e.append(_err("environment", "$.environment", "environment object required"))
    else:
        cwd = env.get("cwd")
        if not isinstance(cwd, str) or not os.path.isabs(cwd):
            e.append(_err("environment_cwd", "$.environment.cwd", "actual absolute cwd required"))
        wl = env.get("envWhitelist")
        if not isinstance(wl, list) or not wl or not all(_nonempty_str(k) for k in wl) or wl != sorted(set(wl)):
            e.append(_err("environment_env_whitelist", "$.environment.envWhitelist", "sorted actual forwarded key list required"))
            wl = []
        for k in FORWARDED_ENV_KEYS:
            if k not in wl:
                e.append(_err("envWhitelist_missing_keys", "$.environment.envWhitelist", "missing forwarded key: " + k))
        if not isinstance(obs, dict) or not isinstance(obs.get("environment"), dict):
            e.append(_err("observed_environment", "$.observed.environment", "actual observed environment required"))
        else:
            oe = obs["environment"]
            if cwd != oe.get("cwd"):
                e.append(_err("environment_cwd_mismatch", "$.environment.cwd", "declared cwd differs from observed actual cwd"))
            keys = oe.get("envKeys")
            if not isinstance(keys, list) or keys != sorted(set(str(k) for k in keys)):
                e.append(_err("observed_environment_keys", "$.observed.environment.envKeys", "sorted actual env keys required"))
            elif wl != keys:
                e.append(_err("environment_env_whitelist_mismatch", "$.environment.envWhitelist", "forwarded whitelist differs from actual observed keys"))
    for k in ("inputs", "oracle", "expected", "observed"):
        if not isinstance(receipt.get(k), dict):
            e.append(_err(k, "$." + k, "object required"))
    cmds = receipt.get("commands")
    if not isinstance(cmds, list) or not cmds:
        e.append(_err("commands", "$.commands", "at least one actual command required"))
    else:
        for i, c in enumerate(cmds):
            p = "$.commands[%d]" % i
            if not isinstance(c, dict):
                e.append(_err("command", p, "command must be object")); continue
            argv = c.get("argv")
            if not isinstance(argv, list) or not argv or not all(_nonempty_str(x) for x in argv):
                e.append(_err("command_argv", p + ".argv", "non-empty argv required"))
            if not isinstance(c.get("cwd"), str) or not os.path.isabs(c.get("cwd", "")):
                e.append(_err("command_cwd", p + ".cwd", "absolute cwd required"))
            if not _is_int(c.get("exitCode")):
                e.append(_err("command_exit", p + ".exitCode", "integer exitCode required"))
            if not _is_num(c.get("durationMs")) or c.get("durationMs", -1) < 0:
                e.append(_err("command_duration", p + ".durationMs", "non-negative durationMs required"))
    comp = receipt.get("comparison")
    if not isinstance(comp, dict):
        e.append(_err("comparison", "$.comparison", "object required"))
    else:
        if comp.get("result") not in ("match", "divergence"):
            e.append(_err("comparison_result", "$.comparison.result", "result must be match or divergence"))
        if not _nonempty_str(comp.get("summary")):
            e.append(_err("comparison_summary", "$.comparison.summary", "summary required"))
        pr = comp.get("predicateResults")
        if not isinstance(pr, dict) or not pr or not all(isinstance(v, bool) for v in pr.values()):
            e.append(_err("comparison_predicates", "$.comparison.predicateResults", "non-empty boolean predicate results required"))
    ctl = receipt.get("controls")
    if not isinstance(ctl, dict) or not isinstance(ctl.get("negative"), list) or not isinstance(ctl.get("positive"), list):
        e.append(_err("controls", "$.controls", "controls.negative and controls.positive must be lists"))
    for k in ("stateDiff", "sanitization"):
        if not isinstance(receipt.get(k), dict):
            e.append(_err(k, "$." + k, "object required"))
    if receipt.get("replayable") is not True:
        e.append(_err("replayable", "$.replayable", "fresh receipts must be replayable true"))
    if not _nonempty_str(receipt.get("replayCommand")):
        e.append(_err("replay_command", "$.replayCommand", "replay command required"))
    lim = receipt.get("limitations")
    if not isinstance(lim, list) or not lim or not all(_nonempty_str(x) for x in lim):
        e.append(_err("limitations", "$.limitations", "non-empty limitations list required"))
    if "supersedes" in receipt and receipt["supersedes"] is not None and not _nonempty_str(receipt["supersedes"]):
        e.append(_err("supersedes", "$.supersedes", "must be null or a predecessor receipt ID"))
    script = receipt.get("script")
    if not isinstance(script, dict):
        e.append(_err("script", "$.script", "executed script binding required"))
    else:
        if not _nonempty_str(script.get("path")):
            e.append(_err("script_path", "$.script.path", "script path required"))
        if not isinstance(script.get("sha256"), str) or not HEX_RE.fullmatch(script.get("sha256", "")):
            e.append(_err("script_sha256", "$.script.sha256", "script sha256 required"))
        expected_archive = "archive/scripts/" + str(script.get("sha256"))
        if script.get("archivePath") != expected_archive:
            e.append(_err("script_archive_path", "$.script.archivePath", "archivePath must equal " + expected_archive))
    arts = receipt.get("rawArtifacts")
    if not isinstance(arts, list) or not arts:
        e.append(_err("raw_artifacts", "$.rawArtifacts", "non-empty raw artifact list required"))
    elif root is not None:
        for i, a in enumerate(arts):
            p = "$.rawArtifacts[%d]" % i
            if not isinstance(a, dict) or not _nonempty_str(a.get("path")):
                e.append(_err("raw_artifact", p, "artifact path required")); continue
            rel = a["path"]
            if os.path.isabs(rel) or ".." in Path(rel).parts:
                e.append(_err("raw_artifact_path", p + ".path", "must be root-relative without ..")); continue
            fp = root / rel
            try:
                data = fp.read_bytes()
            except OSError:
                e.append(_err("raw_artifact_missing", p, rel)); continue
            if a.get("bytes") != len(data) or a.get("sha256") != hashlib.sha256(data).hexdigest():
                e.append(_err("raw_artifact_hash_mismatch", p, rel))
    if root is not None and isinstance(script, dict):
        sha = script.get("sha256")
        if isinstance(sha, str) and HEX_RE.fullmatch(sha):
            fp = root / "archive" / "scripts" / sha
            try:
                data = fp.read_bytes()
                mode = stat.S_IMODE(fp.stat().st_mode)
                if hashlib.sha256(data).hexdigest() != sha:
                    e.append(_err("script_archive_hash_mismatch", "$.script.archivePath", "retained bytes do not match script sha256"))
                if mode != 0o444:
                    e.append(_err("script_archive_mode", "$.script.archivePath", "archived script must be read-only mode 0444"))
            except OSError:
                e.append(_err("script_archive_missing", "$.script.archivePath", "receipt script archive object absent: " + sha))
    return e

def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(obj, indent=2, sort_keys=False) + "\n").encode("utf-8")
    path.write_bytes(data)

def build_receipt(root: Path, *, receipt_id: str, lane: str, rows: list[str], scope_claims: list[dict],
                  started_at: str, ended_at: str, baseline: dict, environment: dict, inputs: dict,
                  oracle: dict, commands: list[dict], expected: dict, observed: dict, comparison: dict,
                  raw_artifacts: list[dict], controls: dict, state_diff: dict, sanitization: dict,
                  script: dict, replay_command: str, limitations: list[str], supersedes: str | None = None,
                  evidence_class: str = "fresh_deterministic_probe", tool: dict | None = None,
                  replayable: bool = True) -> dict:
    """Construct, validate and atomically write <root>/receipts/<receipt_id>.json."""
    root = Path(root).resolve()
    receipt = {
        "schemaVersion": 2, "receiptId": receipt_id, "lane": lane, "rows": rows,
        "scopeClaimsCovered": scope_claims, "evidenceClass": evidence_class,
        "startedAtUtc": started_at, "endedAtUtc": ended_at, "baseline": baseline,
        "environment": environment, "inputs": inputs, "oracle": oracle, "commands": commands,
        "expected": expected, "observed": observed, "comparison": comparison,
        "rawArtifacts": raw_artifacts, "controls": controls, "stateDiff": state_diff,
        "sanitization": sanitization, "replayable": replayable, "replayCommand": replay_command,
        "limitations": limitations, "supersedes": supersedes, "script": script,
    }
    if tool is not None:
        receipt["tool"] = tool
    errors = validate_receipt(receipt, root)
    if errors:
        raise ValueError("invalid receipt %s: %s" % (receipt_id, json.dumps(errors[:8])))
    dest = root / "receipts" / (receipt_id + ".json")
    data = (json.dumps(receipt, indent=2) + "\n").encode("utf-8")
    if dest.exists():
        if dest.read_bytes() == data:
            return receipt
        raise FileExistsError("append-only receipt already exists with different bytes: " + str(dest))
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".receipt-", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return receipt

def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve()); return True
    except ValueError:
        return False

INVENTORY_FIELDS = ("ownedReceiptIds", "ownedReceiptCount", "additiveReceiptIds", "additiveReceiptCount",
                    "additiveReceipts", "totalReceiptCount", "receiptInventory", "separateEvidenceRoots")

def _inventory_digest(entries: list[dict]) -> str:
    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()

def _receipt_inventory_entries(root: Path) -> list[dict]:
    """Hash every receipt child in the shared root, classifying ownership explicitly."""
    root = Path(root).resolve()
    owned = set(_own_ids())
    entries = []
    for path in sorted((root / "receipts").glob("*.json")):
        raw = path.read_bytes()
        try:
            receipt = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            receipt = {}
        rid = receipt.get("receiptId") if isinstance(receipt, dict) and isinstance(receipt.get("receiptId"), str) else path.stem
        entries.append({"receiptId": rid, "filenameStem": path.stem, "path": "receipts/" + path.name,
                        "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "lane": receipt.get("lane") if isinstance(receipt, dict) else None,
                        "family": "owned_evidence_core" if path.stem in owned else "additive"})
    return entries

def apply_manifest_inventory(manifest: dict, root: Path) -> dict:
    """Refresh ownership and integrity fields without touching receipt bytes."""
    entries = _receipt_inventory_entries(root)
    owned = [entry for entry in entries if entry["family"] == "owned_evidence_core"]
    additive = [entry for entry in entries if entry["family"] == "additive"]
    manifest["ownedReceiptIds"] = sorted(entry["receiptId"] for entry in owned)
    manifest["ownedReceiptCount"] = len(owned)
    manifest["additiveReceiptIds"] = sorted(entry["receiptId"] for entry in additive)
    manifest["additiveReceiptCount"] = len(additive)
    manifest["additiveReceipts"] = {entry["filenameStem"]: {k: entry[k] for k in ("receiptId", "path", "bytes", "sha256", "lane")} for entry in additive}
    manifest["totalReceiptCount"] = len(entries)
    manifest["receiptInventory"] = {"algorithm": "sha256(JSON canonical entries)", "count": len(entries),
                                      "digest": _inventory_digest(entries), "entries": entries}
    manifest["receiptCountMeaning"] = "receiptCount/freshEquivalentCount/freshL8Count describe evidence-core-owned generated receipts; ownedReceiptCount + additiveReceiptCount = totalReceiptCount across shared receipts/*.json."
    roots = manifest.get("separateEvidenceRoots")
    if isinstance(roots, list):
        manifest["separateEvidenceRoots"] = [_separate_root_inventory(root, item) if isinstance(item, dict) else item for item in roots]
    return manifest

def _separate_root_inventory(root: Path, declared: dict) -> dict:
    """Hash every nested file and receipt of a separately audited evidence root."""
    root = Path(root).resolve()
    rel = declared.get("root")
    directory = root / rel if isinstance(rel, str) and rel and ".." not in Path(rel).parts else None
    entries: list[dict] = []
    actual_ids: list[str] = []
    if directory is not None and directory.is_dir():
        for path in sorted(directory.rglob("*")):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            entry = {"path": path.relative_to(root).as_posix(), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            entries.append(entry)
            if isinstance(rel, str) and Path(entry["path"]).parent.as_posix() == rel + "/receipts" and path.suffix == ".json":
                try:
                    nested = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    nested = {}
                rid = nested.get("receiptId") if isinstance(nested, dict) and isinstance(nested.get("receiptId"), str) else path.stem
                actual_ids.append(rid)
    inventory = {"present": bool(directory is not None and directory.is_dir()), "fileCount": len(entries),
                 "totalBytes": sum(entry["bytes"] for entry in entries), "digest": _inventory_digest(entries), "entries": entries}
    expected = sorted(i for i in (declared.get("receiptIds") or []) if isinstance(i, str))
    audit_path = declared.get("audit")
    result = dict(declared)
    result["inventory"] = inventory
    result["actualReceiptIds"] = sorted(actual_ids)
    result["missingExpectedReceiptIds"] = sorted(set(expected) - set(actual_ids))
    result["unexpectedReceiptIds"] = sorted(set(actual_ids) - set(expected))
    result["auditFile"] = next((e for e in entries if e["path"] == audit_path), None)
    return result

def refresh_manifest_inventory(root: Path) -> dict:
    """Read-only receipt graph plus atomic manifest metadata refresh for additive children."""
    root = Path(root).resolve()
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    before = json.dumps({key: manifest.get(key) for key in INVENTORY_FIELDS}, sort_keys=True)
    apply_manifest_inventory(manifest, root)
    after = json.dumps({key: manifest.get(key) for key in INVENTORY_FIELDS}, sort_keys=True)
    if before != after:
        manifest["inventoryUpdatedAtUtc"] = _now()
        _atomic_json(manifest_path, manifest)
    return manifest

def audit_receipts(root: Path) -> dict:
    """Independent fresh schema audit over <root>/receipts/*.json only."""
    root = Path(root).resolve()
    paths = sorted((root / "receipts").glob("*.json")) if (root / "receipts").is_dir() else []
    errors: list[dict] = []
    warnings: list[dict] = []
    ids: list[str] = []
    seen: set[str] = set()
    results: dict[str, int] = {}
    for path in paths:
        try:
            receipt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(_err("receipt_unreadable", path.name, str(exc))); continue
        errs = validate_receipt(receipt, root)
        errors.extend(errs)
        if not isinstance(receipt, dict):
            continue
        rid = receipt.get("receiptId")
        if isinstance(rid, str):
            if rid in seen:
                errors.append(_err("duplicate_receipt_id", rid, "receiptId appears more than once"))
            seen.add(rid); ids.append(rid)
            if path.stem != rid:
                errors.append(_err("receipt_filename_mismatch", path.name, "filename stem differs from receiptId " + rid))
        cls = receipt.get("evidenceClass")
        if cls == "existing_test_result":
            warnings.append({"code": "non_fresh_evidence_class", "receiptId": rid,
                             "detail": "existing_test_result is corroboration only",
                             "disposition": {"status": "reviewed", "decision": "not accepted as fresh deterministic evidence; no verdict upgrade"}})
        env = receipt.get("environment") if isinstance(receipt.get("environment"), dict) else {}
        cwd = env.get("cwd")
        if isinstance(cwd, str) and (cwd == str(root) or cwd.startswith(str(root) + os.sep) or _inside(root / "worktree-marker", Path(cwd)) and False):
            warnings.append({"code": "environment_cwd_inside_evidence_root", "receiptId": rid, "detail": cwd,
                             "disposition": {"status": "reviewed", "decision": "cwd is output/scratch under this fresh evidence root, not a frozen receipt path"}})
        comp = receipt.get("comparison") if isinstance(receipt.get("comparison"), dict) else {}
        r = comp.get("result")
        if isinstance(r, str):
            results[r] = results.get(r, 0) + 1
    manifest_errors: list[dict] = []
    manifest_path = root / "manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            declared = manifest.get("receipts")
            if not isinstance(declared, dict):
                manifest_errors.append(_err("manifest_receipts", "manifest.json", "manifest receipts must be object"))
            else:
                for rid, meta in declared.items():
                    p = root / (meta.get("path", "receipts/" + rid + ".json")) if isinstance(meta, dict) else root / "receipts" / (rid + ".json")
                    if not p.is_file():
                        manifest_errors.append(_err("manifest_receipt_missing", rid, "manifest lists absent receipt"))
                    elif isinstance(meta, dict) and meta.get("sha256") != hashlib.sha256(p.read_bytes()).hexdigest():
                        manifest_errors.append(_err("manifest_receipt_hash", rid, "receipt bytes differ from manifest pin"))
                fresh = manifest.get("freshEquivalentCount")
                if fresh != 63:
                    manifest_errors.append(_err("manifest_equivalent_count", "manifest.json", "expected exactly 63 fresh deterministic equivalents, got %r" % (fresh,)))
                omitted = manifest.get("omittedReceipts")
                if omitted != []:
                    manifest_errors.append(_err("manifest_omitted", "manifest.json", "omittedReceipts must be explicit empty list"))
            inventory = manifest.get("receiptInventory")
            if not isinstance(inventory, dict) or not isinstance(inventory.get("entries"), list):
                manifest_errors.append(_err("manifest_inventory_missing", "manifest.json", "receiptInventory with hashed entries required"))
            else:
                entries = inventory["entries"]
                actual = {("receipts/" + p.name): p for p in sorted((root / "receipts").glob("*.json"))}
                listed = set()
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                        manifest_errors.append(_err("manifest_inventory_entry", "manifest.json", "inventory entry malformed")); continue
                    rel = entry["path"]
                    if rel not in actual or rel in listed:
                        manifest_errors.append(_err("manifest_inventory_path", "manifest.json", "invalid or duplicate inventory path: " + rel)); continue
                    listed.add(rel)
                    raw = actual[rel].read_bytes()
                    if entry.get("bytes") != len(raw) or entry.get("sha256") != hashlib.sha256(raw).hexdigest():
                        manifest_errors.append(_err("manifest_inventory_hash", rel, "receipt bytes differ from manifest inventory pin"))
                for rel in sorted(set(actual) - listed):
                    manifest_errors.append(_err("manifest_inventory_incomplete", rel, "shared-root receipt is absent from manifest inventory"))
                if inventory.get("count") != len(entries) or inventory.get("digest") != _inventory_digest(entries):
                    manifest_errors.append(_err("manifest_inventory_digest", "manifest.json", "inventory count/digest mismatch"))
                owned_rows = [e for e in entries if isinstance(e, dict) and e.get("family") == "owned_evidence_core"]
                additive_rows = [e for e in entries if isinstance(e, dict) and e.get("family") == "additive"]
                if sorted(manifest.get("ownedReceiptIds", [])) != sorted(e.get("receiptId") for e in owned_rows) or manifest.get("ownedReceiptCount") != len(owned_rows):
                    manifest_errors.append(_err("manifest_owned_inventory", "manifest.json", "owned receipt ids/count differ from inventory"))
                if sorted(manifest.get("additiveReceiptIds", [])) != sorted(e.get("receiptId") for e in additive_rows) or manifest.get("additiveReceiptCount") != len(additive_rows):
                    manifest_errors.append(_err("manifest_additive_inventory", "manifest.json", "additive receipt ids/count differ from inventory"))
                if manifest.get("totalReceiptCount") != len(entries):
                    manifest_errors.append(_err("manifest_total_inventory", "manifest.json", "totalReceiptCount differs from inventory"))
            separate = manifest.get("separateEvidenceRoots")
            if not isinstance(separate, list):
                manifest_errors.append(_err("manifest_separate_roots", "manifest.json", "separateEvidenceRoots must explicitly declare separately audited roots"))
            else:
                for declared in separate:
                    if not isinstance(declared, dict) or not isinstance(declared.get("root"), str) or ".." in Path(declared["root"]).parts:
                        manifest_errors.append(_err("manifest_separate_root", "manifest.json", "malformed separate evidence root declaration")); continue
                    actual_root = _separate_root_inventory(root, declared)
                    if declared.get("inventory") != actual_root["inventory"]:
                        manifest_errors.append(_err("manifest_separate_root_inventory", declared["root"], "nested evidence files differ from manifest digests or inventory is absent"))
                    if actual_root["inventory"]["present"]:
                        if actual_root["auditFile"] is None:
                            manifest_errors.append(_err("manifest_separate_root_audit_missing", declared["root"], "separate root must retain its own audit file"))
                        if actual_root["missingExpectedReceiptIds"]:
                            manifest_errors.append(_err("manifest_separate_root_receipt_missing", declared["root"], ",".join(actual_root["missingExpectedReceiptIds"])))
                        if actual_root["unexpectedReceiptIds"]:
                            manifest_errors.append(_err("manifest_separate_root_receipt_unexpected", declared["root"], ",".join(actual_root["unexpectedReceiptIds"])))
        except (OSError, json.JSONDecodeError) as exc:
            manifest_errors.append(_err("manifest_unreadable", "manifest.json", str(exc)))
    arch = archive.verify_archive(root)
    for a in arch.get("errors", []):
        errors.append(_err("archive_" + str(a.get("code", "error")), str(a.get("path", "archive")), str(a.get("detail", ""))))
    errors.extend(manifest_errors)
    schema_errors = sum(1 for x in errors if x.get("code") in {
        "not_object", "schema_missing_keys", "schema_version", "receipt_id", "lane", "rows", "scope_claims",
        "scope_claim", "scope_claim_rowId", "scope_claim_aspect", "scope_claim_statement", "scope_claim_row_not_in_rows", "evidence_class",
        "timestamp", "baseline", "baseline_head", "baseline_vendorCommit", "baseline_pactVersion",
        "baseline_hooksManifestSha256", "baseline_frameworkVersion", "baseline_hostVersion", "environment",
        "environment_cwd", "environment_env_whitelist", "envWhitelist_missing_keys", "observed_environment",
        "environment_cwd_mismatch", "observed_environment_keys", "environment_env_whitelist_mismatch",
        "inputs", "oracle", "expected", "observed", "commands", "command", "command_argv", "command_cwd",
        "command_exit", "command_duration", "comparison", "comparison_result", "comparison_summary",
        "comparison_predicates", "controls", "stateDiff", "sanitization", "replayable", "replay_command",
        "limitations", "supersedes", "script", "script_path", "script_sha256", "script_archive_path",
        "raw_artifacts", "raw_artifact", "raw_artifact_path", "raw_artifact_missing", "raw_artifact_hash_mismatch",
        "receipt_unreadable", "duplicate_receipt_id", "receipt_filename_mismatch",
    })
    passed = len(errors) == 0
    owned_audited = sorted(rid for rid in ids if rid in set(_own_ids()))
    additive_audited = sorted(rid for rid in ids if rid not in set(_own_ids()))
    return {
        "schemaVersion": 2, "kind": "dsh-parity-evidence-audit", "generatedAtUtc": _now(), "root": str(root),
        "pass": passed, "audit_pass": passed, "schema_errors": schema_errors,
        "errors": errors, "warnings": warnings, "warningCount": len(warnings),
        "warningsDispositioned": all(isinstance(w.get("disposition"), dict) and w["disposition"].get("status") == "reviewed" for w in warnings),
        "receiptsAudited": len(paths), "receiptIds": sorted(ids), "comparisonResults": dict(sorted(results.items())),
        "auditedOwnedCount": len(owned_audited), "auditedOwnedReceiptIds": owned_audited,
        "auditedAdditiveCount": len(additive_audited), "auditedAdditiveReceiptIds": additive_audited,
        "auditScope": "all receipts/*.json directly under root; separate nested audit roots are declared in manifest.separateEvidenceRoots",
        "archiveVerification": arch, "manifestErrors": manifest_errors,
        "namespace": NEW_NAMESPACE,
    }

# The archived runner is deliberately a single self-contained source payload:
# its exact executed bytes are what archive/scripts/<sha256> retains.
PROBE_RUNNER = r'''#!/usr/bin/env python3
import sys, os, json, subprocess, time, hashlib, signal, threading, shutil
from pathlib import Path

LANE, OLD_ID, WT, SCRATCH = sys.argv[1:5]
WT = Path(WT).resolve(); SCRATCH = Path(SCRATCH).resolve(); PROJECT = SCRATCH / "project"
ENV = dict(os.environ)
ENV_KEYS = sorted(os.environ.keys())
COMMANDS = []
RESULTS = {}

# Each command runs in a fresh session/process group whose id is the leader
# pid. Supervision is identity-anchored and non-reaping: the unreaped leader
# (live or zombie) holds the numeric PGID allocation while C-locale ps
# snapshots revalidate pid==pgid and the captured start token. The numeric
# group is signalled only immediately after positive fresh revalidation, and
# Popen.wait reaps only after a verified snapshot shows an exited/zombie leader
# and no live group members. Unverifiable/revoked ownership fails closed.
# A descendant that calls setsid/start_new_session leaves the owned group and
# is neither observed nor guaranteed killed by this portable anchoring.
class OwnedProcessTimeout(RuntimeError):
    def __init__(self, argv, timeout, stdout, stderr):
        super().__init__("command %r timed out after %ss" % (list(argv), timeout))
        self.argv, self.timeout, self.stdout, self.stderr = list(argv), timeout, stdout, stderr

class ProcessCleanupError(RuntimeError):
    def __init__(self, *args):
        super().__init__(*args)
        self.owned_group_verified = False

class _OwnedTermination(BaseException):
    pass

_OWNED_TERMINATION_PENDING = 0
_OWNED_TERMINATION_DEFERRED = False
# Reporting attribution: a started owned child is outstanding until anchored
# cleanup has positively proved drain and reaped it.  An unverified outcome is
# sticky for the rest of this process; no later return can invent proof.
_OWNED_CHILDREN_ACTIVE = 0
_OWNED_CHILD_UNVERIFIED = False

def _owned_mark_child_started():
    global _OWNED_CHILDREN_ACTIVE
    _OWNED_CHILDREN_ACTIVE += 1

def _owned_mark_child_reaped():
    """Record one positively verified drain+reap of a child this process started."""
    global _OWNED_CHILDREN_ACTIVE
    if _OWNED_CHILDREN_ACTIVE > 0:
        _OWNED_CHILDREN_ACTIVE -= 1

def _owned_mark_child_unverified():
    global _OWNED_CHILD_UNVERIFIED
    _OWNED_CHILD_UNVERIFIED = True

def _owned_reporting_proof():
    """True only when no owned child is unresolved and none ever lost proof."""
    return _OWNED_CHILDREN_ACTIVE == 0 and not _OWNED_CHILD_UNVERIFIED

def _on_owned_termination(signum, frame):
    global _OWNED_TERMINATION_PENDING
    _OWNED_TERMINATION_PENDING += 1

def _checkpoint_owned_termination():
    global _OWNED_TERMINATION_PENDING, _OWNED_TERMINATION_DEFERRED
    if _OWNED_TERMINATION_PENDING > 0 and not _OWNED_TERMINATION_DEFERRED:
        _OWNED_TERMINATION_PENDING = 0
        _OWNED_TERMINATION_DEFERRED = True
        raise _OwnedTermination()

def _read_process_snapshot():
    """Return (rows, error) from C-locale ps; any uncertainty is fail-closed."""
    ps = shutil.which("ps") or "/bin/ps"
    child_env = dict(os.environ)
    child_env["LC_ALL"] = "C"
    child_env["LANG"] = "C"
    try:
        cp = subprocess.run([ps, "-axo", "pid=,ppid=,pgid=,stat=,lstart="],
                            capture_output=True, timeout=5.0, env=child_env)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "process snapshot unavailable: %s" % (exc,)
    # Decode explicitly and strictly inside the fail-closed boundary: malformed
    # bytes in ps output are uncertainty, never an escaping UnicodeDecodeError.
    try:
        raw_stdout = cp.stdout if isinstance(cp.stdout, (bytes, bytearray)) else (cp.stdout or "").encode("utf-8")
        raw_stderr = cp.stderr if isinstance(cp.stderr, (bytes, bytearray)) else (cp.stderr or "").encode("utf-8")
        stdout = bytes(raw_stdout).decode("utf-8", errors="strict")
        stderr = bytes(raw_stderr).decode("utf-8", errors="strict")
    except UnicodeError as exc:
        return None, "process snapshot output was not valid UTF-8: %s" % (exc,)
    if cp.returncode != 0:
        return None, "process snapshot exited %s: %s" % (cp.returncode, (stderr or "").strip()[:200])
    rows = []
    seen = set()
    for line in (stdout or "").splitlines():
        if not line.strip():
            continue
        parts = line.strip().split(None, 4)
        if len(parts) != 5:
            return None, "malformed process snapshot row"
        pid_s, ppid_s, pgid_s, state, start = parts
        try:
            pid, ppid, pgid = int(pid_s), int(ppid_s), int(pgid_s)
        except ValueError:
            return None, "non-numeric pid/ppid/pgid in process snapshot"
        start = " ".join(start.split())
        # Linux kernel threads legitimately report PGID 0 and therefore cannot
        # belong to any owned positive process group.  Keep every row's identity
        # strict, but do not reject the whole snapshot for those unrelated
        # rows; anchor capture still requires a positive pid==pgid leader and
        # signalling still requires a fresh positive matching anchor.
        if pid <= 0 or ppid < 0 or pgid < 0 or not state or not start:
            return None, "incomplete process identity in snapshot"
        if pid in seen:
            return None, "duplicate pid %d in process snapshot" % pid
        seen.add(pid)
        rows.append({"pid": pid, "ppid": ppid, "pgid": pgid, "state": state, "start": start})
    if not rows:
        return None, "empty process snapshot"
    return rows, None


def _capture_leader_anchor(p):
    """Capture pid==pgid==leader plus its start token while Popen is unreaped."""
    if p.returncode is not None:
        raise ProcessCleanupError("owned leader was already reaped before its identity was anchored")
    rows, error = _read_process_snapshot()
    if error is not None:
        raise ProcessCleanupError("cannot verify owned leader identity before reaping: %s" % error)
    matches = [row for row in rows if row["pid"] == p.pid]
    if len(matches) != 1:
        raise ProcessCleanupError("owned unreaped leader pid %d is absent or ambiguous in process snapshot" % p.pid)
    leader = matches[0]
    if leader["pgid"] != p.pid or not leader["start"]:
        raise ProcessCleanupError("pid %d is not verified as the fresh session/process-group leader (pgid=%d, start=%r)" % (p.pid, leader["pgid"], leader["start"]))
    return {"pid": p.pid, "pgid": p.pid, "start": leader["start"]}


def _owned_group_snapshot(p, anchor):
    """Freshly verify an anchor while its leader is still unreaped; no numeric signal here."""
    if not isinstance(anchor, dict) or anchor.get("pid") != p.pid or anchor.get("pgid") != p.pid or not anchor.get("start"):
        raise ProcessCleanupError("refusing owned-group operation without a positively captured matching leader anchor")
    if anchor["pgid"] <= 1 or anchor["pgid"] == os.getpgrp():
        raise ProcessCleanupError("refusing numeric signalling of supervisor/invalid group %d" % anchor["pgid"])
    if p.returncode is not None:
        raise ProcessCleanupError("owned leader pid %d was reaped; its numeric group identity is revoked and never signalled" % p.pid)
    rows, error = _read_process_snapshot()
    if error is not None:
        raise ProcessCleanupError("cannot verify anchored owned group %d: %s; no numeric signal sent" % (anchor["pgid"], error))
    leaders = [row for row in rows if row["pid"] == anchor["pid"]]
    if len(leaders) != 1:
        raise ProcessCleanupError("anchored leader pid %d is absent or ambiguous; ownership revoked, no numeric signal sent" % anchor["pid"])
    leader = leaders[0]
    if leader["pgid"] != anchor["pgid"] or leader["start"] != anchor["start"]:
        raise ProcessCleanupError("anchored leader identity mismatch for pid %d (pgid=%d, start=%r != %r); ownership revoked" % (anchor["pid"], leader["pgid"], leader["start"], anchor["start"]))
    live_members = [row for row in rows if row["pgid"] == anchor["pgid"] and row["pid"] != anchor["pid"] and not row["state"].startswith("Z")]
    return {"leader": leader, "leader_exited": leader["state"].startswith("Z"), "live_members": live_members}


def _signal_anchored_group(p, anchor, sig):
    """Signal a numeric PGID only immediately after positive fresh anchor verification."""
    info = _owned_group_snapshot(p, anchor)
    if info["leader_exited"] and not info["live_members"]:
        return info
    try:
        os.killpg(anchor["pgid"], sig)
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        # macOS killpg can return EPERM when the group became zombie-only
        # between the fresh snapshot and the numeric signal.  Re-read the
        # anchored state immediately: only a positive fresh proof that the
        # leader exited and no live same-group member remains is drained.
        # A live, unavailable, or mismatched fresh snapshot stays fail-closed.
        try:
            fresh = _owned_group_snapshot(p, anchor)
        except ProcessCleanupError as verify_exc:
            raise ProcessCleanupError("permission denied signalling anchored owned group %d and fresh ownership verification failed: %s; cleanup unverified" % (anchor["pgid"], verify_exc)) from exc
        if fresh["leader_exited"] and not fresh["live_members"]:
            return fresh
        raise ProcessCleanupError("permission denied signalling anchored owned group %d and fresh snapshot still shows live members; cleanup unverified" % anchor["pgid"]) from exc
    except OSError as exc:
        # Any other killpg OSError (for example EINVAL) is uncertainty about
        # signal delivery, not a harmless no-op: fail closed as a cleanup
        # failure with scratch preserved, never a raw OSError -> generic rc1.
        raise ProcessCleanupError("failed signalling anchored owned group %d with signal %s: %s; cleanup unverified" % (anchor["pgid"], sig, exc)) from exc
    return info


def _new_owned_stop_state(grace: float, hard_timeout: float):
    started = time.monotonic()
    return {"grace": grace, "hard_timeout": hard_timeout, "started": started,
            "term_deadline": started + max(0.0, grace),
            "kill_deadline": started + max(0.0, grace) + max(0.0, hard_timeout),
            "term_sent": False, "kill_sent": False, "stage": "before-term",
            "stage_interruptions": 0, "interruption": None, "interruptions": 0,
            "cleanup_interruption": None, "reap_deadline": None, "reap_interruptions": 0,
            "drained_verified": False, "reaped_verified": False}


def _ensure_owned_stop_state(p: subprocess.Popen, grace: float, hard_timeout: float):
    existing = getattr(p, "_owned_stop_state", None)
    if isinstance(existing, dict):
        return existing
    state = _new_owned_stop_state(grace, hard_timeout)
    p._owned_stop_state = state
    return state


def _stop_owned_process_impl(p: subprocess.Popen, anchor: dict | None, state: dict):
    """Shield anchored TERM -> grace -> KILL -> verification with fixed deadlines.

    Deadlines are fixed when cleanup starts, independent of whether an
    interruption prevented signal bookkeeping.  Each stage has a finite
    interruption budget; exhausting it fails closed as unverified, never as a
    later success merely because the interruption storm stopped.  The Popen
    child is never polled, waited, or reaped here.
    """
    while True:
        try:
            _checkpoint_owned_termination()
            info = _owned_group_snapshot(p, anchor)
            if info["leader_exited"] and not info["live_members"]:
                state["drained_verified"] = True
                return state.get("interruption")
            now = time.monotonic()
            # Each stage is attempted once on the uninterrupted path even if a
            # very small hard_timeout elapsed during snapshot/signal overhead;
            # the fixed deadline bounds waiting/verification after delivery.
            # The dead-before-TERM path above returns drained without signals.
            if not state["term_sent"]:
                state["stage"] = "term-delivery"
                _signal_anchored_group(p, anchor, signal.SIGTERM)
                state["term_sent"] = True
                state["stage"] = "term-grace"
                state["stage_interruptions"] = 0
                continue
            if not state["kill_sent"]:
                if now < state["term_deadline"]:
                    time.sleep(min(0.01, state["term_deadline"] - now))
                    continue
                state["stage"] = "kill-delivery"
                _signal_anchored_group(p, anchor, signal.SIGKILL)
                state["kill_sent"] = True
                state["stage"] = "kill-verification"
                state["stage_interruptions"] = 0
                continue
            if now >= state["kill_deadline"]:
                raise ProcessCleanupError("anchored owned process group %d exceeded its fixed cleanup deadline before verification; cleanup unverified" % anchor["pgid"])
            if now < state["kill_deadline"]:
                time.sleep(min(0.01, state["kill_deadline"] - now))
                continue
            raise ProcessCleanupError("anchored owned process group %d still has live members after SIGTERM (%ss) and SIGKILL (%ss); ownership was reverified but cleanup is unverified" % (anchor["pgid"], state["grace"], state["hard_timeout"]))
        except ProcessCleanupError as cleanup:
            interruption = state.get("interruption")
            if interruption is not None:
                pgid = anchor.get("pgid") if isinstance(anchor, dict) else None
                err = ProcessCleanupError("anchored owned process group %s cleanup was interrupted (%s) and then failed: %s" % (pgid, type(interruption).__name__, cleanup))
                err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
                raise err from interruption
            raise
        except BaseException as exc:
            if state.get("interruption") is None:
                state["interruption"] = exc
            state["interruptions"] = state.get("interruptions", 0) + 1
            state["stage_interruptions"] = state.get("stage_interruptions", 0) + 1
            pgid = anchor.get("pgid") if isinstance(anchor, dict) else None
            if time.monotonic() >= state["kill_deadline"]:
                err = ProcessCleanupError("anchored owned process group %s cleanup was interrupted (%s) before death could be verified within its fixed deadline; cleanup unverified" % (pgid, type(exc).__name__))
                err.owned_group_verified = False
                raise err from state["interruption"]
            if state["stage_interruptions"] >= 8:
                err = ProcessCleanupError("anchored owned process group %s cleanup was repeatedly interrupted (%s) during %s; cleanup unverified" % (pgid, type(exc).__name__, state.get("stage")))
                err.owned_group_verified = False
                raise err from state["interruption"]
            continue


def _stop_owned_process(p: subprocess.Popen, anchor: dict | None = None, *, grace: float = 0.5, hard_timeout: float = 3.0) -> bool:
    """Terminate an anchored owned group while its leader is still unreaped.

    Returning True requires a fresh snapshot showing the exited/zombie leader
    and no live group members; only then may the caller reap.  Interruptions are
    recorded and cleanup continues against fixed absolute deadlines, but is
    still reported as ProcessCleanupError with owned_group_verified True only
    when drain was actually verified.  Exhausted interruption budgets fail
    closed with owned_group_verified False.
    """
    existing = getattr(p, "_owned_stop_state", None)
    if isinstance(existing, dict):
        state = existing
    else:
        state = _new_owned_stop_state(grace, hard_timeout)
    interruption = _stop_owned_process_impl(p, anchor, state)
    if interruption is not None:
        pgid = anchor.get("pgid") if isinstance(anchor, dict) else None
        err = ProcessCleanupError("anchored owned process group %s was verified drained after cleanup was interrupted (%s); cleanup is still reported as failed" % (pgid, type(interruption).__name__))
        err.owned_group_verified = True
        raise err from interruption
    return True


def _leader_has_exited(p) -> bool:
    """Observe leader exit without reaping it, so the zombie keeps the anchor."""
    waitid = getattr(os, "waitid", None)
    if waitid is None or not hasattr(os, "WNOWAIT"):
        raise ProcessCleanupError("os.waitid WNOWAIT is unavailable; cannot observe exit without reaping the ownership anchor")
    if p.returncode is not None:
        raise ProcessCleanupError("owned leader pid %d was reaped before anchored supervision observed exit" % p.pid)
    try:
        status = waitid(os.P_PID, p.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError as exc:
        raise ProcessCleanupError("cannot observe unreaped owned leader pid %d without reaping it" % p.pid) from exc
    return status is not None


def _output_text(sink) -> str:
    return b"".join(tuple(sink["chunks"])).decode("utf-8", errors="replace")


def _start_output_reader(stream, sink):
    def drain():
        try:
            fd = stream.fileno()
            while True:
                block = os.read(fd, 65536)
                if not block:
                    break
                sink["chunks"].append(block)
        except (OSError, ValueError) as exc:
            sink["error"] = str(exc)
    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    return thread


def _join_output_readers(threads, timeout: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            thread.join(remaining)
    return all(not thread.is_alive() for thread in threads)


def _cleanup_and_reap_owned_process(p: subprocess.Popen, anchor: dict | None, *, grace: float, hard_timeout: float):
    """Stop and reap an anchored process with persistent, bounded shielding.

    State and fixed absolute deadlines persist across helper retries.  Drained
    verification is required before Popen.wait; verified-drained/reaped paths
    carry owned_group_verified True even when interruption makes them report a
    cleanup failure.  Exhausted interruption budgets are unverified False.
    """
    state = _ensure_owned_stop_state(p, grace, hard_timeout)
    cleanup_interruption = state.get("cleanup_interruption")
    if state.get("drained_verified") and p.returncode is not None:
        # A raw exception may land after the real Popen.wait completed but
        # before this helper returned.  Retrying must not re-signal a reaped
        # identity or misreport that proven drain/reap as unverified.
        state["reaped_verified"] = True
        return p.returncode, cleanup_interruption
    while True:
        try:
            try:
                _stop_owned_process(p, anchor, grace=grace, hard_timeout=hard_timeout)
            except ProcessCleanupError as cleanup:
                if not getattr(cleanup, "owned_group_verified", False):
                    raise
                interruption = cleanup.__cause__ if cleanup.__cause__ is not None else cleanup
                state["drained_verified"] = True
                if cleanup_interruption is None:
                    cleanup_interruption = interruption
                if state.get("interruption") is None:
                    state["interruption"] = interruption
                state["cleanup_interruption"] = cleanup_interruption
            except BaseException as exc:
                if cleanup_interruption is None:
                    cleanup_interruption = exc
                if state.get("interruption") is None:
                    state["interruption"] = exc
                    state["interruptions"] = state.get("interruptions", 0) + 1
                state["cleanup_interruption"] = cleanup_interruption
                try:
                    interruption = _stop_owned_process_impl(p, anchor, state)
                except ProcessCleanupError as cleanup:
                    cause = state.get("interruption") if state.get("interruption") is not None else cleanup_interruption
                    err = ProcessCleanupError("anchored owned process-group cleanup failed after interruption: %s" % cleanup)
                    err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
                    raise err from cause
                if interruption is not None and cleanup_interruption is None:
                    cleanup_interruption = interruption
                    state["cleanup_interruption"] = cleanup_interruption
            if state.get("drained_verified"):
                state["reaped_verified"] = p.returncode is not None
            break
        except ProcessCleanupError:
            raise
        except BaseException as exc:
            if cleanup_interruption is None:
                cleanup_interruption = exc
            if state.get("interruption") is None:
                state["interruption"] = exc
            state["cleanup_interruption"] = cleanup_interruption
            state["interruptions"] = state.get("interruptions", 0) + 1
            if state.get("interruptions", 0) >= 32:
                err = ProcessCleanupError("anchored owned process-group cleanup was repeatedly interrupted (%s) before completion; cleanup unverified" % type(exc).__name__)
                err.owned_group_verified = False
                raise err from state["interruption"]
            continue
    if state.get("reap_deadline") is None:
        state["reap_deadline"] = time.monotonic() + max(0.0, hard_timeout)
    reap_deadline = state["reap_deadline"]
    while p.returncode is None:
        try:
            _checkpoint_owned_termination()
            remaining = reap_deadline - time.monotonic()
            if remaining <= 0:
                err = ProcessCleanupError("anchored group verified empty but final leader reap timed out after %ss" % hard_timeout)
                err.owned_group_verified = True
                if cleanup_interruption is not None:
                    raise err from cleanup_interruption
                raise err
            p.wait(timeout=remaining)
            state["reaped_verified"] = p.returncode is not None
        except ProcessCleanupError:
            raise
        except subprocess.TimeoutExpired as wait_exc:
            err = ProcessCleanupError("anchored group verified empty but final leader reap failed: %s" % wait_exc)
            err.owned_group_verified = True
            if cleanup_interruption is not None:
                raise err from cleanup_interruption
            raise err from wait_exc
        except BaseException as exc:
            if cleanup_interruption is None:
                cleanup_interruption = exc
            if state.get("interruption") is None:
                state["interruption"] = exc
            state["cleanup_interruption"] = cleanup_interruption
            state["reap_interruptions"] = state.get("reap_interruptions", 0) + 1
            if state["reap_interruptions"] >= 8 or time.monotonic() >= reap_deadline:
                err = ProcessCleanupError("anchored group was verified drained but final leader reap was interrupted (%s); cleanup is reported failed" % type(exc).__name__)
                err.owned_group_verified = True
                raise err from cleanup_interruption
            continue
    return p.returncode, cleanup_interruption


def _run_anchored_cleanup(p: subprocess.Popen, anchor: dict | None, *, grace: float, hard_timeout: float):
    """Retry only raw entry/escape interruptions with the same persistent state."""
    first_interruption = None
    attempts = 0
    while True:
        try:
            state = _ensure_owned_stop_state(p, grace, hard_timeout)
            if first_interruption is not None and state.get("cleanup_interruption") is None:
                if state.get("interruption") is None:
                    state["interruption"] = first_interruption
                state["cleanup_interruption"] = first_interruption
                state["entry_interruptions"] = state.get("entry_interruptions", 0) + 1
                state["interruptions"] = state.get("interruptions", 0) + 1
            return _cleanup_and_reap_owned_process(p, anchor, grace=grace, hard_timeout=hard_timeout)
        except ProcessCleanupError:
            raise
        except BaseException as exc:
            if first_interruption is None:
                first_interruption = exc
            attempts += 1
            state = getattr(p, "_owned_stop_state", None)
            if isinstance(state, dict):
                if state.get("interruption") is None:
                    state["interruption"] = first_interruption
                if state.get("cleanup_interruption") is None:
                    state["cleanup_interruption"] = first_interruption
            if attempts >= 8:
                err = ProcessCleanupError("anchored owned process-group cleanup was repeatedly interrupted (%s) at entry before the cleanup helper could proceed; cleanup unverified" % type(first_interruption).__name__)
                err.owned_group_verified = False
                raise err from first_interruption
            continue


def _join_readers_after_cleanup(readers, timeout: float, argv, cleanup_interruption, phase: str):
    """Bounded output-reader join that survives interruptions to its fixed deadline."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        remaining = max(0.0, deadline - time.monotonic())
        try:
            finished = _join_output_readers(readers, remaining)
            return finished, cleanup_interruption
        except BaseException as exc:
            if cleanup_interruption is None:
                cleanup_interruption = exc
            if time.monotonic() >= deadline:
                err = ProcessCleanupError("command %r %s; output collection was interrupted (%s) after anchored cleanup; cleanup is reported failed" % (list(argv), phase, type(exc).__name__))
                err.owned_group_verified = True
                raise err from cleanup_interruption
            continue


def _finalize_owned_process(argv, p: subprocess.Popen, anchor: dict | None, readers, out_sink, err_sink, *,
                           grace: float, hard_timeout: float, timeout: float, timed_out: bool,
                           reader_deadline: float, cleanup_failure_exit: int):
    """Finish an owned command with truthful timeout/cleanup-failure precedence.

    Only a ProcessCleanupError already classified by this supervisor bypasses
    interruption conversion here; raw RuntimeError or any other exception is
    handled as an interruption.  Legitimate output-sink/timeout outcomes are
    marked after conversion and only after anchored cleanup was verified.
    """
    phase = ("timed out after %ss" % timeout) if timed_out else "exited"
    timeout_out = _output_text(out_sink) if timed_out else None
    timeout_err = _output_text(err_sink) if timed_out else None
    try:
        returncode, cleanup_interruption = _run_anchored_cleanup(p, anchor, grace=grace, hard_timeout=hard_timeout)
    except ProcessCleanupError as cleanup:
        if getattr(cleanup, "owned_group_verified", False) is True:
            _owned_mark_child_reaped()
        else:
            _owned_mark_child_unverified()
        if timed_out:
            err = ProcessCleanupError("command %r timed out after %ss and anchored owned process-group cleanup failed: %s" % (list(argv), timeout, cleanup))
        else:
            err = ProcessCleanupError("command %r exited but anchored owned process-group cleanup failed: %s" % (list(argv), cleanup))
        err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
        raise err from cleanup
    except BaseException as exc:
        _owned_mark_child_unverified()
        err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) before completion; cleanup unverified" % (list(argv), phase, type(exc).__name__))
        err.owned_group_verified = False
        raise err from exc
    # Anchored cleanup returned only after a fresh snapshot proved the leader
    # exited and every group member was gone, then Popen.wait reaped the leader.
    _owned_mark_child_reaped()
    sink_failure = None
    timeout_values = None
    try:
        if cleanup_interruption is not None:
            err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s); cleanup is reported failed even if its owned group was verified drained and reaped" % (list(argv), phase, type(cleanup_interruption).__name__))
            err.owned_group_verified = True
            raise err from cleanup_interruption
        if returncode == cleanup_failure_exit:
            details = _output_text(out_sink) or _output_text(err_sink)
            err = ProcessCleanupError("command %r %s and reaped child reported reserved cleanup-failure exit %s; this is a cleanup failure, never an ordinary timeout or success: %s" % (list(argv), phase, returncode, details[-2000:]))
            err.owned_group_verified = True
            raise err
        if timed_out:
            _, timeout_join_interruption = _join_readers_after_cleanup(readers, min(0.2, grace), argv, None, phase)
            if timeout_join_interruption is not None:
                err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) during timeout output collection; cleanup is reported failed" % (list(argv), phase, type(timeout_join_interruption).__name__))
                err.owned_group_verified = True
                raise err from timeout_join_interruption
            timeout_values = (timeout_out, timeout_err)
        else:
            finished, join_interruption = _join_readers_after_cleanup(readers, max(reader_deadline - time.monotonic(), 0.05), argv, None, phase)
            if join_interruption is not None:
                err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) during output collection; cleanup is reported failed" % (list(argv), phase, type(join_interruption).__name__))
                err.owned_group_verified = True
                raise err from join_interruption
            out, err = _output_text(out_sink), _output_text(err_sink)
            if out_sink["error"] or err_sink["error"]:
                sink_failure = out_sink["error"] or err_sink["error"]
            elif not finished:
                timeout_values = (out, err)
            else:
                return subprocess.CompletedProcess(argv, returncode, out, err)
    except ProcessCleanupError:
        # Only cleanup results already classified by this supervisor bypass
        # conversion.  A raw RuntimeError (or any other unexpected exception)
        # here is an interruption, never an ordinary result.
        raise
    except BaseException as exc:
        err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) during finalization; cleanup is reported failed" % (list(argv), phase, type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc
    # Legitimate output-sink and timeout outcomes are raised only after
    # classified conversion has ended, and carry an explicit proof marker so
    # the outer supervisor never confuses them with a raw injected RuntimeError.
    if sink_failure is not None:
        failure = RuntimeError("failed reading supervised command output after verified cleanup: %s" % sink_failure)
        failure._owned_after_verified_cleanup = True
        raise failure
    if timeout_values is not None:
        failure = OwnedProcessTimeout(argv, timeout, timeout_values[0], timeout_values[1])
        failure._owned_after_verified_cleanup = True
        if timed_out:
            raise failure from None
        raise failure
    raise AssertionError("owned process finalization reached no outcome")

def _run_owned_process(argv, *, cwd, env, timeout, grace=0.5, hard_timeout=3.0):
    """Run one command under identity-anchored, non-reaping group supervision.

    The embedded runner's SIGTERM handler only records a pending termination at
    a safe checkpoint; it never raises asynchronously.  A first observed
    interruption during setup, wait, or cleanup drives anchored cleanup against
    fixed absolute deadlines and is reported as cleanup failure (exit 86),
    never an ordinary success, timeout, or rc1.  Exhausted interruption
    budgets fail closed with owned_group_verified False and preserve scratch.
    Portable limits: detached setsid descendants are outside the group,
    ps/waitid failure is fail-closed, and SIGKILL/native crashes are not
    unwindable.
    """
    try:
        _checkpoint_owned_termination()
    except BaseException as exc:
        err = ProcessCleanupError("command %r termination observed before spawn (%s); no owned child was started" % (list(argv), type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc
    p = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    _owned_mark_child_started()
    out_sink = {"chunks": [], "error": None}
    err_sink = {"chunks": [], "error": None}
    readers = []
    anchor = None
    started = time.monotonic()
    deadline = started + timeout
    try:
        _checkpoint_owned_termination()
        readers = [_start_output_reader(p.stdout, out_sink), _start_output_reader(p.stderr, err_sink)]
        _checkpoint_owned_termination()
        anchor = _capture_leader_anchor(p)
    except ProcessCleanupError as exc:
        err = ProcessCleanupError("command %r ownership capture failed before supervision (no numeric group signal sent): %s" % (list(argv), exc))
        err.owned_group_verified = False
        _owned_mark_child_unverified()
        raise err from exc
    except BaseException as exc:
        recapture_deadline = time.monotonic() + max(0.0, hard_timeout)
        attempts = 0
        while anchor is None and attempts < 8:
            attempts += 1
            try:
                _checkpoint_owned_termination()
                anchor = _capture_leader_anchor(p)
            except ProcessCleanupError as capture_error:
                err = ProcessCleanupError("command %r was interrupted during setup (%s) and ownership recapture failed (%s); no numeric signal sent, cleanup unverified" % (list(argv), type(exc).__name__, capture_error))
                err.owned_group_verified = False
                raise err from exc
            except BaseException as nested:
                if attempts >= 8 or time.monotonic() >= recapture_deadline:
                    err = ProcessCleanupError("command %r was interrupted during setup (%s) and ownership recapture was repeatedly interrupted (%s); no numeric signal sent, cleanup unverified" % (list(argv), type(exc).__name__, type(nested).__name__))
                    err.owned_group_verified = False
                    _owned_mark_child_unverified()
                    raise err from exc
        if anchor is None:
            err = ProcessCleanupError("command %r was interrupted during setup (%s) and ownership could not be re-established; no numeric signal sent, cleanup unverified" % (list(argv), type(exc).__name__))
            err.owned_group_verified = False
            _owned_mark_child_unverified()
            raise err from exc
        try:
            _, setup_cleanup_interruption = _run_anchored_cleanup(p, anchor, grace=grace, hard_timeout=hard_timeout)
        except ProcessCleanupError as cleanup:
            err = ProcessCleanupError("command %r was interrupted during setup (%s) and anchored owned process-group cleanup failed: %s" % (list(argv), type(exc).__name__, cleanup))
            err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
            if err.owned_group_verified is True:
                _owned_mark_child_reaped()
            else:
                _owned_mark_child_unverified()
            raise err from cleanup
        except BaseException as nested:
            err = ProcessCleanupError("command %r was interrupted during setup (%s) and cleanup was repeatedly interrupted (%s); cleanup unverified" % (list(argv), type(exc).__name__, type(nested).__name__))
            err.owned_group_verified = False
            _owned_mark_child_unverified()
            raise err from exc
        _owned_mark_child_reaped()
        err = ProcessCleanupError("command %r was interrupted during setup (%s); anchored owned process-group cleanup verified drained and reaped; cleanup is reported failed" % (list(argv), type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc

    timed_out = False
    waiting = True
    cleanup_grace = grace
    try:
        while True:
            _checkpoint_owned_termination()
            if _leader_has_exited(p):
                waiting = False
                cleanup_grace = 0.5
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                waiting = False
                timed_out = True
                break
            time.sleep(min(0.01, remaining))
        return _finalize_owned_process(argv, p, anchor, readers, out_sink, err_sink,
                                       grace=cleanup_grace, hard_timeout=hard_timeout, timeout=timeout,
                                       timed_out=timed_out, reader_deadline=deadline, cleanup_failure_exit=86)
    except ProcessCleanupError:
        raise
    except BaseException as exc:
        if getattr(exc, "_owned_after_verified_cleanup", False) is True:
            raise
        try:
            _, cleanup_interruption = _run_anchored_cleanup(p, anchor, grace=cleanup_grace, hard_timeout=hard_timeout)
        except ProcessCleanupError as cleanup:
            err = ProcessCleanupError("command %r was interrupted (%s) and anchored owned process-group cleanup failed: %s" % (list(argv), type(exc).__name__, cleanup))
            err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
            if err.owned_group_verified is True:
                _owned_mark_child_reaped()
            else:
                _owned_mark_child_unverified()
            raise err from cleanup
        except BaseException as nested:
            err = ProcessCleanupError("command %r was interrupted (%s) and cleanup was repeatedly interrupted (%s); cleanup unverified" % (list(argv), type(exc).__name__, type(nested).__name__))
            err.owned_group_verified = False
            _owned_mark_child_unverified()
            raise err from exc
        _owned_mark_child_reaped()
        if cleanup_interruption is not None:
            err = ProcessCleanupError("command %r was interrupted (%s) during cleanup; anchored owned process-group cleanup verified drained and reaped; cleanup is reported failed" % (list(argv), type(exc).__name__))
            err.owned_group_verified = True
            raise err from cleanup_interruption
        err = ProcessCleanupError("command %r was interrupted (%s); anchored owned process-group cleanup verified drained and reaped; cleanup is reported failed" % (list(argv), type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc


def run(argv, timeout=90):
    started = time.monotonic()
    try:
        p = _run_owned_process(argv, cwd=PROJECT, env=ENV, timeout=timeout)
        rc, out, err = p.returncode, p.stdout, p.stderr
    except OwnedProcessTimeout as exc:
        rc, out, err = 124, exc.stdout, "TIMEOUT after %ss" % timeout
    c = {"argv": [str(x) for x in argv], "cwd": str(PROJECT), "exitCode": rc,
         "durationMs": int((time.monotonic() - started) * 1000)}
    COMMANDS.append(c)
    return rc, out, err

def save(name, rc, out, err, extra=None):
    parsed = None
    try:
        parsed = json.loads(out)
    except Exception:
        pass
    tail = lambda s: s[-3500:]
    rec = {"exitCode": rc, "stdoutTail": tail(out), "stderrTail": tail(err), "json": parsed}
    if extra: rec.update(extra)
    RESULTS[name] = rec
    return rc, parsed

NODE_EXPORT = r"""
const mods = process.argv.slice(1);
const out = {};
for (const spec of mods) {
  try {
    const m = await import(spec);
    const vals = {};
    for (const k of Object.keys(m).sort()) {
      const v = m[k];
      if (typeof v === "function") vals[k] = {"type":"function"};
      else if (typeof v === "string" || typeof v === "number" || typeof v === "boolean" || v === null) vals[k] = {"type":typeof v,"value":v};
      else if (Array.isArray(v)) vals[k] = {"type":"array","length":v.length,"sample":v.slice(0,8).map(x => typeof x === "object" ? JSON.stringify(x).slice(0,160) : String(x))};
      else if (typeof v === "object") vals[k] = {"type":"object","keys":Object.keys(v).slice(0,64)};
    }
    out[spec.split("/").pop()] = {"loaded":true,"exports":vals};
  } catch (e) { out[spec.split("/").pop()] = {"loaded":false,"error":String(e)}; }
}
console.log(JSON.stringify(out));
"""

def node_mods(names, label=None):
    specs = [(WT / "adapters/dsh/lib" / (n if n.endswith(".js") else n + ".js")).as_uri() for n in names]
    rc, out, err = run(["node", "--input-type=module", "-e", NODE_EXPORT, "--"] + specs)
    label = label or ("node:" + ",".join(names))
    rc, parsed = save(label, rc, out, err)
    return rc, parsed

PY_IMPORT = "import importlib,json,sys; m=importlib.import_module(sys.argv[1]); print(json.dumps({'module':m.__name__,'file':getattr(m,'__file__',None),'hasAll':sorted(x for x in dir(m) if not x.startswith('_'))}))"
def py_mod(mod):
    rc, out, err = run([sys.executable, "-c", PY_IMPORT, mod])
    return save("python:" + mod, rc, out, err)

def cli(args, label, timeout=90):
    rc, out, err = run([sys.executable, "-m", "pact_harness"] + args, timeout=timeout)
    return save(label, rc, out, err)

def node_case(label, code, args=()):
    rc, out, err = run(["node", "--input-type=module", "-e", code, "--"] + list(args))
    return save(label, rc, out, err)

def main():
    checks = {}
    observed = {}
    if LANE == "L8":
        raise SystemExit("L8 is executed by the archived recorder, not this runner")
    if LANE == "L1":
        if OLD_ID.endswith("-001"):
            rc, out, err = run(["git", "-C", str(WT / "vendor/pact-plugin"), "rev-parse", "HEAD", "HEAD^{tree}"])
            save("git:vendor-pin", rc, out, err)
            entries = out.strip().splitlines()
            observed["vendorPin"] = {"gitResolved": entries[:2], "manifestSha256": hashlib.sha256((WT / "vendor/pact-plugin/pact-plugin/hooks/hooks.json").read_bytes()).hexdigest()}
            checks = {"gitPinResolved": rc == 0 and len(entries) >= 2, "manifestDigestRead": len(observed["vendorPin"]["manifestSha256"]) == 64}
        elif OLD_ID.endswith("-002"):
            rc, p = cli(["version", "--json"], "cli:version"); observed["version"] = p
            checks = {"exitZero": rc == 0, "jsonVersionIdentity": isinstance(p, dict) and isinstance(p.get("pact"), str)}
        elif OLD_ID.endswith("-003"):
            rc, p = cli(["paths", "--adapter", "dsh", "--json"], "cli:paths"); observed["paths"] = p
            digest = json.dumps(p, sort_keys=True)
            checks = {"exitZero": rc == 0, "adapterDsh": isinstance(p, dict) and p.get("adapter") == "dsh", "scratchBound": str(SCRATCH) in digest}
        elif OLD_ID.endswith("-004"):
            rc, p = cli(["capabilities", "--adapter", "dsh", "--json"], "cli:capabilities"); observed["capabilities"] = p
            checks = {"exitZero": rc == 0, "jsonReport": isinstance(p, dict)}
        elif OLD_ID.endswith("-005"):
            rc, p = cli(["version", "--json"], "cli:version"); observed["version"] = p
            checks = {"exitZero": rc == 0, "adaptersPresent": isinstance(p, dict) and bool(p.get("adapters"))}
        elif OLD_ID.endswith("-006"):
            rc, p = cli(["doctor", "--adapter", "dsh", "--json"], "cli:doctor"); observed["doctor"] = p
            checks = {"exitZero": rc == 0, "jsonDoctor": isinstance(p, dict)}
        elif OLD_ID.endswith("-007"):
            rc, p = cli(["doctor", "--adapter", "dsh", "--json"], "cli:doctor"); observed["doctor"] = p
            checks = {"exitZero": rc == 0, "jsonDoctor": isinstance(p, dict)}
        elif OLD_ID.endswith("-008"):
            rc, out, err = run([sys.executable, "-m", "pact_harness", "mode", "--help"])
            rc, parsed = save("cli:mode-help", rc, out, err)
            observed["helpHasAdapter"] = "--adapter" in out
            checks = {"exitZero": rc == 0, "modeSurface": "--adapter" in out}
        elif OLD_ID.endswith("-009"):
            rc, p = cli(["doctor", "--adapter", "dsh", "--json"], "cli:doctor"); observed["doctor"] = p
            checks = {"exitZero": rc == 0, "jsonDoctor": isinstance(p, dict)}
        elif OLD_ID.endswith("-010"):
            rc, out, err = run([sys.executable, "-m", "pact_harness", "conformance", "--help"])
            rc, parsed = save("cli:conformance-help", rc, out, err)
            checks = {"exitZero": rc == 0, "helpNonEmpty": bool(out.strip())}
        elif OLD_ID.endswith("-011"):
            rc, out, err = run([sys.executable, "-m", "pact_harness", "event", "--help"])
            rc, parsed = save("cli:event-help", rc, out, err)
            checks = {"exitZero": rc == 0, "helpNonEmpty": bool(out.strip())}
        else:
            rc, out, err = run([sys.executable, "-m", "pact_harness", "conformance", "--help"])
            rc, parsed = save("cli:conformance-help", rc, out, err)
            checks = {"exitZero": rc == 0, "helpNonEmpty": bool(out.strip())}
    elif LANE == "L2":
        mapping = {"-001": ["events"], "-002": ["events"], "-003": ["../contract/events", "events"], "-004": ["events"], "-005": ["events"]}
        suffix = "-" + OLD_ID.split("-")[-1]
        if suffix == "-003":
            rc, p = py_mod("pact_harness.contract.events"); observed["pythonContractEvents"] = p
            rc2, p2 = node_mods(["events"]); observed["nodeEvents"] = p2
            checks = {"pythonContractImported": rc == 0 and bool(p and p.get("hasAll")), "nodeEventsLoaded": rc2 == 0 and isinstance(p2, dict) and p2.get("events.js", {}).get("loaded") is True}
        else:
            rc, p = node_mods(["events"]); observed["nodeEvents"] = p
            loaded = isinstance(p, dict) and p.get("events.js", {}).get("loaded") is True
            checks = {"exitZero": rc == 0, "eventsModuleLoaded": loaded, "symbolsPresent": loaded and bool(p["events.js"]["exports"])}
        if suffix == "-005":
            exports = (observed.get("nodeEvents") or {}).get("events.js", {}).get("exports", {})
            observed["unsupportedEvents"] = exports.get("UNSUPPORTED_EVENTS")
            checks["unsupportedDeclared"] = "UNSUPPORTED_EVENTS" in exports
    elif LANE == "L5":
        if OLD_ID.endswith("-001"):
            rc, p = node_mods(["tools"]); observed["tools"] = p
            ex = (p or {}).get("tools.js", {}).get("exports", {})
            obs = ex.get("CANONICAL_TOOLS", {})
            observed["canonicalToolsExport"] = obs
            checks = {"exitZero": rc == 0, "toolsLoaded": (p or {}).get("tools.js", {}).get("loaded") is True, "canonicalToolsPresent": "CANONICAL_TOOLS" in ex}
        elif OLD_ID.endswith("-002"):
            rc, p = cli(["doctor", "--adapter", "dsh", "--json"], "cli:doctor"); observed["doctor"] = p
            checks = {"exitZero": rc == 0, "jsonDoctor": isinstance(p, dict)}
        elif OLD_ID.endswith("-003"):
            code = "const spec=process.argv[1]; const t=await import(spec); const names=['bash','Bash','apply_patch','str_replace_editor','ralph','workflow','pwsh','ask_user_question','run_code']; console.log(JSON.stringify(Object.fromEntries(names.map(n=>[n,t.canonicalize(n)]))));"
            rc, p = node_case("tools:canonicalize", code, [(WT / "adapters/dsh/lib/tools.js").as_uri()]); observed["canonicalization"] = p
            checks = {"exitZero": rc == 0, "mappedResult": isinstance(p, dict), "bashCanonical": isinstance(p, dict) and p.get("bash") == "Bash"}
        elif OLD_ID.endswith("-004"):
            rc, p = node_mods(["decisions"]); observed["decisions"] = p
            ex = (p or {}).get("decisions.js", {}).get("exports", {})
            observed["gateModes"] = ex.get("GATE_MODES", {})
            checks = {"exitZero": rc == 0, "decisionsLoaded": (p or {}).get("decisions.js", {}).get("loaded") is True, "gateModesPresent": "GATE_MODES" in ex}
        elif OLD_ID.endswith("-005"):
            code = "const t=await import(process.argv[1]); const a=t.TOOL_ALIASES||{}; console.log(JSON.stringify({aliasCount:Object.keys(a).length,aliasKeys:Object.keys(a).sort(),canonicalNamesCount:Array.isArray(t.CANONICAL_TOOL_NAMES)?t.CANONICAL_TOOL_NAMES.length:null}));"
            rc, p = node_case("tools:aliases", code, [(WT / "adapters/dsh/lib/tools.js").as_uri()]); observed["aliases"] = p
            checks = {"exitZero": rc == 0, "aliasTableRead": isinstance(p, dict) and isinstance(p.get("aliasCount"), int)}
        elif OLD_ID.endswith("-006"):
            code = "import json,sys; from pathlib import Path; p=Path(sys.argv[1]); d=json.loads(p.read_text()); t=d['snapshot']['tools']; print(json.dumps({'sha256':__import__('hashlib').sha256(p.read_bytes()).hexdigest(),'snapshotSource':d['snapshot'].get('source'),'toolCount':len(t),'uniqueToolCount':len(set(t)),'first':t[0],'last':t[-1]}))"
            rc, out, err = run([sys.executable, "-c", code, str(WT / "adapters/dsh/lib/tool-catalog.json")]); rc, p = save("catalog:snapshot", rc, out, err); observed["catalog"] = p
            checks = {"exitZero": rc == 0, "parsedCatalog": isinstance(p, dict) and p.get("toolCount", 0) > 0}
        elif OLD_ID.endswith("-007"):
            rc, p = node_mods(["events"]); observed["events"] = p
            checks = {"exitZero": rc == 0, "eventsLoaded": (p or {}).get("events.js", {}).get("loaded") is True, "toolEventPresent": "toolEvent" in (p or {}).get("events.js", {}).get("exports", {})}
        else:
            code = "const t=await import(process.argv[1]); const d=await import(process.argv[2]); console.log(JSON.stringify({sampleCanonical:{bash:t.canonicalize('bash'),edit:t.canonicalize('edit'),unknown:t.canonicalize('unknown_native_probe')},gateModes:Object.keys(d.GATE_MODES||{}).sort(),matrixGates:d.MATRIX_GATE_IDS}));"
            rc, p = node_case("tools:decisions-surface", code, [(WT / "adapters/dsh/lib/tools.js").as_uri(), (WT / "adapters/dsh/lib/decisions.js").as_uri()]); observed["surface"] = p
            checks = {"exitZero": rc == 0, "surfaceReturned": isinstance(p, dict) and "sampleCanonical" in p}
    elif LANE == "L6":
        suffix = "-" + OLD_ID.split("-")[-1]
        if suffix == "-001":
            rc, p = py_mod("pact_harness.capabilities"); observed["capabilities"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
        elif suffix == "-002":
            rc, p = py_mod("pact_harness.engine"); observed["engine"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
        elif suffix == "-003":
            rc, p = py_mod("pact_harness.contract.directives"); observed["directives"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
        elif suffix == "-004":
            rc, p = node_mods(["team"]); observed["team"] = p
            checks = {"exitZero": rc == 0, "loaded": (p or {}).get("team.js", {}).get("loaded") is True, "membershipExports": all(k in (p or {}).get("team.js", {}).get("exports", {}) for k in ("ensureTeam", "recordMember", "readTeam"))}
        elif suffix == "-005":
            rc, p = node_mods(["tasks"]); observed["tasks"] = p
            checks = {"exitZero": rc == 0, "loaded": (p or {}).get("tasks.js", {}).get("loaded") is True, "taskExports": all(k in (p or {}).get("tasks.js", {}).get("exports", {}) for k in ("readTaskFile", "writeTaskFile", "canonicalTask"))}
        elif suffix == "-006":
            rc, p = node_mods(["worker"]); observed["worker"] = p
            checks = {"exitZero": rc == 0, "loaded": (p or {}).get("worker.js", {}).get("loaded") is True, "workerExports": all(k in (p or {}).get("worker.js", {}).get("exports", {}) for k in ("HarnessWorker", "requestOverSocket", "socketPathFor"))}
        else:
            rc, p = node_mods(["reconcile"]); observed["reconcile"] = p
            checks = {"exitZero": rc == 0, "loaded": (p or {}).get("reconcile.js", {}).get("loaded") is True, "reconcileExports": all(k in (p or {}).get("reconcile.js", {}).get("exports", {}) for k in ("journalState", "reconcileSessions", "sessionsRootFor"))}
    elif LANE == "L7":
        suffix = "-" + OLD_ID.split("-")[-1]
        if suffix == "-001":
            rc, p = cli(["version", "--json"], "cli:version"); observed["version"] = p
            checks = {"exitZero": rc == 0, "versionObject": isinstance(p, dict)}
        elif suffix == "-002":
            rc, p = cli(["paths", "--adapter", "dsh", "--json"], "cli:paths"); observed["paths"] = p
            checks = {"exitZero": rc == 0, "scratchBound": isinstance(p, dict) and str(SCRATCH) in json.dumps(p, sort_keys=True)}
        elif suffix == "-003":
            rc, p = py_mod("pact_harness.state_contract"); observed["stateContract"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
        elif suffix == "-004":
            rc, p = node_mods(["lifecycle"]); observed["lifecycle"] = p
            checks = {"exitZero": rc == 0, "loaded": (p or {}).get("lifecycle.js", {}).get("loaded") is True, "memoryExports": all(k in (p or {}).get("lifecycle.js", {}).get("exports", {}) for k in ("appendAgentMemory", "memoryDirectory", "provisionAgentMemory"))}
        elif suffix == "-005":
            rc, p = node_mods(["tasks"]); observed["tasks"] = p
            checks = {"exitZero": rc == 0, "loaded": (p or {}).get("tasks.js", {}).get("loaded") is True, "taskFileExports": all(k in (p or {}).get("tasks.js", {}).get("exports", {}) for k in ("readTaskFile", "writeTaskFile", "removeTaskFile"))}
        elif suffix == "-006":
            rc, p = py_mod("pact_harness.journal"); observed["journal"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
        else:
            rc, p = py_mod("pact_harness.playbook.compile"); observed["playbookCompile"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
    elif LANE == "L9":
        idx = int(OLD_ID.split("-")[-1])
        helps = {1: ["playbook", "--help"], 2: ["playbook", "build", "--help"], 3: ["capabilities", "--adapter", "dsh", "--json"], 4: ["hook", "--help"], 5: ["conformance", "--help"], 6: ["event", "--help"], 7: ["upstream", "--help"], 8: ["memory", "--help"], 9: ["dev", "--help"], 10: ["install", "--help"], 11: ["migrate-memory", "--help"], 12: ["migrate-state", "--help"]}
        if idx in helps:
            rc, p = cli(helps[idx], "cli:" + " ".join(helps[idx])); observed["commandResult"] = p if p is not None else RESULTS.get("cli:" + " ".join(helps[idx]), {}).get("stdoutTail", "")[:240]
            checks = {"exitZero": rc == 0, "surfaceText": bool(observed["commandResult"])}
        elif idx == 13:
            rc, p = cli(["playbook", "build", "--platform", "dsh", "--plugin-root", str(WT / "vendor/pact-plugin/pact-plugin"), "--out", str(SCRATCH / "playbook-dsh"), "--json"], "cli:playbook-build-dsh", timeout=120)
            observed["compiled"] = p
            checks = {"exitZero": rc == 0, "compiledCounts": isinstance(p, dict) and isinstance(p.get("counts"), dict)}
        else:
            rc, p = cli(["playbook", "build", "--platform", "claude-code", "--plugin-root", str(WT / "vendor/pact-plugin/pact-plugin"), "--out", str(SCRATCH / "playbook-cc"), "--json"], "cli:playbook-build-claude-code", timeout=120)
            observed["compiled"] = p
            checks = {"exitZero": rc == 0, "compiledCounts": isinstance(p, dict) and isinstance(p.get("counts"), dict)}
    elif LANE == "L10":
        suffix = "-" + OLD_ID.split("-")[-1]
        mods = {"-001": ["lifecycle"], "-002": ["tasks"], "-003": ["lifecycle"], "-004": ["handoff"], "-005": ["events"], "-006": ["lifecycle"], "-007": ["worker"], "-008": ["reconcile"], "-009": ["decisions"], "-010": ["../contract/directives"]}
        if suffix in ("-008", "-010"):
            rc, p = py_mod("pact_harness.contract.directives" if suffix == "-010" else "pact_harness.runtime.decode"); observed["pythonModule"] = p
            checks = {"exitZero": rc == 0, "imported": bool(p and p.get("hasAll"))}
        else:
            rc, p = node_mods(mods.get(suffix, ["lifecycle"])); observed["nodeModules"] = p
            first = next(iter((p or {}).values()), {})
            checks = {"exitZero": rc == 0, "loaded": isinstance(first, dict) and first.get("loaded") is True, "symbolsPresent": bool(isinstance(first, dict) and first.get("exports"))}
            if suffix == "-005":
                code = "const e=await import(process.argv[1]); const raw='abc\\u0000\\n\\u001b[31mxyz'; console.log(JSON.stringify({sanitized:e.sanitizeId(raw),sanitizedType:typeof e.sanitizeId(raw),eventIdType:typeof e.eventId}));"
                rc2, p2 = node_case("events:sanitize", code, [(WT / "adapters/dsh/lib/events.js").as_uri()]); observed["sanitize"] = p2
                checks["sanitizeReturned"] = rc2 == 0 and isinstance(p2, dict) and isinstance(p2.get("sanitized"), str)
        if suffix == "-006":
            ex = ((observed.get("nodeModules") or {}).get("lifecycle.js") or {}).get("exports", {})
            observed["memoryConstants"] = {"MAX_MEMORY_ENTRY_BYTES": ex.get("MAX_MEMORY_ENTRY_BYTES"), "AGENT_MEMORY_PREAMBLE": ex.get("AGENT_MEMORY_PREAMBLE")}
    else:
        raise SystemExit("unknown lane " + LANE)
    passed = bool(checks) and all(checks.values())
    all_cmd_zero = bool(COMMANDS) and all(c["exitCode"] == 0 for c in COMMANDS)
    env_now = {"cwd": os.getcwd(), "envKeys": ENV_KEYS}
    print(json.dumps({"lane": LANE, "probeId": OLD_ID, "checks": checks, "passed": passed,
                      "commands": COMMANDS, "results": RESULTS, "observed": observed,
                      "environment": env_now, "allCommandsExitZero": all_cmd_zero}, sort_keys=True))
    return 0 if passed else 1

_RUNNER_REPORTING_STAGING = False
_RUNNER_ORDINARY_COMMIT = False
_RUNNER_REPORTING_TEXT = None
_RUNNER_REPORTING_ERROR = None
_RUNNER_DELIVERY_UNRECOVERABLE = False
_RUNNER_FAILSAFE_CLEANUP_JSON = '{"ownedGroupVerified": false, "processCleanupFailed": true, "runnerError": "runner reporting failed; cleanup failure could not be serialized"}\n'

class _RunnerDeliveryObserver:
    """Account for bytes handed to the active text stdout during one emission.

    This wraps only Python-level stdout writes at the embedded reporting seam.
    A zero-length write leaves the stream untouched and may be retried.  Any
    positive/short/None/malformed count, or a write/flush exception raised by
    the underlying stream, is ambiguous or irreversible: no retry or cleanup
    document may be appended after it.  Direct fd/other-stream writes are not
    observable here and are handled conservatively by the result checks.
    """
    def __init__(self, stream, expected_length):
        self._stream = stream
        self._expected_length = expected_length
        self.forwarded = 0
        self.write_calls = 0
        self.flush_calls = 0
        self.ambiguous = False
        self.full_flushed = False

    def write(self, text):
        self.write_calls += 1
        try:
            written = self._stream.write(text)
        except BaseException:
            self.ambiguous = True
            raise
        if type(written) is not int or written < 0 or written > len(text):
            self.ambiguous = True
            return written
        self.forwarded += written
        if 0 < written < len(text):
            self.ambiguous = True
        return written

    def flush(self):
        self.flush_calls += 1
        try:
            result = self._stream.flush()
        except BaseException:
            self.ambiguous = True
            raise
        # Text stream flush conventionally returns None.  Any non-None
        # return is treated as an unconfirmed flush, never as success.
        if result is not None:
            self.ambiguous = True
        if not self.ambiguous and self.forwarded == self._expected_length:
            self.full_flushed = True
        return result

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def confirmed(self):
        return (not self.ambiguous and self.write_calls > 0
                and self.forwarded == self._expected_length and self.full_flushed)

    def touched(self):
        return self.forwarded > 0 or self.ambiguous

def _serialize_runner_payload(payload, *, attempts):
    """Serialize to text only; no bytes are committed to stdout here.

    Ordinary candidates use one attempt so a raw injected exception is a
    reporting failure (cleanup class), never silently retried into ordinary
    output.  Cleanup-failure candidates may retry transient formatter faults
    while retaining their already-decided cleanup classification.
    """
    last = None
    for _attempt in range(max(1, attempts)):
        try:
            text = json.dumps(payload)
            if not isinstance(text, str):
                raise TypeError("json.dumps returned non-text payload")
            return text + "\n", None
        except BaseException as exc:
            last = exc
            if attempts <= 1:
                break
    return None, last

def _write_runner_text(text):
    # The final ordinary commit is still checked immediately before writing.
    # A handled SIGTERM delivered/pending during the commit seam prevents that
    # ordinary write and lets the caller emit the single cleanup document.
    if _RUNNER_ORDINARY_COMMIT and _runner_termination_observed():
        return False
    written = sys.stdout.write(text)
    sys.stdout.flush()
    # None/boolean/short/overlong counts do not confirm a complete write.
    return type(written) is int and written == len(text)

def _emit_runner_payload(payload):
    """Serialize/write behind one function; authority mode stages in memory."""
    global _RUNNER_REPORTING_TEXT, _RUNNER_REPORTING_ERROR
    cleanup = isinstance(payload, dict) and payload.get("processCleanupFailed") is True
    text, error = _serialize_runner_payload(payload, attempts=8 if cleanup else 1)
    if error is not None:
        _RUNNER_REPORTING_ERROR = error
        return False
    if _RUNNER_REPORTING_STAGING:
        _RUNNER_REPORTING_TEXT = text
        _RUNNER_REPORTING_ERROR = None
        return True
    for _attempt in range(8 if cleanup else 1):
        try:
            return _write_runner_text(text)
        except BaseException as exc:
            _RUNNER_REPORTING_ERROR = exc
    return False

def _runner_termination_observed():
    if _OWNED_TERMINATION_DEFERRED or _OWNED_TERMINATION_PENDING > 0:
        return True
    try:
        return signal.SIGTERM in signal.sigpending()
    except (AttributeError, OSError, ValueError):
        return False

def _runner_stage_payload(payload):
    """Call the report seam under the authority's no-commit staging barrier."""
    global _RUNNER_REPORTING_STAGING, _RUNNER_REPORTING_TEXT, _RUNNER_REPORTING_ERROR
    _RUNNER_REPORTING_TEXT = None
    _RUNNER_REPORTING_ERROR = None
    _RUNNER_REPORTING_STAGING = True
    try:
        try:
            ok = _emit_runner_payload(payload)
        except BaseException as exc:
            return None, exc
        if ok is True and isinstance(_RUNNER_REPORTING_TEXT, str):
            return _RUNNER_REPORTING_TEXT, None
        return None, _RUNNER_REPORTING_ERROR or RuntimeError("runner payload was not staged")
    finally:
        _RUNNER_REPORTING_STAGING = False

def _emit_cleanup_runner_payload(payload):
    """Commit at most one cleanup-failure document; never append after bytes.

    Returns True only after a successfully flushed complete forward.  Rejected
    or raised attempts with zero observed bytes may retry up to the finite
    bound.  Partial/short/None/ambiguous deliveries and false-success results
    return explicit False without a second write; the authority maps that to
    reserved exit 86.  The checked direct failsafe is used only while stdout
    is still known untouched after exhausting the bounded writer seam.
    """
    global _RUNNER_REPORTING_STAGING, _RUNNER_REPORTING_TEXT, _RUNNER_REPORTING_ERROR
    global _RUNNER_DELIVERY_UNRECOVERABLE
    if _RUNNER_DELIVERY_UNRECOVERABLE:
        return False
    _RUNNER_REPORTING_TEXT = None
    _RUNNER_REPORTING_ERROR = None
    _RUNNER_REPORTING_STAGING = True
    try:
        try:
            ok = _emit_runner_payload(payload)
        except BaseException as exc:
            ok = False
            _RUNNER_REPORTING_ERROR = exc
        text = _RUNNER_REPORTING_TEXT if ok is True else None
    finally:
        _RUNNER_REPORTING_STAGING = False
    if not isinstance(text, str):
        # A formatter that always raises must not turn an already-decided
        # cleanup failure into silence or into ordinary output.  This literal
        # is valid one-line JSON and conservatively reports unproven ownership.
        text = _RUNNER_FAILSAFE_CLEANUP_JSON
    previous_stdout = sys.stdout
    observer = _RunnerDeliveryObserver(previous_stdout, len(text))
    sys.stdout = observer
    try:
        for _attempt in range(8):
            try:
                delivered = _write_runner_text(text)
            except BaseException as exc:
                delivered = False
                _RUNNER_REPORTING_ERROR = exc
            if delivered is True and observer.confirmed():
                return True
            if observer.touched():
                _RUNNER_DELIVERY_UNRECOVERABLE = True
                if _RUNNER_REPORTING_ERROR is None:
                    _RUNNER_REPORTING_ERROR = RuntimeError("cleanup document delivery was partial or ambiguous; no further output may be appended")
                return False
            if delivered is True:
                # A successful seam result with no forwarded bytes is not a
                # confirmed delivery and is never retried as if rejected.
                # stdout is nevertheless known untouched, so leave the seam
                # and let the checked direct failsafe below decide delivery.
                _RUNNER_REPORTING_ERROR = RuntimeError("runner writer seam reported success without forwarding the complete staged cleanup document")
                break
        # All bounded attempts were rejected/raised (or falsely claimed
        # success) while stdout remained known untouched.
    finally:
        sys.stdout = previous_stdout
    parent_observer = previous_stdout
    fallback_text = _RUNNER_FAILSAFE_CLEANUP_JSON
    fallback_observer = _RunnerDeliveryObserver(parent_observer, len(fallback_text))
    sys.stdout = fallback_observer
    try:
        try:
            written = sys.stdout.write(fallback_text)
            sys.stdout.flush()
            if type(written) is int and written == len(fallback_text) and fallback_observer.confirmed():
                return True
            if fallback_observer.touched():
                _RUNNER_DELIVERY_UNRECOVERABLE = True
            return False
        except BaseException as exc:
            _RUNNER_REPORTING_ERROR = exc
            if fallback_observer.touched():
                _RUNNER_DELIVERY_UNRECOVERABLE = True
            return False
    finally:
        sys.stdout = parent_observer

def _block_runner_sigterm():
    # Critical reporting/classification guard: keep SIGTERM kernel-pending so
    # the record-only handler cannot alter state between the final check and a
    # single staged commit.  Platforms without pthread_sigmask fall back to the
    # record-only handler's non-raising behavior (documented narrower limit).
    try:
        return signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    except (AttributeError, OSError, ValueError):
        return None

def _restore_runner_sigterm(previous):
    if previous is not None:
        try:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)
        except (AttributeError, OSError, ValueError):
            pass

def _runner_safe_reporting_proof():
    try:
        return _owned_reporting_proof() is True
    except BaseException:
        return False

def _report_cleanup_failure(err, traceback_text):
    previous_mask = _block_runner_sigterm()
    try:
        payload = {"runnerError": str(err), "processCleanupFailed": True,
                   "ownedGroupVerified": getattr(err, "owned_group_verified", False) is True and _runner_safe_reporting_proof(),
                   "traceback": traceback_text[-2400:], "commands": COMMANDS, "results": RESULTS}
        _emit_cleanup_runner_payload(payload)
    finally:
        _restore_runner_sigterm(previous_mask)
    return 86

def _main_exit_code():
# Normal probe outcomes stay exit 0; the JSON envelope carries pass/fail and
# measured divergences.  A cleanup failure is different: report it with a
# dedicated nonzero code so the producer preserves scratch.  SIGTERM is
# record-only.  This authority stages Python-level main stdout in memory and
# classifies before committing either ordinary success or ordinary error;
# pending/deferred handled termination or lost ownership proof discards the
# ordinary candidate and emits exactly one cleanup-failure document (exit 86).
    global _RUNNER_ORDINARY_COMMIT, _RUNNER_DELIVERY_UNRECOVERABLE
    _RUNNER_DELIVERY_UNRECOVERABLE = False
    import contextlib
    import io
    import traceback
    staged_main = io.StringIO()
    caught = None
    caught_tb = ""
    ordinary_exc = None
    ordinary_tb = ""
    try:
        with contextlib.redirect_stdout(staged_main):
            main()
    except ProcessCleanupError as exc:
        caught, caught_tb = exc, traceback.format_exc()
    except _OwnedTermination as exc:
        err = ProcessCleanupError("runner was interrupted by deferred SIGTERM (%s); cleanup is reported failed" % type(exc).__name__)
        err.owned_group_verified = _runner_safe_reporting_proof()
        err.__cause__ = exc
        caught, caught_tb = err, traceback.format_exc()
    except RuntimeError as exc:
        err = ProcessCleanupError("runner reporting was interrupted by raw %s before ordinary output was committed; cleanup failure is reported: %s" % (type(exc).__name__, exc))
        err.owned_group_verified = _runner_safe_reporting_proof()
        err.__cause__ = exc
        caught, caught_tb = err, traceback.format_exc()
    except Exception as exc:
        ordinary_exc, ordinary_tb = exc, traceback.format_exc()
    except BaseException as exc:
        err = ProcessCleanupError("runner was interrupted by unexpected %s before ordinary output was committed; cleanup failure is reported" % type(exc).__name__)
        err.owned_group_verified = _runner_safe_reporting_proof()
        err.__cause__ = exc
        caught, caught_tb = err, traceback.format_exc()
    if caught is not None:
        return _report_cleanup_failure(caught, caught_tb)
    classification_stage = "classifying ordinary output"
    previous_mask = None
    try:
        candidate_text = staged_main.getvalue()
        if ordinary_exc is not None:
            classification_stage = "formatting an ordinary error"
            candidate_payload = {"runnerError": str(ordinary_exc), "traceback": ordinary_tb[-2400:],
                                 "commands": COMMANDS, "results": RESULTS}
            candidate_text, staging_error = _runner_stage_payload(candidate_payload)
            if staging_error is not None:
                err = ProcessCleanupError("runner reporting failed while formatting an ordinary error (%s: %s); cleanup failure is reported" % (type(staging_error).__name__, staging_error))
                err.owned_group_verified = _runner_safe_reporting_proof()
                err.__cause__ = staging_error
                return _report_cleanup_failure(err, ordinary_tb)
        classification_stage = "checking handled termination and ownership proof"
        proof_available = _owned_reporting_proof() is True
        previous_mask = _block_runner_sigterm()
        termination_observed = _runner_termination_observed() is True
        if termination_observed or not proof_available:
            reason = "handled SIGTERM was observed before ordinary output committed" if termination_observed else "owned-group ownership proof is unavailable"
            err = ProcessCleanupError("runner %s; ordinary %s was discarded and cleanup failure is reported" % (reason, "error" if ordinary_exc is not None else "success"))
            err.owned_group_verified = proof_available
            return _report_cleanup_failure(err, ordinary_tb)
        classification_stage = "committing ordinary output"
        _RUNNER_ORDINARY_COMMIT = True
        previous_stdout = sys.stdout
        delivery_observer = _RunnerDeliveryObserver(previous_stdout, len(candidate_text))
        sys.stdout = delivery_observer
        delivery_error = None
        confirmed_delivery = False
        last_write_error = None
        try:
            try:
                for _attempt in range(8):
                    try:
                        committed = _write_runner_text(candidate_text)
                        attempt_error = None
                    except BaseException as exc:
                        committed = None
                        attempt_error = exc
                        last_write_error = exc
                    if committed is True and delivery_observer.confirmed():
                        confirmed_delivery = True
                        break
                    if delivery_observer.touched():
                        _RUNNER_DELIVERY_UNRECOVERABLE = True
                        if attempt_error is not None:
                            delivery_error = ProcessCleanupError(
                                "runner reporting failed while committing ordinary output (%s: %s); output bytes were already forwarded or delivery became ambiguous, the ordinary result is rejected, and no cleanup document may be appended: cleanup failure is reported"
                                % (type(attempt_error).__name__, attempt_error))
                            delivery_error.__cause__ = attempt_error
                        else:
                            delivery_error = ProcessCleanupError(
                                "runner reporting failed while committing ordinary output: only %d of %d characters were observed as forwarded and delivery was not confirmed; the ordinary result is rejected and no cleanup document may be appended: cleanup failure is reported"
                                % (delivery_observer.forwarded, len(candidate_text)))
                        break
                    # Observed zero forwarded bytes, no ambiguity: stdout is
                    # still untouched at this seam, so bounded retry is safe.
                    if _runner_termination_observed() is True:
                        delivery_error = ProcessCleanupError("runner handled SIGTERM was observed during the ordinary output commit seam; ordinary output was withheld and cleanup failure is reported")
                        break
                    if committed is True:
                        delivery_error = ProcessCleanupError("runner reporting failed while committing ordinary output: the writer seam reported success without a confirmed complete forwarded and flushed staged document; cleanup failure is reported")
                        break
                if not confirmed_delivery and delivery_error is None:
                    if last_write_error is not None:
                        delivery_error = ProcessCleanupError("runner reporting failed while committing ordinary output (%s: %s); cleanup failure is reported" % (type(last_write_error).__name__, last_write_error))
                        delivery_error.__cause__ = last_write_error
                    else:
                        delivery_error = ProcessCleanupError("runner reporting failed while committing ordinary output: the staged write did not complete; cleanup failure is reported")
            except BaseException as exc:
                delivery_error = ProcessCleanupError("runner reporting failed while committing ordinary output (unexpected %s: %s); cleanup failure is reported" % (type(exc).__name__, exc))
                delivery_error.__cause__ = exc
            if delivery_error is not None:
                delivery_error.owned_group_verified = _runner_safe_reporting_proof()
        finally:
            sys.stdout = previous_stdout
            _RUNNER_ORDINARY_COMMIT = False
        if delivery_error is not None:
            return _report_cleanup_failure(delivery_error, ordinary_tb)
        return 0
    except ProcessCleanupError as exc:
        return _report_cleanup_failure(exc, traceback.format_exc())
    except BaseException as exc:
        err = ProcessCleanupError("runner reporting failed while %s (%s: %s); cleanup failure is reported" % (classification_stage, type(exc).__name__, exc))
        err.owned_group_verified = _runner_safe_reporting_proof()
        err.__cause__ = exc
        return _report_cleanup_failure(err, traceback.format_exc())
    finally:
        _restore_runner_sigterm(previous_mask)

if __name__ == "__main__":
    # SIGTERM is record-only: a pending interruption is observed explicitly at
    # safe lifecycle checkpoints (never asynchronously during cleanup/reporting).
    signal.signal(signal.SIGTERM, _on_owned_termination)
    sys.exit(_main_exit_code())
'''
RUNNER_BYTES = PROBE_RUNNER.encode("utf-8")
RUNNER_SHA256 = hashlib.sha256(RUNNER_BYTES).hexdigest()
# Kept in sync with the embedded _main_exit_code cleanup-failure return value.
RUNNER_CLEANUP_FAILURE_EXIT = 86
OWNED_PROCESS_GROUP_SCOPE = ("fresh session/process group anchored by its unreaped leader (pid==pgid plus C-locale ps start token); numeric PGID signalling only after positive fresh anchor revalidation and only while that leader stays unreaped, with the exited zombie retained until cleanup is verified; descendants that call setsid/start_new_session leave the group unobserved, and unavailable/mismatched verification fails closed")

class OwnedProcessTimeout(RuntimeError):
    """An owned producer command exceeded its bound; its anchored group was verified gone before final reap."""

    def __init__(self, argv, timeout, stdout, stderr):
        super().__init__("command %r timed out after %ss" % (list(argv), timeout))
        self.argv, self.timeout, self.stdout, self.stderr = list(argv), timeout, stdout, stderr


class ProcessCleanupError(RuntimeError):
    """An owned process group could not be confirmed gone; scratch MUST NOT be removed."""

    def __init__(self, *args):
        super().__init__(*args)
        self.owned_group_verified = False


class _OwnedTermination(BaseException):
    pass


_OWNED_TERMINATION_PENDING = 0
_OWNED_TERMINATION_DEFERRED = False
# Reporting attribution shared with the embedded runner: a started owned
# child remains active until anchored cleanup positively proved drain and reap;
# an unverified outcome is sticky for the rest of this process.
_OWNED_CHILDREN_ACTIVE = 0
_OWNED_CHILD_UNVERIFIED = False


def _owned_mark_child_started():
    global _OWNED_CHILDREN_ACTIVE
    _OWNED_CHILDREN_ACTIVE += 1


def _owned_mark_child_reaped():
    """Record one positively verified drain+reap of a child this process started."""
    global _OWNED_CHILDREN_ACTIVE
    if _OWNED_CHILDREN_ACTIVE > 0:
        _OWNED_CHILDREN_ACTIVE -= 1


def _owned_mark_child_unverified():
    global _OWNED_CHILD_UNVERIFIED
    _OWNED_CHILD_UNVERIFIED = True


def _owned_reporting_proof():
    """True only when no owned child is unresolved and none ever lost proof."""
    return _OWNED_CHILDREN_ACTIVE == 0 and not _OWNED_CHILD_UNVERIFIED


def _on_owned_termination(signum, frame):
    global _OWNED_TERMINATION_PENDING
    _OWNED_TERMINATION_PENDING += 1


def _checkpoint_owned_termination():
    global _OWNED_TERMINATION_PENDING, _OWNED_TERMINATION_DEFERRED
    if _OWNED_TERMINATION_PENDING > 0 and not _OWNED_TERMINATION_DEFERRED:
        _OWNED_TERMINATION_PENDING = 0
        _OWNED_TERMINATION_DEFERRED = True
        raise _OwnedTermination()


def _read_process_snapshot():
    """Return (rows, error) from C-locale ps; any uncertainty is fail-closed."""
    ps = shutil.which("ps") or "/bin/ps"
    child_env = dict(os.environ)
    child_env["LC_ALL"] = "C"
    child_env["LANG"] = "C"
    try:
        cp = subprocess.run([ps, "-axo", "pid=,ppid=,pgid=,stat=,lstart="],
                            capture_output=True, timeout=5.0, env=child_env)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "process snapshot unavailable: %s" % (exc,)
    # Decode explicitly and strictly inside the fail-closed boundary: malformed
    # bytes in ps output are uncertainty, never an escaping UnicodeDecodeError.
    try:
        raw_stdout = cp.stdout if isinstance(cp.stdout, (bytes, bytearray)) else (cp.stdout or "").encode("utf-8")
        raw_stderr = cp.stderr if isinstance(cp.stderr, (bytes, bytearray)) else (cp.stderr or "").encode("utf-8")
        stdout = bytes(raw_stdout).decode("utf-8", errors="strict")
        stderr = bytes(raw_stderr).decode("utf-8", errors="strict")
    except UnicodeError as exc:
        return None, "process snapshot output was not valid UTF-8: %s" % (exc,)
    if cp.returncode != 0:
        return None, "process snapshot exited %s: %s" % (cp.returncode, (stderr or "").strip()[:200])
    rows = []
    seen = set()
    for line in (stdout or "").splitlines():
        if not line.strip():
            continue
        parts = line.strip().split(None, 4)
        if len(parts) != 5:
            return None, "malformed process snapshot row"
        pid_s, ppid_s, pgid_s, state, start = parts
        try:
            pid, ppid, pgid = int(pid_s), int(ppid_s), int(pgid_s)
        except ValueError:
            return None, "non-numeric pid/ppid/pgid in process snapshot"
        start = " ".join(start.split())
        # Linux kernel threads legitimately report PGID 0 and therefore cannot
        # belong to any owned positive process group.  Keep every row's identity
        # strict, but do not reject the whole snapshot for those unrelated
        # rows; anchor capture still requires a positive pid==pgid leader and
        # signalling still requires a fresh positive matching anchor.
        if pid <= 0 or ppid < 0 or pgid < 0 or not state or not start:
            return None, "incomplete process identity in snapshot"
        if pid in seen:
            return None, "duplicate pid %d in process snapshot" % pid
        seen.add(pid)
        rows.append({"pid": pid, "ppid": ppid, "pgid": pgid, "state": state, "start": start})
    if not rows:
        return None, "empty process snapshot"
    return rows, None


def _capture_leader_anchor(p):
    """Capture pid==pgid==leader plus its start token while Popen is unreaped."""
    if p.returncode is not None:
        raise ProcessCleanupError("owned leader was already reaped before its identity was anchored")
    rows, error = _read_process_snapshot()
    if error is not None:
        raise ProcessCleanupError("cannot verify owned leader identity before reaping: %s" % error)
    matches = [row for row in rows if row["pid"] == p.pid]
    if len(matches) != 1:
        raise ProcessCleanupError("owned unreaped leader pid %d is absent or ambiguous in process snapshot" % p.pid)
    leader = matches[0]
    if leader["pgid"] != p.pid or not leader["start"]:
        raise ProcessCleanupError("pid %d is not verified as the fresh session/process-group leader (pgid=%d, start=%r)" % (p.pid, leader["pgid"], leader["start"]))
    return {"pid": p.pid, "pgid": p.pid, "start": leader["start"]}


def _owned_group_snapshot(p, anchor):
    """Freshly verify an anchor while its leader is still unreaped; no numeric signal here."""
    if not isinstance(anchor, dict) or anchor.get("pid") != p.pid or anchor.get("pgid") != p.pid or not anchor.get("start"):
        raise ProcessCleanupError("refusing owned-group operation without a positively captured matching leader anchor")
    if anchor["pgid"] <= 1 or anchor["pgid"] == os.getpgrp():
        raise ProcessCleanupError("refusing numeric signalling of supervisor/invalid group %d" % anchor["pgid"])
    if p.returncode is not None:
        raise ProcessCleanupError("owned leader pid %d was reaped; its numeric group identity is revoked and never signalled" % p.pid)
    rows, error = _read_process_snapshot()
    if error is not None:
        raise ProcessCleanupError("cannot verify anchored owned group %d: %s; no numeric signal sent" % (anchor["pgid"], error))
    leaders = [row for row in rows if row["pid"] == anchor["pid"]]
    if len(leaders) != 1:
        raise ProcessCleanupError("anchored leader pid %d is absent or ambiguous; ownership revoked, no numeric signal sent" % anchor["pid"])
    leader = leaders[0]
    if leader["pgid"] != anchor["pgid"] or leader["start"] != anchor["start"]:
        raise ProcessCleanupError("anchored leader identity mismatch for pid %d (pgid=%d, start=%r != %r); ownership revoked" % (anchor["pid"], leader["pgid"], leader["start"], anchor["start"]))
    live_members = [row for row in rows if row["pgid"] == anchor["pgid"] and row["pid"] != anchor["pid"] and not row["state"].startswith("Z")]
    return {"leader": leader, "leader_exited": leader["state"].startswith("Z"), "live_members": live_members}


def _signal_anchored_group(p, anchor, sig):
    """Signal a numeric PGID only immediately after positive fresh anchor verification."""
    info = _owned_group_snapshot(p, anchor)
    if info["leader_exited"] and not info["live_members"]:
        return info
    try:
        os.killpg(anchor["pgid"], sig)
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        # macOS killpg can return EPERM when the group became zombie-only
        # between the fresh snapshot and the numeric signal.  Re-read the
        # anchored state immediately: only a positive fresh proof that the
        # leader exited and no live same-group member remains is drained.
        # A live, unavailable, or mismatched fresh snapshot stays fail-closed.
        try:
            fresh = _owned_group_snapshot(p, anchor)
        except ProcessCleanupError as verify_exc:
            raise ProcessCleanupError("permission denied signalling anchored owned group %d and fresh ownership verification failed: %s; cleanup unverified" % (anchor["pgid"], verify_exc)) from exc
        if fresh["leader_exited"] and not fresh["live_members"]:
            return fresh
        raise ProcessCleanupError("permission denied signalling anchored owned group %d and fresh snapshot still shows live members; cleanup unverified" % anchor["pgid"]) from exc
    except OSError as exc:
        # Any other killpg OSError (for example EINVAL) is uncertainty about
        # signal delivery, not a harmless no-op: fail closed as a cleanup
        # failure with scratch preserved, never a raw OSError -> generic rc1.
        raise ProcessCleanupError("failed signalling anchored owned group %d with signal %s: %s; cleanup unverified" % (anchor["pgid"], sig, exc)) from exc
    return info


def _new_owned_stop_state(grace: float, hard_timeout: float):
    started = time.monotonic()
    return {"grace": grace, "hard_timeout": hard_timeout, "started": started,
            "term_deadline": started + max(0.0, grace),
            "kill_deadline": started + max(0.0, grace) + max(0.0, hard_timeout),
            "term_sent": False, "kill_sent": False, "stage": "before-term",
            "stage_interruptions": 0, "interruption": None, "interruptions": 0,
            "cleanup_interruption": None, "reap_deadline": None, "reap_interruptions": 0,
            "drained_verified": False, "reaped_verified": False}


def _ensure_owned_stop_state(p: subprocess.Popen, grace: float, hard_timeout: float):
    existing = getattr(p, "_owned_stop_state", None)
    if isinstance(existing, dict):
        return existing
    state = _new_owned_stop_state(grace, hard_timeout)
    p._owned_stop_state = state
    return state


def _stop_owned_process_impl(p: subprocess.Popen, anchor: dict | None, state: dict):
    """Shield anchored TERM -> grace -> KILL -> verification with fixed deadlines.

    Deadlines are fixed when cleanup starts, independent of whether an
    interruption prevented signal bookkeeping.  Each stage has a finite
    interruption budget; exhausting it fails closed as unverified, never as a
    later success merely because the interruption storm stopped.  The Popen
    child is never polled, waited, or reaped here.
    """
    while True:
        try:
            _checkpoint_owned_termination()
            info = _owned_group_snapshot(p, anchor)
            if info["leader_exited"] and not info["live_members"]:
                state["drained_verified"] = True
                return state.get("interruption")
            now = time.monotonic()
            # Each stage is attempted once on the uninterrupted path even if a
            # very small hard_timeout elapsed during snapshot/signal overhead;
            # the fixed deadline bounds waiting/verification after delivery.
            # The dead-before-TERM path above returns drained without signals.
            if not state["term_sent"]:
                state["stage"] = "term-delivery"
                _signal_anchored_group(p, anchor, signal.SIGTERM)
                state["term_sent"] = True
                state["stage"] = "term-grace"
                state["stage_interruptions"] = 0
                continue
            if not state["kill_sent"]:
                if now < state["term_deadline"]:
                    time.sleep(min(0.01, state["term_deadline"] - now))
                    continue
                state["stage"] = "kill-delivery"
                _signal_anchored_group(p, anchor, signal.SIGKILL)
                state["kill_sent"] = True
                state["stage"] = "kill-verification"
                state["stage_interruptions"] = 0
                continue
            if now >= state["kill_deadline"]:
                raise ProcessCleanupError("anchored owned process group %d exceeded its fixed cleanup deadline before verification; cleanup unverified" % anchor["pgid"])
            if now < state["kill_deadline"]:
                time.sleep(min(0.01, state["kill_deadline"] - now))
                continue
            raise ProcessCleanupError("anchored owned process group %d still has live members after SIGTERM (%ss) and SIGKILL (%ss); ownership was reverified but cleanup is unverified" % (anchor["pgid"], state["grace"], state["hard_timeout"]))
        except ProcessCleanupError as cleanup:
            interruption = state.get("interruption")
            if interruption is not None:
                pgid = anchor.get("pgid") if isinstance(anchor, dict) else None
                err = ProcessCleanupError("anchored owned process group %s cleanup was interrupted (%s) and then failed: %s" % (pgid, type(interruption).__name__, cleanup))
                err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
                raise err from interruption
            raise
        except BaseException as exc:
            if state.get("interruption") is None:
                state["interruption"] = exc
            state["interruptions"] = state.get("interruptions", 0) + 1
            state["stage_interruptions"] = state.get("stage_interruptions", 0) + 1
            pgid = anchor.get("pgid") if isinstance(anchor, dict) else None
            if time.monotonic() >= state["kill_deadline"]:
                err = ProcessCleanupError("anchored owned process group %s cleanup was interrupted (%s) before death could be verified within its fixed deadline; cleanup unverified" % (pgid, type(exc).__name__))
                err.owned_group_verified = False
                raise err from state["interruption"]
            if state["stage_interruptions"] >= 8:
                err = ProcessCleanupError("anchored owned process group %s cleanup was repeatedly interrupted (%s) during %s; cleanup unverified" % (pgid, type(exc).__name__, state.get("stage")))
                err.owned_group_verified = False
                raise err from state["interruption"]
            continue


def _stop_owned_process(p: subprocess.Popen, anchor: dict | None = None, *, grace: float = 0.5, hard_timeout: float = 3.0) -> bool:
    """Terminate an anchored owned group while its leader is still unreaped.

    Returning True requires a fresh snapshot showing the exited/zombie leader
    and no live group members; only then may the caller reap.  Interruptions are
    recorded and cleanup continues against fixed absolute deadlines, but is
    still reported as ProcessCleanupError with owned_group_verified True only
    when drain was actually verified.  Exhausted interruption budgets fail
    closed with owned_group_verified False.
    """
    existing = getattr(p, "_owned_stop_state", None)
    if isinstance(existing, dict):
        state = existing
    else:
        state = _new_owned_stop_state(grace, hard_timeout)
    interruption = _stop_owned_process_impl(p, anchor, state)
    if interruption is not None:
        pgid = anchor.get("pgid") if isinstance(anchor, dict) else None
        err = ProcessCleanupError("anchored owned process group %s was verified drained after cleanup was interrupted (%s); cleanup is still reported as failed" % (pgid, type(interruption).__name__))
        err.owned_group_verified = True
        raise err from interruption
    return True


def _leader_has_exited(p) -> bool:
    """Observe leader exit without reaping it, so the zombie keeps the anchor."""
    waitid = getattr(os, "waitid", None)
    if waitid is None or not hasattr(os, "WNOWAIT"):
        raise ProcessCleanupError("os.waitid WNOWAIT is unavailable; cannot observe exit without reaping the ownership anchor")
    if p.returncode is not None:
        raise ProcessCleanupError("owned leader pid %d was reaped before anchored supervision observed exit" % p.pid)
    try:
        status = waitid(os.P_PID, p.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError as exc:
        raise ProcessCleanupError("cannot observe unreaped owned leader pid %d without reaping it" % p.pid) from exc
    return status is not None


def _output_text(sink) -> str:
    return b"".join(tuple(sink["chunks"])).decode("utf-8", errors="replace")


def _start_output_reader(stream, sink):
    def drain():
        try:
            fd = stream.fileno()
            while True:
                block = os.read(fd, 65536)
                if not block:
                    break
                sink["chunks"].append(block)
        except (OSError, ValueError) as exc:
            sink["error"] = str(exc)
    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    return thread


def _join_output_readers(threads, timeout: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            thread.join(remaining)
    return all(not thread.is_alive() for thread in threads)


def _cleanup_and_reap_owned_process(p: subprocess.Popen, anchor: dict | None, *, grace: float, hard_timeout: float):
    """Stop and reap an anchored process with persistent, bounded shielding.

    State and fixed absolute deadlines persist across helper retries.  Drained
    verification is required before Popen.wait; verified-drained/reaped paths
    carry owned_group_verified True even when interruption makes them report a
    cleanup failure.  Exhausted interruption budgets are unverified False.
    """
    state = _ensure_owned_stop_state(p, grace, hard_timeout)
    cleanup_interruption = state.get("cleanup_interruption")
    if state.get("drained_verified") and p.returncode is not None:
        # A raw exception may land after the real Popen.wait completed but
        # before this helper returned.  Retrying must not re-signal a reaped
        # identity or misreport that proven drain/reap as unverified.
        state["reaped_verified"] = True
        return p.returncode, cleanup_interruption
    while True:
        try:
            try:
                _stop_owned_process(p, anchor, grace=grace, hard_timeout=hard_timeout)
            except ProcessCleanupError as cleanup:
                if not getattr(cleanup, "owned_group_verified", False):
                    raise
                interruption = cleanup.__cause__ if cleanup.__cause__ is not None else cleanup
                state["drained_verified"] = True
                if cleanup_interruption is None:
                    cleanup_interruption = interruption
                if state.get("interruption") is None:
                    state["interruption"] = interruption
                state["cleanup_interruption"] = cleanup_interruption
            except BaseException as exc:
                if cleanup_interruption is None:
                    cleanup_interruption = exc
                if state.get("interruption") is None:
                    state["interruption"] = exc
                    state["interruptions"] = state.get("interruptions", 0) + 1
                state["cleanup_interruption"] = cleanup_interruption
                try:
                    interruption = _stop_owned_process_impl(p, anchor, state)
                except ProcessCleanupError as cleanup:
                    cause = state.get("interruption") if state.get("interruption") is not None else cleanup_interruption
                    err = ProcessCleanupError("anchored owned process-group cleanup failed after interruption: %s" % cleanup)
                    err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
                    raise err from cause
                if interruption is not None and cleanup_interruption is None:
                    cleanup_interruption = interruption
                    state["cleanup_interruption"] = cleanup_interruption
            if state.get("drained_verified"):
                state["reaped_verified"] = p.returncode is not None
            break
        except ProcessCleanupError:
            raise
        except BaseException as exc:
            if cleanup_interruption is None:
                cleanup_interruption = exc
            if state.get("interruption") is None:
                state["interruption"] = exc
            state["cleanup_interruption"] = cleanup_interruption
            state["interruptions"] = state.get("interruptions", 0) + 1
            if state.get("interruptions", 0) >= 32:
                err = ProcessCleanupError("anchored owned process-group cleanup was repeatedly interrupted (%s) before completion; cleanup unverified" % type(exc).__name__)
                err.owned_group_verified = False
                raise err from state["interruption"]
            continue
    if state.get("reap_deadline") is None:
        state["reap_deadline"] = time.monotonic() + max(0.0, hard_timeout)
    reap_deadline = state["reap_deadline"]
    while p.returncode is None:
        try:
            _checkpoint_owned_termination()
            remaining = reap_deadline - time.monotonic()
            if remaining <= 0:
                err = ProcessCleanupError("anchored group verified empty but final leader reap timed out after %ss" % hard_timeout)
                err.owned_group_verified = True
                if cleanup_interruption is not None:
                    raise err from cleanup_interruption
                raise err
            p.wait(timeout=remaining)
            state["reaped_verified"] = p.returncode is not None
        except ProcessCleanupError:
            raise
        except subprocess.TimeoutExpired as wait_exc:
            err = ProcessCleanupError("anchored group verified empty but final leader reap failed: %s" % wait_exc)
            err.owned_group_verified = True
            if cleanup_interruption is not None:
                raise err from cleanup_interruption
            raise err from wait_exc
        except BaseException as exc:
            if cleanup_interruption is None:
                cleanup_interruption = exc
            if state.get("interruption") is None:
                state["interruption"] = exc
            state["cleanup_interruption"] = cleanup_interruption
            state["reap_interruptions"] = state.get("reap_interruptions", 0) + 1
            if state["reap_interruptions"] >= 8 or time.monotonic() >= reap_deadline:
                err = ProcessCleanupError("anchored group was verified drained but final leader reap was interrupted (%s); cleanup is reported failed" % type(exc).__name__)
                err.owned_group_verified = True
                raise err from cleanup_interruption
            continue
    return p.returncode, cleanup_interruption


def _run_anchored_cleanup(p: subprocess.Popen, anchor: dict | None, *, grace: float, hard_timeout: float):
    """Retry only raw entry/escape interruptions with the same persistent state."""
    first_interruption = None
    attempts = 0
    while True:
        try:
            state = _ensure_owned_stop_state(p, grace, hard_timeout)
            if first_interruption is not None and state.get("cleanup_interruption") is None:
                if state.get("interruption") is None:
                    state["interruption"] = first_interruption
                state["cleanup_interruption"] = first_interruption
                state["entry_interruptions"] = state.get("entry_interruptions", 0) + 1
                state["interruptions"] = state.get("interruptions", 0) + 1
            return _cleanup_and_reap_owned_process(p, anchor, grace=grace, hard_timeout=hard_timeout)
        except ProcessCleanupError:
            raise
        except BaseException as exc:
            if first_interruption is None:
                first_interruption = exc
            attempts += 1
            state = getattr(p, "_owned_stop_state", None)
            if isinstance(state, dict):
                if state.get("interruption") is None:
                    state["interruption"] = first_interruption
                if state.get("cleanup_interruption") is None:
                    state["cleanup_interruption"] = first_interruption
            if attempts >= 8:
                err = ProcessCleanupError("anchored owned process-group cleanup was repeatedly interrupted (%s) at entry before the cleanup helper could proceed; cleanup unverified" % type(first_interruption).__name__)
                err.owned_group_verified = False
                raise err from first_interruption
            continue


def _join_readers_after_cleanup(readers, timeout: float, argv, cleanup_interruption, phase: str):
    """Bounded output-reader join that survives interruptions to its fixed deadline."""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        remaining = max(0.0, deadline - time.monotonic())
        try:
            finished = _join_output_readers(readers, remaining)
            return finished, cleanup_interruption
        except BaseException as exc:
            if cleanup_interruption is None:
                cleanup_interruption = exc
            if time.monotonic() >= deadline:
                err = ProcessCleanupError("command %r %s; output collection was interrupted (%s) after anchored cleanup; cleanup is reported failed" % (list(argv), phase, type(exc).__name__))
                err.owned_group_verified = True
                raise err from cleanup_interruption
            continue


def _finalize_owned_process(argv, p: subprocess.Popen, anchor: dict | None, readers, out_sink, err_sink, *,
                           grace: float, hard_timeout: float, timeout: float, timed_out: bool,
                           reader_deadline: float, cleanup_failure_exit: int):
    """Finish an owned command with truthful timeout/cleanup-failure precedence.

    Only a ProcessCleanupError already classified by this supervisor bypasses
    interruption conversion here; raw RuntimeError or any other exception is
    handled as an interruption.  Legitimate output-sink/timeout outcomes are
    marked after conversion and only after anchored cleanup was verified.
    """
    phase = ("timed out after %ss" % timeout) if timed_out else "exited"
    timeout_out = _output_text(out_sink) if timed_out else None
    timeout_err = _output_text(err_sink) if timed_out else None
    try:
        returncode, cleanup_interruption = _run_anchored_cleanup(p, anchor, grace=grace, hard_timeout=hard_timeout)
    except ProcessCleanupError as cleanup:
        if getattr(cleanup, "owned_group_verified", False) is True:
            _owned_mark_child_reaped()
        else:
            _owned_mark_child_unverified()
        if timed_out:
            err = ProcessCleanupError("command %r timed out after %ss and anchored owned process-group cleanup failed: %s" % (list(argv), timeout, cleanup))
        else:
            err = ProcessCleanupError("command %r exited but anchored owned process-group cleanup failed: %s" % (list(argv), cleanup))
        err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
        raise err from cleanup
    except BaseException as exc:
        _owned_mark_child_unverified()
        err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) before completion; cleanup unverified" % (list(argv), phase, type(exc).__name__))
        err.owned_group_verified = False
        raise err from exc
    # Anchored cleanup returned only after a fresh snapshot proved the leader
    # exited and every group member was gone, then Popen.wait reaped the leader.
    _owned_mark_child_reaped()
    sink_failure = None
    timeout_values = None
    try:
        if cleanup_interruption is not None:
            err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s); cleanup is reported failed even if its owned group was verified drained and reaped" % (list(argv), phase, type(cleanup_interruption).__name__))
            err.owned_group_verified = True
            raise err from cleanup_interruption
        if returncode == cleanup_failure_exit:
            details = _output_text(out_sink) or _output_text(err_sink)
            err = ProcessCleanupError("command %r %s and reaped child reported reserved cleanup-failure exit %s; this is a cleanup failure, never an ordinary timeout or success: %s" % (list(argv), phase, returncode, details[-2000:]))
            err.owned_group_verified = True
            raise err
        if timed_out:
            _, timeout_join_interruption = _join_readers_after_cleanup(readers, min(0.2, grace), argv, None, phase)
            if timeout_join_interruption is not None:
                err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) during timeout output collection; cleanup is reported failed" % (list(argv), phase, type(timeout_join_interruption).__name__))
                err.owned_group_verified = True
                raise err from timeout_join_interruption
            timeout_values = (timeout_out, timeout_err)
        else:
            finished, join_interruption = _join_readers_after_cleanup(readers, max(reader_deadline - time.monotonic(), 0.05), argv, None, phase)
            if join_interruption is not None:
                err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) during output collection; cleanup is reported failed" % (list(argv), phase, type(join_interruption).__name__))
                err.owned_group_verified = True
                raise err from join_interruption
            out, err = _output_text(out_sink), _output_text(err_sink)
            if out_sink["error"] or err_sink["error"]:
                sink_failure = out_sink["error"] or err_sink["error"]
            elif not finished:
                timeout_values = (out, err)
            else:
                return subprocess.CompletedProcess(argv, returncode, out, err)
    except ProcessCleanupError:
        # Only cleanup results already classified by this supervisor bypass
        # conversion.  A raw RuntimeError (or any other unexpected exception)
        # here is an interruption, never an ordinary result.
        raise
    except BaseException as exc:
        err = ProcessCleanupError("command %r %s; anchored owned process-group cleanup was interrupted (%s) during finalization; cleanup is reported failed" % (list(argv), phase, type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc
    # Legitimate output-sink and timeout outcomes are raised only after
    # classified conversion has ended, and carry an explicit proof marker so
    # the outer supervisor never confuses them with a raw injected RuntimeError.
    if sink_failure is not None:
        failure = RuntimeError("failed reading supervised command output after verified cleanup: %s" % sink_failure)
        failure._owned_after_verified_cleanup = True
        raise failure
    if timeout_values is not None:
        failure = OwnedProcessTimeout(argv, timeout, timeout_values[0], timeout_values[1])
        failure._owned_after_verified_cleanup = True
        if timed_out:
            raise failure from None
        raise failure
    raise AssertionError("owned process finalization reached no outcome")

def _run_owned_process(argv: list[str], *, cwd: Path | str, env: dict, timeout: float,
                       timeout_grace: float = 4.0, hard_timeout: float = 3.0) -> subprocess.CompletedProcess:
    """Run one command under identity-anchored, non-reaping group supervision.

    Catchable KeyboardInterrupt/BaseException during setup, wait, or cleanup
    drives anchored cleanup against fixed absolute deadlines and is reported
    as ProcessCleanupError with owned_group_verified accurate (True only when
    drain/reap was verified).  Exhausted interruption budgets fail closed with
    owned_group_verified False and preserve scratch.  Reserved child exit 86 is
    always a cleanup failure, never an ordinary timeout or success.
    Portable limits: detached setsid descendants are outside the group,
    ps/waitid failure is fail-closed, and SIGKILL/native crashes are not
    unwindable.
    """
    try:
        _checkpoint_owned_termination()
    except BaseException as exc:
        err = ProcessCleanupError("command %r termination observed before spawn (%s); no owned child was started" % (list(argv), type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc
    p = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    _owned_mark_child_started()
    out_sink = {"chunks": [], "error": None}
    err_sink = {"chunks": [], "error": None}
    readers = []
    anchor = None
    started = time.monotonic()
    deadline = started + timeout
    try:
        _checkpoint_owned_termination()
        readers = [_start_output_reader(p.stdout, out_sink), _start_output_reader(p.stderr, err_sink)]
        _checkpoint_owned_termination()
        anchor = _capture_leader_anchor(p)
    except ProcessCleanupError as exc:
        err = ProcessCleanupError("command %r ownership capture failed before supervision (no numeric group signal sent): %s" % (list(argv), exc))
        err.owned_group_verified = False
        _owned_mark_child_unverified()
        raise err from exc
    except BaseException as exc:
        recapture_deadline = time.monotonic() + max(0.0, hard_timeout)
        attempts = 0
        while anchor is None and attempts < 8:
            attempts += 1
            try:
                _checkpoint_owned_termination()
                anchor = _capture_leader_anchor(p)
            except ProcessCleanupError as capture_error:
                err = ProcessCleanupError("command %r was interrupted during setup (%s) and ownership recapture failed (%s); no numeric signal sent, cleanup unverified" % (list(argv), type(exc).__name__, capture_error))
                err.owned_group_verified = False
                raise err from exc
            except BaseException as nested:
                if attempts >= 8 or time.monotonic() >= recapture_deadline:
                    err = ProcessCleanupError("command %r was interrupted during setup (%s) and ownership recapture was repeatedly interrupted (%s); no numeric signal sent, cleanup unverified" % (list(argv), type(exc).__name__, type(nested).__name__))
                    err.owned_group_verified = False
                    _owned_mark_child_unverified()
                    raise err from exc
        if anchor is None:
            err = ProcessCleanupError("command %r was interrupted during setup (%s) and ownership could not be re-established; no numeric signal sent, cleanup unverified" % (list(argv), type(exc).__name__))
            err.owned_group_verified = False
            _owned_mark_child_unverified()
            raise err from exc
        try:
            _, setup_cleanup_interruption = _run_anchored_cleanup(p, anchor, grace=timeout_grace, hard_timeout=hard_timeout)
        except ProcessCleanupError as cleanup:
            err = ProcessCleanupError("command %r was interrupted during setup (%s) and anchored owned process-group cleanup failed: %s" % (list(argv), type(exc).__name__, cleanup))
            err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
            if err.owned_group_verified is True:
                _owned_mark_child_reaped()
            else:
                _owned_mark_child_unverified()
            raise err from cleanup
        except BaseException as nested:
            err = ProcessCleanupError("command %r was interrupted during setup (%s) and cleanup was repeatedly interrupted (%s); cleanup unverified" % (list(argv), type(exc).__name__, type(nested).__name__))
            err.owned_group_verified = False
            _owned_mark_child_unverified()
            raise err from exc
        _owned_mark_child_reaped()
        err = ProcessCleanupError("command %r was interrupted during setup (%s); anchored owned process-group cleanup verified drained and reaped; cleanup is reported failed" % (list(argv), type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc

    timed_out = False
    waiting = True
    cleanup_grace = timeout_grace
    try:
        while True:
            _checkpoint_owned_termination()
            if _leader_has_exited(p):
                waiting = False
                cleanup_grace = 0.5
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                waiting = False
                timed_out = True
                break
            time.sleep(min(0.01, remaining))
        return _finalize_owned_process(argv, p, anchor, readers, out_sink, err_sink,
                                       grace=cleanup_grace, hard_timeout=hard_timeout, timeout=timeout,
                                       timed_out=timed_out, reader_deadline=deadline, cleanup_failure_exit=RUNNER_CLEANUP_FAILURE_EXIT)
    except ProcessCleanupError:
        raise
    except BaseException as exc:
        if getattr(exc, "_owned_after_verified_cleanup", False) is True:
            raise
        try:
            _, cleanup_interruption = _run_anchored_cleanup(p, anchor, grace=cleanup_grace, hard_timeout=hard_timeout)
        except ProcessCleanupError as cleanup:
            err = ProcessCleanupError("command %r was interrupted (%s) and anchored owned process-group cleanup failed: %s" % (list(argv), type(exc).__name__, cleanup))
            err.owned_group_verified = getattr(cleanup, "owned_group_verified", False)
            if err.owned_group_verified is True:
                _owned_mark_child_reaped()
            else:
                _owned_mark_child_unverified()
            raise err from cleanup
        except BaseException as nested:
            err = ProcessCleanupError("command %r was interrupted (%s) and cleanup was repeatedly interrupted (%s); cleanup unverified" % (list(argv), type(exc).__name__, type(nested).__name__))
            err.owned_group_verified = False
            _owned_mark_child_unverified()
            raise err from exc
        _owned_mark_child_reaped()
        if cleanup_interruption is not None:
            err = ProcessCleanupError("command %r was interrupted (%s) during cleanup; anchored owned process-group cleanup verified drained and reaped; cleanup is reported failed" % (list(argv), type(exc).__name__))
            err.owned_group_verified = True
            raise err from cleanup_interruption
        err = ProcessCleanupError("command %r was interrupted (%s); anchored owned process-group cleanup verified drained and reaped; cleanup is reported failed" % (list(argv), type(exc).__name__))
        err.owned_group_verified = True
        raise err from exc


@contextmanager
def _scratch_directory(prefix: str):
    """Own a scratch directory, removing it only if safe removal is allowed.

    The caller sets ``preserve[0]`` when death of the owned process group could
    not be confirmed. In that case scratch is deliberately left on disk for
    inspection; rmtree is never attempted beside a possibly live member of
    that group. Removal errors on the safe path are ordinary exceptions and
    propagate.
    """
    path = Path(tempfile.mkdtemp(prefix=prefix)).resolve()
    preserve = [False]
    try:
        yield path, preserve
    finally:
        if not preserve[0]:
            shutil.rmtree(path)


def _sha_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def host_identity() -> dict:
    """Measure the installed DSH host that actually backs the recorded version string.

    Version strings alone cannot distinguish two rebuilt hosts reporting the same
    number.  Capture the resolved dsh CLI digest and, when the CLI ships inside
    the Electron bundle, the installed app.asar path/byte length/SHA-256.  The
    optional asar fields are null on non-bundled hosts rather than guessed.
    """
    command = shutil.which("dsh")
    info = {
        "command": command, "executable": None, "version": "unknown",
        "cliSha256": None, "cliBytes": None,
        "asarPath": None, "asarSha256": None, "asarBytes": None,
    }
    if command:
        host = subprocess.run([command, "--version"], text=True, capture_output=True)
        info["version"] = (host.stdout or host.stderr).strip() or "unknown"
        executable = Path(command).resolve()
        if executable.is_file():
            info["executable"] = str(executable)
            info["cliSha256"] = _sha_file(executable)
            info["cliBytes"] = executable.stat().st_size
            for parent in (executable.parent, *executable.parents):
                asar = parent / "app.asar"
                if asar.is_file():
                    info["asarPath"] = str(asar.resolve())
                    info["asarSha256"] = _sha_file(asar)
                    info["asarBytes"] = asar.stat().st_size
                    break
    return info


def _baseline(worktree: Path, *, fingerprint: dict | None = None) -> dict:
    def git(*args):
        return subprocess.run(["git", "-C", str(worktree)] + list(args), text=True, capture_output=True, check=True).stdout.strip()
    cli = subprocess.run([sys.executable, "-m", "pact_harness", "version", "--json"], cwd=str(worktree), text=True, capture_output=True,
                         env={**os.environ, "PYTHONPATH": str(worktree / "python/src")})
    import pact_harness
    from pact_harness.vendor import load_pin
    pinned = load_pin(worktree)
    pkg_version = str(getattr(pact_harness, "__version__", "unknown"))
    version_data = None
    if cli.returncode == 0:
        try:
            version_data = json.loads(cli.stdout)
        except Exception:
            pass
    host_info = host_identity()
    manifest = worktree / "vendor/pact-plugin/pact-plugin/hooks/hooks.json"
    status = git("status", "--porcelain")
    if fingerprint is None:
        fingerprint = _source_tree_fingerprint(worktree)
    return {
        "worktree": str(worktree.resolve()), "head": git("rev-parse", "HEAD"),
        "vendorCommit": git("-C", "vendor/pact-plugin", "rev-parse", "HEAD"),
        "pactVersion": pinned.pact_version, "hooksManifestSha256": _sha_file(manifest),
        "manifestSha256": _sha_file(manifest), "frameworkVersion": "%s %s" % ("pact_harness", pkg_version),
        "hostVersion": host_info["version"], "hostArtifact": host_info,
        "versionCli": version_data, "sourceTreeDirtyAtRun": bool(status),
        "sourceTreeStatusEntryCount": len(status.splitlines()) if status else 0,
        "sourceTreeSha256": fingerprint["sha256"],
        "sourceTreeFileCount": fingerprint["fileCount"],
        "sourceTreeScope": fingerprint["scope"],
    }

@contextmanager
def _worktree_fingerprint_lock(worktree: Path, *, exclusive: bool):
    """Coordinate source sampling with transient L8 staging inside the worktree.

    The retained recorder resolves its worktree lexically as five parents above
    its scripts directory and string-compares its plugin root with that path.
    An external directory cannot masquerade as the live checkout without a
    copied or symlinked facade, which would weaken the binding being measured.
    Staging therefore stays at the required depth in the real worktree.  Hold
    an advisory flock on the worktree directory inode: L8 staging owns it
    exclusively for the lifetime of its hidden directory, while fingerprint
    readers take a shared lock.  Readers wait for staging cleanup and see the
    genuine tracked/untracked tree; no path is excluded and no lock file is
    created inside the worktree.
    """
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(str(worktree), flags)
    locked = False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        locked = True
        yield
    finally:
        try:
            if locked:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

def _source_tree_fingerprint(worktree: Path) -> dict:
    """Bind receipts to the exact dirty worktree source that executed them.

    The eventual M3 snapshot is normally uncommitted on top of a baseline commit.
    HEAD and the vendor pin alone therefore do not identify the code under test.
    Hash every tracked/untracked non-ignored file except generated outputs in this
    review namespace and the two exact root closure-report mirrors. Paths are sorted; the hash input is length-delimited and
    includes file kind, mode, path, and content hash (or symlink target). A missing
    tracked file is represented explicitly so deletions also change the fingerprint.

    Regular files use Git's canonical tree-mode executable class: ``100755`` when
    the lstat mode has the owner-execute bit (``S_IXUSR``), otherwise ``100644``.
    Nonexec read/write permissions, umask/checkout layout, group/other execute
    bits, and setuid/setgid/sticky bits do not alter that canonical class. Every
    other recorded kind (symlink, directory/gitlink, absent) and its mode retain
    the original raw lstat-octal or ``absent`` representation verbatim.
    """
    excluded = "docs/review/dsh-parity-remediation-2026-12-17/"
    excluded_closure_mirrors = ("docs/review/dsh-behavioral-parity-remediation-closure.md",
                                 "docs/review/dsh-behavioral-parity-remediation-closure.json")
    with _worktree_fingerprint_lock(worktree, exclusive=False):
        # The Git discovery itself must be inside the lock: sampling paths while
        # staging exists would retain transient names that disappear before the
        # hashing loop and record them as absent paths.
        listed = subprocess.run(["git", "-C", str(worktree), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                                capture_output=True, check=True).stdout
        paths = sorted(set(x for x in listed.decode("utf-8").split("\0")
                           if x and not x.startswith(excluded) and x not in excluded_closure_mirrors))
        digest = hashlib.sha256()
        file_count = 0
        files = []
        for rel in paths:
            path = worktree / rel
            if path.is_symlink():
                kind, raw = "symlink", os.readlink(path).encode("utf-8")
            elif path.is_file():
                kind, raw = "file", path.read_bytes()
                file_count += 1
            elif path.is_dir():
                # A gitlink directory is identified by HEAD/vendorCommit elsewhere in baseline.
                kind, raw = "directory", b""
            else:
                kind, raw = "absent", b""
            content_sha = hashlib.sha256(raw).hexdigest()
            if kind == "file":
                # Canonicalize only regular files.  Git records just the owner
                # executable bit in a tree entry (100755 vs 100644); raw rw bits
                # reflect checkout umask/permissions and are not committed identity.
                # Fail closed if a path changed kind between classification and lstat.
                st = path.lstat()
                if not stat.S_ISREG(st.st_mode):
                    raise ValueError("source path changed kind while fingerprinting: " + rel)
                mode = "100755" if st.st_mode & stat.S_IXUSR else "100644"
            else:
                # Preserve symlink/gitlink-directory/other-kind/absent records exactly.
                mode = oct(stat.S_IMODE(path.lstat().st_mode)) if path.exists() or path.is_symlink() else "absent"
            record = "\0".join((kind, mode, rel, content_sha)).encode("utf-8")
            digest.update(str(len(record)).encode("ascii") + b":" + record + b"\n")
            files.append({"path": rel, "kind": kind, "mode": mode, "sha256": content_sha})
    return {"sha256": digest.hexdigest(), "fileCount": file_count,
            "files": files,
            "scope": {"trackedAndUntrackedNonIgnoredPaths": len(paths), "excludedPrefix": excluded,
                      "excludedPaths": list(excluded_closure_mirrors),
                      "algorithm": "sha256 over sorted length-delimited (kind, mode, relativePath, contentSha256) records; regular-file mode canonicalized to Git-style 100755 iff S_IXUSR else 100644; nonregular/absent modes preserved"}}

def source_tree_fingerprint(worktree: Path | None = None) -> dict:
    """Public read-only final-code binding helper (includes per-path digests)."""
    return _source_tree_fingerprint(Path(worktree).resolve() if worktree is not None else ROOT)

def _probe_env(worktree: Path, scratch: Path, *, isolate_external_tool_state: bool = False) -> dict:
    """Build the explicit scratch-only environment for an actual probe run.

    gh 2.108.0 was measured creating XDG_STATE_HOME/gh/device-id during its
    real unauthenticated auth/api probes.  For non-L8 probes, setting
    GH_TELEMETRY=false makes that real gh invocation perform no telemetry or
    device-id state write while preserving its command, exit status, output
    and GitHub readiness classification exactly; no fake gh is installed.
    Retained L8 recorder bytes pin the original 13-key environment and never
    receive this extra variable.
    """
    plugin = worktree / "vendor/pact-plugin/pact-plugin"
    path = os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    env = {
        "HOME": str(scratch / "home"), "TMPDIR": str(scratch / "tmp"),
        "DSH_HOME": str(scratch / "dsh-home"), "PACT_HOME": str(scratch / "pact-home"),
        "CLAUDE_CONFIG_DIR": str(scratch / "claude-config"),
        "XDG_CONFIG_HOME": str(scratch / "xdg" / "config"), "XDG_STATE_HOME": str(scratch / "xdg" / "state"),
        "XDG_CACHE_HOME": str(scratch / "xdg" / "cache"), "XDG_DATA_HOME": str(scratch / "xdg" / "data"),
        "LANG": "C.UTF-8", "PATH": path,
        "PYTHONPATH": str(worktree / "python/src") + os.pathsep + str(plugin / "hooks"),
        "PACT_PLUGIN_ROOT": str(plugin),
    }
    if isolate_external_tool_state:
        env["GH_TELEMETRY"] = "false"
    return env

def _make_scratch(scratch: Path) -> None:
    for name in ("home", "tmp", "dsh-home", "pact-home", "claude-config", "project",
                 "xdg/config", "xdg/state", "xdg/cache", "xdg/data"):
        (scratch / name).mkdir(parents=True, exist_ok=True)

def _tool_info_python() -> dict:
    exe = Path(sys.executable).resolve()
    return {"name": "python3", "version": sys.version.split()[0], "executable": str(exe),
            "sha256": _sha_file(exe) if exe.is_file() else None}

def _fresh_env_roots(worktree: Path, frozen_evidence: Path) -> None:
    if not (worktree / "adapters/dsh/lib").is_dir() or not (worktree / "python/src/pact_harness").is_dir():
        raise ValueError("worktree is not the PACT harness checkout: " + str(worktree))
    if not (frozen_evidence / "verification/receipts").is_dir():
        raise ValueError("frozen evidence namespace absent: " + str(frozen_evidence))

def _run_non_l8(root: Path, worktree: Path, frozen: Path, baseline: dict, tool: dict) -> list[dict]:
    made: list[dict] = []
    matrix = json.loads((frozen / "architecture/matrix-skeleton.json").read_text(encoding="utf-8"))
    raw_matrix_rows = matrix.get("rows") if isinstance(matrix.get("rows"), list) else []
    matrix_rows = {x.get("id"): x for x in raw_matrix_rows if isinstance(x, dict) and isinstance(x.get("id"), str)}
    runner_archive = archive.archive_script(RUNNER_BYTES, root, source_path="tools/parity_evidence/receipts.py#PROBE_RUNNER")
    if runner_archive["sha256"] != RUNNER_SHA256:
        raise AssertionError("runner archive hash mismatch")
    archived_runner = root / runner_archive["archivePath"]
    env = _probe_env(worktree, scratch := Path(""), isolate_external_tool_state=True)
    for lane, nums in NON_L8.items():
        for num in nums:
            old_id = "IVR-%s-%03d" % (lane, num)
            new_id = "EV-%s-%03d" % (lane, num)
            old_path = frozen / "verification/receipts" / (old_id + ".json")
            old = json.loads(old_path.read_text(encoding="utf-8"))
            if old.get("receiptId") != old_id or old.get("evidenceClass") not in ("fresh_deterministic_probe", "existing_test_result"):
                raise ValueError("unexpected frozen receipt identity/class for " + old_id)
            scopes = copy.deepcopy(old.get("scopeClaimsCovered"))
            recovered_statements = []
            for idx, claim in enumerate(scopes):
                if isinstance(claim, dict) and (not isinstance(claim.get("statement"), str) or not claim.get("statement").strip()):
                    row_def = matrix_rows.get(claim.get("rowId")) if isinstance(matrix_rows, dict) else None
                    canonical = row_def.get("upstreamBehavior") if isinstance(row_def, dict) else None
                    if not isinstance(canonical, str) or not canonical.strip():
                        raise ValueError("no frozen canonical requirement statement available for %s scope[%d] row %r" % (old_id, idx, claim.get("rowId")))
                    claim["statement"] = canonical
                    recovered_statements.append({"scopeIndex": idx, "rowId": claim.get("rowId"), "aspect": claim.get("aspect"),
                                                  "oldStatementPresent": False, "statementSource": "architecture/matrix-skeleton.json#rows." + str(claim.get("rowId")) + ".upstreamBehavior",
                                                  "statementSha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest()})
            rows = list(dict.fromkeys(old.get("rows") or []))
            raw_dir = root / "raw" / new_id
            raw_dir.mkdir(parents=True, exist_ok=True)
            with _scratch_directory("pact-parity-evidence-") as scratch_state:
                scratch, preserve_scratch = scratch_state
                _make_scratch(scratch)
                env = _probe_env(worktree, scratch, isolate_external_tool_state=True)
                started = _now()
                t0 = time.monotonic()
                try:
                    proc = _run_owned_process([sys.executable, str(archived_runner), lane, old_id, str(worktree), str(scratch)],
                                              cwd=scratch / "project", env=env, timeout=240)
                except ProcessCleanupError as exc:
                    preserve_scratch[0] = True
                    verified = getattr(exc, "owned_group_verified", False) is True
                    err = ProcessCleanupError(("%s; scratch preserved at %s with verified anchored owned-group cleanup proof" if verified else "%s; scratch preserved at %s because death of the owned process group was not confirmed") % (exc, scratch))
                    err.owned_group_verified = verified
                    raise err from exc
                duration = int((time.monotonic() - t0) * 1000)
                ended = _now()
                if proc.returncode == RUNNER_CLEANUP_FAILURE_EXIT:
                    # The archived runner could not confirm death of its inner
                    # command group.  Do not turn that into an ordinary receipt
                    # or remove scratch beside a possible live writer.
                    preserve_scratch[0] = True
                    try:
                        parsed_cleanup = json.loads(proc.stdout)
                    except Exception:
                        parsed_cleanup = None
                    verified = isinstance(parsed_cleanup, dict) and parsed_cleanup.get("ownedGroupVerified") is True
                    if verified:
                        message = "archived runner reported that an inner owned process group could not be cleaned up (exit %d): %s; scratch preserved at %s with the runner's verified anchored owned-group cleanup proof" % (proc.returncode, proc.stdout[-2000:], scratch)
                    else:
                        message = "archived runner reported that an inner owned process group could not be cleaned up (exit %d): %s; scratch preserved at %s because death of the owned process group was not confirmed" % (proc.returncode, proc.stdout[-2000:], scratch)
                    err = ProcessCleanupError(message)
                    err.owned_group_verified = verified
                    raise err
                (raw_dir / "runner-stdout.txt").write_text(proc.stdout, encoding="utf-8")
                if proc.returncode != 0:
                    (raw_dir / "runner-stderr.txt").write_text(proc.stderr, encoding="utf-8")
                try:
                    envelope = json.loads(proc.stdout)
                except Exception as exc:
                    envelope = {"passed": False, "checks": {"runnerEmittedJson": False}, "observed": {"runnerError": "invalid JSON output: " + str(exc)},
                                "commands": [], "results": {"runner": {"exitCode": proc.returncode, "stderrTail": proc.stderr[-2500:]}},
                                "environment": {"cwd": str(scratch / "project"), "envKeys": sorted(env)}}
                observed = envelope.get("observed") if isinstance(envelope.get("observed"), dict) else {}
                actual_env = envelope.get("environment") if isinstance(envelope.get("environment"), dict) else {"cwd": str(scratch / "project"), "envKeys": sorted(env)}
                observed = dict(observed)
                observed["environment"] = {"cwd": actual_env.get("cwd"), "envKeys": actual_env.get("envKeys")}
                observed["checks"] = envelope.get("checks", {})
                observed["passed"] = bool(envelope.get("passed"))
                if "runnerError" in envelope:
                    observed["runnerError"] = envelope["runnerError"]
                commands = [c for c in envelope.get("commands", []) if isinstance(c, dict) and isinstance(c.get("exitCode"), int)]
                # Keep the actual parent invocation as a command only if the runner emitted none.
                if not commands:
                    commands = [{"argv": [sys.executable, str(archived_runner), lane, old_id, str(worktree), str(scratch)],
                                 "cwd": str(scratch / "project"), "exitCode": proc.returncode, "durationMs": duration}]
                checks = envelope.get("checks") if isinstance(envelope.get("checks"), dict) else {}
                if not checks:
                    checks = {"archivedRunnerEmittedReport": False}
                passed = bool(envelope.get("passed")) and proc.returncode == 0
                digest = _sha_file(raw_dir / "runner-stdout.txt")
                size = (raw_dir / "runner-stdout.txt").stat().st_size
                raw_artifacts = [{"path": "raw/%s/runner-stdout.txt" % new_id, "bytes": size, "sha256": digest}]
                if (raw_dir / "runner-stderr.txt").exists():
                    raw_artifacts.append({"path": "raw/%s/runner-stderr.txt" % new_id, "bytes": (raw_dir / "runner-stderr.txt").stat().st_size,
                                          "sha256": _sha_file(raw_dir / "runner-stderr.txt")})
                observed_env_keys = sorted(actual_env.get("envKeys", []))
                env_decl = {"mode": "explicit minimal scratch environment (%d observed keys; non-L8 gh telemetry disabled)" % len(observed_env_keys), "cwd": actual_env.get("cwd"),
                            "envWhitelist": observed_env_keys, "liveStateTouched": False}
                inputs = {"freshRunOf": old_id, "oldReceiptPath": "verification/receipts/" + old_id + ".json",
                          "oldReceiptSha256": _sha_file(old_path), "oldSchemaVersion": old.get("schemaVersion"),
                          "oldEvidenceClass": old.get("evidenceClass"),
                          "scopeStatementsRecoveredFromFrozenCanonicalDefinitions": recovered_statements,
                          "oldScopeStatementsMissingCount": len(recovered_statements),
                          "corroborationOnlyOldClass": "existing_test_result" if old.get("evidenceClass") == "existing_test_result" else None,
                          "archivedRunnerSource": "tools/parity_evidence/receipts.py#PROBE_RUNNER", "freshExecution": True}
                limitations = [
                    "Fresh live-surface probe executed against this worktree's current modules and CLI; it is not a verbatim rerun of the frozen 2026-12-16 lane oracle.",
                    "Predicates cover only the live imports, help/JSON CLI surfaces, catalog parsing or constants named in comparison.predicateResults; they do not claim the full original deeper scenario oracle. Original frozen evidence remains read-only historical context.",
                    "Scratch state only: forwarded environment keys are exactly observed.environment.envKeys; no DSH host session or live project state was touched.",
                    "Non-L8 probes set GH_TELEMETRY=false for real gh readiness invocations only; commands, exit codes and readiness observations are unchanged, while gh creates no device-id/telemetry state in scratch. No fake external executable or fabricated result is used.",
                    "Process supervision is identity-anchored and non-reaping: the fresh leader stays unreaped (live or zombie) as the pid==pgid/start-token anchor while waitid(WNOWAIT) observes exit and fresh C-locale ps snapshots gate TERM/KILL only on positive revalidation. A verified snapshot showing an exited/zombie leader and no live group members is required before final Popen.wait. A descendant that calls setsid/start_new_session leaves the owned group and is neither observed nor guaranteed killed. Unavailable or unverifiable snapshots/anchors fail closed with ProcessCleanupError; this is not pidfd/cgroup or complete process-tree containment.",
                ]
                receipt = build_receipt(
                    root, receipt_id=new_id, lane=lane, rows=rows, scope_claims=scopes,
                    started_at=envelope.get("startedAtUtc", started) if isinstance(envelope.get("startedAtUtc"), str) and envelope.get("startedAtUtc", "").endswith("Z") else started,
                    ended_at=ended, baseline=baseline, environment=env_decl, inputs=inputs,
                    oracle={"description": "Fresh deterministic live-surface probe executed by archived runner " + RUNNER_SHA256,
                            "probeId": old_id, "lane": lane, "kind": "live_import_and_cli_surface_probe"},
                    commands=commands, expected={"exitZero": True, "allPredicateChecksPass": True}, observed=observed,
                    comparison={"result": "match" if passed else "divergence",
                                "summary": ("All %d live-surface predicate checks passed." % len(checks)) if passed else "At least one live-surface predicate did not pass; recorded as a measured fresh divergence, not hidden.", "predicateResults": checks},
                    raw_artifacts=raw_artifacts,
                    controls={"positive": [{"check": k, "passed": bool(v)} for k, v in checks.items() if v],
                              "negative": [{"check": k, "failedAsObserved": True} for k, v in checks.items() if not v] or [{"description": "Runner predicates gate on live command exit codes and actual parsed values; a missing module/command or failed value changes the matching boolean and comparison outcome.", "rawArtifact": "raw/%s/runner-stdout.txt" % new_id}]},
                    state_diff={"summary": "All writes and generated outputs were confined to the temporary scratch directory; the archived runner read current worktree sources and wrote only runner stdout captured under raw/. Each command's fresh leader remained unreaped as the identity anchor through anchored TERM/KILL supervision, exited as a zombie while any surviving group members were removed, and was Popen.wait-reaped only after a fresh snapshot verified the exited/zombie leader and no live group members. Descendants that left the group via setsid/start_new_session are outside this scope; unverifiable anchors fail closed.", "scratchIsolated": True, "liveStateTouched": False, "processGroupSupervised": True, "processGroupAnchoring": "identity_anchored_non_reaping_unreaped_leader", "processGroupScope": OWNED_PROCESS_GROUP_SCOPE},
                    sanitization={"credentialsPresent": False, "redactions": [], "environmentForwardedByWhitelist": True},
                    script=runner_archive,
                    replay_command="python3 -m tools.parity_evidence.cli generate --out docs/review/dsh-parity-remediation-2026-12-17/evidence --force",
                    limitations=limitations, supersedes=old_id, tool=tool)
                made.append(receipt)
    return made

def _recorder_check_projection(stdout: str) -> tuple[int, int, list[str]] | None:
    """Read the frozen recorder's check booleans without changing its raw stdout."""
    try:
        payload = json.loads(stdout)
    except (TypeError, ValueError):
        return None
    checks = payload.get("checks") if isinstance(payload, dict) else None
    if not isinstance(checks, list) or not checks:
        return None
    passed = 0
    failed: list[str] = []
    for item in checks:
        if not isinstance(item, str):
            return None
        name, sep, verdict = item.rpartition(":")
        if not sep or not name or verdict not in ("true", "false"):
            return None
        if verdict == "true":
            passed += 1
        else:
            failed.append(name)
    return passed, len(checks), failed

def _run_l8(root: Path, worktree: Path, frozen: Path, baseline: dict) -> list[dict]:
    """Run the retained recorder while excluding transient staging from fingerprint readers."""
    with _worktree_fingerprint_lock(worktree, exclusive=True):
        return _run_l8_under_lock(root, worktree, frozen, baseline)

def _run_l8_under_lock(root: Path, worktree: Path, frozen: Path, baseline: dict) -> list[dict]:
    lane_src = frozen / "probes/l8-tasks-handoff-wake"
    src_record = lane_src / "scripts/record.mjs"
    if _sha_file(src_record) != FINAL_L8_RECORDER_SHA256:
        raise ValueError("retained final L8 recorder does not match the pinned final sha256")
    record_arch = archive.archive_script(src_record.read_bytes(), root, source_path=OLD_NAMESPACE + "/probes/l8-tasks-handoff-wake/scripts/record.mjs")
    # The retained recorder derives `worktree` as five parents above its own
    # scripts directory.  Stage it at that exact lexical depth below the real
    # worktree even when --out names an arbitrary temporary directory, so the
    # unmodified recorder validates the real plugin root.  The unique hidden
    # temporary stage is removed in finally and never becomes an output file.
    # The exclusive directory lock is already held by _run_l8 for the entire
    # staging lifetime; fingerprint readers wait until the finally cleanup.
    stage_host = None
    stage = None
    preserve_stage = [False]
    archived_probes = []
    try:
        stage_host = tempfile.mkdtemp(prefix=".parity-evidence-l8-stage-", dir=str(worktree))
        stage = Path(stage_host).resolve() / "a" / "b" / "c" / "l8-work"
        stage.mkdir(parents=True)
        for sub in ("receipts", "results", "raw"):
            (stage / sub).mkdir(parents=True, exist_ok=True)
        # Archive every executed script revision before running it. Only files
        # the final recorder may import are staged from the retained archive.
        for src in sorted((lane_src / "scripts").rglob("*")):
            if not src.is_file():
                continue
            rel = src.relative_to(lane_src / "scripts")
            if rel.as_posix() == "record.mjs":
                obj = record_arch
            elif rel.parts[0] == "probes" and rel.suffix == ".mjs":
                obj = archive.archive_script(src.read_bytes(), root, source_path=OLD_NAMESPACE + "/probes/l8-tasks-handoff-wake/scripts/" + rel.as_posix())
                archived_probes.append(obj)
            else:
                continue
            dest = stage / "scripts" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((root / obj["archivePath"]).read_bytes())
            os.chmod(dest, 0o444)
        node_exe = shutil.which("node")
        if not node_exe:
            raise RuntimeError("node executable unavailable for L8 recorder")
        node_version = subprocess.run([node_exe, "--version"], text=True, capture_output=True, check=True).stdout.strip()
        node_path = Path(node_exe).resolve()
        tool = {"name": "node", "version": node_version, "executable": str(node_path), "sha256": _sha_file(node_path)}
        made: list[dict] = []
        for num in range(15, 20):
            old_id = "RCPT-L8-%03d" % num
            new_id = "EV-L8-%03d" % num
            with _scratch_directory("pact-parity-evidence-l8-") as scratch_state:
                scratch, preserve_scratch = scratch_state
                _make_scratch(scratch)
                env = _probe_env(worktree, scratch)
                started = _now()
                t0 = time.monotonic()
                # The unmodified recorder keeps its pinned 13-key environment.
                # Producer supervision keeps the node recorder leader unreaped
                # as the identity anchor while waitid(WNOWAIT) observes exit.
                # Fresh C-locale ps snapshots gate anchored TERM/KILL on the
                # recorded pid==pgid plus start token; only a verified exited
                # zombie with no live group members allows the final reaping
                # and scratch/stage removal. setsid/start_new_session escapees
                # remain outside this scope and unverifiable state fails closed.
                try:
                    proc = _run_owned_process([node_exe, str(stage / "scripts/record.mjs"), old_id],
                                              cwd=scratch / "project", env=env, timeout=300)
                except ProcessCleanupError as exc:
                    preserve_scratch[0] = True
                    preserve_stage[0] = True
                    verified = getattr(exc, "owned_group_verified", False) is True
                    err = ProcessCleanupError(("%s; scratch preserved at %s and recorder stage at %s with verified anchored owned-group cleanup proof" if verified else "%s; scratch preserved at %s and recorder stage at %s because death of the owned process group was not confirmed") % (exc, scratch, stage))
                    err.owned_group_verified = verified
                    raise err from exc
                duration = int((time.monotonic() - t0) * 1000)
                ended = _now()
                old_path = stage / "receipts" / (old_id + ".json")
                if not old_path.is_file():
                    raise RuntimeError("final L8 recorder emitted no receipt for %s (exit %s): %s" % (old_id, proc.returncode, proc.stderr[-1000:]))
                old = json.loads(old_path.read_text(encoding="utf-8"))
                if old.get("receiptId") != old_id or old.get("evidenceClass") != "fresh_deterministic_probe":
                    raise RuntimeError("final L8 recorder returned unexpected receipt identity for " + old_id)
                raw_dir = root / "raw" / new_id
                raw_dir.mkdir(parents=True, exist_ok=True)
                staged_raw = stage / "raw" / old_id
                staged_artifacts = []
                for src in sorted(staged_raw.rglob("*")):
                    if not src.is_file():
                        continue
                    relraw = src.relative_to(staged_raw).as_posix()
                    dest = raw_dir / relraw
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dest)
                    staged_artifacts.append({"path": "raw/%s/%s" % (new_id, relraw), "bytes": dest.stat().st_size, "sha256": _sha_file(dest)})
                (raw_dir / "recorder-stdout.txt").write_text(proc.stdout, encoding="utf-8")
                if proc.stderr:
                    (raw_dir / "recorder-stderr.txt").write_text(proc.stderr, encoding="utf-8")
                staged_artifacts.append({"path": "raw/%s/recorder-stdout.txt" % new_id, "bytes": (raw_dir / "recorder-stdout.txt").stat().st_size, "sha256": _sha_file(raw_dir / "recorder-stdout.txt")})
                if proc.stderr:
                    staged_artifacts.append({"path": "raw/%s/recorder-stderr.txt" % new_id, "bytes": (raw_dir / "recorder-stderr.txt").stat().st_size, "sha256": _sha_file(raw_dir / "recorder-stderr.txt")})
                old_env = old.get("environment", {})
                actual_cwd = old_env.get("cwd")
                observed = dict(old.get("observed") or {})
                observed["environment"] = {"cwd": actual_cwd, "envKeys": sorted(env.keys())}
                observed["recorderComparison"] = old.get("comparison")
                old_comparison = old.get("comparison") if isinstance(old.get("comparison"), dict) else {}
                old_result = old_comparison.get("result")
                result = old_result if old_result in ("match", "divergence") else "divergence"
                preds = {"recorderAllChecksPassed": old_result == "match", "recorderCommandExitedZero": proc.returncode == 0}
                old_summary = str(old_comparison.get("summary", "L8 recorder returned no summary"))
                comparison_summary = old_summary
                check_projection = _recorder_check_projection(proc.stdout)
                if result != "match" or proc.returncode != 0 or (check_projection is not None and check_projection[2]):
                    if check_projection is None:
                        comparison_summary = ("Frozen recorder reported %s (exit %d); its check names could not be parsed from stdout. "
                                              "Raw stdout and the unnormalized result are retained." % (result, proc.returncode))
                    else:
                        passed_checks, total_checks, failed_checks = check_projection
                        if failed_checks:
                            check_detail = "%d of %d checks passed; failed checks: %s" % (passed_checks, total_checks, ", ".join(failed_checks))
                        else:
                            check_detail = "%d of %d checks passed; no failed check names were recorded" % (passed_checks, total_checks)
                        comparison_summary = ("Frozen recorder reported %s (exit %d): %s. "
                                              "Raw recorder result and outputs are preserved without normalization." % (result, proc.returncode, check_detail))
                controls_old = old.get("controls") if isinstance(old.get("controls"), dict) else {}
                controls = {"positive": controls_old.get("positive") if isinstance(controls_old.get("positive"), list) else ([controls_old["positive"]] if isinstance(controls_old.get("positive"), dict) else []),
                            "negative": controls_old.get("negative") if isinstance(controls_old.get("negative"), list) else ([controls_old["negative"]] if isinstance(controls_old.get("negative"), dict) else [])}
                lims = old.get("limitations")
                if isinstance(lims, str):
                    lims = [lims]
                if not isinstance(lims, list) or not lims:
                    lims = ["Recorder limitations were not supplied; see raw stdout and state-diff."]
                lims = [str(x) for x in lims] + ["Fresh run executed the retained final recorder bytes under an isolated scratch environment. The nine old receipts predate any execution archive: six (RCPT-L8-015..020) declare rev1 SHA dc5bb46a..., whose exact bytes are retained only as historical frozen reference files outside archive; three (RCPT-L8-025/027/029) declare unretained intermediate revision hashes. No old receipt is rewritten or upgraded; these fresh receipts supersede, rather than repair, the old provenance.",
                                               "Process supervision is identity-anchored and non-reaping for the fresh producer-owned session/process group of the unmodified recorder: the leader stays unreaped as the pid==pgid/start-token anchor while waitid(WNOWAIT) observes exit and fresh C-locale ps snapshots gate anchored TERM/KILL only after positive revalidation. A verified snapshot showing the exited/zombie leader with no live group members is required before final Popen.wait and scratch or recorder-stage removal. A descendant that calls setsid/start_new_session leaves the group unobserved; unavailable or unverifiable snapshots/anchors fail closed with ProcessCleanupError and preserved scratch/stage, not pidfd/cgroup containment."]
                inputs = dict(old.get("inputs") or {})
                inputs.update({"freshRunOf": old_id, "originalProducerReceipt": old_id,
                               "originalProducerReceiptSha256": _sha_file(frozen / "probes/l8-tasks-handoff-wake/receipts" / (old_id + ".json")),
                               "archivedRecorderSha256": record_arch["sha256"],
                               "archivedProbeScripts": [{"sha256": x["sha256"], "archivePath": x["archivePath"], "bytes": x["bytes"]} for x in archived_probes],
                               "declaredExecutedScriptHashes": old.get("inputs", {}).get("fixtureSha256")})
                receipt = build_receipt(
                    root, receipt_id=new_id, lane="L8", rows=old.get("rows", []), scope_claims=old.get("scopeClaimsCovered", []),
                    started_at=old.get("startedAtUtc", started), ended_at=old.get("endedAtUtc", ended), baseline=baseline,
                    environment={"mode": "explicit minimal scratch environment (13 forwarded keys)", "cwd": actual_cwd,
                                 "verifiedPluginRoot": str((worktree / "vendor/pact-plugin/pact-plugin").resolve()),
                                 "envWhitelist": sorted(env.keys()), "liveStateTouched": False},
                    inputs=inputs, oracle=old.get("oracle", {}),
                    commands=[{"argv": [node_exe, str(stage / "scripts/record.mjs"), old_id], "cwd": str(scratch / "project"), "exitCode": proc.returncode, "durationMs": duration}],
                    expected=old.get("expected", {}), observed=observed,
                    comparison={"result": result, "summary": comparison_summary,
                                "predicateResults": preds, "normalisationsApplied": old_comparison.get("normalisationsApplied", [])},
                    raw_artifacts=staged_artifacts, controls=controls,
                    state_diff={"summary": str(old.get("stateDiff", "scratch files only")), "scratchIsolated": True, "liveStateTouched": False, "processGroupSupervised": True, "processGroupAnchoring": "identity_anchored_non_reaping_unreaped_leader", "processGroupScope": OWNED_PROCESS_GROUP_SCOPE},
                    sanitization=old.get("sanitization") if isinstance(old.get("sanitization"), dict) else {"credentialsPresent": False, "redactions": []},
                    script=record_arch,
                    replay_command="python3 -m tools.parity_evidence.cli generate --out docs/review/dsh-parity-remediation-2026-12-17/evidence --force",
                    limitations=lims, supersedes=old_id, tool=tool)
                made.append(receipt)
        return made
    finally:
        if not preserve_stage[0]:
            if stage is not None and stage.exists():
                shutil.rmtree(stage)
            if stage_host is not None and Path(stage_host).exists():
                shutil.rmtree(stage_host)

OLD_UNRETAINED_L8_RECEIPTS = ["RCPT-L8-%03d" % n for n in (15, 16, 17, 18, 19, 20, 25, 27, 29)]
AFFECTED_OLD_L8_ROWS = ["TASK-01-mirror-write-through", "TASK-02-metadata-merge", "LIF-01-stop-agent-taskstop", "LIF-02-wake-ledger", "LIF-03-adoption-reconcile"]

def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-%d" % os.getpid())
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)

def build_external_evidence_provenance(root: Path, frozen: Path, l8_receipts: list[dict],
                                       *, input_mode: str | None = None) -> dict:
    """Re-derive the external-limit record from the immutable old namespace.

    Explicit real inputs retain live git worktree checks and are the only mode
    that can set frozen_unchanged.  A verified fixture extraction reports null
    for git-derived fields and its pinned archive/manifest identity instead.
    """
    root = Path(root).resolve()
    analysis_root = Path(frozen).resolve()
    frozen = analysis_root / OLD_NAMESPACE
    if not (frozen / "probes/l8-tasks-handoff-wake/receipts").is_dir():
        raise ValueError("frozen evidence namespace absent: " + str(frozen))
    old_dir = frozen / "probes/l8-tasks-handoff-wake/receipts"
    if input_mode is None:
        input_mode = ("verified_fixture_extraction" if frozen_fixture.is_cached_materialized_fixture_root(analysis_root)
                      else "real_read_only_worktree")
    if input_mode not in ("verified_fixture_extraction", "real_read_only_worktree"):
        raise ValueError("unknown frozen evidence input mode: " + str(input_mode))
    fixture_identity: dict = {}
    if input_mode == "real_read_only_worktree":
        status = subprocess.run(["git", "-C", str(frozen), "status", "--porcelain"], text=True, capture_output=True, check=True).stdout.strip()
        head = subprocess.run(["git", "-C", str(frozen), "rev-parse", "HEAD"], text=True, capture_output=True, check=True).stdout.strip()
        if head != frozen_fixture.FROZEN_COMMIT:
            raise ValueError("real frozen worktree HEAD %s differs from pinned frozen commit %s" % (head, frozen_fixture.FROZEN_COMMIT))
        frozen_commit = head
        frozen_unchanged = status == ""
        unchanged_evidence = {"assessed": True, "frozenWorktreeStatusClean": status == "", "frozenHead": head,
                              "receiptHashesRecomputedFromFrozenFiles": True}
    else:
        # Verify the actual extracted file bytes and modes, not a caller flag.
        verified = frozen_fixture.verify_extracted_fixture(analysis_root)
        manifest, _fixture_archive = frozen_fixture.load_verified_manifest()
        head = None
        status = None
        frozen_commit = frozen_fixture.FROZEN_COMMIT
        frozen_unchanged = None
        unchanged_evidence = {"assessed": False, "frozenWorktreeStatusClean": None, "frozenHead": None,
                              "receiptHashesRecomputedFromFrozenFiles": True,
                              "fixtureArchiveSha256Verified": True, "fixtureManifestVerified": True,
                              "fixtureExtractionVerified": True,
                              "basis": "Verified fixture extraction is not a git worktree; live worktree cleanliness is neither observed nor asserted."}
        fixture_identity = {
            "fixtureArchivePath": frozen_fixture.FIXTURE_ARCHIVE_REPO_PATH,
            "fixtureArchiveSha256": frozen_fixture.FIXTURE_ARCHIVE_SHA256,
            "fixtureArchiveBytes": manifest["archive"]["bytes"],
            "fixtureArchiveMemberCount": manifest["fileCount"],
            "fixtureManifestPath": frozen_fixture.FIXTURE_MANIFEST_REPO_PATH,
            "fixtureManifestSha256": frozen_fixture.FIXTURE_MANIFEST_SHA256,
            "fixtureManifestFileCount": manifest["fileCount"],
        }
    old_receipts = []
    grouped: dict[str, list[str]] = {}
    for old_id in OLD_UNRETAINED_L8_RECEIPTS:
        p = old_dir / (old_id + ".json")
        raw = p.read_bytes()
        old = json.loads(raw)
        inputs = old.get("inputs") or {}
        paths = inputs.get("fixturePaths") or []
        hashes = inputs.get("fixtureSha256") or []
        if paths != ["scripts/record.mjs", "scripts/probes/" + old["receiptId"].replace("RCPT-L8-", "")] and not (len(paths) == 2 and paths[0] == "scripts/record.mjs" and isinstance(paths[1], str)):
            raise ValueError("unexpected L8 fixturePaths for " + old_id)
        if len(hashes) != len(paths) or not all(isinstance(h, str) and len(h) == 64 for h in hashes):
            raise ValueError("malformed declared fixture hashes for " + old_id)
        declared = hashes[0]
        archive_path = root / "archive/scripts" / declared
        present = archive_path.exists()
        entry = {"receiptId": old_id, "relativePath": "probes/l8-tasks-handoff-wake/receipts/" + old_id + ".json",
                 "sha256": hashlib.sha256(raw).hexdigest(), "rows": old.get("rows", []),
                 "declaredFixtureSha256": declared, "declaredFixturePaths": paths, "declaredFixtureSha256All": hashes,
                 "declaredScriptPath": "scripts/record.mjs", "archivePresent": present, "archiveAbsent": not present,
                 "oldReceiptComparison": (old.get("comparison") or {}).get("result"),
                 "disposition": "closed_documented_external_limit" if not present else "archive_present_investigate"}
        old_receipts.append(entry)
        grouped.setdefault(declared, []).append(old_id)
    if any(x["archivePresent"] for x in old_receipts):
        raise ValueError("a declared historical L8 script hash unexpectedly exists in the new archive; do not upgrade old receipts")
    if (frozen / "archive").exists():
        raise ValueError("unexpected archive directory in frozen namespace; provenance assumption needs review")
    # Distinguish archive absence from byte retention in the frozen historical
    # reference files.  Hash equality is cryptographic: if a retained file has
    # the declared digest, those exact bytes are present.  Six receipts name
    # rev1 (retained as record-rev1.mjs); three name intermediate revisions
    # whose bytes are genuinely absent.  Neither fact substitutes for an
    # execution-time archive or upgrades an old receipt.
    retained_locations: dict[str, list[str]] = {h: [] for h in grouped}
    for fp in sorted(frozen.rglob("*")):
        if not fp.is_file() or fp.is_symlink():
            continue
        digest = hashlib.sha256(fp.read_bytes()).hexdigest()
        if digest in retained_locations:
            retained_locations[digest].append(fp.relative_to(frozen).as_posix())
    for entry in old_receipts:
        files = retained_locations[entry["declaredFixtureSha256"]]
        entry["declaredBytesRetainedInFrozen"] = bool(files)
        entry["retainedInFrozenReferenceFiles"] = files
        entry["declaredBytesRetainedInNewArchive"] = False
        entry["byteRetentionStatus"] = (
            "retained_as_historical_reference_outside_execution_archive"
            if files else "unretained_intermediate_revision_bytes_absent")
    declared_hashes = [{"sha256": h, "receiptIds": ids, "archivePresent": False, "archiveAbsent": True,
                        "lookupPath": "archive/scripts/" + h,
                        "declaredBytesRetainedInFrozen": bool(retained_locations[h]),
                        "retainedInFrozenReferenceFiles": retained_locations[h],
                        "declaredBytesRetainedInNewArchive": False}
                       for h, ids in grouped.items()]
    by_id = {r["receiptId"]: r for r in l8_receipts}
    affected = []
    for old_id in OLD_UNRETAINED_L8_RECEIPTS:
        if old_id in ("RCPT-L8-015", "RCPT-L8-016", "RCPT-L8-017", "RCPT-L8-018", "RCPT-L8-019"):
            affected.extend(json.loads((old_dir / (old_id + ".json")).read_text()).get("rows", []))
    affected = list(dict.fromkeys(affected))
    if affected != AFFECTED_OLD_L8_ROWS:
        raise ValueError("affected old EBDM row set differs from the declared five: %r" % affected)
    fresh = []
    for n in range(15, 20):
        rid = "EV-L8-%03d" % n
        if rid not in by_id:
            raise ValueError("missing fresh L8 receipt " + rid)
        rec = by_id[rid]
        fresh.append({"receiptId": rid, "scriptSha256": rec["script"]["sha256"], "archivePath": rec["script"]["archivePath"],
                      "supersedes": rec["supersedes"], "rows": rec["rows"], "comparisonResult": rec["comparison"]["result"],
                      "freshExecuted": True, "archiveMode": "0444"})
    if any(x["scriptSha256"] != FINAL_L8_RECORDER_SHA256 for x in fresh):
        raise ValueError("fresh L8 receipts do not all bind retained final recorder bytes")
    arch = archive.verify_archive(root)
    return {
        "schemaVersion": 1, "kind": "dsh-parity-external-evidence-provenance", "generatedAtUtc": _now(),
        "frozenEvidenceMode": input_mode,
        "frozenEvidenceRoot": str(frozen), "frozenAnalysisRoot": str(analysis_root), "frozenCommit": frozen_commit,
        "frozenNamespace": OLD_NAMESPACE,
        **fixture_identity,
        **({"fixtureExtractionVerified": True} if input_mode == "verified_fixture_extraction" else {}),
        "oldReceipts": old_receipts,
        "oldReceiptCount": len(old_receipts),
        "declaredHashes": declared_hashes,
        "declaredUniqueHashCount": len(declared_hashes),
        "archiveAbsent": True,
        "archiveAbsenceBasis": "No execution-time content-addressed archive existed: the frozen namespace contains no archive directory, all nine historical receipts lack a script.archivePath binding, and all nine declared historical hashes are absent from the new archive/scripts lookup. Six receipts (RCPT-L8-015..020) declare SHA dc5bb46a..., whose exact bytes ARE retained in frozen historical reference files scripts/record-rev1.mjs and verification/second/replay-l8/source-scripts/record-rev1.mjs (frozen README line 46 identifies record-rev1.mjs as the archived recorder used for RCPT-L8-015..020). The other three (RCPT-L8-025/027/029) declare intermediate revisions 5b408569..., 0178108b..., 422e8960... whose bytes are absent from the frozen namespace and unrecoverable. Historical rev1 reference bytes are outside any execution archive and are not substituted for archive proof; no bytes were synthesized and none of the nine old receipts is upgraded.",
        "retainedReferenceComparison": {"finalRecorderSha256": FINAL_L8_RECORDER_SHA256, "retainedRev1Sha256": "dc5bb46aa8ece0a51511b2fff7ed4f613a65ae213e07819a31e5a3612e426f7a", "retainedRev1Files": retained_locations.get("dc5bb46aa8ece0a51511b2fff7ed4f613a65ae213e07819a31e5a3612e426f7a", []), "retainedRev1Note": "The six receipts RCPT-L8-015..020 declare rev1 SHA dc5bb46a..., and the retained historical record-rev1.mjs files hash to exactly those declared bytes. They are historical reference artifacts outside any execution-time archive; they are not counted as archive objects, do not prove pre-run retention, and do not upgrade old verdicts.", "byteRetentionSummary": {"receiptsWithDeclaredBytesRetainedAsHistoricalReference": 6, "receiptIdsWithDeclaredBytesRetained": [x["receiptId"] for x in old_receipts if x["declaredBytesRetainedInFrozen"]], "receiptIdsWhoseDeclaredBytesAreUnretained": [x["receiptId"] for x in old_receipts if not x["declaredBytesRetainedInFrozen"]], "retainedHistoricalReferenceHashCount": sum(1 for v in retained_locations.values() if v), "unretainedDeclaredHashCount": sum(1 for v in retained_locations.values() if not v)}},
        "affectedOldRows": affected, "affectedOldRowCount": len(affected),
        "frozen_unchanged": frozen_unchanged,
        "frozenUnchangedEvidence": {**unchanged_evidence,
                                     "oldReceiptSha256ByName": {x["receiptId"]: x["sha256"] for x in old_receipts}},
        "oldVerdictsUpgraded": 0,
        "supersededByFreshReceipts": fresh,
        "externalEvidenceClosure": "closed_documented_external_limit",
        "originalEbdmProvenanceCaveatRows": affected,
        "freshL8Receipts": fresh,
        "archiveVerification": {"archive_verify": arch["archive_verify"], "objectCount": arch["objectCount"],
                                "declaredHistoricalObjectsAbsent": True, "finalRecorderArchivePath": "archive/scripts/" + FINAL_L8_RECORDER_SHA256},
    }

def _own_ids() -> list[str]:
    ids = ["EV-%s-%03d" % (lane, n) for lane, nums in NON_L8.items() for n in nums]
    ids += ["EV-L8-%03d" % n for n in range(15, 20)]
    return ids

def generate_evidence(out_dir: Path, *, worktree: Path = ROOT, frozen: Path | None = None, force: bool = False) -> dict:
    """Execute fresh arms, retain immutable script bytes, then emit receipts/manifest/audit.

    Only evidence-core-owned receipts (the 63 non-L8 equivalents and five fresh L8
    receipts) are replaced under --force. Boundary-probe receipts and auxiliary
    directories in the same shared root are never removed.
    """
    worktree = Path(worktree).resolve()
    out_dir = Path(out_dir)
    if not out_dir.is_absolute():
        out_dir = (worktree / out_dir).resolve()
    else:
        out_dir = out_dir.resolve()
    if frozen is None:
        # API: no explicit path uses the verified committed fixture unless the
        # CLI/user explicitly selects a real frozen worktree via environment.
        analysis_root, frozen_mode = frozen_fixture.resolve_frozen_analysis_root()
    else:
        analysis_root, frozen_mode = frozen_fixture.resolve_frozen_analysis_root(frozen)
    frozen_evidence = analysis_root / OLD_NAMESPACE
    _fresh_env_roots(worktree, frozen_evidence)
    own = _own_ids()
    existing = [rid for rid in own if (out_dir / "receipts" / (rid + ".json")).exists()]
    if existing and not force:
        raise FileExistsError("fresh evidence already exists (%d receipts); pass --force to regenerate only this generator's receipts" % len(existing))
    # Git materializes retained archive objects as 0644.  A generator run is
    # allowed to restore their read-only invariant, but only after validating
    # every existing object and before deleting or replacing any own receipt.
    # Verification/audit paths never call this normalization.
    archive.normalize_existing_archive_objects(out_dir)
    (out_dir / "receipts").mkdir(parents=True, exist_ok=True)
    (out_dir / "raw").mkdir(parents=True, exist_ok=True)
    if force:
        for rid in existing:
            (out_dir / "receipts" / (rid + ".json")).unlink()
        for rid in own:
            raw = out_dir / "raw" / rid
            if raw.exists():
                shutil.rmtree(raw)
        for name in ("manifest.json", "audit.json", "provenance/ext-evidence.json"):
            p = out_dir / name
            if p.exists():
                p.unlink()
    source_fingerprint = _source_tree_fingerprint(worktree)
    baseline = _baseline(worktree, fingerprint=source_fingerprint)
    tool = _tool_info_python()
    made = _run_non_l8(out_dir, worktree, frozen_evidence, baseline, tool)
    made_l8 = _run_l8(out_dir, worktree, frozen_evidence, baseline)
    made += made_l8
    if len(made) != 68:
        raise AssertionError("expected exactly 68 fresh receipts (63 equivalents + 5 L8), got %d" % len(made))
    ext = build_external_evidence_provenance(out_dir, analysis_root, made_l8, input_mode=frozen_mode)
    if frozen_mode == "real_read_only_worktree" and not ext["frozen_unchanged"]:
        raise ValueError("frozen namespace is not clean; refusing to assert frozen_unchanged:true")
    if frozen_mode == "verified_fixture_extraction" and (ext["frozen_unchanged"] is not None or ext.get("fixtureExtractionVerified") is not True):
        raise AssertionError("fixture provenance must report verified extraction and null live git cleanliness")
    _atomic_json(out_dir / "provenance/ext-evidence.json", ext)
    declared = {}
    lineage = []
    for rec in made:
        rid = rec["receiptId"]
        p = out_dir / "receipts" / (rid + ".json")
        raw = p.read_bytes()
        declared[rid] = {"path": "receipts/" + rid + ".json", "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                         "lane": rec["lane"], "rows": rec["rows"], "supersedes": rec["supersedes"],
                         "comparisonResult": rec["comparison"]["result"]}
        lineage.append({"receiptId": rid, "lane": rec["lane"], "supersedes": rec["supersedes"], "rows": rec["rows"],
                        "freshEquivalentOf": rec["supersedes"], "evidenceClass": rec["evidenceClass"],
                        "script": {"path": rec["script"]["path"], "sha256": rec["script"]["sha256"], "archivePath": rec["script"]["archivePath"]},
                        "comparisonResult": rec["comparison"]["result"]})
    manifest = {
        "schemaVersion": 2, "kind": "dsh-parity-evidence-manifest", "generatedAtUtc": _now(),
        "namespace": NEW_NAMESPACE, "oldNamespaceReadOnly": OLD_NAMESPACE,
        "baseline": baseline,
        "frozenEvidenceInput": {"mode": frozen_mode, **({"fixtureExtractionVerified": True,
            **{k: ext[k] for k in ("fixtureArchivePath", "fixtureArchiveSha256", "fixtureArchiveBytes",
                                   "fixtureArchiveMemberCount", "fixtureManifestPath", "fixtureManifestSha256",
                                   "fixtureManifestFileCount")}} if frozen_mode == "verified_fixture_extraction" else {})},
        "sourceTreeFiles": source_fingerprint["files"],
        "generator": {"module": "tools.parity_evidence.receipts", "entry": "generate_evidence", "runnerSha256": RUNNER_SHA256,
                      "l8FinalRecorderSha256": FINAL_L8_RECORDER_SHA256},
        "receiptCount": len(made), "freshEquivalentCount": 63, "freshL8Count": 5,
        "freshDeterministicProbeCount": len(made), "omittedReceipts": [],
        "receipts": declared, "lineage": lineage,
        "oldNamespaceArtifacts": {"oldReceiptCount": 63, "oldRawEvidenceFrozen": True, "oldAuditPass": False,
                                   "oldNamespaceMutated": False},
        "historicalExclusions": [{
            "receiptId": "RCPT-L7-002", "namespace": OLD_NAMESPACE,
            "relativePath": "probes/l7-state-memory/receipts/RCPT-L7-002.json",
            "disposition": "excluded_superseded", "excludedFromFreshEquivalents": True,
            "supersededBy": ["RCPT-L7-008", "IVR-L7-008", "EV-L7-008"],
            "reason": "Old state-root receipt was already superseded by RCPT-L7-008 in frozen evidence; its raw frozen bytes remain untouched and it is not silently promoted to a fresh equivalent.",
        }],
        "schemaClarifications": {
            "expandedReceiptFiles": "receipts/*.json", "requiredKeys": REQUIRED_KEYS,
            "evidenceSchemaVersion": 2,
            "scopeClaims": "scopeClaimsCovered retains the actual frozen claim statement strings for every row/aspect; no empty placeholders.",
            "environment": "cwd is the actual scratch probe working directory; envWhitelist is the complete sorted list of the 13 keys actually forwarded; observed.environment records the same measured cwd/key set.",
            "predecessorRules": "Fresh equivalents of IVR-L7-004..007 explicitly supersede those old schema-flawed envelopes. Old receipts are never rewritten to repair them.",
            "freshExecutionDisclosure": "The 63 equivalents execute fresh live-surface/import/CLI probes or the retained L8 recorder against the current worktree. They are not represented as verbatim reruns of the frozen lane harnesses' full deeper scenario oracles; limitations on each receipt state scope. Original frozen evidence remains immutable historical evidence.",
        },
        "externalEvidenceProvenance": "provenance/ext-evidence.json",
        "dispositions": "dispositions.json",
        "separateEvidenceRoots": [{
            "owner": "runtime-witness", "root": "runtime-witnesses",
            "receiptIds": ["EV-RUNTIME-F01-ARMS", "EV-RUNTIME-D7-CALLS"],
            "audit": "runtime-witnesses/audit.json", "includedInTotalReceiptCount": False,
            "reason": "Runtime-witness owns a separate nested evidence root and reports its own independent audit; these files are intentionally outside this manifest's direct receipts/*.json inventory and never counted as omitted shared-root receipts.",
        }],
    }
    _atomic_json(out_dir / "manifest.json", manifest)
    apply_manifest_inventory(manifest, out_dir)
    manifest["inventoryUpdatedAtUtc"] = manifest["generatedAtUtc"]
    _atomic_json(out_dir / "manifest.json", manifest)
    audit_result = audit_receipts(out_dir)
    _atomic_json(out_dir / "audit.json", audit_result)
    return {"out": str(out_dir), "summary": {"receiptsGenerated": len(made), "freshEquivalentCount": 63,
            "freshL8Count": 5, "comparisonResults": audit_result["comparisonResults"],
            "audit_pass": audit_result["pass"], "schema_errors": audit_result["schema_errors"],
            "errorCount": len(audit_result["errors"]), "warningCount": audit_result["warningCount"],
            "archive_verify": audit_result["archiveVerification"]["archive_verify"],
            "errorCodes": sorted(set(x["code"] for x in audit_result["errors"]))}, "audit": audit_result}
