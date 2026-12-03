# P4 — lifecycle parity: review record

Status: review rounds complete on the pre-fix head `d14f90c`; the fix round and scoped delta verification run on the final head before merge. Artifact: PR #12 on `p4-lifecycle`, base `main` `aee07c4`.

## 1. The milestone

Design: `docs/architecture/p4-lifecycle.md` (accepted, R1–R6 ratified). Closes G-09 (teammate stop + wake), G-13 (worktrees, pause/refresh, resume recovery) and G-14 (agent-memory provisioning under P3's compat #4); G-51 is registered for the headless SessionEnd delivery gap the lane proved.

## 2. Architecture review (review-arch-p3, task-149)

No blocking findings. R1–R5 reproduce in code, tests and the real lane (tombstone-first classification, ancestor authority, atomic roster write, unconditional refusal, catalog binding; ledger fields/ordering; compat-#4 memory with no contract amendment; PreCompact declared and no invented compact; worktree authority). W-L1..W-L7 fire; W-L8 (close docs) was this record's set. Suggestions fixed: G-51 added to the design §9 and roadmap, the doctor's visibility wording, the branded-token `already_stopped` path, the name-matched-injection/audit-class wording, the W-L2 phrasing, and the design status/rulings.

## 3. Security / lifecycle review (review-security-p3, task-150)

**One blocker (fixed):** `provisionAgentMemory` followed a plantable symlinked persona component and chmod/wrote into the victim directory (P3 G-35 class). Fixed by lstat'ing the persona leaf, refusing a symlink, and chmod-ing only directories this call created (a legitimately symlinked agent-memory root still works; a pre-existing directory keeps the operator's mode).

Findings fixed in the same round: the wake ledger was one name-keyed file shared across sessions (session B's consumption could clear session A's unconfirmed wake) → per-team `wake-ledger-<team>.jsonl`; the non-resident stop path lacked an independent lead gate → lead-only; the per-assembly address was name-keyed enough for a nested native subagent to receive a sibling's address → gated on `roleOf === 'teammate'`; lane assertions were substring-based → JSONL parse with target/messageId matching and the stable refusal string; the isolation snapshot omitted the live agent-memory root → added; the contract now names the wake ledger (20 rows).

## 4. Test-integrity review (review-test-p3, task-151)

Suites RESOLVED (182 Node; 614 Python + 1 skip on both interpreters; 615 under the CI-like env). Witnesses bite for stop/refusal/authority, wake ordering (empty-name and running-inside-send cases), lead-vs-specialist address, memory perms/absent-only/traversal, the lane program (30/30 twice), the G-51 declared branch and the abort seam. Two gaps closed in the fix round: a tombstone re-recorded-member test (under the corrected membership-first rule a re-recorded LIVE member is stopped again — it is the non-member tombstone that must not be interrupted; the cold review reversed the earlier fresh-name-only rule) and a resolveName-UNAUTHORIZED propagation test. Header arithmetic corrected.

## 5. Cold diff-only review (agent-7)

**Two blockers (fixed), both reproduced:**
1. **The tombstone could never be lifted**, so a respawned same-named teammate was permanently unreachable — breaking the vendor's mandatory refresh→bootstrap secretary respawn. The design's fresh-name-only rule was **reversed**: membership decides — `recordMember` clears the tombstone, the send denial requires `tombstoned && !member`, and `stop_agent` interrupts a live member even with a stale tombstone.
2. **`stop_agent` swallowed every `resolveName` error except UNAUTHORIZED**, fabricating `already_stopped` and tombstoning a live teammate on an abort/transport error. Fixed: only the vendor's not-found signal maps to `already_stopped`; other errors surface as `STOP_AGENT_RESOLVE_FAILED` and never mutate the roster.

Suggestions fixed: one consumption now confirms one dispatch (id-authoritative, else oldest compatible; JS and Python aligned by cross-language parity tests); the doctor gates DSH lifecycle claims to the DSH adapter; the lane captures the pre-stop persisted roster (the vacuous empty-roster pass is gone), asserts the printed lifecycle line and binds the unconfirmed witness to `lane-idle` deterministically; the apply test redirects HOME (the suite had created two seed directories in the real `~/.claude/agent-memory` — verified as our seed and removed; the pre-existing indexes were untouched). Deferred residual: ledger growth/compaction (N2).

## 6. Evidence table (final head)

| Gate | Result |
|------|--------|
| Node suite | 182 passed |
| Python suites | 614 passed + 1 skip on 3.12.7 and 3.14.6 (615 under the CI-like env) |
| Lifecycle lane | 30 checks / 0 failed / 0 not run on two runs; abort seam exit 1 |
| Lane mutation battery | 7/7 mutants caught, 4/4 controls |
| Bridge mutation battery | 6 receipts (three B1 mutations bite only after the test was hardened) |
| CI | `g34`/`g11`/`g06`/`contract-and-pin` + the new `lifecycle-lane` on the final head (§7) |

## 7. Scoped delta verification (fix head `853cfec`)

- **Security (task-158):** B1 (symlink leaf/chmod), S1 (per-team ledger isolation), S2 (lead gate), S4 (temp-HOME + real-home canary) and the 20-row parity RESOLVED. **S3 NOT RESOLVED** — the per-assembly address was still name-keyed, and because `roleOf` maps `origin:'subagent'` to `teammate`, the ruled predicate admitted a nested native subagent with a colliding label. Fixed on the next head by gating on the origin, with a colliding-label test.
- **Test-integrity (task-159):** every scoped witness bit under its own mutation (tombstone re-recorded-member, resolveName-UNAUTHORIZED, one-consumption JS+Python parity, symlink-leaf refusal, per-team isolation, temp-HOME apply, lane roster/printed-line/lane-idle witness). Two doc nitpicks fixed.
- **Architecture (task-160):** design corrections, the 20-row contract (historical 19 refs only), the roadmap rows, dsh.md and the CHANGELOG RESOLVED in substance; doc-level items corrected on the next head (per-team ledger path in the design, roster+tombstone atomic vs inbox best-effort, the native/unmapped name-channel caveat, the non-resident lead-only rule, and the G-51 receipt wording).
- **Cold re-check (resume):** both blockers B1/B2 RESOLVED; S1/S2/S3/S4 and the contract RESOLVED with probes; the only residual is the lane's `lane-idle` timing assumption (see §8) and the conservative legacy-pairing edge (surfaces the unconfirmed dispatch rather than hiding it).

**CI note:** the first final-head CI run failed for real reasons — the doctor auto-detected `generic` on the CI runner (the DSH lifecycle block is adapter-gated by design) and the lane's memory-phase append was absent there. The tests and the lane were made explicit/hermetic on the next head; the corrected head's CI is the merge receipt.

## 8. Residuals

- **G-51**: headless SessionEnd/`cleanup_summary` delivery is at-most-once (the lane declares it with the delivery ratio).
- The stop is cooperative (a teammate inside one long tool call is not interrupted) and a tombstoned/live session lingers until session end (declared).
- The wake ledger is visibility, not delivery proof; its lead-name keying (`team-lead` vs `lead`) is declared.
- Ledger growth is unbounded and re-read per status event (N2, deferred follow-up).
- The GUI `clear`/`compact` SessionStart sources remain unverified and undepended-on; PreCompact stays declared unsupported.