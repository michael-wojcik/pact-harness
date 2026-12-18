from __future__ import annotations

import os
import sys
import time
from typing import Any, Mapping

from . import board
from .config import ConfigError, HostConfig
from .events import EventError, normalize, normalize_id
from .identity import IdentityError, IdentityStore
from .jsonutil import JsonError, dumps, loads, object_value
from .render import RenderResult, failure_result, observation_blocks, observation_refusals, render_success
from .transport import TransportError, WorkerClient


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--health"]:
        return _health()
    if arguments:
        return _emit(failure_result(None, mode=_mode(), reason="unknown host shim arguments"))[0]
    native: dict[str, Any] | None = None
    config: HostConfig | None = None
    deadline: float | None = None
    try:
        config = HostConfig.from_env()
        deadline = time.monotonic() + config.timeout_s
        data = sys.stdin.buffer.read(config.max_input_bytes + 1)
        native = object_value(loads(data, maximum=config.max_input_bytes), "Kimi hook payload")
        return _evaluate(config, native, deadline)
    except Exception as exc:
        reason = str(exc)
        if config is not None and native is not None:
            reason += _defer_observation_failure(config, native, reason, deadline)
        force_deny = isinstance(exc, (ConfigError, EventError, IdentityError, JsonError, TypeError))
        return _emit(failure_result(native, mode=_mode(), reason=reason, force_deny=force_deny))[0]


def _health() -> int:
    try:
        config = HostConfig.from_env()
        worker = WorkerClient(config).health()
        result = {"status": "ok", "transport": "warm", "worker": worker}
        return _emit_health(result, 0)
    except Exception as exc:
        result = {"status": "error", "transport": "warm", "error": str(exc)[:1000]}
        return _emit_health(result, 1)


def _evaluate(config: HostConfig, native: dict[str, Any], deadline: float) -> int:
    with IdentityStore(config.state_root, main_agent=config.main_agent) as store:
        identity = store.resolve(native, deadline=deadline)
        event = normalize(native, actor=identity.actor)
        if event is None:
            return _emit(RenderResult())[0]
        if identity.parent_call_id:
            _bind_parent(event, identity.parent_call_id)
        response = WorkerClient(config).evaluate(event, deadline=deadline)
        event_name = native["hook_event_name"]
        if event_name == "SubagentStop" and config.mode == "enforce":
            store.defer(native, observation_blocks(response), deadline=deadline)
        if event_name in {"PostToolUse", "PostToolUseFailure"} and config.mode == "enforce":
            store.defer(native, observation_refusals(response), deadline=deadline)
        deferred = store.deferred(native, deadline=deadline) if _can_consume(native) else []
        result = render_success(
            native,
            response,
            mode=config.mode,
            local_issue=identity.issue,
            deferred=deferred,
        )
        messages: list[dict[str, Any]] = []
        if result.exit_code == 0 and event_name in {"SessionStart", "UserPromptSubmit"}:
            messages = board.drain(
                config,
                native,
                identity.actor,
                member_name=identity.board_member,
                deadline=deadline,
            )
            if messages:
                result = _with_board_context(result, messages)
        exit_code, emitted = _emit(result)
        if deferred and emitted and exit_code == 2:
            store.consume_deferred(native, deadline=deadline)
        if messages and emitted and exit_code == 0:
            try:
                board.acknowledge(
                    config,
                    native,
                    identity.actor,
                    [message["id"] for message in messages],
                    member_name=identity.board_member,
                    deadline=deadline,
                )
            except Exception as exc:
                sys.stderr.write(f"PACT board acknowledgement failed; messages may repeat: {exc}\n")
                sys.stderr.flush()
        return exit_code


def _with_board_context(result: RenderResult, messages: list[dict[str, Any]]) -> RenderResult:
    output = dict(result.output or {})
    specific = dict(output.get("hookSpecificOutput", {}))
    existing = specific.get("additionalContext")
    contexts = [existing] if isinstance(existing, str) and existing else []
    contexts.extend(board.context_documents(messages))
    specific["additionalContext"] = "\n\n".join(contexts)
    output["hookSpecificOutput"] = specific
    return RenderResult(exit_code=result.exit_code, output=output, stderr=result.stderr)


def _defer_observation_failure(
    config: HostConfig,
    native: Mapping[str, Any],
    reason: str,
    deadline: float,
) -> str:
    if config.mode != "enforce" or _can_consume(native):
        return ""
    if native.get("hook_event_name") == "SessionEnd":
        return ""
    try:
        with IdentityStore(config.state_root, main_agent=config.main_agent) as store:
            store.defer(native, [f"PACT observation failure: {reason}"], deadline=deadline)
        return ""
    except Exception as defer_error:
        return f"; deferred refusal persistence failed: {defer_error}"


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


def _emit_health(result: dict[str, Any], exit_code: int) -> int:
    try:
        sys.stdout.buffer.write(dumps(result, maximum=1024 * 1024) + b"\n")
        sys.stdout.flush()
    except Exception:
        return 1
    return exit_code


def _emit(result: RenderResult) -> tuple[int, bool]:
    try:
        if result.output is not None:
            sys.stdout.buffer.write(dumps(result.output, maximum=8 * 1024 * 1024) + b"\n")
        if result.stderr:
            sys.stderr.write(result.stderr + "\n")
        sys.stdout.flush()
        sys.stderr.flush()
        return result.exit_code, True
    except Exception:
        fallback = b'{"hookSpecificOutput":{"permissionDecision":"deny","permissionDecisionReason":"PACT host output failure"}}\n'
        try:
            os.write(1, fallback)
        except Exception:
            pass
        try:
            os.write(2, b"PACT host output failure\n")
        except Exception:
            pass
        return 2, False
