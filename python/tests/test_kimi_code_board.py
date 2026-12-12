"""Executable PACT board semantics, containment, concurrency, and MCP transport."""

from __future__ import annotations

import copy
import datetime as dt
import json
import multiprocessing
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pact_harness.mcp.board import (
    Board,
    BoardError,
    acknowledge_session,
    drain_session,
)
from pact_harness.mcp.tools import ToolOptions, call_tool


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    assert result["isError"] is False, result["content"][0]["text"]
    assert result["structuredContent"] == json.loads(result["content"][0]["text"])
    return result["structuredContent"]


def _error(result: dict[str, Any], code: str) -> dict[str, Any]:
    assert result["isError"] is True, result
    error = result["structuredContent"]["error"]
    assert error["code"] == code, error
    assert error["message"]
    return error


def _teachback(marker: str = "initial") -> dict[str, Any]:
    return {
        "understanding": f"Understand {marker}",
        "most_likely_wrong": "A boundary could be wrong",
        "least_confident_item": "The integration assumption",
        "first_action": "Confirm the interface",
        "variety_acknowledgment": {
            "rationale_articulates_this_dispatch": "yes",
        },
    }


def _reconstruction() -> dict[str, str]:
    return {
        "decision_attribution": "The lead chose isolation for containment",
        "assumption_trace": "Projects have distinct canonical paths",
        "contingency_clause": "Use a different store if paths are shared",
    }


def _handoff(marker: str = "implementation") -> dict[str, Any]:
    return {
        "produced": f"Produced {marker}",
        "decisions": "Kept durable raw evidence",
        "reasoning_chain": "Evidence supports recovery and harvest",
        "uncertainty": "No areas of uncertainty flagged.",
        "integration": "The lead accepts the same task",
        "open_questions": "None.",
    }


def _wait() -> dict[str, str]:
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    return {
        "reason": "awaiting_lead_completion",
        "expected_resolver": "lead",
        "since": now,
        "covers_since": now,
    }


def _rejection(revision: int) -> dict[str, Any]:
    return {
        "reason": "Correct the submission",
        "corrections": ["Preserve every canonical field", "Raise the revision"],
        "since": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "revision_number": revision,
    }


class BoardHarness:
    def __init__(self, root: Path, project: Path) -> None:
        self.root = root
        self.project = project
        self.options = ToolOptions(adapter_id="mcp", state_root=root / "pact-home")
        self.created = _ok(
            call_tool(
                "pact_team_create",
                {"project_dir": str(project), "session_id": "session-a", "team": "pact-demo"},
                self.options,
            )
        )
        self.lead = self.context(self.created["actor"], self.created["token"])

    def context(self, actor: dict[str, Any], token: str) -> dict[str, Any]:
        return {
            "project_dir": str(self.project),
            "session_id": "session-a",
            "team": "pact-demo",
            "actor": {"role": actor["role"], "name": actor["name"], "token": token},
        }

    def member(self, name: str = "coder", agent_type: str = "pact-backend-coder") -> dict[str, Any]:
        added = _ok(
            call_tool(
                "pact_member_add",
                {**self.lead, "name": name, "agent_type": agent_type},
                self.options,
            )
        )
        return self.context(added["actor"], added["token"])

    def create_task(
        self,
        task_id: str,
        *,
        owner: str | None = "coder",
        metadata: dict[str, Any] | None = None,
        blocked_by: list[str] | None = None,
    ) -> dict[str, Any]:
        return _ok(
            call_tool(
                "pact_task_create",
                {
                    **self.lead,
                    "task_id": task_id,
                    "subject": f"Task {task_id}",
                    "description": f"Execute task {task_id}",
                    "owner": owner,
                    "metadata": metadata or {},
                    "blockedBy": blocked_by or [],
                },
                self.options,
            )
        )["task"]

    def update(self, context: dict[str, Any], task_id: str, **changes: Any) -> dict[str, Any]:
        return _ok(
            call_tool(
                "pact_task_update",
                {**context, "task_id": task_id, **changes},
                self.options,
            )
        )

    def state_file(self) -> Path:
        return (
            self.options.state_root
            / "kimi-code"
            / "board"
            / "projects"
            / self.created["project_id"]
            / "state.json"
        )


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


def test_team_member_identities_safe_slugs_and_role_tokens(board: BoardHarness) -> None:
    coder = board.member()
    assert board.created["canonical_project_dir"] == str(board.project.resolve())
    assert board.created["team"]["id"] == _ok(call_tool("pact_team_get", board.lead, board.options))["team"]["id"]
    assert coder["actor"]["name"] == "coder"
    _error(
        call_tool(
            "pact_member_add",
            {**coder, "name": "other", "agent_type": "pact-qa-engineer"},
            board.options,
        ),
        "lead_only",
    )
    escalated = copy.deepcopy(coder)
    escalated["actor"].update({"role": "lead", "name": "team-lead"})
    _error(call_tool("pact_task_list", escalated, board.options), "permission_denied")
    _error(
        call_tool(
            "pact_member_add",
            {**board.lead, "name": "../escape", "agent_type": "pact-backend-coder"},
            board.options,
        ),
        "invalid_name",
    )
    _error(
        call_tool(
            "pact_member_add",
            {**board.lead, "name": "team-lead", "agent_type": "pact-backend-coder"},
            board.options,
        ),
        "reserved_name",
    )
    _error(
        call_tool(
            "pact_member_add",
            {**board.lead, "name": "impostor", "agent_type": "pact-orchestrator"},
            board.options,
        ),
        "invalid_agent_type",
    )


def test_ab_teachback_rejection_revision_handoff_and_raw_evidence(board: BoardHarness) -> None:
    coder = board.member()
    task_a = board.create_task("a")
    task_b = board.create_task("b", blocked_by=["a"])
    wired_a = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "a"}, board.options))["task"]
    assert wired_a["blocks"] == ["b"]
    assert task_a["blocks"] == []
    assert task_b["blockedBy"] == ["a"]
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "b", "status": "in_progress"},
            board.options,
        ),
        "task_blocked",
    )
    listed = _ok(call_tool("pact_task_list", coder, board.options))["tasks"]
    assert next(task for task in listed if task["id"] == "b")["blocked"] is True
    assert "metadata" not in listed[0]

    board.update(coder, "a", status="in_progress")
    board.update(coder, "a", metadata={"teachback_submit": _teachback()})
    board.update(coder, "a", metadata={"intentional_wait": _wait()})
    submitted = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "a"}, board.options))
    assert submitted["task"]["metadata"]["teachback_submit"]["understanding"] == "Understand initial"
    notification = _ok(call_tool(
        "pact_message_send",
        {
            **coder,
            "to": "team-lead",
            "message": "[coder→team-lead] Teachback submitted on Task #a",
            "task_id": "a",
            "payload": _teachback(),
        },
        board.options,
    ))["message"]
    lead_inbox = _ok(call_tool("pact_message_list", board.lead, board.options))
    assert [message["id"] for message in lead_inbox["messages"]] == [notification["id"]]
    _ok(call_tool("pact_message_ack", {**board.lead, "message_ids": [notification["id"]]}, board.options))
    assert _ok(call_tool("pact_message_list", board.lead, board.options))["messages"] == []

    rejected = board.update(board.lead, "a", metadata={"teachback_rejection": _rejection(1)})
    assert rejected["task"]["status"] == "in_progress"
    assert rejected["rejection_cycles"] == 1
    assert rejected["wake_required"] is True
    revised = _teachback("revised")
    _error(call_tool(
        "pact_task_update",
        {**coder, "task_id": "a", "metadata": {"teachback_submit": revised}},
        board.options,
    ), "revision_required")
    accepted_revision = board.update(
        coder, "a", metadata={"teachback_submit": revised, "revision_number": 2}
    )
    assert accepted_revision["task"]["metadata"]["revision_number"] == 2
    board.update(board.lead, "a", status="completed")
    unblocked = _ok(call_tool("pact_task_get", {**coder, "task_id": "b"}, board.options))["task"]
    assert unblocked["blocked"] is False
    assert unblocked["claimable"] is True
    assert unblocked["blockedBy"] == ["a"]

    board.update(coder, "b", status="in_progress")
    board.update(coder, "b", metadata={"handoff": _handoff()})
    accepted = board.update(board.lead, "b", status="completed")
    assert accepted["task"]["accepted"] is True
    evidence = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "a"}, board.options))
    assert evidence["task"]["metadata"]["teachback_rejection"]["revision_number"] == 1
    assert evidence["task"]["metadata"]["teachback_submit"]["understanding"] == "Understand revised"
    assert {event["type"] for event in evidence["evidence"]} >= {"task_created", "task_updated", "task_completed"}


def test_nested_metadata_replaces_wholesale_and_null_clears(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("a")
    board.update(coder, "a", status="in_progress", metadata={"progress": {"keep": 1, "drop": 2}})
    updated = board.update(coder, "a", metadata={"progress": {"keep": 3}})
    assert updated["task"]["metadata"]["progress"] == {"keep": 3}
    board.update(coder, "a", metadata={"intentional_wait": _wait()})
    cleared = board.update(coder, "a", metadata={"intentional_wait": None})
    assert "intentional_wait" not in cleared["task"]["metadata"]


def test_high_variety_reconstruction_and_handoff_schemas(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("a")
    board.create_task("b", metadata={"variety": {"total": 11}}, blocked_by=["a"])
    _error(call_tool(
        "pact_task_update",
        {**coder, "task_id": "a", "metadata": {"teachback_submit": _teachback()}},
        board.options,
    ), "missing_reasoning_reconstruction")
    teachback = {**_teachback(), "reasoning_reconstruction": _reconstruction()}
    board.update(coder, "a", metadata={"teachback_submit": teachback})
    board.update(board.lead, "a", status="completed")
    board.update(coder, "b", status="in_progress")
    _error(call_tool(
        "pact_task_update",
        {**coder, "task_id": "b", "metadata": {"handoff": {"produced": "missing fields"}}},
        board.options,
    ), "invalid_handoff")
    _error(call_tool(
        "pact_task_update",
        {**coder, "task_id": "b", "metadata": {"intentional_wait": {"reason": "naive", "expected_resolver": "lead", "since": "2026-01-01", "covers_since": "2026-01-01"}}},
        board.options,
    ), "invalid_wait")


def test_completion_disputes_and_secretary_signal_carveouts(board: BoardHarness) -> None:
    coder = board.member()
    secretary = board.member("secretary", "pact-secretary")
    board.create_task("ordinary")
    disputed = board.update(coder, "ordinary", status="completed")
    assert disputed["disputed"] is True
    assert disputed["task"]["accepted"] is False
    assert disputed["task"]["metadata"]["completion_disputed"]["reason"] == "self_completion"
    _error(call_tool(
        "pact_task_update", {**board.lead, "task_id": "ordinary", "status": "completed"}, board.options
    ), "handoff_required")
    board.create_task("blocked", blocked_by=["ordinary"])
    assert _ok(call_tool("pact_task_get", {**board.lead, "task_id": "blocked"}, board.options))["task"]["blocked"] is True

    board.create_task("signal", metadata={"completion_type": "signal", "type": "blocker"})
    signal = board.update(coder, "signal", status="completed")
    assert signal["disputed"] is False
    assert signal["task"]["accepted"] is True
    board.create_task("briefing", owner="secretary")
    briefing = board.update(secretary, "briefing", status="completed")
    assert briefing["task"]["accepted"] is True

    other = board.member("other", "pact-qa-engineer")
    board.create_task("foreign", owner="coder")
    foreign = board.update(other, "foreign", status="completed")
    assert foreign["task"]["metadata"]["completion_disputed"]["reason"] == "non_lead_completion"


def test_three_rejection_cycles_signal_meta_block(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("a")
    board.update(coder, "a", status="in_progress", metadata={"teachback_submit": _teachback("0")})
    for cycle in range(1, 4):
        rejected = board.update(board.lead, "a", metadata={"teachback_rejection": _rejection(cycle)})
        assert rejected["rejection_cycles"] == cycle
        revised = _teachback(str(cycle))
        board.update(
            coder,
            "a",
            metadata={"teachback_submit": revised, "revision_number": cycle + 1},
        )
    assert rejected["meta_block"] is True


def test_handoff_revisions_emit_distinct_harvest_evidence(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("work")
    board.update(coder, "work", status="in_progress", metadata={"handoff": _handoff("v1")})
    board.update(board.lead, "work", metadata={"handoff_rejection": _rejection(1)})
    board.update(
        coder,
        "work",
        metadata={"handoff": _handoff("v2"), "revision_number": 2},
    )
    board.update(board.lead, "work", status="completed")
    evidence = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "work"}, board.options))
    handoffs = [event for event in evidence["evidence"] if event["type"] == "agent_handoff"]
    assert len(handoffs) == 2
    assert [event["detail"]["handoff"]["produced"] for event in handoffs] == [
        "Produced v1",
        "Produced v2",
    ]
    assert [event["detail"]["revision_number"] for event in handoffs] == [1, 2]


def test_task_id_tombstones_survive_deletion(board: BoardHarness) -> None:
    board.member()
    board.create_task("one")
    board.update(board.lead, "one", status="deleted")
    _error(call_tool(
        "pact_task_create",
        {**board.lead, "task_id": "one", "subject": "replacement", "description": "must not reuse"},
        board.options,
    ), "task_id_reused")
    deleted = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "one"}, board.options))["task"]
    assert deleted["status"] == "deleted"


def test_dual_project_and_session_isolation(tmp_path: Path) -> None:
    project_a = tmp_path / "one" / "same-name"
    project_b = tmp_path / "two" / "same-name"
    project_a.mkdir(parents=True)
    project_b.mkdir(parents=True)
    first = BoardHarness(tmp_path, project_a)
    second = BoardHarness(tmp_path, project_b)
    assert first.created["project_id"] != second.created["project_id"]
    first.member()
    first.create_task("private")
    _error(call_tool("pact_task_get", {**second.lead, "task_id": "private"}, second.options), "task_not_found")
    wrong_project = {**first.lead, "project_dir": str(project_b)}
    _error(call_tool("pact_task_list", wrong_project, first.options), "permission_denied")
    wrong_session = {**first.lead, "session_id": "session-b"}
    _error(call_tool("pact_task_list", wrong_session, first.options), "team_not_found")


def test_message_ack_is_recipient_scoped_and_hook_drain_is_bound(board: BoardHarness) -> None:
    coder = board.member()
    sent = _ok(call_tool(
        "pact_message_send",
        {**board.lead, "to": "coder", "message": "[team-lead→coder] Scope changed", "payload": {"scope": 2}},
        board.options,
    ))["message"]
    _error(call_tool(
        "pact_message_ack", {**board.lead, "message_ids": [sent["id"]]}, board.options
    ), "message_not_found")
    drained = drain_session(
        board.options.state_root,
        str(board.project),
        "session-a",
        "pact-backend-coder",
    )
    assert drained["recipient"] == "coder"
    assert drained["messages"][0]["payload"] == {"scope": 2}
    assert drained["messages"][0]["text"] == sent["message"]
    acknowledge_session(
        board.options.state_root,
        str(board.project),
        "session-a",
        "pact-backend-coder",
        [sent["id"]],
    )
    assert _ok(call_tool("pact_message_list", coder, board.options))["messages"] == []
    with pytest.raises(BoardError, match="no active board binding"):
        drain_session(board.options.state_root, str(board.project), "session-a", "pact-qa-engineer")


def test_strict_schemas_and_structured_errors_do_not_create_state(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    options = ToolOptions(state_root=tmp_path / "pact-home")
    _error(call_tool("pact_team_create", {"project_dir": str(project), "session_id": "s", "team": "x", "extra": True}, options), "invalid_arguments")
    assert not (options.state_root / "kimi-code" / "board").exists()
    harness = BoardHarness(tmp_path, project)
    _error(call_tool("pact_message_list", {key: value for key, value in harness.lead.items() if key != "actor"}, harness.options), "invalid_arguments")
    _error(call_tool("pact_message_list", {**harness.lead, "limit": True}, harness.options), "invalid_arguments")
    _error(call_tool("pact_task_create", {**harness.lead, "subject": "x", "description": "y", "blockedBy": ["missing"]}, harness.options), "task_not_found")


def test_malformed_state_is_preserved_and_never_reinitialized(board: BoardHarness) -> None:
    state_file = board.state_file()
    state_file.write_bytes(b"{not-json\n")
    before = state_file.read_bytes()
    _error(call_tool("pact_team_get", board.lead, board.options), "malformed_state")
    assert state_file.read_bytes() == before


def test_state_file_symlink_is_refused_without_touching_target(board: BoardHarness, tmp_path: Path) -> None:
    state_file = board.state_file()
    outside = tmp_path / "outside.json"
    outside.write_text('{"outside": true}\n', encoding="utf-8")
    state_file.unlink()
    state_file.symlink_to(outside)
    _error(call_tool("pact_team_get", board.lead, board.options), "unsafe_state")
    assert outside.read_text(encoding="utf-8") == '{"outside": true}\n'


def test_ancestor_symlink_is_refused_without_escape(board: BoardHarness, tmp_path: Path) -> None:
    state_file = board.state_file()
    project_store = state_file.parent
    outside = tmp_path / "outside-store"
    outside.mkdir()
    sentinel = outside / "sentinel"
    sentinel.write_text("unchanged", encoding="utf-8")
    project_store.rename(tmp_path / "real-project-store")
    project_store.symlink_to(outside, target_is_directory=True)
    _error(call_tool("pact_team_get", board.lead, board.options), "unsafe_state")
    assert sentinel.read_text(encoding="utf-8") == "unchanged"
    assert list(outside.iterdir()) == [sentinel]


def test_permissions_and_transient_files(board: BoardHarness) -> None:
    state_file = board.state_file()
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(state_file.with_name("state.lock").stat().st_mode) == 0o600
    current = state_file.parent
    while current != board.options.state_root:
        assert stat.S_IMODE(current.stat().st_mode) == 0o700
        current = current.parent
    assert list(state_file.parent.glob(".state.*.tmp")) == []


def _concurrent_create(
    state_root: str,
    context: dict[str, Any],
    worker: int,
    count: int,
    queue: multiprocessing.Queue,
) -> None:
    try:
        board = Board(Path(state_root))
        for index in range(count):
            identifier = f"w{worker}-{index}"
            board.create_task(
                context,
                task_id=identifier,
                subject=f"Worker {worker} task {index}",
                description="Concurrent atomic writer",
            )
        queue.put((worker, None))
    except Exception as exc:  # pragma: no cover - reported in the parent assertion
        queue.put((worker, f"{type(exc).__name__}: {exc}"))


def test_concurrent_process_writers_lose_no_tasks_or_evidence(board: BoardHarness) -> None:
    context = board.lead
    workers = 6
    per_worker = 4
    process_context = multiprocessing.get_context("fork")
    queue = process_context.Queue()
    processes = [
        process_context.Process(
            target=_concurrent_create,
            args=(str(board.options.state_root), context, worker, per_worker, queue),
        )
        for worker in range(workers)
    ]
    for process in processes:
        process.start()
    results = [queue.get(timeout=30) for _ in processes]
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0
    assert sorted(results) == [(worker, None) for worker in range(workers)]
    tasks = _ok(call_tool("pact_task_list", board.lead, board.options))["tasks"]
    assert len(tasks) == workers * per_worker
    team = _ok(call_tool("pact_team_get", {**board.lead, "include_evidence": True}, board.options))["team"]
    assert len([event for event in team["events"] if event["type"] == "task_created"]) == workers * per_worker
    persisted = json.loads(board.state_file().read_text(encoding="utf-8"))
    assert persisted["revision"] == workers * per_worker + 1


def test_real_stdio_mcp_initialize_list_create_and_task_call(tmp_path: Path) -> None:
    project = tmp_path / "stdio-project"
    plugin = tmp_path / "plugin"
    project.mkdir()
    plugin.mkdir()
    state_root = tmp_path / "pact-home"
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "pact_harness",
            "mcp",
            "serve",
            "--plugin-root",
            str(plugin),
            "--state-root",
            str(state_root),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    request_id = 0

    def request(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        nonlocal request_id
        request_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(json.dumps(payload) + "\n")
        process.stdin.flush()
        response = json.loads(process.stdout.readline())
        assert response["id"] == request_id
        assert "error" not in response, response
        return response["result"]

    try:
        assert request("initialize", {})["serverInfo"]["name"] == "pact-harness"
        tools = request("tools/list")["tools"]
        assert "pact_task_create" in {tool["name"] for tool in tools}
        created = request(
            "tools/call",
            {
                "name": "pact_team_create",
                "arguments": {"project_dir": str(project), "session_id": "stdio", "team": "pact-stdio"},
            },
        )
        assert created["isError"] is False
        actor = created["structuredContent"]["actor"]
        token = created["structuredContent"]["token"]
        task = request(
            "tools/call",
            {
                "name": "pact_task_create",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio",
                    "team": "pact-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "task_id": "stdio-task",
                    "subject": "Real stdio task",
                    "description": "Created through newline-delimited JSON-RPC",
                },
            },
        )
        assert task["isError"] is False
        assert task["structuredContent"]["task"]["id"] == "stdio-task"
    finally:
        if process.stdin is not None:
            process.stdin.close()
        returncode = process.wait(timeout=30)
        stderr = process.stderr.read() if process.stderr is not None else ""
        if returncode != 0:
            raise AssertionError(stderr)
    state_files = list(state_root.glob("kimi-code/board/projects/*/state.json"))
    assert len(state_files) == 1
    assert stat.S_IMODE(state_files[0].stat().st_mode) == 0o600
