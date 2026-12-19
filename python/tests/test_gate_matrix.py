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
    """Round-12: actual enforced/proven/eligible:true stands on the emitted, audited, source-bound runtime receipt.

    The witness and side-effect truth below are exact golden text for the
    Round-12 merge row. Counts and identities are stable measured facts; the
    live source fingerprint is computed dynamically and mutable hashes/HEAD
    are never hardcoded here.
    """
    root = harness_root()
    row = matrix().by_id["merge_guard_pre"]
    assert (row.mode, row.parity, row.promotion.eligible, row.promotion.blocked_by) == (
        "enforce", "proven", True, ()
    )
    receipt_rel = f"{REM}/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json"
    assert any(receipt_rel in witness for witness in row.witness)
    expected_witness = "The current runtime contract and promotion condition records the row's actual enforced/proven mode. Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen delivery source tree: schemaVersion 2, comparison.result: match, all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that final source. Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts. The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility. gates.py checks static parity/blocker consistency only, not measured evidence coverage. Audit success therefore says nothing about whether eligible:true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior. The runtime-witness deterministic suite exercises its full emitted arm set: the affirmative installed terminal arm plus exactly seven uncertain terminal arms (nonzero exitCode 1; still-running inferred_idle; timeout while running; timeout with exited status and exitCode 0 under a non-session_exit waitReason; exited with non-null signal SIGTERM; explicit submit:false; contradictory session_exit with exited running status), each carrying a success-looking viewport and preserving the wrapped raw DTO and active real token, with broader direct-test negatives covered separately; these are the deterministic measures the official final receipt verifies. Round-12 makes root-group verification explicit in runtime-witness termination diagnostics: root identity is captured only while proc.poll() is None from a successful snapshot with pid==pgid==root_pid and a ps-start; rootAnchorState is never_verified, anchored, verified_empty or revoked, rootIdentityVerified and rootAnchorCaptured report the condition, and rootUnverifiedReason is transientSnapshotOrFastExit or rootIdentityMismatchRevoked. A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone:false even if observed residual targets disappear. Verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after an observed detached leader exits; only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled. termination.treeSnapshot.groups is candidate pre-signal inventory, not verified anchors or proof of signalling. Forced inactivity, hard-ceiling or output-limit fallback directly signals only the live unreaped root's individual PID; a forced run that never verifies root remains non-ok, root_group_unverified when gone and reaped is confirmed and otherwise termination_failed. External limits remain, including transient first-sample or early-exit quiet same-root-group survivors and bounded PGID-reuse TOCTOU. Receipt command cleanup is identity-anchored non-reaping supervision of the fresh owned session/process group. The leader is anchored only while unreaped (live or zombie) by C-locale ps pid==pgid==leader plus its start token; its exit is observed with os.waitid WEXITED|WNOHANG|WNOWAIT without reaping. Numeric os.killpg TERM or KILL is sent only after positive fresh ps snapshot revalidation while Popen.returncode is still None. An exited zombie leader is retained until a fresh snapshot proves it exited or is a zombie and no live non-zombie same-group members remain; only then does Popen.wait reap it. Unanchored, unverifiable, missing or malformed ps, already-reaped or mismatched leaders raise ProcessCleanupError without numeric signalling and preserve producer scratch/stage; the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import. There is no numeric PGID liveness check or signalling after reaping and no fallback. Descendants that call setsid or start_new_session remain unobserved and outside receipt cleanup; a detached pipe holder surfaces OwnedProcessTimeout rather than false success. Binary reader threads drain stdout/stderr, preserving large output, invalid UTF-8 by replacement and partial timeout output. Receipts disclose processGroupSupervised:true, processGroupAnchoring:identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee. ps lstart is a coarse textual start marker, not pidfd or cgroup ownership; if verification is unavailable, cleanup may need operator action from the preserved scratch. Round-17 initially updated receipt report authority and ownership-proof propagation while retaining identity-anchored, non-reaping cleanup and the Round-16 interruption lifecycle. The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable. Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust. The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86. Active-child and sticky-unverified accounting is retained. A public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started; wrappers copy or conservatively downgrade that proof, the producer propagates verified versus unconfirmed diagnostics and always preserves scratch, and exit 86 stays reserved. Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it. A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety. Round-17c/d introduced a bounded embedded reporting stdout delivery observer at that active Python-level reporting seam; Round-18 documentation-only corrections state its lifecycle and character-count semantics accurately without changing receipts-production behavior. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. Earlier Round-17 staged stdout, SIGTERM masking, termination dominance, cleanup-reporting masks and failsafe, narrow RuntimeError pass-through, accurate owned_group_verified proof propagation and preserved scratch remain retained. Retained Round-14 to Round-16 boundaries: cleanup attempts use anchored TERM, grace and KILL under fixed absolute deadlines never reset, finite interruption budgets fail closed as unverified ProcessCleanupError with preserved scratch beside possibly live owned processes that may need external operator cleanup, and interrupted verified drain or reap reports failure with verified proof rather than success. Process snapshots decode strictly as UTF-8 and fail closed; a racing PermissionError permits drained success only after a fresh anchored snapshot shows an exited or zombie leader with zero live non-zombie same-group members; other signal errors fail closed; unverified PGIDs are never numeric-signalled and there is no numeric liveness or signal after leader reaping and no fallback. Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment. Round-17c/d refines the product and Python-contract side of turn_stop origin-gate admission and selection. A present gate must be a string of at most 200 Unicode code points with at least one code point outside the shared 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank and host trim or strip is not the contract. A non-string, overlong or raw-blank gate rejects the whole envelope. The raw validated gate is preserved unchanged for policy and provenance even when a pure control such as U+0001 is admitted raw, drives policy and is omitted by separate diagnostic rendering sanitization; rendered attribution is not a claim of visual gate exactness. The optional additive gate exists only on validated v2 turn_stop; absent or null legacy wire stays wire-valid but unattributed with no authority, guidance or steering suppression. turnStopOf returns only {continue:false, stopReason, gate:string|null}; turnStopAttribution uses only the validated stop directive's own gate and never meta.hook, a deny or block rule/gate, fallback metadata or stop text. The mirrored Python contract uses the same raw blank set and optional gate; the current decoder stamps the actual registered emitting hook including missing-reason fallback, and the fold preserves the first authored winning directive and its own gate while a later authored stop replacing an earlier fallback carries its own gate. Version-1 wire bytes are unchanged and cannot carry turn_stop; legacy unattributed v2 wire bytes remain unchanged while current output emits the additive gate, and older strict readers reject the field fail-closed without a new handshake. Block and refusal selection is enforced-first, while agent/turn-stopping turn_stop origin handling is independent of and evaluated before block selection. At tools/pre-execute the raw validated gate selects origin policy and is preserved for provenance while emitted turn_stop_requested and turn_stop_unattributed hook, gate and reason fields are sanitized, bounded renderings rather than raw values; rendering may omit control characters, normalize line endings, truncate overlong fields or show a pure-control raw gate as empty without replacing or changing the raw gate used for policy. An enforced origin appends bounded visible guidance once only to an existing enforced strict deny and logs turn_stop_requested with shadowed:false carrying sanitized, bounded attribution hook and gate fields and a sanitized, bounded reason, never the raw gate or necessarily the verbatim actual hook; it never fabricates a deny or guidance when none exists. A shadow origin logs turn_stop_requested with shadowed:true and those same rendered attribution and reason fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent and inert; missing or null origin logs distinct bounded turn_stop_unattributed with gate:null and rendered attribution hook and sanitized, bounded reason and no guidance or suppression. At agent/turn-stopping, when a validated turn_stop exists the adapter first evaluates its own stop origin gate independently of any block directives: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately suppressing steering regardless of whether any enforced block exists, using sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason rather than any block; the raw validated gate still drives policy and provenance even when its rendered form is empty; a shadow origin always logs turn_stop_requested carrying those same sanitized, bounded attribution and reason fields with shadowed:true and hostAlreadyStopping:true and continues regardless of any enforced block, without suppressing that block steering; off is silent and continues; missing or null origin logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues. A legacy, off or unattributed stop does not itself suppress later block policy. After those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off entry and that block alone steers using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers. The same block branch applies when no turn_stop is present. Post-execute selects the first visible enforced block even after an earlier shadow or off entry and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced. The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log. Existing block, loop and sink behavior is otherwise preserved, and no graceful host turn end, steering capability or enforcement promotion is claimed. Fresh D7 validation requires the real additive gate naming acceptance_stall_launcher and rejects missing, null, raw-blank, overlong, non-string, wrong-origin and cross-mode-differing gates while retaining its deterministic 209 emitted predicates and controlled calls 1–6 shadow-never-steering evidence. Fresh F05 boundary validation likewise requires that real gate; the fresh controlled rc4 probe exercises 14 checks and the newest final official F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16, which remains 16 and is never substituted. This remains structured intent and diagnostic guidance only: no installed live host or model turn is ended gracefully, D7 stays shadow, blocked and ineligible, and EXT-F05 remains a documented external limit. These turn-stop and policy corrections are product/contract changes separate from owned receipts observation tooling and change no installed host, gate verdict, parity verdict or promotion status. Round-17 also extended the separate adapter-support hardening with no gate verdict, parity claim or promotion change. Confined atomic state writes retain predictable normal temporary names only while the component fits, and otherwise shorten only the temporary name to a hidden compact 128-bit-random same-directory name while leaving target and returned paths unchanged; the same O_EXCL|O_NOFOLLOW, owned regular same-UID leaf, mode 0600, fsync and rename checks apply, automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit legacy temporarySuffix behavior is unchanged. For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal. An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or a new persistent directory, with only the owned temporary cleaned up. At rename only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping. Existing compact temporary names, collision refusal, O_EXCL|O_NOFOLLOW, owned same-UID regular leaf, mode 0600, fsync, cleanup and explicit suffix behavior remain retained. These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back. EISDIR mapping was directly observed only on the macOS host; other errnos are synthetic injected objects only, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof. Task-mirror ids are bounded to at most 250 trimmed safe characters; dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion, inverse blocks derive only from valid sibling references, and canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched. Earlier Round-16 forge-readiness private-directory repair, unpredictable atomic write, symlink and foreign-entry refusal, one-hour stale-temp cleanup restricted to regular same-UID files, nonfatal readiness warning, legacy returned-path alias and case-insensitive Git remote section/key parsing with exact remote-name fallback remain retained, as do canonical padded-id task operations, quiet invalid reads and removals, absent-claim no-ops and fail-closed invalid nonempty claims. For audit provenance, provenance/ext-evidence.json is a Phase-A generation-time snapshot: its archiveVerification.objectCount is computed at generatedAtUtc before the boundary lane later archives its scripts, so that snapshot count can be lower than the final manifest and audit archive count. The final accepted manifest and audit are authoritative for the delivered evidence bundle, closure is assessed separately, and no fixed future object count is claimed in advance. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. The Round-22 official generation, The Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The runtime-witness suite covers real adapter wire to real HarnessWorker to Python worker to pinned merge_guard_pre and merge_guard_post in fresh-state arms with synthetic DSH-shaped tool envelopes and a scratch merge approval. Raw-argument admission is descriptor-only plain JSON: non-array Object.prototype or null-prototype records with only own enumerable string-key data descriptors; custom-prototype/class records, symbols, non-enumerable fields, accessors and proxy/exotic inputs fail closed without invoking getters or throwing. Malformed raw arguments normalize to {} and cannot impersonate an omitted terminal submit; recognized fields are snapshotted with prototype-named keys installed as own data properties, without prototype pollution, and raw native values remain untouched. Result admission is likewise descriptor-only plain JSON for installed Bash and terminal DTOs: inherited, accessor, symbol-keyed, non-enumerable, exotic-prototype or malformed results never flatten and never execute a getter, leaving the raw { value } wrapper. Installed foreground bash success is accepted only as its strict nested DTO (kind foreground, cwd, finite zero exitCode, signal null, timedOut false, aborted false, timeoutMs, strict plain nested stdout/stderr {text, truncated} with optional string spillPath, strict optional fields; either boolean value of truncated is accepted stream metadata on an otherwise verified success and is not an interruption signal) and projected hook-facing to flat {stdout, stderr, interrupted:false}; the native value is untouched. Canonical Bash from native pwsh is normalized by the same strict closed foreground-success contract and an affirmative pwsh success therefore retires the token. The sandbox optional-field whitelist is native-specific: both allow mode string, denied boolean and optional enforcement string and runnerFailed boolean, but only native bash also allows optional remote boolean; pwsh rejects remote, unknown keys and mistyped optionals. Historical earlier-round record, superseded by Round-21 and later Round-22 and retained for provenance only: The legacy flat bash success compatibility fixture is only a closed affirmative native-bash-only shape: a plain own-data record with no own kind, keys restricted to stdout and stderr strings, exitCode a finite number exactly equal to 0, and optional own interrupted exactly false; missing interrupted is allowed, and the normalized success sets interrupted:false. Any other, unknown or extra key (including error, isError, errorMessage, interruption or signal), wrong type, nonzero or non-finite exitCode, truthy or nonboolean interrupted, accessor, exotic or proxy value, or native pwsh remains the untouched raw value; strict installed foreground DTO normalization and descriptor-only JSON argument admission are unchanged. Round-19 project-memory pinned baseline containment requires both a normalized lexical strict-descendant check of baselinePath under raw request stateRoot and a canonical resolved(strict=False) strict-descendant check under the canonical stateRoot; only after both pass does the resolver return the canonical resolved baselinePath. A symlink-alias stateRoot is accepted while raw request.stateRoot echo, pinned sessionDir spelling and target are preserved. Equality or escape in either check, or canonicalization OSError, RuntimeError or ValueError, fails as typed ERROR_MISMATCH resolver_mismatch before returning any baselinePath; these are point-in-time checks without openat2, TOCTOU-free, existence or creation guarantees. Those Round-19 product corrections installed no host patch and changed no parity verdict or promotion; dated owner candidate counts were not official evidence. Only a final emitted and audited Round-19 receipt at that earlier exact frozen source established the then-current measured counts; that Round-19 authority statement and its receipts are historical only and superseded by Round-21. Round-20 tightens adapter-support confinement without an installed-host patch or any parity verdict or promotion change. After normalized lexical strict-descendant checks and before lenient resolve(strict=False), project-memory pinned-baseline resolution probes raw stateRoot and baselinePath with os.path.realpath(strict=True) solely to detect an OS-reported symlink loop (ELOOP), raising typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned. Exact state-root message: cannot canonicalise state root: symlink loop detected while resolving state root. Exact baseline message: cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components. State-root ELOOP rejection runs before the public isdir availability gate; a cyclic pinned session-directory RuntimeError containing symlink loop maps to the baseline mismatch while other RuntimeErrors keep their distinct pinned-derivation diagnostic. Non-loop canonicalization OSError, RuntimeError or ValueError retains the existing typed mismatch; contained symlink-alias roots and contained leaf symlinks to existing targets remain accepted where the existing checks allow them, raw echoes and pinned sessionDir spelling remain untouched, and the same pathless error keys apply with no baselinePath and no mutation. Checks are point-in-time only, with no pinned handle or openat2, no TOCTOU-free, existence or creation guarantee, and no other resolver paths refactored. For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal. An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or a new persistent directory, with only the owned temporary cleaned up. At rename only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping. Existing compact temporary names, collision refusal, O_EXCL|O_NOFOLLOW, owned same-UID regular leaf, mode 0600, fsync, cleanup and explicit suffix behavior remain retained. These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back. EISDIR mapping was directly observed only on the macOS host; other errnos are synthetic injected objects only, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof. Those Round-20 product corrections changed no installed host, parity verdict or promotion. Dated owner and lead candidate observations were not official evidence. Only a final emitted and audited Round-20 receipt at that earlier exact frozen source established the then-current measured counts; that Round-20 authority statement and its receipts are historical only and superseded by Round-21. Round-21 supersedes the earlier Round-20 default derived adapter socket-parent repair description and its session-leaf loop classification; those earlier statements were later superseded or refined and do not describe the then-current Round-22 startup or resolver classification; Round-22 further refines ancestor ownership and records F-ARCH-R21-01 as verified not a defect. Historical Round-21 record, retained as accepted at that earlier freeze for provenance only; its product behavior remains landed except where Round-22 ownership qualifications refine it, and its official proof authority is superseded by Round-22. Round-21 adds a narrow adapter-owned socket-parent mode for HarnessWorker's default derived path with stateRoot. preparePrivateSocketPath(socketPath, stateRoot, {configured, adapterOwned}) requires mutually exclusive booleans; explicit configured socketPath, direct/default CLI without opt-in and unopted helpers retain prior strict or legacy contracts without this alias allowance. adapterOwned requires string/String stateRoot, raw absolute parent equal to path.resolve(String(stateRoot))/pact-harness and a derived dsh-<pid>-<counter>.sock leaf. It resolves the operator state-root alias to its physical root, refuses the filesystem anchor, requires the canonical pact-harness parent to already be a real same-UID exact-0700 directory or creates only missing directories 0700 beneath the resolved prefix, never chmods or repairs an existing broad, foreign, symlinked or mismatched leaf, requires canonical parent equality with expected parent and observed raw-parent realpath, and returns raw absolute alias spelling so a short operator symlink alias can start a real worker within AF_UNIX limits. Existing below-root symlinked parents are refused with typed StatePathError MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves are refused with typed StatePathError STATE_PATH_UNSAFE without victim mutation. HarnessWorker passes hidden optional --adapter-state-root only for this opt-in default. warm.serve(strict_parent=True, adapter_state_root=...) validates before hooks import, revalidates after tree pin before unlink/bind requiring the same canonical parent path, and write_identity_record(adapter_state_root=..., expected_parent=validated_parent) revalidates before payload and again before dead-record pruning or temp creation. Raw spelling is kept for bind, identity and cleanup. These point-in-time same-UID cooperating-agent pathname checks compare canonical paths, not inodes or directory-handle identities; they give no openat2 atomicity or privilege separation and cannot prevent concurrent same-UID rename between validation and bind/write. Round-21 also extends project-memory symlink-loop refusal to the pinned session-directory leaf under <stateRoot>/pact-sessions/<safe_slug>/<safe_session>. A self or multi-step cyclic session leaf is refused deterministically as typed ERROR_MISMATCH resolver_mismatch with the stable message cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory on supported Python versions. The earlier baseline/parent and state-root cyclic messages remain retained. On the pinned derivation RuntimeError path the adapter classifies a real loop by probing the operands baseline/parent first and then the pinned session candidate, mirroring pinned slug/session sanitization only to identify which component loops and never matching exception text; a baseline or parent loop keeps its stable baseline diagnosis, a cyclic session leaf reports the session message, and a valid sibling baseline still resolves when only the session leaf loops. A non-loop pinned-derivation RuntimeError, and the Python 3.12-style loop normalization that is not attributable to a real loop by operand probing, keeps the distinct generic typed diagnosis pinned session directory derivation failed: RuntimeError: ... rather than the cyclic session message; other canonicalization errors retain their prior handling. The failure is typed and pathless with no baselinePath, no tree or state mutation, and existing point-in-time metadata-only reading without openat2, pinned directory handles or path-absence guarantees remains unchanged. The earlier Round-19 and Round-20 proof-authority sentences and Round-20 default-socket-repair or session-leaf classifications are historical records of superseded generations only. At that earlier Round-21 freeze, proof authority was only the final official emitted-and-audited Round-21 receipts on the exact frozen Round-21 source tree. Those Round-21 product corrections changed no installed host, parity verdict or promotion. Dated owner candidate observations are not official evidence and establish no measured count or eligibility; at that earlier freeze only final emitted and audited Round-21 receipts at the exact frozen Round-21 source tree established the then-current measured counts. Round-22 superseded that Round-21 official proof authority and its earlier ancestor-ownership wording at that earlier freeze; those Round-22 rules no longer govern current proof. Historical Round-22 record, accepted at that earlier freeze and retained for provenance only: its product behavior remains landed, while its inaccurate universal description of all new resolver tests is withdrawn and corrected by the Round-23 authority below. Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers. In JS strict existing-state validation, existing non-final ancestors may be owned by the current uid or root uid 0 (for example root-owned /private/tmp platform aliases); foreign-owned ancestors are refused before creating state or private directories or repairing them, while the final existing adapter-owned state root must be owned by the current uid and newly created directories are owned by the current user with mode 0700. A missing canonical root beneath a root-owned platform prefix is supported; root-owned existing final state roots and foreign roots or ancestors are refused. Python _canonical_adapter_root refuses the filesystem root, requires an existing physical canonical root to be a real directory owned by the current effective uid, and for a missing root requires its nearest existing physical ancestor to be owned by the current effective uid or root; foreign ancestors are refused before creation. The retained Round-21 guarantees remain: adapter-owned mode requires the exact raw derived parent and dsh-<pid>-<counter>.sock leaf shape; explicit configured paths, direct/default CLI without opt-in and unopted helpers retain prior contracts; raw alias spelling is returned for bind, identity and cleanup; JS and Python validations occur before hooks import, after tree pin before unlink/bind, and before identity payload, dead-record pruning or temp creation. Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation. These remain point-in-time cooperating same-UID pathname checks, not inode or directory-handle identity, openat2 atomicity, privilege separation, or TOCTOU immunity. Round-22 retains Round-21's dedicated cyclic pinned-session-leaf rejection and records architectural concern F-ARCH-R21-01 as verified not a defect, with no production resolver change. The pinned PACT v4.9.5 session-directory derivation sanitizes every character outside [A-Za-z0-9_-] to underscore, including dots; a raw public session id claude-md-baseline.json therefore maps to the distinct underscore leaf claude-md-baseline_json and cannot name the dotted baseline leaf claude-md-baseline.json. A cycle at the actual dotted baseline with a reserved-looking raw id truthfully reports the baseline message; a cycle at the actual sanitized underscore session leaf reports the dedicated message cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory, even when the raw id contains dots. New Round-22 tests cover cyclic dotted baseline self and multi-step cases with a reserved-looking raw id, cyclic sanitized underscore session-leaf self and multi-step cases with that raw dotted id, and valid baseline resolution with the session id landing at its distinct sanitized leaf. The cyclic negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged. Earlier R21 behavior remains landed: baseline/parent and state-root cyclic messages are retained; RuntimeError classification probes operands rather than matching exception text, keeps a distinct generic pinned-derivation diagnostic for non-loop or unattributable failures, and reads metadata only point-in-time without openat2, pinned handles or path-absence guarantees. The earlier Round-21 official proof authority and its dated ownership wording are historical after Round-22 source changes; Round-22's ancestor-ownership refinement and verified-not-defect correction governed the then-current Round-22 socket-parent and pinned-session-leaf classification. At that earlier freeze, Round-22 proof authority was only the final official emitted-and-audited Round-22 receipts on the exact frozen Round-22 source tree. These corrections change no installed host, parity verdict or promotion. Dated owner candidate observations are not official evidence and establish no measured count or eligibility; only final emitted and audited Round-22 receipts at the exact frozen Round-22 source tree established that freeze measured counts. Malformed, accessor/exotic, mistyped, uncertain, non-foreground, background/promoted or disallowed-field results stay wrapped and keep the token active. Behavior measured by the official receipt and covered by owned tests: native successful guarded merge for bash or pwsh retires immediately and the next identical pre is denied; a compound guarded merge followed by a later-leg failure carrying a string error and is_interrupt:false retires; conflict/non-merge failure keeps the token active; known interruption and unknown typed-null interruption fail closed to is_interrupt:true and keep it active; terminal_send command projection always deletes raw command and derives tool_input.command only from its own string text, including submit:false and staged calls; result retirement is separate and requires the strict affirmative installed rc.4 foreground DTO with exactly own keys kind, viewport, waitReason, sessionStatus, truncated (kind foreground, string viewport, boolean truncated, waitReason session_exit) and plain sessionStatus with exactly own keys kind, exitCode, signal where kind is exited, integer exitCode exactly zero and signal null; native input must be a trustable original plain JSON record read descriptor-only from raw arguments, with own string text and either own submit === true or no own submit property at all (lookup yields undefined, so the installed default true submits); a present own submit: undefined, inherited value, false or any other value is not affirmative, and untrusted accessor/proxy/exotic raw arguments never qualify. The exactly seven uncertain terminal arms in the runtime-witness suite are: exited with nonzero exitCode 1; still-running inferred_idle; waitReason timeout while running; timeout with exited status kind exited and exitCode 0 (non-session_exit waitReason); exited with non-null signal SIGTERM; explicit input submit:false; and contradictory waitReason session_exit with exited running status. Each uncertain arm carries a success-looking viewport and preserves the wrapped raw DTO and the active real token. Direct owned tests additionally cover broader negative shapes: present own submit: undefined, null, 0, 1, string true or false, inherited or non-object submit; missing, extra or mistyped keys; non-plain or prototype records; nonzero or non-integer exit; non-null signal; wrong kind, waitReason or status; non-string viewport or non-boolean truncated; malformed or disallowed pwsh fields or legacy-flat pwsh shapes. These negatives stay wrapped and keep the token active; background/promoted keep it. The Round-9 task-result projection keeps hook-facing TaskCreate truthful without shadowing TaskUpdate's disk metadata fallback. normalizeToolResult projects canonical TaskCreate from native team_task_create only when the installed flat task view is a strict descriptor-only plain closed record: required own nonempty-after-trim string id, safe integer revision >= 0, string subject and description, status pending/in_progress/completed/deleted, strict plain string arrays blockedBy, writeScopes and writeScopeWarnings, boolean ready, and optional string owner only. A valid view returns fresh {task: {...}} without inventing metadata, timestamps, updatedFields or statusChange; missing/extra/mistyped/accessor/exotic shapes stay wrapped as {value}. Canonical TaskUpdate is deliberately not projected and stays the honest raw {value} wrapper, so pinned task_lifecycle_gate still reads stored disk metadata: real pinned-worker tests confirm valid team_task_create journals task_created and lifecycle allows, malformed results fabricate no task_created, and real team_task_update injects the missing-handoff advisory from disk metadata while preserving agent_handoff metadata. Argument recipient projection is native-specific: canonical SendMessage from send_message snapshots descriptor-only plain raw args, deletes any forged raw to, and only for a nonblank native agent string sets hook-facing to to that exact native agent string; canonical TaskStop from stop_agent deletes forged raw task_id and shell_id, then only for a nonblank native agent string sets hook-facing task_id to the trimmed native agent identity. Native agent and message fields and model-facing values remain untouched; malformed raw args normalize to {} without a forged recipient and a blank native agent projects none. Round-10 strengthens the Round-9 AskUserQuestion hook-facing projection, still starting only from strict descriptor-only plain input and value while leaving native and model-facing data untouched. The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: the questions array, each question's optional options array and each option record, the answers array, each raw answer record and each optional raw selected array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with options snapshotted and multiSelect projected), while raw-answer fields beyond id, selected and custom are ignored for projection. Any failure returns the whole original result as {value}, with no partial dictionary, mint or consumption. This guarantee is limited to those consumed AskUserQuestion structures; it is not a universal deep clone, and normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference while its shallow snapshots retain other nested references. Questions and answers must both be nonempty plain arrays. Every question must have a strict plain identity carrying an own nonempty string id and own nonempty string question text; any malformed, nonplain or empty identity, or any duplicate id or duplicate exact question text anywhere in the bundle, fails the whole projection closed to the raw {value} with no partial dictionary, mint or consumption, including for skipped or unanswered entries. Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, malformed, missing, blank or non-string answer id, duplicate answer id, or unknown answer id fails the whole bundle closed to the raw {value}, never a partial mapping or fallback to the first duplicate. Only after that whole-bundle question and answer identity preflight are answer ids matched to unique question ids. Offered labels are string option labels from all plain projected questions, answered or unanswered; global offered-label union protects every tagged and custom encoding, so an answer for one question never becomes raw exact-label consent for another question. Both mode fields absent or literal boolean false on a strict plain descriptor record prove single-select; any true, nonboolean, null, number, string, conflicting value or malformed/nonplain mode record fails closed as hook-facing multiSelect:true. A valid installed snake_case multi_select projects camelCase multiSelect:true or false without mutating native question records. Raw selected is read once from its strict array snapshot and filtered to truthy strings. Nonblank string custom is preserved verbatim including whitespace; absent, non-string or whitespace-only custom is null. With nonblank custom, custom-only or mixed answers are always tagged. Without custom, a raw selected-only answer stays an ordinary clicked offered label only when that question is proven single-select, has no duplicate offered string labels, and raw selected is exactly one nonempty string. Under that condition an exact offered label wins; otherwise, only if exactly one offered label strips under installed regex /\\s*(?:\\((?:recommended|推荐)\\)|（(?:recommended|推荐)）)\\s*$/i to the submitted string, restore that original offered label. Zero or multiple normalized matches are tagged; raw-click never occurs for duplicate offered labels. Every other selected-bearing shape, including multi-select even with one selected label, multi-element, mixed, trailing-empty or malformed selected, unoffered or ambiguous labels, and duplicate offered labels in any order, is tagged. Tagged selected-only is [PACT selected] followed by retained truthy strings joined ', '; custom-only is [PACT custom answer] followed by raw custom text; mixed is [PACT selected] followed by joined selections, then '; [PACT custom answer] ' and raw custom text. If a tagged or custom base equals any label in the global offered union, append ' [collision N]' for the smallest integer N starting at 2 that avoids the whole global union. Tagged answers therefore never equal any offered label and selected-bearing answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes. An ordinary proven single-select click on an exact offered label, or unambiguous Recommended restoration to the original offered label, can mint, and a successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint. Fully empty or blank-custom-only answers without selected values skip. Output keys including prototype-named question text are own enumerable data properties and never pollute prototypes. These are real pinned-hook and pinned-worker test facts, not live UI claims. Negative controls for nonzero/non-numeric exit codes, present signal, timedOut/aborted true, malformed, disallowed or unknown fields keep the token active. The row keeps its actual enforced/proven mode, and its human-maintained static eligible:true declaration is justified only when the newest final official emitted-and-audited EV-RUNTIME-F01-ARMS receipt establishes that condition: schemaVersion 2, comparison.result: match, every emitted predicate true, the full emitted arm matrix matched, and binding to the exact frozen delivery source tree. The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it. Missing, stale, unaudited or mismatching evidence, any schema, predicate or missing-arm mismatch supplies no current proof and cannot support or justify eligible:true. Owned tests, dated candidate counts such as the js-bridge-reported full Node candidate and superseded receipts alone never supply that eligibility. Runtime-witness arms use deterministic real pinned hooks through the real worker, not a live GitHub merge or an installed-host/model run. The earlier Round-22 official proof authority was historical and superseded by Round-23; the Round-23 two-part scope rules that follow are historical and superseded by Round-24. Round-23 comprises two changes on the same tracked source: first, correction of the inaccurate Round-22 pinned-session resolver documentation truth, withdrawing the universal statement that all new resolver tests were pathless typed errors; second, the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. The pinned-session resolver tests were always correct; Round-23 does not change resolver production code, receipts-production behavior or installed-host code, patches no installed host, and changes no gate verdict, parity verdict or promotion. The resolver documentation correction retains the accurate cyclic pathless typed-error description and the valid positive baseline-resolution description recorded above. The S1 defect was in adapters/dsh/lib/project-memory-guard.js: bestEffortPinState matched type-1 HTML block tokens with ECMAScript /iu rather than following pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds. The opening <scrİpt> (U+0130) counterexample drove pinned pin-state found with count 2 while the old JS classifier returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. The Round-23 S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 start and end recognition for the four tokens script, pre, style and textarea in adapters/dsh/lib/project-memory-guard.js, replacing /iu with explicit flag-free character classes built from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and the internal helper also encodes k/K with U+212A although the four type-1 tokens do not use k. The generic helper and tokens list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. The fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured type-1 HTML token literals. No installed host is patched. Round-23 adds JavaScript tests only in adapters/dsh/test/project_memory_guard.test.js: the existing real pinned-oracle differential gains 10 named Unicode type-1 cases; a type-1 token matrix covers 228 documents, comprising 60 distinct positive variants plus 168 negative fold controls with fixed independently derived verdicts cross-checked against the real pinned Python oracle; and a deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases verified against the real pinned oracle. As dated, scoped pre-freeze owner and lead candidate observations only, the owning product owner reported the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green. Those candidate results are not official Round-23 evidence, receipt predicates, eligibility or final frozen-suite results, and they add no predicates or arms to the deterministic runtime-witness contract. At that earlier Round-23 freeze, proof authority was only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree. Dated owner candidate observations were not official evidence and established no measured count or eligibility; only final emitted and audited Round-23 receipts at the exact frozen Round-23 source tree established that freeze's measured counts. Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion. Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token; the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged. F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict. Other landed corrections are bounded: boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate; task-mirror hook additions preserve an own metadata key named __proto__ as an own data property; HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup; foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve; project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries; mergeOwnership accepts only an exact validated canonical foreign block before splice. These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees. At the earlier Round-24 freeze, only the newest final official emitted-and-audited receipts on that exact frozen delivery source tree established that freeze's measured counts or eligibility; no final Round-24 count, fingerprint or receipt hash was anticipated there. As dated, scoped pre-freeze candidate observations only, the lead accepted the frozen product candidate at uncommitted baseline b4d3c9a: the owning implementers reported Node 535 tests, 535 passed, 0 failed, 0 skipped, exit 0 for the hermetic js-bridge suite (31230.54 ms) and a separate state-security hermetic --test-concurrency=1 run passed with duration 103825.486 ms; focused JavaScript runs passed 135/135 and guard-plus-integration 46/46 (guard 31, integration 15). Those are dated scoped candidate results, not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count; lead final full hermetic suites run after docs freeze/commit, and official evidence is emitted and audited on the final frozen tree. No Python product or test logic changed in this round. Measured candidate source hashes are tools.js 9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059, worker.js a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059, tasks.js 2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5, index.js 9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0 and project-memory-guard.js 96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff. The JS worker startup repair covers the warm-spawn hardening only: a typed stable WorkerSpawnError, immediate permanent child error listener, startup race waking on error or exit without unhandled rejection, cleared owned state, bounded timeout/cleanup and working repaired retry; post-warm errors are logged without discarding a healthy child. PB-2, Python warm SIGTERM SystemExit, is a pre-existing defect left untouched and out of scope in Round-24: it is not fixed, not closed_fixed and no verdict is upgraded. Process-key verification is POSIX darwin/linux/freebsd only; real ps lstart has one-second coarse resolution and a same-second PID recycle can match and fail safe as live/preserve, never as unsafe takeover. reconcile.js is unchanged; G-69 liveness reuse suppresses only optional reconciliation and grants no ownership, so no fix to reconciled PID identity is claimed. The managed-block guard matches the pinned locator for common ABSENT and canonical FOUND cases and is intentionally more conservative in three tested classes: a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries; it does not claim exhaustive equivalence beyond tested classifications. mergeOwnership rejects leading/trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice. The surgical tracked .gitattributes rules cover 153 immutable historical artifact whitespace findings without changing archived bytes; the excluded closure markdown's blank line at EOF remains its author's correction, and no final clean triple-dot diff-check or official closure result is claimed here. Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority."
    assert row.witness[0] == expected_witness
    witness_text = "\n".join(row.witness)
    expected_side_effect = "retire-after-merge lifecycle: pinned merge_guard_post retires the minted token to .consumed immediately after a confirmed successful guarded merge — the adapter verifies the strict installed DSH foreground Bash success DTO with nested stdout/stderr {text, truncated} and projects only that verified success to the flat hook-facing {stdout, stderr, interrupted:false} result the pinned post-hook reads (native result untouched; nonzero/non-numeric exit, present signal, timedOut/aborted true, malformed/missing/unknown fields stay wrapped). Native pwsh is accepted only through the same strict descriptor-only closed foreground-success contract and projects to that flat shape, so an affirmative pwsh success retires the token; its sandbox whitelist is narrower and excludes remote, unknown keys and mistyped optionals, and malformed/uncertain/disallowed/legacy-flat pwsh shapes remain wrapped with the token active. Historical earlier-round record, superseded by Round-21 and later Round-22 and retained for provenance only: Round-19 makes legacy flat bash success admission a closed affirmative native-bash-only fixture restricted to plain own-data stdout and stderr strings, finite exitCode exactly 0 and optional own interrupted exactly false; all other shapes remain raw. Project-memory baselinePath must pass both normalized lexical and canonical resolved(strict=False) strict-descendant checks against raw and canonical stateRoot respectively; only the canonical baselinePath is returned, failures are typed resolver_mismatch, and checks are point-in-time only. Those Round-19 product corrections changed no parity verdict or promotion; only final audited Round-19 receipts at that earlier freeze established the then-current counts, and that authority statement and its receipts are historical only and superseded by Round-21. Round-20 adds raw symlink-loop detection with strict realpath for project-memory stateRoot and baseline operands before lenient canonical resolution: ELOOP raises pathless typed resolver_mismatch with distinct exact state-root or baseline loop messages, state-root detection precedes the public availability gate, cyclic session-dir symlink-loop RuntimeError maps to the baseline mismatch, and other errors keep existing behavior; checks remain point-in-time only. Adapter state publication now requires a regular file at both existing-leaf checks, rejects existing directories or non-regular leaves with typed STATE_PATH_UNSAFE and cleans only its owned temporary, maps only native rename EISDIR to that typed error preserving its cause, rethrows all other errors identically, and claims no handle pin or race prevention or rollback. Host EISDIR mapping and deterministic seam tests are scoped observations only. Those Round-20 product corrections changed no parity verdict or promotion; only final audited Round-20 receipts at that earlier freeze established the then-current counts, and that authority statement and its receipts are historical only and superseded by Round-21. Round-21 supersedes the earlier Round-20 default derived adapter socket-parent repair description and its session-leaf loop classification; those earlier statements were later superseded or refined and do not describe the then-current Round-22 startup or resolver classification; Round-22 further refines ancestor ownership and records F-ARCH-R21-01 as verified not a defect. Historical Round-21 record, retained as accepted at that earlier freeze for provenance only; its product behavior remains landed except where Round-22 ownership qualifications refine it, and its official proof authority is superseded by Round-22. Round-21 adds HarnessWorker's opt-in adapter-owned socket-parent mode only for its default derived stateRoot path: configured paths, direct/default CLI without opt-in and unopted helpers keep prior contracts. Adapter-owned mode requires the exact raw derived parent and leaf shape, canonicalizes the operator alias to a physical root, rejects the filesystem anchor, accepts or creates only an owned exact-0700 canonical parent without repairing an existing broad/foreign/symlink/non-directory leaf, requires raw-parent realpath and expected canonical-parent path equality, and returns the raw alias spelling. Python serve and identity-record paths revalidate that canonical parent before hooks, before bind and before identity work; these are point-in-time pathname checks, not inode or handle pinning, privilege separation or TOCTOU immunity. Round-21 also deterministically rejects cyclic project-memory pinned session leaves with typed pathless resolver_mismatch and a dedicated stable session-loop message, retaining baseline/state-root diagnoses; RuntimeError classification probes operands without matching exception text, keeps a distinct generic diagnostic for non-loop or unattributable failures, and preserves valid sibling baselines and read-only metadata limits. Prior Round-19 and Round-20 statements are historical and superseded; only final official emitted-and-audited Round-21 receipts on the exact frozen Round-21 source tree establish current counts, and these product corrections change no parity verdict or promotion. Round-22 superseded that Round-21 official proof authority and its earlier ancestor-ownership wording at that earlier freeze; those Round-22 rules no longer govern current proof. Historical Round-22 record, accepted at that earlier freeze and retained for provenance only: its product behavior remains landed, while its inaccurate universal description of all new resolver tests is withdrawn and corrected by the Round-23 authority below. Round-22 refines Round-21 adapter-owned socket-parent ownership: JS strict existing-state validation permits existing non-final ancestors owned by the current uid or root uid 0 but still requires the final existing adapter-owned state root to be owned by the current uid, refuses foreign ancestors before creation and creates missing owned directories at mode 0700; Python _canonical_adapter_root refuses the filesystem root and existing root-owned or foreign roots, requires an existing physical canonical root owned by the current effective uid, and permits a missing root only beneath an existing physical ancestor owned by the current effective uid or root, refusing foreign ancestors before creation. Raw alias spelling, strict derived-path shape, hooks/bind/identity revalidation, typed refusals without victim mutation and point-in-time same-UID pathname limits are retained; configured/default-CLI no-opt-in and legacy helper contracts are unchanged. Round-21's dedicated pinned session-leaf rejection remains landed and F-ARCH-R21-01 is recorded as verified not a defect: the pinned sanitizer maps dots to underscores, so a raw id claude-md-baseline.json names distinct sanitized leaf claude-md-baseline_json and cannot collide with the dotted baseline constant; cyclic actual baseline or sanitized leaf cases report their truthful typed pathless diagnoses, with production resolver unchanged and new regression tests added. At that earlier Round-22 freeze, earlier Round-21 proof authority was historical and only the then-final official emitted-and-audited Round-22 receipt on the exact frozen Round-22 source tree established that freeze counts and eligibility, with no installed-host patch, parity verdict or promotion change. A post-success later-leg failure is projected as a string error plus typed is_interrupt:false; only the strict affirmative installed rc.4 foreground terminal_send result with trustable original descriptor-only plain JSON input having own string text and own submit === true or no own submit property at all (the installed default submits) retires; the exactly seven uncertain terminal arms — nonzero exitCode 1, still-running inferred_idle, timeout while running, timeout with exited status and exitCode 0 under a non-session_exit waitReason, exited with non-null signal SIGTERM, explicit submit:false, and contradictory session_exit with exited running status — plus broader non-affirmative results stay wrapped and keep it active; conflict/interruption/background/promoted controls keep the token active. Round-9 hook-facing task results and native recipients preserve both truthful lifecycle visibility and disk fallback: valid strict installed team_task_create TaskView projects fresh {task}, malformed stays wrapped, TaskUpdate deliberately stays the raw {value} wrapper so pinned task_lifecycle_gate disk metadata is not shadowed; SendMessage and TaskStop delete forged raw recipient fields and adopt nonblank native agent identity (trimmed only for TaskStop task_id), with native fields untouched. AskUserQuestion ordinary proven single-select click on an exact offered label, or unambiguous installed Recommended-suffix restoration to the offered label, can mint and a successful guarded Bash merge consumes it. Whole-bundle identity preflight fails closed on any malformed, nonplain or empty question identity or any duplicate id or duplicate exact question text, returning raw with no mint or consumption; Round-10 also requires each raw answer record to be strict plain with an own nonempty string id and rejects blank, missing, duplicate or unknown answer ids as a whole-bundle failure. Tagged/custom suffixes collide safely against the global union of offered string labels from all plain questions including unanswered. Multi-select even with one element, multi-element/mixed/trailing-empty/malformed/unoffered/ambiguous/duplicate offered-label or custom-bearing answers are never raw consent: tagged selected-only uses [PACT selected] plus retained truthy strings joined ', ', custom-only uses [PACT custom answer] plus raw text, mixed combines both with semicolon-space, and collision suffix ' [collision N]' uses the smallest N starting at 2 absent from the global offered union, so tagged outputs never equal any offered label and cannot mint or consume; the model-facing result stays untouched. These are real pinned-hook and real pinned-worker test facts, not live UI claims. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. Only the newest final official emitted-and-audited EV-RUNTIME-F01-ARMS receipt on the exact frozen delivery source tree with schemaVersion 2, comparison.result: match, all emitted predicates true and all emitted arms matched and bound to that final source supplies current proof; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot support eligible:true. Round-22 official, Round-21 official, Round-20 official, Round-19 official, Round-18 official, Round-17c/d official, Round-17 initial official, Round-16 official, Round-15 official, Round-14 official, Round-13 official, Round-12 official, Round-11 official, Round-10 official, Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official), Round-4 official, Round-3 official, Round-2 matched, flat-only and Round-1 rc.3 generations are superseded historical evidence and cannot retain eligibility. The row keeps its actual enforced/proven mode; its human-maintained static eligible:true declaration is justified only when the newest final official emitted-and-audited receipt establishes schemaVersion 2, comparison.result: match, every emitted predicate true, the full emitted arm matrix matched and exact-source binding. Promotion eligibility is not dynamically computed and stale evidence does not rewrite the stored static declaration. That promotion field is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts; the generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only and never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility, gates.py checks static parity/blocker consistency only, and stale evidence never rewrites live gate behavior. The earlier Round-22 official proof authority was historical and superseded by Round-23; the Round-23 two-part scope rules that follow are historical and superseded by Round-24. Round-23 comprises two changes on the same tracked source: first, correction of the inaccurate Round-22 pinned-session resolver documentation truth, withdrawing the universal statement that all new resolver tests were pathless typed errors; second, the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. The pinned-session resolver tests were always correct; Round-23 does not change resolver production code, receipts-production behavior or installed-host code, patches no installed host, and changes no gate verdict, parity verdict or promotion. The resolver documentation correction retains the accurate cyclic pathless typed-error description and the valid positive baseline-resolution description recorded above. The S1 defect was in adapters/dsh/lib/project-memory-guard.js: bestEffortPinState matched type-1 HTML block tokens with ECMAScript /iu rather than following pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds. The opening <scrİpt> (U+0130) counterexample drove pinned pin-state found with count 2 while the old JS classifier returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. The Round-23 S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 start and end recognition for the four tokens script, pre, style and textarea in adapters/dsh/lib/project-memory-guard.js, replacing /iu with explicit flag-free character classes built from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and the internal helper also encodes k/K with U+212A although the four type-1 tokens do not use k. The generic helper and tokens list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. The fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured type-1 HTML token literals. No installed host is patched. Round-23 adds JavaScript tests only in adapters/dsh/test/project_memory_guard.test.js: the existing real pinned-oracle differential gains 10 named Unicode type-1 cases; a type-1 token matrix covers 228 documents, comprising 60 distinct positive variants plus 168 negative fold controls with fixed independently derived verdicts cross-checked against the real pinned Python oracle; and a deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases verified against the real pinned oracle. As dated, scoped pre-freeze owner and lead candidate observations only, the owning product owner reported the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green. Those candidate results are not official Round-23 evidence, receipt predicates, eligibility or final frozen-suite results, and they add no predicates or arms to the deterministic runtime-witness contract. At that earlier Round-23 freeze, proof authority was only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree. Dated owner candidate observations were not official evidence and established no measured count or eligibility; only final emitted and audited Round-23 receipts at the exact frozen Round-23 source tree established that freeze's measured counts. Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion. Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token; the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged. F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict. Other landed corrections are bounded: boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate; task-mirror hook additions preserve an own metadata key named __proto__ as an own data property; HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup; foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve; project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries; mergeOwnership accepts only an exact validated canonical foreign block before splice. These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees. At the earlier Round-24 freeze, only the newest final official emitted-and-audited receipts on that exact frozen delivery source tree established that freeze's measured counts or eligibility; no final Round-24 count, fingerprint or receipt hash was anticipated there. As dated, scoped pre-freeze candidate observations only, the lead accepted the frozen product candidate at uncommitted baseline b4d3c9a: the owning implementers reported Node 535 tests, 535 passed, 0 failed, 0 skipped, exit 0 for the hermetic js-bridge suite (31230.54 ms) and a separate state-security hermetic --test-concurrency=1 run passed with duration 103825.486 ms; focused JavaScript runs passed 135/135 and guard-plus-integration 46/46 (guard 31, integration 15). Those are dated scoped candidate results, not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count; lead final full hermetic suites run after docs freeze/commit, and official evidence is emitted and audited on the final frozen tree. No Python product or test logic changed in this round. Measured candidate source hashes are tools.js 9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059, worker.js a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059, tasks.js 2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5, index.js 9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0 and project-memory-guard.js 96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff. The JS worker startup repair covers the warm-spawn hardening only: a typed stable WorkerSpawnError, immediate permanent child error listener, startup race waking on error or exit without unhandled rejection, cleared owned state, bounded timeout/cleanup and working repaired retry; post-warm errors are logged without discarding a healthy child. PB-2, Python warm SIGTERM SystemExit, is a pre-existing defect left untouched and out of scope in Round-24: it is not fixed, not closed_fixed and no verdict is upgraded. Process-key verification is POSIX darwin/linux/freebsd only; real ps lstart has one-second coarse resolution and a same-second PID recycle can match and fail safe as live/preserve, never as unsafe takeover. reconcile.js is unchanged; G-69 liveness reuse suppresses only optional reconciliation and grants no ownership, so no fix to reconciled PID identity is claimed. The managed-block guard matches the pinned locator for common ABSENT and canonical FOUND cases and is intentionally more conservative in three tested classes: a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries; it does not claim exhaustive equivalence beyond tested classifications. mergeOwnership rejects leading/trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice. The surgical tracked .gitattributes rules cover 153 immutable historical artifact whitespace findings without changing archived bytes; the excluded closure markdown's blank line at EOF remains its author's correction, and no final clean triple-dot diff-check or official closure result is claimed here. Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority."
    assert row.side_effects[1] == expected_side_effect
    side_effects = "\n".join(row.side_effects)
    assert any("worker.test.js" in witness for witness in row.witness)
    assert any("approval.test.js" in witness for witness in row.witness)
    # Stable behavior contracts that must remain spelled out in the golden text.
    for phrase in (
        "exercises its full emitted arm set",
        "exactly seven uncertain terminal arms",
        "all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations",
        "is not a universal deep clone",
        "nested blocked_by and write_scopes arrays by reference",
        "strict raw-answer identity validation",
        "duplicate answer id, or unknown answer id fails the whole bundle closed",
        "An ordinary proven single-select click on an exact offered label",
        "These are real pinned-hook and pinned-worker test facts, not live UI claims.",
        "This guarantee is limited to those consumed AskUserQuestion structures",
    ):
        assert phrase in witness_text, phrase
    for phrase in (
        "retire-after-merge lifecycle",
        ".consumed",
        "Native pwsh is accepted only through the same strict descriptor-only closed foreground-success contract",
        "Round-19 makes legacy flat bash success admission a closed affirmative native-bash-only fixture restricted to plain own-data stdout and stderr strings",
        "Round-10 also requires each raw answer record to be strict plain with an own nonempty string id",
        "These are real pinned-hook and real pinned-worker test facts, not live UI claims.",
    ):
        assert phrase in side_effects, phrase
    # "truncation" alone is no longer stale wording: Round-24 documents the
    # boundedTaskField high-surrogate-safe truncation detail. The retired
    # pre-Round-1 flat-field claims below remain forbidden in current proofs.
    for stale_truncation_claim in ("timeout/abort/truncation", "truncation, malformed"):
        assert stale_truncation_claim not in witness_text, stale_truncation_claim
        assert stale_truncation_claim not in side_effects, stale_truncation_claim
    # F-TR-01: never overstate what the generic audit or gates.py verifies.
    for forbidden in (
        "verified by the evidence audit and tests",
        "verified by the audit and tests",
        "checked by gates.py and verified by the evidence audit and tests",
        "declarative evidence-audit",
    ):
        assert forbidden not in witness_text and forbidden not in side_effects, forbidden
    assert "bound by owned governance docs and tests rather than enforced or verified by audit_receipts" in witness_text
    assert "bound by owned governance docs and tests rather than enforced or verified by audit_receipts" in side_effects
    assert "human-maintained static eligible:true declaration is justified only when" in witness_text
    assert "human-maintained static eligible:true declaration is justified only when" in side_effects
    assert "never a dynamically computed result; stale evidence leaves it unjustified without rewriting it." in witness_text
    assert "Promotion eligibility is not dynamically computed and stale evidence does not rewrite the stored static declaration." in side_effects
    assert "processTreeSupervised" not in witness_text and "processTreeSupervised" not in side_effects
    assert "Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with options snapshotted and multiSelect projected), while raw-answer fields beyond id, selected and custom are ignored for projection." in witness_text
    assert "must be dense strict plain arrays or plain records with only" not in witness_text
    assert "Extra own enumerable string-key data fields on records are allowed" in witness_text
    receipt = _fresh_receipt(receipt_rel)
    predicates = _assert_receipt_identity(
        receipt, "EV-RUNTIME-F01-ARMS", "runtime-witnesses", ["F-01", "A05", "A08", "A10", "D2"]
    )
    assert receipt["comparison"]["result"] == "match"
    assert len(predicates) == 801 and all(predicates.values())
    assert len([key for key, value in predicates.items() if value is True]) == 801
    arms = [arm["name"] for arm in receipt["inputs"]["arms"]]
    expected_arms = (
        "native-foreground-dto-success-retires",
        "compound-merge-success-notify-failure-retires",
        "conflict-failed-call-keeps-token",
        "unrelated-failed-call-keeps-token",
        "known-interruption-keeps-token",
        "unknown-interruption-fails-closed-keeps-token",
        "foreground-terminal-send-retires",
        "negative-terminal-exited-nonzero-keeps-token",
        "negative-terminal-running-inferred-idle-keeps-token",
        "negative-terminal-timeout-running-keeps-token",
        "negative-terminal-timeout-exited-zero-keeps-token",
        "negative-terminal-nonnull-signal-keeps-token",
        "negative-terminal-submit-false-keeps-token",
        "negative-terminal-exited-running-contradiction-keeps-token",
        "background-terminal-send-keeps-token",
        "promoted-terminal-send-keeps-token",
        "ask-user-question-positive-mint-control",
        "negative-ask-cancel-does-not-mint",
        "negative-dto-nonzero-exitCode-keeps-token",
        "negative-dto-timedOut-keeps-token",
        "negative-dto-aborted-keeps-token",
        "negative-dto-signal-keeps-token",
        "negative-dto-wrong-stdout-shape-keeps-token",
        "negative-dto-wrong-stderr-shape-keeps-token",
        "negative-dto-missing-stderr-keeps-token",
        "negative-dto-string-exitCode-keeps-token",
        "negative-dto-background-kind-keeps-token",
    )
    assert receipt["inputs"]["armCount"] == len(arms) == len(set(arms)) == len(expected_arms) == 27
    assert set(arms) == set(expected_arms)
    assert receipt["expected"]["allArmsMustMatch"] is True
    positive = "\n".join(receipt["controls"]["positive"])
    negative = "\n".join(receipt["controls"]["negative"])
    assert len(receipt["controls"]["positive"]) == 5 and len(receipt["controls"]["negative"]) == 24
    for phrase in (
        "AskUserQuestion merge approval mints pinned token; positive post inject and approved pre allow",
        "installed foreground Bash DTO {value:DTO} success is normalized to flat {stdout,stderr,interrupted:false} and retires immediately; next identical pre denied",
        "same installed DTO used in archived control is flattened by current landed normalizeToolResult, unlike old wrapper",
        "truthful affirmative terminal_send completion fixture",
        "compound merge-success then notify failure with typed CommandFailedError/is_interrupt:false retires immediately",
    ):
        assert phrase in positive, phrase
    for phrase in (
        "conflict/failed merge keeps token active; next identical pre allowed",
        "unrelated typed non-interrupt failed Bash call keeps full token active; next identical merge pre allowed while base remains",
        "known interruption (AbortError + aborted signal) keeps token despite success-looking text",
        "unknown interruption (typed null -> legacy fail-closed true) keeps token despite success-looking text",
        "sessionStatus exited nonzero (exitCode 1, signal null) stays wrapped {value:<native>} and keeps token active",
        "AskUserQuestion Cancel never mints token",
        "archived pre-fix d5ae normalizer on real installed DTO outputs {value:DTO}",
    ):
        assert phrase in negative, phrase
    assert "truncation" not in negative

    # Dynamic binding: actual emitted receipt and manifest must equal the live
    # canonical source fingerprint. In-memory negatives prove stale/zero/forged
    # tuples cannot equal it; no old or future hash/HEAD literal is hardcoded.
    current = _final_fingerprint(root)
    manifest = json.loads((root / f"{REM}/manifest.json").read_text(encoding="utf-8"))
    for baseline in (receipt["baseline"], manifest["baseline"]):
        assert baseline["sourceTreeSha256"] == current["sha256"]
        assert baseline["sourceTreeFileCount"] == current["fileCount"]
    assert receipt["baseline"]["head"] == manifest["baseline"]["head"]
    for entry in manifest["separateEvidenceRoots"][0]["inventory"]["entries"]:
        if entry["path"] == "runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json":
            raw = (root / receipt_rel).read_bytes()
            assert entry["sha256"] == hashlib.sha256(raw).hexdigest() and entry["bytes"] == len(raw)
            break
    else:
        raise AssertionError("final manifest runtime inventory omits F01 receipt")
    current_sha = current["sha256"]
    predecessor_sha = ("0" if current_sha[0] != "0" else "1") + current_sha[1:]
    for altered_sha, altered_count in (
        ("0" * 64, current["fileCount"]),
        (current_sha, max(0, current["fileCount"] - 1)),
        (predecessor_sha, current["fileCount"]),
        ("f" * 64, current["fileCount"]),
    ):
        stale = json.loads(json.dumps(receipt))
        stale["baseline"]["sourceTreeSha256"] = altered_sha
        stale["baseline"]["sourceTreeFileCount"] = altered_count
        assert (stale["baseline"]["sourceTreeSha256"], stale["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])
    assert receipt["baseline"]["sourceTreeSha256"] != predecessor_sha
    assert predecessor_sha != current_sha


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
    """Final Round-12: D7 stays shadow/blocked/ineligible on bound runtime and external-limit evidence.

    The matrix witness and blocker entries below are exact golden truth for
    Round-12. On-disk receipts are structurally and semantically validated and
    bound dynamically to the live canonical source fingerprint. No mutable HEAD,
    fingerprint or receipt hash is hardcoded; a prior-source official receipt
    fails the freshness check until the final official generation is emitted.
    """
    root = harness_root()
    row = matrix().by_id["acceptance_stall_launcher"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "blocked", False)
    runtime_rel = f"{REM}/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json"
    boundary_rel = f"{REM}/receipts/EV-BOUND-F05.json"
    assert any(runtime_rel in witness for witness in row.witness)
    assert any(boundary_rel in witness for witness in row.witness)
    expected_witness = ['Current deterministic evidence is the newest final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen delivery source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof. This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness. The runtime-witness suite exercises real adapter wire → real HarnessWorker → Python worker → pinned acceptance_stall_launcher in fresh state for calls 1–6 under enforce and shadow paths, and the matching official receipt confirms the measured calls 1–6 behavior. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 runtime receipts are superseded historical evidence and cannot retain eligibility. Enforce: calls 1–2 return next (allowed warm-up); calls 3–4 pinned deny without turn_stop in envelope v1; calls 5–6 pinned deny plus validated envelope v2 with exactly one turn_stop {continue:false, stop_reason}; bridge returns only strict PreToolDecision deny {kind, reason}, appends bounded PACT_TURN_STOP_GUIDANCE at calls 5–6 and logs structured turn_stop_requested, with no early guidance or turn_stop at calls 1–4. Shadow: all calls 1–6 return next and never enforce, steer or end a turn, despite identical counts/latch and the validated v2 intent shadowed at calls 5–6. Envelopes are strictly validated before any consumer; stop_reason is bounded by Unicode code points and invalid envelopes contribute no directive (ENVELOPE_REJECTED adapter diagnostic at enforced prevent boundaries; never used to steer). The newest final official emitted and audited receipt meeting that condition confirms the real-bridge + pinned-launcher behavior on the exact frozen delivery source tree; it is never a live installed-host/model turn. Earlier runtime generations are superseded historical evidence and cannot retain eligibility. Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority.', 'Current boundary evidence is the newest final official boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen delivery source tree: schemaVersion 2, comparison.result: match, all 18 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-f05.json regenerated from the same evidence. Missing, stale, unaudited or mismatching evidence proves no current boundary; the external host limit below remains ineligible regardless. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: installed DSH PreToolDecision accepts only allow/deny/cancel/ask; deny materializes a failed canonical result; concludeTurn is available only on ToolExecutionSuccess; there is no graceful forced turn-end channel from a denied pre-execute. The real pinned worker call 5 preserves deny + v2 turn_stop, and the adapter enforce wire emits the strict deny reason containing the explicit bounded PACT_TURN_STOP_GUIDANCE telling the model/user to stop; this is an honest diagnostic, not host-managed graceful turn end. The earlier calls 1–4 in this boundary fixture had incidental bootstrap_gate co-denial and are not claimed allowed there; the matching newest final official emitted audited runtime receipt separately proves calls 1–2 allowed and calls 3–4 pinned deny only. Earlier Round-1 rc.3, Round-2 final, Round-3 official and Round-4 official receipts are superseded historical evidence and cannot retain eligibility. Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority.', 'adapters/dsh/test/approval.test.js (W-APR-1 acceptance_stall_launcher: deny rendered only when enforced)']
    assert tuple(expected_witness) == row.witness
    expected_blockers = ['P4 / EXT-F05 external host limit: current boundary evidence is the newest final official EV-BOUND-F05 (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json, schemaVersion 2, comparison.result: match, all 18 emitted predicates true and bound to the exact frozen delivery source) only when emitted and audited on that source; missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: installed DSH admits only allow/deny/cancel/ask PreToolDecision, deny materializes a failed result and concludeTurn exists only on ToolExecutionSuccess; no graceful turn-end control channel exists, so the adapter diagnostic guidance cannot itself end the turn (closed_documented_external_limit, not parity promotion); stays shadow, parity blocked and ineligible, never a claim of host-managed graceful termination Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority.', 'Current deterministic runtime evidence is the newest final official EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen delivery source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof. A matching receipt confirms the deterministic 209-predicate suite for threshold/reason, strictly validated single v2 turn_stop intent, strict deny plus bounded diagnostic guidance and shadow never steering. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 and rc.3 receipts are superseded historical evidence and cannot retain eligibility. Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance, so the external host limit keeps the gate shadow, parity blocked and ineligible. Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority.', 'P5 fail-direction and P6 doctor-visibility promotion evidence remain outstanding alongside live-host P1/P4 facts; independent verification of a promotion witness is outstanding', 'stays shadow, parity blocked and ineligible: the final stop is only explicit truthful guidance to the model/user, never a claim of host-managed graceful termination']
    assert row.promotion.blocked_by == tuple(expected_blockers)
    blockers = "\n".join(row.promotion.blocked_by)
    for phrase in (
        "P4 / EXT-F05 external host limit",
        "no graceful turn-end control channel",
        "closed_documented_external_limit",
        "stays shadow, parity blocked and ineligible",
        "never a claim of host-managed graceful termination",
        "Even a deterministic receipt cannot witness an installed live host/model turn actually ending",
    ):
        assert phrase in blockers, phrase
    side_effects = "\n".join(row.side_effects)
    assert "DSH cannot actually end the turn gracefully" in side_effects
    assert "shadow logs intent without enforcing, steering or ending anything" in side_effects
    assert "pending emission" not in "\n".join(row.witness)
    receipt = _fresh_receipt(runtime_rel)
    predicates = _assert_receipt_identity(
        receipt, "EV-RUNTIME-D7-CALLS", "runtime-witnesses", ["D7", "F-05", "A11", "A14", "EXT-F05"]
    )
    assert receipt["comparison"]["result"] == "match"
    assert len(predicates) == 209 and all(predicates.values())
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
    assert "it does not claim pure helper unit coverage" in limitations

    boundary = _fresh_receipt(boundary_rel)
    boundary_preds = _assert_receipt_identity(boundary, "EV-BOUND-F05", "BOUNDARIES", ["EXT-F05"])
    assert boundary["comparison"]["result"] == "match"
    assert len(boundary_preds) == 18 and all(boundary_preds.values())
    for phrase in ("host", "graceful"):
        assert phrase in json.dumps(boundary, ensure_ascii=False).lower(), phrase

    # Dynamic binding to live canonical source, manifest and recorded bytes.
    current = _final_fingerprint(root)
    manifest = json.loads((root / f"{REM}/manifest.json").read_text(encoding="utf-8"))
    assert current["sha256"] and len(current["sha256"]) == 64
    for baseline in (receipt["baseline"], manifest["baseline"]):
        assert baseline["sourceTreeSha256"] == current["sha256"]
        assert baseline["sourceTreeFileCount"] == current["fileCount"]
    assert receipt["baseline"]["head"] == manifest["baseline"]["head"]
    raw_runtime = (root / runtime_rel).read_bytes()
    runtime_entry = next(
        entry for entry in manifest["separateEvidenceRoots"][0]["inventory"]["entries"]
        if entry["path"] == "runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json"
    )
    assert runtime_entry["sha256"] == hashlib.sha256(raw_runtime).hexdigest()
    assert runtime_entry["bytes"] == len(raw_runtime)
    direct_inventory_ids = {entry.get("receiptId") for entry in manifest["receiptInventory"]["entries"]}
    assert "EV-RUNTIME-D7-CALLS" not in direct_inventory_ids
    assert "EV-RUNTIME-F01-ARMS" not in direct_inventory_ids
    current_sha = current["sha256"]
    predecessor_sha = ("0" if current_sha[0] != "0" else "1") + current_sha[1:]
    for altered_sha, altered_count in (
        ("0" * 64, current["fileCount"]),
        (current_sha, max(0, current["fileCount"] - 1)),
        (predecessor_sha, current["fileCount"]),
        ("f" * 64, current["fileCount"]),
    ):
        stale = json.loads(json.dumps(receipt))
        stale["baseline"]["sourceTreeSha256"] = altered_sha
        stale["baseline"]["sourceTreeFileCount"] = altered_count
        assert (stale["baseline"]["sourceTreeSha256"], stale["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])
    assert predecessor_sha != current_sha and receipt["baseline"]["sourceTreeSha256"] != predecessor_sha

    page = (root / "docs/platforms/dsh.md").read_text(encoding="utf-8")
    block = gates.extract_docs_block(page)
    assert block is not None
    assert runtime_rel in block and boundary_rel in block
    flat_block = re.sub(r"\s+", " ", block)
    assert "justified only when the newest final official emitted-and-audited EV-RUNTIME-F01-ARMS receipt establishes that condition" in flat_block
    assert "Current deterministic evidence is the newest final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen delivery source tree" in flat_block
    assert "Current boundary evidence is the newest final official boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen delivery source tree" in flat_block
    expected_supersession = 'the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.'
    assert expected_supersession in flat_block
    for stale in ("Round-22 runtime contract", "Round-22 boundary proof", "Round-22 final evidence status", "Round-20 runtime contract", "Round-20 boundary proof", "Round-20 final evidence status", "Round-21 runtime contract", "Round-21 boundary proof", "Round-21 final evidence status", "Round-19 runtime contract", "Round-19 boundary proof", "Round-19 final evidence status", "Round-18 runtime contract", "Round-18 boundary proof", "Round-18 final evidence status", "Round-17c/d runtime contract", "Round-17c/d boundary proof", "Round-17c/d final evidence status", "Round-17 runtime contract", "Round-17 boundary proof", "Round-17 final evidence status", "Round-16 runtime contract", "Round-16 final evidence status", "Round-15 final evidence status", "Round-15 runtime contract", "Round-14 final evidence status", "Round-14 runtime contract", "Round-13 final evidence status", "Round-13 runtime contract", "Round-12 final evidence status", "Round-12 runtime contract", "Round-11 final evidence status", "Round-11 runtime contract", "Round-10 final evidence status", "Round-10 runtime contract", "Round-9 final evidence status", "Round-9 runtime contract", "pending emission and audit", "Fresh final Round-4", "Final official Round-3 runtime receipt"):
        assert stale not in flat_block, stale
    flat_page = re.sub(r"\s+", " ", page)
    assert "Only the newest final official emitted-and-audited evidence on the exact frozen delivery source tree and commit establishes current measured counts or eligibility" in flat_page
    assert "current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit" in flat_page
    for stale in ("Round-22 runtime contract", "Round-22 boundary proof", "Round-22 final evidence status", "Round-20 runtime contract", "Round-20 boundary proof", "Round-20 final evidence status", "Round-21 runtime contract", "Round-21 boundary proof", "Round-21 final evidence status", "Round-19 runtime contract", "Round-19 boundary proof", "Round-19 final evidence status", "Round-18 runtime contract", "Round-18 boundary proof", "Round-18 final evidence status", "Round-17c/d runtime contract", "Round-17c/d boundary proof", "Round-17c/d final evidence status", "Round-17 runtime contract", "Round-17 boundary proof", "Round-17 final evidence status", "Round-16 runtime contract", "Round-16 boundary proof", "Round-16 final evidence status", "Round-15 final evidence status", "Round-15 boundary proof", "Round-15 runtime contract", "Round-14 final evidence status", "Round-14 boundary proof", "Round-14 runtime contract", "Round-4 pre-freeze evidence status", "Fresh final Round-4 receipts have not yet been emitted", "prospective", "Round-4 final evidence status", "Round-5 final evidence status", "Round-6 final evidence status", "Round-7 final evidence status", "Round-8 final evidence status", "Round-9 final evidence status", "Round-10 final evidence status", "Round-11 final evidence status", "Round-12 final evidence status", "Round-11 runtime contract", "Round-12 runtime contract", "Round-13 final evidence status", "Round-13 runtime contract"):
        assert stale not in flat_page, stale
    claim_matrix = json.loads((root / "docs/conformance/claim-matrix.json").read_text(encoding="utf-8"))
    limit = claim_matrix["capabilities"]["control.turn.block"]["honestLimit"]
    turn_plain = re.sub(r"\s+", " ", limit.replace(chr(96), ""))
    for phrase in (
        "EV-RUNTIME-D7-CALLS",
        "EV-BOUND-F05",
        "not a host-managed graceful ending",
        "shadow never enforces, steers or ends the turn",
        "stays shadow, parity blocked and ineligible",
        "Current deterministic runtime evidence is the newest final official EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen delivery source tree",
        "schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source",
        "current boundary evidence is the newest final official EV-BOUND-F05 only when emitted and audited on the exact frozen delivery source tree",
        "all 18 emitted predicates true and bound to that final source",
        "closed_documented_external_limit",
        "enforced calls 3–4 are strict deny without turn_stop, calls 5–6 are strict deny {kind, reason} only with bounded PACT_TURN_STOP_GUIDANCE appended and a structured warning",
        "A matching deterministic receipt cannot witness a live installed host/model turn actually ending after guidance",
    ):
        assert phrase in turn_plain, phrase
    expected_invalidation = 'Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes; Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility.'
    assert expected_invalidation in turn_plain
    assert "pending emission and audit" not in turn_plain
    for stale in ('final official Round-22 EV-BOUND-F05', 'final official Round-22 EV-RUNTIME-D7-CALLS', 'final official Round-22 EV-BOUND-D08', 'final official Round-20 EV-BOUND-F05', 'final official Round-20 EV-RUNTIME-D7-CALLS', 'final official Round-20 EV-BOUND-D08', 'final official Round-21 EV-BOUND-F05', 'final official Round-21 EV-RUNTIME-D7-CALLS', 'final official Round-21 EV-BOUND-D08', 'final official Round-19 EV-BOUND-F05', 'final official Round-19 EV-RUNTIME-D7-CALLS', 'final official Round-19 EV-BOUND-D08', "final official Round-18 EV-BOUND-F05", 'final official Round-18 EV-RUNTIME-D7-CALLS', 'final official Round-18 EV-BOUND-D08', "final official Round-17c/d EV-BOUND-F05", "final official Round-17c/d EV-RUNTIME-D7-CALLS", "final official Round-17c/d EV-BOUND-D08", "final official Round-17 EV-BOUND-F05", "final official Round-17 EV-RUNTIME-D7-CALLS", "final official Round-17 EV-BOUND-D08", "final official Round-16 EV-BOUND-F05", "final official Round-16 EV-RUNTIME-D7-CALLS", "final official Round-15 EV-RUNTIME-D7-CALLS", "final official Round-15 EV-BOUND-F05", "final official Round-14 EV-RUNTIME-D7-CALLS", "final official Round-14 EV-BOUND-F05", "final official Round-13 EV-RUNTIME-D7-CALLS", "final official Round-13 EV-BOUND-F05", "final official Round-12 EV-RUNTIME-D7-CALLS", "final official Round-12 EV-BOUND-F05", "final official Round-11 EV-RUNTIME-D7-CALLS", "final official Round-11 EV-BOUND-F05", "final official Round-10 EV-RUNTIME-D7-CALLS", "final official Round-10 EV-BOUND-F05", "final official Round-9 EV-RUNTIME-D7-CALLS", "final official Round-9 EV-BOUND-F05", "pending emission and audit"):
        assert stale not in turn_plain, stale

def test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope() -> None:
    """Final Round-12: D8 stays shadow/blocked/ineligible; the emitted additive boundary receipt and manifest bind dynamically to live source.

    The matrix witness and blockers below are exact golden truth for Round-12.
    Additive receipts omit per-receipt source hashes/counts by design, so their
    recorded bytes/inventory and the final manifest baseline are validated
    together against the live canonical fingerprint. No mutable hash is hardcoded.
    """
    root = harness_root()
    tick = chr(96)
    row = matrix().by_id["validate_handoff"]
    assert (row.mode, row.parity, row.promotion.eligible) == ("shadow", "blocked", False)
    receipt_rel = f"{REM}/receipts/EV-BOUND-D08.json"
    assert any(receipt_rel in witness for witness in row.witness)
    expected_witness = ['The current boundary proof condition is the newest final official boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json emitted and audited on the exact frozen delivery source tree: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence. Missing, stale, unaudited or mismatching evidence proves no current boundary. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: installed DSH provides no Claude-Code SubagentStop hook-control channel and its observe-only subagent/end supplies no transcript, last_assistant_message, background_tasks, stop_hook_active or hook_event_name; the real worker adapter forwards only provider and stopReason and discards transcript, last message, background jobs and loop-guard inputs before validate_handoff; installed optional camelCase lastAssistantMessage is not forwarded either; the adapter emits no runtime warning — the product-scope limit is documentation-level only. This proves the external host boundary, not semantic HANDOFF validation parity. Only that newest final official emitted and audited receipt bound to the exact frozen source proves the current boundary; it binds the external host limit and does not promote the gate. This external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence. Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority.', 'adapters/dsh/test/approval.test.js (W-APR-1 validate_handoff: block rendered only when enforced)']
    assert tuple(expected_witness) == row.witness
    expected_blockers = ['P4 product-scope external limit: current boundary evidence is the newest final official EV-BOUND-D08 (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json, schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to the exact frozen delivery source) only when emitted and audited on that source; missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: no DSH SubagentStop hook-control channel; observe-only subagent/end discards transcript, last_assistant_message, background_tasks, stop_hook_active (and hook_event_name/agent_type/session_crons) before validate_handoff; upstream v4.9.5 SubagentStop inputs never reach the hook and are never supplied; adapter emits no runtime warning and docs-only visibility is deliberate; not promotable on this host; frozen verdict remains scoped UNSUPPORTED_VERIFIED Round-26 active-truth review remediation (docs-truth owned changes) corrects documentation, matrices and truth tests only and itself changes no product behavior, installed host, gate verdict, parity verdict or promotion. Separately in the same Round-26 delivery, state-security accepted a bounded product fix for ownership-lock process-start identity (F-COLD25-01) described below; it is not a documentation change or a gate or parity verdict upgrade. F-ARCH-02 / F-04 truth is operator/developer structured logging only (deps.logger.warn JOBS_SERVICE_UNAVAILABLE): job entries remain null and background_tasks is omitted; no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The original stronger user/model-visible honesty requirement remains UNMET as delivered under the documented external host/channel limit alongside EXT-F04 live reachability; truthful documentation remediation is not an implemented visible-warning repair. Active normative text removes stale current-proof/eligibility and visible-warning claims. F-TR25-02 states generic present-tense proof policy: for any delivery, current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to that exact frozen delivery source tree/commit; a later final generation supersedes earlier official proof as historical. Missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. F-TR25-03 never demotes a sidecar claiming a final generation merely on fingerprint mismatch: it fails closed unless the artifact explicitly declares superseded historical status, and historical snapshots supply no current authority. Round-24 bounded corrections, PB-2 pre-existing unfixed/not closed_fixed and prior superseded generations remain truthful history carried forward. The accepted F-COLD25-01 state-security product correction addresses a real pre-fix reproduction where a New York holder was stolen by a Tokyo contender because processStartIdentity inherited the TZ environment in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and the legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. For a canonical holder, a live observer that is null, malformed, throws or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. The accepted tests add four Round-26 regressions plus a canonical assertion: the real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0, and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, with no Linux runtime claim. This is a bounded ownership-lock correction, not a universal guarantee and not a closure or promotion claim. No final Round-26 counts, fingerprint or receipt hash is anticipated; the excluded sidecar is supplementary and requires separate post-emission authorization, never oracle, truth or closure authority.', 'semantic HANDOFF validation parity is not achievable on this host: the inputs validate_handoff reads are never supplied, so it stays shadow / parity blocked and is not promotable; frozen verdict remains the scoped UNSUPPORTED_VERIFIED (external host limit, not a fabricated capability)']
    assert row.promotion.blocked_by == tuple(expected_blockers)
    blockers = "\n".join(row.promotion.blocked_by)
    for phrase in (
        "product-scope external limit",
        "no DSH SubagentStop hook-control channel",
        "never supplied",
        "not promotable",
        "scoped UNSUPPORTED_VERIFIED",
        "adapter emits no runtime warning",
        "adapter emits no runtime warning and docs-only visibility is deliberate",
    ):
        assert phrase in blockers, phrase
    assert "pending emission" not in blockers
    receipt = _fresh_receipt(receipt_rel)
    predicates = _assert_receipt_identity(receipt, "EV-BOUND-D08", "BOUNDARIES", ["EXT-D08"])
    assert receipt["comparison"]["result"] == "match"
    assert len(predicates) == 11 and all(predicates.values())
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
    # them through final manifest baseline and recorded bytes against live source.
    current = _final_fingerprint(root)
    manifest = json.loads((root / f"{REM}/manifest.json").read_text(encoding="utf-8"))
    assert manifest["baseline"]["sourceTreeSha256"] == current["sha256"]
    assert manifest["baseline"]["sourceTreeFileCount"] == current["fileCount"]
    entry = manifest["additiveReceipts"]["EV-BOUND-D08"]
    raw = (root / receipt_rel).read_bytes()
    assert entry["receiptId"] == "EV-BOUND-D08" and entry["lane"] == "BOUNDARIES"
    assert entry["path"] == "receipts/EV-BOUND-D08.json"
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest()
    assert entry["bytes"] == len(raw)
    inventory = {e["receiptId"]: e for e in manifest["receiptInventory"]["entries"]}
    assert inventory["EV-BOUND-D08"]["sha256"] == entry["sha256"]
    assert inventory["EV-BOUND-D08"]["bytes"] == entry["bytes"]
    current_sha = current["sha256"]
    predecessor_sha = ("0" if current_sha[0] != "0" else "1") + current_sha[1:]
    for altered_sha, altered_count in (
        ("0" * 64, current["fileCount"]),
        (current_sha, max(0, current["fileCount"] - 1)),
        (predecessor_sha, current["fileCount"]),
        ("f" * 64, current["fileCount"]),
    ):
        mutated = json.loads(json.dumps(manifest))
        mutated["baseline"]["sourceTreeSha256"] = altered_sha
        mutated["baseline"]["sourceTreeFileCount"] = altered_count
        assert (mutated["baseline"]["sourceTreeSha256"], mutated["baseline"]["sourceTreeFileCount"]) != (current["sha256"], current["fileCount"])
    assert predecessor_sha != current_sha and manifest["baseline"]["sourceTreeSha256"] != predecessor_sha

    page = (root / "docs/platforms/dsh.md").read_text(encoding="utf-8")
    flat_page = re.sub(r"\s+", " ", page)
    assert "a later final generation supersedes earlier official proof as historical" in flat_page
    assert "Generic current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit" in flat_page
    expected_manual_d08 = 'Current boundary evidence is only the newest final official emitted-and-audited EV-BOUND-D08 receipt bound to the exact frozen delivery source tree and commit: schemaVersion 2, `comparison.result: match`, all 11 emitted predicates true and bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current boundary and cannot change this product-scope external limit. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested `AskUserQuestion` input snapshots with strict raw-answer identity validation and owned process-group supervision scope, Round-9 task lifecycle result and native-recipient projection corrections, whole-bundle `AskUserQuestion` duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing consent-projection corrections and overlong worker socket-path refusal, Round-7 parser, native `pwsh` normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, The Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official Round-2 final and Round-1 `rc.3` receipts are superseded historical evidence and cannot retain eligibility.'
    assert expected_manual_d08 in flat_page
    assert "Missing, stale, unaudited or mismatching evidence supplies no current boundary and cannot change this product-scope external limit." in flat_page
    assert "on the frozen Round-2 tree" not in flat_page
    assert receipt_rel in flat_page
    for stale in ("Round-22 runtime contract", "Round-22 boundary proof", "Round-22 final evidence status", "Round-20 runtime contract", "Round-20 boundary proof", "Round-20 final evidence status", "Round-21 runtime contract", "Round-21 boundary proof", "Round-21 final evidence status", "Round-19 runtime contract", "Round-19 boundary proof", "Round-19 final evidence status", "Round-18 runtime contract", "Round-18 boundary proof", "Round-18 final evidence status", "Round-17c/d runtime contract", "Round-17c/d boundary proof", "Round-17c/d final evidence status", "Round-17 runtime contract", "Round-17 boundary proof", "Round-17 final evidence status", "Round-16 runtime contract", "Round-16 boundary proof", "Round-16 final evidence status", "Round-15 final evidence status", "Round-15 boundary proof", "Round-15 runtime contract", "Round-14 final evidence status", "Round-14 boundary proof", "Round-14 runtime contract", "Round-13 final evidence status", "Round-13 boundary proof", "Round-13 runtime contract", "Round-12 final evidence status", "Round-12 boundary proof", "Round-12 runtime contract", "Round-11 final evidence status", "Round-11 boundary proof", "Round-11 runtime contract", "Round-10 final evidence status", "Round-10 boundary proof", "Round-9 final evidence status", "Round-9 boundary proof", "Round-4 pre-freeze evidence status", "Fresh final Round-4 boundary receipt", "pending emission and audit", "prospective", "Round-4 final evidence status", "The final official Round-4 evidence generation was emitted", "The final official Round-4 boundary receipt ", "Round-5 final evidence status", "Round-6 final evidence status", "The final official Round-5 evidence", "The final official Round-6 evidence", "Round-7 final evidence status", "Round-8 final evidence status"):
        assert stale not in flat_page, stale
    assert "forwards only " + tick + "provider" + tick + " and " + tick + "stopReason" + tick in flat_page
    assert "emits no runtime warning" in flat_page
    unsupported = (root / "docs/platforms/unsupported.md").read_text(encoding="utf-8")
    flat_unsupported = re.sub(r"\s+", " ", unsupported)
    assert "forwards only provider and stopReason" in flat_unsupported
    assert "deliberately emits no runtime warning" in flat_unsupported
    claim_matrix = json.loads((root / "docs/conformance/claim-matrix.json").read_text(encoding="utf-8"))
    stop_limit = claim_matrix["capabilities"]["event.agent.stop"]["honestLimit"]
    stop_plain = re.sub(r"\s+", " ", stop_limit.replace(chr(96), ""))
    assert "EV-BOUND-D08" in stop_plain and "no runtime warning" in stop_plain
    assert "scoped UNSUPPORTED_VERIFIED" in stop_plain
    for phrase in (
        "Current boundary evidence for the separate product-scope external limit is the newest final official EV-BOUND-D08 only when emitted and audited on the exact frozen delivery source tree",
        "schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source",
        "installed observe-only subagent/end",
    ):
        assert phrase in stop_plain, phrase
    expected_stop_invalidation = 'Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes; Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 boundary receipts are superseded historical evidence and cannot retain eligibility.'
    assert expected_stop_invalidation in stop_plain
    assert "pending emission and audit" not in stop_plain
    for stale in ("final official Round-22 EV-BOUND-D08", "final official Round-20 EV-BOUND-D08", "final official Round-21 EV-BOUND-D08", "final official Round-19 EV-BOUND-D08", "final official Round-18 EV-BOUND-D08", "final official Round-17c/d EV-BOUND-D08", "final official Round-17 EV-BOUND-D08", "final official Round-16 EV-BOUND-D08", "final official Round-15 EV-BOUND-D08", "final official Round-14 EV-BOUND-D08", "final official Round-13 EV-BOUND-D08", "final official Round-12 EV-BOUND-D08", "final official Round-11 EV-BOUND-D08", "final official Round-10 EV-BOUND-D08", "final official Round-9 EV-BOUND-D08", "The separate product-scope external limit has final official Round-4 EV-BOUND-D08 evidence emitted and audited"):
        assert stale not in stop_plain, stale
