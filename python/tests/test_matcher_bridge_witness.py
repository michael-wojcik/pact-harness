"""W-B1: an anchored matcher selects and executes a real registration.

The frame is built through the real adapter, the selection through the real
registry, and the execution through run_event. The pre-fix rule is reproduced as
a local, test-only control so the witness does not depend on a second production
code path.

W-B2 runs the same frame shape against the real vendored
`acceptance_stall_launcher` in the absorbed tree. It must RUN, not skip: a skip
here is a failure, because the gate exists from v4.9.3 and the absorb is the
moment the harness starts dispatching it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.runtime.abi import run_event
from pact_harness.runtime.registry import HookRegistry

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "anchored-tree"
ANCHORED = "^(Agent|Bash|Write)$"
PLAIN = "Edit|Write"


def plugin_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    candidate = paths.resolve_plugin_root(env={}, harness_root=root)
    if candidate is None or not candidate.is_dir():
        pytest.skip("vendored submodule not checked out")
    return candidate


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


def test_the_real_stall_gate_receives_agent_and_write(tmp_path: Path) -> None:
    # W-B2: the real vendored launcher must receive the two tools the pre-fix
    # split dropped. A missing launcher is a failure, not a skip.
    root = plugin_root()
    launcher = root / "hooks" / "acceptance_stall_launcher.py"
    assert launcher.is_file(), "the absorbed tree must carry the acceptance-stall launcher"
    registry = HookRegistry.from_plugin_root(root)
    (tmp_path / "state").mkdir()
    for tool_name in ("Agent", "Write"):
        runs = run_frames(registry, root, tmp_path, tool_name)
        matching = [
            run for run in runs if run.registration.hook == "acceptance_stall_launcher"
        ]
        assert matching, (tool_name, sorted({run.registration.hook for run in runs}))
        for run in matching:  # type: ignore[union-attr]
            assert run.result.launch_error is None, run.result.launch_error
            assert run.result.timed_out is False
            assert run.result.exit == 0, run.result.stderr_text
            assert "Traceback" not in run.result.stderr_text
