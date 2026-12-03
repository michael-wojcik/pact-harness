# P4 — lifecycle parity: implementation design (G-09, G-13, G-14)

Status: ACCEPTED by the lead 2026-12-03; implemented on p4-lifecycle with the review round's findings folded in., branch `p4-lifecycle` (cut from main `aee07c4`; P3 merged, P3b's G-34 lane/fix in review — its activation ordering is given and not redesigned here). Design only: no application code, tests or vendor edits.
Evidence base: extracted DSH 0.2.2-rc.5 sources (`/tmp/dsh-p4-src`), the live activation record (`~/.pact/pact-harness/dsh-activation.json`), `adapters/dsh`, the vendored commands/skills, `docs/architecture/p3-state-contract.md`, `docs/platforms/dsh.md`, roadmap §4/§5. Rulings needed are listed in §8 with recommended defaults.

## 1. Audit — the real DSH lifecycle surface

| Question | Finding | Evidence |
|---|---|---|
| TaskStop equivalent? | **No host tool.** `dsh-base` disables it (`interrupt: false`); the subagent **service** stays mounted and exposes `interrupt(sessionId, {kind:'ancestor', agent})` and `drainDescendants(parents)` | `dsh-base/cordis.patch.yml:386-389`; `dsh-tool-subagent-control/src/index.ts:33-40` ("false leaves the service API available"); `dsh-subagent/src/index.ts:331-404` |
| Per-teammate permanent stop? | **No public primitive.** `interrupt` stops current work only ("fire-and-return … may keep running until it observes the signal; once idle a waking send resumes the parked FIFO queue"). `drainDescendants` closes admission and stops **all members of a subtree** — usable for the lead's whole team, not one named teammate. Per-Activation `close()` is private | `dsh-subagent/src/index.ts:379-404`; `dsh-subagent/src/manager.ts:743-748` |
| Wake/messaging | `send_message` → `subagents.sendMessage`; returns `messageId` after inbox acceptance. "A working agent receives it at its next step; an idle agent starts a new turn with it." `wait_agent` waits on `agent/inbox/inserted` without consuming input | `dsh-tool-subagent-control/src/index.ts:48-108`; `wait-agent.ts:28-92`; `dsh-agent/src/runtime-types.ts:299-310` |
| Lifecycle events the bridge can use | `agent/created` (carries `source`), `agent/status` (idle/running), `agent/inbox/inserted`, `agent/turn-stopping`, `agent/disposed`, `session/disposed`, `subagent/start`/`end` | `dsh-agent/src/runtime-types.ts:130-136,291-310`; bridge already subscribes: `index.js:1073,1197,1323,1334,1340,1350,1364` |
| Session resume | `--session-id` adopts a persisted Session in headless; `agent/created.source` is `startup` on fresh create and `resume` on persisted load | `dsh-headless/src/startup.ts:59,71`; `dsh-agent-loop/src/index.ts:677,742,826`; `dsh-agent/src/runtime-types.ts:155` |
| Compact | `/compact` is a **human** command calling `ctx.compaction.compactNow(agent, signal, commandId)`; there is no model tool. The bridge already emits PostCompact from `compaction/*`; PreCompact is declared unsupported | `dsh-command-compact/src/index.ts:63-90`; `adapters/dsh/index.js:1017-1107`; `adapters/dsh/lib/events.js:84-97` |
| Worktree | Host tool `create_worktree` creates a branch+checkout **and changes this session's cwd**. The vendored `worktree-setup`/`worktree-cleanup` skills are registered on DSH (34 skills) and use `git worktree` through bash — no host dependency | `dsh-experimental-tool-worktree/src/index.ts:9-30`; `skills/worktree-setup/SKILL.md:27-35,94-112` |
| Agent memory | **No DSH service.** No package mentions agent memory; `dsh-home-paths` exposes only `DSH_HOME`/`~/.agents` config roots. The vendor expects a platform-supplied address containing `/agent-memory/`, shared per agent type | `dsh-home-paths/src/index.ts:11-27`; `skills/pact-agent-teams/SKILL.md:49,636`; `skills/pact-handoff-harvest/SKILL.md:663-667` |
| Existing convention | Claude Code already provisions `~/.claude/agent-memory/PACT-<persona>/` on this machine (e.g. `PACT-pact-architect`, 170 dirs) — the `PACT-` prefix is the plugin-name normalisation of `PACT:<persona>` | `ls ~/.claude/agent-memory` |
| Tier T2 already declares | PreCompact unsupported + a user-visible doctor table | `adapters/dsh/lib/events.js:84-97`; `cli.py:611-613` |

**Conclusion:** G-09 has a real platform equivalent for *stop* (the service, reached through a bridge tool) but no per-teammate permanent teardown; wake delivery is real but has an idle-lead stall class that must be surfaced, not hidden. G-13 is mostly a playbook/recovery-honesty problem, not a capability gap. G-14 is provisioning at the P3-declared compat #4, with no service to delegate to.

## 2. G-09 — teammate stop/shutdown

**Design: one bridge-registered tool, `stop_agent`, is the DSH spelling of `TaskStop`.**

- **Contract.** `stop_agent({agent: "<name>"})` → `{stopped: true, already_stopped?: true}`. It resolves the name through `ctx.subagents.resolveName(caller, name, signal)`; calls `ctx.subagents.interrupt(targetId, {kind:'ancestor', agent: caller})` (the lead is an exact live ancestor, the authority the service requires); records a tombstone and **removes the member's roster entry + inbox witness** from the mirrored team config (`lib/team.js` currently only records — add `removeMember`); returns. A not-found / already-gone name returns `{stopped:true, already_stopped:true}`, matching the vendor contract ("treat a not-found / already-exited error as already-stopped success and CONTINUE" — `commands/pause.md:121`, `refresh.md:136`, `wrap-up.md:299`).
- **Send refusal is load-bearing.** DSH would wake a merely-interrupted teammate on the next `send_message`, which violates the vendor expectation ("a send to an already-stopped teammate fails hard", `pause.md:125`). The bridge's `tools/pre-execute` sink denies canonical `SendMessage` to a tombstoned name with a stable reason ("agent X was stopped; its task is terminated; spawn a replacement"). That refusal is what makes the stop *observable and final* to PACT, not the transport.
- **Canonical + catalog.** Map `stop_agent → TaskStop` in `adapters/dsh/lib/tools.js` and add its catalog row in the same commit; doctor's catalog-completeness check (G-26) fails otherwise. The generated DSH platform note tells the model that `TaskStop("<name>")` means `stop_agent({agent:"<name>"})`.
- **Declared residual (user-visible).** DSH has no per-teammate permanent teardown: the subagent's session object persists until the tree is drained or the host session ends, and the cancellation is cooperative (observed at the teammate's next step, not a process reaping). The design ships the closest faithful equivalent and declares it: doctor prints a `lifecycle` line ("teammate stop: interrupt + tombstone; the subagent session persists until session end"), `docs/platforms/dsh.md` states it, and the pause/wrap-up report says "stop requested (cooperative) — teammate ends at its next step". This is a declared limitation under the roadmap's "platform equivalent or declared limitation + user-visible behavior" clause, not silent parity.
- **What is not changed:** the vendor flows keep looping by name and send no shutdown_request first (`pause.md:114-121`, `wrap-up.md:296-301`); imPACT force-termination keeps `stop_agent` + `metadata.terminated` (`commands/imPACT.md:129,141`). Whole-tree teardown on lead-session disposal is already DSH's job (`session/disposed`, `index.js:1340`).

## 3. G-09 — wake delivery robustness

**Why it can stall (three distinct classes).**
1. *Idle-lead wake.* Delivery to an idle agent starts a new turn, but the trigger depends on the host scheduling the lead's next turn; in-process teammate mode has no external supervisor. That is the failure the session banner already warns about, and on DSH there is **no** `--teammate-mode tmux` mitigation (teammates are in-process subagents — `dsh-agent-team` reuses subagent creation and messaging; the tmux advice is Claude-only). The current banner text is misleading on DSH and must be corrected in the DSH platform note and docs.
2. *Delivery refusal.* A send can fail (`subagent/delivery-unavailable` at capacity, unknown name, tombstoned agent — `dsh-subagent/src/index.ts:443-509`); the tool surfaces it as an error, so a *failed* send is visible — a *stalled after acceptance* send is not.
3. *Wait semantics.* `wait_agent` covers *input*, not liveness; a timeout means "no inbox item at my next step", not "the teammate died".

**Design: bounded-wake protocol + a failed-wake surface, no synthetic nudges.**
- **Playbook (DSH platform note + orchestrator text).** After a dispatch that expects a response: wait with `wait_agent({timeout_ms})` bounded (recommend 600000; hard cap 3600000 — the tool's range). On timeout, treat it as an event: call `list_agents` for statuses; if the awaited teammate is inactive with no task activity, send exactly one redundant confirm (the existing crossed-wake rule, §12); re-wait once; if still nothing, end the wait and tell the user with the exact evidence (teammate, task id, last status, the timeout) and the manual-nudge path. Never spin, never poll on a timer.
- **Wake ledger (bridge-owned state, user-visible).** Append `{at, from, to, messageId}` to `{PACT_HOME}/pact-harness/wake-ledger.jsonl` from `tools/post-execute` when canonical `SendMessage` targets a team member; append `{at, to, consumed:true}` when that member's `agent/status` becomes `running` (the documented "waking delivery enters running", `runtime-types.ts:299-310`) or its inbox insertion is observed. `pact doctor --json` reports the unconfirmed tail (to, age) and a plain-English lifecycle line. This makes "message accepted but never consumed" inspectable without inventing a journal event or editing a vendor hook.
- **Witness.** Lane: dispatch → teammate wakes → refires the lead; ledger shows dispatch + consumed. Failure surface: a send to a tombstoned agent is refused with the stable reason; a deliberately non-wakeable fixture produces the doctor unconfirmed line and the playbook's user-visible report. Declared limitation: the idle-lead wake is a host-scheduling property; PACT's guarantee is bounded waiting + visibility + a user nudge path, not delivery.

## 4. G-13 — worktrees on DSH

**Decision: the vendored skills are canonical; PACT flows must not call `create_worktree`.**

- **Why not the host tool.** `create_worktree` creates branch+checkout and **changes the calling session's cwd** (`tool-worktree/src/index.ts:16-18`). The bridge derives `session.project_dir` from the session cwd and PACT keys the project slug/session dir off that basename (`events.cwdOf`, `pact_context` project slug); a mid-session cwd change would split the session's identity and its CLAUDE.md/Working-Memory target. The skill's `git worktree add "$TARGET" -b "$BRANCH"` leaves the session cwd alone and is already the contract (`skills/worktree-setup/SKILL.md:112`). The DSH platform note says so explicitly; the goal-prompt ban on worktrees for this checkout remains a repo policy for the harness itself, not product behaviour.
- **Collision behaviour (inherited, then pinned).** (a) an existing worktree for the branch → reuse it (`SKILL.md:33`); (b) a prunable entry → `git worktree prune` then create (`:34`); (c) branch exists without a worktree → ask the user (`:35,118`); (d) an existing target directory that is not a registered worktree → `git worktree add` fails and PACT reports it; no silent removal. **State-root collisions:** none — PACT_HOME is outside the repo (P3 contract), and the session dir stays keyed to the main checkout because cwd never moves.
- **Journal evidence.** `/PACT:pause` writes `session_paused{worktree_path, branch, pr_number}` (`commands/pause.md:76-95`); `/PACT:wrap-up` writes `cleanup_summary`; the worktree setup/cleanup skills themselves are intentionally journal-free. W-L3 asserts `git worktree list` before/after, the session_paused fields, and cleanup's branch deletion.
- **Witness.** Throwaway repo (never this checkout): setup creates `.worktrees/{branch}`; second run reuses; cleanup removes worktree+branch; the lead's session cwd and project slug are unchanged before/after.

## 5. G-13 — pause/refresh and compact/resume recovery

**Pause/refresh on DSH.** The commands are playbook instructions; the journal writes in `pause.md` use the vendored `session_journal.py` through bash, which works because hook and agent children share `CLAUDE_CONFIG_DIR=PACT_HOME` (P1/G-30). The only substitution is the shutdown loop: `TaskStop` → `stop_agent` (§2). Refresh adds one DSH-specific sentence: **`/compact` is a human command in the GUI** — the model cannot call `ctx.compaction.compactNow` (it is preset-isolated and exposed only as `/compact`, `dsh-command-compact/src/index.ts:63-90`), so refresh tells the user to run `/compact` and then `/PACT:bootstrap`; DSH also auto-compacts via `compaction-basic` on overflow, so the step is optional, not a blocker.

**Resume recovery.** Verified chain: `dsh headless --session-id <id>` adopts the persisted Session (`startup.ts:59,71`); the agent loop emits `agent/created` with `source:'resume'` (`agent-loop/src/index.ts:826`); the bridge already forwards that source into the SessionStart lifecycle frame (`index.js:1286`); `session_init` dispatches on source (`session_init.py:195-238`; `_LAUNCH_SOURCES = ("startup","resume","fork")`) and `check_resume_state` surfaces paused work from the journal (`session_resume.py` "Detecting paused state"). So a paused session resumes with the journal, the Current Session block, and the pause record intact.

**What recovery honestly guarantees (and does not).**

| Claim | Status |
|---|---|
| A resumed session re-orients from the journal + context files + paused-state record | **PROVEN by design chain** (W-L4) — the hook runs with source `resume` |
| Post-compaction archive exists for the next start | **Already shipped** (P1: PostCompact from `compaction/summary+end`) |
| Pre-compaction instructions are injected before compaction | **Not available**: PreCompact is declared unsupported because DSH has no instruction channel (`events.js:84-97`); doctor prints the unsupported declaration (`cli.py:611-613`) |
| A `SessionStart` source of `compact`/`clear` is emitted by DSH | **UNVERIFIED**: the union names them (`runtime-types.ts:155`) but the audited agent loop emits only `startup`/`resume` (`index.ts:677,742,826`). The lane must probe a GUI clear/compact; until then the design does not depend on them |
| In-context state survives compaction | **No, and not claimed** — recovery means re-orientation from durable state |

## 6. G-14 — agent-memory provisioning under P3 compat #4

**Decision: provision where P3 already declared it — `~/.claude/agent-memory/PACT-<persona>/` (compat #4) — with no contract amendment.** The audit confirms the vendor composes no path (grep of `hooks/` and `skills/` `.py`/`.js` for `agent-memory` finds only docs/tests) and DSH has no service; the skill requires an address containing `/agent-memory/` (`pact-agent-teams/SKILL.md:49`). The existing Claude convention is `PACT-<persona>`; reusing it means the same index is shared across hosts — migration-free by construction.

- **Bridge contract.** `provisionAgentMemory(home, persona)` → `{path, created: bool}`: `<home>/.claude/agent-memory/PACT-<persona>/` (mode 0700), `MEMORY.md` seeded (0600) **only when absent** with a title and the satellite-naming preamble the skill fixes ("MEMORY-*.md and INDEX_*.md roll up a topic; ARCHIVE_*.md holds retired entries.", `pact-agent-teams/SKILL.md:638`); idempotent; persona name sanitised against path traversal; never rewrites an existing index. Called for the lead at activation, and for every specialist at `pact_agent` spawn (`index.js:386-470`) and at teammate `agent/created` when the name matches a persona.
- **Address injection.** The agent must be told the absolute path and the format contract "in your own context" (`SKILL.md:49,636`): the bridge injects one message at creation ("AGENT MEMORY (compat #4): <path>. Maintain `MEMORY.md` per pact-agent-teams index upkeep; use the reachability script it names.") — teammates through the existing persona injection (`index.js:1296-1315`), the lead through a `ctx.systemPrompt.context` section. Native non-PACT subagents (`subagent`/`subagent_fork`) get nothing.
- **User-visible.** `pact doctor` adds `agent_memory_root` plus counts (agents with a directory / with `MEMORY.md`), and the state-contract compat-writes report already includes class #4 (P3).
- **Tests.** Node: creates/does-not-overwrite/idempotent/perms/traversal-refusal/name mapping plus the symlinked-persona-leaf refusal. Lane: a specialist's context shows its OWN address; it appends one line to its `MEMORY.md`; the path lands under the compat #4 class (the lane asserts the class, not the state-contract auditor).

## 7. D5 witness map, work split, lane, risks

**Witnesses (D5 "end-to-end lifecycle tests").**

| W | Gap | Witness |
|---|---|---|
| W-L1 | G-09 stop | Node: `stop_agent` resolves, interrupts with ancestor authority (service double), removes roster entry, writes tombstone, refuses a later send, treats not-found as success; catalog binding test. Lane: stop a scripted teammate, assert roster + refusal. |
| W-L2 | G-09 wake | Lane: dispatch → the teammate wakes and answers its own turn; wake ledger dispatch+consumed (status-transition evidence); doctor unconfirmed line on a deliberately idle target; tombstoned-send refusal. |
| W-L3 | G-13 worktrees | Lane in a throwaway repo: create, reuse, prune, cleanup; project slug unchanged; session_paused.worktree_path + cleanup_summary. |
| W-L4 | G-13 pause/resume | Lane: consolidation → session_consolidated + session_paused; stop loop; adopt with `--session-id`; assert SessionStart source=resume and the paused state surfaced. |
| W-L5 | G-13 refresh | Lane: refresh's journal writes + the user-run `/compact` instruction present; no model-initiated compact. |
| W-L6 | G-13 honesty | Doctor/JSON: PreCompact unsupported declared; no claim of pre-compaction injection; docs section states the guarantee table (§5). |
| W-L7 | G-14 memory | Node unit suite + lane write under compat #4 + doctor counts. |
| W-L8 | Closure | Roadmap G-09/G-13/G-14 DONE with W-lines; dsh.md lifecycle section; CHANGELOG. |

**Work split (disjoint).**
- **Bridge coder (JS, `adapters/dsh`):** `index.js` (register `stop_agent`, send-refusal policy in `tools/pre-execute`, wake-ledger writes in `tools/post-execute`/`agent/status`, `provisionAgentMemory` + address injection), `lib/tools.js` (canonical `stop_agent→TaskStop`), `lib/team.js` (`removeMember`), new `lib/lifecycle.js` (pure stop/tombstone/wake/memory helpers), tests `test/lifecycle.test.js` + extend `test/tool_catalog.test.js`. **No change** to `events.js` (PreCompact already declared) or the compaction path.
- **Python coder (harness):** `playbook/compile.py` `_PLATFORM_NOTES["dsh"]` additions (TaskStop→stop_agent; do not use create_worktree; `/compact` is human; bounded-wake protocol; the tmux advice correction), `cli.py` doctor lifecycle/agent-memory lines, tests `test_playbook_dsh_notes.py` + `test_doctor_lifecycle.py`.
- **Lane owner (test-engineer):** `tools/lifecycle-lane.sh` + `.github/workflows/lifecycle-lane.yml` (no model; scripted provider; throwaway repo + state root; three phases: stop/wake, pause/resume, worktree/memory), reusing `tools/memory_lane_provider.py` patterns.
- **Neither may touch:** `vendor/pact-plugin/`, `docs/roadmap.md`, `docs/plan.md`, `CHANGELOG.md`, `docs/platforms/dsh.md` (lead-owned), or each other's files.

**Risks.** Cooperative stop is invisible to a teammate inside one long tool call (declared; flows continue). A tombstoned-but-live teammate still consumes memory until session end (declared). Wake-ledger "consumed" can be inferred from a status transition even if the message is read later in an unrelated turn — it is a visibility tool, not a delivery proof (state this in doctor/docs). Agent-memory directory naming must match the Claude convention or cross-host continuity is lost (W-L7 pins it). The lane must never run worktree commands in this checkout (goal-prompt policy; lane uses a throwaway repo). The GUI `clear`/`compact` SessionStart sources are unverified; the design works without them (probe-in-lane, do not depend).

## 8. Rulings (ratified by the lead 2026-12-03)

| # | Ruling | Recommended default |
|---|---|---|
| R1 | Is `stop_agent` = interrupt + tombstone + roster removal + send refusal acceptable as the G-09 platform equivalent, with the lingering-session residual declared? | **Yes** — it is the closest faithful primitive; the alternatives (drain the whole team per stop, or no stop at all) are worse. |
| R2 | Wake ledger location/format: bridge-owned `PACT_HOME/pact-harness/wake-ledger.jsonl` vs a journal event vs docs-only limitation | **Bridge-owned file** — no vendor schema surface, doctor-readable. |
| R3 | Agent-memory directory naming | **`PACT-<persona>`** under compat #4 — matches the existing Claude dirs and shares the index across hosts. |
| R4 | Refresh's compact step | **Instruct the user to run `/compact`**; do not add a bridge tool over the preset-isolated compaction service (that would need a new service seam and bypass a human command). |
| R5 | Worktree authority | **Vendor skills canonical; `create_worktree` forbidden in PACT flows** (cwd/project-slug split). |
| R6 | The tmux advice correction | **Docs + generated platform note only** (no vendor edit); doctor states the DSH reality. |

**Docs edits (lead at close):** `docs/platforms/dsh.md` lifecycle section (stop residual, wake limitation + bounded protocol, worktree authority, resume guarantee table, agent-memory compat #4 + address), roadmap §4/§5 rows DONE with W-lines, CHANGELOG bullet, plan.md untouched (no state-policy change).
## 9. Known behaviours and residuals (implementation round)

- **Same-name respawn is addressable and stoppable (cold-review correction).** A live, re-recorded member is NOT stopped: `recordMember` clears its tombstone, the send denial requires `tombstoned && !member`, and `stop_agent` classifies membership first (a live member is interrupted even with a stale tombstone; a non-member with a tombstone is `already_stopped`). The vendor's mandatory refresh→bootstrap secretary respawn under the same name depends on this; the earlier fresh-name-only ruling was reversed on that evidence.
- **Resolve errors are not "already stopped".** Only the vendor's not-found/already-exited signal maps to `already_stopped`; an abort, transport or unexpected error is surfaced as a stable error and never removes or tombstones a live teammate.
- **One consumption confirms one dispatch.** A consumed row confirms at most one send: exact `messageId` when both rows carry one, else the oldest unconfirmed dispatch to that target; the doctor mirrors the rule. (Ledger growth/compaction is a deferred residual — N2.)
- **Persona/agent-memory injection is name-matched, not origin-matched** (pre-existing channel): a native subagent whose label happens to equal a persona name receives the persona injection too. P4 does not narrow it; agent-memory provisioning is idempotent (absent-only seed) and confined to compat #4, so the behaviour is declared rather than changed.
- **Wake-ledger consumption is name-keyed** and the lead's mirror name is `team-lead` while DSH calls it `lead`: the ledger is a visibility tool, not delivery proof (doctor/docs must say so).
- The stop is cooperative: a teammate inside one long tool call is not interrupted mid-call; a tombstoned-but-live teammate consumes memory until session end (both declared, user-visible in doctor/docs).
- **G-51 (declared product residual):** headless SessionEnd/`cleanup_summary` delivery is at-most-once; the lifecycle lane settles bounded and then reports the single `cleanup-summary` check either from the real event or with the explicit declaration and the observed delivery ratio — never a silent pass. A follow-up shutdown drain is registered as G-51 in the roadmap.
- **Wake ordering refinement:** the waking transition can fire INSIDE the send, so the bridge pairs it with an in-flight send + monotonic tick (three ordering tests) rather than relying on row order.
- **Resolve-failure refinement:** the DSH service conflates not-found, root-unavailable and unreadable-catalog under `AGENT_NAME_NOT_FOUND`, so the bridge treats a resolve failure as already-stopped/finalised (after the tombstone/roster classification); the roster+tombstone write is one atomic config write and the inbox witness removal is best-effort after it.
- **Agent-memory permissions policy:** the bridge never chmods a directory it did not create — a pre-existing `PACT-<persona>/` directory keeps the operator's mode (the seeded index is still 0600, absent-only); the freshly created path is 0700. A symlinked leaf is refused; a symlinked agent-memory root is allowed (it is the operator's mount).
