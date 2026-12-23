## What the diff claims to do

Read from the diff and the touched code, comments, and tests at `dff930cd27a2931b0be12a5f16c04b240465f0f9`, the change claims to close a DSH/PACT parity remediation:

- Bring the DSH adapter into parity with the pinned PACT hook contract, including lifecycle steering, envelope validation, fail-closed guards, and retirement of merge approval tokens only by a real successful foreground result.
- Confine adapter state to private, validated directories; reject symlinks, foreign-owned files, and unsafe names; publish private state atomically.
- Guard project-memory ownership during session start: preserve a live or ambiguous foreign owner's block while running the upstream hook under lock, then restore and verify it.
- Normalize installed DSH tool names, arguments, and result DTOs into the canonical shapes expected by pinned hooks, including collision-safe `AskUserQuestion` projections and composite-write refusals.
- Add evidence, receipt, boundary, closure-verification, conformance documentation, and tests claiming to witness those properties.

## Findings

### Blocking

None found.

### Suggestion

None confirmed.

### Nitpick

**P3 — Writing over an existing directory returns a raw `EISDIR` instead of the typed state-path refusal.**

In [state_paths.js:553–558](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/state_paths.js#L553-L558>) and its race recheck at [state_paths.js:614–620](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/state_paths.js#L614-L620>), the existing-leaf checks explicitly allow `isDirectory()` alongside regular files. `renameSync` at line 620 then attempts to rename the temporary file over that directory.

Concrete scenario: `stateRoot/teams/t1/config.json` already exists as a directory. Calling `writeStateFileAtomic(root, ['teams', 't1', 'config.json'], 'x')` throws an ordinary `Error` with `code: 'EISDIR'`, not a `StatePathError`. I reproduced this in the target-commit clone: `instanceof StatePathError` was `false`, and the temporary file was cleaned up. By contrast, both `readStateFile` and `removeStateFile` on that same path threw `StatePathError` with `STATE_PATH_UNSAFE`. Callers classifying refusals through the typed error or `isStatePathRefusal` will misclassify this write failure.

This is fail-closed: there is no overwrite, data loss, or symlink following. Suggested fix: reject directories with `STATE_PATH_UNSAFE` during both existing-leaf checks rather than admitting them to `renameSync`.

## Merge-block sentence

Nothing I observed would block a merge; the single P3 finding concerns error typing only and is non-blocking.

## Open questions

No open questions.

## Coverage boundary and receipt

**Artifact and read-only status.** Diff computed from `origin/main...dff930cd27a2931b0be12a5f16c04b240465f0f9` in the assigned worktree. No worktree files were edited, staged, committed, or checked out. The only probe wrote exclusively beneath `/private/tmp/pact-review-db331ca4/r19/tmp` and removed its scratch directory. Prohibited author-account material was not consulted; paths under `docs/architecture/`, `docs/plans/`, and `docs/review/` were avoided.

**Paths read.** Full or substantially complete source inspection:

- [adapters/dsh/index.js](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/index.js>), including `guardedLeadSessionStart`, hook dispatch, tool normalization plumbing, and lifecycle handling
- [adapters/dsh/lib/state_paths.js](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/state_paths.js>), entire file
- [adapters/dsh/lib/tools.js](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tools.js>), patch inspection, argument normalization, task-result projection, foreground shell admission, and `AskUserQuestion` mapping
- [adapters/dsh/lib/project-memory-guard.js](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/project-memory-guard.js>), parsing, ownership verification, locking, pinned-state port, and merge logic
- [python/src/contract/directives.py](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/contract/directives.py>), directive and envelope validation

Partial inspection: `adapters/dsh/lib/tasks.js` (confined state calls), `team.js` (confinement and layout), `worker.js` (private socket preparation/request), `forge_readiness.js` diff, `events.js` diff, `decisions.js` validator, and selected pinned vendor hook functions used as oracles. Targeted test sections were read in `tool_normalization.test.js`, `project_memory_guard.test.js`, `project_memory_integration.test.js`, and `apply_patch_oracle.test.js`; the pinned `merge_guard_post.main`/`merge_guard_pre.main` calls in the normalization tests are real Python hook invocations, not replicas. No confirmed defect was traced to a replica-only test.

**Not hunk-reviewed.** I prioritized production paths capable of concrete state, security, or hook-contract failures; the following were not individually reviewed line by line because they are supporting evidence tooling, fixtures, tests, or documentation whose correctness was checked only indirectly, or not needed for a concrete candidate:

- Build/support: `README.md`, `package.json`, `adapters/dsh/fixtures/fake_worker.mjs`, `lib/tool-catalog.json`.
- Other Python production modules: `python/src/adapters/dsh.py`, `cli.py`, `conformance/catalog.py`, `contract/__init__.py`, `contract/codec.py`, `engine.py`, `runtime/decode.py`, `runtime/project_memory.py`, `runtime/warm.py`, `runtime/worker_identity.py`.
- Evidence and witness tooling: `tools/parity_evidence/{__init__,archive,boundaries,cli,dispositions,frozen_fixture,probe_fork,receipts,verify_closure}.py`, `tools/parity_evidence/host_contract_probe.mjs`, and `tools/parity_witnesses/{__init__.py,runtime_witness_driver.mjs,runtime_witness_runner.py}`. For `receipts.py`, only the embedded runner boundary was inspected enough to establish that the later top-level helper definitions are intentional, not accidental duplication.
- Remaining adapter test hunks: `catalog_alias`, `event_coverage`, `forge_readiness`, `harvest_root`, `lifecycle`, `pre_advisories`, `state_confinement`, `state_paths`, `tasks`, `team_confinement`, `tool_catalog`, `turn_stop`, `turn_stopping`, `wire`, `worker`, `worker_private_state`, and `worker_socket_path` test files, plus unreviewed sections of the four partially inspected test files above.
- `python/tests/**` changed test modules, fixtures, and frozen archives.
- Documentation and conformance metadata: `docs/latency.md`, `docs/platforms/dsh.md`, `docs/platforms/unsupported.md`, `docs/roadmap.md`, `docs/conformance/{claim-matrix.json,gate-matrix.json,witness-bindings.json}`. `docs/architecture/abi.md` was not read because `docs/architecture/` is an avoided path.

**Commands run and receipts.** Final suites ran in a clone of the worktree's local repository at `/private/tmp/pact-review-db331ca4/r19/clone-dff930c`, checked out at the target commit with its remote removed, because the worktree was not the clean target tree. The clone's empty vendored submodule was populated from the worktree's pinned vendor repository at `edfea49920a29789717c31c856e79e591fe76ab4`, also with its origin removed.

| Run in clone | Observed result |
|---|---|
| Hermetic `node --test adapters/dsh/test/*.test.js` using the supplied environment | **Exit 0**; 513 tests: 513 passed, 0 failed, 0 skipped, 0 todo; 23.757 s |
| Hermetic `python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests` using the supplied environment | **Exit 1**; 1,509 passed, 7 failed, 1 skipped; 498.73 s |

For both reported runs, `git rev-parse HEAD` before and after printed `dff930cd27a2931b0be12a5f16c04b240465f0f9`, and `git status --porcelain --untracked-files=all` was empty before and after. Earlier Node attempts affected by the initially unpopulated submodule or an overlong `TMPDIR` were setup errors and are not reported as results or findings.

The seven Python failures were in `test_claim_matrix.py` (`test_final_sidecar_rev15_metadata_is_accepted_in_memory_with_strict_bindings`, `test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`, `test_stale_receipt_or_code_hash_cannot_keep_eligibility`, `test_d1_tool_fail_honest_limit_matches_the_actual_frame_and_frozen_verdict`) and `test_gate_matrix.py` (`test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts`, `test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt`, `test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope`). They traced to absent untracked `docs/review/` receipts or analysis artifacts in the clean clone; per the supplied facts, an untracked `docs/` directory is not a finding about the diff.

**Commands not run.** No lint gate is configured, so none was run. I ran no network commands, no live installed-DSH UI or interactive-host exercise, no commit/push/merge operations, and no mutation probes beyond the single typed-error probe above.