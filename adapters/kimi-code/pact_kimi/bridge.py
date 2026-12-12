from __future__ import annotations

import json
import sys
from typing import Any, Mapping

from .config import ConfigError, HostConfig
from .events import EventError, normalize, normalize_id
from .identity import IdentityError, IdentityStore
from .jsonutil import JsonError, loads, object_value
from .render import RenderResult, failure_result, observation_blocks, render_success
from .transport import TransportError, WorkerClient


_HOST_ERRORS = (ConfigError, EventError, IdentityError, JsonError, TransportError, OSError, ValueError)


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--health"]:
        return _health()
    if arguments:
        return _emit(failure_result(None, mode=_mode(), reason="unknown host shim arguments"))
    native: dict[str, Any] | None = None
    try:
        config = HostConfig.from_env()
        data = sys.stdin.buffer.read(config.max_input_bytes + 1)
        native = object_value(loads(data, maximum=config.max_input_bytes), "Kimi hook payload")
        return _evaluate(config, native)
    except _HOST_ERRORS as exc:
        return _emit(failure_result(native, mode=_mode(), reason=str(exc)))


def _health() -> int:
    try:
        config = HostConfig.from_env()
        worker = WorkerClient(config).health()
        result = {"status": "ok", "transport": "warm", "worker": worker}
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    except _HOST_ERRORS as exc:
        result = {"status": "error", "transport": "warm", "error": str(exc)[:1000]}
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 1


def _evaluate(config: HostConfig, native: dict[str, Any]) -> int:
    with IdentityStore(config.state_root, main_agent=config.main_agent) as store:
        identity = store.resolve(native)
        event = normalize(native, actor=identity.actor)
        if event is None:
            return _emit(RenderResult())
        if identity.parent_call_id:
            _bind_parent(event, identity.parent_call_id)
        response = WorkerClient(config).evaluate(event)
        event_name = native["hook_event_name"]
        if event_name == "SubagentStop" and config.mode == "enforce":
            store.defer(native, observation_blocks(response))
        deferred = store.deferred(native) if _can_consume(native) else []
        result = render_success(
            native,
            response,
            mode=config.mode,
            local_issue=identity.issue,
            deferred=deferred,
        )
        if result.exit_code == 2 and deferred:
            store.consume_deferred(native)
        return _emit(result)


def _bind_parent(event: dict[str, Any], parent_call_id: str) -> None:
    if "tool" in event:
        event["tool"]["parent_call_id"] = normalize_id(parent_call_id, "call")
        event["tool"]["is_sub_dispatch"] = True
    else:
        event.setdefault("payload", {})["parent_call_id"] = parent_call_id


def _can_consume(native: Mapping[str, Any]) -> bool:
    if native.get("hook_event_name") not in {"PreToolUse", "UserPromptSubmit", "Stop"}:
        return False
    return not (
        native.get("hook_event_name") == "Stop"
        and native.get("stop_hook_active") is True
    )


def _mode() -> str:
    import os

    return "enforce" if os.environ.get("PACT_KIMI_MODE") == "enforce" else "shadow"


def _emit(result: RenderResult) -> int:
    if result.output is not None:
        sys.stdout.write(json.dumps(result.output, ensure_ascii=False, separators=(",", ":")) + "\n")
    if result.stderr:
        sys.stderr.write(result.stderr + "\n")
    sys.stdout.flush()
    sys.stderr.flush()
    return result.exit_code
