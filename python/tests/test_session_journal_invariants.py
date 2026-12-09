"""The session journal's lifecycle invariant, checked in file order.

The historical defect this binds: `8d763b06` runs WORK after a
`source=wrap-up` `session_end` with no intervening `session_start` -- a session
that never really restarted resumed working after wrap-up. A monitor for that
defect is only honest if it does not also call the pinned vendor's NORMAL
lifecycle a defect, and the earlier revision of this module did exactly that.

What the vendor actually writes (measured from the pinned tree and the local
store, not guessed):

- Every SessionEnd hook writes one bare `session_end`
  (`hooks/session_end.py:1695-1697`) and then `cleanup_summary` AFTER it
  (`:1779-1790`).
- `/PACT:wrap-up` writes `session_end(source=wrap-up)` and then
  `session_consolidated` (`commands/wrap-up.md:161-171`); the later SessionEnd
  hook writes its own bare `session_end`. The vendor's own test calls
  `start -> wrap-up end -> bare end` "ends cleanly"
  (`tests/test_session_consolidated_integration.py:801-804`).
- `/PACT:wrap-up` branch C (PR exists but is not merged) writes
  `session_paused` AFTER the wrap-up `session_end` (`commands/wrap-up.md`
  branch C; event schema in `commands/pause.md:60-95`), and the later SessionEnd
  hook still writes its bare end plus `cleanup_summary`.
- Survey of the local store (11 session journals; the event type immediately
  after any `session_end`): `cleanup_summary` 28, `session_consolidated` 12,
  bare `session_end` 5, and exactly two singleton BOOKKEEPING events
  (`lifecycle_decision`, `task_metadata_snapshot`) -- these are canonical
  wrap-up tail, NOT the historical defect. The defect is WORK in the gap
  (commit / review / handoff / dispatch ...), and work after ANY close with no
  new start -- plain or wrap-up -- is the same failure class.
  No `session_paused` appears after an end in that store: branch C is rare, so
  absence from the sample is NOT evidence it is non-canonical; the documented
  branch is the authority here.

Normal wrap-up ALSO writes bookkeeping between the step-5 wrap-up end and the
SessionEnd hook's canonical bare end: /PACT:wrap-up steps 6-7 (Worktree Cleanup,
Task Audit) update tasks, which appends `lifecycle_decision` and
`task_metadata_snapshot`. Those two `BOOKKEEPING` types are canonical wrap-up
tail inside that gap; every other type there is work.

So the trailing set after a close is `{cleanup_summary, session_consolidated,
session_paused}` plus at most ONE bare `session_end` following a wrap-up end.
Any close -- plain or wrap-up -- is terminal for WORK classification: the
trailing set and that single canonical bare end (wrap-up only) are the allowed
tail, and only the wrap-up gap additionally tolerates `BOOKKEEPING`.
Trailing events are never findings. `session_paused` is tolerated after ANY
close, not only a terminal one: that is a deliberately conservative superset --
ONLY branch C is documented, and the unconditional tolerance is chosen to avoid
false positives. It is NOT a claim that a pause after a plain close is
vendor-canonical. Widen the trailing set only with evidence from the pinned
vendor or the store; do not relax the work rule to absorb an unknown event.

Rules emitted (the exact strings `check_lifecycle` returns):

- `session_start_while_open` -- a `session_start` arrived while the previous
  interval had no `session_end` yet AND its `source` is not a documented
  recovery source. The vendor records `source` on every start and documents
  `resume` / `compact` / `clear` / `fork` / `prompt` for starts that
  legitimately arrive with no preceding end (`protocols/pact-state-recovery.md`,
  session_start row; `hooks/session_init.py:2245-2255`). A `startup`, missing,
  `unknown`, or otherwise undocumented source while an interval is open remains
  a violation.
- `work_outside_session` -- a WORK event (not a lifecycle event, not in the
  trailing set, and -- inside a wrap-up gap only -- not in `BOOKKEEPING`)
  before any `session_start`, or after ANY close (plain or `source=wrap-up`)
  with no new `session_start`. Any close is terminal for work: the allowed tail
  is the trailing set (plus the single canonical bare end after a wrap-up end),
  and the two `BOOKKEEPING` types are canonical only inside the wrap-up gap;
  commits, reviews, handoffs, artifacts, variety assessments and dispatches are
  work in either gap. The 8d763b06 defect is work in the wrap-up gap; work
  resumed after a plain close with no new start is the same failure class.
- `duplicate_session_end` -- a close that is not the canonical single bare end
  following a wrap-up end: a second bare end for one start, a second wrap-up end,
  or any close after the interval already closed.
- `session_end_without_start` -- a `session_end` before any `session_start`;
  no canonical vendor sequence opens with an end (defensive rule).

SCOPE LIMIT -- ANCHORED JOURNALS ONLY: the pinned vendor writes
`session_start` only for a lead session (`hooks/session_init.py:2222-2228`,
"#877 lead-only write": a teammate/plain frame would append a phantom anchor to
a session journal it does not own). A child or teammate journal may therefore
legitimately contain no lifecycle anchor at all. The rules here apply to
ANCHORED journals -- those with at least one `session_start` OR `session_end`;
a lead journal whose start write failed but which carries an end is still
anchored and stays in rule findings. The opt-in live leg filters unanchored
journals out of rule findings and reports them by name as
`unanchored (child/teammate journal?) -- excluded from rule findings`; it does
not treat a missing start as a defect.

The checker is a test helper on purpose: the writers are vendor-owned and must
not be changed here. The synthetic fixtures own the FAIL/PASS semantics and run
on CI, including a committed fixture reproducing the 8d763b06 shape that MUST be
detected. The live-store leg is OPT-IN behind `PACT_JOURNAL_LIVE_STORE=1`
(below): it skips by default so the collected test count is reproducible; when
enabled it scans ANCHORED journals only, reports unanchored ones as excluded,
and asserts only that the known anomaly is still named -- never that a live
journal is clean, and never exact event counts that live use can drift.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

import pytest

from pact_harness import paths

#: The journal that carries the recorded lifecycle anomaly.
KNOWN_SESSION = "8d763b06-2970-477c-bff9-40d61e856854"

#: Opt-in gate for the machine-local live-store leg (default: skip).
LIVE_STORE_ENV = "PACT_JOURNAL_LIVE_STORE"
_LIVE_STORE_TRUTHY = frozenset({"1", "true", "yes", "on"})

#: The terminator the invariant treats as terminal.
WRAP_UP = "wrap-up"

#: Event types the vendor writes AFTER a close as part of normal completion.
#: `session_paused` covers wrap-up branch C (open PR), documented in the vendor
#: commands and tolerated after any close as a conservative superset -- see the
#: module docstring; this is not a claim that a plain-close pause is canonical.
TRAILING = frozenset({"cleanup_summary", "session_consolidated", "session_paused"})

LIFECYCLE = frozenset({"session_start", "session_end"})

#: Documented session_start sources that legitimately arrive with no prior end:
#: a compaction or crash-resume opens a start while the previous interval is
#: still open. See protocols/pact-state-recovery.md (session_start row).
RECOVERY_SOURCES = frozenset({"resume", "compact", "clear", "fork", "prompt"})

#: BOOKKEEPING event types the vendor writes INSIDE the terminal wrap-up gap,
#: i.e. after the wrap-up `session_end` and before the SessionEnd hook's
#: canonical bare end: /PACT:wrap-up steps 6-7 (Worktree Cleanup, Task Audit)
#: update tasks, which appends `lifecycle_decision` and `task_metadata_snapshot`.
#: They are canonical wrap-up tail. ONLY these two are -- dispatch/handoff/commit
#: types in the same gap remain work.
BOOKKEEPING = frozenset({"lifecycle_decision", "task_metadata_snapshot"})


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
    ever runs. A parsed object is only an event when its `type` is a STRING:
    `check_lifecycle` classifies by that field, and a list/dict type would raise
    on set membership. Every skipped line is returned as a `MalformedLine`
    (with a replacement-decoded preview when the bytes are not valid UTF-8) so
    the caller can report it -- blank lines are skipped silently, every other
    skip is recorded.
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
        if isinstance(parsed, dict) and isinstance(parsed.get("type"), str):
            events.append(parsed)
        else:
            malformed.append(MalformedLine(lineno, line[:120]))
    return events, malformed


def check_lifecycle(events: Iterable[Mapping[str, Any]]) -> list[Finding]:
    """Return every lifecycle-invariant violation in file order.

    The model follows the vendor's real completion shapes rather than a naive
    start..end containment: work inside an open interval is fine, the canonical
    trailing events are ignored, one bare end may canonically follow a wrap-up
    end, and work in a terminal wrap-up gap is the defect this exists to catch.
    """
    findings: list[Finding] = []
    start_exists = False  # a session_start has been seen at least once
    interval_open = False  # the latest session_start has no first close yet
    terminal = False  # the first close was source=wrap-up and no new start yet
    canonical_bare_after_wrap_up = False
    ends_since_start = {"bare": 0, "wrap-up": 0}

    for index, event in enumerate(events):
        kind = event.get("type")
        ts = event.get("ts")
        source = event.get("source")

        if kind == "session_start":
            if interval_open and source not in RECOVERY_SOURCES:
                findings.append(
                    Finding(
                        "session_start_while_open",
                        index,
                        ts,
                        f"session_start with source {source!r} while the previous interval had no end",
                    )
                )
            start_exists = True
            interval_open = True
            terminal = False
            canonical_bare_after_wrap_up = False
            ends_since_start = {"bare": 0, "wrap-up": 0}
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
                continue
            if source == WRAP_UP:
                ends_since_start["wrap-up"] += 1
                if not interval_open:
                    findings.append(
                        Finding(
                            "duplicate_session_end",
                            index,
                            ts,
                            "a wrap-up session_end after the interval already closed",
                        )
                    )
                interval_open = False
                terminal = True
                continue
            ends_since_start["bare"] += 1
            if interval_open:
                interval_open = False
                continue
            if terminal and not canonical_bare_after_wrap_up:
                # The vendor's SessionEnd hook writes exactly one bare end after
                # a wrap-up end. That one is canonical completion, not a defect.
                canonical_bare_after_wrap_up = True
                continue
            findings.append(
                Finding(
                    "duplicate_session_end",
                    index,
                    ts,
                    f"bare session_end {ends_since_start['bare']} for one session_start",
                )
            )
            continue

        if kind in TRAILING:
            # Normal completion writes these after the close.
            continue

        if not start_exists:
            findings.append(
                Finding(
                    "work_outside_session",
                    index,
                    ts,
                    f"{kind!r} before any session_start",
                )
            )
        elif not interval_open and terminal and not canonical_bare_after_wrap_up and kind in BOOKKEEPING:
            # Steps 6-7 of the vendor's wrap-up update tasks before SessionEnd
            # writes its bare end; that bookkeeping is canonical wrap-up tail.
            # A PLAIN close has no such allowance -- bookkeeping there is work.
            continue
        elif not interval_open:
            close = "terminal wrap-up" if terminal else "plain"
            findings.append(
                Finding(
                    "work_outside_session",
                    index,
                    ts,
                    f"{kind!r} after a {close} close with no new session_start",
                )
            )

    return findings


def session_journal_root() -> Path:
    """The supported pact-sessions root (PACT_HOME wins, else adapter default)."""
    return paths.resolve_state_root(adapter=None).path / "pact-sessions"


def session_journals() -> list[Path]:
    """Every session journal under the supported state root, or [] when absent.

    The root comes from `paths.resolve_state_root()` (PACT_HOME wins, otherwise
    the adapter default), never a hardcoded store path. The live layout is
    <state>/pact-sessions/<project-slug>/<session-id>/session-journal.jsonl. The
    result is the UNION of that shallow glob and a bounded recursive fallback,
    never an early return on the shallow hits: a store that carries journals in
    both layouts must surface all of them.
    """
    base = session_journal_root()
    if not base.is_dir():
        return []
    shallow = set(base.glob("*/*/session-journal.jsonl"))
    deep = {
        path
        for path in base.rglob("session-journal.jsonl")
        if len(path.relative_to(base).parts) <= 4
    }
    return sorted(shallow | deep)


#: Event types that anchor a journal as rule-checkable. A child/teammate
#: journal may legitimately contain none of these (session_start is a lead-only
#: vendor write, #877), so the live leg excludes unanchored journals from rules.
LIFECYCLE_ANCHORS = frozenset({"session_start", "session_end"})


def has_lifecycle_anchor(events: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a journal carries at least one lifecycle anchor event."""
    return any(event.get("type") in LIFECYCLE_ANCHORS for event in events)


def scan_journals(
    journals: Iterable[Path],
    *,
    base: Path,
) -> tuple[dict[str, list[Finding]], list[str], int]:
    """Scan ANCHORED journals only; return (findings, unanchored ids, malformed).

    The rules are scoped to anchored journals, identified by at least one
    session_start/session_end anchor. An unanchored journal (a child/teammate
    journal, which the vendor legitimately gives no session_start) gets NO rule
    findings; it is returned by name so the live leg can report it explicitly.

    Findings are keyed by the journal's FULL RELATIVE PARENT PATH under `base`
    (`path.relative_to(base).parent.as_posix()`), so shallow and deep layouts
    with the same session-directory name cannot overwrite each other. `base` is
    the scanned root (the live leg passes the pact-sessions root); a journal
    outside it raises rather than silently keying on an absolute path.
    """
    findings_by_session: dict[str, list[Finding]] = {}
    unanchored: list[str] = []
    malformed_total = 0
    for path in journals:
        events, malformed = read_journal(path)
        malformed_total += len(malformed)
        session = path.parent.name
        if not has_lifecycle_anchor(events):
            unanchored.append(session)
            continue
        # Key by the full relative parent path: a bare session id or a
        # two-level slug/session key collapses deep layouts (proj-a/nested/<sid>
        # vs proj-b/nested/<sid>) into one entry and silently overwrites.
        key = path.relative_to(base).parent.as_posix()
        findings_by_session[key] = check_lifecycle(events)
    return findings_by_session, unanchored, malformed_total


def _event(kind: str, ts: str = "2026-12-07T00:00:00Z", **fields: Any) -> dict[str, Any]:
    event: dict[str, Any] = {"type": kind, "ts": ts}
    event.update(fields)
    return event


def test_normal_session_passes() -> None:
    # Vendor sequence: SessionEnd hook writes a bare end, then cleanup_summary.
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:01Z"),
        _event("session_end", "2026-12-07T00:00:02Z"),
        _event("cleanup_summary", "2026-12-07T00:00:03Z"),
    ]

    assert check_lifecycle(events) == []


def test_normal_wrap_up_passes() -> None:
    # Vendor sequence: wrap-up end -> session_consolidated, then the SessionEnd
    # hook's bare end, then cleanup_summary. The vendor calls this "ends cleanly".
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:01Z"),
        _event("session_end", "2026-12-07T00:00:02Z", source=WRAP_UP),
        _event("session_consolidated", "2026-12-07T00:00:03Z"),
        _event("session_end", "2026-12-07T00:00:04Z"),
        _event("cleanup_summary", "2026-12-07T00:00:05Z"),
    ]

    assert check_lifecycle(events) == []

    # A wrap-up that ends but has not yet reached its SessionEnd hook is also
    # canonical (the bare end simply has not been written yet).
    still_open = events[:4]
    assert check_lifecycle(still_open) == []


def test_branch_c_wrap_up_with_open_pr_passes() -> None:
    # Vendor branch C (/PACT:wrap-up, PR not merged) writes session_paused AFTER
    # the wrap-up end (commands/wrap-up.md branch C; schema commands/pause.md:60-95).
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:01Z"),
        _event("session_end", "2026-12-07T00:00:02Z", source=WRAP_UP, pr_state="OPEN"),
        _event("session_consolidated", "2026-12-07T00:00:03Z"),
        _event("session_paused", "2026-12-07T00:00:04Z", pr_number=42),
        _event("session_end", "2026-12-07T00:00:05Z"),
        _event("cleanup_summary", "2026-12-07T00:00:06Z"),
    ]

    assert check_lifecycle(events) == []


def test_vendor_wrap_up_bookkeeping_in_the_terminal_gap_passes() -> None:
    # Vendor order: the step-5 wrap-up end is followed by steps 6-7 (Worktree
    # Cleanup, Task Audit), whose TaskUpdate calls append lifecycle_decision and
    # task_metadata_snapshot BEFORE the SessionEnd hook's canonical bare end.
    events = [
        _event("session_start", "2026-12-07T17:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T17:10:00Z"),
        _event("session_end", "2026-12-07T17:23:49Z", source=WRAP_UP),
        _event("session_consolidated", "2026-12-07T17:23:50Z"),
        _event("lifecycle_decision", "2026-12-07T17:24:00Z"),
        _event("task_metadata_snapshot", "2026-12-07T17:24:05Z"),
        _event("session_end", "2026-12-07T17:24:10Z"),
        _event("cleanup_summary", "2026-12-07T17:24:11Z"),
    ]

    assert check_lifecycle(events) == []


def test_known_8d763b06_shape_is_detected() -> None:
    # Committed synthetic reproduction of the historical defect: WORK resumes
    # after a terminal wrap-up end with no new start, before the later bare end.
    # The gap uses WORK types, not bookkeeping -- steps 6-7 bookkeeping is
    # canonical tail and must not mask the defect.
    events = [
        _event("session_start", "2026-12-07T17:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T17:10:00Z"),
        _event("session_end", "2026-12-07T17:23:49Z", source=WRAP_UP),
        _event("session_consolidated", "2026-12-07T17:23:50Z"),
        _event("commit", "2026-12-08T17:50:00Z"),
        _event("review_dispatch", "2026-12-08T17:51:00Z"),
        _event("session_end", "2026-12-08T17:56:36Z"),
        _event("cleanup_summary", "2026-12-08T17:56:37Z"),
    ]

    findings = check_lifecycle(events)

    assert [(finding.rule, finding.index) for finding in findings] == [
        ("work_outside_session", 4),
        ("work_outside_session", 5),
    ]
    # The canonical trailing bare end is NOT a duplicate, and the gap work is
    # not excused by the bookkeeping allowance.
    assert "duplicate_session_end" not in {finding.rule for finding in findings}


def test_work_after_plain_close_is_a_failure() -> None:
    # The cold-10 blind spot: work after a PLAIN close with no new start must
    # flag. Bookkeeping is tolerated only in the WRAP-UP gap, so a
    # lifecycle_decision here is work, not canonical tail.
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:01Z"),
        _event("session_end", "2026-12-07T00:00:02Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:03Z"),
        _event("cleanup_summary", "2026-12-07T00:00:04Z"),
    ]

    findings = check_lifecycle(events)

    assert [(finding.rule, finding.index) for finding in findings] == [
        ("work_outside_session", 3)
    ]


def test_work_before_any_start_is_a_failure() -> None:
    events = [
        _event("lifecycle_decision", "2026-12-07T00:00:00Z"),
        _event("session_start", "2026-12-07T00:00:01Z"),
    ]

    findings = check_lifecycle(events)

    assert [(finding.rule, finding.index) for finding in findings] == [
        ("work_outside_session", 0)
    ]


def test_absent_source_start_while_open_is_a_failure() -> None:
    # A start with no source is recorded as 'startup' by the vendor: a new
    # session while the previous interval is still open is the violation.
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("session_start", "2026-12-07T00:00:01Z"),
    ]

    rules = {finding.rule for finding in check_lifecycle(events)}

    assert "session_start_while_open" in rules


def test_startup_start_while_open_is_a_failure() -> None:
    events = [
        _event("session_start", "2026-12-07T00:00:00Z", source="startup"),
        _event("session_start", "2026-12-07T00:00:01Z", source="startup"),
    ]

    rules = {finding.rule for finding in check_lifecycle(events)}

    assert "session_start_while_open" in rules


def test_resume_start_while_open_passes() -> None:
    # The vendor documents that a resume/compaction start arrives with no
    # preceding session_end (protocols/pact-state-recovery.md: session_start
    # source resume/compact/clear/fork/prompt), so it is a legitimate recovery.
    events = [
        _event("session_start", "2026-12-07T00:00:00Z", source="startup"),
        _event("session_start", "2026-12-07T00:00:01Z", source="resume"),
        _event("lifecycle_decision", "2026-12-07T00:00:02Z"),
    ]

    assert check_lifecycle(events) == []


def test_compact_start_while_open_passes() -> None:
    events = [
        _event("session_start", "2026-12-07T00:00:00Z", source="startup"),
        _event("session_start", "2026-12-07T00:00:01Z", source="compact"),
    ]

    assert check_lifecycle(events) == []


def test_journal_locator_unions_shallow_and_deep(monkeypatch, tmp_path: Path) -> None:
    state = tmp_path / "state"
    shallow = state / "pact-sessions" / "proj" / "sid-shallow" / "session-journal.jsonl"
    deep = state / "pact-sessions" / "proj" / "nested" / "sid-deep" / "session-journal.jsonl"
    for path in (shallow, deep):
        path.parent.mkdir(parents=True)
        path.write_text("", encoding="utf-8")
    monkeypatch.setenv("PACT_HOME", str(state))

    found = session_journals()

    assert shallow in found
    assert deep in found


def test_two_bare_ends_is_a_failure() -> None:
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("session_end", "2026-12-07T00:00:01Z"),
        _event("session_end", "2026-12-07T00:00:02Z"),
        _event("cleanup_summary", "2026-12-07T00:00:03Z"),
    ]

    findings = check_lifecycle(events)

    assert [(finding.rule, finding.index) for finding in findings] == [
        ("duplicate_session_end", 2)
    ]


def test_two_wrap_up_ends_is_a_failure() -> None:
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("session_end", "2026-12-07T00:00:01Z", source=WRAP_UP),
        _event("session_end", "2026-12-07T00:00:02Z", source=WRAP_UP),
    ]

    findings = check_lifecycle(events)

    assert "duplicate_session_end" in {finding.rule for finding in findings}


def test_end_before_any_start_is_a_failure() -> None:
    events = [
        _event("session_end", "2026-12-07T00:00:00Z"),
        _event("session_start", "2026-12-07T00:00:01Z"),
    ]

    findings = check_lifecycle(events)

    assert "session_end_without_start" in {finding.rule for finding in findings}


def test_start_end_start_end_passes() -> None:
    events = [
        _event("session_start", "2026-12-07T00:00:00Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:01Z"),
        _event("session_end", "2026-12-07T00:00:02Z"),
        _event("cleanup_summary", "2026-12-07T00:00:03Z"),
        _event("session_start", "2026-12-07T00:00:04Z"),
        _event("lifecycle_decision", "2026-12-07T00:00:05Z"),
        _event("session_end", "2026-12-07T00:00:06Z"),
        _event("cleanup_summary", "2026-12-07T00:00:07Z"),
    ]

    assert check_lifecycle(events) == []


def test_scan_journals_keys_collide_free_across_slugs(tmp_path: Path) -> None:
    slug_a = tmp_path / "state" / "pact-sessions" / "slug-a" / "sid-dup" / "session-journal.jsonl"
    slug_b = tmp_path / "state" / "pact-sessions" / "slug-b" / "sid-dup" / "session-journal.jsonl"
    for path in (slug_a, slug_b):
        path.parent.mkdir(parents=True)
        path.write_text(
            '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}\n'
            '{"type": "lifecycle_decision", "ts": "2026-12-07T00:00:01Z"}\n'
            '{"type": "session_end", "ts": "2026-12-07T00:00:02Z"}\n'
            '{"type": "commit", "ts": "2026-12-07T00:00:03Z"}\n',
            encoding="utf-8",
        )

    findings, unanchored, malformed_total = scan_journals(
        [slug_a, slug_b], base=tmp_path / "state" / "pact-sessions"
    )

    assert unanchored == []
    assert set(findings) == {"slug-a/sid-dup", "slug-b/sid-dup"}
    for key in findings:
        assert [finding.rule for finding in findings[key]] == ["work_outside_session"]
    assert malformed_total == 0


def test_scan_journals_handles_deep_layout_collisions(tmp_path: Path) -> None:
    base = tmp_path / "state" / "pact-sessions"
    deep_a = base / "proj-a" / "nested" / "sid-deep" / "session-journal.jsonl"
    deep_b = base / "proj-b" / "nested" / "sid-deep" / "session-journal.jsonl"
    for path in (deep_a, deep_b):
        path.parent.mkdir(parents=True)
        path.write_text(
            '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}\n'
            '{"type": "session_end", "ts": "2026-12-07T00:00:01Z"}\n'
            '{"type": "commit", "ts": "2026-12-07T00:00:02Z"}\n',
            encoding="utf-8",
        )

    findings, unanchored, malformed_total = scan_journals([deep_a, deep_b], base=base)

    assert unanchored == []
    assert set(findings) == {
        "proj-a/nested/sid-deep",
        "proj-b/nested/sid-deep",
    }
    for key in findings:
        assert [finding.rule for finding in findings[key]] == ["work_outside_session"]
    assert malformed_total == 0


def test_unanchored_journal_is_excluded_from_rule_findings(tmp_path: Path) -> None:
    anchored = tmp_path / "proj" / "sid-lead" / "session-journal.jsonl"
    unanchored = tmp_path / "proj" / "sid-child" / "session-journal.jsonl"
    anchored.parent.mkdir(parents=True)
    unanchored.parent.mkdir(parents=True)
    anchored.write_text(
        '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}\n'
        '{"type": "session_end", "ts": "2026-12-07T00:00:01Z"}\n',
        encoding="utf-8",
    )
    unanchored.write_text(
        '{"type": "review_dispatch", "ts": "2026-12-07T00:00:00Z"}\n',
        encoding="utf-8",
    )

    # Proof the exclusion is real: without the anchor filter this journal WOULD
    # be flagged as work before any start.
    raw_events, _ = read_journal(unanchored)
    assert check_lifecycle(raw_events)

    findings, unanchored_ids, malformed_total = scan_journals(
        [anchored, unanchored], base=tmp_path
    )

    assert unanchored_ids == ["sid-child"]
    assert "sid-child" not in findings
    assert findings["proj/sid-lead"] == []
    assert malformed_total == 0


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


def test_non_string_type_line_is_recorded_as_malformed(tmp_path: Path) -> None:
    journal = tmp_path / "session-journal.jsonl"
    journal.write_text(
        '{"type": "session_start", "ts": "2026-12-07T00:00:00Z"}\n'
        '{"type": ["session_start"], "ts": "2026-12-07T00:00:01Z"}\n'
        '{"type": "session_end", "ts": "2026-12-07T00:00:02Z"}\n',
        encoding="utf-8",
    )

    events, malformed = read_journal(journal)

    assert [event["type"] for event in events] == ["session_start", "session_end"]
    assert len(malformed) == 1
    assert malformed[0].lineno == 2
    assert check_lifecycle(events) == []


def _live_store_enabled() -> bool:
    return (os.environ.get(LIVE_STORE_ENV) or "").strip().lower() in _LIVE_STORE_TRUTHY


def test_live_store_opt_in_names_the_known_anomaly() -> None:
    # OPT-IN: this leg reads a machine-local store and skips by default so the
    # reproducible collected/passing count is stable. Enable with
    # PACT_JOURNAL_LIVE_STORE=1; it asserts anomaly PRESENCE, never cleanliness
    # and never exact counts (live use can append and rotate).
    if not _live_store_enabled():
        pytest.skip(f"opt-in leg: set {LIVE_STORE_ENV}=1 to scan the local journal store")

    journals = session_journals()
    if not journals:
        pytest.skip(f"no PACT session journal store under {session_journal_root()}")

    findings_by_session, unanchored, malformed_total = scan_journals(
        journals, base=session_journal_root()
    )
    unanchored_note = (
        "unanchored (child/teammate journal?) -- excluded from rule findings: "
        f"{sorted(unanchored)}"
    )

    findings_map = {
        session: sorted({finding.rule for finding in findings})
        for session, findings in findings_by_session.items()
        if findings
    }
    print(f"[{LIVE_STORE_ENV}] findings map: {findings_map}")
    print(f"[{LIVE_STORE_ENV}] {unanchored_note}")

    known_key = next(
        (key for key in findings_by_session if key.endswith(f"/{KNOWN_SESSION}")),
        None,
    )
    known = findings_by_session.get(known_key) if known_key else None
    if known is None:
        pytest.skip(f"known anomalous session {KNOWN_SESSION} absent from the local store")

    # Report, not cleanliness: the map above is informational, and this leg only
    # pins that the KNOWN anomaly is still named.
    assert "work_outside_session" in {finding.rule for finding in known}, (
        f"the known {KNOWN_SESSION} anomaly (work after a terminal wrap-up with no "
        f"new start) is no longer reported; findings={known[:4]}; "
        f"findings map: {findings_map}; {unanchored_note}; "
        f"malformed lines skipped across the store: {malformed_total}"
    )
