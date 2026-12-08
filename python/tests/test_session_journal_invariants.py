"""The session journal's lifecycle invariant, checked in file order.

Observed defect this binds: `8d763b06` carries 5 `session_end` events for 3
`session_start` events, today's activity follows a `source=wrap-up` end with no
start after it, and a second end arrives after that wrap-up end. Consumers
(state recovery, `wrap_up_closed`, `check_unpaused_pr`, the backlog anchor) all
assume a start/end interval; nothing checked it.

Invariant, stated for the checker below:

1. a `session_end` with no open `session_start` is a finding;
2. more than one `session_end` per `session_start` is a finding;
3. `source=wrap-up` is terminal: further lifecycle or writing events after it,
   until a new `session_start`, are findings;
4. every non-lifecycle event must sit inside an open interval.

The checker is a test helper on purpose: the writers are vendor-owned and must
not be changed here. Fixtures own the FAIL/PASS semantics; the real-journal case
only asserts that the known `8d763b06` anomaly is *detected and named* -- it
never asserts that a live journal is clean.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import pytest

#: Machine-local session journals; absent on CI and other machines (test skips).
SESSIONS_ROOT = Path("/Users/mj/.pact/pact-sessions/pact-harness")

#: The journal that carries the recorded lifecycle anomaly.
KNOWN_SESSION = "8d763b06-2970-477c-bff9-40d61e856854"

#: The terminator the invariant treats as terminal.
WRAP_UP = "wrap-up"


@dataclass(frozen=True)
class Finding:
    """One violated lifecycle rule, located by file order."""

    rule: str
    index: int
    ts: str | None
    detail: str


def read_journal(path: Path) -> list[dict[str, Any]]:
    """Read a journal in file order.

    A live session may be mid-append, so a torn final line is tolerated and
    dropped -- a partial write is not an invariant violation. Malformed lines
    before the tail still raise: silently skipping them would hide corruption.
    """
    events: list[dict[str, Any]] = []
    lines = path.read_text(encoding="utf-8").splitlines()
    for position, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            if position == len(lines) - 1:
                break
            raise
    return events


def check_lifecycle(events: Iterable[Mapping[str, Any]]) -> list[Finding]:
    """Return every lifecycle-invariant violation in file order."""
    findings: list[Finding] = []
    start_exists = False  # a session_start has been seen at least once
    interval_open = False  # the latest session_start has no session_end yet
    ends_since_start = 0
    terminal = False  # the latest close was source=wrap-up

    for index, event in enumerate(events):
        kind = event.get("type")
        ts = event.get("ts")
        source = event.get("source")

        if kind == "session_start":
            if interval_open:
                findings.append(
                    Finding(
                        "session_start_while_open",
                        index,
                        ts,
                        "a new session_start arrived before the previous interval ended",
                    )
                )
            start_exists = True
            interval_open = True
            ends_since_start = 0
            terminal = False
            continue

        if kind == "session_end":
            if not start_exists:
                findings.append(
                    Finding(
                        "session_end_without_start",
                        index,
                        ts,
                        "session_end with no preceding session_start",
                    )
                )
            else:
                if terminal:
                    findings.append(
                        Finding(
                            "session_end_after_wrap_up",
                            index,
                            ts,
                            "session_end after a terminal wrap-up close and no new start",
                        )
                    )
                ends_since_start += 1
                if ends_since_start > 1:
                    findings.append(
                        Finding(
                            "double_session_end",
                            index,
                            ts,
                            f"session_end {ends_since_start} for one session_start",
                        )
                    )
            interval_open = False
            if source == WRAP_UP:
                terminal = True
            continue

        if not interval_open:
            rule = "activity_after_wrap_up" if terminal else "activity_outside_session"
            findings.append(
                Finding(rule, index, ts, f"{kind!r} outside a session_start..session_end interval")
            )

    return findings


def journal_of(session: str) -> Path:
    return SESSIONS_ROOT / session / "session-journal.jsonl"


def test_end_without_start_is_a_failure() -> None:
    events = [
        {"type": "lifecycle_decision", "ts": "2026-12-07T00:00:00Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:01Z"},
    ]

    rules = {finding.rule for finding in check_lifecycle(events)}

    assert "session_end_without_start" in rules
    assert "activity_outside_session" in rules


def test_double_end_for_one_start_is_a_failure() -> None:
    events = [
        {"type": "session_start", "ts": "2026-12-07T00:00:00Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:01Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:02Z"},
    ]

    rules = [finding.rule for finding in check_lifecycle(events)]

    assert "double_session_end" in rules


def test_start_end_start_end_passes() -> None:
    events = [
        {"type": "session_start", "ts": "2026-12-07T00:00:00Z"},
        {"type": "lifecycle_decision", "ts": "2026-12-07T00:00:01Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:02Z"},
        {"type": "session_start", "ts": "2026-12-07T00:00:03Z"},
        {"type": "lifecycle_decision", "ts": "2026-12-07T00:00:04Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:05Z"},
    ]

    assert check_lifecycle(events) == []


def test_real_journals_name_the_known_anomaly() -> None:
    if not SESSIONS_ROOT.is_dir():
        pytest.skip(f"no session journals on this machine: {SESSIONS_ROOT}")
    known = journal_of(KNOWN_SESSION)
    if not known.is_file():
        pytest.skip(f"known anomalous journal absent: {known}")

    findings_by_session = {
        path.parent.name: check_lifecycle(read_journal(path))
        for path in sorted(SESSIONS_ROOT.glob("*/session-journal.jsonl"))
    }

    known_events = read_journal(known)
    starts = [event for event in known_events if event.get("type") == "session_start"]
    ends = [event for event in known_events if event.get("type") == "session_end"]
    assert (len(starts), len(ends)) == (3, 5)

    known_findings = findings_by_session[KNOWN_SESSION]
    assert any(
        finding.rule == "session_end_after_wrap_up"
        and finding.ts == "2026-12-08T17:56:36Z"
        for finding in known_findings
    ), known_findings
    assert {finding.rule for finding in known_findings} >= {
        "double_session_end",
        "session_end_after_wrap_up",
    }
