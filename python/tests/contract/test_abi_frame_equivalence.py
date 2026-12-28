"""W-ABI-2: the published frame and environment contracts are complete.

For the same neutral pact.event.v1, the spec-only host synthesises byte-equal
stdin and an equal child environment to the DSH adapter. The Claude Code
adapter is pinned to the same environment contract, including for a frame whose
raw fields differ from the normalised event. Kimi is pinned to the same frame
bytes and environment for every event kind its host bridge can emit.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.antigravity import AntigravityAdapter
from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.adapters.kimi_code import KimiCodeAdapter
from pact_harness.contract import ToolRef
from pact_harness.runtime.env import build_hook_env
from spec_only_host import SpecOnlyAdapter

from abi_fixtures import KIMI_EVENTS, NEUTRAL_EVENTS, kimi_agent_resume_event, kimi_event


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


def context(tmp_path: Path) -> AdapterContext:
    return AdapterContext(
        plugin_root=plugin_root(),
        state_root=tmp_path / "state",
        python=sys.executable,
        harness_pid=4242,
        base_env={"HOME": str(tmp_path / "home"), "PATH": os.environ.get("PATH", ""), "KEEP": "yes"},
    )


def expected_env(ctx: AdapterContext, event) -> dict[str, str]:
    return dict(
        build_hook_env(
            state_root=ctx.state_root,
            plugin_root=ctx.plugin_root,
            session_id=event.session.id,
            project_dir=event.session.project_dir or event.session.cwd,
            harness_pid=ctx.harness_pid,
            base_env=ctx.base_env,
        ).values
    )


@pytest.mark.parametrize("kind,event", NEUTRAL_EVENTS, ids=[kind for kind, _ in NEUTRAL_EVENTS])
def test_frame_bytes_match_the_dsh_adapter(kind, event) -> None:
    spec_frame = SpecOnlyAdapter().legacy_stdin(event)
    dsh_frame = DshAdapter().legacy_stdin(event)
    assert spec_frame.data == dsh_frame.data
    assert spec_frame.data[:1] == b"{" and b": " not in spec_frame.data
    decoded = json.loads(spec_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"]
    assert all(value is not None for value in decoded.values())


@pytest.mark.parametrize("kind,event", NEUTRAL_EVENTS, ids=[kind for kind, _ in NEUTRAL_EVENTS])
def test_antigravity_frame_bytes_match_the_dsh_adapter(kind, event) -> None:
    antigravity_frame = AntigravityAdapter().legacy_stdin(event)
    dsh_frame = DshAdapter().legacy_stdin(event)
    assert antigravity_frame.data == dsh_frame.data
    assert antigravity_frame.data[:1] == b"{" and b": " not in antigravity_frame.data
    decoded = json.loads(antigravity_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"]
    assert all(value is not None for value in decoded.values())


@pytest.mark.parametrize(
    "error,expected_interrupt",
    [
        ({"message": "command failed"}, True),
        ({"message": "command failed", "is_interrupt": "yes"}, True),
        ({"message": "command failed", "is_interrupt": 1}, True),
        ({"message": "command failed", "is_interrupt": None}, True),
        ({"message": "command failed", "is_interrupt": True}, True),
        ({"message": "command failed", "is_interrupt": False}, False),
    ],
    ids=["missing", "string", "integer", "null", "known-true", "known-false"],
)
def test_failure_interrupt_flag_is_fail_closed_and_matches_the_spec_host(
    error, expected_interrupt
) -> None:
    base = dict(NEUTRAL_EVENTS)["tool.fail"]
    assert base.tool is not None
    event = replace(base, tool=replace(base.tool, error=error))

    spec_frame = SpecOnlyAdapter().legacy_stdin(event)
    dsh_frame = DshAdapter().legacy_stdin(event)

    assert spec_frame.data == dsh_frame.data
    decoded = json.loads(spec_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"] == "PostToolUseFailure"
    assert decoded["error"] == "command failed"
    assert type(decoded["error"]) is str
    assert decoded["is_interrupt"] is expected_interrupt
    # Only the boundary serialisation narrows the neutral mapping.
    assert event.tool.error == error


_KIMI_FAILURE_CASES = [
    pytest.param({"message": "command failed"}, "command failed", True, id="missing-flag"),
    pytest.param(
        {"message": "command failed", "is_interrupt": True}, "command failed", True, id="true-flag"
    ),
    pytest.param(
        {"message": "command failed", "is_interrupt": False}, "command failed", False, id="false-flag"
    ),
    pytest.param(
        {"message": "command failed", "is_interrupt": "yes"}, "command failed", True, id="string-flag"
    ),
    pytest.param(
        {"message": "command failed", "is_interrupt": 1}, "command failed", True, id="one-flag"
    ),
    pytest.param(
        {"message": "command failed", "is_interrupt": 0}, "command failed", True, id="zero-flag"
    ),
    pytest.param(
        {"message": "command failed", "is_interrupt": None}, "command failed", True, id="null-flag"
    ),
    pytest.param(
        {"message": "", "is_interrupt": False}, "", False, id="blank-string-message"
    ),
    pytest.param(
        {"message": " \t\n", "is_interrupt": False}, " \t\n", False, id="whitespace-string-message"
    ),
    pytest.param(
        {"message": "boom", "is_interrupt": False, "code": "X", "exit_code": 7},
        "boom",
        False,
        id="extra-metadata-not-leaked",
    ),
    pytest.param({}, None, None, id="missing-message"),
    pytest.param({"is_interrupt": False}, None, None, id="flag-without-message"),
    pytest.param({"message": None, "is_interrupt": False}, None, None, id="null-message"),
    pytest.param({"message": 123, "is_interrupt": False}, None, None, id="integer-message"),
    pytest.param({"message": True, "is_interrupt": False}, None, None, id="boolean-message"),
    pytest.param({"message": ["not", "a", "string"]}, None, None, id="list-message"),
    pytest.param({"message": {"nested": "object"}}, None, None, id="object-message"),
]


@pytest.mark.parametrize(("error", "expected_error", "expected_interrupt"), _KIMI_FAILURE_CASES)
def test_kimi_failure_projection_matches_the_dsh_fail_closed_contract(
    error, expected_error, expected_interrupt
) -> None:
    base = kimi_event("tool.fail")
    assert base.tool is not None
    event = replace(base, tool=replace(base.tool, error=error))

    normalized = KimiCodeAdapter().normalize(event.to_dict())
    kimi_frame = KimiCodeAdapter().legacy_stdin(normalized)
    dsh_frame = DshAdapter().legacy_stdin(event)

    assert kimi_frame.data == dsh_frame.data
    decoded = json.loads(kimi_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"] == "PostToolUseFailure"
    if expected_error is None:
        assert not ({"error", "is_interrupt"} & set(decoded))
    else:
        assert decoded["error"] == expected_error
        assert type(decoded["error"]) is str
        assert decoded["is_interrupt"] is expected_interrupt
    # The canonical event retains the original mapping untouched.
    assert event.tool.error == error


@pytest.mark.parametrize(
    "error",
    ["command failed", 7, True, ["failed"], {"boom": 1}.keys()],
    ids=["string", "integer", "boolean", "list", "mapping-view"],
)
def test_kimi_nonmapping_error_is_omitted_like_dsh(error) -> None:
    event = kimi_event("tool.fail")
    assert event.tool is not None
    # ToolRef rejects this shape at the contract boundary; bypass validation
    # only to pin the adapters' defensive projection for a malformed event.
    object.__setattr__(event.tool, "error", error)

    kimi_frame = KimiCodeAdapter().legacy_stdin(event)
    dsh_frame = DshAdapter().legacy_stdin(event)

    assert kimi_frame.data == dsh_frame.data
    decoded = json.loads(kimi_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"] == "PostToolUseFailure"
    assert not ({"error", "is_interrupt"} & set(decoded))


@pytest.mark.parametrize(("error", "expected_error", "expected_interrupt"), _KIMI_FAILURE_CASES)
def test_antigravity_failure_projection_matches_the_dsh_fail_closed_contract(
    error, expected_error, expected_interrupt
) -> None:
    base = dict(NEUTRAL_EVENTS)["tool.fail"]
    assert base.tool is not None
    event = replace(base, tool=replace(base.tool, error=error))

    normalized = AntigravityAdapter().normalize(event.to_dict())
    antigravity_frame = AntigravityAdapter().legacy_stdin(normalized)
    dsh_frame = DshAdapter().legacy_stdin(event)

    assert antigravity_frame.data == dsh_frame.data
    decoded = json.loads(antigravity_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"] == "PostToolUseFailure"
    if expected_error is None:
        assert not ({"error", "is_interrupt"} & set(decoded))
    else:
        assert decoded["error"] == expected_error
        assert type(decoded["error"]) is str
        assert decoded["is_interrupt"] is expected_interrupt
    # The canonical event retains the original mapping untouched.
    assert event.tool.error == error


@pytest.mark.parametrize(
    "error",
    ["command failed", 7, True, ["failed"], {"boom": 1}.keys()],
    ids=["string", "integer", "boolean", "list", "mapping-view"],
)
def test_antigravity_nonmapping_error_is_omitted_like_dsh(error) -> None:
    base = dict(NEUTRAL_EVENTS)["tool.fail"]
    assert base.tool is not None
    event = replace(base, tool=replace(base.tool, error={"message": "placeholder"}))
    # ToolRef rejects this shape at the contract boundary; bypass validation
    # only to pin the adapters' defensive projection for a malformed event.
    object.__setattr__(event.tool, "error", error)

    antigravity_frame = AntigravityAdapter().legacy_stdin(event)
    dsh_frame = DshAdapter().legacy_stdin(event)

    assert antigravity_frame.data == dsh_frame.data
    decoded = json.loads(antigravity_frame.data.decode("utf-8"))
    assert decoded["hook_event_name"] == "PostToolUseFailure"
    assert not ({"error", "is_interrupt"} & set(decoded))


@pytest.mark.parametrize("kind,event", NEUTRAL_EVENTS, ids=[kind for kind, _ in NEUTRAL_EVENTS])
def test_env_maps_match_for_every_adapter(kind, event, tmp_path: Path) -> None:
    ctx = context(tmp_path)
    expected = expected_env(ctx, event)
    for adapter in (
        SpecOnlyAdapter(),
        DshAdapter(),
        AntigravityAdapter(),
        ClaudeCodeAdapter(),
        KimiCodeAdapter(),
    ):
        produced = adapter.hook_env(event, ctx)
        assert dict(produced.values) == expected
        assert produced.suppressed == ("CLAUDE_ENV_FILE", "CLAUDE_CODE_TASK_LIST_ID")


@pytest.mark.parametrize("kind,event", KIMI_EVENTS, ids=[kind for kind, _ in KIMI_EVENTS])
def test_kimi_frame_bytes_match_the_neutral_contract_for_every_supported_kind(kind, event) -> None:
    normalized = KimiCodeAdapter().normalize(event.to_dict())
    kimi_frame = KimiCodeAdapter().legacy_stdin(normalized)
    neutral_frame = DshAdapter().legacy_stdin(event)
    assert normalized.raw["future_native_field"] == {"preserved": True}
    assert kimi_frame.data == neutral_frame.data
    assert kimi_frame.source == "kimi-code-synthesized"


@pytest.mark.parametrize("normalized_call_id", [None, "toolu_normalized"], ids=["absent", "present"])
def test_kimi_spawn_frame_bytes_use_only_normalized_call_identity(
    normalized_call_id: str | None,
) -> None:
    event = kimi_event("agent.spawn.pre")
    if normalized_call_id is not None:
        event = replace(
            event,
            payload={**event.payload, "normalized_call_id": normalized_call_id},
        )
    normalized = KimiCodeAdapter().normalize(event.to_dict())
    kimi_frame = KimiCodeAdapter().legacy_stdin(normalized)

    expected_event = event
    if normalized_call_id is not None:
        expected_event = replace(
            event,
            kind="tool.pre",
            tool=ToolRef(
                canonical="Agent",
                native="Agent",
                input={
                    key: event.payload[key]
                    for key in (
                        "subagent_type",
                        "name",
                        "prompt",
                        "description",
                        "run_in_background",
                    )
                },
                call_id=normalized_call_id,
            ),
        )
    neutral_frame = DshAdapter().legacy_stdin(expected_event)

    assert kimi_frame.data == neutral_frame.data
    assert b"raw:spawn/1" not in kimi_frame.data
    decoded = json.loads(kimi_frame.data)
    assert decoded.get("tool_use_id") == normalized_call_id
    assert "tool_call_id" not in decoded
    assert "normalized_call_id" not in decoded


@pytest.mark.parametrize("resume", [None, "agent-0"], ids=["absent", "present"])
def test_kimi_agent_resume_frame_bytes_match_the_ordered_neutral_contract(
    resume: str | None,
) -> None:
    event = kimi_agent_resume_event(resume)
    normalized = KimiCodeAdapter().normalize(event.to_dict())
    kimi_frame = KimiCodeAdapter().legacy_stdin(normalized)
    tool_input = {"prompt": "M4-RESUME-SECOND", "description": "Second child"}
    if resume is not None:
        tool_input["resume"] = resume
    expected_event = replace(
        event,
        kind="tool.pre",
        tool=ToolRef(
            canonical="Agent",
            native="Agent",
            input=tool_input,
            call_id="toolu_agent_resume",
        ),
    )
    expected_frame = json.loads(DshAdapter().legacy_stdin(expected_event).data)
    if resume is not None:
        expected_frame["resume"] = resume
    expected_data = json.dumps(
        expected_frame, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")

    assert kimi_frame.data == expected_data
    decoded = json.loads(kimi_frame.data)
    assert list(decoded["tool_input"]) == list(tool_input)
    assert "subagent_type" not in decoded["tool_input"]
    assert decoded.get("resume") == resume
    assert decoded["tool_use_id"] == "toolu_agent_resume"
    assert "tool_call_id" not in decoded
    assert b"call_agent_resume" not in kimi_frame.data


def test_claude_env_uses_the_normalised_event_not_the_raw_frame(tmp_path: Path) -> None:
    # The probe found two divergences before the fix: CLAUDE_CODE_SESSION_ID
    # used the raw (unsanitised) id and CLAUDE_PROJECT_DIR used raw cwd. Both
    # must now match the env the engine always built from the normalised event.
    frame = {
        "hook_event_name": "PreToolUse",
        "session_id": "raw:session/1",
        "cwd": "/tmp/raw-cwd",
        "project_dir": "/tmp/normalized-project",
        "tool_name": "Edit",
        "tool_input": {"file_path": "/tmp/a.py"},
        "agent_type": "pact-orchestrator",
    }
    event = ClaudeCodeAdapter().normalize(frame)
    assert event.session.id == "raw_session_1"
    assert event.session.project_dir == "/tmp/normalized-project"
    expected = expected_env(context(tmp_path), event)
    produced = ClaudeCodeAdapter().hook_env(event, context(tmp_path))
    assert dict(produced.values) == expected
    assert expected["CLAUDE_CODE_SESSION_ID"] == "raw_session_1"
    assert expected["CLAUDE_PROJECT_DIR"] == "/tmp/normalized-project"
    assert expected["CLAUDE_CODE_SESSION_ID"] != "raw:session/1"
    assert expected["CLAUDE_PROJECT_DIR"] != "/tmp/raw-cwd"
