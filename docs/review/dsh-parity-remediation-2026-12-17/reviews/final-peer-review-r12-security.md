# Round-12 Independent Peer Review — Adversarial Security & Truth

**Reviewer:** `r12-security-reviewer` (fresh independent pact-security-engineer)
**Date:** 2026-12-17 (America/New_York)
**Branch / worktree:** `fix/dsh-parity-remediation-2026-12-16`, `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
**Frozen tracked HEAD reviewed:** `44939602ba77926e36e40c41cbca3a297f8a9c55`
**Frozen source fingerprint observed by owners:** `34aeb6d069362e12e6bfba75d1bd734da13bd357da686bb0ad8e2bb1705d5fa` (345 files)
**Scope:** Round-12 range `73550b8..HEAD` (11 tracked files changed): runner ownership/identity/signals and watchdog status, four added runtime-supervisor tests (43-test module), and Round-12 docs/governance/truth reconciliation including plan Revision 14 §23 and claims/gate matrices.

## Verdict

**READY — no blocking P0, P1, or P2 findings.**

I found no ownership bypass, no reuse-attribution path that produces a signal absent a verified identity anchor, no numeric-PGID fallback, no unsafe signal target, and no timeout/output-limit status that claims success while cleanup is unverified. The Round-12 docs accurately describe the controlling behavior and scope limits; the remaining observations are non-blocking precision notes (P3) and a transitional state in the **excluded** evidence artifact being rebound by the concurrent official emission, not a tracked-product defect.

This is an independent review, not an official evidence receipt, closure certification, or claims-sidecar binding. I did not edit tracked/product/evidence/closure files or commit.

## Blocking findings

None.

## Non-blocking precision notes (P3 — no action required for Round-12 sign-off)

### P3-1. Root anchor capture does not exclude a zombie row observed after the liveness check (safe, wording slightly narrow)

- `tools/parity_witnesses/runtime_witness_runner.py:1002-1027`: `observe()` tests `proc.poll() is None` first, then takes the `ps` snapshot; root capture at lines 1021-1027 checks `pid == pgid == root_pid` and a non-empty `start`, but does not require `not row['state'].startswith('Z')`.
- My independent mocked probe `zombie_between_poll_and_ps` (fake proc still reporting `poll() is None`; snapshot containing the root as `Z` plus a live child) reproduced `rootAnchorCaptured=true`, `rootAnchorState='anchored'`, `rootIdentityVerified=true`.
- This is safe rather than a false attribution: the root is an unreaped Popen child at the poll check and, as a zombie, still pins the PID and PGID against reuse; its `lstart` still identifies the original process. A same-PGID live survivor is correctly classed as an owned member, and when the zombie is later reaped with no live members the anchor clears to `verified_empty` with status `ok` only because the group is actually empty at that snapshot. It does not bypass reuse revocation for a different visible leader start, and it does not create ownership from numeric membership alone.
- README lines 433-435 / plan lines 880-882 say identity is recorded only from a successful snapshot while `proc.poll() is None` confirms the root live. That remains true of the liveness check; future wording could say a row may be the unreaped zombie of that same original root if it exits between the two calls. No code change is warranted for Round-12.

### P3-2. `observation_failed` is the initial final-probe failure on the normal-exit path; later cleanup-probe failure reports `termination_failed`

- README lines 445-447 (and matching plan lines 892-894) say a final probe failure is `observation_failed`.
- In `supervise_process`, the normal-exit initial `_live_owned_targets` failure (`runtime_witness_runner.py:1440-1445`) sets `observation_failed`. If that probe succeeds with observed residual targets and a **subsequent** probe fails during `_wait_until_gone`/cleanup, the run ends `termination_failed` (`:1462-1464`) or `termination_failed` for unconfirmed forced cleanup (`:1426-1427`), not `observation_failed`.
- This is fail-closed either way and does not overstate cleanup. It is a wording nuance only; code inspection, not a real-process repro, underlies this note.

### P3-3. Transient excluded-artifact state during official emission (not a tracked-product or closure finding)

- At about 21:56 ET, with `PYTHONPATH=<worktree>/python/src`, the four docs/matrix modules reported **5 failed, 111 passed**: the stale excluded manifest still had the old hash for `EV-RUNTIME-F01-ARMS.json`, making two claim tests and three gate tests red; the excluded sidecar was also still the prior-generation snapshot.
- On rerun at about 22:04 ET after the manifest was refreshed, the same four modules reported **2 failed, 114 passed, 1 third-party anyio warning in 21.69s**. Only the two sidecar-binding tests remained red (`test_claim_matrix.py:1077` and `:1286`): the excluded `docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json` was still modified 16:42:55 with the historical plan revision-11 code binding (`sourceTreeSha256` `987cdd6f…`, `fileCount` 345, receipt hash `a5b63d49…`, `finalEvidenceAudit` round9), while the freshly emitted excluded F01 receipt is hashed `082137c2…`, records baseline fingerprint `34aeb6d0…` / 345 and 801 matched predicates, and the refreshed manifest now passes the gate-matrix checks.
- This is the expected transitional state of excluded artifacts during the concurrent official Round-12 emission/rebind. The assignment explicitly makes mid-run official emission non-oracle, and docs/platforms/dsh.md lines 551-555 make the sidecar binding conditional (`when current`, plan revision 14 and the matching `final-round12-…` audit run). Lead should ensure the final rebind/audit is complete and rerun these tests after it settles; I make no closure or sidecar certification. I saw no tracked docs/governance defect here.

## Evidence and analysis

### 1. Frozen source and scope confirmed

- `git rev-parse HEAD` = `44939602ba77926e36e40c41cbca3a297f8a9c55`; `git status --porcelain=v1` showed only the untracked closure docs and the excluded `docs/review/dsh-parity-remediation-2026-12-17/` review/evidence tree (no tracked edits).
- Round-12 diff `73550b8..HEAD` touches README, claim-matrix, gate-matrix, plan, docs/platforms/dsh.md, four docs/matrix tests, `test_parity_runtime_witnesses.py` (+709), and `runtime_witness_runner.py`. No adapter source, hook, or worker code is changed in this range, which corroborates that earlier-round consent/pwsh/worker protections remain the landed code rather than being rewritten here.
- Governance JSON diffs are limited to Round-12 witness/promotion wording and the three `honestLimit` fields `event.agent.stop`, `control.tool.veto`, `control.turn.block` (root-group status, diagnostics, candidate inventory, transient/early-exit and bounded TOCTOU limits). No unrelated claim was upgraded.

### 2. Runner ownership, reuse revocation and signal safety (source review)

- **Capture only under liveness check and successful snapshot:** `runtime_witness_runner.py:992-1043`. Snapshot failure increments errors, preserves `last_error`, returns `None`; poll status/exception (`root_was_live=False`) returns rows without any new root/descendant/anchor discovery (`:1015-1020`). A retained identity never revives after reap. Captured root requires `pid == pgid == root_pid` and a ps-start. Detached anchors are only recorded for an observed descendant row that is itself the group leader (`pid == pgid`, with guards against own group/own pid/root).
- **Root ownership fails closed:** `_live_owned_targets` (`:1073-1162`) refuses root ownership unless `root_pid > 1`, not own group/own pid, a captured `root_start`, and not `root_revoked`. A visible root PID with a different start anywhere in the snapshot revokes immediately (`:1109-1112`). With no matching live leader and no live group members after root exit, the anchor clears to `verified_empty`. Numeric membership alone when `root_start` was never captured or is revoked adds nothing.
- **Detached group anchors revalidate:** exact pid+start identities may be signalled individually. A verified live detached leader refreshes its anchor; engaged groups are expanded only under an anchor matching current evidence (`:1131-1161`); a differing start discards the engaged group and anchor, and a successful snapshot with no live member clears it. Unrelated same-PGID members do not confer ownership. A still-anchored group with a live zombie/absent original leader may retain group ownership while live members remain — intentional and documented, because kernel PGID reservation still applies.
- **No numeric PGID fallback:** `_signal_owned_targets` (`:1188-1226`) signals only `_live_owned_targets` output when the probe succeeds. Forced fallback is gated by `fallback_root and not tracker.root_revoked`, a fresh `proc.poll() is None`, and `root_pid > 1` / not own pid; it calls `os.kill(root_pid, sig)` individually and never adds the root to groups. If the probe fails, no `killpg` occurs; if the root already exited/reaped or is visibly mismatched, fallback is skipped. Fallback is never requested on the normal-exit residual path (`:1451,1454`).
- **Target guards:** `_signal_targets` (`:1229-1249`) skips PGIDs <= 1 and our own PGID and PIDs <= 1 and our own PID; only `ProcessLookupError`/`PermissionError` are swallowed. `_wait_until_gone` (`:1252-1263`) returns true only when a successful probe yields no verified live groups/PIDs and `proc.poll()` confirms reap.
- **Status and timeout/output-limit correctness:** forced path `:1401-1436`: while target disappearance or reap is unconfirmed → `termination_failed`; confirmed root reaped/killed but never anchored or revoked → `root_group_unverified` with `groupGone=false` (even though direct fallback may have reaped the root); only a verified anchored cleanup can yield `output_limit` or `timeout`. Normal exit `:1438-1482`: initial probe failure → `observation_failed`/`groupGone=false`; anchored observed residual cleaned → `residual_children`; verified empty → `ok`; never-verified/revoked → `root_group_unverified`/`groupGone=false`, with `verifiedResidualTargetsGone` distinct when targets disappeared. `timedOut` is true only for `inactivity`/`hard_ceiling` (`:1502`); `output_limit` overflow has `timeoutReason='output_limit'`, `timedOut=false`, status `output_limit` only when cleanup is verified, otherwise fail-closed. `treeSnapshot` (`:1407-1414`) is documented and worded as candidate inventory only.
- **Diagnostics:** `_record_root_verification` (`:1165-1185`) sets `rootIdentityVerified` true only for captured-and-not-revoked, reports `rootAnchorState` (`never_verified`, `anchored`, `verified_empty`, `revoked`), and fills `rootUnverifiedReason` (`transientSnapshotOrFastExit` vs `rootIdentityMismatchRevoked`) plus residual `observationError`. This matches the README/docs/plan tables as qualified by P3-1/P3-2.

### 3. Independent adversarial probes (author-independent, non-invasive)

I wrote and ran `/tmp/r12s/probe_ownership.py` against the frozen runner module, mocking snapshots and replacing `os.kill`/`os.killpg` with recorders/assertions so no real signal was sent. Exit 0; observed results:

| Probe | Observed result |
|---|---|
| Never-anchored root after first-snapshot failure; later same-PGID live survivor | Targets groups=[], pids=[]; `rootIdentityVerified=false`, state `never_verified`, reason `transientSnapshotOrFastExit`, original `observationError` preserved; forced SIGKILL fallback with poll non-None dispatched nothing (zero kill/killpg calls). |
| Previously anchored root, new unrelated leader start while fake proc claims live, forced SIGTERM fallback | `root_revoked=true`, state `revoked`, reason `rootIdentityMismatchRevoked`, verified false; targets empty and fallback dispatched nothing; no kill/killpg calls. |
| Anchored detached group PGID reused by new leader (different start) plus new member | Targets empty; engaged group removed and group anchor removed. |
| Anchored detached group with live member, original leader now zombie vs absent | Both retained group ownership: groups=[original PGID], pids=[live member]; SIGTERM recorded killpg(group) and kill(member). Shows intended cleanup survives observed leader exit only under intact anchor. |
| Forced fallback with snapshot failure while root still live | One individual PID SIGKILL recorded; killpg forbidden/not called. |
| Root exits to zombie between poll None and ps row | Anchored/verified; analyzed as safe P3-1 wording note. |

### 4. Prior-round controls remain intact (fresh targeted tests on frozen HEAD)

Ran from `<worktree>/adapters/dsh`: `node --test test/tool_normalization.test.js test/worker_socket_path.test.js test/catalog_alias.test.js` → **74 tests, 74 pass, 0 fail, 0 skipped, 14.0s** (exit 0).

- **Round-10 nested AskUserQuestion descriptor snapshots/raw answer identity:** `tool_normalization.test.js:2779,2820,2862,2927,2982,3091,3155` cover nested index accessors never invoked, toggling/throwing getters never escape pre/post, proxy/exotic/sparse/extra-symbol rejection, frozen null-proto plain JSON controls keeping pinned mint/no-mint truth, and duplicate/unknown/malformed raw answer IDs minting/using nothing while distinct known IDs approve. Earlier whole-bundle/duplicate identity/offered-label projection tests (`:1678-2445`) also passed.
- **Strict native pwsh foreground normalization/retirement:** `tool_normalization.test.js:170,210,699` passed — canonical Bash + native pwsh only, closed foreground success shape, malformed/uncertain/legacy flat remain wrapped and keep the token; affirmative foreground success retires; alias controls (`catalog_alias.test.js`) confirm `pwsh→Bash` mapping and reject retargeting.
- **Worker AF_UNIX preflight:** `worker_socket_path.test.js:143,189,226,292,337` passed — overlong derived/configured roots refused before filesystem changes, UTF-8 byte length including NUL counted, typed `WORKER_SOCKET_PATH_TOO_LONG` propagated once as non-retryable start failure, `retryStale` never retries the refusal while short roots and genuine stale retries still work; real bind probe confirms platform boundary.
- Docs claims for these preserve the scoped limits: descriptor-only consumed-structure guarantee (not universal deep clone), no live desktop/model proof, and production overlong-path fail-closed behavior (dsh.md 534-564, README 422).

### 5. Docs, Revision 14 and truth reconciliation

- Read README lines 415-495, docs/platforms/dsh.md lines 505-583, plan Revision 14 §23 lines 865-953, and governance diff. Controlling language consistently names **inactivity, hard ceiling and output-limit overflow** for forced live-root individual-PID fallback; no controlling timeout-only or whole-tree-containment overclaim remains. Root state definitions, revoked reason, verified-empty normal-exit nuance, `root_group_unverified`/`groupGone:false` behavior, `observation_failed`, candidate-inventory disclaimer for `treeSnapshot.groups`, and bounded limits (between-sample detached orphans, transient/early-exit quiet same-group survivor, verified-empty-then-PGID-recycle same-PGID visible members indistinguishable under portable ps/killpg, one-second textual `lstart` not pidfd/cgroup) all match code inspection.
- Plan §23 explicitly treats prior official generations as superseded and only a final emitted-and-audited Round-12 generation on exact frozen source as current proof; it asserts no prospective commit/hash. Dated owner observations (39-test Round-11 timing, Round-9 482 Node) are labeled historical/scoped, not current evidence; I do not rely on them for my verdict. My fresh module run below is review evidence, not official eligibility evidence.
- Round-12 module test additions (`test_parity_runtime_witnesses.py:1397-1664`) exercise never-anchored/cleared distinction, controlled real transient first-sample failure with early exit producing `root_group_unverified` and leaving the unowned survivor alone before test cleanup, real output_limit with snapshot unavailable performing direct-PID fallback only and reporting fail-closed `termination_failed`, and anchored normal exit cleaning an unobserved same-group survivor truthfully as `residual_children`/`verified_empty`.

### 6. Test runs

| Command (frozen worktree) | Result |
|---|---|
| `python3 -m pytest -q python/tests/test_parity_runtime_witnesses.py` | **43 passed**, 1 third-party anyio PytestRemovedIn10Warning, **167.33s**, exit 0 (fresh independent run). |
| `PYTHONPATH=<worktree>/python/src python3 -m pytest -q python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_evidence_ledger.py` (first at ~21:56 ET) | 5 failed, 111 passed, 10.77s — stale excluded manifest/sidecar during official emission (see P3-3). |
| Same four modules rerun at ~22:04 ET after manifest refresh | 2 failed, 114 passed, 1 third-party warning, 21.69s — only the two excluded sidecar-binding assertions awaiting Round-12 rebind (P3-3). |
| `node --test test/tool_normalization.test.js test/worker_socket_path.test.js test/catalog_alias.test.js` (in adapters/dsh) | 74 tests, 74 passed, 0 failed, 0 skipped, 14.0s, exit 0. |
| `python3 /tmp/r12s/probe_ownership.py` | exit 0; probe outcomes in §3. |

## Residual risks and handoff

- Independent review does not replace the official emission/audit or final sidecar rebind. The two claim-matrix red assertions are excluded-artifact transition state and must be green after the final rebind before the lead treats the supplementary witness snapshot as current.
- The disclosed limits are real and remain: portable ps lstart one-second identity, between-sample detachment, early-exit transient quiet survivor (reported non-ok `root_group_unverified`, not proof of cleanup), and recycled-PGID indistinguishable-group window. No universal containment or absolute reuse immunity is warranted by Round-12.
- P3-1/P3-2 are optional wording refinements only; neither produces an unsafe signal or false success. No P0/P1/P2 findings. Review artifact is excluded under the assigned reviews path only.
