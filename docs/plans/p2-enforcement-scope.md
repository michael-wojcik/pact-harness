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
- `pact_task_metadata` is canonicalised as `TaskUpdate`, but the vendored gates read camelCase `taskId`/`status`, so the task-tool vocabulary translation is still missing (G-36). A P2 fix must prove it by running the real vendored gate against a bridge-shaped event.
- The DSH adapter's tier is T2. Promotion to T3 requires `event.compact.pre`, which has no rendering seam; do not re-claim it.

## Evidence standard

Each gap closes only with a linked test or a live run; a declaration without a witness is a doctor failure. No vendor edits. Any new bypass test must fail before the fix and pass after.
