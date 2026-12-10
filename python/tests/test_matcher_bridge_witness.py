"""W-B1: an anchored matcher selects and executes a real registration.

The frame is built through the real adapter, the selection through the real
registry, and the execution through run_event. The pre-fix rule is reproduced as
a local, test-only control so the witness does not depend on a second production
code path.

W-B2 runs the same frame shape against the real vendored
`acceptance_stall_launcher`. At a pin that carries the gate it must RUN: a
missing launcher, a missing vendored submodule, or a missing harness checkout is
a FAILURE, not a skip. The one permitted skip is a pin older than v4.9.3, where
the gate genuinely does not exist yet.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

import pytest

from pact_harness import paths
from pact_harness.adapters.base import AdapterContext
from pact_harness.adapters.claude_code import ClaudeCodeAdapter
from pact_harness.runtime.abi import run_event
from pact_harness.runtime.registry import HookRegistry
from pact_harness.upstream.inspect import InspectError, inspect_surface
from pact_harness.vendor import load_pin

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "anchored-tree"
ANCHORED = "^(Agent|Bash|Write)$"
PLAIN = "Edit|Write"


FROZEN_SKIP = (
    "the pinned tree predates the anchored matcher (acceptance_stall_launcher "
    "enters at v4.9.3); this witness activates with the v4.9.4 absorb"
)


def harness_root() -> Path:
    root = paths.find_harness_root()
    assert root is not None, "W-B2 requires a harness checkout; a missing checkout is a failure"
    return root


def pinned_version() -> str:
    return load_pin(harness_root()).pact_version


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split(".")[:3])


def plugin_root() -> Path:
    candidate = paths.resolve_plugin_root(env={}, harness_root=harness_root())
    assert candidate is not None and candidate.is_dir(), (
        "W-B2 requires the vendored submodule at this pin; a missing submodule is "
        "a failure, not a skip"
    )
    return candidate


def launcher_requirement(root: Path, pin_version: str) -> str | None:
    """None when the witness must run, or the frozen skip message for a pre-gate pin.

    A pin at or after v4.9.3 that cannot find the launcher is a failure: the gate
    is part of the matrix's claim, so losing it silently would leave W-B2 skipped
    while the suite stayed green.
    """
    if (root / "hooks" / "acceptance_stall_launcher.py").is_file():
        return None
    if version_tuple(pin_version) < (4, 9, 3):
        return FROZEN_SKIP
    pytest.fail(
        f"pinned tree {pin_version} must carry acceptance_stall_launcher, but the "
        f"module is missing under {root}; a missing gate at this pin is a failure, "
        "not a skip",
        pytrace=False,
    )


def scratch_surface_tree(destination: Path) -> Path:
    """A minimal plugin tree carrying the two configured tool-set sources."""
    source = plugin_root()
    hooks = destination / "hooks"
    hooks.mkdir(parents=True)
    shutil.copy(source / "hooks" / "hooks.json", hooks / "hooks.json")
    for name in ("bootstrap_gate.py", "acceptance_stall_gate.py"):
        shutil.copy(source / "hooks" / name, hooks / name)
    return destination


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
    # split dropped. Only a pre-gate pin may skip.
    root = plugin_root()
    reason = launcher_requirement(root, pinned_version())
    if reason is not None:
        pytest.skip(reason)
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



# ── N2 negative proofs: the only permitted W-B2 skip is a pre-gate pin ──────


def test_wb2_skips_only_when_the_pin_predates_the_gate(tmp_path: Path) -> None:
    assert launcher_requirement(tmp_path, "4.9.1") == FROZEN_SKIP
    assert launcher_requirement(tmp_path, "4.9.2") == FROZEN_SKIP


def test_wb2_fails_when_the_pinned_tree_lacks_the_gate(tmp_path: Path) -> None:
    with pytest.raises(pytest.fail.Exception) as caught:
        launcher_requirement(tmp_path, "4.9.3")
    assert "failure, not a skip" in str(caught.value)
    with pytest.raises(pytest.fail.Exception):
        launcher_requirement(tmp_path, "4.9.4")


def test_wb2_runs_when_the_pinned_tree_carries_the_gate(tmp_path: Path) -> None:
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    (hooks / "acceptance_stall_launcher.py").write_text("# present\n", encoding="utf-8")
    assert launcher_requirement(tmp_path, "4.9.4") is None


# ── S2 negative proofs: inspect must fail closed on a configured source ─────


def test_inspect_fails_closed_when_a_configured_source_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The cold lane renamed hooks/acceptance_stall_gate.py in a copy and verify
    # stayed green with only the three bootstrap sets; that false green is what
    # this proves closed.
    from pact_harness import cli

    scratch = scratch_surface_tree(tmp_path / "tree")
    # Control: with both sources present the same scratch tree inspects clean,
    # so the failure below is caused by the missing source, not the tree shape.
    assert set(inspect_surface(scratch).tool_sets) == {
        "_BLOCKED_TOOLS",
        "_READ_ONLY_TOOLS",
        "_DEGRADED_ASK_TOOLS",
        "_COUNTED_TOOL_NAMES",
        "_WRAPPER_TOOLS",
    }
    (scratch / "hooks" / "acceptance_stall_gate.py").unlink()
    code = cli.main(["upstream", "verify", "--plugin-root", str(scratch)])
    captured = capsys.readouterr()
    assert code != 0
    assert "configured tool-set source missing: hooks/acceptance_stall_gate.py" in (
        captured.out + captured.err
    )


def test_inspect_fails_closed_when_a_configured_set_is_renamed(tmp_path: Path) -> None:
    scratch = scratch_surface_tree(tmp_path / "tree")
    assert set(inspect_surface(scratch).tool_sets) == {
        "_BLOCKED_TOOLS",
        "_READ_ONLY_TOOLS",
        "_DEGRADED_ASK_TOOLS",
        "_COUNTED_TOOL_NAMES",
        "_WRAPPER_TOOLS",
    }
    module = scratch / "hooks" / "acceptance_stall_gate.py"
    module.write_text(
        module.read_text(encoding="utf-8").replace(
            "_COUNTED_TOOL_NAMES =", "_COUNTED_TOOL_NAMES_RENAMED =", 1
        ),
        encoding="utf-8",
    )
    with pytest.raises(
        InspectError,
        match="configured tool-set set is missing or empty: _COUNTED_TOOL_NAMES",
    ):
        inspect_surface(scratch)


def test_inspect_fails_closed_when_a_configured_set_is_empty(tmp_path: Path) -> None:
    scratch = scratch_surface_tree(tmp_path / "tree")
    module = scratch / "hooks" / "acceptance_stall_gate.py"
    text = module.read_text(encoding="utf-8")
    rewritten, count = re.subn(
        r"_COUNTED_TOOL_NAMES = \([^)]*\)", "_COUNTED_TOOL_NAMES = ()", text, flags=re.S
    )
    assert count == 1
    module.write_text(rewritten, encoding="utf-8")
    with pytest.raises(
        InspectError,
        match="configured tool-set set is missing or empty: _COUNTED_TOOL_NAMES",
    ):
        inspect_surface(scratch)

