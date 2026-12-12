from __future__ import annotations

import datetime as dt
import hashlib
import re
import xml.etree.ElementTree as ET
from typing import Any, Mapping

from .identity import IdentityError, board_member_from_prompt
from .jsonutil import JsonError, dumps, string


EVENT_KINDS = {
    "SessionStart": "session.start",
    "SessionEnd": "session.end",
    "UserPromptSubmit": "prompt.submit",
    "PreToolUse": "tool.pre",
    "PostToolUse": "tool.post",
    "PostToolUseFailure": "tool.fail",
    "Stop": "turn.stop",
    "SubagentStart": "agent.start",
    "SubagentStop": "agent.stop",
    "PreCompact": "compact.pre",
    "PostCompact": "compact.post",
}
TOOL_KINDS = {"tool.pre", "tool.post", "tool.fail"}
CANONICAL_TOOLS = {
    "FetchURL": "WebFetch",
    "TodoList": "TodoWrite",
    "select_tools": "ToolSearch",
}
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class EventError(ValueError):
    pass


def normalize(
    native: Mapping[str, Any],
    *,
    actor: Mapping[str, Any] | None = None,
    now: str | None = None,
) -> dict[str, Any] | None:
    raw = dict(native)
    event_name = string(raw.get("hook_event_name"), "hook_event_name")
    if event_name == "TurnStarted":
        return _task_completed(raw, actor=actor, now=now)
    if event_name not in EVENT_KINDS:
        raise EventError(f"unsupported Kimi hook event: {event_name}")
    kind = EVENT_KINDS[event_name]
    session_id = string(raw.get("session_id"), "session_id")
    cwd = string(raw.get("cwd"), "cwd")
    if not cwd.startswith("/"):
        raise EventError("cwd must be absolute")
    session: dict[str, Any] = {
        "id": normalize_id(session_id, "session"),
        "cwd": cwd,
        "project_dir": cwd,
    }
    if "transcript_path" in raw:
        session["transcript_path"] = string(
            raw["transcript_path"], "transcript_path", allow_empty=True
        )
    event: dict[str, Any] = {
        "v": 1,
        "id": event_id(raw, kind),
        "kind": kind,
        "at": now or dt.datetime.now(dt.UTC).isoformat().replace("+00:00", "Z"),
        "adapter": "kimi-code",
        "session": session,
        "actor": dict(actor or {"role": "unknown"}),
        "raw": raw,
    }
    payload: dict[str, Any] = {}
    if event_name == "PreToolUse":
        _tool_or_spawn(event, raw)
    elif event_name in {"PostToolUse", "PostToolUseFailure"}:
        event["tool"] = _tool(raw, kind)
    elif event_name == "UserPromptSubmit":
        parts = raw.get("prompt")
        if not isinstance(parts, list):
            raise EventError("UserPromptSubmit.prompt must be an array")
        text_parts = []
        for index, part in enumerate(parts):
            if not isinstance(part, dict):
                raise EventError(f"prompt part {index} must be an object")
            if part.get("type") == "text":
                text_parts.append(string(part.get("text"), f"prompt[{index}].text", allow_empty=True))
        payload["prompt"] = "\n".join(text_parts)
        payload["prompt_parts"] = parts
        if "is_steer" in raw:
            payload["is_steer"] = raw["is_steer"]
    elif event_name == "SessionStart":
        if "source" in raw:
            payload["source"] = string(raw["source"], "source")
    elif event_name == "Stop":
        payload["stop_hook_active"] = raw.get("stop_hook_active", False)
        if not isinstance(payload["stop_hook_active"], bool):
            raise EventError("stop_hook_active must be a boolean")
        if "response_text" in raw and raw["response_text"] is not None:
            payload["last_assistant_message"] = string(
                raw["response_text"], "response_text", allow_empty=True
            )
        for key in ("turn_id", "step", "first_step_of_turn", "finish_reason", "usage"):
            if key in raw:
                payload[key] = raw[key]
    elif event_name in {"SubagentStart", "SubagentStop"}:
        agent_name = string(raw.get("agent_name"), "agent_name")
        payload["subagent_type"] = agent_name
        payload["name"] = agent_name
        if event_name == "SubagentStart":
            payload["prompt"] = string(raw.get("prompt"), "prompt", allow_empty=True)
        elif "response" in raw:
            payload["last_assistant_message"] = string(
                raw["response"], "response", allow_empty=True
            )
    elif event_name in {"PreCompact", "PostCompact"}:
        for key in ("trigger", "token_count", "estimated_token_count"):
            if key in raw:
                payload[key] = raw[key]
    if payload:
        event["payload"] = payload
    return event


def normalize_id(value: str, prefix: str) -> str:
    if _ID.fullmatch(value):
        return value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return f"{prefix}_{digest}"[:64]


def event_id(raw: Mapping[str, Any], kind: str) -> str:
    try:
        evidence = dumps({"kind": kind, "raw": raw}, maximum=1024 * 1024)
    except JsonError as exc:
        raise EventError(str(exc)) from exc
    return "evt_" + hashlib.sha256(evidence).hexdigest()[:56]


def _tool_or_spawn(event: dict[str, Any], raw: dict[str, Any]) -> None:
    tool = _tool(raw, "tool.pre")
    if tool["canonical"] != "Agent":
        event["tool"] = tool
        return
    prompt = tool["input"].get("prompt")
    if prompt is not None:
        prompt = string(prompt, "tool_input.prompt", allow_empty=True)
        try:
            board_member = board_member_from_prompt(prompt)
        except IdentityError as exc:
            raise EventError(str(exc)) from exc
        if board_member is not None:
            if tool["input"].get("name", board_member) != board_member:
                raise EventError("Agent name contradicts PACT_BOARD_MEMBER")
            tool["input"] = {**tool["input"], "name": board_member}
    event["kind"] = "agent.spawn.pre"
    event["id"] = event_id(raw, "agent.spawn.pre")
    payload = {
        "native": tool["native"],
        "tool_call_id": raw["tool_call_id"],
        "normalized_call_id": tool["call_id"],
    }
    for key in ("subagent_type", "name", "prompt", "description", "run_in_background", "resume"):
        if key in tool["input"]:
            payload[key] = tool["input"][key]
    event["payload"] = payload


def _tool(raw: dict[str, Any], kind: str) -> dict[str, Any]:
    native = string(raw.get("tool_name"), "tool_name")
    call_id = string(raw.get("tool_call_id"), "tool_call_id")
    tool_input = raw.get("tool_input")
    if not isinstance(tool_input, dict):
        raise EventError("tool_input must be an object")
    tool: dict[str, Any] = {
        "canonical": CANONICAL_TOOLS.get(native, native),
        "native": native,
        "input": tool_input,
        "call_id": normalize_id(call_id, "call"),
    }
    if kind == "tool.post" and "tool_output" in raw:
        tool["result"] = {"output": raw["tool_output"]}
    if kind == "tool.fail":
        error = raw.get("error")
        if not isinstance(error, dict):
            raise EventError("PostToolUseFailure.error must be an object")
        tool["error"] = error
    return tool


def _task_completed(
    raw: dict[str, Any],
    *,
    actor: Mapping[str, Any] | None,
    now: str | None,
) -> dict[str, Any] | None:
    if raw.get("origin_kind") != "task":
        return None
    prompt = string(raw.get("prompt"), "prompt")
    if len(prompt.encode("utf-8")) > 256 * 1024:
        raise EventError("task notification exceeds the parser limit")
    try:
        root = ET.fromstring(prompt)
    except ET.ParseError as exc:
        raise EventError("malformed task TurnStarted notification") from exc
    if root.tag != "notification":
        raise EventError("task TurnStarted root must be notification")
    attributes = root.attrib
    task_id = attributes.get("source_id", "")
    if (
        attributes.get("category") != "task"
        or attributes.get("type") != "task.completed"
        or attributes.get("source_kind") != "background_task"
        or not task_id
        or attributes.get("id") != f"task:{task_id}:completed"
    ):
        raise EventError("TurnStarted is not a validated background task completion")
    session_id = string(raw.get("session_id"), "session_id")
    cwd = string(raw.get("cwd"), "cwd")
    if not cwd.startswith("/"):
        raise EventError("cwd must be absolute")
    event: dict[str, Any] = {
        "v": 1,
        "id": event_id(raw, "task.completed"),
        "kind": "task.completed",
        "at": now or dt.datetime.now(dt.UTC).isoformat().replace("+00:00", "Z"),
        "adapter": "kimi-code",
        "session": {
            "id": normalize_id(session_id, "session"),
            "cwd": cwd,
            "project_dir": cwd,
        },
        "actor": dict(actor or {"role": "unknown"}),
        "task": {
            "id": normalize_id(task_id, "task"),
            "status": "completed",
        },
        "payload": {
            "bridge": {
                "source_event": "TurnStarted",
                "notification_id": attributes["id"],
                "source_id": task_id,
            }
        },
        "raw": raw,
    }
    return event
