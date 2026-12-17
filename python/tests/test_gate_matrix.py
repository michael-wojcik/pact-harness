"""The gate matrix: schema, registry cross-check, promotion policy, docs block.

G-10's witness. The matrix is the SSOT, so these tests fail when a row stops
describing a real registration, when an enforce row loses its parity witness,
when the promotion policy stops being machine-readable, or when the rendered
docs block drifts from the file the lead commits.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.conformance import gates
from pact_harness.conformance.coverage import bridge_inventory_paths, read_bridge_inventory
from pact_harness.runtime.registry import HookRegistry


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def plugin_root() -> Path:
    root = paths.resolve_plugin_root(env={}, harness_root=harness_root())
    if root is None or not root.is_dir():
        pytest.skip("vendored submodule not checked out")
    return root


def matrix() -> gates.GateMatrix:
    return gates.load_matrix(gates.harness_matrix_path(harness_root()))


def registry() -> HookRegistry:
    return HookRegistry.from_plugin_root(plugin_root())


def test_the_matrix_has_the_fifteen_declared_rows() -> None:
    loaded = matrix()
    assert len(loaded.rows) == 15
    assert len(loaded.gates()) == 13
    assert len(loaded.policies()) == 2
    assert set(loaded.gate_ids()) == {
        "merge_guard_pre",
        "git_commit_check",
        "bootstrap_gate",
        "wait_filler_gate",
        "dispatch_gate",
        "worktree_guard",
        "pin_staleness_gate",
        "pin_caps_gate",
        "task_claim_gate",
        "handoff_ordering_gate",
        "stop_background_gate",
        "validate_handoff",
        "run_code_capability",
        "native_dispatch",
        "acceptance_stall_launcher",
    }
    assert set(loaded.by_id["native_dispatch"].events) == {"agent.spawn.pre", "tool.pre"}


def test_hook_rows_match_the_vendored_registry() -> None:
    report = gates.evaluate_matrix(matrix(), registry=registry())
    assert report.failures == (), report.failures


def test_every_control_surface_registration_has_a_row() -> None:
    report = gates.evaluate_matrix(matrix(), registry=registry())
    assert not any(failure.startswith("unregistered_control_surface:") for failure in report.failures)


def test_enforced_rows_have_proven_parity_and_a_named_witness() -> None:
    loaded = matrix()
    for row in loaded.rows:
        if row.mode == "enforce":
            assert row.parity == "proven", row.gate
            assert row.witness, row.gate
    assert [row.gate for row in loaded.rows if row.mode == "enforce"] == [
        "merge_guard_pre",
        "git_commit_check",
    ]


def test_promotion_policy_is_machine_readable() -> None:
    loaded = matrix()
    assert [rule["id"] for rule in loaded.policy_rules] == ["P1", "P2", "P3", "P4", "P5", "P6"]
    assert loaded.enforce_requires == "proven"


def test_parity_absent_rows_are_ineligible_with_a_named_predicate() -> None:
    for row in matrix().rows:
        if row.parity != "proven":
            assert row.promotion.eligible is False, row.gate
            assert row.promotion.blocked_by, row.gate
        else:
            assert row.promotion.eligible is True, row.gate


def test_the_mutation_that_promotes_worktree_guard_without_parity_fails() -> None:
    payload = matrix().to_dict()
    for row in payload["rows"]:  # type: ignore[index]
        if row["gate"] == "worktree_guard":
            row["mode"] = "enforce"
            row["parity"] = "absent"
            row["witness"] = []
            row["promotion"] = {"eligible": True, "blockedBy": ["P3 verdict parity: no witness"]}
    mutated = gates.matrix_from_dict(payload)
    report = gates.evaluate_matrix(mutated)
    assert "gate_enforced_without_parity: worktree_guard" in report.failures
    assert "gate_promoted_without_parity: worktree_guard" in report.failures


def test_handoff_ordering_gate_records_the_normalized_limit_and_reconciled_advisories() -> None:
    """D6: the old G-39/G-40/G-41 "open gap" story is replaced by measured truth.

    G-39/G-40 are DONE and G-41 is DECLARED + WITNESSED; those tracker states
    are historical tracking labels, not parity proof. The normalized composite is unrepresentable and refused before
    evaluation, the advisory inject gap is reconciled, and the row stays shadow,
    blocked and ineligible on the remaining P2/P3/P5/P6 promotion evidence.
    """
    root = harness_root()
    row = matrix().by_id["handoff_ordering_gate"]
    assert row.mode == "shadow"
    assert row.parity == "blocked"
    assert row.promotion.eligible is False

    roadmap = (root / "docs" / "roadmap.md").read_text(encoding="utf-8")
    for gap, state in (("G-39", "DONE"), ("G-40", "DONE"), ("G-41", "DECLARED + WITNESSED")):
        assert re.search(rf"^\| {gap} \|.*\| {re.escape(state)} \|$", roadmap, re.MULTILINE), gap

    assert row.promotion.blocked_by
    for gap in ("G-39", "G-40", "G-41"):
        assert gap not in row.promotion.blocked_by, "closed tracker ids are not blockers"
    blockers = " ".join(row.promotion.blocked_by)
    assert "in docs/roadmap.md G-39 and G-40 are DONE and G-41 is DECLARED + WITNESSED" in blockers
    assert "those historical tracker states are not parity proof" in blockers
    assert "normalized team_task_update frames cannot express the composite" in blockers
    assert "raw variety-deny branch cannot fire from normalized frames" in blockers
    assert "P4 inject/notify rendering gap from the frozen baseline is reconciled under F-02" in blockers
    assert "not a complete verdict-parity witness" in blockers
    assert "P2 input parity beyond the probed normalized frames: unproven" in blockers
    assert "P3 complete verdict parity: no DSH-frame promotion witness" in blockers
    assert "P5 fail-direction and P6 doctor-visibility promotion evidence: outstanding" in blockers

    witnesses = " ".join(row.witness)
    assert "probes/l4-gates-coordination/receipts/RCPT-L4-004.json" in witnesses
    assert "historical frozen deterministic coordination probe, not a fresh final-code receipt" in witnesses
    assert "adapters/dsh/test/pre_advisories.test.js" in witnesses
    assert "adapters/dsh/test/approval.test.js (W-APR-1 handoff_ordering_gate" in witnesses
    assert "adapters/dsh/index.js:1557-1570,2444-2452,2461-2464,2470-2479,2503-2595" in witnesses
    assert "policy_shadow_refusal_suppresses_additive_advisories" in witnesses
    assert "policy-shadow refusal suppresses every additive inject and notify advisory" in witnesses
    assert "INJECT_SINK_UNAVAILABLE or INJECT_SINK_FAILED" in witnesses
    assert "a throwing sink warns per failed attempt structured not_delivered while keeping the allow decision" in witnesses
    for named in (
        "composite_warns_and_mutates_nothing",
        "inject_once_on_allowed",
        "notify_logged_not_injected",
        "absent_sink_warns_once",
        "failed_sink_warns_not_delivered_and_keeps_allow",
        "refusal_suppresses_inject_and_keeps_deny",
        "off_emits_nothing",
        "policy_shadow_refusal_suppresses_additive_advisories",
    ):
        assert named in witnesses, named
    landing = (root / "adapters" / "dsh" / "test" / "pre_advisories.test.js").read_text(encoding="utf-8")
    for named in (
        "composite_warns_and_mutates_nothing",
        "inject_once_on_allowed",
        "notify_logged_not_injected",
        "absent_sink_warns_once",
        "failed_sink_warns_not_delivered_and_keeps_allow",
        "refusal_suppresses_inject_and_keeps_deny",
        "off_emits_nothing",
        "policy_shadow_refusal_suppresses_additive_advisories",
    ):
        assert f"test('{named}'" in landing, named

    docs = (root / "docs" / "platforms" / "dsh.md").read_text(encoding="utf-8")
    normalized = " ".join(docs.split())
    assert "stays ineligible until G-39, G-40 and G-41 close" not in normalized
    assert "tracker rows G-39 and G-40 are DONE and G-41 is DECLARED + WITNESSED" in normalized
    assert "raw variety-deny branch cannot fire from normalized frames" in normalized
    assert "admitted `inject` directives render once in order" in normalized
    assert "reconciliation does not establish full verdict parity" in normalized
    assert "falls back to structured `INJECT_SINK_FAILED` records and keeps the allow" in normalized
    assert "Only a call with no pre-execute decision, no shadowed refusal and no policy-shadow refusal reaches the additive advisory sink" in normalized
    assert "a policy-shadow refusal suppresses every additive inject and notify advisory" in normalized
    index_source = (root / "adapters" / "dsh" / "index.js").read_text(encoding="utf-8")
    assert "function compositeTaskWriteRefusal(native, rawArgs)" in index_source
    assert "code: 'INJECT_SINK_UNAVAILABLE'" in index_source
    assert "code: 'INJECT_SINK_FAILED'" in index_source
    assert "let policyShadowed = false;" in index_source
    assert "if (!decision && !shadowed && !policyShadowed) {" in index_source


def test_the_rendered_table_shows_the_witness_and_the_blockers() -> None:
    # N3: after the G-16 witness edits every shadow row has a witness, and the
    # blocker reason vanished from the table because the renderer preferred the
    # witness. Both must be visible: the evidence AND why the row is not promoted.
    loaded = matrix()
    row = loaded.by_id["worktree_guard"]
    assert row.witness and row.promotion.blocked_by
    witness = "; ".join(row.witness)
    blocked = "; ".join(row.promotion.blocked_by)
    assert f"{witness}; blocked: {blocked}" in gates.render_markdown(loaded)


def test_the_renderer_keeps_the_blocker_only_form_without_a_witness() -> None:
    payload = matrix().to_dict()
    for row in payload["rows"]:  # type: ignore[index]
        if row["gate"] == "worktree_guard":
            row["witness"] = []
    loaded = gates.matrix_from_dict(payload)
    row = loaded.by_id["worktree_guard"]
    blocked = "; ".join(row.promotion.blocked_by)
    rendered = gates.render_markdown(loaded)
    assert f"blocked: {blocked}" in rendered
    line = next(line for line in rendered.splitlines() if line.startswith("| `worktree_guard`"))
    assert "blocked: " in line

    # Neither evidence nor a blocker stays the explicit empty cell, never a
    # blank one.
    for row in payload["rows"]:  # type: ignore[index]
        if row["gate"] == "worktree_guard":
            row["promotion"] = {"eligible": True, "blockedBy": []}
    empty = gates.matrix_from_dict(payload)
    assert empty.by_id["worktree_guard"].promotion.blocked_by == ()
    line = next(
        line
        for line in gates.render_markdown(empty).splitlines()
        if line.startswith("| `worktree_guard`")
    )
    assert line.endswith("| — |")


def test_the_docs_block_equals_the_rendered_matrix() -> None:
    root = harness_root()
    docs = (root / "docs" / "platforms" / "dsh.md").read_text(encoding="utf-8")
    block = gates.extract_docs_block(docs)
    assert block is not None, "docs/platforms/dsh.md has no gate-matrix block"
    assert block == gates.render_markdown(matrix()).rstrip("\n")


def test_gate_markdown_is_generated_and_a_hand_edit_is_rejected() -> None:
    """A29 negative control: the table is a rendered projection, not a source."""
    root = harness_root()
    docs = (root / "docs" / "platforms" / "dsh.md").read_text(encoding="utf-8")
    assert docs.count(gates.BEGIN_MARKER) == 1
    assert docs.count(gates.END_MARKER) == 1
    block = gates.extract_docs_block(docs)
    assert block is not None
    rendered = gates.render_markdown(matrix()).rstrip("\n")
    assert block == rendered

    # Flip a real cell in the generated block: a reviewer must not be able to
    # hand-promote a gate. The drift check is the renderer equality itself.
    table = block.splitlines()
    target = next(i for i, line in enumerate(table) if line.startswith("| `acceptance_stall_launcher`"))
    assert "| shadow |" in table[target]
    table[target] = table[target].replace("| shadow |", "| enforce |", 1)
    tampered = docs.replace(block, "\n".join(table), 1)
    assert gates.extract_docs_block(tampered) != rendered
    assert "| enforce |" in gates.extract_docs_block(tampered)

    # A missing marker is rejected, and a trailing duplicate marker does not
    # smuggle in a second table: extraction still returns only the first block.
    assert gates.extract_docs_block(tampered.replace(gates.END_MARKER, "", 1)) is None
    assert gates.extract_docs_block(tampered + "\n" + gates.BEGIN_MARKER) == gates.extract_docs_block(tampered)


def test_an_unknown_gate_id_in_the_profile_is_an_error() -> None:
    report = gates.evaluate_matrix(
        matrix(), profile={"mode": "shadow", "enforceGates": [], "gates": {"not_a_gate": "enforce"}}
    )
    assert any(failure.startswith("unknown_gate_id: not_a_gate") for failure in report.failures)


def test_activation_can_enforce_a_gate_without_parity_as_a_warning() -> None:
    # B1: runtime opt-in enforcement is allowed; the matrix row stays guarded,
    # the runtime decision is a warning and the row keeps its mode.
    report = gates.evaluate_matrix(
        matrix(), activation={"mode": "shadow", "enforceGates": [], "gates": {"worktree_guard": "enforce"}}
    )
    assert (
        "gate_enforced_without_parity_runtime: worktree_guard (source: activation)"
        in report.warnings
    )
    assert "gate_enforced_without_parity: worktree_guard" not in report.failures
    row = next(row for row in report.rows if row.gate == "worktree_guard")
    assert row.mode == "enforce"
    assert row.source == "activation"


def test_a_clean_activation_reports_the_effective_sources() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={
            "mode": "shadow",
            "enforceGates": ["merge_guard_pre", "git_commit_check"],
            "gates": {"worktree_guard": "shadow"},
        },
        activation={"mode": "shadow", "enforceGates": ["merge_guard_pre", "git_commit_check"], "gates": {}},
    )
    assert report.failures == (), report.failures
    rows = {row.gate: row for row in report.rows}
    assert rows["merge_guard_pre"].mode == "enforce"
    assert rows["merge_guard_pre"].source == "enforceGates"
    assert rows["worktree_guard"].source == "profile"
    assert rows["worktree_guard"].mode == "shadow"
    assert report.enforced == ("merge_guard_pre", "git_commit_check")


def test_profile_and_activation_drift_is_a_warning() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": [], "gates": {"worktree_guard": "enforce"}},
        activation={"gates": {"worktree_guard": "shadow"}},
    )
    assert "gate_mode_drift: worktree_guard patch=enforce activation=shadow" in report.warnings


def test_env_conflict_warns_only_for_the_declared_knobs() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        activation={
            "mode": "shadow",
            "enforceGates": ["merge_guard_pre", "git_commit_check"],
            "gates": {"dispatch_gate": "enforce"},
        },
        env={"PACT_DISPATCH_INLINE_MISSION_MODE": "warn", "PACT_MANAGED": "1"},
    )
    assert (
        "gate_env_conflict: dispatch_gate bridge=enforce PACT_DISPATCH_INLINE_MISSION_MODE=warn"
        in report.warnings
    )
    assert not any("PACT_MANAGED" in warning for warning in report.warnings)
    clean = gates.evaluate_matrix(
        matrix(),
        activation={"mode": "shadow", "enforceGates": ["merge_guard_pre", "git_commit_check"]},
        env={"PACT_DISPATCH_INLINE_MISSION_MODE": "warn"},
    )
    assert not any(warning.startswith("gate_env_conflict:") for warning in clean.warnings)


def test_emitter_kinds_are_declared_by_the_bridge() -> None:
    if shutil.which("node") is None:
        pytest.skip("node is required to read the bridge declaration")
    events_js, tools_js = bridge_inventory_paths(harness_root())
    inventory = read_bridge_inventory(events_js, tools_js)
    report = gates.evaluate_matrix(
        matrix(), emitted_kinds=[item.kind for item in inventory.emitted]
    )
    assert report.failures == (), report.failures


def test_a_malformed_matrix_is_refused() -> None:
    payload = matrix().to_dict()
    payload["rows"][0]["mode"] = "sometimes"  # type: ignore[index]
    with pytest.raises(gates.GateMatrixError, match="mode must be one of"):
        gates.matrix_from_dict(payload)
    payload = matrix().to_dict()
    payload["rows"].append(payload["rows"][0])  # type: ignore[index]
    with pytest.raises(gates.GateMatrixError, match="duplicate gate row"):
        gates.matrix_from_dict(payload)


def test_activation_sourced_rows_are_labelled_activation() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        activation={"mode": "shadow", "enforceGates": [], "gates": {"worktree_guard": "enforce"}},
    )
    row = next(row for row in report.rows if row.gate == "worktree_guard")
    assert row.mode == "enforce"
    assert row.source == "activation"


def test_drift_covers_added_and_removed_entries() -> None:
    added = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": [], "gates": {"bootstrap_gate": "off"}},
        activation={"gates": {}},
    )
    assert "gate_mode_drift: bootstrap_gate patch=off activation=absent" in added.warnings

    removed = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": [], "gates": {}},
        activation={"gates": {"wait_filler_gate": "off"}},
    )
    assert "gate_mode_drift: wait_filler_gate patch=absent activation=off" in removed.warnings


def test_global_mode_and_enforce_gates_drift_are_reported() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={
            "mode": "shadow",
            "enforceGates": ["merge_guard_pre", "git_commit_check"],
            "gates": {},
        },
        activation={"mode": "enforce", "enforceGates": [], "gates": {}},
    )
    assert "gate_mode_drift: <global> patch=shadow activation=enforce" in report.warnings
    assert (
        "gate_mode_drift: enforceGates "
        "patch=git_commit_check,merge_guard_pre activation=none"
    ) in report.warnings


def test_global_off_makes_every_gate_off_and_names_ignored_entries() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={
            "mode": "off",
            "enforceGates": ["merge_guard_pre"],
            "gates": {"worktree_guard": "enforce"},
        },
    )
    assert {row.mode for row in report.rows} == {"off"}
    assert report.enforced == ()
    assert not any(
        failure.startswith("gate_enforced_without_parity:") for failure in report.failures
    )
    assert "gate_ignored_under_global_off: merge_guard_pre" in report.warnings
    assert "gate_ignored_under_global_off: worktree_guard" in report.warnings


def test_a_profile_enforce_of_an_unproven_gate_warns_not_errors() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": [], "gates": {"worktree_guard": "enforce"}},
    )
    assert (
        "gate_enforced_without_parity_runtime: worktree_guard (source: profile)"
        in report.warnings
    )
    assert "gate_enforced_without_parity: worktree_guard" not in report.failures
    row = next(row for row in report.rows if row.gate == "worktree_guard")
    assert row.mode == "enforce"
    assert row.source == "profile"


def test_unknown_enforce_gates_ids_are_errors() -> None:
    profile_report = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": ["not_a_gate"], "gates": {}},
    )
    assert "unknown_gate_id: not_a_gate (profile enforceGates)" in profile_report.failures

    activation_report = gates.evaluate_matrix(
        matrix(),
        activation={"mode": "shadow", "enforceGates": ["typo_gate"], "gates": {}},
    )
    assert "unknown_gate_id: typo_gate (activation enforceGates)" in activation_report.failures


def test_an_emitter_hook_that_does_not_match_the_bridge_fails() -> None:
    loaded = matrix()
    kinds = sorted({emitter.kind for row in loaded.rows for emitter in row.emitters})
    report = gates.evaluate_matrix(
        loaded,
        emitted_kinds=kinds,
        emitted_hooks={kind: "wrong/hook" for kind in kinds},
    )
    mismatches = [
        failure
        for failure in report.failures
        if failure.startswith("gate_emitter_hook_mismatch: merge_guard_pre")
    ]
    assert mismatches
    assert "wrong/hook" in mismatches[0]


def test_a_proven_gate_turned_down_is_warned() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={
            "mode": "shadow",
            "enforceGates": ["git_commit_check"],
            "gates": {"merge_guard_pre": "shadow"},
        },
    )
    assert (
        "gate_proven_gate_not_enforced: merge_guard_pre parity=proven mode=shadow"
        in report.warnings
    )
    assert not any(
        failure == "gate_enforced_without_parity: merge_guard_pre"
        for failure in report.failures
    )


def test_matrix_rows_reject_unknown_fields() -> None:
    payload = matrix().to_dict()
    payload["rows"][0]["typoField"] = True  # type: ignore[index]
    with pytest.raises(gates.GateMatrixError, match="unknown field"):
        gates.matrix_from_dict(payload)


def test_a_matrix_row_enforce_without_parity_is_still_an_error() -> None:
    # B1a stays: the split only softens RUNTIME enforcement.
    payload = matrix().to_dict()
    for row in payload["rows"]:  # type: ignore[index]
        if row["gate"] == "worktree_guard":
            row["mode"] = "enforce"
            row["witness"] = []
    report = gates.evaluate_matrix(gates.matrix_from_dict(payload))
    assert "gate_enforced_without_parity: worktree_guard" in report.failures
    assert not any(
        warning.startswith("gate_enforced_without_parity_runtime: worktree_guard")
        for warning in report.warnings
    )


def test_the_run_code_capability_row_reads_no_tool_input() -> None:
    # N2: the rule keys on the native name and the sandbox-policy answer; after
    # A9 the transport is refused unconditionally, so sandbox_permissions is
    # not consumed.
    row = matrix().by_id["run_code_capability"]
    assert row.reads == ()


def test_invalid_profile_gate_and_global_modes_are_errors() -> None:
    # S4: the bridge refuses these at boot; the doctor must not drop them.
    report = gates.evaluate_matrix(
        matrix(),
        profile={
            "mode": "sometimes",
            "enforceGates": ["merge_guard_pre"],
            "gates": {"worktree_guard": "bogus"},
        },
    )
    assert "invalid_profile_global_mode: sometimes" in report.failures
    assert "invalid_profile_gate_mode: worktree_guard=bogus" in report.failures


def test_an_invalid_profile_enforce_gates_list_is_an_error() -> None:
    report = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": "merge_guard_pre", "gates": {}},
    )
    assert "invalid_profile_enforce_gates: merge_guard_pre" in report.failures


def test_the_runtime_warning_names_enforce_gates_and_global_sources() -> None:
    enforce_report = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "shadow", "enforceGates": ["worktree_guard"], "gates": {}},
    )
    assert (
        "gate_enforced_without_parity_runtime: worktree_guard (source: enforceGates)"
        in enforce_report.warnings
    )

    global_report = gates.evaluate_matrix(
        matrix(),
        profile={"mode": "enforce", "enforceGates": [], "gates": {}},
    )
    assert (
        "gate_enforced_without_parity_runtime: worktree_guard (source: global)"
        in global_report.warnings
    )


def test_a_matrix_row_with_an_unparseable_matcher_is_refused(tmp_path: Path) -> None:
    document = json.loads(gates.harness_matrix_path(harness_root()).read_text())
    document["rows"][0]["matcher"] = "^(A|B"
    target = tmp_path / "gate-matrix.json"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(gates.GateMatrixError, match="unbalanced group"):
        gates.load_matrix(target)


def test_a_policy_rows_descriptive_matcher_is_not_parsed() -> None:
    # Policy rows carry prose ("dispatch channels"); only hook rows are fed to
    # matcher_matches, so only those are validated at load.
    document = json.loads(gates.harness_matrix_path(harness_root()).read_text())
    policy = next(row for row in document["rows"] if row["gate"] == "native_dispatch")
    assert policy["matcher"] == "dispatch channels"
    gates.matrix_from_dict(document)


def test_d3_wait_filler_gate_scopes_deterministic_parity_to_probed_commands() -> None:
    row = matrix().by_id["wait_filler_gate"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "blocked", False)
    witness = " ".join(row.witness)
    assert "RCPT-L3-006" in witness and "historical frozen deterministic probe" in witness
    assert "scoped deterministic core parity only for probed commands" in witness
    assert "FILLER-LOCK wording and safe controls" in witness
    assert "shadow/enforce/off decisions matched decisions.js" in witness
    blockers = " ".join(row.promotion.blocked_by)
    for phrase in (
        "scoped deterministic core parity covers probed commands only; no blanket P2/P3 parity claim",
        "P1 emitter/host policy evidence: genuine DSH host tool-call emission not captured",
        "events.toolEvent supplied synthetic tool.pre only (UNKNOWN)",
        "P4 host rendering/policy evidence: genuine host enforcement and model-visible denial not witnessed",
        "deterministic decisions.js only (UNKNOWN)",
        "P5 fail-direction evidence: not exercised by a fresh witness (UNKNOWN)",
        "P6 doctor-visibility evidence: not exercised by a fresh witness (UNKNOWN)",
        "independent verification of the scoped probe as a promotion witness is outstanding",
        "low value: prioritization only, not parity evidence",
    ):
        assert phrase in blockers, phrase


def test_d4_worktree_guard_separates_conditional_hook_parity_from_host_activation() -> None:
    row = matrix().by_id["worktree_guard"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "blocked", False)
    witness = " ".join(row.witness)
    assert "RCPT-L3-007" in witness and "historical frozen deterministic probe" in witness
    assert "conditional deterministic hook parity only when the probe harness injects PACT_WORKTREE_PATH" in witness
    assert "probed native edit/write and str_replace_editor alias canonicalized to file_path" in witness
    assert "matched the oracle allow/deny actions and reasons, raw and enforce" in witness
    assert "without the injected env both are a silent no-op" in witness
    blockers = " ".join(row.promotion.blocked_by)
    for phrase in (
        "UNVERIFIED-1: actual DSH host activation supplying and propagating PACT_WORKTREE_PATH to hook children is UNKNOWN",
        "conditional probe parity used harness-injected env only",
        "P1 emitter/host environment: genuine host tool.pre emission and host activation env not captured (UNKNOWN)",
        "P4 host rendering/policy evidence: genuine host enforcement of worktree_guard not witnessed",
        "decisions.js only (UNKNOWN)",
        "P5 fail-direction evidence: not exercised by a fresh witness (UNKNOWN)",
        "P6 doctor-visibility evidence: not exercised by a fresh witness (UNKNOWN)",
        "independent verification of the conditional deterministic probe as a promotion witness is outstanding",
    ):
        assert phrase in blockers, phrase


def test_d5_dispatch_gate_lists_actual_payload_reads_and_pinned_resolution() -> None:
    row = matrix().by_id["dispatch_gate"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "absent", False)
    assert row.reads == ("subagent_type", "name", "prompt")
    assert "team_name" not in row.reads
    witness = " ".join(row.witness)
    assert "RCPT-L4-002" in witness and "no team_name" in witness
    assert "dispatch_gate.py:365-371,483-519" in witness
    assert "subagent_type and name drive deny legality; prompt drives only the advisory inline-mission heuristic" in witness
    assert "no team_name local exists" in witness
    assert "session team is resolved from pact-session-context.json via get_team_name()" in witness
    assert "registered member names and assigned tasks are checked against that resolved team" in witness
    blockers = " ".join(row.promotion.blocked_by)
    assert "P2 input parity beyond the probed frames: unproven" in blockers
    assert "P3 verdict parity beyond the probed frames: no complete DSH-frame witness" in blockers
    assert "P4-P6 host rendering, fail direction and doctor visibility: not established as a promotion witness" in blockers

REM = "docs/review/dsh-parity-remediation-2026-12-17/evidence"


def _fresh_receipt(relative: str) -> dict:
    path = harness_root() / relative
    assert path.is_file(), f"fresh final receipt has not been emitted: {relative}"
    return json.loads(path.read_text(encoding="utf-8"))


def _final_fingerprint(root: Path) -> dict:
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from tools.parity_evidence.receipts import source_tree_fingerprint

    return source_tree_fingerprint(root)


def _assert_receipt_identity(receipt: dict, receipt_id: str, lane: str, rows: list[str]) -> dict:
    assert receipt["schemaVersion"] == 2
    assert receipt["receiptId"] == receipt_id
    assert receipt["lane"] == lane
    assert receipt["rows"] == rows
    assert receipt["comparison"]["result"] == "match"
    predicates = receipt["comparison"]["predicateResults"]
    assert predicates and all(value is True for value in predicates.values()), receipt_id
    assert receipt["controls"]["positive"] and receipt["controls"]["negative"]
    assert receipt["scopeClaimsCovered"]
    return predicates


def test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt() -> None:
    """Round-4 pre-freeze: actual enforced/proven/eligible:true stays provisional until fresh final Round-4 emission.

    The on-disk Round-3 official receipt remains structurally validated as the
    superseded historical generation, bound to its own recorded historical pin
    in the excluded sidecar; the live Round-4 fingerprint must differ. No
    docs-truth HEAD, future receipt hash or fingerprint literal is hardcoded.
    """
    root = harness_root()
    row = matrix().by_id["merge_guard_pre"]
    assert (row.mode, row.parity, row.promotion.eligible, row.promotion.blocked_by) == (
        "enforce", "proven", True, ()
    )
    receipt_rel = f"{REM}/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json"
    assert any(receipt_rel in witness for witness in row.witness)
    expected_opening = (
        "Fresh final Round-4 runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json "
        "on the exact frozen Round-4 source tree is pending emission and audit. It must report schemaVersion 2, comparison.result: match, every emitted predicate true "
        "and its full corrected arm matrix of 27 unique arms matched pinned-hook expectations, bound to that final source."
    )
    assert any(expected_opening in witness for witness in row.witness)
    assert any("The landed Round-4 runtime-witness suite defines 27 arms and 801 predicates" in witness for witness in row.witness)
    assert any("these are landed-candidate facts, not an official final emitted receipt" in witness for witness in row.witness)
    assert any("Round-3 final, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility" in witness for witness in row.witness)
    assert any(
        "the earlier synthetic flat success shape is retained only as a legacy pinned-worker compatibility arm, not an installed-host emission claim" in witness
        for witness in row.witness
    )
    assert any("pending emission and audit" in witness for witness in row.witness)
    assert any("worker.test.js" in witness for witness in row.witness)
    assert any("approval.test.js" in witness for witness in row.witness)
    side_effects = "\n".join(row.side_effects)
    for phrase in (
        "retire-after-merge lifecycle",
        ".consumed",
        "immediately after a confirmed successful guarded merge",
        "strict installed DSH foreground Bash success DTO",
        "nested stdout/stderr {text, truncated}",
        "timedOut/aborted true",
        "is_interrupt:false",
        "only the strict affirmative installed rc.3 foreground terminal_send result with native input having own submit === true or no own submit property at all (the installed default submits) retires",
        "the exactly seven uncertain terminal arms — nonzero exitCode 1, still-running inferred_idle, timeout while running, timeout with exited status and exitCode 0 under a non-session_exit waitReason, exited with non-null signal SIGTERM, explicit submit:false, and contradictory session_exit with exited running status — plus broader non-affirmative results stay wrapped and keep it active",
        "conflict/interruption/background/promoted controls keep the token active",
    ):
        assert phrase in side_effects, phrase
    assert "timeout/abort/truncation" not in side_effects
    assert "fresh final EV-RUNTIME-F01-ARMS is pending emission and audit on the exact frozen Round-4 source tree" in side_effects
    assert "the landed suite defines 27 arms and 801 predicates as local candidate facts, not an official receipt" in side_effects
    assert "The Round-3 official receipt, Round-2 matched receipt, flat-only and Round-1 rc.3 generations are superseded historical evidence and cannot retain eligibility." in side_effects
    assert "The row keeps its actual enforced/proven mode and prospective eligible:true gate; final Round-4 promotion requires the newly emitted audited receipt bound to the exact frozen Round-4 source" in side_effects
    assert "any schema, predicate, missing arm or binding mismatch rolls eligibility back." in side_effects
    assert "pending emission and audit" in side_effects
    assert "Seven uncertain terminal controls" not in side_effects
    assert "absent submit undefined default submission" not in side_effects
    witness_text = "\n".join(row.witness)
    for phrase in (
        "Installed foreground Bash success is accepted only as its strict nested DTO",
        "the native value is untouched",
        "timedOut/aborted true, malformed or unknown fields keep it",
        "the earlier synthetic flat success shape is retained only as a legacy pinned-worker compatibility arm, not an installed-host emission claim",
        "The row keeps its actual enforced/proven mode and prospective eligible:true promotion gate: final Round-4 eligibility requires the newly emitted and audited receipt to meet schemaVersion 2, every emitted predicate, the full corrected arm matrix of 27 unique arms and binding to the exact frozen Round-4 source tree.",
        "Any schema, predicate, missing arm or missing/stale binding mismatch rolls eligibility back.",
        "Owned tests, candidate counts and superseded receipts alone never supply final eligibility",
        "The exactly seven uncertain terminal arms in the landed runtime suite are: exited with nonzero exitCode 1; still-running inferred_idle; waitReason timeout while running; timeout with exited status kind exited and exitCode 0 (non-session_exit waitReason); exited with non-null signal SIGTERM; explicit input submit:false; and contradictory waitReason session_exit with exited running status.",
        "Each uncertain arm carries a success-looking viewport and preserves the wrapped raw DTO and the active real token.",
        'Direct owned tests additionally cover broader negative shapes: present own submit: undefined, null, 0, 1, "true" or false, inherited or non-object submit; missing, extra or mistyped keys; non-plain or prototype records; nonzero or non-integer exit; non-null signal; wrong kind, waitReason or status; and non-string viewport or non-boolean truncated.',
        "These direct-test negatives also stay wrapped and keep the token active;",
        "prototype-named answer keys remain own enumerable properties",
    ):
        assert phrase in witness_text, phrase
    assert "truncation" not in witness_text
    assert "Seven uncertain terminal controls" not in witness_text
    assert "absent submit undefined default submission" not in witness_text
    assert "own submit === true or no own submit property at all" in witness_text

    receipt = _fresh_receipt(receipt_rel)
    predicates = _assert_receipt_identity(
        receipt, "EV-RUNTIME-F01-ARMS", "runtime-witnesses", ["F-01", "A05", "A08", "A10", "D2"]
    )
    # Historical Round-3 official receipt: structurally validate its full
    # 596-predicate / 20-arm generation. It is never current Round-4 evidence.
    assert len(predicates) == 596
    arms = [arm["name"] for arm in receipt["inputs"]["arms"]]
    assert receipt["inputs"]["armCount"] == 20 and len(arms) == 20 and len(set(arms)) == 20
    for name in (
        "native-foreground-dto-success-retires",
        "negative-dto-nonzero-exitCode-keeps-token",
        "negative-dto-timedOut-keeps-token",
        "negative-dto-aborted-keeps-token",
        "negative-dto-signal-keeps-token",
        "negative-dto-wrong-stdout-shape-keeps-token",
        "negative-dto-wrong-stderr-shape-keeps-token",
        "negative-dto-missing-stderr-keeps-token",
        "negative-dto-string-exitCode-keeps-token",
        "negative-dto-background-kind-keeps-token",
        "ask-user-question-positive-mint-control",
        "negative-ask-cancel-does-not-mint",
    ):
        assert name in arms, name
    assert receipt["expected"]["allArmsMustMatch"] is True
    positive = "\n".join(receipt["controls"]["positive"])
    negative = "\n".join(receipt["controls"]["negative"])
    for phrase in (
        "AskUserQuestion merge approval mints pinned token; positive post inject and approved pre allow",
        "installed foreground Bash DTO {value:DTO} success is normalized to flat {stdout,stderr,interrupted:false} and retires immediately; next identical pre denied",
        "same installed DTO used in archived control is flattened by current landed normalizeToolResult, unlike old wrapper",
        "complete installed rc.3 foreground terminal_send result {kind,viewport,waitReason,sessionStatus,truncated} normalizes its viewport to flat Bash success and retires; next identical pre denied",
        "compound merge-success then notify failure with typed CommandFailedError/is_interrupt:false retires immediately",
    ):
        assert phrase in positive, phrase
    for phrase in (
        "conflict/failed merge keeps token active; next identical pre allowed",
        "unrelated typed non-interrupt failed Bash call keeps full token active; next identical merge pre allowed while base remains",
        "known interruption (AbortError + aborted signal) keeps token despite success-looking text",
        "unknown interruption (typed null -> legacy fail-closed true) keeps token despite success-looking text",
        "background terminal_send keeps token",
        "synthetic unknown non-foreground kind promoted (not emitted by installed rc.3 terminal tool) stays wrapped and keeps token",
        "AskUserQuestion Cancel never mints token",
        "installed DTO mutated to exitCode 1 stays wrapped {value:DTO}, keeps token",
        "installed DTO mutated to string exitCode '0' stays wrapped, keeps token",
        "installed DTO with missing stderr stays wrapped, keeps token",
        "installed DTO with signal SIGTERM stays wrapped, keeps token",
        "installed DTO with timedOut true stays wrapped, keeps token",
        "installed DTO with aborted true stays wrapped, keeps token",
        "installed DTO with bare-string stdout stays wrapped, keeps token",
        "installed DTO with bare-string stderr stays wrapped, keeps token",
        "installed DTO with kind background stays wrapped, keeps token",
        "archived pre-fix d5ae normalizer on real installed DTO outputs {value:DTO}",
    ):
        assert phrase in negative, phrase
    assert "truncation" not in negative and "truncated" not in negative
    current = _final_fingerprint(root)
    historical_pin = json.loads((root / "docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json").read_text(encoding="utf-8"))["codeBinding"]
    historical_sha, historical_count = historical_pin["sourceTreeSha256"], historical_pin["fileCount"]
    assert receipt["baseline"]["sourceTreeSha256"] == historical_sha
    assert receipt["baseline"]["sourceTreeFileCount"] == historical_count
    assert (historical_sha, historical_count) != (current["sha256"], current["fileCount"]), "Round-4 changes must invalidate the old pin"
    # In-memory stale/forged controls: earlier-tree, zero, forged or mismatched
    # baselines never equal the live Round-4 freshness tuple.
    predecessor_sha = ("0" if historical_sha[0] != "0" else "1") + historical_sha[1:]
    for altered_sha, altered_count in (
        ("0" * 64, current["fileCount"]),
        (historical_sha, max(0, historical_count - 1)),
        (predecessor_sha, current["fileCount"]),
        ("f" * 64, current["fileCount"]),
    ):
        stale = json.loads(json.dumps(receipt))
        stale["baseline"]["sourceTreeSha256"] = altered_sha
        stale["baseline"]["sourceTreeFileCount"] = altered_count
        assert (stale["baseline"]["sourceTreeSha256"], stale["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])
    assert (receipt["baseline"]["sourceTreeSha256"], receipt["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])


def test_d2_enforcement_docs_state_the_retirement_lifecycle_truthfully() -> None:
    root = harness_root()
    tick = chr(96)
    readme = (root / "README.md").read_text(encoding="utf-8")
    page = (root / "docs/platforms/dsh.md").read_text(encoding="utf-8")
    flat_page = re.sub(r"\s+", " ", page)
    stale_identity = "both read " + tick + "tool_input.command" + tick
    for text in (readme, flat_page):
        assert "EV-RUNTIME-F01-ARMS" in text
        assert "retires the token immediately" in text
        assert "is_interrupt: false" in text or "is_interrupt:false" in text
        assert "installed-host" in text
        assert stale_identity not in text
        assert "so no mapping sits between the gate and its input" not in text
    assert "one-use approval lifecycle" in flat_page
    assert "merge_guard_post" in flat_page and "merge_guard_post" in readme
    for text in (readme, flat_page):
        flat = re.sub(r"\s+", " ", text)
        assert "nested" in flat and "{text, truncated}" in flat
        assert "interrupted: false" in flat or "interrupted:false" in flat
        assert "either boolean value" in flat
        assert "not an interruption signal" in flat
        assert "superseded" in flat and "cannot retain" in flat
        for stale in (
            "14 fresh-state arms", "14-arm matrix", "379/379",
            "timeout/abort/truncation", "truncation, malformed",
            "accepted flat stdout/stderr strings",
        ):
            assert stale not in flat, (stale, "stale pre-Round-1 wording")


def test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts() -> None:
    """Round-4 pre-freeze: D7 stays shadow/blocked/ineligible; landed deterministic behavior is unchanged and official Round-4 receipts are pending.

    The actual on-disk Round-3 runtime and F05 boundary receipts remain strictly
    validated as historical evidence against their recorded Round-3 pin. The
    live Round-4 fingerprint must differ; pending matrix citations are checked
    without claiming or inventing unmeasured official Round-4 receipts.
    """
    root = harness_root()
    row = matrix().by_id["acceptance_stall_launcher"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "blocked", False)
    runtime_rel = f"{REM}/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json"
    boundary_rel = f"{REM}/receipts/EV-BOUND-F05.json"
    assert any(runtime_rel in witness for witness in row.witness)
    assert any(boundary_rel in witness for witness in row.witness)
    assert any(
        "Fresh final Round-4 runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json "
        "on the exact frozen Round-4 source tree is pending emission and audit. It must report schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source." in witness
        for witness in row.witness
    )
    assert any(
        "Fresh final Round-4 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json "
        "for EXT-F05 on the exact frozen Round-4 source tree is pending emission and audit; it must report schemaVersion 2, comparison.result: match, all 16 emitted predicates true and bound to that final source" in witness
        for witness in row.witness
    )
    assert any("Round-3 final, Round-2 final and Round-1 rc.3 runtime receipts are superseded historical evidence and cannot retain eligibility" in witness for witness in row.witness)
    assert any("Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility" in witness for witness in row.witness)
    assert any("landed candidate truth, not an official receipt" in witness for witness in row.witness)
    assert any("pending emission and audit" in witness for witness in row.witness)
    assert any("W-APR-1" in witness for witness in row.witness)
    blockers = "\n".join(row.promotion.blocked_by)
    for phrase in (
        "P4 / EXT-F05 external host limit",
        "no graceful turn-end control channel",
        "closed_documented_external_limit",
        "stays shadow, parity blocked and ineligible",
        "never a claim of host-managed graceful termination",
        "fresh final Round-4 EV-BOUND-F05",
        "expected schemaVersion 2, comparison.result: match, all 16 predicates true, bound to the exact frozen Round-4 source",
        "is pending emission and audit",
        "Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility",
        "Fresh final Round-4 EV-RUNTIME-D7-CALLS on the exact frozen Round-4 source tree is pending emission and audit",
        "all 209 emitted predicates true and bound to that final source",
        "landed candidate truth, not a new official receipt",
        "cannot witness an installed live host/model turn actually ending",
        "keeps the gate shadow, parity blocked and ineligible",
        "Round-3 official, Round-2 and rc.3 receipts are superseded historical evidence and cannot retain eligibility",
    ):
        assert phrase in blockers, phrase
    side_effects = "\n".join(row.side_effects)
    assert "DSH cannot actually end the turn gracefully" in side_effects
    assert "shadow logs intent without enforcing, steering or ending anything" in side_effects

    receipt = _fresh_receipt(runtime_rel)
    predicates = _assert_receipt_identity(
        receipt, "EV-RUNTIME-D7-CALLS", "runtime-witnesses", ["D7", "F-05", "A11", "A14", "EXT-F05"]
    )
    # Historical official Round-3 runtime generation: all 209 emitted predicates
    # are structurally and semantically validated; it is not Round-4 evidence.
    assert len(predicates) == 209
    expected = receipt["expected"]
    assert expected["thresholds"] == {
        "allowCalls": [1, 2],
        "denyWithoutTurnStopCalls": [3, 4],
        "denyWithTurnStopCalls": [5, 6],
        "pinnedStopMinimumCount": 5,
    }
    assert expected["strictHostDecision"]["enforceDenyKeysExactly"] == ["kind", "reason"]
    assert set(expected["strictHostDecision"]["forbiddenKeys"]) >= {
        "continue", "stopReason", "stop_reason", "concludeTurn"
    }
    enforce = {call["index"]: call for call in expected["enforce"]["calls"]}
    shadow = {call["index"]: call for call in expected["shadow"]["calls"]}
    assert [enforce[i]["returned"] for i in sorted(enforce)] == ["next", "next", "deny", "deny", "deny", "deny"]
    assert [enforce[i]["turnStopIntent"] for i in sorted(enforce)] == [False, False, False, False, True, True]
    assert [enforce[i]["explicitGuidance"] for i in sorted(enforce)] == [False, False, False, False, True, True]
    assert all(shadow[i]["returned"] == "next" and shadow[i]["explicitGuidance"] is False for i in shadow)
    assert [shadow[i]["turnStopIntent"] for i in sorted(shadow)] == [False, False, False, False, True, True]
    limitations = "\n".join(receipt["limitations"])
    assert "cannot gracefully end an installed host turn" in limitations
    assert "EXT-F05 is a separate installed-host API proof" in limitations
    assert "installed-host graceful turn ending" in limitations
    assert "It does not claim pure helper unit coverage" in limitations

    boundary = _fresh_receipt(boundary_rel)
    boundary_preds = _assert_receipt_identity(boundary, "EV-BOUND-F05", "BOUNDARIES", ["EXT-F05"])
    assert len(boundary_preds) > 0
    for phrase in ("host", "graceful"):
        assert phrase in json.dumps(boundary, ensure_ascii=False).lower(), phrase
    current = _final_fingerprint(root)
    historical_pin = json.loads((root / "docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json").read_text(encoding="utf-8"))["codeBinding"]
    historical_sha, historical_count = historical_pin["sourceTreeSha256"], historical_pin["fileCount"]
    assert receipt["baseline"]["sourceTreeSha256"] == historical_sha
    assert receipt["baseline"]["sourceTreeFileCount"] == historical_count
    assert (historical_sha, historical_count) != (current["sha256"], current["fileCount"]), "Round-4 changes must invalidate the old pin"
    stale = json.loads(json.dumps(receipt))
    stale["baseline"]["sourceTreeSha256"] = "0" * 64
    stale["baseline"]["sourceTreeFileCount"] = max(0, historical_count - 1)
    assert (stale["baseline"]["sourceTreeSha256"], stale["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])
    forged = json.loads(json.dumps(receipt))
    forged["baseline"]["sourceTreeSha256"] = "f" * 64
    assert forged["baseline"]["sourceTreeSha256"] != current["sha256"]

    page = (root / "docs/platforms/dsh.md").read_text(encoding="utf-8")
    block = gates.extract_docs_block(page)
    assert block is not None
    assert runtime_rel in block
    assert boundary_rel in block
    flat_page = re.sub(r"\s+", " ", page)
    assert "Round-4 pre-freeze evidence status" in flat_page
    assert "Fresh final Round-4 receipts have not yet been emitted or audited at this checkpoint" in flat_page
    assert "on the exact frozen Round-4 source tree is pending emission and audit" in block
    assert "fresh final Round-4 EV-BOUND-F05" in block
    assert "Fresh final Round-4 EV-RUNTIME-D7-CALLS" in block
    assert "Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence" in block
    assert "Final official Round-3 runtime receipt" not in block
    claim_matrix = json.loads((root / "docs/conformance/claim-matrix.json").read_text(encoding="utf-8"))
    limit = claim_matrix["capabilities"]["control.turn.block"]["honestLimit"]
    for phrase in (
        "EV-RUNTIME-D7-CALLS",
        "EV-BOUND-F05",
        "not a host-managed graceful ending",
        "shadow never enforces, steers or ends the turn",
        "stays shadow, parity blocked and ineligible",
        "fresh final Round-4 EV-BOUND-F05 evidence is pending emission and audit on the exact frozen Round-4 source tree",
        "expected schemaVersion 2, comparison.result: match, all predicates true and bound to that final source",
        "Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility",
    ):
        assert phrase in limit, phrase


def test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope() -> None:
    """Round-4 pre-freeze: D8 stays shadow/blocked/ineligible; the on-disk Round-3 additive boundary receipt and manifest are validated historically against the superseded Round-3 pin while official Round-4 evidence is pending."""
    root = harness_root()
    tick = chr(96)
    row = matrix().by_id["validate_handoff"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "blocked", False)
    receipt_rel = f"{REM}/receipts/EV-BOUND-D08.json"
    assert any(receipt_rel in witness for witness in row.witness)
    assert any(
        "Fresh final Round-4 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json "
        "on the exact frozen Round-4 source tree is pending emission and audit; it must report schemaVersion 2, comparison.result: match, every emitted predicate true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence once emitted." in witness
        for witness in row.witness
    )
    assert any("Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence on this Round-4 tree and cannot retain eligibility" in witness for witness in row.witness)
    assert any("Only the newly emitted and audited final Round-4 receipt bound to that exact frozen source can prove the current boundary" in witness for witness in row.witness)
    assert any("pending emission and audit" in witness for witness in row.witness)
    assert any("W-APR-1" in witness for witness in row.witness)
    blockers = "\n".join(row.promotion.blocked_by)
    for phrase in (
        "product-scope external limit",
        "fresh final Round-4 EV-BOUND-D08",
        "expected schemaVersion 2, comparison.result: match, all predicates true, bound to the exact frozen Round-4 source",
        "is pending emission and audit",
        "Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility",
        "no DSH SubagentStop hook-control channel",
        "never supplied",
        "not promotable",
        "scoped UNSUPPORTED_VERIFIED",
        "adapter emits no runtime warning",
        "adapter emits no runtime warning and docs-only visibility is deliberate",
    ):
        assert phrase in blockers, phrase
    receipt = _fresh_receipt(receipt_rel)
    predicates = _assert_receipt_identity(receipt, "EV-BOUND-D08", "BOUNDARIES", ["EXT-D08"])
    assert len(predicates) == 11
    expected = receipt["expected"]
    assert expected["forwardedPayloadKeys"] == ["provider", "stopReason"]
    assert expected["adapterRuntimeWarnings"] == []
    assert "docs product-scope warning only" in expected["visibility"]
    observed = receipt["observed"]
    # EV-BOUND-D08 places the worker observation under observed.observation.
    observation = observed["observation"]
    assert observation["runtimeWarnings"] == []
    assert observation["adapterRuntimeWarningEmitted"] is False
    assert observation["forwardedPayloadKeys"] == ["provider", "stopReason"]
    assert "No adapter runtime warning emitted" in observed["externalLimit"]
    flat = re.sub(r"\s+", " ", json.dumps(receipt["scopeClaimsCovered"], ensure_ascii=False))
    for phrase in ("no Claude-Code SubagentStop hook-control channel", "observe-only", "documentation"):
        assert phrase in flat, phrase

    # Additive boundary receipts omit per-receipt source hashes by design; bind
    # the historical receipt through recorded bytes and the historical manifest
    # baseline, which must differ from the live Round-4 fingerprint.
    current = _final_fingerprint(root)
    historical_pin = json.loads((root / "docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json").read_text(encoding="utf-8"))["codeBinding"]
    historical_sha, historical_count = historical_pin["sourceTreeSha256"], historical_pin["fileCount"]
    manifest = json.loads((root / f"{REM}/manifest.json").read_text(encoding="utf-8"))
    assert manifest["baseline"]["sourceTreeSha256"] == historical_sha
    assert manifest["baseline"]["sourceTreeFileCount"] == historical_count
    assert (historical_sha, historical_count) != (current["sha256"], current["fileCount"]), "Round-4 changes must invalidate the old pin"
    entry = manifest["additiveReceipts"]["EV-BOUND-D08"]
    raw = (root / receipt_rel).read_bytes()
    assert entry["receiptId"] == "EV-BOUND-D08" and entry["lane"] == "BOUNDARIES"
    assert entry["path"] == "receipts/EV-BOUND-D08.json"
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
    assert entry["bytes"] == len(raw)
    inventory = {e["receiptId"]: e for e in manifest["receiptInventory"]["entries"]}
    assert inventory["EV-BOUND-D08"]["sha256"] == entry["sha256"]
    mutated = json.loads(json.dumps(manifest))
    mutated["baseline"]["sourceTreeSha256"] = "0" * 64
    mutated["baseline"]["sourceTreeFileCount"] = max(0, historical_count - 1)
    assert (mutated["baseline"]["sourceTreeSha256"], mutated["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])

    page = (root / "docs/platforms/dsh.md").read_text(encoding="utf-8")
    flat_page = re.sub(r"\s+", " ", page)
    assert "Round-4 pre-freeze evidence status" in flat_page
    assert "Fresh final Round-4 receipts have not yet been emitted or audited at this checkpoint" in flat_page
    assert "Fresh final Round-4 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json on the exact frozen Round-4 source tree is pending emission and audit" in flat_page
    assert "it must report schemaVersion 2, comparison.result: match, every emitted predicate true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence once emitted." in flat_page
    assert "Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence on this Round-4 tree and cannot retain eligibility" in flat_page
    assert "on the frozen Round-2 tree" not in flat_page
    assert receipt_rel in flat_page
    assert "forwards only " + tick + "provider" + tick + " and " + tick + "stopReason" + tick in flat_page
    assert "emits no runtime warning" in flat_page
    unsupported = (root / "docs/platforms/unsupported.md").read_text(encoding="utf-8")
    flat_unsupported = re.sub(r"\s+", " ", unsupported)
    assert "forwards only provider and stopReason" in flat_unsupported
    assert "deliberately emits no runtime warning" in flat_unsupported
    claim_matrix = json.loads((root / "docs/conformance/claim-matrix.json").read_text(encoding="utf-8"))
    stop_limit = claim_matrix["capabilities"]["event.agent.stop"]["honestLimit"]
    assert "EV-BOUND-D08" in stop_limit and "no runtime warning" in stop_limit
    assert "scoped UNSUPPORTED_VERIFIED" in stop_limit
    assert "fresh final Round-4 EV-BOUND-D08 evidence pending emission and audit on the exact frozen Round-4 source tree" in stop_limit
    assert "expected schemaVersion 2, comparison.result: match, all predicates true and bound to that final source" in stop_limit
    assert "Round-3 official, Round-2 final and Round-1 rc.3 boundary receipts are superseded historical evidence on this Round-4 tree and cannot retain eligibility" in stop_limit
    assert "pending emission and audit" in stop_limit
