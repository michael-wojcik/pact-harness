"""Shared fixtures for the adapter ABI contract suite (G-18).

The native frames use the fake host's vocabulary (event names like tool.before
and tool names like edit_file); the neutral events are pact.event.v1 values
used by the frame/environment equivalence witness, so every adapter synthesises
from the same contract object.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pact_harness.contract import (
    ActorRef,
    EventV1,
    SessionRef,
    TaskRef,
    TeamRef,
    ToolRef,
)

PROJECT = "/tmp/pact-abi-project"


def build_frame(event: str, **extra: Any) -> dict[str, Any]:
    """One fake-host native frame (the host's own vocabulary)."""
    frame: dict[str, Any] = {
        "event": event,
        "event_id": "evt-1",
        "session_id": "sess-1",
        "cwd": PROJECT,
        "role": "lead",
        "agent_name": "lead",
        "team": "session-9e8b24c7",
        "at": "2026-12-03T00:00:00Z",
    }
    frame.update(extra)
    return frame


#: The kind matrix: contract kind -> a native frame that normalises to it.
KIND_FRAMES: dict[str, dict[str, Any]] = {
    "tool.pre": build_frame(
        "tool.before",
        tool={
            "name": "edit_file",
            "arguments": {
                "file_path": PROJECT + "/a.py",
                "old_string": "a",
                "new_string": "b",
            },
            "call_id": "call-1",
        },
    ),
    "tool.post": build_frame(
        "tool.after",
        tool={
            "name": "edit_file",
            "arguments": {"file_path": PROJECT + "/a.py"},
            "result": {"ok": True},
            "call_id": "call-2",
        },
    ),
    "tool.fail": build_frame(
        "tool.error",
        tool={
            "name": "shell",
            "arguments": {"command": "ls"},
            "error": {"message": "nope"},
            "call_id": "call-3",
        },
    ),
    "prompt.submit": build_frame(
        "prompt.given", payload={"prompt": "fix the bug", "source": "user"}
    ),
    "session.start": build_frame("session.begin", payload={"source": "startup"}),
    "turn.stop": build_frame(
        "turn.finished",
        payload={"stop_hook_active": True, "last_assistant_message": "done"},
    ),
    "task.completed": build_frame(
        "task.finished",
        task={
            "id": "task-1",
            "subject": "Fix",
            "status": "completed",
            "owner": "lead",
            "team_name": "session-9e8b24c7",
            "teammate_name": "bob",
        },
    ),
    "agent.spawn.pre": build_frame(
        "delegate.request",
        delegation={
            "subagent_type": "pact-coder",
            "name": "coder",
            "prompt": "do it",
            "description": "d",
            "run_in_background": True,
        },
    ),
    "compact.post": build_frame(
        "context.compacted", payload={"compact_summary": "summary"}
    ),
}


def neutral_event(kind: str) -> EventV1:
    """A neutral pact.event.v1 for one kind (built without any adapter)."""
    session = SessionRef(
        id="sess-1",
        cwd=PROJECT,
        project_dir=PROJECT + "-sub",
        transcript_path="/tmp/pact-abi-transcript.jsonl",
    )
    actor = ActorRef(
        role="lead", name="lead", id="lead-1", type="pact-orchestrator"
    )
    team = TeamRef(name="session-9e8b24c7")
    tool = None
    task = None
    payload: dict[str, Any] = {}
    if kind in {"tool.pre", "tool.post", "tool.fail"}:
        tool = ToolRef(
            canonical="Edit" if kind != "tool.fail" else "Bash",
            native="edit_file" if kind != "tool.fail" else "shell",
            input={"file_path": PROJECT + "/a.py"},
            result={"ok": True} if kind == "tool.post" else None,
            error={"message": "nope"} if kind == "tool.fail" else None,
            call_id="call-1",
        )
    if kind == "prompt.submit":
        payload = {"prompt": "fix the bug", "source": "user"}
    if kind == "session.start":
        payload = {"source": "startup"}
    if kind == "turn.stop":
        payload = {"stop_hook_active": True, "last_assistant_message": "done"}
    if kind == "task.completed":
        task = TaskRef(
            id="task-1",
            subject="Fix",
            team_name="session-9e8b24c7",
            teammate_name="bob",
            status="completed",
            owner="lead",
        )
    if kind == "agent.spawn.pre":
        payload = {
            "subagent_type": "pact-coder",
            "name": "coder",
            "prompt": "do it",
            "description": "d",
            "run_in_background": True,
        }
    if kind == "compact.post":
        payload = {"compact_summary": "summary"}
    return EventV1(
        id="evt-1",
        kind=kind,
        at="2026-12-03T00:00:00Z",
        adapter="spec-host",
        session=session,
        actor=actor,
        team=team,
        tool=tool,
        task=task,
        payload=payload,
    )


NEUTRAL_EVENTS: list[tuple[str, EventV1]] = [
    (kind, neutral_event(kind)) for kind in sorted(KIND_FRAMES)
]


KIMI_NATIVE_HOOKS: dict[str, str] = {
    "session.start": "SessionStart",
    "session.end": "SessionEnd",
    "prompt.submit": "UserPromptSubmit",
    "tool.pre": "PreToolUse",
    "tool.post": "PostToolUse",
    "tool.fail": "PostToolUseFailure",
    "agent.spawn.pre": "PreToolUse",
    "agent.start": "SubagentStart",
    "agent.stop": "SubagentStop",
    "task.completed": "TurnStarted",
    "compact.pre": "PreCompact",
    "compact.post": "PostCompact",
    "turn.stop": "Stop",
}


def kimi_event(kind: str) -> EventV1:
    """A host-normalized Kimi event plus its opaque native hook payload."""
    event = neutral_event(kind)
    tool = event.tool
    if tool is not None:
        native = "Bash" if kind == "tool.fail" else "Edit"
        tool = replace(tool, canonical=native, native=native)
    payload = event.payload
    if kind == "agent.spawn.pre":
        payload = {**payload, "tool_call_id": "raw:spawn/1"}
    return replace(
        event,
        adapter="kimi-code",
        tool=tool,
        payload=payload,
        raw={
            "hook_event_name": KIMI_NATIVE_HOOKS[kind],
            "session_id": "raw:kimi/session",
            "client_type": "cli",
            "future_native_field": {"preserved": True},
        },
    )


def kimi_agent_resume_event(resume: str | None) -> EventV1:
    """The successful native Agent resume call, with no subagent_type."""
    payload: dict[str, Any] = {
        "description": "Second child",
        "prompt": "M4-RESUME-SECOND",
    }
    if resume is not None:
        payload["resume"] = resume
    payload.update(
        tool_call_id="call_agent_resume",
        normalized_call_id="toolu_agent_resume",
    )
    return replace(kimi_event("agent.spawn.pre"), payload=payload)


KIMI_EVENTS: list[tuple[str, EventV1]] = [
    (kind, kimi_event(kind)) for kind in sorted(KIMI_NATIVE_HOOKS)
]
