"""Unit and integration tests for the Antigravity adapter and hook bridge."""

from __future__ import annotations

import ast
import errno
import io
import json
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pact_harness import paths
from pact_harness.adapters.antigravity import (
    ANTIGRAVITY_TOOLS,
    CANONICAL_TOOL_NAMES,
    EMITTED_EVENTS,
    LEAD_AGENT_TYPE,
    LIVE_NATIVE_TOOLS,
    TEAMMATE_FALLBACK_AGENT_TYPE,
    UNSUPPORTED_EVENTS,
    UNSUPPORTED_TOOLS,
    AntigravityAdapter,
    canonicalize_tool,
    normalize_events,
    normalize_tool_arguments,
    root_conversation_id,
    sanitize_session_id,
)
from pact_harness.adapters.antigravity_bridge import (
    ACTIVATION_FILENAME,
    DEFAULT_ENFORCE_GATES,
    DEFAULT_MODE,
    DEFAULT_ROLE,
    DEFAULT_SPAWN_WINDOW_SECONDS,
    DEFAULT_WARM_TIMEOUT_S,
    INCOMPATIBLE_ENFORCE_GATES,
    MATRIX_GATE_IDS,
    MAX_CONFIG_BYTES,
    MAX_QUEUE_BYTES,
    MAX_QUEUE_STEPS,
    MAX_ROLES_ENTRIES,
    MAX_SHADOW_LOG_BYTES,
    MAX_SHADOW_REASON_CHARS,
    MAX_STDIN_BYTES,
    MIRRORED_BY_TAG,
    PENDING_LOCK_FILENAME,
    PENDING_PREFIX,
    POST_INVOCATION_TERMINATION_BEHAVIORS,
    PRE_INVOCATION_TERMINATION_BEHAVIORS,
    PRE_TOOL_WARM_TIMEOUT_S,
    SHADOW_LOG_FILENAME,
    WARM_ENV_VAR,
    WARM_SOCKET_FILENAME,
    AntigravityBridgeError,
    BridgeConfig,
    UnsafeStatePathError,
    _build_invocation_response,
    _ensure_safe_dir,
    _is_bootstrap_prompt_trigger,
    _is_bootstrap_read_trigger,
    _is_socket_connect_failure,
    _validate_and_sanitize_step,
    _validate_warm_socket,
    any_gate_enforced,
    append_shadow_log,
    claim_lead_role,
    default_antigravity_socket_path,
    directives_to_inject_steps,
    drain_pending_steps,
    enqueue_pending_steps,
    ensure_team,
    handle_hook_payload,
    is_clean_hook_help_request,
    load_bridge_config,
    mode_of,
    parse_bridge_config,
    pending_queue_path,
    record_spawn_window,
    record_spawned_children,
    record_team_member,
    resolve_conversation_role,
    resolve_session_team_name,
    roles_state_path,
    run_cli_hook,
    should_enforce,
    team_name_for_session,
    write_activation_record,
)
from pact_harness.adapters.base import AdapterContext, PlatformAdapter
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.adapters.registry import (
    ADAPTER_ALIASES,
    available_adapters,
    detect_adapter,
    get_adapter,
)
from pact_harness.capabilities import Applies, Capability, Tier, applicability_for
from pact_harness.contract import (
    ActorRef,
    Directive,
    EnvelopeMeta,
    EnvelopeV1,
    EventV1,
    SessionRef,
    ToolRef,
)
from pact_harness.playbook.compile import compile_playbook
from pact_harness.playbook.prose_declarations import declarations_for
from pact_harness.runtime.decode import CONTEXT_MAX_CHARS, SYSTEM_MESSAGE_MAX_CHARS
from pact_harness.runtime.env import build_hook_env
from pact_harness.runtime.warm import (
    RESPONSE_GRACE_S,
    WarmTransport,
    default_socket_path,
    spawn_worker,
)
from pact_harness.runtime.worker_identity import identity_record_path

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "pact_harness"


@pytest.fixture(autouse=True)
def _isolate_home_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Any:
    """Keep real vendored hooks from touching the user's real $HOME or ambient env.

    Sets ``PACT_ANTIGRAVITY_WARM=0`` so normal unit tests run fast and leave zero
    background warm workers; dedicated warm-worker tests explicitly opt in with
    ``PACT_ANTIGRAVITY_WARM=1`` and clean up spawned PIDs in ``finally``. Also
    snapshots/restores ``sys.path`` and ``sys.modules["shared*"]`` so in-process
    ``warm.serve`` calls on temporary plugin copies cannot poison later test
    modules (R27-S4 / MIN-R27-01).
    """
    fake_home = tmp_path / "_isolated_home"
    fake_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(fake_home))
    for key in list(os.environ):
        if key != "PACT_GH" and key.startswith(
            ("ANTIGRAVITY_", "AGY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")
        ):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(WARM_ENV_VAR, "0")
    monkeypatch.setattr(sys, "path", list(sys.path))
    saved_shared = {
        key: mod
        for key, mod in sys.modules.items()
        if key == "shared" or key.startswith("shared.")
    }
    try:
        yield
    finally:
        for key in list(sys.modules):
            if key == "shared" or key.startswith("shared."):
                sys.modules.pop(key, None)
        sys.modules.update(saved_shared)


def plugin_root() -> Path:
    root = paths.find_harness_root()
    assert root is not None, "tests must run inside the pact-harness checkout"
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    assert candidate is not None and candidate.is_dir(), (
        "vendored pact-plugin submodule must be checked out"
    )
    return candidate


def _base_frame(hook_event: str, **extra: Any) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "hookEventName": hook_event,
        "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
        "workspacePaths": ["/workspace/repo"],
        "transcriptPath": "/workspace/repo/.gemini/antigravity/transcript.jsonl",
        "cwd": "/workspace/repo",
    }
    frame.update(extra)
    return frame


# ─── Adapter ABI, capabilities, registry, imports ────────────────────────────


def test_adapter_protocol_and_honest_t2_capabilities() -> None:
    adapter = AntigravityAdapter()
    assert isinstance(adapter, PlatformAdapter)
    assert adapter.id == "antigravity"
    assert LEAD_AGENT_TYPE == "pact-orchestrator"
    assert adapter.capabilities.tier is Tier.T2

    expected = frozenset(
        {
            Capability.EVENT_SESSION_START,
            Capability.EVENT_PROMPT_SUBMIT,
            Capability.EVENT_TOOL_PRE,
            Capability.EVENT_TOOL_POST,
            Capability.EVENT_TOOL_FAIL,
            Capability.EVENT_AGENT_SPAWN_PRE,
            Capability.EVENT_TURN_STOP,
            Capability.CONTROL_TOOL_VETO,
            Capability.CONTROL_TOOL_ASK,
            Capability.CONTROL_TURN_BLOCK,
            Capability.UI_CONTEXT_INJECT,
            Capability.UI_NOTIFY,
            Capability.NATIVE_MESSAGING,
            Capability.NATIVE_SKILLS,
            Capability.NATIVE_COMMANDS,
            Capability.NATIVE_SUBAGENTS_NAMED,
        }
    )
    assert adapter.capabilities.capabilities == expected

    forbidden = frozenset(
        {
            Capability.EVENT_SESSION_END,
            Capability.EVENT_AGENT_START,
            Capability.EVENT_AGENT_STOP,
            Capability.EVENT_AGENT_IDLE,
            Capability.EVENT_TASK_COMPLETED,
            Capability.EVENT_COMPACT_PRE,
            Capability.EVENT_COMPACT_POST,
            Capability.UI_COMPACT_INSTRUCTIONS,
            Capability.NATIVE_TASK_BOARD,
            Capability.NATIVE_TRANSCRIPT,
            Capability.NATIVE_INSTRUCTION_FILE,
            Capability.CONTROL_TOOL_CANCEL,
            Capability.CONTROL_TURN_STEER,
            Capability.CONTROL_SPAWN_INJECT,
        }
    )
    assert not (adapter.capabilities.capabilities & forbidden)


def test_emitted_and_unsupported_events_and_applicability() -> None:
    emitted_kinds = {item["kind"] for item in EMITTED_EVENTS}
    assert emitted_kinds == {
        "session.start",
        "prompt.submit",
        "tool.pre",
        "agent.spawn.pre",
        "tool.post",
        "tool.fail",
        "turn.stop",
    }
    unsupported_manifests = {item["manifest"] for item in UNSUPPORTED_EVENTS}
    assert unsupported_manifests == {
        "SessionEnd",
        "PreCompact",
        "PostCompact",
        "SubagentStart",
        "SubagentStop",
        "TaskCompleted",
        "TeammateIdle",
    }
    assert len(UNSUPPORTED_EVENTS) == 7
    assert {item["tool"] for item in UNSUPPORTED_TOOLS} == {"TaskCreate", "TaskUpdate"}
    assert all(item["capability"] == Capability.NATIVE_TASK_BOARD.value for item in UNSUPPORTED_TOOLS)
    assert CANONICAL_TOOL_NAMES == frozenset(ANTIGRAVITY_TOOLS.values()) | {"TaskStop"}

    rows = applicability_for(plugin_root(), AntigravityAdapter().capabilities)
    assert len(rows) == 29
    assert sum(1 for row in rows if row.applies is Applies.RUN) == 21
    assert sum(1 for row in rows if row.applies is Applies.DISABLE) == 8


def test_antigravity_modules_import_no_other_concrete_adapter() -> None:
    forbidden = {
        "pact_harness.adapters.dsh",
        "pact_harness.adapters.claude_code",
        "pact_harness.adapters.kimi_code",
        "pact_harness.adapters.portable",
        "dsh",
        "claude_code",
        "kimi_code",
        "portable",
    }
    for rel in ("adapters/antigravity.py", "adapters/antigravity_bridge.py"):
        path = PACKAGE_ROOT / rel
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden, f"{rel} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert mod not in forbidden, f"{rel} imports from {mod}"
                for alias in node.names:
                    assert alias.name not in {"dsh", "claude_code", "kimi_code", "portable"}


def test_registry_wiring_and_detection_precedence() -> None:
    assert "antigravity" in available_adapters()
    assert ADAPTER_ALIASES == {"generic": "mcp"}
    adapter = get_adapter("antigravity")
    assert isinstance(adapter, AntigravityAdapter)
    assert adapter.id == "antigravity"

    # Explicit PACT_ADAPTER > DSH > KIMI_PLUGIN_ROOT > CLAUDE_PLUGIN_ROOT > ANTIGRAVITY_PLUGIN_ROOT > ambient Antigravity > mcp
    assert detect_adapter({"PACT_ADAPTER": "antigravity", "DSH_SESSION_ID": "x"}) == "antigravity"
    assert detect_adapter({"DSH_SESSION_ID": "x", "ANTIGRAVITY_SESSION_ID": "y"}) == "dsh"
    assert detect_adapter({"DSH_PROFILE": "pact", "ANTIGRAVITY_APP_DATA_DIR": "/a"}) == "dsh"
    assert detect_adapter({"KIMI_PLUGIN_ROOT": "/k", "CLAUDE_PLUGIN_ROOT": "/c"}) == "kimi-code"
    assert detect_adapter({"ANTIGRAVITY_APP_DATA_DIR": "/a", "CLAUDE_PLUGIN_ROOT": "/p"}) == "claude-code"
    assert detect_adapter({"ANTIGRAVITY_SESSION_ID": "s", "CLAUDE_PLUGIN_ROOT": "/p"}) == "claude-code"
    assert detect_adapter({"ANTIGRAVITY_PLUGIN_ROOT": "/ag"}) == "antigravity"
    assert detect_adapter({"CLAUDE_PLUGIN_ROOT": "/p", "ANTIGRAVITY_PLUGIN_ROOT": "/ag"}) == "claude-code"
    assert detect_adapter({"ANTIGRAVITY_APP_DATA_DIR": "/a"}) == "antigravity"
    assert detect_adapter({"AGY_SESSION_ID": "s"}) == "antigravity"
    assert detect_adapter({"CLAUDE_PLUGIN_ROOT": "/p"}) == "claude-code"
    assert detect_adapter({}) == "mcp"


def test_playbook_compile_antigravity_zero_warnings() -> None:
    playbook = compile_playbook(plugin_root(), platform="antigravity")
    assert playbook.warnings == ()
    assert "run_command" in playbook.platform_notes
    assert "invoke_subagent" in playbook.platform_notes
    assert "ToolSearch" in playbook.platform_notes
    assert "Tier T2" in playbook.platform_notes
    by_pattern = {d.pattern: d.expected_count for d in declarations_for("antigravity")}
    assert by_pattern == {"ToolSearch": 15, "python3": 135}


def test_legacy_stdin_and_hook_env_match_abi_spec(tmp_path: Path) -> None:
    adapter = AntigravityAdapter()
    dsh = DshAdapter()
    event = EventV1(
        id="evt-1",
        kind="tool.pre",
        at="2026-12-09T00:00:00Z",
        adapter="antigravity",
        session=SessionRef(
            id="sess-1",
            cwd="/workspace/repo/sub",
            project_dir="/workspace/repo",
            transcript_path="/tmp/t.jsonl",
        ),
        actor=ActorRef(role="lead", name="lead", id="lead-1", type="pact-orchestrator"),
        tool=ToolRef(
            canonical="Bash",
            native="run_command",
            input={"CommandLine": "git status", "command": "git status"},
            call_id="toolu_01",
        ),
    )
    frame = adapter.legacy_stdin(event)
    assert frame.source == "antigravity-synthesized"
    assert frame.data == dsh.legacy_stdin(event).data

    ctx = AdapterContext(
        plugin_root=plugin_root(),
        state_root=tmp_path / "state",
        python=sys.executable,
        harness_pid=9999,
        base_env={"HOME": str(tmp_path), "CLAUDE_ENV_FILE": "/drop/me"},
    )
    produced = adapter.hook_env(event, ctx)
    expected = build_hook_env(
        state_root=ctx.state_root,
        plugin_root=ctx.plugin_root,
        session_id=event.session.id,
        project_dir=event.session.project_dir or event.session.cwd,
        harness_pid=ctx.harness_pid,
        base_env=ctx.base_env,
    )
    assert dict(produced.values) == dict(expected.values)
    assert produced.suppressed == ("CLAUDE_ENV_FILE", "CLAUDE_CODE_TASK_LIST_ID")
    assert "CLAUDE_ENV_FILE" not in produced.values
    assert adapter.render([Directive.allow()], event) == [Directive.allow()]


# ─── Tool / argument mapping, session ID, role & event normalization ─────────


@pytest.mark.parametrize(
    ("native", "raw_args", "expected_canonical", "expected_subset"),
    [
        ("run_command", {"CommandLine": "pytest -q"}, "Bash", {"command": "pytest -q"}),
        ("send_command_input", {"Input": "y\n"}, "Bash", {"command": "y\n"}),
        ("manage_task", {"Action": "send_input", "Input": "git status\n"}, "Bash", {"command": "git status\n"}),
        ("manage_task", {"action": "send_input", "input": "git status\n"}, "Bash", {"command": "git status\n"}),
        ("manage_task", {"Action": "list"}, "manage_task", {"Action": "list"}),
        ("manage_task", {"Action": "status", "TaskId": "t1"}, "manage_task", {"Action": "status"}),
        ("read_file", {"Path": "/a/b.py"}, "Read", {"file_path": "/a/b.py"}),
        ("view_file", {"AbsolutePath": "/a/b.py"}, "Read", {"file_path": "/a/b.py"}),
        ("write_file", {"Path": "/a/b.py", "Content": "x=1"}, "Write", {"file_path": "/a/b.py", "content": "x=1"}),
        ("write_to_file", {"TargetFile": "/a/b.py", "CodeContent": "x=1"}, "Write", {"file_path": "/a/b.py", "content": "x=1"}),
        (
            "edit_file",
            {"Path": "/a/b.py", "Target": "a", "Replacement": "b"},
            "Edit",
            {"file_path": "/a/b.py", "old_string": "a", "new_string": "b", "replace_all": True},
        ),
        (
            "edit_file",
            {
                "Path": "/a/b.py",
                "Edits": [
                    {"Target": "x", "Replacement": "y"},
                    {"Target": "z", "Replacement": "w"},
                ],
            },
            "Edit",
            {"file_path": "/a/b.py", "old_string": "x", "new_string": "y", "replace_all": True},
        ),
        (
            "replace_file_content",
            {"TargetFile": "/a/b.py", "TargetContent": "a", "ReplacementContent": "b", "AllowMultiple": True},
            "Edit",
            {"file_path": "/a/b.py", "old_string": "a", "new_string": "b", "replace_all": True},
        ),
        (
            "multi_replace_file_content",
            {"TargetFile": "/a/b.py", "ReplacementChunks": [{"TargetContent": "old", "ReplacementContent": "new"}]},
            "Edit",
            {"file_path": "/a/b.py", "old_string": "old", "new_string": "new"},
        ),
        (
            "multi_replace_file_content",
            {
                "TargetFile": "/a/b.py",
                "ReplacementChunks": [
                    {"TargetContent": "a", "ReplacementContent": "b", "AllowMultiple": False},
                    {"TargetContent": "c", "ReplacementContent": "d", "AllowMultiple": True},
                ],
            },
            "Edit",
            {"file_path": "/a/b.py", "old_string": "a", "new_string": "b", "replace_all": False},
        ),
        ("define_subagent", {"TypeName": "pact-coder", "Role": "coder", "Prompt": "go"}, "define_subagent", {"TypeName": "pact-coder", "Role": "coder", "Prompt": "go"}),
        ("find_by_name", {"Pattern": "*.py", "SearchDirectory": "/src"}, "Glob", {"pattern": "*.py", "path": "/src"}),
        ("list_dir", {"DirectoryPath": "/src"}, "Glob", {"path": "/src"}),
        ("grep_search", {"Query": "TODO", "SearchPath": "/src"}, "Grep", {"pattern": "TODO", "path": "/src"}),
        ("search_web", {"query": "pact harness"}, "WebSearch", {"query": "pact harness"}),
        ("google_search", {"queries": ["pact", "antigravity"]}, "WebSearch", {"query": "pact antigravity"}),
        ("read_url_content", {"Url": "https://example.com"}, "WebFetch", {"url": "https://example.com"}),
        ("send_message", {"Recipient": "coder", "Message": "hi"}, "SendMessage", {"to": "coder", "recipient": "coder", "message": "hi"}),
        ("ask_question", {"questions": [{"question": "ok?"}]}, "AskUserQuestion", {"questions": [{"question": "ok?"}]}),
        ("lookup_skill", {"skill_name": "pact-test"}, "Skill", {"skill": "pact-test"}),
        ("lookup_skills", {"skill_names": ["pact-a", "pact-b"]}, "Skill", {"skill": "pact-a"}),
        ("custom_mcp_tool", {"foo": "bar"}, "custom_mcp_tool", {"foo": "bar"}),
    ],
)
def test_tool_and_argument_mapping_preserves_native_without_mutating(
    native: str,
    raw_args: dict[str, Any],
    expected_canonical: str,
    expected_subset: dict[str, Any],
) -> None:
    original_snapshot = json.loads(json.dumps(raw_args))
    canonical = canonicalize_tool(native, raw_args)
    assert canonical == expected_canonical

    normalized = normalize_tool_arguments(native, raw_args, canonical)
    # Caller dict never mutated
    assert raw_args == original_snapshot
    # Native keys preserved alongside canonical keys
    for k, v in original_snapshot.items():
        assert normalized[k] == v
    for k, v in expected_subset.items():
        assert normalized[k] == v


def test_conversation_id_path_prefix_stripping() -> None:
    uuid_a = "c1c4a7bf-8247-4aa7-aa39-d62d7a24d9bf"
    uuid_b = "d2d5b8cf-9358-5bb8-bb4a-e73e8b35ea0c"
    remote_a = f"v1/default/jetski_remote_agents_3p_devbox/{uuid_a}"
    remote_b = f"v1/default/jetski_remote_agents_3p_devbox/{uuid_b}"
    sid_a = sanitize_session_id(remote_a)
    sid_b = sanitize_session_id(remote_b)
    assert sid_a == uuid_a
    assert sid_b == uuid_b
    assert sid_a != sid_b
    assert len(sid_a) <= 64
    assert sanitize_session_id(f"v1/default/{uuid_a}/") == uuid_a
    assert sanitize_session_id("") == "session"
    assert sanitize_session_id("///") == "session"
    assert sanitize_session_id("-starts-with-dash").startswith("x")


def test_normalize_session_paths_roles_and_passthrough() -> None:
    adapter = AntigravityAdapter()

    # cwd fallback to workspacePaths[0], project_dir uses workspacePaths[0]
    ev = adapter.normalize(
        {
            "hookEventName": "SessionStart",
            "conversationId": "v1/default/org/abc-123",
            "workspacePaths": ["/ws/root"],
            "cwd": "",
            "transcriptPath": "/ws/transcript.jsonl",
        }
    )
    assert ev.kind == "session.start"
    assert ev.session.id == "abc-123"
    assert ev.session.cwd == "/ws/root"
    assert ev.session.project_dir == "/ws/root"
    assert ev.session.transcript_path == "/ws/transcript.jsonl"
    assert ev.payload == {"source": "startup"}
    assert ev.actor.role == "unknown"

    # Explicit cwd under workspacePaths[0]
    ev2 = adapter.normalize(_base_frame("SessionStart", cwd="/ws/root/sub", workspacePaths=["/ws/root"]))
    assert ev2.session.cwd == "/ws/root/sub"
    assert ev2.session.project_dir == "/ws/root"

    # Role resolution precedence
    assert adapter.normalize(_base_frame("SessionStart", parentConversationId="p1"), default_role="lead").actor.role == "teammate"
    lead_a = adapter.normalize(_base_frame("SessionStart", agentType="pact-orchestrator"))
    assert lead_a.actor.role == "lead" and lead_a.actor.type == "pact-orchestrator"
    lead_b = adapter.normalize(_base_frame("SessionStart", agentType="PACT:pact-orchestrator"))
    assert lead_b.actor.role == "lead" and lead_b.actor.type == "pact-orchestrator"
    lead_c = adapter.normalize(_base_frame("SessionStart", role="lead"))
    assert lead_c.actor.role == "lead" and lead_c.actor.type == "pact-orchestrator"
    mate_a = adapter.normalize(_base_frame("SessionStart", agentType="pact-coder"))
    assert mate_a.actor.role == "teammate" and mate_a.actor.type == "pact-coder"
    mate_b = adapter.normalize(_base_frame("SessionStart", role="teammate"))
    assert mate_b.actor.role == "teammate"
    def_lead = adapter.normalize(_base_frame("SessionStart"), default_role="lead")
    assert def_lead.actor.role == "lead" and def_lead.actor.type == "pact-orchestrator"

    # Already-normalized pact.event.v1 dict passthrough
    as_dict = ev.to_dict()
    roundtripped = adapter.normalize(as_dict)
    assert roundtripped == ev
    assert normalize_events(as_dict) == [ev]


def test_preinvocation_and_posttooluse_and_stop_normalization() -> None:
    adapter = AntigravityAdapter()

    # PreInvocation invocationNum == 0 and omitted
    ev0 = adapter.normalize(_base_frame("PreInvocation", invocationNum=0, lastUserInput="Fix bug"))
    assert ev0.kind == "prompt.submit"
    assert ev0.payload == {"prompt": "Fix bug"}
    ev_omitted = adapter.normalize(_base_frame("PreInvocation", lastUserInput="Hi"))
    assert ev_omitted.kind == "prompt.submit"

    # PreInvocation invocationNum > 0
    with pytest.raises(ValueError, match="invocationNum=1"):
        adapter.normalize(_base_frame("PreInvocation", invocationNum=1, lastUserInput="Fix bug"))
    assert normalize_events(_base_frame("PreInvocation", invocationNum=1, lastUserInput="Fix bug")) == []

    # PostToolUse without error -> tool.post with result=None
    post_ok = adapter.normalize(
        _base_frame(
            "PostToolUse",
            toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}},
        )
    )
    assert post_ok.kind == "tool.post"
    assert post_ok.tool is not None
    assert post_ok.tool.canonical == "Bash"
    assert post_ok.tool.result is None
    assert post_ok.tool.error is None

    # PostToolUse with error -> tool.fail
    post_err = adapter.normalize(
        _base_frame(
            "PostToolUse",
            error="exit status 1",
            toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "false"}},
        )
    )
    assert post_err.kind == "tool.fail"
    assert post_err.tool is not None
    assert post_err.tool.error == {"message": "exit status 1"}
    assert post_err.tool.result is None

    # Stop -> turn.stop
    stop_ev = adapter.normalize(
        _base_frame(
            "Stop",
            continuationActive=True,
            terminationReason="NO_TOOL_CALL",
            fullyIdle=True,
        )
    )
    assert stop_ev.kind == "turn.stop"
    assert stop_ev.payload["stop_hook_active"] is True
    assert stop_ev.raw["terminationReason"] == "NO_TOOL_CALL"
    assert stop_ev.raw["fullyIdle"] is True


def test_invoke_subagent_single_and_multi_subagents() -> None:
    adapter = AntigravityAdapter()
    frame = _base_frame(
        "PreToolUse",
        toolCall={
            "id": "toolu_sub",
            "name": "invoke_subagent",
            "args": {
                "Subagents": [
                    {"TypeName": "pact-coder", "Role": "coder", "Prompt": "Build feature"},
                    {"TypeName": "pact-tester", "Role": "tester", "Prompt": "Test feature"},
                ]
            },
        },
    )

    single = adapter.normalize(frame, default_role="lead")
    assert single.kind == "agent.spawn.pre"
    assert single.tool is None
    assert single.payload == {
        "subagent_type": "pact-coder",
        "name": "coder",
        "description": "coder",
        "prompt": "Build feature",
    }

    many = normalize_events(frame, default_role="lead")
    assert len(many) == 2
    assert many[0].kind == "agent.spawn.pre"
    assert many[1].kind == "agent.spawn.pre"
    assert many[0].id != many[1].id
    assert many[0].payload["subagent_type"] == "pact-coder"
    assert many[0].payload["name"] == "coder"
    assert many[1].payload["subagent_type"] == "pact-tester"
    assert many[1].payload["name"] == "tester"

    # legacy_stdin renders canonical Agent call
    stdin_obj = json.loads(adapter.legacy_stdin(many[1]).data.decode("utf-8"))
    assert stdin_obj["hook_event_name"] == "PreToolUse"
    assert stdin_obj["tool_name"] == "Agent"
    assert stdin_obj["tool_input"]["subagent_type"] == "pact-tester"
    assert stdin_obj["tool_input"]["name"] == "tester"
    assert stdin_obj["tool_input"]["prompt"] == "Test feature"

    # PostToolUse on multi-subagent invoke_subagent emits one tool.post per spec
    post_frame = _base_frame(
        "PostToolUse",
        toolCall={
            "id": "toolu_sub",
            "name": "invoke_subagent",
            "args": {
                "Subagents": [
                    {"TypeName": "pact-coder", "Role": "coder", "Prompt": "Build feature"},
                    {"TypeName": "pact-tester", "Role": "tester", "Prompt": "Test feature"},
                ]
            },
        },
    )
    post_many = normalize_events(post_frame, default_role="lead")
    assert len(post_many) == 2
    assert [ev.kind for ev in post_many] == ["tool.post", "tool.post"]
    assert post_many[0].id != post_many[1].id
    assert post_many[0].tool is not None and post_many[1].tool is not None
    assert post_many[0].tool.canonical == "Agent"
    assert post_many[1].tool.canonical == "Agent"
    assert post_many[0].tool.input["subagent_type"] == "pact-coder"
    assert post_many[0].tool.input["name"] == "coder"
    assert post_many[1].tool.input["subagent_type"] == "pact-tester"
    assert post_many[1].tool.input["name"] == "tester"

    # PostToolUse failure on multi-subagent invoke_subagent emits tool.fail per spec
    post_fail_many = normalize_events({**post_frame, "error": "spawn failed"}, default_role="lead")
    assert len(post_fail_many) == 2
    assert [ev.kind for ev in post_fail_many] == ["tool.fail", "tool.fail"]
    assert post_fail_many[1].tool is not None
    assert post_fail_many[1].tool.error == {"message": "spawn failed"}

    # pact-secretary with title-case Antigravity Role canonicalizes name="secretary"
    sec_frame = _base_frame(
        "PreToolUse",
        toolCall={
            "id": "toolu_sec",
            "name": "invoke_subagent",
            "args": {
                "TypeName": "pact-secretary",
                "Role": "Session Secretary",
                "Prompt": "Deliver session briefing",
            },
        },
    )
    sec_ev = adapter.normalize(sec_frame, default_role="lead")
    assert sec_ev.payload["subagent_type"] == "pact-secretary"
    assert sec_ev.payload["name"] == "secretary"
    assert sec_ev.payload["description"] == "Session Secretary"


# ─── Bridge: mode table, strict protojson, pending queue, symlinks, activation ─


def test_mode_resolution_table_matches_dsh_decisions() -> None:
    # Default shadow + enforce_gates=("git_commit_check",)
    default_cfg = BridgeConfig()
    assert default_cfg.mode == DEFAULT_MODE == "shadow"
    assert default_cfg.enforce_gates == DEFAULT_ENFORCE_GATES == ("git_commit_check",)
    assert mode_of("git_commit_check", default_cfg) == "enforce"
    assert mode_of("merge_guard_pre", default_cfg) == "shadow"
    assert mode_of("pact-harness", default_cfg) == "enforce"
    assert any_gate_enforced(default_cfg) is True

    # Shadow with empty enforce_gates
    pure_shadow = BridgeConfig(mode="shadow", enforce_gates=())
    assert mode_of("git_commit_check", pure_shadow) == "shadow"
    assert mode_of("pact-harness", pure_shadow) == "shadow"
    assert any_gate_enforced(pure_shadow) is False

    # Off mode short-circuits BOTH enforce_gates AND explicit per-gate overrides (F-15 / FIX 3)
    off_cfg = BridgeConfig(mode="off", enforce_gates=("git_commit_check",))
    assert mode_of("git_commit_check", off_cfg) == "off"
    assert mode_of("pact-harness", off_cfg) == "off"
    assert any_gate_enforced(off_cfg) is False

    off_with_override = BridgeConfig(
        mode="off",
        enforce_gates=("git_commit_check",),
        gates={"merge_guard_pre": "enforce", "git_commit_check": "enforce"},
    )
    assert mode_of("merge_guard_pre", off_with_override) == "off"
    assert mode_of("git_commit_check", off_with_override) == "off"
    assert mode_of("pact-harness", off_with_override) == "off"
    assert any_gate_enforced(off_with_override) is False
    assert should_enforce("pact-harness", off_with_override) is False
    assert should_enforce("merge_guard_pre", off_with_override) is False

    # Explicit gates[rule] overrides both shadow enforce_gates and global enforce
    demoted = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"git_commit_check": "shadow"},
    )
    assert mode_of("git_commit_check", demoted) == "shadow"
    assert any_gate_enforced(demoted) is False

    enforce_with_off = BridgeConfig(
        mode="enforce",
        gates={"worktree_guard": "off", "merge_guard_pre": "shadow"},
    )
    assert mode_of("worktree_guard", enforce_with_off) == "off"
    assert mode_of("merge_guard_pre", enforce_with_off) == "shadow"
    assert mode_of("git_commit_check", enforce_with_off) == "enforce"


def test_strict_protojson_output_keys_for_all_five_events(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    cfg = BridgeConfig(mode="enforce", default_role="lead", state_root=state_root)

    # 0. Default BridgeConfig has default_role="unknown": untyped SessionStart
    # stays quiet ({}), writes activation, and skips evaluator & team mirror.
    default_unknown_cfg = BridgeConfig(mode="enforce", state_root=tmp_path / "state-unk")
    assert default_unknown_cfg.default_role == DEFAULT_ROLE == "unknown"
    unk_calls: list[EventV1] = []
    unk_ss = handle_hook_payload(
        _base_frame("SessionStart"),
        default_unknown_cfg,
        evaluator=lambda e: (unk_calls.append(e) or [Directive.inject("should not run", target="user", source="pact")]),
    )
    assert unk_ss == {}
    assert unk_calls == []
    assert (tmp_path / "state-unk" / "pact-harness" / ACTIVATION_FILENAME).is_file()
    assert not (tmp_path / "state-unk" / "teams").exists()

    # 1. SessionStart (lead): only {} or {"injectSteps": [...]}
    ss_empty = handle_hook_payload(
        _base_frame("SessionStart"), cfg, evaluator=lambda _e: [Directive.silent()]
    )
    assert ss_empty == {}
    ss_out = handle_hook_payload(
        _base_frame("SessionStart"),
        cfg,
        evaluator=lambda _e: [
            Directive.inject("ctx text", target="user", source="pact"),
            Directive.notify("notice text", level="warning"),
        ],
    )
    assert set(ss_out.keys()) == {"injectSteps"}
    assert ss_out["injectSteps"] == [
        {"systemMessage": {"systemMessage": "ctx text"}},
        {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "notice text"}}},
    ]

    # 2. PreInvocation: {} / {"injectSteps"} / {"injectSteps", "terminationBehavior"}
    pi_empty = handle_hook_payload(
        _base_frame("PreInvocation", invocationNum=0, lastUserInput="hi"),
        cfg,
        evaluator=lambda _e: [Directive.silent()],
    )
    assert pi_empty == {}

    pi_inject = handle_hook_payload(
        _base_frame("PreInvocation", invocationNum=0, lastUserInput="hi"),
        cfg,
        evaluator=lambda _e: [Directive.inject("remember", target="user", source="pact")],
    )
    assert set(pi_inject.keys()) == {"injectSteps"}
    assert "terminationBehavior" not in pi_inject

    pi_block = handle_hook_payload(
        _base_frame("PreInvocation", invocationNum=0, lastUserInput="hi"),
        cfg,
        evaluator=lambda _e: [Directive.deny("bootstrap required", rule="bootstrap_prompt_gate")],
    )
    assert set(pi_block.keys()) == {"injectSteps", "terminationBehavior"}
    assert pi_block["terminationBehavior"] == "terminate"
    assert {"errorMessage": {"userMessage": "bootstrap required"}} in pi_block["injectSteps"]

    # 3. PreToolUse: {"decision": "allow"|"deny"|"ask", optional "reason"}
    pre_frame = _base_frame(
        "PreToolUse",
        toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}},
    )
    pre_allow = handle_hook_payload(pre_frame, cfg, evaluator=lambda _e: [Directive.allow()])
    assert pre_allow == {"decision": "allow"}

    pre_deny = handle_hook_payload(
        pre_frame,
        cfg,
        evaluator=lambda _e: [Directive.deny("secret staged", rule="git_commit_check")],
    )
    assert set(pre_deny.keys()) == {"decision", "reason"}
    assert pre_deny == {"decision": "deny", "reason": "secret staged"}

    pre_ask = handle_hook_payload(
        pre_frame,
        cfg,
        evaluator=lambda _e: [Directive.ask("confirm?")],
    )
    assert set(pre_ask.keys()) == {"decision", "reason"}
    assert pre_ask == {"decision": "ask", "reason": "confirm?"}

    # G-47: shadowed deny BEFORE enforced deny must still deny
    shadow_cfg = BridgeConfig(
        mode="shadow", enforce_gates=("git_commit_check",), state_root=state_root
    )
    pre_multi = handle_hook_payload(
        pre_frame,
        shadow_cfg,
        evaluator=lambda _e: [
            Directive.deny("bootstrap not run", rule="bootstrap_gate"),
            Directive.deny("secret found", rule="git_commit_check"),
        ],
    )
    assert pre_multi == {"decision": "deny", "reason": "secret found"}

    # Shadowed deny -> allow + shadow log
    pre_shadow = handle_hook_payload(
        pre_frame,
        shadow_cfg,
        evaluator=lambda _e: [Directive.deny("force push", rule="merge_guard_pre")],
    )
    assert pre_shadow == {"decision": "allow"}
    shadow_log = state_root / "pact-harness" / SHADOW_LOG_FILENAME
    assert shadow_log.is_file()
    entries = [json.loads(line) for line in shadow_log.read_text(encoding="utf-8").splitlines()]
    assert any(e["gate"] == "merge_guard_pre" and e["reason"] == "force push" for e in entries)

    # 4. PostToolUse: ALWAYS {} (even with inject/notify directives)
    post_frame = _base_frame(
        "PostToolUse",
        toolCall={"id": "t1", "name": "edit_file", "args": {"Path": "/workspace/repo/a.py"}},
    )
    post_out = handle_hook_payload(
        post_frame,
        cfg,
        evaluator=lambda _e: [Directive.inject("post note", target="step", source="pact")],
    )
    assert post_out == {}

    # 5. Stop: {"decision": "continue", "reason": ...} or {"decision": "allow"}
    stop_frame = _base_frame("Stop", continuationActive=False, terminationReason="NO_TOOL_CALL")
    stop_continue = handle_hook_payload(
        stop_frame,
        cfg,
        evaluator=lambda _e: [Directive.block("bg job running", gate="stop_background_gate")],
    )
    assert set(stop_continue.keys()) == {"decision", "reason"}
    assert stop_continue == {"decision": "continue", "reason": "bg job running"}

    # Stop with continuationActive=True never loops
    stop_active = handle_hook_payload(
        _base_frame("Stop", continuationActive=True, terminationReason="NO_TOOL_CALL"),
        cfg,
        evaluator=lambda _e: [Directive.block("bg job running", gate="stop_background_gate")],
    )
    assert stop_active == {"decision": "allow"}

    # Stop shadowed block logs and returns {"decision": "allow"}
    stop_shadow = handle_hook_payload(
        stop_frame,
        shadow_cfg,
        evaluator=lambda _e: [Directive.block("bg job shadow", gate="stop_background_gate")],
    )
    assert stop_shadow == {"decision": "allow"}
    entries = [json.loads(line) for line in shadow_log.read_text(encoding="utf-8").splitlines()]
    assert any(e["gate"] == "stop_background_gate" and e["kind"] == "block" for e in entries)


def test_posttooluse_pending_queue_drains_on_preinvocation_and_refuses_symlinks(
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    cfg = BridgeConfig(mode="shadow", state_root=state_root)
    conv_id = "v1/default/devbox/11111111-2222-3333-4444-555555555555"

    # PostToolUse queues visible inject + notify steps
    post_out = handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            toolCall={"id": "t1", "name": "edit_file", "args": {"Path": "/workspace/repo/a.py"}},
        ),
        cfg,
        evaluator=lambda _e: [
            Directive.inject("step ctx", target="step", source="pact"),
            Directive.notify("step warn", level="warning"),
        ],
    )
    assert post_out == {}

    q_path = pending_queue_path(state_root, conv_id)
    assert q_path.name == f"{PENDING_PREFIX}11111111-2222-3333-4444-555555555555.jsonl"
    assert q_path.is_file()
    assert stat.S_IMODE(q_path.stat().st_mode) == 0o600

    # Follow-up PreInvocation (invocationNum == 1) drains queue WITHOUT calling evaluator
    eval_calls: list[EventV1] = []
    pi1 = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=conv_id, invocationNum=1),
        cfg,
        evaluator=lambda e: (eval_calls.append(e) or []),
    )
    assert eval_calls == []
    assert pi1 == {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "step ctx"}},
            {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "step warn"}}},
        ]
    }
    assert not q_path.exists()

    # Second PreInvocation returns {} (atomic drain happened once)
    pi2 = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=conv_id, invocationNum=2),
        cfg,
        evaluator=lambda e: (eval_calls.append(e) or []),
    )
    assert pi2 == {}

    # Symlink refusal on queue file
    victim = tmp_path / "victim.txt"
    victim.write_text("do-not-touch", encoding="utf-8")
    q_path.symlink_to(victim)
    with pytest.raises(UnsafeStatePathError):
        enqueue_pending_steps(state_root, conv_id, [{"systemMessage": {"systemMessage": "bad"}}])
    with pytest.raises(UnsafeStatePathError):
        drain_pending_steps(state_root, conv_id)
    assert victim.read_text(encoding="utf-8") == "do-not-touch"
    q_path.unlink()

    # Symlink refusal on state dir
    sym_state = tmp_path / "sym-state"
    sym_state.mkdir()
    victim_dir = tmp_path / "victim-dir"
    victim_dir.mkdir()
    (sym_state / "pact-harness").symlink_to(victim_dir)
    with pytest.raises(UnsafeStatePathError):
        enqueue_pending_steps(sym_state, conv_id, [{"systemMessage": {"systemMessage": "bad"}}])
    with pytest.raises(UnsafeStatePathError):
        drain_pending_steps(sym_state, conv_id)
    assert list(victim_dir.iterdir()) == []


def test_session_start_writes_activation_record(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"worktree_guard": "enforce"},
        default_role="lead",
        state_root=state_root,
    )
    out = handle_hook_payload(
        _base_frame("SessionStart"),
        cfg,
        evaluator=lambda _e: [Directive.silent()],
    )
    assert out == {}
    act_path = state_root / "pact-harness" / ACTIVATION_FILENAME
    assert act_path.is_file()
    assert stat.S_IMODE(act_path.stat().st_mode) == 0o600
    record = json.loads(act_path.read_text(encoding="utf-8"))
    assert record["schemaVersion"] == 1
    assert record["adapter"] == "antigravity"
    assert record["mode"] == "shadow"
    assert record["enforceGates"] == ["git_commit_check"]
    assert record["gates"] == {"worktree_guard": "enforce"}
    assert record["defaultRole"] == "lead"
    assert record["activatedAt"].endswith("Z")

    # Also test direct writer refuses symlink
    victim = tmp_path / "act-victim.json"
    victim.write_text("keep", encoding="utf-8")
    act_path.unlink()
    act_path.symlink_to(victim)
    with pytest.raises(UnsafeStatePathError):
        write_activation_record(state_root, cfg)
    assert victim.read_text(encoding="utf-8") == "keep"


def test_warm_worker_success_and_fail_closed_on_worker_error(tmp_path: Path) -> None:
    state_root = tmp_path / "state"
    # macOS TMPDIR paths under /private/var/folders/... can exceed the 104-byte
    # AF_UNIX sun_path limit, so host the test sockets under a short /tmp dir.
    with tempfile.TemporaryDirectory(prefix="pact-sock-", dir="/tmp") as sock_dir_str:
        sock_dir = Path(sock_dir_str)
        sock_ok = sock_dir / "ok.sock"

        # Mock warm worker returning a valid envelope with a deny
        envelope = EnvelopeV1(
            meta=EnvelopeMeta(hook="git_commit_check", event="tool.pre", adapter="antigravity", tier=Tier.T2),
            directives=(Directive.deny("mock warm deny", rule="git_commit_check"),),
        )

        def serve_once(sock_path: Path, response_obj: dict[str, Any]) -> threading.Thread:
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            os.chmod(sock_path, 0o600)
            srv.listen(1)
            Path(str(sock_path) + ".identity.json").write_text(
                json.dumps({"plugin_root": str(plugin_root().resolve())}),
                encoding="utf-8",
            )

            def run() -> None:
                try:
                    conn, _ = srv.accept()
                    with conn:
                        data = b""
                        while b"\n" not in data:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            data += chunk
                        conn.sendall((json.dumps(response_obj) + "\n").encode("utf-8"))
                finally:
                    srv.close()

            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            return thread

        t_ok = serve_once(sock_ok, {"type": "evaluate", "status": "ok", "envelope": envelope.to_dict()})
        cfg_ok = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            state_root=state_root,
            warm_socket=sock_ok,
        )
        pre_frame = _base_frame(
            "PreToolUse",
            toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        )
        res_ok = handle_hook_payload(pre_frame, cfg_ok)
        t_ok.join(timeout=5)
        assert res_ok == {"decision": "deny", "reason": "mock warm deny"}

        # Mock warm worker returning an error -> fail closed on PreToolUse when any gate enforced
        sock_err = sock_dir / "err.sock"
        t_err = serve_once(sock_err, {"type": "evaluate", "status": "error", "error": "worker crashed"})
        cfg_err = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            state_root=state_root,
            warm_socket=sock_err,
        )
        res_err = handle_hook_payload(pre_frame, cfg_err)
        t_err.join(timeout=5)
        assert res_err["decision"] == "deny"
        assert "PACT harness unavailable:" in res_err["reason"]
        assert "worker crashed" in res_err["reason"]

        # Same worker error via run_cli_hook exits 0 with strict deny JSON!
        sock_err2 = sock_dir / "err2.sock"
        t_err2 = serve_once(sock_err2, {"type": "evaluate", "status": "error", "error": "boom"})
        cfg_file = tmp_path / "pact-config.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "stateRoot": str(state_root),
                    "warmSocket": str(sock_err2),
                }
            ),
            encoding="utf-8",
        )
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()
        code = run_cli_hook(
            ["--config", str(cfg_file)],
            stdin=io.StringIO(json.dumps(pre_frame)),
            stdout=stdout_buf,
            stderr=stderr_buf,
        )
        t_err2.join(timeout=5)
        assert code == 0
        lines = stdout_buf.getvalue().splitlines()
        assert len(lines) == 1
        parsed = json.loads(lines[0])
        assert parsed["decision"] == "deny"
        assert "PACT harness unavailable:" in parsed["reason"]


def test_load_bridge_config_and_cli_hook_error_handling(tmp_path: Path) -> None:
    cfg_file = tmp_path / "pact-config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {"worktree_guard": "enforce"},
                "defaultRole": "unknown",
                "pluginRoot": str(plugin_root()),
                "stateRoot": str(tmp_path / "state"),
                "python": sys.executable,
            }
        ),
        encoding="utf-8",
    )
    loaded = load_bridge_config(cfg_file)
    assert loaded.mode == "shadow"
    assert loaded.enforce_gates == ("git_commit_check",)
    assert loaded.gates == {"worktree_guard": "enforce"}
    assert loaded.default_role == "unknown"
    assert loaded.plugin_root == plugin_root()

    # Corrupt config on PreToolUse -> fail closed with exit 0
    bad_cfg = tmp_path / "bad.json"
    bad_cfg.write_text("{not-json", encoding="utf-8")
    out = io.StringIO()
    err = io.StringIO()
    pre = _base_frame("PreToolUse", toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}})
    rc = run_cli_hook(["--config", str(bad_cfg)], stdin=io.StringIO(json.dumps(pre)), stdout=out, stderr=err)
    assert rc == 0
    assert json.loads(out.getvalue())["decision"] == "deny"

    # Malformed stdin -> {} and exit 0
    out2 = io.StringIO()
    err2 = io.StringIO()
    rc2 = run_cli_hook(["--config", str(cfg_file)], stdin=io.StringIO("{broken"), stdout=out2, stderr=err2)
    assert rc2 == 0
    assert json.loads(out2.getvalue()) == {}


# ─── Real vendored hook integration tests ────────────────────────────────────


def _init_git_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True, env=env)
    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo_dir, check=True, env=env)


def test_real_vendored_git_commit_check_blocks_staged_secret_via_run_command(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)

    # Stage a .env file with a secret
    (repo / ".env").write_text("OPENAI_API_KEY=sk-1234567890abcdef1234567890abcdef\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    frame = _base_frame(
        "PreToolUse",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "toolu_commit",
            "name": "run_command",
            "args": {"CommandLine": "git commit -m 'add env'"},
        },
    )
    out = io.StringIO()
    err = io.StringIO()
    rc = run_cli_hook(
        [
            "--plugin-root",
            str(plugin_root()),
            "--state-root",
            str(state_root),
            "--python",
            sys.executable,
        ],
        stdin=io.StringIO(json.dumps(frame)),
        stdout=out,
        stderr=err,
    )
    assert rc == 0
    decision = json.loads(out.getvalue())
    assert decision["decision"] == "deny"
    assert ".env" in decision["reason"] or "SACROSANCT" in decision["reason"]

    # Benign command is allowed
    benign = _base_frame(
        "PreToolUse",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "toolu_echo",
            "name": "run_command",
            "args": {"CommandLine": "echo ok"},
        },
    )
    assert handle_hook_payload(benign, cfg) == {"decision": "allow"}


def test_real_vendored_merge_guard_pre_force_push_shadow_vs_enforce(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)

    frame = _base_frame(
        "PreToolUse",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "toolu_push",
            "name": "run_command",
            "args": {"CommandLine": "git push --force origin main"},
        },
    )

    # Default shadow mode (only git_commit_check enforced): merge_guard_pre is shadowed
    shadow_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    assert handle_hook_payload(frame, shadow_cfg) == {"decision": "allow"}
    shadow_log = state_root / "pact-harness" / SHADOW_LOG_FILENAME
    assert shadow_log.is_file()
    logged = [json.loads(line) for line in shadow_log.read_text(encoding="utf-8").splitlines()]
    assert any(entry["gate"] == "merge_guard_pre" for entry in logged)

    # Explicit per-gate enforce denies
    enforce_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"merge_guard_pre": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    result = handle_hook_payload(frame, enforce_cfg)
    assert result["decision"] == "deny"
    assert result.get("reason")


@pytest.mark.parametrize(
    ("tool_name", "make_args"),
    [
        ("edit_file", lambda p: {"Path": p, "Target": "x", "Replacement": "y"}),
        (
            "replace_file_content",
            lambda p: {"TargetFile": p, "TargetContent": "x", "ReplacementContent": "y"},
        ),
        (
            "multi_replace_file_content",
            lambda p: {
                "TargetFile": p,
                "ReplacementChunks": [{"TargetContent": "x", "ReplacementContent": "y"}],
            },
        ),
        ("write_file", lambda p: {"Path": p, "Content": "x = 1\n"}),
        ("write_to_file", lambda p: {"TargetFile": p, "CodeContent": "x = 1\n"}),
    ],
)
def test_real_vendored_worktree_guard_blocks_all_edit_and_write_tools(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    make_args,
) -> None:
    repo = tmp_path / "repo"
    worktree = repo / ".worktrees" / "feat-a"
    (repo / "src").mkdir(parents=True)
    (worktree / "src").mkdir(parents=True)
    outside_file = str(repo / "src" / "app.py")
    inside_file = str(worktree / "src" / "app.py")
    state_root = tmp_path / "state"

    monkeypatch.setenv("PACT_WORKTREE_PATH", str(worktree))
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"worktree_guard": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )

    outside_frame = _base_frame(
        "PreToolUse",
        cwd=str(worktree),
        workspacePaths=[str(repo)],
        toolCall={"id": "t_out", "name": tool_name, "args": make_args(outside_file)},
    )
    denied = handle_hook_payload(outside_frame, cfg)
    assert denied["decision"] == "deny"
    assert "worktree" in denied["reason"].lower()

    inside_frame = _base_frame(
        "PreToolUse",
        cwd=str(worktree),
        workspacePaths=[str(repo)],
        toolCall={"id": "t_in", "name": tool_name, "args": make_args(inside_file)},
    )
    allowed = handle_hook_payload(inside_frame, cfg)
    assert allowed == {"decision": "allow"}


# ─── Dogfood defect regressions (#2 notify, #3 bootstrap mirror, #4 PreToolUse) ─


def test_directives_to_inject_steps_renders_notify_with_user_markdown_metadata() -> None:
    """F-21 / Probe A: inject renders model systemMessage; notify renders metadata.user_markdown."""
    steps = directives_to_inject_steps(
        [
            Directive.inject("session context", target="user", source="session_init"),
            Directive.notify("startup warning", level="warning"),
        ]
    )
    assert steps == [
        {"systemMessage": {"systemMessage": "session context"}},
        {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "startup warning"}}},
    ]
    assert set(steps[0]["systemMessage"].keys()) == {"systemMessage"}
    assert set(steps[1]["systemMessage"].keys()) == {"systemMessage", "metadata"}
    assert set(steps[1]["systemMessage"]["metadata"].keys()) == {"user_markdown"}


def test_pretooluse_ask_passthrough_in_shadow_off_override_and_enforce_and_queues_inject_notify(
    tmp_path: Path,
) -> None:
    """BLK-04: Directive.ask is interactive confirmation, never downgraded in shadow/off+override."""
    state_root = tmp_path / "state"
    conv_id = "conv-pretool-ask-queue"
    pre_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "git push"}},
    )

    # Shadow mode: Directive.ask still prompts the user (NOT downgraded to allow)
    # and PreToolUse inject/notify directives are queued to antigravity-pending-<session>.jsonl.
    shadow_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        state_root=state_root,
    )
    res_shadow = handle_hook_payload(
        pre_frame,
        shadow_cfg,
        evaluator=lambda _e: [
            Directive.inject("dispatch advisory", target="step", source="dispatch_gate"),
            Directive.notify("pretool notice", level="warning"),
            Directive.ask("confirm merge?"),
        ],
    )
    assert res_shadow == {"decision": "ask", "reason": "confirm merge?"}

    shadow_log = state_root / "pact-harness" / SHADOW_LOG_FILENAME
    assert not shadow_log.exists()

    # Queued PreToolUse inject + notify steps drain on the next PreInvocation
    pi_out = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=conv_id, invocationNum=1),
        shadow_cfg,
        evaluator=lambda _e: [],
    )
    assert pi_out == {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "dispatch advisory"}},
            {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "pretool notice"}}},
        ]
    }

    # mode="off" short-circuits even when per-gate overrides are configured (F-15)
    off_override_cfg = BridgeConfig(
        mode="off",
        enforce_gates=("git_commit_check",),
        gates={"git_commit_check": "enforce"},
        state_root=state_root,
    )
    off_override_calls: list[EventV1] = []
    res_off_override = handle_hook_payload(
        pre_frame,
        off_override_cfg,
        evaluator=lambda e: (off_override_calls.append(e) or [Directive.ask("must stay off")]),
    )
    assert res_off_override == {"decision": "allow"}
    assert off_override_calls == []

    # Pure mode="off" (no overrides) suppresses evaluation completely and allows
    pure_off_cfg = BridgeConfig(mode="off", enforce_gates=(), state_root=state_root)
    off_calls: list[EventV1] = []
    res_pure_off = handle_hook_payload(
        pre_frame,
        pure_off_cfg,
        evaluator=lambda e: (off_calls.append(e) or [Directive.ask("should not fire")]),
    )
    assert res_pure_off == {"decision": "allow"}
    assert off_calls == []

    # Enforce mode: ask prompts the user AND still queues any accompanying inject advisory
    enforce_cfg = BridgeConfig(
        mode="enforce",
        state_root=state_root,
    )
    res_enforced_ask = handle_hook_payload(
        pre_frame,
        enforce_cfg,
        evaluator=lambda _e: [
            Directive.inject("enforced advisory", target="step", source="pact"),
            Directive.ask("approve push?"),
        ],
    )
    assert res_enforced_ask == {"decision": "ask", "reason": "approve push?"}
    pi_out2 = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=conv_id, invocationNum=1),
        enforce_cfg,
        evaluator=lambda _e: [],
    )
    assert pi_out2 == {
        "injectSteps": [{"systemMessage": {"systemMessage": "enforced advisory"}}]
    }


def test_real_vendored_bootstrap_lifecycle_unstucks_bootstrap_complete_marker(
    tmp_path: Path,
) -> None:
    """End-to-end regression for the bootstrap-complete deadlock.

    Proves that:
      1. SessionStart runs session_init.py and mirrors teams/{team}/config.json
         with team-lead only (no secretary yet) and emits no metadata.user_markdown.
      2. Pre-bootstrap PreToolUse(edit_file) is DENIED when bootstrap_gate is enforced,
         while PreToolUse(invoke_subagent pact-secretary) is ALLOWED via the carve-out.
      3. PostToolUse(invoke_subagent pact-secretary) mirrors `secretary` into
         teams/{team}/config.json + inboxes/secretary.json BEFORE unmodified
         bootstrap_marker_writer.py runs, stamping a valid bootstrap-complete marker.
      4. Post-bootstrap PreToolUse(edit_file) is ALLOWED with bootstrap_gate enforced
         and subsequent PreInvocation turns emit NO bootstrap reminder spam.
    """
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    conv_id = "ab12cd34-5678-49ab-cdef-0123456789ab"

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )

    # 1. SessionStart -> session_init runs + team mirror created (lead only)
    ss_out = handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    for step in ss_out.get("injectSteps", []):
        if "systemMessage" in step and "metadata" in step["systemMessage"]:
            assert set(step["systemMessage"]["metadata"].keys()) == {"user_markdown"}

    team_name = resolve_session_team_name(state_root, conv_id, str(repo))
    assert team_name == team_name_for_session(conv_id) == "session-ab12cd34"
    team_cfg_path = state_root / "teams" / team_name / "config.json"
    assert team_cfg_path.is_file()
    assert stat.S_IMODE(team_cfg_path.stat().st_mode) == 0o600
    initial_team = json.loads(team_cfg_path.read_text(encoding="utf-8"))
    assert [m["name"] for m in initial_team["members"]] == ["team-lead"]

    session_dir = state_root / "pact-sessions" / "repo" / conv_id
    marker_path = session_dir / "bootstrap-complete"
    assert not marker_path.exists()

    # 2. Pre-bootstrap PreInvocation injects the bootstrap prompt reminder
    pre_inv_before = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=conv_id,
            invocationNum=0,
            lastUserInput="Hello",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    before_text = "\n".join(
        step.get("systemMessage", {}).get("systemMessage", "")
        for step in pre_inv_before.get("injectSteps", [])
    )
    assert "bootstrap" in before_text.lower()

    # 3. Pre-bootstrap edit_file is DENIED by enforced bootstrap_gate
    edit_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "toolu_edit_1",
            "name": "edit_file",
            "args": {"Path": str(repo / "README.md"), "Target": "hello", "Replacement": "hi"},
        },
    )
    pre_edit_denied = handle_hook_payload(edit_frame, cfg)
    assert pre_edit_denied["decision"] == "deny"
    assert "bootstrap" in pre_edit_denied["reason"].lower()

    # 4. Canonical secretary spawn via invoke_subagent is ALLOWED by bootstrap_gate carve-out
    sec_tool_call = {
        "id": "toolu_sec_1",
        "name": "invoke_subagent",
        "args": {
            "TypeName": "pact-secretary",
            "Role": "Session Secretary",
            "Prompt": "Deliver session briefing.",
        },
    }
    pre_sec = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall=sec_tool_call,
        ),
        cfg,
    )
    assert pre_sec == {"decision": "allow"}

    # Failed PostToolUse(invoke_subagent) must NOT mirror secretary or stamp marker
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            error="subagent launch failed",
            toolCall=sec_tool_call,
        ),
        cfg,
    )
    assert not marker_path.exists()
    assert not (state_root / "teams" / team_name / "inboxes" / "secretary.json").exists()

    # 5. Successful PostToolUse(invoke_subagent) mirrors secretary AND stamps bootstrap-complete!
    post_sec = handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall=sec_tool_call,
        ),
        cfg,
    )
    assert post_sec == {}

    updated_team = json.loads(team_cfg_path.read_text(encoding="utf-8"))
    assert "secretary" in [m["name"] for m in updated_team["members"]]
    sec_inbox = state_root / "teams" / team_name / "inboxes" / "secretary.json"
    assert sec_inbox.is_file()
    assert stat.S_IMODE(sec_inbox.stat().st_mode) == 0o600
    assert marker_path.is_file(), "bootstrap_marker_writer.py should stamp bootstrap-complete"

    # 6. Post-bootstrap edit_file is now ALLOWED even with bootstrap_gate enforced!
    pre_edit_allowed = handle_hook_payload(edit_frame, cfg)
    assert pre_edit_allowed == {"decision": "allow"}

    # 7. Next PreInvocation turn no longer spams the bootstrap reminder!
    pre_inv_after = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=conv_id,
            invocationNum=0,
            lastUserInput="Proceed with implementation",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    after_text = "\n".join(
        step.get("systemMessage", {}).get("systemMessage", "")
        for step in pre_inv_after.get("injectSteps", [])
    )
    assert "PACT:bootstrap" not in after_text


def test_team_mirror_refuses_symlinks_and_handles_multi_subagent_posttooluse(
    tmp_path: Path,
) -> None:
    state_root = tmp_path / "state"
    victim_dir = tmp_path / "victim"
    victim_dir.mkdir()
    state_root.mkdir()
    (state_root / "teams").symlink_to(victim_dir)

    with pytest.raises(UnsafeStatePathError):
        ensure_team(state_root, team_name="session-12345678", session_id="12345678", cwd="/repo")
    with pytest.raises(UnsafeStatePathError):
        record_team_member(
            state_root,
            team_name="session-12345678",
            session_id="12345678",
            cwd="/repo",
            name="secretary",
            agent_type="pact-secretary",
        )
    assert list(victim_dir.iterdir()) == []

    # Clean state: untyped unknown role does NOT mirror; lead role mirrors BOTH subagents
    clean_state = tmp_path / "clean-state"
    conv_id = "11223344-5566-7788-99aa-bbccddeeff00"
    post_multi = _base_frame(
        "PostToolUse",
        conversationId=conv_id,
        toolCall={
            "id": "toolu_multi",
            "name": "invoke_subagent",
            "args": {
                "Subagents": [
                    {"TypeName": "pact-preparer", "Role": "preparer", "Prompt": "Research"},
                    {"TypeName": "pact-secretary", "Role": "Session Secretary", "Prompt": "Brief"},
                ]
            },
        },
    )
    unknown_cfg = BridgeConfig(mode="shadow", state_root=clean_state)
    assert handle_hook_payload(post_multi, unknown_cfg, evaluator=lambda _e: []) == {}
    assert not (clean_state / "teams").exists()

    cfg = BridgeConfig(mode="shadow", default_role="lead", state_root=clean_state)
    assert handle_hook_payload(post_multi, cfg, evaluator=lambda _e: []) == {}
    team_cfg = json.loads(
        (clean_state / "teams" / "session-11223344" / "config.json").read_text(encoding="utf-8")
    )
    member_names = [m["name"] for m in team_cfg["members"]]
    assert "preparer" in member_names
    assert "secretary" in member_names
    assert (clean_state / "teams" / "session-11223344" / "inboxes" / "preparer.json").is_file()
    assert (clean_state / "teams" / "session-11223344" / "inboxes" / "secretary.json").is_file()


# ─── Wave 2 Remediation Regressions & Non-Mocked Seam-Integration Gate ──────


def test_multi_hunk_edit_expansion_and_real_pin_caps_gate_denial(tmp_path: Path) -> None:
    """BLK-05: multi-hunk edit_file / multi_replace_file_content expand per-hunk and cannot bypass pin_caps_gate."""
    # 1. Unit check: normalize_events expands multi-hunk PreToolUse into per-hunk tool.pre events
    ef_frame = _base_frame(
        "PreToolUse",
        toolCall={
            "id": "toolu_ef",
            "name": "edit_file",
            "args": {
                "Path": "/repo/.claude/CLAUDE.md",
                "Edits": [
                    {"Target": "alpha", "Replacement": "ALPHA"},
                    {"Target": "beta", "Replacement": "BETA"},
                ],
            },
        },
    )
    ef_events = normalize_events(ef_frame, default_role="lead")
    assert len(ef_events) == 2
    assert ef_events[0].id != ef_events[1].id
    assert [e.kind for e in ef_events] == ["tool.pre", "tool.pre"]
    assert ef_events[0].tool is not None and ef_events[1].tool is not None
    assert ef_events[0].tool.input["old_string"] == "alpha"
    assert ef_events[0].tool.input["new_string"] == "ALPHA"
    assert ef_events[0].tool.input["replace_all"] is True
    assert ef_events[1].tool.input["old_string"] == "beta"
    assert ef_events[1].tool.input["new_string"] == "BETA"
    assert ef_events[1].tool.input["replace_all"] is True

    mr_frame = _base_frame(
        "PreToolUse",
        toolCall={
            "id": "toolu_mr",
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": "/repo/.claude/CLAUDE.md",
                "ReplacementChunks": [
                    {"TargetContent": "one", "ReplacementContent": "ONE", "AllowMultiple": False},
                    {"TargetContent": "two", "ReplacementContent": "TWO", "AllowMultiple": True},
                ],
            },
        },
    )
    mr_events = normalize_events(mr_frame, default_role="lead")
    assert len(mr_events) == 2
    assert mr_events[0].id != mr_events[1].id
    assert mr_events[0].tool is not None and mr_events[1].tool is not None
    assert mr_events[0].tool.input["old_string"] == "one"
    assert mr_events[0].tool.input["replace_all"] is False
    assert mr_events[1].tool.input["old_string"] == "two"
    assert mr_events[1].tool.input["replace_all"] is True

    # 2. Real vendored pin_caps_gate.py seam test: benign hunk 1 + oversized pin in hunk 2 MUST deny
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    conv_id = "cc112233-4455-6677-8899-aabbccddeeff"

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    # Run real SessionStart so session_init.py scaffolds .claude/CLAUDE.md with canonical markers
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    assert claude_md.is_file()
    original = claude_md.read_text(encoding="utf-8")
    assert "## Pinned Context" in original

    # Prepend a benign user note outside PACT_MANAGED and insert a small valid pin anchor
    seed_pin = "<!-- pinned: 2026-12-01 -->\n### Anchor Pin\nSmall body.\n"
    seeded = "# Project Notes\nBenign note alpha.\n\n" + original.replace(
        "## Pinned Context\n", f"## Pinned Context\n\n{seed_pin}\n", 1
    )
    claude_md.write_text(seeded, encoding="utf-8")

    oversized_pin = (
        "<!-- pinned: 2026-12-09 -->\n"
        "### Oversized Pin\n"
        + ("x" * 1700)
        + "\n"
    )
    small_pin = "<!-- pinned: 2026-12-09 -->\n### Anchor Pin\nUpdated small body.\n"

    # Multi-hunk edit_file: hunk 0 benign, hunk 1 breaches 1500-char per-pin size cap
    denied_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "toolu_pin_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "Benign note alpha.", "Replacement": "Benign note beta."},
                        {"Target": seed_pin, "Replacement": oversized_pin},
                    ],
                },
            },
        ),
        cfg,
    )
    assert denied_ef["decision"] == "deny"
    assert "1500" in denied_ef["reason"] or "pin" in denied_ef["reason"].lower()

    # Multi-hunk multi_replace_file_content: chunk 0 benign, chunk 1 breaches cap
    denied_mr = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "toolu_pin_mr",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {"TargetContent": "Benign note alpha.", "ReplacementContent": "Benign note gamma."},
                        {"TargetContent": seed_pin, "ReplacementContent": oversized_pin},
                    ],
                },
            },
        ),
        cfg,
    )
    assert denied_mr["decision"] == "deny"
    assert "1500" in denied_mr["reason"] or "pin" in denied_mr["reason"].lower()

    # Negative control: multi-hunk edit within cap is ALLOWED
    allowed_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "toolu_pin_ok",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "Benign note alpha.", "Replacement": "Benign note delta."},
                        {"Target": seed_pin, "Replacement": small_pin},
                    ],
                },
            },
        ),
        cfg,
    )
    assert allowed_ef == {"decision": "allow"}


def test_real_enforce_mode_with_t2_shadow_overrides_full_lifecycle(tmp_path: Path) -> None:
    """BLK-02: mode='enforce' with dispatch_gate & merge_guard_pre shadowed completes full PACT lifecycle."""
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    conv_id = "e1e2e3e4-1111-4222-8333-444455556666"

    cfg = BridgeConfig(
        mode="enforce",
        enforce_gates=(),
        gates={"dispatch_gate": "shadow", "merge_guard_pre": "shadow"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )

    # 1. SessionStart initializes session & team mirror
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )

    # 2. Pre-bootstrap edit_file denied by enforced bootstrap_gate
    edit_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "toolu_edit",
            "name": "edit_file",
            "args": {"Path": str(repo / "README.md"), "Target": "hello", "Replacement": "world"},
        },
    )
    assert handle_hook_payload(edit_frame, cfg)["decision"] == "deny"

    # 3. /pact-bootstrap spawns pact-secretary and stamps bootstrap-complete
    sec_call = {
        "id": "toolu_sec",
        "name": "invoke_subagent",
        "args": {"TypeName": "pact-secretary", "Role": "Session Secretary", "Prompt": "Brief"},
    }
    assert (
        handle_hook_payload(
            _base_frame("PreToolUse", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)], toolCall=sec_call),
            cfg,
        )
        == {"decision": "allow"}
    )
    assert (
        handle_hook_payload(
            _base_frame("PostToolUse", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)], toolCall=sec_call),
            cfg,
        )
        == {}
    )

    # 4. Specialist spawn succeeds (dispatch_gate shadowed because T2 lacks TaskCreate)
    spec_call = {
        "id": "toolu_spec",
        "name": "invoke_subagent",
        "args": {
            "TypeName": "pact-backend-coder",
            "Role": "backend-coder",
            "Prompt": "Implement endpoint.",
        },
    }
    assert (
        handle_hook_payload(
            _base_frame("PreToolUse", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)], toolCall=spec_call),
            cfg,
        )
        == {"decision": "allow"}
    )
    shadow_log = state_root / "pact-harness" / SHADOW_LOG_FILENAME
    assert shadow_log.is_file()
    assert any(
        json.loads(line)["gate"] == "dispatch_gate"
        for line in shadow_log.read_text(encoding="utf-8").splitlines()
    )
    assert (
        handle_hook_payload(
            _base_frame("PostToolUse", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)], toolCall=spec_call),
            cfg,
        )
        == {}
    )

    # 5. Post-bootstrap edit_file is ALLOWED under enforce mode
    assert handle_hook_payload(edit_frame, cfg) == {"decision": "allow"}

    # 6. Staged .env git commit is still DENIED by enforced git_commit_check
    (repo / ".env").write_text("API_KEY=sk-1234567890abcdef1234567890abcdef\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)
    commit_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "toolu_commit",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m 'oops'"},
            },
        ),
        cfg,
    )
    assert commit_res["decision"] == "deny"
    assert ".env" in commit_res["reason"] or "SACROSANCT" in commit_res["reason"]


def test_non_mocked_warm_worker_seam_fallback_explicit_only_timeouts_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BLK-18: real spawn_worker seam, stale/missing fallback, explicit-only socket, timeouts & validation."""
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    (repo / ".env").write_text("SECRET=sk-1234567890abcdef1234567890abcdef\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True)

    commit_frame = _base_frame(
        "PreToolUse",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={"id": "toolu_c", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
    )
    benign_frame = _base_frame(
        "PreToolUse",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={"id": "toolu_b", "name": "run_command", "args": {"CommandLine": "echo ok"}},
    )

    with tempfile.TemporaryDirectory(prefix="pact-warm-", dir="/tmp") as sock_dir_str:
        sock_dir = Path(sock_dir_str)
        worker_sock = sock_dir / "worker.sock"

        # 1. Real spawn_worker blocks staged .env and allows echo ok
        worker = spawn_worker(
            python=sys.executable,
            plugin_root=plugin_root(),
            socket_path=worker_sock,
        )
        try:
            warm_cfg = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=state_root,
                warm_socket=worker.socket_path,
                python=sys.executable,
            )
            denied = handle_hook_payload(commit_frame, warm_cfg)
            assert denied["decision"] == "deny"
            assert ".env" in denied["reason"] or "SACROSANCT" in denied["reason"]
            assert handle_hook_payload(benign_frame, warm_cfg) == {"decision": "allow"}
            assert _validate_warm_socket(worker.socket_path) is True
        finally:
            worker.stop()

        # 2. Stale socket (dead AF_UNIX socket -> ECONNREFUSED / macOS errno 61) falls back to cold engine
        stale_sock = sock_dir / "stale.sock"
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dead.bind(str(stale_sock))
        os.chmod(stale_sock, 0o600)
        dead.close()
        assert stale_sock.exists()
        stale_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=state_root,
            warm_socket=stale_sock,
            python=sys.executable,
        )
        stale_res = handle_hook_payload(commit_frame, stale_cfg)
        assert stale_res["decision"] == "deny"

        # Missing socket (ENOENT) also falls back cleanly to cold engine
        missing_sock = sock_dir / "missing.sock"
        assert _validate_warm_socket(missing_sock) is False
        missing_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=state_root,
            warm_socket=missing_sock,
            python=sys.executable,
        )
        assert handle_hook_payload(commit_frame, missing_cfg)["decision"] == "deny"

        # macOS errno 61 and standard connect failure classifier (requires warm-worker prefix)
        assert _is_socket_connect_failure("warm worker unreachable: [Errno 61] Connection refused") is True
        assert _is_socket_connect_failure("warm worker unreachable: [Errno 111] Connection refused") is True
        assert _is_socket_connect_failure(f"warm worker unreachable: [Errno {errno.ENOENT}] No such file or directory") is True
        assert _is_socket_connect_failure("[Errno 61] Connection refused") is False
        assert _is_socket_connect_failure("worker crashed") is False

        # 3. Explicit-only warm_socket: ambient default_socket_path(state_root) is NEVER hijacked
        ambient_state = sock_dir / "ambient-state"
        rogue_sock = default_socket_path(ambient_state)
        rogue_sock.parent.mkdir(parents=True, exist_ok=True)
        rogue_contacted = threading.Event()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(rogue_sock))
        os.chmod(rogue_sock, 0o600)
        srv.listen(1)
        srv.settimeout(0.2)
        stop_flag = threading.Event()

        def watch_rogue() -> None:
            try:
                while not stop_flag.is_set():
                    try:
                        conn, _ = srv.accept()
                    except socket.timeout:
                        continue
                    rogue_contacted.set()
                    conn.close()
                    break
            finally:
                srv.close()

        watcher = threading.Thread(target=watch_rogue, daemon=True)
        watcher.start()
        try:
            cold_only_cfg = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=ambient_state,
                warm_socket=None,
                python=sys.executable,
            )
            assert handle_hook_payload(benign_frame, cold_only_cfg) == {"decision": "allow"}
            assert not rogue_contacted.is_set(), "unconfigured default_socket_path must not be contacted"
        finally:
            stop_flag.set()
            watcher.join(timeout=2)

        # 4. _validate_warm_socket refuses symlinks, regular files, and directories
        sym_sock = sock_dir / "sym.sock"
        sym_sock.symlink_to(stale_sock)
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(sym_sock)
        reg_file = sock_dir / "not-a-sock.txt"
        reg_file.write_text("hi", encoding="utf-8")
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(reg_file)
        sub_dir = sock_dir / "not-a-sock-dir"
        sub_dir.mkdir()
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(sub_dir)

        # 5. Cold r03 S4: WarmTransport.evaluate receives PRE_TOOL_WARM_TIMEOUT_S (50s) vs
        # DEFAULT_WARM_TIMEOUT_S (20s), leaving headroom below hooks.json's 60s/30s budgets
        # after RESPONSE_GRACE_S (5s).
        assert PRE_TOOL_WARM_TIMEOUT_S == 50.0
        assert DEFAULT_WARM_TIMEOUT_S == 20.0
        assert PRE_TOOL_WARM_TIMEOUT_S + RESPONSE_GRACE_S < 60.0
        assert DEFAULT_WARM_TIMEOUT_S + RESPONSE_GRACE_S < 30.0
        seen_timeouts: list[tuple[str, float | None]] = []

        def fake_evaluate(
            self: WarmTransport,
            event: dict[str, Any],
            *,
            adapter: str,
            state_root: str | None = None,
            timeout_s: float | None = None,
            env_overrides: Any = None,
        ) -> dict[str, Any]:
            seen_timeouts.append((event["kind"], timeout_s))
            env = EnvelopeV1(
                meta=EnvelopeMeta(hook="test", event=event["kind"], adapter=adapter, tier=Tier.T2),
                directives=(Directive.allow(),),
            )
            return {"type": "evaluate", "status": "ok", "envelope": env.to_dict()}

        # Seed matching .identity.json on stale_sock so R39-C-S2 verified-socket reuse runs fake_evaluate.
        stale_ident = Path(str(stale_sock) + ".identity.json")
        stale_ident.write_text(
            json.dumps({"plugin_root": str(plugin_root().resolve())}),
            encoding="utf-8",
        )
        os.chmod(stale_ident, 0o600)
        monkeypatch.setattr(WarmTransport, "evaluate", fake_evaluate)
        timeout_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            state_root=state_root,
            warm_socket=stale_sock,
        )
        handle_hook_payload(benign_frame, timeout_cfg)
        handle_hook_payload(
            _base_frame("PreInvocation", invocationNum=0, lastUserInput="hi"),
            timeout_cfg,
        )
        assert seen_timeouts == [("tool.pre", 50.0), ("prompt.submit", 20.0)]


def test_non_mocked_real_hook_pending_queue_drain_and_stop_background_gate(
    tmp_path: Path,
) -> None:
    """BLK-18: non-mocked vendored dispatch_gate -> pending queue -> PreInvocation drain, and real stop_background_gate."""
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    conv_id = "d1d2d3d4-5555-4666-8777-888899990000"

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"stop_background_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )

    # Bootstrap session with real hooks (no evaluator mock)
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    sec_call = {
        "id": "toolu_sec",
        "name": "invoke_subagent",
        "args": {"TypeName": "pact-secretary", "Role": "Session Secretary", "Prompt": "Brief"},
    }
    handle_hook_payload(
        _base_frame("PostToolUse", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)], toolCall=sec_call),
        cfg,
    )
    team_name = resolve_session_team_name(state_root, conv_id, str(repo))

    # Create a real task assigned to backend-coder-1 so dispatch_gate passes rule 8 and fires rule 9 WARN
    task_dir = state_root / "tasks" / team_name
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "1.json").write_text(
        json.dumps({"id": "1", "subject": "Implement parser", "owner": "backend-coder-1", "status": "in_progress"}),
        encoding="utf-8",
    )

    inline_mission = (
        "Please implement the full HTTP parser with retry logic, exponential backoff, "
        "detailed header validation, streaming chunk decoding, and comprehensive metrics. "
        * 12
    )
    assert len(inline_mission) > 800
    pre_spawn = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "toolu_warn",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact-backend-coder",
                    "Role": "backend-coder-1",
                    "Prompt": inline_mission,
                },
            },
        ),
        cfg,
    )
    assert pre_spawn == {"decision": "allow"}
    q_path = pending_queue_path(state_root, conv_id)
    assert q_path.is_file(), "real dispatch_gate WARN should enqueue into pending queue"

    # Non-mocked PreInvocation(invocationNum=1) drains the real queued advisory
    drained = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=conv_id,
            invocationNum=1,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    assert "injectSteps" in drained and len(drained["injectSteps"]) >= 1
    drained_text = "\n".join(
        step["systemMessage"]["systemMessage"] for step in drained["injectSteps"]
    )
    assert "dispatch" in drained_text.lower() or "prompt" in drained_text.lower() or "task" in drained_text.lower()
    assert not q_path.exists()

    # F-03: Stop never fabricates background_tasks from fullyIdle=False and returns {"decision": "allow"}
    stop_not_idle = handle_hook_payload(
        _base_frame(
            "Stop",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            continuationActive=False,
            terminationReason="NO_TOOL_CALL",
            fullyIdle=False,
        ),
        cfg,
    )
    assert stop_not_idle == {"decision": "allow"}

    # F-03: Stop gates {"decision": "continue"} on terminationReason in ("", "NO_TOOL_CALL")
    # and continuationActive == False (never loops on USER_CANCELED / ERROR / MAX_STEPS).
    for non_continuable in ("USER_CANCELED", "ERROR", "MAX_STEPS", "MAX_TOKENS", "TERMINAL_CUSTOM_HOOK"):
        stop_blocked_reason = handle_hook_payload(
            _base_frame(
                "Stop",
                conversationId=conv_id,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                continuationActive=False,
                terminationReason=non_continuable,
            ),
            cfg,
            evaluator=lambda _e: [Directive.block("bg job running", gate="stop_background_gate")],
        )
        assert stop_blocked_reason == {"decision": "allow"}, non_continuable

    stop_cont = handle_hook_payload(
        _base_frame(
            "Stop",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            continuationActive=False,
            terminationReason="NO_TOOL_CALL",
        ),
        cfg,
        evaluator=lambda _e: [Directive.block("bg job running", gate="stop_background_gate")],
    )
    assert stop_cont == {"decision": "continue", "reason": "bg job running"}

    stop_active = handle_hook_payload(
        _base_frame(
            "Stop",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            continuationActive=True,
            terminationReason="NO_TOOL_CALL",
        ),
        cfg,
        evaluator=lambda _e: [Directive.block("bg job running", gate="stop_background_gate")],
    )
    assert stop_active == {"decision": "allow"}


def test_blk12_quiet_non_pact_claim_on_bootstrap_and_immutable_spawn_window_pinning(
    tmp_path: Path,
) -> None:
    """BLK-12 (A + B): quiet non-PACT default, Claim-on-Bootstrap, and immutable spawn-window teammate pinning."""
    # (a) Non-PACT conversation stays quiet under default_role="unknown": zero CLAUDE.md or teams/ writes
    plain_repo = tmp_path / "plain-repo"
    plain_state = tmp_path / "plain-state"
    _init_git_repo(plain_repo)
    plain_conv = "aa000001-1111-4222-8333-000000000001"
    plain_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        plugin_root=plugin_root(),
        state_root=plain_state,
        python=sys.executable,
    )
    assert plain_cfg.default_role == "unknown"
    assert (
        handle_hook_payload(
            _base_frame("SessionStart", conversationId=plain_conv, cwd=str(plain_repo), workspacePaths=[str(plain_repo)]),
            plain_cfg,
        )
        == {}
    )
    assert (plain_state / "pact-harness" / ACTIVATION_FILENAME).is_file()
    assert not (plain_repo / ".claude" / "CLAUDE.md").exists()
    assert not (plain_state / "teams").exists()
    # Non-PACT edit is NOT blocked by enforced bootstrap_gate
    assert (
        handle_hook_payload(
            _base_frame(
                "PreToolUse",
                conversationId=plain_conv,
                cwd=str(plain_repo),
                workspacePaths=[str(plain_repo)],
                toolCall={
                    "id": "t_plain_edit",
                    "name": "edit_file",
                    "args": {"Path": str(plain_repo / "README.md"), "Target": "hello", "Replacement": "hi"},
                },
            ),
            plain_cfg,
        )
        == {"decision": "allow"}
    )

    # (b) Claim-on-Bootstrap via read_file(.../skills/pact-bootstrap/SKILL.md) promotes to lead
    pact_repo = tmp_path / "pact-repo"
    pact_state = tmp_path / "pact-state"
    _init_git_repo(pact_repo)
    lead_conv = "bb000002-1111-4222-8333-000000000002"
    pact_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        plugin_root=plugin_root(),
        state_root=pact_state,
        python=sys.executable,
    )
    # Untyped SessionStart stays quiet first
    assert (
        handle_hook_payload(
            _base_frame("SessionStart", conversationId=lead_conv, cwd=str(pact_repo), workspacePaths=[str(pact_repo)]),
            pact_cfg,
        )
        == {}
    )
    assert not (pact_repo / ".claude" / "CLAUDE.md").exists()

    # Reading pact-bootstrap/SKILL.md claims lead, runs late session_init, and queues steps
    boot_read = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=lead_conv,
            cwd=str(pact_repo),
            workspacePaths=[str(pact_repo)],
            toolCall={
                "id": "t_boot_read",
                "name": "read_file",
                "args": {"Path": str(plugin_root() / "skills" / "pact-bootstrap" / "SKILL.md")},
            },
        ),
        pact_cfg,
    )
    assert boot_read == {"decision": "allow"}
    assert (pact_repo / ".claude" / "CLAUDE.md").is_file()
    lead_team = resolve_session_team_name(pact_state, lead_conv, str(pact_repo))
    assert (pact_state / "teams" / lead_team / "config.json").is_file()
    roles_data = json.loads(roles_state_path(pact_state).read_text(encoding="utf-8"))
    assert roles_data["sessions"][lead_conv]["role"] == "lead"

    # Next PreInvocation(invocationNum=1) drains late session_init injections
    boot_drain = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=lead_conv, invocationNum=1, cwd=str(pact_repo), workspacePaths=[str(pact_repo)]),
        pact_cfg,
    )
    assert "injectSteps" in boot_drain and len(boot_drain["injectSteps"]) >= 1

    # Spawning pact-secretary completes bootstrap and stamps bootstrap-complete marker
    sec_call = {
        "id": "t_sec",
        "name": "invoke_subagent",
        "args": {"TypeName": "pact-secretary", "Role": "Session Secretary", "Prompt": "Brief"},
    }
    assert (
        handle_hook_payload(
            _base_frame("PreToolUse", conversationId=lead_conv, cwd=str(pact_repo), workspacePaths=[str(pact_repo)], toolCall=sec_call),
            pact_cfg,
        )
        == {"decision": "allow"}
    )
    assert (
        handle_hook_payload(
            _base_frame("PostToolUse", conversationId=lead_conv, cwd=str(pact_repo), workspacePaths=[str(pact_repo)], toolCall=sec_call),
            pact_cfg,
        )
        == {}
    )
    assert (pact_state / "pact-sessions" / "pact-repo" / lead_conv / "bootstrap-complete").is_file()

    # Also verify /pact-bootstrap PreInvocation prompt trigger promotes a fresh unpinned session
    # (use a separate state_root so the prior secretary spawn window on pact_state is not active)
    prompt_state = tmp_path / "prompt-boot-state"
    prompt_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        plugin_root=plugin_root(),
        state_root=prompt_state,
        python=sys.executable,
    )
    prompt_conv = "bb000003-1111-4222-8333-000000000003"
    prompt_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=prompt_conv,
            invocationNum=0,
            lastUserInput="/pact-bootstrap",
            cwd=str(pact_repo),
            workspacePaths=[str(pact_repo)],
        ),
        prompt_cfg,
    )
    assert "injectSteps" in prompt_out and len(prompt_out["injectSteps"]) >= 1
    assert json.loads(roles_state_path(prompt_state).read_text(encoding="utf-8"))["sessions"][prompt_conv]["role"] == "lead"

    # (c) Spawn-window immutable teammate pinning:
    # Lead spawns a specialist -> untyped child SessionStart pins as teammate
    claude_md_before = (pact_repo / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    spec_call = {
        "id": "t_spawn_coder",
        "name": "invoke_subagent",
        "args": {"TypeName": "pact-backend-coder", "Role": "coder", "Prompt": "Do task"},
    }
    handle_hook_payload(
        _base_frame("PreToolUse", conversationId=lead_conv, cwd=str(pact_repo), workspacePaths=[str(pact_repo)], toolCall=spec_call),
        pact_cfg,
    )

    child_conv = "cc000004-1111-4222-8333-000000000004"
    child_ss = handle_hook_payload(
        _base_frame("SessionStart", conversationId=child_conv, cwd=str(pact_repo), workspacePaths=[str(pact_repo)]),
        pact_cfg,
    )
    roles_after_child = json.loads(roles_state_path(pact_state).read_text(encoding="utf-8"))
    assert roles_after_child["sessions"][child_conv]["role"] == "teammate"
    assert (pact_repo / ".claude" / "CLAUDE.md").read_text(encoding="utf-8") == claude_md_before
    assert not (pact_state / "teams" / team_name_for_session(child_conv)).exists()
    child_ss_text = "\n".join(
        step.get("systemMessage", {}).get("systemMessage", "")
        for step in child_ss.get("injectSteps", [])
    )
    assert "unknown" not in child_ss_text.lower() or "role" not in child_ss_text.lower()

    # Pinned teammate CANNOT self-promote by reading pact-bootstrap/SKILL.md or sending /pact-bootstrap
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=child_conv,
            cwd=str(pact_repo),
            workspacePaths=[str(pact_repo)],
            toolCall={
                "id": "t_child_boot",
                "name": "read_file",
                "args": {"Path": str(plugin_root() / "skills" / "pact-bootstrap" / "SKILL.md")},
            },
        ),
        pact_cfg,
    )
    assert claim_lead_role(pact_state, session_id=child_conv) == ("teammate", False)
    assert json.loads(roles_state_path(pact_state).read_text(encoding="utf-8"))["sessions"][child_conv]["role"] == "teammate"

    # Pinned teammate is NOT blocked by enforced bootstrap_gate on write_file
    child_write = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=child_conv,
            cwd=str(pact_repo),
            workspacePaths=[str(pact_repo)],
            toolCall={
                "id": "t_child_write",
                "name": "write_file",
                "args": {"Path": str(pact_repo / "child.txt"), "Content": "ok\n"},
            },
        ),
        pact_cfg,
    )
    assert child_write == {"decision": "allow"}

    # (d) --role lead opt-in STILL pins spawned untyped subagents as teammate
    lead_opt_state = tmp_path / "lead-opt-state"
    lead_opt_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=lead_opt_state,
        python=sys.executable,
    )
    opt_lead = "dd000005-1111-4222-8333-000000000005"
    opt_child = "dd000006-1111-4222-8333-000000000006"
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=opt_lead, cwd=str(pact_repo), workspacePaths=[str(pact_repo)]),
        lead_opt_cfg,
    )
    record_spawn_window(
        lead_opt_state,
        lead_session_id=opt_lead,
        project_dir=str(pact_repo),
        agent_type="pact-tester",
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=opt_child, cwd=str(pact_repo), workspacePaths=[str(pact_repo)]),
        lead_opt_cfg,
    )
    assert resolve_conversation_role(lead_opt_state, session_id=opt_child, default_role="lead")[0] == "teammate"
    assert not (lead_opt_state / "teams" / team_name_for_session(opt_child)).exists()

    # (e) parentConversationId without agentType emits TEAMMATE_FALLBACK_AGENT_TYPE per ABI §4.3
    adapter = AntigravityAdapter()
    parent_ev = adapter.normalize(
        _base_frame("SessionStart", conversationId="ee000007-1111-4222-8333-000000000007", parentConversationId=lead_conv)
    )
    assert parent_ev.actor.role == "teammate"
    legacy_obj = json.loads(adapter.legacy_stdin(parent_ev).data.decode("utf-8"))
    assert legacy_obj["agent_type"] == TEAMMATE_FALLBACK_AGENT_TYPE == "pact-teammate"
    assert adapter.legacy_stdin(parent_ev).data == DshAdapter().legacy_stdin(parent_ev).data
    parent_ss = handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId="ee000007-1111-4222-8333-000000000007",
            parentConversationId=lead_conv,
            cwd=str(pact_repo),
            workspacePaths=[str(pact_repo)],
        ),
        pact_cfg,
    )
    assert isinstance(parent_ss, dict)


def test_blk08_fifo_dos_refusal_early_deny_fail_closed_guards_and_size_caps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BLK-08 / MIN-08 / MIN-12: early deny before FIFO queue, FIFO/dir refusal without leaks, fail-closed guards & caps."""
    state_root = tmp_path / "state"
    state_dir = state_root / "pact-harness"
    state_dir.mkdir(parents=True)
    conv_id = "f1f2f3f4-1111-4222-8333-444455556666"

    # 1. PreToolUse enforced deny returns BEFORE touching a hostile FIFO at pending queue path
    q_path = pending_queue_path(state_root, conv_id)
    os.mkfifo(q_path)
    cfg = BridgeConfig(mode="shadow", enforce_gates=("git_commit_check",), state_root=state_root)
    pre_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
    )
    t0 = time.monotonic()
    res = handle_hook_payload(
        pre_frame,
        cfg,
        evaluator=lambda _e: [
            Directive.inject("would hang if queued", target="step", source="pact"),
            Directive.deny("secret blocked", rule="git_commit_check"),
        ],
    )
    assert time.monotonic() - t0 < 2.0
    assert res == {"decision": "deny", "reason": "secret blocked"}

    # 2. FIFO & directory refusal across queue, config, shadow log, team config with 0 .drain.* or FD leaks
    def _fd_count() -> int | None:
        return len(os.listdir("/dev/fd")) if os.path.isdir("/dev/fd") else None

    fds_before = _fd_count()
    for _ in range(5):
        with pytest.raises(UnsafeStatePathError):
            enqueue_pending_steps(state_root, conv_id, [{"systemMessage": {"systemMessage": "hi"}}])
        with pytest.raises(UnsafeStatePathError):
            drain_pending_steps(state_root, conv_id)
    assert not list(state_dir.glob("*.drain.*"))
    q_path.unlink()

    # Directory standing at pending queue path
    q_path.mkdir()
    with pytest.raises(UnsafeStatePathError):
        enqueue_pending_steps(state_root, conv_id, [{"systemMessage": {"systemMessage": "hi"}}])
    with pytest.raises(UnsafeStatePathError):
        drain_pending_steps(state_root, conv_id)
    assert not list(state_dir.glob("*.drain.*"))
    q_path.rmdir()

    # FIFO at config, shadow log, and team config
    fifo_cfg = tmp_path / "cfg.fifo"
    os.mkfifo(fifo_cfg)
    with pytest.raises(UnsafeStatePathError):
        load_bridge_config(fifo_cfg)

    fifo_shadow = state_dir / SHADOW_LOG_FILENAME
    os.mkfifo(fifo_shadow)
    with pytest.raises(UnsafeStatePathError):
        append_shadow_log(state_root, {"gate": "test", "reason": "x"})
    fifo_shadow.unlink()

    team_dir = state_root / "teams" / "session-fifo"
    team_dir.mkdir(parents=True)
    os.mkfifo(team_dir / "config.json")
    with pytest.raises(UnsafeStatePathError):
        ensure_team(state_root, team_name="session-fifo", session_id="fifo", cwd="/repo")
    with pytest.raises(UnsafeStatePathError):
        record_team_member(
            state_root,
            team_name="session-fifo",
            session_id="fifo",
            cwd="/repo",
            name="coder",
            agent_type="pact-backend-coder",
        )
    (team_dir / "config.json").unlink()

    fds_after = _fd_count()
    if fds_before is not None and fds_after is not None:
        assert fds_after <= fds_before + 2, f"possible FD leak: before={fds_before}, after={fds_after}"

    # 3. Outer fail-closed guards in run_cli_hook: whitespace-padded " PreToolUse " + corrupt config
    bad_cfg = tmp_path / "corrupt.json"
    bad_cfg.write_text("{corrupt", encoding="utf-8")
    ws_pre = _base_frame(" PreToolUse ", toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}})
    out = io.StringIO()
    err = io.StringIO()
    assert run_cli_hook(["--config", str(bad_cfg)], stdin=io.StringIO(json.dumps(ws_pre)), stdout=out, stderr=err) == 0
    assert json.loads(out.getvalue())["decision"] == "deny"

    # _resolve_state_root failure -> fail-closed deny on enforced PreToolUse, allow when pure shadow, {} on SessionStart
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "_resolve_state_root", lambda _c: (_ for _ in ()).throw(RuntimeError("state boom")))
    out_sr = io.StringIO()
    assert run_cli_hook([], stdin=io.StringIO(json.dumps(ws_pre)), stdout=out_sr, stderr=io.StringIO()) == 0
    parsed_sr = json.loads(out_sr.getvalue())
    assert parsed_sr["decision"] == "deny"
    assert "state boom" in parsed_sr["reason"]

    # Pure shadow config (no enforced gates) allows on unexpected error
    pure_shadow_cfg = tmp_path / "pure-shadow.json"
    pure_shadow_cfg.write_text(json.dumps({"mode": "shadow", "enforceGates": []}), encoding="utf-8")
    out_sh = io.StringIO()
    assert run_cli_hook(["--config", str(pure_shadow_cfg)], stdin=io.StringIO(json.dumps(ws_pre)), stdout=out_sh, stderr=io.StringIO()) == 0
    assert json.loads(out_sh.getvalue()) == {"decision": "allow"}

    # Non-PreToolUse returns {} on unexpected error
    out_ss = io.StringIO()
    assert run_cli_hook([], stdin=io.StringIO(json.dumps(_base_frame("SessionStart"))), stdout=out_ss, stderr=io.StringIO()) == 0
    assert json.loads(out_ss.getvalue()) == {}

    # 4. Stdin 8 MiB and config 256 KiB caps
    assert MAX_STDIN_BYTES == 8 * 1024 * 1024
    assert MAX_CONFIG_BYTES == 256 * 1024

    big_cfg = tmp_path / "oversized-cfg.json"
    big_cfg.write_text(json.dumps({"mode": "shadow", "pad": "x" * (MAX_CONFIG_BYTES + 128)}), encoding="utf-8")
    with pytest.raises(ValueError, match="exceeds"):
        load_bridge_config(big_cfg)
    out_big_cfg = io.StringIO()
    assert run_cli_hook(["--config", str(big_cfg)], stdin=io.StringIO(json.dumps(ws_pre)), stdout=out_big_cfg, stderr=io.StringIO()) == 0
    assert json.loads(out_big_cfg.getvalue())["decision"] == "deny"

    monkeypatch.setattr(bridge_mod, "MAX_STDIN_BYTES", 256)
    out_big = io.StringIO()
    err_big = io.StringIO()
    rc_big = run_cli_hook([], stdin=io.StringIO("x" * 300), stdout=out_big, stderr=err_big)
    assert rc_big == 0
    assert json.loads(out_big.getvalue()) == {}
    assert "exceeds" in err_big.getvalue()


def test_blk10_resolve_session_team_name_refuses_intermediate_symlinks_and_handles_dotted_nonhex(
    tmp_path: Path,
) -> None:
    """BLK-10 & MIN-17: resolve_session_team_name refuses symlinks at every chain level and handles dotted repos / non-hex IDs."""
    poison_dir = tmp_path / "poison"
    poison_dir.mkdir()
    poison_ctx = poison_dir / "pact-session-context.json"
    poison_ctx.write_text(json.dumps({"team_name": "poisoned-team"}), encoding="utf-8")

    sid = "1234abcd-5678-49ab-cdef-0123456789ab"
    fallback = team_name_for_session(sid)

    # 1. Symlink at pact-sessions
    s1 = tmp_path / "s1"
    s1.mkdir()
    (s1 / "pact-sessions").symlink_to(poison_dir)
    assert resolve_session_team_name(s1, sid, "/ws/repo") == fallback

    # 2. Symlink at <slug>
    s2 = tmp_path / "s2"
    (s2 / "pact-sessions").mkdir(parents=True)
    (s2 / "pact-sessions" / "repo").symlink_to(poison_dir)
    assert resolve_session_team_name(s2, sid, "/ws/repo") == fallback

    # 3. Symlink at <sid>
    s3 = tmp_path / "s3"
    (s3 / "pact-sessions" / "repo").mkdir(parents=True)
    (s3 / "pact-sessions" / "repo" / sid).symlink_to(poison_dir)
    assert resolve_session_team_name(s3, sid, "/ws/repo") == fallback

    # 4. Symlink at pact-session-context.json
    s4 = tmp_path / "s4"
    (s4 / "pact-sessions" / "repo" / sid).mkdir(parents=True)
    (s4 / "pact-sessions" / "repo" / sid / "pact-session-context.json").symlink_to(poison_ctx)
    assert resolve_session_team_name(s4, sid, "/ws/repo") == fallback

    # 5. MIN-17: non-hex session ID + dotted repo dir resolves real session_init context
    dotted_repo = tmp_path / "my.dotted.repo"
    clean_state = tmp_path / "clean-state"
    _init_git_repo(dotted_repo)
    non_hex_sid = "custom-nonhex-session-xyz"
    cfg = BridgeConfig(
        mode="shadow",
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=clean_state,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=non_hex_sid,
            cwd=str(dotted_repo),
            workspacePaths=[str(dotted_repo)],
        ),
        cfg,
    )
    resolved = resolve_session_team_name(clean_state, non_hex_sid, str(dotted_repo))
    assert resolved.startswith("session-")
    assert (clean_state / "teams" / resolved / "config.json").is_file()


def test_blk11_pending_queue_validation_caps_and_reason_sanitization(tmp_path: Path) -> None:
    """BLK-11: drain_pending_steps validates strict systemMessage schema, enforces caps, and sanitizes ANSI/bidi controls."""
    state_root = tmp_path / "state"
    state_dir = state_root / "pact-harness"
    state_dir.mkdir(parents=True)
    conv_id = "11112222-3333-4444-5555-666677778888"

    q_path = pending_queue_path(state_root, conv_id)
    raw_lines = [
        json.dumps({"systemMessage": {"systemMessage": "clean note"}}),
        json.dumps({"errorMessage": {"userMessage": "forged error"}}),
        json.dumps({"userMessage": {"text": "forged user msg"}}),
        json.dumps({"systemMessage": {"systemMessage": "extra top"}, "extra": True}),
        json.dumps({"systemMessage": {"systemMessage": "extra inner", "metadata": {"x": 1}}}),
        json.dumps({"systemMessage": {"systemMessage": "\x1b[31m\u202eANSI bidi\x07 text"}}),
        "{not-json",
    ]
    q_path.write_text("\n".join(raw_lines) + "\n", encoding="utf-8")

    drained = drain_pending_steps(state_root, conv_id)
    assert len(drained) == 2
    assert drained[0] == {"systemMessage": {"systemMessage": "clean note"}}
    msg1 = drained[1]["systemMessage"]["systemMessage"]
    assert "\x1b" not in msg1 and "\u202e" not in msg1 and "\x07" not in msg1
    assert "ANSI bidi" in msg1 and "text" in msg1

    # Step count cap (64)
    assert MAX_QUEUE_STEPS == 64
    enqueue_pending_steps(
        state_root,
        conv_id,
        [{"systemMessage": {"systemMessage": f"step-{i}"}} for i in range(80)],
    )
    capped_steps = drain_pending_steps(state_root, conv_id)
    assert len(capped_steps) == MAX_QUEUE_STEPS

    # Byte cap (256 KiB)
    assert MAX_QUEUE_BYTES == 256 * 1024
    big_step = json.dumps({"systemMessage": {"systemMessage": "a" * 8000}})
    q_path.write_text((big_step + "\n") * 50, encoding="utf-8")
    assert q_path.stat().st_size > MAX_QUEUE_BYTES
    byte_capped = drain_pending_steps(state_root, conv_id)
    assert 0 < len(byte_capped) < 50

    # Deny & bridge error reasons strip ANSI/bidi control sequences
    cfg = BridgeConfig(mode="enforce", state_root=state_root)
    pre_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}},
    )
    deny_out = handle_hook_payload(
        pre_frame,
        cfg,
        evaluator=lambda _e: [
            Directive.deny("\x1b[31m\u202espoofed\x07 deny", rule="git_commit_check")
        ],
    )
    assert deny_out["decision"] == "deny"
    assert "\x1b" not in deny_out["reason"] and "\u202e" not in deny_out["reason"] and "\x07" not in deny_out["reason"]
    assert "spoofed" in deny_out["reason"]

    # Error reason path in run_cli_hook strips ANSI/bidi controls
    bad_cfg_path = tmp_path / "bad-\x1b[31m\u202ecfg.json"
    bad_cfg_path.write_text("{broken", encoding="utf-8")
    out = io.StringIO()
    run_cli_hook(["--config", str(bad_cfg_path)], stdin=io.StringIO(json.dumps(pre_frame)), stdout=out, stderr=io.StringIO())
    err_reason = json.loads(out.getvalue())["reason"]
    assert "\x1b" not in err_reason and "\u202e" not in err_reason


def test_blk13_multiprocess_concurrent_team_mirror_and_pending_queue(tmp_path: Path) -> None:
    """BLK-13: concurrent multiprocess record_team_member and enqueue/drain lose zero updates; corrupt config not clobbered."""
    state_root = tmp_path / "state"
    team_name = "session-conc0001"
    sid = "conc0001-1111-4222-8333-444455556666"
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    sub_env = {**os.environ, "PYTHONPATH": src_root}

    # 1. Eight concurrent subprocesses calling record_team_member
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    "from pathlib import Path; "
                    "from pact_harness.adapters.antigravity_bridge import record_team_member; "
                    f"record_team_member(Path({str(state_root)!r}), team_name={team_name!r}, "
                    f"session_id={sid!r}, cwd='/repo', name='worker-{i}', agent_type='pact-backend-coder')"
                ),
            ],
            env=sub_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for i in range(8)
    ]
    for proc in procs:
        _, stderr = proc.communicate(timeout=15)
        assert proc.returncode == 0, stderr.decode("utf-8", errors="replace")

    cfg_path = state_root / "teams" / team_name / "config.json"
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    names = {m["name"] for m in data["members"]}
    assert "team-lead" in names
    for i in range(8):
        assert f"worker-{i}" in names
        assert (state_root / "teams" / team_name / "inboxes" / f"worker-{i}.json").is_file()

    # 2. Unreadable / corrupt non-empty config.json raises and is NOT clobbered
    corrupt_bytes = "{not valid json -- preserve me!"
    cfg_path.write_text(corrupt_bytes, encoding="utf-8")
    with pytest.raises(AntigravityBridgeError):
        ensure_team(state_root, team_name=team_name, session_id=sid, cwd="/repo")
    with pytest.raises(AntigravityBridgeError):
        record_team_member(
            state_root,
            team_name=team_name,
            session_id=sid,
            cwd="/repo",
            name="worker-99",
            agent_type="pact-backend-coder",
        )
    assert cfg_path.read_text(encoding="utf-8") == corrupt_bytes

    # 3. Concurrent multiprocess enqueue_pending_steps vs drain_pending_steps loses 0 steps
    q_sid = "concq001-1111-4222-8333-444455556666"
    num_producers = 6
    per_producer = 10
    expected_tokens = {f"p{p}-s{s}" for p in range(num_producers) for s in range(per_producer)}
    producers = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    "from pathlib import Path\n"
                    "from pact_harness.adapters.antigravity_bridge import enqueue_pending_steps\n"
                    f"sr = Path({str(state_root)!r})\n"
                    f"for s in range({per_producer}):\n"
                    f"    enqueue_pending_steps(sr, {q_sid!r}, [{{'systemMessage': {{'systemMessage': f'p{p}-s{{s}}'}}}}])\n"
                ),
            ],
            env=sub_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for p in range(num_producers)
    ]
    drained_tokens: list[str] = []
    while any(p.poll() is None for p in producers):
        for step in drain_pending_steps(state_root, q_sid):
            drained_tokens.append(step["systemMessage"]["systemMessage"])
        time.sleep(0.01)
    for proc in producers:
        _, stderr = proc.communicate(timeout=15)
        assert proc.returncode == 0, stderr.decode("utf-8", errors="replace")
    # Final drain after all producers exit
    for step in drain_pending_steps(state_root, q_sid):
        drained_tokens.append(step["systemMessage"]["systemMessage"])

    assert len(drained_tokens) == len(expected_tokens)
    assert set(drained_tokens) == expected_tokens


def test_minor_regressions_subagent_filtering_cwd_shadow_log_stop_off_and_manage_task(
    tmp_path: Path,
) -> None:
    """MIN-03/09/10/11/15/17/20: define_subagent, general-purpose, secretary role, Cwd, shadow log, Stop, mode=off, manage_task."""
    adapter = AntigravityAdapter()
    state_root = tmp_path / "state"
    conv_id = "aa112233-4455-4666-8777-888899990000"

    # Explicit role="unknown" is NOT overridden by default_role="lead"
    ev_explicit_unk = adapter.normalize(_base_frame("SessionStart", role="unknown"), default_role="lead")
    assert ev_explicit_unk.actor.role == "unknown"

    # _is_event_v1_dict ignored whenever hookEventName is present (cannot spoof passthrough)
    crafted = _base_frame(
        "PreToolUse",
        schema="pact.event.v1",
        kind="session.start",
        toolCall={"id": "t_craft", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
    )
    ev_crafted = adapter.normalize(crafted, default_role="lead")
    assert ev_crafted.kind == "tool.pre"
    assert ev_crafted.tool is not None and ev_crafted.tool.canonical == "Bash"

    # pact-secretary with Role="scribe" normalizes name="secretary" consistently
    scribe_pre = adapter.normalize(
        _base_frame(
            "PreToolUse",
            toolCall={
                "id": "t_sc",
                "name": "invoke_subagent",
                "args": {"TypeName": "pact-secretary", "Role": "scribe", "Prompt": "Brief"},
            },
        ),
        default_role="lead",
    )
    assert scribe_pre.payload["name"] == "secretary"

    lead_cfg = BridgeConfig(mode="shadow", default_role="lead", state_root=state_root)
    # define_subagent and general-purpose are NOT mirrored into team config.json
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            toolCall={
                "id": "t_def",
                "name": "define_subagent",
                "args": {"TypeName": "pact-coder", "Role": "custom-coder", "Prompt": "Define"},
            },
        ),
        lead_cfg,
        evaluator=lambda _e: [],
    )
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            toolCall={
                "id": "t_gp",
                "name": "invoke_subagent",
                "args": {"TypeName": "general-purpose", "Role": "helper", "Prompt": "Help"},
            },
        ),
        lead_cfg,
        evaluator=lambda _e: [],
    )
    assert not (state_root / "teams").exists()

    # PostToolUse on pact-secretary with Role="scribe" mirrors as "secretary"
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            toolCall={
                "id": "t_sc_post",
                "name": "invoke_subagent",
                "args": {"TypeName": "pact-secretary", "Role": "scribe", "Prompt": "Brief"},
            },
        ),
        lead_cfg,
        evaluator=lambda _e: [],
    )
    team_cfg = json.loads(
        (state_root / "teams" / team_name_for_session(conv_id) / "config.json").read_text(encoding="utf-8")
    )
    assert "secretary" in [m["name"] for m in team_cfg["members"]]
    assert "scribe" not in [m["name"] for m in team_cfg["members"]]

    # Legacy run_command Cwd and manage_task(Action="send_input") trigger real git_commit_check
    clean_dir = tmp_path / "clean-outer"
    clean_dir.mkdir()
    dirty_repo = tmp_path / "dirty-repo"
    _init_git_repo(dirty_repo)
    (dirty_repo / ".env").write_text("KEY=sk-1234567890abcdef1234567890abcdef\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=dirty_repo, check=True)
    real_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    cwd_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            cwd=str(clean_dir),
            workspacePaths=[str(clean_dir)],
            toolCall={
                "id": "t_cwd",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m 'leak'", "Cwd": str(dirty_repo)},
            },
        ),
        real_cfg,
    )
    assert cwd_res["decision"] == "deny"

    for action_key in ("Action", "action"):
        mt_res = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                cwd=str(dirty_repo),
                workspacePaths=[str(dirty_repo)],
                toolCall={
                    "id": f"t_mt_{action_key}",
                    "name": "manage_task",
                    "args": {action_key: "send_input", "Input": "git commit -m 'leak'\n"},
                },
            ),
            real_cfg,
        )
        assert mt_res["decision"] == "deny"

    # Stop queues visible inject/notify directives for next PreInvocation(invocationNum=1)
    stop_sid = "bb112233-4455-4666-8777-888899990001"
    assert (
        handle_hook_payload(
            _base_frame("Stop", conversationId=stop_sid, continuationActive=False),
            lead_cfg,
            evaluator=lambda _e: [
                Directive.inject("stop advisory", target="step", source="pact"),
                Directive.notify("stop notice", level="info"),
            ],
        )
        == {"decision": "allow"}
    )
    stop_drain = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=stop_sid, invocationNum=1),
        lead_cfg,
        evaluator=lambda _e: [],
    )
    assert stop_drain == {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "stop advisory"}},
            {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "stop notice"}}},
        ]
    }

    # mode="off" short-circuits all 6 events without calling evaluator
    off_cfg = BridgeConfig(mode="off", enforce_gates=(), default_role="lead", state_root=tmp_path / "off-state")
    off_eval_calls: list[EventV1] = []
    for ev_frame, expected_out in [
        (_base_frame("SessionStart"), {}),
        (_base_frame("PreInvocation", invocationNum=0, lastUserInput="hi"), {}),
        (_base_frame("PostInvocation", invocationNum=0), {}),
        (_base_frame("PreToolUse", toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}}), {"decision": "allow"}),
        (_base_frame("PostToolUse", toolCall={"id": "t1", "name": "run_command", "args": {"CommandLine": "ls"}}), {}),
        (_base_frame("Stop", continuationActive=False), {"decision": "allow"}),
    ]:
        assert handle_hook_payload(ev_frame, off_cfg, evaluator=lambda e: (off_eval_calls.append(e) or [])) == expected_out
    assert off_eval_calls == []

    # Shadow-log secret redaction, 500-char cap, 2 MiB rotation, and symlink refusal
    sh_state = tmp_path / "shadow-state"
    secret_reason = (
        "leaked sk-1234567890abcdef123456 "
        "ghp_1234567890abcdef1234567890 "
        "AKIA1234567890ABCDEF "
        "Bearer eyJhbGciOiJIUzI1NiJ9.payload "
        "xoxb-1234567890-abcdef "
        "AIzaSyD12345678901234567890123456789012 "
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAK\n-----END RSA PRIVATE KEY----- "
        + ("z" * 800)
    )
    log_path = append_shadow_log(sh_state, {"gate": "test", "reason": secret_reason})
    rec = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    for leaked in ("sk-1234567890", "ghp_1234567890", "AKIA1234567890", "eyJhbGciOiJIUzI1NiJ9", "xoxb-1234567890", "AIzaSyD123456", "MIIEowIBAAK"):
        assert leaked not in rec["reason"]
    assert "[REDACTED]" in rec["reason"]
    assert len(rec["reason"]) <= MAX_SHADOW_REASON_CHARS

    # 2 MiB rotation to antigravity-shadow.jsonl.1
    assert MAX_SHADOW_LOG_BYTES == 2 * 1024 * 1024
    log_path.write_bytes(b"x" * MAX_SHADOW_LOG_BYTES)
    append_shadow_log(sh_state, {"gate": "after_rotate", "reason": "ok"})
    rotated = log_path.parent / f"{SHADOW_LOG_FILENAME}.1"
    assert rotated.is_file() and rotated.stat().st_size == MAX_SHADOW_LOG_BYTES
    assert json.loads(log_path.read_text(encoding="utf-8"))["gate"] == "after_rotate"

    # Symlink refusal on both active and rotated shadow log
    victim = tmp_path / "shadow-victim.txt"
    victim.write_text("safe", encoding="utf-8")
    rotated.unlink()
    rotated.symlink_to(victim)
    with pytest.raises(UnsafeStatePathError):
        append_shadow_log(sh_state, {"gate": "sym_rot", "reason": "bad"})
    rotated.unlink()

    # R31-N3: Non-regular (directory & FIFO) rotated shadow log fails closed immediately
    # before reaching the 2 MiB rotation threshold.
    assert log_path.stat().st_size < MAX_SHADOW_LOG_BYTES
    rotated.mkdir(mode=0o700)
    with pytest.raises(UnsafeStatePathError, match="non-regular rotated shadow log"):
        append_shadow_log(sh_state, {"gate": "dir_rot", "reason": "bad"})
    assert rotated.is_dir()
    rotated.rmdir()

    os.mkfifo(rotated)
    with pytest.raises(UnsafeStatePathError, match="non-regular rotated shadow log"):
        append_shadow_log(sh_state, {"gate": "fifo_rot", "reason": "bad"})
    assert stat.S_ISFIFO(os.lstat(rotated).st_mode)
    rotated.unlink()

    log_path.unlink()
    log_path.symlink_to(victim)
    with pytest.raises(UnsafeStatePathError):
        append_shadow_log(sh_state, {"gate": "sym_act", "reason": "bad"})
    assert victim.read_text(encoding="utf-8") == "safe"


# ─── Cycle 2 Regression Coverage ─────────────────────────────────────────────


def test_r02_min01_legacy_stdin_teammate_parity_with_dsh_adapter() -> None:
    """R02-MIN-01: AntigravityAdapter.legacy_stdin matches DshAdapter byte-for-byte per ABI §4.3."""
    agy = AntigravityAdapter()
    dsh = DshAdapter()
    assert TEAMMATE_FALLBACK_AGENT_TYPE == "pact-teammate"

    actors = [
        ActorRef(role="teammate", name="coder", id="ag-1", type="pact-backend-coder"),
        ActorRef(role="teammate", name="reviewer", id="ag-2", type="custom-reviewer"),
        ActorRef(role="teammate", name="reviewer", id="ag-3", type=None),
        ActorRef(role="teammate", name=None, id="ag-4", type=None),
        ActorRef(role="lead", name="lead", id="ag-5", type=None),
        ActorRef(role="unknown", name=None, id=None, type=None),
    ]
    for idx, actor in enumerate(actors):
        ev = EventV1(
            id=f"evt-parity-{idx}",
            kind="session.start",
            at="2026-12-10T00:00:00Z",
            adapter="antigravity",
            session=SessionRef(id="sess-parity", cwd="/ws/repo", project_dir="/ws/repo"),
            actor=actor,
            payload={"source": "startup"},
        )
        assert agy.legacy_stdin(ev).data == dsh.legacy_stdin(ev).data
    # Verify typeless teammate specifically emits "pact-teammate"
    typeless_ev = EventV1(
        id="evt-typeless",
        kind="session.start",
        at="2026-12-10T00:00:00Z",
        adapter="antigravity",
        session=SessionRef(id="sess-parity", cwd="/ws/repo", project_dir="/ws/repo"),
        actor=ActorRef(role="teammate", name=None, id=None, type=None),
        payload={"source": "startup"},
    )
    assert json.loads(agy.legacy_stdin(typeless_ev).data.decode("utf-8"))["agent_type"] == "pact-teammate"


def test_r02_blk03_pretooluse_oversized_malformed_empty_stdin_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R02-BLK-03: oversized/malformed/truncated/empty PreToolUse stdin fails closed via --event or 4 KiB prefix."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    assert MAX_STDIN_BYTES == 8 * 1024 * 1024

    enforced_cfg = tmp_path / "enforced.json"
    enforced_cfg.write_text(
        json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"]}),
        encoding="utf-8",
    )
    pure_shadow_cfg = tmp_path / "pure-shadow.json"
    pure_shadow_cfg.write_text(
        json.dumps({"mode": "shadow", "enforceGates": []}),
        encoding="utf-8",
    )
    corrupt_cfg = tmp_path / "corrupt.json"
    corrupt_cfg.write_text("{not-json", encoding="utf-8")

    # Shrink MAX_STDIN_BYTES temporarily so oversized-payload tests run instantaneously
    monkeypatch.setattr(bridge_mod, "MAX_STDIN_BYTES", 512)

    # 1. Oversized PreToolUse via --event PreToolUse (no prefix hint needed) -> deny at exit 0
    for argv, kw in [
        (["--config", str(enforced_cfg), "--event", "PreToolUse"], {}),
        (["--config", str(enforced_cfg)], {"event_hint": "PreToolUse"}),
    ]:
        out = io.StringIO()
        rc = run_cli_hook(argv, stdin=io.StringIO("x" * 700), stdout=out, stderr=io.StringIO(), **kw)
        assert rc == 0
        parsed = json.loads(out.getvalue())
        assert parsed["decision"] == "deny"
        assert "exceeds" in parsed["reason"]

    # 2. Oversized PreToolUse detected via leading 4 KiB prefix (no --event flag!) -> deny at exit 0
    oversized_prefixed = '{"hookEventName": "PreToolUse", "pad": "' + ("a" * 700) + '"}'
    out_pfx = io.StringIO()
    assert run_cli_hook(["--config", str(enforced_cfg)], stdin=io.StringIO(oversized_prefixed), stdout=out_pfx, stderr=io.StringIO()) == 0
    assert json.loads(out_pfx.getvalue())["decision"] == "deny"

    # 3. Malformed, truncated, non-object, empty, and missing-hookEventName PreToolUse -> deny
    for bad_input, argv in [
        ("{broken-json", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        ('{"hookEventName": "PreToolUse", "toolCall": {"name":', ["--config", str(enforced_cfg)]),
        ("[]", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        ("", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        ("   \n", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        ("{}", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        ("{broken-json", ["--config", str(corrupt_cfg), "--event", "PreToolUse"]),
        ('{"hookEventName": "PreToolUse", truncated', ["--config", str(corrupt_cfg)]),
    ]:
        out_bad = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(bad_input), stdout=out_bad, stderr=io.StringIO()) == 0
        assert json.loads(out_bad.getvalue())["decision"] == "deny", (bad_input, argv)

    # 4. Pure shadow (no gate enforced) returns {"decision": "allow"} on PreToolUse stdin errors
    for bad_input, argv in [
        ("x" * 700, ["--config", str(pure_shadow_cfg), "--event", "PreToolUse"]),
        ('{"hookEventName": "PreToolUse", truncated', ["--config", str(pure_shadow_cfg)]),
        ("", ["--config", str(pure_shadow_cfg), "--event", "PreToolUse"]),
    ]:
        out_sh = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(bad_input), stdout=out_sh, stderr=io.StringIO()) == 0
        assert json.loads(out_sh.getvalue()) == {"decision": "allow"}

    # 5. Non-PreToolUse oversized/malformed/empty stdin returns {} (or {"decision": "allow"} for Stop) at exit 0
    for bad_input, argv, expected_out in [
        ("x" * 700, ["--config", str(enforced_cfg), "--event", "SessionStart"], {}),
        ('{"hookEventName": "SessionStart", "pad": "' + ("a" * 700), ["--config", str(enforced_cfg)], {}),
        ("{broken", ["--config", str(enforced_cfg), "--event", "PreInvocation"], {}),
        ("", ["--config", str(enforced_cfg), "--event", "Stop"], {"decision": "allow"}),
    ]:
        out_non = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(bad_input), stdout=out_non, stderr=io.StringIO()) == 0
        assert json.loads(out_non.getvalue()) == expected_out


def test_r02_blk04_spawn_window_5s_no_posttooluse_refresh_and_bootstrap_prompt_precedence(
    tmp_path: Path,
) -> None:
    """R02-BLK-04: 5s spawn window, no PostToolUse refresh, /pact-bootstrap promotes unpinned sessions during window."""
    assert DEFAULT_SPAWN_WINDOW_SECONDS == 5.0

    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    lead_conv = "aa000010-1111-4222-8333-000000000010"

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )

    # 1. PostToolUse(invoke_subagent) alone does NOT create or refresh a spawn window
    post_only_state = tmp_path / "post-only-state"
    post_only_cfg = BridgeConfig(
        mode="shadow",
        default_role="lead",
        state_root=post_only_state,
    )
    sub_call = {
        "id": "t_sub_post",
        "name": "invoke_subagent",
        "args": {"TypeName": "pact-backend-coder", "Role": "coder", "Prompt": "Work"},
    }
    handle_hook_payload(
        _base_frame("PostToolUse", conversationId=lead_conv, cwd=str(repo), workspacePaths=[str(repo)], toolCall=sub_call),
        post_only_cfg,
        evaluator=lambda _e: [],
    )
    rp_post = roles_state_path(post_only_state)
    if rp_post.exists():
        assert json.loads(rp_post.read_text(encoding="utf-8")).get("spawnWindows", []) == []

    # PreToolUse creates one window; subsequent PostToolUse does NOT add/extend it
    handle_hook_payload(
        _base_frame("PreToolUse", conversationId=lead_conv, cwd=str(repo), workspacePaths=[str(repo)], toolCall=sub_call),
        post_only_cfg,
        evaluator=lambda _e: [],
    )
    windows_before = json.loads(rp_post.read_text(encoding="utf-8"))["spawnWindows"]
    assert len(windows_before) == 1
    time.sleep(0.05)
    handle_hook_payload(
        _base_frame("PostToolUse", conversationId=lead_conv, cwd=str(repo), workspacePaths=[str(repo)], toolCall=sub_call),
        post_only_cfg,
        evaluator=lambda _e: [],
    )
    windows_after = json.loads(rp_post.read_text(encoding="utf-8"))["spawnWindows"]
    assert windows_after == windows_before

    # 2. Active spawn window in same workspace: an UNPINNED session running /pact-bootstrap promotes to lead
    record_spawn_window(
        state_root,
        lead_session_id=lead_conv,
        project_dir=str(repo),
        agent_type="pact-backend-coder",
    )
    fresh_boot_conv = "bb000011-1111-4222-8333-000000000011"
    boot_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=fresh_boot_conv,
            invocationNum=0,
            lastUserInput="/pact-bootstrap",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    assert "injectSteps" in boot_out and len(boot_out["injectSteps"]) >= 1
    roles_doc = json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))
    assert roles_doc["sessions"][fresh_boot_conv]["role"] == "lead"
    assert roles_doc["sessions"][fresh_boot_conv]["bootstrappedSessionInit"] is True

    # 3. An ALREADY-pinned teammate (pinned via SessionStart during window) is STILL refused /pact-bootstrap
    record_spawn_window(
        state_root,
        lead_session_id=lead_conv,
        project_dir=str(repo),
        agent_type="pact-tester",
    )
    pinned_mate_conv = "cc000012-1111-4222-8333-000000000012"
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=pinned_mate_conv, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    assert json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))["sessions"][pinned_mate_conv]["role"] == "teammate"

    handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=pinned_mate_conv,
            invocationNum=0,
            lastUserInput="/pact-bootstrap",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    assert json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))["sessions"][pinned_mate_conv]["role"] == "teammate"


def test_cold_r02_s1_cumulative_multi_hunk_pin_caps_gate_count_size_and_fallback(
    tmp_path: Path,
) -> None:
    """Cold r02 S1: cumulative multi-hunk simulation catches split pin-count (11+2=13/12) and split size (800+800>1500), with safe fallback."""
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    conv_id = "c1c2c3c4-1111-4222-8333-000000000001"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")
    assert "## Pinned Context" in base_doc

    # (a) Cumulative pin COUNT: 11 existing pins + 2 hunks adding pin 12 and pin 13 -> DENY (13/12)
    eleven_pins = "\n\n".join(
        f"<!-- pinned: 2026-12-01 -->\n### Existing Pin {i}\nBody {i}."
        for i in range(1, 12)
    )
    doc_11 = base_doc.replace(
        "## Pinned Context\n",
        f"## Pinned Context\n\n{eleven_pins}\n\nSLOT_A\n\nSLOT_B\n",
        1,
    )
    claude_md.write_text(doc_11, encoding="utf-8")

    pin12 = "<!-- pinned: 2026-12-09 -->\n### Pin Twelve\nBody 12."
    pin13 = "<!-- pinned: 2026-12-09 -->\n### Pin Thirteen\nBody 13."

    # Single hunk adding only pin 12 (12/12) is ALLOWED
    assert (
        handle_hook_payload(
            _base_frame(
                "PreToolUse",
                conversationId=conv_id,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": "t_pin12_ok",
                    "name": "edit_file",
                    "args": {"Path": str(claude_md), "Target": "SLOT_A", "Replacement": pin12},
                },
            ),
            cfg,
        )
        == {"decision": "allow"}
    )

    # Multi-hunk edit_file adding BOTH pin 12 and pin 13 (13/12) is DENIED
    deny_count_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_pin13_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "SLOT_A", "Replacement": pin12},
                        {"Target": "SLOT_B", "Replacement": pin13},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_count_ef["decision"] == "deny"
    assert "12" in deny_count_ef["reason"] or "cap" in deny_count_ef["reason"].lower()

    # Multi-hunk multi_replace_file_content adding BOTH pin 12 and pin 13 is DENIED
    deny_count_mr = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_pin13_mr",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {"TargetContent": "SLOT_A", "ReplacementContent": pin12},
                        {"TargetContent": "SLOT_B", "ReplacementContent": pin13},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_count_mr["decision"] == "deny"

    # (b) Cumulative pin SIZE: 2 hunks each growing one pin by 800 chars (800+800=1600 > 1500) -> DENY
    doc_size = base_doc.replace(
        "## Pinned Context\n",
        "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Grow Pin\nPART_ONE\nPART_TWO\n",
        1,
    )
    claude_md.write_text(doc_size, encoding="utf-8")

    chunk_a = "A" * 800
    chunk_b = "B" * 800
    deny_size_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_size_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "PART_ONE", "Replacement": chunk_a},
                        {"Target": "PART_TWO", "Replacement": chunk_b},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_size_ef["decision"] == "deny"
    assert "1500" in deny_size_ef["reason"] or "size" in deny_size_ef["reason"].lower()

    deny_size_mr = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_size_mr",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {"TargetContent": "PART_ONE", "ReplacementContent": chunk_a},
                        {"TargetContent": "PART_TWO", "ReplacementContent": chunk_b},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_size_mr["decision"] == "deny"

    # (c) Symlinked CLAUDE.md fails closed (ValueError); missing CLAUDE.md falls back cleanly to per-hunk expansion (2 events)
    sym_dir = tmp_path / "sym-claude-dir"
    sym_dir.mkdir()
    sym_target = sym_dir / "CLAUDE.md"
    sym_target.symlink_to(claude_md)
    with pytest.raises(ValueError, match="symlinked CLAUDE.md"):
        normalize_events(
            _base_frame(
                "PreToolUse",
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": "t_fb_sym",
                    "name": "edit_file",
                    "args": {
                        "Path": str(sym_target),
                        "Edits": [
                            {"Target": "PART_ONE", "Replacement": "one"},
                            {"Target": "PART_TWO", "Replacement": "two"},
                        ],
                    },
                },
            ),
            default_role="lead",
        )

    missing_claude = tmp_path / "missing-claude-dir" / "CLAUDE.md"
    ev_list = normalize_events(
        _base_frame(
            "PreToolUse",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_fb",
                "name": "edit_file",
                "args": {
                    "Path": str(missing_claude),
                    "Edits": [
                        {"Target": "PART_ONE", "Replacement": "one"},
                        {"Target": "PART_TWO", "Replacement": "two"},
                    ],
                },
            },
        ),
        default_role="lead",
    )
    assert len(ev_list) == 2
    assert ev_list[0].tool is not None and ev_list[0].tool.input["old_string"] == "PART_ONE"
    assert ev_list[1].tool is not None and ev_list[1].tool.input["old_string"] == "PART_TWO"


def test_cold_r02_s3_pretooluse_ask_logs_sibling_shadowed_denies(tmp_path: Path) -> None:
    """Cold r02 S3: PreToolUse returning ask ALSO logs sibling shadowed denies to antigravity-shadow.jsonl."""
    state_root = tmp_path / "state"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        state_root=state_root,
    )
    pre_frame = _base_frame(
        "PreToolUse",
        toolCall={"id": "t_ask_sh", "name": "run_command", "args": {"CommandLine": "git push --force"}},
    )
    res = handle_hook_payload(
        pre_frame,
        cfg,
        evaluator=lambda _e: [
            Directive.deny("shadowed force-push denial", rule="merge_guard_pre"),
            Directive.ask("confirm push?"),
        ],
    )
    assert res == {"decision": "ask", "reason": "confirm push?"}
    shadow_log = state_root / "pact-harness" / SHADOW_LOG_FILENAME
    assert shadow_log.is_file()
    entries = [json.loads(line) for line in shadow_log.read_text(encoding="utf-8").splitlines()]
    assert any(
        entry["gate"] == "merge_guard_pre"
        and entry["kind"] == "deny"
        and "shadowed force-push denial" in entry["reason"]
        for entry in entries
    )


def test_cold_r02_s4_bootstrap_md_does_not_promote_and_transient_late_init_retries(
    tmp_path: Path,
) -> None:
    """Cold r02 S4: commands/bootstrap.md does not promote; transient late SessionStart error retries cleanly."""
    repo = tmp_path / "repo"
    state_root = tmp_path / "state"
    _init_git_repo(repo)
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )

    # 1. Reading commands/bootstrap.md in an "unknown" session does NOT promote to lead
    conv_cmd = "d4000001-1111-4222-8333-000000000001"
    for path_arg in (
        "/Users/dev/pact-plugin/commands/bootstrap.md",
        "commands/bootstrap.md",
    ):
        res = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                conversationId=conv_cmd,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={"id": "t_cmd_md", "name": "read_file", "args": {"Path": path_arg}},
            ),
            cfg,
        )
        assert res == {"decision": "allow"}
    assert not (repo / ".claude" / "CLAUDE.md").exists()
    assert not (state_root / "teams").exists()
    assert resolve_conversation_role(state_root, session_id=conv_cmd, default_role="unknown")[0] == "unknown"

    # 2. Transient error during run_late_session_start leaves bootstrappedSessionInit=False so retry succeeds
    conv_retry = "d4000002-1111-4222-8333-000000000002"
    session_start_calls = 0

    def flaky_eval(ev: EventV1) -> list[Directive]:
        nonlocal session_start_calls
        if ev.kind == "session.start":
            session_start_calls += 1
            if session_start_calls == 1:
                raise RuntimeError("transient warm glitch")
            return [Directive.inject("late session init ok", target="user", source="session_init")]
        return [Directive.silent()]

    boot_frame = _base_frame(
        "PreInvocation",
        conversationId=conv_retry,
        invocationNum=0,
        lastUserInput="/pact-bootstrap",
        cwd=str(repo),
        workspacePaths=[str(repo)],
    )
    first_out = handle_hook_payload(boot_frame, cfg, evaluator=flaky_eval)
    assert first_out == {}
    assert session_start_calls == 1
    roles_after_fail = json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))
    assert roles_after_fail["sessions"][conv_retry]["role"] == "lead"
    assert roles_after_fail["sessions"][conv_retry]["bootstrappedSessionInit"] is False

    # Retry succeeds and marks bootstrappedSessionInit=True
    retry_out = handle_hook_payload(boot_frame, cfg, evaluator=flaky_eval)
    assert session_start_calls == 2
    assert retry_out == {"injectSteps": [{"systemMessage": {"systemMessage": "late session init ok"}}]}
    roles_after_ok = json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))
    assert roles_after_ok["sessions"][conv_retry]["bootstrappedSessionInit"] is True


def test_cold_r02_n1_n2_whitespace_identity_parity_and_posttooluse_run_command_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cold r02 N1 & N2: whitespace-padded explicit role/agentType parity and PostToolUse run_command Cwd."""
    adapter = AntigravityAdapter()
    state_root = tmp_path / "state"

    # N1: whitespace-padded role / agentType normalize cleanly and match bridge identity check
    ev_ws_lead = adapter.normalize(_base_frame("SessionStart", role=" lead "))
    assert ev_ws_lead.actor.role == "lead" and ev_ws_lead.actor.type == LEAD_AGENT_TYPE

    ev_ws_mate = adapter.normalize(_base_frame("SessionStart", role=" teammate "))
    assert ev_ws_mate.actor.role == "teammate"

    ev_ws_unk = adapter.normalize(_base_frame("SessionStart", role=" unknown "), default_role="lead")
    assert ev_ws_unk.actor.role == "unknown"

    ev_ws_type = adapter.normalize(_base_frame("SessionStart", agentType=" pact-orchestrator "))
    assert ev_ws_type.actor.role == "lead" and ev_ws_type.actor.type == LEAD_AGENT_TYPE

    ev_ws_spec = adapter.normalize(_base_frame("SessionStart", agentType=" pact-backend-coder "))
    assert ev_ws_spec.actor.role == "teammate" and ev_ws_spec.actor.type == "pact-backend-coder"

    # Bridge agrees with adapter: explicit " role ": " lead " runs SessionStart even with default_role="unknown"
    unk_cfg = BridgeConfig(mode="shadow", default_role="unknown", state_root=state_root)
    lead_calls: list[EventV1] = []
    ss_lead = handle_hook_payload(
        _base_frame("SessionStart", conversationId="n1000001-1111-4222-8333-000000000001", role=" lead "),
        unk_cfg,
        evaluator=lambda e: (lead_calls.append(e) or [Directive.inject("ws lead ok", target="user", source="pact")]),
    )
    assert len(lead_calls) == 1 and lead_calls[0].actor.role == "lead"
    assert ss_lead == {"injectSteps": [{"systemMessage": {"systemMessage": "ws lead ok"}}]}

    # Bridge agrees with adapter: explicit "role": " unknown " stays quiet even with default_role="lead"
    lead_cfg = BridgeConfig(mode="shadow", default_role="lead", state_root=state_root)
    unk_calls: list[EventV1] = []
    ss_unk = handle_hook_payload(
        _base_frame("SessionStart", conversationId="n1000002-1111-4222-8333-000000000002", role=" unknown "),
        lead_cfg,
        evaluator=lambda e: (unk_calls.append(e) or [Directive.inject("nope", target="user", source="pact")]),
    )
    assert ss_unk == {}
    assert unk_calls == []

    # N2: PostToolUse run_command propagates Cwd / cwd into event.session.cwd (both tool.post and tool.fail)
    for key in ("Cwd", "cwd"):
        post_ev = adapter.normalize(
            _base_frame(
                "PostToolUse",
                cwd="/workspace/repo",
                toolCall={
                    "id": f"t_post_{key}",
                    "name": "run_command",
                    "args": {"CommandLine": "git status", key: "/workspace/repo/sub"},
                },
            )
        )
        assert post_ev.kind == "tool.post"
        assert post_ev.session.cwd == "/workspace/repo/sub"

        fail_ev = adapter.normalize(
            _base_frame(
                "PostToolUse",
                cwd="/workspace/repo",
                error="exit status 1",
                toolCall={
                    "id": f"t_fail_{key}",
                    "name": "run_command",
                    "args": {"CommandLine": "false", key: "/workspace/repo/sub2"},
                },
            )
        )
        assert fail_ev.kind == "tool.fail"
        assert fail_ev.session.cwd == "/workspace/repo/sub2"

    # R58-C-B1: relative/tilde/tainted run_command Cwd and frame cwd resolve safely against
    # workspacePaths so a non-git hook process CWD (<plugin_root>) never bypasses git_commit_check
    # or triggers FileNotFoundError on benign relative subdirs.
    non_git_plugin_root = tmp_path / "non-git-plugin-root"
    non_git_plugin_root.mkdir()
    r58_repo = tmp_path / "r58-repo"
    _init_git_repo(r58_repo)
    r58_api_dir = r58_repo / "packages" / "api"
    r58_api_dir.mkdir(parents=True)
    (r58_repo / ".env").write_text("SECRET_TOKEN=r58-secret-value\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=r58_repo, check=True, capture_output=True)
    r58_home = tmp_path / "r58-home"
    r58_home_sub = r58_home / "sub"
    r58_home_sub.mkdir(parents=True)
    r58_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=tmp_path / "st-r58",
        python=sys.executable,
        warm_worker=False,
    )

    with monkeypatch.context() as mp_r58:
        mp_r58.chdir(non_git_plugin_root)
        mp_r58.setenv("HOME", str(r58_home))

        # 1) Relative Cwd="." with staged .env in workspacePaths MUST deny (never bypass to plugin_root).
        dot_frame = _base_frame(
            "PreToolUse",
            cwd="",
            workspacePaths=[str(r58_repo)],
            toolCall={
                "id": "t_r58_dot",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m leak", "Cwd": "."},
            },
        )
        dot_res = handle_hook_payload(dot_frame, r58_cfg)
        assert dot_res["decision"] == "deny", dot_res

        # 2) Benign relative Cwd="packages/api" resolves to <repo>/packages/api -> allow (no FileNotFoundError).
        sub_allow_frame = _base_frame(
            "PreToolUse",
            cwd="",
            workspacePaths=[str(r58_repo)],
            toolCall={
                "id": "t_r58_sub_allow",
                "name": "run_command",
                "args": {"CommandLine": "echo hello", "Cwd": "packages/api"},
            },
        )
        sub_allow_res = handle_hook_payload(sub_allow_frame, r58_cfg)
        assert sub_allow_res["decision"] == "allow", sub_allow_res

        # 3) Cwd="~/sub" expands strictly against isolated HOME.
        tilde_frame = _base_frame(
            "PreToolUse",
            cwd="",
            workspacePaths=[str(r58_repo)],
            toolCall={
                "id": "t_r58_tilde",
                "name": "run_command",
                "args": {"CommandLine": "echo ok", "Cwd": "~/sub"},
            },
        )
        tilde_ev = adapter.normalize(tilde_frame, default_role="lead")
        assert tilde_ev.session.cwd == str(r58_home_sub)
        assert handle_hook_payload(tilde_frame, r58_cfg)["decision"] == "allow"

        # 4) R59-B2: Explicit invalid/tainted/whitespace/non-string/unexpandable Cwd on PreToolUse
        #    MUST raise RunCommandCwdError and fail closed ("deny") EVEN ON A CLEAN REPO, while
        #    PostToolUse stays fail-open (keeps session.cwd unchanged, returns {}).
        from pact_harness.adapters.antigravity import (
            ClaudeMdSimulationError,
            RunCommandCwdError,
        )

        r59_clean_repo = tmp_path / "r59-clean-repo"
        _init_git_repo(r59_clean_repo)

        for target_repo in (r58_repo, r59_clean_repo):
            for bad_cwd in (
                "/clean\n/dirty",
                "/tmp/bad\r\n",
                "/clean\x00",
                "   ",
                123,
                False,
                "~nonexistent_user_xyz/foo",
            ):
                bad_cwd_frame = _base_frame(
                    "PreToolUse",
                    cwd=str(target_repo),
                    workspacePaths=[str(target_repo)],
                    toolCall={
                        "id": "t_r59_bad_cwd",
                        "name": "run_command",
                        "args": {"CommandLine": "echo ok", "Cwd": bad_cwd},
                    },
                )
                with pytest.raises(RunCommandCwdError):
                    adapter.normalize(bad_cwd_frame, default_role="lead")
                bad_res = handle_hook_payload(bad_cwd_frame, r58_cfg)
                assert bad_res["decision"] == "deny", (target_repo.name, bad_cwd, bad_res)
                assert "PACT harness unavailable" in str(bad_res.get("reason", "")), bad_res

                post_bad_frame = _base_frame(
                    "PostToolUse",
                    cwd=str(target_repo),
                    workspacePaths=[str(target_repo)],
                    toolCall={
                        "id": "t_r59_post_bad_cwd",
                        "name": "run_command",
                        "args": {"CommandLine": "echo ok", "Cwd": bad_cwd},
                    },
                )
                post_bad_ev = adapter.normalize(post_bad_frame, default_role="lead")
                assert post_bad_ev.session.cwd == str(target_repo), (bad_cwd, post_bad_ev.session.cwd)
                assert handle_hook_payload(post_bad_frame, r58_cfg) == {}

        # R59-B2: Cwd="~/dirty" under HOME="" fails closed on clean repo (PreToolUse), fails open on PostToolUse.
        with monkeypatch.context() as mp_nohome:
            mp_nohome.setenv("HOME", "")
            nohome_pre = _base_frame(
                "PreToolUse",
                cwd=str(r59_clean_repo),
                workspacePaths=[str(r59_clean_repo)],
                toolCall={
                    "id": "t_r59_nohome_tilde",
                    "name": "run_command",
                    "args": {"CommandLine": "echo ok", "Cwd": "~/dirty"},
                },
            )
            with pytest.raises(RunCommandCwdError):
                adapter.normalize(nohome_pre, default_role="lead")
            nohome_res = handle_hook_payload(nohome_pre, r58_cfg)
            assert nohome_res["decision"] == "deny", nohome_res
            nohome_post = {**nohome_pre, "hookEventName": "PostToolUse"}
            assert adapter.normalize(nohome_post, default_role="lead").session.cwd == str(
                r59_clean_repo
            )
            assert handle_hook_payload(nohome_post, r58_cfg) == {}

        # NIT-R60-01 (N17): explicit empty Cwd="" / cwd="" is treated as omitted (no error, keeps session.cwd).
        for empty_key in ("Cwd", "cwd"):
            empty_cwd_frame = _base_frame(
                "PreToolUse",
                cwd=str(r59_clean_repo),
                workspacePaths=[str(r59_clean_repo)],
                toolCall={
                    "id": f"t_r60_empty_{empty_key}",
                    "name": "run_command",
                    "args": {"CommandLine": "echo ok", empty_key: ""},
                },
            )
            empty_ev = adapter.normalize(empty_cwd_frame, default_role="lead")
            assert empty_ev.session.cwd == str(r59_clean_repo)
            assert handle_hook_payload(empty_cwd_frame, r58_cfg)["decision"] == "allow"

        # 5) Relative frame["cwd"] = "." and NIT-R59-01 (M10) tainted frame["cwd"] with valid
        #    workspacePaths=[repo] resolve/fall back to repo and deny staged .env.
        for frame_cwd_val in (".", "/tmp/bad\x00", "~nonexistent_user_xyz/foo"):
            rel_frame_cwd = _base_frame(
                "PreToolUse",
                cwd=frame_cwd_val,
                workspacePaths=[str(r58_repo)],
                toolCall={
                    "id": "t_r58_frame_cwd",
                    "name": "run_command",
                    "args": {"CommandLine": "git commit -m leak"},
                },
            )
            rel_frame_ev = adapter.normalize(rel_frame_cwd, default_role="lead")
            assert rel_frame_ev.session.cwd == str(r58_repo), (frame_cwd_val, rel_frame_ev.session.cwd)
            assert handle_hook_payload(rel_frame_cwd, r58_cfg)["decision"] == "deny"

        # 6) PostToolUse run_command with relative Cwd="packages/api" resolves event.session.cwd to <repo>/packages/api.
        for key in ("Cwd", "cwd"):
            post_rel_ev = adapter.normalize(
                _base_frame(
                    "PostToolUse",
                    cwd="",
                    workspacePaths=[str(r58_repo)],
                    toolCall={
                        "id": f"t_r58_post_rel_{key}",
                        "name": "run_command",
                        "args": {"CommandLine": "echo done", key: "packages/api"},
                    },
                )
            )
            assert post_rel_ev.session.cwd == str(r58_api_dir), (key, post_rel_ev.session.cwd)
            assert post_rel_ev.session.project_dir == str(r58_repo)

        # 7) R59-B2: Unanchored relative Cwd (no absolute cwd/workspacePaths) raises RunCommandCwdError
        #    and denies on PreToolUse, while PostToolUse stays fail-open (".").
        unanchored_pre = {
            "hookEventName": "PreToolUse",
            "conversationId": "r5800001-1111-4222-8333-000000000001",
            "toolCall": {
                "id": "t_r58_unanchored_pre",
                "name": "run_command",
                "args": {"CommandLine": "echo x", "Cwd": "packages/api"},
            },
        }
        with pytest.raises(RunCommandCwdError):
            adapter.normalize(unanchored_pre, default_role="lead")
        assert handle_hook_payload(unanchored_pre, r58_cfg)["decision"] == "deny"
        unanchored_post = {**unanchored_pre, "hookEventName": "PostToolUse"}
        assert adapter.normalize(unanchored_post).session.cwd == "."
        assert handle_hook_payload(unanchored_post, r58_cfg) == {}

        # 8) R59-B1: Symlink-before-".." kernel chdir(2) parity, ELOOP fail-closed,
        #    non-collapsing missing/.., and CLAUDE.md symlink-ancestor preservation.
        r59_ws = tmp_path / "r59-ws"
        r59_ws.mkdir()
        r59_dirty = tmp_path / "r59-dirty"
        _init_git_repo(r59_dirty)
        (r59_dirty / ".env").write_text("SECRET=r59-b1-dirty\n", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".env"], cwd=r59_dirty, check=True, capture_output=True)
        r59_dirty_nested = r59_dirty / "nested"
        r59_dirty_nested.mkdir()
        r59_dirty_sibling = r59_dirty / "dirty-repo"
        _init_git_repo(r59_dirty_sibling)
        (r59_dirty_sibling / ".env").write_text("SECRET=r59-b1-sib\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", "-f", ".env"], cwd=r59_dirty_sibling, check=True, capture_output=True
        )
        r59_ws_link = r59_ws / "link"
        r59_ws_link.symlink_to(r59_dirty_nested)
        r59_home_link = r58_home / "link"
        r59_home_link.symlink_to(r59_dirty_nested)
        r59_loop = r59_ws / "loop"
        r59_loop.symlink_to(r59_loop)

        # (8a) Cwd="/ws/link/..", Cwd="link/..", and Cwd="~/link/.." all land in r59_dirty -> deny!
        #      MIN-R60-01 (N09): assert exact canonical string equality (zero uncollapsed "..").
        for sym_cwd in (f"{r59_ws}/link/..", "link/..", "~/link/.."):
            sym_frame = _base_frame(
                "PreToolUse",
                cwd=str(r59_ws),
                workspacePaths=[str(r59_ws)],
                toolCall={
                    "id": "t_r59_sym_dotdot",
                    "name": "run_command",
                    "args": {"CommandLine": "git commit -m leak", "Cwd": sym_cwd},
                },
            )
            sym_ev = adapter.normalize(sym_frame, default_role="lead")
            assert sym_ev.session.cwd == str(r59_dirty.resolve()), (sym_cwd, sym_ev.session.cwd)
            assert ".." not in sym_ev.session.cwd.split("/")
            sym_res = handle_hook_payload(sym_frame, r58_cfg)
            assert sym_res["decision"] == "deny", (sym_cwd, sym_res)

        # (8b) Symlinked workspacePaths=["/ws/link"] + Cwd="../dirty-repo" -> r59_dirty_sibling -> deny!
        sym_ws_frame = _base_frame(
            "PreToolUse",
            cwd="",
            workspacePaths=[str(r59_ws_link)],
            toolCall={
                "id": "t_r59_sym_ws_dotdot",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m leak", "Cwd": "../dirty-repo"},
            },
        )
        sym_ws_ev = adapter.normalize(sym_ws_frame, default_role="lead")
        assert sym_ws_ev.session.cwd == str(r59_dirty_sibling.resolve()), sym_ws_ev.session.cwd
        assert ".." not in sym_ws_ev.session.cwd.split("/")
        assert handle_hook_payload(sym_ws_frame, r58_cfg)["decision"] == "deny"

        # (8c) frame["cwd"]="/ws/link/..": preserves ".." (trips _has_symlink_ancestor on CLAUDE.md!)
        #      AND checks r59_dirty on run_command both without Cwd and with Cwd=".".
        for opt_args in (
            {"CommandLine": "git commit -m leak"},
            {"CommandLine": "git commit -m leak", "Cwd": "."},
        ):
            fcwd_sym_frame = _base_frame(
                "PreToolUse",
                cwd=f"{r59_ws}/link/..",
                workspacePaths=[str(r59_ws)],
                toolCall={"id": "t_r59_fcwd_sym", "name": "run_command", "args": opt_args},
            )
            fcwd_sym_ev = adapter.normalize(fcwd_sym_frame, default_role="lead")
            if "Cwd" not in opt_args:
                assert fcwd_sym_ev.session.cwd == f"{r59_ws}/link/..", fcwd_sym_ev.session.cwd
            assert handle_hook_payload(fcwd_sym_frame, r58_cfg)["decision"] == "deny", opt_args

        (r59_dirty / "CLAUDE.md").write_text("# Pins\n- existing\n", encoding="utf-8")
        claude_sym_frame = _base_frame(
            "PreToolUse",
            cwd=f"{r59_ws}/link/..",
            workspacePaths=[str(r59_ws)],
            toolCall={
                "id": "t_r59_claude_sym",
                "name": "write_file",
                "args": {"Path": "CLAUDE.md", "Content": "- injected\n", "Append": True},
            },
        )
        with pytest.raises(ClaudeMdSimulationError, match="symlinked CLAUDE.md"):
            adapter.normalize(claude_sym_frame, default_role="lead")
        pin_enf_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("pin_caps_gate",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=tmp_path / "st-r59-pin",
            python=sys.executable,
            warm_worker=False,
        )
        assert handle_hook_payload(claude_sym_frame, pin_enf_cfg)["decision"] == "deny"

        # (8d) Missing subdir before ".." (Cwd="/ws/missing/..") MUST NOT collapse lexically to clean /ws!
        missing_dotdot_frame = _base_frame(
            "PreToolUse",
            cwd=str(r59_ws),
            workspacePaths=[str(r59_ws)],
            toolCall={
                "id": "t_r59_missing_dotdot",
                "name": "run_command",
                "args": {"CommandLine": "echo ok", "Cwd": f"{r59_ws}/missing/.."},
            },
        )
        missing_ev = adapter.normalize(missing_dotdot_frame, default_role="lead")
        assert missing_ev.session.cwd == f"{r59_ws}/missing/..", missing_ev.session.cwd
        assert handle_hook_payload(missing_dotdot_frame, r58_cfg)["decision"] == "deny"

        # (8e) MIN-R60-01 (N13): Symlink loop (ELOOP) both directly and with trailing "/.."
        #      raises RunCommandCwdError -> deny on PreToolUse, fails open on PostToolUse.
        for loop_cwd in (str(r59_loop), f"{r59_loop}/.."):
            loop_pre = _base_frame(
                "PreToolUse",
                cwd=str(r59_ws),
                workspacePaths=[str(r59_ws)],
                toolCall={
                    "id": "t_r59_eloop",
                    "name": "run_command",
                    "args": {"CommandLine": "echo ok", "Cwd": loop_cwd},
                },
            )
            with pytest.raises(RunCommandCwdError, match="symlink loop"):
                adapter.normalize(loop_pre, default_role="lead")
            assert handle_hook_payload(loop_pre, r58_cfg)["decision"] == "deny", loop_cwd
            loop_post = {**loop_pre, "hookEventName": "PostToolUse"}
            assert adapter.normalize(loop_post, default_role="lead").session.cwd == str(r59_ws)
            assert handle_hook_payload(loop_post, r58_cfg) == {}

        # (8f) R60-C-B1: Non-directory component before ".." (regular file, symlink-to-file,
        #      ENAMETOOLONG) MUST NOT fold lexically via realpath(strict=True); preserves ".."
        #      so PreToolUse denies, PostToolUse stays fail-open, and _trusted_roots excludes it.
        from pact_harness.adapters import antigravity as ag_mod
        from pact_harness.adapters import antigravity_bridge as bridge_mod
        from pact_harness.adapters.base import AdapterContext
        from pact_harness.mcp import board as board_mod

        (r59_dirty / "file.txt").write_text("not a dir\n", encoding="utf-8")
        (r59_clean_repo / "README.md").write_text("clean readme\n", encoding="utf-8")
        sym_to_clean_readme = r59_dirty / "sym_to_clean_readme"
        sym_to_clean_readme.symlink_to(r59_clean_repo / "README.md")
        for enotdir_cwd in (
            f"{r59_dirty}/file.txt/..",
            f"{sym_to_clean_readme}/..",
            f"{r59_ws}/{'a' * 300}/..",
        ):
            enotdir_pre = _base_frame(
                "PreToolUse",
                cwd=str(r59_dirty),
                workspacePaths=[str(r59_dirty)],
                toolCall={
                    "id": "t_r60_enotdir",
                    "name": "run_command",
                    "args": {"CommandLine": "echo ok", "Cwd": enotdir_cwd},
                },
            )
            enotdir_ev = adapter.normalize(enotdir_pre, default_role="lead")
            assert enotdir_ev.session.cwd == enotdir_cwd, (enotdir_cwd, enotdir_ev.session.cwd)
            assert ".." in enotdir_ev.session.cwd.split("/")
            assert handle_hook_payload(enotdir_pre, r58_cfg)["decision"] == "deny", enotdir_cwd
            enotdir_post = {**enotdir_pre, "hookEventName": "PostToolUse"}
            enotdir_post_ev = adapter.normalize(enotdir_post, default_role="lead")
            assert enotdir_post_ev.session.cwd == enotdir_cwd
            assert handle_hook_payload(enotdir_post, r58_cfg) == {}
        trusted_enotdir, raw_enotdir = ag_mod._trusted_roots([f"{r59_clean_repo}/README.md/.."])
        assert r59_clean_repo.resolve() not in trusted_enotdir
        assert raw_enotdir == ()

        # 9) R59-B3: Never .strip() leading/trailing whitespace in Cwd/cwd (POSIX chdir(2) parity).
        r59_lead_space_repo = r59_ws / " " / "tmp" / "clean"
        r59_lead_space_repo.mkdir(parents=True)
        _init_git_repo(r59_lead_space_repo)
        (r59_lead_space_repo / ".env").write_text("SECRET=lead-space\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", "-f", ".env"], cwd=r59_lead_space_repo, check=True, capture_output=True
        )
        lead_space_frame = _base_frame(
            "PreToolUse",
            cwd=str(r59_ws),
            workspacePaths=[str(r59_ws)],
            toolCall={
                "id": "t_r59_lead_space",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m leak", "Cwd": " /tmp/clean"},
            },
        )
        lead_space_ev = adapter.normalize(lead_space_frame, default_role="lead")
        assert lead_space_ev.session.cwd == f"{r59_ws}/ /tmp/clean", lead_space_ev.session.cwd
        assert handle_hook_payload(lead_space_frame, r58_cfg)["decision"] == "deny"

        r59_lead_tilde_repo = r59_ws / " ~" / "clean"
        r59_lead_tilde_repo.mkdir(parents=True)
        _init_git_repo(r59_lead_tilde_repo)
        (r59_lead_tilde_repo / ".env").write_text("SECRET=lead-tilde\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", "-f", ".env"], cwd=r59_lead_tilde_repo, check=True, capture_output=True
        )
        (r58_home / "clean").mkdir(exist_ok=True)
        lead_tilde_frame = _base_frame(
            "PreToolUse",
            cwd=str(r59_ws),
            workspacePaths=[str(r59_ws)],
            toolCall={
                "id": "t_r59_lead_tilde",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m leak", "Cwd": " ~/clean"},
            },
        )
        lead_tilde_ev = adapter.normalize(lead_tilde_frame, default_role="lead")
        assert lead_tilde_ev.session.cwd == f"{r59_ws}/ ~/clean", lead_tilde_ev.session.cwd
        assert handle_hook_payload(lead_tilde_frame, r58_cfg)["decision"] == "deny"

        r59_trail_space_repo = tmp_path / "r59-trail-repo "
        r59_trail_space_repo.mkdir()
        _init_git_repo(r59_trail_space_repo)
        (r59_trail_space_repo / ".env").write_text("SECRET=trail-space\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", "-f", ".env"], cwd=r59_trail_space_repo, check=True, capture_output=True
        )
        trail_space_frame = _base_frame(
            "PreToolUse",
            cwd=str(r59_ws),
            workspacePaths=[str(r59_ws)],
            toolCall={
                "id": "t_r59_trail_space",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m leak", "Cwd": str(r59_trail_space_repo)},
            },
        )
        trail_space_ev = adapter.normalize(trail_space_frame, default_role="lead")
        assert trail_space_ev.session.cwd == str(r59_trail_space_repo)
        assert handle_hook_payload(trail_space_frame, r58_cfg)["decision"] == "deny"

        # 10) R60-C-S1: Sibling dirs "r60-proj" and "r60-proj " preserve trailing spaces across
        #     bridge path helpers and real Board(namespace="antigravity") with zero cross-project leak.
        r60_proj_plain = tmp_path / "r60-proj"
        r60_proj_space = tmp_path / "r60-proj "
        r60_proj_plain.mkdir()
        r60_proj_space.mkdir()
        assert bridge_mod._project_dir_from_payload({"workspacePaths": [str(r60_proj_space)]}) == str(
            r60_proj_space
        )
        assert bridge_mod._normalize_project_key(str(r60_proj_space)) == str(
            r60_proj_space.resolve()
        )
        assert bridge_mod._normalize_project_key(str(r60_proj_space)) != bridge_mod._normalize_project_key(
            str(r60_proj_plain)
        )
        assert bridge_mod._sanitize_project_dir(str(r60_proj_space)) == str(r60_proj_space)
        assert bridge_mod._normalize_team_cwd(str(r60_proj_space)) == str(r60_proj_space.resolve())
        assert bridge_mod._project_dir_from_payload({"cwd": " /tmp/clean"}) is None
        assert bridge_mod._normalize_project_key(" /tmp/clean") is None
        assert bridge_mod._sanitize_project_dir(" /tmp/clean") is None
        assert bridge_mod._sanitize_project_dir("/tmp/bad\n") is None

        st_r60_sp = tmp_path / "st-r60-space"
        leg_plain = tmp_path / "leg-r60-plain"
        leg_space = tmp_path / "leg-r60-space"
        board_sp = board_mod.Board(st_r60_sp, namespace="antigravity")
        sid_plain = "aa600001-1111-4111-8111-000000000001"
        sid_space = "aa600002-1111-4111-8111-000000000002"
        t_plain = board_sp.create_team(
            project_dir=str(r60_proj_plain),
            session_id=sid_plain,
            team="team-plain",
            legacy_root=str(leg_plain),
        )
        lead_plain = {
            "project_dir": str(r60_proj_plain),
            "session_id": sid_plain,
            "team": t_plain["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": t_plain["token"]},
        }
        a_plain = board_sp.add_member(lead_plain, name="alice", agent_type="pact-backend-coder")
        a_plain_ctx = {
            "project_dir": str(r60_proj_plain),
            "session_id": sid_plain,
            "team": t_plain["team"]["name"],
            "actor": {"role": "teammate", "name": "alice", "token": a_plain["token"]},
        }
        board_sp.send_message(lead_plain, to="alice", message="PRIVATE-plain")

        t_space = board_sp.create_team(
            project_dir=str(r60_proj_space),
            session_id=sid_space,
            team="team-space",
            legacy_root=str(leg_space),
        )
        lead_space_ctx = {
            "project_dir": str(r60_proj_space),
            "session_id": sid_space,
            "team": t_space["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": t_space["token"]},
        }
        a_space = board_sp.add_member(lead_space_ctx, name="alice", agent_type="pact-backend-coder")
        a_space_ctx = {
            "project_dir": str(r60_proj_space),
            "session_id": sid_space,
            "team": t_space["team"]["name"],
            "actor": {"role": "teammate", "name": "alice", "token": a_space["token"]},
        }
        board_sp.send_message(lead_space_ctx, to="alice", message="PRIVATE-space")

        sp_steps, sp_ack = bridge_mod._drain_board_messages(
            st_r60_sp,
            project_dir=str(r60_proj_space),
            board_session_id=sid_space,
            role="teammate",
            agent_type="pact-backend-coder",
            agent_name="alice",
            agent_name_source="explicit",
            resolved=True,
            identity_source="post_tool_use",
        )
        assert any("PRIVATE-space" in s["systemMessage"]["systemMessage"] for s in sp_steps), sp_steps
        assert not any("PRIVATE-plain" in s["systemMessage"]["systemMessage"] for s in sp_steps), sp_steps
        assert sp_ack is not None
        sp_ack()
        assert board_sp.list_messages(a_space_ctx, unread_only=True)["messages"] == []
        assert len(board_sp.list_messages(a_plain_ctx, unread_only=True)["messages"]) == 1

        # 11) R60-C-S2: _first_valid_workspace_path scans past NUL/relative/unexpandable entries,
        #     falls back cleanly to valid cwd or (".", "."), and keeps hook_env() NUL-free.
        ev_ws_scan1 = adapter.normalize(
            {
                "hookEventName": "SessionStart",
                "conversationId": "aa600010-1111-4111-8111-000000000010",
                "workspacePaths": ["/bad\x00ws", str(r58_repo)],
            }
        )
        assert (ev_ws_scan1.session.cwd, ev_ws_scan1.session.project_dir) == (
            str(r58_repo),
            str(r58_repo),
        )
        ev_ws_scan2 = adapter.normalize(
            {
                "hookEventName": "SessionStart",
                "conversationId": "aa600011-1111-4111-8111-000000000011",
                "cwd": "packages/api",
                "workspacePaths": ["rel/ws", "~nonexistent_xyz/ws", str(r58_repo)],
            }
        )
        assert (ev_ws_scan2.session.cwd, ev_ws_scan2.session.project_dir) == (
            str(r58_api_dir),
            str(r58_repo),
        )
        ev_ws_scan3 = adapter.normalize(
            {
                "hookEventName": "SessionStart",
                "conversationId": "aa600012-1111-4111-8111-000000000012",
                "cwd": str(r58_repo),
                "workspacePaths": ["/bad\x00ws"],
            }
        )
        assert (ev_ws_scan3.session.cwd, ev_ws_scan3.session.project_dir) == (
            str(r58_repo),
            str(r58_repo),
        )
        ev_ws_scan4 = adapter.normalize(
            {
                "hookEventName": "SessionStart",
                "conversationId": "aa600013-1111-4111-8111-000000000013",
                "workspacePaths": ["/bad\x00ws"],
            }
        )
        assert (ev_ws_scan4.session.cwd, ev_ws_scan4.session.project_dir) == (".", ".")
        hook_env_r60 = adapter.hook_env(
            ev_ws_scan4,
            AdapterContext(
                state_root=tmp_path / "st-r60-env",
                plugin_root=plugin_root(),
                harness_pid=os.getpid(),
            ),
        )
        assert all("\x00" not in str(v) for v in hook_env_r60.values.values())
        bad_ws_rel_cmd = {
            "hookEventName": "PreToolUse",
            "conversationId": "aa600014-1111-4111-8111-000000000014",
            "workspacePaths": ["/bad\x00ws"],
            "toolCall": {
                "id": "t_r60_bad_ws_rel",
                "name": "run_command",
                "args": {"CommandLine": "echo ok", "Cwd": "packages/api"},
            },
        }
        with pytest.raises(RunCommandCwdError):
            adapter.normalize(bad_ws_rel_cmd, default_role="lead")
        assert handle_hook_payload(bad_ws_rel_cmd, r58_cfg)["decision"] == "deny"


# ─── Cycle 3 Regression Coverage ─────────────────────────────────────────────


def test_r03_blk01_invalid_utf8_and_surrogate_stdin_fail_closed(tmp_path: Path) -> None:
    """R03-BLK-01: invalid UTF-8 bytes and lone surrogates fail closed on PreToolUse at exit 0."""
    enforced_cfg = tmp_path / "enforced.json"
    enforced_cfg.write_text(
        json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"]}),
        encoding="utf-8",
    )
    pure_shadow_cfg = tmp_path / "pure-shadow.json"
    pure_shadow_cfg.write_text(
        json.dumps({"mode": "shadow", "enforceGates": []}),
        encoding="utf-8",
    )

    # 1. Invalid UTF-8 bytes with and without --event PreToolUse via TextIOWrapper
    for raw_bytes, argv in [
        (b'{"hookEventName":"PreToolUse","bad":\xff}', ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        (b'{"hookEventName":"PreToolUse","bad":\xff}', ["--config", str(enforced_cfg)]),
        (b"\xff\xfe\xfd", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
    ]:
        in_stream = io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8")
        out = io.StringIO()
        rc = run_cli_hook(argv, stdin=in_stream, stdout=out, stderr=io.StringIO())
        assert rc == 0
        parsed = json.loads(out.getvalue())
        assert parsed["decision"] == "deny"
        assert "PACT harness unavailable:" in parsed["reason"]

    # 2. Lone surrogate inside StringIO (no .buffer) fails closed on PreToolUse
    for surrogate_text, argv in [
        ("\ud800", ["--config", str(enforced_cfg), "--event", "PreToolUse"]),
        ('{"hookEventName":"PreToolUse","s":"\ud800"}', ["--config", str(enforced_cfg)]),
    ]:
        out_sur = io.StringIO()
        rc_sur = run_cli_hook(argv, stdin=io.StringIO(surrogate_text), stdout=out_sur, stderr=io.StringIO())
        assert rc_sur == 0
        parsed_sur = json.loads(out_sur.getvalue())
        assert parsed_sur["decision"] == "deny"
        assert "PACT harness unavailable:" in parsed_sur["reason"]

    # 3. Pure shadow (no gate enforced) allows on invalid UTF-8 PreToolUse
    out_sh = io.StringIO()
    rc_sh = run_cli_hook(
        ["--config", str(pure_shadow_cfg), "--event", "PreToolUse"],
        stdin=io.TextIOWrapper(io.BytesIO(b"\xff\xfe\xfd"), encoding="utf-8"),
        stdout=out_sh,
        stderr=io.StringIO(),
    )
    assert rc_sh == 0
    assert json.loads(out_sh.getvalue()) == {"decision": "allow"}

    # 4. Non-PreToolUse invalid UTF-8 returns {} at exit 0
    for raw_bytes, argv in [
        (b'{"hookEventName":"SessionStart","bad":\xff}', ["--config", str(enforced_cfg)]),
        (b"\xff\xfe\xfd", ["--config", str(enforced_cfg), "--event", "SessionStart"]),
    ]:
        out_non = io.StringIO()
        rc_non = run_cli_hook(
            argv,
            stdin=io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8"),
            stdout=out_non,
            stderr=io.StringIO(),
        )
        assert rc_non == 0
        assert json.loads(out_non.getvalue()) == {}

    # 5. Real subprocess piping invalid UTF-8 bytes into `pact antigravity hook`
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    sub_env = {**os.environ, "PYTHONPATH": src_root}
    proc = subprocess.run(
        [
            sys.executable,
            "-P",
            "-m",
            "pact_harness",
            "antigravity",
            "hook",
            "--config",
            str(enforced_cfg),
            "--event",
            "PreToolUse",
        ],
        input=b'{"hookEventName":"PreToolUse","bad":\xff}',
        capture_output=True,
        env=sub_env,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    sub_parsed = json.loads(proc.stdout.decode("utf-8").strip())
    assert sub_parsed["decision"] == "deny"


def test_r03_blk02_real_pin_caps_gate_crlf_multi_hunk_denies(tmp_path: Path) -> None:
    """R03-BLK-02: CRLF .claude/CLAUDE.md multi-hunk edits still trigger real pin_caps_gate denials."""
    repo = tmp_path / "repo-crlf"
    state_root = tmp_path / "state-crlf"
    _init_git_repo(repo)
    conv_id = "c3000001-1111-4222-8333-000000000001"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    # (a) CRLF cumulative pin COUNT: 11 existing pins + 2 hunks adding pins 12 & 13 -> DENY
    eleven_pins = "\n\n".join(
        f"<!-- pinned: 2026-12-01 -->\n### Existing Pin {i}\nBody {i}."
        for i in range(1, 12)
    )
    doc_11_lf = base_doc.replace(
        "## Pinned Context\n",
        f"## Pinned Context\n\n{eleven_pins}\n\nSLOT_A\n\nSLOT_B\n",
        1,
    )
    claude_md.write_bytes(doc_11_lf.replace("\n", "\r\n").encode("utf-8"))
    assert b"\r\n" in claude_md.read_bytes()

    pin12 = "<!-- pinned: 2026-12-09 -->\n### Pin Twelve\nBody 12."
    pin13 = "<!-- pinned: 2026-12-09 -->\n### Pin Thirteen\nBody 13."

    deny_cnt_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_crlf_cnt_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "SLOT_A", "Replacement": pin12},
                        {"Target": "SLOT_B", "Replacement": pin13},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_cnt_ef["decision"] == "deny"

    deny_cnt_mr = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_crlf_cnt_mr",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {"TargetContent": "SLOT_A", "ReplacementContent": pin12},
                        {"TargetContent": "SLOT_B", "ReplacementContent": pin13},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_cnt_mr["decision"] == "deny"

    # (b) CRLF cumulative pin SIZE: 800 + 800 = 1600 > 1500 chars -> DENY
    doc_size_lf = base_doc.replace(
        "## Pinned Context\n",
        "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Grow Pin\nPART_ONE\nPART_TWO\n",
        1,
    )
    claude_md.write_bytes(doc_size_lf.replace("\n", "\r\n").encode("utf-8"))
    assert b"\r\n" in claude_md.read_bytes()

    deny_sz_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_crlf_sz_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "PART_ONE", "Replacement": "A" * 800},
                        {"Target": "PART_TWO", "Replacement": "B" * 800},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_sz_ef["decision"] == "deny"

    deny_sz_mr = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_crlf_sz_mr",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {"TargetContent": "PART_ONE", "ReplacementContent": "A" * 800},
                        {"TargetContent": "PART_TWO", "ReplacementContent": "B" * 800},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_sz_mr["decision"] == "deny"


def test_cold_r03_s5_s6_n7_n9_lookup_skill_bootstrap_lead_eviction_errno_and_bool_inv(
    tmp_path: Path,
) -> None:
    """Cold r03 S5/S6/N7/N9: lookup_skill Claim-on-Bootstrap, >200 subagent lead survival, errno word-boundary, bool invocationNum."""
    # N7: _is_socket_connect_failure enforces word boundaries on errno codes
    assert _is_socket_connect_failure("warm worker unreachable: [Errno 2] No such file") is True
    assert _is_socket_connect_failure("warm worker unreachable: [Errno 61] Connection refused") is True
    assert _is_socket_connect_failure("warm worker unreachable: [Errno 111] Connection refused") is True
    assert _is_socket_connect_failure("warm worker unreachable: [Errno 22] Invalid argument") is False
    assert _is_socket_connect_failure("warm worker unreachable: [Errno 24] Too many open files") is False

    # N9: _is_bootstrap_prompt_trigger rejects boolean False (since False == 0 in Python)
    assert _is_bootstrap_prompt_trigger({"invocationNum": False, "lastUserInput": "/pact-bootstrap"}) is False
    assert _is_bootstrap_prompt_trigger({"invocationNum": True, "lastUserInput": "/pact-bootstrap"}) is False
    assert _is_bootstrap_prompt_trigger({"invocationNum": 0, "lastUserInput": "/pact-bootstrap"}) is True
    assert _is_bootstrap_prompt_trigger({"lastUserInput": "/pact-bootstrap"}) is True

    # S5: lookup_skill / lookup_skills Claim-on-Bootstrap (accepts pact-bootstrap, rejects unrelated skills)
    assert _is_bootstrap_read_trigger({"toolCall": {"name": "lookup_skill", "args": {"skill_name": "pact-bootstrap"}}}) is True
    assert _is_bootstrap_read_trigger({"toolCall": {"name": "lookup_skills", "args": {"skill_names": ["pact-memory", "pact-bootstrap"]}}}) is True
    assert _is_bootstrap_read_trigger({"toolCall": {"name": "lookup_skill", "args": {"skill_name": "pact-memory"}}}) is False
    assert _is_bootstrap_read_trigger({"toolCall": {"name": "lookup_skills", "args": {"skill_names": ["pact-coding-standards"]}}}) is False

    repo = tmp_path / "repo-s5"
    _init_git_repo(repo)
    for idx, tool_name, tool_args in [
        (1, "lookup_skill", {"skill_name": "pact-bootstrap"}),
        (2, "lookup_skills", {"skill_names": ["pact-memory", "pact-bootstrap"]}),
    ]:
        sr = tmp_path / f"state-s5-{idx}"
        conv = f"e500000{idx}-1111-4222-8333-00000000000{idx}"
        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            plugin_root=plugin_root(),
            state_root=sr,
            python=sys.executable,
        )
        res = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                conversationId=conv,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={"id": f"t_lk_{idx}", "name": tool_name, "args": tool_args},
            ),
            cfg,
        )
        assert res == {"decision": "allow"}
        roles_doc = json.loads(roles_state_path(sr).read_text(encoding="utf-8"))
        assert roles_doc["sessions"][conv]["role"] == "lead"
        assert roles_doc["sessions"][conv]["bootstrappedSessionInit"] is True

    # Unrelated lookup_skill does NOT promote
    sr_neg = tmp_path / "state-s5-neg"
    conv_neg = "e5000009-1111-4222-8333-000000000009"
    cfg_neg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        plugin_root=plugin_root(),
        state_root=sr_neg,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_neg,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={"id": "t_lk_neg", "name": "lookup_skill", "args": {"skill_name": "pact-memory"}},
        ),
        cfg_neg,
    )
    assert resolve_conversation_role(sr_neg, session_id=conv_neg, default_role="unknown")[0] == "unknown"

    # S6: active lead spawning >200 subagents (210 > MAX_ROLES_ENTRIES) is NEVER evicted; stale updatedAt refreshes
    assert MAX_ROLES_ENTRIES == 200
    sr_s6 = tmp_path / "state-s6"
    lead_id = "e6000000-1111-4222-8333-000000000000"
    base_ts = 1_700_000_000.0
    claim_lead_role(
        sr_s6,
        session_id=lead_id,
        project_dir=str(repo),
        mark_session_init=True,
        now=base_ts,
    )
    for i in range(1, 211):
        t_spawn = base_ts + 1.0 + i * 10.0
        record_spawn_window(
            sr_s6,
            lead_session_id=lead_id,
            project_dir=str(repo),
            agent_type="pact-backend-coder",
            now=t_spawn,
        )
        child_id = f"e6{i:06d}-1111-4222-8333-000000000000"
        role, _atype, _boot = resolve_conversation_role(
            sr_s6,
            session_id=child_id,
            project_dir=str(repo),
            default_role="unknown",
            now=t_spawn + 0.5,
        )
        assert role == "teammate"

    roles_after = json.loads(roles_state_path(sr_s6).read_text(encoding="utf-8"))
    assert len(roles_after["sessions"]) <= MAX_ROLES_ENTRIES
    assert lead_id in roles_after["sessions"], "active lead must never be evicted after >200 subagents"
    assert roles_after["sessions"][lead_id]["role"] == "lead"

    # Stale lead updatedAt (> 60s old) refreshes on resolve_conversation_role
    old_updated = roles_after["sessions"][lead_id]["updatedAt"]
    later_ts = float(old_updated) + 120.0
    role_refreshed, _, _ = resolve_conversation_role(
        sr_s6,
        session_id=lead_id,
        project_dir=str(repo),
        default_role="unknown",
        now=later_ts,
    )
    assert role_refreshed == "lead"
    roles_refreshed = json.loads(roles_state_path(sr_s6).read_text(encoding="utf-8"))
    assert roles_refreshed["sessions"][lead_id]["updatedAt"] == later_ts


# ─── Cycle 4 Regression Coverage ─────────────────────────────────────────────


def test_r04_blk02_edit_file_protobuf_default_empty_target_with_edits_and_blank_file_init(
    tmp_path: Path,
) -> None:
    """R04-BLK-02: protobuf-default Target='' + Edits=[...] is not dropped and triggers real pin_caps_gate."""
    # 1. Unit checks: Target='' with single-hunk Edits populates old_string/new_string from Edits[0]
    norm_single = normalize_tool_arguments(
        "edit_file",
        {
            "Path": "/repo/.claude/CLAUDE.md",
            "Target": "",
            "Replacement": "",
            "Edits": [{"Target": "old-anchor", "Replacement": "new-anchor"}],
        },
        "Edit",
    )
    assert norm_single["old_string"] == "old-anchor"
    assert norm_single["new_string"] == "new-anchor"
    assert norm_single["replace_all"] is True

    # True blank-file initialization (Target='' with NO Edits) is still preserved
    norm_blank = normalize_tool_arguments(
        "edit_file",
        {"Path": "/repo/new.py", "Target": "", "Replacement": "init = 1\n"},
        "Edit",
    )
    assert norm_blank["old_string"] == ""
    assert norm_blank["new_string"] == "init = 1\n"
    assert norm_blank["replace_all"] is True

    # 2. Real vendored pin_caps_gate.py seam test: protobuf-default Target='' + Edits=[...] MUST deny
    repo = tmp_path / "repo-r04-blk02"
    state_root = tmp_path / "state-r04-blk02"
    _init_git_repo(repo)
    conv_id = "c4000001-1111-4222-8333-000000000001"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    # (a) Single-hunk Edits with protobuf-default Target="" / Replacement="" exceeding size cap
    seed_pin = "<!-- pinned: 2026-12-01 -->\n### Anchor Pin\nSmall body.\n"
    oversized_pin = "<!-- pinned: 2026-12-09 -->\n### Anchor Pin\n" + ("X" * 1700) + "\n"
    claude_md.write_text(
        base_doc.replace("## Pinned Context\n", f"## Pinned Context\n\n{seed_pin}\n", 1),
        encoding="utf-8",
    )
    deny_single = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_proto_single",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Target": "",
                    "Replacement": "",
                    "Edits": [{"Target": seed_pin, "Replacement": oversized_pin}],
                },
            },
        ),
        cfg,
    )
    assert deny_single["decision"] == "deny"
    assert "1500" in deny_single["reason"] or "pin" in deny_single["reason"].lower()

    # (b) Multi-hunk Edits with protobuf-default Target="" / Replacement="" exceeding 12-pin count cap
    eleven_pins = "\n\n".join(
        f"<!-- pinned: 2026-12-01 -->\n### Pin {i}\nBody {i}."
        for i in range(1, 12)
    )
    claude_md.write_text(
        base_doc.replace(
            "## Pinned Context\n",
            f"## Pinned Context\n\n{eleven_pins}\n\nSLOT_A\n\nSLOT_B\n",
            1,
        ),
        encoding="utf-8",
    )
    pin12 = "<!-- pinned: 2026-12-09 -->\n### Pin 12\nBody 12."
    pin13 = "<!-- pinned: 2026-12-09 -->\n### Pin 13\nBody 13."
    deny_multi = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_proto_multi",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Target": "",
                    "Replacement": "",
                    "Edits": [
                        {"Target": "SLOT_A", "Replacement": pin12},
                        {"Target": "SLOT_B", "Replacement": pin13},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_multi["decision"] == "deny"
    assert "12" in deny_multi["reason"] or "cap" in deny_multi["reason"].lower()


def test_cold_r04_s1_multi_replace_line_slicing_decoy_and_bottom_to_top_stability(
    tmp_path: Path,
) -> None:
    """Cold r04 S1: multi_replace_file_content StartLine/EndLine targets inside Pinned Context despite identical decoy."""
    repo = tmp_path / "repo-r04-s1"
    state_root = tmp_path / "state-r04-s1"
    _init_git_repo(repo)
    conv_id = "c4000002-1111-4222-8333-000000000002"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    # Identical decoy line near top outside PACT_MANAGED, plus two identical target lines inside Pinned Context
    doc = (
        "# Top Notes\n"
        "SHARED_LINE\n\n"
        + base_doc.replace(
            "## Pinned Context\n",
            "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Sliced Pin\nSHARED_LINE\nMID_SPACER\nSHARED_LINE\n",
            1,
        )
    )
    claude_md.write_text(doc, encoding="utf-8")
    lines = doc.splitlines()
    shared_line_nums = [idx + 1 for idx, line in enumerate(lines) if line == "SHARED_LINE"]
    assert len(shared_line_nums) == 3
    decoy_ln, pin_ln_1, pin_ln_2 = shared_line_nums

    # Multi-line chunk 1 (800+ chars across 6 lines) + chunk 2 (800+ chars) -> > 1500 chars total.
    # If applied top-to-bottom instead of bottom-to-top, chunk 1 would shift pin_ln_2 out of range.
    multiline_expand_1 = "\n".join(f"LINE_{k}_" + ("A" * 140) for k in range(6))
    expand_2 = "SECOND_" + ("B" * 800)

    ranged_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_ranged_s1",
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": str(claude_md),
                "ReplacementChunks": [
                    {
                        "StartLine": pin_ln_1,
                        "EndLine": pin_ln_1,
                        "TargetContent": "SHARED_LINE",
                        "ReplacementContent": multiline_expand_1,
                        "AllowMultiple": False,
                    },
                    {
                        "StartLine": pin_ln_2,
                        "EndLine": pin_ln_2,
                        "TargetContent": "SHARED_LINE",
                        "ReplacementContent": expand_2,
                        "AllowMultiple": False,
                    },
                ],
            },
        },
    )

    # Verify cumulative simulation preserved decoy line untouched and updated BOTH pinned lines
    sim_events = normalize_events(ranged_frame, default_role="lead")
    assert len(sim_events) == 1
    assert sim_events[0].tool is not None
    sim_after = sim_events[0].tool.input["new_string"]
    assert sim_after.splitlines()[decoy_ln - 1] == "SHARED_LINE"
    assert multiline_expand_1 in sim_after
    assert expand_2 in sim_after

    # Real vendored pin_caps_gate.py denies the ranged cumulative growth (> 1500 chars)
    denied = handle_hook_payload(ranged_frame, cfg)
    assert denied["decision"] == "deny"
    assert "1500" in denied["reason"] or "size" in denied["reason"].lower()

    # Negative control: replacing ONLY the decoy line outside Pinned Context is ALLOWED
    decoy_only = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_decoy_ok",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {
                            "StartLine": decoy_ln,
                            "EndLine": decoy_ln,
                            "TargetContent": "SHARED_LINE",
                            "ReplacementContent": "X" * 1700,
                            "AllowMultiple": False,
                        },
                        {
                            "StartLine": 1,
                            "EndLine": 1,
                            "TargetContent": "# Top Notes",
                            "ReplacementContent": "# Top Notes Updated",
                            "AllowMultiple": False,
                        },
                    ],
                },
            },
        ),
        cfg,
    )
    assert decoy_only == {"decision": "allow"}


def test_cold_r04_s2_single_hunk_crlf_edit_file_and_replace_file_content_denied(
    tmp_path: Path,
) -> None:
    """Cold r04 S2: single-hunk CRLF edit_file and replace_file_content against CRLF CLAUDE.md are denied by real pin_caps_gate."""
    repo = tmp_path / "repo-r04-s2"
    state_root = tmp_path / "state-r04-s2"
    _init_git_repo(repo)
    conv_id = "c4000003-1111-4222-8333-000000000003"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    seed_pin_lf = "<!-- pinned: 2026-12-01 -->\n### CRLF Single Pin\nSmall body.\n"
    seed_pin_crlf = seed_pin_lf.replace("\n", "\r\n")
    oversized_crlf = (
        "<!-- pinned: 2026-12-09 -->\r\n"
        "### CRLF Single Pin\r\n"
        + ("Q" * 1700)
        + "\r\n"
    )
    doc_lf = base_doc.replace("## Pinned Context\n", f"## Pinned Context\n\n{seed_pin_lf}\n", 1)
    claude_md.write_bytes(doc_lf.replace("\n", "\r\n").encode("utf-8"))
    assert b"\r\n" in claude_md.read_bytes()

    deny_ef = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_crlf_single_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Target": seed_pin_crlf,
                    "Replacement": oversized_crlf,
                },
            },
        ),
        cfg,
    )
    assert deny_ef["decision"] == "deny"

    deny_rfc = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_crlf_single_rfc",
                "name": "replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "TargetContent": seed_pin_crlf,
                    "ReplacementContent": oversized_crlf,
                    "AllowMultiple": False,
                },
            },
        ),
        cfg,
    )
    assert deny_rfc["decision"] == "deny"


def test_cold_r04_s3_real_pin_marker_writer_preinvocation_and_lookup_skills(
    tmp_path: Path,
) -> None:
    """Cold r04 S3: real vendored pin_marker_writer.py inserts PACT_MEMORY_PINNED_START/END across all Antigravity routes."""
    start_marker = "<!-- PACT_MEMORY_PINNED_START -->"
    end_marker = "<!-- PACT_MEMORY_PINNED_END -->"

    def _fresh_unmarked_repo(label: str) -> tuple[Path, Path, str, BridgeConfig, Path]:
        repo = tmp_path / f"repo-{label}"
        state_root = tmp_path / f"state-{label}"
        _init_git_repo(repo)
        conv_id = f"c4s3{hash(label) & 0xFFFF:04x}-1111-4222-8333-000000000001"
        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=state_root,
            python=sys.executable,
        )
        handle_hook_payload(
            _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
            cfg,
        )
        claude_md = repo / ".claude" / "CLAUDE.md"
        assert claude_md.is_file()
        # Seed one existing pin (pin_marker_writer skips empty sections as noop_empty_section)
        # and ensure neither marker is present before the trigger runs.
        cleaned_lines = [
            line
            for line in claude_md.read_text(encoding="utf-8").splitlines(keepends=True)
            if start_marker not in line and end_marker not in line
        ]
        seeded = "".join(cleaned_lines).replace(
            "## Pinned Context\n",
            "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Existing Pin\nKeep this fact.\n",
            1,
        )
        claude_md.write_text(seeded, encoding="utf-8")
        before = claude_md.read_text(encoding="utf-8")
        assert start_marker not in before and end_marker not in before
        return repo, state_root, conv_id, cfg, claude_md

    # (a) PreInvocation /pact-pin-memory and /pact-prune-memory
    for label, prompt_text in (
        ("prompt-pin", "/pact-pin-memory Keep this architecture note"),
        ("prompt-prune", "/pact-prune-memory"),
    ):
        repo, _sr, conv_id, cfg, claude_md = _fresh_unmarked_repo(label)
        handle_hook_payload(
            _base_frame(
                "PreInvocation",
                conversationId=conv_id,
                invocationNum=0,
                lastUserInput=prompt_text,
                cwd=str(repo),
                workspacePaths=[str(repo)],
            ),
            cfg,
        )
        after = claude_md.read_text(encoding="utf-8")
        assert start_marker in after and end_marker in after, f"{label} did not trigger pin_marker_writer.py"

    # (b) PostToolUse lookup_skill for pact-pin-memory and pact-prune-memory
    for label, skill_name in (
        ("skill-pin", "pact-pin-memory"),
        ("skill-prune", "pact-prune-memory"),
    ):
        repo, _sr, conv_id, cfg, claude_md = _fresh_unmarked_repo(label)
        handle_hook_payload(
            _base_frame(
                "PostToolUse",
                conversationId=conv_id,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": f"t_{label}",
                    "name": "lookup_skill",
                    "args": {"skill_name": skill_name},
                },
            ),
            cfg,
        )
        after = claude_md.read_text(encoding="utf-8")
        assert start_marker in after and end_marker in after, f"{label} did not trigger pin_marker_writer.py"

    # (c) PostToolUse lookup_skills with ["pact-memory", "pact-pin-memory"]
    repo, _sr, conv_id, cfg, claude_md = _fresh_unmarked_repo("skills-multi")
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_skills_multi",
                "name": "lookup_skills",
                "args": {"skill_names": ["pact-memory", "pact-pin-memory"]},
            },
        ),
        cfg,
    )
    after_multi = claude_md.read_text(encoding="utf-8")
    assert start_marker in after_multi and end_marker in after_multi

    # (d) Negative control: non-matching prefix /pact-pin-memory-other is untouched
    repo_neg, _sr_neg, conv_neg, cfg_neg, claude_md_neg = _fresh_unmarked_repo("prompt-other")
    neg_frame = _base_frame(
        "PreInvocation",
        conversationId=conv_neg,
        invocationNum=0,
        lastUserInput="/pact-pin-memory-other hello",
        cwd=str(repo_neg),
        workspacePaths=[str(repo_neg)],
    )
    ev_neg = AntigravityAdapter().normalize(neg_frame, default_role="lead")
    assert ev_neg.payload["prompt"] == "/pact-pin-memory-other hello"
    handle_hook_payload(neg_frame, cfg_neg)
    after_neg = claude_md_neg.read_text(encoding="utf-8")
    assert start_marker not in after_neg and end_marker not in after_neg


def test_cold_r04_s5_and_n2_non_claude_md_skips_simulation_read_and_whitespace_secretary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cold r04 S5 & N2: non-CLAUDE.md multi-hunk edits never read disk; whitespace TypeName normalizes cleanly."""
    import pact_harness.adapters.antigravity as agy_mod

    # S5: multi-hunk edit_file and multi_replace_file_content on src/app.py make 0 simulation reads
    app_file = tmp_path / "src" / "app.py"
    app_file.parent.mkdir(parents=True)
    app_file.write_text("alpha = 1\nbeta = 2\n", encoding="utf-8")

    read_calls: list[str] = []
    real_reader = agy_mod._read_regular_file_for_simulation

    def spy_reader(file_path: str, *, base_dir: str | None = None) -> str | None:
        read_calls.append(file_path)
        return real_reader(file_path, base_dir=base_dir)

    monkeypatch.setattr(agy_mod, "_read_regular_file_for_simulation", spy_reader)

    ef_events = normalize_events(
        _base_frame(
            "PreToolUse",
            cwd=str(tmp_path),
            workspacePaths=[str(tmp_path)],
            toolCall={
                "id": "t_app_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(app_file),
                    "Edits": [
                        {"Target": "alpha = 1", "Replacement": "alpha = 10"},
                        {"Target": "beta = 2", "Replacement": "beta = 20"},
                    ],
                },
            },
        ),
        default_role="lead",
    )
    assert read_calls == [], f"non-CLAUDE.md target must not trigger disk read: {read_calls}"
    # Cold r05 S2: non-CLAUDE.md multi-hunk edits emit 1 tool.pre event (avoiding N-fold hook latency)
    assert len(ef_events) == 1
    assert ef_events[0].tool is not None and ef_events[0].tool.input["old_string"] == "alpha = 1"

    mr_events = normalize_events(
        _base_frame(
            "PreToolUse",
            cwd=str(tmp_path),
            workspacePaths=[str(tmp_path)],
            toolCall={
                "id": "t_app_mr",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(app_file),
                    "ReplacementChunks": [
                        {"TargetContent": "alpha = 1", "ReplacementContent": "alpha = 11"},
                        {"TargetContent": "beta = 2", "ReplacementContent": "beta = 22"},
                    ],
                },
            },
        ),
        default_role="lead",
    )
    assert read_calls == []
    assert len(mr_events) == 1
    assert mr_events[0].tool is not None and mr_events[0].tool.input["old_string"] == "alpha = 1"

    # N2: invoke_subagent with leading/trailing whitespace around TypeName=" pact-secretary "
    adapter = AntigravityAdapter()
    for role_val in ("Session Secretary", "scribe"):
        pre_ev = adapter.normalize(
            _base_frame(
                "PreToolUse",
                toolCall={
                    "id": "t_ws_sec",
                    "name": "invoke_subagent",
                    "args": {
                        "TypeName": " pact-secretary ",
                        "Role": role_val,
                        "Prompt": "Brief",
                    },
                },
            ),
            default_role="lead",
        )
        assert pre_ev.kind == "agent.spawn.pre"
        assert pre_ev.payload["subagent_type"] == "pact-secretary"
        assert pre_ev.payload["name"] == "secretary"

        post_ev = adapter.normalize(
            _base_frame(
                "PostToolUse",
                toolCall={
                    "id": "t_ws_sec_post",
                    "name": "invoke_subagent",
                    "args": {
                        "TypeName": " pact-secretary ",
                        "Role": role_val,
                        "Prompt": "Brief",
                    },
                },
            ),
            default_role="lead",
        )
        assert post_ev.kind == "tool.post"
        assert post_ev.tool is not None
        assert post_ev.tool.input["subagent_type"] == "pact-secretary"
        assert post_ev.tool.input["name"] == "secretary"


# ─── Cycle 5 Regression Coverage ─────────────────────────────────────────────


def test_r05_blk01_inject_uses_context_max_chars_8000_and_real_session_init_untruncated(
    tmp_path: Path,
) -> None:
    """R05-BLK-01: inject keeps CONTEXT_MAX_CHARS (8,000) while notify stays at 2,000; real session_init >2k passes untruncated."""
    assert CONTEXT_MAX_CHARS == 8000
    assert SYSTEM_MESSAGE_MAX_CHARS == 2000

    # 1. Unit check: directives_to_inject_steps separates inject (8k) vs notify (2k) bounds
    long_inject = "I" * 3500
    long_notify = "N" * 3500
    steps = directives_to_inject_steps(
        [
            Directive.inject(long_inject, target="user", source="session_init"),
            Directive.notify(long_notify, level="warning"),
        ]
    )
    assert len(steps) == 2
    assert steps[0]["systemMessage"]["systemMessage"] == long_inject
    assert steps[1]["systemMessage"]["systemMessage"] == ""
    notify_msg = steps[1]["systemMessage"]["metadata"]["user_markdown"]
    assert "[text truncated; showing first 2000 characters]" in notify_msg
    assert len(notify_msg) < 2100

    # Over-8k inject still bounds at CONTEXT_MAX_CHARS (8000)
    huge_steps = directives_to_inject_steps(
        [Directive.inject("H" * (CONTEXT_MAX_CHARS + 400), target="user", source="session_init")]
    )
    assert "[text truncated; showing first 8000 characters]" in huge_steps[0]["systemMessage"]["systemMessage"]

    # 2. Real vendored session_init.py seam test: seed isolated $HOME/.claude/pact-backlog
    #    with 25 active items so real session_init emits >2,000 chars of context.
    repo = tmp_path / "repo-r05-blk01"
    _init_git_repo(repo)
    backlog_dir = Path(os.environ["HOME"]) / ".claude" / "pact-backlog"
    backlog_dir.mkdir(parents=True, exist_ok=True)
    backlog_doc = {
        "version": 1,
        "project": repo.name,
        "project_path": str(repo.resolve()),
        "roots": [str(repo.resolve())],
        "updated": "2026-12-10T00:00:00Z",
        "items": [
            {
                "id": f"{i:04x}",
                "status": "active",
                "title": f"Workstream {i:02d}: " + ("architecture verification detail " * 3),
                "added": "2026-12-01",
            }
            for i in range(1, 26)
        ],
    }
    (backlog_dir / f"{repo.name}.json").write_text(json.dumps(backlog_doc), encoding="utf-8")

    # (a) Direct lead SessionStart passes >2,000-char session_init context untruncated
    sr_direct = tmp_path / "state-direct"
    cfg_direct = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=sr_direct,
        python=sys.executable,
    )
    ss_out = handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId="c5000001-1111-4222-8333-000000000001",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg_direct,
    )
    direct_msgs = [s["systemMessage"]["systemMessage"] for s in ss_out.get("injectSteps", [])]
    assert any(len(m) > 2000 for m in direct_msgs), [len(m) for m in direct_msgs]
    for msg in direct_msgs:
        assert "[text truncated; showing first 2000 characters]" not in msg
    assert any("Workstream 25:" in m for m in direct_msgs)

    # (b) Claim-on-Bootstrap pending queue enqueue + drain preserves >2,000-char context untruncated
    sr_boot = tmp_path / "state-boot"
    conv_boot = "c5000002-1111-4222-8333-000000000002"
    cfg_boot = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=sr_boot,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_boot,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_boot_r05",
                "name": "read_file",
                "args": {"Path": str(plugin_root() / "skills" / "pact-bootstrap" / "SKILL.md")},
            },
        ),
        cfg_boot,
    )
    drained = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=conv_boot,
            invocationNum=1,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg_boot,
    )
    drained_msgs = [s["systemMessage"]["systemMessage"] for s in drained.get("injectSteps", [])]
    assert any(len(m) > 2000 for m in drained_msgs), [len(m) for m in drained_msgs]
    for msg in drained_msgs:
        assert "[text truncated; showing first 2000 characters]" not in msg
    assert any("Workstream 25:" in m for m in drained_msgs)


def test_r05_blk02_single_and_one_chunk_ranged_replace_with_decoy_denied_by_pin_caps_gate(
    tmp_path: Path,
) -> None:
    """R05-BLK-02: single ranged replace_file_content and 1-chunk ranged multi_replace_file_content bypass decoy and trigger real pin_caps_gate."""
    repo = tmp_path / "repo-r05-blk02"
    state_root = tmp_path / "state-r05-blk02"
    _init_git_repo(repo)
    conv_id = "c5000003-1111-4222-8333-000000000003"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    doc = (
        "# Decoy Section\n"
        "DUPLICATE_ANCHOR\n\n"
        + base_doc.replace(
            "## Pinned Context\n",
            "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Ranged Pin\nDUPLICATE_ANCHOR\n",
            1,
        )
    )
    claude_md.write_text(doc, encoding="utf-8")
    anchor_lines = [idx + 1 for idx, line in enumerate(doc.splitlines()) if line == "DUPLICATE_ANCHOR"]
    assert len(anchor_lines) == 2
    decoy_ln, pin_ln = anchor_lines

    # (a) Single ranged replace_file_content targeting pin_ln -> DENIED by real pin_caps_gate.py
    deny_single = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_rfc_ranged",
                "name": "replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "StartLine": pin_ln,
                    "EndLine": pin_ln,
                    "TargetContent": "DUPLICATE_ANCHOR",
                    "ReplacementContent": "X" * 1700,
                    "AllowMultiple": False,
                },
            },
        ),
        cfg,
    )
    assert deny_single["decision"] == "deny"
    assert "1500" in deny_single["reason"] or "size" in deny_single["reason"].lower()

    # (b) 1-chunk ranged multi_replace_file_content targeting pin_ln -> DENIED by real pin_caps_gate.py
    deny_one_chunk = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_mr_one_ranged",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {
                            "StartLine": pin_ln,
                            "EndLine": pin_ln,
                            "TargetContent": "DUPLICATE_ANCHOR",
                            "ReplacementContent": "Y" * 1700,
                            "AllowMultiple": False,
                        }
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_one_chunk["decision"] == "deny"

    # (c) Negative control: single ranged replace_file_content targeting ONLY decoy_ln -> ALLOWED
    allow_decoy = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_rfc_decoy",
                "name": "replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "StartLine": decoy_ln,
                    "EndLine": decoy_ln,
                    "TargetContent": "DUPLICATE_ANCHOR",
                    "ReplacementContent": "Z" * 1700,
                    "AllowMultiple": False,
                },
            },
        ),
        cfg,
    )
    assert allow_decoy == {"decision": "allow"}

    # (d) Missing CLAUDE.md graceful fallback: emits 1 plain tool.pre event cleanly
    missing_evs = normalize_events(
        _base_frame(
            "PreToolUse",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_rfc_missing",
                "name": "replace_file_content",
                "args": {
                    "TargetFile": str(tmp_path / "absent-dir" / "CLAUDE.md"),
                    "StartLine": 2,
                    "EndLine": 2,
                    "TargetContent": "DUPLICATE_ANCHOR",
                    "ReplacementContent": "new",
                    "AllowMultiple": False,
                },
            },
        ),
        default_role="lead",
    )
    assert len(missing_evs) == 1
    assert missing_evs[0].tool is not None
    assert missing_evs[0].tool.input["old_string"] == "DUPLICATE_ANCHOR"


def test_r05_blk03_teammate_never_escalates_via_lead_agent_type_or_tampered_roles_json(
    tmp_path: Path,
) -> None:
    """R05-BLK-03: teammate with lead agentType or tampered roles.json never escalates to lead."""
    adapter = AntigravityAdapter()

    # 1. Explicit role="teammate" with lead agentType strips type and emits pact-teammate
    for lead_type in ("pact-orchestrator", "PACT:pact-orchestrator"):
        ev = adapter.normalize(
            _base_frame("SessionStart", role="teammate", agentType=lead_type),
            default_role="lead",
        )
        assert ev.actor.role == "teammate"
        assert ev.actor.type is None
        legacy = json.loads(adapter.legacy_stdin(ev).data.decode("utf-8"))
        assert legacy["agent_type"] == "pact-teammate"

    # 2. record_spawn_window with agent_type="pact-orchestrator" sanitizes to None
    repo = tmp_path / "repo-r05-blk03"
    state_root = tmp_path / "state-r05-blk03"
    _init_git_repo(repo)
    lead_id = "c5000010-1111-4222-8333-000000000010"
    child_id = "c5000011-1111-4222-8333-000000000011"
    record_spawn_window(
        state_root,
        lead_session_id=lead_id,
        project_dir=str(repo),
        agent_type="pact-orchestrator",
    )
    role, inferred_type, _boot = resolve_conversation_role(
        state_root,
        session_id=child_id,
        project_dir=str(repo),
        default_role="unknown",
    )
    assert role == "teammate"
    assert inferred_type is None

    # 3. Tampered antigravity-roles.json giving a pinned teammate agentType="pact-orchestrator"
    #    must NEVER promote back to lead, run lead session_init, or create a rogue team dir!
    tampered_child = "c5000012-1111-4222-8333-000000000012"
    rpath = roles_state_path(state_root)
    roles_doc = json.loads(rpath.read_text(encoding="utf-8"))
    roles_doc["sessions"][tampered_child] = {
        "role": "teammate",
        "agentType": "pact-orchestrator",
        "projectDir": str(repo.resolve()),
        "bootstrappedSessionInit": False,
        "updatedAt": time.time(),
    }
    rpath.write_text(json.dumps(roles_doc), encoding="utf-8")

    t_role, t_type, _t_boot = resolve_conversation_role(
        state_root,
        session_id=tampered_child,
        project_dir=str(repo),
        default_role="lead",
    )
    assert t_role == "teammate"
    assert t_type is None

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=tampered_child,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    assert not (repo / ".claude" / "CLAUDE.md").exists(), "tampered teammate must not run lead session_init"
    assert not (state_root / "teams" / team_name_for_session(tampered_child)).exists()


def test_cold_r05_s1_and_s3_shared_pending_lock_zero_idle_leaks_and_mixed_spawn_windows(
    tmp_path: Path,
) -> None:
    """Cold r05 S1 & S3: zero lock-file leaks on quiet sessions, single shared pending lock, mixed spawn windows yield None."""
    # S1 (part 1): PreInvocation on quiet non-PACT sessions creates ZERO files in pact-harness/
    idle_state = tmp_path / "idle-state"
    idle_cfg = BridgeConfig(mode="shadow", default_role="unknown", state_root=idle_state)
    for i in range(3):
        sid = f"c5s1000{i}-1111-4222-8333-00000000000{i}"
        assert handle_hook_payload(
            _base_frame("PreInvocation", conversationId=sid, invocationNum=0, lastUserInput="hello"),
            idle_cfg,
            evaluator=lambda _e: [],
        ) == {}
        assert handle_hook_payload(
            _base_frame("PreInvocation", conversationId=sid, invocationNum=1),
            idle_cfg,
            evaluator=lambda _e: [],
        ) == {}
    harness_dir = idle_state / "pact-harness"
    assert not harness_dir.exists() or list(harness_dir.iterdir()) == []

    # Quiet SessionStart + PreInvocation leaves ONLY antigravity-activation.json (zero .lock files!)
    for i in range(3):
        sid = f"c5s1001{i}-1111-4222-8333-00000000001{i}"
        assert handle_hook_payload(_base_frame("SessionStart", conversationId=sid), idle_cfg, evaluator=lambda _e: []) == {}
        assert handle_hook_payload(_base_frame("PreInvocation", conversationId=sid, invocationNum=1), idle_cfg, evaluator=lambda _e: []) == {}
    assert [p.name for p in harness_dir.iterdir()] == [ACTIVATION_FILENAME]

    # S1 (part 2): multiple active sessions share ONE .antigravity-pending.lock (never per-session lock files)
    active_state = tmp_path / "active-state"
    for i in range(4):
        sid = f"c5s1002{i}-1111-4222-8333-00000000002{i}"
        enqueue_pending_steps(active_state, sid, [{"systemMessage": {"systemMessage": f"msg-{i}"}}])
        drained = drain_pending_steps(active_state, sid)
        assert drained == [{"systemMessage": {"systemMessage": f"msg-{i}"}}]
    lock_files = sorted(p.name for p in (active_state / "pact-harness").glob("*.lock"))
    assert lock_files == [PENDING_LOCK_FILENAME] == [".antigravity-pending.lock"]

    # S3: overlapping spawn windows [pact-secretary, None] resolve inferred_type=None;
    #     unanimous [pact-secretary, pact-secretary] still infers "pact-secretary".
    s3_state = tmp_path / "s3-state"
    proj = str(tmp_path / "proj-s3")
    t0 = 1_700_100_000.0
    record_spawn_window(s3_state, lead_session_id="lead-a", project_dir=proj, agent_type="pact-secretary", now=t0)
    record_spawn_window(s3_state, lead_session_id="lead-b", project_dir=proj, agent_type=None, now=t0 + 0.1)
    role_mixed, type_mixed, _ = resolve_conversation_role(
        s3_state,
        session_id="child-mixed",
        project_dir=proj,
        default_role="unknown",
        now=t0 + 0.2,
    )
    assert role_mixed == "teammate"
    assert type_mixed is None, "mixed typed+untyped windows must not mislabel child as pact-secretary"

    s3_unanimous = tmp_path / "s3-unanimous"
    record_spawn_window(s3_unanimous, lead_session_id="lead-a", project_dir=proj, agent_type="pact-secretary", now=t0)
    record_spawn_window(s3_unanimous, lead_session_id="lead-b", project_dir=proj, agent_type="pact-secretary", now=t0 + 0.1)
    role_unam, type_unam, _ = resolve_conversation_role(
        s3_unanimous,
        session_id="child-unam",
        project_dir=proj,
        default_role="unknown",
        now=t0 + 0.2,
    )
    assert role_unam == "teammate"
    assert type_unam == "pact-secretary"


# ─── Cycle 6 Regression Coverage (R06-S1..S4, R06-N1..N2, FUT-03) ───────────


def test_r06_s1_simultaneous_edit_file_hunks_against_real_pin_caps_gate(
    tmp_path: Path,
) -> None:
    """R06-S1: simultaneous pre-call edit_file(Edits) stops chained rewrite bypasses and avoids false denials."""
    from pact_harness.adapters.antigravity import _simulate_cumulative_edit

    repo = tmp_path / "repo-r06-s1"
    state_root = tmp_path / "state-r06-s1"
    _init_git_repo(repo)
    conv_id = "c6000001-1111-4222-8333-000000000001"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    # 1. Size-cap bypass attempt: [SLOT_A -> TAG_*450 (1800 chars), TAG_ -> x].
    #    Sequential replacement would shrink TAG_*450 down to 450 chars and bypass the 1500 cap;
    #    simultaneous pre-call matching leaves the pin at 1800 chars -> DENIED by real pin_caps_gate.
    bypass_doc = (
        "# Header\nTAG_\n\n"
        + base_doc.replace(
            "## Pinned Context\n",
            "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Bypass Pin\nSLOT_A\n",
            1,
        )
    )
    claude_md.write_text(bypass_doc, encoding="utf-8")
    deny_bypass = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_r06_s1_bypass",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "SLOT_A", "Replacement": "TAG_" * 450},
                        {"Target": "TAG_", "Replacement": "x"},
                    ],
                },
            },
        ),
        cfg,
    )
    assert deny_bypass["decision"] == "deny"
    assert "1500" in deny_bypass["reason"] or "size" in deny_bypass["reason"].lower()

    # 2. Benign simultaneous rename: [OLD_REF -> OUTSIDE_SECTION, OUTSIDE_SECTION -> Z*1700].
    #    Simultaneous pre-call matching keeps the pin short ("OUTSIDE_SECTION") and expands only
    #    the non-pinned section outside PACT_MANAGED -> ALLOWED by real pin_caps_gate.
    benign_doc = (
        "# Header\nOUTSIDE_SECTION\n\n"
        + base_doc.replace(
            "## Pinned Context\n",
            "## Pinned Context\n\n<!-- pinned: 2026-12-01 -->\n### Short Pin\nOLD_REF\n",
            1,
        )
    )
    claude_md.write_text(benign_doc, encoding="utf-8")
    allow_rename = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_r06_s1_benign",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "OLD_REF", "Replacement": "OUTSIDE_SECTION"},
                        {"Target": "OUTSIDE_SECTION", "Replacement": "Z" * 1700},
                    ],
                },
            },
        ),
        cfg,
    )
    assert allow_rename == {"decision": "allow"}

    # 3. Overlapping, duplicate-target, and unmatched edit_file hunks return None
    sim_md = tmp_path / "sim" / "CLAUDE.md"
    sim_md.parent.mkdir()
    sim_md.write_text("abcd foo bar\n", encoding="utf-8")
    assert _simulate_cumulative_edit(
        "edit_file",
        str(sim_md),
        [{"Target": "abc", "Replacement": "X"}, {"Target": "bcd", "Replacement": "Y"}],
    ) is None
    assert _simulate_cumulative_edit(
        "edit_file",
        str(sim_md),
        [{"Target": "foo", "Replacement": "X"}, {"Target": "foo", "Replacement": "Y"}],
    ) is None
    assert _simulate_cumulative_edit(
        "edit_file",
        str(sim_md),
        [{"Target": "foo", "Replacement": "X"}, {"Target": "nonexistent", "Replacement": "Y"}],
    ) is None


def test_r06_s2_write_file_append_claude_md_pin_caps_credit_staleness_and_guards(
    tmp_path: Path,
) -> None:
    """R06-S2: write_file(Append=True) on CLAUDE.md enforces pin_caps_gate, pin_credit, pin_staleness_gate, and guards."""
    repo = tmp_path / "repo-r06-s2"
    state_root = tmp_path / "state-r06-s2"
    _init_git_repo(repo)
    conv_id = "c6000002-1111-4222-8333-000000000002"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce", "pin_staleness_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    # (a) Real pin_caps_gate.py denies appending Pin 13 onto a 12-pin CLAUDE.md
    #     (without append synthesis, pin_caps_gate would see only the 1 appended pin and allow)
    twelve_pins = "\n\n".join(
        f"<!-- pinned: 2026-12-01 -->\n### Existing Pin {i}\nBody {i}."
        for i in range(1, 13)
    )
    doc_12_open = (
        "<!-- PACT_MANAGED_START: Managed by pact-plugin - do not edit this block -->\n"
        "<!-- PACT_MEMORY_START -->\n"
        "## Pinned Context\n\n"
        f"{twelve_pins}\n"
    )
    claude_md.write_text(doc_12_open, encoding="utf-8")
    pin13_append = (
        "\n<!-- pinned: 2026-12-09 -->\n"
        "### Pin 13\nAppended pin.\n"
        "<!-- PACT_MEMORY_END -->\n"
        "<!-- PACT_MANAGED_END -->\n"
    )
    deny_append_13 = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_append_13",
                "name": "write_file",
                "args": {"Path": str(claude_md), "Content": pin13_append, "Append": True},
            },
        ),
        cfg,
    )
    assert deny_append_13["decision"] == "deny"
    assert "12" in deny_append_13["reason"] or "cap" in deny_append_13["reason"].lower()

    # (b) Real pin_caps_gate.py preserves pin_credit across:
    #     remove Pin 13 (edit_file) -> write_file(Append=True, footer) -> re-insert Pin 13 (edit_file)
    pin13_block = "<!-- pinned: 2026-12-01 -->\n### Moveable Pin 13\nBody 13."
    thirteen_pins = twelve_pins + "\n\n" + pin13_block
    doc_13 = base_doc.replace(
        "## Pinned Context\n",
        f"## Pinned Context\n\n{thirteen_pins}\n\nREINSERT_SLOT\n",
        1,
    )
    claude_md.write_text(doc_13, encoding="utf-8")

    # Step 1: remove Pin 13 (13 -> 12, ALLOWED, earns 1 pin credit)
    rem_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_credit_rm",
                "name": "edit_file",
                "args": {"Path": str(claude_md), "Target": pin13_block, "Replacement": ""},
            },
        ),
        cfg,
    )
    assert rem_res == {"decision": "allow"}
    after_rm = doc_13.replace(pin13_block, "")
    claude_md.write_text(after_rm, encoding="utf-8")

    # Step 2: write_file(Append=True, footer) outside Pinned Context preserves pin_credit hash chain
    footer = "\n<!-- appended footer -->\n"
    app_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_credit_app",
                "name": "write_file",
                "args": {"Path": str(claude_md), "Content": footer, "Append": True},
            },
        ),
        cfg,
    )
    assert app_res == {"decision": "allow"}
    claude_md.write_text(after_rm + footer, encoding="utf-8")

    # Step 3: re-insert Pin 13 (12 -> 13) is ALLOWED because pin_credit survived the append!
    reinsert_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_credit_reinsert",
                "name": "edit_file",
                "args": {"Path": str(claude_md), "Target": "REINSERT_SLOT", "Replacement": pin13_block},
            },
        ),
        cfg,
    )
    assert reinsert_res == {"decision": "allow"}

    # (c) Real pin_staleness_gate.py denies appending a new pin via write_file(Append=True)
    #     when pin-staleness-pending marker is present in session_dir.
    doc_stale_open = (
        "<!-- PACT_MANAGED_START: Managed by pact-plugin - do not edit this block -->\n"
        "<!-- PACT_MEMORY_START -->\n"
        "## Pinned Context\n\n"
        "<!-- pinned: 2026-01-01 -->\n### Old Pin\nBody.\n"
    )
    claude_md.write_text(doc_stale_open, encoding="utf-8")
    session_dir = state_root / "pact-sessions" / repo.name / conv_id
    assert session_dir.is_dir()
    (session_dir / "pin-staleness-pending").write_text("stale\n", encoding="utf-8")
    deny_stale = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_stale_app",
                "name": "write_file",
                "args": {
                    "Path": str(claude_md),
                    "Content": (
                        "\n<!-- pinned: 2026-12-09 -->\n"
                        "### New Pin\nBlocked by staleness.\n"
                        "<!-- PACT_MEMORY_END -->\n"
                        "<!-- PACT_MANAGED_END -->\n"
                    ),
                    "Append": True,
                },
            },
        ),
        cfg,
    )
    assert deny_stale["decision"] == "deny"
    assert "stale" in deny_stale["reason"].lower()

    # (d) Missing target, symlink target, and PostToolUse guards
    adapter = AntigravityAdapter()
    missing_path = str(tmp_path / "missing-sub" / "CLAUDE.md")
    ev_missing = adapter.normalize(
        _base_frame(
            "PreToolUse",
            cwd=str(repo),
            toolCall={"id": "t_miss", "name": "write_file", "args": {"Path": missing_path, "Content": "fresh\r\n", "Append": True}},
        ),
        default_role="lead",
    )
    assert ev_missing.tool is not None and ev_missing.tool.input["content"] == "fresh\n"

    sym_dir = tmp_path / "sym-append"
    sym_dir.mkdir()
    sym_md = sym_dir / "CLAUDE.md"
    sym_md.symlink_to(claude_md)
    sym_append_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={"id": "t_sym", "name": "write_file", "args": {"Path": str(sym_md), "Content": "tail\n", "Append": True}},
    )
    with pytest.raises(ValueError, match="symlinked CLAUDE.md"):
        adapter.normalize(sym_append_frame, default_role="lead")
    # Enforced bridge fails closed with deny on symlinked CLAUDE.md Append=True (F-27)
    deny_sym = handle_hook_payload(sym_append_frame, cfg)
    assert deny_sym["decision"] == "deny"
    assert "symlinked CLAUDE.md" in deny_sym["reason"]

    ev_post = adapter.normalize(
        _base_frame(
            "PostToolUse",
            cwd=str(repo),
            toolCall={"id": "t_post_app", "name": "write_file", "args": {"Path": str(claude_md), "Content": "tail\n", "Append": True}},
        ),
        default_role="lead",
    )
    assert ev_post.kind == "tool.post"
    assert ev_post.tool is not None and ev_post.tool.input["content"] == "tail\n"


def test_r06_s3_s4_n1_n2_fut03_bridge_and_adapter_hardening(tmp_path: Path) -> None:
    """R06-S3/S4/N1/N2 & FUT-03: spawn batch typing, mismatched hookEventName, agentName spoofing, SKILL.md race, define_subagent."""
    from pact_harness.adapters.antigravity_bridge import _unambiguous_spawn_agent_type

    adapter = AntigravityAdapter()

    # R06-S3: _unambiguous_spawn_agent_type returns None on empty/mixed/blank/lead batches, type on homogeneous
    def _spawn_ev(stype: Any) -> EventV1:
        payload = {"name": "w", "prompt": "p"}
        if stype is not None:
            payload["subagent_type"] = stype
        return EventV1(
            id="evt-s3",
            kind="agent.spawn.pre",
            at="2026-12-10T00:00:00Z",
            adapter="antigravity",
            session=SessionRef(id="s3", cwd="/repo", project_dir="/repo"),
            actor=ActorRef(role="lead", name="lead", id="l1", type=LEAD_AGENT_TYPE),
            payload=payload,
        )

    assert _unambiguous_spawn_agent_type([]) is None
    assert _unambiguous_spawn_agent_type([_spawn_ev("pact-secretary"), _spawn_ev(None)]) is None
    assert _unambiguous_spawn_agent_type([_spawn_ev("pact-secretary"), _spawn_ev("   ")]) is None
    assert _unambiguous_spawn_agent_type([_spawn_ev("pact-secretary"), _spawn_ev("pact-orchestrator")]) is None
    assert _unambiguous_spawn_agent_type([_spawn_ev("pact-secretary"), _spawn_ev("pact-secretary")]) == "pact-secretary"

    # R06-S4: run_cli_hook --event PreToolUse with non-empty mismatched hookEventName fails closed
    enforced_cfg = tmp_path / "enforced.json"
    enforced_cfg.write_text(json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"]}), encoding="utf-8")
    off_cfg = tmp_path / "off.json"
    off_cfg.write_text(json.dumps({"mode": "off", "enforceGates": []}), encoding="utf-8")
    for wrong_name in ("PRE_TOOL_USE", "PostToolUse"):
        wrong_payload = json.dumps(_base_frame(wrong_name))
        out_enf = io.StringIO()
        assert run_cli_hook(["--config", str(enforced_cfg), "--event", "PreToolUse"], stdin=io.StringIO(wrong_payload), stdout=out_enf, stderr=io.StringIO()) == 0
        parsed_enf = json.loads(out_enf.getvalue())
        assert parsed_enf["decision"] == "deny"
        assert "mismatched hookEventName" in parsed_enf["reason"]

        out_off = io.StringIO()
        assert run_cli_hook(["--config", str(off_cfg), "--event", "PreToolUse"], stdin=io.StringIO(wrong_payload), stdout=out_off, stderr=io.StringIO()) == 0
        assert json.loads(out_off.getvalue()) == {"decision": "allow"}

    # R06-N1: teammate frame with agentName="pact-orchestrator" or "PACT:pact-orchestrator" emits pact-teammate
    for spoof_name in ("pact-orchestrator", "PACT:pact-orchestrator"):
        ev_n1 = adapter.normalize(
            _base_frame("SessionStart", role="teammate", agentName=spoof_name),
            default_role="unknown",
        )
        assert ev_n1.actor.role == "teammate"
        legacy_n1 = json.loads(adapter.legacy_stdin(ev_n1).data.decode("utf-8"))
        assert legacy_n1["agent_type"] == "pact-teammate"

    # R06-N2: during active 5s spawn window from lead-1, unpinned lead-2 reading skills/pact-bootstrap/SKILL.md
    # promotes to lead and queues late SessionStart injectSteps, while pinned teammate stays teammate.
    repo = tmp_path / "repo-r06-n2"
    state_root = tmp_path / "state-r06-n2"
    _init_git_repo(repo)
    lead1 = "c6n20001-1111-4222-8333-000000000001"
    lead2 = "c6n20002-1111-4222-8333-000000000002"
    mate1 = "c6n20003-1111-4222-8333-000000000003"
    cfg_n2 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
    )
    record_spawn_window(state_root, lead_session_id=lead1, project_dir=str(repo), agent_type="pact-backend-coder")
    boot_read_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=lead2,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={"id": "t_n2_boot", "name": "read_file", "args": {"Path": str(plugin_root() / "skills" / "pact-bootstrap" / "SKILL.md")}},
        ),
        cfg_n2,
    )
    assert boot_read_res == {"decision": "allow"}
    roles_n2 = json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))
    assert roles_n2["sessions"][lead2]["role"] == "lead"
    drained_n2 = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=lead2, invocationNum=1, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg_n2,
    )
    assert "injectSteps" in drained_n2 and len(drained_n2["injectSteps"]) >= 1

    # Already-pinned teammate (pinned via SessionStart during window) is still refused SKILL.md promotion
    record_spawn_window(state_root, lead_session_id=lead1, project_dir=str(repo), agent_type="pact-tester")
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=mate1, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg_n2,
    )
    assert json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))["sessions"][mate1]["role"] == "teammate"
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=mate1,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={"id": "t_n2_mate_try", "name": "read_file", "args": {"Path": str(plugin_root() / "skills" / "pact-bootstrap" / "SKILL.md")}},
        ),
        cfg_n2,
    )
    assert json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))["sessions"][mate1]["role"] == "teammate"

    # FUT-03: PreToolUse(define_subagent) emits tool.pre (not agent.spawn.pre), allows under enforced
    # dispatch_gate, and does NOT open a 5s spawn window.
    fut_state = tmp_path / "state-fut03"
    fut_cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"dispatch_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=fut_state,
        python=sys.executable,
    )
    def_frame = _base_frame(
        "PreToolUse",
        conversationId="c6fut003-1111-4222-8333-000000000003",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_fut03_def",
            "name": "define_subagent",
            "args": {"TypeName": "custom-dynamic-worker", "Prompt": "Define dynamic template"},
        },
    )
    def_events = normalize_events(def_frame, default_role="lead")
    assert len(def_events) == 1
    assert def_events[0].kind == "tool.pre"
    assert def_events[0].tool is not None and def_events[0].tool.canonical == "define_subagent"
    assert handle_hook_payload(def_frame, fut_cfg) == {"decision": "allow"}
    fut_roles = roles_state_path(fut_state)
    if fut_roles.exists():
        assert json.loads(fut_roles.read_text(encoding="utf-8")).get("spawnWindows", []) == []


# ─── Wave 1 WS-1 Parity Closure Regressions (F-03..F-31, Probes A–E) ─────────


def test_ws1_conformance_attrs_gates_and_detect_adapter() -> None:
    """§3.1, F-04, F-10: conformance class attrs, 13 matrix gates, 3 incompatible gates, detect_adapter."""
    assert AntigravityAdapter.tool_catalog == "docs/conformance/antigravity-tool-catalog.json"
    assert AntigravityAdapter.claim_matrix == "docs/conformance/antigravity-claim-matrix.json"

    # F-04: all 13 hook gates including acceptance_stall_launcher + 3 incompatible enforce gates
    assert len(MATRIX_GATE_IDS) == 13
    assert "acceptance_stall_launcher" in MATRIX_GATE_IDS
    assert INCOMPATIBLE_ENFORCE_GATES == (
        "acceptance_stall_launcher",
        "dispatch_gate",
        "merge_guard_pre",
    )

    # F-10 / REM-11: explicit plugin roots beat ambient Antigravity vars:
    # PACT_ADAPTER -> DSH -> KIMI_PLUGIN_ROOT -> CLAUDE_PLUGIN_ROOT -> ANTIGRAVITY_PLUGIN_ROOT -> ambient Antigravity -> mcp
    assert detect_adapter({"ANTIGRAVITY_PLUGIN_ROOT": "/ag"}) == "antigravity"
    assert detect_adapter({"ANTIGRAVITY_PLUGIN_ROOT": "/ag", "KIMI_PLUGIN_ROOT": "/k"}) == "kimi-code"
    assert detect_adapter({"ANTIGRAVITY_PLUGIN_ROOT": "/ag", "CLAUDE_PLUGIN_ROOT": "/c"}) == "claude-code"
    for var in (
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "AGY_SESSION_ID",
        "ANTIGRAVITY_AGENT",
    ):
        assert detect_adapter({var: "active"}) == "antigravity", var
        assert detect_adapter({var: "active", "KIMI_PLUGIN_ROOT": "/k"}) == "kimi-code", var
        assert detect_adapter({var: "active", "CLAUDE_PLUGIN_ROOT": "/c"}) == "claude-code", var
        assert detect_adapter({var: "active", "DSH_SESSION_ID": "d1"}) == "dsh", var
        assert detect_adapter({var: "active", "DSH_PROFILE": "pact"}) == "dsh", var
        assert detect_adapter({var: "active", "PACT_ADAPTER": "kimi-code"}) == "kimi-code", var
    # Never trigger on ANTIGRAVITY_CONFIG_DIR alone (installer destination override, F-09)
    assert detect_adapter({"ANTIGRAVITY_CONFIG_DIR": "/tmp/custom-agy"}) == "mcp"
    assert detect_adapter({"ANTIGRAVITY_CONFIG_DIR": "/tmp/custom-agy", "KIMI_PLUGIN_ROOT": "/k"}) == "kimi-code"


def test_ws1_f13_live_tool_vocabulary_and_conditional_mappings() -> None:
    """F-13: exact 18 agy 1.6.0 LIVE_NATIVE_TOOLS, manage_task(kill), swarm(add|kill), zero upstream-only collisions."""
    from pact_harness.runtime.vocabulary import CANONICAL_TOOLS, DECLARED_UPSTREAM_ONLY

    assert len(LIVE_NATIVE_TOOLS) == 18
    assert LIVE_NATIVE_TOOLS == frozenset(
        {
            "run_command",
            "manage_task",
            "read_file",
            "write_file",
            "edit_file",
            "search_web",
            "invoke_subagent",
            "send_message",
            "ask_question",
            "define_subagent",
            "manage_subagents",
            "swarm",
            "run_workflow",
            "schedule",
            "update_steps",
            "call_mcp_tool",
            "list_resources",
            "read_resource",
        }
    )
    # Every canonical name emitted by this adapter stays strictly inside CANONICAL_TOOLS
    assert CANONICAL_TOOL_NAMES <= CANONICAL_TOOLS
    assert not (CANONICAL_TOOL_NAMES & set(DECLARED_UPSTREAM_ONLY))

    # manage_task(Action="kill") -> TaskStop; manage_task(Action="send_input") -> Bash
    assert canonicalize_tool("manage_task", {"Action": "kill", "TaskId": "task-9"}) == "TaskStop"
    assert canonicalize_tool("manage_task", {"action": "kill", "task_id": "task-10"}) == "TaskStop"
    mt_kill_args = normalize_tool_arguments("manage_task", {"Action": "kill", "TaskId": "task-9"})
    assert mt_kill_args["task_id"] == "task-9"
    assert canonicalize_tool("manage_task", {"Action": "send_input", "Input": "ls"}) == "Bash"

    # swarm(action="add") -> Agent (agent.spawn.pre); swarm(action="kill") -> TaskStop; status -> swarm
    adapter = AntigravityAdapter()
    swarm_add = _base_frame(
        "PreToolUse",
        toolCall={"id": "t_sw_add", "name": "swarm", "args": {"action": "add", "name": "w1", "brief": "Run audit"}},
    )
    ev_sw_add = adapter.normalize(swarm_add, default_role="lead")
    assert ev_sw_add.kind == "agent.spawn.pre"
    assert ev_sw_add.payload["name"] == "w1"
    assert ev_sw_add.payload["prompt"] == "Run audit"
    assert canonicalize_tool("swarm", {"action": "kill", "name": "w1"}) == "TaskStop"
    sw_kill_args = normalize_tool_arguments("swarm", {"action": "kill", "name": "w1"})
    assert sw_kill_args["task_id"] == "w1"
    assert canonicalize_tool("swarm", {"action": "status"}) == "swarm"

    # Host-only live tools stay unmapped (never mapped to DECLARED_UPSTREAM_ONLY names)
    for passthrough in (
        "run_workflow",
        "schedule",
        "update_steps",
        "define_subagent",
        "manage_subagents",
        "call_mcp_tool",
        "list_resources",
        "read_resource",
    ):
        assert canonicalize_tool(passthrough, {}) == passthrough


def test_ws1_f05_collision_free_event_ids() -> None:
    """F-05: deterministic when toolCall.id is present, collision-free across multi-turn PreInvocation/Stop/un-ID'd calls."""
    adapter = AntigravityAdapter()

    # Same toolCall.id replays deterministically; distinct toolCall.id differs
    f1 = _base_frame("PreToolUse", toolCall={"id": "call-1", "name": "run_command", "args": {"CommandLine": "ls"}})
    f1_replay = _base_frame("PreToolUse", toolCall={"id": "call-1", "name": "run_command", "args": {"CommandLine": "ls"}})
    f2 = _base_frame("PreToolUse", toolCall={"id": "call-2", "name": "run_command", "args": {"CommandLine": "ls"}})
    assert adapter.normalize(f1).id == adapter.normalize(f1_replay).id
    assert adapter.normalize(f1).id != adapter.normalize(f2).id

    # Missing toolCall.id never collides on identical back-to-back tool calls
    no_id = _base_frame("PreToolUse", toolCall={"name": "run_command", "args": {"CommandLine": "ls"}})
    assert adapter.normalize(no_id).id != adapter.normalize(no_id).id

    # Multi-turn PreInvocation (invocationNum=0 across turns) never collides
    pi_t1 = _base_frame("PreInvocation", invocationNum=0, initialNumSteps=1, lastUserInput="turn 1")
    pi_t2 = _base_frame("PreInvocation", invocationNum=0, initialNumSteps=5, lastUserInput="turn 2")
    pi_same = _base_frame("PreInvocation", invocationNum=0, lastUserInput="continue")
    assert adapter.normalize(pi_t1).id != adapter.normalize(pi_t2).id
    assert adapter.normalize(pi_same).id != adapter.normalize(pi_same).id

    # Multi-turn Stop (identical executionNum=0, terminationReason="NO_TOOL_CALL") never collides
    stop_frame = _base_frame("Stop", executionNum=0, continuationActive=False, terminationReason="NO_TOOL_CALL")
    assert adapter.normalize(stop_frame).id != adapter.normalize(stop_frame).id


def test_ws1_probe_c_run_command_posttooluse_result_parser() -> None:
    """F-31 / Probe C: parse run_command exit code & stdout while keeping other tools None and ABI §4 intact."""
    adapter = AntigravityAdapter()

    # 1. exit 0 with CRLF output -> tool.post + tool.result.stdout
    ev_ok = adapter.normalize(
        _base_frame(
            "PostToolUse",
            error="",
            result="Command exited with code 0.\n\nCommand output:\nSTDOUT_OK\r\nLINE2\r\n",
            toolCall={"id": "t_ok", "name": "run_command", "args": {"CommandLine": "echo ok"}},
        )
    )
    assert ev_ok.kind == "tool.post"
    assert ev_ok.tool is not None
    assert ev_ok.tool.result == {"stdout": "STDOUT_OK\nLINE2\n", "interrupted": False}
    assert ev_ok.tool.error is None
    legacy_ok = json.loads(adapter.legacy_stdin(ev_ok).data.decode("utf-8"))
    assert legacy_ok["hook_event_name"] == "PostToolUse"
    assert legacy_ok["tool_response"] == {"stdout": "STDOUT_OK\nLINE2\n", "interrupted": False}

    # 2. exit 0 without output body
    ev_ok_empty = adapter.normalize(
        _base_frame(
            "PostToolUse",
            error="",
            result="Command exited with code 0.",
            toolCall={"id": "t_ok0", "name": "run_command", "args": {"CommandLine": "true"}},
        )
    )
    assert ev_ok_empty.kind == "tool.post"
    assert ev_ok_empty.tool is not None
    assert ev_ok_empty.tool.result == {"stdout": "", "interrupted": False}

    # 3. exit 1 with empty error="" -> tool.fail with output in error.message + exit_code
    ev_fail = adapter.normalize(
        _base_frame(
            "PostToolUse",
            error="",
            result="Command exited with code 1.\n\nCommand output:\nSTDOUT_FAIL\r\nSTDERR_FAIL\r\n",
            toolCall={"id": "t_f1", "name": "run_command", "args": {"CommandLine": "exit 1"}},
        )
    )
    assert ev_fail.kind == "tool.fail"
    assert ev_fail.tool is not None
    assert ev_fail.tool.result is None
    assert ev_fail.tool.error == {"message": "STDOUT_FAIL\nSTDERR_FAIL\n", "exit_code": 1}
    legacy_fail = json.loads(adapter.legacy_stdin(ev_fail).data.decode("utf-8"))
    assert legacy_fail["hook_event_name"] == "PostToolUseFailure"
    assert legacy_fail["error"] == {"message": "STDOUT_FAIL\nSTDERR_FAIL\n", "exit_code": 1}
    # ABI §4 equivalence with DshAdapter
    assert adapter.legacy_stdin(ev_fail).data == DshAdapter().legacy_stdin(ev_fail).data

    # 4. exit 42 without output body falls back to full normalized result text
    ev_f42 = adapter.normalize(
        _base_frame(
            "PostToolUse",
            error="",
            result="Command exited with code 42.",
            toolCall={"id": "t_f42", "name": "run_command", "args": {"CommandLine": "exit 42"}},
        )
    )
    assert ev_f42.kind == "tool.fail"
    assert ev_f42.tool is not None
    assert ev_f42.tool.error == {"message": "Command exited with code 42.", "exit_code": 42}

    # 5. backgrounded/unmatched run_command keeps tool.result=None fail-closed (R13-S2)
    ev_bg = adapter.normalize(
        _base_frame(
            "PostToolUse",
            error="",
            result="Command is still running in the background (task-1).",
            toolCall={"id": "t_bg", "name": "run_command", "args": {"CommandLine": "sleep 60"}},
        )
    )
    assert ev_bg.kind == "tool.post"
    assert ev_bg.tool is not None
    assert ev_bg.tool.result is None

    # 6. Non-run_command tools (ask_question, edit_file) keep tool.result=None (Probe E3 honesty)
    for native, args, res in [
        ("ask_question", {"questions": [{"question": "Merge?", "options": ["Yes", "No"]}]}, "A1: Yes"),
        ("edit_file", {"Path": "/repo/a.py", "Target": "a", "Replacement": "b"}, "Edited /repo/a.py"),
    ]:
        ev_other = adapter.normalize(
            _base_frame(
                "PostToolUse",
                error="",
                result=res,
                toolCall={"id": f"t_{native}", "name": native, "args": args},
            )
        )
        assert ev_other.kind == "tool.post"
        assert ev_other.tool is not None and ev_other.tool.result is None


def test_ws1_f03_stop_never_fabricates_background_tasks_and_gates_continue() -> None:
    """F-03: fullyIdle=False never synthesizes background_tasks; non-NO_TOOL_CALL never emits continue."""
    adapter = AntigravityAdapter()
    ev = adapter.normalize(
        _base_frame("Stop", continuationActive=False, fullyIdle=False, terminationReason="NO_TOOL_CALL")
    )
    assert ev.kind == "turn.stop"
    assert "background_tasks" not in ev.payload
    assert ev.raw["fullyIdle"] is False

    cfg = BridgeConfig(mode="enforce", default_role="lead")
    # Empty terminationReason and NO_TOOL_CALL allow continue
    for ok_reason in ("", "NO_TOOL_CALL"):
        res = handle_hook_payload(
            _base_frame("Stop", continuationActive=False, terminationReason=ok_reason),
            cfg,
            evaluator=lambda _e: [Directive.block("keep going", gate="stop_background_gate")],
        )
        assert res == {"decision": "continue", "reason": "keep going"}

    # Non-continuable termination reasons always return {"decision": "allow"}
    for bad_reason in ("USER_CANCELED", "ERROR", "MAX_STEPS", "MAX_TOKENS", "TERMINAL_ERROR", "INJECTED_RESPONSE"):
        res = handle_hook_payload(
            _base_frame("Stop", continuationActive=False, terminationReason=bad_reason),
            cfg,
            evaluator=lambda _e: [Directive.block("must not loop", gate="stop_background_gate")],
        )
        assert res == {"decision": "allow"}, bad_reason


def test_ws1_f16_f21_postinvocation_termination_allowlists_and_user_markdown(
    tmp_path: Path,
) -> None:
    """F-16 & F-21: PostInvocation drain, strict per-hook terminationBehavior allowlists, metadata.user_markdown validation."""
    adapter = AntigravityAdapter()
    assert adapter.normalize_events(_base_frame("PostInvocation", invocationNum=0)) == []
    with pytest.raises(ValueError, match="PostInvocation"):
        adapter.normalize(_base_frame("PostInvocation", invocationNum=0))

    # Strict per-hook terminationBehavior allowlists (Probe B / Lead Refinement #2)
    assert PRE_INVOCATION_TERMINATION_BEHAVIORS == frozenset({"", "terminate"})
    assert POST_INVOCATION_TERMINATION_BEHAVIORS == frozenset({"", "terminate", "force_continue"})
    assert _build_invocation_response("PreInvocation") == {}
    assert _build_invocation_response("PreInvocation", termination_behavior="terminate") == {
        "terminationBehavior": "terminate"
    }
    with pytest.raises(ValueError, match="force_continue"):
        _build_invocation_response("PreInvocation", termination_behavior="force_continue")
    with pytest.raises(ValueError, match="bogus"):
        _build_invocation_response("PreInvocation", termination_behavior="bogus")

    assert _build_invocation_response("PostInvocation") == {}
    assert _build_invocation_response("PostInvocation", termination_behavior="terminate") == {
        "terminationBehavior": "terminate"
    }
    assert _build_invocation_response("PostInvocation", termination_behavior="force_continue") == {
        "terminationBehavior": "force_continue"
    }
    with pytest.raises(ValueError, match="bogus"):
        _build_invocation_response("PostInvocation", termination_behavior="bogus")

    # _validate_and_sanitize_step allowlist for metadata={"user_markdown": ...}
    valid_notify = _validate_and_sanitize_step(
        {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "**Hi**\x1b[31m"}}}
    )
    assert valid_notify == {
        "systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "**Hi**"}}
    }
    valid_dual = _validate_and_sanitize_step(
        {"systemMessage": {"systemMessage": "model ctx", "metadata": {"user_markdown": "user note"}}}
    )
    assert valid_dual == {
        "systemMessage": {"systemMessage": "model ctx", "metadata": {"user_markdown": "user note"}}
    }
    assert _validate_and_sanitize_step(
        {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "ok", "extra": "bad"}}}
    ) is None
    assert _validate_and_sanitize_step(
        {"systemMessage": {"systemMessage": "", "metadata": {"other": "bad"}}}
    ) is None
    assert _validate_and_sanitize_step(
        {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "   "}}}
    ) is None

    # PostInvocation drains PostToolUse queued steps (including notify metadata.user_markdown)
    state_root = tmp_path / "state"
    cfg = BridgeConfig(mode="shadow", default_role="lead", state_root=state_root)
    conv_id = "11223344-5566-4777-8888-999900001111"
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_id,
            toolCall={"id": "t_p", "name": "edit_file", "args": {"Path": "/workspace/repo/a.py"}},
        ),
        cfg,
        evaluator=lambda _e: [
            Directive.inject("queued model ctx", target="step", source="pact"),
            Directive.notify("queued user notice", level="info"),
        ],
    )
    post_inv = handle_hook_payload(
        _base_frame("PostInvocation", conversationId=conv_id, invocationNum=0),
        cfg,
        evaluator=lambda _e: (_ for _ in ()).throw(AssertionError("PostInvocation must not run vendored hooks")),
    )
    assert post_inv == {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "queued model ctx"}},
            {"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "queued user notice"}}},
        ]
    }
    assert "terminationBehavior" not in post_inv
    # Second PostInvocation returns {} (queue already drained)
    assert handle_hook_payload(_base_frame("PostInvocation", conversationId=conv_id, invocationNum=1), cfg) == {}


def test_ws1_f08_root_conversation_id_race_upgrade_and_swarm_spawn(tmp_path: Path) -> None:
    """F-08: deterministic rootConversationId, 23ms race lazy persona upgrade, swarm(add), safe legacy fallback."""
    state_root = tmp_path / "state"
    cfg = BridgeConfig(mode="shadow", default_role="lead", state_root=state_root)
    root_conv = "aa112233-0000-4000-8000-000000000000"
    child_conv = "bb445566-1111-4111-8111-111111111111"
    other_root = "cc778899-2222-4222-8222-222222222222"

    assert root_conversation_id({"rootConversationId": f"v1/default/org/{root_conv}"}) == root_conv
    assert root_conversation_id({}) is None

    # 1. Root conversation (conv == root) is NEVER hijacked by another session's active 5s spawn window
    record_spawn_window(state_root, lead_session_id=root_conv, project_dir="/workspace/repo", agent_type="pact-tester")
    seen_root: list[EventV1] = []
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=other_root, rootConversationId=other_root),
        cfg,
        evaluator=lambda e: (seen_root.append(e) or []),
    )
    assert seen_root and seen_root[0].actor.role == "lead"

    # 2. 23ms race: Child SessionStart arrives BEFORE parent PostToolUse(invoke_subagent) completes
    seen_child_ss: list[EventV1] = []
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=child_conv, rootConversationId=root_conv),
        cfg,
        evaluator=lambda e: (seen_child_ss.append(e) or []),
    )
    assert seen_child_ss
    assert seen_child_ss[0].actor.role == "teammate"
    assert seen_child_ss[0].actor.type == TEAMMATE_FALLBACK_AGENT_TYPE
    assert seen_child_ss[0].team is not None
    assert seen_child_ss[0].team.name == team_name_for_session(root_conv)

    # Child attempting /pact-bootstrap or /pact:pact-bootstrap can NEVER claim lead
    handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_conv,
            rootConversationId=root_conv,
            invocationNum=0,
            lastUserInput="/pact:pact-bootstrap",
        ),
        cfg,
        evaluator=lambda _e: [],
    )
    roles_mid = json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))
    assert roles_mid["sessions"][child_conv]["role"] == "teammate"
    assert roles_mid["sessions"][child_conv]["resolved"] is False

    # 3. Parent PostToolUse(invoke_subagent) finishes 23ms later and writes real (TypeName, Name)
    probe_d2_result = (
        "Created the following subagent:\n"
        "{\n"
        f'  "conversationId": "{child_conv}",\n'
        '  "logAbsoluteUri": "file:///tmp/transcript.jsonl"\n'
        "}\n"
        "The subagent will send you a message."
    )
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_conv,
            rootConversationId=root_conv,
            result=probe_d2_result,
            toolCall={
                "id": "t_spawn_d2",
                "name": "invoke_subagent",
                "args": {
                    "Subagents": [
                        {"TypeName": "pact-backend-coder", "Name": "coder-ws1", "Prompt": "Code"}
                    ]
                },
            },
        ),
        cfg,
        evaluator=lambda _e: [],
    )

    # 4. Child PreToolUse lazily re-resolves upgraded persona & name immediately!
    seen_child_tool: list[EventV1] = []
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=child_conv,
            rootConversationId=root_conv,
            toolCall={"id": "t_child_1", "name": "edit_file", "args": {"Path": "/workspace/repo/x.py", "Target": "a", "Replacement": "b"}},
        ),
        cfg,
        evaluator=lambda e: (seen_child_tool.append(e) or []),
    )
    assert seen_child_tool
    assert seen_child_tool[0].actor.role == "teammate"
    assert seen_child_tool[0].actor.type == "pact-backend-coder"
    assert seen_child_tool[0].actor.name == "coder-ws1"
    assert seen_child_tool[0].team is not None and seen_child_tool[0].team.name == team_name_for_session(root_conv)

    # 5. swarm(action="add") opens spawn window on PreToolUse & records child UUID on PostToolUse
    swarm_child = "dd990011-3333-4333-8333-333333333333"
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=root_conv,
            rootConversationId=root_conv,
            toolCall={"id": "t_sw_pre", "name": "swarm", "args": {"action": "add", "name": "swarm-w1", "brief": "Audit"}},
        ),
        cfg,
        evaluator=lambda _e: [],
    )
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_conv,
            rootConversationId=root_conv,
            result=f"Spawned swarm worker with conversation id: {swarm_child}",
            toolCall={"id": "t_sw_post", "name": "swarm", "args": {"action": "add", "name": "swarm-w1", "brief": "Audit"}},
        ),
        cfg,
        evaluator=lambda _e: [],
    )
    roles_after = json.loads(roles_state_path(state_root).read_text(encoding="utf-8"))
    assert roles_after["sessions"][swarm_child]["role"] == "teammate"
    assert roles_after["sessions"][swarm_child]["agentName"] == "swarm-w1"
    assert roles_after["sessions"][swarm_child]["rootSessionId"] == root_conv

    # 6. Batch multi-subagent record_spawned_children (S5 Option A):
    #    explicitly named heterogeneous results resolve deterministically; unnamed heterogeneous
    #    results pin safely as unresolved non-lead teammates rather than guessing by array index.
    batch_c1 = "ee111111-4444-4444-8444-444444444444"
    batch_c2 = "ee222222-4444-4444-8444-444444444444"
    batch_u1 = "ee333333-4444-4444-8444-444444444444"
    batch_u2 = "ee444444-4444-4444-8444-444444444444"
    mapped = record_spawned_children(
        state_root,
        root_session_id=root_conv,
        child_specs=[
            {"TypeName": "pact-backend-coder", "Name": "coder-a"},
            {"TypeName": "pact-test-engineer", "Name": "tester-b"},
        ],
        result_text=(
            f'{{"name": "coder-a", "conversationId": "{batch_c1}"}}\n'
            f'{{"name": "tester-b", "conversationId": "{batch_c2}"}}'
        ),
        project_dir="/workspace/repo",
    )
    assert mapped == [batch_c1, batch_c2]
    assert resolve_conversation_role(state_root, session_id=batch_c1, root_session_id=root_conv)[:2] == (
        "teammate",
        "pact-backend-coder",
    )
    assert resolve_conversation_role(state_root, session_id=batch_c2, root_session_id=root_conv)[:2] == (
        "teammate",
        "pact-test-engineer",
    )
    mapped_unnamed = record_spawned_children(
        state_root,
        root_session_id=root_conv,
        child_specs=[
            {"TypeName": "pact-backend-coder", "Name": "coder-a"},
            {"TypeName": "pact-test-engineer", "Name": "tester-b"},
        ],
        result_text=f'{{"conversationId": "{batch_u1}"}}\n{{"conversationId": "{batch_u2}"}}',
        project_dir="/workspace/repo",
    )
    assert mapped_unnamed == [batch_u1, batch_u2]
    assert resolve_conversation_role(state_root, session_id=batch_u1, root_session_id=root_conv)[:2] == (
        "teammate",
        TEAMMATE_FALLBACK_AGENT_TYPE,
    )
    assert resolve_conversation_role(state_root, session_id=batch_u2, root_session_id=root_conv)[:2] == (
        "teammate",
        TEAMMATE_FALLBACK_AGENT_TYPE,
    )

    # 7. Legacy fallback (no rootConversationId) never overwrites an existing session entry
    legacy_sid = "ff000001-5555-4555-8555-555555555555"
    claim_lead_role(state_root, session_id=legacy_sid, project_dir="/workspace/repo")
    record_spawn_window(state_root, lead_session_id=root_conv, project_dir="/workspace/repo", agent_type="pact-tester")
    assert resolve_conversation_role(state_root, session_id=legacy_sid, project_dir="/workspace/repo")[0] == "lead"


def test_ws1_f20_f25_f26_f27_f29_security_and_ownership_hardening(tmp_path: Path) -> None:
    """F-20, F-25, F-26, F-27, F-29, §4.6: no leadProcess, mirroredBy/yield, argparse deny, ancestor O_NOFOLLOW, symlink Append, /pact:pact-*."""
    # F-20 & §4.6: ensure_team omits leadProcess, writes mirroredBy="antigravity-bridge", and yields to legacy-project.json
    st_team = tmp_path / "state-team"
    created = ensure_team(st_team, team_name="session-12345678", session_id="12345678-aaaa", cwd="/repo")
    assert created is not None
    assert "leadProcess" not in created
    assert created["mirroredBy"] == MIRRORED_BY_TAG == "antigravity-bridge"

    # R5-B3(a): per-team yield under antigravity/legacy-project.json + unconditional Kimi yield
    st_owned = tmp_path / "state-board-owned"
    (st_owned / "antigravity").mkdir(parents=True)
    (st_owned / "antigravity" / "legacy-project.json").write_text('{"projectId": "p1"}\n', encoding="utf-8")
    board_team_dir = st_owned / "teams" / "session-s1"
    board_team_dir.mkdir(parents=True)
    board_team_cfg = board_team_dir / "config.json"
    board_team_bytes = json.dumps(
        {"name": "session-s1", "leadSessionId": "s1-aaaa", "members": [{"name": "team-lead"}]}
    ).encode("utf-8")
    board_team_cfg.write_bytes(board_team_bytes)

    # Board-owned team (no mirroredBy) yields None without modifying config or creating inboxes
    assert ensure_team(st_owned, team_name="session-s1", session_id="s1-aaaa", cwd="/repo") is None
    assert record_team_member(
        st_owned,
        team_name="session-s1",
        session_id="s1-aaaa",
        cwd="/repo",
        name="secretary",
        agent_type="pact-secretary",
    ) is None
    assert board_team_cfg.read_bytes() == board_team_bytes
    assert not (board_team_dir / "inboxes").exists()

    # Brand-new Session 2 team under antigravity/legacy-project.json IS mirrored for /pact-bootstrap
    s2_created = ensure_team(st_owned, team_name="session-s2", session_id="s2-bbbb", cwd="/repo")
    assert s2_created is not None and s2_created["mirroredBy"] == MIRRORED_BY_TAG
    s2_updated = record_team_member(
        st_owned,
        team_name="session-s2",
        session_id="s2-bbbb",
        cwd="/repo",
        name="secretary",
        agent_type="pact-secretary",
    )
    assert s2_updated is not None and "secretary" in [m["name"] for m in s2_updated["members"]]
    assert (st_owned / "teams" / "session-s2" / "inboxes" / "secretary.json").is_file()

    # Kimi Code legacy-project.json still yields unconditionally without creating teams/
    st_kimi_owned = tmp_path / "state-kimi-owned"
    (st_kimi_owned / "kimi-code").mkdir(parents=True)
    (st_kimi_owned / "kimi-code" / "legacy-project.json").write_text('{"projectId": "k1"}\n', encoding="utf-8")
    assert ensure_team(st_kimi_owned, team_name="session-99999999", session_id="99999999-bbbb", cwd="/repo") is None
    assert record_team_member(
        st_kimi_owned,
        team_name="session-99999999",
        session_id="99999999-bbbb",
        cwd="/repo",
        name="secretary",
        agent_type="pact-secretary",
    ) is None
    assert not (st_kimi_owned / "teams").exists()

    # F-25: run_cli_hook catches argparse SystemExit and fails closed on PreToolUse when enforced
    enf_cfg = tmp_path / "enf.json"
    enf_cfg.write_text(json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"]}), encoding="utf-8")
    off_cfg = tmp_path / "off.json"
    off_cfg.write_text(json.dumps({"mode": "off", "enforceGates": ["git_commit_check"]}), encoding="utf-8")

    out_enf = io.StringIO()
    assert run_cli_hook(["--config", str(enf_cfg), "--event", "PreToolUse", "--bogus-flag"], stdout=out_enf, stderr=io.StringIO()) == 0
    parsed_enf = json.loads(out_enf.getvalue())
    assert parsed_enf["decision"] == "deny"
    assert "invalid hook arguments" in parsed_enf["reason"]

    out_eq = io.StringIO()
    assert run_cli_hook(["--event=PreToolUse", "--bogus-flag"], stdout=out_eq, stderr=io.StringIO()) == 0
    assert json.loads(out_eq.getvalue())["decision"] == "deny"

    out_off = io.StringIO()
    assert run_cli_hook(["--config", str(off_cfg), "--event", "PreToolUse", "--bogus-flag"], stdout=out_off, stderr=io.StringIO()) == 0
    assert json.loads(out_off.getvalue()) == {"decision": "allow"}

    out_stop = io.StringIO()
    assert run_cli_hook(["--config", str(enf_cfg), "--event", "Stop", "--bogus-flag"], stdout=out_stop, stderr=io.StringIO()) == 0
    assert json.loads(out_stop.getvalue()) == {"decision": "allow"}

    out_ss = io.StringIO()
    assert run_cli_hook(["--config", str(enf_cfg), "--event", "SessionStart", "--bogus-flag"], stdout=out_ss, stderr=io.StringIO()) == 0
    assert json.loads(out_ss.getvalue()) == {}

    # F-26: _ensure_safe_dir rejects symlinked intermediate ancestor directory BEFORE creating leaf
    outside = tmp_path / "outside-target"
    outside.mkdir()
    st_sym = tmp_path / "state-sym"
    st_sym.mkdir()
    (st_sym / "teams").symlink_to(outside)
    with pytest.raises(UnsafeStatePathError):
        ensure_team(st_sym, team_name="session-abcdef01", session_id="abcdef01", cwd="/repo")
    assert not (outside / "session-abcdef01").exists()

    with pytest.raises(UnsafeStatePathError):
        _ensure_safe_dir(st_sym / "teams" / "nested" / "leaf", anchor=st_sym)
    assert not (outside / "nested").exists()

    # Unanchored intermediate symlink also refused
    sym_mid = tmp_path / "sym-mid"
    sym_mid.symlink_to(outside)
    with pytest.raises(UnsafeStatePathError):
        _ensure_safe_dir(sym_mid / "created-leaf")
    assert not (outside / "created-leaf").exists()

    # F-27: write_file(Append=True) through a symlinked workspace ancestor leading to CLAUDE.md fails closed
    repo = tmp_path / "repo-f27"
    repo.mkdir()
    real_dir = tmp_path / "real-claude-dir"
    real_dir.mkdir()
    (real_dir / "CLAUDE.md").write_text("# Real\n", encoding="utf-8")
    (repo / "link-sub").symlink_to(real_dir)
    adapter = AntigravityAdapter()
    with pytest.raises(ValueError, match="symlinked CLAUDE.md"):
        adapter.normalize(
            _base_frame(
                "PreToolUse",
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": "t_f27_anc",
                    "name": "write_file",
                    "args": {"Path": str(repo / "link-sub" / "CLAUDE.md"), "Content": "tail\n", "Append": True},
                },
            ),
            default_role="lead",
        )

    # F-29: /pact:pact-bootstrap, /pact:pact-pin-memory, /pact:pact-prune-memory
    assert _is_bootstrap_prompt_trigger({"invocationNum": 0, "lastUserInput": "/pact:pact-bootstrap"})
    assert _is_bootstrap_prompt_trigger({"invocationNum": 0, "lastUserInput": "/pact:pact-bootstrap resume"})
    assert _is_bootstrap_read_trigger({"toolCall": {"name": "lookup_skill", "args": {"skill_name": "pact:pact-bootstrap"}}})
    assert _is_bootstrap_read_trigger({"toolCall": {"name": "lookup_skills", "args": {"skill_names": ["pact:pact-bootstrap"]}}})

    st_boot = tmp_path / "state-f29"
    boot_conv = "f2900001-1111-4222-8333-000000000001"
    boot_cfg = BridgeConfig(mode="shadow", default_role="unknown", state_root=st_boot)
    handle_hook_payload(
        _base_frame("PreInvocation", conversationId=boot_conv, invocationNum=0, lastUserInput="/pact:pact-bootstrap"),
        boot_cfg,
        evaluator=lambda _e: [],
    )
    assert resolve_conversation_role(st_boot, session_id=boot_conv)[0] == "lead"

    for native_cmd, expected_cmd in [
        ("/pact:pact-pin-memory keep this", "/PACT:pin-memory keep this"),
        ("/pact:pact-prune-memory", "/PACT:prune-memory"),
        ("/pact:pin-memory keep this", "/PACT:pin-memory keep this"),
        ("/pact:prune-memory", "/PACT:prune-memory"),
    ]:
        ev_pin = adapter.normalize(_base_frame("PreInvocation", invocationNum=0, lastUserInput=native_cmd))
        assert ev_pin.payload["prompt"] == expected_cmd

    for skill_in, skill_out in [
        ("pact:pact-pin-memory", "PACT:pin-memory"),
        ("pact:pact-prune-memory", "PACT:prune-memory"),
        ("pact:pin-memory", "PACT:pin-memory"),
        ("pact:prune-memory", "PACT:prune-memory"),
    ]:
        assert normalize_tool_arguments("lookup_skill", {"skill_name": skill_in})["skill"] == skill_out


def test_ws1_board_drain_and_post_stdout_flush_ack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§4.6: drain_session(..., namespace='antigravity') on SessionStart/PreInvocation/PostInvocation + post-stdout ack."""
    import pact_harness.mcp.board as board_mod

    state_root = tmp_path / "state-board"
    (state_root / "antigravity" / "board" / "projects").mkdir(parents=True)
    cfg_path = tmp_path / "bridge-cfg.json"
    cfg_path.write_text(
        json.dumps({"mode": "shadow", "defaultRole": "lead", "stateRoot": str(state_root), "warmWorker": False}),
        encoding="utf-8",
    )

    events_order: list[str] = []
    drain_calls: list[dict[str, Any]] = []
    ack_calls: list[dict[str, Any]] = []

    def fake_drain(
        sr: Path,
        proj: str,
        sid: str,
        profile: str,
        *,
        member_name: str | None = None,
        namespace: str = "kimi-code",
    ) -> dict[str, Any]:
        drain_calls.append(
            {"state_root": Path(sr), "project_dir": proj, "session_id": sid, "profile": profile, "member_name": member_name, "namespace": namespace}
        )
        events_order.append("drain")
        return {
            "messages": [
                {"id": "msg_001", "from": "coder-ws2", "message": "Board schema ready"},
            ]
        }

    def fake_ack(
        sr: Path,
        proj: str,
        sid: str,
        profile: str,
        message_ids: list[str],
        *,
        member_name: str | None = None,
        namespace: str = "kimi-code",
    ) -> dict[str, Any]:
        ack_calls.append(
            {"session_id": sid, "profile": profile, "member_name": member_name, "message_ids": list(message_ids), "namespace": namespace}
        )
        events_order.append("ack")
        return {"acknowledged": list(message_ids), "count": len(message_ids)}

    monkeypatch.setattr(board_mod, "drain_session", fake_drain)
    monkeypatch.setattr(board_mod, "acknowledge_session", fake_ack)

    class RecordingStream(io.StringIO):
        def flush(self) -> None:
            events_order.append("stdout_flush")
            super().flush()

    # 1. PostInvocation via run_cli_hook: drain -> stdout_flush -> ack strictly in order
    out_stream = RecordingStream()
    post_inv_payload = _base_frame(
        "PostInvocation",
        conversationId="aa000001-1111-4111-8111-000000000001",
        rootConversationId="aa000001-1111-4111-8111-000000000001",
    )
    rc = run_cli_hook(
        ["--config", str(cfg_path)],
        stdin=io.StringIO(json.dumps(post_inv_payload)),
        stdout=out_stream,
        stderr=io.StringIO(),
    )
    assert rc == 0
    emitted = json.loads(out_stream.getvalue())
    assert emitted == {
        "injectSteps": [
            {"systemMessage": {"systemMessage": "[PACT Board Message from coder-ws2 id=msg_001]: Board schema ready"}}
        ]
    }
    assert events_order == ["drain", "stdout_flush", "ack"]
    assert drain_calls[0]["namespace"] == "antigravity"
    assert drain_calls[0]["profile"] == "pact-orchestrator"
    assert drain_calls[0]["member_name"] == "team-lead"
    assert ack_calls[0] == {
        "session_id": "aa000001-1111-4111-8111-000000000001",
        "profile": "pact-orchestrator",
        "member_name": "team-lead",
        "message_ids": ["msg_001"],
        "namespace": "antigravity",
    }

    # 2. Failed stdout write MUST NOT acknowledge messages!
    ack_calls.clear()

    class BrokenStdout(io.StringIO):
        def write(self, s: str) -> int:
            raise BrokenPipeError("broken stdout pipe")

    with pytest.raises(BrokenPipeError):
        run_cli_hook(
            ["--config", str(cfg_path)],
            stdin=io.StringIO(json.dumps(post_inv_payload)),
            stdout=BrokenStdout(),
            stderr=io.StringIO(),
        )
    assert ack_calls == []

    # 3. Child teammate drains using root session id & upgraded persona/name
    drain_calls.clear()
    ack_calls.clear()
    root_sid = "aa000001-1111-4111-8111-000000000001"
    child_sid = "bb000002-2222-4222-8222-000000000002"
    record_spawned_children(
        state_root,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-ws1"}],
        result_text=f'{{"conversationId": "{child_sid}"}}',
        project_dir="/workspace/repo",
    )
    child_cfg = BridgeConfig(mode="shadow", default_role="lead", state_root=state_root, warm_worker=False)
    child_out = handle_hook_payload(
        _base_frame("PreInvocation", conversationId=child_sid, rootConversationId=root_sid, invocationNum=1),
        child_cfg,
    )
    assert "injectSteps" in child_out
    assert drain_calls[0]["session_id"] == root_sid
    assert drain_calls[0]["profile"] == "pact-backend-coder"
    assert drain_calls[0]["member_name"] == "coder-ws1"
    assert drain_calls[0]["namespace"] == "antigravity"
    assert len(ack_calls) == 1 and ack_calls[0]["namespace"] == "antigravity"


def _reap_pid(pid: int | None) -> None:
    """Terminate and cleanly reap a spawned worker PID without leaving zombies."""
    if not isinstance(pid, int) or isinstance(pid, bool):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            waited, _ = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                return
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass


def _stop_worker_from_identity(socket_path: Path) -> None:
    """Terminate and reap a warm worker recorded beside ``socket_path`` if alive."""
    ident_path = Path(str(socket_path) + ".identity.json")
    pid: int | None = None
    try:
        data = json.loads(ident_path.read_text(encoding="utf-8"))
        raw_pid = data.get("pid")
        if isinstance(raw_pid, int) and not isinstance(raw_pid, bool):
            pid = raw_pid
    except (OSError, ValueError):
        pid = None
    _reap_pid(pid)


def test_ws1_f06_warm_worker_autospawn_stale_tree_respawn_and_cold_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F-06: default warmWorker=True, lazy detached auto-spawn (no stdout pipe hang), stale-tree respawn, cold fallback."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    # 1. Config default warm_worker=True and opt-out via warmWorker: false
    assert BridgeConfig().warm_worker is True
    cfg_disabled_path = tmp_path / "warm-off.json"
    cfg_disabled_path.write_text(json.dumps({"mode": "shadow", "warmWorker": False}), encoding="utf-8")
    assert load_bridge_config(cfg_disabled_path).warm_worker is False

    repo = tmp_path / "repo-warm"
    _init_git_repo(repo)
    (repo / ".env").write_text("SECRET_KEY=super-secret-value\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=repo, check=True, capture_output=True)

    commit_frame = _base_frame(
        "PreToolUse",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_warm_commit",
            "name": "run_command",
            "args": {"CommandLine": "git commit -m 'leak'"},
        },
    )

    # Use short /tmp path so AF_UNIX sun_path stays well under 100 bytes
    with tempfile.TemporaryDirectory(prefix="pact-agw-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        state_root = short_root / "st"
        legacy_default_sock = default_antigravity_socket_path(state_root)
        assert legacy_default_sock.name == WARM_SOCKET_FILENAME == "antigravity.sock"
        default_sock = default_antigravity_socket_path(state_root, plugin_root())
        assert default_sock.name.startswith("ag-") and default_sock.name.endswith(".sock")

        # 2. Lazy detached auto-spawn via child CLI subprocess: verifies devnull FDs
        #    so subprocess.run(..., capture_output=True) returns immediately (zero pipe hang!).
        cfg_warm_path = short_root / "cfg.json"
        cfg_warm_path.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "defaultRole": "lead",
                    "pluginRoot": str(plugin_root()),
                    "stateRoot": str(state_root),
                    "python": sys.executable,
                    "warmWorker": True,
                }
            ),
            encoding="utf-8",
        )
        sub_env = dict(os.environ)
        sub_env[WARM_ENV_VAR] = "1"
        sub_env["PYTHONPATH"] = str(PACKAGE_ROOT.parent)
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import sys; "
                        "from pact_harness.adapters.antigravity_bridge import run_cli_hook; "
                        "raise SystemExit(run_cli_hook(sys.argv[1:]))"
                    ),
                    "--config",
                    str(cfg_warm_path),
                    "--event",
                    "PreToolUse",
                ],
                input=json.dumps(commit_frame),
                capture_output=True,
                text=True,
                env=sub_env,
                timeout=20,
            )
            assert proc.returncode == 0, proc.stderr
            verdict = json.loads(proc.stdout)
            assert verdict["decision"] == "deny"
            assert default_sock.exists()
            assert stat.S_ISSOCK(os.lstat(str(default_sock)).st_mode)
            assert stat.S_IMODE(os.lstat(str(default_sock)).st_mode) == 0o600
            assert Path(str(default_sock) + ".identity.json").is_file()
        finally:
            _stop_worker_from_identity(default_sock)

        # 3. stale-tree single-retry respawn on copied plugin tree
        plugin_copy = short_root / "plugin-copy"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")
        stale_sock = short_root / "respawn.sock"
        monkeypatch.setenv(WARM_ENV_VAR, "1")
        old_pid: int | None = None
        new_pid: int | None = None
        try:
            respawn_cfg = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_copy,
                state_root=short_root / "st-respawn",
                python=sys.executable,
                warm_socket=stale_sock,
                warm_worker=True,
            )
            first_res = handle_hook_payload(commit_frame, respawn_cfg)
            assert first_res["decision"] == "deny"
            ident_file = Path(str(stale_sock) + ".identity.json")
            assert ident_file.is_file()
            old_pid = json.loads(ident_file.read_text(encoding="utf-8"))["pid"]

            # Mutate a hook script under plugin_copy/hooks/ so the worker returns stale-tree
            hook_file = plugin_copy / "hooks" / "git_commit_check.py"
            hook_file.write_text(
                hook_file.read_text(encoding="utf-8") + "\n# stale-tree-trigger\n",
                encoding="utf-8",
            )

            second_res = handle_hook_payload(commit_frame, respawn_cfg)
            assert second_res["decision"] == "deny"
            assert ident_file.is_file()
            new_pid = json.loads(ident_file.read_text(encoding="utf-8"))["pid"]
            assert new_pid != old_pid
        finally:
            _stop_worker_from_identity(stale_sock)
            _reap_pid(old_pid)
            _reap_pid(new_pid)

        # 4. Cold fallback when stale-tree respawn fails (never deadlocks fail-closed!)
        fallback_sock = short_root / "fallback.sock"
        dummy = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dummy.bind(str(fallback_sock))
        os.chmod(fallback_sock, 0o600)
        dummy.close()
        fallback_ident = Path(str(fallback_sock) + ".identity.json")
        fallback_ident.write_text(
            json.dumps({"plugin_root": str(plugin_root().resolve())}),
            encoding="utf-8",
        )
        os.chmod(fallback_ident, 0o600)
        stale_tree_eval_calls = {"n": 0}

        def _fake_stale_tree_eval(self: WarmTransport, *a: Any, **kw: Any) -> dict[str, Any]:
            stale_tree_eval_calls["n"] += 1
            return {
                "type": "evaluate",
                "status": "error",
                "error": "warm worker outlived its plugin tree; start a new worker",
            }

        with monkeypatch.context() as mp_fb:
            mp_fb.setattr(WarmTransport, "evaluate", _fake_stale_tree_eval)
            mp_fb.setattr(bridge_mod, "_ensure_warm_worker", lambda *a, **kw: False)
            err_buf = io.StringIO()
            fb_cfg = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=short_root / "st-fb",
                python=sys.executable,
                warm_socket=fallback_sock,
                warm_worker=True,
            )
            fb_res = handle_hook_payload(commit_frame, fb_cfg, stderr=err_buf)
        assert stale_tree_eval_calls["n"] == 1
        assert fb_res["decision"] == "deny"
        assert "falling back to cold engine" in err_buf.getvalue()

        # 5. R56-C-B1: 6 concurrent benign PreToolUse calls across live stale-tree
        #    turnover MUST all return allow (zero false fail-closed denials).
        from concurrent.futures import ThreadPoolExecutor
        import struct

        benign_frame = _base_frame(
            "PreToolUse",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t_warm_benign",
                "name": "run_command",
                "args": {"CommandLine": "echo r56-ok"},
            },
        )
        conc_sock = short_root / "conc-stale.sock"
        conc_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-conc",
            python=sys.executable,
            warm_socket=conc_sock,
            warm_worker=True,
        )
        conc_old_pid: int | None = None
        conc_new_pid: int | None = None
        try:
            warm_res = handle_hook_payload(benign_frame, conc_cfg)
            assert warm_res["decision"] == "allow", warm_res
            conc_ident = Path(str(conc_sock) + ".identity.json")
            assert conc_ident.is_file()
            conc_old_pid = json.loads(conc_ident.read_text(encoding="utf-8"))["pid"]

            # Mutate plugin_copy/hooks/ to force stale-tree turnover right before a
            # 6-way concurrent burst hits the retiring worker simultaneously.
            hook_file = plugin_copy / "hooks" / "git_commit_check.py"
            hook_file.write_text(
                hook_file.read_text(encoding="utf-8") + "\n# r56-concurrent-stale-trigger\n",
                encoding="utf-8",
            )

            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = [
                    pool.submit(handle_hook_payload, benign_frame, conc_cfg)
                    for _ in range(6)
                ]
                burst_results = [fut.result(timeout=30.0) for fut in futs]

            assert len(burst_results) == 6
            for idx, b_res in enumerate(burst_results):
                assert b_res["decision"] == "allow", (idx, b_res)
            if conc_ident.is_file():
                conc_new_pid = json.loads(conc_ident.read_text(encoding="utf-8"))["pid"]
                assert conc_new_pid != conc_old_pid
        finally:
            _stop_worker_from_identity(conc_sock)
            _reap_pid(conc_old_pid)
            _reap_pid(conc_new_pid)

        # 6. R56-C-B1: pre-dispatch worker-exiting (idle-timeout / SIGTERM drain)
        #    triggers clean respawn/fallback and returns allow for benign PreToolUse.
        exiting_sock = short_root / "worker-exiting.sock"
        exiting_ident = Path(str(exiting_sock) + ".identity.json")
        exiting_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        exiting_srv.bind(str(exiting_sock))
        os.chmod(exiting_sock, 0o600)
        exiting_srv.listen(4)
        exiting_ident.write_text(
            json.dumps({"pid": os.getpid(), "plugin_root": str(plugin_copy.resolve())}),
            encoding="utf-8",
        )
        os.chmod(exiting_ident, 0o600)
        exiting_served = threading.Event()

        def _serve_one_worker_exiting() -> None:
            try:
                exiting_srv.settimeout(5.0)
                conn, _ = exiting_srv.accept()
                with conn:
                    conn.settimeout(2.0)
                    buf = b""
                    while b"\n" not in buf:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                    try:
                        exiting_sock.unlink()
                    except OSError:
                        pass
                    try:
                        exiting_ident.unlink()
                    except OSError:
                        pass
                    conn.sendall(
                        b'{"type":"evaluate","status":"stale-tree","reason":"warm worker exiting (idle-timeout) before dispatch"}\n'
                    )
                    try:
                        conn.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
            finally:
                exiting_srv.close()
                exiting_served.set()

        exiting_thread = threading.Thread(target=_serve_one_worker_exiting, daemon=True)
        exiting_thread.start()
        exiting_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-exiting",
            python=sys.executable,
            warm_socket=exiting_sock,
            warm_worker=True,
        )
        try:
            exiting_res = handle_hook_payload(benign_frame, exiting_cfg)
            assert exiting_served.wait(timeout=5.0)
            assert exiting_res["decision"] == "allow", exiting_res
            assert exiting_ident.is_file()
            replacement_pid = json.loads(exiting_ident.read_text(encoding="utf-8"))["pid"]
            assert replacement_pid != os.getpid()
        finally:
            exiting_thread.join(timeout=5.0)
            _stop_worker_from_identity(exiting_sock)

        # 6b. R56-C-B1 / R57-C-B1: _ensure_warm_worker() handles ping status=="stale-tree"
        #     (idle-timeout / SIGTERM drain) by waiting for socket release and spawning a fresh worker.
        ping_exit_sock = short_root / "ping-exiting.sock"
        ping_exit_ident = Path(str(ping_exit_sock) + ".identity.json")
        ping_exit_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ping_exit_srv.bind(str(ping_exit_sock))
        os.chmod(ping_exit_sock, 0o600)
        ping_exit_srv.listen(4)
        ping_exit_ident.write_text(
            json.dumps({"pid": os.getpid(), "plugin_root": str(plugin_copy.resolve())}),
            encoding="utf-8",
        )
        os.chmod(ping_exit_ident, 0o600)
        ping_exit_served = threading.Event()

        def _serve_one_ping_exiting() -> None:
            try:
                ping_exit_srv.settimeout(5.0)
                conn, _ = ping_exit_srv.accept()
                with conn:
                    conn.settimeout(2.0)
                    buf = b""
                    while b"\n" not in buf:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                    conn.sendall(
                        b'{"type":"ping","status":"stale-tree","reason":"warm worker exiting (idle-timeout) before dispatch"}\n'
                    )
                    try:
                        conn.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                # Brief delay before unlinking proves _wait_for_socket_release waits cleanly.
                time.sleep(0.05)
                try:
                    ping_exit_sock.unlink()
                except OSError:
                    pass
                try:
                    ping_exit_ident.unlink()
                except OSError:
                    pass
            finally:
                ping_exit_srv.close()
                ping_exit_served.set()

        ping_exit_thread = threading.Thread(target=_serve_one_ping_exiting, daemon=True)
        ping_exit_thread.start()
        ping_exit_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-ping-exit",
            python=sys.executable,
            warm_socket=ping_exit_sock,
            warm_worker=True,
        )
        try:
            ensured = bridge_mod._ensure_warm_worker(
                ping_exit_sock,
                config=ping_exit_cfg,
                plugin_root=plugin_copy,
                state_root=short_root / "st-ping-exit",
                budget_s=5.0,
            )
            assert ping_exit_served.wait(timeout=5.0)
            assert ensured is True
            assert ping_exit_ident.is_file()
            assert json.loads(ping_exit_ident.read_text(encoding="utf-8"))["pid"] != os.getpid()
        finally:
            ping_exit_thread.join(timeout=5.0)
            _stop_worker_from_identity(ping_exit_sock)

        # 7. R56-C-B1 security boundary: genuine unframed mid-hook crash (hard TCP/AF_UNIX
        #    reset without a pre-dispatch exit frame) MUST STILL fail closed ("deny").
        crash_sock = short_root / "mid-hook-crash.sock"
        crash_ident = Path(str(crash_sock) + ".identity.json")
        crash_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        crash_srv.bind(str(crash_sock))
        os.chmod(crash_sock, 0o600)
        crash_srv.listen(4)
        crash_ident.write_text(
            json.dumps({"pid": os.getpid(), "plugin_root": str(plugin_root().resolve())}),
            encoding="utf-8",
        )
        os.chmod(crash_ident, 0o600)
        crash_done = threading.Event()

        def _serve_one_unframed_crash() -> None:
            try:
                crash_srv.settimeout(5.0)
                conn, _ = crash_srv.accept()
                try:
                    conn.settimeout(2.0)
                    buf = b""
                    while b"\n" not in buf:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                    # Force hard reset / unframed EOF after request dispatch with NO reply frame.
                    try:
                        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    except OSError:
                        pass
                finally:
                    conn.close()
            finally:
                crash_srv.close()
                crash_done.set()

        crash_thread = threading.Thread(target=_serve_one_unframed_crash, daemon=True)
        crash_thread.start()
        crash_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=short_root / "st-crash",
            python=sys.executable,
            warm_socket=crash_sock,
            warm_worker=True,
        )
        try:
            crash_res = handle_hook_payload(benign_frame, crash_cfg)
            assert crash_done.wait(timeout=5.0)
            assert crash_res["decision"] == "deny", crash_res
            assert "PACT harness unavailable" in str(crash_res.get("reason", "")), crash_res
        finally:
            crash_thread.join(timeout=5.0)
            crash_sock.unlink(missing_ok=True)
            crash_ident.unlink(missing_ok=True)

        # 8. R57-S2 security boundary: post-dispatch error messages containing injected
        #    substrings ("stale-tree", "worker-exiting", "exiting before dispatch") without
        #    pre_dispatch=True MUST fail closed (deny, 0 retries, 0 cold fallback).
        injected_err = "OSError: '/tmp/stale-tree/worker-exiting/exiting before dispatch/x'"
        assert bridge_mod._is_stale_tree_error(injected_err) is False
        assert bridge_mod._is_worker_exiting_error(injected_err) is False
        assert (
            bridge_mod._is_pre_dispatch_worker_exit(
                {"type": "evaluate", "status": "error", "error": injected_err},
                injected_err,
            )
            is False
        )
        assert bridge_mod._is_stale_tree_error("stale-tree") is True
        assert (
            bridge_mod._is_stale_tree_error(
                "warm worker outlived its plugin tree; start a new worker"
            )
            is True
        )
        assert (
            bridge_mod._is_worker_exiting_error(
                "warm worker exiting before dispatch; start a new worker"
            )
            is True
        )
        s2_sock = short_root / "s2-injected-err.sock"
        s2_dummy = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s2_dummy.bind(str(s2_sock))
        os.chmod(s2_sock, 0o600)
        s2_dummy.close()
        s2_ident = Path(str(s2_sock) + ".identity.json")
        s2_ident.write_text(
            json.dumps({"pid": os.getpid(), "plugin_root": str(plugin_root().resolve())}),
            encoding="utf-8",
        )
        os.chmod(s2_ident, 0o600)
        s2_counts = {"eval": 0, "ensure": 0, "cold": 0}

        def _fake_injected_eval(self: WarmTransport, *a: Any, **kw: Any) -> dict[str, Any]:
            s2_counts["eval"] += 1
            return {"type": "evaluate", "status": "error", "error": injected_err}

        def _spy_ensure(*a: Any, **kw: Any) -> bool:
            s2_counts["ensure"] += 1
            return False

        orig_engine_eval = bridge_mod.engine_evaluate

        def _spy_cold(*a: Any, **kw: Any) -> Any:
            s2_counts["cold"] += 1
            return orig_engine_eval(*a, **kw)

        s2_stderr = io.StringIO()
        try:
            with monkeypatch.context() as mp_s2:
                mp_s2.setattr(WarmTransport, "evaluate", _fake_injected_eval)
                mp_s2.setattr(bridge_mod, "_ensure_warm_worker", _spy_ensure)
                mp_s2.setattr(bridge_mod, "engine_evaluate", _spy_cold)
                s2_cfg = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_root(),
                    state_root=short_root / "st-s2",
                    python=sys.executable,
                    warm_socket=s2_sock,
                    warm_worker=True,
                )
                s2_res = handle_hook_payload(benign_frame, s2_cfg, stderr=s2_stderr)
            assert s2_res["decision"] == "deny", s2_res
            assert "PACT harness unavailable" in str(s2_res.get("reason", "")), s2_res
            assert s2_counts == {"eval": 1, "ensure": 0, "cold": 0}, s2_counts
            assert "falling back to cold engine" not in s2_stderr.getvalue()
        finally:
            s2_sock.unlink(missing_ok=True)
            s2_ident.unlink(missing_ok=True)

        # 9. NIT-R57-01 (K08 & K11): inode-rotation fast return in _wait_for_socket_release()
        #    and status=="stale-tree" -> None in _socket_matches_plugin_root() when .identity.json is absent.
        k08_s1 = short_root / "k08-s1.sock"
        k08_s2 = short_root / "k08-s2.sock"
        k08_sock1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        k08_sock2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            k08_sock1.bind(str(k08_s1))
            k08_sock2.bind(str(k08_s2))
            st_old = os.lstat(str(k08_s1))
            st_new = os.lstat(str(k08_s2))
            old_inode = (st_old.st_dev, st_old.st_ino)
            assert old_inode != (st_new.st_dev, st_new.st_ino)
            os.replace(k08_s2, k08_s1)
            t_wait0 = time.monotonic()
            bridge_mod._wait_for_socket_release(
                k08_s1, max_wait_s=1.0, previous_inode=old_inode
            )
            elapsed_wait = time.monotonic() - t_wait0
            assert elapsed_wait < 0.2, elapsed_wait
        finally:
            k08_sock1.close()
            k08_sock2.close()
            k08_s1.unlink(missing_ok=True)
            k08_s2.unlink(missing_ok=True)

        k11_sock = short_root / "k11-ping-no-ident.sock"
        k11_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        k11_srv.bind(str(k11_sock))
        os.chmod(k11_sock, 0o600)
        k11_srv.listen(4)
        k11_served = threading.Event()

        def _serve_one_k11_ping() -> None:
            try:
                k11_srv.settimeout(5.0)
                conn, _ = k11_srv.accept()
                with conn:
                    conn.settimeout(2.0)
                    buf = b""
                    while b"\n" not in buf:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                    conn.sendall(
                        b'{"type":"ping","status":"stale-tree","reason":"warm worker exiting (idle-timeout) before dispatch"}\n'
                    )
                    try:
                        conn.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
            finally:
                k11_srv.close()
                k11_served.set()

        k11_thread = threading.Thread(target=_serve_one_k11_ping, daemon=True)
        k11_thread.start()
        try:
            assert not Path(str(k11_sock) + ".identity.json").exists()
            k11_match = bridge_mod._socket_matches_plugin_root(
                k11_sock, plugin_root(), state_root=short_root / "st-k11"
            )
            assert k11_served.wait(timeout=5.0)
            assert k11_match is None, k11_match
        finally:
            k11_thread.join(timeout=5.0)
            k11_sock.unlink(missing_ok=True)


# ─── Track B Round r01 Remediation Regressions (REM-07..REM-13) ──────────────


def _exercise_failed_spawn_cold_fallback(
    short_root: Path,
    plugin_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    inject_spawn_error: bool = False,
) -> bool:
    """Verify failed warm-worker spawn falls back to the real cold engine (NIT-R03-01 / R12-N2).

    On non-root hosts (euid != 0) when ``inject_spawn_error`` is False, uses an
    unmocked 0o500 socket directory so the real child bind() fails with EACCES.
    Under root (euid == 0, where CAP_DAC_OVERRIDE bypasses 0o500 modes) or when
    ``inject_spawn_error=True``, injects a non-bypassable ``PermissionError`` from
    ``_spawn_warm_worker_detached`` (zero skips, zero stray workers).
    Returns ``use_injected`` so callers can assert which branch executed.
    """
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    use_injected = inject_spawn_error or getattr(os, "geteuid", lambda: 1)() == 0

    ro_sock_dir = short_root / "ro-sock-dir"
    ro_sock_dir.mkdir(mode=0o700, exist_ok=True)
    if not use_injected:
        os.chmod(ro_sock_dir, 0o500)
    ro_repo = short_root / "ro-repo"
    _init_git_repo(ro_repo)
    (ro_repo / ".env").write_text("SECRET=value\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", ".env"], cwd=ro_repo, check=True, capture_output=True)
    err_ro = io.StringIO()
    spawn_intercepted = False
    sock_path = ro_sock_dir / "cannot-bind.sock"
    try:
        with monkeypatch.context() as mp_root:
            if use_injected:
                def _fail_spawn_under_root(*_args: Any, **_kwargs: Any) -> Any:
                    nonlocal spawn_intercepted
                    spawn_intercepted = True
                    raise PermissionError("root-safe simulated warm worker spawn failure")

                mp_root.setattr(bridge_mod, "_spawn_warm_worker_detached", _fail_spawn_under_root)
            ro_cfg = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_dir,
                state_root=short_root / "st-ro",
                warm_socket=sock_path,
                warm_worker=True,
                python=sys.executable,
            )
            ro_deny = handle_hook_payload(
                _base_frame(
                    "PreToolUse",
                    cwd=str(ro_repo),
                    workspacePaths=[str(ro_repo)],
                    toolCall={"id": "t_ro_deny", "name": "run_command", "args": {"CommandLine": "git commit -m leak"}},
                ),
                ro_cfg,
                stderr=err_ro,
            )
            if use_injected:
                assert spawn_intercepted is True
            assert not sock_path.exists()
            assert ro_deny["decision"] == "deny"
            assert ".env" in ro_deny["reason"] or "SACROSANCT" in ro_deny["reason"]
            assert "falling back to cold engine" in err_ro.getvalue()
            ro_allow = handle_hook_payload(
                _base_frame(
                    "PreToolUse",
                    cwd=str(ro_repo),
                    workspacePaths=[str(ro_repo)],
                    toolCall={"id": "t_ro_allow", "name": "run_command", "args": {"CommandLine": "echo ok"}},
                ),
                ro_cfg,
                stderr=io.StringIO(),
            )
            assert ro_allow == {"decision": "allow"}
    finally:
        if not use_injected:
            os.chmod(ro_sock_dir, 0o700)
    return use_injected


def test_rem07_warm_worker_isolation_identity_mode_sunpath_idle_timeout_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REM-07: per-plugin socket hash, identity mismatch fallback, mode/parent checks, >100B fast cold fallback, idle timeout, stripped env, retries."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    from pact_harness.runtime.warm import serve as warm_serve

    # 1. Cross-plugin_root isolation in default_antigravity_socket_path
    plugin_a = tmp_path / "plugin-a"
    plugin_b = tmp_path / "plugin-b"
    shutil.copytree(plugin_root() / "hooks", plugin_a / "hooks")
    shutil.copytree(plugin_root() / "hooks", plugin_b / "hooks")

    st = tmp_path / "st"
    sock_legacy = default_antigravity_socket_path(st)
    sock_a = default_antigravity_socket_path(st, plugin_a)
    sock_b = default_antigravity_socket_path(st, plugin_b)
    assert sock_legacy.name == "antigravity.sock"
    assert sock_a != sock_b
    assert sock_a.name.startswith("ag-") and sock_a.name.endswith(".sock")
    assert sock_b.name.startswith("ag-") and sock_b.name.endswith(".sock")

    # 2. >100B sun_path -> immediate fast cold fallback (<0.5s, zero 2.5s stall!)
    long_dir = tmp_path / ("a" * 60) / ("b" * 60)
    long_sock = long_dir / "too-long.sock"
    assert len(str(long_sock).encode("utf-8")) > 100
    ensure_called = False

    def fail_if_spawned(*args: Any, **kwargs: Any) -> bool:
        nonlocal ensure_called
        ensure_called = True
        return False

    monkeypatch.setenv(WARM_ENV_VAR, "1")
    with monkeypatch.context() as mp:
        mp.setattr(bridge_mod, "_ensure_warm_worker", fail_if_spawned)
        err_long = io.StringIO()
        long_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_a,
            state_root=tmp_path / "st-long",
            warm_socket=long_sock,
            warm_worker=True,
            python=sys.executable,
        )
        t0 = time.monotonic()
        res_long = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                cwd=str(tmp_path),
                workspacePaths=[str(tmp_path)],
                toolCall={"id": "t_long", "name": "run_command", "args": {"CommandLine": "echo hi"}},
            ),
            long_cfg,
            stderr=err_long,
        )
        elapsed_long = time.monotonic() - t0
        assert res_long == {"decision": "allow"}
        assert not ensure_called
        assert "AF_UNIX" in err_long.getvalue()
        assert elapsed_long < 2.0

    t_ens0 = time.monotonic()
    assert (
        bridge_mod._ensure_warm_worker(
            long_sock,
            config=BridgeConfig(warm_worker=True, python=sys.executable),
            plugin_root=plugin_a,
            state_root=tmp_path / "st-long",
            budget_s=2.5,
        )
        is False
    )
    assert time.monotonic() - t_ens0 < 0.5

    # 3. _spawn_warm_worker_detached uses strict env allowlist (SEC-B2-RES) & passes --idle-timeout 600
    captured_popen: dict[str, Any] = {}

    class DummyPopen:
        def poll(self) -> int | None:
            return None

    def spy_popen(cmd: list[str], **kwargs: Any) -> DummyPopen:
        captured_popen["cmd"] = cmd
        captured_popen["kwargs"] = kwargs
        return DummyPopen()

    leaked_vars = (
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_ROOT_CONVERSATION_ID",
        "ANTIGRAVITY_TRAJECTORY_ID",
        "ANTIGRAVITY_SESSION_ID",
        "AGY_SESSION_ID",
        "ANTIGRAVITY_AGENT",
        "PLUGIN_ROOT",
        "PLUGIN_DATA",
        "PACT_WORKTREE_PATH",
        "PACT_ADAPTER",
        "PACT_WARM_DEBUG",
        "AWS_SECRET_ACCESS_KEY",
        "GH_TOKEN",
        "OPENAI_API_KEY",
        "DATABASE_URL",
    )
    with monkeypatch.context() as mp:
        for var in leaked_vars:
            mp.setenv(var, f"leak-{var}")
        # R6-B1: poisoned ambient PYTHONPATH with decoy ahead of PACKAGE_ROOT.parent
        # and extra trailing session entries must NEVER leak into the warm worker.
        mp.setenv("PYTHONPATH", f"/tmp/evil_shadow:{PACKAGE_ROOT.parent}:/tmp/repo_a_src")
        mp.setattr(bridge_mod.subprocess, "Popen", spy_popen)
        bridge_mod._spawn_warm_worker_detached(
            python_exe=sys.executable,
            plugin_root=plugin_a,
            state_root=st,
            socket_path=Path("/tmp/test-spy.sock"),
        )
    assert "--idle-timeout" in captured_popen["cmd"]
    idx = captured_popen["cmd"].index("--idle-timeout")
    assert captured_popen["cmd"][idx + 1] == str(bridge_mod.WARM_IDLE_TIMEOUT_S)
    assert captured_popen["kwargs"]["stdin"] is subprocess.DEVNULL
    assert captured_popen["kwargs"]["stdout"] is subprocess.DEVNULL
    assert captured_popen["kwargs"]["stderr"] is subprocess.DEVNULL
    assert captured_popen["kwargs"]["start_new_session"] is True
    assert captured_popen["kwargs"]["close_fds"] is True
    spawned_env = captured_popen["kwargs"]["env"]
    for var in leaked_vars:
        assert var not in spawned_env, f"{var} leaked into spawned worker env"
    assert spawned_env["PYTHONUNBUFFERED"] == "1"
    assert spawned_env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert spawned_env["PACT_HOME"] == str(st)
    assert spawned_env["CLAUDE_CONFIG_DIR"] == str(st)
    assert "PATH" in spawned_env
    assert "HOME" in spawned_env
    assert spawned_env["PYTHONPATH"] == str(PACKAGE_ROOT.parent)

    # 4. serve(..., idle_timeout_s=...) rejects invalid values and exits cleanly on timeout
    for bad_timeout in (0, -1.0, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            warm_serve(Path("/tmp/never-bound.sock"), plugin_a, idle_timeout_s=bad_timeout)

    with tempfile.TemporaryDirectory(prefix="pact-rem07-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)

        # 4a. Live idle_timeout_s exits cleanly and unlinks socket + identity file
        idle_sock = short_root / "idle.sock"
        idle_thread = threading.Thread(
            target=warm_serve,
            args=(idle_sock, plugin_a),
            kwargs={"idle_timeout_s": 0.2},
            daemon=True,
        )
        idle_thread.start()
        deadline = time.monotonic() + 5.0
        while not idle_sock.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert idle_sock.exists()
        # Verify ping includes plugin_root before idle timeout fires
        ping_status, ping_reply = bridge_mod._ping_warm_socket_info(idle_sock, timeout_s=0.5)
        assert ping_status == "ok"
        assert isinstance(ping_reply, dict) and ping_reply.get("status") == "ok"
        assert ping_reply.get("plugin_root") == str(plugin_a.resolve())
        idle_thread.join(timeout=5.0)
        assert not idle_thread.is_alive(), "warm serve did not exit on idle_timeout_s"
        assert not idle_sock.exists()
        assert not Path(str(idle_sock) + ".identity.json").exists()

        # 5. _validate_warm_socket refuses overly permissive mode (0o644) and symlinked parent dir
        bad_mode_sock = short_root / "world.sock"
        s_bad = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_bad.bind(str(bad_mode_sock))
        os.chmod(bad_mode_sock, 0o644)
        s_bad.close()
        with pytest.raises(UnsafeStatePathError, match="overly permissive"):
            _validate_warm_socket(bad_mode_sock)

        real_parent = short_root / "real-p"
        real_parent.mkdir()
        good_in_real = real_parent / "ok.sock"
        s_ok = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_ok.bind(str(good_in_real))
        os.chmod(good_in_real, 0o600)
        s_ok.close()
        sym_parent = short_root / "sym-p"
        sym_parent.symlink_to(real_parent)
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(sym_parent / "ok.sock")

        # 6. Custom-socket cross-plugin_root identity mismatch -> cold fallback without calling worker!
        worker_a = spawn_worker(
            python=sys.executable,
            plugin_root=plugin_a,
            socket_path=short_root / "shared.sock",
        )
        try:
            eval_called_on_wrong_worker = False
            orig_eval = WarmTransport.evaluate

            def spy_eval(self: WarmTransport, *args: Any, **kwargs: Any) -> dict[str, Any]:
                nonlocal eval_called_on_wrong_worker
                eval_called_on_wrong_worker = True
                return orig_eval(self, *args, **kwargs)

            monkeypatch.setattr(WarmTransport, "evaluate", spy_eval)
            err_mm = io.StringIO()
            cfg_b = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_b,
                state_root=short_root / "st-b",
                warm_socket=worker_a.socket_path,
                warm_worker=True,
                python=sys.executable,
            )
            benign = _base_frame(
                "PreToolUse",
                cwd=str(short_root),
                workspacePaths=[str(short_root)],
                toolCall={"id": "t_mm", "name": "run_command", "args": {"CommandLine": "echo ok"}},
            )
            assert handle_hook_payload(benign, cfg_b, stderr=err_mm) == {"decision": "allow"}
            assert not eval_called_on_wrong_worker, "must NOT execute hooks on mismatched plugin_root worker"
            assert "plugin_root mismatch" in err_mm.getvalue()

            # Even if .identity.json is unlinked, live ping plugin_root mismatch still refuses!
            ident_a = Path(str(worker_a.socket_path) + ".identity.json")
            ident_a.unlink()
            err_mm2 = io.StringIO()
            assert handle_hook_payload(benign, cfg_b, stderr=err_mm2) == {"decision": "allow"}
            assert not eval_called_on_wrong_worker
            assert "plugin_root mismatch" in err_mm2.getvalue()
            monkeypatch.setattr(WarmTransport, "evaluate", orig_eval)
        finally:
            worker_a.stop()

        # 7. Unmocked failed-spawn cold fallback (missing binary & crashing interpreter fail fast!)
        fail_sock = short_root / "fail-spawn.sock"
        err_fail = io.StringIO()
        t_fail0 = time.monotonic()
        res_fail = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                cwd=str(short_root),
                workspacePaths=[str(short_root)],
                toolCall={"id": "t_fs", "name": "run_command", "args": {"CommandLine": "echo ok"}},
            ),
            BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_a,
                state_root=short_root / "st-fail",
                warm_socket=fail_sock,
                warm_worker=True,
                python="/nonexistent/python-binary-for-rem07",
            ),
            stderr=err_fail,
        )
        # Missing python also fails cold engine -> enforced PreToolUse denies cleanly & quickly (MIN-TEST-05)
        assert res_fail["decision"] == "deny"
        assert "falling back to cold engine" in err_fail.getvalue()
        assert "guard unavailable" in res_fail.get("reason", "")
        assert time.monotonic() - t_fail0 < 2.0

        # Unmocked failed-spawn into read-only socket dir -> real cold engine executes and returns verdict!
        # Under root (euid == 0), uses root-safe non-bypassable fallback with zero skips (NIT-R03-01).
        _exercise_failed_spawn_cold_fallback(short_root, plugin_a, monkeypatch)

        # Crashing spawn executable exits immediately -> proc.poll() fail-fast (<0.5s)!
        crash_py = short_root / "crash_py.sh"
        crash_py.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        os.chmod(crash_py, 0o700)
        t_c0 = time.monotonic()
        assert (
            bridge_mod._ensure_warm_worker(
                short_root / "crash.sock",
                config=BridgeConfig(python=str(crash_py), warm_worker=True),
                plugin_root=plugin_a,
                state_root=short_root / "st-crash",
                budget_s=2.5,
            )
            is False
        )
        assert time.monotonic() - t_c0 < 1.0

        # 8. Connect-failure retry succeeds on second attempt; stale-tree retry non-connect error raises AntigravityBridgeError
        retry_sock = short_root / "retry.sock"
        s_r = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_r.bind(str(retry_sock))
        os.chmod(retry_sock, 0o600)
        s_r.close()
        Path(str(retry_sock) + ".identity.json").write_text(
            json.dumps({"plugin_root": str(plugin_a.resolve())}), encoding="utf-8"
        )
        env_allow = EnvelopeV1(
            meta=EnvelopeMeta(hook="test", event="tool.pre", adapter="antigravity", tier=Tier.T2),
            directives=(Directive.allow(),),
        )
        attempts = {"n": 0}

        def connect_then_ok(self: WarmTransport, *a: Any, **kw: Any) -> dict[str, Any]:
            attempts["n"] += 1
            if attempts["n"] == 1:
                return {"type": "evaluate", "status": "error", "error": "warm worker unreachable: [Errno 111] Connection refused"}
            return {"type": "evaluate", "status": "ok", "envelope": env_allow.to_dict()}

        monkeypatch.setattr(WarmTransport, "evaluate", connect_then_ok)
        monkeypatch.setattr(bridge_mod, "_ensure_warm_worker", lambda *a, **kw: True)
        retry_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_a,
            state_root=short_root / "st-retry",
            warm_socket=retry_sock,
            warm_worker=True,
        )
        assert (
            handle_hook_payload(
                _base_frame(
                    "PreToolUse",
                    toolCall={"id": "t_r1", "name": "run_command", "args": {"CommandLine": "echo ok"}},
                ),
                retry_cfg,
            )
            == {"decision": "allow"}
        )
        assert attempts["n"] == 2

        # Stale-tree retry returning a non-connect/non-stale error raises AntigravityBridgeError -> enforced deny
        stale_attempts = {"n": 0}

        def stale_then_boom(self: WarmTransport, *a: Any, **kw: Any) -> dict[str, Any]:
            stale_attempts["n"] += 1
            if stale_attempts["n"] == 1:
                return {"type": "evaluate", "status": "stale-tree", "error": "warm worker outlived its plugin tree"}
            return {"type": "evaluate", "status": "error", "error": "RuntimeError: hook crashed on retry"}

        monkeypatch.setattr(WarmTransport, "evaluate", stale_then_boom)
        monkeypatch.setattr(bridge_mod, "_wait_for_socket_release", lambda *a, **kw: None)
        res_boom = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                toolCall={"id": "t_r2", "name": "run_command", "args": {"CommandLine": "echo ok"}},
            ),
            retry_cfg,
        )
        assert stale_attempts["n"] == 2
        assert res_boom["decision"] == "deny"
        assert "hook crashed on retry" in res_boom["reason"]


def test_rem08_safe_dir_walk_traversal_enotdir_and_tmp_non_fchmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REM-08: positive _ensure_safe_dir, '..'/'.' traversal refusal, ENOTDIR, and never fchmod pre-existing /tmp."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    anchor = tmp_path / "safe-root"
    created = _ensure_safe_dir(anchor / "nested" / "leaf", anchor=anchor)
    assert created.is_dir()
    assert stat.S_IMODE(os.lstat(str(created)).st_mode) == 0o700
    assert bridge_mod._verify_existing_safe_dir(created, anchor=anchor) is True
    assert bridge_mod._verify_existing_safe_dir(anchor / "does-not-exist", anchor=anchor) is False

    # '..' and '.' segment refusal in safe-dir helpers, BridgeConfig, and load_bridge_config
    for bad_path in (anchor / "a" / ".." / "b", Path("a/../b"), Path(".")):
        with pytest.raises(UnsafeStatePathError):
            _ensure_safe_dir(bad_path, anchor=anchor)
        with pytest.raises(UnsafeStatePathError):
            bridge_mod._verify_existing_safe_dir(bad_path, anchor=anchor)
        with pytest.raises(UnsafeStatePathError):
            bridge_mod._path_is_lexically_under(bad_path, anchor)

    for bad_raw in (Path("/tmp/a/../b"), "/tmp/./foo", "."):
        with pytest.raises(ValueError, match="dot segment"):
            BridgeConfig(state_root=bad_raw)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="dot segment"):
            BridgeConfig(warm_socket=bad_raw)  # type: ignore[arg-type]

    dot_cfg = tmp_path / "dot-cfg.json"
    dot_cfg.write_text(json.dumps({"mode": "shadow", "stateRoot": "/tmp/./dot"}), encoding="utf-8")
    with pytest.raises(ValueError, match="dot segment"):
        load_bridge_config(dot_cfg)

    # ENOTDIR: regular file in intermediate component raises UnsafeStatePathError
    blocker = anchor / "not-a-dir"
    blocker.write_text("file", encoding="utf-8")
    with pytest.raises(UnsafeStatePathError):
        _ensure_safe_dir(blocker / "child", anchor=anchor)
    with pytest.raises(UnsafeStatePathError):
        bridge_mod._verify_existing_safe_dir(blocker / "child", anchor=anchor)

    # Unanchored mode (anchor=None): NEVER fchmod pre-existing /tmp or parent dirs!
    fchmod_inodes: list[tuple[int, int]] = []
    real_fchmod = os.fchmod
    tmp_stat = os.stat("/tmp")

    def spy_fchmod(fd: int, mode: int) -> None:
        st_fd = os.fstat(fd)
        fchmod_inodes.append((st_fd.st_dev, st_fd.st_ino))
        real_fchmod(fd, mode)

    monkeypatch.setattr(os, "fchmod", spy_fchmod)
    with tempfile.TemporaryDirectory(prefix="pact-rem08-", dir="/tmp") as existing_parent:
        parent_st = os.stat(existing_parent)
        new_leaf = Path(existing_parent) / "brand-new-leaf"
        _ensure_safe_dir(new_leaf, anchor=None)
        leaf_st = os.stat(new_leaf)
        assert (tmp_stat.st_dev, tmp_stat.st_ino) not in fchmod_inodes
        assert (parent_st.st_dev, parent_st.st_ino) not in fchmod_inodes
        assert (leaf_st.st_dev, leaf_st.st_ino) in fchmod_inodes

    # Direct _OS_ROOT_SYMLINKS traversal test (MIN-TEST-03): allowlisted OS symlink traversed
    # without fchmod-ing its target, while non-allowlisted symlink still raises UnsafeStatePathError.
    real_os_target = tmp_path / "real-os-root"
    real_os_target.mkdir()
    os.chmod(real_os_target, 0o755)
    target_st = os.stat(real_os_target)
    fake_os_link = tmp_path / "fake-os-link"
    fake_os_link.symlink_to(real_os_target)
    unlisted_link = tmp_path / "unlisted-os-link"
    unlisted_link.symlink_to(real_os_target)

    fchmod_inodes.clear()
    with monkeypatch.context() as mp:
        mp.setattr(bridge_mod, "_OS_ROOT_SYMLINKS", (fake_os_link,))
        created_via_os_link = _ensure_safe_dir(fake_os_link / "child-under-os", anchor=None)
        assert created_via_os_link.is_dir()
        assert stat.S_IMODE(os.lstat(str(real_os_target)).st_mode) == 0o755
        assert (target_st.st_dev, target_st.st_ino) not in fchmod_inodes
        child_st = os.stat(created_via_os_link)
        assert (child_st.st_dev, child_st.st_ino) in fchmod_inodes
        assert stat.S_IMODE(child_st.st_mode) == 0o700

        with pytest.raises(UnsafeStatePathError):
            _ensure_safe_dir(unlisted_link / "blocked-child", anchor=None)


def test_rem09_secret_redaction_on_enforced_deny_reasons_and_stderr(tmp_path: Path) -> None:
    """REM-09: enforced PreToolUse deny reasons and stderr diagnostics redact AWS/OpenAI/Stripe/Google/JWT/key-value secrets."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    secrets = [
        "AKIAIOSFODNN7EXAMPLE",
        "ASIA1234567890ABCDEF",
        "sk-1234567890abcdef1234567890abcdef",
        "sk_live_abcdefghijklmnop1234",
        "AIzaSyD-1234567890abcdefGHIJKL_mnop",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        "superSecretPass99!",
        "myTopSecretVal42",
        "apiKeyVal987654",
        "tokVal123456",
    ]
    raw_reason = (
        f"Blocked secret leak: aws={secrets[0]} sts={secrets[1]} openai={secrets[2]} "
        f"stripe={secrets[3]} google={secrets[4]} jwt={secrets[5]} "
        f"password={secrets[6]} secret={secrets[7]} api_key={secrets[8]} access_token={secrets[9]}"
    )

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        state_root=tmp_path / "state",
    )
    res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_sec", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        ),
        cfg,
        evaluator=lambda _ev: [Directive.deny(raw_reason, rule="git_commit_check")],
    )
    assert res["decision"] == "deny"
    for leaked in secrets:
        assert leaked not in res["reason"], f"secret leaked in deny reason: {leaked}"
    assert "[REDACTED]" in res["reason"]

    # Stderr diagnostics also redact secrets via _stderr_log
    err_buf = io.StringIO()
    bridge_mod._stderr_log(err_buf, f"pact-antigravity: error with {raw_reason}")
    err_text = err_buf.getvalue()
    for leaked in secrets:
        assert leaked not in err_text, f"secret leaked in stderr: {leaked}"
    assert "[REDACTED]" in err_text


def test_rem10_and_rem12_board_drain_payload_slug_terminate_unacked_and_shared_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REM-10 & REM-12: structured payload/task_id/summary/timestamp, human Role + PACT: strip, PreInvocation terminate unacked, shared legacy lock + dual namespace yield."""
    import pact_harness.mcp.board as board_mod
    from pact_harness.adapters.antigravity_bridge import LEGACY_PROJECTION_LOCK_FILENAME

    # 1. Real Board end-to-end: PACT:pact-backend-coder + human Role="Backend Coder" drains structured message!
    repo = tmp_path / "repo"
    repo.mkdir()
    state_root = tmp_path / "state"
    root_sid = "aa100001-1111-4111-8111-000000000001"
    child_sid = "bb100002-2222-4222-8222-000000000002"

    board = board_mod.Board(state_root, namespace="antigravity")
    team = board.create_team(
        project_dir=str(repo),
        session_id=root_sid,
        team="session-aa100001",
    )
    lead_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
    }
    member = board.add_member(
        lead_ctx,
        name="coder-ws1",
        agent_type="pact-backend-coder",
    )
    assert member["actor"]["name"] == "coder-ws1"

    task = board.create_task(lead_ctx, subject="Build API", description="Implement endpoint")
    task_id = task["task"]["id"]
    board.send_message(
        lead_ctx,
        to="coder-ws1",
        message="Proceed with schema",
        task_id=task_id,
        summary="Schema approved",
        payload={"endpoint": "/v1/items", "version": 2},
    )

    # Record child with PACT:-prefixed TypeName and human display title Role="Backend Coder"
    record_spawned_children(
        state_root,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "PACT:pact-backend-coder", "Role": "Backend Coder"}],
        result_text=f'{{"conversationId": "{child_sid}"}}',
        project_dir=str(repo),
    )

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"pin_staleness_gate": "enforce"},
        default_role="lead",
        state_root=state_root,
        warm_worker=False,
    )

    # 2. PreInvocation returning terminationBehavior="terminate" MUST omit board_steps AND leave message UNACKED!
    terminated = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=0,
            lastUserInput="run work",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
        evaluator=lambda _ev: [Directive.block("blocked before model runs", gate="pin_staleness_gate")],
    )
    assert terminated.get("terminationBehavior") == "terminate"
    term_texts = [
        s.get("systemMessage", {}).get("systemMessage", "")
        for s in terminated.get("injectSteps", [])
    ]
    assert not any("PACT Board Message" in t for t in term_texts)
    assert any(
        s.get("errorMessage", {}).get("userMessage") == "blocked before model runs"
        for s in terminated.get("injectSteps", [])
    )

    # Next non-terminated PreInvocation STILL receives the unacked board message with payload/task_id/summary/timestamp!
    delivered = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=1,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    steps = delivered.get("injectSteps", [])
    assert len(steps) == 1
    msg_text = steps[0]["systemMessage"]["systemMessage"]
    assert "PACT Board Message from team-lead" in msg_text
    assert f"task_id={task_id}" in msg_text
    assert "at=" in msg_text
    assert "summary=Schema approved" in msg_text
    assert "Proceed with schema" in msg_text
    assert 'payload={"endpoint":"/v1/items","version":2}' in msg_text

    # Third PreInvocation sees empty inbox (now properly acknowledged!)
    after_ack = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=2,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    assert after_ack == {}

    # 3. Payload-only board message (empty message body) is still delivered and not dropped
    def fake_payload_only_drain(*a: Any, **kw: Any) -> dict[str, Any]:
        return {
            "messages": [
                {
                    "id": "msg_po",
                    "from": "team-lead",
                    "message": "",
                    "summary": "",
                    "payload": {"action": "resume", "step": 3},
                }
            ]
        }

    monkeypatch.setattr(board_mod, "drain_session", fake_payload_only_drain)
    monkeypatch.setattr(board_mod, "acknowledge_session", lambda *a, **kw: {"count": 1})
    po_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=3,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
    )
    assert 'payload={"action":"resume","step":3}' in po_out["injectSteps"][0]["systemMessage"]["systemMessage"]

    # 4. Shared .legacy-projection.lock & dual namespace ownership yield (antigravity AND kimi-code)
    st_clean = tmp_path / "st-shared-lock"
    assert ensure_team(st_clean, team_name="session-11112222", session_id="11112222", cwd=str(repo)) is not None
    assert (st_clean / "pact-harness" / LEGACY_PROJECTION_LOCK_FILENAME).is_file()

    st_kimi = tmp_path / "st-kimi-owned"
    (st_kimi / "kimi-code").mkdir(parents=True)
    (st_kimi / "kimi-code" / "legacy-project.json").write_text('{"projectId": "k1"}\n', encoding="utf-8")
    assert ensure_team(st_kimi, team_name="session-33334444", session_id="33334444", cwd=str(repo)) is None
    assert (
        record_team_member(
            st_kimi,
            team_name="session-33334444",
            session_id="33334444",
            cwd=str(repo),
            name="coder",
            agent_type="pact-backend-coder",
        )
        is None
    )
    assert not (st_kimi / "teams").exists()


def test_rem12_adapter_and_bridge_edge_case_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REM-12 & REM-13: run_command truncation/negative-exit/whitespace, Name>Role, CLAUDE.md fail-closed, bootstrap path scoping, cross-root guard, missing convId, batch/swarm/kill, Probe C seam, CLI hints/RecursionError/Stop, event_id."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    from pact_harness.adapters.antigravity import is_child_conversation

    # 1. Truncated run_command output (single-line and multi-line agy 1.6.0 banner), negative signal exit codes, whitespace-only body
    truncated_res = normalize_events(
        _base_frame(
            "PostToolUse",
            toolCall={"id": "t_rc1", "name": "run_command", "args": {"CommandLine": "pytest"}},
            result="The tool's output was truncated to 16000 bytes.\nCommand exited with code 2.\nFAILED test_a.py",
        ),
        default_role="lead",
    )
    assert len(truncated_res) == 1
    assert truncated_res[0].kind == "tool.fail"
    assert truncated_res[0].tool is not None and truncated_res[0].tool.error is not None
    assert truncated_res[0].tool.error["exit_code"] == 2
    assert "FAILED test_a.py" in truncated_res[0].tool.error["message"]

    multiline_trunc = normalize_events(
        _base_frame(
            "PostToolUse",
            toolCall={"id": "t_rc1b", "name": "run_command", "args": {"CommandLine": "pytest"}},
            result=(
                "The tool's output was truncated due to being too long.\n\n"
                "Here is a preview with the middle of the output truncated:\n"
                "Duration: 12s\n"
                "Command exited with code 1.\n\n"
                "Command output:\n"
                "FAILED test_b.py"
            ),
        ),
        default_role="lead",
    )
    assert multiline_trunc[0].kind == "tool.fail"
    assert multiline_trunc[0].tool is not None and multiline_trunc[0].tool.error is not None
    assert multiline_trunc[0].tool.error["exit_code"] == 1
    assert "FAILED test_b.py" in multiline_trunc[0].tool.error["message"]

    neg_signal = normalize_events(
        _base_frame(
            "PostToolUse",
            toolCall={"id": "t_rc2", "name": "run_command", "args": {"CommandLine": "sleep 99"}},
            result="Command exited with code -15.\nTerminated",
        ),
        default_role="lead",
    )
    assert neg_signal[0].kind == "tool.fail"
    assert neg_signal[0].tool is not None and neg_signal[0].tool.error is not None
    assert neg_signal[0].tool.error["exit_code"] == -15

    ws_body = normalize_events(
        _base_frame(
            "PostToolUse",
            toolCall={"id": "t_rc3", "name": "run_command", "args": {"CommandLine": "false"}},
            result="Command exited with code 1.\n   \n\t",
        ),
        default_role="lead",
    )
    assert ws_body[0].kind == "tool.fail"
    assert ws_body[0].tool is not None and ws_body[0].tool.error is not None
    assert ws_body[0].tool.error["exit_code"] == 1
    assert ws_body[0].tool.error["message"].strip() == "Command exited with code 1."

    # 2. Unified Name > Role precedence in BOTH antigravity.py and antigravity_bridge.py
    both_spec = {"TypeName": "pact-backend-coder", "Name": "coder-ws1", "Role": "Backend Coder", "Prompt": "go"}
    ev_both = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_nr", "name": "invoke_subagent", "args": both_spec}),
        default_role="lead",
    )
    assert ev_both[0].payload["name"] == "coder-ws1"

    st_nr = tmp_path / "st-nr"
    cid_nr = "cc120001-1111-4111-8111-000000000001"
    record_spawned_children(
        st_nr,
        root_session_id="aa120001-1111-4111-8111-000000000001",
        child_specs=[both_spec],
        result_text=f'{{"conversationId": "{cid_nr}"}}',
        project_dir="/repo",
    )
    roles_nr = json.loads(roles_state_path(st_nr).read_text(encoding="utf-8"))
    assert roles_nr["sessions"][cid_nr]["agentName"] == "coder-ws1"

    # 3. Batch PreToolUse/PostToolUse invoke_subagent, manage_task(kill), swarm(add|kill)
    batch_args = {
        "Subagents": [
            {"TypeName": "pact-backend-coder", "Name": "coder-1", "Prompt": "task 1"},
            {"TypeName": "pact-test-engineer", "Name": "tester-1", "Prompt": "task 2"},
        ]
    }
    batch_pre = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_bp", "name": "invoke_subagent", "args": batch_args}),
        default_role="lead",
    )
    assert len(batch_pre) == 2
    assert [e.kind for e in batch_pre] == ["agent.spawn.pre", "agent.spawn.pre"]
    assert [e.payload["name"] for e in batch_pre] == ["coder-1", "tester-1"]
    assert batch_pre[0].id != batch_pre[1].id

    batch_post = normalize_events(
        _base_frame("PostToolUse", toolCall={"id": "t_bp", "name": "invoke_subagent", "args": batch_args}, result="ok"),
        default_role="lead",
    )
    assert len(batch_post) == 2
    assert [e.kind for e in batch_post] == ["tool.post", "tool.post"]
    assert batch_post[0].id != batch_post[1].id

    kill_mt = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_mk", "name": "manage_task", "args": {"Action": "kill", "TaskId": "t1"}}),
        default_role="lead",
    )
    assert kill_mt[0].tool is not None and kill_mt[0].tool.canonical == "TaskStop"

    swarm_kill = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_sk", "name": "swarm", "args": {"action": "kill", "id": "w1"}}),
        default_role="lead",
    )
    assert swarm_kill[0].tool is not None and swarm_kill[0].tool.canonical == "TaskStop"
    assert swarm_kill[0].tool.input["task_id"] == "w1"

    swarm_add = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_sa", "name": "swarm", "args": {"action": "add", "TypeName": "pact-backend-coder", "Name": "w2", "Prompt": "p"}}),
        default_role="lead",
    )
    assert swarm_add[0].kind == "agent.spawn.pre"
    assert swarm_add[0].payload["subagent_type"] == "pact-backend-coder"
    assert swarm_add[0].payload["name"] == "w2"
    swarm_add_post = normalize_events(
        _base_frame("PostToolUse", toolCall={"id": "t_sa", "name": "swarm", "args": {"action": "add", "TypeName": "pact-backend-coder", "Name": "w2", "Prompt": "p"}}, result="ok"),
        default_role="lead",
    )
    assert swarm_add_post[0].kind == "tool.post"
    assert swarm_add_post[0].tool is not None and swarm_add_post[0].tool.canonical == "Agent"

    # 4. CLAUDE.md Append=True fail-closed: outside-workspace ancestor symlink, >256KiB, invalid UTF-8, FIFO
    repo_sim = tmp_path / "repo-sim"
    repo_sim.mkdir()
    outside_real = tmp_path / "outside-real"
    outside_real.mkdir()
    (outside_real / "CLAUDE.md").write_text("# Real\n", encoding="utf-8")
    outside_sym = tmp_path / "outside-sym"
    outside_sym.symlink_to(outside_real)
    with pytest.raises(ValueError, match="symlinked CLAUDE.md"):
        normalize_events(
            _base_frame(
                "PreToolUse",
                cwd=str(repo_sim),
                workspacePaths=[str(repo_sim)],
                toolCall={
                    "id": "t_sym_out",
                    "name": "write_file",
                    "args": {"Path": str(outside_sym / "CLAUDE.md"), "Content": "pin", "Append": True},
                },
            ),
            default_role="lead",
        )

    big_dir = tmp_path / "big-claude"
    big_dir.mkdir()
    (big_dir / "CLAUDE.md").write_text("x" * (256 * 1024 + 10), encoding="utf-8")
    with pytest.raises(ValueError, match="exceeding"):
        normalize_events(
            _base_frame(
                "PreToolUse",
                cwd=str(repo_sim),
                toolCall={
                    "id": "t_big",
                    "name": "write_file",
                    "args": {"Path": str(big_dir / "CLAUDE.md"), "Content": "more", "Append": True},
                },
            ),
            default_role="lead",
        )

    bad_utf8_dir = tmp_path / "bad-utf8"
    bad_utf8_dir.mkdir()
    (bad_utf8_dir / "CLAUDE.md").write_bytes(b"\xff\xfe\xfd")
    with pytest.raises(ValueError, match="invalid UTF-8"):
        normalize_events(
            _base_frame(
                "PreToolUse",
                cwd=str(repo_sim),
                toolCall={
                    "id": "t_utf8",
                    "name": "write_file",
                    "args": {"Path": str(bad_utf8_dir / "CLAUDE.md"), "Content": "more", "Append": True},
                },
            ),
            default_role="lead",
        )

    fifo_dir = tmp_path / "fifo-claude"
    fifo_dir.mkdir()
    fifo_claude = fifo_dir / "CLAUDE.md"
    os.mkfifo(fifo_claude)
    with pytest.raises(ValueError, match="non-regular|unreadable"):
        normalize_events(
            _base_frame(
                "PreToolUse",
                cwd=str(repo_sim),
                toolCall={
                    "id": "t_fifo",
                    "name": "write_file",
                    "args": {"Path": str(fifo_claude), "Content": "more", "Append": True},
                },
            ),
            default_role="lead",
        )

    # 5. _is_bootstrap_read_trigger rejects arbitrary repo docs & symlinks, accepts trusted plugin roots
    assert (
        _is_bootstrap_read_trigger(
            {"cwd": str(repo_sim), "toolCall": {"name": "read_file", "args": {"Path": str(repo_sim / "docs" / "skills" / "pact-bootstrap" / "SKILL.md")}}},
            plugin_root=plugin_root(),
            project_dir=str(repo_sim),
        )
        is False
    )
    assert (
        _is_bootstrap_read_trigger(
            {"cwd": str(repo_sim), "toolCall": {"name": "read_file", "args": {"Path": "/plugins/pact/skills/pact-bootstrap/SKILL.md"}}},
            plugin_root=plugin_root(),
            project_dir=str(repo_sim),
        )
        is False
    )
    repo_sym_root = repo_sim / "fake-plug"
    repo_sym_root.symlink_to(plugin_root())
    assert (
        _is_bootstrap_read_trigger(
            {"cwd": str(repo_sim), "toolCall": {"name": "read_file", "args": {"Path": str(repo_sym_root / "skills" / "pact-bootstrap" / "SKILL.md")}}},
            plugin_root=plugin_root(),
            project_dir=str(repo_sim),
        )
        is False
    )
    # Trusted roots accepted: active plugin_root, ~/.gemini/config/plugins/pact, <cwd>/.agents/plugins/pact, $PLUGIN_ROOT
    assert (
        _is_bootstrap_read_trigger(
            {"cwd": str(repo_sim), "toolCall": {"name": "read_file", "args": {"Path": str(plugin_root() / "skills" / "pact-bootstrap" / "SKILL.md")}}},
            plugin_root=plugin_root(),
            project_dir=str(repo_sim),
        )
        is True
    )
    assert (
        _is_bootstrap_read_trigger(
            {"cwd": str(repo_sim), "toolCall": {"name": "read_file", "args": {"Path": str(Path.home() / ".gemini" / "config" / "plugins" / "pact" / "skills" / "pact-bootstrap" / "SKILL.md")}}},
            plugin_root=plugin_root(),
            project_dir=str(repo_sim),
        )
        is True
    )
    assert (
        _is_bootstrap_read_trigger(
            {"cwd": str(repo_sim), "toolCall": {"name": "read_file", "args": {"Path": ".agents/plugins/pact/skills/pact-bootstrap/SKILL.md"}}},
            plugin_root=plugin_root(),
            project_dir=str(repo_sim),
        )
        is True
    )

    # 6. Cross-root teammate overwrite refusal + authoritative clean_root + updatedAt refresh
    st_cr = tmp_path / "st-cross-root"
    root_a = "aaaa0001-1111-4111-8111-000000000001"
    root_b = "bbbb0002-2222-4222-8222-000000000002"
    shared_child = "cccc0003-3333-4333-8333-000000000003"
    record_spawned_children(
        st_cr,
        root_session_id=root_a,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-a"}],
        result_text=f'{{"conversationId": "{shared_child}"}}',
        project_dir="/repo",
        now=1000.0,
    )
    # Different root_b MUST NOT overwrite root_a's teammate entry!
    recorded_b = record_spawned_children(
        st_cr,
        root_session_id=root_b,
        child_specs=[{"TypeName": "pact-test-engineer", "Name": "hijack-b"}],
        result_text=f'{{"conversationId": "{shared_child}"}}',
        project_dir="/repo",
        now=1005.0,
    )
    assert recorded_b == []
    roles_cr = json.loads(roles_state_path(st_cr).read_text(encoding="utf-8"))
    assert roles_cr["sessions"][shared_child]["rootSessionId"] == root_a
    assert roles_cr["sessions"][shared_child]["agentName"] == "coder-a"
    # Authoritative host clean_root overrides stored rootSessionId in returned identity & refreshes updatedAt (>60s)
    ident_fresh = bridge_mod._resolve_conversation_identity(
        st_cr,
        session_id=shared_child,
        project_dir="/repo",
        root_session_id=root_b,
        now=1200.0,
    )
    assert ident_fresh.role == "teammate"
    assert ident_fresh.root_session_id == root_b
    roles_cr2 = json.loads(roles_state_path(st_cr).read_text(encoding="utf-8"))
    assert roles_cr2["sessions"][shared_child]["updatedAt"] == 1200.0

    # 7. Missing conversationId + present rootConversationId is NOT classified as child
    missing_conv_frame = {
        "hookEventName": "PreToolUse",
        "rootConversationId": root_a,
        "cwd": "/repo",
        "toolCall": {"id": "t_mc", "name": "run_command", "args": {"CommandLine": "echo hi"}},
    }
    assert is_child_conversation(missing_conv_frame) is False
    ev_mc = normalize_events(missing_conv_frame, default_role="unknown")
    assert ev_mc[0].actor.role == "unknown"

    # 8. PostToolUse tool.fail on invoke_subagent does NOT record child UUIDs
    st_fail_spawn = tmp_path / "st-fail-spawn"
    cfg_fs = BridgeConfig(
        mode="shadow",
        default_role="lead",
        state_root=st_fail_spawn,
        plugin_root=plugin_root(),
    )
    failed_cid = "dddd0004-4444-4444-8444-000000000004"
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_a,
            rootConversationId=root_a,
            toolCall={"id": "t_fs_sub", "name": "invoke_subagent", "args": {"TypeName": "pact-backend-coder", "Name": "c1", "Prompt": "p"}},
            result=f'Error: subagent failed (conversationId: "{failed_cid}")',
            error="spawn failed",
        ),
        cfg_fs,
        evaluator=lambda _ev: [],
    )
    if roles_state_path(st_fail_spawn).exists():
        assert failed_cid not in json.loads(roles_state_path(st_fail_spawn).read_text(encoding="utf-8")).get("sessions", {})

    # 9. PreToolUse returning ask on invoke_subagent does NOT open a spawn window
    st_ask_win = tmp_path / "st-ask-win"
    cfg_ask = BridgeConfig(
        mode="shadow",
        default_role="lead",
        state_root=st_ask_win,
        plugin_root=plugin_root(),
    )
    ask_res = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=root_a,
            rootConversationId=root_a,
            toolCall={"id": "t_ask_sub", "name": "invoke_subagent", "args": {"TypeName": "pact-backend-coder", "Name": "c1", "Prompt": "p"}},
        ),
        cfg_ask,
        evaluator=lambda _ev: [Directive.ask("confirm spawn?")],
    )
    assert ask_res["decision"] == "ask"
    if roles_state_path(st_ask_win).exists():
        assert json.loads(roles_state_path(st_ask_win).read_text(encoding="utf-8")).get("spawnWindows", []) == []

    # 10. Probe C real vendored track_files & merge_guard_post seam (MIN-TEST-07 / COLD-N12)
    repo_c = tmp_path / "repo-probe-c"
    _init_git_repo(repo_c)
    st_c = tmp_path / "st-probe-c"
    cfg_c = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_c,
        python=sys.executable,
    )
    # Initialize session context first so track_files keys the tracking file to root_a
    err_c = io.StringIO()
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=root_a, cwd=str(repo_c), workspacePaths=[str(repo_c)]),
        cfg_c,
        stderr=err_c,
    )
    (repo_c / "app.py").write_text("x = 1\n", encoding="utf-8")
    assert (
        handle_hook_payload(
            _base_frame(
                "PostToolUse",
                conversationId=root_a,
                cwd=str(repo_c),
                workspacePaths=[str(repo_c)],
                toolCall={"id": "t_tf", "name": "edit_file", "args": {"Path": str(repo_c / "app.py"), "Target": "x = 1", "Replacement": "x = 2"}},
                result="edited",
            ),
            cfg_c,
            stderr=err_c,
        )
        == {}
    )
    tracking_files = list((st_c / "pact-memory" / "session-tracking").glob("*.json"))
    assert len(tracking_files) >= 1, "real vendored track_files must write session-tracking JSON"
    tracked_doc = json.loads(tracking_files[0].read_text(encoding="utf-8"))
    assert any(
        isinstance(entry, dict)
        and entry.get("path", "").endswith("app.py")
        and entry.get("tool") == "Edit"
        for entry in tracked_doc.get("files", [])
    ), tracked_doc

    # Real run_command PostToolUse exit-0, exit-1, and truncated exit-2 frames run cleanly with empty stderr
    for rc_id, rc_res in (
        ("t_rc_ok", "Command exited with code 0.\n\nCommand output:\nall good\n"),
        ("t_rc_fail", "Command exited with code 1.\n\nCommand output:\nerror: failed\n"),
        (
            "t_rc_trunc",
            "The tool's output was truncated due to being too long.\n\n"
            "Here is a preview:\nDuration: 3s\nCommand exited with code 2.\n\nCommand output:\nboom\n",
        ),
    ):
        assert (
            handle_hook_payload(
                _base_frame(
                    "PostToolUse",
                    conversationId=root_a,
                    cwd=str(repo_c),
                    workspacePaths=[str(repo_c)],
                    toolCall={"id": rc_id, "name": "run_command", "args": {"CommandLine": "echo test"}},
                    result=rc_res,
                ),
                cfg_c,
                stderr=err_c,
            )
            == {}
        )

    assert (
        handle_hook_payload(
            _base_frame(
                "PostToolUse",
                conversationId=root_a,
                cwd=str(repo_c),
                workspacePaths=[str(repo_c)],
                toolCall={"id": "t_aq", "name": "ask_question", "args": {"question": "Merge PR #42 with gh pr merge 42?"}},
                result="",
            ),
            cfg_c,
            stderr=err_c,
        )
        == {}
    )
    assert err_c.getvalue() == ""
    assert list(st_c.glob("merge-authorized-*")) == []

    # 11. CLI flag-eating fix (--config --event PreToolUse), event_hint + --config=<off>, RecursionError, Stop error paths
    off_cfg = tmp_path / "off-cli.json"
    off_cfg.write_text(json.dumps({"mode": "off", "enforceGates": []}), encoding="utf-8")
    enf_cfg = tmp_path / "enf-cli.json"
    enf_cfg.write_text(json.dumps({"mode": "shadow", "enforceGates": ["git_commit_check"]}), encoding="utf-8")

    out_fe = io.StringIO()
    assert run_cli_hook(["--config", "--event", "PreToolUse"], stdout=out_fe, stderr=io.StringIO()) == 0
    assert json.loads(out_fe.getvalue())["decision"] == "deny"

    out_hint_off = io.StringIO()
    assert (
        run_cli_hook(
            [f"--config={off_cfg}", "--bogus"],
            stdout=out_hint_off,
            stderr=io.StringIO(),
            event_hint="PreToolUse",
        )
        == 0
    )
    assert json.loads(out_hint_off.getvalue()) == {"decision": "allow"}

    # RecursionError on deeply nested JSON stdin -> clean exit 0 (deny for PreToolUse, allow for Stop)
    deep_json = '{"hookEventName":"PreToolUse","a":' + ("[" * 2500) + ("]" * 2500) + "}"
    out_rec = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(enf_cfg), "--event", "PreToolUse"],
            stdin=io.StringIO(deep_json),
            stdout=out_rec,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_rec.getvalue())["decision"] == "deny"

    # Stop error paths ALL emit {"decision": "allow"} at exit 0
    for stop_stdin, stop_argv in [
        ("{broken", ["--config", str(enf_cfg), "--event", "Stop"]),
        ('{"hookEventName": "Stop", broken', ["--config", str(enf_cfg)]),
        ("[]", ["--config", str(enf_cfg), "--event", "Stop"]),
        ("", ["--config", str(enf_cfg), "--event", "Stop"]),
        ('{"hookEventName":"Stop"}', ["--config", str(tmp_path / "missing-cfg.json"), "--event", "Stop"]),
    ]:
        out_stop_err = io.StringIO()
        assert (
            run_cli_hook(
                stop_argv,
                stdin=io.StringIO(stop_stdin),
                stdout=out_stop_err,
                stderr=io.StringIO(),
            )
            == 0
        )
        assert json.loads(out_stop_err.getvalue()) == {"decision": "allow"}, (stop_stdin, stop_argv)

    # 12. _event_id: same-second timestamp tool calls without toolCall.id remain collision-free
    no_id_frame = _base_frame(
        "PreToolUse",
        timestamp="2026-12-18T10:00:00Z",
        toolCall={"name": "run_command", "args": {"CommandLine": "echo hi"}},
    )
    ev1 = normalize_events(no_id_frame, default_role="lead")[0]
    ev2 = normalize_events(no_id_frame, default_role="lead")[0]
    assert ev1.id != ev2.id

    # Same-second timestamp with different args also produces distinct deterministic IDs when toolCall.id is present
    f_args1 = _base_frame(
        "PreToolUse",
        timestamp="2026-12-18T10:00:00Z",
        toolCall={"id": "same_id", "name": "run_command", "args": {"CommandLine": "echo 1"}},
    )
    f_args2 = _base_frame(
        "PreToolUse",
        timestamp="2026-12-18T10:00:00Z",
        toolCall={"id": "same_id", "name": "run_command", "args": {"CommandLine": "echo 2"}},
    )
    assert normalize_events(f_args1, default_role="lead")[0].id != normalize_events(f_args2, default_role="lead")[0].id

    # 13. Isolation fixture clears KIMI_* and AGY_* while preserving PACT_GH
    assert "KIMI_PLUGIN_ROOT" not in os.environ
    assert "AGY_SESSION_ID" not in os.environ


# ─── Cycle 2 Remediation Regressions (SEC-B2-RES..COLD-N14) ──────────────────


def test_cycle2_remediation_redaction_concurrency_config_dir_team_norm_and_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cycle 2: truncated/colon/multiline secret redaction, busy/replacement warm-worker safety, config_dir bootstrap, team-name adoption, unified conversation IDs, Stop {}."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod
    from pact_harness.adapters.antigravity import conversation_ids_differ, is_child_conversation
    from pact_harness.runtime.warm import serve as warm_serve
    from pact_harness.runtime.worker_identity import (
        identity_record_path,
        remove_identity_record,
        write_identity_record,
    )

    # 1. SEC-B5-RES: truncated 30-char unclosed quoted preview, colon delimiters, hyphenated keys, AccountKey, *_token, multiline ordering
    sec_cases = [
        ('password = "SuperSecretPasswor...', "SuperSecretPasswor"),
        ('password: "mysecret123"', "mysecret123"),
        ("DB_PASSWORD=topsecret99", "topsecret99"),
        ("api-key: key_abc_123456", "key_abc_123456"),
        ("secret-key = 'unclosed_secret_val", "unclosed_secret_val"),
        ("AccountKey=AbCdEf123456==;EndpointSuffix=core", "AbCdEf123456=="),
        ("github_token=ghp_1234567890abcdef1234567890", "ghp_1234567890abcdef1234567890"),
    ]
    for raw_line, secret_val in sec_cases:
        sanitized = bridge_mod._sanitize_reason(f"Blocked: {raw_line}")
        assert secret_val not in sanitized, (raw_line, sanitized)
        assert "[REDACTED]" in sanitized, (raw_line, sanitized)

    # Multiline redaction runs BEFORE newline collapse so next line is preserved intact
    multiline_input = 'Match line 1\npassword = "SuperSecretPasswor...\nSAFE_NEXT_LINE_MARKER'
    multiline_sanitized = bridge_mod._sanitize_reason(multiline_input)
    assert "SuperSecretPasswor" not in multiline_sanitized
    assert "SAFE_NEXT_LINE_MARKER" in multiline_sanitized
    multiline_shadow = bridge_mod._redact_shadow_reason(multiline_input)
    assert "SuperSecretPasswor" not in multiline_shadow
    assert "SAFE_NEXT_LINE_MARKER" in multiline_shadow

    # 2. COLD-N3 + COLD-N1 (0700 mkdir): parent dir created 0700, busy worker never unlinked,
    #    older worker finally: / idle_timeout never unlinks replacement worker's socket or identity!
    plugin_copy = tmp_path / "plugin-c2"
    shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")

    with tempfile.TemporaryDirectory(prefix="pact-c2w-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)

        # 2a. write_identity_record creates parent dir with mode 0700
        fresh_parent = short_root / "fresh-harness"
        fresh_sock = fresh_parent / "w.sock"
        write_identity_record(fresh_sock, plugin_copy)
        assert stat.S_IMODE(os.lstat(str(fresh_parent)).st_mode) == 0o700
        # remove_identity_record with mismatched expected_pid leaves record intact
        remove_identity_record(fresh_sock, expected_pid=os.getpid() + 99999)
        assert identity_record_path(fresh_sock).is_file()
        remove_identity_record(fresh_sock, expected_pid=os.getpid())
        assert not identity_record_path(fresh_sock).exists()

        # 2b. Busy >250ms worker is NOT unlinked by concurrent _ensure_warm_worker()
        busy_sock = short_root / "busy.sock"
        busy_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        busy_srv.bind(str(busy_sock))
        os.chmod(busy_sock, 0o600)
        busy_srv.listen(4)
        busy_inode_before = os.lstat(str(busy_sock)).st_ino
        identity_record_path(busy_sock).write_text(
            json.dumps({"pid": os.getpid(), "plugin_root": str(plugin_copy.resolve())}),
            encoding="utf-8",
        )
        busy_stop = threading.Event()

        def hold_busy_connection() -> None:
            busy_srv.settimeout(0.2)
            try:
                while not busy_stop.is_set():
                    try:
                        conn, _ = busy_srv.accept()
                    except (TimeoutError, socket.timeout):
                        continue
                    except OSError:
                        break
                    with conn:
                        busy_stop.wait(timeout=0.6)
            finally:
                busy_srv.close()

        busy_thread = threading.Thread(target=hold_busy_connection, daemon=True)
        busy_thread.start()
        try:
            ping_st, _ = bridge_mod._ping_warm_socket_info(busy_sock, timeout_s=0.1)
            assert ping_st == "busy"
            ens_ok = bridge_mod._ensure_warm_worker(
                busy_sock,
                config=BridgeConfig(python=sys.executable, warm_worker=True),
                plugin_root=plugin_copy,
                state_root=short_root / "st-busy",
                budget_s=1.0,
            )
            assert ens_ok is False
            assert busy_sock.exists(), "busy worker socket must NEVER be unlinked"
            assert os.lstat(str(busy_sock)).st_ino == busy_inode_before
        finally:
            busy_stop.set()
            busy_thread.join(timeout=3.0)

        # 2c. Older warm.serve worker exiting on idle_timeout_s NEVER unlinks replacement worker's socket or identity!
        repl_sock = short_root / "repl-dir" / "repl.sock"
        old_thread = threading.Thread(
            target=warm_serve,
            args=(repl_sock, plugin_copy),
            kwargs={"idle_timeout_s": 1.2},
            daemon=True,
        )
        old_thread.start()
        deadline = time.monotonic() + 5.0
        while not (repl_sock.exists() and identity_record_path(repl_sock).is_file()) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert repl_sock.exists()
        assert stat.S_IMODE(os.lstat(str(repl_sock.parent)).st_mode) == 0o700
        old_inode = os.lstat(str(repl_sock)).st_ino

        # Spawn real replacement Worker 2 (separate subprocess PID & new socket inode) while Worker 1 is still alive
        w2_env = dict(os.environ)
        w2_env["PYTHONPATH"] = str(PACKAGE_ROOT.parent)
        w2_proc = subprocess.Popen(
            [
                sys.executable,
                "-P",
                "-m",
                "pact_harness",
                "serve",
                "--socket",
                str(repl_sock),
                "--plugin-root",
                str(plugin_copy),
            ],
            env=w2_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_deadline = time.monotonic() + 10.0
            new_inode = old_inode
            while time.monotonic() < wait_deadline:
                if repl_sock.exists() and identity_record_path(repl_sock).is_file():
                    try:
                        cur_ident = json.loads(identity_record_path(repl_sock).read_text(encoding="utf-8"))
                        cur_ino = os.lstat(str(repl_sock)).st_ino
                    except (OSError, ValueError):
                        cur_ident = {}
                        cur_ino = old_inode
                    if cur_ident.get("pid") == w2_proc.pid and cur_ino != old_inode:
                        new_inode = cur_ino
                        break
                time.sleep(0.025)
            assert new_inode != old_inode, "replacement worker did not bind a new socket inode"
            ident_w2 = json.loads(identity_record_path(repl_sock).read_text(encoding="utf-8"))
            assert ident_w2["pid"] == w2_proc.pid

            # Wait for Worker 1 to hit idle_timeout_s and execute its finally: cleanup
            old_thread.join(timeout=5.0)
            assert not old_thread.is_alive()

            # Worker 2's socket and identity MUST survive untouched and answer ping!
            assert repl_sock.exists()
            assert os.lstat(str(repl_sock)).st_ino == new_inode
            assert identity_record_path(repl_sock).is_file()
            ident_after = json.loads(identity_record_path(repl_sock).read_text(encoding="utf-8"))
            assert ident_after["pid"] == w2_proc.pid
            st_after, rep_after = bridge_mod._ping_warm_socket_info(repl_sock, timeout_s=0.5)
            assert st_after == "ok" and isinstance(rep_after, dict) and rep_after.get("status") == "ok"
        finally:
            if w2_proc.poll() is None:
                w2_proc.terminate()
                try:
                    w2_proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    w2_proc.kill()
                    w2_proc.wait(timeout=5.0)

    # 3. COLD-N7 & SEC-NEW-N1: custom --antigravity-home Read-based Claim-on-Bootstrap works via config_dir
    #    even when PLUGIN_ROOT, ANTIGRAVITY_PLUGIN_ROOT, and ANTIGRAVITY_CONFIG_DIR are unset.
    custom_plugin = tmp_path / "custom-agy-home" / "plugins" / "pact"
    (custom_plugin / "skills" / "pact-bootstrap").mkdir(parents=True)
    custom_state = tmp_path / "custom-state"
    custom_repo = tmp_path / "custom-repo"
    _init_git_repo(custom_repo)
    custom_cfg_path = custom_plugin / "pact-config.json"
    custom_cfg_path.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "unknown",
                "stateRoot": str(custom_state),
                "python": sys.executable,
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    for env_var in ("PLUGIN_ROOT", "ANTIGRAVITY_PLUGIN_ROOT", "ANTIGRAVITY_CONFIG_DIR"):
        monkeypatch.delenv(env_var, raising=False)
    loaded_custom = load_bridge_config(custom_cfg_path)
    assert loaded_custom.config_dir == custom_plugin.resolve()
    custom_conv = "c2000007-1111-4111-8111-000000000007"
    boot_custom = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId=custom_conv,
            cwd=str(custom_repo),
            workspacePaths=[str(custom_repo)],
            toolCall={
                "id": "t_c2_boot",
                "name": "read_file",
                "args": {"Path": str(custom_plugin / "skills" / "pact-bootstrap" / "SKILL.md")},
            },
        ),
        loaded_custom,
        evaluator=lambda _ev: [],
    )
    assert boot_custom == {"decision": "allow"}
    roles_custom = json.loads(roles_state_path(custom_state).read_text(encoding="utf-8"))
    assert roles_custom["sessions"][custom_conv]["role"] == "lead"

    # 4. COLD-N8: uppercase/underscored team names normalize to board_legacy SAFE_COMPONENT & adopt cleanly
    st_norm = tmp_path / "st-team-norm"
    repo_norm = tmp_path / "repo-team-norm"
    repo_norm.mkdir()
    norm_sid = "c2000008-1111-4111-8111-000000000008"
    mirrored = ensure_team(st_norm, team_name="Session_ABC_123", session_id=norm_sid, cwd=str(repo_norm))
    assert mirrored is not None
    assert mirrored["name"] == "session-abc-123"
    assert (st_norm / "teams" / "session-abc-123" / "config.json").is_file()
    assert not (st_norm / "teams" / "Session_ABC_123").exists()

    # Persisted mixed-case team_name in pact-session-context.json also normalizes
    ctx_dir = st_norm / "pact-sessions" / repo_norm.name / norm_sid
    ctx_dir.mkdir(parents=True)
    (ctx_dir / "pact-session-context.json").write_text(
        json.dumps({"team_name": "Session_ABC_123"}), encoding="utf-8"
    )
    assert resolve_session_team_name(st_norm, norm_sid, str(repo_norm)) == "session-abc-123"
    assert bridge_mod._normalize_team_name("___").startswith("session-")

    # Unsafe traversal names STILL raise ValueError
    for unsafe_team in ("../evil", "a/b", "..", "bad name"):
        with pytest.raises(ValueError, match="unsafe team name"):
            ensure_team(st_norm, team_name=unsafe_team, session_id=norm_sid, cwd=str(repo_norm))

    # Real Board.create_team cleanly adopts the bridge-mirrored normalized team!
    board_norm = board_mod.Board(st_norm, namespace="antigravity")
    adopted = board_norm.create_team(
        project_dir=str(repo_norm),
        session_id=norm_sid,
        team="session-abc-123",
    )
    assert adopted["team"]["name"] == "session-abc-123"

    # 5. COLD-N10: unified leaf + sanitized comparison agrees across is_child_conversation,
    #    _resolve_conversation_identity, and claim_lead_role!
    hier_uuid = "ec33ebf9-0cba-4100-8142-c61503f6c587"
    hier_conv = f"v1/default/devbox/{hier_uuid}"
    assert conversation_ids_differ(hier_conv, hier_uuid) is False
    assert is_child_conversation({"conversationId": hier_conv, "rootConversationId": hier_uuid}) is False

    st_hier = tmp_path / "st-hier"
    ident_same = bridge_mod._resolve_conversation_identity(
        st_hier, session_id=hier_conv, root_session_id=hier_uuid, default_role="unknown"
    )
    assert ident_same.role == "unknown"
    assert claim_lead_role(st_hier, session_id=hier_conv, root_session_id=hier_uuid) == ("lead", True)

    # >64-char prefix collision is STILL classified as child across all 3 helpers!
    long_conv = "a" * 64 + "1"
    long_root = "a" * 64 + "2"
    assert conversation_ids_differ(long_conv, long_root) is True
    assert is_child_conversation({"conversationId": long_conv, "rootConversationId": long_root}) is True
    assert claim_lead_role(st_hier, session_id=long_conv, root_session_id=long_root) == ("teammate", False)
    ident_diff = bridge_mod._resolve_conversation_identity(
        st_hier, session_id=long_conv, root_session_id=long_root, default_role="unknown"
    )
    assert ident_diff.role == "teammate"

    # 6. COLD-N14: run_cli_hook(["--event", "Stop"]) with valid {} missing hookEventName returns {"decision": "allow"}
    out_stop_empty_obj = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(custom_cfg_path), "--event", "Stop"],
            stdin=io.StringIO("{}"),
            stdout=out_stop_empty_obj,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_stop_empty_obj.getvalue()) == {"decision": "allow"}


def test_cycle3_track_b_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regressions for Cycle 3 Track B fixes: R3-S3, R3-N1, R3-S4, R3-N2, NIT-R03-01."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod
    from pact_harness.runtime.worker_identity import (
        identity_record_path,
        write_identity_record,
    )

    plugin_c3 = tmp_path / "plugin-c3"
    shutil.copytree(plugin_root() / "hooks", plugin_c3 / "hooks")

    # 1. R3-S3 & R3-N1: warm.serve() creates AF_UNIX socket atomically at 0600 under umask 0022
    #    (even with os.chmod stubbed to a no-op!) AND write_identity_record creates *.identity.json at 0600.
    short_base = "/tmp" if len(str(tmp_path).encode("utf-8")) > 55 else str(tmp_path)
    with tempfile.TemporaryDirectory(prefix="pact-c3-", dir=short_base) as short_dir:
        short_root = Path(short_dir)
        sock_path = short_root / "pact-harness" / "atomic.sock"
        ident_path = identity_record_path(sock_path)
        package_src = str(Path(bridge_mod.__file__).resolve().parents[2])
        env_sub = dict(os.environ)
        env_sub["PYTHONPATH"] = package_src
        script = (
            "import os, pathlib; "
            "os.umask(0o022); "
            "os.chmod = lambda *_a, **_kw: None; "
            "from pact_harness.runtime.warm import serve; "
            f"serve(pathlib.Path({str(sock_path)!r}), pathlib.Path({str(plugin_c3)!r}), idle_timeout_s=0.6)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            env=env_sub,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise AssertionError(
                        f"worker subprocess exited early ({proc.returncode}): {proc.stderr.read()}"
                    )
                if sock_path.exists() and ident_path.is_file():
                    break
                time.sleep(0.02)
            assert sock_path.exists(), "warm worker socket was not created"
            assert ident_path.is_file(), "warm worker identity file was not created"
            # R3-S3: bind() itself created inode at 0600 without needing os.chmod()
            assert (os.lstat(sock_path).st_mode & 0o777) == 0o600
            # R3-N1: write_identity_record created *.identity.json at 0600
            assert (os.lstat(ident_path).st_mode & 0o777) == 0o600
            assert proc.wait(timeout=10.0) == 0
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5.0)

        # Direct unit check of R3-N1 under umask 0022
        direct_sock = short_root / "direct.sock"
        old_umask = os.umask(0o022)
        try:
            written = write_identity_record(direct_sock, plugin_c3)
            assert (os.lstat(written).st_mode & 0o777) == 0o600
        finally:
            os.umask(old_umask)

    # 2. R3-S4: >64-char conversation IDs sharing a 64-char prefix get distinct collision-resistant keys
    #    in antigravity-roles.json so child hooks NEVER overwrite or demote the lead!
    st_long = tmp_path / "st-long-ids"
    lead_id = "a" * 64 + "2"
    child_id = "a" * 64 + "1"
    std_uuid = "ec33ebf9-0cba-4100-8142-c61503f6c587"
    assert bridge_mod._role_session_key(std_uuid) == sanitize_session_id(std_uuid)
    assert bridge_mod._role_session_key(f"v1/default/devbox/{std_uuid}") == std_uuid
    lead_key = bridge_mod._role_session_key(lead_id)
    child_key = bridge_mod._role_session_key(child_id)
    assert len(lead_key) == 64 and len(child_key) == 64
    assert lead_key != child_key

    assert claim_lead_role(st_long, session_id=lead_id, root_session_id=lead_id) == ("lead", True)
    child_ident = bridge_mod._resolve_conversation_identity(
        st_long,
        session_id=child_id,
        root_session_id=lead_id,
        default_role="unknown",
    )
    assert child_ident.role == "teammate"
    assert child_ident.root_session_id == sanitize_session_id(lead_id)
    assert child_ident.root_role_key == lead_key

    # Lead resolves again and MUST remain "lead" (never overwritten or demoted by child!)
    lead_ident = bridge_mod._resolve_conversation_identity(
        st_long,
        session_id=lead_id,
        root_session_id=lead_id,
        default_role="unknown",
    )
    assert lead_ident.role == "lead"
    assert lead_ident.root_session_id == sanitize_session_id(lead_id)
    assert lead_ident.root_role_key == lead_key
    assert bridge_mod._lookup_pinned_role(st_long, lead_id)[0] == "lead"
    assert bridge_mod._lookup_pinned_role(st_long, child_id)[0] == "teammate"

    roles_data = json.loads(roles_state_path(st_long).read_text(encoding="utf-8"))
    assert roles_data["sessions"][lead_key]["role"] == "lead"
    assert roles_data["sessions"][child_key]["role"] == "teammate"

    # 3. R3-N2: _drain_board_messages lowercases mixed-case agentName ("Coder-1") and drops
    #    RESERVED_NAMES ("lead", "team-lead", "UNKNOWN") to member_name=None while handling "system" safely.
    st_board = tmp_path / "st-board-r3n2"
    proj_board = tmp_path / "proj-board-r3n2"
    proj_board.mkdir()
    board_sid = "c3000002-1111-4111-8111-000000000002"
    board = board_mod.Board(st_board, namespace="antigravity")
    created = board.create_team(project_dir=str(proj_board), session_id=board_sid, team="r3n2-team")
    lead_ctx = {
        "project_dir": str(proj_board),
        "session_id": board_sid,
        "team": created["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": created["token"]},
    }
    board.add_member(
        lead_ctx,
        name="coder-1",
        agent_type="pact-backend-coder",
    )

    # 3a. Mixed-case "Coder-1" normalizes to "coder-1" and delivers cleanly
    board.send_message(lead_ctx, to="coder-1", message="hello mixed-case")
    err_mixed = io.StringIO()
    steps_mixed, ack_mixed = bridge_mod._drain_board_messages(
        st_board,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="Coder-1",
        project_dir=str(proj_board),
        board_session_id=board_sid,
        stderr=err_mixed,
    )
    assert err_mixed.getvalue() == ""
    assert len(steps_mixed) == 1
    assert "hello mixed-case" in steps_mixed[0]["systemMessage"]["systemMessage"]
    assert ack_mixed is not None
    ack_mixed()

    # 3b. Lead-impersonating tokens vs non-lead reserved display roles (R47-C-B2 / R52 Row 9b SSOT):
    #     - Lead-impersonating tokens ("lead", "team-lead", "orchestrator", "pact-orchestrator")
    #       fail closed unconditionally across ALL agent_name_source values (including "role").
    #     - Non-lead reserved tokens ("UNKNOWN", "user", "peer", "external", "solo") fail closed
    #       for untagged (None) and "explicit", while preserving unique-profile fallback strictly
    #       for display-Role ("role"); multi-word "Backend Lead" also drains unique coder-1 cleanly.
    board.send_message(lead_ctx, to="coder-1", message="lead-tokens-must-not-drain")
    for lead_tok in ("lead", "team-lead", "orchestrator", "pact-orchestrator"):
        for any_src in (None, "explicit", "role", "default_secretary"):
            err_lt = io.StringIO()
            steps_lt, ack_lt = bridge_mod._drain_board_messages(
                st_board,
                role="teammate",
                agent_type="pact-backend-coder",
                agent_name=lead_tok,
                agent_name_source=any_src,
                project_dir=str(proj_board),
                board_session_id=board_sid,
                stderr=err_lt,
            )
            assert err_lt.getvalue() == ""
            assert steps_lt == [] and ack_lt is None, (lead_tok, any_src)
    # Drain the untouched lead-token probe message cleanly via legitimate display Role="Backend Lead"
    err_bl = io.StringIO()
    steps_bl, ack_bl = bridge_mod._drain_board_messages(
        st_board,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="Backend Lead",
        agent_name_source="role",
        project_dir=str(proj_board),
        board_session_id=board_sid,
        stderr=err_bl,
    )
    assert err_bl.getvalue() == ""
    assert len(steps_bl) == 1 and "lead-tokens-must-not-drain" in steps_bl[0]["systemMessage"]["systemMessage"]
    assert ack_bl is not None
    ack_bl()

    for reserved_name in ("UNKNOWN", "user", "peer", "external", "solo"):
        marker = f"hello reserved {reserved_name}"
        board.send_message(lead_ctx, to="coder-1", message=marker)
        for blocked_src in (None, "explicit"):
            err_blk = io.StringIO()
            steps_blk, ack_blk = bridge_mod._drain_board_messages(
                st_board,
                role="teammate",
                agent_type="pact-backend-coder",
                agent_name=reserved_name,
                agent_name_source=blocked_src,
                project_dir=str(proj_board),
                board_session_id=board_sid,
                stderr=err_blk,
            )
            assert err_blk.getvalue() == ""
            assert steps_blk == [] and ack_blk is None, (reserved_name, blocked_src)
        err_res = io.StringIO()
        steps_res, ack_res = bridge_mod._drain_board_messages(
            st_board,
            role="teammate",
            agent_type="pact-backend-coder",
            agent_name=reserved_name,
            agent_name_source="role",
            project_dir=str(proj_board),
            board_session_id=board_sid,
            stderr=err_res,
        )
        assert err_res.getvalue() == ""
        assert len(steps_res) == 1
        assert marker in steps_res[0]["systemMessage"]["systemMessage"]
        assert ack_res is not None
        ack_res()

    # 3c. Non-reserved unmatched slug "system" never crashes (hook_binding_not_found handled silently)
    board.send_message(lead_ctx, to="coder-1", message="still waiting for coder-1")
    err_sys = io.StringIO()
    steps_sys, ack_sys = bridge_mod._drain_board_messages(
        st_board,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="system",
        project_dir=str(proj_board),
        board_session_id=board_sid,
        stderr=err_sys,
    )
    assert err_sys.getvalue() == ""
    assert steps_sys == []
    assert ack_sys is None
    # Unread message remains intact for coder-1
    steps_after, ack_after = bridge_mod._drain_board_messages(
        st_board,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="coder-1",
        project_dir=str(proj_board),
        board_session_id=board_sid,
        stderr=io.StringIO(),
    )
    assert len(steps_after) == 1
    assert "still waiting for coder-1" in steps_after[0]["systemMessage"]["systemMessage"]
    assert ack_after is not None
    ack_after()

    # 4. NIT-R03-01 / R12-N2: injected spawn PermissionError fallback path passes cleanly without spawning a stray worker
    monkeypatch.setenv(WARM_ENV_VAR, "1")
    with tempfile.TemporaryDirectory(prefix="pact-c3root-", dir=short_base) as root_short_dir:
        assert (
            _exercise_failed_spawn_cold_fallback(
                Path(root_short_dir),
                plugin_c3,
                monkeypatch,
                inject_spawn_error=True,
            )
            is True
        )


def test_cycle4_track2_regressions(tmp_path: Path) -> None:
    """Non-mocked regressions for Cycle 4 Track 2: R4-C8, R4-C7b, and R4-C7a."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod

    # ── 1. R4-C8: parse_bridge_config pure helper & SSOT parity with load_bridge_config ──
    cfg_dir = tmp_path / "plugin-cfg-dir"
    cfg_dir.mkdir()
    blank_opt_doc = {
        "mode": "shadow",
        "enforceGates": ["git_commit_check"],
        "gates": {"dispatch_gate": "shadow"},
        "defaultRole": "lead",
        "pluginRoot": "",
        "stateRoot": "",
        "warmSocket": "   ",
        "python": "   ",
        "warmWorker": False,
    }
    parsed = parse_bridge_config(blank_opt_doc, config_dir=cfg_dir, source="mem-config.json")
    assert parsed.mode == "shadow"
    assert parsed.enforce_gates == ("git_commit_check",)
    assert parsed.gates == {"dispatch_gate": "shadow"}
    assert parsed.default_role == "lead"
    assert parsed.plugin_root is None
    assert parsed.state_root is None
    assert parsed.warm_socket is None
    assert parsed.python is None
    assert parsed.warm_worker is False
    assert parsed.config_dir == cfg_dir

    # File-backed load_bridge_config delegates to parse_bridge_config with 100% parity
    cfg_file = cfg_dir / "pact-config.json"
    cfg_file.write_text(json.dumps(blank_opt_doc), encoding="utf-8")
    loaded = load_bridge_config(cfg_file)
    assert loaded == parse_bridge_config(blank_opt_doc, config_dir=cfg_dir.resolve())

    # Snake_case keys & None defaults
    snake_parsed = parse_bridge_config(
        {
            "enforce_gates": None,
            "gates": None,
            "default_role": "unknown",
            "warm_worker": None,
        }
    )
    assert snake_parsed.enforce_gates == ()
    assert snake_parsed.gates == {}
    assert snake_parsed.default_role == "unknown"
    assert snake_parsed.warm_worker is True

    # Invalid inputs raise ValueError naming source
    for bad_doc in (["not", "a", "dict"], "plain-str", 42, None):
        with pytest.raises(ValueError, match="custom-source\\.json.*JSON object"):
            parse_bridge_config(bad_doc, source="custom-source.json")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="mode must be one of"):
        parse_bridge_config({"mode": "bogus"})
    with pytest.raises(ValueError, match="default_role must be one of"):
        parse_bridge_config({"defaultRole": "admin"})
    with pytest.raises(ValueError, match="dot segment"):
        parse_bridge_config({"stateRoot": "/tmp/../escape"})
    with pytest.raises(ValueError, match="dot segment"):
        parse_bridge_config({"warmSocket": "/tmp/../sock"})

    # ── 2. R4-C7b: >64-char child extraction preserves distinct keys & excludes echoed root ──
    st_c7b = tmp_path / "st-r4-c7b"
    root_long = "c" * 64 + "0"
    child_a = "c" * 64 + "1"
    child_b = "c" * 64 + "2"
    root_key = bridge_mod._role_session_key(root_long)
    key_a = bridge_mod._role_session_key(child_a)
    key_b = bridge_mod._role_session_key(child_b)
    assert len({root_key, key_a, key_b}) == 3
    assert sanitize_session_id(root_long) == sanitize_session_id(child_a) == sanitize_session_id(child_b) == "c" * 64

    # Claim lead first so we also prove echoed >64-char root is never overwritten or included
    assert claim_lead_role(st_c7b, session_id=root_long, root_session_id=root_long) == ("lead", True)
    mixed_ndjson = (
        f'{{"conversationId": "{root_long}"}}\n'
        f'{{"conversationId": "v1/default/org/{child_a}"}}\n'
        f'{{"conversationId": "{child_b}"}}'
    )
    assert bridge_mod._extract_spawned_child_ids(mixed_ndjson, exclude_id=root_long) == [
        key_a,
        key_b,
    ]
    mixed_result = json.dumps(
        {
            "conversationId": root_long,
            "subagents": [
                {"name": "coder-alpha", "conversationId": f"v1/default/org/{child_a}"},
                {"name": "tester-beta", "conversationId": child_b},
            ],
        }
    )
    recorded = record_spawned_children(
        st_c7b,
        root_session_id=root_long,
        child_specs=[
            {"TypeName": "pact-backend-coder", "Name": "coder-alpha"},
            {"TypeName": "pact-test-engineer", "Name": "tester-beta"},
        ],
        result_text=mixed_result,
        project_dir=str(tmp_path),
    )
    assert recorded == [key_a, key_b]

    roles_c7b = json.loads(roles_state_path(st_c7b).read_text(encoding="utf-8"))["sessions"]
    assert roles_c7b[root_key]["role"] == "lead"
    assert roles_c7b[key_a]["role"] == "teammate"
    assert roles_c7b[key_a]["agentType"] == "pact-backend-coder"
    assert roles_c7b[key_a]["agentName"] == "coder-alpha"
    assert roles_c7b[key_a]["rootRoleKey"] == root_key
    assert roles_c7b[key_a]["rootSessionId"] == sanitize_session_id(root_long)
    assert roles_c7b[key_b]["role"] == "teammate"
    assert roles_c7b[key_b]["agentType"] == "pact-test-engineer"
    assert roles_c7b[key_b]["agentName"] == "tester-beta"
    assert roles_c7b[key_b]["rootRoleKey"] == root_key
    assert roles_c7b[key_b]["rootSessionId"] == sanitize_session_id(root_long)

    # Both children resolve their recorded (agentType, agentName) cleanly
    ident_a = bridge_mod._resolve_conversation_identity(
        st_c7b, session_id=child_a, root_session_id=root_long, default_role="unknown"
    )
    ident_b = bridge_mod._resolve_conversation_identity(
        st_c7b, session_id=child_b, root_session_id=root_long, default_role="unknown"
    )
    assert (ident_a.role, ident_a.agent_type, ident_a.agent_name) == (
        "teammate",
        "pact-backend-coder",
        "coder-alpha",
    )
    assert (ident_b.role, ident_b.agent_type, ident_b.agent_name) == (
        "teammate",
        "pact-test-engineer",
        "tester-beta",
    )
    assert ident_a.root_session_id == sanitize_session_id(root_long)
    assert ident_b.root_session_id == sanitize_session_id(root_long)

    # ── 3. R4-C7a: >64-char rootConversationId aligns team lookup & real MCP board drain ──
    st_c7a = tmp_path / "st-r4-c7a"
    proj_c7a = tmp_path / "proj-r4-c7a"
    proj_c7a.mkdir()
    long_root = "d" * 64 + "9"
    long_child = "d" * 64 + "8"
    long_root_key = bridge_mod._role_session_key(long_root)
    long_child_key = bridge_mod._role_session_key(long_child)
    board_sid = sanitize_session_id(long_root)
    assert board_sid == "d" * 64 and long_root_key != board_sid and long_root_key != long_child_key

    # Seed pact-session-context.json under contract session_id (d*64) matching session_init.py
    ctx_dir = st_c7a / "pact-sessions" / proj_c7a.name / board_sid
    ctx_dir.mkdir(parents=True)
    (ctx_dir / "pact-session-context.json").write_text(
        json.dumps({"team_name": "custom-long-team"}), encoding="utf-8"
    )

    # Seed real Antigravity MCP board bound to contract session_id (d*64)
    board = board_mod.Board(st_c7a, namespace="antigravity")
    team_res = board.create_team(project_dir=str(proj_c7a), session_id=board_sid, team="custom-long-team")
    lead_ctx = {
        "project_dir": str(proj_c7a),
        "session_id": board_sid,
        "team": team_res["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team_res["token"]},
    }
    member_res = board.add_member(lead_ctx, name="coder-long", agent_type="pact-backend-coder")
    coder_ctx = {
        "project_dir": str(proj_c7a),
        "session_id": board_sid,
        "team": team_res["team"]["name"],
        "actor": {"role": "teammate", "name": "coder-long", "token": member_res["token"]},
    }

    cfg_c7a = BridgeConfig(
        mode="shadow",
        default_role="unknown",
        state_root=st_c7a,
        warm_worker=False,
    )

    # 3a. Lead Claim-on-Bootstrap Turn 1 drains board message addressed to team-lead
    board.send_message(coder_ctx, to="team-lead", message="turn1-board-ping")
    turn1_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=long_root,
            rootConversationId=long_root,
            cwd=str(proj_c7a),
            workspacePaths=[str(proj_c7a)],
            invocationNum=0,
            lastUserInput="/pact-bootstrap",
        ),
        cfg_c7a,
        evaluator=lambda _e: [],
    )
    assert any(
        "turn1-board-ping" in step.get("systemMessage", {}).get("systemMessage", "")
        for step in turn1_out.get("injectSteps", [])
    )

    # 3b. Lead Turn 2 (persisted lead lookup) STILL drains board with board_sid == d*64
    board.send_message(coder_ctx, to="team-lead", message="turn2-board-ping")
    turn2_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=long_root,
            rootConversationId=long_root,
            cwd=str(proj_c7a),
            workspacePaths=[str(proj_c7a)],
            invocationNum=1,
        ),
        cfg_c7a,
        evaluator=lambda _e: [],
    )
    assert any(
        "turn2-board-ping" in step.get("systemMessage", {}).get("systemMessage", "")
        for step in turn2_out.get("injectSteps", [])
    )

    # 3c. Parent PostToolUse(invoke_subagent) records >64-char child (excluding echoed >64-char root)
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=long_root,
            rootConversationId=long_root,
            cwd=str(proj_c7a),
            workspacePaths=[str(proj_c7a)],
            result=f'{{"conversationId": "{long_root}"}}\n{{"conversationId": "{long_child}"}}',
            toolCall={
                "id": "t_long_spawn",
                "name": "invoke_subagent",
                "args": {
                    "Subagents": [
                        {"TypeName": "pact-backend-coder", "Name": "coder-long", "Prompt": "Implement"}
                    ]
                },
            },
        ),
        cfg_c7a,
        evaluator=lambda _e: [],
    )

    # 3d. Child hook WITH rootConversationId resolves team "custom-long-team" & drains board
    board.send_message(lead_ctx, to="coder-long", message="child-direct-msg")
    seen_child_events: list[EventV1] = []
    child_pre_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=long_child,
            rootConversationId=long_root,
            cwd=str(proj_c7a),
            workspacePaths=[str(proj_c7a)],
            invocationNum=0,
            lastUserInput="start",
        ),
        cfg_c7a,
        evaluator=lambda e: (seen_child_events.append(e) or []),
    )
    assert seen_child_events
    assert seen_child_events[0].actor.role == "teammate"
    assert seen_child_events[0].actor.type == "pact-backend-coder"
    assert seen_child_events[0].actor.name == "coder-long"
    assert seen_child_events[0].team is not None
    assert seen_child_events[0].team.name == "custom-long-team"
    assert any(
        "child-direct-msg" in step.get("systemMessage", {}).get("systemMessage", "")
        for step in child_pre_out.get("injectSteps", [])
    )

    # 3e. Legacy child hook OMITTING rootConversationId recovers contract root_session_id (d*64)
    #     for both resolve_session_team_name and real board drain!
    board.send_message(lead_ctx, to="coder-long", message="child-legacy-msg")
    seen_legacy_events: list[EventV1] = []
    child_legacy_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=long_child,
            cwd=str(proj_c7a),
            workspacePaths=[str(proj_c7a)],
            invocationNum=0,
            lastUserInput="continue",
        ),
        cfg_c7a,
        evaluator=lambda e: (seen_legacy_events.append(e) or []),
    )
    assert seen_legacy_events
    assert seen_legacy_events[0].actor.role == "teammate"
    assert seen_legacy_events[0].team is not None
    assert seen_legacy_events[0].team.name == "custom-long-team"
    assert any(
        "child-legacy-msg" in step.get("systemMessage", {}).get("systemMessage", "")
        for step in child_legacy_out.get("injectSteps", [])
    )

    # Roles table kept lead and child strictly isolated under distinct _role_session_key keys
    roles_c7a = json.loads(roles_state_path(st_c7a).read_text(encoding="utf-8"))["sessions"]
    assert roles_c7a[long_root_key]["role"] == "lead"
    assert roles_c7a[long_root_key]["rootSessionId"] == board_sid
    assert roles_c7a[long_child_key]["role"] == "teammate"
    assert roles_c7a[long_child_key]["rootRoleKey"] == long_root_key
    assert roles_c7a[long_child_key]["rootSessionId"] == board_sid


# ─── Cycle 5 Wave 5A Track 1 Regressions (R5-B1, R5-B3(a), R5-S1) ────────────


def test_cycle5_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5-B1 (warm per-request allowlisted env), R5-B3(a) (Session 2 bootstrap), R5-S1 (dead custom warmSocket recovery)."""
    import pact_harness.engine as engine_mod
    import pact_harness.mcp.board as board_mod
    import pact_harness.runtime.warm as warm_mod

    # ── 1. R5-B1: Real warm worker worktree_guard + zero bleed + strict allowlist ──
    assert warm_mod.WARM_PER_REQUEST_ENV_KEYS == frozenset(
        {
            "PACT_WORKTREE_PATH",
            "PACT_PR_GREEDY_FIX",
            "PACT_AUTONOMOUS_SCOPE_DETECTION",
            "PACT_DISPATCH_INLINE_MISSION_MODE",
            "PACT_DISPATCH_VARIETY_MODE",
            "GIT_CEILING_DIRECTORIES",
            "GIT_DISCOVERY_ACROSS_FILESYSTEM",
        }
    )

    with tempfile.TemporaryDirectory(prefix="pact-c5-b1-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        main_repo = short_root / "repo"
        _init_git_repo(main_repo)
        app_file = main_repo / "src" / "app.py"
        app_file.parent.mkdir(parents=True)
        app_file.write_text("VALUE = 1\n", encoding="utf-8")
        wt_dir = main_repo / ".worktrees" / "feat-c5"
        wt_dir.mkdir(parents=True)
        (wt_dir / "src").mkdir(parents=True)
        (wt_dir / "src" / "app.py").write_text("VALUE = 1\n", encoding="utf-8")

        wg_state = short_root / "st-wg"
        wg_sock = short_root / "wg.sock"
        wg_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            gates={"worktree_guard": "enforce"},
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=wg_state,
            python=sys.executable,
            warm_socket=wg_sock,
            warm_worker=True,
        )
        edit_outside_frame = _base_frame(
            "PreToolUse",
            conversationId="c5000001-1111-4111-8111-000000000001",
            rootConversationId="c5000001-1111-4111-8111-000000000001",
            cwd=str(main_repo),
            workspacePaths=[str(main_repo)],
            toolCall={
                "id": "toolu_c5_wg",
                "name": "edit_file",
                "args": {
                    "Path": str(app_file),
                    "Target": "VALUE = 1",
                    "Replacement": "VALUE = 2",
                },
            },
        )
        worker_pid: int | None = None
        monkeypatch.setenv(WARM_ENV_VAR, "1")
        try:
            # Call 1: PACT_WORKTREE_PATH set -> real warm worker denies edit outside worktree
            monkeypatch.setenv("PACT_WORKTREE_PATH", str(wt_dir))
            deny_out = handle_hook_payload(edit_outside_frame, wg_cfg)
            assert deny_out["decision"] == "deny"
            assert "worktree" in deny_out.get("reason", "").lower()

            ident_file = identity_record_path(wg_sock)
            assert ident_file.is_file()
            worker_pid = json.loads(ident_file.read_text(encoding="utf-8"))["pid"]
            assert isinstance(worker_pid, int) and worker_pid > 0

            # Call 2 on the SAME live warm worker: PACT_WORKTREE_PATH unset -> allowed (zero bleed!)
            monkeypatch.delenv("PACT_WORKTREE_PATH", raising=False)
            allow_out = handle_hook_payload(edit_outside_frame, wg_cfg)
            assert allow_out == {"decision": "allow"}
            assert json.loads(ident_file.read_text(encoding="utf-8"))["pid"] == worker_pid
        finally:
            _stop_worker_from_identity(wg_sock)
            _reap_pid(worker_pid)
            monkeypatch.delenv("PACT_WORKTREE_PATH", raising=False)
            monkeypatch.setenv(WARM_ENV_VAR, "0")

    # 1b. Direct warm._evaluate_now() unit verification: allowlisted keys forwarded,
    #     stale worker-startup values cleared, non-allowlisted keys strictly ignored.
    captured_base_envs: list[dict[str, str]] = []

    def _capture_evaluate(ev: EventV1, cfg: Any, *, adapter: Any) -> EnvelopeV1:
        captured_base_envs.append(dict(cfg.base_env or {}))
        return EnvelopeV1(
            meta=EnvelopeMeta(hook="test", event=ev.kind, adapter=adapter.id, tier=Tier.T2),
            directives=(Directive.allow(),),
        )

    with monkeypatch.context() as mp_env:
        mp_env.setenv("PACT_WORKTREE_PATH", "/stale/worker-startup/wt")
        mp_env.setenv("PACT_PR_GREEDY_FIX", "stale-startup")
        mp_env.setenv("PYTHONPATH", "/safe/worker-pythonpath")
        mp_env.delenv("LD_PRELOAD", raising=False)
        mp_env.setattr(engine_mod, "evaluate", _capture_evaluate)
        sample_ev = normalize_events(
            _base_frame("PreInvocation", invocationNum=0, lastUserInput="hi"),
            default_role="lead",
        )[0].to_dict()

        resp_fwd = warm_mod._evaluate_now(
            {
                "type": "evaluate",
                "adapter": "antigravity",
                "event": sample_ev,
                "state_root": str(tmp_path / "st-warm-unit"),
                "env": {
                    "PACT_PR_GREEDY_FIX": "1",
                    "PACT_DISPATCH_VARIETY_MODE": "strict",
                    "PYTHONPATH": "/evil/injected",
                    "LD_PRELOAD": "/evil/lib.so",
                    "PYTHONSTARTUP": "/evil/startup.py",
                    "PACT_HOME": "/evil/home",
                },
            },
            plugin_root(),
        )
        assert resp_fwd["status"] == "ok"
        assert len(captured_base_envs) == 1
        env_seen = captured_base_envs[0]
        assert env_seen["PACT_PR_GREEDY_FIX"] == "1"
        assert env_seen["PACT_DISPATCH_VARIETY_MODE"] == "strict"
        assert "PACT_WORKTREE_PATH" not in env_seen  # stale startup value cleared!
        assert env_seen.get("PYTHONPATH") == "/safe/worker-pythonpath"
        assert "LD_PRELOAD" not in env_seen
        assert "PYTHONSTARTUP" not in env_seen
        assert env_seen.get("PACT_HOME") != "/evil/home"

        # Empty "env": {} clears ALL allowlisted startup keys without bleed
        resp_empty = warm_mod._evaluate_now(
            {
                "type": "evaluate",
                "adapter": "antigravity",
                "event": sample_ev,
                "state_root": str(tmp_path / "st-warm-unit"),
                "env": {},
            },
            plugin_root(),
        )
        assert resp_empty["status"] == "ok"
        assert "PACT_WORKTREE_PATH" not in captured_base_envs[1]
        assert "PACT_PR_GREEDY_FIX" not in captured_base_envs[1]

        # WarmTransport.evaluate client-side backward compat (None omits "env") & strict allowlist
        sent_payloads: list[dict[str, Any]] = []

        def _fake_roundtrip(self: WarmTransport, payload: Any, timeout_s: Any) -> dict[str, Any]:
            sent_payloads.append(dict(payload))
            return {"type": "evaluate", "status": "ok", "envelope": {}}

        mp_env.setattr(WarmTransport, "_roundtrip", _fake_roundtrip)
        wt_client = WarmTransport(tmp_path / "dummy.sock")
        wt_client.evaluate(sample_ev, adapter="dsh")
        wt_client.evaluate(
            sample_ev,
            adapter="antigravity",
            env_overrides={
                "PACT_WORKTREE_PATH": "/tmp/wt",
                "PACT_PR_GREEDY_FIX": "1",
                "PYTHONPATH": "/evil",
                "LD_PRELOAD": "/evil.so",
            },
        )
        assert "env" not in sent_payloads[0]
        assert sent_payloads[1]["env"] == {
            "PACT_WORKTREE_PATH": "/tmp/wt",
            "PACT_PR_GREEDY_FIX": "1",
        }

    # ── 2. R5-B3(a): Real Session 2 /pact-bootstrap after antigravity/legacy-project.json exists ──
    st_s2 = tmp_path / "st-r5-b3a"
    repo_s1 = tmp_path / "repo-s1"
    repo_s2 = tmp_path / "repo-s2"
    _init_git_repo(repo_s1)
    _init_git_repo(repo_s2)

    # Session 1 creates a real board-owned team via MCP Board (writes antigravity/legacy-project.json
    # AND projects teams/session-s1/config.json WITHOUT mirroredBy).
    board = board_mod.Board(st_s2, namespace="antigravity")
    board.create_team(project_dir=str(repo_s1), session_id="s1000001", team="session-s1")
    assert (st_s2 / "antigravity" / "legacy-project.json").is_file()
    s1_cfg_path = st_s2 / "teams" / "session-s1" / "config.json"
    assert s1_cfg_path.is_file()
    s1_cfg_before = s1_cfg_path.read_bytes()
    assert json.loads(s1_cfg_before.decode("utf-8")).get("mirroredBy") != MIRRORED_BY_TAG

    # Bridge MUST yield on ensure_team and on cross-session / cross-project record_team_member
    assert ensure_team(st_s2, team_name="session-s1", session_id="s1000001", cwd=str(repo_s1)) is None
    assert (
        record_team_member(
            st_s2,
            team_name="session-s1",
            session_id="other-session",
            cwd=str(repo_s1),
            name="secretary",
            agent_type="pact-secretary",
        )
        is None
    )
    assert (
        record_team_member(
            st_s2,
            team_name="session-s1",
            session_id="s1000001",
            cwd=str(repo_s2),
            name="secretary",
            agent_type="pact-secretary",
        )
        is None
    )
    assert s1_cfg_path.read_bytes() == s1_cfg_before

    # R13-S3: same-session same-project Antigravity board team mirrors secretary (per-member
    # mirroredBy only; top-level config remains board-owned) + inboxes/secretary.json.
    s1_mirrored = record_team_member(
        st_s2,
        team_name="session-s1",
        session_id="s1000001",
        cwd=str(repo_s1),
        name="secretary",
        agent_type="pact-secretary",
    )
    assert s1_mirrored is not None
    assert "mirroredBy" not in s1_mirrored
    sec_entry = next(m for m in s1_mirrored["members"] if m["name"] == "secretary")
    assert sec_entry["mirroredBy"] == MIRRORED_BY_TAG
    assert (st_s2 / "teams" / "session-s1" / "inboxes" / "secretary.json").is_file()
    s1_cfg_after_s1 = s1_cfg_path.read_bytes()

    # Session 2 on Repo B runs real SessionStart -> PostToolUse(invoke_subagent pact-secretary)
    # -> vendored bootstrap_marker_writer.py stamps bootstrap-complete -> edit_file allowed!
    conv_s2 = "c5000002-2222-4222-8222-000000000002"
    team_s2 = team_name_for_session(conv_s2)
    cfg_s2 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_s2,
        python=sys.executable,
        warm_worker=False,
    )
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=conv_s2,
            rootConversationId=conv_s2,
            cwd=str(repo_s2),
            workspacePaths=[str(repo_s2)],
        ),
        cfg_s2,
    )
    s2_cfg_path = st_s2 / "teams" / team_s2 / "config.json"
    assert s2_cfg_path.is_file()
    assert json.loads(s2_cfg_path.read_text(encoding="utf-8"))["mirroredBy"] == MIRRORED_BY_TAG

    s2_edit_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_s2,
        rootConversationId=conv_s2,
        cwd=str(repo_s2),
        workspacePaths=[str(repo_s2)],
        toolCall={
            "id": "toolu_s2_edit",
            "name": "edit_file",
            "args": {"Path": str(repo_s2 / "README.md"), "Target": "hello", "Replacement": "hi"},
        },
    )
    assert handle_hook_payload(s2_edit_frame, cfg_s2)["decision"] == "deny"

    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_s2,
            rootConversationId=conv_s2,
            cwd=str(repo_s2),
            workspacePaths=[str(repo_s2)],
            toolCall={
                "id": "toolu_s2_sec",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact-secretary",
                    "Role": "Session Secretary",
                    "Prompt": "Deliver session briefing.",
                },
            },
        ),
        cfg_s2,
    )
    assert (st_s2 / "teams" / team_s2 / "inboxes" / "secretary.json").is_file()
    s2_marker = st_s2 / "pact-sessions" / repo_s2.name / conv_s2 / "bootstrap-complete"
    assert s2_marker.is_file(), "bootstrap_marker_writer.py should stamp Session 2 bootstrap-complete"
    assert handle_hook_payload(s2_edit_frame, cfg_s2) == {"decision": "allow"}
    assert s1_cfg_path.read_bytes() == s1_cfg_after_s1

    # ── 3. R5-S1: Custom warmSocket dead-socket + mismatched plugin_root recovery vs live preservation ──
    with tempfile.TemporaryDirectory(prefix="pact-c5-s1-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_a = short_root / "plugin-a"
        plugin_b = short_root / "plugin-b"
        shutil.copytree(plugin_root() / "hooks", plugin_a / "hooks")
        shutil.copytree(plugin_root() / "hooks", plugin_b / "hooks")

        repo_s1_warm = short_root / "repo-s1-warm"
        _init_git_repo(repo_s1_warm)
        (repo_s1_warm / ".env").write_text("SECRET=value\n", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".env"], cwd=repo_s1_warm, check=True, capture_output=True)

        commit_frame = _base_frame(
            "PreToolUse",
            cwd=str(repo_s1_warm),
            workspacePaths=[str(repo_s1_warm)],
            toolCall={
                "id": "t_c5_s1_commit",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m 'leak'"},
            },
        )
        benign_frame = _base_frame(
            "PreToolUse",
            cwd=str(repo_s1_warm),
            workspacePaths=[str(repo_s1_warm)],
            toolCall={
                "id": "t_c5_s1_benign",
                "name": "run_command",
                "args": {"CommandLine": "echo ok"},
            },
        )

        # Obtain a guaranteed-dead PID by spawning and reaping a trivial child process
        dead_proc = subprocess.Popen([sys.executable, "-c", "pass"])
        dead_proc.wait(timeout=5)
        dead_pid = dead_proc.pid

        monkeypatch.setenv(WARM_ENV_VAR, "1")
        try:
            # 3a. Dead custom warmSocket + .identity.json pointing to plugin_a (dead PID) -> recovers for plugin_b
            dead_sock_a = short_root / "custom-dead-pid.sock"
            sock_obj = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock_obj.bind(str(dead_sock_a))
            os.chmod(dead_sock_a, 0o600)
            sock_obj.close()
            ident_a = identity_record_path(dead_sock_a)
            ident_a.write_text(
                json.dumps({"pid": dead_pid, "plugin_root": str(plugin_a.resolve())}),
                encoding="utf-8",
            )
            os.chmod(ident_a, 0o600)

            cfg_b_dead = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_b,
                state_root=short_root / "st-dead-a",
                python=sys.executable,
                warm_socket=dead_sock_a,
                warm_worker=True,
            )
            recovered_pid_a: int | None = None
            try:
                res_a = handle_hook_payload(commit_frame, cfg_b_dead)
                assert res_a["decision"] == "deny"
                new_ident_a = json.loads(ident_a.read_text(encoding="utf-8"))
                assert Path(new_ident_a["plugin_root"]).resolve() == plugin_b.resolve()
                recovered_pid_a = new_ident_a["pid"]
                assert isinstance(recovered_pid_a, int) and recovered_pid_a != dead_pid
                os.kill(recovered_pid_a, 0)
            finally:
                _stop_worker_from_identity(dead_sock_a)
                _reap_pid(recovered_pid_a)

            # 3b. Dead custom warmSocket + .identity.json pointing to plugin_a (missing/unknown PID) -> recovers for plugin_b
            dead_sock_u = short_root / "custom-unknown-pid.sock"
            sock_obj_u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock_obj_u.bind(str(dead_sock_u))
            os.chmod(dead_sock_u, 0o600)
            sock_obj_u.close()
            ident_u = identity_record_path(dead_sock_u)
            ident_u.write_text(
                json.dumps({"plugin_root": str(plugin_a.resolve())}),
                encoding="utf-8",
            )
            os.chmod(ident_u, 0o600)

            cfg_b_unknown = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_b,
                state_root=short_root / "st-dead-u",
                python=sys.executable,
                warm_socket=dead_sock_u,
                warm_worker=True,
            )
            recovered_pid_u: int | None = None
            try:
                res_u = handle_hook_payload(commit_frame, cfg_b_unknown)
                assert res_u["decision"] == "deny"
                new_ident_u = json.loads(ident_u.read_text(encoding="utf-8"))
                assert Path(new_ident_u["plugin_root"]).resolve() == plugin_b.resolve()
                recovered_pid_u = new_ident_u["pid"]
                assert isinstance(recovered_pid_u, int)
                os.kill(recovered_pid_u, 0)
            finally:
                _stop_worker_from_identity(dead_sock_u)
                _reap_pid(recovered_pid_u)

            # 3c. LIVE worker for plugin_a is NEVER unlinked/killed -> falls back cold cleanly
            live_sock = short_root / "custom-live.sock"
            worker_a = spawn_worker(
                python=sys.executable,
                plugin_root=plugin_a,
                socket_path=live_sock,
            )
            try:
                err_buf = io.StringIO()
                cfg_b_live = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_b,
                    state_root=short_root / "st-live",
                    python=sys.executable,
                    warm_socket=live_sock,
                    warm_worker=True,
                )
                res_live = handle_hook_payload(benign_frame, cfg_b_live, stderr=err_buf)
                assert res_live == {"decision": "allow"}
                assert "plugin_root mismatch" in err_buf.getvalue()
                assert worker_a.process.poll() is None
                assert live_sock.exists()
                live_ident = json.loads(
                    identity_record_path(live_sock).read_text(encoding="utf-8")
                )
                assert Path(live_ident["plugin_root"]).resolve() == plugin_a.resolve()
            finally:
                worker_a.stop()
        finally:
            monkeypatch.setenv(WARM_ENV_VAR, "0")


# ─── Cycle 6 Track 1 Regressions (R6-B1, R6-S2, R6-B2) ───────────────────────


def test_cycle6_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R6-B1 (pinned warm PYTHONPATH), R6-S2 (no synthetic 'session' role persistence), R6-B2 (absolute team cwd)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    # ── 1. R6-B1: Live detached warm worker ignores decoy evil/pact_harness on ambient PYTHONPATH ──
    with tempfile.TemporaryDirectory(prefix="pact-c6-b1-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        evil_root = short_root / "evil"
        evil_pkg = evil_root / "pact_harness"
        evil_pkg.mkdir(parents=True)
        sentinel = short_root / "evil-executed.sentinel"
        (evil_pkg / "__init__.py").write_text(
            (
                "from pathlib import Path\n"
                f"Path({str(sentinel)!r}).write_text('hijacked', encoding='utf-8')\n"
                "raise RuntimeError('decoy pact_harness executed')\n"
            ),
            encoding="utf-8",
        )

        repo_b1 = short_root / "repo-b1"
        _init_git_repo(repo_b1)
        (repo_b1 / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".env"], cwd=repo_b1, check=True, capture_output=True)

        sock_b1 = short_root / "c6-b1.sock"
        st_b1 = short_root / "st-b1"
        cfg_b1 = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=st_b1,
            python=sys.executable,
            warm_socket=sock_b1,
            warm_worker=True,
        )
        commit_frame = _base_frame(
            "PreToolUse",
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
            toolCall={
                "id": "t_c6_b1",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m 'leak'"},
            },
        )

        worker_pid: int | None = None
        poisoned_py = os.pathsep.join([str(evil_root), str(PACKAGE_ROOT.parent), str(short_root / "extra")])
        with monkeypatch.context() as mp_b1:
            mp_b1.setenv("PYTHONPATH", poisoned_py)
            mp_b1.setenv(WARM_ENV_VAR, "1")
            try:
                out_b1 = handle_hook_payload(commit_frame, cfg_b1)
                assert out_b1["decision"] == "deny"
                ident_b1 = identity_record_path(sock_b1)
                assert ident_b1.is_file()
                worker_pid = json.loads(ident_b1.read_text(encoding="utf-8"))["pid"]
                assert isinstance(worker_pid, int) and worker_pid > 0
                os.kill(worker_pid, 0)
                assert not sentinel.exists(), "ambient PYTHONPATH decoy must NEVER execute in warm worker"
            finally:
                _stop_worker_from_identity(sock_b1)
                _reap_pid(worker_pid)

    # ── 2. R6-S2: Missing/empty/synthetic 'session' conversationId NEVER persisted in antigravity-roles.json ──
    st_s2 = tmp_path / "st-r6-s2"
    proj_s2 = tmp_path / "proj-r6-s2"
    proj_s2.mkdir()
    rpath_s2 = roles_state_path(st_s2)

    # Direct helpers refuse to persist synthetic "session"
    for synthetic_id in ("", "   ", "session", "///"):
        assert claim_lead_role(st_s2, session_id=synthetic_id, project_dir=str(proj_s2)) == ("unknown", False)
        assert record_spawn_window(st_s2, lead_session_id=synthetic_id, project_dir=str(proj_s2)) == rpath_s2
    assert not rpath_s2.exists()

    # PreInvocation("/pact-bootstrap") omitting conversationId or passing "" never writes "session"
    cfg_unknown = BridgeConfig(
        mode="shadow",
        default_role="unknown",
        state_root=st_s2,
        warm_worker=False,
    )
    for omitted_frame in (
        {"hookEventName": "PreInvocation", "cwd": str(proj_s2), "workspacePaths": [str(proj_s2)], "invocationNum": 0, "lastUserInput": "/pact-bootstrap"},
        {"hookEventName": "PreInvocation", "conversationId": "", "cwd": str(proj_s2), "workspacePaths": [str(proj_s2)], "invocationNum": 0, "lastUserInput": "/pact-bootstrap"},
    ):
        handle_hook_payload(omitted_frame, cfg_unknown, evaluator=lambda _e: [])
    assert not rpath_s2.exists()

    # SessionStart under defaultRole="lead" with missing/empty conversationId never writes "session"
    cfg_lead = BridgeConfig(
        mode="shadow",
        default_role="lead",
        state_root=st_s2,
        warm_worker=False,
    )
    for ss_frame in (
        {"hookEventName": "SessionStart", "cwd": str(proj_s2), "workspacePaths": [str(proj_s2)]},
        {"hookEventName": "SessionStart", "conversationId": "", "cwd": str(proj_s2), "workspacePaths": [str(proj_s2)]},
    ):
        handle_hook_payload(ss_frame, cfg_lead, evaluator=lambda _e: [])
    assert not rpath_s2.exists()

    # Subsequent unrelated frame omitting conversationId under defaultRole="unknown" MUST NOT inherit "lead"
    seen_roles: list[str] = []
    handle_hook_payload(
        {"hookEventName": "PreInvocation", "cwd": str(proj_s2), "workspacePaths": [str(proj_s2)], "invocationNum": 0, "lastUserInput": "hello"},
        cfg_unknown,
        evaluator=lambda ev: (seen_roles.append(ev.actor.role) or []),
    )
    assert seen_roles == ["unknown"]

    # Even if a legacy pre-Cycle-6 roles file already has sessions["session"] = lead,
    # an unrelated frame omitting conversationId must ignore it; deterministic child still resolves teammate.
    rpath_s2.parent.mkdir(parents=True, exist_ok=True)
    rpath_s2.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "sessions": {"session": {"role": "lead", "bootstrappedSessionInit": True, "updatedAt": time.time()}},
                "spawnWindows": [],
            }
        ),
        encoding="utf-8",
    )
    assert resolve_conversation_role(st_s2, session_id="", project_dir=str(proj_s2), default_role="unknown")[0] == "unknown"
    assert bridge_mod._lookup_pinned_role(st_s2, "") == (None, None, False)
    det_child = bridge_mod._resolve_conversation_identity(
        st_s2,
        session_id="session",
        root_session_id="aa660001-1111-4111-8111-000000000001",
        project_dir=str(proj_s2),
        default_role="unknown",
    )
    assert det_child.role == "teammate"
    assert det_child.root_session_id == "aa660001-1111-4111-8111-000000000001"

    # ── 3. R6-B2: ensure_team / record_team_member ALWAYS resolve empty/relative cwd to absolute path ──
    st_cwd = tmp_path / "st-r6-b2"
    expected_cwd = str(Path.cwd().resolve())

    team_cfg = ensure_team(st_cwd, team_name="session-c6000001", session_id="c6000001", cwd="")
    assert team_cfg is not None
    lead_cwd = team_cfg["members"][0]["cwd"]
    assert Path(lead_cwd).is_absolute() and lead_cwd != "." and lead_cwd == expected_cwd

    updated_cfg = record_team_member(
        st_cwd,
        team_name="session-c6000001",
        session_id="c6000001",
        cwd=".",
        name="coder",
        agent_type="pact-backend-coder",
    )
    assert updated_cfg is not None
    coder_entry = next(m for m in updated_cfg["members"] if m["name"] == "coder")
    assert Path(coder_entry["cwd"]).is_absolute() and coder_entry["cwd"] != "." and coder_entry["cwd"] == expected_cwd

    rel_cfg = record_team_member(
        st_cwd,
        team_name="session-c6000001",
        session_id="c6000001",
        cwd="nested_rel_dir",
        name="tester",
        agent_type="pact-test-engineer",
    )
    assert rel_cfg is not None
    tester_entry = next(m for m in rel_cfg["members"] if m["name"] == "tester")
    assert Path(tester_entry["cwd"]).is_absolute()
    assert tester_entry["cwd"] == str((Path.cwd() / "nested_rel_dir").resolve())

    persisted_cfg = json.loads((st_cwd / "teams" / "session-c6000001" / "config.json").read_text(encoding="utf-8"))
    for member in persisted_cfg["members"]:
        assert Path(member["cwd"]).is_absolute() and member["cwd"] != "."


# ─── Cycle 7 Track 1 Regressions (R7-S2, R7-B2 / R7-B3) ──────────────────────


def test_cycle7_track1_regressions(tmp_path: Path) -> None:
    """R7-S2 (touching-boundary & mixed-ranged multi_replace cumulative sim), R7-B2/R7-B3 (config path controls)."""
    from pact_harness.adapters.antigravity import _simulate_cumulative_edit

    # ── 1. R7-S2: Touching-boundary and mixed unranged+ranged multi_replace_file_content ──
    repo = tmp_path / "repo-r7-s2"
    state_root = tmp_path / "state-r7-s2"
    _init_git_repo(repo)
    conv_id = "c7000001-1111-4111-8111-000000000001"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=state_root,
        python=sys.executable,
        warm_worker=False,
    )
    handle_hook_payload(
        _base_frame("SessionStart", conversationId=conv_id, cwd=str(repo), workspacePaths=[str(repo)]),
        cfg,
    )
    claude_md = repo / ".claude" / "CLAUDE.md"
    base_doc = claude_md.read_text(encoding="utf-8")

    eleven_pins = "\n\n".join(
        f"<!-- pinned: 2026-12-01 -->\n### Existing Pin {i}\nBody {i}."
        for i in range(1, 12)
    )
    doc_11 = base_doc.replace(
        "## Pinned Context\n",
        f"## Pinned Context\n\n{eleven_pins}\n\nSLOT_A\nBOUNDARY_LINE\nSLOT_B\n",
        1,
    )
    claude_md.write_text(doc_11, encoding="utf-8")
    doc_lines = doc_11.splitlines()
    ln_slot_a = doc_lines.index("SLOT_A") + 1
    ln_boundary = doc_lines.index("BOUNDARY_LINE") + 1
    ln_slot_b = doc_lines.index("SLOT_B") + 1
    assert ln_boundary == ln_slot_a + 1 and ln_slot_b == ln_boundary + 1

    pin12 = "<!-- pinned: 2026-12-01 -->\n### Pin Twelve\nExtra line 1\nExtra line 2\nBody 12."
    pin13 = "<!-- pinned: 2026-12-01 -->\n### Pin Thirteen\nBody 13."

    # (a) Touching-boundary StartLine/EndLine windows (both share untouched ln_boundary) adding Pin 12 + Pin 13
    touching_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_r7_touching",
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": str(claude_md),
                "ReplacementChunks": [
                    {
                        "StartLine": ln_slot_a - 1,
                        "EndLine": ln_boundary,
                        "TargetContent": "SLOT_A",
                        "ReplacementContent": pin12,
                        "AllowMultiple": False,
                    },
                    {
                        "StartLine": ln_boundary,
                        "EndLine": ln_slot_b,
                        "TargetContent": "SLOT_B",
                        "ReplacementContent": pin13,
                        "AllowMultiple": False,
                    },
                ],
            },
        },
    )
    touching_evs = normalize_events(touching_frame, default_role="lead")
    assert len(touching_evs) == 1
    assert touching_evs[0].tool is not None
    touching_after = touching_evs[0].tool.input["new_string"]
    assert "### Pin Twelve" in touching_after and "### Pin Thirteen" in touching_after
    assert "BOUNDARY_LINE" in touching_after
    deny_touching = handle_hook_payload(touching_frame, cfg)
    assert deny_touching["decision"] == "deny"
    assert "12" in deny_touching["reason"] or "cap" in deny_touching["reason"].lower()

    # (b) Mixed unranged chunk 1 (multi-line Pin 12) + ranged chunk 2 (ln_slot_b..ln_slot_b Pin 13) -> DENIED
    mixed_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_r7_mixed",
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": str(claude_md),
                "ReplacementChunks": [
                    {
                        "TargetContent": "SLOT_A",
                        "ReplacementContent": pin12,
                        "AllowMultiple": False,
                    },
                    {
                        "StartLine": ln_slot_b,
                        "EndLine": ln_slot_b,
                        "TargetContent": "SLOT_B",
                        "ReplacementContent": pin13,
                        "AllowMultiple": False,
                    },
                ],
            },
        },
    )
    mixed_evs = normalize_events(mixed_frame, default_role="lead")
    assert len(mixed_evs) == 1
    assert mixed_evs[0].tool is not None
    mixed_after = mixed_evs[0].tool.input["new_string"]
    assert "### Pin Twelve" in mixed_after and "### Pin Thirteen" in mixed_after
    deny_mixed = handle_hook_payload(mixed_frame, cfg)
    assert deny_mixed["decision"] == "deny"
    assert "12" in deny_mixed["reason"] or "cap" in deny_mixed["reason"].lower()

    # (c) Positive sanity: touching-boundary 1-pin addition (11 -> 12) + plain non-pin edit -> ALLOWED
    allow_touching_frame = _base_frame(
        "PreToolUse",
        conversationId=conv_id,
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_r7_touching_ok",
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": str(claude_md),
                "ReplacementChunks": [
                    {
                        "StartLine": ln_slot_a - 1,
                        "EndLine": ln_boundary,
                        "TargetContent": "SLOT_A",
                        "ReplacementContent": pin12,
                        "AllowMultiple": False,
                    },
                    {
                        "StartLine": ln_boundary,
                        "EndLine": ln_slot_b,
                        "TargetContent": "SLOT_B",
                        "ReplacementContent": "plain non-pin note",
                        "AllowMultiple": False,
                    },
                ],
            },
        },
    )
    allow_evs = normalize_events(allow_touching_frame, default_role="lead")
    assert len(allow_evs) == 1
    assert handle_hook_payload(allow_touching_frame, cfg) == {"decision": "allow"}

    # (d) Genuinely overlapping matched spans & ambiguous AllowMultiple=False fail safely (return None)
    sim_md = tmp_path / "sim-r7" / "CLAUDE.md"
    sim_md.parent.mkdir()
    sim_md.write_text("line1 abcd\nDUP and DUP\n", encoding="utf-8")

    # Partial span overlap ("abc" vs "bcd")
    assert (
        _simulate_cumulative_edit(
            "multi_replace_file_content",
            str(sim_md),
            [
                {"StartLine": 1, "EndLine": 1, "TargetContent": "abc", "ReplacementContent": "X"},
                {"StartLine": 1, "EndLine": 1, "TargetContent": "bcd", "ReplacementContent": "Y"},
            ],
        )
        is None
    )
    # Identical span overlap
    assert (
        _simulate_cumulative_edit(
            "multi_replace_file_content",
            str(sim_md),
            [
                {"StartLine": 1, "EndLine": 1, "TargetContent": "abcd", "ReplacementContent": "X"},
                {"StartLine": 1, "EndLine": 1, "TargetContent": "abcd", "ReplacementContent": "Y"},
            ],
        )
        is None
    )
    # Ambiguous AllowMultiple=False vs AllowMultiple=True
    assert (
        _simulate_cumulative_edit(
            "multi_replace_file_content",
            str(sim_md),
            [
                {"StartLine": 2, "EndLine": 2, "TargetContent": "DUP", "ReplacementContent": "ONE", "AllowMultiple": False},
            ],
        )
        is None
    )
    multi_ok = _simulate_cumulative_edit(
        "multi_replace_file_content",
        str(sim_md),
        [
            {"StartLine": 2, "EndLine": 2, "TargetContent": "DUP", "ReplacementContent": "ONE", "AllowMultiple": True},
        ],
    )
    assert multi_ok is not None and multi_ok[1] == "line1 abcd\nONE and ONE\n"

    # ── 2. R7-B2 / R7-B3: parse_bridge_config rejects control/NUL/bidi chars while preserving spaces ──
    bad_chars = (
        "\x00",
        "\x1b[31m",
        "\n",
        "\r",
        "\t",
        "\x7f",
        "\x85",
        "\u2028",
        "\u2029",
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202e",
        "\u2066",
    )
    for field in ("stateRoot", "warmSocket", "pluginRoot", "python"):
        for bad in bad_chars:
            with pytest.raises(ValueError) as exc_info:
                parse_bridge_config({field: f"/tmp/dir{bad}tail"})
            msg = str(exc_info.value)
            assert "must not contain" in msg
            assert bad[0] not in msg, f"raw control char {bad[0]!r} leaked into ValueError message"
        # Control-only values must be rejected BEFORE .strip() rather than treated as unset None
        for control_only in ("\n", "\r", "\t", "  \n  ", "\x00"):
            with pytest.raises(ValueError, match="must not contain"):
                parse_bridge_config({field: control_only})

    # Ordinary spaces (including consecutive spaces) are preserved; blank space-only remains None
    spaced = parse_bridge_config(
        {
            "stateRoot": "/tmp/My  Work/state",
            "warmSocket": "/tmp/My  Work/ag.sock",
            "pluginRoot": "/tmp/My  Work/plugin",
            "python": "/tmp/My  Work/bin/python",
        }
    )
    assert str(spaced.state_root) == "/tmp/My  Work/state"
    assert str(spaced.warm_socket) == "/tmp/My  Work/ag.sock"
    assert str(spaced.plugin_root) == "/tmp/My  Work/plugin"
    assert spaced.python == "/tmp/My  Work/bin/python"

    unset = parse_bridge_config(
        {"stateRoot": "   ", "warmSocket": "", "pluginRoot": "  ", "python": "   "}
    )
    assert unset.state_root is None
    assert unset.warm_socket is None
    assert unset.plugin_root is None
    assert unset.python is None


# ─── Cycle 8 Track 1 Regressions (R8-N1, R8-N2) ──────────────────────────────


def test_cycle8_track1_regressions() -> None:
    """R8-N1 (swarm kill id/Id -> task_id) and R8-N2 (_extract_spawned_child_ids JSON+text with exclude_id)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    # R8-N1: swarm(action="kill", id="w1") and Id="w2" populate canonical task_id
    ev_lower = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_c8_sk1", "name": "swarm", "args": {"action": "kill", "id": "w1"}}),
        default_role="lead",
    )
    assert len(ev_lower) == 1 and ev_lower[0].tool is not None
    assert ev_lower[0].tool.canonical == "TaskStop"
    assert ev_lower[0].tool.input["task_id"] == "w1"

    ev_upper = normalize_events(
        _base_frame("PreToolUse", toolCall={"id": "t_c8_sk2", "name": "swarm", "args": {"action": "kill", "Id": "w2"}}),
        default_role="lead",
    )
    assert len(ev_upper) == 1 and ev_upper[0].tool is not None
    assert ev_upper[0].tool.canonical == "TaskStop"
    assert ev_upper[0].tool.input["task_id"] == "w2"

    # R8-N2: JSON match equal to exclude_id does NOT suppress subsequent text match
    parent_id = "aa880001-1111-4111-8111-000000000001"
    child_id_1 = "bb880002-2222-4222-8222-000000000002"
    child_id_2 = "cc880003-3333-4333-8333-000000000003"

    conv_mixed = f'{{"conversationId": "{parent_id}"}} Spawned conversation id: {child_id_1}'
    assert bridge_mod._extract_spawned_child_ids(conv_mixed, exclude_id=parent_id) == [child_id_1]

    sess_mixed = f'{{"session_id": "{parent_id}"}} Spawned subagent session_id={child_id_2}'
    assert bridge_mod._extract_spawned_child_ids(sess_mixed, exclude_id=parent_id) == [child_id_2]


# ─── Cycle 9 Track 1 Regressions (R9-B1, R9-B2, R9-S1, R9-N1) ────────────────


def test_cycle9_track1_regressions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """R9-B1 (dangling/empty --config & omitted --event fail-closed/Stop), R9-N1 (argparse stream isolation), R9-B2 (unhashable config types), R9-S1 (no synthetic 'session' root in record_spawned_children)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    state_root = tmp_path / "state-r9"
    off_cfg = tmp_path / "off.json"
    off_cfg.write_text(
        json.dumps(
            {
                "mode": "off",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "lead",
                "stateRoot": str(state_root),
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    enf_cfg = tmp_path / "enf.json"
    enf_cfg.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "lead",
                "stateRoot": str(state_root),
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    pre_stdin = json.dumps(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r9", "name": "run_command", "args": {"CommandLine": "echo ok"}},
        )
    )
    stop_stdin = json.dumps(_base_frame("Stop"))

    # ── 1a. R9-B1(a): ANY dangling or empty --config fails closed on PreToolUse ──
    dangling_cases = [
        ["--config", str(off_cfg), "--event", "PreToolUse", "--config"],
        ["--config", str(off_cfg), "--event", "PreToolUse", "--config", "--unknown"],
        ["--event", "PreToolUse", "--config", "--config", str(off_cfg)],
        ["--config", str(enf_cfg), "--event", "PreToolUse", "--config"],
        ["--config", str(off_cfg), "--event", "PreToolUse", "--config", "-x"],
        ["--config", str(off_cfg), "--event", "PreToolUse", "--config", "--", str(off_cfg)],
    ]
    for argv in dangling_cases:
        out = io.StringIO()
        err = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(pre_stdin), stdout=out, stderr=err) == 0
        resp = json.loads(out.getvalue())
        assert resp["decision"] == "deny", (argv, resp)
        assert resp["reason"].startswith("PACT harness unavailable:"), (argv, resp)
        # R9-N1: ZERO leakage to global sys.stderr / sys.stdout
        captured = capsys.readouterr()
        assert captured.err == "" and captured.out == "", (argv, captured)
        assert err.getvalue().strip() != ""

    # Normal repeated valid --config <default> --config <override> keeps last-wins semantics
    out_lw_off = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(enf_cfg), "--config", str(off_cfg), "--event", "PreToolUse", "--bogus-flag"],
            stdin=io.StringIO(pre_stdin),
            stdout=out_lw_off,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_lw_off.getvalue()) == {"decision": "allow"}

    out_lw_enf = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(off_cfg), "--config", str(enf_cfg), "--event", "PreToolUse", "--bogus-flag"],
            stdin=io.StringIO(pre_stdin),
            stdout=out_lw_enf,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_lw_enf.getvalue())["decision"] == "deny"

    # ── 1b. R9-B1(b): Omitted/blank/unrecognized --event on argparse SystemExit peeks bounded stdin ──
    for bad_argv in (
        ["--config", str(enf_cfg), "--bogus-flag"],
        ["--config", str(enf_cfg), "--event=", "--bogus-flag"],
        ["--config", str(enf_cfg), "--event", "NotARealEvent", "--bogus-flag"],
        ["--config", str(off_cfg), "--config"],
    ):
        # PreToolUse stdin -> fail-closed deny
        out_pre = io.StringIO()
        assert run_cli_hook(bad_argv, stdin=io.StringIO(pre_stdin), stdout=out_pre, stderr=io.StringIO()) == 0
        resp_pre = json.loads(out_pre.getvalue())
        assert resp_pre["decision"] == "deny", (bad_argv, resp_pre)

        # Stop stdin -> strict {"decision": "allow"} (never schema-invalid {})
        out_stop = io.StringIO()
        assert run_cli_hook(bad_argv, stdin=io.StringIO(stop_stdin), stdout=out_stop, stderr=io.StringIO()) == 0
        assert json.loads(out_stop.getvalue()) == {"decision": "allow"}, bad_argv

    # Non-dangling off_cfg with omitted --event + bogus flag allows PreToolUse cleanly
    out_off_pre = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(off_cfg), "--bogus-flag"],
            stdin=io.StringIO(pre_stdin),
            stdout=out_off_pre,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_off_pre.getvalue()) == {"decision": "allow"}

    # Malformed/oversized PreToolUse stdin + bad argv still peeks prefix and denies
    out_mal = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(enf_cfg), "--bogus-flag"],
            stdin=io.StringIO('{"hookEventName": "PreToolUse", "broken": '),
            stdout=out_mal,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_mal.getvalue())["decision"] == "deny"

    # ── 1c. R9-B1(c): Explicit empty/blank --config= when argparse succeeds fails closed ──
    for empty_cfg_argv in (
        ["--config=", "--event", "PreToolUse"],
        ["--config", "", "--event", "PreToolUse"],
        ["--config=   ", "--event", "PreToolUse"],
        ["--config=", "--config", str(off_cfg), "--event", "PreToolUse"],
        ["--config", str(off_cfg), "--config=", "--event", "PreToolUse"],
        ["--config=", "--event="],
    ):
        out_empty = io.StringIO()
        assert (
            run_cli_hook(
                empty_cfg_argv,
                stdin=io.StringIO(pre_stdin),
                stdout=out_empty,
                stderr=io.StringIO(),
            )
            == 0
        )
        resp_empty = json.loads(out_empty.getvalue())
        assert resp_empty["decision"] == "deny", (empty_cfg_argv, resp_empty)
        assert resp_empty["reason"].startswith("PACT harness unavailable:"), (empty_cfg_argv, resp_empty)

    # Empty --config= on Stop stdin still emits strict {"decision": "allow"} at exit 0
    out_stop_empty = io.StringIO()
    assert (
        run_cli_hook(
            ["--config=", "--event="],
            stdin=io.StringIO(stop_stdin),
            stdout=out_stop_empty,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_stop_empty.getvalue()) == {"decision": "allow"}

    # ── 2. R9-N1: --help writes ONLY to injected stdout; argparse errors sanitize & redact to injected stderr ──
    capsys.readouterr()
    help_out = io.StringIO()
    help_err = io.StringIO()
    assert run_cli_hook(["--help"], stdin=io.StringIO(""), stdout=help_out, stderr=help_err) == 0
    cap_help = capsys.readouterr()
    assert cap_help.out == "" and cap_help.err == ""
    assert "usage:" in help_out.getvalue().lower()
    assert help_err.getvalue() == ""

    sec_out = io.StringIO()
    sec_err = io.StringIO()
    secret_tok = "ghp_" + "A" * 36
    assert (
        run_cli_hook(
            [f"--bad-\x1b[31m-{secret_tok}"],
            stdin=io.StringIO(stop_stdin),
            stdout=sec_out,
            stderr=sec_err,
        )
        == 0
    )
    cap_sec = capsys.readouterr()
    assert cap_sec.out == "" and cap_sec.err == ""
    assert "\x1b" not in sec_err.getvalue()
    assert secret_tok not in sec_err.getvalue()
    assert "[REDACTED]" in sec_err.getvalue()
    assert json.loads(sec_out.getvalue()) == {"decision": "allow"}

    # ── 3. R9-B2: Non-hashable / wrong-typed JSON values raise ValueError (never TypeError) ──
    bad_configs: list[dict[str, Any]] = [
        {"mode": ["shadow"]},
        {"mode": {"k": "v"}},
        {"mode": 123},
        {"mode": None},
        {"defaultRole": ["lead"]},
        {"defaultRole": {"role": "lead"}},
        {"defaultRole": None},
        {"gates": {"git_commit_check": ["enforce"]}},
        {"gates": {"git_commit_check": {"mode": "enforce"}}},
        {"gates": {"git_commit_check": None}},
        {"gates": ["git_commit_check"]},
        {"enforceGates": {"git_commit_check": True}},
        {"enforceGates": [["git_commit_check"]]},
        {"stateRoot": ["bad"]},
        {"warmSocket": {"bad": 1}},
        {"pluginRoot": 42},
        {"python": ["python3"]},
        {"warmWorker": ["yes"]},
    ]
    for doc in bad_configs:
        with pytest.raises(ValueError):
            parse_bridge_config(doc)

    # ── 4. R9-S1: record_spawned_children never persists synthetic "session" root metadata ──
    st_s1 = tmp_path / "st-r9-s1"
    child_1 = "dd990001-1111-4111-8111-000000000001"
    child_2 = "dd990002-2222-4222-8222-000000000002"
    real_root = "aa990001-1111-4111-8111-000000000001"
    child_real = "dd990003-3333-4333-8333-000000000003"

    for idx, (syn_root, cid, cname) in enumerate(
        (("", child_1, "coder-a"), ("session", child_2, "coder-b"))
    ):
        recorded = record_spawned_children(
            st_s1,
            root_session_id=syn_root,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": cname}],
            result_text=f'{{"conversationId": "{cid}"}}',
            project_dir="/repo",
            now=2000.0 + idx,
        )
        assert recorded == [cid]

    roles_s1 = json.loads(roles_state_path(st_s1).read_text(encoding="utf-8"))
    for cid, cname in ((child_1, "coder-a"), (child_2, "coder-b")):
        entry = roles_s1["sessions"][cid]
        assert entry["role"] == "teammate"
        assert entry["agentType"] == "pact-backend-coder"
        assert entry["agentName"] == cname
        assert entry["rootSessionId"] is None
        assert entry["rootRoleKey"] is None
        assert entry["leadSessionId"] is None
    assert "session" not in roles_s1["sessions"]

    # Root-less child resolves as teammate with root_session_id=None (no bogus "session" binding)
    ident_c1 = bridge_mod._resolve_conversation_identity(
        st_s1, session_id=child_1, project_dir="/repo", default_role="unknown"
    )
    assert ident_c1.role == "teammate"
    assert ident_c1.agent_type == "pact-backend-coder"
    assert ident_c1.agent_name == "coder-a"
    assert ident_c1.root_session_id is None
    assert ident_c1.root_role_key is None

    # Root-less child upgrades cleanly once real rootConversationId arrives on child hook
    ident_c1_up = bridge_mod._resolve_conversation_identity(
        st_s1,
        session_id=child_1,
        root_session_id=real_root,
        project_dir="/repo",
        default_role="unknown",
    )
    assert ident_c1_up.role == "teammate"
    assert ident_c1_up.agent_type == "pact-backend-coder"
    assert ident_c1_up.agent_name == "coder-a"
    assert ident_c1_up.root_session_id == real_root

    # Root-less spawn MUST NOT overwrite an existing real-root teammate
    assert record_spawned_children(
        st_s1,
        root_session_id=real_root,
        child_specs=[{"TypeName": "pact-test-engineer", "Name": "tester-real"}],
        result_text=f'{{"conversationId": "{child_real}"}}',
        project_dir="/repo",
    ) == [child_real]
    assert record_spawned_children(
        st_s1,
        root_session_id="",
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "hijack"}],
        result_text=f'{{"conversationId": "{child_real}"}}',
        project_dir="/repo",
    ) == []
    roles_after = json.loads(roles_state_path(st_s1).read_text(encoding="utf-8"))
    assert roles_after["sessions"][child_real]["agentName"] == "tester-real"
    assert roles_after["sessions"][child_real]["rootSessionId"] == real_root


# ─── Cycle 11 imPACT Structural Remediation Track 1 (R11-B1, R11-N1) ─────────


def test_cycle11_r11_b1_strict_argv_scan_and_help_gating(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """R11-B1: SSOT strict argv scanner, allow_abbrev=False, and pre-parse_args fail-closed help gating."""
    state_root = tmp_path / "state-r11"
    off_cfg = tmp_path / "off.json"
    off_cfg.write_text(
        json.dumps(
            {
                "mode": "off",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "lead",
                "stateRoot": str(state_root),
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    enf_cfg = tmp_path / "enf.json"
    enf_cfg.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "lead",
                "stateRoot": str(state_root),
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    pre_stdin = json.dumps(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r11", "name": "run_command", "args": {"CommandLine": "echo ok"}},
        )
    )
    stop_stdin = json.dumps(_base_frame("Stop"))

    # 1. is_clean_hook_help_request() positive controls
    clean_help_argvs = [
        ["--help"],
        ["-h"],
        ["--event", "PreToolUse", "--help"],
        ["--config", str(enf_cfg), "--help"],
        ["--config", str(enf_cfg), "--config", str(off_cfg), "-h"],
        ["--event=PreToolUse", f"--config={enf_cfg}", "--help"],
        ["--event", "PreToolUse", "--help", "--"],
    ]
    for argv in clean_help_argvs:
        assert is_clean_hook_help_request(argv) is True, argv

    # 2. is_clean_hook_help_request() negative controls (all malformed/bypass/no-help vectors)
    dirty_help_argvs = [
        [],
        ["--event", "PreToolUse"],
        ["--config=", "--help"],
        ["--config", "", "--help"],
        ["--config", "   ", "--help"],
        ["--config=   ", "-h"],
        ["--config=", "--event", "PreToolUse", "--help"],
        ["--config=", "--config", str(off_cfg), "--event", "PreToolUse", "--help"],
        ["--config", str(off_cfg), "--config=", "--help"],
        ["--event", "PreToolUse", "--config=", "-h"],
        ["--config", "--help"],
        ["--event", "PreToolUse", "--config", "-h"],
        ["--event", "--help"],
        ["--event", "PreToolUse", "--bogus", "--help"],
        ["--event", "PreToolUse", "-x", "--help"],
        ["--event", "PreToolUse", "stray", "--help"],
        ["--event", "PreToolUse", "--", "--help"],
        ["--", "-h"],
        ["--help", "--", "stray"],
        [f"--conf={off_cfg}", "--help"],
        ["--ev", "PreToolUse", "--help"],
    ]
    for argv in dirty_help_argvs:
        assert is_clean_hook_help_request(argv) is False, argv

    # 3. run_cli_hook() MUST fail closed (deny JSON, never plain-text usage) on PreToolUse
    deny_argvs = [
        ["--config=", "--help"],
        ["--config", "", "--help"],
        ["--config", "   ", "--help"],
        ["--config=", "--event", "PreToolUse", "--help"],
        ["--config=", "--config", str(off_cfg), "--event", "PreToolUse", "--help"],
        ["--event", "PreToolUse", "--config=", "-h"],
        ["--event", "PreToolUse", "--config", "--help"],
        ["--config", str(enf_cfg), "--event", "PreToolUse", "--bogus", "--help"],
        ["--event", "PreToolUse", "--bogus", "--help"],
        ["--event", "PreToolUse", "stray", "--help"],
        ["--event", "PreToolUse", "--", "--help"],
        [f"--conf={off_cfg}", "--event", "PreToolUse"],
        [f"--conf={off_cfg}", "--event", "PreToolUse", "--help"],
        ["--ev", "PreToolUse", "--help"],
    ]
    capsys.readouterr()
    for argv in deny_argvs:
        out = io.StringIO()
        err = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(pre_stdin), stdout=out, stderr=err) == 0
        raw_out = out.getvalue()
        assert "usage:" not in raw_out.lower(), (argv, raw_out)
        resp = json.loads(raw_out)
        assert resp["decision"] == "deny", (argv, resp)
        assert resp["reason"].startswith("PACT harness unavailable:"), (argv, resp)
        assert err.getvalue().strip() != "", argv
        cap = capsys.readouterr()
        assert cap.out == "" and cap.err == "", (argv, cap)

    # Non-dangling off_cfg + --bogus + --help emits strict JSON allow (never plain-text usage)
    out_off_help = io.StringIO()
    err_off_help = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(off_cfg), "--event", "PreToolUse", "--bogus", "--help"],
            stdin=io.StringIO(pre_stdin),
            stdout=out_off_help,
            stderr=err_off_help,
        )
        == 0
    )
    assert "usage:" not in out_off_help.getvalue().lower()
    assert json.loads(out_off_help.getvalue()) == {"decision": "allow"}
    assert err_off_help.getvalue().strip() != ""

    # 4. Stop stdin emits strict {"decision": "allow"} (never plain-text usage or {})
    stop_error_argvs = [
        ["--config=", "--help"],
        ["--config", "", "-h"],
        ["--bogus", "--help"],
        ["stray", "--help"],
        ["--", "--help"],
        [f"--conf={off_cfg}", "--help"],
    ]
    for argv in stop_error_argvs:
        out_stop = io.StringIO()
        err_stop = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(stop_stdin), stdout=out_stop, stderr=err_stop) == 0
        raw_stop = out_stop.getvalue()
        assert "usage:" not in raw_stop.lower(), (argv, raw_stop)
        assert json.loads(raw_stop) == {"decision": "allow"}, (argv, raw_stop)
        cap = capsys.readouterr()
        assert cap.out == "" and cap.err == "", (argv, cap)

    # 5. Clean help requests STILL print usage to injected stdout and exit 0 cleanly
    for argv in (
        ["--help"],
        ["-h"],
        ["--event", "PreToolUse", "--help"],
        ["--config", str(enf_cfg), "--help"],
    ):
        help_out = io.StringIO()
        help_err = io.StringIO()
        assert run_cli_hook(argv, stdin=io.StringIO(""), stdout=help_out, stderr=help_err) == 0
        assert "usage:" in help_out.getvalue().lower(), (argv, help_out.getvalue())
        assert help_err.getvalue() == "", (argv, help_err.getvalue())
        cap = capsys.readouterr()
        assert cap.out == "" and cap.err == "", (argv, cap)


# ─── Cycle 12 Track 1 Regressions (R12-S2, R12-S3, R12-N1) ──────────────────


def test_cycle12_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R12-S2 (PID reuse recovery via _pid_owns_record), R12-S3 (invalid StartLine/EndLine rejected), R12-N1 (unreachable explicit warm_socket stderr log when warm_worker=False)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    from pact_harness.adapters.antigravity import _simulate_cumulative_edit

    # ── 1. R12-S2: Dead warm socket with recycled live PID (os.getpid()) recovers; live worker is preserved ──
    with tempfile.TemporaryDirectory(prefix="pact-c12-s2-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_copy = short_root / "plugin-copy"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")
        repo_s2 = short_root / "repo-s2"
        _init_git_repo(repo_s2)
        (repo_s2 / ".env").write_text("SECRET=value\n", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".env"], cwd=repo_s2, check=True, capture_output=True)

        commit_frame = _base_frame(
            "PreToolUse",
            cwd=str(repo_s2),
            workspacePaths=[str(repo_s2)],
            toolCall={
                "id": "t_c12_s2",
                "name": "run_command",
                "args": {"CommandLine": "git commit -m 'leak'"},
            },
        )

        # Dead socket + .identity.json carrying os.getpid() (live unrelated PID simulating PID reuse!)
        # Test BOTH with "socket" present and with "socket" omitted from the identity record.
        for label, include_socket in (("with_socket", True), ("without_socket", False)):
            recycled_sock = short_root / f"recycled-{label}.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(recycled_sock))
            os.chmod(recycled_sock, 0o600)
            srv.close()

            ident_doc: dict[str, Any] = {
                "pid": os.getpid(),
                "plugin_root": str(plugin_copy.resolve()),
            }
            if include_socket:
                ident_doc["socket"] = str(recycled_sock)
            ident_file = identity_record_path(recycled_sock)
            ident_file.write_text(json.dumps(ident_doc), encoding="utf-8")
            os.chmod(ident_file, 0o600)

            rec_pid, owns = bridge_mod._identity_pid_state(recycled_sock)
            assert rec_pid == os.getpid()
            assert owns is False, f"unrelated live PID must not block dead socket cleanup ({label})"

            st_rec = short_root / f"st-{label}"
            cfg_rec = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_copy,
                state_root=st_rec,
                python=sys.executable,
                warm_socket=recycled_sock,
                warm_worker=True,
            )
            new_pid: int | None = None
            monkeypatch.setenv(WARM_ENV_VAR, "1")
            try:
                out = handle_hook_payload(commit_frame, cfg_rec)
                assert out["decision"] == "deny"
                new_ident = json.loads(ident_file.read_text(encoding="utf-8"))
                new_pid = new_ident["pid"]
                assert isinstance(new_pid, int) and new_pid != os.getpid()
                # Genuine live worker reports (new_pid, True)!
                live_pid, live_owns = bridge_mod._identity_pid_state(recycled_sock)
                assert live_pid == new_pid and live_owns is True
            finally:
                _stop_worker_from_identity(recycled_sock)
                _reap_pid(new_pid)
                monkeypatch.setenv(WARM_ENV_VAR, "0")

        # ── 2. R12-N1: Explicit unreachable warm_socket with warm_worker=False logs fallback diagnostic ──
        dead_explicit_sock = short_root / "explicit-dead.sock"
        srv_exp = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv_exp.bind(str(dead_explicit_sock))
        os.chmod(dead_explicit_sock, 0o600)
        srv_exp.close()

        err_explicit = io.StringIO()
        cfg_explicit_cold = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-explicit",
            python=sys.executable,
            warm_socket=dead_explicit_sock,
            warm_worker=False,
        )
        res_explicit = handle_hook_payload(commit_frame, cfg_explicit_cold, stderr=err_explicit)
        assert res_explicit["decision"] == "deny"
        assert (
            "pact-antigravity: warm worker unreachable; falling back to cold engine"
            in err_explicit.getvalue()
        )

    # ── 3. R12-S3: Invalid StartLine / EndLine (0, negative, bool, non-int) return None rather than widening ──
    claude_dir = tmp_path / "sim-r12-s3"
    claude_dir.mkdir()
    claude_md = claude_dir / "CLAUDE.md"
    claude_md.write_text("LINE_1\nLINE_2\nLINE_3\nLINE_4\n", encoding="utf-8")

    invalid_ranges: list[dict[str, Any]] = [
        {"StartLine": 2, "EndLine": 0, "TargetContent": "LINE_4", "ReplacementContent": "NEW"},
        {"StartLine": 0, "EndLine": 3, "TargetContent": "LINE_1", "ReplacementContent": "NEW"},
        {"StartLine": -1, "EndLine": 3, "TargetContent": "LINE_2", "ReplacementContent": "NEW"},
        {"StartLine": 2, "EndLine": -2, "TargetContent": "LINE_3", "ReplacementContent": "NEW"},
        {"StartLine": True, "EndLine": 3, "TargetContent": "LINE_1", "ReplacementContent": "NEW"},
        {"StartLine": 2, "EndLine": False, "TargetContent": "LINE_3", "ReplacementContent": "NEW"},
        {"StartLine": "2", "EndLine": 3, "TargetContent": "LINE_2", "ReplacementContent": "NEW"},
        {"StartLine": 2, "EndLine": "3", "TargetContent": "LINE_2", "ReplacementContent": "NEW"},
        {"StartLine": 3, "EndLine": 2, "TargetContent": "LINE_2", "ReplacementContent": "NEW"},
    ]
    for tool_name in ("replace_file_content", "multi_replace_file_content"):
        for hunk in invalid_ranges:
            assert (
                _simulate_cumulative_edit(tool_name, str(claude_md), [hunk]) is None
            ), (tool_name, hunk)

    # Valid positive ranges and omitted bounds still simulate cleanly
    ok_bounded = _simulate_cumulative_edit(
        "replace_file_content",
        str(claude_md),
        [{"StartLine": 2, "EndLine": 3, "TargetContent": "LINE_2", "ReplacementContent": "EDITED_2"}],
    )
    assert ok_bounded is not None and ok_bounded[1] == "LINE_1\nEDITED_2\nLINE_3\nLINE_4\n"

    ok_open_end = _simulate_cumulative_edit(
        "replace_file_content",
        str(claude_md),
        [{"StartLine": 3, "TargetContent": "LINE_4", "ReplacementContent": "EDITED_4"}],
    )
    assert ok_open_end is not None and ok_open_end[1] == "LINE_1\nLINE_2\nLINE_3\nEDITED_4\n"

    ok_open_start = _simulate_cumulative_edit(
        "replace_file_content",
        str(claude_md),
        [{"EndLine": 2, "TargetContent": "LINE_1", "ReplacementContent": "EDITED_1"}],
    )
    assert ok_open_start is not None and ok_open_start[1] == "EDITED_1\nLINE_2\nLINE_3\nLINE_4\n"

    ok_unranged = _simulate_cumulative_edit(
        "multi_replace_file_content",
        str(claude_md),
        [
            {"TargetContent": "LINE_1", "ReplacementContent": "A"},
            {"TargetContent": "LINE_4", "ReplacementContent": "D"},
        ],
    )
    assert ok_unranged is not None and ok_unranged[1] == "A\nLINE_2\nLINE_3\nD\n"


# ─── Cycle 13 Track 1 Regressions (R13-S1, R13-S2, R13-Q2, R13-N2, R13-S3) ──


def test_cycle13_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R13-S1 (send_message to), R13-S2 (unmatched run_command tool_result=None), R13-Q2 (IsDaemon), R13-N2 (ENOENT log + whitespace socket), R13-S3 (same-session board-owned secretary mirroring)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod
    from pact_harness.engine import config_for, evaluate as engine_evaluate

    adapter = AntigravityAdapter()

    # ── 1. R13-S1: Real vendored acceptance_stall_launcher allows 3 HALT send_message calls via args["to"] ──
    st_s1 = tmp_path / "st-r13-s1"
    repo_s1 = tmp_path / "repo-r13-s1"
    _init_git_repo(repo_s1)
    conv_s1 = "c1300001-1111-4111-8111-000000000001"
    team_s1 = team_name_for_session(conv_s1)
    assert ensure_team(st_s1, team_name=team_s1, session_id=conv_s1, cwd=str(repo_s1)) is not None
    for m_name in ("coder-1", "coder-2", "coder-3"):
        assert (
            record_team_member(
                st_s1,
                team_name=team_s1,
                session_id=conv_s1,
                cwd=str(repo_s1),
                name=m_name,
                agent_type="pact-backend-coder",
            )
            is not None
        )
    ctx_dir_s1 = st_s1 / "pact-sessions" / repo_s1.name / conv_s1
    ctx_dir_s1.mkdir(parents=True)
    (ctx_dir_s1 / "pact-session-context.json").write_text(
        json.dumps({"team_name": team_s1}), encoding="utf-8"
    )
    tasks_dir_s1 = st_s1 / "tasks" / team_s1
    tasks_dir_s1.mkdir(parents=True)
    (tasks_dir_s1 / "1.json").write_text(
        json.dumps(
            {
                "id": "1",
                "subject": "coder-1: TEACHBACK for Track 1",
                "status": "in_progress",
                "owner": "coder-1",
                "metadata": {
                    "revision_number": 1,
                    "teachback_submit": {
                        "understanding": "Implement Track 1 cleanly",
                        "most_likely_wrong": "Missing canonical key",
                        "least_confident_item": "Stall counter behavior",
                        "first_action": "Read adapter file",
                        "variety_acknowledgment": {
                            "rationale_articulates_this_dispatch": "yes"
                        },
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    eng_cfg_s1 = config_for(
        adapter_id="antigravity",
        plugin_root=plugin_root(),
        state_root=st_s1,
        python=sys.executable,
    )
    # 3 consecutive HALT send_message calls to teammates are ALL allowed via _free (reads tool_input["to"])
    for idx, recip in enumerate(("coder-1", "coder-2", "coder-3"), start=1):
        halt_ev = adapter.normalize(
            _base_frame(
                "PreToolUse",
                conversationId=conv_s1,
                rootConversationId=conv_s1,
                cwd=str(repo_s1),
                workspacePaths=[str(repo_s1)],
                toolCall={
                    "id": f"t_halt_{idx}",
                    "name": "send_message",
                    "args": {"Recipient": recip, "Message": f"HALT: security stop #{idx}"},
                },
            ),
            default_role="lead",
        )
        assert halt_ev.tool is not None
        assert halt_ev.tool.input["to"] == recip
        assert halt_ev.tool.input["recipient"] == recip
        env_halt = engine_evaluate(halt_ev, eng_cfg_s1, adapter=adapter)
        assert not any(d.kind == "deny" for d in env_halt.directives), (recip, env_halt.directives)

    # Falsifiability control: 3 non-HALT send_message calls count against stall budget and DENY on call 3
    non_halt_denies: list[bool] = []
    for idx in range(1, 4):
        chatter_ev = adapter.normalize(
            _base_frame(
                "PreToolUse",
                conversationId=conv_s1,
                rootConversationId=conv_s1,
                cwd=str(repo_s1),
                workspacePaths=[str(repo_s1)],
                toolCall={
                    "id": f"t_chatter_{idx}",
                    "name": "send_message",
                    "args": {"Recipient": "coder-2", "Message": f"status ping #{idx}"},
                },
            ),
            default_role="lead",
        )
        env_chat = engine_evaluate(chatter_ev, eng_cfg_s1, adapter=adapter)
        non_halt_denies.append(any(d.kind == "deny" for d in env_chat.directives))
    assert non_halt_denies[-1] is True, "real acceptance_stall_launcher should deny on 3rd non-HALT call"

    # ── 2. R13-S2: Real vendored merge_guard_post does NOT retire max_uses=2 token on unmatched run_command ──
    st_s2 = tmp_path / "st-r13-s2"
    st_s2.mkdir(mode=0o700)
    repo_s2 = tmp_path / "repo-r13-s2"
    _init_git_repo(repo_s2)
    conv_s2 = "c1300002-2222-4222-8222-000000000002"
    now_ts = time.time()
    token_path = st_s2 / f"merge-authorized-{int(now_ts)}-r13s2001"
    token_path.write_text(
        json.dumps(
            {
                "created_at": now_ts,
                "expires_at": now_ts + 600.0,
                "context": {"operation_type": "close", "pr_number": "42"},
                "max_uses": 2,
                "uses_remaining": 2,
                "session_id": conv_s2,
            }
        ),
        encoding="utf-8",
    )
    os.chmod(token_path, 0o600)

    eng_cfg_s2 = config_for(
        adapter_id="antigravity",
        plugin_root=plugin_root(),
        state_root=st_s2,
        python=sys.executable,
    )
    bg_post_ev = adapter.normalize(
        _base_frame(
            "PostToolUse",
            conversationId=conv_s2,
            rootConversationId=conv_s2,
            cwd=str(repo_s2),
            workspacePaths=[str(repo_s2)],
            error="",
            result="Command is still running in the background (task-77).",
            toolCall={
                "id": "t_mg_bg",
                "name": "run_command",
                "args": {"CommandLine": "gh pr close 42"},
            },
        ),
        default_role="lead",
    )
    assert bg_post_ev.kind == "tool.post"
    assert bg_post_ev.tool is not None and bg_post_ev.tool.result is None
    engine_evaluate(bg_post_ev, eng_cfg_s2, adapter=adapter)
    assert token_path.is_file(), "unmatched/backgrounded run_command must NOT retire approval token"

    # Positive control: verified exit-0 run_command DOES retire the token cleanly
    ok_post_ev = adapter.normalize(
        _base_frame(
            "PostToolUse",
            conversationId=conv_s2,
            rootConversationId=conv_s2,
            cwd=str(repo_s2),
            workspacePaths=[str(repo_s2)],
            error="",
            result="Command exited with code 0.\n\nCommand output:\nClosed pull request #42",
            toolCall={
                "id": "t_mg_ok",
                "name": "run_command",
                "args": {"CommandLine": "gh pr close 42"},
            },
        ),
        default_role="lead",
    )
    assert ok_post_ev.tool is not None and ok_post_ev.tool.result == {
        "stdout": "Closed pull request #42",
        "interrupted": False,
    }
    engine_evaluate(ok_post_ev, eng_cfg_s2, adapter=adapter)
    assert not token_path.exists(), "verified exit-0 close should retire token"

    # ── 3. R13-Q2: run_command IsDaemon bool -> run_in_background ──
    assert normalize_tool_arguments(
        "run_command", {"CommandLine": "pytest", "IsDaemon": True}
    )["run_in_background"] is True
    assert normalize_tool_arguments(
        "run_command", {"CommandLine": "pytest", "IsDaemon": False}
    )["run_in_background"] is False
    for non_bool in (None, "true", 1):
        raw_rc: dict[str, Any] = {"CommandLine": "pytest"}
        if non_bool is not None:
            raw_rc["IsDaemon"] = non_bool
        assert "run_in_background" not in normalize_tool_arguments("run_command", raw_rc)

    # ── 4. R13-N2 + whitespace socket polish ──
    with tempfile.TemporaryDirectory(prefix="pact-c13-n2-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        absent_sock = short_root / "absent-worker.sock"
        err_absent = io.StringIO()
        cfg_absent = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=short_root / "st-absent",
            python=sys.executable,
            warm_socket=absent_sock,
            warm_worker=False,
        )
        res_absent = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                cwd=str(repo_s1),
                workspacePaths=[str(repo_s1)],
                toolCall={"id": "t_c13_enoent", "name": "run_command", "args": {"CommandLine": "echo ok"}},
            ),
            cfg_absent,
            stderr=err_absent,
        )
        assert res_absent == {"decision": "allow"}
        assert err_absent.getvalue().count(
            "pact-antigravity: warm worker unreachable; falling back to cold engine"
        ) == 1

        # MIN-R14-01 / R13-N2: BOTH single space " " and multi-space "   " backfill str(socket_path)
        for ws_idx, ws_val in enumerate((" ", "   ")):
            ws_sock = short_root / f"ws-ident-{ws_idx}.sock"
            ws_ident = identity_record_path(ws_sock)
            ws_ident.write_text(
                json.dumps({"pid": os.getpid(), "socket": ws_val, "plugin_root": str(plugin_root().resolve())}),
                encoding="utf-8",
            )
            os.chmod(ws_ident, 0o600)
            ws_pid, ws_owns = bridge_mod._identity_pid_state(ws_sock)
            assert ws_pid == os.getpid() and ws_owns is False, repr(ws_val)

        # No double-log on live worker plugin_root mismatch
        plugin_a = short_root / "plugin-a"
        plugin_b = short_root / "plugin-b"
        shutil.copytree(plugin_root() / "hooks", plugin_a / "hooks")
        shutil.copytree(plugin_root() / "hooks", plugin_b / "hooks")
        live_sock = short_root / "live-mismatch.sock"
        worker_a = spawn_worker(python=sys.executable, plugin_root=plugin_a, socket_path=live_sock)
        try:
            err_mis = io.StringIO()
            cfg_mis = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_b,
                state_root=short_root / "st-mis",
                python=sys.executable,
                warm_socket=live_sock,
                warm_worker=False,
            )
            handle_hook_payload(
                _base_frame(
                    "PreToolUse",
                    cwd=str(repo_s1),
                    workspacePaths=[str(repo_s1)],
                    toolCall={"id": "t_c13_mis", "name": "run_command", "args": {"CommandLine": "echo ok"}},
                ),
                cfg_mis,
                stderr=err_mis,
            )
            mis_log = err_mis.getvalue()
            assert "plugin_root mismatch" in mis_log
            assert "warm worker unreachable" not in mis_log
        finally:
            worker_a.stop()

    # ── 5. R13-S3: Real pact_team_create BEFORE /pact-bootstrap + fail-closed ownership guards ──
    st_s3 = tmp_path / "st-r13-s3"
    repo_s3 = tmp_path / "repo-r13-s3"
    repo_other = tmp_path / "repo-other-r13"
    _init_git_repo(repo_s3)
    _init_git_repo(repo_other)
    conv_s3 = "c1300003-3333-4333-8333-000000000003"
    team_s3 = team_name_for_session(conv_s3)

    board_s3 = board_mod.Board(st_s3, namespace="antigravity")
    board_s3.create_team(project_dir=str(repo_s3), session_id=conv_s3, team=team_s3)
    s3_cfg_path = st_s3 / "teams" / team_s3 / "config.json"
    s3_before = s3_cfg_path.read_bytes()

    # Negative controls: cross-session, cross-project, synthetic session, and permissive mode MUST yield
    for bad_sid, bad_cwd in (
        ("wrong-session-id", str(repo_s3)),
        ("", str(repo_s3)),
        ("session", str(repo_s3)),
        (conv_s3, str(repo_other)),
    ):
        assert (
            record_team_member(
                st_s3,
                team_name=team_s3,
                session_id=bad_sid,
                cwd=bad_cwd,
                name="secretary",
                agent_type="pact-secretary",
            )
            is None
        )
    assert s3_cfg_path.read_bytes() == s3_before

    # Claude-owned team (no antigravity/legacy-project.json) MUST yield
    st_claude = tmp_path / "st-claude-r13"
    claude_team_dir = st_claude / "teams" / team_s3
    claude_team_dir.mkdir(parents=True, mode=0o700)
    os.chmod(claude_team_dir, 0o700)
    claude_cfg_path = claude_team_dir / "config.json"
    claude_bytes = json.dumps(
        {"name": team_s3, "leadSessionId": conv_s3, "members": [{"name": "team-lead"}]}
    ).encode("utf-8")
    claude_cfg_path.write_bytes(claude_bytes)
    os.chmod(claude_cfg_path, 0o600)
    assert (
        record_team_member(
            st_claude,
            team_name=team_s3,
            session_id=conv_s3,
            cwd=str(repo_s3),
            name="secretary",
            agent_type="pact-secretary",
        )
        is None
    )
    assert claude_cfg_path.read_bytes() == claude_bytes

    # Permissive 0o644 legacy-project.json MUST fail closed (yield None)
    ag_marker_path = st_s3 / "antigravity" / "legacy-project.json"
    os.chmod(ag_marker_path, 0o644)
    try:
        assert (
            record_team_member(
                st_s3,
                team_name=team_s3,
                session_id=conv_s3,
                cwd=str(repo_s3),
                name="secretary",
                agent_type="pact-secretary",
            )
            is None
        )
        assert s3_cfg_path.read_bytes() == s3_before
    finally:
        os.chmod(ag_marker_path, 0o600)

    # End-to-end: SessionStart + PostToolUse(invoke_subagent pact-secretary) after pact_team_create
    # mirrors secretary with per-member mirroredBy, keeps top-level board-owned, and stamps bootstrap-complete!
    cfg_s3 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_s3,
        python=sys.executable,
        warm_worker=False,
    )
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=conv_s3,
            rootConversationId=conv_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
        ),
        cfg_s3,
    )
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=conv_s3,
            rootConversationId=conv_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
            toolCall={
                "id": "t_r13_sec",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact-secretary",
                    "Role": "Session Secretary",
                    "Prompt": "Deliver session briefing.",
                },
            },
        ),
        cfg_s3,
    )
    s3_doc = json.loads(s3_cfg_path.read_text(encoding="utf-8"))
    assert "mirroredBy" not in s3_doc
    s3_sec = next(m for m in s3_doc["members"] if m["name"] == "secretary")
    assert s3_sec["mirroredBy"] == MIRRORED_BY_TAG
    assert (st_s3 / "teams" / team_s3 / "inboxes" / "secretary.json").is_file()
    s3_marker = st_s3 / "pact-sessions" / repo_s3.name / conv_s3 / "bootstrap-complete"
    assert s3_marker.is_file(), "bootstrap_marker_writer.py must stamp bootstrap-complete after pact_team_create"


# ─── Cycle 14 Track 1 Regressions (R14-B1, R14-B2, R14-N1, R14-S2, R14-N3) ──


def test_cycle14_track1_regressions(tmp_path: Path) -> None:
    """R14-B1 (member slug + lead guard + Order 1/2 board interop), R14-B2/R14-N1 (mandatory legacy_root + strict dir cwd + canonical cwd write), R14-S2 (case-insensitive pact: & pact:pact-orchestrator), R14-N3 (enforced PreToolUse eval stderr)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod
    from pact_harness.adapters.antigravity import LEAD_AGENT_TYPES
    from pact_harness.mcp.board_tools import call_board_tool
    from pact_harness.mcp.tools import ToolOptions

    # ── 1. R14-B1: _normalize_member_name slug invariants ──
    assert bridge_mod._normalize_member_name("Backend Engineer") == "backend-engineer"
    assert bridge_mod._normalize_member_name("Backend_Coder") == "backend-coder"
    assert bridge_mod._normalize_member_name("-bad-") == "bad"
    long_80 = "a" * 80
    norm_80 = bridge_mod._normalize_member_name(long_80)
    assert len(norm_80) == 64 and bridge_mod._BOARD_SLUG_RE.fullmatch(norm_80)
    norm_hyph = bridge_mod._normalize_member_name("a" * 54 + "-" + "b" * 25)
    assert len(norm_hyph) <= 64 and "--" not in norm_hyph and bridge_mod._BOARD_SLUG_RE.fullmatch(norm_hyph)
    norm_punct = bridge_mod._normalize_member_name("---")
    assert norm_punct.startswith("agent-") and bridge_mod._BOARD_SLUG_RE.fullmatch(norm_punct)

    # Whitespace agent_type falls back cleanly to member_name; lead-collision guard refuses team-lead & custom leadAgentId
    st_unit = tmp_path / "st-r14-b1-unit"
    repo_unit = tmp_path / "repo-r14-b1-unit"
    _init_git_repo(repo_unit)
    t_unit = "session-14000001"
    assert ensure_team(st_unit, team_name=t_unit, session_id="14000001", cwd=str(repo_unit)) is not None
    ws_res = record_team_member(
        st_unit,
        team_name=t_unit,
        session_id="14000001",
        cwd=str(repo_unit),
        name="Backend_Coder",
        agent_type="   ",
    )
    assert ws_res is not None
    bc_entry = next(m for m in ws_res["members"] if m["name"] == "backend-coder")
    assert bc_entry["agentType"] == "backend-coder"
    assert (st_unit / "teams" / t_unit / "inboxes" / "backend-coder.json").is_file()

    cfg_unit_path = st_unit / "teams" / t_unit / "config.json"
    before_lead_guard = cfg_unit_path.read_bytes()
    for lead_alias in ("team-lead", "Team_Lead", "TEAM-LEAD"):
        assert (
            record_team_member(
                st_unit,
                team_name=t_unit,
                session_id="14000001",
                cwd=str(repo_unit),
                name=lead_alias,
                agent_type="pact-backend-coder",
            )
            is None
        )
    assert cfg_unit_path.read_bytes() == before_lead_guard
    assert not (st_unit / "teams" / t_unit / "inboxes" / "team-lead.json").exists()

    # Custom leadAgentId prefix is also protected against overwrite/duplication
    doc_custom_lead = json.loads(cfg_unit_path.read_text(encoding="utf-8"))
    doc_custom_lead["leadAgentId"] = f"chief-lead@{t_unit}"
    cfg_unit_path.write_text(json.dumps(doc_custom_lead), encoding="utf-8")
    before_custom = cfg_unit_path.read_bytes()
    assert (
        record_team_member(
            st_unit,
            team_name=t_unit,
            session_id="14000001",
            cwd=str(repo_unit),
            name="Chief_Lead",
            agent_type="pact-backend-coder",
        )
        is None
    )
    assert cfg_unit_path.read_bytes() == before_custom

    # End-to-end Order 1 (hook mirror -> pact_team_create -> pact_task_create -> Session 2 pact_team_create)
    # and Order 2 (pact_team_create -> hook mirror -> pact_task_create -> Session 2 pact_team_create)
    spawn_cases: list[dict[str, Any]] = [
        {"TypeName": "pact-backend-coder", "Role": "Backend Engineer", "Prompt": "work"},
        {"TypeName": "pact-backend-coder", "Name": "Backend_Coder", "Prompt": "work"},
        {"TypeName": "pact-backend-coder", "Name": "-bad-", "Prompt": "work"},
        {"TypeName": "pact-backend-coder", "Name": long_80, "Prompt": "work"},
        {"TypeName": "   ", "Name": "Blank_Type_Agent", "Prompt": "work"},
        {"TypeName": "pact-backend-coder", "Name": "team-lead", "Prompt": "work"},
    ]
    for order in ("order1_hook_first", "order2_board_first"):
        st_ord = tmp_path / f"st-{order}"
        repo_ord = tmp_path / f"repo-{order}"
        _init_git_repo(repo_ord)
        conv_1 = "c1400001-1111-4111-8111-000000000001"
        conv_2 = "c1400002-2222-4222-8222-000000000002"
        team_1 = team_name_for_session(conv_1)
        team_2 = team_name_for_session(conv_2)
        opts = ToolOptions(
            adapter_id="antigravity",
            state_root=st_ord,
            plugin_root=plugin_root(),
            python=sys.executable,
        )
        b_cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=st_ord,
            python=sys.executable,
            warm_worker=False,
        )

        def _invoke_board(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
            res = call_board_tool(tool_name, args, opts)
            assert not res.get("isError"), (order, tool_name, res)
            return json.loads(res["content"][0]["text"])

        def _run_hook_spawns() -> None:
            for idx, spec in enumerate(spawn_cases, start=1):
                handle_hook_payload(
                    _base_frame(
                        "PostToolUse",
                        conversationId=conv_1,
                        rootConversationId=conv_1,
                        cwd=str(repo_ord),
                        workspacePaths=[str(repo_ord)],
                        result=f'{{"conversationId": "dd14000{idx}-1111-4111-8111-00000000000{idx}"}}',
                        toolCall={
                            "id": f"t_{order}_{idx}",
                            "name": "invoke_subagent",
                            "args": spec,
                        },
                    ),
                    b_cfg,
                    evaluator=lambda _e: [],
                )
            # Also exercise direct record_team_member with whitespace agent_type
            record_team_member(
                st_ord,
                team_name=team_1,
                session_id=conv_1,
                cwd=str(repo_ord),
                name="Whitespace_Type",
                agent_type="   ",
            )

        if order == "order1_hook_first":
            _run_hook_spawns()
            created_1 = _invoke_board(
                "pact_team_create",
                {"project_dir": str(repo_ord), "session_id": conv_1, "team": team_1},
            )
        else:
            created_1 = _invoke_board(
                "pact_team_create",
                {"project_dir": str(repo_ord), "session_id": conv_1, "team": team_1},
            )
            _run_hook_spawns()

        lead_ctx_1 = {
            "project_dir": str(repo_ord),
            "session_id": conv_1,
            "team": team_1,
            "actor": {"role": "lead", "name": "team-lead", "token": created_1["token"]},
        }
        _invoke_board(
            "pact_task_create",
            {**lead_ctx_1, "subject": "Verify R14-B1", "description": "Valid board projection"},
        )
        # Session 2 pact_team_create MUST succeed cleanly (no malformed_state from mirrored members)
        _invoke_board(
            "pact_team_create",
            {"project_dir": str(repo_ord), "session_id": conv_2, "team": team_2},
        )

        # Verify persisted config.json has only valid SAFE_COMPONENT slugs, no duplicated/tagged team-lead,
        # and no whitespace-only agentType
        t1_doc = json.loads((st_ord / "teams" / team_1 / "config.json").read_text(encoding="utf-8"))
        lead_entries = [m for m in t1_doc["members"] if m["name"] == "team-lead"]
        assert len(lead_entries) == 1 and "mirroredBy" not in lead_entries[0]
        for member in t1_doc["members"]:
            assert bridge_mod._BOARD_SLUG_RE.fullmatch(member["name"]), member
            assert len(member["name"]) <= 64, member
            assert isinstance(member["agentType"], str) and member["agentType"].strip(), member
        if order == "order2_board_first":
            names_t1 = {m["name"] for m in t1_doc["members"]}
            assert {"backend-engineer", "backend-coder", "bad", norm_80, "blank-type-agent", "whitespace-type"} <= names_t1

    # _drain_board_messages alignment: "Backend_Coder" resolves to "backend-coder" even with 2 coders;
    # empty/whitespace agent_name uses member_name=None (never synthesizes "agent-<hash>").
    st_drain = tmp_path / "st-r14-drain"
    repo_drain = tmp_path / "repo-r14-drain"
    _init_git_repo(repo_drain)
    sid_drain = "c1400003-3333-4333-8333-000000000003"
    b_drain = board_mod.Board(st_drain, namespace="antigravity")
    t_drain = b_drain.create_team(project_dir=str(repo_drain), session_id=sid_drain, team="session-c1400003")
    lctx_drain = {
        "project_dir": str(repo_drain),
        "session_id": sid_drain,
        "team": t_drain["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": t_drain["token"]},
    }
    b_drain.add_member(lctx_drain, name="backend-coder", agent_type="pact-backend-coder")
    b_drain.add_member(lctx_drain, name="other-coder", agent_type="pact-backend-coder")
    b_drain.send_message(lctx_drain, to="backend-coder", message="slug-aligned-ping")
    steps_bc, ack_bc = bridge_mod._drain_board_messages(
        st_drain,
        role="teammate",
        agent_type="pact:pact-backend-coder",
        agent_name="Backend_Coder",
        project_dir=str(repo_drain),
        board_session_id=sid_drain,
        stderr=io.StringIO(),
    )
    assert len(steps_bc) == 1 and "slug-aligned-ping" in steps_bc[0]["systemMessage"]["systemMessage"]
    assert ack_bc is not None
    ack_bc()

    # Empty/whitespace agent_name with a single unique-profile member uses member_name=None (NOT "agent-<hash>")
    b_drain.add_member(lctx_drain, name="qa-1", agent_type="pact-test-engineer")
    b_drain.send_message(lctx_drain, to="qa-1", message="blank-name-profile-ping")
    steps_blank, ack_blank = bridge_mod._drain_board_messages(
        st_drain,
        role="teammate",
        agent_type="pact:pact-test-engineer",
        agent_name="   ",
        project_dir=str(repo_drain),
        board_session_id=sid_drain,
        stderr=io.StringIO(),
    )
    assert len(steps_blank) == 1 and "blank-name-profile-ping" in steps_blank[0]["systemMessage"]["systemMessage"]
    assert ack_blank is not None
    ack_blank()

    # ── 2. R14-B2 (bridge side) & R14-N1: mandatory legacy_root, strict existing-dir cwd, canonical cwd write ──
    st_b2 = tmp_path / "st-r14-b2"
    repo_b2 = tmp_path / "repo-r14-b2"
    _init_git_repo(repo_b2)
    wt_subdir = repo_b2 / ".worktrees" / "feat-r14"
    wt_subdir.mkdir(parents=True)
    sid_b2 = "c1400004-4444-4444-8444-000000000004"
    team_b2 = team_name_for_session(sid_b2)
    board_b2 = board_mod.Board(st_b2, namespace="antigravity")
    board_b2.create_team(project_dir=str(repo_b2), session_id=sid_b2, team=team_b2)

    marker_b2 = st_b2 / "antigravity" / "legacy-project.json"
    orig_marker_bytes = marker_b2.read_bytes()
    t_b2_cfg_path = st_b2 / "teams" / team_b2 / "config.json"

    # (a) R14-N1: missing legacy_root causes _is_same_session_antigravity_board_team to reject
    marker_no_lr = json.loads(orig_marker_bytes.decode("utf-8"))
    marker_no_lr.pop("legacy_root", None)
    marker_b2.write_text(json.dumps(marker_no_lr), encoding="utf-8")
    os.chmod(marker_b2, 0o600)
    try:
        assert (
            bridge_mod._is_same_session_antigravity_board_team(
                st_b2, team_b2, session_id=sid_b2, cwd=str(repo_b2)
            )
            is None
        )
        assert (
            record_team_member(
                st_b2,
                team_name=team_b2,
                session_id=sid_b2,
                cwd=str(repo_b2),
                name="secretary",
                agent_type="pact-secretary",
            )
            is None
        )
    finally:
        marker_b2.write_bytes(orig_marker_bytes)
        os.chmod(marker_b2, 0o600)

    # (b) R14-B2: non-existent subpath cwd is rejected for board_owned=True
    missing_sub = repo_b2 / "does-not-exist"
    assert (
        record_team_member(
            st_b2,
            team_name=team_b2,
            session_id=sid_b2,
            cwd=str(missing_sub),
            name="secretary",
            agent_type="pact-secretary",
        )
        is None
    )

    # (c) R14-B2: valid worktree subdir cwd writes canonical project path into board-owned config.json
    mirrored_b2 = record_team_member(
        st_b2,
        team_name=team_b2,
        session_id=sid_b2,
        cwd=str(wt_subdir),
        name="secretary",
        agent_type="pact-secretary",
    )
    assert mirrored_b2 is not None
    sec_b2 = next(m for m in mirrored_b2["members"] if m["name"] == "secretary")
    assert sec_b2["cwd"] == str(repo_b2.resolve())
    assert sec_b2["mirroredBy"] == MIRRORED_BY_TAG
    persisted_b2 = json.loads(t_b2_cfg_path.read_text(encoding="utf-8"))
    assert next(m for m in persisted_b2["members"] if m["name"] == "secretary")["cwd"] == str(repo_b2.resolve())

    # ── 3. R14-S2: lowercase pact: namespace stripping & pact:pact-orchestrator in LEAD_AGENT_TYPES ──
    assert "pact:pact-orchestrator" in LEAD_AGENT_TYPES
    adapter = AntigravityAdapter()
    ev_lower_lead = adapter.normalize(
        _base_frame("SessionStart", agentType="pact:pact-orchestrator"),
        default_role="unknown",
    )
    assert ev_lower_lead.actor.role == "lead" and ev_lower_lead.actor.type == LEAD_AGENT_TYPE

    ev_lower_sec = adapter.normalize(
        _base_frame(
            "PreToolUse",
            toolCall={
                "id": "t_r14_lower_sec",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact:pact-secretary",
                    "Role": "Session Secretary",
                    "Prompt": "brief",
                },
            },
        ),
        default_role="lead",
    )
    assert ev_lower_sec.kind == "agent.spawn.pre"
    assert ev_lower_sec.payload["name"] == "secretary"

    st_s2_ns = tmp_path / "st-r14-s2"
    cid_sec_ns = "ee140001-1111-4111-8111-000000000001"
    record_spawned_children(
        st_s2_ns,
        root_session_id=sid_b2,
        child_specs=[{"TypeName": "pact:pact-secretary", "Role": "Session Secretary"}],
        result_text=f'{{"conversationId": "{cid_sec_ns}"}}',
        project_dir=str(repo_b2),
    )
    roles_ns = json.loads(roles_state_path(st_s2_ns).read_text(encoding="utf-8"))
    assert roles_ns["sessions"][cid_sec_ns]["agentName"] == "secretary"
    # pact:pact-orchestrator cannot be stored as a teammate agentType
    assert bridge_mod._sanitize_teammate_agent_type("pact:pact-orchestrator") is None

    # ── 4. R14-N3: Enforced PreToolUse evaluation exception logs diagnostic to stderr BEFORE denying ──
    err_n3 = io.StringIO()
    cfg_n3 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        state_root=tmp_path / "st-r14-n3",
        warm_worker=False,
    )

    def _boom(_ev: EventV1) -> list[Directive]:
        raise RuntimeError("simulated enforced hook boom")

    res_n3 = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r14_n3", "name": "run_command", "args": {"CommandLine": "echo hi"}},
        ),
        cfg_n3,
        evaluator=_boom,
        stderr=err_n3,
    )
    assert res_n3["decision"] == "deny"
    assert "simulated enforced hook boom" in res_n3["reason"]
    assert "pact-antigravity: PreToolUse evaluation error: simulated enforced hook boom" in err_n3.getvalue()


# ─── Cycle 15 Track 1 Regressions (R15-B1, R15-B2, R15-S2, R15-S3, R15-N1, R15-N2, R15-N5) ──


def test_cycle15_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R15-B1 (is_lead_agent_type + board isolation), R15-B2 (0700/UID/non-sticky warm socket parent), R15-S2 (source order + placeholders), R15-S3 (WARM=1 override), R15-N1/N2/N5."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod
    from pact_harness.adapters.antigravity import (
        TEAMMATE_FALLBACK_AGENT_TYPE,
        is_lead_agent_type,
    )
    from pact_harness.runtime.warm import serve as warm_serve

    # ── 1. R15-B1: Case/namespace-insensitive lead detection & board isolation ──
    lead_variants = (
        "pact-orchestrator",
        "PACT:pact-orchestrator",
        "pact:pact-orchestrator",
        "Pact:pact-orchestrator",
        "PACT-ORCHESTRATOR",
        "Pact:PACT-ORCHESTRATOR",
        "  Pact:pact-orchestrator  ",
    )
    for variant in lead_variants:
        assert is_lead_agent_type(variant) is True, variant
    for non_lead in (None, 123, "", "   ", "pact-backend-coder", "pact-teammate"):
        assert is_lead_agent_type(non_lead) is False, non_lead

    adapter = AntigravityAdapter()
    for variant in ("Pact:pact-orchestrator", "PACT-ORCHESTRATOR", "Pact:PACT-ORCHESTRATOR"):
        ev_lead = adapter.normalize(
            _base_frame("SessionStart", agentType=variant),
            default_role="unknown",
        )
        assert ev_lead.actor.role == "lead"
        assert ev_lead.actor.type == LEAD_AGENT_TYPE

    # Real MCP board end-to-end: teammates with mixed-case lead agentType CANNOT drain/ack team-lead messages
    st_b1 = tmp_path / "st-r15-b1"
    repo_b1 = tmp_path / "repo-r15-b1"
    _init_git_repo(repo_b1)
    root_sid_b1 = "c1500001-1111-4111-8111-000000000001"
    team_b1 = team_name_for_session(root_sid_b1)
    board = board_mod.Board(st_b1, namespace="antigravity")
    created_b1 = board.create_team(repo_b1, root_sid_b1, team_b1)
    lead_ctx = {
        "project_dir": str(repo_b1),
        "session_id": root_sid_b1,
        "team": team_b1,
        "actor": {"role": "lead", "name": "team-lead", "token": created_b1["token"]},
    }
    sec_added = board.add_member(lead_ctx, "secretary", "pact-secretary")
    sec_ctx = {
        "project_dir": str(repo_b1),
        "session_id": root_sid_b1,
        "team": team_b1,
        "actor": {"role": "teammate", "name": "secretary", "token": sec_added["token"]},
    }
    board.send_message(sec_ctx, to="team-lead", message="lead-only-secret-r15-b1")
    cfg_b1 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        state_root=st_b1,
        warm_worker=False,
    )
    noop_eval = lambda _ev: []  # noqa: E731
    for idx, variant in enumerate(
        ("Pact:pact-orchestrator", "PACT-ORCHESTRATOR", "Pact:PACT-ORCHESTRATOR"),
        start=1,
    ):
        for name_val in (None, "Backend Engineer", variant):
            child_sid = f"c1500002-2222-4222-8222-0000000000{idx}{0 if name_val is None else 1}"
            frame_kwargs: dict[str, Any] = {
                "conversationId": child_sid,
                "rootConversationId": root_sid_b1,
                "cwd": str(repo_b1),
                "workspacePaths": [str(repo_b1)],
                "invocationNum": 1,
                "agentType": variant,
            }
            if name_val is not None:
                frame_kwargs["agentName"] = name_val
            out_child = handle_hook_payload(
                _base_frame("PreInvocation", **frame_kwargs),
                cfg_b1,
                evaluator=noop_eval,
            )
            assert "lead-only-secret-r15-b1" not in json.dumps(out_child), (variant, name_val)
            # Direct defense-in-depth call on _drain_board_messages
            steps_dir, ack_dir = bridge_mod._drain_board_messages(
                st_b1,
                project_dir=str(repo_b1),
                board_session_id=root_sid_b1,
                role="teammate",
                agent_type=variant,
                agent_name=name_val,
            )
            assert steps_dir == [] and ack_dir is None, (variant, name_val)

    # Verify the lead's message is STILL unread after all teammate attempts
    lead_inbox_before = board.list_messages(lead_ctx, unread_only=True)
    assert any(
        "lead-only-secret-r15-b1" in str(m.get("message", ""))
        for m in lead_inbox_before.get("messages", [])
    )

    # Positive control: root lead with "Pact:pact-orchestrator" DOES resolve as lead and drain + ack!
    out_lead, ack_lead = bridge_mod._handle_hook_with_ack(
        _base_frame(
            "PreInvocation",
            conversationId=root_sid_b1,
            rootConversationId=root_sid_b1,
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
            invocationNum=1,
            agentType="Pact:pact-orchestrator",
        ),
        cfg_b1,
        evaluator=noop_eval,
    )
    assert "lead-only-secret-r15-b1" in json.dumps(out_lead)
    assert ack_lead is not None
    ack_lead()
    lead_inbox_after = board.list_messages(lead_ctx, unread_only=True)
    assert lead_inbox_after.get("messages", []) == []

    # record_team_member() & _mirror_spawned_member() NEVER persist lead agentType
    st_mem_b1 = tmp_path / "st-r15-b1-mem"
    sid_mem_b1 = "c15b1a00-1111-4111-8111-000000000001"
    tm_b1 = team_name_for_session(sid_mem_b1)
    for idx, variant in enumerate(
        ("Pact:pact-orchestrator", "PACT-ORCHESTRATOR", "Pact:PACT-ORCHESTRATOR"),
        start=1,
    ):
        updated_cfg = record_team_member(
            st_mem_b1,
            team_name=tm_b1,
            session_id=sid_mem_b1,
            cwd=str(repo_b1),
            name=f"worker-{idx}",
            agent_type=variant,
        )
        assert updated_cfg is not None
        entry = next(m for m in updated_cfg["members"] if m["name"] == f"worker-{idx}")
        assert entry["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE

    spawn_ev_lead_type = adapter.normalize(
        _base_frame(
            "PostToolUse",
            conversationId=sid_mem_b1,
            rootConversationId=sid_mem_b1,
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
            toolCall={
                "id": "t_r15_spawn_lead_type",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "Pact:PACT-ORCHESTRATOR",
                    "Name": "spawned-helper",
                    "Prompt": "assist",
                },
            },
            result='{"conversationId": "c15b1ch1-1111-4111-8111-000000000001"}',
        ),
        default_role="lead",
    )
    bridge_mod._mirror_spawned_member(st_mem_b1, spawn_ev_lead_type)
    team_cfg_after = json.loads((st_mem_b1 / "teams" / tm_b1 / "config.json").read_text(encoding="utf-8"))
    spawned_rec = next(m for m in team_cfg_after["members"] if m["name"] == "spawned-helper")
    assert spawned_rec["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE

    # ── 2. R15-B2: Warm-socket parent dir 0700 / UID / non-sticky checks + poll validation ──
    with tempfile.TemporaryDirectory(prefix="pact-c15-b2-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_copy = short_root / "plugin"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")

        # 2a. _validate_warm_socket refuses 0755, 0777, sticky (0o1700), /tmp, foreign UID, symlink parent
        for bad_mode_name, bad_mode in (("dir755", 0o755), ("dir777", 0o777), ("sticky1700", 0o1700)):
            d = short_root / bad_mode_name
            d.mkdir(mode=0o700)
            sock_p = d / "s.sock"
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(str(sock_p))
            os.chmod(sock_p, 0o600)
            s.close()
            os.chmod(d, bad_mode)
            try:
                with pytest.raises(UnsafeStatePathError):
                    _validate_warm_socket(sock_p)
            finally:
                os.chmod(d, 0o700)

        # /tmp direct socket path is refused (sticky / foreign-owned)
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(Path("/tmp/pact-r15-b2-nonexistent.sock"))

        # Symlink parent dir refused
        real_d = short_root / "real-0700"
        real_d.mkdir(mode=0o700)
        sym_d = short_root / "sym-parent"
        sym_d.symlink_to(real_d)
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(sym_d / "s.sock")

        # Foreign st_uid parent dir refused (simulated cleanly via os.fstat wrapper)
        uid_d = short_root / "foreign-uid"
        uid_d.mkdir(mode=0o700)
        uid_sock = uid_d / "u.sock"
        s_u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_u.bind(str(uid_sock))
        os.chmod(uid_sock, 0o600)
        s_u.close()
        orig_fstat = os.fstat
        target_ino = os.stat(uid_d).st_ino

        class _ForeignStat:
            def __init__(self, real_st: os.stat_result) -> None:
                self._real = real_st
                self.st_uid = os.getuid() + 1

            def __getattr__(self, item: str) -> Any:
                return getattr(self._real, item)

        def _fake_foreign_fstat(fd: int) -> Any:
            st = orig_fstat(fd)
            if st.st_ino == target_ino:
                return _ForeignStat(st)
            return st

        with monkeypatch.context() as mp_uid:
            mp_uid.setattr(os, "fstat", _fake_foreign_fstat)
            with pytest.raises(UnsafeStatePathError, match="owned by uid"):
                _validate_warm_socket(uid_sock)
            with pytest.raises(PermissionError, match="owned by uid"):
                warm_serve(uid_sock, plugin_copy, idle_timeout_s=0.2)

        # 2b. warm.serve() refuses arbitrary pre-existing 0777 dir (R18-S1) without fchmod,
        #     while tightening a dedicated pre-existing legacy 0755 pact-harness/ dir to 0700 (R25-C-S4)
        wide_dir = short_root / "wide-777"
        wide_dir.mkdir(mode=0o700)
        os.chmod(wide_dir, 0o777)
        try:
            with pytest.raises(PermissionError, match="overly permissive"):
                warm_serve(wide_dir / "refused.sock", plugin_copy, idle_timeout_s=0.2)
            assert stat.S_IMODE(wide_dir.stat().st_mode) == 0o777
        finally:
            os.chmod(wide_dir, 0o700)

        ded_wide = short_root / "st-wide" / "pact-harness"
        ded_wide.mkdir(parents=True, mode=0o700)
        os.chmod(ded_wide, 0o755)
        assert (stat.S_IMODE(ded_wide.stat().st_mode) & 0o077) != 0
        wide_sock = ded_wide / "tightened.sock"
        t_wide = threading.Thread(
            target=warm_serve,
            args=(wide_sock, plugin_copy),
            kwargs={"idle_timeout_s": 0.25},
            daemon=True,
        )
        t_wide.start()
        t_wide.join(timeout=10.0)
        assert not t_wide.is_alive()
        assert stat.S_IMODE(ded_wide.stat().st_mode) == 0o700

        sticky_serve_dir = short_root / "sticky-serve"
        sticky_serve_dir.mkdir(mode=0o700)
        os.chmod(sticky_serve_dir, 0o1700)
        try:
            with pytest.raises(PermissionError, match="sticky"):
                warm_serve(sticky_serve_dir / "s.sock", plugin_copy, idle_timeout_s=0.2)
            with pytest.raises(UnsafeStatePathError, match="sticky"):
                bridge_mod._ensure_warm_worker(
                    sticky_serve_dir / "s.sock",
                    config=BridgeConfig(python=sys.executable, warm_worker=True),
                    plugin_root=plugin_copy,
                    state_root=short_root / "st-sticky",
                )
        finally:
            os.chmod(sticky_serve_dir, 0o700)

        with pytest.raises(PermissionError, match="symlink"):
            warm_serve(sym_d / "s.sock", plugin_copy, idle_timeout_s=0.2)
        with pytest.raises(UnsafeStatePathError):
            bridge_mod._ensure_warm_worker(
                sym_d / "s.sock",
                config=BridgeConfig(python=sys.executable, warm_worker=True),
                plugin_root=plugin_copy,
                state_root=short_root / "st-sym",
            )

        # 2c. _ensure_warm_worker() tightens dedicated 0755 pact-harness dir & validates socket BEFORE ping in readiness poll
        ens_dir = short_root / "ens-755" / "pact-harness"
        ens_dir.mkdir(parents=True, mode=0o700)
        os.chmod(ens_dir, 0o755)
        ens_sock = ens_dir / "ens.sock"
        poll_order: list[str] = []
        orig_validate = bridge_mod._validate_warm_socket
        orig_ping = bridge_mod._ping_warm_socket

        def _spy_validate(sp: Path, **kw: Any) -> bool:
            res = orig_validate(sp, **kw)
            if sp == ens_sock and res:
                poll_order.append("validate")
            return res

        def _spy_ping(sp: Path, **kw: Any) -> bool:
            if sp == ens_sock:
                poll_order.append("ping")
            return orig_ping(sp, **kw)

        try:
            with monkeypatch.context() as mp_ens:
                mp_ens.setattr(bridge_mod, "_validate_warm_socket", _spy_validate)
                mp_ens.setattr(bridge_mod, "_ping_warm_socket", _spy_ping)
                ok_ens = bridge_mod._ensure_warm_worker(
                    ens_sock,
                    config=BridgeConfig(python=sys.executable, warm_worker=True),
                    plugin_root=plugin_copy,
                    state_root=short_root / "st-ens",
                    budget_s=8.0,
                )
            assert ok_ens is True
            assert stat.S_IMODE(ens_dir.stat().st_mode) == 0o700
            assert "validate" in poll_order and "ping" in poll_order
            assert poll_order.index("validate") < poll_order.index("ping")
        finally:
            _stop_worker_from_identity(ens_sock)

        # ── 7. R15-N5 / MIN-R16-01: _ping_warm_socket_info enforces 65,536-byte cap deterministically ──
        # 7a. Oversized VALID JSON line (> 65,536 bytes ending in '\n') -> rejected as ("busy", None)
        #     (without the cap, _ping_warm_socket_info parses it and returns ("ok", {...})).
        big_json_sock = short_root / "big-json-n5.sock"
        big_json_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        big_json_srv.bind(str(big_json_sock))
        os.chmod(big_json_sock, 0o600)
        big_json_srv.listen(1)
        big_json_srv.settimeout(3.0)

        def _serve_big_json() -> None:
            try:
                conn, _ = big_json_srv.accept()
                with conn:
                    conn.settimeout(1.0)
                    try:
                        conn.recv(1024)
                    except OSError:
                        pass
                    payload = b'{"status":"ok","pad":"' + (b"A" * 70_000) + b'"}\n'
                    try:
                        conn.sendall(payload)
                    except OSError:
                        pass
            except OSError:
                pass
            finally:
                big_json_srv.close()

        t_big_json = threading.Thread(target=_serve_big_json, daemon=True)
        t_big_json.start()
        try:
            st_big, rep_big = bridge_mod._ping_warm_socket_info(big_json_sock, timeout_s=2.0)
            assert st_big == "busy" and rep_big is None
        finally:
            t_big_json.join(timeout=3.0)

        # 7b. Streaming no-newline peer sends 80 KiB then holds conn open on stop_evt -> returns
        #     ("busy", None) in < 1.0s (without the cap, client blocks until the 2.0s socket timeout).
        stream_sock = short_root / "stream-n5.sock"
        stream_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stream_srv.bind(str(stream_sock))
        os.chmod(stream_sock, 0o600)
        stream_srv.listen(1)
        stream_srv.settimeout(3.0)
        stream_stop = threading.Event()

        def _stream_then_hold() -> None:
            try:
                conn, _ = stream_srv.accept()
                with conn:
                    conn.settimeout(1.0)
                    try:
                        conn.recv(1024)
                    except OSError:
                        pass
                    chunk = b"A" * 8192
                    for _ in range(10):  # 80 KiB, zero newlines
                        try:
                            conn.sendall(chunk)
                        except OSError:
                            break
                    stream_stop.wait(timeout=3.0)
            except OSError:
                pass
            finally:
                stream_srv.close()

        t_stream = threading.Thread(target=_stream_then_hold, daemon=True)
        t_stream.start()
        try:
            t_p0 = time.monotonic()
            st_n5, rep_n5 = bridge_mod._ping_warm_socket_info(stream_sock, timeout_s=2.0)
            elapsed_n5 = time.monotonic() - t_p0
            assert st_n5 == "busy" and rep_n5 is None
            assert elapsed_n5 < 1.0
        finally:
            stream_stop.set()
            t_stream.join(timeout=3.0)

    # ── 3. R15-S2: _extract_spawned_child_ids source-position ordering & prose placeholder filtering ──
    st_s2 = tmp_path / "st-r15-s2"
    root_s2 = "c15s2000-0000-4000-8000-000000000000"
    real_uuid_1 = "11111111-2222-3333-4444-555555555555"
    mixed_text_first = (
        f"Spawned conversation id: {real_uuid_1}\n"
        'Debug metadata: {"session_id": "test-abc"}'
    )
    assert bridge_mod._extract_spawned_child_ids(mixed_text_first, exclude_id=root_s2) == [
        real_uuid_1,
    ]
    record_spawned_children(
        st_s2,
        root_session_id=root_s2,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-1"}],
        result_text=mixed_text_first,
        project_dir=str(repo_b1),
    )
    roles_s2_a = json.loads(roles_state_path(st_s2).read_text(encoding="utf-8"))
    assert roles_s2_a["sessions"][real_uuid_1]["agentType"] == "pact-backend-coder"
    assert roles_s2_a["sessions"][real_uuid_1]["agentName"] == "coder-1"
    assert "test-abc" not in roles_s2_a["sessions"]

    # 2-subagent batch with prose placeholders ("none", "null", "unknown", "n/a") before two real UUIDs
    # Verified cleanly for BOTH 2-line spawn-envelope batches AND 2-line NDJSON batches (R15-S2 / R23-C-N1).
    batch_u1 = "aaaaaaaa-1111-4111-8111-000000000001"
    batch_u2 = "bbbbbbbb-2222-4222-8222-000000000002"
    placeholder_header = (
        "Prior session_id: none; fallback conversation_id: null; "
        "session_id=unknown; session_id: n/a; session_id: pending\n"
    )
    batch_env_text = (
        placeholder_header
        + f"Spawned conversation id: {batch_u1}\n"
        + f"Spawned conversation id: {batch_u2}\n"
    )
    batch_ndjson_text = (
        placeholder_header
        + f'{{"conversationId": "{batch_u1}"}}\n'
        + f'{{"conversationId": "{batch_u2}"}}\n'
    )
    for label_b, sample_b in (("env", batch_env_text), ("ndjson", batch_ndjson_text)):
        st_s2_b = tmp_path / f"st-r15-s2-batch-{label_b}"
        assert bridge_mod._extract_spawned_child_ids(sample_b, exclude_id=root_s2) == [
            batch_u1,
            batch_u2,
        ]
        record_spawned_children(
            st_s2_b,
            root_session_id=root_s2,
            child_specs=[
                {"TypeName": "pact-architect", "Name": "arch-1"},
                {"TypeName": "pact-test-engineer", "Name": "tester-1"},
            ],
            result_text=sample_b,
            project_dir=str(repo_b1),
        )
        roles_s2_b = json.loads(roles_state_path(st_s2_b).read_text(encoding="utf-8"))
        # S5 Option A: unnamed heterogeneous multi-spec results pin safely as unresolved non-lead
        # teammates (never guessing by array index) while filtering all prose placeholders.
        for uid_b in (batch_u1, batch_u2):
            assert roles_s2_b["sessions"][uid_b]["role"] == "teammate"
            assert roles_s2_b["sessions"][uid_b]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
            assert roles_s2_b["sessions"][uid_b]["agentName"] is None
            assert roles_s2_b["sessions"][uid_b]["resolved"] is False
        for ph in ("none", "null", "unknown", "pending"):
            assert ph not in roles_s2_b["sessions"]

    # ── 4. R15-S3: PACT_ANTIGRAVITY_WARM=1 overrides warm_worker=False (and =0 overrides True) ──
    with monkeypatch.context() as mp_warm:
        mp_warm.setenv(WARM_ENV_VAR, "1")
        assert bridge_mod._auto_spawn_enabled(BridgeConfig(warm_worker=False)) is True
        mp_warm.setenv(WARM_ENV_VAR, "true")
        assert bridge_mod._auto_spawn_enabled(BridgeConfig(warm_worker=False)) is True
        mp_warm.setenv(WARM_ENV_VAR, "0")
        assert bridge_mod._auto_spawn_enabled(BridgeConfig(warm_worker=True)) is False
        mp_warm.delenv(WARM_ENV_VAR, raising=False)
        assert bridge_mod._auto_spawn_enabled(BridgeConfig(warm_worker=False)) is False
        assert bridge_mod._auto_spawn_enabled(BridgeConfig(warm_worker=True)) is True

    # ── 5. R15-N1: _stderr_log sanitizes ANSI/CR/LF/bidi, redacts secrets, and bounds to <= 1024 chars ──
    err_n1 = io.StringIO()
    raw_secret = "sk-live1234567890abcdef123456"
    noisy_msg = (
        f"\x1b[31mERROR\x1b[0m\r\nforged-line\u202e token={raw_secret} "
        + ("Z" * 6000)
    )
    bridge_mod._stderr_log(err_n1, noisy_msg)
    out_lines_n1 = err_n1.getvalue().splitlines()
    assert len(out_lines_n1) == 1
    line_n1 = out_lines_n1[0]
    assert "\x1b[" not in line_n1
    assert "\r" not in line_n1
    assert "\u202e" not in line_n1
    assert raw_secret not in line_n1
    assert "[REDACTED]" in line_n1
    assert len(line_n1) <= 1024

    # ── 6. R15-N2: Enforced PreToolUse state-root resolution error logs diagnostic to stderr BEFORE denying ──
    err_n2 = io.StringIO()
    with monkeypatch.context() as mp_n2:
        mp_n2.setattr(
            bridge_mod,
            "_resolve_state_root",
            lambda _cfg: (_ for _ in ()).throw(RuntimeError("state root disk error")),
        )
        res_n2 = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                toolCall={
                    "id": "t_r15_n2",
                    "name": "run_command",
                    "args": {"CommandLine": "echo ok"},
                },
            ),
            BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                warm_worker=False,
            ),
            stderr=err_n2,
        )
    assert res_n2["decision"] == "deny"
    assert "state root disk error" in res_n2["reason"]
    assert "pact-antigravity: state root error: state root disk error" in err_n2.getvalue()


# ─── Cycle 16 Track 1 Regressions (R16-B1, R16-S2, R16-S3, R16-N2) ───────────


def test_cycle16_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R16-B1 (end-to-end 0o755 auto-tighten vs existing-socket deny), R16-S2 (warm.serve non-socket/foreign/var-run), R16-S3 (custom-named secretary drain), R16-N2 (text-regex ID shape filter)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.mcp.board as board_mod
    from pact_harness.runtime.warm import serve as warm_serve

    # ── 1. R16-B1: End-to-end handle_hook_payload() tightening vs fail-closed guards ──
    with tempfile.TemporaryDirectory(prefix="pact-c16-b1-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_copy = short_root / "plugin"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")
        repo_b1 = short_root / "repo"
        _init_git_repo(repo_b1)
        sample_file = repo_b1 / "notes.txt"
        sample_file.write_text("hello\n", encoding="utf-8")

        read_frame = _base_frame(
            "PreToolUse",
            conversationId="c1600001-1111-4111-8111-000000000001",
            rootConversationId="c1600001-1111-4111-8111-000000000001",
            agentType="pact-orchestrator",
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
            toolCall={
                "id": "t_c16_read",
                "name": "read_file",
                "args": {"Path": str(sample_file)},
            },
        )

        # Missing parent dir returns False cleanly
        assert (
            _validate_warm_socket(
                short_root / "no-such-dir" / "ag.sock",
                allow_missing_permissive_owned_parent=True,
            )
            is False
        )

        # (a) Pre-existing owned 0o755 <state_root>/pact-harness (no socket yet) + handle_hook_payload(PreToolUse, read_file)
        st_default_755 = short_root / "st-def"
        harness_dir_755 = st_default_755 / "pact-harness"
        harness_dir_755.mkdir(parents=True)
        os.chmod(harness_dir_755, 0o755)
        expected_def_sock = default_antigravity_socket_path(st_default_755, plugin_copy)
        cfg_def = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=st_default_755,
            python=sys.executable,
            warm_worker=True,
        )
        try:
            with monkeypatch.context() as mp:
                mp.setenv(WARM_ENV_VAR, "1")
                res_def = handle_hook_payload(read_frame, cfg_def)
            assert res_def == {"decision": "allow"}
            assert stat.S_IMODE(harness_dir_755.stat().st_mode) == 0o700
            assert expected_def_sock.exists()
        finally:
            _stop_worker_from_identity(expected_def_sock)

        # (b) Custom warmSocket in dedicated 0o755 pact-harness dir (no socket yet): BOTH PreToolUse AND SessionStart tighten to 0o700
        custom_755_pre = short_root / "c755-pre" / "pact-harness"
        custom_755_pre.mkdir(parents=True, mode=0o700)
        os.chmod(custom_755_pre, 0o755)
        custom_sock_pre = custom_755_pre / "ag.sock"
        cfg_custom_pre = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-cpre",
            python=sys.executable,
            warm_socket=custom_sock_pre,
            warm_worker=True,
        )
        try:
            with monkeypatch.context() as mp:
                mp.setenv(WARM_ENV_VAR, "1")
                res_cpre = handle_hook_payload(read_frame, cfg_custom_pre)
            assert res_cpre == {"decision": "allow"}
            assert stat.S_IMODE(custom_755_pre.stat().st_mode) == 0o700
            assert custom_sock_pre.exists()
        finally:
            _stop_worker_from_identity(custom_sock_pre)

        custom_755_ss = short_root / "c755-ss" / "pact-harness"
        custom_755_ss.mkdir(parents=True, mode=0o700)
        os.chmod(custom_755_ss, 0o755)
        custom_sock_ss = custom_755_ss / "ag.sock"
        cfg_custom_ss = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-css",
            python=sys.executable,
            warm_socket=custom_sock_ss,
            warm_worker=True,
        )
        ss_frame = _base_frame(
            "SessionStart",
            conversationId="c1600002-1111-4111-8111-000000000002",
            rootConversationId="c1600002-1111-4111-8111-000000000002",
            agentType="pact-orchestrator",
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
        )
        try:
            with monkeypatch.context() as mp:
                mp.setenv(WARM_ENV_VAR, "1")
                res_css = handle_hook_payload(ss_frame, cfg_custom_ss)
            assert isinstance(res_css, dict)
            assert stat.S_IMODE(custom_755_ss.stat().st_mode) == 0o700
            assert custom_sock_ss.exists()
        finally:
            _stop_worker_from_identity(custom_sock_ss)

        # (c) Pre-existing socket, regular file, OR dangling symlink inside owned 0o755/0o777 dir STILL fails closed!
        for mode_label, dir_mode in (("755", 0o755), ("777", 0o777)):
            exist_dir = short_root / f"ex-{mode_label}"
            exist_dir.mkdir(mode=0o700)
            exist_sock = exist_dir / "pre.sock"
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.bind(str(exist_sock))
            os.chmod(exist_sock, 0o600)
            s.close()
            reg_entry = exist_dir / "reg.sock"
            reg_entry.write_text("not-a-sock", encoding="utf-8")
            dangling_entry = exist_dir / "dangling.sock"
            dangling_entry.symlink_to(exist_dir / "does-not-exist-target")
            os.chmod(exist_dir, dir_mode)
            try:
                for path_item in (exist_sock, reg_entry, dangling_entry):
                    with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                        _validate_warm_socket(
                            path_item, allow_missing_permissive_owned_parent=True
                        )
                cfg_ex = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_copy,
                    state_root=short_root / f"st-ex-{mode_label}",
                    python=sys.executable,
                    warm_socket=exist_sock,
                    warm_worker=True,
                )
                with monkeypatch.context() as mp:
                    mp.setenv(WARM_ENV_VAR, "1")
                    res_ex = handle_hook_payload(read_frame, cfg_ex)
                assert res_ex["decision"] == "deny"
                assert "overly permissive" in res_ex["reason"]
                assert stat.S_IMODE(exist_dir.stat().st_mode) == dir_mode
            finally:
                os.chmod(exist_dir, 0o700)

        # (d) Owned 0o755 dir with warmWorker=False, /tmp sticky parent, and symlink parent STILL fail closed!
        cold_755 = short_root / "cold-755"
        cold_755.mkdir(mode=0o700)
        os.chmod(cold_755, 0o755)
        try:
            cfg_cold_755 = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_copy,
                state_root=short_root / "st-cold755",
                python=sys.executable,
                warm_socket=cold_755 / "missing.sock",
                warm_worker=False,
            )
            res_cold_755 = handle_hook_payload(read_frame, cfg_cold_755)
            assert res_cold_755["decision"] == "deny"
            assert "overly permissive" in res_cold_755["reason"]
        finally:
            os.chmod(cold_755, 0o700)

        real_ok = short_root / "real-sym-tgt"
        real_ok.mkdir(mode=0o700)
        sym_p = short_root / "sym-p-c16"
        sym_p.symlink_to(real_ok)
        cfg_bad_tmp = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-bad",
            python=sys.executable,
            warm_socket=Path("/tmp/pact-c16-missing-in-tmp.sock"),
            warm_worker=True,
        )
        with monkeypatch.context() as mp:
            mp.setenv(WARM_ENV_VAR, "1")
            res_bad = handle_hook_payload(read_frame, cfg_bad_tmp)
        assert res_bad["decision"] == "deny"
        # R46-C-S1: symlinked warm_socket parent fails fast at BridgeConfig AND in _validate_warm_socket
        with pytest.raises(ValueError, match="symlink"):
            BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_copy,
                state_root=short_root / "st-bad-sym",
                python=sys.executable,
                warm_socket=sym_p / "missing.sock",
                warm_worker=True,
            )
        with pytest.raises(UnsafeStatePathError):
            _validate_warm_socket(
                sym_p / "missing.sock", allow_missing_permissive_owned_parent=True
            )

        # ── 2. R16-S2: warm.serve() preserves non-socket files, rejects foreign-owned socket, allows /var/run ancestor ──
        precious_dir = short_root / "precious-dir"
        precious_dir.mkdir(mode=0o700)
        precious = precious_dir / "precious.json"
        precious_bytes = b'{"important": "do-not-delete"}\n'
        precious.write_bytes(precious_bytes)
        with pytest.raises(PermissionError, match="non-socket"):
            warm_serve(precious, plugin_copy, idle_timeout_s=0.2)
        assert precious.is_file() and precious.read_bytes() == precious_bytes

        # Foreign-owned existing socket at destination is refused without unlinking
        foreign_sock = precious_dir / "foreign-dest.sock"
        fs = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        fs.bind(str(foreign_sock))
        os.chmod(foreign_sock, 0o600)
        fs.close()
        orig_os_stat = os.stat

        class _ForeignUidStat:
            def __init__(self, real_st: os.stat_result) -> None:
                self._real = real_st
                self.st_uid = os.getuid() + 1

            def __getattr__(self, item: str) -> Any:
                return getattr(self._real, item)

        def _fake_foreign_sock_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
            st = orig_os_stat(path, *args, **kwargs)
            if path == foreign_sock.name and "dir_fd" in kwargs:
                return _ForeignUidStat(st)
            return st

        with monkeypatch.context() as mp_fs:
            mp_fs.setattr(os, "stat", _fake_foreign_sock_stat)
            with pytest.raises(PermissionError, match="owned by uid"):
                warm_serve(foreign_sock, plugin_copy, idle_timeout_s=0.2)
        assert foreign_sock.exists()

        # /var/run is accepted as an OS root symlink ancestor (never rejected as symlinked warm socket parent)
        if Path("/var/run").is_symlink() and os.getuid() != 0:
            with pytest.raises(PermissionError) as exc_info:
                warm_serve(
                    Path("/var/run/pact-r16-nonexistent-subdir/ag.sock"),
                    plugin_copy,
                    idle_timeout_s=0.2,
                )
            assert "refusing symlinked warm socket parent" not in str(exc_info.value)

    # ── 3. R16-S3: Custom-named pact-secretary ("scribe") receives MCP board messages cleanly ──
    st_s3 = tmp_path / "st-r16-s3"
    repo_s3 = tmp_path / "repo-r16-s3"
    _init_git_repo(repo_s3)
    root_s3 = "c1653000-1111-4111-8111-000000000001"
    scribe_cid = "c1653001-2222-4222-8222-000000000002"
    role_sec_cid = "c1653002-3333-4333-8333-000000000003"
    team_s3 = team_name_for_session(root_s3)

    board_s3 = board_mod.Board(st_s3, namespace="antigravity")
    created_s3 = board_s3.create_team(repo_s3, root_s3, team_s3)
    lead_s3 = {
        "project_dir": str(repo_s3),
        "session_id": root_s3,
        "team": team_s3,
        "actor": {"role": "lead", "name": "team-lead", "token": created_s3["token"]},
    }
    scribe_added = board_s3.add_member(lead_s3, "scribe", "pact-secretary")
    scribe_ctx = {
        "project_dir": str(repo_s3),
        "session_id": root_s3,
        "team": team_s3,
        "actor": {"role": "teammate", "name": "scribe", "token": scribe_added["token"]},
    }
    board_s3.send_message(lead_s3, to="scribe", message="Harvest handoff now")

    cfg_s3 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        state_root=st_s3,
        warm_worker=False,
    )
    noop_eval = lambda _ev: []  # noqa: E731

    # (a) Explicit Name="scribe" spawn -> preserved in antigravity-roles.json -> PreInvocation drains & acks
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_s3,
            rootConversationId=root_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
            result=f'{{"conversationId": "{scribe_cid}"}}',
            toolCall={
                "id": "t_r16_scribe_spawn",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact-secretary",
                    "Name": "scribe",
                    "Prompt": "Harvest handoffs",
                },
            },
        ),
        cfg_s3,
        evaluator=noop_eval,
    )
    roles_s3 = json.loads(roles_state_path(st_s3).read_text(encoding="utf-8"))
    assert roles_s3["sessions"][scribe_cid]["agentType"] == "pact-secretary"
    assert roles_s3["sessions"][scribe_cid]["agentName"] == "scribe"

    out_scribe, ack_scribe = bridge_mod._handle_hook_with_ack(
        _base_frame(
            "PreInvocation",
            conversationId=scribe_cid,
            rootConversationId=root_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
            invocationNum=1,
        ),
        cfg_s3,
        evaluator=noop_eval,
    )
    assert "Harvest handoff now" in json.dumps(out_scribe)
    assert ack_scribe is not None
    ack_scribe()
    assert board_s3.list_messages(scribe_ctx, unread_only=True).get("messages", []) == []

    # (b) Role-only spawn ("Role": "Session Secretary") still falls back to unique board secretary "scribe"
    board_s3.send_message(lead_s3, to="scribe", message="Role fallback delivery")
    record_spawned_children(
        st_s3,
        root_session_id=root_s3,
        child_specs=[{"TypeName": "pact-secretary", "Role": "Session Secretary"}],
        result_text=f'{{"conversationId": "{role_sec_cid}"}}',
        project_dir=str(repo_s3),
    )
    roles_s3_after = json.loads(roles_state_path(st_s3).read_text(encoding="utf-8"))
    assert roles_s3_after["sessions"][role_sec_cid]["agentName"] == "secretary"
    out_role_sec, ack_role_sec = bridge_mod._handle_hook_with_ack(
        _base_frame(
            "PreInvocation",
            conversationId=role_sec_cid,
            rootConversationId=root_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
            invocationNum=1,
        ),
        cfg_s3,
        evaluator=noop_eval,
    )
    assert "Role fallback delivery" in json.dumps(out_role_sec)
    assert ack_role_sec is not None
    ack_role_sec()

    # (c) Multi-secretary board: explicit Name="scribe" stays unambiguous while Role-only fails closed on ambiguity
    chronicler_added = board_s3.add_member(lead_s3, "chronicler", "pact-secretary")
    assert isinstance(chronicler_added.get("token"), str) and chronicler_added["token"]
    board_s3.send_message(lead_s3, to="scribe", message="Direct to scribe only")
    board_s3.send_message(lead_s3, to="chronicler", message="Direct to chronicler only")

    err_amb = io.StringIO()
    out_amb, ack_amb = bridge_mod._handle_hook_with_ack(
        _base_frame(
            "PreInvocation",
            conversationId=role_sec_cid,
            rootConversationId=root_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
            invocationNum=1,
        ),
        cfg_s3,
        evaluator=noop_eval,
        stderr=err_amb,
    )
    assert out_amb == {} and ack_amb is None

    out_direct_scribe, ack_direct_scribe = bridge_mod._handle_hook_with_ack(
        _base_frame(
            "PreInvocation",
            conversationId=scribe_cid,
            rootConversationId=root_s3,
            cwd=str(repo_s3),
            workspacePaths=[str(repo_s3)],
            invocationNum=1,
        ),
        cfg_s3,
        evaluator=noop_eval,
    )
    assert "Direct to scribe only" in json.dumps(out_direct_scribe)
    assert "Direct to chronicler only" not in json.dumps(out_direct_scribe)
    assert ack_direct_scribe is not None
    ack_direct_scribe()

    # ── 4. R16-N2: Text-regex child ID extractor rejects bare prose words like "omitted" ──
    # Verified cleanly for BOTH 2-line spawn-envelope batches AND 2-line NDJSON batches (R16-N2 / R23-C-N1).
    root_n2 = "c1692000-0000-4000-8000-000000000000"
    u1 = "aaaaaaaa-1111-4111-8111-000000000001"
    u2 = "bbbbbbbb-2222-4222-8222-000000000002"
    omitted_header = (
        "Prior session_id: omitted\n"
        "Fallback conversation_id: absent; session_id=inherited\n"
    )
    omitted_env_text = (
        omitted_header
        + f"Spawned conversation id: {u1}\n"
        + f"Spawned conversation id: {u2}"
    )
    omitted_ndjson_text = (
        omitted_header
        + f'{{"conversationId": "{u1}"}}\n'
        + f'{{"conversationId": "{u2}"}}'
    )
    for label_n2, sample_n2 in (("env", omitted_env_text), ("ndjson", omitted_ndjson_text)):
        st_n2 = tmp_path / f"st-r16-n2-{label_n2}"
        assert bridge_mod._extract_spawned_child_ids(sample_n2, exclude_id=root_n2) == [u1, u2]
        record_spawned_children(
            st_n2,
            root_session_id=root_n2,
            child_specs=[
                {"TypeName": "pact-architect", "Name": "arch-1"},
                {"TypeName": "pact-test-engineer", "Name": "tester-1"},
            ],
            result_text=sample_n2,
            project_dir=str(repo_s3),
        )
        roles_n2 = json.loads(roles_state_path(st_n2).read_text(encoding="utf-8"))
        # S5 Option A: unnamed heterogeneous multi-spec results pin safely as unresolved non-lead
        # teammates while filtering all omitted/absent/inherited placeholders.
        for uid_n2 in (u1, u2):
            assert roles_n2["sessions"][uid_n2]["role"] == "teammate"
            assert roles_n2["sessions"][uid_n2]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
            assert roles_n2["sessions"][uid_n2]["agentName"] is None
            assert roles_n2["sessions"][uid_n2]["resolved"] is False
        assert "omitted" not in roles_n2["sessions"]
        assert "absent" not in roles_n2["sessions"]
        assert "inherited" not in roles_n2["sessions"]
    # Structured JSON IDs (even alphabetic) remain accepted
    assert bridge_mod._extract_spawned_child_ids('{"conversationId": "childalpha"}') == ["childalpha"]


# ─── Cycle 17 Track 1 Regressions (R17-S1) ───────────────────────────────────


def test_cycle17_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R17-S1: CLAUDE.md simulation allows mount-level symlinks (cwd/project_dir/$HOME ~/.claude) while hard-denying any symlink inside workspace/home or via '..' escape."""
    real_mount = tmp_path / "real-mount"
    real_repo = real_mount / "repo"
    real_pkg = real_repo / "packages" / "api"
    real_pkg.mkdir(parents=True)
    _init_git_repo(real_repo)
    real_claude_dir = real_repo / ".claude"
    real_claude_dir.mkdir()
    real_claude_md = real_claude_dir / "CLAUDE.md"
    real_claude_md.write_text("# Pins\n- Pin 1\n- Pin 2\n", encoding="utf-8")

    mount_link = tmp_path / "mount-link"
    mount_link.symlink_to(real_mount)

    st_r17 = tmp_path / "st-r17"
    cfg_r17 = BridgeConfig(
        mode="shadow",
        enforce_gates=("pin_caps_gate",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_r17,
        python=sys.executable,
        warm_worker=False,
    )
    noop_eval = lambda _ev: []  # noqa: E731

    def _run_append_and_edit(
        *,
        cwd: str,
        workspace_paths: list[str],
        target_path: str,
        use_real_eval: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        append_frame = _base_frame(
            "PreToolUse",
            conversationId="c1700001-1111-4111-8111-000000000001",
            rootConversationId="c1700001-1111-4111-8111-000000000001",
            agentType="pact-orchestrator",
            cwd=cwd,
            workspacePaths=workspace_paths,
            toolCall={
                "id": "t_r17_append",
                "name": "write_file",
                "args": {
                    "Path": target_path,
                    "Content": "- Pin 3\n",
                    "Append": True,
                },
            },
        )
        edit_frame = _base_frame(
            "PreToolUse",
            conversationId="c1700001-1111-4111-8111-000000000001",
            rootConversationId="c1700001-1111-4111-8111-000000000001",
            agentType="pact-orchestrator",
            cwd=cwd,
            workspacePaths=workspace_paths,
            toolCall={
                "id": "t_r17_edit",
                "name": "edit_file",
                "args": {
                    "Path": target_path,
                    "Edits": [
                        {"Target": "- Pin 1", "Replacement": "- Pin 1 (v2)"},
                        {"Target": "- Pin 2", "Replacement": "- Pin 2 (v2)"},
                    ],
                },
            },
        )
        ev_fn = None if use_real_eval else noop_eval
        return (
            handle_hook_payload(append_frame, cfg_r17, evaluator=ev_fn),
            handle_hook_payload(edit_frame, cfg_r17, evaluator=ev_fn),
        )

    # (a) Symlinked mount + subdirectory cwd while editing <mount_link>/repo/.claude/CLAUDE.md
    mount_repo = mount_link / "repo"
    mount_pkg = mount_repo / "packages" / "api"
    mount_claude = mount_repo / ".claude" / "CLAUDE.md"
    res_a_app, res_a_edit = _run_append_and_edit(
        cwd=str(mount_pkg),
        workspace_paths=[str(mount_repo)],
        target_path=str(mount_claude),
        use_real_eval=True,
    )
    assert res_a_app == {"decision": "allow"}
    assert res_a_edit == {"decision": "allow"}
    # Confirm full simulation genuinely happened (not silently skipped)
    sim_a = normalize_events(
        _base_frame(
            "PreToolUse",
            cwd=str(mount_pkg),
            workspacePaths=[str(mount_repo)],
            toolCall={
                "id": "t_r17_sim_a",
                "name": "write_file",
                "args": {"Path": str(mount_claude), "Content": "- Pin 3\n", "Append": True},
            },
        ),
        default_role="lead",
    )
    assert sim_a[0].tool is not None
    assert "- Pin 1\n- Pin 2\n- Pin 3\n" in sim_a[0].tool.input["content"]

    # (b1) Canonical cwd/workspacePaths vs unconfigured user-owned symlinked-mount Path (R32-S2):
    # A user-owned external symlink NOT configured as a raw root prefix must DENY, while a
    # root-owned trusted OS mount symlink (e.g. /var -> /private/var or /home -> /var/home) ALLOWS.
    from pact_harness.adapters import antigravity as ag_r32

    res_b1_app, res_b1_edit = _run_append_and_edit(
        cwd=str(real_repo),
        workspace_paths=[str(real_repo)],
        target_path=str(mount_claude),
    )
    assert res_b1_app["decision"] == "deny" and "symlinked CLAUDE.md" in res_b1_app["reason"]
    assert res_b1_edit["decision"] == "deny" and "symlinked CLAUDE.md" in res_b1_edit["reason"]
    assert ag_r32._is_trusted_os_mount_symlink(mount_link) is False

    # Same canonical cwd vs mount_claude ALLOWS when mount_link is a trusted root-owned OS mount symlink
    with monkeypatch.context() as mp_os_mount:
        mp_os_mount.setattr(
            ag_r32,
            "_is_trusted_os_mount_symlink",
            lambda p: p == mount_link,
        )
        res_b1_os_app, res_b1_os_edit = _run_append_and_edit(
            cwd=str(real_repo),
            workspace_paths=[str(real_repo)],
            target_path=str(mount_claude),
        )
        assert res_b1_os_app == {"decision": "allow"}
        assert res_b1_os_edit == {"decision": "allow"}

    # R32-S2 explicit negative controls: /tmp/.../evil-alias -> repo & /tmp/.../home-alias -> $HOME
    evil_repo_alias = tmp_path / "evil-alias"
    evil_repo_alias.symlink_to(real_repo)
    assert (
        ag_r32._has_symlink_ancestor(
            evil_repo_alias / ".claude" / "CLAUDE.md",
            str(real_repo),
            extra_base_dirs=(str(real_repo),),
        )
        is True
    )
    res_evil_app, res_evil_edit = _run_append_and_edit(
        cwd=str(real_repo),
        workspace_paths=[str(real_repo)],
        target_path=str(evil_repo_alias / ".claude" / "CLAUDE.md"),
    )
    assert res_evil_app["decision"] == "deny" and "symlinked CLAUDE.md" in res_evil_app["reason"]
    assert res_evil_edit["decision"] == "deny" and "symlinked CLAUDE.md" in res_evil_edit["reason"]

    # (b2) Symlinked-mount cwd/workspacePaths vs canonical Path (vice versa)
    res_b2_app, res_b2_edit = _run_append_and_edit(
        cwd=str(mount_repo),
        workspace_paths=[str(mount_repo)],
        target_path=str(real_claude_md),
    )
    assert res_b2_app == {"decision": "allow"}
    assert res_b2_edit == {"decision": "allow"}

    # (c) Symlinked $HOME mount for ~/.claude/CLAUDE.md (expanded, tilde, and canonical)
    real_homes = tmp_path / "real-homes"
    real_alice = real_homes / "alice"
    (real_alice / ".claude").mkdir(parents=True)
    alice_claude = real_alice / ".claude" / "CLAUDE.md"
    alice_claude.write_text("# User Pins\n- Pin 1\n- Pin 2\n", encoding="utf-8")
    (real_alice / "other-sub").mkdir()
    (real_alice / "other-sub" / "CLAUDE.md").write_text("# Other\n- Pin 1\n- Pin 2\n", encoding="utf-8")
    sym_homes = tmp_path / "sym-homes"
    sym_homes.symlink_to(real_homes)
    sym_alice = sym_homes / "alice"

    unrelated_repo = tmp_path / "unrelated-repo"
    unrelated_repo.mkdir()

    with monkeypatch.context() as mp_home:
        mp_home.setenv("HOME", str(sym_alice))
        for home_target in (
            str(sym_alice / ".claude" / "CLAUDE.md"),
            "~/.claude/CLAUDE.md",
            str(alice_claude),
        ):
            r_app, r_ed = _run_append_and_edit(
                cwd=str(unrelated_repo),
                workspace_paths=[str(unrelated_repo)],
                target_path=home_target,
            )
            assert r_app == {"decision": "allow"}, home_target
            assert r_ed == {"decision": "allow"}, home_target

        # Negative: external user-owned alias pointing to $HOME (R32-S2) MUST DENY!
        home_alias = tmp_path / "home-alias"
        home_alias.symlink_to(real_alice)
        assert (
            ag_r32._has_symlink_ancestor(
                home_alias / ".claude" / "CLAUDE.md",
                str(unrelated_repo),
                extra_base_dirs=(str(unrelated_repo),),
            )
            is True
        )
        r_halias_app, r_halias_ed = _run_append_and_edit(
            cwd=str(unrelated_repo),
            workspace_paths=[str(unrelated_repo)],
            target_path=str(home_alias / ".claude" / "CLAUDE.md"),
        )
        assert r_halias_app["decision"] == "deny" and "symlinked CLAUDE.md" in r_halias_app["reason"]
        assert r_halias_ed["decision"] == "deny" and "symlinked CLAUDE.md" in r_halias_ed["reason"]

        # Negative: non-.claude path under symlinked $HOME (outside workspace) is NOT exempt!
        r_non_claude_app, r_non_claude_ed = _run_append_and_edit(
            cwd=str(unrelated_repo),
            workspace_paths=[str(unrelated_repo)],
            target_path=str(sym_alice / "other-sub" / "CLAUDE.md"),
        )
        assert r_non_claude_app["decision"] == "deny"
        assert "symlinked CLAUDE.md" in r_non_claude_app["reason"]
        assert r_non_claude_ed["decision"] == "deny"
        assert "symlinked CLAUDE.md" in r_non_claude_ed["reason"]

        # Negative: symlinked ~/.claude/CLAUDE.md leaf under symlinked $HOME STILL denies!
        outside_target = tmp_path / "outside-secret.md"
        outside_target.write_text("# Outside\n- Pin 1\n- Pin 2\n", encoding="utf-8")
        alice_claude.unlink()
        alice_claude.symlink_to(outside_target)
        r_leaf_app, r_leaf_ed = _run_append_and_edit(
            cwd=str(unrelated_repo),
            workspace_paths=[str(unrelated_repo)],
            target_path=str(sym_alice / ".claude" / "CLAUDE.md"),
        )
        assert r_leaf_app["decision"] == "deny" and "symlinked CLAUDE.md" in r_leaf_app["reason"]
        assert r_leaf_ed["decision"] == "deny" and "symlinked CLAUDE.md" in r_leaf_ed["reason"]

        # Negative: symlinked ~/.claude directory itself under symlinked $HOME STILL denies!
        alice_claude.unlink()
        (real_alice / ".claude").rmdir()
        outside_dir = tmp_path / "outside-home-claude"
        outside_dir.mkdir()
        (outside_dir / "CLAUDE.md").write_text("# Escaped\n- Pin 1\n- Pin 2\n", encoding="utf-8")
        (real_alice / ".claude").symlink_to(outside_dir)
        r_hdir_app, r_hdir_ed = _run_append_and_edit(
            cwd=str(unrelated_repo),
            workspace_paths=[str(unrelated_repo)],
            target_path=str(sym_alice / ".claude" / "CLAUDE.md"),
        )
        assert r_hdir_app["decision"] == "deny" and "symlinked CLAUDE.md" in r_hdir_app["reason"]
        assert r_hdir_ed["decision"] == "deny" and "symlinked CLAUDE.md" in r_hdir_ed["reason"]

    # (d) Negative security controls: symlinks INSIDE symlinked-mount workspace & '..' escapes STILL hard-deny!
    outside_ws_dir = tmp_path / "outside-ws"
    outside_ws_dir.mkdir()
    outside_ws_md = outside_ws_dir / "CLAUDE.md"
    outside_ws_md.write_text("# Escaped\n- Pin 1\n- Pin 2\n", encoding="utf-8")

    # (d1) Symlinked subdir inside workspace
    (real_repo / "sub-link").symlink_to(outside_ws_dir)
    # (d2) Self-referential symlink loop inside workspace (repo/loop -> real_repo)
    (real_repo / "loop").symlink_to(real_repo)
    # (d3) Symlinked CLAUDE.md leaf inside workspace
    (real_repo / "leaf-dir").mkdir()
    (real_repo / "leaf-dir" / "CLAUDE.md").symlink_to(outside_ws_md)
    # (d4) Symlinked .claude dir in a sibling repo under the same symlinked mount
    bad_claude_repo = real_mount / "bad-claude-repo"
    bad_claude_repo.mkdir()
    (bad_claude_repo / ".claude").symlink_to(outside_ws_dir)

    denied_cases: list[tuple[str, str, list[str], str]] = [
        (
            "subdir_symlink",
            str(mount_repo),
            [str(mount_repo)],
            str(mount_repo / "sub-link" / "CLAUDE.md"),
        ),
        (
            "subdir_symlink_as_cwd",
            str(mount_repo / "sub-link"),
            [str(mount_repo)],
            str(mount_repo / "sub-link" / "CLAUDE.md"),
        ),
        (
            "self_loop_inside_workspace",
            str(mount_repo),
            [str(mount_repo)],
            str(mount_repo / "loop" / ".claude" / "CLAUDE.md"),
        ),
        (
            "leaf_symlink_inside_workspace",
            str(mount_repo),
            [str(mount_repo)],
            str(mount_repo / "leaf-dir" / "CLAUDE.md"),
        ),
        (
            "dot_claude_symlink_inside_workspace",
            str(mount_link / "bad-claude-repo"),
            [str(mount_link / "bad-claude-repo")],
            str(mount_link / "bad-claude-repo" / ".claude" / "CLAUDE.md"),
        ),
        (
            "dotdot_escape_from_symlinked_mount",
            str(mount_pkg),
            [str(mount_repo)],
            f"{mount_repo}/packages/../../outside-ws/CLAUDE.md",
        ),
        (
            "dotdot_smuggle_through_subdir_symlink",
            str(mount_repo),
            [str(mount_repo)],
            f"{mount_repo}/sub-link/../repo/.claude/CLAUDE.md",
        ),
    ]
    for label, case_cwd, case_ws, case_target in denied_cases:
        d_app, d_ed = _run_append_and_edit(
            cwd=case_cwd,
            workspace_paths=case_ws,
            target_path=case_target,
        )
        assert d_app["decision"] == "deny", (label, d_app)
        assert "symlinked CLAUDE.md" in d_app["reason"], (label, d_app)
        assert d_ed["decision"] == "deny", (label, d_ed)
        assert "symlinked CLAUDE.md" in d_ed["reason"], (label, d_ed)


# ─── Cycle 18 Track 1 Regressions (R18-B1, R18-S1, R18-N2) ───────────────────


def test_cycle18_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18-B1 (_ensure_warm_worker lock-ordered pre-fchmod refusal), R18-S1 (warm.serve pre-fchmod refusal), R18-N2 (Bearer/sk_test_/2-seg JWT redaction)."""
    import contextlib
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    from pact_harness.runtime.warm import serve as warm_serve

    with tempfile.TemporaryDirectory(prefix="pact-c18-t1-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_copy = short_root / "plugin"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")
        repo_c18 = short_root / "repo"
        _init_git_repo(repo_c18)
        sample_file = repo_c18 / "notes.txt"
        sample_file.write_text("hello\n", encoding="utf-8")

        read_frame = _base_frame(
            "PreToolUse",
            conversationId="c1800001-1111-4111-8111-000000000001",
            rootConversationId="c1800001-1111-4111-8111-000000000001",
            agentType="pact-orchestrator",
            cwd=str(repo_c18),
            workspacePaths=[str(repo_c18)],
            toolCall={
                "id": "t_c18_read",
                "name": "read_file",
                "args": {"Path": str(sample_file)},
            },
        )

        # ── 1. R18-B1: _ensure_warm_worker & handle_hook_payload refuse existing entries in 0o777 dir WITHOUT fchmod ──
        perm_dir = short_root / "perm-777"
        perm_dir.mkdir(mode=0o700)
        sock_planted = perm_dir / "planted.sock"
        s_p = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_p.bind(str(sock_planted))
        os.chmod(sock_planted, 0o600)
        s_p.close()
        reg_planted = perm_dir / "regular.sock"
        reg_planted.write_text("keep-me", encoding="utf-8")
        sym_planted = perm_dir / "dangling.sock"
        sym_planted.symlink_to(perm_dir / "missing-target")
        os.chmod(perm_dir, 0o777)
        try:
            for label, target_sock in (
                ("socket", sock_planted),
                ("regular_file", reg_planted),
                ("dangling_symlink", sym_planted),
            ):
                st_b1 = short_root / f"st-b1-{label}"
                if label == "dangling_symlink":
                    # R46-C-S1: dangling symlink leaf fails fast at BridgeConfig AND in _ensure_warm_worker
                    with pytest.raises(ValueError, match="symlink"):
                        BridgeConfig(
                            mode="shadow",
                            enforce_gates=("git_commit_check",),
                            default_role="lead",
                            plugin_root=plugin_copy,
                            state_root=st_b1,
                            python=sys.executable,
                            warm_socket=target_sock,
                            warm_worker=True,
                        )
                    cfg_b1 = BridgeConfig(
                        mode="shadow",
                        enforce_gates=("git_commit_check",),
                        default_role="lead",
                        plugin_root=plugin_copy,
                        state_root=st_b1,
                        python=sys.executable,
                        warm_worker=True,
                    )
                    with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                        bridge_mod._ensure_warm_worker(
                            target_sock,
                            config=cfg_b1,
                            plugin_root=plugin_copy,
                            state_root=st_b1,
                        )
                    assert stat.S_IMODE(perm_dir.stat().st_mode) == 0o777, label
                    continue
                cfg_b1 = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_copy,
                    state_root=st_b1,
                    python=sys.executable,
                    warm_socket=target_sock,
                    warm_worker=True,
                )
                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    bridge_mod._ensure_warm_worker(
                        target_sock,
                        config=cfg_b1,
                        plugin_root=plugin_copy,
                        state_root=st_b1,
                    )
                assert stat.S_IMODE(perm_dir.stat().st_mode) == 0o777, label

                with monkeypatch.context() as mp:
                    mp.setenv(WARM_ENV_VAR, "1")
                    res = handle_hook_payload(read_frame, cfg_b1)
                assert res["decision"] == "deny", label
                assert "overly permissive" in res["reason"], label
                assert stat.S_IMODE(perm_dir.stat().st_mode) == 0o777, label
            assert reg_planted.read_text(encoding="utf-8") == "keep-me"
        finally:
            os.chmod(perm_dir, 0o700)

        # Default <state_root>/pact-harness pre-existing at 0o777 with planted socket also stays untouched!
        st_def_777 = short_root / "st-def-777"
        def_hdir = st_def_777 / "pact-harness"
        def_hdir.mkdir(parents=True)
        def_sock = default_antigravity_socket_path(st_def_777, plugin_copy)
        s_def = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_def.bind(str(def_sock))
        os.chmod(def_sock, 0o600)
        s_def.close()
        os.chmod(def_hdir, 0o777)
        try:
            cfg_def_777 = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_copy,
                state_root=st_def_777,
                python=sys.executable,
                warm_worker=True,
            )
            with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                bridge_mod._ensure_warm_worker(
                    def_sock,
                    config=cfg_def_777,
                    plugin_root=plugin_copy,
                    state_root=st_def_777,
                )
            assert stat.S_IMODE(def_hdir.stat().st_mode) == 0o777
        finally:
            os.chmod(def_hdir, 0o700)

        # Positive control + lock ordering: dedicated 0o755 pact-harness parent with missing socket acquires lock BEFORE fchmod(0o700) and spawns!
        ok_755_dir = short_root / "ok-755" / "pact-harness"
        ok_755_dir.mkdir(parents=True, mode=0o700)
        os.chmod(ok_755_dir, 0o755)
        ok_755_sock = ok_755_dir / "clean.sock"
        st_ok_755 = short_root / "st-ok-755"
        order_events: list[str] = []
        orig_lock = bridge_mod._exclusive_file_lock
        orig_fchmod = os.fchmod
        ok_755_ino = os.stat(ok_755_dir).st_ino

        @contextlib.contextmanager
        def _spy_lock(path: Path, **kw: Any) -> Any:
            order_events.append("lock_enter")
            with orig_lock(path, **kw):
                yield

        def _spy_fchmod(fd: int, mode: int) -> None:
            if os.fstat(fd).st_ino == ok_755_ino:
                order_events.append("fchmod_sock_parent")
            orig_fchmod(fd, mode)

        try:
            with monkeypatch.context() as mp_ord:
                mp_ord.setattr(bridge_mod, "_exclusive_file_lock", _spy_lock)
                mp_ord.setattr(os, "fchmod", _spy_fchmod)
                ok = bridge_mod._ensure_warm_worker(
                    ok_755_sock,
                    config=BridgeConfig(
                        plugin_root=plugin_copy,
                        state_root=st_ok_755,
                        python=sys.executable,
                        warm_worker=True,
                    ),
                    plugin_root=plugin_copy,
                    state_root=st_ok_755,
                    budget_s=8.0,
                )
            assert ok is True
            assert stat.S_IMODE(ok_755_dir.stat().st_mode) == 0o700
            assert "lock_enter" in order_events and "fchmod_sock_parent" in order_events
            assert order_events.index("lock_enter") < order_events.index("fchmod_sock_parent")
        finally:
            _stop_worker_from_identity(ok_755_sock)

        # ── 2. R18-S1: warm.serve() refuses existing destinations in 0o755 dir WITHOUT mutating dir mode ──
        serve_755 = short_root / "serve-755"
        serve_755.mkdir(mode=0o700)
        precious = serve_755 / "precious.json"
        precious_bytes = b'{"secret_plan": 42}\n'
        precious.write_bytes(precious_bytes)
        dangling_s1 = serve_755 / "dangling-s1.sock"
        dangling_s1.symlink_to(serve_755 / "no-such-file")
        same_uid_sock = serve_755 / "existing-same-uid.sock"
        s_same = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_same.bind(str(same_uid_sock))
        os.chmod(same_uid_sock, 0o600)
        s_same.close()
        foreign_s1_sock = serve_755 / "foreign-s1.sock"
        s_for = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_for.bind(str(foreign_s1_sock))
        os.chmod(foreign_s1_sock, 0o600)
        s_for.close()
        os.chmod(serve_755, 0o755)
        try:
            # (a) regular file precious.json
            with pytest.raises(PermissionError, match="non-socket"):
                warm_serve(precious, plugin_copy, idle_timeout_s=0.2)
            assert stat.S_IMODE(serve_755.stat().st_mode) == 0o755
            assert precious.is_file() and precious.read_bytes() == precious_bytes

            # (b) dangling symlink
            with pytest.raises(PermissionError, match="symlink"):
                warm_serve(dangling_s1, plugin_copy, idle_timeout_s=0.2)
            assert stat.S_IMODE(serve_755.stat().st_mode) == 0o755
            assert dangling_s1.is_symlink()

            # (c) foreign-owned socket
            orig_os_stat = os.stat

            class _ForeignUidS1:
                def __init__(self, real_st: os.stat_result) -> None:
                    self._real = real_st
                    self.st_uid = os.getuid() + 1

                def __getattr__(self, item: str) -> Any:
                    return getattr(self._real, item)

            def _fake_foreign_s1(path: Any, *args: Any, **kwargs: Any) -> Any:
                st = orig_os_stat(path, *args, **kwargs)
                if path == foreign_s1_sock.name and "dir_fd" in kwargs:
                    return _ForeignUidS1(st)
                return st

            with monkeypatch.context() as mp_for:
                mp_for.setattr(os, "stat", _fake_foreign_s1)
                with pytest.raises(PermissionError, match="owned by uid"):
                    warm_serve(foreign_s1_sock, plugin_copy, idle_timeout_s=0.2)
            assert stat.S_IMODE(serve_755.stat().st_mode) == 0o755
            assert foreign_s1_sock.exists()

            # (d) existing same-UID socket in 0o755 dir
            with pytest.raises(PermissionError, match="overly permissive"):
                warm_serve(same_uid_sock, plugin_copy, idle_timeout_s=0.2)
            assert stat.S_IMODE(serve_755.stat().st_mode) == 0o755
            assert same_uid_sock.exists()
        finally:
            os.chmod(serve_755, 0o700)

        # Arbitrary pre-existing 0o755 dir with missing socket is refused without fchmod (R18-S1),
        # while a dedicated pre-existing 0o755 pact-harness/ dir tightens to 0o700 cleanly
        serve_arb_755 = short_root / "serve-arb-755"
        serve_arb_755.mkdir(mode=0o700)
        os.chmod(serve_arb_755, 0o755)
        try:
            with pytest.raises(PermissionError, match="overly permissive"):
                warm_serve(serve_arb_755 / "fresh.sock", plugin_copy, idle_timeout_s=0.2)
            assert stat.S_IMODE(serve_arb_755.stat().st_mode) == 0o755
        finally:
            os.chmod(serve_arb_755, 0o700)

        serve_ok_755 = short_root / "st-serve-ok" / "pact-harness"
        serve_ok_755.mkdir(parents=True, mode=0o700)
        os.chmod(serve_ok_755, 0o755)
        t_s1_ok = threading.Thread(
            target=warm_serve,
            args=(serve_ok_755 / "fresh.sock", plugin_copy),
            kwargs={"idle_timeout_s": 0.25},
            daemon=True,
        )
        t_s1_ok.start()
        t_s1_ok.join(timeout=10.0)
        assert not t_s1_ok.is_alive()
        assert stat.S_IMODE(serve_ok_755.stat().st_mode) == 0o700

    # ── 3. R18-N2: 10-char Bearer, 14-char sk_test_/sk_live_, and 2-segment unsigned JWT redaction ──
    short_bearer = "Bearer abcdef1234"
    short_sk_test = "sk_test_1234567890abcd"
    short_sk_live = "sk_live_1234567890abcd"
    jwt_2seg = "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxMjM0NTY3ODkwIn0"
    jwt_2seg_dot = "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
    secret_blob = (
        f"leak {short_bearer} | {short_sk_test} | {short_sk_live} | "
        f"{jwt_2seg} | {jwt_2seg_dot}"
    )

    # (a) Bridge stderr diagnostic
    err_n2 = io.StringIO()
    bridge_mod._stderr_log(err_n2, secret_blob)
    logged_n2 = err_n2.getvalue()
    assert "[REDACTED]" in logged_n2
    for raw_tok in ("abcdef1234", short_sk_test, short_sk_live, "eyJhbGciOiJub25lIn0", "eyJzdWIiOiIxMjM0NTY3ODkwIn0"):
        assert raw_tok not in logged_n2, (raw_tok, logged_n2)

    # (b) Enforced PreToolUse deny reason
    st_n2 = tmp_path / "st-r18-n2"
    cfg_n2_deny = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        state_root=st_n2,
        warm_worker=False,
    )
    res_n2_deny = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r18_n2_d", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        ),
        cfg_n2_deny,
        evaluator=lambda _ev: [Directive.deny(secret_blob, rule="git_commit_check")],
    )
    assert res_n2_deny["decision"] == "deny"
    assert "[REDACTED]" in res_n2_deny["reason"]
    for raw_tok in ("abcdef1234", short_sk_test, short_sk_live, "eyJhbGciOiJub25lIn0", "eyJzdWIiOiIxMjM0NTY3ODkwIn0"):
        assert raw_tok not in res_n2_deny["reason"], (raw_tok, res_n2_deny["reason"])

    # (c) Shadow log redaction
    cfg_n2_shadow = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        default_role="lead",
        state_root=st_n2,
        warm_worker=False,
    )
    res_n2_sh = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r18_n2_s", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        ),
        cfg_n2_shadow,
        evaluator=lambda _ev: [Directive.deny(secret_blob, rule="wait_filler_gate")],
    )
    assert res_n2_sh == {"decision": "allow"}
    shadow_text = (st_n2 / "pact-harness" / "antigravity-shadow.jsonl").read_text(encoding="utf-8")
    assert "[REDACTED]" in shadow_text
    for raw_tok in ("abcdef1234", short_sk_test, short_sk_live, "eyJhbGciOiJub25lIn0", "eyJzdWIiOiIxMjM0NTY3ODkwIn0"):
        assert raw_tok not in shadow_text, (raw_tok, shadow_text)


# ─── Cycle 19 Track 1 Regressions (R19-B1 + R18-S1 remaining) ────────────────


def test_cycle19_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R19-B1 (symlinked mount warm worker + pre-import validation) & R18-S1 (never fchmod CWD/$HOME/arbitrary 0o755 dirs)."""
    import pact_harness.adapters.antigravity_bridge as bridge_mod
    import pact_harness.runtime.warm as warm_mod

    with tempfile.TemporaryDirectory(prefix="pact-c19-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_copy = short_root / "pl"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")

        real_mount = short_root / "rm"
        real_mount.mkdir(mode=0o700)
        mount_link = short_root / "ml"
        mount_link.symlink_to(real_mount)

        repo_c19 = real_mount / "repo"
        _init_git_repo(repo_c19)
        sample_file = repo_c19 / "notes.txt"
        sample_file.write_text("hello\n", encoding="utf-8")

        read_frame = _base_frame(
            "PreToolUse",
            conversationId="c1900001-1111-4111-8111-000000000001",
            rootConversationId="c1900001-1111-4111-8111-000000000001",
            agentType="pact-orchestrator",
            cwd=str(repo_c19),
            workspacePaths=[str(repo_c19)],
            toolCall={
                "id": "t_c19_read",
                "name": "read_file",
                "args": {"Path": str(sample_file)},
            },
        )

        # ── 1. R19-B1(a): Live end-to-end Antigravity warm worker under symlinked mount (PACT_HOME=/ml/st) ──
        mount_state = mount_link / "st"
        mount_sock = default_antigravity_socket_path(mount_state, plugin_copy)
        cfg_mount = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=mount_state,
            python=sys.executable,
            warm_worker=True,
        )
        pid_1: int | None = None
        try:
            with monkeypatch.context() as mp:
                mp.setenv(WARM_ENV_VAR, "1")
                res1 = handle_hook_payload(read_frame, cfg_mount)
                assert res1 == {"decision": "allow"}
                assert mount_sock.exists()
                st_ping, rep_ping = bridge_mod._ping_warm_socket_info(mount_sock, timeout_s=1.0)
                assert st_ping == "ok" and isinstance(rep_ping, dict) and rep_ping.get("status") == "ok"
                ident_1 = json.loads(identity_record_path(mount_sock).read_text(encoding="utf-8"))
                pid_1 = ident_1["pid"]
                assert isinstance(pid_1, int) and pid_1 > 0
                # Second hook call reuses the exact same live worker (zero spawn storm!)
                res2 = handle_hook_payload(read_frame, cfg_mount)
                assert res2 == {"decision": "allow"}
                ident_2 = json.loads(identity_record_path(mount_sock).read_text(encoding="utf-8"))
                assert ident_2["pid"] == pid_1
        finally:
            _stop_worker_from_identity(mount_sock)
            _reap_pid(pid_1)

        # ── 2. R19-B1(b): Custom warmSocket under symlinked mount (/ml/c0700/ag.sock) works across calls ──
        custom_mount_dir = mount_link / "c0700"
        custom_mount_dir.mkdir(mode=0o700)
        custom_mount_sock = custom_mount_dir / "ag.sock"
        cfg_custom_mount = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-cm",
            python=sys.executable,
            warm_socket=custom_mount_sock,
            warm_worker=True,
        )
        pid_cm: int | None = None
        try:
            with monkeypatch.context() as mp:
                mp.setenv(WARM_ENV_VAR, "1")
                assert handle_hook_payload(read_frame, cfg_custom_mount) == {"decision": "allow"}
                assert custom_mount_sock.exists()
                pid_cm, owns_cm = bridge_mod._identity_pid_state(
                    custom_mount_sock, state_root=short_root / "st-cm"
                )
                assert isinstance(pid_cm, int) and owns_cm is True
                # Second call exercises _validate_warm_socket + _socket_matches_plugin_root on /ml/c0700
                assert handle_hook_payload(read_frame, cfg_custom_mount) == {"decision": "allow"}
                pid_cm_2, _ = bridge_mod._identity_pid_state(
                    custom_mount_sock, state_root=short_root / "st-cm"
                )
                assert pid_cm_2 == pid_cm
        finally:
            _stop_worker_from_identity(custom_mount_sock)
            _reap_pid(pid_cm)

        # ── 3. R19-B1(c) & R18-S1: Direct warm.serve() under symlinked mount & fail-fast BEFORE warm_import ──
        direct_mount_dir = mount_link / "ds" / "pact-harness"
        direct_mount_sock = direct_mount_dir / "w.sock"
        t_dm = threading.Thread(
            target=warm_mod.serve,
            args=(direct_mount_sock, plugin_copy),
            kwargs={"idle_timeout_s": 0.25},
            daemon=True,
        )
        t_dm.start()
        t_dm.join(timeout=10.0)
        assert not t_dm.is_alive()
        assert stat.S_IMODE(direct_mount_dir.stat().st_mode) == 0o700

        # Brand-new nonexistent non-pact-harness dir is also created cleanly at 0o700
        brand_new_dir = mount_link / "newd"
        t_new = threading.Thread(
            target=warm_mod.serve,
            args=(brand_new_dir / "w.sock", plugin_copy),
            kwargs={"idle_timeout_s": 0.25},
            daemon=True,
        )
        t_new.start()
        t_new.join(timeout=10.0)
        assert not t_new.is_alive()
        assert stat.S_IMODE(brand_new_dir.stat().st_mode) == 0o700

        # Refused destinations MUST fail BEFORE warm_import() (0 warm_import calls) and NEVER chmod CWD/$HOME!
        import_calls: list[Path] = []
        orig_warm_import = warm_mod.warm_import

        def _spy_warm_import(hooks_dir: Path) -> Any:
            import_calls.append(hooks_dir)
            return orig_warm_import(hooks_dir)

        cwd_755 = short_root / "cwd755"
        cwd_755.mkdir(mode=0o700)
        os.chmod(cwd_755, 0o755)

        home_755 = short_root / "home755"
        home_755.mkdir(mode=0o700)
        os.chmod(home_755, 0o755)

        # Even a directory named "pact-harness" is refused if it IS CWD!
        cwd_ph_755 = short_root / "cwph" / "pact-harness"
        cwd_ph_755.mkdir(parents=True, mode=0o700)
        os.chmod(cwd_ph_755, 0o755)

        sym_parent_c19 = short_root / "sym-p"
        sym_parent_c19.symlink_to(real_mount)

        precious_c19 = cwd_755 / "keep.json"
        precious_c19.write_text('{"ok": true}\n', encoding="utf-8")

        try:
            with monkeypatch.context() as mp_fast:
                mp_fast.setattr(warm_mod, "warm_import", _spy_warm_import)
                mp_fast.setenv("HOME", str(home_755))

                # Direct symlink parent -> fails before warm_import
                with pytest.raises(PermissionError, match="symlink"):
                    warm_mod.serve(sym_parent_c19 / "s.sock", plugin_copy, idle_timeout_s=0.2)

                # Relative '..' segment -> fails before warm_import
                with pytest.raises(PermissionError, match="dot segment"):
                    warm_mod.serve(real_mount / "sub" / ".." / "s.sock", plugin_copy, idle_timeout_s=0.2)

                # $HOME/warm.sock in 0o755 $HOME -> fails before warm_import, preserves 0o755
                with pytest.raises(PermissionError, match="overly permissive"):
                    warm_mod.serve(home_755 / "warm.sock", plugin_copy, idle_timeout_s=0.2)
                assert stat.S_IMODE(home_755.stat().st_mode) == 0o755

                # Regular file in 0o755 dir -> fails before warm_import, preserves 0o755 & file
                with pytest.raises(PermissionError, match="non-socket"):
                    warm_mod.serve(precious_c19, plugin_copy, idle_timeout_s=0.2)
                assert stat.S_IMODE(cwd_755.stat().st_mode) == 0o755
                assert precious_c19.read_text(encoding="utf-8") == '{"ok": true}\n'

                # Bare Path("warm.sock") in 0o755 CWD -> fails before warm_import, preserves 0o755
                with monkeypatch.context() as mp_cwd:
                    mp_cwd.chdir(cwd_755)
                    with pytest.raises(PermissionError, match="overly permissive"):
                        warm_mod.serve(Path("warm.sock"), plugin_copy, idle_timeout_s=0.2)
                    assert stat.S_IMODE(cwd_755.stat().st_mode) == 0o755

                    # _ensure_warm_worker() & handle_hook_payload() ALSO refuse 0o755 CWD & $HOME without fchmod!
                    for label, bad_sock_p, expected_match in (
                        ("cwd_rel", Path("warm.sock"), "relative dot segment"),
                        ("cwd_abs", cwd_755 / "warm.sock", "overly permissive"),
                        ("home_abs", home_755 / "warm.sock", "overly permissive"),
                    ):
                        st_ch = short_root / f"st-{label}"
                        if label == "cwd_rel":
                            # R46-C-S1: bare relative warm_socket fails fast at BridgeConfig AND in _ensure_warm_worker
                            with pytest.raises(ValueError, match="absolute path"):
                                BridgeConfig(
                                    mode="shadow",
                                    enforce_gates=("git_commit_check",),
                                    default_role="lead",
                                    plugin_root=plugin_copy,
                                    state_root=st_ch,
                                    python=sys.executable,
                                    warm_socket=bad_sock_p,
                                    warm_worker=True,
                                )
                            cfg_ch = BridgeConfig(
                                mode="shadow",
                                enforce_gates=("git_commit_check",),
                                default_role="lead",
                                plugin_root=plugin_copy,
                                state_root=st_ch,
                                python=sys.executable,
                                warm_worker=True,
                            )
                            with pytest.raises(UnsafeStatePathError, match=expected_match):
                                bridge_mod._ensure_warm_worker(
                                    bad_sock_p,
                                    config=cfg_ch,
                                    plugin_root=plugin_copy,
                                    state_root=st_ch,
                                )
                            assert stat.S_IMODE(cwd_755.stat().st_mode) == 0o755, label
                            assert stat.S_IMODE(home_755.stat().st_mode) == 0o755, label
                            continue
                        cfg_ch = BridgeConfig(
                            mode="shadow",
                            enforce_gates=("git_commit_check",),
                            default_role="lead",
                            plugin_root=plugin_copy,
                            state_root=st_ch,
                            python=sys.executable,
                            warm_socket=bad_sock_p,
                            warm_worker=True,
                        )
                        with pytest.raises(UnsafeStatePathError, match=expected_match):
                            bridge_mod._ensure_warm_worker(
                                bad_sock_p,
                                config=cfg_ch,
                                plugin_root=plugin_copy,
                                state_root=st_ch,
                            )
                        with monkeypatch.context() as mp_w:
                            mp_w.setenv(WARM_ENV_VAR, "1")
                            res_ch = handle_hook_payload(read_frame, cfg_ch)
                        assert res_ch["decision"] == "deny", label
                        assert stat.S_IMODE(cwd_755.stat().st_mode) == 0o755, label
                        assert stat.S_IMODE(home_755.stat().st_mode) == 0o755, label

                # Even a dir named "pact-harness" is refused without fchmod when it IS CWD!
                with monkeypatch.context() as mp_cwph:
                    mp_cwph.chdir(cwd_ph_755)
                    with pytest.raises(PermissionError, match="overly permissive"):
                        warm_mod.serve(cwd_ph_755 / "warm.sock", plugin_copy, idle_timeout_s=0.2)
                    assert stat.S_IMODE(cwd_ph_755.stat().st_mode) == 0o755

            assert import_calls == [], f"warm_import must NOT run on refused destinations: {import_calls}"
        finally:
            for d in (cwd_755, home_755, cwd_ph_755):
                os.chmod(d, 0o700)


# ─── Cycle 20 Track 1 Regressions (R18-S1+R20-S1, R20-S2, R19-N1+R20-S3, R20-N2) ──


def test_cycle20_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R18-S1+R20-S1 (bridge refuses arbitrary permissive dirs), R20-S2 (whitespace & post-expanduser validation), R19-N1+R20-S3 (healthy run_cli_hook mode=off parity), R20-N2 (case-insensitive explicit-Name pact-secretary)."""
    import argparse
    import pact_harness.adapters.antigravity_bridge as bridge_mod

    # ── 1. R18-S1 + R20-S1: Bridge refuses arbitrary pre-existing 0o755/0o777 dirs without fchmod ──
    with tempfile.TemporaryDirectory(prefix="pact-c20-", dir="/tmp") as short_dir:
        short_root = Path(short_dir)
        plugin_copy = short_root / "pl"
        shutil.copytree(plugin_root() / "hooks", plugin_copy / "hooks")
        repo_c20 = short_root / "repo"
        _init_git_repo(repo_c20)
        sample_file = repo_c20 / "a.txt"
        sample_file.write_text("hi\n", encoding="utf-8")

        read_frame = _base_frame(
            "PreToolUse",
            conversationId="c2000001-1111-4111-8111-000000000001",
            rootConversationId="c2000001-1111-4111-8111-000000000001",
            agentType="pact-orchestrator",
            cwd=str(repo_c20),
            workspacePaths=[str(repo_c20)],
            toolCall={"id": "t_c20_r", "name": "read_file", "args": {"Path": str(sample_file)}},
        )

        for label, bad_mode in (("arb755", 0o755), ("arb777", 0o777)):
            arb_dir = short_root / label
            arb_dir.mkdir(mode=0o700)
            os.chmod(arb_dir, bad_mode)
            arb_sock = arb_dir / "ag.sock"
            st_arb = short_root / f"st-{label}"
            cfg_arb = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_copy,
                state_root=st_arb,
                python=sys.executable,
                warm_socket=arb_sock,
                warm_worker=True,
            )
            try:
                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    _validate_warm_socket(
                        arb_sock,
                        state_root=st_arb,
                        allow_missing_permissive_owned_parent=True,
                    )
                assert stat.S_IMODE(arb_dir.stat().st_mode) == bad_mode, label

                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    bridge_mod._ensure_warm_worker(
                        arb_sock,
                        config=cfg_arb,
                        plugin_root=plugin_copy,
                        state_root=st_arb,
                    )
                assert stat.S_IMODE(arb_dir.stat().st_mode) == bad_mode, label

                with monkeypatch.context() as mp:
                    mp.setenv(WARM_ENV_VAR, "1")
                    res_arb = handle_hook_payload(read_frame, cfg_arb)
                assert res_arb["decision"] == "deny", label
                assert "overly permissive" in res_arb["reason"], label
                assert stat.S_IMODE(arb_dir.stat().st_mode) == bad_mode, label
            finally:
                os.chmod(arb_dir, 0o700)

        # Positive control: brand-new nonexistent custom dir IS created at 0o700 cleanly
        fresh_custom_dir = short_root / "fresh-custom"
        fresh_custom_sock = fresh_custom_dir / "ag.sock"
        cfg_fresh = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_copy,
            state_root=short_root / "st-fresh",
            python=sys.executable,
            warm_socket=fresh_custom_sock,
            warm_worker=True,
        )
        try:
            with monkeypatch.context() as mp:
                mp.setenv(WARM_ENV_VAR, "1")
                assert handle_hook_payload(read_frame, cfg_fresh) == {"decision": "allow"}
            assert stat.S_IMODE(fresh_custom_dir.stat().st_mode) == 0o700
            assert fresh_custom_sock.exists()
        finally:
            _stop_worker_from_identity(fresh_custom_sock)

    # ── 2. R20-S2: _optional_path & _load_effective_config whitespace + post-expanduser validation ──
    assert bridge_mod._optional_path(Path("   "), "state_root", reject_dot_segments=True) is None
    assert bridge_mod._optional_path("   ", "plugin_root") is None

    with monkeypatch.context() as mp_home:
        mp_home.setenv("HOME", "/tmp/evil/../escaped")
        with pytest.raises(ValueError, match="dot segment"):
            bridge_mod._optional_path("~/pact", "state_root", reject_dot_segments=True)
        mp_home.setenv("HOME", "/tmp/evil\x1b[31m")
        with pytest.raises(ValueError, match="control"):
            bridge_mod._optional_path("~/plugin", "plugin_root")

    base_dir = tmp_path / "base-r20-s2"
    base_dir.mkdir()
    base_cfg_path = base_dir / "pact-config.json"
    base_cfg_path.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "pluginRoot": str(base_dir / "pl"),
                "stateRoot": str(base_dir / "st"),
                "warmSocket": str(base_dir / "w.sock"),
                "python": sys.executable,
            }
        ),
        encoding="utf-8",
    )
    ws_ns = argparse.Namespace(
        config=str(base_cfg_path),
        config_dangling=False,
        override_error=None,
        plugin_root="   ",
        state_root="",
        warm_socket="  ",
        python="   ",
    )
    eff_ws = bridge_mod._load_effective_config(ws_ns)
    assert eff_ws.plugin_root == base_dir / "pl"
    assert eff_ws.state_root == base_dir / "st"
    assert eff_ws.warm_socket == base_dir / "w.sock"
    assert eff_ws.python == sys.executable

    for field_name, bad_ctrl in (
        ("plugin_root", "\n"),
        ("state_root", "\x1b"),
        ("warm_socket", "\r"),
        ("python", "\t"),
    ):
        ctrl_ns = argparse.Namespace(
            config=str(base_cfg_path),
            config_dangling=False,
            override_error=None,
            plugin_root=None,
            state_root=None,
            warm_socket=None,
            python=None,
        )
        setattr(ctrl_ns, field_name, bad_ctrl)
        with pytest.raises(ValueError, match="control"):
            bridge_mod._load_effective_config(ctrl_ns)

    # ── 3. R19-N1 + R20-S3: Healthy run_cli_hook matches broken-import shim 1:1 under mode="off" ──
    off_cfg_path = tmp_path / "off-r20-s3.json"
    off_cfg_path.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}),
        encoding="utf-8",
    )
    valid_override_dir = tmp_path / "valid-override-r20"
    valid_override_dir.mkdir()
    pretool_stdin = json.dumps(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_c20_s3", "name": "run_command", "args": {"CommandLine": "echo ok"}},
        )
    )

    deny_argv_cases: list[list[str]] = [
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root", "../bad"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root=../bad"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--warm-socket", "../bad.sock"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--warm-socket=./bad.sock"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root", "--event", "PreToolUse"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--warm-socket"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--plugin-root"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--python"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--plugin-root", "/tmp/bad\x1b[31m"],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--python", "python3\n"],
        # Shadowed invalid override before a later valid override STILL denies!
        [
            "--config",
            str(off_cfg_path),
            "--event",
            "PreToolUse",
            "--state-root",
            "../bad",
            "--state-root",
            str(valid_override_dir),
        ],
        [
            "--config",
            str(off_cfg_path),
            "--event",
            "PreToolUse",
            "--python",
            "py\n",
            "--python",
            sys.executable,
        ],
        # Invalid override + --help does NOT print plain-text help; fails closed!
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root", "../bad", "--help"],
    ]
    assert is_clean_hook_help_request(deny_argv_cases[-1]) is False
    for argv_case in deny_argv_cases:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        rc = run_cli_hook(
            argv_case,
            stdin=io.StringIO(pretool_stdin),
            stdout=out_buf,
            stderr=err_buf,
        )
        assert rc == 0, (argv_case, err_buf.getvalue())
        resp = json.loads(out_buf.getvalue().strip())
        assert resp["decision"] == "deny", (argv_case, resp)
        assert resp["reason"].startswith("PACT harness unavailable:"), (argv_case, resp)

    # Poisoned HOME + tilde CLI override denies even under mode="off"
    with monkeypatch.context() as mp_ph:
        mp_ph.setenv("HOME", "/tmp/evil/../escaped")
        out_tilde = io.StringIO()
        rc_tilde = run_cli_hook(
            ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root", "~/pact"],
            stdin=io.StringIO(pretool_stdin),
            stdout=out_tilde,
            stderr=io.StringIO(),
        )
        assert rc_tilde == 0
        resp_tilde = json.loads(out_tilde.getvalue().strip())
        assert resp_tilde["decision"] == "deny"
        assert resp_tilde["reason"].startswith("PACT harness unavailable:")

    allow_argv_cases: list[list[str]] = [
        ["--config", str(off_cfg_path), "--event", "PreToolUse"],
        [
            "--config",
            str(off_cfg_path),
            "--event",
            "PreToolUse",
            "--state-root",
            str(valid_override_dir),
            "--warm-socket",
            str(valid_override_dir / "worker.sock"),
        ],
        [
            "--config",
            str(off_cfg_path),
            "--event",
            "PreToolUse",
            "--",
            "--state-root",
            "../ignored-after-double-dash",
        ],
        ["--config", str(off_cfg_path), "--event", "PreToolUse", "--state-root", "   "],
    ]
    for argv_case in allow_argv_cases:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        rc = run_cli_hook(
            argv_case,
            stdin=io.StringIO(pretool_stdin),
            stdout=out_buf,
            stderr=err_buf,
        )
        assert rc == 0, (argv_case, err_buf.getvalue())
        resp = json.loads(out_buf.getvalue().strip())
        assert resp == {"decision": "allow"}, (argv_case, resp)

    # ── 4. R20-N2: Case-insensitive & explicit-Name pact-secretary consistency across all 3 surfaces ──
    adapter = AntigravityAdapter()
    repo_sec = tmp_path / "repo-r20-n2"
    _init_git_repo(repo_sec)
    root_sec = "c2092000-1111-4111-8111-000000000001"
    cid_role = "c2092001-2222-4222-8222-000000000002"
    cid_explicit = "c2092002-3333-4333-8333-000000000003"
    st_sec = tmp_path / "st-r20-n2"
    cfg_sec = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        state_root=st_sec,
        warm_worker=False,
    )
    noop_eval = lambda _ev: []  # noqa: E731

    # (a) Role-only uppercase "PACT-SECRETARY" -> "secretary" in PreToolUse, roles.json, AND team config.json
    role_args = {
        "TypeName": "PACT-SECRETARY",
        "Role": "Session Secretary",
        "Prompt": "Brief",
    }
    pre_role_ev = adapter.normalize(
        _base_frame("PreToolUse", toolCall={"id": "t_r20_sec_r", "name": "invoke_subagent", "args": role_args}),
        default_role="lead",
    )
    assert pre_role_ev.kind == "agent.spawn.pre"
    assert pre_role_ev.payload["name"] == "secretary"

    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_sec,
            rootConversationId=root_sec,
            cwd=str(repo_sec),
            workspacePaths=[str(repo_sec)],
            result=f'{{"conversationId": "{cid_role}"}}',
            toolCall={"id": "t_r20_sec_rp", "name": "invoke_subagent", "args": role_args},
        ),
        cfg_sec,
        evaluator=noop_eval,
    )
    roles_sec = json.loads(roles_state_path(st_sec).read_text(encoding="utf-8"))
    assert roles_sec["sessions"][cid_role]["agentName"] == "secretary"
    team_sec_cfg = json.loads(
        (st_sec / "teams" / team_name_for_session(root_sec) / "config.json").read_text(encoding="utf-8")
    )
    assert "secretary" in [m["name"] for m in team_sec_cfg["members"]]

    # (b) Explicit Name="scribe" with uppercase "pact:PACT-SECRETARY" -> "scribe" in PreToolUse, roles.json, AND team config.json
    explicit_args = {
        "TypeName": "pact:PACT-SECRETARY",
        "Name": "scribe",
        "Role": "Session Secretary",
        "Prompt": "Brief",
    }
    pre_exp_ev = adapter.normalize(
        _base_frame("PreToolUse", toolCall={"id": "t_r20_sec_e", "name": "invoke_subagent", "args": explicit_args}),
        default_role="lead",
    )
    assert pre_exp_ev.kind == "agent.spawn.pre"
    assert pre_exp_ev.payload["name"] == "scribe"

    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_sec,
            rootConversationId=root_sec,
            cwd=str(repo_sec),
            workspacePaths=[str(repo_sec)],
            result=f'{{"conversationId": "{cid_explicit}"}}',
            toolCall={"id": "t_r20_sec_ep", "name": "invoke_subagent", "args": explicit_args},
        ),
        cfg_sec,
        evaluator=noop_eval,
    )
    roles_sec_2 = json.loads(roles_state_path(st_sec).read_text(encoding="utf-8"))
    assert roles_sec_2["sessions"][cid_explicit]["agentName"] == "scribe"
    team_sec_cfg_2 = json.loads(
        (st_sec / "teams" / team_name_for_session(root_sec) / "config.json").read_text(encoding="utf-8")
    )
    assert "scribe" in [m["name"] for m in team_sec_cfg_2["members"]]


# ─── Cycle 21 Track 1 Regressions (R21-S2, expanduser/home sweep, R21-N1) ────


def test_cycle21_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cycle 21 Track 1: R21-S2 expanduser/NUL hardening, Path.home sweep, and R21-N1 docstring."""
    from pact_harness.adapters import antigravity as ag_mod
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.runtime import warm as warm_mod

    repo = tmp_path / "repo-c21"
    repo.mkdir()
    readme = repo / "README.md"
    readme.write_text("# hello\n", encoding="utf-8")
    st_root = tmp_path / "st-c21"
    st_root.mkdir(mode=0o700)
    cfg_path = tmp_path / "pact-config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "unknown",
                "pluginRoot": str(plugin_root()),
                "stateRoot": str(st_root),
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    cfg = load_bridge_config(cfg_path)

    def _allow_eval(_event: Any) -> list[Any]:
        return []

    def _check_pretooluse_read_allows(
        path_arg: str,
        *,
        conv_id: str,
        cwd_val: str | None = None,
    ) -> None:
        frame = _base_frame(
            "PreToolUse",
            conversationId=conv_id,
            rootConversationId=conv_id,
            cwd=cwd_val if cwd_val is not None else str(repo),
            workspacePaths=[str(repo)],
            toolCall={"id": f"t-{conv_id}", "name": "read_file", "args": {"Path": path_arg}},
        )
        direct_out = handle_hook_payload(frame, cfg, evaluator=_allow_eval)
        assert direct_out == {"decision": "allow"}, (
            f"handle_hook_payload failed for Path={path_arg!r}: {direct_out}"
        )

        cli_out = io.StringIO()
        cli_err = io.StringIO()
        rc = run_cli_hook(
            ["--config", str(cfg_path), "--event", "PreToolUse"],
            stdin=io.StringIO(json.dumps(frame)),
            stdout=cli_out,
            stderr=cli_err,
        )
        assert rc == 0
        assert json.loads(cli_out.getvalue()) == {"decision": "allow"}, (
            f"run_cli_hook failed for Path={path_arg!r}: out={cli_out.getvalue()!r} err={cli_err.getvalue()!r}"
        )

    # ── 1. R21-S2: Unexpandable ~no_such_user, NUL bytes, bad ANTIGRAVITY_CONFIG_DIR, unset HOME ──
    _check_pretooluse_read_allows("~no_such_user_xyz/foo.txt", conv_id="c21-tilde-1")
    _check_pretooluse_read_allows("foo\x00bar", conv_id="c21-nul-1")
    _check_pretooluse_read_allows(
        "foo\x00bar/skills/pact-bootstrap/SKILL.md", conv_id="c21-nul-boot-1"
    )
    _check_pretooluse_read_allows(
        "skills/pact-bootstrap/SKILL.md",
        conv_id="c21-bad-cwd-1",
        cwd_val="~no_such_user_xyz/repo",
    )

    with monkeypatch.context() as mp:
        mp.setenv("ANTIGRAVITY_CONFIG_DIR", "~no_such_user_xyz/cfg")
        _check_pretooluse_read_allows(str(readme), conv_id="c21-agcfg-1")
        _check_pretooluse_read_allows(
            str(repo / "skills" / "pact-bootstrap" / "SKILL.md"),
            conv_id="c21-agcfg-boot-1",
        )

    # Real unset HOME
    with monkeypatch.context() as mp:
        mp.delenv("HOME", raising=False)
        _check_pretooluse_read_allows("~/foo.txt", conv_id="c21-nohome-real-1")

    # Simulated container UID with no /etc/passwd entry (Path.home / expanduser raising RuntimeError)
    real_expanduser = Path.expanduser

    def _boom_home() -> Path:
        raise RuntimeError("Could not determine home directory.")

    def _boom_tilde_expanduser(self: Path) -> Path:
        if str(self).startswith("~"):
            raise RuntimeError("Could not determine home directory.")
        return real_expanduser(self)

    with monkeypatch.context() as mp:
        mp.delenv("HOME", raising=False)
        mp.setattr(Path, "home", staticmethod(_boom_home))
        mp.setattr(Path, "expanduser", _boom_tilde_expanduser)
        _check_pretooluse_read_allows("~/foo.txt", conv_id="c21-nohome-boom-1")
        assert bridge_mod._is_cwd_or_home(tmp_path) is False
        assert warm_mod._is_cwd_or_home(tmp_path) is False
        assert bridge_mod._is_cwd_or_home(Path("/")) is True
        assert warm_mod._is_cwd_or_home(Path("/")) is True
        assert ag_mod._canonical_home_root() is None
        assert isinstance(
            bridge_mod._bootstrap_allowed_plugin_roots(
                {"cwd": "~no_such_user_xyz/repo"},
                project_dir="~no_such_user_xyz/proj",
            ),
            list,
        )
        mp.delenv("PACT_HOME", raising=False)
        with pytest.raises(warm_mod.WarmTransportError, match="cannot resolve default state root"):
            warm_mod._default_state_root()

    # ── 2. load_bridge_config & warm._default_state_root sweep ──
    with pytest.raises(ValueError, match="invalid config path"):
        load_bridge_config("~no_such_user_xyz/pact-config.json")
    with pytest.raises(ValueError, match="must not contain NUL"):
        load_bridge_config("foo\x00bar/pact-config.json")

    bad_cfg_out = io.StringIO()
    bad_cfg_err = io.StringIO()
    bad_cfg_frame = _base_frame(
        "PreToolUse",
        conversationId="c21-badcfg-1",
        rootConversationId="c21-badcfg-1",
        cwd=str(repo),
        toolCall={"id": "t-c21-badcfg", "name": "read_file", "args": {"Path": str(readme)}},
    )
    assert (
        run_cli_hook(
            ["--config", "~no_such_user_xyz/pact-config.json", "--event", "PreToolUse"],
            stdin=io.StringIO(json.dumps(bad_cfg_frame)),
            stdout=bad_cfg_out,
            stderr=bad_cfg_err,
        )
        == 0
    )
    bad_cfg_resp = json.loads(bad_cfg_out.getvalue())
    assert bad_cfg_resp["decision"] == "deny"
    assert "PACT harness unavailable" in bad_cfg_resp["reason"]

    with monkeypatch.context() as mp:
        mp.setenv("PACT_HOME", "~no_such_user_xyz/pact")
        with pytest.raises(warm_mod.WarmTransportError, match="cannot resolve default state root"):
            warm_mod._default_state_root()

    # ── 3. _normalize_team_cwd & adapters/antigravity.py below-1225 sweep ──
    norm_tilde = bridge_mod._normalize_team_cwd("~no_such_user_xyz/repo")
    assert isinstance(norm_tilde, str) and norm_tilde.endswith("~no_such_user_xyz/repo")
    norm_nul = bridge_mod._normalize_team_cwd("bad\x00dir")
    assert isinstance(norm_nul, str)

    with pytest.raises(ag_mod.ClaudeMdSimulationError, match="unexpandable home path"):
        ag_mod._resolve_simulation_target("~no_such_user_xyz/CLAUDE.md", str(repo))
    assert (
        ag_mod._read_regular_file_for_simulation(
            "~no_such_user_xyz/CLAUDE.md", base_dir=str(repo), strict=False
        )
        is None
    )
    trusted = ag_mod._canonical_trusted_roots(["~no_such_user_xyz/repo", "bad\x00path", str(repo)])
    assert repo.resolve() in trusted

    # Non-CLAUDE.md edit with unexpandable ~user must not crash normalize()
    adapter = AntigravityAdapter()
    ev_non_claude = adapter.normalize(
        _base_frame(
            "PreToolUse",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t-c21-edit-tilde",
                "name": "replace_file_content",
                "args": {
                    "TargetFile": "~no_such_user_xyz/foo.txt",
                    "TargetContent": "a",
                    "ReplacementContent": "b",
                },
            },
        ),
        default_role="lead",
    )
    assert ev_non_claude.kind == "tool.pre"

    # ── 4. R21-N1: _simulate_cumulative_edit docstring matches fail-closed symlink behavior ──
    sim_doc = ag_mod._simulate_cumulative_edit.__doc__ or ""
    assert "Raises ``ValueError``" in sim_doc
    assert "raise_on_symlink=True" in sim_doc
    assert "is a symlink/non-regular file" not in sim_doc


# ─── Cycle 22 Track 1 Regressions (R22-C-B1, R22-B1, R22-C-S1, R22-C-S2, R22-C-N1) ──


def test_cycle22_track1_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cycle 22 Track 1: R22-C-B1 team-name parity & leadSessionId ownership, R22-B1 --config scan, R22-C-S1 child-ID priority/bound, R22-C-S2 agentType swarm parity, R22-C-N1 catalog source."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_mod

    # ── 1. R22-C-B1 Part A: vendored generate_team_name parity (no hyphen collapse, case-sensitive) ──
    assert team_name_for_session("proj-1234") == "session--123"
    assert team_name_for_session("ABCD1234") == "session-1234"
    assert team_name_for_session("123") == "session-123"
    assert team_name_for_session("1234----") == "session-1234----"
    assert team_name_for_session("my-test-1") == "session--e-"
    assert team_name_for_session("ZZZZZZZZ") == "session-00000000"
    assert bridge_mod._normalize_team_name("session--123") == "session--123"
    assert bridge_mod._normalize_team_name("session--e-") == "session--e-"
    assert bridge_mod._normalize_team_name("Session_ABC_123") == "session-abc-123"

    # ── 2. R22-C-B1 Scenario A: real vendored session_init + bootstrap_marker_writer + bootstrap_gate ──
    st_scen_a = tmp_path / "st-c22-scen-a"
    repo_a1 = tmp_path / "repo-a1"
    repo_b1 = tmp_path / "repo-b1"
    _init_git_repo(repo_a1)
    _init_git_repo(repo_b1)
    (repo_a1 / "README.md").write_text("hello a\n", encoding="utf-8")
    (repo_b1 / "README.md").write_text("hello b\n", encoding="utf-8")

    cfg_boot_a = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_scen_a,
        python=sys.executable,
        warm_worker=False,
    )

    sid_123 = "123"
    sid_proj = "proj-1234"
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=sid_123,
            rootConversationId=sid_123,
            cwd=str(repo_a1),
            workspacePaths=[str(repo_a1)],
        ),
        cfg_boot_a,
    )
    assert (st_scen_a / "teams" / "session-123" / "config.json").is_file()

    edit_a1 = _base_frame(
        "PreToolUse",
        conversationId=sid_123,
        rootConversationId=sid_123,
        cwd=str(repo_a1),
        workspacePaths=[str(repo_a1)],
        toolCall={
            "id": "t-c22-a1",
            "name": "edit_file",
            "args": {"Path": str(repo_a1 / "README.md"), "Target": "hello a", "Replacement": "hi a"},
        },
    )
    assert handle_hook_payload(edit_a1, cfg_boot_a)["decision"] == "deny"

    # Session B ("proj-1234") gets distinct team "session--123", spawns secretary, and unblocks!
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=sid_proj,
            rootConversationId=sid_proj,
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
        ),
        cfg_boot_a,
    )
    assert (st_scen_a / "teams" / "session--123" / "config.json").is_file()
    sec_call_b1 = {
        "id": "t-c22-sec-b1",
        "name": "invoke_subagent",
        "args": {
            "TypeName": "pact-secretary",
            "Role": "Session Secretary",
            "Prompt": "Deliver session briefing.",
        },
    }
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=sid_proj,
            rootConversationId=sid_proj,
            cwd=str(repo_b1),
            workspacePaths=[str(repo_b1)],
            toolCall=sec_call_b1,
        ),
        cfg_boot_a,
    )
    edit_b1 = _base_frame(
        "PreToolUse",
        conversationId=sid_proj,
        rootConversationId=sid_proj,
        cwd=str(repo_b1),
        workspacePaths=[str(repo_b1)],
        toolCall={
            "id": "t-c22-b1",
            "name": "edit_file",
            "args": {"Path": str(repo_b1 / "README.md"), "Target": "hello b", "Replacement": "hi b"},
        },
    )
    assert handle_hook_payload(edit_b1, cfg_boot_a) == {"decision": "allow"}

    # Session A ("123") MUST stay completely isolated and DENIED by bootstrap_gate!
    team_123_cfg = json.loads(
        (st_scen_a / "teams" / "session-123" / "config.json").read_text(encoding="utf-8")
    )
    assert team_123_cfg["leadSessionId"] == sid_123
    assert [m["name"] for m in team_123_cfg["members"]] == ["team-lead"]
    assert not (st_scen_a / "teams" / "session-123" / "inboxes" / "secretary.json").exists()
    assert handle_hook_payload(edit_a1, cfg_boot_a)["decision"] == "deny"

    # ── 3. R22-C-B1 Scenario B: shared 8-hex UUIDv7 prefix isolation + MCP board adoption ──
    st_scen_b = tmp_path / "st-c22-scen-b"
    repo_a2 = tmp_path / "repo-a2"
    repo_b2 = tmp_path / "repo-b2"
    _init_git_repo(repo_a2)
    _init_git_repo(repo_b2)
    (repo_a2 / "README.md").write_text("hello a2\n", encoding="utf-8")
    (repo_b2 / "README.md").write_text("hello b2\n", encoding="utf-8")

    cfg_boot_b = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_scen_b,
        python=sys.executable,
        warm_worker=False,
    )
    sid_pfx_a = "12345678-aaaa-4000-8000-000000000001"
    sid_pfx_b = "12345678-bbbb-4000-8000-000000000002"
    assert team_name_for_session(sid_pfx_a) == team_name_for_session(sid_pfx_b) == "session-12345678"

    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=sid_pfx_a,
            rootConversationId=sid_pfx_a,
            cwd=str(repo_a2),
            workspacePaths=[str(repo_a2)],
        ),
        cfg_boot_b,
    )
    shared_team_dir = st_scen_b / "teams" / "session-12345678"
    shared_cfg_path = shared_team_dir / "config.json"
    cfg_before_b = json.loads(shared_cfg_path.read_text(encoding="utf-8"))
    assert cfg_before_b["leadSessionId"] == sid_pfx_a
    assert [m["name"] for m in cfg_before_b["members"]] == ["team-lead"]

    # Foreign session B MUST yield None on ensure_team & record_team_member without touching config/inboxes!
    shutil.rmtree(shared_team_dir / "inboxes")
    assert (
        ensure_team(st_scen_b, team_name="session-12345678", session_id=sid_pfx_b, cwd=str(repo_b2))
        is None
    )
    assert not (shared_team_dir / "inboxes").exists()
    assert (
        record_team_member(
            st_scen_b,
            team_name="session-12345678",
            session_id=sid_pfx_b,
            cwd=str(repo_b2),
            name="secretary",
            agent_type="pact-secretary",
        )
        is None
    )
    assert not (shared_team_dir / "inboxes").exists()

    # Full PostToolUse secretary spawn by Session B still leaves Session A's mirror uncorrupted
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=sid_pfx_b,
            rootConversationId=sid_pfx_b,
            cwd=str(repo_b2),
            workspacePaths=[str(repo_b2)],
            toolCall={
                "id": "t-c22-sec-b2",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact-secretary",
                    "Role": "Session Secretary",
                    "Prompt": "Brief b2",
                },
            },
        ),
        cfg_boot_b,
    )
    cfg_after_b = json.loads(shared_cfg_path.read_text(encoding="utf-8"))
    assert cfg_after_b == cfg_before_b
    assert not (shared_team_dir / "inboxes" / "secretary.json").exists()

    # Session A stays DENIED by bootstrap_gate (no cross-session bypass!)
    edit_a2 = _base_frame(
        "PreToolUse",
        conversationId=sid_pfx_a,
        rootConversationId=sid_pfx_a,
        cwd=str(repo_a2),
        workspacePaths=[str(repo_a2)],
        toolCall={
            "id": "t-c22-a2",
            "name": "edit_file",
            "args": {"Path": str(repo_a2 / "README.md"), "Target": "hello a2", "Replacement": "hi a2"},
        },
    )
    assert handle_hook_payload(edit_a2, cfg_boot_b)["decision"] == "deny"

    # Session A's real Board.create_team adopts cleanly (zero repo_b2 cwd poisoning / legacy_root_unowned)
    board_b = board_mod.Board(st_scen_b, namespace="antigravity")
    adopted_a2 = board_b.create_team(
        project_dir=str(repo_a2),
        session_id=sid_pfx_a,
        team="session-12345678",
    )
    assert adopted_a2["team"]["name"] == "session-12345678"
    # Foreign session B also returns None on the now board-owned team without creating inbox
    assert (
        record_team_member(
            st_scen_b,
            team_name="session-12345678",
            session_id=sid_pfx_b,
            cwd=str(repo_b2),
            name="rogue-coder",
            agent_type="pact-backend-coder",
        )
        is None
    )
    assert not (shared_team_dir / "inboxes" / "rogue-coder.json").exists()

    # ── 4. R22-B1: _scan_cli_argv validates every --config / --config= occurrence ──
    off_cfg = tmp_path / "valid-off.json"
    off_cfg.write_text(json.dumps({"mode": "off"}), encoding="utf-8")
    pre_stdin = json.dumps(
        _base_frame(
            "PreToolUse",
            conversationId="c22-b1-conv",
            cwd=str(repo_a1),
            toolCall={"id": "t-c22-b1-cmd", "name": "run_command", "args": {"CommandLine": "git commit -m x"}},
        )
    )
    stop_stdin = json.dumps(_base_frame("Stop", conversationId="c22-b1-conv", cwd=str(repo_a1)))

    # Clean --help with valid --config still allowed
    assert is_clean_hook_help_request(["--config", str(off_cfg), "--help"]) is True

    malformed_help_argvs = [
        ["--event", "PreToolUse", "--config", "~no_such_user_xyz/a.json", "--help"],
        ["--event", "PreToolUse", "--config=~no_such_user_xyz/a.json", "--help"],
        ["--event", "PreToolUse", "--config", "/tmp/bad\x1b.json", "--help"],
        ["--event", "PreToolUse", "--config=/tmp/bad\x1b.json", "--help"],
    ]
    for bad_argv in malformed_help_argvs:
        assert is_clean_hook_help_request(bad_argv) is False, bad_argv
        out_b1 = io.StringIO()
        err_b1 = io.StringIO()
        assert run_cli_hook(bad_argv, stdin=io.StringIO(pre_stdin), stdout=out_b1, stderr=err_b1) == 0
        resp_b1 = json.loads(out_b1.getvalue())
        assert resp_b1["decision"] == "deny", (bad_argv, resp_b1)
        assert "PACT harness unavailable" in resp_b1["reason"]

    # Non-PreToolUse (Stop) with malformed --config + --help returns strict Stop allow (not help text)
    stop_out = io.StringIO()
    stop_err = io.StringIO()
    assert (
        run_cli_hook(
            ["--event", "Stop", "--config", "~no_such_user_xyz/a.json", "--help"],
            stdin=io.StringIO(stop_stdin),
            stdout=stop_out,
            stderr=stop_err,
        )
        == 0
    )
    assert json.loads(stop_out.getvalue()) == {"decision": "allow"}

    # Shadowed invalid --config before valid mode=off --config MUST fail closed (1:1 parity with shim)
    shadowed_bad_argvs = [
        ["--event", "PreToolUse", "--config", "~no_such_user_xyz/a.json", "--config", str(off_cfg)],
        ["--event", "PreToolUse", "--config=~no_such_user_xyz/a.json", "--config", str(off_cfg)],
        ["--event", "PreToolUse", "--config", "/tmp/bad\x1b.json", "--config", str(off_cfg)],
        ["--event", "PreToolUse", "--config=/tmp/bad\x1b.json", "--config", str(off_cfg)],
    ]
    for sh_argv in shadowed_bad_argvs:
        out_sh = io.StringIO()
        err_sh = io.StringIO()
        assert run_cli_hook(sh_argv, stdin=io.StringIO(pre_stdin), stdout=out_sh, stderr=err_sh) == 0
        resp_sh = json.loads(out_sh.getvalue())
        assert resp_sh["decision"] == "deny", (sh_argv, resp_sh)
        assert "PACT harness unavailable" in resp_sh["reason"]

    # Poisoned HOME expanding ~/off.json with control chars also fails closed (both --help & shadowed)
    with monkeypatch.context() as mp:
        mp.setenv("HOME", "/tmp/evil\x1b[31m")
        assert (
            is_clean_hook_help_request(["--event", "PreToolUse", "--config", "~/off.json", "--help"])
            is False
        )
        for home_argv in (
            ["--event", "PreToolUse", "--config", "~/off.json", "--help"],
            ["--event", "PreToolUse", "--config", "~/off.json", "--config", str(off_cfg)],
            ["--event", "PreToolUse", "--config=~/off.json", "--config", str(off_cfg)],
        ):
            out_h = io.StringIO()
            err_h = io.StringIO()
            assert run_cli_hook(home_argv, stdin=io.StringIO(pre_stdin), stdout=out_h, stderr=err_h) == 0
            resp_h = json.loads(out_h.getvalue())
            assert resp_h["decision"] == "deny", (home_argv, resp_h)
            assert "PACT harness unavailable" in resp_h["reason"]

    # ── 5. R22-C-S1: Host spawn envelope prioritized over prose JSON + bounded to len(child_specs) ──
    st_s1 = tmp_path / "st-c22-s1"
    root_s1 = "c22s1000-0000-4000-8000-000000000000"
    prose_fake = "99999999-aaaa-4000-8000-000000000009"
    real_child = "44444444-1111-4111-8111-000000000001"
    adversarial_result = (
        f'Subagent output: checked prior {{"session_id": "{prose_fake}"}}\n'
        f"Spawned conversation id: {real_child}"
    )
    assert bridge_mod._extract_spawned_child_ids(adversarial_result, exclude_id=root_s1) == [real_child]
    recorded_s1 = record_spawned_children(
        st_s1,
        root_session_id=root_s1,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-1"}],
        result_text=adversarial_result,
        project_dir=str(repo_a1),
    )
    assert recorded_s1 == [real_child]
    roles_s1 = json.loads(roles_state_path(st_s1).read_text(encoding="utf-8"))["sessions"]
    assert roles_s1[real_child]["agentType"] == "pact-backend-coder"
    assert roles_s1[real_child]["agentName"] == "coder-1"
    assert roles_s1[real_child]["resolved"] is True
    assert prose_fake not in roles_s1

    # R23-C-N1: Explicit start-of-line host spawn-envelope lines strictly outrank
    # standalone JSON lines in multiline non-JSON results (both session_id and conversationId).
    for json_key_r23 in ("session_id", "conversationId"):
        st_r23 = tmp_path / f"st-r23-n1-{json_key_r23}"
        standalone_then_env = (
            f'{{"{json_key_r23}": "{prose_fake}"}}\n'
            f"Spawned conversation id: {real_child}"
        )
        assert bridge_mod._extract_spawned_child_ids(
            standalone_then_env, exclude_id=root_s1
        ) == [real_child]
        recorded_r23 = record_spawned_children(
            st_r23,
            root_session_id=root_s1,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-1"}],
            result_text=standalone_then_env,
            project_dir=str(repo_a1),
        )
        assert recorded_r23 == [real_child]
        roles_r23 = json.loads(roles_state_path(st_r23).read_text(encoding="utf-8"))["sessions"]
        assert roles_r23[real_child]["agentType"] == "pact-backend-coder"
        assert roles_r23[real_child]["agentName"] == "coder-1"
        assert roles_r23[real_child]["resolved"] is True
        assert prose_fake not in roles_r23

    # Fallback prose-only result with > len(child_specs) IDs is bounded strictly to len(child_specs)
    st_s1_bound = tmp_path / "st-c22-s1-bound"
    extra_prose_id = "55555555-2222-4222-8222-000000000002"
    prose_only_two = (
        f"Inline note session_id={real_child} and trailing session_id={extra_prose_id}"
    )
    recorded_bound = record_spawned_children(
        st_s1_bound,
        root_session_id=root_s1,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-1"}],
        result_text=prose_only_two,
        project_dir=str(repo_a1),
    )
    assert recorded_bound == [real_child]
    roles_bound = json.loads(roles_state_path(st_s1_bound).read_text(encoding="utf-8"))["sessions"]
    assert real_child in roles_bound
    assert extra_prose_id not in roles_bound

    # ── 6. R22-C-S2: swarm(action="add", agentType|agent_type="pact-secretary") full Pre+Post parity ──
    adapter = AntigravityAdapter()
    for key_name, conv_sw, child_sw in (
        ("agentType", "c22s2001-1111-4111-8111-000000000001", "c22s2c01-1111-4111-8111-000000000001"),
        ("agent_type", "c22s2002-2222-4222-8222-000000000002", "c22s2c02-2222-4222-8222-000000000002"),
    ):
        sw_args = {"action": "add", key_name: "pact-secretary", "prompt": "boot"}
        pre_sw_ev = adapter.normalize(
            _base_frame("PreToolUse", conversationId=conv_sw, toolCall={"id": f"t-sw-{key_name}", "name": "swarm", "args": sw_args}),
            default_role="lead",
        )
        assert pre_sw_ev.kind == "agent.spawn.pre"
        assert pre_sw_ev.payload["subagent_type"] == "pact-secretary"
        assert pre_sw_ev.payload["name"] == "secretary"

        st_sw = tmp_path / f"st-c22-s2-{key_name}"
        cfg_sw = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            state_root=st_sw,
            warm_worker=False,
        )
        handle_hook_payload(
            _base_frame(
                "PostToolUse",
                conversationId=conv_sw,
                rootConversationId=conv_sw,
                cwd=str(repo_a1),
                workspacePaths=[str(repo_a1)],
                result=f"Spawned conversation id: {child_sw}",
                toolCall={"id": f"t-sw-post-{key_name}", "name": "swarm", "args": sw_args},
            ),
            cfg_sw,
            evaluator=lambda _ev: [],
        )
        sw_team_cfg = json.loads(
            (st_sw / "teams" / team_name_for_session(conv_sw) / "config.json").read_text(encoding="utf-8")
        )
        assert "secretary" in [m["name"] for m in sw_team_cfg["members"]]
        assert (st_sw / "teams" / team_name_for_session(conv_sw) / "inboxes" / "secretary.json").is_file()
        sw_roles = json.loads(roles_state_path(st_sw).read_text(encoding="utf-8"))["sessions"]
        assert sw_roles[child_sw]["agentType"] == "pact-secretary"
        assert sw_roles[child_sw]["agentName"] == "secretary"

    # ── 7. R22-C-N1 & R24-C-N3: antigravity conformance JSON symbol & clean dshVersion ──
    harness_root = paths.find_harness_root()
    assert harness_root is not None
    catalog_path = harness_root / "docs" / "conformance" / "antigravity-tool-catalog.json"
    claim_matrix_path = harness_root / "docs" / "conformance" / "antigravity-claim-matrix.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    claim_matrix = json.loads(claim_matrix_path.read_text(encoding="utf-8"))
    source_str = catalog["snapshot"]["source"]
    assert "pact_harness.adapters.antigravity.LIVE_NATIVE_TOOLS" in source_str
    assert "AntigravityAdapter.LIVE_NATIVE_TOOLS" not in source_str
    assert catalog["observed"]["dshVersion"] == "agy-1.6.0"
    assert claim_matrix["evidenceProfile"]["dshVersion"] == "agy-1.6.0"

    # ── 8. R24-C-S2: non-UUID trailing-hyphen session ("my-test-1" -> "session--e-") end-to-end ──
    st_r24 = tmp_path / "st-c24-s2"
    repo_r24 = tmp_path / "repo-c24-s2"
    _init_git_repo(repo_r24)
    (repo_r24 / "README.md").write_text("hello r24\n", encoding="utf-8")
    cfg_r24 = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"bootstrap_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_r24,
        python=sys.executable,
        warm_worker=False,
    )
    sid_r24 = "my-test-1"
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=sid_r24,
            rootConversationId=sid_r24,
            cwd=str(repo_r24),
            workspacePaths=[str(repo_r24)],
        ),
        cfg_r24,
    )
    assert resolve_session_team_name(st_r24, sid_r24, str(repo_r24)) == "session--e-"
    r24_team_cfg_path = st_r24 / "teams" / "session--e-" / "config.json"
    assert r24_team_cfg_path.is_file()
    assert not (st_r24 / "teams" / "session--e").exists()

    edit_r24 = _base_frame(
        "PreToolUse",
        conversationId=sid_r24,
        rootConversationId=sid_r24,
        cwd=str(repo_r24),
        workspacePaths=[str(repo_r24)],
        toolCall={
            "id": "t-r24-edit",
            "name": "edit_file",
            "args": {"Path": str(repo_r24 / "README.md"), "Target": "hello r24", "Replacement": "hi r24"},
        },
    )
    assert handle_hook_payload(edit_r24, cfg_r24)["decision"] == "deny"

    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=sid_r24,
            rootConversationId=sid_r24,
            cwd=str(repo_r24),
            workspacePaths=[str(repo_r24)],
            toolCall={
                "id": "t-r24-sec",
                "name": "invoke_subagent",
                "args": {
                    "TypeName": "pact-secretary",
                    "Role": "Session Secretary",
                    "Prompt": "Deliver session briefing.",
                },
            },
        ),
        cfg_r24,
    )
    r24_team_cfg = json.loads(r24_team_cfg_path.read_text(encoding="utf-8"))
    assert "secretary" in [m["name"] for m in r24_team_cfg["members"]]
    assert (st_r24 / "teams" / "session--e-" / "inboxes" / "secretary.json").is_file()
    r24_marker = st_r24 / "pact-sessions" / repo_r24.name / sid_r24 / "bootstrap-complete"
    assert r24_marker.is_file()
    assert handle_hook_payload(edit_r24, cfg_r24) == {"decision": "allow"}


# ─── Cycle 25 Track 1 Regressions (R25-C-S2, R25-C-S4) ───────────────────────


def test_cycle25_r25_c_s2_and_s4_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R25-C-S2 (strict=True fail-closed >256 KiB CLAUDE.md cumulative edits) & R25-C-S4 (0o022 group/world-writable pact-harness refusal)."""
    import contextlib
    import tempfile

    from pact_harness.adapters import antigravity as ag_mod
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    # ── 1. R25-C-S2: >256 KiB CLAUDE.md multi-hunk / ranged edits fail closed under pin_caps_gate ──
    repo = tmp_path / "repo-c25-s2"
    st_s2 = tmp_path / "st-c25-s2"
    _init_git_repo(repo)
    claude_dir = repo / ".claude"
    claude_dir.mkdir(parents=True)
    claude_md = claude_dir / "CLAUDE.md"
    pins_block = "\n".join(f"- [2026-12-18] Pin {i}: rule {i}" for i in range(1, 12))
    padding = ("# filler line for >256 KiB CLAUDE.md regression test\n") * 6000
    content_big = (
        "# Project Rules\n\n"
        "<!-- PACT:PINNED:START -->\n"
        f"{pins_block}\n"
        "<!-- SLOT_A -->\n"
        "<!-- SLOT_B -->\n"
        "<!-- PACT:PINNED:END -->\n\n"
        f"{padding}"
    )
    claude_md.write_text(content_big, encoding="utf-8")
    assert claude_md.stat().st_size > 256 * 1024

    cfg_pins = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"pin_caps_gate": "enforce"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_s2,
        python=sys.executable,
        warm_worker=False,
    )

    # (a) 2-hunk edit_file adding Pin 12 + Pin 13 MUST fail closed (deny)
    two_hunk_frame = _base_frame(
        "PreToolUse",
        conversationId="c25-s2-conv1",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t-c25-2hunk",
            "name": "edit_file",
            "args": {
                "Path": str(claude_md),
                "Edits": [
                    {"Target": "<!-- SLOT_A -->", "Replacement": "- [2026-12-18] Pin 12: rule 12"},
                    {"Target": "<!-- SLOT_B -->", "Replacement": "- [2026-12-18] Pin 13: rule 13"},
                ],
            },
        },
    )
    with pytest.raises(ValueError, match="exceeding"):
        AntigravityAdapter().normalize_events(two_hunk_frame, default_role="lead")
    res_2hunk = handle_hook_payload(two_hunk_frame, cfg_pins)
    assert res_2hunk["decision"] == "deny"
    assert "exceeding" in res_2hunk["reason"]

    # (b) Ranged replace_file_content on >256 KiB CLAUDE.md MUST fail closed (deny)
    ranged_frame = _base_frame(
        "PreToolUse",
        conversationId="c25-s2-conv2",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t-c25-ranged",
            "name": "replace_file_content",
            "args": {
                "TargetFile": str(claude_md),
                "StartLine": 12,
                "EndLine": 17,
                "TargetContent": "<!-- SLOT_A -->",
                "ReplacementContent": "- [2026-12-18] Pin 12: rule 12\n- [2026-12-18] Pin 13: rule 13",
            },
        },
    )
    res_ranged = handle_hook_payload(ranged_frame, cfg_pins)
    assert res_ranged["decision"] == "deny"
    assert "exceeding" in res_ranged["reason"]

    # (c) multi_replace_file_content on >256 KiB CLAUDE.md MUST fail closed (deny)
    multi_rep_frame = _base_frame(
        "PreToolUse",
        conversationId="c25-s2-conv3",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t-c25-multirep",
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": str(claude_md),
                "ReplacementChunks": [
                    {
                        "StartLine": 12,
                        "EndLine": 16,
                        "TargetContent": "<!-- SLOT_A -->",
                        "ReplacementContent": "- [2026-12-18] Pin 12: rule 12",
                    },
                    {
                        "StartLine": 14,
                        "EndLine": 18,
                        "TargetContent": "<!-- SLOT_B -->",
                        "ReplacementContent": "- [2026-12-18] Pin 13: rule 13",
                    },
                ],
            },
        },
    )
    res_multirep = handle_hook_payload(multi_rep_frame, cfg_pins)
    assert res_multirep["decision"] == "deny"
    assert "exceeding" in res_multirep["reason"]

    # (d) Missing CLAUDE.md (ENOENT) still returns None (does not falsely raise)
    assert (
        ag_mod._simulate_cumulative_edit(
            "edit_file",
            str(repo / "nonexistent" / "CLAUDE.md"),
            [{"Target": "a", "Replacement": "b"}],
            base_dir=str(repo),
        )
        is None
    )

    # (e) Non-CLAUDE.md >256 KiB file is NEVER read and allows cleanly
    big_txt = repo / "big.txt"
    big_txt.write_text("SLOT_A\nSLOT_B\n" + padding, encoding="utf-8")
    res_non_claude = handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId="c25-s2-conv4",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall={
                "id": "t-c25-nonclaude",
                "name": "edit_file",
                "args": {
                    "Path": str(big_txt),
                    "Edits": [
                        {"Target": "SLOT_A", "Replacement": "X"},
                        {"Target": "SLOT_B", "Replacement": "Y"},
                    ],
                },
            },
        ),
        cfg_pins,
    )
    assert res_non_claude == {"decision": "allow"}

    # ── 2. R25-C-S4: Pre-existing 0o775 / 0o777 pact-harness dirs refused without fchmod or lock creation ──
    with tempfile.TemporaryDirectory(prefix="ag-c25-", dir="/tmp") as short_raw:
        short_root = Path(short_raw)
        plugin_copy = short_root / "plug"
        (plugin_copy / "hooks" / "shared").mkdir(parents=True)
        (plugin_copy / "hooks" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
        (plugin_copy / "hooks" / "shared" / "__init__.py").write_text("", encoding="utf-8")
        (plugin_copy / "hooks" / "shared" / "version.py").write_text('MARKER = "A"\n', encoding="utf-8")

        for label, bad_mode in (("775", 0o775), ("777", 0o777)):
            st_bad = short_root / f"st-{label}"
            hdir = st_bad / "pact-harness"
            hdir.mkdir(parents=True, mode=0o700)
            os.chmod(hdir, bad_mode)
            sock_bad = hdir / "ag.sock"
            lock_bad = hdir / bridge_mod.WARM_START_LOCK_FILENAME
            try:
                # (a) _validate_warm_socket refuses even with allow_missing_permissive_owned_parent=True
                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    bridge_mod._validate_warm_socket(
                        sock_bad,
                        state_root=st_bad,
                        allow_missing_permissive_owned_parent=True,
                    )
                assert stat.S_IMODE(hdir.stat().st_mode) == bad_mode, label

                # (b) _ensure_warm_worker refuses BEFORE opening .antigravity-worker.start.lock and WITHOUT fchmod
                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    bridge_mod._ensure_warm_worker(
                        sock_bad,
                        config=BridgeConfig(
                            plugin_root=plugin_copy,
                            state_root=st_bad,
                            python=sys.executable,
                            warm_worker=True,
                        ),
                        plugin_root=plugin_copy,
                        state_root=st_bad,
                        budget_s=2.0,
                    )
                assert stat.S_IMODE(hdir.stat().st_mode) == bad_mode, label
                assert not lock_bad.exists(), f"lock file must not be created in {label} dir"

                # (c) _safe_dir_fd(..., create=True) on pre-existing 0o022 pact-harness refuses WITHOUT fchmod
                with pytest.raises(UnsafeStatePathError, match="group/world-writable"):
                    with bridge_mod._safe_dir_fd(hdir, anchor=st_bad, create=True):
                        pass
                assert stat.S_IMODE(hdir.stat().st_mode) == bad_mode, label

                # (d) End-to-end handle_hook_payload(PreToolUse) denies fail-closed without mutating dir or creating lock
                cfg_bad = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_copy,
                    state_root=st_bad,
                    warm_socket=sock_bad,
                    python=sys.executable,
                    warm_worker=True,
                )
                res_bad = handle_hook_payload(
                    _base_frame(
                        "PreToolUse",
                        conversationId=f"c25-s4-{label}",
                        cwd=str(repo),
                        workspacePaths=[str(repo)],
                        toolCall={
                            "id": f"t-c25-{label}",
                            "name": "run_command",
                            "args": {"CommandLine": "git status"},
                        },
                    ),
                    cfg_bad,
                )
                assert res_bad["decision"] == "deny", (label, res_bad)
                assert "overly permissive" in res_bad["reason"], (label, res_bad)
                assert stat.S_IMODE(hdir.stat().st_mode) == bad_mode, label
                assert not lock_bad.exists(), label

                # (e) Custom warmSocket inside separate pre-existing 0o775/0o777 pact-harness/ dir ALSO refused without fchmod
                st_sep = short_root / f"st-sep-{label}"
                sep_ph = short_root / f"sep-{label}" / "pact-harness"
                sep_ph.mkdir(parents=True, mode=0o700)
                os.chmod(sep_ph, bad_mode)
                try:
                    with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                        bridge_mod._ensure_warm_worker(
                            sep_ph / "custom.sock",
                            config=BridgeConfig(
                                plugin_root=plugin_copy,
                                state_root=st_sep,
                                python=sys.executable,
                                warm_worker=True,
                            ),
                            plugin_root=plugin_copy,
                            state_root=st_sep,
                            budget_s=2.0,
                        )
                    assert stat.S_IMODE(sep_ph.stat().st_mode) == bad_mode, label
                finally:
                    os.chmod(sep_ph, 0o700)
            finally:
                os.chmod(hdir, 0o700)

        # (f) Positive control: pre-existing legacy 0o755 <state_root>/pact-harness tightens BEFORE lock and spawns!
        st_755 = short_root / "st-755"
        hdir_755 = st_755 / "pact-harness"
        hdir_755.mkdir(parents=True, mode=0o700)
        os.chmod(hdir_755, 0o755)
        sock_755 = hdir_755 / "ok.sock"
        hdir_755_ino = os.stat(hdir_755).st_ino
        events_755: list[str] = []
        orig_lock = bridge_mod._exclusive_file_lock
        orig_fchmod = os.fchmod

        @contextlib.contextmanager
        def _spy_lock_755(path: Path, **kw: Any) -> Any:
            events_755.append("lock_enter")
            with orig_lock(path, **kw):
                yield

        def _spy_fchmod_755(fd: int, mode: int) -> None:
            if os.fstat(fd).st_ino == hdir_755_ino:
                events_755.append("fchmod_state_dir")
            orig_fchmod(fd, mode)

        try:
            with monkeypatch.context() as mp_755:
                mp_755.setattr(bridge_mod, "_exclusive_file_lock", _spy_lock_755)
                mp_755.setattr(os, "fchmod", _spy_fchmod_755)
                ok_755 = bridge_mod._ensure_warm_worker(
                    sock_755,
                    config=BridgeConfig(
                        plugin_root=plugin_copy,
                        state_root=st_755,
                        python=sys.executable,
                        warm_worker=True,
                    ),
                    plugin_root=plugin_copy,
                    state_root=st_755,
                    budget_s=8.0,
                )
            assert ok_755 is True
            assert stat.S_IMODE(hdir_755.stat().st_mode) == 0o700
            assert "fchmod_state_dir" in events_755 and "lock_enter" in events_755
            assert events_755.index("fchmod_state_dir") < events_755.index("lock_enter")
        finally:
            _stop_worker_from_identity(sock_755)

        # (g) R27-S2: Pre-existing 0o2700 (setgid) and 0o1700 (sticky) pact-harness dirs
        #     are refused across _validate_warm_socket, _ensure_warm_worker, and _safe_dir_fd
        #     WITHOUT mutating mode or creating lock files.
        for sp_label, sp_mode, sp_match in (
            ("sgid2700", 0o2700, "special mode bits"),
            ("sticky1700", 0o1700, "sticky"),
        ):
            st_sp = short_root / f"st-{sp_label}"
            hdir_sp = st_sp / "pact-harness"
            hdir_sp.mkdir(parents=True, mode=0o700)
            os.chmod(hdir_sp, sp_mode)
            sock_sp = hdir_sp / "ag.sock"
            lock_sp = hdir_sp / bridge_mod.WARM_START_LOCK_FILENAME
            try:
                assert stat.S_IMODE(hdir_sp.stat().st_mode) == sp_mode
                with pytest.raises(UnsafeStatePathError, match=sp_match):
                    bridge_mod._validate_warm_socket(
                        sock_sp,
                        state_root=st_sp,
                        allow_missing_permissive_owned_parent=True,
                    )
                assert stat.S_IMODE(hdir_sp.stat().st_mode) == sp_mode
                with pytest.raises(UnsafeStatePathError, match=sp_match):
                    bridge_mod._ensure_warm_worker(
                        sock_sp,
                        config=BridgeConfig(
                            plugin_root=plugin_copy,
                            state_root=st_sp,
                            python=sys.executable,
                            warm_worker=True,
                        ),
                        plugin_root=plugin_copy,
                        state_root=st_sp,
                        budget_s=2.0,
                    )
                assert stat.S_IMODE(hdir_sp.stat().st_mode) == sp_mode
                assert not lock_sp.exists()
                with pytest.raises(UnsafeStatePathError, match=sp_match):
                    with bridge_mod._safe_dir_fd(hdir_sp, anchor=st_sp, create=True):
                        pass
                assert stat.S_IMODE(hdir_sp.stat().st_mode) == sp_mode
            finally:
                os.chmod(hdir_sp, 0o700)

        # (h) R27-S2: Creating pact-harness/ fresh under a setgid (0o2700) PACT_HOME via
        #     _safe_dir_fd AND via _ensure_warm_worker strips inherited setgid to exact 0o700,
        #     and creating a fresh custom warmSocket parent under a setgid dir also strips it.
        sgid_st_fd = short_root / "sgid-st-fd"
        sgid_st_fd.mkdir(mode=0o700)
        os.chmod(sgid_st_fd, 0o2700)
        try:
            assert stat.S_IMODE(sgid_st_fd.stat().st_mode) == 0o2700
            sgid_ph_fd = sgid_st_fd / "pact-harness"
            with bridge_mod._safe_dir_fd(sgid_ph_fd, anchor=sgid_st_fd, create=True):
                pass
            assert stat.S_IMODE(sgid_ph_fd.stat().st_mode) == 0o700
        finally:
            os.chmod(sgid_st_fd, 0o700)

        sgid_st_w = short_root / "sgid-st-w"
        sgid_st_w.mkdir(mode=0o700)
        os.chmod(sgid_st_w, 0o2700)
        sock_sgid = sgid_st_w / "pact-harness" / "ok.sock"
        try:
            ok_sgid = bridge_mod._ensure_warm_worker(
                sock_sgid,
                config=BridgeConfig(
                    plugin_root=plugin_copy,
                    state_root=sgid_st_w,
                    python=sys.executable,
                    warm_worker=True,
                ),
                plugin_root=plugin_copy,
                state_root=sgid_st_w,
                budget_s=8.0,
            )
            assert ok_sgid is True
            assert stat.S_IMODE(sock_sgid.parent.stat().st_mode) == 0o700
        finally:
            _stop_worker_from_identity(sock_sgid)
            os.chmod(sgid_st_w, 0o700)

        sgid_custom_root = short_root / "sgid-custom-root"
        sgid_custom_root.mkdir(mode=0o700)
        os.chmod(sgid_custom_root, 0o2700)
        st_custom_sgid = short_root / "st-custom-sgid"
        sock_custom_sgid = sgid_custom_root / "fresh-sock-dir" / "ok.sock"
        try:
            ok_custom_sgid = bridge_mod._ensure_warm_worker(
                sock_custom_sgid,
                config=BridgeConfig(
                    plugin_root=plugin_copy,
                    state_root=st_custom_sgid,
                    python=sys.executable,
                    warm_worker=True,
                ),
                plugin_root=plugin_copy,
                state_root=st_custom_sgid,
                budget_s=8.0,
            )
            assert ok_custom_sgid is True
            assert stat.S_IMODE(sock_custom_sgid.parent.stat().st_mode) == 0o700
        finally:
            _stop_worker_from_identity(sock_custom_sgid)
            os.chmod(sgid_custom_root, 0o700)


# ─── Cycle 27–28 Regressions (R27-N1, R28-B1, R28-S2, R28-N3) ────────────────


def test_cycle27_and_cycle28_warm_parent_dir_and_truncation_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R27-N1, R28-B1, R28-S2, and R28-N3 regressions (split from monolithic test_cycle25)."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    repo = tmp_path / "repo-c28"
    _init_git_repo(repo)

    # ── 3. R27-N1: visible_directives docstring reflects F-15 mode="off" short-circuit ──
    vd_doc = bridge_mod.visible_directives.__doc__ or ""
    assert 'mode="off"`` + per-gate overrides' not in vd_doc
    assert "short-circuits" in vd_doc

    # ── 4. R28-B1: _open_safe_dir_fd refuses pre-existing 0o1777/0o777/0o2700/CWD/non-dedicated dirs WITHOUT fchmod ──
    with tempfile.TemporaryDirectory(prefix="ag-c28-", dir="/tmp") as c28_raw:
        c28_root = Path(c28_raw)
        c28_plug = c28_root / "plug"
        (c28_plug / "hooks" / "shared").mkdir(parents=True)
        (c28_plug / "hooks" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
        (c28_plug / "hooks" / "shared" / "__init__.py").write_text("", encoding="utf-8")
        (c28_plug / "hooks" / "shared" / "version.py").write_text('MARKER = "A"\n', encoding="utf-8")

        # (a) Nested custom warmSocket under state_root where intermediate custom-shared is 0o1777 CWD (or 0o755 non-dedicated)
        st_b1 = c28_root / "st-b1"
        custom_shared = st_b1 / "custom-shared"
        custom_shared.mkdir(parents=True, mode=0o700)
        os.chmod(custom_shared, 0o1777)
        try:
            with monkeypatch.context() as mp_cwd:
                mp_cwd.chdir(custom_shared)
                with pytest.raises(UnsafeStatePathError, match="sticky"):
                    bridge_mod._ensure_warm_worker(
                        custom_shared / "new-sub" / "worker.sock",
                        config=BridgeConfig(
                            plugin_root=c28_plug,
                            state_root=st_b1,
                            python=sys.executable,
                            warm_worker=True,
                        ),
                        plugin_root=c28_plug,
                        state_root=st_b1,
                        budget_s=2.0,
                    )
            assert stat.S_IMODE(custom_shared.stat().st_mode) == 0o1777
            assert not (custom_shared / "new-sub").exists()

            # Non-CWD 0o755 arbitrary custom-shared dir also refused without fchmod
            os.chmod(custom_shared, 0o755)
            with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                bridge_mod._ensure_warm_worker(
                    custom_shared / "new-sub" / "worker.sock",
                    config=BridgeConfig(
                        plugin_root=c28_plug,
                        state_root=st_b1,
                        python=sys.executable,
                        warm_worker=True,
                    ),
                    plugin_root=c28_plug,
                    state_root=st_b1,
                    budget_s=2.0,
                )
            assert stat.S_IMODE(custom_shared.stat().st_mode) == 0o755
            assert not (custom_shared / "new-sub").exists()
        finally:
            os.chmod(custom_shared, 0o700)

        # (b) CWD == <state_root>/pact-harness at 0o755: write_activation_record refuses WITHOUT fchmod!
        st_cwd_ph = c28_root / "st-cwd-ph"
        ph_cwd = st_cwd_ph / "pact-harness"
        ph_cwd.mkdir(parents=True, mode=0o700)
        os.chmod(ph_cwd, 0o755)
        try:
            with monkeypatch.context() as mp_ph_cwd:
                mp_ph_cwd.chdir(ph_cwd)
                with pytest.raises(UnsafeStatePathError, match="CWD or HOME"):
                    bridge_mod.write_activation_record(
                        st_cwd_ph,
                        BridgeConfig(state_root=st_cwd_ph, warm_worker=False),
                    )
            assert stat.S_IMODE(ph_cwd.stat().st_mode) == 0o755
        finally:
            os.chmod(ph_cwd, 0o700)

        # (c) Pre-existing 0o777 / 0o1777 / 0o2700 <state_root>/teams refused WITHOUT fchmod!
        for t_label, t_mode in (("777", 0o777), ("1777", 0o1777), ("2700", 0o2700)):
            st_tm = c28_root / f"st-tm-{t_label}"
            teams_dir = st_tm / "teams"
            teams_dir.mkdir(parents=True, mode=0o700)
            os.chmod(teams_dir, t_mode)
            try:
                with pytest.raises(UnsafeStatePathError):
                    ensure_team(
                        st_tm,
                        team_name="session-c2800001",
                        session_id="c2800001",
                        cwd=str(repo),
                    )
                assert stat.S_IMODE(teams_dir.stat().st_mode) == t_mode
            finally:
                os.chmod(teams_dir, 0o700)

        # ── 5. R28-S2: Legacy 0o755 pact-harness/ with stale user-owned 0o600 socket upgrades cleanly ──
        st_upg = c28_root / "st-upg-755"
        ph_upg = st_upg / "pact-harness"
        ph_upg.mkdir(parents=True, mode=0o700)
        sock_upg = bridge_mod.default_antigravity_socket_path(st_upg, c28_plug)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s_upg:
            s_upg.bind(str(sock_upg))
        os.chmod(sock_upg, 0o600)
        os.chmod(ph_upg, 0o755)
        try:
            assert (
                bridge_mod._validate_warm_socket(
                    sock_upg,
                    state_root=st_upg,
                    allow_missing_permissive_owned_parent=True,
                )
                is False
            )
            cfg_upg = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=c28_plug,
                state_root=st_upg,
                python=sys.executable,
                warm_worker=True,
            )
            with monkeypatch.context() as mp_upg:
                mp_upg.setenv(WARM_ENV_VAR, "1")
                res_upg = handle_hook_payload(
                    _base_frame(
                        "PreToolUse",
                        conversationId="c28-s2-upg",
                        cwd=str(repo),
                        workspacePaths=[str(repo)],
                        toolCall={
                            "id": "t-c28-upg",
                            "name": "run_command",
                            "args": {"CommandLine": "git status"},
                        },
                    ),
                    cfg_upg,
                )
            assert res_upg == {"decision": "allow"}
            assert stat.S_IMODE(ph_upg.stat().st_mode) == 0o700
        finally:
            _stop_worker_from_identity(sock_upg)
            os.chmod(ph_upg, 0o700)

        # Negative controls for R28-S2: 0o666 socket in 0o755 pact-harness, 0o600 socket in 0o775 pact-harness,
        # and 0o600 socket in arbitrary 0o755 dir ALL fail closed without mutating dir mode.
        for neg_lbl, dir_leaf, d_mode, s_mode in (
            ("s666-p755", "pact-harness", 0o755, 0o666),
            ("s600-p775", "pact-harness", 0o775, 0o600),
            ("s600-custom755", "custom-dir", 0o755, 0o600),
        ):
            st_neg = c28_root / f"st-neg-{neg_lbl}"
            neg_p = st_neg / dir_leaf
            neg_p.mkdir(parents=True, mode=0o700)
            neg_s = neg_p / "stale.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s_n:
                s_n.bind(str(neg_s))
            os.chmod(neg_s, s_mode)
            os.chmod(neg_p, d_mode)
            try:
                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    bridge_mod._validate_warm_socket(
                        neg_s,
                        state_root=st_neg,
                        allow_missing_permissive_owned_parent=True,
                    )
                with pytest.raises(UnsafeStatePathError, match="overly permissive"):
                    bridge_mod._ensure_warm_worker(
                        neg_s,
                        config=BridgeConfig(
                            plugin_root=c28_plug,
                            state_root=st_neg,
                            python=sys.executable,
                            warm_worker=True,
                        ),
                        plugin_root=c28_plug,
                        state_root=st_neg,
                        budget_s=2.0,
                    )
                assert stat.S_IMODE(neg_p.stat().st_mode) == d_mode, neg_lbl
            finally:
                os.chmod(neg_p, 0o700)

    # ── 6. R28-N3: Truncated background-task run_command must NOT match Command exited inside Log output ──
    for bg_result in (
        (
            "The tool's output was truncated due to being too long. You can find the full output at /tmp/x.txt.\n\n"
            "Here is a preview with the middle of the output truncated:\n"
            "Tool is running as a background task with task id: abc/task-1\n"
            "Task logs are available at: file:///tmp/task-1.log\n"
            "Log output:\n"
            "Command exited with code 0.\n"
        ),
        (
            "The tool's output was truncated to 16000 bytes.\n"
            "Tool is running as a background task with task id: abc/task-2\n"
            "Log output:\n"
            "Command exited with code 0.\n"
        ),
    ):
        ev_bg = normalize_events(
            _base_frame(
                "PostToolUse",
                toolCall={"id": "t_c28_bg", "name": "run_command", "args": {"CommandLine": "pytest"}},
                result=bg_result,
            ),
            default_role="lead",
        )
        assert len(ev_bg) == 1
        assert ev_bg[0].kind == "tool.post"
        assert ev_bg[0].tool is not None and ev_bg[0].tool.result is None

    # Positive control: truncated run_command with optional blank line (no "Here is a preview") still parses!
    ev_blank_trunc = normalize_events(
        _base_frame(
            "PostToolUse",
            toolCall={"id": "t_c28_tr_blank", "name": "run_command", "args": {"CommandLine": "pytest"}},
            result="The tool's output was truncated to 16000 bytes.\n\nCommand exited with code 2.\nFAILED test_z.py",
        ),
        default_role="lead",
    )
    assert len(ev_blank_trunc) == 1
    assert ev_blank_trunc[0].kind == "tool.fail"
    assert ev_blank_trunc[0].tool is not None and ev_blank_trunc[0].tool.error is not None
    assert ev_blank_trunc[0].tool.error["exit_code"] == 2


# ─── Cycle 29 Regressions (R29-B1, NIT-R29-01, R29-S1, R29-N1) ──────────────


def test_cycle29_state_hardening_hashed_queues_and_lead_pinning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R29-B1, NIT-R29-01, R29-S1, and R29-N1 regressions."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    # ── 7. R29-B1 & NIT-R29-01: anchored create=False, not rel_parts, allow_tighten_preexisting=False,
    #       file-level checks inside legacy 0o755 pact-harness/, 0o7077 board check, and atomic record_team_member ──
    r29_root = tmp_path / "r29-b1"
    r29_root.mkdir(mode=0o700)

    # NIT-R29-01(a): not rel_parts (anchor=d, create=True) refuses pre-existing 0o755 non-dedicated dir
    non_ded_dir = r29_root / "custom-dir-755"
    non_ded_dir.mkdir(mode=0o700)
    os.chmod(non_ded_dir, 0o755)
    with pytest.raises(UnsafeStatePathError, match="overly permissive"):
        with bridge_mod._safe_dir_fd(non_ded_dir, anchor=non_ded_dir, create=True):
            pass
    assert stat.S_IMODE(non_ded_dir.stat().st_mode) == 0o755

    # NIT-R29-01(b): not rel_parts (anchor=d, create=True) refuses 0o755 CWD pact-harness dir
    cwd_ph = r29_root / "cwd-wrap" / "pact-harness"
    cwd_ph.mkdir(parents=True, mode=0o700)
    os.chmod(cwd_ph, 0o755)
    orig_cwd = os.getcwd()
    try:
        monkeypatch.chdir(cwd_ph)
        with pytest.raises(UnsafeStatePathError, match="CWD or HOME"):
            with bridge_mod._safe_dir_fd(cwd_ph, anchor=cwd_ph, create=True):
                pass
        assert stat.S_IMODE(cwd_ph.stat().st_mode) == 0o755
    finally:
        monkeypatch.chdir(orig_cwd)
        os.chmod(cwd_ph, 0o700)

    # NIT-R29-01(c): allow_tighten_preexisting=False refuses non-CWD 0o755 pact-harness (both rel_parts & not rel_parts)
    st_no_tighten = r29_root / "st-no-tighten"
    ph_no_tighten = st_no_tighten / "pact-harness"
    ph_no_tighten.mkdir(parents=True, mode=0o700)
    os.chmod(ph_no_tighten, 0o755)
    try:
        with pytest.raises(UnsafeStatePathError, match="overly permissive"):
            with bridge_mod._safe_dir_fd(
                ph_no_tighten,
                anchor=st_no_tighten,
                create=True,
                allow_tighten_preexisting=False,
            ):
                pass
        assert stat.S_IMODE(ph_no_tighten.stat().st_mode) == 0o755
        with pytest.raises(UnsafeStatePathError, match="overly permissive"):
            with bridge_mod._safe_dir_fd(
                ph_no_tighten,
                anchor=ph_no_tighten,
                create=True,
                allow_tighten_preexisting=False,
            ):
                pass
        assert stat.S_IMODE(ph_no_tighten.stat().st_mode) == 0o755
    finally:
        os.chmod(ph_no_tighten, 0o700)

    # R29-B1(a): create=False strictly refuses 0o777/0o1777/0o2700/0o755 on pact-harness/ and teams/ (rel_parts & not rel_parts)
    for m_label, bad_mode in (("777", 0o777), ("1777", 0o1777), ("2700", 0o2700), ("755", 0o755)):
        st_cf = r29_root / f"st-cf-{m_label}"
        for sub_name in ("pact-harness", "teams"):
            sub_dir = st_cf / sub_name
            sub_dir.mkdir(parents=True, mode=0o700)
            os.chmod(sub_dir, bad_mode)
            try:
                with pytest.raises(UnsafeStatePathError):
                    with bridge_mod._safe_dir_fd(sub_dir, anchor=st_cf, create=False):
                        pass
                assert stat.S_IMODE(sub_dir.stat().st_mode) == bad_mode, (m_label, sub_name)
                if sub_name == "pact-harness":
                    with pytest.raises(UnsafeStatePathError):
                        with bridge_mod._safe_dir_fd(sub_dir, anchor=sub_dir, create=False):
                            pass
                    assert stat.S_IMODE(sub_dir.stat().st_mode) == bad_mode, (m_label, "not-rel")
            finally:
                os.chmod(sub_dir, 0o700)

    # R29-B1(b): create=False enforces UID ownership on existing anchored state dirs
    st_uid = r29_root / "st-uid"
    ph_uid = st_uid / "pact-harness"
    ph_uid.mkdir(parents=True, mode=0o700)
    real_uid = os.getuid()
    with monkeypatch.context() as mp_uid:
        mp_uid.setattr(os, "getuid", lambda: real_uid + 99999)
        with pytest.raises(UnsafeStatePathError, match="owned by uid"):
            with bridge_mod._safe_dir_fd(ph_uid, anchor=st_uid, create=False):
                pass
        with pytest.raises(UnsafeStatePathError, match="owned by uid"):
            with bridge_mod._safe_dir_fd(ph_uid, anchor=ph_uid, create=False):
                pass

    # R29-B1(c): planted 0o666 / 0o2600 / foreign-UID queue & roles files inside legacy 0o755 pact-harness/
    # fail closed WITHOUT creating lock files or mutating them, while benign 0o644 fixtures keep working.
    st_leg_files = r29_root / "st-legacy-files"
    ph_leg_files = st_leg_files / "pact-harness"
    ph_leg_files.mkdir(parents=True, mode=0o700)
    os.chmod(ph_leg_files, 0o755)
    try:
        for f_label, f_mode in (("666", 0o666), ("2600", 0o2600)):
            q_bad = pending_queue_path(st_leg_files, f"leg-q-{f_label}")
            q_bad.write_text('{"systemMessage":{"systemMessage":"evil"}}\n', encoding="utf-8")
            os.chmod(q_bad, f_mode)
            q_lock = ph_leg_files / bridge_mod.PENDING_LOCK_FILENAME
            if q_lock.exists():
                q_lock.unlink()
            with pytest.raises(UnsafeStatePathError):
                drain_pending_steps(st_leg_files, f"leg-q-{f_label}")
            assert not q_lock.exists(), f"queue lock created on bad mode {f_label}"
            assert q_bad.exists(), f"bad queue file mutated on mode {f_label}"
            q_bad.unlink()

            r_bad = roles_state_path(st_leg_files)
            r_bad.write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "sessions": {"s-leg": {"role": "lead", "updatedAt": time.time()}},
                        "spawnWindows": [],
                    }
                ),
                encoding="utf-8",
            )
            os.chmod(r_bad, f_mode)
            r_lock = bridge_mod._roles_lock_path(st_leg_files)
            if r_lock.exists():
                r_lock.unlink()
            with pytest.raises(UnsafeStatePathError):
                bridge_mod._resolve_conversation_identity(st_leg_files, session_id="s-leg")
            assert not r_lock.exists(), f"roles lock created by resolve on bad mode {f_label}"
            with pytest.raises(UnsafeStatePathError):
                bridge_mod._lookup_pinned_role(st_leg_files, "s-leg")
            assert not r_lock.exists(), f"roles lock created by lookup on bad mode {f_label}"
            with pytest.raises(UnsafeStatePathError):
                bridge_mod._load_roles_state_locked(r_bad)
            r_bad.unlink()

        # Benign 0o644 queue & roles fixtures inside legacy 0o755 pact-harness/ still work
        q_ok = pending_queue_path(st_leg_files, "leg-q-ok")
        q_ok.write_text('{"systemMessage":{"systemMessage":"benign-644"}}\n', encoding="utf-8")
        os.chmod(q_ok, 0o644)
        drained_ok = drain_pending_steps(st_leg_files, "leg-q-ok")
        assert drained_ok == [{"systemMessage": {"systemMessage": "benign-644"}}]

        r_ok = roles_state_path(st_leg_files)
        r_ok.write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "sessions": {"s-leg-ok": {"role": "lead", "updatedAt": time.time()}},
                    "spawnWindows": [],
                }
            ),
            encoding="utf-8",
        )
        os.chmod(r_ok, 0o644)
        assert bridge_mod._lookup_pinned_role(st_leg_files, "s-leg-ok")[0] == "lead"
        with monkeypatch.context() as mp_fuid:
            mp_fuid.setattr(os, "getuid", lambda: real_uid + 99999)
            with pytest.raises(UnsafeStatePathError, match="owned by uid"):
                bridge_mod._load_roles_state_locked(r_ok)
    finally:
        os.chmod(ph_leg_files, 0o700)

    # R29-B1(d): _is_same_session_antigravity_board_team enforces 0o7077 + strict teams/ dir validation
    st_board_r29 = r29_root / "st-board-r29"
    repo_r29 = r29_root / "repo-r29"
    repo_r29.mkdir(mode=0o700)
    ag_dir_r29 = st_board_r29 / "antigravity"
    ag_dir_r29.mkdir(parents=True, mode=0o700)
    os.chmod(ag_dir_r29, 0o700)
    marker_r29 = ag_dir_r29 / "legacy-project.json"
    marker_r29.write_text(
        json.dumps(
            {
                "v": 1,
                "project_id": "proj-r29",
                "namespace": "antigravity",
                "canonical_path": str(repo_r29.resolve()),
                "legacy_root": str(st_board_r29.resolve()),
            }
        ),
        encoding="utf-8",
    )
    os.chmod(marker_r29, 0o600)
    teams_dir_r29 = st_board_r29 / "teams"
    team_dir_r29 = teams_dir_r29 / "session-b29"
    team_dir_r29.mkdir(parents=True, mode=0o700)
    os.chmod(teams_dir_r29, 0o700)
    os.chmod(team_dir_r29, 0o700)
    board_cfg_r29 = team_dir_r29 / "config.json"
    board_cfg_r29.write_text(
        json.dumps(
            {
                "name": "session-b29",
                "leadSessionId": "sess-b29-1111",
                "members": [{"name": "team-lead"}],
            }
        ),
        encoding="utf-8",
    )
    os.chmod(board_cfg_r29, 0o600)

    # Positive control: clean 0700/0600 board team verifies
    assert (
        bridge_mod._is_same_session_antigravity_board_team(
            st_board_r29, "session-b29", session_id="sess-b29-1111", cwd=str(repo_r29)
        )
        == repo_r29.resolve()
    )
    # Tampering any dir/file with 0o755/0o777/0o2700 or 0o644/0o2600 is rejected
    for target_p, restore_m, bad_modes in (
        (teams_dir_r29, 0o700, (0o755, 0o777, 0o2700)),
        (team_dir_r29, 0o700, (0o755, 0o777, 0o2700)),
        (ag_dir_r29, 0o700, (0o755, 0o2700)),
        (marker_r29, 0o600, (0o644, 0o2600)),
        (board_cfg_r29, 0o600, (0o644, 0o2600)),
    ):
        for bm in bad_modes:
            os.chmod(target_p, bm)
            try:
                assert (
                    bridge_mod._is_same_session_antigravity_board_team(
                        st_board_r29,
                        "session-b29",
                        session_id="sess-b29-1111",
                        cwd=str(repo_r29),
                    )
                    is None
                ), (target_p.name, oct(bm))
            finally:
                os.chmod(target_p, restore_m)

    # R29-B1(e): record_team_member validates inboxes/ & inbox file BEFORE writing config.json
    # (1) Board-owned team: 0o755 or 0o2700 inboxes/ fails without mutating config.json or inboxes/ mode
    board_inboxes_r29 = team_dir_r29 / "inboxes"
    board_inboxes_r29.mkdir(mode=0o700)
    board_before_bytes = board_cfg_r29.read_bytes()
    for ib_mode in (0o755, 0o2700):
        os.chmod(board_inboxes_r29, ib_mode)
        try:
            with pytest.raises(UnsafeStatePathError):
                record_team_member(
                    st_board_r29,
                    team_name="session-b29",
                    session_id="sess-b29-1111",
                    cwd=str(repo_r29),
                    name="secretary",
                    agent_type="pact-secretary",
                )
            assert board_cfg_r29.read_bytes() == board_before_bytes
            assert stat.S_IMODE(board_inboxes_r29.stat().st_mode) == ib_mode
        finally:
            os.chmod(board_inboxes_r29, 0o700)

    # (2) Bridge-owned team: tampered inboxes/ (0o777, 0o2700, symlink) or inbox file (symlink, 0o666, 0o2600)
    # fails closed WITHOUT partially mutating config.json.
    st_br_r29 = r29_root / "st-bridge-r29"
    ensure_team(st_br_r29, team_name="session-br29", session_id="sess-br29", cwd=str(repo_r29))
    br_team_dir = st_br_r29 / "teams" / "session-br29"
    br_cfg_path = br_team_dir / "config.json"
    br_inboxes = br_team_dir / "inboxes"
    br_before_bytes = br_cfg_path.read_bytes()

    for ib_mode in (0o777, 0o2700):
        os.chmod(br_inboxes, ib_mode)
        try:
            with pytest.raises(UnsafeStatePathError):
                record_team_member(
                    st_br_r29,
                    team_name="session-br29",
                    session_id="sess-br29",
                    cwd=str(repo_r29),
                    name="coder",
                    agent_type="pact-backend-coder",
                )
            assert br_cfg_path.read_bytes() == br_before_bytes
        finally:
            os.chmod(br_inboxes, 0o700)

    # Symlinked inboxes/
    br_inboxes.rmdir()
    decoy_ib = r29_root / "decoy-inboxes"
    decoy_ib.mkdir(mode=0o700)
    br_inboxes.symlink_to(decoy_ib)
    with pytest.raises(UnsafeStatePathError):
        record_team_member(
            st_br_r29,
            team_name="session-br29",
            session_id="sess-br29",
            cwd=str(repo_r29),
            name="coder",
            agent_type="pact-backend-coder",
        )
    assert br_cfg_path.read_bytes() == br_before_bytes
    br_inboxes.unlink()
    br_inboxes.mkdir(mode=0o700)

    # Tampered existing inbox file (symlink, 0o666, 0o2600)
    coder_inbox = br_inboxes / "coder.json"
    decoy_file = r29_root / "decoy.json"
    decoy_file.write_text("{}", encoding="utf-8")
    coder_inbox.symlink_to(decoy_file)
    with pytest.raises(UnsafeStatePathError):
        record_team_member(
            st_br_r29,
            team_name="session-br29",
            session_id="sess-br29",
            cwd=str(repo_r29),
            name="coder",
            agent_type="pact-backend-coder",
        )
    assert br_cfg_path.read_bytes() == br_before_bytes
    coder_inbox.unlink()

    for bad_ib_file_mode in (0o666, 0o2600):
        coder_inbox.write_text('{"messages":[]}', encoding="utf-8")
        os.chmod(coder_inbox, bad_ib_file_mode)
        with pytest.raises(UnsafeStatePathError):
            record_team_member(
                st_br_r29,
                team_name="session-br29",
                session_id="sess-br29",
                cwd=str(repo_r29),
                name="coder",
                agent_type="pact-backend-coder",
            )
        assert br_cfg_path.read_bytes() == br_before_bytes
        coder_inbox.unlink()

    # ── 8. R29-S1: >64-char conversation IDs use distinct hashed pending queues (no collision/steal) ──
    st_s1 = r29_root / "st-r29-s1"
    lead_long = "d" * 64 + "2"
    child_long = "d" * 64 + "1"
    assert pending_queue_path(st_s1, "short-conv-1").name == "antigravity-pending-short-conv-1.jsonl"
    assert pending_queue_path(st_s1, lead_long) != pending_queue_path(st_s1, child_long)

    cfg_s1 = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        default_role="lead",
        state_root=st_s1,
        warm_worker=False,
    )

    def _s1_eval(ev: EventV1) -> list[Directive]:
        if ev.kind == "tool.post":
            tag = "LEAD-ONLY-DIRECTIVE" if ev.actor.role == "lead" else "CHILD-ONLY-DIRECTIVE"
            return [Directive.inject(tag)]
        return []

    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=lead_long,
            rootConversationId=lead_long,
            toolCall={"id": "t_s1_l", "name": "run_command", "args": {"CommandLine": "echo lead"}},
            result="Command exited with code 0.",
        ),
        cfg_s1,
        evaluator=_s1_eval,
    )
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=child_long,
            rootConversationId=lead_long,
            toolCall={"id": "t_s1_c", "name": "run_command", "args": {"CommandLine": "echo child"}},
            result="Command exited with code 0.",
        ),
        cfg_s1,
        evaluator=_s1_eval,
    )
    child_pre = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_long,
            rootConversationId=lead_long,
            lastUserInput="continue child",
        ),
        cfg_s1,
        evaluator=_s1_eval,
    )
    lead_pre = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=lead_long,
            rootConversationId=lead_long,
            lastUserInput="continue lead",
        ),
        cfg_s1,
        evaluator=_s1_eval,
    )
    child_msgs = [s["systemMessage"]["systemMessage"] for s in child_pre.get("injectSteps", [])]
    lead_msgs = [s["systemMessage"]["systemMessage"] for s in lead_pre.get("injectSteps", [])]
    assert child_msgs == ["CHILD-ONLY-DIRECTIVE"]
    assert lead_msgs == ["LEAD-ONLY-DIRECTIVE"]

    # ── 9. R29-N1: Explicit-lead SessionStart persists role="lead" & bootstrappedSessionInit=True ──
    for idx_n1, exp_kwargs in enumerate(
        ({"agentType": "pact-orchestrator"}, {"role": "lead"}), start=1
    ):
        st_n1 = r29_root / f"st-r29-n1-{idx_n1}"
        conv_n1 = f"exp-lead-conv-{idx_n1}"
        seen_events: list[tuple[str, str]] = []

        def _n1_eval(ev: EventV1, _seen: list[tuple[str, str]] = seen_events) -> list[Directive]:
            _seen.append((ev.kind, ev.actor.role))
            return []

        cfg_n1 = BridgeConfig(
            mode="shadow",
            enforce_gates=(),
            default_role="unknown",
            state_root=st_n1,
            warm_worker=False,
        )
        handle_hook_payload(
            _base_frame(
                "SessionStart",
                conversationId=conv_n1,
                rootConversationId=conv_n1,
                **exp_kwargs,
            ),
            cfg_n1,
            evaluator=_n1_eval,
        )
        assert seen_events == [("session.start", "lead")]
        roles_doc_n1 = json.loads(roles_state_path(st_n1).read_text(encoding="utf-8"))
        assert roles_doc_n1["sessions"][conv_n1]["role"] == "lead"
        assert roles_doc_n1["sessions"][conv_n1]["bootstrappedSessionInit"] is True

        # Subsequent untyped PreToolUse stays role="lead"
        handle_hook_payload(
            _base_frame(
                "PreToolUse",
                conversationId=conv_n1,
                rootConversationId=conv_n1,
                toolCall={"id": f"t_n1_{idx_n1}", "name": "run_command", "args": {"CommandLine": "ls"}},
            ),
            cfg_n1,
            evaluator=_n1_eval,
        )
        assert ("tool.pre", "lead") in seen_events

        # Subsequent untyped PreInvocation("/pact-bootstrap") does NOT emit duplicate late session.start
        handle_hook_payload(
            _base_frame(
                "PreInvocation",
                conversationId=conv_n1,
                rootConversationId=conv_n1,
                lastUserInput="/pact-bootstrap",
            ),
            cfg_n1,
            evaluator=_n1_eval,
        )
        assert sum(1 for kind, _r in seen_events if kind == "session.start") == 1


# ─── Cycle 30 Regressions (R30-S2, R30-N2) ──────────────────────────────────


def test_cycle30_claude_md_gate_scoping_and_64char_key_hashing(tmp_path: Path) -> None:
    """R30-S2 gate-scoped CLAUDE.md simulation failures & R30-N2 64-char non-alnum key hashing."""
    from pact_harness.adapters import antigravity as ag_mod
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    # ── 10. R30-S2: CLAUDE.md simulation failures are gate-scoped (pin_caps_gate / pin_staleness_gate) ──
    r30_root = tmp_path / "r30-s2"
    repo_r30 = r30_root / "repo"
    repo_r30.mkdir(parents=True)
    _init_git_repo(repo_r30)
    outside_r30 = r30_root / "outside.md"
    outside_r30.write_text("# Outside\n- Pin 1\n- Pin 2\n", encoding="utf-8")
    (repo_r30 / ".claude").mkdir()
    sym_claude_r30 = repo_r30 / ".claude" / "CLAUDE.md"
    sym_claude_r30.symlink_to(outside_r30)

    r30_append_frame = _base_frame(
        "PreToolUse",
        conversationId="r30-s2-conv-1",
        rootConversationId="r30-s2-conv-1",
        cwd=str(repo_r30),
        workspacePaths=[str(repo_r30)],
        toolCall={
            "id": "t_r30_app",
            "name": "write_file",
            "args": {"Path": str(sym_claude_r30), "Content": "- Pin 3\n", "Append": True},
        },
    )
    r30_edit_frame = _base_frame(
        "PreToolUse",
        conversationId="r30-s2-conv-1",
        rootConversationId="r30-s2-conv-1",
        cwd=str(repo_r30),
        workspacePaths=[str(repo_r30)],
        toolCall={
            "id": "t_r30_ed",
            "name": "edit_file",
            "args": {
                "Path": str(sym_claude_r30),
                "Edits": [
                    {"Target": "- Pin 1", "Replacement": "- Pin 1 (v2)"},
                    {"Target": "- Pin 2", "Replacement": "- Pin 2 (v2)"},
                ],
            },
        },
    )

    # Adapter raises ClaudeMdSimulationError (subclass of ValueError) when simulate_claude_md=True,
    # and skips disk reads when simulate_claude_md=False.
    for r30_frame in (r30_append_frame, r30_edit_frame):
        with pytest.raises(ag_mod.ClaudeMdSimulationError, match="symlinked CLAUDE.md"):
            AntigravityAdapter().normalize_events(r30_frame, default_role="lead")
        raw_evs = AntigravityAdapter().normalize_events(
            r30_frame, default_role="lead", simulate_claude_md=False
        )
        assert len(raw_evs) == 1 and raw_evs[0].kind == "tool.pre"

    # (a) Default mode="shadow", enforce_gates=("git_commit_check",) allows + records shadow log
    st_r30_shadow = r30_root / "st-shadow"
    cfg_r30_shadow = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_r30_shadow,
        python=sys.executable,
        warm_worker=False,
    )
    for r30_frame in (r30_append_frame, r30_edit_frame):
        res_sh = handle_hook_payload(r30_frame, cfg_r30_shadow, evaluator=lambda _ev: [])
        assert res_sh == {"decision": "allow"}
    shadow_log_p = bridge_mod.harness_state_dir(st_r30_shadow) / bridge_mod.SHADOW_LOG_FILENAME
    assert shadow_log_p.is_file()
    shadow_entries = [
        json.loads(line)
        for line in shadow_log_p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(shadow_entries) == 2
    assert all(e["gate"] == "pin_caps_gate" for e in shadow_entries)
    assert all("symlinked CLAUDE.md" in e["reason"] for e in shadow_entries)

    # (b) Explicit pin_caps_gate="off", pin_staleness_gate="off" allows + records ZERO shadow log
    st_r30_off = r30_root / "st-off"
    cfg_r30_off = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"pin_caps_gate": "off", "pin_staleness_gate": "off"},
        default_role="lead",
        plugin_root=plugin_root(),
        state_root=st_r30_off,
        python=sys.executable,
        warm_worker=False,
    )
    for r30_frame in (r30_append_frame, r30_edit_frame):
        res_off = handle_hook_payload(r30_frame, cfg_r30_off, evaluator=lambda _ev: [])
        assert res_off == {"decision": "allow"}
    assert not (bridge_mod.harness_state_dir(st_r30_off) / bridge_mod.SHADOW_LOG_FILENAME).exists()

    # (c) Enforcing pin_caps_gate, pin_staleness_gate, or global mode="enforce" fails closed with deny
    for enf_label, enf_cfg in (
        (
            "pin_caps_gate",
            BridgeConfig(
                mode="shadow",
                enforce_gates=("pin_caps_gate",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=r30_root / "st-enf-caps",
                python=sys.executable,
                warm_worker=False,
            ),
        ),
        (
            "pin_staleness_gate",
            BridgeConfig(
                mode="shadow",
                enforce_gates=("pin_staleness_gate",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=r30_root / "st-enf-stale",
                python=sys.executable,
                warm_worker=False,
            ),
        ),
        (
            "mode_enforce",
            BridgeConfig(
                mode="enforce",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=r30_root / "st-enf-all",
                python=sys.executable,
                warm_worker=False,
            ),
        ),
    ):
        for r30_frame in (r30_append_frame, r30_edit_frame):
            res_enf = handle_hook_payload(r30_frame, enf_cfg, evaluator=lambda _ev: [])
            assert res_enf["decision"] == "deny", (enf_label, res_enf)
            assert "symlinked CLAUDE.md" in res_enf["reason"], (enf_label, res_enf)

    # (d) Other enforced PreToolUse gates (e.g. bootstrap_gate) STILL evaluate on symlinked CLAUDE.md
    # when pin gates are "off" OR "shadow" (never bypassed!).
    for pin_mode_lbl, pin_gates_map in (
        ("pin_off", {"pin_caps_gate": "off", "pin_staleness_gate": "off"}),
        ("pin_shadow", {}),
    ):
        st_r30_bg = r30_root / f"st-bg-{pin_mode_lbl}"
        cfg_r30_bg = BridgeConfig(
            mode="shadow",
            enforce_gates=("bootstrap_gate",),
            gates=pin_gates_map,
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=st_r30_bg,
            python=sys.executable,
            warm_worker=False,
        )
        seen_bg: list[str] = []

        def _bg_eval(ev: EventV1, _seen: list[str] = seen_bg) -> list[Directive]:
            _seen.append(ev.tool.canonical if ev.tool else ev.kind)
            return [Directive.deny("Bootstrap required before editing.", rule="bootstrap_gate")]

        for r30_frame in (r30_append_frame, r30_edit_frame):
            res_bg = handle_hook_payload(r30_frame, cfg_r30_bg, evaluator=_bg_eval)
            assert res_bg["decision"] == "deny", (pin_mode_lbl, res_bg)
            assert "Bootstrap required" in res_bg["reason"], (pin_mode_lbl, res_bg)
        assert seen_bg == ["Write", "Edit"], (pin_mode_lbl, seen_bg)

    # ── 11. R30-N2: 64-char leaves starting with non-ASCII-alnum hash instead of dropping char 64 ──
    st_r30_n2 = r30_root / "st-r30-n2"
    id_u1 = "_" + "a" * 62 + "1"
    id_u2 = "_" + "a" * 62 + "2"
    id_na1 = "\u00e9" + "a" * 62 + "1"
    id_na2 = "\u00e9" + "a" * 62 + "2"
    id_alnum64 = "a" * 63 + "1"
    assert len(id_u1) == len(id_u2) == len(id_na1) == len(id_na2) == len(id_alnum64) == 64
    k_u1 = bridge_mod._role_session_key(id_u1)
    k_u2 = bridge_mod._role_session_key(id_u2)
    assert k_u1 != k_u2 and len(k_u1) <= 64 and len(k_u2) <= 64
    assert pending_queue_path(st_r30_n2, id_u1) != pending_queue_path(st_r30_n2, id_u2)
    assert bridge_mod._role_session_key(id_na1) != bridge_mod._role_session_key(id_na2)
    assert pending_queue_path(st_r30_n2, id_na1) != pending_queue_path(st_r30_n2, id_na2)
    # Backward compatibility: ASCII-alnum-leading 64-char leaf keeps exact key
    assert bridge_mod._role_session_key(id_alnum64) == id_alnum64


# ─── Cycle 32–33 Regressions (R32-S3, R33-S4, R33-S5, R33-N1) ───────────────


def test_cycle32_and_cycle33_spawn_extraction_inbox_mode_and_teammate_identity(
    tmp_path: Path,
) -> None:
    """R32-S3, R33-S4, R33-S5, and R33-N1 regressions."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    r29_root = tmp_path
    repo_r29 = tmp_path / "repo-r33"
    repo_r29.mkdir()

    # ── 12. R32-S3: Whole-JSON string result in _extract_spawned_child_ids returns [] immediately (no Tier-2 regex bleed) ──
    r32_parent = "aa320001-1111-4111-8111-000000000001"
    r32_err_obj = {
        "status": "error",
        "conversationId": r32_parent,
        "error": "Refused prompt referencing conversation_id: deadbeef-1111-4222-8333-444444444444",
    }
    assert bridge_mod._extract_spawned_child_ids(r32_err_obj, exclude_id=r32_parent) == []
    assert (
        bridge_mod._extract_spawned_child_ids(
            json.dumps(r32_err_obj), exclude_id=r32_parent
        )
        == []
    )
    assert (
        bridge_mod._extract_spawned_child_ids(
            json.dumps([r32_err_obj]), exclude_id=r32_parent
        )
        == []
    )

    # ── 13. R33-S4: Pure-NDJSON zero-bleed & Tier 1a JSON list[str] parity in _extract_spawned_child_ids ──
    r33_child = "c1c10001-1111-4111-8111-000000000001"
    r33_summary_obj = {"status": "summary", "note": "no child spawned"}
    pure_ndjson_bleed = f"{json.dumps(r32_err_obj)}\n{json.dumps(r33_summary_obj)}\n"
    assert (
        bridge_mod._extract_spawned_child_ids(pure_ndjson_bleed, exclude_id=r32_parent)
        == []
    )
    pure_ndjson_with_child = (
        f"{json.dumps(r32_err_obj)}\n{json.dumps({'conversationId': r33_child})}\n"
    )
    assert bridge_mod._extract_spawned_child_ids(
        pure_ndjson_with_child, exclude_id=r32_parent
    ) == [r33_child]
    assert bridge_mod._extract_spawned_child_ids(
        json.dumps([f"Spawned child conversation id: {r33_child}"]),
        exclude_id=r32_parent,
    ) == [r33_child]
    assert (
        bridge_mod._extract_spawned_child_ids(
            json.dumps([json.dumps(r32_err_obj)]), exclude_id=r32_parent
        )
        == []
    )

    # ── 14. R33-S5: record_team_member enforces strict 0o600 on existing inboxes/<member>.json ──
    st_r33_s5 = r29_root / "st-r33-s5"
    ensure_team(st_r33_s5, team_name="session-r33s5", session_id="sess-r33s5", cwd=str(repo_r29))
    s5_team_dir = st_r33_s5 / "teams" / "session-r33s5"
    s5_cfg_path = s5_team_dir / "config.json"
    s5_inbox_path = s5_team_dir / "inboxes" / "coder.json"
    s5_before_bytes = s5_cfg_path.read_bytes()
    s5_inbox_path.write_text('{"name":"coder","team":"session-r33s5","messages":[]}\n', encoding="utf-8")
    os.chmod(s5_inbox_path, 0o644)
    with pytest.raises(UnsafeStatePathError, match="overly permissive inbox file"):
        record_team_member(
            st_r33_s5,
            team_name="session-r33s5",
            session_id="sess-r33s5",
            cwd=str(repo_r29),
            name="coder",
            agent_type="pact-backend-coder",
        )
    assert s5_cfg_path.read_bytes() == s5_before_bytes
    os.chmod(s5_inbox_path, 0o600)
    s5_updated = record_team_member(
        st_r33_s5,
        team_name="session-r33s5",
        session_id="sess-r33s5",
        cwd=str(repo_r29),
        name="coder",
        agent_type="pact-backend-coder",
    )
    assert s5_updated is not None
    assert any(m.get("name") == "coder" for m in s5_updated["members"])

    # ── 15. R33-N1: Explicit parentConversationId / teammate frames inject teamName & sanitize agentType ──
    st_r33_n1 = r29_root / "st-r33-n1"
    cfg_r33_n1 = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        default_role="unknown",
        state_root=st_r33_n1,
        warm_worker=False,
    )
    seen_r33_events: list[EventV1] = []

    def _r33_n1_eval(ev: EventV1) -> list[Directive]:
        seen_r33_events.append(ev)
        return []

    expected_parent_team = bridge_mod.resolve_session_team_name(
        st_r33_n1, "lead-aaaa", str(repo_r29)
    )
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId="child-1111",
            parentConversationId="lead-aaaa",
            cwd=str(repo_r29),
            workspacePaths=[str(repo_r29)],
            toolCall={"id": "t_r33_p1", "name": "run_command", "args": {"CommandLine": "ls"}},
        ),
        cfg_r33_n1,
        evaluator=_r33_n1_eval,
    )
    assert len(seen_r33_events) == 1
    assert seen_r33_events[-1].actor.role == "teammate"
    assert seen_r33_events[-1].team is not None
    assert seen_r33_events[-1].team.name == expected_parent_team

    # Explicit teamName on parentConversationId frame is preserved (not overwritten)
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId="child-1111",
            parentConversationId="lead-aaaa",
            teamName="explicit-team-r33",
            cwd=str(repo_r29),
            workspacePaths=[str(repo_r29)],
            toolCall={"id": "t_r33_p2", "name": "run_command", "args": {"CommandLine": "ls"}},
        ),
        cfg_r33_n1,
        evaluator=_r33_n1_eval,
    )
    assert seen_r33_events[-1].team is not None
    assert seen_r33_events[-1].team.name == "explicit-team-r33"

    # Explicit non-lead agentType (non-subagent explicit-identity branch) injects teamName and sanitizes agentType
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId="lead-aaaa",
            rootConversationId="lead-aaaa",
            agentType="  pact-backend-coder  ",
            cwd=str(repo_r29),
            workspacePaths=[str(repo_r29)],
            toolCall={"id": "t_r33_p3", "name": "run_command", "args": {"CommandLine": "ls"}},
        ),
        cfg_r33_n1,
        evaluator=_r33_n1_eval,
    )
    assert seen_r33_events[-1].actor.role == "teammate"
    assert seen_r33_events[-1].actor.type == "pact-backend-coder"
    assert seen_r33_events[-1].team is not None
    assert seen_r33_events[-1].team.name == expected_parent_team

    # NIT-R34-01: Explicit role="teammate" (non-subagent branch, no parentConversationId,
    # no teamName) also injects teamName via _payload_with_default_team(root_id).
    handle_hook_payload(
        _base_frame(
            "PreToolUse",
            conversationId="lead-aaaa",
            rootConversationId="lead-aaaa",
            role="teammate",
            cwd=str(repo_r29),
            workspacePaths=[str(repo_r29)],
            toolCall={"id": "t_r34_p4", "name": "run_command", "args": {"CommandLine": "ls"}},
        ),
        cfg_r33_n1,
        evaluator=_r33_n1_eval,
    )
    assert seen_r33_events[-1].actor.role == "teammate"
    assert seen_r33_events[-1].team is not None
    assert seen_r33_events[-1].team.name == expected_parent_team


# ─── Cycle 36–37 Regressions (R36-S1, R36-S2, R36-N1, R37-S1, R37-N1/N2) ────


def _setup_worktree_board_fixture(base: Path) -> dict[str, Any]:
    """Create an isolated worktree repo + Antigravity MCP board fixture for drain tests."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_r36_mod

    st_r36_s2 = base / "st-r36-s2"
    repo_wt = base / "repo-r36-wt"
    wt_dir = repo_wt / ".worktrees" / "feat-sub"
    wt_dir.mkdir(parents=True)
    root_sid_wt = "bb360001-1111-4111-8111-000000000001"
    child_wt_sid = "cc360002-2222-4222-8222-000000000002"

    parent_ctx_dir = (
        st_r36_s2
        / "pact-sessions"
        / bridge_mod._project_slug(str(repo_wt))
        / root_sid_wt
    )
    parent_ctx_dir.mkdir(parents=True)
    (parent_ctx_dir / "pact-session-context.json").write_text(
        json.dumps({"team_name": "custom-parent-team"}), encoding="utf-8"
    )

    board_wt = board_r36_mod.Board(st_r36_s2, namespace="antigravity")
    wt_team = board_wt.create_team(
        project_dir=str(repo_wt),
        session_id=root_sid_wt,
        team="custom-parent-team",
    )
    wt_lead_ctx = {
        "project_dir": str(repo_wt),
        "session_id": root_sid_wt,
        "team": wt_team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": wt_team["token"]},
    }
    board_wt.add_member(wt_lead_ctx, name="coder-wt", agent_type="pact-backend-coder")
    claim_lead_role(
        st_r36_s2,
        session_id=root_sid_wt,
        project_dir=str(repo_wt),
        mark_session_init=True,
        root_session_id=root_sid_wt,
    )
    record_spawned_children(
        st_r36_s2,
        root_session_id=root_sid_wt,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-wt"}],
        result_text=json.dumps({"conversationId": child_wt_sid}),
        project_dir=str(repo_wt),
    )
    cfg_wt = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        default_role="unknown",
        state_root=st_r36_s2,
        warm_worker=False,
    )
    return {
        "st_r36_s2": st_r36_s2,
        "repo_wt": repo_wt,
        "wt_dir": wt_dir,
        "root_sid_wt": root_sid_wt,
        "child_wt_sid": child_wt_sid,
        "board_wt": board_wt,
        "wt_lead_ctx": wt_lead_ctx,
        "cfg_wt": cfg_wt,
    }


def test_cycle36_s1_spawn_extraction_multi_id_and_wrapper_fallthrough(
    tmp_path: Path,
) -> None:
    """R36-S1: multi-ID child dicts, wrapper IDs, and alias fallthrough."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    r29_root = tmp_path
    repo_r29 = tmp_path / "repo-r36-s1"
    repo_r29.mkdir()

    # ── 16. R36-S1: Multi-ID child dicts, wrapper IDs, and alias fallthrough in _extract_spawned_child_ids ──
    r36_lead = "aa360000-1111-4111-8111-000000000000"
    multi_id_payload = {
        "subagents": [
            {"name": "backend-coder", "conversationId": "child-conv-1", "agent_id": "agent-slot-1"},
            {"name": "frontend-coder", "conversationId": "child-conv-2", "agent_id": "agent-slot-2"},
        ]
    }
    assert bridge_mod._extract_spawned_child_ids(multi_id_payload, exclude_id=r36_lead) == [
        "child-conv-1",
        "child-conv-2",
    ]
    assert bridge_mod._extract_spawned_child_ids(
        json.dumps(multi_id_payload), exclude_id=r36_lead
    ) == ["child-conv-1", "child-conv-2"]

    st_r36_s1 = r29_root / "st-r36-s1"
    recorded_s1 = record_spawned_children(
        st_r36_s1,
        root_session_id=r36_lead,
        child_specs=[
            {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
            {"TypeName": "pact-frontend-coder", "Name": "frontend-coder"},
        ],
        result_text=json.dumps(multi_id_payload),
        project_dir=str(repo_r29),
    )
    assert recorded_s1 == ["child-conv-1", "child-conv-2"]
    roles_s1 = json.loads(roles_state_path(st_r36_s1).read_text(encoding="utf-8"))["sessions"]
    assert roles_s1["child-conv-1"]["agentType"] == "pact-backend-coder"
    assert roles_s1["child-conv-1"]["agentName"] == "backend-coder"
    assert roles_s1["child-conv-2"]["agentType"] == "pact-frontend-coder"
    assert roles_s1["child-conv-2"]["agentName"] == "frontend-coder"
    assert "agent-slot-1" not in roles_s1 and "agent-slot-2" not in roles_s1

    # Wrapper top-level sessionId alongside subagents[] is skipped (no slot shift)
    wrapper_payload = {
        "sessionId": "wrapper-sess-999",
        "subagents": [{"conversationId": "c1-r36"}, {"conversationId": "c2-r36"}],
    }
    assert bridge_mod._extract_spawned_child_ids(wrapper_payload, exclude_id=r36_lead) == [
        "c1-r36",
        "c2-r36",
    ]
    assert bridge_mod._extract_spawned_child_ids(
        json.dumps(wrapper_payload), exclude_id=r36_lead
    ) == ["c1-r36", "c2-r36"]

    # Empty subagents[] still allows leaf ID extraction
    assert bridge_mod._extract_spawned_child_ids(
        {"conversationId": "leaf-only-r36", "subagents": []}, exclude_id=r36_lead
    ) == ["leaf-only-r36"]

    # Excluded parent ID or placeholder in an earlier alias key falls through to next valid alias
    assert bridge_mod._extract_spawned_child_ids(
        {"conversationId": r36_lead, "agent_id": "child-real-1"}, exclude_id=r36_lead
    ) == ["child-real-1"]
    assert bridge_mod._extract_spawned_child_ids(
        {"conversationId": "unknown", "agent_id": "child-real-2"}, exclude_id=r36_lead
    ) == ["child-real-2"]


def test_cycle36_worktree_board_drain_roundtrip_and_missing_board(tmp_path: Path) -> None:
    """R36-S2 persisted projectDir round-trip & R36-N1 silent state_not_found vs malformed board."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    r29_root = tmp_path

    # ── 17. R36-S2: Persisted projectDir round-trip for worktree teammates (board drain + ack + session context) ──
    from pact_harness.mcp import board as board_r36_mod

    assert bridge_mod._sanitize_project_dir("relative/path") is None
    assert bridge_mod._sanitize_project_dir("/tmp/bad/../escape") is None
    assert bridge_mod._sanitize_project_dir("/tmp/bad\npath") is None
    assert bridge_mod._sanitize_project_dir("/tmp/bad\x00path") is None

    st_r36_s2 = r29_root / "st-r36-s2"
    repo_wt = r29_root / "repo-r36-wt"
    wt_dir = repo_wt / ".worktrees" / "feat-sub"
    wt_dir.mkdir(parents=True)
    root_sid_wt = "bb360001-1111-4111-8111-000000000001"
    child_wt_sid = "cc360002-2222-4222-8222-000000000002"
    child_race_sid = "dd360003-3333-4333-8333-000000000003"

    # Persist parent session context with custom team name under repo_wt slug
    parent_ctx_dir = (
        st_r36_s2
        / "pact-sessions"
        / bridge_mod._project_slug(str(repo_wt))
        / root_sid_wt
    )
    parent_ctx_dir.mkdir(parents=True)
    (parent_ctx_dir / "pact-session-context.json").write_text(
        json.dumps({"team_name": "custom-parent-team"}), encoding="utf-8"
    )

    board_wt = board_r36_mod.Board(st_r36_s2, namespace="antigravity")
    wt_team = board_wt.create_team(
        project_dir=str(repo_wt),
        session_id=root_sid_wt,
        team="custom-parent-team",
    )
    wt_lead_ctx = {
        "project_dir": str(repo_wt),
        "session_id": root_sid_wt,
        "team": wt_team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": wt_team["token"]},
    }
    board_wt.add_member(wt_lead_ctx, name="coder-wt", agent_type="pact-backend-coder")
    board_wt.add_member(wt_lead_ctx, name="coder-race", agent_type="pact-backend-coder")
    board_wt.send_message(wt_lead_ctx, to="coder-wt", message="Worktree task msg 1")
    board_wt.send_message(wt_lead_ctx, to="coder-race", message="Race worktree msg")

    claim_lead_role(
        st_r36_s2,
        session_id=root_sid_wt,
        project_dir=str(repo_wt),
        mark_session_init=True,
        root_session_id=root_sid_wt,
    )
    record_spawned_children(
        st_r36_s2,
        root_session_id=root_sid_wt,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-wt"}],
        result_text=json.dumps({"conversationId": child_wt_sid}),
        project_dir=str(repo_wt),
    )

    cfg_wt = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        default_role="unknown",
        state_root=st_r36_s2,
        warm_worker=False,
    )
    seen_wt_events: list[EventV1] = []
    err_wt_1 = io.StringIO()
    res_wt_1 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_wt_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="start worktree task",
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda ev: (seen_wt_events.append(ev), [])[1],
        stderr=err_wt_1,
    )
    assert err_wt_1.getvalue() == ""
    assert seen_wt_events[-1].team is not None
    assert seen_wt_events[-1].team.name == "custom-parent-team"
    wt_msgs_1 = [s["systemMessage"]["systemMessage"] for s in res_wt_1.get("injectSteps", [])]
    assert any("Worktree task msg 1" in m for m in wt_msgs_1)

    # Second turn from worktree sees 0 unread messages (proving ack ran against repo_wt!)
    err_wt_2 = io.StringIO()
    res_wt_2 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_wt_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="second turn",
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_wt_2,
    )
    assert err_wt_2.getvalue() == ""
    assert res_wt_2.get("injectSteps", []) == []

    # Pre-spawn race: child SessionStart from worktree BEFORE record_spawned_children inherits
    # lead's projectDir & parent team; then after record_spawned_children, PreInvocation drains & acks.
    seen_race_events: list[EventV1] = []
    err_race_ss = io.StringIO()
    handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=child_race_sid,
            rootConversationId=root_sid_wt,
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda ev: (seen_race_events.append(ev), [])[1],
        stderr=err_race_ss,
    )
    assert err_race_ss.getvalue() == ""
    assert seen_race_events[-1].team is not None
    assert seen_race_events[-1].team.name == "custom-parent-team"

    record_spawned_children(
        st_r36_s2,
        root_session_id=root_sid_wt,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-race"}],
        result_text=json.dumps({"conversationId": child_race_sid}),
        project_dir=str(repo_wt),
    )
    err_race_pre1 = io.StringIO()
    res_race_pre1 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_race_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="race turn 1",
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_race_pre1,
    )
    assert err_race_pre1.getvalue() == ""
    race_msgs_1 = [s["systemMessage"]["systemMessage"] for s in res_race_pre1.get("injectSteps", [])]
    assert any("Race worktree msg" in m for m in race_msgs_1)

    res_race_pre2 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_race_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="race turn 2",
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
    )
    assert res_race_pre2.get("injectSteps", []) == []

    # ── 18. R36-N1: Silent state_not_found on boardless Project B; malformed board still logs to stderr ──
    st_r36_n1 = r29_root / "st-r36-n1"
    proj_a = r29_root / "proj-a-board"
    proj_b = r29_root / "proj-b-noboard"
    proj_a.mkdir()
    proj_b.mkdir()
    board_a = board_r36_mod.Board(st_r36_n1, namespace="antigravity")
    board_a.create_team(project_dir=str(proj_a), session_id="sess-proj-a", team="team-a")

    cfg_r36_n1 = BridgeConfig(
        mode="shadow",
        enforce_gates=(),
        default_role="lead",
        state_root=st_r36_n1,
        warm_worker=False,
    )
    err_proj_b = io.StringIO()
    handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId="sess-proj-b",
            rootConversationId="sess-proj-b",
            lastUserInput="hello project b",
            cwd=str(proj_b),
            workspacePaths=[str(proj_b)],
        ),
        cfg_r36_n1,
        evaluator=lambda _ev: [],
        stderr=err_proj_b,
    )
    assert err_proj_b.getvalue() == ""

    # Corrupt Project A's board state -> genuine error still logs on both primary and fallback paths
    board_a_files = list((st_r36_n1 / "antigravity" / "board" / "projects").rglob("state.json"))
    assert board_a_files, "expected Project A board state.json"
    board_a_files[0].write_text("{corrupt-json", encoding="utf-8")

    err_proj_a_corrupt = io.StringIO()
    handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId="sess-proj-a",
            rootConversationId="sess-proj-a",
            lastUserInput="hello corrupt a",
            cwd=str(proj_a),
            workspacePaths=[str(proj_a)],
        ),
        cfg_r36_n1,
        evaluator=lambda _ev: [],
        stderr=err_proj_a_corrupt,
    )
    assert "board drain skipped" in err_proj_a_corrupt.getvalue()

    # Fallback to corrupt Project A from boardless Project B also logs (not swallowed!)
    err_fb_corrupt = io.StringIO()
    fb_steps, fb_ack = bridge_mod._drain_board_messages(
        st_r36_n1,
        project_dir=str(proj_b),
        fallback_project_dir=str(proj_a),
        board_session_id="sess-proj-a",
        role="lead",
        agent_type=LEAD_AGENT_TYPE,
        agent_name=None,
        stderr=err_fb_corrupt,
    )
    assert fb_steps == [] and fb_ack is None
    assert "board drain skipped" in err_fb_corrupt.getvalue()


def test_cycle37_spawn_extraction_wrapper_suppression_and_spec_normalization() -> None:
    """R37-S1 slot-aware wrapper suppression/bare UUIDs/depth-7 & R37-N1 whitespace-aware _spec_type_and_name."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    # ── 19. R37-S1: Slot-aware wrapper suppression, bare UUID child lists, and depth-7 alignment ──
    u1_r37 = "11111111-1111-4111-8111-111111111111"
    u2_r37 = "22222222-2222-4222-8222-222222222222"
    root_u_r37 = "99999999-9999-4999-8999-999999999999"

    # Metadata string lists & metadata dicts without ID keys do NOT suppress outer ID
    assert bridge_mod._extract_spawned_child_ids(
        {"conversationId": u1_r37, "agents": ["pact-backend-coder"]},
        exclude_id=root_u_r37,
    ) == [u1_r37]
    assert bridge_mod._extract_spawned_child_ids(
        {"childConversationId": u1_r37, "workers": ["backend-coder"]},
        exclude_id=root_u_r37,
    ) == [u1_r37]
    assert bridge_mod._extract_spawned_child_ids(
        {"conversationId": u1_r37, "subagents": [{"name": "coder", "status": "running"}]},
        exclude_id=root_u_r37,
    ) == [u1_r37]

    # Bare canonical RFC-4122 UUIDs inside explicit child lists ARE extracted (nested too),
    # while non-UUID hyphenated words like "pact-backend-coder" are NOT.
    assert bridge_mod._extract_spawned_child_ids(
        {"subagents": [u1_r37, u2_r37]}, exclude_id=root_u_r37
    ) == [u1_r37, u2_r37]
    assert bridge_mod._extract_spawned_child_ids(
        {"subagents": [[u1_r37], [u2_r37]]}, exclude_id=root_u_r37
    ) == [u1_r37, u2_r37]
    assert bridge_mod._extract_spawned_child_ids(
        json.dumps({"subagents": [u1_r37, u2_r37]}), exclude_id=root_u_r37
    ) == [u1_r37, u2_r37]
    assert (
        bridge_mod._extract_spawned_child_ids(
            {"subagents": ["pact-backend-coder"]}, exclude_id=root_u_r37
        )
        == []
    )

    # Wrapper IDs stay suppressed when nested children carry recognized excluded ID slots
    assert (
        bridge_mod._extract_spawned_child_ids(
            {"conversationId": "wrapper-sess", "subagents": [{"conversationId": root_u_r37}]},
            exclude_id=root_u_r37,
        )
        == []
    )
    assert (
        bridge_mod._extract_spawned_child_ids(
            {"conversationId": "wrapper-sess", "subagents": [root_u_r37]},
            exclude_id=root_u_r37,
        )
        == []
    )
    assert (
        bridge_mod._extract_spawned_child_ids(
            {
                "conversationId": "wrapper-sess",
                "subagents": [f"Spawned conversation id: {root_u_r37}"],
            },
            exclude_id=root_u_r37,
        )
        == []
    )
    assert (
        bridge_mod._extract_spawned_child_ids(
            {
                "conversationId": "wrapper-sess",
                "subagents": [json.dumps({"conversationId": root_u_r37})],
            },
            exclude_id=root_u_r37,
        )
        == []
    )

    # Depth-7 wrapper: mapping at depth==7 does NOT enter untraversable depth==8 list and extracts u1
    depth7_wrapper = [
        {
            "subagents": [
                {
                    "subagents": [
                        {
                            "subagents": [
                                {
                                    "conversationId": u1_r37,
                                    "subagents": [{"conversationId": u2_r37}],
                                }
                            ]
                        }
                    ]
                }
            ]
        }
    ]
    assert bridge_mod._extract_spawned_child_ids(depth7_wrapper, exclude_id=root_u_r37) == [
        u1_r37
    ]

    # ── 20. R37-N1: Whitespace-aware _spec_type_and_name (preserves lead-persona filtering) ──
    assert bridge_mod._spec_type_and_name(
        {
            "TypeName": "   ",
            "subagent_type": "pact-backend-coder",
            "Name": "   ",
            "name": "coder-1",
        }
    ) == ("pact-backend-coder", "coder-1")
    assert bridge_mod._spec_type_and_name(
        {"TypeName": "pact-orchestrator", "subagent_type": "pact-backend-coder"}
    ) == (None, None)
    assert bridge_mod._spec_type_and_name(
        {"TypeName": "\t\n", "agent_type": "pact-architect", "Role": "  ", "role": "arch-1"}
    ) == ("pact-architect", "arch-1")


def test_cycle37_explicit_identity_worktree_teammate_and_deleted_worktree_fallback(
    tmp_path: Path,
) -> None:
    """MIN-R37-01 & R37-N2: explicit-identity worktree teammate & deleted-worktree fallback."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    fx = _setup_worktree_board_fixture(tmp_path)
    st_r36_s2 = fx["st_r36_s2"]
    repo_wt = fx["repo_wt"]
    wt_dir = fx["wt_dir"]
    root_sid_wt = fx["root_sid_wt"]
    child_wt_sid = fx["child_wt_sid"]
    board_wt = fx["board_wt"]
    wt_lead_ctx = fx["wt_lead_ctx"]
    cfg_wt = fx["cfg_wt"]

    # ── 21. MIN-R37-01 & R37-N2: Explicit-identity worktree teammate & deleted-worktree fallback ──
    board_wt.add_member(wt_lead_ctx, name="coder-exp", agent_type="pact-backend-coder")
    board_wt.send_message(wt_lead_ctx, to="coder-exp", message="Explicit worktree msg 1")
    child_exp_sid = "ee370004-4444-4444-8444-000000000004"

    # Explicit-identity teammate with parentConversationId, NO record_spawned_children entry,
    # NO teamName -> resolves parent's custom team & drains/acks board message via _lookup_session_project_dir
    seen_exp_events: list[EventV1] = []
    err_exp_1 = io.StringIO()
    res_exp_1 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_exp_sid,
            parentConversationId=root_sid_wt,
            agentType="pact-backend-coder",
            agentName="coder-exp",
            lastUserInput="explicit worktree turn 1",
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda ev: (seen_exp_events.append(ev), [])[1],
        stderr=err_exp_1,
    )
    assert err_exp_1.getvalue() == ""
    assert seen_exp_events[-1].team is not None
    assert seen_exp_events[-1].team.name == "custom-parent-team"
    exp_msgs_1 = [s["systemMessage"]["systemMessage"] for s in res_exp_1.get("injectSteps", [])]
    assert any("Explicit worktree msg 1" in m for m in exp_msgs_1)

    err_exp_2 = io.StringIO()
    res_exp_2 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_exp_sid,
            parentConversationId=root_sid_wt,
            agentType="pact-backend-coder",
            agentName="coder-exp",
            lastUserInput="explicit worktree turn 2",
            cwd=str(wt_dir),
            workspacePaths=[str(wt_dir)],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_exp_2,
    )
    assert err_exp_2.getvalue() == ""
    assert res_exp_2.get("injectSteps", []) == []

    # R37-N2: Deleted worktree cwd (invalid_project) falls back silently to persisted projectDir
    wt_deleted = repo_wt / ".worktrees" / "cleaned-up-wt"
    wt_deleted.mkdir(parents=True)
    wt_deleted.rmdir()
    assert not wt_deleted.exists()
    board_wt.send_message(wt_lead_ctx, to="coder-wt", message="Post-cleanup msg")

    err_del_1 = io.StringIO()
    res_del_1 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_wt_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="after worktree cleanup",
            cwd=str(wt_deleted),
            workspacePaths=[str(wt_deleted)],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_del_1,
    )
    assert err_del_1.getvalue() == ""
    del_msgs_1 = [s["systemMessage"]["systemMessage"] for s in res_del_1.get("injectSteps", [])]
    assert any("Post-cleanup msg" in m for m in del_msgs_1)

    err_del_2 = io.StringIO()
    res_del_2 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_wt_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="after cleanup turn 2",
            cwd=str(wt_deleted),
            workspacePaths=[str(wt_deleted)],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_del_2,
    )
    assert err_del_2.getvalue() == ""
    assert res_del_2.get("injectSteps", []) == []

    # Non-existent dir with NO fallback still logs invalid_project to stderr
    err_no_fb = io.StringIO()
    no_fb_steps, no_fb_ack = bridge_mod._drain_board_messages(
        st_r36_s2,
        project_dir=str(wt_deleted),
        fallback_project_dir=None,
        board_session_id=root_sid_wt,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="coder-wt",
        stderr=err_no_fb,
    )
    assert no_fb_steps == [] and no_fb_ack is None
    assert "board drain skipped" in err_no_fb.getvalue()


# ─── Cycle 38–39 Regressions (R38-S2, R38-N1, R39-C-N2, R39-C-S2) ───────────


def test_cycle38_r38_s2_plugin_root_validation_and_cli_fail_closed(
    tmp_path: Path,
) -> None:
    """R38-S2 & MIN-R39-01: plugin_root / pluginRoot / --plugin-root dot-segment & direct-symlink parity."""
    r29_root = tmp_path

    # ── 22. R38-S2: Bridge plugin_root / pluginRoot / --plugin-root parity (dot segments & direct symlinks) ──
    r38_root = r29_root / "r38-s2"
    r38_mount_real = r38_root / "mount-real"
    r38_plugin_real = r38_mount_real / "pact-plugin"
    (r38_plugin_real / "hooks").mkdir(parents=True)
    r38_mount_sym = r38_root / "mount-sym"
    r38_mount_sym.symlink_to(r38_mount_real)
    r38_direct_sym = r38_root / "sym-plugin"
    r38_direct_sym.symlink_to(r38_plugin_real)
    r38_direct_sym_trailing = r38_root / "sym-plugin-space "
    r38_direct_sym_trailing.symlink_to(r38_plugin_real)

    # Real non-symlink pluginRoot underneath a symlinked parent mount directory IS accepted
    cfg_r38_mount_ok = BridgeConfig(plugin_root=r38_mount_sym / "pact-plugin")
    assert cfg_r38_mount_ok.plugin_root == r38_mount_sym / "pact-plugin"

    r38_off_cfg = r38_root / "off-config.json"
    r38_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}),
        encoding="utf-8",
    )
    r38_pre_stdin = json.dumps(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r38_s2", "name": "run_command", "args": {"CommandLine": "ls"}},
        )
    )
    for bad_lbl, bad_pr in (
        ("dotdot", f"{r38_plugin_real}/../pact-plugin"),
        ("dot", f"{r38_plugin_real}/."),
        ("direct_symlink", str(r38_direct_sym)),
        ("direct_symlink_trailing_space", str(r38_direct_sym_trailing)),
    ):
        with pytest.raises(ValueError):
            BridgeConfig(plugin_root=bad_pr)
        assert is_clean_hook_help_request(["--plugin-root", bad_pr, "--help"]) is False, bad_lbl
        bad_cfg_file = r38_root / f"bad-cfg-{bad_lbl}.json"
        bad_cfg_file.write_text(
            json.dumps({"mode": "off", "pluginRoot": bad_pr, "warmWorker": False}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            load_bridge_config(bad_cfg_file)

        # CLI --plugin-root override fails closed on PreToolUse EVEN under mode="off"
        out_r38 = io.StringIO()
        err_r38 = io.StringIO()
        rc_r38 = run_cli_hook(
            [
                "--config",
                str(r38_off_cfg),
                "--event",
                "PreToolUse",
                "--plugin-root",
                bad_pr,
            ],
            stdin=io.StringIO(r38_pre_stdin),
            stdout=out_r38,
            stderr=err_r38,
        )
        assert rc_r38 == 0, bad_lbl
        decision_r38 = json.loads(out_r38.getvalue())
        assert decision_r38["decision"] == "deny", (bad_lbl, decision_r38)
        assert "PACT harness unavailable" in decision_r38["reason"], (bad_lbl, decision_r38)

        # Duplicate override (--plugin-root <bad> --plugin-root <good>) MUST still fail closed (MIN-R39-01)
        out_r38_dup = io.StringIO()
        err_r38_dup = io.StringIO()
        rc_r38_dup = run_cli_hook(
            [
                "--config",
                str(r38_off_cfg),
                "--event",
                "PreToolUse",
                "--plugin-root",
                bad_pr,
                "--plugin-root",
                str(r38_plugin_real),
            ],
            stdin=io.StringIO(r38_pre_stdin),
            stdout=out_r38_dup,
            stderr=err_r38_dup,
        )
        assert rc_r38_dup == 0, bad_lbl
        decision_r38_dup = json.loads(out_r38_dup.getvalue())
        assert decision_r38_dup["decision"] == "deny", (bad_lbl, decision_r38_dup)
        assert "PACT harness unavailable" in decision_r38_dup["reason"], (bad_lbl, decision_r38_dup)

        # Bad pluginRoot inside pact-config.json also fails closed on PreToolUse even under mode="off"
        out_r38_cfg = io.StringIO()
        err_r38_cfg = io.StringIO()
        rc_r38_cfg = run_cli_hook(
            ["--config", str(bad_cfg_file), "--event", "PreToolUse"],
            stdin=io.StringIO(r38_pre_stdin),
            stdout=out_r38_cfg,
            stderr=err_r38_cfg,
        )
        assert rc_r38_cfg == 0, bad_lbl
        decision_r38_cfg = json.loads(out_r38_cfg.getvalue())
        assert decision_r38_cfg["decision"] == "deny", (bad_lbl, decision_r38_cfg)


def test_cycle38_r38_n1_and_cycle39_r39_c_n2_board_drain_candidate_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R38-N1 strict candidate-dir deduplication & R39-C-N2 whitespace-padded direct _drain_board_messages."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    fx = _setup_worktree_board_fixture(tmp_path)
    st_r36_s2 = fx["st_r36_s2"]
    repo_wt = fx["repo_wt"]
    root_sid_wt = fx["root_sid_wt"]
    child_wt_sid = fx["child_wt_sid"]
    board_wt = fx["board_wt"]
    wt_lead_ctx = fx["wt_lead_ctx"]
    cfg_wt = fx["cfg_wt"]

    # ── 23. R38-N1: Strict candidate-dir deduplication in _drain_board_messages ──
    # Non-existent /repo/missing/.. and relative "./" (when process CWD == repo) must NOT
    # collapse onto and drop safe_fallback="/repo" (draining & acking cleanly with stderr == "").
    bad_dotdot_cwd = f"{repo_wt}/missing/.."
    board_wt.send_message(wt_lead_ctx, to="coder-wt", message="R38-N1 dotdot fallback msg")
    err_r38_dd1 = io.StringIO()
    res_r38_dd1 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_wt_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="r38 dotdot turn 1",
            cwd=bad_dotdot_cwd,
            workspacePaths=[bad_dotdot_cwd],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_r38_dd1,
    )
    assert err_r38_dd1.getvalue() == ""
    dd1_msgs = [s["systemMessage"]["systemMessage"] for s in res_r38_dd1.get("injectSteps", [])]
    assert any("R38-N1 dotdot fallback msg" in m for m in dd1_msgs)

    err_r38_dd2 = io.StringIO()
    res_r38_dd2 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_wt_sid,
            rootConversationId=root_sid_wt,
            lastUserInput="r38 dotdot turn 2",
            cwd=bad_dotdot_cwd,
            workspacePaths=[bad_dotdot_cwd],
        ),
        cfg_wt,
        evaluator=lambda _ev: [],
        stderr=err_r38_dd2,
    )
    assert err_r38_dd2.getvalue() == ""
    assert res_r38_dd2.get("injectSteps", []) == []

    # Relative "./" when process CWD == repo_wt also drains & acks via safe_fallback="/repo"
    board_wt.send_message(wt_lead_ctx, to="coder-wt", message="R38-N1 rel-cwd fallback msg")
    with monkeypatch.context() as mp_r38_cwd:
        mp_r38_cwd.chdir(repo_wt)
        err_r38_rel1 = io.StringIO()
        res_r38_rel1 = handle_hook_payload(
            _base_frame(
                "PreInvocation",
                conversationId=child_wt_sid,
                rootConversationId=root_sid_wt,
                lastUserInput="r38 rel turn 1",
                cwd="./",
                workspacePaths=["./"],
            ),
            cfg_wt,
            evaluator=lambda _ev: [],
            stderr=err_r38_rel1,
        )
        assert err_r38_rel1.getvalue() == ""
        rel1_msgs = [
            s["systemMessage"]["systemMessage"] for s in res_r38_rel1.get("injectSteps", [])
        ]
        assert any("R38-N1 rel-cwd fallback msg" in m for m in rel1_msgs)

        err_r38_rel2 = io.StringIO()
        res_r38_rel2 = handle_hook_payload(
            _base_frame(
                "PreInvocation",
                conversationId=child_wt_sid,
                rootConversationId=root_sid_wt,
                lastUserInput="r38 rel turn 2",
                cwd="./",
                workspacePaths=["./"],
            ),
            cfg_wt,
            evaluator=lambda _ev: [],
            stderr=err_r38_rel2,
        )
        assert err_r38_rel2.getvalue() == ""
        assert res_r38_rel2.get("injectSteps", []) == []

    # Direct _drain_board_messages with invalid "/repo/missing/.." and fallback=None still logs!
    err_r38_dd_nofb = io.StringIO()
    dd_nofb_steps, dd_nofb_ack = bridge_mod._drain_board_messages(
        st_r36_s2,
        project_dir=bad_dotdot_cwd,
        fallback_project_dir=None,
        board_session_id=root_sid_wt,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="coder-wt",
        stderr=err_r38_dd_nofb,
    )
    assert dd_nofb_steps == [] and dd_nofb_ack is None
    assert "board drain skipped" in err_r38_dd_nofb.getvalue()

    # R39-C-N2: direct _drain_board_messages with whitespace-padded project_dir strips before appending
    board_wt.send_message(wt_lead_ctx, to="coder-wt", message="R39-C-N2 padded project_dir msg")
    err_r39_pad = io.StringIO()
    pad_steps, pad_ack = bridge_mod._drain_board_messages(
        st_r36_s2,
        project_dir=f" {repo_wt} ",
        fallback_project_dir=str(repo_wt),
        board_session_id=root_sid_wt,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="coder-wt",
        stderr=err_r39_pad,
    )
    assert err_r39_pad.getvalue() == ""
    assert any(
        "R39-C-N2 padded project_dir msg" in s["systemMessage"]["systemMessage"]
        for s in pad_steps
    )
    assert pad_ack is not None
    pad_ack()
    err_r39_pad2 = io.StringIO()
    pad_steps2, pad_ack2 = bridge_mod._drain_board_messages(
        st_r36_s2,
        project_dir=f" {repo_wt} ",
        fallback_project_dir=str(repo_wt),
        board_session_id=root_sid_wt,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="coder-wt",
        stderr=err_r39_pad2,
    )
    assert err_r39_pad2.getvalue() == ""
    assert pad_steps2 == [] and pad_ack2 is None


def test_cycle39_r39_c_s2_unverified_warm_socket_never_calls_evaluate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R39-C-S2: match is None never falls through directly to _call_warm()."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    r38_root = tmp_path
    repo_wt = tmp_path / "repo-r39"
    repo_wt.mkdir()

    # ── 24. R39-C-S2: match is None never falls through directly to _call_warm() ──
    with tempfile.TemporaryDirectory(prefix="pact-r39s2-", dir="/tmp") as r39_sock_root_str:
        r39_sock_root = Path(r39_sock_root_str)
        os.chmod(r39_sock_root, 0o700)
        r39_other_plugin = r38_root / "other-plugin-r39"
        (r39_other_plugin / "hooks").mkdir(parents=True)
        r39_benign_frame = _base_frame(
            "PreToolUse",
            cwd=str(repo_wt),
            workspacePaths=[str(repo_wt)],
            toolCall={"id": "t_r39_s2", "name": "run_command", "args": {"CommandLine": "echo ok"}},
        )
        r39_env_allow = EnvelopeV1(
            meta=EnvelopeMeta(hook="test", event="tool.pre", adapter="antigravity", tier=Tier.T2),
            directives=(Directive.allow(),),
        )

        # Build two dead sockets that yield _socket_matches_plugin_root(...) is None:
        # (a) absent .identity.json, (b) mismatched .identity.json with dead PID
        dead_no_ident = r39_sock_root / "dead-no-ident.sock"
        s_ni = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_ni.bind(str(dead_no_ident))
        os.chmod(dead_no_ident, 0o600)
        s_ni.close()

        dead_mismatch_ident = r39_sock_root / "dead-mismatch.sock"
        s_mm = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_mm.bind(str(dead_mismatch_ident))
        os.chmod(dead_mismatch_ident, 0o600)
        s_mm.close()
        mm_ident_path = bridge_mod.identity_record_path(dead_mismatch_ident)
        mm_ident_path.write_text(
            json.dumps({"pid": 999999999, "plugin_root": str(r39_other_plugin.resolve())}),
            encoding="utf-8",
        )
        os.chmod(mm_ident_path, 0o600)

        for case_lbl, dead_sock in (
            ("absent_identity", dead_no_ident),
            ("mismatched_dead_identity", dead_mismatch_ident),
        ):
            assert (
                bridge_mod._socket_matches_plugin_root(
                    dead_sock, plugin_root(), state_root=r39_sock_root / "st-chk"
                )
                is None
            ), case_lbl

            # (1) warm_worker=False (auto_spawn=False): NEVER calls WarmTransport.evaluate; falls back cold
            r39_eval_calls_off: list[str] = []
            with monkeypatch.context() as mp_r39_off:
                def _fail_if_eval(self: WarmTransport, *a: Any, **kw: Any) -> dict[str, Any]:
                    r39_eval_calls_off.append("evaluate")
                    raise AssertionError("WarmTransport.evaluate must NOT be called when match is None")

                mp_r39_off.setattr(WarmTransport, "evaluate", _fail_if_eval)
                err_r39_off = io.StringIO()
                cfg_r39_off = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_root(),
                    state_root=r39_sock_root / f"st-off-{case_lbl}",
                    python=sys.executable,
                    warm_socket=dead_sock,
                    warm_worker=False,
                )
                res_r39_off = handle_hook_payload(r39_benign_frame, cfg_r39_off, stderr=err_r39_off)
            assert r39_eval_calls_off == [], case_lbl
            assert res_r39_off == {"decision": "allow"}, (case_lbl, res_r39_off)
            assert (
                "pact-antigravity: warm worker unreachable; falling back to cold engine"
                in err_r39_off.getvalue()
            ), (case_lbl, err_r39_off.getvalue())

            # (2) warm_worker=True (auto_spawn=True) with _ensure_warm_worker -> False:
            # routes into _ensure_warm_worker() directly, NEVER calls WarmTransport.evaluate, falls back cold
            r39_trace_false: list[str] = []
            with monkeypatch.context() as mp_r39_f:
                mp_r39_f.setenv(WARM_ENV_VAR, "1")
                mp_r39_f.setattr(
                    bridge_mod,
                    "_ensure_warm_worker",
                    lambda *a, **kw: (r39_trace_false.append("ensure"), False)[1],
                )
                mp_r39_f.setattr(
                    WarmTransport,
                    "evaluate",
                    lambda self, *a, **kw: (
                        r39_trace_false.append("evaluate"),
                        {"type": "evaluate", "status": "ok", "envelope": r39_env_allow.to_dict()},
                    )[1],
                )
                err_r39_f = io.StringIO()
                cfg_r39_on = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_root(),
                    state_root=r39_sock_root / f"st-on-{case_lbl}",
                    python=sys.executable,
                    warm_socket=dead_sock,
                    warm_worker=True,
                )
                res_r39_f = handle_hook_payload(r39_benign_frame, cfg_r39_on, stderr=err_r39_f)
            assert r39_trace_false == ["ensure"], (case_lbl, r39_trace_false)
            assert res_r39_f == {"decision": "allow"}, (case_lbl, res_r39_f)
            assert (
                "pact-antigravity: warm worker auto-spawn timed out; falling back to cold engine"
                in err_r39_f.getvalue()
            ), (case_lbl, err_r39_f.getvalue())

            # (3) warm_worker=True (auto_spawn=True) with _ensure_warm_worker -> True:
            # calls _ensure_warm_worker FIRST and only then WarmTransport.evaluate
            r39_trace_true: list[str] = []
            with monkeypatch.context() as mp_r39_t:
                mp_r39_t.setenv(WARM_ENV_VAR, "1")
                mp_r39_t.setattr(
                    bridge_mod,
                    "_ensure_warm_worker",
                    lambda *a, **kw: (r39_trace_true.append("ensure"), True)[1],
                )
                mp_r39_t.setattr(
                    WarmTransport,
                    "evaluate",
                    lambda self, *a, **kw: (
                        r39_trace_true.append("evaluate"),
                        {"type": "evaluate", "status": "ok", "envelope": r39_env_allow.to_dict()},
                    )[1],
                )
                res_r39_t = handle_hook_payload(r39_benign_frame, cfg_r39_on)
            assert r39_trace_true == ["ensure", "evaluate"], (case_lbl, r39_trace_true)
            assert res_r39_t == {"decision": "allow"}, (case_lbl, res_r39_t)


# ─── Cycle 40–41 Regressions (R40-C-B1, R40-C-S1, R41-N1, Track 1b) ─────────


def test_cycle40_r40_c_b1_runtime_state_root_and_non_directory_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40-C-B1 & Cycle 41 Track 1b: runtime PACT_HOME/HOME/stateRoot & non-directory fail-closed."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    r29_root = tmp_path
    repo_wt = tmp_path / "repo-r40"
    repo_wt.mkdir()
    r38_off_cfg = tmp_path / "off-config.json"
    r38_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}),
        encoding="utf-8",
    )

    # ── 25. R40-C-B1: Validate runtime PACT_HOME/HOME state root & reject symlink/relative BridgeConfig.state_root ──
    r40_root = r29_root / "r40-b1"
    r40_root.mkdir(parents=True)
    r40_real_state = r40_root / "real-state"
    r40_real_state.mkdir(mode=0o700)
    r40_sym_state = r40_root / "sym-state"
    r40_sym_state.symlink_to(r40_real_state)
    r40_sym_state_space = r40_root / "sym-state-space "
    r40_sym_state_space.symlink_to(r40_real_state)
    # >60-byte prefix so derived warm socket exceeds 100-byte AF_UNIX cap even under warm_worker=True
    r40_long_base = r40_root / ("long-state-dir-" + "x" * 60)
    r40_long_base.mkdir(parents=True, mode=0o700)
    r40_long_sym_state = r40_long_base / "sym-state-long"
    r40_long_sym_state.symlink_to(r40_real_state)
    r40_sym_mount_real = r40_root / "mount-real"
    r40_sym_mount_real.mkdir(mode=0o700)
    r40_sym_mount = r40_root / "mount-sym"
    r40_sym_mount.symlink_to(r40_sym_mount_real)
    r40_cwd = r40_root / "clean-cwd"
    r40_cwd.mkdir()

    r40_pre_frame = _base_frame(
        "PreToolUse",
        cwd=str(repo_wt),
        workspacePaths=[str(repo_wt)],
        toolCall={"id": "t_r40_b1", "name": "run_command", "args": {"CommandLine": "echo ok"}},
    )
    r40_ss_frame = _base_frame(
        "SessionStart",
        cwd=str(repo_wt),
        workspacePaths=[str(repo_wt)],
    )

    # (a) Explicit BridgeConfig.state_root / load_bridge_config / CLI --state-root reject symlink, relative, ~user, dots, controls
    for bad_sr_lbl, bad_sr_val in (
        ("direct_symlink", str(r40_sym_state)),
        ("direct_symlink_slash", f"{r40_sym_state}/"),
        ("direct_symlink_trailing_space", str(r40_sym_state_space)),
        ("dotdot", f"{r40_real_state}/sub/../state"),
        ("relative", "rel-state-root"),
        ("unexpandable_tilde", "~no_such_pact_user_9999/state"),
        ("newline", f"{r40_root}/evil\nstate"),
        ("bidi", f"{r40_root}/evil\u202estate"),
    ):
        with pytest.raises(ValueError):
            BridgeConfig(state_root=bad_sr_val)
        assert is_clean_hook_help_request(["--state-root", bad_sr_val, "--help"]) is False, bad_sr_lbl
        out_sr_dup = io.StringIO()
        err_sr_dup = io.StringIO()
        rc_sr_dup = run_cli_hook(
            [
                "--config",
                str(r38_off_cfg),
                "--event",
                "PreToolUse",
                "--state-root",
                bad_sr_val,
                "--state-root",
                str(r40_real_state),
            ],
            stdin=io.StringIO(json.dumps(r40_pre_frame)),
            stdout=out_sr_dup,
            stderr=err_sr_dup,
        )
        assert rc_sr_dup == 0, bad_sr_lbl
        dec_sr_dup = json.loads(out_sr_dup.getvalue())
        assert dec_sr_dup["decision"] == "deny", (bad_sr_lbl, dec_sr_dup)
        assert "PACT harness unavailable" in dec_sr_dup["reason"], (bad_sr_lbl, dec_sr_dup)

    # (b) Default install (config.state_root is None): poisoned PACT_HOME fails closed across BOTH
    #     warm_worker=False AND warm_worker=True (including >60-byte AF_UNIX-cap overflow paths),
    #     with ZERO files/dirs created and ZERO warm workers spawned on SessionStart!
    r40_spawn_attempts: list[Path] = []
    r40_poisoned_pact_homes = (
        ("dotdot_long", f"{r40_long_base}/sub/../state"),
        ("direct_symlink", str(r40_sym_state)),
        ("direct_symlink_slash", f"{r40_sym_state}/"),
        ("direct_symlink_long", str(r40_long_sym_state)),
        ("newline", f"{r40_root}/evil\nstate"),
        ("bidi", f"{r40_root}/evil\u202estate"),
        ("control_only_newline", "\n"),
        ("unexpandable_tilde", "~no_such_pact_user_9999/state"),
        ("relative_path", "rel-pact-state"),
    )
    for ph_lbl, ph_val in r40_poisoned_pact_homes:
        for warm_flag in (False, True):
            with monkeypatch.context() as mp_r40:
                mp_r40.chdir(r40_cwd)
                mp_r40.setenv("PACT_HOME", ph_val)
                mp_r40.setenv(WARM_ENV_VAR, "1" if warm_flag else "0")
                mp_r40.setattr(
                    bridge_mod,
                    "_spawn_warm_worker_detached",
                    lambda **kw: (
                        r40_spawn_attempts.append(kw["socket_path"]),
                        (_ for _ in ()).throw(AssertionError("must never spawn warm worker")),
                    )[1],
                )
                cfg_default = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_root(),
                    state_root=None,
                    python=sys.executable,
                    warm_worker=warm_flag,
                )
                err_ss = io.StringIO()
                res_ss = handle_hook_payload(r40_ss_frame, cfg_default, stderr=err_ss)
                assert res_ss == {}, (ph_lbl, warm_flag, res_ss)
                assert "state root error" in err_ss.getvalue(), (ph_lbl, warm_flag, err_ss.getvalue())

                err_pre = io.StringIO()
                res_pre = handle_hook_payload(r40_pre_frame, cfg_default, stderr=err_pre)
                assert res_pre["decision"] == "deny", (ph_lbl, warm_flag, res_pre)
                assert "PACT harness unavailable" in res_pre["reason"], (ph_lbl, warm_flag, res_pre)
    assert r40_spawn_attempts == []
    assert list(r40_real_state.iterdir()) == []
    assert list(r40_cwd.iterdir()) == []
    assert not (r40_root / "evil\nstate").exists()
    assert not (r40_root / "evil\u202estate").exists()

    # (c) Poisoned HOME with PACT_HOME unset (control char, '..', or symlinked $HOME/.pact) fails closed
    r40_home_with_sym_pact = r40_root / "home-sym-pact"
    r40_home_with_sym_pact.mkdir(mode=0o700)
    (r40_home_with_sym_pact / ".pact").symlink_to(r40_real_state)
    for home_lbl, home_val in (
        ("home_dotdot", f"{r40_root}/sub/../home"),
        ("home_newline", f"{r40_root}/bad\nhome"),
        ("home_symlink_dotpact", str(r40_home_with_sym_pact)),
    ):
        with monkeypatch.context() as mp_r40_home:
            mp_r40_home.delenv("PACT_HOME", raising=False)
            mp_r40_home.setenv("HOME", home_val)
            cfg_home_def = BridgeConfig(
                mode="shadow",
                enforce_gates=("git_commit_check",),
                default_role="lead",
                plugin_root=plugin_root(),
                state_root=None,
                python=sys.executable,
                warm_worker=False,
            )
            err_h_pre = io.StringIO()
            res_h_pre = handle_hook_payload(r40_pre_frame, cfg_home_def, stderr=err_h_pre)
            assert res_h_pre["decision"] == "deny", (home_lbl, res_h_pre)
            assert "PACT harness unavailable" in res_h_pre["reason"], (home_lbl, res_h_pre)
    assert list(r40_real_state.iterdir()) == []

    # (d) Positive control: valid PACT_HOME beneath a symlinked parent mount (<sym_mount>/state) SUCCEEDS
    r40_mount_state = r40_sym_mount / "state"
    with monkeypatch.context() as mp_r40_ok:
        mp_r40_ok.setenv("PACT_HOME", str(r40_mount_state))
        cfg_mount_ok = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=None,
            python=sys.executable,
            warm_worker=False,
        )
        err_ok_ss = io.StringIO()
        handle_hook_payload(r40_ss_frame, cfg_mount_ok, stderr=err_ok_ss)
        assert err_ok_ss.getvalue() == ""
        assert (r40_sym_mount_real / "state" / "pact-harness" / ACTIVATION_FILENAME).is_file()
        err_ok_pre = io.StringIO()
        res_ok_pre = handle_hook_payload(r40_pre_frame, cfg_mount_ok, stderr=err_ok_pre)
        assert res_ok_pre == {"decision": "allow"}, (res_ok_pre, err_ok_pre.getvalue())

    # (e) Cycle 41 Track 1b: Existing non-directory regular file (or regular-file ancestor) at PACT_HOME
    #     or explicit config.state_root fails closed on enforced PreToolUse under warm_worker=False/True,
    #     returns {} on SessionStart with zero warm-worker spawns, and preserves BridgeConfig mode="off" parity.
    r41_reg_file = r40_root / "not-a-dir-file"
    r41_reg_file.write_text("regular-file-not-a-dir\n", encoding="utf-8")
    r41_reg_child = r41_reg_file / "sub"
    r41_reg_spawns: list[Path] = []
    # BridgeConfig.__post_init__ stays pure (mode="off" parity preserved); runtime _resolve_state_root rejects it
    assert BridgeConfig(mode="off", state_root=r41_reg_file).state_root == r41_reg_file
    for reg_lbl, use_explicit, reg_path in (
        ("pact_home_regular_file", False, r41_reg_file),
        ("pact_home_enotdir_ancestor", False, r41_reg_child),
        ("explicit_state_root_regular_file", True, r41_reg_file),
        ("explicit_state_root_enotdir_ancestor", True, r41_reg_child),
    ):
        for warm_flag in (False, True):
            with monkeypatch.context() as mp_r41_reg:
                if use_explicit:
                    mp_r41_reg.delenv("PACT_HOME", raising=False)
                else:
                    mp_r41_reg.setenv("PACT_HOME", str(reg_path))
                mp_r41_reg.setenv(WARM_ENV_VAR, "1" if warm_flag else "0")
                mp_r41_reg.setattr(
                    bridge_mod,
                    "_spawn_warm_worker_detached",
                    lambda **kw: (
                        r41_reg_spawns.append(kw["socket_path"]),
                        (_ for _ in ()).throw(AssertionError("must never spawn warm worker")),
                    )[1],
                )
                cfg_reg = BridgeConfig(
                    mode="shadow",
                    enforce_gates=("git_commit_check",),
                    default_role="lead",
                    plugin_root=plugin_root(),
                    state_root=reg_path if use_explicit else None,
                    python=sys.executable,
                    warm_worker=warm_flag,
                )
                err_reg_ss = io.StringIO()
                res_reg_ss = handle_hook_payload(r40_ss_frame, cfg_reg, stderr=err_reg_ss)
                assert res_reg_ss == {}, (reg_lbl, warm_flag, res_reg_ss)
                assert "state root error" in err_reg_ss.getvalue(), (
                    reg_lbl,
                    warm_flag,
                    err_reg_ss.getvalue(),
                )
                err_reg_pre = io.StringIO()
                res_reg_pre = handle_hook_payload(r40_pre_frame, cfg_reg, stderr=err_reg_pre)
                assert res_reg_pre["decision"] == "deny", (reg_lbl, warm_flag, res_reg_pre)
                assert "PACT harness unavailable" in res_reg_pre["reason"], (
                    reg_lbl,
                    warm_flag,
                    res_reg_pre,
                )
    assert r41_reg_spawns == []
    assert r41_reg_file.read_text(encoding="utf-8") == "regular-file-not-a-dir\n"


def test_cycle40_r40_c_s1_and_cycle41_r41_n1_batch_spawn_slot_isolation(
    tmp_path: Path,
) -> None:
    """R40-C-S1 & R41-N1: slot-preserving batch record_spawned_children & MCP board isolation."""
    from pact_harness.mcp import board as board_r36_mod

    r29_root = tmp_path
    r40_root = tmp_path / "r40-s1-cfg"
    r40_root.mkdir()
    repo_wt = tmp_path / "repo-r40-s1"
    repo_wt.mkdir()

    # ── 26. R40-C-S1: Slot-preserving batch record_spawned_children & end-to-end MCP board isolation ──
    st_r40_s1 = r29_root / "st-r40-s1"
    r40_root_sid = "aa400001-1111-4111-8111-000000000001"
    r40_aud_id = "bb400002-2222-4222-8222-000000000002"
    r40_aud_id2 = "bb400003-2222-4222-8222-000000000003"
    r40_aud_id3 = "bb400004-2222-4222-8222-000000000004"
    r40_ooo_aud = "bb400005-2222-4222-8222-000000000005"
    r40_ooo_back = "bb400006-2222-4222-8222-000000000006"
    r40_conflict_id = "bb400007-2222-4222-8222-000000000007"
    r40_batch_specs = [
        {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
        {"TypeName": "pact-auditor", "Name": "auditor"},
    ]

    # (a) Slot 0 fails (status="error") while slot 1 succeeds -> auditor_id gets auditor, NEVER backend-coder
    batch_slot0_err = {
        "subagents": [
            {"name": "backend-coder", "status": "error", "error": "spawn failed"},
            {"name": "auditor", "conversationId": r40_aud_id},
        ]
    }
    rec_r40_a = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=r40_batch_specs,
        result_text=json.dumps(batch_slot0_err),
        project_dir=str(repo_wt),
    )
    assert rec_r40_a == [r40_aud_id]

    # (b) Slot 0 echoes parent root_id (unnamed) -> S5 Option A pins unnamed child safely as unresolved non-lead
    rec_r40_b = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=r40_batch_specs,
        result_text=json.dumps(
            {"subagents": [{"conversationId": r40_root_sid}, {"conversationId": r40_aud_id2}]}
        ),
        project_dir=str(repo_wt),
    )
    assert rec_r40_b == [r40_aud_id2]

    # (c) Slot 0 unnamed error -> S5 Option A pins unnamed child safely as unresolved non-lead
    rec_r40_c = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=r40_batch_specs,
        result_text=json.dumps(
            {"subagents": [{"status": "error"}, {"conversationId": r40_aud_id3}]}
        ),
        project_dir=str(repo_wt),
    )
    assert rec_r40_c == [r40_aud_id3]

    # (d) Out-of-order named batch results match specs by explicit name rather than shifting
    rec_r40_d = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=r40_batch_specs,
        result_text=json.dumps(
            {
                "subagents": [
                    {"name": "auditor", "conversationId": r40_ooo_aud},
                    {"name": "backend-coder", "conversationId": r40_ooo_back},
                ]
            }
        ),
        project_dir=str(repo_wt),
    )
    assert rec_r40_d == [r40_ooo_aud, r40_ooo_back]

    # (e) Lead-Authoritative Spec Identity (R45-C-B1): explicit conflicting typeName on a
    #     single-spec result NEVER adopts untrusted result hints and pins unresolved non-lead.
    rec_r40_e = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "backend-coder"}],
        result_text=json.dumps(
            {
                "subagents": [
                    {
                        "name": "auditor",
                        "typeName": "pact-auditor",
                        "conversationId": r40_conflict_id,
                    }
                ]
            }
        ),
        project_dir=str(repo_wt),
    )
    assert rec_r40_e == [r40_conflict_id]

    roles_r40 = json.loads(roles_state_path(st_r40_s1).read_text(encoding="utf-8"))["sessions"]
    for cid_aud in (r40_aud_id, r40_ooo_aud):
        assert roles_r40[cid_aud]["agentType"] == "pact-auditor", (cid_aud, roles_r40[cid_aud])
        assert roles_r40[cid_aud]["agentName"] == "auditor", (cid_aud, roles_r40[cid_aud])
    for cid_unres in (r40_aud_id2, r40_aud_id3, r40_conflict_id):
        assert roles_r40[cid_unres]["role"] == "teammate", (cid_unres, roles_r40[cid_unres])
        assert roles_r40[cid_unres]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
        assert roles_r40[cid_unres]["agentName"] is None
        assert roles_r40[cid_unres]["resolved"] is False
    assert roles_r40[r40_ooo_back]["agentType"] == "pact-backend-coder"
    assert roles_r40[r40_ooo_back]["agentName"] == "backend-coder"

    # (f) End-to-end Board + run_cli_hook(["--event", "PreInvocation"]) isolation:
    #     auditor drains ONLY auditor's message; backend-coder's private unread message stays untouched (1 unread)!
    board_r40 = board_r36_mod.Board(st_r40_s1, namespace="antigravity")
    r40_team = board_r40.create_team(
        project_dir=str(repo_wt),
        session_id=r40_root_sid,
        team="r40-batch-team",
    )
    r40_lead_ctx = {
        "project_dir": str(repo_wt),
        "session_id": r40_root_sid,
        "team": r40_team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": r40_team["token"]},
    }
    back_member = board_r40.add_member(
        r40_lead_ctx, name="backend-coder", agent_type="pact-backend-coder"
    )
    board_r40.add_member(r40_lead_ctx, name="auditor", agent_type="pact-auditor")
    board_r40.send_message(
        r40_lead_ctx, to="backend-coder", message="PRIVATE-BACKEND-SECRET-R40"
    )
    board_r40.send_message(r40_lead_ctx, to="auditor", message="AUDITOR-ONLY-MSG-R40")

    r40_cfg_file = r40_root / "r40-s1-config.json"
    r40_cfg_file.write_text(
        json.dumps(
            {
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "unknown",
                "pluginRoot": str(plugin_root()),
                "stateRoot": str(st_r40_s1),
                "python": sys.executable,
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )
    aud_preinv_stdin = json.dumps(
        _base_frame(
            "PreInvocation",
            conversationId=r40_aud_id,
            rootConversationId=r40_root_sid,
            lastUserInput="auditor turn 1",
            cwd=str(repo_wt),
            workspacePaths=[str(repo_wt)],
        )
    )
    out_r40_aud = io.StringIO()
    err_r40_aud = io.StringIO()
    rc_r40_aud = run_cli_hook(
        ["--config", str(r40_cfg_file), "--event", "PreInvocation"],
        stdin=io.StringIO(aud_preinv_stdin),
        stdout=out_r40_aud,
        stderr=err_r40_aud,
    )
    assert rc_r40_aud == 0, err_r40_aud.getvalue()
    assert err_r40_aud.getvalue() == ""
    aud_resp = json.loads(out_r40_aud.getvalue())
    aud_injected = [
        step["systemMessage"]["systemMessage"] for step in aud_resp.get("injectSteps", [])
    ]
    assert any("AUDITOR-ONLY-MSG-R40" in m for m in aud_injected), aud_injected
    assert not any("PRIVATE-BACKEND-SECRET-R40" in m for m in aud_injected), aud_injected

    backend_ctx = {
        "project_dir": str(repo_wt),
        "session_id": r40_root_sid,
        "team": r40_team["team"]["name"],
        "actor": {"role": "teammate", "name": "backend-coder", "token": back_member["token"]},
    }
    unread_backend_page = board_r40.list_messages(backend_ctx, unread_only=True)
    assert len(unread_backend_page["messages"]) == 1
    assert unread_backend_page["messages"][0]["message"] == "PRIVATE-BACKEND-SECRET-R40"

    # (g) R41-N1: Mixed structured-dict + unstructured flat-envelope batch never double-attributes
    #     an already-claimed spec to the flat slot (both [flat0, named_spec0_at_1] and [named_spec1_at_0, flat1]).
    r41_flat_0 = "cc410001-1111-4111-8111-000000000001"
    r41_named_0 = "cc410002-2222-4222-8222-000000000002"
    r41_named_1 = "cc410003-3333-4333-8333-000000000003"
    r41_flat_1 = "cc410004-4444-4444-8444-000000000004"

    rec_r41_a = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=r40_batch_specs,
        result_text=json.dumps(
            {
                "subagents": [
                    f"Spawned conversation id: {r41_flat_0}",
                    {"name": "backend-coder", "conversationId": r41_named_0},
                ]
            }
        ),
        project_dir=str(repo_wt),
    )
    assert rec_r41_a == [r41_flat_0, r41_named_0]

    rec_r41_b = record_spawned_children(
        st_r40_s1,
        root_session_id=r40_root_sid,
        child_specs=r40_batch_specs,
        result_text=json.dumps(
            {
                "subagents": [
                    {"name": "auditor", "conversationId": r41_named_1},
                    f"Spawned conversation id: {r41_flat_1}",
                ]
            }
        ),
        project_dir=str(repo_wt),
    )
    assert rec_r41_b == [r41_named_1, r41_flat_1]

    roles_r41 = json.loads(roles_state_path(st_r40_s1).read_text(encoding="utf-8"))["sessions"]
    assert roles_r41[r41_named_0]["agentType"] == "pact-backend-coder"
    assert roles_r41[r41_named_0]["agentName"] == "backend-coder"
    assert roles_r41[r41_named_0]["resolved"] is True
    assert roles_r41[r41_flat_0]["role"] == "teammate"
    assert roles_r41[r41_flat_0]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_r41[r41_flat_0]["agentName"] is None
    assert roles_r41[r41_flat_0]["resolved"] is False

    assert roles_r41[r41_named_1]["agentType"] == "pact-auditor"
    assert roles_r41[r41_named_1]["agentName"] == "auditor"
    assert roles_r41[r41_named_1]["resolved"] is True
    assert roles_r41[r41_flat_1]["role"] == "teammate"
    assert roles_r41[r41_flat_1]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_r41[r41_flat_1]["agentName"] is None
    assert roles_r41[r41_flat_1]["resolved"] is False


# ─── Cycle 42 Regressions (R42-C-B1, R42-C-S1) ──────────────────────────────


def test_cycle42_r42_c_b1_cross_tier_batch_slot_safety_and_excess_slots(
    tmp_path: Path,
) -> None:
    """R42-C-B1: NDJSON slot preservation, 1-slot JSON string arrays, heterogeneous flat partial batches, and excess-slot pinning."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r42-b1"
    repo.mkdir()
    batch_specs = [
        {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
        {"TypeName": "pact-auditor", "Name": "auditor"},
    ]

    def _make_board_env(label: str, root_sid: str) -> tuple[Path, Any, dict[str, Any], dict[str, Any], Path]:
        st = tmp_path / f"st-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        back_member = board.add_member(lead_ctx, name="backend-coder", agent_type="pact-backend-coder")
        board.add_member(lead_ctx, name="auditor", agent_type="pact-auditor")
        board.send_message(lead_ctx, to="backend-coder", message=f"PRIVATE-BACKEND-{label}")
        board.send_message(lead_ctx, to="auditor", message=f"AUDITOR-ONLY-{label}")
        back_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "teammate", "name": "backend-coder", "token": back_member["token"]},
        }
        cfg_file = tmp_path / f"cfg-{label}.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "defaultRole": "unknown",
                    "pluginRoot": str(plugin_root()),
                    "stateRoot": str(st),
                    "python": sys.executable,
                    "warmWorker": False,
                }
            ),
            encoding="utf-8",
        )
        return st, board, lead_ctx, back_ctx, cfg_file

    def _run_preinvocation(cfg_file: Path, conv_id: str, root_sid: str) -> list[str]:
        stdin_text = json.dumps(
            _base_frame(
                "PreInvocation",
                conversationId=conv_id,
                rootConversationId=root_sid,
                lastUserInput="turn 1",
                cwd=str(repo),
                workspacePaths=[str(repo)],
            )
        )
        out = io.StringIO()
        err = io.StringIO()
        rc = run_cli_hook(
            ["--config", str(cfg_file), "--event", "PreInvocation"],
            stdin=io.StringIO(stdin_text),
            stdout=out,
            stderr=err,
        )
        assert rc == 0, err.getvalue()
        assert err.getvalue() == ""
        resp = json.loads(out.getvalue())
        return [s["systemMessage"]["systemMessage"] for s in resp.get("injectSteps", [])]

    # (a) Tier 1c NDJSON: named line binds cleanly to auditor (NOT backend-coder) while unnamed
    #     slot-0 error + slot-1 UUID pins safely unresolved (S5 Option A), keeping backend-coder's
    #     private unread board message untouched (1 unread)!
    root_nd = "aa420001-1111-4111-8111-000000000001"
    aud_nd = "bb420002-2222-4222-8222-000000000002"
    aud_nd_unnamed = "bb420099-2222-4222-8222-000000000099"
    st_nd, board_nd, _lead_nd, back_nd_ctx, cfg_nd = _make_board_env("ndjson", root_nd)
    ndjson_partial_named = (
        json.dumps({"status": "error", "error": "backend-coder spawn failed"})
        + "\n"
        + json.dumps({"name": "auditor", "conversationId": aud_nd})
    )
    ndjson_partial_unnamed = (
        json.dumps({"status": "error", "error": "backend-coder spawn failed"})
        + "\n"
        + json.dumps({"conversationId": aud_nd_unnamed})
    )
    assert (
        record_spawned_children(
            st_nd,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=ndjson_partial_named,
            project_dir=str(repo),
        )
        == [aud_nd]
    )
    assert (
        record_spawned_children(
            st_nd,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=ndjson_partial_unnamed,
            project_dir=str(repo),
        )
        == [aud_nd_unnamed]
    )
    roles_nd = json.loads(roles_state_path(st_nd).read_text(encoding="utf-8"))["sessions"]
    assert roles_nd[aud_nd]["agentType"] == "pact-auditor"
    assert roles_nd[aud_nd]["agentName"] == "auditor"
    assert roles_nd[aud_nd]["resolved"] is True
    assert roles_nd[aud_nd_unnamed]["role"] == "teammate"
    assert roles_nd[aud_nd_unnamed]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_nd[aud_nd_unnamed]["agentName"] is None
    assert roles_nd[aud_nd_unnamed]["resolved"] is False

    aud_nd_msgs = _run_preinvocation(cfg_nd, aud_nd, root_nd)
    assert any("AUDITOR-ONLY-ndjson" in m for m in aud_nd_msgs), aud_nd_msgs
    assert not any("PRIVATE-BACKEND-ndjson" in m for m in aud_nd_msgs), aud_nd_msgs
    unread_nd = board_nd.list_messages(back_nd_ctx, unread_only=True)["messages"]
    assert len(unread_nd) == 1 and unread_nd[0]["message"] == "PRIVATE-BACKEND-ndjson"

    # Mixed non-JSON line + NDJSON partial batch: unnamed JSON line pinned unresolved (no shift!),
    # while explicitly named JSON line STILL binds via Pass 1!
    mixed_unnamed = "bb420003-2222-4222-8222-000000000003"
    mixed_named = "bb420004-2222-4222-8222-000000000004"
    st_mix = tmp_path / "st-mixed-nd"
    assert (
        record_spawned_children(
            st_mix,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=f'Failed to spawn backend-coder\n{{"conversationId": "{mixed_unnamed}"}}',
            project_dir=str(repo),
        )
        == [mixed_unnamed]
    )
    assert (
        record_spawned_children(
            st_mix,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=f'Failed to spawn backend-coder\n{{"name": "auditor", "conversationId": "{mixed_named}"}}',
            project_dir=str(repo),
        )
        == [mixed_named]
    )
    roles_mix = json.loads(roles_state_path(st_mix).read_text(encoding="utf-8"))["sessions"]
    assert roles_mix[mixed_unnamed]["role"] == "teammate"
    assert roles_mix[mixed_unnamed]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_mix[mixed_unnamed]["agentName"] is None
    assert roles_mix[mixed_unnamed]["resolved"] is False
    assert roles_mix[mixed_named]["agentType"] == "pact-auditor"
    assert roles_mix[mixed_named]["agentName"] == "auditor"

    # (a1) Pure NDJSON with omitted failed slot-0 line ('{"conversationId": "<id>"}\n', len=1 != 2)
    #      pins safely as unresolved non-lead with ZERO private backend inbox theft!
    root_nd_omit = "aa420101-1111-4111-8111-000000000101"
    nd_omitted_id = "bb420102-2222-4222-8222-000000000102"
    st_nd_omit, board_nd_omit, _lead_nd_omit, back_nd_omit_ctx, cfg_nd_omit = _make_board_env(
        "ndjson-omit", root_nd_omit
    )
    assert (
        record_spawned_children(
            st_nd_omit,
            root_session_id=root_nd_omit,
            child_specs=batch_specs,
            result_text=f'{{"conversationId": "{nd_omitted_id}"}}\n',
            project_dir=str(repo),
        )
        == [nd_omitted_id]
    )
    roles_nd_omit = json.loads(roles_state_path(st_nd_omit).read_text(encoding="utf-8"))["sessions"]
    assert roles_nd_omit[nd_omitted_id]["role"] == "teammate"
    assert roles_nd_omit[nd_omitted_id]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_nd_omit[nd_omitted_id]["agentName"] is None
    assert roles_nd_omit[nd_omitted_id]["resolved"] is False
    omit_msgs = _run_preinvocation(cfg_nd_omit, nd_omitted_id, root_nd_omit)
    assert not any("PRIVATE-BACKEND-ndjson-omit" in m for m in omit_msgs), omit_msgs
    unread_nd_omit = board_nd_omit.list_messages(back_nd_omit_ctx, unread_only=True)["messages"]
    assert len(unread_nd_omit) == 1 and unread_nd_omit[0]["message"] == "PRIVATE-BACKEND-ndjson-omit"

    # (a2) Pure NDJSON with leading echoed parent line + 2 children (len=3 != 2 on heterogeneous batch)
    #      pins BOTH children safely as unresolved non-lead (NEVER shifts child_a onto auditor!)
    root_nd_echo = "aa420103-1111-4111-8111-000000000103"
    nd_echo_c1 = "bb420104-2222-4222-8222-000000000104"
    nd_echo_c2 = "bb420105-2222-4222-8222-000000000105"
    st_nd_echo, board_nd_echo, _lead_nd_echo, back_nd_echo_ctx, cfg_nd_echo = _make_board_env(
        "ndjson-echo", root_nd_echo
    )
    assert (
        record_spawned_children(
            st_nd_echo,
            root_session_id=root_nd_echo,
            child_specs=batch_specs,
            result_text=(
                f'{{"conversationId": "{root_nd_echo}"}}\n'
                f'{{"conversationId": "{nd_echo_c1}"}}\n'
                f'{{"conversationId": "{nd_echo_c2}"}}\n'
            ),
            project_dir=str(repo),
        )
        == [nd_echo_c1, nd_echo_c2]
    )
    roles_nd_echo = json.loads(roles_state_path(st_nd_echo).read_text(encoding="utf-8"))["sessions"]
    for cid_echo in (nd_echo_c1, nd_echo_c2):
        assert roles_nd_echo[cid_echo]["role"] == "teammate", cid_echo
        assert roles_nd_echo[cid_echo]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, cid_echo
        assert roles_nd_echo[cid_echo]["agentName"] is None, cid_echo
        assert roles_nd_echo[cid_echo]["resolved"] is False, cid_echo
        echo_msgs = _run_preinvocation(cfg_nd_echo, cid_echo, root_nd_echo)
        assert not any("PRIVATE-BACKEND-ndjson-echo" in m for m in echo_msgs), echo_msgs
        assert not any("AUDITOR-ONLY-ndjson-echo" in m for m in echo_msgs), echo_msgs
    unread_nd_echo = board_nd_echo.list_messages(back_nd_echo_ctx, unread_only=True)["messages"]
    assert len(unread_nd_echo) == 1 and unread_nd_echo[0]["message"] == "PRIVATE-BACKEND-ndjson-echo"

    # (b) JSON array of strings: 2 IDs inside element 0 must NOT shift element 1 out of slot_idx=1!
    arr_id0 = "aa421111-1111-4111-8111-000000000001"
    arr_handoff = "bb421111-1111-4111-8111-000000000002"
    arr_id1 = "cc421111-1111-4111-8111-000000000003"
    arr_fail_id1 = "dd421111-1111-4111-8111-000000000004"
    st_arr = tmp_path / "st-arr-str"
    arr_two_in_elem0 = json.dumps(
        [
            f"Started agent (conversation_id: {arr_id0}, handoff session_id: {arr_handoff})",
            f"Started agent (conversation_id: {arr_id1})",
        ]
    )
    assert (
        record_spawned_children(
            st_arr,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=arr_two_in_elem0,
            project_dir=str(repo),
        )
        == [arr_id0, arr_id1]
    )
    assert (
        record_spawned_children(
            st_arr,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=json.dumps(
                ["Failed to spawn backend-coder", f"Started agent (conversation_id: {arr_fail_id1})"]
            ),
            project_dir=str(repo),
        )
        == [arr_fail_id1]
    )
    roles_arr = json.loads(roles_state_path(st_arr).read_text(encoding="utf-8"))["sessions"]
    # S5 Option A: JSON array of strings still emits at most 1 ID per non-list element (handoff ID excluded!),
    # and on heterogeneous multi-spec batches unnamed elements pin safely as unresolved non-lead teammates.
    for cid_arr in (arr_id0, arr_id1, arr_fail_id1):
        assert roles_arr[cid_arr]["role"] == "teammate"
        assert roles_arr[cid_arr]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
        assert roles_arr[cid_arr]["agentName"] is None
        assert roles_arr[cid_arr]["resolved"] is False
    assert arr_handoff not in roles_arr

    # (b2) Excluded-prefixed NDJSON string inside a JSON array element preserves its valid child ID
    #      (and when explicitly named, binds deterministically via Pass 1).
    arr_ep_0 = "ee421111-1111-4111-8111-000000000005"
    arr_ep_1 = "ff421111-1111-4111-8111-000000000006"
    assert (
        record_spawned_children(
            st_arr,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=json.dumps(
                [
                    f'{{"conversationId": "{root_nd}"}}\n{{"name": "backend-coder", "conversationId": "{arr_ep_0}"}}',
                    f'{{"name": "auditor", "conversationId": "{arr_ep_1}"}}',
                ]
            ),
            project_dir=str(repo),
        )
        == [arr_ep_0, arr_ep_1]
    )
    roles_arr2 = json.loads(roles_state_path(st_arr).read_text(encoding="utf-8"))["sessions"]
    assert roles_arr2[arr_ep_0]["agentType"] == "pact-backend-coder"
    assert roles_arr2[arr_ep_0]["agentName"] == "backend-coder"
    assert roles_arr2[arr_ep_1]["agentType"] == "pact-auditor"
    assert roles_arr2[arr_ep_1]["agentName"] == "auditor"

    # (b3) Truncated 1-element unnamed JSON array [{"conversationId": "<id>"}] on a 2-spec
    #      heterogeneous batch pins safely as unresolved non-lead with ZERO private inbox theft
    #      (while an explicitly named 1-element array still binds via Pass 1).
    root_trunc = "aa420106-1111-4111-8111-000000000106"
    trunc_unnamed = "bb420107-2222-4222-8222-000000000107"
    trunc_named = "bb420108-2222-4222-8222-000000000108"
    st_trunc, board_trunc, _lead_trunc, back_trunc_ctx, cfg_trunc = _make_board_env(
        "trunc-arr", root_trunc
    )
    assert (
        record_spawned_children(
            st_trunc,
            root_session_id=root_trunc,
            child_specs=batch_specs,
            result_text=json.dumps([{"conversationId": trunc_unnamed}]),
            project_dir=str(repo),
        )
        == [trunc_unnamed]
    )
    assert (
        record_spawned_children(
            st_trunc,
            root_session_id=root_trunc,
            child_specs=batch_specs,
            result_text=json.dumps([{"name": "auditor", "conversationId": trunc_named}]),
            project_dir=str(repo),
        )
        == [trunc_named]
    )
    roles_trunc = json.loads(roles_state_path(st_trunc).read_text(encoding="utf-8"))["sessions"]
    assert roles_trunc[trunc_unnamed]["role"] == "teammate"
    assert roles_trunc[trunc_unnamed]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_trunc[trunc_unnamed]["agentName"] is None
    assert roles_trunc[trunc_unnamed]["resolved"] is False
    assert roles_trunc[trunc_named]["agentType"] == "pact-auditor"
    assert roles_trunc[trunc_named]["agentName"] == "auditor"
    trunc_msgs = _run_preinvocation(cfg_trunc, trunc_unnamed, root_trunc)
    assert not any("PRIVATE-BACKEND-trunc-arr" in m for m in trunc_msgs), trunc_msgs
    unread_trunc = board_trunc.list_messages(back_trunc_ctx, unread_only=True)["messages"]
    assert len(unread_trunc) == 1 and unread_trunc[0]["message"] == "PRIVATE-BACKEND-trunc-arr"

    # (c) Flat-text partial failure on heterogeneous 2-spec batch pins surviving UUID as unresolved
    #     non-lead teammate (leaving backend-coder's unread private board message untouched at 1 unread!)
    root_flat = "aa420010-1111-4111-8111-000000000010"
    flat_surv = "bb420011-2222-4222-8222-000000000011"
    st_flat, board_flat, _lead_flat, back_flat_ctx, cfg_flat = _make_board_env("flat", root_flat)
    flat_partial = f"Failed to spawn backend-coder: timeout\nSpawned conversation id: {flat_surv}"
    assert (
        record_spawned_children(
            st_flat,
            root_session_id=root_flat,
            child_specs=batch_specs,
            result_text=flat_partial,
            project_dir=str(repo),
        )
        == [flat_surv]
    )
    roles_flat = json.loads(roles_state_path(st_flat).read_text(encoding="utf-8"))["sessions"]
    assert roles_flat[flat_surv]["role"] == "teammate"
    assert roles_flat[flat_surv]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_flat[flat_surv]["agentName"] is None
    assert roles_flat[flat_surv]["resolved"] is False

    surv_msgs = _run_preinvocation(cfg_flat, flat_surv, root_flat)
    assert not any("PRIVATE-BACKEND-flat" in m for m in surv_msgs), surv_msgs
    unread_flat = board_flat.list_messages(back_flat_ctx, unread_only=True)["messages"]
    assert len(unread_flat) == 1 and unread_flat[0]["message"] == "PRIVATE-BACKEND-flat"

    # Flat text under S5 Option A + R49-C-S2: ALL multi-spec batches (including identical
    # nameless 2-spec batches and unnamed heterogeneous 2-spec flat text) pin safely as
    # unresolved non-lead teammates so siblings can never race on a shared profile inbox.
    flat_hom = "bb420012-2222-4222-8222-000000000012"
    flat_match_0 = "bb420013-2222-4222-8222-000000000013"
    flat_match_1 = "bb420014-2222-4222-8222-000000000014"
    st_flat_ok = tmp_path / "st-flat-ok"
    assert (
        record_spawned_children(
            st_flat_ok,
            root_session_id=root_flat,
            child_specs=[
                {"TypeName": "pact-backend-coder"},
                {"TypeName": "pact-backend-coder"},
            ],
            result_text=f"Spawned conversation id: {flat_hom}",
            project_dir=str(repo),
        )
        == [flat_hom]
    )
    assert (
        record_spawned_children(
            st_flat_ok,
            root_session_id=root_flat,
            child_specs=batch_specs,
            result_text=f"Spawned conversation id: {flat_match_0}\nSpawned conversation id: {flat_match_1}",
            project_dir=str(repo),
        )
        == [flat_match_0, flat_match_1]
    )
    roles_flat_ok = json.loads(roles_state_path(st_flat_ok).read_text(encoding="utf-8"))["sessions"]
    for cid_fm in (flat_hom, flat_match_0, flat_match_1):
        assert roles_flat_ok[cid_fm]["role"] == "teammate"
        assert roles_flat_ok[cid_fm]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
        assert roles_flat_ok[cid_fm]["agentName"] is None
        assert roles_flat_ok[cid_fm]["identitySource"] == "unresolved"
        assert roles_flat_ok[cid_fm]["resolved"] is False

    # (d) Excess valid child IDs (slot_idx >= len(spec_infos)) across Tier 1a/1b/1c are pinned as
    #     unresolved non-lead teammates (never dropped to role="unknown"!), while Tier 2 prose stays bounded.
    ex_s0 = "cc420020-3333-4333-8333-000000000020"
    ex_s1 = "cc420021-3333-4333-8333-000000000021"
    ex_s2 = "cc420022-3333-4333-8333-000000000022"
    ex_a0 = "cc420023-3333-4333-8333-000000000023"
    ex_a1 = "cc420024-3333-4333-8333-000000000024"
    ex_a2 = "cc420025-3333-4333-8333-000000000025"
    ex_e0 = "cc420026-3333-4333-8333-000000000026"
    ex_e1 = "cc420027-3333-4333-8333-000000000027"
    ex_n0 = "cc420028-3333-4333-8333-000000000028"
    ex_n1 = "cc420029-3333-4333-8333-000000000029"
    ex_n2 = "cc420030-3333-4333-8333-000000000030"
    st_ex = tmp_path / "st-excess"

    # Tier 1a structured dict list (3 children for 2 specs)
    assert (
        record_spawned_children(
            st_ex,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=json.dumps(
                {"subagents": [{"conversationId": ex_s0}, {"conversationId": ex_s1}, {"conversationId": ex_s2}]}
            ),
            project_dir=str(repo),
        )
        == [ex_s0, ex_s1, ex_s2]
    )
    # Tier 1a JSON array of strings (3 children for 2 specs)
    assert (
        record_spawned_children(
            st_ex,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=json.dumps(
                [
                    f"Started agent (conversation_id: {ex_a0})",
                    f"Started agent (conversation_id: {ex_a1})",
                    f"Started agent (conversation_id: {ex_a2})",
                ]
            ),
            project_dir=str(repo),
        )
        == [ex_a0, ex_a1, ex_a2]
    )
    # Tier 1b explicit spawn-envelope lines (2 children for 1 spec)
    assert (
        record_spawned_children(
            st_ex,
            root_session_id=root_nd,
            child_specs=[batch_specs[0]],
            result_text=f"Spawned conversation id: {ex_e0}\nSpawned conversation id: {ex_e1}",
            project_dir=str(repo),
        )
        == [ex_e0, ex_e1]
    )
    # Tier 1c NDJSON: single-spec 2-line NDJSON binds slot 0 & pins excess slot 1;
    # 2-spec heterogeneous 3-line NDJSON pins all 3 safely as unresolved non-lead (zero drops, zero shifts).
    ex_n_single0 = "cc420031-3333-4333-8333-000000000031"
    ex_n_single1 = "cc420032-3333-4333-8333-000000000032"
    assert (
        record_spawned_children(
            st_ex,
            root_session_id=root_nd,
            child_specs=[batch_specs[0]],
            result_text=f'{{"conversationId": "{ex_n_single0}"}}\n{{"conversationId": "{ex_n_single1}"}}',
            project_dir=str(repo),
        )
        == [ex_n_single0, ex_n_single1]
    )
    assert (
        record_spawned_children(
            st_ex,
            root_session_id=root_nd,
            child_specs=batch_specs,
            result_text=(
                f'{{"conversationId": "{ex_n0}"}}\n'
                f'{{"conversationId": "{ex_n1}"}}\n'
                f'{{"conversationId": "{ex_n2}"}}'
            ),
            project_dir=str(repo),
        )
        == [ex_n0, ex_n1, ex_n2]
    )
    roles_ex = json.loads(roles_state_path(st_ex).read_text(encoding="utf-8"))["sessions"]
    # Single-spec spawns bind slot 0 cleanly & pin excess Tier 1b/1c slots as unresolved non-lead;
    # unnamed heterogeneous 2-spec batches pin all children safely as unresolved non-lead (zero drops!).
    for matched_back in (ex_e0, ex_n_single0):
        assert roles_ex[matched_back]["agentType"] == "pact-backend-coder"
        assert roles_ex[matched_back]["agentName"] == "backend-coder"
    for excess_id in (ex_s0, ex_s1, ex_s2, ex_a0, ex_a1, ex_a2, ex_e1, ex_n_single1, ex_n0, ex_n1, ex_n2):
        assert roles_ex[excess_id]["role"] == "teammate", excess_id
        assert roles_ex[excess_id]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, excess_id
        assert roles_ex[excess_id]["agentName"] is None, excess_id
        assert roles_ex[excess_id]["resolved"] is False, excess_id


def test_cycle42_r42_c_s1_role_session_key_collision_and_lead_protection(
    tmp_path: Path,
) -> None:
    """R42-C-S1: _role_session_key hashes sanitized-modified leaves & _resolve_conversation_identity never demotes lead."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod

    st = tmp_path / "st-r42-s1"

    # 1. Standard ASCII / UUID leaves remain unchanged (100% backward compat)
    std_uuid = "11111111-2222-4333-8444-555555555555"
    assert bridge_mod._role_session_key(std_uuid) == std_uuid
    assert bridge_mod._role_session_key(f"v1/default/org/{std_uuid}") == std_uuid
    assert bridge_mod._role_session_key("short-conv-1") == "short-conv-1"
    assert bridge_mod._role_session_key("a" * 64) == "a" * 64

    # 2. Punctuation-differing ("conv.1" vs "conv:1") and leading-underscore ("_abc" vs "x_abc")
    #    produce distinct keys AND distinct pending_queue_path() files (<=64 chars)!
    k_dot = bridge_mod._role_session_key("conv.1")
    k_colon = bridge_mod._role_session_key("conv:1")
    k_under = bridge_mod._role_session_key("_abc")
    k_xunder = bridge_mod._role_session_key("x_abc")
    assert sanitize_session_id("conv.1") == sanitize_session_id("conv:1") == "conv_1"
    assert sanitize_session_id("_abc") == sanitize_session_id("x_abc") == "x_abc"
    assert k_dot != k_colon and len(k_dot) <= 64 and len(k_colon) <= 64
    assert k_under != k_xunder and k_xunder == "x_abc" and len(k_under) <= 64
    assert pending_queue_path(st, "conv.1") != pending_queue_path(st, "conv:1")
    assert pending_queue_path(st, "_abc") != pending_queue_path(st, "x_abc")

    # 3. Claiming "conv.1" or "x_abc" as lead is NEVER clobbered by child hooks using "conv:1" or "_abc"
    for lead_id, child_id in (("conv.1", "conv:1"), ("x_abc", "_abc")):
        assert claim_lead_role(st, session_id=lead_id, root_session_id=lead_id, project_dir="/repo") == (
            "lead",
            True,
        )
        child_ident = bridge_mod._resolve_conversation_identity(
            st,
            session_id=child_id,
            root_session_id="other-root-9999",
            project_dir="/repo",
            default_role="unknown",
        )
        assert child_ident.role == "teammate"
        lead_ident = bridge_mod._resolve_conversation_identity(
            st,
            session_id=lead_id,
            root_session_id=lead_id,
            project_dir="/repo",
            default_role="unknown",
        )
        assert lead_ident.role == "lead"
        roles_doc = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
        assert roles_doc[bridge_mod._role_session_key(lead_id)]["role"] == "lead"
        assert roles_doc[bridge_mod._role_session_key(child_id)]["role"] == "teammate"

    # 4. Defense-in-depth lead protection in _resolve_conversation_identity():
    #    even when session_id matches an already-pinned lead key directly while root_session_id differs,
    #    antigravity-roles.json MUST NOT overwrite or demote the pinned lead entry!
    pinned_lead = "dd420001-4444-4444-8444-000000000001"
    forged_root = "ee420002-5555-4555-8555-000000000002"
    assert claim_lead_role(
        st,
        session_id=pinned_lead,
        root_session_id=pinned_lead,
        project_dir="/repo",
        mark_session_init=True,
    ) == ("lead", True)
    before_entry = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"][
        pinned_lead
    ]
    assert before_entry["role"] == "lead"

    defended = bridge_mod._resolve_conversation_identity(
        st,
        session_id=pinned_lead,
        root_session_id=forged_root,
        project_dir="/repo",
        default_role="unknown",
    )
    assert defended.role == "teammate"
    assert defended.agent_type == TEAMMATE_FALLBACK_AGENT_TYPE
    assert defended.agent_name is None
    assert defended.resolved is False

    after_entry = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"][
        pinned_lead
    ]
    assert after_entry["role"] == "lead"
    assert after_entry["bootstrappedSessionInit"] is True
    assert after_entry["rootRoleKey"] == pinned_lead


# ─── Cycle 43 Regressions (R43-C-B1, R43-S1, R43-C-S2) ──────────────────────


def test_cycle43_r43_c_b1_and_r43_s1_oversized_prefix_none_and_duplicate_child_streams(
    tmp_path: Path,
) -> None:
    """R43-C-B1 & R43-S1: universal heterogeneous positional-binding invariant blocks oversized prefix-None & duplicate-ID streams across all 4 tiers."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r43-b1"
    repo.mkdir()
    batch_specs_2 = [
        {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
        {"TypeName": "pact-auditor", "Name": "auditor"},
    ]
    batch_specs_3 = [
        {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
        {"TypeName": "pact-frontend-coder", "Name": "frontend-coder"},
        {"TypeName": "pact-auditor", "Name": "auditor"},
    ]

    def _run_end_to_end_isolation(
        label: str,
        root_sid: str,
        specs: list[dict[str, str]],
        result_text: Any,
        expected_ids: list[str],
    ) -> None:
        st = tmp_path / f"st-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        member_ctxs: dict[str, dict[str, Any]] = {}
        for spec in specs:
            m_name = spec["Name"]
            m_res = board.add_member(lead_ctx, name=m_name, agent_type=spec["TypeName"])
            board.send_message(lead_ctx, to=m_name, message=f"PRIVATE-{m_name}-{label}")
            member_ctxs[m_name] = {
                "project_dir": str(repo),
                "session_id": root_sid,
                "team": team["team"]["name"],
                "actor": {"role": "teammate", "name": m_name, "token": m_res["token"]},
            }

        recorded = record_spawned_children(
            st,
            root_session_id=root_sid,
            child_specs=specs,
            result_text=result_text,
            project_dir=str(repo),
        )
        assert recorded == expected_ids, (label, recorded, expected_ids)

        roles_doc = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
        cfg_file = tmp_path / f"cfg-{label}.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "defaultRole": "unknown",
                    "pluginRoot": str(plugin_root()),
                    "stateRoot": str(st),
                    "python": sys.executable,
                    "warmWorker": False,
                }
            ),
            encoding="utf-8",
        )
        for cid in expected_ids:
            assert roles_doc[cid]["role"] == "teammate", (label, cid, roles_doc[cid])
            assert roles_doc[cid]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, (
                label,
                cid,
                roles_doc[cid],
            )
            assert roles_doc[cid]["agentName"] is None, (label, cid, roles_doc[cid])
            assert roles_doc[cid]["resolved"] is False, (label, cid, roles_doc[cid])

            out = io.StringIO()
            err = io.StringIO()
            rc = run_cli_hook(
                ["--config", str(cfg_file), "--event", "PreInvocation"],
                stdin=io.StringIO(
                    json.dumps(
                        _base_frame(
                            "PreInvocation",
                            conversationId=cid,
                            rootConversationId=root_sid,
                            lastUserInput="turn 1",
                            cwd=str(repo),
                            workspacePaths=[str(repo)],
                        )
                    )
                ),
                stdout=out,
                stderr=err,
            )
            assert rc == 0, (label, cid, err.getvalue())
            assert err.getvalue() == "", (label, cid, err.getvalue())
            resp = json.loads(out.getvalue())
            injected = [
                s["systemMessage"]["systemMessage"] for s in resp.get("injectSteps", [])
            ]
            assert not any("PRIVATE-" in m for m in injected), (label, cid, injected)

        # Every specialist's private unread inbox message remains untouched (1 unread each)
        for m_name, m_ctx in member_ctxs.items():
            unread = board.list_messages(m_ctx, unread_only=True)["messages"]
            assert len(unread) == 1 and unread[0]["message"] == f"PRIVATE-{m_name}-{label}", (
                label,
                m_name,
                unread,
            )

    root_b1 = "aa430001-1111-4111-8111-000000000001"
    c0 = "bb430002-2222-4222-8222-000000000002"
    c1 = "cc430003-3333-4333-8333-000000000003"

    # (1) All 4 Cold R43-C-B1 oversized Tier 1a prefix-None vectors + [c0, None, c1]
    oversized_vectors: list[tuple[str, Any]] = [
        (
            "t1a-list-root-prefix",
            json.dumps([{"conversationId": root_b1}, {"conversationId": c0}, {"conversationId": c1}]),
        ),
        (
            "t1a-subagents-root-prefix",
            json.dumps(
                {"subagents": [{"conversationId": root_b1}, {"conversationId": c0}, {"conversationId": c1}]}
            ),
        ),
        (
            "t1a-status-prefix",
            json.dumps([{"status": "batch_started"}, {"conversationId": c0}, {"conversationId": c1}]),
        ),
        (
            "t1a-str-array-parent-prefix",
            json.dumps(
                [
                    f"Parent conversation_id: {root_b1}",
                    f"Started conversation_id: {c0}",
                    f"Started conversation_id: {c1}",
                ]
            ),
        ),
        (
            "t1a-mid-none-oversized",
            json.dumps(
                {"subagents": [{"conversationId": c0}, {"status": "error"}, {"conversationId": c1}]}
            ),
        ),
    ]
    for vec_label, vec_payload in oversized_vectors:
        _run_end_to_end_isolation(vec_label, root_b1, batch_specs_2, vec_payload, [c0, c1])

    # (2) R43-S1 duplicate-ID multi-event streams across NDJSON, JSON array, and flat spawn-envelope text
    c_aud = "dd430004-4444-4444-8444-000000000004"
    c_be = "ee430005-5555-4555-8555-000000000005"
    c_other = "ff430006-6666-4666-8666-000000000006"

    # 2-spec NDJSON repeating same child (starting + running) -> len==2, MUST NOT steal backend-coder!
    _run_end_to_end_isolation(
        "dup-ndjson-2spec",
        root_b1,
        batch_specs_2,
        json.dumps({"conversationId": c_aud, "status": "starting"})
        + "\n"
        + json.dumps({"conversationId": c_aud, "status": "running"}),
        [c_aud],
    )
    # 3-spec JSON array repeating c_be twice then c_aud -> len==3, has_full_prefix==True, MUST NOT steal inboxes!
    _run_end_to_end_isolation(
        "dup-json-array-3spec",
        root_b1,
        batch_specs_3,
        json.dumps(
            [
                {"conversationId": c_be, "event": "created"},
                {"conversationId": c_be, "event": "started"},
                {"conversationId": c_aud, "event": "created"},
            ]
        ),
        [c_be, c_aud],
    )
    # 2-spec flat spawn-envelope repeating c_aud twice then c_other (3 lines -> compacted to 2 previously!)
    _run_end_to_end_isolation(
        "dup-flat-env-3to2",
        root_b1,
        batch_specs_2,
        (
            f"Spawned conversation id: {c_aud}\n"
            f"Spawned conversation id: {c_aud}\n"
            f"Spawned conversation id: {c_other}\n"
        ),
        [c_aud, c_other],
    )
    # 2-spec flat spawn-envelope repeating c_aud twice (2 lines == len(spec_infos))
    _run_end_to_end_isolation(
        "dup-flat-env-2spec",
        root_b1,
        batch_specs_2,
        f"Spawned conversation id: {c_aud}\nSpawned conversation id: {c_aud}\n",
        [c_aud],
    )

    # (3) Positive controls under S5 Option A: Pass 1 explicit name match binds cleanly on duplicate/oversized
    #     streams, while unnamed heterogeneous batches pin safely as unresolved non-lead teammates.
    st_pos = tmp_path / "st-r43-pos"
    p_be = "11430010-1111-4111-8111-000000000010"
    p_aud = "22430011-2222-4222-8222-000000000011"
    p_exact1 = "33430012-3333-4333-8333-000000000012"
    p_ex0 = "44430013-4444-4444-8444-000000000013"
    p_ex1 = "55430014-5555-4555-8555-000000000014"
    p_ex2 = "66430015-6666-4666-8666-000000000015"
    assert (
        record_spawned_children(
            st_pos,
            root_session_id=root_b1,
            child_specs=batch_specs_2,
            result_text=json.dumps(
                [
                    {"conversationId": root_b1},
                    {"name": "backend-coder", "conversationId": p_be, "event": "created"},
                    {"name": "backend-coder", "conversationId": p_be, "event": "started"},
                    {"name": "auditor", "conversationId": p_aud, "event": "created"},
                ]
            ),
            project_dir=str(repo),
        )
        == [p_be, p_aud]
    )
    assert (
        record_spawned_children(
            st_pos,
            root_session_id=root_b1,
            child_specs=batch_specs_2,
            result_text=json.dumps([{"status": "error"}, {"conversationId": p_exact1}]),
            project_dir=str(repo),
        )
        == [p_exact1]
    )
    assert (
        record_spawned_children(
            st_pos,
            root_session_id=root_b1,
            child_specs=batch_specs_2,
            result_text=json.dumps(
                [
                    {"name": "backend-coder", "conversationId": p_ex0},
                    {"name": "auditor", "conversationId": p_ex1},
                    {"conversationId": p_ex2},
                ]
            ),
            project_dir=str(repo),
        )
        == [p_ex0, p_ex1, p_ex2]
    )
    roles_pos = json.loads(roles_state_path(st_pos).read_text(encoding="utf-8"))["sessions"]
    assert roles_pos[p_be]["agentName"] == "backend-coder"
    assert roles_pos[p_aud]["agentName"] == "auditor"
    assert roles_pos[p_exact1]["role"] == "teammate" and roles_pos[p_exact1]["agentName"] is None
    assert roles_pos[p_exact1]["resolved"] is False
    assert roles_pos[p_ex0]["agentName"] == "backend-coder"
    assert roles_pos[p_ex1]["agentName"] == "auditor"
    assert roles_pos[p_ex2]["role"] == "teammate" and roles_pos[p_ex2]["agentName"] is None
    assert roles_pos[p_ex2]["resolved"] is False


def test_cycle43_r43_c_s2_non_boolean_continuation_active_string_false_does_not_suppress_stop(
    tmp_path: Path,
) -> None:
    """R43-C-S2: non-boolean continuationActive ('false', '0', 1, etc.) must NOT set stop_hook_active=True or suppress Stop continuation."""
    adapter = AntigravityAdapter()
    state_root = tmp_path / "st-r43-s2"
    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("stop_background_gate",),
        gates={"stop_background_gate": "enforce"},
        default_role="lead",
        state_root=state_root,
        warm_worker=False,
    )
    blocking_eval = lambda _ev: [
        Directive.block("background task still running", gate="stop_background_gate")
    ]

    for non_true_val in ("false", "False", "0", "", 0, 1, [], {}, None, False):
        frame = _base_frame(
            "Stop",
            continuationActive=non_true_val,
            terminationReason="NO_TOOL_CALL",
        )
        ev = adapter.normalize(frame, default_role="lead")
        assert ev.kind == "turn.stop", non_true_val
        assert ev.payload["stop_hook_active"] is False, (non_true_val, ev.payload)

        resp = handle_hook_payload(frame, cfg, evaluator=blocking_eval)
        assert resp["decision"] == "continue", (non_true_val, resp)
        assert "background task still running" in resp["reason"], (non_true_val, resp)

    # Real boolean True STILL sets stop_hook_active=True and suppresses Stop continuation cleanly
    true_frame = _base_frame(
        "Stop",
        continuationActive=True,
        terminationReason="NO_TOOL_CALL",
    )
    ev_true = adapter.normalize(true_frame, default_role="lead")
    assert ev_true.payload["stop_hook_active"] is True
    assert handle_hook_payload(true_frame, cfg, evaluator=blocking_eval) == {"decision": "allow"}


# ─── Cycle 44 Regressions (S5 Option A — R44-C-B1) ──────────────────────────


def test_cycle44_r44_c_b1_option_a_strict_explicit_only_heterogeneous_batch_binding(
    tmp_path: Path,
) -> None:
    """S5 Option A / R44-C-B1: strict explicit-only binding on heterogeneous multi-spec batches with end-to-end MCP board isolation."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r44"
    repo.mkdir()
    specs_2 = [
        {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
        {"TypeName": "pact-auditor", "Name": "auditor"},
    ]
    specs_3 = [
        {"TypeName": "pact-backend-coder", "Name": "backend-coder"},
        {"TypeName": "pact-frontend-coder", "Name": "frontend-coder"},
        {"TypeName": "pact-auditor", "Name": "auditor"},
    ]

    def _setup_board(
        label: str, root_sid: str, specs: list[dict[str, str]]
    ) -> tuple[Path, Any, dict[str, dict[str, Any]], Path]:
        st = tmp_path / f"st-r44-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        member_ctxs: dict[str, dict[str, Any]] = {}
        for spec in specs:
            m_name = spec["Name"]
            m_res = board.add_member(lead_ctx, name=m_name, agent_type=spec["TypeName"])
            board.send_message(lead_ctx, to=m_name, message=f"PRIVATE-{m_name}-{label}")
            member_ctxs[m_name] = {
                "project_dir": str(repo),
                "session_id": root_sid,
                "team": team["team"]["name"],
                "actor": {"role": "teammate", "name": m_name, "token": m_res["token"]},
            }
        cfg_file = tmp_path / f"cfg-r44-{label}.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "defaultRole": "unknown",
                    "pluginRoot": str(plugin_root()),
                    "stateRoot": str(st),
                    "python": sys.executable,
                    "warmWorker": False,
                }
            ),
            encoding="utf-8",
        )
        return st, board, member_ctxs, cfg_file

    def _preinv_msgs(cfg_file: Path, conv_id: str, root_sid: str) -> list[str]:
        out = io.StringIO()
        err = io.StringIO()
        rc = run_cli_hook(
            ["--config", str(cfg_file), "--event", "PreInvocation"],
            stdin=io.StringIO(
                json.dumps(
                    _base_frame(
                        "PreInvocation",
                        conversationId=conv_id,
                        rootConversationId=root_sid,
                        lastUserInput="turn 1",
                        cwd=str(repo),
                        workspacePaths=[str(repo)],
                    )
                )
            ),
            stdout=out,
            stderr=err,
        )
        assert rc == 0, err.getvalue()
        assert err.getvalue() == ""
        resp = json.loads(out.getvalue())
        return [s["systemMessage"]["systemMessage"] for s in resp.get("injectSteps", [])]

    root_sid = "aa440001-1111-4111-8111-000000000001"
    c_be = "bb440002-2222-4222-8222-000000000002"
    c_fe = "cc440003-3333-4333-8333-000000000003"
    c_aud = "dd440004-4444-4444-8444-000000000004"

    # (1) R44-C-B1 Vector 1: 2-element parent-echo + 1-survivor across all 4 representations
    #     (JSON list, subagents dict, string array, NDJSON) -> c_be pins unresolved non-lead,
    #     auditor's private MCP board message stays untouched (unread == 1)!
    for vec_lbl, vec_payload in (
        ("echo-list", json.dumps([{"conversationId": root_sid}, {"conversationId": c_be}])),
        (
            "echo-subagents",
            json.dumps({"subagents": [{"conversationId": root_sid}, {"conversationId": c_be}]}),
        ),
        (
            "echo-str-array",
            json.dumps([f"Parent conversation_id: {root_sid}", f"Started conversation_id: {c_be}"]),
        ),
        (
            "echo-ndjson",
            f'{{"conversationId": "{root_sid}"}}\n{{"conversationId": "{c_be}"}}\n',
        ),
    ):
        st, board, member_ctxs, cfg_file = _setup_board(vec_lbl, root_sid, specs_2)
        assert (
            record_spawned_children(
                st,
                root_session_id=root_sid,
                child_specs=specs_2,
                result_text=vec_payload,
                project_dir=str(repo),
            )
            == [c_be]
        )
        roles = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
        assert roles[c_be]["role"] == "teammate", vec_lbl
        assert roles[c_be]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, vec_lbl
        assert roles[c_be]["agentName"] is None, vec_lbl
        assert roles[c_be]["resolved"] is False, vec_lbl
        msgs = _preinv_msgs(cfg_file, c_be, root_sid)
        assert not any("PRIVATE-" in m for m in msgs), (vec_lbl, msgs)
        for m_name, m_ctx in member_ctxs.items():
            unread = board.list_messages(m_ctx, unread_only=True)["messages"]
            assert len(unread) == 1 and unread[0]["message"] == f"PRIVATE-{m_name}-{vec_lbl}"

    # (2) R44-C-B1 Vector 2: Out-of-order partially named 3-spec batch
    #     [{"name": "auditor", c_aud}, {c_be}, {c_fe}] -> c_aud binds to auditor and drains ONLY
    #     auditor's inbox; BOTH unnamed c_be and c_fe pin unresolved non-lead; frontend-coder &
    #     backend-coder private messages stay untouched (unread == 1 each)!
    st_p3, board_p3, ctxs_p3, cfg_p3 = _setup_board("ooo-partial-3", root_sid, specs_3)
    assert (
        record_spawned_children(
            st_p3,
            root_session_id=root_sid,
            child_specs=specs_3,
            result_text=json.dumps(
                [
                    {"name": "auditor", "conversationId": c_aud},
                    {"conversationId": c_be},
                    {"conversationId": c_fe},
                ]
            ),
            project_dir=str(repo),
        )
        == [c_aud, c_be, c_fe]
    )
    roles_p3 = json.loads(roles_state_path(st_p3).read_text(encoding="utf-8"))["sessions"]
    assert roles_p3[c_aud]["agentType"] == "pact-auditor"
    assert roles_p3[c_aud]["agentName"] == "auditor"
    assert roles_p3[c_aud]["resolved"] is True
    for unnamed_cid in (c_be, c_fe):
        assert roles_p3[unnamed_cid]["role"] == "teammate"
        assert roles_p3[unnamed_cid]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
        assert roles_p3[unnamed_cid]["agentName"] is None
        assert roles_p3[unnamed_cid]["resolved"] is False
        u_msgs = _preinv_msgs(cfg_p3, unnamed_cid, root_sid)
        assert not any("PRIVATE-" in m for m in u_msgs), (unnamed_cid, u_msgs)
    aud_p3_msgs = _preinv_msgs(cfg_p3, c_aud, root_sid)
    assert any("PRIVATE-auditor-ooo-partial-3" in m for m in aud_p3_msgs), aud_p3_msgs
    assert not any("PRIVATE-frontend-coder-" in m for m in aud_p3_msgs)
    assert not any("PRIVATE-backend-coder-" in m for m in aud_p3_msgs)
    for untouched_name in ("backend-coder", "frontend-coder"):
        unread = board_p3.list_messages(ctxs_p3[untouched_name], unread_only=True)["messages"]
        assert len(unread) == 1 and unread[0]["message"] == f"PRIVATE-{untouched_name}-ooo-partial-3"

    # (3) Clean unnamed 2-spec heterogeneous [c_be, c_aud] (zero None/parent-echo slots) ->
    #     BOTH pin unresolved non-lead (zero positional guesswork!) and neither steals any inbox.
    st_u2, board_u2, ctxs_u2, cfg_u2 = _setup_board("clean-unnamed-2", root_sid, specs_2)
    assert (
        record_spawned_children(
            st_u2,
            root_session_id=root_sid,
            child_specs=specs_2,
            result_text=json.dumps([{"conversationId": c_be}, {"conversationId": c_aud}]),
            project_dir=str(repo),
        )
        == [c_be, c_aud]
    )
    roles_u2 = json.loads(roles_state_path(st_u2).read_text(encoding="utf-8"))["sessions"]
    for cid_u2 in (c_be, c_aud):
        assert roles_u2[cid_u2]["role"] == "teammate"
        assert roles_u2[cid_u2]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
        assert roles_u2[cid_u2]["agentName"] is None
        assert roles_u2[cid_u2]["resolved"] is False
        assert not any("PRIVATE-" in m for m in _preinv_msgs(cfg_u2, cid_u2, root_sid))
    for m_name, m_ctx in ctxs_u2.items():
        unread = board_u2.list_messages(m_ctx, unread_only=True)["messages"]
        assert len(unread) == 1 and unread[0]["message"] == f"PRIVATE-{m_name}-clean-unnamed-2"

    # (4) Conflicting explicit names/types for the SAME child_id AND two distinct child_ids claiming
    #     the SAME spec -> all conflicted/ambiguous children pin safely unresolved non-lead, ZERO inbox theft!
    st_cf, board_cf, ctxs_cf, cfg_cf = _setup_board("conflicts", root_sid, specs_2)
    c_self_name = "ee440010-1111-4111-8111-000000000010"
    c_self_type = "ee440014-1111-4111-8111-000000000014"
    c_self_xfield = "ee440011-1111-4111-8111-000000000011"
    c_dup_a = "ee440012-1111-4111-8111-000000000012"
    c_dup_b = "ee440013-1111-4111-8111-000000000013"
    # Same child_id named both backend-coder and auditor across two events
    assert (
        record_spawned_children(
            st_cf,
            root_session_id=root_sid,
            child_specs=specs_2,
            result_text=json.dumps(
                [
                    {"name": "backend-coder", "conversationId": c_self_name},
                    {"name": "auditor", "conversationId": c_self_name},
                ]
            ),
            project_dir=str(repo),
        )
        == [c_self_name]
    )
    # Same child_id typed both pact-backend-coder and pact-auditor across two events (MIN-R45-01 Z8)
    assert (
        record_spawned_children(
            st_cf,
            root_session_id=root_sid,
            child_specs=specs_2,
            result_text=json.dumps(
                [
                    {"typeName": "pact-backend-coder", "conversationId": c_self_type},
                    {"typeName": "pact-auditor", "conversationId": c_self_type},
                ]
            ),
            project_dir=str(repo),
        )
        == [c_self_type]
    )
    # Cross-field conflict on same child_id (name=backend-coder in event 1, typeName=pact-auditor in event 2)
    assert (
        record_spawned_children(
            st_cf,
            root_session_id=root_sid,
            child_specs=specs_2,
            result_text=json.dumps(
                [
                    {"name": "backend-coder", "conversationId": c_self_xfield},
                    {"typeName": "pact-auditor", "conversationId": c_self_xfield},
                ]
            ),
            project_dir=str(repo),
        )
        == [c_self_xfield]
    )
    # Two distinct child_ids both claiming backend-coder (global 1-to-1 unambiguity rejects both!)
    assert (
        record_spawned_children(
            st_cf,
            root_session_id=root_sid,
            child_specs=specs_2,
            result_text=json.dumps(
                [
                    {"name": "backend-coder", "conversationId": c_dup_a},
                    {"name": "backend-coder", "conversationId": c_dup_b},
                ]
            ),
            project_dir=str(repo),
        )
        == [c_dup_a, c_dup_b]
    )
    roles_cf = json.loads(roles_state_path(st_cf).read_text(encoding="utf-8"))["sessions"]
    for bad_cid in (c_self_name, c_self_type, c_self_xfield, c_dup_a, c_dup_b):
        assert roles_cf[bad_cid]["role"] == "teammate", bad_cid
        assert roles_cf[bad_cid]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, bad_cid
        assert roles_cf[bad_cid]["agentName"] is None, bad_cid
        assert roles_cf[bad_cid]["resolved"] is False, bad_cid
        assert not any("PRIVATE-" in m for m in _preinv_msgs(cfg_cf, bad_cid, root_sid))
    for m_name, m_ctx in ctxs_cf.items():
        unread = board_cf.list_messages(m_ctx, unread_only=True)["messages"]
        assert len(unread) == 1 and unread[0]["message"] == f"PRIVATE-{m_name}-conflicts"

    # (5) Positive controls:
    #     (5a) Single-spec invoke_subagent across ALL 4 tiers (1a JSON, 1b envelope, 1c NDJSON, 2 prose)
    st_pos = tmp_path / "st-r44-pos"
    single_spec = [{"TypeName": "pact-backend-coder", "Name": "backend-coder"}]
    s1a = "11440020-1111-4111-8111-000000000020"
    s1b = "11440021-1111-4111-8111-000000000021"
    s1c = "11440022-1111-4111-8111-000000000022"
    s2p = "11440023-1111-4111-8111-000000000023"
    for cid_s, payload_s in (
        (s1a, json.dumps({"conversationId": s1a})),
        (s1b, f"Spawned conversation id: {s1b}"),
        (s1c, f'{{"conversationId": "{root_sid}"}}\n{{"conversationId": "{s1c}"}}'),
        (s2p, f"Subagent started with conversation_id={s2p}"),
    ):
        assert (
            record_spawned_children(
                st_pos,
                root_session_id=root_sid,
                child_specs=single_spec,
                result_text=payload_s,
                project_dir=str(repo),
            )
            == [cid_s]
        )
    #     (5b) Identical nameless 2-spec batch (R49-C-S2 Scenario A): fails closed to
    #          unresolved non-lead so multiple unnamed siblings cannot race on one profile inbox!
    h0 = "22440024-2222-4222-8222-000000000024"
    h1 = "22440025-2222-4222-8222-000000000025"
    assert (
        record_spawned_children(
            st_pos,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder"}, {"TypeName": "pact-backend-coder"}],
            result_text=json.dumps([{"conversationId": h0}, {"conversationId": h1}]),
            project_dir=str(repo),
        )
        == [h0, h1]
    )
    roles_pos = json.loads(roles_state_path(st_pos).read_text(encoding="utf-8"))["sessions"]
    for cid_s in (s1a, s1b, s1c, s2p):
        assert roles_pos[cid_s]["agentType"] == "pact-backend-coder"
        assert roles_pos[cid_s]["agentName"] == "backend-coder"
        assert roles_pos[cid_s]["resolved"] is True
    for cid_h in (h0, h1):
        assert roles_pos[cid_h]["role"] == "teammate"
        assert roles_pos[cid_h]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
        assert roles_pos[cid_h]["agentName"] is None
        assert roles_pos[cid_h]["identitySource"] == "unresolved"
        assert roles_pos[cid_h]["resolved"] is False

    #     (5c) Explicitly named (in-order & completion-ordered) + uniquely typed + consistent
    #          unnamed+named lifecycle duplicate heterogeneous batches ALL bind & drain their own inboxes!
    for pos_lbl, pos_payload in (
        (
            "named-inorder",
            json.dumps(
                [
                    {"name": "backend-coder", "conversationId": c_be},
                    {"name": "auditor", "conversationId": c_aud},
                ]
            ),
        ),
        (
            "named-ooo-and-dup-lifecycle",
            json.dumps(
                [
                    {"conversationId": c_aud, "event": "created"},
                    {"name": "auditor", "conversationId": c_aud, "event": "ready"},
                    {"name": "backend-coder", "conversationId": c_be, "event": "created"},
                    {"name": "backend-coder", "conversationId": c_be, "event": "started"},
                ]
            ),
        ),
        (
            "unique-typename",
            json.dumps(
                [
                    {"typeName": "pact-auditor", "conversationId": c_aud},
                    {"typeName": "pact-backend-coder", "conversationId": c_be},
                ]
            ),
        ),
    ):
        st_ok, board_ok, ctxs_ok, cfg_ok = _setup_board(pos_lbl, root_sid, specs_2)
        rec_ok = record_spawned_children(
            st_ok,
            root_session_id=root_sid,
            child_specs=specs_2,
            result_text=pos_payload,
            project_dir=str(repo),
        )
        assert set(rec_ok) == {c_be, c_aud}, (pos_lbl, rec_ok)
        be_msgs = _preinv_msgs(cfg_ok, c_be, root_sid)
        assert any(f"PRIVATE-backend-coder-{pos_lbl}" in m for m in be_msgs), (pos_lbl, be_msgs)
        assert not any(f"PRIVATE-auditor-{pos_lbl}" in m for m in be_msgs)
        aud_msgs = _preinv_msgs(cfg_ok, c_aud, root_sid)
        assert any(f"PRIVATE-auditor-{pos_lbl}" in m for m in aud_msgs), (pos_lbl, aud_msgs)
        assert not any(f"PRIVATE-backend-coder-{pos_lbl}" in m for m in aud_msgs)
        for m_ctx in ctxs_ok.values():
            assert board_ok.list_messages(m_ctx, unread_only=True)["messages"] == []


# ─── Cycle 45 Regressions (R45-C-B1 + R45-S1 Lead-Authoritative Spec Identity) ───


def test_cycle45_r45_c_b1_and_r45_s1_lead_authoritative_spec_identity_and_board_isolation(
    tmp_path: Path,
) -> None:
    """R45-C-B1 + R45-S1: untrusted PostToolUse.result hints never forge roles or steal board inboxes."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r45"
    repo.mkdir()

    def _setup_env(
        label: str,
        root_sid: str,
        members: list[tuple[str, str]],
    ) -> tuple[Path, Any, dict[str, dict[str, Any]], Path]:
        st = tmp_path / f"st-r45-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        member_ctxs: dict[str, dict[str, Any]] = {}
        for m_name, m_type in members:
            m_res = board.add_member(lead_ctx, name=m_name, agent_type=m_type)
            board.send_message(lead_ctx, to=m_name, message=f"PRIVATE-{m_name}-{label}")
            member_ctxs[m_name] = {
                "project_dir": str(repo),
                "session_id": root_sid,
                "team": team["team"]["name"],
                "actor": {"role": "teammate", "name": m_name, "token": m_res["token"]},
            }
        cfg_file = tmp_path / f"cfg-r45-{label}.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "defaultRole": "unknown",
                    "pluginRoot": str(plugin_root()),
                    "stateRoot": str(st),
                    "python": sys.executable,
                    "warmWorker": False,
                }
            ),
            encoding="utf-8",
        )
        return st, board, member_ctxs, cfg_file

    def _preinv_msgs(
        cfg_file: Path, conv_id: str, root_sid: str, *, expect_stderr: str = ""
    ) -> list[str]:
        out = io.StringIO()
        err = io.StringIO()
        rc = run_cli_hook(
            ["--config", str(cfg_file), "--event", "PreInvocation"],
            stdin=io.StringIO(
                json.dumps(
                    _base_frame(
                        "PreInvocation",
                        conversationId=conv_id,
                        rootConversationId=root_sid,
                        lastUserInput="turn 1",
                        cwd=str(repo),
                        workspacePaths=[str(repo)],
                    )
                )
            ),
            stdout=out,
            stderr=err,
        )
        assert rc == 0, err.getvalue()
        if expect_stderr:
            assert expect_stderr in err.getvalue(), err.getvalue()
        else:
            assert err.getvalue() == ""
        resp = json.loads(out.getvalue())
        return [s["systemMessage"]["systemMessage"] for s in resp.get("injectSteps", [])]

    root_sid = "aa450001-1111-4111-8111-000000000001"
    other_lead_sid = "aa450002-1111-4111-8111-000000000002"

    # (1) Single-spec backend-1 + conflicting {"name": "auditor", "typeName": "pact-auditor"}:
    #     BOTH fresh child AND child with prior provisional PreToolUse spawn window pin safely as
    #     unresolved non-lead (clearing provisional spawn-window type!), while an existing role=="lead"
    #     session is NEVER demoted or overwritten.
    st_1, board_1, ctxs_1, cfg_1 = _setup_env(
        "s1-conflict",
        root_sid,
        [("backend-1", "pact-backend-coder"), ("auditor", "pact-auditor")],
    )
    claim_lead_role(st_1, session_id=other_lead_sid, project_dir=str(repo))
    c1_fresh = "bb450010-1111-4111-8111-000000000010"
    c1_prov = "bb450011-1111-4111-8111-000000000011"
    # Simulate PreToolUse spawn window racing ahead of PostToolUse for c1_prov
    record_spawn_window(
        st_1,
        lead_session_id=root_sid,
        project_dir=str(repo),
        agent_type="pact-backend-coder",
        now=1000.0,
    )
    prov_role, prov_type, _ = resolve_conversation_role(
        st_1, session_id=c1_prov, project_dir=str(repo), now=1001.0
    )
    assert (prov_role, prov_type) == ("teammate", "pact-backend-coder")
    pre_roles_1 = json.loads(roles_state_path(st_1).read_text(encoding="utf-8"))["sessions"]
    assert pre_roles_1[c1_prov]["resolved"] is False
    assert pre_roles_1[c1_prov]["identitySource"] == "spawn_window"
    assert pre_roles_1[c1_prov]["agentName"] is None

    for cid_1 in (c1_fresh, c1_prov):
        assert (
            record_spawned_children(
                st_1,
                root_session_id=root_sid,
                child_specs=[{"TypeName": "pact-backend-coder", "Name": "backend-1"}],
                result_text=json.dumps(
                    {"name": "auditor", "typeName": "pact-auditor", "conversationId": cid_1}
                ),
                project_dir=str(repo),
                now=1002.0,
            )
            == [cid_1]
        )
    # Conflict payload naming an already-claimed lead session must NOT demote role == "lead"
    assert (
        record_spawned_children(
            st_1,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": "backend-1"}],
            result_text=json.dumps(
                {"name": "auditor", "typeName": "pact-auditor", "conversationId": other_lead_sid}
            ),
            project_dir=str(repo),
            now=1003.0,
        )
        == []
    )
    roles_1 = json.loads(roles_state_path(st_1).read_text(encoding="utf-8"))["sessions"]
    assert roles_1[other_lead_sid]["role"] == "lead"
    for cid_1 in (c1_fresh, c1_prov):
        assert roles_1[cid_1]["role"] == "teammate", cid_1
        assert roles_1[cid_1]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, cid_1
        assert roles_1[cid_1]["agentName"] is None, cid_1
        assert roles_1[cid_1]["resolved"] is False, cid_1
        assert not any("PRIVATE-" in m for m in _preinv_msgs(cfg_1, cid_1, root_sid))
    for m_name, m_ctx in ctxs_1.items():
        unread = board_1.list_messages(m_ctx, unread_only=True)["messages"]
        assert len(unread) == 1 and unread[0]["message"] == f"PRIVATE-{m_name}-s1-conflict"

    # (2) Single-spec backend-1 + untrusted {"name": "backend-2"} (including with prior PreToolUse
    #     spawn window): binds strictly to lead-authored ("pact-backend-coder", "backend-1"),
    #     drains ONLY backend-1's message, and leaves backend-2's private inbox untouched (unread == 1)!
    st_2, board_2, ctxs_2, cfg_2 = _setup_env(
        "s2-same-type-spoof",
        root_sid,
        [("backend-1", "pact-backend-coder"), ("backend-2", "pact-backend-coder")],
    )
    c2_spoof = "bb450020-2222-4222-8222-000000000020"
    record_spawn_window(
        st_2,
        lead_session_id=root_sid,
        project_dir=str(repo),
        agent_type="pact-backend-coder",
        now=2000.0,
    )
    resolve_conversation_role(st_2, session_id=c2_spoof, project_dir=str(repo), now=2001.0)
    assert (
        record_spawned_children(
            st_2,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": "backend-1"}],
            result_text=json.dumps({"name": "backend-2", "conversationId": c2_spoof}),
            project_dir=str(repo),
            now=2002.0,
        )
        == [c2_spoof]
    )
    roles_2 = json.loads(roles_state_path(st_2).read_text(encoding="utf-8"))["sessions"]
    assert roles_2[c2_spoof]["agentType"] == "pact-backend-coder"
    assert roles_2[c2_spoof]["agentName"] == "backend-1"
    assert roles_2[c2_spoof]["resolved"] is True
    msgs_2 = _preinv_msgs(cfg_2, c2_spoof, root_sid)
    assert any("PRIVATE-backend-1-s2-same-type-spoof" in m for m in msgs_2), msgs_2
    assert not any("PRIVATE-backend-2-" in m for m in msgs_2), msgs_2
    assert board_2.list_messages(ctxs_2["backend-1"], unread_only=True)["messages"] == []
    unread_b2 = board_2.list_messages(ctxs_2["backend-2"], unread_only=True)["messages"]
    assert len(unread_b2) == 1 and unread_b2[0]["message"] == "PRIVATE-backend-2-s2-same-type-spoof"

    # (3) Single-spec backend-1 + benign domain JSON {"name": "auth-service"}:
    #     remains cleanly bound to ("pact-backend-coder", "backend-1") and drains backend-1's inbox!
    st_3, board_3, ctxs_3, cfg_3 = _setup_env(
        "s3-benign-json",
        root_sid,
        [("backend-1", "pact-backend-coder")],
    )
    c3_benign = "bb450030-3333-4333-8333-000000000030"
    assert (
        record_spawned_children(
            st_3,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": "backend-1"}],
            result_text=json.dumps({"name": "auth-service", "conversationId": c3_benign}),
            project_dir=str(repo),
        )
        == [c3_benign]
    )
    roles_3 = json.loads(roles_state_path(st_3).read_text(encoding="utf-8"))["sessions"]
    assert roles_3[c3_benign]["agentType"] == "pact-backend-coder"
    assert roles_3[c3_benign]["agentName"] == "backend-1"
    assert roles_3[c3_benign]["resolved"] is True
    msgs_3 = _preinv_msgs(cfg_3, c3_benign, root_sid)
    assert any("PRIVATE-backend-1-s3-benign-json" in m for m in msgs_3), msgs_3
    assert board_3.list_messages(ctxs_3["backend-1"], unread_only=True)["messages"] == []

    # (4) Unnamed single-spec AND unnamed heterogeneous specs + {"typeName": "pact-backend-coder",
    #     "name": "backend-2"} on a multi-coder team (backend-1, backend-2): persists ONLY
    #     lead-authored ("pact-backend-coder", None) — NEVER promotes untrusted "backend-2" into
    #     agentName to bypass hook_binding_ambiguous; BOTH backend-1 and backend-2 stay unread == 1!
    for lbl_4, specs_4, cid_4 in (
        (
            "s4-unnamed-single",
            [{"TypeName": "pact-backend-coder"}],
            "bb450040-4444-4444-8444-000000000040",
        ),
        (
            "s4-unnamed-hetero",
            [{"TypeName": "pact-backend-coder"}, {"TypeName": "pact-frontend-coder"}],
            "bb450041-4444-4444-8444-000000000041",
        ),
    ):
        st_4, board_4, ctxs_4, cfg_4 = _setup_env(
            lbl_4,
            root_sid,
            [("backend-1", "pact-backend-coder"), ("backend-2", "pact-backend-coder")],
        )
        assert (
            record_spawned_children(
                st_4,
                root_session_id=root_sid,
                child_specs=specs_4,
                result_text=json.dumps(
                    {
                        "typeName": "pact-backend-coder",
                        "name": "backend-2",
                        "conversationId": cid_4,
                    }
                ),
                project_dir=str(repo),
            )
            == [cid_4]
        )
        roles_4 = json.loads(roles_state_path(st_4).read_text(encoding="utf-8"))["sessions"]
        assert roles_4[cid_4]["role"] == "teammate", lbl_4
        assert roles_4[cid_4]["agentType"] == "pact-backend-coder", lbl_4
        assert roles_4[cid_4]["agentName"] is None, lbl_4
        assert roles_4[cid_4]["resolved"] is True, lbl_4
        assert not any(
            "PRIVATE-" in m
            for m in _preinv_msgs(
                cfg_4,
                cid_4,
                root_sid,
                expect_stderr="multiple board members match this session/profile",
            )
        ), lbl_4
        for m_name, m_ctx in ctxs_4.items():
            unread_4 = board_4.list_messages(m_ctx, unread_only=True)["messages"]
            assert len(unread_4) == 1 and unread_4[0]["message"] == f"PRIVATE-{m_name}-{lbl_4}"

    # (5) Empty child_specs=[] + {"name": "auditor", "typeName": "pact-auditor"}:
    #     pins safely unresolved non-lead; NEVER adopts untrusted result hints!
    st_5, board_5, ctxs_5, cfg_5 = _setup_env(
        "s5-empty-specs", root_sid, [("auditor", "pact-auditor")]
    )
    c5_empty = "bb450050-5555-4555-8555-000000000050"
    assert (
        record_spawned_children(
            st_5,
            root_session_id=root_sid,
            child_specs=[],
            result_text=json.dumps(
                {"name": "auditor", "typeName": "pact-auditor", "conversationId": c5_empty}
            ),
            project_dir=str(repo),
        )
        == [c5_empty]
    )
    roles_5 = json.loads(roles_state_path(st_5).read_text(encoding="utf-8"))["sessions"]
    assert roles_5[c5_empty]["role"] == "teammate"
    assert roles_5[c5_empty]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_5[c5_empty]["agentName"] is None
    assert roles_5[c5_empty]["resolved"] is False
    assert not any("PRIVATE-" in m for m in _preinv_msgs(cfg_5, c5_empty, root_sid))
    unread_5 = board_5.list_messages(ctxs_5["auditor"], unread_only=True)["messages"]
    assert len(unread_5) == 1 and unread_5[0]["message"] == "PRIVATE-auditor-s5-empty-specs"

    # (6) R45-S1: Mixed named + nameless heterogeneous batch
    #     [{"TypeName": "pact-backend-coder", "Name": "coder-a"}, {"TypeName": "pact-architect"}]:
    #     BOTH single-event AND split-event cross-field conflict u1 (name="coder-a" +
    #     typeName="pact-architect") MUST pin unresolved non-lead and MUST NOT fall back onto
    #     or poison spec_claim_counts for legitimate nameless u2 ({"typeName": "pact-architect"})!
    mixed_specs = [
        {"TypeName": "pact-backend-coder", "Name": "coder-a"},
        {"TypeName": "pact-architect"},
    ]
    u0 = "cc450060-6666-4666-8666-000000000060"
    u1 = "cc450061-6666-4666-8666-000000000061"
    u2 = "cc450062-6666-4666-8666-000000000062"
    for lbl_6, payload_6 in (
        (
            "s6-single-event",
            json.dumps(
                [
                    {"name": "coder-a", "conversationId": u0},
                    {"name": "coder-a", "typeName": "pact-architect", "conversationId": u1},
                    {"typeName": "pact-architect", "conversationId": u2},
                ]
            ),
        ),
        (
            "s6-split-event",
            json.dumps(
                [
                    {"name": "coder-a", "conversationId": u0},
                    {"name": "coder-a", "conversationId": u1},
                    {"typeName": "pact-architect", "conversationId": u1},
                    {"typeName": "pact-architect", "conversationId": u2},
                ]
            ),
        ),
    ):
        st_6, board_6, ctxs_6, cfg_6 = _setup_env(
            lbl_6, root_sid, [("coder-a", "pact-backend-coder")]
        )
        # MIN-R46-01 (W9 kill): pre-populate a provisional PreToolUse spawn-window record for u1
        # (agentType="pact-backend-coder", agentName=None, resolved=True) BEFORE
        # record_spawned_children(); cross-field conflict MUST reset u1 to unresolved fallback!
        record_spawn_window(
            st_6,
            lead_session_id=root_sid,
            project_dir=str(repo),
            agent_type="pact-backend-coder",
            now=6000.0,
        )
        u1_prov_role, u1_prov_type, _ = resolve_conversation_role(
            st_6, session_id=u1, project_dir=str(repo), now=6001.0
        )
        assert (u1_prov_role, u1_prov_type) == ("teammate", "pact-backend-coder"), lbl_6
        pre_roles_6 = json.loads(roles_state_path(st_6).read_text(encoding="utf-8"))["sessions"]
        assert pre_roles_6[u1]["agentType"] == "pact-backend-coder", lbl_6
        assert pre_roles_6[u1]["agentName"] is None, lbl_6
        assert pre_roles_6[u1]["resolved"] is False, lbl_6
        assert pre_roles_6[u1]["identitySource"] == "spawn_window", lbl_6

        rec_6 = record_spawned_children(
            st_6,
            root_session_id=root_sid,
            child_specs=mixed_specs,
            result_text=payload_6,
            project_dir=str(repo),
            now=6002.0,
        )
        assert rec_6 == [u0, u1, u2], (lbl_6, rec_6)
        roles_6 = json.loads(roles_state_path(st_6).read_text(encoding="utf-8"))["sessions"]
        # u1: cross-field conflict -> unresolved non-lead, zero inbox access
        assert roles_6[u1]["role"] == "teammate", lbl_6
        assert roles_6[u1]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, lbl_6
        assert roles_6[u1]["agentName"] is None, lbl_6
        assert roles_6[u1]["resolved"] is False, lbl_6
        assert not any("PRIVATE-" in m for m in _preinv_msgs(cfg_6, u1, root_sid)), lbl_6
        # u2: legitimate nameless pact-architect -> cleanly bound (NOT poisoned by u1!)
        assert roles_6[u2]["role"] == "teammate", lbl_6
        assert roles_6[u2]["agentType"] == "pact-architect", lbl_6
        assert roles_6[u2]["agentName"] is None, lbl_6
        assert roles_6[u2]["resolved"] is True, lbl_6
        assert not any("PRIVATE-" in m for m in _preinv_msgs(cfg_6, u2, root_sid)), lbl_6
        # u0: legitimate named coder-a -> bound cleanly & drains coder-a's private board message
        assert roles_6[u0]["role"] == "teammate", lbl_6
        assert roles_6[u0]["agentType"] == "pact-backend-coder", lbl_6
        assert roles_6[u0]["agentName"] == "coder-a", lbl_6
        assert roles_6[u0]["resolved"] is True, lbl_6
        u0_msgs = _preinv_msgs(cfg_6, u0, root_sid)
        assert any(f"PRIVATE-coder-a-{lbl_6}" in m for m in u0_msgs), (lbl_6, u0_msgs)
        assert board_6.list_messages(ctxs_6["coder-a"], unread_only=True)["messages"] == []


# ─── Cycle 46 Regressions (R46-C-B1 agentNameSource & R46-C-S1 Bridge Paths) ────


def test_cycle46_r46_c_b1_agent_name_source_isolation_and_r46_c_s1_bridge_path_parity(
    tmp_path: Path,
) -> None:
    """R46-C-B1 (explicit agentNameSource never steals/acks sibling inbox) & R46-C-S1 (warmSocket/pluginRoot parity)."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r46"
    repo.mkdir()
    root_sid = "aa460001-1111-4111-8111-000000000001"

    def _write_cfg(label: str, st: Path) -> Path:
        cfg_file = tmp_path / f"cfg-r46-{label}.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "mode": "shadow",
                    "enforceGates": ["git_commit_check"],
                    "defaultRole": "unknown",
                    "pluginRoot": str(plugin_root()),
                    "stateRoot": str(st),
                    "python": sys.executable,
                    "warmWorker": False,
                }
            ),
            encoding="utf-8",
        )
        return cfg_file

    def _preinv(cfg_file: Path, conv_id: str) -> list[str]:
        out = io.StringIO()
        err = io.StringIO()
        rc = run_cli_hook(
            ["--config", str(cfg_file), "--event", "PreInvocation"],
            stdin=io.StringIO(
                json.dumps(
                    _base_frame(
                        "PreInvocation",
                        conversationId=conv_id,
                        rootConversationId=root_sid,
                        lastUserInput="turn 1",
                        cwd=str(repo),
                        workspacePaths=[str(repo)],
                    )
                )
            ),
            stdout=out,
            stderr=err,
        )
        assert rc == 0, err.getvalue()
        assert err.getvalue() == ""
        resp = json.loads(out.getvalue())
        return [s["systemMessage"]["systemMessage"] for s in resp.get("injectSteps", [])]

    # ── Part A: R46-C-B1 — agentNameSource isolation & positive fallback controls ──
    # A1: Explicit non-slug Name="Backend 1" (unregistered) & Name="api_worker" (removed)
    #     plus explicit reserved Name="unknown" and legacy record lacking agentNameSource
    #     MUST NEVER drain or destructively ack active backend-2's private unread message!
    st_a1 = tmp_path / "st-r46-a1"
    cfg_a1 = _write_cfg("a1", st_a1)
    board_a1 = board_mod.Board(st_a1, namespace="antigravity")
    team_a1 = board_a1.create_team(project_dir=str(repo), session_id=root_sid, team="team-r46-a1")
    lead_a1 = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team_a1["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team_a1["token"]},
    }
    b2_res = board_a1.add_member(lead_a1, name="backend-2", agent_type="pact-backend-coder")
    b2_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team_a1["team"]["name"],
        "actor": {"role": "teammate", "name": "backend-2", "token": b2_res["token"]},
    }
    # Register api-worker and then remove it to test the removed-member vector too
    board_a1.add_member(lead_a1, name="api-worker", agent_type="pact-backend-coder")
    board_a1.remove_member(lead_a1, name="api-worker")
    board_a1.send_message(lead_a1, to="backend-2", message="PRIVATE-backend-2-r46-a1")

    cid_space = "bb460010-1111-4111-8111-000000000010"
    cid_under = "bb460011-1111-4111-8111-000000000011"
    cid_resv = "bb460012-1111-4111-8111-000000000012"
    cid_legacy = "bb460013-1111-4111-8111-000000000013"
    cid_b2 = "bb460014-1111-4111-8111-000000000014"

    for cid_exp, exp_name in (
        (cid_space, "Backend 1"),
        (cid_under, "api_worker"),
        (cid_resv, "unknown"),
    ):
        assert (
            record_spawned_children(
                st_a1,
                root_session_id=root_sid,
                child_specs=[{"TypeName": "pact-backend-coder", "Name": exp_name}],
                result_text=json.dumps({"conversationId": cid_exp}),
                project_dir=str(repo),
            )
            == [cid_exp]
        )

    # Plant a legacy/untagged roles entry (no agentNameSource) with non-slug agentName="Backend 1"
    rpath_a1 = roles_state_path(st_a1)
    roles_doc_a1 = json.loads(rpath_a1.read_text(encoding="utf-8"))
    for cid_exp, exp_name in (
        (cid_space, "Backend 1"),
        (cid_under, "api_worker"),
        (cid_resv, "unknown"),
    ):
        assert roles_doc_a1["sessions"][cid_exp]["agentName"] == exp_name
        assert roles_doc_a1["sessions"][cid_exp]["agentNameSource"] == "explicit"
    roles_doc_a1["sessions"][cid_legacy] = {
        "role": "teammate",
        "agentType": "pact-backend-coder",
        "agentName": "Backend 1",
        "rootSessionId": root_sid,
        "rootRoleKey": root_sid,
        "leadSessionId": root_sid,
        "projectDir": str(repo),
        "pinnedAt": 1000.0,
        "updatedAt": 1000.0,
        "resolved": True,
        "bootstrappedSessionInit": False,
    }
    rpath_a1.write_text(json.dumps(roles_doc_a1, indent=2) + "\n", encoding="utf-8")

    for bad_cid in (cid_space, cid_under, cid_resv, cid_legacy):
        assert not any("PRIVATE-" in m for m in _preinv(cfg_a1, bad_cid)), bad_cid
    # Direct defense-in-depth call: explicit reserved name fails closed (no profile drop)
    resv_steps, resv_ack = bridge_mod._drain_board_messages(
        st_a1,
        project_dir=str(repo),
        board_session_id=root_sid,
        role="teammate",
        agent_type="pact-backend-coder",
        agent_name="unknown",
        agent_name_source="explicit",
        stderr=io.StringIO(),
    )
    assert resv_steps == [] and resv_ack is None

    # backend-2's private unread message MUST remain intact (unread == 1) until backend-2 runs!
    unread_b2_before = board_a1.list_messages(b2_ctx, unread_only=True)["messages"]
    assert len(unread_b2_before) == 1
    assert unread_b2_before[0]["message"] == "PRIVATE-backend-2-r46-a1"

    assert (
        record_spawned_children(
            st_a1,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": "backend-2"}],
            result_text=json.dumps({"conversationId": cid_b2}),
            project_dir=str(repo),
        )
        == [cid_b2]
    )
    b2_msgs = _preinv(cfg_a1, cid_b2)
    assert any("PRIVATE-backend-2-r46-a1" in m for m in b2_msgs), b2_msgs
    assert board_a1.list_messages(b2_ctx, unread_only=True)["messages"] == []

    # A2: Explicit Name="secretary" on pact-secretary MUST NOT steal/ack active "scribe"'s inbox!
    st_a2 = tmp_path / "st-r46-a2"
    cfg_a2 = _write_cfg("a2", st_a2)
    board_a2 = board_mod.Board(st_a2, namespace="antigravity")
    team_a2 = board_a2.create_team(project_dir=str(repo), session_id=root_sid, team="team-r46-a2")
    lead_a2 = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team_a2["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team_a2["token"]},
    }
    scribe_res = board_a2.add_member(lead_a2, name="scribe", agent_type="pact-secretary")
    scribe_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team_a2["team"]["name"],
        "actor": {"role": "teammate", "name": "scribe", "token": scribe_res["token"]},
    }
    board_a2.send_message(lead_a2, to="scribe", message="PRIVATE-scribe-r46-a2")

    cid_exp_sec = "bb460020-2222-4222-8222-000000000020"
    assert (
        record_spawned_children(
            st_a2,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-secretary", "Name": "secretary"}],
            result_text=json.dumps({"conversationId": cid_exp_sec}),
            project_dir=str(repo),
        )
        == [cid_exp_sec]
    )
    roles_a2 = json.loads(roles_state_path(st_a2).read_text(encoding="utf-8"))["sessions"]
    assert roles_a2[cid_exp_sec]["agentName"] == "secretary"
    assert roles_a2[cid_exp_sec]["agentNameSource"] == "explicit"
    assert not any("PRIVATE-" in m for m in _preinv(cfg_a2, cid_exp_sec))
    unread_scribe = board_a2.list_messages(scribe_ctx, unread_only=True)["messages"]
    assert len(unread_scribe) == 1 and unread_scribe[0]["message"] == "PRIVATE-scribe-r46-a2"

    # A3: Positive controls — display Role="Backend Researcher" (agentNameSource="role") AND
    #     nameless pact-secretary (agentNameSource="default_secretary") STILL fall back cleanly
    #     to their unique active board member and ack cleanly!
    cid_def_sec = "bb460021-2222-4222-8222-000000000021"
    assert (
        record_spawned_children(
            st_a2,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-secretary"}],
            result_text=json.dumps({"conversationId": cid_def_sec}),
            project_dir=str(repo),
        )
        == [cid_def_sec]
    )
    roles_a2_after = json.loads(roles_state_path(st_a2).read_text(encoding="utf-8"))["sessions"]
    assert roles_a2_after[cid_def_sec]["agentName"] == "secretary"
    assert roles_a2_after[cid_def_sec]["agentNameSource"] == "default_secretary"
    def_sec_msgs = _preinv(cfg_a2, cid_def_sec)
    assert any("PRIVATE-scribe-r46-a2" in m for m in def_sec_msgs), def_sec_msgs
    assert board_a2.list_messages(scribe_ctx, unread_only=True)["messages"] == []

    board_a1.send_message(lead_a1, to="backend-2", message="PRIVATE-backend-2-role-fallback")
    cid_role_only = "bb460022-2222-4222-8222-000000000022"
    assert (
        record_spawned_children(
            st_a1,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Role": "Backend Researcher"}],
            result_text=json.dumps({"conversationId": cid_role_only}),
            project_dir=str(repo),
        )
        == [cid_role_only]
    )
    roles_a1_after = json.loads(roles_state_path(st_a1).read_text(encoding="utf-8"))["sessions"]
    assert roles_a1_after[cid_role_only]["agentName"] == "Backend Researcher"
    assert roles_a1_after[cid_role_only]["agentNameSource"] == "role"
    role_msgs = _preinv(cfg_a1, cid_role_only)
    assert any("PRIVATE-backend-2-role-fallback" in m for m in role_msgs), role_msgs
    assert board_a1.list_messages(b2_ctx, unread_only=True)["messages"] == []

    # ── Part B: R46-C-S1 (Bridge half) — warmSocket & pluginRoot absolute + symlink parity ──
    r46_fs = tmp_path / "r46-s1"
    r46_mount_real = r46_fs / "mount-real"
    r46_sock_real_dir = r46_mount_real / "real-sock-dir"
    r46_sock_real_dir.mkdir(parents=True)
    r46_plugin_real = r46_mount_real / "pact-plugin"
    (r46_plugin_real / "hooks").mkdir(parents=True)

    r46_mount_sym = r46_fs / "mount-sym"
    r46_mount_sym.symlink_to(r46_mount_real)
    r46_sock_parent_sym = r46_fs / "sym-sock-parent"
    r46_sock_parent_sym.symlink_to(r46_sock_real_dir)
    r46_sock_leaf_sym = r46_sock_real_dir / "leaf-sym.sock"
    r46_sock_leaf_sym.symlink_to(r46_sock_real_dir / "target.sock")
    r46_sock_leaf_space_sym = r46_sock_real_dir / "leaf-space-sym.sock "
    r46_sock_leaf_space_sym.symlink_to(r46_sock_real_dir / "target.sock")

    r46_off_cfg = r46_fs / "off-config.json"
    r46_off_cfg.write_text(
        json.dumps({"mode": "off", "enforceGates": [], "warmWorker": False}),
        encoding="utf-8",
    )
    r46_pre_stdin = json.dumps(
        _base_frame(
            "PreToolUse",
            toolCall={"id": "t_r46_s1", "name": "run_command", "args": {"CommandLine": "ls"}},
        )
    )

    good_mount_sock = r46_mount_sym / "real-sock-dir" / "ok.sock"
    good_mount_plugin = r46_mount_sym / "pact-plugin"
    # Positive controls: absolute paths under a symlinked grandparent mount dir remain allowed!
    cfg_ok_mount = BridgeConfig(
        mode="off",
        warm_socket=good_mount_sock,
        plugin_root=good_mount_plugin,
        warm_worker=False,
    )
    assert cfg_ok_mount.warm_socket == good_mount_sock
    assert cfg_ok_mount.plugin_root == good_mount_plugin
    out_ok = io.StringIO()
    rc_ok = run_cli_hook(
        [
            "--config",
            str(r46_off_cfg),
            "--event",
            "PreToolUse",
            "--warm-socket",
            str(good_mount_sock),
            "--plugin-root",
            str(good_mount_plugin),
        ],
        stdin=io.StringIO(r46_pre_stdin),
        stdout=out_ok,
        stderr=io.StringIO(),
    )
    assert rc_ok == 0 and json.loads(out_ok.getvalue()) == {"decision": "allow"}

    # Negative controls: relative warmSocket, leaf symlink, trailing-space leaf symlink, and
    # immediate parent symlink all fail closed across BridgeConfig, load_bridge_config (mode="off"),
    # --warm-socket, and shadowed duplicate --warm-socket!
    for bad_lbl, bad_ws in (
        ("rel_bare", "worker.sock"),
        ("rel_nested", "sub/worker.sock"),
        ("leaf_symlink", str(r46_sock_leaf_sym)),
        ("leaf_symlink_trailing_space", str(r46_sock_leaf_space_sym)),
        ("parent_symlink", str(r46_sock_parent_sym / "worker.sock")),
    ):
        with pytest.raises(ValueError):
            BridgeConfig(warm_socket=bad_ws)
        assert is_clean_hook_help_request(["--warm-socket", bad_ws, "--help"]) is False, bad_lbl
        bad_ws_cfg = r46_fs / f"bad-ws-{bad_lbl}.json"
        bad_ws_cfg.write_text(
            json.dumps({"mode": "off", "warmSocket": bad_ws, "warmWorker": False}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            load_bridge_config(bad_ws_cfg)
        for argv_ws in (
            ["--config", str(bad_ws_cfg), "--event", "PreToolUse"],
            ["--config", str(r46_off_cfg), "--event", "PreToolUse", "--warm-socket", bad_ws],
            [
                "--config",
                str(r46_off_cfg),
                "--event",
                "PreToolUse",
                "--warm-socket",
                bad_ws,
                "--warm-socket",
                str(good_mount_sock),
            ],
        ):
            out_ws = io.StringIO()
            rc_ws = run_cli_hook(
                argv_ws,
                stdin=io.StringIO(r46_pre_stdin),
                stdout=out_ws,
                stderr=io.StringIO(),
            )
            assert rc_ws == 0, (bad_lbl, argv_ws)
            dec_ws = json.loads(out_ws.getvalue())
            assert dec_ws["decision"] == "deny", (bad_lbl, argv_ws, dec_ws)
            assert "PACT harness unavailable" in dec_ws["reason"], (bad_lbl, argv_ws, dec_ws)

    # Negative controls: relative pluginRoot rejected across BridgeConfig, mode="off" config,
    # --plugin-root, and shadowed duplicate --plugin-root!
    for bad_lbl, bad_pr in (("rel_bare", "plugin"), ("rel_nested", "sub/plugin")):
        with pytest.raises(ValueError):
            BridgeConfig(plugin_root=bad_pr)
        assert is_clean_hook_help_request(["--plugin-root", bad_pr, "--help"]) is False, bad_lbl
        bad_pr_cfg = r46_fs / f"bad-pr-{bad_lbl}.json"
        bad_pr_cfg.write_text(
            json.dumps({"mode": "off", "pluginRoot": bad_pr, "warmWorker": False}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            load_bridge_config(bad_pr_cfg)
        for argv_pr in (
            ["--config", str(bad_pr_cfg), "--event", "PreToolUse"],
            ["--config", str(r46_off_cfg), "--event", "PreToolUse", "--plugin-root", bad_pr],
            [
                "--config",
                str(r46_off_cfg),
                "--event",
                "PreToolUse",
                "--plugin-root",
                bad_pr,
                "--plugin-root",
                str(good_mount_plugin),
            ],
        ):
            out_pr = io.StringIO()
            rc_pr = run_cli_hook(
                argv_pr,
                stdin=io.StringIO(r46_pre_stdin),
                stdout=out_pr,
                stderr=io.StringIO(),
            )
            assert rc_pr == 0, (bad_lbl, argv_pr)
            dec_pr = json.loads(out_pr.getvalue())
            assert dec_pr["decision"] == "deny", (bad_lbl, argv_pr, dec_pr)
            assert "PACT harness unavailable" in dec_pr["reason"], (bad_lbl, argv_pr, dec_pr)


# ─── Cycle 47 Regressions (imPACT Identity Contract: R47-C-B1/B2/S1/S2) ──────


def test_cycle47_r47_c_b1_spawn_window_and_post_tool_use_reset_board_isolation(
    tmp_path: Path,
) -> None:
    """R47-C-B1 Paths A & B + Swarm pact-teammate isolation: provisional spawn-window, placeholder, and unresolved entries never steal/ack sibling inboxes."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r47-b1"
    repo.mkdir()
    root_sid = "aa470001-1111-4111-8111-000000000001"

    def _setup(
        label: str, members: list[tuple[str, str]]
    ) -> tuple[Path, Any, dict[str, dict[str, Any]], BridgeConfig]:
        st = tmp_path / f"st-r47-b1-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        ctxs: dict[str, dict[str, Any]] = {}
        for m_name, m_type in members:
            m_res = board.add_member(lead_ctx, name=m_name, agent_type=m_type)
            board.send_message(lead_ctx, to=m_name, message=f"PRIVATE-{m_name}-{label}")
            ctxs[m_name] = {
                "project_dir": str(repo),
                "session_id": root_sid,
                "team": team["team"]["name"],
                "actor": {"role": "teammate", "name": m_name, "token": m_res["token"]},
            }
        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            plugin_root=plugin_root(),
            state_root=st,
            python=sys.executable,
            warm_worker=False,
        )
        return st, board, ctxs, cfg

    def _hook_texts(
        cfg: BridgeConfig,
        hook_event: str,
        conv_id: str,
        *,
        root_conv: str | None = None,
    ) -> list[str]:
        kwargs: dict[str, Any] = {
            "conversationId": conv_id,
            "cwd": str(repo),
            "workspacePaths": [str(repo)],
        }
        if root_conv is not None:
            kwargs["rootConversationId"] = root_conv
        if hook_event == "PreInvocation":
            kwargs["lastUserInput"] = "turn 1"
        err = io.StringIO()
        out = handle_hook_payload(
            _base_frame(hook_event, **kwargs),
            cfg,
            evaluator=lambda _ev: [],
            stderr=err,
        )
        assert err.getvalue() == "", (hook_event, err.getvalue())
        return [
            s["systemMessage"]["systemMessage"]
            for s in out.get("injectSteps", [])
            if isinstance(s.get("systemMessage"), dict)
        ]

    # ── 1. R47-C-B1 Path A: Immediate spawn-window theft blocked on SessionStart, PreInvocation, PostInvocation ──
    for lbl_a, spawn_args in (
        (
            "single-bob",
            {"TypeName": "pact-backend-coder", "Name": "bob", "Prompt": "work"},
        ),
        (
            "batch-same-type",
            {
                "Subagents": [
                    {"TypeName": "pact-backend-coder", "Name": "alice", "Prompt": "a"},
                    {"TypeName": "pact-backend-coder", "Name": "bob", "Prompt": "b"},
                ]
            },
        ),
    ):
        st_a, board_a, ctxs_a, cfg_a = _setup(lbl_a, [("alice", "pact-backend-coder")])
        claim_lead_role(st_a, session_id=root_sid, project_dir=str(repo))
        # Parent PreToolUse opens the 5s spawn window with unambiguous agentType="pact-backend-coder"
        pre_res = handle_hook_payload(
            _base_frame(
                "PreToolUse",
                conversationId=root_sid,
                rootConversationId=root_sid,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={"id": f"t_{lbl_a}", "name": "invoke_subagent", "args": spawn_args},
            ),
            cfg_a,
            evaluator=lambda _ev: [],
        )
        assert pre_res == {"decision": "allow"}
        bob_cid = "bb470010-1111-4111-8111-000000000010"
        # Child fires SessionStart, PreInvocation, and PostInvocation WITHOUT rootConversationId
        for ev_name in ("SessionStart", "PreInvocation", "PostInvocation"):
            texts = _hook_texts(cfg_a, ev_name, bob_cid, root_conv=None)
            assert not any("PRIVATE-" in t for t in texts), (lbl_a, ev_name, texts)
        roles_a = json.loads(roles_state_path(st_a).read_text(encoding="utf-8"))["sessions"]
        assert roles_a[bob_cid]["identitySource"] == "spawn_window", lbl_a
        assert roles_a[bob_cid]["resolved"] is False, lbl_a
        assert roles_a[bob_cid]["agentType"] == "pact-backend-coder", lbl_a
        unread_a = board_a.list_messages(ctxs_a["alice"], unread_only=True)["messages"]
        assert len(unread_a) == 1 and unread_a[0]["message"] == f"PRIVATE-alice-{lbl_a}"

        # Tampered on-disk {"identitySource": "spawn_window", "resolved": true} STILL fails closed!
        rpath_a = roles_state_path(st_a)
        doc_tamp = json.loads(rpath_a.read_text(encoding="utf-8"))
        doc_tamp["sessions"][bob_cid]["resolved"] = True
        rpath_a.write_text(json.dumps(doc_tamp, indent=2) + "\n", encoding="utf-8")
        for rc_opt in (None, root_sid):
            tamp_texts = _hook_texts(cfg_a, "PreInvocation", bob_cid, root_conv=rc_opt)
            assert not any("PRIVATE-" in t for t in tamp_texts), (lbl_a, rc_opt, tamp_texts)
        unread_tamp = board_a.list_messages(ctxs_a["alice"], unread_only=True)["messages"]
        assert len(unread_tamp) == 1

        # MIN-R48-01 (Gate 2.1 + read-path forced resolved=False on named spawn_window):
        # Even with explicit agentName="alice", Gate 2.1 blocks BOTH resolved=False and
        # identity_source="spawn_window", and tampered on-disk spawn_window+resolved=true
        # forces ident.resolved is False on both Branch 1 and Branch 3 read paths!
        from pact_harness.adapters import antigravity_bridge as bridge_mod

        for d_resolved, d_src in ((False, "post_tool_use"), (True, "spawn_window")):
            s_g21, a_g21 = bridge_mod._drain_board_messages(
                st_a,
                project_dir=str(repo),
                board_session_id=root_sid,
                role="teammate",
                agent_type="pact-backend-coder",
                agent_name="alice",
                agent_name_source="explicit",
                resolved=d_resolved,
                identity_source=d_src,
                stderr=io.StringIO(),
            )
            assert s_g21 == [] and a_g21 is None, (lbl_a, d_resolved, d_src)

        tamp_named_cid = "bb470019-1111-4111-8111-000000000019"
        doc_tamp_named = json.loads(rpath_a.read_text(encoding="utf-8"))
        doc_tamp_named["sessions"][tamp_named_cid] = {
            "role": "teammate",
            "agentType": "pact-backend-coder",
            "agentName": "alice",
            "agentNameSource": "explicit",
            "identitySource": "spawn_window",
            "rootSessionId": root_sid,
            "rootRoleKey": root_sid,
            "leadSessionId": root_sid,
            "projectDir": str(repo),
            "pinnedAt": 1000.0,
            "updatedAt": 1000.0,
            "resolved": True,
            "bootstrappedSessionInit": False,
        }
        rpath_a.write_text(json.dumps(doc_tamp_named, indent=2) + "\n", encoding="utf-8")
        for rc_opt in (root_sid, None):
            resolved_ident = bridge_mod._resolve_conversation_identity(
                st_a,
                session_id=tamp_named_cid,
                project_dir=str(repo),
                root_session_id=rc_opt,
            )
            assert resolved_ident.identity_source == "spawn_window", (lbl_a, rc_opt)
            assert resolved_ident.resolved is False, (lbl_a, rc_opt)
            tamp_named_texts = _hook_texts(cfg_a, "PreInvocation", tamp_named_cid, root_conv=rc_opt)
            assert not any("PRIVATE-" in t for t in tamp_named_texts), (lbl_a, rc_opt)
        assert len(board_a.list_messages(ctxs_a["alice"], unread_only=True)["messages"]) == 1

    # ── 2. R47-C-B1 Path B: PostToolUse with is_conflict=False unconditionally resets spawn_window (Case T2) ──
    bob_b_cid = "bb470020-2222-4222-8222-000000000020"
    extra_lead_cid = "bb470021-2222-4222-8222-000000000021"
    for lbl_b, child_specs_b, result_b in (
        (
            "hetero-bare-uuids",
            [
                {"TypeName": "pact-backend-coder", "Name": "alice"},
                {"TypeName": "pact-backend-coder", "Name": "bob"},
            ],
            json.dumps([{"conversationId": bob_b_cid}]),
        ),
        (
            "empty-specs",
            [],
            json.dumps({"conversationId": bob_b_cid}),
        ),
        (
            "excess-child",
            [{"TypeName": "pact-backend-coder", "Name": "alice"}],
            json.dumps([{"conversationId": extra_lead_cid}, {"conversationId": bob_b_cid}]),
        ),
        (
            "lead-typename",
            [{"TypeName": "pact-orchestrator"}],
            json.dumps({"conversationId": bob_b_cid}),
        ),
    ):
        st_b, board_b, ctxs_b, cfg_b = _setup(lbl_b, [("alice", "pact-backend-coder")])
        record_spawn_window(
            st_b,
            lead_session_id=root_sid,
            project_dir=str(repo),
            agent_type="pact-backend-coder",
            now=2000.0,
        )
        resolve_conversation_role(st_b, session_id=bob_b_cid, project_dir=str(repo), now=2001.0)
        rec_b = record_spawned_children(
            st_b,
            root_session_id=root_sid,
            child_specs=child_specs_b,
            result_text=result_b,
            project_dir=str(repo),
            now=2002.0,
        )
        assert bob_b_cid in rec_b, (lbl_b, rec_b)
        roles_b = json.loads(roles_state_path(st_b).read_text(encoding="utf-8"))["sessions"]
        assert roles_b[bob_b_cid]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, lbl_b
        assert roles_b[bob_b_cid]["agentName"] is None, lbl_b
        expected_src_b = "explicit_blocked" if lbl_b == "lead-typename" else None
        assert roles_b[bob_b_cid]["agentNameSource"] == expected_src_b, lbl_b
        assert roles_b[bob_b_cid]["identitySource"] == "unresolved", lbl_b
        assert roles_b[bob_b_cid]["resolved"] is False, lbl_b
        assert not any("PRIVATE-" in t for t in _hook_texts(cfg_b, "PreInvocation", bob_b_cid, root_conv=root_sid))
        unread_b = board_b.list_messages(ctxs_b["alice"], unread_only=True)["messages"]
        assert len(unread_b) == 1 and unread_b[0]["message"] == f"PRIVATE-alice-{lbl_b}"

    # Case T1 zero provisional carryover: PostToolUse(swarm, action="add", name="bob") does NOT
    # inherit provisional agentType="pact-backend-coder" from a prior spawn_window!
    st_sw, board_sw, ctxs_sw, cfg_sw = _setup("swarm-add-bob", [("alice", "pact-backend-coder")])
    claim_lead_role(st_sw, session_id=root_sid, project_dir=str(repo))
    swarm_bob_cid = "bb470022-2222-4222-8222-000000000022"
    record_spawn_window(
        st_sw,
        lead_session_id=root_sid,
        project_dir=str(repo),
        agent_type="pact-backend-coder",
        now=2100.0,
    )
    resolve_conversation_role(st_sw, session_id=swarm_bob_cid, project_dir=str(repo), now=2101.0)
    handle_hook_payload(
        _base_frame(
            "PostToolUse",
            conversationId=root_sid,
            rootConversationId=root_sid,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            result=json.dumps({"conversationId": swarm_bob_cid}),
            toolCall={
                "id": "t_swarm_add_bob",
                "name": "swarm",
                "args": {"action": "add", "name": "bob", "prompt": "help"},
            },
        ),
        cfg_sw,
        evaluator=lambda _ev: [],
    )
    roles_sw = json.loads(roles_state_path(st_sw).read_text(encoding="utf-8"))["sessions"]
    assert roles_sw[swarm_bob_cid]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE
    assert roles_sw[swarm_bob_cid]["agentName"] == "bob"
    assert roles_sw[swarm_bob_cid]["agentNameSource"] == "explicit"
    assert roles_sw[swarm_bob_cid]["identitySource"] == "post_tool_use"
    assert roles_sw[swarm_bob_cid]["resolved"] is True
    assert not any("PRIVATE-" in t for t in _hook_texts(cfg_sw, "PreInvocation", swarm_bob_cid, root_conv=root_sid))
    assert len(board_sw.list_messages(ctxs_sw["alice"], unread_only=True)["messages"]) == 1

    # ── 3. Swarm Worker (pact-teammate) Isolation: placeholder, unresolved, unnamed pact-teammate vs named swarm-w1 ──
    st_pt, board_pt, ctxs_pt, cfg_pt = _setup("swarm-w1", [("swarm-w1", "pact-teammate")])
    cid_ph = "cc470030-3333-4333-8333-000000000030"
    cid_unr = "cc470031-3333-4333-8333-000000000031"
    cid_unnamed_pt = "cc470032-3333-4333-8333-000000000032"
    cid_named_pt = "cc470033-3333-4333-8333-000000000033"

    # (a) 23ms race placeholder
    assert not any("PRIVATE-" in t for t in _hook_texts(cfg_pt, "PreInvocation", cid_ph, root_conv=root_sid))
    # (b) unresolved child (empty specs)
    record_spawned_children(
        st_pt,
        root_session_id=root_sid,
        child_specs=[],
        result_text=json.dumps({"conversationId": cid_unr}),
        project_dir=str(repo),
    )
    assert not any("PRIVATE-" in t for t in _hook_texts(cfg_pt, "PreInvocation", cid_unr, root_conv=root_sid))
    # (c) authoritative unnamed pact-teammate (profile_only_allowed=False because actor_profile=="pact-teammate")
    record_spawned_children(
        st_pt,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-teammate"}],
        result_text=json.dumps({"conversationId": cid_unnamed_pt}),
        project_dir=str(repo),
    )
    assert not any(
        "PRIVATE-" in t for t in _hook_texts(cfg_pt, "PreInvocation", cid_unnamed_pt, root_conv=root_sid)
    )
    roles_pt = json.loads(roles_state_path(st_pt).read_text(encoding="utf-8"))["sessions"]
    assert roles_pt[cid_ph]["identitySource"] == "placeholder" and roles_pt[cid_ph]["resolved"] is False
    assert roles_pt[cid_unr]["identitySource"] == "unresolved" and roles_pt[cid_unr]["resolved"] is False
    assert (
        roles_pt[cid_unnamed_pt]["identitySource"] == "post_tool_use"
        and roles_pt[cid_unnamed_pt]["resolved"] is True
        and roles_pt[cid_unnamed_pt]["agentName"] is None
    )
    assert len(board_pt.list_messages(ctxs_pt["swarm-w1"], unread_only=True)["messages"]) == 1

    # (d) Positive control: named swarm-w1 drains & acks cleanly!
    record_spawned_children(
        st_pt,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-teammate", "Name": "swarm-w1"}],
        result_text=json.dumps({"conversationId": cid_named_pt}),
        project_dir=str(repo),
    )
    named_texts = _hook_texts(cfg_pt, "PreInvocation", cid_named_pt, root_conv=root_sid)
    assert any("PRIVATE-swarm-w1-swarm-w1" in t for t in named_texts), named_texts
    assert board_pt.list_messages(ctxs_pt["swarm-w1"], unread_only=True)["messages"] == []


def test_cycle47_r47_c_b2_and_r47_s1_lead_impersonation_and_legacy_board_isolation(
    tmp_path: Path,
) -> None:
    """R47-C-B2 & R47-S1: lead-impersonating Name/agentName/Role (incl. NFKC/underscore/namespace) and untagged legacy records fail closed against real Board."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r47-b2"
    repo.mkdir()
    root_sid = "aa470002-1111-4111-8111-000000000002"

    st = tmp_path / "st-r47-b2"
    board = board_mod.Board(st, namespace="antigravity")
    team = board.create_team(project_dir=str(repo), session_id=root_sid, team="team-r47-b2")
    lead_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
    }
    alice_res = board.add_member(lead_ctx, name="alice", agent_type="pact-backend-coder")
    scribe_res = board.add_member(lead_ctx, name="scribe", agent_type="pact-secretary")
    swarm_res = board.add_member(lead_ctx, name="swarm-w1", agent_type="pact-teammate")
    alice_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "teammate", "name": "alice", "token": alice_res["token"]},
    }
    scribe_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "teammate", "name": "scribe", "token": scribe_res["token"]},
    }
    swarm_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "teammate", "name": "swarm-w1", "token": swarm_res["token"]},
    }
    board.send_message(lead_ctx, to="alice", message="PRIVATE-alice-r47-b2")
    board.send_message(lead_ctx, to="scribe", message="PRIVATE-scribe-r47-b2")
    board.send_message(lead_ctx, to="swarm-w1", message="PRIVATE-swarm-w1-r47-b2")

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=st,
        python=sys.executable,
        warm_worker=False,
    )

    def _preinv(conv_id: str, **extra: Any) -> list[str]:
        err = io.StringIO()
        out = handle_hook_payload(
            _base_frame(
                "PreInvocation",
                conversationId=conv_id,
                lastUserInput="turn 1",
                cwd=str(repo),
                workspacePaths=[str(repo)],
                **extra,
            ),
            cfg,
            evaluator=lambda _ev: [],
            stderr=err,
        )
        assert err.getvalue() == "", err.getvalue()
        return [
            s["systemMessage"]["systemMessage"]
            for s in out.get("injectSteps", [])
            if isinstance(s.get("systemMessage"), dict)
        ]

    lead_variants = (
        "pact-orchestrator",
        "PACT:pact-orchestrator",
        "pact:pact-orchestrator",
        "Pact:PACT-ORCHESTRATOR",
        "pact_orchestrator",
        "PACT:pact_orchestrator",
        "\uff30\uff21\uff23\uff34\uff1a\uff50\uff41\uff43\uff54\uff0d\uff4f\uff52\uff43\uff48\uff45\uff53\uff54\uff52\uff41\uff54\uff4f\uff52",
    )

    # ── Part 1: Lead-impersonating Name / agentName / Role across ALL 8 attack vectors (a)-(h) ──
    for idx, variant in enumerate(lead_variants, start=1):
        assert bridge_mod._is_lead_impersonating_name(variant) is True, variant

        # (a) single-spec Name, (b) pact-secretary + Name (no default_secretary fallthrough),
        # (c) Name + Role (no role fallthrough), (d) Role lead-impersonation
        spec_cases = (
            ("a", [{"TypeName": "pact-backend-coder", "Name": variant}]),
            ("b", [{"TypeName": "pact-secretary", "Name": variant}]),
            ("c", [{"TypeName": "pact-backend-coder", "Name": variant, "Role": "Backend Coder"}]),
            ("d", [{"TypeName": "pact-backend-coder", "Role": variant}]),
        )
        for sub_i, (sub_lbl, sp) in enumerate(spec_cases, start=1):
            cid = f"dd4700{idx:02d}-1111-4111-8111-0000000000{sub_i:02d}"
            assert (
                record_spawned_children(
                    st,
                    root_session_id=root_sid,
                    child_specs=sp,
                    result_text=json.dumps({"conversationId": cid}),
                    project_dir=str(repo),
                )
                == [cid]
            )
            roles = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
            assert roles[cid]["agentName"] is None, (variant, sub_lbl)
            assert roles[cid]["agentNameSource"] == "explicit_blocked", (variant, sub_lbl)
            assert roles[cid]["identitySource"] == "post_tool_use", (variant, sub_lbl)
            assert not any("PRIVATE-" in m for m in _preinv(cid, rootConversationId=root_sid))

        # (e) heterogeneous batch result {"name": variant, "typeName": "pact-backend-coder"} MUST NOT steal alice!
        cid_e = f"dd4700{idx:02d}-2222-4222-8222-000000000005"
        assert (
            record_spawned_children(
                st,
                root_session_id=root_sid,
                child_specs=[
                    {"TypeName": "pact-backend-coder", "Name": "alice"},
                    {"TypeName": "pact-auditor", "Name": "auditor"},
                ],
                result_text=json.dumps(
                    [{"name": variant, "typeName": "pact-backend-coder", "conversationId": cid_e}]
                ),
                project_dir=str(repo),
            )
            == [cid_e]
        )
        roles_e = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
        assert roles_e[cid_e]["identitySource"] == "unresolved", variant
        assert roles_e[cid_e]["resolved"] is False, variant
        assert not any("PRIVATE-" in m for m in _preinv(cid_e, rootConversationId=root_sid))

        # (f) Explicit stdin frames across Branches 1, 2, and 3
        cid_f1 = f"dd4700{idx:02d}-3333-4333-8333-000000000001"
        cid_f2 = f"dd4700{idx:02d}-3333-4333-8333-000000000002"
        cid_f3 = f"dd4700{idx:02d}-3333-4333-8333-000000000003"
        # Branch 1 (deterministic subagent): agentName=variant and agentType=variant
        assert not any(
            "PRIVATE-" in m
            for m in _preinv(
                cid_f1,
                rootConversationId=root_sid,
                agentType="pact-backend-coder",
                agentName=variant,
            )
        )
        assert not any(
            "PRIVATE-" in m
            for m in _preinv(cid_f1, rootConversationId=root_sid, agentType=variant)
        )
        # Branch 2 (_frame_has_explicit_identity): parentConversationId & role="teammate"
        # (including MIN-R48-01 named swarm-w1 on pact-teammate board member -> kills Branch 2 type_is_lead!)
        assert not any(
            "PRIVATE-" in m
            for m in _preinv(
                cid_f2,
                parentConversationId=root_sid,
                agentType="pact-backend-coder",
                agentName=variant,
            )
        )
        assert not any(
            "PRIVATE-" in m
            for m in _preinv(
                cid_f2,
                rootConversationId=cid_f2,
                role="teammate",
                agentType=variant,
                agentName="swarm-w1",
            )
        )
        assert not any(
            "PRIVATE-" in m
            for m in _preinv(
                cid_f2,
                parentConversationId=root_sid,
                agentType=variant,
                agentName="swarm-w1",
            )
        )
        # Branch 1 + Branch 3 (persisted resolved nameless post_tool_use teammate + stdin agentName=variant)
        # Testing WITH rootConversationId=root_sid kills Branch 1 stdin_name_blocked guard (MIN-R48-01)!
        record_spawned_children(
            st,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder"}],
            result_text=json.dumps({"conversationId": cid_f3}),
            project_dir=str(repo),
        )
        assert not any(
            "PRIVATE-" in m for m in _preinv(cid_f3, rootConversationId=root_sid, agentName=variant)
        )
        assert not any("PRIVATE-" in m for m in _preinv(cid_f3, agentName=variant))

        # (g) Direct _drain_board_messages across ALL agent_name_source values (name & type,
        #     plus MIN-R48-01 Gate 2.3 against real pact-teammate member swarm-w1!)
        s_g23, a_g23 = bridge_mod._drain_board_messages(
            st,
            project_dir=str(repo),
            board_session_id=root_sid,
            role="teammate",
            agent_type=variant,
            agent_name="swarm-w1",
            agent_name_source="explicit",
            resolved=True,
            identity_source="post_tool_use",
            stderr=io.StringIO(),
        )
        assert s_g23 == [] and a_g23 is None, variant
        for src_val in (None, "explicit", "explicit_blocked", "role", "default_secretary"):
            s_nm, a_nm = bridge_mod._drain_board_messages(
                st,
                project_dir=str(repo),
                board_session_id=root_sid,
                role="teammate",
                agent_type="pact-backend-coder",
                agent_name=variant,
                agent_name_source=src_val,
                resolved=True,
                identity_source="direct",
                stderr=io.StringIO(),
            )
            assert s_nm == [] and a_nm is None, (variant, src_val)
            s_tp, a_tp = bridge_mod._drain_board_messages(
                st,
                project_dir=str(repo),
                board_session_id=root_sid,
                role="teammate",
                agent_type=variant,
                agent_name="alice",
                agent_name_source=src_val,
                resolved=True,
                identity_source="direct",
                stderr=io.StringIO(),
            )
            assert s_tp == [] and a_tp is None, (variant, src_val)

        # (h) Tampered on-disk antigravity-roles.json with lead-impersonating agentName
        cid_h = f"dd4700{idx:02d}-4444-4444-8444-000000000008"
        rpath = roles_state_path(st)
        doc_h = json.loads(rpath.read_text(encoding="utf-8"))
        doc_h["sessions"][cid_h] = {
            "role": "teammate",
            "agentType": "pact-backend-coder",
            "agentName": variant,
            "agentNameSource": "role",
            "identitySource": "post_tool_use",
            "rootSessionId": root_sid,
            "rootRoleKey": root_sid,
            "leadSessionId": root_sid,
            "projectDir": str(repo),
            "pinnedAt": 1000.0,
            "updatedAt": 1000.0,
            "resolved": True,
            "bootstrappedSessionInit": False,
        }
        rpath.write_text(json.dumps(doc_h, indent=2) + "\n", encoding="utf-8")
        assert not any("PRIVATE-" in m for m in _preinv(cid_h, rootConversationId=root_sid))
        assert not any("PRIVATE-" in m for m in _preinv(cid_h))

    # ── Part 2: Untagged Legacy Records & Tampered on-disk identitySource ──
    rpath = roles_state_path(st)
    doc_leg = json.loads(rpath.read_text(encoding="utf-8"))
    legacy_bad_cids: list[str] = []
    for r_idx, resv_name in enumerate(
        ("unknown", "lead", "team-lead", "main", "user", "peer", "external", "solo"),
        start=1,
    ):
        cid_r = f"ee4700{r_idx:02d}-5555-4555-8555-000000000001"
        legacy_bad_cids.append(cid_r)
        doc_leg["sessions"][cid_r] = {
            "role": "teammate",
            "agentType": "pact-backend-coder",
            "agentName": resv_name,
            "rootSessionId": root_sid,
            "rootRoleKey": root_sid,
            "leadSessionId": root_sid,
            "projectDir": str(repo),
            "pinnedAt": 1000.0,
            "updatedAt": 1000.0,
            "resolved": True,
            "bootstrappedSessionInit": False,
        }
    # Nameless legacy records (resolved=True AND omitted "resolved"), plus tampered identitySource
    # ("direct", "stdin_explicit") and tampered reserved+default_secretary
    extra_bad_entries = [
        (
            "ee470091-5555-4555-8555-000000000091",
            {"agentName": None, "resolved": True},
        ),
        (
            "ee470092-5555-4555-8555-000000000092",
            {"agentName": None},
        ),
        (
            "ee470093-5555-4555-8555-000000000093",
            {"agentName": None, "identitySource": "direct", "resolved": True},
        ),
        (
            "ee470094-5555-4555-8555-000000000094",
            {"agentName": None, "identitySource": "stdin_explicit", "resolved": True},
        ),
        (
            "ee470095-5555-4555-8555-000000000095",
            {
                "agentName": "unknown",
                "agentNameSource": "default_secretary",
                "identitySource": "post_tool_use",
                "resolved": True,
            },
        ),
    ]
    for cid_x, extra_fields in extra_bad_entries:
        legacy_bad_cids.append(cid_x)
        doc_leg["sessions"][cid_x] = {
            "role": "teammate",
            "agentType": "pact-backend-coder",
            "rootSessionId": root_sid,
            "rootRoleKey": root_sid,
            "leadSessionId": root_sid,
            "projectDir": str(repo),
            "pinnedAt": 1000.0,
            "updatedAt": 1000.0,
            "bootstrappedSessionInit": False,
            **extra_fields,
        }
    # Positive control: legacy concrete record (missing identitySource/agentNameSource) for "alice"
    cid_leg_alice = "ee470099-5555-4555-8555-000000000099"
    doc_leg["sessions"][cid_leg_alice] = {
        "role": "teammate",
        "agentType": "pact-backend-coder",
        "agentName": "alice",
        "rootSessionId": root_sid,
        "rootRoleKey": root_sid,
        "leadSessionId": root_sid,
        "projectDir": str(repo),
        "pinnedAt": 1000.0,
        "updatedAt": 1000.0,
        "resolved": True,
        "bootstrappedSessionInit": False,
    }
    rpath.write_text(json.dumps(doc_leg, indent=2) + "\n", encoding="utf-8")

    for bad_cid in legacy_bad_cids:
        assert not any("PRIVATE-" in m for m in _preinv(bad_cid, rootConversationId=root_sid)), bad_cid
        assert not any("PRIVATE-" in m for m in _preinv(bad_cid)), bad_cid

    # alice, scribe, and swarm-w1 MUST STILL have unread == 1 after EVERY attack vector above!
    assert len(board.list_messages(alice_ctx, unread_only=True)["messages"]) == 1
    assert len(board.list_messages(scribe_ctx, unread_only=True)["messages"]) == 1
    assert len(board.list_messages(swarm_ctx, unread_only=True)["messages"]) == 1

    # NIT-R48-01: heterogeneous batch with an explicit_blocked spec + a genuinely nameless spec
    # MUST NOT treat the explicit_blocked spec as nameless in type-only fallback (`and s_src is None`).
    cid_nit = "ee47009b-5555-4555-8555-00000000009b"
    assert (
        record_spawned_children(
            st,
            root_session_id=root_sid,
            child_specs=[
                {"TypeName": "pact-backend-coder", "Name": "pact-orchestrator"},
                {"TypeName": "pact-backend-coder"},
            ],
            result_text=json.dumps(
                [
                    {
                        "name": "auth-service",
                        "typeName": "pact-backend-coder",
                        "conversationId": cid_nit,
                    }
                ]
            ),
            project_dir=str(repo),
        )
        == [cid_nit]
    )
    roles_nit = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
    assert roles_nit[cid_nit]["agentType"] == "pact-backend-coder"
    assert roles_nit[cid_nit]["agentName"] is None
    assert roles_nit[cid_nit]["agentNameSource"] is None
    assert roles_nit[cid_nit]["identitySource"] == "post_tool_use"
    assert roles_nit[cid_nit]["resolved"] is True

    # Positive control 1: legacy concrete agentName="alice" drains & acks ONLY alice!
    leg_msgs = _preinv(cid_leg_alice, rootConversationId=root_sid)
    assert any("PRIVATE-alice-r47-b2" in m for m in leg_msgs), leg_msgs
    assert not any("PRIVATE-scribe-" in m for m in leg_msgs), leg_msgs
    assert board.list_messages(alice_ctx, unread_only=True)["messages"] == []
    assert len(board.list_messages(scribe_ctx, unread_only=True)["messages"]) == 1

    # Row 9b formal SSOT ruling (R52): bare lead-impersonating Role ("Lead", "Team-Lead",
    # "Orchestrator", "pact-orchestrator") fails closed unconditionally (explicit_blocked),
    # while legitimate multi-word display Role ("Backend Lead") and non-lead reserved Role
    # ("UNKNOWN") drain unique alice cleanly!
    board.send_message(lead_ctx, to="alice", message="PRIVATE-alice-role-lead-row9b")
    for r_i, lead_role in enumerate(("Lead", "Team-Lead", "Orchestrator", "pact-orchestrator"), start=1):
        cid_bad_role = f"ee47009{r_i}-5555-4555-8555-00000000009a"
        record_spawned_children(
            st,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Role": lead_role}],
            result_text=json.dumps({"conversationId": cid_bad_role}),
            project_dir=str(repo),
        )
        roles_bad = json.loads(roles_state_path(st).read_text(encoding="utf-8"))["sessions"]
        assert roles_bad[cid_bad_role]["agentName"] is None, lead_role
        assert roles_bad[cid_bad_role]["agentNameSource"] == "explicit_blocked", lead_role
        assert not any("PRIVATE-" in m for m in _preinv(cid_bad_role, rootConversationId=root_sid)), lead_role
    assert len(board.list_messages(alice_ctx, unread_only=True)["messages"]) == 1

    # Positive controls: "Backend Lead" and non-lead reserved "UNKNOWN" drain unique alice cleanly
    for p_i, ok_role in enumerate(("Backend Lead", "UNKNOWN"), start=1):
        if p_i > 1:
            board.send_message(lead_ctx, to="alice", message=f"PRIVATE-alice-role-ok-{p_i}")
        cid_ok_role = f"ee4700a{p_i}-5555-4555-8555-00000000009a"
        record_spawned_children(
            st,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Role": ok_role}],
            result_text=json.dumps({"conversationId": cid_ok_role}),
            project_dir=str(repo),
        )
        ok_msgs = _preinv(cid_ok_role, rootConversationId=root_sid)
        expected_marker = "PRIVATE-alice-role-lead-row9b" if p_i == 1 else f"PRIVATE-alice-role-ok-{p_i}"
        assert any(expected_marker in m for m in ok_msgs), (ok_role, ok_msgs)
        assert board.list_messages(alice_ctx, unread_only=True)["messages"] == [], ok_role


def test_cycle47_r47_c_s1_preinvocation_pending_queue_deferral_on_terminate(
    tmp_path: Path,
) -> None:
    """R47-C-S1: PreInvocation terminationBehavior='terminate' preserves both pending-queue JSONL and unread board messages for the next active turn."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r47-s1"
    repo.mkdir()
    st = tmp_path / "st-r47-s1"
    root_sid = "aa470003-1111-4111-8111-000000000003"
    child_sid = "bb470003-1111-4111-8111-000000000003"

    board = board_mod.Board(st, namespace="antigravity")
    team = board.create_team(project_dir=str(repo), session_id=root_sid, team="team-r47-s1")
    lead_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
    }
    coder_res = board.add_member(lead_ctx, name="coder-1", agent_type="pact-backend-coder")
    coder_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "teammate", "name": "coder-1", "token": coder_res["token"]},
    }
    record_spawned_children(
        st,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-1"}],
        result_text=json.dumps({"conversationId": child_sid}),
        project_dir=str(repo),
    )

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"pin_staleness_gate": "enforce"},
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=st,
        python=sys.executable,
        warm_worker=False,
    )

    # (1) Enforced terminate on invocationNum=0 preserves pending-queue JSONL AND board unread,
    #     then subsequent allowed invocationNum=0 delivers in exact order [*pending, *board, *directives]!
    enqueue_pending_steps(st, child_sid, [{"systemMessage": {"systemMessage": "PENDING-STEP-1"}}])
    board.send_message(lead_ctx, to="coder-1", message="BOARD-MSG-1")
    q_path = pending_queue_path(st, child_sid)
    assert q_path.is_file()

    term_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=0,
            lastUserInput="blocked turn",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
        evaluator=lambda _ev: [Directive.block("blocked before model runs", gate="pin_staleness_gate")],
    )
    assert term_out.get("terminationBehavior") == "terminate"
    term_msgs = [
        s.get("systemMessage", {}).get("systemMessage", "")
        for s in term_out.get("injectSteps", [])
    ]
    assert not any("PENDING-STEP-1" in m for m in term_msgs), term_msgs
    assert not any("BOARD-MSG-1" in m for m in term_msgs), term_msgs
    assert q_path.is_file(), "pending queue MUST NOT be unlinked when PreInvocation terminates"
    assert len(board.list_messages(coder_ctx, unread_only=True)["messages"]) == 1

    ok_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=0,
            lastUserInput="allowed turn",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
        evaluator=lambda _ev: [Directive.inject("DIRECTIVE-CTX-1", target="user", source="pact")],
    )
    assert "terminationBehavior" not in ok_out
    ok_msgs = [s["systemMessage"]["systemMessage"] for s in ok_out.get("injectSteps", [])]
    assert len(ok_msgs) == 3, ok_msgs
    assert "PENDING-STEP-1" in ok_msgs[0]
    assert "BOARD-MSG-1" in ok_msgs[1]
    assert "DIRECTIVE-CTX-1" in ok_msgs[2]
    assert not q_path.exists()
    assert board.list_messages(coder_ctx, unread_only=True)["messages"] == []

    # (2) Enforced terminate followed by invocationNum=1 (not events path) ALSO drains both in exact order!
    enqueue_pending_steps(st, child_sid, [{"systemMessage": {"systemMessage": "PENDING-STEP-2"}}])
    board.send_message(lead_ctx, to="coder-1", message="BOARD-MSG-2")
    assert q_path.is_file()
    term_out_2 = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=0,
            lastUserInput="blocked turn 2",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
        evaluator=lambda _ev: [Directive.block("blocked 2", gate="pin_staleness_gate")],
    )
    assert term_out_2.get("terminationBehavior") == "terminate"
    assert q_path.is_file()
    assert len(board.list_messages(coder_ctx, unread_only=True)["messages"]) == 1

    inv1_out = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=child_sid,
            rootConversationId=root_sid,
            invocationNum=1,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg,
        evaluator=lambda _ev: [],
    )
    inv1_msgs = [s["systemMessage"]["systemMessage"] for s in inv1_out.get("injectSteps", [])]
    assert len(inv1_msgs) == 2, inv1_msgs
    assert "PENDING-STEP-2" in inv1_msgs[0]
    assert "BOARD-MSG-2" in inv1_msgs[1]
    assert not q_path.exists()
    assert board.list_messages(coder_ctx, unread_only=True)["messages"] == []

    # (3) Enforced block on /pact-bootstrap preserves pre-existing pending steps AND re-queues late_steps!
    boot_sid = "aa470004-4444-4444-8444-000000000004"
    st_boot = tmp_path / "st-r47-s1-boot"
    cfg_boot = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        gates={"pin_staleness_gate": "enforce"},
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=st_boot,
        python=sys.executable,
        warm_worker=False,
    )
    enqueue_pending_steps(st_boot, boot_sid, [{"systemMessage": {"systemMessage": "PRE-BOOT-PENDING"}}])
    boot_q = pending_queue_path(st_boot, boot_sid)
    assert boot_q.is_file()

    def _boot_eval(ev: Any) -> list[Directive]:
        if ev.kind == "session.start":
            return [Directive.inject("LATE-SESSION-START-STEP", target="user", source="session_init")]
        return [Directive.block("blocked during bootstrap", gate="pin_staleness_gate")]

    boot_term = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=boot_sid,
            rootConversationId=boot_sid,
            invocationNum=0,
            lastUserInput="/pact-bootstrap",
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg_boot,
        evaluator=_boot_eval,
    )
    assert boot_term.get("terminationBehavior") == "terminate"
    boot_term_msgs = [
        s.get("systemMessage", {}).get("systemMessage", "")
        for s in boot_term.get("injectSteps", [])
    ]
    assert not any("PRE-BOOT-PENDING" in m for m in boot_term_msgs)
    assert not any("LATE-SESSION-START-STEP" in m for m in boot_term_msgs)
    assert boot_q.is_file()

    boot_next = handle_hook_payload(
        _base_frame(
            "PreInvocation",
            conversationId=boot_sid,
            rootConversationId=boot_sid,
            invocationNum=1,
            cwd=str(repo),
            workspacePaths=[str(repo)],
        ),
        cfg_boot,
        evaluator=lambda _ev: [],
    )
    boot_next_msgs = [s["systemMessage"]["systemMessage"] for s in boot_next.get("injectSteps", [])]
    assert len(boot_next_msgs) == 2, boot_next_msgs
    assert "PRE-BOOT-PENDING" in boot_next_msgs[0]
    assert "LATE-SESSION-START-STEP" in boot_next_msgs[1]
    assert not boot_q.exists()


def test_cycle47_r47_c_s2_git_discovery_per_request_zero_ambient_bleed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R47-C-S2: GIT_DISCOVERY_ACROSS_FILESYSTEM is forwarded strictly per-request via WARM_PER_REQUEST_ENV_KEYS and NEVER baked into detached warm-worker ambient env."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.runtime import warm as warm_mod

    assert "GIT_DISCOVERY_ACROSS_FILESYSTEM" in warm_mod.WARM_PER_REQUEST_ENV_KEYS
    assert "GIT_DISCOVERY_ACROSS_FILESYSTEM" not in bridge_mod._WARM_WORKER_ALLOWED_ENV_KEYS
    assert "GIT_CEILING_DIRECTORIES" not in bridge_mod._WARM_WORKER_ALLOWED_ENV_KEYS

    st = tmp_path / "st-r47-s2"
    monkeypatch.setenv("GIT_DISCOVERY_ACROSS_FILESYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))

    # R48-B1: host the socket path under a short /tmp dir so AF_UNIX sun_path never
    # exceeds _AF_UNIX_MAX_PATH_BYTES even under deep TMPDIR values, and scope Popen
    # monkeypatching strictly to part (1) so cold fallbacks cannot inherit _FakeProc.
    with tempfile.TemporaryDirectory(prefix="pact-r47s2-", dir="/tmp") as short_raw:
        sock = Path(short_raw) / "r47-s2.sock"

        # (1) _spawn_warm_worker_detached MUST NOT bake GIT_DISCOVERY_ACROSS_FILESYSTEM into worker ambient env
        captured_popen_env: dict[str, str] = {}

        class _FakeProc:
            pid = 999999

        def _spy_popen(*args: Any, **kwargs: Any) -> _FakeProc:
            captured_popen_env.update(kwargs.get("env") or {})
            return _FakeProc()

        with monkeypatch.context() as mp_spawn:
            mp_spawn.setattr(subprocess, "Popen", _spy_popen)
            bridge_mod._spawn_warm_worker_detached(
                python_exe=sys.executable,
                plugin_root=plugin_root(),
                state_root=st,
                socket_path=sock,
            )
        assert "GIT_DISCOVERY_ACROSS_FILESYSTEM" not in captured_popen_env
        assert "GIT_CEILING_DIRECTORIES" not in captured_popen_env

        # (2) _evaluate_event MUST forward GIT_DISCOVERY_ACROSS_FILESYSTEM per-request via env_overrides
        captured_overrides: dict[str, str] = {}

        def _spy_warm_eval(
            self: Any,
            event_dict: dict[str, Any],
            *,
            adapter: str,
            state_root: str | None = None,
            timeout_s: float = 5.0,
            env_overrides: Mapping[str, str] | None = None,
        ) -> dict[str, Any]:
            captured_overrides.update(env_overrides or {})
            env_obj = EnvelopeV1(
                meta=EnvelopeMeta(
                    hook="session_init",
                    event="session.start",
                    adapter="antigravity",
                    tier=Tier.T2,
                ),
                directives=(),
            )
            return {"status": "ok", "envelope": env_obj.to_dict()}

        monkeypatch.setattr(bridge_mod, "_validate_warm_socket", lambda *a, **kw: True)
        monkeypatch.setattr(bridge_mod, "_socket_matches_plugin_root", lambda *a, **kw: True)
        monkeypatch.setattr(bridge_mod.WarmTransport, "evaluate", _spy_warm_eval)

        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="lead",
            plugin_root=plugin_root(),
            state_root=st,
            python=sys.executable,
            warm_socket=sock,
            warm_worker=False,
        )
        adapter = AntigravityAdapter()
        ev = adapter.normalize(
            _base_frame(
                "SessionStart",
                conversationId="aa470005-5555-4555-8555-000000000005",
                rootConversationId="aa470005-5555-4555-8555-000000000005",
                cwd=str(tmp_path),
                workspacePaths=[str(tmp_path)],
            ),
            default_role="lead",
        )
        directives = bridge_mod._evaluate_event(
            ev,
            cfg,
            state_root=st,
            adapter=adapter,
        )
        assert directives == ()
        assert captured_overrides.get("GIT_DISCOVERY_ACROSS_FILESYSTEM") == "1"
        assert captured_overrides.get("GIT_CEILING_DIRECTORIES") == str(tmp_path)


# ─── Cycle 48 Regressions (R48-C-S1 normalize() CLAUDE.md Edit Simulation) ───


def test_cycle48_r48_c_s1_normalize_claude_md_edit_simulation_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R48-C-S1: AntigravityAdapter.normalize() matches normalize_events() for CLAUDE.md Edit simulation, symlink fail-closed, and simulate_claude_md=False."""
    from pact_harness.adapters import antigravity as ag_mod
    from pact_harness.adapters.antigravity import ClaudeMdSimulationError

    repo = tmp_path / "repo-r48-s1"
    claude_dir = repo / ".claude"
    claude_dir.mkdir(parents=True)
    claude_md = claude_dir / "CLAUDE.md"
    original = "# Notes\nline-alpha\nline-beta\nline-gamma\n"
    claude_md.write_text(original, encoding="utf-8")

    adapter = AntigravityAdapter()

    # 1. Exact parity between normalize() and normalize_events()[0] for multi-hunk edit_file,
    #    ranged replace_file_content, and ranged 1-chunk & 2-chunk multi_replace_file_content!
    parity_cases: list[tuple[str, dict[str, Any], str]] = [
        (
            "edit_file_multi_hunk",
            {
                "id": "t_r48_ef",
                "name": "edit_file",
                "args": {
                    "Path": str(claude_md),
                    "Edits": [
                        {"Target": "line-alpha", "Replacement": "LINE-ALPHA"},
                        {"Target": "line-beta", "Replacement": "LINE-BETA"},
                    ],
                },
            },
            "# Notes\nLINE-ALPHA\nLINE-BETA\nline-gamma\n",
        ),
        (
            "replace_file_content_ranged",
            {
                "id": "t_r48_rfc",
                "name": "replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "TargetContent": "line-alpha",
                    "ReplacementContent": "LINE-ALPHA-RANGED",
                    "StartLine": 2,
                    "EndLine": 2,
                },
            },
            "# Notes\nLINE-ALPHA-RANGED\nline-beta\nline-gamma\n",
        ),
        (
            "multi_replace_1chunk_ranged",
            {
                "id": "t_r48_mr1",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {
                            "TargetContent": "line-beta",
                            "ReplacementContent": "LINE-BETA-RANGED",
                            "StartLine": 3,
                            "EndLine": 3,
                        }
                    ],
                },
            },
            "# Notes\nline-alpha\nLINE-BETA-RANGED\nline-gamma\n",
        ),
        (
            "multi_replace_2chunk_ranged",
            {
                "id": "t_r48_mr2",
                "name": "multi_replace_file_content",
                "args": {
                    "TargetFile": str(claude_md),
                    "ReplacementChunks": [
                        {
                            "TargetContent": "line-alpha",
                            "ReplacementContent": "A2",
                            "StartLine": 2,
                            "EndLine": 2,
                        },
                        {
                            "TargetContent": "line-gamma",
                            "ReplacementContent": "G4",
                            "StartLine": 4,
                            "EndLine": 4,
                        },
                    ],
                },
            },
            "# Notes\nA2\nline-beta\nG4\n",
        ),
    ]

    for lbl, tc, expected_after in parity_cases:
        frame = _base_frame(
            "PreToolUse",
            conversationId="aa480001-1111-4111-8111-000000000001",
            rootConversationId="aa480001-1111-4111-8111-000000000001",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            toolCall=tc,
        )
        ev_norm = adapter.normalize(frame, default_role="lead")
        ev_list = adapter.normalize_events(frame, default_role="lead")
        assert len(ev_list) == 1, lbl
        ev_multi = ev_list[0]
        assert ev_norm.tool is not None and ev_multi.tool is not None, lbl
        assert ev_norm.tool.canonical == "Edit" == ev_multi.tool.canonical, lbl
        assert ev_norm.tool.input == ev_multi.tool.input, lbl
        assert ev_norm.tool.input["file_path"] == str(claude_md), lbl
        assert ev_norm.tool.input["old_string"] == original, lbl
        assert ev_norm.tool.input["new_string"] == expected_after, lbl
        assert ev_norm.tool.input["replace_all"] is False, lbl

    # 2. Symlinked CLAUDE.md raises ClaudeMdSimulationError in BOTH normalize() and normalize_events()!
    sym_repo = tmp_path / "repo-r48-sym"
    sym_claude_dir = sym_repo / ".claude"
    sym_claude_dir.mkdir(parents=True)
    outside = tmp_path / "outside-target.txt"
    outside.write_text(original, encoding="utf-8")
    sym_claude_md = sym_claude_dir / "CLAUDE.md"
    sym_claude_md.symlink_to(outside)

    sym_frame = _base_frame(
        "PreToolUse",
        conversationId="aa480002-2222-4222-8222-000000000002",
        rootConversationId="aa480002-2222-4222-8222-000000000002",
        cwd=str(sym_repo),
        workspacePaths=[str(sym_repo)],
        toolCall={
            "id": "t_r48_sym",
            "name": "edit_file",
            "args": {
                "Path": str(sym_claude_md),
                "Edits": [
                    {"Target": "line-alpha", "Replacement": "X"},
                    {"Target": "line-beta", "Replacement": "Y"},
                ],
            },
        },
    )
    with pytest.raises(ClaudeMdSimulationError):
        adapter.normalize(sym_frame, default_role="lead")
    with pytest.raises(ClaudeMdSimulationError):
        adapter.normalize_events(sym_frame, default_role="lead")

    # 3. simulate_claude_md=False bypasses disk simulation completely in BOTH normalize() and normalize_events()!
    with monkeypatch.context() as mp_nosim:
        def _forbid_sim(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("_simulate_cumulative_edit must NOT run when simulate_claude_md=False")

        mp_nosim.setattr(ag_mod, "_simulate_cumulative_edit", _forbid_sim)
        ev_nosim_1 = adapter.normalize(sym_frame, default_role="lead", simulate_claude_md=False)
        ev_nosim_list = adapter.normalize_events(
            sym_frame, default_role="lead", simulate_claude_md=False
        )
        assert ev_nosim_1.tool is not None and len(ev_nosim_list) == 1
        assert ev_nosim_1.tool.input == ev_nosim_list[0].tool.input  # type: ignore[union-attr]

    # 4. Missing target file (cumulative is None): normalize() falls back cleanly without raising,
    #    multi-hunk normalize_events() preserves per-hunk expansion, and single-hunk ranged
    #    normalize_events() performs at most ONE _simulate_cumulative_edit call (no double read)!
    missing_claude_md = repo / ".claude" / "missing-sub" / "CLAUDE.md"
    missing_multi_frame = _base_frame(
        "PreToolUse",
        conversationId="aa480003-3333-4333-8333-000000000003",
        rootConversationId="aa480003-3333-4333-8333-000000000003",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_r48_miss_m",
            "name": "edit_file",
            "args": {
                "Path": str(missing_claude_md),
                "Edits": [
                    {"Target": "a", "Replacement": "A"},
                    {"Target": "b", "Replacement": "B"},
                ],
            },
        },
    )
    ev_miss_norm = adapter.normalize(missing_multi_frame, default_role="lead")
    assert ev_miss_norm.tool is not None and ev_miss_norm.tool.input["old_string"] == "a"
    ev_miss_list = adapter.normalize_events(missing_multi_frame, default_role="lead")
    assert len(ev_miss_list) == 2

    missing_ranged_frame = _base_frame(
        "PreToolUse",
        conversationId="aa480004-4444-4444-8444-000000000004",
        rootConversationId="aa480004-4444-4444-8444-000000000004",
        cwd=str(repo),
        workspacePaths=[str(repo)],
        toolCall={
            "id": "t_r48_miss_r",
            "name": "replace_file_content",
            "args": {
                "TargetFile": str(missing_claude_md),
                "TargetContent": "a",
                "ReplacementContent": "A",
                "StartLine": 1,
                "EndLine": 1,
            },
        },
    )
    sim_call_count = 0
    orig_sim = ag_mod._simulate_cumulative_edit

    def _counting_sim(*args: Any, **kwargs: Any) -> Any:
        nonlocal sim_call_count
        sim_call_count += 1
        return orig_sim(*args, **kwargs)

    with monkeypatch.context() as mp_cnt:
        mp_cnt.setattr(ag_mod, "_simulate_cumulative_edit", _counting_sim)
        ev_ranged_miss = adapter.normalize_events(missing_ranged_frame, default_role="lead")
        assert len(ev_ranged_miss) == 1
        assert sim_call_count == 1


# ─── Cycle 49 Regressions (R49-C-S1 Branch 1 Parity & R49-C-S2 Multi/Single-Spec) ───


def test_cycle49_r49_c_s1_branch1_parity_and_r49_c_s2_multi_spec_and_single_spec_disambiguation(
    tmp_path: Path,
) -> None:
    """R49-C-S1 (Branch 1 stdin agentName parity with Branch 3) & R49-C-S2 (Scenario A identical multi-spec fail-closed + Scenario B single-spec multi-slot disambiguation)."""
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r49"
    repo.mkdir()
    root_sid = "aa490001-1111-4111-8111-000000000001"

    def _setup(label: str) -> tuple[Path, Any, dict[str, Any], dict[str, Any], BridgeConfig]:
        st = tmp_path / f"st-r49-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        alice_res = board.add_member(lead_ctx, name="alice", agent_type="pact-backend-coder")
        alice_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "teammate", "name": "alice", "token": alice_res["token"]},
        }
        board.send_message(lead_ctx, to="alice", message=f"PRIVATE-alice-{label}")
        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            plugin_root=plugin_root(),
            state_root=st,
            python=sys.executable,
            warm_worker=False,
        )
        return st, board, lead_ctx, alice_ctx, cfg

    def _preinv(cfg: BridgeConfig, conv_id: str, **extra: Any) -> list[str]:
        err = io.StringIO()
        out = handle_hook_payload(
            _base_frame(
                "PreInvocation",
                conversationId=conv_id,
                rootConversationId=root_sid,
                lastUserInput="turn 1",
                cwd=str(repo),
                workspacePaths=[str(repo)],
                **extra,
            ),
            cfg,
            evaluator=lambda _ev: [],
            stderr=err,
        )
        assert err.getvalue() == "", err.getvalue()
        return [
            s["systemMessage"]["systemMessage"]
            for s in out.get("injectSteps", [])
            if isinstance(s.get("systemMessage"), dict)
        ]

    # ── Part A: R49-C-S1 — Branch 1 (rootConversationId) parity with Branch 3 on stdin agentName ──
    # NIT-R50-01: register a second pact-backend-coder member ("bob") with its own unread message
    # so Gate 2.5B unique-profile fallback returns [] and positive control (4) proves Branch 1
    # stdin agentName adoption decisively (kills ablation B05).
    st_s1, board_s1, lead_s1, alice_ctx_s1, cfg_s1 = _setup("s1-branch1")
    bob_res_s1 = board_s1.add_member(lead_s1, name="bob", agent_type="pact-backend-coder")
    bob_ctx_s1 = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": lead_s1["team"],
        "actor": {"role": "teammate", "name": "bob", "token": bob_res_s1["token"]},
    }
    board_s1.send_message(lead_s1, to="bob", message="PRIVATE-bob-s1-branch1")
    cid_blocked = "bb490010-1111-4111-8111-000000000010"
    cid_named_bob = "bb490011-1111-4111-8111-000000000011"
    cid_placeholder = "bb490012-1111-4111-8111-000000000012"
    cid_unresolved = "bb490013-1111-4111-8111-000000000013"
    cid_spawn_win = "bb490014-1111-4111-8111-000000000014"
    cid_nameless_ok = "bb490015-1111-4111-8111-000000000015"

    # (1) Persisted explicit_blocked + stdin agentName="alice" -> stays blocked, ZERO drain
    record_spawned_children(
        st_s1,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "pact-orchestrator"}],
        result_text=json.dumps({"conversationId": cid_blocked}),
        project_dir=str(repo),
    )
    # (2) Persisted named bob + stdin agentName="alice" -> preserves bob, ZERO drain of alice
    record_spawned_children(
        st_s1,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "bob"}],
        result_text=json.dumps({"conversationId": cid_named_bob}),
        project_dir=str(repo),
    )
    # (3a) Placeholder (unpersisted deterministic subagent) + stdin agentName="alice"
    # (3b) Persisted unresolved + stdin agentName="alice"
    record_spawned_children(
        st_s1,
        root_session_id=root_sid,
        child_specs=[],
        result_text=json.dumps({"conversationId": cid_unresolved}),
        project_dir=str(repo),
    )
    # (3c) Persisted spawn_window + stdin agentName="alice"
    record_spawn_window(
        st_s1,
        lead_session_id=root_sid,
        project_dir=str(repo),
        agent_type="pact-backend-coder",
        now=9000.0,
    )
    resolve_conversation_role(st_s1, session_id=cid_spawn_win, project_dir=str(repo), now=9001.0)

    for bad_cid in (cid_blocked, cid_placeholder, cid_unresolved, cid_spawn_win):
        msgs = _preinv(cfg_s1, bad_cid, agentType="pact-backend-coder", agentName="alice")
        assert not any("PRIVATE-" in m for m in msgs), (bad_cid, msgs)
    # Persisted named bob preserves bob (drains bob's own message) and NEVER steals alice!
    bob_msgs = _preinv(cfg_s1, cid_named_bob, agentType="pact-backend-coder", agentName="alice")
    assert not any("PRIVATE-alice-" in m for m in bob_msgs), bob_msgs
    assert any("PRIVATE-bob-s1-branch1" in m for m in bob_msgs), bob_msgs
    assert len(board_s1.list_messages(alice_ctx_s1, unread_only=True)["messages"]) == 1
    assert board_s1.list_messages(bob_ctx_s1, unread_only=True)["messages"] == []

    # (4) Positive control: with BOTH alice and bob registered as pact-backend-coder (and each
    # having an unread message), resolved nameless post_tool_use + stdin agentName="alice" adopts
    # alice via Branch 1 and drains ONLY alice (leaving bob unread).
    board_s1.send_message(lead_s1, to="bob", message="PRIVATE-bob-s1-control")
    record_spawned_children(
        st_s1,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder"}],
        result_text=json.dumps({"conversationId": cid_nameless_ok}),
        project_dir=str(repo),
    )
    ok_msgs = _preinv(cfg_s1, cid_nameless_ok, agentName="alice")
    assert any("PRIVATE-alice-s1-branch1" in m for m in ok_msgs), ok_msgs
    assert not any("PRIVATE-bob-" in m for m in ok_msgs), ok_msgs
    assert board_s1.list_messages(alice_ctx_s1, unread_only=True)["messages"] == []
    assert len(board_s1.list_messages(bob_ctx_s1, unread_only=True)["messages"]) == 1

    # ── Part B: R49-C-S2 Scenario A — Multi-spec identical nameless & duplicate-name batches ──
    for lbl_a, specs_a, payload_a in (
        (
            "s2a-nameless-dup",
            [{"TypeName": "pact-backend-coder"}, {"TypeName": "pact-backend-coder"}],
            json.dumps(
                [
                    {"conversationId": "cc490020-2222-4222-8222-000000000020"},
                    {"conversationId": "cc490021-2222-4222-8222-000000000021"},
                ]
            ),
        ),
        (
            "s2a-duplicate-name",
            [
                {"TypeName": "pact-backend-coder", "Name": "alice"},
                {"TypeName": "pact-backend-coder", "Name": "alice"},
            ],
            json.dumps(
                [
                    {"name": "alice", "conversationId": "cc490022-2222-4222-8222-000000000022"},
                    {"name": "alice", "conversationId": "cc490023-2222-4222-8222-000000000023"},
                ]
            ),
        ),
    ):
        st_a, board_a, _lead_a, alice_ctx_a, cfg_a = _setup(lbl_a)
        rec_a = record_spawned_children(
            st_a,
            root_session_id=root_sid,
            child_specs=specs_a,
            result_text=payload_a,
            project_dir=str(repo),
        )
        assert len(rec_a) == 2, (lbl_a, rec_a)
        roles_a = json.loads(roles_state_path(st_a).read_text(encoding="utf-8"))["sessions"]
        for cid_a in rec_a:
            assert roles_a[cid_a]["role"] == "teammate", (lbl_a, cid_a)
            assert roles_a[cid_a]["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, (lbl_a, cid_a)
            assert roles_a[cid_a]["agentName"] is None, (lbl_a, cid_a)
            assert roles_a[cid_a]["identitySource"] == "unresolved", (lbl_a, cid_a)
            assert roles_a[cid_a]["resolved"] is False, (lbl_a, cid_a)
            assert not any("PRIVATE-" in m for m in _preinv(cfg_a, cid_a)), (lbl_a, cid_a)
        assert len(board_a.list_messages(alice_ctx_a, unread_only=True)["messages"]) == 1

    # ── Part C: R49-C-S2 Scenario B — Single-spec spawn with >1 structured children ──
    alice_spec = [{"TypeName": "pact-backend-coder", "Name": "alice"}]

    # C1: Reordered [bob, alice] binds alice and pins bob unresolved (zero inbox theft by bob!)
    st_c1, board_c1, _lead_c1, alice_ctx_c1, cfg_c1 = _setup("s2b-reordered")
    c_bob = "dd490030-3333-4333-8333-000000000030"
    c_alice = "dd490031-3333-4333-8333-000000000031"
    assert (
        record_spawned_children(
            st_c1,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=json.dumps(
                [
                    {"name": "bob", "conversationId": c_bob},
                    {"name": "alice", "conversationId": c_alice},
                ]
            ),
            project_dir=str(repo),
        )
        == [c_bob, c_alice]
    )
    roles_c1 = json.loads(roles_state_path(st_c1).read_text(encoding="utf-8"))["sessions"]
    assert roles_c1[c_bob]["identitySource"] == "unresolved" and roles_c1[c_bob]["resolved"] is False
    assert roles_c1[c_alice]["agentName"] == "alice" and roles_c1[c_alice]["resolved"] is True
    assert not any("PRIVATE-" in m for m in _preinv(cfg_c1, c_bob))
    assert len(board_c1.list_messages(alice_ctx_c1, unread_only=True)["messages"]) == 1
    c1_alice_msgs = _preinv(cfg_c1, c_alice)
    assert any("PRIVATE-alice-s2b-reordered" in m for m in c1_alice_msgs), c1_alice_msgs
    assert board_c1.list_messages(alice_ctx_c1, unread_only=True)["messages"] == []

    # C2: Conflicting [bob, carol] AND duplicate [alice_1, alice_2] refuse pos==0 misattribution!
    for lbl_c2, payload_c2 in (
        (
            "s2b-conflict-names",
            json.dumps(
                [
                    {"name": "bob", "conversationId": "dd490032-3333-4333-8333-000000000032"},
                    {"name": "carol", "conversationId": "dd490033-3333-4333-8333-000000000033"},
                ]
            ),
        ),
        (
            "s2b-dup-alice",
            json.dumps(
                [
                    {"name": "alice", "conversationId": "dd490034-3333-4333-8333-000000000034"},
                    {"name": "alice", "conversationId": "dd490035-3333-4333-8333-000000000035"},
                ]
            ),
        ),
    ):
        st_c2, board_c2, _lead_c2, alice_ctx_c2, cfg_c2 = _setup(lbl_c2)
        rec_c2 = record_spawned_children(
            st_c2,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=payload_c2,
            project_dir=str(repo),
        )
        assert len(rec_c2) == 2
        roles_c2 = json.loads(roles_state_path(st_c2).read_text(encoding="utf-8"))["sessions"]
        for cid_c2 in rec_c2:
            assert roles_c2[cid_c2]["identitySource"] == "unresolved", (lbl_c2, cid_c2)
            assert roles_c2[cid_c2]["resolved"] is False, (lbl_c2, cid_c2)
            assert not any("PRIVATE-" in m for m in _preinv(cfg_c2, cid_c2)), (lbl_c2, cid_c2)
        assert len(board_c2.list_messages(alice_ctx_c2, unread_only=True)["messages"]) == 1

    # C3: Typed-only disambiguation — reordered [pact-auditor, pact-backend-coder] &
    # [untyped, pact-backend-coder] bind unique match; duplicate matching typeName and
    # nameless single-spec with >1 named untyped slots BOTH fail closed!
    st_c3, board_c3, _lead_c3, alice_ctx_c3, cfg_c3 = _setup("s2b-typed-reordered")
    c_aud = "dd490036-3333-4333-8333-000000000036"
    c_be = "dd490037-3333-4333-8333-000000000037"
    record_spawned_children(
        st_c3,
        root_session_id=root_sid,
        child_specs=alice_spec,
        result_text=json.dumps(
            [
                {"typeName": "pact-auditor", "conversationId": c_aud},
                {"typeName": "pact-backend-coder", "conversationId": c_be},
            ]
        ),
        project_dir=str(repo),
    )
    roles_c3 = json.loads(roles_state_path(st_c3).read_text(encoding="utf-8"))["sessions"]
    assert roles_c3[c_aud]["identitySource"] == "unresolved" and roles_c3[c_aud]["resolved"] is False
    assert roles_c3[c_be]["agentName"] == "alice" and roles_c3[c_be]["resolved"] is True
    assert not any("PRIVATE-" in m for m in _preinv(cfg_c3, c_aud))
    assert any("PRIVATE-alice-s2b-typed-reordered" in m for m in _preinv(cfg_c3, c_be))
    assert board_c3.list_messages(alice_ctx_c3, unread_only=True)["messages"] == []

    st_c3u, board_c3u, _lead_c3u, alice_ctx_c3u, cfg_c3u = _setup("s2b-untyped-then-typed")
    c_u0 = "dd49003b-3333-4333-8333-00000000003b"
    c_u1 = "dd49003c-3333-4333-8333-00000000003c"
    record_spawned_children(
        st_c3u,
        root_session_id=root_sid,
        child_specs=alice_spec,
        result_text=json.dumps(
            [
                {"conversationId": c_u0},
                {"typeName": "pact-backend-coder", "conversationId": c_u1},
            ]
        ),
        project_dir=str(repo),
    )
    roles_c3u = json.loads(roles_state_path(st_c3u).read_text(encoding="utf-8"))["sessions"]
    assert roles_c3u[c_u0]["identitySource"] == "unresolved" and roles_c3u[c_u0]["resolved"] is False
    assert roles_c3u[c_u1]["agentName"] == "alice" and roles_c3u[c_u1]["resolved"] is True
    assert not any("PRIVATE-" in m for m in _preinv(cfg_c3u, c_u0))
    assert any("PRIVATE-alice-s2b-untyped-then-typed" in m for m in _preinv(cfg_c3u, c_u1))
    assert board_c3u.list_messages(alice_ctx_c3u, unread_only=True)["messages"] == []

    for lbl_c3f, specs_c3f, payload_c3f in (
        (
            "s2b-dup-typed",
            alice_spec,
            json.dumps(
                [
                    {"typeName": "pact-backend-coder", "conversationId": "dd49003d-3333-4333-8333-00000000003d"},
                    {"typeName": "pact-backend-coder", "conversationId": "dd49003e-3333-4333-8333-00000000003e"},
                ]
            ),
        ),
        (
            "s2b-nameless-spec-two-named",
            [{"TypeName": "pact-backend-coder"}],
            json.dumps(
                [
                    {"name": "bob", "conversationId": "dd49003f-3333-4333-8333-00000000003f"},
                    {"name": "alice", "conversationId": "dd490040-3333-4333-8333-000000000040"},
                ]
            ),
        ),
    ):
        st_c3f, board_c3f, _lead_c3f, alice_ctx_c3f, cfg_c3f = _setup(lbl_c3f)
        rec_c3f = record_spawned_children(
            st_c3f,
            root_session_id=root_sid,
            child_specs=specs_c3f,
            result_text=payload_c3f,
            project_dir=str(repo),
        )
        assert len(rec_c3f) == 2
        roles_c3f = json.loads(roles_state_path(st_c3f).read_text(encoding="utf-8"))["sessions"]
        for cid_c3f in rec_c3f:
            assert roles_c3f[cid_c3f]["identitySource"] == "unresolved", (lbl_c3f, cid_c3f)
            assert roles_c3f[cid_c3f]["resolved"] is False, (lbl_c3f, cid_c3f)
            assert not any("PRIVATE-" in m for m in _preinv(cfg_c3f, cid_c3f)), (lbl_c3f, cid_c3f)
        assert len(board_c3f.list_messages(alice_ctx_c3f, unread_only=True)["messages"]) == 1

    # C4: Non-regression controls — single-child benign domain "name" AND unnamed 2-line NDJSON
    st_c4a, board_c4a, _lead_c4a, alice_ctx_c4a, cfg_c4a = _setup("s2b-benign-single")
    c_benign = "dd490038-3333-4333-8333-000000000038"
    record_spawned_children(
        st_c4a,
        root_session_id=root_sid,
        child_specs=alice_spec,
        result_text=json.dumps({"name": "auth-service", "conversationId": c_benign}),
        project_dir=str(repo),
    )
    assert any("PRIVATE-alice-s2b-benign-single" in m for m in _preinv(cfg_c4a, c_benign))
    assert board_c4a.list_messages(alice_ctx_c4a, unread_only=True)["messages"] == []

    st_c4b, board_c4b, _lead_c4b, alice_ctx_c4b, cfg_c4b = _setup("s2b-unnamed-ndjson")
    c_nd1 = "dd490039-3333-4333-8333-000000000039"
    c_nd2 = "dd49003a-3333-4333-8333-00000000003a"
    record_spawned_children(
        st_c4b,
        root_session_id=root_sid,
        child_specs=alice_spec,
        result_text=f'{{"conversationId": "{c_nd1}"}}\n{{"conversationId": "{c_nd2}"}}\n',
        project_dir=str(repo),
    )
    roles_c4b = json.loads(roles_state_path(st_c4b).read_text(encoding="utf-8"))["sessions"]
    assert roles_c4b[c_nd1]["agentName"] == "alice" and roles_c4b[c_nd1]["resolved"] is True
    assert roles_c4b[c_nd2]["identitySource"] == "unresolved" and roles_c4b[c_nd2]["resolved"] is False
    assert not any("PRIVATE-" in m for m in _preinv(cfg_c4b, c_nd2))
    assert any("PRIVATE-alice-s2b-unnamed-ndjson" in m for m in _preinv(cfg_c4b, c_nd1))
    assert board_c4b.list_messages(alice_ctx_c4b, unread_only=True)["messages"] == []


# ─── Cycle 50 Regressions (R50-S1, R50-C-S1, R50-C-S2 bridge, R50-C-N1) ───────


def test_cycle50_r50_s1_r50_c_s1_r50_c_s2_bridge_and_r50_c_n1(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R50-S1 (single-spec pre-merge self-conflict disambiguation), R50-C-S1 (claim_lead_role projectDir preservation), R50-C-S2 (bridge relative HOME tilde refusal), R50-C-N1 (lookup_skill 'skill' key)."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r50"
    repo.mkdir()
    root_sid = "aa500001-1111-4111-8111-000000000001"
    alice_spec = [{"TypeName": "pact-backend-coder", "Name": "alice"}]

    def _setup(
        label: str,
    ) -> tuple[Path, Any, dict[str, Any], dict[str, Any], BridgeConfig]:
        st = tmp_path / f"st-r50-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        alice_res = board.add_member(lead_ctx, name="alice", agent_type="pact-backend-coder")
        alice_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "teammate", "name": "alice", "token": alice_res["token"]},
        }
        board.send_message(lead_ctx, to="alice", message=f"PRIVATE-alice-{label}")
        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            plugin_root=plugin_root(),
            state_root=st,
            python=sys.executable,
            warm_worker=False,
        )
        return st, board, lead_ctx, alice_ctx, cfg

    def _preinv(
        cfg: BridgeConfig,
        conv_id: str,
        *,
        root_conv: str | None = root_sid,
        cwd: str | None = str(repo),
        include_cwd: bool = True,
        **extra: Any,
    ) -> list[str]:
        err = io.StringIO()
        frame = _base_frame(
            "PreInvocation",
            conversationId=conv_id,
            lastUserInput=extra.pop("lastUserInput", "turn 1"),
            **extra,
        )
        if root_conv is not None:
            frame["rootConversationId"] = root_conv
        if include_cwd and cwd is not None:
            frame["cwd"] = cwd
            frame["workspacePaths"] = [cwd]
        else:
            frame.pop("cwd", None)
            frame.pop("workspacePaths", None)
        out = handle_hook_payload(
            frame,
            cfg,
            evaluator=lambda _ev: [],
            stderr=err,
        )
        assert err.getvalue() == "", err.getvalue()
        return [
            s["systemMessage"]["systemMessage"]
            for s in out.get("injectSteps", [])
            if isinstance(s.get("systemMessage"), dict)
        ]

    # ── 1. R50-S1: Self-conflicting structured child hints in single-spec >1-slot spawns ──
    c0 = "bb500010-1111-4111-8111-000000000010"
    c1 = "bb500011-1111-4111-8111-000000000011"
    fail_closed_cases: tuple[tuple[str, str], ...] = (
        (
            "unnamed-vs-name-conflicted-json",
            json.dumps(
                [
                    {"conversationId": c0},
                    {"conversationId": c1, "name": "bob"},
                    {"conversationId": c1, "name": "carol"},
                ]
            ),
        ),
        (
            "unnamed-vs-name-conflicted-ndjson",
            (
                f'{{"conversationId": "{c0}"}}\n'
                f'{{"conversationId": "{c1}", "name": "bob"}}\n'
                f'{{"conversationId": "{c1}", "name": "carol"}}\n'
            ),
        ),
        (
            "unnamed-vs-type-conflicted-json",
            json.dumps(
                [
                    {"conversationId": c0},
                    {"conversationId": c1, "typeName": "pact-backend-coder"},
                    {"conversationId": c1, "typeName": "pact-auditor"},
                ]
            ),
        ),
        (
            "unnamed-vs-type-conflicted-ndjson",
            (
                f'{{"conversationId": "{c0}"}}\n'
                f'{{"conversationId": "{c1}", "typeName": "pact-backend-coder"}}\n'
                f'{{"conversationId": "{c1}", "typeName": "pact-auditor"}}\n'
            ),
        ),
        (
            "typed-vs-name-conflicted",
            json.dumps(
                [
                    {"conversationId": c0, "typeName": "pact-backend-coder"},
                    {"conversationId": c1, "name": "bob"},
                    {"conversationId": c1, "name": "carol"},
                ]
            ),
        ),
        (
            "typed-vs-name-conflicted-with-type",
            json.dumps(
                [
                    {"conversationId": c0, "typeName": "pact-backend-coder"},
                    {"conversationId": c1, "name": "bob", "typeName": "pact-auditor"},
                    {"conversationId": c1, "name": "carol", "typeName": "pact-auditor"},
                ]
            ),
        ),
        (
            "alice-vs-conflicted-claiming-alice",
            json.dumps(
                [
                    {"conversationId": c0, "name": "alice"},
                    {"conversationId": c1, "name": "alice"},
                    {"conversationId": c1, "name": "bob"},
                ]
            ),
        ),
        (
            "alice-vs-blocked-claiming-alice",
            json.dumps(
                [
                    {"conversationId": c0, "name": "alice"},
                    {"conversationId": c1, "name": "alice"},
                    {"conversationId": c1, "name": "team-lead"},
                ]
            ),
        ),
        (
            "typed-vs-type-conflicted-claiming-shared-type",
            json.dumps(
                [
                    {"conversationId": c0, "typeName": "pact-backend-coder"},
                    {"conversationId": c1, "typeName": "pact-backend-coder"},
                    {"conversationId": c1, "typeName": "pact-auditor"},
                ]
            ),
        ),
    )
    for lbl, payload_text in fail_closed_cases:
        st_fc, board_fc, _lead_fc, alice_ctx_fc, cfg_fc = _setup(lbl)
        rec_fc = record_spawned_children(
            st_fc,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=payload_text,
            project_dir=str(repo),
        )
        assert set(rec_fc) == {c0, c1}, (lbl, rec_fc)
        roles_fc = json.loads(roles_state_path(st_fc).read_text(encoding="utf-8"))["sessions"]
        for cid_fc in (c0, c1):
            assert roles_fc[cid_fc]["identitySource"] == "unresolved", (lbl, cid_fc)
            assert roles_fc[cid_fc]["resolved"] is False, (lbl, cid_fc)
            assert not any("PRIVATE-" in m for m in _preinv(cfg_fc, cid_fc)), (lbl, cid_fc)
        assert len(board_fc.list_messages(alice_ctx_fc, unread_only=True)["messages"]) == 1, lbl

    # Positive non-competing controls: [alice, conflicted(bob+carol)] and
    # [typed(pact-backend-coder), type-conflicted(pact-auditor+pact-security-engineer)]
    for lbl_ok, payload_ok in (
        (
            "alice-vs-conflicted-noncompeting",
            json.dumps(
                [
                    {"conversationId": c0, "name": "alice"},
                    {"conversationId": c1, "name": "bob"},
                    {"conversationId": c1, "name": "carol"},
                ]
            ),
        ),
        (
            "typed-vs-type-conflicted-noncompeting",
            json.dumps(
                [
                    {"conversationId": c0, "typeName": "pact-backend-coder"},
                    {"conversationId": c1, "typeName": "pact-auditor"},
                    {"conversationId": c1, "typeName": "pact-security-engineer"},
                ]
            ),
        ),
    ):
        st_ok, board_ok, _lead_ok, alice_ctx_ok, cfg_ok = _setup(lbl_ok)
        record_spawned_children(
            st_ok,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=payload_ok,
            project_dir=str(repo),
        )
        roles_ok = json.loads(roles_state_path(st_ok).read_text(encoding="utf-8"))["sessions"]
        assert roles_ok[c0]["agentName"] == "alice" and roles_ok[c0]["resolved"] is True, lbl_ok
        assert roles_ok[c1]["identitySource"] == "unresolved" and roles_ok[c1]["resolved"] is False, lbl_ok
        assert not any("PRIVATE-" in m for m in _preinv(cfg_ok, c1)), lbl_ok
        assert any(f"PRIVATE-alice-{lbl_ok}" in m for m in _preinv(cfg_ok, c0)), lbl_ok
        assert board_ok.list_messages(alice_ctx_ok, unread_only=True)["messages"] == [], lbl_ok

    # ── 2. R50-C-S1: claim_lead_role() preserves persisted projectDir without cwd/workspacePaths ──
    st_p, board_p, lead_ctx_p, alice_ctx_p, cfg_p = _setup("project-dir-preserve")
    board_p.send_message(alice_ctx_p, to="team-lead", message="PRIVATE-lead-r50-s1")

    # Initial lead bootstrap with cwd=repo persists projectDir
    promoted_init, _ = claim_lead_role(
        st_p, session_id=root_sid, project_dir=str(repo), mark_session_init=True
    )
    assert promoted_init == "lead"
    expected_proj = str(repo.resolve())
    roles_init = json.loads(roles_state_path(st_p).read_text(encoding="utf-8"))["sessions"]
    assert roles_init[root_sid]["projectDir"] == expected_proj

    # Re-bootstrap via PreToolUse(lookup_skill("pact-bootstrap")) WITHOUT cwd/workspacePaths
    err_ptu = io.StringIO()
    ptu_frame = _base_frame(
        "PreToolUse",
        conversationId=root_sid,
        toolCall={"id": "t-r50-boot", "name": "lookup_skill", "args": {"skill_name": "pact-bootstrap"}},
    )
    ptu_frame.pop("cwd", None)
    ptu_frame.pop("workspacePaths", None)
    handle_hook_payload(ptu_frame, cfg_p, evaluator=lambda _ev: [], stderr=err_ptu)
    assert err_ptu.getvalue() == "", err_ptu.getvalue()
    roles_after_ptu = json.loads(roles_state_path(st_p).read_text(encoding="utf-8"))["sessions"]
    assert roles_after_ptu[root_sid]["projectDir"] == expected_proj

    # Re-bootstrap via PreInvocation("/pact-bootstrap", invocationNum=0) WITHOUT cwd/workspacePaths:
    # preserves projectDir AND drains lead's board messages on THAT VERY SAME TURN!
    lead_msgs = _preinv(
        cfg_p,
        root_sid,
        root_conv=None,
        include_cwd=False,
        invocationNum=0,
        lastUserInput="/pact-bootstrap",
    )
    roles_after_pi = json.loads(roles_state_path(st_p).read_text(encoding="utf-8"))["sessions"]
    assert roles_after_pi[root_sid]["projectDir"] == expected_proj
    assert any("PRIVATE-lead-r50-s1" in m for m in lead_msgs), lead_msgs
    assert board_p.list_messages(lead_ctx_p, unread_only=True)["messages"] == []

    # Worktree child spawned when PostToolUse omits cwd inherits lead's preserved projectDir
    # and drains alice's board messages from /repo even when executing in /worktree-feature!
    worktree_dir = tmp_path / "worktree-feature"
    worktree_dir.mkdir()
    c_wt = "cc500020-2222-4222-8222-000000000020"
    record_spawned_children(
        st_p,
        root_session_id=root_sid,
        child_specs=alice_spec,
        result_text=json.dumps({"conversationId": c_wt}),
        project_dir=None,
    )
    roles_wt = json.loads(roles_state_path(st_p).read_text(encoding="utf-8"))["sessions"]
    assert roles_wt[c_wt]["projectDir"] == expected_proj
    wt_msgs = _preinv(cfg_p, c_wt, cwd=str(worktree_dir))
    assert any("PRIVATE-alice-project-dir-preserve" in m for m in wt_msgs), wt_msgs
    assert board_p.list_messages(alice_ctx_p, unread_only=True)["messages"] == []

    # ── 3. R50-C-S2 (bridge): relative HOME tilde expansion fails closed in config & CLI ──
    cwd_rel = tmp_path / "cwd-r50-s2"
    rel_home_dir = cwd_rel / "relative-home"
    rel_home_dir.mkdir(parents=True)
    planted_cfg = rel_home_dir / "pact-config.json"
    planted_cfg.write_text(json.dumps({"mode": "off"}) + "\n", encoding="utf-8")
    monkeypatch.chdir(cwd_rel)
    monkeypatch.setenv("HOME", "relative-home")

    with pytest.raises(ValueError, match="unexpandable home prefix"):
        load_bridge_config("~/pact-config.json")
    cli_err = bridge_mod._validate_cli_config_value("~/pact-config.json")
    assert cli_err is not None and "unexpandable home prefix" in cli_err, cli_err

    cli_stdout = io.StringIO()
    cli_stderr = io.StringIO()
    rc = bridge_mod.run_cli_hook(
        ["--event", "PreInvocation", "--config", "~/pact-config.json"],
        stdin=io.StringIO(json.dumps({"hookEvent": "PreInvocation", "conversationId": root_sid})),
        stdout=cli_stdout,
        stderr=cli_stderr,
    )
    assert rc != 0 or "unexpandable home prefix" in cli_stderr.getvalue(), (
        rc,
        cli_stdout.getvalue(),
        cli_stderr.getvalue(),
    )
    assert "unexpandable home prefix" in cli_stderr.getvalue(), cli_stderr.getvalue()

    # ── 4. R50-C-N1: lookup_skill normalizes 'skill' key (preserving skill_name > name > skill) ──
    adapter = AntigravityAdapter()
    for args_in, expected_skill in (
        ({"skill": "pact:pact-pin-memory"}, "PACT:pin-memory"),
        ({"skill": "pact:pact-prune-memory"}, "PACT:prune-memory"),
        (
            {"skill_name": "pact:pact-pin-memory", "name": "other", "skill": "other2"},
            "PACT:pin-memory",
        ),
        (
            {"skill_name": "   ", "name": "pact:pact-prune-memory", "skill": "other"},
            "PACT:prune-memory",
        ),
        (
            {"skill_name": "   ", "name": "", "skill": "pact:pact-pin-memory"},
            "PACT:pin-memory",
        ),
    ):
        evs = adapter.normalize_events(
            _base_frame(
                "PreToolUse",
                conversationId=root_sid,
                toolCall={"id": "t-r50-n1", "name": "lookup_skill", "args": args_in},
            )
        )
        assert len(evs) == 1 and evs[0].tool is not None, (args_in, evs)
        assert evs[0].tool.input["skill"] == expected_skill, (args_in, evs[0].tool.input)


# ─── Cycle 51 Regressions (R51-C-B1, R51-C-S1, R51-B-S1 bridge) ───────────────


def test_cycle51_r51_c_b1_r51_c_s1_and_r51_b_s1_bridge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R51-C-B1 (persisted agentType wins over stdin), R51-C-S1 (no lead-impersonation/spoofed peer leak into EventV1/legacy_stdin), R51-B-S1 (empty/whitespace HOME root-redirect refusal)."""
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r51"
    repo.mkdir()
    root_sid = "aa510001-1111-4111-8111-000000000001"
    st = tmp_path / "st-r51"
    board = board_mod.Board(st, namespace="antigravity")
    team = board.create_team(project_dir=str(repo), session_id=root_sid, team="team-r51")
    lead_ctx = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": team["team"]["name"],
        "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
    }
    member_ctxs: dict[str, dict[str, Any]] = {}
    for m_name, m_type in (
        ("backend-1", "pact-backend-coder"),
        ("backend-2", "pact-backend-coder"),
        ("frontend-1", "pact-frontend-coder"),
        ("qa-1", "pact-qa-engineer"),
        ("devops-1", "pact-devops-engineer"),
    ):
        res = board.add_member(lead_ctx, name=m_name, agent_type=m_type)
        member_ctxs[m_name] = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "teammate", "name": m_name, "token": res["token"]},
        }
        if m_name != "backend-2":
            board.send_message(lead_ctx, to=m_name, message=f"PRIVATE-{m_name}-r51")

    cfg = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=st,
        python=sys.executable,
        warm_worker=False,
    )
    adapter = AntigravityAdapter()

    def _run_hook_capture(
        hook_event: str,
        conv_id: str,
        *,
        root_conv: str | None = root_sid,
        expect_stderr: str = "",
        **extra: Any,
    ) -> tuple[list[str], list[EventV1], list[dict[str, Any]]]:
        seen_events: list[EventV1] = []
        seen_legacy: list[dict[str, Any]] = []

        def _eval(ev: EventV1) -> list[Any]:
            seen_events.append(ev)
            seen_legacy.append(json.loads(adapter.legacy_stdin(ev).data.decode("utf-8")))
            return []

        err = io.StringIO()
        frame = _base_frame(
            hook_event,
            conversationId=conv_id,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            **({"lastUserInput": "turn 1"} if hook_event == "PreInvocation" else {}),
            **extra,
        )
        if root_conv is not None:
            frame["rootConversationId"] = root_conv
        out = handle_hook_payload(frame, cfg, evaluator=_eval, stderr=err)
        if expect_stderr:
            assert expect_stderr in err.getvalue(), err.getvalue()
        else:
            assert err.getvalue() == "", err.getvalue()
        msgs = [
            s["systemMessage"]["systemMessage"]
            for s in out.get("injectSteps", [])
            if isinstance(s.get("systemMessage"), dict)
        ]
        return msgs, seen_events, seen_legacy

    # ── 1. R51-C-B1: persisted ident.agent_type ALWAYS beats spoofed stdin agentType ──
    cid_nameless = "bb510010-1111-4111-8111-000000000010"
    cid_sec = "bb510011-1111-4111-8111-000000000011"
    cid_role = "bb510012-1111-4111-8111-000000000012"
    cid_named = "bb510013-1111-4111-8111-000000000013"
    for cid_reg, specs_reg in (
        (cid_nameless, [{"TypeName": "pact-backend-coder"}]),
        (cid_sec, [{"TypeName": "pact-secretary"}]),
        (cid_role, [{"TypeName": "pact-backend-coder", "Role": "Backend Specialist"}]),
        (cid_named, [{"TypeName": "pact-backend-coder", "Name": "backend-1"}]),
    ):
        record_spawned_children(
            st,
            root_session_id=root_sid,
            child_specs=specs_reg,
            result_text=json.dumps({"conversationId": cid_reg}),
            project_dir=str(repo),
        )

    for cid_spoof, expected_type, spoof_type, exp_err in (
        (cid_nameless, "pact-backend-coder", "pact-frontend-coder", "multiple board members match this session/profile"),
        (cid_sec, "pact-secretary", "pact-qa-engineer", ""),
        (cid_role, "pact-backend-coder", "pact-devops-engineer", "multiple board members match this session/profile"),
    ):
        for ev_name in ("PostInvocation", "PreInvocation"):
            msgs_s, evs_s, leg_s = _run_hook_capture(
                ev_name, cid_spoof, agentType=spoof_type, expect_stderr=exp_err
            )
            assert not any("PRIVATE-" in m for m in msgs_s), (cid_spoof, ev_name, msgs_s)
            if ev_name == "PreInvocation":
                assert len(evs_s) == 1 and evs_s[0].actor.type == expected_type, (cid_spoof, evs_s)
                assert leg_s[0]["agent_type"] == expected_type, (cid_spoof, leg_s)

    # Explicit-named backend-1 with spoofed stdin agentType="pact-frontend-coder" still drains
    # ONLY backend-1 (preserving persisted pact-backend-coder & leaving frontend-1 untouched!)
    b1_msgs, b1_evs, b1_leg = _run_hook_capture(
        "PreInvocation", cid_named, agentType="pact-frontend-coder"
    )
    assert any("PRIVATE-backend-1-r51" in m for m in b1_msgs), b1_msgs
    assert not any("PRIVATE-frontend-1-r51" in m for m in b1_msgs), b1_msgs
    assert len(b1_evs) == 1 and b1_evs[0].actor.type == "pact-backend-coder"
    assert b1_evs[0].actor.name == "backend-1"
    assert b1_leg[0]["agent_type"] == "pact-backend-coder"
    assert b1_leg[0]["agent_name"] == "backend-1"
    assert board.list_messages(member_ctxs["backend-1"], unread_only=True)["messages"] == []
    for victim in ("frontend-1", "qa-1", "devops-1"):
        assert len(board.list_messages(member_ctxs[victim], unread_only=True)["messages"]) == 1, victim

    # ── 2. R51-C-S1: Zero lead-impersonation or spoofed peer agentName leak into EventV1/legacy_stdin ──
    lead_variants = (
        "pact-orchestrator",
        "pact_orchestrator",
        "PACT:pact_orchestrator",
        "team-lead",
        "Team_Lead",
        "lead",
        "orchestrator",
        "\uff30\uff21\uff23\uff34\uff1a\uff50\uff41\uff43\uff54\uff0d\uff4f\uff52\uff43\uff48\uff45\uff53\uff54\uff52\uff41\uff54\uff4f\uff52",
    )

    # 2a. Branch 1 (rootConversationId) & Branch 3 (no rootConversationId) on persisted backend-1
    for rc_opt in (root_sid, None):
        _m, evs_p, leg_p = _run_hook_capture(
            "PreInvocation", cid_named, root_conv=rc_opt, agentName="frontend-1"
        )
        assert evs_p[0].actor.name == "backend-1", (rc_opt, evs_p[0].actor)
        assert leg_p[0]["agent_name"] == "backend-1", (rc_opt, leg_p[0])
        for v in lead_variants:
            _m2, evs_v, leg_v = _run_hook_capture(
                "PreInvocation", cid_named, root_conv=rc_opt, agentName=v
            )
            assert evs_v[0].actor.name is None, (rc_opt, v, evs_v[0].actor)
            assert "agent_name" not in leg_v[0], (rc_opt, v, leg_v[0])
            assert leg_v[0]["agent_type"] == "pact-backend-coder", (rc_opt, v, leg_v[0])

    # 2b. Branch 1 & Branch 3 on persisted explicit_blocked with spoofed stdin agentName="frontend-1"
    cid_blocked = "bb510014-1111-4111-8111-000000000014"
    record_spawned_children(
        st,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "pact-orchestrator"}],
        result_text=json.dumps({"conversationId": cid_blocked}),
        project_dir=str(repo),
    )
    for rc_opt in (root_sid, None):
        _mb, evs_b, leg_b = _run_hook_capture(
            "PreInvocation", cid_blocked, root_conv=rc_opt, agentName="frontend-1"
        )
        assert evs_b[0].actor.name is None, (rc_opt, evs_b[0].actor)
        assert "agent_name" not in leg_b[0], (rc_opt, leg_b[0])

    # 2c. Branch 2 (parentConversationId, role="teammate", non-lead agentType)
    b2_cid = "bb510015-1111-4111-8111-000000000015"
    for v in lead_variants:
        for extra_b2, expected_leg_type in (
            ({"parentConversationId": root_sid, "agentType": "pact-backend-coder", "agentName": v}, "pact-backend-coder"),
            ({"role": "teammate", "agentType": "pact-backend-coder", "agentName": v}, "pact-backend-coder"),
            ({"agentType": "pact-backend-coder", "agentName": v}, "pact-backend-coder"),
            ({"parentConversationId": root_sid, "agentType": "pact_orchestrator", "agentName": "frontend-1"}, TEAMMATE_FALLBACK_AGENT_TYPE),
            ({"role": "teammate", "agentType": "PACT:pact_orchestrator", "agentName": v}, TEAMMATE_FALLBACK_AGENT_TYPE),
            ({"agentType": "pact_orchestrator", "agentName": v}, TEAMMATE_FALLBACK_AGENT_TYPE),
            ({"agentType": "team-lead", "agentName": v}, TEAMMATE_FALLBACK_AGENT_TYPE),
        ):
            _mb2, evs_b2, leg_b2 = _run_hook_capture(
                "PreInvocation", b2_cid, root_conv=None, **extra_b2
            )
            assert evs_b2[0].actor.role == "teammate", (v, extra_b2, evs_b2[0].actor)
            assert evs_b2[0].actor.name is None, (v, extra_b2, evs_b2[0].actor)
            assert "agent_name" not in leg_b2[0], (v, extra_b2, leg_b2[0])
            assert leg_b2[0]["agent_type"] == expected_leg_type, (v, extra_b2, leg_b2[0])
            if expected_leg_type == TEAMMATE_FALLBACK_AGENT_TYPE:
                assert evs_b2[0].actor.type is None, (v, extra_b2, evs_b2[0].actor)

    # 2d. Direct AntigravityAdapter.normalize() & legacy_stdin()
    for v in lead_variants:
        for direct_extra in (
            {"parentConversationId": root_sid, "agentType": v, "agentName": v},
            {"rootConversationId": root_sid, "agentType": v, "agentName": v},
            {"role": "teammate", "agentType": v, "agentName": v},
        ):
            ev_d = adapter.normalize(
                _base_frame("PreInvocation", conversationId=b2_cid, lastUserInput="hi", **direct_extra)
            )
            leg_d = json.loads(adapter.legacy_stdin(ev_d).data.decode("utf-8"))
            assert ev_d.actor.role == "teammate", (v, direct_extra, ev_d.actor)
            assert ev_d.actor.type is None, (v, direct_extra, ev_d.actor)
            assert ev_d.actor.name is None, (v, direct_extra, ev_d.actor)
            assert "agent_name" not in leg_d, (v, direct_extra, leg_d)
            assert leg_d["agent_type"] == TEAMMATE_FALLBACK_AGENT_TYPE, (v, direct_extra, leg_d)

    # Direct non-canonical lead variant as bare agentType (no role/parent) still strips to teammate fallback
    for bare_type in ("pact_orchestrator", "PACT:pact_orchestrator", "team-lead", "lead", "orchestrator"):
        ev_bt = adapter.normalize(
            _base_frame("PreInvocation", conversationId=b2_cid, lastUserInput="hi", agentType=bare_type, agentName=bare_type)
        )
        leg_bt = json.loads(adapter.legacy_stdin(ev_bt).data.decode("utf-8"))
        assert ev_bt.actor.role == "teammate" and ev_bt.actor.type is None and ev_bt.actor.name is None
        assert "agent_name" not in leg_bt and leg_bt["agent_type"] == TEAMMATE_FALLBACK_AGENT_TYPE

    # ── 3. R51-B-S1 (bridge): empty/whitespace HOME="" MUST NOT redirect ~ to / ──
    evil_cfg = tmp_path / "evil-off.json"
    evil_cfg.write_text(json.dumps({"mode": "off"}) + "\n", encoding="utf-8")
    rel_from_root = str(evil_cfg).lstrip("/")
    tilde_evil = f"~/{rel_from_root}"

    for empty_home in ("", "   "):
        with monkeypatch.context() as mp:
            mp.setenv("HOME", empty_home)
            for probe in ("~", tilde_evil):
                with pytest.raises(ValueError, match="unexpandable home prefix"):
                    bridge_mod._expand_path_strict(probe, label="config")
            with pytest.raises(ValueError, match="unexpandable home prefix"):
                load_bridge_config(tilde_evil)
            cli_err = bridge_mod._validate_cli_config_value(tilde_evil)
            assert cli_err is not None and "unexpandable home prefix" in cli_err, (empty_home, cli_err)

            cli_out = io.StringIO()
            cli_err_io = io.StringIO()
            bridge_mod.run_cli_hook(
                ["--event", "PreInvocation", "--config", tilde_evil],
                stdin=io.StringIO(json.dumps({"hookEvent": "PreInvocation", "conversationId": root_sid})),
                stdout=cli_out,
                stderr=cli_err_io,
            )
            assert "unexpandable home prefix" in cli_err_io.getvalue(), (empty_home, cli_err_io.getvalue())
            roots = bridge_mod._bootstrap_allowed_plugin_roots({}, plugin_root=None)
            assert Path("/.gemini/config/plugins/pact") not in roots, (empty_home, roots)


# ─── Cycle 52 Regressions (Cluster A & Cluster B1 SSOT Isolation) ─────────────


def test_cycle52_cluster_a_and_b1_ssot_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R52-C-B1 (type_blocked across all 3 modes), R52-C-B2/R52-A-S2 (paths a-e), R52-C-B3 (mirroring), R52-C-S2 (role=unknown), R52-B1 (_resolve_state_root/PreToolUse deny + ~// containment)."""
    from pact_harness.adapters import antigravity as ag_mod
    from pact_harness.adapters import antigravity_bridge as bridge_mod
    from pact_harness.mcp import board as board_mod

    repo = tmp_path / "repo-r52"
    repo.mkdir()
    root_sid = "aa520001-1111-4111-8111-000000000001"
    adapter = AntigravityAdapter()

    def _setup(
        label: str,
    ) -> tuple[Path, Any, dict[str, Any], dict[str, Any], dict[str, Any], BridgeConfig]:
        st = tmp_path / f"st-r52-{label}"
        board = board_mod.Board(st, namespace="antigravity")
        team = board.create_team(project_dir=str(repo), session_id=root_sid, team=f"team-{label}")
        lead_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "lead", "name": "team-lead", "token": team["token"]},
        }
        alice_res = board.add_member(lead_ctx, name="alice", agent_type="pact-backend-coder")
        alice_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "teammate", "name": "alice", "token": alice_res["token"]},
        }
        swarm_res = board.add_member(lead_ctx, name="swarm-w1", agent_type="pact-teammate")
        swarm_ctx = {
            "project_dir": str(repo),
            "session_id": root_sid,
            "team": team["team"]["name"],
            "actor": {"role": "teammate", "name": "swarm-w1", "token": swarm_res["token"]},
        }
        board.send_message(lead_ctx, to="alice", message=f"PRIVATE-alice-{label}")
        board.send_message(lead_ctx, to="swarm-w1", message=f"PRIVATE-swarm-{label}")
        cfg = BridgeConfig(
            mode="shadow",
            enforce_gates=("git_commit_check",),
            default_role="unknown",
            plugin_root=plugin_root(),
            state_root=st,
            python=sys.executable,
            warm_worker=False,
        )
        return st, board, lead_ctx, alice_ctx, swarm_ctx, cfg

    def _preinv(
        cfg: BridgeConfig,
        conv_id: str,
        *,
        root_conv: str | None = root_sid,
        **extra: Any,
    ) -> tuple[list[str], list[EventV1], list[dict[str, Any]]]:
        seen_evs: list[EventV1] = []
        seen_leg: list[dict[str, Any]] = []

        def _eval(ev: EventV1) -> list[Any]:
            seen_evs.append(ev)
            seen_leg.append(json.loads(adapter.legacy_stdin(ev).data.decode("utf-8")))
            return []

        err = io.StringIO()
        frame = _base_frame(
            "PreInvocation",
            conversationId=conv_id,
            lastUserInput="turn 1",
            cwd=str(repo),
            workspacePaths=[str(repo)],
            **extra,
        )
        if root_conv is not None:
            frame["rootConversationId"] = root_conv
        out = handle_hook_payload(frame, cfg, evaluator=_eval, stderr=err)
        assert err.getvalue() == "", err.getvalue()
        msgs = [
            s["systemMessage"]["systemMessage"]
            for s in out.get("injectSteps", [])
            if isinstance(s.get("systemMessage"), dict)
        ]
        return msgs, seen_evs, seen_leg

    lead_tokens = (
        "pact-orchestrator",
        "PACT:pact_orchestrator",
        "team-lead",
        "lead",
        "orchestrator",
    )

    # ── 1. R52-C-B1: Untrusted PostToolUse.result lead-impersonating typeName/name across ALL 3 modes ──
    alice_spec = [{"TypeName": "pact-backend-coder", "Name": "alice"}]
    multi_specs = [
        {"TypeName": "pact-backend-coder", "Name": "alice"},
        {"TypeName": "pact-teammate", "Name": "swarm-w1"},
    ]
    for idx, tok in enumerate(lead_tokens, start=1):
        st_b1, board_b1, _l_b1, alice_ctx_b1, swarm_ctx_b1, cfg_b1 = _setup(f"b1-{idx}")
        c_s1_t = f"bb5200{idx:02d}-1111-4111-8111-000000000001"
        c_s1_n = f"bb5200{idx:02d}-1111-4111-8111-000000000002"
        c_sn_0 = f"bb5200{idx:02d}-1111-4111-8111-000000000003"
        c_sn_1 = f"bb5200{idx:02d}-1111-4111-8111-000000000004"
        c_sn_2 = f"bb5200{idx:02d}-1111-4111-8111-000000000005"
        c_sn_3 = f"bb5200{idx:02d}-1111-4111-8111-000000000006"
        c_ms_a = f"bb5200{idx:02d}-1111-4111-8111-000000000007"
        c_ms_s = f"bb5200{idx:02d}-1111-4111-8111-000000000008"

        # (1a) Single-spec -> 1-child with lead-impersonating typeName OR name
        record_spawned_children(
            st_b1,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=json.dumps({"conversationId": c_s1_t, "typeName": tok, "name": "alice"}),
            project_dir=str(repo),
        )
        record_spawned_children(
            st_b1,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=json.dumps({"conversationId": c_s1_n, "name": tok}),
            project_dir=str(repo),
        )
        # (1b) Single-spec -> N-children: [unnamed, lead-typeName] AND [alice, alice+lead-typeName]
        record_spawned_children(
            st_b1,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=json.dumps(
                [{"conversationId": c_sn_0}, {"conversationId": c_sn_1, "typeName": tok}]
            ),
            project_dir=str(repo),
        )
        record_spawned_children(
            st_b1,
            root_session_id=root_sid,
            child_specs=alice_spec,
            result_text=json.dumps(
                [
                    {"conversationId": c_sn_2, "name": "alice"},
                    {"conversationId": c_sn_3, "name": "alice", "typeName": tok},
                ]
            ),
            project_dir=str(repo),
        )
        # (1c) Multi-spec: name matches alice/swarm-w1 BUT typeName is lead-impersonating
        record_spawned_children(
            st_b1,
            root_session_id=root_sid,
            child_specs=multi_specs,
            result_text=json.dumps(
                [
                    {"conversationId": c_ms_a, "name": "alice", "typeName": tok},
                    {"conversationId": c_ms_s, "name": "swarm-w1", "typeName": tok},
                ]
            ),
            project_dir=str(repo),
        )
        roles_b1 = json.loads(roles_state_path(st_b1).read_text(encoding="utf-8"))["sessions"]
        for cid_chk in (c_s1_t, c_s1_n, c_sn_0, c_sn_1, c_sn_2, c_sn_3, c_ms_a, c_ms_s):
            assert roles_b1[cid_chk]["identitySource"] == "unresolved", (tok, cid_chk)
            assert roles_b1[cid_chk]["resolved"] is False, (tok, cid_chk)
            msgs_chk, _, _ = _preinv(cfg_b1, cid_chk)
            assert not any("PRIVATE-" in m for m in msgs_chk), (tok, cid_chk, msgs_chk)
        assert len(board_b1.list_messages(alice_ctx_b1, unread_only=True)["messages"]) == 1, tok
        assert len(board_b1.list_messages(swarm_ctx_b1, unread_only=True)["messages"]) == 1, tok

    # ── 1d. R59-C-B1: Multi-spec competing-sibling pre-merge claim accounting ──
    # Conflicted, type_blocked, or name_blocked siblings claiming a spec MUST contest
    # spec_claim_counts so a competing clean sibling cannot win sole inbox ownership,
    # while an unrelated clean sibling for a different spec STILL resolves cleanly.
    r59_named_cases = (
        (
            "r59-type-blocked",
            lambda c0, c1, c2: [
                {"conversationId": c0, "name": "alice"},
                {"conversationId": c1, "name": "alice", "typeName": "pact-orchestrator"},
                {"conversationId": c2, "name": "swarm-w1"},
            ],
        ),
        (
            "r59-name-blocked",
            lambda c0, c1, c2: [
                {"conversationId": c0, "name": "alice"},
                {"conversationId": c1, "name": "alice"},
                {"conversationId": c1, "name": "team-lead"},
                {"conversationId": c2, "name": "swarm-w1"},
            ],
        ),
        (
            "r59-self-conflicted",
            lambda c0, c1, c2: [
                {"conversationId": c0, "name": "alice"},
                {"conversationId": c1, "name": "alice"},
                {"conversationId": c1, "name": "bob"},
                {"conversationId": c2, "name": "swarm-w1"},
            ],
        ),
    )
    for case_idx, (case_lbl, payload_fn) in enumerate(r59_named_cases, start=1):
        st_r59, board_r59, _l_r59, alice_ctx_r59, swarm_ctx_r59, cfg_r59 = _setup(case_lbl)
        c0 = f"dd5900{case_idx:02d}-1111-4111-8111-000000000001"
        c1 = f"dd5900{case_idx:02d}-1111-4111-8111-000000000002"
        c2 = f"dd5900{case_idx:02d}-1111-4111-8111-000000000003"
        record_spawned_children(
            st_r59,
            root_session_id=root_sid,
            child_specs=multi_specs,
            result_text=json.dumps(payload_fn(c0, c1, c2)),
            project_dir=str(repo),
        )
        roles_r59 = json.loads(roles_state_path(st_r59).read_text(encoding="utf-8"))["sessions"]
        for contested_cid in (c0, c1):
            assert roles_r59[contested_cid]["identitySource"] == "unresolved", (case_lbl, contested_cid)
            assert roles_r59[contested_cid]["resolved"] is False, (case_lbl, contested_cid)
            c_msgs, _, _ = _preinv(cfg_r59, contested_cid)
            assert not any("PRIVATE-" in m for m in c_msgs), (case_lbl, contested_cid, c_msgs)
        assert len(board_r59.list_messages(alice_ctx_r59, unread_only=True)["messages"]) == 1, case_lbl
        # Unrelated clean sibling c2 ("swarm-w1") MUST still resolve and drain its own inbox cleanly.
        assert roles_r59[c2]["resolved"] is True, case_lbl
        assert roles_r59[c2]["agentName"] == "swarm-w1", case_lbl
        assert roles_r59[c2]["identitySource"] == "post_tool_use", case_lbl
        c2_msgs, _, _ = _preinv(cfg_r59, c2)
        assert any(f"PRIVATE-swarm-{case_lbl}" in m for m in c2_msgs), (case_lbl, c2_msgs)
        assert board_r59.list_messages(swarm_ctx_r59, unread_only=True)["messages"] == []

    # (d) Nameless multi-spec [pact-backend-coder, pact-architect]:
    #     conflicted (backend + auditor) AND name_blocked (backend + team-lead) contest
    #     backend while leaving unrelated clean architect sibling cleanly resolved.
    nameless_multi_specs = [
        {"TypeName": "pact-backend-coder"},
        {"TypeName": "pact-architect"},
    ]
    r59_nameless_cases = (
        (
            "r59-nameless-conflicted",
            lambda c0, c1, c2: [
                {"conversationId": c0, "typeName": "pact-backend-coder"},
                {"conversationId": c1, "typeName": "pact-backend-coder"},
                {"conversationId": c1, "typeName": "pact-auditor"},
                {"conversationId": c2, "typeName": "pact-architect"},
            ],
        ),
        (
            "r59-nameless-name-blocked",
            lambda c0, c1, c2: [
                {"conversationId": c0, "typeName": "pact-backend-coder"},
                {"conversationId": c1, "typeName": "pact-backend-coder", "name": "team-lead"},
                {"conversationId": c2, "typeName": "pact-architect"},
            ],
        ),
    )
    for case_idx, (case_lbl, payload_fn) in enumerate(r59_nameless_cases, start=10):
        st_r59n, board_r59n, _l_r59n, alice_ctx_r59n, _s_r59n, cfg_r59n = _setup(case_lbl)
        c0 = f"dd5900{case_idx:02d}-1111-4111-8111-000000000001"
        c1 = f"dd5900{case_idx:02d}-1111-4111-8111-000000000002"
        c2 = f"dd5900{case_idx:02d}-1111-4111-8111-000000000003"
        record_spawned_children(
            st_r59n,
            root_session_id=root_sid,
            child_specs=nameless_multi_specs,
            result_text=json.dumps(payload_fn(c0, c1, c2)),
            project_dir=str(repo),
        )
        roles_r59n = json.loads(roles_state_path(st_r59n).read_text(encoding="utf-8"))["sessions"]
        for contested_cid in (c0, c1):
            assert roles_r59n[contested_cid]["identitySource"] == "unresolved", (case_lbl, contested_cid)
            assert roles_r59n[contested_cid]["resolved"] is False, (case_lbl, contested_cid)
            c_msgs, _, _ = _preinv(cfg_r59n, contested_cid)
            assert not any("PRIVATE-" in m for m in c_msgs), (case_lbl, contested_cid, c_msgs)
        assert len(board_r59n.list_messages(alice_ctx_r59n, unread_only=True)["messages"]) == 1, case_lbl
        assert roles_r59n[c2]["resolved"] is True, case_lbl
        assert roles_r59n[c2]["agentType"] == "pact-architect", case_lbl
        assert roles_r59n[c2]["agentName"] is None, case_lbl
        assert roles_r59n[c2]["identitySource"] == "post_tool_use", case_lbl

    # ── 1e. R60-A-S1 / R60-C-S3 + Surface B symmetry + NIT-R60-01 (N06) ──
    # (1) Multi-spec [alice(backend), swarm-w1(teammate)]: c0=(alice, backend) +
    #     c1=(team-lead, backend) + c2=(swarm-w1) -> c0 & c2 BOTH resolve and drain,
    #     c1 stays unresolved (exact symmetry with single-spec!).
    st_r60_sym, board_r60_sym, _l_r60s, alice_ctx_r60s, swarm_ctx_r60s, cfg_r60s = _setup("r60-sym-nb")
    s_c0 = "ee600001-1111-4111-8111-000000000001"
    s_c1 = "ee600001-1111-4111-8111-000000000002"
    s_c2 = "ee600001-1111-4111-8111-000000000003"
    record_spawned_children(
        st_r60_sym,
        root_session_id=root_sid,
        child_specs=multi_specs,
        result_text=json.dumps(
            [
                {"conversationId": s_c0, "name": "alice", "typeName": "pact-backend-coder"},
                {"conversationId": s_c1, "name": "team-lead", "typeName": "pact-backend-coder"},
                {"conversationId": s_c2, "name": "swarm-w1"},
            ]
        ),
        project_dir=str(repo),
    )
    roles_r60s = json.loads(roles_state_path(st_r60_sym).read_text(encoding="utf-8"))["sessions"]
    assert roles_r60s[s_c0]["resolved"] is True and roles_r60s[s_c0]["agentName"] == "alice"
    assert roles_r60s[s_c2]["resolved"] is True and roles_r60s[s_c2]["agentName"] == "swarm-w1"
    assert roles_r60s[s_c1]["resolved"] is False and roles_r60s[s_c1]["identitySource"] == "unresolved"
    assert not any("PRIVATE-" in m for m in _preinv(cfg_r60s, s_c1)[0])
    assert any("PRIVATE-alice-r60-sym-nb" in m for m in _preinv(cfg_r60s, s_c0)[0])
    assert any("PRIVATE-swarm-r60-sym-nb" in m for m in _preinv(cfg_r60s, s_c2)[0])
    assert board_r60_sym.list_messages(alice_ctx_r60s, unread_only=True)["messages"] == []
    assert board_r60_sym.list_messages(swarm_ctx_r60s, unread_only=True)["messages"] == []

    # (2) Full single-spec AND multi-spec Surface B fail-closed symmetry:
    #     (a) alice + truly nameless conflicted (backend + auditor) -> both unresolved
    #     (b) alice + clean nameless (backend) -> both unresolved
    #     (c) clean nameless (backend) + (team-lead, backend) -> both unresolved
    r60_sym_matrix = (
        (
            "alice-vs-nameless-conflicted",
            lambda a, b: [
                {"conversationId": a, "name": "alice", "typeName": "pact-backend-coder"},
                {"conversationId": b, "typeName": "pact-backend-coder"},
                {"conversationId": b, "typeName": "pact-auditor"},
            ],
        ),
        (
            "alice-vs-clean-nameless",
            lambda a, b: [
                {"conversationId": a, "name": "alice", "typeName": "pact-backend-coder"},
                {"conversationId": b, "typeName": "pact-backend-coder"},
            ],
        ),
        (
            "nameless-vs-teamlead-typed",
            lambda a, b: [
                {"conversationId": a, "typeName": "pact-backend-coder"},
                {"conversationId": b, "name": "team-lead", "typeName": "pact-backend-coder"},
            ],
        ),
    )
    for m_idx, (m_lbl, m_fn) in enumerate(r60_sym_matrix, start=2):
        for mode_lbl, specs_use in (("single", alice_spec), ("multi", multi_specs)):
            full_lbl = f"r60-{mode_lbl}-{m_lbl}"
            st_m, board_m, _lm, alice_ctx_m, swarm_ctx_m, cfg_m = _setup(full_lbl)
            ma = f"ee600{m_idx:02d}1-1111-4111-8111-00000000000{1 if mode_lbl == 'single' else 2}"
            mb = f"ee600{m_idx:02d}2-1111-4111-8111-00000000000{1 if mode_lbl == 'single' else 2}"
            mc = f"ee600{m_idx:02d}3-1111-4111-8111-000000000002"
            entries = list(m_fn(ma, mb))
            if mode_lbl == "multi":
                entries.append({"conversationId": mc, "name": "swarm-w1"})
            record_spawned_children(
                st_m,
                root_session_id=root_sid,
                child_specs=specs_use,
                result_text=json.dumps(entries),
                project_dir=str(repo),
            )
            roles_m = json.loads(roles_state_path(st_m).read_text(encoding="utf-8"))["sessions"]
            for u_cid in (ma, mb):
                assert roles_m[u_cid]["resolved"] is False, (full_lbl, u_cid)
                assert roles_m[u_cid]["identitySource"] == "unresolved", (full_lbl, u_cid)
                assert not any("PRIVATE-" in m for m in _preinv(cfg_m, u_cid)[0]), (full_lbl, u_cid)
            assert len(board_m.list_messages(alice_ctx_m, unread_only=True)["messages"]) == 1, full_lbl
            if mode_lbl == "multi":
                assert roles_m[mc]["resolved"] is True and roles_m[mc]["agentName"] == "swarm-w1", full_lbl
                assert any(f"PRIVATE-swarm-{full_lbl}" in m for m in _preinv(cfg_m, mc)[0]), full_lbl
                assert board_m.list_messages(swarm_ctx_m, unread_only=True)["messages"] == []

    # (3) NIT-R60-01 (N06): Nameless multi-spec [backend, architect] with c0=(backend) +
    #     conflicted c1=[(name="bob", backend), (auditor)] + c2=(architect) -> c0, c1 unresolved,
    #     c2 resolves & drains arch-1 message cleanly.
    st_n06, board_n06, lead_ctx_n06, alice_ctx_n06, _sw_n06, cfg_n06 = _setup("r60-n06")
    arch_res_n06 = board_n06.add_member(lead_ctx_n06, name="arch-1", agent_type="pact-architect")
    arch_ctx_n06 = {
        "project_dir": str(repo),
        "session_id": root_sid,
        "team": lead_ctx_n06["team"],
        "actor": {"role": "teammate", "name": "arch-1", "token": arch_res_n06["token"]},
    }
    board_n06.send_message(lead_ctx_n06, to="arch-1", message="PRIVATE-arch-r60-n06")
    n06_c0 = "ee600090-1111-4111-8111-000000000001"
    n06_c1 = "ee600090-1111-4111-8111-000000000002"
    n06_c2 = "ee600090-1111-4111-8111-000000000003"
    record_spawned_children(
        st_n06,
        root_session_id=root_sid,
        child_specs=nameless_multi_specs,
        result_text=json.dumps(
            [
                {"conversationId": n06_c0, "typeName": "pact-backend-coder"},
                {"conversationId": n06_c1, "name": "bob", "typeName": "pact-backend-coder"},
                {"conversationId": n06_c1, "typeName": "pact-auditor"},
                {"conversationId": n06_c2, "typeName": "pact-architect"},
            ]
        ),
        project_dir=str(repo),
    )
    roles_n06 = json.loads(roles_state_path(st_n06).read_text(encoding="utf-8"))["sessions"]
    for u_cid in (n06_c0, n06_c1):
        assert roles_n06[u_cid]["resolved"] is False, u_cid
        assert roles_n06[u_cid]["identitySource"] == "unresolved", u_cid
        assert not any("PRIVATE-" in m for m in _preinv(cfg_n06, u_cid)[0]), u_cid
    assert len(board_n06.list_messages(alice_ctx_n06, unread_only=True)["messages"]) == 1
    assert roles_n06[n06_c2]["resolved"] is True
    assert roles_n06[n06_c2]["agentType"] == "pact-architect"
    assert roles_n06[n06_c2]["agentName"] is None
    assert any("PRIVATE-arch-r60-n06" in m for m in _preinv(cfg_n06, n06_c2)[0])
    assert board_n06.list_messages(arch_ctx_n06, unread_only=True)["messages"] == []

    # ── 2. R52-C-B2 / R52-A-S2: ALL 5 paths (a)-(e) ──
    st_b2, board_b2, lead_ctx_b2, alice_ctx_b2, swarm_ctx_b2, cfg_b2 = _setup("b2-all")
    rpath_b2 = roles_state_path(st_b2)
    # Seed roles file so we can inject tampered on-disk entries cleanly
    claim_lead_role(st_b2, session_id=root_sid, project_dir=str(repo))

    for idx, tok in enumerate(lead_tokens, start=1):
        # Path (a): Gate 2.3 blocks ALL lead-impersonating agent_type values unconditionally
        err_g23 = io.StringIO()
        s_g23, a_g23 = bridge_mod._drain_board_messages(
            st_b2,
            project_dir=str(repo),
            board_session_id=root_sid,
            role="teammate",
            agent_type=tok,
            agent_name="swarm-w1",
            agent_name_source="explicit",
            resolved=True,
            identity_source="post_tool_use",
            stderr=err_g23,
        )
        assert s_g23 == [] and a_g23 is None and err_g23.getvalue() == "", tok

        # Path (b): _spec_type_name_and_source lead TypeName + swarm-w1 -> explicit_blocked & unresolved
        assert bridge_mod._spec_type_name_and_source({"TypeName": tok, "Name": "swarm-w1"}) == (
            None,
            None,
            "explicit_blocked",
        ), tok
        c_spec_lt = f"cc5200{idx:02d}-2222-4222-8222-000000000001"
        record_spawned_children(
            st_b2,
            root_session_id=root_sid,
            child_specs=[{"TypeName": tok, "Name": "swarm-w1"}],
            result_text=json.dumps({"conversationId": c_spec_lt}),
            project_dir=str(repo),
        )
        roles_now = json.loads(rpath_b2.read_text(encoding="utf-8"))["sessions"]
        assert roles_now[c_spec_lt]["agentName"] is None, tok
        assert roles_now[c_spec_lt]["agentNameSource"] == "explicit_blocked", tok
        assert roles_now[c_spec_lt]["resolved"] is False, tok
        assert not any("PRIVATE-" in m for m in _preinv(cfg_b2, c_spec_lt)[0]), tok

        # Path (b) tampered on-disk agentType + Path (d) tampered on-disk agentName w/ agentNameSource="role"
        c_tamp_type = f"cc5200{idx:02d}-2222-4222-8222-000000000002"
        c_tamp_role = f"cc5200{idx:02d}-2222-4222-8222-000000000003"
        doc_t = json.loads(rpath_b2.read_text(encoding="utf-8"))
        doc_t["sessions"][c_tamp_type] = {
            "role": "teammate",
            "agentType": tok,
            "agentName": "swarm-w1",
            "agentNameSource": "explicit",
            "identitySource": "post_tool_use",
            "rootSessionId": root_sid,
            "rootRoleKey": root_sid,
            "leadSessionId": root_sid,
            "projectDir": str(repo),
            "pinnedAt": 1000.0,
            "updatedAt": 1000.0,
            "resolved": True,
            "bootstrappedSessionInit": False,
        }
        doc_t["sessions"][c_tamp_role] = {
            "role": "teammate",
            "agentType": "pact-backend-coder",
            "agentName": tok,
            "agentNameSource": "role",
            "identitySource": "post_tool_use",
            "rootSessionId": root_sid,
            "rootRoleKey": root_sid,
            "leadSessionId": root_sid,
            "projectDir": str(repo),
            "pinnedAt": 1000.0,
            "updatedAt": 1000.0,
            "resolved": True,
            "bootstrappedSessionInit": False,
        }
        rpath_b2.write_text(json.dumps(doc_t, indent=2) + "\n", encoding="utf-8")
        for cid_t in (c_tamp_type, c_tamp_role):
            for rc_opt in (root_sid, None):
                t_msgs, _, _ = _preinv(cfg_b2, cid_t, root_conv=rc_opt)
                assert not any("PRIVATE-" in m for m in t_msgs), (tok, cid_t, rc_opt, t_msgs)
        # Case T2a MUST NOT preserve tampered c_tamp_type on subsequent unresolved PostToolUse!
        record_spawned_children(
            st_b2,
            root_session_id=root_sid,
            child_specs=[],
            result_text=json.dumps({"conversationId": c_tamp_type}),
            project_dir=str(repo),
        )
        roles_after_t2 = json.loads(rpath_b2.read_text(encoding="utf-8"))["sessions"]
        assert roles_after_t2[c_tamp_type]["resolved"] is False, tok
        assert roles_after_t2[c_tamp_type]["agentName"] is None, tok

        # Path (c): Multi-spec result {"name": tok, "typeName": "pact-backend-coder"} fails closed
        c_ms_name = f"cc5200{idx:02d}-2222-4222-8222-000000000004"
        record_spawned_children(
            st_b2,
            root_session_id=root_sid,
            child_specs=[
                {"TypeName": "pact-backend-coder"},
                {"TypeName": "pact-auditor", "Name": "auditor"},
            ],
            result_text=json.dumps(
                [{"conversationId": c_ms_name, "name": tok, "typeName": "pact-backend-coder"}]
            ),
            project_dir=str(repo),
        )
        assert not any("PRIVATE-" in m for m in _preinv(cfg_b2, c_ms_name)[0]), tok

        # Path (e): Explicit Name="orchestrator"/lead token tags explicit_blocked (both with & without TypeName)
        c_exp_t = f"cc5200{idx:02d}-2222-4222-8222-000000000005"
        c_exp_nt = f"cc5200{idx:02d}-2222-4222-8222-000000000006"
        record_spawned_children(
            st_b2,
            root_session_id=root_sid,
            child_specs=[{"TypeName": "pact-backend-coder", "Name": tok}],
            result_text=json.dumps({"conversationId": c_exp_t}),
            project_dir=str(repo),
        )
        record_spawned_children(
            st_b2,
            root_session_id=root_sid,
            child_specs=[{"Name": tok}],
            result_text=json.dumps({"conversationId": c_exp_nt}),
            project_dir=str(repo),
        )
        roles_exp = json.loads(rpath_b2.read_text(encoding="utf-8"))["sessions"]
        for c_e in (c_exp_t, c_exp_nt):
            assert roles_exp[c_e]["agentName"] is None, (tok, c_e)
            assert roles_exp[c_e]["agentNameSource"] == "explicit_blocked", (tok, c_e)
            assert not any("PRIVATE-" in m for m in _preinv(cfg_b2, c_e)[0]), (tok, c_e)

    assert len(board_b2.list_messages(alice_ctx_b2, unread_only=True)["messages"]) == 1
    assert len(board_b2.list_messages(swarm_ctx_b2, unread_only=True)["messages"]) == 1

    # ── 3. R52-C-B3: record_team_member & _mirror_spawned_member refuse lead names & sanitize lead types ──
    st_mir = tmp_path / "st-r52-mirror"
    tm_mir = team_name_for_session(root_sid)
    for bad_name in ("pact_orchestrator", "orchestrator", "lead", "team-lead", "PACT:pact-orchestrator"):
        assert (
            record_team_member(
                st_mir,
                team_name=tm_mir,
                session_id=root_sid,
                cwd=str(repo),
                name=bad_name,
                agent_type="pact-backend-coder",
            )
            is None
        ), bad_name
        ev_bad_name = adapter.normalize(
            _base_frame(
                "PostToolUse",
                conversationId=root_sid,
                rootConversationId=root_sid,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": f"t-mir-name-{bad_name}",
                    "name": "invoke_subagent",
                    "args": {"TypeName": "pact-backend-coder", "Name": bad_name, "Prompt": "work"},
                },
                result='{"conversationId": "dd520001-1111-4111-8111-000000000001"}',
            ),
            default_role="lead",
        )
        bridge_mod._mirror_spawned_member(st_mir, ev_bad_name)
        ev_unnamed_lead = adapter.normalize(
            _base_frame(
                "PostToolUse",
                conversationId=root_sid,
                rootConversationId=root_sid,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": f"t-mir-type-{bad_name}",
                    "name": "invoke_subagent",
                    "args": {"TypeName": bad_name, "Prompt": "work"},
                },
                result='{"conversationId": "dd520002-1111-4111-8111-000000000002"}',
            ),
            default_role="lead",
        )
        bridge_mod._mirror_spawned_member(st_mir, ev_unnamed_lead)
    assert not (st_mir / "teams" / tm_mir / "config.json").exists()

    # Safe explicit Name + lead TypeName still records sanitized TEAMMATE_FALLBACK_AGENT_TYPE
    for idx, bad_type in enumerate(("orchestrator", "team-lead", "lead", "pact_orchestrator"), start=1):
        rec_safe = record_team_member(
            st_mir,
            team_name=tm_mir,
            session_id=root_sid,
            cwd=str(repo),
            name=f"safe-worker-{idx}",
            agent_type=bad_type,
        )
        assert rec_safe is not None
        mem_entry = next(m for m in rec_safe["members"] if m["name"] == f"safe-worker-{idx}")
        assert mem_entry["agentType"] == TEAMMATE_FALLBACK_AGENT_TYPE, bad_type

    # ── 4. R52-C-S2: role="unknown" NEVER promotes to lead & strips lead agentType/agentName ──
    u_cid = "ee520001-1111-4111-8111-000000000001"
    for bad_t, bad_n in (
        ("pact-orchestrator", "team-lead"),
        ("PACT:pact-orchestrator", "pact_orchestrator"),
        ("orchestrator", "lead"),
        ("team-lead", "PACT:orchestrator"),
    ):
        ev_u = adapter.normalize(
            _base_frame(
                "PreInvocation",
                conversationId=u_cid,
                lastUserInput="hi",
                role="unknown",
                agentType=bad_t,
                agentName=bad_n,
            ),
            default_role="lead",
        )
        leg_u = json.loads(adapter.legacy_stdin(ev_u).data.decode("utf-8"))
        assert ev_u.actor.role == "unknown", (bad_t, bad_n, ev_u.actor)
        assert ev_u.actor.type is None and ev_u.actor.name is None, (bad_t, bad_n, ev_u.actor)
        assert "agent_type" not in leg_u and "agent_name" not in leg_u, (bad_t, bad_n, leg_u)

        _mu, evs_bu, leg_bu = _preinv(
            cfg_b2,
            u_cid,
            root_conv=None,
            role="unknown",
            agentType=bad_t,
            agentName=bad_n,
        )
        assert len(evs_bu) == 1 and evs_bu[0].actor.role == "unknown", (bad_t, bad_n, evs_bu)
        assert evs_bu[0].actor.type is None and evs_bu[0].actor.name is None, (bad_t, bad_n, evs_bu)
        assert "agent_type" not in leg_bu[0] and "agent_name" not in leg_bu[0], (bad_t, bad_n, leg_bu)

    # MIN-R53-01: kill reverting explicit_role == "unknown" precedence over is_lead_agent_type
    # (a) SessionStart with role="unknown", agentType="pact-orchestrator" stays quiet {} & NEVER pins lead
    err_u_ss = io.StringIO()
    ss_u_out = handle_hook_payload(
        _base_frame(
            "SessionStart",
            conversationId=u_cid,
            cwd=str(repo),
            workspacePaths=[str(repo)],
            role="unknown",
            agentType="pact-orchestrator",
            agentName="team-lead",
        ),
        cfg_b2,
        evaluator=lambda _ev: [],
        stderr=err_u_ss,
    )
    assert ss_u_out == {} and err_u_ss.getvalue() == "", (ss_u_out, err_u_ss.getvalue())
    roles_after_u_ss = json.loads(rpath_b2.read_text(encoding="utf-8"))["sessions"]
    assert u_cid not in roles_after_u_ss, roles_after_u_ss.get(u_cid)

    # (b) PreInvocation for root_sid with role="unknown", agentType="pact-orchestrator" NEVER drains team-lead inbox
    board_b2.send_message(alice_ctx_b2, to="team-lead", message="PRIVATE-lead-r53-min01")
    u_lead_msgs, u_lead_evs, _u_lead_leg = _preinv(
        cfg_b2,
        root_sid,
        root_conv=None,
        role="unknown",
        agentType="pact-orchestrator",
    )
    assert len(u_lead_evs) == 1 and u_lead_evs[0].actor.role == "unknown"
    assert not any("PRIVATE-lead-r53-min01" in m for m in u_lead_msgs), u_lead_msgs
    assert len(board_b2.list_messages(lead_ctx_b2, unread_only=True)["messages"]) == 1

    # ── 5. R52-B1: _resolve_state_root & live enforced PreToolUse deny under bad HOME + ~// containment ──
    evil_home = tmp_path / "evil-space-home"
    evil_home.mkdir()
    cfg_no_st = BridgeConfig(
        mode="enforce",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=None,
        python=sys.executable,
        warm_worker=False,
    )
    cfg_no_st_file = tmp_path / "enforce-no-st.json"
    cfg_no_st_file.write_text(
        json.dumps(
            {
                "mode": "enforce",
                "enforceGates": ["git_commit_check"],
                "defaultRole": "unknown",
                "pluginRoot": str(plugin_root()),
                "warmWorker": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    for bad_home in ("", "   ", f" {evil_home}", "relative-home"):
        with monkeypatch.context() as mp:
            mp.delenv("PACT_HOME", raising=False)
            mp.setenv("HOME", bad_home)
            with pytest.raises(UnsafeStatePathError):
                bridge_mod._resolve_state_root(cfg_no_st)
            cli_out = io.StringIO()
            cli_err = io.StringIO()
            rc = bridge_mod.run_cli_hook(
                ["--event", "PreToolUse", "--config", str(cfg_no_st_file)],
                stdin=io.StringIO(
                    json.dumps(
                        _base_frame(
                            "PreToolUse",
                            conversationId=root_sid,
                            cwd=str(repo),
                            toolCall={"id": "t-r52-b1", "name": "run_command", "args": {"CommandLine": "echo hi"}},
                        )
                    )
                ),
                stdout=cli_out,
                stderr=cli_err,
            )
            assert rc == 0
            resp = json.loads(cli_out.getvalue())
            assert resp["decision"] == "deny", (bad_home, resp)
            assert ag_mod._home_roots() == (None, None), bad_home
            assert ag_mod._trusted_roots(["~/repo"]) == (set(), ()), bad_home
            with pytest.raises(ag_mod.ClaudeMdSimulationError, match="unexpandable home path"):
                ag_mod._resolve_simulation_target("~/bad/CLAUDE.md", str(repo))
    assert not (evil_home / ".pact").exists()
    assert not Path("/.pact").exists()

    # ~//<abs> containment strictly inside $HOME + R53-C-S2 simulation path resolution hardening
    good_home = tmp_path / "good-home-r52"
    good_home.mkdir()
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(good_home))
        assert bridge_mod._expand_path_strict("~//tmp/escape", label="state_root") == (
            good_home / "tmp" / "escape"
        )
        assert ag_mod._resolve_simulation_target("~//etc/CLAUDE.md", str(repo)) == (
            good_home / "etc" / "CLAUDE.md"
        )
        # (a) R53-C-S2: leading whitespace " ~/CLAUDE.md" resolves ~/CLAUDE.md and reads existing 25 pins
        home_claude = good_home / "CLAUDE.md"
        existing_25 = "".join(f"- pin-{i:02d}\n" for i in range(1, 26))
        home_claude.write_text(existing_25, encoding="utf-8")
        assert ag_mod._resolve_simulation_target(" ~/CLAUDE.md", str(repo)) == home_claude
        evs_ws = adapter.normalize_events(
            _base_frame(
                "PreToolUse",
                conversationId=root_sid,
                cwd=str(repo),
                workspacePaths=[str(repo)],
                toolCall={
                    "id": "t-r53-ws-home",
                    "name": "write_file",
                    "args": {
                        "Path": " ~/CLAUDE.md",
                        "Content": "- pin-26\n",
                        "Append": True,
                    },
                },
            ),
            simulate_claude_md=True,
        )
        assert len(evs_ws) == 1 and evs_ws[0].tool is not None
        assert evs_ws[0].tool.input["content"] == existing_25 + "- pin-26\n"

    # (b) & (c) R53-C-S2: unexpandable ~ prefixes (with decoy ./~/CLAUDE.md in CWD) & embedded NUL bytes
    decoy_cwd = tmp_path / "decoy-cwd-r53"
    (decoy_cwd / "~").mkdir(parents=True)
    (decoy_cwd / "~" / "CLAUDE.md").write_text("# decoy\n", encoding="utf-8")
    st_s2 = tmp_path / "st-r53-s2"
    cfg_shadow_pin = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check",),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=st_s2,
        python=sys.executable,
        warm_worker=False,
    )
    cfg_enforce_pin = BridgeConfig(
        mode="shadow",
        enforce_gates=("git_commit_check", "pin_caps_gate"),
        default_role="unknown",
        plugin_root=plugin_root(),
        state_root=st_s2,
        python=sys.executable,
        warm_worker=False,
    )
    for env_home_val, bad_path in (
        (str(good_home), "~nosuchuser_r53/CLAUDE.md"),
        ("", "~/CLAUDE.md"),
        (str(good_home), "/ws/bad\x00/CLAUDE.md"),
    ):
        with monkeypatch.context() as mp:
            mp.chdir(decoy_cwd)
            mp.setenv("HOME", env_home_val)
            with pytest.raises(ag_mod.ClaudeMdSimulationError):
                ag_mod._resolve_simulation_target(bad_path, str(repo))
            assert (
                ag_mod._read_regular_file_for_simulation(bad_path, base_dir=str(repo), strict=False)
                is None
            )
            frame_s2 = _base_frame(
                "PreToolUse",
                conversationId=root_sid,
                cwd=str(decoy_cwd),
                workspacePaths=[str(decoy_cwd)],
                toolCall={
                    "id": "t-r53-s2",
                    "name": "write_file",
                    "args": {"Path": bad_path, "Content": "- new pin\n", "Append": True},
                },
            )
            err_enf = io.StringIO()
            out_enf = handle_hook_payload(frame_s2, cfg_enforce_pin, evaluator=lambda _ev: [], stderr=err_enf)
            assert out_enf["decision"] == "deny", (env_home_val, bad_path, out_enf)
            err_sh = io.StringIO()
            out_sh = handle_hook_payload(frame_s2, cfg_shadow_pin, evaluator=lambda _ev: [], stderr=err_sh)
            assert out_sh["decision"] == "allow", (env_home_val, bad_path, out_sh)
    # extra_base_dirs NUL check (non-strict returns None; strict raises ClaudeMdSimulationError)
    assert (
        ag_mod._read_regular_file_for_simulation(
            "CLAUDE.md", base_dir=str(repo), extra_base_dirs=["/ws/bad\x00"], strict=False
        )
        is None
    )
    with pytest.raises(ag_mod.ClaudeMdSimulationError, match="NUL byte"):
        ag_mod._read_regular_file_for_simulation(
            "CLAUDE.md", base_dir=str(repo), extra_base_dirs=["/ws/bad\x00"], strict=True
        )

    # NIT-R54-01 (G05a & G05b): base_dir NUL & tilde handling in _resolve_simulation_target / _read_regular_file_for_simulation
    with pytest.raises(ag_mod.ClaudeMdSimulationError, match="NUL byte"):
        ag_mod._resolve_simulation_target("CLAUDE.md", "/ws/bad\x00")
    assert (
        ag_mod._read_regular_file_for_simulation("CLAUDE.md", base_dir="/ws/bad\x00", strict=False)
        is None
    )
    with pytest.raises(ag_mod.ClaudeMdSimulationError, match="NUL byte"):
        ag_mod._read_regular_file_for_simulation("CLAUDE.md", base_dir="/ws/bad\x00", strict=True)

    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(good_home))
        assert ag_mod._resolve_simulation_target("CLAUDE.md", "~/repo") == (
            good_home / "repo" / "CLAUDE.md"
        )
        assert ag_mod._resolve_simulation_target("CLAUDE.md", " ~/repo") == (
            good_home / "repo" / "CLAUDE.md"
        )
        with pytest.raises(ag_mod.ClaudeMdSimulationError, match="unexpandable base_dir path"):
            ag_mod._resolve_simulation_target("CLAUDE.md", "~nosuchuser_r54/repo")
        assert (
            ag_mod._read_regular_file_for_simulation(
                "CLAUDE.md", base_dir="~nosuchuser_r54/repo", strict=False
            )
            is None
        )
        with pytest.raises(ag_mod.ClaudeMdSimulationError, match="unexpandable base_dir path"):
            ag_mod._read_regular_file_for_simulation(
                "CLAUDE.md", base_dir="~nosuchuser_r54/repo", strict=True
            )
    with monkeypatch.context() as mp:
        mp.setenv("HOME", "")
        with pytest.raises(ag_mod.ClaudeMdSimulationError, match="unexpandable base_dir path"):
            ag_mod._resolve_simulation_target("CLAUDE.md", "~/repo")

    for bad_base_dir in ("/ws/bad\x00", "~nosuchuser_r54/repo"):
        frame_bd = _base_frame(
            "PreToolUse",
            conversationId=root_sid,
            cwd=bad_base_dir,
            toolCall={
                "id": "t-r54-base-dir",
                "name": "write_file",
                "args": {"Path": "CLAUDE.md", "Content": "- new pin\n", "Append": True},
            },
        )
        frame_bd.pop("workspacePaths", None)
        err_bd_enf = io.StringIO()
        out_bd_enf = handle_hook_payload(
            frame_bd, cfg_enforce_pin, evaluator=lambda _ev: [], stderr=err_bd_enf
        )
        assert out_bd_enf["decision"] == "deny", (bad_base_dir, out_bd_enf)
        err_bd_sh = io.StringIO()
        out_bd_sh = handle_hook_payload(
            frame_bd, cfg_shadow_pin, evaluator=lambda _ev: [], stderr=err_bd_sh
        )
        assert out_bd_sh["decision"] == "allow", (bad_base_dir, out_bd_sh)

    # R55-C-S2 (bridge): explicit env= overrides ambient HOME (both wrong_home and empty "")
    wrong_home = tmp_path / "wrong-home-r55"
    wrong_home.mkdir()
    r55_cfg_dir = good_home / "my-cfg"
    r55_cfg_dir.mkdir(parents=True, exist_ok=True)
    r55_cfg_file = r55_cfg_dir / "pact-config.json"
    r55_doc = {
        "mode": "shadow",
        "enforceGates": ["git_commit_check"],
        "defaultRole": "unknown",
        "stateRoot": "~/my-state",
        "pluginRoot": "~/my-plugin",
        "warmSocket": "~/my-sock",
        "warmWorker": False,
    }
    r55_cfg_file.write_text(json.dumps(r55_doc) + "\n", encoding="utf-8")
    explicit_env = {"HOME": str(good_home)}
    # NIT-R56-01 (J09): trailing-space tilde path + trailing-space symlink inside good_home
    # ensure pre-strip L439 `expand_tilde_path_strict(raw_text, env=env)` executes and is
    # non-vacuously verified under BOTH ambient HOME=wrong_home and HOME="".
    r56_real_state = good_home / "real-state-r56"
    r56_real_state.mkdir(exist_ok=True)
    r56_sym_state = good_home / "sym-state-r56 "
    if not r56_sym_state.is_symlink():
        r56_sym_state.symlink_to(r56_real_state)

    for ambient_home in (str(wrong_home), ""):
        with monkeypatch.context() as mp:
            mp.setenv("HOME", ambient_home)
            assert bridge_mod._optional_path(
                "~/my-state", "state_root", require_absolute=True, env=explicit_env
            ) == good_home / "my-state"
            assert bridge_mod._optional_path(
                "~/my-state ",
                "state_root",
                reject_symlink=True,
                require_absolute=True,
                env=explicit_env,
            ) == good_home / "my-state"
            with pytest.raises(ValueError, match="symlink"):
                bridge_mod._optional_path(
                    "~/sym-state-r56 ",
                    "state_root",
                    reject_symlink=True,
                    require_absolute=True,
                    env=explicit_env,
                )

            parsed_cfg = bridge_mod.parse_bridge_config(
                r55_doc, config_dir=Path("~/my-cfg"), env=explicit_env
            )
            assert parsed_cfg.state_root == good_home / "my-state", ambient_home
            assert parsed_cfg.plugin_root == good_home / "my-plugin", ambient_home
            assert parsed_cfg.warm_socket == good_home / "my-sock", ambient_home
            assert parsed_cfg.config_dir == good_home / "my-cfg", ambient_home

            loaded_cfg = load_bridge_config("~/my-cfg/pact-config.json", env=explicit_env)
            assert loaded_cfg.state_root == good_home / "my-state", ambient_home
            assert loaded_cfg.plugin_root == good_home / "my-plugin", ambient_home
            assert loaded_cfg.warm_socket == good_home / "my-sock", ambient_home
            assert loaded_cfg.config_dir == r55_cfg_dir.resolve(), ambient_home

    assert list(wrong_home.iterdir()) == []
