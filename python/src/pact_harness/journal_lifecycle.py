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

G-69 SCOPE -- THE RULES ASSUME A COMPLETE ANCHOR STREAM: `check_lifecycle`
is defined over a stream in which every working interval opens with a
`session_start` and closes with at most one `session_end`. The LIVE store's
stream is incomplete: the vendor writes `session_start` on the normal lead path
(#877), but an adoption can lose or skip that write; `session_end` is NOT
lead-only (no frame guard; a phantom close is vendor-permitted); and headless
DSH delivers SessionEnd at most once (G-51). An adoption can therefore resume a
lead session whose journal ends in a close with no new start. The live-store
findings are therefore adjudicated EXPECTED host/vendor patterns, not defects
(G-69); 45 findings in the later 1,343-finding re-scan (the registered P8 scan
recorded 1,301) have no later anchor and are unverifiable rather than proven
expected. The adjudication criterion -- a later `session_start` exists -- cannot
discriminate the recorded `8d763b06` defect: that shape is observationally
identical to normal multi-arc operation, so the committed defect fixture stays
RED as the capability guard, not as proof the shape is expected. The bridge now
synthesizes the missing start at adoption (`source=adopted`,
`synthesized=true`; `adapters/dsh/lib/reconcile.js`), so the stream is complete
from that adoption forward; historical journals are not retroactively repaired.
The production consumer (`pact doctor`) stays INFORMATIONAL; `--strict-journal`
must not be run against the live store -- it is meaningful only over a complete
anchor stream (the synthetic fixtures and the lanes).

The synthesized start also satisfies the vendor's liveness predicate
(`hooks/shared/pact_context.py` `_last_lifecycle_event`/`_is_live`): the adopted
session reads LIVE until G-51 reconciles the lost end. That flips team realign
and resume-census consumers toward skipping this session. The direction is
fail-safe -- a live session is skipped rather than realigned or re-adopted -- but
it is a cross-consumer effect of this repair, so it is declared here rather than
left implicit.

The checker is a test helper on purpose: the writers are vendor-owned and must
not be changed here. The synthetic fixtures own the FAIL/PASS semantics and run
on CI, including a committed fixture reproducing the 8d763b06 shape that MUST be
detected. The live-store leg is OPT-IN behind `PACT_JOURNAL_LIVE_STORE=1`
(below): it skips by default so the collected test count is reproducible; when
enabled it scans ANCHORED journals only, reports unanchored ones as excluded,
and asserts only that the known anomaly is still named -- never that a live
journal is clean, and never exact event counts that live use can drift.

P8 extraction note: the model now has a production consumer (pact doctor
and its --strict-journal flag, G-61). The placement sentence above describes the
P7 test-helper stance; the module below is the production home and the test
suite is its RED-control surface.
"""


from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import paths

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


@dataclass(frozen=True, slots=True)
class Finding:
    """One violated lifecycle rule, located by file order."""

    rule: str
    index: int
    ts: str | None
    detail: str


@dataclass(frozen=True, slots=True)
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
            # COLD-B1: a journal is valid JSON, so source can be any JSON value;
            # membership in a frozenset hashes it, and an unhashable value (a
            # list/dict) raised TypeError through the production consumer. A
            # non-string source is never a documented recovery source and must
            # not be hashed; the existing rule still surfaces it as data (the
            # finding detail keeps the repr).
            if interval_open and not (
                isinstance(source, str) and source in RECOVERY_SOURCES
            ):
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


def default_pact_sessions_root() -> Path:
    """The supported pact-sessions root (PACT_HOME wins, else the adapter default).

    The convenience locator kept for the test module opt-in live leg; a
    production caller passes its own pact-sessions root to session_journals().
    The root follows the DETECTED adapter default instead of assuming the
    non-Claude-Code root: a Claude Code install keeps its store under
    CLAUDE_CONFIG_DIR or ~/.claude, and the old f(adapter=None) form resolved to
    ~/.pact and silently skipped that store (COLD-N3).

    Residual: an unmarked environment detects as the portable adapter, which
    resolves to ~/.pact; a Claude Code shell that exports neither
    CLAUDE_PLUGIN_ROOT nor CLAUDE_CONFIG_DIR is outside this locator's reach.
    """
    from .adapters.registry import detect_adapter

    return paths.resolve_state_root(adapter=detect_adapter()).path / "pact-sessions"


def session_journals(pact_sessions_root: Path) -> list[Path]:
    """Every session journal under one pact-sessions root, or [] when absent.

    The live layout is <root>/<project-slug>/<session-id>/session-journal.jsonl.
    The result is the UNION of that shallow glob and a bounded recursive fallback,
    never an early return on the shallow hits: a store that carries journals in
    both layouts must surface all of them.

    An UNLISTABLE root is not "no journals": it raises OSError, so the doctor's
    scan-failure path reports scanned=false and the failure stays visible
    (warning by default, error under --strict-journal). A genuinely missing root
    still returns [] and reads as an empty store.

    Declared residual: a SUBDIRECTORY listing failure under a listable root can
    still be swallowed by Path.glob/rglob, so a partial store can under-report
    while scanned stays true. The bounded-depth/symlink traversal semantics are
    frozen; this fix covers the root only.
    """
    base = Path(pact_sessions_root)
    if not base.is_dir():
        return []
    try:
        os.listdir(base)
    except OSError as exc:
        raise OSError(f"cannot list the journal store {base}: {exc}") from exc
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


@dataclass(frozen=True, slots=True)
class JournalScan:
    """One scan over a set of journals, keyed by relative parent path."""

    findings: Mapping[str, tuple[Finding, ...]]
    unanchored: tuple[str, ...]
    malformed_lines: int
    unreadable: tuple[str, ...]
    journals: int
    anchored: int


def scan_journals(journals: Iterable[Path], *, base: Path) -> JournalScan:
    """Scan ANCHORED journals only; return the findings and the scan census.

    The rules are scoped to anchored journals, identified by at least one
    session_start/session_end anchor. An unanchored journal (a child/teammate
    journal, which the vendor legitimately gives no session_start) gets NO rule
    findings; it is returned by name so a caller can report it explicitly.

    Findings are keyed by the journal full relative parent path under base, so
    shallow and deep layouts with the same session-directory name cannot
    overwrite each other. A per-file read failure is recorded in unreadable
    (absolute path strings) and the rest of the store still scans.
    """
    findings_by_session: dict[str, tuple[Finding, ...]] = {}
    unanchored: list[str] = []
    unreadable: list[str] = []
    malformed_total = 0
    scanned = 0
    anchored_count = 0
    resolved_base = Path(base)
    for path in journals:
        scanned += 1
        try:
            events, malformed = read_journal(path)
        except OSError:
            unreadable.append(str(path))
            continue
        malformed_total += len(malformed)
        session = path.parent.name
        if not has_lifecycle_anchor(events):
            unanchored.append(session)
            continue
        anchored_count += 1
        key = path.relative_to(resolved_base).parent.as_posix()
        findings_by_session[key] = tuple(check_lifecycle(events))
    return JournalScan(
        findings=findings_by_session,
        unanchored=tuple(unanchored),
        malformed_lines=malformed_total,
        unreadable=tuple(unreadable),
        journals=scanned,
        anchored=anchored_count,
    )
