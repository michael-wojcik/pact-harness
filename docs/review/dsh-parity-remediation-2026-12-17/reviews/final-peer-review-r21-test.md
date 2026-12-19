# Round-21 independent peer review — tests and truth lane

| Field | Value |
| --- | --- |
| Reviewer | r21-test-reviewer (pact-test-engineer warm peer-review lane) |
| Reviewed worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen tracked HEAD | `4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d` |
| Canonical source fingerprint | `bca79c29934db379c05a929cac2e6cc7b2aed3bcf3160b2c68a3ee5e83bb4c6a` over 345 files |
| Mode | Read-only review; this excluded untracked report is the only artifact written in the worktree |

## Verdict

**PASS for the tests-and-truth lane — no P0, P1, or P2 findings.** One non-blocking P3 test-adequacy finding (R21-T-01) concerns direct coverage of the new Python adapter-owned validation and revalidation branches. The R21 tests that were added are real and non-vacuous, the claims and measured evidence counts agree with the frozen sources and receipts, and the final R21 closure draft passes its schema/binding verifier. This lane is not final sign-off, merge authorization, or installed-host promotion.

## Findings

### R21-T-01 — P3 — New Python adapter-owned validation/revalidation branches have no direct tests

**Status:** Confirmed coverage gap; non-blocking. It is not a product-correctness defect and does not contradict the official parity verdict.

**Evidence**

- R21 adds about 107 lines of Python safety logic in `python/src/pact_harness/runtime/worker_identity.py`: `_canonical_adapter_root` at line 461, `ensure_adapter_socket_parent` at lines 495-538, and the adapter-owned branches of `write_identity_record` at lines 560-566 and 579-586. The branches include representation errors, shape refusal, physical-root refusal, canonical/physical-parent mismatch, `expected_parent requires adapter_state_root`, changed-parent refusal, and refusal before dead-record pruning/temp creation.
- `warm.serve` relies on the new helper and adds three call sites: initial validation before hooks import (`warm.py:481`), revalidation before unlink/bind with refusal `adapter socket parent changed before bind` (`warm.py:502-507`), and identity write with `expected_parent` (`warm.py:532-539`).
- A search of `python/tests/` for `ensure_adapter_socket_parent`, `_canonical_adapter_root`, `adapter socket parent changed`, `expected_parent requires adapter_state_root`, and `adapter socket parent changed after validation` returned **zero matches**. `adapter_state_root` / `adapter-state-root` occur only in documentation-string assertions in `python/tests/test_docs_claims.py:752-780,1084-1088` and a witness string in `python/tests/test_gate_matrix.py:703`; those assert text, not runtime behavior.
- JavaScript coverage is genuine but covers the happy path and initial refusal paths: `adapters/dsh/test/worker_private_state.test.js:482` exercises a real short raw alias through real worker start (thus executing the three success revalidations), `:530` covers initial refusal shapes and simulated foreign ownership, and `:612` covers direct-CLI no-opt-in/wrong-leaf/broad-leaf refusal. None forces a parent change between hooks import and bind, between bind and identity write, or exercises `write_identity_record`'s `expected_parent` mismatch and second-revalidation refusal branches.

**Why P3 rather than blocking**

The success path through all three validation sites is exercised end-to-end against the real worker, initial refusal classes are exercised, and R20b confinement tests remain green. The documentation explicitly frames the checks as point-in-time metadata-only validation rather than TOCTOU immunity, and does not claim direct measured coverage of these new seams. Missing negative injection tests therefore leave resilience evidence thin for future changes, but do not establish a current behavioral, evidence-truth, or parity defect.

**Suggested follow-up (not performed in this read-only review)**

Add hermetic tests that exercise the listed `ensure_adapter_socket_parent` refusals (dangling/non-directory/loop/root aliases, mismatched raw parent, non-text inputs), force a parent swap between `warm_import` and bind and assert `PrivateDirError` with no unlink/bind, and force `write_identity_record` expected-parent mismatch and the second revalidation refusal with assertions that no pruning or temp file occurs.

## Independent verification and observations

### 1. Frozen subject

- `git rev-parse HEAD` returned `4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d` on branch `fix/dsh-parity-remediation-2026-12-16`; tracked status was clean throughout.
- The source fingerprint was recomputed read-only with `parity_evidence.receipts.source_tree_fingerprint` and returned `bca79c29934db379c05a929cac2e6cc7b2aed3bcf3160b2c68a3ee5e83bb4c6a` with 345 canonical files, matching the frozen binding supplied to reviewers.
- Untracked entries are the excluded review artifacts only (`docs/review/dsh-behavioral-parity-remediation-closure.{json,md}` and `docs/review/dsh-parity-remediation-2026-12-17/`). This report was written only under the latter's excluded `reviews/` directory.

### 2. Focused hermetic tests actually executed by this reviewer

All Python runs used `PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`, and the worktree's `python/src` plus `tools` first on `PYTHONPATH`. The Node run used Node v26.13.1 and the worktree tests; the worker-spawning tests inherit explicit worktree `PYTHONPATH`. No command wrote tracked files.

| Check | Result |
| --- | --- |
| `node --test adapters/dsh/test/worker_private_state.test.js adapters/dsh/test/state_confinement.test.js` | **26 tests, 26 pass, 0 fail, 0 skipped.** All three R21 tests ran: real short raw alias worker start (569 ms), initial adapter-owned parent refusals (13 ms), direct CLI no-opt-in/wrong-leaf/broad-leaf refusals (1623 ms). R20b preflight/substitution tests also passed. |
| `pytest -q python/tests/test_project_memory_resolver.py` on Python 3.12.7 | **27 passed** in 6.80 s. |
| Same resolver file on Python 3.14.6 | **27 passed** in 6.00 s (one pytest deprecation warning). |
| Same resolver file on Python 3.13.14 and 3.15.3 | **27 passed** on each (site-packages borrowed from the adjacent installed interpreter because those interpreters lack pytest; worktree code still first on `PYTHONPATH`). |
| `pytest -q python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_gate_matrix.py python/tests/test_docs_evidence_ledger.py` on Python 3.12.7 | **117 passed** in 15.40 s. |
| `pytest --collect-only -q python/tests` on Python 3.12.7 | **1527 tests collected**, exactly equal to `P8_COLLECTED = 1527` in `python/tests/test_docs_evidence_ledger.py`. The R21 ledger diff updates only that pin (R20 1524 + 3 new resolver cases). |

The targeted R21 tests include real filesystem cycle fixtures for both pinned-session leaf shapes (self-loop and multi-step cycle), pathless typed resolver errors, tree-unchanged assertions, sibling baseline still resolving, and a distinct non-loop `RuntimeError` diagnostic. The JS happy-path test uses a real worker, asserts raw-alias `socketPath`, child pid, raw spelling in identity, and a canonical physical socket path longer than the AF_UNIX limit. These are substantive assertions, not string-only tests.

This reviewer did not rerun the complete Python suite or complete Node suite. The refreshed closure draft reports the Lead's clean-environment full runs on this same frozen HEAD (Python 1526 passed, 1 designated skip; Node 520 passed), which are consistent with this lane's independent collection count (1527 total) and R20's 517 Node tests plus three new R21 Node tests; those full-suite numbers were not independently remeasured here.

### 3. Negative/non-vacuity check of the additions

In `/tmp/r21-test-review/old-a6e1116` (scratch outside the worktree), I extracted the prior R20 source `a6e1116` with `git archive`, copied in only the new R21 test files, and ran the new cases against the old product code.

- All three new Python resolver cases failed on R20 source for the intended semantic reasons: both real pinned-leaf cycle cases received the old baseline-parent loop message instead of the dedicated pinned-session-directory message; the non-loop attribution case received `resolver_unavailable` instead of typed `resolver_mismatch`.
- All three `r21_*` Node tests failed against R20 (`pass 0, fail 3, skipped 0`); the parent-refusal test failed on a missing expected typed exception shape.

Thus the added tests distinguish the R21 behavior from the prior release rather than passing vacuously. This scratch check is evidence of test sensitivity only; it is not a product result for R21.

### 4. Source, claims and truth-matrix review

Reviewed the R21 production changes in `adapters/dsh/lib/state_paths.js`, `adapters/dsh/lib/worker.js`, `python/src/pact_harness/cli.py`, `runtime/project_memory.py`, `runtime/warm.py`, and `runtime/worker_identity.py`, alongside the R21 test diffs and pinned documentation in `README.md`, `docs/platforms/dsh.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/conformance/claim-matrix.json`, and `docs/conformance/gate-matrix.json`.

- Adapter-owned socket mode is narrow and opt-in only for `HarnessWorker`'s default derived state root; configured socket paths and direct/default Python CLI callers retain strict prior behavior. The JS opt-in requires the exact derived raw parent and `dsh-<pid>-<counter>.sock` leaf, canonicalizes aliases, refuses filesystem-root anchors and broad/foreign/symlink/non-directory leaves without repair, and returns/keeps the raw alias spelling for bind and identity. This agrees with the claims and tests.
- Python `ensure_adapter_socket_parent` resolves the physical root, requires the already-created or new private `pact-harness` parent at exact owned mode 0700 under strict existing validation, and confirms the raw parent's realpath equals the expected canonical parent. `warm.serve` validates before hooks import, revalidates before unlink/bind, and passes `expected_parent` into `write_identity_record`, which revalidates before pruning/temp creation. The code and docs both limit this to point-in-time same-UID cooperation, not openat2/privilege-separated atomicity.
- `_reject_symlink_loop` maps ELOOP by the operand being validated: pinned-session leaf cycles produce typed, pathless `resolver_mismatch` with `cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory`; baseline-parent and state-root messages remain distinct. `_resolve_with_pinned` classifies a `RuntimeError` by probing the baseline/parent operand before the derived pinned-session candidate, not by matching exception text; a non-loop or unattributable failure retains the truthful generic `pinned session directory derivation failed: RuntimeError: ...` diagnostic. No successful result exposes `baselinePath` on these failures, and no state mutation was found in the reviewed paths.
- R21 documentation pins explicitly supersede the R20 descriptions of default-derived socket-parent repair and session-leaf classification. The docs and matrices claim no installed DSH host patch, no new measured parity/gate promotion, no live installed-host graceful turn-end claim, and retain D7 shadow and D8/worktree_guard as blocked/ineligible where stated. Pinning tests for those statements and the R21 revision titles/sidecar binding pass against the worktree's actual artifacts.

No overclaim or mismatch was confirmed in the reviewed claims. This is a review of the cited paths and pinned claims, not a line-by-line re-audit of the entire 105-file cumulative remediation.

### 5. Official R21 evidence counts

Independently parsed on the frozen worktree:

- `evidence/audit.json` SHA-256 `b980c6d9f5b5b9febc495db4e1d101dcaa3f222bad9645af5b0314eeeede335f`: schemaVersion 2, `pass=true`, `audit_pass=true`, zero schema errors/errors/warnings, zero manifest errors, archive verification true (41 objects, 75 references, zero errors). It audits **75 receipts = 68 owned + 7 additive**; comparisons are **74 match + 1 divergence**. The known divergence is `EV-L8-016`, already dispositioned and bound to the frozen source; it is not represented as a pass.
- `evidence/manifest.json` SHA-256 `f9d7ec3ea465dda5d92dfb71016fbd074aad9a0ea02f75fe768bbabf56ecec99`: schemaVersion 2, baseline HEAD `4fc201d9…`, vendor commit `edfea499…`, PACT 4.9.5, host `0.3.0-rc.4`, source tree `bca79c…` over 345 files; owned receipt ids 68 and additive ids 7.
- `evidence/dispositions.json` SHA-256 `02738ee86a808cecbe092ee831ec54d1695c91b48a802c650e9b74e6874a737d`: four findings, all four closed as `closed_verified_not_a_defect`; `allClosed=true`, `allVerifiedNotADefect=true`, no verdict changes. Frozen verified verdict counts: DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EQUIVALENT_BY_DIFFERENT_MECHANISM 9, UNKNOWN 44.
- Receipt predicate maps match the documented measured counts: `EV-RUNTIME-D7-CALLS` has **209/209** boolean-true predicates, result `match`; `EV-RUNTIME-F01-ARMS` has **801/801** boolean-true predicates across **27** matched arms, result `match`. Boundary receipts are F04 **32**, F05 **18** (including the two added positive attribution controls), F07 **25**, and D08 **11**, all result `match`. Across the inspected receipt predicate maps the only non-true entries are `EV-L8-016`'s two divergence predicates, consistent with its declared divergence status.
- The refreshed closure's statement that official R21 evidence is emitted-and-audited on this exact frozen source agrees with the audit/manifest/lineage hashes and frozen file verification below. No receipt count was inherited from the R20 summary.

### 6. Final closure draft binding

The final state evaluated is the R21 refresh written by its owner at `2026-12-18T19:35:40Z`:

- `docs/review/dsh-behavioral-parity-remediation-closure.json` SHA-256 `d61d2d8c9bcc03010ccdbbefe1ffafadbf7557a4f02fd52ea42a7e4f54b1c045`, titled as a Round-21 author draft, binds `evidenceAuditSha256` to the actual R21 audit `b980c6d9…`.
- `docs/review/dsh-behavioral-parity-remediation-closure.md` SHA-256 `a31e08b215d593b1c197fe27caf7ec4504d0f3c34c09ce6fb68faac844ff0d91`, titled `(Round 21 final-source draft)`, names frozen HEAD `4fc201d9…`, fingerprint `bca79c…`, the refreshed audit digest, and explicit pending independent sign-offs/Lead reservation rather than self-certifying.
- Read-only `python -m parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json --worktree .` exited **0** at `2026-12-18T19:37:52Z`: `ok=true`, `pass=true`, `report_schema_pass=true`, zero report-schema errors, `closure_rows_checked/passed/total = 41/41/41`, zero open items, 31 action checks passed, evidence audit pass with 75 audited receipts, archive 41 objects and zero errors, schema audit pass, host binding pass, `receipts_final_code_hashes_match=true`, `receipts_final_host_matches_actual=true`, zero frozen mismatches, manifest baseline matching final source and current/baseline HEAD both `4fc201d9…`. Verifier output was written only to `/tmp/r21-test-review/verify-closure-refreshed.json`.

**Resolved observation:** An earlier closure snapshot read during this review (around 19:25Z) was still the R20 digest draft and failed verifier schema binding. The owner replaced it at 19:35:40Z with the R21-bound artifact above; re-verification on the current artifact passed completely. It is not a remaining finding, and earlier draft hashes are intentionally not used as evidence against the final draft.

## Limitations and HANDOFF notes

- Review was read-only; no tracked code, evidence, sidecar, dispositions, or closure report was modified, and no commit was created. Task-238 is deliberately not self-completed.
- Only focused tests and collection above were independently executed; official audit/frozen-input verification and the full-suite counts belong to the audit tooling/Lead and are reported as observed rather than claimed as this lane's own full rerun.
- All observations are point-in-time against frozen HEAD `4fc201d9…`; any later tracked change requires re-review. The sole confirmed finding is P3 R21-T-01 and is non-blocking.
