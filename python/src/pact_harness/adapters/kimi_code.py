"""The Kimi Code adapter, Python side.

The single-runtime host bridge normalizes Kimi's snake_case hook payloads into
pact.event.v1. This adapter validates that document and independently builds the
legacy frame and environment consumed by the vendored hooks.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from ..capabilities import Capability, CapabilitySet
from ..contract import Directive, EventV1
from ..runtime.env import HookEnv, build_hook_env
from ..runtime.manifest import MANIFEST_BY_KIND
from ..runtime.vocabulary import canonicalize
from .base import AdapterContext, LegacyFrame

LEAD_AGENT_TYPE = "pact-orchestrator"

NATIVE_EVENT_KINDS: Mapping[str, str] = {
    "SessionStart": "session.start",
    "SessionEnd": "session.end",
    "UserPromptSubmit": "prompt.submit",
    "PreToolUse": "tool.pre",
    "PostToolUse": "tool.post",
    "PostToolUseFailure": "tool.fail",
    "SubagentStart": "agent.start",
    "SubagentStop": "agent.stop",
    "TurnStarted": "task.completed",
    "PreCompact": "compact.pre",
    "PostCompact": "compact.post",
    "Stop": "turn.stop",
}

SUPPORTED_KINDS = frozenset(NATIVE_EVENT_KINDS.values()) | {"agent.spawn.pre"}

NATIVE_TOOLS: Mapping[str, str] = {
    "FetchURL": "WebFetch",
    "TodoList": "TodoWrite",
    "select_tools": "ToolSearch",
}

_PAYLOAD_FIELDS = (
    "source",
    "compact_summary",
    "last_assistant_message",
    "background_tasks",
    "session_crons",
    "stop_hook_active",
    "prompt",
    "subagent_type",
    "name",
    "description",
    "run_in_background",
    "resume",
)


class KimiCodeAdapter:
    """Validate host-normalized Kimi events and invoke the vendored hooks."""

    id = "kimi-code"
    tool_catalog = "docs/conformance/kimi-code-tool-catalog.json"
    claim_matrix = "docs/conformance/kimi-code-claim-matrix.json"

    capabilities = CapabilitySet(
        frozenset(
            {
                Capability.EVENT_SESSION_START,
                Capability.EVENT_SESSION_END,
                Capability.EVENT_PROMPT_SUBMIT,
                Capability.EVENT_TOOL_PRE,
                Capability.EVENT_TOOL_POST,
                Capability.EVENT_TOOL_FAIL,
                Capability.EVENT_AGENT_SPAWN_PRE,
                Capability.EVENT_AGENT_START,
                Capability.EVENT_AGENT_STOP,
                Capability.EVENT_TASK_COMPLETED,
                Capability.EVENT_COMPACT_PRE,
                Capability.EVENT_COMPACT_POST,
                Capability.EVENT_TURN_STOP,
                Capability.CONTROL_TOOL_VETO,
                Capability.CONTROL_TURN_BLOCK,
                Capability.UI_CONTEXT_INJECT,
                Capability.NATIVE_SKILLS,
                Capability.NATIVE_SUBAGENTS_NAMED,
                Capability.NATIVE_TRANSCRIPT,
            }
        )
    )

    def normalize(self, native: Mapping[str, Any]) -> EventV1:
        """Decode one host-normalized event without re-normalizing native data."""
        event = EventV1.from_dict(dict(native))
        if event.adapter != self.id:
            raise ValueError(f"expected adapter {self.id!r}, got {event.adapter!r}")
        if event.kind not in SUPPORTED_KINDS:
            raise ValueError(f"unsupported Kimi Code event kind: {event.kind!r}")
        if event.tool is not None:
            expected = canonicalize(event.tool.native, NATIVE_TOOLS)
            if event.tool.canonical != expected:
                raise ValueError(
                    f"tool {event.tool.native!r} must canonicalize to {expected!r}, "
                    f"got {event.tool.canonical!r}"
                )
        return event

    def legacy_stdin(self, event: EventV1) -> LegacyFrame:
        """Synthesize the exact vendored-hook frame from the normalized event."""
        frame: dict[str, Any] = {
            "hook_event_name": MANIFEST_BY_KIND[event.kind],
            "session_id": event.session.id,
            "cwd": event.session.cwd,
            "project_dir": event.session.project_dir,
            "transcript_path": event.session.transcript_path,
            "team_name": event.team.name if event.team else None,
            "agent_type": _agent_type_for(event),
            "agent_name": event.actor.name,
            "agent_id": event.actor.id,
        }

        if event.kind == "agent.spawn.pre":
            frame["tool_name"] = "Agent"
            frame["tool_input"] = {
                key: event.payload[key]
                for key in (
                    "subagent_type",
                    "name",
                    "prompt",
                    "description",
                    "run_in_background",
                    "resume",
                )
                if key in event.payload
            }
            frame["tool_use_id"] = event.payload.get("normalized_call_id")
        elif event.tool is not None:
            frame["tool_name"] = event.tool.canonical
            frame["tool_input"] = dict(event.tool.input)
            if event.tool.result is not None:
                frame["tool_response"] = dict(event.tool.result)
            if event.tool.error is not None:
                # ABI / F-01: keep the legacy failure boundary byte-identical to
                # DshAdapter. Emit a string message with a typed fail-closed
                # interrupt flag; anything without a string message contributes
                # no error or interrupt key, so the hook cannot retire on it.
                error = event.tool.error
                message = error.get("message") if isinstance(error, Mapping) else None
                if isinstance(message, str):
                    frame["error"] = message
                    interrupt = error.get("is_interrupt")
                    frame["is_interrupt"] = interrupt if isinstance(interrupt, bool) else True
            frame["tool_use_id"] = event.tool.call_id

        if event.task is not None:
            frame["task_id"] = event.task.id
            frame["task_subject"] = event.task.subject
            frame["team_name"] = event.task.team_name or frame["team_name"]
            frame["teammate_name"] = event.task.teammate_name
            frame["task_status"] = event.task.status
            frame["task_owner"] = event.task.owner

        for field in _PAYLOAD_FIELDS:
            if field in event.payload:
                frame[field] = event.payload[field]

        clean = {key: value for key, value in frame.items() if value is not None}
        data = json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return LegacyFrame(data=data, source="kimi-code-synthesized")

    def hook_env(self, event: EventV1, context: AdapterContext) -> HookEnv:
        """Build the hook environment exclusively from normalized identity."""
        return build_hook_env(
            state_root=context.state_root,
            plugin_root=context.plugin_root,
            session_id=event.session.id,
            project_dir=event.session.project_dir or event.session.cwd,
            harness_pid=context.harness_pid,
            base_env=context.env_values(),
        )

    def render(self, directives: Sequence[Directive], event: EventV1) -> list[Directive]:
        """The host bridge renders the unchanged directive union natively."""
        return list(directives)


def _agent_type_for(event: EventV1) -> str | None:
    if event.actor.role == "lead":
        return LEAD_AGENT_TYPE
    if event.actor.role == "teammate":
        return event.actor.type or event.actor.name or "pact-teammate"
    return None
