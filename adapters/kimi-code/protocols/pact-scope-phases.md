## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## Scoped Phases (ATOMIZE and CONSOLIDATE)

> **Purpose**: Define the scoped orchestration phases used when decomposition creates sub-scopes.
> These phases replace the standard ARCHITECT and CODE phases when scope detection fires.
> For single-scope workflows, these phases are skipped entirely.

### ATOMIZE Phase

**Skip criteria**: No decomposition occurred (no scope contracts generated) → Proceed to CONSOLIDATE phase.

This phase dispatches sub-scopes for independent execution. Each sub-scope runs a full PACT cycle (Prepare → Architect → Code → Test) via rePACT.

**Worktree isolation**: Before dispatching sub-scopes, create an isolated worktree for each:
1. Invoke `Skill("pact-harness:worktree-setup")` with suffix branch: `feature-X--{scope_id}`
2. Pass the worktree path to the rePACT invocation so the sub-scope operates in its own filesystem

**Persist scope state**: `pact_task_update(scopeTaskId, metadata={"scope_contract": {...}, "worktree_path": "/path/to/worktree", "nesting_depth": 1})`

**Dispatch**: Invoke `Skill("pact-harness:rePACT")` for each sub-scope serially. Sub-scopes read their scope contract from task metadata (not the prompt). Complete one sub-scope's fresh-Agent/result cycle before dispatching the next, regardless of whether files overlap. When generating scope contracts, ensure `shared_files` constraints are set per the generation process in [pact-scope-contract.md](pact-scope-contract.md) -- sibling scopes must not modify each other's owned files.

**Sub-scope failure policy**: Sub-scope failure is isolated — sibling scopes continue independently. Individual scope failures route through `Skill("pact-harness:imPACT")` to the affected scope only. However, when a sub-scope emits HALT, the parent orchestrator stops ALL sub-scopes (consistent with algedonic protocol: "Stop ALL agents"). Preserve work-in-progress for all scopes. After HALT resolution, review interrupted scopes before resuming.

**Before next phase**:
- [ ] All sub-scope rePACT cycles complete
- [ ] Contract fulfillment sections received from all sub-scopes
- [ ] If blocker reported → `Skill("pact-harness:imPACT")`
- [ ] **S4 Checkpoint**: All scopes delivered? Any scope stalled?

---

### CONSOLIDATE Phase

**Skip criteria**: No decomposition occurred → Proceed to TEST phase.

This phase verifies that independently-developed sub-scopes are compatible before comprehensive testing.

**Recover scope state**: Read each sub-scope's `scope_contract` and `worktree_path` through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`, using the realigned active board `team` and the caller's protected actor binding. If the board task is unavailable, recover from the session journal with `python3 "{plugin_root}/hooks/shared/session_journal.py" read --session-dir "{session_dir}" --type task_metadata_snapshot` (prints a JSON array), filter to events whose `task_id` matches the scope task, take the latest-`ts` event, and read `scope_contract` / `worktree_path` from its `metadata` (honor `_truncated` / `_dropped_keys` markers if present).

**Merge sub-scope branches**: Before running contract verification, merge each sub-scope's work back:
1. For each completed sub-scope, merge its suffix branch to the feature branch
2. Merge: `git merge --no-ff {sub-scope-branch}` — the `--no-ff` preserves scope boundaries in git history
3. On merge conflict → emit algedonic ALERT (cross-scope interference indicates a `shared_files` constraint violation or incomplete contract)
4. Invoke `Skill("pact-harness:worktree-cleanup")` for each sub-scope worktree
5. Proceed to contract verification and integration tests (below) on the merged feature branch

**Delegate in serial**:
- **`pact-architect`**: Verify cross-scope contract compatibility
  - Compare contract fulfillment sections from all sub-scope handoffs
  - Check that exports from each scope match imports expected by siblings
  - Flag interface mismatches, type conflicts, or undelivered contract items
- **`pact-test-engineer`**: Run cross-scope integration tests
  - Verify cross-scope interfaces work together (API calls, shared types, data flow)
  - Test integration points identified in scope contracts
  - Confirm no shared file constraint violations occurred

**Invoke each with**:
- Feature description and scope contracts
- All sub-scope handoffs (contract fulfillment sections)
- "This is cross-scope integration verification. Focus on compatibility between scopes, not internal scope correctness."

**On consolidation failure**: Route through `Skill("pact-harness:imPACT")` for triage. Possible outcomes:
- Interface mismatch → re-invoke affected scope's coder to fix
- Contract deviation → architect reviews whether deviation is acceptable
- Test failure → test engineer provides details, coder fixes

**Before next phase**:
- [ ] Cross-scope contract compatibility verified
- [ ] Integration tests passing
- [ ] Specialist handoff(s) received
- [ ] If blocker reported → `Skill("pact-harness:imPACT")`
- [ ] **Create atomic commit(s)** of CONSOLIDATE phase work
- [ ] **S4 Checkpoint**: Scopes compatible? Integration clean? Plan viable?

---

### Related Protocols

- [pact-scope-detection.md](pact-scope-detection.md) — Heuristics for detecting multi-scope tasks
- [pact-scope-contract.md](pact-scope-contract.md) — Contract format and lifecycle
- [rePACT.md](../commands/rePACT.md) — Recursive PACT command for sub-scope execution

---
