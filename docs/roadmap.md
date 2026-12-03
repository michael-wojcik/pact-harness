# pact-harness — Universalization Roadmap

Status: canonical planning document. Last updated 2026-11-30.
Current release: v0.2.0 (tagged from `383d6b0`; GitHub release, PyPI and npm published 2026-12-01). Pinned PACT plugin: v4.8.39 (2b3c668).
Owner: PACT orchestrator sessions on this repository. Read this file after bootstrap, before any work.

---

## 0. How to use this document

This is the single source of truth for what "fully universalized PACT" means and which work remains.

Every session:
1. After PACT bootstrap, read this roadmap, then docs/plan.md and docs/progress.md.
2. Pick the highest-priority OPEN gap whose dependencies are done (see Gap Register and Milestones).
3. Create PACT tasks for it and work through PACT workflows (comPACT/orchestrate with teachback).
4. Require evidence for every claim: tests, journal events, memory rows, or a live GUI/headless run.
5. Before ending: update this file's Status Snapshot, Gap Register statuses, Milestones, and Session Log; update CHANGELOG; save session memory.
6. Never mark a gap DONE without a linked acceptance test or run.

Rules that outrank convenience: never edit vendor/pact-plugin; never bypass a PACT gate or merge approval; prefer declared unsupported over silent no-op.

---

## 1. Mission and definition of done

Mission: make pact-harness a genuinely universal, behavior-complete host for the unmodified PACT plugin — any agentic coding platform can run PACT's full behavior, with platform-neutral state and honest capability claims.

Definition of done (all eight must hold, each with evidence):

| ID | Criterion | Evidence required |
|---|---|---|
| D1 | Event parity: every PACT hooks.json event+matcher has a bridge emitter, or an explicit unsupported declaration with a user-visible warning; a test fails on silently dead events | automated event-parity test + journal samples |
| D2 | Tool-surface gating: every mutating tool channel (bash, write/edit/apply_patch, terminal, run_code, subagent dispatch, task/message mutators) is gated or explicitly exempted by policy | gated-tool inventory + bypass tests |
| D3 | Memory chain: teammate HANDOFF -> journal agent_handoff -> secretary harvest -> pact-memory -> Working Memory; wrap-up emits session_consolidated | real workstream proving memory rows + Working Memory |
| D4 | State neutrality: canonical PACT_HOME owns state; Claude-compat sandbox isolates vendor-hardcoded paths; no writes to the user's ~/.claude except declared compat | state-contract table + HOME-sandboxed CI tests |
| D5 | Lifecycle parity: compact/resume, pause/refresh, worktrees, teammate shutdown/idle/wake | end-to-end lifecycle tests |
| D6 | Platform generality: a second independent host adapter or a platform-neutral contract suite proves the ABI is not DSH-specific; tiers are honest | second adapter or contract suite + tier docs |
| D7 | Enforcement: a per-gate conformance matrix exists; a gate is promoted to enforce only with direct-vs-bridged parity; doctor reports per-gate modes | conformance matrix + doctor output |
| D8 | Docs and release: plan/progress/platform docs reconciled to reality; unsupported surfaces declared; CI green; tagged release published | docs diff + CI + release |

---

## 2. Current status snapshot

| Area | State |
|---|---|
| Repo/release | main 76372e3, tag v0.1.9, GitHub release + PyPI + npm published; contract-and-pin green |
| Claude Code adapter | native and bridged modes; bridged byte-parity proven on the corpus (T3 path) |
| DSH adapter | bootstrap ritual proven keyless and with a real model; merge-guard approvals fixed; terminal commands gated in v0.1.9; tier corrected to T2; event coverage verified; task-file mirror and metadata channel added (P1) |
| Generic/MCP adapter | T0 advisory only; plan says T1 — mismatch open |
| Memory | Chain proven end to end in a keyless throwaway lane (21/21): mirrored task file -> `agent_handoff` -> harvest -> pact-memory row -> Working Memory sync -> `session_consolidated`. The legacy store still holds the hand-curated rows until the operator runs `pact migrate-memory`; P3 ships the migration and the compat symlink (v0.4.0), and P4 provisions agent memory |
| State | one canonical adapter-resolved state root (`PACT_HOME`, default `~/.pact`) with a committed 20-row contract and exactly four declared compat writes (memory symlink, project memory, backlog, agent memory); `pact migrate-memory` moves the legacy store behind the symlink |
| Event coverage | 13 events emitted, including TaskCompleted and PostCompact; PreCompact declared unsupported (no rendering seam); doctor prints a per-registration coverage table |
| Enforcement | only merge_guard_pre and git_commit_check enforce; ~30 registrations shadow |
| CI lanes | contract-and-pin, upstream radar, model-nightly (model-turn, keyless orchestration, real-model bootstrap), memory-lane, state-contract, durability, release |

---

## 3. Principles and constraints

1. Contract-first: the vendored plugin is never edited; platform behavior is produced by adapters + the runtime.
2. Evidence over claims: green CI proves tests passed, not that a behavior exists.
3. Declared compatibility boundary: Claude-shaped ABI and paths are allowed only inside a documented compat layer; product identity and state should be PACT's.
4. Fail closed where possible; shadow mode only with a visible reason and a promotion plan.
5. Upstream changes: L0/L1 automated; L2/L3/L4 manual and reviewed.
6. PACT operating discipline: bootstrap, teachback-gated dispatch, HANDOFFs, secretary harvest, wrap-up, memory.
7. No operational shortcuts that bypass gates or approvals, even when tooling is broken — fix the tooling instead.

---

## 4. Gap register

This register is a public statement of known limitations with their acceptance tests; none of it is secret, and every entry is intended to be closed and evidenced.

Status values: OPEN, IN PROGRESS, DONE, BLOCKED, DECISION NEEDED. Priority: P0/P1/P2.

| ID | Area | Gap | Priority | Evidence / acceptance | Status |
|---|---|---|---|---|---|
| G-01 | Events | TaskCompleted is never emitted by the bridge, so the vendored agent_handoff_emitter never writes agent_handoff events | P0 | Closed by the `session/event` `team/task` listener + mirrored task file: `tools/memory-lane.sh` check `journal-agent-handoff` asserts exactly one `agent_handoff` in the lead journal (`agent=lane-teammate`, `team=session-<id8>`); python/tests/test_task_mirror_emit.py runs the real emitter twice and gets one event; adapters/dsh/test/event_coverage.test.js proves one dispatch per completion. Caveat: the lane's single journal row is compatible with either the primary `session/event` listener or the `tools/post-execute` fallback, so live session/event delivery for `team/task` remains code-level evidence (design §1 residual), not an observed platform delivery | DONE |
| G-02 | Events | PreCompact/PostCompact are never emitted; PACT compaction hooks cannot run | P0 | PostCompact emitted from `compaction/summary`+`compaction/end` with a lead-shaped frame (proven through the real adapter: `agent_type=pact-orchestrator`, `compact_summary` joined, failed compaction emits nothing); PreCompact declared unsupported with a doctor warning. Residual: a live DSH compaction was NOT triggered, so the emitter is proven at frame level, not by a live journal row | DONE (live trigger residual) |
| G-03 | Events | No event-parity test; a hooks.json event/matcher can silently have no bridge emitter | P0 | `python/tests/test_event_coverage.py` enumerates all 34 registrations against the bridge's single emitted-kind declaration (read through one node subprocess), includes a mutation test that fails when a kind is removed, and binds each declared `EVENT_*` capability to an emitter witness. `pact doctor` prints `event coverage: 33/34 registrations reachable, 1 declared unsupported` from the same table (unsupported registrations are not counted as reachable) | DONE |
| G-04 | Tasks | DSH task tools have no metadata: teachback_submit, handoff, variety, intentional_wait, signal tasks, s2_boundaries are unrepresentable | P0 | `pact_task_metadata` (a bridge-registered tool) merges the metadata into the mirrored task file; board rewrites preserve it verbatim; a handoff written after completion still dispatches once. Tests: merge/preserve/replace/late-handoff in adapters/dsh/test/event_coverage.test.js; the emitter reads it in python/tests/test_task_mirror_emit.py; the live lane stores and consumes it | DONE |
| G-05 | Tasks | Task files under CLAUDE_CONFIG_DIR/tasks/{team}/ do not exist; hooks that read them degrade | P0 | `adapters/dsh/lib/tasks.js` writes the vendor contract (`{state_root}/tasks/{team}/{id}.json`, atomic `.tmp`+rename, 0700/0600, unsafe ids rejected) from every board revision and on lead activation backfill; the live lane check `mirror-task-file` asserts the file, owner and handoff; the vendored resolver and emitter read it | DONE |
| G-06 | Memory | Memory chain is unproven end to end: harvest reads 0 events; wrap-up consolidation is a no-op; Working Memory not auto-populated | P0 | `tools/memory-lane.sh` (keyless, throwaway, real runtime + bridge + hooks + harvest + memory DB) is green 21/21: HANDOFF -> mirrored task file -> one `agent_handoff` in the lead journal -> harvest Step 0/1/4-8 -> pact-memory row for the scratch project -> ledger token -> Working Memory carries the saved Memory ID -> `session_end{source:wrap-up}` + `session_consolidated{pass:2}`; live session state provably untouched. Model turns are scripted and disclosed; a real-model run remains the nightly lane's job. Runner-verified on head 05fe3c5: g06-memory-lane 21/21, 0 failed, 0 not run, with the in-child bash leg certifying `CLAUDE_CONFIG_DIR`, `pwd` and the real session-dir resolution (run 46355035823) | DONE |
| G-07 | Tools | run_code (PTC) can write files/execute without a PACT gate (canonical RunCode, no matchers). **P2 amendment (lead decision 1, sharpened by the security review):** the inventory shows DSH's sandbox confines file writes only — PTC can spawn processes and reach the network (seatbelt `(allow default) (deny file-write*)`; bwrap without `--unshare-net`), so no session policy makes the channel bounded. Criterion: tool-mediated mutations are gated; PTC file writes are sandbox-bounded; PTC command execution and network are UNBOUNDED, and `enforce` mode refuses the transport unconditionally (`shadow` keeps PTC usable and logs the would-deny) | P0 | Closed by PR #9: `run_code_capability` refuses the PTC transport unconditionally in `enforce` mode (all session policies; fail-closed when the policy is unreadable) and logs the would-deny in `shadow`; direct file I/O stays sandbox-bounded, while exec/network are declared unbounded and refine G-07's criterion. Witnesses: `wire.test.js` policy cases (four policy answers deny in enforce, shadow allows+logs, zero hook evaluations), the fail-closed case, and the nested-execution deny case. The inventory is docs/preparation/p2-enforcement-research.md §2 | DONE |
| G-08 | Agents | Native subagent/subagent_fork can spawn agents outside PACT name/team/persona handling | P0 | Closed by PR #9: `native_dispatch` denies named/preset/PACT-token spawns, `subagent_fork`/`spawn_teammate`, `workflow`/`ralph` and any other declared dispatch channel, and allows `pact_agent` plus the anonymous cold-reviewer lane; spawn events carry `native`/`agent_preset`. Witnesses: wire allow/deny matrix + a real-playbook probe; `pact_agent` stays rostered (test_dsh_team_mirror) | DONE |
| G-09 | Lifecycle | No TaskStop tool/mapping; pause/wrap-up cannot stop teammates; wake delivery can stall | P1 | Closed by P4 (PR #12): `stop_agent` maps TaskStop — membership-first classification, ancestor-authority interrupt, atomic roster+tombstone write (the inbox witness removal is best-effort after it), unconditional tombstoned-send refusal, `already_stopped` only for the vendor's not-found signal (`STOP_AGENT_RESOLVE_FAILED` otherwise), and a re-recorded respawn clears the tombstone (the vendor refresh→bootstrap secretary path). The per-team wake ledger + doctor unconfirmed/stale surface make stalled wakes visible (declared: visibility not delivery proof; the subagent session lingers until session end). Witnesses: W-L1/W-L2 lane checks + Node suite | DONE |
| G-10 | Enforcement | No per-gate conformance matrix; only 2 gates enforce while M2 was marked complete | P0 | Closed by PR #9: `docs/conformance/gate-matrix.json` (14 rows, P1–P6 promotion policy, machine-readable), `test_gate_matrix.py` (registry cross-check, enforce-without-parity error, promotion mutation), doctor text/JSON and the docs-block equality test; only the two real-hook-proven gates stay enforced | DONE |
| G-11 | State | No canonical PACT_HOME state contract; memory DB is home-fixed in ~/.claude; project memory is repo .claude/CLAUDE.md; vendor session/team dirs use get_claude_config_dir() | P0 | Closed by PR #10: `docs/state-contract.md` commits a state contract (19 rows at P3, 20 after P4's per-team wake-ledger row; one owner per path) with a doc↔code parity test; `state_contract.py`; `pact paths`/`doctor` report `compat_root` + the four compat writes and fail on drift; the `state-contract` CI lane audits a fresh-HOME run (selftest must fail seeded escape/unattributed/symlinked-team cases) and the doctor/paths/contract witnesses W1/W2/W8 are green; W7 is narrowed (the harvest INPUT proven under the sandbox, the SAVE proven by the G-06 lane). W9's plan amendment and docs close on merge | DONE |
| G-12 | State | Legacy memory DB migration/compat strategy missing; migration must back up a 100MB DB shared with other projects | P0 | Closed by PR #10: `pact migrate-memory` (dry-run default, `--apply`, `--rollback`, 21 refusal codes) copies to `PACT_HOME/memory/memory.db`, verifies byte identity + vendored integrity through the declared read-only shim, switches the pinned path atomically to a compat symlink, and rolls back byte-identically. Lane `--migration` 21/21 on a 100-row 105,099,264-byte store, including `audit-migration`; `migrate-state` carries a canonical store with its root and re-points the compat link, verified through `pact memory status` (W6 asserts that, not 'leaves the DB alone'); the migration leg is green in CI | DONE |
| G-13 | Lifecycle | Worktree setup/cleanup, pause/refresh, compact/resume recovery are absent or unbridged | P1 | Closed by P4 (PR #12): the vendored worktree skills are canonical on DSH (create/reuse/prune/cleanup in a throwaway repo, project slug unchanged) and `create_worktree` is forbidden in PACT flows; pause writes `session_consolidated`+`session_paused` with the worktree path; resume adoption is proven (`--session-id` → `SessionStart source=resume` → the vendored paused-state prompt); refresh keeps `/compact` a human GUI step and PreCompact stays declared unsupported (doctor-visible). Witnesses: W-L3/W-L4/W-L5/W-L6 lane checks | DONE |
| G-14 | Memory | Agent-memory indexes are not provisioned on DSH | P1 | Closed by P4 (PR #12): provisioning stays under P3 compat #4 at `~/.claude/agent-memory/PACT-<persona>/` (0700 created dir, 0600 absent-only seed, symlinked-leaf refusal, traversal allowlist, idempotent), the address is injected per assembling agent (lead, mapped specialist, nothing for native/unmapped unless a label collides with a persona name — the pre-existing name channel, declared in the design §9), and doctor reports the root/counts. Witnesses: W-L7 Node suite + lane address/write/audit-class checks | DONE |
| G-15 | Playbook | Prose still contains Claude-only references (15 ToolSearch mentions in install warnings, tool names without DSH equivalents) | P1 | compiler post-processing declares/removes each; install warning drops to 0 | OPEN |
| G-16 | Approvals | Permission/approval mapping is partial: only the merge guard is bridged; other PACT approval-shaped gates observe only | P1 | map approval directives to DSH surfaces or share deny channel; test per gate | OPEN |
| G-17 | Platforms | Generic/MCP is T0 in code but T1 in plan and M4 exit criteria | P1 | implement T1 (or above) or amend plan/tier docs explicitly | OPEN |
| G-18 | Generality | Universal claim unproven: only Claude Code and DSH adapters; no platform-neutral contract suite or second independent host | P1 | second adapter OR contract suite that fails DSH-specific assumptions | OPEN |
| G-19 | Platforms | No supported GUI/desktop-profile install path; plan says the desktop profile is never touched but this session installed into it | P1 | supported installer path + docs + uninstall | OPEN |
| G-20 | Plan | pact mode CLI (per-gate shadow/enforce/off table editing) promised, absent; doctor does not print per-gate modes | P1 | Closed by PR #9 (witnesses: `test_mode_cli.py` read/edit/`--json`/unknown-id/`--profile` cases, and `wire.test.js` mode resolution + turn-stop honors-the-table case): `pact mode` read/edit/`--json`/`--dry-run` with explicit > enforceGates > global resolution, the `gates:` table applied at all five render sinks, the installer seeding/preserving it, and doctor printing the effective table with drift, env-conflict and runtime-opt-in warnings | DONE |
| G-21 | Plan | pact_task_{create,update,list,get} fallback tools promised when agentTeams is absent; none registered | P1 | Closed by PR #9 as a plan amendment (lead decision 2): DSH mounts agent-team unconditionally, so the trigger never fires and a bridge board would be a competing SSOT; `docs/plan.md` §7 records the amendment and the reintroduction check (`services.agentTeams: false` → doctor error that voids it) | DONE |
| G-22 | Plan | Doctor does not enforce tool-vocabulary completeness; MUTATING_TOOLS exists unused and DSH declares no tool catalog | P1 | Closed by PR #9: `adapters/dsh/lib/tool-catalog.json` (59 rows) + `conformance/catalog.py`; doctor fails on an unmapped mutating canonical and warns on live drift; fake-catalog mutation and a real-catalog binding test (canonicalize(native) === canonical) are the witnesses | DONE |
| G-23 | Docs | progress.md is stale: M2 header says complete except one assertion; DSH evidence says MISSING_CREDENTIAL/profile removed; M5 pin says 4.8.38; M6 lists only v0.1.6/v0.1.7; dsh.md implies T3 event coverage | P0 | Reconciled 2026-11-30: M2 marked complete with both ritual proofs; the DSH evidence block now records the keyless + real-model bootstrap proofs, terminal gating, the P1 event/memory work and the runner-verified memory lane; the pin references are 4.8.39 with the 4.8.39 corpus baseline; the release section names the v0.2.0 line; a universalization P1 section and the P2-first Next section were added; dsh.md states T2 and the per-registration coverage table | DONE |
| G-24 | Docs | latency.md does not state that the optional POSIX pre-warm daemon is uncommitted; L4 upstream handling stays manual by policy | P2 | declare both explicitly | OPEN |
| G-25 | Docs/UX | Claude-only surfaces (statusline, notifications via Claude channels, Telegram, plan-tool integration) are not explicitly declared unsupported | P2 | unsupported-surfaces table in platform docs | OPEN |
| G-26 | Tools | Tool vocabulary mapping is incomplete for some host tools (job/schedule/workflow/present and others); unmapped mutators could bypass gates | P1 | Closed by PR #9: the declared catalog covers the 52-name live snapshot plus packaged/bridge rows, `RunCode` is in both MUTATING_TOOLS and CANONICAL_TOOLS, snapshot names must be live rows (documented bridge/declaredOnly exceptions), and the completeness tests cover every mutating canonical | DONE |
| G-29 | Agents | `send_message` rejects PACT's literal lead address `team-lead` ("subagent team-lead is unavailable"); the addressable root name on DSH is `lead`, so PACT prose and the harness address model disagree | P1 | address mapping in the bridge or the compiled playbook; test that a teammate can reach the lead by the documented name | OPEN |
| G-30 | State | Agent process env lacks CLAUDE_CONFIG_DIR while hook children receive the state root, so harvest Step 0 resolves the session dir under ~/.claude instead of ~/.pact and silently finds nothing | P0 | Fixed: the bridge exports its state root at activation before the worker starts; adapters/dsh/test/harvest_root.test.js proves the real vendored resolver finds the seeded session dir from a child process, and the live lane check `bash-child-env` observes `CLAUDE_CONFIG_DIR` inside a real bash child | DONE |
| G-31 | Journal | `session_journal.py read` returns `[]` with exit 0 for a missing session dir, masking a failed read as "no events"; the harvest's prose guard is the only protection | P1 | declare the vendor behavior; harness test proving a missing journal is reported, not swallowed | OPEN |
| G-32 | Tasks | Host board does not resolve completed blockers (a task stays `ready:false` with `blockedBy:[completedId]`) and reassignment appears to pre-set `in_progress`; dependency edges are not authoritative on DSH | P1 | verify against the host; document the real semantics; adjust dispatch protocol/tests so dependency wiring is honest | OPEN |
| G-33 | Tasks/State | The mirrored task file is a two-writer contract: the bridge and the vendored hooks (`task_claim_gate.py:380-390`, `task_lifecycle_gate.py:553-559/657-663`) both whole-file rewrite it with `.tmp` + rename, so a back-write racing a board mirror can drop either side's last update, and a vendored back-write recreates the file under the hook umask (0644 by default) | P1 | define an ownership/locking or merge-on-write rule, test a forced interleaving, and verify the resulting file mode; until then the design records the window (docs/architecture/p1-event-memory.md §4.5) | OPEN |
| G-36 | Tasks | DSH task-tool arguments are not translated to Claude's vocabulary, so the vendored task gates read nothing: `task_lifecycle_gate.py:2609` reads `tool_input["taskId"]` and `handoff_ordering_gate.py:180` likewise, while DSH sends `task_id`/`action`; mapping `pact_task_metadata` to `TaskUpdate` made the gate match but still receive unusable input, so teachback/variety/handoff-ordering advisories do not fire on DSH (cold re-check probe: camel `taskId` fires, snake `task_id` suppresses) | P1 | Closed by PR #6: `normalizeArguments` aliases `task_id`→`taskId`, `action`→`status` for claim/complete/reopen/delete (native field authoritative), with `python/tests/test_task_gate_vocabulary.py` running the REAL vendored `task_lifecycle_gate` (camel fires the advisories naming the seeded task; snake suppresses; isolating id/status controls; disk-resolution control) and falsifiability-checked against the pre-fix normalizer. `release`/`reassign` status stays deliberately unmapped pending G-41 | DONE |
| G-41 | Tools | The task-argument action→status map omits `release` and `reassign`, but DSH's store sets `pending` on release and `in_progress` (owner present) / `pending` (owner omitted) on reassign; the code comment and a JS test assert the false premise, and `task_lifecycle_gate.py:3110-3136` only extends background-work records on `in_progress` (review-arch-2, PR #6, finding 2) | P1 | map reassign/release honestly, or correct the comment and test to state the deliberate omission with its consumer cited; prove where a vendored read site keys on it | OPEN |
| G-50 | Memory | The vendored `agent_handoff` emitter still suppresses without retry when a hook evaluates before the session context is persisted; the first-adoption path is fixed by the bridge's deferred dispatch, but any future path firing with an unpersisted context loses the emit | P2 | add retry/defer at the emitter call sites, or a doctor check that surfaces context-missing dispatch suppression | OPEN |
| G-49 | Security | Mirror read paths still follow a symlinked `tasks`/`tasks/<team>` component (the write/remove paths refuse it since P3); a symlink in the state root could feed the bridge wrong task data. Also no `pact doctor` check verifies the mirror directories are real directories (verifier/bridge open questions, PR #10) | P1 | refuse or empty-read on a symlinked component in the read path; add a doctor mirror-integrity check; tests | OPEN |
| G-48 | Tools | `conformance/catalog.py` enum checks assume string values: a malformed row with `"channel": []` (or a non-string `policy`/`availability`/`evidence`) raises `TypeError` instead of reporting `catalog_schema_invalid` (GitHub Copilot review thread on PR #9) | P1 | type-check each enum value before membership; test malformed rows | OPEN |
| G-52 | Lifecycle | The DSH bash tool's Linux CI sandbox cannot reach the compat-#4 agent-memory address (`ENOENT` on a visible, provisioned path), so an agent on the CI runner cannot append to its memory index through bash; desktop works. The lifecycle lane falls back to a scripted append at the same address and names it | P2 | widen/allow the sandbox path or document the CI-only limitation; the nightly model lane should record which route it uses | OPEN |
| G-51 | Lifecycle | At headless DSH disposal the real SessionEnd/`cleanup_summary` delivery is at-most-once: two identical lane runs observed 0/4 and 1/4 session-journal deliveries (the event was lost, not late; a 15 s settle cannot recover it), so the worktree/cleanup witness can be absent | P1 | add a bounded shutdown drain for the SessionEnd/teams-reaper dispatch before process exit, or a doctor-visible declared-loss surface; the lifecycle lane declares the at-most-once contract with the delivery ratio meanwhile | OPEN |
| G-47 | Tools | `decidePre()` selects the first denial only: with global `enforce` and one shadow gate whose denial precedes an enforced gate's denial, the enforced denial is missed and the call is allowed with a shadow log (GitHub Copilot review thread on PR #9; not reachable with the shipped defaults because the gates' matchers deny disjoint tool classes) | P1 | choose the first denial whose gate resolves to enforce across the whole list; negative test with two denials in mixed modes | OPEN |
| G-46 | Install | `pact install` does not share the `pact mode` symlink resolver: a cyclic profile link raises a raw `OSError` traceback (`install/dsh.py:396`) while `pact mode` refuses it cleanly, and a dangling link is materialised rather than refused; `uninstall` on a cycle silently skips (consistency, not a crash); the read-only refusal also names the link path while reporting the target's mode (backend verify, PR #9, New-C/New-D) | P1 | route the installer through `_resolve_write_target`; name the resolved target when it differs; add install cycle+dangling tests | OPEN |
| G-45 | Tools | `pact install dsh --mode off` can emit an empty `enforceGates:` list (YAML null), and `normalizeConfig` requires an array — the supported off-mode install may fail the bridge at load (cold report, PR #9, pre-existing since `addb087`; DSH's loader null handling unverified) | P1 | emit `enforceGates: []` (or omit the key) in the managed block for off mode; add an install → bridge-config load test | OPEN |
| G-44 | Tools | Re-running `pact install dsh` preserves an edited `gates:` table (F1 fix) but still recomputes `mode`/`enforceGates` from the install flags, so a `pact mode --all enforce` followed by a plain reinstall silently reverts the global mode and the enforce-gate list (test-p2, PR #9, declined item 1) | P1 | either preserve `mode`/`enforceGates` from an existing block like `gates` (with a `--force`/`--reset` escape) or refuse to rewrite them without an explicit flag; add a reinstall-preservation test | OPEN |
| G-42 | Tools | `blocked_by` is aliased to `addBlockedBy` for every action while DSH applies it only under `set_dependencies` (and create); a reassign carrying `blocked_by` produces owner+addBlockedBy in one frame — the composite signature `is_owner_wiring_shape` (shared/dispatch_helpers.py:319-328) treats as terminal wiring — so the ordering gate evaluates a dependency the store discarded (review-arch-2, PR #6, finding 3) | P1 | Closed by PR #6: the alias is scoped to `team_task_create` and `set_dependencies` (`BLOCKER_LIST_NATIVE`/`BLOCKER_LIST_ACTIONS`), the native field is authoritative, a negative test covers seven non-wiring actions, and an engine probe shows the fixed frame is silent while the pre-fix composite still denies (liveness control) | DONE |
| G-39 | Tools | Real-hook proof asymmetry: the JS engine test now drives a real `tool.pre` frame through the real `handoff_ordering_gate` (seeded team config; silent for the fixed frame, deny for a presented composite with a liveness control), but the `blocked_by`→`addBlockedBy` alias itself is not driven through the gate, and no test drives a `team_task_update` post frame through `events.toolEvent` — the completion `status` alias's post-path wiring is unwitnessed | P1 | add a Python-level PreToolUse parity proof so both legs run the same harness, plus a post-path `events.toolEvent` witness for the `status` alias | OPEN |
| G-40 | Tools | `blocked_by` is DSH's complete blocker list while Claude's `addBlockedBy` is a delta. PR #6's narrowing closed the non-wiring cases, but `owner` is still unscoped: a schema-legal `set_dependencies` + `owner` call discards the owner in the store while the frame carries owner+addBlockedBy — the composite signature `handoff_ordering_gate` treats as dispatch wiring — and the real gate denies it (reproduced at `ef0cc6f`; `task_lifecycle_gate` E1 also arms a phantom owner watch) | P1 | scope `owner` by action (keep it for `reassign`, and for `create` where PACT's wiring is canonical) or state the deliberate exception; then verify with a live composite call before any `handoff_ordering_gate` promotion | OPEN |
| G-43 | Tools | The real-engine PreToolUse test is not hermetic against `PACT_DISPATCH_VARIETY_MODE`: with the env var set to `shadow` (the gate's own recommended opt-down) the liveness control cannot see a deny and the test false-reds (cold re-check, PR #6, N2) | P1 | set `PACT_DISPATCH_VARIETY_MODE=deny` and clear other `PACT_*` overrides in the worker env for that test | OPEN |
| G-38 | Tools | The keyless orchestration lane runs the real DSH runtime with the checkout as cwd, and its `session_init` hook rewrote the live project-memory Current Session block — reproduced twice (`session-0aae1215` at 04:47Z and `session-82fa1f40` at 18:27Z), repaired by hand both times. Lanes must not mutate the developer's project memory | P1 | Closed by PR #10: both lanes pin `CLAUDE_PROJECT_DIR` to their scratch project and snapshot `$ROOT/.claude/CLAUDE.md` (+ `.lock`) digests before/after, failing on any delta; the verifier's F1 fix made the check non-vacuous and proved it on four synthetic pre/post states. memory-lane 23/23 locally and in CI; no live-project-memory write observed | DONE |
| G-37 | Tools | The event-coverage test binds only session-backed kinds to their declared hook; for the other 11 kinds a wrong-but-existing `dshHook` still passes (mutation: `agent.start` declared as `subagent/end` leaves 21/21 event-coverage tests green) | P1 | Closed by PR #6: fixtures derive the hook from `EMITTED_EVENTS` and assert the declared kind is exactly the one produced; a real declaration mutation (`agent.start`→`subagent/end`) fails 3 tests, and a separate harness-sensitivity case keeps the wrong-but-existing-hook probe. Residual: the real-hook reader proof covers only PostToolUse (G-39) | DONE |
| G-35 | Security | Mirror path hardening: a symlinked team DIRECTORY component is still followed (the write lands inside the victim dir and the new chmod applies to it), and a deeply nested handoff throws RangeError AFTER the metadata is written (dispatch skipped until reconciliation) | P1 | Closed by PR #10: `lib/tasks.js` refuses symlinked `tasks`/`tasks/<team>` components before any mutation (`MIRROR_SYMLINKED_COMPONENT`, write and remove paths; the remove path is a quiet no-op) and caps metadata depth (`MIRROR_METADATA_TOO_DEEP`, 64, checked before writing). Six negative probes fail pre-fix; 10/10 independent probes and a full revert all bite. Residual (G-49): read paths still follow a symlinked component; a doctor mirror-integrity check is still missing | DONE |
| G-34 | Memory | Dispatch durability is at-most-once per session: a crash or a failed hook dispatch between the mirror's completion claim and the emit loses that HANDOFF until something reconciles it | P1 | Closed by P3b (PR #11): the three-run `durability-lane` (injection → first-adoption recovery → replay suppression, 12 checks) proves the mechanism and found a real defect — the first adoption evaluated the re-dispatch before `SessionStart` persisted the session context, so the vendored emitter suppressed it without retry (rows appeared only on the next adoption). Fixed JS-only: `backfillTaskMirror` collects re-dispatches and the lead `agent/created` branch fires them after the awaited `session.start` evaluation; lane RED→12/12 twice, ordering test bites under mutation. Not exactly-once: a later activation re-dispatches but the content-keyed marker keeps rows/markers/`task_metadata_snapshot` at 1/1/1. Residual: G-50 (emitter suppress-without-retry for other unpersisted-context paths) | DONE |

Done (do not redo): terminal_send gating (v0.1.9); AskUserQuestion normalization for the merge guard (v0.1.8); subagent role classification and child-mirror suppression (v0.1.8); request-service registration via ctx.inject; direct ToolDefinition for pact_agent; interpreter pinning; bootstrap ritual proven keyless and with a real model; v0.1.6-v0.1.9 releases; GUI proof in the desktop profile; lifecycle diagnosis of the memory chain.

---

## 5. Milestones (exit criteria map to D1-D8)

| Milestone | Scope | Exit criteria | Depends |
|---|---|---|---|
| P1 — Event and memory truth | G-01, G-02, G-03, G-04, G-05, G-06 | every hooks.json event/matcher emitted or declared; a real PACT workstream produces harvest-derived memory rows and populated Working Memory; wrap-up emits session_consolidated | none |
| P2 — Tool/agent coverage and enforcement | G-07, G-08, G-10, G-20, G-21, G-22, G-26 | mutating-tool inventory fully gated/exempt; per-gate conformance matrix; promotion policy; fallback task tools or plan amendment; doctor vocabulary check | P1 |
| P3 — State neutrality | G-11, G-12 | PACT_HOME state contract; compat sandbox; memory DB migration/compat; CI fails writes outside PACT_HOME | P1 |
| P4 — Lifecycle parity | G-09, G-13, G-14 | compact/resume, pause/refresh, worktrees, teammate shutdown/idle/wake, agent memory proven | P1 |
| P5 — Platform generality and honest docs | G-15, G-16, G-17, G-18, G-19, G-23, G-24, G-25 | second host or contract suite; tier reconciliation; supported GUI install; docs reconciled; unsupported surfaces table; release | P1-P4 |

P1 was closed on 2026-11-30: G-01..G-06 and G-30 are DONE with linked tests and the `memory-lane` run (§10). One honesty caveat is recorded in G-02: the compaction emitter is proven at frame level; a live DSH compaction was not triggered.

P2 was closed on 2026-12-02 (PR #9, product head `da4e95c`): G-07, G-08, G-10, G-20, G-21 (amended), G-22 and G-26 are DONE with linked witnesses; the gate matrix, the tool catalog, `pact mode` and the two policy rules are in the tree, and the review record (`docs/review/p2-enforcement.md`) carries every round's reports and receipts. Residuals opened by P2: G-43, G-44, G-45, G-46; G-39/G-40/G-41 still block `handoff_ordering_gate` promotion.

P3 was closed on 2026-12-02 (PR #10, merged for `v0.4.0`): G-11 (the committed 19-row state contract with the compat boundary and the HOME-sandboxed `state-contract` lane), G-12 (`pact migrate-memory` with the atomic compat-symlink switch and byte-identical rollback, and `migrate-state` re-pointing the compat link when it moves the canonical store), G-35 (mirror symlink refusal + metadata depth cap) and G-38 (lane project-memory pin + live-digest checks) are DONE with linked witnesses; the independent verification corrected F1 (the vacuous live-project-memory check) before close. Deferred: G-34 to P3b (the immediate follow-up before P4). Residuals registered by P3: G-47 (deny precedence in `decidePre`), G-48 (catalog enum type guards), G-49 (mirror read-path symlinks + doctor mirror-integrity check).

Work may overlap, but no milestone is complete until its gaps are DONE with evidence.

---

## 6. Platform capability matrix (claimed vs proven)

| Capability | Claude Code | DSH | Generic/MCP |
|---|---|---|---|
| Hook events | native passthrough (all) | 13 events emitted; PreCompact declared unsupported with a doctor warning | advisory tools only |
| Tool gating | native hooks | bash + terminal gated; run_code policy-governed (unconditional enforce refusal) and native dispatch attributed (G-07/G-08 DONE) | none (advisory) |
| Task metadata/HANDOFF | native | bridge-owned metadata (`pact_task_metadata`) written into mirrored task files | pact_task_* advisory tools |
| Memory/harvest | native | keyless chain proven 23/23 (G-06 DONE, v0.2.0); legacy DB migration shipped (G-12, v0.4.0) | pact_memory_* tools |
| State neutrality | Claude-shaped by definition | adapter-resolved state root with a committed 20-row contract (19 at P3; P4 added the per-team wake ledger) and four declared compat writes (G-11/G-12 DONE, v0.4.0) | harness state root for journal only |
| Lifecycle | native | partial | none |
| Declared tier | T3 | T2 (honest: `event.compact.pre` is not available) | T0 implemented / T1 planned |

---

**Release state (2026-12-03):** P1 merged (PR #5 → `37dc78e`), and its follow-up (PR #6 → `393b447`) closed G-36, G-37 and G-42 with a real-vendored-gate proof, a declaration-mutation proof and an engine deny probe; `v0.2.0` is tagged and verified on GitHub, PyPI and npm. P2 is closed (PR #9 → `e97a16e`; `v0.3.0` tagged on the merge commit and verified on GitHub, PyPI and npm), closing G-07, G-08, G-10, G-20, G-22 and G-26 with G-21 amended. P3 is closed on merge (PR #10; `v0.4.0` tagged on the merge commit), closing G-11, G-12, G-35 and G-38. P3b is closed on merge (PR #11; `v0.4.1` tagged on the merge commit), closing G-34 with the durability lane and the first-adoption fix. P4 is closed on merge (PR #12; `v0.5.0` tagged on the merge commit), closing G-09, G-13 and G-14; G-51 (headless SessionEnd delivery at-most-once) and G-52 (CI bash sandbox cannot reach compat #4) are registered. The next milestone is P5 (platform generality). Residuals: G-33 (two-writer mirror), G-47 (deny precedence in `decidePre`), G-48 (catalog enum guards), G-49 (mirror read-path symlink + doctor mirror check), G-50 (emitter suppress-without-retry), G-51 (headless SessionEnd at-most-once), G-52 (CI bash sandbox vs compat #4), G-39 (PreToolUse parity proof), G-40 (`owner`-scoping composite, blocks `handoff_ordering_gate` promotion), G-41 (`release`/`reassign` status semantics), G-43 (engine test env hermeticity), G-44/G-45/G-46 (install/mode residual defects).

## 7. Target state contract (committed in P3)

Canonical root: the adapter-resolved state root — `PACT_HOME` when set, `CLAUDE_CONFIG_DIR` for the Claude adapter, `~/.pact` for every other adapter (default).

| Data | Canonical location | Vendor compat mapping |
|---|---|---|
| sessions | PACT_HOME/pact-sessions | vendor reads CLAUDE_CONFIG_DIR/pact-sessions (already redirected) |
| teams | PACT_HOME/teams | Claude-shaped roster mirror under CLAUDE_CONFIG_DIR/teams (already mirrored) |
| tasks | PACT_HOME/tasks | mirror task files under CLAUDE_CONFIG_DIR/tasks for vendor hooks |
| memory | `PACT_HOME/memory/memory.db` | **declared compat #1**: `~/.claude/pact-memory/memory.db` becomes a compat symlink to the canonical store after `pact migrate-memory`; rollback restores the original bytes and verifies resolution |
| project memory | `<project>/.claude/CLAUDE.md` (PROJECT-owned) | **declared compat #2** (and its `.lock`); lanes pin `CLAUDE_PROJECT_DIR` to a scratch project; `PACT_HOME/projects/<slug>/memory.md` is reserved for P4 and unwritten in P3 |
| backlog | `~/.claude/pact-backlog` | **declared compat #3**: home-pinned by the vendor `get_backlog_dir()`; no override (D3) |
| agent memory / ledger | `~/.claude/agent-memory/{agent}/` | **declared compat #4**: the platform-given root; P4 provisions it |
| logs/caches | PACT_HOME/logs, PACT_HOME/cache | none |
| compat root | PACT_HOME/claude-compat | hook processes run with HOME/CLAUDE_CONFIG_DIR pointing here when sandboxing |

Rules (enforced by `docs/state-contract.md` and the `state-contract` lane): one owner per path; vendor-hardcoded paths are listed with their override mechanism and are exactly the four declared compat classes above; the `state-contract` CI lane runs with a sandboxed HOME and fails any durable write outside PACT_HOME except those four; adding a compat write is a docs change reviewed with the table. Migration takes a backup and documents rollback.

---

## 8. Session operating protocol

Start: bootstrap -> read this roadmap -> claim the next ready milestone/gap -> create tasks (teachback gates where required) -> dispatch specialists.
During: evidence-first; no shadow-mode promotion without matrix; no vendor edits; document adaptations only after the consumer is verified.
End: update roadmap statuses and session log; update CHANGELOG; save memory; commit/push via the normal gate/approval path; tag a release when a milestone definition is met; run wrap-up.
Release cadence: semantic versions; a tag must match every manifest; contract-and-pin strict; publish via the tag-triggered lane.
Escalation: L2/L3/L4 upstream changes are manual; conflicting priorities go to the user.

---

## 9. Next-session prompt (generic, reusable)

Use this as the first message of any new session:

> YOUR PACT ROLE: orchestrator. Invoke Skill(PACT:bootstrap) immediately. Then read docs/roadmap.md, docs/plan.md, docs/progress.md and the latest CHANGELOG entries. This repository is pact-harness, a universal host for the unmodified PACT plugin. Work the highest-priority OPEN gap in docs/roadmap.md whose dependencies are done (start with milestone P1 unless the roadmap says otherwise). Follow the session operating protocol in that document: create PACT tasks, use evidence-first verification, never edit vendor/pact-plugin, never bypass PACT gates or merge approvals, and before ending update the roadmap statuses, session log and CHANGELOG, save memory, and release when a milestone definition is met. Report progress as milestones: what is now proven, what remains, and exactly which gap IDs changed.

---

## 10. Session log

| Date | Version | Session/work | Evidence | Roadmap updates |
|---|---|---|---|---|
| 2026-11-27/28 | v0.1.6 | contract/runtime/bridge, upstream sync, conformance corpus, release lane | CI lanes, conformance corpus | foundations |
| 2026-11-28 | v0.1.7 | absorbed PACT v4.8.39 (L0) via radar PR; release published | contract run, PR #2 | pin maintenance |
| 2026-11-29 | v0.1.8 | subagent role classification, child-mirror suppression, merge-approval normalization; GUI proof | PR #3, contract success, 61/61 | G-27/G-28 done |
| 2026-11-29 | v0.1.9 | terminal-command gating; live GUI denial check; contract green | PR #4, 65/65, PyPI/npm 0.1.9 | terminal gating done |
| 2026-11-29 | - | wrap-up, memory diagnosis (harvest dead), state critique, roadmap created | 4 saved memories, this document | gap register seeded |
| 2026-11-30 | v0.2.0 | G-36/G-37 follow-up (PR #6): task-tool vocabulary reaches the vendored gates with a real-gate proof; per-kind hook binding; blocked_by alias narrowed; P1 docs carried | 401 Python / 107 Node; real vendored `task_lifecycle_gate` camel-vs-snake proof; engine deny probe closed; 3 declaration mutations fail | G-36, G-37, G-42 DONE; G-39/G-40/G-41 OPEN |
| 2026-11-30 | v0.2.0 | P1 event and memory truth: `session/event` emitters (TaskCompleted, PostCompact), PreCompact declared unsupported, event-coverage test + doctor table, tier T3→T2, task-file mirror + `pact_task_metadata`, harvest-root export, memory-lane acceptance | 397 Python / 100 Node; `g06-memory-lane` 21/21 on the runner (run 46355035823); `contract-and-pin` pass (run 46355035812); review record docs/review/p1-event-memory.md | G-01..G-06, G-30, G-23 DONE; G-33..G-37 registered OPEN |
| 2026-12-01 | v0.2.0 | Release: PR #6 merged (`393b447`); tag `v0.2.0` on `383d6b0`; GitHub release, PyPI `pact-harness` and npm `@pact-harness/dsh` at 0.2.0 verified | release run 46562210956; https://github.com/michael-wojcik/pact-harness/releases/tag/v0.2.0; PyPI/npm 0.2.0 | released |
| 2026-12-02 | v0.3.0 | P2 tool/agent coverage and enforcement: gate matrix as SSOT with P1–P6 promotion policy, per-gate `pact mode` table at every render sink, declared tool catalog with canonical binding, `run_code_capability` (unconditional enforce refusal) and `native_dispatch`, G-21 amendment, install/profile/symlink hardening. Merged as PR #9 (`e97a16e`) after both required checks passed; tag `v0.3.0`; GitHub release published with wheel + sdist, PyPI `pact-harness` 0.3.0 and npm `@pact-harness/dsh` 0.3.0 verified | 520 Python passed + 1 skip on 3.12.7 (CI) and 3.14.6; 146 Node; 30/30 + 13/13 mutation batteries; 4 warm reviews + cold lane + 4 verification rounds in docs/review/p2-enforcement.md; contract-and-pin 29m49s and g06-memory-lane on the release head | G-07/G-08/G-10/G-20/G-21/G-22/G-26 DONE; G-43–G-46 OPEN |
| 2026-12-02 | v0.4.0 | P3 state neutrality: committed 19-row state contract with doc↔code parity, PACT_HOME compat root + the four declared compat writes, HOME-sandboxed `state-contract` lane with a biting auditor selftest, `pact migrate-memory` (copy→verify→atomic symlink switch→byte-identical rollback, 21 refusal codes) with `migrate-state` re-pointing the compat link, G-38 lane project-memory pin + live-digest checks, G-35 mirror symlink refusal + metadata depth cap | 594 Python passed + 1 skip on 3.12.7 and 3.14.6; 152 Node; lane selftest 8/8, state 20/20, migration 21/21 on a 105,099,264-byte store, memory-lane 23/23; independent verification (F1 correction) + security/test-integrity/cold/architecture review round with two more blockers fixed | G-11/G-12/G-35/G-38 DONE; G-34 deferred to P3b; G-47/G-48/G-49 OPEN |
| 2026-12-03 | v0.5.0 | P4 lifecycle parity: `stop_agent`→TaskStop (membership-first tombstones, ancestor-authority interrupt, atomic roster+tombstone write (inbox removal best-effort), unconditional send refusal, narrow already_stopped, respawn-clears-tombstone), per-team wake ledger + doctor unconfirmed/stale surface, vendor worktree skills canonical with create_worktree forbidden, pause/resume proven via --session-id with paused-state surfacing, agent-memory provisioning under P3 compat #4 with per-assembling-agent addresses, and a 30-check lifecycle lane (completeness guard, abort seam, declared G-51 at-most-once cleanup) | 182 Node; 614 Python + 1 skip on 3.12.7 and 3.14.6 (615 under the CI-like env); lifecycle lane 30/30 twice plus the CI-like runs; 20-row state contract after the wake-ledger row | G-09/G-13/G-14 DONE; G-51 OPEN; P5 next |
| 2026-12-03 | v0.4.1 | P3b dispatch durability: the three-run durability lane (injection → first-adoption recovery → replay suppression, 12 checks) proved the shipped reconciliation dropped the first adoption's HANDOFF (the re-dispatch was evaluated before `SessionStart` persisted the session context; the emitter suppresses without retry) and fixed it JS-only (backfill collects re-dispatches, the lead branch fires them after the awaited `session.start`), with an ordering test that fails under mutation; the spec's open question settled (a later activation does not duplicate `task_metadata_snapshot`) | 153 Node (152 + ordering test); lane RED before (3 failed/12) then 12/12 twice; Python suite unchanged at 594 + 1 skip | G-34 DONE; G-50 OPEN (emitter suppress-without-retry residual); P4 next |

---

## 11. Open decisions

1. Compatibility strategy for Claude-hardcoded paths: HOME sandbox vs compat symlink vs upstream proposal. Recommendation: symlink + sandbox tests first, upstream issue second.
2. Second platform for D6: implement a native adapter for another host, or a platform-neutral contract suite that proves the ABI. Recommendation: contract suite first, then a native adapter.
3. Generic/MCP final tier: keep T0 as declared policy or implement T1+ (G-17).
4. Gate promotion tolerance: which gates are safe to enforce given false-positive risk; define per-gate criteria.
5. Whether statusline/notifications/Telegram/plan-tool surfaces are permanently unsupported or need platform equivalents.
6. Release cadence for parity milestones: every milestone or every two.
7. DSH tier claim: RESOLVED 2026-11-30 — corrected to T2 rather than keeping a T3 that needs an unsupported `event.compact.pre`. The doctor and the coverage test now fail a capability that has no emitter witness (§4 G-02/G-03).

---

## 12. References

- docs/plan.md — approved original plan (contract, adapters, milestones)
- docs/progress.md — milestone history (stale; reconcile against this roadmap)
- docs/platforms/claude-code.md, dsh.md, generic.md, mcp.md — per-platform behavior and tiers
- docs/latency.md — transport measurements
- docs/architecture.md — architecture and capability model
- CHANGELOG.md — release history
- This roadmap is canonical; no external session brief is required.
- Memory entries in pact-memory for project pact-harness (currently 4; must become harvest-derived)
