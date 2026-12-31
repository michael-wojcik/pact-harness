---
name: refresh
description: Mid-workstream context checkpoint — harvest, persist, shut down teammates, stand by for /compact + Skill("pact-harness:bootstrap")
---

## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

# PACT Refresh Protocol

Reset the context window mid-workstream without losing state. Refresh harvests pending knowledge, persists a resumable checkpoint to the session journal, shuts down teammates, and stands by for the user to run `/compact` (canonical) and then `Skill("pact-harness:bootstrap")`. The workstream CONTINUES after the reset — nothing is closed, merged, or cleaned up.

> **Cross-reference**: For a PR-open pause with later resumption, see [pause.md](pause.md). For end-of-session cleanup and close, see [wrap-up.md](wrap-up.md).

---

## When to Use / When NOT

| Command | Purpose | Workstream state after |
|---------|---------|------------------------|
| `Skill("pact-harness:pause")` | PR open, resume the review later | Paused (PR open) |
| `Skill("pact-harness:wrap-up")` | End-of-session cleanup + close | Ended |
| `Skill("pact-harness:refresh")` | Mid-workstream context checkpoint | **Active — continues after `/compact` + `Skill("pact-harness:bootstrap")`** |

Use refresh when the context window is near exhaustion while work is still mid-flight — for example CODE complete but TEST pending, a live HALT/algedonic signal, or worktrees holding unmerged commits. No orchestration retrospective runs (the arc is mid-flight, not ending); `Skill("pact-harness:pin-memory")` is optional; the harvest and its drain confirmation are MANDATORY.

---

## Constraints (apply to every step)

- **LEAD-FRAME-ONLY**: every step that spawns, stops, or messages teammates runs in the lead frame. The team roster is flat — teammates cannot spawn or stop teammates.
- **Never clean worktrees, branches, or commits.** Verification is read-only; the workstream continues after the reset.
- **Never complete or delete tasks** — the feature task, phase tasks, and any HALT/algedonic signal tasks must survive for resume.
- **Checkpoint state lives only in `{session_dir}/session-journal.jsonl`.** Resolve `{session_dir}` from the managed Kimi session context and do not construct a legacy refresh-state directory.

---

## Steps

> **CRITICAL ordering**: HARVEST (step 2) MUST be drain-confirmed complete BEFORE the shutdown (step 5). The secretary must be alive to process HANDOFFs.

### 1. Preflight — degenerate case

Scan `pact_task_list` for an in_progress feature task. If NONE exists, tell the user refresh will proceed as harvest-only and `Skill("pact-harness:wrap-up")` may fit better; on their confirm, CONTINUE. Once proceeding, the journal write in step 4 is unconditional — the degenerate case writes a minimal event carrying the two required fields only.

### 2. HARVEST — memory consolidation (Pass 2)

```
pact_task_create(subject="secretary: session consolidation (Pass 2)",
  description="Run Consolidation Harvest for team {team_name}. Follow the Consolidation Harvest workflow in your pact-handoff-harvest skill. Report summary when done.")
pact_task_update(task_id, owner="secretary")
```

**Drain-confirmation gate (MUST)**: resume the secretary with the consolidation task and wait for its parent Agent result. Before ANY shutdown step, verify `pact_task_get(task_id, project_dir, session_id, team, actor).task.status == "completed"` and inspect `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` for the consolidation summary. Not completed ⇒ send a follow-up and resume the same secretary id again; do not proceed to step 5.

### 3. PERSIST/VERIFY — read-only state check + payload computation

For each active worktree, run `git status --porcelain` and report any uncommitted changes to the user — never clean, never commit on their behalf.

Then compute the checkpoint payload:

- `halt_active` + `halt_task_ids`: scan `pact_task_list` for tasks with `metadata.type` in {`blocker`, `algedonic`} and status not `completed`. Always computable — `false` and omit the ids when none are live.
- `feature_task_id` / `feature_subject`: from the in_progress feature task (omit both in the degenerate case).
- `team_name`: the active session team's name — the same value bootstrap reads from the Current Session block at resume, giving it an identity cross-check.
- `next_phase`: from the phase-task state. Bounded vocabulary, writer-enforced (the journal validator does not check enums): `prepare|architect|code|test|peer-review|deploy`.
- `worktrees`: JSON list of ABSOLUTE paths of the active worktrees.
- `pr_number`: only when a PR is open — informational surface data; it never gates anything.

### 4. Write the checkpoint to the session journal

Emit `session_consolidated` only when step 2's consolidation actually completed, then write the `session_refreshed` checkpoint. The flag is **shell-clamped** via a three-branch `case`: `true` emits, `false` is a no-op, anything else fails fast as a template-substitution bug. Pass the literal string `true` or `false` for `{true_or_false}`.

```bash
set -e
trap 'rc=$?; echo "[JOURNAL WRITE FAILED] refresh.md (bash line $LINENO): \"${BASH_COMMAND%%$'\''\n'\''*}\" exit=$rc" >&2; exit $rc' ERR
case '{true_or_false}' in
  true)
    python3 "{plugin_root}/hooks/shared/session_journal.py" write \
      --type session_consolidated --session-dir '{session_dir}' --stdin <<'JSON' &&
{"pass": 2, "task_count": {task_count}, "memories_saved": {memories_saved}}
JSON
    python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] refresh.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"session_consolidated","pass":2,"task_count":{task_count},"memories_saved":{memories_saved}}}
JSON
    ;;
  false)
    ;;  # intentional no-op
  *)
    echo "[refresh.md] invalid {true_or_false} flag: '{true_or_false}' (expected literal 'true' or 'false')" >&2
    exit 1
    ;;
esac
python3 "{plugin_root}/hooks/shared/session_journal.py" write \
  --type session_refreshed --session-dir '{session_dir}' --stdin <<'JSON' &&
{"consolidation_completed": {true_or_false}, "halt_active": {halt_active}, "halt_task_ids": {halt_task_ids}, "feature_task_id": "{feature_task_id}", "feature_subject": "{feature_subject}", "team_name": "{team_name}", "next_phase": "{next_phase}", "worktrees": {worktrees}, "pr_number": {pr_number}}
JSON
python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] refresh.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"session_refreshed","consolidation_completed":{true_or_false},"halt_active":{halt_active},"feature_task_id":"{feature_task_id}","team_name":"{team_name}"}}
JSON
```

**Degenerate case** (no active workstream): omit every optional field — write the two required fields only:

```bash
python3 "{plugin_root}/hooks/shared/session_journal.py" write \
  --type session_refreshed --session-dir '{session_dir}' --stdin <<'JSON' &&
{"consolidation_completed": {true_or_false}, "halt_active": false}
JSON
python3 -I "{plugin_root}/hooks/shared/session_journal.py" verify-last --stdin <<'JSON' || { rc=$?; echo "[JOURNAL WRITE FAILED] refresh.md: write or read-back failed, exit=$rc" >&2; exit $rc; }
{"session_dir":"{session_dir}","exact":{"type":"session_refreshed","consolidation_completed":{true_or_false},"halt_active":false}}
JSON
```

> ⚠️ **Heredoc-stdin contract**: the writes use `--stdin <<'JSON' ... JSON` (quoted delimiter), so an apostrophe in a substituted value cannot close the shell quote and silently drop the event. The orchestrator must still produce JSON-valid string content (escape `\"`, `\\`, and control chars). If a journal block fails at a write or its read-back, read the last few lines of `{session_dir}/session-journal.jsonl`: if the expected event is there, the write landed, so do not write it again; otherwise re-run only that write and its read-back, once. Then run, in order, each write that follows it in the block, each with its read-back.

**Event fields**:

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `consolidation_completed` | boolean | yes | Whether the step 2 harvest completed |
| `halt_active` | boolean | yes | Whether any HALT/algedonic signal task is live at refresh time |
| `halt_task_ids` | list of strings | no | Ids of the live signal tasks (diagnostic — the live task store is the SSOT at resume) |
| `feature_task_id` | string | no | The in_progress feature task id |
| `feature_subject` | string | no | The in_progress feature task subject |
| `team_name` | string | no | The active session team's name — resume-time identity cross-check |
| `next_phase` | string | no | Bounded vocabulary above |
| `worktrees` | list of strings | no | Absolute paths of active worktrees |
| `pr_number` | integer | no | Open PR number — surface-only, never gates surfacing |

The timestamp (`ts`) is set automatically by the journal writer and becomes the checkpoint's claim id — bootstrap's consumption write binds to it.

### 5. SHUTDOWN teammates

After every specialist's final parent Agent result, deactivate each active board member one at a time with `pact_member_remove(project_dir, session_id, team, actor, name="<teammate_name>")`. Do not resume a deactivated member. If a native background task is still active, stop that task id with `TaskStop` before removing its board member.

EXPECTED post-state: each member is inactive while its tasks, messages, and audit evidence survive; a lead-only active roster is correct. Confirm with `pact_team_get`. Do not delete the team. Bootstrap reactivates required members with `pact_member_add` before fresh dispatch.

After the teammate loop, prune review scratch to the newest round: `python3 "{plugin_root}/scripts/review_scratch.py" prune --session 3f2a9c1e --root "${TMPDIR:-/tmp}/pact-review-3f2a9c1e" --keep 1`, with the 8 characters after `session-` in the team name in place of `3f2a9c1e` (or, when the team name does not carry `session-` followed by 8 lowercase hex characters — for example, Kimi's `session-e` — strip any `session_` or `pact-` prefix from the session id, lowercase the first 8 characters if they match `^[0-9a-f]{8}$`, and otherwise take the first 8 lowercase hex characters of its SHA-256 digest (matching `^[0-9a-f]{8}$`)). Run the prune with a shell timeout of at least 10 minutes and never stop it: if it is moved to the background at its shell timeout, wait for that background task to finish. If it ended without finishing (stopped at its shell timeout), run the same prune once more, and if that one also ends without finishing, continue. It was moved to the background when the tool result names a background task in place of the prune's output, and it ended without finishing when the result reports the shell timeout, names no background task, and carries no `review-scratch: prune keep=` summary line. If the prune is refused with `another review-scratch command is working in root`, wait for every review-scratch command of this session still running in the background to finish, then run the same prune once more, and if it is refused the same way again, continue. Report a non-zero exit and every warning line the prune prints, at any exit code, and continue the refresh; a leftover path on exit 4 is recorded, not retried. When the prune's `kept=` names a round (anything but `kept=-`), tell the user in one sentence that a session idle for more than about 4 days (the default; it can be as little as a day) can lose its review scratch to another session's cleanup. If the user asks for detail, give it: the age is the orphan age of the session that sweeps that temp directory (its `--orphan-hours` or `PACT_REVIEW_ORPHAN_HOURS`, 96 h by default, and never under 24 h unless it is 0, which turns the sweep off), the loss is that whole review root, its kept round and everything else in it, and writes only to hard-linked files in it (such as git objects a clone shares with another checkout) do not keep it alive. <!-- planning-artifact-exempt: example session tag, not a commit SHA -->

### 6. STANDBY

Report to the user:

```
"Context checkpoint complete. Run /compact now, then Skill('pact-harness:bootstrap') to resume mid-flight."
```

Until bootstrap runs:

- **FORBID new dispatches** — no pact_task_create-and-assign, no specialist spawns.
- **FRESH-BEFORE-SEND**: bootstrap must reactivate each required member with `pact_member_add` and make a fresh `Agent(description=..., prompt=..., subagent_type=...)` call before new work. Board messages do not resurrect stopped transcripts. This includes the secretary.
- **Expect and IGNORE stragglers**: messages a teammate generated BEFORE its stop can deliver minutes later during standby. A straggler is NOT evidence the teammate survived; do not reply and do not re-engage — any reply triggers the resume-on-send hazard above.
- `/clear` is tolerated but non-canonical (no compact summary is written; the bootstrap gate re-engages either way); `/compact` is the canonical path.

If the Telegram bridge is active, send a notification:

```
telegram_notify("Context checkpoint complete. Run /compact, then Skill('pact-harness:bootstrap') to resume mid-flight.")
```
