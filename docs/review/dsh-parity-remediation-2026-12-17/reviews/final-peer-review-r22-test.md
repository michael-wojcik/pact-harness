# Round-22 independent peer review — tests and truth lane

| Field | Value |
| --- | --- |
| Reviewer | r21-test-reviewer (pact-test-engineer warm peer-review lane) |
| Reviewed worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen tracked HEAD | `b813470bff8c8064d83efb4ec5cd2b125d69a15c` |
| Canonical source fingerprint | `0aef631b29a1dd7894ab3af9177cb09192499c1845f7481a367aecf012896428` over 345 files |
| Mode | Read-only review; this excluded untracked report is the only artifact written in the worktree |

## Verdict

**NOT READY for the tests-and-truth lane — one blocking P2 documentation-truth finding (R22-DOC-TRUTH-01).** All focused tests executed for this review pass and the R22 tests are substantive, but all five public documentation surfaces falsely state that every new R22 resolver test returns a typed pathless mismatch with no `baselinePath`. The new positive resolution test actually asserts a successful result with a `baselinePath`, and a docs pin encodes the false sentence. The final R22 closure draft is refreshed and passes its verifier; the earlier R21-T-01 coverage gap is substantively remediated. This lane is not final sign-off, merge authorization, or installed-host promotion.

## Findings

### R22-DOC-TRUTH-01 — P2 (blocking) — Published R22 resolver-test claim contradicts the positive test it describes

**Status:** Confirmed documentation-truth defect in tracked public docs and its docs-pin test. The production resolver behavior and the new tests themselves are not found defective.

**Published claim (seven copies across five tracked docs).** The current Round-22 text says:

> New Round-22 tests cover cyclic dotted baseline self and multi-step cases with a reserved-looking raw id, cyclic sanitized underscore session-leaf self and multi-step cases with that raw dotted id, and valid baseline resolution with the session id landing at its distinct sanitized leaf. **All retain typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation.**

Copies: `README.md:534-538`; `docs/conformance/claim-matrix.json:180`; `docs/conformance/gate-matrix.json:58`; `docs/plans/dsh-behavioral-parity-remediation.md:1139`; `docs/platforms/dsh.md:341-345`, `:620`, and `:1398-1402`. README and the platform doc wrap the same wording across lines; the matrices/plan contain it in their long current-truth entries.

**Direct contradiction in the new test.** `python/tests/test_project_memory_resolver.py:511-533` defines `test_r22_reserved_looking_session_id_resolves_as_distinct_sanitized_leaf`. It creates a valid dotted baseline file and calls the resolver with raw id `claude-md-baseline.json`; it then asserts:

- line 528: `result["status"] == "ok" and result["ok"] is True`;
- line 529: `result["baselinePath"] == str(baseline.resolve(strict=False))`;
- lines 530-531: `result["sessionDir"]` is the distinct sanitized underscore leaf `claude-md-baseline_json` and differs from `baselinePath`;
- line 532: the sanitized session leaf is not created. The request succeeds with a `baselinePath`; it does not return typed `ERROR_MISMATCH`, is not pathless, and does not omit `baselinePath`.

Only the two cyclic test functions — `:443` (dotted baseline self/multi-step cases) and `:480` (sanitized session-leaf self/multi-step cases) — assert the typed pathless error contract. The third new test is explicitly a positive control. The word **All**, whose antecedent includes that valid-baseline resolution case, makes the published conjunction false. The same paragraph is then followed by accurate R21 retained-behavior text, so the defect is specifically this over-broad sentence.

**Tests currently pin the error rather than catching it.** `python/tests/test_docs_claims.py:771-772` independently requires both sentences, including the verbatim `All retain typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation.` The 117 docs/claim/gate/ledger tests pass because they check presence of this prose, not its consistency with the positive test's result. This is exactly the truth gap the docs pins should prevent.

**Why P2 and blocking.** This remediation's truth deliverable is that public claims and truth matrices accurately describe landed behavior and tests. The false statement is repeated in README, both conformance matrices, the controlling plan, and the platform guide, and is actively locked in by a docs test. It misleads readers about error behavior of the new positive resolver path. It is not a runtime/security defect and does not change parity verdicts or evidence counts, so it is not P1; it is a substantive public-claims truth defect, not a stylistic wording nit, so it is not P3.

**Suggested correction (not performed in this read-only review).** Scope the error sentence to the cyclic cases, e.g. that the cyclic cases retain the typed pathless mismatch while the valid-baseline case resolves successfully with the dotted baseline path and distinct sanitized session leaf. Update the pinned assertions in `test_docs_claims.py` accordingly (prefer pinning the separate positive and cyclic contracts). Because this changes tracked docs/tests, the project's own proof-authority rule requires a new freeze/rebind rather than claiming the current R22 evidence or closure covers the corrected tree.

## R21-T-01 follow-up status

**Resolved in substance by the R22 tests.** The R22 commit adds 11 parametrized Python cases in `python/tests/test_worker_private_state.py:613-1005` and two JS cases in `adapters/dsh/test/state_paths.test.js`; all passed in focused execution. They directly exercise: initial adapter-owned validation and creation, real root-owned platform-prefix acceptance, foreign existing root/ancestor refusal without creating or changing victims, root/non-directory/dangling/loop aliases, non-text and bad-shape inputs, raw-parent realpath mismatch, `write_identity_record` expected-parent mismatch before prune/temp, a second revalidation refusal using both a real `chmod 0755` and an injected divergent parent, `warm.serve` initial refusal before import/unlink, and post-import revalidation blocking unlink/bind/identity. The tests include empty/tree/stat snapshots and forbidden-call spies for prune/temp/identity, so they are non-vacuous. R21-T-01's material safety-seam coverage gap no longer remains.

## Independent verification and observations

### 1. Frozen subject

- `git rev-parse HEAD` = `b813470bff8c8064d83efb4ec5cd2b125d69a15c`, branch `fix/dsh-parity-remediation-2026-12-16`, latest commit `fix: close Round-22 DSH ownership and truth findings`. Tracked status remained clean; only excluded review artifacts are untracked.
- Read-only `parity_evidence.receipts.source_tree_fingerprint` returned `0aef631b29a1dd7894ab3af9177cb09192499c1845f7481a367aecf012896428`, 345 canonical files, matching the frozen binding. This sole report is written under the excluded `docs/review/dsh-parity-remediation-2026-12-17/reviews/` prefix and does not change that fingerprint.

### 2. Focused hermetic tests actually executed

All Python runs used `PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`, the worktree's `python/src` and `tools` first on `PYTHONPATH`, and scratch `TMPDIR` under `/private/tmp/pact-review-db331ca4/r22/test/tmp`. Node was v26.13.1. No full-suite rerun was performed by this lane.

| Check | Result |
| --- | --- |
| `pytest -q python/tests/test_worker_private_state.py` on CPython 3.12.7 | **23 passed** in 6.31 s; all 11 R22 parametrized cases ran and passed, no skips. |
| `node --test adapters/dsh/test/state_paths.test.js` on Node v26.13.1 | **7 tests, 7 pass, 0 fail, 0 skipped** in about 92 ms; both new `r22_*` ownership tests and five prior tests passed. |
| `pytest -q python/tests/test_project_memory_resolver.py` on CPython 3.12.7 | **32 passed** in 9.28 s; includes the three new R22 functions / five parametrized cases, including the positive resolution case quoted in the finding. |
| `pytest -q python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_gate_matrix.py python/tests/test_docs_evidence_ledger.py` on CPython 3.12.7 | **117 passed** in 10.37 s. The docs pins pass while pinning the false sentence. |
| `pytest --collect-only -q python/tests` on CPython 3.12.7 | **1543 tests collected**, exactly matching `P8_COLLECTED = 1543` at `python/tests/test_docs_evidence_ledger.py:103`. |

The refreshed closure draft reports the Lead-owned full Node and full Python runs green on this frozen tree; those complete-suite counts were not independently remeasured by this lane. The R22 source/tests changed 14 tracked files from R21 (`b813470` only).

### 3. Source and test review

Reviewed R22 diffs and current code in `adapters/dsh/lib/state_paths.js`, `adapters/dsh/test/state_paths.test.js`, `python/src/pact_harness/runtime/worker_identity.py`, `python/tests/test_worker_private_state.py`, `python/tests/test_project_memory_resolver.py`, and the docs/test pin changes.

- JS `sameUidOrRoot` is added to `state_paths.js:156-158`; `resolveStateRoot` allows existing non-final ancestors owned by current uid or root and refuses foreign ones (`:176-255`), while the final existing root still requires current uid. `ensurePrivateDir` validates existing canonical ancestors with the same rule (`:375-400`) and strict existing validation still refuses broad/symlink/foreign/non-directory victims without chmod/repair. The new R22 JS tests use real files and injected ownership presentation to check both allowed and refused cases.
- Python `_canonical_adapter_root`/`ensure_adapter_socket_parent` (`worker_identity.py:461-551`) refuse the filesystem root, require an existing physical final root owned by current euid, allow a missing root only beneath nearest existing physical ancestor owned by current euid or root, and refuse foreign existing roots/ancestors. I also read `ensure_private_dir` (`:50-255`): it walks each component from root, refuses foreign non-final components, never chmods existing broad final directories, and verifies created dirs at 0700, so the nearest-ancestor check is not undermined by an unchecked intermediate component.
- `write_identity_record` (`worker_identity.py:554-653`) performs its first parent validation before building the identity payload and pruning/temp work, builds the payload, revalidates before prune/temp, and raises the distinct changed-parent errors. `warm.serve` passes the validated adapter parent and `expected_parent`; R22 tests cover initial refusal before hooks/import and revalidation before unlink/bind with real chmod and injected divergence. R21/R22 real-worker happy paths cover the successful chain.
- R22 makes no production resolver change; the new tests document the already-landed sanitizer behavior (dots map to underscore, so the raw dotted id resolves to a distinct sanitized session leaf). This behavior is confirmed by the passing source and tests. The defect is the public prose describing all new cases as failures, not the resolver behavior.
- No production correctness or security defect was confirmed in the R22 ownership/revalidation changes. The only confirmed defect is R22-DOC-TRUTH-01 above. This is a focused review of R22 changes and affected claims, not a new line-by-line audit of the entire cumulative remediation.

### 4. Official R22 evidence counts independently measured

Read-only parsing of `docs/review/dsh-parity-remediation-2026-12-17/evidence` (223 files, 9,581,009 bytes):

- `audit.json`: 47,717 bytes, SHA-256 `e6766f51129ad95cd3d56f9d90e3b4c169b2672c21fc7d2f4b50722c21db71de`; `pass=true`, `audit_pass=true`, zero schema errors/errors/warnings, zero manifest errors, warnings dispositioned; audited **75 receipts = 68 owned + 7 additive**, comparisons **74 match + 1 divergence**; archive verification true with 41 objects, 75 references, zero errors. The sole divergence is the disclosed `EV-L8-016`, not represented as pass.
- `manifest.json`: 174,878 bytes, SHA-256 `00303ae7f620740d6b1313ded2aa5a331c56387384f48be3bf767f4d165ab051`; schemaVersion 2, baseline HEAD `b813470b…`, vendor commit `edfea49920a29789717c31c856e79e591fe76ab4`, PACT 4.9.5, host 0.3.0-rc.4, source tree `0aef631b…` with 345 files; owned receipts 68, additive receipts 7; fresh equivalent 63, fresh L8 5, total 75.
- `dispositions.json`: 23,765 bytes, SHA-256 `d2a495cc0fe4fc3198e04806a823d30daea7644f18be0ee19211ccc3ca775a30`; four findings all closed `closed_verified_not_a_defect`, no verdict changes, existing-test-result dependency count zero.
- Receipt predicate scan: 1,288 predicate entries across evidence receipts; the only non-match/non-true receipt is `EV-L8-016` with its two declared divergence entries. Selected current maps are all boolean true and result `match`: `EV-RUNTIME-D7-CALLS` 209, `EV-RUNTIME-F01-ARMS` 801, `EV-BOUND-F05` 18. These agree with displayed docs counts; measured R22 counts were not inherited from R21.

### 5. Final closure draft binding

The evaluated final state is the refreshed R22 draft generated `2026-12-18T21:08:10Z`:

- `docs/review/dsh-behavioral-parity-remediation-closure.json` SHA-256 `8da02212b6206ad3fa958067d5e97e76a9d2086ef2db901639b2407c6b69e2e5`; title/metadata binds `evidenceAuditSha256` to actual R22 audit `e6766f51…`; zero open items.
- `docs/review/dsh-behavioral-parity-remediation-closure.md` SHA-256 `7a09cec8563aa539b31938f0693a9c5d9dcc5df36e7099e505f0a542d8a0ab8a`, titled Round-22 final-source author draft, names HEAD `b813470b…`, fingerprint `0aef631b…`, plan Revision 25, audit `e6766f51…`, and pending independent sign-offs rather than self-certifying.
- Read-only `python -m parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json --worktree .` exited **0** at `2026-12-18T21:12:00Z`: `ok=true`, `pass=true`, `report_schema_pass=true`, no report-schema errors, closure rows **41/41/41**, open items 0 (32 fixed, 4 verified-not-defect, 5 documented-external-limit), actions **31/31**, evidence audit pass, archive 41 objects zero errors, `schema_audit_pass=true`, `host_binding_pass=true`, `receipts_final_code_hashes_match=true`, `receipts_final_host_matches_actual=true`, frozen mismatches 0, baseline/current HEAD both `b813470b…`, 70 receipts bound to final source, seven additive boundary receipts disclosed. Output was written only to scratch `/private/tmp/pact-review-db331ca4/r22/test/verify-closure-refreshed.json`.

**Resolved transient observation:** An earlier closure snapshot read around 21:07Z was still the R21 digest draft with `evidenceAuditSha256=b980c6d9…` and failed only `report_evidence_audit_hash_mismatch`. Its owner refreshed it at 21:08:10Z; the final artifact above passes completely. This is not a remaining finding and old-draft hashes are not used against the final draft. The closure report's Round-22 resolver paragraph does not repeat the false 'All' term, but the tracked public docs and pins in R22-DOC-TRUTH-01 still do.

## Limitations and HANDOFF notes

- Read-only review: no tracked code, test, docs, evidence, sidecar, dispositions, or closure file was modified; no commit was made. Task-238 is intentionally not self-completed.
- Only focused tests and collection above were independently executed. Full-suite totals, official receipt generation and host audit belong to the Lead/audit tooling and are observed rather than claimed as this lane's own full rerun.
- Point-in-time conclusions apply to frozen HEAD `b813470b…` and fingerprint `0aef631b…/345`; any tracked correction requires a fresh freeze/re-review. Verdict remains NOT READY because of blocking P2 R22-DOC-TRUTH-01.
