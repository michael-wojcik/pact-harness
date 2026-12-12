## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## Agent Stall Detection

**Stalled indicators** (Agent Teams model):
- TeammateIdle event received but no completion message or blocker was sent via `pact_message_send`
- Task status in `pact_task_list` shows `in_progress` but no `pact_message_send` activity from the teammate
- Teammate process terminated without sending a completion message or blocker via `pact_message_send`

Detection is event-driven: check at signal monitoring points (after dispatch, on TeammateIdle events, on `pact_message_send` receipt). If a teammate goes idle without sending a completion message or blocker, treat as
stalled immediately — UNLESS the idle crosses a directive you just sent in
either order (a tick whose timestamp predates your send is a straggler from
prior-turn state; a tick that postdates it may simply not have been acted on
yet), or the task carries a live `intentional_wait`: those idles are
delivery-ordering artifacts, not stalls. Discriminate by direction in
[pact-completion-authority.md](pact-completion-authority.md#crossed-wake-idles-discriminate-by-timestamp-direction)
— a predating tick takes no action, a postdating tick gets the
one-redundant-confirm rule — and escalate to stall diagnosis only on
task-file-mtime plus sustained-silence evidence.

**Relationship to agent state model**: Stall detection is the binary endpoint (active vs. stalled). For finer-grained mid-execution assessment (converging/exploring/stuck), see the agent state model in [pact-variety.md](pact-variety.md#agent-state-model). An agent assessed as "stuck" via progress signals may stall if not intervened upon.

### Recovery Protocol

1. Check the teammate's `pact_task_list` status and any partial task metadata or `pact_message_send` output for context on what happened
2. Mark the stalled agent task as `completed` with `metadata={"stalled": true, "reason": "{what happened}"}`
3. Assess: Is the work partially done? Can it be continued from where it stopped?
4. Create a new agent task and spawn a new teammate to retry or continue the work, passing any partial output as context
5. If stall persists after 1 retry, emit an **ALERT** algedonic signal (META-BLOCK category)

### Prevention

Include in agent prompts: "If you encounter an error that prevents completion, send a message via `pact_message_send` describing what you completed and store a partial HANDOFF in task metadata rather than silently failing."

### Non-Happy-Path Task Termination

When an agent cannot complete normally (stall, failure, or unresolvable blocker), mark its task as `completed` with descriptive metadata:

Metadata: `{"stalled": true, "reason": "..."}` | `{"failed": true, "reason": "..."}` | `{"blocked": true, "blocker_task": "..."}`

**Convention**: All non-happy-path terminations use `completed` with metadata — no `failed` status exists. This preserves the `pending → in_progress → completed` lifecycle.

---
