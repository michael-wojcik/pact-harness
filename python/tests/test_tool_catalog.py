"""The tool catalog: schema, completeness, declared-vs-live drift.

G-22/G-26's witness. The catalog is the claim "every mutating channel reaches a
PACT gate or is declared exempt with a reason"; these tests make each part of
that claim falsifiable, and they run the real committed catalog against the real
matrix so a future DSH tool cannot be added without being accounted for.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.adapters.kimi_code import KimiCodeAdapter
from pact_harness.conformance.catalog import (
    CATALOG_RELATIVE,
    CatalogReport,
    ToolCatalogError,
    catalog_path,
    evaluate_catalog,
    read_catalog,
)
from pact_harness.conformance.gates import (
    GateMatrix,
    harness_matrix_path,
    load_matrix,
)
from pact_harness.runtime.vocabulary import MUTATING_TOOLS


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def real_matrix() -> GateMatrix:
    return load_matrix(harness_matrix_path(harness_root()))


def kimi_catalog_path() -> Path:
    return harness_root() / "docs" / "conformance" / "kimi-code-tool-catalog.json"


def kimi_matrix() -> GateMatrix:
    return load_matrix(harness_root() / "docs" / "conformance" / "kimi-code-gate-matrix.json")


def evaluate_kimi_catalog() -> CatalogReport:
    payload = deepcopy(dict(read_catalog(kimi_catalog_path())))
    for row in payload["tools"]:  # type: ignore[index]
        assert row["appliesTo"] == ["kimi-code"], row["native"]
    covered = {
        row["canonical"] for row in payload["tools"] if row["canonical"] is not None  # type: ignore[index]
    } | {row["canonical"] for row in payload["unsupportedCanonical"]}  # type: ignore[index]
    assert MUTATING_TOOLS <= covered, sorted(MUTATING_TOOLS - covered)
    board_names = {
        "pact_team_create", "pact_team_get", "pact_member_add", "pact_member_remove",
        "pact_task_create", "pact_task_update", "pact_task_list", "pact_task_get",
        "pact_message_send", "pact_message_list", "pact_message_ack",
    }
    natives = {row["native"] for row in payload["tools"]}  # type: ignore[index]
    assert {f"mcp__pact__{name}" for name in board_names} <= natives
    return evaluate_catalog(payload, matrix=kimi_matrix(), adapter_id="kimi-code")


def complete_catalog() -> dict[str, object]:
    """A minimal catalog that satisfies every completeness rule.

    Every canonical in MUTATING_TOOLS is covered by a row or by
    unsupportedCanonical, every snapshot name has a row, and every live row was
    observed in the snapshot.
    """
    tools = [
        {
            "native": "bash",
            "canonical": "Bash",
            "mutating": True,
            "channel": "tool",
            "policy": "gated",
            "gate": "merge_guard_pre",
            "appliesTo": ["dsh"],
            "availability": "live",
            "evidence": "witness",
        },
        {
            "native": "write",
            "canonical": "Write",
            "mutating": True,
            "channel": "tool",
            "policy": "gated",
            "gate": "worktree_guard",
            "appliesTo": ["dsh"],
            "availability": "live",
            "evidence": "source",
        },
        {
            "native": "edit",
            "canonical": "Edit",
            "mutating": True,
            "channel": "tool",
            "policy": "gated",
            "gate": "worktree_guard",
            "appliesTo": ["dsh"],
            "availability": "live",
            "evidence": "source",
        },
        {
            "native": "send_message",
            "canonical": "SendMessage",
            "mutating": True,
            "channel": "tool",
            "policy": "gated",
            "gate": "bootstrap_gate",
            "appliesTo": ["dsh"],
            "availability": "live",
            "evidence": "source",
        },
        {
            "native": "team_task_create",
            "canonical": "TaskCreate",
            "mutating": True,
            "channel": "tool",
            "policy": "exempt",
            "gate": None,
            "appliesTo": ["dsh"],
            "availability": "live",
            "evidence": "source",
            "reason": "no PreToolUse gate refuses board creates",
        },
        {
            "native": "team_task_update",
            "canonical": "TaskUpdate",
            "mutating": True,
            "channel": "tool",
            "policy": "gated",
            "gate": "handoff_ordering_gate",
            "appliesTo": ["dsh"],
            "availability": "live",
            "evidence": "source",
        },
        {
            "native": "pact_agent",
            "canonical": "Agent",
            "mutating": True,
            "channel": "bridge",
            "policy": "gated",
            "gate": "dispatch_gate",
            "appliesTo": ["dsh"],
            "availability": "bridge",
            "evidence": "witness",
        },
        {
            "native": "run_code",
            "canonical": "RunCode",
            "mutating": True,
            "channel": "ptc-transport",
            "policy": "gated",
            "gate": "run_code_capability",
            "appliesTo": ["dsh"],
            "availability": "packaged",
            "evidence": "witness",
        },
    ]
    return {
        "schemaVersion": 1,
        "observed": {
            "dshVersion": "0.2.2-rc.5",
            "profile": "pact",
            "at": "2026-12-02",
            "captureScope": "sdk-bindings",
        },
        "snapshot": {
            "source": "fixture",
            "tools": ["bash", "write", "edit", "send_message", "team_task_create", "team_task_update"],
        },
        "unsupportedCanonical": [
            {
                "canonical": "NotebookEdit",
                "appliesTo": ["claude-code"],
                "reason": "no DSH native tool",
            },
            {
                "canonical": "TaskStop",
                "appliesTo": ["claude-code"],
                "reason": "no DSH stop tool (G-09)",
            },
        ],
        "tools": tools,
    }


def evaluate(payload: dict[str, object], **kwargs) -> CatalogReport:
    return evaluate_catalog(payload, matrix=real_matrix(), **kwargs)


def test_a_complete_catalog_passes() -> None:
    report = evaluate(complete_catalog())
    assert report.failures == (), report.failures
    assert report.warnings == ()
    assert report.declared == 8
    assert report.observed == 6
    assert report.mutating == 8
    assert report.gated == 7
    assert report.exempt == 1
    assert report.unverified == 0


def test_a_mutating_canonical_with_no_row_fails() -> None:
    payload = complete_catalog()
    payload["tools"] = [
        row for row in payload["tools"] if row["native"] != "send_message"  # type: ignore[index]
    ]
    report = evaluate(payload)
    assert "mutating_tool_unmapped: SendMessage" in report.failures


def test_an_exempt_mutating_row_needs_a_reason() -> None:
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "team_task_create":
            row["reason"] = ""
    report = evaluate(payload)
    assert "exempt_without_reason: team_task_create" in report.failures


def test_a_gated_row_needs_a_known_gate_that_matches_its_canonical() -> None:
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["gate"] = "not_a_gate"
    report = evaluate(payload)
    assert "declared_gate_unknown: not_a_gate" in report.failures

    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["canonical"] = "Edit"
            row["gate"] = "merge_guard_pre"
    report = evaluate(payload)
    assert "gate_does_not_match_tool: merge_guard_pre Edit" in report.failures


def test_snapshot_and_live_rows_must_agree() -> None:
    payload = complete_catalog()
    payload["snapshot"]["tools"].append("present")  # type: ignore[index]
    report = evaluate(payload)
    assert "snapshot_tool_unmapped: present" in report.failures

    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["availability"] = "live"
    payload["snapshot"]["tools"] = ["write", "edit", "send_message", "team_task_create", "team_task_update"]  # type: ignore[index]
    report = evaluate(payload)
    assert "live_row_not_observed: bash" in report.failures


def test_duplicate_natives_are_refused() -> None:
    payload = complete_catalog()
    payload["tools"].append(deepcopy(payload["tools"][0]))  # type: ignore[index]
    report = evaluate(payload)
    assert "duplicate_native: bash" in report.failures


def test_unverified_rows_are_warnings_not_errors() -> None:
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "write":
            row["evidence"] = "unverified"
    report = evaluate(payload)
    assert "catalog_row_unverified: write" in report.warnings
    assert not any("write" in failure for failure in report.failures)


def test_live_drift_is_a_warning() -> None:
    report = evaluate(complete_catalog(), live_tools=["bash", "write", "present"])
    assert "live_tool_not_in_catalog: present" in report.warnings
    assert "catalog_tool_not_live: edit" in report.warnings
    assert "catalog_tool_not_live: send_message" in report.warnings
    assert report.failures == (), report.failures


def test_unreadable_catalog_raises_but_malformed_content_is_reported(tmp_path: Path) -> None:
    with pytest.raises(ToolCatalogError, match="missing"):
        read_catalog(tmp_path / "nope.json")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(ToolCatalogError, match="unreadable"):
        read_catalog(broken)
    malformed = deepcopy(complete_catalog())
    malformed["tools"][0].pop("mutating")  # type: ignore[index]
    report = evaluate(malformed)
    assert any("catalog_schema_invalid" in failure for failure in report.failures)


def test_the_real_catalog_covers_every_mutating_channel() -> None:
    root = harness_root()
    path = catalog_path(root)
    if not path.is_file():
        pytest.skip("the bridge catalog is not checked out")
    report = evaluate_catalog(read_catalog(path), matrix=real_matrix())
    assert report.failures == (), report.failures
    assert report.declared >= 50
    assert report.mutating >= 20
    assert report.gated >= 10
    assert report.unverified == 2, report.warnings

    kimi = evaluate_kimi_catalog()
    assert kimi.failures == (), kimi.failures
    assert kimi.warnings == (), kimi.warnings
    assert kimi.declared == 48
    assert kimi.observed == 26
    assert kimi.mutating == 26
    assert kimi.unverified == 0


def test_the_adapter_declares_the_catalog_it_ships() -> None:
    root = harness_root()
    assert DshAdapter.tool_catalog == str(CATALOG_RELATIVE)
    assert (root / DshAdapter.tool_catalog).is_file()
    assert KimiCodeAdapter.tool_catalog == "docs/conformance/kimi-code-tool-catalog.json"
    assert kimi_catalog_path().is_file()


def test_the_summary_is_the_doctor_shape() -> None:
    report = evaluate(complete_catalog())
    payload = report.to_dict()
    assert set(payload) == {"rows", "failures", "warnings", "summary"}
    summary = payload["summary"]
    assert isinstance(summary, dict)
    assert set(summary) == {"declared", "observed", "mutating", "gated", "exempt", "unverified"}


def test_run_code_is_a_mutating_canonical_and_must_be_covered() -> None:
    from pact_harness.runtime.vocabulary import CANONICAL_TOOLS, MUTATING_TOOLS

    assert "RunCode" in MUTATING_TOOLS
    assert MUTATING_TOOLS <= CANONICAL_TOOLS
    payload = complete_catalog()
    payload["tools"] = [
        row for row in payload["tools"] if row["native"] != "run_code"  # type: ignore[index]
    ]
    report = evaluate(payload)
    assert "mutating_tool_unmapped: RunCode" in report.failures


def test_a_snapshot_name_must_be_a_live_row_or_a_documented_exception() -> None:
    # S2: the snapshot is a live observation. A packaged/bridge row carrying a
    # snapshot name must be documented (declaredOnly), or it is a claim of an
    # observation that never happened.
    packaged = complete_catalog()
    for row in packaged["tools"]:  # type: ignore[index]
        if row["native"] == "write":
            row["availability"] = "packaged"
    report = evaluate(packaged)
    assert "snapshot_name_not_live: write (availability packaged)" in report.failures

    documented = complete_catalog()
    for row in documented["tools"]:  # type: ignore[index]
        if row["native"] == "write":
            row["availability"] = "packaged"
            row["declaredOnly"] = True
    assert not any(
        failure.startswith("snapshot_name_not_live:")
        for failure in evaluate(documented).failures
    )

    bridged = complete_catalog()
    for row in bridged["tools"]:  # type: ignore[index]
        if row["native"] == "write":
            row["availability"] = "bridge"
    assert not any(
        failure.startswith("snapshot_name_not_live:")
        for failure in evaluate(bridged).failures
    )


def test_declared_only_rows_are_not_asserted_against_the_matcher() -> None:
    # B1: a packaged/bridge row was never observed live, so asserting the gate
    # matcher admits it would be an unverified claim.
    live = complete_catalog()
    for row in live["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["canonical"] = "Edit"
            row["gate"] = "merge_guard_pre"
    report = evaluate(live)
    assert "gate_does_not_match_tool: merge_guard_pre Edit" in report.failures

    declared = complete_catalog()
    for row in declared["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["canonical"] = "Edit"
            row["gate"] = "merge_guard_pre"
            row["availability"] = "packaged"
            row["declaredOnly"] = True
    report = evaluate(declared)
    assert not any(
        failure.startswith("gate_does_not_match_tool:") for failure in report.failures
    )
    # Completeness still runs on the mutated row.
    assert "mutating_tool_unmapped: Bash" in report.failures


def test_unknown_catalog_row_keys_are_refused() -> None:
    payload = complete_catalog()
    payload["tools"][0]["typoField"] = True  # type: ignore[index]
    report = evaluate(payload)
    assert any(
        "unknown field(s) typoField" in failure for failure in report.failures
    )


def test_declared_only_only_serialises_when_true() -> None:
    report = evaluate(complete_catalog())
    row = next(item for item in report.rows if item.native == "bash")
    assert "declaredOnly" not in row.to_dict()
    declared = next(
        item
        for item in evaluate(
            {
                **complete_catalog(),
                "tools": [
                    {**row, "declaredOnly": True} if row["native"] == "bash" else row
                    for row in complete_catalog()["tools"]  # type: ignore[index]
                ],
            }
        ).rows
        if item.native == "bash"
    )
    assert declared.to_dict()["declaredOnly"] is True

@pytest.mark.parametrize("field", ["channel", "policy", "availability", "evidence"])
@pytest.mark.parametrize("bad_value", [[], {}, 7, None], ids=["list", "dict", "int", "none"])
def test_enum_fields_report_schema_errors_instead_of_raising(
    field: str, bad_value: object
) -> None:
    """G-48: an unhashable or non-string enum value is a reported row error.

    Before the guard, ``[] not in CHANNELS`` (and a dict) raised TypeError out
    of the validator, so a malformed row escaped as a traceback instead of a
    ``catalog_schema_invalid`` failure; the failure must name the row, field,
    offending type and the allowed set.
    """
    payload = deepcopy(complete_catalog())
    row = payload["tools"][0]  # type: ignore[index]
    native = row["native"]
    row[field] = bad_value
    report = evaluate(payload)  # must return a report, not raise
    expected_type = type(bad_value).__name__
    assert any(
        "catalog_schema_invalid" in failure
        and f"tools[{native}].{field}" in failure
        and expected_type in failure
        and "allowed" in failure
        for failure in report.failures
    ), report.failures


@pytest.mark.parametrize("field", ["channel", "policy", "availability", "evidence"])
def test_enum_fields_keep_the_allowed_set_and_value_in_the_error(field: str) -> None:
    payload = deepcopy(complete_catalog())
    row = payload["tools"][0]  # type: ignore[index]
    native = row["native"]
    row[field] = "not-a-valid-enum"
    report = evaluate(payload)
    assert any(
        "catalog_schema_invalid" in failure
        and f"tools[{native}].{field}" in failure
        and "not-a-valid-enum" in failure
        and "one of" in failure
        for failure in report.failures
    ), report.failures


def test_native_ask_is_a_boolean_on_a_tool_row() -> None:
    # P6 §2.2: the catalog row and the bridge constant are one binding; this is
    # the Python side's shape check (the JS binding test binds the two sets).
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["nativeAsk"] = True
            row["policy"] = "exempt"
            row["gate"] = None
            row["reason"] = "native-ask binding test row"
    report = evaluate(payload)
    assert report.failures == (), report.failures
    row = next(item for item in report.rows if item.native == "bash")
    assert row.to_dict()["nativeAsk"] is True


def test_native_ask_must_be_a_boolean() -> None:
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["nativeAsk"] = "yes"
    report = evaluate(payload)
    assert any(
        "tools[bash].nativeAsk must be a boolean" in failure for failure in report.failures
    ), report.failures


def test_native_ask_requires_the_tool_channel() -> None:
    # A dispatch-channel row is the bridge calling a host controller, not the
    # host asking a human: an ask there has no interaction to defer to.
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "pact_agent":
            row["nativeAsk"] = True
    report = evaluate(payload)
    assert any(
        'tools[pact_agent].nativeAsk requires channel "tool"' in failure
        for failure in report.failures
    ), report.failures


def test_native_ask_requires_an_exempt_gateless_row() -> None:
    # S1: the host owns the ask on a native-ask tool, so a gated row would
    # silently drop a gate's approval. Mutate an ordinary row into a gated
    # native-ask row and assert both invariants fire.
    payload = complete_catalog()
    for row in payload["tools"]:  # type: ignore[index]
        if row["native"] == "bash":
            row["nativeAsk"] = True
            row["policy"] = "gated"
            row["gate"] = "merge_guard_pre"
    report = evaluate(payload)
    assert any(
        'tools[bash].nativeAsk requires policy "exempt"' in failure
        for failure in report.failures
    ), report.failures
    assert any(
        "tools[bash].nativeAsk requires a null gate" in failure
        for failure in report.failures
    ), report.failures


def test_native_ask_serialises_only_when_true() -> None:
    report = evaluate(complete_catalog())
    row = next(item for item in report.rows if item.native == "bash")
    assert "nativeAsk" not in row.to_dict()


def test_observed_capture_scope_is_required_and_enumerated() -> None:
    payload = complete_catalog()
    payload["observed"]["captureScope"] = "desktop"  # type: ignore[index]
    report = evaluate(payload)
    assert any("observed.captureScope" in failure for failure in report.failures), report.failures

    missing = complete_catalog()
    missing["observed"].pop("captureScope")  # type: ignore[index]
    report = evaluate(missing)
    assert any("observed.captureScope" in failure for failure in report.failures), report.failures


def test_observed_agent_preset_must_be_a_string_or_null() -> None:
    payload = complete_catalog()
    payload["observed"]["agentPreset"] = 7  # type: ignore[index]
    report = evaluate(payload)
    assert any(
        "observed.agentPreset must be a string or null" in failure
        for failure in report.failures
    ), report.failures


def test_a_global_capture_is_one_structural_warning_not_a_row_flood() -> None:
    # P6 §2.6: a deployment-global capture cannot see agent-scoped tools, so the
    # per-row flood is one defect repeated. The summary names the root cause.
    report = evaluate(
        complete_catalog(), live_tools=["bash", "write", "present"], live_scope="global"
    )
    assert "live_tool_not_in_catalog: present" in report.warnings
    structural = [
        warning
        for warning in report.warnings
        if warning.startswith("catalog_capture_global_scope: ")
    ]
    assert len(structural) == 1, report.warnings
    assert "4 catalog row(s) marked live" in structural[0]
    assert "expected cause" in structural[0]
    assert "not a determined per-row cause" in structural[0]
    assert "edit" in structural[0] and "send_message" in structural[0]
    assert not any(
        warning.startswith("catalog_tool_not_live: ") for warning in report.warnings
    )


def test_an_agent_capture_keeps_the_per_row_drift_warnings() -> None:
    # The agent-scope capture is the first composition where the drift signal is
    # meaningful, so it keeps today's per-row behaviour.
    report = evaluate(
        complete_catalog(), live_tools=["bash", "write", "present"], live_scope="agent"
    )
    assert "catalog_tool_not_live: edit" in report.warnings
    assert "catalog_tool_not_live: send_message" in report.warnings
    assert not any(
        warning.startswith("catalog_capture_global_scope: ") for warning in report.warnings
    )


def test_a_legacy_record_keeps_the_note_and_the_per_row_warnings() -> None:
    report = evaluate(complete_catalog(), live_tools=["bash", "write", "present"])
    assert "catalog_tool_not_live: edit" in report.warnings
    assert (
        "catalog_capture_scope_unknown: the activation record predates the scope field"
        in report.warnings
    )


def test_an_unknown_capture_scope_warns_instead_of_reading_as_agent() -> None:
    # N3: a future deployment value must not be silently treated as an agent
    # capture; the unknown value is named in the warning.
    report = evaluate(
        complete_catalog(), live_tools=["bash", "write", "present"], live_scope="deployment"
    )
    assert "catalog_tool_not_live: edit" in report.warnings
    unknown = [
        warning
        for warning in report.warnings
        if warning.startswith("catalog_capture_scope_unknown: ")
    ]
    assert len(unknown) == 1, report.warnings
    assert "deployment" in unknown[0]


def test_a_declared_mutating_name_in_mutating_tools_is_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pact_harness.conformance import catalog as catalog_module
    from pact_harness.runtime.vocabulary import MUTATING_TOOLS

    assert evaluate(complete_catalog()).failures == ()
    monkeypatch.setattr(
        catalog_module, "MUTATING_TOOLS", MUTATING_TOOLS | frozenset({"CronCreate"})
    )
    report = evaluate(complete_catalog())
    assert "declared_name_in_mutating_tools: CronCreate" in report.failures


def test_a_declared_name_in_the_catalog_is_a_failure() -> None:
    payload = complete_catalog()
    payload["unsupportedCanonical"] = list(payload.get("unsupportedCanonical", [])) + [  # type: ignore[arg-type]
        {
            "canonical": "Workflow",
            "appliesTo": ["dsh"],
            "reason": "synthetic boundary violation: a declared name must not be catalogued",
        }
    ]
    report = evaluate(payload)
    assert "declared_name_in_catalog: Workflow" in report.failures


def test_a_declared_entry_without_owner_is_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pact_harness.conformance import catalog as catalog_module
    from pact_harness.runtime.vocabulary import DeclaredName

    monkeypatch.setattr(
        catalog_module,
        "DECLARED_UPSTREAM_ONLY",
        {
            "CronCreate": DeclaredName(
                reason=" ",
                owner="",
                mutating=True,
                source="matcher:PreToolUse:acceptance_stall_launcher",
            )
        },
    )
    monkeypatch.setattr(
        catalog_module, "declared_mutating_names", lambda: frozenset({"CronCreate"})
    )
    report = evaluate(complete_catalog())
    assert "declared_name_without_owner: CronCreate" in report.failures

