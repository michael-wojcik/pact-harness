# Feasibility memo — plan-mode control (P6 Option C)

> Spike run 2026-12-05, read-only, against the installed DSH app 0.2.2-rc.5 (app.asar) and pact-harness main @9948504. Three lanes: preparer (host truth), architect (design space), security (safety). No product files changed.
>
> Naming: **milestone P6** is the next product milestone after P5 — the roadmap references it as the scoping input for docs/plans/dsh-plugin-inventory.md and defers the plan-mode brief to "P6 planning", but **the roadmap has no P6 row yet**; this plan is defining it. **Post-P6 candidates** are deferred past this plan and are not a committed milestone (the roadmap has no such row either).

## Question

Is PACT control of DSH's native plan mode — enter, exit, or owning the review — feasible and advisable in P6?

## Verdict

**NIL for P6 control.** The strongest honest shape (bridge-driven enter + host-native reviewed exit) is **technically possible** but **not advisable in P6**: no PACT-owned user-visible behavior, a false-provenance narration injected into the transcript, a subagent trap, and an advisory-only host mode that cannot enforce design-first. **Full control is not honestly claimable.** Observe-only is technically possible without an ABI change but has **no consumer today**. Enforcement, if wanted, is a separate PACT-owned gate candidate (post-P6).

## Evidence — enter

| Path | Mechanism | Timing | Attribution |
|---|---|---|---|
| /plan (user) | command handler: bare -> active; /plan <msg> -> active + steer; /plan off -> inactive (index.ts:236-275) | via set() | command/run name 'plan' logged |
| planMode.set(agent,true) (plugin/bridge) | public service; returns committed / queued / cancelled / noop (index.ts:422-462) | no open turn -> commits immediately; open turn -> queued to the next accepted pre-step (:389-391, :464-475) | bare plan/mode, no actor/intent |

What entering changes for the agent — all soft: (a) the deployment `plan:policy` systemPrompt section renders while active (index.ts:199-215; guidance text at dsh-base/cordis.patch.yml:340-350); (b) a one-sentence user-switch narration is injected on committed switches (:477-483); (c) exit_plan_mode becomes admissible from the first active step (:13-18, :376-377); (d) **no capability restriction** — README:12: "every tool remains available". Entering is guidance + a tool disclosure + narration, not enforcement.

Who can enter: a mounted plugin can (public service; README permits non-command drivers). An agent/model cannot: no enter tool is registered and /plan is a human command.

## Evidence — exit

- **exit_plan_mode (the only reviewed exit):** admission requires logged active + a plan markdown starting "# " (:302-309); review via userQuestions.ask with intent {kind:'plan-review', approve, callId} (:310-330); approve appends a silent pending exit at the next accepted pre-step (:350-360); dismissal or keep-planning leaves plan mode active.
- **/plan off (user):** set(false), attributable via command/run name 'plan' args 'off' + command/done.
- **plugin set(agent,false):** callable, no review, no consent, **unattributable** (bare plan/mode only).
- No second reviewed-exit path exists.
- **Subagents:** userQuestions.assertLiveRoot throws DELEGATED_CALLER for subagent-origin sessions (dsh-user-questions/src/index.ts:155-175); a child put into plan mode cannot leave through the sanctioned tool.

## Evidence — observation

- plan/mode is a session event the bridge already receives (adapters/dsh/index.js:1697; it currently ignores the type). A bridge-local fold of {active, pending} needs **no ABI change**; a PACT hook consuming it would need a versioned EventV1 kind (abi.md section 8 rejects unknown keys).
- The native review ask is delivered through an agent-scoped `user-questions/request` waterfall — observing it means joining the delivery path (a listener can consume it, abort it, or delay the user prompt). Interference, not observation.
- **Clean channel:** exit_plan_mode is an ordinary tool call. The bridge's tools/pre-execute sees the plan markdown and callId; post-execute sees {approved}. No waterfall participation, no duplicate ask.
- **Attribution by inference:** reviewed exit = tool call + result + plan/mode; user exit = command/run; programmatic exit = bare plan/mode only (not attributable).

## Evidence — reachability, resume/fork

- ctx.planMode is a public cordis service; any mounted plugin can resolve it. No other installed bundle consumes it today. Agents cannot reach services directly.
- Plan state is per-session and log-folded: survives resume, fork, and compaction; newly spawned agents start inactive; forked agents inherit logged state; a team sharing one session shares the mode.
- The service's pendingIntents are in-memory: an approved-but-not-yet-appended exit can be lost if a resume lands before the next accepted pre-step.

## Lane verdicts

- **preparer** — shapes table: observe-only yes; enter + host-native reviewed exit yes (strongest honest shape); programmatic exit callable but claim-limited; full control **not honestly claimable**; reviewed exit host-only; subagent review host-refused. Spine: *drivability is not reviewed control.*
- **architect** — **nil**: no behavior beyond /plan; enter-only duplicates with an unrequested approval; the double-ask is deterministic because the host guidance says "a conversational agreement approves nothing"; set(false) is a model-initiated /plan off; the ABI directive needs a vendor hook that does not exist + directive v2; observe-and-mirror is consumer-less; enforcement is undeliverable by plan mode (README:12).
- **security** — **no safe shape**: guidance-only state dishonesty ("in plan mode" while tools remain available); programmatic enter injects the false claim "The user switched this session to plan mode"; subagent trap via DELEGATED_CALLER; boundary-queued mid-task hijack; no consumer. Observation only through the tool channel; four flip conditions.

## Synthesis — why nil

1. **No user-visible delta.** The user already has /plan; PACT entering plan mode adds an approval the user did not request.
2. **Deterministic double-ask.** The host guidance states that conversational agreement approves nothing; PACT's plan-mode approval is exactly that.
3. **False provenance.** A programmatic set() narrates as a user action, mis-attributing PACT's act to the user in the transcript.
4. **Subagent trap.** DELEGATED_CALLER makes the sanctioned exit unreachable for delegated sessions.
5. **Advisory-only.** No tool/permission lock; asserting "plan mode" while edits remain possible is a state-honesty problem.
6. **No consumer.** Observation has nothing to feed.

## Flip conditions (post-P6 candidates)

1. A host actor/intent or setter-provenance field on plan/mode, or any API distinguishing a user switch from a programmatic one.
2. Human-interaction support for delegated agents, or a host rule that plan mode cannot be set on subagent sessions.
3. Real enforcement semantics (tool/permission lock) in plan mode — still safe only user-initiated.
4. A concrete PACT consumer that needs to drive the mode, plus a user-mediated confirmation surface.

## Host-gap notes (upstream candidates, not PACT work)

- plan/mode carries no actor/intent.
- Programmatic set() narrates as a user action (a provenance bug affecting any setter).
- Subagent-origin sessions cannot open the plan review.

## Recommendation

- **Close Option C for P6**: no control, no capability claim.
- **Observation is out unless the lead defines a consumer.** If adopted later: bridge-local plan/mode fold + the exit_plan_mode tool channel; no waterfall listener.
- If "PACT enforces design-first" is the real goal, open it as a **separate PACT-owned gate/policy candidate (post-P6)** with a PACT-owned plan-approval marker — not as plan-mode control.
- Record the decision with these flip conditions rather than an indefinite deferral.
