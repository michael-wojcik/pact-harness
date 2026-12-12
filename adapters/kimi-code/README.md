# Native Kimi Code host

This directory is the source tree for the per-user `pact-harness` managed plugin. The installer materializes it at `$KIMI_CODE_HOME/plugins/managed/pact-harness`, rewrites the leading `python3` commands to a verified Python 3.12 interpreter, and supplies `PACT_HOME`, `PACT_PLUGIN_ROOT`, `PYTHONPATH`, and `PACT_KIMI_MODE`. Runtime code uses only the Python standard library.

## Wire contract

`hooks/pact_kimi_hook.py` accepts one bounded UTF-8 JSON object on stdin. Native snake_case payloads are normalized once into `pact.event.v1`; `raw` retains the complete original object. `PostToolUse.tool_output` is wrapped as `tool.result.output` only when present, and failures retain the native `error` object. A `TurnStarted` frame becomes `task.completed` only when its origin and XML notification attributes prove a background task completion. Its raw event name remains `TurnStarted`.

The worker request is `{type:"evaluate",adapter:"kimi-code",event,state_root,timeout_s}` over a private Unix socket. Requests and responses are single-line strict JSON with duplicate-key, overflow/nonfinite-number, size, and deadline checks. Evaluation is sent once after connection; post-dispatch failures are never retried. Startup lock acquisition, cold start, ping, send, and every receive share one monotonic budget, capped at least one second below the 20-second host timeout. Socket paths reject parent components and canonical escapes; metadata and socket files are checked through `dir_fd`. `--health` pings or starts the worker without evaluating an event.

Core `pact.directive.v1` remains closed. Optional native rewrites use a sibling response field, never a new core directive kind:

```json
{
  "type": "evaluate",
  "status": "ok",
  "envelope": {"v": 1, "directives": [], "meta": {}},
  "host": {"directives": [
    {"kind": "update_input", "input": {"command": "printf safe"}},
    {"kind": "update_tool_output", "output": "replacement"}
  ]}
}
```

`update_input` applies only to `PreToolUse` and replaces the entire input object. `update_tool_output` applies only to `PostToolUse` and accepts a string or content-part array. Shadow mode reports rewrites without applying them.

## Specialist serialization

Kimi 2.10.0 gives parent and child hooks the same `session_id`; early child frames have no stable agent id. The binder therefore permits one pending or active `Agent` call per session. `SubagentStart` must match that call's type and prompt digest, and the binding remains through the child `Stop` until the parent `Agent` result. Overlap, nesting, duplicate call ids, unmatched starts/stops, and unclear tool ownership produce an identity refusal. Unknown frames never inherit lead or specialist roles. This is a serialization contract, not parallel identity parity.

State lives under `$PACT_HOME/pact-harness/kimi-code/sessions` with hashed file names, prompt digests, private permissions, `flock`, `O_NOFOLLOW`, `dir_fd`, and atomic replacement. Observation-only refusals and transport/parser/worker failures are retained for the next blockable event and consumed only after its denial is emitted. A repeated `Stop` with `stop_hook_active=true` is downgraded to a visible notice.

The MCP task board is the PACT coordination surface. Native background tasks and Tower missions have different semantics. Bundled agents and commands use `pact_team_*`, `pact_member_*`, `pact_task_*`, and `pact_message_*` with protected per-project bindings; they do not claim native task/team parity. Teams are created explicitly once with `pact_team_create`. Acceptance writes the task, sends the durable message, then resumes the specialist to drain and claim work; a board message alone does not wake an idled Agent.

For verified lead and specialist profiles, `SessionStart` and `UserPromptSubmit` lazily call `pact_harness.mcp.board.drain_session`. Each message's `id/from/message/text/payload/task_id/timestamp` fields are emitted as `additionalContext` before its id is acknowledged with `acknowledge_session`. Unknown roles never select a board profile. Acknowledgement failure leaves at-least-once delivery and emits a visible repeat warning; a crash before acknowledgement can duplicate context but cannot lose mail. There is no TeammateIdle spoof.

Every Agent call requires `description` and `prompt`. Fresh specialist prompts carry one strict `PACT_BOARD_MEMBER=<safe-member-name>` line so same-profile inboxes remain distinct; the binding persists separately from EventV1 and passes as `member_name` on drain/ack. Omitted names are safe only when M10 has exactly one matching binding; duplicates fail ambiguous.

Completed parent `Agent` results bind their reported `agent_id` in the private session store. A later `Agent(description=..., prompt=..., resume=...)` must reference that persisted id, must omit `subagent_type`, and gets a new parent call id. Start/stop frames must still match the serialized binding; resumed child Stop paths must match the persisted id. Unknown or contradictory resumes are refused. `fixtures/agent-resume.jsonl` is the real successful spawn/resume sequence.

Kimi 2.10.0 reports `profile:"agent"` even after `--agent pact-orchestrator`; `fixtures/orchestrator-profile.jsonl` pins that capture. Lead-aware PACT operation therefore requires the managed environment to declare `PACT_KIMI_MAIN_AGENT=pact-orchestrator` for an intentionally selected orchestrator main. With no declaration, or with a plain/other main, the actor remains `unknown`. The bridge never infers lead from `KIMI_CODE_HOME` or the generic profile value.

## Native outcomes

- `SessionStart` and `UserPromptSubmit`: `hookSpecificOutput.additionalContext`.
- `PreToolUse` and blockable prompt events: `permissionDecision:"deny"`, a reason, and exit 2.
- `Stop`: the same explicit denial and exit 2, except on a continuation Stop.
- `PreToolUse`: full `updatedInput`; `PostToolUse`: `updatedToolOutput` through the host extension above.
- Shadow decisions and observation-only failures: bounded `systemMessage` notices with exit 0.

The host itself fails open if Python cannot launch or Kimi kills the shim on timeout. Native permission approval remains necessary for high-assurance use. Ordinary successful `kimi -p` runs may omit `Stop` and `SessionEnd`; ACP/Desktop supplies the full lifecycle. Plugin slash-command execution is host-version dependent, so the orchestrator assets also support explicit command-shaped Skill invocation.

## Tests

Run from the repository root with Python 3.12:

```sh
python3.12 -m unittest discover -s adapters/kimi-code/tests -v
```

Fixtures under `fixtures/` are copied from the M3 real CLI captures. Tests use temporary state roots and fake Unix-socket workers; they do not access a live Kimi or PACT home.
