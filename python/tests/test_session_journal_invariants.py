"""The session journal's lifecycle invariant, checked in file order.

Observed defect this binds: `8d763b06` carries 5 `session_end` events for 3
`session_start` events, today's activity follows a `source=wrap-up` end with no
start after it, and a second end arrives after that wrap-up end. Consumers
(state recovery, `wrap_up_closed`, `check_unpaused_pr`, the backlog anchor) all
assume a start/end interval; nothing checked it.

Invariant, stated for the checker below:

1. every `session_end` must belong to an interval opened by a `session_start`;
2. at most one `session_end` is allowed per `session_start`;
3. `source=wrap-up` is terminal: further lifecycle or writing events after it,
   until a new `session_start`, are findings;
4. every non-lifecycle event must sit inside an open interval.

Emitted rule names (the exact strings `check_lifecycle` returns):

- `session_start_while_open` -- a `session_start` arrived while the previous
  interval was still open (no `session_end` yet).
- `session_end_without_start` -- a `session_end` seen before any
  `session_start`; only this case is reported as "without start".
- `double_session_end` -- a second or later `session_end` for the same
  `session_start`, i.e. an end that arrives after the interval already closed.
- `session_end_after_wrap_up` -- a `session_end` while the last close was
  `source=wrap-up` and no new `session_start` has arrived. This deliberately
  OVERLAPS `double_session_end` on the same event: the event is reported under
  both names because it violates both rules, and callers should expect both.
- `activity_after_wrap_up` -- a non-lifecycle event after a terminal
  `source=wrap-up` close with no new `session_start`.
- `activity_outside_session` -- a non-lifecycle event outside any open
  interval when the last close was not a wrap-up (or when no interval has been
  opened at all).

The checker is a test helper on purpose: the writers are vendor-owned and must
not be changed here. The synthetic fixtures own the FAIL/PASS semantics for all
six emitted rule names, so they run on CI; the real-journal case is supplemental,
locates the store through the supported resolver (PACT_HOME), and only asserts
that the known `8d763b06` anomaly is *detected and named* -- it never asserts
that a live journal is clean, and it never depends on exact event counts that
live use can drift.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import pytest

from pact_harness import paths

#: The journal that carries the recorded lifecycle anomaly.
KNOWN_SESSION = "8d763b06-2970-477c-bff9-40d61e856854"

#: The anomaly the real-journal case must keep naming.
KNOWN_ANOMALY_RULE = "session_end_after_wrap_up"
KNOWN_ANOMALY_TS = "2026-12-08T17:56:36Z"

#: The terminator the invariant treats as terminal.
WRAP_UP = "wrap-up"


@dataclass(frozen=True)
class Finding:
    """One violated lifecycle rule, located by file order."""

    rule: str
    index: int
    ts: str | None
    detail: str


@dataclass(frozen=True)
class MalformedLine:
    """A journal line that is not a JSON object, recorded rather than raised."""

    lineno: int
    preview: str


def read_journal(path: Path) -> tuple[list[dict[str, Any]], list[MalformedLine]]:
    """Read a journal in file order, recording malformed lines instead of raising.

    A live session may be mid-append, and a partly-written, torn-byte or
    hand-damaged line must not make the supplemental regression unusable. The
    file is read as BYTES and each physical line is decoded strictly, so a torn
    multi-byte sequence becomes a recorded `MalformedLine` here instead of
    raising `UnicodeDecodeError` out of `read_text()` before the JSON handling
    ever runs. Every skipped line is returned as a `MalformedLine` (with a
    replacement-decoded preview when the bytes are not valid UTF-8) so the
    caller can report it; skipping is recorded, never silent.
    """
    events: list[dict[str, Any]] = []
    malformed: list[MalformedLine] = []
    for lineno, raw in enumerate(path.read_bytes().splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError:
            malformed.append(
                MalformedLine(lineno, raw.decode("utf-8", errors="replace")[:120])
            )
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            malformed.append(MalformedLine(lineno, line[:120]))
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
        else:
            malformed.append(MalformedLine(lineno, line[:120]))
    return events, malformed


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


def session_journals() -> list[Path]:
    """Every session journal under the supported state root, or [] when absent.

    The root comes from `paths.resolve_state_root()` (PACT_HOME wins, otherwise
    the adapter default), never a hardcoded store path. The live layout is
    <state>/pact-sessions/<project-slug>/<session-id>/session-journal.jsonl; if a
    store uses a deeper shape, a bounded recursive fallback still finds it.
    """
    base = paths.resolve_state_root(adapter=None).path / "pact-sessions"
    if not base.is_dir():
        return []
    shallow = sorted(base.glob("*/*/session-journal.jsonl"))
    if shallow:
        return shallow
    return sorted(
        path
        for path in base.rglob("session-journal.jsonl")
        if len(path.relative_to(base).parts) <= 4
    )


def test_start_while_open_is_a_failure() -> None:
    events = [
        {"type": "session_start", "ts": "2026-12-07T00:00:00Z"},
        {"type": "session_start", "ts": "2026-12-07T00:00:01Z"},
    ]

    rules = {finding.rule for finding in check_lifecycle(events)}

    assert "session_start_while_open" in rules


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


def test_end_after_wrap_up_is_a_failure() -> None:
    events = [
        {"type": "session_start", "ts": "2026-12-07T00:00:00Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:01Z", "source": WRAP_UP},
        {"type": "session_end", "ts": "2026-12-07T00:00:02Z"},
    ]

    rules = [finding.rule for finding in check_lifecycle(events)]

    assert "session_end_after_wrap_up" in rules


def test_activity_after_wrap_up_is_a_failure() -> None:
    events = [
        {"type": "session_start", "ts": "2026-12-07T00:00:00Z"},
        {"type": "session_end", "ts": "2026-12-07T00:00:01Z", "source": WRAP_UP},
        {"type": "lifecycle_decision", "ts": "2026-12-07T00:00:02Z"},
    ]

    rules = [finding.rule for finding in check_lifecycle(events)]

    assert "activity_after_wrap_up" in rules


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


def test_torn_utf8_line_is_recorded_as_malformed(tmp_path: Path) -> None:
    # read_journal must survive a torn multi-byte sequence: it is a recorded
    # malformed line, not an exception that errors out the supplemental leg.
    journal = tmp_path / "session-journal.jsonl"
    journal.write_bytes(
        b'{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}\n'
        b'\xff\xfe{"type": "torn", "ts": "2026-12-07T00:00:01Z"}\n'
        b'{"type": "session_end", "ts": "2026-12-07T00:00:02Z"}\n'
    )

    events, malformed = read_journal(journal)

    assert [event["type"] for event in events] == ["session_start", "session_end"]
    assert len(malformed) == 1
    assert malformed[0].lineno == 2
    assert "\ufffd" in malformed[0].preview
    assert check_lifecycle(events) == []


def test_real_journals_name_the_known_anomaly() -> None:
    journals = session_journals()
    if not journals:
        pytest.skip(f"no PACT session journal store under {paths.resolve_state_root(adapter=None).path}")

    findings_by_session: dict[str, list[Finding]] = {}
    malformed_total = 0
    for path in journals:
        events, malformed = read_journal(path)
        findings_by_session[path.parent.name] = check_lifecycle(events)
        malformed_total += len(malformed)

    known = findings_by_session.get(KNOWN_SESSION)
    if known is None:
        pytest.skip(f"known anomalous session {KNOWN_SESSION} absent from the local store")

    assert any(
        finding.rule == KNOWN_ANOMALY_RULE and finding.ts == KNOWN_ANOMALY_TS
        for finding in known
    ), (
        f"known anomaly ({KNOWN_ANOMALY_RULE} @ {KNOWN_ANOMALY_TS}) not reported for "
        f"{KNOWN_SESSION}; findings={known[:4]}; "
        f"malformed lines skipped across the store: {malformed_total}"
    )
