# P6 — systematic claim-to-witness audit (task-65)

> Independent audit of every prose claim P6 introduced. Scope: `git diff origin/main...HEAD`
> (base `9948504`, head `704bea4`; branch `p6-dsh-integration`) in
> `/Users/mj/Sites/pact-harness/.worktrees/p6-dsh-integration`. The working tree had one
> uncommitted edit (`docs/review/p6-integration-review.md`, the lead's round-3 synthesis); it is
> audited and marked **uncommitted** below.
>
> **Method.** For each claim: quote it with `file:line`, name the witness that should establish
> it, then read/run that witness. A witness must be a runnable test, a lane check, or a recorded
> artifact; prose in another doc is not a witness; a class-C claim needs its artifact path.
> Verdicts: **bound** (the named witness establishes the claim), **overstated** (the witness
> exists but establishes less, or a different mechanism, than the prose says), **unbound** (no
> runnable/recorded witness establishes the claim).
>
> **Why this audit exists.** Two remediation cycles failed on one class: a prose claim names more
> evidence than its witness establishes. Round 3's cold lane still found the CI workflow header
> claiming the lane proves the G-16 *defer* rule when the lane only witnesses the *native-ask
> premise*. This pass treats that as one instance of a pattern and checks every P6-introduced
> claim in the eight scoped areas, including every claim-matrix witness parenthetical.
>
> **Verdict: the class is not a single comment.** 4 claims are unbound and a further 17
> statements plus 13 claim-matrix witness entries (across 10 of 30 rows) overstate their witness.
> The recurring defect is concentrated in the **claim-matrix witness parentheticals** and in
> **quoted evidence records** (a quoted lane run predates the round-3 split; the CI artifact does
> not retain the session log the checker asserts from). None of this is a code-correctness
> blocker; all of it is fixable in one scoped documentation/evidence round. The actionable list
> is §8, grouped by owner.

## 0. What I ran (and did not)

Ran, from the worktree:

```
PYTHONPATH="$PWD/python/src" python3 -m pytest python/tests/test_claim_matrix.py -q   # 14 passed
PYTHONPATH="$PWD/python/src" python3 -m pact_harness.cli doctor --adapter dsh --json  # exit 0
```

Doctor: `errors: []`; claim summary `rows 30 / claimed 23 / unproven 0 / declared-unsupported 7`;
rungs `CP1 7, CP3 5, CP5 18`; profile `pact @ 0.2.2-rc.5, sdk-bindings`; bundles
`{plugin_market: null, plugin_manager: null, source: "legacy"}`; 38 warnings (30
`catalog_tool_not_live` + `catalog_capture_scope_unknown` + 6 others). This matches
`docs/review/p6-test-report.md` F3 and the current docs.

Host source verified by reading the installed `0.2.2-rc.5` `app.asar` (the same read-only
`/tmp/asar-read.js` the PREPARE probe used): auto-review `:741/:770-776/:781` and `denied()`
shape; forge `provider.ts:343-354`, `gh.ts:54-56`, registry `:113/:121/:564`; plan-mode
`:280/:375`; `dsh-tools` `:303-307`, `pipeline.ts:476-477`; `dsh-user-approval` `:64/:301`;
`forge-bundle/cordis.patch.yml`; `~/.dsh/profiles/desktop/package.json`.

Not re-run here: the class-B host lane (recorded runs exist in
`docs/review/p6-plan-mode-lane.md` and `p6-test-report.md`; the cold lane re-ran it at
`704bea4`) and the full node/pytest suites (TEST-phase artifacts). Verdicts about what a test
asserts are from reading the test; verdicts about runner behavior are from the recorded runs.

## 1. The headline: the same class, four times

**U1 — `ui.notify` has no witness for its only claimed behavior.** `docs/conformance/claim-matrix.json:255-260`
claims `ui.notify` (CP3) with witnesses `approval.test.js (additive directive rows)` and
`wire.test.js (notice directives rendered as in-context messages)`. The approval test
(`:386-393`) only asserts that additive `inject`/`notify` directives produce **no pre
decision**; it never renders them. The wire test (`:236-267`) uses a `notify` directive only to
show that an **off gate drops it**; no test in `adapters/dsh/test` or `python/tests` asserts
that a `notify` directive becomes an in-context message at any sink (post-execute `:1834-1852`,
pre-step `:1866-1876`, session start `:2005-2016` all concatenate `noticesOf`, but none is
driven with a notify). The row's own `honestLimit` correctly degrades the claim to "an injected
model message" — but that injected-message behavior is exactly what is untested. **Verdict:
unbound.** Fix: add a post-execute case to the existing "post-execute attaches injected context"
test (or a sibling) with `{kind:'notify', level:'info', text:'…'}` and assert it lands in
`additionalContexts`; then the witness text is true. RED today.

**U2 — the workflow header still claims the G-16 defer rule.** `.github/workflows/p6-host-lane.yml:5-8`:
"Proves … exit_plan_mode fires exactly ONE host-native plan-review ask and PACT renders NO ask of
its own **(the G-16 defer rule)**". The lane script itself (`:6-10`) already says the opposite:
the lane witnesses the native-ask *premise*; it does **not** witness the defer because no PACT
gate asks about `exit_plan_mode`, so there is no PACT ask to observe being deferred; the defer is
class-A at the sink (`adapters/dsh/test/wire.test.js`). The lane's `g16-b3` absence check is a
premise, not defer evidence. **Verdict: unbound (as stated).** Fix: replace the two header lines
with the lane's own split: "witnesses the native-ask premise (one host ask fires and is answered;
zero `approval/asked` for exit_plan_mode on a path where no gate asks). It does NOT witness the
G-16 defer — that is class-A at the sink (`adapters/dsh/test/wire.test.js`)." This is the known
cold-r3 S1 item; the audit confirms it is still present at `704bea4`.

**U3 — the review synthesis overclaims the capture repair.** `docs/review/p6-integration-review.md:58`
(**uncommitted**, lead's round-3 synthesis): "capture repair confirmed end-to-end (scope agent,
33 names incl. exit_plan_mode)". The 33-name agent-scope record is the **headless throwaway**
`PACT_HOME` record from the lane; the lane record itself says this is "not a live re-stamp of the
desktop record" (`docs/review/p6-plan-mode-lane.md:134-138`), and `p6-test-report.md` U2 lists
the desktop re-record as **unproven**. **Verdict: overstated (the desktop half is unbound).**
Fix: "capture repair confirmed end-to-end **in the headless lane** (scope agent, 33 names incl.
`exit_plan_mode`); the desktop activation re-stamp remains unproven (U2)".

**U4 — the lane's artifact claim is false for the session log.** `docs/review/p6-plan-mode-lane.md:209-211`:
"The lane's artifacts (`checks.txt`, session/model logs) are copied to `PACT_P6_LANE_OUT`".
`tools/p6-host-lane.sh` cleanup (`:134-148`) copies only `$ART/*.jsonl|txt|log|err`; the durable
session log the checker asserts from is `$DSH_HOME/sessions/<slug>/<id>/session.v4.jsonl.zstd`,
which stays in the throwaway workdir that cleanup deletes unless `PACT_P6_LANE_KEEP=1`. In CI the
"Keep the run record" step uploads `.p6-host-lane/` and would therefore **not** contain the
session log — the primary evidence for every g16/c9 check. **Verdict: unbound as stated.**
Fix (preferred, code): in `cleanup`, `cp` the session `*.zstd` logs into `$OUT` (or have the
checker copy them to `$ART`) so a red CI artifact is self-contained. Alternative (doc): amend the
record and the workflow comment to say the session log requires `PACT_P6_LANE_KEEP=1`, and add
that to the reproduction index.

## 2. Overstated statements outside the matrix

| # | Claim (file:line) | Witness | Verdict / why | Exact fix | Owner |
|---|---|---|---|---|---|
| O1 | `tools/p6-host-lane.sh:35-36` "every assertion below is class B (real host, **CI-reproducible**…)" | `.github/workflows/p6-host-lane.yml` + recorded macOS run | **overstated**: the workflow has never run on a Linux runner; the record says so (`p6-plan-mode-lane.md:206-208`) and TEST lists it unproven (U4). "CI-wired" is true; "CI-reproducible" is unproven. | "class B (real host, CI-wired through the headless runtime; the workflow has not yet run on a Linux runner — record §9)". | impl |
| O2 | `tools/p6-host-lane.sh:390` "the live DSH/PACT **stores** are unchanged ($LIVE_PRE)" | `snapshot()` covers exactly 3 paths: `~/.pact/…/dsh-activation.json`, `~/.dsh/profiles` (names/mtimes), `~/.claude/pact-sessions` | **overstated**: "stores" reads as all live state; the record §9 itself calls it a "targeted live-state hash". | "the sampled live stores (activation record, `~/.dsh/profiles`, `~/.claude/pact-sessions`) are unchanged". | impl |
| O3 | `tools/p6-host-lane.sh:341` "PACT bundle + declared bundles verified" | `read_bundles` checks only `p6-lane-harness` (g16) and `auto-review` (c9); PACT membership is implied by `pact_harness install` rc | **overstated**: the check never reads the PACT entry. | Either add the PACT bundle name to the `read_bundles` case, or say "install rc + declared bundles verified". | impl |
| O4 | `tools/p6-host-lane.sh:16` "the lane prints this table at start" | `:195-201` prints a two-line REAL/SCRIPTED disclosure, not the §2 table | **overstated** (minor). | "prints this disclosure at start". | impl |
| O5 | `tools/p6-host-lane.sh:28-29` "a stage that aborts before emitting becomes a leg-completeness FAIL" | `abort_stage` protects install/g16-run/c9-run/isolation/checker; prerequisite failures (dsh/pnpm/zstd/host-pin, snapshot, git init, provider start) `exit 1` directly | **overstated** (minor): no short green run, but not a guard FAIL line. | "a stage that aborts after a guard checkpoint becomes a leg-completeness FAIL; prerequisite failures exit non-zero". | impl |
| O6 | `tools/plan_mode_lane_provider.py:14-16` C9C: "…so the reviewer's own ask is **rejected by the approval seam** instead of hanging" | lane record §6; design §5.3/§5.5; c9-b4 | **overstated / stale design claim**: on 0.2.2-rc.5 the allow/allow branch **executes with zero `approval/asked`**; `APPROVAL_REJECTED` is unreachable under `never` (the record carries exactly this correction). | "…under `never` the allow/allow branch executes with no approval ask (the ask branch is unreachable on this host build)". | impl |
| O7 | `tools/plan_mode_lane_provider.py:231` `'tool_bash': '"name":"bash"' in seen.replace(' ', '') or 'bash' in seen`; and `tools/p6-host-lane.sh:26` "Nothing asserted below is a self-fulfilling scripted value" | c9-b1 reads `state.sees` from the provider log | **overstated**: the `or 'bash' in seen` clause is near-tautological (the reviewer system/history contains "bash" text), so the "bash" half of "retained the exact call (bash + force-push arguments)" is not discriminating; and c9-b1 *is* read from the scripted provider's log (the record §9 admits this, contradicting the §2 "not from the script"). | Drop the `or 'bash' in seen` clause; require the structured tool-use name (parse the message block or the normalized serializer); then O7's universal is true. Record §2: "read back from the durable session log or from the provider's record of the host-assembled request". | impl/arch |
| O8 | `docs/review/p6-plan-mode-lane.md:85-86` quotes of `g16-b3`/`g16-b4` | current lane text | **stale artifact**: the quoted run predates the round-3 evidence split. `:85` says "(the approval seam is PACT ask path)"; current code says "(native-ask premise, not defer evidence)". `:86` truncates the current parenthetical ("absence is informational"). The record presents the block as the current lane's recorded run. | Re-run at HEAD and re-stamp the block, or annotate the block "recorded before the round-3 evidence split; behavior unchanged, text below is the pre-split parenthetical". This is known cold/test item (:85), but it is the exact class. | arch |
| O9 | `adapters/dsh/index.js:288-292` "the static no-invocation test pins **exactly one occurrence each**" | `python/tests/test_dsh_adapter.py:193-208` | **false**: the test pins exactly **one `safeService` probe each** and **two total occurrences** per service (the design §6.3 records this CODE correction). | "pins exactly one `safeService` probe each and two total occurrences per service". | impl |
| O10 | `adapters/dsh/index.js:1803-1811` "so an enforced deny **has already returned** and can never become a defer" | sink control flow `:1798-1812` | **imprecise** (known cold-r3 N1): the deny is a decided `decision`, returned after the defer check; it has not "returned" from the sink. | "an enforced deny is already a deny decision (not an ask), so it cannot become a defer". | impl |
| O11 | `adapters/dsh/test/c9_coexistence.test.js:1-31,143-158` "miniature of the **documented host waterfall**"; A1c reviewer denial shape | host `denied()` returns `{kind:'deny', reason, info:{name:'AutoReviewDeniedError', code:'AUTO_REVIEW_DENIED'}}` (`auto-review/src/index.ts:696-705`) | **overstated fidelity** (known cold-r3 N3): the fixture returns `{error:{name,code,reason}}` — the downstream *result* shape, not the host *PreToolDecision*. The header says the denial shape is modelled from design §5.1, but the design gives no shape; the host source does. | Return the host decision shape `{kind:'deny', reason, info:{…}}` from `makeReviewer` and adjust A1c/A1d assertions; or reword the header to say it models the observed result shape, not the listener decision. | impl |
| O12 | `python/tests/test_claim_matrix.py:1-11` "mutation controls prove **each binding** bites" | the file's mutation controls | **overstated**: controls cover witness-path deletion, CP6, declaredBy off-by-one, status enum, unproven class/artifact, adapter mismatch — not evidenceClass, `honestLimit` non-emptiness, or witness parentheticals (design §1.11 says the last is review-audited, not machine-checked). | "the mutation controls prove the schema/rung/witness-path bindings bite; witness parentheticals are review-audited (§1.11)". | impl |
| O13 | `python/tests/test_docs_unsupported.py:223-233` `test_dsh_only_rows_are_bound_both_ways` | the test body iterates **zero** rows (no DSH-only row exists) | **overstated name**: the two-way binding is proven by the sibling `test_the_dsh_only_direction_is_enforced`; this test is a vacuous loop today. | Rename to `test_dsh_only_rows_are_bound_both_ways_if_present` and assert the current row set is empty (so the "landing pad" is explicit). | impl |
| O14 | `adapters/dsh/test/wire.test.js:1887` "defers a PACT ask on exit_plan_mode **to the host ask**" | the test asserts `next()` runs + the info log; the fake `next` does not render a host ask | **overstated (minor)**: the class-A test proves the bridge's defer (next runs), not the host's ask; the host ask is the class-B lane's evidence. | "defers the PACT ask at the sink (next() runs); the host ask is the lane's class-B evidence". | impl |
| O15 | `python/src/pact_harness/conformance/catalog.py:338-344` `catalog_capture_global_scope` warning: "N catalog row(s) marked live **are agent-scoped in a preset-based profile**" | `live_scope == "global"` only proves the capture was deployment-global; the rows may be absent for other reasons | **overstated cause** (known cold-r3 S2): the structural-warning branch collapses per-row drift and asserts the cause. | Name the rows and say "consistent with agent-scoped mounting; per-row cause not determined": e.g. `…; N row(s) marked live are absent from the deployment-global capture (agent-scoped in a preset-based profile is the expected cause): <names>`. Update design §2.6 with the same text. | impl |
| O16 | `docs/review/p6-test-report.md:140` F4 "docs/preparation/p6-lane-design.md §6.2 C9-B4 **is stale** (expects APPROVAL_REJECTED)" | current lane design §6.2 | **stale claim**: round 3 corrected the lane design; the §6.2 C9-B4 row now records the observed no-ask contract. The report is head-stamped `eb3e562`, but the PR now ships a report saying a doc is stale when it is fixed. | Annotate F4 as "fixed in 704bea4 (lane-design §6.2 corrected)". | arch |
| O17 | `docs/architecture/p6-design.md:660-661` §5.5 witness strings for `control.tool.veto`/`control.tool.ask` | current claim-matrix strings | **stale spec**: round 3's evidence split rewrote both witness entries and added the lane `c9-b4` entry to `control.tool.ask`; the design still quotes the pre-split strings. | Update §5.5 to the three current strings, or mark it "pre-split spec; round-3 split supersedes the witness strings (matrix is SSOT)". | arch |

## 3. Claim-matrix witness entries that do not establish their parenthetical

These are the highest-value new findings: 10 of 30 rows carry at least one false or misleading
witness entry, even though the row is usually still supported by another (sometimes uncited) test.
"Row verdict" is the capability claim; "defect" is the witness string.

| Row | Witness entry (file:line) | What the witness actually does | Defect | Fix |
|---|---|---|---|---|
| `event.session.start` | `lifecycle.test.js (SessionStart adopted from the host session)` (:18) | `lifecycle.test.js` has **no** SessionStart/adoption test (its tests are stop_agent/send/wake/memory; grep finds no `SessionStart`). Adoption is proven by `tools/lifecycle-lane.sh resume-session-start-source` (`:408`), already cited, and `wire.test.js` uses SessionStart only as a fixture. | **unbound entry** | Delete the entry (the lane + event_coverage already bind the row). |
| `event.tool.post` | `handoff_verify.test.js (real handoff-verification engine through post-execute)` (:63) | `handoff_verify.test.js` never emits `tools/post-execute`; it calls `handoff.dispatchVerified` directly (G-50). | **unbound entry** | Cite the real post-execute witnesses: `approval.test.js` (W-APR-1 block rows render at the post-execute sink, `:340-382`) and `wire.test.js` ("post-execute attaches injected context", `:193-202`); keep handoff_verify only as "G-50 dispatch verification after a completion (not the sink)". |
| `event.tool.post` | `tasks.test.js (task-mirror path after the tool result)` (:64) | `tasks.test.js` tests `lib/tasks.js` mirror/claim functions; the post-execute call site is `index.js:1822` and is not driven there. | **overstated entry** | "tasks.test.js (the `claimCompletion` mirror path the post-execute sink calls)" or move the sink witness to `wire.test.js`/`event_coverage.test.js`. |
| `event.tool.fail` | `approval.test.js (gate rows driven through the error result)` (:75) | `approval.test.js` has no `isError: true` result anywhere (grep); its post-execute rows use `{isError:false}`. The `tool.fail` driver is in `event_coverage.test.js:227-232` (already cited). | **unbound entry** | Delete the approval entry; optionally cite `event_coverage.test.js` (isError failure kind) only. |
| `event.turn.stop` | `approval.test.js (W-APR-1 stop_background_gate block)` (:164) | The W-APR-1 block-row test drives `tools/post-execute` (`:340-382`), not `agent/turn-stopping`; the direct sink test is `wire.test.js` "turn-stop honours the per-gate table" (`:1440-1470`). | **misattributed sink** | Add `wire.test.js (turn-stop honours the per-gate table: shadow/enforce/off vectors)`; keep approval only as "the gate's block rendering generally". |
| `event.agent.start` | `lifecycle-lane.sh (spawn phases)` (:96) | The lane has no spawn check in its 35-check list (install/pause/resume/refresh/worktree/stop-wake/memory/transitions/doctor/isolation); its stop/memory phases do spawn members, but no check asserts `subagent/start`. | **overstated entry** | Delete it (event_coverage + orchestration-lane already bind the row), or reword "the stop/memory phases spawn real agents (no check names the spawn event)". |
| `event.agent.idle` | `lifecycle-lane.sh (wake-ledger consumption, W-L2)` (:121) | The lane check is named `wake-ledger-dispatch-consumed` (`:663-700`); `W-L2` appears nowhere in the lane. | **misnamed check** | "lifecycle-lane.sh (wake-ledger-dispatch-consumed)". |
| `control.tool.ask` | `approval.test.js (W-APR-2 bootstrap_gate ask round-trip through the host approval seam)` (:188) | The W-APR-2 test (`:395-435`) explicitly proves the decoded ask is **gate-less** (the old `bootstrap_gate` tag was a wrong fixture) and asserts the sink returns `{kind:'ask'}`; it does not exercise the host approval seam. | **unbound entry (double error)** | "approval.test.js (W-APR-2: the gate-less decoded ask survives visibleDirectives and the sink returns it as `{kind:'ask'}`; per-gate entries cannot target it)". The host approval seam is class-B/class-C, not this test. |
| `ui.notify` | `approval.test.js (additive directive rows)` (:257) + `wire.test.js (notice directives rendered as in-context messages)` (:258) | See U1: neither renders a notify; the only notify uses assert "no pre decision" and "off gate drops it". | **unbound row behavior** | Add the sink test (U1) and reword: "wire.test.js (post-execute renders a notify directive as additionalContexts)" + "approval.test.js (additive directives never become a pre decision)". |
| `native.task.board` | `tasks.test.js (team_task_* mirror + metadata channel)` (:279); `lifecycle-lane.sh (G-41 transitions; task mirror)` (:280) | `tasks.test.js` contains no `team_task_` string and does not drive the board tools; the tool path is `wire.test.js`/`event_coverage.test.js`. The lifecycle lane's G-41 phase drives host transitions but has no task-mirror check (grep). | **overstated entries (both)** | "tasks.test.js (mirror + metadata handling)"; add `wire.test.js (team_task_* mirror path)`; lane entry -> "(G-41 host transitions)" only, or cite the doctor `task_mirror` render if you want the mirror half. |
| `native.skills` | `wire.test.js (skills.registerProvider over the vendored tree)` (:301) | The test (`:984-1004`) builds a hand-made `writePlaybook` fixture and calls `registerSkills`; the vendored tree is exercised by the orchestration lane (`tools/orchestration-lane.sh`, already cited). | **overstated entry** | "wire.test.js (skills.registerProvider over an installed-playbook fixture)"; keep orchestration-lane as the vendored-tree/model-call witness. |
| `event.session.start` honestLimit (:21) | "role filter in `index.js:1885-1894`" | Those lines are the lead-only **capture** filter; the session.start emitter is `index.js:1990` (any `agent/created`), and the subagent-session distinction is the `isSubagentSession` mirror branch (`:1935-1940`). | **wrong pointer** | Cite `:1990` (emitter) and/or `:1935-1940` (subagent-session branch). |
| `event.session.end` honestLimit (:32) | "`docs/platforms/dsh.md:510-514`" | Those lines are the agent-memory paragraph / acceptance-lane paragraph; the G-51 statement is at `dsh.md:487` and `:516`. | **stale pointer** | `docs/platforms/dsh.md:516` (or `:487`). |
| `control.tool.ask` honestLimit (:194) | "`dsh-user-approval/src/index.ts:65-71`" | The "never -> rejected" statement is at `:64` (and the enforcement at `:301`); `:65-71` is the adjacent type/const block. | **off-by-one** | `:64` or `:301`. |

Rows otherwise bound (row-level): all 30 rows have at least one witness that exists and is
runnable; the defects above are about **what the parenthetical says the witness proves**. Only
`ui.notify` lacks a witness for its claimed behavior; the `event.tool.post` row's evidence is
present in the tree but not cited.

## 4. Stale paths, dates, and citations (design/docs)

| # | Claim (file:line) | Actual at HEAD | Fix |
|---|---|---|---|
| P1 | design §1.2 example `:48` `at: 2026-12-05` | `claim-matrix.json` / `tool-catalog.json` observed `at` is `2026-12-02` (round 3 reverted it; no post-repair capture) | `2026-12-02` (known arch-r3 item). |
| P2 | design §1.2 example `:52` `dsh.py:65` | the `event.tool.pre` declaration is `dsh.py:70` (`:65` is `frozenset(`) | `dsh.py:70` (known arch-r3 item). |
| P3 | design §2.5 `:411` observed block `at: 2026-12-05` | `2026-12-02` | `2026-12-02` (third value edit). |
| P4 | design §2.1 `:307-310`, §2.7 `:444`, §9 `:837` | pointers to files P6 itself edits are now stale: `docs/platforms/dsh.md:311`/"311-313" -> **334**/334-336 (row count); `tool_catalog.test.js:251` -> **299** (row count); `tool_catalog.test.js:207-228` -> **255-274** (B1 canonical bind); `tool-catalog.json:9` -> **10** (snapshot source); `catalog.py:180-190` -> **197-215** (observed validator) | Re-baseline the pointers, or mark §9/§2.1 as "pre-CODE line references; names are the contract". The known arch-r3 item covers only the three example values; these are the rest. |
| P5 | forge record `docs/review/p6-forge-probe.md:55-56` "The registry registers a provider and announces `forge/providers-changed` (`index.ts:29`)" | `index.ts:29` is the event **type declaration**; `register` is `:113`; the announce is `:121` -> `:564` (`ctx.parallel('forge/providers-changed', …)`). | Cite `:113` (register) and `:564` (emit), or `:29` as "the event type". |

## 5. Known review items — status in this audit

| Known item (review doc) | Audit status |
|---|---|
| cold-r3 S1: CI workflow header defer | **confirmed** (U2) — still present at 704bea4. |
| cold-r3 S2: doctor global-scope collapses rows / asserts cause | **confirmed** (O15). |
| cold-r3 N1: defer comment misstates sink flow | **confirmed** (O10). |
| cold-r3 N2: lane `tool_bash` near-tautological | **confirmed** (O7). |
| cold-r3 N3: c9 fixture deny shape differs from host PreToolDecision | **confirmed** (O11). |
| cold-r3 N4: test reimplements production predicate | **confirmed**: `test_claim_matrix.py:75-79` `_is_runnable` duplicates `claims.py:450-456` `_is_runnable_witness`; call the production helper. |
| arch-r3: design example values stale | **confirmed** (P1-P3) **and extended** (P4: five more stale pointers). |
| test-r3: lane record `:85` quotes pre-split run | **confirmed** (O8). |
| test-report F4: lane-design stale | **now stale itself** (O16) — round 3 fixed the lane design; annotate F4 as fixed. |

## 6. What holds (spot-checked, not a complete list)

- **Lane semantics.** The 15 named checks, the leg counts (8/10/15), the completeness guard
  (including the self-test seams), the NOT RUN policy (non-zero exit; no fabricated pass), and the
  G16/C9 check reasoning match the script and the recorded runs. `g16-b1` (one ask, callId
  match), `g16-b2` (approved text), `g16-b4` (active-before-call) and the c9-b1..b4 observables
  are correctly implemented; c9-b3's "PACT not consulted" inference is sound because the same
  force-push call would render PACT's enforced merge_guard deny (gate matrix: `merge_guard_pre`
  matcher `Bash`, parity proven; the lane install defaults enforce it).
- **Matrix structure/counts.** 30 rows over the 30-value enum; 23 claimed (18 CP5 + 5 CP3), 7
  `declared-unsupported` CP1; capability-only row keys; `declaredBy` lines all carry
  `Capability.<NAME>`; witness paths all exist; `claimed` rows all name a runnable test;
  `evidenceProfile` matches the catalog `observed` block; the evaluator's invariants and the 14
  claim-matrix tests pass. The counts in `dsh.md:382-383` and the doctor render are correct.
- **Adapters/claims.** No DSH-only capability exists today (computed: DSH claims 23, Claude Code
  claims 27, difference empty), matching `unsupported.md` and `claude-code.md`; the three
  availability directions and the 4 Claude-only / 3 no-adapter rows are bound by
  `test_docs_unsupported.py`; the 7 declared-unsupported rows bind to `Capability.<NAME>` and the
  bridge declaration.
- **Host mechanisms.** auto-review `{prepend:true}` + deny/never short-circuit + downstream
  passthrough + root `run_code` exemption; forge readiness `gh auth status` + scrubbed env;
  plan-mode `:280/:375`; `definitions(scope)` doc; approval `never -> rejected` and
  `unavailable -> APPROVAL_UNAVAILABLE`; `merge_guard_pre` Bash-only matcher. All verified in
  the installed asar.
- **Implementation tests whose parentheticals are accurate:** worker force-push deny; approval
  W-APR-1 gate modes; adoption_reconcile G-51; event_coverage drivers (all 13 kinds, including
  turn.stop/task.completed); native_ask cases 1-7 and the catalog nativeAsk two-way bind; capture
  repair tests (agent scope, precedence, empty-capture guard); c9 A1a/A1b (the modelled waterfall);
  wire turn-stop vectors; commands/skills registration; orchestration-lane secretary spawn; the
  doctor bundles legacy rendering and 38-warning profile.
- **Docs.** Catalog 64 rows = 51 live + 9 packaged + 4 bridge over the 52-name snapshot;
  `exit_plan_mode` row fields (packaged/source/nativeAsk/exempt) and reason; observed-block
  semantics; claim-matrix prose; unsupported direction preamble ("no DSH-only rows today");
  forge readiness/deletion record; test-report U-list and mutation log (as a point-in-time record at
  `eb3e562`).

## 7. Honest limits of this audit

- I did not re-run the host lane or the full node/pytest suites; "the test asserts/does not
  assert X" is from reading, and "the run did Y" is from the recorded runs. I ran the claim-matrix
  tests (14 passed) and `pact doctor` (0 errors, 38 warnings) only.
- I did not audit claims introduced before P6 (e.g., pre-existing lane headers, the lifecycle
  lane's own claims, gate-matrix rows) except where a P6 claim cites them.
- The line numbers above are HEAD-of-audit (`704bea4` + the one uncommitted review-doc edit); a
  later commit will shift them. The quoted text is the durable reference.
- The recorded lane run quoted in `p6-plan-mode-lane.md` is pre-round-3; I did not re-run the lane
  to mint a fresh quote (the cold lane's `15/15` at 704bea4 is the review record, not an artifact
  in the repo). That is why O8 recommends a re-stamp rather than asserting the block is wrong.

## 8. Fix list grouped by owner

**impl (code/tests/workflow/tooling/matrix):**
1. U2 workflow header defer wording.
2. U1 `ui.notify` sink test + matrix witness reword.
3. U4 copy the session `*.zstd` logs into `PACT_P6_LANE_OUT` (or amend the record + CI comment).
4. O1-O5 lane header/check texts; O6 provider C9C docstring; O7 `tool_bash` predicate (drop the
   `or 'bash' in seen` clause) and the §2 wording; O9/O10 index.js comments; O12 test header;
   O13 test name; O14 wire test name; O15 doctor warning (+ design §2.6 text).
5. Matrix witness fixes (§3 table): `event.session.start`, `event.tool.post`,
   `event.tool.fail`, `event.turn.stop`, `event.agent.start`, `event.agent.idle`,
   `control.tool.ask`, `ui.notify`, `native.task.board`, `native.skills`; honestLimit
   pointers `event.session.start`/`event.session.end`/`control.tool.ask`.
6. O11 c9 fixture deny shape + A1c/A1d assertions; N4 call the
   production `_is_runnable_witness`.

**arch (docs/design):**
1. P1-P4 design values/pointers; O17 design §5.5.
2. O8 lane-record re-stamp/annotation; O6/O7 record wording; U4 record §9 if the code fix is not
   taken.
3. P5 forge record citation; O16 test-report F4 annotation.
4. The `dsh.md:156` "end to end" phrase is defensible as the host seam, but consider "end to end
   at the host seam (the GUI panel stays class C)" to close the last ambiguity.

**lead:**
1. U3 review-synthesis capture wording (uncommitted).
2. Decide the fix round's scope from this list; all items are prose/evidence, no code-correctness
   blocker was found. If the round is scoped, the minimum set that closes the recurring class is
   U1, U2, U3, U4, O8, and the §3 matrix entries — the rest are precision.
