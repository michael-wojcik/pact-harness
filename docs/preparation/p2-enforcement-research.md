# P2 enforcement research — gated channels, native dispatch, per-gate matrix (DSH)
Read-only research for milestone P2 (docs/roadmap.md §4/§5, docs/plans/p2-enforcement-scope.md). No code, test, roadmap or vendor change; the only
write is this file. DSH claims are source-level from the installed asar (read-only extraction into `/tmp/dsh-src`; package paths are relative to
`dsh/node_modules/@deepseek-ai/`, version 0.2.2-rc.5). Repo facts are from branch `p1-event-memory-truth`. Two live probes decide two gaps (§9).
**Verdict.** G-07 splits: nested `tools.*` calls from `run_code` already traverse the shared guarded pipeline (prove and gate them); direct Node
fs/process calls bypass every tool event and are bounded only by the session sandbox. G-08 is a real bypass only because dispatch_gate allows
non-`pact-*` spawns, and the bridge cannot rewrite spawn args — close it with a native-dispatch rule. G-10 needs a matrix, but
SubagentStop/TeammateIdle have no refusal rendering and turn-stop ignores the per-gate table. G-20 is config+CLI+doctor over the managed profile
block. G-21's plan trigger never fires on DSH — amend the plan. G-22/G-26 need a declared catalog and a doctor failure on unmapped mutators; 12 live
mutating tools are unmapped today.

## 1. Evidence base
Bridge `adapters/dsh/{index.js,lib/*.js,cordis.patch.yml,test/*}`; Python `pact_harness/{cli,capabilities,
adapters/dsh,runtime/{registry,vocabulary},conformance/*,install/dsh}.py`; vendor `hooks/hooks.json` (34 registrations / 13 events / 28 modules) and
its 12 refusal-capable modules; DSH packages cited inline.

## 2. G-07 — `run_code` (PTC)

| Channel | Gated by PACT today? | Why |
|---|---|---|
| Nested `await tools.x(...)` | **Yes** — same pre-apply gates, same canonical names; a deny fails the sub-call | §2.1 |
| Direct Node I/O (`node:fs`, `child_process`, fetch) | **No** — no tool event exists; only the OS sandbox bounds it | §2.2 |

**2.1 Nested calls already run on the shared pipeline.** `run_code` is the only directly callable tool; other direct calls are rejected before policy
(`dsh-tool-executor-ptc/src/index.ts:16`, `:39-44` — `get` admits `run_code`, `reject` raises `ToolNotFoundError`). Nested calls reuse the same
`ToolExecutionPipeline` (`index.ts:23,39-44,60-62`; `src/ptc.ts:385-399` "prepare = pre-execute/guards, complete = post-execute", `:594-599` `await
executor.prepare(input)` then `executor.dispatch`). Identity is exposed and consumed by the bridge: `ptc.ts:519-528` builds `subCallId =
"<parent>:ptc:<n>"`, `rootCallId`, `parent: exec.token`; the bridge's tool event carries `parent_call_id`/`is_sub_dispatch` (`lib/events.js:199-206`,
`:201` keeps `tool.native`). The gate waterfall is the one the bridge listens on (`dsh-tools/src/pipeline.ts:198-203`; decisions
allow/deny/cancel/ask, `dsh-tools/src/events.ts:9-13`, applied `pipeline.ts:204-230`; bridge listener `adapters/dsh/index.js:1032-1038`;
canonicalisation `lib/tools.js:11-45`). The plan promised the missing witness — `docs/plan.md:380` ("a conformance test proves a mutating sub-call is
denied exactly as a direct call is"), `docs/plan.md:475` — but no such test exists (only the wire-shape contract test,
`python/tests/test_contract_events.py:107-113`). The outer transport is unclassified by design: no matcher names `RunCode` (`hooks/hooks.json:76-147`)
and `bootstrap_gate` allows unclassified tools (`bootstrap_gate.py:739-746`) — correct if sub-calls are gated.

**2.2 Direct Node I/O bypasses the tool layer.** The program is ordinary Node: "Node globals remain available"; "Direct filesystem, network and
subprocess operations remain Node operations, subject to the selected OS sandbox"; the README's own example imports `node:fs/promises`
(`dsh-ptc-runtime-node/README.md:68-72`). The shipped child bootstrap passes **no import handler** (`src/process-entry.ts:5`, `src/launch.ts:69` call
`runNodeMain(...)` with three arguments; the seam is runner-local only, `src/process.ts:38-43`), so the host composition cannot install one.
Confinement is the DSH sandbox only, resolved per session (`README.md:12`; `dsh-tool-executor-ptc/src/ptc.ts:262-263` `ctx.get('sandboxPolicy')`;
`dsh-ptc-runtime-node/src/policy-processes.ts:48` `resolve({session}).mode`); this desktop profile runs `danger-full-access`. **Live probe (§9.1):**
from `run_code`, `node:fs/promises` wrote/read/stat/unlinked `/tmp/p2-ptc-direct-probe.txt` and `node:child_process` exposed `spawn`; `process.env`
was empty. No `tool.pre` event is produced for any of it.

**2.3 Smallest faithful implementation.** (1) Catalog the transport honestly (G-22): `run_code`/`RunCode`, `channel: "ptc-transport"`, `nested: true`,
noting nested calls inherit the canonical gated surface. (2) Add the missing nested-gate witness: a `wire.test.js` case with an `exec` carrying
`parent` and canonical `Write` → stub evaluate deny → assert the same deny decision as a direct call; plus a lane probe using `wait_filler_gate`
(denies bare `true`, per its docstring) promoted in a throwaway profile, then `tools.bash({command:"true"})` inside `run_code` must surface
`ToolCallError` (no destructive op). (3) Bound the direct-Node channel with a bridge rule `run_code_capability` on native `run_code`: in `enforce`
mode deny when `args.sandbox_permissions` requests `danger-full-access`, or when the resolved session policy is wider than `workspace-write`; the
reason names the remedies (lower permission mode, or add a declared exemption row). (4) **Amend the G-07 criterion**: "cannot mutate files or execute
commands outside a PACT gate" is unachievable for direct Node I/O. Honest text: tool-mediated mutations are gated; direct Node mutations are bounded
by the DSH sandbox, and enforce mode refuses the transport when that bound is wider than `workspace-write`. Without the amendment enforce mode claims
a boundary no witness can show. Rejected: deny `run_code` outright (kills PTC); exemption-only (leaves the bypass with no visible bound).

## 3. G-08 — native `subagent` / `subagent_fork` / `workflow`
No `subagent_type`: parameters are `cwd, description, name, prompt` (+ preset/model fields, `dsh-tool-subagent/src/index.ts:218-260`); `agent_preset`
exists only when the host configured presets (`:239-245`), which this profile did not. They call `ctx.subagents.startActivation({provider, label,
name, prompt, parent, delivery:'parent'})` (`:326-333`); the child session is `origin: 'subagent'` (`dsh-subagent/src/child-agent.ts:150`).
`subagent/start` carries only `runId/provider/parentSessionId/id/local` — **no name or persona** (`dsh-subagent/src/types.ts:95-109`), so the bridge
cannot rebuild a roster from it.

| PACT semantic | `pact_agent` | Native spawn | Evidence |
|---|---|---|---|
| type→persona | explicit `subagent_type` | only if the child *name* matches a playbook persona | `findPersona` `index.js:426-440`; injection `:1171-1182` |
| dispatch validation | yes (`subagent_type` in frame) | **no** — `dispatch_gate` ALLOWs every non-`pact-*` spawn before its rules | `dispatch_gate.py:379-386` |
| team roster/desk | recorded with persona `agentType` | suppressed for subagent-origin sessions | `index.js:388-396` vs `:1102-1113` |

A native spawn named `architect` can *accidentally* get `pact-architect`'s persona, but no gate validates the type and the specialist never enters the
roster. `workflow` is a second dispatch channel of the same class: it "fans out subagents" from a JS script (`dsh-tool-workflow/src/index.ts:1-8`), is
base-mounted (`dsh-base/cordis.patch.yml:410-416`), and is absent from this session's SDK (§9.2 — verify per profile). **Can the bridge rewrite? No.**
Pre-execute decisions cannot change arguments (§2.1); the plan forbids shadowing a native tool name (`docs/plan.md:372`); the start payload has no
name/type to mirror. **Recommendation.** Add a bridge rule `native_dispatch` on `tool.pre` when `tool.native` is `subagent`/`subagent_fork`: deny when
the prompt carries a PACT role/persona token (`YOUR PACT ROLE:` or `pact-<name>`), with a reason directing to `pact_agent`; allow otherwise (PACT's
anonymous cold-reviewer lane). `workflow` gets the same treatment in enforce mode (its script cannot be inspected for intent; deny with reason by
default, exemption row if a use case appears). Shadow mode turns the same verdict into a notice. Tests: (a) `pact_agent` still spawns and is rostered;
(b) native spawn with a PACT role token is denied in enforce mode with the reason; (c) anonymous native spawn allowed; (d) `workflow` denied in
enforce mode; (e) persona test states injection is name-matched, not type-derived. Residual declared, not faked: native children cannot be rostered
from `subagent/start`; roster truth requires `pact_agent`.

## 4. G-10 — per-gate conformance matrix and promotion policy
**4.1 Refusal-capable inventory (12 modules).**

| Gate | Event / matcher | Refusal | Trigger | DSH rendering | Current |
|---|---|---|---|---|---|
| `merge_guard_pre` | PreToolUse Bash | deny | destructive git/gh/API ops without token | tool.pre deny | **enforce** |
| `git_commit_check` | PreToolUse Bash | deny | secrets/.env in staged commit | tool.pre deny | **enforce** |
| `bootstrap_gate` | PreToolUse none | deny | Edit/Write/Agent/NotebookEdit before marker | tool.pre deny | shadow |
| `wait_filler_gate` | PreToolUse Bash | deny | bare `true`/`sleep N` | tool.pre deny | shadow |
| `dispatch_gate` | PreToolUse Agent | deny/warn | PACT-prefixed spawns only (§3) | agent.spawn.pre deny | shadow |
| `worktree_guard` | PreToolUse Edit\|Write | deny | edit outside `PACT_WORKTREE_PATH` (no-op unset) | tool.pre deny | shadow |
| `pin_staleness_gate` / `pin_caps_gate` | PreToolUse Edit\|Write | deny | stale-pins marker (inert, #1651) / pin cap overflow | tool.pre deny | shadow |
| `task_claim_gate` | PreToolUse Edit\|Write\|Bash | none | advisory only ("NEVER denies") | n/a | not promotable |
| `handoff_ordering_gate` | PreToolUse TaskUpdate | deny | #865 variety wiring only; reads camel `taskId` | tool.pre deny | shadow; G-36 closed by PR #6 — promotion blocked by G-39/G-40/G-41 |
| `stop_background_gate` | Stop | block | turn end with live background jobs | turn.stop **steer**; `mode !== 'shadow'` ignores the per-gate table (`index.js:1192-1201`) | implicit under `enforce` |
| `validate_handoff` | SubagentStop | block | missing/invalid HANDOFF | **none** — `subagent/end` discards directives (`index.js:1233-1245`) | unroutable today |

Observe-only by construction: UserPromptSubmit `bootstrap_prompt_gate` (no deny paths), TeammateIdle (`index.js:1203-1207`), TaskCompleted,
SessionStart/End, compaction modules. `merge_guard_post` is token lifecycle, not a refusal. **4.2 Matrix format.** Commit
`docs/conformance/gate-matrix.json` as SSOT (one row per module above) and render the table in `docs/platforms/dsh.md` (generated or test-checked).
Fields: `gate`, `event`, `matcher`, `refusal`, `trigger`, `reads` (tool_input keys), `normalisation`, `emitter` (kind + hook point), `control`
(deny/ask/block/steer/none), `mode`, `parity` (`proven|absent|blocked:<id>`), `witness`. **4.3 Promotion policy (all must hold).** P1 emitter witness
(event emitted; DSH hook key matches the emitter; G-37 closed by PR #6 with declaration-derived fixtures). P2 input parity (every key the gate reads is produced by
`lib/tools.js:166` (`normalizeArguments`, with G-36's task alias block above it); G-36 for task args; `file_path` for `str_replace_editor`). P3 verdict parity (same operation through a direct Claude frame and a
bridge-synthesised frame yields the same exit/directive set — extend `conformance/suite.py:98-127` and `parity.py:1-16` with a DSH-frame cell per
gate). P4 control rendering (branch exists, else observe-only). P5 fail direction (unreachable harness denies in enforce, `index.js:767-779`; gate
failure path tested). P6 doctor visibility (§5). Promotion order: `worktree_guard` (after UNVERIFIED 1), `pin_caps_gate`, `handoff_ordering_gate`
(after G-36), `dispatch_gate` (after §3), `wait_filler_gate` (low value), `bootstrap_gate` (false-positive risk), `pin_staleness_gate` (inert),
`stop_background_gate` (routing fix), `validate_handoff` (no channel). **4.4 Test that fails a bad promotion.** For every gate in the effective
`enforce` set require a matrix row with `parity: "proven"` and a witness; a fixture matrix promoting one gate with `parity: "blocked"` must fail, and
doctor's problem list must exit non-zero (mirrors G-03's mutation test).

## 5. G-20 — `pact mode` CLI
**Today.** Mode lives in the profile-patch managed block written by `pact install` (`install/dsh.py:165-193`, default gates `:39`), validated by
`index.js:29-32,68-77`, applied per gate by `decisions.shouldEnforce` (`lib/decisions.js:11-15`), recorded in `dsh-activation.json`
(`index.js:554-568`). `pact doctor` prints only the recorded global mode (`cli.py:440-446`) and has no gate table; no CLI edits the table except
re-running `pact install` (`cli.py:522-572`). The plan promises `pact mode [--gate ID=shadow|enforce|off] [--adapter ID]` and doctor printing it
(`docs/plan.md:256,367`). **Shape.** Bridge config gains `gates: {id: off|shadow|enforce}` (keep `enforceGates` as sugar; `off` skips evaluation,
distinct from shadow's evaluate-and-log) and records it in the activation file. CLI: `pact mode [--adapter dsh] [--json]` prints `gate | event |
matcher | mode | source`; `pact mode --gate worktree_guard=shadow` (repeatable) or `--all shadow` edits the managed block and prints a diff; refuse
when the block is absent (point at `pact install`). Doctor prints the table plus checks: patch vs activation mismatch = warning; enforced gate without
the §4.4 parity row = error; unknown gate id = error. Tests: CLI edit+read-back (pattern `python/tests/test_install_dsh.py`), doctor text/JSON
assertions, JS `normalizeConfig` cases, and the §4.4 promotion test.

## 6. G-21 — `pact_task_*` fallback
**Facts.** The board is mounted unconditionally in every dsh-base profile: `dsh-base/cordis.patch.yml:363-372` mounts `dsh-subagent`,
`dsh-agent-team`, `dsh-tool-agent-team` (headless is a patch over dsh-base, `dsh-headless/cordis.patch.yml:1-7`). The tools register unconditionally
but are hidden per agent unless Team mode is on (`when: ({agent}) => enabled(agent)`, `dsh-tool-agent-team/src/index.ts:102-111,117-141,182,198,234`);
`enabled` is the root session's `team/mode` state (`dsh-agent-team/src/index.ts:94-96`), default off (`:49-52,79-86`). With Team mode off the board
refuses its own API: `task-board.ts:43` throws `TEAM_DISABLED`. **Consequence.** The plan's trigger — fallback "registered only when `ctx.agentTeams`
is absent" (`docs/plan.md:371`) — never fires on DSH, and the observable absence (tools hidden) cannot be served by wrapping the service
(TEAM_DISABLED). A bridge-owned second board would duplicate G-33's two-writer risk and G-32's non-authoritative dependencies. **Recommendation: plan
amendment.** On DSH the board is native and always mounted; a fallback is unnecessary where the adapter declares `NATIVE_TASK_BOARD`
(`adapters/dsh.py:75`). When Team mode is off, PACT must surface the host refusal (doctor error/note: "task board unavailable: Team mode off"), not
emulate it. Optional behavioural closure for solo sessions: set `agent-team: {defaultEnabled: true}` in the installer's managed block (config exists,
`dsh-agent-team/src/index.ts:49-52`) and prove `team_task_*` visibility with a profile-activation test (UNVERIFIED 2). If implementation is still
demanded, the only honest substrate is a bridge-owned store, declared as *not* the host board.

## 7. G-22 / G-26 — tool catalog and vocabulary completeness
**Today.** The bridge maps 26 native names (`lib/tools.js:11-45`); of the live catalog's 52 tools only 19 are mapped, and unmatched names pass through
unchanged (`:57-60`), where gates treat unknown as unclassified = allowed. Python defines `CANONICAL_TOOLS`/`MUTATING_TOOLS`
(`runtime/vocabulary.py:18-47`) but nothing reads `MUTATING_TOOLS` (repo-wide grep: definition only); the DSH adapter declares no catalog and doctor
never checks completeness. The plan promises doctor enumerates the declared catalog and fails on unmapped mutators (`docs/plan.md:260,473`). **Live
catalog** = this session's PTC SDK bindings (§9.2): **52 tools**, 19 mapped, 33 unmapped; twelve unmapped live tools mutate (table also lists packaged
channels not in this profile):

| Native (source:line) | Mutation | Recommendation |
|---|---|---|
| `job_kill` (`dsh-tool-jobs/src/index.ts:570`) | kills host jobs | mutating, exempt (no gate models it) |
| `schedule_create`/`schedule_edit` (`dsh-tool-schedule/src/index.ts:372,435`) | persists schedules | mutating, exempt |
| `create_goal`/`update_goal` (`dsh-tool-goal/src/index.ts:208,235`) | persists goal state | mutating, exempt |
| `create_worktree` (`dsh-experimental-tool-worktree/src/index.ts:18`) | branch + worktree | mutating, exempt |
| `terminal_open`/`terminal_close`/`terminal_signal` (`dsh-tool-terminal/src/index.ts:166,365,340`) | spawns/kills PTYs | mutating, exempt (`terminal_send` stays mapped to Bash) |
| `ralph` (`dsh-tool-ralph/src/index.ts:411`) | fresh-agent loop | dispatch channel → §3 rule |
| `cua` (`dsh-cua/src/index.ts:304`) | desktop input | mutating, exempt (approval-gated) |
| `working_directory` (`dsh-tool-working-directory/src/index.ts:21`) | session cwd | mutating, exempt |
| `office_render/convert/recalculate` (`dsh-tool-office/src/index.ts:163,191,206`) | writes files | **map to `Write`** + synthesise `file_path` (packaged, not in this profile's SDK) |
| `workflow` (`dsh-tool-workflow/src/index.ts:1-8`) | fans out subagents | dispatch channel → §3; base-mounted, not in this SDK |

Non-mutating unmapped (declare `mutating: false`): `get_goal`, `list_agents`, `list_subagent_models`, `job_list`, `job_output`, `schedule_list`,
`schedule_view`, `session_*` reads, `terminal_list`, `terminal_read`, `user_terminal_list/read`, `wait_agent`, `web_fetch`, `web_search`,
`load_workspace_dependencies`, `present`.

**Catalog shape.** `adapters/dsh/tool-catalog.json`: one entry per host tool name — `{native,
canonical|null, mutating, channel, policy: gated|exempt, reason}` — covering the live catalog, the packaged-but-unmounted tools above, and
bridge-registered tools (`pact_agent` mapped; `pact_task_metadata` mapped to `TaskUpdate`). Doctor: fail when a mutating entry has neither a canonical
mapping nor an exemption reason; fail when a `MUTATING_TOOLS` name has no entry; warn when the packaged/live snapshot has a name missing from the
catalog. Tests: fake-catalog test (one mutator missing → doctor non-zero), catalog-vs-snapshot completeness (checked-in fixture + documented
regeneration), and `office_*` → `Write` path synthesis.

## 8. Dependencies, risk, UNVERIFIED
- G-07 depends on the criterion amendment (load-bearing: without it enforce claims an invisible boundary); the
  witness test needs only a test. G-08 depends on `tool.native` (already in events) and the §3 rule; residual risk
  is the persona-token heuristic — a PACT-shaped prompt without the token slips, and the matrix must say so.
- G-10's handoff gate depends on G-39/G-40/G-41 (G-36 closed by PR #6), on G-20 (table) and the turn-stop routing fix; SubagentStop/TeammateIdle have
  no control channel, so they stay observe-only. G-20 depends on bridge config + installer + doctor; the
  managed-block edit must stay idempotent (the pattern exists).
- G-21 depends on the docs amendment (optional profile `defaultEnabled`); it must not read as "fallback
  implemented". G-22/26 depend on catalog + doctor + tests; `MUTATING_TOOLS` cannot express non-Claude mutators,
  so catalog `exempt` rows are the honest carrier.
UNVERIFIED — each needs the named check: (1) `PACT_WORKTREE_PATH` reaching hook children on DSH (`worktree_guard` is a no-op without it) — export in a
worktree lane and print the hook env from a probe hook; (2) `agent-team.defaultEnabled: true` in the managed profile block being respected — `dsh
--profile pact --dump-config`; (3) whether any PACT-relevant profile renders `workflow`/`office_*`/`interrupt_agent` — one headless activation per
profile, dump the SDK list; (4) nested-call deny end-to-end — source says yes, live probe needs a promoted harmless gate (§2.3(2)); (5) direct Node
subprocess execution — only `spawn` availability was probed.

## 9. Evidence appendix
**9.1 Direct-Node probe inside `run_code` (2026-11-30).** Program imports `node:fs/promises`, writes/reads/stats/unlinks
`/tmp/p2-ptc-direct-probe.txt`, then imports `node:child_process`; output:
`{"directWrite":"direct-node-write","size":17,"childProcessSpawn":"function","node":"v24.21.0","envKeys":0}`. **9.2 Live session tool catalog (PTC SDK
bindings, `Object.keys(tools)`).** 52 tools: ask_user_question bash create_goal create_worktree cua edit get_goal glob grep job_kill job_list
job_output list_agents list_subagent_models load_workspace_dependencies pact_agent present ralph read read_image schedule_create schedule_edit
schedule_list schedule_view send_message session_event_read session_event_search session_event_trace session_search session_trace skill subagent
subagent_fork team_task_create team_task_get team_task_list team_task_update terminal_close terminal_list terminal_open terminal_read terminal_send
terminal_signal todo_write update_goal user_terminal_list user_terminal_read wait_agent web_fetch web_search working_directory write. Observed, needs
a check: `pact_task_metadata` is registered by `adapters/dsh/index.js:1377-1381` but is not in this list; verify the running bridge build before a P2
test relies on the metadata channel. **9.3 Census.** hooks.json: 13 events, 34 registrations, 28 modules; PreToolUse 10 registrations over 10 modules
(`hooks.json:76-147`); refusal-capable modules 12; enforced 2. `grep -rn "MUTATING_TOOLS" python/ adapters/` → definition only
(`runtime/vocabulary.py:45`); `rg -l "is_sub_dispatch"` → protocol only, no conformance test.
