# Surfaces PACT does not claim

PACT runs on more than one host, and every host has surfaces the others do not.
This file is the canonical declaration of what PACT does **not** provide on the
hosts it declares, so a reader never has to infer parity from silence. It encodes
the **Claude Code vs DSH vs Kimi Code vs Antigravity claim difference** — the four hosts
with concrete bridge claims to compare. The **mcp adapter claims nothing**
(`python/src/pact_harness/adapters/portable.py` ships an empty `CapabilitySet`,
tier T0), so its declared gap is the whole capability enum rather than a
difference row; `docs/platforms/mcp.md` states the consequence.

**Enumeration basis (not a claim of exhaustiveness).** The rows below are derived
from three sources: the capability enum in `python/src/pact_harness/capabilities.py` (30 values)
minus the capabilities Claude Code, DSH, Kimi Code, and Antigravity claim; the bridges'
declared-unsupported event and tool lists in `adapters/dsh/lib/events.js` (`UNSUPPORTED_EVENTS`),
`docs/conformance/kimi-code-claim-matrix.json`, and
`python/src/pact_harness/adapters/antigravity.py` (`UNSUPPORTED_EVENTS` and `UNSUPPORTED_TOOLS`);
and the product-scope exclusions recorded in
`docs/plan.md`, `docs/roadmap.md` (gap G-25) and platform declarations such as
`docs/platforms/dsh.md` (the SubagentStop / `validate_handoff` boundary). Three declaration kinds are used:

- **capability** — the surface is a value in the capability enum; the row states which
  adapters claim it. A row typed capability binds to that enum member.
- **event-coverage** — the row binds to a bridge declaration that names the event or tool
  it cannot emit, plus the capability it would require.
- **product-scope** — the surface is product scope, not a capability: it is declared in
  the plan/roadmap or a platform document, and the row cites the file and the literal
  text it depends on. **No code binding is fabricated for these rows.**

**Availability directions.** The Availability column states which way the claim
difference points, in six directions: `Claude Code only` (claimed by Claude Code,
and not by any other shipped adapter), `Claude Code and Kimi Code only` (claimed
by Claude Code and Kimi Code, and not by DSH, Antigravity, or MCP), `Claude Code and DSH only`
(claimed by Claude Code and DSH, and not by Kimi Code, Antigravity, or MCP),
`Claude Code, DSH, and Kimi Code only` (claimed by Claude Code, DSH, and Kimi Code,
and not by Antigravity or MCP), `No adapter claims it` (absent everywhere), and
`DSH only` (claimed on DSH, not any other shipped adapter).
Each direction is enforced in both directions by `python/tests/test_docs_unsupported.py`;
an unrecognised leading phrase is a test failure, not a silent pass. There are no
`DSH only` rows today — the direction exists so the first honest row has a place to land.

`python/tests/test_docs_unsupported.py` parses this file and asserts each row's
declaration kind and binding, and fails if a capability row names a capability that
does not exist, or a product-scope row loses its citation.

| Surface | Kind | Declared where | Availability | Consequence |
|---|---|---|---|---|
| Statusline | product-scope | `docs/roadmap.md::statusline` | Claude Code only | No PACT statusline off Claude Code; session state is available from `pact doctor`, `pact paths` and the host UI instead. |
| Notifications via Claude channels | product-scope | `docs/roadmap.md::notifications via Claude channels` | Claude Code only | No PACT-driven OS notifications off Claude Code; the host UI and session log are the surface. |
| Telegram | product-scope | `docs/plan.md::Telegram` + `python/src/pact_harness/playbook/compile.py::telegram-setup.md` | Not shipped on any host | `telegram-setup` is excluded from every non-Claude playbook; there is no Telegram bridge and no `pact-telegram` MCP entry. |
| Plan-tool integration | product-scope | `docs/roadmap.md::plan-tool integration` | Native plan mode where hosts ship it; no PACT integration on any | DSH ships a human `/plan` plan mode — a `planMode` service with `get`/`set`, a logged `plan/mode` session event with a `plan` projection, and an `exit_plan_mode` tool that presents the plan for a native review ask. PACT's plan workflow (`docs/plans/`, `/PACT:plan-mode`) is its own and does not declare, observe or drive the host mode, and no PACT gate or tool bridges the host plan artifact or its review. |
| PreCompact (`event.compact.pre`) | event-coverage | `Capability.EVENT_COMPACT_PRE` + `adapters/dsh/lib/events.js::event.compact.pre` + `python/src/pact_harness/adapters/antigravity.py::EVENT_COMPACT_PRE` | Claude Code and Kimi Code only; DSH and Antigravity declared unsupported | `precompact_state_reminder.py` is disabled on DSH and Antigravity and `pact doctor` prints the declaration; recovery is journal-based (P4), not pre-compaction instruction injection. On DSH, a known alternative exists and is deliberately not pursued: `ctx.compaction` is a replaceable host surface (an abstract `CompactionEngine`, one implementation per context), so a delegating engine could inject the reminder — but that replaces host compaction policy and would reverse this declaration (C7 in `docs/plans/dsh-plugin-inventory.md`). |
| custom_instructions rendering (`ui.compact.instructions`) | capability | `Capability.UI_COMPACT_INSTRUCTIONS` | Claude Code only; unclaimed on DSH, Kimi Code, and Antigravity | No compaction-instruction channel on DSH, Kimi Code, or Antigravity; the same limitation as PreCompact, declared once here. |
| GUI compact on DSH | product-scope | `docs/platforms/dsh.md::human GUI step` | Human step on DSH | The model cannot trigger compaction; the user runs `/compact` and then `/PACT:bootstrap`. Host auto-compaction may still run on overflow. |
| SubagentStop validation on DSH (`validate_handoff`) | product-scope | `docs/platforms/dsh.md::DSH has no SubagentStop control channel; subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff` + `docs/conformance/claim-matrix.json::DSH has no SubagentStop control channel; subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff` | No SubagentStop control channel on DSH; only shadow records the would-block | DSH has no SubagentStop control channel, and subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff (the installed observe-only API also supplies no hook_event_name, agent_type or transcript_path). The real worker adapter forwards only provider and stopReason, discarding transcript, last message, background jobs and loop-guard inputs; it does not forward the installed optional camelCase lastAssistantMessage either. The pinned upstream v4.9.5 SubagentStop hook inputs therefore never reach validate_handoff on DSH. No SubagentStop block feedback can render at end of a subagent, so validate_handoff stays shadow / parity blocked (P4) and is not promoted. The declaration is documentation-level only: the adapter deliberately emits no runtime warning for this boundary. This is product scope, not a fabricated capability enum value. |
| SessionEnd (`event.session.end`) | event-coverage | `Capability.EVENT_SESSION_END` + `python/src/pact_harness/adapters/antigravity.py::EVENT_SESSION_END` | Claude Code, DSH, and Kimi Code only; Antigravity declared unsupported | `session_end.py` does not run on Antigravity because Antigravity `hooks.json` has no `SessionEnd` lifecycle event; `pact doctor --adapter antigravity` prints the declaration. |
| SubagentStart (`event.agent.start`) | event-coverage | `Capability.EVENT_AGENT_START` + `python/src/pact_harness/adapters/antigravity.py::EVENT_AGENT_START` | Claude Code, DSH, and Kimi Code only; Antigravity declared unsupported | `peer_inject.py` and the `SubagentStart` registration of `roster_writer.py` do not run on Antigravity; deterministic `conversationId != rootConversationId` teammate pinning plus parent `PostToolUse` (`invoke_subagent`) child-UUID persona upgrade and roster mirroring run instead. |
| SubagentStop (`event.agent.stop`) | event-coverage | `Capability.EVENT_AGENT_STOP` + `python/src/pact_harness/adapters/antigravity.py::EVENT_AGENT_STOP` | Claude Code, DSH, and Kimi Code only; Antigravity declared unsupported | `validate_handoff.py` does not run on Antigravity because Antigravity `hooks.json` has no `SubagentStop` event; `pact doctor --adapter antigravity` prints the declaration, and the generalized MCP PACT Board (`pact_task_update`) owns durable 6-field HANDOFF format validation (5 required keys with non-empty `produced`; `reasoning_chain` optional) and journaling. |
| TeammateIdle (`event.agent.idle`) | event-coverage | `Capability.EVENT_AGENT_IDLE` + `python/src/pact_harness/adapters/antigravity.py::EVENT_AGENT_IDLE` | Claude Code and DSH only; Kimi Code and Antigravity declared unsupported | `teammate_idle.py` does not run on Kimi Code or Antigravity because neither host exposes a `TeammateIdle` hook event; coordinate idle/completion state via native/MCP messaging (`PostInvocation`/`PreInvocation` board drain on Antigravity) and session journals. |
| TaskCompleted (`event.task.completed`) | event-coverage | `Capability.EVENT_TASK_COMPLETED` + `python/src/pact_harness/adapters/antigravity.py::EVENT_TASK_COMPLETED` | Claude Code, DSH, and Kimi Code only; Antigravity declared unsupported | `agent_handoff_emitter.py` does not run on Antigravity because Antigravity exposes neither a native task board nor a `TaskCompleted` hook event; the MCP PACT Board (`PACT_HOME/antigravity/board/`) writes canonical `task_created` and `agent_handoff` events to `session-journal.jsonl`. |
| PostCompact (`event.compact.post`) | event-coverage | `Capability.EVENT_COMPACT_POST` + `python/src/pact_harness/adapters/antigravity.py::EVENT_COMPACT_POST` | Claude Code, DSH, and Kimi Code only; Antigravity declared unsupported | `postcompact_archive.py` does not run on Antigravity because Antigravity `hooks.json` has no `PostCompact` event; use `/pact-refresh` or `/pact-pause` to checkpoint context manually. |
| Native task board (`native.task.board`) | event-coverage | `Capability.NATIVE_TASK_BOARD` + `python/src/pact_harness/adapters/antigravity.py::NATIVE_TASK_BOARD` | Claude Code and DSH only; Kimi Code and Antigravity declared unsupported | Both Kimi Code (`PACT_HOME/kimi-code/board/`) and Antigravity (`PACT_HOME/antigravity/board/`) coordinate tasks via the generalized harness MCP PACT Board (`pact_team_*`, `pact_task_*`, `pact_message_*`). Antigravity exposes no native `TaskCreate`/`TaskUpdate` tools (`UNSUPPORTED_TOOLS`), so `handoff_ordering_gate.py` and `task_lifecycle_gate.py` are declared unsupported and `acceptance_stall_launcher`, `dispatch_gate`, and `merge_guard_pre` (where `PostToolUse.result` supplies `run_command` stdout/exit code but `ask_question` output stays unexposed) stay shadowed under `--mode enforce` unless explicitly opted in via `--enforce-gate`. |
| Native transcript (`native.transcript`) | capability | `Capability.NATIVE_TRANSCRIPT` | Claude Code and Kimi Code only | Neither DSH nor Antigravity claims Claude Code's transcript format; hooks that read a transcript path see a host-native path, a synthesised field, or its absence, and must degrade. |
| Native instruction file (`native.instruction_file`) | capability | `Capability.NATIVE_INSTRUCTION_FILE` | Claude Code only | DSH delivers instructions through the persona/system prompt (and AGENTS.md where the host reads it), Kimi Code uses managed plugin instructions, and Antigravity loads plugin `rules/AGENTS.md` / `GEMINI.md` rather than `.claude/CLAUDE.md`; the Claude instruction-file channel is unused. |
| Cancel a running tool call (`control.tool.cancel`) | capability | `Capability.CONTROL_TOOL_CANCEL` | No adapter claims it | A refused call is prevented before dispatch; no host cancels one after it starts. |
| Mid-turn steering (`control.turn.steer`) | capability | `Capability.CONTROL_TURN_STEER` | No adapter claims it | Turn-end refusals are delivered as block feedback / best-effort steering; no host exposes true mid-turn steering. |
| Spawn-time context injection (`control.spawn.inject`) | capability | `Capability.CONTROL_SPAWN_INJECT` | No adapter claims it | No host injects content into a child at spawn; the DSH bridge injects the persona at `agent/created` instead. |

**Related declarations.** Declared-unsupported events and tools are also printed by
`pact doctor` (the event-coverage table), and the per-adapter tier is derived from
`capabilities.py`, never configured — see `docs/platforms/dsh.md`,
`docs/platforms/kimi-code.md`, `docs/platforms/antigravity.md`, and `docs/platforms/mcp.md`.
A new unsupported surface must be added here and to the declaration it binds to;
the docs test fails either way if it is not.
