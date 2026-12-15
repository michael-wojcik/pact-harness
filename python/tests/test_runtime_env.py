"""Behavioral witnesses for the hook child environment's CLAUDE_CONFIG_DIR."""

from __future__ import annotations

from pathlib import Path

from pact_harness.runtime.env import build_hook_env


def test_hook_child_overrides_an_inherited_claude_config_dir_with_the_active_state_root() -> None:
    # docs/platforms/dsh.md: a hook child is always given the active state root,
    # even when the shell or operator environment carried another value. The
    # caller's mapping must remain untouched.
    base = {
        "PATH": "/usr/bin",
        "CLAUDE_CONFIG_DIR": "/tmp/operator-shell-root",
        "CLAUDE_ENV_FILE": "/tmp/operator-env-file",
        "CLAUDE_CODE_TASK_LIST_ID": "operator-task-list",
        "UNRELATED": "kept",
    }
    before = dict(base)
    env = build_hook_env(
        state_root=Path("/tmp/active-state-root"),
        plugin_root=Path("/tmp/plugin-root"),
        harness_pid=4242,
        base_env=base,
    )
    values = env.to_dict()
    assert values["CLAUDE_CONFIG_DIR"] == "/tmp/active-state-root"
    assert values["CLAUDE_PLUGIN_ROOT"] == "/tmp/plugin-root"
    assert values["CLAUDE_PID"] == "4242"
    assert values["UNRELATED"] == "kept"
    assert "CLAUDE_ENV_FILE" not in values
    assert "CLAUDE_CODE_TASK_LIST_ID" not in values
    assert set(env.withheld) == {"CLAUDE_ENV_FILE", "CLAUDE_CODE_TASK_LIST_ID"}
    assert base == before, "building a child environment must not mutate the caller's mapping"


def test_hook_child_receives_the_active_state_root_when_the_operator_value_is_absent() -> None:
    env = build_hook_env(
        state_root=Path("/tmp/active-state-root"),
        plugin_root=Path("/tmp/plugin-root"),
        session_id="sess-1",
        project_dir="/tmp/project",
        harness_pid=77,
        base_env={"PATH": "/usr/bin"},
    )
    values = env.to_dict()
    assert values["CLAUDE_CONFIG_DIR"] == "/tmp/active-state-root"
    assert values["CLAUDE_CODE_SESSION_ID"] == "sess-1"
    assert values["CLAUDE_PROJECT_DIR"] == "/tmp/project"
    assert values["PATH"] == "/usr/bin"
