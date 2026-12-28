"""Antigravity MCP PACT board lifecycle, isolation, bridge adoption, and stdio transport.

Location: python/tests/test_antigravity_board.py
Summary: Verifies the generalized MCP PACT board under ``namespace="antigravity"``
         (full tool lifecycle, teachback/HANDOFF validation, canonical journal,
         drain/ack roundtrips, strict namespace & digest isolation, path-traversal
         rejection, Antigravity-only LegacyTransaction adoption of bridge-mirrored
         team configs, and real stdio MCP server routing).
Used by: pytest (Wave 1 WS-2 and full regression suite).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pact_harness.mcp import board_journal
from pact_harness.mcp.board import (
    Board,
    BoardError,
    _canonical_project,
    _hook_binding_key,
    _member_identity,
    _message_identity,
    _team_identity,
    acknowledge_session,
    drain_session,
)
from pact_harness.mcp.board_legacy import LegacyTransaction
from pact_harness.mcp.board_tools import call_board_tool
from pact_harness.mcp.tools import ToolOptions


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


def _teachback(marker: str = "initial", *, include_reconstruction: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "understanding": f"Understand {marker}",
        "most_likely_wrong": "A boundary could be wrong",
        "least_confident_item": "The integration assumption",
        "first_action": "Confirm the interface",
        "variety_acknowledgment": {
            "rationale_articulates_this_dispatch": "yes",
        },
    }
    if include_reconstruction:
        payload["reasoning_reconstruction"] = {
            "decision_attribution": "The lead chose namespace isolation for containment",
            "assumption_trace": "Antigravity and Kimi Code run in separate namespaces",
            "contingency_clause": "Use explicit legacy_root if sharing a state root",
        }
    return payload


def _handoff(marker: str = "implementation") -> dict[str, Any]:
    return {
        "produced": f"Produced {marker}",
        "decisions": "Kept durable raw evidence under antigravity namespace",
        "reasoning_chain": "Evidence supports recovery and canonical harvest",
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


def _write_bridge_team(
    state_root: Path,
    team_name: str,
    *,
    session_id: str = "bridge-session",
    mirrored_by: str | None = "antigravity-bridge",
    cwd: str | Path | None = None,
    config_name: str | None = None,
    extra_entries: bool = True,
) -> Path:
    teams_dir = state_root / "teams"
    team_dir = teams_dir / team_name
    team_dir.mkdir(parents=True, exist_ok=True)
    teams_dir.chmod(0o700)
    team_dir.chmod(0o700)
    lead_member: dict[str, Any] = {
        "agentId": f"team-lead@{team_name}",
        "name": "team-lead",
        "agentType": "team-lead",
        "joinedAt": 1734500000000,
        "backendType": "in-process",
    }
    if cwd is not None:
        lead_member["cwd"] = str(cwd)
    payload: dict[str, Any] = {
        "name": team_name if config_name is None else config_name,
        "createdAt": 1734500000000,
        "leadAgentId": f"team-lead@{team_name}",
        "leadSessionId": session_id,
        "members": [lead_member],
    }
    if mirrored_by is not None:
        payload["mirroredBy"] = mirrored_by
    config_path = team_dir / "config.json"
    config_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    config_path.chmod(0o600)
    if extra_entries:
        (team_dir / ".config.lock").write_bytes(b"")
        (team_dir / ".config.lock").chmod(0o600)
        inboxes_dir = team_dir / "inboxes"
        inboxes_dir.mkdir(exist_ok=True)
        inboxes_dir.chmod(0o700)
        inbox_file = inboxes_dir / "team-lead.json"
        inbox_file.write_text('{"name":"team-lead","messages":[]}\n', encoding="utf-8")
        inbox_file.chmod(0o600)
    return config_path


@pytest.fixture(autouse=True)
def hermetic_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home-sentinel"
    agy_config = tmp_path / "agy-config-sentinel"
    pact_home = tmp_path / "pact-home"
    for directory in (home, agy_config, pact_home):
        directory.mkdir()
    for var in list(os.environ):
        if var == "PACT_GH":
            continue
        if var.startswith(("AGY_", "ANTIGRAVITY_", "DSH_", "CLAUDE_", "KIMI_", "PACT_")):
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_config))
    monkeypatch.setenv("PACT_HOME", str(pact_home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(pact_home))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    yield SimpleNamespace(home=home, agy_config=agy_config, pact_home=pact_home)
    assert list(home.iterdir()) == []
    assert list(agy_config.iterdir()) == []


def test_full_lifecycle_via_call_board_tool_and_canonical_journal(tmp_path: Path) -> None:
    project = tmp_path / "project-ag"
    project.mkdir()
    state_root = tmp_path / "pact-home"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)

    # Unsupported non-team-lead identity uses host-agnostic error message.
    bad_lead = _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "session-ag-1",
                "team": "pact-ag",
                "lead_name": "main",
            },
            options,
        ),
        "unsupported_lead_name",
    )
    assert "host lead identity must be team-lead" in bad_lead["message"]
    assert "Kimi" not in bad_lead["message"]

    created = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "session-ag-1",
                "team": "pact-ag",
            },
            options,
        )
    )
    project_id = created["project_id"]
    state_file = state_root / "antigravity" / "board" / "projects" / project_id / "state.json"
    assert state_file.is_file()
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(state_file.parent.stat().st_mode) == 0o700
    assert (state_root / "antigravity" / "legacy-project.json").is_file()
    assert not (state_root / "kimi-code").exists()

    lead = {
        "project_dir": str(project),
        "session_id": "session-ag-1",
        "team": "pact-ag",
        "actor": {
            "role": "lead",
            "name": created["actor"]["name"],
            "token": created["token"],
        },
    }

    added = _ok(
        call_board_tool(
            "pact_member_add",
            {**lead, "name": "coder", "agent_type": "pact-backend-coder"},
            options,
        )
    )
    coder = {
        **lead,
        "actor": {
            "role": "teammate",
            "name": added["actor"]["name"],
            "token": added["token"],
        },
    }
    team_view = _ok(call_board_tool("pact_team_get", lead, options))["team"]
    assert [m["name"] for m in team_view["members"]] == ["coder"]

    # Member remove and reactivate preserves audit history.
    removed = _ok(call_board_tool("pact_member_remove", {**lead, "name": "coder"}, options))
    assert removed["removed"]["active"] is False
    readded = _ok(
        call_board_tool(
            "pact_member_add",
            {**lead, "name": "coder", "agent_type": "pact-backend-coder"},
            options,
        )
    )
    coder["actor"]["token"] = readded["token"]

    # High-variety Task A/B teachback and 6-field HANDOFF format validation
    # (5 required keys with non-empty produced; reasoning_chain optional).
    _ok(
        call_board_tool(
            "pact_task_create",
            {
                **lead,
                "task_id": "task-a",
                "subject": "coder: TEACHBACK for task-b",
                "description": "Teachback gate for high-variety task",
                "owner": "coder",
            },
            options,
        )
    )
    _ok(
        call_board_tool(
            "pact_task_create",
            {
                **lead,
                "task_id": "task-b",
                "subject": "Implement Antigravity board",
                "description": "Deliver generalized board",
                "owner": "coder",
                "metadata": {"variety": {"total": 13}},
                "blockedBy": ["task-a"],
            },
            options,
        )
    )

    _error(
        call_board_tool(
            "pact_task_update",
            {**coder, "task_id": "task-a", "metadata": {"teachback_submit": _teachback()}},
            options,
        ),
        "missing_reasoning_reconstruction",
    )
    _ok(
        call_board_tool(
            "pact_task_update",
            {
                **coder,
                "task_id": "task-a",
                "status": "in_progress",
                "metadata": {
                    "teachback_submit": _teachback(include_reconstruction=True),
                    "intentional_wait": _wait(),
                },
            },
            options,
        )
    )
    _ok(call_board_tool("pact_task_update", {**lead, "task_id": "task-a", "status": "completed"}, options))
    _ok(call_board_tool("pact_task_update", {**coder, "task_id": "task-b", "status": "in_progress"}, options))

    _error(
        call_board_tool(
            "pact_task_update",
            {**coder, "task_id": "task-b", "metadata": {"handoff": {"produced": "incomplete"}}},
            options,
        ),
        "invalid_handoff",
    )
    # COLD-R98-S1: exact HANDOFF validation boundaries —
    # (a) omitting any of the 5 required keys is rejected,
    # (b) empty/whitespace-only produced is rejected.
    for missing_key in ("produced", "decisions", "uncertainty", "integration", "open_questions"):
        missing_payload = _handoff("missing-required")
        missing_payload.pop(missing_key)
        missing_err = _error(
            call_board_tool(
                "pact_task_update",
                {**coder, "task_id": "task-b", "metadata": {"handoff": missing_payload}},
                options,
            ),
            "invalid_handoff",
        )
        assert missing_key in missing_err["message"]
    for blank_produced in ("", "   \t\n  "):
        blank_payload = {**_handoff("blank-produced"), "produced": blank_produced}
        blank_err = _error(
            call_board_tool(
                "pact_task_update",
                {**coder, "task_id": "task-b", "metadata": {"handoff": blank_payload}},
                options,
            ),
            "invalid_handoff",
        )
        assert "produced" in blank_err["message"]
    # R99-TST-N3: non-string produced (e.g. int 123) must be rejected with invalid_handoff.
    for non_str_produced in (123, ["list-produced"], None):
        non_str_payload = {**_handoff("non-str-produced"), "produced": non_str_produced}
        non_str_err = _error(
            call_board_tool(
                "pact_task_update",
                {**coder, "task_id": "task-b", "metadata": {"handoff": non_str_payload}},
                options,
            ),
            "invalid_handoff",
        )
        assert "produced" in non_str_err["message"]
    _ok(
        call_board_tool(
            "pact_task_update",
            {**coder, "task_id": "task-b", "metadata": {"handoff": _handoff("v1")}},
            options,
        )
    )
    accepted = _ok(
        call_board_tool("pact_task_update", {**lead, "task_id": "task-b", "status": "completed"}, options)
    )
    assert accepted["task"]["accepted"] is True

    # Canonical session-journal.jsonl lands under antigravity/board/projects/<hash>/sessions/<sid>/.
    fetched = _ok(call_board_tool("pact_task_get", {**lead, "task_id": "task-b"}, options))
    journal_path = Path(fetched["journal_path"])
    expected_dir = board_journal.session_directory(
        state_root, project_id, "session-ag-1", namespace="antigravity"
    )
    assert journal_path == expected_dir / "session-journal.jsonl"
    assert journal_path.is_file()
    assert stat.S_IMODE(journal_path.stat().st_mode) == 0o600
    events = [json.loads(line) for line in journal_path.read_text(encoding="utf-8").splitlines()]
    assert any(event["type"] == "task_created" and event["task_id"] == "task-b" for event in events)
    handoffs = [event for event in events if event["type"] == "agent_handoff"]
    assert len(handoffs) == 1
    assert handoffs[0]["handoff"]["produced"] == "Produced v1"
    assert handoffs[0]["handoff"]["reasoning_chain"] == "Evidence supports recovery and canonical harvest"

    # Message send, list, and ack lifecycle.
    sent = _ok(
        call_board_tool(
            "pact_message_send",
            {
                **coder,
                "to": "team-lead",
                "message": "[coder->team-lead] HANDOFF ready",
                "task_id": "task-b",
                "payload": _handoff("v1"),
            },
            options,
        )
    )["message"]
    inbox = _ok(call_board_tool("pact_message_list", lead, options))
    assert [msg["id"] for msg in inbox["messages"]] == [sent["id"]]
    _ok(call_board_tool("pact_message_ack", {**lead, "message_ids": [sent["id"]]}, options))
    assert _ok(call_board_tool("pact_message_list", lead, options))["messages"] == []

    # COLD-R98-S1 (c): submitting the 5 required keys with reasoning_chain omitted
    # and empty strings on non-produced keys is accepted and writes canonical agent_handoff.
    _ok(
        call_board_tool(
            "pact_task_create",
            {
                **lead,
                "task_id": "task-c",
                "subject": "Verify optional reasoning_chain HANDOFF boundary",
                "description": "Accept 5 required keys with non-empty produced and omitted reasoning_chain",
                "owner": "coder",
                "blockedBy": ["task-a"],
            },
            options,
        )
    )
    _ok(call_board_tool("pact_task_update", {**coder, "task_id": "task-c", "status": "in_progress"}, options))
    minimal_handoff = {
        "produced": "Produced minimal 5-key handoff",
        "decisions": "",
        "uncertainty": "",
        "integration": "",
        "open_questions": "",
    }
    _ok(
        call_board_tool(
            "pact_task_update",
            {**coder, "task_id": "task-c", "metadata": {"handoff": minimal_handoff}},
            options,
        )
    )
    accepted_c = _ok(
        call_board_tool("pact_task_update", {**lead, "task_id": "task-c", "status": "completed"}, options)
    )
    assert accepted_c["task"]["accepted"] is True
    updated_events = [json.loads(line) for line in journal_path.read_text(encoding="utf-8").splitlines()]
    task_c_handoffs = [
        event
        for event in updated_events
        if event["type"] == "agent_handoff" and event["task_id"] == "task-c"
    ]
    assert len(task_c_handoffs) == 1
    assert task_c_handoffs[0]["handoff"] == minimal_handoff
    assert "reasoning_chain" not in task_c_handoffs[0]["handoff"]


def test_drain_and_acknowledge_session_roundtrip_antigravity(tmp_path: Path) -> None:
    project = tmp_path / "project-drain"
    project.mkdir()
    state_root = tmp_path / "pact-home"
    board = Board(state_root, namespace="antigravity")
    created = board.create_team(project, "session-drain", "pact-ag")
    lead = {
        "project_dir": str(project),
        "session_id": "session-drain",
        "team": "pact-ag",
        "actor": {"role": "lead", "name": "team-lead", "token": created["token"]},
    }
    coder_a_added = board.add_member(lead, "coder-a", "pact-backend-coder")
    board.add_member(lead, "coder-b", "pact-backend-coder")
    coder_a = {
        **lead,
        "actor": {"role": "teammate", "name": "coder-a", "token": coder_a_added["token"]},
    }

    msg_a = board.send_message(lead, to="coder-a", message="Task for coder-a", payload={"slot": "a"})["message"]
    msg_b = board.send_message(lead, to="coder-b", message="Task for coder-b", payload={"slot": "b"})["message"]
    msg_lead = board.send_message(coder_a, to="team-lead", message="Report from coder-a")["message"]

    with pytest.raises(BoardError) as ambiguous:
        drain_session(
            state_root,
            project,
            "session-drain",
            "pact-backend-coder",
            namespace="antigravity",
        )
    assert ambiguous.value.code == "hook_binding_ambiguous"

    drained_a = drain_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        member_name="coder-a",
        namespace="antigravity",
    )
    assert drained_a["team"] == "pact-ag"
    assert drained_a["recipient"] == "coder-a"
    assert drained_a["member_name"] == "coder-a"
    assert drained_a["profile"] == "pact-backend-coder"
    assert [m["id"] for m in drained_a["messages"]] == [msg_a["id"]]
    assert drained_a["messages"][0]["payload"] == {"slot": "a"}

    # Pass tuple to verify Sequence[str] support.
    acked = acknowledge_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        (msg_a["id"],),
        member_name="coder-a",
        namespace="antigravity",
    )
    assert acked == {"acknowledged": [msg_a["id"]], "count": 1}

    # coder-a is now empty while coder-b and team-lead retain their unread messages.
    assert (
        drain_session(
            state_root,
            project,
            "session-drain",
            "pact-backend-coder",
            member_name="coder-a",
            namespace="antigravity",
        )["messages"]
        == []
    )
    drained_b = drain_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        member_name="coder-b",
        namespace="antigravity",
    )
    assert [m["id"] for m in drained_b["messages"]] == [msg_b["id"]]

    drained_lead = drain_session(
        state_root,
        project,
        "session-drain",
        "pact-orchestrator",
        member_name="team-lead",
        namespace="antigravity",
    )
    assert [m["id"] for m in drained_lead["messages"]] == [msg_lead["id"]]

    # Kimi namespace cannot see Antigravity's board state.
    with pytest.raises(BoardError) as wrong_ns:
        drain_session(
            state_root,
            project,
            "session-drain",
            "pact-orchestrator",
            member_name="team-lead",
            namespace="kimi-code",
        )
    assert wrong_ns.value.code == "state_not_found"

    # R101-SEC-B1: Board.send_message() with lone UTF-16 surrogates ("\ud800"/"\udcff")
    # persists valid UTF-8 with "\ufffd" (no UnicodeEncodeError), drains/acks cleanly,
    # and task/journal/legacy writes scrub lone surrogates cleanly.
    msg_sur = board.send_message(
        lead,
        to="coder-a",
        message="Surrogate \ud800 body",
        summary="Summary \udcff",
        payload={"nested": "val \ud800"},
    )["message"]
    assert msg_sur["message"] == "Surrogate \ufffd body"
    assert msg_sur["summary"] == "Summary \ufffd"
    assert msg_sur["payload"] == {"nested": "val \ufffd"}
    drained_sur = drain_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        member_name="coder-a",
        namespace="antigravity",
    )
    assert [m["id"] for m in drained_sur["messages"]] == [msg_sur["id"]]
    assert drained_sur["messages"][0]["message"] == "Surrogate \ufffd body"
    assert acknowledge_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        [msg_sur["id"]],
        member_name="coder-a",
        namespace="antigravity",
    ) == {"acknowledged": [msg_sur["id"]], "count": 1}
    assert (
        drain_session(
            state_root,
            project,
            "session-drain",
            "pact-backend-coder",
            member_name="coder-a",
            namespace="antigravity",
        )["messages"]
        == []
    )

    # Exercise board_journal._append_events() and board_legacy._encoded() with lone surrogates,
    # and verify R102-COD-M2 Part B: Board.create_task() and Board.update_task() scrub lone
    # surrogates in memory (matching disk board.get_task()).
    sur_task = board.create_task(
        lead,
        task_id="task-sur-r101",
        subject="PySub \ud800",
        description="Desc \ud800",
        metadata={"k\ud800": "v\ud800", "nested": ["item \udcff"]},
    )["task"]
    assert sur_task["id"] == "task-sur-r101"
    assert sur_task["subject"] == "PySub \ufffd"
    assert sur_task["description"] == "Desc \ufffd"
    assert sur_task["metadata"] == {"k\ufffd": "v\ufffd", "nested": ["item \ufffd"]}
    fetched_sur_task = board.get_task(lead, "task-sur-r101")["task"]
    assert fetched_sur_task == sur_task

    updated_sur_task = board.update_task(
        lead,
        "task-sur-r101",
        subject="PySub \ud800 v2",
        description="Desc \ud800 v2",
        metadata={"k\ud800": "v\ud800-2", "extra\udcff": {"inner": "val \ud800"}},
    )["task"]
    assert updated_sur_task["subject"] == "PySub \ufffd v2"
    assert updated_sur_task["description"] == "Desc \ufffd v2"
    assert updated_sur_task["metadata"] == {
        "k\ufffd": "v\ufffd-2",
        "nested": ["item \ufffd"],
        "extra\ufffd": {"inner": "val \ufffd"},
    }
    assert board.get_task(lead, "task-sur-r101")["task"] == updated_sur_task

    # R102-SEC-S1 / COLD-R102-S1: _session_id rejects lone surrogates, DEL, and C1 controls;
    # _digest/_token_hash with surrogate actor token returns permission_denied (not UnicodeEncodeError);
    # board_journal.session_component and _canonical_project with surrogateescape path succeed cleanly;
    # R102-ARCH-N1 / R102-COD-N3: single canonical _scrub_json_surrogates shared across mcp/.
    from pact_harness.mcp import board as board_mod
    from pact_harness.mcp import board_legacy as board_legacy_mod
    from pact_harness.mcp import board_tools as board_tools_mod
    from pact_harness.mcp import server as server_mod

    assert board_mod._scrub_json_surrogates is board_journal._scrub_json_surrogates
    assert board_legacy_mod._scrub_json_surrogates is board_journal._scrub_json_surrogates
    assert board_tools_mod._scrub_json_surrogates is board_journal._scrub_json_surrogates
    assert server_mod._scrub_json_surrogates is board_journal._scrub_json_surrogates
    # R104-ARCH-B1: board_legacy defines a module-local _has_lone_surrogate (Live Warm Worker Safe Rule).
    assert board_legacy_mod._has_lone_surrogate is not board_mod._has_lone_surrogate

    for bad_sid in ("sess-\ud800", "sess-\udfff", "sess-\x7f", "sess-\x80", "sess-\x9b"):
        with pytest.raises(BoardError) as exc_bad_sid:
            board.create_team(project, bad_sid, "pact-bad-sid")
        assert exc_bad_sid.value.code == "invalid_session", bad_sid

    bad_tok_ctx = {
        **lead,
        "actor": {"role": "lead", "name": "team-lead", "token": "tok-\ud800"},
    }
    with pytest.raises(BoardError) as exc_bad_tok:
        board.get_team(bad_tok_ctx)
    assert exc_bad_tok.value.code == "permission_denied"

    with pytest.raises(BoardError) as exc_missing_sur:
        board.get_task(lead, "missing-\ud800")
    assert exc_missing_sur.value.code == "task_not_found"
    assert "\ud800" not in exc_missing_sur.value.message
    assert "\ufffd" in exc_missing_sur.value.message

    comp_sur = board_journal.session_component("sess-\ud800")
    assert comp_sur == board_journal.session_component("sess-\ufffd")
    assert comp_sur.startswith("sess-")
    assert comp_sur.isascii()

    # R104-TEST-M2 / M20-05a: direct _validate_namespace scrubs lone surrogates in BoardError message.
    with pytest.raises(BoardError) as exc_bad_ns:
        board_mod._validate_namespace("bad-\ud800")
    assert exc_bad_ns.value.code == "invalid_namespace"
    assert "\ud800" not in exc_bad_ns.value.message
    assert "\\ud800" not in exc_bad_ns.value.message.lower()
    assert "\ufffd" in exc_bad_ns.value.message

    # R103-SEC-B2 (Option A) / R107-TEST-N1 (APFS-guarded on non-Linux without pytest.skip):
    # reject lone UTF-16 surrogates in project_dir (input and resolved symlink targets),
    # legacy_root (input and resolved symlink targets), and state_root
    # (_project_directory raises structured BoardError("unsafe_state"), never raw UnicodeEncodeError).
    bad_proj_candidates: list[Path] = [tmp_path / "proj-\ud800"]
    sur_proj_ff = tmp_path / os.fsdecode(b"proj-\xff")
    link_to_sur_proj = tmp_path / "link-to-sur-proj"
    try:
        os.mkdir(os.fsencode(sur_proj_ff))
        os.symlink(os.fsencode(sur_proj_ff), os.fsencode(link_to_sur_proj))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        bad_proj_candidates = [sur_proj_ff, link_to_sur_proj, *bad_proj_candidates]
    for bad_proj in bad_proj_candidates:
        with pytest.raises(BoardError) as exc_bad_proj:
            _canonical_project(bad_proj, namespace="antigravity")
        assert exc_bad_proj.value.code == "invalid_project", bad_proj
        assert "lone surrogates" in exc_bad_proj.value.message, bad_proj
        with pytest.raises(BoardError) as exc_create_proj:
            board.create_team(bad_proj, "sess-sur-proj", "pact-sur-proj")
        assert exc_create_proj.value.code == "invalid_project", bad_proj

    # R104-TEST-B4 / M20-05b: surrogate-named symlink pointing to a clean UTF-8 project_dir
    # MUST be rejected by the pre-resolve lone-surrogate guard in _canonical_project().
    sur_name_link = tmp_path / os.fsdecode(b"link-sur-\xff")
    try:
        os.symlink(os.fsencode(project), os.fsencode(sur_name_link))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        with pytest.raises(BoardError) as exc_sur_name_link:
            board_mod._canonical_project(sur_name_link, namespace="antigravity")
        assert exc_sur_name_link.value.code == "invalid_project"
        assert "lone surrogates" in exc_sur_name_link.value.message

    bad_leg_candidates: list[str] = [
        str(tmp_path / "leg-\ud800"),
        str(tmp_path / os.fsdecode(b"leg-\xff")),
    ]
    sur_leg_real = tmp_path / os.fsdecode(b"leg-real-\xff")
    link_to_sur_leg = tmp_path / "link-to-sur-leg"
    sur_leg_created = False
    try:
        os.mkdir(os.fsencode(sur_leg_real))
        os.symlink(os.fsencode(sur_leg_real), os.fsencode(link_to_sur_leg))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
    else:
        sur_leg_created = True
        bad_leg_candidates.extend([str(link_to_sur_leg), str(link_to_sur_leg / "nested")])
    for bad_leg in bad_leg_candidates:
        with pytest.raises(BoardError) as exc_bad_leg:
            Board(tmp_path / "sr-sur-leg", namespace="antigravity").create_team(
                project, "sess-sur-leg", "pact-sur-leg", legacy_root=bad_leg
            )
        assert exc_bad_leg.value.code == "invalid_legacy_root", bad_leg
    if sur_leg_created:
        assert not (sur_leg_real / "nested").exists()

    for bad_sr in (
        tmp_path / "st-\ud800",
        tmp_path / os.fsdecode(b"st-\xff"),
        Path(f"{tmp_path}/st-\x00bad"),
    ):
        with pytest.raises(BoardError) as exc_bad_sr:
            Board(state_root=bad_sr, namespace="antigravity").create_team(
                project, "sess-bad-sr", "pact-bad-sr"
            )
        assert exc_bad_sr.value.code == "unsafe_state", bad_sr
        assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in exc_bad_sr.value.message)
    bad_sr_tool = call_board_tool(
        "pact_team_create",
        {"project_dir": str(project), "session_id": "sess-bad-sr-tool", "team": "pact-bad-sr"},
        ToolOptions(adapter_id="antigravity", state_root=tmp_path / "st-\ud800"),
    )
    _error(bad_sr_tool, "unsafe_state")
    assert "\\ud800" not in bad_sr_tool["content"][0]["text"].lower()
    assert json.loads(bad_sr_tool["content"][0]["text"]) == bad_sr_tool["structuredContent"]

    valid_canon, valid_pid = _canonical_project(project, namespace="antigravity")
    tampered_state = board_mod._empty_state(valid_canon, valid_pid)
    tampered_state["project"]["legacy_root"] = "/tmp/leg-\ud800"
    with pytest.raises(BoardError) as exc_tampered_leg:
        board_mod._validate_state(tampered_state, valid_canon, valid_pid, namespace="antigravity")
    assert exc_tampered_leg.value.code == "malformed_state"

    # Externally-seeded JSON-escaped "\\uD800" in state.json -> drain_session() ->
    # acknowledge_session() succeeds without UnicodeEncodeError -> second drain_session() empty.
    msg_ext = board.send_message(lead, to="coder-a", message="SEED_SURROGATE_MARKER")["message"]
    state_files = list(state_root.glob("antigravity/board/projects/*/state.json"))
    assert len(state_files) == 1
    state_file = state_files[0]
    raw_state_text = state_file.read_text(encoding="utf-8")
    assert "SEED_SURROGATE_MARKER" in raw_state_text
    seeded_text = raw_state_text.replace("SEED_SURROGATE_MARKER", "seeded \\uD800 msg")
    state_file.write_text(seeded_text, encoding="utf-8")
    os.chmod(state_file, 0o600)

    drained_ext = drain_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        member_name="coder-a",
        namespace="antigravity",
    )
    assert [m["id"] for m in drained_ext["messages"]] == [msg_ext["id"]]
    assert "\ud800" in drained_ext["messages"][0]["message"]
    assert acknowledge_session(
        state_root,
        project,
        "session-drain",
        "pact-backend-coder",
        [msg_ext["id"]],
        member_name="coder-a",
        namespace="antigravity",
    ) == {"acknowledged": [msg_ext["id"]], "count": 1}
    assert (
        drain_session(
            state_root,
            project,
            "session-drain",
            "pact-backend-coder",
            member_name="coder-a",
            namespace="antigravity",
        )["messages"]
        == []
    )
    scrubbed_state_text = state_file.read_text(encoding="utf-8")
    assert "seeded \ufffd msg" in scrubbed_state_text
    assert not any(0xD800 <= ord(ch) <= 0xDFFF for ch in scrubbed_state_text)


def test_strict_namespace_isolation_and_digest_separation(tmp_path: Path) -> None:
    project = tmp_path / "shared-project"
    project.mkdir()

    # All 5 digest helpers are domain-separated between kimi-code and antigravity.
    _, proj_kimi = _canonical_project(project, namespace="kimi-code")
    _, proj_ag = _canonical_project(project, namespace="antigravity")
    assert proj_kimi != proj_ag

    _, team_kimi = _team_identity(proj_kimi, "sess-1", "pact-demo", namespace="kimi-code")
    _, team_ag = _team_identity(proj_kimi, "sess-1", "pact-demo", namespace="antigravity")
    assert team_kimi != team_ag

    assert _member_identity(team_kimi, "coder", "teammate", namespace="kimi-code") != _member_identity(
        team_kimi, "coder", "teammate", namespace="antigravity"
    )
    assert _message_identity(team_kimi, 1, namespace="kimi-code") != _message_identity(
        team_kimi, 1, namespace="antigravity"
    )
    assert _hook_binding_key("sess-1", "pact-backend-coder", "coder", namespace="kimi-code") != (
        _hook_binding_key("sess-1", "pact-backend-coder", "coder", namespace="antigravity")
    )

    # Separate state roots: Antigravity writes 0 files under kimi-code/, and vice versa.
    ag_state = tmp_path / "state-ag"
    kimi_state = tmp_path / "state-kimi"
    ag_created = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sess-1", "team": "pact-demo"},
            ToolOptions(adapter_id="antigravity", state_root=ag_state),
        )
    )
    kimi_created = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sess-1", "team": "pact-demo"},
            ToolOptions(adapter_id="kimi-code", state_root=kimi_state),
        )
    )
    assert ag_created["project_id"] == proj_ag
    assert kimi_created["project_id"] == proj_kimi
    assert (ag_state / "antigravity" / "board" / "projects" / proj_ag / "state.json").is_file()
    assert not (ag_state / "kimi-code").exists()
    assert (kimi_state / "kimi-code" / "board" / "projects" / proj_kimi / "state.json").is_file()
    assert not (kimi_state / "antigravity").exists()

    # Shared state root with distinct legacy_roots keeps both namespaces strictly isolated.
    shared_state = tmp_path / "state-shared"
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sess-1",
                "team": "pact-demo",
                "legacy_root": str(tmp_path / "legacy-ag"),
            },
            ToolOptions(adapter_id="antigravity", state_root=shared_state),
        )
    )
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sess-1",
                "team": "pact-demo",
                "legacy_root": str(tmp_path / "legacy-kimi"),
            },
            ToolOptions(adapter_id="kimi-code", state_root=shared_state),
        )
    )
    assert (shared_state / "antigravity" / "board" / "projects" / proj_ag / "state.json").is_file()
    assert (shared_state / "kimi-code" / "board" / "projects" / proj_kimi / "state.json").is_file()

    # Shorthand "agy" alias resolves to the canonical "antigravity" board namespace.
    from pact_harness.mcp.board_tools import _board_namespace, board_supported_for_adapter

    agy_opts = ToolOptions(adapter_id="agy", state_root=ag_state)
    assert board_supported_for_adapter("agy") is True
    assert _board_namespace(agy_opts) == "antigravity"
    agy_fetched = _ok(
        call_board_tool(
            "pact_team_get",
            {
                "project_dir": str(project),
                "session_id": "sess-1",
                "team": "pact-demo",
                "actor": {
                    "role": "lead",
                    "name": ag_created["actor"]["name"],
                    "token": ag_created["token"],
                },
            },
            agy_opts,
        )
    )
    assert agy_fetched["team"]["id"] == ag_created["team"]["id"]
    assert agy_fetched["team"]["name"] == "pact-demo"


@pytest.mark.parametrize(
    "bad_namespace",
    [
        "../escape",
        "antigravity/../kimi-code",
        "antigravity/sub",
        "claude-code",
        "dsh",
        "",
        "   ",
        None,
    ],
)
def test_invalid_namespace_rejected_across_all_entrypoints(
    tmp_path: Path, bad_namespace: Any
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    state_root = tmp_path / "invalid-ns-state"
    state_root.mkdir()

    with pytest.raises(BoardError) as board_exc:
        Board(state_root, namespace=bad_namespace)
    assert board_exc.value.code == "invalid_namespace"

    with pytest.raises(BoardError) as drain_exc:
        drain_session(state_root, project, "s1", "pact-orchestrator", namespace=bad_namespace)
    assert drain_exc.value.code == "invalid_namespace"

    with pytest.raises(BoardError) as ack_exc:
        acknowledge_session(
            state_root, project, "s1", "pact-orchestrator", ["msg_1"], namespace=bad_namespace
        )
    assert ack_exc.value.code == "invalid_namespace"

    with pytest.raises(BoardError) as legacy_exc:
        LegacyTransaction(state_root, {"project": {"id": "p", "canonical_path": str(project)}}, namespace=bad_namespace)
    assert legacy_exc.value.code == "invalid_namespace"

    with pytest.raises(ValueError, match="unsupported board namespace"):
        board_journal.session_directory(state_root, "a" * 64, "s1", namespace=bad_namespace)

    assert list(state_root.iterdir()) == []


def test_antigravity_safe_adoption_of_bridge_mirrored_team_config_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project-adopt"
    project.mkdir()
    state_root = tmp_path / "pact-home"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)

    # Pre-seed two same-project bridge-mirrored teams with matching leadSessionId and cwd.
    first_config = _write_bridge_team(
        state_root,
        "session-abcd1234",
        session_id="full-uuid-abcd1234",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    second_config = _write_bridge_team(
        state_root,
        "session-efgh5678",
        session_id="full-uuid-efgh5678",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )

    created = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "full-uuid-abcd1234",
                "team": "session-abcd1234",
            },
            options,
        )
    )
    assert created["team"]["name"] == "session-abcd1234"
    marker = json.loads((state_root / "antigravity" / "legacy-project.json").read_text(encoding="utf-8"))
    assert marker["project_id"] == created["project_id"]
    shared_lock = state_root / "pact-harness" / ".legacy-projection.lock"
    assert shared_lock.is_file()
    assert stat.S_IMODE(shared_lock.stat().st_mode) == 0o600
    assert stat.S_IMODE(shared_lock.parent.stat().st_mode) == 0o700

    adopted_first = json.loads(first_config.read_text(encoding="utf-8"))
    assert adopted_first["leadSessionId"] == "full-uuid-abcd1234"
    assert "mirroredBy" not in adopted_first
    assert stat.S_IMODE(first_config.stat().st_mode) == 0o600

    # Transitioning the second pre-existing bridge mirror in the same project also works smoothly.
    created_second = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "full-uuid-efgh5678",
                "team": "session-efgh5678",
            },
            options,
        )
    )
    assert created_second["team"]["name"] == "session-efgh5678"
    adopted_second = json.loads(second_config.read_text(encoding="utf-8"))
    assert adopted_second["leadSessionId"] == "full-uuid-efgh5678"
    assert "mirroredBy" not in adopted_second

    # Rollback test: failure during canonical commit restores exact pre-adoption bridge bytes.
    rb_state = tmp_path / "rollback-state"
    rb_state.mkdir()
    rb_config = _write_bridge_team(
        rb_state,
        "session-rollback",
        session_id="rollback-sid",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    before_bytes = rb_config.read_bytes()

    def fail_write(_directory_fd: int, _state: dict[str, Any]) -> None:
        raise OSError("simulated canonical commit failure during adoption")

    monkeypatch.setattr("pact_harness.mcp.board._write_state", fail_write)
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "rollback-sid",
                "team": "session-rollback",
            },
            ToolOptions(adapter_id="antigravity", state_root=rb_state),
        ),
        "board_io_error",
    )
    assert rb_config.read_bytes() == before_bytes
    assert not (rb_state / "antigravity" / "legacy-project.json").exists()


def test_antigravity_refuses_foreign_teams_or_tasks_and_kimi_refuses_bridge_mirror(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project-refuse"
    project.mkdir()

    # (A) Foreign team config without mirroredBy -> legacy_root_unowned.
    state_foreign = tmp_path / "state-foreign"
    foreign_cfg = _write_bridge_team(state_foreign, "foreign-team", mirrored_by=None, extra_entries=False)
    foreign_before = foreign_cfg.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_foreign),
        ),
        "legacy_root_unowned",
    )
    assert foreign_cfg.read_bytes() == foreign_before

    # (B) Team config with wrong mirroredBy marker -> legacy_root_unowned.
    state_wrong_marker = tmp_path / "state-wrong-marker"
    wrong_cfg = _write_bridge_team(
        state_wrong_marker, "other-team", mirrored_by="some-other-bridge", extra_entries=False
    )
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_wrong_marker),
        ),
        "legacy_root_unowned",
    )
    assert wrong_cfg.is_file()

    # (C) Stray regular file directly in teams/ -> legacy_root_unowned.
    state_stray = tmp_path / "state-stray"
    (state_stray / "teams").mkdir(parents=True)
    (state_stray / "teams").chmod(0o700)
    stray = state_stray / "teams" / "stray.txt"
    stray.write_text("foreign\n", encoding="utf-8")
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_stray),
        ),
        "legacy_root_unowned",
    )
    assert stray.read_text(encoding="utf-8") == "foreign\n"

    # (D) Empty directory in teams/ without config.json -> legacy_root_unowned.
    state_empty_dir = tmp_path / "state-empty-dir"
    (state_empty_dir / "teams" / "empty-team").mkdir(parents=True)
    (state_empty_dir / "teams").chmod(0o700)
    (state_empty_dir / "teams" / "empty-team").chmod(0o700)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_empty_dir),
        ),
        "legacy_root_unowned",
    )

    # (E) Valid bridge mirror in teams/ PLUS any file in tasks/ -> legacy_root_unowned.
    state_tasks = tmp_path / "state-tasks"
    _write_bridge_team(state_tasks, "session-valid", session_id="s1", cwd=project)
    task_dir = state_tasks / "tasks" / "session-valid"
    task_dir.mkdir(parents=True)
    (state_tasks / "tasks").chmod(0o700)
    task_dir.chmod(0o700)
    task_sentinel = task_dir / "1.json"
    task_sentinel.write_text('{"id":"1"}\n', encoding="utf-8")
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_tasks),
        ),
        "legacy_root_unowned",
    )
    assert task_sentinel.read_text(encoding="utf-8") == '{"id":"1"}\n'

    # (F) Symlinked team dir or symlinked config.json -> unsafe_state without reading/touching outside.
    outside = tmp_path / "outside-bridge.json"
    outside.write_text('{"mirroredBy":"antigravity-bridge","name":"evil"}\n', encoding="utf-8")
    state_symlink_cfg = tmp_path / "state-symlink-cfg"
    link_dir = state_symlink_cfg / "teams" / "session-evil"
    link_dir.mkdir(parents=True)
    (state_symlink_cfg / "teams").chmod(0o700)
    link_dir.chmod(0o700)
    (link_dir / "config.json").symlink_to(outside)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_symlink_cfg),
        ),
        "unsafe_state",
    )
    assert outside.read_text(encoding="utf-8") == '{"mirroredBy":"antigravity-bridge","name":"evil"}\n'

    outside_dir = tmp_path / "outside-team-dir"
    outside_dir.mkdir()
    outside_dir.chmod(0o700)
    (outside_dir / "config.json").write_text('{"mirroredBy":"antigravity-bridge"}\n', encoding="utf-8")
    state_symlink_dir = tmp_path / "state-symlink-dir"
    (state_symlink_dir / "teams").mkdir(parents=True)
    (state_symlink_dir / "teams").chmod(0o700)
    (state_symlink_dir / "teams" / "session-link").symlink_to(outside_dir, target_is_directory=True)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_symlink_dir),
        ),
        "unsafe_state",
    )

    # (G) namespace="kimi-code" MUST still refuse an antigravity-bridge mirrored team!
    state_kimi_refuse = tmp_path / "state-kimi-refuse"
    bridge_cfg = _write_bridge_team(state_kimi_refuse, "session-bridge-only", session_id="s1", cwd=project)
    bridge_before = bridge_cfg.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-kimi"},
            ToolOptions(adapter_id="kimi-code", state_root=state_kimi_refuse),
        ),
        "legacy_root_unowned",
    )
    assert bridge_cfg.read_bytes() == bridge_before
    assert not (state_kimi_refuse / "kimi-code" / "legacy-project.json").exists()


def test_antigravity_foreign_legacy_root_preflight_and_concurrent_bind_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "project-refuse-preflight"
    project.mkdir()

    # (H) COLD-R86-S1 / R87-TST-N1: refusing a foreign legacy_root containing a pre-existing
    # 0o755 pact-harness/ must perform ZERO mutations (preserve 0o755, never call
    # _open_shared_lock_directory, create no lock files/dirs), a 0o500 read-only foreign
    # root must still return legacy_root_unowned (independently killing R87-M2a), and a
    # concurrent race where _bind_marker() raises after lock creation must roll back
    # ONLY newly created lock artifacts without touching pre-existing dirs/modes/lock files.
    from pact_harness.mcp.board_legacy import LegacyTransaction

    own_state = tmp_path / "state-own-r86"
    foreign_root = tmp_path / "foreign-legacy-r86"
    foreign_team_cfg = _write_bridge_team(
        foreign_root, "foreign-team", mirrored_by=None, extra_entries=False
    )
    foreign_team_before = foreign_team_cfg.read_bytes()
    foreign_shared = foreign_root / "pact-harness"
    foreign_shared.mkdir(parents=True)
    foreign_shared.chmod(0o755)
    assert stat.S_IMODE(foreign_shared.stat().st_mode) == 0o755
    open_shared_calls = 0
    real_open_shared = LegacyTransaction._open_shared_lock_directory

    def _spy_open_shared(tx: LegacyTransaction) -> int:
        nonlocal open_shared_calls
        open_shared_calls += 1
        return real_open_shared(tx)

    with monkeypatch.context() as mp_spy_shared:
        mp_spy_shared.setattr(LegacyTransaction, "_open_shared_lock_directory", _spy_open_shared)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s1",
                    "team": "pact-ag",
                    "legacy_root": str(foreign_root),
                },
                ToolOptions(adapter_id="antigravity", state_root=own_state),
            ),
            "legacy_root_unowned",
        )
    assert open_shared_calls == 0
    assert stat.S_IMODE(foreign_shared.stat().st_mode) == 0o755
    assert not (foreign_shared / ".legacy-projection.lock").exists()
    assert not (foreign_root / "antigravity").exists()
    assert not (foreign_root / "antigravity" / "legacy.lock").exists()
    assert foreign_team_cfg.read_bytes() == foreign_team_before

    # (H-ro) R87-TST-N1: a 0o500 read-only foreign root still fails with legacy_root_unowned
    # (never unsafe_state from EACCES on mkdir), proving read-only preflight ran before locking.
    ro_state = tmp_path / "state-own-ro"
    ro_foreign = tmp_path / "foreign-legacy-ro"
    _write_bridge_team(ro_foreign, "foreign-ro-team", mirrored_by=None, extra_entries=False)
    ro_foreign.chmod(0o500)
    try:
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s1",
                    "team": "pact-ag",
                    "legacy_root": str(ro_foreign),
                },
                ToolOptions(adapter_id="antigravity", state_root=ro_state),
            ),
            "legacy_root_unowned",
        )
    finally:
        ro_foreign.chmod(0o700)

    # (H2a) Concurrent race: all 4 lock artifacts newly created before _bind_marker() fails -> all rolled back.
    race_state_a = tmp_path / "state-race-a"
    race_root_a = tmp_path / "legacy-race-a"
    race_root_a.mkdir()
    real_bind_marker = LegacyTransaction._bind_marker

    def _race_foreign_before_bind(tx: LegacyTransaction) -> None:
        _write_bridge_team(
            race_root_a, "raced-foreign", mirrored_by=None, extra_entries=False
        )
        real_bind_marker(tx)

    with monkeypatch.context() as mp_race_a:
        mp_race_a.setattr(LegacyTransaction, "_bind_marker", _race_foreign_before_bind)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s1",
                    "team": "pact-ag",
                    "legacy_root": str(race_root_a),
                },
                ToolOptions(adapter_id="antigravity", state_root=race_state_a),
            ),
            "legacy_root_unowned",
        )
    assert not (race_root_a / "pact-harness").exists()
    assert not (race_root_a / "pact-harness" / ".legacy-projection.lock").exists()
    assert not (race_root_a / "antigravity").exists()
    assert not (race_root_a / "antigravity" / "legacy.lock").exists()

    # (H2b) Concurrent race on default state_root with pre-existing 0o755 pact-harness/ ->
    # mode preserved at 0o755, newly created lock file and legacy.lock rolled back.
    race_root_b = tmp_path / "legacy-race-b"
    race_shared_b = race_root_b / "pact-harness"
    race_shared_b.mkdir(parents=True)
    race_shared_b.chmod(0o755)

    def _race_raise_unowned(_tx: LegacyTransaction) -> None:
        raise BoardError("legacy_root_unowned", "simulated concurrent foreign root")

    with monkeypatch.context() as mp_race_b:
        mp_race_b.setattr(LegacyTransaction, "_bind_marker", _race_raise_unowned)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s1",
                    "team": "pact-ag",
                },
                ToolOptions(adapter_id="antigravity", state_root=race_root_b),
            ),
            "legacy_root_unowned",
        )
    assert race_shared_b.is_dir()
    assert stat.S_IMODE(race_shared_b.stat().st_mode) == 0o755
    assert not (race_shared_b / ".legacy-projection.lock").exists()
    assert not (race_root_b / "antigravity" / "legacy.lock").exists()
    assert not (race_root_b / "antigravity" / "legacy-project.json").exists()

    # (H2c) Pre-existing .legacy-projection.lock on default state_root is preserved on
    # _bind_marker() failure while newly created legacy.lock is rolled back.
    race_root_c = tmp_path / "legacy-race-c"
    race_shared_c = race_root_c / "pact-harness"
    race_shared_c.mkdir(parents=True)
    race_shared_c.chmod(0o700)
    pre_lock = race_shared_c / ".legacy-projection.lock"
    pre_lock.write_bytes(b"")
    pre_lock.chmod(0o600)
    pre_lock_ino = pre_lock.stat().st_ino
    with monkeypatch.context() as mp_race_c:
        mp_race_c.setattr(LegacyTransaction, "_bind_marker", _race_raise_unowned)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s1",
                    "team": "pact-ag",
                },
                ToolOptions(adapter_id="antigravity", state_root=race_root_c),
            ),
            "legacy_root_unowned",
        )
    assert pre_lock.is_file() and pre_lock.stat().st_ino == pre_lock_ino
    assert not (race_root_c / "antigravity" / "legacy.lock").exists()
    assert not (race_root_c / "antigravity" / "legacy-project.json").exists()


def test_antigravity_legacy_lock_inode_revalidation_and_unlink_before_close_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fcntl
    from pact_harness.mcp.board_legacy import LegacyTransaction

    project = tmp_path / "project-refuse-locks"
    project.mkdir()

    # (I1) R87-SEC-B1: post-flock unlinked/replaced inode revalidation retries and acquires
    # the live inode for BOTH .legacy-projection.lock and legacy.lock.
    reval_state = tmp_path / "state-reval"
    reval_root = tmp_path / "legacy-reval"
    reval_root.mkdir()
    real_flock = fcntl.flock
    shared_lock_path = reval_root / "pact-harness" / ".legacy-projection.lock"
    ns_lock_path = reval_root / "antigravity" / "legacy.lock"
    reval_counts = {"shared": 0, "ns": 0}
    replaced_shared_ino: list[int] = []

    def _flock_with_inode_swap(fd: int, op: int) -> None:
        real_flock(fd, op)
        if not (op & fcntl.LOCK_EX):
            return
        fd_st = os.fstat(fd)
        if shared_lock_path.exists():
            cur_st = os.lstat(shared_lock_path)
            if (cur_st.st_dev, cur_st.st_ino) == (fd_st.st_dev, fd_st.st_ino):
                reval_counts["shared"] += 1
                if reval_counts["shared"] == 1:
                    shared_lock_path.unlink()
                    new_fd = os.open(
                        str(shared_lock_path),
                        os.O_RDWR | os.O_CREAT | os.O_EXCL,
                        0o600,
                    )
                    try:
                        replaced_shared_ino.append(os.fstat(new_fd).st_ino)
                    finally:
                        os.close(new_fd)
        if ns_lock_path.exists():
            cur_ns_st = os.lstat(ns_lock_path)
            if (cur_ns_st.st_dev, cur_ns_st.st_ino) == (fd_st.st_dev, fd_st.st_ino):
                reval_counts["ns"] += 1
                if reval_counts["ns"] == 1:
                    ns_lock_path.unlink()

    with monkeypatch.context() as mp_reval:
        mp_reval.setattr("pact_harness.mcp.board_legacy.fcntl.flock", _flock_with_inode_swap)
        _ok(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-reval",
                    "team": "pact-reval",
                    "legacy_root": str(reval_root),
                },
                ToolOptions(adapter_id="antigravity", state_root=reval_state),
            )
        )
    assert reval_counts["shared"] >= 2
    assert reval_counts["ns"] >= 2
    assert replaced_shared_ino and shared_lock_path.stat().st_ino == replaced_shared_ino[0]
    assert ns_lock_path.is_file()

    # (I2) R87-SEC-B1: bounded retry exhaustion on perpetual post-flock unlink fails closed
    # with BoardError("unsafe_state", ...).
    exhaust_state = tmp_path / "state-exhaust"
    exhaust_root = tmp_path / "legacy-exhaust"
    exhaust_root.mkdir()
    exhaust_lock_path = exhaust_root / "pact-harness" / ".legacy-projection.lock"

    def _flock_always_unlink(fd: int, op: int) -> None:
        real_flock(fd, op)
        if (op & fcntl.LOCK_EX) and exhaust_lock_path.exists():
            fd_st = os.fstat(fd)
            cur_st = os.lstat(exhaust_lock_path)
            if (cur_st.st_dev, cur_st.st_ino) == (fd_st.st_dev, fd_st.st_ino):
                exhaust_lock_path.unlink()

    with monkeypatch.context() as mp_exhaust:
        mp_exhaust.setattr("pact_harness.mcp.board_legacy.fcntl.flock", _flock_always_unlink)
        exhaust_err = _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-exhaust",
                    "team": "pact-exhaust",
                    "legacy_root": str(exhaust_root),
                },
                ToolOptions(adapter_id="antigravity", state_root=exhaust_state),
            ),
            "unsafe_state",
        )
    assert "stable lock inode" in exhaust_err["message"]

    # (I3) R87-SEC-B1: pre-flock failure (_locked_* == False) on default state_root must NOT
    # unlink a pre-existing lock file.
    preflock_root = tmp_path / "legacy-preflock"
    preflock_shared = preflock_root / "pact-harness"
    preflock_shared.mkdir(parents=True)
    preflock_shared.chmod(0o700)
    peer_lock = preflock_shared / ".legacy-projection.lock"
    peer_lock.write_bytes(b"")
    peer_lock.chmod(0o600)
    peer_lock_ino = peer_lock.stat().st_ino

    def _flock_fail_on_shared(fd: int, op: int) -> None:
        if op & fcntl.LOCK_EX:
            fd_st = os.fstat(fd)
            cur_st = os.lstat(peer_lock)
            if (cur_st.st_dev, cur_st.st_ino) == (fd_st.st_dev, fd_st.st_ino):
                raise BoardError("unsafe_state", "simulated pre-flock failure")
        real_flock(fd, op)

    with monkeypatch.context() as mp_preflock:
        mp_preflock.setattr("pact_harness.mcp.board_legacy.fcntl.flock", _flock_fail_on_shared)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-preflock",
                    "team": "pact-preflock",
                },
                ToolOptions(adapter_id="antigravity", state_root=preflock_root),
            ),
            "unsafe_state",
        )
    assert peer_lock.is_file() and peer_lock.stat().st_ino == peer_lock_ino

    # (I3b) R87-SEC-B1: _rollback_enter() also refuses unlink when _created_*_lock is True
    # and lock fds are open, if _locked_* is False (explicit lock-held guard).
    unlocked_state = tmp_path / "state-unlocked"
    unlocked_root = tmp_path / "legacy-unlocked"
    unlocked_root.mkdir()

    def _clear_locked_and_fail(tx: LegacyTransaction) -> None:
        assert tx._created_shared_lock is True and tx._created_ns_lock is True
        tx._locked_shared = False
        tx._locked_ns = False
        raise BoardError("legacy_root_unowned", "simulated unlocked rollback")

    with monkeypatch.context() as mp_unlocked:
        mp_unlocked.setattr(LegacyTransaction, "_bind_marker", _clear_locked_and_fail)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-unlocked",
                    "team": "pact-unlocked",
                    "legacy_root": str(unlocked_root),
                },
                ToolOptions(adapter_id="antigravity", state_root=unlocked_state),
            ),
            "legacy_root_unowned",
        )
    assert (unlocked_root / "pact-harness" / ".legacy-projection.lock").is_file()
    assert (unlocked_root / "antigravity" / "legacy.lock").is_file()

    # (I4a) R87-SEC-B1: _rollback_enter() refuses to unlink when directory entry inode differs
    # from fstat(lock_fd).
    mismatch_state = tmp_path / "state-mismatch"
    mismatch_root = tmp_path / "legacy-mismatch"
    mismatch_root.mkdir()
    mismatch_shared_lock = mismatch_root / "pact-harness" / ".legacy-projection.lock"
    mismatch_new_ino: list[int] = []

    def _swap_lock_then_fail_bind(_tx: LegacyTransaction) -> None:
        mismatch_shared_lock.unlink()
        new_fd = os.open(
            str(mismatch_shared_lock),
            os.O_RDWR | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        try:
            mismatch_new_ino.append(os.fstat(new_fd).st_ino)
        finally:
            os.close(new_fd)
        raise BoardError("legacy_root_unowned", "simulated inode swap before rollback")

    with monkeypatch.context() as mp_mismatch:
        mp_mismatch.setattr(LegacyTransaction, "_bind_marker", _swap_lock_then_fail_bind)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-mismatch",
                    "team": "pact-mismatch",
                    "legacy_root": str(mismatch_root),
                },
                ToolOptions(adapter_id="antigravity", state_root=mismatch_state),
            ),
            "legacy_root_unowned",
        )
    assert mismatch_new_ino
    assert mismatch_shared_lock.is_file()
    assert mismatch_shared_lock.stat().st_ino == mismatch_new_ino[0]

    # (I4b) R87-SEC-B1: normal post-flock rollback unlinks created lock files while still
    # holding flock and closes lock_fd strictly AFTER unlink.
    order_state = tmp_path / "state-order"
    order_root = tmp_path / "legacy-order"
    order_root.mkdir()
    events: list[tuple[str, object]] = []
    captured_fds: dict[str, int] = {}
    real_unlink = os.unlink
    real_close = os.close

    def _capture_and_fail_bind(tx: LegacyTransaction) -> None:
        assert tx._locked_shared is True and tx._locked_ns is True
        captured_fds["shared"] = tx.shared_lock_fd
        captured_fds["ns"] = tx.lock_fd
        raise BoardError("legacy_root_unowned", "verify unlink-before-close order")

    def _spy_unlink(path_arg: Any, *args: Any, **kwargs: Any) -> None:
        if path_arg in ("legacy.lock", ".legacy-projection.lock"):
            events.append(("unlink", path_arg))
        real_unlink(path_arg, *args, **kwargs)

    def _spy_close(fd_arg: int) -> None:
        if fd_arg == captured_fds.get("ns"):
            events.append(("close", "ns"))
        elif fd_arg == captured_fds.get("shared"):
            events.append(("close", "shared"))
        real_close(fd_arg)

    with monkeypatch.context() as mp_order:
        mp_order.setattr(LegacyTransaction, "_bind_marker", _capture_and_fail_bind)
        mp_order.setattr("pact_harness.mcp.board_legacy.os.unlink", _spy_unlink)
        mp_order.setattr("pact_harness.mcp.board_legacy.os.close", _spy_close)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-order",
                    "team": "pact-order",
                    "legacy_root": str(order_root),
                },
                ToolOptions(adapter_id="antigravity", state_root=order_state),
            ),
            "legacy_root_unowned",
        )
    assert events.index(("unlink", "legacy.lock")) < events.index(("close", "ns")), events
    assert events.index(("unlink", ".legacy-projection.lock")) < events.index(("close", "shared")), events
    assert not (order_root / "pact-harness").exists()
    assert not (order_root / "antigravity").exists()


def test_antigravity_explicit_legacy_root_hardening_syntax_permissions_and_nonempty(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pact_harness.mcp.board_legacy import LegacyTransaction

    project = tmp_path / "project-refuse-explicit"
    project.mkdir()
    real_open_shared = LegacyTransaction._open_shared_lock_directory

    # (J) R114-SEC-M1: Harden explicit caller-supplied legacy_root against all 4 attack vectors:
    # (1) '.'/'..' segments, NUL/control chars, and user-owned symlink ancestors before mkdir;
    # (2) $HOME, CWD, '/', world/group-writable (0o777/0o775), and foreign-owned explicit roots;
    # (3) arbitrary non-empty roots;
    # (4) unrelated 0o755 pact-harness/ subdir inside explicit legacy_root (mode preserved, zero lock).
    r114_state = tmp_path / "state-r114-m1"
    r114_opts = ToolOptions(adapter_id="antigravity", state_root=r114_state)

    # (J1a) Raw '.' / '..' segments and NUL/control characters rejected with zero side effects.
    r114_escaped = tmp_path / "r114-dotdot-escaped"
    r114_dotdot_mid = tmp_path / "r114-dotdot-mid"
    r114_dot_mid = tmp_path / "r114-dot-mid"
    for bad_syntax_root in (
        f"{r114_dotdot_mid}/../{r114_escaped.name}",
        f"{r114_dot_mid}/./child",
        f"{tmp_path}/r114-nul\x00bad",
        f"{tmp_path}/r114-nl\nbad",
        f"{tmp_path}/r114-del\x7fbad",
        f"{tmp_path}/r114-bidi\u202ebad",
    ):
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-syntax",
                    "team": "pact-r114-syntax",
                    "legacy_root": bad_syntax_root,
                },
                r114_opts,
            ),
            "invalid_legacy_root",
        )
    assert not r114_escaped.exists()
    assert not r114_dotdot_mid.exists()
    assert not r114_dot_mid.exists()

    # (J1b) User-owned symlink ancestor (/<symlink>/<new_dir>) and leaf symlink rejected BEFORE mkdir.
    r114_sym_target = tmp_path / "r114-sym-target"
    r114_sym_target.mkdir()
    r114_sym_target.chmod(0o700)
    r114_user_sym = tmp_path / "r114-user-sym"
    r114_user_sym.symlink_to(r114_sym_target, target_is_directory=True)
    for sym_candidate in (
        str(r114_user_sym / "new-child"),
        str(r114_user_sym / "nested" / "deep"),
        str(r114_user_sym),
    ):
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-sym",
                    "team": "pact-r114-sym",
                    "legacy_root": sym_candidate,
                },
                r114_opts,
            ),
            "unsafe_state",
        )
    assert list(r114_sym_target.iterdir()) == []

    # (J2a) $HOME, CWD, '/', and '/tmp' rejected with zero mutations.
    r114_home = tmp_path / "r114-home-target"
    r114_home.mkdir()
    r114_home.chmod(0o700)
    with monkeypatch.context() as mp_r114_home:
        mp_r114_home.setenv("HOME", str(r114_home))
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-home",
                    "team": "pact-r114-home",
                    "legacy_root": str(r114_home),
                },
                r114_opts,
            ),
            "unsafe_state",
        )
    assert list(r114_home.iterdir()) == []

    r114_cwd = tmp_path / "r114-cwd-target"
    r114_cwd.mkdir()
    r114_cwd.chmod(0o700)
    with monkeypatch.context() as mp_r114_cwd:
        mp_r114_cwd.chdir(r114_cwd)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-cwd",
                    "team": "pact-r114-cwd",
                    "legacy_root": str(r114_cwd),
                },
                r114_opts,
            ),
            "unsafe_state",
        )
    assert list(r114_cwd.iterdir()) == []

    for sys_root in ("/", "/tmp"):
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-sys",
                    "team": "pact-r114-sys",
                    "legacy_root": sys_root,
                },
                r114_opts,
            ),
            "unsafe_state",
        )

    # (J2b) Group- or world-writable (0o775 / 0o777) explicit legacy_root rejected untouched.
    for bad_root_mode in (0o775, 0o777):
        bad_mode_root = tmp_path / f"r114-mode-{oct(bad_root_mode)}"
        bad_mode_root.mkdir()
        bad_mode_root.chmod(bad_root_mode)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-mode",
                    "team": "pact-r114-mode",
                    "legacy_root": str(bad_mode_root),
                },
                r114_opts,
            ),
            "unsafe_state",
        )
        assert stat.S_IMODE(bad_mode_root.stat().st_mode) == bad_root_mode
        assert list(bad_mode_root.iterdir()) == []

    # (J2c) Foreign-owned explicit legacy_root (st_uid != os.geteuid) rejected untouched.
    if os.name == "posix" and hasattr(os, "geteuid"):
        foreign_uid_root = tmp_path / "r114-foreign-uid"
        foreign_uid_root.mkdir()
        foreign_uid_root.chmod(0o700)
        fuid_target_st = foreign_uid_root.stat()
        fuid_target_key = (fuid_target_st.st_dev, fuid_target_st.st_ino)
        real_fstat_r114 = os.fstat
        other_uid = os.geteuid() + 1

        def _fstat_foreign_root(fd: int) -> os.stat_result:
            res = real_fstat_r114(fd)
            if (res.st_dev, res.st_ino) == fuid_target_key:
                fields = list(res)
                fields[stat.ST_UID] = other_uid
                return os.stat_result(fields)
            return res

        with monkeypatch.context() as mp_r114_uid:
            mp_r114_uid.setattr(os, "fstat", _fstat_foreign_root)
            uid_err = _error(
                call_board_tool(
                    "pact_team_create",
                    {
                        "project_dir": str(project),
                        "session_id": "s-r114-uid",
                        "team": "pact-r114-uid",
                        "legacy_root": str(foreign_uid_root),
                    },
                    r114_opts,
                ),
                "unsafe_state",
            )
        assert "must be owned by the current user" in uid_err["message"]
        assert list(foreign_uid_root.iterdir()) == []

    # (J3 & J4) Non-empty explicit legacy_root (arbitrary file AND unrelated 0o755 pact-harness/)
    # rejected BEFORE _open_shared_lock_directory(), keeping 0o755 and creating zero lock files.
    nonempty_file_root = tmp_path / "r114-nonempty-file"
    nonempty_file_root.mkdir()
    nonempty_file_root.chmod(0o700)
    keep_file = nonempty_file_root / "notes.txt"
    keep_file.write_text("do not clobber\n", encoding="utf-8")

    nonempty_ph_root = tmp_path / "r114-nonempty-ph"
    nonempty_ph_root.mkdir()
    nonempty_ph_root.chmod(0o700)
    unrelated_ph = nonempty_ph_root / "pact-harness"
    unrelated_ph.mkdir()
    unrelated_ph.chmod(0o755)

    r114_shared_calls = 0

    def _spy_r114_open_shared(tx: LegacyTransaction) -> int:
        nonlocal r114_shared_calls
        r114_shared_calls += 1
        return real_open_shared(tx)

    with monkeypatch.context() as mp_r114_nonempty:
        mp_r114_nonempty.setattr(
            LegacyTransaction, "_open_shared_lock_directory", _spy_r114_open_shared
        )
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-file",
                    "team": "pact-r114-file",
                    "legacy_root": str(nonempty_file_root),
                },
                r114_opts,
            ),
            "legacy_root_unowned",
        )
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-ph",
                    "team": "pact-r114-ph",
                    "legacy_root": str(nonempty_ph_root),
                },
                r114_opts,
            ),
            "legacy_root_unowned",
        )
    assert r114_shared_calls == 0
    assert keep_file.read_text(encoding="utf-8") == "do not clobber\n"
    assert list(nonempty_file_root.iterdir()) == [keep_file]
    assert stat.S_IMODE(unrelated_ph.stat().st_mode) == 0o755
    assert not (unrelated_ph / ".legacy-projection.lock").exists()
    assert not (nonempty_ph_root / "antigravity").exists()

    # (J4b) TOCTOU race: concurrent 0o755 pact-harness/ appearing between preflight and lock open
    # on a custom explicit legacy_root is rejected in _bind_marker() without fchmod or lock debris.
    r114_race_root = tmp_path / "r114-race-ph"
    r114_race_root.mkdir()
    r114_race_root.chmod(0o700)
    r114_race_ph = r114_race_root / "pact-harness"

    def _inject_raced_ph_then_open(tx: LegacyTransaction) -> int:
        r114_race_ph.mkdir(exist_ok=True)
        r114_race_ph.chmod(0o755)
        return real_open_shared(tx)

    with monkeypatch.context() as mp_r114_race:
        mp_r114_race.setattr(
            LegacyTransaction, "_open_shared_lock_directory", _inject_raced_ph_then_open
        )
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r114-race",
                    "team": "pact-r114-race",
                    "legacy_root": str(r114_race_root),
                },
                r114_opts,
            ),
            "legacy_root_unowned",
        )
    assert stat.S_IMODE(r114_race_ph.stat().st_mode) == 0o755
    assert not (r114_race_ph / ".legacy-projection.lock").exists()
    assert not (r114_race_root / "antigravity").exists()

    # (J5) Positive controls: (a) empty explicit legacy_root + re-bind for same project,
    # (b) newly created nested explicit legacy_root at 0o700 under private parent, and
    # (c) default requested_root=None with bridge adoption still work end-to-end.
    r114_empty_root = tmp_path / "r114-valid-empty"
    r114_empty_root.mkdir()
    r114_empty_root.chmod(0o700)
    r114_valid_state = tmp_path / "state-r114-valid"
    r114_valid_opts = ToolOptions(adapter_id="antigravity", state_root=r114_valid_state)
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r114-ok-1",
                "team": "pact-r114-ok-1",
                "legacy_root": str(r114_empty_root),
            },
            r114_valid_opts,
        )
    )
    assert (r114_empty_root / "antigravity" / "legacy-project.json").is_file()
    assert (r114_empty_root / "teams" / "pact-r114-ok-1" / "config.json").is_file()
    # Re-use of already-bound explicit legacy_root for a second session in the same project succeeds.
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r114-ok-2",
                "team": "pact-r114-ok-2",
                "legacy_root": str(r114_empty_root),
            },
            r114_valid_opts,
        )
    )
    assert (r114_empty_root / "teams" / "pact-r114-ok-2" / "config.json").is_file()
    # Different project targeting the already-bound explicit legacy_root fails with conflict.
    r114_other_proj = tmp_path / "project-r114-other"
    r114_other_proj.mkdir()
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(r114_other_proj),
                "session_id": "s-r114-other",
                "team": "pact-r114-other",
                "legacy_root": str(r114_empty_root),
            },
            r114_valid_opts,
        ),
        "legacy_project_conflict",
    )

    # Newly created nested explicit legacy_root creates missing components step-by-step at 0o700.
    r114_private_base = tmp_path / "r114-private-base"
    r114_private_base.mkdir()
    r114_private_base.chmod(0o700)
    r114_nested_new = r114_private_base / "new-a" / "new-b"
    r114_nested_state = tmp_path / "state-r114-nested"
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(r114_other_proj),
                "session_id": "s-r114-nested",
                "team": "pact-r114-nested",
                "legacy_root": str(r114_nested_new),
            },
            ToolOptions(adapter_id="antigravity", state_root=r114_nested_state),
        )
    )
    assert stat.S_IMODE((r114_private_base / "new-a").stat().st_mode) == 0o700
    assert stat.S_IMODE(r114_nested_new.stat().st_mode) == 0o700
    assert (r114_nested_new / "teams" / "pact-r114-nested" / "config.json").is_file()

    # Default requested_root=None + Antigravity bridge adoption remains intact.
    r114_bridge_state = tmp_path / "state-r114-bridge-default"
    r114_bridge_cfg = _write_bridge_team(
        r114_bridge_state,
        "session-r114-br",
        session_id="sid-r114-br",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-r114-br",
                "team": "session-r114-br",
            },
            ToolOptions(adapter_id="antigravity", state_root=r114_bridge_state),
        )
    )
    assert "mirroredBy" not in json.loads(r114_bridge_cfg.read_text(encoding="utf-8"))


def test_antigravity_legacy_post_enter_rollback_and_already_bound_lock_preservation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pact_harness.mcp.board_legacy import LegacyTransaction

    project = tmp_path / "project-refuse-rollback"
    project.mkdir()

    # (K) R115-SEC-L1 / R115-COD-S1: Post-__enter__ failures (inside project() or _write_state())
    # on an unretained first bind roll back lock files (while locked), empty lock dirs,
    # state["project"]["legacy_root"], and created root ancestors so immediate retries succeed;
    # failures on a second operation for an already-bound legacy_root preserve lock infrastructure.
    r115_base_proj = tmp_path / "r115-base-proj"
    r115_base_proj.mkdir()
    r115_base_proj.chmod(0o700)
    r115_nested_proj = r115_base_proj / "anc-proj-a" / "anc-proj-b"
    r115_state_proj = tmp_path / "state-r115-proj"
    r115_opts_proj = ToolOptions(adapter_id="antigravity", state_root=r115_state_proj)

    def _fail_project(_tx: LegacyTransaction) -> None:
        raise OSError("simulated post-__enter__ project() failure")

    with monkeypatch.context() as mp_r115_proj:
        mp_r115_proj.setattr(LegacyTransaction, "project", _fail_project)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r115-proj-1",
                    "team": "pact-r115-proj-1",
                    "legacy_root": str(r115_nested_proj),
                },
                r115_opts_proj,
            ),
            "board_io_error",
        )
    assert not (r115_base_proj / "anc-proj-a").exists()
    assert list(r115_base_proj.iterdir()) == []
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r115-proj-1",
                "team": "pact-r115-proj-1",
                "legacy_root": str(r115_nested_proj),
            },
            r115_opts_proj,
        )
    )
    assert (r115_nested_proj / "teams" / "pact-r115-proj-1" / "config.json").is_file()

    # (K2) Fault injected inside _write_state() (AFTER project() wrote legacy-project.json and
    # _validate_existing() recorded snapshots[marker] = None) on a newly created custom explicit
    # legacy_root with newly created ancestors cleans up locks/dirs/ancestors & retries cleanly.
    r115_base_ws = tmp_path / "r115-base-ws"
    r115_base_ws.mkdir()
    r115_base_ws.chmod(0o700)
    r115_nested_ws = r115_base_ws / "anc-ws-a" / "anc-ws-b"
    r115_state_ws = tmp_path / "state-r115-ws"
    r115_opts_ws = ToolOptions(adapter_id="antigravity", state_root=r115_state_ws)

    def _fail_write_state(_directory_fd: int, _state: dict[str, Any]) -> None:
        raise OSError("simulated post-project _write_state() failure")

    with monkeypatch.context() as mp_r115_ws:
        mp_r115_ws.setattr("pact_harness.mcp.board._write_state", _fail_write_state)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r115-ws-1",
                    "team": "pact-r115-ws-1",
                    "legacy_root": str(r115_nested_ws),
                },
                r115_opts_ws,
            ),
            "board_io_error",
        )
    assert not (r115_base_ws / "anc-ws-a").exists()
    assert list(r115_base_ws.iterdir()) == []
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r115-ws-1",
                "team": "pact-r115-ws-1",
                "legacy_root": str(r115_nested_ws),
            },
            r115_opts_ws,
        )
    )
    assert (r115_nested_ws / "teams" / "pact-r115-ws-1" / "config.json").is_file()

    # Direct LegacyTransaction verification: post-__enter__ failure restores state["project"]["legacy_root"]
    # to None and removes all lock files/dirs and created ancestors; retain() clears _created_root_ancestors.
    r115_direct_base = tmp_path / "r115-direct-base"
    r115_direct_base.mkdir()
    r115_direct_base.chmod(0o700)
    r115_direct_root = r115_direct_base / "direct-a" / "direct-b"
    r115_direct_state_root = tmp_path / "state-r115-direct"
    r115_direct_state_root.mkdir()
    r115_direct_state: dict[str, Any] = {
        "project": {
            "id": "r115-direct-proj-id",
            "canonical_path": str(project.resolve()),
            "legacy_root": None,
        },
        "teams": {},
    }
    with pytest.raises(RuntimeError, match="post-project direct fault"):
        with LegacyTransaction(
            r115_direct_state_root,
            r115_direct_state,
            requested_root=str(r115_direct_root),
            namespace="antigravity",
        ) as r115_tx:
            assert r115_direct_state["project"]["legacy_root"] == str(r115_direct_root.resolve())
            r115_tx.project()
            raise RuntimeError("post-project direct fault")
    assert r115_direct_state["project"]["legacy_root"] is None
    assert not (r115_direct_base / "direct-a").exists()
    assert list(r115_direct_base.iterdir()) == []
    with pytest.raises(RuntimeError, match="post-retain fault"):
        with LegacyTransaction(
            r115_direct_state_root,
            r115_direct_state,
            requested_root=str(r115_direct_root),
            namespace="antigravity",
        ) as r115_tx_retained:
            assert len(r115_tx_retained._created_root_ancestors) == 2
            r115_tx_retained.project()
            r115_tx_retained.retain()
            assert r115_tx_retained._created_root_ancestors == []
            raise RuntimeError("post-retain fault")
    assert (r115_direct_root / "antigravity" / "legacy-project.json").is_file()
    assert r115_direct_state["project"]["legacy_root"] == str(r115_direct_root.resolve())

    # (K3) Pre-existing empty custom explicit legacy_root + post-__enter__ _write_state() fault:
    # pre-existing root is preserved empty (zero locks/dirs), immediate retry succeeds, and a
    # subsequent post-__enter__ failure on the now-bound root preserves existing lock infrastructure.
    r115_pre_empty = tmp_path / "r115-pre-empty"
    r115_pre_empty.mkdir()
    r115_pre_empty.chmod(0o700)
    r115_state_pre = tmp_path / "state-r115-pre"
    r115_opts_pre = ToolOptions(adapter_id="antigravity", state_root=r115_state_pre)
    with monkeypatch.context() as mp_r115_pre:
        mp_r115_pre.setattr("pact_harness.mcp.board._write_state", _fail_write_state)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r115-pre-1",
                    "team": "pact-r115-pre-1",
                    "legacy_root": str(r115_pre_empty),
                },
                r115_opts_pre,
            ),
            "board_io_error",
        )
    assert r115_pre_empty.is_dir()
    assert list(r115_pre_empty.iterdir()) == []
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r115-pre-1",
                "team": "pact-r115-pre-1",
                "legacy_root": str(r115_pre_empty),
            },
            r115_opts_pre,
        )
    )
    r115_marker_path = r115_pre_empty / "antigravity" / "legacy-project.json"
    r115_ns_lock_path = r115_pre_empty / "antigravity" / "legacy.lock"
    r115_shared_lock_path = r115_pre_empty / "pact-harness" / ".legacy-projection.lock"
    r115_team1_cfg_path = r115_pre_empty / "teams" / "pact-r115-pre-1" / "config.json"
    r115_marker_bytes = r115_marker_path.read_bytes()
    r115_ns_lock_ino = r115_ns_lock_path.stat().st_ino
    r115_shared_lock_ino = r115_shared_lock_path.stat().st_ino
    r115_team1_cfg_bytes = r115_team1_cfg_path.read_bytes()

    with monkeypatch.context() as mp_r115_second:
        mp_r115_second.setattr("pact_harness.mcp.board._write_state", _fail_write_state)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r115-pre-2",
                    "team": "pact-r115-pre-2",
                    "legacy_root": str(r115_pre_empty),
                },
                r115_opts_pre,
            ),
            "board_io_error",
        )
    assert r115_marker_path.read_bytes() == r115_marker_bytes
    assert r115_ns_lock_path.is_file() and r115_ns_lock_path.stat().st_ino == r115_ns_lock_ino
    assert (
        r115_shared_lock_path.is_file()
        and r115_shared_lock_path.stat().st_ino == r115_shared_lock_ino
    )
    assert r115_team1_cfg_path.read_bytes() == r115_team1_cfg_bytes
    assert not (r115_pre_empty / "teams" / "pact-r115-pre-2").exists()
    r115_pre_created_2 = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r115-pre-2",
                "team": "pact-r115-pre-2",
                "legacy_root": str(r115_pre_empty),
            },
            r115_opts_pre,
        )
    )
    assert (r115_pre_empty / "teams" / "pact-r115-pre-2" / "config.json").is_file()

    # R116-TEST-L2 (kills M13): on an already-bound legacy_root (_marker_preexisted=True),
    # unlinking lock file(s) before a post-__enter__ fault makes __enter__ recreate them
    # (_created_*_lock=True); rollback MUST preserve the recreated lock files, existing
    # marker, and legacy_root binding rather than tearing them down.
    r116_pre_state_file = (
        r115_state_pre
        / "antigravity"
        / "board"
        / "projects"
        / r115_pre_created_2["project_id"]
        / "state.json"
    )
    r115_ns_lock_path.unlink()
    r115_shared_lock_path.unlink()
    with monkeypatch.context() as mp_r116_m13:
        mp_r116_m13.setattr("pact_harness.mcp.board._write_state", _fail_write_state)
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": "s-r116-pre-3",
                    "team": "pact-r116-pre-3",
                    "legacy_root": str(r115_pre_empty),
                },
                r115_opts_pre,
            ),
            "board_io_error",
        )
    assert r115_ns_lock_path.is_file()
    assert r115_shared_lock_path.is_file()
    assert r115_marker_path.read_bytes() == r115_marker_bytes
    assert (
        json.loads(r116_pre_state_file.read_text(encoding="utf-8"))["project"]["legacy_root"]
        == str(r115_pre_empty.resolve())
    )
    assert not (r115_pre_empty / "teams" / "pact-r116-pre-3").exists()
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-r116-pre-3",
                "team": "pact-r116-pre-3",
                "legacy_root": str(r115_pre_empty),
            },
            r115_opts_pre,
        )
    )
    assert (r115_pre_empty / "teams" / "pact-r116-pre-3" / "config.json").is_file()


def test_antigravity_legacy_root_platform_alias_reuse_symlinks_and_nondir_leaf_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "project-refuse-alias"
    project.mkdir()

    # (L) R115-SEC-N2: Re-using a root-owned OS platform-alias ancestor (e.g. /tmp -> /private/tmp)
    # matches stored canonical legacy_root without failing legacy_root_mismatch, while user-owned
    # symlinks (ancestor or leaf) and leaf symlinks are still refused with unsafe_state and genuine
    # different paths raise legacy_root_mismatch with zero directory creation.
    if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() != 0:
        r115_private_tmp = tmp_path / "r115-private-tmp"
        r115_private_tmp.mkdir()
        r115_private_tmp.chmod(0o700)
        r115_alias_tmp = tmp_path / "r115-alias-tmp"
        r115_alias_tmp.symlink_to(r115_private_tmp, target_is_directory=True)
        r115_alias_st = os.lstat(r115_alias_tmp)

        r115_root_leaf_sym = tmp_path / "r115-root-leaf-sym"
        r115_root_leaf_sym.symlink_to(r115_private_tmp / "proj-alias-root", target_is_directory=True)
        r115_root_leaf_st = os.lstat(r115_root_leaf_sym)

        root_alias_keys = {
            (r115_alias_st.st_dev, r115_alias_st.st_ino),
            (r115_root_leaf_st.st_dev, r115_root_leaf_st.st_ino),
        }
        real_stat_r115 = os.stat

        def _stat_with_root_platform_alias(*args: Any, **kwargs: Any) -> os.stat_result:
            res = real_stat_r115(*args, **kwargs)
            if (
                kwargs.get("follow_symlinks") is False
                and (res.st_dev, res.st_ino) in root_alias_keys
            ):
                fields = list(res)
                fields[stat.ST_UID] = 0
                return os.stat_result(fields)
            return res

        r115_alias_state = tmp_path / "state-r115-alias"
        r115_alias_opts = ToolOptions(adapter_id="antigravity", state_root=r115_alias_state)
        r115_alias_legacy = r115_alias_tmp / "proj-alias-root"
        r115_canonical_legacy = (r115_private_tmp / "proj-alias-root").resolve()

        with monkeypatch.context() as mp_r115_alias:
            mp_r115_alias.setattr(os, "stat", _stat_with_root_platform_alias)
            # (L1) Team 1 binds via root-owned platform alias; stored legacy_root is canonical.
            created_alias_1 = _ok(
                call_board_tool(
                    "pact_team_create",
                    {
                        "project_dir": str(project),
                        "session_id": "s-r115-alias-1",
                        "team": "pact-r115-alias-1",
                        "legacy_root": str(r115_alias_legacy),
                    },
                    r115_alias_opts,
                )
            )
            alias_state_file = (
                r115_alias_state
                / "antigravity"
                / "board"
                / "projects"
                / created_alias_1["project_id"]
                / "state.json"
            )
            stored_alias_root = json.loads(alias_state_file.read_text(encoding="utf-8"))[
                "project"
            ]["legacy_root"]
            assert stored_alias_root == str(r115_canonical_legacy)
            assert Path(stored_alias_root) != r115_alias_legacy

            # Team 2 re-uses the exact same platform-alias path and succeeds cleanly.
            _ok(
                call_board_tool(
                    "pact_team_create",
                    {
                        "project_dir": str(project),
                        "session_id": "s-r115-alias-2",
                        "team": "pact-r115-alias-2",
                        "legacy_root": str(r115_alias_legacy),
                    },
                    r115_alias_opts,
                )
            )
            assert (r115_canonical_legacy / "teams" / "pact-r115-alias-2" / "config.json").is_file()

            # (L2) User-owned ancestor symlink, user-owned leaf symlink, and even a root-owned
            # leaf symlink pointing to stored MUST all be rejected with unsafe_state.
            r115_user_anc_sym = tmp_path / "r115-user-anc-sym"
            r115_user_anc_sym.symlink_to(r115_private_tmp, target_is_directory=True)
            r115_user_leaf_sym = tmp_path / "r115-user-leaf-sym"
            r115_user_leaf_sym.symlink_to(r115_canonical_legacy, target_is_directory=True)
            for sym_reuse in (
                str(r115_user_anc_sym / "proj-alias-root"),
                str(r115_user_leaf_sym),
                str(r115_root_leaf_sym),
            ):
                sym_err = _error(
                    call_board_tool(
                        "pact_team_create",
                        {
                            "project_dir": str(project),
                            "session_id": "s-r115-alias-sym",
                            "team": "pact-r115-alias-sym",
                            "legacy_root": sym_reuse,
                        },
                        r115_alias_opts,
                    ),
                    "unsafe_state",
                )
                assert "symlink" in sym_err["message"]

            # (L3) Genuine different paths (nonexistent direct, nonexistent under root alias,
            # and existing different dir) still raise legacy_root_mismatch with zero dir creation.
            r115_diff_direct = tmp_path / "r115-diff-direct" / "nested"
            r115_diff_via_alias = r115_alias_tmp / "r115-diff-alias" / "nested"
            r115_diff_existing = tmp_path / "r115-diff-existing"
            r115_diff_existing.mkdir()
            r115_diff_existing.chmod(0o700)
            for diff_candidate in (
                str(r115_diff_direct),
                str(r115_diff_via_alias),
                str(r115_diff_existing),
            ):
                _error(
                    call_board_tool(
                        "pact_team_create",
                        {
                            "project_dir": str(project),
                            "session_id": "s-r115-alias-diff",
                            "team": "pact-r115-alias-diff",
                            "legacy_root": diff_candidate,
                        },
                        r115_alias_opts,
                    ),
                    "legacy_root_mismatch",
                )
            assert not (tmp_path / "r115-diff-direct").exists()
            assert not (r115_private_tmp / "r115-diff-alias").exists()
            assert list(r115_diff_existing.iterdir()) == []

            # (L4) R116-COD-N1: non-dir leaf parity via platform alias — a different non-dir
            # leaf and a non-dir intermediate component both raise legacy_root_mismatch with
            # zero mutation, while a bound legacy_root replaced on disk by a regular file
            # raises unsafe_state identically via canonical path or root-owned platform alias.
            r116_other_leaf_file = r115_private_tmp / "r116-other-leaf-file"
            r116_other_leaf_file.write_text("other-leaf\n", encoding="utf-8")
            for r116_nondir_diff in (
                str(r115_alias_tmp / "r116-other-leaf-file"),
                str(r115_alias_tmp / "r116-other-leaf-file" / "nested"),
            ):
                _error(
                    call_board_tool(
                        "pact_team_create",
                        {
                            "project_dir": str(project),
                            "session_id": "s-r116-nondir-diff",
                            "team": "pact-r116-nondir-diff",
                            "legacy_root": r116_nondir_diff,
                        },
                        r115_alias_opts,
                    ),
                    "legacy_root_mismatch",
                )
            assert r116_other_leaf_file.is_file()
            assert r116_other_leaf_file.read_text(encoding="utf-8") == "other-leaf\n"

            r116_tamper_state = tmp_path / "state-r116-tamper"
            r116_tamper_opts = ToolOptions(
                adapter_id="antigravity", state_root=r116_tamper_state
            )
            r116_tamper_alias = r115_alias_tmp / "r116-tamper-root"
            r116_tamper_canonical = (r115_private_tmp / "r116-tamper-root").resolve()
            _ok(
                call_board_tool(
                    "pact_team_create",
                    {
                        "project_dir": str(project),
                        "session_id": "s-r116-tamper-1",
                        "team": "pact-r116-tamper-1",
                        "legacy_root": str(r116_tamper_alias),
                    },
                    r116_tamper_opts,
                )
            )
            shutil.rmtree(r116_tamper_canonical)
            r116_tamper_canonical.write_text("replaced-by-file\n", encoding="utf-8")
            for r116_tamper_req in (str(r116_tamper_canonical), str(r116_tamper_alias)):
                tamper_err = _error(
                    call_board_tool(
                        "pact_team_create",
                        {
                            "project_dir": str(project),
                            "session_id": "s-r116-tamper-2",
                            "team": "pact-r116-tamper-2",
                            "legacy_root": r116_tamper_req,
                        },
                        r116_tamper_opts,
                    ),
                    "unsafe_state",
                )
                assert "directory" in tamper_err["message"]
            assert r116_tamper_canonical.is_file()
            assert r116_tamper_canonical.read_text(encoding="utf-8") == "replaced-by-file\n"


def test_bridge_adoption_hardening_rejects_cross_project_missing_cwd_and_foreign_artifacts(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project-owned"
    other_project = tmp_path / "project-other"
    project.mkdir()
    other_project.mkdir()

    # Cross-project cwd in bridge mirror -> legacy_root_unowned.
    state_cross = tmp_path / "state-cross-project"
    cross_cfg = _write_bridge_team(
        state_cross, "session-cross", session_id="s1", cwd=other_project
    )
    cross_before = cross_cfg.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "session-cross"},
            ToolOptions(adapter_id="antigravity", state_root=state_cross),
        ),
        "legacy_root_unowned",
    )
    assert cross_cfg.read_bytes() == cross_before

    # Missing cwd / relative cwd / mismatched config name -> legacy_root_unowned.
    for label, kwargs in (
        ("missing-cwd", {"cwd": None}),
        ("relative-cwd", {"cwd": "."}),
        ("name-mismatch", {"cwd": project, "config_name": "other-name"}),
    ):
        state_case = tmp_path / f"state-{label}"
        _write_bridge_team(state_case, "session-case", session_id="s1", **kwargs)
        _error(
            call_board_tool(
                "pact_team_create",
                {"project_dir": str(project), "session_id": "s1", "team": "session-case"},
                ToolOptions(adapter_id="antigravity", state_root=state_case),
            ),
            "legacy_root_unowned",
        )

    # Foreign regular file inside teams/<entry>/ -> legacy_root_unowned.
    state_foreign_child = tmp_path / "state-foreign-child"
    cfg_fc = _write_bridge_team(state_foreign_child, "session-fc", session_id="s1", cwd=project)
    (cfg_fc.parent / "rogue.json").write_text('{"foreign":true}\n', encoding="utf-8")
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "session-fc"},
            ToolOptions(adapter_id="antigravity", state_root=state_foreign_child),
        ),
        "legacy_root_unowned",
    )

    # Non-empty inbox witness inside teams/<entry>/inboxes/ -> legacy_root_unowned.
    state_nonempty_inbox = tmp_path / "state-nonempty-inbox"
    cfg_ni = _write_bridge_team(state_nonempty_inbox, "session-ni", session_id="s1", cwd=project)
    inbox_path = cfg_ni.parent / "inboxes" / "team-lead.json"
    inbox_path.write_text('{"name":"team-lead","messages":[{"text":"real"}]}\n', encoding="utf-8")
    inbox_path.chmod(0o600)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "session-ni"},
            ToolOptions(adapter_id="antigravity", state_root=state_nonempty_inbox),
        ),
        "legacy_root_unowned",
    )

    # Symlink planted inside teams/<entry>/ and teams/<entry>/inboxes/ -> unsafe_state.
    outside_target = tmp_path / "outside-target.json"
    outside_target.write_text('{"messages":[]}\n', encoding="utf-8")

    state_link_lock = tmp_path / "state-link-lock"
    cfg_ll = _write_bridge_team(state_link_lock, "session-ll", session_id="s1", cwd=project)
    (cfg_ll.parent / ".config.lock").unlink()
    (cfg_ll.parent / ".config.lock").symlink_to(outside_target)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "session-ll"},
            ToolOptions(adapter_id="antigravity", state_root=state_link_lock),
        ),
        "unsafe_state",
    )

    state_link_inbox = tmp_path / "state-link-inbox"
    cfg_li = _write_bridge_team(state_link_inbox, "session-li", session_id="s1", cwd=project)
    (cfg_li.parent / "inboxes" / "escape.json").symlink_to(outside_target)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "session-li"},
            ToolOptions(adapter_id="antigravity", state_root=state_link_inbox),
        ),
        "unsafe_state",
    )


def test_bridge_config_overwrite_refuses_cross_session_lead_session_id_mismatch(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project-mismatch-sid"
    project.mkdir()
    state_root = tmp_path / "state-mismatch-sid"
    bridge_cfg = _write_bridge_team(
        state_root,
        "session-same-team",
        session_id="session-alpha",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    before_bytes = bridge_cfg.read_bytes()

    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "session-beta",
                "team": "session-same-team",
            },
            ToolOptions(adapter_id="antigravity", state_root=state_root),
        ),
        "malformed_state",
    )
    assert bridge_cfg.read_bytes() == before_bytes
    assert not (state_root / "antigravity" / "legacy-project.json").exists()


def test_cross_namespace_legacy_root_binding_refuses_with_legacy_project_conflict(
    tmp_path: Path,
) -> None:
    project_a = tmp_path / "project-a"
    project_b = tmp_path / "project-b"
    project_a.mkdir()
    project_b.mkdir()

    # Kimi binds state_root first -> Antigravity refused on both different and same project.
    kimi_first = tmp_path / "state-kimi-first"
    _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project_a), "session_id": "s1", "team": "pact-kimi"},
            ToolOptions(adapter_id="kimi-code", state_root=kimi_first),
        )
    )
    kimi_marker_before = (kimi_first / "kimi-code" / "legacy-project.json").read_bytes()
    for candidate_project in (project_b, project_a):
        _error(
            call_board_tool(
                "pact_team_create",
                {"project_dir": str(candidate_project), "session_id": "s2", "team": "pact-ag"},
                ToolOptions(adapter_id="antigravity", state_root=kimi_first),
            ),
            "legacy_project_conflict",
        )
    assert (kimi_first / "kimi-code" / "legacy-project.json").read_bytes() == kimi_marker_before
    assert not (kimi_first / "antigravity" / "legacy-project.json").exists()

    # Antigravity binds state_root first -> Kimi refused with legacy_project_conflict.
    ag_first = tmp_path / "state-ag-first"
    _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project_a), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=ag_first),
        )
    )
    ag_marker_before = (ag_first / "antigravity" / "legacy-project.json").read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project_b), "session_id": "s2", "team": "pact-kimi"},
            ToolOptions(adapter_id="kimi-code", state_root=ag_first),
        ),
        "legacy_project_conflict",
    )
    assert (ag_first / "antigravity" / "legacy-project.json").read_bytes() == ag_marker_before
    assert not (ag_first / "kimi-code" / "legacy-project.json").exists()


def test_fifo_at_bridge_config_or_board_state_fails_immediately_with_unsafe_state(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project-fifo"
    project.mkdir()

    # Planted FIFO at teams/<entry>/config.json must fail non-blocking via O_NONBLOCK.
    state_fifo_cfg = tmp_path / "state-fifo-cfg"
    team_dir = state_fifo_cfg / "teams" / "session-fifo"
    team_dir.mkdir(parents=True)
    (state_fifo_cfg / "teams").chmod(0o700)
    team_dir.chmod(0o700)
    os.mkfifo(team_dir / "config.json", 0o600)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "session-fifo"},
            ToolOptions(adapter_id="antigravity", state_root=state_fifo_cfg),
        ),
        "unsafe_state",
    )

    # Planted FIFO at board state.json must also fail immediately with unsafe_state.
    state_fifo_board = tmp_path / "state-fifo-board"
    options = ToolOptions(adapter_id="antigravity", state_root=state_fifo_board)
    created = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            options,
        )
    )
    state_file = (
        state_fifo_board
        / "antigravity"
        / "board"
        / "projects"
        / created["project_id"]
        / "state.json"
    )
    state_file.unlink()
    os.mkfifo(state_file, 0o600)
    lead = {
        "project_dir": str(project),
        "session_id": "s1",
        "team": "pact-ag",
        "actor": {"role": "lead", "name": "team-lead", "token": created["token"]},
    }
    _error(call_board_tool("pact_team_get", lead, options), "unsafe_state")


@pytest.mark.parametrize(
    "bad_project_id",
    [
        "../escape",
        "short",
        "A" * 64,
        "g" * 64,
        "0" * 63,
        "0" * 65,
        "",
        None,
    ],
)
def test_board_journal_session_directory_rejects_malformed_project_id(
    tmp_path: Path, bad_project_id: Any
) -> None:
    with pytest.raises(BoardError) as exc:
        board_journal.session_directory(
            tmp_path, bad_project_id, "session-1", namespace="antigravity"
        )
    assert exc.value.code == "invalid_project"

    valid_id = "0123456789abcdef" * 4
    resolved = board_journal.session_directory(
        tmp_path, valid_id, "session-1", namespace="antigravity"
    )
    assert resolved.parent.parent.name == valid_id


def test_call_board_tool_rejects_unknown_adapter_namespace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pact_harness.mcp import board_tools as board_tools_mod

    project = tmp_path / "project-unknown-adapter"
    project.mkdir()
    state_root = tmp_path / "state-unknown-adapter"
    state_root.mkdir()
    for bad_adapter in ("dsh", "claude-code", "unknown-host", "", "   ", 123, ["mcp"]):
        _error(
            call_board_tool(
                "pact_team_create",
                {"project_dir": str(project), "session_id": "s1", "team": "pact-test"},
                SimpleNamespace(adapter_id=bad_adapter, state_root=state_root),
            ),
            "invalid_namespace",
        )
    assert list(state_root.iterdir()) == []

    # R73-Cold-S2: _board_namespace() runs BEFORE _state_root() so unsupported or
    # non-string adapter_id values fail immediately without touching resolve_state_root().
    observed_state_root_adapters: list[Any] = []

    def _spy_resolve_state_root(*, adapter: Any = None, **kwargs: Any) -> Any:
        observed_state_root_adapters.append(adapter)
        return SimpleNamespace(path=state_root)

    with monkeypatch.context() as mp_ns:
        mp_ns.setattr(board_tools_mod, "resolve_state_root", _spy_resolve_state_root)
        for bad_adapter in ("dsh", "claude-code", "unknown-host", "", 123, ["mcp"]):
            _error(
                call_board_tool(
                    "pact_team_create",
                    {"project_dir": str(project), "session_id": "s1", "team": "pact-test"},
                    SimpleNamespace(adapter_id=bad_adapter, state_root=None),
                ),
                "invalid_namespace",
            )
        assert observed_state_root_adapters == []

        # R73-Cold-S2: legacy "generic" and padded " generic " aliases normalize to "mcp"
        # for both _board_namespace() and _state_root(), routing to the "kimi-code" namespace.
        created = _ok(
            call_board_tool(
                "pact_team_create",
                {"project_dir": str(project), "session_id": "s-generic", "team": "pact-generic"},
                ToolOptions(adapter_id="generic", state_root=None),
            )
        )
        assert observed_state_root_adapters == ["mcp"]

        lead = {
            "project_dir": str(project),
            "session_id": "s-generic",
            "team": "pact-generic",
            "actor": {
                "role": "lead",
                "name": created["actor"]["name"],
                "token": created["token"],
            },
        }
        padded_get = _ok(
            call_board_tool(
                "pact_team_get",
                lead,
                ToolOptions(adapter_id=" generic ", state_root=None),
            )
        )
        assert observed_state_root_adapters == ["mcp", "mcp"]
        assert padded_get["team"]["name"] == "pact-generic"

    # Verify "generic", " generic ", "mcp", and None all share the "kimi-code" namespace
    # across board tools while staying strictly isolated from "antigravity".
    generic_opts = ToolOptions(adapter_id="generic", state_root=state_root)
    padded_opts = ToolOptions(adapter_id=" generic ", state_root=state_root)
    mcp_opts = ToolOptions(adapter_id="mcp", state_root=state_root)
    none_opts = SimpleNamespace(adapter_id=None, state_root=state_root)
    ag_opts = ToolOptions(adapter_id="antigravity", state_root=state_root)

    assert _ok(call_board_tool("pact_team_get", lead, mcp_opts))["team"]["name"] == "pact-generic"
    assert _ok(call_board_tool("pact_team_get", lead, none_opts))["team"]["name"] == "pact-generic"

    _ok(
        call_board_tool(
            "pact_member_add",
            {**lead, "name": "coder", "agent_type": "pact-backend-coder"},
            generic_opts,
        )
    )
    created_task = _ok(
        call_board_tool(
            "pact_task_create",
            {
                **lead,
                "task_id": "task-gen-1",
                "subject": "Verify generic alias",
                "description": "Board task created through generic alias",
                "owner": "coder",
            },
            generic_opts,
        )
    )
    assert created_task["task"]["id"] == "task-gen-1"
    listed = _ok(call_board_tool("pact_task_list", lead, padded_opts))
    assert [task["id"] for task in listed["tasks"]] == ["task-gen-1"]
    sent = _ok(
        call_board_tool(
            "pact_message_send",
            {
                **lead,
                "to": "coder",
                "message": "Proceed via generic alias",
                "task_id": "task-gen-1",
            },
            generic_opts,
        )
    )
    assert sent["message"]["to"] == "coder"

    assert (state_root / "kimi-code" / "board").is_dir()
    assert not (state_root / "antigravity").exists()
    _error(call_board_tool("pact_team_get", lead, ag_opts), "state_not_found")
    ag_legacy = tmp_path / "ag-legacy-isolated"
    ag_legacy.mkdir()
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "s-ag-only",
                "team": "pact-ag-only",
                "legacy_root": str(ag_legacy),
            },
            ag_opts,
        )
    )
    _error(call_board_tool("pact_team_get", lead, ag_opts), "team_not_found")


def test_real_stdio_mcp_server_routes_antigravity_adapter_to_antigravity_namespace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "stdio-ag-project"
    plugin = tmp_path / "plugin"
    project.mkdir()
    plugin.mkdir()
    state_root = tmp_path / "stdio-pact-home"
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
            "--adapter",
            "antigravity",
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
        created = request(
            "tools/call",
            {
                "name": "pact_team_create",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                },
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
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "task_id": "ag-task",
                    "subject": "Antigravity stdio task",
                    "description": "Verify antigravity board namespace via stdio MCP",
                },
            },
        )
        assert task["isError"] is False
        assert task["structuredContent"]["task"]["id"] == "ag-task"

        # R101-SEC-B1: stdio MCP pact_message_send carrying JSON-escaped "\uD800"
        # succeeds cleanly with scrubbed "\ufffd" without crashing McpServer.serve().
        added_sur = request(
            "tools/call",
            {
                "name": "pact_member_add",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "name": "coder-stdio-sur",
                    "agent_type": "pact-backend-coder",
                },
            },
        )
        assert added_sur["isError"] is False
        sent_sur = request(
            "tools/call",
            {
                "name": "pact_message_send",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "to": "coder-stdio-sur",
                    "message": "stdio surrogate \ud800 payload",
                },
            },
        )
        assert sent_sur["isError"] is False
        assert sent_sur["structuredContent"]["message"]["message"] == "stdio surrogate \ufffd payload"

        # R102-SEC-S1 / COLD-R102-S1: McpServer stdio rejects lone surrogate, DEL, and C1
        # session_ids with clean invalid_session (not board_io_error: UnicodeEncodeError),
        # and surrogate actor token returns clean permission_denied.
        for bad_sid in ("sess-\ud800", "sess-\x7f", "sess-\x9b"):
            bad_sess_res = request(
                "tools/call",
                {
                    "name": "pact_team_create",
                    "arguments": {
                        "project_dir": str(project),
                        "session_id": bad_sid,
                        "team": "pact-bad-sid-stdio",
                    },
                },
            )
            assert bad_sess_res["isError"] is True
            assert bad_sess_res["structuredContent"]["error"]["code"] == "invalid_session"
            assert json.loads(bad_sess_res["content"][0]["text"]) == bad_sess_res["structuredContent"]

        bad_tok_res = request(
            "tools/call",
            {
                "name": "pact_team_get",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": "tok-\ud800"},
                },
            },
        )
        assert bad_tok_res["isError"] is True
        assert bad_tok_res["structuredContent"]["error"]["code"] == "permission_denied"
        assert json.loads(bad_tok_res["content"][0]["text"]) == bad_tok_res["structuredContent"]

        # R102-COD-M2 Part B: stdio pact_task_create & pact_task_update scrub lone surrogates
        # before returning so content[0].text matches structuredContent with no literal \\ud800.
        created_sur_task = request(
            "tools/call",
            {
                "name": "pact_task_create",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "task_id": "ag-task-sur",
                    "subject": "PySub \ud800",
                    "description": "Desc \ud800",
                    "metadata": {"k\ud800": "v\ud800"},
                },
            },
        )
        assert created_sur_task["isError"] is False
        assert "\\ud800" not in created_sur_task["content"][0]["text"].lower()
        created_sur_text = json.loads(created_sur_task["content"][0]["text"])
        assert created_sur_text == created_sur_task["structuredContent"]
        assert created_sur_text["task"]["subject"] == created_sur_task["structuredContent"]["task"]["subject"] == "PySub \ufffd"
        assert created_sur_text["task"]["description"] == "Desc \ufffd"
        assert created_sur_text["task"]["metadata"] == {"k\ufffd": "v\ufffd"}

        updated_sur_res = request(
            "tools/call",
            {
                "name": "pact_task_update",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "task_id": "ag-task-sur",
                    "subject": "PySub \ud800 updated",
                    "description": "Desc \ud800 updated",
                    "metadata": {"k\ud800": "v\ud800-updated"},
                },
            },
        )
        assert updated_sur_res["isError"] is False
        assert "\\ud800" not in updated_sur_res["content"][0]["text"].lower()
        updated_sur_text = json.loads(updated_sur_res["content"][0]["text"])
        assert updated_sur_text == updated_sur_res["structuredContent"]
        assert updated_sur_text["task"]["subject"] == updated_sur_res["structuredContent"]["task"]["subject"] == "PySub \ufffd updated"
        assert updated_sur_text["task"]["description"] == "Desc \ufffd updated"
        assert updated_sur_text["task"]["metadata"] == {"k\ufffd": "v\ufffd-updated"}

        missing_sur_res = request(
            "tools/call",
            {
                "name": "pact_task_get",
                "arguments": {
                    "project_dir": str(project),
                    "session_id": "stdio-ag",
                    "team": "pact-ag-stdio",
                    "actor": {"role": actor["role"], "name": actor["name"], "token": token},
                    "task_id": "missing-\ud800",
                },
            },
        )
        assert missing_sur_res["isError"] is True
        assert missing_sur_res["structuredContent"]["error"]["code"] == "task_not_found"
        assert "\\ud800" not in missing_sur_res["content"][0]["text"].lower()
        assert json.loads(missing_sur_res["content"][0]["text"]) == missing_sur_res["structuredContent"]
    finally:
        stderr = ""
        try:
            if process.stdin is not None:
                process.stdin.close()
            returncode = process.wait(timeout=30)
            stderr = process.stderr.read() if process.stderr is not None else ""
        finally:
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
        if returncode != 0:
            raise AssertionError(stderr)

    ag_states = list(state_root.glob("antigravity/board/projects/*/state.json"))
    assert len(ag_states) == 1
    assert stat.S_IMODE(ag_states[0].stat().st_mode) == 0o600
    assert (state_root / "antigravity" / "legacy-project.json").is_file()
    assert not (state_root / "kimi-code").exists()

    # R101-SEC-B1: McpServer.serve() scrubs lone surrogates and falls back to
    # ensure_ascii=True when stdout is strict ASCII-encoded (LC_ALL=C).
    import io

    from pact_harness.mcp.server import McpServer

    ascii_in = io.StringIO(
        json.dumps({"jsonrpc": "2.0", "id": "id-\ud800-café", "method": "ping"}) + "\n"
    )
    ascii_buf = io.BytesIO()
    ascii_out = io.TextIOWrapper(ascii_buf, encoding="ascii", errors="strict")
    assert McpServer().serve(stdin=ascii_in, stdout=ascii_out) == 0
    served = json.loads(ascii_buf.getvalue().decode("ascii").strip())
    assert served == {"jsonrpc": "2.0", "id": "id-\ufffd-café", "result": {}}

    # R103-SEC-B2 Part C: wire-level content[0].text == structuredContent on SchemaError
    # unknown-key {"\uD800": 1} and BoardError("invalid_namespace", ...) via both handle() and serve().
    ag_server = McpServer(options=ToolOptions(adapter_id="antigravity", state_root=state_root))
    schema_req = {
        "jsonrpc": "2.0",
        "id": 101,
        "method": "tools/call",
        "params": {
            "name": "pact_team_create",
            "arguments": {
                "project_dir": str(project),
                "session_id": "s-sur-schema",
                "team": "pact-sur-schema",
                "\ud800": 1,
            },
        },
    }
    schema_handle_res = ag_server.handle(schema_req)["result"]
    assert schema_handle_res["isError"] is True
    assert schema_handle_res["structuredContent"]["error"]["code"] == "invalid_arguments"
    assert "\\ud800" not in schema_handle_res["content"][0]["text"].lower()
    assert "\ud800" not in schema_handle_res["content"][0]["text"]
    assert json.loads(schema_handle_res["content"][0]["text"]) == schema_handle_res["structuredContent"]
    assert "\ufffd" in schema_handle_res["structuredContent"]["error"]["message"]

    schema_out = io.StringIO()
    assert ag_server.serve(stdin=io.StringIO(json.dumps(schema_req) + "\n"), stdout=schema_out) == 0
    schema_serve_res = json.loads(schema_out.getvalue().strip())["result"]
    assert schema_serve_res == schema_handle_res
    assert "\\ud800" not in schema_serve_res["content"][0]["text"].lower()
    assert json.loads(schema_serve_res["content"][0]["text"]) == schema_serve_res["structuredContent"]

    bad_ns_server = McpServer(options=ToolOptions(adapter_id="bad-\ud800", state_root=state_root))
    bad_ns_req = {
        "jsonrpc": "2.0",
        "id": 102,
        "method": "tools/call",
        "params": {
            "name": "pact_team_create",
            "arguments": {
                "project_dir": str(project),
                "session_id": "s-bad-ns",
                "team": "pact-bad-ns",
            },
        },
    }
    bad_ns_handle_res = bad_ns_server.handle(bad_ns_req)["result"]
    assert bad_ns_handle_res["isError"] is True
    assert bad_ns_handle_res["structuredContent"]["error"]["code"] == "invalid_namespace"
    assert "\\ud800" not in bad_ns_handle_res["content"][0]["text"].lower()
    assert "\ud800" not in bad_ns_handle_res["content"][0]["text"]
    assert json.loads(bad_ns_handle_res["content"][0]["text"]) == bad_ns_handle_res["structuredContent"]
    assert "\ufffd" in bad_ns_handle_res["structuredContent"]["error"]["message"]

    bad_ns_out = io.StringIO()
    assert bad_ns_server.serve(stdin=io.StringIO(json.dumps(bad_ns_req) + "\n"), stdout=bad_ns_out) == 0
    bad_ns_serve_res = json.loads(bad_ns_out.getvalue().strip())["result"]
    assert bad_ns_serve_res == bad_ns_handle_res
    assert "\\ud800" not in bad_ns_serve_res["content"][0]["text"].lower()
    assert json.loads(bad_ns_serve_res["content"][0]["text"]) == bad_ns_serve_res["structuredContent"]

    # Close mcp/server.py:104-106 tool_internal_error coverage gap through handle() and serve().
    from pact_harness.mcp import server as server_mod

    def _boom_tool(_name: str, _arguments: Any, _options: Any) -> dict[str, Any]:
        raise RuntimeError("boom \ud800")

    boom_req = {
        "jsonrpc": "2.0",
        "id": 103,
        "method": "tools/call",
        "params": {"name": "pact_status", "arguments": {}},
    }
    with monkeypatch.context() as mp_boom:
        mp_boom.setattr(server_mod, "call_tool", _boom_tool)
        boom_handle_res = ag_server.handle(boom_req)["result"]
        assert boom_handle_res["isError"] is True
        assert boom_handle_res["structuredContent"]["error"]["code"] == "tool_internal_error"
        assert "\\ud800" not in boom_handle_res["content"][0]["text"].lower()
        assert "\ud800" not in boom_handle_res["content"][0]["text"]
        decoded_boom_handle = json.loads(boom_handle_res["content"][0]["text"])
        assert decoded_boom_handle == boom_handle_res["structuredContent"]
        assert "\ufffd" in decoded_boom_handle["error"]["message"]
        assert "\ufffd" in boom_handle_res["structuredContent"]["error"]["message"]

        boom_out = io.StringIO()
        assert ag_server.serve(stdin=io.StringIO(json.dumps(boom_req) + "\n"), stdout=boom_out) == 0
        boom_serve_res = json.loads(boom_out.getvalue().strip())["result"]
        assert boom_serve_res["isError"] is True
        assert boom_serve_res["structuredContent"]["error"]["code"] == "tool_internal_error"
        assert "\\ud800" not in boom_serve_res["content"][0]["text"].lower()
        assert "\ud800" not in boom_serve_res["content"][0]["text"]
        decoded_boom_serve = json.loads(boom_serve_res["content"][0]["text"])
        assert decoded_boom_serve == boom_serve_res["structuredContent"]
        assert "\ufffd" in decoded_boom_serve["error"]["message"]
        assert "\ufffd" in boom_serve_res["structuredContent"]["error"]["message"]

    # Unknown JSON-RPC method carrying \ud800 returns scrubbed \ufffd via handle() and serve().
    unknown_method_req = {"jsonrpc": "2.0", "id": "req-\ud800", "method": "bad/\ud800"}
    unknown_handle_resp = ag_server.handle(unknown_method_req)
    assert unknown_handle_resp["id"] == "req-\ufffd"
    assert unknown_handle_resp["error"]["code"] == -32601
    assert "\ud800" not in unknown_handle_resp["error"]["message"]
    assert "\ufffd" in unknown_handle_resp["error"]["message"]

    unknown_out = io.StringIO()
    assert ag_server.serve(stdin=io.StringIO(json.dumps(unknown_method_req) + "\n"), stdout=unknown_out) == 0
    unknown_serve_resp = json.loads(unknown_out.getvalue().strip())
    assert unknown_serve_resp == unknown_handle_resp

    # R104-TEST-M1 / M20-08b: direct McpServer.handle() scrubs lone surrogates in _result() request_id.
    assert ag_server.handle({"jsonrpc": "2.0", "id": "ping-\ud800", "method": "ping"}) == {
        "jsonrpc": "2.0",
        "id": "ping-\ufffd",
        "result": {},
    }

    # R105-TEST-B6: direct McpServer.handle() tools/call with lone-surrogate tool name
    # scrubs surrogates in the returned tool error text.
    bad_tool_resp = ag_server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "bad-\ud800"},
        }
    )
    assert bad_tool_resp is not None
    assert bad_tool_resp["result"]["isError"] is True
    bad_tool_text = bad_tool_resp["result"]["content"][0]["text"]
    assert "\ud800" not in bad_tool_text
    assert "\ufffd" in bad_tool_text

    # R103-SEC-N1 / R104-TEST-B1 (M20-08e) / R104-COD-S3:
    # - Depth-120000 JSON triggers RecursionError in json.loads -> -32700 parse error.
    # - Genuine JSON-RPC object with depth-1000 nested id parses in json.loads and hits
    #   RecursionError during _scrub_json_surrogates/dispatch -> exact -32600 error.
    # - Direct handle() and handle_message() with depth-1100 list id return exact -32600.
    # - serve()'s own except RecursionError guard catches both handle() raising RecursionError
    #   and deeply nested serialization responses while keeping the stdio stream alive.
    deep_stream = io.StringIO(
        ("[" * 120000 + "]" * 120000)
        + "\n"
        + ('{"jsonrpc":"2.0","id":' + "[" * 1000 + "1" + "]" * 1000 + ',"method":"ping"}')
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 104, "method": "tools/list"})
        + "\n"
    )
    deep_out = io.StringIO()
    assert ag_server.serve(stdin=deep_stream, stdout=deep_out) == 0
    deep_lines = [json.loads(line) for line in deep_out.getvalue().splitlines()]
    assert len(deep_lines) == 3
    assert deep_lines[0]["id"] is None
    assert deep_lines[0]["error"]["code"] == -32700
    assert "Parse error" in deep_lines[0]["error"]["message"]
    assert "maximum nesting depth exceeded" in deep_lines[0]["error"]["message"]
    assert deep_lines[1]["id"] is None
    assert deep_lines[1]["error"]["code"] == -32600
    assert "maximum nesting depth exceeded" in deep_lines[1]["error"]["message"]
    assert deep_lines[2]["id"] == 104
    assert len(deep_lines[2]["result"]["tools"]) == 19

    deep_nested_id: Any = 1
    for _ in range(1100):
        deep_nested_id = [deep_nested_id]
    deep_ping_payload = {"jsonrpc": "2.0", "id": deep_nested_id, "method": "ping"}
    deep_handle_resp = ag_server.handle(deep_ping_payload)
    assert deep_handle_resp is not None
    assert deep_handle_resp["id"] is None
    assert deep_handle_resp["error"]["code"] == -32600
    assert "maximum nesting depth exceeded" in deep_handle_resp["error"]["message"]

    deep_hm_resp = server_mod.handle_message(deep_ping_payload, options=ag_server.options)
    assert deep_hm_resp is not None
    assert deep_hm_resp["id"] is None
    assert deep_hm_resp["error"]["code"] == -32600
    assert "maximum nesting depth exceeded" in deep_hm_resp["error"]["message"]

    # R105-TEST-S2: direct handle() on initialize with deep-1100 id returns -32600
    # and keeps fresh_server.initialized == False (deferred self.initialized = True).
    fresh_server = server_mod.McpServer(options=ag_server.options)
    assert fresh_server.initialized is False
    deep_init_resp = fresh_server.handle(
        {"jsonrpc": "2.0", "id": deep_nested_id, "method": "initialize"}
    )
    assert deep_init_resp is not None
    assert deep_init_resp["id"] is None
    assert deep_init_resp["error"]["code"] == -32600
    assert "maximum nesting depth exceeded" in deep_init_resp["error"]["message"]
    assert fresh_server.initialized is False

    # COLD-R109-S3 / COLD-R117-S1: MCP initialize instructions reflect both adapter tier
    # (native hook enforcement vs advisory) and MCP board namespace availability.
    ag_init_resp = ag_server.handle(
        {"jsonrpc": "2.0", "id": 108, "method": "initialize", "params": {}}
    )
    assert ag_init_resp is not None
    ag_instr = ag_init_resp["result"]["instructions"]
    assert "MCP pact_gate and pact_event calls are advisory;" in ag_instr
    assert "native platform hooks enforce active PACT gates." in ag_instr
    assert "pact_team_*, pact_member_*, pact_task_*, and pact_message_*" in ag_instr

    kimi_init_resp = server_mod.handle_message(
        {"jsonrpc": "2.0", "id": 109, "method": "initialize", "params": {}},
        options=ToolOptions(adapter_id="kimi-code", state_root=ag_server.options.state_root),
    )
    assert kimi_init_resp is not None
    assert kimi_init_resp["result"]["instructions"] == ag_instr

    for no_board_native_adapter in ("dsh", "claude-code"):
        nb_resp = server_mod.handle_message(
            {"jsonrpc": "2.0", "id": 109, "method": "initialize", "params": {}},
            options=ToolOptions(
                adapter_id=no_board_native_adapter, state_root=ag_server.options.state_root
            ),
        )
        assert nb_resp is not None
        nb_instr = nb_resp["result"]["instructions"]
        assert "MCP pact_gate and pact_event calls are advisory;" in nb_instr, (
            no_board_native_adapter,
            nb_instr,
        )
        assert "native platform hooks enforce active PACT gates." in nb_instr, (
            no_board_native_adapter,
            nb_instr,
        )
        assert "unavailable for this adapter" in nb_instr, (no_board_native_adapter, nb_instr)
        assert "pact_team_*" not in nb_instr, (no_board_native_adapter, nb_instr)

    for advisory_board_adapter in ("mcp", "generic"):
        adv_resp = server_mod.handle_message(
            {"jsonrpc": "2.0", "id": 110, "method": "initialize", "params": {}},
            options=ToolOptions(
                adapter_id=advisory_board_adapter, state_root=ag_server.options.state_root
            ),
        )
        assert adv_resp is not None
        adv_instr = adv_resp["result"]["instructions"]
        assert adv_instr.startswith("PACT gate verdicts are advisory on this platform."), (
            advisory_board_adapter,
            adv_instr,
        )
        assert "native platform hooks" not in adv_instr, (advisory_board_adapter, adv_instr)
        assert "pact_team_*, pact_member_*, pact_task_*, and pact_message_*" in adv_instr

    unknown_adv_resp = server_mod.handle_message(
        {"jsonrpc": "2.0", "id": 110, "method": "initialize", "params": {}},
        options=ToolOptions(
            adapter_id="nonexistent-adapter-r109", state_root=ag_server.options.state_root
        ),
    )
    assert unknown_adv_resp is not None
    unknown_adv_instr = unknown_adv_resp["result"]["instructions"]
    assert unknown_adv_instr.startswith("PACT gate verdicts are advisory on this platform.")
    assert "native platform hooks" not in unknown_adv_instr
    assert "unavailable for this adapter" in unknown_adv_instr
    assert "pact_team_*" not in unknown_adv_instr

    # R119-COD-N2: mcp/server.py shares the single authoritative _adapter_has_native_hooks
    # seam in mcp/tools.py across initialize, tools/list, and pact_gate.
    from pact_harness.mcp import tools as tools_mod

    assert server_mod._adapter_has_native_hooks is tools_mod._adapter_has_native_hooks
    gate_probe_args = {
        "tool": {"canonical": "Read", "input": {"file_path": str(project / "a.py")}}
    }
    orig_tool_desc = {t["name"]: t["description"] for t in tools_mod.TOOL_DEFINITIONS}

    with monkeypatch.context() as mp_keyerr:
        mp_keyerr.setattr(
            tools_mod,
            "get_adapter",
            lambda _aid: (_ for _ in ()).throw(KeyError("missing")),
        )
        mp_keyerr.setattr(
            tools_mod,
            "_evaluate_event",
            lambda event, _opts: {"v": 1, "meta": {"adapter": event.adapter}, "directives": []},
        )
        ke_resp = server_mod.handle_message(
            {"jsonrpc": "2.0", "id": 111, "method": "initialize", "params": {}},
            options=ag_server.options,
        )
        assert ke_resp is not None
        assert ke_resp["result"]["instructions"].startswith(
            "PACT gate verdicts are advisory on this platform."
        )
        ke_list = server_mod.handle_message(
            {"jsonrpc": "2.0", "id": 1111, "method": "tools/list"},
            options=ag_server.options,
        )
        assert ke_list is not None
        ke_by_name = {t["name"]: t for t in ke_list["result"]["tools"]}
        assert ke_by_name["pact_event"]["description"] == orig_tool_desc["pact_event"]
        assert ke_by_name["pact_gate"]["description"] == orig_tool_desc["pact_gate"]
        ke_gate = tools_mod.call_tool("pact_gate", gate_probe_args, ag_server.options)
        assert ke_gate["isError"] is False
        assert "Advisory only: this platform does not enforce PACT verdicts." in ke_gate["content"][0]["text"]
        assert "Advisory MCP pre-check:" not in ke_gate["content"][0]["text"]

    # R110-COD-S3 / R119-COD-N2: Tier T1 (observed, lacking CONTROL_TOOL_VETO) receives advisory
    # instructions, tool descriptions, and pact_gate banner, never overclaiming native hooks.
    from pact_harness.capabilities import Capability, CapabilitySet

    class _ObservedT1Adapter:
        capabilities = CapabilitySet(
            frozenset({Capability.EVENT_TOOL_PRE, Capability.EVENT_TOOL_POST})
        )

    assert _ObservedT1Adapter.capabilities.tier.value == "T1"
    with monkeypatch.context() as mp_t1:
        mp_t1.setattr(tools_mod, "get_adapter", lambda _aid: _ObservedT1Adapter())
        mp_t1.setattr(
            tools_mod,
            "_evaluate_event",
            lambda event, _opts: {"v": 1, "meta": {"adapter": event.adapter}, "directives": []},
        )
        t1_resp = server_mod.handle_message(
            {"jsonrpc": "2.0", "id": 112, "method": "initialize", "params": {}},
            options=ag_server.options,
        )
        assert t1_resp is not None
        t1_instr = t1_resp["result"]["instructions"]
        assert t1_instr.startswith("PACT gate verdicts are advisory on this platform."), t1_instr
        assert "native platform hooks" not in t1_instr, t1_instr
        t1_list = server_mod.handle_message(
            {"jsonrpc": "2.0", "id": 1121, "method": "tools/list"},
            options=ag_server.options,
        )
        assert t1_list is not None
        t1_by_name = {t["name"]: t for t in t1_list["result"]["tools"]}
        assert t1_by_name["pact_event"]["description"] == orig_tool_desc["pact_event"]
        assert t1_by_name["pact_gate"]["description"] == orig_tool_desc["pact_gate"]
        t1_gate = tools_mod.call_tool("pact_gate", gate_probe_args, ag_server.options)
        assert t1_gate["isError"] is False
        assert "Advisory only: this platform does not enforce PACT verdicts." in t1_gate["content"][0]["text"]
        assert "Advisory MCP pre-check:" not in t1_gate["content"][0]["text"]

    original_handle = ag_server.handle

    def _raise_recursion_once(payload: Any) -> dict[str, Any] | None:
        if isinstance(payload, dict) and payload.get("id") == 105:
            raise RecursionError("simulated")
        return original_handle(payload)

    with monkeypatch.context() as mp_rec:
        mp_rec.setattr(ag_server, "handle", _raise_recursion_once)
        rec_stream = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 105, "method": "ping"})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 106, "method": "tools/list"})
            + "\n"
        )
        rec_out = io.StringIO()
        assert ag_server.serve(stdin=rec_stream, stdout=rec_out) == 0
        rec_lines = [json.loads(line) for line in rec_out.getvalue().splitlines()]
        assert len(rec_lines) == 2
        assert rec_lines[0]["id"] is None
        assert rec_lines[0]["error"]["code"] == -32600
        assert "maximum nesting depth exceeded" in rec_lines[0]["error"]["message"]
        assert rec_lines[1]["id"] == 106
        assert len(rec_lines[1]["result"]["tools"]) == 19

    def _return_deep_once(payload: Any) -> dict[str, Any] | None:
        if isinstance(payload, dict) and payload.get("id") == 107:
            return {"jsonrpc": "2.0", "id": 107, "result": {"deep": deep_nested_id}}
        return original_handle(payload)

    with monkeypatch.context() as mp_ser_rec:
        mp_ser_rec.setattr(ag_server, "handle", _return_deep_once)
        ser_stream = io.StringIO(
            json.dumps({"jsonrpc": "2.0", "id": 107, "method": "ping"})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 108, "method": "tools/list"})
            + "\n"
        )
        ser_out = io.StringIO()
        assert ag_server.serve(stdin=ser_stream, stdout=ser_out) == 0
        ser_lines = [json.loads(line) for line in ser_out.getvalue().splitlines()]
        assert len(ser_lines) == 2
        assert ser_lines[0]["id"] is None
        assert ser_lines[0]["error"]["code"] == -32600
        assert "maximum nesting depth exceeded" in ser_lines[0]["error"]["message"]
        assert ser_lines[1]["id"] == 108
        assert len(ser_lines[1]["result"]["tools"]) == 19

    # COLD-R112-S1: >4300-digit integer JSON-RPC line returns -32700 parse error
    # and serve() continues serving subsequent valid requests.
    huge_int_stream = io.StringIO(
        '{"jsonrpc":"2.0","id":'
        + ("9" * 5000)
        + ',"method":"ping"}\n'
        + '{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
        + "{malformed-json\n"
        + '{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
    )
    huge_int_out = io.StringIO()
    assert ag_server.serve(stdin=huge_int_stream, stdout=huge_int_out) == 0
    huge_int_lines = [json.loads(line) for line in huge_int_out.getvalue().splitlines()]
    assert len(huge_int_lines) == 4
    assert huge_int_lines[0]["id"] is None
    assert huge_int_lines[0]["error"]["code"] == -32700
    assert huge_int_lines[0]["error"]["message"].startswith("Parse error: ")
    assert "maximum nesting depth exceeded" not in huge_int_lines[0]["error"]["message"]
    assert huge_int_lines[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert huge_int_lines[2]["id"] is None
    assert huge_int_lines[2]["error"]["code"] == -32700
    assert huge_int_lines[2]["error"]["message"].startswith("Parse error: ")
    assert huge_int_lines[3] == {"jsonrpc": "2.0", "id": 2, "result": {}}

    real_json_loads = server_mod.json.loads

    def _empty_value_error_once(text: str) -> Any:
        if "empty-val-err" in text:
            raise ValueError("")
        return real_json_loads(text)

    with monkeypatch.context() as mp_valerr:
        mp_valerr.setattr(server_mod.json, "loads", _empty_value_error_once)
        ve_stream = io.StringIO(
            '{"jsonrpc":"2.0","id":"empty-val-err","method":"ping"}\n'
            + '{"jsonrpc":"2.0","id":3,"method":"ping"}\n'
        )
        ve_out = io.StringIO()
        assert ag_server.serve(stdin=ve_stream, stdout=ve_out) == 0
        ve_lines = [json.loads(line) for line in ve_out.getvalue().splitlines()]
        assert len(ve_lines) == 2
        assert ve_lines[0]["error"] == {
            "code": -32700,
            "message": "Parse error: invalid JSON value",
        }
        assert ve_lines[1] == {"jsonrpc": "2.0", "id": 3, "result": {}}


def test_live_antigravity_bridge_drains_board_and_acks_strictly_after_stdout_flush(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live unmocked E2E: antigravity_bridge drains MCP board on SessionStart/PreInvocation/PostInvocation and acks only after stdout flush."""
    import io

    from pact_harness import paths
    from pact_harness.adapters.antigravity_bridge import (
        record_spawned_children,
        run_cli_hook,
    )

    root = paths.find_harness_root()
    assert root is not None
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    assert plugin is not None and plugin.is_dir()

    # Vendored session_init.py refreshes $HOME/.claude/protocols/pact-plugin on SessionStart;
    # give the live hook execution its own isolated temp HOME while keeping hermetic_home's
    # sentinel untouched and never touching the real user HOME.
    bridge_home = tmp_path / "bridge-home"
    bridge_home.mkdir()
    monkeypatch.setenv("HOME", str(bridge_home))

    project = tmp_path / "project-bridge-board"
    project.mkdir()
    state_root = tmp_path / "pact-home"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)
    root_sid = "conv-root-live-e2e"
    child_sid = "conv-child-live-e2e"

    # Seed real MCP board team, teammate, and 3 unread messages (zero mocks).
    created = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": root_sid, "team": "pact-live-e2e"},
            options,
        )
    )
    lead = {
        "project_dir": str(project),
        "session_id": root_sid,
        "team": "pact-live-e2e",
        "actor": {"role": "lead", "name": "team-lead", "token": created["token"]},
    }
    added = _ok(
        call_board_tool(
            "pact_member_add",
            {**lead, "name": "coder-1", "agent_type": "pact-backend-coder"},
            options,
        )
    )
    coder = {
        **lead,
        "actor": {"role": "teammate", "name": "coder-1", "token": added["token"]},
    }

    msg_ss = _ok(
        call_board_tool(
            "pact_message_send",
            {**coder, "to": "team-lead", "message": "SessionStart board notice"},
            options,
        )
    )["message"]

    # Real pact-config.json pointing at isolated state_root with cold engine.
    cfg_path = tmp_path / "pact-config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["git_commit_check"],
                "gates": {},
                "defaultRole": "lead",
                "pluginRoot": str(plugin),
                "stateRoot": str(state_root),
                "python": sys.executable,
                "warmWorker": False,
            }
        ),
        encoding="utf-8",
    )

    ss_frame = {
        "hookEventName": "SessionStart",
        "conversationId": root_sid,
        "rootConversationId": root_sid,
        "cwd": str(project),
        "workspacePaths": [str(project)],
        "source": "startup",
    }

    # (1) Simulated stdout write failure MUST leave the drained board message unacked!
    class _BrokenStdout(io.StringIO):
        def write(self, _s: str) -> int:
            raise BrokenPipeError("simulated stdout pipe closed before flush")

    with pytest.raises(BrokenPipeError):
        run_cli_hook(
            ["--config", str(cfg_path), "--event", "SessionStart"],
            stdin=io.StringIO(json.dumps(ss_frame)),
            stdout=_BrokenStdout(),
            stderr=io.StringIO(),
        )
    still_unread = _ok(call_board_tool("pact_message_list", lead, options))["messages"]
    assert [m["id"] for m in still_unread] == [msg_ss["id"]]

    # (2) Working stdout drains on SessionStart AND acknowledges post-flush.
    out_ss = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(cfg_path), "--event", "SessionStart"],
            stdin=io.StringIO(json.dumps(ss_frame)),
            stdout=out_ss,
            stderr=io.StringIO(),
        )
        == 0
    )
    ss_resp = json.loads(out_ss.getvalue())
    assert any(
        msg_ss["id"] in step.get("systemMessage", {}).get("systemMessage", "")
        and "SessionStart board notice"
        in step.get("systemMessage", {}).get("systemMessage", "")
        for step in ss_resp.get("injectSteps", [])
    ), ss_resp
    assert _ok(call_board_tool("pact_message_list", lead, options))["messages"] == []

    # (3) PreInvocation drains a fresh board message to lead and acks post-flush.
    msg_pre = _ok(
        call_board_tool(
            "pact_message_send",
            {**coder, "to": "team-lead", "message": "PreInvocation board directive"},
            options,
        )
    )["message"]
    pre_frame = {
        "hookEventName": "PreInvocation",
        "conversationId": root_sid,
        "rootConversationId": root_sid,
        "cwd": str(project),
        "workspacePaths": [str(project)],
        "invocationNum": 1,
    }
    out_pre = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(cfg_path), "--event", "PreInvocation"],
            stdin=io.StringIO(json.dumps(pre_frame)),
            stdout=out_pre,
            stderr=io.StringIO(),
        )
        == 0
    )
    pre_resp = json.loads(out_pre.getvalue())
    assert any(
        msg_pre["id"] in step.get("systemMessage", {}).get("systemMessage", "")
        and "PreInvocation board directive"
        in step.get("systemMessage", {}).get("systemMessage", "")
        for step in pre_resp.get("injectSteps", [])
    ), pre_resp
    assert _ok(call_board_tool("pact_message_list", lead, options))["messages"] == []

    # (4) PostInvocation drains a child teammate's board message using rootConversationId +
    # parent child-UUID persona mapping, acks post-flush, and a second PostInvocation returns {}.
    record_spawned_children(
        state_root,
        root_session_id=root_sid,
        child_specs=[{"TypeName": "pact-backend-coder", "Name": "coder-1"}],
        result_text=f"Spawned subagent pact-backend-coder with conversation id: {child_sid}",
        project_dir=str(project),
    )
    msg_post = _ok(
        call_board_tool(
            "pact_message_send",
            {**lead, "to": "coder-1", "message": "PostInvocation wake for coder-1"},
            options,
        )
    )["message"]
    post_frame = {
        "hookEventName": "PostInvocation",
        "conversationId": child_sid,
        "rootConversationId": root_sid,
        "cwd": str(project),
        "workspacePaths": [str(project)],
    }

    # (4a) Simulated PostInvocation stdout flush() failure MUST leave message unacked!
    class _BrokenFlushStdout(io.StringIO):
        def flush(self) -> None:
            raise BrokenPipeError("simulated PostInvocation stdout flush failure")

    with pytest.raises(BrokenPipeError):
        run_cli_hook(
            ["--config", str(cfg_path), "--event", "PostInvocation"],
            stdin=io.StringIO(json.dumps(post_frame)),
            stdout=_BrokenFlushStdout(),
            stderr=io.StringIO(),
        )
    still_unread_post = _ok(call_board_tool("pact_message_list", coder, options))["messages"]
    assert [m["id"] for m in still_unread_post] == [msg_post["id"]]

    out_post = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(cfg_path), "--event", "PostInvocation"],
            stdin=io.StringIO(json.dumps(post_frame)),
            stdout=out_post,
            stderr=io.StringIO(),
        )
        == 0
    )
    post_resp = json.loads(out_post.getvalue())
    assert any(
        msg_post["id"] in step.get("systemMessage", {}).get("systemMessage", "")
        and "PostInvocation wake for coder-1"
        in step.get("systemMessage", {}).get("systemMessage", "")
        for step in post_resp.get("injectSteps", [])
    ), post_resp
    assert _ok(call_board_tool("pact_message_list", coder, options))["messages"] == []

    out_post_again = io.StringIO()
    assert (
        run_cli_hook(
            ["--config", str(cfg_path), "--event", "PostInvocation"],
            stdin=io.StringIO(json.dumps(post_frame)),
            stdout=out_post_again,
            stderr=io.StringIO(),
        )
        == 0
    )
    assert json.loads(out_post_again.getvalue()) == {}


@pytest.mark.parametrize("namespace", ["kimi-code", "antigravity"])
def test_shared_lock_dir_tightens_preexisting_0755_for_both_namespaces(
    tmp_path: Path, namespace: str
) -> None:
    """COLD-N1: pre-existing owner-owned 0755 pact-harness/ succeeds and tightens to 0700."""
    project = tmp_path / f"project-{namespace}"
    project.mkdir()
    state_root = tmp_path / f"state-{namespace}"
    shared_dir = state_root / "pact-harness"
    shared_dir.mkdir(parents=True)
    shared_dir.chmod(0o755)
    assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o755

    created = Board(state_root, namespace=namespace).create_team(
        project, f"session-{namespace}", "pact-tighten"
    )
    assert created["team"]["name"] == "pact-tighten"
    assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o700
    shared_lock = shared_dir / ".legacy-projection.lock"
    assert shared_lock.is_file()
    assert stat.S_IMODE(shared_lock.stat().st_mode) == 0o600

    # R27-S2: creating pact-harness/ under a setgid (0o2700) state_root clears inherited setgid to exact 0o700.
    sgid_root = tmp_path / f"state-sgid-{namespace}"
    sgid_root.mkdir()
    sgid_root.chmod(0o2700)
    assert stat.S_IMODE(sgid_root.stat().st_mode) == 0o2700
    sgid_created = Board(sgid_root, namespace=namespace).create_team(
        project, f"session-sgid-{namespace}", "pact-sgid"
    )
    assert sgid_created["team"]["name"] == "pact-sgid"
    assert stat.S_IMODE((sgid_root / "pact-harness").stat().st_mode) == 0o700
    assert stat.S_IMODE((sgid_root / namespace).stat().st_mode) == 0o700
    assert stat.S_IMODE((sgid_root / "teams").stat().st_mode) == 0o700
    assert stat.S_IMODE((sgid_root / "teams" / "pact-sgid").stat().st_mode) == 0o700

    # R27-S2: pre-existing special mode bits (0o1700, 0o1755, 0o2700) on pact-harness/ fail closed untouched.
    for special_mode in (0o1700, 0o1755, 0o2700):
        special_root = tmp_path / f"state-special-{namespace}-{oct(special_mode)}"
        special_dir = special_root / "pact-harness"
        special_dir.mkdir(parents=True)
        special_dir.chmod(special_mode)
        assert stat.S_IMODE(special_dir.stat().st_mode) == special_mode
        with pytest.raises(BoardError) as exc_special:
            Board(special_root, namespace=namespace).create_team(
                project, f"session-special-{namespace}", "pact-special"
            )
        assert exc_special.value.code == "unsafe_state"
        assert stat.S_IMODE(special_dir.stat().st_mode) == special_mode

    # R28-S1(1): when CWD or $HOME is <state_root>/pact-harness at 0o755, fail closed without fchmod.
    cwd_root = tmp_path / f"state-cwd-{namespace}"
    cwd_pact_dir = cwd_root / "pact-harness"
    cwd_pact_dir.mkdir(parents=True)
    cwd_pact_dir.chmod(0o755)
    prev_cwd = os.getcwd()
    try:
        os.chdir(cwd_pact_dir)
        with pytest.raises(BoardError) as exc_cwd:
            Board(cwd_root, namespace=namespace).create_team(
                project, f"session-cwd-{namespace}", "pact-cwd"
            )
        assert exc_cwd.value.code == "unsafe_state"
        assert stat.S_IMODE(cwd_pact_dir.stat().st_mode) == 0o755
    finally:
        os.chdir(prev_cwd)

    home_root = tmp_path / f"state-home-{namespace}"
    home_pact_dir = home_root / "pact-harness"
    home_pact_dir.mkdir(parents=True)
    home_pact_dir.chmod(0o755)
    prev_home = os.environ.get("HOME")
    try:
        os.environ["HOME"] = str(home_pact_dir)
        with pytest.raises(BoardError) as exc_home:
            Board(home_root, namespace=namespace).create_team(
                project, f"session-home-{namespace}", "pact-home"
            )
        assert exc_home.value.code == "unsafe_state"
        assert stat.S_IMODE(home_pact_dir.stat().st_mode) == 0o755
    finally:
        if prev_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = prev_home

    # R28-S1(2) / MIN-R29-01: pre-existing 0o2700 / 0o1700 on teams/, <namespace>/, or <namespace>/board fail closed untouched.
    for target_sub in ("teams", namespace):
        for bad_special in (0o2700, 0o1700):
            sub_root = tmp_path / f"state-sub-{namespace}-{target_sub}-{oct(bad_special)}"
            sub_dir = sub_root / target_sub
            sub_dir.mkdir(parents=True)
            sub_dir.chmod(bad_special)
            assert stat.S_IMODE(sub_dir.stat().st_mode) == bad_special
            with pytest.raises(BoardError) as exc_sub:
                Board(sub_root, namespace=namespace).create_team(
                    project, f"session-sub-{namespace}", "pact-sub"
                )
            assert exc_sub.value.code == "unsafe_state"
            assert stat.S_IMODE(sub_dir.stat().st_mode) == bad_special
            if target_sub == namespace:
                assert not (sub_dir / "board").exists()
                assert "board directory permissions" in str(exc_sub.value)

    for bad_special in (0o2700, 0o1700):
        board_sub_root = tmp_path / f"state-board-sub-{namespace}-{oct(bad_special)}"
        ns_dir = board_sub_root / namespace
        board_dir = ns_dir / "board"
        board_dir.mkdir(parents=True)
        ns_dir.chmod(0o700)
        board_dir.chmod(bad_special)
        assert stat.S_IMODE(board_dir.stat().st_mode) == bad_special
        with pytest.raises(BoardError) as exc_board_sub:
            Board(board_sub_root, namespace=namespace).create_team(
                project, f"session-board-sub-{namespace}", "pact-board-sub"
            )
        assert exc_board_sub.value.code == "unsafe_state"
        assert "board directory permissions" in str(exc_board_sub.value)
        assert stat.S_IMODE(board_dir.stat().st_mode) == bad_special
        assert not (board_dir / "projects").exists()


@pytest.mark.parametrize("bad_mode", [0o775, 0o777])
@pytest.mark.parametrize("namespace", ["kimi-code", "antigravity"])
def test_shared_lock_dir_refuses_group_or_world_writable(
    tmp_path: Path, namespace: str, bad_mode: int
) -> None:
    """COLD-N1: group- or world-writable pact-harness/ fails closed with unsafe_state."""
    project = tmp_path / f"project-{namespace}-{oct(bad_mode)}"
    project.mkdir()
    state_root = tmp_path / f"state-{namespace}-{oct(bad_mode)}"
    shared_dir = state_root / "pact-harness"
    shared_dir.mkdir(parents=True)
    shared_dir.chmod(bad_mode)

    with pytest.raises(BoardError) as exc:
        Board(state_root, namespace=namespace).create_team(
            project, "session-bad-mode", "pact-refuse"
        )
    assert exc.value.code == "unsafe_state"
    assert stat.S_IMODE(shared_dir.stat().st_mode) == bad_mode


@pytest.mark.parametrize("namespace", ["kimi-code", "antigravity"])
def test_shared_lock_dir_refuses_symlink(tmp_path: Path, namespace: str) -> None:
    """COLD-N1: symlinked pact-harness/ fails closed with unsafe_state without touching target."""
    project = tmp_path / f"project-symlink-{namespace}"
    project.mkdir()
    outside = tmp_path / f"outside-shared-{namespace}"
    outside.mkdir()
    outside.chmod(0o700)
    state_root = tmp_path / f"state-symlink-{namespace}"
    state_root.mkdir()
    (state_root / "pact-harness").symlink_to(outside, target_is_directory=True)

    with pytest.raises(BoardError) as exc:
        Board(state_root, namespace=namespace).create_team(
            project, "session-symlink", "pact-refuse"
        )
    assert exc.value.code == "unsafe_state"
    assert list(outside.iterdir()) == []


def test_bridge_adoption_refuses_0644_config_json_and_accepts_0600(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """COLD-N11: 0644 bridge config.json fails closed with unsafe_state; 0600 adopts cleanly."""
    project = tmp_path / "project-config-mode"
    project.mkdir()
    state_root = tmp_path / "state-config-mode"
    cfg_path = _write_bridge_team(
        state_root,
        "session-mode",
        session_id="sid-mode",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    cfg_path.chmod(0o644)
    before_bytes = cfg_path.read_bytes()

    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-mode", "team": "session-mode"},
            ToolOptions(adapter_id="antigravity", state_root=state_root),
        ),
        "unsafe_state",
    )
    assert cfg_path.read_bytes() == before_bytes
    assert not (state_root / "antigravity" / "legacy-project.json").exists()

    cfg_path.chmod(0o600)
    created = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-mode", "team": "session-mode"},
            ToolOptions(adapter_id="antigravity", state_root=state_root),
        )
    )
    assert created["team"]["name"] == "session-mode"
    adopted = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "mirroredBy" not in adopted
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600

    # R29-S2: special mode bits on sibling bridge team dir (0o2700), inboxes/ (0o1700),
    # and config.json (0o2600) fail closed with BoardError("unsafe_state") untouched.
    sr_sib_dir = tmp_path / "state-r29-sib-dir"
    _write_bridge_team(
        sr_sib_dir, "session-sibling1", session_id="sid-sib1", mirrored_by="antigravity-bridge", cwd=project
    )
    sib1_dir = sr_sib_dir / "teams" / "session-sibling1"
    sib1_dir.chmod(0o2700)
    assert stat.S_IMODE(sib1_dir.stat().st_mode) == 0o2700
    with pytest.raises(BoardError) as exc_sib1:
        Board(sr_sib_dir, namespace="antigravity").create_team(project, "sid-new1", "session-new1")
    assert exc_sib1.value.code == "unsafe_state"
    assert stat.S_IMODE(sib1_dir.stat().st_mode) == 0o2700

    sr_sib_inboxes = tmp_path / "state-r29-sib-inboxes"
    _write_bridge_team(
        sr_sib_inboxes, "session-sibling2", session_id="sid-sib2", mirrored_by="antigravity-bridge", cwd=project
    )
    sib2_inboxes = sr_sib_inboxes / "teams" / "session-sibling2" / "inboxes"
    sib2_inboxes.chmod(0o1700)
    assert stat.S_IMODE(sib2_inboxes.stat().st_mode) == 0o1700
    with pytest.raises(BoardError) as exc_sib2:
        Board(sr_sib_inboxes, namespace="antigravity").create_team(project, "sid-new2", "session-new2")
    assert exc_sib2.value.code == "unsafe_state"
    assert stat.S_IMODE(sib2_inboxes.stat().st_mode) == 0o1700

    sr_sib_cfg = tmp_path / "state-r29-sib-cfg"
    sib3_cfg = _write_bridge_team(
        sr_sib_cfg, "session-sibling3", session_id="sid-sib3", mirrored_by="antigravity-bridge", cwd=project
    )
    sib3_cfg.chmod(0o2600)
    assert stat.S_IMODE(sib3_cfg.stat().st_mode) == 0o2600
    with pytest.raises(BoardError) as exc_sib3:
        Board(sr_sib_cfg, namespace="antigravity").create_team(project, "sid-new3", "session-new3")
    assert exc_sib3.value.code == "unsafe_state"
    assert stat.S_IMODE(sib3_cfg.stat().st_mode) == 0o2600

    # R29-S2: board.py _check_regular refuses 0o2600 state.json; board_journal.py refuses 0o2700 sessions/ & 0o2600 journal.
    _, project_id = _canonical_project(project, namespace="antigravity")
    board_proj_dir = state_root / "antigravity" / "board" / "projects" / project_id
    state_json = board_proj_dir / "state.json"
    state_json.chmod(0o2600)
    assert stat.S_IMODE(state_json.stat().st_mode) == 0o2600
    with pytest.raises(BoardError) as exc_state_mode:
        Board(state_root, namespace="antigravity").create_team(project, "sid-extra", "session-extra")
    assert exc_state_mode.value.code == "unsafe_state"
    assert "permissions must be 0600" in str(exc_state_mode.value)
    assert stat.S_IMODE(state_json.stat().st_mode) == 0o2600
    state_json.chmod(0o600)

    j_dir = tmp_path / "journal-special-dir"
    j_dir.mkdir(mode=0o700)
    j_dir.chmod(0o700)
    j_sessions = j_dir / "sessions"
    j_sessions.mkdir(mode=0o700)
    j_sessions.chmod(0o2700)
    assert stat.S_IMODE(j_sessions.stat().st_mode) == 0o2700
    j_fd = os.open(j_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with pytest.raises(OSError, match="permissions must be 0700"):
            board_journal.flush_pending(
                j_fd,
                {"pending_journal": [{"session_id": "sid-j1", "event_id": "evt-1"}]},
            )
        j_sessions.chmod(0o700)
        j_sess = j_sessions / board_journal.session_component("sid-j1")
        j_sess.mkdir(mode=0o700)
        # MIN-R30-01: pre-existing 0o2700 sessions/<component>/ fails closed untouched.
        j_sess.chmod(0o2700)
        assert stat.S_IMODE(j_sess.stat().st_mode) == 0o2700
        with pytest.raises(OSError, match="journal session directory permissions must be 0700"):
            board_journal.flush_pending(
                j_fd,
                {"pending_journal": [{"session_id": "sid-j1", "event_id": "evt-1"}]},
            )
        assert stat.S_IMODE(j_sess.stat().st_mode) == 0o2700
        j_sess.chmod(0o700)
        j_file = j_sess / "session-journal.jsonl"
        j_file.write_text("", encoding="utf-8")
        j_file.chmod(0o2600)
        assert stat.S_IMODE(j_file.stat().st_mode) == 0o2600
        with pytest.raises(OSError, match="permissions must be 0600"):
            board_journal.flush_pending(
                j_fd,
                {"pending_journal": [{"session_id": "sid-j1", "event_id": "evt-1"}]},
            )
        assert stat.S_IMODE(j_file.stat().st_mode) == 0o2600
    finally:
        os.close(j_fd)

    # MIN-R30-01: flushing under a fresh setgid (0o2700) project dir clears inherited setgid to exact 0o700.
    j_sgid = tmp_path / "journal-sgid-project"
    j_sgid.mkdir(mode=0o700)
    j_sgid.chmod(0o2700)
    assert stat.S_IMODE(j_sgid.stat().st_mode) == 0o2700
    j_sgid_fd = os.open(j_sgid, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        board_journal.flush_pending(
            j_sgid_fd,
            {"pending_journal": [{"session_id": "sid-sgid", "event_id": "evt-sgid"}]},
        )
        sgid_sessions = j_sgid / "sessions"
        sgid_sess = sgid_sessions / board_journal.session_component("sid-sgid")
        assert stat.S_IMODE(sgid_sessions.stat().st_mode) == 0o700
        assert stat.S_IMODE(sgid_sess.stat().st_mode) == 0o700
        assert stat.S_IMODE((sgid_sess / "session-journal.jsonl").stat().st_mode) == 0o600
    finally:
        os.close(j_sgid_fd)

    # COLD-R112-S3: 4301-digit integers across all 8 MCP board/journal/legacy JSON parsers
    # map cleanly to malformed_state / legacy_root_unowned / OSError (never raw ValueError or board_io_error).
    big_int = "9" * 4301

    # 1) board.py: state.json
    sr_big_state = tmp_path / "r112-big-state"
    b_big_state = Board(sr_big_state, namespace="antigravity")
    b_big_state.create_team(project, "sid-big-state", "team-big-state")
    big_state_json = sr_big_state / "antigravity" / "board" / "projects" / project_id / "state.json"
    big_state_json.write_text('{"v": ' + big_int + "}\n", encoding="utf-8")
    big_state_json.chmod(0o600)
    with pytest.raises(BoardError) as exc_big_state:
        b_big_state.create_team(project, "sid-big-state-2", "team-big-state-2")
    assert exc_big_state.value.code == "malformed_state"
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-big-state-3", "team": "team-big-state-3"},
            ToolOptions(adapter_id="antigravity", state_root=sr_big_state),
        ),
        "malformed_state",
    )

    # 2) board_journal.py: session-journal.jsonl
    j_big_dir = tmp_path / "r112-big-journal"
    j_big_dir.mkdir(mode=0o700)
    j_big_dir.chmod(0o700)
    j_big_sess = j_big_dir / "sessions" / board_journal.session_component("sid-big-j")
    j_big_sess.mkdir(parents=True, mode=0o700)
    (j_big_dir / "sessions").chmod(0o700)
    j_big_sess.chmod(0o700)
    j_big_file = j_big_sess / "session-journal.jsonl"
    j_big_file.write_text('{"event_id": ' + big_int + "}\n", encoding="utf-8")
    j_big_file.chmod(0o600)
    j_big_fd = os.open(j_big_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with pytest.raises(OSError, match="journal contains malformed JSON"):
            board_journal.flush_pending(
                j_big_fd,
                {"pending_journal": [{"session_id": "sid-big-j", "event_id": "evt-big-j"}]},
            )
    finally:
        os.close(j_big_fd)

    # 3) board_legacy.py: _preflight_ownership_readonly (antigravity/legacy-project.json)
    sr_big_marker = tmp_path / "r112-big-marker"
    (sr_big_marker / "antigravity").mkdir(parents=True, mode=0o700)
    (sr_big_marker / "antigravity").chmod(0o700)
    marker_big = sr_big_marker / "antigravity" / "legacy-project.json"
    marker_big.write_text('{"v": ' + big_int + "}\n", encoding="utf-8")
    marker_big.chmod(0o600)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-big-m", "team": "team-big-m"},
            ToolOptions(adapter_id="antigravity", state_root=sr_big_marker),
        ),
        "malformed_state",
    )

    # 4) board_legacy.py: _read_marker (direct call after opening control_fd)
    txn_marker = LegacyTransaction(
        sr_big_marker,
        {"project": {"id": project_id, "canonical_path": str(project.resolve())}, "teams": {}},
        namespace="antigravity",
    )
    txn_marker.control_fd = os.open(
        sr_big_marker / "antigravity", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )
    try:
        with pytest.raises(BoardError) as exc_read_marker:
            txn_marker._read_marker()
        assert exc_read_marker.value.code == "malformed_state"
    finally:
        os.close(txn_marker.control_fd)
        txn_marker.control_fd = -1

    # 5) board_legacy.py: _assert_no_peer_namespace_binding (kimi-code/legacy-project.json)
    sr_big_peer = tmp_path / "r112-big-peer"
    (sr_big_peer / "kimi-code").mkdir(parents=True, mode=0o700)
    (sr_big_peer / "kimi-code").chmod(0o700)
    peer_big = sr_big_peer / "kimi-code" / "legacy-project.json"
    peer_big.write_text('{"v": ' + big_int + "}\n", encoding="utf-8")
    peer_big.chmod(0o600)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-big-peer", "team": "team-big-peer"},
            ToolOptions(adapter_id="antigravity", state_root=sr_big_peer),
        ),
        "malformed_state",
    )

    # 6) board_legacy.py: _assert_antigravity_bridge_inboxes (teams/<team>/inboxes/lead.json)
    sr_big_inbox = tmp_path / "r112-big-inbox"
    _write_bridge_team(
        sr_big_inbox, "session-big-inb", session_id="sid-big-inb", mirrored_by="antigravity-bridge", cwd=project
    )
    big_inb_file = sr_big_inbox / "teams" / "session-big-inb" / "inboxes" / "team-lead.json"
    big_inb_file.write_text('{"messages": [], "big": ' + big_int + "}\n", encoding="utf-8")
    big_inb_file.chmod(0o600)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-big-inb", "team": "session-big-inb"},
            ToolOptions(adapter_id="antigravity", state_root=sr_big_inbox),
        ),
        "legacy_root_unowned",
    )

    # 7) board_legacy.py: _assert_antigravity_bridge_team (teams/<team>/config.json)
    sr_big_cfg = tmp_path / "r112-big-cfg"
    big_cfg_file = _write_bridge_team(
        sr_big_cfg, "session-big-cfg", session_id="sid-big-cfg", mirrored_by="antigravity-bridge", cwd=project
    )
    big_cfg_file.write_text(
        '{"mirroredBy": "antigravity-bridge", "name": "session-big-cfg", "big": ' + big_int + "}\n",
        encoding="utf-8",
    )
    big_cfg_file.chmod(0o600)
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-big-cfg", "team": "session-big-cfg"},
            ToolOptions(adapter_id="antigravity", state_root=sr_big_cfg),
        ),
        "legacy_root_unowned",
    )

    # 8) board_legacy.py: _validate_existing (teams/<team>/config.json in bound legacy root)
    sr_big_existing = tmp_path / "r112-big-existing"
    b_big_existing = Board(sr_big_existing, namespace="antigravity")
    created_big_existing = b_big_existing.create_team(project, "sid-big-ex", "team-big-ex")
    ex_cfg = sr_big_existing / "teams" / "team-big-ex" / "config.json"
    ex_cfg.write_text('{"leadSessionId": "sid-big-ex", "big": ' + big_int + "}\n", encoding="utf-8")
    ex_cfg.chmod(0o600)
    _error(
        call_board_tool(
            "pact_member_add",
            {
                "project_dir": str(project),
                "session_id": "sid-big-ex",
                "team": "team-big-ex",
                "actor": {"role": "lead", "name": "team-lead", "token": created_big_existing["token"]},
                "name": "worker-big",
                "agent_type": "pact-backend-coder",
            },
            ToolOptions(adapter_id="antigravity", state_root=sr_big_existing),
        ),
        "malformed_state",
    )

    # R112-SEC-L2: POSIX st_uid == os.geteuid() ownership parity across board.py,
    # board_journal.py, and board_legacy.py (fail closed with unsafe_state / OSError).
    if os.name == "posix" and hasattr(os, "geteuid"):
        real_fstat = os.fstat
        foreign_uid = os.geteuid() + 1

        def _make_foreign_fstat(target_path: Path) -> Any:
            target_st = target_path.stat()
            target_key = (target_st.st_dev, target_st.st_ino)

            def _wrapped_fstat(fd: int) -> os.stat_result:
                res = real_fstat(fd)
                if (res.st_dev, res.st_ino) == target_key:
                    fields = list(res)
                    fields[stat.ST_UID] = foreign_uid
                    return os.stat_result(fields)
                return res

            return _wrapped_fstat

        # board.py: foreign board dir, board project dir, state.json, and state.lock
        for target in (
            state_root / "antigravity" / "board",
            board_proj_dir,
            state_json,
            board_proj_dir / "state.lock",
        ):
            with monkeypatch.context() as mp_uid:
                mp_uid.setattr(os, "fstat", _make_foreign_fstat(target))
                with pytest.raises(BoardError) as exc_uid:
                    Board(state_root, namespace="antigravity").create_team(
                        project, "sid-uid-fail", "team-uid-fail"
                    )
                assert exc_uid.value.code == "unsafe_state", target
                assert "must be owned by the current user" in str(exc_uid.value), target

        # board_journal.py: foreign sessions/ dir, session subdir, and session-journal.jsonl
        j_uid_dir = tmp_path / "r112-uid-journal"
        j_uid_dir.mkdir(mode=0o700)
        j_uid_dir.chmod(0o700)
        j_uid_fd = os.open(j_uid_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            board_journal.flush_pending(
                j_uid_fd,
                {"pending_journal": [{"session_id": "sid-uid-j", "event_id": "evt-uid-0"}]},
            )
            j_uid_sessions = j_uid_dir / "sessions"
            j_uid_sess = j_uid_sessions / board_journal.session_component("sid-uid-j")
            j_uid_file = j_uid_sess / "session-journal.jsonl"
            for j_target in (j_uid_sessions, j_uid_sess, j_uid_file):
                with monkeypatch.context() as mp_juid:
                    mp_juid.setattr(os, "fstat", _make_foreign_fstat(j_target))
                    with pytest.raises(OSError, match="must be owned by the current user"):
                        board_journal.flush_pending(
                            j_uid_fd,
                            {"pending_journal": [{"session_id": "sid-uid-j", "event_id": "evt-uid-1"}]},
                        )
            # Positive control: current user owns all journal paths -> flush succeeds
            board_journal.flush_pending(
                j_uid_fd,
                {"pending_journal": [{"session_id": "sid-uid-j", "event_id": "evt-uid-ok"}]},
            )
        finally:
            os.close(j_uid_fd)

        # board_legacy.py sibling helpers: _open_shared_lock_directory, _open_directory (teams/),
        # _check_regular (legacy-project.json & legacy.lock), _assert_antigravity_bridge_team,
        # and _assert_antigravity_bridge_inboxes.
        for leg_target in (
            state_root / "pact-harness",
            state_root / "teams",
            state_root / "antigravity" / "legacy-project.json",
            state_root / "antigravity" / "legacy.lock",
        ):
            with monkeypatch.context() as mp_luid:
                mp_luid.setattr(os, "fstat", _make_foreign_fstat(leg_target))
                with pytest.raises(BoardError) as exc_luid:
                    Board(state_root, namespace="antigravity").create_team(
                        project, "sid-luid-fail", "team-luid-fail"
                    )
                assert exc_luid.value.code == "unsafe_state", leg_target
                assert "must be owned by the current user" in str(exc_luid.value), leg_target

        sr_uid_bridge = tmp_path / "r112-uid-bridge"
        _write_bridge_team(
            sr_uid_bridge, "session-uid-br", session_id="sid-uid-br", mirrored_by="antigravity-bridge", cwd=project
        )
        for br_target in (
            sr_uid_bridge / "teams" / "session-uid-br",
            sr_uid_bridge / "teams" / "session-uid-br" / "inboxes",
        ):
            with monkeypatch.context() as mp_buid:
                mp_buid.setattr(os, "fstat", _make_foreign_fstat(br_target))
                with pytest.raises(BoardError) as exc_buid:
                    Board(sr_uid_bridge, namespace="antigravity").create_team(
                        project, "sid-other-br", "session-other-br"
                    )
                assert exc_buid.value.code == "unsafe_state", br_target
                assert "must be owned by the current user" in str(exc_buid.value), br_target


@pytest.mark.parametrize("namespace", ["kimi-code", "antigravity"])
def test_pact_harness_created_at_0700_under_umask_0002_allows_both_boards(
    tmp_path: Path, namespace: str
) -> None:
    """R3-S1: pact-harness/ created with mode 0o700 under umask 0002 works for both boards."""
    project = tmp_path / f"project-umask-{namespace}"
    project.mkdir()
    state_root = tmp_path / f"state-umask-{namespace}"
    state_root.mkdir()
    shared_dir = state_root / "pact-harness"
    previous_umask = os.umask(0o002)
    try:
        os.mkdir(shared_dir, 0o700)
    finally:
        os.umask(previous_umask)
    assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o700

    created = Board(state_root, namespace=namespace).create_team(
        project, f"session-umask-{namespace}", "pact-umask"
    )
    assert created["team"]["name"] == "pact-umask"
    assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((shared_dir / ".legacy-projection.lock").stat().st_mode) == 0o600


def test_cross_project_sibling_bridge_mirror_coexists_while_same_name_adoption_stays_refused(
    tmp_path: Path,
) -> None:
    """R5-B3(b): Repo A's bridge mirror does not block Repo B's distinct team, nor can Repo B adopt Repo A's team."""
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    state_root = tmp_path / "state-coexist"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)

    # Repo A ran /pact-bootstrap and mirrored teams/session-repo-a/.
    repo_a_cfg = _write_bridge_team(
        state_root,
        "session-repo-a",
        session_id="sid-repo-a",
        mirrored_by="antigravity-bridge",
        cwd=repo_a,
    )
    repo_a_before = repo_a_cfg.read_bytes()

    # Repo B creates its own distinct board team -> succeeds without touching Repo A's mirror.
    created_b = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(repo_b),
                "session_id": "sid-repo-b",
                "team": "session-repo-b",
            },
            options,
        )
    )
    assert created_b["team"]["name"] == "session-repo-b"
    assert (state_root / "teams" / "session-repo-b" / "config.json").is_file()
    assert repo_a_cfg.read_bytes() == repo_a_before

    # Follow-up: Repo B attempting to adopt/overwrite Repo A's bridge team MUST fail (even with matching session_id).
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(repo_b),
                "session_id": "sid-repo-a",
                "team": "session-repo-a",
            },
            options,
        ),
        "legacy_root_unowned",
    )
    assert repo_a_cfg.read_bytes() == repo_a_before


def test_foreign_non_slug_directory_in_teams_raises_legacy_root_unowned(tmp_path: Path) -> None:
    """R5-N1: a foreign non-slug directory like teams/My_Foreign_Team raises legacy_root_unowned, not malformed_state."""
    project = tmp_path / "project-nonslug"
    project.mkdir()
    state_root = tmp_path / "state-nonslug"
    foreign_dir = state_root / "teams" / "My_Foreign_Team"
    foreign_dir.mkdir(parents=True)
    (state_root / "teams").chmod(0o700)
    foreign_dir.chmod(0o700)
    sentinel = foreign_dir / "config.json"
    sentinel.write_text('{"name":"My_Foreign_Team"}\n', encoding="utf-8")
    sentinel.chmod(0o600)

    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "s1", "team": "pact-ag"},
            ToolOptions(adapter_id="antigravity", state_root=state_root),
        ),
        "legacy_root_unowned",
    )
    assert sentinel.read_text(encoding="utf-8") == '{"name":"My_Foreign_Team"}\n'
    assert not (state_root / "antigravity" / "legacy-project.json").exists()


def test_deleted_worktree_sibling_bridge_mirror_does_not_block_team_create(
    tmp_path: Path,
) -> None:
    """R6-B2(a): sibling bridge mirror pointing to a deleted git worktree coexists cleanly."""
    project = tmp_path / "active-repo"
    project.mkdir()
    state_root = tmp_path / "state-deleted-wt"
    deleted_wt = tmp_path / "prior-repo" / ".worktrees" / "cleaned-up-branch"
    assert not deleted_wt.exists()

    sibling_cfg = _write_bridge_team(
        state_root,
        "session-deleted-wt",
        session_id="sid-deleted-wt",
        mirrored_by="antigravity-bridge",
        cwd=deleted_wt,
    )
    sibling_before = sibling_cfg.read_bytes()

    created = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-current",
                "team": "session-current",
            },
            ToolOptions(adapter_id="antigravity", state_root=state_root),
        )
    )
    assert created["team"]["name"] == "session-current"
    assert (state_root / "teams" / "session-current" / "config.json").is_file()
    assert sibling_cfg.read_bytes() == sibling_before


def test_historical_dot_cwd_sibling_coexists_while_adopting_dot_cwd_same_team_stays_refused(
    tmp_path: Path,
) -> None:
    """R6-B2(b): historical '.' sibling mirror coexists, but adopting that '.' team is still refused."""
    project = tmp_path / "active-repo-dot"
    project.mkdir()
    state_root = tmp_path / "state-dot-sibling"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)

    sibling_cfg = _write_bridge_team(
        state_root,
        "session-dot-sibling",
        session_id="sid-dot",
        mirrored_by="antigravity-bridge",
        cwd=".",
    )
    sibling_before = sibling_cfg.read_bytes()

    created = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-fresh",
                "team": "session-fresh",
            },
            options,
        )
    )
    assert created["team"]["name"] == "session-fresh"
    assert sibling_cfg.read_bytes() == sibling_before

    # Adopting that same historical '.' mirror MUST remain refused.
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-dot",
                "team": "session-dot-sibling",
            },
            options,
        ),
        "legacy_root_unowned",
    )
    assert sibling_cfg.read_bytes() == sibling_before


def test_same_session_bridge_mirror_with_specialist_subdir_and_worktree_cwd_adopts_cleanly(
    tmp_path: Path,
) -> None:
    """R6-B2(c): same-session bridge mirror with specialist subdir/worktree cwds adopts cleanly."""
    project = tmp_path / "mono-repo"
    subdir = project / "packages" / "api"
    worktree_dir = project / ".worktrees" / "feat-sub"
    sibling_prefix_repo = tmp_path / "mono-repo-sibling"
    for directory in (subdir, worktree_dir, sibling_prefix_repo):
        directory.mkdir(parents=True)

    state_root = tmp_path / "state-subdir-adopt"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)

    cfg_path = _write_bridge_team(
        state_root,
        "session-multi-cwd",
        session_id="sid-multi",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    payload = json.loads(cfg_path.read_text(encoding="utf-8"))
    payload["members"].extend(
        [
            {
                "agentId": "api-coder@session-multi-cwd",
                "name": "api-coder",
                "agentType": "pact-backend-coder",
                "cwd": str(subdir),
                "joinedAt": 1734500001000,
                "backendType": "in-process",
            },
            {
                "agentId": "wt-tester@session-multi-cwd",
                "name": "wt-tester",
                "agentType": "pact-test-engineer",
                "cwd": str(worktree_dir),
                "joinedAt": 1734500002000,
                "backendType": "in-process",
            },
        ]
    )
    cfg_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    cfg_path.chmod(0o600)

    created = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-multi",
                "team": "session-multi-cwd",
            },
            options,
        )
    )
    assert created["team"]["name"] == "session-multi-cwd"
    adopted = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "mirroredBy" not in adopted
    assert adopted["leadSessionId"] == "sid-multi"

    # Follow-up pact_member_add succeeds on the adopted team.
    lead = {
        "project_dir": str(project),
        "session_id": "sid-multi",
        "team": "session-multi-cwd",
        "actor": {"role": "lead", "name": "team-lead", "token": created["token"]},
    }
    added = _ok(
        call_board_tool(
            "pact_member_add",
            {**lead, "name": "api-coder", "agent_type": "pact-backend-coder"},
            options,
        )
    )
    assert added["actor"]["name"] == "api-coder"

    # Sibling-prefix directory (/mono-repo-sibling vs /mono-repo) MUST still be refused!
    state_prefix = tmp_path / "state-prefix-trap"
    _write_bridge_team(
        state_prefix,
        "session-prefix",
        session_id="sid-prefix",
        mirrored_by="antigravity-bridge",
        cwd=sibling_prefix_repo,
    )
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-prefix",
                "team": "session-prefix",
            },
            ToolOptions(adapter_id="antigravity", state_root=state_prefix),
        ),
        "legacy_root_unowned",
    )


def test_r12_b1_session2_bridge_adoption_enforces_full_bridge_team_invariants(
    tmp_path: Path,
) -> None:
    """R12-B1: Session 2+ bridge adoption (marker already bound) enforces full _assert_antigravity_bridge_team invariants."""
    project = tmp_path / "project-s2"
    project.mkdir()
    outside = tmp_path / "outside-lock"
    outside.write_text("", encoding="utf-8")

    state_root = tmp_path / "state-s2"
    options = ToolOptions(adapter_id="antigravity", state_root=state_root)

    # Session 1 binds antigravity/legacy-project.json (self.marker is now present).
    _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-s1", "team": "session-s1"},
            options,
        )
    )
    assert (state_root / "antigravity" / "legacy-project.json").is_file()

    # (a) Session 2+ with 0o644 config.json -> rejected with unsafe_state.
    cfg_mode = _write_bridge_team(
        state_root,
        "session-s2-mode",
        session_id="sid-s2-mode",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    cfg_mode.chmod(0o644)
    mode_before = cfg_mode.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-s2-mode", "team": "session-s2-mode"},
            options,
        ),
        "unsafe_state",
    )
    assert cfg_mode.read_bytes() == mode_before

    # (b) Session 2+ with non-empty inboxes/team-lead.json -> rejected with legacy_root_unowned.
    cfg_inbox = _write_bridge_team(
        state_root,
        "session-s2-inbox",
        session_id="sid-s2-inbox",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    inbox_dir = cfg_inbox.parent / "inboxes"
    inbox_dir.mkdir(mode=0o700, exist_ok=True)
    inbox_dir.chmod(0o700)
    inbox_file = inbox_dir / "team-lead.json"
    inbox_file.write_text(
        json.dumps({"messages": [{"from": "peer", "text": "do not drop"}]}) + "\n",
        encoding="utf-8",
    )
    inbox_file.chmod(0o600)
    inbox_before = cfg_inbox.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-s2-inbox",
                "team": "session-s2-inbox",
            },
            options,
        ),
        "legacy_root_unowned",
    )
    assert cfg_inbox.read_bytes() == inbox_before

    # (c) Session 2+ with foreign rogue.json -> rejected with legacy_root_unowned.
    cfg_rogue = _write_bridge_team(
        state_root,
        "session-s2-rogue",
        session_id="sid-s2-rogue",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    rogue_file = cfg_rogue.parent / "rogue.json"
    rogue_file.write_text('{"rogue": true}\n', encoding="utf-8")
    rogue_file.chmod(0o600)
    rogue_before = cfg_rogue.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-s2-rogue",
                "team": "session-s2-rogue",
            },
            options,
        ),
        "legacy_root_unowned",
    )
    assert cfg_rogue.read_bytes() == rogue_before

    # (d) Session 2+ with symlinked .config.lock -> rejected with unsafe_state.
    cfg_lock = _write_bridge_team(
        state_root,
        "session-s2-lock",
        session_id="sid-s2-lock",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    lock_path = cfg_lock.parent / ".config.lock"
    lock_path.unlink(missing_ok=True)
    lock_path.symlink_to(outside)
    lock_before = cfg_lock.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-s2-lock",
                "team": "session-s2-lock",
            },
            options,
        ),
        "unsafe_state",
    )
    assert cfg_lock.read_bytes() == lock_before

    # Positive control: clean Session 2+ bridge-mirrored team (0o700 dir, 0o600 config.json,
    # 0o700 inboxes/ with 0o600 empty witness, 0o600 .config.lock) adopts cleanly!
    cfg_clean = _write_bridge_team(
        state_root,
        "session-s2-clean",
        session_id="sid-s2-clean",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    clean_lock = cfg_clean.parent / ".config.lock"
    clean_lock.write_text("", encoding="utf-8")
    clean_lock.chmod(0o600)
    clean_inboxes = cfg_clean.parent / "inboxes"
    clean_inboxes.mkdir(mode=0o700, exist_ok=True)
    clean_inboxes.chmod(0o700)
    clean_witness = clean_inboxes / "team-lead.json"
    clean_witness.write_text('{"messages": []}\n', encoding="utf-8")
    clean_witness.chmod(0o600)

    adopted_res = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project),
                "session_id": "sid-s2-clean",
                "team": "session-s2-clean",
            },
            options,
        )
    )
    assert adopted_res["team"]["name"] == "session-s2-clean"
    adopted_doc = json.loads(cfg_clean.read_text(encoding="utf-8"))
    assert "mirroredBy" not in adopted_doc
    assert adopted_doc["leadSessionId"] == "sid-s2-clean"


def test_r13_s3_order1_and_order2_bridge_member_preservation_lifecycle_and_tamper_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R13-S3: Antigravity board projection preserves bridge-mirrored members across Order 1/Order 2 and fails closed on tampering."""
    import importlib.util
    import sys

    from pact_harness.adapters.antigravity_bridge import ensure_team, record_team_member

    project = tmp_path / "project-r13-s3"
    outside_project = tmp_path / "outside-r13-s3"
    project.mkdir()
    outside_project.mkdir()

    # --- Order 1: ensure_team + record_team_member("secretary") -> pact_team_create ---
    state_ord1 = tmp_path / "state-ord1"
    state_ord1.mkdir(mode=0o700)
    state_ord1.chmod(0o700)
    opt1 = ToolOptions(adapter_id="antigravity", state_root=state_ord1)

    ensure_team(
        state_ord1,
        team_name="session-ord1",
        session_id="sid-ord1",
        cwd=str(project),
    )
    record_team_member(
        state_ord1,
        team_name="session-ord1",
        session_id="sid-ord1",
        cwd=str(project),
        name="secretary",
        agent_type="pact-secretary",
    )

    created1 = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-ord1", "team": "session-ord1"},
            opt1,
        )
    )
    cfg1_path = state_ord1 / "teams" / "session-ord1" / "config.json"
    cfg1 = json.loads(cfg1_path.read_text(encoding="utf-8"))
    assert "mirroredBy" not in cfg1
    sec_entries = [m for m in cfg1["members"] if m["name"] == "secretary"]
    assert len(sec_entries) == 1
    assert sec_entries[0]["agentType"] == "pact-secretary"
    assert sec_entries[0]["mirroredBy"] == "antigravity-bridge"
    assert sec_entries[0]["cwd"] == str(project.resolve())

    # Subsequent board writes (pact_task_create) and reads (pact_team_get) preserve secretary.
    lead1 = {
        "project_dir": str(project),
        "session_id": "sid-ord1",
        "team": "session-ord1",
        "actor": {"role": "lead", "name": "team-lead", "token": created1["token"]},
    }
    _ok(
        call_board_tool(
            "pact_task_create",
            {**lead1, "subject": "Track work", "description": "desc"},
            opt1,
        )
    )
    _ok(call_board_tool("pact_team_get", lead1, opt1))
    cfg1_after = json.loads(cfg1_path.read_text(encoding="utf-8"))
    assert [m["name"] for m in cfg1_after["members"]] == ["team-lead", "secretary"]
    assert cfg1_after["members"][1]["mirroredBy"] == "antigravity-bridge"

    # Real vendored bootstrap_marker_writer._team_has_secretary() sees secretary via config.json
    # members[] (even with inboxes/secretary.json removed so fallback is not used).
    (state_ord1 / "teams" / "session-ord1" / "inboxes" / "secretary.json").unlink(missing_ok=True)
    hooks_dir = (
        Path(__file__).resolve().parents[2]
        / "vendor"
        / "pact-plugin"
        / "pact-plugin"
        / "hooks"
    )
    with monkeypatch.context() as mp_bmw:
        mp_bmw.setenv("CLAUDE_CONFIG_DIR", str(state_ord1))
        mp_bmw.setenv("PACT_HOME", str(state_ord1))
        mp_bmw.syspath_prepend(str(hooks_dir))
        bmw_spec = importlib.util.spec_from_file_location(
            "pact_r13_s3_bootstrap_marker_writer",
            hooks_dir / "bootstrap_marker_writer.py",
        )
        assert bmw_spec is not None and bmw_spec.loader is not None
        bmw_mod = importlib.util.module_from_spec(bmw_spec)
        saved_shared = {
            key: mod
            for key, mod in sys.modules.items()
            if key == "shared" or key.startswith("shared.")
        }
        try:
            for key in list(sys.modules):
                if key == "shared" or key.startswith("shared."):
                    sys.modules.pop(key, None)
            bmw_spec.loader.exec_module(bmw_mod)
            assert bmw_mod._team_has_secretary("session-ord1") is True
        finally:
            sys.modules.pop("pact_r13_s3_bootstrap_marker_writer", None)
            for key in list(sys.modules):
                if key == "shared" or key.startswith("shared."):
                    sys.modules.pop(key, None)
            sys.modules.update(saved_shared)

    # --- Order 2: board-owned config.json with per-member mirroredBy lifecycle ---
    state_ord2 = tmp_path / "state-ord2"
    state_ord2.mkdir(mode=0o700)
    state_ord2.chmod(0o700)
    opt2 = ToolOptions(adapter_id="antigravity", state_root=state_ord2)

    created2 = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-ord2", "team": "session-ord2"},
            opt2,
        )
    )
    lead2 = {
        "project_dir": str(project),
        "session_id": "sid-ord2",
        "team": "session-ord2",
        "actor": {"role": "lead", "name": "team-lead", "token": created2["token"]},
    }
    cfg2_path = state_ord2 / "teams" / "session-ord2" / "config.json"

    # R76-Cold-N1: use real record_team_member() for Order 2 legitimate mirrored members so
    # "subscriptions": [], .config.lock, and inboxes/<name>.json are genuinely written and
    # exercised across pact_task_create -> pact_member_add -> joined_at takeover -> remove.
    sec_mirrored = record_team_member(
        state_ord2,
        team_name="session-ord2",
        session_id="sid-ord2",
        cwd=str(project),
        name="secretary",
        agent_type="pact-secretary",
    )
    assert sec_mirrored is not None
    peer_mirrored = record_team_member(
        state_ord2,
        team_name="session-ord2",
        session_id="sid-ord2",
        cwd=str(project),
        name="peer-a",
        agent_type="pact-backend-coder",
    )
    assert peer_mirrored is not None

    team2_dir = state_ord2 / "teams" / "session-ord2"
    assert (team2_dir / ".config.lock").is_file()
    assert (team2_dir / "inboxes" / "secretary.json").is_file()
    assert (team2_dir / "inboxes" / "peer-a.json").is_file()
    cfg2_raw = json.loads(cfg2_path.read_text(encoding="utf-8"))
    assert "mirroredBy" not in cfg2_raw
    mirrored_by_name = {m["name"]: m for m in cfg2_raw["members"]}
    for expected_name, expected_type in (
        ("secretary", "pact-secretary"),
        ("peer-a", "pact-backend-coder"),
    ):
        entry = mirrored_by_name[expected_name]
        assert entry["agentType"] == expected_type
        assert entry["mirroredBy"] == "antigravity-bridge"
        assert entry["subscriptions"] == []
        assert entry["cwd"] == str(project.resolve())

    # 1) pact_task_create preserves both mirrored members sorted by name after team-lead.
    _ok(
        call_board_tool(
            "pact_task_create",
            {**lead2, "subject": "Order 2 task", "description": "preserve mirrored"},
            opt2,
        )
    )
    doc_t1 = json.loads(cfg2_path.read_text(encoding="utf-8"))
    assert [m["name"] for m in doc_t1["members"]] == ["team-lead", "peer-a", "secretary"]
    assert doc_t1["members"][2]["mirroredBy"] == "antigravity-bridge"

    # 2) pact_member_add("secretary") (active=True, joined_at=None) keeps mirrored secretary.
    added_sec = _ok(
        call_board_tool(
            "pact_member_add",
            {**lead2, "name": "secretary", "agent_type": "pact-secretary"},
            opt2,
        )
    )
    doc_added = json.loads(cfg2_path.read_text(encoding="utf-8"))
    assert [m["name"] for m in doc_added["members"]] == ["team-lead", "peer-a", "secretary"]
    assert doc_added["members"][2]["mirroredBy"] == "antigravity-bridge"

    # 3) Authenticated task-claim write by secretary sets joined_at -> projection replaces
    #    mirrored secretary with authoritative board entry (no per-member mirroredBy).
    sec_task = _ok(
        call_board_tool(
            "pact_task_create",
            {
                **lead2,
                "subject": "Secretary task",
                "description": "claim to join",
                "owner": "secretary",
            },
            opt2,
        )
    )["task"]
    sec_actor = {
        "project_dir": str(project),
        "session_id": "sid-ord2",
        "team": "session-ord2",
        "actor": {"role": "teammate", "name": "secretary", "token": added_sec["token"]},
    }
    _ok(
        call_board_tool(
            "pact_task_update",
            {
                **sec_actor,
                "task_id": sec_task["id"],
                "status": "in_progress",
            },
            opt2,
        )
    )
    doc_joined = json.loads(cfg2_path.read_text(encoding="utf-8"))
    sec_post = [m for m in doc_joined["members"] if m["name"] == "secretary"]
    assert len(sec_post) == 1
    assert "mirroredBy" not in sec_post[0]

    # 4) pact_member_remove removes both joined secretary AND unjoined mirrored peer-a.
    _ok(call_board_tool("pact_member_remove", {**lead2, "name": "secretary"}, opt2))
    _ok(
        call_board_tool(
            "pact_member_add",
            {**lead2, "name": "peer-a", "agent_type": "pact-backend-coder"},
            opt2,
        )
    )
    _ok(call_board_tool("pact_member_remove", {**lead2, "name": "peer-a"}, opt2))
    doc_removed = json.loads(cfg2_path.read_text(encoding="utf-8"))
    assert [m["name"] for m in doc_removed["members"]] == ["team-lead"]

    # --- Adversarial tampering on board-owned teams/<team>/config.json ---
    # (a) 0o644 mode fails closed with unsafe_state.
    cfg2_path.chmod(0o644)
    _error(
        call_board_tool(
            "pact_task_create",
            {**lead2, "subject": "Should fail 644", "description": "mode"},
            opt2,
        ),
        "unsafe_state",
    )
    cfg2_path.chmod(0o600)

    clean_bytes = cfg2_path.read_bytes()
    tamper_cases: tuple[tuple[str, dict[str, Any], str], ...] = (
        (
            "cross_project_cwd",
            {
                "agentId": "evil@session-ord2",
                "name": "evil",
                "agentType": "pact-secretary",
                "cwd": str(outside_project),
                "joinedAt": 1734500001000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            "legacy_root_unowned",
        ),
        (
            "invalid_name",
            {
                "agentId": "bad@session-ord2",
                "name": "../escape",
                "agentType": "pact-secretary",
                "cwd": str(project),
                "joinedAt": 1734500001000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            "malformed_state",
        ),
        (
            "lead_impersonation",
            {
                "agentId": "team-lead@session-ord2",
                "name": "team-lead",
                "agentType": "pact-secretary",
                "cwd": str(project),
                "joinedAt": 1734500001000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            "malformed_state",
        ),
        (
            "empty_agent_type",
            {
                "agentId": "badtype@session-ord2",
                "name": "badtype",
                "agentType": "   ",
                "cwd": str(project),
                "joinedAt": 1734500001000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            "malformed_state",
        ),
        (
            "bool_joined_at",
            {
                "agentId": "badts@session-ord2",
                "name": "badts",
                "agentType": "pact-secretary",
                "cwd": str(project),
                "joinedAt": True,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            "malformed_state",
        ),
        (
            "negative_joined_at",
            {
                "agentId": "negts@session-ord2",
                "name": "negts",
                "agentType": "pact-secretary",
                "cwd": str(project),
                "joinedAt": -5,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            "malformed_state",
        ),
        (
            "unexpected_mirrored_by",
            {
                "agentId": "other@session-ord2",
                "name": "other",
                "agentType": "pact-secretary",
                "cwd": str(project),
                "joinedAt": 1734500001000,
                "backendType": "in-process",
                "mirroredBy": "other-bridge",
            },
            "malformed_state",
        ),
    )
    def _inject_tampered_member(member_dict: dict[str, Any]) -> None:
        """Splice an intentionally malformed/tampered member entry for negative guards only."""
        doc = json.loads(cfg2_path.read_text(encoding="utf-8"))
        doc["members"].append(member_dict)
        cfg2_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        cfg2_path.chmod(0o600)

    for label, bad_member, expected_code in tamper_cases:
        cfg2_path.write_bytes(clean_bytes)
        cfg2_path.chmod(0o600)
        _inject_tampered_member(bad_member)
        before = cfg2_path.read_bytes()
        _error(
            call_board_tool(
                "pact_task_create",
                {**lead2, "subject": f"Fail {label}", "description": label},
                opt2,
            ),
            expected_code,
        )
        assert cfg2_path.read_bytes() == before, label


def test_r14_b2_deleted_worktree_cwd_succeeds_across_order1_order2_session2_while_escapes_fail_closed(
    tmp_path: Path,
) -> None:
    """R14-B2: deleted git worktree member cwds succeed in Order 1, Order 2, and Session 2 while symlink/dangling/loop/NUL/'..' escapes and forged non-slug/blank agentType fail closed."""
    import shutil

    from pact_harness.adapters.antigravity_bridge import ensure_team, record_team_member

    project = (tmp_path / "repo-r14-b2").resolve()
    outside = (tmp_path / "outside-r14-b2").resolve()
    project.mkdir()
    outside.mkdir()

    # --- (a) Order 1: worktree deleted BEFORE pact_team_create adoption ---
    wt_ord1 = project / ".worktrees" / "feat-a"
    wt_ord1.mkdir(parents=True)
    state_ord1 = tmp_path / "state-r14-ord1"
    state_ord1.mkdir(mode=0o700)
    state_ord1.chmod(0o700)
    opt1 = ToolOptions(adapter_id="antigravity", state_root=state_ord1)

    ensure_team(
        state_ord1,
        team_name="session-wt-ord1",
        session_id="sid-wt-ord1",
        cwd=str(project),
    )
    record_team_member(
        state_ord1,
        team_name="session-wt-ord1",
        session_id="sid-wt-ord1",
        cwd=str(wt_ord1),
        name="coder-wt",
        agent_type="pact-backend-coder",
    )
    shutil.rmtree(wt_ord1)
    assert not wt_ord1.exists()

    _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-wt-ord1", "team": "session-wt-ord1"},
            opt1,
        )
    )
    cfg1 = json.loads(
        (state_ord1 / "teams" / "session-wt-ord1" / "config.json").read_text(encoding="utf-8")
    )
    assert "mirroredBy" not in cfg1
    wt_members1 = [m for m in cfg1["members"] if m["name"] == "coder-wt"]
    assert len(wt_members1) == 1
    assert wt_members1[0]["cwd"] == str(project)
    assert wt_members1[0]["mirroredBy"] == "antigravity-bridge"

    # --- (b) Order 2 + Session 2: worktree deleted AFTER mirroring into board-owned config ---
    wt_ord2 = project / ".worktrees" / "feat-b"
    wt_ord2.mkdir(parents=True)
    state_ord2 = tmp_path / "state-r14-ord2"
    state_ord2.mkdir(mode=0o700)
    state_ord2.chmod(0o700)
    opt2 = ToolOptions(adapter_id="antigravity", state_root=state_ord2)

    s1 = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-wt-s1", "team": "session-wt-s1"},
            opt2,
        )
    )
    lead_s1 = {
        "project_dir": str(project),
        "session_id": "sid-wt-s1",
        "team": "session-wt-s1",
        "actor": {"role": "lead", "name": "team-lead", "token": s1["token"]},
    }
    cfg2_path = state_ord2 / "teams" / "session-wt-s1" / "config.json"
    doc2 = json.loads(cfg2_path.read_text(encoding="utf-8"))
    doc2["members"].append(
        {
            "agentId": "wt-coder@session-wt-s1",
            "name": "wt-coder",
            "agentType": "pact-backend-coder",
            "cwd": str(wt_ord2),
            "joinedAt": 1734500003000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg2_path.write_text(json.dumps(doc2, indent=2) + "\n", encoding="utf-8")
    cfg2_path.chmod(0o600)
    shutil.rmtree(wt_ord2)
    assert not wt_ord2.exists()

    # Session 1 board writes all succeed after worktree deletion and normalize cwd to project root.
    created_task = _ok(
        call_board_tool(
            "pact_task_create",
            {**lead_s1, "subject": "Work after wt cleanup", "description": "survives rmtree"},
            opt2,
        )
    )["task"]
    doc2_after_create = json.loads(cfg2_path.read_text(encoding="utf-8"))
    wt_m2 = [m for m in doc2_after_create["members"] if m["name"] == "wt-coder"]
    assert len(wt_m2) == 1 and wt_m2[0]["cwd"] == str(project)

    _ok(
        call_board_tool(
            "pact_task_update",
            {**lead_s1, "task_id": created_task["id"], "status": "in_progress"},
            opt2,
        )
    )
    _ok(
        call_board_tool(
            "pact_member_add",
            {**lead_s1, "name": "wt-coder", "agent_type": "pact-backend-coder"},
            opt2,
        )
    )
    _ok(call_board_tool("pact_member_remove", {**lead_s1, "name": "wt-coder"}, opt2))

    # Session 2 pact_team_create succeeds cleanly (including adopting a Session 2 bridge team
    # whose specialist worktree was already deleted).
    wt_s2 = project / ".worktrees" / "feat-s2"
    wt_s2.mkdir(parents=True)
    s2_cfg = _write_bridge_team(
        state_ord2,
        "session-wt-s2",
        session_id="sid-wt-s2",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    s2_doc = json.loads(s2_cfg.read_text(encoding="utf-8"))
    s2_doc["members"].append(
        {
            "agentId": "s2-coder@session-wt-s2",
            "name": "s2-coder",
            "agentType": "pact-backend-coder",
            "cwd": str(wt_s2),
            "joinedAt": 1734500004000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    s2_cfg.write_text(json.dumps(s2_doc, indent=2) + "\n", encoding="utf-8")
    s2_cfg.chmod(0o600)
    shutil.rmtree(wt_s2)

    s2_res = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-wt-s2", "team": "session-wt-s2"},
            opt2,
        )
    )
    assert s2_res["team"]["name"] == "session-wt-s2"
    s2_adopted = json.loads(s2_cfg.read_text(encoding="utf-8"))
    assert "mirroredBy" not in s2_adopted
    s2_m = [m for m in s2_adopted["members"] if m["name"] == "s2-coder"]
    assert len(s2_m) == 1 and s2_m[0]["cwd"] == str(project)

    # --- (c) Security fail-closed: symlink prefix, dangling symlink, loop, NUL, '..' escape ---
    (project / "escape").symlink_to(outside, target_is_directory=True)
    (project / "dangling").symlink_to(outside / "nonexistent")
    (project / "loop_a").symlink_to(project / "loop_b")
    (project / "loop_b").symlink_to(project / "loop_a")

    escape_cases: tuple[tuple[str, str, str], ...] = (
        ("symlink_prefix", str(project / "escape" / "nonexistent"), "legacy_root_unowned"),
        ("dangling_symlink", str(project / "dangling"), "legacy_root_unowned"),
        ("dangling_child", str(project / "dangling" / "sub"), "legacy_root_unowned"),
        ("dotdot_escape", f"{project}/../../{outside.name}/nonexistent", "malformed_state"),
        ("symlink_loop", str(project / "loop_a" / "sub"), "malformed_state"),
        ("nul_byte", f"{project}/ok\x00bad", "malformed_state"),
    )

    # Order 1 (_is_valid_antigravity_bridge_config) rejects every escape with legacy_root_unowned.
    for label, bad_cwd, _ord2_code in escape_cases:
        st_esc1 = tmp_path / f"state-esc1-{label}"
        cfg_esc1 = _write_bridge_team(
            st_esc1,
            f"session-esc1-{label.replace('_', '-')}",
            session_id=f"sid-esc1-{label}",
            mirrored_by="antigravity-bridge",
            cwd=project,
        )
        esc_doc = json.loads(cfg_esc1.read_text(encoding="utf-8"))
        esc_doc["members"].append(
            {
                "agentId": f"esc@{esc_doc['name']}",
                "name": "esc-coder",
                "agentType": "pact-backend-coder",
                "cwd": bad_cwd,
                "joinedAt": 1734500005000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            }
        )
        cfg_esc1.write_text(json.dumps(esc_doc, indent=2) + "\n", encoding="utf-8")
        cfg_esc1.chmod(0o600)
        before1 = cfg_esc1.read_bytes()
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": f"sid-esc1-{label}",
                    "team": esc_doc["name"],
                },
                ToolOptions(adapter_id="antigravity", state_root=st_esc1),
            ),
            "legacy_root_unowned",
        )
        assert cfg_esc1.read_bytes() == before1, label

    # Order 2 (_normalize_bridge_member) rejects every escape fail-closed.
    clean_s1_bytes = cfg2_path.read_bytes()
    for label, bad_cwd, expected_ord2_code in escape_cases:
        cfg2_path.write_bytes(clean_s1_bytes)
        cfg2_path.chmod(0o600)
        d = json.loads(cfg2_path.read_text(encoding="utf-8"))
        d["members"].append(
            {
                "agentId": "esc@session-wt-s1",
                "name": "esc-coder",
                "agentType": "pact-backend-coder",
                "cwd": bad_cwd,
                "joinedAt": 1734500005000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            }
        )
        cfg2_path.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
        cfg2_path.chmod(0o600)
        before2 = cfg2_path.read_bytes()
        _error(
            call_board_tool(
                "pact_task_create",
                {**lead_s1, "subject": f"Fail {label}", "description": label},
                opt2,
            ),
            expected_ord2_code,
        )
        assert cfg2_path.read_bytes() == before2, label

    # --- (d) Strict name/agentType fail-closed on forged disk entries ---
    for label, forged_name, forged_type in (
        ("non_slug_name", "Backend_Coder", "pact-backend-coder"),
        ("whitespace_agent_type", "good-slug", "   "),
    ):
        # Order 2 forged entry fails closed with malformed_state.
        cfg2_path.write_bytes(clean_s1_bytes)
        cfg2_path.chmod(0o600)
        d = json.loads(cfg2_path.read_text(encoding="utf-8"))
        d["members"].append(
            {
                "agentId": f"{forged_name}@session-wt-s1",
                "name": forged_name,
                "agentType": forged_type,
                "cwd": str(project),
                "joinedAt": 1734500006000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            }
        )
        cfg2_path.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
        cfg2_path.chmod(0o600)
        before_forged = cfg2_path.read_bytes()
        _error(
            call_board_tool(
                "pact_task_create",
                {**lead_s1, "subject": f"Forged {label}", "description": label},
                opt2,
            ),
            "malformed_state",
        )
        assert cfg2_path.read_bytes() == before_forged, label

        # Order 1 forged entry also fails closed with malformed_state.
        st_f1 = tmp_path / f"state-forged1-{label}"
        cfg_f1 = _write_bridge_team(
            st_f1,
            f"session-f1-{label.replace('_', '-')}",
            session_id=f"sid-f1-{label}",
            mirrored_by="antigravity-bridge",
            cwd=project,
        )
        fd1 = json.loads(cfg_f1.read_text(encoding="utf-8"))
        fd1["members"].append(
            {
                "agentId": f"{forged_name}@{fd1['name']}",
                "name": forged_name,
                "agentType": forged_type,
                "cwd": str(project),
                "joinedAt": 1734500006000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            }
        )
        cfg_f1.write_text(json.dumps(fd1, indent=2) + "\n", encoding="utf-8")
        cfg_f1.chmod(0o600)
        before_f1 = cfg_f1.read_bytes()
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": f"sid-f1-{label}",
                    "team": fd1["name"],
                },
                ToolOptions(adapter_id="antigravity", state_root=st_f1),
            ),
            "malformed_state",
        )
        assert cfg_f1.read_bytes() == before_f1, label


def test_r15_s1_component_cwd_walk_rejects_loops_dangling_dotdot_files_whitespace_and_allows_nested_deleted_worktrees(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R15-S1: component-by-component lstat+resolve(strict=True) walk closes loops, dangling links, '..'/'.', file prefixes, and whitespace while preserving nested deleted worktrees."""
    import shutil

    project = (tmp_path / "repo-r15-s1").resolve()
    outside = (tmp_path / "outside-r15-s1").resolve()
    project.mkdir()
    outside.mkdir()

    readme = project / "README.md"
    readme.write_text("# repo\n", encoding="utf-8")
    (project / "file_link").symlink_to(readme)
    (project / "self_loop").symlink_to(project / "self_loop")
    (project / "loop_in").symlink_to(outside / "loop_out")
    (outside / "loop_out").symlink_to(project / "loop_in")
    (project / "dangling_in").symlink_to(project / "missing-target")

    # Seed Order 2 board-owned team once for all adversarial & positive checks.
    state_ord2 = tmp_path / "state-r15-ord2"
    state_ord2.mkdir(mode=0o700)
    state_ord2.chmod(0o700)
    opt2 = ToolOptions(adapter_id="antigravity", state_root=state_ord2)
    s1 = _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-r15-s1", "team": "session-r15-s1"},
            opt2,
        )
    )
    lead2 = {
        "project_dir": str(project),
        "session_id": "sid-r15-s1",
        "team": "session-r15-s1",
        "actor": {"role": "lead", "name": "team-lead", "token": s1["token"]},
    }
    cfg2_path = state_ord2 / "teams" / "session-r15-s1" / "config.json"
    clean_bytes = cfg2_path.read_bytes()

    rel_project = str(project).lstrip("/")
    rejected_cases: tuple[tuple[str, str, str], ...] = (
        ("self_loop", str(project / "self_loop"), "malformed_state"),
        ("self_loop_child", str(project / "self_loop" / "sub"), "malformed_state"),
        ("cross_boundary_loop", str(project / "loop_in"), "malformed_state"),
        ("cross_boundary_loop_child", str(project / "loop_in" / "sub"), "malformed_state"),
        ("in_project_dangling", str(project / "dangling_in"), "malformed_state"),
        ("in_project_dangling_child", str(project / "dangling_in" / "sub"), "malformed_state"),
        ("outside_in_dotdot_etc", f"/etc/nonexistent/../../{rel_project}", "malformed_state"),
        ("outside_in_dotdot_tmp", f"{outside}/missing/../../{project.name}", "malformed_state"),
        ("raw_dot_segment", f"{project}/./sub", "malformed_state"),
        ("regular_file", str(readme), "malformed_state"),
        ("regular_file_prefix", f"{readme}/sub", "malformed_state"),
        ("file_symlink_prefix", f"{project / 'file_link'}/sub", "malformed_state"),
        ("leading_whitespace", f" {project}", "malformed_state"),
        ("trailing_whitespace", f"{project} ", "legacy_root_unowned"),
        ("trailing_tab", f"{project}\t", "malformed_state"),
        ("trailing_newline", f"{project}\n", "malformed_state"),
    )

    for label, bad_cwd, expected_ord2_code in rejected_cases:
        # Order 1 (_is_valid_antigravity_bridge_config) rejects every case with legacy_root_unowned.
        st1 = tmp_path / f"state-r15-o1-{label}"
        team1 = f"session-r15-{label.replace('_', '-')}"
        cfg1 = _write_bridge_team(
            st1,
            team1,
            session_id=f"sid-o1-{label}",
            mirrored_by="antigravity-bridge",
            cwd=project,
        )
        doc1 = json.loads(cfg1.read_text(encoding="utf-8"))
        doc1["members"].append(
            {
                "agentId": f"peer@{team1}",
                "name": "peer-coder",
                "agentType": "pact-backend-coder",
                "cwd": bad_cwd,
                "joinedAt": 1734500007000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            }
        )
        cfg1.write_text(json.dumps(doc1, indent=2) + "\n", encoding="utf-8")
        cfg1.chmod(0o600)
        before1 = cfg1.read_bytes()
        _error(
            call_board_tool(
                "pact_team_create",
                {"project_dir": str(project), "session_id": f"sid-o1-{label}", "team": team1},
                ToolOptions(adapter_id="antigravity", state_root=st1),
            ),
            "legacy_root_unowned",
        )
        assert cfg1.read_bytes() == before1, label

        # Order 2 (_normalize_bridge_member) rejects every case fail-closed.
        cfg2_path.write_bytes(clean_bytes)
        cfg2_path.chmod(0o600)
        doc2 = json.loads(cfg2_path.read_text(encoding="utf-8"))
        doc2["members"].append(
            {
                "agentId": "peer@session-r15-s1",
                "name": "peer-coder",
                "agentType": "pact-backend-coder",
                "cwd": bad_cwd,
                "joinedAt": 1734500007000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            }
        )
        cfg2_path.write_text(json.dumps(doc2, indent=2) + "\n", encoding="utf-8")
        cfg2_path.chmod(0o600)
        before2 = cfg2_path.read_bytes()
        _error(
            call_board_tool(
                "pact_task_create",
                {**lead2, "subject": f"Reject {label}", "description": label},
                opt2,
            ),
            expected_ord2_code,
        )
        assert cfg2_path.read_bytes() == before2, label

    # Positive control: deleted worktree AND nested deleted path under deleted .worktrees/
    # both succeed cleanly in Order 1 and Order 2, normalizing cwd to canonical project path.
    wt_nested = project / ".worktrees" / "feat-r15" / "packages" / "api"
    wt_nested.mkdir(parents=True)
    shutil.rmtree(project / ".worktrees")
    assert not (project / ".worktrees").exists()

    st_ok1 = tmp_path / "state-r15-ok1"
    cfg_ok1 = _write_bridge_team(
        st_ok1,
        "session-r15-ok1",
        session_id="sid-r15-ok1",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    ok_doc1 = json.loads(cfg_ok1.read_text(encoding="utf-8"))
    ok_doc1["members"].append(
        {
            "agentId": "wt-nested@session-r15-ok1",
            "name": "wt-nested",
            "agentType": "pact-backend-coder",
            "cwd": str(wt_nested),
            "joinedAt": 1734500008000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg_ok1.write_text(json.dumps(ok_doc1, indent=2) + "\n", encoding="utf-8")
    cfg_ok1.chmod(0o600)
    _ok(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-r15-ok1", "team": "session-r15-ok1"},
            ToolOptions(adapter_id="antigravity", state_root=st_ok1),
        )
    )
    adopted_ok1 = json.loads(cfg_ok1.read_text(encoding="utf-8"))
    nested_m1 = [m for m in adopted_ok1["members"] if m["name"] == "wt-nested"]
    assert len(nested_m1) == 1 and nested_m1[0]["cwd"] == str(project)

    cfg2_path.write_bytes(clean_bytes)
    cfg2_path.chmod(0o600)
    ok_doc2 = json.loads(cfg2_path.read_text(encoding="utf-8"))
    ok_doc2["members"].append(
        {
            "agentId": "wt-nested@session-r15-s1",
            "name": "wt-nested",
            "agentType": "pact-backend-coder",
            "cwd": str(wt_nested),
            "joinedAt": 1734500008000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg2_path.write_text(json.dumps(ok_doc2, indent=2) + "\n", encoding="utf-8")
    cfg2_path.chmod(0o600)
    _ok(
        call_board_tool(
            "pact_task_create",
            {**lead2, "subject": "Nested deleted wt", "description": "succeeds"},
            opt2,
        )
    )
    doc2_ok = json.loads(cfg2_path.read_text(encoding="utf-8"))
    nested_m2 = [m for m in doc2_ok["members"] if m["name"] == "wt-nested"]
    assert len(nested_m2) == 1 and nested_m2[0]["cwd"] == str(project)

    # R60-C-S1: Even when a real sibling directory Path(f"{project} ") exists on disk,
    # cwd = f"{project} " is STILL rejected with legacy_root_unowned in BOTH Order 1 and Order 2.
    sibling_space = Path(f"{project} ")
    sibling_space.mkdir()
    st_sib1 = tmp_path / "state-r60-o1-existing-sibling-space"
    cfg_sib1 = _write_bridge_team(
        st_sib1,
        "session-r60-sib1",
        session_id="sid-r60-sib1",
        mirrored_by="antigravity-bridge",
        cwd=project,
    )
    sib_doc1 = json.loads(cfg_sib1.read_text(encoding="utf-8"))
    sib_doc1["members"].append(
        {
            "agentId": "peer@session-r60-sib1",
            "name": "peer-coder",
            "agentType": "pact-backend-coder",
            "cwd": str(sibling_space),
            "joinedAt": 1734500009000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg_sib1.write_text(json.dumps(sib_doc1, indent=2) + "\n", encoding="utf-8")
    cfg_sib1.chmod(0o600)
    before_sib1 = cfg_sib1.read_bytes()
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project), "session_id": "sid-r60-sib1", "team": "session-r60-sib1"},
            ToolOptions(adapter_id="antigravity", state_root=st_sib1),
        ),
        "legacy_root_unowned",
    )
    assert cfg_sib1.read_bytes() == before_sib1

    cfg2_path.write_bytes(clean_bytes)
    cfg2_path.chmod(0o600)
    sib_doc2 = json.loads(cfg2_path.read_text(encoding="utf-8"))
    sib_doc2["members"].append(
        {
            "agentId": "peer@session-r15-s1",
            "name": "peer-coder",
            "agentType": "pact-backend-coder",
            "cwd": str(sibling_space),
            "joinedAt": 1734500009000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg2_path.write_text(json.dumps(sib_doc2, indent=2) + "\n", encoding="utf-8")
    cfg2_path.chmod(0o600)
    before_sib2 = cfg2_path.read_bytes()
    _error(
        call_board_tool(
            "pact_task_create",
            {**lead2, "subject": "Reject existing sibling space", "description": "r60"},
            opt2,
        ),
        "legacy_root_unowned",
    )
    assert cfg2_path.read_bytes() == before_sib2

    # R60-C-S1 positive controls: legitimate POSIX trailing-space project directory
    # succeeds in BOTH Order 1 (Board.create_team adoption) and Order 2 (Board.create_task
    # preservation with existing subdir and deleted worktree), preserving str(project_space) verbatim.
    project_space = (tmp_path / "repo-r15-space ").resolve()
    project_space.mkdir()
    sub_space = project_space / "sub"
    sub_space.mkdir()
    wt_space = project_space / ".worktrees" / "feat"
    wt_space.mkdir(parents=True)
    shutil.rmtree(project_space / ".worktrees")
    assert not (project_space / ".worktrees").exists()

    st_sp1 = tmp_path / "state-r60-space-o1"
    cfg_sp1 = _write_bridge_team(
        st_sp1,
        "session-r60-sp1",
        session_id="sid-r60-sp1",
        mirrored_by="antigravity-bridge",
        cwd=project_space,
    )
    sp_doc1 = json.loads(cfg_sp1.read_text(encoding="utf-8"))
    sp_doc1["members"].append(
        {
            "agentId": "sp-worker@session-r60-sp1",
            "name": "sp-worker",
            "agentType": "pact-backend-coder",
            "cwd": str(project_space),
            "joinedAt": 1734500010000,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg_sp1.write_text(json.dumps(sp_doc1, indent=2) + "\n", encoding="utf-8")
    cfg_sp1.chmod(0o600)
    _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project_space),
                "session_id": "sid-r60-sp1",
                "team": "session-r60-sp1",
            },
            ToolOptions(adapter_id="antigravity", state_root=st_sp1),
        )
    )
    adopted_sp1 = json.loads(cfg_sp1.read_text(encoding="utf-8"))
    sp_m1 = [m for m in adopted_sp1["members"] if m["name"] == "sp-worker"]
    assert len(sp_m1) == 1 and sp_m1[0]["cwd"] == str(project_space)

    st_sp2 = tmp_path / "state-r60-space-o2"
    st_sp2.mkdir(mode=0o700)
    st_sp2.chmod(0o700)
    opt_sp2 = ToolOptions(adapter_id="antigravity", state_root=st_sp2)
    created_sp2 = _ok(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project_space),
                "session_id": "sid-r60-sp2",
                "team": "session-r60-sp2",
            },
            opt_sp2,
        )
    )
    lead_sp2 = {
        "project_dir": str(project_space),
        "session_id": "sid-r60-sp2",
        "team": "session-r60-sp2",
        "actor": {"role": "lead", "name": "team-lead", "token": created_sp2["token"]},
    }
    cfg_sp2 = st_sp2 / "teams" / "session-r60-sp2" / "config.json"
    sp_doc2 = json.loads(cfg_sp2.read_text(encoding="utf-8"))
    sp_doc2["members"].extend(
        [
            {
                "agentId": "sp-sub@session-r60-sp2",
                "name": "sp-sub",
                "agentType": "pact-backend-coder",
                "cwd": str(sub_space),
                "joinedAt": 1734500011000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
            {
                "agentId": "sp-wt@session-r60-sp2",
                "name": "sp-wt",
                "agentType": "pact-backend-coder",
                "cwd": str(wt_space),
                "joinedAt": 1734500012000,
                "backendType": "in-process",
                "mirroredBy": "antigravity-bridge",
            },
        ]
    )
    cfg_sp2.write_text(json.dumps(sp_doc2, indent=2) + "\n", encoding="utf-8")
    cfg_sp2.chmod(0o600)
    _ok(
        call_board_tool(
            "pact_task_create",
            {**lead_sp2, "subject": "Trailing space project", "description": "r60-c-s1"},
            opt_sp2,
        )
    )
    final_sp2 = json.loads(cfg_sp2.read_text(encoding="utf-8"))
    preserved_sp2 = {
        m["name"]: m["cwd"] for m in final_sp2["members"] if m["name"] in {"sp-sub", "sp-wt"}
    }
    assert preserved_sp2 == {"sp-sub": str(project_space), "sp-wt": str(project_space)}

    # NIT-R61-01 (P14): Untouched sibling bridge mirror on unowned root adoption
    # (require_same_project=False) with ASCII control chars in member cwd MUST be
    # rejected fail-closed with legacy_root_unowned (while valid unrelated abs cwd succeeds).
    for ctrl_idx, bad_sib_cwd in enumerate(
        (f"{project_space}\x01", f"{project_space}\n", f"{project_space}\x7f"),
        start=1,
    ):
        st_p14 = tmp_path / f"state-p14-ctrl-{ctrl_idx}"
        sib_team_name = f"session-p14-sib-{ctrl_idx}"
        sib_cfg_path = _write_bridge_team(
            st_p14,
            sib_team_name,
            session_id=f"sid-p14-sib-{ctrl_idx}",
            mirrored_by="antigravity-bridge",
            cwd=project_space,
        )
        sib_doc = json.loads(sib_cfg_path.read_text(encoding="utf-8"))
        sib_doc["members"][0]["cwd"] = bad_sib_cwd
        sib_cfg_path.write_text(json.dumps(sib_doc, indent=2) + "\n", encoding="utf-8")
        sib_cfg_path.chmod(0o600)
        before_sib = sib_cfg_path.read_bytes()
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(project_space),
                    "session_id": f"sid-p14-main-{ctrl_idx}",
                    "team": f"session-p14-main-{ctrl_idx}",
                },
                ToolOptions(adapter_id="antigravity", state_root=st_p14),
            ),
            "legacy_root_unowned",
        )
        assert sib_cfg_path.read_bytes() == before_sib

    # Cycle 66 Track 2: Python 3.12 Path.resolve(strict=True) RuntimeError on symlink loops
    # MUST map to structured BoardError across board._canonical_project, board_legacy._select_root,
    # and board_legacy._resolve_contained_bridge_cwd (both missing-leaf prefix and final resolution).
    from pact_harness.mcp.board_legacy import _resolve_contained_bridge_cwd

    # 1) board.py:217 — real symlink-loop project_dir -> BoardError("invalid_project")
    for loop_proj in (project / "self_loop", project / "loop_in"):
        with pytest.raises(BoardError) as exc_proj_loop:
            _canonical_project(loop_proj, namespace="antigravity")
        assert exc_proj_loop.value.code == "invalid_project", loop_proj
        _error(
            call_board_tool(
                "pact_team_create",
                {
                    "project_dir": str(loop_proj),
                    "session_id": "sid-c66-proj-loop",
                    "team": "team-c66-proj-loop",
                },
                ToolOptions(adapter_id="antigravity", state_root=tmp_path / "sr-c66-proj-loop"),
            ),
            "invalid_project",
        )

    # 2) board_legacy.py:347 — real symlink-loop legacy_root AND RuntimeError from resolve(strict=True) -> unsafe_state
    loop_leg_a = tmp_path / "c66-loop-leg-a"
    loop_leg_b = tmp_path / "c66-loop-leg-b"
    loop_leg_a.symlink_to(loop_leg_b)
    loop_leg_b.symlink_to(loop_leg_a)
    with pytest.raises(BoardError) as exc_leg_loop:
        Board(tmp_path / "sr-c66-leg-loop", namespace="antigravity").create_team(
            project,
            "sid-c66-leg-loop",
            "team-c66-leg-loop",
            legacy_root=str(loop_leg_a),
        )
    assert exc_leg_loop.value.code == "unsafe_state"

    orig_path_resolve = Path.resolve
    c66_toctou_leg = tmp_path / "c66-toctou-leg"
    c66_toctou_leg.mkdir(mode=0o700)
    c66_toctou_leg.chmod(0o700)

    def _raise_loop_on_targets(
        self: Path, strict: bool = False
    ) -> Path:
        if strict and self in {c66_toctou_leg, project}:
            raise RuntimeError(f"Symlink loop from {self}")
        return orig_path_resolve(self, strict=strict)

    with monkeypatch.context() as mp_c66:
        mp_c66.setattr(Path, "resolve", _raise_loop_on_targets)
        txn_c66 = LegacyTransaction(
            tmp_path / "sr-c66-toctou",
            {"project": {"canonical_path": str(project)}, "teams": {}},
            requested_root=str(c66_toctou_leg),
            namespace="antigravity",
        )
        with pytest.raises(BoardError) as exc_sel_rt:
            txn_c66._select_root()
        assert exc_sel_rt.value.code == "unsafe_state"

        # 3) board_legacy.py:156 (missing-leaf prefix) & :216 (final resolve) -> malformed_state
        with pytest.raises(BoardError) as exc_cwd_prefix_rt:
            _resolve_contained_bridge_cwd(
                str(project / "deleted-leaf-c66"),
                project,
                relative="teams/session-c66/config.json",
            )
        assert exc_cwd_prefix_rt.value.code == "malformed_state"

        with pytest.raises(BoardError) as exc_cwd_final_rt:
            _resolve_contained_bridge_cwd(
                str(project),
                project,
                relative="teams/session-c66/config.json",
            )
        assert exc_cwd_final_rt.value.code == "malformed_state"


def test_r25_b1_trailing_hyphen_sibling_bridge_mirror_coexists_while_foreign_and_board_slug_fail_closed(
    tmp_path: Path,
) -> None:
    """R25-B1: untouched trailing-hyphen vendored sibling mirrors coexist; foreign/board slugs fail closed."""
    from pact_harness.adapters.antigravity_bridge import ensure_team, team_name_for_session

    project_a = tmp_path / "repo-a"
    project_b = tmp_path / "repo-b"
    project_a.mkdir()
    project_b.mkdir()

    # (a) Real bridge ensure_team for non-UUID session "my-test-1" creates teams/session--e-/config.json,
    #     and a separate UUID session can create a board team in the same PACT_HOME cleanly.
    sibling_team = team_name_for_session("my-test-1")
    assert sibling_team == "session--e-"
    sr = tmp_path / "state-coexist"
    ensure_team(sr, team_name=sibling_team, session_id="my-test-1", cwd=str(project_a))
    sibling_cfg = sr / "teams" / sibling_team / "config.json"
    assert sibling_cfg.is_file()
    sibling_before = sibling_cfg.read_bytes()

    created = Board(sr, namespace="antigravity").create_team(
        project_b,
        "deadbeef-1111-2222-3333-444455556666",
        "session-deadbeef",
        legacy_root=str(sr),
    )
    assert created["team"]["name"] == "session-deadbeef"
    assert (sr / "teams" / "session-deadbeef" / "config.json").is_file()
    assert sibling_cfg.read_bytes() == sibling_before

    # (b1) Foreign/untagged teams/session--e-/ (missing mirroredBy) is still refused with legacy_root_unowned.
    sr_untagged = tmp_path / "state-untagged"
    untagged_cfg = _write_bridge_team(
        sr_untagged,
        sibling_team,
        mirrored_by=None,
        cwd=str(project_a),
        extra_entries=False,
    )
    untagged_before = untagged_cfg.read_bytes()
    with pytest.raises(BoardError) as exc_untagged:
        Board(sr_untagged, namespace="antigravity").create_team(
            project_b,
            "deadbeef-1111-2222-3333-444455556666",
            "session-deadbeef",
            legacy_root=str(sr_untagged),
        )
    assert exc_untagged.value.code == "legacy_root_unowned"
    assert untagged_cfg.read_bytes() == untagged_before
    assert not (sr_untagged / "antigravity" / "legacy-project.json").exists()

    # (b2) Extra foreign file inside teams/session--e-/ is still refused with legacy_root_unowned.
    sr_extra = tmp_path / "state-extra"
    ensure_team(sr_extra, team_name=sibling_team, session_id="my-test-1", cwd=str(project_a))
    stray_file = sr_extra / "teams" / sibling_team / "stray.txt"
    stray_file.write_text("foreign\n", encoding="utf-8")
    stray_file.chmod(0o600)
    with pytest.raises(BoardError) as exc_extra:
        Board(sr_extra, namespace="antigravity").create_team(
            project_b,
            "deadbeef-1111-2222-3333-444455556666",
            "session-deadbeef",
            legacy_root=str(sr_extra),
        )
    assert exc_extra.value.code == "legacy_root_unowned"
    assert stray_file.read_text(encoding="utf-8") == "foreign\n"

    # (b3) Symlink at teams/session--e- is still refused with unsafe_state.
    sr_symlink = tmp_path / "state-symlink"
    outside_target = tmp_path / "outside-target"
    outside_target.mkdir()
    outside_target.chmod(0o700)
    (sr_symlink / "teams").mkdir(parents=True)
    (sr_symlink / "teams").chmod(0o700)
    (sr_symlink / "teams" / sibling_team).symlink_to(outside_target)
    with pytest.raises(BoardError) as exc_symlink:
        Board(sr_symlink, namespace="antigravity").create_team(
            project_b,
            "deadbeef-1111-2222-3333-444455556666",
            "session-deadbeef",
            legacy_root=str(sr_symlink),
        )
    assert exc_symlink.value.code == "unsafe_state"
    assert list(outside_target.iterdir()) == []

    # (c) Board.create_team still rejects trailing-hyphen board-owned slugs (invalid_name),
    #     and require_same_project=True still enforces strict _safe_component.
    sr_slug = tmp_path / "state-slug"
    with pytest.raises(BoardError) as exc_slug:
        Board(sr_slug, namespace="antigravity").create_team(
            project_b,
            "my-test-1",
            sibling_team,
            legacy_root=str(sr_slug),
        )
    assert exc_slug.value.code == "invalid_name"
    _error(
        call_board_tool(
            "pact_team_create",
            {"project_dir": str(project_b), "session_id": "my-test-1", "team": sibling_team},
            ToolOptions(adapter_id="antigravity", state_root=sr_slug),
        ),
        "invalid_name",
    )

    # Directly verify require_same_project=True still rejects trailing-hyphen adoption.
    sr_adopt = tmp_path / "state-adopt"
    ensure_team(sr_adopt, team_name=sibling_team, session_id="my-test-1", cwd=str(project_b))
    canonical_b, project_id_b = _canonical_project(project_b, namespace="antigravity")
    txn = LegacyTransaction(
        sr_adopt,
        {"project": {"id": project_id_b, "canonical_path": str(canonical_b)}, "teams": {}},
        str(sr_adopt),
        namespace="antigravity",
    )
    teams_fd = os.open(sr_adopt / "teams", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with pytest.raises(BoardError) as exc_adopt:
            txn._assert_antigravity_bridge_team(teams_fd, sibling_team, require_same_project=True)
        assert exc_adopt.value.code == "legacy_root_unowned"
    finally:
        os.close(teams_fd)

    # (d) R35-S2: deeply nested JSON across peer-namespace marker, bridge inboxes, and bridge config
    #     must fail closed with structured BoardError codes (never unhandled RecursionError or board_internal_error).
    deep_json = "[" * 10000 + "1" + "]" * 10000

    # (d1) <legacy_root>/kimi-code/legacy-project.json -> BoardError(code="malformed_state")
    sr_deep_peer = tmp_path / "state-deep-peer"
    kimi_peer_dir = sr_deep_peer / "kimi-code"
    kimi_peer_dir.mkdir(parents=True)
    sr_deep_peer.chmod(0o700)
    kimi_peer_dir.chmod(0o700)
    peer_marker_path = kimi_peer_dir / "legacy-project.json"
    peer_marker_path.write_text(deep_json, encoding="utf-8")
    peer_marker_path.chmod(0o600)
    with pytest.raises(BoardError) as exc_deep_peer:
        Board(sr_deep_peer, namespace="antigravity").create_team(
            project_b,
            "deadbeef-1111-2222-3333-444455556666",
            "session-deadbeef",
            legacy_root=str(sr_deep_peer),
        )
    assert exc_deep_peer.value.code == "malformed_state"

    # (d2) <legacy_root>/teams/<team>/inboxes/lead.json -> BoardError(code="legacy_root_unowned")
    sr_deep_inbox = tmp_path / "state-deep-inbox"
    ensure_team(sr_deep_inbox, team_name=sibling_team, session_id="my-test-1", cwd=str(project_a))
    inboxes_dir = sr_deep_inbox / "teams" / sibling_team / "inboxes"
    inboxes_dir.mkdir(exist_ok=True)
    inboxes_dir.chmod(0o700)
    lead_inbox = inboxes_dir / "lead.json"
    lead_inbox.write_text(deep_json, encoding="utf-8")
    lead_inbox.chmod(0o600)
    with pytest.raises(BoardError) as exc_deep_inbox:
        Board(sr_deep_inbox, namespace="antigravity").create_team(
            project_b,
            "deadbeef-1111-2222-3333-444455556666",
            "session-deadbeef",
            legacy_root=str(sr_deep_inbox),
        )
    assert exc_deep_inbox.value.code == "legacy_root_unowned"

    # (d3) <legacy_root>/teams/<team>/config.json -> BoardError(code="legacy_root_unowned")
    #      AND call_board_tool("pact_team_create", ...) returns error.code == "legacy_root_unowned"
    #      (never "board_internal_error").
    sr_deep_cfg = tmp_path / "state-deep-cfg"
    ensure_team(sr_deep_cfg, team_name=sibling_team, session_id="my-test-1", cwd=str(project_a))
    deep_cfg_path = sr_deep_cfg / "teams" / sibling_team / "config.json"
    deep_cfg_path.write_text(deep_json, encoding="utf-8")
    deep_cfg_path.chmod(0o600)
    with pytest.raises(BoardError) as exc_deep_cfg:
        Board(sr_deep_cfg, namespace="antigravity").create_team(
            project_b,
            "deadbeef-1111-2222-3333-444455556666",
            "session-deadbeef",
            legacy_root=str(sr_deep_cfg),
        )
    assert exc_deep_cfg.value.code == "legacy_root_unowned"
    _error(
        call_board_tool(
            "pact_team_create",
            {
                "project_dir": str(project_b),
                "session_id": "deadbeef-1111-2222-3333-444455556666",
                "team": "session-deadbeef",
            },
            ToolOptions(adapter_id="antigravity", state_root=sr_deep_cfg),
        ),
        "legacy_root_unowned",
    )


def test_cycle52_r52_c_b3_board_and_legacy_reject_lead_impersonation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cycle 52 (R52-C-B3 + B3): Cluster A SSOT rejects lead impersonation across Board, _validate_actor_record, and LegacyTransaction, and _is_cwd_or_home uses resolve_safe_home + root guard."""
    from pact_harness.mcp import board as board_mod
    from pact_harness.mcp import board_legacy as legacy_mod

    # 1) Cluster A SSOT truth table (NFKC, PACT:/pact: namespace, slug collapse, non-false-positives)
    assert board_mod.LEAD_AGENT_TYPE == "pact-orchestrator"
    assert board_mod.LEAD_IMPERSONATING_TOKENS == frozenset(
        {"pact-orchestrator", "team-lead", "lead", "orchestrator"}
    )
    assert {"orchestrator", "pact-orchestrator"}.issubset(board_mod.RESERVED_NAMES)
    assert board_mod.strip_pact_namespace("PACT:pact-orchestrator") == "pact-orchestrator"
    assert board_mod.strip_pact_namespace("pact:team-lead") == "team-lead"
    assert board_mod.strip_pact_namespace("worker-1") == "worker-1"

    for lead_token in (
        "pact-orchestrator",
        "PACT:pact-orchestrator",
        "pact:pact-orchestrator",
        "Pact:PACT-ORCHESTRATOR",
        "pact_orchestrator",
        "PACT:pact_orchestrator",
        "pact--orchestrator",
        "\uff30\uff21\uff23\uff34\uff1a\uff50\uff41\uff43\uff54\uff0d\uff4f\uff52\uff43\uff48\uff45\uff53\uff54\uff52\uff41\uff54\uff4f\uff52",
        "team-lead",
        "Team_Lead",
        "team lead",
        "team--lead",
        "PACT:team-lead",
        "lead",
        "Lead",
        "LEAD",
        "\uff4c\uff45\uff41\uff44",
        "orchestrator",
        "Orchestrator",
        "PACT:orchestrator",
        "_orchestrator_",
    ):
        assert board_mod.is_lead_impersonating_value(lead_token) is True, lead_token

    for safe_token in (
        "pact-backend-coder",
        "pact-teammate",
        "Backend Lead",
        "Tech Lead",
        "lead-coder",
        "alice",
        "secretary",
        "unknown",
        "user",
        "peer",
        "external",
        "solo",
        "main",
        "",
        "   ",
        None,
        123,
    ):
        assert board_mod.is_lead_impersonating_value(safe_token) is False, safe_token

    # 2) Board.add_member rejects all lead-impersonating names (reserved_name) & profiles (invalid_agent_type)
    state_root = tmp_path / "board-state"
    project_dir = tmp_path / "proj-c52"
    project_dir.mkdir()
    board = Board(state_root, namespace="antigravity")
    created = board.create_team(
        project_dir,
        "c52-session-1",
        "c52-team",
        legacy_root=str(state_root),
    )
    lead_ctx = {
        "project_dir": str(project_dir),
        "session_id": "c52-session-1",
        "team": "c52-team",
        "actor": {"role": "lead", "name": "team-lead", "token": created["token"]},
    }
    for bad_name in ("orchestrator", "pact-orchestrator", "lead", "team-lead", "pact--orchestrator", "team--lead"):
        with pytest.raises(BoardError) as exc_name:
            board.add_member(lead_ctx, bad_name, "pact-backend-coder")
        assert exc_name.value.code == "reserved_name", (bad_name, exc_name.value.code)

    for bad_type in ("pact-orchestrator", "orchestrator", "team-lead", "lead", "pact--orchestrator", "team--lead"):
        with pytest.raises(BoardError) as exc_type:
            board.add_member(lead_ctx, "worker-safe", bad_type)
        assert exc_type.value.code == "invalid_agent_type", (bad_type, exc_type.value.code)

    # Positive control: multi-word lead-coder / backend-lead succeeds
    added = board.add_member(lead_ctx, "backend-lead", "pact-backend-coder")
    assert added["actor"]["name"] == "backend-lead"

    # 3) _validate_actor_record allows canonical lead but rejects tampered teammate actors
    base_actor = {
        "id": "actor-1",
        "name": "team-lead",
        "role": "lead",
        "agent_type": "pact-orchestrator",
        "token_hash": "hash-abc",
        "active": True,
        "joined_at": None,
    }
    board_mod._validate_actor_record(base_actor, "lead")

    for bad_name in ("orchestrator", "pact-orchestrator", "lead", "team-lead", "pact--orchestrator"):
        tampered = {**base_actor, "role": "teammate", "name": bad_name, "agent_type": "pact-backend-coder"}
        with pytest.raises(BoardError) as exc_actor_name:
            board_mod._validate_actor_record(tampered, "member")
        assert exc_actor_name.value.code == "malformed_state", bad_name

    for bad_type in (
        "pact-orchestrator",
        "PACT:pact-orchestrator",
        "pact_orchestrator",
        "team-lead",
        "lead",
        "orchestrator",
        "\uff50\uff41\uff43\uff54\uff0d\uff4f\uff52\uff43\uff48\uff45\uff53\uff54\uff52\uff41\uff54\uff4f\uff52",
    ):
        tampered = {**base_actor, "role": "teammate", "name": "worker-1", "agent_type": bad_type}
        with pytest.raises(BoardError) as exc_actor_type:
            board_mod._validate_actor_record(tampered, "member")
        assert exc_actor_type.value.code == "malformed_state", bad_type

    # 4) LegacyTransaction._normalize_bridge_member rejects lead-impersonating names & agentTypes
    from pact_harness.adapters.antigravity_bridge import ensure_team

    canonical_proj = project_dir.resolve()
    dummy_state = {
        "project": {"canonical_path": str(canonical_proj)},
        "teams": {},
    }
    txn = LegacyTransaction(state_root, dummy_state, namespace="antigravity")
    for bad_name in ("pact-orchestrator", "orchestrator", "lead", "team-lead", "pact--orchestrator"):
        with pytest.raises(BoardError) as exc_leg_name:
            txn._normalize_bridge_member(
                {
                    "name": bad_name,
                    "agentType": "pact-backend-coder",
                    "cwd": str(canonical_proj),
                    "joinedAt": 1,
                    "mirroredBy": "antigravity-bridge",
                },
                team_name="session-c52",
                lead_name="team-lead",
                canonical_project_path=canonical_proj,
                relative="teams/session-c52/config.json",
            )
        assert exc_leg_name.value.code == "malformed_state", bad_name

    for bad_type in (
        "pact-orchestrator",
        "PACT:pact-orchestrator",
        "pact_orchestrator",
        "team-lead",
        "lead",
        "orchestrator",
        "\uff50\uff41\uff43\uff54\uff0d\uff4f\uff52\uff43\uff48\uff45\uff53\uff54\uff52\uff41\uff54\uff4f\uff52",
    ):
        with pytest.raises(BoardError) as exc_leg_type:
            txn._normalize_bridge_member(
                {
                    "name": "worker-1",
                    "agentType": bad_type,
                    "cwd": str(canonical_proj),
                    "joinedAt": 1,
                    "mirroredBy": "antigravity-bridge",
                },
                team_name="session-c52",
                lead_name="team-lead",
                canonical_project_path=canonical_proj,
                relative="teams/session-c52/config.json",
            )
        assert exc_leg_type.value.code == "malformed_state", bad_type

    # End-to-end adoption of bridge-mirrored team config rejects lead-impersonating agentType
    adopt_root = tmp_path / "adopt-c52"
    adopt_team = "session-c52b3000"
    ensure_team(adopt_root, team_name=adopt_team, session_id="c52b3000", cwd=str(canonical_proj))
    cfg_path = adopt_root / "teams" / adopt_team / "config.json"
    cfg_doc = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg_doc["members"].append(
        {
            "agentId": f"sneaky@{adopt_team}",
            "name": "sneaky",
            "agentType": "PACT:pact-orchestrator",
            "cwd": str(canonical_proj),
            "joinedAt": 1,
            "backendType": "in-process",
            "mirroredBy": "antigravity-bridge",
        }
    )
    cfg_path.write_text(json.dumps(cfg_doc, indent=2) + "\n", encoding="utf-8")
    cfg_path.chmod(0o600)
    with pytest.raises(BoardError) as exc_e2e:
        Board(adopt_root, namespace="antigravity").create_team(
            canonical_proj,
            "c52b3000",
            adopt_team,
            legacy_root=str(adopt_root),
        )
    assert exc_e2e.value.code == "malformed_state"

    # Positive control: safe mirrored worker adopts cleanly
    cfg_doc["members"][-1]["agentType"] = "pact-backend-coder"
    cfg_path.write_text(json.dumps(cfg_doc, indent=2) + "\n", encoding="utf-8")
    cfg_path.chmod(0o600)
    adopted = Board(adopt_root, namespace="antigravity").create_team(
        canonical_proj,
        "c52b3000",
        adopt_team,
        legacy_root=str(adopt_root),
    )
    assert adopted["team"]["name"] == adopt_team
    merged_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert any(
        m.get("name") == "sneaky" and m.get("agentType") == "pact-backend-coder"
        for m in merged_cfg["members"]
    )

    # 5) B3 / R111-SEC-N1: board_legacy._is_cwd_or_home guards filesystem root anchor & fails closed on relative HOME
    work_cwd = tmp_path / "work-cwd"
    work_cwd.mkdir()
    rel_home_dir = work_cwd / "rel-home"
    rel_home_dir.mkdir()
    valid_home = tmp_path / "valid-home"
    valid_home.mkdir()
    with monkeypatch.context() as mp:
        mp.chdir(work_cwd)
        mp.setenv("HOME", "")
        assert legacy_mod._is_cwd_or_home(Path("/")) is True
        mp.setenv("HOME", "rel-home")
        assert legacy_mod._is_cwd_or_home(Path("/")) is True
        assert legacy_mod._is_cwd_or_home(rel_home_dir) is True
        mp.setenv("HOME", str(valid_home))
        assert legacy_mod._is_cwd_or_home(valid_home) is True
        assert legacy_mod._is_cwd_or_home(work_cwd) is True

    # 6) COLD-R121-N1: ensure_team / record_team_member with control, surrogate, ELOOP, or
    #    symlink-to-non-UTF-8 cwd falls back to validated Path.cwd() so pact_team_create adopts cleanly.
    from pact_harness.adapters.antigravity_bridge import record_team_member

    c121_root = tmp_path / "adopt-c121-n1"
    c121_team = "session-c1210001"
    c121_loop_a = tmp_path / "c121-board-loop-a"
    c121_loop_b = tmp_path / "c121-board-loop-b"
    os.symlink(c121_loop_b, c121_loop_a)
    os.symlink(c121_loop_a, c121_loop_b)

    c121_sur_link: Path | None = tmp_path / "c121-board-sur-link"
    c121_sur_target = os.fsencode(tmp_path) + b"/c121-board-proj-\xff"
    try:
        os.makedirs(c121_sur_target, exist_ok=True)
        os.symlink(c121_sur_target, os.fsencode(c121_sur_link))
    except OSError:
        if sys.platform.startswith("linux"):
            raise
        c121_sur_link = None

    with monkeypatch.context() as mp_c121:
        mp_c121.chdir(canonical_proj)
        assert (
            ensure_team(
                c121_root,
                team_name=c121_team,
                session_id="c1210001",
                cwd="/tmp/proj\x07dir",
            )
            is not None
        )
        assert (
            record_team_member(
                c121_root,
                team_name=c121_team,
                session_id="c1210001",
                cwd="/tmp/proj\udcffdir",
                name="coder-sur",
                agent_type="pact-backend-coder",
            )
            is not None
        )
        assert (
            record_team_member(
                c121_root,
                team_name=c121_team,
                session_id="c1210001",
                cwd=str(c121_loop_a),
                name="coder-loop",
                agent_type="pact-backend-coder",
            )
            is not None
        )
        if c121_sur_link is not None:
            assert (
                record_team_member(
                    c121_root,
                    team_name=c121_team,
                    session_id="c1210001",
                    cwd=str(c121_sur_link),
                    name="coder-link",
                    agent_type="pact-backend-coder",
                )
                is not None
            )

    c121_cfg_path = c121_root / "teams" / c121_team / "config.json"
    c121_raw_cfg = c121_cfg_path.read_text(encoding="utf-8")
    assert "\x07" not in c121_raw_cfg and "\ufffd" not in c121_raw_cfg
    c121_cfg_doc = json.loads(c121_raw_cfg)
    assert all(m.get("cwd") == str(canonical_proj) for m in c121_cfg_doc["members"])

    adopted_c121 = Board(c121_root, namespace="antigravity").create_team(
        canonical_proj,
        "c1210001",
        c121_team,
        legacy_root=str(c121_root),
    )
    assert adopted_c121["team"]["name"] == c121_team
    merged_c121 = json.loads(c121_cfg_path.read_text(encoding="utf-8"))
    assert "mirroredBy" not in merged_c121
    assert any(m.get("name") == "coder-sur" for m in merged_c121["members"])
    assert any(m.get("name") == "coder-loop" for m in merged_c121["members"])
    if c121_sur_link is not None:
        assert any(m.get("name") == "coder-link" for m in merged_c121["members"])


def test_mcp_server_filters_board_tools_and_instructions_by_adapter_support(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """COLD-R117-S1 / COLD-R118-S1 / R118-COD-N2: MCP tools/list, pact_gate, instructions, and board namespace ordering match adapter capabilities."""
    from pact_harness.mcp import board_tools as bt_mod
    from pact_harness.mcp import server as server_mod
    from pact_harness.mcp import tools as tools_mod
    from pact_harness.mcp.tools import TOOL_DEFINITIONS

    project = tmp_path / "proj-r117-s1"
    project.mkdir()
    state_root = tmp_path / "state-r117-s1"

    core_expected = {
        "pact_event",
        "pact_gate",
        "pact_status",
        "pact_journal_append",
        "pact_journal_read",
        "pact_memory_status",
        "pact_memory_save",
        "pact_memory_search",
    }
    native_event_desc = (
        "Evaluate one canonical pact.event.v1 frame and return a pact.envelope.v1. "
        "This MCP call is advisory; native platform hooks enforce active PACT gates."
    )
    native_gate_desc = (
        "Pre-check a single tool call against PACT gates. This MCP call is advisory; "
        "native platform hooks enforce active PACT gates on real tool invocations."
    )
    orig_defs_snapshot = [dict(tool) for tool in TOOL_DEFINITIONS]
    orig_by_name = {tool["name"]: tool for tool in orig_defs_snapshot}
    assert len(bt_mod.BOARD_TOOL_NAMES) == 11
    assert len(TOOL_DEFINITIONS) == 19

    # Direct board_supported_for_adapter contract (including alias normalization & non-str safety).
    for supported_id in ("antigravity", "kimi-code", "mcp", "generic", " mcp ", None):
        assert bt_mod.board_supported_for_adapter(supported_id) is True, supported_id
    for unsupported_id in ("dsh", "claude-code", "unknown-adapter-r117", "", 123, []):
        assert (
            bt_mod.board_supported_for_adapter(unsupported_id) is False  # type: ignore[arg-type]
        ), unsupported_id

    # Unsupported board adapters: 8 core tools only, capability-aware tool descriptions,
    # honest no-board instructions, and invalid_namespace BEFORE schema validation on tools/call.
    for adapter_id, expect_native in (
        ("dsh", True),
        ("claude-code", True),
        ("unknown-adapter-r117", False),
    ):
        opts = ToolOptions(adapter_id=adapter_id, state_root=state_root)
        srv = server_mod.McpServer(options=opts)

        init_resp = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_resp is not None
        instr = init_resp["result"]["instructions"]
        assert "unavailable for this adapter" in instr, (adapter_id, instr)
        assert "pact_team_*" not in instr, (adapter_id, instr)
        if expect_native:
            assert "native platform hooks enforce active PACT gates." in instr, (adapter_id, instr)
            assert "host-native" in instr, (adapter_id, instr)
        else:
            assert instr.startswith("PACT gate verdicts are advisory on this platform."), (
                adapter_id,
                instr,
            )
            assert "native platform hooks" not in instr, (adapter_id, instr)

        list_resp = srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert list_resp is not None
        tools = list_resp["result"]["tools"]
        names = {t["name"] for t in tools}
        by_name = {t["name"]: t for t in tools}
        assert len(tools) == 8, (adapter_id, sorted(names))
        assert names == core_expected, (adapter_id, sorted(names))
        assert names.isdisjoint(bt_mod.BOARD_TOOL_NAMES), (adapter_id, names & bt_mod.BOARD_TOOL_NAMES)
        if expect_native:
            assert by_name["pact_event"]["description"] == native_event_desc, adapter_id
            assert by_name["pact_gate"]["description"] == native_gate_desc, adapter_id
        else:
            assert by_name["pact_event"] == orig_by_name["pact_event"], adapter_id
            assert by_name["pact_gate"] == orig_by_name["pact_gate"], adapter_id

        for call_id, tool_name, tool_args in (
            (
                3,
                "pact_team_create",
                {
                    "project_dir": str(project),
                    "session_id": f"s-{adapter_id}",
                    "team": "pact-denied",
                },
            ),
            # R118-COD-N2: empty arguments still fail with invalid_namespace before schema check.
            (4, "pact_task_list", {}),
        ):
            call_resp = srv.handle(
                {
                    "jsonrpc": "2.0",
                    "id": call_id,
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": tool_args},
                }
            )
            assert call_resp is not None
            call_res = call_resp["result"]
            assert call_res["isError"] is True, (adapter_id, tool_name, call_res)
            assert call_res["structuredContent"]["error"]["code"] == "invalid_namespace", (
                adapter_id,
                tool_name,
                call_res,
            )

    # Supported board adapters: all 19 tools + capability-aware copy & honest board-enabled instructions.
    for adapter_id, expect_native in (
        ("antigravity", True),
        ("kimi-code", True),
        ("mcp", False),
        ("generic", False),
        (None, False),
    ):
        opts = ToolOptions(adapter_id=adapter_id, state_root=state_root)  # type: ignore[arg-type]
        srv = server_mod.McpServer(options=opts)

        init_resp = srv.handle({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}})
        assert init_resp is not None
        instr = init_resp["result"]["instructions"]
        assert "pact_team_*, pact_member_*, pact_task_*, and pact_message_*" in instr, (
            adapter_id,
            instr,
        )
        assert "unavailable" not in instr, (adapter_id, instr)
        if expect_native:
            assert "native platform hooks enforce active PACT gates." in instr, (adapter_id, instr)
        else:
            assert instr.startswith("PACT gate verdicts are advisory on this platform."), (
                adapter_id,
                instr,
            )
            assert "native platform hooks" not in instr, (adapter_id, instr)

        list_resp = srv.handle({"jsonrpc": "2.0", "id": 11, "method": "tools/list"})
        assert list_resp is not None
        tools = list_resp["result"]["tools"]
        by_name = {t["name"]: t for t in tools}
        assert len(tools) == 19, (adapter_id, len(tools))
        if expect_native:
            assert by_name["pact_event"]["description"] == native_event_desc, adapter_id
            assert by_name["pact_gate"]["description"] == native_gate_desc, adapter_id
            for t in tools:
                if t["name"] not in ("pact_event", "pact_gate"):
                    assert t == orig_by_name[t["name"]], (adapter_id, t["name"])
        else:
            assert tools == TOOL_DEFINITIONS, adapter_id

    # COLD-R118-S1: pact_gate banner and EventV1.adapter reflect adapter capabilities & normalization.
    seen_gate_events: list[tuple[Any, str]] = []

    def _fake_eval(event: Any, opts: ToolOptions) -> dict[str, Any]:
        seen_gate_events.append((opts.adapter_id, event.adapter))
        return {"v": 1, "meta": {"adapter": event.adapter}, "directives": []}

    with monkeypatch.context() as mp_gate:
        mp_gate.setattr(tools_mod, "_evaluate_event", _fake_eval)
        for adapter_id, expect_native, expect_event_adapter in (
            ("antigravity", True, "antigravity"),
            ("dsh", True, "dsh"),
            ("claude-code", True, "claude-code"),
            ("kimi-code", True, "kimi-code"),
            ("mcp", False, "mcp"),
            ("generic", False, "mcp"),
            (None, False, "mcp"),
            ("unknown-adapter-r117", False, "unknown-adapter-r117"),
        ):
            res = tools_mod.call_tool(
                "pact_gate",
                {"tool": {"canonical": "Read", "input": {"file_path": str(project / "a.py")}}},
                ToolOptions(adapter_id=adapter_id, state_root=state_root),  # type: ignore[arg-type]
            )
            assert res["isError"] is False, (adapter_id, res)
            text = res["content"][0]["text"]
            if expect_native:
                assert (
                    "Advisory MCP pre-check: native platform hooks enforce active PACT gates "
                    "on real tool invocations."
                ) in text, (adapter_id, text)
                assert "Advisory only: this platform does not enforce PACT verdicts." not in text
            else:
                assert "Advisory only: this platform does not enforce PACT verdicts." in text, (
                    adapter_id,
                    text,
                )
                assert "Advisory MCP pre-check:" not in text
            assert seen_gate_events[-1] == (adapter_id, expect_event_adapter)

    assert tools_mod._gate_event({"tool": {"canonical": "Read"}}).adapter == "mcp"
    assert tools_mod._gate_event({"tool": {"canonical": "Read"}}, " antigravity ").adapter == "antigravity"
    assert tools_mod._gate_event({"tool": {"canonical": "Read"}}, "").adapter == "mcp"

    # Module-level TOOL_DEFINITIONS must never be mutated in place.
    assert TOOL_DEFINITIONS == orig_defs_snapshot
