"""W-ABI-2: the published frame and environment contracts are complete.

For the same neutral pact.event.v1, the spec-only host synthesises byte-equal
stdin and an equal child environment to the DSH adapter. The Claude Code
adapter is pinned to the same environment contract, including for a frame whose
raw fields differ from the normalised event.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.adapters.dsh import DshAdapter
from pact_harness.runtime.env import build_hook_env
from spec_only_host import SpecOnlyAdapter

from abi_fixtures import NEUTRAL_EVENTS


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


@pytest.mark.parametrize("kind,event", NEUTRAL_EVENTS, ids=[kind for kind, _ in NEUTRAL_EVENTS])
def test_env_maps_match_for_every_adapter(kind, event, tmp_path: Path) -> None:
    ctx = context(tmp_path)
    expected = expected_env(ctx, event)
    for adapter in (SpecOnlyAdapter(), DshAdapter(), ClaudeCodeAdapter()):
        produced = adapter.hook_env(event, ctx)
        assert dict(produced.values) == expected
        assert produced.suppressed == ("CLAUDE_ENV_FILE", "CLAUDE_CODE_TASK_LIST_ID")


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
