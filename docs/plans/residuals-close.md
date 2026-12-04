# Residuals close — completion plan for every declared residual

Status: landed 2026-12-04 — executed by PRs #20–#24 and released as `v0.7.0` (PR #25 → `129f2ed`; tag `v0.7.0`); the row flips and declarations this plan specified are in `docs/roadmap.md`.
Sources: `docs/roadmap.md` residual rows (lines 110-126, verified on `48e7e6a`); the cited code/tests/lanes re-read on that head; `docs/architecture/p1-event-memory.md` (§3.2 mirror module, §4.5 race table row); `docs/review/p5-platform-generality.md`; `tools/lifecycle-lane.sh`; prior plan docs for format (`docs/plans/p2-enforcement-scope.md`, `p3-state-contract.md`).

## 1. Method and acceptance rule

Every residual was re-checked against the current tree, not against its row text. A residual flips only under one of two closures:

- **FIX** — the defect is repaired and a named witness (test/lane) fails on the pre-fix tree and passes after it.
- **DECLARE** — the residual is a host/vendor limitation; the docs state the limitation precisely with a reproducible evidence statement (observed ratio/path), and the row flips to `DECLARED` naming that evidence. A declaration is not a fix and must not claim one.

Classes: **FIXABLE NOW** (small, test-backed, no open decision), **FIXABLE WITH DESIGN** (needs a lead decision recorded first), **DECLARE-WITH-EVIDENCE** (limitation documented with reproducible evidence).

Verified-on-`48e7e6a` note for G-41: the false-premise code comment has already been corrected in `adapters/dsh/lib/tools.js:83-95` ("NOT MAPPED, DELIBERATELY, PENDING G-41") and the JS test comment at `adapters/dsh/test/event_coverage.test.js:942` now states the store does move the status. The map still omits the actions; what remains is the decision and its consumer proof.

## 2. Summary

| ID | Claim (short) | Class | Effort | Risk | Batch |
|---|---|---|---|---|---|
| G-45 | off-mode install emits `enforceGates:` (YAML null); bridge expects an array | FIXABLE NOW | S | L | PR-1 install |
| G-46 | installer lacks `pact mode`'s symlink resolver; cycle raises raw OSError, dangling materialised | FIXABLE NOW | M | M | PR-1 install |
| G-44 | reinstall recomputes mode/enforceGates from flags, silently reverting `pact mode` edits | FIXABLE NOW | M | M | PR-1 install |
| G-48 | catalog enum checks call set membership on non-strings; `[]` raises TypeError instead of `catalog_schema_invalid` | FIXABLE NOW | S | L | PR-2 proofs |
| G-39 | `blocked_by`→`addBlockedBy` alias and post-path `status` alias have no parity witness | FIXABLE NOW | S | L | PR-2 proofs |
| G-43 | real-engine PreToolUse test false-reds under `PACT_DISPATCH_VARIETY_MODE=shadow` | FIXABLE NOW | S | L | PR-2 proofs |
| G-49 | mirror read path follows symlinked components; no doctor mirror-integrity check | FIXABLE NOW | M | M | PR-3 mirror |
| G-53 | sync script writes manifest before pin rewrite (stale pact block) and never harvests baselines | FIXABLE NOW | M | M | PR-4 sync |
| G-33 | two-writer mirror window (bridge vs vendored back-write; mode/umask) | FIXABLE WITH DESIGN | M | M | PR-3 mirror (after ruling) |
| G-40 | `owner` unscoped: `set_dependencies`+`owner` composite denies at the real gate | FIXABLE WITH DESIGN | M | M | PR-5 gates |
| G-41 | release/reassign status map deliberately omitted; decision + consumer proof pending | FIXABLE WITH DESIGN | S/M | L | PR-5 gates |
| G-50 | vendored emitter suppresses without retry when the session context is unpersisted | DECLARE-WITH-EVIDENCE | S | L | PR-6 declare |
| G-51 | headless SessionEnd delivery is at-most-once (observed 0/4 and 1/4) | DECLARE-WITH-EVIDENCE | S | L | PR-6 declare |
| G-52 | CI bash sandbox cannot reach compat-#4 agent-memory address (ENOENT; desktop works) | DECLARE-WITH-EVIDENCE | S | L | PR-6 declare |

## 3. Per-residual sections

### G-45 — off-mode `enforceGates` is a YAML null

- **Claim.** `pact install dsh --mode off` can emit an empty `enforceGates:` list; `normalizeConfig` requires an array, so the supported off-mode install may fail the bridge at load.
- **Verified 48e7e6a.** `install/modes.py:render_managed_block` always emits the `enforceGates:` header and then appends only real entries — with an empty list it emits a header with no items, i.e. YAML null. DSH's loader null handling is unverified in the row; the fix removes the ambiguity regardless.
- **Closure evidence.** Off-mode block renders `enforceGates: []` (or omits the key); a test parses the rendered block and asserts a list; an install → bridge-config load test proves the profile loads with off mode.
- **Files.** `python/src/pact_harness/install/modes.py`, `python/src/pact_harness/install/dsh.py`, `python/tests/test_install_dsh.py` (and the mode-table renderer tests if shared).
- **Effort/risk.** S / L. **Order.** First in PR-1 (smallest, unblocks the off-mode path).

### G-46 — installer lacks the symlink resolver

- **Claim.** `pact install` does not share `pact mode`'s symlink resolver: a cyclic profile link raises a raw `OSError` traceback while `pact mode` refuses it cleanly; a dangling link is materialised; uninstall on a cycle silently skips; the read-only refusal names the link path while reporting the target's mode.
- **Verified 48e7e6a.** `install/modes.py` has `_resolve_write_target` (used by `pact mode` at :252 and :501) and `install/dsh.py` has no use of it; the installer's profile write path is the cited raw-OSError site.
- **Closure evidence.** Install/uninstall route every profile write through the resolver; a cycle is refused with the same clean class `pact mode` uses; a dangling link is refused, not materialised; tests for cycle, dangling and read-only cases; the refusal names the resolved target when it differs.
- **Files.** `python/src/pact_harness/install/dsh.py`, `python/src/pact_harness/install/modes.py` (reuse), `python/tests/test_install_dsh.py`.
- **Effort/risk.** M / M. **Order.** Second in PR-1.

### G-44 — reinstall reverts mode/enforceGates

- **Claim.** Re-running `pact install dsh` preserves an edited `gates:` table (F1) but recomputes `mode`/`enforceGates` from the install flags, so `pact mode --all enforce` followed by a plain reinstall silently reverts both.
- **Verified 48e7e6a.** `install_dsh` derives `mode` and `gates` from arguments/defaults each run; the F1 fix preserved only the per-gate table.
- **Closure evidence.** Reinstall keeps the existing block's `mode`/`enforceGates` unless an explicit flag (`--force`/`--reset`) changes them; a reinstall-preservation test mutates the block via `pact mode`, reinstalls plainly, and asserts the edit survives; the escape flag still resets.
- **Files.** `python/src/pact_harness/install/dsh.py`, `python/src/pact_harness/install/modes.py`, `python/tests/test_install_dsh.py`.
- **Effort/risk.** M / M. **Order.** Third in PR-1 (depends on the resolver reuse from G-46 for the same write path).

### G-48 — catalog enum guards

- **Claim.** `conformance/catalog.py` enum checks assume strings: a malformed row with `"channel": []` (or non-string `policy`/`availability`/`evidence`) raises `TypeError` instead of `catalog_schema_invalid`.
- **Verified 48e7e6a.** `CHANNELS`/`POLICIES`/`AVAILABILITY` are frozensets and `_validate_row` does `if channel not in CHANNELS` — an unhashable list raises TypeError before the failure can be reported.
- **Closure evidence.** Type-check each enum field before membership; malformed-row cases assert `catalog_schema_invalid` (no traceback) for list/dict/int values on every enum field; existing valid rows unchanged.
- **Files.** `python/src/pact_harness/conformance/catalog.py`, the catalog test module (`python/tests/test_catalog*.py`).
- **Effort/risk.** S / L. **Order.** First in PR-2.

### G-39 — real-hook parity asymmetry

- **Claim.** The JS engine test drives a real `tool.pre` frame through the real `handoff_ordering_gate`, but the `blocked_by`→`addBlockedBy` alias is not driven through the gate, and no test drives a `team_task_update` post frame through `events.toolEvent` — the completion `status` alias's post-path is unwitnessed.
- **Verified 48e7e6a.** `python/tests/test_task_gate_vocabulary.py` drives the real gate for translated `team_task_update` PreToolUse completion (:327), but no alias-through-gate case and no post-path case exist; `adapters/dsh/test/wire.test.js` exercises `events.toolEvent('tool.post')` for other tools only.
- **Closure evidence.** Python-level PreToolUse parity proof that the fixed `blocked_by` alias (scoped to create/set_dependencies) runs through the real `handoff_ordering_gate` and is silent, with a pre-fix composite liveness control that denies; a JS post-path witness (`events.toolEvent('tool.post')` for a `team_task_update` completion) proving the `status` alias reaches the post frame.
- **Files.** `python/tests/test_task_gate_vocabulary.py`, `adapters/dsh/test/wire.test.js`.
- **Effort/risk.** S / L (test-only). **Order.** Second in PR-2.

### G-43 — engine test env hermeticity

- **Claim.** The real-engine PreToolUse test is not hermetic against `PACT_DISPATCH_VARIETY_MODE`: with the gate's own recommended `shadow` the liveness control cannot see a deny and the test false-reds.
- **Verified 48e7e6a.** The B1 end-to-end test (`adapters/dsh/test/event_coverage.test.js:1073+`) relies on the deny branch; nothing in its worker env pins or clears the variable.
- **Closure evidence.** The test sets `PACT_DISPATCH_VARIETY_MODE=deny` (and clears other `PACT_*` overrides) in the worker env; it passes with a foreign value exported in the parent shell and fails if the deny gate is disabled.
- **Files.** `adapters/dsh/test/event_coverage.test.js` (env helper if shared).
- **Effort/risk.** S / L. **Order.** Third in PR-2.

### G-49 — mirror read path symlink and doctor check

- **Claim.** Mirror read paths still follow a symlinked `tasks`/`tasks/<team>` component (write/remove refuse since P3); a symlink could feed the bridge wrong task data. No `pact doctor` check verifies the mirror directories are real directories.
- **Verified 48e7e6a.** `adapters/dsh/lib/tasks.js` refuses symlinked components on write/remove (:92-128, :259-277) but `readTaskFile` (:135) resolves through `taskFilePath` without the refusal; no mirror-integrity doctor line exists.
- **Closure evidence.** Read path refuses (or empty-reads) a symlinked `tasks`/`tasks/<team>` component with a logged reason; a doctor check reports the mirror root/team dirs as real directories (and fails the check on a symlinked component); tests for read refusal and doctor output.
- **Files.** `adapters/dsh/lib/tasks.js`, the doctor command module, `adapters/dsh/test/*`, `python/tests/test_doctor*` (whichever owns the mirror line).
- **Effort/risk.** M / M. **Order.** First in PR-3 (independent of G-33).

### G-33 — two-writer mirror window (design)

- **Claim.** The mirrored task file is a two-writer contract: bridge and vendored hooks both whole-file rewrite with `.tmp`+rename, so a back-write racing a board mirror can drop either side's last update, and a vendored back-write recreates the file under the hook umask (0644 vs the bridge's 0600).
- **Verified 48e7e6a.** `adapters/dsh/lib/tasks.js` writes atomically with `.tmp`+rename and a strict mode; the vendored writers are cited in the row; the design records the race table row ("Two bridge processes race a completion… differing-content duplicate reported as a known limitation", `docs/architecture/p1-event-memory.md:224`) — the row's §4.5 pointer is stale and should be corrected.
- **Decision needed before fixing** (see §6): ownership/locking rule vs declared window. Options: (A) board-SSOT + mirror write-through with a merge-on-write rule (re-read before write, keep board fields on conflict); (B) a lock file around mirror writes (bridge only — vendored writers stay lockless, so this narrows the bridge-vs-bridge case only); (C) declare the window as a known limitation with the interleaving test proving the board remains SSOT and the mirror self-heals on the next write.
- **Closure evidence.** A forced-interleaving test that demonstrates the chosen rule (no lost board update; mirror converges on the next write) and a file-mode assertion; the design record and roadmap pointer updated.
- **Files.** `adapters/dsh/lib/tasks.js`, `adapters/dsh/test/tasks.test.js`, `docs/architecture/p1-event-memory.md`, `docs/roadmap.md` (pointer fix).
- **Effort/risk.** M / M. **Order.** After the G-49 read-path fix in PR-3 (same module, but separate PR if the ruling lands later).

### G-53 — sync script manifest ordering and corpus harvest

- **Claim.** `tools/sync-upstream.sh` regenerates the surface manifest before rewriting the pin, so the manifest keeps the old pact block and the manifest-vs-tree test fails; it replays the corpus but never harvests baselines (an absent baseline is skipped, so replay can be vacuous).
- **Verified 48e7e6a.** The script's step list and body regenerate the manifest at step 3 and rewrite the pin at step 5; the replay step only reads `harness/corpus/pact-<old>.json` and never harvests a new baseline.
- **Closure evidence.** The script re-inspects the manifest after the pin rewrite (or orders the steps so the manifest reflects the new pin); it harvests the verdict baseline (and the upstream parity corpus when the recorder is available) into the sync branch; a regression test simulates a sync and asserts the manifest's pact block equals the pin and a baseline file exists.
- **Files.** `tools/sync-upstream.sh`, a new sync regression test (`python/tests/test_sync_upstream.py` or the tools test home), `docs/roadmap.md` row.
- **Effort/risk.** M / M. **Order.** First in PR-4.

### G-40 — owner scoping (design)

- **Claim.** `blocked_by` is DSH's complete list while Claude's is a delta; PR #6 narrowed the alias, but `owner` is still unscoped — a schema-legal `set_dependencies`+`owner` call discards the owner in the store while the frame carries owner+addBlockedBy, which `handoff_ordering_gate` treats as dispatch wiring and denies; `task_lifecycle_gate` E1 also arms a phantom owner watch.
- **Verified 48e7e6a.** `adapters/dsh/lib/tools.js:130` records the owner+addBlockedBy composite in the alias comments; the composite signature is in `vendor/pact-plugin/pact-plugin/hooks/shared/dispatch_helpers.py:319-328`; the gate denial is reproducible per the row.
- **Decision needed** (see §6): scope `owner` by action (keep for `reassign` and `create` where PACT's wiring is canonical) or state the deliberate exception.
- **Closure evidence.** The chosen rule implemented in the bridge alias; a live composite call proves the fixed frame is silent (and the pre-fix composite still denies, as the liveness control); `handoff_ordering_gate` promotion is then safe to evaluate.
- **Files.** `adapters/dsh/lib/tools.js`, `adapters/dsh/test/*` (engine probe), possibly `python/tests/test_task_gate_vocabulary.py`.
- **Effort/risk.** M / M. **Order.** PR-5 after the ruling.

### G-41 — release/reassign status semantics (design)

- **Claim.** The action→status map omits `release` and `reassign` while DSH sets `pending` on release and `in_progress` (owner) / `pending` (no owner) on reassign; the comment and a JS test asserted the false premise; `task_lifecycle_gate.py:3110-3136` only extends background records on `in_progress`.
- **Verified 48e7e6a (partial progress).** The false-premise comment is already corrected in `tools.js:83-95` ("NOT MAPPED, DELIBERATELY, PENDING G-41") and `event_coverage.test.js:942` records that the store does move the status. The map still omits both actions; no consumer proof exists yet.
- **Decision needed** (see §6): map honestly, or keep the omission and state it with the consumer cited.
- **Closure evidence.** If mapped: `release`→`pending`, `reassign`→`in_progress` (owner) / `pending` (no owner), plus a test proving which vendored read site keys on it (`task_lifecycle_gate.py:3110-3136` background-record extension). If declared: the comment/test name the deliberate omission and cite the consumer, and the row flips to DECLARED (not DONE).
- **Files.** `adapters/dsh/lib/tools.js`, `adapters/dsh/test/event_coverage.test.js`, `docs/roadmap.md`.
- **Effort/risk.** S/M / L. **Order.** PR-5 after the ruling.

### G-50 — emitter suppresses without retry (declare)

- **Claim.** The vendored `agent_handoff` emitter suppresses without retry when a hook evaluates before the session context is persisted; the bridge's deferred dispatch fixes the known first-adoption path, but any future unpersisted-context path loses the emit.
- **Verified 48e7e6a.** The bridge documents the residual at `adapters/dsh/index.js:811-816` and :1769 and defers the known path; the emitter itself is vendored and cannot be edited (vendor policy).
- **Closure evidence (declaration).** Roadmap row states the limitation with the two facts: the emitter's suppress-without-retry behavior (cited at the vendor hooks) and the bridge mitigation (deferred dispatch at the named call sites); optional small follow-up: a doctor line that surfaces context-missing dispatch suppression. No product fix is claimed.
- **Files.** `docs/roadmap.md`, optionally the doctor module if the visibility surface is taken now.
- **Effort/risk.** S / L. **Order.** First in PR-6 (declare batch).

### G-51 — headless SessionEnd at-most-once (declare)

- **Claim.** At headless DSH disposal the real SessionEnd/`cleanup_summary` delivery is at-most-once: two identical lane runs observed 0/4 and 1/4 session-journal deliveries (event lost, not late; a 15 s settle cannot recover it), so the worktree/cleanup witness can be absent.
- **Verified 48e7e6a.** `tools/lifecycle-lane.sh:50-51` and :520 already declare the at-most-once contract with the observed ratio — the evidence statement exists; the root cause is host disposal timing.
- **Closure evidence (declaration).** Roadmap row flips to DECLARED naming the lane declaration and the two observed ratios; the lifecycle lane keeps declaring it (no flake). A bounded shutdown drain is a host change and is explicitly out of scope.
- **Effort/risk.** S / L. **Order.** Second in PR-6.

### G-52 — CI bash sandbox vs compat #4 (declare)

- **Claim.** The DSH bash tool's Linux CI sandbox cannot reach the compat-#4 agent-memory address (`ENOENT` on a visible, provisioned path), so an agent on the CI runner cannot append to its memory index through bash; desktop works. The lifecycle lane falls back to a scripted append at the same address and names it.
- **Verified 48e7e6a.** `tools/lifecycle-lane.sh:795` names the compat-#4 address in the fallback path; the limitation is CI-only and the desktop route works.
- **Closure evidence (declaration).** Roadmap row flips to DECLARED with the ENOENT path, the lane's named fallback route, and the desktop-works fact; the nightly model lane records which route it used. Widening the CI sandbox is a host/CI change and is out of scope.
- **Effort/risk.** S / L. **Order.** Third in PR-6.

## 4. Ranked execution order (batched to minimize PR cycles)

1. **PR-1 — install/mode (G-45, G-46, G-44).** One PR touching `install/dsh.py`, `install/modes.py`, `test_install_dsh.py`; order G-45 → G-46 → G-44 (smallest to largest; G-44 reuses the G-46 resolver path). Effort M total, risk M.
2. **PR-2 — proofs (G-48, G-39, G-43).** Two small test/data changes and one test-env fix; G-48 first (single module), then G-39 (two test files), then G-43 (env pin). Effort S total, risk L.
3. **PR-3 — mirror (G-49, then G-33 after ruling).** G-49 read-path + doctor check first (independent); G-33 lands after the ownership decision, same module but a separate PR so the ruling does not block G-49. Effort M + M.
4. **PR-4 — sync tooling (G-53).** Script ordering + harvest + regression test. Effort M, risk M.
5. **PR-5 — gate semantics (G-40, G-41).** After the two rulings; both are bridge-alias/gate-parity changes with engine probes. Effort M total, risk M.
6. **PR-6 — declarations (G-50, G-51, G-52).** Docs-only roadmap amendments with evidence pointers; no product code. Effort S total, risk L.

Rationale for the order: the first two PRs are small and decision-free (fast, low-risk closure of 6 residuals); PR-3 is the security-relevant mirror class; PR-4 is tooling with no runtime risk; PR-5 depends on lead decisions; PR-6 is docs-only and can run any time — doing it first gives immediate declared-with-evidence closure for the three host/vendor limits.

## 5. The 3 items to cut or declare first

1. **G-51 — declare.** Host disposal timing is not fixable in-repo; the lane already carries the reproducible ratio (0/4, 1/4). Declaring it removes a blocker that no amount of local work can close.
2. **G-52 — declare.** The CI bash sandbox is a host/CI constraint (desktop works; the lane's fallback is named). Widening it is outside the harness's code.
3. **G-50 — declare.** The emitter is vendored; the bridge mitigation and the residual are already documented at the call sites. A doctor visibility line is a cheap optional follow-up, but the limitation itself is not ours to fix.

These three can close in one docs PR with precise evidence statements, leaving the 11 code/test items to the ranked batches.

## 6. Decision questions for the lead

1. **G-40 (owner scoping).** Options: (A) scope `owner` to `reassign` and `create` (keep the canonical wiring; non-wiring actions drop it) — recommended; (B) scope to `reassign` only; (C) declare the deliberate exception and keep the live composite denial (no change; blocks `handoff_ordering_gate` promotion). All three need the live composite probe as the witness.
2. **G-41 (release/reassign status).** Options: (A) map both honestly (`release`→`pending`; `reassign`→`in_progress`/`pending`) and prove the `task_lifecycle_gate` background-record consumer; (B) keep the omission and flip the row to DECLARED with the corrected comment/test and the consumer cited — recommended if the consumer's behavior is undesirable; (C) map only the action with a proven reader. The row's own remedy allows either; the plan needs one ruling to pick the witness.
3. **G-33 (two-writer mirror).** Options: (A) board-SSOT merge-on-write rule (re-read before write; board wins conflict) — recommended; (B) a bridge-only lock file (narrows bridge-vs-bridge only; vendored writers stay lockless); (C) declare the window with the forced-interleaving test proving the mirror self-heals and the board stays authoritative. All three close the row; (A) is the strongest honest closure.
4. **G-50 (if the declaration should wait for the doctor surface).** Declare now, or add the cheap doctor line in the same PR-6 and then declare? Recommended: declare now; the doctor line is a follow-up, not a closure condition.

## 7. Residual-close acceptance

- A FIX row flips to DONE only when its named witness fails on the pre-fix tree and passes after, and the roadmap row names the witness/PR.
- A DECLARE row flips to DECLARED (not DONE) with the evidence statement (ratio/path/route) and the file that records it; the residual list keeps it out of the "will fix" set.
- No row flips on a docs edit alone unless the class is DECLARE-WITH-EVIDENCE.
- Each closing PR names its residual id(s), the witness, and the pre-fix failure evidence in the PR body.
