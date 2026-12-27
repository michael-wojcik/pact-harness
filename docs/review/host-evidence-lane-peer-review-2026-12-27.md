# Peer review — host-evidence lane

- **Date:** 2026-12-27 UTC
- **Branch / worktree:** `fix/host-evidence-lane-2026-12-27` in `.worktrees/host-evidence-lane-2026-12-27`
- **Reviewed range:** `9499f3374fc0bbbe49c49a18047c394035a57d32` (`origin/main`) → `31d457925e3fafa6d4b55ed00c69a9a1e2219cc7` → remediation `f67da92b6627b271699d926170dcadd614c8df6f`
- **Scope:** local commits only; no PR was opened, pushed, or merged. No remote CI checks or inline review threads exist for this branch.

## Reviewers

| Lane | Lens | First round | Remediation verification |
|---|---|---|---|
| `warm-architect` | Design coherence, separation of portable vs host-bound evidence, policy/docs truth | Request changes — one blocking documentation-truth finding | Merge-ready |
| `warm-tester` | Test adequacy, coverage migration, fail-closed lane, census/truth pins | Approve — no blocking findings | Merge-ready |
| `warm-coder` | Helper correctness, imports, path/mode classification, maintainability | Approve — no blocking findings | Acted as reviewer-to-fixer; not a self-verifier |
| cold reviewer (anonymous `general-purpose`, diff-only) | Diff-only reading with no plan, contract, or session narrative | No functional merge blocker; one non-blocking doc finding and one whitespace nitpick | Prior findings resolved; no new blocking defect |

All three warm reviewers were fresh reviewers relative to the authors. The cold reviewer saw only the diff and repository files, with no author narrative. After remediation, the warm architect and tester re-reviewed only the delta; the cold reviewer re-checked the delta. The coder reviewer fixed the findings and did not approve its own remediation.

## Findings and dispositions

All first-round findings were resolved in `f67da92`.

| # | Recommendation | Severity | Reviewer(s) | Location | Disposition |
|---|---|---|---|---|---|
| 1 | Ledger §7 heading still said 2026-12-25 / v0.12.2 standalone-DSH-fix while the body described the 2026-12-27 host-evidence-lane census | Blocking | architect | `docs/review/p8-evidence-ledger.md:211` | Fixed: heading now matches the dated 2026-12-27 v0.12.4 host-evidence-lane census and body; historical sections untouched. |
| 2 | Docs claimed a mismatched ASAR always raises `BoundaryContractError`, but the documented non-hermetic pytest invocation surfaces `RuntimeError` from the `probe_fork` broker wrapping that error | Suggestion | coder, tester, cold | `README.md:496-501`, `CHANGELOG.md:7`, `python/evidence/test_real_host_boundaries.py:6-10` | Fixed: direct validator vs brokered pytest carrier now stated precisely. Behavior was already fail-closed. |
| 3 | Fail-closed prerequisite policy and its only test moved out of the default suite; a future change to `pytest.skip()` or removal of a prerequisite would stay green in CI | Suggestion | architect, tester | `python/tests/parity_boundary_support.py:21-41`, `python/tests/test_parity_boundaries.py:56-78`, `python/evidence/test_real_host_boundaries.py:42-61` | Fixed: pure policy lives in the shared support module, the evidence lane delegates to it, and portable default tests cover missing prerequisites and never-skip behavior. |
| 4 | Gate test mocked the aggregate result and never proved all five prerequisites are individually checked | Suggestion | tester | `python/tests/test_parity_boundaries.py:56-78` | Fixed: default tests mock existence only and assert all-five missing and each prerequisite absent individually using `/mock/...` paths. No ambient probe was reintroduced. |
| 5 | Real-mode `frozen_root` validation used a bare `assert`; invalid/absent root had no test | Nitpick | coder, tester | `python/tests/parity_boundary_support.py:57-69`, `python/tests/test_parity_boundaries.py:80-103` | Fixed: explicit `ValueError` for missing or non-directory root, plus tests for invalid mode, missing root, nonexistent root, and file-not-directory. |
| 6 | Unused `json` and `math` imports remained in the default boundary test | Nitpick | coder | `python/tests/test_parity_boundaries.py` | Fixed: imports removed; current source pin updated. |
| 7 | Extra blank line at EOF made `git diff --check` exit 2 | Nitpick | coder, cold | `python/evidence/test_real_host_boundaries.py` EOF | Fixed: `git diff --check` exits 0. |
| 8 | “No ambient host path remains under `python/tests`” was literally false because of inert string literals | Nitpick | architect | `CHANGELOG.md:8` | Fixed: narrowed to “no default test probes or skips on ambient installed-host paths.” |

## Open questions and dispositions

| Source | Question | Disposition |
|---|---|---|
| architect | Should hardcoded evidence-lane prerequisites become configurable for fresh clones? | **Ruled, deliberate:** this is an explicit pinned-host reproduction lane; missing prerequisites fail closed as a setup error, never skip. Parameterizing artifact roots is optional future work, not a defect in this change. |
| architect | Bare `pytest` from the repository root collects `python/evidence` and hits unrelated pre-existing collection errors. | **Ruled out of scope:** documented and CI invocations target `python/tests` or the evidence file explicitly; not introduced here. |
| coder | Is a typed `BoundaryContractError` required at the pytest boundary? | **Ruled:** fail-closed is the contract; either direct typed error or broker `RuntimeError` carrying it is acceptable. Docs were qualified rather than changing the broker API. |
| coder | `REAL_FROZEN_ANALYSIS` is a hardcoded developer worktree path, limiting portability to another machine even with the pinned host. | **Ruled, accepted:** documented limitation of the opt-in host-bound evidence lane; optional future configurability, not required for merge. |
| tester / cold | None. | No unanswered open questions. |

## Verification

- **Full default Python suite on `f67da92`:** `2435 passed, 1 skipped, 1 warning in 636.03s (0:10:36)`, exit 0. The single skip is the declared existing opt-in test in the skip registry.
- **Collection census:** 2436 collected in `python/tests`, matching `P8_COLLECTED = 2436` and the current-tree docs truth pins.
- **Focused truth trio** (`test_docs_evidence_ledger.py`, `test_docs_claims.py`, `test_parity_boundaries.py`), independently rerun by warm-tester: 77 passed in 50.57s (one third-party warning).
- **Opt-in real-host lane after remediation:** 1 passed (the prerequisite gate), 7 fixture setup errors, 0 skipped. The seven host-dependent witnesses fail closed because this workstation's auto-updated installed ASAR (`a2afac6f…`) no longer matches the evidence-pinned build (`900c93ce…`); the failure is the documented `RuntimeError` carrying `BoundaryContractError`. This is the intended boundary, not a regression in portable suite behavior.
- **Whitespace:** `git diff --check` exits 0.

## Final state

**Ready to merge** on the reviewed code at `f67da92`; the full default suite, independent truth reruns, fail-closed evidence-lane behavior, and both re-review lanes agree. The seven real-host witnesses were not re-bound to the newer desktop build and remain intentionally fail-closed until fresh evidence is produced for a pinned host artifact. No push, PR creation, merge, or AFG welcome configuration write was performed by this review.
