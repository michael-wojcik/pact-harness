"""Event coverage: the declaration the bridge makes and the registry it serves.

G-03 exists because a dead event looks alive. These tests bind two independent
lists together: the vendored registry (what would run) and the bridge declaration
(what the platform actually builds). Checks 1-6 drive the evaluation from a
fixture frozen to the design so they stay runnable while the JS half is in flight;
check 7 reads the real adapters/dsh declaration and is the integration gate -- it
fails, never skips, when the declaration is absent or node cannot read it.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters import claude_code as claude_module
from pact_harness.adapters import dsh as dsh_module
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.capabilities import (
    T3_REQUIREMENTS,
    Capability,
    CapabilitySet,
    Tier,
)
from pact_harness.conformance import coverage
from pact_harness.conformance.coverage import (
    DECLARE_UNSUPPORTED,
    EMITTED,
    MATCHER_GAP,
    BridgeInventory,
    EmittedKind,
    UnsupportedDeclaration,
    evaluate_coverage,
    read_bridge_inventory,
    summarize,
)
from pact_harness.runtime.vocabulary import gate_vocabulary
from pact_harness.contract import ActorRef, EventV1, SessionRef, TaskRef, ToolRef
from pact_harness import engine
from pact_harness.runtime.manifest import KIND_BY_MANIFEST, MANIFEST_BY_KIND

from matcher_fixtures import ANCHORED_V494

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
    assert report.registrations == 35
    assert len(report.rows) == 35
    assert {row.verdict for row in report.rows} == {EMITTED, DECLARE_UNSUPPORTED}
    assert report.failures == ()
    # AR-S2: the summary may not contradict the table. Reachable is the EMITTED
    # count; the declared-unsupported row is accounted for, not reachable.
    emitted = [row for row in report.rows if row.verdict == EMITTED]
    declared_unsupported = [
        row for row in report.rows if row.verdict == DECLARE_UNSUPPORTED
    ]
    assert len(emitted) == 34
    assert len(declared_unsupported) == 1
    assert summarize(report)["reachable"] == len(emitted)


#: The exact PreToolUse row detail at the absorbed pin. The launcher's anchored
#: matcher names fourteen tools the DSH adapter cannot emit: the twelve declared
#: names plus the pre-existing NotebookEdit and TaskStop. Exact set equality is
#: the point: containment stays green if a regression drops a declared name but
#: keeps NotebookEdit (architect N2).
PRETOOL_EMITTED_DETAIL = "emitted by kinds tool.pre, agent.spawn.pre"
PRETOOL_UNEMITTABLE_DETAIL = (
    "emitted by kinds tool.pre, agent.spawn.pre; dsh adapter cannot emit: "
    "CronCreate, CronDelete, EnterWorktree, ExitWorktree, KillShell, MultiEdit, "
    "NotebookEdit, Poll, PushNotification, REPL, RemoteTrigger, Task, TaskStop, "
    "Workflow"
)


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
    # Exact set equality, not containment: the note must carry every declared
    # name (plus NotebookEdit and TaskStop), so a regression that drops one
    # declared name while keeping NotebookEdit reds here.
    assert {row.detail for row in pretool} == {
        PRETOOL_EMITTED_DETAIL,
        PRETOOL_UNEMITTABLE_DETAIL,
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


#: Activation record written into the isolated PACT_HOME. Unknown top-level
#: keys are ignored by the gate/tool readers; fixtureMarker witnesses which
#: file the doctor actually read.
FIXTURE_ACTIVATION = {
    "schemaVersion": 1,
    "mode": "shadow",
    "activatedAt": "2026-12-17T00:00:00Z",
    "fixtureMarker": "isolated-fixture-activation",
    "tools": {
        "capturedAt": "2026-12-17T00:00:00Z",
        "scope": "agent",
        "names": [
            "list_agents",
            "send_message",
            "team_task_create",
            "team_task_get",
            "team_task_list",
            "team_task_update",
            "wait_agent",
        ],
    },
    "services": {"agentTeams": True, "subagents": True, "tools": True},
}

#: Negative control planted at the live/fallback state roots. If the doctor
#: reads one of these instead of PACT_HOME, agentTeams=False fails closed and
#: the marker identifies the leaked record.
DECOY_ACTIVATION = {
    "schemaVersion": 1,
    "mode": "shadow",
    "activatedAt": "2026-12-17T00:00:00Z",
    "fixtureMarker": "decoy-live-activation",
    "services": {"agentTeams": False, "subagents": False, "tools": False},
}


def write_doctor_activation(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def isolate_doctor_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Path]:
    """Give the doctor scratch state for every root and environment seam.

    F2: patching DSH_HOME alone left HOME, PACT_HOME, CLAUDE_CONFIG_DIR, TMPDIR
    and adapter/gate knobs pointing at the developer's live environment, so the
    doctor could read a real dsh-activation.json (or real profile/memory roots).
    Every root the doctor resolves is pinned under tmp_path, ambient adapter and
    gate-mode knobs are cleared, and PACT_GH answers with a local stub so no
    real gh process or network call is involved.
    """
    roots = {
        "home": tmp_path / "home",
        "pact_home": tmp_path / "pact-home",
        "claude_config": tmp_path / "claude-config",
        "dsh_home": tmp_path / "dsh-home",
        "tmp": tmp_path / "tmp",
    }
    for path in roots.values():
        path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(roots["home"]))
    monkeypatch.setenv("PACT_HOME", str(roots["pact_home"]))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(roots["claude_config"]))
    monkeypatch.setenv("DSH_HOME", str(roots["dsh_home"]))
    monkeypatch.setenv("TMPDIR", str(roots["tmp"]))
    for name in (
        "CLAUDE_PLUGIN_ROOT",
        "CLAUDE_PROJECT_DIR",
        "DSH_CLI",
        "DSH_PROFILE",
        "DSH_SESSION_ID",
        "PACT_ADAPTER",
        "PACT_CORPUS_OUT",
        "PACT_DEV_LINK",
        "PACT_DSH_PYTHON",
        "PACT_DISPATCH_INLINE_MISSION_MODE",
        "PACT_DISPATCH_VARIETY_MODE",
        "PACT_PYTHON",
        "PACT_TEST_MEMORY_DIR",
        "PACT_WARM_DEBUG",
    ):
        monkeypatch.delenv(name, raising=False)

    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir(parents=True, exist_ok=True)
    gh.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  auth) exit 0 ;;\n"
        "  api) printf '5000\\n'; exit 0 ;;\n"
        "esac\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PACT_GH", str(gh))

    # Positive control on the isolation itself: HOME and PACT_HOME resolution
    # really point at the scratch roots before the doctor is invoked.
    assert Path.home() == roots["home"]
    assert paths.resolve_state_root(adapter="dsh").path == roots["pact_home"]
    return roots


def isolate_doctor_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Path]:
    """Isolate all doctor state and install the fixture inventory + activation."""
    roots = isolate_doctor_state(tmp_path, monkeypatch)
    write_doctor_activation(
        roots["pact_home"] / "pact-harness" / "dsh-activation.json",
        FIXTURE_ACTIVATION,
    )
    inventory = fixture_inventory()
    monkeypatch.setattr(
        coverage, "read_bridge_inventory", lambda *args, **kwargs: inventory
    )
    return roots


def ambient_live_state_roots() -> tuple[Path, ...]:
    """State roots from the caller's environment before test isolation."""
    roots: list[Path] = []
    home = os.environ.get("HOME")
    if home:
        roots.extend((Path(home) / ".pact", Path(home) / ".claude"))
    for name in ("PACT_HOME", "CLAUDE_CONFIG_DIR", "DSH_HOME"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value))
    return tuple(roots)


@contextmanager
def forbid_reads_under(*forbidden: Path):
    """Sentinel: fail if Python-level reads touch any ambient live-state root.

    F2's guard against a vacuous pass: even if a future reader bypasses
    PACT_HOME precedence, reading the launch environment's live state fails
    loudly instead of silently producing passing measured counts.
    """
    roots = tuple(path.resolve() for path in forbidden)

    def check(candidate: object) -> None:
        if isinstance(candidate, int):
            return
        try:
            resolved = Path(os.fsdecode(candidate)).resolve()
        except (OSError, TypeError, ValueError):
            return
        for root in roots:
            if resolved == root or root in resolved.parents:
                raise AssertionError(
                    f"live state path accessed during isolated doctor: {resolved}"
                )

    original_builtins_open = builtins.open
    original_io_open = io.open
    original_scandir = os.scandir
    original_listdir = os.listdir

    def guarded_builtins_open(file, *args, **kwargs):
        check(file)
        return original_builtins_open(file, *args, **kwargs)

    def guarded_io_open(file, *args, **kwargs):
        check(file)
        return original_io_open(file, *args, **kwargs)

    def guarded_scandir(path="."):
        check(path)
        return original_scandir(path)

    def guarded_listdir(path="."):
        check(path)
        return original_listdir(path)

    builtins.open = guarded_builtins_open
    io.open = guarded_io_open
    os.scandir = guarded_scandir
    os.listdir = guarded_listdir
    try:
        yield
    finally:
        builtins.open = original_builtins_open
        io.open = original_io_open
        os.scandir = original_scandir
        os.listdir = original_listdir


def assert_measured_unsupported_warning(payload: dict) -> None:
    assert payload["tier"] == "T2"
    assert payload["event_coverage"] is not None
    assert payload["event_coverage"]["registrations"] == 35
    unsupported = payload["event_coverage"]["unsupported"]
    assert len(unsupported) == 1
    assert unsupported[0]["warning"] == UNSUPPORTED_FIXTURE["warning"]
    assert unsupported[0]["warning"].strip()
    assert unsupported[0]["warning"] in payload["warnings"]
    assert not payload["event_coverage"]["failures"]
    # AR-S2: PreCompact is accounted for but NOT reachable.
    assert payload["event_coverage"]["reachable"] == 34
    pretool_rows = [
        row
        for row in payload["event_coverage"]["rows"]
        if row["event"] == "PreToolUse"
    ]
    assert pretool_rows
    # Exact set equality of the doctor's rendered details, not containment: the
    # note must carry every declared name plus NotebookEdit and TaskStop, so a
    # regression that drops one declared name reds here (architect N2).
    assert {row["detail"] for row in pretool_rows} == {
        PRETOOL_EMITTED_DETAIL,
        PRETOOL_UNEMITTABLE_DETAIL,
    }


def test_the_unsupported_warning_reaches_the_doctor(
    tmp_path, monkeypatch, capsys
) -> None:
    from pact_harness import cli

    # S5 + F2: every doctor state root is scratch, not the developer's live
    # DSH/PACT/Claude homes; measured counts come from the fixture inventory
    # and the fixture activation is the record the doctor reads.
    live_roots = ambient_live_state_roots()
    isolate_doctor_fixture(tmp_path, monkeypatch)
    with forbid_reads_under(*live_roots):
        code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert payload["activation"] == FIXTURE_ACTIVATION
    assert payload["activation_error"] is None
    assert_measured_unsupported_warning(payload)

    with forbid_reads_under(*live_roots):
        cli.main(["doctor", "--adapter", "dsh"])
    text = capsys.readouterr().out
    assert "event coverage: 34/35 registrations reachable, 1 declared unsupported" in text


def test_doctor_warning_ignores_decoy_live_activation(
    tmp_path, monkeypatch, capsys
) -> None:
    from pact_harness import cli

    live_roots = ambient_live_state_roots()
    roots = isolate_doctor_fixture(tmp_path, monkeypatch)
    # Decoys sit exactly where the pre-isolation doctor looked by default:
    # ~/.pact (DSH default state root), $CLAUDE_CONFIG_DIR (Claude Code
    # override) and ~/.claude (Claude Code fallback / memory-pinned home).
    decoy_paths = [
        roots["home"] / ".pact" / "pact-harness" / "dsh-activation.json",
        roots["home"] / ".claude" / "pact-harness" / "dsh-activation.json",
        roots["claude_config"] / "pact-harness" / "dsh-activation.json",
    ]
    for path in decoy_paths:
        write_doctor_activation(path, DECOY_ACTIVATION)
    # Negative-control guard: the decoys are real readable activation records
    # at the default roots, while PACT_HOME selects the fixture root.
    assert all(path.is_file() for path in decoy_paths)
    assert paths.resolve_state_root(adapter="dsh").path == roots["pact_home"]

    with forbid_reads_under(*live_roots):
        code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    raw = capsys.readouterr().out
    payload = json.loads(raw)
    assert code == 0, payload["errors"]
    assert payload["errors"] == []
    assert payload["activation"] == FIXTURE_ACTIVATION
    assert payload["activation"]["fixtureMarker"] == "isolated-fixture-activation"
    assert payload["activation_error"] is None
    assert str(DECOY_ACTIVATION["fixtureMarker"]) not in raw
    assert "task board unavailable" not in raw
    assert_measured_unsupported_warning(payload)

    with forbid_reads_under(*live_roots):
        cli.main(["doctor", "--adapter", "dsh"])
    text = capsys.readouterr().out
    assert "event coverage: 34/35 registrations reachable, 1 declared unsupported" in text


def test_the_frame_map_is_single_sourced() -> None:
    assert engine.MANIFEST_BY_KIND is MANIFEST_BY_KIND
    assert engine._KIND_TO_MANIFEST is MANIFEST_BY_KIND
    assert dsh_module.MANIFEST_BY_KIND is MANIFEST_BY_KIND
    for kind, manifest in MANIFEST_BY_KIND.items():
        frame = json.loads(DshAdapter().legacy_stdin(event_for(kind)).data)
        assert frame["hook_event_name"] == manifest, kind
    for manifest, kinds in KIND_BY_MANIFEST.items():
        assert sorted(kind for kind, value in MANIFEST_BY_KIND.items() if value == manifest) == list(kinds)
    # AR-S4: the Claude Code adapter imports the same map instead of holding a
    # third copy. Its incoming-frame map is derived (generic kind first), so the
    # PreToolUse generic kind must stay tool.pre; spawn is an upgrade below it.
    assert claude_module.MANIFEST_BY_KIND is MANIFEST_BY_KIND
    assert claude_module._KIND_TO_EVENT is MANIFEST_BY_KIND
    assert claude_module._EVENT_KIND["PreToolUse"] == "tool.pre"
    assert set(claude_module._EVENT_KIND) == set(MANIFEST_BY_KIND.values())
    for manifest, kind in claude_module._EVENT_KIND.items():
        assert MANIFEST_BY_KIND[kind] == manifest
    claude = ClaudeCodeAdapter()
    for kind, manifest in MANIFEST_BY_KIND.items():
        frame = json.loads(claude.legacy_stdin(event_for(kind)).data)
        assert frame["hook_event_name"] == manifest, kind


def test_a_matcher_gap_row_is_not_reachable(tmp_path, monkeypatch, capsys) -> None:
    # A MATCHER-GAP row is a registration whose matcher names a token outside
    # the gate vocabulary, so the gate can never be dispatched on this platform.
    # It is accounted for but not reachable, and the doctor summary (JSON and
    # text) must say so. (Adapter deliverability is a separate, non-failing row
    # note: a canonical name the DSH adapter cannot emit still reads EMITTED.)
    from pact_harness import cli

    # F-30 + F2: isolate host state/home roots before running doctor.
    isolate_doctor_state(tmp_path, monkeypatch)

    inventory = fixture_inventory()
    # Membership is the gate language, not the adapter inventory: narrow the
    # gate vocabulary to manufacture the gap rows this test is about.
    narrowed = frozenset(name for name in gate_vocabulary() if name != "Bash")
    monkeypatch.setattr(coverage, "gate_vocabulary", lambda: narrowed)
    report = evaluate_coverage(plugin_root(), "dsh", inventory)
    gap_rows = [row for row in report.rows if row.verdict == MATCHER_GAP]
    emitted_rows = [row for row in report.rows if row.verdict == EMITTED]
    # Every matcher naming Bash becomes a gap, now four PreToolUse hooks
    # (the anchored launcher matcher names Bash too) + task_claim_gate +
    # track_files + merge_guard_post + 2 PostToolUseFailure hooks.
    assert len(gap_rows) == 9
    assert {row.event for row in gap_rows} == {
        "PreToolUse",
        "PostToolUse",
        "PostToolUseFailure",
    }
    assert all("not a gate vocabulary name: Bash" in row.detail for row in gap_rows)
    assert any(
        f"matcher_gap: {row.event}" in failure
        for row in gap_rows
        for failure in report.failures
    )
    summary = summarize(report)
    # 35 rows - 9 gap rows - 1 declared-unsupported row.
    assert summary["reachable"] == len(emitted_rows) == 25
    assert summary["reachable"] < report.registrations

    # The doctor surface derives its count from the same value.
    monkeypatch.setattr(
        coverage, "read_bridge_inventory", lambda *args, **kwargs: inventory
    )
    code = cli.main(["doctor", "--adapter", "dsh", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1  # the gaps are failures, and failures are errors
    assert payload["event_coverage"]["reachable"] == 25
    assert payload["event_coverage"]["registrations"] == 35
    assert any("matcher_gap" in error for error in payload["errors"])
    cli.main(["doctor", "--adapter", "dsh"])
    text = capsys.readouterr().out
    assert "event coverage: 25/35 registrations reachable, 1 declared unsupported" in text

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


class _CompactPreOnlyAdapter:
    """A stub adapter whose only event claim is the one under test."""

    capabilities = CapabilitySet(frozenset({Capability.EVENT_COMPACT_PRE}))


def conflicting_inventory() -> BridgeInventory:
    inventory = fixture_inventory()
    extra = UnsupportedDeclaration(
        manifest="PostCompact",
        capability="event.compact.post",
        reason="synthetic conflict: also emitted",
        warning="synthetic conflict warning",
    )
    return BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported + (extra,),
        canonical_tools=inventory.canonical_tools,
    )


def test_an_unsupported_manifest_never_reads_as_emitted() -> None:
    # AR-S5(b): a bridge that adds an emitter and forgets to delete the
    # unsupported declaration must fail, and the row must not read EMITTED.
    report = evaluate_coverage(plugin_root(), "dsh", conflicting_inventory())
    rows = [row for row in report.rows if row.event == "PostCompact"]
    assert rows
    assert {row.verdict for row in rows} == {DECLARE_UNSUPPORTED}
    assert any(
        "declaration_conflict: PostCompact is both emitted and declared unsupported"
        in failure
        for failure in report.failures
    )


def test_an_unsupported_manifest_is_not_a_capability_witness(monkeypatch) -> None:
    # AR-S5(a): the old witness accepted 'manifest in unsupported_manifests'.
    # A declaration says the bridge CANNOT emit the event -- the opposite of a
    # witness -- so the capability must fail even before an emitter exists.
    monkeypatch.setattr(
        coverage, "get_adapter", lambda adapter_id: _CompactPreOnlyAdapter()
    )
    report = evaluate_coverage(plugin_root(), "dsh", fixture_inventory())
    assert any(
        "capability_without_witness: event.compact.pre" in failure
        for failure in report.failures
    )


def test_a_node_timeout_is_a_coverage_error(monkeypatch) -> None:
    # RB-N3: a hung node must not traceback the doctor.
    events_js, tools_js = coverage.bridge_inventory_paths(harness_root())

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="node", timeout=60)

    monkeypatch.setattr(coverage.subprocess, "run", fake_run)
    with pytest.raises(coverage.CoverageError, match="timed out"):
        read_bridge_inventory(events_js, tools_js)


def test_a_non_executable_node_is_a_coverage_error(tmp_path: Path) -> None:
    # RB-N3: PermissionError is an OSError from the subprocess call, not a
    # platform verdict.
    events_js, tools_js = coverage.bridge_inventory_paths(harness_root())
    fake = tmp_path / "node"
    fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake.chmod(0o644)
    with pytest.raises(coverage.CoverageError, match="could not be executed"):
        read_bridge_inventory(events_js, tools_js, node=str(fake))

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
    assert report.registrations == 35
    assert report.failures == (), report.failures
    summary = summarize(report)
    assert summary["reachable"] == 34


def test_the_canonical_vocabulary_covers_every_bridge_tool_name() -> None:
    # G-26: the Python vocabulary is the gate vocabulary. Everything the bridge
    # can emit must exist here, or a mutating tool arrives unclassified -- which
    # looks exactly like a pass. RunCode is the P2 addition.
    from pact_harness.runtime.vocabulary import CANONICAL_TOOLS, MUTATING_TOOLS

    assert "RunCode" in CANONICAL_TOOLS
    assert MUTATING_TOOLS <= CANONICAL_TOOLS
    events_js, tools_js = coverage.bridge_inventory_paths(harness_root())
    inventory = read_bridge_inventory(events_js, tools_js)
    missing = sorted(set(inventory.canonical_tools) - CANONICAL_TOOLS)
    assert missing == [], missing


#: Every declared entry enters from the one anchored v4.9.4 matcher (contract 3.2).
DECLARED_SOURCE = "matcher:PreToolUse:acceptance_stall_launcher"

DECLARED_EXPECTED = frozenset(
    {
        "Task",
        "MultiEdit",
        "REPL",
        "Poll",
        "KillShell",
        "CronCreate",
        "CronDelete",
        "EnterWorktree",
        "ExitWorktree",
        "Workflow",
        "RemoteTrigger",
        "PushNotification",
    }
)

DECLARED_MUTATING_EXPECTED = frozenset(
    {
        "Task",
        "MultiEdit",
        "KillShell",
        "CronCreate",
        "CronDelete",
        "EnterWorktree",
        "ExitWorktree",
        "Workflow",
        "RemoteTrigger",
        "PushNotification",
    }
)


def anchored_tree(tmp_path: Path) -> Path:
    target = tmp_path / "hooks" / "hooks.json"
    target.parent.mkdir(parents=True)
    target.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": ANCHORED_V494,
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "${CLAUDE_PLUGIN_ROOT}/hooks/acceptance_stall_launcher.py",
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    return tmp_path


def test_the_declared_vocabulary_is_exactly_the_frozen_structure() -> None:
    # W-C: the declared names are a structure with a reason and an owner, not a
    # bare widening of CANONICAL_TOOLS.
    from pact_harness.runtime.vocabulary import (
        DECLARED_UPSTREAM_ONLY,
        MUTATING_TOOLS,
        declared_mutating_names,
        declared_names,
        gate_vocabulary,
    )

    assert declared_names() == tuple(sorted(DECLARED_EXPECTED))
    assert set(DECLARED_UPSTREAM_ONLY) == DECLARED_EXPECTED
    assert declared_mutating_names() == DECLARED_MUTATING_EXPECTED
    for name, entry in DECLARED_UPSTREAM_ONLY.items():
        assert entry.reason.strip(), name
        assert entry.owner.strip(), name
        assert entry.source == DECLARED_SOURCE, name
        assert isinstance(entry.mutating, bool), name
        assert name in gate_vocabulary()
    assert not (DECLARED_EXPECTED & MUTATING_TOOLS)


def test_the_declared_gap_is_exactly_fourteen_names() -> None:
    # C4: Python - JS == the 12 declared names + the pre-existing
    # {NotebookEdit, ToolSearch} baseline. The JS export is adapter output.
    from pact_harness.runtime.vocabulary import gate_vocabulary

    events_js, tools_js = coverage.bridge_inventory_paths(harness_root())
    inventory = read_bridge_inventory(events_js, tools_js)
    js_values = set(inventory.canonical_tools)
    assert len(js_values) == 20
    assert gate_vocabulary() - js_values == DECLARED_EXPECTED | {
        "NotebookEdit",
        "ToolSearch",
    }
    assert not (DECLARED_EXPECTED & js_values)


def test_the_declared_gap_baseline_names_carry_their_provenance() -> None:
    from pact_harness.conformance.catalog import catalog_path, read_catalog
    from pact_harness.upstream.inspect import inspect_surface

    payload = read_catalog(catalog_path(harness_root()))
    unsupported = {
        item["canonical"] for item in payload.get("unsupportedCanonical", [])
    }
    assert "NotebookEdit" in unsupported
    surface = inspect_surface(plugin_root())
    assert "ToolSearch" in surface.tool_sets["_READ_ONLY_TOOLS"]

    catalog_names = {
        row["canonical"]
        for row in payload["tools"]
        if isinstance(row, dict) and row.get("canonical")
    } | unsupported
    assert not (DECLARED_EXPECTED & catalog_names)


def test_removing_a_declaration_is_visible_to_the_coverage_consumer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # COLD N2: the previous form recomputed the exact-delta arithmetic locally, so
    # it could not fail for a consumer reason. Delete one declared name from the
    # accepted set and drive the real coverage consumer instead: the anchored
    # registration is green under the real declaration and reports exactly that
    # name as a MATCHER_GAP once the declaration is gone.
    from types import MappingProxyType

    from pact_harness.runtime import vocabulary

    tree = anchored_tree(tmp_path)
    inventory = fixture_inventory()
    green = evaluate_coverage(tree, "dsh", inventory)
    assert not [row for row in green.rows if row.verdict == MATCHER_GAP], green.rows

    trimmed = dict(vocabulary.DECLARED_UPSTREAM_ONLY)
    trimmed.pop("Task")
    # Patch ONLY the declaration: coverage.gate_vocabulary() is the production
    # resolution path and must observe the trimmed set through the live
    # vocabulary module, not a test lambda that shadows it.
    monkeypatch.setattr(vocabulary, "DECLARED_UPSTREAM_ONLY", MappingProxyType(trimmed))

    red = evaluate_coverage(tree, "dsh", inventory)
    gaps = [row for row in red.rows if row.verdict == MATCHER_GAP]
    assert len(gaps) == 1, red.rows
    assert gaps[0].detail.startswith("not a gate vocabulary name: Task"), gaps[0].detail
    assert any("matcher_gap:" in failure for failure in red.failures)


def test_coverage_membership_drift_is_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # W-D: over the same anchored registrations, the gate vocabulary is green
    # and the JS inventory is red. Either consumer on the wrong set is visible.
    tree = anchored_tree(tmp_path)
    inventory = fixture_inventory()
    # The synthetic tree registers only PreToolUse, so the capability/emitter
    # checks are not this witness; the MATCHER-GAP verdict is.
    green = evaluate_coverage(tree, "dsh", inventory)
    assert not [row for row in green.rows if row.verdict == MATCHER_GAP], green.rows

    monkeypatch.setattr(
        coverage, "gate_vocabulary", lambda: frozenset(inventory.canonical_tools)
    )
    red = evaluate_coverage(tree, "dsh", inventory)
    gaps = [row for row in red.rows if row.verdict == MATCHER_GAP]
    assert len(gaps) == 1, red.rows
    assert "CronCreate" in gaps[0].detail
    assert "NotebookEdit" in gaps[0].detail
    assert any("matcher_gap:" in failure for failure in red.failures)


def test_an_unemittable_token_is_a_note_not_a_failure(tmp_path: Path) -> None:
    # Security fix 7f3b74e restored the adapter-emittability signal as a
    # non-failing row detail: a gate may name a tool the DSH adapter cannot emit,
    # and that is dead weight on this platform, not a coverage failure. The note
    # must ride an EMITTED row, and a matcher naming only unemittable tokens must
    # still produce no matcher-gap failure.
    note = "; dsh adapter cannot emit: "
    inventory = fixture_inventory()

    anchored = evaluate_coverage(anchored_tree(tmp_path), "dsh", inventory)
    rows = [row for row in anchored.rows if row.event == "PreToolUse"]
    assert len(rows) == 1, anchored.rows
    assert rows[0].verdict == EMITTED, rows[0]
    assert note in rows[0].detail, rows[0].detail
    unemittable = set(rows[0].detail.split(note, 1)[1].split(", "))
    assert unemittable
    assert not (unemittable & inventory.canonical_tools)
    assert not [failure for failure in anchored.failures if "matcher_gap" in failure]

    # Synthetic matcher naming only gate-vocabulary names the adapter cannot emit.
    tree = tmp_path / "unemittable"
    (tree / "hooks").mkdir(parents=True)
    (tree / "hooks" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "^(Task|Workflow)$",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "${CLAUDE_PLUGIN_ROOT}/hooks/launcher.py",
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    report = evaluate_coverage(tree, "dsh", inventory)
    unemittable_rows = [row for row in report.rows if row.event == "PreToolUse"]
    assert len(unemittable_rows) == 1, report.rows
    assert unemittable_rows[0].verdict == EMITTED, unemittable_rows[0]
    assert unemittable_rows[0].detail.endswith(note + "Task, Workflow"), (
        unemittable_rows[0].detail
    )
    # This one-event tree has its own never_emitted/dead_declaration failures; the
    # claim is that the unemittable tokens contribute no matcher failure.
    assert not any(
        "matcher_gap" in failure or "not a gate vocabulary name" in failure
        for failure in report.failures
    ), report.failures


def test_the_declared_mutating_flags_are_bound_to_the_absorbed_gate() -> None:
    # Contract 3.2: a declaration's mutating flag is the absorbed gate's own
    # counted-set membership, not a hand-maintained opinion.
    from pact_harness.runtime.vocabulary import DECLARED_UPSTREAM_ONLY
    from pact_harness.upstream.inspect import inspect_surface

    surface = inspect_surface(plugin_root())
    counted = set(surface.tool_sets["_COUNTED_TOOL_NAMES"])
    wrappers = set(surface.tool_sets["_WRAPPER_TOOLS"])
    assert counted and wrappers
    for name, entry in DECLARED_UPSTREAM_ONLY.items():
        assert entry.mutating == (name in counted), name
    assert wrappers == {"REPL", "Poll"}
    assert not (wrappers & counted)


def test_antigravity_event_coverage_is_honest_and_mutations_fail(tmp_path: Path) -> None:
    import sys

    from pact_harness.install.antigravity import _render_hooks_json
    from pact_harness.runtime.vocabulary import CANONICAL_TOOLS

    inventory = coverage.read_antigravity_inventory()
    assert len(inventory.emitted) == 7
    assert len(inventory.unsupported) == 7
    assert len(inventory.unsupported_tools) == 2
    assert {item.tool for item in inventory.unsupported_tools} == {
        "TaskCreate",
        "TaskUpdate",
    }

    # MIN-01: every canonical tool mapped by Antigravity must belong to CANONICAL_TOOLS.
    missing_vocab = sorted(set(inventory.canonical_tools) - CANONICAL_TOOLS)
    assert missing_vocab == [], missing_vocab

    # MIN-01 / F-16: every EMITTED_EVENTS host_hook must be registered in
    # _render_hooks_json(), and the only extra registered hook is PostInvocation
    # (a delivery/drain hook that intentionally emits no EventV1).
    registered_hooks = set(_render_hooks_json(sys.executable)["pact-harness"].keys())
    emitted_hooks = {item.host_hook for item in inventory.emitted}
    assert emitted_hooks <= registered_hooks
    assert registered_hooks - emitted_hooks == {"PostInvocation"}

    report = evaluate_coverage(plugin_root(), "antigravity", inventory)
    assert report.registrations == 35
    assert report.failures == (), report.failures
    summary = summarize(report)
    assert summary["reachable"] == 25
    assert summary["declared_unsupported"] == 10
    unsupported_rows = [row for row in report.rows if row.verdict == DECLARE_UNSUPPORTED]
    assert len(unsupported_rows) == 10

    # Anchored v4.9.4 launcher matcher mixes supported, declared-unsupported, and
    # upstream-only tools: stays EMITTED with both partial-support and unemittable detail.
    launcher_rows = [
        row for row in report.rows if row.hook == "acceptance_stall_launcher"
    ]
    assert len(launcher_rows) == 1
    assert launcher_rows[0].verdict == EMITTED
    assert "declared unsupported: TaskCreate, TaskUpdate" in launcher_rows[0].detail
    assert "; antigravity adapter cannot emit: " in launcher_rows[0].detail
    assert "CronCreate" in launcher_rows[0].detail

    # Mutation: dropping unsupported_tools removes the DECLARE-UNSUPPORTED accounting
    # for TaskCreate/TaskUpdate (10 -> 8) and leaves unemittable adapter notes instead.
    without_tools = BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
        unsupported_tools=(),
    )
    dropped = evaluate_coverage(plugin_root(), "antigravity", without_tools)
    assert summarize(dropped)["declared_unsupported"] == 8
    by_hook = {row.hook: row for row in dropped.rows}
    assert by_hook["handoff_ordering_gate"].verdict == EMITTED
    assert (
        "; antigravity adapter cannot emit: TaskUpdate"
        in by_hook["handoff_ordering_gate"].detail
    )
    assert by_hook["task_lifecycle_gate"].verdict == EMITTED
    assert (
        "; antigravity adapter cannot emit: TaskCreate, TaskUpdate"
        in by_hook["task_lifecycle_gate"].detail
    )

    # Mutation: a matcher naming a token outside gate_vocabulary() fails with MATCHER-GAP.
    gap_plugin = tmp_path / "gap-plugin"
    (gap_plugin / "hooks").mkdir(parents=True)
    (gap_plugin / "hooks" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "NotAVocabTool",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/fake_gate.py",
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    gap_report = evaluate_coverage(gap_plugin, "antigravity", inventory)
    assert any(
        "matcher_gap: PreToolUse (fake_gate): not a gate vocabulary name: NotAVocabTool"
        in f
        for f in gap_report.failures
    )

    # Mutation: declaring a mapped tool as unsupported fails with declaration_conflict.
    conflicting = BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
        unsupported_tools=inventory.unsupported_tools
        + (
            coverage.UnsupportedToolDeclaration(
                tool="Bash",
                capability=Capability.NATIVE_TASK_BOARD.value,
                reason="conflict test",
                warning="conflict warning",
            ),
        ),
    )
    conflict_report = evaluate_coverage(plugin_root(), "antigravity", conflicting)
    assert any("declaration_conflict: tool Bash" in f for f in conflict_report.failures)

    # MIN-01: dead unsupported_tools declaration (not in any vendored matcher) fails.
    dead_tool = BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
        unsupported_tools=inventory.unsupported_tools
        + (
            coverage.UnsupportedToolDeclaration(
                tool="GhostTool",
                capability=Capability.NATIVE_TASK_BOARD.value,
                reason="dead declaration",
                warning="dead warning",
            ),
        ),
    )
    dead_report = evaluate_coverage(plugin_root(), "antigravity", dead_tool)
    assert any("unsupported_tool_unknown: GhostTool" in f for f in dead_report.failures)

    # MIN-01: unsupported tool naming a claimed capability fails.
    claimed_cap = BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
        unsupported_tools=(
            coverage.UnsupportedToolDeclaration(
                tool="TaskCreate",
                capability=Capability.NATIVE_SKILLS.value,
                reason="wrong cap",
                warning="wrong warning",
            ),
            inventory.unsupported_tools[1],
        ),
    )
    claimed_report = evaluate_coverage(plugin_root(), "antigravity", claimed_cap)
    assert any(
        "unsupported_capability_claimed: native.skills" in f for f in claimed_report.failures
    )

    # MIN-01: unsupported tool naming an unknown capability or empty reason/warning fails.
    malformed_tool = BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
        unsupported_tools=(
            coverage.UnsupportedToolDeclaration(
                tool="TaskCreate",
                capability="not.a.capability",
                reason="   ",
                warning="",
            ),
            inventory.unsupported_tools[1],
        ),
    )
    malformed_report = evaluate_coverage(plugin_root(), "antigravity", malformed_tool)
    assert any(
        "unsupported_capability_unknown: not.a.capability" in f
        for f in malformed_report.failures
    )
    assert any("unsupported_reason_empty: TaskCreate" in f for f in malformed_report.failures)
    assert any("unsupported_warning_empty: TaskCreate" in f for f in malformed_report.failures)

    # MIN-01: mixed compound matcher (Bash|TaskUpdate) stays EMITTED with partial detail.
    mixed_plugin = tmp_path / "mixed-plugin"
    (mixed_plugin / "hooks").mkdir(parents=True)
    (mixed_plugin / "hooks" / "hooks.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash|TaskUpdate",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/mixed_gate.py",
                                }
                            ],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    mixed_inventory = BridgeInventory(
        emitted=inventory.emitted,
        unsupported=inventory.unsupported,
        canonical_tools=inventory.canonical_tools,
        unsupported_tools=(inventory.unsupported_tools[1],),  # TaskUpdate only
    )
    mixed_report = evaluate_coverage(mixed_plugin, "antigravity", mixed_inventory)
    assert len(mixed_report.rows) == 1
    assert mixed_report.rows[0].verdict == EMITTED
    assert "supported: Bash" in mixed_report.rows[0].detail
    assert "declared unsupported: TaskUpdate" in mixed_report.rows[0].detail
