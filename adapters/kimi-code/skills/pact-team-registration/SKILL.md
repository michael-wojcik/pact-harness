---
name: pact-team-registration
description: Record your teammate identity (name@team) at session start so later hooks can recover your friendly name. Invoke as your first action when your spawn prompt directs it.
---

## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.


# Register Your Team Identity

As your **first action**, verify the board identity the lead already provisioned for you:

1. Read the single `PACT_BOARD_MEMBER=<bound-member-name>` line and team from your spawn prompt.
2. Call `pact_team_get(project_dir, session_id, team, actor)` with your member actor/token from the lead's dispatch context. Confirm that your member entry is active and that its `name` and `agent_type` match the prompt.
3. Call `pact_task_list` with the same context and begin the assigned-task lifecycle.

The lead calls `pact_member_add(name=<bound-member-name>, agent_type=<native-subagent-type>)` before every fresh dispatch and returns the member token to you. If your member entry is absent, inactive, or mismatched, stop and report the binding error; the lead must repair it with `pact_team_get` / `pact_member_add` before you work. Do not register through a filesystem team config or create your own membership.
