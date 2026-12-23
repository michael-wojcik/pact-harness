# Round-20 independent peer review — runtime and product-hardening lane

**Reviewer:** `r20-runtime-reviewer` (read-only peer reviewer)  
**Date:** 2026-12-18 (America/New_York)  
**Task:** task-234, team `session-db331ca4`  
**Frozen tracked HEAD:** `a6e11169cac305dede364cd345ed0f851198aac1`  
**Parent:** `dff930cd27a2931b0be12a5f16c04b240465f0f9`  
**Canonical source fingerprint:** `c6c8af0db40fc4aaf655bd192740ccbf0693dd0c5d11e6d59c14a85488c23113` / 345 files  
**Worktree / branch:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` / `fix/dsh-parity-remediation-2026-12-16`

## Verdict

**READY — no confirmed findings (P0–P3) in the assigned Round-20 runtime/product-hardening scope.** Both landed product corrections behave as claimed in source, targeted repository tests, and fresh independent scratch probes. This verdict does not certify final closure or replace the lead's synthesis and disposition.

## Findings

**None confirmed.** Reviewing the actual `dff930c..a6e1116` diff shows two changed product files: `adapters/dsh/lib/state_paths.js` (+33) and `python/src/pact_harness/runtime/project_memory.py` (+67), plus tests/docs/matrices (13 files total). The task brief mentions changed `tools.js`; tracked `tools.js` is **not** in this diff, so no `tools.js` delta was attributed to Round 20.

## Source and evidence binding checked

- Tracked worktree clean (`git status --porcelain --untracked-files=no` empty); untracked non-ignored content is only the excluded review/evidence tree and two closure mirrors. Independent stdlib reimplementation of the receipts fingerprint matched `c6c8af0d…113 / 345 files`; after all probes the owning `source_tree_fingerprint` helper still returned the same values.
- SHA-256 checked independently:
  - `evidence/provenance/ext-evidence.json` = `95c0f2ba5c434edd55892df0534bf429f092a39adc237c7716b80cd0fa513266` (generation-time historical external-evidence provenance, not the current R20 binding).
  - `evidence/manifest.json` = `6abe4f98fa07b88f26e6ec9e01240962ee925a646cf387d1453f72ad98474041` (schema 2; baseline HEAD `a6e1116…`; 68 owned receipts = 63 fresh-equivalent + 5 fresh L8; source-tree file list matches the independently enumerated tree).
  - `evidence/audit.json` = `3ab9d7aa0d62378e4a57cca4328838863e11317029245c5cb574b57713f0b9dc` (`pass: true`, `schema_errors: 0`, `errors: []`, `warningCount: 0`, 75 receipts audited = 68 owned + 7 additive boundary).
  - `evidence/dispositions.json` = `86f82a4a3e1a30d06056fd90fd9d42d4056932cc03102294e181d04ddf757ecd` (four frozen findings closed `closed_verified_not_a_defect`; verdict changes 0).
- Reviewed the changed implementation, tests and claims in `README.md:496-522`, `docs/platforms/dsh.md:298-318,794-813`, and `docs/plans/dsh-behavioral-parity-remediation.md` Revision 23 §32 (line 1092). The documented point-in-time/no-handle-pin limits and synthetic-errno/EISDIR scope match the implementation and what I could directly observe.

## Behavior verified

### `adapters/dsh/lib/state_paths.js` — confined atomic publication

- Preflight (`561-566`) checks symlink first, then `existing.isFile()`; an existing directory/FIFO/socket now raises typed `StatePathError STATE_PATH_UNSAFE` with `path` equal to the canonical target and message `pact-dsh: state leaf is not a regular file: <target>` before any temporary name is opened. The post-fsync/post-close check (`622-627`) applies the same regular-file requirement.
- Rename wrapper (`628-642`) maps only an error whose `.code === 'EISDIR'` to that same typed error, retains the original native `Error` object as `.cause`, and rethrows every other error unchanged. `finally` (`646-653`) closes any fd still owned and unlinks only a temporary this call created.
- `ensurePrivateDir` (`349-432`) retains its existing behavior of normalizing the containing adapter-owned directory to `0700` before the leaf preflight; the refused leaf itself is not chmodded or replaced.

### `python/src/pact_harness/runtime/project_memory.py` — pinned-baseline symlink loops

- `_reject_symlink_loop` (`254-273`) runs `os.path.realpath(path, strict=True)`, maps only `OSError.errno == errno.ELOOP` to `ResolverError(ERROR_MISMATCH, …)`, and leaves non-ELOOP outcomes to existing resolution/containment logic.
- `_confined_baseline_path` (`276-329`) performs lexical strict-descendant containment, strict probes on state root then baseline, lenient canonical resolution with typed failure mapping, and canonical strict-descendant containment. `_resolve_with_pinned` (`347-349`) probes the state root before its public `isdir` gate; (`394-416`) maps the Python 3.12 pinned session-path builder's loop `RuntimeError` to the baseline loop message and then confines the derived baseline.
- `resolve_project_memory` (`450-472`) emits the stable six-key error payload on typed failures without `baselinePath`; successful responses preserve raw request `stateRoot`, raw pinned `sessionDir`, and canonical `baselinePath`.

## Independent checks actually run

All scratch fixtures were created under private `/tmp/pact-r20-*` directories and removed afterward; scratch probe scripts were removed too. Product/evidence files were not edited. Node was `v26.13.1`.

1. **Targeted repository tests (passed).**
   - `node --test adapters/dsh/test/{state_confinement,state_paths,tasks,team_confinement,forge_readiness}.test.js`: **75 passed, 0 failed**.
   - `PYTHONPATH=<worktree>/python/src PYTHONDONTWRITEBYTECODE=1 <python> -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py`: **24 passed** on Python **3.12.7** and **24 passed** on **3.14.6** (one unrelated pytest warning on 3.14.6). Python **3.13.14** has no pytest installed, so it was exercised directly by probe 3 below.
2. **Fresh Node probe — 10 independent groups, all assertions passed.**
   - Absent leaf normal publication: returned canonical target, content read back, temp/parent dir `0600`/`0700`, no residual temp. Existing regular leaf replacement: new inode, content updated, mode restored `0600`, no temp.
   - Existing directory leaf at normal leaf and max-length leaf (`250×'c'+'.json'`, 255 chars): preflight typed `STATE_PATH_UNSAFE`, canonical `path`, exact message, `cause === undefined`; directory inode/mtime/mode and sentinel intact; only the leaf directory remains. `readStateText`, `stateEntryExists`, `removeStateFile` also raised the same typed refusal without mutation.
   - Real FIFO (`mkfifo`, mode `0640`) and real UNIX socket leaf: typed refusal, inode/type/mode intact, no temp, no block/hang.
   - Symlink leaf retained its separate `MIRROR_SYMLINKED_COMPONENT` refusal; outside target untouched.
   - Deterministic directory substitution immediately after real `fsyncSync` (instrumented seam + `syncBuiltinESMExports`): fsync calls=1, rename calls=0; second check threw typed `STATE_PATH_UNSAFE` with no cause; target dir/sentinel intact; only leaf directory remains (owned temp cleaned).
   - Deterministic directory substitution inside instrumented `renameSync` before delegating to the real built-in rename: observed real native `Error:EISDIR` with `syscall: 'rename'`; returned `StatePathError` had exact code/message/canonical path, `cause` identity equal to that native error; target dir/sentinel intact; only leaf directory remains (owned compact temp cleaned).
   - Injected rename errors with codes `ENOSPC, EACCES, EPERM, EXDEV, EBUSY, ENOTDIR, ENOTEMPTY, ELOOP, ENOENT, EIO`: each escaped as the identical injected error object (not `StatePathError`), target absent, parent directory empty.
   - Explicit legacy temp suffix with a directory leaf still refused at preflight with only `[leaf]` present.
3. **Fresh Python probe — 15 checks per interpreter, all passed on Python 3.12.7, 3.13.14, and 3.14.6 (45 scenario checks).** Each used metadata+content fixture snapshots (including mode/inode/mtime_ns) and asserted no fixture mutation for refusals.
   - Absent baseline and valid baseline symlink to an existing in-state physical file: `status: ok`, canonical physical `baselinePath`, raw `sessionDir`, tree unchanged, target file bytes unchanged.
   - Valid symlinked `stateRoot` alias with valid baseline symlink: canonical real `baselinePath`, pinned raw alias `sessionDir`, raw alias echo in `request.stateRoot`, tree unchanged.
   - Dangling baseline symlink (`not-yet.json`) preserves prior resolver behavior: `status: ok` with resolved missing target under state root, no creation, tree unchanged. A three-link valid in-state symlink chain also resolved to its canonical physical target with no mutation.
   - Baseline leaf self-loop, three-node baseline cycle, cyclic `pact-sessions` parent, cyclic project-slug parent, and the same parent cycle reached through a symlinked state-root alias: direct helper raised `ResolverError resolver_mismatch`; public RPC returned exactly the six keys `{type,status,ok,code,error,message}` with `ok:false`, exact baseline loop message, no `baselinePath`, and unchanged fixture tree.
   - Cyclic state root (self, two-node, cyclic parent component): direct helper/public RPC returned typed `resolver_mismatch` with exact state-root loop message, exact six-key error, no `baselinePath`, unchanged tree.
   - Resolved escape (baseline symlink to outside file) and direct lexical escape were refused as `resolver_mismatch` with no mutation.

## Non-blocking observations and residual uncertainty

- **Parent-directory chmod side effect (expected retained behavior).** In the normal directory-leaf probe the containing `t1` directory moved `0750 → 0700`, because existing `ensurePrivateDir` normalizes adapter-owned containing directories before the leaf check. The non-regular **leaf** itself remained `0750` with unchanged inode/mtime, and its sentinel remained `0640`. Round-20 wording “without chmod” is accurate for the refused leaf; it should not be read as promising zero mode changes to containing adapter-owned directories.
- **Scope of loop classification.** The implementation keys on OS `ELOOP`, which also covers exceeding the kernel symlink traversal limit, and it is point-in-time metadata checking without directory-handle pinning. The docs already disclose no atomic race exclusion; my deterministic fsync/rename seam probes are not scheduler or multiprocess race proofs.
- **Platform coverage.** All probes ran on this macOS host. Python version coverage was 3.12.7/3.13.14/3.14.6; other patch releases and Linux/other kernels were not executed. Native rename `EISDIR` was directly observed here only through deterministic seam instrumentation as the docs disclose; non-EISDIR rename failures other than native EISDIR were injected error objects, not induced kernel failures.
- I ran the targeted suites/resolver probes above, not the entire repository test matrix; full-suite and final-closure verification remain with their assigned owners.

**Review boundary:** this file is the only artifact written by this lane. It is excluded from the source fingerprint; no tracked, vendor, frozen-evidence, closure, or commit change was made.
