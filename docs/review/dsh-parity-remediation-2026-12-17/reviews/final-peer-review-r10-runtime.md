# Round-10 Independent Peer Review — Runtime Consent Bridge and Witness Supervisor

| Field | Value |
|---|---|
| Reviewer | `r10-runtime-reviewer` (fresh independent Round-10 peer reviewer; work task `task-234`, TEACHBACK gate `task-233` accepted) |
| Review snapshot | 2026-12-17 17:35 EST / 22:35 UTC |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch / frozen HEAD | `fix/dsh-parity-remediation-2026-12-16` / `73550b88ec8c3159dad24bbbf8be8fb656fcdc0a` |
| Frozen fingerprint supplied in assignment | `fp8b331963` |
| Write boundary | Reviewer wrote only this excluded report. All scratch probes are in `/tmp/r10_*`. No tracked source, test, docs, evidence, sidecar or closure edits; no commits; no live GitHub merge or PR mutation. |

## Verdict

- **`AskUserQuestion` descriptor-only nested snapshots and raw-answer identity validation: PASS within reviewed scope.** Fresh adversarial probes of the real adapter and of the real pinned merge-guard hooks found no getter/trap execution, no partial projection, no hostile mint, and preserved genuine approval controls.
- **Runtime-witness observed-descendant supervisor: READY WITH P2 — one reproducible cleanup defect, no P0/P1 found, not a zero-residual clean result.** `F-R10-RT-01` (P2) shows an observed detached process group survives with `status: ok` once the observed group leader exits before cleanup and a live member of that group was never itself sampled. This contradicts the broad `observed detached ... groups` cleanup wording and prevents certifying that headline claim as universal within the described boundary.
- **Receipt truthfulness for owned-process-group scope: PASS within reviewed scope.** Code, embedded runner comments, state metadata, docs and tests consistently claim only fresh owned process-group cleanup, not arbitrary descendant-tree cleanup.
- **Official Round-10 receipts, sidecar and closure: not reviewed as proof here.** They were described as mid-emission and were not used as an oracle. This report makes no certification about final emitted/audited artifact hashes, manifests, claims sidecar or closure binding.

## Scope and independence

Reviewed frozen HEAD `73550b88ec8c3159dad24bbbf8be8fb656fcdc0a` in the requested worktree. `git rev-parse HEAD` at the snapshot matched it; `git status --short` showed only the pre-existing untracked official/review artifacts, no tracked edits. Source inspection concentrated on `adapters/dsh/lib/tools.js`, `adapters/dsh/lib/events.js` as exercised through `toolEvent`, `tools/parity_witnesses/runtime_witness_runner.py`, and `tools/parity_evidence/receipts.py`. Fresh runs exercised tracked tests at this HEAD.

Consent probes used the real pinned `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py` and `merge_guard_pre.py` modules with isolated per-case temporary `TOKEN_DIR` directories. They only asked the pinned hooks to evaluate frames; no guarded shell command was actually executed against GitHub. Supervisor probes launched real ordinary Python child processes on this macOS host; no installed-host agent model was run and the installed rc.4 host was not patched.

## Fresh executable verification

| Run | Observed result |
|---|---|
| `python3 -m pytest python/tests/test_parity_runtime_witnesses.py -q` | **32 passed**, 0 failed, exit 0, 60.28 s |
| `python3 -m pytest python/tests/test_parity_evidence.py -q` | **39 passed**, 0 failed, exit 0, 118.87 s (pytest asyncio deprecation warnings only) |
| Node `adapters/dsh/test/tool_normalization.test.js` full file | **64 passed**, 0 failed, exit 0 |
| `node /tmp/r10_tools_probe.mjs` | exit 0; `proxyRecordTraps: 0`, `getterCalls: 0`; valid frozen control projected fresh nested keys |
| `python3 /tmp/r10_pinned_probe.py` (frames from `/tmp/r10_make_frames.mjs`) | exit 0; 5 scenarios: valid control minted/consumed; 4 hostile modes minted nothing and matching pre-use denied |
| `python3 /tmp/r10_sup_probe_group_survivor.py` | exit 0; reproduced `F-R10-RT-01`: `status: ok`, live member of observed detached group still alive; probe cleaned it afterwards |
| `python3 /tmp/r10_sup_internal_witness.py` | exit 0; deterministic tracker/target witness: observed group recorded, `engaged_groups: []`, cleanup targets empty |

## 1. AskUserQuestion nested snapshots and raw answer IDs — PASS

### Adapter-level adversarial probe

`/tmp/r10_tools_probe.mjs` imported the frozen adapter `tools.js` and `events.js` directly. It exercised each consumed nested position described in the Round-10 plan: `questions`, question `options`, each option record, raw `answers`, each raw answer record, and raw `selected`.

- Revoking proxies at question-array, options-array, answer-record, and selected-array positions returned `{}` from `normalizeArguments` or the whole original result as `{value: rawValue}` from `normalizeToolResult`; no exception escaped and the raw object kept its identity (`out.value === rawValue`). The post path with a revoked raw-args `questions` proxy also failed closed to raw `{value}`.
- Proxy records around a question, option, answer record, and raw-args root recorded **zero traps**. Getters on options, answers, selected, raw args and nested answer fields recorded **zero getter calls**, including toggling and throwing getters.
- Extra non-enumerable properties on arrays or records, symbol keys, non-enumerable IDs, sparse `selected` holes and exotic answer fields failed closed to `{}` or raw `{value}` as appropriate.
- Empty, numeric, unknown and duplicate raw answer IDs produced raw wrappers rather than a normalized answer dictionary.
- A plain frozen control still projected fresh nested arrays/records without mutating raw args. Projected question keys included `id`, `multiSelect`, `multi_select`, `options`, `question`; `normalizeToolResult` produced a normalized answer-map control.

### Real pinned merge-guard boundary probe

`/tmp/r10_make_frames.mjs` constructed frames with the real adapter event builder (`events.toolEvent`); `/tmp/r10_pinned_probe.py` fed them to the real pinned hooks. Each case received its own temporary token directory. No assertion relies on a mock of the merge guard.

| Scenario | Adapter hook-facing output | Pinned post hook | Pinned pre hook for `gh pr merge 42` |
|---|---|---|---|
| Genuine plain single-select approval, question `Merge PR #42?`, offered `Yes` whose description runs `gh pr merge 42` | input `multiSelect: false`; result `{answers: {'Merge PR #42?': 'Yes'}}` | code 0; minted one merge token for PR 42, `max_uses: 2` | code 0; allowed and wrote use marker `.use-1`, stderr reports slot 1/2 consumed; token remains for second permitted use |
| Same question with raw `multi_select: true` | result `{answers: {'Merge PR #42?': '[PACT selected] Yes'}}` | code 0; zero tokens | code 2 deny; no marker, no token |
| Duplicate raw answer IDs: two `q1` rows selecting `Yes` and `No` | raw wrapper `{value: {answers: [...]}}` | code 0; zero tokens | code 2 deny; no marker, no token |
| Unknown raw answer ID `unknown` | raw wrapper `{value: {answers: [{id: 'unknown', ...}]}}` | code 0; zero tokens | code 2 deny; no marker, no token |
| Revoked proxy for raw `questions` | input `{}`; result raw wrapper `{value: {answers: [{id: 'q1', selected: ['Yes']}]}}` | code 0; zero tokens | code 2 deny; no marker, no token |

The pinned hooks themselves returned code 0 for non-mint post cases with explanatory additional context saying no approval was recorded; the security assertion is **zero minted tokens and pre-use denial**. Genuine control proves the probe can mint and consume; every hostile case fails closed before mint. No adapter or pinned-hook defect was found in these tested claims.

## 2. Runtime-witness supervisor — F-R10-RT-01 (P2)

### What passed

The full runtime-witness test file passed (32/32). That includes the Round-10 additions at `python/tests/test_parity_runtime_witnesses.py:766-891`:

- A detached grandchild that stays alive and is repeatedly observed is cleaned after the root parent's normal exit; status `residual_children`, TERM then KILL after grace, reported observed PID/group and confirmed gone.
- A detached orphan created and orphaned wholly between samples is left alive with `status: ok` as the explicit external limit, with no observed PID claimed.
- A reused PID with mismatched `ps` start identity is not targeted; a still-live exactly matched observed detached identity is targeted.
- A process-snapshot failure during normal cleanup yields `observation_failed`, not `ok`, with `groupGone: false`, `reaped: true` and observation error diagnostics.
- Existing suite coverage for actual-progress inactivity reset, wedged detached trees, hard ceiling, bounded TERM/KILL and residual child cleanup also passed.

### Observed facts: live survivor of an observed detached group returns `ok`

`/tmp/r10_sup_probe_group_survivor.py` imports the frozen `runtime_witness_runner.py` directly and launches a real normal-exit root process with this lineage:

1. Root `R` starts detached leader `D` with `start_new_session=True`, so `D` is a session/process-group leader with `pgid == D.pid`.
2. `D` remains alive for 0.30 s, long enough for the 50 ms observation interval to sample it repeatedly as a reachable detached descendant. The diagnostics confirm exactly one unique observed PID, `D`.
3. `D` then spawns `E` without `start_new_session`; `E` inherits `pgid == D.pid` and ignores SIGTERM for 30 s. `D` prints `E_PID` and immediately calls `os._exit(0)`. `E` is reparented to PID 1 and is no longer reachable from `R` by `ppid` walking.
4. `R` sleeps 1.2 s total and exits normally with code 0.

`supervise_process` was called with `inactivity_s=5.0, hard_ceiling_s=10.0, grace_s=0.25, kill_reap_s=1.0, residual_wait_s=0.1, descendant_poll_s=0.05, relay_stderr=False`. Observed result:

```json
{
  "rootPid": 59648, "D_PID": 59650, "E_PID": 59693,
  "status": "ok", "returncode": 0,
  "termSent": false, "killSent": false, "forcedKill": false,
  "residualGroupFound": false, "groupGone": true, "reaped": true,
  "descendantObservation": {
    "intervalMs": 50, "attempts": 13, "successes": 13,
    "errors": 0, "probeErrors": 0, "lastError": null,
    "observedUniquePids": 1, "observedDescendantPids": [59650],
    "observedDescendantGroups": [59650]
  },
  "eAliveAfterReturn": true, "dAliveAfterReturn": false,
  "stdout": "D_PID=59650\nE_PID=59693"
}
```

`E` remained alive after the supervisor returned `ok`; the probe finally sent SIGKILL to `E` and confirmed it gone. No timeout or normal graceful signal was sent to the observed detached group.

`/tmp/r10_sup_internal_witness.py` removes scheduling ambiguity with a deterministic in-memory snapshot: root 900001, observed detached leader 900002 (`pgid == 900002`), later live member 900003 (`pgid == 900002`) with root reaped and leader gone. After `tracker.observe()`: identities `{900002: {pid: 900002, pgid: 900002, ...}}`, `observed_groups()` includes 900002, but `engaged_groups` is `[]`. `_live_owned_targets(ExitedProc(), 900001, tracker)` returns `groups: []`, `pids: []`, `error: null`, and `engaged_groups` is still `[]`.

### Root cause in frozen source

- `runtime_witness_runner.py:958-973`: `_ObservedDescendantTracker` initializes `identities` and `engaged_groups`; `observe()` records each sampled descendant's `{pid, pgid, start}` in `identities` but never records or engages any group.
- `runtime_witness_runner.py:975-982`: `observed_groups()` reports every recorded identity's `pgid` (plus root PID), which is why diagnostics list group 59650 as observed.
- `runtime_witness_runner.py:1003-1048`: `_live_owned_targets()` adds a non-root group to `tracker.engaged_groups` **only** inside the first loop (`:1031-1040`) when a currently live row matches a recorded `pid + start` identity. The second loop (`:1041-1047`) only considers groups already in `tracker.engaged_groups`. At normal-exit cleanup the recorded leader `D` is dead, no live row matches its identity, never-observed `E` has no identity, and `engaged_groups` was never populated. The result is empty targets and clean status while `E` lives in the observed detached group.
- `runtime_witness_runner.py:1219-1223` uses `tracker.observed_groups()` for the timeout `treeSnapshot`, and `:1267` uses `tracker.summary()` for diagnostics. Neither seeds cleanup targeting. At normal exit `:1239-1265`, empty verified targets take the `ok` path with `groupGone: true`.
- The docstring at `runtime_witness_runner.py:1008-1010` states: `A detached group already confirmed by observation stays engaged while it has live members; an empty group is discarded so later group-id reuse is never treated as ours.` The live reproduction shows a group observed through its leader is not engaged at all when the leader is gone before the first cleanup targeting call.

### Claim at issue and severity reasoning

`README.md:431-439`, `docs/platforms/dsh.md:599-609` and `docs/plans/dsh-behavioral-parity-remediation.md:848` state that continuous observation records descendant identities and cleans **observed detached descendants/groups** on normal exit or timeout, with diagnostics including `observedDescendantGroups`. The observed run reports group 59650 in exactly that diagnostic while leaving a live member alive and returning `ok`. The explicit external limit speaks of a descendant that detaches and is orphaned wholly between samples. Here `D` was observed detached; its group persisted, and `E` was born into that already-detached group and orphaned between samples, never itself reaching an observation sample. Even if owners prefer to treat `E` as an unobserved between-sample orphan under that limit, the present wording does not disclose that an **observed detached group** loses ownership when its observed leader exits before cleanup; that mismatch must be resolved or explicitly documented.

**Rating: P2.** This is a deterministic, plain-process, reachable witness-supervisor cleanup leak, not synthetic exotic input. It is not P0/P1 on this evidence: it does not bypass consent/task ordering, does not corrupt evidence, and containment was already explicitly non-universal. It is still more than a style concern: diagnostics affirm observed detached group ownership and status `ok` while a signal-ignoring survivor remains. It prevents a clean zero-residual certification of this Round-10 claim until fixed or the boundary is explicitly narrowed and accepted by the lead.

### Remediation direction (reviewer did not implement)

- Make observation itself preserve ownership of a verified detached group, rather than populating engagement only during `_live_owned_targets()` after a live identity match. A durable set of observed detached groups (seeded/updated by `observe()` or derived from verified observed identities) would let cleanup target live members of group 59650 after leader `D` exits. Membership in a live process group keeps its ID allocated; an empty group should still be released so a later recycled group ID is not treated as owned.
- Preserve the reuse defenses: do not blindly signal every historical observed `pgid`. Carry the identity/start evidence that justified ownership, discard the group when it is verified empty, and guard the narrow window where an emptied group ID could be recycled before the next sample.
- Add a regression whose fixture has the shape above: observed detached leader exits after spawning a same-group child that is not itself observed; root exits normally; expect cleanup of the observed group (or, only if the lead explicitly chooses a narrower guarantee, update all three claim locations and boundary tests to disclose this exact case).

### Narrower code-read residual risks (P3 hardening notes, not live-reproduced findings)

- On the timeout path, once a group is in `engaged_groups`, `runtime_witness_runner.py:1041-1047` adds all current live members of that recorded `pgid` without per-member `pid + start` recheck. If the owned group became empty and its group ID were recycled by an unrelated new group between snapshots, the stale engagement could over-target. Normal-exit path starts with no engaged groups; the window is narrow. Verification at each snapshot or stronger group-lifetime tracking would harden this.
- `_live_owned_targets` treats every live member with `pgid == root_pid` as owned (`:1023-1030`). If the root group became empty after reaping and the recycled PID became an unrelated group's PGID before the cleanup snapshot, those members could be treated as the root group. This is a narrow PID-reuse race, not reproduced; the current `ps lstart` token also has one-second resolution.

## 3. Receipt owned-process-group truthfulness — PASS

- `tools/parity_evidence/receipts.py:900-908` exposes only group-scope facts: embedded runner bytes/hash, cleanup failure exit code, and `OWNED_PROCESS_GROUP_SCOPE` = fresh owned session/process group only; descendants that call `setsid`/`start_new_session` are not observed or guaranteed killed. Embedded runner comments `:536-542` carry the same limit.
- `_stop_owned_process` (`receipts.py:932-982`) documents and implements TERM-then-KILL on `pgid = p.pid`, with bounded draining and failure raised rather than masked. Its truth claim is leader reaped and no live member in the owned group, not every arbitrary descendant dead. `_run_owned_process` (`:985-1001`) repeats the group-only scope.
- State/documentation and tests inspected for this claim use `processGroupSupervised` / `processGroupScope`; no broader `processTreeSupervised` claim was found in code or tests. Fresh `python/tests/test_parity_evidence.py` passed all 39 tests in 118.87 s, including the setsid/detached scope cases and metadata assertions.
- This PASS is about truthful receipt scope relative to the implemented owned-group cleanup. It is separate from the runtime-witness supervisor's observed-detached-descendant claim and from authenticity of official emitted receipts.

## Disposition

Adapter descriptor-only nested snapshots, raw-answer identity validation, real pinned merge-guard fail-closed behavior, and receipt group-scope truthfulness passed fresh investigation. The runtime-witness supervisor has one deterministic P2 defect, `F-R10-RT-01`, against its observed-detached-group cleanup/heritage diagnostics. Final disposition: **READY WITH P2 — no P0/P1 found; not clean for zero-residual closure while this claim remains unqualified and unremediated.**
