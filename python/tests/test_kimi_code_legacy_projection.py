"""Authoritative board-to-vendored projection and real hook integration."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from test_kimi_code_board import BoardHarness, _error, _handoff, _ok, _rejection

from pact_harness.mcp.tools import ToolOptions, call_tool


@pytest.fixture(autouse=True)
def hermetic_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home-sentinel"
    kimi_home = tmp_path / "kimi-home-sentinel"
    pact_home = tmp_path / "pact-home"
    for directory in (home, kimi_home, pact_home):
        directory.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KIMI_CODE_HOME", str(kimi_home))
    monkeypatch.setenv("PACT_HOME", str(pact_home))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    yield SimpleNamespace(home=home, kimi_home=kimi_home, pact_home=pact_home)
    assert list(home.iterdir()) == []
    assert list(kimi_home.iterdir()) == []


@pytest.fixture()
def board(tmp_path: Path) -> BoardHarness:
    project = tmp_path / "project-a"
    project.mkdir()
    return BoardHarness(tmp_path, project)


def _plugin_root() -> Path:
    override = os.environ.get("PACT_PLUGIN_ROOT")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "vendor" / "pact-plugin" / "pact-plugin"


def _legacy_config(board: BoardHarness) -> dict[str, Any]:
    path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _legacy_task(board: BoardHarness, task_id: str) -> dict[str, Any]:
    path = board.options.state_root / "tasks" / "pact-demo" / f"{task_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _canonical_task(board: BoardHarness, task_id: str) -> dict[str, Any]:
    state = json.loads(board.state_file().read_text(encoding="utf-8"))
    team = next(iter(state["teams"].values()))
    return team["tasks"][task_id]


def _run_dispatch(board: BoardHarness, name: str = "secretary") -> subprocess.CompletedProcess[str]:
    plugin = _plugin_root()
    session_dir = board.options.state_root / "pact-sessions" / board.project.name / "session-a"
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "pact-session-context.json").write_text(
        json.dumps(
            {
                "team_name": "pact-demo",
                "session_id": "session-a",
                "project_dir": str(board.project),
                "plugin_root": str(plugin),
                "started_at": "2026-12-12T00:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    frame = {
        "hook_event_name": "PreToolUse",
        "session_id": "session-a",
        "cwd": str(board.project),
        "agent_type": "PACT:pact-orchestrator",
        "tool_name": "Agent",
        "tool_input": {
            "subagent_type": "pact-secretary" if name == "secretary" else "pact-backend-coder",
            "name": name,
            "prompt": "Check TaskList for tasks assigned to you.",
        },
    }
    env = {key: value for key, value in os.environ.items() if not key.startswith("CLAUDE_")}
    env.update(
        {
            "HOME": str(board.root / "hook-home"),
            "CLAUDE_CONFIG_DIR": str(board.options.state_root),
            "CLAUDE_PLUGIN_ROOT": str(plugin),
            "CLAUDE_PROJECT_DIR": str(board.project),
            "PYTHONPATH": str(plugin / "hooks"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    return subprocess.run(
        [sys.executable, str(plugin / "hooks" / "dispatch_gate.py")],
        input=json.dumps(frame),
        capture_output=True,
        text=True,
        env=env,
        cwd=board.project,
        timeout=30,
        check=False,
    )


def test_exact_team_schema_and_canonical_secretary_join_lifecycle(board: BoardHarness) -> None:
    secretary = board.member("secretary", "pact-secretary")
    board.member("coder")
    board.create_task("briefing", owner="secretary")
    board.create_task("pending-work", owner="coder")

    config = _legacy_config(board)
    assert set(config) == {"name", "description", "createdAt", "leadAgentId", "leadSessionId", "members"}
    assert config["name"] == "pact-demo"
    assert config["leadAgentId"] == "team-lead@pact-demo"
    assert config["leadSessionId"] == "session-a"
    assert [member["name"] for member in config["members"]] == ["team-lead"]
    lead = config["members"][0]
    assert lead == {
        "agentId": "team-lead@pact-demo",
        "name": "team-lead",
        "agentType": "pact-orchestrator",
        "cwd": str(board.project.resolve()),
        "joinedAt": lead["joinedAt"],
        "backendType": "in-process",
    }
    assert isinstance(lead["joinedAt"], int)

    board.update(secretary, "briefing", status="in_progress")
    config = _legacy_config(board)
    assert [member["name"] for member in config["members"]] == ["team-lead", "secretary"]
    joined = config["members"][1]
    assert joined["agentId"] == "secretary@pact-demo"
    assert joined["agentType"] == "pact-secretary"
    assert joined["cwd"] == str(board.project.resolve())
    assert isinstance(joined["joinedAt"], int)

    board.update(secretary, "briefing", status="completed")
    assert _legacy_task(board, "briefing") == _canonical_task(board, "briefing")
    _ok(call_tool("pact_member_remove", {**board.lead, "name": "secretary"}, board.options))
    assert [member["name"] for member in _legacy_config(board)["members"]] == ["team-lead"]
    config_path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    task_path = board.options.state_root / "tasks" / "pact-demo" / "briefing.json"
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(task_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(task_path.parent.stat().st_mode) == 0o700


def test_team_and_task_reads_repair_missing_projection_from_authoritative_state(board: BoardHarness) -> None:
    board.member()
    board.create_task("durable")
    config_path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    task_path = board.options.state_root / "tasks" / "pact-demo" / "durable.json"
    config_before = config_path.read_bytes()
    task_before = task_path.read_bytes()

    config_path.unlink()
    task_path.unlink()
    listed = _ok(call_tool("pact_task_list", board.lead, board.options))
    assert listed["count"] == 1
    assert config_path.read_bytes() == config_before
    assert task_path.read_bytes() == task_before

    config_path.unlink()
    task_path.unlink()
    fetched = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "durable"}, board.options))
    assert fetched["task"]["id"] == "durable"
    assert config_path.read_bytes() == config_before
    assert task_path.read_bytes() == task_before

    config_path.unlink()
    _ok(call_tool("pact_team_get", board.lead, board.options))
    assert config_path.read_bytes() == config_before


def test_real_vendored_dispatch_gate_enforce_from_start_then_live_roster(board: BoardHarness) -> None:
    secretary = board.member("secretary", "pact-secretary")
    board.create_task("briefing", owner="secretary")

    admitted = _run_dispatch(board)
    assert admitted.returncode == 0, admitted.stderr + admitted.stdout
    assert json.loads(admitted.stdout) == {"suppressOutput": True}

    board.update(secretary, "briefing", status="in_progress")
    duplicate = _run_dispatch(board)
    assert duplicate.returncode == 2, duplicate.stderr + duplicate.stdout
    decision = json.loads(duplicate.stdout)["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "already a live member" in decision["permissionDecisionReason"]


def test_ab_lifecycle_revisions_and_vendored_wait_readers(board: BoardHarness) -> None:
    coder = board.member()
    board.dispatch(coder, "work")
    board.update(coder, "work", status="in_progress", metadata={"handoff": _handoff("v1")})
    board.update(board.lead, "work", metadata={"handoff_rejection": _rejection(1)})
    rejected = _legacy_task(board, "work")
    assert rejected["status"] == "in_progress"
    assert rejected["rejection_cycles"] == 1
    assert rejected["metadata"]["handoff_rejection"]["revision_number"] == 1

    board.update(coder, "work", metadata={"handoff": _handoff("v2"), "revision_number": 2})
    board.update(board.lead, "work", status="completed")
    accepted = _legacy_task(board, "work")
    assert accepted == _canonical_task(board, "work")
    assert accepted["accepted_by"] == board.created["actor"]["id"]
    assert accepted["accepted_at"]
    assert accepted["update_sequence"] == 4
    assert accepted["metadata"]["handoff"]["produced"] == "Produced v2"

    script = r'''
import json, sys
from shared.task_utils import open_blocker_ids, read_task_json
from shared.wait_target import covered_revision, handoff_present
root, team = sys.argv[1:3]
task = read_task_json("work", team, tasks_base_dir=root + "/tasks", base_fallback=False)
assert task["status"] == "completed"
assert open_blocker_ids(task, team, tasks_base_dir=root + "/tasks").open_ids == ()
assert handoff_present(task)
assert covered_revision(task, "handoff") == 2
gate = read_task_json("work-gate", team, tasks_base_dir=root + "/tasks", base_fallback=False)
assert gate["blocks"] == ["work"]
assert gate["metadata"]["teachback_submit"]["understanding"] == "Understand initial"
print(json.dumps({"task": task["id"], "revision": task["metadata"]["revision_number"]}))
'''
    plugin = _plugin_root()
    env = dict(os.environ, PYTHONPATH=str(plugin / "hooks"), PYTHONDONTWRITEBYTECODE="1")
    completed = subprocess.run(
        [sys.executable, "-c", script, str(board.options.state_root), "pact-demo"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"task": "work", "revision": 2}


def test_deleted_task_remains_terminal_and_dependency_visible(board: BoardHarness) -> None:
    board.member()
    board.create_task("old-gate", teachback=True)
    board.create_task("work", blocked_by=["old-gate"])
    board.update(board.lead, "old-gate", status="deleted")
    deleted = _legacy_task(board, "old-gate")
    assert deleted["status"] == "deleted"
    assert deleted["blocks"] == ["work"]
    assert _legacy_task(board, "work")["blockedBy"] == ["old-gate"]

    board.create_task("replacement-gate", teachback=True)
    board.update(board.lead, "work", addBlockedBy=["replacement-gate"])
    replacement = _legacy_task(board, "replacement-gate")
    assert replacement["blocks"] == ["work"]
    assert replacement["status"] == "pending"


def test_malformed_and_unknown_legacy_state_fail_closed_without_clobber(board: BoardHarness) -> None:
    board.member()
    board.create_task("one")
    task_path = board.options.state_root / "tasks" / "pact-demo" / "one.json"
    task_path.write_bytes(b"{not-json\n")
    before = task_path.read_bytes()
    canonical_before = board.state_file().read_bytes()
    _error(call_tool("pact_task_get", {**board.lead, "task_id": "one"}, board.options), "malformed_state")
    assert task_path.read_bytes() == before
    assert board.state_file().read_bytes() == canonical_before

    task_path.write_text(json.dumps(_canonical_task(board, "one")), encoding="utf-8")
    unknown = task_path.with_name("foreign.json")
    unknown.write_text('{"id":"foreign","status":"pending"}\n', encoding="utf-8")
    unknown_before = unknown.read_bytes()
    _error(call_tool("pact_task_list", board.lead, board.options), "legacy_state_drift")
    assert unknown.read_bytes() == unknown_before
    unknown.unlink()


def test_legacy_symlink_is_refused_without_touching_target(board: BoardHarness, tmp_path: Path) -> None:
    config_path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    outside = tmp_path / "outside.json"
    outside.write_text('{"sentinel":"unchanged"}\n', encoding="utf-8")
    config_path.unlink()
    config_path.symlink_to(outside)
    _error(call_tool("pact_team_get", board.lead, board.options), "unsafe_state")
    assert outside.read_text(encoding="utf-8") == '{"sentinel":"unchanged"}\n'


def test_same_project_sessions_cannot_clobber_one_legacy_team_name(board: BoardHarness) -> None:
    config_path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    config_before = config_path.read_bytes()
    canonical_before = board.state_file().read_bytes()
    _error(
        call_tool(
            "pact_team_create",
            {
                "project_dir": str(board.project),
                "session_id": "session-b",
                "team": "pact-demo",
            },
            board.options,
        ),
        "legacy_team_conflict",
    )
    assert config_path.read_bytes() == config_before
    assert board.state_file().read_bytes() == canonical_before


def test_unowned_legacy_root_is_refused_and_per_project_root_recovers(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    foreign = tmp_path / "pact-home" / "teams" / "foreign"
    foreign.mkdir(parents=True)
    foreign.parent.chmod(0o700)
    foreign.chmod(0o700)
    sentinel = foreign / "config.json"
    sentinel.write_text('{"name":"foreign"}\n', encoding="utf-8")
    options = ToolOptions(adapter_id="mcp", state_root=tmp_path / "pact-home")
    _error(
        call_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "session-a", "team": "pact-demo"},
            options,
        ),
        "legacy_root_unowned",
    )
    assert sentinel.read_text(encoding="utf-8") == '{"name":"foreign"}\n'
    recovered = BoardHarness(tmp_path, project, legacy_root=tmp_path / "project-legacy")
    assert recovered.created["team"]["name"] == "pact-demo"
    assert sentinel.read_text(encoding="utf-8") == '{"name":"foreign"}\n'


def test_projection_failure_rolls_back_legacy_and_preserves_canonical_state(
    board: BoardHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    board.member()
    canonical_before = board.state_file().read_bytes()
    config_path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    config_before = config_path.read_bytes()

    def fail_write(_directory_fd: int, _state: dict[str, Any]) -> None:
        raise OSError("simulated canonical commit failure")

    monkeypatch.setattr("pact_harness.mcp.board._write_state", fail_write)
    _error(
        call_tool(
            "pact_task_create",
            {**board.lead, "task_id": "atomic", "subject": "Atomic", "description": "Rollback"},
            board.options,
        ),
        "board_io_error",
    )
    assert board.state_file().read_bytes() == canonical_before
    assert config_path.read_bytes() == config_before
    assert not (board.options.state_root / "tasks" / "pact-demo" / "atomic.json").exists()
    assert list((board.options.state_root / "tasks" / "pact-demo").glob(".*.tmp")) == []


def test_directory_fsync_failure_after_replace_rolls_back_every_legacy_file(
    board: BoardHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    board.member()
    canonical_before = board.state_file().read_bytes()
    config_path = board.options.state_root / "teams" / "pact-demo" / "config.json"
    config_before = config_path.read_bytes()
    task_path = board.options.state_root / "tasks" / "pact-demo" / "atomic.json"
    original_fsync = os.fsync
    directory_syncs = 0

    def fail_second_directory_sync(descriptor: int) -> None:
        nonlocal directory_syncs
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            directory_syncs += 1
            if directory_syncs == 2:
                raise OSError("simulated post-replace directory fsync failure")
        original_fsync(descriptor)

    monkeypatch.setattr("pact_harness.mcp.board_legacy.os.fsync", fail_second_directory_sync)
    _error(
        call_tool(
            "pact_task_create",
            {**board.lead, "task_id": "atomic", "subject": "Atomic", "description": "Rollback"},
            board.options,
        ),
        "board_io_error",
    )
    assert board.state_file().read_bytes() == canonical_before
    assert config_path.read_bytes() == config_before
    assert not task_path.exists()
    assert list(task_path.parent.glob(".*.tmp")) == []
