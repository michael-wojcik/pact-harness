## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## State Recovery Protocol

> **Purpose**: Define how PACT reconstructs workflow state after context compaction,
> session resume, or crash recovery. The session journal is the primary durable store;
> other sources serve as fallbacks.

### Recovery Hierarchy

From most to least durable:

| Source | Location | Survives | Use For |
|--------|----------|----------|---------|
| **Session journal** | `{session_dir}/session-journal.jsonl` | Compaction, task GC, team teardown, crashes | HANDOFFs, phase progress, variety scores, commits, pause state |
| **Task system** | `pact_task_list` / `pact_task_get` | Compaction (summaries only) | Status, blocking, assignment. Task *files* (metadata) may be GC'd |
| **pact-memory** | Path resolved by the pact-memory CLI | Permanently | Cross-session knowledge (not workflow state) |

<!-- PACT_STORE_BAR_BEGIN -->
**STORE ACCESS.** A memory operation (save, search, get, list, update or
delete a record) goes through the pact-memory CLI. YOU DO NOT SELECT A
STORE. Do not name a store by `--db-path`, by an environment variable, or by
one more route somebody adds later. Let the CLI resolve it. A store you
select is not the store the memory of the team lives in, so a save there is
lost rather than shared. The one exception is a `project-id rekey` command
the CLI prints for you: if you are told to run it, run it exactly as printed, its
`--db-path` included. STORE INSPECTION is different: a row count, a column
audit, or a schema check on the file. To inspect, do not run a CLI verb, do
not import a module below `skills/pact-memory/scripts/`, and do not open the
store read-write. The one CLI verb outside this rule is `project-id show`:
it creates and changes no store. In ONE command, against ONE resolved path,
check that `memory.db-wal` and `memory.db-shm` are both absent by their full
names, then open with `mode=ro` and `immutable=1`. Without `immutable=1` the
open fails. If a sidecar is present, stop and report. The read does not load
the vector extension, so it cannot answer a question about `vec_memories`.
Stop and report rather than take a barred route.
<!-- PACT_STORE_BAR_END -->
The `pact-memory` skill carries the full rule.

### Recovery Triggers

| Trigger | What Runs | Entry Point |
|---------|-----------|-------------|
| **Session start** | Restore previous session context + detect paused or refreshed work | `session_init.py` → `restore_last_session()`, `check_resume_state()` |
| **Post-compaction** | Orchestrator rebuilds current session state | The orchestrator persona's State Recovery steps + Re-reading Cut Workflow Commands (below) |
| **Manual** | User or orchestrator reads journal directly | CLI: `python3 session_journal.py read --session-dir {session_dir}` |

> **Read output format**: the `read` subcommand prints a SINGLE JSON array — parse with `events = json.loads(output)` and iterate the list; never parse line-by-line, and never pipe through `2>/dev/null` / `|| echo` / `head` (they mask a parse crash as emptiness, which can be misread as genuine absence).

### Journal Event Types

Events are JSONL entries with common fields `v` (schema version), `type`, and `ts` (UTC).

| Type | Written By | Fields | Recovery Use |
|------|-----------|--------|--------------|
| `session_start` | session_init hook (lead sessions); bootstrap_prompt_gate hook (once, for a lead the session_init hook did not record, at the first prompt whose recording completes. A recording whose CLAUDE.md block rewrite fails in a way that may clear is retried on later prompts, and the third such failure records the lead anyway; a failed `session_start` append is retried quietly on later prompts) | `team`, `session_id`, `project_dir`, `worktree`, `source`; optional: `prev_session_dir` (the session this one follows, when it is another session) | Session boundary marker; `source` names the start that wrote it: `startup` (new session, or a start that reported no source), `resume` (resumed session), `compact` (after compaction), `clear` (after `/clear`), `fork` (session forked from another session), `unknown` (a start that reported any other source), `prompt` (recorded at a prompt instead of at the start) |
| `team_realigned` | Session recovery after the active MCP board team changes | `from`, `to` | Select the earlier and current teams for `pact_task_list` / `pact_task_get` carry-across and harvest with their preserved actor bindings |
| `session_end` | session_end hook, wrap-up command | `warning` (optional, hook); `source`, `pr_state`, `pr_number`, `pr_source` (optional, wrap-up: `"wrap-up"`, one of `MERGED` / `OPEN` / `CLOSED` / `NONE` / `UNKNOWN`, the PR number as an int for the first three, and `cwd` when the current directory is that PR's worktree or `review` when the state came from the review record outside it) | Detect incomplete shutdowns. A wrap-up `session_end` with `pr_state` `MERGED` and a PR's `pr_number`, at or after the latest `review_dispatch` (at any time, when there is none), records that wrap-up closed that merged PR; one at or after a `session_paused` event for that PR also retires that paused claim |
| `session_paused` | pause command | `pr_number`, `pr_url`, `branch`, `worktree_path`, `consolidation_completed`, `team_name` | Resume paused PR work |
| `session_refreshed` | refresh command | `consolidation_completed`, `halt_active`; optional: `halt_task_ids`, `feature_task_id`, `feature_subject`, `team_name`, `next_phase`, `worktrees`, `pr_number` | Resume mid-workstream after context refresh |
| `session_refresh_consumed` | bootstrap command | `refresh_ts` | Retire a consumed refresh prompt (fire-once) |
| `session_consolidated` | wrap-up, pause commands | `pass`, `task_count`, `memories_saved` (all optional int) | Signal that Pass 2 memory consolidation ran this session — consumed by `check_unpaused_pr`: one at or after the latest `review_dispatch` silences the SessionEnd warning for an open PR or one whose state cannot be read, never for a merged one; with no `review_dispatch`, any consolidation silences it |
| `variety_assessed` | orchestrate, comPACT, rePACT commands (feature level); any dispatch path (per-dispatch mirror) | `task_id`, `variety`; optional: `scope` (= `dispatch` on per-dispatch mirrors) | Restore variety context |
| `phase_transition` | orchestrate, comPACT | `phase`, `status` (`started`/`completed`) | Determine current phase |
| `checkpoint` | orchestrate command | `phase` (+ workflow-specific snapshot) | Fast recovery point |
| `agent_dispatch` | orchestrate, comPACT | `agent`, `task_id`, `phase` | Track active agents |
| `agent_handoff` | agent_handoff_emitter hook | `agent`, `task_id`, `task_subject`, `handoff` (dict) | Completed work (GC-proof HANDOFF store) |
| `commit` | orchestrate, comPACT | `sha`, `message`, `phase` | Track committed work |
| `s2_state_seeded` | orchestrate command | `worktree`, `agents`, `boundaries` | Restore S2 coordination state |
| `review_dispatch` | peer-review command | `pr_number`, `pr_url`, `reviewers` | Track review phase |
| `review_finding` | peer-review command | `severity`, `finding`, `reviewer` | Aggregate review results |
| `remediation` | peer-review command | `cycle`, `items`, `fixer`, `task_id` (optional) | Track fix iterations |
| `pr_ready` | peer-review command | `pr_number`, `pr_url`, `commits` | Final review state |

### Recovery Steps

**Cross-session recovery** (session resume via `restore_last_session`):

1. Read previous session's journal via `prev_session_dir` extracted from CLAUDE.md (`- Session dir:` line, with fallback derivation from Resume line + project root)
2. Filter `agent_handoff` events, then group by `(agent, task_subject)` and keep the latest for each group → completed work summary (the family is multi-event, so one group can hold a superseded copy)
3. Filter `phase_transition` events → phase progress (completed, in-progress)
4. Check `session_end` events → warnings from previous shutdown
5. Truncate long decision summaries to 80 characters
6. Return formatted resume string for orchestrator context

**Paused state detection** (via `check_resume_state`):

1. Read `session_paused` event (most recent) from the previous session's journal, or from an earlier one when the sessions in between did nothing (at most three back)
2. TTL check: older than 14 days → return stale notice
3. PR validation: `gh pr view` → if MERGED/CLOSED → return informational
4. Return actionable resume prompt with PR number, branch, worktree path

**Refreshed state detection** (via `check_resume_state`):

1. Read `session_refreshed` event (most recent) from the session journal, or from an earlier session's when the sessions in between did nothing (at most three back)
2. Spent check: a `session_refresh_consumed` event whose `refresh_ts` equals the refresh event's `ts` (and whose own `ts` is at-or-after it) retires the claim — no prompt
3. TTL check: older than 48 hours → prefix a stale notice (informational downgrade only, never suppression)
4. Return mid-flight resume prompt: feature task, next phase, worktree paths, and a HALT cross-check against live signal tasks (the event can never suppress a live HALT)

**Post-compaction recovery** (orchestrator rebuilds mid-session):

1. Read session journal for current session → full event history survives
2. `pact_task_list` → task summaries (status, blocking, ownership)
3. `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` → full current metadata for each priority task; use the realigned active board `team` and the caller's protected actor binding
4. Journal snapshots are the fallback when the board task is unavailable or its metadata lacks the required value
5. If the journal's latest `team_realigned` event names a `from` store whose in-flight tasks you have not re-created, run the team-split recovery below from its step 3. Skip tasks already re-created: their description cites the old id.

**In-flight work detection** (via `check_resume_state`, on a new or resumed session when no paused or refreshed prompt surfaced):

1. Read the open workflow phases (a `phase_transition` started and not completed since the last `session_consolidated`) and the in-progress tasks in the previous session's MCP board team
2. Either present → return a prompt naming them; treat it as a resume

**Team-split recovery** (when session context or a board error says the active MCP team changed, is ambiguous, or is unavailable):

1. Stop all specialist dispatch. Resolve the candidate team names from session context and the latest `team_realigned` journal event; if the active team remains ambiguous, present the candidates to the user with `AskUserQuestion`.
2. For the chosen destination, call `pact_team_get` with `{project_dir, session_id, team, actor}`. Create only an initially absent team with `pact_team_create`, then restore each required specialist binding explicitly with `pact_member_add`; preserve all returned actor tokens.
3. Read the latest `team_realigned` event with `python3 "{plugin_root}/hooks/shared/session_journal.py" read --session-dir '{session_dir}' --type team_realigned`. Its `from` selects the earlier board team and its `to` selects the destination team.
4. Use `pact_task_list` on the earlier team with its preserved lead binding, then `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` for each in-flight task. Re-create missing tasks on the destination through `pact_task_create`, preserving their ids, owners, descriptions, metadata, and dependencies. Never read a task-store JSON file.
5. Re-link every teachback/work pair with lead-issued `pact_task_update(<teachback id>, addBlocks=[<work id>])` and `pact_task_update(<work id>, addBlockedBy=[<teachback id>])`. Complete all member and task recovery before any specialist dispatch.
6. At the next harvest, read the earlier team's HANDOFFs through `pact_task_get(...).task.metadata` before relinquishing its actor binding; use journal `agent_handoff` events as the fallback.

### Crash Recovery

The journal survives crashes because:
- **POSIX O_APPEND** guarantees atomic writes — partial writes don't corrupt earlier entries
- **JSONL format** — each line is self-contained; one malformed line doesn't affect others
- **Fail-open reads** — `read_events()` silently skips malformed lines
- **Session-scoped storage** — the journal lives in `{session_dir}/session-journal.jsonl`, outside MCP board team state, so member deactivation does not remove it

Resolve `{session_dir}` from managed Kimi session context or `pact_harvest.py resolve-session-dir`; do not derive it from a Claude config root.

The wrap-up command harvests journal events to pact-memory before session close. The session directory, journal included, is removed 30 days after the newest modification time of the directory or of an entry directly inside it, or 180 days after that time when the journal records a `session_paused` or `session_refreshed` event. A directory past its limit is kept while its journal holds an `agent_handoff` event recorded after its last `session_consolidated` event. The current session's directory is never removed.

### Re-reading Cut Workflow Commands

After a compaction, if a PACT workflow you started is still in progress in `pact_task_list`, and its re-attached copy is cut short or missing, read `{plugin_root}/commands/<name>.md` in full with `Read` before you continue it, where `Skill("pact-harness:<name>")` is that workflow. If `Read` reports a partial view, read the remaining pages. Do not invoke the workflow again: that starts it over. If the file shows `$ARGUMENTS` where the task it was started for belongs, take that task from its re-attached copy or from your compact summary.

### Malformed-Stdin Failure Log

Read task metadata through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`; do not use a legacy task-directory path.

---
