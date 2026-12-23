# Round-9 Independent Peer Review — Runtime and Consent Bridge

| Field | Value |
|---|---|
| Reviewer | `r09-runtime-reviewer` (fresh independent reviewer; task `task-234`) |
| Review snapshot | 2026-12-17 16:54 EST / 21:54 UTC |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch / HEAD | `fix/dsh-parity-remediation-2026-12-16` / `e6ca96a9701d8df6b51b1e23f300234e403c8419` |
| Declared frozen baseline | manifest source fingerprint `987cdd6fd31bffee54b77e5c58eb47f9ccf72b5ab12f4c50bd6b17ffa7a59d52`, 345 files |
| Actual tree at the 16:54:01 verification snapshot | fingerprint `a9c6ba9e42369394bb1bb43c51ac4bcd99af5558bda14e4abf2405e1e49ebb71`, 345 files; concurrent workspace edits observed at 16:55:11 are documented in the post-snapshot note below and are outside this review |

## Verdict

- **Runtime / consent-bridge product behavior: PASS within the reviewed scope.** No blocking P0/P1/P2 defect was reproduced on the frozen HEAD. Real adapter event construction feeding real pinned merge-guard hooks preserved the intended fail-closed behavior for genuine selections, ambiguous offered labels, custom answers, duplicate/malformed question identities, multi-select, and malformed selections. One **non-blocking P3 hardening observation** is recorded below for synthetic malformed output that the installed host cannot produce.
- **Zero-residual closure / evidence binding: NOT CURRENT as of this snapshot.** The saved official receipt hashes are genuine and match the brief, but they bind the pre-edit source fingerprint `987cdd…`, not the actual disk tree `a9c6…`. The sole difference is the authorized, tracked test correction in `python/tests/test_gate_matrix.py`. That test now reaches and fails its official-manifest fingerprint assertion. The claim sidecar was generated before the test edit and its `verifiedAgainstCurrentFingerprint: true` is stale; the closure JSON still cites an older audit hash. This is a release-state rebinding blocker for the owners, not a code defect found by this review.

## Scope, independence, and write boundary

- Scope was the frozen Round-9 HEAD above and the task brief's runtime/consent-bridge claims. This reviewer made no commits and edited no product, test, documentation, official evidence, sidecar, or closure file. This report is the reviewer's only workspace write, at the excluded review path requested by the lead.
- Independent scratch material is under `/tmp/r09-runtime-review/` and hermetic runtime state under `/tmp/r09rt/`. The tracked modification to `python/tests/test_gate_matrix.py` was already present and was attributed by the lead and diff to the authorized `docs-truth` correction; it was not made by this reviewer.
- No live GitHub merge, PR mutation, or authorization was used. Consent probes used the real pinned Python `merge_guard_post` and `merge_guard_pre` hooks with isolated projects and per-case token directories.
- Shell-independent re-review: this reviewer inspected `adapters/dsh/lib/tools.js`, `events.js`, `worker.js`, the pinned merge-guard implementation, installed host producer/consumer contracts, relevant tests, gate matrix documentation, saved receipts, sidecar, and closure state. The environment's task/report tool names do not change these conclusions.

## Fresh executable verification

All runs used isolated short-path scratch state (`HOME`, `TMPDIR`, `PACT_HOME`, `DSH_HOME` under `/tmp/r09rt`), `CLAUDE_CONFIG_DIR` unset, pinned Python 3.14.6, and Node v26.13.1. The adapter source exercised was the reviewed frozen HEAD; the later tracked change is to a Python test, not adapter code.

| Run | Result | Evidence |
|---|---|---|
| Fresh targeted Node adapter/runtime/hazard tests | **63 passed, 0 failed, 0 cancelled, 0 skipped** in 2515 ms | `/tmp/r09-runtime-review/targeted.tap` |
| Fresh full Node adapter test glob | **482 passed, 0 failed, 0 cancelled, 0 skipped** in 16228.988 ms; exit 0 | `/tmp/r09-runtime-review/full-node.log` |
| Updated tracked Python gate-matrix assertion | **1 failed, 41 deselected** in 0.11 s | `python/tests/test_gate_matrix.py:1162` |
| Independent consent projection probe with real pinned hooks | **18 scenarios executed, 0 unexpected outcomes**; exit 0 | `/tmp/r09-runtime-review/adversarial-merge.mjs`, `/tmp/r09-runtime-review/adversarial-merge.json` |

### Runtime coverage confirmed by fresh tests

- Installed foreground `pwsh` success DTO is strictly recognized as closed foreground success; malformed, uncertain, contradictory, and non-foreground DTOs remain wrapped rather than being treated as success.
- Through the real pinned merge guard, confirmed foreground success retires the token as intended, while malformed/uncertain terminal results keep the token active. Real installed foreground success and the pinned hook agree.
- Malformed/exotic raw arguments are rejected fail-closed without invoking accessors. Duplicate or malformed question identity, non-string/empty identity, and global offered-label collisions fail closed as a whole bundle.
- Real pinned merge-guard tests show multi-select and malformed modes never mint or consume tokens. Repeated malformed EOF is bounded and refused; the fresh full suite records `total=3`, `adapterSingle=0`, `oracleAccepted=0`, `oracleMultiple=0`, `adapterLimitedOracleAccepted=0` for the hostile-repeated-EOF case.
- Real worker/hook tests cover overlong derived and configured AF_UNIX socket paths, including UTF-8/NUL measures, refusal before filesystem changes, typed non-retryable reporting by `HarnessWorker`, `retryStale` not retrying socket refusal, and short-root real worker evaluation.
- The combined fresh runs include the named installed-DTO, real-pinned-merge-guard, malformed-argument/question-identity, socket-path, repeated-EOF, and worker hazards above; the full Node glob adds the remaining adapter, catalog, pre-advisory, wire, worker, and evidence/disposition coverage.

### Task lifecycle, recipient projection, and acceptance gate — fresh real-hook runs

The reviewer independently executed these repository tests in the isolated environment; they are not merely read as source claims. They passed in the fresh full run (482/482):

- `real_worker_task_create_projects_installed_flat_view_and_journals_task_created` (519.303 ms): an installed rc.4 flat TaskView enters the real adapter event builder and real Python `HarnessWorker`. Hook-facing result is canonical `{task}`; real pinned `task_lifecycle_gate` journals `task_created` for `task-77` and `lifecycle_decision` allow. A malformed native result remains honestly wrapped as `{value}` and the gate journals no fabricated `task_created`. The test setup at `adapters/dsh/test/tool_normalization.test.js:2636-2726` confirms the pinned hook journal is observable output, not a mock.
- `real_worker_task_update_keeps_honest_wrapper_and_pinned_disk_metadata_fallback` (317.528 ms; test at `tool_normalization.test.js:2728-2772`): installed rc.4 `team_task_update` flat TaskView passes through the real adapter and real worker. Adapter output for canonical `TaskUpdate` remains `{value: flat}` with no fabricated `updatedFields` or `statusChange`. Pinned `task_lifecycle_gate` derives its completion advisory from existing on-disk metadata (`handoff_schema_invalid_at_completion`, missing decisions/uncertainty/integration/open_questions) and journals the disk `agent_handoff` as disk owner `coder-x`, proving the projection does not shadow the fallback with an empty task.
- `pinned acceptance_stall_gate pre-execute sees native send_message recipient and projected TaskStop target` (171.960709 ms; test at `tool_normalization.test.js:1606-1675`): real pinned `acceptance_stall_gate.main()` is driven up to `_free`, intercepting the exact hook-facing input. Native `send_message` maps only its nonblank native `agent` to recipient `architect`, while forged raw `to` is deleted; missing or malformed native agent leaves no forged recipient and attribution does not settle. Native `stop_agent` maps trimmed native agent `researcher` to canonical `TaskStop` target, ignoring forged `task_id` and `shell_id`. All four frames return code 0 with `suppressOutput: true`. This is a real pinned-hook input/recipient check with patched in-memory snapshot/free boundary, not evidence that the shadow gate was promoted or that a real host denial occurred.

### Fresh real pinned merge-guard regression suite

The full fresh run also records passes for `real_pinned_merge_guard_duplicate_identity_mints_nothing_and_distinct_controls_stay_safe` (164.915875 ms), `real_pinned_merge_guard_duplicate_text_admin_escalation_is_blocked_while_genuine_approvals_allow` (195.194667 ms), `real_pinned_merge_guard_malformed_or_empty_identity_fails_closed_without_mint` (192.523875 ms), `real_pinned_merge_guard_duplicate_offered_labels_fail_closed_both_orders_and_bundle` (224.2015 ms), `real_pinned_merge_guard_recommended_restoration_mints_only_unambiguous_click` (314.61225 ms), `real_pinned_merge_guard_multi_select_and_malformed_modes_never_mint_or_consume` (236.332625 ms), and `real_pinned_merge_guard_refuses_custom_and_mixed_answers_but_mints_pure_click` (297.372667 ms). These complement the reviewer-authored probe below and cover the accepted duplicate-text admin-escalation, duplicate identity, skipped dangerous answer, custom/mixed tag collision, and genuine-click controls through the adapter event builder and pinned Python hooks.

### Consent-probe reachability and pinned token-use semantics

The installed legacy `ask_user_question` output contract emits an `answers` array whose entries identify an answered question ID, selected labels, and optional trimmed custom text. The installed user-questions controller enforces unique submitted question IDs and full coverage; the UI clears a single-select selection when custom text is entered and omits empty custom text. The adapter separately preflights unique non-empty question identities before projection.

The pinned merge guard has `MAX_USES = 2` (`vendor/pact-plugin/pact-plugin/shared/merge_guard_common.py:227`); each successful matching pre-use claims one marker. An initial expectation of zero active token after the first allowed pre-use was a reviewer expectation error, not a product failure. The corrected probe expects and observes one active token plus one use marker after the first allowed pre-use, then zero active and one consumed token after the second.

| Scenario | Observed real-hook result |
|---|---|
| P1 genuine plain single-select approval; offered `Yes, merge`, description runs `gh pr merge 123` | Post records approval and creates active token; first pinned pre allows with active token + one use marker; second allows and consumes (`active0`, one consumed token). |
| P2 unique `(Recommended)` display label where host returns normalized submitted label | Adapter restores the one unambiguous original offered label; post records approval; matching pre allows and leaves first-use state. |
| P3 genuine `--admin` approval through exact offered option selected by host | Post records approval; matching `--admin` pre allows; first-use token state observed. P1 and P3 are positive controls demonstrating the probe is not a blanket no-mint check. |
| N1 mixed selected label plus custom text | Encoded as combined tagged answer; no token minted; matching pre refuses. Custom-only N2 and tags/collisions N3/N4 also never mint. |
| N5–N7 multi-select or malformed mode (`multi_select:true`, raw-false/projected-true conflict, numeric `0`) | No mint or consume; pre refuses. |
| N8–N10 duplicate exact question text with different IDs; duplicate question ID with different texts; missing answer for a second question | Whole bundle fails closed; neither plain nor admin pre-use is allowed because no token exists. |
| N11–N12 duplicate offered label `Proceed`, dangerous option first or benign option first | No mint; pre refuses in both orders. |
| N13 identical normalized recommended stem on dangerous and benign options; N14 unoffered raw selection | No mint; matching pre refuses. |

### RR9-H01 — Synthetic duplicate raw answer IDs can overwrite an earlier custom-answer tag (P3, non-blocking)

For one plain merge question `q-dupans` offering dangerous label `Yes, merge` with `gh pr merge 123` in its description, a **synthetic raw host output** was supplied with two answer rows for that same ID: first `{id:'q-dupans', selected:[], custom:'stop'}`, then `{id:'q-dupans', selected:['Yes, merge']}`. `answersByQuestion` in `adapters/dsh/lib/tools.js` loops raw answers and writes the per-question projection by ID. The second row overwrites the first, so the already-tagged custom answer is lost. In the probe the real pinned post hook then recorded approval and created a token, and the matching real pre hook allowed use (one active token and one use marker). Reversing the two rows leaves the tagged custom answer and would not mint.

**Reachability and severity.** This is not a live consent bypass from the installed DSH host: its producer/controller emits one answer per answered unique question ID, and the adapter rejects duplicate question identities first. This input requires synthetic malformed output outside that installed contract. The existing tests cover duplicate question IDs/text/offered labels and malformed question modes, but no test was found asserting duplicate raw answer IDs fail closed. This is therefore a P3 robustness/hardening observation, not a blocker for the reviewed live path. Optional hardening: prevalidate raw answer IDs as plain strings, unique, and known to the preflighted question set, failing the entire bundle on a duplicate or unknown entry; add a regression proving row order cannot change the encoded answer or mint a token. No code was changed by this reviewer.

## Evidence authenticity, audit totals, and honest divergence

Fresh `sha256` reads on the saved official generation reproduce the brief's values:

| Artifact | Bytes | Verified SHA-256 / result |
|---|---|---|
| `evidence/manifest.json` | 174852 | `5f185869ff1dbf590d6011a37859be718074440f46165a903d48bfdfb1198a04` |
| `evidence/audit.json` | 44572 | `02a72752997f4ff2885a0eb07e364dd69ed1570ba0c5338d45be87fa96bde5b6` |
| `evidence/dispositions.json` | — | `5bdbc2257cda74e74f274accdcf3e76cfad29f7247303b874e4b0ddabb11ba4d` |
| Nested runtime `audit.json` | 3384 | `a9bb562f1a4f0236c68a6471cf9acaa79c84bc1212672ed30e3e2f4001dab66c` |
| Nested `receipts/EV-RUNTIME-F01-ARMS.json` | 395648 | `a5b63d491cc2e1d77c801cb446ad571fbb807ba8efcf6fefce8f643bf99e39c8` |
| Nested `receipts/EV-RUNTIME-D7-CALLS.json` | 184727 | `f2d078bed25e9ecf83bae06f7e105a39028b9b156e29e2ee132c84fa367a6b80` |

- Official audit metadata: `pass: true`, `audit_pass: true`, zero schema errors, zero errors, zero warnings, `receiptsAudited: 75`, `comparisonResults: match 74 / divergence 1`, 68 owned + 7 additive receipts. Manifest reports 68 owned receipts (63 fresh-equivalent + 5 fresh-L8), 68 fresh deterministic probes, 75 total including additive, no omitted receipts. Archive verification reports 33 objects and 75 references; the receipts inventory digest read is `529e6781bace20f02a5e5fea1178d7f9154b40618dd40c82944bc132a8521fa3`.
- Nested runtime-witness evidence reports 10 files, 1,349,437 bytes, inventory digest `b0c6a2d67e66917769343ba93f54f785cf54f005fefd8b4c251ee59c473147ac`. The individual nested raw trace and stderr/archive sizes and hashes were read and matched the nested generation's names. Nested audit reports pass, zero schema errors/warnings, two audited receipts, two matches. `EV-RUNTIME-F01-ARMS` reports 801 predicates true, all-predicates-passed true, 27 arms (133 calls). `EV-RUNTIME-D7-CALLS` reports 209 predicates true, observed enforce returns `[__next__, __next__, deny, deny, deny, deny]` with shadow controls, matching the brief.
- **Do not characterize the audit as 75/75 matches.** The one official divergence, `EV-L8-016` (`TASK-02-metadata-merge`, fresh deterministic probe), is explicit. Its receipt says the frozen recorder reported divergence: exit 1, 30 of 32 checks passed, failures `create-aliases` and `update-claim-aliases-and-drops-unapplied`. Predicates `recorderAllChecksPassed` and `recorderCommandExitedZero` are false. The expected registered behavior is recorded alongside it (`registered: true`, `mergeTopLevelWithNullDelete: true`, `replaceSwapsWholeObject: true`, alias map `task_id→taskId`, `claim→in_progress`, `complete→completed`, `reopen→pending`, `delete→deleted`). Audit pass establishes schema/manifest/archive/closure integrity, not that this recorder agreed. The divergence is declared honestly rather than normalized away; this reviewer inspected it and did not conceal or rerun it.
- These are hash/size/inventory and recorded-result verifications of the saved official generation. This reviewer did not independently re-execute the official 27-arm F01 or D7 witness runners. F01's own stated limit is adapter wire driven with a capturing Cordis-like context, not booting the installed GUI host; native results were constructed in-process from installed rc.4 schemas. This report makes no claim beyond those bounds.

## Current disk binding — blocking owner action

At 2026-12-17 16:54 EST, `git rev-parse HEAD` remained `e6ca96a9701d8df6b51b1e23f300234e403c8419`. `git status --short` showed only the already-known tracked test modification plus the excluded/untracked review evidence, sidecar, closure, and review tree:

```text
 M python/tests/test_gate_matrix.py
?? docs/review/dsh-behavioral-parity-remediation-closure.json
?? docs/review/dsh-behavioral-parity-remediation-closure.md
?? docs/review/dsh-parity-remediation-2026-12-17/
```

| Check | Observed result |
|---|---|
| Manifest binding | `baseline.sourceTreeSha256: 987cdd6fd31bffee54b77e5c58eb47f9ccf72b5ab12f4c50bd6b17ffa7a59d52`, HEAD `e6ca96a…`, fileCount 345, dirty-at-run true, status entry count 3, sourceTreeFiles 346 entries. |
| Actual `source_tree_fingerprint` | `a9c6ba9e42369394bb1bb43c51ac4bcd99af5558bda14e4abf2405e1e49ebb71`, fileCount 345, current paths 346, `matches manifest: false`; no manifest-only or current-only paths. |
| Sole differing file | `python/tests/test_gate_matrix.py`: manifest hash `9aa7ab5886d55bfdf9cb27824c26fc3a531e0fc8e9434795d9e7d27af0a11c57`; actual hash `92b68e8e3b80c20a05bf99dddc28782705a017037c7e438ab54532677afb69a6`; mode `0o644` both. |
| Timing | Official manifest/audit mtime 16:38:16 EST; tracked test mtime 16:44:44 EST, 83019 bytes, 6m28s later. Modified content aligns docs text with current Round-9 task-lifecycle results/recipient projection, whole-bundle AskUserQuestion duplicate/malformed question identity, and global offered-label collision wording. |
| Fresh pinned Python test | `python3 -m pytest -q -p no:randomly python/tests/test_gate_matrix.py -k test_d8_validate_handoff`: **1 failed, 41 deselected** in 0.11s. The sole failure `test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope` passed the updated documentation assertions and failed at `python/tests/test_gate_matrix.py:1162`: `assert manifest['baseline']['sourceTreeSha256'] == current['sha256']`, declared `987cdd…` versus current `a9c6…`. |
| Claims sidecar | `docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json`: 68923 bytes, mtime 16:42:55 EST, SHA-256 `fd50b08cc21979a792d21c3ad20019bfaab2a8ddca96a98cb3a718b069b66473`, generated `2026-12-17T21:42:55.671Z`. It cites the Round-9 manifest/audit/runtime hashes and says `verifiedAgainstCurrentFingerprint: true` for `987cdd…`. It predates the test edit by 1m49s, so that claim is stale relative to actual disk despite being accurate for the frozen receipt binding. The file is excluded supplementary material, not evidence/source truth. |
| Closure JSON / Markdown | JSON 142206 bytes, mtime 14:59:25 EST, SHA-256 `2e03b8fe85ec38dbbfb17b354a29d94103f85634abf1ffea145081639d8cfc5f`, generatedAtUtc `2026-12-17T19:59:25Z`; MD 165348 bytes, mtime 15:01:36 EST, SHA-256 `74fe46df36a421410433613952be64f2d4c053fe679aa9520a97436b359de039`. Closure JSON cites `evidenceAuditSha256: 70bee0db05bdfa9da5afef7d768edea950d851821c677680d592b8c41335e808`, not current official audit `02a727…`, and contains neither current tree fingerprint nor the final manifest/audit hashes. `closure_open_items: 0` is therefore not backed by a closure artifact refreshed against this generation. |

### Why this matters

The documentation's own gate-matrix and boundary-proof contract makes current proof conditional on the exact frozen source tree: missing, stale, unaudited, or mismatching evidence supplies no current proof (while stale evidence never rewrites live gate behavior). The official files are authentic evidence for the earlier `987cdd…` disk state, but current disk is `a9c6…`. Accordingly this review does not certify that final official F01/D7/D08 or closure reports are bound to current disk, and does not support a zero-residual closure statement as currently stored. The tracked correction should not be reverted merely to restore the old hash; that would restore an obsolete assertion. Nor should hashes be hand-edited.

### Required owner follow-through

1. Land/preserve the authorized test correction through the normal owner-controlled integration path, then choose and freeze the final source tree for official emission.
2. Re-emit/audit the final official evidence generation on that exact frozen tree so manifest, receipts, nested runtime/evidence inventory, boundary mirror, and audit genuinely bind the final source; do not merely rewrite the expected fingerprint.
3. Regenerate the claim sidecar only after the final freeze, then refresh closure JSON/Markdown against the final audit hash and final evidence. Recheck that every claim of current binding is true for that disk state.
4. Re-run the updated Python gate-matrix test and the final verification suite on the final frozen tree. In this review only the targeted test was run; it is currently red solely at the manifest-binding assertion after its documentation text assertions passed.
5. Treat RR9-H01 as optional P3 hardening, not a reason to claim the installed live consent path is broken.

## Limitations

- Did not boot the installed GUI or inspect a live user interaction. Installed host contracts were read from extracted installed artifacts and cross-checked with the reviewed adapter source; executable behavioral probes construct real adapter events and invoke real pinned Python hooks. The reviewer-authored scratch probe (`adversarial-merge.mjs`) targets the merge guard; task-lifecycle and acceptance-gate real-hook evidence comes from the fresh repository test executions named above.
- Did not run a live GitHub merge, mutate a PR, create a real authorization token outside isolated scratch token directories, or test external GitHub authorization.
- Did not independently rerun all official witnesses (including the 801-predicate F01 receipt, 209-predicate D7 receipt, or boundary generation). Verified freshly available saved files by hash/size, audit totals, nested counts, and recorded results, explicitly preserving the one declared divergence.
- Did not run the entire Python suite; the one relevant updated test was run under pinned Python with isolated state and failed at the stale-manifest binding line. The fresh full Node suite predates only the unrelated tracked Python test change and still passed 482/482 for adapter runtime code.

## Post-snapshot concurrent workspace activity (outside this review)

At 16:55:11 EST, after this reviewer's 16:54:01 freshness snapshot and after all fresh test runs, `git status --short` showed new tracked modifications by other workspace actors: `adapters/dsh/lib/tools.js` (53,002 bytes, mtime 16:54:39 EST, SHA-256 `6de46d8206514536ca984da2f385d3444a80f8fcdb63d5c3eee4a5238c6e906d`), `adapters/dsh/test/tool_normalization.test.js` (175,753 bytes, mtime 16:54:58 EST, SHA-256 `ae48118991ac3ce77a7d4720a6fa4ee23716c11551a64acd3aaa6a845aa9f930`), and `tools/parity_evidence/receipts.py` (120,264 bytes, mtime 16:55:09 EST), in addition to the tracked `python/tests/test_gate_matrix.py` correction. HEAD was still the frozen `e6ca96a…`. This reviewer made none of these edits and did not review, execute, or certify these in-progress changes.

Fresh targeted and full Node logs have mtimes 16:48:23 and 16:48:45 EST, and the reviewer-authored consent probe finished at 16:51:25 EST; they therefore exercised the frozen HEAD adapter (HEAD `tools.js` SHA-256 `5b069c3a538ce4b44d50956aebbe9a17287bfa33382cb1175cd7864a4707df3e`, matching the brief), not these later working-tree edits. The post-snapshot edits change the actual fingerprint again; the stale binding conclusion is stronger, not weaker. Any eventual official re-emission must bind the final frozen tree after concurrent remediation stops. This report's product verdict and RR9-H01 apply only to the frozen HEAD snapshot reviewed, not to unreviewed working-tree changes.

- No product changes were made in response to RR9-H01 or the stale evidence; remediation belongs to the task owners.
