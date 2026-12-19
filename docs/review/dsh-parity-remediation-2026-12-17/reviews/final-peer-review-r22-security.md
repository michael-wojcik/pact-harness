# Round-22 warm peer security review (verify-only)

- Reviewer lane: `r21-security-reviewer` / `pact-security-engineer` (warm verify-only security reviewer).
- Date: 2026-12-18 (America/New_York).
- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- Branch: `fix/dsh-parity-remediation-2026-12-16`.
- Frozen tracked target inspected: `b813470bff8c8064d83efb4ec5cd2b125d69a15c` (`git rev-parse HEAD`); tracked status `git status --short --untracked-files=no` was empty before and after the probes. Round-21 `4fc201d9` is historical, not the subject of this verdict.

## Verdict

- **READY for the assigned Round-22 security verification scope.**
- **Prior finding SEC-R21-01: RESOLVED.** The JavaScript adapter-owned path now refuses an existing foreign non-root state-root ancestor before creating or repairing any state directory, while preserving current-UID creation beneath a root-owned platform prefix.
- **New confirmed security defects: none.** P0: 0; P1: 0; P2: 0; P3: 0.
- This is a targeted verify-only review of the R21 ownership gap and the R22 changes around it. It is not a fresh full review, a full-suite result, or an independent re-audit of the official evidence archive. This report is excluded review output, not official evidence or merge authorization.

## SEC-R21-01: code and documentation verification

The Round-21 finding was that JavaScript accepted a missing canonical state root under an existing foreign-owned, non-root ancestor and created/repair-checked directories beneath it, whereas Python refused the foreign intermediate. R22 closes that discrepancy on the inspected paths.

### JavaScript

- `adapters/dsh/lib/state_paths.js:156-158`: `sameUidOrRoot` admits only UID 0 or the current `process.getuid()` result (with the existing no-`getuid` fallback).
- `adapters/dsh/lib/state_paths.js:212-234`: both nearest-existing-ancestor branches of `resolveStateRoot` inspect the canonical target and throw typed `STATE_PATH_UNSAFE` when it is not owned by the current user or root. This applies to a symlinked platform ancestor (line 217) and a plain existing directory ancestor (line 233).
- `adapters/dsh/lib/state_paths.js:242-254`: a missing tail is joined only after that ancestor check; line 248 returns the still-missing canonical path, while a present final target must be a non-symlink directory owned by this UID (line 253).
- `adapters/dsh/lib/state_paths.js:358-395`: `ensurePrivateDir` obtains that canonical root, walks existing canonical components, and refuses symlinks, non-directories, and at line 394 any component not owned by this user or root, before reaching a create/chmod branch. The final existing canonical root remains current-UID only at line 400. Strict existing-root validation checks exact `0700` without chmod at lines 402-407; the final private directory follows the same no-repair rule at lines 429-433.
- `adapters/dsh/lib/state_paths.js:324-355`: newly created directories, including the `EEXIST` race re-check, require the current UID (not the broader ancestor allowance) at lines 336, 344, and 354. They are created/verified `0700`; pre-existing strict targets return through the exact-mode check without chmod.
- `adapters/dsh/lib/worker.js:103-137`: the adapter-owned caller checks the raw derived shape, calls `resolveStateRoot`, refuses the filesystem root, calls `ensurePrivateDir(canonicalRoot, ['pact-harness'], {mode: 0o700, strictExisting: true})`, and checks canonical/raw-parent agreement. No alternate create or repair path bypassing these checks was found in the changed scope.

### Python parity

- `python/src/pact_harness/runtime/worker_identity.py:461-505`: `_canonical_adapter_root` resolves and `lstat`s the existing physical target. It refuses the filesystem anchor at lines 496-497. If the root is missing, the nearest existing physical ancestor must have UID equal to `geteuid()` or 0 at lines 498-501; an existing root must be owned by the effective UID at lines 502-503. The typed refusal occurs before directory creation.
- `python/src/pact_harness/runtime/worker_identity.py:217-224`: `ensure_private_dir` refuses an existing non-root intermediate whose UID is not the effective UID (`directory is owned by another user`), while root-owned system ancestors are traversed read-only. Final ownership is required at lines 251-254; strict existing final validation does not chmod.
- `python/src/pact_harness/runtime/worker_identity.py:538-551`: `ensure_adapter_socket_parent` combines the canonical-root check with `ensure_private_dir(expected_parent, strict_existing=True)`. Both return/refuse through the typed error path.

### Documentation and overclaim check

- `docs/platforms/dsh.md:1365-1387` accurately describes the R22 rules: current-UID-or-root ancestors, current-UID final root and newly created `0700` directories, foreign refusal before creation/repair, root-owned platform-prefix support, root-owned existing final-root refusal, Python parity, and strict no-chmod behavior. Lines 1386-1387 expressly limit the guarantee to point-in-time cooperating same-UID pathname checks and disclaim inode/directory-handle identity, openat2 atomicity, privilege separation, and TOCTOU immunity.
- `adapters/dsh/lib/worker.js:80-100` describes the same strict adapter-owned contract and its point-in-time limit. The retained legacy-helper behavior at `docs/platforms/dsh.md:1337-1363` is expressly scoped to unopted callers and names the same-UID/cross-UID residual. I found no security guarantee stated more broadly than the measured behavior in the reviewed R22 text.

## Independent reproduction (fresh probes)

Runtime: macOS `darwin`, host user UID 501, Node `v26.13.1`, CPython `3.12.7`, `3.13.14`, and `3.14.6` from separate pyenv interpreters. Probes ran outside the worktree from `/private/tmp/pact-review-db331ca4/r22/security`; no tracked/source/evidence/receipt/closure file was modified. Transient directories and symlinks were removed in `finally` blocks, with final cleanup checked separately. Raw probe/log paths cited below are capture-time scratch references: the private scratch lane is removed before handoff, so the durable record is the measured evidence in this report.

**Ownership injection and its limit.** This is a single-user host, so an unprivileged process cannot create a real directory owned by a second UID or run the native helpers as a second kernel credential. Foreign ownership was therefore presented through a scoped, restored test seam: JavaScript wrapped `fs.lstatSync` through `syncBuiltinESMExports` and returned `st_uid = 1501` only for the named lexical/canonical fixture paths; Python replaced `worker_identity.os.lstat` with a view that changes only `st_uid` to 1501 for the named targets, leaving real filesystem operations, real UIDs, and real mode/ctime/inode observations in place. The seams were restored after each case. This measures whether the production validation logic accepts a foreign-owner stat before mutation; it is not a claim of a real cross-UID kernel run. Root-owned aliases and prefixes were additionally exercised with the host's actual `/tmp` symlink owned by UID 0.

### JavaScript probes and measured results

Raw result: `/private/tmp/pact-review-db331ca4/r22/security/probe-r22.js.json`. All assertions held; every refusal below was a typed `StatePathError` with `code === "STATE_PATH_UNSAFE"`.

| ID | Scenario | Measured result |
|---|---|---|
| J1 | Missing new state root beneath its nearest existing ancestor presented as foreign UID 1501; call `preparePrivateSocketPath(..., {adapterOwned:true})` | Refused: `pact-dsh: state root ancestor is not owned by this user or root: <fixture>`. Two foreign stat presentations were observed; ancestor inode/ctime/mode unchanged; root absent. |
| J2 | Existing current-UID `0700` root with missing `pact-harness`, under a canonical ancestor presented as foreign | Refused: `pact-dsh: existing state path ancestor is not owned by this user or root: <fixture>`. Ancestor and root unchanged; `pact-harness` absent. |
| J3 | Legacy-repair call `ensurePrivateDir(root0755, ['pact-harness'], {strictExisting:false})` under a foreign-presented ancestor | Still refused with the existing-ancestor error. Root stayed mode `0755` with unchanged inode/ctime; parent absent; no repair or creation through the ancestor. |
| J4 | Existing final root presented as foreign UID 1501 | Refused: `pact-dsh: state root is not owned by this user: <root>`; root unchanged. |
| J5 | Actual root-owned `/private/tmp` used as an existing final root | Refused with the same ownership error citing `/private/tmp`; real owners UID 0 versus 501 confirmed; `/private/tmp/pact-harness` absent and unchanged. |
| J6 | Positive platform-prefix case: unique missing root under actual root-owned `/tmp` symlink (UID 0) to `/private/tmp` | Accepted; returned raw socket spelling `/tmp/pact-r22-sec-85076-ef655971/pact-harness/dsh-85076-1.sock`. Initially absent root and its `pact-harness` parent were created as exact `0700`, UID 501; parent empty; `/tmp` symlink remained. Fixture removed. |
| J7 | Positive operator alias: own symlink to an own private physical root | Accepted; returned raw lexical socket; canonical physical parent `0700`, UID 501; alias intact; fixture removed. |
| J8 | Own symlink alias to an own target with a still-missing suffix, with the target's ownership stat presented foreign | Refused: `pact-dsh: state root ancestor is not owned by this user or root: <target>`. One foreign presentation; target and base unchanged; missing root not created. |
| J9 | Current-user symlink alias pointing at existing root-owned `/private/tmp` | Refused: `pact-dsh: state root is not owned by this user: /private/tmp`; forbidden derived parent absent/unchanged. |
| J10 | Existing broad `pact-harness` parent `0777` with stale identity record `0644` | Refused: `existing directory is not private (mode 0777, expected 0700); refusing to chmod it; choose or create a private directory with mode 0700: <parent>`. Parent stayed `0777`; record stayed `0644` with unchanged inode/ctime/content; it was the only entry. |

### Python probes and measured results

Raw results: `/private/tmp/pact-review-db331ca4/r22/security/probe-r22.py-{3.12.7,3.13.14,3.14.6}.json`. Each interpreter ran independently and exited 0 with identical classifications and assertions. Every refusal below was a typed `PrivateDirError` from `ensure_adapter_socket_parent` (or the underlying public helper for the broad-parent case).

| ID | Scenario | Measured result (all three CPython versions) |
|---|---|---|
| P1 | Missing new root beneath nearest own-UID ancestor, effective UID simulated as 1501 | Refused before creation: `state-root ancestor is not owned by the current user or root`; canonical ancestor unchanged; root absent. |
| P2 | Existing own `0700` root with missing parent, canonical ancestor presented as foreign UID 1501 | Refused with `directory is owned by another user` from the intermediate-directory guard. One foreign presentation; base/root unchanged; parent absent. |
| P3a | Existing own final root inspected with simulated effective UID 1501 | Refused: `existing adapter state root is not owned by the current user`; unchanged. |
| P3b / P3c | Actual root-owned `/private/tmp` as existing final root, directly and through actual `/tmp` alias | Both refused with the existing-root ownership error citing physical `/private/tmp`; real root owner 0 versus effective UID 501; forbidden derived parent absent/unchanged. |
| P4 | Positive actual root-owned `/private/tmp` prefix through `/tmp` alias, unique missing root | Accepted; canonical result `<physical unique root>/pact-harness`. Both root and parent created exact `0700`, UID 501; parent empty; platform alias UID 0 remained. Fixtures cleaned for every version. |
| P5 | Positive own symlinked physical root alias | Accepted; returned canonical `physical/pact-harness`, mode `0700`, UID 501; alias intact. |
| P6 | Own symlink alias to existing root-owned `/private/tmp` | Refused typed existing-root ownership error; base and forbidden parent unchanged/absent. |
| P7 | Own alias to own physical target with missing suffix; target stat presented foreign UID 1501 | Refused: `state-root ancestor is not owned by the current user or root`; one foreign presentation; base and target unchanged; missing root absent. |
| P8 | Existing broad `pact-harness` `0777` containing stale `0644` identity record | Refused: `existing directory is not private (mode 0777, expected 0700); refusing to chmod it; choose or create a private directory with mode 0700`. Mode/inode/ctime snapshots unchanged; old record mode/content preserved. |
| P9 | Filesystem-root anchor `/` with derived socket `/pact-harness/<leaf>` | Refused typed: `refusing the filesystem root as an adapter state root`; no `/pact-harness` created and `/private/tmp/pact-harness` remained absent. |

J3/P8 and the unchanged-object snapshots also check that R22 did not widen the legacy repair path into foreign-ancestor or broad-existing-directory mutation. J5/J6 and P3/P4 verify the intended boundary: a missing own directory may be created beneath a real root-owned platform prefix, but a root-owned existing final root is not adopted.

## Landed tests rerun (targeted only)

- From the worktree: `TMPDIR=<lane>/tmp node --test --test-reporter=spec adapters/dsh/test/state_paths.test.js` — **exit 0, 7 tests passed, 0 failed/skipped/cancelled**. Includes `adapters/dsh/test/state_paths.test.js:165` `r22_foreign_existing_ancestors_are_refused_before_creating_state_or_private_dirs` and `:243` `r22_current_uid_creation_beneath_root_owned_platform_prefix_stays_supported`. Log: `/private/tmp/pact-review-db331ca4/r22/security/owned-state-paths-tests.log`.
- From the worktree with `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=<worktree>/python/src`: `pytest -p no:cacheprovider -q python/tests/test_worker_private_state.py -k r22` — CPython 3.12.7: **exit 0, 11 passed, 12 deselected**; CPython 3.14.6: **exit 0, 11 passed, 12 deselected**, with one unrelated third-party pytest-asyncio deprecation warning. This selection includes the R22 private-parent, broad/foreign refusal, identity-write revalidation, and warm-serve validation tests at `python/tests/test_worker_private_state.py:613-970` (for example the foreign/root-owned case at `:663`). Logs: `<lane>/owned-worker-private-r22-{3.12.7,3.14.6}.log`.
- CPython 3.13.14 was exercised by direct independent probes, not pytest (pytest is not installed for that interpreter).

## Residual risks and limits

- No P0-P3 finding was confirmed in the assigned scope. The ownership gap is resolved on every missing-root and existing-root branch exercised above, including the non-strict helper path; no bypass through symlink alias, root-owned final root, or bug-shaped leaf was found.
- The R22 source comments and platform documentation expressly retain the same-UID point-in-time TOCTOU residual: these are pathname checks, not privileged separation or atomic inode-handle confinement. Those limits are disclosed and are not a regression introduced by R22.
- Not performed in this lane: full Node/Python suites, an actual second-UID OS process run, a fresh audit of R21 resolver/lifecycle behavior, or independent re-hashing of the final evidence archive. The verdict relies on live source inspection, direct focused probes on the frozen HEAD, and the targeted landed tests above.
