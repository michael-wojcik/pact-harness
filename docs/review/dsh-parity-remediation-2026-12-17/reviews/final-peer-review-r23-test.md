# Round-23 independent peer review — tests and truth lane

| Field | Value |
| --- | --- |
| Reviewer | r21-test-reviewer (pact-test-engineer warm peer-review lane) |
| Reviewed worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen tracked HEAD | `bbaee910c18d324385cd836d1ce56df091cbac52` |
| Canonical source fingerprint | `a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2` over 345 files |
| Mode | Read-only review; this excluded untracked report is the only artifact written in the worktree |

## Verdict

**PASS for the tests-and-truth lane — no confirmed P0, P1, P2 or P3 defect in the Round-23 scope.** The two tracked changes are sound and their evidence is non-vacuous. The JavaScript pin-state classifier now matches the pinned Python `re.I` literal folds for every character in the four type-1 HTML tokens, and the new differential, fixed-verdict matrix and seeded corpus tests fail against the prior JavaScript. The public resolver documentation now truthfully separates the cyclic negative cases from the separate positive baseline-resolution case, and the active docs pins were updated rather than retaining the inaccurate Round-22 universal sentence. The fresh Round-23 closure draft passes strict `verify-closure`; the earlier stale Round-22 drafts were replaced during review and are not a remaining finding. R21-T-01 remains substantively closed. This is a tests-and-truth lane verdict, not merge authorization, other lanes' sign-off, or installed-host promotion.

## Findings

None confirmed in the Round-23 tests-and-truth scope.

### Transient drafting observations resolved by the final artifact

- During review the untracked closure files were still the prior Round-22 author draft (`closure.json` SHA-256 `8da02212…`, generated `2026-12-18T21:08:10Z`, `evidenceAuditSha256=e6766f51…`; Markdown SHA-256 `7a09cec8…`). `verify-closure` then failed only `report_evidence_audit_hash_mismatch` against the measured R23 audit `b85a418d…`; every other evidence, source-binding, frozen-artifact, host-binding, action and closure-row check was already green. The Lead confirmed these were historical invalid drafts and that the owner was regenerating the closure from the accepted R23 aggregate. The owner then wrote the fresh R23 artifacts verified below at `23:07:12Z` / `23:08:47Z`. Old-draft digests are not used against the final artifact, and this is not a remaining defect.
- The closure is an explicitly labelled author draft with independent reviewer/verifier verdicts and Lead sign-off pending. That is the expected state before review sign-off, not an overclaim. This report supplies only the tests-and-truth lane verdict.

## Prior findings and coverage

### R22-DOC-TRUTH-01 — resolved by correction of public truth and pins

R22's blocking P2 was a false published universal statement about all new resolver tests. The current active prose in README, plan Revision 27 §36, platform guide, claim matrix and gate matrix states the accurate split: cyclic negative cases return typed pathless `ERROR_MISMATCH` / `resolver_mismatch` with no `baselinePath` and no tree or state mutation; separately, the valid non-cyclic baseline-resolution case returns `status=ok`, `ok=true`, a `baselinePath` at the existing resolved dotted `claude-md-baseline.json`, and a distinct sanitized underscore `sessionDir` leaf `claude-md-baseline_json`, creates nothing and leaves the tree/state unchanged. The old Round-22 universal sentence is explicitly historical and withdrawn wherever retained. The inaccurate required sentence was removed from the docs pins, Round-23 active truth is pinned, and the 117 docs/claim/gate/ledger tests pass. The resolver production code did not change.

### R21-T-01 follows closed in substance and remains covered

The direct Python and JavaScript ownership/revalidation regressions added in R22 remain present and pass in this review. Focused execution exercised the adapter-owned initial validation and refusal branches, foreign/root/non-directory/dangling/loop cases, raw-parent mismatch, identity-record expected-parent rejection and both revalidations, and `warm.serve` refusal and post-import divergence before unlink/bind/identity. No new coverage gap was found in the R23 additions.

## Independent verification and observations

### 1. Frozen subject

- `git rev-parse HEAD` = `bbaee910c18d324385cd836d1ce56df091cbac52`, branch `fix/dsh-parity-remediation-2026-12-16`, commit `fix: close DSH pin-state Unicode and truth parity gaps`. Tracked status remained clean; the only untracked paths were the two excluded closure files and excluded review/evidence root.
- Read-only `parity_evidence.receipts.source_tree_fingerprint` returned `a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2` over 345 canonical files, matching the frozen binding. This sole report is written under the excluded `docs/review/dsh-parity-remediation-2026-12-17/reviews/` prefix and does not change the fingerprint.
- `git diff --numstat b813470..HEAD` contains exactly 11 tracked files (+828/-339): the production JS classifier, its JS tests, seven docs/truth surfaces including four Python truth-test files. No Python production file changed.

### 2. Focused hermetic tests actually executed

Python runs used `PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`, the worktree `python/src` and `tools` first on `PYTHONPATH`, CPython 3.12.7 and scratch `TMPDIR` under `/private/tmp/pact-review-db331ca4/r23`. Node was v26.13.1 with scratch `TMPDIR`. No full-suite rerun was performed by this lane.

| Check | Result |
| --- | --- |
| `node --test adapters/dsh/test/project_memory_guard.test.js` | **28 tests, 28 pass, 0 fail, 0 skipped**, about 9.05 s. Includes all three new R23 tests: named Unicode differential, 228-document fixed-verdict matrix, and seeded Unicode corpus. |
| `node --test adapters/dsh/test/project_memory_integration.test.js` | **15 tests, 15 pass, 0 fail, 0 skipped**, about 16.76 s. Includes real resolver/host, two-process ownership, forgery and orphan-reclaim cases. The targeted guard+integration total is 43 passed, matching the dated candidate observation. |
| `node --test adapters/dsh/test/worker_private_state.test.js adapters/dsh/test/state_confinement.test.js` | **26 tests, 26 pass, 0 fail, 0 skipped**, about 6.49 s; direct ownership/revalidation and path-confinement regressions all ran. |
| `pytest -q python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_gate_matrix.py python/tests/test_docs_evidence_ledger.py` | **117 passed** in 25.31 s. |
| `pytest -q python/tests/test_worker_private_state.py python/tests/test_project_memory_resolver.py` | **55 passed** in 12.21 s, including R21/R22 direct safety-seam tests and the corrected resolver truth cases. |
| `pytest --collect-only -q python/tests` | **1543 tests collected**, exactly matching the updated `P8_COLLECTED = 1543` pin. |

The fresh closure reports the Lead-owned complete Node run as 524 passed, 0 failed/skipped/cancelled/todo, and the Lead-owned complete Python run as 1542 passed plus one designated skip. Those complete-suite runs and their logs were observed from the closure, not independently remeasured by this lane; this lane's own focused results and collection count are consistent with them.

### 3. Source and test review

- **Production JS is narrowly scoped and correct for the emitted literals.** `adapters/dsh/lib/project-memory-guard.js:1405-1438` introduces the internal `PYTHON_IGNORECASE_LITERAL_CLASSES` and a flag-free literal-source helper, used only by the type-1 start/end block patterns for `script`, `pre`, `style` and `textarea`. The explicit classes admit ASCII case plus `ſ` for s, `İ`/`ı` for i, and the helper also encodes `K` for the unused k. Independent CPython 3.14.6 measurement over all Unicode scalar values for every letter occurring in those four tokens returned: a `[A,a]`, c `[C,c]`, e `[E,e]`, i `[I,i,İ,ı]`, l `[L,l]`, p `[P,p]`, r `[R,r]`, s `[S,s,ſ]`, t `[T,t]`, x `[X,x]`, y `[Y,y]`. The new classes are exactly these folds; no token uses k. Other HTML types, parsing, counting, exports and dependencies are unchanged. No correctness defect was found.
- **The new tests use the real pinned oracle and independently fixed controls.** `adapters/dsh/test/project_memory_guard.test.js:25-44` spawns Python in the pinned hooks directory with that directory first on `PYTHONPATH`, imports real `shared.claude_md_drift._pin_state`, and asserts a successful oracle process. The differential adds ten named Unicode vectors. The matrix exercises every character position of each opening and closing token with each Python-equivalent choice: 60 distinct positive documents expecting `found/2`, and 168 non-equivalent special-fold negative controls expecting `found/1` for rejected openers and `not_found/null` for rejected closers. It checks both the real Python oracle and JS against those fixed verdicts, so a shared wrong expectation or vacuous pass is guarded against. The seeded corpus has 180 mixed documents plus two structured exotic positive documents, more than 150 unique documents, and at least three observed verdict classes; its expected values come from the real oracle.
- **Non-vacuity was demonstrated against the prior JS.** In scratch `/private/tmp/pact-review-db331ca4/r23/old-b813470` only, the prior `b813470` production JS was run against the new tests with the real pinned oracle. All three new named-pattern tests failed for semantic reasons: differential vector `unicode-html-type1-cold-dotless-capital-i-opening` with `<scrİpt>` returned `{found,1}` instead of fixed `{found,2}`; the matrix's explicit U+0130 opener returned `found/1` instead of `found/2`; deterministic corpus case `deterministic-unicode-corpus-20` returned `{not_found,null}` instead of the oracle's `{no_markers,null}`. This confirms the tests detect the actual Unicode defect rather than passing on both old and new implementations.
- **Public truth matches landed behavior.** The active docs and tests were read across README, docs/platforms/dsh.md, the plan's controlling Revision 27 §36 and historical §34/§35, claim-matrix and gate-matrix. The positive resolver case and cyclic negatives are described accurately; stale Round-22 current-proof or universal wording appears only in explicitly withdrawn/historical context. The plan's scoped pre-freeze owner observations are labelled candidate evidence, not official counts. No false full Python-versus-JavaScript regex/Unicode parity claim or installed-host promotion claim was found.

### 4. Official Round-23 evidence counts independently measured

Read-only parsing of `docs/review/dsh-parity-remediation-2026-12-17/evidence` (223 files, 9,687,906 bytes):

- `audit.json`: 47,717 bytes, SHA-256 `b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82`, generated `2026-12-18T22:32:31Z`; `pass=true`, `audit_pass=true`, zero schema errors/errors/warnings, zero manifest errors, warnings dispositioned. Audited **75 receipts = 68 owned + 7 additive**, comparisons **74 match + 1 declared divergence**, archive verification true with 41 objects, 75 references and zero errors.
- `manifest.json`: 174,878 bytes, SHA-256 `edace40b588fe9b736872d768d2beb3382f67344a556d0762ad291c31715526c`; schemaVersion 2, baseline HEAD `bbaee910…`, vendor commit `edfea49920a29789717c31c856e79e591fe76ab4`, PACT 4.9.5, host 0.3.0-rc.4, source tree `a249f99e…` over 345 files; 68 owned receipts = 63 fresh equivalent + 5 fresh L8; seven additive, 75 total.
- `dispositions.json`: 23,765 bytes, SHA-256 `dfc55ed1d1f9202a1f1f74112ff1e3c3970dec632ffb5ee9e2c71208bacf1a17`, generated `2026-12-18T22:32:31Z`; four findings all closed `closed_verified_not_a_defect`, verdict changes zero, existing-test-result dependency count zero; frozen verified verdict counts unchanged (7 DIFFERENT_ACTIONABLE, 88 EQUIVALENT, 9 EQUIVALENT_BY_DIFFERENT_MECHANISM, 44 UNKNOWN).
- Receipt scan: 77 matching receipt JSON files under the evidence tree (75 top-level including additive, plus two nested runtime receipts); 76 `match`, only `EV-L8-016` divergent with its two declared recorder-check false entries. Every selected current predicate map is all-boolean-true: `EV-RUNTIME-D7-CALLS` **209/209 match** (enforce calls 1–2 next, 3–4 deny, 5–6 deny plus guidance; shadow attributed intent only; no host graceful ending), `EV-RUNTIME-F01-ARMS` **801/801 match across all 27 arms**, `EV-BOUND-F05` **18/18 match** (including the two positive attribution controls beyond historical 16), `EV-BOUND-F04` 32, `EV-BOUND-F07` 25, `EV-BOUND-D08` 11. These are freshly measured R23 values consistent with the displayed truth, not inherited counts.

### 5. Final closure binding

The evaluated final closure is the owner-regenerated Round-23 author draft:

- `docs/review/dsh-behavioral-parity-remediation-closure.json`: 185,594 bytes, SHA-256 `ba51740db1c4208fe1ba409091df88fb05c5424680f6fed0f74b9cb66d447fe6`; generated `2026-12-18T23:07:12Z`; `evidenceAuditSha256=b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82` equals actual R23 audit; zero open items, 41 closure rows.
- `docs/review/dsh-behavioral-parity-remediation-closure.md`: 184,609 bytes, 991 lines, SHA-256 `732fd0c60aa7c699d6baeafc704290f2ab4ecdf16bf1d956a2414606b5ef0199`, titled Round-23 final-source author draft; names frozen HEAD `bbaee910…`, fingerprint `a249f99e…/345`, plan Revision 27 §36, audit `b85a418d…`; explicitly records pending independent verdicts/Lead sign-off rather than self-certifying.
- Read-only `python -m parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json --worktree .` exited **0** at `2026-12-18T23:09:13Z`, empty stderr: `ok=true`, `pass=true`, `readOnly=true`, `report_schema_pass=true`, no schema errors, `errors=[]`, closure rows **41/41/41**, open items zero (32 fixed, 4 verified-not-defect, 5 documented-external-limit), actions **31/31** and `action_checks_passed=true`. Evidence audit pass, saved matches fresh, schemaAudit pass, host binding pass, `receipts_final_code_hashes_match=true`, `receipts_final_host_matches_actual=true`, frozen mismatches zero; baseline/current HEAD both `bbaee910…`, `headAccepted=true`, manifest baseline matches final source, 70 receipts bound to final source, seven disclosed additive receipts, source tree 345 files/fingerprint `a249f99e…`; frozen raw artifacts **282/282**, raw bytes **3,362,876/3,362,876**, receipt files **63/63**; host binding 70 expected/70 actual, no stale host receipts. Output was written only to scratch `/private/tmp/pact-review-db331ca4/r23/verify-closure-final.json`.

## Limitations and HANDOFF notes

- Read-only review: no tracked code, test, docs, official evidence, sidecar, dispositions or closure file was modified; no commit or push was made. Only this excluded report and private scratch were written. Task-238 is intentionally not self-completed.
- Only the focused tests and collection above were independently executed by this lane. Complete-suite totals, official receipt generation and host-audit execution belong to the Lead/author tooling and are observed with source/evidence binding rather than claimed as this lane's full rerun.
- Point-in-time conclusions apply to frozen tracked HEAD `bbaee910…` and fingerprint `a249f99e…/345`. Any tracked correction requires a fresh freeze/re-review. No tests-and-truth blocker remains.
