# P1 — vendor contract and memory-chain audit

**Status:** research deliverable for milestone P1 (gaps G-04, G-05, G-06). Read-only except this file.
**Author:** preparer-memory. Branch p1-event-memory-truth. 2026-11-30.
**Basis:** vendored tree vendor/pact-plugin/pact-plugin (PACT 4.8.39), branch state 4a43159. "Observed" means a command or probe run this session; probes used throwaway state roots under /tmp.

## 0. TL;DR

- The vendored memory chain is a filesystem contract. Hooks read {config_dir}/tasks/{team}/{task_id}.json and append journal events to {config_dir}/pact-sessions/{slug}/{session_id}/session-journal.jsonl.
- Neither substrate exists for team tasks on this host: ~/.pact/tasks is absent, ~/.claude/tasks is empty, and no {task_id}.json exists for any task on the board (observed). Every task-state dependent hook therefore takes its fail-open branch.
- Across all six pact-harness session journals there are zero agent_handoff and zero session_consolidated events (audit totals below). G-01, G-02 and G-06 all reproduce.
- Four pact-memory rows exist for project pact-harness, all written 2026-11-29T23:31-23:33Z in the prior session cce4bc0d, after its wrap-up session_end at 23:25:17Z. They are wrap-up consolidation saves, not harvest output. The harvest ledger has 30 team sections and none for this project.
- New root cause found: harvest Step 0 reconstructs the session dir from the process config root, not from the context file's location. With CLAUDE_CONFIG_DIR unset (agent shells) it returns ~/.claude/pact-sessions/... while journals live under ~/.pact/pact-sessions/..., and session_journal.py read on that missing dir returns [] with exit 0 (observed). A harvest run in an agent shell is a silent no-op before the zero-event problem is even reached.

## 1. agent_handoff_emitter.py — exact input contract

Registered at hooks.json TaskCompleted (no matcher); pure journal writer, always exits 0 with {"suppressOutput": true}.

Emission invariant (module docstring lines 21-30): one event per distinct handoff content iff
(1a) stdin hook_event_name == "TaskCompleted", or (1b, fallback) the task file's status == "completed";
(2) metadata.handoff is a non-empty dict; and
(3) the O_EXCL marker for (team, task_id, occupant, content) does not yet exist.

| requirement | evidence | when unmet |
|---|---|---|
| stdin task_id, task_subject, teammate_name, hook_event_name | emitter:134-155, :210, :229 | missing id → reads "unknown" → {} → suppress; missing subject → sentinel preserved; no owner and no teammate_name → suppress |
| stdin session_id | emitter:120 → pact_context.init (shared/pact_context.py:314) | with CLAUDE_PROJECT_DIR absent, no context path is built; journal resolution later returns empty |
| env CLAUDE_PROJECT_DIR | pact_context.py:314-370 (context path = config/pact-sessions/slug/session-id) | context empty → suppress at the writability gate |
| env CLAUDE_CONFIG_DIR, else ~/.claude | shared/paths.py:21 (state-root SSOT) | a different root is a different task store/journal; no error |
| session context file {config}/pact-sessions/{slug}/{session_id}/pact-session-context.json | get_journal_path → session_journal.py:1726, :1793 | absent → get_journal_path() == "" → the writability gate at :423 exits silently |
| task file {config}/tasks/{resolved_team}/{task_id}.json | resolve_task_dir :180 (task_utils.py:527); read_task_json :186 (task_utils.py:639) | absent/malformed → {} → status gate at :235 suppresses |
| task fields owner, subject, status, metadata | :207-210, :290, :235, :376 | whitespace-only owner is treated as absent; stdin teammate_name is the fallback |
| metadata.handoff as a non-empty dict | :397-400 | absent, empty, or non-dict (str/list) → suppress WITHOUT claiming the marker |
| metadata.type in (blocker, algedonic) | :382 via shared/agent_handoff_marker.py SIGNAL_TASK_TYPES | agent_handoff suppressed (snapshot may still emit) |
| writable journal | :423 (#917 defer) | suppress; designed for unpersisted teammate contexts |

Emitted event (:487-497): {"v":1,"type":"agent_handoff","agent":<owner or teammate_name>,"task_id","task_subject","handoff":{...},"team":<resolved store dir name>,"ts"}. Journal schema (session_journal.py:96 table): agent_handoff needs agent/task_id/task_subject (str) and handoff (dict). "team" is omitted when empty and an event without it is old-format.

Marker path: {config}/teams/{resolved_team}/.agent_handoff_emitted/{task_id}-{occupant}-{content} (agent_handoff_marker.py:441). occupant = sha256(agent+subject)[:16], content = sha256(canonical handoff)[:8] (:85-104). A revised handoff re-emits; an identical rerun is suppressed.

Mixed-store guard (:304-334): when stdin names a LIVE task store that differs from the resolved store AND the record subject differs, both handoff and snapshot are withheld and a handoff_emit_suppressed event is journaled (:316-322).

### 1.1 Synthetic-stdin experiment (observed)

Each case ran the real hook with a fresh temp CLAUDE_CONFIG_DIR, a seeded tasks/exp-team/task-1.json, and frame {"hook_event_name":"TaskCompleted","task_id":"task-1","task_subject":"Experiment handoff","session_id":"exp-session-1","teammate_name":"alice"} unless noted.

| case | input | journal result |
|---|---|---|
| A | as above; metadata.handoff present; context file seeded | 1 agent_handoff (agent alice, team exp-team) |
| B | same minus hook_event_name; disk status completed | 1 agent_handoff (disk-status fallback works) |
| C | same as A; task file absent | nothing |
| D | metadata.type=blocker plus handoff | 1 task_metadata_snapshot, 0 agent_handoff |
| E | metadata={"variety":{...}}, no handoff | 1 task_metadata_snapshot, 0 agent_handoff |
| F | metadata.teachback_submit + variety | 1 task_metadata_snapshot, 0 agent_handoff |
| G | as A; no pact-session-context.json | nothing (writability gate) |

Conclusions: the stdin frame is the primary transition signal; emission requires BOTH the task file and the persisted session context; non-handoff metadata is carried by task_metadata_snapshot (task_metadata_snapshot.py:453-545), not agent_handoff; and the stdin team_name is not authoritative — the resolved store directory is.

## 2. Compaction hooks

**precompact_state_reminder.py** (PreCompact, :145-183). stdin: session_id (production also sends transcript_path); env: CLAUDE_PROJECT_DIR, CLAUDE_CONFIG_DIR. Calls pact_context.init(:173) then summarize_session_state (shared/session_state.py:749), which reads the journal (phase/feature/variety), task files ({config}/tasks/{team}/*.json → status counts, feature-subject fallback, metadata.variety; :616-700), and team config ({config}/teams/{team}/config.json members; :560-620). Emits {"custom_instructions": "..."} on stdout (:118-142); never blocks; exit 0 always. Degradation: with no context or task files it still emits, with "Current phase: unknown" and "Active agents: none found" (observed) — a bridge that synthesizes PreCompact without state gets a blank reminder, not an error. Bridge must supply: stdin session_id (+ transcript_path), env CLAUDE_CONFIG_DIR/CLAUDE_PROJECT_DIR. Nothing else is load-bearing.

**postcompact_archive.py** (PostCompact, :81-137). Only stdin field read: compact_summary (:92). Role: agent_type via is_lead (:119; pact_context.py:1889; lead spellings PACT:pact-orchestrator and pact-orchestrator). Destination: session_id (:120 → pact_context.py:258). Lead + identifiable session → compaction_owner.stage_summary writes {session_dir}/compact-summary.pending-<ns>.json (:124-125); unidentifiable session → root singleton compact-summary.txt (:122); non-lead or empty summary → no write, suppressOutput only. Always exit 0. Observed: lead frame staged compact-summary.pending-1796009234102793000.json; teammate frame (agent_type pact-architect) wrote nothing. Bridge must supply: compact.post event with stdin {compact_summary, session_id, agent_type, transcript_path} and env CLAUDE_PROJECT_DIR.

## 3. Vendored task-file contract

### 3.1 Hooks that read or write {config}/tasks/{team}/{task_id}.json

| consumer | reads | writes | when absent |
|---|---|---|---|
| agent_handoff_emitter.py:180-188, :207, :235, :376, :382 | owner, subject, status, metadata.handoff, metadata.type | marker dir only | no emit |
| task_lifecycle_gate.py:542, :645, :982-1053, :1148, :1355 | task + metadata.handoff / teachback_submit / variety / blocks | metadata.completion_disputed, gate_writeback, audit_summary_authored, lead_close_note (:500-560, :603-680) | read fails → advisories only; no lead-side handoff emit; no teachback_ack |
| task_claim_gate.py:341, :245 | owner, status, blockedBy (ids resolved against completed tasks) | whole-file atomic rewrite: status pending→in_progress + metadata.gate_writeback (:386-387) | no auto-heal, advisory remains |
| handoff_ordering_gate.py:191-215 | owner, subject, metadata.handoff | none | WARN suppressed (fail-open) |
| teammate_idle.py:156, :604/:622 | metadata.intentional_wait; owner/status via iter_team_task_jsons | background-state counts | no wait/stall logic |
| shared/turn_end_gate.py:411 (used by validate_handoff.py:267) | team task list to find the agent's in-progress task | none | background-work check degrades |
| shared/session_state.py:616-700, :749 | counts, feature id, variety, members | none | precompact reminder goes blank (§2) |
| shared/session_resume.py:1504 | metadata.type signal tasks | none | signal tasks missing from resume |
| shared/wait_target.py:102-155; pact_wait.py:146-223 | metadata.handoff, metadata.teachback_submit predicates | none | structural wait reports not-present |
| shared/dispatch_helpers.py:411; shared/background_work.py:1298-1370; session_end.py:832-834; dispatch_gate.py:573 | team task enumeration, TTL reaping, resolver diagnostic | none | gates/reaper degrade silently |

Read path details for the architect: read_task_json (task_utils.py:639-680) takes base_fallback=not team_name and resolves the team dir via resolve_task_dir (aligned name → persisted name → session-id dir; both-disagree fails closed; task_utils.py:470-548). A bridge writer needs no resolver: write to task_dir_for(team) / {task_id}.json with .tmp + os.replace; task_claim_gate.py:380-390 is the reference implementation.

### 3.2 Minimal canonical task file

Satisfies every reader above. The filename is the task id; no top-level id key is read.

    {
      "id": "task-5",
      "subject": "preparer-memory: P1 vendor contract and memory chain audit",
      "description": "Full mission text ...",
      "status": "completed",
      "owner": "preparer-memory",
      "blockedBy": ["task-4"],
      "blocks": [],
      "metadata": {
        "teachback_submit": {
          "understanding": "...",
          "most_likely_wrong": "...",
          "least_confident_item": "...",
          "first_action": "...",
          "variety_acknowledgment": {"rationale_articulates_this_dispatch": "concern", "concern": "..."}
        },
        "handoff": {
          "produced": "...", "decisions": "...", "reasoning_chain": "...",
          "uncertainty": "...", "integration": "...", "open_questions": "..."
        },
        "variety": {"novelty": 3, "scope": 4, "uncertainty": 3, "risk": 3, "total": 13},
        "intentional_wait": {
          "reason": "awaiting_lead_completion", "expected_resolver": "lead",
          "since": "2026-11-30T03:20:00Z", "covers_since": "2026-11-30T03:20:00Z"
        },
        "s2_boundaries": {"backend-coder": ["src/api/"]}
      }
    }

Signal-task variant: add "type": "blocker" (or "algedonic") beside the rest; agent_handoff is then suppressed while task_metadata_snapshot is still emitted. Notes: metadata keys are not validated on read; validation happens in the specific consumer (teachback_submit at completion in task_lifecycle_gate.py:1221, handoff.produced in shared/handoff_schema.py:53-162, metadata.type in agent_handoff_marker.py). blockedBy must hold blocker ids because task_claim_gate resolves them. s2_boundaries is protocol-level metadata read by no hook (grep: only commands/protocols mention it); it rides the snapshot and the harvest.

## 4. Harvest flow (pact-handoff-harvest skill)

- **Step 0** (:53-74): python3 {plugin_root}/hooks/shared/pact_harvest.py resolve-session-dir --context-file {config}/pact-sessions/{slug}/{sid}/pact-session-context.json → prints the dir; exit 2 = unresolvable, and any other failure means stop. Root resolution is reconstruct_session_dir → get_claude_config_dir() (pact_harvest.py:64-110; pact_context.py:1575-1616), i.e. process env, NOT the context file's own path.
- **Step 1 discovery** (:74-96): one whole-journal read via session_journal.py read --session-dir "$SESSION_DIR", which prints a JSON ARRAY; plus TaskList cross-reference; plus a REQUIRED task-file metadata census enumerating every agent-authored key (handoff, handoff_amendment, teachback_submit, audit_summary, audit_summary_authored, any non-listed key); plus team_realigned from-stores.
- **Step 3 selection** (:101-330): group agent_handoff events by task_id, partition by event.team via partition_destination, latest-ts selection with journal-order tie-break, then union with the task file; sibling metadata comes from task_metadata_snapshot events (:560-574); artifacts via pact_harvest.py resolve-artifacts (:574-610).
- **Step 7 save** (:647-655): python3 {plugin_root}/skills/pact-memory/scripts/cli.py save --stdin --no-sync < payload; keys context, goal, decisions, lessons_learned, entities. Every save carries --no-sync so Working Memory is untouched.
- **Step 7.5 propagation** (:657): run cli.py sync ONLY when the dispatch carries the exact sentence "Then propagate the store into the Working Memory block."; sync rebuilds the ## Working Memory block of the project CLAUDE.md from the store (newest three records).
- **Step 8 ledger** (:661-695): append-only Processed task IDs lines under the team's section of session_processed_tasks.md in the platform-given agent-memory dir (observed: ~/.claude/agent-memory/pact-secretary/session_processed_tasks.md, 30 team sections). Token = {id}#{content-key}; a realigned team's unit is {from}/{id}#{content-key}.
- **Incremental** (:731) runs the standard flow only for units whose tokens the ledger lacks; **Consolidation** (:749-788) re-sweeps, prunes and syncs only with the propagate sentence.
- **Store**: ~/.claude/pact-memory/memory.db is home-pinned (skills/pact-memory/scripts/config.py:97, :154-186, :189). Table memories: id, context, goal, active_tasks, lessons_learned, decisions, entities, project_id, session_id, created_at, updated_at, reasoning_chains, agreements_reached, disagreements_resolved. project_id is the folder name ("pact-harness").

## 5. Wrap-up flow (commands/wrap-up.md)

- Step 5 journal block (:155-184): wrap_up_record.py --session-dir writes session_end with source:"wrap-up", pr_state, pr_number, branch, head_owner, head_repo, pr_source; then a shell-clamped case on {consolidation_ran}: true → session_journal.py write --type session_consolidated --stdin {"pass":2,"task_count":N,"memories_saved":M} plus a verify-last read-back; false → intentional no-op; anything else → exit 1. {consolidation_ran} comes from the secretary's step-1 consolidation confirmation (:149-153).
- Step 6 branches on pr_state: A MERGED → send the propagate sentence FIRST, then worktree cleanup; B NONE → propagate FIRST, then cleanup; C OPEN/CLOSED → no cleanup, write session_paused, consolidation_completed true; D mismatch or review-sourced → report and take no branch (:190-240).
- Consumers: session_end.py:141 treats an existing session_consolidated as consolidated; pause.md and refresh.md also write the event in their modes (session_journal.py:578-600). Schema: required {} and optional pass/task_count/memories_saved (session_journal.py:384, :589).

## 6. Current-state audit (observed at 2026-11-30T03:29Z; the current session keeps writing)

### 6.1 Journals — all six pact-harness session dirs

    lifecycle_decision 61, session_start 16, session_end 15,
    cleanup_summary 14, dispatch_decision 8,
    agent_handoff 0, session_consolidated 0

cce4bc0d (prior session) ran wrap-up: its journal holds session_end {"source":"wrap-up","pr_state":"NONE","pr_source":"cwd"} at 2026-11-29T23:25:17Z with no session_consolidated following it — the true branch did not run, i.e. consolidation was not confirmed.

### 6.2 Task store

- Hook children get CLAUDE_CONFIG_DIR=state_root (python/src/pact_harness/runtime/env.py:61); agent shells were observed with CLAUDE_CONFIG_DIR unset.
- ~/.pact/tasks: absent. ~/.claude/tasks: empty. find over both roots for task-5.json: no result. The bridge mirrors teams (index.js:648; ~/.pact/teams/session-9e8b24c7/config.json and inboxes/ exist) but not tasks.

### 6.3 Memory store and Working Memory

- memories table: 3822 rows total. 4 rows with project_id="pact-harness", all session_id cce4bc0d, created 23:31:56Z–23:33:33Z (after the wrap-up session_end).
- .claude/CLAUDE.md's PACT_MEMORY block shows three of those rows with matching Memory IDs → the sync/Working Memory materialization works mechanically; provenance is wrap-up consolidation, not harvest.

### 6.4 Harvest ledger

session_processed_tasks.md exists with 30 team sections and none for any pact-harness team → no harvest has ever recorded a pact-harness unit.

### 6.5 Harvest root probe

    resolve-session-dir, CLAUDE_CONFIG_DIR unset
      -> /Users/mj/.claude/pact-sessions/pact-harness/9e8b24c7-...   (wrong root)  exit 0
    resolve-session-dir, CLAUDE_CONFIG_DIR=/Users/mj/.pact
      -> /Users/mj/.pact/pact-sessions/pact-harness/9e8b24c7-...     (correct)     exit 0
    session_journal.py read --session-dir /tmp/does-not-exist-xyz
      -> []                                                          exit 0  (masked empty)

The "missing session dir is a failed read" rule is prose-only; the CLI does not enforce it.

## 7. Broken links (HANDOFF → journal → harvest → pact-memory → Working Memory)

- **L1 HANDOFF → journal:** broken twice. (a) No DSH bridge emitter dispatches TaskCompleted: the name appears only in Python mappings (adapters/dsh.py:171-173, engine.py:263); the JS bridge never emits task.completed (grep). (b) Even a manual dispatch needs metadata.handoff in a task file, and no task file exists (experiment G shows the hook's own second precondition). Evidence: 0 agent_handoff events.
- **L2 journal → harvest:** Step 0 resolves the wrong root in an agent shell (L2a), and there is nothing to find anyway (L2b). The failed read is silent (6.5).
- **L3 harvest → pact-memory:** no harvest has ever run for this project (ledger).
- **L4 pact-memory → Working Memory:** the mechanism works (3 entries present with store IDs) but is not harvest-derived; blocked by L1-L3.
- **L5 wrap-up → session_consolidated:** 0 events. The prior wrap-up wrote session_end and took the false branch because consolidation was never confirmed — which L1-L3 guarantees.

## 8. Minimal implementation slices

**S1 — G-05, task mirror.** Write {state_root}/tasks/{team}/{task_id}.json from the shared task board on every mutation (create/update/completion): atomic .tmp + os.replace, preserving id/subject/description/status/owner/blockedBy/blocks and a metadata object (S2). Sink: adapters/dsh/lib/tools.js team_task_* handlers, following the team-mirror precedent at index.js:648. Test: JS adapter test creates and updates a task, asserts byte shape against §3.2; a Python test runs read_task_json plus agent_handoff_emitter against the written file.

**S2 — G-04, metadata surface.** Add a metadata write path that does not exist today: a dedicated PACT tool (e.g. pact_task_metadata) that merges metadata into the S1 mirror, rather than changing host team_task_* schemas (portability, and the host owns those tools). Keys: teachback_submit, handoff, variety, intentional_wait, metadata.type (signal), s2_boundaries. Test: run task_lifecycle_gate's completion checks, task_claim_gate and handoff_ordering_gate against a mirrored file and assert the rules see metadata; add a negative test proving a metadata-less task still degrades fail-open.

**S3 — G-01, TaskCompleted emit.** The bridge emits task.completed when team_task_update transitions a task to completed, maps it to the TaskCompleted manifest hook, and supplies stdin {hook_event_name, task_id, task_subject, teammate_name, session_id, team_name}, env CLAUDE_CONFIG_DIR/CLAUDE_PROJECT_DIR, and a persisted pact-session-context.json (session_init already writes the lead-session one; the emitter only reads it). Test: complete a task through the bridge in a temp state root; assert agent_handoff with the right agent/task/team plus task_metadata_snapshot.

**S4 — G-02/G-03, compaction and parity.** If DSH exposes a compaction lifecycle hook, emit compact.pre and compact.post with {session_id, transcript_path, compact_summary?}. Otherwise DO NOT synthesize: the parity test enumerates hooks.json events/matchers and requires each to be EMITTED or DECLARED-UNSUPPORTED with a user-visible warning. Test: parity test fails when a declared emitter disappears.

**S5 — G-06a, harvest root.** Make Step 0 root-correct: either export CLAUDE_CONFIG_DIR=state_root into agent process env (not only hook children), or derive the root from the context-file path (add --config-dir). Test: resolve-session-dir with CLAUDE_CONFIG_DIR unset must return a dir whose session-journal.jsonl exists for the context file; a missing dir read must be an error, not [].

**S6 — G-06b, wrap-up consolidation.** With S3 and S5, the secretary harvest can run and confirm, and the existing wrap-up block will emit session_consolidated {pass:2}. Test: throwaway session end-to-end — complete one teammate task, run harvest, run the wrap-up journal block, assert session_end {source:wrap-up} followed by session_consolidated {pass:2}.

## 9. Bridge gaps (for the roadmap register) and open questions

Gaps observed this session:

- send_message rejects the PACT literal lead address "team-lead" ("subagent team-lead is unavailable"); the addressable root name on this host is "lead". PACT prose and the harness address model disagree.
- team task tools expose no metadata field (G-04). The tool schema is the hard ceiling, so S2 needs a new tool or an off-board store.
- No task-file mirror (G-05): teams are mirrored, tasks are not.
- No TaskCompleted, PreCompact or PostCompact dispatch from the JS bridge (G-01/G-02).
- Agent process env lacks CLAUDE_CONFIG_DIR while hook children receive it (new; the §6.5 root mismatch).
- session_journal.py read returns [] with exit 0 for a missing session dir (new; the harvest's prose guard is the only protection).

Open questions for the architect:

1. Mirror-only metadata, or mirror plus host-store extension? Mirror-only satisfies every vendored reader and avoids host schema changes; the board remains the SSOT for operations, so the mirror must be write-through and never an independent edit surface.
2. Who persists pact-session-context.json for teammate frames? An in-process teammate completion that dispatches in a lead-shaped frame (as PostCompact does) can read the lead's context file; a separate-process teammate needs its own context file or the #917 writability gate suppresses the emit.
3. Mirror lifetime: the vendored reaper deletes tasks/{team} after 30 days (session_end.py:832-834) and the board may GC earlier; the harvest must run before session end, and the skill's orphan-recovery path covers the remainder.
4. If DSH has no compaction hook, declare it unsupported rather than inspecting transcripts: a synthesized PreCompact without state produces a blank reminder, and a synthesized PostCompact without compact_summary writes nothing.
