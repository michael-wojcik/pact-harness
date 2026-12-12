## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## Scope Contract

> **Purpose**: Define what a sub-scope promises to deliver to its parent orchestrator.
> Scope contracts are generated at decomposition time using PREPARE output and serve as
> the authoritative agreement between parent and sub-scope for deliverables and interfaces.

### Contract Format

Each sub-scope receives a scope contract with the following structure:

```
Scope Contract: {scope-name}

Identity:
  scope_id: {kebab-case identifier, e.g., "backend-api"}
  parent_scope: {parent scope_id or "root"}
  executor: {assigned at dispatch — currently rePACT}

Deliverables:
  - {Expected file paths or patterns this scope produces}
  - {Non-file artifacts: API endpoints, schemas, migrations, etc.}

Interfaces:
  exports:
    - {Types, endpoints, APIs this scope exposes to siblings}
  imports:
    - {What this scope expects from sibling scopes}

Constraints:
  shared_files: []  # Files this scope must NOT modify (owned by siblings)
  conventions: []   # Coding conventions to follow (from parent or prior scopes)
```

### Design Principles

- **Minimal contracts** (~5-10 lines per scope): The consolidate phase catches what the contract does not specify. Over-specifying front-loads context cost into the orchestrator.
- **Backend-agnostic**: The contract defines WHAT a scope delivers, not HOW. The same contract format works whether the executor is rePACT (today) or Agent Teams (future).
- **Generated, not authored**: The orchestrator populates contracts from PREPARE output and detection analysis. Contracts are not hand-written.

### Generation Process

1. Identify sub-scope boundaries from detection analysis (confirmed or adjusted by user)
2. For each sub-scope:
   a. Assign `scope_id` from domain keywords (e.g., "backend-api", "frontend-ui", "database-migration")
   b. List expected deliverables from PREPARE output file references
   c. Identify interface exports/imports by analyzing cross-scope references in PREPARE output
   d. Set shared file constraints by comparing file lists across scopes — when a file appears in multiple scopes' deliverables, assign ownership to one scope (typically the scope with the most significant changes to that file); other scopes list it in `shared_files` (no-modify). The owning scope may modify the file; others must coordinate via the consolidate phase.
   e. Propagate parent conventions (from plan or ARCHITECT output if available)
3. Present contracts in the rePACT invocation prompt for each sub-scope

### Contract Lifecycle

```
Detection fires → User confirms boundaries → Contracts generated
    → Passed to rePACT per sub-scope → Sub-scope executes against contract
    → Sub-scope handoff includes contract fulfillment section
    → Consolidate phase verifies contracts across sub-scopes
```

### Contract Fulfillment in Handoff

When a sub-scope completes, its handoff includes a contract fulfillment section mapping actual outputs to contracted items:

```
Contract Fulfillment:
  Deliverables:
    - ✅ {delivered item} → {actual file/artifact}
    - ❌ {undelivered item} → {reason}
  Interfaces:
    exports: {what was actually exposed}
    imports: {what was actually consumed from siblings}
  Deviations: {any departures from the contract, with rationale}
```

The consolidate phase uses fulfillment sections from all sub-scopes to verify cross-scope compatibility.

### Executor Interface

The executor interface defines the contract between the parent orchestrator and whatever mechanism fulfills a sub-scope. It is the "how" side of the scope contract: while the contract format above defines WHAT a scope delivers, the executor interface defines the input/output shape that any execution backend must implement.

#### Interface Shape

```
Input:
  scope_contract: {pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.scope_contract}
  worktree_path: {pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.worktree_path}
  nesting_depth: {pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.nesting_depth}
  feature_context: {parent feature description, branch, relevant docs}

Output:
  handoff: {standard handoff (6 fields, 5 required) + contract fulfillment section}
  commits: {code committed to branch}
  status: completed  # Non-happy-path uses completed with metadata (e.g., {"stalled": true} or {"blocked": true}) per task lifecycle conventions
```

> **State persistence**: Input fields are stored in per-scope sub-task metadata during ATOMIZE and read on entry through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.<key>`, using the realigned active board `team` and the caller's protected actor binding.

#### Current Executor: rePACT

rePACT implements the executor interface as follows:

| Interface Element | rePACT Implementation |
|-------------------|-----------------------|
| **Input: scope_contract** | Read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.scope_contract` on entry (stored by parent during ATOMIZE) |
| **Input: feature_context** | Inherited from parent orchestration context (branch, requirements, architecture) |
| **Input: worktree_path** | Read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.worktree_path` on entry (stored by parent during ATOMIZE) |
| **Input: nesting_depth** | Read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.nesting_depth` on entry; enforced at 1-level maximum |
| **Output: handoff** | Standard handoff (6 fields, 5 required) with Contract Fulfillment section appended (see [rePACT After Completion](../commands/rePACT.md#after-completion)) |
| **Output: commits** | Code committed directly to the feature branch during Mini-Code phase |
| **Output: status** | Always `completed`; non-happy-path uses metadata (`{"stalled": true, "reason": "..."}` or `{"blocked": true, "blocker_task": "..."}`) per task lifecycle conventions |
| **Delivery mechanism** | Synchronous — agent completes and returns handoff text directly to orchestrator |

See [rePACT.md](../commands/rePACT.md) for the full command documentation, including scope contract reception and contract-aware handoff format.

#### Native Kimi/MCP Executor

The managed `pact-harness` plugin executes sub-scopes through native Kimi Agents and the MCP board. The interface shape stays the same; delivery is serial and parent-driven.

| Interface Element | Native/MCP Mapping |
|-------------------|--------------------|
| **Input: scope_contract** | `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.scope_contract`, plus relevant mission context in the fresh prompt |
| **Input: feature_context** | Explicit fresh-Agent prompt context and upstream board metadata |
| **Input: worktree_path** | `pact_task_get(...).task.metadata.worktree_path`; the specialist works only inside it |
| **Input: nesting_depth** | `pact_task_get(...).task.metadata.nesting_depth`; enforce the 1-level limit before dispatch |
| **Output: handoff** | `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.handoff` plus a drained board notify and the parent Agent result |
| **Output: commits** | Specialist commits in the assigned feature worktree |
| **Output: status** | `pact_task_update` / `pact_task_get` with full project/session/team/actor context |
| **Delivery mechanism** | One fresh Agent result at a time; the lead drains and acknowledges board messages before continuing |

**Native execution rules**:

- The lead creates/reuses the team with `pact_team_get` / `pact_team_create` and binds each specialist with `pact_member_add` before dispatch.
- A fresh call is `Agent(description=..., prompt=..., subagent_type=...)` with exactly one `PACT_BOARD_MEMBER` prompt line. Native `name` and `team_name` arguments are not used.
- The lead waits for every parent Agent result before dispatching the next sub-scope. Continue a specialist only with `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` and no `subagent_type`.
- After accepted work, the lead deactivates the member with `pact_member_remove`; task and message evidence remains on the board.

#### Design Constraints

- **Backend-agnostic**: Contract generation, consolidation, and failure routing keep the same input/output shape.
- **Serial result propagation**: The lead reconciles each sub-scope HANDOFF before the next dispatch and supplies all completed results to CONSOLIDATE.
- **Explicit lifecycle**: Board membership, task metadata, and Agent identity are persisted through M10 and native Agent results; no platform team config is inferred.

---
