"""RED-control surface for the journal lifecycle invariant.

The model (the rules, the model docstring, read_journal, check_lifecycle and
the scanner) lives in pact_harness.journal_lifecycle. This module owns the
synthetic fixtures that define the FAIL/PASS semantics, the mutation controls
and the opt-in live-store leg; it is the RED-control surface of the
production module, not a second copy. See pact_harness/journal_lifecycle.py
for the measured vendor model.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from pact_harness.journal_lifecycle import (
    WRAP_UP,
    check_lifecycle,
    default_pact_sessions_root,
    read_journal,
    scan_journals,
    session_journals,
)


#: The journal that carries the recorded lifecycle anomaly.
KNOWN_SESSION = "8d763b06-2970-477c-bff9-40d61e856854"

#: Opt-in gate for the machine-local live-store leg (default: skip).
LIVE_STORE_ENV = "PACT_JOURNAL_LIVE_STORE"
_LIVE_STORE_TRUTHY = frozenset({"1", "true", "yes", "on"})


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
    # G-69: the live-store adjudication criterion (a later session_start exists)
    # cannot discriminate this shape from normal multi-arc operation, so this
    # fixture stays RED as the capability guard, not as evidence the shape is
    # expected.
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

    found = session_journals(default_pact_sessions_root())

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

    scan = scan_journals(
        [slug_a, slug_b], base=tmp_path / "state" / "pact-sessions"
    )
    findings = scan.findings
    unanchored = scan.unanchored
    malformed_total = scan.malformed_lines

    assert unanchored == ()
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

    scan = scan_journals([deep_a, deep_b], base=base)
    findings = scan.findings
    unanchored = scan.unanchored
    malformed_total = scan.malformed_lines

    assert unanchored == ()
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

    scan = scan_journals(
        [anchored, unanchored], base=tmp_path
    )
    findings = scan.findings
    unanchored_ids = scan.unanchored
    malformed_total = scan.malformed_lines

    assert list(unanchored_ids) == ["sid-child"]
    assert "sid-child" not in findings
    assert findings["proj/sid-lead"] == ()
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


def test_negative_control_close_work_no_start_still_reds() -> None:
    """G-69 negative control: the rule still bites when no adoption start lands.

    A synthesized adoption start only anchors the RESUMED interval (the start is
    appended before that interval's events). Work that follows a close with no
    start in file order must keep flagging, or the durable fix would have made
    the rule vacuous.
    """
    events = [
        _event("session_start", "2026-12-10T10:00:00Z", source="startup"),
        _event("lifecycle_decision", "2026-12-10T10:00:01Z"),
        _event("session_end", "2026-12-10T10:00:02Z"),
        _event("cleanup_summary", "2026-12-10T10:00:03Z"),
        _event("dispatch_decision", "2026-12-10T11:00:00Z", decision="allow"),
        _event("agent_handoff", "2026-12-10T11:00:01Z"),
    ]

    findings = check_lifecycle(events)

    assert [(finding.rule, finding.index) for finding in findings] == [
        ("work_outside_session", 4),
        ("work_outside_session", 5),
    ]


def _live_store_enabled() -> bool:
    return (os.environ.get(LIVE_STORE_ENV) or "").strip().lower() in _LIVE_STORE_TRUTHY


def test_live_store_opt_in_names_the_known_anomaly() -> None:
    # OPT-IN: this leg reads a machine-local store and skips by default so the
    # reproducible collected/passing count is stable. Enable with
    # PACT_JOURNAL_LIVE_STORE=1; it asserts anomaly PRESENCE, never cleanliness
    # and never exact counts (live use can append and rotate).
    if not _live_store_enabled():
        pytest.skip(f"opt-in leg: set {LIVE_STORE_ENV}=1 to scan the local journal store")

    root = default_pact_sessions_root()
    journals = session_journals(root)
    if not journals:
        pytest.skip(f"no PACT session journal store under {root}")

    scan = scan_journals(journals, base=root)
    findings_by_session = scan.findings
    unanchored = scan.unanchored
    malformed_total = scan.malformed_lines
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


def test_a_non_string_start_source_is_a_finding_not_a_crash() -> None:
    """COLD-B1: valid JSON can carry any source value; never hash a non-string."""
    events = [
        {"type": "session_start", "ts": "t0"},
        {"type": "session_start", "ts": "t1", "source": ["weird"]},
    ]

    findings = check_lifecycle(events)

    assert [(finding.rule, finding.index) for finding in findings] == [
        ("session_start_while_open", 1)
    ]
    assert "['weird']" in findings[0].detail


def test_an_unlistable_root_raises_instead_of_returning_empty(tmp_path: Path) -> None:
    """G-61: a root that exists but cannot be listed is not an empty store."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return  # root ignores the permission bit; the doctor-level test maps the raise

    root = tmp_path / "pact-sessions"
    root.mkdir()
    root.chmod(0o000)
    try:
        with pytest.raises(OSError, match="cannot list the journal store"):
            session_journals(root)
    finally:
        root.chmod(0o700)

    # A genuinely missing store stays [] (never an error).
    assert session_journals(tmp_path / "missing") == []
