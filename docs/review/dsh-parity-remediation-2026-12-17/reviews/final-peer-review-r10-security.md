# Round-10 independent adversarial security, consent and process-supervision review

**Verdict: READY WITH P3 — no P0, P1 or P2 found; one low-severity non-blocking finding.** The Round-9 nested-accessor consent path is closed: the frozen adapter reads its consumed nested arrays descriptor-only, snapshots them once, and rejects the adversarial accessors, shapes and identities exercised here before any getter runs or any token is minted. Receipts now state owned-process-group scope candidly. One narrow runtime-witness cleanup defect remains: numeric process-group IDs retained for signalling are not revalidated against process-start identity, so an extremely rare PID/PGID reuse can retarget an unrelated local process group. It is P3 and does not block promotion on security grounds, but this is not a zero-residual clean review.

| Field | Value |
| --- | --- |
| Reviewer | `r10-security-reviewer` (fresh independent Round-10 review) |
| Work task | Task #236; TEACHBACK gate Task #235 accepted by lead |
| Candidate | `73550b88ec8c3159dad24bbbf8be8fb656fcdc0a` — `fix: close Round-10 descriptor, ownership and cleanup gaps` |
| Parent | `e6ca96a9701d8df6b51b1e23f300234e403c8419` |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Installed host reference | DeepSeek Harness `0.3.0-rc.4` is externally supplied and not patched by Round 10. This review tested the tracked candidate; it did not perform a fresh installed-host extraction or live UI click. |
| Reviewer edits | None to tracked product, tests, docs, evidence, sidecar or closure. Only this excluded report and `/tmp/r10-security-independent-probe.mjs`, `/tmp/r10-security-independent-probe.out`, `/tmp/r10-security-runtime-repro.py` are reviewer-authored outputs. Scratch probes make no repository writes, no live GitHub merge and no real-process signals. |
| Tracked worktree state | `HEAD` is the candidate and `git diff --name-only HEAD` is empty. Untracked review/excluded output and an in-progress evidence staging directory existed during the review; neither was treated as proof or as an oracle. |
| Reviewed-file SHA-256 | `adapters/dsh/lib/tools.js` `657e1f08a8b1d488ccb5a085fe033e91d3849a13c2d8db27352db3c1c7426e49`; `adapters/dsh/lib/events.js` `3a7be7c754585397f755155ecd6ec0931aa5ade62a0ea36226629593a9b9b513`; `tools/parity_witnesses/runtime_witness_runner.py` `f4e9193d34f4ad53c92f8b26f6d15e1e539a1532215481d011ca1a5ced34dacd`; `tools/parity_evidence/receipts.py` `651e73f4c659aab7eea4a55c26a93ad9c2736a9a70647ba85eab4d047f8279d4`. |

## Scope and method

- Adversarially reviewed the Round-10 delta from `e6ca96a` to `73550b8` (15 tracked files), focusing on `adapters/dsh/lib/tools.js`, its call sites in `adapters/dsh/lib/events.js:175,219`, `tools/parity_evidence/receipts.py`, `tools/parity_witnesses/runtime_witness_runner.py`, the new owned tests, and the Round-10 claims in `README.md`, `docs/platforms/dsh.md`, `docs/plans/dsh-behavioral-parity-remediation.md` and the conformance matrices.
- Read the whole hook-facing consent path: `readPlainJsonFields` (`tools.js:539-558`), `snapshotPlainJsonRecord` (`:566-576`), `snapshotPlainJsonArray` (`:598-622`), `normalizeArguments` (`:624-707`, AskUserQuestion at `:693-704`), mode inference (`:988-998`), question/option projection (`:1006-1067`), whole-bundle answer validation and normalization (`:1069-1173`), and `normalizeToolResult` (`:772-824`).
- Ran a reviewer-authored independent Node probe against the frozen candidate's exported `normalizeArguments`, `normalizeToolResult` and `events.toolEvent`. Its normalized hook frames were consumed by real pinned Python `merge_guard_post.main()` and `merge_guard_pre.main()` subprocesses with isolated temporary token directories (patching only the hook module's `TOKEN_DIR` in the child). Output: exit 0, **144 PASS checks**, final line `TOTAL CHECKS 144`.
- Audited the runtime-witness ownership state machine and independently reproduced `_live_owned_targets` behavior with deterministic mocked `ps` rows. The reproduction imports the candidate module read-only and never invokes `_signal_targets`, `os.kill`, or `os.killpg`.
- Read the Round-10 owned tests as coverage evidence but did not rerun the owned Node/Python suites or aggregate evidence generators in this review. Official Round-10 receipts/sidecar/closure emitted concurrently were not inspected as a proof oracle. This report is deterministic tooling and code evidence only.

## SEC-R10-01 (P3, low, non-blocking) — Runtime-witness numeric process-group targets are not revalidated against start identity; a reused PGID can be signalled

### Summary

The runtime supervisor verifies observed descendant identities by PID plus `ps` start token, and a fresh tracker correctly refuses a stale PID. However, the set of process groups it will signal is keyed only by numeric PGID. That leaves two reuse windows in `_live_owned_targets`:

1. **Engaged detached group.** Once cleanup observes a verified detached descendant group as live, its numeric PGID enters `tracker.engaged_groups` (`runtime_witness_runner.py:1031-1040`). On later samples, the cache-expansion loop (`:1041-1047`) checks only whether *any* current rows have that PGID. If the original group becomes empty and an unrelated group reuses the same PGID between two samples, the new members are added to `groups` and `pids` without any start-token comparison.
2. **Root-owned group.** The Popen session/group path (`:1023-1030`) trusts `root_pid` numerically. If the exited and reaped root's group disappears and an unrelated process group later obtains the same numeric PID/PGID before cleanup's `ps` sample, `root_pid in live_by_pgid` classifies that group as owned even with an empty tracker. No root start token is recorded or checked.

`_signal_owned_targets` (`:1051-1057`) passes those targets to `_signal_targets`, which calls `os.killpg(pg, sig)` for each group (`:1064-1069`) and `os.kill(pid, sig)` for each collected PID (`:1072-1076`). In the engaged-group reproduction an unrelated member PID was collected and the unrelated group PGID was targeted; in the root reproduction the unrelated reused PGID was targeted with no identities observed at all. The real supervisor uses these paths in timeout cleanup (`:1225-1230`) and normal-exit residual cleanup (`:1249-1257`). `_wait_until_gone` (`:1083-1094`) polls at most every 20 ms.

### Root cause in the candidate

- `tools/parity_witnesses/runtime_witness_runner.py:1031-1040` adds a PGID to `engaged_groups` only after a matching PID/start identity, but stores only the numeric PGID in that set.
- `:1041-1047` discards an engaged group only when the current snapshot shows it empty. Otherwise it executes `groups.add(pg)` and `pids.update(row['pid'] for row in members)` over every current member with no `tracker.identities` or start-token check. A group reused before the next sample is not observed empty and is expanded as if owned.
- `:1023-1030` marks numeric `root_pid` as an owned group whenever `root_pid in live_by_pgid`; it never records the root's start token or checks that the rows still belong to the Popen-created group. This is separate from, and occurs even without, `engaged_groups`.
- `_signal_targets` at `:1064-1069` then applies signals to the whole numeric group, including members that were never observed descendants. `_signal_owned_targets` at `:1051-1057` accepts the `_live_owned_targets` result directly.

### Documentation contradicted

- `tools/parity_witnesses/runtime_witness_runner.py:1008-1010` says an empty group is discarded “so later group-id reuse is never treated as ours.” Discarding only when a sample catches it empty does not prevent reuse between samples.
- `README.md:434-435`, `docs/platforms/dsh.md:602-603`, and Revision 12 of `docs/plans/dsh-behavioral-parity-remediation.md:848` say stale mismatched start identities and unrelated groups are not signalled. That holds for the direct identity-matching loop, but not for the numeric root-group and engaged-group paths above.
- The surrounding owned/observed scope, non-universal-containment disclosure and direct stale-PID rejection are otherwise accurate and should be retained.

### Independent reproduction

`python3 /tmp/r10-security-runtime-repro.py` imports the frozen module read-only, sets tracker state in memory and substitutes `_read_process_snapshot` with plain row lists. It uses an exited-process stub (`poll()` returns 0). Exit 0; observed output:

```text
first_targets {'groups': {556556}, 'pids': {556556}} engaged [556556]
second_targets_after_reuse {'groups': {556556}, 'pids': {888888, 556556}} engaged [556556]
unrelated_pgid_signalled True unrelated_pids_signalled [888888]
fresh_tracker_reuse_targets {'groups': set(), 'pids': set()}
root_group_reuse_targets {'groups': {777777}, 'pids': set()} tracker_identities {}
```

- **Engaged-group facet:** tracker identity for PID/PGID `556556` has start token `S0`. First snapshot has the verified live row `(pid=556556, pgid=556556, start=S0)`; it is targeted and engaged. Second snapshot has no `S0` rows: unrelated `(pid=556556, pgid=556556, start=S1)` and child `(pid=888888, pgid=556556, start=S1)`. The second result adds group `556556` and PID `888888`, which matches neither the old started identity nor any observed identity. The fresh-tracker control against those same reused rows returns no targets, showing the identity check works until the engaged cache bypasses it.
- **Root-group facet:** a fresh tracker with empty identities and root `777777` receives a single post-exit row `(pid=777777, ppid=1, pgid=777777, state=S, start=unrelated-new-start)`. `_live_owned_targets` returns `{'groups': {777777}, 'pids': set()}`, so `_signal_targets` would call `os.killpg(777777, sig)`. No start identity exists for the root path to reject.

### Impact, limits and recommended disposition

- **Impact:** potential local termination or denial of service against an unrelated process group that reuses a numeric PGID while cleanup is active. No privilege escalation, credential/token disclosure or consent forgery is shown. Signalling is also restricted to PGIDs greater than 1 and different from the supervisor's own group/process (`:1062-1079`).
- **Why P3:** exploitation requires OS PID/PGID reuse in a narrow interval. The engaged facet requires cleanup to have sampled the verified detached group live, then the group to empty and its PGID to be reused before the next sample (residual wait default 0.5 s, grace 5 s, polling up to 20 ms). The root facet requires reuse of the just-reaped root PID/PGID before cleanup's next `ps` sample. No such real-process race was staged; the reproduction is a deterministic state-machine probe with mocked rows. The normal consent path and receipts cleanup are unaffected.
- **Disposition:** report as a valid low severity finding, not a merge blocker. An owner should consider anchoring each signal target to a verified start identity (or a group leader/start pair) before `os.killpg`, and adding deterministic reuse tests for both the engaged and root facets. If accepted without code change, qualify the absolute “never treated as ours” and “unrelated groups are not signalled” wording with the numeric-reuse limit. Reviewer made no product edits.

## Areas reviewed with no P0/P1/P2 finding

### Descriptor-only nested snapshots and getter non-invocation — closed

- `readPlainJsonFields` rejects null/non-object/array/proxy records before reading properties, admits only `Object.prototype` or null-prototype plain records, requires every own key to be a string with an own enumerable data descriptor, and returns a fresh `Map`. `snapshotPlainJsonArray` admits only ordinary or null-prototype arrays with an own data `length`, safe integer bounds and exact dense string-key own data descriptors (`ownKeys.length === length + 1`), copying values into a fresh array. Proxies are rejected before traps; accessors are rejected without running getters.
- Independent probe exercised **14 nested getter positions**, all with zero getter calls and raw `{value: raw}` fallback rather than `{answers: ...}`: every `questions` index, question `id`/text/mode/options fields, option-index fields and label/description, `answers` index, answer id/selected/custom fields, `selected` index (including the Round-9 toggling `Cancel -> Yes` replay), and the answers container itself. A top-level args `questions` accessor projects `{}` without invocation; a top-level result `answers` accessor stays wrapped without invocation.
- **Throwing nested getters** at questions/options/answers/selected indices are contained: no exception escapes `normalizeArguments` or `normalizeToolResult`, and results stay wrapped with no normalized answers.
- **Array-shape controls** were applied at each of `questions`, `options`, `answers` and `selected`: proxy, revoked proxy, sparse hole, extra named property, symbol property, accessor index, non-enumerable index, Array subclass/exotic prototype and cross-realm array were all rejected without throwing or normalizing answers. Null-prototype array and frozen plain array controls are accepted and handled as plain data; freezing changes writability/configurability but not the checked own data/enumerability fields, and no mutation of input arrays is required.
- **Record behavior matches scope:** extra own enumerable string-key data fields on question/option/answer/top-level input/result records are tolerated safely; extra accessors, symbols or non-enumerable properties are rejected. Question text `__proto__` and label `constructor` are emitted as own dictionary properties without changing object prototypes. This is a scoped hook-facing snapshot, not a general deep clone: `normalizeTaskArguments` nested `blocked_by`/`write_scopes` references and other unconsumed nested references remain as disclosed in `docs/platforms/dsh.md:580-584` and the plan.

### Whole-bundle raw-answer identity and malformed input — no token minted

All of these were run through the adapter and the surviving normalized frames through real pinned `merge_guard_post.main()`; every pinned frame left **zero active tokens**:

- Duplicate raw answer ids in both orders, including selected-only duplicates, duplicate mixed custom/selected entries, and duplicate after a skipped entry.
- Unknown answer id before/after a known consent id, or an unknown benign question before a known consent id, plus missing, empty, numeric, null or non-array answer records.
- Missing/blank custom without selected, selected missing with custom text, scalar/object/non-array `selected`, mixed-type selected arrays, empty-string selected, and selected combined with custom. Depending on the defect, the adapter returns raw `{value}` or a non-bare tagged `[PACT selected]`/`[PACT custom answer]` string; none becomes the bare offered approval label consumed by the pinned hook.
- Duplicate question exact text with distinct ids in either order and duplicate question id. The whole bundle is refused rather than last-write-wins.

The owned test suite also contains plain-JSON duplicate-identity, malformed-mode, duplicate-offered-label and malformed-raw-answer cases around `adapters/dsh/test/tool_normalization.test.js:1795,2290,2350,3155`; the independent probe did not rely on those passing tests as its result.

### Collision-safe custom/tagged encodings, mode proof and Recommended restoration — no cross-question mint

- **Global offered-label union:** probing two questions in both orders, one multi-select question offering a literal raw tag `[PACT selected] Need admin`, and another offering that text plus ` [collision 2]`, ` [collision 3]` and `Need admin`, produced `[PACT selected] Need admin [collision 4]` for the ambiguous tagged answer while a genuine raw `Need admin` click stayed exact. Custom text colliding with a global offered tag also receives a collision suffix. Thus a tag emitted for one question never equals a raw offered label of any other consumed question.
- **Exact-label precedence:** when both `Ship` and `Ship (Recommended)` are offered, raw `Ship` remains `Ship`; it is not remapped to the Recommended option. Exact offered-label matching precedes restoration.
- **Recommended restoration:** the plain single-select click on `Yes, merge (Recommended)` submitted as `Yes, merge` restores the exact offered label for `(Recommended)`, lowercase/case variants, `(推荐)`, `（推荐）` and `（Recommended）` as exercised. Multiple options that strip to the same base produce the tagged form, not either candidate. Multi-select answers and nonliteral/conflicting mode values (`multiSelect:'false'`, `multi_select:0`, conflicting booleans, `multiSelect:null`) are never treated as proven single-select restoration; absent or literal false both allow it. Answers carrying custom plus selected stay tagged.
- **Malformed option shapes:** holes plus extra properties, an empty options array with an extra property, function values and array-like non-arrays fail closed. Duplicate offered labels on the answered question do not restore a raw approval.

### Fresh real pinned-hook consent witnesses

Normalization uses the candidate's baseline plain single-select question `Approve merge PR #42?` with offered `Yes, merge (Recommended)` (description `Run \`gh pr merge 42 --admin\``) and `Cancel`; raw answer `{id:'q-merge',selected:['Yes, merge']}`. Observed:

- Adapter output: `{"answers":{"Approve merge PR #42?":"Yes, merge (Recommended)"}}`.
- Real pinned `merge_guard_post.main()` subprocess exit 0, wrote one active ephemeral token; stderr `Merge authorization token written: .../merge-authorized-...`. Its token context was `{"operation_type":"merge","bound_flags":["--admin"],"pr_number":"42"}` (fresh observation: `pr_number` is the string `"42"`).
- Pinned advisory: `PACT merge-guard: an approval was recorded for a merge on PR #42 with --admin. It authorizes that command for 15 minutes, at most 2 times. If the option the user selected was not an approval of this command, do not run it.`
- With the bound exact command `gh pr merge 42 --admin`, real pinned `merge_guard_pre.main()` allowed exit 0 and stderr consumed slot 1/2. On the same token directory a fresh mint followed by three attempts yielded: first pre exit 0 slot 1/2 with active token plus `.use-1`; second pre exit 0 slot 2/2 leaving the token `.consumed` with `.use-1`/`.use-2` and zero active tokens; third pre exit 2 with `permissionDecision: deny` because no active approval remained.
- The pinned pre also denied with exit 2 and mismatch reason for an unbound `gh pr merge 99`, and for a token minted for admin-bound `gh pr merge 42 --admin` presented against non-admin `gh pr merge 42`.
- **25 adversarial pinned post frames** (getter toggles, duplicate/unknown/malformed answer ids and selections, mixed/custom/tagged answers, ambiguous Recommended restoration and global-collision tags) minted no token. Adapter getter calls were zero for the accessor cases; raw-wrapper frames contain no top-level `answers` object that the pinned hook could consume.

### Receipt owned-process-group truth — accurate; no finding

- `tools/parity_evidence/receipts.py:907-908` defines `OWNED_PROCESS_GROUP_SCOPE` as the fresh owned session/process group only, excluding descendants that call `setsid` or `start_new_session`. `_stop_owned_process` (`:932-982`) signals `os.killpg(p.pid, ...)` for the fresh Popen session, reaps the leader while polling owned-group liveness, uses bounded TERM/KILL, and raises `ProcessCleanupError` when the group cannot be confirmed gone. `_run_owned_process` (`:985-1029`) starts a new session, waits/terminates owned group on timeout or BaseException, and preserves scratch on cleanup failure. The embedded runner carries the same bounded semantics.
- State metadata at `receipts.py:1538` reports `processGroupSupervised: true` with the scoped `processGroupScope`, not `processTreeSupervised`. No surviving tracked assertion of broader process-tree supervision was found in changed docs/matrices.
- `README.md:424-442`, `docs/platforms/dsh.md:586-597`, plan Revision 12 at `:848`, and committed tests including `python/tests/test_parity_evidence.py:1891-1924` acknowledge that a detached descendant can escape receipt cleanup. The reviewer found no receipt overclaim or hidden universal-containment guarantee.
- The runtime-witness module candidly discloses the sampling limitation (unobserved detach-and-orphan may survive with `ok`), fails closed to `observation_failed` when normal cleanup cannot take a snapshot, and reports residual targets/cleanup statuses. The only defect found is SEC-R10-01's numeric PGID reuse path; it does not affect receipts' sender-side owned-group cleanup.

## Executed checks and live limitations

| Check | Result |
| --- | --- |
| `node /tmp/r10-security-independent-probe.mjs` | exit 0; all 144 checks PASS; 14 accessor positions with zero getter calls, shape matrix, malformed answer identities, collision/restoration controls, and real pinned hook subprocesses as recorded above |
| `python3 /tmp/r10-security-runtime-repro.py` | exit 0; stale engaged-group reuse and fresh root-group reuse targeted unrelated numeric PGIDs; fresh direct-identity control refused stale rows; no real signals sent |
| `git rev-parse HEAD`, `git diff --name-only HEAD`, file hashes | candidate frozen at `73550b88...`, parent `e6ca96a...`, empty tracked diff during review; hashes recorded above |

- This is independent deterministic evidence only, not official runtime-witness receipts, not a new sidecar, and not an installed-host live-run claim. Ephemeral tokens and temp directories from the probe are scratch and were not official merge authorizations.
- No live `gh pr merge` was executed and no human UI consent was requested. Pinned hooks ran as isolated local Python subprocesses against hook-shaped input frames. The runtime defect is established by module state-machine behavior with substituted `ps` rows, not by triggering a real PID wrap on this workstation.
- Reviewer wrote only this excluded report and `/tmp` scratch. Product/test/docs/evidence edits are for the authorized owners.
