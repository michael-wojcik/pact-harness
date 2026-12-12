---
name: request-more-context
description: Get additional project context from the secretary — past decisions, architectural patterns, project history, and lessons learned via `pact_message_send`
---

## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.


# How to Get Project Context

The PACT Secretary (secretary) is available for the entire session to answer questions about past decisions, architectural patterns, and project history.

**When to use this**:
- Before making a decision that might have been made before
- When you encounter an unfamiliar part of the codebase
- When your task description references prior work you don't have context on

**How to request context**:
```
pact_message_send(to="secretary",
  message="[{your-name}→secretary] Query: {your question}",
  summary="Context request: {topic}")
```

**What you'll get back**: Summaries of relevant memories with IDs. If you need more detail on a specific memory, ask a follow-up with the memory ID.

**What NOT to ask**: Implementation advice, code review, or testing strategy — those are other specialists' domains. The secretary provides historical context only.
