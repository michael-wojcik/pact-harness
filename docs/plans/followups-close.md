# Open follow-ups — close-out plan for every remaining item

Status: done/landed 2026-12-04 — executed by the follow-ups rollup (`followups-rollup`, the four code PRs #26-#29 integrated) plus the docs flips: G-15..G-19/G-29/G-31/G-32/G-50/G-51 are DONE (G-50/G-51 with mitigation and upstream links), and G-41/G-52 remain declared. The only remaining actions are operational: branch archive+delete with approval and the task-board bookkeeping.
Sources: docs/roadmap.md rows (verified on `9b1ad70`), the cited code/tests/lanes on that head, docs/plans/dsh-plugin-inventory.md, docs/plans/residuals-close.md, and the session journal at `~/.pact/pact-sessions/pact-harness/9e8b24c7-…/session-journal.jsonl` (25 `session_end` rows; PR #21-#25 each carry `pr_state: MERGED` + `merge_commit`).

## 1. Verdict definitions

- **CLOSE-WITH-EVIDENCE** — the item is already delivered; the exact witness is named and the register text can be flipped in a docs commit.
- **FIX-NOW** — a small, bounded implementation or doc action closes it; the action, owner and PR boundary are named.
- **DECIDE** — needs a lead/user decision with options; no code now.
- **ARCHIVE-THEN-DELETE-WITH-APPROVAL** (operational sub-class) — nothing left to build; the action is git/bookkeeping and needs explicit approval.

## 2. Summary

| Item | Verdict | Action | Owner | PR boundary |
|---|---|---|---|---|
| G-15 prose declarations | CLOSE-WITH-EVIDENCE | flip row to DONE with the registry/witness text | architect-p3 | docs PR with G-16..G-19 |
| G-16 approval mapping | CLOSE-WITH-EVIDENCE | flip row | architect-p3 | same docs PR |
| G-17 T0/id reconcile | CLOSE-WITH-EVIDENCE | flip row | architect-p3 | same docs PR |
| G-18 ABI spec + spec-only host | CLOSE-WITH-EVIDENCE | flip row | architect-p3 | same docs PR |
| G-19 GUI install path | CLOSE-WITH-EVIDENCE | flip row | architect-p3 | same docs PR |
| G-29 team-lead→lead address | FIX-NOW | address mapping + send-path test | coder-bridge-p3 | small bridge/test PR |
| G-31 missing-journal report | FIX-NOW | wrapper report + test + declare vendor behavior | coder-python-p3 | small Python+docs PR |
| G-32 host board semantics | FIX-NOW | honest semantics paragraph (+ assertion if cheap) | architect-p3 (+ coder-bridge) | docs PR |
| G-41/G-50/G-51/G-52 DECLARED | CLOSE-WITH-EVIDENCE (confirm) | none — already declared with evidence | — | — |
| v0.7.0 verified clause | FIX-NOW | add "(verified GitHub, PyPI and npm)" | architect-p3 | docs commit |
| §11 item 8 (P6 pointer) | DECIDE | keep as P6 input pointer (recommended) | lead | none |
| §11 item 9 (goal-loop caveat) | DECIDE | keep as documented host caveat (recommended) | lead | none |
| Plan-mode proposal | DECIDE | defer to P6 planning as the candidate brief (recommended) | lead/P6 | none |
| P6 top-3 candidates | DECIDE | defer/scope in the P6 plan | lead/P6 | none |
| Session-end/wrap-up | CLOSE-WITH-EVIDENCE | 25 session_end rows; PR #21-#25 MERGED+merge_commit; harvest/WM decision separately | lead/secretary | none |
| Branch cleanup | ARCHIVE-THEN-DELETE-WITH-APPROVAL | tag `archive/<name>` then delete 13 branches | lead | none |
| Task-board leftovers | FIX-NOW (bookkeeping) | close/cancel 8 stale tasks with a note | lead | none |

## 3. Roadmap rows still OPEN (8)

### G-15 — prose declarations (CLOSE-WITH-EVIDENCE)

- **Claim.** Prose still contains Claude-only references (15 ToolSearch mentions in install warnings, tool names without DSH equivalents) — remedy: compiler declares/removes each; install warning drops to 0.
- **Verified witness on 9b1ad70.** `playbook/prose_declarations.py` pins each measured token with a disposition; `python/tests/test_prose_declarations.py` proves W-PROSE-1 (`test_w_prose_1_the_compiled_dsh_playbook_has_no_warnings`, `...declared_counts_match_an_independent_measurement`, `...every_measured_token_has_a_dsh_declaration`); the 4.8.42 pin moved the count to 15 ToolSearch / 135 python3, and a dsh build emits zero warnings.
- **Row text to write.** "Closed by P5 (PR #14, v0.6.1): the compiler declares each measured Claude-only token instead of rewriting prose; the declaration registry pins the counts (15 ToolSearch / 135 python3 at the 4.8.42 pin), undeclared prose still warns, and a dsh build emits zero warnings (W-PROSE-1 cases in python/tests/test_prose_declarations.py)."

### G-16 — approval mapping per gate (CLOSE-WITH-EVIDENCE)

- **Claim.** Permission/approval mapping is partial: only the merge guard is bridged; other PACT approval-shaped gates observe only.
- **Verified witness on 9b1ad70.** `adapters/dsh/test/approval.test.js`: W-APR-0 covers every matrix row with its control and real mode; W-APR-1 proves deny/block/policy rows render only when enforced; run_code_capability renders through the real pre-execute sink; the G-47 two-order fixture proves an enforced deny outranks a preceding shadow deny; the gate-matrix witness tokens are regenerated from the matrix.
- **Row text to write.** "Closed by P5 (PR #14, v0.6.1) and the G-47 fix (abe8f3d): approval-shaped gates map per gate to the DSH surfaces — W-APR-0 covers every matrix row, W-APR-1 proves deny/block/policy rows render only when enforced, run_code_capability renders through the real pre-execute sink, and the two-order `[shadow,enforce]`/`[enforce,shadow]` fixture proves the enforced deny wins."

### G-17 — T0/id reconcile (CLOSE-WITH-EVIDENCE)

- **Claim.** Generic/MCP is T0 in code but T1 in plan and M4 exit criteria.
- **Verified witness on 9b1ad70.** `python/tests/test_tier_declarations.py`: the portable adapter claims nothing it cannot observe/veto; each shipped adapter derives the documented tier; the doctor reports the derived tier; MCP cannot pass above T0; `generic` resolves to the shipped `mcp` adapter. Docs/plan amended to T0.
- **Row text to write.** "Closed by P5 (PR #14, v0.6.1): generic/MCP is amended to T0 in code and docs; the shipped adapter id is `mcp` and `generic` is an alias; the tier declarations test proves each adapter's derived tier matches the docs and MCP cannot claim above T0."

### G-18 — ABI spec + spec-only host (CLOSE-WITH-EVIDENCE)

- **Claim.** Universal claim unproven: only Claude Code and DSH adapters; no platform-neutral contract suite or second independent host.
- **Verified witness on 9b1ad70.** `python/tests/contract/` — `test_abi_contract.py` (spec-only host drives the real engine and vendored hooks over the kind matrix), `test_abi_frame_equivalence.py`, `test_abi_negative_control.py` (three DSH-specificity reintroductions fail), `test_abi_import_graph.py` (core imports no concrete adapter), plus kind-map/alias/fallback witnesses; `docs/architecture/abi.md` publishes the ABI.
- **Row text to write.** "Closed by P5 (PR #14, v0.6.1): the ABI is published in docs/architecture/abi.md; a spec-only host drives the real engine and vendored hooks over the kind matrix; three negative controls prove the suite fails DSH-specificity; the import-graph witness keeps the core adapter-free; the frame-equivalence witness pins the two shipped adapters."

### G-19 — GUI/desktop install path (CLOSE-WITH-EVIDENCE)

- **Claim.** No supported GUI/desktop-profile install path; plan says the desktop profile is never touched but this session installed into it.
- **Verified witness on 9b1ad70.** `python/tests/test_install_dsh.py` W-GUI-1 (`test_w_gui_1_install_appends_only_the_block_and_uninstall_restores_bytes`): the app-owned desktop profile is recognized, never created from a template, registration refusal is a note, install appends only the managed block + playbook, and uninstall restores the other files byte-identically (with the two declared restore residuals). docs/platforms/dsh.md documents it.
- **Row text to write.** "Closed by P5 (PR #14, v0.6.1): the desktop/GUI profile has a supported block-only install and uninstall — app-owned profile recognized, no template materialised, registration refusal reported as a note, restart guidance, and a byte-identical-restore witness (W-GUI-1) with the two declared restore residuals."

### G-29 — team-lead → lead address (FIX-NOW)

- **Claim.** `send_message` rejects PACT's literal lead address `team-lead` ("subagent team-lead is unavailable"); the addressable root name on DSH is `lead`, so PACT prose and the harness address model disagree.
- **Audit on 9b1ad70.** No send-path test proves a teammate can reach the lead by the documented name. The roster/mirror code uses `team-lead` member names (test_dsh_team_mirror.py, lifecycle.test.js) and the bridge derives role labels, but there is no witness for resolving the PACT-documented address to the DSH root.
- **Verdict.** FIX-NOW — choose the mapping (bridge send alias `team-lead`→root, or the compiled playbook emitting the host address) and add the test that a teammate sends to the documented lead name and succeeds. Exact test to add: a bridge/JS send-path test (or Python assertion on the compiled playbook) titled e.g. `a teammate reaches the lead by the documented PACT address`.
- **Owner/PR.** coder-bridge-p3; small bridge/test PR (plus the playbook text if the compile-side route is chosen).

### G-31 — missing journal must be reported (FIX-NOW)

- **Claim.** `session_journal.py read` returns `[]` with exit 0 for a missing session dir, masking a failed read as "no events"; the harvest's prose guard is the only protection.
- **Audit on 9b1ad70.** `python/tests/test_journal.py` covers the backend seam but has no missing-dir case; the vendor behavior is not declared.
- **Verdict.** FIX-NOW — declare the vendor behavior in docs and add a harness test proving a missing session dir is reported, not `[]` (adjust `pact_harness.journal.CliJournalBackend` if it currently swallows). Exact test to add: `python/tests/test_journal.py::test_a_missing_session_dir_is_reported_not_empty` (new), with the docs sentence naming the vendor behavior.
- **Owner/PR.** coder-python-p3; small Python+docs PR.

### G-32 — host board dependency semantics (FIX-NOW)

- **Claim.** Host board does not resolve completed blockers (a task stays `ready:false` with `blockedBy:[completedId]`) and reassignment appears to pre-set `in_progress`; dependency edges are not authoritative on DSH — verify against the host, document the real semantics, adjust the dispatch protocol/tests so dependency wiring is honest.
- **Audit on 9b1ad70.** docs/platforms/dsh.md's "DSH task-board adaptations" documents the ownership order and managed-memory seams, and the G-42 scoping keeps `blocked_by` honest, but the completed-blocker/resolution and reassignment-status semantics are not stated explicitly.
- **Verdict.** FIX-NOW (docs) — add the honest paragraph: DSH does not resolve a completed blocker (the dependent task can remain `ready:false` with a completed id in `blockedBy`), reassignment pre-sets `in_progress`, and dependency edges are board metadata, not an authoritative scheduler; the bridge therefore treats `blocked_by` as declared intent and scopes it to create/set_dependencies (G-42). Add a host assertion in the existing JS lane if cheap.
- **Owner/PR.** architect-p3 (docs) + coder-bridge-p3 if the assertion is added; docs PR.

## 4. DECLARED rows — confirmations (G-41, G-50, G-51, G-52)

All four are DECLARED on 9b1ad70 with their evidence in the row text and require nothing further:

- **G-41** — the action→status map deliberately omits release/reassign; `tools.js` records the declared omission and cites the only consumer (`task_lifecycle_gate.py:3110-3136`).
- **G-50** — vendored emitter suppresses without retry on an unpersisted context; the bridge's deferred dispatch covers the known path (`adapters/dsh/index.js:811-816, :1769`); declared with its mitigation.
- **G-51** — headless SessionEnd delivery is at-most-once; the lifecycle lane declares the observed ratio (0/4 and 1/4) at `tools/lifecycle-lane.sh:50-51, :520`.
- **G-52** — CI bash sandbox cannot reach the compat-#4 memory address (ENOENT on a visible path); desktop works; the lane names the scripted-append fallback (`tools/lifecycle-lane.sh:795`).

Verdict: **confirmed complete as declared; no action.**

## 5. Non-roadmap follow-ups

### 5.1 v0.7.0 verified clause — FIX-NOW

The registries are now confirmed: GitHub release v0.7.0, PyPI 0.7.0, npm 0.7.0. Add `(verified GitHub, PyPI and npm)` after the tag citation in (a) CHANGELOG `## v0.7.0` header, (b) docs/roadmap.md release-state v0.7.0 sentence, (c) docs/progress.md's two v0.7.0 sentences. Owner architect-p3; one docs commit (can ride on the same PR as the five row flips).

### 5.2 §11 item 8 — P6 inventory pointer — DECIDE

Keep as a pointer to `docs/plans/dsh-plugin-inventory.md` (recommended: it is P6 scoping input, not a residual; tag it "P6 input" in the P6 plan rather than closing it now). Owner lead; no PR.

### 5.3 §11 item 9 — goal-loop caveat — DECIDE

Keep as the documented host-integration caveat (recommended: it is integration documentation, no pact-harness code change applies; the new dsh.md "Goal loops and long waits" subsection carries the runbook). Owner lead; no PR.

### 5.4 Plan-mode capability-first proposal — DECIDE

Options: (A) defer to P6 planning with the proposal as the candidate brief (recommended — EVENT_PLAN_MODE / CONTROL_PLAN_MODE / UI_PLAN_REVIEW, mapping, witness and the G-16 native-ask caution are all written); (B) adopt now as a P6 scope item; (C) close as out-of-scope. No code now. Owner lead/P6.

### 5.5 P6 top-3 candidates — DECIDE

Explicitly defer/scope in the P6 plan: session-search, forge, plugin market (the ranked top-3 in docs/plans/dsh-plugin-inventory.md). No action now; owner lead/P6.

### 5.6 Session-end / wrap-up bookkeeping — CLOSE-WITH-EVIDENCE

The journal (`~/.pact/pact-sessions/pact-harness/9e8b24c7-…/session-journal.jsonl`) has 25 `session_end` rows; PR #21-#25 each carry `pr_state: MERGED` with their merge commit (d7454fd, 7faf6fd, 7ae6f86, 3dd3f2e, 129f2ed). Two review tasks were reaped/are stale (see 5.8). Remaining: the final harvest/Working-Memory propagation decision at wrap-up is a DECIDE item for the lead/secretary (no repo change).

### 5.7 Branch cleanup — ARCHIVE-THEN-DELETE-WITH-APPROVAL

14 local branches are patch-integrated (not ancestors of main) and `git branch -D` is guard-blocked: dsh-wait-note, fix/g36-g37, install-ux, p1-event-memory-truth, release-v0.7.0, residuals-1, residuals-2, residuals-3, residuals-4, residuals-5, residuals-close, residuals-close-release, upstream-4.8.41, v0.7.0-release-close. Action: create `archive/<name>` tags at each head first (preserving the patch history), then delete the branches with explicit approval. Owner lead; no PR. Action: create `archive/<name>` tags at each head first, then delete the branches with explicit approval. Owner lead; no PR.

### 5.8 Task-board leftovers — FIX-NOW (bookkeeping)

Pending board tasks at audit time: task-122 (G-34 finding — superseded by the durability lane), task-147 (G-51 — now DECLARED), task-169 (G-53 — now DONE), task-185/task-186 (P5 review teachback/review — completed and the review record landed), task-235 (upstream 4.8.42 radar — absorbed by PR #19). In-progress: task-132 and task-149 (reviews of long-merged PR #10/#12) still appear on the board even though they are stale. Action: close/cancel all eight with a note; owner lead; no PR.

## 6. Ranked execution order

1. **Close-with-evidence docs PR** — flip G-15..G-19 to DONE with the witness text above (one docs commit; zero code).
2. **v0.7.0 verified-clause amend** — same docs PR (one phrase, four lines).
3. **G-31 fix** — smallest genuine gap (wrapper report + test + declared vendor behavior).
4. **G-29 fix** — address mapping + send-path test.
5. **G-32 fix** — honest host-semantics paragraph (+ assertion if cheap).
6. **Decisions** — plan-mode proposal, P6 top-3, §11 items 8/9, harvest/Working-Memory.
7. **Operational cleanup** — branch archive+delete (approval) and the task-board bookkeeping.

## 7. Top-3 to close first

1. **G-15..G-19 five-row CLOSE-WITH-EVIDENCE flip** — five register rows, zero product code, all witnesses already exist.
2. **v0.7.0 verified-clause amend** — the registries are confirmed; one phrase closes the last release-evidence gap.
3. **G-31 missing-journal-report test** — the smallest real code gap: one harness test plus the vendor-behavior declaration.

## 8. Acceptance

A CLOSE-WITH-EVIDENCE row flips only with its named witness on the line; a FIX-NOW item closes with the named test/doc change and its PR; a DECIDE item closes by a lead record in the roadmap/plan; operational items close by the named git/task action with approval. This plan is the checklist for "no more open follow-ups".
