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

**Delivered baseline: pre-slice 866; slice +48 collected tests; 914 collected / 913 passed + 1 skipped by default; opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → 914 passed; release line `v0.10.0`** — measured on the delivered code tree plus these docs edits on
2026-12-09, after the PR #39 review remediation (the B1/F1 payload-problem fix, the cold-lane
crash/scan-silence tests, the unlistable-store root tests and the cold round-2 decision-guard and
printed-line tests) added the review tests:
`PYTHONPATH=$PWD/python/src python3 -m pytest python/tests -q` → 914 collected / 913 passed + 1 skipped
(1 warning, 80.82 s); the opt-in clause is a measured whole-suite result, not an intention:
`PACT_JOURNAL_LIVE_STORE=1 python3 -m pytest python/tests -q` → 914 passed + 0 skipped (1 warning,
78.53 s);
`PYTHONPATH=$PWD/python/src python3 -m pact_harness.cli conformance` → 48 checks across 24 frames /
0 failures; Node 247/247; doctor exit 0 with 0 errors; lifecycle lane 36 checks / 0 failed / 0 not run
(re-run in TEST with the DSH bundled runtime: same 36/36; section 6). The release line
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
- G-64 conversion limit (cold review, PR #39): the counted registry and the frozen 93-site inventory
  catch NEW skip sites and env-state changes; an EXISTING site converted to default-firing keeps its
  identity and the whole suite stays green (877 passed / 22 skipped repro). Run-measured conversion
  detection is registered as G-68; **closed by G-68 (PR #42, merge `ce67e906`)**: the session-finish
  run audit now reds a converted site by nodeid, and the census resolves the alias/param/marker shapes.
  G-64 remains DONE with this limit recorded as the state at PR #39.
- G-66: payload content remains distrusted after sanitization (prompt injection and homoglyphs are
  not removed); the bounds are policy. TEST captured one real refusing-stop emission in this phase
  (a validate_handoff SubagentStop refusal through the installed pact hook --passthrough path,
  reason 208 chars) and it is below the 4,000 bound, so the block bound stays a POLICY-ONLY value
  with headroom, not a measured maximum, and was not raised.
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
- G-61 dead constant (N1, review nitpick): journal_lifecycle.LIFECYCLE is an unused constant carried
  verbatim from the test module by the extraction contract; the rules compare literal strings, so it
  is recorded here rather than altered in the extraction commit.
- G-63 C1-introducer residue (N2, review nitpick): _strip_format_controls models ESC introducers
  only; a C1-introduced control string loses its introducer but its parameters can survive as
  printable text (a raw C1 CSI followed by 31mred becomes 31mred), and a C0 inside a CSI or a
  nested ESC+ESC falls to the conservative per-table behavior. The set guarantee (no ESC, no C0
  except newline/tab, no C1, no targeted Cf) still holds; "no residue" is scoped to ESC-introduced
  sequences.

- **P7 released-ledger section 6 (review ruling 2026-12-09):** the approved plan's file table includes
  "Section 6 honest limits" as in scope, so P8 may update section-6 status pointers. The P7 U-rows,
  status cells and the v0.9.0 delivered tuple remain byte-identical; the P7 binding test passes. Where
  architecture section 9 says "byte-identical", the narrower plan scope governs section-6 honest-limit
  and status text only.
- **.gitignore worktrees entry:** worktree-collection ignore added by worktree setup; benign
  housekeeping carried in this PR rather than a separate commit.
- **G-63 scanner resync policy:** a CSI whose byte after the parameters is not a final byte, and an
  unterminated OSC/DCS, drop the remainder to end-of-text. Declared behavior, not an accident; the
  no-ESC/no-C0-C1 guarantee holds either way.
- **G-66 AST boundary rule limit:** the dataflow-lite rule follows payload-rooted names to the three
  dangerous sinks; helper indirection, non-payload attribute aliases and container-mediated flows are
  not followed. The failure direction is false-positive, never a silent pass; review remains the last line.
- **G-61 failure-path field:** the journal block carries scan_error only when a store-level scan raises;
  default mode reports it as a warning and --strict-journal as an error. The success-path block shape is
  unchanged. An unlistable store ROOT is such a store-level failure (session_journals raises); the
  subdirectory-listing residual is declared in that function's docstring (a partial store under a
  listable root can still under-report).
- **G-61 root-guard vacuity (declared, not fixed):** the two unlistable-root tests
  (`test_an_unlistable_root_raises_instead_of_returning_empty`,
  `test_doctor_journal_unlistable_root_is_visible`) return early when `os.geteuid() == 0`, so under a
  root CI those two checks are vacuous. The guard is an early return rather than `pytest.skip` because a
  skip site would move the frozen 93-site inventory; CI and the normal developer environment are
  non-root, so the checks are live there.
- **G-64 conversion limit:** new skip sites and environment-state changes are caught; an existing skip
  site converted to default-firing keeps its inventory identity and stays green. Tracked as G-68,
  then **closed by PR #42 (`ce67e906`)**: the run audit compares the run's own skip reports with the
  counted registry at session finish, so a conversion reds by nodeid.

- **G-61 rule-set provenance (cold review, round 2):** the four lifecycle rules are inherited verbatim
  from the P7 test helper; productionization did not adjudicate them against real data. The local store
  reports 1,301 findings (1,287 work_outside_session, 14 duplicate_session_end) and the module's own
  docstring says the monitor is only honest if it does not call normal vendor lifecycle a defect.
  Unresolved: whether vendor SessionEnd is lead-only, and whether the 2949f760 single-lifecycle_decision
  tails are non-lead activity. Registered as G-69; the doctor default warns and exits 0, so the volume
  is visible but not fatal, and --strict-journal exits 1 on it.
- **Skip census shape gaps (cold review, round 2):** the test-local AST census recognizes
  pytest.skip/skipif/importorskip/xfail, pytest.mark and pytestmark, but misses import aliases,
  pytest.param(marks=...), and aliased @mark.xfail. A skip added in one of those shapes changes no
  inventory identity and no count. Added to G-68 rather than treated as covered; **closed by PR #42
  (`ce67e906`)** with the widened census and its per-shape negative controls.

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

## 6. TEST-phase verification (2026-12-09)

Independent re-measurement of the branch (parent commit f907b0b) in the pinned environment
(Python 3.14.6, DSH bundled Node v24.21.0, PYTHONPATH=python/src). No product code was changed by
this phase; the one test change is the follow-up environment-aware registry fix recorded at the end
of this section. Every local probe was restored after use (sha256 match, clean git status).

| Probe | Method | Result |
|---|---|---|
| Delivered tuple | python3 -m pytest python/tests -q | 898 passed, 1 skipped in 80.00 s (899 collected) — matches sections 1/3 |
| Default suite (after the registry fix) | env -u PACT_JOURNAL_LIVE_STORE python3 -m pytest python/tests -q | 898 passed, 1 skipped in 90.09 s — default tuple unchanged |
| Opt-in full suite (after the registry fix) | PACT_JOURNAL_LIVE_STORE=1 python3 -m pytest python/tests -q | 899 passed, 0 skipped in 100.44 s (1 warning) — the section-3 clause is now a measured whole-suite result |
| Node | env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js | tests 247 / pass 247 / fail 0 |
| Conformance | python3 -m pact_harness.cli conformance | 48 checks across 24 frames, 34/34 registrations, failures 0 |
| Doctor (live store, machine-local) | python3 -m pact_harness.cli doctor | exit 0, 0 errors, 9 warnings (8 baseline + the aggregated journal warning); journal block: 12 journals / 11 anchored / 1,301 findings / 0 malformed / scanned true; --strict-journal exit 1 |
| G-60 RED ablation | disable the rung comparison locally (one-line edit), run test_the_level_binding_red_controls_flip | FAILED (exit 1); restored, hash match, clean status, test passes — the RED genuinely reds |
| G-66 AST boundary | inject one new unmanifested extraction site (probeNewChannel) into decode.py locally, run test_every_payload_channel_is_manifested | FAILED with "unmanifested payload channel(s): ['probeNewChannel']"; restored, both manifest tests pass |
| G-64 inventory | the shared _scan_skip_sites on this tree | 93 identities = 92 skip_call + 1 pytestmark, xfail 0, set-equal to P8_SKIP_INVENTORY; registry 1, P8_SKIPPED 1, P8_PASSED 898, P8_COLLECTED 899 |
| G-63 scanner | direct fixture probe of _strip_format_controls (terminated/unterminated OSC and DCS, RLO/LRO/ZWSP/WJ/BOM, C0/C1, ESC, traceback) | 0 failures: no ESC/C0/C1, targeted set stripped, ZWNJ/ZWJ preserved, unterminated residue dropped with one marker, newline/tab survive, sanitize-then-bound ordering holds |
| G-61 strict semantics | seeded PACT_HOME fixtures through the real doctor | defect fixture: default exit 0, exactly one aggregated journal warning naming duplicate_session_end and session_start_while_open, --strict-journal exit 1 (findings_total 2); clean fixture: default and strict exit 0, findings 0 |
| G-61 lane check (re-run) | tools/lifecycle-lane.sh with the DSH bundled runtime (node v24.21.0; pnpm 11.28.5 via the pnpm.mjs wrapper; PACT_NODE / PACT_PYTHON / PACT_DSH pinned; OUT and WORK under /tmp) | exit 0: "lifecycle-lane: 0 failed, 0 not run, 36 checks total" and "lifecycle-lane: OK"; doctor-journal-lifecycle ok (5 journals, 0 findings; strict exit 0 matches the finding set) |
| G-67 | registration-row inspection | row present with the corrected causation and status REGISTERED / OPEN; P7 ledger bullet present; no P8 mechanism test |

**Block-bound capture.** A real refusing-stop emission was produced through the installed launch
path — pact hook validate_handoff --passthrough with a representative SubagentStop frame
(last_assistant_message of 238 chars, no HANDOFF section) — and decoded by the real decoder:
{"decision": "block", "reason": "PACT Handoff Refusal: ..."}, producer reason 208 chars,
Directive.block reason unchanged under BLOCK_REASON_MAX_CHARS = 4000, no truncation marker.
The observation is below the bound, so the bound stays POLICY-ONLY and was not raised; it is one
measured refusal shape, not a measured maximum.

**Resolution (fixed in this commit).** The section-3 clause did not reproduce because the registry
test assumed the default environment: with PACT_JOURNAL_LIVE_STORE=1 it failed
(env_set:PACT_JOURNAL_LIVE_STORE in _skip_registry_problems), so that configuration was
898 passed + 1 failed. That was a TEST ASSUMPTION, not product behavior — the registry's
env-cleanliness rule treated a deliberately-enabled opt-in variable as a problem. The fix derives
the expected skip set from the actual environment with the live leg's truthiness set
({1,true,yes,on}; a value of "0" still counts as default-like), keeps both directions pinned (the
default environment still asserts the 1-entry skip set and the 898 / 1 split; the opt-in
environment asserts an empty counted set while the pin still describes the default run), reports an
enabled variable that is still counted as a skip as an inconsistency, and leaves the frozen 93-site
inventory and its set equality byte-identical. Re-measured on 2026-12-09:
`PACT_JOURNAL_LIVE_STORE=1 python3 -m pytest python/tests -q` → 899 passed, 0 skipped (1 warning,
100.44 s), and the default run → 898 passed, 1 skipped (90.09 s); the default tuple did not change
and was not re-pinned.

## 7. Current-tree census (2026-12-27 UTC, v0.12.4 host-evidence-lane branch fix/host-evidence-lane-2026-12-27 based on main, after the boundary-lane split and portable prerequisite-policy coverage)

This is a dated Tier-2 current-tree collection measurement, not a delivered tuple, a
pass count or a claim of official evidence. On 2026-12-27 UTC in the
host-evidence-lane branch fix/host-evidence-lane-2026-12-27 based on
main (which includes origin/main v4.9.9 and the PR #65 merge), after the seven
real-installed-host boundary witnesses and their fail-closed prerequisite gate moved
out of `python/tests` into the explicit `python/evidence` lane and portable
prerequisite-policy controls were added to the default suite, a fresh
`pytest --collect-only -q python/tests -p no:cacheprovider` measured 2436 collected
tests. The Tier-2 `P8_COLLECTED` pin in
`python/tests/test_docs_evidence_ledger.py` records 2436, and the declared default-firing
skip registry remains its single existing opt-in entry. The delivered tuple in
sections 1-6 and every historical count recorded there remain dated history and are
not rewritten by this current-tree census.
