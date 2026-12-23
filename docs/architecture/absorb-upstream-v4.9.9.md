# Architecture: Absorb upstream PACT v4.9.9 — contracts, dispositions and CODE partition

Status: ARCHITECT-phase design artifact for feature `absorb-upstream-v4.9.9`.
Worktree: `/Users/mj/Sites/pact-harness/.agents/worktrees/absorb-upstream-v4-9-9`.
Head at design time: `850eacf` (`Merge pull request #64 from michael-wojcik/fix/dsh-parity-remediation-2026-12-16`). The two PREPARE records and this architecture record are untracked new docs alongside that HEAD.
Vendored PACT in the worktree at design time: **v4.9.5 (`edfea499…`)**. The pin has **not** been moved by this phase.
Product code is unchanged by this phase. This record is written only to `docs/architecture/`.

Inputs:
- `docs/preparation/absorb-v4.9.9-upstream-delta.md` — upstream delta, decision register D-01..D-16, evidence index.
- `docs/preparation/absorb-v4.9.9-harness-surface.md` — intake conventions, pin inventory, fresh v4.9.5 baseline, ordered verification matrix.
- Read-only upstream checkout at scratch `/tmp/v499tree` (v4.9.9, commit `c56c722b…`), read directly during ARCHITECT; it is **not** a worktree input and must never be committed.
- Design-time live probe of this DSH teammate's Bash environment: `CLAUDE_CONFIG_DIR=/Users/mj/.pact` (present), `CLAUDE_CODE_SESSION_ID` empty/unset, `CLAUDE_PID` empty/unset, `PACT_PLUGIN_ROOT` empty/unset. This is the only runtime observation made in ARCHITECT; every other runtime outcome below is a contract and a witness to execute in CODE/TEST.

Scope rule: this document freezes implementable and testable contracts. Where a preparation record says "predicted", the contract below names the witness that must turn it into a measured fact. Nothing here is post-change evidence; closure evidence is produced only on frozen committed HEAD (section 7).

---

## 0. Executive summary

v4.9.9 is a vendor intake with **two real bridge gaps** and a **docs/notes correctness obligation**. The rest of the register is source-supported but must be witnessed or explicitly waived, not assumed.

| # | Finding | Architecture response |
|---|---|---|
| **C1** | DSH synthesizes `task.completed` with `actor.type = owner` and the lead session. v4.9.9's `agent_handoff_emitter` now steps aside for exactly that shape (canonical non-lead teammate frame), expecting the lead-side `task_lifecycle_gate` emit to write the row. DSH's teammate-side `PostToolUse TaskUpdate` frame is not canonical (child session), so no path writes the row. G-50's retry replays the same step-aside frame and is ineffective. | **FIX at the projection seam**: the bridge-synthesized `task.completed` event is a root-session system projection, not a teammate-authored hook frame. `events.taskEvent` emits `actor: { role: 'unknown', name: sanitizeId(owner) }` (no `type`). `legacy_stdin` then carries no `agent_type`; the emitter's step-aside precondition is false and it writes the row itself. Upstream hooks are untouched. |
| **C2** | `wait_filler_gate` END-W needs a watcher lock named `wait-<lead-session-id>-<64hex>.lock` under `{state_root}/pact-filler-state/`. `pact_wait` names the lock from `CLAUDE_CODE_SESSION_ID`; a DSH agent shell does not inherit it (live probe), so the lock falls back to `wait-<digest>.lock` and `live_session_watcher` never opens it. | **FIX at the activation/environment seam**: export `CLAUDE_CODE_SESSION_ID` into the host process environment with the *canonical lead session id used in hook frames* (`events.sessionIdOf(rootSession)`), never overwriting an explicit value. Deterministic gate witness plus a live DSH background-watcher probe. If the live probe fails, disclose END-W as non-functional rather than claim it. |
| **C3** | Upstream #1765 prose tells agents to resolve `{config_dir}` with a shell `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"`; the DSH compiled note still says every path below is absolute. In DSH, the operator shell value can differ from the active state root. | **DOCS/COMPILE FIX**: amend `_PLATFORM_NOTES["dsh"]` and its snapshot tests in the same commit; recompile and inspect the generated notes. No hook behavior change. |
| **C4** | END-R (repeated filler turn-end) is dead on DSH: no `transcript_path` in frames, and upstream parses Claude-format JSONL. | **WAIVE-INERT**: no fake transcript is synthesized in this intake. Plain repeated denials remain; the platform difference is documented honestly (D-05/D-16). |

Everything else in D-01..D-16 is verification-only, mechanical re-measurement, or documentation truth after C1/C2 are witnessed. **No vendor source is patched. No release is made. No version or CHANGELOG entry is bumped.**

---

## 1. Pin absorption convention (binding on integration and every CODE owner)

### 1.1 Prepared, not released

v4.9.9 absorption follows the landed v4.9.5 precedent (`aa840b3`: "Prepared, not released; no tag or release-close in this commit"):

| Surface | During this feature |
|---|---|
| `harness/pact-pin.json` | Moved by `tools/sync-upstream.sh` to `tag: v4.9.9`, upstream commit `c56c722b…` (full SHA recorded by the tool). Only hand-edited pin input. |
| `vendor/pact-plugin` gitlink | Rewritten by sync; checked-out tree must match the pin. |
| `harness/upstream-surface.v1.json` | Regenerated by sync; never hand-edited. |
| `harness/corpus/pact-4.9.9.json` | Additive generated output of sync. |
| `harness/corpus/pact-4.9.5.json` | **Frozen old-pin replay evidence. Do not edit.** It must still replay after the bump. |
| `docs/conformance/kimi-code-parity-matrix.json` | **Not generated by sync.** Hand-updated `upstream.version` / `upstream.commit`; other counts only from fresh measurement. Coupled to `test_docs_claims._assert_kimi_parity_inventory`. |
| Python version (`0.11.1`), adapter package version (`0.12.0`) | **Unchanged.** `test_version.py` pins the intentional gap. |
| `CHANGELOG.md` | **Unchanged.** Release-prep owns any prepared entry later. Top entry stays historical. |
| Tag / release / release-close | Out of scope. Not performed. |
| README / progress / roadmap / platform docs | Live current-state sentences move to v4.9.9; keep the "absorbed, not released and not verified as a release" caveat and the statement that v0.11.1 release evidence is not PACT v4.9.9 release parity. |
| Dated receipts (e.g. `docs/platforms/kimi-code.md:63,71`, latency measurements) | Historical. Keep dated wording; do not rewrite as v4.9.9 receipts. The live pin-check receipt at `:67` is refreshed/contextualized. |
| Frozen parity evidence under `docs/review/dsh-parity-remediation-2026-12-17/` and the closure report mirrors | Only re-emitted by the existing official generator on final source (section 7); never hand-edited, never mass-replaced. |

### 1.2 Sync sequence and the exit-3 hazard

1. **Integration only** runs `tools/sync-upstream.sh` from the worktree root (not prep, architect, or unit coders). It rewrites the pin and manifest, moves the vendor gitlink, and writes the new corpus. It never commits.
2. Exit ladder: `0` = L0–L2 green, `3` = otherwise. **Exit 3 does not mean the tree is untouched** — earlier runs rewrote pin/manifest/vendor before failing L3. On any non-zero exit: inspect `git status`, `git diff harness/pact-pin.json`, `git diff --submodule`; fix deliberately or restore/revert deliberately. Never commit a half-moved pin and never assume "failed = unchanged".
3. Expected tree change: only pin JSON, manifest JSON, vendor gitlink, new `pact-4.9.9.json` (plus untracked scratch excluded). The sync never writes the Kimi matrix, docs prose, or CHANGELOG.
4. Commit the pin absorption before parallel units measure anything (U0). All later pins/counts/evidence bind to this new vendor tree.
5. Upstream `hooks.json` is reported byte-identical v4.9.5→v4.9.9, so registration counts are expected to stay stable — but every count quoted in docs/matrix/evidence comes from the post-sync measurement, not from that expectation.

### 1.3 Post-sync measurements to record (do not backfill from prep)

- `tools/check-vendor-pin.sh` → OK on v4.9.9 + new short SHA.
- `pact_harness upstream verify --plugin-root vendor/pact-plugin/pact-plugin` → errors 0; record measured registrations, env reads, hashed artifacts, modules.
- Temp-dir DSH playbook build (`pact playbook build --platform dsh --plugin-root <synced vendor plugin> --out <tmp>`): exit 0, warnings, artifact counts (commands/personas/protocols/references/skills), and the `{config_dir}` note diff.
- Conformance (`53 checks / 24 frames / 35 exercised / 0 fail` expected baseline), doctor T0 (environment-specific warnings disclosed), new corpus replay if generated and valid.
- `P8_COLLECTED`: the living Python collection pin is `1852` at baseline. It moves **only if Python test functions are added or removed**. Architecture prefers extending existing Python note tests so the count stays 1852 (section 4, U3); if it moves, the measured final count is written once to `python/tests/test_docs_evidence_ledger.py:103` and the living guarded literals in `test_docs_claims.py` (Round-36/37/38 P8 region, e.g. `:4112`) are updated deliberately in the same landing change. Frozen historical counts are untouched.

---

## 2. Where the changes land (three disjoint seams)

```
DSH host tool call
  └─ bridge adapters/dsh/index.js  (activation env: C2; task mirror; dispatchTaskCompleted)
       ├─ events.js taskEvent()  ──►  Event v1  (C1: actor projection)
       │       └─ HarnessWorker (python) ── legacy_stdin → hook JSON on stdin
       │                                      └─ vendored v4.9.9 hooks + shared/ (UNMODIFIED)
       └─ ask() → worker.evaluate → decode/decisions → hook result returned to host
                                              └─ PreToolUse deny + turn_stop (C2/D-04)
Agent Bash shell (inherits host process env)
  └─ pact_wait.py launched by agent/background → lock under {CLAUDE_CONFIG_DIR}/pact-filler-state
Playbook compile (Python, product docs)
  └─ python/src/pact_harness/playbook/compile.py _PLATFORM_NOTES["dsh"]  (C3)
```

- Seam A (JS projection): `adapters/dsh/lib/events.js::taskEvent` only. No Python runtime change, no vendor change.
- Seam B (JS host environment): `adapters/dsh/index.js` near `exportHarvestRoot` and `apply(ctx, config)` (plus a small new helper module if desired to keep U1/U2 files disjoint). Hook-child env is already correct: `runtime/env.py::build_hook_env` L46-70 sets `CLAUDE_CONFIG_DIR=state_root`, `CLAUDE_PLUGIN_ROOT`, `CLAUDE_PID`, optional project/session id per invocation. Only the host process environment inherited by agent-run Bash is missing the session id.
- Seam C (Python product docs): `playbook/compile.py` notes + paired tests. Generated playbook artifacts are produced by the build; never hand-edit build output.

No bridge change is needed for `continue:false` translation (already `decode.py:536-550` → `decisions.js` `turn_stop`), canonical team files (already written by bridge/worker), or filler denial rendering.

---

## 3. Decision register — dispositions

Vocabulary: **FIX** = product code/notes change; **VERIFY-ONLY** = no product change expected, witness required; **WAIVE-INERT** = upstream mechanism cannot fire on DSH, documented; **DOCS-ONLY** = prose/notes truth update; **MECHANICAL** = refresh measured inventory.

| ID | Disposition | Unit | Contract / witness |
|---|---|---|---|
| D-01 | **FIX (C1)** | U1 | Teammate self-completes owned task carrying `metadata.handoff` → exactly one `agent_handoff` row in lead journal, attributed to owner, with handoff content. |
| D-02 | **FIX via C1** (no separate code) | U1 | `handoff.js::dispatchVerified` unchanged. First emit now lands (no step-aside); no `retry-suppressed`/`still unverified` warning on normal persisted context. Retry/verification safety net remains covered; if an unpersisted-context case defers, it must still converge to exactly one row and never duplicate. |
| D-03 | **VERIFY-ONLY** | U4 | Lead completes teammate-owned task (`team_task_update(action=complete)`) → exactly one row, emitted lead-side via `task_lifecycle_gate`; concurrent bridge `TaskCompleted` adds no duplicate. `pact_task_metadata` handoff after completion reaches upstream #956 backstop. |
| D-04 | **VERIFY-ONLY** | U4/runtime | Real `wait_filler_gate` exit-0 JSON with deny + `continue:false`/`stopReason` decodes to denial plus a single v2 `turn_stop` directive carrying gate attribution; host ends the lead turn. |
| D-05 | **WAIVE-INERT** | U4/U5 | No `transcript_path` in DSH frames ⇒ `turn_scope.transcript_tail` None ⇒ END-R never fires. No Claude-JSONL transcript forgery. Document repeated fillers as plain deny without turn-end; parity note records DIFFERENT outcome, not a pass. |
| D-06 | **FIX (C2)** + runtime-gated | U2/U4 | Export canonical lead session id as `CLAUDE_CODE_SESSION_ID`; `pact_wait` then names lock `wait-<sid>-<64hex>.lock` under `{state_root}/pact-filler-state/`. Gate finds live watcher → deny + `continue:false` `END-W`. Live DSH background probe required for a "working" claim; otherwise documented gap. |
| D-07 | **VERIFY-ONLY** | U4 | Inert filler commands (bare `:`, `true`, literal `echo`/`printf`, constant heredoc, `sleep`) are denied for lead **and** teammates through existing DSH decision rendering; no transcript needed. |
| D-08 | **VERIFY-ONLY** (+ hygiene tests) | U4 | `{state_root}/pact-filler-state/` holds gate state `<session>.json` and `wait-*.lock`; ownership/mode test helpers accept it; `session_end` reader/reaper runs under DSH hook env and cleans expired locks without touching unrelated files. |
| D-09 | **DOCS-ONLY (C3)** | U3 | Compiled DSH notes make `{config_dir}` authoritative as the bridge's active state root and override the shell `echo` recipe; `echo` recipe never becomes primary DSH instruction. |
| D-10 | **DOCS-ONLY / verify** | U3/U5 | Recompiled bodies carry #1761 Glob/Grep probing prose; DSH native `glob` handles dot/`./` patterns and `grep` header semantics as described. Record one live tool check; do not alter generic tool names. |
| D-11 | **VERIFY-ONLY** | U3 | `bootstrap_gate` Glob/Grep settlement only when search root covers state dir; normal worktree searches unaffected. No DSH change. |
| D-12 | **MECHANICAL** | U4/U5 | `hook_infra_classifier`/inventory/count surfaces refreshed only from fresh measurements after sync; doctor/catalog/conformance outputs recorded. |
| D-13 | **VERIFY-ONLY** | U4 | Observe real worker stderr/warning surface for deferral line. No bridge suppression. With C1 the normal persisted-context path emits without deferral; record what a missing-context frame shows. |
| D-14 | **VERIFY-ONLY** | U1/U4 | Owner attribution from `teammate_name`/task owner preserved; journal `task_id` sanitized as before. |
| D-15 | **DOCS-ONLY (C3)** | U3 | `_PLATFORM_NOTES["dsh"]` amended; headings/labels only edited where a statement is actually false on v4.9.9; compiled playbook re-examined for new upstream prose. |
| D-16 | **DOCS-ONLY after witnesses** | U5 | `docs/platforms/dsh.md` binding contract reflects measured v4.9.9 behavior (C1 row ownership, revised-handoff/dedup, END-R limitation, END-W verdict). |

---

## 4. Contracts

### C1 — Synthesized `task.completed` is a non-teammate-typed projection (D-01, D-02, D-14)

**Current code** — `adapters/dsh/lib/events.js:334-354`:
`taskEvent(task, session, teamName)` builds a v1 `task.completed` event on the lead session with `actor: { role: 'teammate', name: sanitizeId(owner), type: sanitizeId(owner) }` (L343), `task.teammate_name = owner`, `task.owner = owner`.

**Why v4.9.9 breaks it** (read from pinned upstream source):
- `legacy_stdin` derives `agent_type` from the event actor's type (or name). With `actor.type = owner`, the hook frame says `agent_type="<owner>"`, non-blank and non-lead.
- `hooks/agent_handoff_emitter.py` step-aside block (L506-516) exits silently when: team name present, task owner is a non-empty string, frame `agent_type` is a non-blank string, `not pact_context.is_lead(input_data)`, and `pact_context.is_canonical_journal_frame(input_data)`.
- `is_canonical_journal_frame` (shared/pact_context.py L2361-2401) is true here: the bridge passes the lead session, and the mirrored team config's `leadSessionId` equals it.
- So the emitter assumes the lead-side `task_lifecycle_gate` emit will write the row. For a DSH teammate self-completion, the real teammate-side PostToolUse `TaskUpdate` frame runs under the child agent's session, is not the canonical lead frame, and does not emit. Result: no row anywhere. G-50 retry replays the identical synthesized frame, hits the same step-aside (`retry-suppressed`) — D-02 is a consequence, not a second bug.

**Contract change** — in `taskEvent` only:

```js
actor: { role: 'unknown', name: sanitizeId(owner) },
```

Update the docstring at L326-333: the event belongs to the lead session and the task attribution stays the owner (`task.owner`, `task.teammate_name`), but the actor is the root-session system projection — not a teammate-authored frame — so the actor carries no `type`. `role: 'unknown'` makes the Python actor projection omit `agent_type` (and `agent_name` remains the owner name from `actor.name`). Keep `session`, `team`, `task` fields unchanged.

**Resulting hook inputs**:
- Emitter frame: `teammate_name` still derives from `owner_value or input_data.get("teammate_name")` (emitter L325) ⇒ owner preserved; `agent_type` **absent** ⇒ the `isinstance(frame_agent_type, str)` conjunct of the step-aside is false ⇒ emitter runs its own emit path: eligibility (owner, non-teachback, non-signal, non-empty handoff) → marker dedup → `agent_handoff` journal event.
- `is_lead` is false (no agent_type), but that no longer matters because step-aside is skipped only on absent agent_type; the emitter writes rather than deferring.
- Deferral/diagnostic label: `classify_frame` (shared/frame_role.py L34-82) with no agent_type may label the frame `lead` when the team scan matches `leadSessionId` (or `teammate` if team config is missing). This is only a diagnostic label for the deferral line. It does not change emit authority; C1 does not depend on it. Record the observed label under D-13 rather than forcing `frame_role`.
- Other hooks on the same frame (`task_lifecycle_gate` PostToolUse for real `TaskUpdate` calls) consume distinct events with their real actor; untouched.

**Alternatives rejected**:
1. *Write the journal row in the bridge or fabricate a canonical lead hook frame* — duplicates upstream emitter eligibility/marker/journal logic inside JS, creates two writers and ordering races, and falsely attributes a teammate's handoff as lead-authored. Rejected.
2. *Route every completion through the lead* — regresses the DSH team protocol (teammates self-complete in their spawn prompt; G-50/lead-side assumptions depend on plugin-mediated completion). Rejected.
3. *Patch vendor `agent_handoff_emitter.py`/`frame_role.py`* — vendor is pinned upstream, never locally patched; every future sync would conflict and parity evidence would bind to a divergence. Rejected.
4. *Change `DshAdapter._agent_type_for`/Python adapter globally* — DshAdapter must stay byte-equivalent to the other adapters' event-to-frame contract; the defect is the bridge's event actor projection, and changing Python would alter every consumer of `actor.role='teammate'`. Rejected.

**Why `role: 'unknown'` is honest, not a hack**: the event is synthesized by the root bridge after mirroring a team task ledger revision; no teammate hook process authored it. The task owner attribution lives on `task.owner` / `task.teammate_name` and the ledger mirror. Other adapters' genuine teammate-authored hook frames still carry teammate actor types. If Python-side `actorOf`/EventV1 tests assert the DSH taskEvent actor, update the one living expectation to `role:'unknown', name: owner` with no `type`.

**Witness contract (U1, deterministic, real vendored v4.9.9 hooks)**:
`adapters/dsh/test/v499_handoff_emit.test.js` using the real `HarnessWorker` pattern from `tool_normalization.test.js:2889-2955` (temp state root, seeded team config + session context + team tasks, real `pluginRoot: vendor/pact-plugin/pact-plugin`; `PYTHONPATH=<repo>/python/src`, `PACT_PLUGIN_ROOT=<vendored plugin>`, `CLAUDE_CONFIG_DIR` isolated or unset per pattern):
1. Build `task.completed` via the real `events.taskEvent(mirroredTask, leadSession, team)` and assert `actor` shape. Evaluate on the real worker with an owned completed task whose mirrored `metadata.handoff` is a full valid HANDOFF. Assert lead journal has exactly one `agent_handoff` row; `task_id`/agent/owner attribution and handoff payload present; assert hook meta is not a suppression/deferral artifact. A direct bridge-level witness should drive `dispatchTaskCompleted`/`dispatchVerified` so the retry path and absence of retry warnings are observed, not only a raw worker call.
2. Negative controls: non-handoff completion → zero rows; teachback/signal task → zero rows (upstream eligibility); replay identical event → still one row (content-keyed marker).
3. Unpersisted-context/retry variant (G-50): the existing retry path still converges to one row once persisted; if the upstream behavior defers, assert the observed warning and that no duplicate appears after retry.
4. Update `adapters/dsh/test/event_coverage.test.js:631` expectation for `taskEvent` actor and its comment; keep every other event actor untouched.

**Acceptance**: deterministic test above green; full Node suite green; no vendor diff.

### C2 — Canonical lead session identity in the host process environment (D-06)

**Facts**:
- `wait_filler_gate._filler_state_root()` = `{config root}/pact-filler-state`; hook children get `CLAUDE_CONFIG_DIR=state_root` via `build_hook_env`, so gate state lives at `{state_root}/pact-filler-state/`.
- `pact_wait._launch_session()` reads `CLAUDE_CODE_SESSION_ID` from its own process env; absent/unsafe ⇒ empty ⇒ lock named `wait-<digest>.lock`. Present and matching holder regex ⇒ `wait-<session>-<digest>.lock`.
- `shared/turn_scope.live_session_watcher(root, session_id)` opens only `wait-<re.escape(session_id)>-[0-9a-f]{64}\.lock`, requiring a live exclusive `flock`, matching holder session, and `until` in the future.
- `shared/wait_target.arm_command` emits a bare `python3 …/pact_wait.py --team … --task … --predicate … --deadline …` with no env prefix; the watcher inherits whatever environment the agent Bash tool gives it.
- Live probe: agent Bash has `CLAUDE_CONFIG_DIR` but **no** `CLAUDE_CODE_SESSION_ID`. `adapters/dsh/index.js` has `exportHarvestRoot` only; `runtime/env.py` supplies the id to hook children only. Therefore END-W is currently unreachable on DSH even though both ends otherwise agree on the state root.

**Contract**:
1. New pure helper in the bridge (name suggestion `exportSessionIdentity(leadSessionId, env = process.env, logger)`, placed beside `exportHarvestRoot` in `index.js` or a new `lib/` module). Behavior: trim/validate; value must be exactly the canonical lead session id used in outgoing hook frames — i.e. `events.sessionIdOf(session)` (`sanitizeId(stripSessionPrefix(rawId))`, ≤64 chars, same value the gate sees as `session_id`). Do **not** export the raw `session-…` host id (prefix differs from frame id ⇒ lock filename mismatch), team name, or a raw host id that `sanitizeId` would transform. If empty, do nothing and return `{set:false}`. If `env.CLAUDE_CODE_SESSION_ID` is already non-empty: never overwrite; if different from canonical, log a warning like `exportHarvestRoot` does for `CLAUDE_CONFIG_DIR`; return existing value. Else assign and log info. Return `{set, value}`.
2. Wiring: establish the export as early as the canonical lead id is known in the bridge lifecycle, before any lead agent Bash call can launch a watcher. If `apply(ctx, config)` has access to the root/lead session identity, call it next to `exportHarvestRoot(settings, process.env, ctx.logger)`; otherwise call it from the first hook-handling point that observes the lead frame/root session (the same canonicalization path that already passes `root.session` to dispatchTaskCompleted). The implementation must name the chosen site in its HANDOFF. On disposal, leftover process env is harmless but restoring a value the bridge itself set is acceptable hygiene.
3. Process-environment scope: agent-run Bash inherits the host environment. In-process teammate Bash shares it, so a watcher launched from a teammate shell would also stamp the lead id. That matches upstream's in-process assumption that the session holder is the lead; the gate only interprets END-W on lead frames. Hook children are unaffected because `build_hook_env` overrides `CLAUDE_CODE_SESSION_ID` per invocation. Record this in the HANDOFF.
4. Do not export `CLAUDE_PID` for this feature: the live-watcher predicate requires holder session and future `until`, not pid; adding more host-wide env is unnecessary surface.
5. Do not modify `pact_wait.py`/`wait_filler_gate.py`/`turn_scope.py`. If the pinned upstream gate rejects a canonical id that passes `sanitizeId` (length/charset), treat that as a runtime finding and disclose it rather than editing vendor.

**Witness contract**:
- Deterministic (U2/U4): helper unit tests with an env copy — set when absent; canonicalizes input; never overwrites differing existing value and warns; empty no-op. An integration test proves the value available to a spawned child process is exactly the canonical lead session id, and that a real `pact_wait.py` invocation launched with that env + `CLAUDE_CONFIG_DIR=<stateRoot>` creates `{stateRoot}/pact-filler-state/wait-<canonical-sid>-<64hex>.lock`.
- Deterministic gate (U4): with that lock held by a live watcher process, send a real lead PreToolUse Bash filler frame (e.g. `echo ok`) through the real `HarnessWorker`; assert hook output has deny + `continue:false`/`stopReason` carrying END-W and decoded directives are deny + one v2 `turn_stop` (gate `wait_filler_gate`). Without a lock, same frame is a plain deny with no `turn_stop` (also witnesses D-05 END-R inert on a second consecutive filler). The watcher process must be reaped in `t.after`.
- Live DSH probe (verifier/runtime owner, not substitute for deterministic tests): in an installed DSH session under a real PACT team, run a lead Bash filler to receive the gate's denial/arm guidance, launch the `pact_wait` watcher as one DSH background task, inspect the lock file/holder record and confirm the process is alive holding `flock` with `until` in the future, then issue a further filler as lead within the same turn and observe exit-0 deny + `continue:false` END-W surfaced as `turnStopGuidance`. Record exact lock filename, holder, timings, and whether DSH's background launcher keeps the watcher alive. **Pass ⇒ END-W verified working. Fail of env export or watcher liveness ⇒ D-06 remains a documented parity gap (CLAUDE_CODE_SESSION_ID export may still land as correct enabling substrate with passing deterministic tests), never a fabricated green.**

### C3 — DSH playbook notes: `{config_dir}` authority (D-09, D-15, D-10)

**Current**: `python/src/pact_harness/playbook/compile.py:47 _PLATFORM_NOTES` dsh tuple opens with "Every path below is absolute and points at the PACT tree vendored for this installation." Existing notes include headings "Team contract (PACT v4.9.5)", "Boundary drain (PACT v4.9.5)", "Peer-wait alarms (PACT v4.9.5)" (L~97,118,130), snapshot-guarded by `python/tests/test_playbook_dsh_notes.py`. Upstream #1765 injects the shell recipe `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` into six compiled entries and leaves literal `{config_dir}` occurrences in them; `platform_notes` currently never mentions `{config_dir}`.

**Contract**:
1. Amend `_PLATFORM_NOTES["dsh"]` so the compiled DSH instructions state, unambiguously and near the existing team-contract/state-root bullet: on DSH, `{config_dir}` is the bridge's **active PACT state root** (the configured state root exported to the host as `CLAUDE_CONFIG_DIR` when the operator supplied none); an agent resolves it from the injected absolute paths in its playbook (`{config_dir}/plugins/…`), **never** by running the upstream `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` recipe, because an operator-provided shell value may differ and `$HOME/.claude` is not the DSH state root. Keep the existing statement that the bridge exports `CLAUDE_CONFIG_DIR` only when unset and that the shell value must never be assumed equal to the state root. This is consistent with the live probe (`CLAUDE_CONFIG_DIR=/Users/mj/.pact`) and with `exportHarvestRoot` L725-744.
2. Qualify the absolute-path opening bullet so it is true: paths built from the harness-injected plugin root are absolute; `{config_dir}` placeholders are resolved to the active state root per the new bullet (do not leave "Every path below is absolute" standing unqualified while literal unresolved placeholders remain in compiled bodies).
3. Headings/labels: the three `(PACT v4.9.5)` notes describe bridge contracts introduced then. Do **not** rename them merely for cosmetics. Re-read each against synced v4.9.9; if a statement is still true, keep label and text (provenance). If one is falsified by v4.9.9 (peer-wait/turn-end/boundary behavior), amend that statement and its snapshot deliberately, and report which. Any new bullet is unversioned or labelled accurately; exact copy is the implementer's wording within this contract, paired with `test_playbook_dsh_notes.py` updates in the same change.
4. Do not edit vendored upstream command/agent/skill sources to remove #1765 prose — the DSH platform note is the override layer, and DSH tool names (`glob`/`grep`) remain generic in upstream. Recompile and inspect generated notes/bodies after sync (U3 measurement); record counts (6 entries; `{config_dir}` literal occurrences 5/3/3/6/7/4 predicted) from the synced tree.
5. Tests: extend the existing note tests in place (preferred, keeps collected count 1852): assert new `{config_dir}` authority bullet text, negative control that `$HOME/.claude` / `echo …CLAUDE_CONFIG_DIR` is not taught as authoritative, qualified absolute-path opening, JSON notes publication, generic marker guards still pass. If new test functions are added instead, report the measured collected count to U5/U6 for the P8 pin update.
6. D-10: no code change expected for native Glob/Grep prose; recompiled bodies carry it. Run one DSH-native `glob` check on a `./`-prefixed dot/dir pattern (and if practical a descendant grep header count) and record result; if DSH rejects a pattern form the new prose assumes, report as platform finding, do not silently edit upstream skill text.

### C4 — END-R waiver (D-05)

DSH frames have no `transcript_path` (`events.js` only mentions it in a comment; no caller passes it). `turn_scope.transcript_tail(frame)` returns None, `turn_opener(None)` is None, and END-R requires a non-None opener. Even a threaded DSH transcript is not Claude-format JSONL expected by `_opens_turn`. Therefore on DSH a repeated filler within one turn stays a plain deny; only END-W (C2) can produce `continue:false`/`turnStopGuidance`. This intake does **not** synthesize a transcript. `docs/platforms/dsh.md` records this as a known platform outcome difference; conformance/closure must not count END-R as witnessed-equivalent. A future transcript-projection feature would be separately scoped and validated against upstream's parser.

---

## 5. CODE work units (disjoint write scopes)

All units run after U0 in the same worktree. "Owner" is a persona/teammate role; assign actual names at dispatch. No two units edit the same file. Tests that belong to a unit are written by that unit unless noted; U4 is the independent behavior-witness owner for paths other than C1's own regression.

| Unit | Owner | Writes (exclusive) | Depends on | Acceptance |
|---|---|---|---|---|
| **U0 Pin absorption** | integration (team lead/devops) | `harness/pact-pin.json`, `harness/upstream-surface.v1.json`, `harness/corpus/pact-4.9.9.json`, `vendor/pact-plugin` gitlink; commits prep/architecture records | none | sync exit recorded; pin v4.9.9/`c56c722b…`/tag v4.9.9; manifest/corpus regenerated; old corpus untouched; `check-vendor-pin.sh` OK; post-sync measured counts captured in HANDOFF (registrations/env reads/artifacts, playbook build counts+notes occurrences). On exit 3 tree inspected and remediated deliberately. |
| **U1 C1 bridge projection** | js-bridge (pact-backend-coder) | `adapters/dsh/lib/events.js` (taskEvent actor + docstring only), `adapters/dsh/test/event_coverage.test.js` (taskEvent actor expectation), new `adapters/dsh/test/v499_handoff_emit.test.js` | U0 | C1 contract; deterministic real-worker witness teammate self-complete → exactly one `agent_handoff` row, attribution owner, replay dedup, negative controls; bridge dispatch/retry path exercised and no spurious retry warning; targeted + full Node green. |
| **U2 C2 session identity export** | js-bridge or runtime-coder | `adapters/dsh/index.js` near `exportHarvestRoot`/`apply` (and optionally new `adapters/dsh/lib/session_identity.js`), new `adapters/dsh/test/v499_session_identity.test.js` | U0 (can run parallel to U1 if helper kept out of `events.js`; if wiring touches a line U1 edits, coordinate or sequence U2 after U1) | Helper contract set/never-overwrite/warn/canonical; spawned child sees canonical lead sid; real `pact_wait` produces `wait-<sid>-<64hex>.lock` in `{stateRoot}/pact-filler-state/`; no regressions in existing bridge tests. Live DSH probe is executed later by verifier/runtime witness using this code and its result recorded (U2 supplies any debug aid needed). |
| **U3 C3 compiled DSH notes** | docs-truth / playbook coder | `python/src/pact_harness/playbook/compile.py` (`_PLATFORM_NOTES["dsh"]` only), `python/tests/test_playbook_dsh_notes.py` (and `test_playbook.py` only if a structural guard must move) | U0 | C3 contract; build DSH playbook in temp from synced vendor → exit 0 warnings []; notes mention `{config_dir}` authority and no unqualified false absolute-path claim; snapshot/negative tests updated together; targeted pytest green; prefer extending existing functions (no collected-count move). Recheck three legacy notes against v4.9.9 and report verdicts. |
| **U4 Behavior witnesses + runtime probes** | test-engineer / runtime-witness | new `adapters/dsh/test/v499_wait_filler.test.js`, `adapters/dsh/test/v499_handoff_paths.test.js`, optionally `v499_state_hygiene.test.js`; existing state-ownership tests only if they fail on new `pact-filler-state`; no product code | U1, U2, U3 for final run (test authoring may start from contracts) | Deterministic real-hook witnesses for D-03 (lead completes owned task → one row via gate; backstop after completion; revised content adds row; concurrent bridge dispatch no dup), D-04/D-06 gate END-W with real lock and D-05 plain-deny/no turn_stop without lock, D-07 inert denials for lead and teammate, D-08 state root listing/modes/reaper, D-13 stderr routing observation, D-14 attribution. Live installed-DSH probe for END-W background watcher liveness + turn-stop surfacing, with exact lock/holder/timings; record pass or documented gap. Any product defect found → report to owning unit; do not fix product code here. |
| **U5 Docs, live claims, matrix** | docs owner (docs-truth) | `docs/platforms/dsh.md`, `docs/platforms/kimi-code.md`, `docs/conformance/kimi-code-parity-matrix.json`, `docs/roadmap.md`, `docs/progress.md`, `README.md`, `docs/latency.md` (current caveats only), living claim tests if pin literals require; `docs/architecture/absorb-upstream-v4.9.9.md` only if lead asks for amendments | U0 for pin/matrix; U1–U4 measured facts before finalizing `dsh.md`; may draft pin prose after U0 | Matrix upstream version/commit == pin == registry via `test_docs_claims`; `kimi-code.md:67` live pin receipt refreshed from actual `check-vendor-pin.sh` on v4.9.9; no live "current v4.9.5" claims outside dated/historical context; not-released + not-release-parity caveats retained; `dsh.md` binding contract matches measured behavior incl. actor projection note, one-row/revised-handoff semantics, END-R waiver, END-W verdict; G-53 truthful (no fabricated corpus); `docs/progress.md`/README counts only measured values; docs tests green. |
| **U6 Freeze, official evidence, final verification** | verifier / evidence-core with lead | regenerated official evidence under `docs/review/dsh-parity-remediation-2026-12-17/evidence/**` and closure mirrors `docs/review/dsh-behavioral-parity-remediation-closure.{md,json}`; no product/docs edits (defects bounce to owner) | U0–U5 committed | Final source frozen (all product/tests/docs committed); re-emit official receipts with the existing generator on that HEAD (section 7), audit pass, dispositions/closure refreshed, `verify-closure` green; final isolated full Python + clean-env full Node + conformance/upstream verify/corpus replay recorded fresh with counts/durations; P8 pin reconciled to measured count; `git status` clean; no frozen old evidence hand-edited. |

**Sequencing**: U0 first (commit). Then U1, U2, U3 in parallel (U1/U2 file-disjoint by construction; U3 Python only). U4 authors witnesses against these contracts and runs after U1–U3 land. U5 finalizes pin prose/matrix once U0 measurements exist and finishes `dsh.md` only after U4 + live probe verdict. U6 last on committed frozen tree. No unit touches `CHANGELOG.md`, versions, old corpus, or vendor sources.

**User approval flags / boundaries**:
- `tools/sync-upstream.sh` is run only by integration/U0 in this worktree (it mutates pin/vendor/gitlink; never commit scratch `/tmp/v499tree`).
- Official evidence re-emission rewrites generated receipts/closure mirrors under the frozen review namespace via the existing tooling — allowed as the established remediation ceremony, never by hand-editing receipts or weakening guards/tests.
- If post-sync a current-behavior frozen prose claim or pinned parity assertion turns false because of v4.9.9, **escalate to lead with exact evidence**; do not mass-replace frozen history or relax tests. Re-emitting official evidence on final HEAD is the only sanctioned way to rebind fingerprints.
- No merge/PR actions by teammates; lead owns integration decisions.

---

## 6. TEST strategy — ordered verification matrix

Fresh v4.9.5 baseline (from PREPARE, on clean tree): Node `557 pass / 0 fail / 0 skip`; Python collected `1852`; isolated full Python `1851 passed / 1 skipped / 0 failed` (496.18 s); conformance `53 checks / 24 frames, 35/35 exercised, 0 fail`; pin OK; upstream verify 0 errors. These are comparison baselines, not post-change evidence.

| Order | When | Command (from worktree root) | Expected / record |
|---|---|---|---|
| 1 | after U0 | `tools/sync-upstream.sh` (integration); then `git status --short`, `git diff --submodule`, `git diff harness/pact-pin.json` | pin/manifest/gitlink/new corpus only; exit recorded; exit-3 tree checked deliberately. Commit U0. |
| 2 | after U0 | `tools/check-vendor-pin.sh`; `PYTHONPATH=python/src python -m pact_harness upstream verify --plugin-root vendor/pact-plugin/pact-plugin` | pin OK v4.9.9; errors 0; record measured counts. |
| 3 | after U0/U1..U3 | `env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/v499_*.test.js adapters/dsh/test/event_coverage.test.js` (targeted) | all new deterministic witnesses pass, no skips. |
| 4 | after U3 | Playbook build in temp dir from synced vendor (`pact playbook build --platform dsh … --out <tmp>`) + note inspection | exit 0, warnings []; counts recorded; `{config_dir}` note present; six entries' raw recipe superseded by DSH note. |
| 5 | after U3 | `PYTHONPATH=python/src python -m pytest python/tests/test_playbook.py python/tests/test_playbook_dsh_notes.py python/tests/test_runtime_env.py -q` | pass; collected count unchanged if only existing functions extended. |
| 6 | after U4/U5 | `env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js` | baseline 557 + new test count, 0 fail, 0 skip; record exact total and duration. |
| 7 | after U5 | docs/claims set: `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_version.py`, `test_gate_matrix.py`, `test_claim_matrix.py`, `test_docs_unsupported.py` (fast targeted) | pass on committed final source after evidence rebind; `P8_COLLECTED` equals measured collection (1852 if no Python test functions added/removed; otherwise updated measured literal + living guards). |
| 8 | after U5 | Live probes in installed DSH (separate from deterministic Node suite): END-W arm/background/filler turn-stop; inert deny rendering; `glob` `./` pattern; install/doctor sanity | record exact observations; pass ⇒ claim, fail ⇒ documented gap; never infer pass from unit mocks. |
| 9 | freeze | Commit all product/test/docs. `git status` clean. | Frozen source HEAD recorded (and evidence generator's source fingerprint). |
| 10 | after freeze | Official parity evidence re-emission (section 7) on frozen HEAD | fresh receipts/audit/dispositions/closure; `verify-closure` green; old frozen history not hand-edited. |
| 11 | final HEAD | Isolated full Python with real 3.12.7 shim ahead: `PATH=/Users/mj/.pyenv/versions/3.12.7/bin:/Users/mj/.pyenv/versions/3.14.6/bin:$PATH PYTHONPATH=python/src python -m pytest python/tests -q` (invoke 3.14.6 `python` as in baseline; budget ~8+ min) | compare with baseline: no new failures; record exact passed/skipped/failed/duration; expected `1851 passed / 1 skipped` if collected still 1852. |
| 12 | final HEAD | `PYTHONPATH=python/src python -m pact_harness conformance`; `… corpus replay harness/corpus/pact-4.9.5.json --plugin-root vendor/pact-plugin/pact-plugin`; replay new `pact-4.9.9.json` if feasible; optional isolated doctor T0 | record measured output; old corpus replays unchanged; no regression vs baseline. |
| 13 | closure | `git log -1`, `git status --short`, diff review by lead + independent reviewers | clean; only intended files changed; no `/tmp/v499tree`, scratch, or frozen-history rewrites tracked; P8/living count consistent; G-53 wording truthful. |

Environment notes: clean Node runs must `env -u CLAUDE_CONFIG_DIR` (differs when operator env set); the Python full-run baseline needed the real 3.12.7 shim ahead of PATH because `python3.12` must resolve to it, while pytest itself ran under 3.14.6; doctor T0 local 3.14 warning is environment-specific. Use isolated HOME/PACT_HOME/DSH_HOME for manual doctor probes. Bump-duration budget for the full Python run and evidence generation.

**Witness map by decision** (all in new `v499_*.test.js` files unless noted):
- D-01/D-02/D-14 `v499_handoff_emit.test.js`: real worker + real emitter on event from fixed `taskEvent`; bridge dispatch path; one row; replay; negatives; retry.
- D-03/D-16 `v499_handoff_paths.test.js`: real lead PostToolUse `TaskUpdate` completion → row source gate; no dup from bridge dispatch; post-completion `pact_task_metadata` handoff backstop; revised handoff adds row; identical revised content suppressed. Measure actual `source` and content-key behavior; do not assert prose labels without reading the journal produced by the real pinned hooks.
- D-04/D-05/D-06/D-07 `v499_wait_filler.test.js`: real `wait_filler_gate` through worker on lead and teammate PreToolUse Bash filler frames; lock present/absent; decoded `turn_stop`; inert commands denied. Plus live DSH probe for background watcher (order 8).
- D-08 `v499_state_hygiene.test.js` or existing state-ownership tests: state root listing/modes after gate+watcher; session_end reaper. Use isolated temp state roots; never touch operator `~/.pact`.
- D-13 observation recorded in U4 HANDOFF (real worker stderr/warnings field for a deferral-shaped frame).

---

## 7. Evidence ceremony on frozen HEAD (U6)

The DSH parity evidence is bound to a canonical source fingerprint. `tools/parity_evidence/receipts.py::_source_tree_fingerprint` hashes non-ignored tracked + untracked (non-`--others` excluded) files from git and excludes only `docs/review/dsh-parity-remediation-2026-12-17/` and the two closure report mirrors. Therefore **this preparation/architecture record, every code/test/docs edit, the moved vendor gitlink, and the new manifest/corpus move the fingerprint; existing official receipts under the review namespace are stale until re-emitted.** Expect the live parity tests to be red in the intermediate tree after source edits; that is signal to run the ceremony, not to weaken or rewrite pinned assertions.

Procedure (verifier/evidence-core with lead; existing tooling only):
1. Freeze: every product/test/doc change committed; `git status` clean; record HEAD and confirm the fingerprint inputs are final.
2. Generate fresh official receipts on that tree with the existing CLI (`PYTHONPATH=python/src python -m tools.parity_evidence.cli generate --out docs/review/dsh-parity-remediation-2026-12-17/evidence --force` per `cli.py` parser; owners runtime-witness/boundary-proof/evidence-core perform the arms their receipts cover). Never copy or hand-edit receipt JSON, archive bytes, or manifests. Fresh manifests must record the new pin baseline (`vendorCommit c56c722b…`, `pactVersion 4.9.9`) and freshly measured host/runtime environment.
3. `… cli.py audit --root <evidence> --require-pass` → pass; `… cli.py archive …` / `boundaries` / `probe-fork` as the generator's retained steps require; `… cli.py dispositions --out …` derives findings from artifacts; refresh the closure report JSON/MD mirrors through the established A31 flow.
4. `… cli.py verify-closure --evidence <evidence> --report docs/review/dsh-behavioral-parity-remediation-closure.json` → pass. Commit the regenerated evidence/closure outputs (excluded from fingerprint, so source fingerprint stays bound).
5. Re-run the final verification matrix on the final committed HEAD (orders 11–13) and record fresh counts/durations. If any source file must change after emission, the freeze is broken: fix → recommit → re-emit. Partial re-emission is not closure.
6. Reconcile `P8_COLLECTED`: if Python collected count moved from 1852, update the one living literal and its living guarded assertions in the same landing change before freeze; if unchanged, expect 1852. Never backfill old delivered counts or relax assertions to chase green.
7. Honesty ledger: G-53 (upstream corpus qualification absent without `PACT_UPSTREAM_REPO`) remains open and is not a v4.9.9 regression; END-R (D-05) is a documented platform outcome difference; END-W (D-06) is claimed working only if the live probe in U4 passed; every other D-row carries its deterministic witness result. Frozen historical evidence that becomes semantically outdated after the pin move is reported to the lead with exact evidence — only the official generator rewrites the binding, nothing is mass-replaced.

---

## 8. Residual risks and open items to measure

- **Runtime unknowns**: actual `session.id` observed by DSH child Hook frames vs canonical `events.sessionIdOf(rootSession)`; whether the bridge can set the canonical lead id before the first lead Bash call; whether DSH's background launcher keeps a watcher subprocess alive holding `flock` for the whole turn; how `turn_stop` END-W renders to the host. Each has a named witness; none is asserted from static reading alone.
- **Bridge ordering**: `mirrorToolTaskResult` dispatches `TaskCompleted` while a later PostToolUse `ask` for the lead's own completion may race. D-03 witness measures exactly-one row and warnings; if a benign verification miss produces a spurious warning, report it as an observation/defect for U1/U2 triage rather than hiding logs.
- **`classify_frame` deferral label**: with C1 an absent-`agent_type` frame can be labelled `lead` or `teammate` depending on team config presence; diagnostic only. D-13 records actual output.
- **Non-note upstream prose drift**: v4.9.9 changed many commands/protocols/skills; DSH relies on the platform-note override layer plus compiler placeholder handling. U3/U5 re-inspection covers the notes and six entries; any broader drift discovered during sync tests is reported, not silently patched.
- **Post-sync counts and living pins**: registrations/hashes/artifact counts and P8 collection are measured after U0/U-tests; docs and evidence quote only measured values.
- This document changes no product code, writes no tests, runs no sync and executes no hooks. All outcomes in sections 4–7 are contracts for CODE/TEST, not claims of achieved state.
