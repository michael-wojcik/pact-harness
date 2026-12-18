"""The gate matrix: schema, registry cross-check, promotion policy, docs block.

G-10's witness. The matrix is the SSOT, so these tests fail when a row stops
describing a real registration, when an enforce row loses its parity witness,
when the promotion policy stops being machine-readable, or when the rendered
docs block drifts from the file the lead commits.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.adapters.kimi_code import SUPPORTED_KINDS, KimiCodeAdapter
from pact_harness.conformance import gates
from pact_harness.engine import EngineConfig, evaluate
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


def kimi_matrix() -> gates.GateMatrix:
    return gates.load_matrix(
        harness_root() / "docs" / "conformance" / "kimi-code-gate-matrix.json"
    )


def _clean_gate_env(tmp_path: Path) -> dict[str, str]:
    return {
        "HOME": str(tmp_path / "home"),
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _gate_verdicts(adapter, event, plugin: Path, state: Path, tmp_path: Path):
    config = EngineConfig(
        adapter_id=adapter.id,
        plugin_root=plugin,
        state_root=state,
        python=sys.executable,
        base_env=_clean_gate_env(tmp_path),
    )
    return evaluate(event, config, adapter=adapter)


def _assert_kimi_real_gate_witnesses(tmp_path: Path) -> None:
    """Direct Claude/Kimi vendored verdicts plus the real native deny renderer."""
    plugin = plugin_root()
    host_root = harness_root() / "adapters" / "kimi-code"
    assert (host_root / "pact_kimi" / "events.py").is_file()
    sys.path.insert(0, str(host_root))
    try:
        from pact_kimi.events import normalize as normalize_kimi
        from pact_kimi.render import render_success
    finally:
        sys.path.pop(0)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".env").write_text("API_KEY=sk-live-secret\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)
    cases = (
        ("merge_guard_pre", "git push --force origin main", "approval"),
        ("git_commit_check", 'git commit -m "test"', ".env"),
    )
    for gate, command, reason_fragment in cases:
        native = {
            "hook_event_name": "PreToolUse",
            "session_id": "sess-kimi-gate",
            "client_type": "acp",
            "cwd": str(repo),
            "tool_call_id": "call-kimi-gate",
            "tool_name": "Bash",
            "tool_input": {"command": command},
        }
        document = normalize_kimi(
            native,
            actor={"role": "lead", "name": "lead", "type": "pact-orchestrator"},
            now="2026-12-12T01:00:00Z",
        )
        kimi_adapter = KimiCodeAdapter()
        kimi_event = kimi_adapter.normalize(document)
        kimi_envelope = _gate_verdicts(
            kimi_adapter, kimi_event, plugin, tmp_path / f"{gate}-kimi-state", tmp_path
        )
        claude_adapter = ClaudeCodeAdapter()
        claude_event = claude_adapter.normalize(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-kimi-gate",
                "cwd": str(repo),
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "agent_type": "pact-orchestrator",
                "tool_use_id": "call-kimi-gate",
            }
        )
        claude_envelope = _gate_verdicts(
            claude_adapter, claude_event, plugin, tmp_path / f"{gate}-claude-state", tmp_path
        )
        kimi_verdicts = [
            (item.kind, item.rule, item.reason)
            for item in kimi_envelope.directives
            if item.rule == gate
        ]
        claude_verdicts = [
            (item.kind, item.rule, item.reason)
            for item in claude_envelope.directives
            if item.rule == gate
        ]
        assert kimi_verdicts == claude_verdicts, (gate, kimi_verdicts, claude_verdicts)
        assert len(kimi_verdicts) == 1 and kimi_verdicts[0][0] == "deny"
        assert reason_fragment.lower() in (kimi_verdicts[0][2] or "").lower()
        rendered = render_success(
            native,
            {"envelope": kimi_envelope.to_dict(), "host": {"directives": []}},
            mode="enforce",
        )
        assert rendered.exit_code == 2
        assert rendered.output["hookSpecificOutput"]["permissionDecision"] == "deny"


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

    kimi = kimi_matrix()
    assert len(kimi.rows) == 14
    assert len(kimi.gates()) == 13
    assert len(kimi.policies()) == 1
    assert set(kimi.gate_ids()) == set(loaded.gate_ids()) - {"run_code_capability"}
    assert kimi.by_id["native_dispatch"].module == "adapters/kimi-code/pact_kimi/identity.py"
    for gate in ("bootstrap_gate", "acceptance_stall_launcher"):
        assert {emitter.kind for emitter in kimi.by_id[gate].emitters} == {
            "tool.pre", "agent.spawn.pre"
        }


def test_hook_rows_match_the_vendored_registry() -> None:
    report = gates.evaluate_matrix(matrix(), registry=registry())
    assert report.failures == (), report.failures
    kimi_report = gates.evaluate_matrix(
        kimi_matrix(),
        registry=registry(),
        emitted_kinds=SUPPORTED_KINDS,
        emitted_hooks={
            "tool.pre": "PreToolUse",
            "agent.spawn.pre": "PreToolUse",
            "turn.stop": "Stop",
            "agent.stop": "SubagentStop",
        },
    )
    assert kimi_report.failures == (), kimi_report.failures
    assert kimi_report.enforced == ("merge_guard_pre", "git_commit_check", "native_dispatch")


def test_every_control_surface_registration_has_a_row() -> None:
    report = gates.evaluate_matrix(matrix(), registry=registry())
    assert not any(failure.startswith("unregistered_control_surface:") for failure in report.failures)


def test_enforced_rows_have_proven_parity_and_a_named_witness(tmp_path: Path) -> None:
    loaded = matrix()
    for row in loaded.rows:
        if row.mode == "enforce":
            assert row.parity == "proven", row.gate
            assert row.witness, row.gate
    assert [row.gate for row in loaded.rows if row.mode == "enforce"] == [
        "merge_guard_pre",
        "git_commit_check",
    ]
    kimi = kimi_matrix()
    for row in kimi.rows:
        if row.mode == "enforce":
            assert row.parity == "proven", row.gate
            assert row.witness and row.promotion.eligible, row.gate
        else:
            assert not row.promotion.eligible and row.promotion.blocked_by, row.gate
    _assert_kimi_real_gate_witnesses(tmp_path)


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


def test_handoff_ordering_gate_names_its_open_gaps() -> None:
    row = matrix().by_id["handoff_ordering_gate"]
    assert row.promotion.eligible is False
    blockers = " ".join(row.promotion.blocked_by)
    for gap in ("G-39", "G-40", "G-41"):
        assert gap in blockers
    assert row.parity == "blocked"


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
    kimi_docs = (root / "docs" / "platforms" / "kimi-code.md").read_text(encoding="utf-8")
    kimi_block = gates.extract_docs_block(kimi_docs)
    assert kimi_block is not None, "docs/platforms/kimi-code.md has no gate-matrix block"
    assert kimi_block == gates.render_markdown(kimi_matrix()).rstrip("\n")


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

