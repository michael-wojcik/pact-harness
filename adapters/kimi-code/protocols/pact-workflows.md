## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## The PACT Workflow Family

| Workflow | When to Use | Key Idea |
|----------|-------------|----------|
| **PACT** | Complex/greenfield work | Context-aware multi-agent orchestration |
| **plan-mode** | Before complex work, need alignment | Multi-agent planning consultation, no implementation |
| **comPACT** | Focused, independent tasks | Dispatch serial specialists for self-contained tasks. No PACT phases needed. |
| **rePACT** | Complex sub-tasks within orchestration | Recursive nested P→A→C→T cycle (single or multi-domain) |
| **imPACT** | When blocked or need to iterate | Triage: Redo prior phase? Additional agents needed? |
| **peer-review** | Work committed, ready for review | Create the PR, run the multi-agent review, hold the merge checkpoint |
| **wrap-up** | After a merge, or to end the session | Retrospective, memory consolidation, cleanup, session decision |
| **pause** | PR open, not ready to merge | Consolidate memory, persist state, shut down teammates |

**Chain**: `Skill("pact-harness:orchestrate")` or `Skill("pact-harness:comPACT")` → `Skill("pact-harness:peer-review")` → merge → `Skill("pact-harness:wrap-up")`. `Skill("pact-harness:pause")` and `Skill("pact-harness:refresh")` interrupt the chain; the session resumes it later. A workflow invoked by another workflow returns to its caller at the step that invoked it and skips its own next-step question: `Skill("pact-harness:imPACT")` returns to the workflow it was triaging, and `Skill("pact-harness:comPACT")` or `Skill("pact-harness:orchestrate")` dispatched to fix review findings returns to that `Skill("pact-harness:peer-review")`.

### Lead-vs-Teammate Completion Responsibilities (per workflow)

| Workflow | Teammate completion authority | Lead completion authority |
|---|---|---|
| `Skill("pact-harness:orchestrate")` | None (write HANDOFF, idle on `awaiting_lead_completion`) | All teammate-owned phase tasks; the feature task |
| `Skill("pact-harness:comPACT")` | None for normal specialists; auditor submits `audit_summary` and the lead accepts it with update → message → same-id resume → parent result | All teammate-owned tasks, including audit tasks; the parent comPACT task |
| `Skill("pact-harness:rePACT")` | None (write HANDOFF, idle) | All sub-scope tasks; the parent rePACT task |
| `Skill("pact-harness:peer-review")` | None (reviewer writes review HANDOFF, idles) | All reviewer tasks; the peer-review parent task |
| `Skill("pact-harness:plan-mode")` | None (consultant writes consultation HANDOFF, idles) | All consultant tasks; the plan-mode parent task |
| `Skill("pact-harness:imPACT")` | None (triage agent writes triage HANDOFF, idles) | All triage tasks; the imPACT parent task |

Carve-outs apply across all workflows: signal-tasks (blocker + algedonic), session briefing + memory-save (secretary), force-termination (imPACT). See [pact-completion-authority.md](pact-completion-authority.md) for the full acceptance + rejection recipes and carve-out rationale; [Completion Authority](pact-completion-authority.md#completion-authority) holds the slim team-lead-side summary.

---

## plan-mode Protocol

**Purpose**: Multi-agent planning consultation before implementation. Get specialist perspectives synthesized into an actionable plan.

**When to use**:
- Complex features where upfront alignment prevents rework
- Tasks spanning multiple specialist domains
- When you want user approval before implementation begins
- Greenfield work with significant architectural decisions

**Four phases**:

| Phase | What Happens |
|-------|--------------|
| 0. Analyze | Orchestrator assesses scope, selects relevant specialists |
| 1. Consult | Specialists provide planning perspectives in serial |
| 2. Synthesize | Orchestrator resolves conflicts, sequences work, assesses risk |
| 3. Present | Save plan to `docs/plans/`, present to user, await approval |

**Key rules**:
- **No implementation** — planning consultation only
- **No git branch** — that happens when `Skill("pact-harness:orchestrate")` runs
- Specialists operate in "planning-only mode" (analysis, not action)
- Conflicts surfaced and resolved (or flagged for user decision)

**Output**: `docs/plans/{feature-slug}-plan.md`

**After approval**: User runs `Skill("pact-harness:orchestrate") {task}`, which references the plan.

**When to recommend alternatives**:
- Trivial task → `Skill("pact-harness:comPACT")`
- Unclear requirements → Ask clarifying questions first
- Need research before planning → Run preparation phase alone first

---

## imPACT Protocol

**Trigger when**: Blocked; get similar errors repeatedly; or prior phase output is wrong.

**Diagnostic inputs**: Before triaging, check available signals — progress signal history (if monitoring was requested) reveals whether the agent was converging, exploring, or stuck. Apply the Conversation Failure Taxonomy after choosing an outcome.

**Three questions**:
1. **Redo prior phase?** — Is the issue upstream in P→A→C→T?
2. **Additional agents needed?** — Do we need help beyond the blocked agent's scope/specialty?
3. **Is the agent recoverable?** — Can the blocked agent be resumed or helped, or is it unrecoverable (looping, stalled, context exhausted)?

**Six outcomes**:
| Outcome | When | Action |
|---------|------|--------|
| Redo prior phase | Issue is upstream in P→A→C→T | Re-delegate to relevant agent(s) to redo the prior phase |
| Augment present phase | Need help in current phase | Re-invoke blocked agent with additional context + serial agents |
| Invoke rePACT | Sub-task needs own P→A→C→T cycle | Use `Skill("pact-harness:rePACT")` for nested cycle |
| Terminate agent | Agent unrecoverable (infinite loop, context exhaustion, stall after resume) | Stop active native background `task_id` when present + lead `pact_task_update(..., status="completed", metadata={"terminated": true})` + `pact_member_remove` after terminal result + one fresh Agent with partial handoff |
| Not truly blocked | Neither question is "Yes" | Instruct agent to continue with clarified guidance |
| Escalate to user | 3+ imPACT cycles without resolution | Proto-algedonic signal—systemic issue needs user input |

**Conversation Failure Taxonomy** (diagnostic lens — apply after choosing outcome):

| Type | Symptoms | Recovery |
|------|----------|----------|
| Misunderstanding | Wrong output, no errors | Teachback correction + corrected context |
| Derailment | Loops on same error | Fresh agent, different framing |
| Discontinuity | Lost/stale context | Reconstruct from memory + `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` |
| Absence | Insufficient upstream output | Redo prior phase |

---

## comPACT Protocol

**Core idea**: Dispatch serial specialists for self-contained tasks. No PACT phases needed. Use orchestrate when phases need to chain — research informing design, design informing code.

comPACT handles tasks that can be decomposed into focused sub-tasks — single-domain or cross-domain. Every sub-task uses its own fresh-Agent/result cycle; dependent and independent work alike executes serially, with each result informing the next prompt.

**Available specialists**:
| Shorthand | Specialist | Use For |
|-----------|------------|---------|
| `backend` | pact-backend-coder | Server-side logic, APIs, middleware |
| `frontend` | pact-frontend-coder | UI, React, client-side |
| `database` | pact-database-engineer | Schema, queries, migrations |
| `prepare` | pact-preparer | Research, requirements |
| `test` | pact-test-engineer | Standalone test tasks |
| `architect` | pact-architect | Design guidance, pattern selection |
| `devops` | pact-devops-engineer | CI/CD, Docker, scripts, infrastructure |
| `security` | pact-security-engineer | Security audit of existing code |
| `qa` | pact-qa-engineer | Runtime verification of app behavior |

**Smart specialist selection**:
- *Clear task* → Auto-select (domain keywords, file types, single-domain action)
- *Ambiguous task* → Ask user which specialist

### When to Invoke Multiple Specialists

**MANDATORY: every specialist executes serially.** comPACT invokes multiple fresh agents — same type or mixed types — one result at a time.

Invoke multiple serial specialists when:
- Multiple independent items (bugs, components, endpoints) benefit from focused scopes
- Different domains require different specialists
- Shared-file or data dependencies require ordered results and reconciliation

| Task | Agents Invoked |
|------|----------------|
| "Fix 3 backend bugs" | 3 fresh backend-coders, one after another |
| "Add validation to 5 endpoints" | Multiple fresh backend-coders, one after another |
| "Update styling on 3 components" | Multiple fresh frontend-coders, one after another |
| "Add API endpoint + update DB index" | Database result first, then a fresh backend-coder |
| "Fix CSS layout + add server logging" | One fresh specialist result, then the other fresh specialist |

### Pre-Invocation (Required)

1. **Set up worktree** — If already in a worktree for this feature, reuse it. Otherwise, invoke `Skill("pact-harness:worktree-setup")` with the feature branch name. All subsequent work happens in the worktree.
2. **Session team** — The `{team_name}` team is created explicitly with `pact_team_create` — use it for dispatches; you do not create it.
3. **S2 coordination** (if serial) — Check for file conflicts, assign boundaries

### S2 Light Coordination (for serial comPACT)

1. **Check for conflicts** — Do any sub-tasks touch the same files?
2. **Assign boundaries** — If conflicts exist, sequence or define clear boundaries
3. **Set convention authority** — First agent's choices become standard for the batch
4. **Environment drift** — When dispatching subsequent agents after earlier agents complete, check `file-edits.json` for files modified since last dispatch and include relevant deltas in prompts

### Specialist instructions (injected when invoking specialist)

- Work directly from task description
- Check docs/plans/, docs/preparation/, docs/architecture/ briefly if they exist—reference relevant context
- Do not create new documentation artifacts
- Smoke tests only: Verify it compiles, runs, and happy path doesn't crash (no comprehensive unit tests—that's TEST phase work)
- For serial dispatch or novel domains: include "Send progress signals per the agent-teams skill Progress Signals section" in dispatch prompt

**Escalate to `Skill("pact-harness:orchestrate")` when**:
- Task requires PREPARE or ARCHITECT phases (significant research or design decisions)
- Shared-file dependencies need full phase-level coordination beyond comPACT's serial boundaries
- Specialist reports a blocker (invoke `Skill("pact-harness:imPACT")` first)

### Auditor Dispatch

An auditor is dispatched after the relevant coder's parent Agent result unless explicitly skipped. To skip, output on its own line so the decision is visible to the user:

> **Auditor skipped**: [justification]

See the [serial Audit Protocol](pact-audit.md) for full details.

**Dispatch is mandatory when**:
- Variety score >= 7 (Medium or higher)
- 3+ coders running in serial (coordination complexity warrants observation)
- Task touches security-sensitive code (auth, crypto, user input handling)
- Domain has prior history of architecture drift (from pact-memory calibration data)

**Valid skip reasons**: Single coder on familiar pattern, variety reassessed below 7, user requested skip.

### After Specialist Completes

1. **Receive handoff** from specialist(s)
2. **Verify deliverables** — confirm files listed in "Produced" were actually modified (e.g., `git diff --stat`, line counts, grep checks). Never report completion based solely on agent handoff.
3. **Run the affected tests** — the tests the work affects, plus any suite subsets the plan names; if a mapping is unclear, run the smallest suite that contains the changed code. If tests fail → return to specialist for fixes before committing. The full suite is the PR/project gate, not this boundary.
4. **Create atomic commit(s)** — stage and commit before proceeding
5. **Calibration** — The secretary gathers calibration metrics during HANDOFF processing. When asked, provide a brief difficulty assessment: was actual difficulty higher, lower, or about the same as predicted? Which dimensions surprised you?

If `pact_task_list` shows an `in_progress` Review task whose subject ends with `({branch})`, where {branch} is the output of `git branch --show-current`, this comPACT is fixing review findings: skip the question below and return to that `Skill("pact-harness:peer-review")` at its verify-only re-review.

**Next steps** — After commit, use `AskUserQuestion` to ask: "Work committed. What next?"
- Yes, create PR (Recommended) → invoke `Skill("pact-harness:peer-review")`
- Continue working → stay in this workflow; more work may follow via `Skill("pact-harness:comPACT")` or `Skill("pact-harness:orchestrate")`
- Pause work for now → invoke `Skill("pact-harness:pause")` — consolidates memory, persists state, shuts down teammates. Worktree persists; resume later.

**If blocker reported**:
1. Receive blocker from specialist
2. Invoke `Skill("pact-harness:imPACT")` to triage
3. May escalate to `Skill("pact-harness:orchestrate")` if task exceeds single-specialist scope

---
