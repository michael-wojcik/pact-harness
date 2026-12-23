"""The claim matrix: every DSH capability claim bound to evidence.

P6 §1: `docs/conformance/claim-matrix.json` is the capability-claim SSOT. These
tests make the matrix falsifiable the same way the catalog tests make the tool
catalog falsifiable: the committed file is evaluated by the real evaluator against
the real adapter's claim set. The mutation controls prove the schema, rung and
witness-path bindings bite; witness parentheticals are review-audited (design §1.11).

G-54/G-60 add a second committed file: docs/conformance/witness-bindings.json,
the matrix's complete claim identity. Two surfaces, two directions on purpose.
The runtime witness evaluator is ONE-DIRECTIONAL: an entry added to a matrix row
is green at evaluation time. The committed pair is COMPLETE: the sidecar lists
exactly the matrix's witness multiset per capability AND the scalar level stamps
(rung, evidenceClass, status) per capability, so any witness addition, removal,
rewording or duplication and any level change requires the sidecar edit in the
same change. The retired v1 array-of-strings shape is a loud named failure, never
a silent fallback to an unbound claim. The sidecar is read through the module's
containment gate, so a committed symlink that escapes the checkout is a named
failure and its target is never read.

Evidence classes are A (harness-side CI), B (real headless runtime, scripted) and
C (recorded real app run with an artifact path). A class-C claim is not proof
until its artifact exists, which is why the `unproven` state exists.
"""

from __future__ import annotations
import re

import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.adapters.kimi_code import KimiCodeAdapter
from pact_harness.capabilities import Capability
from pact_harness.conformance import claims as claims_module
from pact_harness.conformance.catalog import OBSERVED_SCOPES
from pact_harness.conformance.claims import (
    CLAIM_MATRIX_RELATIVE,
    CP6_RESERVED,
    STATUSES,
    WITNESS_BINDINGS_RELATIVE,
    WITNESS_BINDINGS_SCHEMA_VERSION,
    ClaimMatrixError,
    ClaimReport,
    ClaimRow,
    WitnessBinding,
    _check_witness_bindings,
    _is_runnable_witness,
    _read_witness_bindings,
    _split_witness,
    claim_matrix_path,
    evaluate_claim_matrix,
    read_claim_matrix,
    witness_bindings_path,
)


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def declared_values() -> set[str]:
    return {capability.value for capability in DshAdapter.capabilities.capabilities}


def unsupported_doc() -> str:
    path = harness_root() / "docs" / "platforms" / "unsupported.md"
    assert path.is_file(), f"missing {path}"
    return path.read_text(encoding="utf-8")


def real_payload() -> dict:
    path = claim_matrix_path(harness_root())
    assert path.is_file(), f"missing {path}"
    return dict(read_claim_matrix(path))


def kimi_payload() -> dict:
    path = harness_root() / "docs" / "conformance" / "kimi-code-claim-matrix.json"
    assert path.is_file(), f"missing {path}"
    return dict(read_claim_matrix(path))


def kimi_unsupported_doc() -> str:
    return (harness_root() / "docs" / "platforms" / "kimi-code.md").read_text(encoding="utf-8")


def evaluate_kimi(payload: dict | None = None) -> ClaimReport:
    return evaluate_claim_matrix(
        kimi_payload() if payload is None else payload,
        declared={item.value for item in KimiCodeAdapter.capabilities.capabilities},
        repo_root=harness_root(),
        unsupported_doc=kimi_unsupported_doc(),
        adapter_id=KimiCodeAdapter.id,
        witness_bindings_relative=Path("docs/conformance/kimi-code-witness-bindings.json"),
    )


def evaluate(payload: dict) -> ClaimReport:
    return evaluate_claim_matrix(
        payload,
        declared=declared_values(),
        repo_root=harness_root(),
        unsupported_doc=unsupported_doc(),
        adapter_id=DshAdapter.id,
    )


def test_every_dsh_claim_has_a_row_with_witness_class_and_limit(tmp_path: Path) -> None:
    report = evaluate(real_payload())
    assert report.failures == (), report.failures
    claimed = [row for row in report.rows if row.status == "claimed"]
    assert claimed, "the matrix claims nothing"
    for row in claimed:
        assert row.honest_limit.strip(), f"{row.capability} has no honest limit"
        assert row.evidence_class in {"A", "B"}, (
            f"{row.capability} claims class {row.evidence_class}; a class-C claim is unproven"
        )
        assert row.witnesses, f"{row.capability} claims with no witness"

    root = harness_root()
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(tmp_path / "home"),
            "KIMI_CODE_HOME": str(tmp_path / "kimi"),
            "PACT_HOME": str(tmp_path / "state"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    host = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "adapters/kimi-code/tests", "-v"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert host.returncode == 0, host.stdout + host.stderr
    kimi = evaluate_kimi()
    assert kimi.failures == (), kimi.failures
    assert kimi.summary["claimed"] == 19
    assert kimi.summary["declared_unsupported"] == 11
    assert kimi.summary["unproven"] == 0
    for row in kimi.rows:
        assert row.honest_limit.strip(), row.capability
        assert row.rung == ("CP3" if row.status == "claimed" else "CP1")


def test_the_matrix_is_complete_over_the_enum() -> None:
    payload = real_payload()
    keys = set(payload["capabilities"])
    enum_values = {capability.value for capability in Capability}
    assert keys == enum_values, {
        "missing": sorted(enum_values - keys),
        "unknown": sorted(keys - enum_values),
    }
    report = evaluate(payload)
    assert not any(
        failure.startswith(
            ("claim_matrix_unknown_capability:", "claim_matrix_missing_capability:")
        )
        for failure in report.failures
    ), report.failures
    kimi_keys = set(kimi_payload()["capabilities"])
    assert kimi_keys == enum_values
    assert evaluate_kimi().failures == ()


def test_claimed_rows_carry_a_run_witness() -> None:
    root = harness_root()
    report = evaluate(real_payload())
    for row in report.rows:
        if row.status != "claimed":
            continue
        runnable = [entry for entry in row.witnesses if _is_runnable_witness(entry)]
        assert runnable, f"{row.capability} has no runnable test witness"
        for entry in row.witnesses:
            path, _ = _split_witness(entry)
            assert (root / path).exists(), f"{row.capability} witness is missing: {path}"
    for row in evaluate_kimi().rows:
        if row.status != "claimed":
            continue
        assert any(_is_runnable_witness(entry) for entry in row.witnesses), row.capability
        for entry in row.witnesses:
            path, _ = _split_witness(entry)
            assert (root / path).exists(), f"Kimi {row.capability} witness is missing: {path}"


def test_no_backfilled_row_exceeds_cp5() -> None:
    assert CP6_RESERVED is True
    report = evaluate(real_payload())
    for row in report.rows:
        assert row.rung != "CP6", f"{row.capability} is stamped CP6 while CP6 is reserved"
    for row in evaluate_kimi().rows:
        assert row.rung != "CP6", row.capability

    upgraded = deepcopy(real_payload())
    first = next(iter(upgraded["capabilities"]))
    upgraded["capabilities"][first]["rung"] = "CP6"
    mutated = evaluate(upgraded)
    assert any(
        "claim_matrix_invariant" in failure and "CP6" in failure
        for failure in mutated.failures
    ), mutated.failures


def test_declared_unsupported_rows_are_not_claimed_and_are_documented() -> None:
    report = evaluate(real_payload())
    declared = declared_values()
    declared_unsupported = [row for row in report.rows if row.status == "declared-unsupported"]
    assert declared_unsupported, "the seven non-claims are missing from the matrix"
    doc = unsupported_doc()
    for row in declared_unsupported:
        assert row.capability not in declared, (
            f"{row.capability} is declared-unsupported but the adapter claims it"
        )
        member = Capability(row.capability)
        assert f"Capability.{member.name}" in doc, (
            f"{row.capability} is not declared in docs/platforms/unsupported.md"
        )
    # The adapter's claimed set is covered by claimed + unproven rows: a
    # declared capability may be unproven (class-C artifact pending) without
    # violating the claimed subset (F4).
    claimed = {row.capability for row in report.rows if row.status == "claimed"}
    unproven = {row.capability for row in report.rows if row.status == "unproven"}
    assert claimed <= declared
    assert unproven <= declared
    assert claimed.isdisjoint(unproven)
    assert claimed | unproven == declared

    kimi_report = evaluate_kimi()
    kimi_declared = {item.value for item in KimiCodeAdapter.capabilities.capabilities}
    kimi_claimed = {row.capability for row in kimi_report.rows if row.status == "claimed"}
    kimi_unsupported = {
        row.capability for row in kimi_report.rows if row.status == "declared-unsupported"
    }
    assert kimi_claimed == kimi_declared
    assert kimi_claimed.isdisjoint(kimi_unsupported)
    assert len(kimi_unsupported) == 11
    for capability in kimi_unsupported:
        member = Capability(capability)
        assert f"Capability.{member.name}" in kimi_unsupported_doc()


def test_status_vocabulary_is_exactly_three() -> None:
    assert STATUSES == {"claimed", "unproven", "declared-unsupported"}
    payload = deepcopy(real_payload())
    first = next(iter(payload["capabilities"]))
    payload["capabilities"][first]["status"] = "unsupported"
    report = evaluate(payload)
    assert any(
        failure.startswith("claim_matrix_bad_enum:") and "status" in failure
        for failure in report.failures
    ), report.failures


def test_read_claim_matrix_reports_a_non_utf8_file(tmp_path: Path) -> None:
    """S1: a corrupted matrix is unreadable evidence (ClaimMatrixError), not a crash."""
    broken = tmp_path / "claim-matrix.json"
    broken.write_bytes(b'{"schemaVersion": 1, "adapter": "' + bytes([255]) + b'"}')
    with pytest.raises(ClaimMatrixError, match="unreadable"):
        read_claim_matrix(broken)


def test_a_non_utf8_declaration_target_is_a_row_failure(tmp_path: Path) -> None:
    """S1: a non-UTF-8 declaration file becomes a row failure, never a traceback."""
    from pact_harness.conformance.claims import _check_declared_by

    target = tmp_path / "bad.py"
    target.write_bytes(b"Capability.EVENT_SESSION_START  # " + bytes([255]) + bytes([10]))
    failures: list[str] = []
    _check_declared_by("event.session.start", "bad.py:1", tmp_path, failures)
    assert any("declaredBy is unreadable" in failure for failure in failures), failures


def test_a_witness_outside_the_repository_is_rejected() -> None:
    """S1: absolute paths and traversal are not evidence for this repository."""
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    for outside in ("/etc/passwd (outside the repo)", "../outside.test.js (traversal)"):
        mutated = deepcopy(payload)
        mutated["capabilities"][key]["witnesses"] = [outside]
        report = evaluate(mutated)
        assert any(
            "witnesses path escapes the repository" in failure for failure in report.failures
        ), report.failures


def test_a_declared_by_target_outside_the_repository_is_rejected() -> None:
    """S1: a declaration pointer may not escape the checkout either."""
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    for outside in ("/etc/passwd:1", "../outside.py:1"):
        mutated = deepcopy(payload)
        mutated["capabilities"][key]["declaredBy"] = outside
        report = evaluate(mutated)
        assert any(
            "declaredBy path escapes the repository" in failure for failure in report.failures
        ), report.failures


def test_the_evidence_profile_rejects_unknown_keys() -> None:
    """N2: evidenceProfile is exact-key like rows and the top level."""
    payload = deepcopy(real_payload())
    payload["evidenceProfile"]["gate"] = "merge_guard_pre"
    report = evaluate(payload)
    assert "claim_matrix_unknown_field: evidenceProfile.gate" in report.failures, report.failures


def test_the_adapter_declares_the_matrix_it_ships() -> None:
    root = harness_root()
    assert DshAdapter.claim_matrix == str(CLAIM_MATRIX_RELATIVE)
    assert (root / DshAdapter.claim_matrix).is_file()
    assert KimiCodeAdapter.claim_matrix == "docs/conformance/kimi-code-claim-matrix.json"
    assert (root / KimiCodeAdapter.claim_matrix).is_file()


def test_the_matrix_declares_the_adapter_it_is_evaluated_for() -> None:
    """N5: an evidence matrix for another adapter must not evaluate clean."""
    payload = deepcopy(real_payload())
    payload["adapter"] = "claude-code"
    report = evaluate(payload)
    assert any(
        failure.startswith("claim_matrix_adapter_id_mismatch:") for failure in report.failures
    ), report.failures


def test_a_deleted_witness_or_upgraded_rung_is_red() -> None:
    # Mutation control: deterministic proof the bindings bite (the
    # test_docs_claims.py precedent), not a matrix that merely parses.
    deleted = deepcopy(real_payload())
    claimed_key = next(
        key
        for key, row in deleted["capabilities"].items()
        if row["status"] == "claimed" and row["witnesses"]
    )
    ghost = "adapters/dsh/test/witness-that-does-not-exist.test.js"
    deleted["capabilities"][claimed_key]["witnesses"][0] = f"{ghost} (deleted witness)"
    mutated = evaluate(deleted)
    assert f"claim_matrix_witness_missing: {claimed_key} {ghost}" in mutated.failures, (
        mutated.failures
    )

    upgraded = deepcopy(real_payload())
    upgraded["capabilities"][claimed_key]["rung"] = "CP6"
    mutated = evaluate(upgraded)
    assert any(
        failure.startswith(f"claim_matrix_invariant: {claimed_key}")
        for failure in mutated.failures
    ), mutated.failures


def test_a_deleted_witness_entry_is_red(tmp_path: Path) -> None:
    """G-54/F2: deleting one witness entry is now a named failure.

    The old evaluator checked that each remaining witness path exists; an entry
    whose path exists elsewhere could be deleted and the matrix stayed green
    (P6 M1b). The committed sidecar names the entries each row must keep, so the
    omission is reported verbatim. The structural controls prove the sidecar is
    shipped evidence, not an optional file.
    """
    payload = deepcopy(real_payload())
    key = next(
        name
        for name, row in payload["capabilities"].items()
        if row["status"] == "claimed" and len(row["witnesses"]) >= 3
    )
    entry = payload["capabilities"][key]["witnesses"].pop()
    report = evaluate(payload)
    assert report.failures == (
        f"claim_matrix_bound_witness_missing: {key} {entry}",
    ), report.failures

    missing: list[str] = []
    assert _read_witness_bindings(tmp_path, missing) is None
    assert missing == [
        f"claim_matrix_bound_missing: {WITNESS_BINDINGS_RELATIVE}"
    ], missing

    known = {member.value for member in Capability}
    drifted: list[str] = []
    ghost = WitnessBinding(
        rung="CP1",
        evidence_class="A",
        status="claimed",
        witnesses=("a (b)",),
    )
    _check_witness_bindings([], {"ghost.capability": ghost}, known, drifted)
    assert drifted == [
        "claim_matrix_bound_unknown_capability: ghost.capability"
    ], drifted

    row = ClaimRow(
        capability=key,
        declared_by="",
        rung="CP3",
        evidence_class="A",
        witnesses=(entry,),
        honest_limit="x",
        status="claimed",
    )
    unbound: list[str] = []
    _check_witness_bindings([row], {}, known, unbound)
    assert unbound == [
        f"claim_matrix_bound_schema_invalid: {key}.witnesses has no binding in "
        f"{WITNESS_BINDINGS_RELATIVE}"
    ], unbound
    absent: list[str] = []
    _check_witness_bindings([row], None, known, absent)
    assert absent == [], "a missing sidecar reports once, not once per row"


def test_a_symlinked_sidecar_cannot_escape_the_checkout(tmp_path: Path) -> None:
    """S1: the sidecar read is containment-checked before it reads anything.

    git tracks symlinks, so a committed docs/conformance/witness-bindings.json
    could point outside the checkout and feed the binding out-of-tree evidence.
    The reader resolves the path through the module's containment helper first:
    an escaping sidecar reports the named failure and its target is NEVER read --
    the outside target is a directory, so a read would report "unreadable"
    instead. The committed normal sidecar still reads through the same gate.
    """
    repo = tmp_path / "repo"
    (repo / "docs" / "conformance").mkdir(parents=True)
    outside = tmp_path / "outside-bindings"
    outside.mkdir()
    link = repo / "docs" / "conformance" / "witness-bindings.json"
    try:
        link.symlink_to(outside)
    except OSError:  # pragma: no cover - platform without symlink support
        pytest.skip("symlinks are not available on this platform")

    failures: list[str] = []
    assert _read_witness_bindings(repo, failures) is None
    escaped = (
        "claim_matrix_bound_schema_invalid: witness bindings path escapes the "
        f"repository: {WITNESS_BINDINGS_RELATIVE}"
    )
    assert failures == [escaped], failures
    assert not any("unreadable" in failure for failure in failures), (
        "the escaping target must never be read"
    )

    # A normal committed sidecar still passes the same containment gate.
    assert _read_witness_bindings(harness_root(), []) is not None


def _deeply_nested_json() -> str:
    """A payload deep enough to exhaust the JSON scanner's own limit.

    The C scanner is not bounded by `sys.getrecursionlimit()` on every
    interpreter: CPython 3.12 raises RecursionError at roughly the recursion
    limit, while 3.14 parses 100k nested arrays cleanly and only overflows its
    C stack near 1M. The depth therefore takes the recursion limit as a floor
    and never drops below 1M levels (measured to raise RecursionError on 3.12,
    3.13 and 3.14). An interpreter that ever parses this iteratively makes the
    test red loudly instead of silently skipping.
    """
    depth = max(sys.getrecursionlimit() * 1_000, 1_000_000)
    return "[" * depth + "]" * depth


def test_a_pathologically_nested_file_is_a_failure_not_a_raise(tmp_path: Path) -> None:
    """Cold-11: deep nesting raises RecursionError, not JSONDecodeError.

    The sidecar docstring promises a malformed sidecar is reported, never
    raised, and the matrix reader converts unreadable evidence into
    ClaimMatrixError. Deeply nested JSON is the one malformed input whose
    json.loads failure is a RuntimeError, so both readers must catch it
    alongside JSONDecodeError and keep their documented outcomes.
    """
    repo = tmp_path / "repo"
    (repo / "docs" / "conformance").mkdir(parents=True)
    nested = _deeply_nested_json()
    (repo / "docs" / "conformance" / "witness-bindings.json").write_text(
        nested, encoding="utf-8"
    )

    failures: list[str] = []
    assert _read_witness_bindings(repo, failures) is None
    assert len(failures) == 1, failures
    assert failures[0].startswith(
        f"claim_matrix_bound_unreadable: {WITNESS_BINDINGS_RELATIVE}:"
    ), failures

    matrix = repo / "docs" / "conformance" / "claim-matrix.json"
    matrix.write_text(nested, encoding="utf-8")
    with pytest.raises(ClaimMatrixError):
        read_claim_matrix(matrix)


def _assert_committed_snapshot(payload: dict, sidecar: dict) -> None:
    """S2: the committed sidecar is the matrix's COMPLETE witness multiset.

    This is the committed review artifact, not the runtime rule. Every witnessed
    row must list exactly the sidecar's entries for that capability (multiset, so
    order is free) and the sidecar may not name an unwitnessed row: any witness
    addition, removal, rewording or duplication therefore requires the sidecar
    edit in the same change. Without that edit an added witness would be unbound
    and a later deletion of it invisible -- the P6 M1b defect returns for new
    witnesses. The runtime evaluator stays one-directional and accepts an addition
    at evaluation time; this snapshot is deliberately stricter and runs only
    against the committed pair.
    """
    assert sidecar.get("schemaVersion") == WITNESS_BINDINGS_SCHEMA_VERSION, (
        f"committed snapshot schemaVersion drifted: {sidecar.get('schemaVersion')!r}"
    )
    assert set(sidecar) == {"schemaVersion", "capabilities"}, (
        f"committed snapshot has unknown top-level keys: {sorted(sidecar)}"
    )
    bound_capabilities = sidecar["capabilities"]
    assert list(bound_capabilities) == sorted(bound_capabilities), (
        "committed capability key order is not deterministic"
    )
    capabilities = payload["capabilities"]
    witnessed = {
        key: row for key, row in capabilities.items() if row["witnesses"]
    }
    assert set(bound_capabilities) == set(witnessed), (
        "committed snapshot key set drifted: "
        f"sidecar-only={sorted(set(bound_capabilities) - set(witnessed))} "
        f"matrix-only={sorted(set(witnessed) - set(bound_capabilities))}"
    )
    for key, expected in witnessed.items():
        bound = bound_capabilities[key]
        assert set(bound) == {"rung", "evidenceClass", "status", "witnesses"}, (
            f"committed snapshot entry shape drifted on {key}: {sorted(bound)}"
        )
        actual = Counter(bound["witnesses"])
        expected_multiset = Counter(expected["witnesses"])
        assert actual == expected_multiset, (
            f"committed witness snapshot drift on {key}: "
            f"sidecar={sorted(actual.elements())} "
            f"matrix={sorted(expected_multiset.elements())}"
        )
        for field, bound_field in (
            ("rung", "rung"),
            ("evidenceClass", "evidenceClass"),
            ("status", "status"),
        ):
            assert bound[bound_field] == expected[field], (
                f"committed level snapshot drift on {key}.{bound_field}: "
                f"sidecar={bound[bound_field]!r} matrix={expected[field]!r}"
            )


def test_the_committed_sidecar_is_a_complete_witness_snapshot() -> None:
    """S2: the committed sidecar is a complete snapshot; the evaluator is not.

    Two surfaces with different directions, on purpose. The committed pair is
    COMPLETE: the sidecar equals the matrix's witness multiset per capability, so
    every witness addition or removal requires the sidecar edit in the same
    change -- otherwise an added witness would be unbound and its later deletion
    invisible (the P6 M1b defect for new witnesses). The runtime evaluator stays
    ONE-DIRECTIONAL: an added witness is green at evaluation time. Deletion RED
    and structural cases live in the mutation-control tests above.
    """
    root = harness_root()
    sidecar = json.loads(witness_bindings_path(root).read_text(encoding="utf-8"))
    payload = real_payload()
    assert sidecar["schemaVersion"] == WITNESS_BINDINGS_SCHEMA_VERSION
    assert list(sidecar["capabilities"]) == sorted(sidecar["capabilities"]), (
        "committed key order is not deterministic"
    )
    _assert_committed_snapshot(payload, sidecar)
    assert evaluate(payload).failures == (), "the committed pair must evaluate clean"
    kimi_sidecar = json.loads(
        (root / "docs" / "conformance" / "kimi-code-witness-bindings.json").read_text(
            encoding="utf-8"
        )
    )
    _assert_committed_snapshot(kimi_payload(), kimi_sidecar)
    assert evaluate_kimi().failures == (), "the committed Kimi pair must evaluate clean"

    # Runtime surface: the witness evaluator stays one-directional, so an added
    # witness is green at evaluation time (this is the runtime contract).
    addition = deepcopy(real_payload())
    added = "adapters/dsh/test/approval.test.js (an added reading of an existing path)"
    addition["capabilities"]["control.tool.veto"]["witnesses"].append(added)
    assert evaluate(addition).failures == (), (
        "the runtime evaluator must stay one-directional"
    )

    # Counter-case + honest pair: the same UNSYNCED addition reds the committed
    # snapshot, and the same addition WITH the sidecar edit is green.
    with pytest.raises(AssertionError, match="snapshot"):
        _assert_committed_snapshot(addition, sidecar)
    synced = deepcopy(sidecar)
    synced["capabilities"]["control.tool.veto"]["witnesses"] = list(
        addition["capabilities"]["control.tool.veto"]["witnesses"]
    )
    _assert_committed_snapshot(addition, synced)

    # G-60: a level stamp change is the same two-file review act. Unsynced it
    # reds the committed pair; the same change WITH the sidecar edit is green.
    stamp = deepcopy(real_payload())
    stamp["capabilities"]["control.tool.ask"]["rung"] = "CP5"
    with pytest.raises(AssertionError, match="snapshot"):
        _assert_committed_snapshot(stamp, sidecar)
    synced_stamp = deepcopy(sidecar)
    synced_stamp["capabilities"]["control.tool.ask"]["rung"] = "CP5"
    _assert_committed_snapshot(stamp, synced_stamp)


def test_the_m1b_replay_reds_on_the_row_the_record_names() -> None:
    """G-54 M1b replay: the P6 mutation that stayed green now bites.

    docs/review/p6-test-report.md:108-109 recorded M1b as "delete the W-C9-1
    witness entry (keep other witnesses)" -> 8 passed. The literal `W-C9-1`
    string no longer appears in the committed matrix (verified: `grep -c
    coexistence docs/conformance/claim-matrix.json` -> 0), so this replay
    targets the row that record names -- `control.tool.veto` -- and deletes one
    of its current witness entries. Any bound entry deletion must bite; the row
    keeps a runnable witness, so the binding is the only rule that fires.
    """
    payload = deepcopy(real_payload())
    row = payload["capabilities"]["control.tool.veto"]
    entry = next(
        witness
        for witness in row["witnesses"]
        if witness.startswith("adapters/dsh/test/approval.test.js")
    )
    row["witnesses"].remove(entry)
    assert any(_is_runnable_witness(witness) for witness in row["witnesses"]), (
        "the replay must keep a runnable witness"
    )
    report = evaluate(payload)
    assert report.failures == (
        f"claim_matrix_bound_witness_missing: control.tool.veto {entry}",
    ), report.failures


def test_declared_by_lines_name_the_capability_they_declare() -> None:
    """B1: a path that exists is not a traceable declaration; the line must name it."""
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    path, _, line = payload["capabilities"][key]["declaredBy"].rpartition(":")
    payload["capabilities"][key]["declaredBy"] = f"{path}:{int(line) + 1}"
    report = evaluate(payload)
    assert any(
        failure.startswith(f"claim_matrix_declared_by_mismatch: {key}")
        for failure in report.failures
    ), report.failures


def test_cp6_is_recordable_once_the_reservation_is_lifted(monkeypatch) -> None:
    """Design §1.6: flipping CP6_RESERVED (plus the bound stamp) makes CP6 legal."""
    monkeypatch.setattr(claims_module, "CP6_RESERVED", False)
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    payload["capabilities"][key]["rung"] = "CP6"
    # G-60: the level binding is the companion two-file edit; the CP6 flip is
    # still the whole reservation change, so the bound stamp moves with the row.
    bindings = json.loads(
        witness_bindings_path(harness_root()).read_text(encoding="utf-8")
    )["capabilities"]
    bindings[key]["rung"] = "CP6"
    reviewed = {
        name: WitnessBinding(
            rung=entry["rung"],
            evidence_class=entry["evidenceClass"],
            status=entry["status"],
            witnesses=tuple(entry["witnesses"]),
        )
        for name, entry in bindings.items()
    }
    monkeypatch.setattr(
        claims_module, "_read_witness_bindings", lambda repo_root, failures: reviewed
    )
    report = evaluate(payload)
    assert report.failures == (), report.failures


def test_the_unproven_status_is_exercised(monkeypatch) -> None:
    """The class-C state is defined and enforced, not decorative (design §1.4)."""
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    payload["capabilities"][key].update(
        {
            "status": "unproven",
            "evidenceClass": "C",
            "rung": "CP5",
            "witnesses": [],
            "honestLimit": (
                "No class-C artifact exists yet; the recorded real-app run with a "
                "screenshot is the missing artifact."
            ),
        }
    )
    # G-54: demoting a bound row withdraws its evidence, so the same reviewed
    # change removes its binding. A demotion that kept the binding is exactly the
    # silent evidence deletion the sidecar exists to catch, so the fixture models
    # the honest demotion rather than exempting unproven rows in the evaluator.
    bindings = json.loads(
        witness_bindings_path(harness_root()).read_text(encoding="utf-8")
    )
    bound_capabilities = bindings["capabilities"]
    bound_capabilities.pop(key, None)
    # The reviewed sidecar content feeds the evaluator directly: the reader's
    # own containment and file-read path is covered by the committed-pair and
    # symlink tests, not re-tested through this status fixture.
    reviewed = {
        name: WitnessBinding(
            rung=entry["rung"],
            evidence_class=entry["evidenceClass"],
            status=entry["status"],
            witnesses=tuple(entry["witnesses"]),
        )
        for name, entry in bound_capabilities.items()
    }
    monkeypatch.setattr(
        claims_module, "_read_witness_bindings", lambda repo_root, failures: reviewed
    )
    report = evaluate(payload)
    assert report.failures == (), report.failures
    assert f"claim_matrix_unproven: {key}" in report.warnings
    assert f"claim_matrix_class_c_pending: {key}" in report.warnings

    # F4: a declared capability can be unproven; claimed stays a subset of the
    # adapter declaration and claimed + unproven covers it.
    declared = declared_values()
    claimed = {row.capability for row in report.rows if row.status == "claimed"}
    unproven = {row.capability for row in report.rows if row.status == "unproven"}
    assert claimed <= declared and unproven <= declared
    assert claimed.isdisjoint(unproven)
    assert claimed | unproven == declared

    # Negative: a class-A unproven row is not an honest state.
    class_a = deepcopy(payload)
    class_a["capabilities"][key]["evidenceClass"] = "A"
    assert any(
        "unproven row must be class C" in failure
        for failure in evaluate(class_a).failures
    )

    # Negative: the honest limit must name the missing artifact.
    no_artifact = deepcopy(payload)
    no_artifact["capabilities"][key]["honestLimit"] = "Not verified yet."
    assert any(
        "must name the missing artifact" in failure
        for failure in evaluate(no_artifact).failures
    )


def test_the_scope_vocabulary_is_shared_with_the_catalog() -> None:
    """arch S2: claims.SCOPES and catalog.OBSERVED_SCOPES are one vocabulary."""
    from pact_harness.conformance.claims import SCOPES

    assert SCOPES == OBSERVED_SCOPES


def test_the_evidence_profile_matches_the_catalog_observed_block() -> None:
    """arch S2: the claim profile describes the composition the catalog observed."""
    observed = json.loads(
        (harness_root() / "adapters" / "dsh" / "lib" / "tool-catalog.json").read_text(
            encoding="utf-8"
        )
    )["observed"]
    profile = real_payload()["evidenceProfile"]
    for field in ("dshVersion", "profile", "agentPreset", "captureScope", "at"):
        assert profile.get(field) == observed.get(field), field
    kimi_observed = json.loads(
        (harness_root() / "docs" / "conformance" / "kimi-code-tool-catalog.json").read_text(
            encoding="utf-8"
        )
    )["observed"]
    kimi_profile = kimi_payload()["evidenceProfile"]
    for field in ("dshVersion", "profile", "agentPreset", "captureScope", "at"):
        assert kimi_profile.get(field) == kimi_observed.get(field), field


def test_the_level_binding_red_controls_flip() -> None:
    """G-60 R1-R5: the committed level stamps bind inflation AND demotion.

    Each mutation is legal under the status invariants (a claimed row may be
    CP3-CP6 and class A/B), so the ONLY failure it can produce is the level
    binding. Exact-set equality is the RED control; R5's status mutation
    deliberately co-fires the unproven invariants, so it asserts token presence.
    """
    cases = (
        (
            "control.tool.ask",
            "rung",
            "CP5",
            "claim_matrix_bound_rung_mismatch: control.tool.ask bound CP3 row CP5",
        ),
        (
            "control.tool.ask",
            "rung",
            "CP4",
            "claim_matrix_bound_rung_mismatch: control.tool.ask bound CP3 row CP4",
        ),
        (
            "event.agent.idle",
            "rung",
            "CP3",
            "claim_matrix_bound_rung_mismatch: event.agent.idle bound CP5 row CP3",
        ),
        (
            "event.agent.idle",
            "evidenceClass",
            "B",
            "claim_matrix_bound_class_mismatch: event.agent.idle bound A row B",
        ),
    )
    for key, field, value, expected in cases:
        payload = deepcopy(real_payload())
        payload["capabilities"][key][field] = value
        assert evaluate(payload).failures == (expected,), (key, field, payload)

    # R5: a status stamp change co-fires the status invariants; presence is the
    # contract (set equality would be brittle against those invariant messages).
    status = deepcopy(real_payload())
    status["capabilities"]["control.tool.ask"]["status"] = "unproven"
    tokens = evaluate(status).failures
    assert (
        "claim_matrix_bound_status_mismatch: control.tool.ask bound claimed row unproven"
        in tokens
    ), tokens

    # L1/L2 liveness: the unrelated invariants still bite.
    cp6 = deepcopy(real_payload())
    cp6["capabilities"]["control.tool.ask"]["rung"] = "CP6"
    assert any("rung CP6 is reserved" in failure for failure in evaluate(cp6).failures)
    class_c = deepcopy(real_payload())
    class_c["capabilities"]["event.agent.idle"]["evidenceClass"] = "C"
    assert any(
        "needs class A or B" in failure for failure in evaluate(class_c).failures
    )


def test_the_v1_sidecar_shape_is_a_loud_failure(tmp_path: Path) -> None:
    """G-60 R8: the retired v1 array shape can never pass as unbound evidence."""
    repo = tmp_path / "repo"
    (repo / "docs" / "conformance").mkdir(parents=True)
    (repo / "docs" / "conformance" / "witness-bindings.json").write_text(
        json.dumps({"control.tool.ask": ["a (b)"]}), encoding="utf-8"
    )
    failures: list[str] = []
    assert _read_witness_bindings(repo, failures) is None
    assert len(failures) == 1, failures
    assert failures[0].startswith(
        "claim_matrix_bound_schema_invalid: schemaVersion must be 2"
    ), failures
    assert "the v1 array shape is retired" in failures[0]


def test_a_v2_binding_defaulting_a_level_field_is_a_failure(tmp_path: Path) -> None:
    """G-60: a missing level stamp is a failure, never a defaulted value."""
    repo = tmp_path / "repo"
    (repo / "docs" / "conformance").mkdir(parents=True)
    (repo / "docs" / "conformance" / "witness-bindings.json").write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "capabilities": {
                    "control.tool.ask": {
                        "rung": "CP3",
                        "evidenceClass": "A",
                        "witnesses": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    failures: list[str] = []
    assert _read_witness_bindings(repo, failures) == {}
    assert any(
        "control.tool.ask.status" in failure for failure in failures
    ), failures


def test_a_witnessed_row_without_a_binding_is_named(tmp_path: Path) -> None:
    """G-60: a v2 sidecar missing a witnessed capability is a named failure."""
    repo = tmp_path / "repo"
    (repo / "docs" / "conformance").mkdir(parents=True)
    (repo / "docs" / "conformance" / "witness-bindings.json").write_text(
        json.dumps({"schemaVersion": 2, "capabilities": {}}), encoding="utf-8"
    )
    bindings = _read_witness_bindings(repo, [])
    assert bindings == {}
    row = ClaimRow(
        capability="control.tool.ask",
        declared_by="",
        rung="CP3",
        evidence_class="A",
        witnesses=("a (b)",),
        honest_limit="x",
        status="claimed",
    )
    failures: list[str] = []
    _check_witness_bindings([row], bindings, {"control.tool.ask"}, failures)
    assert failures == [
        "claim_matrix_bound_schema_invalid: control.tool.ask.witnesses has no "
        f"binding in {WITNESS_BINDINGS_RELATIVE}"
    ], failures


def test_a_float_or_bool_schema_version_is_a_loud_failure(tmp_path: Path) -> None:
    """F3: schemaVersion must be an int (not float, not bool) equal to 2."""
    repo = tmp_path / "repo"
    (repo / "docs" / "conformance").mkdir(parents=True)
    sidecar = repo / "docs" / "conformance" / "witness-bindings.json"
    for value, rendered in ((2.0, "2.0"), (True, "True")):
        sidecar.write_text(
            json.dumps({"schemaVersion": value, "capabilities": {}}), encoding="utf-8"
        )
        failures: list[str] = []
        assert _read_witness_bindings(repo, failures) is None
        assert failures == [
            "claim_matrix_bound_schema_invalid: schemaVersion must be 2 "
            f"(got {rendered}); the v1 array shape is retired"
        ], failures


def test_t03_catalog_profile_stays_dated_and_veto_count_is_scoped() -> None:
    """T-03: the static observed profile is a dated capture, never a fresh re-stamp.

    The old "2 of 14" veto sentence was present tense. It may only survive as a
    dated historical count; the current matrix is 15 rows and speaks for itself.
    """
    expected = {
        "dshVersion": "0.2.2-rc.5",
        "profile": "pact",
        "agentPreset": None,
        "captureScope": "sdk-bindings",
        "at": "2026-12-02",
    }
    catalog = json.loads(
        (harness_root() / "adapters" / "dsh" / "lib" / "tool-catalog.json").read_text(
            encoding="utf-8"
        )
    )
    payload = real_payload()
    assert catalog["observed"] == expected
    assert payload["evidenceProfile"] == expected
    assert payload["evidenceProfile"] != {**expected, "at": "2026-12-17"}

    veto = payload["capabilities"]["control.tool.veto"]["honestLimit"]
    assert "dated 2026-12-02 profile capture" in veto
    assert "current matrix has 15 rows (13 gates + 2 policies)" in veto
    assert "Proven for 2 of 14 gate/policy rows" not in veto

    page = (harness_root() / "docs" / "platforms" / "dsh.md").read_text(encoding="utf-8")
    for phrase in (
        "**Dated snapshot and scope warning.**",
        "**UNASSESSED**",
        "was not recaptured or re-stamped",
        "**dated evidence-profile label**",
    ):
        assert phrase in page, phrase


def test_d1_tool_fail_honest_limit_matches_the_actual_frame_and_frozen_verdict() -> None:
    """D1: document the real error/is_interrupt mapping without upgrading the verdict."""
    limit = real_payload()["capabilities"]["event.tool.fail"]["honestLimit"]
    for phrase in (
        "events.js toolEvent (line 212) maps an isError result to tool.error = {message, is_interrupt}",
        "message taken from error.message ?? error (or empty)",
        "is_interrupt classified from host truth: true for exec.signal?.aborted === true, error.info?.name === AbortError, or the installed bare codes ABORTED / ABORTED_BEFORE_DISPATCH",
        "an unrelated/invented TOOL_ABORTED_* string code is explicitly non-interrupt false",
        "a non-string code establishes no typed non-abort fact and remains unknown (fail-closed true in the legacy frame)",
        "legacy frame in the DSH adapter emits the hook error string only when that message is a string, plus a typed is_interrupt boolean (unknown or missing fails closed to True)",
        "pinned failure branch reads an error string and typed is_interrupt, not a DSH-native failure record",
        "frozen parity verdict for this row stays DIFFERENT_ACTIONABLE",
    ):
        assert phrase in limit, phrase
    assert "Failure is still the host's isError boolean, not a finer failure taxonomy" in limit
    assert "classified only from host abort signal" not in limit

    root = harness_root()
    events = (root / "adapters" / "dsh" / "lib" / "events.js").read_text(encoding="utf-8")
    assert "if (result.isError) {" in events
    assert "message: String(result.error?.message ?? result.error ?? '')," in events
    assert "is_interrupt: classifyToolFailureInterrupt(exec, result)," in events
    assert "if (exec?.signal?.aborted === true) return true;" in events
    assert "if (info.code === 'ABORTED' || info.code === 'ABORTED_BEFORE_DISPATCH') return true;" in events
    assert "return null;" in events

    adapter = (root / "python" / "src" / "pact_harness" / "adapters" / "dsh.py").read_text(encoding="utf-8")
    assert "if isinstance(message, str):" in adapter
    assert 'frame["error"] = message' in adapter
    assert "interrupt = error.get(\"is_interrupt\")" in adapter
    assert "interrupt if isinstance(interrupt, bool) else True" in adapter

    # Self-contained read-only oracle from the committed hash-verified frozen audit fixture.
    frozen_path = _frozen_worktree(root) / FROZEN_REPORT_JSON
    assert frozen_path.is_file(), "frozen verification fixture report must exist"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    row = next(item for item in frozen["rows"] if item["id"] == "EVT-tool.fail")
    assert row["verdict"] == "DIFFERENT_ACTIONABLE"
    assert row["claimDriftStatus"] == "DRIFT_CONFIRMED"


# ---------------------------------------------------------------------------
# A29: the new-namespace correction register (sidecar). It binds the frozen
# oracle verbatim and only cites fresh receipts/code for its final correction.

CLAIM_CORRECTIONS_RELATIVE = Path(
    "docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json"
)

FROZEN_REPORT_MD = "docs/review/dsh-behavioral-parity-2026-12-16.md"
FROZEN_REPORT_JSON = "docs/review/dsh-behavioral-parity-2026-12-16.json"


# PR #65 Part A: immutable raw R38 identities. Every archived byte stream below
# is length- and SHA-256-checked before json.loads or any other parsed trust.
# A recomputed, internally coherent rewrite embedding new hashes is not trusted.
_R38_REVIEW = "docs/review/dsh-parity-remediation-2026-12-17"
_PINNED_ARCHIVED_R38_RAW: dict[str, tuple[int, str]] = {
    f"{_R38_REVIEW}/evidence/manifest.json": (
        243645, "f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1",
    ),
    f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json": (
        404634, "794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66",
    ),
    f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json": (
        194850, "b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5",
    ),
    CLAIM_CORRECTIONS_RELATIVE.as_posix(): (
        436994, "3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905",
    ),
}


def _verify_pinned_archived_r38_bytes(relative: str, raw: bytes) -> dict:
    """Fail closed before parsing on any byte change, including coherent rewrites."""
    assert relative in _PINNED_ARCHIVED_R38_RAW, f"not a pinned archived raw artifact: {relative}"
    expected_bytes, expected_sha = _PINNED_ARCHIVED_R38_RAW[relative]
    actual_sha = hashlib.sha256(raw).hexdigest()
    assert len(raw) == expected_bytes and actual_sha == expected_sha, (
        f"archived R38 raw identity mismatch for {relative}: bytes={len(raw)} sha256={actual_sha}"
    )
    return json.loads(raw.decode("utf-8"))


def _pinned_archived_r38_json(root: Path, relative: str) -> dict:
    return _verify_pinned_archived_r38_bytes(relative, (root / relative).read_bytes())


def _correction_payload(root: Path) -> dict:
    return _pinned_archived_r38_json(root, CLAIM_CORRECTIONS_RELATIVE.as_posix())


def _frozen_worktree(root: Path) -> Path:
    """Resolve the real frozen oracle from the committed verified fixture, not a private sibling.

    materialized_fixture_root extracts the tracked gzipped audit fixture to a
    hash/mode-verified read-only temporary cache. It performs no repo writes and
    does not depend on the checkout path or a live external analysis worktree.
    """
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.parity_evidence import frozen_fixture

    return frozen_fixture.materialized_fixture_root()


def _final_fingerprint(root: Path) -> dict:
    """Read-only source fingerprint used by both receipt owners at final freeze."""
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.parity_evidence.receipts import source_tree_fingerprint

    return source_tree_fingerprint(root)


def _assert_receipt_bound(receipt: dict, payload: dict, current: dict, expected_id: str) -> None:
    """Validate fresh receipt identity and final-code binding.

    Runtime receipts carry the full source-tree fingerprint in baseline, which
    must equal both the sidecar codeBinding and the fingerprint of the current
    tree. Boundary receipts bind installed/pinned source hashes inside observed;
    their lane/rows/predicate truth is checked here and D2 eligibility is allowed
    to depend only on the runtime receipt.
    """
    assert receipt["schemaVersion"] == 2
    assert receipt["receiptId"] == expected_id
    assert receipt["comparison"]["result"] == "match", expected_id
    predicates = receipt["comparison"]["predicateResults"]
    assert predicates and all(value is True for value in predicates.values()), expected_id
    if expected_id.startswith("EV-BOUND-"):
        assert receipt["lane"] == "BOUNDARIES", expected_id
        assert receipt["rows"] and all(str(row).startswith("EXT-") for row in receipt["rows"])
        assert receipt["scopeClaimsCovered"], expected_id
        assert receipt["controls"]["positive"] and receipt["controls"]["negative"]
        return
    binding = payload["codeBinding"]
    assert binding["receiptId"] == "EV-RUNTIME-F01-ARMS"
    actual_hash = receipt["baseline"]["sourceTreeSha256"]
    assert actual_hash == binding["sourceTreeSha256"] and actual_hash == current["sha256"], (
        f"stale receipt/code hash for {expected_id}: receipt {actual_hash}, "
        f"codeBinding {binding['sourceTreeSha256']}, current {current['sha256']}"
    )
    assert receipt["baseline"]["sourceTreeFileCount"] == binding["fileCount"] == current["fileCount"]




SIDECAR_SUPERSEDED_STATUS = "superseded_historical_snapshot_not_current_pin"


def _recorded_official_snapshot(root: Path) -> dict:
    """Identify the immutable official emission recorded by its own manifest.

    This is a historical archive identity, not an expected live fingerprint:
    the live tree is still measured independently. The revision and round are
    the recorded generation's labels, never a reservation of a live round.
    """
    manifest = _pinned_archived_r38_json(root, f"{_R38_REVIEW}/evidence/manifest.json")
    receipt_rel = f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json"
    raw_receipt = (root / receipt_rel).read_bytes()
    _verify_pinned_archived_r38_bytes(receipt_rel, raw_receipt)
    return {
        "sha256": manifest["baseline"]["sourceTreeSha256"],
        "fileCount": manifest["baseline"]["sourceTreeFileCount"],
        "head": manifest["baseline"]["head"],
        "receipt_sha256": hashlib.sha256(raw_receipt).hexdigest(),
        "plan_revision": 41,
        "audit_round": "round38",
    }


def _matches_recorded_official_snapshot(payload: dict, recorded: dict | None) -> bool:
    """True only for the exact coherent recorded final generation as an archive.

    Matching an archive never confers live proof. A mutation that claims the
    latest plan/round on another fingerprint or with different bytes is not
    this recorded snapshot and is handled by the fail-closed classifier below.
    """
    if recorded is None:
        return False
    binding = payload["codeBinding"]
    audit = payload["finalEvidenceAudit"]
    expected_run = f"final-{recorded['audit_round']}-{recorded['sha256'][:8]}"
    return (
        payload["plan"] == {
            "path": "docs/plans/dsh-behavioral-parity-remediation.md",
            "revision": recorded["plan_revision"],
        }
        and audit.get("run") == expected_run
        and audit.get("planRevision") == recorded["plan_revision"]
        and audit.get("canonicalSourceTreeSha256") == recorded["sha256"]
        and binding.get("sourceTreeSha256") == recorded["sha256"]
        and binding.get("fileCount") == recorded["fileCount"]
        and binding.get("head") == recorded["head"]
        and binding.get("receiptSha256") == recorded["receipt_sha256"]
        and binding.get("verifiedAgainstCurrentFingerprint") is True
    )


def _classify_sidecar_binding(
    payload: dict,
    current: dict,
    *,
    plan_revision: int = 41,
    audit_round: str = "round38",
    recorded_official: dict | None = None,
) -> bool:
    """Return True only for an exact live binding; recorded archives never confer live proof.

    A fingerprint mismatch is historical when the artifact explicitly declares
    superseded status, identifies a self-consistent earlier final generation,
    or exactly matches the recorded archived official snapshot derived from
    the official manifest and receipt. That last archive is historical once the
    live tree differs; it is not a current proof claim and never returns True
    on a mismatch. Any other artifact claiming the latest plan revision or
    audit round fails closed: changing its hash or pin cannot turn it into an
    archive. Classification alone never confers authority; strict validation
    against the appropriate bound snapshot must still accept every field.
    """
    binding = payload["codeBinding"]
    pinned = {"sha256": binding["sourceTreeSha256"], "fileCount": binding["fileCount"]}
    if payload.get("status") == SIDECAR_SUPERSEDED_STATUS:
        return False
    if pinned == {"sha256": current["sha256"], "fileCount": current["fileCount"]}:
        return True
    if _matches_recorded_official_snapshot(payload, recorded_official):
        assert pinned != {"sha256": current["sha256"], "fileCount": current["fileCount"]}
        return False
    run = payload["finalEvidenceAudit"]["run"]
    declared = re.fullmatch(r"final-(round([0-9]+))-([0-9a-f]{8})", run)
    current_round = re.fullmatch(r"round([0-9]+)", audit_round)
    assert current_round is not None
    claims_current = payload["plan"]["revision"] == plan_revision or (
        declared is not None and declared.group(2) == current_round.group(1)
    )
    older_self_consistent = (
        declared is not None
        and payload["plan"]["revision"] < plan_revision
        and int(declared.group(2)) < int(current_round.group(1))
        and declared.group(3) == binding["sourceTreeSha256"][:8]
    )
    assert not claims_current, (
        "attempt to treat a sidecar claiming the current final generation as historical on fingerprint mismatch: "
        "exact live binding is required for a claimed-current artifact"
    )
    assert older_self_consistent, (
        "fingerprint mismatch is not a historical demotion: only explicit superseded status or a self-consistent declared earlier final generation may take history"
    )
    return False


def _assert_final_sidecar_binding(
    payload: dict,
    current: dict,
    actual_f01_sha: str,
    runtime_receipt: dict,
    *,
    plan_revision: int = 41,
    audit_round: str = "round38",
) -> None:
    """Validate a truthful final sidecar against the exact current source.

    The defaults track the current final contract. Explicit historical values
    let the in-memory regression exercise the revision-15 final branch after a
    later round becomes controlling; the strict receipt/code validator is
    always used unchanged.
    """
    binding = payload["codeBinding"]
    assert binding["receiptId"] == "EV-RUNTIME-F01-ARMS"
    assert binding["receiptSha256"] == actual_f01_sha
    assert payload["plan"] == {
        "path": "docs/plans/dsh-behavioral-parity-remediation.md",
        "revision": plan_revision,
    }
    assert binding["verifiedAgainstCurrentFingerprint"] is True
    assert payload["finalEvidenceAudit"]["run"] == f"final-{audit_round}-{current['sha256'][:8]}"
    assert binding["sourceTreeSha256"] == current["sha256"]
    assert binding["fileCount"] == current["fileCount"]
    _assert_receipt_bound(runtime_receipt, payload, current, "EV-RUNTIME-F01-ARMS")


def test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts() -> None:
    """The archived official final snapshot is bound strictly to its recorded source, never claimed live.

    The official sidecar and receipts record the audited Round-38 generation for
    its frozen source. When the live tree differs, the archive keeps only
    historical provenance: it is strictly validated against the recorded
    official manifest/receipt pin and must fail validation against the live
    tree. No fresh official parity emission for release-lane edits is claimed.
    Explicitly superseded or older snapshots retain their narrower structural
    checks. The strict binding validator is never weakened; hashes and HEAD
    are derived, not hardcoded.
    """
    root = harness_root()
    payload = _correction_payload(root)
    assert payload["schemaVersion"] == 1
    assert payload["completeness"] == "complete"
    assert payload["namespace"] == "docs/review/dsh-parity-remediation-2026-12-17/claims"
    assert (root / "docs/plans/dsh-behavioral-parity-remediation.md").read_text(encoding="utf-8").startswith(
        "# DSH Behavioral Parity Remediation Plan (Revision 41)"
    )
    assert payload["baseline"]["commit"] == "b8c3f2776ec7ab99988923bef028779da4bc566f"
    assert set(payload["closureVocabulary"]) == {
        "closed_fixed",
        "closed_verified_not_a_defect",
        "closed_documented_external_limit",
    }
    assert len(payload["closureVocabulary"]) == 3

    frozen_root = _frozen_worktree(root)
    oracle = payload["frozenOracle"]
    md_bytes = (frozen_root / FROZEN_REPORT_MD).read_bytes()
    json_bytes = (frozen_root / FROZEN_REPORT_JSON).read_bytes()
    assert hashlib.sha256(md_bytes).hexdigest() == oracle["reportMarkdown"]["sha256"]
    assert hashlib.sha256(json_bytes).hexdigest() == oracle["reportJson"]["sha256"]
    frozen = json.loads(json_bytes)
    assert oracle["verdictTotals"] == frozen["verdictTotals"]
    assert oracle["verdictsUpgraded"] == 0
    non_unknown = sum(
        count for verdict, count in frozen["verdictTotals"].items() if verdict != "UNKNOWN"
    )
    assert oracle["nonUnknownVerdicts"] == non_unknown == 122
    severity_counts = Counter(str(item["severity"]) for item in frozen["findings"])
    for severity, expected in oracle["findingsBySeverity"].items():
        assert severity_counts.get(severity, 0) == expected, severity
    by_id = {item["id"]: item for item in frozen["rows"]}

    current = _final_fingerprint(root)
    evidence = root / "docs/review/dsh-parity-remediation-2026-12-17/evidence"
    binding = payload["codeBinding"]
    assert binding["receiptId"] == "EV-RUNTIME-F01-ARMS"
    pinned = {"sha256": binding["sourceTreeSha256"], "fileCount": binding["fileCount"]}
    recorded_official = _recorded_official_snapshot(root)
    final_bound = _classify_sidecar_binding(payload, current, recorded_official=recorded_official)
    archived_final = not final_bound and _matches_recorded_official_snapshot(payload, recorded_official)
    archived_target = {"sha256": recorded_official["sha256"], "fileCount": recorded_official["fileCount"]}
    trusted_bound = final_bound or archived_final
    bound_target = current if final_bound else archived_target if archived_final else None
    final_audit_run = payload["finalEvidenceAudit"]["run"]
    actual_f01_raw = (evidence / "runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json").read_bytes()
    actual_f01_sha = hashlib.sha256(actual_f01_raw).hexdigest()
    runtime_receipt = _verify_pinned_archived_r38_bytes(
        f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json", actual_f01_raw
    )
    if final_bound:
        # Final post-emission rebind: the accepted final revision and audit
        # round, actual receipt digest and strict source binding must all agree.
        _assert_final_sidecar_binding(payload, current, actual_f01_sha, runtime_receipt)
        live_payload = payload
    elif archived_final:
        # Exact archived official bytes and record: validate all strict fields
        # against the recorded pin, and independently confirm that this same
        # archive cannot bind the changed live tree.
        assert pinned == archived_target
        assert pinned != {"sha256": current["sha256"], "fileCount": current["fileCount"]}
        assert payload["codeBinding"]["verifiedAgainstCurrentFingerprint"] is True
        _assert_final_sidecar_binding(payload, archived_target, actual_f01_sha, runtime_receipt)
        with pytest.raises(AssertionError):
            _assert_final_sidecar_binding(payload, current, actual_f01_sha, runtime_receipt)
        with pytest.raises(AssertionError, match="stale receipt/code hash"):
            _assert_receipt_bound(runtime_receipt, payload, current, "EV-RUNTIME-F01-ARMS")
        live_payload = payload
    else:
        # A fingerprint mismatch is not a demotion trigger. Only explicitly
        # superseded status, a self-consistent older declaration, or the exact
        # recorded official archive reaches this historical branch. The archive
        # case is handled strictly above; older/superseded metadata is never
        # current proof, and the official receipt must fail live binding.
        historical_round = {5: ("round3", 343), 6: ("round4", 344), 8: ("round6", 344), 9: ("round7", 344), 10: ("round8", 345), 11: ("round9", 345), 12: ("round10", 345), 13: ("round11", 345), 14: ("round12", 345), 15: ("round13", 345), 16: ("round14", 345), 17: ("round15", 345), 18: ("round16", 345), 19: ("round17", 345), 20: ("round17", 345), 21: ("round18", 345), 22: ("round19", 345), 23: ("round20", 345), 24: ("round21", 345), 25: ("round22", 345), 26: ("round23", 345), 27: ("round23", 345), 28: ("round24", 346), 29: ("round26", 346), 30: ("round27", 346), 31: ("round28", 346), 32: ("round29", 346), 33: ("round30", 346), 36: ("round33", 658), 37: ("round34", 658), 38: ("round35", 658), 39: ("round36", 660), 40: ("round37", 660)}.get(payload["plan"]["revision"])
        assert historical_round is not None and payload["plan"]["path"] == "docs/plans/dsh-behavioral-parity-remediation.md"
        round_name, expected_files = historical_round
        assert final_audit_run in {
            f"final-{round_name}-{binding['sourceTreeSha256'][:8]}",
            f"final-round25-{binding['sourceTreeSha256'][:8]}",
        }
        assert pinned["sha256"] != current["sha256"]
        assert binding["fileCount"] == expected_files
        assert runtime_receipt["schemaVersion"] == 2 and runtime_receipt["receiptId"] == "EV-RUNTIME-F01-ARMS"
        assert runtime_receipt["comparison"]["result"] == "match"
        assert len(runtime_receipt["comparison"]["predicateResults"]) == 801
        assert all(value is True for value in runtime_receipt["comparison"]["predicateResults"].values())
        actual_pin = (
            runtime_receipt["baseline"]["sourceTreeSha256"],
            runtime_receipt["baseline"]["sourceTreeFileCount"],
        )
        assert actual_pin != (current["sha256"], current["fileCount"])
        if actual_pin == (pinned["sha256"], pinned["fileCount"]):
            # A rebound older snapshot that still matches official artifacts.
            assert actual_f01_sha == binding["receiptSha256"]
        else:
            # Actual official evidence may be a newer emission than this
            # historical sidecar; both pins still must differ from dirty live.
            assert actual_pin != (pinned["sha256"], pinned["fileCount"])
            # The recorded flag describes the snapshot at its own emission;
            # it is not evidence of current binding (strict validator must fail).
            assert isinstance(binding["verifiedAgainstCurrentFingerprint"], bool)
        with pytest.raises(AssertionError, match="stale receipt/code hash"):
            _assert_receipt_bound(runtime_receipt, payload, current, "EV-RUNTIME-F01-ARMS")
    assert len(runtime_receipt["comparison"]["predicateResults"]) == 801

    corrections = payload["corrections"]
    ids = [item["id"] for item in corrections]
    assert ids == ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"]
    # The fresh Round-17/Round-17c/d F05 contract has 18 predicates (two
    # positive attribution controls). A superseded Round-16 sidecar pinned on
    # disk truthfully records its own historical 16; recognize that only in
    # the non-final historical branch, never by weakening receipt validation.
    actual_predicate_counts = {
        "EV-RUNTIME-F01-ARMS": 801,
        "EV-RUNTIME-D7-CALLS": 209,
        "EV-BOUND-F05": 18,
        "EV-BOUND-D08": 11,
    }
    for correction in corrections:
        assert correction["status"] in payload["closureVocabulary"]
        assert correction["verdictChanged"] is False
        assert correction["finding"] and correction["honestScope"]
        assert correction["frozenRows"], correction["id"]
        for frozen_row in correction["frozenRows"]:
            actual = by_id[frozen_row["id"]]
            assert frozen_row["verdict"] == actual["verdict"], frozen_row["id"]
            assert frozen_row["verdict"] == correction["frozenVerdict"]
            if "claimDriftStatus" in frozen_row:
                assert frozen_row["claimDriftStatus"] == actual["claimDriftStatus"]
        for changed in correction["changedFiles"]:
            assert (root / changed).is_file(), changed
        for code_ref in correction["codeRefs"]:
            code_path = code_ref.split(":", 1)[0]
            assert (root / code_path).is_file(), code_ref
        for named_test in correction["tests"]:
            relative, separator, function = named_test.partition("::")
            assert separator and function.startswith("test_")
            assert f"def {function}(" in (root / relative).read_text(encoding="utf-8"), named_test
        for historical_ref in correction["historicalReceipts"]:
            # These four legacy citations are historical frozen-probe metadata.
            # The committed verified audit fixture is a selected subset for
            # oracle/capability consumers, not the full analysis tree, so do not
            # assume an unselected probe path exists in a clean checkout. Pin
            # each citation's exact identity/path and explicitly non-fresh,
            # non-final-code-bound classification instead; current receipts are
            # verified separately by _assert_receipt_bound below.
            expected_historical_refs = {
                ("D3", "RCPT-L3-006"): "docs/review/dsh-behavioral-parity-2026-12-16/probes/l3-gates-file-shell/lane-findings.json",
                ("D4", "RCPT-L3-007"): "docs/review/dsh-behavioral-parity-2026-12-16/probes/l3-gates-file-shell/lane-findings.json",
                ("D5", "RCPT-L4-002"): "docs/review/dsh-behavioral-parity-2026-12-16/probes/l4-gates-coordination/receipts/RCPT-L4-002.json",
                ("D6", "RCPT-L4-004"): "docs/review/dsh-behavioral-parity-2026-12-16/probes/l4-gates-coordination/receipts/RCPT-L4-004.json",
            }
            assert set(historical_ref) == {"id", "path", "fresh", "finalCodeBound", "role"}
            assert historical_ref["fresh"] is False and historical_ref["finalCodeBound"] is False
            assert historical_ref["role"].startswith("Historical frozen ")
            assert (correction["id"], historical_ref["id"]) in expected_historical_refs
            assert historical_ref["path"] == expected_historical_refs[(correction["id"], historical_ref["id"])]
            if (frozen_root / historical_ref["path"]).is_file():
                # Selected fixture members are verified regular bytes by extraction.
                assert not (frozen_root / historical_ref["path"]).is_symlink()
            # Those citations are never current proof regardless of archive subset.
            assert not any(r["id"] == historical_ref["id"] for r in correction["receipts"])
        for receipt_ref in correction["receipts"]:
            assert receipt_ref["fresh"] is True and receipt_ref["finalCodeBound"] is True
            receipt_path = root / receipt_ref["path"]
            assert receipt_path.is_file(), str(receipt_path)
            receipt_rel = receipt_path.relative_to(root).as_posix()
            if receipt_rel in _PINNED_ARCHIVED_R38_RAW:
                receipt = _verify_pinned_archived_r38_bytes(receipt_rel, receipt_path.read_bytes())
            else:
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            # Every cited receipt actually binds to the exact frozen source through
            # the strict validator once the official final sidecar is current.
            # A superseded historical receipt is structurally checked here but
            # never treated as current proof (runtime stale binding fails above).
            if trusted_bound:
                assert bound_target is not None
                _assert_receipt_bound(receipt, live_payload, bound_target, receipt_ref["id"])
            else:
                assert receipt["schemaVersion"] == 2 and receipt["receiptId"] == receipt_ref["id"]
                assert receipt["comparison"]["result"] == "match"
                assert all(value is True for value in receipt["comparison"]["predicateResults"].values())
            assert len(receipt["comparison"]["predicateResults"]) == actual_predicate_counts[receipt_ref["id"]]
            if not final_bound and receipt_ref["id"] == "EV-BOUND-F05" and payload["plan"]["revision"] <= 18:
                assert receipt_ref["predicates"] == 16
            if trusted_bound:
                assert hashlib.sha256(receipt_path.read_bytes()).hexdigest() == receipt_ref["sha256"]
                if "predicates" in receipt_ref:
                    assert receipt_ref["predicates"] == len(receipt["comparison"]["predicateResults"])

    by_correction = {item["id"]: item for item in corrections}
    assert len(by_correction["D2"]["receipts"]) >= 1
    assert len(by_correction["D7"]["receipts"]) >= 1
    assert len(by_correction["D8"]["receipts"]) >= 1
    assert by_correction["D2"]["receipts"][0]["id"] == "EV-RUNTIME-F01-ARMS"
    assert by_correction["D7"]["receipts"][0]["id"] == "EV-RUNTIME-D7-CALLS"
    assert any(ref["id"] == "EV-BOUND-F05" for ref in by_correction["D7"]["receipts"])
    assert any(ref["id"] == "EV-BOUND-D08" for ref in by_correction["D8"]["receipts"])

    # Actual official artifacts on disk: recorded measured final truth. A live
    # exact binding is validated against current; a recorded archive validates
    # its exact frozen bytes and pin while remaining ineligible as live proof.
    final_audit = payload["finalEvidenceAudit"]
    assert final_audit["evidenceRoot"] == "docs/review/dsh-parity-remediation-2026-12-17/evidence"
    artifacts = {
        "manifest": final_audit["manifest"],
        "audit": final_audit["audit"],
        "runtimeWitnessAudit": final_audit["runtimeWitnessAudit"],
        "dispositions": final_audit["dispositions"],
        "provenance": final_audit["provenance"],
    }
    for key, artifact in artifacts.items():
        raw = (root / artifact["path"]).read_bytes()
        if trusted_bound:
            assert hashlib.sha256(raw).hexdigest() == artifact["sha256"], key
            assert len(raw) == artifact["bytes"], key
        else:
            assert len(raw) > 0, key

    manifest = _pinned_archived_r38_json(root, f"{_R38_REVIEW}/evidence/manifest.json")
    if final_bound:
        assert manifest["baseline"]["sourceTreeSha256"] == current["sha256"]
        assert manifest["baseline"]["sourceTreeFileCount"] == current["fileCount"]
        assert final_audit["canonicalSourceTreeSha256"] == current["sha256"]
        assert manifest["baseline"]["head"] == binding["head"]
    elif archived_final:
        assert manifest["baseline"]["sourceTreeSha256"] == archived_target["sha256"]
        assert manifest["baseline"]["sourceTreeFileCount"] == archived_target["fileCount"]
        assert manifest["baseline"]["head"] == binding["head"] == recorded_official["head"]
        assert final_audit["canonicalSourceTreeSha256"] == archived_target["sha256"]
        assert (archived_target["sha256"], archived_target["fileCount"]) != (current["sha256"], current["fileCount"])
    else:
        manifest_pin = (
            manifest["baseline"]["sourceTreeSha256"],
            manifest["baseline"]["sourceTreeFileCount"],
        )
        assert manifest_pin != (current["sha256"], current["fileCount"])
        assert final_audit["canonicalSourceTreeSha256"] == pinned["sha256"]
        if manifest_pin == (pinned["sha256"], pinned["fileCount"]):
            assert manifest["baseline"]["head"] == binding["head"]
        else:
            # The official emission on disk can be newer than the last rebound
            # historical sidecar; neither is promoted to live dirty eligibility.
            assert manifest_pin != (pinned["sha256"], pinned["fileCount"])
    assert manifest["receiptCount"] == 68
    assert manifest["freshEquivalentCount"] == 63 and manifest["freshL8Count"] == 5
    assert manifest["ownedReceiptCount"] == 68 and manifest["additiveReceiptCount"] == 7
    assert manifest["totalReceiptCount"] == len(manifest["receiptInventory"]["entries"]) == 75
    declared = manifest["receipts"]
    assert len(declared) == 68
    assert Counter(item["comparisonResult"] for item in declared.values()) == {
        "match": 67,
        "divergence": 1,
    }
    assert declared["EV-L8-016"]["comparisonResult"] == "divergence"
    for receipt_id, item in declared.items():
        raw = (evidence / item["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item["sha256"], receipt_id
        assert len(raw) == item["bytes"], receipt_id

    audit = json.loads((evidence / "audit.json").read_text(encoding="utf-8"))
    assert audit["pass"] is True and audit["audit_pass"] is True
    assert audit["schema_errors"] == 0 and audit["errors"] == []
    assert audit["receiptsAudited"] == 75
    assert audit["comparisonResults"] == {"match": 74, "divergence": 1}
    runtime_audit = json.loads((evidence / "runtime-witnesses/audit.json").read_text(encoding="utf-8"))
    assert runtime_audit["pass"] is True and runtime_audit["schema_errors"] == 0
    assert runtime_audit["receiptsAudited"] == 2
    assert runtime_audit["comparisonResults"] == {"match": 2}
    dispositions = json.loads((evidence / "dispositions.json").read_text(encoding="utf-8"))
    assert dispositions["summary"]["allClosed"] is True
    assert dispositions["summary"]["findingsTotal"] == dispositions["summary"]["closed"] == 4
    assert dispositions["summary"]["closed_verified_not_a_defect"] == 4
    assert dispositions["verdictsChanged"] is False and dispositions["verdict_dependency_count"] == 0
    provenance = json.loads((evidence / "provenance/ext-evidence.json").read_text(encoding="utf-8"))
    assert provenance["oldVerdictsUpgraded"] == 0
    assert provenance["affectedOldRowCount"] == 5
    assert provenance["frozen_unchanged"] is True
    assert provenance["externalEvidenceClosure"] == "closed_documented_external_limit"
    if trusted_bound:
        assert final_audit["manifest"]["ownedReceiptCount"] == 68
        assert final_audit["manifest"]["additiveReceiptCount"] == 7
        assert final_audit["manifest"]["totalReceiptCount"] == 75
        assert final_audit["audit"]["pass"] is True and final_audit["audit"]["schema_errors"] == 0
        assert final_audit["runtimeWitnessAudit"]["pass"] is True
        assert final_audit["dispositions"]["allClosed"] is True
        assert final_audit["dispositions"]["closedVerifiedNotADefect"] == 4
        assert final_audit["provenance"]["frozenUnchanged"] is True

    # L8 fresh-equivalent truth: exactly one bounded measured divergence. The
    # frozen recorder bytes are executed and retained raw; only the receipt's
    # top-level summary states the measured failure detail, without a pass claim.
    l8 = json.loads((evidence / "receipts/EV-L8-016.json").read_text(encoding="utf-8"))
    assert l8["schemaVersion"] == 2 and l8["receiptId"] == "EV-L8-016" and l8["lane"] == "L8"
    assert l8["comparison"]["result"] == "divergence"
    assert l8["comparison"]["predicateResults"] == {
        "recorderAllChecksPassed": False,
        "recorderCommandExitedZero": False,
    }
    l8_summary = l8["comparison"]["summary"]
    assert "reported divergence (exit 1): 30 of 32 checks passed" in l8_summary
    assert "failed checks: create-aliases, update-claim-aliases-and-drops-unapplied" in l8_summary
    assert "Raw recorder result and outputs are preserved without normalization" in l8_summary
    assert l8["commands"][0]["exitCode"] == 1
    assert l8["rawArtifacts"], "the raw frozen recorder outputs must be retained"
    for artifact in l8["rawArtifacts"]:
        raw = (evidence / artifact["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == artifact["sha256"], artifact["path"]
        assert len(raw) == artifact["bytes"], artifact["path"]
    stdout_artifacts = [a for a in l8["rawArtifacts"] if a["path"].endswith("recorder-stdout.txt")]
    assert len(stdout_artifacts) == 1
    raw_stdout = (evidence / stdout_artifacts[0]["path"]).read_text(encoding="utf-8")
    assert "create-aliases" in raw_stdout and "update-claim-aliases-and-drops-unapplied" in raw_stdout
    assert raw_stdout != l8_summary


def test_stale_receipt_or_code_hash_cannot_keep_eligibility() -> None:
    """Receipt binds only to its exact bound source; stale, predecessor, zero, forged, mutated or count-mismatched tuples fail closed.

    The actual recorded official archive is first validated strictly against
    its own recorded pin and then shown to fail against the changed live tree.
    The same in-memory negative mutations are exercised against that bound
    target so archive validation does not weaken receipt identity checks.
    """
    root = harness_root()
    payload = _correction_payload(root)
    current = _final_fingerprint(root)
    receipt_path = root / "docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json"
    real = _verify_pinned_archived_r38_bytes(
        f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json", receipt_path.read_bytes()
    )
    binding = payload["codeBinding"]
    sidecar_bound_current = (binding["sourceTreeSha256"], binding["fileCount"]) == (current["sha256"], current["fileCount"])
    recorded_official = _recorded_official_snapshot(root)
    archived_final = not sidecar_bound_current and _matches_recorded_official_snapshot(payload, recorded_official)
    if sidecar_bound_current:
        assert real["baseline"]["sourceTreeSha256"] == current["sha256"]
        assert real["baseline"]["sourceTreeFileCount"] == current["fileCount"]
        live_payload = payload
        _assert_receipt_bound(real, live_payload, current, "EV-RUNTIME-F01-ARMS")
        bound = current
    elif archived_final:
        bound = {"sha256": recorded_official["sha256"], "fileCount": recorded_official["fileCount"]}
        assert (real["baseline"]["sourceTreeSha256"], real["baseline"]["sourceTreeFileCount"]) == (bound["sha256"], bound["fileCount"])
        assert bound != {"sha256": current["sha256"], "fileCount": current["fileCount"]}
        _assert_receipt_bound(real, payload, bound, "EV-RUNTIME-F01-ARMS")
        with pytest.raises(AssertionError, match="stale receipt/code hash"):
            _assert_receipt_bound(real, payload, current, "EV-RUNTIME-F01-ARMS")
        live_payload = payload
    else:
        # Before official Round-7 emission/rebind, the superseded pinned
        # historical receipt retains its own shape but cannot bind live source.
        assert real["schemaVersion"] == 2 and real["receiptId"] == "EV-RUNTIME-F01-ARMS"
        assert real["comparison"]["result"] == "match" and len(real["comparison"]["predicateResults"]) == 801
        assert all(value is True for value in real["comparison"]["predicateResults"].values())
        actual_pin = (real["baseline"]["sourceTreeSha256"], real["baseline"]["sourceTreeFileCount"])
        pinned_pin = (binding["sourceTreeSha256"], binding["fileCount"])
        assert actual_pin != (current["sha256"], current["fileCount"])
        assert pinned_pin != (current["sha256"], current["fileCount"])
        if actual_pin == pinned_pin:
            # Historical sidecar matches its own still-present older receipt.
            assert hashlib.sha256(receipt_path.read_bytes()).hexdigest() == binding["receiptSha256"]
        else:
            # The on-disk official receipt can be newer than the historical
            # sidecar. Neither may bind the dirty live tree; strict validation
            # must reject both stale claims through the unchanged validator.
            assert actual_pin != pinned_pin
            assert hashlib.sha256(receipt_path.read_bytes()).hexdigest() != binding["receiptSha256"]
        with pytest.raises(AssertionError, match="stale receipt/code hash"):
            _assert_receipt_bound(real, payload, current, "EV-RUNTIME-F01-ARMS")
        return
    _assert_receipt_bound(real, live_payload, bound, "EV-RUNTIME-F01-ARMS")

    # In-memory mutated negatives derived dynamically from the validated bound tuple.
    bound_sha = bound["sha256"]
    predecessor_sha = ("0" if bound_sha[0] != "0" else "1") + bound_sha[1:]
    stale = deepcopy(real)
    stale["baseline"]["sourceTreeSha256"] = predecessor_sha
    stale["baseline"]["sourceTreeFileCount"] = max(0, bound["fileCount"] - 1)
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_receipt_bound(stale, live_payload, bound, "EV-RUNTIME-F01-ARMS")
    zero = deepcopy(real)
    zero["baseline"]["sourceTreeSha256"] = "0" * 64
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_receipt_bound(zero, live_payload, bound, "EV-RUNTIME-F01-ARMS")
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_receipt_bound(zero, live_payload, {"sha256": "0" * 64, "fileCount": bound["fileCount"]}, "EV-RUNTIME-F01-ARMS")
    forged_binding = deepcopy(live_payload)
    forged_binding["codeBinding"]["sourceTreeSha256"] = "0" * 64
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_receipt_bound(real, forged_binding, bound, "EV-RUNTIME-F01-ARMS")
    mutated_code = {**bound, "sha256": "f" * 64}
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_receipt_bound(real, live_payload, mutated_code, "EV-RUNTIME-F01-ARMS")
    wrong_count = deepcopy(real)
    wrong_count["baseline"]["sourceTreeFileCount"] = bound["fileCount"] + 1
    with pytest.raises(AssertionError):
        _assert_receipt_bound(wrong_count, live_payload, bound, "EV-RUNTIME-F01-ARMS")
    if not sidecar_bound_current:
        # The archived official tuple is historical and differs from live.
        historical_only = {"sha256": payload["codeBinding"]["sourceTreeSha256"], "fileCount": payload["codeBinding"]["fileCount"]}
        assert historical_only == bound
        assert historical_only != {"sha256": current["sha256"], "fileCount": current["fileCount"]}
    if archived_final:
        assert not sidecar_bound_current
        assert bound != current


def test_final_sidecar_rev15_metadata_is_accepted_in_memory_with_strict_bindings() -> None:
    """Regression for the P1 final-bound contract mismatch (F-R13-SEC-01).

    Round-36 maintenance candidate controls with plan revision 39 and audit
    round 36; the Round-35, Round-34, Round-33, Round-32, Round-31, Round-30
    and Round-29 official snapshots remain historical provenance, and explicit
    historical arguments keep the superseded Round-13 contract
    (revision 15, audit run final-round13-) regression-checked. The candidate
    here is only an in-memory copy; the excluded sidecar and official receipts
    are never modified. Passing the genuine on-disk receipt through the same
    strict validator checks both bindings while revision/hash/run/source
    mismatches still fail closed for the current defaults.
    """
    root = harness_root()
    runtime_rel = Path("docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json")
    actual_raw = (root / runtime_rel).read_bytes()
    actual_sha = hashlib.sha256(actual_raw).hexdigest()
    runtime_receipt = _verify_pinned_archived_r38_bytes(runtime_rel.as_posix(), actual_raw)
    current = {
        "sha256": runtime_receipt["baseline"]["sourceTreeSha256"],
        "fileCount": runtime_receipt["baseline"]["sourceTreeFileCount"],
    }
    candidate = deepcopy(_correction_payload(root))
    candidate["plan"] = {"path": "docs/plans/dsh-behavioral-parity-remediation.md", "revision": 15}
    candidate["finalEvidenceAudit"]["run"] = f"final-round13-{current['sha256'][:8]}"
    candidate["codeBinding"].update(
        receiptId="EV-RUNTIME-F01-ARMS",
        receiptSha256=actual_sha,
        sourceTreeSha256=current["sha256"],
        fileCount=current["fileCount"],
        verifiedAgainstCurrentFingerprint=True,
    )
    _assert_final_sidecar_binding(
        candidate,
        current,
        actual_sha,
        runtime_receipt,
        plan_revision=15,
        audit_round="round13",
    )

    # Current contract defaults must track Revision 41 / Round-38. This is a
    # genuinely shaped in-memory candidate bound to the actual on-disk receipt;
    # it never claims that receipt is the final Round-38 official emission.
    current_candidate = deepcopy(candidate)
    current_candidate["plan"]["revision"] = 41
    current_candidate["finalEvidenceAudit"]["run"] = f"final-round38-{current['sha256'][:8]}"
    _assert_final_sidecar_binding(current_candidate, current, actual_sha, runtime_receipt)
    expected_r38 = deepcopy(current_candidate)
    expected_r38["finalEvidenceAudit"]["planRevision"] = 41
    _assert_final_sidecar_binding(expected_r38, current, actual_sha, runtime_receipt)
    old_default = deepcopy(current_candidate)
    old_default["plan"]["revision"] = 40
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(old_default, current, actual_sha, runtime_receipt)

    wrong_revision = deepcopy(candidate)
    wrong_revision["plan"]["revision"] = 14
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(wrong_revision, current, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")
    wrong_path = deepcopy(candidate)
    wrong_path["plan"]["path"] = "docs/plans/other.md"
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(wrong_path, current, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")
    wrong_run = deepcopy(candidate)
    wrong_run["finalEvidenceAudit"]["run"] = f"final-round12-{current['sha256'][:8]}"
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(wrong_run, current, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")
    wrong_digest = deepcopy(candidate)
    wrong_digest["codeBinding"]["receiptSha256"] = "0" * 64
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(wrong_digest, current, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")
    wrong_flag = deepcopy(candidate)
    wrong_flag["codeBinding"]["verifiedAgainstCurrentFingerprint"] = False
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(wrong_flag, current, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")
    wrong_count = deepcopy(candidate)
    wrong_count["codeBinding"]["fileCount"] = current["fileCount"] + 1
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(wrong_count, current, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")
    stale_receipt = deepcopy(runtime_receipt)
    stale_receipt["baseline"]["sourceTreeSha256"] = "0" * 64
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_final_sidecar_binding(candidate, current, actual_sha, stale_receipt, plan_revision=15, audit_round="round13")
    wrong_source = {**current, "sha256": "f" * 64}
    wrong_source_candidate = deepcopy(candidate)
    wrong_source_candidate["codeBinding"]["sourceTreeSha256"] = wrong_source["sha256"]
    wrong_source_candidate["finalEvidenceAudit"]["run"] = f"final-round13-{wrong_source['sha256'][:8]}"
    with pytest.raises(AssertionError, match="stale receipt/code hash"):
        _assert_final_sidecar_binding(wrong_source_candidate, wrong_source, actual_sha, runtime_receipt, plan_revision=15, audit_round="round13")


def test_claimed_current_sidecar_mismatch_is_never_demoted_historical() -> None:
    """F-TR25-03: a current-claiming mismatch fails closed unless it exactly matches the recorded official archive.

    Default classification has no archive trust anchor, so synthetic controls
    keep rejecting claimed-current mutation. Passing the explicitly recorded
    official snapshot recognizes only the exact coherent archive as historical;
    any alteration still fails closed.
    """
    root = harness_root()
    # Derive an explicitly in-memory synthetic older declaration (Revision 28,
    # Round 25, self-consistent run suffix) solely to exercise history
    # classification; it makes no claim about which generation is on disk.
    old_payload = deepcopy(_correction_payload(root))
    binding = old_payload["codeBinding"]
    pinned = {"sha256": binding["sourceTreeSha256"], "fileCount": binding["fileCount"]}
    mismatched = {"sha256": ("0" if pinned["sha256"][0] != "0" else "1") + pinned["sha256"][1:], "fileCount": pinned["fileCount"]}
    old_payload["plan"]["revision"] = 28
    old_payload["finalEvidenceAudit"]["planRevision"] = 28
    old_payload["finalEvidenceAudit"]["run"] = f"final-round25-{pinned['sha256'][:8]}"
    # Like an accepted older snapshot it has no status field, but it declares
    # an older revision/round whose run suffix equals its own pin, so it may
    # take only historical checks, never proof.
    assert old_payload.get("status") is None
    assert _classify_sidecar_binding(old_payload, mismatched) is False
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(old_payload, mismatched, binding["receiptSha256"], {"baseline": {"sourceTreeSha256": mismatched["sha256"], "sourceTreeFileCount": mismatched["fileCount"]}})
    # A payload claiming the current final plan revision and round with a pinned
    # fingerprint disagreeing with live source must fail closed, never history.
    claimed_current = deepcopy(old_payload)
    claimed_current["plan"]["revision"] = 41
    claimed_current["finalEvidenceAudit"]["planRevision"] = 41
    claimed_current["finalEvidenceAudit"]["run"] = f"final-round38-{pinned['sha256'][:8]}"
    with pytest.raises(AssertionError, match="attempt to treat a sidecar claiming the current final generation as historical"):
        _classify_sidecar_binding(claimed_current, mismatched)
    # Derive an explicitly synthetic current declaration from the on-disk
    # artifact shape, without claiming that the artifact itself is current.
    # Against its own exact declared pin it classifies True; against the
    # mismatched live fingerprint it must raise as claimed-current, never be
    # demoted to history.
    on_disk = _correction_payload(root)
    on_disk_pin = {
        "sha256": on_disk["codeBinding"]["sourceTreeSha256"],
        "fileCount": on_disk["codeBinding"]["fileCount"],
    }
    assert on_disk.get("status") is None
    recorded_official = _recorded_official_snapshot(root)
    assert _classify_sidecar_binding(on_disk, on_disk_pin) is True
    # Without a supplied archive trust anchor a mismatched latest-generation
    # declaration remains fail-closed. With the actual recorded manifest as
    # anchor this exact on-disk archive is historical and not live proof.
    with pytest.raises(AssertionError, match="attempt to treat a sidecar claiming the current final generation as historical"):
        _classify_sidecar_binding(on_disk, mismatched)
    assert _classify_sidecar_binding(on_disk, mismatched, recorded_official=recorded_official) is False
    for field, value in (
        ("receiptSha256", "0" * 64),
        ("head", "f" * 40),
        ("fileCount", on_disk_pin["fileCount"] + 1),
        ("verifiedAgainstCurrentFingerprint", False),
    ):
        altered = deepcopy(on_disk)
        altered["codeBinding"][field] = value
        with pytest.raises(AssertionError):
            _classify_sidecar_binding(altered, mismatched, recorded_official=recorded_official)
    altered = deepcopy(on_disk)
    altered["finalEvidenceAudit"]["canonicalSourceTreeSha256"] = mismatched["sha256"]
    with pytest.raises(AssertionError):
        _classify_sidecar_binding(altered, mismatched, recorded_official=recorded_official)
    altered = deepcopy(on_disk)
    altered["plan"]["revision"] = 40
    with pytest.raises(AssertionError):
        _classify_sidecar_binding(altered, mismatched, recorded_official=recorded_official)
    synthetic_current = deepcopy(on_disk)
    synthetic_current["plan"]["revision"] = 41
    synthetic_current["finalEvidenceAudit"]["planRevision"] = 41
    synthetic_current["finalEvidenceAudit"]["run"] = f"final-round38-{on_disk_pin['sha256'][:8]}"
    assert _classify_sidecar_binding(synthetic_current, on_disk_pin) is True
    with pytest.raises(AssertionError, match="attempt to treat a sidecar claiming the current final generation as historical"):
        _classify_sidecar_binding(synthetic_current, mismatched)
    # Clearly synthetic classification fixture, never an on-disk artifact claim:
    # a self-consistent prior R29 declaration (Revision 32, Round 29, its own
    # pinned suffix) may take only historical checks after a mismatch.
    synthetic_older = deepcopy(on_disk)
    synthetic_older["plan"]["revision"] = 32
    synthetic_older["finalEvidenceAudit"]["planRevision"] = 32
    synthetic_older["finalEvidenceAudit"]["run"] = f"final-round29-{on_disk_pin['sha256'][:8]}"
    assert synthetic_older.get("status") is None
    assert _classify_sidecar_binding(synthetic_older, mismatched) is False
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(synthetic_older, mismatched, binding["receiptSha256"], {"baseline": {"sourceTreeSha256": mismatched["sha256"], "sourceTreeFileCount": mismatched["fileCount"]}})
    # An exact live-bound current declaration classifies True, but still fails closed on any mismatch.
    exact_live = deepcopy(claimed_current)
    live = _final_fingerprint(root)
    exact_live["codeBinding"]["sourceTreeSha256"] = live["sha256"]
    exact_live["codeBinding"]["fileCount"] = live["fileCount"]
    exact_live["finalEvidenceAudit"]["run"] = f"final-round38-{live['sha256'][:8]}"
    assert _classify_sidecar_binding(exact_live, live) is True
    with pytest.raises(AssertionError, match="attempt to treat a sidecar claiming the current final generation as historical"):
        _classify_sidecar_binding(exact_live, mismatched)
    # Claiming only the current round requires exact live binding too.
    round_only = deepcopy(old_payload)
    round_only["finalEvidenceAudit"]["run"] = f"final-round38-{pinned['sha256'][:8]}"
    with pytest.raises(AssertionError, match="attempt to treat a sidecar claiming the current final generation as historical"):
        _classify_sidecar_binding(round_only, mismatched)
    # A mismatched run suffix makes the older declaration incoherent.
    bad_history = deepcopy(old_payload)
    bad_history["finalEvidenceAudit"]["run"] = "final-round25-00000000"
    with pytest.raises(AssertionError, match="fingerprint mismatch is not a historical demotion"):
        _classify_sidecar_binding(bad_history, mismatched)
    # Only an artifact explicitly declaring superseded status is unconditionally
    # historical; it still receives no current authority from classification.
    explicit = deepcopy(old_payload)
    explicit["status"] = SIDECAR_SUPERSEDED_STATUS
    assert _classify_sidecar_binding(explicit, mismatched) is False
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(explicit, mismatched, binding["receiptSha256"], {"baseline": {"sourceTreeSha256": mismatched["sha256"], "sourceTreeFileCount": mismatched["fileCount"]}})
    explicit_current = deepcopy(claimed_current)
    explicit_current["status"] = SIDECAR_SUPERSEDED_STATUS
    assert _classify_sidecar_binding(explicit_current, mismatched) is False
    # Exact live pin classifies as final, but classification is never receipt proof.
    exact = deepcopy(old_payload)
    exact["plan"]["revision"] = 41
    exact["finalEvidenceAudit"]["planRevision"] = 41
    exact["finalEvidenceAudit"]["run"] = f"final-round38-{pinned['sha256'][:8]}"
    assert _classify_sidecar_binding(exact, pinned) is True
    with pytest.raises(AssertionError):
        _assert_final_sidecar_binding(exact, pinned, "0" * 64, {"baseline": {"sourceTreeSha256": pinned["sha256"], "sourceTreeFileCount": pinned["fileCount"]}})


def test_pr65_claim_pinned_archived_raw_identities_reject_mutated_and_coherent_rewrites(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Manifest, F01, D7 and sidecar are raw-hash-pinned before any parse."""
    root = harness_root()
    assert set(_PINNED_ARCHIVED_R38_RAW) == {
        f"{_R38_REVIEW}/evidence/manifest.json",
        f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json",
        f"{_R38_REVIEW}/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json",
        CLAIM_CORRECTIONS_RELATIVE.as_posix(),
    }
    for relative, (expected_bytes, expected_sha) in _PINNED_ARCHIVED_R38_RAW.items():
        raw = (root / relative).read_bytes()
        assert len(raw) == expected_bytes and hashlib.sha256(raw).hexdigest() == expected_sha
        # Same-length valid JSON changes only the raw identity, never structure.
        with pytest.raises(AssertionError, match="archived R38 raw identity mismatch"):
            _verify_pinned_archived_r38_bytes(relative, raw[:-1] + b" ")
        # Coherent rewrite: valid parsed JSON with recomputed embedded source
        # identity or fresh hashes. It must be rejected before json.loads is
        # reached, so an attacker-controlled self-consistent parse gains nothing.
        parsed = json.loads(raw)
        if relative == CLAIM_CORRECTIONS_RELATIVE.as_posix():
            parsed["codeBinding"]["sourceTreeSha256"] = "b" * 64
            parsed["finalEvidenceAudit"]["run"] = "final-round38-" + "b" * 8
        else:
            parsed["baseline"]["sourceTreeSha256"] = "b" * 64
            parsed["baseline"]["sourceTreeFileCount"] = 661
        rewritten = (json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) + chr(10)).encode("utf-8")
        assert rewritten != raw
        calls = []
        real_loads = json.loads
        monkeypatch.setattr(json, "loads", lambda *a, **k: (calls.append(1), (_ for _ in ()).throw(AssertionError("parsed untrusted rewrite")))[1])
        with pytest.raises(AssertionError, match="archived R38 raw identity mismatch"):
            _verify_pinned_archived_r38_bytes(relative, rewritten)
        assert calls == []
        monkeypatch.undo()
    # Positive control: the raw-pinned on-disk archive parses and still binds
    # only to archived R38 codeBinding, never to the changed live fingerprint.
    payload = _correction_payload(root)
    assert payload["codeBinding"]["sourceTreeSha256"] == "a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b"
    snapshot = _recorded_official_snapshot(root)
    assert snapshot["sha256"] == payload["codeBinding"]["sourceTreeSha256"] and snapshot["receipt_sha256"] == payload["codeBinding"]["receiptSha256"]
    assert snapshot["head"] == payload["codeBinding"]["head"] and snapshot["fileCount"] == payload["codeBinding"]["fileCount"]
