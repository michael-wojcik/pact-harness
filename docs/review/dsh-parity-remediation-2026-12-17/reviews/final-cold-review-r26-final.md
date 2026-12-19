🛠️: **Cold review — diff `origin/main...004d0fb69066725019176c4c7eafcacd6f2fe4cd`**

## What the diff claims to do

Read from the diff and its tests alone:

- Bring the DSH adapter to `docs/platforms/dsh.md` parity: confine task/team state paths, validate ownership and permissions, guard project-memory baselines, normalize native tool arguments/results, classify `apply_patch` targets, add the typed `turn_stop` v2 contract, and negotiate worker capabilities with bounded, non-retrying failures.
- Extend Python hook decoding/folding for `turn_stop`, harden worker private directories and socket ownership, add project-memory resolution/warm-runtime support, and check runtime catalog aliases against `tools.js`.
- Add parity evidence/witness tooling and extensive tests covering confinement, normalization, turn-stop lifecycle, project-memory isolation, and evidence binding.

## Findings

### Blocking

- **`docs/review/dsh-behavioral-parity-remediation-closure.md:1032` — required lint gate fails.** `git diff --check origin/main...004d0fb69066725019176c4c7eafcacd6f2fe4cd` printed `new blank line at EOF` and exited 2. A merge/CI check using the stated lint gate rejects this commit until the trailing blank line is removed. I did not read this avoided-path file; the path and line are the gate's output.

### Suggestion

Nothing found.

### Nitpick

- **`adapters/dsh/index.js:2635` and `adapters/dsh/index.js:3109` — diagnostic drops validated turn-stop provenance.** Both `turn_stop_unattributed` log sites hardcode `gate: null` instead of using `attribution.gate`. With `settings.gates[gate]` explicitly `null` or an unrecognized mode, `modeOf` returns that value, the `originMode !== 'off'` branch runs, and the log reports no origin even though the envelope carried a nonblank validated gate. Runtime fail-closed behavior is unaffected; only the diagnostic is misleading.

## Merge-block sentence

The merge is blocked by the failing `git diff --check` gate on the new blank line at EOF in `docs/review/dsh-behavioral-parity-remediation-closure.md:1032`; I found no reproducible product-code defect that independently blocks it.

## Open questions

- **Three failures in the first full Python run were not reproduced.** Exact command shape: hermetic `env -i`, private scratch `HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG_CONFIG_HOME`, `PYTHONPATH=<worktree>/python/src`, `PACT_PLUGIN_ROOT=<worktree>/vendor/pact-plugin/pact-plugin`, `PYTHONDONTWRITEBYTECODE=1`, `python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests`. Result: **3 failed, 1546 passed, 1 skipped** in 331.38s. Failures:
  - `python/tests/test_claim_matrix.py::test_stale_receipt_or_code_hash_cannot_keep_eligibility`
  - `python/tests/test_claim_matrix.py::test_claimed_current_sidecar_mismatch_is_never_demoted_historical`
  - `python/tests/test_claim_matrix.py::test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`
- After the full run, a read-only fingerprint probe and a targeted rerun of those three tests passed **3/3 in 2.79s** with the same interpreter and hermetic setup. The evidence supports concurrent regeneration of the intentionally uncommitted official outputs changing `source_tree_fingerprint` mid-run, not a stable defect in the diff. I did not run the merge-base comparison for these transient failures, so they are not established as pre-existing; nor are they reproducible as diff-introduced failures.

## Coverage boundary and receipts

**Paths read**
- Product code: `adapters/dsh/lib/tasks.js`, `lib/team.js`, `lib/worker.js` (full diff); `lib/decisions.js`, `lib/tools.js` (diff substantially read); `index.js` selected regions (`1120–1598`, `2500–2655`, `3000–3140`, plus targeted reads); `lib/project-memory-guard.js` most of the new file except noted gaps; `lib/forge_readiness.js`, `lib/events.js`, `lib/tool-catalog.json`, `fixtures/fake_worker.mjs`, `package.json` not examined.
- Python: `contract/directives.py`, `contract/_util.py`, `contract/__init__.py`, `contract/codec.py`, `engine.py`, `runtime/decode.py`, `conformance/catalog.py` (diff/targeted regions); `runtime/worker_identity.py` first ~250 diff lines; `runtime/warm.py`, `runtime/project_memory.py`, `adapters/dsh.py`, `cli.py` not examined in detail.
- Tests inspected only around `python/tests/test_claim_matrix.py` helpers and the reported failures; `adapters/dsh/test/apply_patch_oracle.test.js` and other added tests not line-reviewed. New `tools/parity_evidence/` and `tools/parity_witnesses/` not examined.
- Docs read: none beyond diff inventory; `docs/plans/`, `docs/review/`, `docs/architecture/` deliberately not opened.

**Changed paths whose diff hunks I did not read**
- Not examined for capacity/prioritization: `adapters/dsh/lib/state_paths.js`, `lib/forge_readiness.js`, `lib/events.js`, `lib/tool-catalog.json`, `fixtures/fake_worker.mjs`, `package.json`; Python `runtime/warm.py`, `runtime/project_memory.py`, `adapters/dsh.py`, `cli.py`; remaining `runtime/worker_identity.py` and `lib/project-memory-guard.js` regions (including markdown parser); all changed tests except claim-matrix helper regions; all new evidence/witness tools; public docs (`README.md`, `docs/architecture/abi.md`, `docs/platforms/dsh.md`, `docs/conformance/*`, `docs/plans/*`, `docs/review/*`). Reason: bounded cold-review sampling, or avoided paths for review/plan material.
- Partially read, with remaining hunks not reviewed: `adapters/dsh/index.js`, `lib/decisions.js`, `lib/tools.js`, Python contract/runtime files above.

**Commands and receipts**
- Before every reported command and after each: `HEAD` = `004d0fb69066725019176c4c7eafcacd6f2fe4cd`. Status was 166 modified paths under `docs/review/dsh-parity-remediation-2026-12-17/` plus one untracked file there, with **zero non-docs paths**; status was unchanged before/after each run. I used the worktree, not a target clone, because HEAD matched and the operational facts explicitly anticipated only this review-tree output state.
- Lint: `git diff --check origin/main...004d0fb...` → exit 2, finding above.
- Node from `adapters/dsh`: `/Users/mj/n/bin/node --test test/*.test.js` → exit 0, **543/543 passed**, ~15.2s.
- Python full suite and targeted rerun as described above. No merge-base clone test run, mutation probes, formatters or other commands were necessary. All other probes were read-only.
