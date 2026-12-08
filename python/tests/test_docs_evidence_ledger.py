"""W-DOCS-3 (G-55): bind the P7 evidence ledger to the artifacts it claims.

The P6 review's "Unproven" section was a prose list of class-C debts and nothing
read it: a row could lose its artifact, its date or its status and every test
would stay green. Peer review found the first version bound plain substrings, so
"NOT CLOSED" counted as CLOSED and a swapped run id/headSha pair passed. This
module now holds four bindings:

* each U-row (U1-U7) carries one EXACT status cell - a legitimate re-word is a
  deliberate test edit, never a silent pass;
* each row's identity artifacts are bound (U2 capture identity, U4 run-id/headSha
  pairs, U5 host-line pin and files, U7 witness-binding files and invariant token);
* every repo-relative artifact path named by a U-row exists (no phantom paths);
* the re-pinned baselines agree across the ledger, the P6 test report and the P6
  integration review; the U2 sha256 appears exactly once and the catalog keeps
  `exit_plan_mode` at `availability: packaged` (a recorded decision, no flip).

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
HOST_LANE_SCRIPT = "tools/p6-host-lane.sh"
HOST_LANE_DESIGN = "docs/architecture/p6-design.md"
WITNESS_BINDINGS = "docs/conformance/witness-bindings.json"
CLAIM_EVALUATOR = "python/src/pact_harness/conformance/claims.py"
CLAIM_TESTS = "python/tests/test_claim_matrix.py"

CAPTURE_SHA256 = (
    "ba90840d17e100b7fecd48891317ede5326eb732880bdc2e687f8f864debdc65"
)
CAPTURE_ACTIVATED_AT = "2026-12-08T18:20:06.708Z"

EXPECTED_IDS = tuple(f"U{index}" for index in range(1, 8))

#: One exact status cell per row. The binding is deliberately a single literal:
#: re-wording a verdict must be a deliberate change to this map (and to the page),
#: so an upgraded or reversed verdict cannot pass as a formatting change.
EXPECTED_STATUS: dict[str, str] = {
    "U1": "class C (not claimed)",
    "U2": "record-level CLOSED; catalog flip DEFERRED",
    "U3": "class C (not claimed)",
    "U4": "CLOSED",
    "U5": "pinned + gate (class C after a bump)",
    "U6": "OUT OF SCOPE (class C)",
    "U7": "CLOSED by G-54 in this slice",
}

#: Run id -> the headSha it certifies. Each pair is matched inside the U4 row so a
#: swap reds, but the two pairs may appear in any order (not order-brittle).
U4_RUN_SHA_PAIRS: tuple[tuple[str, str], ...] = (
    ("48123952830", "922e89e"),
    ("48116878465", "f3cea0b"),
)

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_REPO_PATH = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"((?:docs|python|adapters|tools|harness)/"
    r"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:md|json|py|sh|js|ya?ml))"
)
_RUN_ARTIFACT = re.compile(r"run\s+`?\d{6,}")
_PID = re.compile(r"pid\s+`?57493`?")
_SCOPE = re.compile(r"scope\s+`?agent`?")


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


def _ledger_problems(text: str, root: Path) -> list[str]:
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
        if status != EXPECTED_STATUS[row_id]:
            problems.append(
                f"{row_id}: status {status!r} is not the exact expected value "
                f"{EXPECTED_STATUS[row_id]!r}"
            )
        if not _DATE.search(artifact):
            problems.append(f"{row_id}: artifact cell carries no date")
        named = set(_REPO_PATH.findall(artifact))
        if not named and not _RUN_ARTIFACT.search(artifact):
            problems.append(f"{row_id}: artifact cell carries no repo path or run id")
        for relative in sorted(named):
            if not (root / relative).is_file():
                problems.append(f"{row_id}: phantom artifact path {relative!r}")
        if row_id == "U2":
            if CAPTURE_ACTIVATED_AT not in artifact:
                problems.append("U2: capture identity lost the activation timestamp")
            if not _PID.search(artifact):
                problems.append("U2: capture identity lost pid 57493")
            if not _SCOPE.search(artifact):
                problems.append("U2: capture identity lost scope agent")
            if "60 names" not in artifact:
                problems.append("U2: capture identity lost the 60-name count")
        elif row_id == "U4":
            for run_id, head_sha in U4_RUN_SHA_PAIRS:
                pair = re.compile(
                    re.escape(run_id) + r"[^|]{0,200}?" + re.escape(head_sha)
                )
                if not pair.search(artifact):
                    problems.append(
                        f"U4: run id {run_id} is not bound to headSha {head_sha}"
                    )
        elif row_id == "U5":
            for relative in (HOST_LANE_SCRIPT, HOST_LANE_DESIGN):
                if not (root / relative).is_file():
                    problems.append(f"U5: host-line artifact {relative!r} is missing")
            script = root / HOST_LANE_SCRIPT
            if script.is_file() and 'HOST_PIN="0.2.2-rc.5"' not in _page(
                root, HOST_LANE_SCRIPT
            ):
                problems.append("U5: host-lane script lost the 0.2.2-rc.5 pin token")
        elif row_id == "U7":
            for relative in (WITNESS_BINDINGS, CLAIM_EVALUATOR, CLAIM_TESTS):
                if not (root / relative).is_file():
                    problems.append(f"U7: binding artifact {relative!r} is missing")
            evaluator = root / CLAIM_EVALUATOR
            if evaluator.is_file() and "claim_matrix_bound_witness_missing" not in _page(
                root, CLAIM_EVALUATOR
            ):
                problems.append("U7: claims evaluator lost the bound-witness token")
    for claim in ("Python 821", "Node 247", "48/0", "16/16"):
        if claim not in text:
            problems.append(f"ledger lost the re-pinned baseline {claim!r}")
    count = text.count(CAPTURE_SHA256)
    if count != 1:
        problems.append(f"capture sha256 appears {count} times, expected exactly 1")
    return problems


def _mutate_row(text: str, row_id: str, change) -> str:
    """Apply one targeted change to a single U-row line."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"| {row_id} "):
            lines[index] = change(line)
            break
    return "\n".join(lines)


def test_the_ledger_binds_every_u_row_to_a_status_artifact_and_date() -> None:
    problems = _ledger_problems(_page(harness_root(), LEDGER), harness_root())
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
    root = harness_root()
    text = _page(root, LEDGER)
    assert _ledger_problems(text, root) == []
    # Removing a row removes its status, artifact and identity: caught.
    without_u4 = "\n".join(
        line for line in text.splitlines() if not line.startswith("| U4 ")
    )
    assert _ledger_problems(without_u4, root) != []
    # Dropping one row's date must be caught even though the rest of the row holds.
    assert _ledger_problems(text.replace("(2026-12-08)", "", 1), root) != []
    # Duplicating the capture identity must be caught.
    assert _ledger_problems(text + "\n" + CAPTURE_SHA256, root) != []
    # U4: swapping the two run ids must break their headSha pairings.
    swapped = (
        text.replace("48123952830", "@@RUN@@")
        .replace("48116878465", "48123952830")
        .replace("@@RUN@@", "48116878465")
    )
    assert _ledger_problems(swapped, root) != []
    # U4: deleting both run ids must be caught.
    assert _ledger_problems(
        text.replace("48123952830", "").replace("48116878465", ""), root
    ) != []
    # U4: a reversed verdict must be caught by the exact-status binding.
    assert _ledger_problems(
        _mutate_row(
            text,
            "U4",
            lambda line: line.replace(
                "| CLOSED |", "| NOT CLOSED — Linux CI red as of 2026-12-09 |", 1
            ),
        ),
        root,
    ) != []
    # U1: appending an upgrade to a class-C verdict must be caught.
    assert _ledger_problems(
        _mutate_row(
            text,
            "U1",
            lambda line: line.replace(
                "| class C (not claimed) |",
                "| class C (not claimed) — upgraded CLOSED |",
                1,
            ),
        ),
        root,
    ) != []
    # U7: a ghost artifact path must be caught by the path-existence binding.
    assert _ledger_problems(
        _mutate_row(
            text,
            "U7",
            lambda line: line.replace(
                "python/tests/test_claim_matrix.py",
                "python/tests/test_claim_matrix_ghost.py",
            ),
        ),
        root,
    ) != []
    # U2: a changed pid must break the capture identity.
    assert _ledger_problems(text.replace("pid 57493", "pid 99999"), root) != []
