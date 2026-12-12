## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## Task Hierarchy

This document explains how PACT uses the managed `pact` MCP board to track work at multiple levels.

### Hierarchy Levels

```
Feature Task (created by orchestrator)
├── Phase Tasks (PREPARE, ARCHITECT, CODE, TEST)
│   ├── Agent Task 1 (specialist work)
│   ├── Agent Task 2 (serial specialist)
│   └── Agent Task 3 (serial specialist)
└── Review Task (peer-review phase)
```

### Task Ownership

| Level | Created By | Owned By | Lifecycle |
|-------|------------|----------|-----------|
| Feature | Orchestrator | Orchestrator | Spans entire workflow |
| Phase | Orchestrator | Orchestrator | Active during phase |
| Agent | Orchestrator | Specialist (claim-only); Orchestrator (completion authority) | Specialist claims via `pact_task_update(status="in_progress")`; orchestrator completes via `pact_task_update(status="completed")` paired with a durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` |

On the MCP board, specialists claim agent tasks (`pending → in_progress`) and store HANDOFFs in `metadata.handoff`. After each Agent result, the orchestrator drains and acknowledges the notify, verifies `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.handoff`, then transitions the task to `completed`. Two narrow carve-outs (signal-tasks; secretary session briefing + memory-save) self-complete; see [Completion Authority](pact-completion-authority.md#completion-authority).

### Task States

Tasks progress through: `pending` → `in_progress` → `completed`

- **pending**: Created but not started
- **in_progress**: Active work underway (also covers "done-awaiting-review" — teammate has stored HANDOFF and idles on `awaiting_lead_completion`)
- **completed**: Work finished (success or documented failure); transition is **team-lead-only** on teammate-owned tasks

### Status-by-Actor

| Transition | Actor | Conditions |
|---|---|---|
| `pending → in_progress` (claim) | Teammate | Owns the task; `blockedBy` is empty |
| `in_progress → in_progress` (metadata work) | Teammate | Writes `metadata.handoff` / `metadata.teachback_submit` |
| `in_progress → in_progress` (rejection metadata) | Lead | Writes `metadata.teachback_rejection` / `metadata.handoff_rejection` + sends durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` |
| `in_progress → completed` | **LEAD ONLY** on teammate-owned tasks | Pairs with durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)`; carve-outs: signal-tasks, secretary session briefing + memory-save, imPACT force-term |
| `pending → completed` (skip) | Lead | Phase-skip with `metadata.skipped = true` |

### Task A + Task B Dispatch Shape

Every specialist dispatch creates a Task A (teachback) + Task B (primary work) pair, with Task A created FIRST so the teachback gate gets the LOWER id (creating B first inverts the intuitive "lower id = earlier" reading; canonical create sequence in `agents/pact-orchestrator.md` §11). Task B has `blockedBy=[A]`. Lead-completion of Task A auto-unblocks Task B in the task graph. The lead sends acceptance, then calls `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` and waits for its parent result; the teammate drains and acknowledges acceptance before claiming B. Board messages alone do not wake an idle teammate, and the lead does not dispatch another specialist until that result returns.

### Blocking Relationships

Use `addBlockedBy` to express dependencies:

```
CODE phase task
├── blockedBy: [ARCHITECT task ID]
└── Agent tasks within CODE
    └── blockedBy: [CODE phase task ID]
```

### Metadata Conventions

Agent tasks include metadata for context:

```json
{
  "phase": "CODE",
  "domain": "backend",
  "feature": "user-auth",
  "handoff": {
    "produced": "src/auth.ts",
    "uncertainty": "token refresh edge cases"
  }
}
```

### Scope-Aware Task Conventions

When decomposition creates sub-scopes, tasks use naming and metadata conventions to maintain scope ownership.

#### Naming Convention

Prefix task subjects with `[scope:{scope_id}]` to make `pact_task_list` output scannable:

```
[scope:backend-api] ARCHITECT: backend-api
[scope:backend-api] CODE: backend-api
[scope:frontend-ui] CODE: frontend-ui
```

Tasks without a scope prefix belong to the root (parent) orchestrator scope.

#### Scope Metadata

Include `scope_id` in task metadata to enable structured filtering:

```json
{
  "scope_id": "backend-api",
  "phase": "CODE",
  "domain": "backend"
}
```

The parent orchestrator iterates `pact_task_list` results and filters each task through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.scope_id`. Scope filtering is a PACT board convention, not a host task API.

#### Scoped Hierarchy

When decomposition occurs, the hierarchy extends with scope-level tasks:

```
Feature Task (root orchestrator)
├── PREPARE Phase Task (single scope, always)
├── ATOMIZE Phase Task (dispatches sub-scopes)
│   └── Scope Tasks (one per sub-scope)
│       ├── [scope:backend-api] Phase Tasks
│       │   └── [scope:backend-api] Agent Tasks
│       └── [scope:frontend-ui] Phase Tasks
│           └── [scope:frontend-ui] Agent Tasks
├── CONSOLIDATE Phase Task (cross-scope verification)
└── TEST Phase Task (comprehensive feature testing)
```

Scope tasks are created during the ATOMIZE phase. The CONSOLIDATE phase task is blocked by all scope task completions. TEST is blocked by CONSOLIDATE completion.

### Integration with PACT Signals

- **Algedonic signals**: Emit via task metadata or direct escalation
- **Variety signals**: Note in task metadata when complexity differs from estimate
- **Handoff**: Store structured handoff in task metadata on completion

### Example Flow

1. Orchestrator creates Feature task: "Implement user authentication" (parent container)
2. Orchestrator creates PREPARE phase task under the Feature task
3. Orchestrator dispatches pact-preparer with agent task (blocked by PREPARE phase task)
4. Preparer writes handoff metadata and ends its Agent turn; the orchestrator drains the notify, verifies it through `pact_task_get(...).task.metadata`, then accepts with update → message → same-id resume → parent result
5. Orchestrator marks PREPARE complete, creates ARCHITECT phase task
6. Orchestrator creates CODE phase task (blocked by ARCHITECT phase task)
7. Pattern continues through remaining phases

---
