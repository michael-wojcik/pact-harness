## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## S2 Coordination Layer

The coordination layer enables serial agent operation without conflicts. S2 is **proactive** (prevents conflicts) not just **reactive** (resolves conflicts). Apply these protocols whenever multiple agents work serially.

### Task System Integration

With PACT Task integration, the `pact_task_list` serves as a **shared state mechanism** for coordination:

| Use Case | How `pact_task_list` Helps |
|----------|-------------------|
| **Conflict detection** | Query `pact_task_list` to see what files/components other agents are working on |
| **serial agent visibility** | All in_progress agent Tasks visible via `pact_task_list` |
| **Convention propagation** | First agent's metadata (decisions, patterns) queryable by later agents |
| **Resource claims** | Agent Tasks can include metadata about claimed resources |

**Coordination via Tasks:**
```
Before serial dispatch:
1. `pact_task_list` → check for in_progress agents on same files
2. If conflict detected → sequence or assign boundaries
3. Dispatch agents with Task IDs
4. Monitor via `pact_task_list` for completion/blockers
```

### Information Flows

S2 manages information flow between agents:

| From | To | Information |
|------|-----|-------------|
| Earlier agent | Later agents | Conventions established, interfaces defined |
| Orchestrator | All agents | Shared context, boundary assignments |
| Any agent | Orchestrator → All others | Resource claims, conflict warnings |
| `pact_task_list` | All agents | Current in_progress work, blockers, completed decisions |

### Pre-Dispatch Coordination Check

Before each fresh Agent dispatch, the orchestrator must:

1. **Identify potential conflicts**:
   - Shared files (merge conflict risk)
   - Shared interfaces (API contract disagreements)
   - Shared state (database schemas, config, environment)

2. **Define boundaries or sequencing**:
   - If conflicts exist, either sequence the work or assign clear file/component boundaries
   - If no conflicts, proceed with serial invocation
   - **Persist `s2_boundaries`**: `pact_task_update(codePhaseTaskId, metadata={"s2_boundaries": {"agent_name": ["file_paths"]}})`

3. **Establish resolution authority**:
   - Technical disagreements → Architect arbitrates
   - Style/convention disagreements → First agent's choice becomes standard
   - Resource contention → Orchestrator allocates

### S2 Pre-Serial Checkpoint Format

When analyzing serial work, emit proactive coordination signals:

> **S2 Pre-Serial Check**:
> - Shared files: [none / list with mitigation]
> - Shared interfaces: [none / contract defined by X]
> - Conventions: [pre-defined / first agent establishes]
> - Anticipated conflicts: [none / sequencing X before Y]

**Example**:
> **S2 Pre-Serial Check**:
> - Shared files: `src/types/api.ts` — Backend defines, Frontend consumes (read-only)
> - Shared interfaces: API contract defined in architecture doc
> - Conventions: Follow existing patterns in `src/utils/`
> - Anticipated conflicts: None

### Conflict Resolution

| Conflict Type | Resolution |
|---------------|------------|
| Same file | Sequence agents OR assign clear section boundaries |
| Interface disagreement | Architect arbitrates; document decision |
| Naming/convention | First agent's choice becomes standard for the batch |
| Resource contention | Orchestrator allocates; others wait or work on different tasks |

### Convention Propagation

When "first agent's choice becomes standard," subsequent agents need to discover those conventions:

1. **Orchestrator responsibility**: When invoking serial agents after the first completes:
   - Extract key conventions from first agent's output (naming patterns, file structure, API style)
   - Include in subsequent agents' prompts: "Follow conventions established: {list}"

2. **Handoff reference**: Orchestrator passes first agent's key decisions to subsequent agents

3. **For every serial invocation**:
   - Run one fresh agent first to establish conventions, consume its result, then invoke the next fresh agent with those conventions
   - Alternatively, pre-define conventions in every prompt when an established project standard already exists
   - **Tie-breaker**: If no convention exists, use alphabetical domain order (backend, database, frontend) for the serial dispatch order and convention precedence

4. **Persist `established_conventions`**: `pact_task_update(codePhaseTaskId, metadata={"established_conventions": {"naming": "...", "patterns": "...", "style": "..."}})`

> **State recovery**: After compaction, read the journal's `s2_state_seeded` event for `s2_boundaries` and `established_conventions`; recover any missing values through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` on the CODE phase task. See [pact-state-recovery.md](pact-state-recovery.md) for the full recovery hierarchy.

### Shared Language

All agents operating in serial must:
- Use project glossary and established terminology
- Use standardized handoff structure (see [Phase Handoffs](pact-phase-transitions.md#phase-handoffs))

### Serial Execution Anti-Patterns

| Anti-Pattern | Problem | Fix |
|--------------|---------|-----|
| **Overlapping fresh Agent calls** | Specialist identity and parent results cannot be bound safely | Make one fresh Agent call, wait for its result, then continue |
| **Dispatching the next specialist before consuming the prior result** | Loses decisions and environment deltas | Propagate the completed result into the next prompt |
| **Resuming with `subagent_type` or a different agent id** | Breaks native resume binding | Call `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` without `subagent_type`; require the same returned id |
| **Ignoring shared files** | Merge conflicts; wasted work | QDCL catches this; order the work and assign boundaries |
| **Analysis paralysis** | QDCL takes longer than the work | Time-box ordering analysis to 1 minute; preserve serial execution |
| **Single agent for an unrelated batch** | Excess scope and lost specialist focus | Split into fresh-Agent/result cycles with explicit boundaries |
| **"Related tasks" conflation** | "Related" does not determine order by itself | Use file/data dependencies to choose the serial order |
| **Treating independence as permission to overlap** | Violates the native single-specialist contract | Independent work still runs one Agent at a time |

**Recovery**: If a second specialist was requested before the first result arrived, stop issuing calls. Consume the active result, reconcile its changes, and continue the remaining work serially.

### Rationalization Detection

When you find yourself thinking these thoughts, STOP—you're rationalizing overlapping dispatch:

| Thought | Reality |
|---------|---------|
| "They're small tasks" | Small tasks still use separate fresh-Agent/result cycles. |
| "Coordination overhead" | A brief boundary and the prior result are sufficient coordination. |
| "The tasks are independent" | Independence permits flexible ordering, not concurrent Agent execution. |

**Use dependency findings to choose the serial order**:
- "File X is modified by both" → Order the changes and define boundaries
- "A's output feeds B's input" → Complete A, then include its result in B's prompt
- "Shared interface undefined" → Define the interface first, then continue serially

### Routine Information Sharing

After each specialist completes work:
1. **Extract** key decisions, conventions, and interfaces established
2. **Propagate** them to the next fresh specialist's prompt
3. **Resume** the same persisted agent id only when continuing that specialist's own work; drain and acknowledge board messages after the resume starts

This transforms implicit knowledge into explicit coordination, reducing "surprise" conflicts.

### Environment Drift Detection

During serial execution, each completed specialist may have changed the codebase before the next fresh prompt is written. Use the file tracking system to detect environment drift.

**Before dispatching a new agent after earlier agents have modified files**:
1. Check the team's `file-edits.json` (maintained by `file_tracker.py`) for files modified since the session started or since the last dispatch
2. If files relevant to the new agent's scope were modified, include an environment delta in the dispatch prompt:
   > "Since your context was set, these files were modified: `src/auth.ts` (by backend-coder), `src/types.ts` (by database-engineer). Review before making assumptions about their current state."
3. This is not a full re-briefing — just a delta awareness signal

**When an agent completes and more serial work remains**:
- Check whether the completing agent modified files in a later agent's scope
- Include the environment change in that later fresh prompt, or resume the same agent with the delta when continuing its own work

**Skip when**: A single-agent execution has no later dispatch that needs a drift delta.

---

## Backend ↔ Database Boundary

**Sequence**: Database delivers schema → Backend implements ORM.

| Database Engineer Owns | Backend Engineer Owns |
|------------------------|----------------------|
| Schema design, DDL | ORM models |
| Migrations | Repository/DAL layer |
| Complex SQL queries | Application queries via ORM |
| Indexes | Connection pooling |

**Collaboration**: If Backend needs a complex query, ask Database. If Database needs to know access patterns, ask Backend.

---
