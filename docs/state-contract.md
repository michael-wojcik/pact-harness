# The state contract

Status: committed by P3 (G-11). The machine copy of this table is `python/src/pact_harness/state_contract.py`; `python/tests/test_state_contract.py` parses this document and fails when the two diverge. Every persisted path has exactly one owner, and the four declared compat writes are the ceiling: a fifth write into the user's home needs a docs change reviewed with this table.

Owner vocabulary: **PACT_HOME** (canonical, harness-resolved), **VENDOR-HARDCODED** (the unmodified plugin pins it; must be a declared compat class), **PROJECT** (the project's own directory), **HOST** (another tool's config root, overridable by its own variable).

## The contract

| Path | Resolved under | Owner | Mechanism | Evidence |
|---|---|---|---|---|
| sessions | `PACT_HOME/pact-sessions/{slug}/{sid}/` | PACT_HOME | `CLAUDE_CONFIG_DIR=PACT_HOME` (the bridge exports the state root at activation) | `adapters/dsh/index.js:665-683`; `tools/memory-lane.sh` 21/21; `docs/platforms/dsh.md:142-146` |
| journal + session context | same dir (`session-journal.jsonl`, `pact-session-context.json`) | PACT_HOME | same redirect | `pact_harvest.py:64-110` resolves the harvest root |
| teams + roster | `PACT_HOME/teams/{team}/` (+ `inboxes/<name>.json`) | PACT_HOME | redirect + Claude-shaped roster mirror | `docs/platforms/dsh.md:327-332`; bootstrap-marker regression |
| tasks | `PACT_HOME/tasks/{team}/{id}.json` | PACT_HOME | redirect + write-through mirror | `docs/platforms/dsh.md:118-126`; `test_task_mirror_emit`, `test_task_gate_vocabulary` |
| session tracking | `PACT_HOME/pact-memory/session-tracking/` | PACT_HOME | redirect (`track_files.py:50`, accessor B1) | vendor `config.py` docstring: the tracker reads `CLAUDE_CONFIG_DIR` |
| memory DB data | `PACT_HOME/memory/memory.db` | PACT_HOME | compat symlink at the pinned path (G-12) | P3 design section 4; W5 lane leg |
| memory DB pinned path | `~/.claude/pact-memory/memory.db` | VENDOR-HARDCODED | **compat #1**: symlink to the canonical store (D1=C) | vendor `config.py:154-186`; `pact memory status` reports this path |
| project memory | `<project>/.claude/CLAUDE.md` | PROJECT | **compat #2**: declared; lanes pin `CLAUDE_PROJECT_DIR` + scratch cwd | vendor `project_scope.py:1370-1410`; G-38 witness (design 3.4) |
| project memory (reserved) | `PACT_HOME/projects/<slug>/memory.md` | PACT_HOME | reserved for the P4 mirror; **not written in P3** | P3 design section 3.4 decision |
| backlog | `~/.claude/pact-backlog` | VENDOR-HARDCODED | **compat #3**: home-pinned by design (D3), no override | vendor `paths.py:60-84`; `paths.resolve_backlog_dir` |
| agent memory / ledger | `~/.claude/agent-memory/{agent}/` | VENDOR-HARDCODED | **compat #4**: platform-given root; P4 provisions | `docs/preparation/p1-memory-research.md` section 4 step 8 |
| logs / caches | `PACT_HOME/logs`, `PACT_HOME/cache` | PACT_HOME | none needed | `docs/plan.md:253` state-root policy |
| venv | `PACT_HOME/venv` | PACT_HOME | `pact install --venv` | `install/venv.py:51-54` |
| compat root | `PACT_HOME/claude-compat` | PACT_HOME | sandbox `HOME` redirect | P3 design sections 2.2-2.3; the `state-contract` lane |
| agent definitions | `PACT_HOME/agents/` (symlinks into the vendored plugin tree) | PACT_HOME | the bridge activation links the vendored agent files | state-contract lane audit (discovered by W3) |
| protocols link | `PACT_HOME/protocols/pact-plugin` (symlink to the plugin tree) | PACT_HOME | activation link; the target is read-only assets | state-contract lane audit (discovered by W3) |
| bridge activation + worker socket | `PACT_HOME/pact-harness/` (`dsh-activation.json`, worker socket) | PACT_HOME | written by the bridge at activation; the socket is transient | `cli.py` doctor reads dsh-activation.json; state-contract lane audit |
| DSH profile (host config) | `$DSH_HOME/profiles/{profile}` | HOST | `DSH_HOME` env | `install/dsh.py:123-128,338` |

## Rules

(a) One owner per path; two owners is a table violation.
(b) The four compat classes are the ceiling; a fifth write needs a docs change reviewed with this table.
(c) A vendor-hardcoded path without a compat class fails the state-contract lane's audit.
(d) The canonical root is PACT_HOME (default `~/.pact`, or `PACT_HOME`).
(e) A symlink that resolves into the read-only checkout (the plugin tree the bridge links in) is an asset link, not durable state; the lane allows one only where the bridge installs such links.
(f) A dangling symlink under the declared cache class is allowed (it writes nothing); a symlinked `teams` or `tasks` component is refused outright as `SYMLINKED_TEAM`.

## Where the contract is enforced

- `pact paths` and `pact doctor` report `compat_root`, the four resolved `compat_writes` and the contract rows (design 1.3).
- `pact doctor` owns two errors: `memory_compat_symlink_missing` (the canonical store exists but the pinned path is not a symlink to it) and `test_memory_dir_outside_temp_root` (D2: `PACT_TEST_MEMORY_DIR` set while the resolved state root is not a temp root).
- The HOME-sandboxed lane (`tools/state-contract-lane.sh`) fails an ESCAPE or an UNATTRIBUTED durable write; `--selftest` proves the auditor bites before the live phase runs.
- `tools/memory-lane.sh` pins `CLAUDE_PROJECT_DIR` and asserts this repository's `CLAUDE.md` is unchanged (G-38).
- `pact migrate-memory` (G-12) creates compat #1: the pinned memory path becomes a symlink to the canonical store, with backup and rollback.

## Audit rules the lane applies

- Allowed outside PACT_HOME: the project memory file (compat #2, including the writer's `.lock` beside it) and `$WORK/artifacts/**`.
- Allowed inside PACT_HOME: the canonical subtrees in the table; under `claude-compat/home/.claude/` only the three home compat classes.
- A symlink whose target is the read-only checkout (the plugin tree the bridge links in) is an asset link, not durable state; a dangling symlink under the declared cache class is allowed; a symlinked `teams`/`tasks` component is refused outright.
