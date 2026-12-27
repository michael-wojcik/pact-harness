"""The MCP server: newline-delimited JSON-RPC on stdio.

The transport is deliberately dumb. One JSON document per line, one response
per request, and no attempt to be clever about batching: a malformed line is
answered with a parse error and the loop continues. An MCP client that sends one
bad message should not take the server down with it.

The server implements initialize, ping, tools/list and tools/call. Anything
else is a method-not-found error rather than a guessed behaviour.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from typing import Any, IO, Mapping

from .. import __version__
from ..adapters.registry import get_adapter
from ..capabilities import Capability
from .board_journal import _scrub_json_surrogates
from .board_tools import BOARD_TOOL_NAMES, board_supported_for_adapter
from .tools import TOOL_DEFINITIONS, ToolOptions, call_tool

#: The protocol version this server speaks when the client names nothing better.
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

#: Versions accepted from a client. An unknown one falls back to the default.
SUPPORTED_PROTOCOL_VERSIONS = frozenset(
    {"2024-11-05", "2025-03-26", "2025-06-18"}
)

SERVER_NAME = "pact-harness"


_ADVISORY_INSTRUCTIONS = (
    "PACT gate verdicts are advisory on this platform. The pact_team_*, "
    "pact_member_*, pact_task_*, and pact_message_* tools durably mutate the isolated PACT board."
)

_ADVISORY_NO_BOARD_INSTRUCTIONS = (
    "PACT gate verdicts are advisory on this platform. PACT board tools "
    "are unavailable for this adapter."
)

_NATIVE_HOOKS_INSTRUCTIONS = (
    "MCP pact_gate and pact_event calls are advisory; native platform hooks enforce active "
    "PACT gates. The pact_team_*, pact_member_*, pact_task_*, and pact_message_* tools durably "
    "mutate the isolated PACT board."
)

_NATIVE_HOOKS_NO_BOARD_INSTRUCTIONS = (
    "MCP pact_gate and pact_event calls are advisory; native platform hooks enforce active "
    "PACT gates. PACT board tools are unavailable for this adapter; use host-native team "
    "and task tools."
)

_NATIVE_HOOKS_TOOL_DESCRIPTIONS: Mapping[str, str] = {
    "pact_event": (
        "Evaluate one canonical pact.event.v1 frame and return a pact.envelope.v1. "
        "This MCP call is advisory; native platform hooks enforce active PACT gates."
    ),
    "pact_gate": (
        "Pre-check a single tool call against PACT gates. This MCP call is advisory; "
        "native platform hooks enforce active PACT gates on real tool invocations."
    ),
}


def _adapter_has_native_hooks(adapter_id: str | None) -> bool:
    """Return True iff ``adapter_id`` resolves to an adapter with native tool-veto hooks."""
    if not isinstance(adapter_id, str):
        return False
    try:
        adapter = get_adapter(adapter_id)
    except (KeyError, NotImplementedError):
        return False
    return adapter.capabilities.has(Capability.CONTROL_TOOL_VETO)


def _tools_for_adapter(adapter_id: str | None) -> list[dict[str, Any]]:
    """Return the advertised MCP tool definitions for ``adapter_id``."""
    has_board = board_supported_for_adapter(adapter_id)
    has_native_hooks = _adapter_has_native_hooks(adapter_id)
    base_tools = (
        list(TOOL_DEFINITIONS)
        if has_board
        else [tool for tool in TOOL_DEFINITIONS if tool["name"] not in BOARD_TOOL_NAMES]
    )
    if not has_native_hooks:
        return base_tools
    return [
        (
            {**tool, "description": _NATIVE_HOOKS_TOOL_DESCRIPTIONS[tool["name"]]}
            if tool["name"] in _NATIVE_HOOKS_TOOL_DESCRIPTIONS
            else tool
        )
        for tool in base_tools
    ]


def _instructions_for_adapter(adapter_id: str | None) -> str:
    has_board = board_supported_for_adapter(adapter_id)
    has_native_hooks = _adapter_has_native_hooks(adapter_id)
    if has_native_hooks:
        return (
            _NATIVE_HOOKS_INSTRUCTIONS
            if has_board
            else _NATIVE_HOOKS_NO_BOARD_INSTRUCTIONS
        )
    return _ADVISORY_INSTRUCTIONS if has_board else _ADVISORY_NO_BOARD_INSTRUCTIONS


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": _scrub_json_surrogates(request_id),
        "error": {"code": code, "message": _scrub_json_surrogates(message)},
    }


def _result(request_id: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": _scrub_json_surrogates(request_id),
        "result": _scrub_json_surrogates(dict(payload)),
    }


def handle_message(payload: Any, *, options: ToolOptions | None = None) -> dict[str, Any] | None:
    """Handle one message with a throwaway server (the common test path)."""
    return McpServer(options=options or ToolOptions()).handle(payload)


@dataclass
class McpServer:
    """One server session."""

    options: ToolOptions = field(default_factory=ToolOptions)
    initialized: bool = False

    def handle(self, payload: Any) -> dict[str, Any] | None:
        """Handle one decoded message; None means "no response"."""
        try:
            if not isinstance(payload, Mapping):
                return _error(None, -32600, "Invalid Request: expected a JSON object")
            method = payload.get("method")
            if not isinstance(method, str):
                return _error(payload.get("id"), -32600, "Invalid Request: no method")
            request_id = payload.get("id")
            is_request = "id" in payload and request_id is not None

            if method == "initialize":
                params = payload.get("params")
                requested = params.get("protocolVersion") if isinstance(params, Mapping) else None
                version = (
                    requested
                    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
                    else DEFAULT_PROTOCOL_VERSION
                )
                response = _result(
                    request_id,
                    {
                        "protocolVersion": version,
                        "capabilities": {"tools": {"listChanged": False}},
                        "serverInfo": {"name": SERVER_NAME, "version": __version__},
                        "instructions": _instructions_for_adapter(self.options.adapter_id),
                    },
                )
                self.initialized = True
                return response
            if method == "notifications/initialized":
                return None
            if method == "ping":
                return _result(request_id, {})
            if method == "tools/list":
                return _result(request_id, {"tools": _tools_for_adapter(self.options.adapter_id)})
            if method == "tools/call":
                params = payload.get("params")
                if not isinstance(params, Mapping):
                    return _error(request_id, -32602, "Invalid params: expected an object")
                name = params.get("name")
                if not isinstance(name, str):
                    return _error(request_id, -32602, "Invalid params: name is required")
                arguments = params.get("arguments")
                if arguments is not None and not isinstance(arguments, Mapping):
                    return _error(request_id, -32602, "Invalid params: arguments must be an object")
                try:
                    result = call_tool(name, arguments, self.options)
                except Exception as exc:  # noqa: BLE001 -- one tool call cannot end the stdio session
                    failure = _scrub_json_surrogates(
                        {"error": {"code": "tool_internal_error", "message": f"{type(exc).__name__}: {exc}"}}
                    )
                    result = {
                        "content": [{"type": "text", "text": json.dumps(failure, sort_keys=True)}],
                        "structuredContent": failure,
                        "isError": True,
                    }
                return _result(request_id, result)
            if not is_request:
                # A notification the server does not implement is ignored, as the
                # protocol requires: there is no id to answer.
                return None
            return _error(request_id, -32601, f"Method not found: {_scrub_json_surrogates(method)}")
        except RecursionError:
            return _error(None, -32600, "Invalid Request: maximum nesting depth exceeded")

    def serve(self, stdin: IO[str] | None = None, stdout: IO[str] | None = None) -> int:
        """Read messages until end of input."""
        source = stdin if stdin is not None else sys.stdin
        sink = stdout if stdout is not None else sys.stdout
        for raw in source:
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except (ValueError, RecursionError) as exc:
                if isinstance(exc, json.JSONDecodeError):
                    detail = exc.msg
                elif isinstance(exc, RecursionError):
                    detail = "maximum nesting depth exceeded"
                else:
                    detail = str(exc) or "invalid JSON value"
                safe_response = _scrub_json_surrogates(
                    _error(None, -32700, f"Parse error: {detail}")
                )
                encoded_line = json.dumps(safe_response, ensure_ascii=False) + "\n"
            else:
                try:
                    response = self.handle(payload)
                    if response is None:
                        continue
                    safe_response = _scrub_json_surrogates(response)
                    encoded_line = json.dumps(safe_response, ensure_ascii=False) + "\n"
                except RecursionError:
                    response = _error(
                        None, -32600, "Invalid Request: maximum nesting depth exceeded"
                    )
                    safe_response = _scrub_json_surrogates(response)
                    encoded_line = json.dumps(safe_response, ensure_ascii=False) + "\n"
            try:
                sink.write(encoded_line)
            except UnicodeEncodeError:
                sink.write(json.dumps(safe_response, ensure_ascii=True) + "\n")
            sink.flush()
        return 0
