# P2 — tool/agent coverage and enforcement: scope note

Status: planning input for the next milestone (docs/roadmap.md §5). Written while P1's release gate ran; no P2 code has started. One milestone stays in flight: P1 is closed on merge and tagged v0.2.0 before P2 begins.

## Gaps in scope (all P0/P1, dependencies: P1 done)

| Gap | What must become true | Evidence that closes it |
|---|---|---|
| G-07 | `run_code` (PTC) cannot mutate files or execute commands outside a PACT gate | inventory of its side effects; a gateable event or a capability restriction; a bypass test that fails today |
| G-08 | Native `subagent`/`subagent_fork` dispatch either routes through PACT persona/team semantics or is denied with a visible reason | persona/roster test plus a denial test; the existing `pact_agent` path must keep working |
| G-10 | A per-gate conformance matrix exists with direct-vs-bridged parity, a promotion policy, and doctor output of each gate's mode | matrix committed in docs; a test that fails when a gate is promoted without parity; doctor text/JSON |
| G-20 | `pact mode` can read/edit a per-gate shadow/enforce/off table, and doctor prints it | CLI test (edit + read-back) and doctor output |
| G-21 | Either `pact_task_{create,update,list,get}` fallback tools exist or the plan is amended to say why not | tool registration test or a docs amendment |
| G-22 | Doctor fails on an unmapped mutating tool; `MUTATING_TOOLS` is used and the DSH adapter declares a tool catalog | fake-catalog test that fails; catalog committed |
| G-26 | The tool vocabulary covers job/schedule/workflow/present and the rest; unmapped mutators cannot bypass gates | declared adapter catalog + completeness test over the real tool list |

## Known constraints carried from P1

- Mutating channels already gated: Bash (including `terminal_send`), Edit/Write, task tools (canonicalised), `Agent` via dispatch_gate. Not gated: `run_code`, native `subagent`/`subagent_fork`, `job_*`, `schedule_*`, `workflow`, `present`, `update_goal`.
- The dispatch gate's ownership-order limitation (create → spawn → assign) is recorded as G-32; P2 must not regress it.
- G-36 is closed by PR #6: the task-tool vocabulary is translated and proven against the real vendored gate. The remaining task-gate blockers are G-39 (PreToolUse parity), G-40 (owner/blocker composite) and G-41 (status semantics).
- The DSH adapter's tier is T2. Promotion to T3 requires `event.compact.pre`, which has no rendering seam; do not re-claim it.

## Evidence standard

Each gap closes only with a linked test or a live run; a declaration without a witness is a doctor failure. No vendor edits. Any new bypass test must fail before the fix and pass after.
## Lead decisions on the research's open questions

Source: docs/preparation/p2-enforcement-research.md (2026-11-30). Rulings taken now so P2 can start
implementation immediately after the P1 release.

1. **G-07 framing accepted.** Nested `run_code` tool calls traverse the shared guarded pipeline and
   are gated; direct Node/FS I/O inside a program is bounded only by the DSH file sandbox. P2 adds a
   `run_code_capability` policy (refuse danger-full-access / any session policy wider than
   workspace-write in enforce mode) and AMENDS G-07's criterion to say exactly that: tool-mediated
   mutations gated, direct I/O sandbox-bounded and declared. A bypass test must show the nested-deny
   probe (e.g. wait_filler_gate) and the policy refusal.
2. **G-21: plan amendment, not a second task board.** The host mounts agent-team before any fallback
   can trigger, and Team-mode-off makes the board itself raise TEAM_DISABLED. Amend the plan to state
   the fallback is unreachable on DSH and name the exact check that would reintroduce the need. Do
   NOT set `agent-team.defaultEnabled: true` in the PACT profile now (unverified override; would
   change the host default for every PACT session).
3. **office_\* are in scope for the catalog** and map to `Write` with `file_path`; verify in a
   profile that actually ships them, otherwise carry them as an explicitly-unverified catalog row.
4. **workflow and the remaining native mutators are denied in enforce mode** by the same
   `native_dispatch` rule as native subagents (keyed on `tool.native`, allow the anonymous
   cold-reviewer lane and `pact_agent`); no blanket exemption row.
5. **Matrix ownership:** the lead commits `docs/conformance/gate-matrix.json` as the SSOT with the
   architect's promotion policy rendered from it; doctor and tests read the same file.
6. **Ordering inside P2:** G-22/G-26 catalog + doctor guard first (it makes every later gate visible),
   then G-10/G-20 (matrix + mode), then G-07/G-08 policy rules, then G-21 plan amendment last (docs
   only). handoff_ordering_gate promotion is blocked by G-39 (PreToolUse parity), G-40
   (owner/blocker composite) and G-41 (status semantics); keep it out of P2's promotion set
   until those close.
