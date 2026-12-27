"""Shared helpers for parity boundary default and explicit evidence tests.

Non-test support module: no tests, fixtures or conftest dependency. Both the
default python/tests module and the explicit python/evidence real-host lane
import these helpers so fixture-mode seed/absence assertions stay single-sourced.
"""
from __future__ import annotations

import copy
import json
import os
from collections.abc import Iterable
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from tools.parity_evidence import archive, boundaries, frozen_fixture, receipts

REAL_HOST_PREREQUISITE_ERROR_PREFIX = "real installed-host parity prerequisites unavailable: "


def _path_exists(path: str | os.PathLike[str]) -> bool:
    return os.path.exists(path)


def _missing_prerequisites(
    required: Iterable[tuple[str, str | os.PathLike[str]]],
) -> list[str]:
    """Name only absent prerequisites; content/hash/execution faults must fail tests."""
    return [name for name, path in required if not _path_exists(path)]


def _require_prerequisites(
    required: Iterable[tuple[str, str | os.PathLike[str]]],
) -> None:
    """Raise RuntimeError for absent prerequisites; never skip or probe content."""
    missing = _missing_prerequisites(required)
    if missing:
        raise RuntimeError(REAL_HOST_PREREQUISITE_ERROR_PREFIX + ", ".join(missing))


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _seed_a23_links(target: Path, *, mode: str, frozen_root: Path | None = None) -> dict:
    """Seed a hermetic root with synthetic L8 link receipts and real provenance.

    The five EV-L8 receipts here are deliberately marked synthetic test fixtures:
    they exercise only the A28 -> A23 provenance linkage. They are never official
    evidence and the shared evidence root is never read or written by the tests.
    Provenance is derived by the real evidence-core builder from the verified
    audit fixture or from the genuine read-only frozen worktree (git inspected).
    """
    if mode not in ("verified_fixture_extraction", "real_read_only_worktree"):
        raise ValueError(f"invalid provenance mode: {mode!r}")
    if mode == "verified_fixture_extraction":
        frozen = frozen_fixture.materialized_fixture_root()
    else:
        if frozen_root is None:
            raise ValueError("frozen_root is required for real_read_only_worktree")
        frozen = frozen_root
        if not frozen.is_dir():
            raise ValueError(
                "frozen_root must be an existing directory for real_read_only_worktree: "
                f"{frozen}"
            )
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
