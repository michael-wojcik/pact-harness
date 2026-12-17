# Surfaces PACT does not claim

PACT runs on more than one host, and every host has surfaces the others do not.
This file is the canonical declaration of what PACT does **not** provide on the
hosts it declares, so a reader never has to infer parity from silence. It encodes
the **Claude Code vs DSH claim difference** — the two hosts with concrete bridge
claims to compare. The **mcp adapter claims nothing**
(`python/src/pact_harness/adapters/portable.py` ships an empty `CapabilitySet`,
tier T0), so its declared gap is the whole capability enum rather than a
difference row; `docs/platforms/mcp.md` states the consequence.

**Enumeration basis (not a claim of exhaustiveness).** The rows below are derived
from three sources: the capability enum in `python/src/pact_harness/capabilities.py` (30 values)
minus the capabilities Claude Code and the DSH bridge claim; the bridge's declared-unsupported
event list in `adapters/dsh/lib/events.js` (`UNSUPPORTED_EVENTS`); and the product-scope exclusions recorded in
`docs/plan.md`, `docs/roadmap.md` (gap G-25) and platform declarations such as
`docs/platforms/dsh.md` (the SubagentStop / `validate_handoff` boundary). Three declaration kinds are used:

- **capability** — the surface is a value in the capability enum; the row states which
  adapters claim it. A row typed capability binds to that enum member.
- **event-coverage** — the row binds to a bridge declaration that names the event it
  cannot emit, plus the capability it would require.
- **product-scope** — the surface is product scope, not a capability: it is declared in
  the plan/roadmap or a platform document, and the row cites the file and the literal
  text it depends on. **No code binding is fabricated for these rows.**

**Availability directions.** The Availability column states which way the claim
difference points, in three directions: `Claude Code only` (claimed by Claude Code,
not DSH), `No adapter claims it` (absent everywhere), and `DSH only` (claimed on DSH,
not Claude Code). Each direction is enforced in both directions by
`python/tests/test_docs_unsupported.py`; an unrecognised leading phrase is a test
failure, not a silent pass. There are no `DSH only` rows today — the direction exists
so the first honest row has a place to land.

`python/tests/test_docs_unsupported.py` parses this file and asserts each row's
declaration kind and binding, and fails if a capability row names a capability that
does not exist, or a product-scope row loses its citation.

| Surface | Kind | Declared where | Availability | Consequence |
|---|---|---|---|---|
| Statusline | product-scope | `docs/roadmap.md::statusline` | Claude Code only | No PACT statusline off Claude Code; session state is available from `pact doctor`, `pact paths` and the host UI instead. |
| Notifications via Claude channels | product-scope | `docs/roadmap.md::notifications via Claude channels` | Claude Code only | No PACT-driven OS notifications off Claude Code; the host UI and session log are the surface. |
| Telegram | product-scope | `docs/plan.md::Telegram` + `python/src/pact_harness/playbook/compile.py::telegram-setup.md` | Not shipped on any host | `telegram-setup` is excluded from every non-Claude playbook; there is no Telegram bridge and no `pact-telegram` MCP entry. |
| Plan-tool integration | product-scope | `docs/roadmap.md::plan-tool integration` | Native plan mode on both hosts; no PACT integration on either | DSH ships a human `/plan` plan mode — a `planMode` service with `get`/`set`, a logged `plan/mode` session event with a `plan` projection, and an `exit_plan_mode` tool that presents the plan for a native review ask. PACT's plan workflow (`docs/plans/`, `/PACT:plan-mode`) is its own and does not declare, observe or drive the host mode, and no PACT gate or tool bridges the host plan artifact or its review. |
| PreCompact (`event.compact.pre`) | event-coverage | `Capability.EVENT_COMPACT_PRE` + `adapters/dsh/lib/events.js::event.compact.pre` | Claude Code only; DSH declared unsupported | `precompact_state_reminder.py` is disabled on DSH and `pact doctor` prints the declaration; recovery is journal-based (P4), not pre-compaction instruction injection. A known alternative exists and is deliberately not pursued: `ctx.compaction` is a replaceable host surface (an abstract `CompactionEngine`, one implementation per context), so a delegating engine could inject the reminder — but that replaces host compaction policy and would reverse this declaration (C7 in `docs/plans/dsh-plugin-inventory.md`). |
| custom_instructions rendering (`ui.compact.instructions`) | capability | `Capability.UI_COMPACT_INSTRUCTIONS` | Claude Code only; unclaimed on DSH | No compaction-instruction channel on DSH; the same limitation as PreCompact, declared once here. |
| GUI compact on DSH | product-scope | `docs/platforms/dsh.md::human GUI step` | Human step on DSH | The model cannot trigger compaction; the user runs `/compact` and then `/PACT:bootstrap`. Host auto-compaction may still run on overflow. |
| SubagentStop validation on DSH (`validate_handoff`) | product-scope | `docs/platforms/dsh.md::DSH has no SubagentStop control channel; subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff` + `docs/conformance/claim-matrix.json::DSH has no SubagentStop control channel; subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff` | No SubagentStop control channel on DSH; only shadow records the would-block | DSH has no SubagentStop control channel, and subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff (the installed observe-only API also supplies no hook_event_name, agent_type or transcript_path). The real worker adapter forwards only provider and stopReason, discarding transcript, last message, background jobs and loop-guard inputs; it does not forward the installed optional camelCase lastAssistantMessage either. The pinned upstream v4.9.5 SubagentStop hook inputs therefore never reach validate_handoff on DSH. No SubagentStop block feedback can render at end of a subagent, so validate_handoff stays shadow / parity blocked (P4) and is not promoted. The declaration is documentation-level only: the adapter deliberately emits no runtime warning for this boundary. This is product scope, not a fabricated capability enum value. |
| Native transcript (`native.transcript`) | capability | `Capability.NATIVE_TRANSCRIPT` | Claude Code only | DSH does not claim it; hooks that read a transcript path see the synthesised field or its absence, and must degrade. |
| Native instruction file (`native.instruction_file`) | capability | `Capability.NATIVE_INSTRUCTION_FILE` | Claude Code only | DSH delivers instructions through the persona/system prompt (and AGENTS.md where the host reads it); the Claude instruction-file channel is unused. |
| Cancel a running tool call (`control.tool.cancel`) | capability | `Capability.CONTROL_TOOL_CANCEL` | No adapter claims it | A refused call is prevented before dispatch; no host cancels one after it starts. |
| Mid-turn steering (`control.turn.steer`) | capability | `Capability.CONTROL_TURN_STEER` | No adapter claims it | Turn-end refusals are delivered as block feedback / best-effort steering; no host exposes true mid-turn steering. |
| Spawn-time context injection (`control.spawn.inject`) | capability | `Capability.CONTROL_SPAWN_INJECT` | No adapter claims it | No host injects content into a child at spawn; the DSH bridge injects the persona at `agent/created` instead. |

**Related declarations.** PreCompact's unsupported declaration is also printed by
`pact doctor` (the event-coverage table), and the per-adapter tier is derived from
`capabilities.py`, never configured — see `docs/platforms/dsh.md` and
`docs/platforms/mcp.md`. A new unsupported surface must be added here and to the
declaration it binds to; the docs test fails either way if it is not.
