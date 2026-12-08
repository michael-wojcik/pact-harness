"""The claim matrix: every DSH capability claim bound to evidence.

P6 §1: `docs/conformance/claim-matrix.json` is the capability-claim SSOT. These
tests make the matrix falsifiable the same way the catalog tests make the tool
catalog falsifiable: the committed file is evaluated by the real evaluator against
the real adapter's claim set. The mutation controls prove the schema, rung and
witness-path bindings bite; witness parentheticals are review-audited (design §1.11).

G-54 adds a second committed file: `docs/conformance/witness-bindings.json` names
the evidence the matrix must keep. The binding is ONE-DIRECTIONAL, never a two-file
equality: every bound entry must appear verbatim in its row and every witnessed row
must be bound, so deleting or rewording a bound entry reds and requires the reviewed
two-file edit, while a witness added to a matrix row stays green on both surfaces.
The sidecar is read through the module's containment gate, so a committed symlink
that escapes the checkout is a named failure and its target is never read.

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
    WITNESS_BINDINGS_RELATIVE,
    ClaimMatrixError,
    ClaimReport,
    ClaimRow,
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
        f"claim_matrix_schema_invalid: witness bindings missing: {WITNESS_BINDINGS_RELATIVE}"
    ], missing

    known = {member.value for member in Capability}
    drifted: list[str] = []
    _check_witness_bindings([], {"ghost.capability": ("a (b)",)}, known, drifted)
    assert drifted == [
        "claim_matrix_schema_invalid: witness bindings has unknown capability ghost.capability"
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
        f"claim_matrix_schema_invalid: {key}.witnesses has no binding in "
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
        "claim_matrix_schema_invalid: witness bindings path escapes the "
        f"repository: {WITNESS_BINDINGS_RELATIVE}"
    )
    assert failures == [escaped], failures
    assert not any("unreadable" in failure for failure in failures), (
        "the escaping target must never be read"
    )

    # A normal committed sidecar still passes the same containment gate.
    assert _read_witness_bindings(harness_root(), []) is not None


def _assert_one_directional_binding(payload: dict, sidecar: dict) -> None:
    """G-54: the sidecar names evidence the matrix must keep, not its exact list.

    One-directional by design: every sidecar entry must appear verbatim in its
    row's witnesses and every witnessed row must be bound, so a deletion or a
    rewording reds; a witness ADDED to the matrix row is not a binding change and
    stays green. The key rule is two subset checks -- witness coverage, and "a
    binding names a real matrix row" -- never key-set equality: the evaluator
    tolerates a known row with an empty binding, and a demoted row drops its
    binding in the same reviewed diff.
    """
    capabilities = payload["capabilities"]
    witnessed = {
        key: row["witnesses"] for key, row in capabilities.items() if row["witnesses"]
    }
    assert set(witnessed) <= set(sidecar), (
        "a witnessed matrix row has no sidecar binding"
    )
    assert set(sidecar) <= set(capabilities), (
        "a sidecar binding names a capability the matrix does not carry"
    )
    for key, entries in sidecar.items():
        present = witnessed.get(key, ())
        for entry in entries:
            assert entry in present, (
                f"{key} bound entry is not in the matrix row: {entry!r}"
            )


def test_the_bindings_are_verbatim_and_complete() -> None:
    """G-54 committed-pair control: one-directional bindings, not file equality.

    The sidecar names evidence the matrix must keep: every bound entry must
    appear verbatim in its row's witnesses (a deleted or reworded bound entry
    reds and needs the reviewed two-file edit), and every witnessed row must be
    bound. A witness ADDED to a matrix row is green on both surfaces -- probe E
    appends one to control.tool.veto and re-runs the same committed-pair rule --
    because the sidecar records what must remain, never the exact witness list.
    Key order stays deterministic.
    """
    root = harness_root()
    sidecar = json.loads(witness_bindings_path(root).read_text(encoding="utf-8"))
    payload = real_payload()
    assert list(sidecar) == sorted(sidecar), "committed key order is not deterministic"
    _assert_one_directional_binding(payload, sidecar)
    assert evaluate(payload).failures == (), "the committed pair must evaluate clean"

    # Probe E: an added matrix witness is not a binding change; both surfaces
    # must stay green. The entry names an existing path, and is not a verbatim
    # duplicate of a witness already on the row.
    addition = deepcopy(real_payload())
    addition["capabilities"]["control.tool.veto"]["witnesses"].append(
        "adapters/dsh/test/approval.test.js (an added reading of an existing path)"
    )
    _assert_one_directional_binding(addition, sidecar)
    assert evaluate(addition).failures == (), "the binding must stay one-directional"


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
    """Design §1.6: flipping CP6_RESERVED is the whole change; the rung is then legal."""
    monkeypatch.setattr(claims_module, "CP6_RESERVED", False)
    payload = deepcopy(real_payload())
    key = next(
        key for key, row in payload["capabilities"].items() if row["status"] == "claimed"
    )
    payload["capabilities"][key]["rung"] = "CP6"
    report = evaluate(payload)
    assert not any("CP6" in failure for failure in report.failures), report.failures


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
    bindings.pop(key, None)
    # The reviewed sidecar content feeds the evaluator directly: the reader's
    # own containment and file-read path is covered by the committed-pair and
    # symlink tests, not re-tested through this status fixture.
    reviewed = {name: tuple(entries) for name, entries in bindings.items()}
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
