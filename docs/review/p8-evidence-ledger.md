# P8 evidence ledger — residual close-out

Status: evidence record for feature p8-residual-closeout (P8 — residual close-out).
Branch: p8-residual-closeout. Worktree: /Users/mj/Sites/pact-harness/.worktrees/p8-residual-closeout.
This is P8's own evidence record. The P7 ledger's U-row set (U1-U7) is frozen by
python/tests/test_docs_evidence_ledger.py, so P8 binds its own record here and never edits the
P7 U-rows or the v0.9.0 delivered tuple.

## 1. Pre-slice baseline and the two-tier rule

Pre-slice baseline: 866 collected / 865 passed + 1 skipped at the P7 release line v0.9.0.
These are the P7 delivered numbers, frozen as literals in the binding test; they are the starting
point P8's delivered tuple is measured against.

Two-tier rule (frozen in docs/architecture/p8-residual-closeout.md section 3.2):

- Tier 1 is the v0.9.0 released record (docs/review/p7-evidence-ledger.md, CHANGELOG.md and the
  v0.9.0 roadmap rows). It is immutable and is never re-measured against the current tree.
- Tier 2 is the current tree. P8_COLLECTED in python/tests/test_docs_evidence_ledger.py moves in
  every commit that adds or removes a collected test, so no commit leaves a stale pin. The P8
  delivered tuple is written exactly once, at release close (section 3).

## 2. Gap-to-witness map

Closed at step 10: each row names its runnable or committed witness. G-67 stays REGISTERED / OPEN
(registration only; no P8 mechanism test).

| Gap | Witness | Status |
|---|---|---|
| G-60 | python/tests/test_claim_matrix.py RED controls R1-R8, the committed-pair full projection (witness multiset + level stamps) and the loud v1-shape failure; docs/conformance/witness-bindings.json v2 | DONE (P8; step 5) |
| G-61 | python/tests/test_doctor_lifecycle.py journal cases; tools/lifecycle-lane.sh doctor-journal-lifecycle (36 checks, 0 failed / 0 not run); the unchanged python/tests/test_session_journal_invariants.py | DONE (P8; steps 3-4) |
| G-64 | python/tests/test_docs_evidence_ledger.py skip-inventory, registry, xfail, self-measurement and pre-slice tests; frozen 93-site inventory (erratum recorded) | DONE (P8; steps 1 and 8) |
| G-66 | python/tests/test_decode.py per-channel policy, manifest boundary, launch split, raw payload and gate-skip tests; the 11 G-62 witnesses in python/tests/test_hook_diagnostics.py unchanged | DONE (P8; step 6) |
| G-63 | python/tests/test_hook_diagnostics.py scanner fixtures, the guarantee assertions and the ZWNJ/ZWJ preservation control | DONE (P8; step 7) |
| G-67 | registration only: docs/roadmap.md row and this ledger; no P8 mechanism test (the gap is execution compliance, not a mechanism) | REGISTERED / OPEN |

## 3. Delivered baseline

**Delivered baseline: pre-slice 866; slice +33 collected tests; 899 collected / 898 passed + 1 skipped by default; opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → 899 passed; release line `v0.10.0`** — measured on the delivered code tree plus these docs edits on
2026-12-09: `PYTHONPATH=$PWD/python/src python3 -m pytest python/tests -q` → 899 collected / 898 passed
+ 1 skipped (1 warning); with `PACT_JOURNAL_LIVE_STORE=1` → 899 passed; `PYTHONPATH=$PWD/python/src
python3 -m pact_harness.cli conformance` → 48 checks across 24 frames / 0 failures; Node 247/247;
doctor exit 0 with 0 errors; lifecycle lane 36 checks / 0 failed / 0 not run. The release line
`v0.10.0` is the next minor after the v0.9.0 release: the prepare commit bumps the manifests and the
tag is created after merge (the release protocol), so no commit sha is pinned and the line is marked
prepared until the tag exists.

## 4. Honest limits

- G-60: a coordinated two-file forge (matrix + sidecar) still passes review; the binding is a
  commitment, not proof. The class RED is synthetic against committed data: no committed claimed
  class-B row exists.
- G-61: the default doctor reports and the strict flag enforces. "doctor exit 0 on the live store"
  is a recorded machine-local observation plus the lane's real-store witness, not a committed
  fixture; the live store carries the recorded 8d763b06 anomaly and G-65-class findings.
- G-63: the guarantee is a set (no ESC, no C0/C1 control, the targeted bidi/zero-width set
  stripped), not "safe text". Homoglyphs, combining marks and other category-Cf characters
  survive; that is the recorded residual.
- G-64: the registry counts declared default-firing skips; PASSED is derived, not independently
  measured (D4=B). A behavior flip on an existing site is observed by the CI run summary, not by a
  test; the nested full-suite run is excluded by ruling.
- G-64 skip-inventory erratum (lead-flagged, step 8): PREPARE section 6.3 recorded 92 = 20 + 72 skip
  calls and omitted the module-level test_warm.py::pytestmark site, which the architecture section 3.3
  scan definition includes. The tree census is 93 identities = 92 skip calls + 1 pytestmark; the
  frozen inventory is 93 and was not reduced to protect the figure. PREPARE is a measurement record
  and stays as written; the architecture section 3.1 erratum carries the correction.
- G-66: payload content remains distrusted after sanitization (prompt injection and homoglyphs are
  not removed); the bounds are policy, and the block bound is POLICY-ONLY until a real
  refusing-stop emission is captured.
- G-67: registration only. No P8 evidence of an executed emit exists yet; the row stays
  REGISTERED / OPEN.
- G-65 stays excluded: it is evidence-blocked on vendor write-order and its allowance is not
  widened in this slice.
- Residual same-class unbound fields: honestLimit content, evidenceProfile provenance and
  declaredBy line identity remain out of G-60's scope.
- P7 section-5 pointer (historical): the released P7 ledger records that the full journal model lives
  in the docstring of python/tests/test_session_journal_invariants.py. P8 moved the model verbatim to
  python/src/pact_harness/journal_lifecycle.py and left the P7 sentence byte-identical (released text
  is not rewritten); that sentence is a historical P7 pointer, not a description of this tree.

## 5. Environment and anchor

- Pre-slice anchor: PREPARE measured in this worktree before any product change — Python 866
  collected / 865 passed / 1 skipped (77.93 s), Node 247/247, conformance 48 checks across 24
  frames with 0 failures, doctor exit 0 with 0 errors / 8 warnings (docs/preparation/p8-residual-closeout.md
  section 8).
- Environment: Python 3.14.6 (pyenv 3.14.6), DSH bundled Node v24.21.0 for the adapter suite,
  PYTHONPATH=python/src so the worktree package is measured, vendored PACT v4.9.1 at pin
  664a0e33. The worktree's vendor submodule is initialized; doctor reports vendor errors until it
  is (PREPARE section 2).
- Machine-local observations are labelled as such. No committed witness in this ledger rests on a
  machine-local store or on a live workflow run.
- G-61 machine-local observation (labelled, not a committed witness): on the developer store at step 4,
  `pact doctor` exited 0 with 12 journals / 11 anchored / 1,301 findings (the recorded 8d763b06
  anomaly and G-65-class volume), 0 errors and exactly one aggregated journal warning; the text mode
  also exited 0. The repeatable witness is the lane check, not this observation: tools/lifecycle-lane.sh
  ran 36 checks with 0 failed / 0 not run, and `doctor-journal-lifecycle` reported 5 journal(s),
  0 finding(s) with the strict exit matching the finding set.
