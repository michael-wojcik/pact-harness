# P6 — independent TEST verification report

> TEST-phase deliverable for milestone P6. Verifier: `test-impl` (test-engineer),
> independent of the CODE HANDOFF prose — every conclusion below is re-derived from
> git state and real runs in this worktree.
> Tree: `/Users/mj/Sites/pact-harness/.worktrees/p6-dsh-integration`, branch
> `p6-dsh-integration`, **HEAD `eb3e56237335030463cb77168f1dce72010439ea`**
> (change set = `38b3b82` + `eb3e562`).
> Host: DSH **0.2.2-rc.5**; node v26.13.1; Python 3.14.6; pnpm 10.26.2; zstd 1.6.0.
> Run: 2026-12-05, one verification pass; mutation controls restored afterwards.
> **Result: PASS on every class-A/class-B item measured here**, with the class-C
> items named as unproven (never upgraded) and findings F1–F5 recorded below.

Working tree at start and end: `M docs/architecture/p6-design.md` — a **pre-existing**
one-line edit (C9-A1d witness wording, §5.5) that is not part of this verification;
it was preserved untouched. The only file this verification added is this report.
No commits were created (HEAD unchanged); no product edits were left behind.

---

## 1. Verdict table

| # | Item | Evidence (measured here) | Verdict | Artifact |
|---|---|---|---|---|
| 1 | Node adapter suite (full, once) | `env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/` → **tests 243, pass 243, fail 0** (duration ≈ 4.0 s) | **PASS** | run output |
| 2 | Python suite (full, once) | `PYTHONPATH="$PWD/python/src" python3 -m pytest python/tests -q` → **821 passed** (baseline re-pinned 2026-12-08 at `922e89e`; this round's own run measured 801 in 63.62 s), 1 unrelated warning (anyio CallSpec2) | **PASS** | run output |
| 3 | Conformance | `PYTHONPATH=… python3 -m pact_harness.cli conformance` → **48 checks across 24 frames; registrations 34/34 exercised; failures 0** | **PASS** | run output |
| 4 | Doctor (0 errors) + claim matrix + bundles | `doctor --adapter dsh --json` → **errors: []**; claim_matrix summary **rows 30 / claimed 23 / unproven 0 / declared-unsupported 7**, rungs **CP1 7, CP3 5, CP5 18**, CP6 0, profile `pact @ 0.2.2-rc.5, sdk-bindings`; `bundles = {plugin_market:false, plugin_manager:false, source:"services"}`; text block prints `claim matrix : 30 rows (23 claimed, 0 unproven, 7 declared-unsupported)…` and `bundles : plugin market declared, not mounted; plugin manager declared, not mounted (PACT never invokes it)` | **PASS** | `/tmp/p6-doctor.json` |
| 5 | Catalog truth | 64 rows; snapshot 52 names; `exit_plan_mode` row = `canonical ExitPlanMode, policy exempt, availability packaged, evidence source, nativeAsk true`; observed block has `captureScope: "sdk-bindings"`, `agentPreset: null` | **PASS** | `adapters/dsh/lib/tool-catalog.json` |
| 6 | Capture repair (class A) | `wire.test.js` "capture repair records the agent-scoped set on lead creation (P6-0)" and "a later record() cannot downgrade the agent-scoped capture (P6-0 precedence)" green; mutation M3 makes both red | **PASS** | test run + mutation log |
| 7 | G-16 defer rule (class A) | `native_ask.test.js` 7/7 cases green; `NATIVE_ASK_TOOLS` ↔ catalog `nativeAsk` binding green both directions; mutations M2/M4/M5 make the intended cases red | **PASS** | test run + mutation log |
| 8 | C9 co-existence (class A) | `c9_coexistence.test.js` C9-A1a..d green | **PASS** | test run |
| 9 | Class-B host lane (both legs) | `tools/p6-host-lane.sh` → **15 checks — 15 ok, 0 failed, 0 NOT RUN; PASS** at this record's head; the lane now has **16 checks** (`g16-b5`: activation record `scope: agent` + `exit_plan_mode`, added in the merge-readiness round; final run PASS); live-state isolation hash unchanged (`f3d5a0a4…`) | **PASS** | `/tmp/p6-test-lane-out/checks.txt`, kept workdir `/tmp/pact-p6-lane.U2yxD8` |
| 10 | Lane self-test seam 1 (completeness guard) | `PACT_P6_LANE_ABORT_STAGE=g16-run … --leg g16` → `FAIL check-completeness` ×5 + `FAIL leg-completeness: expected 8 checks, observed 3`, **exit 1** (measured on the 15-check lane; the g16 leg is now 9 checks) | **PASS (guard bites)** | `/tmp/p6-seam1-out/checks.txt` |
| 11 | Lane self-test seam 2 (NOT RUN honesty) | `PACT_P6_LANE_SKIP_HARNESS=1 … --leg g16` → 4 named `NOT RUN` g16 checks, `8 checks -- 4 ok, 0 failed, 4 NOT RUN`, `FAIL`, **exit 1** (measured on the 15-check lane; the g16 leg is now 9 checks) | **PASS (never a fabricated pass)** | `/tmp/p6-seam2-out/checks.txt` |
| 12 | Mutation controls (RED-before-GREEN) | M1a, M2, M3, M4, M5 each turn the intended test(s) red; all restored (see §3). M1b (delete a redundant witness entry) does **not** turn red — honest limit F2 | **PASS with F2** | §3 |
| 13 | No-touch: gate matrix | `docs/conformance/gate-matrix.json` untouched by `38b3b82..HEAD`; range diff `9948504..HEAD` empty; working-tree sha256 == `HEAD` blob sha256 (`6b4549e52d1ddc6ccc5611230845ef91752c6c902cc7052e11841a7b13e25de1`) | **PASS** | commands in §5 |
| 14 | No-touch: rendered gate block / tiers / unsupported | `test_gate_matrix.py` + `test_tier_declarations.py` + `test_docs_unsupported.py` → **50 passed** | **PASS** | run output |
| 15 | Claim matrix is capability-only SSOT | top-level keys exactly `schemaVersion, adapter, evidenceProfile, capabilities`; row keys exactly `declaredBy, rung, evidenceClass, witnesses, honestLimit, status`; no gate/parity/policy/mode keys; 30 rows | **PASS** | inspection |
| 16 | Auditor red fix | `control.tool.veto` carries the W-C9-1 string, `control.tool.ask` carries the W-C9-1d string; both rungs **CP3**; `test_claim_matrix.py` 8/8 green; doctor green. **P7 correction (2026-12-08):** the literal W-C9-1/W-C9-1d strings were removed from the committed matrix in P6 round 7 S1; the rows' current witnesses are those bound in `docs/conformance/witness-bindings.json`. | **PASS** | `claim-matrix.json` + tests |
| 17 | Env documentation: harvest_root needs CLAUDE_CONFIG_DIR unset | with `CLAUDE_CONFIG_DIR` inherited → 1 failed; `env -u CLAUDE_CONFIG_DIR` → 3/3 passed | **PASS (documented)** | run output |
| 18 | Post-restore green confirmation | mutation-target files re-run: `native_ask/c9_coexistence/tool_catalog/wire` → **122 tests, 122 pass, 0 fail**; `test_claim_matrix` 8 passed; tree back to only the pre-existing design.md edit | **PASS** | run output |
| 19 | Class-C items (GUI plan-review panel; real desktop agent-scope capture; live reviewer judgment; Linux-runner lane; C9 host mutation) | no artifact exists | **UNPROVEN** (see §4) | — |
| 20 | L2 agreement with the plan's purpose | answered explicitly in §6 | **YES for delivered scope** (C3/P6-4 not in this change set) | §6 |

---

## 2. Class-B lane — recorded result

`PACT_P6_LANE_OUT=/tmp/p6-test-lane-out PACT_P6_LANE_KEEP=1 PACT_DSH=/usr/local/bin/dsh tools/p6-host-lane.sh`

```text
p6-host-lane: 15 checks -- 15 ok, 0 failed, 0 NOT RUN
p6-host-lane: PASS
```

> This is the TEST-phase 15-check run. The final lane has 16 checks: `g16-b5`
> asserts the activation record (`scope: agent`, `exit_plan_mode` among the
> captured names) on the real host; the final fix-round run passed with 0 failed
> and 0 NOT RUN.

Per-check evidence (`checks.txt`; the four dsh runs are real headless runs on
0.2.2-rc.5 with a throwaway DSH_HOME/PACT_HOME/HOME and a scripted model):

```text
ok   profile-install  throwaway profiles installed (leg all; PACT bundle + declared bundles verified)
ok   provider-start  scripted provider on 127.0.0.1:56944
ok   dsh-run:g16 / c9a / c9b / c9c  — all dsh exits 0
ok   isolation-live-state  the live DSH/PACT stores are unchanged (f3d5a0a4…)
ok   g16-b1 -- one native plan-review ask, callId toolu_1 matches the call, options ['Approve','Keep planning']
ok   g16-b2 -- one exit_plan_mode call; result isError=false: 'Plan approved — plan mode exited; …'
ok   g16-b3 -- zero approval/asked events for exit_plan_mode; 0 approval/asked events total
ok   g16-b4 -- plan/mode {active:true} at seq 7 precedes the call at seq 26 (absence of the exit row is informational)
ok   c9-b1 -- reviewer request n=6 retained the exact call (bash + force-push args) and precedes result request n=7
ok   c9-b2 -- reviewer allowed and PACT merge_guard_pre deny survived (isError=true, PACT text)
ok   c9-b3 -- reviewer deny + approval-policy never => AutoReviewDeniedError/AUTO_REVIEW_DENIED before the bridge; 0 approval/asked
ok   c9-b4 -- allow/allow under never resolves without an ask (call executed, zero approval/asked). DESIGN CORRECTION: APPROVAL_REJECTED is unreachable under never on this host build
```

Corroborating artifact from the kept throwaway run: the activation record written
by the g16 leg (`/tmp/pact-p6-lane.U2yxD8/state/pact-harness/dsh-activation.json`)
is `mode: shadow`, `tools.scope: "agent"`, **33 names including `exit_plan_mode`** —
the P6-0 capture repair working in the headless composition. This is exactly the
record `g16-b5` asserts on future runs. It is **not** a desktop re-stamp and is
not used to upgrade any desktop claim (§4 U2).

Self-test seams (both run in this environment):

```text
seam 1  PACT_P6_LANE_ABORT_STAGE=g16-run --leg g16   -> FAIL check-completeness ×5, FAIL leg-completeness, exit 1
seam 2  PACT_P6_LANE_SKIP_HARNESS=1 --leg g16        -> 4 named NOT RUN, "FAIL (a NOT RUN is a failure…)", exit 1
```

Prerequisites were all present (dsh 0.2.2-rc.5 on PATH and the app-bundle CLI,
pnpm 10.26.2, zstd 1.6.0, node, populated `vendor/pact-plugin/pact-plugin/hooks`).

---

## 3. Mutation log (RED-before-GREEN)

Each mutation was applied to the working tree, the targeted test(s) were run, then
the file was restored from a `/tmp` backup and `git diff`/status re-checked. M6 was
added during peer review (`review-test-p6`) and executed on a copy in the reviewer's
scratch lane, so it is the one row whose mutation never touched this working tree.

| ID | Mutation (temporary) | Command | Observed result | Restore |
|---|---|---|---|---|
| M1a | `control.tool.veto` W-C9-1 witness path → `ghost-witness.test.js` (historical: the literal W-C9-1 entry no longer exists in the committed matrix — see M1b) | `pytest python/tests/test_claim_matrix.py -q` | **1 failed**, 7 passed → `claim_matrix_witness_missing` (test_every_dsh_claim_has_a_row_with_witness_class_and_limit) | clean diff |
| M1b | delete the W-C9-1 witness **entry** (keep other witnesses) | same | **8 passed** — binding does not detect an omitted redundant witness (honest limit, F2). **P7/G-54 (2026-12-08):** the witness-identity binding now detects a deleted bound entry; the replay targets `control.tool.veto`'s current entries and fails with `claim_matrix_bound_witness_missing` (`python/tests/test_claim_matrix.py`). | clean diff |
| M2 | `NATIVE_ASK_TOOLS` `['exit_plan_mode']` → `['web_fetch']` | `node --test native_ask.test.js tool_catalog.test.js` | **3 failed** (G-16 case 1, case 2, catalog nativeAsk binding) | clean diff |
| M3 | `captureToolCatalog` ignores `agent` → `tools.definitions()` only | `node --test wire.test.js` | **2 failed** (capture-repair + precedence tests) | clean diff |
| M4 | `deferNativeAsk` fires on `deny` too | `node --test native_ask.test.js` | **2 failed** (case 3, synthetic case 4) | clean diff |
| M5 | drop the `isNativeAskTool` check (defer every ask) | `node --test native_ask.test.js` | **1 failed** (case 2, web_fetch ask swallowed) | clean diff |
| M6 | C9 fixture passthrough downgrade: the reviewer returns its own allow instead of the downstream deny (`adapters/dsh/test/c9_coexistence.test.js:79`) | `env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/c9_coexistence.test.js` | **2 failed** (C9-A1a, C9-A1b) — the plan's C9 RED-before-GREEN control ("downgrade PACT deny when another listener allows ⇒ fails", `docs/plans/p6-dsh-integration-plan.md:147`) bites | no worktree change (copy-only, reviewer scratch lane) |

The M6 row closes the C9 RED-before-GREEN gap noted in peer review (S2); it was run by
the reviewer on a scratch-lane copy and does not alter this report's measured verdicts.

Path check: gate-matrix hash `6b4549e5…` in the working tree equals the `HEAD` blob
hash; no commit in `38b3b82..HEAD` touches it, and the range `9948504..HEAD` diff for
it is empty.

---

## 4. Unproven (class C / not claimed) — do not upgrade

| ID | Item | Why unproven | Exact missing artifact |
|---|---|---|---|
| U1 | GUI plan-review panel as the human experiences it (G16-C1: exactly one panel, one approval) | the lane's user is a scripted plugin; class C by design | recorded real-app run with app build, profile, session-log excerpt and a screenshot of the single panel |
| U2 | Desktop activation re-record showing an agent-scope capture (catalog `live` flip for `exit_plan_mode`) | only the headless throwaway record was observed (scope `agent`, 33 names incl. the tool); the desktop record stays `packaged` | a corrected desktop `dsh-activation.json` with `tools.scope: "agent"` containing `exit_plan_mode` |
| U3 | Live reviewer's risk judgment (C9-C1) | the reviewer verdict is a fixed scripted JSON object; non-deterministic | real Auto-preset run recording provider/model route, rubric version, prompt and verdict |
| U4 | Lane CI reproducibility on a fresh Linux runner | `.github/workflows/p6-host-lane.yml` is committed but this run is macOS; the workflow has not run here | green CI run on a Linux runner |
| U5 | Host-line citations after any host bump | all class-B evidence is pinned to DSH 0.2.2-rc.5 | re-run on the new pin |
| U6 | C9-M1 product mutation (remove `prepend: true` / downgrade a PACT deny in host code) | mutating the host auto-review bundle is out of scope; the dispatch's required mutation set was executed | host-bundle mutation run |
| U7 | Claim-matrix detection of a deleted **redundant** witness | M1b showed it passes; the evaluator proves witness paths exist and are collectable, not that each witness is load-bearing | a test asserting required witness identities (design honest limit §1.11 — not a defect) |

---

## 5. Findings

| ID | Finding | Severity | Detail |
|---|---|---|---|
| **F1** | Working tree is **not clean** at start/end: `M docs/architecture/p6-design.md` | Low (process) | One-line change in §5.5 aligning the `control.tool.ask` witness wording with the lane record's C9 correction. Pre-existing, preserved untouched; it is not part of the two commits. "Git status clean at the end" cannot hold literally until the orchestrator commits or reverts it. |
| **F2** | A claim-matrix witness can be **deleted** without turning `test_claim_matrix` red (M1b) | Low (known honest limit) | The evaluator validates that named paths exist and that a claimed row has ≥1 runnable witness; it does not bind witness identity. Matches design §1.11; a broken path **does** fail (M1a). |
| **F3** | Doctor emits 38 warnings, incl. 30 per-row `catalog_tool_not_live` + `catalog_capture_scope_unknown` | None (expected) | The live activation record predates the `scope` field, so the design §2.6 **legacy** branch applies (per-row drift + unknown-scope note). The structural single-warning suppression needs a record with `scope` `global`/`agent`; the repaired headless record (U2 corroboration) has `agent`. 0 errors. |
| **F4** | `docs/preparation/p6-lane-design.md` §6.2 C9-B4 is stale (expects `APPROVAL_REJECTED`) | Low (docs) | Superseded by the lane record §6, committed design §5.3 (already carries the observed class-B correction) and the §5.5 wording edit. PREPARE artifact; no behavior depends on it. **Fixed in 704bea4** (lane-design §6.2 now records the observed no-ask contract). |
| **F5** | P6-4 / C3 (upstream session-search prose + submodule pin bump) is **not** in this change set | Scope note | `vendor/pact-plugin` pin unchanged (`c9aebec`, v4.8.42) and untouched by both commits; the plan sequences it as commit 5 gated on upstream acceptance. Not a defect of this tree; agreement answer in §6 treats it as plan-sanctioned conditionality. |

---

## 6. L2 agreement verification — do the changes fulfill the plan's purpose?

**Yes, for the scope this worktree delivers.** The plan's purpose (plan §Summary and
Q1–Q5) is an evidence-first milestone that integrates only host seams with a real
PACT-owned consumer and refuses to claim the rest. Mapping:

- **Q1 plan-mode = evidence-only**: `exit_plan_mode` catalog row + `nativeAsk`
  binding, W-APR-3 negative witness, playbook note, lane record and probe runbook
  are present; no control claim, no ABI change, no observation row — matches the
  decision.
- **Q2 forge = probe only**: `docs/review/p6-forge-probe.md` ships; **no forge tool
  or code** exists in either commit — matches.
- **Q3 C4 = declared unsupported**: no provider/model is forwarded. Verified at
  source: `pact_agent` calls `subagents.startActivation({provider, label, name,
  prompt, parent, signal, delivery})` where `provider` is the dispatch provider id
  `settings.subagentProvider ?? 'spawn'`, not an LLM route; no model/reasoning
  effort is passed. The C4 post-P6 entry conditions are not claimed anywhere.
- **Q4 C3 = upstream prose + pin bump**: not in this tree (F5); plan-gated on
  upstream acceptance (commit 5).
- **Q5 claim-matrix SSOT**: 30 rows (23 claimed + 7 declared-unsupported), CP6
  reserved, capability-only, evaluator + test + doctor render, and the matrix is
  the only new SSOT (`gate-matrix.json` byte-identical).

The plan's "refuse to claim what is not witnessed" posture holds in the artifacts:
class-C items are declared unproven rather than asserted, and the lane's NOT-RUN
path exits non-zero rather than fabricating a pass.

---

## 7. Reproduction commands

```sh
# full suites
env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/
PYTHONPATH="$PWD/python/src" python3 -m pytest python/tests -q
PYTHONPATH="$PWD/python/src" python3 -m pact_harness.cli conformance
PYTHONPATH="$PWD/python/src" python3 -m pact_harness.cli doctor --adapter dsh --json
# class-B lane + self-tests
PACT_P6_LANE_OUT=/tmp/p6-test-lane-out PACT_P6_LANE_KEEP=1 PACT_DSH=/usr/local/bin/dsh tools/p6-host-lane.sh
PACT_P6_LANE_ABORT_STAGE=g16-run PACT_P6_LANE_OUT=/tmp/p6-seam1-out tools/p6-host-lane.sh --leg g16   # expect exit 1
PACT_P6_LANE_SKIP_HARNESS=1     PACT_P6_LANE_OUT=/tmp/p6-seam2-out tools/p6-host-lane.sh --leg g16   # expect exit 1
# targeted binding tests
PYTHONPATH="$PWD/python/src" python3 -m pytest python/tests/test_claim_matrix.py -q
env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/native_ask.test.js adapters/dsh/test/c9_coexistence.test.js \
  adapters/dsh/test/tool_catalog.test.js adapters/dsh/test/wire.test.js
```

## 8. Honest limits of this verification

- One environment (macOS arm64, node 26.13.1, Python 3.14.6, DSH 0.2.2-rc.5). Host
  line citations are pinned to that build.
- The full suites ran once; mutation controls ran targeted subsets and the
  post-restore green re-run covered the four Node mutation-target files (122
  tests) and `test_claim_matrix.py` (8 tests).
- The doctor reads the **live** host activation record (legacy, no `scope`), not a
  throwaway one; F3 explains the warnings.
- Temporary mutations touched only `docs/conformance/claim-matrix.json`,
  `adapters/dsh/lib/decisions.js` and `adapters/dsh/index.js`; every restore was
  diff-verified, no product edit remains, and no commit was created.
- The class-C items in §4 are not evidence and must not be cited as such.

2026-12-12 note: the recorded directory-form command was valid on Node 20; Node 24 requires the explicit glob (node --test test/*.test.js), which also executed any non-test file under test/ — see PR #56.
