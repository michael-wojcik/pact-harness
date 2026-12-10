"""W-B1: an anchored matcher selects and executes a real registration.

The frame is built through the real adapter, the selection through the real
registry, and the execution through run_event. The pre-fix rule is reproduced as
a local, test-only control so the witness does not depend on a second production
code path.

W-B2 (the real vendored launcher) lands with the v4.9.4 absorb, where it must run
green. It is deliberately not collected here: a default-firing skip in PR A would
falsify the G-64 skip registry (P8_SKIPPED) for a tree in which the gate it
witnesses does not exist yet.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.runtime.abi import run_event
from pact_harness.runtime.registry import HookRegistry

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "anchored-tree"
ANCHORED = "^(Agent|Bash|Write)$"
PLAIN = "Edit|Write"


def frame(tool_name: str, tmp_path: Path) -> dict[str, object]:
    return {
        "session_id": "sess-matcher",
        "cwd": str(tmp_path),
        "hook_event_name": "PreToolUse",
        "tool_name": tool_name,
        "tool_input": {},
        "agent_type": "pact-orchestrator",
        "tool_use_id": "toolu_matcher",
    }


def run_frames(
    registry: HookRegistry, plugin: Path, tmp_path: Path, tool_name: str
) -> tuple[object, ...]:
    adapter = ClaudeCodeAdapter()
    event = adapter.normalize(frame(tool_name, tmp_path))
    context = AdapterContext(
        plugin_root=plugin, state_root=tmp_path / "state", python=sys.executable
    )
    env = adapter.hook_env(event, context)
    return run_event(
        registry,
        "PreToolUse",
        stdin=adapter.legacy_stdin(event).data,
        env=env.values,
        python=sys.executable,
        tool_name=tool_name,
        cwd=str(tmp_path),
    )


def test_anchored_matcher_selects_exactly_its_tokens() -> None:
    registry = HookRegistry.from_plugin_root(FIXTURE_ROOT)
    assert {item.matcher for item in registry.for_event("PreToolUse", tool_name="Agent")} == {
        ANCHORED
    }
    assert {item.matcher for item in registry.for_event("PreToolUse", tool_name="Bash")} == {
        ANCHORED
    }
    assert {item.matcher for item in registry.for_event("PreToolUse", tool_name="Write")} == {
        ANCHORED,
        PLAIN,
    }
    assert {item.matcher for item in registry.for_event("PreToolUse", tool_name="Edit")} == {
        PLAIN
    }


def test_the_pre_fix_rule_would_have_missed_agent_and_write() -> None:
    def pre_fix(matcher: str, tool_name: str) -> bool:
        return tool_name in matcher.split("|")

    assert pre_fix(ANCHORED, "Bash")
    assert not pre_fix(ANCHORED, "Agent")
    assert not pre_fix(ANCHORED, "Write")


@pytest.mark.parametrize("tool_name", ["Agent", "Bash", "Write", "Edit"])
def test_the_frame_reaches_the_fixture_hook(tmp_path: Path, tool_name: str) -> None:
    registry = HookRegistry.from_plugin_root(FIXTURE_ROOT)
    (tmp_path / "state").mkdir()
    runs = run_frames(registry, FIXTURE_ROOT, tmp_path, tool_name)
    assert runs, tool_name
    for run in runs:  # type: ignore[union-attr]
        assert run.result.launch_error is None, run.result.launch_error
        assert run.result.timed_out is False
        assert run.result.exit == 0, run.result.stderr_text
    marker = tmp_path / "state" / "marker.txt"
    recorded = marker.read_text(encoding="utf-8").split()
    assert recorded == [tool_name] * (2 if tool_name == "Write" else 1)
