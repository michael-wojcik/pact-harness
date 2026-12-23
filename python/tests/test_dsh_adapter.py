"""The DSH adapter, Python side: the frame it synthesises for the hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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


# ---------------------------------------------------------------------------
# T1 oracle: the pin-marker hook receives the same command through real DSH
# normalisation as it receives from a raw upstream-shaped Skill frame.
# ---------------------------------------------------------------------------

_ORACLE_PLUGIN = (
    Path(__file__).resolve().parents[2] / "vendor" / "pact-plugin" / "pact-plugin"
)
_ORACLE_WRITER = _ORACLE_PLUGIN / "hooks" / "pin_marker_writer.py"
_ORACLE_EVENTS = (
    Path(__file__).resolve().parents[2] / "adapters" / "dsh" / "lib" / "events.js"
)
_ORACLE_PINNED_PROSE = (
    b"<!-- PACT_MEMORY_PINNED_START -->\n"
    b"## Pinned Context\n\n"
    b"### A pin\n"
    b"Pinned prose that must survive.\n\n"
    b"<!-- PACT_MEMORY_PINNED_END -->\n"
    b"## Working Memory"
)


def _oracle_node() -> str:
    executable = shutil.which("node")
    if executable is None:
        raise AssertionError(
            "node is required: the oracle must exercise the real DSH skill-argument normaliser"
        )
    return executable


def _oracle_fixture(scratch: Path, project: Path) -> Path:
    """Build a real managed document through the pinned manager, with pins."""
    (project / ".claude").mkdir(parents=True)
    document = project / ".claude" / "CLAUDE.md"
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(scratch / "fixture-home"),
            "PACT_HOME": str(scratch / "fixture-pact-home"),
            "CLAUDE_CONFIG_DIR": str(scratch / "fixture-claude"),
            "CLAUDE_PROJECT_DIR": str(project),
        }
    )
    code = (
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from shared.claude_md_manager import ManagedDocument, ensure_project_memory_md\n"
        "ensure_project_memory_md(ManagedDocument(Path(sys.argv[2]), Path(sys.argv[3]), False))\n"
    )
    made = subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            str(_ORACLE_PLUGIN / "hooks"),
            str(document),
            str(project),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert made.returncode == 0, made.stderr
    text = document.read_text(encoding="utf-8")
    old = "## Pinned Context\n\n## Working Memory"
    assert text.count(old) == 1
    document.write_text(
        text.replace(
            old,
            "## Pinned Context\n\n### A pin\n"
            "Pinned prose that must survive.\n\n## Working Memory",
        ),
        encoding="utf-8",
    )
    before = document.read_bytes()
    assert b"PACT_MEMORY_PINNED_START" not in before
    assert b"PACT_MEMORY_PINNED_END" not in before
    return document


def _oracle_seed_session(state: Path, project: Path, session_id: str) -> None:
    """Give the pinned journal writer the context an initialized session has."""
    directory = state / "pact-sessions" / project.resolve().name / session_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pact-session-context.json").write_text(
        json.dumps(
            {
                "session_id": session_id,
                "project_dir": str(project),
                "team_name": "t99team",
                "started_at": "2026-12-17T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )


def _oracle_journal(
    state: Path, project: Path, session_id: str
) -> tuple[bytes, dict]:
    path = (
        state
        / "pact-sessions"
        / project.resolve().name
        / session_id
        / "session-journal.jsonl"
    )
    data = path.read_bytes()
    lines = data.decode("utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    return data, record


def _oracle_run_raw(
    scratch: Path, name: str, skill: str
) -> tuple[bytes, bytes, bytes, Path, Path]:
    project = scratch / f"raw-{name}"
    document = _oracle_fixture(scratch, project)
    state = scratch / f"raw-{name}-state"
    session_id = "t99-session"
    _oracle_seed_session(state, project, session_id)
    frame = {
        "hook_event_name": "PostToolUse",
        "session_id": session_id,
        "cwd": str(project),
        "project_dir": str(project),
        "tool_name": "Skill",
        "tool_input": {"skill": skill},
    }
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(scratch / "hook-home"),
        "PACT_HOME": str(scratch / "hook-pact-home"),
        "CLAUDE_CONFIG_DIR": str(state),
        "CLAUDE_PROJECT_DIR": str(project),
        "CLAUDE_CODE_SESSION_ID": session_id,
        "PYTHONPATH": str(_ORACLE_PLUGIN / "hooks"),
    }
    ran = subprocess.run(
        [sys.executable, str(_ORACLE_WRITER)],
        input=json.dumps(frame).encode("utf-8"),
        env=env,
        cwd=str(project),
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    return document.read_bytes(), ran.stdout, ran.stderr, state, project


def _oracle_native_event(
    scratch: Path, project: Path, native_name: str
) -> dict:
    executable = {
        "name": "skill",
        "callId": "call-pin-1",
        "arguments": {
            "name": native_name,
            "args": "ship it",
            "prompt": "/PACT:pin-memory keep this prompt untouched",
            "extra": {"keep": True, "note": "preserve me"},
        },
        "agent": {
            "session": {"id": "session-t99", "header": {"cwd": str(project)}},
            "name": "lead",
        },
    }
    node_code = (
        "import {toolEvent} from "
        + json.dumps(_ORACLE_EVENTS.as_uri())
        + "; const exe="
        + json.dumps(executable)
        + "; process.stdout.write(JSON.stringify(toolEvent('tool.post',exe,{})));"
    )
    ran = subprocess.run(
        [_oracle_node(), "--input-type=module", "-e", node_code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    return json.loads(ran.stdout)


def _oracle_run_dsh(
    worker,
    scratch: Path,
    name: str,
    native_name: str,
    existing_document: Path | None = None,
) -> tuple[bytes, bytes, object, Path, Path, dict]:
    project = scratch / f"dsh-{name}"
    document = (
        _oracle_fixture(scratch, project)
        if existing_document is None
        else existing_document
    )
    state = scratch / f"dsh-{name}-state"
    # JS events strip the host's "session-" prefix: session-t99 becomes t99.
    session_id = "t99"
    _oracle_seed_session(state, project, session_id)
    native = _oracle_native_event(scratch, project, native_name)
    assert native["tool"]["canonical"] == "Skill"
    assert native["tool"]["native"] == "skill"
    normalized_input = native["tool"]["input"]
    assert normalized_input["name"] == native_name
    assert normalized_input["args"] == "ship it"
    assert normalized_input["prompt"] == "/PACT:pin-memory keep this prompt untouched"
    assert normalized_input["extra"] == {"keep": True, "note": "preserve me"}
    if native_name == "pact-pin-memory":
        assert normalized_input["skill"] == "PACT:pin-memory"
    elif native_name == "pact-prune-memory":
        assert normalized_input["skill"] == "PACT:prune-memory"
    else:
        assert "skill" not in normalized_input

    real = adapter()
    event_v1 = real.normalize(native)
    frame = real.legacy_stdin(event_v1)
    wire = json.loads(frame.data)
    assert wire["tool_name"] == "Skill"
    assert wire["session_id"] == session_id
    if "skill" in normalized_input:
        assert wire["tool_input"]["skill"] == normalized_input["skill"]
    else:
        assert "skill" not in wire["tool_input"]
    assert wire["tool_input"]["name"] == native_name
    assert wire["tool_input"]["args"] == "ship it"
    assert wire["tool_input"]["prompt"] == "/PACT:pin-memory keep this prompt untouched"
    assert wire["tool_input"]["extra"] == {"keep": True, "note": "preserve me"}

    from pact_harness.runtime.env import build_hook_env

    hook_env = build_hook_env(
        state_root=state,
        plugin_root=_ORACLE_PLUGIN,
        session_id=event_v1.session.id,
        project_dir=str(project),
        base_env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(scratch / "hook-home"),
            "PACT_HOME": str(scratch / "hook-pact-home"),
        },
    )
    result = worker.transport.run(
        _ORACLE_WRITER,
        frame.data,
        env=hook_env.values,
        python=sys.executable,
        timeout_s=30,
        cwd=str(project),
    )
    assert result.exit == 0, (result.stderr, result.launch_error)
    assert result.stderr == b""
    return document.read_bytes(), result.stdout, result, state, project, wire


def test_pin_marker_writer_alias_matches_raw_oracle() -> None:
    """T1: the real DSH normaliser, adapter, warm worker and pinned writer
    produce the same authorized pin/prune write as a raw upstream Skill frame.

    A native unmapped skill reaches the same writer without gaining authority:
    the frame preserves its arguments and the document/state stay untouched.
    """
    from pact_harness.runtime.warm import spawn_worker

    scratch = Path(tempfile.mkdtemp(prefix="p99-", dir="/tmp"))
    worker = None
    try:
        socket_path = scratch / "wsock" / "worker.sock"
        worker = spawn_worker(
            python=sys.executable,
            plugin_root=_ORACLE_PLUGIN,
            socket_path=socket_path,
            base_env=os.environ.copy(),
        )
        worker_results = []
        for name, command in (("pin", "pin-memory"), ("prune", "prune-memory")):
            skill = f"PACT:{command}"
            native_name = f"pact-{command}"
            raw_doc, raw_out, raw_err, raw_state, raw_project = _oracle_run_raw(
                scratch, name, skill
            )
            assert raw_err == b""
            dsh_doc, dsh_out, result, dsh_state, dsh_project, wire = _oracle_run_dsh(
                worker, scratch, name, native_name
            )
            # Both established the same command route through real paths.
            assert wire["tool_input"]["skill"] == skill
            assert raw_out == dsh_out
            output = json.loads(dsh_out)
            assert output == {
                "suppressOutput": True,
                "hookSpecificOutput": {"hookEventName": "PostToolUse"},
            }

            # The document bytes -- original pins plus both inserted marker
            # lines -- are identical, not merely equal after normalising.
            assert raw_doc == dsh_doc
            assert raw_doc.count(_ORACLE_PINNED_PROSE) == 1
            assert raw_doc.count(b"PACT_MEMORY_PINNED_START") == 1
            assert raw_doc.count(b"PACT_MEMORY_PINNED_END") == 1
            digest = hashlib.sha256(raw_doc).hexdigest()
            assert digest == hashlib.sha256(dsh_doc).hexdigest()
            assert len(raw_doc) == 800

            # Both writer journals recorded the same authorized event. The
            # timestamp is wall-clock metadata; every other field, and the
            # serialized length, must agree byte for byte.
            raw_bytes, raw_event = _oracle_journal(
                raw_state, raw_project, "t99-session"
            )
            dsh_bytes, dsh_event = _oracle_journal(dsh_state, dsh_project, "t99")
            assert len(raw_bytes) == len(dsh_bytes)
            assert re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", raw_event["ts"]
            )
            assert re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", dsh_event["ts"]
            )
            raw_state_fields = {
                key: value for key, value in raw_event.items() if key != "ts"
            }
            dsh_state_fields = {
                key: value for key, value in dsh_event.items() if key != "ts"
            }
            assert raw_state_fields == {
                "v": 1,
                "type": "pin_marker_write",
                "route": "skill",
                "command": skill,
                "outcome": "written",
            }
            assert dsh_state_fields == raw_state_fields

            def state_bytes(fields: dict) -> bytes:
                return json.dumps(
                    fields, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")

            assert state_bytes(raw_state_fields) == state_bytes(dsh_state_fields)
            worker_results.append((skill, digest, len(raw_doc)))

        assert [entry[0] for entry in worker_results] == [
            "PACT:pin-memory",
            "PACT:prune-memory",
        ]

        # Negative control: an ordinary PACT skill with no hook alias. Real
        # JS normalisation adds no "skill" key, the adapter preserves all
        # arguments, and the real writer neither writes nor journals.
        project = scratch / "dsh-unmapped"
        document = _oracle_fixture(scratch, project)
        before_hash = hashlib.sha256(document.read_bytes()).hexdigest()
        _, _, _, state, project, wire = _oracle_run_dsh(
            worker, scratch, "unmapped", "pact-memory", existing_document=document
        )
        assert "skill" not in wire["tool_input"]
        assert hashlib.sha256(document.read_bytes()).hexdigest() == before_hash
        assert b"PACT_MEMORY_PINNED_START" not in document.read_bytes()
        journal = (
            state
            / "pact-sessions"
            / project.resolve().name
            / "t99"
            / "session-journal.jsonl"
        )
        assert not journal.exists()
    finally:
        if worker is not None:
            worker.stop()
        shutil.rmtree(scratch, ignore_errors=True)
