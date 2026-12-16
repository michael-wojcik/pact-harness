---
name: pact-handoff-harvest
description: |
  HANDOFF discovery, review, save, and ledger-record workflow for the PACT secretary.
  Use when processing agent HANDOFFs after workflow phases, running session
  consolidation, or recovering orphaned handoffs from prior sessions.
---

## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

# PACT Handoff Harvest

Discover, verify, and distill HANDOFFs into institutional memory. The MCP board is authoritative for live task state; the session journal is the durable event history. Never read a legacy task-store JSON file or a helper that reads one.

Three variants:

- **Standard Harvest** after orchestrate, comPACT, peer-review, or plan-mode phases.
- **Incremental Harvest** after remediation, limited to units absent from the processed ledger.
- **Consolidation Harvest** during wrap-up, pause, or refresh, including memory reconciliation.

The task subject selects the variant. Dispatch hints do not narrow the population: enumerate the board and journal census, then subtract only ledger-recorded unit tokens.

## Board and Journal Addresses

Every board call carries `{project_dir, session_id, team, actor}`. Use the secretary's protected member binding and the active realigned team. When recovering an earlier team, use its preserved actor binding and record the team in the unit token.

Resolve the session directory once and pass it explicitly to every journal read:

```bash
if ! SESSION_DIR=$(python3 "{plugin_root}/hooks/shared/pact_harvest.py" \
       resolve-session-dir --context-file "{context_file}"); then
  echo "HARVEST GAP: could not resolve session_dir" >&2
  exit 2
fi
JOURNAL=$(python3 "{plugin_root}/hooks/shared/session_journal.py" read \
            --session-dir "$SESSION_DIR")
```

A nonzero exit, non-JSON output, or missing directory is a failed read, not an empty journal. Parse `JOURNAL` once with `json.loads` and preserve event order. Select the latest event by parsed `ts`, breaking ties by later journal position. Never select the first matching HANDOFF.

## Memory Store Boundary

Memory operations go through the pact-memory CLI. Do not choose a database with `--db-path` or an environment override, except for an exact `project-id rekey` command emitted by the CLI. Use `save --no-sync` during harvest. Run `sync` only when the lead's dispatch or later request contains `Then propagate the store into the Working Memory block.`

Store inspection is read-only: resolve one path, require `memory.db-wal` and `memory.db-shm` to be absent, and open with `mode=ro` and `immutable=1`. Stop on sidecars or open failures.

## Standard Harvest

### Step 1: Build the Census

Use all three sources:

1. **Board census.** Call `pact_task_list(project_dir, session_id, team, actor, status="completed")`. For each specialist-owned task, call `pact_task_get(task_id, project_dir, session_id, team, actor)` and enumerate `.task.metadata` keys. Include a task carrying any agent-authored content: `handoff`, `handoff_amendment`, `handoff_addendum`, `teachback_submit`, `post_completion_verification`, `audit_summary`, `audit_summary_authored`, or any other metadata key.
2. **Journal census.** Read `agent_handoff`, `task_created`, `task_metadata_snapshot`, `artifact_paths`, `team_realigned`, and `variety_assessed` events from the one parsed journal list. Add every valid `(team, task_id)` HANDOFF identity, including identities whose board task no longer exists.
3. **Earlier teams.** For each valid `team_realigned.from`, call `pact_team_get` with the preserved lead binding. If the team remains available, repeat the board census there. Keep units from different teams separate even when their task ids match.

Skip malformed journal identities and report each skip. A board task without a journal event is valid. A journal HANDOFF without a live board task is valid and reports a board-comparison gap.

### Step 2: Load the Processed Ledger

Use `session_processed_tasks.md` in the agent-memory directory supplied by the host. Read only your `## team={team_id}` section on Standard and Incremental passes. A unit token is `{task_id}#{content_key}` for the active team or `{team}/{task_id}#{content_key}` for an earlier team.

Take the union of every `Processed task IDs` line in that section. Determine whether the section exists with `grep -c '^## team={team_id}' "{ledger path}"`, not a truncated content read:

- `0`: create only your section at the end of the file.
- `1`: extract only that section and use its tokens.
- `2` or more: stop and report duplicate sections.
- Missing or nonnumeric count: stop and report the ledger read failure.

Do not subtract units until their current content key is known. A revision produces a new token and must be harvested again.

### Step 3: Read and Reconcile Every Unit

For each census unit:

1. Read the live board copy with `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`. Keep the full metadata object and the task's `owner`, `subject`, `status`, and `update_sequence`.
2. Select the latest matching `agent_handoff` journal event for the same team, task id, agent, and task-creation arc. Use `task_created` journal position to distinguish reused ids. A present `team` field must match the unit's team.
3. Compare required HANDOFF fields after normalizing legacy names with the managed `HANDOFF_LEGACY_ALIASES` mapping. The live board copy wins field conflicts. Journal-only fields survive when the board copy lacks them, unless the board copy is a complete newer revision; report every restoration, removal, or unresolved mismatch.
4. If the board task is absent, use the journal copy and report `handoff board comparison unavailable for task {id}`. If the board task exists without a journal event, process its metadata without reporting a false divergence.
5. Read sibling metadata from the same `.task.metadata` object. Use the latest matching `task_metadata_snapshot` only for missing values or an absent board task. Honor `_truncated` and `_dropped_keys`; never invent truncated content.

A content key identifies the selected HANDOFF, or the complete metadata object when no HANDOFF exists. Record that key in the unit token. Process all units before saving any memory so cross-HANDOFF dedup sees the whole set.

### Step 4: Resolve Phase Artifacts

Read `artifact_paths` events from the journal list. Build the feature set from their `feature` fields, choose the latest event per `(workflow, feature)`, and resolve each path with:

```bash
python3 "{plugin_root}/hooks/shared/pact_harvest.py" resolve-artifacts \
  --session-dir "$SESSION_DIR" --feature "$FEATURE"
```

Read existing artifacts and fold their substance into the same synthesis. Report missing or unreadable artifacts. Worktree-relative paths belong to the recorded worktree; do not silently rebase them onto the current checkout.

### Step 5: Extract Institutional Knowledge

Read all reconciled units and artifacts, then extract:

- Architectural and stakeholder decisions with rationale.
- Cross-agent integration contracts and conventions.
- Risks, uncertainties, failed approaches, and unresolved constraints.
- Recurring patterns and calibration evidence useful to later sessions.

Skip routine implementation detail, host-specific paths, and knowledge owned by one specialist's persistent memory. Investigate thin HANDOFFs with file and git evidence. If a teammate answer is required, ask the lead to send the question and resume that teammate; the secretary does not start overlapping specialist work.

### Step 6: Save or Update Memory

Search pact-memory for overlapping records first. Use `update` for compatible existing knowledge and `save` for new knowledge. Default updates are additive; use `--replace` only when obsolete list items must be removed.

Each record includes `context`, `goal`, `decisions`, `lessons_learned`, and `entities`. Every save uses `--no-sync`; record the returned `memory_id` and `sync_status`. Re-fetch new records when durability is in question and compare the stored content with the synthesized unit.

### Step 7: Append Ledger Tokens and Report

Append one new `Processed task IDs` line and one `Last processed` line to your team section. Never rewrite another team's section or earlier ledger lines. Include only successfully processed tokens; failed or unresolved units remain eligible for the next pass.

If propagation was requested, run `sync` once after the last memory mutation and report `sync_status` and `memory_ids`. Otherwise report `Working Memory: not propagated`.

Send the lead a board message with counts, memory ids, gaps, and propagation status. End the secretary Agent turn so the lead receives the result. The lead resumes the same secretary id for follow-up work.

## Incremental Harvest

1. Run the complete board and journal census, including earlier teams.
2. Load the processed ledger and select units whose current content tokens are absent.
3. Reconcile, extract, save, and append tokens with the Standard rules.
4. Update memories superseded by remediation instead of duplicating them.
5. Report only the delta. Do not delete the active session journal.

If no tokens are new, report `No new HANDOFFs since last harvest` and finish without a memory write.

## Consolidation Harvest

1. Run Standard Harvest for every unprocessed unit before any task or worktree cleanup.
2. Review recent session memories; merge compatible overlaps and update or delete superseded records.
3. Prune a ledger team section only after its journal proves completion: a `session_start` exists, a later `session_end` or `session_paused` exists, and no newer `session_start` reopens the session. Equal timestamps do not prove completion.
4. Replace a verified-pruned section with one tombstone naming the ground and recovered bytes. Leave unverifiable and live sections intact.
5. Save the orchestration retrospective as calibration data. If the lead has not supplied it, finish the harvest and accept it in a later same-id resume instead of hanging.
6. Run `sync` only when propagation was requested, after all merges and prunes.
7. Report merged, pruned, saved, skipped, and unresolved counts before cleanup continues.

## Calibration

Read feature-level `variety_assessed` events for the dispatched feature task id, excluding events with `scope="dispatch"`. Select the current arc's latest event and resolve its total with the managed `resolve_variety_total` helper. Do not add snapshot variety values as a second calibration source.

Use `pact_task_list` for available blocker and rerun counts, identifying their board-inventory limits in the report. Ask the lead for actual-versus-estimated difficulty and save the resulting CalibrationRecord with `orchestration_calibration` and domain entities. A later answer requires a lead-initiated same-id secretary resume.

## Ad-Hoc Saves and Orphaned Recovery

For ad-hoc saves, apply the same extraction and save-vs-update rules.

For orphaned recovery, enumerate prior session journals under the PACT session root supplied by session context, excluding the active session. Read `agent_handoff` events and, where prior team bindings remain, verify content through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata`. Record recovered units with `{prior_team}/{task_id}#{content_key}` tokens. Never delete source journals or task state during recovery.
