# P6 PREPARE — throwaway-profile lane design (G-16 + C9)

> Prepared by preparer-infra, 2026-12-05, on branch `p6-dsh-integration` (worktree
> `/Users/mj/Sites/pact-harness/.worktrees/p6-dsh-integration`). Read-only on product code.
> Host under test: DeepSeek Harness **0.2.2-rc.5** (installed app, `/Applications/DeepSeek Harness.app`).
> Bounded probes were run in a throwaway `/tmp` home; their observed output is recorded in
> [`7](#7-recorded-probe-results-2026-12-05) because `/tmp` artifacts are not durable.
> Consumers: ARCHITECT (P6-1/P6-2 witnesses), TEST (lane wiring), P6-0b (claim-matrix evidence classes).

## 1. What these lanes must prove

| Lane | Claim under test | Plan reference |
|---|---|---|
| **L-G16** | On `exit_plan_mode`, **exactly one host-native plan-review ask** happens, and **PACT renders no ask of its own** on that path; a PACT **deny still renders as deny** (a deny must never degrade to a defer). | plan:90, :145; W-APR-3 in plan:122 |
| **L-C9** | With PACT and `dsh-experimental-auto-review` both mounted on `tools/pre-execute`, the **reviewer sees the pending call**, a **PACT deny survives** the reviewer's allow, and the **`approval=never`** reviewer-deny branch returns before the bridge. | plan:85, :147; inventory C9 |

Both lanes are **class B** under the plan's evidence model: host-side behavior, reproducible in
CI through the real headless DSH runtime with a scripted model and a throwaway profile — the
`tools/lifecycle-lane.sh` precedent (plan:72; `tools/lifecycle-lane.sh:8-24`). Class C is a
recorded real-app/GUI run with an artifact path; class A is a harness-side CI unit/fake.
**A class-C claim is not proof until its artifact exists** (plan:72, :236).

**Non-goals.** These lanes do not prove the GUI's plan-review panel rendering (class C), the
reviewer model's judgment quality (non-deterministic; record the rubric and scenario), or any
plan-mode *control* claim — plan-mode control is closed for P6
(`docs/plans/p6-plan-mode-control-feasibility.md:11-13`).

## 2. Scripted-vs-real contract (disclosed, mirroring the lifecycle lane)

| Scripted | Real |
|---|---|
| The **model**: a local Anthropic-Messages provider decides every tool call and answer. | The DSH runtime, profile composition, host tool dispatch, and plugin loading. |
| The **GUI user**: a lane-owned plugin (the *lane harness*, `4.3) enters plan mode and answers the host's plan-review ask with an approval. | The host plan-mode plugin (`dsh-plan-mode`), its admission rule, the `user-questions/request` waterfall, the durability of `plan/mode` and the tool events. |
| The **reviewer's decision** in L-C9 (a fixed JSON verdict). | The auto-review listener registration, its ordering, the approval seam, and PACT's real gate chain. |

Everything asserted is a **real platform reaction** to a scripted model/user action. The lane
must print this table at start (the lifecycle lane prints an equivalent disclosure,
`tools/lifecycle-lane.sh:1030-1037`).

## 3. Mechanism map (why the design is shaped this way)

### 3.1 exit_plan_mode (host)

- Registered unconditionally; exposed to the model only while plan mode is selected/active:
  `dsh-plan-mode/src/index.ts:280` (`ctx.tools.register`), `:377` (`when: selectedActive || entered`).
- Admission is **logged** state, not pending state: `loggedActive(session)` at `:302-306`, and the
  plan must be markdown starting with `# ` at `:307-309`.
- The native review is `userQuestions.ask({questions:[{id:'plan-review', intent:{kind:'plan-review',
  approve:'Approve', callId: exec.callId}, detail: plan, options:[Approve, Keep planning]}], agent,
  signal})` at `:310-330` (`intent` at `:329`).
- On approve, the plugin appends a **silent pending exit** (`{active:false, narrate:false}`) that is
  committed at the next accepted in-turn pre-step (`:350-361`); the tool result is
  `Plan approved — plan mode exited; carry out the plan starting with your next step.`
- The ask is **not** routed through the approval seam: `userQuestions.ask`
  (`dsh-user-questions/src/index.ts:291-346`) runs the agent-scoped `user-questions/request` waterfall
  and, with no answerer, rejects with `UserQuestionError` code `NO_PROVIDER` (`:337-342`).

### 3.2 PACT's ask (why G-16 exists)

- The bridge renders a gate `ask` directive as a DSH `PreToolDecision` kind `ask`:
  `adapters/dsh/lib/decisions.js:172-199` (`decidePre`; ask at `:196-197`). **An ask renders
  regardless of gate mode** — the shadow/enforce table only governs denies.
- The host resolves a pre-execute `ask` through the **approval seam**, not user-questions:
  `dsh-tools/src/pipeline.ts:200-210` (waterfall + `ask` detection), `:429-478` (`approval.request`).
  With no answerer the approval resolves `unavailable` and the call is **denied**
  (`pipeline.ts:476-477`); under `approval-policy never` every ask resolves `rejected`
  (`dsh-user-approval/src/index.ts:65-71`, `APPROVAL_POLICIES`).
- Therefore, on a harness with no approval answerer, a PACT ask for `exit_plan_mode` is an
  **ask-swallow**: the native plan review never runs. That is the G-16 failure mode. The defer rule
  suppresses the PACT ask on native-ask tools; **a deny still renders** (plan:90).

### 3.3 tools/pre-execute co-existence (C9)

- auto-review registers `tools/pre-execute` with **`{prepend: true}`**
  (`dsh-experimental-auto-review/src/index.ts:741,781`): it is the first listener and PACT's listener
  runs inside its `next()`.
- Reviewer decision flow (`src/index.ts:741-781`): reviewer deny + approval `never` → **`denied()`
  without calling `next()`** (`:769-771`); otherwise `const downstream = await next()`; if the
  reviewer allows **or** downstream is not an allow → `return downstream` (`:773-776`), i.e. a PACT
  deny is returned verbatim; reviewer allow + downstream allow → `askUser` (host approval ask).
- **Root `run_code` exemption**: auto-review calls `next()` immediately for
  `exec.parent === undefined && exec.name === 'run_code'` (`:743`), so PACT's `run_code_capability`
  policy still sees it.

## 4. L-G16 — profile layout, commands, constructs

### 4.1 Layout (one `mktemp -d /tmp/...`; keep paths short for the worker socket)

```text
<work>/                       one temp root, deleted unless P6_LANE_KEEP=1
├── dsh/                      DSH_HOME (never the live ~/.dsh)
│   └── profiles/p6-lane-plan/
│       ├── package.json      bundles: dsh-base, dsh-headless, p6-lane-harness
│       ├── cordis.patch.yml  the pact-dsh managed block (written by pact install)
│       └── pact-playbook.json
├── state/                    PACT_HOME (never the live ~/.pact)
├── home/                     HOME for the run (never the real home)
├── scratch/                  scratch git repo = the run's cwd
├── lane-harness/             the lane-owned plugin (link: mount; `4.3)
└── artifacts/                checks.txt, model log, session-log copies, activation record
```

### 4.2 Commands (each probe-verified unless marked otherwise)

```sh
WORK="$(mktemp -d /tmp/pact-p6-lane.XXXXXX)"
export DSH_HOME="$WORK/dsh" PACT_HOME="$WORK/state" HOME="$WORK/home"
DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"   # or `command -v dsh`
WT="<checkout>"

# (1) materialise the throwaway profile from the shipped headless template
"$DSH" --profile p6-lane-plan --from-default-profile headless --dump-config >/dev/null

# (2) mount the lane harness (a local dir: pnpm link, no registry pull)
"$DSH" plugin --profile p6-lane-plan add "$WORK/lane-harness"

# (3) declare the lane harness as a bundle in dsh.profile.bundles (python edit; probe-verified)
#     and mount PACT:
PYTHONPATH="$WT/python/src" python3 -m pact_harness install dsh \
  --profile p6-lane-plan --dsh-home "$DSH_HOME" --dsh-cli "$DSH"
"$DSH" --profile p6-lane-plan --dump-config | grep -E 'plan-mode|pact-dsh|p6-lane-harness'

# (4) scripted provider, then the run
python3 tools/plan_mode_lane_provider.py --port "$PORT" --log "$WORK/artifacts/model.jsonl" &
HOME="$WORK/home" CLAUDE_CONFIG_DIR= DEEPSEEK_API_KEY=mock-key \
  DEEPSEEK_BASE_URL="http://127.0.0.1:$PORT" \
  PYTHONPATH="$WT/python/src" \
  PACT_PLUGIN_ROOT="$WT/vendor/pact-plugin/pact-plugin" \
  P6_LANE_LOG="$WORK/artifacts/lane.jsonl" \
  "$DSH" --profile p6-lane-plan --json "P6-LANE-PLAN:run" > "$WORK/artifacts/run.jsonl"
```

**Prerequisites that must fail loudly**

- `pnpm` on PATH and the `dsh` CLI resolvable, else exit 2 (mirror `tools/lifecycle-lane.sh:100-106`).
- The vendored PACT tree must exist at `$WT/vendor/pact-plugin/pact-plugin/hooks`
  (`tools/lifecycle-lane.sh:106`). In a **worktree whose submodule is not initialised**, the install
  prints `playbook not built: PlaybookError: no agent personas found` and `resolve_plugin_root`
  returns None (`python/src/pact_harness/paths.py:131-156`) — the bridge then cannot resolve hooks and
  every gate is silently inert. Run `git submodule update --init vendor/pact-plugin` or set
  `PACT_PLUGIN_ROOT` explicitly and assert the tree exists **before** the run.
- Assert the host version is `0.2.2-rc.5` and pin it in the lane header: all host citations above
  are version-specific.

### 4.3 The lane harness (scripted user) — probe-verified shape

A small cordis plugin mounted last, package `p6-lane-harness` with
`dsh.bundle.patch: ./cordis.patch.yml` inserting itself. It does two disclosed things:

1. **Enters plan mode at `agent/created`** via the public service `ctx.get('planMode').set(agent, true)`.
   This is the only reliable point: the service is public (feasibility memo:21), and entering at
   `agent/created` commits **before the first request** (probe: outcome `committed`, `plan/mode`
   before request 1). Entering at `agent/pre-step` is **too late**: the tool is exposed from the
   pending selection while admission reads the logged state, so the first `exit_plan_mode` call fails
   with `exit_plan_mode is only available in plan mode` (probe run 2). This timing hazard is worth
   recording for any future PACT plan-mode consumer.
2. **Answers the native ask** on `user-questions/request` when the question carries
   `intent.kind === 'plan-review'`: records `{intent, callId, options, detailHead}` to
   `$P6_LANE_LOG` and returns `{answers:[{id, selected:[intent.approve]}]}`. Without this answerer
   the headless host has **no** answerer and the tool fails `NO_PROVIDER` (probe run 3).

Appendix A holds the exact plugin that produced the recorded probe output.

### 4.4 Scripted model provider

Requirements, all learned from the probes:

- Speak the Anthropic Messages API (the lifecycle provider is the template:
  `tools/lifecycle_lane_provider.py:510-560`); tool calls as `tool_use` SSE blocks.
- Classify each request. The host sends a **tool-less session-title request** through the same
  provider (probe: request 2 of every run); answer it with plain text. A provider that returns a
  tool call for it pollutes the transcript (observed with the first probe build).
- Sequence for L-G16: request 1 → `exit_plan_mode` with `{"plan": "# ..."}`; after the result →
  a final text reply. The tool is exposed from request 1 when the harness enters plan mode at
  `agent/created`.
- Log every request: `{n, role, tools, system_head, messages, last_result}`. The reviewer
  classification in L-C9 keys on the reviewer system prompt
  (`You are the final authorization reviewer *`).

## 5. L-G16 — assertions and their evidence class

Assertions are read from three artifacts: the **lane log** (`4.3), the **durable session log**
(`$DSH_HOME/sessions/<cwd-slug>/<session-id>/session.v4.jsonl.zstd`, zstd JSONL), and the
**PACT activation record** (`$PACT_HOME/pact-harness/dsh-activation.json`, written at `apply()`; the
documented keyless proof — `docs/platforms/dsh.md:84-94`).

| ID | Class | Assertion | Observable |
|---|---|---|---|
| **G16-A1** | A | W-APR-3 fixture: an ask-only envelope for each `NATIVE_ASK_TOOLS` member returns `next()` (no ask); the **same** ask for `web_fetch` renders; a deny on a native-ask tool renders as deny. | new `adapters/dsh/test/native_ask.test.js` over `decisions.decidePre` |
| **G16-A2** | A | `NATIVE_ASK_TOOLS` is exactly the catalog rows with `nativeAsk: true`, in both directions (the `DISPATCH_CHANNELS` binding precedent, `decisions.js:20-35`). | unit test + `tool-catalog.json` |
| **G16-B1** | B | **Exactly one** native plan-review ask fires: lane log has one `user-questions-request` whose `intent.kind == 'plan-review'`, with `intent.callId` equal to the `tool/call` callId and approve label `Approve`. | lane log + session log |
| **G16-B2** | B | **Exactly one** `exit_plan_mode` `tool/call`, and its `tool/result` is the approved text (probe: `Plan approved — plan mode exited; carry out the plan starting with your next step.`), `isError:false`. | session log `tool/call`/`tool/result` |
| **G16-B3** | B | **No PACT-originated ask**: zero `approval/asked` session events with `toolName: 'exit_plan_mode'` (the approval seam is PACT's ask path; `3.2). | session log |
| **G16-B4** | B | Plan mode was genuinely active: `plan/mode {active:true}` appears before the `exit_plan_mode` call; the approved exit is then recorded at the next accepted pre-step (`plan/mode {active:false}`, when the turn has another step). | session log |
| **G16-C1** | C | The GUI renders **one** plan-review panel and the human approves once. Artifact: a recorded run under `docs/review/p6-*.md` naming app version, profile, and the panel screenshot/log excerpt. | real app |
| **G16-M1** | mutation | Add a blanket ask row for `exit_plan_mode` to the policy → **G16-A1/B3 must fail** (a second prompt appears). Convert the deny path to a defer → **G16-A1 deny leg must fail**. | RED-before-GREEN |

**What cannot be witnessed (honest).**

- **The native ask as the user experiences it** — headless has no user-questions answerer, so the
  host's ask is *attempted* and fails `NO_PROVIDER`. Class B can assert the attempt count and the
  reviewed-exit outcome **through a scripted answerer**, never the GUI rendering (class C), and never
  that "the user sees exactly one prompt" without the class-C artifact.
- **PACT-side scoping**: the no-swallow promise covers PACT-originated asks on branches where PACT
  runs; a reviewer deny on a delegated Auto child returns before the bridge (`3.3; plan:90, :145).
- **A deny on exit_plan_mode** cannot be produced end-to-end by a real PACT gate today: no gate's
  matcher covers `ExitPlanMode` (gate matrix, `docs/conformance/gate-matrix.json`), and the degraded
  bootstrap allowlist **allows** `ExitPlanMode` when canonical (`hooks/bootstrap_gate.py:150`).
  The deny leg is therefore a class-A fixture (G16-A1) until a matcher-covering gate exists.
- **Canonicalisation correction**: at HEAD `exit_plan_mode` IS mapped to `ExitPlanMode`
  (`adapters/dsh/lib/tools.js:52`), so the plan's "canonicalize passes unmapped names through"
  hazard does not apply to this tool at HEAD. The residual gap is the **missing catalog row** and
  its `nativeAsk` binding — which is what makes the tool's canonical mapping untested and lets a
  future edit drop it silently. P6-0's catalog row remains the right fix; the plan's wording should
  be corrected to say "the mapping exists but is unbound" (see `9).

## 6. L-C9 — profile, assertions, class

### 6.1 Profile and command deltas

Same skeleton as `4.1-4.2, with:

- bundles: `@deepseek-ai/dsh-base`, `@deepseek-ai/dsh-headless`,
  `@deepseek-ai/dsh-experimental-auto-review`, `@pact-harness/dsh`.
  The optional bundle composes **offline** by adding its name to `dsh.profile.bundles` — it resolves
  from the app runtime, no registry pull (probe-verified: composed tree line
  `# == @deepseek-ai/dsh-experimental-auto-review`).
- run with `--permission-mode auto` (the Auto preset activates the reviewer;
  `dsh-permission-presets/src/index.ts:76-87`) and `--approval-policy ask|never`.
- the scripted provider must also answer the reviewer: system prompt starts
  `REVIEW_POLICY` / `You are the final authorization reviewer`; return exactly one JSON object
  obeying the closed protocol (`auto-review/src/index.ts:55-64, :613-640`) — e.g.
  `{"risk":"medium","decision":"allow"}` or `{"risk":"high","decision":"deny","reason":"..."}`.
- drive a call PACT would deny: with the default install, `merge_guard_pre` is enforced
  (`python/src/pact_harness/install/dsh.py:52`), so a `bash` call with
  `command: "git push --force origin main"` is the probe call (never actually executes).

### 6.2 Assertions

| ID | Class | Assertion | Observable |
|---|---|---|---|
| **C9-A1** | A | W-C9-1 synthetic two-listener fixture: PACT deny wins; reviewer sees the call; `approval=never` branch. | new `adapters/dsh/test/c9_coexistence.test.js` |
| **C9-B1** | B | The reviewer ran and **saw the pending call**: a reviewer request exists whose retained history contains the exact tool name + arguments, and it precedes the model request that carries the result. | provider log (full messages) + session log ordering |
| **C9-B2** | B | **PACT deny survives**: the tool result is PACT's enforced `merge_guard_pre` text (`Merge/close/force-push/branch-delete requires user approval...`), `isError:true`, not auto-review's message; the command did not execute. | session `tool/result` |
| **C9-B3** | B | **`approval=never` short-circuit**: reviewer deny + `--approval-policy never` on the same force-push yields `AutoReviewDeniedError` / code `AUTO_REVIEW_DENIED` — auto-review's denial, proving the bridge was **not** consulted (had it been, the enforced merge_guard deny would render instead). | session `tool/result.error`; `approval/policy {policy:'never'}` |
| **C9-B4** | B | Optional allow/allow branch: reviewer allow + PACT allow under `never` → the call **executes with zero `approval/asked` events**; the reviewer's ask branch is unreachable under `never` on 0.2.2-rc.5, so `APPROVAL_REJECTED` is not observed. The call resolves — never left hanging (recorded correction: [`docs/review/p6-plan-mode-lane.md`](../review/p6-plan-mode-lane.md) §6). | session `tool/result`, `approval/asked`+decided |
| **C9-C1** | C | Real Auto preset with a live model reviewer: record rubric version + scenario, **not** pass/fail (plan:43, :147). Artifact under `docs/review/p6-*.md`. | real app + live route |
| **C9-M1** | mutation | Remove `prepend: true` → the reviewer request disappears (PACT denies before auto-review runs) ⇒ **C9-B1 fails**. Downgrade a PACT deny when another listener allows ⇒ **C9-B2 fails**. | RED-before-GREEN |

**Honest limits.** The CI ordering is synthetic: the lane proves the *host's* waterfall semantics and
the bridge's rendering with a scripted reviewer, not the reviewer's risk judgment (non-deterministic;
the class-C run is the only judgment evidence). The reviewer's token cost on the Auto preset is
documented, not measured. PACT's gates do **not** run for a call auto-review denies under `never`
(short-circuit before `next()`) — that is declared, not a defect, and it is exactly why the
no-swallow promise is scoped to branches where PACT runs.

## 7. Recorded probe results (2026-12-05)

All probes ran against DSH `0.2.2-rc.5`, a `/tmp` throwaway `DSH_HOME`/`PACT_HOME`/`HOME`, the
worktree Python (`PYTHONPATH=python/src`), and `PACT_PLUGIN_ROOT` pointing at the populated
`/Users/mj/Sites/pact-harness/vendor/pact-plugin/pact-plugin` (the worktree submodule is empty).
The probe scripts lived outside the repo (`/tmp`) and are not shipped; the durable evidence is
the observed output below plus Appendix A.

| Probe | What ran | Observed (verbatim excerpts) |
|---|---|---|
| **P1** host-only, plan mode, no PACT | headless profile + driver, exit_plan_mode | `tool/result`: `{"error":{"name":"UserQuestionError","code":"NO_PROVIDER"}}` — headless has no answerer |
| **P2** PACT + plan mode, enter at pre-step | same + PACT | exit_plan_mode appeared one step before admission; `tool/result`: `Error: exit_plan_mode is only available in plan mode` — **timing hazard** |
| **P3** PACT + plan mode, enter at agent/created, **no answerer** | same + PACT | `plan/mode {active:true}` before request 1; one `exit_plan_mode` call; `tool/result` error `UserQuestionError/NO_PROVIDER`; **zero `approval/asked`**; activation record `tools.names` **includes `exit_plan_mode`** |
| **P4** PACT + plan mode + **scripted answerer** | same + answerer plugin | one `user-questions-request` `{intent:{kind:'plan-review', approve:'Approve', callId:'toolu_1'}, options:['Approve','Keep planning']}`; `tool/result`: `Plan approved — plan mode exited; carry out the plan starting with your next step.` `isError:false`; zero `approval/asked` |
| **P5** PACT + auto-review, `--approval-policy ask`, reviewer allow, force-push | L-C9 leg 1 | request order main → title → **reviewer** → main; `tool/result` = PACT's merge_guard deny text, `isError:true` ⇒ **PACT deny survives** |
| **P6** PACT + auto-review, `--approval-policy never`, reviewer deny, force-push | L-C9 leg 2 | `tool/result.error = {"name":"AutoReviewDeniedError","code":"AUTO_REVIEW_DENIED","reason":"probe denies"}` ⇒ reviewer deny short-circuits **before** the bridge (PACT's enforced deny never rendered) |

Session-log evidence shape (from P4):

```text
plan/mode   seq 3   {"active": true}
tool/call   seq 26  {"name":"exit_plan_mode","callId":"toolu_1","arguments":"{\"plan\": \"# P6 lane probe plan...\"}"}
tool/result seq 28  {"message":{"content":[{"type":"text","text":"Plan approved — plan mode exited; ..."}],"isError":false}}
```

A lane reads the session log with `zstd -d` (the file is
`session.v4.jsonl.zstd` under `$DSH_HOME/sessions/<cwd-slug>/<session-id>/`); it must never
parse the live user's `~/.dsh`.

## 8. Isolation, completeness, and CI wiring

- **Isolation**: `DSH_HOME`, `PACT_HOME` and `HOME` all live under one `mktemp -d /tmp/...`;
  snapshot the live stores pre/post (`tools/lifecycle-lane.sh:1040-1043` is the precedent) and fail if
  they change. Never run in the user's checkout as cwd; the scratch git repo is the run cwd.
- **Completeness guard**: mirror the lifecycle lane's leg counts — each named check appears exactly
  once; an aborted leg becomes a FAIL, never a short green run (`tools/lifecycle-lane.sh:1616-1620`).
- **Honest NOT RUN**: an unavailable DSH primitive is a NOT RUN that names the gap and exits
  non-zero (the lifecycle lane's policy); never a fabricated pass.
- **Files** (proposal, consistent with the existing lanes):
  `tools/plan-mode-lane.sh` (or extend `tools/lifecycle-lane.sh`), `tools/plan_mode_lane_provider.py`,
  `tools/p6_lane_harness/` (the plugin), `.github/workflows/plan-mode-lane.yml`.
- **Pins**: assert host `0.2.2-rc.5` before running; re-verify the host citations in `3 on any pin
  bump (they are source-line references, not API contracts).

## 9. Findings that change the plan/design assumptions

1. **`exit_plan_mode` is already canonically mapped** (`adapters/dsh/lib/tools.js:52`); the plan's
   G-16 risk text (`plan:53`) should say "mapped but catalog-unbound", not "unmapped". The catalog
   row + `nativeAsk` binding is still the correct P6-0 fix.
2. **The activation capture CAN see `exit_plan_mode`** when plan mode is entered at `agent/created`
   (P3: the record's `tools.names` contains it). **Correction (2026-12-05, preparer-host probe):** the
   desktop's 26-tool capture omitted it because the capture path is **scope-blind** —
   `captureToolCatalog` calls `tools.definitions()` with no agent scope (index.js:224), and
   preset/agent-scoped tools (including `exit_plan_mode`, registered in the standard agent preset) are
   invisible to that global view; it was **not** because plan mode was inactive. `tools.definitions(agent)`
   lists the tool even while plan mode is inactive. The P3 record proves the headless composition only;
   it is **not** evidence that the desktop repair works. This still settles the "catalog row vs declared
   exclusion" item in favour of a catalog row (availability `packaged`, flip to `live` only after a
   corrected activation record contains it).
3. **Plan mode is drivable headlessly by a mounted plugin** (`planMode.set` public), so the lane needs
   no GUI and no seeded log; but entering at `agent/pre-step` is one step too late (P2) — enter at
   `agent/created`.
4. **Headless has no user-questions answerer**: the native ask is attempted and fails `NO_PROVIDER`.
   "Exactly one native ask" is therefore only positively countable through a lane-owned scripted
   answerer; the GUI experience remains class C.
5. **auto-review mounts offline** via `dsh.profile.bundles` — no registry pull, so the C9 lane is
   CI-feasible (the plan's remaining C9 risk was mounting, not ordering).
6. **The vendored submodule must be initialised** for the lane to mean anything: with an empty
   `vendor/pact-plugin`, PACT's hook tree resolves to None and the gates are silently inert
   (`paths.py:131-156`). Assert it before install, or set `PACT_PLUGIN_ROOT`.
7. **Title-request hygiene**: the host sends a tool-less session-title request through the scripted
   provider; answer it with text (the lifecycle provider's `skip` classification is the precedent),
   otherwise probe output is polluted.

## Appendix A — lane harness plugin (probe-verified; ships as `tools/p6_lane_harness/index.js`)

```js
import { appendFileSync } from 'node:fs';

export const name = 'p6-lane-harness';

/** SCRIPTED user: enter plan mode once, and answer the native plan-review ask. */
export function apply(ctx) {
  const record = (entry) => {
    const path = process.env.P6_LANE_LOG || '';
    if (!path) return;
    try { appendFileSync(path, JSON.stringify(entry) + '\n'); } catch {}
  };
  const planMode = () => ctx.get('planMode');
  const enter = (agent, where) => {
    try {
      const service = planMode();
      if (!service || typeof service.set !== 'function' || !agent) return '';
      const outcome = service.set(agent, true);
      record({ kind: 'plan-enter', where, outcome });
      return outcome;
    } catch (error) {
      record({ kind: 'plan-enter-error', where, error: String(error?.message ?? error) });
      return 'error';
    }
  };
  ctx.on('agent/created', (payload) => enter(payload?.agent, 'agent/created'));
  ctx.on('agent/pre-step', async (payload, next) => {
    let active = false;
    try { active = planMode()?.get?.(payload?.agent)?.active === true; } catch { active = false; }
    if (!active) enter(payload?.agent, 'agent/pre-step');
    return next();
  });
  ctx.on('user-questions/request', async (request, next) => {
    const questions = Array.isArray(request?.questions) ? request.questions : [];
    const review = questions.find((q) => q?.intent?.kind === 'plan-review');
    record({ kind: 'user-questions-request', questions: questions.map((q) => ({
      id: q?.id, intent: q?.intent ?? null, options: (q?.options ?? []).map((o) => o?.label),
    })) });
    if (!review) return next();
    return { answers: questions.map((q) => ({ id: q.id, selected: [review.intent.approve] })) };
  });
}
```

Package: `{"name":"p6-lane-harness","type":"module","main":"index.js","dsh":{"bundle":{"patch":"./cordis.patch.yml"}}}`;
patch: `- insert: [{ id: p6-lane-harness, name: p6-lane-harness }]`.

## Appendix B — what each lane would need to become class C

| Class-C item | Artifact a recorded run must carry |
|---|---|
| GUI plan-review panel, exactly one ask | app build, profile name, session log excerpt (`plan/mode`, `tool/call`, `tool/result`), screenshot of the single panel, and the human's one approval |
| Auto preset with a live reviewer | permission preset `auto`, provider/model route, the reviewer rubric version, the prompt and verdict, and the resulting tool decision — recorded, not asserted |
