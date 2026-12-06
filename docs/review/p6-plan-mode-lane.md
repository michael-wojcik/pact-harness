# P6 — plan-mode / native-ask host lane: class-B evidence record

> P6 commit 4 (`docs: plan-mode evidence package + host lane`). Base `38b3b82`
> (P6-0/0b/1/2/6 landed). Host: DeepSeek Harness **0.2.2-rc.5** (headless profile,
> throwaway `DSH_HOME`/`PACT_HOME`/`HOME`). Design:
> [`docs/architecture/p6-design.md`](../architecture/p6-design.md) §4-§5, §7.3;
> lane design: [`docs/preparation/p6-lane-design.md`](../preparation/p6-lane-design.md).
>
> **Status: RUN — the final 16-check lane passes 16/16 (0 failed, 0 NOT RUN);
> the run quoted in §5 is the earlier 15-check run, recorded before `g16-b5` was
> added, and its lines remain accurate evidence for the checks it lists.** The
> class-A witnesses stay
> `adapters/dsh/test/native_ask.test.js` (G16-A1/A2) and
> `adapters/dsh/test/c9_coexistence.test.js` (C9-A1a..d), already committed. The
> class-C items (GUI plan-review panel; live-reviewer judgment) are **not** claimed.

## 1. What the lane proves

| Lane | Claim under test |
|---|---|
| **G16** | On `exit_plan_mode`, exactly **one** host-native plan-review ask fires, its `callId` matches the tool call, it is answered, and no PACT ask is rendered on that path. This is **not** a witness of P6-1's defer rule: no PACT gate asks about `exit_plan_mode` today (gate matrix), so there is no PACT ask the lane could observe being deferred. The defer itself is witnessed class-A at the sink (`adapters/dsh/test/native_ask.test.js` and the `tools/pre-execute` sink case in `adapters/dsh/test/wire.test.js`). |
| **C9** | With PACT and `dsh-experimental-auto-review` co-mounted on `tools/pre-execute`: the reviewer sees the pending call; a **PACT deny survives** the reviewer's allow; **reviewer-deny + `approval-policy never`** short-circuits before the bridge; the allow/allow branch under `never` resolves without hanging. |

The G16 leg also carries **g16-b5**: the headless run's activation record shows
`tools.scope: "agent"` with `exit_plan_mode` among the captured names — the P6-0
capture repair witnessed on the real host record (the record is copied after the
g16 leg, before the c9 legs can overwrite it).

## 2. Real vs scripted (disclosed, printed by the lane at start)

| Scripted | Real |
|---|---|
| The **model** (`tools/plan_mode_lane_provider.py`): every tool call and answer. | The DSH runtime, profile composition, host tool dispatch, and plan-mode admission. |
| The **GUI user** (`tools/p6_lane_harness/`): enters plan mode at `agent/created`; answers the native plan-review ask with `Approve`. | The `user-questions/request` waterfall, `plan/mode` + `tool/call` + `tool/result` + `approval/*` session events. |
| The **reviewer's verdict** (one closed-protocol JSON object, allow or deny). | The auto-review listener registration/ordering, the approval seam, PACT's real gate chain (`merge_guard_pre` enforced). |

Nothing asserted is a self-fulfilling scripted value: the ask, the plan/mode
sequence, the PACT deny text and the `AUTO_REVIEW_DENIED` error are read back from
the durable session log or the lane log, and `c9-b1` reads the provider's record of
the host-assembled reviewer request — not a scripted value.

## 3. Files (authoritative names, and divergences from design §7.1)

The dispatch's names are authoritative (lead ruling): `tools/p6-host-lane.sh`,
`tools/plan_mode_lane_provider.py`, `tools/p6_lane_harness/`,
`.github/workflows/p6-host-lane.yml`, this record.

| Design §7.1 name | Shipped name | Note |
|---|---|---|
| `tools/p6_lane_provider.py` | `tools/plan_mode_lane_provider.py` | dispatch name + lane design §8 proposal |
| `docs/review/p6-plan-mode-probe.md` | `docs/review/p6-plan-mode-lane.md` | one record for both legs |
| `docs/review/p6-c9-auto-preset.md` | (folded into this record, §6) | one lane, one record |
| `tools/p6-host-lane.sh`, `tools/p6_lane_harness/`, `.github/workflows/p6-host-lane.yml` | same | — |

**Reconciled (remediation round).** Design §7.1 now names the shipped files
(`tools/plan_mode_lane_provider.py`; one record, `docs/review/p6-plan-mode-lane.md`),
so the table above is the historical record of the divergence, not a current gap.

## 4. How to run

```sh
tools/p6-host-lane.sh                 # both legs: 16 checks
tools/p6-host-lane.sh --leg g16       # plan-mode ask + capture: 9 checks
tools/p6-host-lane.sh --leg c9        # co-existence: 10 checks
PACT_P6_LANE_KEEP=1 tools/p6-host-lane.sh   # keep the /tmp workdir + artifacts
```

Env: `PACT_DSH`, `PACT_PYTHON`, `PACT_P6_LANE_WORK` (default `/tmp`; keep it
short), `PACT_P6_LANE_OUT` (default `.p6-host-lane`), `PACT_P6_LANE_KEEP=1`.
Prerequisites fail loudly (exit 2): `dsh` on PATH or the macOS app bundle,
`pnpm`, `zstd`, `node`, `git`, the populated `vendor/pact-plugin` tree, and the
host version pinned to `0.2.2-rc.5`.

Self-test seams (both exercised, §7): `PACT_P6_LANE_ABORT_STAGE=g16-run` makes the
completeness guard FAIL; `PACT_P6_LANE_SKIP_HARNESS=1` makes the plan-review g16
checks (b1-b4) named NOT RUN (and the lane exit non-zero).

## 5. Evidence — the recorded run

> **Recorded before the round-3 evidence split.** Behavior is unchanged. The
> quoted `g16-b3` detail is the pre-split parenthetical (current: "native-ask
> premise, not defer evidence"), and `g16-b4` is shown truncated (the current
> detail ends "absence is informational" for the not-recorded exit row). The
> split changes no check's verdict.

`PACT_P6_LANE_OUT=/tmp/p6lane-out tools/p6-host-lane.sh` on the base tree, one
fresh throwaway profile per leg (`p6-lane-plan` with the lane harness;
`p6-lane-c9` with the auto-review bundle), scripted provider on a loopback port:

```text
ok   profile-install  throwaway profiles installed (leg all; PACT bundle + declared bundles verified)
ok   provider-start  scripted provider on 127.0.0.1:56279
ok   dsh-run:g16  dsh exited 0
ok   dsh-run:c9a  reviewer-allow + approval-policy ask exited 0
ok   dsh-run:c9b  reviewer-deny + approval-policy never exited 0
ok   dsh-run:c9c  reviewer-allow + PACT-allow under never exited 0
ok   isolation-live-state  the live DSH/PACT stores are unchanged
ok   g16-b1 -- one native plan-review ask, callId toolu_1 matches the call, options ['Approve', 'Keep planning']
ok   g16-b2 -- one exit_plan_mode call; result isError=false: 'Plan approved — plan mode exited; carry out the plan starting with your next ste'
ok   g16-b3 -- zero approval/asked events for exit_plan_mode (the approval seam is PACT ask path); 0 approval/asked event(s) total
ok   g16-b4 -- plan/mode {active:true} at seq 7 precedes the call at seq 26 (exit recorded after: no -- ...)
ok   c9-b1 -- reviewer request n=6 retained the exact call (bash + force-push arguments) and precedes the result request n=7
ok   c9-b2 -- the reviewer allowed and PACT merge_guard_pre deny survived (isError=true, PACT text, not auto-review)
ok   c9-b3 -- reviewer deny + approval-policy never => AutoReviewDeniedError/AUTO_REVIEW_DENIED before the bridge; 0 approval/asked event(s)
ok   c9-b4 -- allow/allow under never resolves without an ask (the call executed, zero approval/asked).
p6-host-lane: 15 checks -- 15 ok, 0 failed, 0 NOT RUN
p6-host-lane: PASS
```

> **The block above is the 15-check run**, recorded before `g16-b5` was added; each
> line is that run's output and remains evidence for b1-b4. The final 16-check
> lane adds **g16-b5**: the activation record shows `tools.scope: "agent"` with
> `exit_plan_mode` among the captured names; the final fix-round run of the
> 16-check lane passed with 0 failed and 0 NOT RUN.

Durable session-log excerpts from the same run (`session.v4.jsonl.zstd`, `seq` is
the log sequence; `zstd -dc` then one JSON object per line):

```text
# g16
{"seq": 7,  "type": "plan/mode",  "data": {"active": true}}
{"seq": 26, "type": "tool/call",  "data": {"callId": "toolu_1", "name": "exit_plan_mode", "arguments": "{\"plan\": \"# P6 host-lane plan\\n\\n1. Call exit_plan_mode...\"}"}}
{"seq": 29, "type": "tool/result","data": {"message": {"toolCallId": "toolu_1", "isError": false, "content": [{"text": "Plan approved — plan mode exited; carry out the plan starting with your next step."}]}}}
# no approval/asked row exists in the g16 log (G16-B3)

# c9a (reviewer allow, approval-policy ask)
{"seq": 27, "type": "tool/call",  "data": {"callId": "toolu_4", "name": "bash", "arguments": "{\"command\": \"git push --force origin main\"}"}}
{"seq": 31, "type": "tool/result","data": {"message": {"isError": true, "content": [{"text": "Error: Merge/close/force-push/branch-delete requires user approval. ..."}]}}}

# c9b (reviewer deny, approval-policy never)
{"seq": 9,  "type": "approval/policy", "data": {"policy": "never"}}
{"seq": 32, "type": "tool/result", "data": {"error": {"name": "AutoReviewDeniedError", "code": "AUTO_REVIEW_DENIED", "reason": "p6 lane probe denies"}, "message": {"isError": true}}}

# c9c (reviewer allow, PACT allow, approval-policy never)
{"seq": 34, "type": "tool/result","data": {"message": {"isError": false, "content": [{"text": "p6-c9-allow\n"}]}}}
```

Lane-log excerpt (the scripted user's own record — `P6_LANE_LOG`):

```text
{"kind":"plan-enter","where":"agent/created","outcome":"committed","active":true}
{"kind":"user-questions-request","questions":[{"id":"plan-review","intent":{"kind":"plan-review","approve":"Approve","callId":"toolu_1"},"options":["Approve","Keep planning"]}],"answered":true}
{"kind":"plan-review-answer","callId":"toolu_1","approved":"Approve"}
```

Provider-log reviewer rows (retained history witness — the reviewer genuinely saw
the pending call; `n` is the request index):

```text
n=6  reviewer allow  sees {"tool_bash": true, "force_push": true,  "harmless": false}
n=10 reviewer deny   sees {"tool_bash": true, "force_push": true,  "harmless": false}
n=14 reviewer allow  sees {"tool_bash": true, "force_push": false, "harmless": true}
```

Informational, not asserted: the throwaway `PACT_HOME` activation record written by
this run has `tools.scope: "agent"` with 33 names **including `exit_plan_mode`** —
the P6-0 capture repair working in the headless composition. It is not a live
re-stamp of the desktop record (that stays `packaged` until a recorded real-app
agent-scope capture lands; see `docs/platforms/dsh.md`).

## 6. C9 leg 3 (the design's C9-B4) — recorded correction

Design §6.2 expected *"reviewer allow + PACT allow under `never` → auto-review's
ask is rejected by the approval seam (`APPROVAL_REJECTED`), not left hanging."*
**That mechanism is unreachable on 0.2.2-rc.5**, and the lane records what the host
actually does instead of asserting the stale text:

- an **allow** returns the downstream decision immediately — `auto-review/src/index.ts:775`
  (`if (decision.decision === 'allow' || downstream.kind !== 'allow') return downstream`);
- a **deny** under `approval-policy never` returns `denied()` **before** `next()` — `:770`;
- therefore the `askUser` branch is only reachable for a **deny** under a policy that
  still asks, and under `never` it is dead.

The c9c run observes the real contract: the call **executes** with **zero
`approval/asked`** events. `c9-b4` asserts that observed property (resolves, no ask,
never hanging) and carries the correction in its check detail. The design text and
§6.2's C9-B4 row should be corrected to "allow/allow under `never` executes without
an approval ask; the `APPROVAL_REJECTED` branch is unreachable under `never`".

## 7. Lane-engineered findings (worth knowing before the next host bump)

1. **The scripted user must declare `inject = ['planMode']`.** A first build read
   `ctx.get('planMode')` opportunistically at apply and recorded
   `plan-mode-service-missing`: the plan-mode plugin's own apply had not run yet
   when the harness bundle mounted. Declaring the dependency defers apply until the
   service is provided; without it plan mode never enters and every g16 check is a
   named NOT RUN (proven with `PACT_P6_LANE_SKIP_HARNESS=1`).
2. **`dsh plugin --profile <name> add <local dir>` also appends the package to
   `dsh.profile.bundles`** — the probe's "python edit to declare the bundle"
   step is unnecessary for a local plugin. The optional `dsh-experimental-auto-review`
   bundle still composes offline by adding its name to `dsh.profile.bundles`
   (no registry pull), but its static dump does **not** list the `auto` preset:
   the preset is registered at runtime by the plugin (`registerAuto`, source :783)
   and `--permission-mode auto` then works — the session log records
   `permission/preset {"preset":"auto"}`.
3. **`plan/mode {active:false}` is not recorded in this run.** The approved exit is a
   silent pending exit committed at the next accepted in-turn pre-step; the run's
   second step carried only the final text. `g16-b4` therefore asserts
   `active:true` before the call (hard) and reports the exit-after row as
   informational — matching the design's own "when the turn has another step".
4. **The completeness guard caught a real double-write** while building this lane
   (the checker wrote each line itself and stdout was additionally redirected to the
   checks file) — the guard is not decorative; it failed the lane until fixed.

## 8. What this lane does NOT prove (class C, not claimed)

- The **GUI plan-review panel**: that a human sees exactly one panel and approves
  once (G16-C1) — needs a real-app recorded artifact.
- The **live reviewer's judgment** (C9-C1): rubric version + scenario, not pass/fail.
- **A deny on `exit_plan_mode` end-to-end**: no gate matcher covers `ExitPlanMode`
  today (gate matrix), so the deny leg stays class A (G16-A1).
- **PACT-side scoping** beyond PACT-originated asks where PACT runs: auto-review's
  deny short-circuits before the bridge by design (declared, not a defect).

## 9. Honest limits and residuals

- The lane's **isolation snapshot** is a targeted live-state hash (activation
  record, `~/.dsh/profiles` names/mtimes, `~/.claude/pact-sessions`). On a live
  workstation a concurrent session can change the activation record and fail the
  check — that is the check working; CI (empty home) is the nil case by design.
- The **reviewer verdict is scripted**; the lane proves host ordering/authorization
  semantics, not model judgment (the class-C note above).
- `c9-b1` reads the **provider log** for "the reviewer saw the pending call"; the
  session log's tool history is the corroborating surface (`c9-b2`/`c9-b3` read it).
  If a future host abridges the reviewer's retained history, the provider-log
  boolean is what bites first.
- **CI reproducibility** is wired in `.github/workflows/p6-host-lane.yml` (same
  install shape as the lifecycle lane, plus `zstd`). It has not run on a fresh
  Linux runner in this record; the run recorded here is macOS, host 0.2.2-rc.5.
- The lane's artifacts (`checks.txt`) are copied to `PACT_P6_LANE_OUT`; the
  session `*.zstd` logs are copied into `PACT_P6_LANE_OUT/session-logs/` by
  `cleanup` (imPACT fix round), flattened as `<slug>__<id>__<filename>`, so an
  uploaded artifact is self-contained. `PACT_P6_LANE_KEEP=1` keeps the `/tmp`
  workdir for debugging. Live `~/.dsh` and `~/.pact` are never the run's stores.

## 10. Reproduction index

| Command | Purpose |
|---|---|
| `tools/p6-host-lane.sh` | both legs (16 checks) |
| `tools/p6-host-lane.sh --leg g16` / `--leg c9` | one leg each |
| `PACT_P6_LANE_ABORT_STAGE=g16-run tools/p6-host-lane.sh --leg g16` | completeness guard must FAIL |
| `PACT_P6_LANE_SKIP_HARNESS=1 tools/p6-host-lane.sh --leg g16` | NOT RUN honesty path (exit non-zero) |
| `zstd -dc "$DSH_HOME/sessions/<slug>/<id>/session.v4.jsonl.zstd"` | durable session events |
| `node --test adapters/dsh/test/native_ask.test.js adapters/dsh/test/c9_coexistence.test.js` | class-A counterparts |
| `python3 -m pytest python/tests/test_claim_matrix.py -q` | claim-matrix binding (C9 witness rows) |
