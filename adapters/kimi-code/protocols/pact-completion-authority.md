## Kimi Code execution contract

Use the `pact` MCP board tools with their exact schemas and required `task_id` plus `{project_dir, session_id, team, actor}` context. `pact_team_create` explicitly provisions the team once; `pact_member_add` binds each specialist. Fresh and resumed Agent calls require `description` and `prompt`, run serially, and use `subagent_type` only for fresh dispatch. Resume requires the persisted `resume=<agent-id>` and must return that same id. Durable board messages do not natively wake an idled Agent: after the task update and message, call `Agent(description=..., prompt=..., resume=<agent-id>)` to drain, acknowledge, and continue.

## Completion Authority

> **Purpose**: Lead-only completion of teammate-owned tasks. Acceptance is a three-step acceptance-and-wake sequence (status flip FIRST, then durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)`); rejection is dual-channel (metadata write FIRST, then durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)`).
>
> **Audience**: PACT team-lead (orchestrator). Teammate-side rules live in [pact-agent-teams §On Completion](../skills/pact-agent-teams/SKILL.md#on-completion--handoff-required) and [pact-agent-teams §On Rejection](../skills/pact-agent-teams/SKILL.md#on-rejection-wake-signal-receipt).

You — the team-lead — are the **only** actor who marks teammate-owned tasks `completed`. Teammates write HANDOFFs to `metadata.handoff`, idle on `intentional_wait{reason=awaiting_lead_completion}`, and wait for your acceptance. The `pact_task_update(status="completed")` flip is the load-bearing approval action; the paired durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` is the load-bearing wake.

`blockedBy` is pull-only at the platform level — the platform does NOT push a wake on blocker resolution; `blockedBy` is computed at `pact_task_list` query time. Idle teammates cannot self-wake to re-poll, so the durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` is paired with each metadata or status write that resolves their wait.

### Dispatch recovery

Use this ordered tree for a dispatch or messaging failure. Roles are explicit: the affected teammate self-helps in A and relays in G; the lead owns B–F and the final blocker report. Do not start with a respawn, and do not treat a harness label as proof of the cause.

A. **Check the MCP surface.** Verify that the managed `pact-harness` plugin and `pact` MCP server are healthy. Use the exposed `mcp__pact__pact_*` tools with exact schemas.
B. **Verify the board team.** Call `pact_team_get`; create only an initially absent team with `pact_team_create`, preserve its lead actor/token, and bind each specialist with `pact_member_add`.
C. **Validate fresh Agent arguments.** Use `description`, `prompt`, and `subagent_type` only, with exactly one `PACT_BOARD_MEMBER` line. Native `name` and `team_name` arguments are not used.
D. **Consume the parent result.** Record the returned id and actual type. Do not dispatch another specialist until the result arrives.
E. **Resume by persisted identity.** Use `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` without `subagent_type`; require the same returned id and board member.
F. **Recover through the board.** Use `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` and `pact_message_list`/`pact_message_ack`, never a legacy config or task file.
G. **Report tool failures.** Stop work and repair managed plugin/MCP activation before fresh dispatch.
H. **Stop on messaging failure.** Idle without self-waking until the board path is healthy and the lead resumes you.

### Acceptance — three-step update/send/resume sequence (`pact_task_update` FIRST)

1. `pact_task_update(task_id, project_dir, session_id, team, actor, status="completed")` — status flip; auto-unblocks tasks with `blockedBy=[<id>]`
2. `pact_message_send(project_dir, session_id, team, actor, to="<teammate>", task_id=<id>, message="[team-lead→<teammate>] Task #<id> accepted. Work complete.", summary="Task accepted")` — persist the acceptance notice
3. `Agent(description="Wake <teammate> for accepted work", prompt="PACT_BOARD_MEMBER=<teammate>\n\nDrain and acknowledge the acceptance, then claim the next eligible task.", resume=<persisted-agent-id>)` — omit `subagent_type`, wait for the parent result, and require the same agent id

All three steps are **required**, in order. Board messages do not natively wake an idled Agent, so sending without the resume leaves the teammate idle. If the send fails, retry it before the resume. After the resume result, verify that the teammate drained the message and advanced its task state.

An acceptance-stall stop never accepts, rejects, or sends a wake for you; its stop text names the denied call, each pending task and its owner, and the ways out.

The gate counts only calls to these tools, each of which changes something or messages someone: `Edit`, `MultiEdit`, `Write`, `NotebookEdit`, `Bash`, `pact_task_create`, `pact_task_update`, `TaskStop`, `pact_message_send`, `Agent`, `Task`, `CronCreate`, `CronDelete`, `Workflow`, `RemoteTrigger`, `PushNotification`, `EnterWorktree`, `ExitWorktree` and `KillShell`. A call to any other tool is never counted or denied. A `Bash` call is not counted when it is a foreground command made only of read-only commands (`cat`, `jq`, `ls`, `grep`, `stat`, `date`, `test`, and `git` and `gh` reads such as `git status`, `git diff`, `git log` and `gh pr view`) joined by `|`, `&&`, `||`, `;` or a line break, with no redirect to a file and no command substitution. Any other shell command is counted, including a `git` or `gh` command that changes something, asks for a program itself, writes a file, or opens a browser. A `REPL` or `Poll` wrapper call is not counted, and each tool call made inside a wrapper is judged as listed here.

The first two counted calls run. The third and fourth are denied and the turn goes on; the fifth and each later one are denied and end the turn. The exception is a call sent directly, not inside a `REPL` or `Poll` wrapper, in the same message as the first denial: it is denied and the turn goes on, unless a call made inside a wrapper, or one the gate could not find in the session transcript, was already denied.

These stay available throughout and are not counted: a `pact_task_update` on any teammate-owned task that completes it or rejects its current revision, and one that deletes (`status="deleted"`) a pending teachback task; one further `pact_task_update` per teammate-owned task that changes its metadata (your review record, a re-stamp; on a pending teachback task a write that changes the submission, its revision, or the task's owner, subject or status is counted); the paired wake for each decided task, which is a `pact_message_send` to that task's owner whose text names `Task #<id>`, sent after its `pact_task_update` succeeds, and one message may name several decided tasks of that owner; one shutdown request or `TaskStop` for each teammate, named by its name or its agent id, which does not clear the stop; one HALT message to each teammate; and, for a HALT or a blocker report, a `pact_task_create` of the signal task (`metadata.type` `"blocker"` or `"algedonic"`), one `pact_task_update` per task that only adds `blockedBy` or `blocks` edges to or from a signal task, and one `pact_task_update` that completes each signal task. Each decided task carries its own wake, so several decisions followed by their wakes all stay available; retry a failed wake with identical text before you send that owner anything else — a different message to that owner retires the wake, and the retry then counts. A decision that does not land, including one another hook refuses, and its wake are each uncounted three times; a fourth attempt is counted. Any other `pact_message_send` counts as non-resolution.

When a `REPL` or `Poll` call returns an acceptance-stall notice, decide the pending tasks it names before anything else. While a teachback awaits your decision, decide it before any other counted call, including work described here for another teammate: the redundant confirm, a nudge, a dispatch, and arming a watcher all wait until no teachback is pending. A HALT and a blocker report do not wait: the HALT messages, the signal task, its block edges and closing it are not counted. A denied call did not run. A denial can name a task before its teammate's notify message reaches you: read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` and decide from it. After the first denial, use the delivered payload and perform the normal update/send/resume pair in the same turn. If a payload is no longer in your context, refresh it through `pact_task_get(...).task.metadata`.

Only an observed change in the pending target, revision, or submission content, or a new prompt the user typed, including one typed while you are working and one typed after your own edit of a pending teachback, resets the stopped latch; a failed resolution, member deactivation, unrelated message, or unavailable board task does not. A pending task whose board read fails stays pending until `pact_task_get` succeeds or the task is removed through a valid lead transition.

### Rejection — three-step update/send/resume sequence (`pact_task_update` FIRST)

1. `pact_task_update(task_id, project_dir, session_id, team, actor, metadata={"teachback_rejection": {...}})` (Task A) OR `pact_task_update(task_id, project_dir, session_id, team, actor, metadata={"handoff_rejection": {...}})` (Task B) — payload `{reason, corrections, since, revision_number}`; for `since`, write the current UTC time to the second. Never reject through `status="deleted"` or reject a deleted task.
2. `pact_message_send(project_dir, session_id, team, actor, to="<teammate>", task_id=<id>, message="[team-lead→<teammate>] Rejected on Task #<id>. REJECTION-PAYLOAD-BEGIN reason: <one-line summary> corrections: [<correction 1>, <correction 2>, ...] since: <canonical_since() output> revision_number: <the revision being rejected> REJECTION-PAYLOAD-END The payload is a verbatim copy of metadata.{teachback,handoff}_rejection. Revise.", summary="Rejected; revise")` — persist the corrections
3. `Agent(description="Wake <teammate> for revision", prompt="PACT_BOARD_MEMBER=<teammate>\n\nDrain and acknowledge the rejection, revise the same task, and resubmit the full payload with an incremented revision_number.", resume=<persisted-agent-id>)` — omit `subagent_type`, wait for the parent result, and require the same agent id

All three steps are **required**, in order. The resume is what un-idles the teammate; the board message alone cannot do so. The teammate clears `intentional_wait`, applies the corrections, and resubmits the full object on the same task. **3+ rejection cycles** on the same task is an imPACT META-BLOCK signal.

**Teammate self-completion carve-outs (predicate-witnessed)** — narrow exemptions where the teammate marks `completed` themselves:

| Carve-out | Trigger | Rule |
|---|---|---|
| Signal-tasks | `metadata.completion_type == "signal"` AND `metadata.type ∈ {"blocker", "algedonic"}` | Blocker- and algedonic-signal tasks self-complete; the task IS the signal, no HANDOFF to judge. Auditor observation tasks carry `completion_type="signal"` with NO `metadata.type`, so this predicate does not witness them — they self-complete as documented practice in the serial Audit Protocol, not as a predicate-witnessed exemption. Do NOT add `metadata.type` to an auditor dispatch to make it fit the predicate; the carve-out set is a policy surface, not a template detail. |
| Secretary session briefing + memory-save | The active board member has `agent_type="pact-secretary"` and is both task owner and completing actor | Secretary self-completes its session-briefing deliverable and memory-save tasks. Self-completion does not end the secretary's role. Verify the binding through `pact_team_get` and the Agent result; tasks and messages remain available for later harvest. |

Signal self-completion never bypasses Task A teachback before specialist work. Accepted teachback and HANDOFF submissions are immutable to teammates until the lead rejects them and requests a revision. Cross-owner dependency wiring is lead-issued, and deleted tasks cannot enter acceptance or rejection transitions. Verify the secretary binding and task owner through `pact_team_get` and `pact_task_get(task_id, project_dir, session_id, team, actor)`, not a legacy team config or task file.

**Related (dispatch surface)**: `member.agentType="pact-secretary"` also gets a dispatch carve-out — no TEACHBACK (single-task dispatch). Second agentType-keyed carve-out, serial to `SELF_COMPLETE_EXEMPT_AGENT_TYPES` (completion, above); two frozensets, two behavioral surfaces, fully decoupled. See `agents/pact-orchestrator.md` §11 + `commands/bootstrap.md`.

**Lead-driven force-completion (separate path, not predicate-witnessed)**:

| Path | Trigger | Rule |
|---|---|---|
| imPACT termination | `metadata.terminated == true` | Stop an active native background task id with `TaskStop` when present, then use lead-issued `pact_task_update(status="completed", metadata={"terminated": true, "reason": "..."})` and `pact_member_remove` after the terminal Agent result. See [imPACT.md](../commands/imPACT.md). The lead writes this transition directly; it is not a teammate self-completion exemption. |

**`pact_task_get` metadata contract**: read the HANDOFF through `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.handoff`, using the realigned active board `team` and the lead's protected actor binding:

```
pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.handoff
```

After the teammate's Agent result arrives, drain `pact_message_list`, inject the notify payload into context, and acknowledge only the delivered message ids. Validate the payload against `pact_task_get(...).task.metadata.handoff` before accepting or rejecting. The board read and the message payload must agree; a missing or diverging board value is an integrity finding to resolve before the status transition. Accepted HANDOFF content is immutable to teammates unless the lead explicitly rejects it and requests a revision.

### Crossed-Wake Idles: Discriminate by Timestamp Direction

Your durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` races the teammate's turn-end idle notification: inbox
files are written asynchronously on delivery, so a teammate's idle notification can
reach you AFTER your directive send while the teammate has not yet seen the wake. This
happens at every wait-resolution seam — teachback acceptance, HANDOFF acceptance,
commit confirmation, rejection — and identically under in-process and tmux
teammateMode: the race is delivery-ordering, not mode-specific. The
teachback-acceptance seam named here is this delivery-ordering race — your wake
crossing the teammate's idle notification — not the disk-read stranding race the
pact_task_update-first pair ordering removed. The idle
notification alone cannot distinguish "idle because my wake has not landed yet"
from "idle because the teammate stalled".

Discriminate by direction — the race crosses your directive in BOTH orders.
An idle notification from a teammate you have just directed (any wake,
confirm, or other send that resolves the teammate's wait) either predates
your directive send or postdates it, and the two cases get different
handling:

- **A notification that predates your directive send is a straggler.** The
  idle event fires at the end of the teammate's turn, so a tick generated
  before your directive was sent is a late delivery of prior-turn state.
  Take no action and proceed — it is not a stall signal at all.
- **On ambiguous timestamps, one board read settles it.** Read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` and apply its predicate: a claim present means the teammate is proceeding on the directive; a claim absent falls through to the postdating procedure (one redundant confirm, then stop).
- **Two idle ticks before any stall diagnosis.** A single tick is never
  evidence, and a tick that predates your directive send never counts —
  count only ticks that postdate the send or remain ambiguous. Escalate
  only on unchanged board `update_sequence` plus sustained-silence
  evidence (see [pact-agent-stall.md](pact-agent-stall.md)).
- **Never accelerate nudging in response to idle ticks.** Patience is the
  counter: faster sends produce the crossed-message rhythm, they do not
  resolve it.

When the notification postdates your directive send, the teammate may not
have acted on it yet — apply the redundant-confirm procedure. Decide any
pending teachback first: the confirm below is counted while one is pending.

1. **On an idle notification that postdates your directive send**, read `pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata` for the teammate's task. If it shows the wait resolved AND acted on (e.g., the follow-on task claimed), do nothing: the resume landed.
2. **If the durable read shows the wait resolved but not yet acted on (or
   unresolved)**, send exactly ONE redundant confirm naming the actionable durable
   state (e.g., "your teachback on Task A was accepted and A is completed on disk;
   Task B is claimable now"). Name the state,
   not "checking in" — the confirm must let the teammate act from it alone, because
   it may render before your original wake.
3. **Further idle ticks are NOT stalls.** After the one redundant confirm, send no
   further confirms and do not read subsequent idle notifications as stall
   evidence. Escalate to stall diagnosis (see [pact-agent-stall.md](pact-agent-stall.md))
   only on unchanged board `update_sequence` plus sustained-silence evidence:
   no inbound `pact_message_send` from the teammate across multiple idle cycles well
   past your directive send.

**Non-goal — no synchronous SEND-SIDE wake detection.** Do not attempt to close this race with a
synchronous hook on the lead's send path, and reject future proposals to reintroduce one: `pact_message_send`
does fire `PreToolUse`, but that hook runs before delivery, so it cannot observe
the wake; `PostToolUse` remains unmeasured, not refuted; inbox files are written
asynchronously on delivery; ordinary `TeammateIdle` notifications fire at turn-end regardless of what has just
landed in the recipient's inbox. Synchronous SEND-SIDE wake/send detection is therefore
dead-by-construction and historically produced near-100% false positives.

**Receive-side exception.** The non-goal covers the lead's send path only: a `TeammateIdle` hook may
briefly delay an in-process teammate's idle so a message arriving meanwhile can be delivered before the idle is announced.
Crossings still occur, so apply the redundant-confirm procedure above unchanged.

The receive-side hold supplements, and does not replace, the existing mitigation layer: redundant-by-design wake handling on both sides (this rule
plus the teammate-side disk-first re-read in
[pact-agent-teams §On Wake](../skills/pact-agent-teams/SKILL.md#on-wake-disk-first-re-read-seam-agnostic))
plus the duration-keyed `missed_wake_scan` hook that re-surfaces stale
`awaiting_lead_completion` waits at your next user prompt or session start. Deferred-audit content comparison remains a non-goal: the delivered message drains from disk on recipient consumption and survives only in the recipient's conversation context, so no hook running at a later turn boundary can read the message bytes — the deferred disk-vs-message audit is instruction-layer by necessity; reject future proposals to mechanize it. The
three-step acceptance-and-wake sequences above are unchanged by this rule — pact_task_update-first ordering
stays load-bearing.

---

## Teachback Review

The Task A + Task B dispatch shape gates implementation work behind teachback approval. When dispatching, you create:

- **Task A**: `subject="<role>: TEACHBACK for <feature>"`, owner = teammate. Description states: "Submit TEACHBACK via `metadata.teachback_submit`. SET `intentional_wait{reason=awaiting_lead_completion}`. Do NOT begin Task B."
- **Task B**: `subject="<role>: <primary mission>"`, owner = teammate, `blockedBy=[<Task A id>]`.

Both tasks are created at dispatch time; the teammate receives both in their initial `pact_task_list` view, with B greyed out by `blockedBy`. **Create Task A FIRST**, before Task B, so the teachback gate gets the LOWER id (creating B first inverts the intuitive "lower id = earlier" reading). Task A's description must NOT name Task B by id — point the teammate at Task B by its subject pattern so A is creatable before B exists. Canonical create sequence: `agents/pact-orchestrator.md` §11 + the command dispatch templates' [Teachback-Gated Dispatch](../commands/orchestrate.md#teachback-gated-dispatch).

**Reviewing the TEACHBACK**:

Consume the teammate's parent Agent result, then drain `pact_message_list` with the lead's project/session/team/actor binding. Inject the notify payload into context and acknowledge only the delivered message ids. Verify the complete submission through:

```
pact_task_get(task_id, project_dir, session_id, team, actor).task.metadata.teachback_submit
```

### Board-Read and Wake Ordering

1. **Submission order.** The teammate writes `metadata.teachback_submit`, sends the notify `pact_message_send`, sets `intentional_wait`, and ends its Agent turn. The parent waits for that Agent result before making an acceptance decision.
2. **Decision inputs.** The lead drains and acknowledges the board notify, then reads `pact_task_get(...).task.metadata`. The message and board metadata are both current after the Agent result; a missing or diverging value is an integrity finding, not a false-empty submission.
3. **Accept or reject.** Use the three-step update/send/resume sequence. Accepted teachback and HANDOFF submissions are immutable to teammates while accepted; a teammate revises only after a lead rejection.
4. **Resume result.** The resumed teammate drains and acknowledges the decision, confirms it through `pact_task_get(...).task.metadata`, clears its wait, and continues. The lead consumes that resume result before dispatching any other specialist.

The same ordering applies to HANDOFF and rejection receipts. Do not substitute a filesystem task-store read, a mid-run board wake, or a second fresh Agent for the same-id resume.

Compare against the dispatched task description. Apply the validation discipline from [Validating Incoming Teachbacks](#validating-incoming-teachbacks) — check for both misstatements AND omissions.

**Optional audit step** — write a `teachback_resolution` record before flipping status:

```
pact_task_update(A_id, metadata={"teachback_resolution": {
    "conditions_met": true,
    "resolution_comment": "<optional one-line rationale>"
}})
```

This write is optional but recommended for audit. It is NOT one of the required calls below.

**Approving the TEACHBACK — three-step acceptance-and-wake sequence (BOTH required, `pact_task_update` FIRST)**:

```
pact_task_update(A_id, status="completed")
pact_message_send(
    to="<teammate>",
    message=(
        "[team-lead→<teammate>] Teachback accepted on Task #<A_id>. "
        "Task B (#<B_id>) is now claimable."
    ),
    summary="Teachback accepted; Task B claimable"
)
```

The status flip is the load-bearing approval action; the `pact_message_send` is the load-bearing wake. Ordering is load-bearing for the same reason as the top-of-file Acceptance pair — `pact_task_update` first, then the durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` as the last call; if the `pact_task_update` succeeds and the `pact_message_send` errors, retry the send on the tool error.

**Rejecting the TEACHBACK** — see [Rejection Flow](#rejection-flow) below.

> ⚠️ DO NOT mark Task B `completed` and DO NOT mark Task B `pending`. Task B stays `pending` (its initial state) until the teammate claims it (`status=in_progress`) after wake. Your acceptance affects Task A only; Task B's lifecycle is the teammate's to drive (claim → work → submit HANDOFF → idle for your HANDOFF acceptance).

### Validating Incoming Teachbacks

When an agent sends a TEACHBACK, **compare it against the task as you dispatched it — check for both misstatements AND omissions of the objective, constraints, or success criteria**. If you spot a misunderstanding, do NOT accept: write `metadata.teachback_rejection` with the correction and send a correction `pact_message_send`. The agent is idling on `awaiting_lead_completion` (blocked, not yet working), so the block holds until you accept — there is no proceed-race; reject and let the agent revise on Task A. Prevents **misunderstanding disguised as agreement** from going undetected until TEST phase. Once decided, follow the [Acceptance or Rejection three-step acceptance-and-wake sequence](#completion-authority).

### Directive-Reflection Check

Before acting on ANY teammate protocol-boundary message — a teachback submit, a
HANDOFF notify, a staged-work report you are about to commit, a blocker report —
verify that every directive you sent that teammate MID-TURN (scope amendments,
corrections, re-instructions) is actually reflected in the deliverable the boundary
message describes. Delivery is not processing: a directive delivered while the
teammate was mid-turn does not render in their context until a later turn boundary,
so their boundary message can faithfully describe a deliverable that silently
predates your directive.

- Track outstanding mid-turn directives per teammate (a task-metadata note
  suffices); at each boundary message, tick them off against the reported scope.
  This extends [Validating Incoming Teachbacks](#validating-incoming-teachbacks):
  that check compares the teachback against the task AS DISPATCHED; this check
  compares the deliverable against directives sent AFTER dispatch.
- The staged-work-to-commit boundary is the highest-stakes instance: compare the
  reported stage scope (`git diff --cached --stat`) against every outstanding
  amendment BEFORE committing. A mismatch means hold the commit and re-instruct.
- Teammate-side complement: teammates drain their inbox before composing boundary
  messages and state the drain in the message (see
  [pact-agent-teams §Boundary-Drain Rule](../skills/pact-agent-teams/SKILL.md#boundary-drain-rule)).
  A `boundary-drain: inbox empty` report shifts the residual risk to messages still
  in flight at drain time — your reflection check is the backstop either way, and a
  boundary message with NO drain report is itself a signal to check more carefully.
  The drain report always begins with the literal marker `boundary-drain:`, so its
  presence is mechanically checkable — scan the boundary message text for that
  substring rather than judging from prose whether a drain was reported.

A deliverable that reflects pre-directive scope because your directive crossed it
in flight is a no-fault ordering artifact: reject with corrections naming the
current scope (per [Rejection Flow](#rejection-flow)) — do not treat it as the
teammate misunderstanding the original dispatch.

---

## Rejection Flow

Teachback or HANDOFF inadequate? Reject with **dual-channel delivery** (metadata + `pact_message_send`). Same shape for both rejection types:

**Teachback rejection** (`pact_task_update` FIRST):

```
pact_task_update(A_id, metadata={"teachback_rejection": {
    "reason": "<one-line summary>",
    "corrections": ["<correction 1>", "<correction 2>", ...],
    "since": "<canonical_since() output>",
    "revision_number": <the revision being rejected: the teammate's current metadata.revision_number, 1 when absent>
}})
pact_message_send(
    to="<teammate>",
    message=(
        "[team-lead→<teammate>] Teachback rejected on Task #<A_id>. "
        "REJECTION-PAYLOAD-BEGIN "
        "reason: <one-line summary> "
        "corrections: [<correction 1>, <correction 2>, ...] "
        "since: <canonical_since() output> "
        "revision_number: <the revision being rejected> "
        "REJECTION-PAYLOAD-END "
        "The payload is a verbatim copy of metadata.teachback_rejection. Revise and re-submit. "
        "Task A remains in_progress."
    ),
    summary="Teachback rejected; revise"
)
```

**HANDOFF rejection** (Task B, `pact_task_update` FIRST):

```
pact_task_update(B_id, metadata={"handoff_rejection": {
    "reason": "...",
    "corrections": [...],
    "since": "<canonical_since() output>",
    "revision_number": <the revision being rejected: the teammate's current metadata.revision_number, 1 when absent>
}})
pact_message_send(
    to="<teammate>",
    message=(
        "[team-lead→<teammate>] HANDOFF rejected on Task #<B_id>. "
        "REJECTION-PAYLOAD-BEGIN "
        "reason: <one-line summary> "
        "corrections: [<correction 1>, <correction 2>, ...] "
        "since: <canonical_since() output> "
        "revision_number: <the revision being rejected> "
        "REJECTION-PAYLOAD-END "
        "The payload is a verbatim copy of metadata.handoff_rejection. Revise."
    ),
    summary="HANDOFF rejected; revise"
)
```

**Why dual-channel**: metadata gives the durable revision spec; the durable `pact_message_send` followed by `Agent(description=..., prompt=..., resume=<persisted-agent-id>)` carries that payload verbatim, so the teammate wakes and reads the corrections in the message itself — the disk copy is confirmation, not the primary. Single-channel via metadata only fails because the idle teammate can't self-wake to read it. Single-channel via `pact_message_send` only loses durability — the corrections need to survive teammate compaction or agent restart.

**Recovery flow on rejection**:

1. Lead writes rejection metadata + sends wake-signal.
2. Teammate wakes on the message, CLEARs `intentional_wait`, reads the rejection payload the message carries (the disk copy is confirmation).
3. Teammate revises (`metadata.teachback_submit` for A, or revises deliverable + `metadata.handoff` for B).
4. Teammate raises `metadata.revision_number` by one in the same `pact_task_update` that writes the revised deliverable, sends the notify `pact_message_send` carrying the revised payload verbatim, re-SETs `intentional_wait` with a fresh `since` and a `covers_since` equal to it.
5. Lead reviews; either accepts (per [Completion Authority](#completion-authority)) or rejects again, setting `revision_number` to the revision being rejected: the teammate's current `metadata.revision_number`, 1 when absent.

> **Cycle limit**: 3+ rejection cycles on the same task is an imPACT META-BLOCK signal. See [imPACT.md](../commands/imPACT.md).

---
