from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from .config import HostConfig, scrubbed_env
from .jsonutil import dumps, loads, object_value, string


_MESSAGE_FIELDS = ("id", "from", "message", "text", "payload", "task_id", "timestamp")
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def drain(
    config: HostConfig,
    native: Mapping[str, Any],
    actor: Mapping[str, Any],
    *,
    member_name: str | None,
    deadline: float,
) -> list[dict[str, Any]]:
    profile = actor.get("type")
    if actor.get("role") not in {"lead", "teammate"} or not isinstance(profile, str):
        return []
    result = _call(
        config,
        "drain",
        native,
        profile,
        member_name=member_name,
        deadline=deadline,
    )
    if "error" in result:
        error = result["error"]
        if error.get("code") in {"state_not_found", "hook_binding_not_found"}:
            return []
        raise ValueError(f"board drain failed: {error.get('message', error.get('code'))}")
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
        payload = message["payload"]
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise ValueError("board message.payload must be an object or null")
        if message["task_id"] is not None and not isinstance(message["task_id"], str):
            raise ValueError("board message.task_id must be a string or null")
        validated.append({key: payload if key == "payload" else message[key] for key in _MESSAGE_FIELDS})
    return validated


def acknowledge(
    config: HostConfig,
    native: Mapping[str, Any],
    actor: Mapping[str, Any],
    message_ids: list[str],
    *,
    member_name: str | None,
    deadline: float,
) -> None:
    if not message_ids:
        return
    result = _call(
        config,
        "ack",
        native,
        actor["type"],
        member_name=member_name,
        deadline=deadline,
        message_ids=message_ids,
    )
    if "error" in result:
        error = result["error"]
        raise ValueError(f"board acknowledgement failed: {error.get('message', error.get('code'))}")


def _call(
    config: HostConfig,
    action: str,
    native: Mapping[str, Any],
    profile: str,
    *,
    member_name: str | None,
    deadline: float,
    message_ids: list[str] | None = None,
) -> dict[str, Any]:
    request = {
        "action": action,
        "state_root": str(config.state_root),
        "project_dir": native["cwd"],
        "session_id": native["session_id"],
        "profile": profile,
        "member_name": member_name,
    }
    if message_ids is not None:
        request["message_ids"] = message_ids
    env = scrubbed_env()
    pythonpath = str(_PLUGIN_ROOT)
    if env.get("PYTHONPATH"):
        pythonpath += os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    process = subprocess.Popen(
        [config.python, "-P", "-S", "-m", "pact_kimi.board_worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        stdout, stderr = process.communicate(
            dumps(request, maximum=1024 * 1024) + b"\n",
            timeout=_remaining(deadline),
        )
    except subprocess.TimeoutExpired as exc:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                stream.close()
            except Exception:
                pass
        raise TimeoutError("board lock or transport deadline exceeded") from exc
    if len(stdout) > 8 * 1024 * 1024:
        raise ValueError("board response exceeds its byte bound")
    if process.returncode not in {0, 1}:
        raise ValueError(f"board worker failed: {stderr.decode('utf-8', errors='replace')[:1000]}")
    return object_value(loads(stdout, maximum=8 * 1024 * 1024), "board worker response")


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("board deadline exceeded")
    return remaining


def context_documents(messages: list[dict[str, Any]]) -> list[str]:
    return [dumps(message, maximum=256 * 1024).decode("utf-8") for message in messages]
