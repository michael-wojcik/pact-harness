"""The claim matrix: every DSH capability claim bound to evidence.

P6 §1: `docs/conformance/claim-matrix.json` is the capability-claim SSOT. These
tests make the matrix falsifiable the same way the catalog tests make the tool
catalog falsifiable: the committed file is evaluated by the real evaluator against
the real adapter's claim set. The mutation controls prove the schema, rung and
witness-path bindings bite; witness parentheticals are review-audited (design §1.11).

Evidence classes are A (harness-side CI), B (real headless runtime, scripted) and
C (recorded real app run with an artifact path). A class-C claim is not proof
until its artifact exists, which is why the `unproven` state exists.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.capabilities import Capability
from pact_harness.conformance import claims as claims_module
from pact_harness.conformance.catalog import OBSERVED_SCOPES
from pact_harness.conformance.claims import (
    CLAIM_MATRIX_RELATIVE,
    CP6_RESERVED,
    STATUSES,
    ClaimMatrixError,
    ClaimReport,
    _is_runnable_witness,
    _split_witness,
    claim_matrix_path,
    evaluate_claim_matrix,
    read_claim_matrix,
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


def evaluate(payload: dict) -> ClaimReport:
    return evaluate_claim_matrix(
        payload,
        declared=declared_values(),
        repo_root=harness_root(),
        unsupported_doc=unsupported_doc(),
        adapter_id=DshAdapter.id,
    )


def test_every_dsh_claim_has_a_row_with_witness_class_and_limit() -> None:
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


def test_no_backfilled_row_exceeds_cp5() -> None:
    assert CP6_RESERVED is True
    report = evaluate(real_payload())
    for row in report.rows:
        assert row.rung != "CP6", f"{row.capability} is stamped CP6 while CP6 is reserved"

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
    """Design §1.6: flipping CP6_RESERVED is the whole change; the rung is then legal."""
    monkeypatch.setattr(claims_module, "CP6_RESERVED", False)
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    payload["capabilities"][key]["rung"] = "CP6"
    report = evaluate(payload)
    assert not any("CP6" in failure for failure in report.failures), report.failures


def test_the_unproven_status_is_exercised() -> None:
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
