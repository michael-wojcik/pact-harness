"""Event coverage: the declaration the bridge makes and the registry it serves.

G-03 exists because a dead event looks alive. These tests bind two independent
lists together: the vendored registry (what would run) and the bridge declaration
(what the platform actually builds). Checks 1-6 drive the evaluation from a
fixture frozen to the design so they stay runnable while the JS half is in flight;
check 7 reads the real adapters/dsh declaration and is the integration gate -- it
fails, never skips, when the declaration is absent or node cannot read it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters import dsh as dsh_module
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.capabilities import T3_REQUIREMENTS, Capability, Tier
from pact_harness.conformance import coverage
from pact_harness.conformance.coverage import (
    DECLARE_UNSUPPORTED,
    EMITTED,
    BridgeInventory,
    EmittedKind,
    UnsupportedDeclaration,
    evaluate_coverage,
    read_bridge_inventory,
    summarize,
)
from pact_harness.contract import ActorRef, EventV1, SessionRef, TaskRef, ToolRef
from pact_harness import engine
from pact_harness.runtime.manifest import KIND_BY_MANIFEST, MANIFEST_BY_KIND

#: The declaration design section 3.1 freezes. Fixture-driven so checks 1-6 do
#: not depend on coder-bridge having landed; test 7 reads the real file.
EMITTED_FIXTURE = (
    {"kind": "session.start", "dshHook": "agent/created"},
    {"kind": "session.end", "dshHook": "session/disposed"},
    {"kind": "prompt.submit", "dshHook": "agent/pre-step"},
    {"kind": "tool.pre", "dshHook": "tools/pre-execute"},
    {"kind": "agent.spawn.pre", "dshHook": "tools/pre-execute"},
    {"kind": "tool.post", "dshHook": "tools/post-execute"},
    {"kind": "tool.fail", "dshHook": "tools/post-execute"},
    {"kind": "agent.start", "dshHook": "subagent/start"},
    {"kind": "agent.stop", "dshHook": "subagent/end"},
    {"kind": "agent.idle", "dshHook": "agent/status"},
    {"kind": "turn.stop", "dshHook": "agent/turn-stopping"},
    {"kind": "task.completed", "dshHook": "session/event:team/task"},
    {"kind": "compact.post", "dshHook": "session/event:compaction/end"},
)

UNSUPPORTED_FIXTURE = {
    "manifest": "PreCompact",
    "capability": "event.compact.pre",
    "reason": (
        "custom_instructions has no DSH rendering seam (decisions.js renders "
        "deny/ask/cancel/block/inject/notify only)"
    ),
    "warning": (
        "PreCompact hooks (precompact_state_reminder.py) cannot run on DSH; "
        "the custom_instructions channel is unsupported"
    ),
}

#: Object.values(CANONICAL_TOOLS) from adapters/dsh/lib/tools.js.
CANONICAL_TOOLS_FIXTURE = frozenset(
    {
        "Agent",
        "AskUserQuestion",
        "Bash",
        "Edit",
        "ExitPlanMode",
        "Glob",
        "Grep",
        "Read",
        "RunCode",
        "SendMessage",
        "Skill",
        "TaskCreate",
        "TaskGet",
        "TaskList",
        "TaskUpdate",
        "TodoWrite",
        "Write",
    }
)


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def plugin_root() -> Path:
    candidate = paths.resolve_plugin_root(env={}, harness_root=harness_root())
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def fixture_inventory() -> BridgeInventory:
    emitted = tuple(
        EmittedKind(
            kind=item["kind"],
            dsh_hook=item["dshHook"],
            manifest=MANIFEST_BY_KIND[item["kind"]],
        )
        for item in EMITTED_FIXTURE
    )
    unsupported = (UnsupportedDeclaration(**UNSUPPORTED_FIXTURE),)
    return BridgeInventory(
        emitted=emitted,
        unsupported=unsupported,
        canonical_tools=CANONICAL_TOOLS_FIXTURE,
    )


def fixture_report() -> coverage.CoverageReport:
    return evaluate_coverage(plugin_root(), "dsh", fixture_inventory())


def without_kind(inventory: BridgeInventory, kind: str) -> BridgeInventory:
    return BridgeInventory(
        emitted=tuple(item for item in inventory.emitted if item.kind != kind),
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
    )


def event_for(kind: str) -> EventV1:
    base: dict[str, object] = {
        "id": "evt_1",
        "kind": kind,
        "at": "2026-11-24T12:00:00Z",
        "adapter": "dsh",
        "session": SessionRef(id="sess", cwd="/tmp/project"),
        "actor": ActorRef(role="lead", name="lead", type="pact-orchestrator"),
    }
    if kind in {"tool.pre", "tool.post", "tool.fail"}:
        base["tool"] = ToolRef(canonical="Edit", native="edit", input={})
    elif kind == "task.completed":
        base["task"] = TaskRef(id="task-1")
    return EventV1(**base)  # type: ignore[arg-type]


def test_every_registration_is_accounted_for() -> None:
    report = fixture_report()
    assert report.registrations == 34
    assert len(report.rows) == 34
    assert {row.verdict for row in report.rows} == {EMITTED, DECLARE_UNSUPPORTED}
    assert report.failures == ()


def test_the_p1_emitters_are_witnessed() -> None:
    report = fixture_report()
    emitted_manifests = {item.manifest for item in report.emitted}
    assert "TaskCompleted" in emitted_manifests
    assert "PostCompact" in emitted_manifests
    precompact = [row for row in report.rows if row.event == "PreCompact"]
    assert len(precompact) == 1
    assert precompact[0].verdict == DECLARE_UNSUPPORTED
    task_completed = [row for row in report.rows if row.event == "TaskCompleted"]
    assert len(task_completed) == 1
    assert task_completed[0].verdict == EMITTED
    # A manifest with two kinds must name both: naming one would tell a Bash gate
    # it depends on the spawn emitter. PreToolUse carries tool.pre + agent.spawn.pre.
    pretool = [row for row in report.rows if row.event == "PreToolUse"]
    assert pretool
    assert {row.detail for row in pretool} == {
        "emitted by kinds tool.pre, agent.spawn.pre"
    }
    assert task_completed[0].detail == "emitted by kind task.completed"


def test_every_declared_event_capability_has_a_witness() -> None:
    report = fixture_report()
    assert not [failure for failure in report.failures if "capability_without_witness" in failure]
    declared = DshAdapter().capabilities
    assert declared.tier is Tier.T2
    assert declared.missing(T3_REQUIREMENTS) == {Capability.EVENT_COMPACT_PRE}
    assert not declared.has(Capability.EVENT_COMPACT_PRE)
    assert not declared.has(Capability.UI_COMPACT_INSTRUCTIONS)


def test_the_unsupported_warning_reaches_the_doctor(monkeypatch, capsys) -> None:
    from pact_harness import cli

    inventory = fixture_inventory()
    monkeypatch.setattr(
        coverage, "read_bridge_inventory", lambda *args, **kwargs: inventory
    )
    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["tier"] == "T2"
    assert payload["event_coverage"] is not None
    assert payload["event_coverage"]["registrations"] == 34
    unsupported = payload["event_coverage"]["unsupported"]
    assert len(unsupported) == 1
    assert unsupported[0]["warning"].strip()
    assert unsupported[0]["warning"] in payload["warnings"]
    assert not payload["event_coverage"]["failures"]
    pretool_rows = [
        row
        for row in payload["event_coverage"]["rows"]
        if row["event"] == "PreToolUse"
    ]
    assert pretool_rows
    assert {row["detail"] for row in pretool_rows} == {
        "emitted by kinds tool.pre, agent.spawn.pre"
    }

    cli.main(["doctor", "--adapter", "dsh"])
    text = capsys.readouterr().out
    assert "event coverage: 34/34 registrations reachable, 1 declared unsupported" in text


def test_the_frame_map_is_single_sourced() -> None:
    assert engine.MANIFEST_BY_KIND is MANIFEST_BY_KIND
    assert engine._KIND_TO_MANIFEST is MANIFEST_BY_KIND
    assert dsh_module.MANIFEST_BY_KIND is MANIFEST_BY_KIND
    for kind, manifest in MANIFEST_BY_KIND.items():
        frame = json.loads(DshAdapter().legacy_stdin(event_for(kind)).data)
        assert frame["hook_event_name"] == manifest, kind
    for manifest, kinds in KIND_BY_MANIFEST.items():
        assert sorted(kind for kind, value in MANIFEST_BY_KIND.items() if value == manifest) == list(kinds)


def test_a_missing_emitter_is_reported() -> None:
    # The mutation test: if the declaration is edited to drop an emitter, the
    # checks must FAIL. A coverage test that cannot fail is a verbose pass.
    report = evaluate_coverage(
        plugin_root(), "dsh", without_kind(fixture_inventory(), "tool.post")
    )
    assert any("never_emitted: PostToolUse" in failure for failure in report.failures)
    assert any(
        "capability_without_witness: event.tool.post" in failure
        for failure in report.failures
    )
    # Same mutation for the capability with no EVENT_CAPABILITIES entry: the
    # kind-derived witness rule (approved) is what makes this observable.
    spawn_report = evaluate_coverage(
        plugin_root(), "dsh", without_kind(fixture_inventory(), "agent.spawn.pre")
    )
    assert any(
        "capability_without_witness: event.agent.spawn.pre" in failure
        for failure in spawn_report.failures
    )


def test_unreadable_evidence_raises_coverage_error(tmp_path: Path) -> None:
    # CoverageError is the "evidence could not be read" signal: the test fails,
    # the doctor warns. It must never be a silent pass.
    events_js, tools_js = coverage.bridge_inventory_paths(harness_root())
    with pytest.raises(coverage.CoverageError, match="node not found"):
        read_bridge_inventory(events_js, tools_js, node=str(tmp_path / "no-node"))
    with pytest.raises(coverage.CoverageError, match="bridge module missing"):
        read_bridge_inventory(tmp_path / "events.js", tmp_path / "tools.js")


def test_the_real_bridge_declaration_matches_the_frozen_shape() -> None:
    # The integration gate. coder-bridge must export EMITTED_EVENTS and
    # UNSUPPORTED_EVENTS from events.js and CANONICAL_TOOL_NAMES from tools.js;
    # until then this fails with a CoverageError naming the missing export.
    events_js, tools_js = coverage.bridge_inventory_paths(harness_root())
    inventory = read_bridge_inventory(events_js, tools_js)
    assert len(inventory.emitted) == 13
    assert [item.kind for item in inventory.emitted].count("task.completed") == 1
    assert [item.kind for item in inventory.emitted].count("compact.post") == 1
    assert len(inventory.unsupported) == 1
    assert inventory.unsupported[0].manifest == "PreCompact"
    report = evaluate_coverage(plugin_root(), "dsh", inventory)
    assert report.registrations == 34
    assert report.failures == (), report.failures
    summary = summarize(report)
    assert summary["reachable"] == 34
