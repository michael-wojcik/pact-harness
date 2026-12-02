# P2 tool/agent coverage and enforcement — implementation design

**Status:** architecture deliverable for milestone P2 (G-07, G-08, G-10, G-20, G-21, G-22, G-26), branch `p2-enforcement`, based on `addb087`.
**Consumers:** one JS bridge coder (`adapters/dsh/`), one Python coder (`python/src/pact_harness/`), and the lead for `docs/conformance/gate-matrix.json` and the docs edits (lead decision 5).
**Evidence base:** `docs/plans/p2-enforcement-scope.md` (six binding lead decisions), `docs/preparation/p2-enforcement-research.md`, `docs/roadmap.md` §4/§5, `docs/architecture/p1-event-memory.md`. DSH citations re-verified in the installed DSH 0.2.2-rc.5 sources (extracted read-only to `/tmp/dsh-p2-src/dsh/node_modules/@deepseek-ai/`); repo citations are at `addb087`. The six lead decisions are fixed and not reopened.

## 0. Scope, goals, non-goals, component map

One change set, implemented in the decided order: **(1)** tool catalog + doctor guard (G-22/G-26), **(2)** gate matrix + `pact mode` (G-10/G-20), **(3)** the two bridge policy rules `run_code_capability` (G-07) and `native_dispatch` (G-08), **(4)** the G-21 plan amendment (docs only). Design only: no code, tests or vendor edits; T2 is the ceiling; the lead commits the matrix.

**Goals:** every mutating host channel is mapped to a PACT gate or declared exempt with a reason, and `pact doctor` fails when it is neither; every refusal-capable gate has a declared mode, parity claim and promotion rule; runtime mode is editable per gate and printed by doctor; `run_code` and native dispatch carry a visible, declared bound rather than an assumed one.
**Non-goals:** promoting any gate beyond today's two enforced ones; T3; vendor edits; a second task board (G-21); approval-surface mapping (G-16); a SubagentStop control channel; inspecting workflow scripts (they are denied, not analysed).

| Component | Artifact / seam | Owner |
|---|---|---|
| Tool catalog | `adapters/dsh/tool-catalog.json` → `conformance/catalog.py` → doctor | JS writes the file; Python checks it |
| Gate matrix SSOT | `docs/conformance/gate-matrix.json` → `conformance/gates.py` → doctor + tests | lead commits the file; Python reads it |
| Mode table | profile `cordis.patch.yml` → `normalizeConfig` → `decisions.modeOf` → activation record | JS + Python (one renderer) |
| Policy rules | `lib/decisions.js` ← `index.js` `tools/pre-execute`; `sandboxPolicy` service | JS |
| Wire/sinks + activation record | `index.js` `wire()`, `recordActivation` | JS |
| Platform docs | `docs/platforms/dsh.md`, `docs/plan.md` (§7) | lead |

## 1. Verified platform facts (design depends on these)

| # | Fact | Evidence |
|---|---|---|
| F1 | `ctx.sandboxPolicy.resolve({session})` returns `{mode, workspaceRoot, additionalWritableRoots?, sessionId?}`; modes are `read-only\|workspace-write\|danger-full-access`. The service is base-mounted and declared on Context. | `dsh-sandbox-policy/src/index.ts:82-86,208-220`; `dsh-base/cordis.patch.yml:243-244` |
| F2 | A PTC inner call is an ordinary `ToolExecutionInput` `{callId,rootCallId,name,arguments,agent?,parent?}`; `parent` is an opaque token with no `callId`, so the bridge knows **that** a call is a sub-dispatch (`is_sub_dispatch`) but never which call is its parent (`parent_call_id` is always absent). | `dsh-tools/src/contracts.ts:175-203`; `adapters/dsh/lib/events.js:204-205` |
| F3 | `ctx.tools.definitions(scope?)` is public and returns the registered definitions; calling it without a scope returns the global view. | `dsh-tools/src/index.ts:305-317` |
| F4 | The `agent.spawn.pre` event carries only `{subagent_type,name,prompt,description,run_in_background}`; the native tool name is dropped, so `subagent`, `subagent_fork` and `spawn_teammate` are indistinguishable in today's event. | `adapters/dsh/lib/events.js:187-197` |
| F5 | `pact_agent` requires `subagent_type`; native `subagent`/`subagent_fork` have no such argument; `workflow` takes `script`; `ralph` takes `objective`. | `adapters/dsh/index.js:329-351`; `dsh-tool-subagent/src/index.ts:218-260`; `dsh-tool-workflow/src/index.ts:334-336`; `dsh-tool-ralph/src/index.ts:74-80` |
| F6 | A directive's `rule` is the hooks.json registration name — the gate id the matrix and the mode table key on. | `engine.py:119-138`; `decode.py:149`; `lib/decisions.js:11-15` |
| F7 | DSH readiness is `status == 'pending' && taskReady(...)`; an `in_progress` task is already claimed and cannot be re-claimed (`TEAM_TASK_BLOCKED`), which is why a re-claim of an assigned task fails and is not a blocker. | `dsh-agent-team/src/task-view.ts:53`; `task-board.ts:142-147` |
| F8 | `dsh-activation.json` is the bridge's live-state witness (mode, enforceGates, registrations) and doctor already reads it. | `adapters/dsh/index.js:555-568,1303-1308`; `cli.py:337-345,438-446` |
| F9 | `MUTATING_TOOLS` is defined and unread; Python `CANONICAL_TOOLS` lacks `RunCode` although the bridge emits it; the DSH adapter declares no catalog. | `runtime/vocabulary.py:18-47`; `lib/tools.js:44`; repo grep: definition only |
| F10 | The plan promises `pact mode` + a per-gate table; install writes only `mode` + `enforceGates`. | `docs/plan.md:367`; `install/dsh.py:165-193` |

## 2. Decisions (lead decisions fixed; these are the architect's choices within them)

| # | Decision | Alternatives rejected | Why |
|---|---|---|---|
| A1 | Catalog authority = checked-in `snapshot` + the activation-time live list. **Declarative gaps fail; live drift warns.** | equality against the live SDK list | The live list is profile-derived and moves (the research's 52-tool list already omits a bridge tool (`pact_task_metadata`)); equality would red healthy profiles. |
| A2 | Row `availability: live\|packaged\|bridge` distinguishes the live catalog, packaged-but-unmounted tools, and bridge-registered tools. Verified: `office_render` is read-only, while `office_convert`/`office_recalculate` are `packaged` + `evidence: unverified` (A10). | treating packaged rows as live | Decision 3: carry them, but declare the unverified state. |
| A3 | `parity: proven` requires a real-hook verdict witness through the DSH frame. `git_commit_check` gets one in P2 (extends `worker.test.js:86`); a grandfathered row (`parity: input` + `grandfathered: "M2"` + doctor warning) is the fallback **only** if a deterministic attempt flakes. | grandfathering up front | A permanent exception becomes an unwitnessed claim; the witness is ~15 lines. |
| A4 | Matrix `mode` = declared baseline (install defaults, docs, tests). Runtime truth = profile `gates` table + activation record; doctor compares and warns on drift. | matrix as runtime mode SSOT | A committed repo file cannot be the runtime truth for wheel installs and for `pact mode` edits. |
| A5 | `off` = drop that gate's directives at every render sink, no log. Hook processes still run; per-row `sideEffects` names non-directive effects. | "off skips hook evaluation" | The bridge cannot skip one registration inside the worker; claiming otherwise would be false. |
| A6 | Mode resolution: explicit `gates[id]` > `enforceGates` membership (global shadow only) > global mode. Vendor `PACT_*` env vars compose as an **AND** constraint; the activation record captures them; doctor warns on conflict. | "env var overrides the table" | A vendor env var can suppress a hook's deny but cannot create one; only an AND is honest. |
| A7 | Spawn policy keys on new `payload.native` and `payload.agent_preset` (F4); the event contract's payload is a free object (`event.v1.json:42`), so no contract version change. | infer native from argument shape | Argument shape is ambiguous; the native name is exact. |
| A8 | Catalog is conformance evidence, not runtime config. The runtime dispatch-channel set is a constant in `lib/decisions.js` bound to catalog `channel: dispatch` rows by a JS test. | read the JSON at boot | One less runtime failure mode; the binding test keeps one truth. |
| A9 | `run_code_capability` refuses the transport in enforce mode **unconditionally** (including when the sandbox policy is unavailable — fail-closed): PTC command execution and network are neither gateable nor sandbox-bounded, so no session policy makes the channel bounded. `shadow` keeps PTC usable and logs the would-deny. | allow under workspace-write (the review's first reading) | The macOS seatbelt profile is `(allow default) (deny file-write*)` and the bwrap profile has no `--unshare-net`, so `workspace-write` bounds file writes only; a PTC program can run a force-push with no `tool.pre` event. A visible bound that does not bound execution would be a false claim. |
| A11 | Directive kinds `inject`, `notify` and `block` gain a `gate` attribution field (additive, optional in the contract, set by `decode.py` from the emitting hook), so the per-gate mode table can filter every sink. `deny` keeps `rule`. The bridge keys on `directive.gate ?? directive.rule`. | keying only on `rule` (the cold review's blocking finding) | `rule` is allowed only on `deny`, so `off`/`enforce` were unreachable for `inject`/`block`/`notify`, and the four tests asserting otherwise used a shape the contract rejects. |
| A10 | Decision 3's `office_*` rows follow its intent but correct its premise (the `Write` mapping is **catalog-declared only, not implemented** in the bridge; the rows are exempt with `canonical: null` and `declaredOnly: true`): source shows `office_render` is read-only (`kind: 'read'`) and `office_convert`/`office_recalculate` take `input` and return a temp file whose destination the model copies with a gated Bash call. The catalog marks render read-only/exempt; convert/recalculate are exempt too (`canonical: null`, `declaredOnly: true`, `evidence: unverified`) with a reason naming that the copy into place is a gated Bash call and that decision 3's `Write` mapping is catalog-declared only — the bridge emits the native name. | mapping all three to `Write`; exempting convert/recalculate silently | The verified argument shape and side effect differ from the decision's assumed `file_path` write; hiding that would misstate what the gate sees. |

## 3. Interface A — adapter tool catalog (G-22, G-26)

**File:** `adapters/dsh/lib/tool-catalog.json` (ships with the bridge package; read by `conformance/catalog.py` and the doctor, never by the runtime).

```json
{
  "schemaVersion": 1,
  "observed": {"dshVersion": "0.2.2-rc.5", "profile": "pact", "at": "2026-12-02"},
  "snapshot": {"source": "PTC SDK bindings (Object.keys(tools))", "tools": ["ask_user_question", "bash", "...52 names"]},
  "unsupportedCanonical": [
    {"canonical": "NotebookEdit", "appliesTo": ["claude-code"], "reason": "no DSH native tool"},
    {"canonical": "TaskStop", "appliesTo": ["claude-code"], "reason": "no DSH stop tool (G-09)"}
  ],
  "tools": [
    {"native": "bash", "canonical": "Bash", "mutating": true, "channel": "tool", "policy": "gated",
     "gate": "merge_guard_pre", "appliesTo": ["dsh"], "availability": "live", "evidence": "witness"},
    {"native": "job_kill", "canonical": null, "mutating": true, "channel": "tool", "policy": "exempt",
     "gate": null, "appliesTo": ["dsh"], "availability": "live", "evidence": "source",
     "reason": "no PACT gate models job lifecycle; the host has no matching hook"},
    {"native": "office_render", "canonical": null, "mutating": false, "channel": "tool", "policy": "exempt",
     "gate": null, "appliesTo": ["dsh"], "availability": "packaged", "evidence": "source",
     "reason": "render-only: returns images and writes nothing"},
    {"native": "office_convert", "canonical": "Write", "mutating": true, "channel": "tool", "policy": "gated",
     "gate": "bootstrap_gate", "appliesTo": ["dsh"], "availability": "packaged", "evidence": "unverified",
     "reason": "guards the input path only; the destination copy is a gated Bash call"},
    {"native": "pact_agent", "canonical": "Agent", "mutating": true, "channel": "bridge", "policy": "gated",
     "gate": "dispatch_gate", "appliesTo": ["dsh"], "availability": "bridge", "evidence": "witness"}
  ]
}
```

**Row rules.** `channel: tool\|dispatch\|ptc-transport\|bridge`; `policy: gated\|exempt`; `evidence: witness\|source\|unverified`; `gate` names a hooks.json registration or a matrix policy. `run_code` is `channel: ptc-transport`, `canonical: RunCode`, `mutating: true`, `policy: gated`, `gate: run_code_capability`; `workflow`/`ralph` are `channel: dispatch`, `gate: native_dispatch`; `office_render` is read-only and exempt; `office_convert`/`office_recalculate` are **exempt** as well: no bridge canonical mapping exists (the frame carries the native name), they return a temp artifact, and the copy into place is a gated Bash call — A10's `Write` mapping is catalog-declared only, not implemented. Bridge rows are `pact_agent` (`Agent`) and `pact_task_metadata` (`TaskUpdate`). Mutating exempt rows from the research: `job_kill`, `schedule_create/edit`, `create_goal/update_goal`, `create_worktree`, `terminal_open/close/signal`, `cua` (its reason names desktop input as an un-gated command channel), `working_directory`, and `send_message` (no PACT gate refuses it: `bootstrap_gate`'s `_BLOCKED_TOOLS` is Edit/Write/Agent/NotebookEdit). `terminal_send` stays `Bash` (gated); the bridge synthesises the gate-visible command from its `text` even when `submit` is false, because the text is a pending execution.

**Completeness + failure strings** (`conformance/catalog.py::evaluate_catalog`): every `MUTATING_TOOLS` name covered by a `dsh` row or `unsupportedCanonical` → `mutating_tool_unmapped: <canonical>`; mutating row without canonical or exemption reason → `mutating_row_without_coverage: <native>`; gated row with an unknown gate or a matcher that does not admit its canonical → `declared_gate_unknown: <gate>` / `gate_does_not_match_tool: <gate> <canonical>`; snapshot name absent from rows, or a `live` row absent from the snapshot → `snapshot_tool_unmapped: <native>` / `live_row_not_observed: <native>`; duplicate native → `duplicate_native: <native>`; empty exemption/unsupported reason → `exempt_without_reason: <native>`. `unverified` rows are doctor **warnings** (`catalog_row_unverified: <native>`), not errors.

**Doctor JSON:** `"tool_catalog": {"rows": [...], "failures": [...], "warnings": [...], "summary": {"declared": N, "observed": M, "mutating": X, "gated": Y, "exempt": Z, "unverified": U}}`. **Text:** `tool catalog : {declared} declared ({observed} observed), {mutating} mutating, {gated} gated / {exempt} exempt, {unverified} unverified`; failure lines go to the existing `errors`/exit path. Activation drift is doctor-only: a live name missing from the catalog → warning `live_tool_not_in_catalog: <native>`; a `live` row missing from the activation snapshot → warning `catalog_tool_not_live: <native>`.

**Declaration:** `DshAdapter.tool_catalog = "adapters/dsh/tool-catalog.json"` (class attribute; the doctor resolves it against `find_harness_root()`). Missing catalog/unreadable = one warning (`tool catalog unavailable: ...`), never a traceback.

## 4. Interface B — gate matrix and promotion policy (G-10)

**File:** `docs/conformance/gate-matrix.json` — committed by the **lead** (decision 5); doctor, tests and the docs table read it. Rows: `{gate, kind: hook|policy, hook, module, event, matcher, control: deny|ask|block|steer|none, reads[], emitter, mode: off|shadow|enforce, parity: proven|input|absent|blocked, witness[], sideEffects[], promotion: {eligible, blockedBy[]}}`.

| gate | event | matcher | control | baseline mode | parity | witness / blocker |
|---|---|---|---|---|---|---|
| merge_guard_pre | PreToolUse | Bash | deny | enforce | proven | `worker.test.js:86` (real hook, real force-push) |
| git_commit_check | PreToolUse | Bash | deny | enforce | proven | new `worker.test.js` case (real hook, staged secret) |
| bootstrap_gate | PreToolUse | none | deny | shadow | absent | false-positive risk; promote last |
| wait_filler_gate | PreToolUse | Bash | deny | shadow | absent | low value |
| dispatch_gate | PreToolUse | Agent | deny | shadow | absent | P2 input parity; P3 verdict parity |
| worktree_guard | PreToolUse | Edit\|Write | deny | shadow | blocked | UNVERIFIED 1: `PACT_WORKTREE_PATH` reaching hook children |
| pin_staleness_gate | PreToolUse | Edit\|Write | deny | shadow | absent | inert (#1651) |
| pin_caps_gate | PreToolUse | Edit\|Write | deny | shadow | absent | promote after worktree_guard |
| task_claim_gate | PreToolUse | Edit\|Write\|Bash | none | shadow | absent | never denies; not promotable |
| handoff_ordering_gate | PreToolUse | TaskUpdate | deny | shadow | blocked | G-39, G-40, G-41 — excluded from P2 |
| stop_background_gate | Stop | none | block | shadow | absent | P2 input parity; P3 verdict parity |
| validate_handoff | SubagentStop | none | block | shadow | blocked | no DSH control channel for `subagent/end` |
| run_code_capability | tool.pre | run_code | deny | shadow | absent | policy row; witness in §6 |
| native_dispatch | agent.spawn.pre / tool.pre | dispatch channels | deny | shadow | absent | policy row; witness in §6 |

The committed `docs/conformance/gate-matrix.json` is authoritative; this table is the design-time snapshot, and `test_gate_matrix.py` enforces that the block in `docs/platforms/dsh.md` equals the matrix render.

**Promotion policy (rendered in `docs/platforms/dsh.md`; all must hold).** P1 emitter witness (event emitted, declaration-bound). P2 input parity (every `reads` key is produced by `normalizeArguments`). P3 verdict parity (the same operation through a direct Claude frame and the DSH-synthesised frame yields the same directive set; the witness names the test). P4 a DSH sink exists for the directive kind. P5 fail direction (unreachable harness denies in enforce). P6 doctor visibility (row prints mode/parity/witness). No **matrix row** may claim `enforce` without `parity: proven`; a fixture that promotes one with `parity: absent` must fail. A **runtime** profile/activation entry may opt in: the gate acts and the doctor warns `gate_enforced_without_parity_runtime: <gate> (source: ...)` instead of erroring.

**Test:** `python/tests/test_gate_matrix.py` — (1) every matrix hook exists in the registry with the same event/matcher; every PreToolUse/Stop/SubagentStop refusal-capable registration has a row; (2) enforce rows have `proven` + non-empty witness; (3) mutation: a copy promoting `worktree_guard` with `parity: absent` reports `gate_enforced_without_parity: worktree_guard`; (4) `grep -n "gate-matrix:begin" docs/platforms/dsh.md` block equals `render_markdown(matrix)`; (5) `handoff_ordering_gate` is `eligible: false` with G-39/G-40/G-41 in `blockedBy`.

## 5. Interface C — `pact mode` and the per-gate table (G-20)

**Storage:** the profile's managed block in `{DSH_HOME}/profiles/{profile}/cordis.patch.yml` (`install/dsh.py:32-33,165-193`), new `gates:` mapping; the bridge resolves it and records the result in `dsh-activation.json`.

```yaml
- id: pact-dsh
  config:
    mode: shadow
    enforceGates: [merge_guard_pre, git_commit_check]
    gates:
      worktree_guard: enforce
      bootstrap_gate: off
```

**Resolution (`lib/decisions.js`):** `modeOf(rule, settings)` — explicit `settings.gates[rule]` if present; else `off`→`off`; `enforce`→`enforce`; in `shadow`, `enforce` iff `rule ∈ enforceGates`, else `shadow`. `shouldEnforce(rule, settings) = modeOf(...) === 'enforce'`. `visibleDirectives(directives, settings)` drops `off` directives; every sink uses it (pre, post, pre-step, turn-stop). `normalizeConfig` validates `gates` as an object of `off|shadow|enforce` values.

**CLI:** `pact mode [--adapter dsh] [--profile pact] [--dsh-home DIR] [--gate ID=MODE ...] [--all MODE] [--json] [--dry-run]`.
- Read (no edit flags): table of `gate | event | control | mode | source | parity | eligible`; source `profile|activation|enforceGates|global|default`. `--json` emits `{adapter, profile, patch_path, gates: [...], source}`.
- Edit: validate every id against the matrix (`unknown gate "x"; known: ...`, exit 2; bad mode → `mode must be one of off, shadow, enforce`; `--gate` with `--all` → error); strip and re-render the managed block idempotently, preserving `mode`, `enforceGates`, `playbook`, `python`; print the diff lines. No managed block → `no pact-harness block in <path>; run pact install dsh --profile <name>` (exit 2).
- The installer's `managed_block()` gains the same `gates` rendering so `pact install` and `pact mode` share one renderer.

**Doctor:** after the event-coverage line, `gate matrix : {total} controls ({gates} gates + {policies} policies), {enforced} enforced, {ineligible} ineligible` then one line per row (`  {gate:28} {mode:7} parity {parity:8} {witness|blockedBy}`). JSON `"gates": {"rows": [...], "enforced": [...], "failures": [...], "warnings": [...]}`. Errors: `gate_enforced_without_parity: <gate>` (a **matrix row** claiming enforce with parity not proven); the check is suppressed when the effective global mode is `off` (the bridge never wires then), where the doctor instead warns `gate_ignored_under_global_off: <gate>` per ignored entry; `unknown_gate_id: <id>` (patch/activation id absent from the matrix); `gate_matrix_load_failed: <reason>` (a checkout whose committed matrix is corrupt or missing — a wheel with no matrix only warns); `invalid_profile_global_mode: <value>`; `invalid_profile_gate_mode: <gate>=<value>`; `invalid_profile_enforce_gates: <value>`; `profile_shape_invalid: <detail>` (a structurally invalid `gates:`/`enforceGates:` value the bridge would reject at load). Warnings: `gate_enforced_without_parity_runtime: <gate> (source: profile|activation|enforceGates|global)` (runtime opt-in for a parity-unproven gate); `gate_mode_drift: <gate> patch=<x> activation=<y>`; `gate_env_conflict: <gate> bridge=enforce <PACT_VAR>=<value>`; `gate_profile_ambiguous: <names>` (several pact-harness profiles — profile checks skipped). Text prints the effective source.

## 6. Interface D — bridge policy rules (G-07, G-08)

**Hook point:** `adapters/dsh/lib/decisions.js::policyRefusal(event, context)`, called from `index.js` `tools/pre-execute` (`index.js:1032-1038`) **before** `ask(deps, settings, event)`. It evaluates only the rules whose `modeOf(rule, settings)` is not `off` and returns `{rule, reason}`; the caller returns `{kind: 'deny', reason}` immediately when `shouldEnforce(rule, settings)` is true, logs `pact-dsh: PACT would have denied (<rule>): <reason>` in shadow, and does nothing in `off`. Rule ids are matrix policy rows, so each is governed independently.

**`run_code_capability`** (matcher `event.tool.native === 'run_code'`; it is the transport call only — a nested call carries its own native name). **The transport is refused in enforce mode, unconditionally.** The DSH sandbox policy confines *file writes only*: the PTC worker can still spawn processes and reach the network (the macOS seatbelt profile is `(allow default) (deny file-write*)`; the Linux bwrap profile has no `--unshare-net`). A PTC program can therefore run `git push --force` or commit a staged secret with no `tool.pre` event and no PACT verdict, so no session policy makes the channel bounded, and the only honest enforce-mode behaviour is to refuse it.

| Condition | enforce | reason |
|---|---|---|
| every call | deny | `run_code is refused in enforce mode: the PTC transport can execute commands and reach the network with no PACT gate, and the DSH sandbox bounds file writes only. Use shadow mode (default) for PTC workflows.` |
| policy service unavailable or `resolve` throws | deny | the same refusal, with `cannot resolve the DSH sandbox policy` included (fail-closed) |

G-07's criterion is amended to: *tool-mediated mutations are gated; PTC file writes are bounded by the DSH sandbox; PTC command execution and network are UNBOUNDED and ungated, so enforce mode refuses the transport.* `shadow` keeps PTC usable and logs the would-deny.

**`native_dispatch`** (spawn events key on `payload.native` from A7; other dispatch tools on `event.tool.native`):
| Call | enforce verdict |
|---|---|
| `native === 'pact_agent'` | allow (bridge tool; dispatch_gate still evaluates it) |
| `native === 'subagent'`, no `name`, no `agent_preset`, prompt has no `YOUR PACT ROLE:` and no playbook persona name (`pact-<persona>`) | allow — the anonymous cold-reviewer lane |
| `native === 'subagent' \| 'subagent_fork' \| 'spawn_teammate'` with a `name`, a preset, or a PACT token | deny: `native dispatch cannot carry PACT roster/persona semantics; use pact_agent(subagent_type=<persona>, name=<short>)` |
| `native === 'subagent_fork' \| 'spawn_teammate'` (even anonymous) | deny — same reason; fork/teammate shapes never carry roster identity |
| `native === 'workflow' \| 'ralph'` | deny — the script/objective cannot be inspected for PACT intent |
| any catalog row `channel: dispatch` not listed above | deny (fail-closed by declaration) |

Residuals (declared beside the matrix row and in `docs/platforms/dsh.md`): (a) a PACT-shaped anonymous prompt without a marker slips; (b) the dispatch set is name-keyed, so a renamed host dispatch tool is invisible to both this rule and `dispatch_gate` until live drift warns; (c) the persona-token heuristic has a false-positive direction — a legitimate anonymous prompt that only mentions a persona name is denied in enforce mode; it closes accidental bypass, not a hostile author. Rules read `deps.playbook` personas, which `apply()` already loads.

## 7. G-21 amendment (docs only; exact text to land in `docs/plan.md` after the line-371 promise, and a matching note in `docs/platforms/dsh.md`)

> **P2 amendment (G-21).** The `pact_task_{create,update,list,get}` fallback is not implemented on DSH, deliberately. DSH mounts `dsh-agent-team` and `dsh-tool-agent-team` unconditionally in every dsh-base profile (`dsh-base/cordis.patch.yml:363-372`), so the plan's trigger — "registered only when `ctx.agentTeams` is absent" — never fires; with Team mode off the board itself raises `TEAM_DISABLED` (`task-board.ts:43`), so a bridge-owned board could only be a competing SSOT (G-33 two-writer risk, G-32 non-authoritative dependencies). **Reintroduction check:** if a host profile ships without the agent-team packages, the bridge's activation record reports `services.agentTeams: false`; `pact doctor` then errors `task board unavailable: agentTeams is not mounted; the G-21 amendment is void and the fallback tools are required`, and the fallback work resumes. Until then PACT surfaces the host refusal (doctor note) and never emulates the board.

## 8. Change sets (file by file; design only)

**JS bridge coder:** `lib/tool-catalog.json` (new, §3); `lib/decisions.js` (`modeOf`, `shouldEnforce`, `visibleDirectives`, `policyRefusal`, dispatch constants); `lib/events.js` (add `payload.native` and `payload.agent_preset` to spawn events); `index.js` (`normalizeConfig.gates` validation; policy pre-pass in `tools/pre-execute`; `visibleDirectives` at all four sinks (including the post-execute `block` path, which today acts without mode resolution); turn-stop honors the table, replacing `settings.mode !== 'shadow'` at `:1196`; activation record gains `gates`, `tools: {capturedAt, names}` from `ctx.tools.definitions()` on `agent/created`+`record()`, `services: {agentTeams, subagents, tools, sandboxPolicy}`, `vendorModes`); tests `wire.test.js` (policy cases, mode resolution, nested sub-call deny witness), `tool_catalog.test.js` (new; schema + policy-constant↔catalog binding), `worker.test.js` (real-hook `git_commit_check` witness), `event_coverage.test.js` update if the spawn payload is asserted. **Python coder:** `conformance/catalog.py` (new), `conformance/gates.py` (new: load/validate/render/evaluate), `install/modes.py` (new: table read/edit), `install/dsh.py` (`managed_block` `gates:`), `cli.py` (doctor blocks + `mode` subcommand + parser), `adapters/dsh.py` (`tool_catalog` declaration), `runtime/vocabulary.py` (add `RunCode`); tests `test_tool_catalog.py`, `test_gate_matrix.py`, `test_mode_cli.py`, plus doctor/install/vocabulary assertions in `test_cli_extra.py`, `test_install_dsh.py`, `test_event_coverage.py`. **Lead:** `docs/conformance/gate-matrix.json` (content per §4), `docs/platforms/dsh.md` (enforcement + gate table block + catalog + G-21 note), `docs/plan.md` (§7), `docs/roadmap.md` gap rows at close. **Neither:** `vendor/pact-plugin/**`, `docs/preparation/**`, `docs/architecture/**`, `lib/{tasks,team,worker}.js`.

**Frozen interface:** the catalog schema (§3), the matrix schema and row ids (§4), the two policy rule ids + `{kind:'deny', reason}` payload (§6), the activation-record additions (§8), and the `pact mode --json` payload (§5). The Python coder can build catalog/matrix tooling against these before the JS policy rules land.

## 9. Acceptance and witnesses (every gap names the thing that fails before / passes after)

| Gap | Witness | Fails before? |
|---|---|---|
| G-07 | `wire.test.js`: run_code → deny in enforce for every session policy and in shadow logs the would-deny (fail-closed on an unavailable policy); a nested execution (`parent` set, canonical `Write`) takes the same deny as a direct call | yes for the policy cases; the nested case closes docs/plan.md:380's missing witness (passes before and after) |
| G-08 | `wire.test.js`: named/persona-token native spawn denied; anonymous `subagent` allowed; `workflow`/`ralph`/`subagent_fork` denied; `pact_agent` allowed + still rostered (`test_dsh_team_mirror.py`) | yes |
| G-10 | `test_gate_matrix.py` (§4); doctor JSON/text; mutation fixture | matrix/doctor absent today |
| G-20 | `test_mode_cli.py`: edit + read-back, unknown id refused, absent block refused; `wire.test.js`: off/shadow/enforce resolution and turn-stop honors the table | yes |
| G-21 | docs diff (§7) + doctor `task board` line + `test_cli_extra.py` fake activation with `services.agentTeams:false` → error | n/a (docs amendment; the doctor check is new) |
| G-22 | `test_tool_catalog.py` fake catalog with one unmapped mutator → non-zero; doctor errors per §3; `tool_catalog.test.js` | yes (no check today) |
| G-26 | snapshot completeness + `test_event_coverage.py` vocabulary superset (`MUTATING_TOOLS ⊆ CANONICAL_TOOLS`, Python covers every JS canonical value incl. `RunCode`) + doctor live-drift warnings | yes |

Live runs (model lane, keyless lane): G-07's `wait_filler_gate`-promoted throwaway-profile probe (`tools.bash({command:'true'})` inside `run_code` must surface `ToolCallError`) and a native named spawn denied in a throwaway profile. Both are model-lane witnesses and must be reported NOT RUN without a credential, never asserted.

## 10. Work split and ordering

1. **Catalog + doctor guard** (G-22/G-26): JS catalog file + `tool_catalog.test.js`; Python `catalog.py` + doctor block + `test_tool_catalog.py`.
2. **Matrix + mode** (G-10/G-20): lead commits the matrix; Python `gates.py` + `modes.py` + CLI + doctor + tests; JS `modeOf`/`visibleDirectives` + activation record + turn-stop routing + `wire.test.js` mode cases.
3. **Policy rules** (G-07/G-08): JS `decisions.js` rules + `events.js` payload + `wire.test.js` policy/nested cases; Python only the vocabulary superset test.
4. **G-21 amendment** (docs): lead.

JS scope (`adapters/dsh/{lib/decisions.js,lib/events.js,index.js,lib/tool-catalog.json,test/**}`) and Python scope (`python/src/pact_harness/{conformance/catalog.py,conformance/gates.py,install/modes.py,install/dsh.py,cli.py,adapters/dsh.py,runtime/vocabulary.py,python/tests/**}`) are disjoint; the frozen interface (§8) is the only coupling. Matrix and docs are lead-owned.

## 11. Risks, rollback, what stays unsupported

| Risk | Mitigation / rollback |
|---|---|
| Live tool list is profile-derived | A1: declarative gaps fail, drift warns; delete the doctor block to roll back |
| DSH rc API drift (`sandboxPolicy`, `tools.definitions`) | reads are guarded; activation records `services`; policy fails closed in enforce; set `gates.run_code_capability: off` to disable |
| `off` cannot stop hook-process side effects | per-row `sideEffects` in the matrix; documented in `docs/platforms/dsh.md` |
| native_dispatch heuristic | anonymous cold lane is the explicit allow; residuals are stated beside the matrix row (§6 and the platform doc) — the row schema has no residual field, and the strict row parser rejects an unknown `residual` key; not a security boundary |
| git_commit witness flaky under inherited `PACT_*` | clear `PACT_*` in the test env (the G-43 pattern) |
| Matrix/activation drift | doctor warning + source column; tests run against the committed matrix |
| Mode table typo in a profile | `normalizeConfig` rejects bad values at boot; doctor errors on unknown ids |

Not promoted in P2: `handoff_ordering_gate` (G-39/G-40/G-41), `validate_handoff` (no SubagentStop control channel), `task_claim_gate` (never denies). Still unsupported after P2: `event.compact.pre`/T3 (unchanged), G-32 board dependency semantics, G-09 TaskStop. No vendor edits, no gate bypass, T2 ceiling.

## 12. Lead rulings (2026-12-02) — recorded; nothing here is open

1. **`pact mode` target:** edits REQUIRE `--profile` when more than one pact-dsh block exists; auto-detect only when exactly one. Approved as designed (§5).
2. **Install seeding:** `pact install` seeds an EMPTY `gates` table; the matrix records the declared baseline and doctor compares. Confirmed as decision 5's intent (A4, §5).
3. **A10 approved:** `office_render` is exempt/read-only; `office_convert`/`office_recalculate` map to `Write` with the synthesised `input` path, and the catalog rows must say `guards the input path only` and keep `evidence: unverified` (§3 example, A10).
4. **A7 and A9 approved:** `payload.native`/`payload.agent_preset` on spawn events, and fail-closed `run_code_capability`.
5. **G-20 routing fixes are IN scope:** turn-stop and the post-execute `block` path route through the per-gate table (§8).
6. **`git_commit_check` witness:** keep the grandfathered fallback only if the deterministic real-hook witness flakes (A3).
