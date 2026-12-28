"""Strict MCP schemas and dispatch for the executable PACT board.

Location: python/src/pact_harness/mcp/board_tools.py
Summary: Validates MCP tool arguments against strict JSON schemas and routes
         board tool calls into the adapter-scoped Board namespace after
         normalizing adapter aliases via ``normalize_adapter_id()``
         (``"antigravity"`` for ``"antigravity"`` including its ``"agy"``
         shorthand alias; ``"kimi-code"`` for ``"kimi-code"``, ``"mcp"``
         including its ``"generic"`` alias, or ``None``; raises
         ``BoardError("invalid_namespace", ...)`` for other adapters).
Used by: pact_harness.mcp.tools (TOOL_DEFINITIONS, call_tool),
         pact_harness.mcp.server (board_supported_for_adapter, BOARD_TOOL_NAMES).
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

from ..adapters.registry import normalize_adapter_id
from ..paths import resolve_state_root
from .board import Board, BoardError
from .board_journal import _scrub_json_surrogates

_CONTEXT_PROPERTIES: dict[str, Any] = {
    "project_dir": {"type": "string", "minLength": 1},
    "session_id": {"type": "string", "minLength": 1, "maxLength": 256},
    "team": {"type": "string", "minLength": 1, "maxLength": 64},
    "actor": {
        "type": "object",
        "additionalProperties": False,
        "required": ["role", "name", "token"],
        "properties": {
            "role": {"enum": ["lead", "teammate"]},
            "name": {"type": "string", "minLength": 1, "maxLength": 64},
            "token": {"type": "string", "minLength": 1, "maxLength": 256},
        },
    },
}
_CONTEXT_REQUIRED = ["project_dir", "session_id", "team", "actor"]
_STRING_ARRAY = {
    "type": "array",
    "items": {"type": "string", "minLength": 1, "maxLength": 64},
    "uniqueItems": True,
    "maxItems": 1000,
}
_METADATA = {"type": "object"}


def _context_schema(
    properties: Mapping[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    all_properties = dict(_CONTEXT_PROPERTIES)
    all_properties.update(properties or {})
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [*_CONTEXT_REQUIRED, *(required or [])],
        "properties": all_properties,
    }


def _tool(name: str, description: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "outputSchema": {"type": "object"},
    }


BOARD_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    _tool(
        "pact_team_create",
        "Create a session-bound PACT team and return the lead's one-time actor token and hook binding.",
        {
            "type": "object",
            "additionalProperties": False,
            "required": ["project_dir", "session_id", "team"],
            "properties": {
                "project_dir": _CONTEXT_PROPERTIES["project_dir"],
                "session_id": _CONTEXT_PROPERTIES["session_id"],
                "team": _CONTEXT_PROPERTIES["team"],
                "lead_name": {
                    "type": "string",
                    "default": "team-lead",
                    "minLength": 1,
                    "maxLength": 64,
                    "description": "Host-supported lead identity; must be team-lead.",
                },
                "legacy_root": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 4096,
                    "description": (
                        "Optional empty absolute per-project root for vendored team/task files; "
                        "must match the hooks' CLAUDE_CONFIG_DIR. Defaults to PACT_HOME."
                    ),
                },
            },
        },
    ),
    _tool(
        "pact_team_get",
        "Read the authenticated team roster, optionally including raw audit events.",
        _context_schema({"include_evidence": {"type": "boolean", "default": False}}),
    ),
    _tool(
        "pact_member_add",
        "Add or reactivate a named specialist and return its one-time actor token and hook binding.",
        _context_schema(
            {
                "name": {"type": "string", "minLength": 1, "maxLength": 64},
                "agent_type": {"type": "string", "minLength": 1, "maxLength": 128},
            },
            ["name", "agent_type"],
        ),
    ),
    _tool(
        "pact_member_remove",
        "Deactivate a teammate without deleting its tasks, messages, or audit evidence.",
        _context_schema({"name": {"type": "string", "minLength": 1, "maxLength": 64}}, ["name"]),
    ),
    _tool(
        "pact_task_create",
        "Create a durable task with mirrored blockedBy/blocks dependencies and permanent ID reservation.",
        _context_schema(
            {
                "task_id": {"type": "string", "minLength": 1, "maxLength": 64},
                "subject": {"type": "string", "minLength": 1, "maxLength": 4096},
                "description": {"type": "string", "minLength": 1, "maxLength": 65536},
                "owner": {"type": "string", "minLength": 1, "maxLength": 64},
                "metadata": _METADATA,
                "blockedBy": _STRING_ARRAY,
                "blocks": _STRING_ARRAY,
            },
            ["subject", "description"],
        ),
    ),
    _tool(
        "pact_task_update",
        "Update ownership, status, dependencies, or metadata. Nested metadata values replace wholesale; null clears a key.",
        _context_schema(
            {
                "task_id": {"type": "string", "minLength": 1, "maxLength": 64},
                "subject": {"type": "string", "minLength": 1, "maxLength": 4096},
                "description": {"type": "string", "minLength": 1, "maxLength": 65536},
                "owner": {"type": ["string", "null"], "minLength": 1, "maxLength": 64},
                "status": {"enum": ["pending", "in_progress", "completed", "deleted"]},
                "metadata": _METADATA,
                "addBlockedBy": _STRING_ARRAY,
                "addBlocks": _STRING_ARRAY,
            },
            ["task_id"],
        ),
    ),
    _tool(
        "pact_task_list",
        "List visible tasks with computed open blockers and claimability; completed blockers remain on the edges.",
        _context_schema(
            {
                "owner": {"type": "string", "minLength": 1, "maxLength": 64},
                "status": {"enum": ["pending", "in_progress", "completed", "deleted"]},
            }
        ),
    ),
    _tool(
        "pact_task_get",
        "Read raw task metadata and task-scoped audit evidence for PACT hooks, recovery, and harvest.",
        _context_schema({"task_id": {"type": "string", "minLength": 1, "maxLength": 64}}, ["task_id"]),
    ),
    _tool(
        "pact_message_send",
        "Send a durable team message. Use task_id and payload for verbatim teachback, HANDOFF, or rejection evidence.",
        _context_schema(
            {
                "to": {"type": "string", "minLength": 1, "maxLength": 64},
                "message": {"type": "string", "minLength": 1, "maxLength": 65536},
                "summary": {"type": "string", "maxLength": 200},
                "task_id": {"type": "string", "minLength": 1, "maxLength": 64},
                "payload": {"type": "object"},
            },
            ["to", "message"],
        ),
    ),
    _tool(
        "pact_message_list",
        "List the authenticated recipient's messages without draining them. Unread messages are the default.",
        _context_schema(
            {
                "unread_only": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 100},
            }
        ),
    ),
    _tool(
        "pact_message_ack",
        "Atomically acknowledge recipient-owned message IDs after successful native context injection.",
        _context_schema(
            {
                "message_ids": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1, "maxLength": 64},
                    "minItems": 1,
                    "maxItems": 100,
                    "uniqueItems": True,
                }
            },
            ["message_ids"],
        ),
    ),
]
BOARD_TOOL_NAMES = frozenset(tool["name"] for tool in BOARD_TOOL_DEFINITIONS)
_SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in BOARD_TOOL_DEFINITIONS}


class SchemaError(ValueError):
    pass


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if expected == "null":
        return value is None
    return False


def _validate(value: Any, schema: Mapping[str, Any], path: str = "arguments") -> None:
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{path} must be one of {schema['enum']}")
    expected = schema.get("type")
    if expected is not None:
        expected_types = [expected] if isinstance(expected, str) else expected
        if not any(_type_matches(value, item) for item in expected_types):
            raise SchemaError(f"{path} must have type {' or '.join(expected_types)}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise SchemaError(f"{path} is shorter than the minimum length")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise SchemaError(f"{path} exceeds the maximum length")
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError(f"{path} is below the minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError(f"{path} exceeds the maximum")
    if isinstance(value, Mapping):
        properties = schema.get("properties", {})
        for required in schema.get("required", []):
            if required not in value:
                raise SchemaError(f"{path}.{required} is required")
        if schema.get("additionalProperties") is False:
            unknown = sorted(set(value) - set(properties))
            if unknown:
                raise SchemaError(f"{path} has unknown properties: {', '.join(unknown)}")
        for key, item in value.items():
            if not isinstance(key, str):
                raise SchemaError(f"{path} object keys must be strings")
            if key in properties:
                _validate(item, properties[key], f"{path}.{key}")
            elif schema.get("additionalProperties") is not False:
                _validate_json(item, f"{path}.{key}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            raise SchemaError(f"{path} must not be empty")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise SchemaError(f"{path} has too many items")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            raise SchemaError(f"{path} items must be unique")
        if "items" in schema:
            for index, item in enumerate(value):
                _validate(item, schema["items"], f"{path}[{index}]")


def _validate_json(value: Any, path: str) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise SchemaError(f"{path} must be a finite JSON number")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_json(item, f"{path}[{index}]")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise SchemaError(f"{path} object keys must be strings")
            _validate_json(item, f"{path}.{key}")
        return
    raise SchemaError(f"{path} must be JSON-serializable")


def _result(payload: Mapping[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    structured = _scrub_json_surrogates(dict(payload))
    return {
        "content": [{"type": "text", "text": json.dumps(structured, indent=2, sort_keys=True, allow_nan=False)}],
        "structuredContent": structured,
        "isError": is_error,
    }


def _error(code: str, message: str) -> dict[str, Any]:
    return _result({"error": {"code": code, "message": message}}, is_error=True)


def _normalized_adapter_id(options: Any) -> Any:
    adapter_id = getattr(options, "adapter_id", None)
    if isinstance(adapter_id, str):
        return normalize_adapter_id(adapter_id)
    return adapter_id


def _state_root(options: Any) -> Any:
    if options.state_root is not None:
        return options.state_root
    return resolve_state_root(adapter=_normalized_adapter_id(options)).path


#: Explicit adapter-to-board-namespace table (keyed by canonical adapter ID
#: after ``normalize_adapter_id()``). Generic MCP callers (``adapter_id`` of
#: ``"mcp"``, its legacy ``"generic"`` alias, or ``None``) default to
#: ``"kimi-code"`` for backwards compatibility with existing MCP and Kimi Code
#: clients.
_ADAPTER_BOARD_NAMESPACES: Mapping[str | None, str] = {
    "antigravity": "antigravity",
    "kimi-code": "kimi-code",
    "mcp": "kimi-code",
    None: "kimi-code",
}


def board_supported_for_adapter(adapter_id: str | None) -> bool:
    """Return True iff ``adapter_id`` resolves to a supported MCP board namespace."""
    canonical: Any = (
        normalize_adapter_id(adapter_id) if isinstance(adapter_id, str) else adapter_id
    )
    return (canonical is None or isinstance(canonical, str)) and (
        canonical in _ADAPTER_BOARD_NAMESPACES
    )


def _board_namespace(options: Any) -> str:
    adapter_id = _normalized_adapter_id(options)
    if not board_supported_for_adapter(adapter_id):
        safe_adapter = _scrub_json_surrogates(adapter_id)
        raise BoardError(
            "invalid_namespace",
            f"unsupported adapter for MCP board namespace: {safe_adapter!r}",
        )
    return _ADAPTER_BOARD_NAMESPACES[adapter_id]


def call_board_tool(name: str, arguments: Mapping[str, Any], options: Any) -> dict[str, Any]:
    try:
        namespace = _board_namespace(options)
        _validate(arguments, _SCHEMAS[name])
        board = Board(_state_root(options), namespace=namespace)
        if name == "pact_team_create":
            payload = board.create_team(
                arguments["project_dir"],
                arguments["session_id"],
                arguments["team"],
                arguments.get("lead_name", "team-lead"),
                arguments.get("legacy_root"),
            )
        elif name == "pact_team_get":
            payload = board.get_team(arguments, arguments.get("include_evidence", False))
        elif name == "pact_member_add":
            payload = board.add_member(arguments, arguments["name"], arguments["agent_type"])
        elif name == "pact_member_remove":
            payload = board.remove_member(arguments, arguments["name"])
        elif name == "pact_task_create":
            payload = board.create_task(
                arguments,
                task_id=arguments.get("task_id"),
                subject=arguments["subject"],
                description=arguments["description"],
                owner=arguments.get("owner"),
                metadata=arguments.get("metadata"),
                blocked_by=arguments.get("blockedBy"),
                blocks=arguments.get("blocks"),
            )
        elif name == "pact_task_update":
            payload = board.update_task(
                arguments,
                arguments["task_id"],
                subject=arguments.get("subject"),
                description=arguments.get("description"),
                owner=arguments.get("owner"),
                owner_present="owner" in arguments,
                status=arguments.get("status"),
                metadata=arguments.get("metadata"),
                add_blocked_by=arguments.get("addBlockedBy"),
                add_blocks=arguments.get("addBlocks"),
            )
        elif name == "pact_task_list":
            payload = board.list_tasks(
                arguments, owner=arguments.get("owner"), status=arguments.get("status")
            )
        elif name == "pact_task_get":
            payload = board.get_task(arguments, arguments["task_id"])
        elif name == "pact_message_send":
            payload = board.send_message(
                arguments,
                to=arguments["to"],
                message=arguments["message"],
                summary=arguments.get("summary"),
                task_id=arguments.get("task_id"),
                payload=arguments.get("payload"),
            )
        elif name == "pact_message_list":
            payload = board.list_messages(
                arguments,
                unread_only=arguments.get("unread_only", True),
                limit=arguments.get("limit", 100),
            )
        elif name == "pact_message_ack":
            payload = board.acknowledge_messages(arguments, arguments["message_ids"])
        else:
            return _error("unknown_tool", f"unknown board tool: {name}")
        return _result(payload)
    except SchemaError as exc:
        return _error("invalid_arguments", str(exc))
    except BoardError as exc:
        return _error(exc.code, exc.message)
    except (OSError, TypeError, ValueError) as exc:
        return _error("board_io_error", f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 -- malformed state must not terminate stdio
        return _error("board_internal_error", f"{type(exc).__name__}: {exc}")
