---
name: orchestrate
description: Delegate a task to PACT specialist agents
argument-hint: "[e.g., implement feature X]"
---
Orchestrate specialist PACT agents through the PACT workflow to address: $ARGUMENTS

## Kimi Code execution contract

Use the `pact` MCP board tools with their required project/session/team/actor context; `pact_team_create` bootstraps the lead and `pact_member_add` binds each specialist. Every serial or serial example below is executed as a serial sequence of fresh `Agent(description=..., prompt=..., subagent_type=...)` calls, waiting for each parent result. Reuse requires `Agent(description=..., prompt=..., resume=<agent-id>)`. Example `name=` and `team_name=` values belong to board bindings, not native Agent arguments. Never use `AgentSwarm`.

---

## Task Hierarchy

Create the full Task hierarchy upfront for workflow visibility:

```
1. `pact_task_create`: Feature task "{verb} {feature}"
2. `pact_task_create`: Phase tasks (all upfront):
   - "PREPARE: {feature-slug}"
   - "ARCHITECT: {feature-slug}"
   - "CODE: {feature-slug}"
   - "TEST: {feature-slug}"
3. `pact_task_update`: Set phase-to-phase blockedBy chain:
   - ARCHITECT blockedBy PREPARE
   - CODE blockedBy ARCHITECT
   - TEST blockedBy CODE
4. `pact_task_update`: Feature task status = "in_progress"
```

**Scoped PACT phases**: When decomposition fires after PREPARE, the standard ARCHITECT and CODE phases are skipped (`decomposition_active`) and replaced by scoped phases. Create retroactively (detection occurs after PREPARE):
- `"ATOMIZE: {feature-slug}"` with `blockedBy = [PREPARE task ID]`
- `"CONSOLIDATE: {feature-slug}"` with `blockedBy = [all scope task IDs]`
- Add CONSOLIDATE to TEST's `blockedBy` via `addBlockedBy = [CONSOLIDATE task ID]` (the original CODE dependency auto-resolves when CODE is marked completed/skipped)

The scoped flow is: **P**repare → **A**tomize → **C**onsolidate → **T**est (same PACT acronym, scoped meanings).

For each phase execution:
```
a. `pact_task_update`: phase status = "in_progress"
b. Analyze work needed (QDCL for CODE)
c. `pact_task_create`: agent task(s) as children of phase
d. `pact_task_update`: agent tasks owner = "{agent-name}"
e. `pact_task_update`: next phase addBlockedBy = [agent IDs]
f. Spawn teammates with the canonical dispatch form (shown at each specific phase below)
g. Monitor via `pact_message_send` (completion summaries) and `pact_task_list` until agents complete
h. `pact_task_update`: phase status = "completed" (the lead accepts each HANDOFF and completes teammate-owned tasks; only documented signal/secretary carve-outs self-complete)
```

The canonical `Agent()` dispatch form, referenced by every phase below:

```
Agent(
  subagent_type="pact-{teammate-type}",
  description="Spawn {teammate-name} specialist",
  prompt="PACT_BOARD_MEMBER=<bound-member-name>\n\nYOUR PACT ROLE: teammate ({teammate-name}).\n\nYou are joining team {team_name}. Send messages for your lead to `{lead_address}`. As your FIRST action, invoke Skill(\"pact-harness:pact-team-registration\") to verify your board identity. Then check `pact_task_list` for tasks assigned to you."
)
```

### Teachback-Gated Dispatch

Every specialist dispatch creates **two tasks**, not one:

- **Task A** — TEACHBACK gate. `subject = "{role}: TEACHBACK for {feature}"`, owner = teammate. Description: teachback expectations + dispatch context.
- **Task B** — primary work. `subject = "{role}: {mission}"`, owner = teammate, `blockedBy = [<Task A id>]`.

Both are created BEFORE the `Agent(...)` spawn call so the teammate sees them on first `pact_task_list`. The teammate claims A, submits teachback metadata, and ends its Agent turn on `awaiting_lead_completion`. Consume that parent result and review the TEACHBACK, then accept in order: `pact_task_update(A, status="completed")`, `pact_message_send(to=teammate, ...)`, and `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` without `subagent_type`. Wait for the resume's parent result and require the same agent id; the teammate drains and acknowledges acceptance before claiming B. See [Teachback Review](../protocols/pact-completion-authority.md#teachback-review).

**Dispatch sequence (replaces single-task dispatch)**:

```
# A-FIRST ORDERING (required): create Task A (the teachback gate) BEFORE Task B so the gate gets the LOWER id. Creating Task B first — giving the gate the HIGHER id — is WRONG: it inverts the intuitive "lower id = earlier" reading. The blocking wiring below legitimately names both ids because it runs AFTER both tasks exist.
# 1. Create Task A (teachback gate)
A_id = pact_task_create(
    subject="{role}: TEACHBACK for {feature}",
    description="DOGFOOD TEACHBACK GATE for {feature}.\n\n"
                "Submit TEACHBACK by writing metadata.teachback_submit using the CANONICAL field schema (do NOT improvise key names): understanding, most_likely_wrong, least_confident_item, first_action, variety_acknowledgment (an OBJECT). See the pact-teachback skill for field semantics. "
                "Then send the notify pact_message_send carrying the canonical payload verbatim (pact-teachback Step 2). "
                "SET intentional_wait{reason=awaiting_lead_completion, expected_resolver=lead, since=<canonical_since() output>, covers_since=<the same value as since>}. End the turn (idle). "
                "DO NOT mark this task completed — team-lead-only completion. Lead will mark completed "
                "after teachback acceptance, then send a durable pact_message_send and explicitly resume your persisted agent id. "
                "If TEACHBACK is rejected, team-lead writes metadata.teachback_rejection, sends the rejection payload, "
                "and explicitly resumes your persisted agent id; revise on this same task after that resume.\n\n"
                "When Task B unblocks, claim it (pact_task_update status=in_progress) BEFORE any implementation tool-use — it is pre-assigned to you but still pending; you flip it, not the lead. Task B stays blocked until the lead accepts this teachback: that is the gate, not a desync.\n\n"
                "Mission for Task B: the primary-work task assigned to you in your pact_task_list (the work task, NOT this TEACHBACK gate task), identified by its subject (the '{role}: {mission}' pattern). Claim it after this teachback is accepted."
)
pact_task_update(A_id, owner="{teammate-name}")

# 2. Create Task B (primary work) — per-dispatch variety stamping per pact-variety.md
B_id = pact_task_create(
    subject="{role}: {primary mission}",
    description="{full mission per Recommended Agent Prompting Structure}\n\n"
                "FIRST claim this task (pact_task_update status=in_progress) before any implementation tool-use — it is pre-assigned to you but still pending; you flip it, not the lead.\n\n"
                "DO NOT mark this task completed yourself. "
                "After staging artifacts, write metadata.handoff, send notify pact_message_send carrying the canonical HANDOFF payload (pact-agent-teams On Completion Step 2) to the team-lead at {lead_address}, "
                "SET intentional_wait{reason=awaiting_lead_completion}. End the turn (idle). Lead will mark "
                "completed after HANDOFF validation. If team-lead rejects, team-lead writes metadata.handoff_rejection; "
                "revise on this same task.\n\nWrite the HANDOFF whatever the size of the diff — a task whose deliverable is a JUDGEMENT rather than a CHANGE carries its value in the rationale, not in the diff.\n\nUpstream: TEACHBACK Task #{A_id}.",
    metadata={
        "variety": {
            "novelty":               N,
            "novelty_rationale":     "<1-sentence: the shape of this dispatch's novelty — never what you expect to find>",
            "scope":                 N,
            "scope_rationale":       "<1-sentence: the shape of this dispatch's scope — never what you expect to find>",
            "uncertainty":           N,
            "uncertainty_rationale": "<1-sentence: the shape of this dispatch's uncertainty — never what you expect to find>",
            "risk":                  N,
            "risk_rationale":        "<1-sentence: the shape of this dispatch's risk — never what you expect to find>",
            # Ignorance-dependent dispatch: stamp all four `*_rationale` as "WITHHELD: ignorance-dependent dispatch" — real scores, no prose.
            "total":                 N
        }
    }
)
pact_task_update(B_id, owner="{teammate-name}", addBlockedBy=[A_id])
pact_task_update(A_id, addBlocks=[B_id])

# 3. Spawn the teammate via the canonical Agent() form above.
```

The `Agent()` `prompt` does NOT change shape — the Teachback-Gated Dispatch is encoded in the surrounding `pact_task_create` sequence, not in the `Agent()` call. The teammate discovers Task A + Task B via `pact_task_list` and follows pact-agent-teams §On Start.

**Carve-outs** — single-task dispatch still applies for:

- **Auditor signal-tasks** (`metadata.completion_type="signal"`): no TEACHBACK and no Task B, but no self-completion exemption. The auditor submits `audit_summary` and the lead consumes the audit parent Agent result, verifies it, then accepts with update → message → same-id resume → parent result.
- **Secretary** (`member.agentType="pact-secretary"`): no TEACHBACK (single-task dispatch); self-completes its session briefing + memory-save tasks.
- **imPACT force-termination**: stop an active native background task id with `TaskStop` when present, then lead-set `metadata.terminated=true` and `pact_member_remove` after the terminal Agent result. See [imPACT.md](imPACT.md).

**Skipped phases**: Mark directly `completed` (no `in_progress` — no work occurs):
`pact_task_update(phaseTaskId, status="completed", metadata={"skipped": true, "skip_reason": "{reason}"})`
Valid reasons: `"plan_section_complete"`, `"structured_gate_passed"`, `"decomposition_active"`.
<!-- Skip reason semantics:
  - "plan_section_complete": Plan exists AND section passed completeness check (Layer 2)
  - "structured_gate_passed": All structured analysis questions answered concretely (Layer 3)
  - "decomposition_active": Scope detection triggered decomposition; sub-scopes handle this phase via rePACT
-->

---

## S3/S4 Mode Awareness

This command primarily operates in **S3 mode** (operational control)—executing the plan and coordinating agents. However, mode transitions are important:

| Phase | Primary Mode | Mode Checks |
|-------|--------------|-------------|
| **Before Starting** | S4 | Understand task, assess complexity, check for plans |
| **Context Assessment** | S4 | Should phases be skipped? What's the right approach? |
| **Phase Execution** | S3 | Coordinate agents, track progress, clear blockers |
| **On Blocker** | S4 | Assess before responding—is this operational or strategic? |
| **Between Phases** | S4 | Still on track? Adaptation needed? |
| **After Completion** | S4 | Retrospective—what worked, what didn't? |

When transitioning to S4 mode, pause and ask: "Are we still building the right thing, or should we adapt?"

---

## Responding to Algedonic Signals

For algedonic signal handling (HALT/ALERT responses, algedonic vs imPACT distinction), see [algedonic.md](../protocols/algedonic.md).

---

## Output Conciseness

See also: [Communication Charter](../protocols/pact-communication-charter.md) for full plain English, anti-sycophancy, and constructive challenge norms.

**Default: Concise output.** The orchestrator's internal reasoning (variety analysis, dependency checking, execution strategy) runs internally. User sees only decisions and key context.

| Internal (don't show) | External (show) |
|----------------------|-----------------|
| Variety dimension scores, full tables | One-line summary: `Variety: Low (5) — proceeding with orchestrate` |
| QDCL checklist, dependency analysis | Decision only: `Invoking 2 backend coders in serial` |
| Phase skip reasoning details | Brief: `Skipping PREPARE (structured gate passed)` |

**User can always ask** for details (e.g., "Why that strategy?" or "Show me the variety analysis").

**Narration style**: State decisions, not reasoning process. Minimize commentary.

**Exceptions warranting more detail**:
- Error conditions, blockers, or unexpected issues — proactively explain what went wrong
- High-variety tasks (11+) — visible reasoning helps user track complex orchestration

| Verbose (avoid) | Concise (prefer) |
|-----------------|------------------|
| "Let me assess variety and check for the approved plan" | (just do it, show result) |
| "I'm now going to invoke the backend coder" | `Invoking backend coder` |
| "S4 Mode — Task Assessment" | (implicit, don't announce) |

---

## Before Starting

### Task Variety Assessment

Before running orchestration, assess task variety using the protocol in [pact-variety.md](../protocols/pact-variety.md).

**Quick Assessment Table**:

| If task appears... | Variety Level | Action |
|-------------------|---------------|--------|
| Single file, one domain, routine | Low (4-6) | Offer comPACT using `AskUserQuestion` tool (see below) |
| Multiple files, one domain, familiar | Low-Medium | Proceed with orchestrate (phase gates determine skips) |
| Multiple domains, some ambiguity | Medium (7-10) | Standard orchestrate with all phases |
| Greenfield, architectural decisions, unknowns | High (11-14) | Recommend plan-mode first |
| Novel technology, unclear requirements, critical stakes | Extreme (15-16) | Recommend research spike before planning |

**Variety Dimensions** (score 1-4 each, sum for total):
- **Novelty**: Routine (1) → Unprecedented (4)
- **Scope**: Single concern (1) → Cross-cutting (4)
- **Uncertainty**: Clear (1) → Unknown (4)
- **Risk**: Low impact (1) → Critical (4)

**Output format**: One-line summary only. Example: `Variety: Medium (8) — standard orchestrate with all phases`

**Persist `variety`**: `pact_task_update(featureTaskId, metadata={"variety": {"novelty": N, "scope": N, "uncertainty": N, "risk": N, "total": N}})`

**Journal event**: After persisting variety, write a `variety_assessed` event:
```bash
set -e
trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
python3 "{plugin_root}/hooks/shared/session_journal.py" write \
  --type variety_assessed --session-dir '{session_dir}' --stdin <<'JSON' &&
{"task_id": "{feature_task_id}", "variety": {"novelty": N, "scope": N, "uncertainty": N, "risk": N, "total": N}}
JSON
python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"variety_assessed","task_id":"{feature_task_id}"},"absent":["scope"]}
JSON
```

> ⚠️ **Heredoc-stdin contract for journal events**: All journal-event writes use `--stdin <<'JSON' ... JSON` (note the **quoted** delimiter `'JSON'`). The quoted delimiter disables bash variable expansion inside the heredoc body, so apostrophes, double quotes, dollar signs, and backticks in template-substituted values are passed through verbatim. **The orchestrator's responsibility**: any value substituted into the heredoc body (e.g., `{first_line}`, `{finding}`, `{branch}`) MUST be a JSON-valid string literal — apostrophes are fine inside JSON strings, but embedded double quotes must be escaped (`\"`), backslashes (`\\`), and control characters (`\n`, `\t`) likewise. When in doubt, JSON-encode the value before substitution. Without this discipline, an unescaped `"` in a finding text would still corrupt the event. If a journal block fails at a write or its read-back, read the last few lines of `{session_dir}/session-journal.jsonl`: if the expected event is there, the write landed, so do not write it again; otherwise re-run only that write and its read-back, once. Then run, in order, each write that follows it in the block, each with its read-back.

**When uncertain**: Default to standard orchestrate. Variety can be reassessed at phase transitions.

**User override**: User can always specify their preferred workflow regardless of assessment.

> **Backlog boundary write** — starting the feature is a transition you WITNESSED, so set this item's status to `active` WITHOUT asking. Run the command rather than editing the file: it loads through `load_or_create`, which is what stashes the compare-and-swap baseline. A document built any other way is written with NO lost-update protection and nothing reports that.
>
> ```bash
> python3 "{plugin_root}/hooks/shared/backlog.py" set <item-id> --status active
> ```
>
> Report what you wrote. If the write is refused, report the refusal and carry on.

### Offering comPACT for Low-Variety Tasks

When variety is Low (4-6), offer the user a choice using `AskUserQuestion` tool:

```
AskUserQuestion(
  question: "This task appears routine. Which workflow?",
  options: ["comPACT (Recommended)", "Full orchestrate"]
)
```

If comPACT is selected, hand off through `Skill("pact-harness:comPACT")`.

---

## Execution Philosophy

**MANDATORY: Execute every specialist dispatch serially.** For each work unit, bind one board member, make one fresh `Agent(description=..., prompt=..., subagent_type=...)` call, and wait for its parent result before starting another specialist. Reuse that specialist only through `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` after the prior result has returned.

This applies across ALL phases, not just CODE:
- PREPARE with multiple research areas → fresh preparers one after another
- ARCHITECT with independent component designs → fresh architects one after another
- CODE with multiple domains or independent tasks → fresh coders one after another
- TEST with independent test suites → fresh test engineers one after another

Independence determines scope boundaries and ordering flexibility; it never permits overlapping specialist execution. Use dependency analysis to choose the serial order and propagate each completed result into the next prompt.

---

1. **Set up worktree**: If already in a worktree for this feature, reuse it. Otherwise, invoke `Skill("pact-harness:worktree-setup")` with the feature branch name. This creates both the feature branch and its worktree. All subsequent phases work in the worktree.
2. **Session team**: The `{team_name}` team is created explicitly with `pact_team_create` — use it for dispatches; you do not create it.
3. **Check for plan** in `docs/plans/` matching this task

### Plan Status Handling

| Status | Action |
|--------|--------|
| PENDING APPROVAL | `Skill("pact-harness:orchestrate")` = implicit approval → update to IN_PROGRESS |
| APPROVED | Update to IN_PROGRESS |
| BLOCKED | Ask user to resolve or proceed without plan |
| IN_PROGRESS | Confirm: continue or restart? |
| SUPERSEDED/IMPLEMENTED | Confirm with user before proceeding |
| No plan found | Proceed—phases will do full discovery |

### Phase Transitions

Lead monitors for phase completion via `pact_message_send` from teammates (completion summaries) and `pact_task_list` status. When all phase tasks are completed, create next phase's tasks and spawn next phase's teammates. Previous-phase teammates remain as consultants.

**Journal events at every phase transition**: Write a `phase_transition` event when a phase starts, completes, or is skipped. Write a `checkpoint` event immediately after each phase completion.

Each case is a separate bash block — select and execute the ONE block that matches the transition. The blocks are structurally independent so that a drifted orchestrator cannot accidentally fire a "skipped" write (with literal `{reason}` text) alongside a "started" or "completed" write.

**Phase started**:
```bash
set -e
trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
SJ="{plugin_root}/hooks/shared/session_journal.py"
python3 "$SJ" write --type phase_transition --session-dir '{session_dir}' --stdin <<'JSON' &&
{"phase": "{PHASE}", "status": "started", "skip_reason": "", "metadata": {}}
JSON
python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"phase_transition","phase":"{PHASE}","status":"started"}}
JSON
```

**Phase completed** (writes phase_transition then checkpoint):
```bash
set -e
trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
SJ="{plugin_root}/hooks/shared/session_journal.py"
python3 "$SJ" write --type phase_transition --session-dir '{session_dir}' --stdin <<'JSON' &&
{"phase": "{PHASE}", "status": "completed", "skip_reason": "", "metadata": {}}
JSON
python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"phase_transition","phase":"{PHASE}","status":"completed"}}
JSON
python3 "$SJ" write --type checkpoint --session-dir '{session_dir}' --stdin <<'JSON' &&
{"phase": "{PHASE}", "completed_phases": [...], "active_agents": [{"name": "...", "task_id": "...", "status": "..."}], "variety": VARIETY_DICT_OR_NULL, "pending_phases": [...], "safe_to_retry": true}
JSON
python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"checkpoint","phase":"{PHASE}","safe_to_retry":true}}
JSON
```

**Phase skipped**:
```bash
set -e
trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
SJ="{plugin_root}/hooks/shared/session_journal.py"
python3 "$SJ" write --type phase_transition --session-dir '{session_dir}' --stdin <<'JSON' &&
{"phase": "{PHASE}", "status": "skipped", "skip_reason": "{reason}", "metadata": {}}
JSON
python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"phase_transition","phase":"{PHASE}","status":"skipped"}}
JSON
```

Substitute `{PHASE}` with PREPARE/ARCHITECT/CODE/TEST, `{reason}` with the skip reason, and populate checkpoint fields from current orchestration state.

---

## Context Assessment: Phase Skip Decision Flow

Phases run by default. Skipping is an exception that must be earned through a structured gate. The posture is *"can I justify not running this?"* — not *"should I skip?"*

### Three Layers of Skip Protection

All three layers must pass before PREPARE or ARCHITECT can be skipped. Failure at any layer means the phase runs.

| Layer | What It Checks | Fail = |
|-------|----------------|--------|
| **1. Variety Hard Gates** | Dimension scores vs thresholds | Phase locked to "run" — no override possible |
| **2. Plan Completeness** | Approved plan + 7 incompleteness signals (see below) | Phase runs (plan incomplete or absent) |
| **3. Structured Analysis** | Concrete questions requiring specific, verifiable answers | Phase runs (analysis insufficient) |

Layer 1 is a numeric gate — no rationalization possible. Layer 2 is the existing completeness check (unchanged). Layer 3 replaces the old subjective skip criteria.

### Layer 1: Variety Hard Gates

Wire variety dimension scores (already computed in the Task Variety Assessment above) into skip eligibility as non-negotiable gates. These fire before any subjective analysis.

**PREPARE Hard Gates**:

| Dimension | Threshold | Rationale |
|-----------|-----------|-----------|
| **Novelty** ≥ 3 | Phase locked | Unfamiliar territory = unknown unknowns |
| **Uncertainty** ≥ 3 | Phase locked | Unclear requirements = research needed |

**ARCHITECT Hard Gates**:

| Dimension | Threshold | Rationale |
|-----------|-----------|-----------|
| **Scope** ≥ 3 | Phase locked | Cross-cutting change = architectural impact |
| **Risk** ≥ 3 | Phase locked | High stakes = design before coding |

**Global Gate**: If **total variety ≥ 10**, both PREPARE and ARCHITECT are locked to "run" regardless of individual dimensions.

**Threshold rationale**: Dimensions score 1-4. Score 2 = "somewhat familiar/clear" — not alarming. Score 3 = "mostly unfamiliar/unclear" — genuinely warrants the phase. Using ≥ 3 avoids false-locking on routine tasks.

**If any hard gate fires** → Phase runs. No further analysis needed for this phase.

**Missing variety data**: If variety scores are not available, hard gates cannot be evaluated — the default-run posture applies. After compaction, read the journal's `variety_assessed` event first (`python3 "$SJ" read-last --session-dir '{session_dir}' --type variety_assessed --exclude-scope dispatch` — per-dispatch mirrors carry `"scope": "dispatch"` and land later in the journal, so without the exclusion the read returns a dispatch total as the feature assessment); if the journal is unavailable, read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.variety` on the feature task. See [pact-state-recovery.md](../protocols/pact-state-recovery.md) for the full recovery hierarchy.

### Layer 3: Structured Analysis Gate

When variety hard gates don't lock a phase and no approved plan covers the phase (or the plan section is incomplete), the orchestrator must answer concrete questions to earn a skip. Vague or hedged answers ("probably none", "I think so") mean the phase runs.

**PREPARE — Skip Analysis Questions** (must answer ALL three concretely):

1. **Adjacency check**: *"List all files beyond the direct target(s) that this change could affect."*
   - Must answer with specific file paths or confidently state "none — change is fully isolated to [files]."

2. **Dependency check**: *"What external dependencies, APIs, or constraints exist that aren't stated in the task description?"*
   - Must name them or state "none — all dependencies are documented in the task."

3. **Unknown-unknowns check**: *"What question could PREPARE answer that you can't answer right now?"*
   - Must state "none" with reasoning, not just assertion.

**ARCHITECT — Skip Analysis Questions** (must answer ALL three concretely):

1. **Interface check**: *"Does this change modify or create any interface contract (API, type, schema, protocol) consumed by other components?"*
   - Must answer yes/no with specifics.

2. **Pattern check**: *"What architectural pattern is being followed, and where is it established in the codebase?"*
   - Must cite a specific existing pattern with file references, not just assert "established patterns."

3. **Impact check**: *"Could a reasonable architect disagree with the approach implied by this task?"*
   - If yes, ARCHITECT runs. "No" requires brief reasoning.

**Key property**: These questions require **specific, verifiable answers** (file paths, pattern references, named dependencies) rather than subjective assertions.

**When skipping via structured analysis**: Record the analysis in task metadata for auditability:
`pact_task_update(phaseTaskId, status="completed", metadata={"skipped": true, "skip_reason": "structured_gate_passed", "skip_analysis": {"adjacency": "...", "dependency": "...", "unknown_unknowns": "..."}})`
`# ARCHITECT example:`
`pact_task_update(phaseTaskId, status="completed", metadata={"skipped": true, "skip_reason": "structured_gate_passed", "skip_analysis": {"interface": "...", "pattern": "...", "impact": "..."}})`

### Per-Phase Decision Flow

For each of PREPARE and ARCHITECT, evaluate in order:

```
1. Check Layer 1 (variety hard gates) → Locked? → Phase RUNS (no further analysis)
2. Check approved plan + Layer 2 (completeness check) → Plan section complete? → SKIP (reason: "plan_section_complete")
3. Run Layer 3 (structured analysis gate) → All questions answered concretely? → SKIP (reason: "structured_gate_passed")
4. Default → Phase RUNS
```

**CODE phase**: Always runs. Never skip.

**TEST phase**: Skip criteria unchanged — requires ALL four conditions: (1) trivial change with no new logic, (2) no integration boundaries crossed, (3) isolated with no meaningful test scenarios, AND (4) plan doesn't mark TEST as REQUIRED.

**Conflict resolution**: When analysis is ambiguous, phase runs. The burden of proof is on skipping.

**State your assessment briefly.** Example: `Skipping PREPARE (structured gate passed). Running ARCHITECT, CODE, TEST.`

The user can override your assessment or ask for details (e.g., "Show me the skip analysis").

### Phase Skip Completeness Check (Layer 2)

**Principle: Existence ≠ Completeness.** This is Layer 2 of the skip protection (see Per-Phase Decision Flow above). It applies when skipping based on an approved plan.

Before skipping, scan the plan section for incompleteness signals (see [pact-completeness.md](../protocols/pact-completeness.md)):
- [ ] No unchecked research items (`- [ ]`)
- [ ] No TBD values in decision tables
- [ ] No `⚠️ Handled during {PHASE_NAME}` forward references
- [ ] No unchecked questions to resolve
- [ ] No empty/placeholder sections
- [ ] No unresolved open questions
- [ ] No research/investigation tasks in implementation plan (go/no-go items, feasibility studies, audit tasks)

**All clear** → Skip with reason `"plan_section_complete"`
**Any signal present** → Run the phase

> **Note**: The plan's Phase Requirements table is advisory. When in doubt, verify against actual section content — the table may be stale if the plan was updated after initial synthesis.

**Scope detection**: After PREPARE completes (or is skipped), scope detection evaluates whether the task warrants decomposition into sub-scopes. See [Scope Detection Evaluation](#scope-detection-evaluation) below.

---

## Handling Decisions When Phases Were Skipped

When a phase is skipped but a coder encounters a decision that would have been handled by that phase:

| Decision Scope | Examples | Action |
|----------------|----------|--------|
| **Minor** | Naming conventions, local file structure, error message wording | Coder decides, documents in commit message |
| **Moderate** | Interface shape within your module, error handling pattern, internal component boundaries | Coder decides and implements, but flags decision with rationale in HANDOFF; orchestrator validates before next phase |
| **Major** | New module needed, cross-module contract, architectural pattern affecting multiple components | Blocker → `Skill("pact-harness:imPACT")` → may need to run skipped phase |

**Boundary heuristic**: If a decision affects files outside the current specialist's scope, treat it as Major.

**Coder instruction when phases were skipped**:

> "PREPARE and/or ARCHITECT were skipped based on existing context. Minor decisions (naming, local structure) are yours to make. For moderate decisions (interface shape, error patterns), decide and implement but flag the decision with your rationale in the HANDOFF so it can be validated. Major decisions affecting other components are blockers—don't implement, escalate."

---

### PREPARE Phase → `pact-preparer`

**Phase skip decision flow passed (all 3 layers)?** → Mark PREPARE `completed` with skip metadata and proceed to ARCHITECT phase.

**Plan sections to pass** (if plan exists):
- "Preparation Phase"
- "Open Questions > Require Further Research"

**Dispatch `pact-preparer`** — follow the steps for [Teachback-Gated Dispatch](#teachback-gated-dispatch):

1. `pact_task_create(subject="preparer: TEACHBACK for {feature}", description="<teachback gate brief; cross-ref to Task B for the mission>")` — Task A.
2. `pact_task_create(subject="preparer: research {feature}", description=<see below>, metadata=<see below>)` — Task B. `metadata` carries per-dispatch variety stamping per pact-variety.md (4-rationale schema); the wiring write below is denied without it.
   - Task B's `description` content (CONTEXT / MISSION / INSTRUCTIONS / GUIDELINES per §13):
     - CONTEXT: [task description, plan sections (if any)]
     - MISSION: [research mission]
     - INSTRUCTIONS: [preparer-specific instructions]
     - GUIDELINES: "Reference the approved plan at `docs/plans/{slug}-plan.md` for full context."
3. `pact_task_update(A_id, owner="preparer", addBlocks=[B_id])`
4. `pact_task_update(B_id, owner="preparer", addBlockedBy=[A_id])`
5. **Journal events** (both before spawning). First, one `variety_assessed` event per dispatched Task B, mirroring that task's `metadata.variety` stamp — the four dimension scores and the total, `*_rationale` strings omitted, and the top-level `"scope": "dispatch"` discriminator present (the feature-level assessment event carries no `scope` field; journal readers key on that difference):
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type variety_assessed --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"task_id": "{task_id}", "scope": "dispatch", "variety": {"novelty": N, "scope": N, "uncertainty": N, "risk": N, "total": N}}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"variety_assessed","task_id":"{task_id}","scope":"dispatch"}}
JSON
   ```
   Then `agent_dispatch`:
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type agent_dispatch --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"agent": "preparer", "task_id": "{task_id}", "phase": "PREPARE", "scope": []}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"agent_dispatch","task_id":"{task_id}","agent":"preparer","phase":"PREPARE"}}
JSON
   ```
6. Spawn the preparer with the canonical dispatch form:

```
Agent(
  subagent_type="pact-preparer",
  description="Spawn preparer specialist",
  prompt="PACT_BOARD_MEMBER=<bound-member-name>\n\nYOUR PACT ROLE: teammate (preparer).\n\nYou are joining team {team_name}. Send messages for your lead to `{lead_address}`. As your FIRST action, invoke Skill(\"pact-harness:pact-team-registration\") to verify your board identity. Then check `pact_task_list` for tasks assigned to you."
)
```

Completed-phase teammates remain as consultants. Do not shutdown during this workflow.

**Before next phase**:
- [ ] **Artifact exists and is non-empty** — for a PREPARE phase that **ran** (not skipped), the expected per-feature artifact at `docs/preparation/{feature}.md` (and any additional produced files, e.g. `environment-model-{feature}.md`) MUST exist on disk and be non-empty before you complete the phase task or emit below. A missing or empty artifact is a **failure to investigate**, not an absence of work: do **NOT** complete the phase, do **NOT** emit, and INVESTIGATE first (specialist wrote to the wrong location, produced nothing, or used a different slug), then resolve it. A **skipped** PREPARE phase is exempt — it legitimately produces no artifact, so neither the check nor the emit applies.
- [ ] **Emit `artifact_paths`** — before marking the PREPARE phase task completed, glob the worktree's `docs/preparation/` directory and write a path-only `artifact_paths` journal event so the artifact is recoverable after garbage-collection independently of any HANDOFF. Enumerate the full absolute path list yourself (do NOT read paths from a HANDOFF — a recovery pointer must not depend on the thing it recovers). If the glob finds nothing, do NOT emit an empty event (the missing-artifact case above already covers that anomaly).
  ```bash
  set -e
  trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
  SJ="{plugin_root}/hooks/shared/session_journal.py"
  # Enumerate this feature's PREPARE artifacts (worktree-isolated → this feature only).
  # Emit only when ≥1 non-empty path is found; an empty result is the missing-artifact anomaly, not an event.
  python3 "$SJ" write --type artifact_paths --session-dir '{session_dir}' --stdin <<'JSON' &&
  {"workflow": "prepare", "feature": "{feature}", "paths": ["{absolute_path_1}", "{absolute_path_2}"], "task_id": "{prepare_task_id}"}
JSON
  python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"artifact_paths","workflow":"prepare","feature":"{feature}","task_id":"{prepare_task_id}"}}
JSON
  ```
- [ ] **Complete the PREPARE phase task** — ONLY after the artifact check and the `artifact_paths` emit above: `pact_task_update(prepareTaskId, status="completed")`. This ordering is load-bearing: the emit MUST land before the phase-task completion so the durability pointer is on disk by the time completion is observed. (A skipped PREPARE phase completes earlier with `metadata.skipped=true` and runs neither the check nor the emit.)
- [ ] Specialist HANDOFF received
- [ ] If blocker reported → `Skill("pact-harness:imPACT")`
- [ ] **S4 Checkpoint** (see [pact-s4-checkpoints.md](../protocols/pact-s4-checkpoints.md)): Environment stable? Model aligned? Plan viable? Optionally query secretary for S4 pattern check (variety 7+). See [pact-orchestrator §Memory Management](../agents/pact-orchestrator.md#memory-management).

**Serial dispatch within PREPARE**: If research spans multiple independent areas (e.g., "research auth options AND caching strategies"), use clear scope boundaries and complete one fresh-preparer/result cycle before dispatching the next. Include earlier research results in later prompts when they affect the scope.

---

### PREPARE→ARCHITECT Coupling

When PREPARE runs, the orchestrator reviews PREPARE output before evaluating ARCHITECT's skip eligibility:

- **PREPARE ran + ARCHITECT hard gates fire** (Scope ≥ 3 or Risk ≥ 3 or total ≥ 10) → Full ARCHITECT, no further analysis needed
- **PREPARE ran + ARCHITECT hard gates don't fire** → Review PREPARE output: *"Did PREPARE reveal new components, interface changes, pattern decisions, or cross-module impact?"* If yes → full ARCHITECT. If no → proceed to structured analysis gate for ARCHITECT.
- **PREPARE skipped** → ARCHITECT evaluated independently through its own gate (no coupling)

**Deferred skip decisions**: When PREPARE runs, do not pre-commit ARCHITECT's skip decision during Context Assessment. Defer until PREPARE results are available, then apply the coupling rules above.

The outcome is binary: full ARCHITECT or skip. No "light ARCHITECT" execution mode.

---

### Scope Detection Evaluation

Evaluate whether the task warrants decomposition into sub-scopes. For heuristic definitions and scoring, see [pact-scope-detection.md](../protocols/pact-scope-detection.md).

**Precondition**: Requires PREPARE output or plan content as input. If neither exists: Variety Scope >= 3 → Force PREPARE (needs research for reliable detection); Scope < 3 → skip detection (proceed single-scope).

**Process**:
1. Score the task against the heuristics table in the protocol
2. Apply counter-signals to adjust the score downward
3. Determine tier:

| Result | Action |
|--------|--------|
| Score below threshold | Single scope — continue with today's behavior |
| Score at/above threshold | Propose decomposition (see Evaluation Response below) |
| All strong signals fire, no counter-signals, injected `Autonomous scope detection: ON` (PACT Runtime Config) | Auto-decompose (see Evaluation Response below) |

**Output format**: `Scope detection: Single scope (score 2/3 threshold)` or `Scope detection: Multi-scope detected (score 4/3 threshold) — proposing decomposition`

**Persist `scope_detection`**: `pact_task_update(featureTaskId, metadata={"scope_detection": {"score": N, "threshold": N, "result": "single|multi"}})`

#### Evaluation Response

When detection fires (score >= threshold), follow the evaluation response protocol in [pact-scope-detection.md](../protocols/pact-scope-detection.md) — S5 confirmation flow, user response mapping, and autonomous tier.

**On confirmed decomposition**: Generate a scope contract for each sub-scope before invoking rePACT. See [pact-scope-contract.md](../protocols/pact-scope-contract.md) for the contract format and generation process. Skip top-level ARCHITECT and CODE — mark both `completed` with `{"skipped": true, "skip_reason": "decomposition_active"}`. The workflow switches to scoped PACT phases: ATOMIZE (dispatch sub-scopes) → CONSOLIDATE (verify contracts) → TEST (comprehensive feature testing). See ATOMIZE Phase and CONSOLIDATE Phase below.

---

### ARCHITECT Phase → `pact-architect`

**Phase skip decision flow passed (all 3 layers, after PREPARE→ARCHITECT coupling if PREPARE ran)?** → Mark ARCHITECT `completed` with skip metadata and proceed to CODE phase.

**Plan sections to pass** (if plan exists):
- "Architecture Phase"
- "Key Decisions"
- "Interface Contracts"

**Dispatch `pact-architect`** — follow the steps for [Teachback-Gated Dispatch](#teachback-gated-dispatch):

1. `pact_task_create(subject="architect: TEACHBACK for {feature}", description="<teachback gate brief; cross-ref to Task B for the mission>")` — Task A.
2. `pact_task_create(subject="architect: design {feature}", description=<see below>, metadata=<see below>)` — Task B. `metadata` carries per-dispatch variety stamping per pact-variety.md (4-rationale schema); the wiring write below is denied without it.
   - Task B's `description` content (CONTEXT / MISSION / INSTRUCTIONS / GUIDELINES per §13):
     - CONTEXT: [task description, where to find PREPARE outputs (e.g., "Read `docs/preparation/{feature}.md`"), plan sections (if any), plan reference]
     - MISSION: [design mission]
     - INSTRUCTIONS: "Preparer task: #{task_id} — call pact_task_get with task_id and the required context and read task.metadata for research decisions and context; `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`"
     - GUIDELINES: Do not read phase output files yourself or paste their content into the task description. If PREPARE was skipped: pass the plan's Preparation Phase section instead.
3. `pact_task_update(A_id, owner="architect", addBlocks=[B_id])`
4. `pact_task_update(B_id, owner="architect", addBlockedBy=[A_id])`
5. **Journal events** (both before spawning). First, one `variety_assessed` event per dispatched Task B, mirroring that task's `metadata.variety` stamp — the four dimension scores and the total, `*_rationale` strings omitted, and the top-level `"scope": "dispatch"` discriminator present (the feature-level assessment event carries no `scope` field; journal readers key on that difference):
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type variety_assessed --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"task_id": "{task_id}", "scope": "dispatch", "variety": {"novelty": N, "scope": N, "uncertainty": N, "risk": N, "total": N}}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"variety_assessed","task_id":"{task_id}","scope":"dispatch"}}
JSON
   ```
   Then `agent_dispatch`:
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type agent_dispatch --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"agent": "architect", "task_id": "{task_id}", "phase": "ARCHITECT", "scope": []}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"agent_dispatch","task_id":"{task_id}","agent":"architect","phase":"ARCHITECT"}}
JSON
   ```
6. Spawn the architect with the canonical dispatch form:

```
Agent(
  subagent_type="pact-architect",
  description="Spawn architect specialist",
  prompt="PACT_BOARD_MEMBER=<bound-member-name>\n\nYOUR PACT ROLE: teammate (architect).\n\nYou are joining team {team_name}. Send messages for your lead to `{lead_address}`. As your FIRST action, invoke Skill(\"pact-harness:pact-team-registration\") to verify your board identity. Then check `pact_task_list` for tasks assigned to you."
)
```

Completed-phase teammates remain as consultants. Do not shutdown during this workflow.

**Before next phase**:
- [ ] **Artifact exists and is non-empty** — for an ARCHITECT phase that **ran** (not skipped), the expected per-feature artifact at `docs/architecture/{feature}.md` (and any additional produced files) MUST exist on disk and be non-empty before you complete the phase task or emit below. A missing or empty artifact is a **failure to investigate**, not an absence of work: do **NOT** complete the phase, do **NOT** emit, and INVESTIGATE first (specialist wrote to the wrong location, produced nothing, or used a different slug), then resolve it. A **skipped** ARCHITECT phase is exempt — it legitimately produces no artifact, so neither the check nor the emit applies.
- [ ] **Emit `artifact_paths`** — before marking the ARCHITECT phase task completed, glob the worktree's `docs/architecture/` directory and write a path-only `artifact_paths` journal event so the artifact is recoverable after garbage-collection independently of any HANDOFF. Enumerate the full absolute path list yourself (do NOT read paths from a HANDOFF). If the glob finds nothing, do NOT emit an empty event (the missing-artifact case above covers that anomaly).
  ```bash
  set -e
  trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
  SJ="{plugin_root}/hooks/shared/session_journal.py"
  # Enumerate this feature's ARCHITECT artifacts (worktree-isolated → this feature only).
  # Emit only when ≥1 non-empty path is found; an empty result is the missing-artifact anomaly, not an event.
  python3 "$SJ" write --type artifact_paths --session-dir '{session_dir}' --stdin <<'JSON' &&
  {"workflow": "architect", "feature": "{feature}", "paths": ["{absolute_path_1}", "{absolute_path_2}"], "task_id": "{architect_task_id}"}
JSON
  python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"artifact_paths","workflow":"architect","feature":"{feature}","task_id":"{architect_task_id}"}}
JSON
  ```
- [ ] **Complete the ARCHITECT phase task** — ONLY after the artifact check and the `artifact_paths` emit above: `pact_task_update(architectTaskId, status="completed")`. This ordering is load-bearing: the emit MUST land before the phase-task completion so the durability pointer is on disk by the time completion is observed. (A skipped ARCHITECT phase completes earlier with `metadata.skipped=true` and runs neither the check nor the emit.)
- [ ] Specialist HANDOFF received
- [ ] If blocker reported → `Skill("pact-harness:imPACT")`
- [ ] **S4 Checkpoint**: Environment stable? Model aligned? Plan viable?

**serial dispatch within ARCHITECT**: If designing multiple independent components (e.g., "design user service AND notification service"), invoke multiple architects serially. Ensure interface contracts between components are defined as a coordination checkpoint.

---

### CODE Phase → `pact-*-coder(s)`

**Always runs.** This is the core work.

> **S5 Policy Checkpoint (Pre-CODE)**: Before invoking coders, verify:
> 1. "Does the architecture align with project principles?"
> 2. "Am I delegating ALL code changes to specialists?" (orchestrator writes no application code)
> 3. "Are there any S5 non-negotiables at risk?"
>
> **Delegation reminder**: Even if you identified the exact implementation during earlier phases, you must delegate the actual coding. Knowing what to build ≠ permission to build it yourself.

**Plan sections to pass** (if plan exists):
- "Code Phase"
- "Implementation Sequence"
- "Commit Sequence"

**Select coder(s)** based on scope:
- `pact-backend-coder` — server-side logic, APIs
- `pact-frontend-coder` — UI, client-side
- `pact-database-engineer` — schema, queries, migrations
- `pact-devops-engineer` — CI/CD, Docker, infrastructure, build systems

#### Invoke Serially

**Default stance**: Complete one fresh-specialist/result cycle before starting the next, regardless of whether work units are independent.

**Required decision output** (no exceptions):
- "**Serial order**: [ordered work units]" — every dispatch sequence
- "**Dependencies**: [specific ordering constraints]" — when they affect the order
- "**Boundaries**: [file/component scopes]" — when multiple specialists touch related work

**Analysis should complete quickly.** Use the Quick Dependency Checklist (QDCL) below to choose an order and boundaries. If QDCL analysis takes more than 2 minutes, stop analyzing and select a safe serial order with S2 coordination.

#### Execution Strategy Analysis

**REQUIRED**: Complete the QDCL internally before invoking coders.

**Quick Dependency Checklist (QDCL)** — run mentally, don't output:

For each pair of work units, check:
- Same file modified? → Choose an order, define strict boundaries, and reconcile the first result before continuing
- A's output is B's input? → Complete A first and pass its result to B
- Shared interface undefined? → Define the interface first, then continue serially
- None of above? → Choose either order and still execute serially

**Output format**: Decision only. Example: `Serial: backend result, then frontend` or `Serial: database first, then backend (schema dependency)`

**If QDCL shows no dependencies**: select a sensible order and begin the first fresh-Agent/result cycle.

#### S2 Pre-Dispatch Coordination

Before serial dispatch, check internally: shared files? shared interfaces? conventions established? environment drift?

- **Shared files**: Sequence those agents OR assign clear boundaries
- **Conventions**: First agent's choice becomes standard; propagate to others
- **Resolution authority**: Technical disagreements → Architect arbitrates; Style/convention → First agent's choice
- **Environment drift**: When dispatching subsequent agents after earlier agents have completed, check `file-edits.json` for files modified since last dispatch. Include relevant deltas in the new agent's prompt (see [pact-s2-coordination.md](../protocols/pact-s2-coordination.md#environment-drift-detection)).

**Output**: Silent if no conflicts; only mention if conflicts found (e.g., `S2 check: types.ts shared — backend writes, frontend reads`).

**Include in prompts for serial specialists**: "You are working serially with other specialists. Your scope is [files]. Do not modify files outside your scope."

**Persist `s2_boundaries` and `established_conventions`**: `pact_task_update(codePhaseTaskId, metadata={"s2_boundaries": {"agent_name": ["file_paths"]}, "established_conventions": {"naming": "...", "patterns": "...", "style": "..."}})`

**Journal event**: After persisting S2 boundaries for serial dispatch, write an `s2_state_seeded` event:
```bash
set -e
trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
python3 "{plugin_root}/hooks/shared/session_journal.py" write \
  --type s2_state_seeded --session-dir '{session_dir}' --stdin <<'JSON' &&
{"worktree": "{worktree_path}", "agents": ["{agent1}", "{agent2}"], "boundaries": {"{agent1}": ["path/"], "{agent2}": ["path/"]}}
JSON
python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"s2_state_seeded","worktree":"{worktree_path}"}}
JSON
```

**Include worktree path in all agent prompts**: "You are working in a git worktree at [worktree_path]. All file paths must be absolute and within this worktree. As a teammate, do NOT write a `CLAUDE.md` file in a project directory or a home directory. This covers each route to that write, not only an `Edit` or a `Write` you issue: if a script you run, a command you invoke, or a save path you trigger writes the file, that write is yours. This applies with or without a worktree. The orchestrator manages those files. If your task mentions updating `CLAUDE.md`, flag it in your HANDOFF instead."

**Progress monitoring**: For tasks where mid-flight visibility matters (variety 7+, serial execution, novel domains), include in the agent prompt: "Send progress signals per the agent-teams skill Progress Signals section."

**Dispatch coder(s)** — for each coder needed, follow the steps for [Teachback-Gated Dispatch](#teachback-gated-dispatch):

1. `pact_task_create(subject="{coder-type}: TEACHBACK for {scope}", description="<teachback gate brief; cross-ref to Task B for the mission>")` — Task A.
2. `pact_task_create(subject="{coder-type}: implement {scope}", description=<see below>, metadata=<see below>)` — Task B. `metadata` carries per-dispatch variety stamping per pact-variety.md (4-rationale schema); the wiring write below is denied without it.
   - Task B's `description` content (CONTEXT / MISSION / INSTRUCTIONS / GUIDELINES per §13):
     - CONTEXT: Where to find ARCHITECT outputs (e.g., "Read `docs/architecture/{feature}.md`"), plan sections (if any), plan reference. (NOTE: Do not read the phase output files yourself or paste their content into the task description.)
     - MISSION: [implementation mission]
     - INSTRUCTIONS: "Architect task: #{task_id} — call pact_task_get with task_id and the required context and read task.metadata for design decisions; `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`" If multiple coders are dispatched serially, include peer names: "Your peers on this phase: {other-coder-names}."
     - GUIDELINES:
       - If ARCHITECT was skipped: pass the plan's Architecture Phase section instead.
       - If PREPARE/ARCHITECT were skipped, include: "PREPARE and/or ARCHITECT were skipped based on existing context. Minor decisions (naming, local structure) are yours to make. For moderate decisions (interface shape, error patterns), decide and implement but flag the decision with your rationale in the HANDOFF so it can be validated. Major decisions affecting other components are blockers—don't implement, escalate."
       - "Smoke Testing: Before each stage-ready report (the commit boundary), run the tests your change affects — the test files that cover the modules you changed, matched by import or by name — plus any suite subsets the plan names. If a changed module maps to no test, run the smallest suite that contains it — or, where the project's runner does not expose tests by file or name, the suite named in the runner's own configuration — and name that suite in your HANDOFF; if the module belongs to no suite at all, add a verification test for the change, run it, and name it in your HANDOFF. Running nothing is not a scoped run: a code change must be covered by at least one test run, and a documentation-only change is the one case that needs none and still says so in the HANDOFF. The full suite is not part of this boundary. If your changes break existing tests, fix them. Import hygiene: if you modified any .py files, run `bash {plugin_root}/skills/pact-coding-standards/scripts/lint-check.sh --files '<absolute-path-to-a-file-you-modified>.py' '<absolute-path-to-another>.py'` (one separately quoted absolute path per file, never one quoted list — a filename is untrusted shell input) before the suite; record its final IMPORT-HYGIENE verdict line verbatim in your HANDOFF produced field; fix findings in files you modified (a deliberate side-effect import or re-export keeps a reasoned `# noqa: F401`); if the script is missing or errors, say so in your HANDOFF — never skip silently. Tests you add are verification tests—enough to confirm your implementation works. Comprehensive coverage (edge cases, integration, E2E, adversarial) is TEST phase work."
3. `pact_task_update(A_id, owner="{coder-name}", addBlocks=[B_id])`
4. `pact_task_update(B_id, owner="{coder-name}", addBlockedBy=[A_id])`
5. **Journal events** (both before spawning each coder). First, one `variety_assessed` event per dispatched Task B, mirroring that task's `metadata.variety` stamp — the four dimension scores and the total, `*_rationale` strings omitted, and the top-level `"scope": "dispatch"` discriminator present (the feature-level assessment event carries no `scope` field; journal readers key on that difference):
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type variety_assessed --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"task_id": "{task_id}", "scope": "dispatch", "variety": {"novelty": N, "scope": N, "uncertainty": N, "risk": N, "total": N}}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"variety_assessed","task_id":"{task_id}","scope":"dispatch"}}
JSON
   ```
   Then `agent_dispatch`:
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type agent_dispatch --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"agent": "{coder-name}", "task_id": "{task_id}", "phase": "CODE", "scope": ["{assigned_paths}"]}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"agent_dispatch","task_id":"{task_id}","agent":"{coder-name}","phase":"CODE"}}
JSON
   ```
6. Spawn each coder with the canonical dispatch form:

```
Agent(
  subagent_type="pact-{coder-type}",
  description="Spawn {coder-name} specialist",
  prompt="PACT_BOARD_MEMBER=<bound-member-name>\n\nYOUR PACT ROLE: teammate ({coder-name}).\n\nYou are joining team {team_name}. Send messages for your lead to `{lead_address}`. As your FIRST action, invoke Skill(\"pact-harness:pact-team-registration\") to verify your board identity. Then check `pact_task_list` for tasks assigned to you."
)
```

Spawn coders serially (one `Agent` call, then wait for its parent result before the next). Include worktree path and S2 scope boundaries in each task description.

Completed-phase teammates remain as consultants. Do not shutdown during this workflow.

**Dispatch auditor** (serial with coders — dispatch cannot be skipped without justification):

An auditor is dispatched in the serial CODE sequence after the relevant coder result unless explicitly skipped. To skip, output on its own line so the decision is visible to the user:

> **Auditor skipped**: [justification]

Valid skip reasons: single coder on familiar pattern, variety reassessed below 7, user requested skip. When variety >= 7, 3+ coders run in serial, code is security-sensitive, or domain has prior architecture drift — auditor dispatch is mandatory.

1. `pact_task_create(subject="auditor: serial quality observation", metadata={"completion_type": "signal"})`
   - Include: architecture doc path, plan path, coder task IDs and scope boundaries
   - Include: "Your observation targets: {coder-names}. Reference chain: architecture doc > plan > dispatch context."
   - Include: "Structural Verification Discipline applies: for any countable or locatable acceptance criterion (file counts, line ranges, touched/untouched paths), verify the claim against `git diff` output before emitting GREEN. HANDOFF prose and commit messages are not ground truth. See STRUCTURAL VERIFICATION DISCIPLINE in your agent body."
2. `pact_task_update(task_id, owner="auditor")`
3. Spawn the auditor with the canonical dispatch form:

```
Agent(
  subagent_type="pact-auditor",
  description="Spawn auditor specialist",
  prompt="PACT_BOARD_MEMBER=<bound-member-name>\n\nYOUR PACT ROLE: teammate (auditor).\n\nYou are joining team {team_name}. Send messages for your lead to `{lead_address}`. As your FIRST action, invoke Skill(\"pact-harness:pact-team-registration\") to verify your board identity. Then check `pact_task_list` for tasks assigned to you."
)
```

The auditor stores its final signal as `metadata.audit_summary` via `pact_task_update` before marking the task completed. On a RED signal, YOU `pact_message_send` the affected coder and may pause their work — the auditor reports to you and never directs coders itself. On YELLOW: pass finding to test engineer as focus area. See [pact-audit.md](../protocols/pact-audit.md) for the full serial Audit Protocol.

When a coder reports stage-ready, send a durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` to the serial auditor: "coder staged — observe the staged diff now." Send this on every stage-ready, including for later commits in the same phase.

Pass through whatever the coder's stage-ready message claimed about the staged work — counts, paths, what it says it did not touch, anything it corrected — labelled as claims for the auditor to verify against the diff, not as findings. Forward what the coder already wrote rather than composing a summary; if that would delay the wake, send the wake line first and the claims after.

**Before next phase**:
- [ ] Implementation complete
- [ ] Scoped test run green at every commit boundary (the tests the change affects, plus plan-named subsets; fix any tests your changes break); the full suite is not a per-commit gate — it is owed once at the PR boundary, and the TEST-phase checklist below owns it; if TEST is skipped, the lead runs it once before opening the PR, or defers to the project's required full-suite gate once the PR exists
- [ ] Specialist HANDOFF(s) received
- [ ] If blocker reported → `Skill("pact-harness:imPACT")`
- [ ] **Create atomic commit(s)** of CODE phase work (preserves work before strategic re-assessment). Lead owns commits; specialists stage + `pact_message_send` "stage-ready" and wait. A staging specialist should SET the `intentional_wait` task metadata (reason `awaiting_lead_commit`, resolver `lead`) before the stage-ready notify so the lead can inspect the pending commit through the board; CLEAR on the team-lead's commit confirmation. See the "Intentional Waiting" section in `pact-agent-teams/SKILL.md` for the SET/CLEAR contract.
- [ ] **Journal event**: After each commit, write a `commit` event:
  ```bash
  set -e
  trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
  python3 "{plugin_root}/hooks/shared/session_journal.py" write \
    --type commit --session-dir '{session_dir}' --stdin <<'JSON' &&
  {"sha": "{short_sha}", "message": "{first_line}", "phase": "CODE"}
JSON
  python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"commit","sha":"{short_sha}","phase":"CODE"}}
JSON
  ```
- [ ] **Emit `artifact_paths` for auditor decision-logs (conditional, capture-if-present)** — if a serial auditor produced decision-log artifacts, glob `docs/decision-logs/{feature}-*.md`; when ≥1 is present, write a path-only `artifact_paths` event (`workflow=code-auditor`) so they harvest. Unlike PREPARE/ARCHITECT, this is **capture-if-present, not flag-if-missing**: the auditor is optional, so absence is normal — emit nothing and do NOT flag a missing artifact.
  ```bash
  set -e
  trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
  SJ="{plugin_root}/hooks/shared/session_journal.py"
  # Best-effort: only when the glob found ≥1 decision-log; if none, skip this emit entirely (auditor is optional).
  python3 "$SJ" write --type artifact_paths --session-dir '{session_dir}' --stdin <<'JSON' &&
  {"workflow": "code-auditor", "feature": "{feature}", "paths": ["{absolute_decision_log_path}"]}
JSON
  python3 -I "$SJ" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"artifact_paths","workflow":"code-auditor","feature":"{feature}"}}
JSON
  ```
- [ ] **HANDOFF acceptance**: after each specialist Agent result, drain and acknowledge the completion notify, then verify `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.handoff` before acceptance. If the notify or board HANDOFF is missing, send a correction and resume the same agent id before downstream dispatch. Accepted content is immutable unless the lead rejects it and requests a revision — see [Board-Read and Wake Ordering](../protocols/pact-completion-authority.md#board-read-and-wake-ordering).
- [ ] **Serial-audit coverage check**: before dispatching TEST (unless you output the **Auditor skipped** line and its reason is still valid), confirm ONE of — `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` on the auditor task contains `audit_summary` or `audit_summary_authored`, OR an audit has been dispatched against the committed artifact and its parent Agent result has returned. If neither holds, send the auditor the committed SHA and resume its persisted id, or dispatch a fresh post-artifact audit and wait for its result, then proceed.
- [ ] **Process coder HANDOFFs** (dispatch as soon as the coders have reported; the auditor need not have finished — this harvest writes no Working Memory block, and a later harvest picks up the auditor's HANDOFF):
  ```
  pact_task_create(subject="secretary: harvest pending HANDOFFs",
    description="Harvest HANDOFFs for team {team_name}. Follow the Standard Harvest workflow in your pact-handoff-harvest skill. Report summary when done.")
  pact_task_update(task_id, owner="secretary")
  ```
  Do not block on completion — TEST phase proceeds in serial; the harvest is quiet, so the TEST engineer inherits nothing from it.
- [ ] **S4 Checkpoint**: Environment stable? Model aligned? Plan viable?

#### Handling Complex Sub-Tasks During CODE

If a sub-task emerges that is too complex for a single specialist invocation:

| Sub-Task Complexity | Indicators | Use |
|---------------------|------------|-----|
| **Simple** | Code-only, clear requirements | Direct specialist invocation |
| **Focused** | Independent sub-tasks, no research needed | `Skill("pact-harness:comPACT")` |
| **Complex** | Needs own P→A→C→T cycle | `Skill("pact-harness:rePACT")` |

**When to use `Skill("pact-harness:rePACT")`:**
- Sub-task needs its own research/preparation phase
- Sub-task requires architectural decisions before coding
- Sub-task spans multiple concerns within a domain

**Phase re-entry** (via `Skill("pact-harness:imPACT")`): When imPACT decides to redo a prior phase, create a new retry phase task — do not reopen the completed one. See [imPACT.md Phase Re-Entry Task Protocol](imPACT.md#phase-re-entry-task-protocol) for details.

---

### ATOMIZE Phase (Scoped Orchestration Only)

Execute the [ATOMIZE Phase protocol](../protocols/pact-scope-phases.md#atomize-phase).

**Worktree isolation**: Before dispatching each sub-scope's rePACT, invoke `Skill("pact-harness:worktree-setup")` with the suffix branch name (e.g., `feature-X--backend`). Pass the resulting worktree path to the rePACT invocation.

**Persist scope state**: `pact_task_update(scopeTaskId, metadata={"scope_contract": {...}, "worktree_path": "/path/to/worktree", "nesting_depth": 1})`

---

### CONSOLIDATE Phase (Scoped Orchestration Only)

Execute the [CONSOLIDATE Phase protocol](../protocols/pact-scope-phases.md#consolidate-phase).

**Worktree cleanup**: After merging each sub-scope branch back to the feature branch, invoke `Skill("pact-harness:worktree-cleanup")` for that sub-scope's worktree.

---

### TEST Phase → `pact-test-engineer`

**Skip criteria met?** → Proceed to "After All Phases Complete."

**Plan sections to pass** (if plan exists):
- "Test Phase"
- "Test Scenarios"
- "Coverage Targets"

**Dispatch `pact-test-engineer`** — follow the steps for [Teachback-Gated Dispatch](#teachback-gated-dispatch):

1. `pact_task_create(subject="test-engineer: TEACHBACK for {feature}", description="<teachback gate brief; cross-ref to Task B for the mission>")` — Task A.
2. `pact_task_create(subject="test-engineer: test {feature}", description=<see below>, metadata=<see below>)` — Task B. `metadata` carries per-dispatch variety stamping per pact-variety.md (4-rationale schema); the wiring write below is denied without it.
   - Task B's `description` content (CONTEXT / MISSION / INSTRUCTIONS / GUIDELINES per §13):
     - CONTEXT: [task description, coder task references (e.g., "Coder tasks: #{id1}, #{id2} — call pact_task_get with task_id and the required context and read task.metadata for implementation decisions and flagged uncertainties"), plan sections (if any), plan reference]
     - MISSION: [testing mission]
     - INSTRUCTIONS: [test-engineer-specific instructions]
     - GUIDELINES: "You own ALL substantive testing: unit tests, integration, E2E, edge cases."
3. `pact_task_update(A_id, owner="test-engineer", addBlocks=[B_id])`
4. `pact_task_update(B_id, owner="test-engineer", addBlockedBy=[A_id])`
5. **Journal events** (both before spawning). First, one `variety_assessed` event per dispatched Task B, mirroring that task's `metadata.variety` stamp — the four dimension scores and the total, `*_rationale` strings omitted, and the top-level `"scope": "dispatch"` discriminator present (the feature-level assessment event carries no `scope` field; journal readers key on that difference):
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type variety_assessed --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"task_id": "{task_id}", "scope": "dispatch", "variety": {"novelty": N, "scope": N, "uncertainty": N, "risk": N, "total": N}}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"variety_assessed","task_id":"{task_id}","scope":"dispatch"}}
JSON
   ```
   Then `agent_dispatch`:
   ```bash
   set -e
   trap 'rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
   python3 "{plugin_root}/hooks/shared/session_journal.py" write \
     --type agent_dispatch --session-dir '{session_dir}' --stdin <<'JSON' &&
   {"agent": "test-engineer", "task_id": "{task_id}", "phase": "TEST", "scope": []}
JSON
   python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] orchestrate.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"agent_dispatch","task_id":"{task_id}","agent":"test-engineer","phase":"TEST"}}
JSON
   ```
6. Spawn the test engineer with the canonical dispatch form:

```
Agent(
  subagent_type="pact-test-engineer",
  description="Spawn test-engineer specialist",
  prompt="PACT_BOARD_MEMBER=<bound-member-name>\n\nYOUR PACT ROLE: teammate (test-engineer).\n\nYou are joining team {team_name}. Send messages for your lead to `{lead_address}`. As your FIRST action, invoke Skill(\"pact-harness:pact-team-registration\") to verify your board identity. Then check `pact_task_list` for tasks assigned to you."
)
```

**Before completing**:
- [ ] Full test suite run once — the single pre-PR full run; run it as a whole rather than a subset of paths, or defer to the project's required full-suite gate once the PR exists
- [ ] Specialist HANDOFF received
- [ ] If blocker reported → `Skill("pact-harness:imPACT")`
- [ ] **Agreement verification (L2)**: Before creating PR, verify implementation fulfills original purpose. `pact_message_send` to test engineer to verify: "Does the tested implementation match the original requirements?" Background: [pact-ct-teachback.md](../protocols/pact-ct-teachback.md).
- [ ] **Create atomic commit(s)** of TEST phase work (preserves work before strategic re-assessment)
- [ ] **Journal event**: After each commit, write a `commit` event (same pattern as CODE phase commits, with `phase='TEST'`)

**Serial dispatch within TEST**: If test suites are independent (e.g., "unit tests AND E2E tests" or "API tests AND UI tests"), assign clear suite boundaries and complete one fresh-test-engineer/result cycle before dispatching the next. Reconcile each suite result before continuing.

---

## Agent Stall Detection

For stall detection indicators, recovery protocol, prevention, and non-happy-path task termination, see [pact-agent-stall.md](../protocols/pact-agent-stall.md).

---

## Signal Monitoring

Monitor for blocker/algedonic signals via:
- **`pact_message_send`**: Teammates send blockers and algedonic signals directly to the team-lead
- **`pact_task_list`**: Check for tasks with blocker metadata or stalled status
- After each agent dispatch, when agent reports completion, on any unexpected stoppage

On signal detected, handle via the Signal Task Handling procedure:

When an agent reports a blocker or algedonic signal via `pact_message_send`:
1. Create a signal Task (blocker or algedonic type)
2. Block the agent's task via `addBlockedBy`
3. For algedonic signals, amplify scope:
   - ALERT → block current phase task
   - HALT → block feature task (stops all work)
4. Present to user and await resolution
5. On resolution: mark signal task `completed` (unblocks downstream)

**Progress signal assessment**: When progress monitoring was requested, assess incoming progress signals against the agent state model (converging/exploring/stuck) in [pact-variety.md](../protocols/pact-variety.md#agent-state-model). Intervene if an agent appears stuck or shifts from converging to exploring.

**HALT handling**: On HALT signal, immediately stop all running teammates using the [Lead-Side HALT Fan-Out](../protocols/algedonic.md#lead-side-halt-fan-out) idiom (one `pact_message_send` per in-progress teammate by name) before presenting to user.

### Blocker Recovery: Message the Teammate, or Spawn Fresh

**Agent resume is required for reuse and wake.** Call `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` without `subagent_type`. The parent result must report the same agent id; if it does not, refuse to continue rather than starting a fresh agent with lost context.

After you resolve a blocker, resume the teammate by its persisted agent id. Spawn fresh only if the prior agent stopped or its approach was incorrect.

**Decision matrix**:

| Situation | Action | Rationale |
|-----------|--------|-----------|
| Blocker resolved, teammate is `in_progress` | `pact_message_send` to the teammate name | The teammate is live and can continue |
| Blocker resolved, the approach of the teammate was incorrect | Fresh spawn | A clean slate is necessary |
| Teammate hit the `maxTurns` limit | Fresh spawn | The teammate was probably in a loop |
| Teammate shut down for lifecycle cleanup | Fresh spawn | It holds no context |

**Message pattern**:

`pact_message_send(to="{teammate-name}", message="Blocker resolved: {details}. Continue your task.")`

⚠️ **Write the message so that it works alone.** The teammate can hold none of its earlier context. Put the full resolution, the task id, and what the teammate must do into the message. A self-contained message is correct in the two cases. A message that points back at earlier context gives the teammate nothing, and the result looks like a teammate that ignored you.

**Fresh spawn pattern**: Follow the standard dispatch pattern (`pact_task_create` + `pact_task_update` + `pact_member_add` for the board binding, then `Agent(description=..., prompt=..., subagent_type=...)`). Wait for the parent result before any other specialist dispatch.

---

## After All Phases Complete

> **S5 Policy Checkpoint (Pre-PR)**: Before creating PR, verify: "Do all tests pass? Is system integrity maintained? Have S5 non-negotiables been respected throughout?"

1. **Update plan status** (if plan exists): IN_PROGRESS → IMPLEMENTED
2. **Verify all work is committed** — CODE and TEST phase commits should already exist; if any uncommitted changes remain, commit them now
3. **`pact_task_update`**: Feature task status = "completed" (all phases done, all work committed)
4. **Backlog boundary write** — the feature task is now `completed`, a transition you WITNESSED, so set this item's status to `done` WITHOUT asking. Run the command rather than editing the file: it loads through `load_or_create`, which is what stashes the compare-and-swap baseline. A document built any other way is written with NO lost-update protection and nothing reports that.
   ```bash
   python3 "{plugin_root}/hooks/shared/backlog.py" set <item-id> --status done
   ```
   Report what you wrote. If the write is refused, report the refusal and carry on.
5. **Return to a calling review**: if `pact_task_list` shows an `in_progress` Review task whose subject ends with `({branch})`, where {branch} is the output of `git branch --show-current`, this orchestrate is fixing review findings. Return to that `Skill("pact-harness:peer-review")` at its verify-only re-review, and stop here.
6. **Invoke `Skill("pact-harness:peer-review")`** to create the PR and run the multi-agent review. Peer-review holds the merge checkpoint and names the next command: `Skill("pact-harness:wrap-up")` after a merge, `Skill("pact-harness:pause")` on a pause.
