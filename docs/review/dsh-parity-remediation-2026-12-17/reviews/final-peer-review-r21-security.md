# Final peer review - Round 21 security lane

- Reviewer: `r21-security-reviewer` (pact-security-engineer), independent read-only lane.
- Reviewed source: `4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d` (`fix: close R21 worker alias and resolver loop gaps`), parent `a6e1116` (Round 20).
- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`, branch `fix/dsh-parity-remediation-2026-12-16`.
- Frozen lane assignment: tracked HEAD above, fingerprint `bca79c29934db379c05a929cac2e6cc7b2aed3bcf3160b2c68a3ee5e83bb4c6a`. The lane assignment also records that the official R21 aggregate is accepted; this security lane did not regenerate that aggregate.
- Scope: read-only adversarial review of the cumulative `origin/main...HEAD` remediation, concentrating on Round 21 adapter-hidden alias state roots, Python/JS ownership boundaries, symlink/loop handling, fail-closed error paths and removal of numeric process-group termination. No product, tracked, evidence, sidecar, closure or commit writes were made.
- Outcome: **no confirmed blocking P0/P1/P2 security defect in Round 21**. One low-severity, non-blocking P3 defense-in-depth/parity gap is recorded below in JavaScript adapter-owned ancestor ownership validation. The tested positive alias paths, strict existing-directory refusals, resolver loop refusals and direct-child termination behavior hold within the documented point-in-time limits.

## Confirmed finding

### SEC-R21-01 (P3, low, non-blocking): an adapter-owned missing state root is created beneath an existing foreign-owned non-root ancestor without rejecting that ancestor

**Location.** `adapters/dsh/lib/state_paths.js:169-246` (`resolveStateRoot`), especially `:218-225` where an existing plain directory is checked only for directory type and `:239` where an absent canonical root is returned for later creation; `:349-432` (`ensurePrivateDir`), especially `:366-385` where existing canonical ancestors are checked only for symlink/non-directory shape and do not pass through the ownership check applied to the final root at `:387-390`. The Round-21 adapter-owned validator `adapters/dsh/lib/worker.js:103-136` calls these two functions before spawning. The contract note at `worker.js:80-100` says the canonical physical target must be owned by this UID. The Python counterpart that this mode is meant to mirror, `python/src/pact_harness/runtime/worker_identity.py:139-255` (foreign non-root refusal at `:217-224`), does reject a foreign-owned non-root intermediate.

**Hermetic reproduction.** In a private `/tmp` scratch fixture, create an ordinary directory owned by the test UID and then have a deterministic ownership-injection wrapper report that ancestor as owned by UID 1501. This is the same kind of injected ownership seam used by the landed Round-21 foreign-parent test (which patches `process.getuid`); the host is single-UID and cannot create a real second-owner directory. With the wrapper active, call:

```text
preparePrivateSocketPath(
  '<scratch>/foreign/newroot/pact-harness/dsh-1-1.sock',
  '<scratch>/foreign/newroot',
  { adapterOwned: true },
)
```

Observed on Node v26.13.1/macOS: call accepted; returned raw socket path unchanged; the previously absent `newroot` and `newroot/pact-harness` were both created with actual UID 501 and mode 0700 (`448`). The wrapper and fixture were removed in `finally`. The Python oracle was called on the corresponding missing-root layout with `worker_identity.os.lstat` reporting the existing ancestor as foreign. On CPython 3.12.7, 3.13.14 and 3.14.6 it refused with `PrivateDirError`: `pact-harness: unsafe private directory <...>/foreign: directory is owned by another user`; the proposed new-root target was absent and the foreign directory remained empty.

**Mechanism.** For an existing state root, `resolveStateRoot` checks ownership of the real directory. For a missing root it returns the would-be canonical path without checking ownership of existing ancestors. `ensurePrivateDir` then walks existing canonical ancestors checking shape only, creates the missing `newroot` and `pact-harness` directories with mode 0700 under the current UID, and those final-created objects pass its owner/mode checks. Thus JS accepts and mutates inside a foreign-owned non-root ancestor before Python gets a chance to reject it. A root-owned platform alias such as `/private/tmp` is intentionally traversable in both implementations; the divergence is for a non-root foreign owner.

**Preconditions and security impact.** The caller must select an adapter-owned `stateRoot` whose missing final root lies below an existing directory writable by another UID. Normal owned state roots are unaffected, and this is not an escape from an attacker-controlled symlink below the validated root; symlink and existing broad/foreign-final-directory cases were refused in the probes below. When the precondition holds, the JS layer creates directory nodes inside a path the foreign owner controls and can rename or replace, contradicting the Python-side boundary at which non-root foreign intermediates are refused. In a full `HarnessWorker.start`, the JS preparation runs before spawning Python, so these directories would already be created; Python `warm.serve` should then refuse startup before binding or writing identity data, so a complete worker startup is not demonstrated to succeed. The impact is therefore a cross-runtime ownership-validation inconsistency / defense-in-depth gap with an atypical operator-supplied path, not a demonstrated ordinary-path escalation. That is why it is rated P3, not P2. The same-UID check-then-use TOCTOU already disclosed in `docs/platforms/dsh.md:1350-1364` is not this finding, and no multi-process race was reproduced.

**Suggested follow-up (not applied).** Validate pre-existing canonical ancestors in the JS adapter-owned path for the same ownership policy as Python, allowing only platform/root-owned aliases where intended, and reject a foreign non-root ancestor before creating any missing directories. Add a regression with a missing root below a simulated foreign-owned ancestor, alongside the existing positive user-owned alias case. If supporting paths below foreign non-root ancestors is intentionally out of scope, state that JS/Python distinction explicitly rather than implying equivalent ownership validation.

## Round-21 JavaScript behavior - fresh observations

Independent Node probe in private scratch, executed on installed Node v26.13.1/darwin, exit 0. No tracked files or live state were touched.

| Probe | Fresh observation |
|---|---|
| Adapter-owned real `HarnessWorker` with raw `stateRoot` through two user-owned symlink hops to a deep physical root; raw socket is shorter than the AF_UNIX limit while the canonical physical socket exceeds it | Worker started a real child; raw socket was 93 bytes and canonical physical socket 167 bytes (`dsh-...` leaf under deep root); `worker.socketPath` and identity payload `socket` kept raw alias spelling; both symlinks remained intact; physical parent was 0700, socket 0600, identity record 0600; stop removed raw socket and identity record and left the physical parent empty. |
| Missing root under a normally owned scratch parent (canonical prefix including root-owned `/private/tmp`) | Real worker started a child; newly created root and `pact-harness` parent both mode 0700. This is the expected positive control for SEC-R21-01; ownership injection is required to observe the defect. |
| Pre-existing adapter-owned `state/pact-harness` mode 0777 with an old mode-0644 identity record | `HarnessWorker.start` rejected with `StatePathError`, code `STATE_PATH_UNSAFE`, message `pact-dsh: existing directory is not private (mode 0777, expected 0700); refusing to chmod it; choose or create a private directory with mode 0700: <canonical parent>`; child remained null; parent inode/ctime/mode (0777) and old record inode/mode/content were unchanged; only the old record remained. No repair or chmod occurred. |
| Wrong physical leaf (`worker.sock`) or socket under a different parent; both `configured` and `adapterOwned`; adapter-owned mode without a state root | Shape/mode errors were typed before filesystem use: `STATE_PATH_UNSAFE` `pact-dsh: refusing a socket outside the derived adapter-owned pact-harness path: ...`; `TypeError` `pact-dsh: configured and adapter-owned socket modes are mutually exclusive`; `TypeError` `pact-dsh: adapter-owned socket parent requires a stateRoot`. |

Source inspection of `adapters/dsh/lib/worker.js` confirms the adapter-owned flag is enabled only for the default derived socket path when an operator `stateRoot` is present, not for explicit legacy/default callers. The spawn passes the raw socket plus the hidden opt-in `--adapter-state-root`; the existing ping/respawn handling remains. The R21 test source was inspected; its positive short-alias, broad-parent no-repair, wrong-shape and direct-CLI cases align with the observations above. This lane did not rerun the full Node suite.

## Round-21 Python behavior - fresh observations

Direct hermetic probe using installed CPython 3.12.7, 3.13.14 and 3.14.6, `PYTHONPATH=<worktree>/python/src`, bytecode writes disabled, exit 0 on each interpreter. Fixtures were under private `/tmp` scratch and unchanged except for the documented positive creation cases.

- **Pinned session-leaf cycles now fail closed consistently.** For both a self-loop at the session-id leaf and a multistep cycle at that leaf under `<state>/pact-sessions/<project.name>/`, all three versions returned exactly the typed error payload keys `code,error,message,ok,status,type`: `status=error`, `ok=false`, `code=resolver_mismatch`, `error==message==cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory`. No baseline or session result was returned, and the tree was unchanged. This closes the Round-20 P3 where older Python mislabelled the error and newer Python returned a textual cyclic session path.
- **Adapter-owned strict parent creation.** `ensure_adapter_socket_parent` accepted a missing root under a normally owned prefix and created both the new root and its `pact-harness` child with mode 0700.
- **Adapter-owned existing broad parent is refused without repair.** With an existing `pact-harness` mode 0755, all three versions raised `PrivateDirError`: `pact-harness: unsafe private directory <...>/pact-harness: existing directory is not private (mode 0755, expected 0700); refusing to chmod it; choose or create a private directory with mode 0700`. Parent inode/ctime/mode remained unchanged, mode stayed 0755, and the directory remained empty on each version.
- **Programmatic argument typing.** An empty direct `adapter_state_root` was rejected as typed `PrivateDirError` with `socket path and adapter state root must be non-empty text`. A NUL in a programmatic Python string raised the underlying `ValueError` rather than a typed domain error; it is not representable through the OS argv entry point and no security consequence was found, so it is not recorded as a security defect. CLI normalization and boxed/empty primitive JS spellings were inspected and did not yield an additional security finding.

Source inspection of `python/src/pact_harness/runtime/warm.py:445-613`, `worker_identity.py:455-682` and `cli.py` confirms the hidden option is opt-in; `serve` validates the derived raw socket and strict parent before importing hooks and revalidates after the tree pin before unlink/bind; it binds the raw spelling, chmods the socket 0600, and passes the expected physical parent into identity-record publication. Identity publication revalidates before pruning/temp creation and keeps existing O_EXCL/NOFOLLOW, own-regular-file, mode and dead-owner checks. Same-UID replacement between those point-in-time operations remains the disclosed residual, not a new finding.

## Process termination and signal scope - no numeric PGID fallback found

Scoped source audit found no `killpg`, `getpgid`, `setsid` or numeric-process-group signal fallback in the changed JavaScript/Python worker, identity, CLI or warm-runtime modules. The JS `#stopChild` path (`adapters/dsh/lib/worker.js:468-490`) signals only the direct child it spawned, then uses a bounded timer for a direct SIGKILL if it has not exited; the other direct-child cleanup at `:678` likewise calls `child.kill`. Python `run_forked` (`warm.py:245-257`) and `_fork_call` (`:760-766`) signal their direct forked PID and wait, `WarmWorkerProcess.stop` (`:969-977`) terminates/waits/kills its owned process object, and spawn timeout cleanup (`:1041-1042`) uses `process.kill`. The only `os.kill(pid, 0)` uses in `worker_identity.py` are liveness probes for stale identity records, not termination. This was a static source audit, not a process-group runtime stress test.

## Documentation cross-check and residual limits

- Read the Round-21 product diff and corresponding public claims at `docs/platforms/dsh.md:1318-1407` and `README.md` current section around `:498-548`, plus the plan round summary and matrix deltas. For the exercised paths the docs accurately state typed fail-closed errors, raw alias spelling with canonical physical validation, existing broad parent refusal without chmod/repair, opt-in scope, overlong raw/canonical behavior and the point-in-time same-UID limitation.
- The Python documentation already candidly says earlier existing ancestors are not mode/ownership-enforced for root-owned platform-alias compatibility and excludes hostile cross-UID rename/replace chains from the guarantee. SEC-R21-01 is therefore framed as a JS/Python ownership-validation parity/hardening gap on a non-root foreign ancestor, with the target still newly owned by this UID; it is not described as an ordinary-path sandbox escape or a contradiction of a tested positive claim. The docs should not be read as promising that JS checks non-root foreign ancestors, because it does not.
- All ownership-injection observations are deterministic simulated metadata on a single UID macOS host; no real second-UID directory or racing process was created. The normal-owned missing-root and real alias worker starts are live observations on Node v26.13.1/macOS. Cross-platform native behavior was not exercised.
- This lane wrote only this excluded report. It did not edit product code or tests, regenerate official receipts, approve closure, commit or push.

## Probes actually run in this lane

```text
node <private-scratch>/probe.mjs
  exit 0 on Node v26.13.1/darwin: positive real alias worker, owned missing-root worker, broad-parent no-repair refusal, shape/mode refusals, and deterministic foreign-ancestor ownership-injection case.

PYTHONPATH=<worktree>/python/src PYTHONDONTWRITEBYTECODE=1 <pyenv>/versions/3.12.7/bin/python3 <private-scratch>/probe.py
PYTHONPATH=<worktree>/python/src PYTHONDONTWRITEBYTECODE=1 <pyenv>/versions/3.13.14/bin/python3 <private-scratch>/probe.py
PYTHONPATH=<worktree>/python/src PYTHONDONTWRITEBYTECODE=1 <pyenv>/versions/3.14.6/bin/python3 <private-scratch>/probe.py
  exit 0 on all three: self-loop and multistep session-leaf typed refusals, strict broad-parent refusal, missing-root owned creation, foreign-ancestor refusal oracle.
```

Scratch fixtures and probe scripts were removed after results were recorded. Final checks on HEAD/tracked status and report-only output are recorded in the reviewer handoff. This was a targeted security probe lane, not a rerun of the repository full verification suite.
