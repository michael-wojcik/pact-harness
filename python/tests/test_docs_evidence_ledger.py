"""W-DOCS-3 (G-55): bind the P7 evidence ledger to the artifacts it claims.

The P6 review's "Unproven" section was a prose list of class-C debts and nothing
read it: a row could lose its artifact, its date or its status and every test
would stay green. This module parses `docs/review/p7-evidence-ledger.md` and
holds three bindings:

* every U-row (U1-U7) carries a status token, an artifact reference and a date;
* the re-pinned baselines agree across the ledger, the P6 test report and the P6
  integration review (Python 821, Node 247, conformance 48/0, class-B 16/16);
* the U2 capture identity is recorded exactly once and the catalog keeps
  `exit_plan_mode` at `availability: packaged` (a recorded decision, not a flip).

The capture artifact is machine-local and is rewritten on every activation: this
module never reads it, only the literal identity recorded in the ledger.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from pact_harness import paths

LEDGER = "docs/review/p7-evidence-ledger.md"
CAPTURE_RECORD = "docs/review/p7-catalog-capture.md"
P6_TEST_REPORT = "docs/review/p6-test-report.md"
P6_INTEGRATION_REVIEW = "docs/review/p6-integration-review.md"
CATALOG = "adapters/dsh/lib/tool-catalog.json"

CAPTURE_SHA256 = (
    "ba90840d17e100b7fecd48891317ede5326eb732880bdc2e687f8f864debdc65"
)

EXPECTED_IDS = tuple(f"U{index}" for index in range(1, 8))

#: The status each U-row must still carry. A row may be re-worded, but it may not
#: silently lose the verdict that tells a reader whether the item is proven.
STATUS_TOKENS: dict[str, tuple[str, ...]] = {
    "U1": ("class C",),
    "U2": ("CLOSED", "DEFERRED"),
    "U3": ("class C",),
    "U4": ("CLOSED",),
    "U5": ("pinned",),
    "U6": ("OUT OF SCOPE",),
    "U7": ("CLOSED",),
}

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_ARTIFACT = re.compile(r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.(?:md|json|py|sh)|run\s+`?\d{6,}")


def harness_root() -> Path:
    root = paths.find_harness_root()
    if root is None:
        pytest.skip("not running inside the harness checkout")
    return root


def _page(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def _rows(text: str) -> list[tuple[str, list[str]]]:
    """The ledger's U-row table, in file order."""
    rows: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if not line.startswith("| U"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and cells[0] in EXPECTED_IDS:
            rows.append((cells[0], cells))
    return rows


def _ledger_problems(text: str) -> list[str]:
    """Every way the ledger fails its binding (empty list = the ledger holds)."""
    problems: list[str] = []
    rows = _rows(text)
    ids = [row_id for row_id, _ in rows]
    if ids != list(EXPECTED_IDS):
        problems.append(f"U-row ids are {ids}, expected {list(EXPECTED_IDS)}")
    for row_id, cells in rows:
        if len(cells) < 4:
            problems.append(f"{row_id}: expected 4 columns, got {len(cells)}")
            continue
        status = cells[2]
        artifact = " | ".join(cells[3:])
        missing = [token for token in STATUS_TOKENS[row_id] if token not in status]
        if missing:
            problems.append(f"{row_id}: status {status!r} lacks {missing}")
        if not _DATE.search(artifact):
            problems.append(f"{row_id}: artifact cell carries no date")
        if not _ARTIFACT.search(artifact):
            problems.append(f"{row_id}: artifact cell carries no artifact reference")
    for claim in ("Python 821", "Node 247", "48/0", "16/16"):
        if claim not in text:
            problems.append(f"ledger lost the re-pinned baseline {claim!r}")
    count = text.count(CAPTURE_SHA256)
    if count != 1:
        problems.append(f"capture sha256 appears {count} times, expected exactly 1")
    return problems


def test_the_ledger_binds_every_u_row_to_a_status_artifact_and_date() -> None:
    problems = _ledger_problems(_page(harness_root(), LEDGER))
    assert problems == [], "P7 evidence ledger no longer binds its U-rows: " + "; ".join(problems)


def test_every_reported_baseline_agrees_across_the_pages() -> None:
    root = harness_root()
    ledger = _page(root, LEDGER)
    report = _page(root, P6_TEST_REPORT)
    review = _page(root, P6_INTEGRATION_REVIEW)

    report_row = next(
        (line for line in report.splitlines() if line.startswith("| 2 | Python suite")),
        None,
    )
    review_row = next(
        (
            line
            for line in review.splitlines()
            if line.startswith("Final measured numbers at this round:")
        ),
        None,
    )
    assert report_row is not None, "p6-test-report.md lost its Python-suite verdict row"
    assert review_row is not None, "p6-integration-review.md lost its final-numbers row"

    report_python = re.search(r"\*\*(\d+) passed\*\*", report_row)
    review_python = re.search(r"Python (\d+)", review_row)
    ledger_python = re.search(r"Python (\d+)", ledger)
    assert report_python and review_python and ledger_python, (
        "one of the pages no longer states the Python baseline"
    )
    measured = {
        ledger_python.group(1),
        report_python.group(1),
        review_python.group(1),
    }
    assert measured == {"821"}, f"Python baseline disagrees across the pages: {sorted(measured)}"

    # The stale P6 pages must say the number was re-pinned, not silently rewritten.
    assert "re-pinned" in report_row, "p6-test-report.md no longer marks the re-pin"
    assert "re-pinned" in review_row, "p6-integration-review.md no longer marks the re-pin"

    # The other three baselines are ledger claims today; keep them explicit.
    for baseline in ("Node 247", "48/0", "16/16"):
        assert baseline in ledger, f"P7 evidence ledger lost {baseline!r}"


def test_the_capture_identity_is_recorded_once_and_not_recomputed() -> None:
    ledger = _page(harness_root(), LEDGER)
    assert ledger.count(CAPTURE_SHA256) == 1
    assert "point-in-time" in ledger, "the capture is no longer declared point-in-time"
    # The machine-local capture is rewritten on every activation. This test must
    # never read it: only the literal identity recorded in the ledger is bound.
    source = Path(__file__).read_text(encoding="utf-8")
    machine_local = "pact-harness/" + "dsh-" + "activation.json"
    assert machine_local not in source, (
        "the binding test must not read or recompute the machine-local capture"
    )


def test_the_catalog_keeps_exit_plan_mode_packaged() -> None:
    root = harness_root()
    catalog = json.loads((root / CATALOG).read_text(encoding="utf-8"))
    rows = catalog["tools"] if isinstance(catalog, dict) and "tools" in catalog else catalog
    if isinstance(rows, dict):
        rows = list(rows.values())
    row = next(row for row in rows if row.get("native") == "exit_plan_mode")
    assert row["availability"] == "packaged", (
        "exit_plan_mode is no longer packaged; a flip requires the authorized "
        "four-row slice recorded in docs/review/p7-catalog-capture.md"
    )
    record = _page(root, CAPTURE_RECORD)
    assert "KEEP" in record, "the capture record no longer states the decision"
    assert "No catalog value is edited" in record, (
        "the capture record no longer states that no catalog value changed"
    )


def test_the_checker_bites() -> None:
    text = _page(harness_root(), LEDGER)
    assert _ledger_problems(text) == []
    # Deleting a row removes its status, artifact and date: the checker must say so.
    without_u4 = "\n".join(
        line for line in text.splitlines() if not line.startswith("| U4 ")
    )
    assert _ledger_problems(without_u4) != []
    # Dropping one row's date must be caught even though the rest of the row holds.
    assert _ledger_problems(text.replace("(2026-12-08)", "", 1)) != []
    # Duplicating the capture identity must be caught.
    assert _ledger_problems(text + "\n" + CAPTURE_SHA256) != []
