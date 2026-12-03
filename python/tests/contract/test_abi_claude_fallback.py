"""Declared exception: the Claude synthetic fallback is NOT the section 4 frame.

P5's abi.md declares the fallback outside the adapter contract (section 3.2's
declared exception). This witness pins its CURRENT behavior so the deviation is
honest and tested; it deliberately makes no section-4-equality claim and asserts
the fallback differs from the conforming frame on showing fixtures.
"""

from __future__ import annotations

import json
from dataclasses import replace

from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.contract import ActorRef, EventV1, SessionRef, TaskRef, TeamRef, ToolRef
from spec_only_host import SpecOnlyAdapter


def synthetic_tool_event() -> EventV1:
    return EventV1(
        id="evt-fallback-1",
        kind="tool.pre",
        at="2026-12-03T00:00:00Z",
        adapter="claude-code",
        session=SessionRef(id="sess-1", cwd="/tmp/project", project_dir="/tmp/project-dir"),
        actor=ActorRef(role="lead", name="lead", id="lead-1", type="pact-orchestrator"),
        team=TeamRef(name="team-a"),
        tool=ToolRef(
            canonical="Edit",
            native="edit_file",
            input={"file_path": "/tmp/project/a.py"},
            call_id="call-1",
        ),
        payload={"prompt": "fix it", "custom_payload": {"kept": True}},
    )


def synthetic_task_event() -> EventV1:
    return EventV1(
        id="evt-fallback-2",
        kind="task.completed",
        at="2026-12-03T00:00:00Z",
        adapter="claude-code",
        session=SessionRef(id="sess-2", cwd="/tmp/project"),
        actor=ActorRef(role="lead", name="lead", id="lead-1", type="pact-orchestrator"),
        team=TeamRef(name="team-a"),
        task=TaskRef(
            id="task-1",
            subject="Fix",
            team_name=None,
            teammate_name="bob",
            status="completed",
            owner="lead",
        ),
    )


def fallback_frame(event: EventV1) -> tuple[dict, bytes]:
    legacy = ClaudeCodeAdapter().legacy_stdin(event)
    assert legacy.source == "synthesized"
    return json.loads(legacy.data.decode("utf-8")), legacy.data


def test_the_tool_fallback_pins_its_legacy_shape() -> None:
    event = synthetic_tool_event()
    frame, data = fallback_frame(event)
    # Pinned current behavior -- the declared deviation from section 4:
    assert frame["tool_name"] == "edit_file"  # native, not the canonical name
    assert "project_dir" not in frame  # section 4 identity includes it
    assert frame["custom_payload"] == {"kept": True}  # the whole payload is copied
    assert frame["prompt"] == "fix it"
    assert frame["agent_type"] == "pact-orchestrator"  # actor.type, not mapped
    conforming = json.loads(SpecOnlyAdapter().legacy_stdin(event).data)
    assert conforming["tool_name"] == "Edit"
    assert conforming["project_dir"] == "/tmp/project-dir"
    assert data != SpecOnlyAdapter().legacy_stdin(event).data  # never section-4 equal


def test_the_task_fallback_drops_the_team_and_omits_task_status_and_owner() -> None:
    event = synthetic_task_event()
    frame, data = fallback_frame(event)
    assert frame["task_id"] == "task-1"
    assert "team_name" not in frame  # task.team_name None overwrote team-a
    assert "task_status" not in frame
    assert "task_owner" not in frame
    conforming = json.loads(SpecOnlyAdapter().legacy_stdin(event).data)
    assert conforming["team_name"] == "team-a"
    assert conforming["task_status"] == "completed"
    assert conforming["task_owner"] == "lead"
    assert data != SpecOnlyAdapter().legacy_stdin(event).data  # never section-4 equal


def test_the_raw_passthrough_is_the_other_legacy_path() -> None:
    raw = {
        "hook_event_name": "PreToolUse",
        "session_id": "raw-1",
        "cwd": "/tmp/raw",
        "tool_name": "Edit",
    }
    event = replace(synthetic_tool_event(), raw=raw)
    legacy = ClaudeCodeAdapter().legacy_stdin(event)
    assert legacy.source == "raw-frame"
    assert json.loads(legacy.data) == raw
