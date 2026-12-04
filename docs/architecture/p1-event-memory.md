# P1 event and memory truth — implementation design

**Status:** architecture deliverable for milestone P1 (G-01..G-06), branch `p1-event-memory-truth`, design based on `70ebc30` (the committed research docs).
**Consumers:** one JS bridge coder (`adapters/dsh/`) and one Python coder (`python/src/pact_harness/`), working in parallel per §8.
**Evidence base:** `docs/preparation/p1-platform-research.md`, `docs/preparation/p1-memory-research.md`, `docs/roadmap.md` §4/§5/§7. Every interface below was re-verified in code (§1); citations are file:line in the installed DSH 0.2.2-rc.5 sources (extracted read-only to `/tmp/dsh-probe/extract/dsh/node_modules/@deepseek-ai/`) and in the vendored tree.
**Lead decisions 1–7 are fixed** (task-7's dispatch brief) and are not reopened. The two decisions the lead delegated (dedupe policy, PreCompact) are made in §2.

## 0. Scope and single change set

G-01/G-04/G-05 ship as ONE change set (lead decision 1): a write-through task-file mirror plus a `task.completed` emitter that lands in the **lead session's** journal with the task owner as `teammate_name`, plus the bridge-owned metadata tool. G-02 adds `compact.post` and declares `compact.pre` unsupported. G-03 adds the `event_coverage` declaration + two-sided witness test. G-06 is proven by the live sequence in §7. No `vendor/pact-plugin` edits; no gate/approval bypass.

## 1. Verified platform facts (design depends on these)

| # | Fact | Evidence |
|---|---|---|
| F1 | `session/event` is a log-only, fire-and-forget append feed. Listeners are invoked **synchronously** after the log push, per-listener containment; a returned promise is not awaited. | `dsh-session/src/index.ts:66-79, 398-420, 972-992` |
| F2 | A plugin-level listener is **global**, not agent-scoped: untagged listeners are admitted for every session; scope filtering only excludes listeners tagged to a different key. | `dsh-session/src/index.ts:73-74`; `dsh-scope/README.md` §Event filtering; precedent `dsh-compaction-basic/src/index.ts:207` |
| F3 | `team/task` events are appended to the **Team Lead's** session only, `teamId` = lead session id, payload `{version:2, teamId, task: TeamTaskSnapshot}`. Every mutation increments `revision`; a later edit of a completed task re-fires with status completed. | `dsh-agent-team/src/journal.ts:56-74`; `types.ts:15-16, 180-181`; research §1(c) |
| F4 | `TeamTaskSnapshot` = `{id, revision, subject, description, status, ownerId?, ownerName?, blockedBy, writeScopes}` — **no metadata field** (G-04's platform root cause). `ownerName` is the agent path (e.g. `architect`). | `dsh-agent-team/src/types.ts:63-75` |
| F5 | `team_task_update` output = the task view with `ownerId/ownerName` replaced by `owner` (agent name): `{id, revision, subject, description, status, owner?, blockedBy, writeScopes, ready, writeScopeWarnings}`; `status` may be `deleted`. `ToolExecutionSuccess.value` is that object. | `dsh-tool-agent-team/src/index.ts:36-51, 200-234`; `dsh-tools/src/contracts.ts:340-350` |
| F6 | `ctx.tools.register(definition)` accepts a direct JSON-schema `ToolDefinition` (`parameters`, `output.schema`, `execute(args, exec)`), and handlers run ordinary Node code — `pact_agent` already does exactly this. | `adapters/dsh/index.js:296-398` |
| F7 | Bash children inherit the host process env **minus** credential-shaped names (`/KEY|PASSWORD|SECRET|TOKEN/i`) and `DSH_*`. `CLAUDE_CONFIG_DIR` passes this scrub. | `dsh-subprocess/src/index.ts:54-87`; `dsh-bash-local/src/index.ts:169-172` |
| F8 | A live Agent is resolvable from a session id: `ctx.agents.get(sessionId)`; the tree root is `subagents.rootOf(agent)`. | `dsh-subagent/src/index.ts:275, 300-301`; `manager.ts:290` |
| F9 | Compaction emits `compaction/start` → (`compaction/summary`) → `compaction/end` on the compacted session's log; `end.data.error` is set on failure; a prune-only compaction has no summary event. | `dsh-compaction/src/types.ts:24, 34-72`; `dsh-compaction-basic/src/region.ts:210, 237, 245, 491` |
| F10 | The vendored emitter requires: stdin `hook_event_name=TaskCompleted`, `task_id`, `task_subject`, and env `CLAUDE_PROJECT_DIR`+`CLAUDE_CONFIG_DIR` resolving a persisted `pact-session-context.json`; the task file at `{config}/tasks/{resolved_team}/{task_id}.json` must contain `owner` (or stdin `teammate_name`) and a non-empty `metadata.handoff` dict. Emission writes `agent_handoff` to **that session's** journal. Dedupe is an O_EXCL marker over `(team, task_id, occupant_hash(agent+subject), content_hash(handoff))`. | `agent_handoff_emitter.py:120, 180-215, 234-237, 376-400, 423, 444-448, 487-497` |
| F11 | The live task store is `{CLAUDE_CONFIG_DIR}/tasks/{team}`, resolved existence-only: aligned name (`generate_team_name` = `session-` + first 8 hex of session id) → persisted context name → session-id dir. The lead session's context file already records `team_name: session-9e8b24c7`, and `~/.pact/pact-sessions/pact-harness/9e8b24c7-…/pact-session-context.json` exists (observed). | `shared/task_utils.py:470-546`; `shared/pact_context.py:1643-1670`; `pact_context.py:314-372` |
| F12 | Hook children already get `CLAUDE_CONFIG_DIR=state_root` — the G-30 failure is only that **agent shells** inherit the host process env, where the variable is absent. | `runtime/env.py:46-69`; `python/src/pact_harness/runtime/warm.py:568-587` |

**Dispatch-seam verdict (the teachback risk):** the seam **can** carry `(lead session id + env)`. The `session/event` listener receives the lead `Session` as its first argument for `team/task` (F2/F3), so the synthesized event's `session.id` is the lead session id and `session.cwd/project_dir` come from `session.header.cwd`; the worker builds `CLAUDE_CONFIG_DIR` from its own `state_root` and `CLAUDE_PROJECT_DIR` from `event.session.project_dir` (F12), so the emitter resolves the lead journal and the mirrored task file with no override. Residual risk: whether an app-level plugin's listener is admitted for the lead session was not observed live here (research §6.7); §4 makes the tool-result path a mirror-redundancy writer and the *same* transition claim, so if delivery fails the fallback is a one-line path preference, not a redesign. The single-resolver order is: **session event first**, tool result only when the mirror still shows a pre-completed status.

## 2. Decision table (lead-delegated decisions in italic)

| Decision | Alternatives considered | Why |
|---|---|---|
| *Dedupe: the mirrored task file is the transition ledger.* Both paths call one sync `claimCompletion()`: read prior status → write the new canonical file atomically preserving metadata → `transitioned = prior !== "completed" && status === "completed"`. Only a path that wins the claim dispatches `task.completed`. | (a) dispatch from both paths and rely on the vendor marker; (b) dispatch only from the tool result; (c) dispatch only from the session event | (a) makes the vendor marker the only guard and still writes two journal candidates if handoff content changes; (b) needs `rootOf` for every completing agent and misses a resumption append; (c) risks no emission if listener delivery fails. The ledger gives exactly-once in-process by construction, keeps the tool path as a self-healing writer, and the vendor marker remains the cross-process backstop. Proof in §4.4. |
| *PreCompact: declare unsupported; do not emit.* Remove `EVENT_COMPACT_PRE` from the DSH capability set. Remove `UI_COMPACT_INSTRUCTIONS` too. Add the UNSUPPORTED declaration (§3.1) so the doctor prints a warning. | (a) emit `compact.pre` and let `decisions.js` silently drop `compact_instructions`; (b) synthesize the directive through some other channel | The hook's only output is `custom_instructions` (`precompact_state_reminder.py:118-142` → `decode.py:174`), and no branch renders it (`adapters/dsh/lib/decisions.js:18-69`); DSH's summarizer prompt is module-private (`dsh-compaction-basic/src/summarizer.ts:31`). Emitting would be a dead event that looks alive — exactly what G-03/D1 forbids — and would keep an unbacked capability claim. Honest consequence: **DSH's derived tier drops T3 → T2** (T3 requires `EVENT_COMPACT_PRE`, `capabilities.py:100-110`); the applicability table auto-flips `precompact_state_reminder.py` to DISABLE. This is a deliberate, tested honesty correction (roadmap G-03 §2 "T3 claimed (overstated)"). |
| compact.post: emit from `compaction/end` when `error` is absent, summary = text joined from the most recent `compaction/summary` for that `compactionId` (empty when prune-only). | emit always / emit only when a summary exists | `postcompact_archive.py` reads only `compact_summary` and no-ops on empty; emitting on every successful end keeps the event stream faithful to the platform while the archive stays honest (prune-only compactions archive nothing). |
| Session identity: synthesized `task.completed` uses the lead `Session` from the listener; `task.owner` = `ownerName ?? agents.get(ownerId)?.name`; actor role `teammate`. | completing agent's own session | Lead decision 3; the harvest reads the lead journal and the emitter's `agent` is the task owner. |
| Mirror ownership: board is operational SSOT; mirror is bridge-owned and write-through; metadata preserved on every board-sourced rewrite. | make the mirror editable | G-04 substrate; avoids two writers disagreeing on task fields. |
| Test split: Python enumeration over a JS declaration (`events.js`), JS liveness via `fakeCtx`. | one language for both | Lead decision 6; Python owns hooks.json + matcher/capability model, JS owns the cordis wiring. |

## 3. JS bridge change set (`adapters/dsh/`)

### 3.1 `lib/events.js` — the single declaration + event builders

```js
export const EMITTED_EVENTS = Object.freeze([
  { kind: 'session.start', dshHook: 'agent/created' },
  { kind: 'session.end',   dshHook: 'session/disposed' },
  { kind: 'prompt.submit', dshHook: 'agent/pre-step' },
  { kind: 'tool.pre',      dshHook: 'tools/pre-execute' },
  { kind: 'agent.spawn.pre', dshHook: 'tools/pre-execute' },
  { kind: 'tool.post',     dshHook: 'tools/post-execute' },
  { kind: 'tool.fail',     dshHook: 'tools/post-execute' },
  { kind: 'agent.start',   dshHook: 'subagent/start' },
  { kind: 'agent.stop',    dshHook: 'subagent/end' },
  { kind: 'agent.idle',    dshHook: 'agent/status' },
  { kind: 'turn.stop',     dshHook: 'agent/turn-stopping' },
  { kind: 'task.completed', dshHook: 'session/event:team/task' },
  { kind: 'compact.post',  dshHook: 'session/event:compaction/end' },
]);
export const UNSUPPORTED_EVENTS = Object.freeze([
  { manifest: 'PreCompact', capability: 'event.compact.pre',
    reason: 'custom_instructions has no DSH rendering seam (decisions.js renders deny/ask/cancel/block/inject/notify only; summarizer prompt is module-private)',
    warning: 'PreCompact hooks (precompact_state_reminder.py) cannot run on DSH; the custom_instructions channel is unsupported' },
]);
```

Do **not** put the manifest on `EMITTED_EVENTS`: kind→manifest stays single-sourced in Python `runtime/manifest.py` (§5.1), so the declaration cannot drift from `_KIND_TO_MANIFEST` again.

- **Add `sessionEventOf(session)`** helper returning `{ id, cwd, project_dir }` from a **`Session`**: a DSH `Session` carries `.id` directly, so use `sanitizeId(stripSessionPrefix(session.id))` — the existing `sessionIdOf()` (`events.js:29-35`) reads `agent.session.id` and would return the `'session'` fallback for a Session. Precedent: `sessionEndEvent` (`events.js:208-221`).
- **Fix `taskEvent`** (`events.js:223-241`): new signature `taskEvent(task, session, teamName)`; `id = eventId(teamName + ':' + task.id + ':task.completed:' + task.revision)`; `session = sessionEventOf(session)`; `team = { name: teamName }`; `task = { id: sanitizeId(task.id), subject, team_name: teamName, teammate_name: owner, status: 'completed', owner }`; actor `{role:'teammate', name: sanitizeId(owner), type: sanitizeId(owner)}`. Never `id:'team-task'`.
- **Add `compactEvent(session, compactionId, compactSummary)`**: kind `compact.post`, id `eventId(session.id + ':compact.post:' + compactionId)`, session from the compacted `Session`, payload `{ compact_summary }` (the adapter copies `compact_summary` into the stdin frame, `adapters/dsh.py:33-45`).
- Export `CANONICAL_TOOL_NAMES` from `lib/tools.js` (`Object.values(CANONICAL_TOOLS)`) for the Python inventory read.

### 3.2 `lib/tasks.js` — new mirror module (the vendor contract writer)

```js
tasksDirectory(stateRoot, teamName)      // {stateRoot}/tasks/{teamName}
taskFilePath(stateRoot, teamName, taskId)
readTaskFile(stateRoot, teamName, taskId) // {} on absent/corrupt (log once)
writeTaskFile(stateRoot, teamName, task)  // .tmp-<pid>-<counter> + renameSync, dir 0700/file 0600
removeTaskFile(stateRoot, teamName, taskId)
canonicalTask(source, metadata)           // {id, subject, description, status, owner, blockedBy, blocks: [], writeScopes, revision, metadata}
                                          // owner = source.owner ?? source.ownerName ?? ''  (tool view uses .owner, snapshot uses .ownerName)
mergeMetadata(current, patch, {replace=false}) // top-level merge; null deletes; replace=true swaps whole object
ownerNameOf(source)                        // ownerName ?? source.name ?? ''
claimCompletion(stateRoot, teamName, task) // SYNC: prior = read(); next = canonicalTask(task, prior.metadata); write(next);
                                           // return {previous: prior.status, transitioned: prior.status !== 'completed' && task.status === 'completed', task: next}
```

Canonical shape is `p1-memory-research.md` §3.2: the filename is the id; `metadata` is preserved verbatim on every board-sourced rewrite (this is what keeps `handoff/teachback_submit/variety/intentional_wait/type` alive when the board pushes a later revision). `status === 'deleted'` removes the file. Unknown metadata keys are preserved (forward-compat for the vendored readers).

### 3.3 `index.js` — wiring, emitters, env export, metadata tool

1. `exportHarvestRoot(settings, env = process.env)` → `{set, value}`: if `stateRoot` is non-empty and `env.CLAUDE_CONFIG_DIR` is empty/unset, set `env.CLAUDE_CONFIG_DIR = String(stateRoot)` and return `{set:true}`; if already set, leave it (log when it differs from `stateRoot`); unresolvable stateRoot → `{set:false}`. Call it at the top of `apply()` **before** the worker is constructed (`index.js:788-805`) so the worker spawn snapshot (`worker.js:69,88`) and every later bash child (F7) agree.
2. **`session/event` listener** (new, first in `wire()`): for `event.type === 'team/task'`: `teamName = events.teamNameForSession(String(event.data.teamId))`; `task = event.data.task`; if `status === 'deleted'` → `removeTaskFile`; else `claim = claimCompletion(...)` (sync; reads/writes files synchronously so ordering holds, F1) and, when `claim.transitioned`, `void dispatchTaskCompleted({deps, task, session, teamName, actorName: owner})` (fire-and-forget, catch+log). For compaction: on `compaction/summary` store `textOfContent(data.summary)` in a `Map` keyed `${session.id}:${data.compactionId}` (bounded; cleared on `compaction/end`, `compaction/start` for same id, and `session/disposed`); on `compaction/end` with no `data.error` → emit `compact.post` with the stored text (or `''`) and delete the entry; with `error` → drop the entry, emit nothing.
3. **`tools/post-execute` mirror hook** (extend `index.js:603-621`, before `ask()` so post ToolUse gates read fresh state): when native name is `team_task_create`/`team_task_update` and `result.value` is an object with `id/status`, resolve `teamName` from the caller's root (`agents.get/subagents.rootOf`, F8; fallback `sessionIdOf(exec.agent.session)` only when `roleOf === 'lead'`); `claimCompletion`; when `claim.transitioned` and this path won the claim, resolve the lead `Session` (root agent's session) and `dispatchTaskCompleted`. Errors → `logger.warn`, never fail the tool.
4. **`dispatchTaskCompleted({deps, task, session, teamName, actorName})`**: builds `events.taskEvent`, calls `deps.evaluate` via `ask()` so the shadow/enforce failure policy applies (`index.js:575-586`); never throws. Exact event → stdin mapping (for the coder to pin in a test): event `{v:1, kind:'task.completed', adapter:'dsh', session:{id:<lead uuid>, cwd, project_dir}, actor:{role:'teammate', name:<owner>, type:<owner>}, team:{name:'session-<id8>'}, task:{id, subject, team_name, teammate_name:<owner>, status:'completed', owner:<owner>}}` → adapter frame `{hook_event_name:'TaskCompleted', session_id:<lead uuid>, cwd, project_dir, team_name, task_id, task_subject, teammate_name, task_owner, task_status, agent_type:<owner>, agent_name:<owner>}` → env `CLAUDE_CONFIG_DIR=state_root`, `CLAUDE_PROJECT_DIR=project_dir`, `CLAUDE_CODE_SESSION_ID=<lead uuid>` (`adapters/dsh.py:89-144`, `runtime/env.py:46-69`). A `task_metadata_snapshot` may be produced by the vendored emitter as a side effect — expected.
5. **`registerPactTaskMetadata(ctx, settings, logger)`** in `index.js` following `registerPactAgent`'s direct-definition pattern (F6), registered via `runWhenReady(['tools'], 'pact_task_metadata', …)` in `apply()`:
   - parameters: `task_id` (string, required), `metadata` (object, required, `additionalProperties:true`), `replace` (boolean, optional). Follow the top-level `required: ['task_id','metadata']` shape used at `index.js:319-341`.
   - execute: resolve caller's team as in (3); read the mirror; if absent, seed from `ctx.agentTeams.getTask(caller, TeamTaskId)` (needs the `agentTeams` service; error clearly when unavailable); if the task is `deleted` → error; `metadata = mergeMetadata(current, args.metadata, {replace})`; write atomically; return `{task_id, revision, metadata_keys: sorted(keys)}`.
   - **Late-handoff repair:** after the write, if the task status is `completed`, the prior mirror had no non-empty `metadata.handoff`, and the new metadata now has one, dispatch `task.completed` once. This covers a completion that raced ahead of the handoff write; the vendor content-keyed marker keeps it safe (identical re-writes suppress, a revised handoff re-emits by design). Without this, a handoff stored after completion would never be harvested.
   - Registration is the G-04 substrate: PACT prose `TaskUpdate(metadata={...})` is taught as `pact_task_metadata` by extending `DSH_NAMING_NOTES` (`index.js:41-50`) with one line. No host tool schema changes.
6. **Lead-activation backfill**: in the existing `agent/created` lead branch (`index.js:647-703`), after `ensureTeam`, when the `agentTeams` service exists, list tasks and `claimCompletion` each (preserving existing metadata) so a board task created before this bridge version gets a file. Guarded and logged; never blocks activation.

### 3.4 Unchanged in JS

`lib/worker.js`, `lib/decisions.js`, `lib/team.js` are not modified (the worker already forwards `state_root` and `env`). `lib/tools.js` changes only by the one new export.

## 4. Ordering, atomicity, duplication

1. **One completion, in-process.** `team_task_update(complete)` → `updateTask` → `root.session.append('team/task', …)` (`journal.ts:63`) → `commit()` → `invokeContainedSessionObservers` (**synchronous**, F1) → our listener runs `claimCompletion` (sync read+write) and starts the async dispatch → `appendAndFlush` awaits persistence → `execute` returns → `tools/post-execute` runs our mirror hook, which sees `status === 'completed'` and therefore `transitioned === false` → no second dispatch. Then the post ToolUse gates (`handoff_ordering_gate.py`) read the already-mirrored file. The mirror write always precedes the TaskCompleted dispatch; the JS liveness test asserts the file (with `metadata.handoff`) exists inside the `deps.evaluate` spy.
2. **If the listener never fires** (delivery regression): the tool-result path reads `prior !== 'completed'`, claims, writes, dispatches once. No duplicate because the claim is the ledger. Residual: the two paths share one ledger, so a journal row proves a completion was dispatched but not which path produced it; live `session/event` delivery for `team/task` therefore remains code-level evidence (roadmap G-01 caveat) until a witness records the winning path.
3. **Delete / rename:** `status === 'deleted'` from either path removes the file; a subsequent `pact_task_metadata` on it errors.
4. **Duplicate-dispatch proof (required):** (a) JS test drives BOTH paths for one completion (fake team/task event, then fake `team_task_update` result) and asserts exactly **1** `task.completed` evaluate call and that the second path wrote no change; (b) Python test runs the real `agent_handoff_emitter.py` twice against the one mirrored file and asserts exactly **1** `agent_handoff` in the journal (vendor O_EXCL marker, F10); (c) JS test for the late-handoff path: complete with no handoff (no dispatch passes the emitter), then `pact_task_metadata({handoff})` → one dispatch, and a second identical metadata write → one (the vendor marker suppresses). This proves the double-dispatch path produces no duplicate HANDOFF, not merely that hashing works.
5. **Atomicity / failure:** the bridge writes `.tmp` + `renameSync` (dir 0700, file 0600), matching `lib/team.js:36-41`; a failed write logs and skips dispatch (never dispatch without the file — the emitter would suppress anyway). Absent/corrupt file is treated as prior status unknown, then overwritten from the board snapshot. Two agents on two tasks touch two files, and `renameSync` is atomic across any second process, where the vendor marker is the content-level backstop. **Correction to the original design:** same-task writes are NOT serialized by the bridge event loop alone. Vendored hooks whole-file rewrite the same task file (`task_claim_gate.py:380-390`, `task_lifecycle_gate.py:553-559`, `:657-663`, all `.tmp` + `os.replace`), so a hook back-write racing a board mirror can drop either side's last update, and a vendored back-write recreates the file under the hook process umask (0644 by default). Both are recorded as roadmap gap G-33, not claimed away.
6. **Cross-process residual:** two bridge processes could both win a claim before either rename; both dispatch, and the vendor marker suppresses an *identical* handoff. If the handoff content differs between the two frames, one duplicate event is possible — reported as a known limitation, not hidden.

7. **At-most-once, not exactly-once, durability:** the mirror claim is written synchronously and the dispatch is fire-and-forget. If the worker rejects or the process dies between the claim and the emit, that completion's HANDOFF is not journaled in that session, and the tool-result path cannot re-claim it (`prior === 'completed'`). The mitigation is a duplicate-safe reconciliation at lead activation — re-dispatch completed tasks with a non-empty handoff, with the vendor content-keyed marker suppressing identical content — and the docs must claim exactly that and no more. **Closed by P3b:** the three-run durability lane (`tools/durability-lane.sh`) proves injection → first-adoption recovery → replay suppression on the shipped code, and the first-adoption drop it found is fixed by deferring the activation re-dispatches until after the awaited `session.start` evaluation; the at-most-once semantics stand (a later activation re-dispatches and the marker suppresses). The remaining emitter-suppress-without-retry path is G-50. See `docs/plans/g34-durability-leg.md`.

## 5. Python change set (`python/src/pact_harness/`)

### 5.1 `runtime/manifest.py` (new) — kind↔manifest single source

Move `_KIND_TO_MANIFEST` out of `engine.py:252-266` and `adapters/dsh.py:160-175` into `runtime/manifest.py`: `MANIFEST_BY_KIND` (14 entries, same content) + `KIND_BY_MANIFEST` derived. `engine.manifest_event_for()` and `DshAdapter.legacy_stdin()` import it; `engine` keeps a re-export for compatibility. No behaviour change; this removes the existing duplicate that would otherwise become a third copy in the coverage test.

### 5.2 `adapters/dsh.py` — capability correction

Remove `Capability.EVENT_COMPACT_PRE` and `Capability.UI_COMPACT_INSTRUCTIONS` from `DshAdapter.capabilities` (`dsh.py:53-83`). Keep `EVENT_TASK_COMPLETED`, `EVENT_COMPACT_POST` (now witnessed, §5.3 check 3). Import the frame map from `runtime.manifest`. Expected derived tier: **T2**; missing T3 requirements: `{EVENT_COMPACT_PRE}`.

### 5.3 `conformance/coverage.py` (new) — `event_coverage` enumeration

```python
@dataclass(frozen=True) class EmittedKind(kind, dsh_hook, manifest)
@dataclass(frozen=True) class UnsupportedDeclaration(manifest, capability, reason, warning)
@dataclass(frozen=True) class CoverageRow(event, hook, matcher, verdict, detail)  # EMITTED|MATCHER-GAP|DECLARE-UNSUPPORTED|NEVER-EMITTED
@dataclass(frozen=True) class CoverageReport(rows, emitted, unsupported, failures, registrations, canonical_tools)
def bridge_inventory_paths(harness_root) -> tuple[Path, Path]        # adapters/dsh/lib/events.js, lib/tools.js
def read_bridge_inventory(events_js, tools_js, *, node="node") -> BridgeInventory
def evaluate_coverage(plugin_root, adapter_id, inventory) -> CoverageReport
def summarize(report) -> dict[str, object]                            # doctor payload
```

`read_bridge_inventory` runs one subprocess (the only JS read; no duplicated list):
`node --input-type=module -e 'const e=await import(process.argv[1]); const t=await import(process.argv[2]); console.log(JSON.stringify({emitted:e.EMITTED_EVENTS, unsupported:e.UNSUPPORTED_EVENTS, canonicalTools:t.CANONICAL_TOOL_NAMES}))' file:///…/events.js file:///…/tools.js`
It raises `CoverageError` on missing node/module/malformed output; the test treats that as a failure, the doctor as a warning (installed wheels may not ship `adapters/dsh`).

`evaluate_coverage` checks, in order (each appends a failure string):
1. **Reachability** — every `HookRegistry` registration's event is in `{manifest of emitted kinds} ∪ {unsupported manifests}`, else `NEVER-EMITTED`;
2. **Matchers** — an absent/empty matcher admits everything (`matcher_matches`, `runtime/registry.py:119-132`); otherwise every `|`-separated token must be a canonical tool name from `canonical_tools`, else `MATCHER-GAP`;
3. **Witness** — every declared `Capability.EVENT_*` on the adapter has its manifest in the emitted set (`EVENT_CAPABILITIES`, `capabilities.py:201-215`), else `capability_without_witness`;
4. **Unsupported honesty** — each unsupported `manifest` exists in hooks.json; `capability` is a real `Capability` value and is **not** in the adapter's set; `reason`/`warning` non-empty;
5. **Declared liveness** — every emitted kind's manifest exists in hooks.json, else `dead_declaration`.

Verdicts are per registration, so the doctor and tests report the same 34-row table. **What today passes falsely:** `applicability_for` derives RUN/DISABLE only from the hand-declared capability set (`capabilities.py:218-266`), so `pact doctor` today prints all 28 modules "run" while three hooks have no emitter (research §2). Check 3 turns each declared `EVENT_*` into a claim that must be witnessed by the emitted declaration, and check 1 turns every registration into a cell that must be accounted for. The mutation test (6 below) proves the test is not vacuous: it must fail when a kind is removed from the declaration.

### 5.4 `cli.py` doctor — user-visible surface

In `_cmd_doctor` after the applicability block (`cli.py:298-308`): when `adapter == "dsh"` and the bridge paths exist, evaluate coverage; add `"event_coverage": summarize(report)` to the JSON payload (`cli.py:340-366`); append each `warning` to `warnings` (the existing sink printed at `cli.py:427-429`) and each failure to `errors`; print one text line after applicability: `event coverage: {reachable}/{registrations} registrations reachable, {n} declared unsupported`. `CoverageError` → one warning (node absent / bridge not installed), not an error.

### 5.5 Tests

- **`python/tests/test_event_coverage.py`** (G-03): (1) every registration is EMITTED or DECLARE-UNSUPPORTED, no MATCHER-GAP; (2) `TaskCompleted` and `PostCompact` are EMITTED, `PreCompact` is DECLARE-UNSUPPORTED; (3) every declared `EVENT_*` capability has an emitter witness and `event.compact.pre`/`ui.compact.instructions` are absent from the DSH set; (4) the unsupported warning text is non-empty and flows into the doctor payload/warnings; (5) `DshAdapter`'s frame map equals `MANIFEST_BY_KIND` for every kind (single source); (6) mutation test — drop `tool.post` from a copy of the inventory and assert `evaluate_coverage` reports failures (proves the test catches a silently dead event); (7) `read_bridge_inventory` reads the real `events.js`/`tools.js` and reports 13 kinds + 1 unsupported.
- **`python/tests/test_task_mirror_emit.py`** (G-01/G-05): build a temp state root, write a completed mirrored task with `metadata.handoff` via the canonical shape, seed the session context + journal dir, run `agent_handoff_emitter.py` twice with the synthetic frame (`{hook_event_name:"TaskCompleted", task_id, task_subject, session_id: lead, teammate_name}`, env `CLAUDE_CONFIG_DIR`, `CLAUDE_PROJECT_DIR`) — assert one `agent_handoff` with `agent == "architect"`, `team == "session-<id8>"`, `handoff` intact; assert a revised handoff re-emits (marker content key) and an identical re-fire does not.
- **`adapters/dsh/test/event_coverage.test.js`** (JS liveness): a `FIXTURES` map kind→driver; assert fixtures cover exactly `EMITTED_EVENTS`; for each, drive `fakeCtx` and assert one `deps.evaluate` call with that `kind` (the declaration is bound to code). Plus the §4.4 double-path test, the `pact_task_metadata` merge/preserve test (temp state root, board service stub), `exportHarvestRoot` set/preserve/unresolvable tests, and a test that the mirror exists before dispatch.
- **Existing tests to update:** `test_dsh_adapter.py::test_declares_the_full_tier` → assert `Tier.T2` and `missing(T3_REQUIREMENTS) == {EVENT_COMPACT_PRE}`; `test_applicability.py` → `precompact_state_reminder.py` is now `disable` (assert the row), 28 rows still; `test_capabilities.py` unchanged unless it pins the DSH set. Add `actions/setup-node@v4` (node 20) to `.github/workflows/contract.yml` before the pytest step so `test_event_coverage.py` runs on a known node (the runner's preinstalled node is not a contract).

## 6. G-30 harvest-root fix (outside vendor)

- **Where:** bridge init, `apply()`, before the worker is created (`index.js:788-805`).
- **What:** `exportHarvestRoot` sets `process.env.CLAUDE_CONFIG_DIR = settings.stateRoot` when unset/empty; leaves an explicit value alone; unresolvable state root → no write, one warning.
- **Why it is enough:** DSH spawns bash children from `process.env` through `scrubbedParentEnv()` (F7); `CLAUDE_CONFIG_DIR` is not credential-shaped, so the agent shell and the hook children then resolve the same state root; harvest Step 0 (`pact_harvest.py:64-110`) rebuilds `{CLAUDE_CONFIG_DIR}/pact-sessions/{slug}/{sid}`.
- **Guard/rollback:** one function + one call; deleting the call restores today's behaviour. Do not set `CLAUDE_PROJECT_DIR` (the event supplies it).
- **Test (agent-shell equivalent, no DSH needed):** `adapters/dsh/test/harvest_root.test.js` seeds a temp state root with `pact-sessions/<slug>/<sid>/pact-session-context.json` + `session-journal.jsonl`, calls `exportHarvestRoot({stateRoot: tmp})`, then spawns `python3 <plugin>/hooks/shared/pact_harvest.py resolve-session-dir --context-file <context>` with `env: {...process.env}` and asserts stdout is the seeded dir **and** that the dir exists. Also assert: a pre-set `CLAUDE_CONFIG_DIR` is preserved, and the helper is a no-op when state root is empty. The §7 live proof re-confirms the same from inside a real bash child. (Child-env inheritance itself is source-verified, F7.)

## 7. Acceptance plan — G-06 end to end (throwaway, no writes to this session)

Isolation: scratch project `/tmp/p1-proof-repo` (so Working Memory lands in its `.claude/CLAUDE.md`, not this repo's), throwaway state root, throwaway memory DB via the vendored `PACT_TEST_MEMORY_DIR` override, throwaway DSH profile. Pre/post: `sha256sum` of this session's journal dir and `~/.pact/tasks` (expect absent) proves nothing was touched.

```bash
# Run from the repo checkout; PYTHONPATH makes the repo package authoritative so
# find_harness_root() resolves THIS checkout and resolve_adapter_dir() installs THIS bridge
# (install/dsh.py:152-160). The dsh binary is not on the agent-shell PATH on macOS.
DSH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
mkdir -p /tmp/p1-proof-repo && cd /tmp/p1-proof-repo && git init -q && git commit -q --allow-empty -m init
$DSH --profile p1-proof --from-default-profile headless --dump-config > /dev/null   # profile from template (model-nightly.yml:62)
cd /Users/mj/Sites/pact-harness && PYTHONPATH=python/src python -m pact_harness install dsh --profile p1-proof
cd /tmp/p1-proof-repo
PACT_HOME=/tmp/p1-proof-state PACT_TEST_MEMORY_DIR=/tmp/p1-proof-memory \
  $DSH --profile p1-proof --json "<kickoff: create one task, spawn one teammate; the teammate stores a handoff via pact_task_metadata, then completes the task>"
```

The model leg needs a real model credential in the environment (the same requirement as `.github/workflows/model-nightly.yml`); without one, report the live leg as NOT RUN rather than asserting it.

Assertions (all must hold, commands run from the scratch project with the same env):
1. `ls /tmp/p1-proof-state/tasks/session-*/task-*.json` — mirror exists; `jq .metadata.handoff` non-empty; `jq .owner` is the teammate name.
2. `jq -r 'select(.type=="agent_handoff") | [.agent,.task_id,.team]|@tsv' /tmp/p1-proof-state/pact-sessions/*/*/session-journal.jsonl` — exactly one row, in the **lead** session dir, `agent` = owner, `team` = `session-<id8>`; exactly one `task_metadata_snapshot` per delta.
3. In a bash-tool child of that session: `echo "$CLAUDE_CONFIG_DIR"` equals `/tmp/p1-proof-state`; `python3 <plugin>/hooks/shared/pact_harvest.py resolve-session-dir --context-file <lead context>` prints the existing dir (G-30 closed).
4. Secretary standard harvest for that session (`pact-handoff-harvest` Step 0-8) → `sqlite3 /tmp/p1-proof-memory/memory.db "select project_id,count(*) from memories group by 1"` shows a row for `p1-proof-repo`; ledger section exists.
5. Wrap-up branch: `wrap_up_record.py` writes `session_end{source:"wrap-up"}`; with the consolidation sentence, harvest runs `cli.py sync` → `/tmp/p1-proof-repo/.claude/CLAUDE.md` `## Working Memory` block contains the harvest-derived Memory ID; then `session_journal.py write --type session_consolidated --stdin '{"pass":2,"task_count":1,"memories_saved":1}'` is recorded and read back (wrap-up Step 5).
6. Cleanup: `PYTHONPATH=python/src python -m pact_harness uninstall dsh --profile p1-proof` (from the repo); `rm -rf /tmp/p1-proof-*`; compare the pre/post hashes from the isolation step.

This proves D3/G-06: HANDOFF → journal `agent_handoff` → harvest → pact-memory row → Working Memory, plus `session_consolidated`.

## 8. Work split and interface contract

| Owner | Files (only these) |
|---|---|
| **JS bridge coder** | `adapters/dsh/lib/events.js`, `adapters/dsh/lib/tasks.js` (new), `adapters/dsh/lib/tools.js` (one export), `adapters/dsh/index.js`, `adapters/dsh/test/event_coverage.test.js` (new), `adapters/dsh/test/harvest_root.test.js` (new), `adapters/dsh/test/wire.test.js` (extend) |
| **Python coder** | `python/src/pact_harness/runtime/manifest.py` (new), `engine.py`, `adapters/dsh.py`, `conformance/coverage.py` (new), `cli.py`, `python/tests/test_event_coverage.py`, `python/tests/test_task_mirror_emit.py`, `test_dsh_adapter.py`, `test_applicability.py`, `.github/workflows/contract.yml` (setup-node only) |
| **Neither** | `vendor/pact-plugin/**` (read-only), `docs/preparation/**`, `docs/roadmap.md`, `adapters/dsh/lib/{worker,decisions,team}.js`, `python/src/pact_harness/capabilities.py` (the tier model is not changed — the tier *result* changes), other tests |

Interface contract (freeze before coding): the `EMITTED_EVENTS` / `UNSUPPORTED_EVENTS` object shapes (§3.1), the canonical task-file shape (§3.2 = memory-research §3.2), the `CoverageReport` JSON keys (`rows`, `emitted`, `unsupported`, `failures`, `registrations`, `reachable`, `canonical_tools`), and the §3.2 mirror path `{stateRoot}/tasks/{teamName}/…` where `teamName = generate_team_name(lead session id)`. The Python coder can build against `EMITTED_EVENTS` before the JS coder lands the listeners; the JS coder can test the mirror against the frozen shape.

## 9. Risks, rollback, what remains unsupported

| Risk | Mitigation / rollback |
|---|---|
| App-level listener not admitted for the lead session's `team/task` (not observed live; F2 is code-level) | §4 makes the tool-result path an equivalent claimant on the same ledger; the fallback is to flip the one preference in `wire()`. Proved first by the §7 live proof. |
| DSH drops a completed task's revision on an edit → duplicate emit attempt | Transition ledger (prior status) + vendor content marker; §4.4 (a)(b). |
| T3→T2 ripples (docs say T3) | Deliberate honesty change; update roadmap §2/§6 + `docs/platforms/dsh.md` tier claim in the same PR (G-23) and the doctor output shows it. |
| `pact_task_metadata` called on a task with no mirror and no `agentTeams` | Tool errors with a clear message; `team_task_*` paths always seed; lead-activation backfill (§3.3.6) heals pre-existing tasks. |
| Two bridge processes race a completion | Atomic rename per file; vendor marker for identical handoffs; differing-content duplicate reported as a known limitation (never silently claimed as exactly-once). Closed by PR #22 (G-33, ruling A): board-SSOT merge-on-write — the writer re-reads the current file, board fields win, hook-added metadata is preserved via the `priorMetadata` own-property rule (a caller-deleted key is not resurrected), and 0600/0700 are restored; tests in `adapters/dsh/test/tasks.test.js`. |
| Node absent in the contract lane | `actions/setup-node@v4` added; the Python test fails (not skips) with a message naming node. |

After this change, unsupported on DSH (doctor prints each): `PreCompact` hook / `event.compact.pre` capability; `ui.compact.instructions` capability (no rendering seam). Still open for later milestones: G-07 run_code gating, G-08 native subagent routing, G-09 TaskStop, G-11/G-12 state contract, and the G-32 board-dependency semantics (tests here must not rely on `blockedBy` readiness).

## 10. Handoff notes

The live proof (§7) is the only acceptance evidence for G-06 and must be executed, not asserted; the JS/Python tests are the regression gate. The PreCompact decision changes the derived tier — the lead should confirm that T2 is communicated in the same PR body, because it is a public capability claim change. No application code was written for this design; this document is the deliverable.
