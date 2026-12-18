# The state contract

Status: committed by P3 (G-11). The machine copy of this table is `python/src/pact_harness/state_contract.py`; `python/tests/test_state_contract.py` parses this document and fails when the two diverge. Every persisted path has exactly one owner, and the four declared compat writes are the ceiling: a fifth write into the user's home needs a docs change reviewed with this table.

Owner vocabulary: **PACT_HOME** (canonical, harness-resolved), **VENDOR-HARDCODED** (the unmodified plugin pins it; must be a declared compat class), **PROJECT** (the project's own directory), **HOST** (another tool's config root, overridable by its own variable).

## The contract

| Path | Resolved under | Owner | Mechanism | Evidence |
|---|---|---|---|---|
| sessions | `PACT_HOME/pact-sessions/{slug}/{sid}/` | PACT_HOME | `CLAUDE_CONFIG_DIR=PACT_HOME` (the bridge exports the state root at activation) | `adapters/dsh/index.js:665-683`; `tools/memory-lane.sh` 23/23 (G-38); `docs/platforms/dsh.md:142-146` |
| journal + session context | same dir (`session-journal.jsonl`, `pact-session-context.json`) | PACT_HOME | same redirect | `pact_harvest.py:64-110` resolves the harvest root |
| teams + roster | `PACT_HOME/teams/{team}/` (+ `inboxes/<name>.json`) | PACT_HOME | redirect + Claude-shaped roster mirror | `docs/platforms/dsh.md` roster section; `adapters/antigravity_bridge.py` (`ensure_team`, `record_team_member`); bootstrap-marker regression |
| tasks | `PACT_HOME/tasks/{team}/{id}.json` | PACT_HOME | redirect + write-through mirror | `docs/platforms/dsh.md:118-126`; `test_task_mirror_emit`, `test_task_gate_vocabulary` |
| session tracking | `PACT_HOME/pact-memory/session-tracking/` | PACT_HOME | redirect (`track_files.py:50`, accessor B1) | vendor `config.py` docstring: the tracker reads `CLAUDE_CONFIG_DIR` |
| filler + acceptance-wait state | `PACT_HOME/pact-filler-state/` | PACT_HOME | `CLAUDE_CONFIG_DIR=PACT_HOME` redirect; per-session counters and watcher locks | vendor `wait_filler_gate.py:61,129`; `acceptance_stall_gate.py:1504,1863`; `pact_wait.py:250`; `session_end.py:1367-1402` |
| memory DB data | `PACT_HOME/memory/memory.db` | PACT_HOME | compat symlink at the pinned path (G-12) | P3 design section 4; W5 lane leg |
| memory DB pinned path | `~/.claude/pact-memory/memory.db` | VENDOR-HARDCODED | **compat #1**: symlink to the canonical store (D1=C) | vendor `config.py:154-186`; `pact memory status` reports this path |
| project memory | `<project>/.claude/CLAUDE.md` | PROJECT | **compat #2**: declared; lanes pin `CLAUDE_PROJECT_DIR` + scratch cwd | vendor `claude_md_manager.py`; G-38 witness (design 3.4) |
| project memory (reserved) | `PACT_HOME/projects/<slug>/memory.md` | PACT_HOME | reserved for the P4 mirror; **not written in P3** | P3 design section 3.4 decision |
| backlog | `~/.claude/pact-backlog` | VENDOR-HARDCODED | **compat #3**: home-pinned by design (D3), no override | vendor `paths.py:60-84`; `paths.resolve_backlog_dir` |
| agent memory / ledger | `~/.claude/agent-memory/{agent}/` | VENDOR-HARDCODED | **compat #4**: platform-given root; P4 provisions | `docs/preparation/p1-memory-research.md` section 4 step 8 |
| logs / caches | `PACT_HOME/logs`, `PACT_HOME/cache` | PACT_HOME | none needed | `docs/plan.md:253` state-root policy |
| venv | `PACT_HOME/venv` | PACT_HOME | `pact install --venv` | `install/venv.py:51-54` |
| compat root | `PACT_HOME/claude-compat` | PACT_HOME | sandbox `HOME` redirect | P3 design sections 2.2-2.3; the `state-contract` lane |
| agent definitions | `PACT_HOME/agents/` (symlinks into the vendored plugin tree) | PACT_HOME | the unmodified session_init hook links them under the resolved config root (asset links) | state-contract lane audit (discovered by W3) |
| protocols link | `PACT_HOME/protocols/pact-plugin` (+ the Claude-shaped `claude-compat/home/.claude/protocols/pact-plugin`) — symlinks to the plugin tree | PACT_HOME | install links; the targets are read-only assets (asset links) | state-contract lane audit (discovered by W3) |
| bridge activation + worker socket | `PACT_HOME/pact-harness/` (`dsh-activation.json`, worker socket) | PACT_HOME | written by the bridge at activation; the socket is transient | `cli.py` doctor reads dsh-activation.json; state-contract lane audit |
| wake ledger | `PACT_HOME/pact-harness/wake-ledger-<team>.jsonl` | PACT_HOME | written by the bridge (append-only, best-effort) on send/consumption; per-team file; doctor surfaces unconfirmed/stale entries — visibility, not delivery proof | `pact doctor` `wake_ledger`; lifecycle lane `wake-ledger-dispatch-consumed` |
| Kimi PACT board | `PACT_HOME/kimi-code/board/projects/<project-hash>/` (`state.json`, `state.lock`, transient `.state.*.tmp`) | PACT_HOME | domain-separated SHA-256 of the canonical project dir; locked atomic writes through dir_fd/O_NOFOLLOW | `test_kimi_code_board.py` dual-project/stdio/symlink/mode/sentinel witnesses (M10) |
| Kimi canonical HANDOFF journal | `PACT_HOME/kimi-code/board/projects/<project-hash>/sessions/<safe-sid>-<12hex-sha256(sid)>/session-journal.jsonl` | PACT_HOME | state-lock-serialized canonical JSONL append through dir_fd/O_NOFOLLOW; event_id dedup recovers pending_journal after crashes | `test_kimi_code_board.py` vendored schema/harvest revision and crash/dedup recovery witnesses (M10) |
| xdg config root | `PACT_HOME/config/` (`XDG_CONFIG_HOME` in the sandbox) | PACT_HOME | the sandbox pins XDG_CONFIG_HOME/XDG_CACHE_HOME under PACT_HOME; production keeps the user's XDG roots | state-contract lane (design 2.3 env); S4 aligned the auditor allowance |
| DSH profile (host config) | `$DSH_HOME/profiles/{profile}` | HOST | `DSH_HOME` env; the profile's adapter link resolves into the checkout (asset link) | `install/dsh.py:123-128,338` |
| antigravity bridge state | `PACT_HOME/pact-harness/` (`antigravity-activation.json`, `antigravity-pending-<session>.jsonl`, `antigravity-shadow.jsonl`, `antigravity-roles.json`) | PACT_HOME | written by the Antigravity bridge (0600, symlinks refused); pending queue drained atomically on PreInvocation | `adapters/antigravity_bridge.py`; `cli.py` doctor reads `antigravity-activation.json` |
| Antigravity plugin (host config) | `$ANTIGRAVITY_CONFIG_DIR/plugins/pact` (default `~/.gemini/config/plugins/pact`; workspace `<project>/.agents/plugins/pact`) | HOST | `ANTIGRAVITY_CONFIG_DIR` env (or `--antigravity-home` / `--scope workspace`); skill symlinks resolve into the vendored tree | `install/antigravity.py` (`resolve_antigravity_home`, `resolve_plugin_target`) |

## Rules

(a) One owner per path; two owners is a table violation.
(b) The four compat classes are the ceiling; a fifth write needs a docs change reviewed with this table.
(c) A vendor-hardcoded path without a compat class fails the state-contract lane's audit.
(d) The canonical root is the adapter-resolved state root: `PACT_HOME` when set, otherwise the adapter default (`~/.pact` for DSH and Antigravity; `~/.claude` for Claude Code, or `CLAUDE_CONFIG_DIR`). `pact migrate-memory --to` defaults to `PACT_HOME/memory`; a production target outside the resolved root is refused (`TARGET_OUTSIDE_STATE_ROOT`), while temp-root lanes stay allowed.
(e) A symlink resolving into the read-only checkout (the plugin tree the bridge links in) is an asset link, not durable state; the lane allows one only when its `PACT_HOME` top-level component is `agents`, `protocols` or `dsh`, or when it sits under `claude-compat/home/.claude/protocols/`. A checkout-targeting symlink anywhere else is an ESCAPE.
(f) A dangling symlink under the declared cache class is allowed (it writes nothing); a symlinked `teams` or `tasks` component is refused outright as `SYMLINKED_TEAM`.
(g) The canonical memory path must not be a symlink and must resolve inside PACT_HOME, and the pinned compat target must resolve inside PACT_HOME (S2).
(h) Kimi board journals are explicit-path harvest inputs isolated by canonical project and session hashes; they do not use basename-based `pact-sessions` reconstruction. Their canonical events remain queued in the board's `state.json.pending_journal` until append and crash-dedup recovery complete.

## Where the contract is enforced

- `pact paths` and `pact doctor` report `compat_root`, the four resolved `compat_writes` and the contract rows (design 1.3).
- `pact doctor` owns six contract errors: `memory_compat_symlink_missing`, `memory_canonical_symlinked` (the memory directory or store is a symlink), `memory_canonical_outside_pact_home`, `memory_compat_target_outside_pact_home` (the pinned link escapes PACT_HOME), `memory_compat_target_missing` (the pinned link dangles because the canonical store is gone), and `test_memory_dir_outside_temp_root` (D2: `PACT_TEST_MEMORY_DIR` set while the resolved state root is not a temp root).
- The HOME-sandboxed lane (`tools/state-contract-lane.sh`) fails an ESCAPE or an UNATTRIBUTED durable write, observes the checkout with `git status --porcelain` (under the real HOME) before/after, compares the recorded live journal/task digests, and runs the same audit on the migration leg; `--selftest` proves the auditor bites and each leg asserts its expected check count.
- `tools/memory-lane.sh` pins `CLAUDE_PROJECT_DIR` and asserts the live project memory (`<project>/.claude/CLAUDE.md` and its `.lock`) is unchanged (G-38). `PACT_TEST_MEMORY_DIR` is test-only and honoured only with a throwaway PACT_HOME under a temp root (D2).
- `pact migrate-memory` (G-12) creates compat #1: the pinned memory path becomes a symlink to the canonical store, with backup and rollback. `--from` is fixture/ops-only and refuses (`PINNED_STORE_DIFFERS`) when the live pinned store differs from the source; pre-planted symlinks in the target are refused (`TARGET_SYMLINKED`) before any write; a production `--to` outside the resolved state root is refused (`TARGET_OUTSIDE_STATE_ROOT`); write-phase OSErrors become stable codes (`BACKUP_WRITE_FAILED`, `STAGING_WRITE_FAILED`, `RESTORE_WRITE_FAILED`). Rollback restores the original bytes and then verifies the backend still resolves the pinned path (`RESTORE_UNVERIFIED`). The stable refusal codes are 21: `SOURCE_MISSING`, `SOURCE_NOT_QUIESCENT`, `SOURCE_CHANGED`, `TARGET_EXISTS`, `TARGET_INSIDE_SOURCE`, `PACT_HOME_UNRESOLVED`, `SYMLINK_UNSUPPORTED`, `COPY_UNVERIFIED`, `COPY_SIDECARS_LEFT`, `BACKUP_UNVERIFIED`, `NOTHING_TO_ROLLBACK`, `TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT`, `INSUFFICIENT_SPACE`, `SWITCH_UNVERIFIED`, `PINNED_STORE_DIFFERS`, `TARGET_SYMLINKED`, `BACKUP_WRITE_FAILED`, `STAGING_WRITE_FAILED`, `RESTORE_WRITE_FAILED`, `RESTORE_UNVERIFIED`, `TARGET_OUTSIDE_STATE_ROOT`.
- `pact migrate-state` re-points a managed compat link when it moves the canonical store, then verifies `pact memory status` resolves at the new root; on failure it restores the previous link and fails with `MIGRATE_STATE_LINK_FAILED`. The lane's W6 asserts the actual move, the re-pointed link and a resolvable status.
- `pact migrate-memory --apply` checks quiescence beside BOTH the pinned path and the resolved canonical file (A-B1: SQLite writes `-wal`/`-shm` beside the target of a symlink), and copies the resolved canonical, never the link.

## Audit rules the lane applies

- Allowed outside PACT_HOME: the project memory file (compat #2, including the writer's `.lock` beside it) and the lane's `$WORK/artifacts/**` (not scanned; outside the observed roots).
- Allowed inside PACT_HOME, exactly the lane's allowlist: `pact-sessions`, `teams`, `tasks`, `memory`, `logs`, `cache`, `venv`, `projects`, `config`, `agents`, `pact-memory`, `pact-filler-state`, `protocols`, `dsh`, `pact-harness`, `kimi-code`; under `claude-compat/home/.claude/` only the three home compat classes.
- A symlink whose target is the read-only checkout is an asset link only in the declared install locations (`agents/`, `protocols/`, `dsh/`, and the Claude-shaped `claude-compat/home/.claude/protocols/`); a checkout-targeting symlink anywhere else is an ESCAPE. A dangling symlink under the declared cache class is allowed; a symlinked `teams`/`tasks` component is refused outright.
