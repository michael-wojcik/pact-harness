# P1 platform research — event and memory truth on DSH

Read-only map of the installed DeepSeek Harness (0.2.2-rc.5) extension points and the existing
`adapters/dsh` bridge, for the architect of G-01 (TaskCompleted), G-02 (PreCompact/PostCompact) and
G-03 (no event-parity test). No application code, tests or `vendor/pact-plugin` content changed;
this file is the only artifact. Every platform claim is **source-level**: DSH ships as an asar
archive, so sources were extracted read-only with a Node script (header pickle → file table) into
`/tmp` and grepped. Versions: `dsh`, `dsh-agent-team`, `dsh-compaction`, `dsh-compaction-basic`
are all 0.2.2-rc.5, matching `engines.dsh ">=0.2.0 <0.3.0"`. No live compaction or task completion
was run — that is what the G-03 test converts into a checked fact (§6.7).

**Verdict.** G-01: the platform event exists (`team/task`), but the vendored emitter suppresses
without `metadata.handoff` in an on-disk task file and DSH writes no task files, so G-01 is gated on
a task-file mirror (G-04), not on the event. G-02: the platform emits `compaction/start|summary|end`;
PostCompact can be full fidelity, PreCompact is observe-only because `custom_instructions` has no
DSH rendering — declare that channel unsupported. G-03: capabilities are hand-declared with no
emitter witness; `pact doctor` today reports all 28 hooks "run" on DSH, three of which no emitter
feeds.

## 1. Platform answers

### (a) Compaction lifecycle — present, as session events

```
dsh-compaction/src/types.ts:24  'compaction/start': { compactionId; sourceCommandId?; turn }
dsh-compaction/src/types.ts:34  'compaction/summary': { compactionId; summary: ContentBlock[]; … }
dsh-compaction/src/types.ts:72  'compaction/end': { compactionId; sourceCommandId?; turn; error? }
```
Appended at `dsh-compaction-basic/src/region.ts:210` (start), `:491` (summary), `:237`/`:245` (end;
`error` on failure). Every trigger — manual `/compact`, pressure, context overflow — routes through
`compactRegion` → `compactSurfaceRegion` (`dsh-compaction-basic/src/index.ts:307,362`), so one
listener sees all compactions. There is no dedicated hook: a plugin subscribes with
`ctx.on('session/event', (session, event) => …)`, declared at `dsh-session/src/index.ts:79` and
published on append at `:906` (`invokeContainedSessionObservers`). The only compaction *hook* is the
waterfall `compaction/summary-error` (`dsh-compaction/src/index.ts:106`), a recovery seam, not
pre/post.

### (b) Task store — a service and a session event

- Service `ctx.agentTeams` (`dsh-agent-team/src/index.ts:61`): `getTask(caller,id)` (:138),
  `listTasks(caller)` (:147), both needing a `caller: Agent`; the bridge already resolves it
  (`index.js:687`).
- Event `'team/task': {version:2; teamId; task: TeamTaskSnapshot}` (`dsh-agent-team/src/types.ts:181`),
  appended per revision by `journal.ts:63`, consumed at `projection.ts:113`. "Stored only in the
  Team Lead Session"; `TeamId` is the lead session id (`types.ts:15-16`), so
  `events.teamNameForSession(teamId)` yields the `session-xxxxxxxx` name the bridge mirrors.
- **`TeamTaskSnapshot` has no metadata field** (`types.ts:64-75`): DSH's task model cannot carry
  PACT's metadata (teachback_submit, handoff, variety, intentional_wait). That is G-04's platform
  root cause, not a missing mapping.

### (c) Tool registration present; (d) subscribed hooks

`ctx.tools.register(definition)` registers `pact_agent` (`index.js:296` `registerPactAgent`, call
:392, literal ToolDefinition :329-390), so a bridge-registered tool that also writes a PACT task file
(the G-04 substrate) is feasible with the existing mechanism; the promised
`pact_task_{create,update,list,get}` are **not** registered today (G-21 confirmed).
`wire()` (`index.js:589`) subscribes to `tools/pre-execute` (:595), `tools/post-execute` (:603),
`agent/pre-step` (:623), `agent/created` (:647), `agent/turn-stopping` (:736), `agent/status` (:747),
`session/disposed` (:753), `subagent/start` (:757), `subagent/end` (:771) — but **not** to
`session/event`, the one hook carrying both `team/task` and `compaction/*`. That single missing
subscription is the whole of G-01/G-02's missing half on the bridge side.

## 2. Emit inventory = G-03 parity inventory

One table serves both: each hooks.json event, the bridge kind(s) that can produce its manifest, the
DSH hook point and call site, and the verdict. Unit = one hooks.json registration, enumerated through
the real registry: **34 registrations, 13 events, 28 modules**
(`vendor/pact-plugin/pact-plugin/hooks/hooks.json`).

| hooks.json event | regs | bridge kind @ DSH hook point (call site) | verdict |
|---|---|---|---|
| UserPromptSubmit | 4 | prompt.submit @ `agent/pre-step` (`index.js:624`) | EMITTED |
| SessionStart | 2 | session.start @ `agent/created` (`index.js:705`) | EMITTED (§6.6) |
| PreCompact | 1 | — | **NEVER-EMITTED** |
| PostCompact | 1 | — | **NEVER-EMITTED** |
| PreToolUse | 10 | tool.pre / agent.spawn.pre @ `tools/pre-execute` (:596; kind `lib/events.js:134`) | EMITTED, all matchers satisable |
| SubagentStop | 1 | agent.stop @ `subagent/end` (`index.js:772`) | EMITTED |
| Stop | 1 | turn.stop @ `agent/turn-stopping` (`index.js:737`) | EMITTED |
| SubagentStart | 2 | agent.start @ `subagent/start` (`index.js:758`) | EMITTED |
| SessionEnd | 1 | session.end @ `session/disposed` (`index.js:754`) | EMITTED |
| TaskCompleted | 1 | — | **NEVER-EMITTED** |
| TeammateIdle | 1 | agent.idle @ `agent/status` idle (`index.js:749`) | EMITTED |
| PostToolUse | 7 | tool.post @ `tools/post-execute` (`index.js:604`) | EMITTED, all matchers satisable |
| PostToolUseFailure | 2 | tool.fail @ `tools/post-execute` `isError` (:604) | EMITTED, `Bash` satisable |

31 EMITTED, 3 NEVER-EMITTED, **0 MATCHER-GAP**: `lib/tools.js:11-40` maps every name the PACT
matchers use (`Bash`, `Agent`, `Edit|Write`, `TaskUpdate`, `TaskCreate|TaskUpdate`,
`AskUserQuestion|Bash`, `Skill`) onto a canonical name, and `registry.matcher_matches`
(`runtime/registry.py:119`) evaluates canonical names, so the three gaps are emitter gaps.
`lib/events.js:223-241` already defines `taskEvent()` for `kind:'task.completed'` with **no call
site** anywhere (grep over `adapters/`, `python/`, `harness/`): scaffolding, not live code. Two
defects before wiring: `session:{id:'team-task'}` (:231) and `task.teamName` (:236), where the real
snapshot carries `teamId`/`ownerName`.

**The lie the test must catch today.** `applicability_for` derives RUN/DISABLE from the *declared*
capability set only (`capabilities.py:249-255`, mapping `:201-215`). DSH declares
`EVENT_TASK_COMPLETED`, `EVENT_COMPACT_PRE/POST`, `UI_COMPACT_INSTRUCTIONS` (`adapters/dsh.py:53-84`):

```
dsh tier: T3 | capabilities: 25
applicability: {'run': 28} rows: 28
  agent_handoff_emitter.py     run  events=('TaskCompleted',)
  postcompact_archive.py       run  events=('PostCompact',)
  precompact_state_reminder.py run  events=('PreCompact',)
```
That is what `pact doctor` prints (`cli.py:299-305,395-410`): a hand-written claim with no evidence
link to an emitter, inherited by the applicability table.

## 3. G-01 — where TaskCompleted can be produced

- **A. Tool result** (`tools/post-execute`, `index.js:603`). `team_task_update` → canonical
  `TaskUpdate` (`lib/tools.js:31`); its output is the task view
  (`dsh-tool-agent-team/src/index.ts:218` `jsonOutput(TASK_VIEW_SCHEMA)`, returned :232) and
  `ToolExecutionSuccess.value` is that canonical value (`dsh-tools/src/contracts.ts:340-350`). On
  `action:'complete'`, `result.value` = `{id, revision, subject, description, status, blockedBy,
  writeScopes, ownerId?, ownerName?, ready, writeScopeWarnings}`; session and actor are the completing
  agent's own. No metadata exists to carry.
- **B. Session event** (`ctx.on('session/event')`). Filter `event.type === 'team/task' &&
  event.data.task.status === 'completed'`: authoritative and revision-keyed, carries `teamId` →
  team; but appended to the **lead's** session only, no agent identity, and re-fires when a completed
  task is edited.

**The blocker either way.** `agent_handoff_emitter.py` reads `task_metadata =
task_data.get("metadata") or {}` (:376) via `read_task_json` and suppresses unless
`isinstance(handoff, dict) and handoff` (:397-398). `task_utils` resolves that file under
`get_claude_config_dir()/tasks/{team}/{task_id}.json` (:431) — on DSH `~/.pact/tasks/{team}/…`,
written by nothing — so a correct frame still exits `suppressOutput` at :398. G-01's exit criterion
("assert the event plus a memory row") therefore **requires** the G-04 substrate: a registered bridge
task tool writing PACT task JSON (feasible per §1c), or a mirror beside the team mirror
(`lib/team.js:23,67,93`) fed from the `team/task` snapshot. The mirror cannot inherit
`metadata.handoff` — DSH has no metadata field, so the bridge must own that content (the G-04 design
question).

## 4. G-02 — compaction, honestly

The extension point exists; the bridge never subscribes — G-02 is not the platform absence "the hooks
cannot run" implies. Fidelity differs:

- `compact.pre` ← `compaction/start`. `precompact_state_reminder.py` produces only
  `custom_instructions` (:18-20) → a `compact_instructions` directive (`decode.py:174`);
  `decisions.js` handles deny/ask/cancel/block/inject/notify only, so **no branch renders it**, and
  DSH offers no seam to add text to the summarizer (the directive is a module-private constant,
  `dsh-compaction-basic/src/summarizer.ts:31`, delivered as the final user message). PreCompact would
  run and do nothing: declare that channel unsupported with a user-visible warning; the only real
  alternative is replacing the `CompactionEngine` with a PACT-aware subclass (out of P1 scope).
- `compact.post` ← `compaction/end`, with `compact_summary` from the preceding
  `compaction/summary.data.summary` (join `ContentBlock` text). Since `postcompact_archive.py` only
  writes the summary to disk, this half is **full fidelity**. Caveats: skip emission when `error` is
  set (`region.ts:245`; Claude never fires PostCompact for a failed compaction); and DSH has no
  post-compaction SessionStart, so `session_init.py:872` (`source == "compact"`) never consumes the
  archive. Synthesising `session.start` with `source:'compact'` after `compaction/end` would match
  Claude and give the archive a reader, but re-runs every SessionStart hook — an architect decision.

Observe-only is correct: `session/event` is an emit hook with contained listeners (no veto, no
inject), matching both vendored hooks, which are non-blocking and always exit 0.

## 5. Test seams and recommendation

- JS liveness: `wire.test.js:22` `fakeCtx` exposes `listenersFor/emit`; :65 `depsFor(evaluate,ctx)`
  spies the frame Python would see. A `session/event` listener is drivable directly —
  `ctx.emit('session/event', session, {type:'team/task', data:{…}})` — assert the spy saw
  `kind:'task.completed'`. `worker.test.js:1-30` shows the real-worker path (~300 ms/case).
- Python enumeration: `test_registry.py` loads hooks.json through `HookRegistry`;
  `test_applicability.py:22-27` asserts the 28-row table; `test_dsh_adapter.py:94-108` asserts the
  `TaskCompleted` frame.

**Recommendation — two layers, one per side of the seam.** Enumeration in Python
(`python/tests/test_event_coverage.py` over `conformance/coverage.py`), which owns hooks.json,
`_KIND_TO_MANIFEST` (`adapters/dsh.py:160-175`, `engine.py:250-265`), `matcher_matches` and the
capability model. Liveness in JS, which owns the cordis wiring. Declare the emitted-kind inventory
once (`lib/events.js`, e.g. `EMITTED_EVENTS`: kind → hook point), assert it live in JS, and have
Python *read* it (`node -e` import) so no list is duplicated. Python then fails any hooks.json
registration unreachable from a declared kind + canonical tool, unless listed in an explicit
unsupported table that `pact doctor` prints as a warning (`cli.py:429-431` is the warning sink).
Name it `event_coverage`: `conformance/parity.py` is already the byte-for-byte bridged-shim parity
gate, and the collision would mislead readers.

## 6. Risks and open questions for the architect

1. **G-01 is gated on G-04.** Ship the emitter without the memory row (criterion unmet) or pair it
   with the task-file mirror; it cannot fire on DSH facts alone.
2. **Session identity for `task.completed`.** Tool-result path = completing agent's session (matches
   Claude, which fires in the owner's session); session-event path = lead session. The journal entry
   lands in the frame's session file, so this changes which journal a harvest reads.
3. **Duplicate emissions.** Gate the tool path on `action === 'complete'` and/or dedupe on the
   revision-keyed `taskEvent` id (`lib/events.js:227`); a later edit of a completed task must not
   emit a second `agent_handoff`.
4. **`events.taskEvent` is unfit as-is** (placeholder session id, wrong team field) — fix or replace
   before wiring.
5. **`UI_COMPACT_INSTRUCTIONS` over-claim.** A declared capability with no rendering is silently
   dropped by `decisions.js`; downgrade it in the change that emits compact events, or warn.
6. **SessionStart fidelity.** DSH has no `session/start` hook — only `agent/created`
   (`dsh-session/src/index.ts:43-87`) — so a resumed session emits nothing, and there is no
   post-compaction SessionStart.
7. **Not verified live:** that a root-context `session/event` listener receives `team/task` from the
   lead session; that `result.value` on a real `team_task_update` is the view object; the ordering
   of `session/event` vs `tools/post-execute` for one completion; that `compaction/start` precedes
   summarization in every backend (checked only for `dsh-compaction-basic`).

## 7. Evidence

```
$ python3 /tmp/dsh-probe/parity.py
registrations: 34  events: 13  modules: 28
verdicts: {'EMITTED': 31, 'NEVER-EMITTED': 3}

$ python3 /tmp/dsh-probe/app.py
dsh tier: T3 | capabilities: 25
applicability: {'run': 28} rows: 28

$ (cd adapters/dsh && node --test test/)   ℹ tests 65  ℹ pass 65  ℹ fail 0
$ pytest python/tests/test_applicability.py python/tests/test_dsh_adapter.py -q
15 passed
```

Current session journal (`~/.pact/pact-sessions/pact-harness/9e8b24c7-…`) holds `session_start`,
`lifecycle_decision`, `dispatch_decision` and **0 agent_handoff / 0 compact** events, matching the
roadmap's G-01/G-02 baseline.
