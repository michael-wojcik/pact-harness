"""Doctor lifecycle, agent-memory and wake-ledger surface (P4 R2/R3/R6)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pact_harness import cli


def prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    state = tmp_path / "state"
    memory = home / ".claude" / "agent-memory"
    (memory / "PACT-pact-architect").mkdir(parents=True)
    (memory / "PACT-pact-architect" / "MEMORY.md").write_text("# architect\n", encoding="utf-8")
    (memory / "PACT-pact-coder").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PACT_HOME", str(state))
    monkeypatch.delenv("PACT_TEST_MEMORY_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home, state


def doctor_json(capsys: pytest.CaptureFixture[str]) -> dict:
    code = cli.main(["doctor", "--json"])
    assert code == 0
    return json.loads(capsys.readouterr().out)


def write_ledger(state: Path, lines: list[str]) -> Path:
    path = state / "pact-harness" / "wake-ledger.jsonl"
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
    assert ledger["path"] == str(state / "pact-harness" / "wake-ledger.jsonl")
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
    assert ledger["path"] == str(state / "pact-harness" / "wake-ledger.jsonl")
    assert ledger["unconfirmed_count"] == 3
    assert len(ledger["unconfirmed"]) == 3
    assert [entry["to"] for entry in ledger["stale_unconfirmed"]] == ["edge-901"]
    assert ledger["stale_unconfirmed"][0]["age_seconds"] == 901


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
    code = cli.main(["doctor"])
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
    assert "unsupported" in lifecycle["precompact"]
    assert "/compact" in lifecycle["compact"] and "human" in lifecycle["compact"]


def test_text_lines_name_lifecycle_ledger_and_memory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    prepare(tmp_path, monkeypatch)
    code = cli.main(["doctor"])
    assert code == 0
    output = capsys.readouterr().out
    assert "lifecycle    :" in output
    assert "wake ledger  :" in output
    assert "agent memory :" in output
