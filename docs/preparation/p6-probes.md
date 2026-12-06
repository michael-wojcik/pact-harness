# P6 PREPARE probes — forge readiness, plan-mode capture visibility, catalog live-capture root cause

> Run 2026-12-05, worktree `p6-dsh-integration` @ `9948504` (same tree as main at dispatch). Read-only on product code: this file is the only product-tree write.
> Inputs read: `docs/plans/p6-dsh-integration-plan.md`, `docs/plans/dsh-plugin-inventory.md`, `docs/plans/p6-plan-mode-control-feasibility.md`, `adapters/dsh/index.js` + `lib/{tools,decisions,tool-catalog}.*`.
> Host sources read from the installed DSH 0.2.2-rc.5 `app.asar` (read-only extraction; package paths below are relative to `dsh/node_modules/@deepseek-ai/`).
> Evidence classes (plan §Architecture): **A** harness-side CI unit/fake · **B** host-side but CI-reproducible through the real headless DSH runtime · **C** host-internal, recorded real-app/manual lane with an artifact (this file).
> Declared side effects: one private throwaway GitHub repo (marked for deletion below), and the bridge's own diagnostic `~/.pact/pact-harness/dsh-activation.json` was rewritten by a controlled agent-creation probe (same 27 names; disclosed in §3.3). **Historical — resolved:** the repository was deleted after this probe and the deletion verified with three independent reads (`docs/review/p6-forge-probe.md` §4); the activation-file rewrite was a probing side effect only and is not part of the P6 artifact.

## Verdict table

| # | Item | Verdict | Key evidence | Class | Honest limit |
|---|------|---------|--------------|-------|--------------|
| 1 | Forge provider readiness (P6-6) | **READY on github.com** — `gh auth status --hostname github.com` exits 0 (`ready`); token scopes include `repo`; repo-scoped reads against a throwaway repo succeed | provider `readiness()` runs exactly that command (`dsh-experimental-forge-github/src/provider.ts:343-356`); recorded command log §1 | C (recorded real-app lane) | GitHub only; readiness covers auth, not per-PR permissions; no change request was exercised (empty PR list) |
| 1b | Bridge-side status read without a shell | **Viable in principle, no consumer today** — the forge service is provider-neutral; the bridge would call `ctx.forge.readiness/watch/latest`; the `gh` child is host-side, not bridge-side | `dsh-experimental-forge/src/index.ts:113,193`; `.../forge-github/src/gh.ts:57-77`; bundle mounted by the desktop profile | A (source) for the API; C for "registered in a live session" | Live `ctx.forge` presence was NOT introspectable from a subagent (no bridge/doctor seam); "provider registers upstream" rests on profile+bundle source |
| 2 | Plan-mode capture visibility | **CAN appear — but never in the current capture path.** With an agent-scoped capture, `exit_plan_mode` is visible at `agent/created` without entering plan mode; the current unscoped capture is structurally blind to it | §2; `dsh-tools/src/index.ts:303-307,199-227`; `dsh-plan-mode/src/index.ts:280,375`; preset mount order `dsh-api-session-controller/src/agent.ts:262-274` | A for bridge behavior; C for the real activation record | The repair is not implemented; source-level scope semantics are not yet witnessed in a headless lane |
| 2b | Is a live plan-mode session required? | **No** for catalog capture. Only the *admission* witness (tool appears in a model request while active; G-16 single native ask) needs a live/real run | registration is unconditional; `definitions(scope)` omits `toolSet` and therefore does not evaluate `when` | C for the admission witness | Plan-mode admission behavior is unchanged and remains a class-B/C witness (W-APR-3), not a capture question |
| 3 | Catalog live-capture root cause | **Two defects, one root cause:** the capture inspects the deployment-global tools view only, and the record writer re-captures globally and clobbers any richer capture. In a preset-based profile every model-facing tool is agent-scoped, so the observed set is a structural subset (27), not a stale snapshot | §3; controlled re-capture experiment returned the identical 27 names | A for the bridge path (fake tools service); C for the recorded host behavior | The agent-scoped count after a repair is unmeasured; do not advertise a number before a recorded run |
| 3b | Recommendation | **Repair, not declared-only.** The minimal repair is small (two call sites + one precedence fix) and it converts 30 `catalog_tool_not_live` warnings from noise into a real drift signal; a declared-only row remains the fallback if the repair slips out of P6-0 | §3.4 | A | Scope decision belongs to the lead/P6-0; this probe recommends, it does not schedule |

---

## 1. FORGE READINESS (P6-6)

### 1.1 What the plugin's readiness actually checks

The GitHub provider's readiness probe is exactly one host command:

```ts
// dsh-experimental-forge-github/src/provider.ts:343-356
async readiness(host, signal) {
  const failure = this.hostFailure(host)            // configured-host check
  if (failure) return { state: 'unavailable', ... }
  const output = await this.gh(['auth', 'status', '--hostname', host], signal)
  if (output.exitCode === 0) return { state: 'ready', message: null }
  return { state: 'unauthenticated', message: firstLine(...) }
}
```

The child is host-side `execa('gh', ...)` with a scrubbed environment (names containing `KEY|PASSWORD|SECRET|TOKEN` are dropped), so `GH_TOKEN`/`GITHUB_TOKEN` never reach it and gh uses its own credential store (`dsh-experimental-forge-github/src/gh.ts:57-77`). The bridge never spawns a shell for this: it would call the registry service method `ctx.forge.readiness(repository, signal)` (`dsh-experimental-forge/src/index.ts:193-195`), which delegates to the provider by forge family.

### 1.2 Recorded probe (real app host, class C)

```
$ gh auth status --hostname github.com
github.com
  ✓ Logged in to github.com account michael-wojcik (keyring)
  - Active account: true
  - Git operations protocol: ssh
  - Token scopes: 'admin:public_key', 'gist', 'read:org', 'repo', 'workflow'
$ echo $?                     # provider readiness mapping: 0 => { state: 'ready' }
0
```

Token value is masked by gh and is not recorded here. `repo` is the scope the provider's read paths need (pull request/GraphQL reads); `workflow` covers check-run inspection.

Repo-scoped read path, against a throwaway private repo (created only for this probe; see §1.4):

```
$ gh repo create p6-probe-20261205-2128 --private --description "PACT P6 forge readiness probe; throwaway, safe to delete"
https://github.com/michael-wojcik/p6-probe-20261205-2128

$ gh api repos/michael-wojcik/p6-probe-20261205-2128 --jq '{full_name,private,default_branch}'
{"default_branch":"main","full_name":"michael-wojcik/p6-probe-20261205-2128","private":true}

$ gh pr list --repo michael-wojcik/p6-probe-20261205-2128 --state open --json number,title,state
[]

$ gh repo view michael-wojcik/p6-probe-20261205-2128 --json name,visibility,defaultBranchRef,isEmpty
{"defaultBranchRef":{"name":""},"isEmpty":true,"name":"p6-probe-20261205-2128","visibility":"PRIVATE"}
```

All of these commands exited 0. This exercises the provider's credential path (same `gh` + same keyring) and the repository/change-request read plumbing; the empty PR list is the `findByHead`-style read with no match, not a status snapshot.

### 1.3 Registration in the host profile (source evidence)

- The desktop profile lists the bundle: `/Users/mj/.dsh/profiles/desktop/package.json` → `@deepseek-ai/dsh-experimental-forge-bundle`.
- The bundle's patch mounts the registry **and** the GitHub provider unconditionally:
  `dsh-experimental-forge-bundle/cordis.patch.yml:6-9` → `@deepseek-ai/dsh-experimental-forge`, `@deepseek-ai/dsh-experimental-forge-github`.
- The registry registers a provider and announces `forge/providers-changed` (`dsh-experimental-forge/src/index.ts:29,113`); a bridge consumer would call the provider-neutral service methods and may listen to that event — the `gh` child stays host-side.

**Honest limit:** a subagent has no seam to introspect the live `ctx.forge` instance in the app process (the activation record's `services` block checks only `agentTeams/subagents/tools/sandboxPolicy`, `adapters/dsh/index.js:274-281`). So "the provider is registered in this running session" is source+profile evidence here, not an observed registration; a recorded console/doctor line or a headless mount would upgrade it to C/B.

### 1.4 Verdict and cleanup

- **Go/no-go for P6-6: GO as a probe-only deliverable.** Readiness is literally `gh auth status --hostname github.com` → `ready`; a bridge-side read needs no shell from the bridge; the provider is bundled in the desktop profile. P6-6 ships **no forge tool** (no PACT-owned consumer today — the plan's C1 decision stands).
- Post-P6 entry condition (unchanged): an approved consumer + the read-only status shape; any forge *mutation* still needs an enforced gate (native merge bypasses `merge_guard_pre`, Bash-only matcher).
- **Throwaway repo left in place, marked for deletion:** `michael-wojcik/p6-probe-20261205-2128` (private, empty). Delete with:
  ```
  gh repo delete michael-wojcik/p6-probe-20261205-2128 --yes
  ```
  This repo's remotes and this checkout were never touched.
  **Historical — resolved:** the repository was deleted after this probe and the
  deletion verified with three independent reads (`docs/review/p6-forge-probe.md`
  §4); the command above is retained as the recorded action history.

---

## 2. PLAN-MODE CAPTURE VISIBILITY

### 2.1 What the bridge captures

```js
// adapters/dsh/index.js:220-232
export function captureToolCatalog(ctx) {
  const tools = safeService(ctx, 'tools');
  if (!tools || typeof tools.definitions !== 'function') return null;
  const definitions = tools.definitions();   // :224  — NO scope argument
  ... names sorted, { capturedAt, names }
}
```

Called at `agent/created` with only the bridge context (`:1858`), and again from the record writer (`:270`) on every `record()` (`:2174-2180`), which late-init callbacks re-run (`:2218-2254`). The result is written to `{stateRoot}/pact-harness/dsh-activation.json` (`:657-669`), which `pact doctor` reads (`python/src/pact_harness/cli.py:664`).

`definitions(scope?, toolSet?)` documents itself: **"omitted selects the global view"**, and **"omitting toolSet inspects registered definitions without evaluating conditions"** (`dsh-tools/src/index.ts:303-307`). With no scope, `view(undefined)` has no own layer and no chain (`dsh-scope/src/store.ts:180-199`), so it returns the **deployment-global registrations only**.

### 2.2 Why `exit_plan_mode` is absent — the actual mechanism

In the web/desktop composition, the model-facing tool plugins are **agent-preset-scoped**, not deployment-scoped:

- The standard agent preset mounts the model-facing tool plugins (`tool-bash` `dsh-web-app/presets/standard.patch.yml:21-22`, `tool-fs`, `tool-fs-search`, `tool-skill`, `tool-goal`, `tool-subagent`, `tool-ask-user`, `tool-todo`, `tool-web`, …) and, inside a `planning` group with `isolate: { planMode: true }` (`:51-56`), `plan-mode` (`:57-58`).
- The deployment rows for those plugins are explicitly **disabled** so preset instances own them: `dsh-web-app/cordis.patch.yml:517-518` (`tool-bash`), `:536-537` (`tool-fs`), `:554-555` (`tool-skill`), `:566-567` (`plan-mode`), `:592-593` (`tool-subagent`), among others.
- The preset is bound to the agent's scope during the agent's **setup callback** (`dsh-api-session-controller/src/agent.ts:262-274`), which completes **before** serial `agent/created` listeners run (`dsh-agent-loop/README.md:110`). So at `agent/created` the preset's registrations are already in the agent's scope chain.
- `exit_plan_mode` is registered unconditionally with an admission condition: `ctx.tools.register(defineTool({...}), { when: ({agent}) => this.selectedActive(...) || planState(...).entered })` (`dsh-plan-mode/src/index.ts:280,375`). The README confirms admission ("disclosed progressively … admitted from the first step whose selected plan state is active", `dsh-plan-mode/README.md:93`) — but admission is a `toolSet` evaluation. Inspecting **registered definitions** without a `toolSet` does not evaluate `when` (`dsh-tools/src/index.ts:252-254` is where conditions *are* considered, for `executable()`).

Consequence:

- `tools.definitions()` (global view) can **never** see a preset-scoped tool, including `exit_plan_mode` — regardless of plan-mode state.
- `tools.definitions(agent)` (agent scope, no `toolSet`) **would** see `exit_plan_mode` once the preset is mounted — even while plan mode is inactive — because registration is unconditional and conditions are not evaluated.

### 2.3 Is a live plan-mode session required?

**No — not for capture visibility.** The visibility question is a scope/timing question, not a plan-mode-state question. A live plan-mode session is required only for the *separate* admission witness: that `exit_plan_mode` becomes admissible in a model request once active, and that exactly one native plan-review ask is rendered (the plan's W-APR-3 / G-16 witness). That witness belongs to the throwaway-profile lane, not to this capture probe.

**Repair dependency:** because the record writer re-captures globally and prefers that fresh capture over the passed-in previous capture (`buildActivationExtras`, `:270-273`), an agent-scoped capture at `agent/created` must be paired with a precedence fix, or the record write will immediately clobber it. See §3.4.

---

## 3. CATALOG LIVE-CAPTURE ROOT CAUSE

### 3.1 Observed state (recorded)

`pact doctor` (2026-12-05, worktree, state root `/Users/mj/.pact`):

```
tool catalog : 63 declared (27 observed), 31 mutating, 13 gated / 50 exempt, 2 unverified
activation   : mode shadow at 2026-12-05T21:17:47.451Z
warnings     : live_tool_not_in_catalog: propose_action, pua_reference
               catalog_tool_not_live: ask_user_question, bash, create_goal, cua, edit,
                 get_goal, glob, grep, job_kill, job_list, job_output, list_agents,
                 list_subagent_models, present, read, read_image, schedule_create,
                 schedule_edit, schedule_list, schedule_view, send_message, skill,
                 subagent, subagent_fork, todo_write, update_goal, wait_agent,
                 web_fetch, web_search, write   (30 rows total)
```

The activation record (`/Users/mj/.pact/pact-harness/dsh-activation.json`) held 27 names, all deployment-global registrations: PACT bridge tools, team-task tools, terminal tools, session-search tools, worktree/ralph/PUA tools, `working_directory`, `load_workspace_dependencies`. Every one of those 30 missing names is an **agent-scope** tool: the standard preset's toolbelt plus the `cua` bundle's per-agent tool (registered through `createScope(agent.ctx, agent)`, `dsh-cua/src/index.ts:379,403-427`, not the standard preset). The set is exactly the model-facing toolbelt — the same one that includes `exit_plan_mode`.

Catalog currently: 63 rows = 51 `live` + 8 `packaged` + 4 `bridge`; observed block says `{dshVersion: 0.2.2-rc.5, profile: "pact", at: 2026-12-02}`; **no `nativeAsk` field** and **no `exit_plan_mode` row** exist (`adapters/dsh/lib/tool-catalog.json`; `grep -c nativeAsk` = 0).

### 3.2 Root cause (two defects)

1. **Unscoped capture.** `captureToolCatalog` calls `definitions()` with no scope (`:224`), so in a preset-based profile it records only the deployment-global subset. This is structural, not stale: it is the correct global view.
2. **Record-writer clobber.** `buildActivationExtras` does `tools: capturedTools ?? options.tools ?? null` (`:273`, inside `:269-280`), i.e. a fresh global capture **wins over** the previously captured tool set passed in `options.tools`. The doc comment above it says the opposite intent ("apply() passes the previous capture … so an unmounted service at plugin load cannot erase a later, richer capture"). Because `record()` → `activationExtra()` → `buildActivationExtras` re-captures globally on every write, even a future correctly-scoped capture would be overwritten at write time.

The plan's "26 tools" is the same record one bridge tool earlier in the arc; the count is now 27. The record is host state, so it drifts with bridge registrations (its `registrations` block already names `pactAgentMemoryAppend`), and `record()` re-runs from several late-init callbacks (`:2218-2254`). Do not treat 26 or 27 as a fact about the host toolbelt.

### 3.3 Controlled agent-creation re-capture (recorded)

To distinguish "stale record" from "structurally partial capture", a fresh agent was created through the host subagent tool (`preparer-host/capture-probe`, one no-tool turn, now finished) and the record was re-read:

```
BEFORE: sha256 a778b082…  mtime 2026-12-05 16:17:47  capturedAt 2026-12-05T21:17:47.450Z  names 27
AFTER : sha256 1cc4d206…  mtime 2026-12-05 16:22:33  capturedAt 2026-12-05T21:22:33.971Z  names 27  (identical set)
```

So the `agent/created` capture path **does** run and **does** rewrite the record; it returns the identical 27 because it takes the global view. That rules out "the record was never refreshed" and confirms the structural explanation. (Disclosure: this probe rewrote the bridge's diagnostic activation record; it is not product code and its content is the same set.)

### 3.4 Recommendation: repair vs declared-only

**Repair — it is the smaller honest change, and it fixes the evidence base for every capability claim, not just `exit_plan_mode`.** Declared-only is the fallback if P6-0 cannot absorb the repair.

Minimal change (bridge only, no ABI, no host change):

1. `captureToolCatalog(ctx, agent)`: call `tools.definitions(agent)` when `agent` is supplied, else `definitions()` (keep the global capture as the init-time fallback).
2. At `agent/created` (`:1858`): pass the created agent — **lead-only** (`events.roleOf(ctx, payload.agent) === 'lead'`) so the shared record is deterministic; subagent creation keeps the previous capture.
3. `buildActivationExtras`: prefer the supplied capture — `tools: options.tools ?? captureToolCatalog(ctx) ?? null` — matching the existing doc comment's intent. Without this, step 2 is clobbered at write time.
4. (Recommended, not required for P6-0) re-record on `tools/change` for the lead agent so a preset switch (`agent-presets/recompose`, which emits `tools/change` in `dsh-agent-preset-registry/src/index.ts`) cannot leave a stale record.

Tests (class A, CI):

- `adapters/dsh/test/wire.test.js`: fake tools service where `definitions()` returns the global subset and `definitions(agent)` returns global+preset; assert the `agent/created` record contains `exit_plan_mode` and a core tool. RED-before-GREEN: run the same fixture against the current code — record lacks them. Add a second assertion that `record()` after the capture does not erase the agent-scoped set (guards defect 2).
- `adapters/dsh/test/tool_catalog.test.js`: adding the `exit_plan_mode` row automatically binds `canonicalize('exit_plan_mode') === 'ExitPlanMode'` via the existing B1 test (`:207-220`); consider an explicit canonical assertion since no test pins that mapping today.

Catalog/declaration consequences:

- Row shape (recommended, P6-0): `native: exit_plan_mode`, `canonical: ExitPlanMode`, `mutating: false`, `channel: tool`, `policy: exempt` (reason: native plan-review ask; the host owns the user interaction and writes no workspace content), `appliesTo: ["dsh"]`, `nativeAsk: true`, `availability: "packaged"`, `evidence: "source"`. Flip to `live` only after a recorded real-app activation record actually contains the tool (class C artifact), never by assumption.
- `nativeAsk` is a documentation/binding artifact (the runtime constant is `NATIVE_ASK_TOOLS` in `lib/decisions.js`, test-bound to these rows); the defer rule suppresses ASK only, at the ask decision (`lib/decisions.js:143,197`), and a deny must never become a defer.
- Fix `docs/platforms/dsh.md:311-313` ("60 rows … 62 once …") to 63 and record the `nativeAsk` field; re-stamp the observed block after the repair (see §4.3).

Fallback if the repair slips: declare `exit_plan_mode` `availability: "packaged"` with the reason "agent-preset-scoped; the activation capture inspects deployment-global registrations only", and explicitly declare the 30 `catalog_tool_not_live` warnings a known false-positive class in `docs/platforms/dsh.md`. That is honest but loses the live-drift signal for 30 rows — which is why repair is recommended.

---

## 4. Cross-cutting findings for the plan

### 4.1 Plan claim to correct (P6-3)

Plan line 53 / P6-3 says `exit_plan_mode` "is registered unconditionally … disclosed only while plan mode is active" and treats bridge-capture visibility as unverified. Refinement: registration is unconditional and **preset-scope**, admission is conditional; the current capture is unscoped, so the tool never appears. Therefore (a) no live plan-mode session is needed to make it *visible*; (b) the capture repair, not a probe run, is the P6-3 prerequisite for any live row; (c) the admission/native-ask witness (W-APR-3) still needs the throwaway-profile lane.

### 4.2 `nativeAsk` and the swallow risk

`exit_plan_mode` **is** in the canonical vocabulary (`lib/tools.js:52`), and the degraded `bootstrap_gate` read-only allowlist includes `ExitPlanMode` (`vendor/pact-plugin/pact-plugin/hooks/bootstrap_gate.py:145-150`, routed as `permissionDecision: "defer"`). The "swallow the native plan-review ask" path therefore requires the mapping to be absent/broken (a host rename, an alias) — which no test currently pins, because the missing catalog row is also the missing binding. The P6-0 row + `nativeAsk` + the B1 catalog test close that gap; the G-16 defer rule must not turn a deny into a defer.

### 4.3 Observation/model state to fix with the repair

- The observed block says `profile: "pact"` (base-only) while the record it describes was written by the **desktop** host; the doctor reads one shared record path (`cli.py:664`) and warns `gate_profile_ambiguous` for two profiles. Availability is profile- and preset-dependent: the observed block should record `profile`, `agentPreset`, and the capture scope (global vs agent) so a `live` claim cannot silently describe a different composition.
- The 30 `catalog_tool_not_live` warnings are one root cause, not thirty drift findings; after the repair the doctor's live-drift check becomes meaningful for the first time in a preset-based profile.
- Expected post-repair state (do **not** advertise a count before a recorded run): observed should rise from 27 toward the 63 declared minus genuinely absent rows; only then re-stamp `observed.at`.

## 5. Residual risks / honest limits

- `exit_plan_mode` visibility after repair is source-derived; it is not yet witnessed in a headless/real lane. The first real activation record containing it is the class-C artifact to attach.
- The forge registration claim rests on profile+bundle source; the running-session `ctx.forge` instance was not observed (no seam). A headless mount lane or a doctor service row would close it.
- `gh` readiness proves credentials, not repository permissions; the repo-scoped read above is the compensating evidence, and the throwaway repo is empty (no PR status snapshot was read).
- The probe rewrote the diagnostic activation record (§3.3); no product file was changed, and the record content is unchanged in substance.

## 6. Reproduction index

| Command | Purpose |
|---------|---------|
| `gh auth status --hostname github.com` | provider readiness (exit 0 ⇒ ready) |
| `gh repo create p6-probe-20261205-2128 --private …` | throwaway repo for repo-scoped reads |
| `gh api repos/michael-wojcik/p6-probe-20261205-2128` | provider repository read path |
| `gh pr list --repo … --state open --json number,title,state` | change-request head lookup (empty) |
| `pact doctor` | declared/observed catalog + warnings |
| `node /tmp/asar-read.js read dsh/node_modules/@deepseek-ai/<pkg>/src/…` | host source citations (read-only asar extraction) |
| `shasum -a 256 /Users/mj/.pact/pact-harness/dsh-activation.json` | activation-record before/after probe |
