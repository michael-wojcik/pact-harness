"""A spec-only fake host for the adapter ABI (G-18).

This adapter is written from docs/architecture/abi.md and uses a native
vocabulary that is deliberately NOT Claude Code's: its tools are shell,
read_file, edit_file and delegate, and its events are named tool.before,
prompt.given, delegate.request and so on. It imports nothing from
pact_harness.adapters.dsh or pact_harness.adapters.claude_code -- only the ABI
interface (adapters.base), the public contract, and the published runtime
helpers. The import-graph witness (W-ABI-4) enforces that.

Its job in the suite is to prove that the published spec is sufficient: the
real engine, registry and vendored hooks run unchanged when the only thing on
the other side is this translation layer.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from pact_harness.adapters.base import AdapterContext, LegacyFrame
from pact_harness.capabilities import CapabilitySet
from pact_harness.contract import (
    ActorRef,
    Directive,
    EventV1,
    SessionRef,
    TaskRef,
    TeamRef,
    ToolRef,
)
from pact_harness.runtime.env import HookEnv, build_hook_env
from pact_harness.runtime.manifest import MANIFEST_BY_KIND

#: This host's native event names -> pact.event.v1 kinds (abi.md section 3.1).
NATIVE_EVENT_KINDS: dict[str, str] = {
    "session.begin": "session.start",
    "session.finish": "session.end",
    "prompt.given": "prompt.submit",
    "tool.before": "tool.pre",
    "tool.after": "tool.post",
    "tool.error": "tool.fail",
    "delegate.request": "agent.spawn.pre",
    "agent.begin": "agent.start",
    "agent.finish": "agent.stop",
    "agent.waiting": "agent.idle",
    "task.finished": "task.completed",
    "context.compacting": "compact.pre",
    "context.compacted": "compact.post",
    "turn.finished": "turn.stop",
}

#: This host's native tool names -> the canonical vocabulary the gates read.
NATIVE_TOOLS: dict[str, str] = {
    "shell": "Bash",
    "read_file": "Read",
    "edit_file": "Edit",
    "delegate": "Agent",
}

#: The role label the vendored hooks classify a lead by (abi.md section 4.3).
LEAD_ROLE_LABEL = "pact-orchestrator"

#: Payload fields the vendored frame carries, in the documented order.
FRAME_PAYLOAD_FIELDS: tuple[str, ...] = (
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
)

_ID_ALLOWED = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
)


def contract_id(value: str) -> str:
    """Force a native identifier into the contract's id alphabet (abi.md 2.2)."""
    text = "".join(character if character in _ID_ALLOWED else "_" for character in value)
    if not text:
        text = "unknown"
    if text[0] not in _ID_ALLOWED or not text[0].isalnum():
        text = "x" + text
    return text[:64]


def _string(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _object(value: Any) -> Mapping[str, Any] | None:
    return value if isinstance(value, Mapping) else None


class SpecOnlyAdapter:
    """The adapter a third party would write from the published ABI document."""

    id = "spec-host"

    #: This host ships no PACT extensions, so it claims nothing (T0).
    capabilities = CapabilitySet(frozenset())

    # --- the four ABI calls -------------------------------------------------

    def normalize(self, native: Mapping[str, Any]) -> EventV1:
        """Native frame -> pact.event.v1 (abi.md 3.1, 3.2)."""
        frame = dict(native)
        native_event = _string(frame.get("event"))
        kind = NATIVE_EVENT_KINDS.get(native_event or "")
        if kind is None:
            raise ValueError(f"unknown host event: {native_event!r}")

        session = SessionRef(
            id=contract_id(_string(frame.get("session_id")) or "session"),
            cwd=_string(frame.get("cwd")) or ".",
            project_dir=_string(frame.get("project_dir")),
            transcript_path=_string(frame.get("transcript_path")),
        )

        role = {"lead": "lead", "member": "teammate"}.get(_string(frame.get("role")) or "", "unknown")
        actor = ActorRef(
            role=role,
            name=_string(frame.get("agent_name")),
            id=contract_id(frame["agent_id"]) if _string(frame.get("agent_id")) else None,
            type=_string(frame.get("agent_type")),
        )
        team = TeamRef(name=_string(frame.get("team"))) if _string(frame.get("team")) else None

        tool = None
        payload: dict[str, Any] = {}
        native_tool = _object(frame.get("tool"))
        if native_tool is not None and kind in {"tool.pre", "tool.post", "tool.fail"}:
            native_name = _string(native_tool.get("name")) or "unknown"
            tool = ToolRef(
                canonical=NATIVE_TOOLS.get(native_name, native_name),
                native=native_name,
                input=_object(native_tool.get("arguments")) or {},
                result=_object(native_tool.get("result")),
                error=_object(native_tool.get("error")),
                call_id=contract_id(native_tool["call_id"]) if _string(native_tool.get("call_id")) else None,
            )
        if kind == "agent.spawn.pre":
            delegation = _object(frame.get("delegation")) or {}
            for field in ("subagent_type", "name", "prompt", "description", "run_in_background"):
                if field in delegation:
                    payload[field] = delegation[field]

        task = None
        native_task = _object(frame.get("task"))
        if native_task is not None and kind == "task.completed":
            task_id = _string(native_task.get("id"))
            if task_id is None:
                raise ValueError("task.finished requires task.id")
            task = TaskRef(
                id=contract_id(task_id),
                subject=_string(native_task.get("subject")),
                team_name=_string(native_task.get("team_name")),
                teammate_name=_string(native_task.get("teammate_name")),
                status=_string(native_task.get("status")),
                owner=_string(native_task.get("owner")),
            )

        host_payload = _object(frame.get("payload")) or {}
        for field in FRAME_PAYLOAD_FIELDS:
            if field in host_payload:
                payload[field] = host_payload[field]

        return EventV1(
            id=contract_id(_string(frame.get("event_id")) or "event"),
            kind=kind,
            at=_string(frame.get("at")) or "2026-12-03T00:00:00Z",
            adapter=self.id,
            session=session,
            actor=actor,
            team=team,
            tool=tool,
            task=task,
            payload=payload,
            raw=frame,
        )

    def legacy_stdin(self, event: EventV1) -> LegacyFrame:
        """Synthesise the vendored stdin frame (abi.md section 4)."""
        frame: dict[str, Any] = {
            "hook_event_name": MANIFEST_BY_KIND[event.kind],
            "session_id": event.session.id,
            "cwd": event.session.cwd,
            "project_dir": event.session.project_dir,
            "transcript_path": event.session.transcript_path,
            "team_name": event.team.name if event.team else None,
            "agent_type": self._role_label(event),
            "agent_name": event.actor.name,
            "agent_id": event.actor.id,
        }

        if event.kind == "agent.spawn.pre":
            frame["tool_name"] = "Agent"
            frame["tool_input"] = {
                key: event.payload[key]
                for key in ("subagent_type", "name", "prompt", "description", "run_in_background")
                if key in event.payload
            }
        elif event.tool is not None:
            frame["tool_name"] = event.tool.canonical
            frame["tool_input"] = dict(event.tool.input)
            if event.tool.result is not None:
                frame["tool_response"] = dict(event.tool.result)
            if event.tool.error is not None:
                # The legacy hook-facing boundary serialises a typed message
                # and a fail-closed interrupt flag. The neutral event keeps
                # ToolRef.error as its original mapping.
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

        for field in FRAME_PAYLOAD_FIELDS:
            if field in event.payload:
                frame[field] = event.payload[field]

        clean = {key: value for key, value in frame.items() if value is not None}
        data = json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return LegacyFrame(data=data, source="spec-only-synthesized")

    def hook_env(self, event: EventV1, context: AdapterContext) -> HookEnv:
        """Build the child environment (abi.md section 5)."""
        return build_hook_env(
            state_root=context.state_root,
            plugin_root=context.plugin_root,
            session_id=event.session.id,
            project_dir=event.session.project_dir or event.session.cwd,
            harness_pid=context.harness_pid,
            base_env=context.env_values(),
        )

    def render(
        self, directives: Sequence[Directive], event: EventV1
    ) -> list[Directive]:
        """This host's decision union accepts the decoded directives unchanged."""
        return list(directives)

    # --- helpers ------------------------------------------------------------

    @staticmethod
    def _role_label(event: EventV1) -> str | None:
        if event.actor.role == "lead":
            return LEAD_ROLE_LABEL
        if event.actor.role == "teammate":
            return event.actor.type or event.actor.name or "pact-teammate"
        return None
