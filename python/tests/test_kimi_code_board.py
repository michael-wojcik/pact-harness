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
    def __init__(self, root: Path, project: Path, *, legacy_root: Path | None = None) -> None:
        self.root = root
        self.project = project
        self.options = ToolOptions(adapter_id="mcp", state_root=root / "pact-home")
        create = {"project_dir": str(project), "session_id": "session-a", "team": "pact-demo"}
        if legacy_root is not None:
            create["legacy_root"] = str(legacy_root)
        self.created = _ok(call_tool("pact_team_create", create, self.options))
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
        teachback: bool = False,
    ) -> dict[str, Any]:
        subject = f"{owner}: TEACHBACK for {task_id}" if teachback else f"Task {task_id}"
        return _ok(
            call_tool(
                "pact_task_create",
                {
                    **self.lead,
                    "task_id": task_id,
                    "subject": subject,
                    "description": f"Execute task {task_id}",
                    **({"owner": owner} if owner is not None else {}),
                    "metadata": metadata or {},
                    "blockedBy": blocked_by or [],
                },
                self.options,
            )
        )["task"]

    def dispatch(
        self,
        context: dict[str, Any],
        work_id: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        gate_id = f"{work_id}-gate"
        owner = context["actor"]["name"]
        self.create_task(gate_id, owner=owner, teachback=True)
        work = self.create_task(work_id, owner=owner, metadata=metadata, blocked_by=[gate_id])
        self.update(context, gate_id, status="in_progress", metadata={"teachback_submit": _teachback()})
        self.update(self.lead, gate_id, status="completed")
        return work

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
    task_a = board.create_task("a", teachback=True)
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
    board.dispatch(coder, "a")
    board.update(coder, "a", status="in_progress", metadata={"progress": {"keep": 1, "drop": 2}})
    updated = board.update(coder, "a", metadata={"progress": {"keep": 3}})
    assert updated["task"]["metadata"]["progress"] == {"keep": 3}
    board.update(coder, "a", metadata={"intentional_wait": _wait()})
    cleared = board.update(coder, "a", metadata={"intentional_wait": None})
    assert "intentional_wait" not in cleared["task"]["metadata"]


def test_high_variety_reconstruction_and_handoff_schemas(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("a", teachback=True)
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
    ), "revision_required")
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
    board.create_task("a", teachback=True)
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
    board.dispatch(coder, "work")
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
    _error(
        call_tool(
            "pact_team_create",
            {"project_dir": str(project_b), "session_id": "session-a", "team": "pact-demo"},
            ToolOptions(adapter_id="mcp", state_root=tmp_path / "pact-home"),
        ),
        "legacy_project_conflict",
    )
    second = BoardHarness(tmp_path, project_b, legacy_root=tmp_path / "legacy-b")
    assert first.created["project_id"] != second.created["project_id"]
    assert (tmp_path / "legacy-b" / "teams" / "pact-demo" / "config.json").is_file()
    assert not (tmp_path / "pact-home" / "teams" / "pact-demo" / "config.json").read_text() == (
        tmp_path / "legacy-b" / "teams" / "pact-demo" / "config.json"
    ).read_text()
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
    legacy_dir = board.options.state_root / "tasks" / "pact-demo"
    legacy_tasks = [json.loads(path.read_text()) for path in legacy_dir.glob("*.json")]
    assert len(legacy_tasks) == workers * per_worker
    assert {task["id"] for task in legacy_tasks} == {task["id"] for task in tasks}
    assert list(legacy_dir.glob(".*.tmp")) == []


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


def test_foreign_dependency_mutations_are_not_authorized_by_dispute(board: BoardHarness) -> None:
    coder = board.member()
    other = board.member("other", "pact-qa-engineer")
    board.create_task("foreign", owner="coder")
    board.create_task("blocker", owner="coder")
    for changes in (
        {"addBlockedBy": ["blocker"]},
        {"addBlocks": ["blocker"]},
        {"status": "completed", "addBlockedBy": ["blocker"]},
    ):
        _error(
            call_tool(
                "pact_task_update",
                {**other, "task_id": "foreign", **changes},
                board.options,
            ),
            "not_task_owner",
        )
    foreign = _ok(call_tool("pact_task_get", {**coder, "task_id": "foreign"}, board.options))["task"]
    assert foreign["blockedBy"] == []
    assert foreign["blocks"] == []
    assert foreign["status"] == "pending"


def test_unpaired_and_miswired_specialist_work_cannot_start_but_carveouts_can(board: BoardHarness) -> None:
    coder = board.member()
    secretary = board.member("secretary", "pact-secretary")
    board.create_task("unpaired")
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "unpaired", "status": "in_progress"},
            board.options,
        ),
        "teachback_required",
    )
    board.create_task("gate", teachback=True)
    board.create_task("work", blocked_by=["gate"])
    state_file = board.state_file()
    state = json.loads(state_file.read_text(encoding="utf-8"))
    team = next(iter(state["teams"].values()))
    team["tasks"]["gate"]["blocks"] = []
    state_file.write_text(json.dumps(state), encoding="utf-8")
    board.update(coder, "gate", metadata={"teachback_submit": _teachback()})
    board.update(board.lead, "gate", status="completed")
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "work", "status": "in_progress"},
            board.options,
        ),
        "teachback_wiring",
    )
    board.create_task("briefing", owner="secretary")
    board.update(secretary, "briefing", status="in_progress")
    board.create_task("signal", metadata={"completion_type": "signal", "type": "algedonic"})
    assert board.update(coder, "signal", status="completed")["task"]["accepted"] is True


def test_rejected_original_cannot_be_accepted_or_have_revision_inflated(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("gate", teachback=True)
    board.update(coder, "gate", status="in_progress", metadata={"teachback_submit": _teachback()})
    board.update(board.lead, "gate", metadata={"teachback_rejection": _rejection(1)})
    _error(
        call_tool(
            "pact_task_update",
            {**board.lead, "task_id": "gate", "status": "completed"},
            board.options,
        ),
        "revision_required",
    )
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "gate", "metadata": {"teachback_rejection": None}},
            board.options,
        ),
        "lead_only",
    )
    _error(
        call_tool(
            "pact_task_update",
            {**board.lead, "task_id": "gate", "metadata": {"teachback_rejection": None}},
            board.options,
        ),
        "rejection_immutable",
    )
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "gate", "metadata": {"revision_number": 2}},
            board.options,
        ),
        "revision_content_required",
    )
    task = _ok(call_tool("pact_task_get", {**coder, "task_id": "gate"}, board.options))["task"]
    assert task["metadata"]["teachback_rejection"]["revision_number"] == 1
    assert task["metadata"].get("revision_number", 1) == 1


def test_rejection_edits_do_not_inflate_cycles(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("gate", teachback=True)
    board.update(coder, "gate", status="in_progress", metadata={"teachback_submit": _teachback()})
    for reason in ("first", "edited", "edited again"):
        rejection = {**_rejection(1), "reason": reason}
        result = board.update(board.lead, "gate", metadata={"teachback_rejection": rejection})
    assert result["rejection_cycles"] == 1
    assert result["meta_block"] is False
    board.update(
        coder,
        "gate",
        metadata={"teachback_submit": _teachback("revised"), "revision_number": 2},
    )
    second = board.update(board.lead, "gate", metadata={"teachback_rejection": _rejection(2)})
    assert second["rejection_cycles"] == 2


def test_variety_resolver_falls_through_in_canonical_precedence(board: BoardHarness) -> None:
    coder = board.member()
    variants = (
        {"variety": {"total": "invalid", "score": 11}},
        {"variety": {"total": "invalid", "score": "invalid"}, "variety_score": 11},
        {"variety": {"novelty": 3, "scope": 3, "uncertainty": 3, "risk": 2}},
    )
    for index, metadata in enumerate(variants):
        gate_id = f"gate-{index}"
        work_id = f"work-{index}"
        board.create_task(gate_id, teachback=True)
        board.create_task(work_id, metadata=metadata, blocked_by=[gate_id])
        _error(
            call_tool(
                "pact_task_update",
                {**coder, "task_id": gate_id, "metadata": {"teachback_submit": _teachback()}},
                board.options,
            ),
            "missing_reasoning_reconstruction",
        )
    board.create_task("low-gate", teachback=True)
    board.create_task(
        "low-work",
        metadata={"variety": {"total": "invalid", "score": 6}, "variety_score": 16},
        blocked_by=["low-gate"],
    )
    board.update(coder, "low-gate", metadata={"teachback_submit": _teachback()})
    board.update(board.lead, "low-gate", status="completed")


def test_variety_is_read_from_the_work_task_before_gate_metadata(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("gate", teachback=True, metadata={"variety": {"total": 6}})
    board.create_task(
        "work",
        metadata={"variety": {"total": "invalid", "score": 11}},
        blocked_by=["gate"],
    )
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "gate", "metadata": {"teachback_submit": _teachback()}},
            board.options,
        ),
        "missing_reasoning_reconstruction",
    )


def test_same_profile_members_have_distinct_protected_inboxes(board: BoardHarness) -> None:
    coder = board.member("coder")
    clone = board.member("clone")
    for recipient in ("coder", "clone"):
        _ok(
            call_tool(
                "pact_message_send",
                {**board.lead, "to": recipient, "message": f"for {recipient}"},
                board.options,
            )
        )
    with pytest.raises(BoardError) as ambiguous:
        drain_session(board.options.state_root, str(board.project), "session-a", "pact-backend-coder")
    assert ambiguous.value.code == "hook_binding_ambiguous"
    coder_drain = drain_session(
        board.options.state_root,
        str(board.project),
        "session-a",
        "pact-backend-coder",
        member_name="coder",
    )
    assert [message["text"] for message in coder_drain["messages"]] == ["for coder"]
    acknowledge_session(
        board.options.state_root,
        str(board.project),
        "session-a",
        "pact-backend-coder",
        [message["id"] for message in coder_drain["messages"]],
        member_name="coder",
    )
    clone_drain = drain_session(
        board.options.state_root,
        str(board.project),
        "session-a",
        "pact-backend-coder",
        member_name="clone",
    )
    assert [message["text"] for message in clone_drain["messages"]] == ["for clone"]
    assert _ok(call_tool("pact_message_list", coder, board.options))["messages"] == []
    assert len(_ok(call_tool("pact_message_list", clone, board.options))["messages"]) == 1


def test_real_m4_drain_accepts_plain_messages_and_duplicate_profiles(board: BoardHarness) -> None:
    board.member("coder")
    board.member("clone")
    for recipient in ("coder", "clone"):
        sent = _ok(
            call_tool(
                "pact_message_send",
                {**board.lead, "to": recipient, "message": f"accept {recipient}"},
                board.options,
            )
        )["message"]
        assert sent["payload"] == {}
    host_root = Path(
        os.environ.get(
            "PACT_KIMI_HOST_ROOT",
            str(Path(__file__).resolve().parents[2] / "adapters" / "kimi-code"),
        )
    )
    assert (host_root / "pact_kimi" / "board.py").is_file()
    script = r'''
import json, sys, time
from types import SimpleNamespace
from pact_kimi.board import acknowledge, context_documents, drain
root, project, session = sys.argv[1:4]
config = SimpleNamespace(state_root=root, python=sys.executable)
native = {"cwd": project, "session_id": session}
results = {}
for member in ("coder", "clone"):
    actor = {"role": "teammate", "type": "pact-backend-coder", "board_member": member}
    messages = drain(config, native, actor, member_name=member, deadline=time.monotonic() + 10)
    results[member] = messages
    assert len(messages) == 1
    assert messages[0]["payload"] == {}
    assert messages[0]["text"] == f"accept {member}"
    assert len(context_documents(messages)) == 1
    acknowledge(config, native, actor, [messages[0]["id"]], member_name=member, deadline=time.monotonic() + 10)
for member in ("coder", "clone"):
    actor = {"role": "teammate", "type": "pact-backend-coder", "board_member": member}
    assert drain(config, native, actor, member_name=member, deadline=time.monotonic() + 10) == []
print(json.dumps(results))
'''
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join((source, str(host_root)))
    completed = subprocess.run(
        [sys.executable, "-c", script, str(board.options.state_root), str(board.project), "session-a"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    results = json.loads(completed.stdout)
    assert results["coder"][0]["text"] == "accept coder"
    assert results["clone"][0]["text"] == "accept clone"


def test_nested_malformed_state_returns_structured_error_and_stdio_survives(board: BoardHarness) -> None:
    from pact_harness.mcp.server import McpServer

    state_file = board.state_file()
    state = json.loads(state_file.read_text(encoding="utf-8"))
    team = next(iter(state["teams"].values()))
    team["lead"] = {}
    before = json.dumps(state, sort_keys=True)
    state_file.write_text(before, encoding="utf-8")
    server = McpServer(options=board.options)
    responses = []
    for request_id, method, params in (
        (1, "tools/call", {"name": "pact_team_get", "arguments": board.lead}),
        (2, "ping", None),
    ):
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        responses.append(server.handle(payload))
    assert responses[0]["result"]["isError"] is True
    assert responses[0]["result"]["structuredContent"]["error"]["code"] == "malformed_state"
    assert responses[1]["result"] == {}
    assert state_file.read_text(encoding="utf-8") == before


def test_inbox_sequence_is_monotonic_within_one_second(board: BoardHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    board.member("coder")
    monkeypatch.setattr("pact_harness.mcp.board._now", lambda: "2026-12-12T04:00:00+00:00")
    for index in range(6):
        _ok(
            call_tool(
                "pact_message_send",
                {**board.lead, "to": "coder", "message": str(index)},
                board.options,
            )
        )
    messages = drain_session(
        board.options.state_root,
        str(board.project),
        "session-a",
        "pact-backend-coder",
        member_name="coder",
    )["messages"]
    assert [message["text"] for message in messages] == ["0", "1", "2", "3", "4", "5"]
    assert [message["sequence"] for message in messages] == [1, 2, 3, 4, 5, 6]


def test_vendored_journal_schema_and_harvest_discover_every_revision(board: BoardHarness) -> None:
    from pact_harness import paths

    coder = board.member()
    board.dispatch(coder, "work")
    board.update(coder, "work", status="in_progress", metadata={"handoff": _handoff("v1")})
    board.update(board.lead, "work", metadata={"handoff_rejection": _rejection(1)})
    board.update(coder, "work", metadata={"handoff": _handoff("v2"), "revision_number": 2})
    board.update(board.lead, "work", status="completed")
    task = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "work"}, board.options))
    journal = Path(task["journal_path"])
    lines = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    handoffs = [event for event in lines if event["type"] == "agent_handoff"]
    assert [event["handoff"]["produced"] for event in handoffs] == ["Produced v1", "Produced v2"]
    assert [event["revision_number"] for event in handoffs] == [1, 2]
    env_override = os.environ.get("PACT_PLUGIN_ROOT")
    plugin = paths.resolve_plugin_root(
        env={"PACT_PLUGIN_ROOT": env_override} if env_override else {},
        harness_root=paths.find_harness_root(),
    )
    assert plugin is not None and (plugin / "hooks" / "shared" / "session_journal.py").is_file()
    script = r'''
import json, sys
from shared.handoff_merge import (
    group_events,
    latest_by_ts_then_journal_order,
    positioned,
    store_epochs,
    undivided_contents,
)
from shared.session_journal import _validate_event_schema, read_events_from
journal_dir = sys.argv[1]
events = read_events_from(journal_dir)
assert len(events) >= 4
for event in events:
    valid, reason = _validate_event_schema(event)
    assert valid, (event, reason)
handoffs = [event for event in events if event["type"] == "agent_handoff"]
positioned_events = positioned(events)
groups = group_events(handoffs, positioned_events, store_epochs(positioned_events))
assert len(groups) == 1
group = next(iter(groups.values()))
assert undivided_contents(group) == 2
latest = latest_by_ts_then_journal_order(group)
assert latest["handoff"]["produced"] == "Produced v2"
print(json.dumps({"events": len(events), "revisions": undivided_contents(group)}))
'''
    env = dict(os.environ)
    env["PYTHONPATH"] = str(plugin / "hooks")
    completed = subprocess.run(
        [sys.executable, "-c", script, str(journal.parent)],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["revisions"] == 2


def test_numeric_auto_ids_skip_explicit_and_deleted_ids(board: BoardHarness) -> None:
    board.member()
    board.create_task("1", owner=None)

    def auto_id() -> str:
        return _ok(
            call_tool(
                "pact_task_create",
                {**board.lead, "subject": "Automatic", "description": "Numeric allocation"},
                board.options,
            )
        )["task"]["id"]

    assert auto_id() == "2"
    board.update(board.lead, "2", status="deleted")
    assert auto_id() == "3"
    board.create_task("10", owner=None)
    assert auto_id() == "11"


def test_pending_journal_recovers_without_loss_or_duplicate_events(
    board: BoardHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    coder = board.member()
    board.dispatch(coder, "work")
    board.update(coder, "work", status="in_progress", metadata={"handoff": _handoff("v1")})
    journal = Path(
        _ok(call_tool("pact_task_get", {**board.lead, "task_id": "work"}, board.options))["journal_path"]
    )

    def fail_flush(_directory_fd: int, _state: dict[str, Any]) -> None:
        raise OSError("simulated crash before journal append")

    monkeypatch.setattr("pact_harness.mcp.board.board_journal.flush_pending", fail_flush)
    _error(
        call_tool(
            "pact_task_update",
            {
                **coder,
                "task_id": "work",
                "metadata": {"handoff": _handoff("v2"), "revision_number": 2},
            },
            board.options,
        ),
        "board_io_error",
    )
    assert [json.loads(line)["handoff"]["produced"] for line in journal.read_text().splitlines() if '"agent_handoff"' in line] == ["Produced v1"]
    state_file = board.state_file()
    pending = json.loads(state_file.read_text())["pending_journal"]
    assert len(pending) == 1
    assert pending[0]["handoff"]["produced"] == "Produced v2"

    monkeypatch.undo()
    _ok(call_tool("pact_task_get", {**board.lead, "task_id": "work"}, board.options))
    events = [json.loads(line) for line in journal.read_text().splitlines()]
    assert [event["handoff"]["produced"] for event in events if event["type"] == "agent_handoff"] == [
        "Produced v1",
        "Produced v2",
    ]
    assert json.loads(state_file.read_text())["pending_journal"] == []

    recovered = next(event for event in events if event["type"] == "agent_handoff" and event["revision_number"] == 2)
    state = json.loads(state_file.read_text())
    state["pending_journal"] = [recovered]
    state_file.write_text(json.dumps(state), encoding="utf-8")
    _ok(call_tool("pact_task_get", {**board.lead, "task_id": "work"}, board.options))
    deduplicated = [json.loads(line) for line in journal.read_text().splitlines()]
    assert sum(
        event["type"] == "agent_handoff" and event["event_id"] == recovered["event_id"]
        for event in deduplicated
    ) == 1
    assert json.loads(state_file.read_text())["pending_journal"] == []


def test_dispute_is_system_owned_and_only_accepted_completion_unblocks(board: BoardHarness) -> None:
    coder = board.member()
    board.dispatch(coder, "ordinary")
    board.create_task("dependent", blocked_by=["ordinary"])
    disputed = board.update(coder, "ordinary", status="completed")
    assert disputed["task"]["accepted"] is False
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "ordinary", "metadata": {"completion_disputed": None}},
            board.options,
        ),
        "system_metadata",
    )
    _error(
        call_tool(
            "pact_task_update",
            {
                **coder,
                "task_id": "ordinary",
                "metadata": {"completion_disputed": {"reason": "forged"}},
            },
            board.options,
        ),
        "system_metadata",
    )
    blocked = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "dependent"}, board.options))["task"]
    assert blocked["blocked"] is True
    board.update(coder, "ordinary", metadata={"handoff": _handoff()})
    accepted = board.update(board.lead, "ordinary", status="completed")
    assert accepted["task"]["accepted"] is True
    resolved = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "dependent"}, board.options))["task"]
    assert resolved["blocked"] is False
    assert resolved["blockedBy"] == ["ordinary"]


def test_teammate_subject_rename_cannot_bypass_teachback(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("unpaired")
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "unpaired", "subject": "coder: TEACHBACK temporary"},
            board.options,
        ),
        "subject_immutable",
    )
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "unpaired", "status": "in_progress"},
            board.options,
        ),
        "teachback_required",
    )
    task = _ok(call_tool("pact_task_get", {**coder, "task_id": "unpaired"}, board.options))["task"]
    assert task["subject"] == "Task unpaired"
    assert task["status"] == "pending"


def test_every_linked_work_task_contributes_required_variety_in_both_orders(board: BoardHarness) -> None:
    coder = board.member()
    for order in (("low", "high"), ("high", "low")):
        suffix = "-".join(order)
        gate_id = f"gate-{suffix}"
        board.create_task(gate_id, teachback=True)
        for kind in order:
            variety = 6 if kind == "low" else 11
            board.create_task(
                f"{kind}-{suffix}",
                metadata={"variety": {"total": variety}},
                blocked_by=[gate_id],
            )
        _error(
            call_tool(
                "pact_task_update",
                {**coder, "task_id": gate_id, "metadata": {"teachback_submit": _teachback()}},
                board.options,
            ),
            "missing_reasoning_reconstruction",
        )
        teachback = {**_teachback(), "reasoning_reconstruction": _reconstruction()}
        board.update(coder, gate_id, metadata={"teachback_submit": teachback})
        board.update(board.lead, gate_id, status="completed")
        high_id = f"high-{suffix}"
        started = board.update(coder, high_id, status="in_progress")
        assert started["task"]["status"] == "in_progress"


def test_custom_lead_is_refused_and_real_host_lead_inbox_drains(board: BoardHarness) -> None:
    _error(
        call_tool(
            "pact_team_create",
            {
                "project_dir": str(board.project),
                "session_id": "custom-lead-session",
                "team": "pact-custom-lead",
                "lead_name": "main",
            },
            board.options,
        ),
        "unsupported_lead_name",
    )
    coder = board.member()
    sent = _ok(
        call_tool(
            "pact_message_send",
            {**coder, "to": "team-lead", "message": "lead acceptance wake"},
            board.options,
        )
    )["message"]
    assert sent["payload"] == {}
    host_root = Path(
        os.environ.get(
            "PACT_KIMI_HOST_ROOT",
            str(Path(__file__).resolve().parents[2] / "adapters" / "kimi-code"),
        )
    )
    script = r'''
import json, sys, time
from types import SimpleNamespace
from pact_kimi.board import acknowledge, context_documents, drain
root, project, session = sys.argv[1:4]
config = SimpleNamespace(state_root=root, python=sys.executable)
native = {"cwd": project, "session_id": session}
actor = {"role": "lead", "type": "pact-orchestrator"}
messages = drain(config, native, actor, member_name="team-lead", deadline=time.monotonic() + 10)
assert len(messages) == 1
assert messages[0]["text"] == "lead acceptance wake"
assert messages[0]["payload"] == {}
assert len(context_documents(messages)) == 1
acknowledge(config, native, actor, [messages[0]["id"]], member_name="team-lead", deadline=time.monotonic() + 10)
assert drain(config, native, actor, member_name="team-lead", deadline=time.monotonic() + 10) == []
print(json.dumps(messages))
'''
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join((source, str(host_root)))
    completed = subprocess.run(
        [sys.executable, "-c", script, str(board.options.state_root), str(board.project), "session-a"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)[0]["from"] == "coder"


def test_deleted_and_lead_accepted_tasks_reject_teammate_status_overwrites(board: BoardHarness) -> None:
    coder = board.member()
    other = board.member("other", "pact-qa-engineer")
    board.create_task("deleted", owner=None)
    board.update(board.lead, "deleted", status="deleted")
    for context in (coder, other):
        _error(
            call_tool(
                "pact_task_update",
                {**context, "task_id": "deleted", "status": "completed"},
                board.options,
            ),
            "terminal_state",
        )

    board.dispatch(coder, "accepted")
    board.update(coder, "accepted", status="in_progress", metadata={"handoff": _handoff()})
    board.update(board.lead, "accepted", status="completed")
    board.create_task("dependent", blocked_by=["accepted"])
    for context, status in ((other, "completed"), (coder, "pending"), (coder, "in_progress")):
        _error(
            call_tool(
                "pact_task_update",
                {**context, "task_id": "accepted", "status": status},
                board.options,
            ),
            "accepted_terminal",
        )
    accepted = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "accepted"}, board.options))["task"]
    dependent = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "dependent"}, board.options))["task"]
    assert accepted["accepted"] is True
    assert dependent["blocked"] is False


def test_teammate_cannot_reclassify_work_as_signal_to_start_or_complete(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("ordinary")
    for status in ("in_progress", "completed"):
        _error(
            call_tool(
                "pact_task_update",
                {
                    **coder,
                    "task_id": "ordinary",
                    "status": status,
                    "metadata": {"completion_type": "signal", "type": "blocker"},
                },
                board.options,
            ),
            "classification_immutable",
        )
    task = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "ordinary"}, board.options))["task"]
    assert task["status"] == "pending"
    assert task["accepted"] is False
    assert task["metadata"] == {}


def test_accepted_submissions_cannot_be_replaced_or_removed_by_teammates(board: BoardHarness) -> None:
    coder = board.member()
    board.dispatch(coder, "work")
    _error(
        call_tool(
            "pact_task_update",
            {
                **coder,
                "task_id": "work-gate",
                "metadata": {"teachback_submit": _teachback("unreviewed"), "revision_number": 2},
            },
            board.options,
        ),
        "accepted_submission",
    )
    board.update(coder, "work", status="in_progress", metadata={"handoff": _handoff("reviewed")})
    board.update(board.lead, "work", status="completed")
    board.create_task("dependent", blocked_by=["work"])
    for metadata in (
        {"handoff": None, "revision_number": 2},
        {"handoff": _handoff("unreviewed"), "revision_number": 2},
    ):
        _error(
            call_tool(
                "pact_task_update",
                {**coder, "task_id": "work", "metadata": metadata},
                board.options,
            ),
            "accepted_submission",
        )
    work = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "work"}, board.options))["task"]
    dependent = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "dependent"}, board.options))["task"]
    assert work["metadata"]["handoff"]["produced"] == "Produced reviewed"
    assert work["accepted"] is True
    assert dependent["blocked"] is False


def test_accepted_review_is_revalidated_for_mutation_and_late_high_siblings(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("mutate-gate", teachback=True)
    board.create_task("mutate-work", metadata={"variety": {"total": 6}}, blocked_by=["mutate-gate"])
    board.update(coder, "mutate-gate", metadata={"teachback_submit": _teachback()})
    board.update(board.lead, "mutate-gate", status="completed")
    board.update(coder, "mutate-work", metadata={"variety": {"total": 16}})
    for context, changes, expected in (
        (coder, {"status": "in_progress"}, "teachback_not_accepted"),
        (board.lead, {"status": "completed"}, "missing_reasoning_reconstruction"),
    ):
        _error(
            call_tool(
                "pact_task_update",
                {**context, "task_id": "mutate-work" if context is coder else "mutate-gate", **changes},
                board.options,
            ),
            expected,
        )

    board.create_task("late-gate", teachback=True)
    board.create_task("late-low", metadata={"variety": {"total": 6}}, blocked_by=["late-gate"])
    board.update(coder, "late-gate", metadata={"teachback_submit": _teachback()})
    board.update(board.lead, "late-gate", status="completed")
    board.create_task("late-high", metadata={"variety": {"total": 16}}, blocked_by=["late-gate"])
    _error(
        call_tool(
            "pact_task_update",
            {**coder, "task_id": "late-high", "status": "in_progress"},
            board.options,
        ),
        "teachback_not_accepted",
    )


def test_cross_owner_dependency_mirrors_require_lead_in_both_directions(board: BoardHarness) -> None:
    coder = board.member()
    board.member("other", "pact-qa-engineer")
    board.create_task("owned", owner="coder")
    board.create_task("foreign", owner="other")
    for field in ("addBlockedBy", "addBlocks"):
        _error(
            call_tool(
                "pact_task_update",
                {**coder, "task_id": "owned", field: ["foreign"]},
                board.options,
            ),
            "cross_owner_wiring",
        )
    owned = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "owned"}, board.options))["task"]
    foreign = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "foreign"}, board.options))["task"]
    assert owned["blockedBy"] == [] and owned["blocks"] == []
    assert foreign["blockedBy"] == [] and foreign["blocks"] == []
    board.update(board.lead, "owned", addBlocks=["foreign"])
    assert _ok(call_tool("pact_task_get", {**board.lead, "task_id": "foreign"}, board.options))["task"]["blockedBy"] == ["owned"]


def test_deleted_tasks_reject_rejection_and_same_call_delete_reject(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("deleted")
    board.update(coder, "deleted", metadata={"handoff": _handoff()})
    board.update(board.lead, "deleted", status="deleted")
    _error(
        call_tool(
            "pact_task_update",
            {**board.lead, "task_id": "deleted", "metadata": {"handoff_rejection": _rejection(1)}},
            board.options,
        ),
        "terminal_state",
    )
    assert _ok(call_tool("pact_task_get", {**board.lead, "task_id": "deleted"}, board.options))["task"]["status"] == "deleted"

    board.create_task("same-call")
    board.update(coder, "same-call", metadata={"handoff": _handoff()})
    _error(
        call_tool(
            "pact_task_update",
            {
                **board.lead,
                "task_id": "same-call",
                "status": "deleted",
                "metadata": {"handoff_rejection": _rejection(1)},
            },
            board.options,
        ),
        "terminal_state",
    )
    same_call = _ok(call_tool("pact_task_get", {**board.lead, "task_id": "same-call"}, board.options))["task"]
    assert same_call["status"] == "pending"
    assert same_call["rejection_cycles"] == 0


def test_foreign_teammate_can_complete_lead_created_signal(board: BoardHarness) -> None:
    board.member("coder")
    other = board.member("other", "pact-qa-engineer")
    board.create_task(
        "signal",
        owner="coder",
        metadata={"completion_type": "signal", "type": "blocker"},
    )
    completed = board.update(other, "signal", status="completed")
    assert completed["disputed"] is False
    assert completed["task"]["accepted"] is True
    team = _ok(call_tool("pact_team_get", board.lead, board.options))["team"]
    other_id = next(member["id"] for member in team["members"] if member["name"] == "other")
    assert completed["task"]["accepted_by"] == other_id


def _m4_drain_ack(board: BoardHarness, member: str = "coder") -> dict[str, Any]:
    host_root = Path(
        os.environ.get(
            "PACT_KIMI_HOST_ROOT",
            str(Path(__file__).resolve().parents[2] / "adapters" / "kimi-code"),
        )
    )
    script = r'''
import json, sys, time
from types import SimpleNamespace
from pact_kimi.board import acknowledge, context_documents, drain
root, project, session, member = sys.argv[1:5]
config = SimpleNamespace(state_root=root, python=sys.executable)
native = {"cwd": project, "session_id": session}
actor = {"role": "teammate", "type": "pact-backend-coder"}
deadline = time.monotonic() + 30
messages = drain(config, native, actor, member_name=member, deadline=deadline)
documents = context_documents(messages)
acknowledge(config, native, actor, [message["id"] for message in messages], member_name=member, deadline=deadline)
assert drain(config, native, actor, member_name=member, deadline=deadline) == []
print(json.dumps({"messages": messages, "document_bytes": [len(document.encode("utf-8")) for document in documents]}))
'''
    env = dict(os.environ)
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = os.pathsep.join((source, str(host_root)))
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(board.options.state_root),
            str(board.project),
            "session-a",
            member,
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_real_m4_exact_256kib_and_oversize_rejection_recovers(board: BoardHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    from pact_harness.mcp.board import HOST_MESSAGE_MAX_BYTES, _message_identity

    board.member()
    monkeypatch.setattr("pact_harness.mcp.board._now", lambda: "2026-12-12T08:00:00+00:00")
    team_id = board.created["team"]["id"]
    message_id = _message_identity(team_id, 1)
    host_document = {
        "id": message_id,
        "from": "team-lead",
        "message": "boundary",
        "text": "boundary",
        "payload": {"pad": ""},
        "task_id": None,
        "timestamp": "2026-12-12T08:00:00+00:00",
    }
    overhead = len(json.dumps(host_document, ensure_ascii=True, separators=(",", ":")).encode("utf-8"))
    padding = HOST_MESSAGE_MAX_BYTES - overhead
    sent = _ok(
        call_tool(
            "pact_message_send",
            {**board.lead, "to": "coder", "message": "boundary", "payload": {"pad": "x" * padding}},
            board.options,
        )
    )["message"]
    assert sent["id"] == message_id
    for payload in ({"pad": "x" * (padding + 1)}, {"pad": "x" * (9 * 1024 * 1024)}):
        _error(
            call_tool(
                "pact_message_send",
                {**board.lead, "to": "coder", "message": "too large", "payload": payload},
                board.options,
            ),
            "message_too_large",
        )
    assert len(_ok(call_tool("pact_message_list", board.lead, board.options))["messages"]) == 0
    drained = _m4_drain_ack(board)
    assert drained["document_bytes"] == [HOST_MESSAGE_MAX_BYTES]
    assert drained["messages"][0]["id"] == message_id
    _ok(call_tool("pact_message_send", {**board.lead, "to": "coder", "message": "recovered"}, board.options))
    recovered = _m4_drain_ack(board)
    assert [message["text"] for message in recovered["messages"]] == ["recovered"]


def test_real_m4_aggregate_rejection_backpressures_then_recovers_without_loss(board: BoardHarness) -> None:
    board.member()
    accepted = 0
    for _index in range(40):
        result = call_tool(
            "pact_message_send",
            {
                **board.lead,
                "to": "coder",
                "message": "aggregate",
                "payload": {"pad": "x" * 250000},
            },
            board.options,
        )
        if result["isError"]:
            _error(result, "inbox_limit")
            break
        accepted += 1
    else:
        raise AssertionError("aggregate outbox exceeded 8 MiB without backpressure")
    assert accepted > 0
    assert len(_ok(call_tool("pact_message_list", board.lead, board.options))["messages"]) == 0
    drained = _m4_drain_ack(board)
    assert len(drained["messages"]) == accepted
    assert all(0 < size <= 256 * 1024 for size in drained["document_bytes"])
    _ok(call_tool("pact_message_send", {**board.lead, "to": "coder", "message": "after recovery"}, board.options))
    recovered = _m4_drain_ack(board)
    assert [message["text"] for message in recovered["messages"]] == ["after recovery"]


def test_deleted_gate_does_not_block_accepted_replacement(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("old-gate", teachback=True)
    board.create_task("work", blocked_by=["old-gate"])
    board.update(board.lead, "old-gate", status="deleted")
    board.create_task("replacement-gate", teachback=True)
    board.update(board.lead, "work", addBlockedBy=["replacement-gate"])
    board.update(coder, "replacement-gate", metadata={"teachback_submit": _teachback()})
    board.update(board.lead, "replacement-gate", status="completed")
    work = _ok(call_tool("pact_task_get", {**coder, "task_id": "work"}, board.options))["task"]
    assert work["blocked"] is False
    assert work["claimable"] is True
    started = board.update(coder, "work", status="in_progress")
    assert started["task"]["status"] == "in_progress"


def test_max_numeric_id_remains_addressable_and_auto_exhaustion_is_atomic(board: BoardHarness) -> None:
    maximum = "9" * 64
    board.create_task(maximum, owner=None)
    fetched = _ok(call_tool("pact_task_get", {**board.lead, "task_id": maximum}, board.options))["task"]
    assert fetched["id"] == maximum
    updated = board.update(board.lead, maximum, description="Updated maximum numeric task")
    assert updated["task"]["description"] == "Updated maximum numeric task"
    before = json.loads(board.state_file().read_text(encoding="utf-8"))
    _error(
        call_tool(
            "pact_task_create",
            {**board.lead, "subject": "Exhausted", "description": "Must fail before mutation"},
            board.options,
        ),
        "numeric_id_exhausted",
    )
    after = json.loads(board.state_file().read_text(encoding="utf-8"))
    assert after == before


def test_real_m4_exact_8mib_framed_drain_ack_and_resend(board: BoardHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    from pact_harness.mcp.board import HOST_DRAIN_MAX_BYTES, _message_identity, _serialized_size

    coder = board.member()
    monkeypatch.setattr("pact_harness.mcp.board._now", lambda: "2026-12-12T09:00:00+00:00")
    for _index in range(33):
        _ok(
            call_tool(
                "pact_message_send",
                {**board.lead, "to": "coder", "message": "bulk", "payload": {"pad": "x" * 250000}},
                board.options,
            )
        )
    base = _ok(call_tool("pact_message_list", coder, board.options))
    team = _ok(call_tool("pact_team_get", board.lead, board.options))["team"]
    coder_id = next(member["id"] for member in team["members"] if member["name"] == "coder")
    sequence = 34
    record = {
        "id": _message_identity(team["id"], sequence),
        "sequence": sequence,
        "from": "team-lead",
        "from_id": team["lead"]["id"],
        "to": "coder",
        "to_id": coder_id,
        "message": "boundary",
        "text": "boundary",
        "summary": None,
        "task_id": None,
        "payload": {"pad": ""},
        "timestamp": "2026-12-12T09:00:00+00:00",
        "type": "message",
        "acknowledged_at": None,
    }
    augmented = {
        **base,
        "messages": [*base["messages"], record],
        "count": base["count"] + 1,
        "unread": base["unread"] + 1,
        "team": team["name"],
        "recipient": "coder",
        "profile": "pact-backend-coder",
        "member_name": "coder",
    }
    padding = HOST_DRAIN_MAX_BYTES - 1 - _serialized_size(augmented)
    assert 0 < padding < 256 * 1024
    _ok(
        call_tool(
            "pact_message_send",
            {**board.lead, "to": "coder", "message": "boundary", "payload": {"pad": "x" * padding}},
            board.options,
        )
    )
    exact = _ok(call_tool("pact_message_list", coder, board.options))
    exact.update({"team": "pact-demo", "recipient": "coder", "profile": "pact-backend-coder", "member_name": "coder"})
    assert _serialized_size(exact) == HOST_DRAIN_MAX_BYTES - 1
    _error(
        call_tool("pact_message_send", {**board.lead, "to": "coder", "message": "overflow"}, board.options),
        "inbox_limit",
    )
    drained = _m4_drain_ack(board)
    assert len(drained["messages"]) == 34
    _ok(call_tool("pact_message_send", {**board.lead, "to": "coder", "message": "framing recovered"}, board.options))
    recovered = _m4_drain_ack(board)
    assert [message["text"] for message in recovered["messages"]] == ["framing recovered"]


def test_deleted_high_work_does_not_constrain_low_replacement(board: BoardHarness) -> None:
    coder = board.member()
    board.create_task("gate", teachback=True)
    board.create_task("high-work", metadata={"variety": {"total": 16}}, blocked_by=["gate"])
    board.update(board.lead, "high-work", status="deleted")
    board.create_task("low-work", metadata={"variety": {"total": 6}}, blocked_by=["gate"])
    submitted = board.update(coder, "gate", metadata={"teachback_submit": _teachback()})
    assert submitted["task"]["metadata"]["teachback_submit"]["understanding"] == "Understand initial"
    board.update(board.lead, "gate", status="completed")
    started = board.update(coder, "low-work", status="in_progress")
    assert started["task"]["status"] == "in_progress"
