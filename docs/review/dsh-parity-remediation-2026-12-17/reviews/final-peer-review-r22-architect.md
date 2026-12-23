# Round-22 verify-only peer review — architecture, contracts and documentation truth

- **Reviewer:** `r21-architect-reviewer` (same warm reviewer; verify-only lane, read-only)
- **Task:** `task-240` (Round-22), following accepted R21 review `task-240`
- **Date:** 2026-12-18 (America/New_York)
- **Lane verdict:** **CLEAN / READY for this lane — no new confirmed defect.** Assigned concern `F-ARCH-R21-01` is correctly resolved as `closed_verified_not_a_defect`; its R22 change is tests-and-accounting only, not a production resolver change.

## 1. Frozen source identity

| Item | Independently observed value |
|---|---|
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Tracked HEAD | `b813470bff8c8064d83efb4ec5cd2b125d69a15c` |
| Source-tree fingerprint | `0aef631b29a1dd7894ab3af9177cb09192499c1845f7481a367aecf012896428` (345 files) |
| R22 delta from R21 `4fc201d9…` | 14 files, +1115/−383 |

The fingerprint was recomputed locally with the repository receipt implementation and matched the R22 manifest. `git diff` was empty and this review left the tracked tree, official evidence, sidecar and closure untouched. Its only write is this excluded report. Earlier R21 materials were treated as history; excluded drafts were not used as proof of R22 completion.

## 2. Assigned finding `F-ARCH-R21-01` — closed as verified not a defect

The original R21 observation planted a cycle at the dotted baseline filename while supplying raw `sessionId` value `claude-md-baseline.json`. The premise that this raw public id is the session leaf was incorrect. Pinned PACT v4.9.5 derivation sanitizes every character outside `[A-Za-z0-9_-]` to `_`, so the public raw id lands at the distinct leaf `claude-md-baseline_json`. The R22 lead-correction addendum states this accurately; it makes no official R22 proof/count/verdict claim.

I confirmed the frozen code and behavior rather than relying on that addendum alone:

- `python/src/pact_harness/runtime/project_memory.py` is unchanged from R21 to R22. Its `_pinned_session_candidate` mirrors the pinned sanitizer, and the classifies by operand probing for Python 3.12-style `RuntimeError` without matching exception text.
- Fresh direct probes importing the frozen module gave the same result on CPython 3.14.6 and 3.12.7:

| Probe tree (raw public id kept dotted) | Observed result |
|---|---|
| Cycle at actual dotted baseline leaf | Typed `resolver_mismatch`, baseline canonicalisation message, no path fields, tree unchanged |
| Cycle at actual sanitized `_json` session leaf | Typed `resolver_mismatch`, dedicated pinned-session-directory message, no path fields, tree unchanged |
| Valid dotted baseline regular file | `ok`; baseline path ends `claude-md-baseline.json`, session path ends `claude-md-baseline_json`, distinct and tree unchanged |

The three new R22 tests at `python/tests/test_project_memory_resolver.py:443`, `:480`, `:511` assert the real pinned sanitizer behavior (baseline cycle, sanitized leaf cycle, valid distinct leaf), and the existing generic-runtime-error test guards against text-based misclassification. Requiring a new speculative equality guard or production resolver change would address no reachable input under the documented public contract. Recording R21's low concern as `verified_not_a_defect`, with no product workaround, is justified.

## 3. Round-22 contract: adapter-owned ancestor ownership

### JavaScript state path contract

`adapters/dsh/lib/state_paths.js` adds only the `sameUidOrRoot` predicate and applies it to existing non-final canonical ancestors (`:156`, resolver branches `:217` and `:233`, private-directory walk `:394`). An existing final state root still requires the current effective uid; strict validation still never repairs/chmods an existing final directory or parent. Missing components are created by the current user with private mode. Foreign-owned non-final ancestors are now refused before creation or repair; root-owned platform prefixes remain traversable. The fallback when `process.getuid` is absent is the pre-existing platform pattern and does not weaken supported macOS/Linux ownership checks. No widening effect or contract inconsistency found.

### Python state path contract

`python/src/pact_harness/runtime/worker_identity.py:496-503` now refuses the filesystem root as an adapter state root, requires an existing physical canonical root to be a real directory owned by the effective uid, and for a missing root requires its nearest existing physical ancestor to be owned by effective uid or root. Foreign ancestors are refused before `ensure_private_dir` creates missing `0700` components. Existing configured/socket-parent semantics and revalidation before unlink, bind and identity write are unchanged; the remaining change in that file is comment clarification at `:585-590`. The Python and JS policies agree for the supported cases and match the README, `docs/platforms/dsh.md:1365` and Plan Revision 25 §34.

The contract remains a point-in-time pathname guard for cooperating same-uid agents. Neither source nor documentation claims inode/dirfd/openat2 atomicity, privilege separation, or TOCTOU immunity; the residual is expressly disclosed. R22 new worker tests (`test_worker_private_state.py:613-937`) exercise creation beneath root-owned platform prefixes, refusal of protected/foreign/root/non-directory/dangling/loop aliases, and revalidation before destructive or identity-writing steps. No new confirmed architecture or security-contract defect in this lane.

## 4. Documentation and governance truth

- README and `docs/platforms/dsh.md` distinguish historical R21 authority from current R22 authority. Their R22 ownership and resolver wording matches landed code. The R21 shipped wording is explicitly historical/superseded.
- `docs/plans/dsh-behavioral-parity-remediation.md` is actually Revision 25; §33 is retained R21 history and §34 controls R22. Remaining R21 references are qualified as historical or superseded rather than current proof.
- Claim-matrix R22 changes are confined to three honest-limit descriptions; gate-matrix changes rebind witness prose to the R22 frozen tree. Gate modes/eligibility and shadow external limits are not newly promoted by this round. Static F-TR-01 eligibility remains conditioned on final emitted-and-audited R22 schema-v2 receipt/predicate/arm-matrix binding; it is not a live-host claim.
- No overclaim of fresh installed-GUI execution or completed official authority from an excluded supplementary sidecar was found in current authoritative text.

## 5. Official R22 evidence examined

Read-only inspection of `docs/review/dsh-parity-remediation-2026-12-17/evidence/` found the R22 generation bound to HEAD `b813470…` and fingerprint `0aef631b…6428`:

- `manifest.json` (sha256 `00303ae7…ab051`): schema 2, 345 source files, dirty-at-run disclosure with the three excluded untracked review/closure roots, host version `0.3.0-rc.4`. Counts reconcile: 68 owned = 63 fresh-equivalent + 5 fresh L8; plus 7 additive receipts = 75 total. Runtime-witness receipts remain a separately nested audited root.
- Independent byte/hash verification of **all 68 owned manifest receipts and all 75 inventory entries (143 checks)** produced **zero mismatches**. The manifest, not this reviewer's rerun, is the official evidence record.
- `audit.json` (sha256 `e6766f51…71de`): `pass: true`, `audit_pass: true`, archive verification true, 75 receipts audited, 74 match + one declared divergence, zero schema errors/errors/warnings. `dispositions.json` (sha256 `d2a495cc…a30`) records the four findings (AF-03 low, AF-04/05/06 info) closed `closed_verified_not_a_defect`, no verdict changes and no existing-test-result verdict dependency.
- Nested `EV-RUNTIME-F01-ARMS` is schemaVersion 2, bound to the same HEAD/fingerprint, result `match`, all 801 predicate booleans true, 27 observed arms; nested `EV-RUNTIME-D7-CALLS` is schemaVersion 2, same binding, result `match`, all 209 predicate booleans true. Nested runtime-witness audit reports pass with both receipts matched. This verifies the static receipt facts, not a live GUI rerun.
- Owned boundary receipts inspected include F04 (32 predicates), F05 (18), F07 (25), D08 (11), consistent with the declared current counts. Counts and truth metadata show no R22 overstatement relative to the sources reviewed.

## 6. Fresh targeted executions

These are this reviewer's local reproductions on the frozen tree, **not official evidence emission and not a full-suite run**:

- `adapters/dsh`: `node --test test/state_paths.test.js` → exit 0, **7 passed, 0 failed** (88 ms), including R22 root-platform-prefix support and foreign-ancestor-refusal-before-creation cases.
- Frozen Python resolver suite on CPython 3.14.6 → exit 0, **32 passed** (7.88 s; one unrelated pytest deprecation warning). Same test file under pyenv CPython 3.12.7 → exit 0, **32 passed** (6.38 s).
- Frozen Python targeted set (`test_worker_private_state.py`, `test_docs_claims.py`, `test_claim_matrix.py`, `test_gate_matrix.py`, `test_docs_evidence_ledger.py`) on CPython 3.14.6 → exit 0, **140 passed** (10.09 s; one third-party warning).
- Direct frozen-module resolver probes noted in §2 → exit 0 on both supported versions with identical results.

## 7. Confirmed defects and limitations

**Confirmed R22 architecture, contract, documentation-truth or proof-binding defects: none.** No finding requires remediation in this lane.

This verify-only review covers architecture/contract coherence and documentation truth. It did not regenerate evidence, independently emulate a second OS uid outside the supplied test hooks, or replace the runtime/security/test reviewer lanes or their full-suite verification. The previously disclosed same-uid point-in-time limitation is not a new defect.
