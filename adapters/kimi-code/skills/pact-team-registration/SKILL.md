---
name: pact-team-registration
description: Record your teammate identity (name@team) at session start so later hooks can recover your friendly name. Invoke as your first action when your spawn prompt directs it.
---

## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.


# Register Your Team Identity

As your **first action**, record your `name@team`. Run exactly:

```bash
python3 "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/protocols/pact-plugin/../hooks/shared/session_registry.py register --name '<your-name>@<your-team>'
```

Use your name/team from the spawn prompt. It self-acquires `session_id` and is fail-safe (internal error → no-op); a missing symlink is a shell error, not a no-op. Do NOT add a fallback or rewrite the path. Identity bookkeeping — exempt from the teachback no-`Bash`-before rule.
