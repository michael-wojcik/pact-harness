"""A10: DSH legacy hook frame carries string error and typed is_interrupt."""

from __future__ import annotations

import json

import pytest

from pact_harness.adapters.dsh import DshAdapter
from pact_harness.contract import ActorRef, EventV1, SessionRef, ToolRef


def failure_event(error):
    return EventV1(
        id="evt-a10",
        kind="tool.fail",
        at="2026-12-17T00:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess", cwd="/tmp/project"),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(
            canonical="Bash",
            native="bash",
            input={"command": "git merge feature && echo notify-fails"},
            call_id="call-a10",
            error=error,
        ),
    )


def frame_of(event: EventV1) -> dict:
    return json.loads(DshAdapter().legacy_stdin(event).data)


def test_failure_frame_error_is_string() -> None:
    event = failure_event({"message": "command exited 1", "is_interrupt": False})
    frame = frame_of(event)
    assert frame["hook_event_name"] == "PostToolUseFailure"
    assert frame["error"] == "command exited 1"
    assert type(frame["error"]) is str
    assert frame["is_interrupt"] is False
    # Canonical event keeps the original mapping, including extra metadata.
    assert event.tool is not None
    assert event.tool.error == {"message": "command exited 1", "is_interrupt": False}


def test_typed_noninterrupt_false() -> None:
    event = failure_event(
        {"message": "merge completed; notify failed", "is_interrupt": False, "code": "NOTIFY_FAILED"}
    )
    frame = frame_of(event)
    assert frame["error"] == "merge completed; notify failed"
    assert frame["is_interrupt"] is False
    assert "code" not in frame
    # The stored event still tolerates and preserves extra metadata.
    assert event.tool.error["code"] == "NOTIFY_FAILED"


def test_known_abort_true() -> None:
    event = failure_event({"message": "operation aborted", "is_interrupt": True})
    frame = frame_of(event)
    assert frame["error"] == "operation aborted"
    assert frame["is_interrupt"] is True


@pytest.mark.parametrize("flag", [None, "yes", "true", 1, 0, [], {}, 1.0])
def test_unknown_flag_fail_closed_true(flag) -> None:
    frame = frame_of(failure_event({"message": "possibly interrupted", "is_interrupt": flag}))
    assert frame["error"] == "possibly interrupted"
    assert frame["is_interrupt"] is True


def test_missing_flag_fails_closed_true() -> None:
    frame = frame_of(failure_event({"message": "old producer without flag"}))
    assert frame["error"] == "old producer without flag"
    assert frame["is_interrupt"] is True


@pytest.mark.parametrize(
    "error",
    [
        {},
        {"stdout": "out", "stderr": "err", "exitCode": 1},
        {"message": None},
        {"message": 123},
        {"message": ["not", "a", "string"]},
        {"message": {"nested": "object"}},
        {"is_interrupt": False},
    ],
)
def test_dict_without_message_omitted(error) -> None:
    event = failure_event(error)
    frame = frame_of(event)
    assert "error" not in frame
    assert "is_interrupt" not in frame
    assert not ({"error", "is_interrupt"} & set(frame))
    # The original mapping is preserved untouched on the canonical event.
    assert event.tool.error == error


def test_ordinary_tool_frame_has_no_failure_keys() -> None:
    event = EventV1(
        id="evt-a10-ok",
        kind="tool.post",
        at="2026-12-17T00:00:00Z",
        adapter="dsh",
        session=SessionRef(id="sess", cwd="/tmp/project"),
        actor=ActorRef(role="lead", name="lead", type="pact-orchestrator"),
        tool=ToolRef(
            canonical="Bash",
            native="bash",
            input={"command": "printf ok"},
            result={"stdout": "ok", "stderr": "", "interrupted": False},
            call_id="call-ok",
        ),
    )
    frame = frame_of(event)
    assert frame["hook_event_name"] == "PostToolUse"
    assert frame["tool_response"] == {"stdout": "ok", "stderr": "", "interrupted": False}
    assert "error" not in frame
    assert "is_interrupt" not in frame


def test_event_roundtrip_keeps_error_mapping() -> None:
    original = failure_event({"message": "boom", "is_interrupt": None, "extra": {"k": 1}})
    restored = EventV1.from_dict(original.to_dict())
    assert restored == original
    assert restored.tool.error == {"message": "boom", "is_interrupt": None, "extra": {"k": 1}}
    assert frame_of(restored)["is_interrupt"] is True
