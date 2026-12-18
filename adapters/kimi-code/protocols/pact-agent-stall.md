## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## Agent Stall Detection

**Stalled indicators** (native serial Agent model):
- A fresh or resumed Agent parent result contains neither the required HANDOFF nor a blocker, and `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` has no new submission.
- `pact_task_list` shows `in_progress`, while the task's board `update_sequence` is unchanged across two meaningful parent-result boundaries.
- A same-id resume probe returns without draining its directive or advancing the board, or the native Agent call fails and the recovery procedure has exhausted its retry.

Detection is parent-driven. After every fresh Agent result, drain and acknowledge board messages, then read the exact task metadata and board `update_sequence`. For an unresolved wait, write the resolving metadata or status, send its durable message, and call `Agent(description=..., prompt=..., resume=<persisted-agent-id>)`; consume that parent result before diagnosing a stall. A board message alone is never a wake or evidence that the teammate acted. Do not use idle events, process modes, task files, or file timestamps as lifecycle signals.

**Relationship to agent state model**: Stall detection is the binary endpoint (active vs. stalled). For finer-grained mid-execution assessment (converging/exploring/stuck), see the agent state model in [pact-variety.md](pact-variety.md#agent-state-model). An agent assessed as "stuck" via progress signals may stall if not intervened upon.

### Recovery Protocol

1. Read the teammate's status and exact metadata through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`; drain and acknowledge any partial `pact_message_send` output.
2. Compare board `update_sequence` with the previous parent-result boundary. If it changed, evaluate the new result instead of declaring a stall.
3. For an unchanged board, send one diagnostic message and explicitly resume the persisted agent id. Consume the parent result and repeat the exact board read once.
4. If the work remains stalled, the lead marks the task `completed` with `metadata={"stalled": true, "reason": "{what happened}"}`.
5. Assess partial work and create a new task for a fresh Agent retry, passing the verified partial output as context. After one failed retry, emit an **ALERT** algedonic signal (META-BLOCK category).

### Prevention

Include in agent prompts: "If you encounter an error that prevents completion, send a message via `pact_message_send` describing what you completed and store a partial HANDOFF in task metadata rather than silently failing."

### Non-Happy-Path Task Termination

When an agent cannot complete normally (stall, failure, or unresolvable blocker), the lead marks its task `completed` with descriptive metadata:

Metadata: `{"stalled": true, "reason": "..."}` | `{"failed": true, "reason": "..."}` | `{"blocked": true, "blocker_task": "..."}`

**Convention**: All non-happy-path terminations use `completed` with metadata — no `failed` status exists. This preserves the `pending → in_progress → completed` lifecycle.

---
