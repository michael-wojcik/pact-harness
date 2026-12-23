# Upstream PACT v4.9.5 → v4.9.9 behavioral delta and DSH impact

Status: PREPARE-phase research (task-7, teammate `prep-upstream`). Read-only analysis of the pinned upstream
work repoinventory at `/Users/mj/Sites/pact-harness/vendor/pact-plugin` plus the DSH adapter sources on the
`absorb-upstream-v4-9-9` worktree. No runtime probe was executed for this note; every DSH statement below is
either a direct source reading (cited) or an explicitly labelled prediction that still needs a runtime witness.

## 1. Scope, pin and method

- Baseline: tag `v4.9.5` of the vendored work repo (the version the installed plugin currently reports).
- Delta target: commit `c56c722b` ("Document which paths follow CLAUDE_CONFIG_DIR and make shell reach a host
  requirement (v4.9.9)", #1765) — the newest commit pinned for absorption. All diffs below are
  `git diff v4.9.5 c56c722b -- pact-plugin` in `/Users/mj/Sites/pact-harness/vendor/pact-plugin`.
- The delta is exactly three PRs on top of v4.9.5 (plus the v4.9.9 docs PR):
  | Version | Commit | PR | Subject |
  |---|---|---|---|
  | v4.9.6 | `d5fdfce0` | #1762 | fix(wait): end the lead's turn on watched or repeated filler, deny inert no-ops |
  | v4.9.6 | `2ff2b615` | #1761 | Probe possibly-absent files with Glob and Grep, not ls or grep -c |
  | v4.9.8 | `35eb3d28` | #1763 | Handoff emit: stable deferral reason with no session context, and no premature rows |
  | v4.9.9 | `c56c722b` | #1765 | Document which paths follow CLAUDE_CONFIG_DIR and make shell reach a host requirement |
- Method: full `git diff` review of every changed hook and shared module; selective line-level reading of the
  post-change files (extracted to a temp dir); static cross-read of `adapters/dsh/lib/{tools,events,team,decisions,handoff}.js`,
  `adapters/dsh/index.js`, and `python/src/pact_harness/runtime/{env,decode}.py`.

### 1.1 Inventory of the delta (43 files, +1791/−284 in `pact-plugin/`)

Hooks (14 modified + 2 new shared modules):
- `hooks/agent_handoff_emitter.py` (+163/−41)
- `hooks/task_lifecycle_gate.py` (+241)
- `hooks/wait_filler_gate.py` (+564; now 1272 lines)
- `hooks/pact_wait.py` (+80)
- `hooks/session_end.py` (+61)
- `hooks/bootstrap_gate.py` (+111)
- `hooks/session_init.py` (+4)
- `hooks/teammate_idle.py` (+3, docstring only)
- `hooks/shared/frame_role.py` **NEW** (171 lines)
- `hooks/shared/turn_scope.py` **NEW** (185 lines)
- `hooks/shared/agent_handoff_marker.py` (+19)
- `hooks/shared/failure_log.py` (+66)
- `hooks/shared/hook_infra_classifier.py` (+28)
- `hooks/shared/pact_context.py` (+14, docstring only)
- `hooks/shared/wait_target.py` (+10)
- `hooks/shared/compaction_owner.py` (+3, docstring only)
- `hooks/shared/HOOK_STDIN_DISCRIMINATORS.md` (+25/−..)

Artifacts: `agents/pact-{orchestrator,secretary,auditor}.md`, `commands/{bootstrap,comPACT,orchestrate,peer-review,pin-memory,plan-mode,prune-memory,refresh,telegram-setup,wrap-up}.md`,
`protocols/{pact-audit,pact-completion-authority,pact-protocols,pact-scope-contract,pact-scope-phases,pact-state-recovery,pact-workflows}.md`,
`reference/unattended-runs.md`, `skills/pact-agent-teams/SKILL.md`, `skills/pact-handoff-harvest/SKILL.md` (+ its
`test_skill_loading_harvest.py`), `skills/pact-memory/SKILL.md`, `skills/pact-testing-strategies/SKILL.md`.

## 2. Behavioral delta by area

### A. Handoff emission redesign — v4.9.8 (#1763) — the highest-risk delta for DSH

Old (v4.9.5): `agent_handoff_emitter.py` was the only writer of `agent_handoff` journal rows. It read the task,
checked owner/transition/handoff, wrote a `task_metadata_snapshot`, and only then tested `get_journal_path()`;
with no session context it exited silently with `{"suppressOutput": true}` and wrote nothing, claiming no
marker. DSH's `lib/handoff.js` (`dispatchVerified`) was built around that: dispatch `TaskCompleted`, verify the
journal row, and if absent retry ONCE behind a `contextPersisted()` guard ("G-50").

New (v4.9.8) adds four rules:

1. **Early deferral gate in the emitter (no task read, no marker).** Right after `pact_context.init()`, if
   `get_journal_path()` is falsy it classifies the frame via `shared/frame_role.classify_frame`; when the frame
   is not `unknown` and not a lead (`pact_context.is_lead`) and the task subject is not a teachback subject, it
   prints a stable line to **stderr** — `PACT handoff emit deferred: reason=… frame=teammate source=agent_handoff_emitter task_id=…`
   — and exits `{"suppressOutput": true}`. No marker is claimed, no row written. Lead frames and unknown frames
   stay silent here (lead deferral is reported by the lead-side path below).
2. **Lead-side emit in `task_lifecycle_gate.py` (#869).** On a `PostToolUse` frame whose canonical tool is
   `TaskUpdate` with `status == "completed"`, when `pact_context.is_canonical_journal_frame(input_data)` is true,
   the gate calls `_emit_completion_handoff()` → `_emit_lead_side_agent_handoff()`. That helper derives
   agent/subject/metadata from the task record, skips teachback and signal tasks, dedups via
   `handoff_already_emitted(team, task_id, occupant_hash(owner, subject), handoff_content_key(handoff))`, and
   appends the `agent_handoff` journal event (with `"team"` when team is known) using the shared marker/unclaim
   protocol. A second lead-side trigger is the **#956 write-time backstop**: a metadata-only `TaskUpdate` that
   writes `metadata.handoff` onto an already-`completed` task also re-emits (content-keyed, so an unchanged
   handoff dedups; a changed handoff re-fires by design). If the journal path is unavailable on a lead frame,
   the gate writes a `handoff_emit_deferred` entry (deduped per session/source/task) into
   `{config_dir}/pact-sessions/_session_init_failures.log` via `frame_role.note_deferral`.
3. **Emitter step-aside for canonical teammate frames.** After the snapshot, the emitter now skips — writing NO
   row — when it sees an owned task whose frame has a non-blank, non-lead `agent_type` AND
   `pact_context.is_canonical_journal_frame(input_data)` is true. Comment: "the lead-side emit already ran at
   the completing TaskUpdate and does not run again". The emitter still writes for: unowned tasks (owner taken
   from stdin `teammate_name`), unresolvable team store, absent `agent_type` (tmux / non-canonical frames).
4. **Shared id normalisation + marker helpers** (`agent_handoff_marker.py`): `task_id_is_missing` (only True
   for falsy values other than integer `0`) and `journal_task_id` (RAW id → `"unknown"` when missing, else one
   `sanitize_path_component` pass; non-idempotent by design so both emit paths must pass the raw id).

`frame_role.py`: `FRAME_LEAD/TEAMMATE/UNKNOWN`, `REASON_SESSION_CONTEXT_MISSING`, `REASON_SESSION_CONTEXT_NO_PROJECT_DIR`,
`DEFERRAL_PREFIX = "PACT handoff emit deferred:"`, `DEFERRAL_CLASSIFICATION = "handoff_emit_deferred"`.
`classify_frame` prioritises: `is_lead` → non-blank `agent_type` in lead types → non-blank `agent_type`:
`is_pact_specialist_type` (optional `PACT:` prefix then `pact-…`) or non-blank `teammate_name` → teammate,
else unknown → no `agent_type`: session-id identity match (`pact_context.identity_matched_team`) → lead;
non-blank `teammate_name` → teammate; else unknown; any exception → unknown. It never reads the context file.
`failure_log.py` docstring renames the log to "Hook Failure Log" and lists `handoff_emit_deferred` from
`task_lifecycle_gate` via `frame_role.note_deferral`; `agent_handoff_emitter` intentionally writes no entry.

`is_canonical_journal_frame` semantics (from `pact_context`): true for lead frames; otherwise requires a
non-empty string `session_id`, `init(input_data)`, persisted `team_name`, `leadSessionId` read from
`{CLAUDE_CONFIG_DIR}/teams/{team}/config.json`, and `session_id == leadSessionId` (or
`is_lead_context_frame(input_data)`); exceptions → False.

### B. Wait/filler gate: deny inert no-ops, end the lead's turn — v4.9.6 (#1762)

`wait_filler_gate.py` grew from a bare-true/sleep denier into a three-tier escalation gate with a turn-end.

- **Target commands.** Normalised (strip surrounding whitespace/trailing newline, leading `VAR=val` env
  assignments, one optional `command `/`builtin ` prefix, one trailing ` # …` comment) and matched against
  `true` or `sleep <N>[smhd]|infinity`.
- **New inert class, every role in a PACT session.** `:`; `true`; `echo`/`printf` of literal words joined only
  by `;`, `&&`, `||` (no `$`, backtick, redirections, globs, braces, `~`, `(`, `)`, `#`, `!`; `printf` with no
  `%` and no argument starting with `-`); `python3` stdin heredocs that only contain `pass`, constant
  expressions and `print` of constants. Unknown shapes are allowed. When no PACT team resolves, inert commands
  are allowed. Inert denials use `INERT_DENY_REASON` naming the no-op command.
- **Escalation gradient** per `(session_id, agent_type)` in `{config root}/pact-filler-state/<session_id>.json`
  (caps: 64 pairs, 32 sections): `tier = min(3, per-command count + boost)`, boost 1 once session total > 6.
  Tier 1 = fixed `_DENY_REASON`; tier 2 appends the count; tier 3 = `FILLER-LOCK` with `PACT-WAIT-OUTLET`
  guidance, role-branched (lead / separate-process teammate get the `pact_wait` arm command to run as one
  background task; in-process teammate SETs `metadata.intentional_wait`; Agent-tool subagent ends its turn;
  no-team frame gets no command).
- **Turn-end for lead frames only.** Every filler verdict is still a denial, but for a lead frame the hook can
  instead exit 0 with top-level `continue: false` + `stopReason` and
  `hookSpecificOutput.permissionDecision = "deny"` with the reason in `permissionDecisionReason`. Two cases:
  - **END-W (any tier, checked first):** `turn_scope.live_session_watcher(<config root>/pact-filler-state, session_id)`
    is true — a `pact_wait` watcher of THIS session currently holds its exclusive flock on
    `wait-<session>-<64hex>.lock` whose holder record names this session and whose `until` deadline is still
    ahead.
  - **END-R:** filler was already denied earlier in the same turn (`turn_denials ≥ 1`) AND the current turn's
    opener uuid (`turn_scope.turn_opener(tail)`, newest user-type line that is not meta/sidechain/compact/tool
    result) is non-None AND the team resolves.
  - Teammate frames never read transcript or lock files. Errors on this path → plain deny, not allow.

### C. `pact_wait` watches, session-end reaper, holder-wait tolerance

- `pact_wait.py`: lock file moved to `{config root}/pact-filler-state/` and named `wait-<session>-<digest>.lock`
  when `_launch_session()` (env `CLAUDE_CODE_SESSION_ID`, must fullmatch `[A-Za-z0-9_-]{1,64}`) else
  `wait-<digest>.lock`. The holder record written at the start of the lock file gains a `"session"` field
  alongside pid/UTC. The lock is unlinked on exit **while still held** (`ExitStack` LIFO; replaced-name guard
  retries up to 5 times at 0.05 s then raises `AlreadyLocked`). New SIGTERM handler (`SystemExit(128+signum)`)
  so ExitStack removes locks.
- `session_end.py`: reads lock records (≤256 bytes, O_NOFOLLOW, regular file only) and reaps stale lock files
  in the filler-state dir when unheld and the recorded `until` has passed (or age fallback one day old).
- `wait_target.py`: `_HOLDER_WAIT_CODE` tolerates `OSError` around `flock` so an already-removed lock file
  means the holder exited → exit 0; `_WATCHER_LOCK_NAME` now allows the optional `session-` prefix:
  `wait-(?:[A-Za-z0-9_-]{1,64}-)?[0-9a-f]{64}\.lock`.

### D. Compaction-summary settle on Glob/Grep; session_init advice (v4.9.6)

- `bootstrap_gate.py`: `_SUMMARY_READ_TOOLS = {Read, Glob, Grep, Bash}`; a Glob/Grep whose search root
  (realpath-compared against `{config_dir}/pact-sessions`) is that directory, inside it, or above it settles
  staged compaction summaries — whatever its pattern/glob. A Grep of one existing file other than the summary
  does not settle (`_grep_may_read_summary`); unresolvable roots count as "may hold".
- `session_init.py`: extra-context hint now tells the agent to probe with `Glob path=<session dir> pattern=./compact-summary.txt`
  before `Read`.
- `compaction_owner.py`: docstring only.

### E. Documentation and artifact behavior changes

- **#1761 "Probing for Files That May Not Exist."** New guidance in `skills/pact-agent-teams/SKILL.md` and
  `pact-orchestrator.md`, adopted in `pact-secretary.md` (compact-summary Session check / Root check, run ONCE),
  `pact-auditor.md` / `pact-audit.md` (decision-log presence), `pact-handoff-harvest/SKILL.md` (ledger
  existence via Glob, header count via Grep instead of `grep -c`, orphan scan via Glob).
- **#1765 `{config_dir}` resolution.** Upstream replaced "read it off an absolute path the platform injected —
  your plugin root is `{config_dir}/plugins/…`" with "Read it with one `Bash` call,
  `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"`" across `pact-orchestrator.md`, `pact-completion-authority.md`,
  `pact-protocols.md`, `pact-scope-contract.md`, `pact-scope-phases.md`, `pact-state-recovery.md`,
  `reference/unattended-runs.md`, `pact-memory/SKILL.md`, `pact-testing-strategies/SKILL.md`,
  `pact-handoff-harvest/SKILL.md`. It also tells the secretary to `Glob`/`Read` the root fallback
  `{config_dir}/pact-sessions/compact-summary.txt`, and adds a quoting rule for the `memory_reachability.py`
  path (wrap in single quotes, each `'` as `'\''`).
- **Journal / recovery docs.** `agent_handoff` producer column now reads "agent_handoff_emitter hook;
  task_lifecycle_gate hook (lead-side emit)" (`pact-protocols.md`, `pact-state-recovery.md`).
- **Hook Failure Log docs.** `pact-protocols.md` / `pact-state-recovery.md` renamed section to "Hook Failure
  Log" describing `{config_dir}/pact-sessions/_session_init_failures.log` as a 100-entry JSONL ring buffer, and
  warn that a missing `handoff_emit_deferred` entry does not prove a row was not lost.
- **Orchestrator persona.** Adds the filler rule ("A call that only prints or echoes fixed text is a filler
  call too. After a denied filler call, make no further filler call…") and the new Probing section to the
  `# PACT Orchestrator` body; `TaskUpdate` metadata reminder command switched to `{config_dir}`.
- **`pact-agent-teams` index-upkeep** command quoting change; harvest skill's session-ledger/orphan text
  updated to Glob/Grep wording.
- Minor: `teammate_idle.py`, `compaction_owner.py`, `pact_context.py` docstrings; `hook_infra_classifier.py`
  metadata (wait_filler_gate is an L3 live-probe hook; new modules `frame_role`, `failure_log` listed with
  their transitive edges); `HOOK_STDIN_DISCRIMINATORS.md`.

## 3. DSH impact assessment

DSH facts used below (all read on `absorb-upstream-v4-9-9`):
- `adapters/dsh/lib/tools.js:36-42` maps `team_task_update` and `pact_task_metadata` → canonical `TaskUpdate`.
  `normalizeTaskArguments` adds `taskId` and `status` from `action` (`complete → completed`) for
  `team_task_update`, and `{task_id, metadata, replace, taskId}` with NO `status` for `pact_task_metadata`.
- `normalizeToolResult` deliberately does NOT project `TaskUpdate` (it returns `{value: flat TaskView}`), so
  `task_lifecycle_gate` falls back to reading the mirrored task file on disk.
- `adapters/dsh/index.js:842-863` `mirrorToolTaskResult` runs before the PostToolUse `ask()`; it resolves
  `root = subagents.rootOf(agent) ?? agent`, writes the mirror via `tasks.claimCompletion`, then calls
  `dispatchTaskCompleted({task: claim.task, session: root.session, actorName: claim.task.owner})`.
- `lib/events.js`: `actorOf` gives lead frames `type: 'pact-orchestrator'`, teammate frames
  `type: sanitizeId(name)` (e.g. `prep-upstream`); `sessionOf` only includes `transcript_path` when
  `extra.transcript_path` is truthy and **no caller in `adapters/dsh` passes it** (only `lib/events.js:152`
  mentions it).
- `lib/team.js:131-148` `ensureTeam` writes `{CLAUDE_CONFIG_DIR}/teams/<team>/config.json` with
  `leadSessionId: String(sessionId ?? '')`; ids are `sessionIdOf(agent)` = `sanitizeId(stripSessionPrefix(id))`.
- `python/src/pact_harness/runtime/env.py:61-68` sets hook `CLAUDE_CONFIG_DIR = state_root` and
  `CLAUDE_CODE_SESSION_ID = session_id` when supplied.
- `python/src/pact_harness/runtime/decode.py:536-548` already decodes top-level `continue: false` + `stopReason`
  into a `turn_stop` directive (independent of any permissionDecision); `adapters/dsh/lib/decisions.js:496-544`
  and `index.js:2661,3137` consume it.

### Impact register

| ID | Delta | DSH impact (predicted unless witnessed) | Confidence / needed evidence |
|---|---|---|---|
| **D-01** | Emitter step-aside + lead-side emit (#1763) | **Highest risk — teammate self-completed tasks can lose their `agent_handoff` journal row.** DSH's `TaskCompleted` frame is synthesized with the ROOT/lead session (`session = root.session`) while its `actor.type` is the task owner's name. For an owned task completed by a DSH teammate (DSH spawn prompts explicitly tell teammates to complete their task — this very task did), the emitter sees `agent_type="prep-upstream"` (non-blank, non-lead) + `is_canonical_journal_frame == True` (session == mirrored `leadSessionId`) → steps aside, writes nothing. The teammate's own `PostToolUse TaskUpdate` frame carries the child agent session, so `is_canonical_journal_frame` is false there → `task_lifecycle_gate`'s lead-side emit does not run either. Result: before v4.9.5 the emitter wrote the row; under v4.9.9 no hook writes it. | Static source chain is complete for the predicate; needs a fresh witness (teammate self-completes an owned task with `metadata.handoff` → journal has an `agent_handoff` row?). If a DSH subagent shares the root session id this changes; verify session id seen by child hooks. |
| **D-02** | G-50 retry becomes ineffective | `lib/handoff.js::dispatchVerified` retries once when the first emit did not land and context later persists. Under v4.9.9 a re-dispatched `TaskCompleted` for an owned task has the same canonical frame → step-aside again → still no row; the bridge will log `agent_handoff still unverified after one retry` (`retry-suppressed`). The upstream comment expects recovery by "re-writing metadata.handoff once the context exists", i.e. the lead-side backstop (#956) — which requires a canonical LEAD frame, not the bridge's synthesized frame. | Follows from D-01; witness = context unpersisted at completion, then retry; expect warning + missing row. |
| **D-03** | Lead-completed task lead-side emit | When the LEAD calls `team_task_update(action=complete)`: PostToolUse canonical `TaskUpdate` with `status=completed` from a `pact-orchestrator` frame → `is_canonical_journal_frame` true via `is_lead` → gate emits from the mirrored task (disk fallback works because `TaskUpdate` is unprojected). `pact_task_metadata` handoff writes after completion hit the #956 backstop (`tool_input.metadata.handoff` with canonical lead frame). Dedup is content-keyed so a replayed `TaskCompleted` adds no duplicate. | Predicted working; witness should assert exactly ONE row and `source` = task_lifecycle_gate. Watch ordering: `mirrorToolTaskResult` dispatches `TaskCompleted` concurrently with the later PostToolUse `ask`; verify `dispatchVerified`'s poll window (1 s) is not outrun by the gate, else a spurious "unverified after one retry" warning. |
| **D-04** | `continue:false` turn-end on lead PreToolUse Bash | DSH runtime already translates top-level `continue:false` + `stopReason` into `turn_stop`; decision pipeline already carries that directive kind for PreToolUse. Exit 0 JSON that ALSO carries `hookSpecificOutput.permissionDecision:"deny"` must both deny the filler call and end the lead turn with `turnStopGuidance`. | Supported by `decode.py:536-548`, `decisions.js`, `index.js:2661/3137`, existing `turn_stop` tests. Needs one live witness with real `wait_filler_gate` output. |
| **D-05** | END-R (repeated filler in one turn) | **INERT on DSH.** `turn_scope.transcript_tail(frame)` returns None when `transcript_path` is absent; `turn_opener(None) → None`; END-R requires a non-None opener → never fires on DSH lead frames. The DSH bridge never supplies `transcript_path` (`events.js:152` is the only mention and no caller passes it). Even if it were threaded from a DSH transcript path, `_opens_turn` expects Claude-format JSONL (`type:"user"`, `uuid`, `isMeta`…). So the only turn-end DSH can get from the vendor gate is END-W. | Direct source reading; witness: second filler after a first denial on DSH → expect plain deny, no `continue:false`. Parity would need an adapter-side transcript projection or a documented DIFFERENT_ACTIONABLE. Note `acceptance_stall_gate` already shares the transcript dependence. |
| **D-06** | END-W (watcher lock held for this session) | Plausibly works: hook env `CLAUDE_CONFIG_DIR = state_root` so `_filler_state_root()` = `{state_root}/pact-filler-state`, the same dir `pact_wait` writes its session-prefixed lock into. Requires the env `CLAUDE_CODE_SESSION_ID` given to `pact_wait` to equal the lead frame's `session.id` used by the gate, and requires DSH's background launch (from the tier-3 arm command) to keep the watcher subprocess alive holding the flock with `until` in the future. If the bridge passes a raw `session-…` id, `_launch_session`'s `[A-Za-z0-9_-]{1,64}` fullmatch rejects it and the lock falls back to `wait-<digest>.lock`, which `live_session_watcher`'s regex `wait-<session>-<64hex>.lock` never opens → END-W silently never fires. | Needs witness: arm `pact_wait` via the gate's command in DSH, then issue a filler Bash as lead; expect exit-0 `continue:false`. Also inspect the actual lock filename + holder record in DSH state root. |
| **D-07** | Inert no-op denial for every role | New denials hit DSH teammates too (bare `:`, `true`, literal `echo`/`printf`, constant `python3` heredoc, `sleep`) in any PACT session; DSH gates already emit exit-2 hookSpecificOutput deny + reason as plain denials, so rendering should be unchanged. `_may_have_pact_team` / team resolution reads the DSH state root context (already mirrored). DSH's own filler rules in `pact-orchestrator` notes are now upstream too. | Witness: teammate `Bash("echo ok")` / `Bash("true")` → deny with refilled reason; no transcript access needed. |
| **D-08** | New state files under `{config root}/pact-filler-state/` | DSH hooks write `<session>.json` (gate state) and `wait-<session>-<digest>.lock` (pact_wait) under `{state_root}/pact-filler-state/`; `session_end.py` gains a reader/reaper for these locks. DSH state-root path/permission hardening tests (worker_identity / ownership) and the stale-artifact inventory may need to accept this new subdirectory; TTL cleanup must not trip DSH's owned-path checks. | Static; witness = state root listing after a filler deny + a watcher. Also check `session_end` runs under DSH's `CLAUDE_CONFIG_DIR`. |
| **D-09** | `{config_dir}` docs now say resolve via `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` | Direct conflict with DSH's compiled-playbook platform note ("read it off an injected absolute path — your plugin root is `{config_dir}/plugins/…`"; "never assume `~/.claude`"). In a DSH agent shell, `$CLAUDE_CONFIG_DIR` may be unset or point at `~/.claude`, while hooks/state live at the DSH state root — a DSH agent following the new upstream prose could read the wrong root. Playbook rebuild must keep the DSH host note authoritative and the substituted `{config_dir}` as the DSH state root. | Docs only; verify compiled playbooks do not surface the raw `$CLAUDE_CONFIG_DIR` shell recipe as the primary instruction. |
| **D-10** | #1761 Glob/Grep probing prose | DSH has native `glob`/`grep` tools with `pattern`/`path`, so the convention maps, but all rewritten skill/command bodies must be recompiled into the DSH playbook/skills; verify DSH `glob` accepts dot-prefixed patterns (`./docs/decision-logs/...`, `./compact-summary.txt`, `./{project}/*/session-journal.jsonl`) and DSH `grep` header-count semantics match the new "Grep header count" wording in `pact-handoff-harvest`. | Docs + tool behavior; witness one `glob` with `./` pattern on DSH. |
| **D-11** | bootstrap_gate settles summaries on Glob/Grep | Affects DSH only when a Glob/Grep search root is `{state_root}/pact-sessions`, inside it, or above it (e.g. searching the state root). Routine worktree searches never settle. No DSH change expected; note DSH `glob` without `path` defaults to cwd (worktree) so it does not trip. | Low risk; docstring-level. |
| **D-12** | hook_infra_classifier / inventory drift | `wait_filler_gate` joins the L3 live-probe hooks list; new shared modules `frame_role`, `failure_log` with transitive edges are declared. Any DSH-side copy of hook classifications, module inventory, or counts (doctor/catalog tests) must be refreshed. | Mechanical; run parity catalog/doctor checks after vendor sync. |
| **D-13** | Deferred-emit stderr line visible in DSH? | The emitter now writes `PACT handoff emit deferred: …` to stderr on a non-lead frame without session context (old code was silent). DSH worker captures hook stderr; confirm whether that line becomes a hook-warning surface shown to the agent or stays in logs. If surfaced, a teammate completing before context exists sees a new warning (arguably desirable). | Low risk; witness stderr routing. |
| **D-14** | Emitter fallback owner from `teammate_name` | DSH `task.completed` frames carry `teammate_name = owner`; where emitter still writes (non-canonical frames, e.g. if session ids differ) the owner fallback path is unchanged in spirit but now goes through `journal_task_id`. No DSH code reads these ids; journal task_id format unchanged (`str(id)` sanitised). | Informational. |

| **D-15** | Playbook compile + `_PLATFORM_NOTES["dsh"]` staleness | Compiled the new tree for DSH in a temp dir (`pact playbook build --platform dsh --plugin-root <tmp>/pact-plugin --out <tmp>`): exit 0, `warnings: []`, counts unchanged (13 commands, 13 personas, 22 protocols, 3 references, 21 skills). But the compiled bodies now carry the new `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` recipe in 6 entries (`pact-bootstrap`, `pact-orchestrate`, `pact-refresh`, `pact-wrap-up`, `pact-orchestrator`, `pact-secretary`) and leave the literal `{config_dir}` placeholder in those same entries (5/3/3/6/7/4 occurrences; `platform_notes` contains no mention of `{config_dir}`). The existing DSH note `Team contract (PACT v4.9.5)` already says the bridge exports the state root as `CLAUDE_CONFIG_DIR` only when unset and "never assume the shell's `CLAUDE_CONFIG_DIR` equals it" — upstream #1765 pushes the opposite shell recipe. Also the compiler's "Every path below is absolute" bullet is now inaccurate for `{config_dir}`. | Must amend `_PLATFORM_NOTES["dsh"]`: state that `{config_dir}` is the bridge's active state root, not `$CLAUDE_CONFIG_DIR` from a lead/seconded shell; keep the injected-path rule; consider bumping the `(PACT v4.9.5)` note labels. Docs/compile only — no hook behavior. |
| **D-16** | DSH binding contract in `docs/platforms/dsh.md` | Lines ~176-226 state as the tested contract: "the completion appends one `agent_handoff` event to the lead's journal", "A handoff stored after the task already completed still dispatches, and a revised handoff dispatches again", and "the revised-handoff rule lets a teammate produce repeated `agent_handoff` rows for one completed task." Under v4.9.9 the only row-writing path for teammate-self-completed tasks is predicted dead (D-01), and the emitter's canonical-frame step-aside + upstream content-keyed marker/unclaim semantics must be re-measured for DSH's revised-handoff behavior. | Binding-contract drift: after the vendor bump these claims need re-witnessing and likely correction (or adapter remediation restoring them). Not merely docs — this is the acceptance statement for the regression. |

### 3.1 Upstream classification prediction (`tools/sync-upstream.sh` + `upstream diff`)

Static prediction, measured WITHOUT mutating the pin by running `pact upstream inspect` on a temp checkout of
`c56c722b` and `upstream diff` against the committed surface manifest (also ran `upstream verify` on both old
and new trees: both `errors: []`, new-tree facts `artifacts 13/14/22/3/21`, `env_reads 14`, `events 13`,
`modules 29`, `registrations 35`, tool sets incl. `_BLOCKED_TOOLS 4`, `_COUNTED_TOOL_NAMES 19`,
`_DEGRADED_ASK_TOOLS 2`).

- **Result: `level = "L2"`, `automatic = false`, 41 differences.** No L3/L4.
  - L2 `module-changed` × 14: `hooks/agent_handoff_emitter.py`, `hooks/bootstrap_gate.py`, `hooks/pact_wait.py`, `hooks/session_end.py`, `hooks/session_init.py`, `hooks/teammate_idle.py`, `hooks/task_lifecycle_gate.py`, `hooks/wait_filler_gate.py`, `hooks/shared/agent_handoff_marker.py`, `hooks/shared/compaction_owner.py`, `hooks/shared/failure_log.py`, `hooks/shared/hook_infra_classifier.py`, `hooks/shared/pact_context.py`, `hooks/shared/wait_target.py`.
  - L2 `module-added` × 2: `hooks/shared/frame_role.py`, `hooks/shared/turn_scope.py`. Facts: modules 91 → 93.
  - L1 `artifact-changed` × 25: the 3 personas, 10 commands, 7 protocols, 1 reference, 4 skills (incl. its test file) listed in §1.1.
  - Unchanged: hook registrations 35, `hooks.json` (no matcher/event/env/tool-set/decision-token add or remove), artifact counts 73.
- **`sync-upstream.sh` consequence:** `case "$LEVEL" in L0|L1|L2) ;; *) STATUS=3` keeps status 0 only if `upstream verify`, `conformance`, the corpus replay (`harness/corpus/pact-4.9.5.json`), and the post-pin L0 self-check all stay green. `automatic=false` means the sync still completes (exit 0 allowed for L2) but downstream treats it as a work item, not a version-string bump. Exit codes: 2 for script preconditions/usage, 3 for diff outside L0-L2 or any failed verify/conformance/corpus/post-check. **Untested at runtime here**: whether `conformance` (all 35 registrations decoded against the new tree) and `corpus replay` stay green is for the CODE-phase sync run to witness; a failure there sets STATUS=3 and adds a decoder-compat item.
- The manifest `pact` block is rewritten from the pin after the analyzer; the first inspect still reports the old pin version, hence the script's G-53 re-inspect.

### 3.2 Prioritized, actionable amendment list (file → change → why)

| Priority | File / area | Change | Why |
|---|---|---|---|
| P0 | `adapters/dsh/index.js` (`dispatchTaskCompleted` / `mirrorToolTaskResult` callers) and/or `lib/handoff.js` | Ensure a DSH teammate self-completion produces exactly one `agent_handoff` row under v4.9.9 — e.g. present the synthesized `TaskCompleted` frame so the emitter does not step aside, or drive the lead-side emit/backstop from the bridge with a canonical lead frame; keep `dispatchVerified` truthful. | D-01/D-02/D-16 (register expected row now missing; G-50 retry dead). |
| P0 | tests for handoff emit (`adapters/dsh/test/*handoff*`, turn/event tests) | Add witnesses: teammate self-complete (row exists, one row, `agent` = owner, `task_subject`); lead-complete via `team_task_update(action=complete)`; handoff stored before completion; handoff revised after completion; no-context deferral stderr line; duplicate re-dispatch dedup. | D-01..D-03, D-13, D-16. |
| P1 | `adapters/dsh/lib/events.js` / transcript projection (or declared parity waiver + docs/platforms/dsh.md entry) | Either supply a real transcript path/format `turn_scope.transcript_tail/turn_opener` can parse on DSH lead frames, or document END-R as inert (`DIFFERENT_ACTIONABLE` / declared limit) while keeping END-W. | D-05. Without it the "repeated filler ends the lead's turn" half of v4.9.6 never fires on DSH. |
| P1 | runtime witness for `pact_wait` + `wait_filler_gate` END-W | Probe: lead exercises filler in a PACT session → tier-1 deny; arm gate-suggested watcher as one DSH background task → check `{state_root}/pact-filler-state/wait-<session_id>-<64hex>.lock` holder record `{session, until, pid}`; issue filler → expect exit-0 `continue:false` + `stopReason` + `permissionDecision:"deny"`, bridge applies `turn_stop`. Verify session id is stripped form accepted by `_launch_session` regex. | D-04/D-06/D-08; if `CLAUDE_CODE_SESSION_ID` carries `session-` prefix or is unset in watcher env, fallback lock name makes END-W silently dead. |
| P1 | `python/src/pact_harness/playbook/compile.py` `_PLATFORM_NOTES["dsh"]` | Add a bullet for `{config_dir}`: on DSH it is the bridge's active state root (already described in the Team contract bullet), upstream's `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` recipe is not authoritative here and a DSH agent shell may differ; fix "Every path below is absolute" for unresolved placeholders. Rebuild/emit pinned playbook (platform notes/version label `(PACT v4.9.5)` → current). | D-09/D-15; compiled new-tree playbook confirmed literal `{config_dir}` and echo recipe in 6 bodies, zero warnings. |
| P2 | `docs/platforms/dsh.md` (task-mirror/handoff contract paragraphs ~176-226) and any pinned prose tests | Re-verify and update the claims about completion appending one row, post-completion handoff dispatch, revised-handoff repeated rows, and attribution to match observed v4.9.9 behavior. | D-16 binding-contract drift; docs truth tests likely pin phrases from this section. |
| P2 | DSH recompile of skills/commands/personas | Regenerate playbook artifacts from `c56c722b` so `pact-agent-teams` "Probing for Files That May Not Exist", orchestrator filler rule, secretary compact-summary Glob procedure, harvest Grep/Glob ledger wording, and the "Hook Failure Log"/journal-producer doc updates reach DSH agents. Verify DSH `glob` accepts `./`-prefixed patterns and `grep` counts match the harvest header rule. | D-10; prose behavior changes #1761/#1763/#1765. |
| P2 | Conformance/corpus/doctor/catalog expectations | Run `pact upstream verify`, `conformance`, corpus replay after sync; refresh any DSH-side hook inventory copies (new L3 live-probe hook class membership; `frame_role`/`failure_log` modules). | D-12 and §3.1 exit-code criteria. |
| P3 | State-root permission/hygiene tests | Accept/clean `{state_root}/pact-filler-state/` (`<session>.json`, `wait-*.lock`) in ownership/mode tests and TTL reaper checks. | D-08. |

Explicitly NOT affected by v4.9.5→v4.9.9: `hooks.json` registrations/matchers/events/timeouts; Python contract schema,
directive vocabulary and decoder (`continue:false`/`stopReason` already decoded); adapter tool-name/argument
normalisation (`team_task_update`, `pact_task_metadata` already mapped); `CLAUDE_CONFIG_DIR` hook env injection;
compaction session-end anchors; memory/harvest storage formats; the DSH team mirror format. `teammate_idle.py`,
`compaction_owner.py`, `pact_context.py` changes are docstring-only; `agent_handoff_marker.py`, `wait_target.py`,
`failure_log.py`, `session_init.py`, `session_end.py` are additive/behavioral inside hooks the bridge already calls.

### 3.3 Likely failing tests / pinned expectations to check first

- Any DSH test asserting a journal `agent_handoff` row after a teammate's own `team_task_update(action=complete)`
  (the docs/platforms/dsh.md contract chain, `lib/handoff.js` dispatchVerified tests, event-coverage tests).
- Tests that pin the exact `platform_notes["dsh"]` bullets or version labels `(PACT v4.9.5)`, or that assert the
  old config-dir wording "Read it off an absolute path".
- Compile/catalog tests counting hook modules or `L3_LIVE_PROBE_HOOKS`; hook inventory parity snapshots.
- Any test pinning upstream prose that #1761/#1763/#1765 rewrote ("grep -c", "Malformed-Stdin Failure Log",
  journal-producer table, "Never test for either file with ls…" wording).
- State-root hygiene tests enumerating allowed subdirectories under the state root (new `pact-filler-state`).

### 3.4 Root-cause summary for the orchestrating lead

- Everything in #1762/#1765/#1761 is vendor Python/docs and DSH's bridge already speaks the needed wire
  shapes (canonical `TaskUpdate`, `continue:false` → `turn_stop`, `CLAUDE_CONFIG_DIR`); the two real gaps are
  (a) **no transcript_path → END-R dead** (D-05), and (b) the **handoff emit ownership shift (#1763)** where
  DSH's synthesized canonical `TaskCompleted` frame makes the vendor emitter step aside while DSH's
  teammate-completed tasks have no lead-side emit → missing `agent_handoff` rows and a neutered G-50 retry
  (D-01/D-02).
- Design choice for D-01/D-02 belongs to CODE/ARCHITECT, not this note. Candidate directions to evaluate:
  (i) bridge presents teammate self-completions as non-canonical to the emitter (e.g. actor type not treated as
  the canonical owner frame) or preserves the pre-4.9.8 emitter behavior for DSH-synthesized frames;
  (ii) the bridge emits/writes the row itself via a lead-side canonical frame for the completing `TaskUpdate`;
  (iii) DSH routes task completion through the lead only. Whichever is chosen, tests must cover
  teammate-self-complete, lead-complete, and metadata-backstop paths and assert exactly one row.
- Residual unknowns to probe at runtime: actual `session.id` observed by DSH child-hook frames vs root; whether
  `CLAUDE_CODE_SESSION_ID` reaches `pact_wait` un-prefixed; whether a backgrounded `pact_wait` in DSH keeps its
  flock for the turn; whether hook stderr is surfaced.

## 4. Evidence index

- Upstream repo: `/Users/mj/Sites/pact-harness/vendor/pact-plugin` — tags `v4.9.5`, `v4.9.8`, `v4.9.9`; commit
  `c56c722b`; `git diff v4.9.5 c56c722b -- pact-plugin`.
- Post-change sources read: `hooks/{agent_handoff_emitter,task_lifecycle_gate,wait_filler_gate,pact_wait,session_end,bootstrap_gate,session_init}.py`,
  `hooks/shared/{frame_role,turn_scope,agent_handoff_marker,failure_log,pact_context,wait_target}.py`, `hooks.json`.
- DSH bridge: `adapters/dsh/lib/tools.js:36-42` & `normalizeToolResult` (TaskUpdate not projected),
  `adapters/dsh/lib/events.js:29-35,120-171,172-226` (`sessionIdOf`, `actorOf`, `sessionOf`, `toolEvent`),
  `adapters/dsh/index.js:842-863` (`mirrorToolTaskResult`), `index.js:798-812,2498-2518`,
  `adapters/dsh/lib/team.js:105-148`, `adapters/dsh/lib/decisions.js:496-544`,
  `adapters/dsh/lib/handoff.js` (`dispatchVerified`, retry-once), `python/src/pact_harness/runtime/env.py:46-72`,
  `python/src/pact_harness/runtime/decode.py:536-548`.
- Not verified here: no hooks were executed, no test suites were run, DSH runtime was not started; all
  runtime outcomes in §3 are labelled predictions for the witness phase.
