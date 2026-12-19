# Final peer review - Round 20 security lane

- Reviewer: `r20-security-reviewer` (pact-security-engineer), independent read-only lane.
- Reviewed source: `a6e11169cac305dede364cd345ed0f851198aac1` (`fix: reject cyclic baseline symlinks and type state-leaf errors`), parent `dff930cd27a2931b0be12a5f16c04b240465f0f9`.
- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`, branch `fix/dsh-parity-remediation-2026-12-16`.
- Frozen evidence baseline recorded in the manifest: source-tree SHA-256 `c6c8af0db40fc4aaf655bd192740ccbf0693dd0c5d11e6d59c14a85488c23113`, 345 tracked files; `sourceTreeDirtyAtRun=true` with exactly the three excluded closure/review untracked paths. HEAD and the parent above were re-checked at the end of the lane, and the tracked tree remained clean.
- Outcome: **no blocking P0/P1/P2 security defect found in the Round-20 changes**. One non-blocking P3 cross-version edge inconsistency is recorded below. The two runtime changes hold under the targeted existing tests and independent adversarial probes, within the point-in-time limits the documentation itself states.

## Confirmed finding

### SEC-R20-01 (P3, low, non-blocking): a cycle at the session-id leaf is mislabelled as a baseline loop on Python 3.12 and is accepted as a textual session path on newer Python

**Location.** `python/src/pact_harness/runtime/project_memory.py:394-402` maps every pinned-reconstruction `RuntimeError` whose text contains `symlink loop` to `ERROR_MISMATCH` with `_BASELINE_LOOP_MESSAGE`. The source is the vendored, unmodified `hooks/shared/pact_context.py:178-229,1839-1877` (`_build_session_path` / `reconstruct_session_dir`).

**Reproduction (hermetic, private temporary directory, no product writes).** Create a project with `.claude/CLAUDE.md`, a state root `<root>/claude`, and the pinned slug directory `<root>/claude/pact-sessions/<project.name>/`. Inside that slug directory create the symlink `sess-r20 -> sess-r20` (a self-loop at the session-id leaf only), then call `resolve_project_memory(plugin_root, {cwd: projectDir, projectDir, sessionId: 'sess-r20', stateRoot: <root>/claude})`. The baseline operand is `<slug dir>/claude-md-baseline.json`; the leaf cycle is not one of its path components.

| Interpreter | Observed result |
|---|---|
| CPython 3.12.7 | `status=error`, `ok=false`, `code=resolver_mismatch`, error/message exactly `cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components`; no `sessionDir` or `baselinePath` in the six-key error payload. |
| CPython 3.13.14 | `status=ok`; `sessionDir` echoes the raw path ending in `/pact-sessions/<project.name>/sess-r20`; `baselinePath` is the canonical `<real state root>/pact-sessions/<project.name>/claude-md-baseline.json`. |
| CPython 3.14.6 | Same success shape as 3.13.14. |

The filesystem tree, including symlink targets and modes, was unchanged on all three versions.

**Mechanism.** On 3.12 the pinned builder calls `candidate.resolve(strict=False)` and that raises `RuntimeError` on the leaf loop. The new adapter catch maps the substring to the baseline-loop message. On 3.13/3.14 the same pin returns the unresolved candidate because it is still under the resolved sessions root; `_confined_baseline_path` then checks only `stateRoot` and `baselinePath`, neither of which traverses the session-id leaf. The comment at lines 397-400 overstates that newer interpreters return a lenient path which `_confined_baseline_path` rejects: that is true for a cycle on a baseline or state-root operand, not for an isolated cycle in the echoed session-id leaf. Round 20 did not introduce the underlying 3.12/newer divergence; it normalised the older version's failure to a baseline-specific typed mismatch, which is inaccurate for this leaf. The pinned vendor tree was not modified and should not be patched for this lane.

**Security impact.** Low and non-blocking. On 3.12 the request fails closed, albeit with a misleading diagnostic. On 3.13/3.14 the accepted `baselinePath` is canonical and confined under the real state root; no file is created, read through the cyclic path, replaced, escaped to or disclosed. `sessionDir` is documented as the pinned resolver's echoed path, and any consumer that later traverses the cyclic leaf gets the operating system's normal loop error. The public docstring at `project_memory.py:450-465` promises refusal for a real cycle in the baseline or `request.stateRoot` itself, not for an isolated session-id leaf, and `docs/platforms/dsh.md:298-319` describes the RuntimeError mapping and scoped baseline/state-root tests without explicitly promising newer-version refusal of the leaf. This is therefore recorded as a P3 diagnostic/cross-version inconsistency outside the stated guarantee, not as a bypass or documentation contradiction of the claimed cases.

**Suggested follow-up (not applied).** Explicitly document this version-dependent session-id-leaf residual (including the inaccurate 3.12 baseline wording), and consider narrowing future reconstruction-error classification so a session-id-leaf loop is either described as such or typed distinctly where the pinned builder permits it.

## JavaScript product change - verified behavior

Changed surface: `adapters/dsh/lib/state_paths.js:561-566`, `:622-627`, `:628-643`, with contract notes at `:540-553`. No confirmed JS defect.

| Probe | Fresh observation |
|---|---|
| Existing directory leaf, normal length (`state/teams/config.json` mode 0700 containing a mode-0640 sentinel; unrelated planted `.tmp-999-1-deadbeef` present) | `writeStateFileAtomic` threw `StatePathError` `STATE_PATH_UNSAFE`, message `pact-dsh: state leaf is not a regular file: <canonical target>`, canonical `path`, no own `cause`. Target dev/ino/mode/size/mtimeNs/ctimeNs, sentinel and planted temp names/fields/content, and directory entries unchanged. `readStateText`, `stateEntryExists`, `removeStateFile` gave the same typed refusal without mutation. |
| Existing directory at 255-byte leaf name (`x` repeated 250 + `.json`) | Same `STATE_PATH_UNSAFE` preflight refusal without cause; target unchanged, no temp created, no replacement. |
| Native platform basis | `fs.renameSync(regularFile, existingDirectory)` on the installed Node v26.13.1/macOS raised a native `Error` with `code=EISDIR`, errno `-21`, syscall `rename`; source remained and destination remained a directory. |
| Directory appears at target after the second check, inside wrapped `fs.renameSync` before delegating to the real rename | One rename call; typed `STATE_PATH_UNSAFE` with exact canonical-target message, canonical `path`, and `cause` instance of `Error` carrying `code=EISDIR` and `syscall=rename`. Sentinel intact; entries were only the replaced-leaf directory and sentinel; owned temp removed. |
| Symlink to an outside victim appears at target after the final check, before real rename | Publication succeeded as a regular leaf with `payload`; target lstat was regular, not a symlink; victim content stayed `original-victim`; parent contained only target; temp removed. Rename replaced the link rather than following it. |
| Existing symlink leaf | Still the distinct `MIRROR_SYMLINKED_COMPONENT` refusal (message prefix `pact-dsh: refusing a symlinked state file: `), no cause; link/victim unchanged across write/read/exists/remove. |
| Injected `fs.renameSync` failures `ENOSPC`, `EACCES`, `EXDEV`, `ENOTDIR` | Same injected error object rethrown (`===` injected, not converted to `StatePathError`); its code preserved, target not published, parent empty after owned temp cleanup. |
| Directory substituted inside wrapped `fs.fsyncSync` after the real fsync and before the second leaf check | One fsync, zero renames; typed `STATE_PATH_UNSAFE`, exact message, target, no cause; directory inode/ctime unchanged from captured bigint lstat; sentinel intact; only target directory remained; owned compact temp removed. |
| Existing FIFO leaf created with `mkfifo` | Typed `STATE_PATH_UNSAFE` preflight refusal, exact message, no cause; FIFO lstat fields unchanged; only leaf in parent; no temp/open block. |

These observations match the documented behavior at `docs/platforms/dsh.md:797-814`: non-regular existing leaves are refused before opening or creating a temp, the second check catches a deterministic post-fsync directory substitution, only the owned temp is cleaned, native `EISDIR` is the sole normalised rename error and retains its cause, and every other rename error keeps object identity. `ensurePrivateDir` retains its pre-existing repair behavior for adapter-owned parent directories; the refused leaf itself was not chmodded, replaced, or populated.

**Residual limits (not findings).** Same-UID replacement between a path check and the next operation is still a point-in-time TOCTOU boundary, as both the code comments and documentation disclose; the `fsync`/`rename` wrappers are deterministic instrumentation at those seams, not a scheduler or multiprocess race proof. Native `EISDIR` was observed only on macOS/Darwin with Node v26.13.1; other errnos were synthetic injected objects, and Linux/Windows native rename errno behavior was not exercised. Best-effort cleanup of the owned temp is existing behavior. No filesystem rollback of a host-side failure is claimed.

## Python product change - verified behavior

Changed surface: `python/src/pact_harness/runtime/project_memory.py:16-27`, `:254-273`, `:310-311`, `:347`, `:394-411`, `:450-465`, against the pinned vendor under `vendor/pact-plugin/pact-plugin/hooks/shared`. No confirmed baseline/state-root confinement defect.

Fresh direct invocations of `resolve_project_memory` and `_confined_baseline_path` on CPython 3.12.7, 3.13.14 and 3.14.6 agreed on all of these asserted cases, with the full scratch tree unchanged after each:

- **Positive controls:** ordinary request returned the canonical baseline under the canonical state root while echoing raw `request.stateRoot`; symlink-alias state root was accepted and canonicalised; contained baseline symlink to an existing physical baseline stayed valid with canonical `baselinePath` different from the raw link and bytes intact.
- **Real baseline loops:** baseline self-loop, multistep baseline cycle, cyclic parent directory under the state root, and cyclic parent reached through a root alias each returned exactly the typed error payload `type=resolve_project_memory`, `status=error`, `ok=false`, `code=resolver_mismatch`, `error==message==_BASELINE_LOOP_MESSAGE`, with no `baselinePath` and no mutation.
- **Real state-root loops:** root self-loop and two-node root cycle returned the same pathless typed mismatch with `_STATE_ROOT_LOOP_MESSAGE` exactly, including when the raw root is a loop rather than an accessible directory; direct `_confined_baseline_path` on a cyclic root also raised the typed mismatch. This confirms rejection precedes the public `isdir` availability gate, not merely a later canonicalization failure.
- **ENOENT/ENOTDIR are not promoted to loops:** a dangling baseline symlink whose target is lexically contained resolved successfully to the canonical absent target (no creation); a dangling baseline link pointing outside was refused with the existing containment diagnostic containing `escapes canonical adapter stateRoot`, exact six-key error shape; a dangling state-root symlink remained `resolver_unavailable` with the existing not-an-accessible-directory message. All left the tree unchanged.
- **Only the P3 leaf case above diverged.** No other unexpected response occurred.

**Residual limits (not findings).** Tests ran on macOS with the three installed CPython versions above, not every Python 3.12+ patch or another OS. `_reject_symlink_loop` deliberately promotes only OS-reported `ELOOP` from strict realpath; permission and other non-loop errors retain prior behavior and were not independently injected here. Checks are metadata-only point-in-time checks, not `openat2`, pinned directory handles, or atomic exclusion from same-privilege concurrent replacement. Other resolver paths were not refactored.

## Commands and tests actually run in this lane

From the frozen worktree, using the installed Node v26.13.1 and CPython builds:

```text
cd adapters/dsh && node --test test/state_confinement.test.js test/state_paths.test.js
  exit 0: tests 20, pass 20, fail 0, skipped 0, duration_ms 318.9915

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<wt>/python/src <pyenv>/versions/3.12.7/bin/python -m pytest -q python/tests/test_project_memory_resolver.py
  exit 0: 24 passed in 9.91s
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<wt>/python/src <pyenv>/versions/3.14.6/bin/python -m pytest -q python/tests/test_project_memory_resolver.py
  exit 0: 24 passed, 1 warning in 5.30s (third-party anyio/pytest_asyncio deprecation)
```

- Node targeted tests include the added Round-20 cases at `adapters/dsh/test/state_confinement.test.js:215` (maximum-length dir leaf), `:262` (normal directory leaf), `:371` (post-fsync substitution), `:438` (final-check substitution/native EISDIR), `:515` (other rename errors unchanged); `state_paths.test.js` supplied five adjacent strict/legacy `ensurePrivateDir` checks. The first isolated `state_confinement.test.js` run also passed 15/15.
- CPython 3.13.14 did not have pytest installed; it was exercised with the direct hermetic Python probe instead. The three-version probe script exited 0 on each version and reported `implementation cpython`.
- Independent Node probe script exited 0 on Node v26.13.1/darwin after restoring the wrapped `fs.renameSync`/`fs.fsyncSync` and `syncBuiltinESMExports` in `finally` and removing its own scratch tree.
- Two initial probe-harness assertion mistakes (raw `/tmp` vs canonical `/private/tmp` target; missing bigint lstat capture for ctimeNs) were corrected before the reported final run; they were probe mistakes, not product failures.
- Probes ran only in a private `/tmp/r20-security-probe.*` scratch directory; scripts, fixtures and restored builtins were removed at the end (`SCRATCH_REMOVED`, path nonexistent). No tracked, evidence, vendor, frozen or live state was modified. A final `git status --porcelain=v1` showed only the three expected excluded untracked closure/review paths.

## Documentation and evidence cross-check

- Read the actual `git diff HEAD^..HEAD` product changes, the corresponding test source, the public resolver docstring and `docs/platforms/dsh.md:298-319` (resolver) and `:797-814` (atomic publication). The stated positive controls, typed refusals, exact diagnostics, cleanup, cause preservation, unchanged other-error behavior and limits were reproduced above. The P3 leaf case is outside the docs' explicitly tested/claimed loop set; no broader docs contradiction was confirmed.
- Official evidence read under `docs/review/dsh-parity-remediation-2026-12-17/evidence`: manifest baseline head `a6e11169...`, source fingerprint above, 345 files; `audit.json` records pass/audit_pass, zero schema errors, zero warnings, 75 receipts audited (74 match, 1 divergence; 68 owned, 7 additive), archive verification of 41 objects with read-only modes and matching names/hashes; dispositions record four findings all `closed_verified_not_a_defect`, zero verdict changes and zero existing-test-result dependencies. These are the recorded audit outcomes and bound frozen baseline, not a claim that this security lane independently regenerated all receipts or reran the entire repository suite.
- This lane wrote only this explicitly excluded review report. It did not audit or author the closure report, commit, push, or edit product code.

## Verdict

**PASS for the security review scope, with one non-blocking P3 residual (SEC-R20-01).** No P0/P1/P2 finding was confirmed in either product change. The correct security direction is retained: loops on state-root/baseline operands fail closed with typed refusal and no mutation; aliases and contained valid targets still work; non-regular leaf publication fails closed without opening, chmodding or replacing the existing directory, preserves native `EISDIR` as cause, does not follow a symlink swapped into the rename destination, and leaves unrelated errors unchanged. The remaining same-UID point-in-time and native-platform coverage limits are explicitly documented and should stay disclosed.
