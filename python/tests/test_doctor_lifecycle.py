"""Doctor lifecycle, agent-memory and wake-ledger surface (P4 R2/R3/R6)."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pact_harness import cli


def _write_ready_activation(state: Path) -> None:
    """Stand in for the ready lead record a live DSH session writes.

    Readiness fails closed without the mounted board's activation evidence;
    these lifecycle tests isolate a fresh state root for reasons unrelated to
    task-tool readiness.
    """
    from pact_harness.adapters.dsh import DshAdapter

    directory = state / "pact-harness"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "dsh-activation.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "mode": "shadow",
                "enforceGates": ["merge_guard_pre", "git_commit_check"],
                "gates": {},
                "tools": {
                    "capturedAt": "2026-12-02T00:00:00Z",
                    "scope": "agent",
                    "names": list(DshAdapter.required_agent_tools),
                },
                "services": {"agentTeams": True, "subagents": True, "tools": True},
            }
        ),
        encoding="utf-8",
    )


def prepare(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    static_catalog: bool = False,
) -> tuple[Path, Path]:
    home = tmp_path / "home"
    state = tmp_path / "state"
    memory = home / ".claude" / "agent-memory"
    (memory / "PACT-pact-architect").mkdir(parents=True)
    (memory / "PACT-pact-architect" / "MEMORY.md").write_text("# architect\n", encoding="utf-8")
    (memory / "PACT-pact-coder").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dsh"))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(tmp_path / "agy-config"))
    for marker in (
        "PACT_TEST_MEMORY_DIR",
        "PACT_PLUGIN_ROOT",
        "CLAUDE_CONFIG_DIR",
        "CLAUDE_PLUGIN_ROOT",
        "KIMI_CODE_HOME",
        "KIMI_PLUGIN_ROOT",
        "PACT_ADAPTER",
        "DSH_SESSION_ID",
        "DSH_PROFILE",
        "ANTIGRAVITY_APP_DATA_DIR",
        "ANTIGRAVITY_SESSION_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_AGENT",
        "ANTIGRAVITY_PLUGIN_ROOT",
        "AGY_SESSION_ID",
    ):
        monkeypatch.delenv(marker, raising=False)
    if static_catalog:
        # Static-only catalog runs have no live DSH session, so they have no
        # activation record: off mode returns before wiring or writing one.
        # Doctor still renders the packaged catalog, but readiness fails closed.
        assert not (state / "pact-harness" / "dsh-activation.json").exists()
    else:
        _write_ready_activation(state)
    return home, state


def doctor_json(
    capsys: pytest.CaptureFixture[str], adapter: str = "dsh"
) -> dict:
    # Always force the adapter: CI auto-detects generic (no DSH markers), which
    # correctly nulls the DSH lifecycle block, so auto-detection is not a fixture.
    code = cli.main(["doctor", "--json", "--adapter", adapter])
    assert code == 0
    return json.loads(capsys.readouterr().out)


def write_ledger(state: Path, lines: list[str]) -> Path:
    return write_named_ledger(state, "wake-ledger.jsonl", lines)


def write_named_ledger(state: Path, name: str, lines: list[str]) -> Path:
    path = state / "pact-harness" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_agent_memory_root_and_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home, _state = prepare(tmp_path, monkeypatch)
    payload = doctor_json(capsys)
    memory = home / ".claude" / "agent-memory"
    assert payload["agent_memory_root"] == str(memory)
    assert payload["agent_memory"]["agents"] == 2
    assert payload["agent_memory"]["with_memory_index"] == 1


def test_missing_wake_ledger_is_zero_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    ledger = doctor_json(capsys)["wake_ledger"]
    assert ledger["path"] == str(state / "pact-harness")
    assert ledger["ledgers"] == []
    assert ledger["unconfirmed_count"] == 0
    assert ledger["unconfirmed"] == []


def test_wake_ledger_counts_unconfirmed_and_tolerates_malformed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    write_ledger(
        state,
        [
            "not json",
            json.dumps({"at": now, "from": "lead", "to": "teammate-a", "messageId": "m1"}),
            json.dumps({"at": now, "to": "teammate-a", "consumed": True}),
            json.dumps({"at": now, "from": "lead", "to": "teammate-b", "messageId": "m2"}),
            # No target: skipped even though it is valid JSON.
            json.dumps({"at": now, "from": "lead"}),
        ],
    )
    ledger = doctor_json(capsys)["wake_ledger"]
    assert ledger["unconfirmed_count"] == 1
    assert ledger["unconfirmed"][0]["to"] == "teammate-b"
    assert isinstance(ledger["unconfirmed"][0]["age_seconds"], int)


def test_wake_ledger_accepts_the_bridge_shapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Reconciled with adapters/dsh: a dispatch may carry an empty messageId, and
    # a consumed row may carry the dispatch messageId or only target+time.
    _home, state = prepare(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    write_ledger(
        state,
        [
            json.dumps({"at": now, "from": "lead", "to": "teammate-a", "messageId": ""}),
            json.dumps({"at": now, "from": "lead", "to": "teammate-b", "messageId": "m2"}),
            json.dumps({"at": now, "to": "teammate-b", "consumed": True, "messageId": "m2"}),
            json.dumps({"at": now, "to": "teammate-a", "consumed": True}),
        ],
    )
    ledger = doctor_json(capsys)["wake_ledger"]
    assert ledger["unconfirmed_count"] == 0

def test_stale_unconfirmed_threshold_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Ruled delta: strictly older than 900 s is stale; 899 and exactly 900 are not.
    _home, state = prepare(tmp_path, monkeypatch)
    fixed = datetime(2026, 12, 3, 4, 0, 0, tzinfo=timezone.utc)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(cli, "datetime", FrozenDateTime)
    rows = []
    for seconds, target in ((899, "edge-899"), (900, "edge-900"), (901, "edge-901")):
        at = (fixed - timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")
        rows.append(
            json.dumps({"at": at, "from": "lead", "to": target, "messageId": target})
        )
    write_ledger(state, rows)
    ledger = doctor_json(capsys)["wake_ledger"]
    # Existing keys stay stable.
    assert ledger["path"] == str(state / "pact-harness")
    assert ledger["unconfirmed_count"] == 3
    assert len(ledger["unconfirmed"]) == 3
    assert [entry["to"] for entry in ledger["stale_unconfirmed"]] == ["edge-901"]
    assert ledger["stale_unconfirmed"][0]["age_seconds"] == 901


def test_per_team_ledgers_are_attributed_per_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    write_named_ledger(
        state,
        "wake-ledger-acme.jsonl",
        [json.dumps({"at": now, "from": "lead", "to": "acme-agent", "messageId": "a1"})],
    )
    write_named_ledger(
        state,
        "wake-ledger-beta.jsonl",
        [json.dumps({"at": now, "from": "lead", "to": "beta-agent", "messageId": "b1"})],
    )
    ledger = doctor_json(capsys)["wake_ledger"]
    assert ledger["unconfirmed_count"] == 2
    by_team = {entry["team"]: entry for entry in ledger["ledgers"]}
    assert sorted(by_team) == ["acme", "beta"]
    assert by_team["acme"]["unconfirmed_count"] == 1
    assert by_team["acme"]["unconfirmed"][0]["to"] == "acme-agent"
    assert by_team["beta"]["unconfirmed"][0]["to"] == "beta-agent"
    assert {entry["team"] for entry in ledger["unconfirmed"]} == {"acme", "beta"}


def test_agent_memory_counts_only_pact_dirs_and_never_follows_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home, _state = prepare(tmp_path, monkeypatch)
    memory = home / ".claude" / "agent-memory"
    (memory / "not-a-persona").mkdir()  # ignored: no PACT- prefix
    (memory / "PACT-linked").symlink_to(memory / "PACT-pact-architect")  # ignored: a symlink
    linked_index = memory / "PACT-index-link"
    linked_index.mkdir()
    (linked_index / "MEMORY.md").symlink_to(memory / "PACT-pact-architect" / "MEMORY.md")
    counts = doctor_json(capsys)["agent_memory"]
    assert counts["agents"] == 3  # architect, coder, index-link; linked is not followed
    assert counts["with_memory_index"] == 1  # index-link MEMORY.md is a symlink, not counted


def test_stale_unconfirmed_warning_is_non_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    old = (datetime.now(timezone.utc) - timedelta(seconds=1000)).isoformat().replace(
        "+00:00", "Z"
    )
    write_ledger(
        state,
        [json.dumps({"at": old, "from": "lead", "to": "teammate-a", "messageId": "m1"})],
    )
    code = cli.main(["doctor", "--adapter", "dsh"])
    assert code == 0  # warning, never an error
    output = capsys.readouterr().out
    assert "wake stale   :" in output
    assert "older than 900s" in output
    assert "(warning, not an error)" in output
    assert "lifecycle    :" in output
    assert "agent memory :" in output



def test_lifecycle_declares_the_honest_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(tmp_path, monkeypatch)
    lifecycle = doctor_json(capsys)["lifecycle"]
    assert "interrupt" in lifecycle["stop"] and "persists" in lifecycle["stop"]
    assert "wait_agent" in lifecycle["wake"] and "tmux" in lifecycle["wake"]
    assert "visibility, not delivery proof" in lifecycle["wake"]
    assert "unsupported" in lifecycle["precompact"]
    assert "/compact" in lifecycle["compact"] and "human" in lifecycle["compact"]


def test_text_lines_name_lifecycle_ledger_and_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(tmp_path, monkeypatch)
    code = cli.main(["doctor", "--adapter", "dsh"])
    assert code == 0
    output = capsys.readouterr().out
    assert "lifecycle    :" in output
    assert "visibility, not delivery proof" in output
    assert "wake ledger  :" in output
    assert "agent memory :" in output


def test_doctor_static_reports_aliases_and_no_live_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(tmp_path, monkeypatch, static_catalog=True)
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    assert code != 0
    payload = json.loads(capsys.readouterr().out)
    assert any(
        "task tool readiness unverified" in error
        and "no readable DSH activation record" in error
        for error in payload["errors"]
    ), payload["errors"]
    catalog = payload["tool_catalog"]
    assert catalog["summary"]["aliases"] == 3
    assert [(row["native"], row["canonical"]) for row in catalog["aliases"]] == [
        ("pwsh", "Bash"),
        ("str_replace_editor", "Edit"),
        ("apply_patch", "Edit"),
    ]
    assert all(
        row["availability"] == "packaged" and row["evidence"] == "source"
        for row in catalog["aliases"]
    )
    assert any(
        warning.startswith("catalog_live_validation_unavailable:")
        and "live validation unavailable" in warning
        for warning in payload["warnings"]
    ), payload["warnings"]

    code = cli.main(["doctor", "--adapter", "dsh"])
    assert code != 0
    output = capsys.readouterr().out
    assert (
        "tool aliases : 3 declared (pwsh -> Bash, str_replace_editor -> Edit, apply_patch -> Edit)"
        in output
    )
    assert "live validation unavailable" in output


def test_lifecycle_surface_is_dsh_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # S3: the lifecycle/wake/agent-memory block describes DSH reality; other
    # adapters must report null and print nothing for it.
    prepare(tmp_path, monkeypatch)
    code = cli.main(["doctor", "--json", "--adapter", "claude-code"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["lifecycle"] is None
    assert payload["wake_ledger"] is None
    assert payload["agent_memory"] is None
    assert payload["agent_memory_root"] is None
    # G-61: the journal block is PACT-generic state, so it is populated for
    # every adapter (the frozen "every adapter" clause). This fixture's
    # PACT_HOME has no pact-sessions, so the block reports an empty scan
    # instead of null -- and an adapter-gated regression would return None here.
    assert isinstance(payload["journal"], dict)
    assert payload["journal"]["journals"] == 0
    code = cli.main(["doctor", "--adapter", "claude-code"])
    assert code == 0
    output = capsys.readouterr().out
    assert "lifecycle    :" not in output
    assert "wake ledger  :" not in output
    assert "agent memory :" not in output
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["lifecycle"] is not None
    assert payload["wake_ledger"] is not None
    assert payload["agent_memory"] is not None

    # G-61: antigravity also receives the PACT-generic journal block while
    # keeping DSH-only lifecycle fields null.
    code = cli.main(["doctor", "--json", "--adapter", "antigravity"])
    assert code == 0
    agy_payload = json.loads(capsys.readouterr().out)
    assert agy_payload["lifecycle"] is None
    assert agy_payload["wake_ledger"] is None
    assert agy_payload["agent_memory"] is None
    assert agy_payload["agent_memory_root"] is None
    assert isinstance(agy_payload["journal"], dict)
    assert agy_payload["journal"]["scanned"] is True
    assert agy_payload["journal"]["journals"] == 0


def test_doctor_adapter_auto_detection_is_controlled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # CI has no DSH markers, so auto-detection yields the shipped portable
    # adapter (mcp since G-17; the old `generic` id was never resolvable) and the
    # DSH lifecycle block must be null. The explicit paths must still populate it.
    prepare(tmp_path, monkeypatch)
    code = cli.main(["doctor", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "mcp"
    assert payload["adapter_implemented"] is True
    assert payload["tier"] == "T0"
    assert payload["lifecycle"] is None
    assert payload["wake_ledger"] is None
    assert payload["agent_memory"] is None
    monkeypatch.setenv("PACT_ADAPTER", "dsh")
    code = cli.main(["doctor", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["adapter"] == "dsh"
    assert payload["lifecycle"] is not None
    assert payload["wake_ledger"] is not None


def _unconfirmed_message_ids(ledger_path: Path, rows: list[dict]) -> list[str]:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
    )
    report = cli._read_wake_ledger_file(
        ledger_path, datetime.now(timezone.utc), "acme"
    )
    return [entry["messageId"] for entry in report["unconfirmed"]]


def test_wake_ledger_pairing_matches_the_bridge_lifecycle_test(tmp_path: Path) -> None:
    # Cross-language parity: this mirrors the scenarios in
    # adapters/dsh/test/lifecycle.test.js::test("unconfirmedWakes matches
    # consumption like the doctor: exact messageId or target+time").
    ledger = tmp_path / "wake-ledger-acme.jsonl"
    rows: list[dict] = []
    rows.append({"at": "2026-01-01T00:00:00Z", "from": "lead", "to": "architect", "messageId": "msg-1"})
    rows.append({"at": "2026-01-01T00:00:05Z", "to": "architect", "consumed": True})
    assert _unconfirmed_message_ids(ledger, rows) == []
    rows.append({"at": "2026-01-01T00:01:00Z", "from": "lead", "to": "architect", "messageId": "msg-2"})
    assert _unconfirmed_message_ids(ledger, rows) == ["msg-2"]
    rows.append({"at": "not-a-date", "to": "architect", "consumed": True, "messageId": "msg-2"})
    assert _unconfirmed_message_ids(ledger, rows) == []
    rows.append({"at": "2026-01-01T00:02:00Z", "from": "lead", "to": "architect", "messageId": "msg-3"})
    rows.append({"at": "2026-01-01T00:03:00Z", "to": "architect", "consumed": True, "messageId": "msg-9"})
    assert _unconfirmed_message_ids(ledger, rows) == ["msg-3"]
    rows.append({"at": "2026-01-01T00:04:00Z", "from": "lead", "to": "architect", "messageId": "msg-4"})
    rows.append({"at": "2026-01-01T00:05:00Z", "to": "reviewer", "consumed": True, "messageId": "msg-4"})
    assert _unconfirmed_message_ids(ledger, rows) == ["msg-3", "msg-4"]


def test_one_consumption_confirms_at_most_one_dispatch(tmp_path: Path) -> None:
    # Cross-language parity with the bridge test of the same name (S1).
    ledger = tmp_path / "wake-ledger-acme.jsonl"
    rows: list[dict] = [
        {"at": "2026-01-01T00:00:00Z", "from": "lead", "to": "architect", "messageId": "msg-1"},
        {"at": "2026-01-01T00:00:01Z", "from": "lead", "to": "architect", "messageId": "msg-2"},
        {"at": "2026-01-01T00:00:05Z", "to": "architect", "consumed": True},
    ]
    assert _unconfirmed_message_ids(ledger, rows) == ["msg-2"]
    rows.append({"at": "2026-01-01T00:00:06Z", "to": "architect", "consumed": True, "messageId": "msg-2"})
    assert _unconfirmed_message_ids(ledger, rows) == []

# --- G-49: the doctor reports the task mirror's real directories ---


def test_task_mirror_reports_real_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    (state / "tasks" / "session-abc").mkdir(parents=True)
    payload = doctor_json(capsys)
    mirror = payload["task_mirror"]
    assert mirror["path"] == str(state / "tasks")
    assert mirror["root"] == "directory"
    assert mirror["teams"] == [{"name": "session-abc", "state": "directory"}]
    assert mirror["errors"] == []


def test_task_mirror_absent_root_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    payload = doctor_json(capsys)
    assert payload["task_mirror"]["path"] == str(state / "tasks")
    assert payload["task_mirror"]["root"] == "absent"
    assert payload["task_mirror"]["teams"] == []
    assert payload["errors"] == []


def test_task_mirror_symlinked_root_fails_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    state.mkdir(parents=True, exist_ok=True)
    victim = tmp_path / "victim-tasks"
    victim.mkdir()
    (state / "tasks").symlink_to(victim, target_is_directory=True)
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    payload = json.loads(capsys.readouterr().out)
    assert code == cli.EXIT_PROBLEM
    assert payload["task_mirror"]["root"] == "symlink"
    assert any("task mirror root is a symlink" in error for error in payload["errors"])


def test_task_mirror_symlinked_team_dir_fails_the_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    state.mkdir(parents=True, exist_ok=True)
    (state / "tasks").mkdir()
    victim = tmp_path / "victim-team"
    victim.mkdir()
    (state / "tasks" / "team-a").symlink_to(victim, target_is_directory=True)
    code = cli.main(["doctor", "--json", "--adapter", "dsh"])
    payload = json.loads(capsys.readouterr().out)
    assert code == cli.EXIT_PROBLEM
    assert payload["task_mirror"]["teams"] == [{"name": "team-a", "state": "symlink"}]
    assert any("task mirror team team-a is a symlink" in error for error in payload["errors"])


def test_task_mirror_line_printed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    (state / "tasks" / "team-a").mkdir(parents=True)
    code = cli.main(["doctor", "--adapter", "dsh"])
    output = capsys.readouterr().out
    assert code == 0
    assert "task mirror  :" in output
    assert str(state / "tasks") in output


def seed_journal(state: Path, slug: str, session: str, lines: list[str]) -> Path:
    path = state / "pact-sessions" / slug / session / "session-journal.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run_doctor(capsys: pytest.CaptureFixture[str], *extra: str, adapter: str = "dsh"):
    code = cli.main(["doctor", "--json", "--adapter", adapter, *extra])
    return code, json.loads(capsys.readouterr().out)


DEFECT_JOURNAL = [
    '{"type": "session_start", "ts": "2026-12-07T00:00:00Z", "source": "startup"}',
    '{"type": "session_start", "ts": "2026-12-07T00:00:01Z", "source": "startup"}',
    '{"type": "session_end", "ts": "2026-12-07T00:00:02Z"}',
    '{"type": "session_end", "ts": "2026-12-07T00:00:03Z"}',
]

CLEAN_JOURNAL = [
    '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}',
    '{"type": "session_end", "ts": "2026-12-07T00:00:01Z"}',
]


def journal_rules(journal: dict) -> set[str]:
    return {
        str(item["rule"])
        for items in journal["findings"].values()
        for item in items
    }


def test_doctor_journal_reports_the_anchored_defect_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    seed_journal(state, "proj", "sid-defect", DEFECT_JOURNAL)

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0, payload["errors"]
    assert journal["scanned"] is True
    assert journal["journals"] == 1
    assert journal["anchored"] == 1
    assert journal["findings_total"] == 2
    assert journal_rules(journal) == {
        "session_start_while_open",
        "duplicate_session_end",
    }
    assert any(
        warning.startswith("journal lifecycle: 2 finding(s) across 1 anchored journal(s)")
        for warning in payload["warnings"]
    ), payload["warnings"]
    # The defect stays a warning by default; the strict flag makes it an error.
    strict_code, strict = run_doctor(capsys, "--strict-journal")
    assert strict_code == 1
    assert any(
        error.startswith("journal lifecycle: 2 finding(s) across 1 anchored journal(s)")
        for error in strict["errors"]
    ), strict["errors"]
    assert strict["journal"]["findings_total"] == journal["findings_total"]


def test_doctor_journal_clean_fixture_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    seed_journal(state, "proj", "sid-clean", CLEAN_JOURNAL)

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0, payload["errors"]
    assert journal["journals"] == 1
    assert journal["anchored"] == 1
    assert journal["findings_total"] == 0
    assert not any(
        warning.startswith("journal lifecycle:") for warning in payload["warnings"]
    ), payload["warnings"]
    assert not any("journal lifecycle:" in error for error in payload["errors"])

    strict_code, strict = run_doctor(capsys, "--strict-journal")
    assert strict_code == 0, strict["errors"]
    assert strict["journal"]["findings_total"] == 0


NON_STRING_SOURCE_JOURNAL = [
    '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}',
    '{"type": "session_start", "ts": "2026-12-07T00:00:01Z", "source": ["weird"]}',
]


def test_doctor_journal_non_string_source_is_a_finding_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-B1: a JSON-valid non-string source is data, never a doctor traceback."""
    _home, state = prepare(tmp_path, monkeypatch)
    seed_journal(state, "proj", "sid-nonstr", NON_STRING_SOURCE_JOURNAL)

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0, payload["errors"]
    assert journal["scanned"] is True
    assert journal["findings_total"] == 1
    assert journal_rules(journal) == {"session_start_while_open"}
    details = [
        str(item["detail"])
        for items in journal["findings"].values()
        for item in items
    ]
    assert any("['weird']" in detail for detail in details), details
    assert any(
        warning.startswith("journal lifecycle: 1 finding(s) across 1 anchored journal(s)")
        for warning in payload["warnings"]
    ), payload["warnings"]

    strict_code, strict = run_doctor(capsys, "--strict-journal")
    assert strict_code == 1
    assert any(
        error.startswith("journal lifecycle: 1 finding(s) across 1 anchored journal(s)")
        for error in strict["errors"]
    ), strict["errors"]


def test_doctor_journal_scan_failure_is_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """COLD-S2: a wholesale scan failure is a warning by default and an error in strict."""
    _home, _state = prepare(tmp_path, monkeypatch)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("disk gone")

    monkeypatch.setattr(cli, "scan_journals", boom)

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0, payload["errors"]
    assert journal["scanned"] is False
    assert journal["scan_error"].startswith("OSError: ")
    assert "disk gone" in journal["scan_error"]
    assert any(
        warning.startswith("journal lifecycle: scan failed: OSError: disk gone")
        for warning in payload["warnings"]
    ), payload["warnings"]

    strict_code, strict = run_doctor(capsys, "--strict-journal")
    assert strict_code == 1
    assert any(
        error.startswith("journal lifecycle: scan failed: OSError: disk gone")
        for error in strict["errors"]
    ), strict["errors"]


def test_doctor_journal_unlistable_root_is_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """G-61: an unlistable store root is a warning by default and an error in strict."""
    _home, state = prepare(tmp_path, monkeypatch)
    root = state / "pact-sessions"
    (root / "proj" / "sid").mkdir(parents=True)
    (root / "proj" / "sid" / "session-journal.jsonl").write_text(
        '{"type": "session_start", "ts": "t0"}\n{"type": "session_end", "ts": "t1"}\n',
        encoding="utf-8",
    )
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return  # root ignores the permission bit; the model test covers the raise

    root.chmod(0o000)
    try:
        code, payload = run_doctor(capsys)
    finally:
        root.chmod(0o700)
    journal = payload["journal"]
    assert code == 0, payload["errors"]
    assert journal["scanned"] is False
    assert "cannot list the journal store" in journal["scan_error"]
    assert str(root) in journal["scan_error"]
    assert any(
        warning.startswith("journal lifecycle: scan failed:")
        and "cannot list the journal store" in warning
        for warning in payload["warnings"]
    ), payload["warnings"]

    root.chmod(0o000)
    try:
        strict_code, strict = run_doctor(capsys, "--strict-journal")
    finally:
        root.chmod(0o700)
    assert strict_code == 1
    assert any(
        error.startswith("journal lifecycle: scan failed:")
        and "cannot list the journal store" in error
        for error in strict["errors"]
    ), strict["errors"]

    # A genuinely missing store is empty, not a failure.
    shutil.rmtree(root)
    code, payload = run_doctor(capsys)
    assert code == 0, payload["errors"]
    journal = payload["journal"]
    assert journal["scanned"] is True
    assert journal["journals"] == 0
    assert not any(
        warning.startswith("journal lifecycle:") for warning in payload["warnings"]
    ), payload["warnings"]


def test_doctor_journal_printed_line_carries_the_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """G-61: the printed text-mode journal line is asserted, not just the JSON block."""
    _home, state = prepare(tmp_path, monkeypatch)
    seed_journal(state, "proj", "sid-defect", DEFECT_JOURNAL)

    code = cli.main(["doctor", "--adapter", "dsh"])
    output = capsys.readouterr().out
    assert code == 0
    assert "journal      :" in output
    assert (
        "1 journal(s), 1 anchored, 2 finding(s), 0 malformed line(s), 0 unreadable"
        in output
    )


def test_doctor_journal_names_unanchored_child_journals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    seed_journal(
        state,
        "proj",
        "sid-child",
        ['{"type": "review_dispatch", "ts": "2026-12-07T00:00:00Z"}'],
    )

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0
    assert journal["journals"] == 1
    assert journal["anchored"] == 0
    assert journal["unanchored"] == ["sid-child"]
    assert journal["findings_total"] == 0
    # Unanchored journals are named in the block, never turned into a warning.
    assert not any(
        warning.startswith("journal lifecycle:") for warning in payload["warnings"]
    )


def test_doctor_journal_counts_malformed_lines_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    journal_path = seed_journal(state, "proj", "sid-malformed", CLEAN_JOURNAL)
    with journal_path.open("a", encoding="utf-8") as handle:
        handle.write("not a json line\n")

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0, payload["errors"]
    assert journal["malformed_lines"] == 1
    assert any("malformed line(s) skipped" in warning for warning in payload["warnings"])

    # Malformed lines are data quality, never a lifecycle error: strict stays 0.
    strict_code, strict = run_doctor(capsys, "--strict-journal")
    assert strict_code == 0, strict["errors"]
    assert strict["journal"]["malformed_lines"] == 1
    assert any("malformed line(s) skipped" in warning for warning in strict["warnings"])


def test_doctor_journal_work_finding_carries_the_g65_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    seed_journal(
        state,
        "proj",
        "sid-work",
        [
            '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}',
            '{"type": "session_end", "ts": "2026-12-07T00:00:01Z"}',
            '{"type": "commit", "ts": "2026-12-07T00:00:02Z"}',
        ],
    )

    code, payload = run_doctor(capsys)
    journal = payload["journal"]
    assert code == 0
    assert "work_outside_session" in journal_rules(journal)
    entry = next(
        warning
        for warning in payload["warnings"]
        if warning.startswith("journal lifecycle:")
    )
    assert "work_outside_session findings can include the G-65 allowance gap" in entry


def test_doctor_journal_has_no_ignore_list_for_the_known_anomaly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _home, state = prepare(tmp_path, monkeypatch)
    # Reuse the recorded known-anomaly session id: it must not be special-cased.
    seed_journal(
        state,
        "proj",
        "8d763b06-2970-477c-bff9-40d61e856854",
        [
            '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}',
            '{"type": "session_end", "ts": "2026-12-07T00:00:01Z", "source": "wrap-up"}',
            '{"type": "commit", "ts": "2026-12-07T00:00:02Z"}',
            '{"type": "session_end", "ts": "2026-12-07T00:00:03Z"}',
        ],
    )

    strict_code, strict = run_doctor(capsys, "--strict-journal")
    assert strict_code == 1
    assert "work_outside_session" in journal_rules(strict["journal"])


def test_doctor_reports_stale_antigravity_warm_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """F-06: doctor wires worker_identity.stale_worker_findings for adapter == 'antigravity'."""
    from pact_harness import paths
    from pact_harness.runtime import worker_identity

    _home, state = prepare(tmp_path, monkeypatch)
    root = paths.find_harness_root()
    assert root is not None
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    assert plugin is not None and plugin.is_dir()

    sock = state / "pact-harness" / "antigravity.sock"
    worker_identity.write_identity_record(sock, plugin)
    record_path = worker_identity.identity_record_path(sock)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["digest"] = "0" * 64
    record_path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(worker_identity, "_pid_owns_record", lambda _rec: True)

    code, payload = run_doctor(capsys, adapter="antigravity")
    assert code == 0, payload["errors"]
    assert payload["worker_identity"] is not None
    assert payload["worker_identity"]["findings"]
    assert any(
        item.startswith("stale_worker:") for item in payload["worker_identity"]["findings"]
    )
    assert any(item.startswith("stale_worker:") for item in payload["warnings"])


def test_doctor_antigravity_r15_n4_parity_matrix_rejects_renamed_registrations_events_and_flipped_applicability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R15-N4: `pact doctor --adapter antigravity` cross-checks actual event/registration/module identities and applicability, not just counts."""
    import copy

    from pact_harness import paths

    prepare(tmp_path, monkeypatch)
    real_root = paths.find_harness_root()
    assert real_root is not None
    fake_root = tmp_path / "fake-root-r15-n4"
    shutil.copytree(real_root / "docs" / "conformance", fake_root / "docs" / "conformance")
    (fake_root / "docs" / "platforms").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        real_root / "docs" / "platforms" / "antigravity.md",
        fake_root / "docs" / "platforms" / "antigravity.md",
    )
    shutil.copytree(real_root / "harness", fake_root / "harness")
    (fake_root / "python").symlink_to(real_root / "python", target_is_directory=True)
    (fake_root / "vendor").symlink_to(real_root / "vendor", target_is_directory=True)
    # Positive control: untouched real harness root passes doctor cleanly with parity_matrix populated,
    # and untouched fake_root also produces zero parity_matrix_invalid errors.
    code_real, payload_real = run_doctor(capsys, adapter="antigravity")
    assert code_real == 0, payload_real["errors"]
    assert payload_real["parity_matrix"] is not None

    monkeypatch.setattr(cli, "find_harness_root", lambda: fake_root)

    parity_file = fake_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    orig_matrix = json.loads(parity_file.read_text(encoding="utf-8"))

    _code_fake_ok, payload_fake_ok = run_doctor(capsys, adapter="antigravity")
    assert payload_fake_ok["parity_matrix"] is not None
    assert not any(
        err.startswith("parity_matrix_invalid:") for err in payload_fake_ok["errors"]
    ), payload_fake_ok["errors"]

    # (a) Renamed hook in `registrations` keeping total count (35) unchanged.
    mut_reg = copy.deepcopy(orig_matrix)
    mut_reg["registrations"][0]["hook"] = "forged_renamed_hook"
    parity_file.write_text(json.dumps(mut_reg, indent=2) + "\n", encoding="utf-8")
    code_reg, payload_reg = run_doctor(capsys, adapter="antigravity")
    assert code_reg == 1, payload_reg["errors"]
    assert payload_reg["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_invalid: registrations ")
        and "forged_renamed_hook" in err
        for err in payload_reg["errors"]
    ), payload_reg["errors"]

    # (b) Swapped `applicability` between a "run" and a "disable" module keeping 21/8 counts unchanged.
    mut_app = copy.deepcopy(orig_matrix)
    run_idx = next(i for i, row in enumerate(mut_app["modules"]) if row["applicability"] == "run")
    dis_idx = next(
        i for i, row in enumerate(mut_app["modules"]) if row["applicability"] == "disable"
    )
    run_mod = mut_app["modules"][run_idx]["module"]
    dis_mod = mut_app["modules"][dis_idx]["module"]
    mut_app["modules"][run_idx]["applicability"] = "disable"
    mut_app["modules"][dis_idx]["applicability"] = "run"
    parity_file.write_text(json.dumps(mut_app, indent=2) + "\n", encoding="utf-8")
    code_app, payload_app = run_doctor(capsys, adapter="antigravity")
    assert code_app == 1, payload_app["errors"]
    assert payload_app["parity_matrix"] is None
    assert any(
        f"parity_matrix_invalid: modules.{run_mod}.applicability=" in err
        for err in payload_app["errors"]
    ), payload_app["errors"]
    assert any(
        f"parity_matrix_invalid: modules.{dis_mod}.applicability=" in err
        for err in payload_app["errors"]
    ), payload_app["errors"]

    # (c) Renamed event in `events` keeping len(events)==13 and sum(registrations)==35 unchanged.
    mut_ev = copy.deepcopy(orig_matrix)
    mut_ev["events"][0]["event"] = "ForgedRenamedEvent"
    parity_file.write_text(json.dumps(mut_ev, indent=2) + "\n", encoding="utf-8")
    code_ev, payload_ev = run_doctor(capsys, adapter="antigravity")
    assert code_ev == 1, payload_ev["errors"]
    assert payload_ev["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_invalid: events contains unknown event(s):")
        and "ForgedRenamedEvent" in err
        for err in payload_ev["errors"]
    ), payload_ev["errors"]


def test_doctor_antigravity_r16_s1_n1_none_safe_reg_sort_and_sanitized_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R16-S1 + R16-N1: registration diff sorting handles mixed None/str matchers without TypeError and sanitizes ANSI in duplicate events/modules."""
    import copy

    from pact_harness import paths

    prepare(tmp_path, monkeypatch)
    real_root = paths.find_harness_root()
    assert real_root is not None
    fake_root = tmp_path / "fake-root-r16-s1-n1"
    shutil.copytree(real_root / "docs" / "conformance", fake_root / "docs" / "conformance")
    (fake_root / "docs" / "platforms").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        real_root / "docs" / "platforms" / "antigravity.md",
        fake_root / "docs" / "platforms" / "antigravity.md",
    )
    shutil.copytree(real_root / "harness", fake_root / "harness")
    (fake_root / "python").symlink_to(real_root / "python", target_is_directory=True)
    (fake_root / "vendor").symlink_to(real_root / "vendor", target_is_directory=True)
    monkeypatch.setattr(cli, "find_harness_root", lambda: fake_root)

    parity_file = fake_root / "docs" / "conformance" / "antigravity-parity-matrix.json"
    orig_matrix = json.loads(parity_file.read_text(encoding="utf-8"))

    # (a) R16-S1: two registrations sharing (event="PreToolUse", hook="same_hook") with
    #     matcher=None vs matcher="Bash" must sort cleanly without TypeError.
    mut_sort = copy.deepcopy(orig_matrix)
    mut_sort["registrations"][0]["event"] = "PreToolUse"
    mut_sort["registrations"][0]["hook"] = "same_hook"
    mut_sort["registrations"][0]["matcher"] = None
    mut_sort["registrations"][1]["event"] = "PreToolUse"
    mut_sort["registrations"][1]["hook"] = "same_hook"
    mut_sort["registrations"][1]["matcher"] = "Bash"
    parity_file.write_text(json.dumps(mut_sort, indent=2) + "\n", encoding="utf-8")
    code_sort, payload_sort = run_doctor(capsys, adapter="antigravity")
    assert code_sort == 1, payload_sort["errors"]
    assert payload_sort["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_invalid: registrations contains unexpected entry(ies):")
        and "PreToolUse:same_hook" in err
        for err in payload_sort["errors"]
    ), payload_sort["errors"]

    # (b) R16-N1: ANSI escape sequences in duplicate events and duplicate modules are stripped.
    mut_ansi = copy.deepcopy(orig_matrix)
    evil_event = "\x1b[31mEvilEvent\x1b[0m"
    evil_mod = "\x1b[31mEvilMod\x1b[0m"
    mut_ansi["events"][0]["event"] = evil_event
    mut_ansi["events"][1]["event"] = evil_event
    mut_ansi["modules"][0]["module"] = evil_mod
    mut_ansi["modules"][1]["module"] = evil_mod
    parity_file.write_text(json.dumps(mut_ansi, indent=2) + "\n", encoding="utf-8")
    code_ansi, payload_ansi = run_doctor(capsys, adapter="antigravity")
    assert code_ansi == 1, payload_ansi["errors"]
    assert payload_ansi["parity_matrix"] is None
    assert any(
        err.startswith("parity_matrix_invalid: events contains duplicate event(s):")
        for err in payload_ansi["errors"]
    ), payload_ansi["errors"]
    assert any(
        err.startswith("parity_matrix_invalid: modules contains duplicate module(s):")
        for err in payload_ansi["errors"]
    ), payload_ansi["errors"]
    for err in payload_ansi["errors"]:
        assert "\x1b" not in err, err


def test_doctor_antigravity_r17_n1_detects_non_sock_warm_socket_under_pact_harness_and_dedupes_sock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R17-N1: `pact doctor --adapter antigravity` surfaces stale_worker for custom non-.sock warmSocket under <state_root>/pact-harness and deduplicates .sock."""
    import subprocess
    import sys

    from pact_harness import paths
    from pact_harness.install.antigravity import install_antigravity
    from pact_harness.runtime import worker_identity

    home, state = prepare(tmp_path, monkeypatch)
    agy_cfg = Path(os.environ["ANTIGRAVITY_CONFIG_DIR"])
    agy_cfg.mkdir(parents=True, exist_ok=True)
    root = paths.find_harness_root()
    assert root is not None
    plugin = paths.resolve_plugin_root(env={}, harness_root=root)
    assert plugin is not None and plugin.is_dir()

    res = install_antigravity(
        plugin,
        scope="global",
        antigravity_home=agy_cfg,
        state_root=state,
        include_mcp=False,
        include_skills=False,
        home=home,
        env=os.environ,
    )
    cfg_path = res.plugin_dir / "pact-config.json"
    orig_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    worker_dir = state / worker_identity.WORKER_DIR
    worker_dir.mkdir(parents=True, exist_ok=True)
    non_sock = worker_dir / "ag-warm"
    dot_sock = worker_dir / "ag-abc.sock"

    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(non_sock), str(dot_sock)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # 1) Non-.sock warmSocket under <state_root>/pact-harness/ag-warm IS detected by doctor.
        worker_identity.identity_record_path(non_sock).write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "socket": str(non_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                    "plugin_root": str(plugin),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        cfg_path.write_text(
            json.dumps({**orig_cfg, "warmSocket": str(non_sock)}, indent=2) + "\n",
            encoding="utf-8",
        )
        code_non, payload_non = run_doctor(capsys, adapter="antigravity")
        assert code_non == 0, payload_non["errors"]
        non_matches = [
            item
            for item in payload_non["worker_identity"]["findings"]
            if item.startswith("stale_worker:") and str(non_sock) in item
        ]
        assert len(non_matches) == 1, payload_non["worker_identity"]
        assert any(
            w.startswith("stale_worker:") and str(non_sock) in w for w in payload_non["warnings"]
        ), payload_non["warnings"]

        # 2) .sock warmSocket under <state_root>/pact-harness/ag-abc.sock is deduplicated (emitted once).
        worker_identity.identity_record_path(non_sock).unlink(missing_ok=True)
        worker_identity.identity_record_path(dot_sock).write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "socket": str(dot_sock),
                    "digest": "0" * 64,
                    "pin": {"pact_version": "0.0.0", "commit": "deadbeef"},
                    "plugin_root": str(plugin),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        cfg_path.write_text(
            json.dumps({**orig_cfg, "warmSocket": str(dot_sock)}, indent=2) + "\n",
            encoding="utf-8",
        )
        code_dot, payload_dot = run_doctor(capsys, adapter="antigravity")
        assert code_dot == 0, payload_dot["errors"]
        dot_matches = [
            item
            for item in payload_dot["worker_identity"]["findings"]
            if item.startswith("stale_worker:") and str(dot_sock) in item
        ]
        assert len(dot_matches) == 1, payload_dot["worker_identity"]
        dot_warns = [
            w
            for w in payload_dot["warnings"]
            if w.startswith("stale_worker:") and str(dot_sock) in w
        ]
        assert len(dot_warns) == 1, payload_dot["warnings"]
    finally:
        proc.kill()
        proc.wait(timeout=10)
