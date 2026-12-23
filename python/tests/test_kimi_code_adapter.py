"""The independent Kimi Code EventV1 adapter."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.kimi_code import (
    NATIVE_TOOLS,
    SUPPORTED_KINDS,
    KimiCodeAdapter,
)
from pact_harness.capabilities import T3_REQUIREMENTS, Capability, Tier
from pact_harness.contract import (
    ActorRef,
    Directive,
    EventV1,
    SessionRef,
    TaskRef,
    TeamRef,
    ToolRef,
)
from pact_harness.errors import ContractError


def adapter() -> KimiCodeAdapter:
    return KimiCodeAdapter()


def event(kind: str = "tool.pre", **overrides) -> EventV1:
    tool = None
    task = None
    payload = {}
    if kind in {"tool.pre", "tool.post", "tool.fail"}:
        native = "Bash" if kind == "tool.fail" else "Edit"
        tool = ToolRef(
            canonical=native,
            native=native,
            input={"command": "true"} if native == "Bash" else {"file_path": "/tmp/project/a.py"},
            result={"output": "done"} if kind == "tool.post" else None,
            error={"code": "internal", "message": "Command failed with exit code: 7."}
            if kind == "tool.fail"
            else None,
            call_id="call-1",
        )
    if kind == "task.completed":
        task = TaskRef(id="task-1", subject="Finish", status="completed", owner="lead")
    if kind == "agent.spawn.pre":
        payload = {
            "subagent_type": "pact-coder",
            "name": "coder",
            "prompt": "implement",
            "description": "code",
            "run_in_background": False,
        }
    base = dict(
        id="evt-1",
        kind=kind,
        at="2026-12-11T12:00:00Z",
        adapter="kimi-code",
        session=SessionRef(
            id="sess-1",
            cwd="/tmp/project",
            project_dir="/tmp/project/sub",
            transcript_path="/tmp/transcript.jsonl",
        ),
        actor=ActorRef(role="lead", name="lead", id="lead-1", type="custom-lead"),
        team=TeamRef(name="pact-team"),
        tool=tool,
        task=task,
        payload=payload,
        raw={
            "hook_event_name": "native",
            "session_id": "raw:session/1",
            "future_native_field": {"preserved": True},
        },
    )
    base.update(overrides)
    return EventV1(**base)


def frame_of(value: EventV1) -> dict:
    return json.loads(adapter().legacy_stdin(value).data)


def test_declares_only_the_empirically_supported_t2_capabilities() -> None:
    declared = adapter().capabilities
    assert declared.tier is Tier.T2
    assert declared.missing(T3_REQUIREMENTS) == {Capability.NATIVE_TASK_BOARD}
    assert not declared.has(Capability.EVENT_AGENT_IDLE)
    assert not declared.has(Capability.CONTROL_TOOL_ASK)
    assert not declared.has(Capability.NATIVE_MESSAGING)
    assert not declared.has(Capability.NATIVE_COMMANDS)


def test_supported_kinds_are_every_contract_kind_except_agent_idle() -> None:
    assert SUPPORTED_KINDS == frozenset(
        {
            "session.start",
            "session.end",
            "prompt.submit",
            "tool.pre",
            "tool.post",
            "tool.fail",
            "agent.spawn.pre",
            "agent.start",
            "agent.stop",
            "task.completed",
            "compact.pre",
            "compact.post",
            "turn.stop",
        }
    )


@pytest.mark.parametrize("kind", sorted(SUPPORTED_KINDS))
def test_normalize_round_trips_every_supported_kind(kind: str) -> None:
    original = event(kind)
    normalized = adapter().normalize(original.to_dict())
    assert normalized == original
    assert normalized.raw["future_native_field"] == {"preserved": True}


def test_normalize_rejects_a_different_adapters_document() -> None:
    document = event().to_dict()
    document["adapter"] = "dsh"
    with pytest.raises(ValueError, match="expected adapter 'kimi-code'"):
        adapter().normalize(document)


def test_normalize_rejects_the_unsupported_idle_kind() -> None:
    with pytest.raises(ValueError, match="unsupported Kimi Code event kind"):
        adapter().normalize(event("agent.idle").to_dict())


def test_normalize_rejects_a_native_hook_frame() -> None:
    with pytest.raises(ContractError):
        adapter().normalize(
            {
                "hook_event_name": "PreToolUse",
                "session_id": "sess-1",
                "cwd": "/tmp/project",
                "tool_name": "Bash",
                "tool_input": {"command": "true"},
            }
        )


@pytest.mark.parametrize(
    ("native", "canonical"),
    [("FetchURL", "WebFetch"), ("TodoList", "TodoWrite"), ("select_tools", "ToolSearch")],
)
def test_native_tools_use_the_canonical_vocabulary(native: str, canonical: str) -> None:
    value = event(tool=ToolRef(canonical=canonical, native=native, input={}))
    assert adapter().normalize(value.to_dict()).tool.canonical == canonical
    assert NATIVE_TOOLS[native] == canonical


def test_unknown_tool_names_pass_through_without_disappearing() -> None:
    value = event(tool=ToolRef(canonical="AgentSwarm", native="AgentSwarm", input={}))
    assert adapter().normalize(value.to_dict()).tool.canonical == "AgentSwarm"


def test_incorrect_canonical_tool_mapping_is_rejected() -> None:
    value = event(tool=ToolRef(canonical="WebSearch", native="FetchURL", input={}))
    with pytest.raises(ValueError, match="must canonicalize to 'WebFetch'"):
        adapter().normalize(value.to_dict())


def test_missing_tool_result_stays_missing() -> None:
    value = event("tool.post", tool=ToolRef(canonical="Bash", native="Bash", input={}))
    frame = frame_of(value)
    assert "tool_response" not in frame
    assert "error" not in frame


def test_empty_tool_output_is_preserved_as_an_explicit_result() -> None:
    value = event(
        "tool.post",
        tool=ToolRef(canonical="Bash", native="Bash", input={}, result={"output": ""}),
    )
    assert frame_of(value)["tool_response"] == {"output": ""}


def test_failure_projects_string_error_and_fails_closed_without_fabricating_output() -> None:
    value = event("tool.fail")
    frame = frame_of(value)
    assert frame["hook_event_name"] == "PostToolUseFailure"
    assert frame["error"] == "Command failed with exit code: 7."
    assert type(frame["error"]) is str
    assert frame["is_interrupt"] is True
    assert "tool_response" not in frame
    assert "exit_code" not in frame
    assert "code" not in frame
    # Only the legacy projection narrows the error mapping.
    assert value.tool is not None
    assert value.tool.error == {
        "code": "internal",
        "message": "Command failed with exit code: 7.",
    }


def test_lead_uses_the_only_role_label_the_hooks_trust() -> None:
    assert frame_of(event())["agent_type"] == "pact-orchestrator"


@pytest.mark.parametrize(
    ("actor", "expected"),
    [
        (ActorRef(role="teammate", name="coder", type="pact-coder"), "pact-coder"),
        (ActorRef(role="teammate", name="coder"), "coder"),
        (ActorRef(role="teammate"), "pact-teammate"),
    ],
)
def test_teammate_identity_is_deterministic(actor: ActorRef, expected: str) -> None:
    assert frame_of(event(actor=actor))["agent_type"] == expected


def test_unknown_role_does_not_inherit_lead_or_teammate_privileges() -> None:
    frame = frame_of(event(actor=ActorRef(role="unknown", name="explore")))
    assert "agent_type" not in frame
    assert frame["agent_name"] == "explore"


def test_legacy_frame_uses_normalized_fields_and_does_not_leak_raw_fields() -> None:
    frame = frame_of(event())
    assert frame["session_id"] == "sess-1"
    assert frame["hook_event_name"] == "PreToolUse"
    assert frame["tool_name"] == "Edit"
    assert "future_native_field" not in frame


def test_spawn_frame_is_a_canonical_agent_call() -> None:
    frame = frame_of(event("agent.spawn.pre"))
    assert frame["hook_event_name"] == "PreToolUse"
    assert frame["tool_name"] == "Agent"
    assert frame["tool_input"] == {
        "subagent_type": "pact-coder",
        "name": "coder",
        "prompt": "implement",
        "description": "code",
        "run_in_background": False,
    }


@pytest.mark.parametrize("resume", [None, "agent-0"], ids=["absent", "present"])
def test_agent_resume_frame_preserves_native_resume_input(resume: str | None) -> None:
    payload = {
        "description": "Second child",
        "prompt": "M4-RESUME-SECOND",
        "tool_call_id": "call_agent_resume",
        "normalized_call_id": "toolu_agent_resume",
    }
    if resume is not None:
        payload["resume"] = resume

    frame = frame_of(event("agent.spawn.pre", payload=payload))

    expected_input = {"prompt": "M4-RESUME-SECOND", "description": "Second child"}
    if resume is not None:
        expected_input["resume"] = resume
    assert frame["tool_input"] == expected_input
    assert list(frame["tool_input"]) == list(expected_input)
    assert frame.get("resume") == resume
    assert "subagent_type" not in frame["tool_input"]
    assert frame["tool_use_id"] == "toolu_agent_resume"
    assert "tool_call_id" not in frame
    assert "call_agent_resume" not in json.dumps(frame)


@pytest.mark.parametrize("normalized_call_id", [None, "toolu_normalized"], ids=["absent", "present"])
def test_spawn_frame_uses_only_normalized_call_identity(normalized_call_id: str | None) -> None:
    payload = {
        **event("agent.spawn.pre").payload,
        "tool_call_id": "raw:spawn/1",
    }
    if normalized_call_id is not None:
        payload["normalized_call_id"] = normalized_call_id

    frame = frame_of(event("agent.spawn.pre", payload=payload))

    assert frame.get("tool_use_id") == normalized_call_id
    assert "tool_call_id" not in frame
    assert "normalized_call_id" not in frame
    assert "raw:spawn/1" not in json.dumps(frame)


def test_task_frame_preserves_task_identity() -> None:
    frame = frame_of(event("task.completed"))
    assert frame["hook_event_name"] == "TaskCompleted"
    assert frame["task_id"] == "task-1"
    assert frame["task_status"] == "completed"
    assert frame["task_owner"] == "lead"


def test_hook_env_uses_normalized_session_and_project(tmp_path: Path) -> None:
    context = AdapterContext(
        plugin_root=tmp_path / "plugin",
        state_root=tmp_path / "state",
        harness_pid=4242,
        base_env={
            "PATH": "/usr/bin",
            "KIMI_CODE_SESSION_ID": "stale-parent",
            "KIMI_CODE_WORKSPACE_ID": "stale-workspace",
            "CLAUDE_CODE_SESSION_ID": "stale-claude",
        },
    )
    env = adapter().hook_env(event(), context)
    assert env.values["CLAUDE_CONFIG_DIR"] == str(tmp_path / "state")
    assert env.values["CLAUDE_PROJECT_DIR"] == "/tmp/project/sub"
    assert env.values["CLAUDE_CODE_SESSION_ID"] == "sess-1"
    assert env.values["CLAUDE_PID"] == "4242"


def test_render_preserves_the_strict_directive_union() -> None:
    directives = [Directive.deny("no"), Directive.inject("context")]
    rendered = adapter().render(directives, event())
    assert rendered == directives
    assert rendered is not directives
