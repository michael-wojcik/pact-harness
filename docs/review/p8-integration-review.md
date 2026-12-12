# P8 integration review — PR #39

> Base origin/main (7da6736) · Head 8aabef4 · Branch p8-residual-closeout
> Worktree /Users/mj/Sites/pact-harness/.worktrees/p8-residual-closeout

## Review dispatch (round 1)

Warm reviewers: architect (task-33), test-engineer (task-35), runtime-coder (task-37), security-engineer (task-39).
Cold reviewer: anonymous general-purpose subagent, diff-only, no plan/contract access.

## Cold report (verbatim)

- agentId: `agent-1`
- Dispatched with: worktree=/Users/mj/Sites/pact-harness/.worktrees/p8-residual-closeout; base=origin/main; head=8aabef4; scratch_dir=/tmp/p8-cold-review
- Operational facts given: Python 3.14.6 + PYTHONPATH=<worktree>/python/src, pytest python/tests; node 24 with explicit glob under adapters/dsh; no separate lint gate; vendor/ is upstream.


## Cold report — agent-1, round 1 (head 8aabef4)

> Diff-only review in a clean clone at 8aabef4 (`/tmp/p8-cold-review/work`, remote removed, detached, vendor from gitlink 664a0e33). No plan/architecture/review-doc access. Reproduced: default 898 passed + 1 skipped / 899 collected; opt-in 899 passed + 0 skipped; Node 247/247; conformance 48/24/0; doctor rc 0 (12 journals / 11 anchored / 1,301 findings), --strict-journal rc 1. Lifecycle lane NOT run (multi-minute DSH integration lane).

### BLOCKING B1 — doctor tracebacks on a JSON-valid journal event whose `source` is not a string
- `journal_lifecycle.py:218` (`source not in RECOVERY_SOURCES`), reached from the new production consumer `cli.py:505-520` (only `OSError` caught at :517). `read_journal` validates only `type` (:190-191); `source` unvalidated.
- Repro: seed `{"type":"session_start","ts":"t0"}` then `{"type":"session_start","ts":"t1","source":["weird"]}`; `pact_harness.cli doctor --adapter dsh --json` → rc 1, `TypeError: cannot use 'list' as a set element`.
- Fix: type-guard `source` and/or catch non-`OSError` so doctor never tracebacks.

### BLOCKING B2 — G-64's "skip conversion with unchanged collection" gap remains open
- `test_docs_evidence_ledger.py:120-121` derives counts from a hand registry (:109-117); only self-measurement is `--collect-only` (:870-925), unchanged by a skip.
- Repro: flip `test_claim_matrix.py:64` `if root is None:` → `if True:` (same skip site, identity unchanged) → suite green 877 passed / 22 skipped; registry/inventory tests pass; P8_SKIPPED stays 1, P8_PASSED stays 898.
- Only NEW skip sites are caught. Fix: measure actual passed/skipped in a nested run, or narrow the G-64 claim.

### SUGGESTION S1 — payload manifest is a replica of one helper (converges with warm B1/F1)
- `decode.py:121-136` claims completeness; `test_decode.py:473-527` derives only from `_directive_text`; `permissionDecision`/`decision` bypass into `hook_error.message` and `problem` (`:416-430`, `:442-454`). Probe: 200,000-char value → 200,029-char model-visible message; `no file_path` fabricates a GateSkip at `engine.py:232`.

### SUGGESTION S2 — wholesale journal-scan failure invisible (converges with architect S2)
- `cli.py:505-533` → `{scanned:false, ...zeros}`; `_journal_summary_entry` (:552) returns None → no warning, strict rc 0.

### NITPICK N1 — doc drift on failure tokens
- `docs/platforms/dsh.md:401-403` names `claim_matrix_schema_invalid`; code emits `claim_matrix_bound_unknown_capability` (`claims.py:668`) / `claim_matrix_bound_schema_invalid` (:696).

### NITPICK N2 — additionalContext fallback lost after sanitize (converges with security F2)
- `decode.py:318-323` picks first non-blank before sanitizing; `:456-461` drops it if empty-after-strip.

### NITPICK N3 — opt-in live-leg locator ignores the adapter default
- `journal_lifecycle.py:310-316` calls `resolve_state_root(adapter=None)` → `~/.pact`; Claude Code stores under `~/.claude` (`paths.py:189-197`).

### Cold open questions
1. Lifecycle lane 36/0/0 unverified by this lane.
2. Live-store volume (1,301 findings; two sessions carry 1,289) — intended G-65 class or tolerated vendor pattern?
3. Report is against 8aabef4; worktree moved to d1298d5 mid-review.


## Warm findings

<!-- synthesized per reviewer -->

## Synthesis

<!-- agreements, conflicts, classification, merge-block -->

## Remediation log

<!-- per cycle -->

## Remediation log — round 1 findings

| Finding (lane) | Commit | Status (verified round 2) |
|---|---|---|
| B2 CI lane check red on a fresh runner (runtime) | `d1298d5` | RESOLVED — CI run 48429584566 green, lane 36/0/0 |
| B1 payload text reaches `problem`; fabricated gate skip; unbounded message; boundary test closed loop (security + runtime + cold) | `94e0993` | RESOLVED — fixed sentences, engine `gate_skips == ()`, AST sink rule 0 sinks with synthetic detection |
| Doctor tracebacks on non-string `source` (cold) | `62b40d0` | RESOLVED — guarded, finding instead of crash |
| Whole-store scan failure invisible (cold / architect / test) | `62b40d0` | RESOLVED — warning by default, error under strict |
| Opt-in live-leg locator ignored adapter default (cold N3) | `62b40d0` | RESOLVED — follows detected adapter; unmarked-env residual declared |
| G-64 "skip conversion" gap (cold B2) | `62b40d0` | NARROWED — G-64 DONE with the explicit limit; `G-68` registered OPEN with the repro as witness |
| P7 §6 artifact conflict (architect S3 / test S1) | `6e11574` | RESOLVED — ruling recorded: plan scope governs §6 status pointers; U-rows/status cells/tuple byte-identical |
| Every-adapter journal block had no witness (architect S1) | `df5e3f3` | RESOLVED — two assertions inside the existing test; test-count neutral; proven to red under a dsh gate |
| Unlistable journal root read as empty (test-engineer S2) | `719e68d` | RESOLVED — root probe raises into scan_error; missing store still clean; subdirectory residual declared |
| Non-string `permissionDecision` crashes decoder (cold S1, round 2) | `cfac2d3` | RESOLVED — isinstance guards on both paths; list/dict decode to fixed sentences |
| Three false claims: "byte-identical" stderr, "moved verbatim", "six doctor tests" (cold N1/N2/N3) | `cfac2d3` | RESOLVED — corrected to eleven pinned witnesses, the three real changes, eight tests |
| Test replica of engine predicate (cold N4) | `cfac2d3` | RESOLVED — replaced by a real-engine stderr-path witness |
| Printed journal line untested (cold N5) | `cfac2d3` | RESOLVED — text-mode count assertion added |
| Journal rule-set provenance / vendor SessionEnd ownership (cold S2) | — | REGISTERED OPEN as **G-69** with the live-store evidence |
| Skip census alias/param/marker blind spots (cold S3) | — | ADDED to **G-68** description |

### Accepted follow-ups (recorded, not fixed in this PR)
- Empty-witness sidecar entry is green at the runtime surface (committed pair catches it).
- Two truthiness vocabularies duplicated between the registry and the live leg, no coupling test.
- G-64 conversion limit and G-68 census shapes.
- G-69 journal rule-set adjudication (needs vendor evidence).

### Attribution note
Under concurrent modification of the shared worktree, the architect proved its change in an
isolated `HEAD + only-my-patch` copy (27/910) and a repaired scratch copy for the mutation proof.
That is the attribution method used for a change whose evidence must survive concurrent writes.

## Synthesis and verdict (final head)

**Five lanes, two remediation rounds, zero unresolved blocking findings.**

### What the review found that warm review alone did not
The cold diff-only lane found two blocking defects the four warm lanes missed:
1. the new production journal consumer tracebacked on valid JSON (non-string source), and
2. a skip conversion at an existing site stays green — the registry binds site identity, not
   runtime truth — so the G-64 DONE claim was narrower than written.

Both were fixed or honestly narrowed. Later rounds also found that a JSON-valid non-string decision
value crashed the decoder, contradicting the diff's own fixed-sentence claim; fixed with a type
guard on both paths.

### What stayed unresolved, by decision
- G-64 is DONE with an explicit conversion limit; the residual is G-68 (OPEN), now also naming the
  census's alias/param/marker blind spots.
- The journal monitor's rule set is inherited from the test helper and has not been adjudicated
  against real data; G-69 (OPEN) records the 1,301-finding live scan and the unproven vendor
  SessionEnd ownership question.
- Two follow-ups remain recorded, not fixed: the empty-witness runtime soft path, and the duplicated
  opt-in truthiness vocabularies.
- The root-guard vacuity is declared: the unlistable-root tests early-return as root rather than
  adding skip sites, which would move the frozen 93-site inventory; CI is non-root.

### Evidence at the final head
| Lane | Result |
|---|---|
| Python default | 914 collected / 913 passed + 1 skipped |
| Python opt-in | 914 passed + 0 skipped |
| Node | 247/247 |
| Conformance | 48 checks / 0 failures |
| Doctor | exit 0, 0 errors |
| Lifecycle lane | 36 checks / 0 failed / 0 not run (CI green) |

### Merge-block assessment
No blocking finding remains open. Every closed gap carries a runnable witness that was shown to fail
under mutation; every claim that overstated was corrected to the measured behaviour; the two classes
that could not be closed on this slice are registered as open rows with evidence rather than argued
away.

---

## Closure notes (appended 2026-12-11)

The dated `OPEN` statements above are retained as the review's record. Current status:

- **BLOCKING B2 / G-64 conversion limit — closed by G-68 (PR #42, merge `ce67e906`).** The
  session-finish run audit (`pytest_runtest_logreport` + `pytest_collectreport` +
  `pytest_sessionfinish`) compares the run's own skips and xfails with the counted registry, so a
  converted site now reds by nodeid; the census also resolves import aliases,
  `pytest.param(marks=...)` and aliased `@mark.xfail` against a frozen exact-set inventory. The
  G-64 limit recorded above stays as the PR #39-state history.
- **G-69 journal rule-set provenance — closed by PR #44 (merge `3ebc029`).** The live-store findings
  were adjudicated expected host/vendor patterns (SessionEnd is **not** lead-only; 45 findings are
  unverifiable rather than proven expected), the scope is declared in the `journal_lifecycle`
  docstring and the claim matrix, and the bridge synthesizes the adopted `session_start`.
- **G-68 census shape gaps — closed by the same PR #42** with the widened census and its per-shape
  negative controls.
- **Forge — not closed here.** This review carries no forge `OPEN` statement. The forge `OPEN`
  pointers are the `docs/roadmap.md` **G-58** row (the register) and the `CHANGELOG.md` entry
  merged at `f01bbb1`; both remain **OPEN (gated)** by design: the doctor's `github readiness` row
  (PR #45, merge `eebf022`) is an availability signal, not a forge consumer.
- **Docs closure record:** PR #46 (merge `f01bbb1`) closed the current gap-register/CHANGELOG
  surfaces; this dated section is appended without rewriting the prose above.
