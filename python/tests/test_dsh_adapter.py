"""The DSH adapter, Python side: the frame it synthesises for the hooks."""

from __future__ import annotations

import json
from pathlib import Path

from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.dsh import LEAD_AGENT_TYPE, DshAdapter
from pact_harness.capabilities import T3_REQUIREMENTS, Capability, Tier
from pact_harness.contract import ActorRef, EventV1, SessionRef, TaskRef, TeamRef, ToolRef


def adapter() -> DshAdapter:
    return DshAdapter()


def event(**overrides) -> EventV1:
    base = dict(
        id="evt_1",
        kind="tool.pre",
        at="2026-11-24T12:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess", cwd="/tmp/project"),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(canonical="Edit", native="edit", input={"file_path": "/tmp/project/a.py"}),
    )
    base.update(overrides)
    return EventV1(**base)


def frame_of(dsh: DshAdapter, value: EventV1) -> dict:
    return json.loads(dsh.legacy_stdin(value).data)


def test_declares_the_enforced_tier() -> None:
    """T3 requires PreCompact, which DSH has no rendering seam for.

    G-03 is exactly this correction: the honest tier is T2, and the missing
    requirement is named rather than hidden behind a passing doctor.
    """
    declared = adapter().capabilities
    assert declared.tier is Tier.T2
    assert declared.missing(T3_REQUIREMENTS) == {Capability.EVENT_COMPACT_PRE}


def test_normalize_accepts_the_contract_document() -> None:
    document = event().to_dict()
    assert adapter().normalize(document) == event()


def test_lead_maps_onto_the_type_the_hooks_classify_by() -> None:
    frame = frame_of(adapter(), event())
    assert frame["agent_type"] == LEAD_AGENT_TYPE


def test_teammate_maps_onto_its_own_type() -> None:
    teammate = event(actor=ActorRef(role="teammate", name="architect", type="pact-architect"))
    assert frame_of(adapter(), teammate)["agent_type"] == "pact-architect"


def test_teammate_without_a_type_falls_back_to_its_name() -> None:
    teammate = event(actor=ActorRef(role="teammate", name="coder"))
    assert frame_of(adapter(), teammate)["agent_type"] == "coder"


def test_unknown_role_omits_the_field_entirely() -> None:
    plain = event(actor=ActorRef(role="unknown"))
    assert "agent_type" not in frame_of(adapter(), plain)


def test_tool_fields_come_from_the_canonical_name() -> None:
    frame = frame_of(adapter(), event())
    assert frame["tool_name"] == "Edit"
    assert frame["tool_input"] == {"file_path": "/tmp/project/a.py"}
    assert frame["hook_event_name"] == "PreToolUse"


def test_a_spawn_request_becomes_an_agent_tool_call() -> None:
    spawn = EventV1(
        id="evt_spawn",
        kind="agent.spawn.pre",
        at="2026-11-24T12:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess", cwd="/tmp/project"),
        actor=ActorRef(role="lead"),
        payload={
            "subagent_type": "pact-architect",
            "name": "architect",
            "prompt": "design it",
            "description": "architecture",
        },
    )
    frame = frame_of(adapter(), spawn)
    assert frame["tool_name"] == "Agent"
    assert frame["tool_input"]["subagent_type"] == "pact-architect"
    assert frame["hook_event_name"] == "PreToolUse"


def test_a_task_event_carries_its_task() -> None:
    completed = event(
        kind="task.completed",
        tool=None,
        task=TaskRef(
            id="task-7",
            subject="CODE: feature",
            team_name="pact-team",
            teammate_name="backend",
        ),
    )
    frame = frame_of(adapter(), completed)
    assert frame["task_id"] == "task-7"
    assert frame["task_subject"] == "CODE: feature"
    assert frame["teammate_name"] == "backend"
    assert frame["hook_event_name"] == "TaskCompleted"


def test_team_name_reaches_the_frame() -> None:
    with_team = event(team=TeamRef(name="pact-team"))
    assert frame_of(adapter(), with_team)["team_name"] == "pact-team"


def test_hook_environment_points_at_the_dsh_state_root(tmp_path: Path) -> None:
    context = AdapterContext(
        plugin_root=Path("/tmp/plugin"),
        state_root=Path("/tmp/state"),
        base_env={"PATH": "/usr/bin"},
    )
    env = adapter().hook_env(event(), context)
    assert env.values["CLAUDE_CONFIG_DIR"] == "/tmp/state"
    assert env.values["CLAUDE_PROJECT_DIR"] == "/tmp/project"
    assert env.values["CLAUDE_CODE_SESSION_ID"] == "sess"


def test_declares_the_tool_catalog_it_ships() -> None:
    # G-22: the doctor resolves this declaration against the harness checkout,
    # so it must be a checkout-relative path, not a package-relative one.
    assert DshAdapter.tool_catalog == "adapters/dsh/lib/tool-catalog.json"


def test_the_declared_catalog_exists_in_the_checkout() -> None:
    from pact_harness import paths

    root = paths.find_harness_root()
    if root is None:
        return
    assert (root / DshAdapter.tool_catalog).is_file()


def test_declares_the_claim_matrix_it_ships() -> None:
    # P6 §1.9: the doctor resolves this declaration against the harness
    # checkout, so it must be a checkout-relative path, not a package one.
    assert DshAdapter.claim_matrix == "docs/conformance/claim-matrix.json"


def test_the_declared_claim_matrix_exists_in_the_checkout() -> None:
    from pact_harness import paths

    root = paths.find_harness_root()
    if root is None:
        return
    assert (root / DshAdapter.claim_matrix).is_file()


def test_the_bridge_never_invokes_plugin_management() -> None:
    # C2's standing guarantee: the host owns install/update authority. The
    # bridge may *probe* the services (buildActivationExtras) but never call
    # the tools. Tool-name strings must not appear in bridge source at all;
    # the service probes are exactly one occurrence each.
    #
    # Scan-scope note (P6 §6.3): the design's snippet rglobs every *.js under
    # adapters/dsh, but adapters/dsh/test/tool_catalog.test.js legitimately
    # asserts on the committed catalog's plugin rows, so that fixture would fail
    # the "no tool-name string" rule without the bridge changing. "Bridge
    # source" is the non-test tree; the probe counts below are the allowlist, so
    # a new invocation path in the bridge moves them and fails this test.
    from pact_harness import paths

    root = paths.find_harness_root()
    if root is None:
        return
    sources = {
        str(path.relative_to(root)): path.read_text(encoding="utf-8")
        for path in (root / "adapters" / "dsh").rglob("*.js")
        if "test" not in path.relative_to(root).parts
    }
    files = ", ".join(sorted(sources))
    joined = "\n".join(sources.values())
    assert "plugin_manager" not in joined and "plugin_market" not in joined, (
        f"a bridge source names a plugin-management tool (scanned: {files})"
    )
    # Design §6.3's literal count==1 is not reachable by the natural probe:
    # `pluginManager: Boolean(safeService(ctx, 'pluginManager'))` names the
    # service twice (property key + probe argument). The allowlist is therefore
    # "exactly one probe each", which a new invocation path still breaks:
    # one property key plus one safeService probe argument, counted exactly.
    assert joined.count("safeService(ctx, 'pluginMarket')") == 1, (
        "exactly one plugin-market presence probe is allowed "
        f"(pluginMarket={joined.count('pluginMarket')}; scanned: {files})"
    )
    assert joined.count("safeService(ctx, 'pluginManager')") == 1, (
        "exactly one plugin-manager presence probe is allowed "
        f"(pluginManager={joined.count('pluginManager')}; scanned: {files})"
    )
    assert joined.count("pluginManager") == 2 and joined.count("pluginMarket") == 2, (
        "the services probe must be the only plugin-management reference "
        f"(pluginManager={joined.count('pluginManager')}, "
        f"pluginMarket={joined.count('pluginMarket')}; scanned: {files})"
    )
