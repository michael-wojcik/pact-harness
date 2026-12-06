# P6 claim inventory — the DSH adapter's 23 claims

> Prepared by preparer-infra, 2026-12-05, on branch `p6-dsh-integration` (read-only on product code).
> Purpose: the evidence base for the **23-row backfill** of `docs/conformance/claim-matrix.json`
> (plan:129, :150, :86). One row per capability the DSH adapter declares, with the witness that exists
> **today**, a proposed evidence class (A/B/C), and an honest limit. Keys follow plan:92:
> `{declaredBy, rung CP1–CP6, evidenceClass, witnesses[], honestLimit, status}`.
>
> Scope note: this is an inventory of CLAIMS, not of gates. `docs/conformance/gate-matrix.json` owns
> gate rows and their parity; the claim matrix must not duplicate that semantics (plan:67, :86).

> **Historical record — pre-change line numbers.** This inventory was measured on the pre-change tree
> (2026-12-05, base `9948504`); P6's diff then shifted `adapters/dsh.py` — the `CapabilitySet` is now at
> `:64-90` (first declaration `:67`) and the `claim_matrix` attribute at `:59-62`. Treat this file's
> `:59-87` and per-row `:62`..`:84` citations as historical references; the capability names are the
> durable contract.

## 1. What is claimed

`python/src/pact_harness/adapters/dsh.py:59-87` declares 23 capabilities. The enum has 30 members
(`python/src/pact_harness/capabilities.py:31-66`); the other 7 are **not claimed** and are recorded in
`docs/platforms/unsupported.md` (§6 below). Derived tier: **T2** (`capabilities.py:88-120`;
`docs/platforms/dsh.md:117-121`).

Evidence classes (plan:72): **A** harness-side CI unit/fake; **B** host-side but CI-reproducible
through the real headless DSH runtime with a scripted model and throwaway profile; **C** host-internal,
recorded real-app/manual run with an artifact path. **A class-C claim is not proof until its artifact
exists.** Suggested rungs (plan:72): CP1 surface declared · CP2 bridge consumption · CP3 behavior
witness · CP4 degradation witness · CP5 declaration binding · CP6 doctor visibility.

## 2. Method

Read and cross-checked: the adapter declaration (`adapters/dsh.py:59-87`); the bridge's emitted-kind
declaration and hook registrations (`adapters/dsh/lib/events.js:65-78`; `adapters/dsh/index.js` —
`tools/pre-execute` :1739, `tools/post-execute` :1786, `agent/pre-step` :1823, `agent/created` :1848,
`agent/turn-stopping` :2035, `agent/status` :2046, `session/disposed` :2063, `subagent/start` :2073,
`subagent/end` :2087, `session/event` :1697); the event-coverage checker
(`python/src/pact_harness/conformance/coverage.py`; the capability without-witness check at
`:375-386`); the gate matrix (`docs/conformance/gate-matrix.json`); the bridge tests under
`adapters/dsh/test/`; the acceptance lanes (`tools/lifecycle-lane.sh`, `tools/orchestration-lane.sh`);
`docs/platforms/dsh.md` and `docs/platforms/unsupported.md`; and `docs/architecture/abi.md:48-85`.

Two structural facts constrain every row:

1. **The event-coverage checker binds `event.*` claims only.** Its capability loop skips every value
   that does not start with `event.` (`coverage.py:375-385`), so the 10 non-event claims
   (`control.*`, `ui.*`, `native.*`) have **no automated claim→witness binding today**. That is the
   gap P6-0b's claim matrix + test closes (plan:74, :150).
2. **`pact doctor` prints mechanisms, not claim→witness rows.** It prints the derived tier and count
   (`python/src/pact_harness/cli.py:186-200`), the event-coverage table, the gate matrix, and the
   task-mirror/agent-memory blocks. A per-claim row with class + honest limit is **not** printed yet —
   so **no claim currently satisfies CP6 as a claim**; the highest honest rung today is CP3–CP5.

## 3. The inventory (23 rows)

Legend: **A/B/C** = evidence class of the *existing* witness; **rung** = highest honestly witnessed
rung today; a "+B" means the lifecycle/orchestration lane also covers it.

| # | Capability | declaredBy | Current witness (file:line) | Class | Rung | Honest limit / status |
|---|---|---|---|---|---|---|
| 1 | `event.session.start` | `adapters/dsh.py:62` | emitter `events.js:66` ('agent/created'); `event_coverage.test.js` drives every emitted kind through fakeCtx; coverage verdict EMITTED (`coverage.py`); lifecycle lane `resume-session-start-source` (`tools/lifecycle-lane.sh` check list :27-31) proves SessionStart on adoption | A + B | CP5 | Fires at **agent creation**, not a distinct session boundary; `source` is host-supplied ('startup'/'resume'); subagent sessions create their own agents (role filter in `index.js:1848-1890`). |
| 2 | `event.session.end` | `adapters/dsh.py:63` | emitter `events.js:67` ('session/disposed'); `adoption_reconcile.test.js` (G-51); lifecycle lane `cleanup-summary` | A + B | CP5 | **AT-MOST-ONCE** headless delivery is a declared product residual (G-51): a lost end is reconciled on next adoption, never exactly-once (`docs/platforms/dsh.md:386-400`, `adapters/dsh/test/adoption_reconcile.test.js:1-8`). |
| 3 | `event.prompt.submit` | `adapters/dsh.py:64` | emitter `events.js:68` ('agent/pre-step'); bridge prompt path `index.js:1823-1836`; coverage test | A | CP5 | Pre-step is per accepted **step**, not per user message; the vendored hooks read the synthesized frame, not a native prompt record. |
| 4 | `event.tool.pre` | `adapters/dsh.py:65` | emitter `events.js:69`; `worker.test.js` (real vendored hook, real force-push denied through the DSH frame); `approval.test.js` W-APR-1/2; gate matrix (`docs/conformance/gate-matrix.json`) | A | CP5 | Only canonical-mapped tools are classified; an unmapped name passes through (`tools.js:66-69`) and a matcher keyed on an unknown canonical silently never fires. |
| 5 | `event.tool.post` | `adapters/dsh.py:66` | emitter `events.js:71`; `handoff_verify.test.js` (real engine); `tasks.test.js` mirror path | A | CP5 | Post hooks are advisory unless the sink renders a block (`index.js:1807-1821`); a host-side discard is invisible. |
| 6 | `event.tool.fail` | `adapters/dsh.py:67` | emitter `events.js:72`; `event_coverage.test.js`; `approval.test.js` gate rows | A | CP5 | Failure is the host's `isError` boolean (`normalizeToolResult`, `tools.js`); no finer failure taxonomy is available to the hooks. |
| 7 | `event.agent.spawn.pre` | `adapters/dsh.py:68` | emitter `events.js:70` (a spawn-shaped 'tools/pre-execute' event, `events.js:181`); `wire.test.js` native_dispatch allow/deny matrix; gate matrix row `native_dispatch` (policy) | A | CP5 | **Inferred channel**, not a distinct host event: a spawn that is not a tool call would be invisible (declared in the policy row's scope). |
| 8 | `event.agent.start` | `adapters/dsh.py:69` | emitter `events.js:73` ('subagent/start'); coverage; lifecycle lane spawn checks (stop/memory phases); orchestration lane spawns the secretary | A + B | CP5 | Carries host agent identity; lead/teammate classification is bridge-side (`index.js` roleOf / persona map) and can degrade to a name heuristic. |
| 9 | `event.agent.stop` | `adapters/dsh.py:70` | emitter `events.js:74` ('subagent/end'); lifecycle stop checks; gate matrix row `validate_handoff` | A + B | CP5 | **No control channel**: DSH discards directives at 'subagent/end', so a `SubagentStop` block cannot render — `validate_handoff` parity is **blocked** (gate matrix; `docs/platforms/dsh.md:256`). |
| 10 | `event.agent.idle` | `adapters/dsh.py:71` | emitter `events.js:75` ('agent/status'); coverage; lifecycle lane wake-ledger consumption (W-L2) | A + B | CP5 | Derived from running/idle status transitions; the status payload carries an empty `agent.name` on this host, so the bridge falls back to `subagents.namesOf` (`index.js:1574-1592`). |
| 11 | `event.task.completed` | `adapters/dsh.py:72` | emitter `events.js:76` ('session/event:team/task'); `tasks.test.js` (mirror + transition ledger); `handoff_verify.test.js`; lifecycle transitions phase (G-41) | A + B | CP5 | Once per **observed** transition from the mirrored file; a crash between claim and emit is reconciled at the next lead activation, not exactly-once (`docs/platforms/dsh.md:157-180`). |
| 12 | `event.compact.post` | `adapters/dsh.py:73` | emitter `events.js:77` ('session/event:compaction/end'); `event_coverage.test.js`; lifecycle refresh checks (`refresh-no-model-compact`) | A | CP5 | The summary is host-owned; PreCompact is unsupported and no instruction channel exists (`events.js:90-100`; `docs/platforms/unsupported.md` row PreCompact). |
| 13 | `event.turn.stop` | `adapters/dsh.py:74` | emitter `events.js:78` ('agent/turn-stopping'); `approval.test.js` W-APR-1 `stop_background_gate` (block only when enforced); lifecycle `pause-stop-loop` | A + B | CP5 | Delivered as **steering** (`index.js:2040`) or a stop refusal; `control.turn.steer` (true mid-turn steering) is unclaimed. |
| 14 | `control.tool.veto` | `adapters/dsh.py:75` | `decisions.decidePre` deny (`decisions.js:172-199`) rendered at `index.js:1739-1784`; `worker.test.js` real force-push deny; gate matrix: `merge_guard_pre`/`git_commit_check` parity **proven** | A | CP3 | Proven for **2 of 14** gate/policy rows; the rest are parity absent/blocked (gate matrix), and shadow mode never denies. The claim is the *capability*, not per-gate parity. |
| 15 | `control.tool.ask` | `adapters/dsh.py:76` | `decisions.askOf` → `{kind:'ask'}` (`decisions.js:142, :196-197`); host resolves via the **approval seam** (`dsh-tools/src/pipeline.ts:200-210, :429-478`); `approval.test.js` W-APR-2 `bootstrap_gate` ask round-trip | A | CP3 | **An ask is not a guaranteed prompt**: no answerer → 'unavailable' → **deny** (`pipeline.ts:476-477`); `approval-policy never` → 'rejected' (`dsh-user-approval/src/index.ts:65-71`). The claim's honest limit must state the fail-closed fallback (probe P6 in `p6-lane-design.md` §7). |
| 16 | `control.turn.block` | `adapters/dsh.py:77` | `blockOf` at post-execute (`index.js:1807-1821`) and turn-stopping (`index.js:2035-2044`); `approval.test.js` W-APR-1 (`stop_background_gate` block; `validate_handoff` block); gate matrix | A | CP3 | `validate_handoff` **cannot enforce** on DSH (no control channel at 'subagent/end'); block feedback is text, not a turn-level veto for every path. |
| 17 | `ui.context.inject` | `adapters/dsh.py:78` | pre-step `{kind:'enter', messages}` (`index.js:1838-1847`); post-execute `additionalContexts` (`:1810-1819`); `systemPrompt.context` for agent memory (`:1594-1650`); `wire.test.js` additionalContexts; lifecycle `agent-memory-address-visible` | A + B | CP5 | Injection targets the **next** model request; a one-turn scripted specialist only sees the system-prompt channel (the lifecycle lane's design note). |
| 18 | `ui.notify` | `adapters/dsh.py:79` | notice directives rendered as **in-context messages** (`index.js:1803-1805, :1838-1840` via `makeMessage` at `:917`); `approval.test.js` additive-directive rows; `wire.test.js` notify | A | CP3 | DSH has **no notification channel**: this is an injected model message, not a user-visible notification (cf. `docs/platforms/unsupported.md` "Notifications via Claude channels"). The claim name overstates delivery. |
| 19 | `native.task.board` | `adapters/dsh.py:80` | `team_task_*` tools + mirror + metadata channel (`tasks.js`, `index.js:1151` `pact_task_metadata`); `tasks.test.js`; G-33 board-SSOT merge-on-write; lifecycle transitions (G-41); doctor `task_mirror` block | A + B | CP5 | Host board carries **no metadata** (the bridge adds `pact_task_metadata`); 'release'/'reassign' statuses are deliberately unmapped (G-41); one team = one trust domain (no per-task write authz — `docs/platforms/dsh.md:157-180`). |
| 20 | `native.messaging` | `adapters/dsh.py:81` | `send_message`; lifecycle `stop-send-refusal` + wake ledger (W-L2); `docs/platforms/dsh.md:386-400` | A + B | CP5 | No broadcast addressing (iterate by name); wake visibility is a **ledger, not delivery proof**; sends to stopped non-members are refused. |
| 21 | `native.skills` | `adapters/dsh.py:82` | `skills.registerProvider` over the vendored tree (`index.js:555`); `wire.test.js`; orchestration lane asserts the model called the `pact-bootstrap` skill (`docs/platforms/dsh.md:499-509`) | A + B | CP5 | Skill bodies are read from the vendored tree; the host renders them as tool/context, so "the skill exists" is not "the host executed it". |
| 22 | `native.commands` | `adapters/dsh.py:83` | `commands.register` (`index.js:338`); `wire.test.js`; the 13 `/pact-*` commands are documented at `docs/platforms/dsh.md:106` | A | CP3 | The command **body is prose for the model**; the host does not expand PACT command bodies itself (the lifecycle lane scripts their journal steps — disclosed). No test asserts a host-dispatched command body. |
| 23 | `native.subagents.named` | `adapters/dsh.py:84` | `pact_agent` (`index.js:395`); `wire.test.js`; orchestration lane (spawns the secretary); lifecycle memory phase | A + B | CP5 | The child's **name is caller-chosen** and not host-guaranteed; persona selection depends on the bridge's label map; no provider/model routing (C4 declared unsupported, plan:80). |

## 4. Claims that cannot be fully witnessed today (flag list)

| Flag | Claim(s) | Why | What would close it |
|---|---|---|---|
| **No claim→witness binding** | all 10 non-event claims (`control.*`, `ui.*`, `native.*`) | coverage.py skips non-`event.*` values (`coverage.py:375-385`); no test binds them | P6-0b claim matrix + `python/tests/test_claim_matrix.py` + doctor render (plan:129, :150) |
| **No CP6 anywhere** | all 23 | doctor prints mechanisms (tier, coverage table, matrix, mirror, memory) but not a per-claim class/limit row | the matrix + doctor rendering; until then mark CP3–CP5, not CP6 |
| **Delivery overstated** | `event.session.end`, `event.task.completed` | at-most-once (G-51) / once-per-observed-transition; reconciliation, not exactly-once | declared, not fixable in P6 |
| **Name overstates behavior** | `ui.notify` | in-context message, not a user notification | rename the semantics in the matrix's `honestLimit`; no host channel exists |
| **Conditional delivery** | `control.tool.ask` | never/no-answerer ⇒ deny (fail-closed) | state the fallback in `honestLimit`; probe evidence now available (p6-lane-design.md §7 P6) |
| **No control channel** | `event.agent.stop` / `control.turn.block` (`validate_handoff`) | 'subagent/end' discards directives | gate-matrix parity stays **blocked**; claim the event, not the control |
| **Inferred event** | `event.agent.spawn.pre` | derived from a spawn-shaped tool call | declared scope; a non-tool spawn is invisible |
| **Bridge-side mapping** | `native.subagents.named`, `event.agent.start`/`agent.idle` | persona/name/role resolution is a bridge heuristic | matrix `honestLimit` + the existing mapping tests |
| **No class-C artifact** | all 23 | every witness today is A or B; no recorded real-app artifact exists | a class-C run per claim family; until then class C is not proof (plan:72) |

## 5. Non-claims (must appear honestly in the matrix)

Seven enum members are **not** claimed by DSH; they are declared in
`docs/platforms/unsupported.md` and bound by `python/tests/test_docs_unsupported.py`:

| Enum member | Declaration | Consequence |
|---|---|---|
| `event.compact.pre` | `Capability.EVENT_COMPACT_PRE` + `events.js::UNSUPPORTED_EVENTS` (`events.js:90-100`) | `precompact_state_reminder.py` disabled; doctor prints it; journal-based recovery |
| `ui.compact.instructions` | `docs/platforms/unsupported.md` (capability row) | no compaction-instruction channel |
| `native.transcript` | same | hooks reading a transcript path must degrade |
| `native.instruction_file` | same | Claude instruction-file channel unused on DSH |
| `control.tool.cancel` | same | a refused call is prevented pre-dispatch; nothing cancels a running call |
| `control.turn.steer` | same | turn-end refusals are block feedback / best-effort steering |
| `control.spawn.inject` | same | persona injected at 'agent/created' instead |

The matrix must not list these as DSH claims; `pact capabilities` prints the declared set
(`cli.py:186-200`), and the docs test already cross-checks the declaration.

## 6. JSON backfill sketch (for P6-0b)

One entry per `Capability` value; `status` should be one of `claimed`/`declared`/`unsupported` and is
**not** an enforcement claim. Suggested shape (values illustrative, from the rows above):

```json
{
  "schemaVersion": 1,
  "capabilities": {
    "event.tool.pre": {
      "declaredBy": "python/src/pact_harness/adapters/dsh.py:65",
      "rung": "CP5",
      "evidenceClass": "A",
      "witnesses": [
        "adapters/dsh/test/worker.test.js (real vendored hook through the DSH frame)",
        "adapters/dsh/test/approval.test.js (W-APR-1 modes; W-APR-2 ask round-trip)",
        "docs/conformance/gate-matrix.json (per-gate parity)"
      ],
      "honestLimit": "Only canonical-mapped tools are classified; an unmapped name passes through and a matcher on it never fires.",
      "status": "claimed"
    },
    "control.tool.ask": {
      "declaredBy": "python/src/pact_harness/adapters/dsh.py:76",
      "rung": "CP3",
      "evidenceClass": "A",
      "witnesses": ["adapters/dsh/test/approval.test.js (W-APR-2 bootstrap_gate ask round-trip)"],
      "honestLimit": "An ask is not a guaranteed prompt: with no answerer it resolves 'unavailable' and denies; under approval-policy never it resolves 'rejected'.",
      "status": "claimed"
    },
    "native.transcript": {
      "declaredBy": "docs/platforms/unsupported.md (capability row)",
      "rung": "CP1",
      "evidenceClass": "C",
      "witnesses": [],
      "honestLimit": "Not claimed on DSH; hooks that read a transcript path see the synthesised field or its absence.",
      "status": "unsupported"
    }
  }
}
```

**Two matrix rules** (from plan:67, :86): the file is **capability-only** — it must not repeat gate-matrix
rows or their parity semantics; and it must be **honest before it is complete** — an unwitnessed claim
is marked 'declared' with its limit, never deleted and never upgraded.

## 7. Findings for the plan/architect

1. **The 23-row backfill cannot honestly reach CP6 for any row today**; propose recording CP3–CP5 with
   the class and limit, and treating CP6 as satisfied only once the matrix + doctor render land
   (P6-0b). This is a finding about the ladder, not a defect in the claims.
2. **The non-event claims are the real gap**: coverage.py binds only `event.*` — every `control.*`,
   `ui.*` and `native.*` claim is prose until the matrix test exists (plan:74 already says this).
3. **Three honest-limit corrections** should land with the backfill: `ui.notify` is an in-context
   message (no host notification channel); `control.tool.ask` fails closed to deny when unanswered;
   `event.session.end` is at-most-once (G-51).
4. **The class-C column is empty** for all 23 claims. If the plan wants class-C evidence, it must
   scope recorded real-app runs; otherwise the matrix should say "class C: none" rather than implying
   it exists.
