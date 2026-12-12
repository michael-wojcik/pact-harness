from __future__ import annotations

from typing import Any, Mapping

from .config import HostConfig
from .jsonutil import dumps, object_value, string


_MESSAGE_FIELDS = ("id", "from", "message", "text", "payload", "task_id", "timestamp")


def drain(config: HostConfig, native: Mapping[str, Any], actor: Mapping[str, Any]) -> list[dict[str, Any]]:
    profile = actor.get("type")
    if actor.get("role") not in {"lead", "teammate"} or not isinstance(profile, str):
        return []
    try:
        from pact_harness.mcp.board import BoardError, drain_session
    except ImportError:
        return []
    try:
        result = drain_session(
            config.state_root,
            native["cwd"],
            native["session_id"],
            profile,
            limit=100,
        )
    except BoardError as exc:
        if exc.code in {"state_not_found", "hook_binding_not_found"}:
            return []
        raise
    result = object_value(result, "board drain result")
    messages = result.get("messages")
    if not isinstance(messages, list):
        raise ValueError("board drain messages must be a list")
    validated = []
    for message in messages:
        message = object_value(message, "board message")
        if not set(_MESSAGE_FIELDS) <= set(message):
            raise ValueError("board message is missing context fields")
        for key in ("id", "from", "message", "text", "timestamp"):
            string(message[key], f"board message.{key}", allow_empty=key in {"message", "text"})
        if not isinstance(message["payload"], dict):
            raise ValueError("board message.payload must be an object")
        if message["task_id"] is not None and not isinstance(message["task_id"], str):
            raise ValueError("board message.task_id must be a string or null")
        validated.append({key: message[key] for key in _MESSAGE_FIELDS})
    return validated


def acknowledge(
    config: HostConfig,
    native: Mapping[str, Any],
    actor: Mapping[str, Any],
    message_ids: list[str],
) -> None:
    if not message_ids:
        return
    profile = actor["type"]
    from pact_harness.mcp.board import acknowledge_session

    acknowledge_session(
        config.state_root,
        native["cwd"],
        native["session_id"],
        profile,
        message_ids=message_ids,
    )


def context_documents(messages: list[dict[str, Any]]) -> list[str]:
    return [dumps(message, maximum=256 * 1024).decode("utf-8") for message in messages]
