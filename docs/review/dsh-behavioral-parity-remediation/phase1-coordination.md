# Phase 1 independent review — coordination and wake directives (F-02, F-04, F-05)

| Field | Value |
| --- | --- |
| Reviewer | review-coordination (pact-qa-engineer), independent read-only review for lead |
| Team | session-db331ca4 |
| Baseline worktree | /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16 |
| Branch / HEAD | fix/dsh-parity-remediation-2026-12-16 at 1719b9cd75961d24376b44a4d0e7833355baa6be (pristine origin/main; vendor pin edfea499) |
| Scope | Frozen audit findings F-02, F-04, F-05 only. No application, test, vendor, or frozen-audit edits. This report is the only worktree write. |
| Status | All three findings independently reproduced on fresh deterministic probes. Severity P2 is supported for each; no priority increase is supported by this evidence. |

## 1. Verdicts

| Finding | Row(s) | Verdict | Independent-baseline result |
| --- | --- | --- | --- |
| F-02 | GATE-dispatch_gate, GATE-task_claim_gate, GATE-handoff_ordering_gate | Confirmed, P2 | Real bridge envelopes carry non-blocking inject directives; tools/pre-execute returns allow-from-next with no warning, no injected context, no steering in both shadow and per-gate enforce. Tmux auto-claim writes state but its transparency message is invisible. Missing-handoff warning is invisible. Composite handoff write loses owner or blocker before hook evaluation. |
| F-04 | GATE-stop_background_gate | Confirmed, P2 | Real agent/turn-stopping handler sends turn.stop with no payload fields; pinned stop_background_gate never sees synthetic installed-style background_tasks. Direct oracle blocks while bridge emits silent under shadow and per-gate enforce; no warn and no steer. |
| F-05 | GATE-acceptance_stall_launcher | Confirmed, P2; bounded turn-end divergence | Calls 1–5 decisions, reasons, denial counters and stopped-state latch match the direct launcher. Upstream call 5 adds top-level continue:false and stopReason. Real Python decoder drops both; real JS bridge returns only deny/reason and no distinct turn-stop intent. Actual installed-host reaction to denial remains unobserved. |

No security/veto bypass was observed: F-02 turns only advisory messages into invisibility; F-04 is a fail-open turn-end coordination gap; F-05's denied calls still do not execute. None merits P0/P1 on the current evidence, and none should be promoted to an enforced host behavior before a live host witness.

## 2. Method, provenance and limits

All probes ran against the untouched worktree, with real adapter entrypoints (wire and normalizeConfig from adapters/dsh/index.js), the real Python HarnessWorker bridge (adapters/dsh/lib/worker.js), the real pinned upstream Python hook scripts under vendor/pact-plugin/pact-plugin/hooks, and scratch-only task/session state. The probe supplies a fake Cordis-like context and fake agent objects that capture logger warnings, injected messages, steering, and emitted events. It is deliberately deterministic and does not claim an installed-host model turn.

Hermetic runner: /tmp/pact-phase1/run-coordination.sh creates a fresh mktemp -d /tmp/p1c.XXXXXXXX scratch, resolves its physical path, seeds HOME/TMPDIR/DSH_HOME/PACT_HOME/CLAUDE_CONFIG_DIR/XDG directories under it, and launches the probe with env -i, PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin, LANG=C.UTF-8, PYTHONPATH=$WT/python/src, PACT_PLUGIN_ROOT=$WT/vendor/pact-plugin/pact-plugin. Scratch is removed after the run. No live ~/.pact, ~/.claude, profile, primary checkout, or frozen audit was modified.

Reproduction command:

~~~bash
bash /tmp/pact-phase1/run-coordination.sh
~~~

Evidence artifacts:

| Artifact | Bytes | SHA-256 |
| --- | --- | --- |
| /tmp/pact-phase1/probe-coordination.mjs | 24091 | 5fde57a977641f84efe0dc9f3891d8d20a85da17f6158773f0c6f0db473127ef |
| /tmp/pact-phase1/run-coordination.sh | — | e636270e8f644ebec517db8fe2baa9a85004760250ea6f13636f0256d71de09d |
| /tmp/pact-phase1/raw-coordination.json | 72876 | e5b350c575bf69ee4e4e0b0485a5247575f23b9a6f4523cc47872d5925d763ba |

raw-coordination.stderr is empty (0 bytes). Raw metadata: HEAD 1719b9cd75961d24376b44a4d0e7833355baa6be, Node v26.13.1, Python 3.13.7. raw.decoderWitness is a null placeholder, not evidence; the decoder witness below was executed separately against the fresh direct call-5 stdout and synthetic input. Messages shortened in the raw JSON carry Head/reasonHead fields; full text for the conclusions here was checked in the same raw fields or in the direct-hook stdout.

### Targeted decoder witness

In a hermetic env -i Python process with PYTHONPATH=$WT/python/src, called the installed keyword-only runtime.decode.decode_hook_output(hook='acceptance_stall_launcher.py', exit_code=0, stdout=<bytes>, stderr=b'<bytes>'). One input was the exact stdout JSON string captured at raw.f05.direct_oracle.pending_5[4].hook.stdout, also written to /tmp/pact-phase1/direct-call5-stdout.json; another was synthetic JSON {"continue": false, "stopReason": "STOP-XYZ"}.

| Input | Decoded directives | Decoded raw payload still contains |
| --- | --- | --- |
| Fresh direct call 5 stdout | one deny (keys kind, reason, rule=acceptance_stall_launcher), no stop directive | top-level continue=false and stopReason=true |
| Synthetic stop-only hook output | one silent directive | continue=false, stopReason=STOP-XYZ |

Envelope.to_dict() returns only v, directives, meta. This is an independent decoder-level witness of F-05, in addition to the bridge sequence.

### Installed host evidence consulted (static, not a live turn)

Installed DSH 0.3.0-rc.2 sources were read read-only under /Applications/DeepSeek Harness.app/Contents/Resources/app.asar/dsh/node_modules/@deepseek-ai using the app's ASAR-aware Node. These readings establish what the installed host-facing APIs can truthfully support; they do not prove runtime host behavior, installed plugin wiring, or turn timing.

## 3. F-02 — non-blocking PreToolUse advisories silently dropped

### 3.1 Independent reproduction

Baseline gates were run with bridge mode shadow and bootstrap_gate off (to avoid the unrelated bootstrap veto); per-gate enforce was set explicitly one gate at a time for the flip controls. A return of allow-from-next is the adapter falling through to the next pipeline callback, not evidence that an advisory was rendered.

| Probe (real wire → worker → pinned hook, then tools/pre-execute) | Returned decision | Warnings / agent.inject / agent.steer | Raw envelope directives | Control state |
| --- | --- | --- | --- | --- |
| dispatch_gate, long inline prompt 900 x's, pact-preparer prep-p1, registered owner, shadow | allow-from-next | [] / [] / [] | deny bootstrap_gate (off-filtered) + inject gate dispatch_gate | task 21 owned prep-p1 exists |
| same, dispatch_gate=enforce | allow-from-next | [] / [] / [] | deny bootstrap_gate (off-filtered) + inject gate dispatch_gate | unchanged |
| dispatch_gate negative: missing name, shadow | allow-from-next | one warning: "pact-dsh: PACT would have denied (dispatch_gate): PACT dispatch_gate: name= parameter is required for pact-* specialist spawns. See orchestrator persona §11." / [] / [] | deny bootstrap_gate + dispatch_gate refusal | shadow refusal logging path works |
| dispatch_gate control: short valid prompt with TaskList reference, pact-architect arch-p1 | allow-from-next | [] / [] / [] | no advisory (bootstrap filtered) | clean |
| task_claim_gate tmux-style single pending candidate 50 owned worker; worker does Edit; shadow | allow-from-next | [] / [] / [] | inject task_claim_gate, target step, auto-claim text | task 50 status in_progress, owner worker, metadata gate_writeback true |
| same, task_claim_gate=enforce | allow-from-next | [] / [] / [] | same inject | same writeback; eligibility unchanged |
| task_claim_gate repeat Edit after auto-claim | allow-from-next | [] / [] / [] | silent | task 50 unchanged, already in_progress |
| task_claim_gate multiple eligible pending tasks 50 and 51 owned worker; worker does Write; shadow | allow-from-next | [] / [] / [] | inject task_claim_gate, target step, multi-unblocked nudge | both still pending, owner worker, metadata {} |
| same, task_claim_gate=enforce | allow-from-next | [] / [] / [] | same inject | both still pending, metadata {} |
| task_claim_gate in-process same session id as lead; worker Edit; shadow | allow-from-next | [] / [] / [] | inject task_claim_gate, target step, pre-assigned pending nudge | task 50 still pending, metadata {} |
| task_claim_gate control: lead does Edit while task 50 owned worker pending | allow-from-next | [] / [] / [] | deny bootstrap_gate (filtered) only; no task-claim directive | task 50 pending, metadata {} |
| task_claim_gate control: unclaimed task 53, worker does Bash | allow-from-next | [] / [] / [] | silent | task 53 pending, metadata {} |
| handoff_ordering_gate: lead completes owned in_progress task 30 with no metadata.handoff; shadow | allow-from-next | [] / [] / [] | deny bootstrap_gate (filtered) + inject handoff_ordering_gate, target step | task 30 file has no handoff |
| same, handoff_ordering_gate=enforce | allow-from-next | [] / [] / [] | same inject | same |
| handoff ordering negative: incoming metadata.handoff in same complete call; enforce | allow-from-next | [] / [] / [] | silent | clean |
| handoff ordering negative: task 33 already has metadata.handoff on disk; enforce | allow-from-next | [] / [] / [] | silent | clean |
| handoff ordering controlled raw composite: team_task_update action reassign, owner arch, blocked_by [25] and addBlockedBy [25]; enforce | allow-from-next | [] / [] / [] | silent | forwarded input has owner arch and NOT addBlockedBy |
| handoff ordering controlled raw composite: action set_dependencies with both owner and blocker fields; enforce | allow-from-next | [] / [] / [] | silent | forwarded input has addBlockedBy [25] and NOT owner |

Exact advisory texts (authoritative examples from the fresh raw envelope or direct stdout):

~~~text
PACT dispatch_gate: prompt is long (900 chars, threshold 800) or lacks a TaskList reference. Mission belongs in the Task description, not the spawn prompt. WARN means STOP and re-dispatch correctly: put the mission in TaskCreate(description=...) and let the teammate read it via TaskList/TaskGet. See orchestrator persona §11.
~~~

~~~text
PACT task_claim_gate: Auto-claimed your pre-assigned Task #50 (pending → in_progress) to preserve the lead's work-started signal. No action needed.
~~~

~~~text
PACT task_claim_gate: You own multiple unblocked pending tasks (#51, #50) while doing implementation work. Claim the one you are working on — TaskUpdate(<id>, status=in_progress) — before continuing.
~~~

~~~text
PACT handoff_ordering_gate: Task 30 ('worker: implementation task', owner 'worker') is being completed but has no metadata.handoff yet. The agent_handoff journal event keys on handoff presence at completion time — completing now risks losing it. EITHER (a) wait for / write the teammate's metadata.handoff BEFORE marking completed, OR (b) confirm this task is genuinely handoff-exempt. A write-time backstop will re-emit if handoff is set later, but the cleanest path is handoff-then-complete.
~~~

Direct oracle parity: pinned dispatch_gate.py with the same PreToolUse Agent frame exits 0 and emits hookSpecificOutput.additionalContext containing the same long-prompt guidance. Direct dispatch controls agree: the short valid prompt exits 0 with suppressOutput true; the missing-name frame exits 2 with permissionDecision deny. Pinned task_claim_gate.py for the tmux-style worker Edit exits 0, emits the same auto-claim additionalContext, and writes status in_progress, owner worker, metadata.gate_writeback true to the scratch task file. Pinned handoff_ordering_gate.py for TaskUpdate taskId 30 status completed exits 0 with the same metadata.handoff advisory; incoming handoff returns suppressOutput true. Direct composite TaskUpdate frame with owner arch and addBlockedBy [25] but no variety stamp exits 2 with hookSpecificOutput.permissionDecision deny and the dispatch-variety denial quoted below. Supplying metadata.variety.total 8 exits 0 with suppressOutput. Replaying each bridge-forwarded frame directly (the reassign projection without addBlockedBy, and the set_dependencies projection without owner) exits 0 with suppressOutput.

~~~text
PACT dispatch-variety gate: Task 31 ('worker: unstamped wiring target') is being wired into a teachback-gated dispatch (owner 'arch') and carries no metadata.variety stamp at all. Stamp the D11 4-rationale block (novelty/scope/uncertainty/risk + total 4-16) on this Task B — either at TaskCreate or in this same wiring write — mirroring the block in orchestrate.md / comPACT.md / peer-review.md / plan-mode.md / rePACT.md. Per-dispatch variety stamping is required so the hook can resolve the reasoning_reconstruction band and the concurrent-auditor trigger. To opt this enforcement down, set PACT_DISPATCH_VARIETY_MODE=warn (advisory) or =shadow (journal only); it defaults to deny.
~~~

### 3.2 Severity, root cause and owning layer

Severity remains P2. The model loses dispatch style guidance, auto-claim transparency and multi-candidate/in-process nudges, and no missing-handoff warning reaches it before completion. The work is coordination/observability degradation, not a permission bypass: primary allow/deny controls still behave, shadow refusal warnings are visible, and the denial-producing missing-name path is logged. Tmux writeback still happens atomically in this fixture, so the unread auto-claim message is not evidence that the board state was lost. A lead can still mark complete without a handoff warning and lose the completion-time handoff signal, so the handoff ordering point is an operational quality concern, not merely cosmetic logging.

Root cause, shared across the three gates:

1. Python contract/directives.py and runtime/decode.py correctly represent PreToolUse hookSpecificOutput.additionalContext as kind inject and leave legacy refusal inject mapping unchanged. adapter render forwards directives; no change was observed on the pinned hook or Python decode side for these inject advisories.
2. adapters/dsh/index.js tools/pre-execute computes an envelope and calls decisions.visibleDirectives then decisions.decidePre, and returns only the refusal/ask/cancel decision. Unlike post-execute (which maps injectionsOf and noticesOf to context) and agent/pre-step, the pre-execute branch never reads injectionsOf/noticesOf. There is no warning log and no call to exec.agent.inject for allow-only advisories. Shadow refusals log because decidePre returns a shadowed string; inject-only envelopes return no shadowed value.
3. adapters/dsh/lib/decisions.js decidePre handles only enforcedRefusal, ask, shadow refusal and cancel. That is correct for veto decisions but cannot render additive directives.
4. adapters/dsh/tools.js normalizeTaskArguments projects a native DSH team_task_update into the one action actually performed. reassign carries owner but drops addBlockedBy; set_dependencies carries addBlockedBy but drops owner. The real DSH action schema has no atomic owner+blocked_by operation. The normalizer's truthful projection is appropriate; the gap is that the composite-only variety veto is then unreachable from the normalized host call and no machine-visible unsupported-composite diagnostic is emitted.

### 3.3 Host-facing feasibility and remediation options

The installed host has a real nonblocking model-facing context mechanism, so rendering F-02 advisories is feasible without turning them into gates.

- tools/pre-execute executes inside the running agent turn with exec.agent available when invoked from an agent run. dsh-agent runtime-types documents agent.inject(message) as queueing model-facing context for the next pre-step without waking an idle driver; a running driver claims it at the nearest later step boundary. Baseline index.js already uses agent.inject at other sites (for example around 1705–1715, 2151–2153 and 2262) and deps.makeMessage already returns the required user-message shape. The plugin can call exec.agent?.inject(deps.makeMessage(text)) for additive inject/notify directives, then return the existing decision or next() unchanged. If exec.agent is absent, fall back to a structured logger.warn so the advisory is at least observable, and document that model delivery requires an agent-bearing tool run. logger.info alone is not model-facing.
- dsh-tools pipeline.ts attaches deferContext only to a tool execution's own result and merges those contexts after an allowed dispatch; a tools/pre-execute denial becomes an isError failure result and cannot be converted into a successful result merely to carry context. This matters for combined refusal+additive envelopes: do not defer those onto an allowed-only path. Direct agent.inject is the least invasive candidate for additive context on allowed calls and for any future combined case. It does not wake an idle driver, may miss a pre-step that already claimed its batch, and may be discarded on cancellation; it is not a hard gate. No unit test here proves the installed host displays it; a live host rendering witness is still required.
- Normalizer composite: do not alias owner onto set_dependencies or addBlockedBy onto reassign. That would make a write that did not wire the dependency appear to the hook as composite. Viable choices: (a) emit a machine-visible warning/telemetry/notice when a team_task_update carries a field that the selected native action cannot express together with another (especially owner+blocked_by), telling the orchestrator to stamp or issue separate calls; or (b) add a supported composite preflight or host action if DSH later offers one. Acceptance can then witness that the raw composite reaches the pinned deny branch while the normalized host write either is explicitly declared unsupported or uses a genuinely supported composite path. The per-call legality and host board mirror must remain unchanged.

Concrete candidate files: adapters/dsh/index.js (pre-execute additive rendering and optional composite diagnostic), adapters/dsh/lib/decisions.js (helper extraction for additive directives if desired), adapters/dsh/tools.js only if adding a truthful capability diagnostic, not for widening arguments. Shared code impact: pre-execute is on every tool invocation, so render additive directives exactly once and do not additionally return them through post-execute for the same call (avoid duplicate model context); preserve precedence of deny/ask/cancel over non-blocking context, preserve shadow refusal logging, keep off-filtering and gate attribution, and avoid waking an idle turn. A tool result's own post-execute additionalContexts already works and is covered by existing tests; additive pre-execute is the missing path. There is no evidence that such additivity should change pinned vendor hooks.

Acceptance and negative controls:

1. Fresh real-wire tests for all three gates under baseline shadow and under per-gate enforce where applicable: envelope inject is visible at the model-facing sink with exact gate text; tools/pre-execute's return still allows the underlying tool according to existing policy.
2. Tmux single-candidate: auto-claim still writes status in_progress, owner and gate_writeback true, and one auto-claim transparency advisory is rendered; repeat call is silent and does not duplicate writeback. Multi-candidate and in-process: advisory is rendered while tasks remain pending, with no speculative state write.
3. Missing-handoff completion: inject advisory is rendered under shadow and enforce; incoming handoff and on-disk handoff produce no advisory. Shadow refusal tests still warn exactly once, not twice; off mode remains silent; a deny/ask envelope still returns the same veto and is not turned into allow by an advisory.
4. Dispatch long inline mission and short valid control as above. Raw composite owner+addBlockedBy: either the pinned deny branch is reached through a supported composite path or a fresh machine-visible declared-unsupported witness fires; normal reassign and set_dependencies controls produce no spurious variety denial. Verify forwarded input never claims a dependency/owner mutation that the native action will not perform.
5. Sink-absent fallback logs without throwing and preserves tool decision. A host integration check should still confirm the real installed model actually receives one context item (no duplicate) before claiming model visibility in the installed product.

Regression placement: add a new coordination_gates.test.js under adapters/dsh/test (the node --test test/*.test.js pattern picks it up) using real worker and scratch fixtures for the acceptance matrix. Extend adapters/dsh/test/wire.test.js with focused unit tests for pre-execute additive inject/notify and mixed deny+inject envelopes. Existing post-execute tests at wire.test.js around 246–266 already demonstrate the host-native context shape; existing lifecycle tests use synthetic envelopes/fake agents and should not be treated as end-to-end evidence. Relevant existing pre-execute tests around wire.test.js 175–215 cover only refusal/ask/cancel/silent. Keep task normalization projection tests beside the task tools tests and add composite diagnostic cases.

## 4. F-04 — background-work Stop inputs dropped at agent/turn-stopping

### 4.1 Independent reproduction

The probe emits the real adapter lifecycle event agent/turn-stopping on a fake agent (lead session) with installed-style extra fields supplied by the probe, then inspects the bridge event envelope and sink calls. Direct oracle supplies the equivalent pinned Stop hook frame.

| Probe | Bridge returned | Warnings / agent.inject / agent.steer | Captured turn.stop envelope | Scratch/direct result |
| --- | --- | --- | --- | --- |
| shadow bridge, background_tasks [{id job-1,type shell,status running,command sleep 60}], session_crons [], stop_hook_active false | undefined | [] / [] / [] | payloadKeys []; directives [silent] | background input never reaches Stop hook |
| per-gate enforce bridge (stop_background_gate=enforce), same fields | undefined | [] / [] / [] | payloadKeys []; directives [silent] | even enforce produces no block-to-steer |
| host-shaped control: no extra payload fields, enforce | undefined | [] / [] / [] | payloadKeys []; silent | matches real runtime-types payload shape |
| negative: empty background_tasks and session_crons, stop_hook_active false, enforce | undefined | [] / [] / [] | payloadKeys []; silent | clean |
| Direct pinned stop_background_gate.py, running shell job | n/a | n/a | n/a | exit 0, stdout decision block with reason below |
| Direct negative: background_tasks [] | n/a | n/a | n/a | exit 0, empty stdout |
| Direct negative: job status completed | n/a | n/a | n/a | exit 0, empty stdout |
| Direct negative: running shell plus stop_hook_active true | n/a | n/a | n/a | exit 0, suppressOutput true |
| Direct synthesized DSH-shaped frame with no background fields | n/a | n/a | n/a | exit 0, empty stdout; hook cannot infer jobs when fields absent |

Direct block reason begins: Background work is still running in this session and nothing is scheduled to wake you: job-1 (shell): sleep 60. Its completion notice usually starts your next turn, but a notice can go undelivered. Before (full stdout is in raw.f04.direct_oracle.running_shell).

### 4.2 Severity, root cause and owning layer

Severity remains P2. A lead can reach turn end while an unscheduled background shell command is still running, with no rendered objection. DSH normally treats background job completion as a later wake/notice; the upstream Stop policy exists precisely because that wake can be missed and the orchestrator should wait, schedule a wake, or stop the job before ending. The bridge drops the policy before it can object. This does not bypass a permission or execute a denied action; it is a turn-end coordination fail-open with risk of a missed completion notice and stalled workflow. The declared baseline shadow mode means enforcement was not established anyway; notably the handler does not even warn at baseline, and even enforce cannot render a directive for a lost input.

There are two distinct root causes, and both must be addressed for real host value:

1. adapters/dsh/index.js agent/turn-stopping (around 2156–2165) calls events.lifecycleEvent('turn.stop', payload?.agent, ctx) with no third payload argument. lib/events.js lifecycleEvent adds event.payload only when that argument has keys. Therefore the native event's background_tasks, session_crons and stop_hook_active are discarded before the Python side. The worker still invokes stop_background_gate but with a Stop frame lacking those keys and returns silent. Python adapters/dsh.py already includes background_tasks, session_crons and stop_hook_active in _PAYLOAD_FIELDS and legacy_stdin already copies present fields from event.payload; pinned stop_background_gate.py already behaves correctly when given them. The direct oracle confirms parity is reachable once the frame is complete. Changing the Python adapter is not the missing piece.
2. Installed DSH static runtime evidence shows the genuine agent/turn-stopping payload is only {agent, turn, signal}. Searches of the agent loop, tools, jobs and schedule packages found no background_tasks, session_crons or stop_hook_active input. Therefore merely forwarding payload.background_tasks would pass only synthetic tests and would not be populated by the installed host. A production adapter must derive the hook frame from host services that actually exist and declare what it cannot derive.

### 4.3 Host-facing feasibility and remediation options

- Background jobs: installed DSH has an optional ctx.jobs Cordis service (dsh-jobs). dsh-jobs-local list(caller session id) returns JobView records whose fields include id, kind, label, owner, status (running|stopping|completed|killed|failed), and output. label is a one-line model-facing label, not a guaranteed full command string. For a native running-background job, a stop-gate adapter could query ctx.jobs?.list?.(agent.session.id), filter to active nonterminal jobs, and synthesize the upstream frame's background_tasks entries {id, type: kind, status, command: label}. The hook's direct block for job-1 shows the shape it consumes. This derivation is a proposed integration using the documented service, not a live-wired witness. Caveats: jobs is optional and may be absent; local list includes unowned jobs as well as owned ones, so scope and cross-session noise need an explicit decision; only terminal statuses should be excluded; label may be truncated or generic; a foreground bash command blocks the turn by itself and does not need Stop objection. Prefer a real job tracker/query over scraping logs. If ctx.jobs is unavailable, the adapter should emit a clear capability diagnostic or documented limitation rather than fabricate an empty successful check.
- Scheduled wake state: the pinned hook considers session_crons as a reason not to object. DSH has a schedule service with session-targeted scheduled tasks and activeSessionTasks(domain, sessionId) filtering active and targeted session tasks. Whether a PACT plugin gets a supported injected handle to it and how canonical/one-shot clock tasks map to the hook's session_crons schema was not established. Treat as an optional host adapter for the schedule service, verify availability and shape, otherwise forward [] only under an explicit declared limitation. Overlooking an existing wake could cause spurious steering; fabricating wake entries could hide a real stall.
- Loop guard: the installed host has no stop_hook_active field. A native adapter must synthesize and track it per turn/continuation (set it when re-entering the Stop path because the bridge already steered a continuation), so one pending job does not steer indefinitely. Preserve upstream's stop_hook_active true suppression and its no-background/completed silence.
- Sink: DSH's turn-stopping serial event is the designed objection point. Installed runtime-types says the listener objects by calling agent.steer(...); the machine re-reads its inbox, fresh steering runs another step, and only an empty inbox closes the turn. This is not a hard host veto and cannot discard a turn; it is the supported continuation semantics matching the upstream request to do more work before ending. Under enforce, a block/steer directive should call agent.steer(deps.makeMessage(reason)) once; under shadow, log the would-have-refused warning and do not steer. The existing handler already has this shape for block directives but never receives one because the inputs are gone. agent.inject would not be equivalent here: it adds context without objection; at turn-stopping DSH docs make steering the continuation mechanism. No host reaction was live-probed; a real turn-end trace is still required before claiming behavioral parity or promoting enforce.
- Native mitigations do not replace this policy: DSH jobs inject/followup completion notices for owned jobs, but turn completion does not imply every owned job stopped and notices may be suppressed/throttled; the upstream rationale for an explicit turn-end warning remains. Ensure the derived-objection path does not duplicate native notices or loop on stop_hook_active.

Acceptance and negative controls:

1. Fresh deterministic installed-shaped turn-stopping event with a tracked running shell job and no scheduled wake produces a non-empty turn.stop payload carrying the synthesized background_tasks, bridge invokes pinned gate, and under enforce the captured directive is block and agent.steer receives exactly one model-facing message with the job identity reason; under shadow a warning is logged and no steer happens. Raw bridge event payload fields must be non-null/non-empty, not merely a directive asserted by a stub.
2. Direct oracle parity: the same synthesized frame sent directly to pinned stop_background_gate yields the same block reason; derived job fields come from the real host job listing abstraction (unit fixture and, later, installed host trace).
3. Negative controls: no active jobs silent/no steer; only completed/killed/failed jobs silent; other-session owned jobs excluded by chosen scope; a scheduled wake recognized suppresses objection; stop_hook_active true suppresses repeated steering; no ctx.jobs service is handled with declared fallback without throwing or claiming completion.
4. Preserve other turn-stopping consumers via optional payload arguments and add tests that an empty payload does not change existing lifecycle behavior. A live installed-host witness must show a running unscheduled job at turn end actually causes another step instead of ending the turn, and that a completed-job control ends normally; only then can product enforcement be claimed. Until then documentation should tell leads to wait, schedule an explicit wake via CronCreate or stop the jobs rather than rely on F-04.

Shared impact and placement: adapters/dsh/lib/events.js lifecycleEvent already supports optional payload; the first fix is in adapters/dsh/index.js turn-stopping with optional ctx.jobs lookup, job-to-hook shape conversion, loop guard and enforce/shadow mapping. Python adapters/dsh.py payload passthrough likely needs no change for fields already whitelisted, but check schema compatibility and pinned hook expectations. Existing wire.test.js "turn-stop honours the per-gate table" around 1731–1765 stubs depsFor.evaluate to return a synthetic block envelope and tests warn/steer/off; it cannot catch the dropped-input bug. Add real-worker blocked-job and negative-control tests as above; keep the existing synthetic sink unit tests.

## 5. F-05 — acceptance-stall final deny loses distinct turn-stop intent

### 5.1 Independent reproduction

The probe seeds scratch session state with a pending teachback gate: task 40 in_progress owner worker with metadata.teachback_submit, plus ordinary task 41. It sends five Bash calls shaped as printf counted-progress-call from the lead pact-orchestrator session through real wire→worker→pinned acceptance_stall_launcher.py, or directly to the launcher for oracle comparison. The paired pinned acceptance_stall_gate contributes the threshold 5; launcher output is authoritative.

| Call | Shadow bridge (baseline) | Enforce bridge (acceptance_stall_launcher=enforce) | Direct pinned launcher oracle |
| --- | --- | --- | --- |
| 1 | allow-from-next, warnings [], envelope silent; state count 1, stopped false | allow-from-next, envelope silent; count 1, stopped false | exit 0, suppressOutput true; count 1, stopped false |
| 2 | allow-from-next, warnings [], silent; count 2, stopped false | allow-from-next, silent; count 2, stopped false | exit 0, suppressOutput true; count 2, stopped false |
| 3 | allow-from-next but shape warning "PACT would have denied (acceptance_stall_launcher): PACT acceptance-stall: this Bash call was denied..." ; envelope deny rule acceptance_stall_launcher; count 3, stopped true | returned [{kind: deny, reasonHead: PACT acceptance-stall: this Bash call was denied and did not run. The turn goes on so that you can decide now; counted call 5 and every one after...}], warnings [], no injected; envelope deny; count 3, stopped true | exit 0, hookSpecificOutput.permissionDecision deny with long reason; no top-level continue/stopReason; count 3, stopped true |
| 4 | same as call 3: warning + envelope deny; count 4, stopped true | same deny-only returned shape; count 4, stopped true | same deny hookSpecificOutput; count 4, stopped true |
| 5 | allow-from-next + warning for "this Bash call was denied and did not run, and this turn is ended..."; envelope deny only; count 5, stopped true | returned [{kind: deny, reasonHead: PACT acceptance-stall: this Bash call was denied and did not run, and this turn is ended. 2 non-resolution calls were already allowed...}], warnings [], no injected; envelope deny only; count 5, stopped true | exit 0, top-level continue=false AND stopReason beginning "PACT acceptance-stall: this Bash call was denied and did not run, and this turn is ended..." alongside hookSpecificOutput.permissionDecision deny; count 5, stopped true |

Raw bridge envelope keys for all calls are only v, directives, meta. The denied call-5 returned value is a single deny object with reason, not continue/stopReason metadata. Upstream's stopped state flips true at the first denial (call 3) as an internal latch that the stall has begun; it must not be confused with ending the turn at call 3. The turn-ending signal is the top-level continue:false/stopReason added only at call 5 and later threshold calls. DSH's per-call deny at calls 3 and 4 is correct; the loss is specifically the distinct final turn-stop at call 5 (and later).

Negative controls under enforce: no-pending session five calls all allow-from-next, envelope silent, directory state null; read-only git status three calls all allow-from-next silent, state null; teammate frame three calls all allow-from-next silent, state null. Direct launcher with no pending tasks likewise emitted five suppressOutput responses and created no state. These confirm counting is scoped to the pending teachback and counted Bash behavior, not arbitrary calls or teammate turns.

### 5.2 Severity, root cause and owning layer

Severity remains P2 with bounded coordination/UX impact. Calls 1–2 are allowed; denied calls never execute, so there is no safety bypass. Counts, signature, owners and stopped latch persist correctly in scratch state. On the installed host, a PreToolUse deny is rendered as an error tool result, after which the model still owes a response and can decide to continue; the bridge does not provide a distinct turn-stop signal, so the model is expected to continue reading the prose reason rather than receiving a structured end-of-turn directive. It could spend further denied calls or stall while teachbacks await acceptance. The direction of divergence is fail-open for final turn end: treating deny as if it had ended the turn would be a different, untested behavior and could prematurely end calls 3–4 if wired at every deny. Do not claim from the bridge return that the installed host ends the turn. Workarounds: stop issuing progress calls after the first denial and resolve pending teachbacks; user interrupt remains available.

Root cause is multi-layer and upstream of JS directive mapping:

1. Python runtime/decode.py decode_hook_output reads permissionDecision/hookSpecificOutput, top-level reason/block, additionalContext, systemMessage and custom_instructions, but never reads top-level continue or stopReason. The full raw hook payload is retained diagnostically; engine fold consumes only directive objects. Synthetic {"continue": false, "stopReason": "STOP-XYZ"} decodes to silent, directly proving that even a pure turn-stop output carries no semantic intent into the engine.
2. Python contract/directives.py defines DIRECTIVE_KINDS including deny, ask, cancel, block, inject, notify, silent, hook_error, allow, compact_instructions but no stop-turn/turn-stop kind or structured field. EnvelopeV1.to_dict emits only v/directives/meta; from_dict rejects unknown keys. So an explicit structured turn-stop intent cannot survive the current envelope contract. The deny directive schema is only reason/rule/info.
3. JS adapters/dsh/lib/decisions.js decidePre maps enforcedRefusal to {decision:{kind:'deny',reason},shadowed:null}; it has no turn-stop branch or side channel. adapters/dsh/index.js returns that deny directly in tools/pre-execute. The turn reason text survives; the distinct control signal does not. Shadow mode logs a would-deny warning at call 5, but again only prose, no distinct stop intent.
4. Installed host pre-execute contract: PreToolDecision is allow | deny | cancel | ask, no stop/continue flag. dsh-tools pipeline turns denial into an isError post-result and projects it as a text Error result; it cannot be a successful ToolExecutionSuccess carrying concludeTurn. ToolRunContext.deferContext attaches context to the execution result, and concludeTurn marks only successful final results as terminal for the current agent turn; neither can turn a pre-execute denial into a host turn end. Agent.steer during turn-stopping or running steps asks for more work; it is the opposite of continue:false. No supported hard "end turn gracefully with stopReason now" sink from tools/pre-execute was found in this static survey. Agent.cancel exists as a runtime method but is a cancellation primitive, not an equivalent continue:false/stopReason completion, and calling it from a pre-execute hook without host contract cooperation is unvalidated and not recommended.

### 5.3 Remediation options and constraints

Direction remains feasible only in two separable parts: preserve and expose the intent end-to-end, then map it to a real host turn sink if and where the host offers one.

1. **Represent the signal explicitly in PACT's contract.** Extend the decoder to read upstream top-level continue:false and stopReason as a distinct structured turn-stop intent alongside the deny directive (and do not collapse stop-only output to silent). Extend EnvelopeV1 or versioned metadata to carry e.g. a dedicated turn-stop directive/field with continue:false plus the stop reason, preserving deny as the tool-level veto. This is an additive schema-versioning decision: from_dict currently rejects unknown keys, and older envelope consumers would ignore or reject a new field. Coordinate decoder, contract, adapter envelope handling, conformance fixtures and pinned-hook compatibility. Do not hijack deny.info or bury the only representation in reason prose. The pinned vendor hook needs no semantic change; it already emits the distinguished signal. A schema-level witness should show that call 5 produces both deny and explicit turn-stop with continue:false and the stopReason text, while calls 1–4 never do.
2. **Give DSH the strongest supported rendering.** tools/pre-execute can at minimum surface a machine-visible directive/diagnostic (for example logger.info/warn and a returned metadata-bearing decision only if the host schema supports it) that a final turn-stop was requested but the host has no sink. A plain deny reason is today's lossy state; adding only another log line is not a complete fix to model turn-end behavior. Real ending needs host-side cooperation: a DSH-supported agent turn control or tool-result completion contract that can consume this hard-stop intent after a denial without misreporting the denied tool as success. That may be an upstream DSH API change or adapter cooperation; no such supported API was found in the installed static surface. Do not fake success, do not mutate the failure result to carry concludesTurn, and do not rely on cancel/abort hacks. If no sink is available, the honest replacement for the report's host-ending direction is a structured, machine-visible, documented limitation plus the contract preservation above; then user/model guidance must explicitly stop after the first denial rather than claim the host auto-ended. Re-audit if DSH later exposes a supported sink.
3. Preserve the earlier/later deny semantics: calls 1–2 allowed; calls 3–4 denied with no turn-stop intent; call 5 and every further counted call denied with explicit turn-stop intent; controls no-pending/read-only/teammate unchanged; saved state persists counts 1..5 and stopped latch. Ensure shadow-mode behavior is deliberate: at present it warns each denial but never ends anything; if structured turn-stop is added, shadow should expose/log the would-be intent without terminating a turn. Ensure enforce mode is only advertised once a live host witness shows the actual turn ends at call 5, not at calls 3–4, and state survives.

Acceptance tests and controls:

- Python decoder unit tests: realistic full launcher output call 5 yields a deny plus explicit turn-stop with continue false and stopReason; call 3/4 output yields deny without turn-stop; synthetic pure stop-only output yields explicit turn-stop not silent; no-output/empty controls and existing deny/allow fixtures unchanged. Add contract round-trip tests for the new field/directive including old-version/unknown-key behavior; engine fold tests ensure additive turn-stop is not lost or misordered with deny.
- JS bridge real-worker sequence with fresh scratch fixture: raw envelopes and normalized decisions expose the distinct turn-stop at call 5 only; JSON result from decision helper may need a separate channel if host PreToolDecision cannot accept extra keys. Test actual returned host-shaped object remains schema-valid and deny reason/counters exact. Add shadow and enforce variants and controls above. Verify candidate kinds do not alter ordinary deny behavior or convert any allow to deny. Assert no invented property is passed into DSH if its schema is strict.
- Host acceptance: live installed-host trace at pending-teachback threshold shows the agent actually stops after call 5 with saved state, while calls 3–4 deny and continue normally, and no-pending/read-only/teammate controls behave unchanged. Until that witness exists, mark actual turn-ending parity unverified and expose limitation. Test early calls to detect any host that ends on every deny.
- Regression placement: decoder tests in python/tests/test_decode.py (or the existing decode test module), directive/contract tests alongside EnvelopeV1 tests, engine fold in python/tests/test_engine.py, JS decision tests beside decisions tests and real-bridge coverage in the proposed adapters/dsh/test/coordination_gates.test.js. Preserve wire.test.js refusal/shadow tests.

Shared-code risk: F-05 touches the same tools/pre-execute path as F-02. Additive inject rendering for advisories must not alter refusal decision shape or prematurely end the turn; explicit turn-stop rendering is a separate semantic integration with host turn control, not an inject/notify notice. Changes to generic decoder/contract must not affect other hooks' deny/ask/block/inject behavior; all existing golden tests should be rerun and new unknown-key compatibility considered. No such changes were made in Phase 1.

## 6. Cross-finding conclusions for remediation planning

- F-02 and F-04 are adapter-side feasibility wins: the pinned hooks and most/all Python plumbing already carry the behavior. Additive pre-execute rendering through the supported agent-facing sink is a bounded adapter change; F-04 additionally requires host-derived job (and optionally schedule) state rather than forwarding fields the native event does not have. Neither should be promoted to enforced product claims without installed-host traces.
- F-05 requires contract preservation plus host cooperation. Its user-visible harm is bounded and denied calls remain denied; treat host turn-ending as an explicit host-limit or follow-up integration, and never infer successful turn termination from a bridge deny. If host cooperation is unavailable, the report direction should be replaced by structured exposure plus a declared machine-visible limitation, not a prose-only or fake-success workaround.
- All three are P2 as reported: no safety veto bypass, no unauthorized write, no evidence of P0/P1 severity. F-04 has the clearest overnight-workflow consequence (lost completion wake), F-02 the broadest advisory blind spot, F-05 the narrowest bounded impact. Recommended fix order in implementation is F-02, F-04, then F-05 because the first is almost entirely local rendering and its sink also informs later directive work; F-04's host job derivation is next; F-05's contract portion can proceed in parallel while actual turn-end waits on host capability.
- Existing tests miss these bugs because synthetic envelopes bypass the real decoder/worker input loss and because turn-stop tests manufacture a block envelope rather than testing how a real host job becomes a hook frame. Remediation should include the real-worker witnesses above, not only stub-level checks.

## 7. Residual uncertainty and independence statement

Fresh probes were run against the pristine baseline before any remediation, using independent scripts and scratch fixtures, not frozen receipts as evidence. Raw frozen audit receipts and claims were used only to identify hypotheses and expected controls; every verdict above rests on the fresh outputs listed in sections 2–5. Static installed-host source establishes API shape and constraints but is not a substitute for a live installed-host trace. Fake agents capture steer/inject calls as dispatched facts, not actual model delivery; fake ctx never proves Cordis service availability. Enforce flip probes are real per-gate bridge outcomes, not a claim that production defaults are enforced. Raw probe JSON intentionally redacts scratch paths and abbreviates long message text; direct stdout and raw fields provide full text for cited conclusions. No application/test code was edited, no commits made, scratch deleted; the only worktree artifact is docs/review/dsh-behavioral-parity-remediation/phase1-coordination.md. Evidence scripts and raw JSON are transient in /tmp/pact-phase1 for lead inspection during this session.
