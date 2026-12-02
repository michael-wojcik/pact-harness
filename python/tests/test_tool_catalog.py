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


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def real_matrix() -> GateMatrix:
    return load_matrix(harness_matrix_path(harness_root()))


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
        "observed": {"dshVersion": "0.2.2-rc.5", "profile": "pact", "at": "2026-12-02"},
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
    report = evaluate_catalog(read_catalog(path), matrix=real_matrix(), source=path)
    assert report.failures == (), report.failures
    assert report.declared >= 50
    assert report.mutating >= 20
    assert report.gated >= 10
    assert report.unverified == 2, report.warnings


def test_the_adapter_declares_the_catalog_it_ships() -> None:
    root = harness_root()
    assert DshAdapter.tool_catalog == str(CATALOG_RELATIVE)
    assert (root / DshAdapter.tool_catalog).is_file()


def test_the_summary_is_the_doctor_shape() -> None:
    report = evaluate(complete_catalog())
    payload = report.to_dict()
    assert set(payload) == {"rows", "failures", "warnings", "summary"}
    summary = payload["summary"]
    assert isinstance(summary, dict)
    assert set(summary) == {"declared", "observed", "mutating", "gated", "exempt", "unverified"}
