# P7 evidence ledger — class-C re-pin at v0.8.0 HEAD

Status: evidence record (docs only; no product change). Written 2026-12-08 in
milestone **P7 — evidence integrity** (gap G-55). It re-pins the class-C ledger of
`docs/review/p6-test-report.md` §4 and the P6 review baselines, and binds both to
`python/tests/test_docs_evidence_ledger.py`.

Scope rule: a row moves off class C only when its named artifact exists and is
observable. A plan, a decision, or a machine-local record is not an observation of
the thing claimed. Nothing here edits a catalog value, a claim row, or a product
behavior. The binding test freezes the exact status cells by design: a legitimate
re-word is a deliberate test edit, never a silent pass.

## 1. U-row ledger

| ID | Item | Status at P7 | Artifact / date |
|---|---|---|---|
| U1 | GUI plan-review panel as the human experiences it (G16-C1: exactly one panel, one approval) | class C (not claimed) | No new run. Requirement at `docs/review/p6-test-report.md:129`; named artifact: recorded real-app plan-review run with app build, profile, session-log excerpt and a screenshot of the single panel (2026-12-08: still missing) |
| U2 | Desktop activation re-record showing an agent-scope capture (catalog `live` flip for `exit_plan_mode`) | record-level CLOSED; catalog flip DEFERRED | `/Users/mj/.pact/pact-harness/dsh-activation.json` — activatedAt `2026-12-08T18:20:06.708Z`, pid 57493, scope `agent`, 60 names incl. `exit_plan_mode`, sha256 `ba90840d…` (full identity in §4; point-in-time; 2026-12-08). Decision: `docs/review/p7-catalog-capture.md` |
| U3 | Live reviewer's risk judgment (C9-C1) | class C (not claimed) | No new run. Requirement at `docs/review/p6-test-report.md:131`; named artifact: real Auto-preset run recording provider/model route, rubric version, prompt and verdict (2026-12-08: still missing) |
| U4 | Lane CI reproducibility on a fresh Linux runner | CLOSED | `docs/review/p6-test-report.md:132`; p6-host-lane run `48123952830` (success, headSha `922e89e`, created `2026-12-08T17:54:57Z`) and run `48116878465` (success, headSha `f3cea0b`, created `2026-12-08T17:19:31Z`) — GitHub Actions records, read 2026-12-08 |
| U5 | Host-line citations after any host bump | pinned + gate (class C after a bump) | Pin `0.2.2-rc.5` at `tools/p6-host-lane.sh:88`; manual recheck rule at `docs/architecture/p6-design.md:872` (2026-12-08: pin unchanged, no automated re-run) |
| U6 | C9-M1 product mutation (remove `prepend: true` / downgrade a PACT deny in host code) | OUT OF SCOPE (class C) | Not attempted in P7: mutating the host auto-review bundle stays out of scope, recorded at `docs/plans/p7-post-p6-heads-plan.md:105` (2026-12-08) |
| U7 | Claim-matrix detection of a deleted redundant witness | CLOSED by G-54 in this slice | `docs/conformance/witness-bindings.json` + `python/src/pact_harness/conformance/claims.py` (`claim_matrix_bound_witness_missing`) + the bound-deletion RED case and M1b replay in `python/tests/test_claim_matrix.py` (2026-12-08) |

Notes on the rows that stay class C:

- **U1** needs a human-experienced run of the real desktop app. Nothing in this
  slice produces one; a screenshot from a scripted lane would not be that artifact.
- **U3** needs a non-deterministic reviewer run recorded with its provider/model
  route, rubric version, prompt and verdict. The scripted lane verdict is not it.
- **U5** stays class C for the *next* host bump: the pin and the manual recheck are
  a mechanism, not an observation of a future pin. The rule is below.
- **U6** is out of scope by decision; there is no substitute artifact.

## 2. Drift measurement

Definition (repeatable): with a committed catalog of `live`, `packaged` and
`bridge` rows, and one recorded agent-scope capture:

- **live-row absence** = catalog rows with `availability: live` whose `native`
  name is absent from the capture, divided by the number of live catalog rows;
- **packaged-present** = packaged rows present in the capture, over packaged rows;
- **bridge-present** = bridge rows present in the capture, over bridge rows;
- **capture-not-catalog** = capture names with no catalog row, over capture names.

Measured 2026-12-08 against the capture identified in §4 (catalog: 64 rows =
51 live + 9 packaged + 4 bridge; capture: 60 names):

- **live-row absence: 1/51 = 1.96%** — the absent row is `cua`.
- **packaged-present: 4/9** — `exit_plan_mode` and the three `office_*` rows.
- **bridge-present: 4/4** — `pact_agent`, `pact_agent_memory_append`,
  `pact_task_metadata`, `stop_agent`.
- **capture-not-catalog: 2/60** — `propose_action`, `pua_reference`.

The measurement is honest only with its composition: the capture is a desktop
agent-scope record, not the committed `sdk-bindings` snapshot, so the numbers
qualify drift; they do not authorize a catalog re-stamp. The full argument and the
flip path are in `docs/review/p7-catalog-capture.md`.

## 3. Re-pinned baselines

Re-pinned baseline at the v0.8.0 head: **Python 821 / Node 247 / conformance 48/0 /
class-B 16/16**.

| Suite | Command | Measured | Where / when |
|---|---|---|---|
| Python | `PYTHONPATH="$PWD/python/src" python3 -m pytest python/tests -q` | 821 passed, 1 warning (68.02 s) | `922e89e` (P6 merge) and re-measured at `4cab773` on 2026-12-08; pre-slice baseline |
| Node | `env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js` (bundled node v24.21.0 on PATH) | tests 247, pass 247, fail 0 | `7dc7751` on 2026-12-09; the directory form needs node v26 and an inherited `CLAUDE_CONFIG_DIR` fails one test |
| Conformance | `PYTHONPATH="$PWD/python/src" python3 -m pact_harness.cli conformance` | 48 checks across 24 frames; registrations 34/34 exercised; failures 0 | `4cab773` on 2026-12-08 |
| Class-B host lane | `gh run view 48123952830` | 16/16 checks, 0 failed, 0 NOT RUN | run of 2026-12-08T17:54:57Z at `922e89e`; not re-run in this desktop session |

**Delivered baseline: pre-slice 821; slice +45 collected tests; 866 collected / 865 passed + 1 skipped by default; opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → 866 passed; release line `v0.9.0`** — measured on the delivered code tree plus these docs edits on 2026-12-09: `PYTHONPATH="$PWD/python/src" python3 -m pytest python/tests -q` → the tuple above (1 skipped, 1 warning); with `PACT_JOURNAL_LIVE_STORE=1` → all collected tests pass; `PYTHONPATH="$PWD/python/src" python3 -m pact_harness.cli conformance` → 48 checks / 24 frames / 0 failures; Node 247 and class-B 16/16 unchanged. The release tag is created after merge, so the release line is `v0.9.0` and no commit sha is pinned (the tree measured is the commit PLUS this change set).

**Measurement environment.** Full-suite counts require node on `PATH`: prepend
`/Users/mj/.pyenv/versions/3.14.6/bin` and
`/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin`
before measuring (bundled node v24.21.0 + Python 3.14.6 observed). Without node the
node-backed tests fail (12 false failures were observed mid-session); this is a
runner prerequisite, not a code issue. The exact working Node invocation is
`env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js` → tests 247 /
pass 247 / fail 0: the directory form requires node v26, and an inherited
`CLAUDE_CONFIG_DIR` makes one test fail.

History: the P6 test report recorded **801 passed** and the P6 integration review
recorded **818**; both were stale by the merge round. Those two pages now carry the
re-pinned 821 with the original counts noted, so a reader is not asked to trust a
number that the tree no longer produces.

## 4. Capture identity (U2)

- Path: `/Users/mj/.pact/pact-harness/dsh-activation.json` (machine-local; the
  bridge rewrites it on every activation — this is a point-in-time identity, not a
  stable artifact).
- `activatedAt`: `2026-12-08T18:20:06.708Z`; `pid`: 57493; mode `shadow`;
  playbook `/Users/mj/.dsh/profiles/desktop/pact-playbook.json`.
- `tools.scope`: `agent`; 60 names, including `exit_plan_mode`; `pluginRoot`
  null; registrations: persona true, 13 commands, 34 skills.
- sha256: `ba90840d17e100b7fecd48891317ede5326eb732880bdc2e687f8f864debdc65`.

The binding test asserts this literal identity from the ledger and **does not read
or recompute the machine-local file**. If the file is rewritten differently, that
is a new artifact with a new identity, not a silent re-stamp.

## 5. Journal lifecycle (G-57 input)

The lifecycle model follows the pinned vendor's real completion shapes, not naive
start..end containment. The full model and its evidence live in the docstring of
`python/tests/test_session_journal_invariants.py`; this section records the
claims the ledger makes.

**Canonical trailing set.** After a close the vendor's SessionEnd hook writes one
bare `session_end` (`hooks/session_end.py:1695-1697`) and then
`cleanup_summary` (`:1779-1790`); `/PACT:wrap-up` writes
`session_end(source=wrap-up)` then `session_consolidated`
(`commands/wrap-up.md:161-171`), and the later SessionEnd hook writes its own bare
end. The vendor's own test calls `start -> wrap-up end -> bare end` "ends
cleanly". So the canonical trailing set is `{cleanup_summary,
session_consolidated, session_paused}` plus at most ONE bare `session_end` after a
wrap-up end. These are normal completion, not defects, and trailing events are
never findings.

**Branch C (open PR).** `/PACT:wrap-up` branch C writes `session_paused` AFTER
the wrap-up end (vendor `commands/wrap-up.md:241`; event schema
`commands/pause.md:60-95`). `session_paused` is in the canonical trailing set
unconditionally as a deliberately conservative superset: only branch C is
documented, and plain-close pause tolerance is a superset, not a canonicality
claim. The branch-C fixture PASS and the 8d763b06 terminal-gap WORK FAIL are the
two poles of the model.

**The real anomaly.** `8d763b06-2970-477c-bff9-40d61e856854`: WORK events appear
in the terminal gap after a `session_end{source: wrap-up, pr_number: 35,
pr_state: MERGED}` at `2026-12-08T17:56:36Z` with **no new session_start** — the
release session resumed activity before its own bare end. It is detected as
`work_outside_session`, and the identical shape is committed as a synthetic
fixture, so the FAIL path runs on CI rather than only against the live store.

**Terminal-gap bookkeeping allowance.** `lifecycle_decision` and
`task_metadata_snapshot` are allowed positionally only in the terminal wrap-up
gap before the canonical bare end; every other work type in that gap remains a
`work_outside_session` finding. Work after a PLAIN close with no new start is the
same defect class: any close is terminal for work classification. The PRE-any-close
wrap-up-gap comparison dropped work findings 924→663 with `duplicate_session_end`
unchanged (snapshot at time of writing; the store grows).

**Superseded claim.** An earlier revision called the two-end pattern (a wrap-up
end followed by the SessionEnd hook's bare end) a defect. That is canonical
vendor behavior; the claim is withdrawn.

**Rules (four).** `session_start_while_open` — a `session_start` arrived while
the previous interval had no `session_end` yet. The rule is source-aware: a
recovery source (`resume`, `compact`, `clear`, `fork`, `prompt`) is legitimate
while open (vendor `protocols/pact-state-recovery.md`; `session_init.py:2245-2255`),
while `startup`, missing or unknown sources remain violations — this removed the
five local false positives; `work_outside_session` — a work
event before any start, or after ANY terminal close (plain or wrap-up) with no
new start;
`duplicate_session_end` — anything but the canonical single bare end after a
wrap-up end (a second bare end for one start, a second wrap-up end, any close
after the interval already closed); `session_end_without_start` — an end before
any start (defensive; no canonical vendor sequence opens with an end).

SCOPE LIMIT -- ANCHORED JOURNALS: the monitor's rules apply to anchored journals (at least one `session_start` OR `session_end`); `session_start` is a lead-only vendor write (`hooks/session_init.py:2222-2228`, "#877 lead-only write"), so unanchored journals are the excluded class - a child/teammate journal may legitimately contain no start, and a lead journal whose start write failed but that has an end stays anchored. `scan_journals` keys findings by `<project-slug>/<session-id>` with a suffix-based known-anomaly lookup.

**Live observations (cold-10).** `6e06297b-9419-452f-a30b-3d71f121fcc4` (this session) is flagged for the ~176-event segment between its plain `session_end` and the later resume `session_start`; `2949f760-94ce-41f0-9675-f82ab472dc2f` is flagged for plain-close work. Both are review-and-report observations under the committed any-close rule - the
model is not silently widened beyond it. The current any-close anchored total at
the round-11 head is **1287 work findings / 14 duplicate ends**, recorded as a
measured snapshot, not a live claim. All live-store counts in this section
(924→663, 1287/14, the ~176-event segment and 2949f760) are **snapshot at time of
writing; the store grows**.

**Honest limits.** Any close (plain or wrap-up) is terminal for work
classification: work after a plain close with no new start is the same defect
class, while the positional BOOKKEEPING allowance stays wrap-up-gap-only; the
live-store leg is
opt-in (`PACT_JOURNAL_LIVE_STORE=1`) and default-skips, so the reproducible count
excludes it (opt-in: 864 passed); it applies the rules to ANCHORED journals only -
an anchor is at least one `session_start` OR `session_end` - excludes unanchored
journals from rule findings and names them explicitly (a child/teammate journal
may legitimately lack a start, and a lead journal whose start write failed but
that has an end stays anchored), and reports the findings map while asserting the
known anomaly's presence, never that a live journal is clean; a vendor update
that adds a canonical post-close event type requires widening the trailing set
with evidence. Further
limits: a non-string journal `type` is recorded malformed at `read_journal`
(`check_lifecycle` assumes strings for synthetic callers); the real-child timeout
stderr tail is platform-dependent — it passes on this macOS/py3.14 and the
contract falls back to `timed_out` plus a bare problem if a platform drops
partial stderr; in-tree symlinks for the witness sidecar are allowed under
containment semantics, while out-of-tree escapes are
`claim_matrix_schema_invalid` and are never read.

Writers: `session_init.py:2246-2256` (skipped when the hook fails) and
`session_end.py:1695-1699` (unconditional). Consumers: `wrap_up_closed`,
`check_unpaused_pr`, state recovery and the backlog anchor. G-57 delivers the
journal lifecycle checker as a **four-rule test-side monitor** (no production
consumer: `pact doctor` and state recovery do not report it) and the bounded
hook-stderr diagnostics, which are harness-side; the journal writer ordering
itself is vendor-owned and is not changed here.

## 6. Honest limits

- **The surfaced stderr tail is untrusted model-visible text: sanitized, not
  redacted.** ANSI escape sequences and control characters other than newline/tab
  are stripped first (no ESC or C0/C1 control character reaches the diagnostic);
  the 2,000-character bound is applied to the SANITIZED text (the budget measures
  surviving diagnostic text, not raw escape bytes); the retained tail is labelled
  `[untrusted hook stderr]` and a cut is marked. The sanitizer is not a terminal
  emulator: an unterminated OSC/DCS payload may survive, though no control
  character does (stricter OSC/DCS parsing and the targeted bidi/zero-width set are
  closed by P8's scanner; see docs/review/p8-evidence-ledger.md). The guarantee is
  ESC/C0/C1 only: all Unicode category-Cf characters other than P8's targeted set
  remain. Paths, URLs and tokens still surface verbatim, and a traceback
  can quote model- or task-derived text; hooks must not print secrets (G-62 closed
  with this witness). The sanitization scope is stderr-derived text only: a
  payload-supplied `permissionDecisionReason` is the hook's own message and is
  passed through unsanitized and unbounded by design. The stderr-tail guarantee
  covers non-zero exits and timeouts only: exit-0 malformed-stdout and
  unknown-decision hook_errors carry no stderr tail.
- **The surfaced stderr tail persists in the transcript.** The up-to-2,000-character
  tail reaches the model-visible `hook_error` diagnostics and is retained in the
  conversation transcript; sanitization removes control characters, **not
  secrets**. Hooks must not print secrets or credentials.
- **The witness binding binds witness identity only, not rung or class.** Deleting
  a bound entry is red, but a silent rung/class inflation still passes (verified
  CP3→CP5 during P7 remediation). Binding rung/class is registered as G-60.
- **The committed witness sidecar is a complete snapshot; the runtime evaluator is
  one-directional.** Any witness addition, removal, reword or duplicate requires
  the sidecar edit in the same change (strict per-capability multiset equality);
  a demotion must drop its binding. At evaluation time an added witness is green,
  so review must confirm the sidecar moved with it.
- **The self-measured baseline covers the collected count only.** `PASSED` and
  `SKIPPED` are hand-maintained constants, so a skip conversion that leaves
  collection unchanged stays green until re-pinned (registered as G-64).
- **The journal invariant is a four-rule test-side monitor, not enforcement.** It
  does not guard the vendor write path; `pact doctor` and state recovery do not
  report it, and the live-store leg is opt-in (`PACT_JOURNAL_LIVE_STORE=1`) and
  asserts the known anomaly's presence, never that a live journal is clean.
  Wiring it into a consumer is registered as G-61.
- **The journal monitor still flags post-bare bookkeeping and `compaction_attributed`.**
  The positional allowance covers the terminal wrap-up gap only; 342+82 post-bare
  `lifecycle_decision`/`task_metadata_snapshot` events and `compaction_attributed`
  still flag in the local store until vendor evidence widens the model (registered
  as G-65).
- **Payload-supplied channel text is sanitized and bounded per policy (G-66 closed by P8).**
  `permissionDecisionReason`, `systemMessage`, `additionalContext`,
  `custom_instructions`, top-level `reason` and `launch_error` are strip-then-head-bound
  by `sanitize_directive_text` (deny/ask 4,000; block 4,000 policy-only; context 8,000;
  systemMessage/custom_instructions/launch_error 2,000) with no untrusted label;
  `DecodedHook.problem` stays the bare outcome sentence and the launch text rides the
  message. Content distrust remains (prompt injection, homoglyphs); the bounds are
  policy, and the block bound is unmeasured (policy-only). The G-62 stderr path is
  unchanged for the 11 pinned G-62 witnesses; the scanner's unterminated OSC/Cf changes
  are by design.
- **The P7 peer-review `artifact_paths` emit was skipped.** The peer-review command dispatch block did run (12 `review_dispatch` events, all PR #37, the cold reviewer listed every round), so its `artifact_paths` emit instruction was in force; the P7 journal carries exactly one `artifact_paths` event in 829 (plan-mode, `docs/plans/p7-post-p6-heads-plan.md`) and zero `peer-review` events. Doc paths in `agent_handoff`, `dispatch_decision` and `task_metadata_snapshot` are incidental mentions, not path-only recovery pointers. Registered as G-67 (registered only, not claimed in P8).
- **The conformance report carries the hook outcome, not the stderr tail.**
  `conformance/suite.py` `CheckResult` intentionally surfaces only the hook outcome
  (`frame`, `event`, `hook`, `exit_code`, directive *kinds*, `ok`, `detail`), not
  the `hook_error` stderr tail; the tail is in the decoded directives and the
  `hook_error` notify — the G-57 claim is about the notify diagnostic, not the
  conformance report.

## 7. What P7 does not claim

- No catalog flip: `exit_plan_mode` stays `availability: packaged`; see
  `docs/review/p7-catalog-capture.md`.
- No new GUI, reviewer, or host-mutation evidence: U1, U3 and U6 remain class C.
- No automated host-bump re-run: U5 is pinned plus a human gate.
- No vendor edit and no pin bump.
