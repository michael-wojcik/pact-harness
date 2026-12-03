# P3 — state neutrality: implementation design (G-11, G-12)

Status: design **ACCEPTED by the lead 2026-12-02**; this is the implementation input for the P3 coders. Design only — no application code, tests or vendor edits are part of this document's change set.
Inputs: `docs/plans/p3-state-contract.md` (ratified D1=C, D2=A, D3=A+C), `docs/roadmap.md` §4 rows G-11/G-12/G-34/G-35/G-38 and §7, `docs/plan.md:35,249-258,426`, `docs/preparation/p1-memory-research.md` §4, `docs/architecture/p1-event-memory.md` §6-7, `docs/review/p1-event-memory.md` B1, `docs/platforms/dsh.md:112-146,327`.
Order: G-11 first (contract + sandbox), then G-12 (migration). D1-D3 are ratified and not reopened.

**Lead rulings on the open questions (2026-12-02, accepted with the design):**
- **Contract artifact:** `docs/state-contract.md` + `python/src/pact_harness/state_contract.py` + the doc/code parity test, as designed (§1.2).
- **D2 guard:** implement it harness-side — honor `PACT_TEST_MEMORY_DIR` only when the resolved state root is under a temp root, and prove it with a negative test; the vendored CLI stays unmodified and the lane documents the constraint (§4.3, §8.2).
- **Sandbox lane:** dedicated `tools/state-contract-lane.sh` + `.github/workflows/state-contract.yml`; do **not** overload `memory-lane` (§3.2).
- **G-34:** deferred to **P3b**, which is the immediate follow-up before P4; G-35 and G-38 remain in P3 (§6).
- **Contingency:** the single-alias rule with the D1=B fallback stands (§4.4, §8.2).

## 0. Exit contract — what this design makes provable

| W | Witness | Observable | Section |
|---|---|---|---|
| W1 | Contract table committed | `docs/state-contract.md` table == `state_contract.CONTRACT` (parity test) | §1 |
| W2 | `pact paths`/`doctor` report it | `compat_root` + the four resolved compat writes + contract rows | §1.3 |
| W3 | HOME-sandboxed CI test | no durable write outside PACT_HOME except the 4 declared classes; audit self-test fails an escape | §3.2 |
| W4 | Fresh-HOME-safe | every probed path guarded, failure names the path (B1 lesson) | §3.3 |
| W5 | Migration + rollback on a 100MB-shaped copy | backup, sha256, integrity, byte identity, symlink switch, CLI resolution, rollback | §4.2-4.5 |
| W6 | migrate-state re-pointing proven | moving a state root carries the canonical store and re-points the compat link; `pact memory status` resolves after the move and a vendored save succeeds | §4.5 |
| W7 | Compat-root run | hooks + agent shells under the sandbox HOME/CLAUDE_CONFIG_DIR; team/task flow passes and the harvest INPUT is proven (resolver agrees + the journal carries `agent_handoff`); the harvest SAVE is proven by the G-06 lane, which is not HOME-sandboxed | §3.2, §11 |
| W8 | Backlog quirk declared | `~/.claude/pact-backlog` in the table + allowlisted as a class | §1 |
| W9 | Docs closure | roadmap G-11/G-12 DONE with evidence, plan amendment, CHANGELOG | §5 |

## 1. The state contract — the committed artifact

One row per persisted path; exactly one owner. Owner vocabulary: **PACT_HOME** (canonical, harness-resolved), **VENDOR-HARDCODED** (the unmodified plugin resolves it; must be a declared compat class), **PROJECT** (the project's own directory), **HOST** (another tool's config root, overridable by its own variable).

| Path | Resolved under | Owner | Override / compat mechanism | Evidence |
|---|---|---|---|---|
| sessions | `PACT_HOME/pact-sessions/{slug}/{sid}/` | PACT_HOME | `CLAUDE_CONFIG_DIR=PACT_HOME` (bridge exports state root at activation) | `adapters/dsh/index.js:665-683`; `tools/memory-lane.sh` 23/23 (G-38); dsh.md:142-146 |
| journal + session context | same dir (`session-journal.jsonl`, `pact-session-context.json`) | PACT_HOME | same redirect | harvest Step 0 resolves it (`pact_harvest.py:64-110`) |
| teams + roster | `PACT_HOME/teams/{team}/` (+ `inboxes/<name>.json`) | PACT_HOME | redirect + Claude-shaped roster mirror | dsh.md:327-332; bootstrap-marker regression |
| tasks | `PACT_HOME/tasks/{team}/{id}.json` | PACT_HOME | redirect + write-through mirror | dsh.md:118-126; `test_task_mirror_emit`, `test_task_gate_vocabulary` |
| session tracking | `PACT_HOME/pact-memory/session-tracking/` | PACT_HOME | redirect (`track_files.py:50`, accessor B1) | vendor `config.py` docstring: tracks `CLAUDE_CONFIG_DIR` |
| memory DB data | `PACT_HOME/memory/memory.db` | PACT_HOME | compat symlink at the pinned path (G-12) | §4; W5 |
| memory DB pinned path | `~/.claude/pact-memory/memory.db` | VENDOR-HARDCODED | **compat #1**: symlink → canonical (D1=C) | vendor `config.py:154-186`; `pact memory status` reports this path |
| project memory | `<project>/.claude/CLAUDE.md` | PROJECT | **compat #2**: declared; lanes pin `CLAUDE_PROJECT_DIR` + scratch cwd | vendor `project_scope.py:1370-1410`; G-38 witness §3.4 |
| project memory (reserved) | `PACT_HOME/projects/<slug>/memory.md` | PACT_HOME | reserved for the P4 mirror; **not written in P3** | §3.4 decision |
| backlog | `~/.claude/pact-backlog` | VENDOR-HARDCODED | **compat #3**: home-pinned by design (D3), no override | vendor `paths.py:60-84`; `paths.resolve_backlog_dir` |
| agent memory / ledger | `~/.claude/agent-memory/{agent}/` | VENDOR-HARDCODED | **compat #4**: platform-given root; P4 provisions | p1-memory-research §4 step 8 |
| logs / caches | `PACT_HOME/logs`, `PACT_HOME/cache` | PACT_HOME | none needed | plan.md:253 |
| venv | `PACT_HOME/venv` | PACT_HOME | `pact install --venv` | `install/venv.py:51-54` |
| compat root | `PACT_HOME/claude-compat` | PACT_HOME | sandbox `HOME` redirect | §2.2-2.3 |
| DSH profile (host config) | `$DSH_HOME/profiles/{profile}` | HOST | `DSH_HOME` env | `install/dsh.py:123-128,338` |

**Rules.** (a) One owner per path; two owners is a table violation. (b) The four compat classes are the ceiling — a fifth write needs a docs change reviewed with the table (ratified constraint). (c) A vendor-hardcoded path without a compat class fails W3's audit. (d) The canonical root is PACT_HOME (default `~/.pact` or `PACT_HOME`).

**1.2 Where it is committed.** Human table: new `docs/state-contract.md` (the W1 artifact). Machine copy: new `python/src/pact_harness/state_contract.py` — frozen `CONTRACT: tuple[ContractRow, ...]`, `COMPAT_WRITES: tuple[str, ...] = ("memory-db", "project-memory", "backlog", "agent-memory")`, and `resolved_compat_writes(env, home) -> dict[str, Resolved]`. `python/tests/test_state_contract.py` parses the markdown table and fails when doc and code diverge, and resolves every row (a row whose resolver raises fails). This is the same declaration-plus-test pattern as `conformance/coverage.py`; the doc is not a second source, the test binds them.

**1.3 How doctor/paths report it.** Both gain the same payload keys: `compat_root`, `compat_writes: {id: {path, exists, kind}}`, `state_contract: [ContractRow]*, contract_artifact: "docs/state-contract.md"`. `pact doctor` prints a `state contract` block (rows by owner, then the four compat writes with symlink state) and owns six **errors**: `memory_compat_symlink_missing` (canonical exists while the pinned path is a regular file), `memory_compat_target_missing` (dangling pinned symlink), `memory_compat_target_outside_pact_home`, `memory_canonical_symlinked`, `memory_canonical_outside_pact_home`, and `test_memory_dir_outside_temp_root` (D2 guard, §4.3). `pact paths` prints the canonical root, compat root and the four writes; `--json` carries the payload. Today `_cmd_paths` reports only `state_root/memory_dir/backlog_dir` (`cli.py:132-162`); `doctor` reports `state_root/memory_dir/backlog_dir` (`cli.py:500-520`).

**1.4 Decision table.**

| # | Decision | Alternatives considered | Why |
|---|---|---|---|
| D-A | Contract committed as `docs/state-contract.md` + code table + parity test | roadmap §7 only; doc only; per-platform docs | one owner, drift caught by a test; doctor/paths read code, not prose |
| D-B | Project memory = declared compat #2 + scratch-cwd in lanes; reserved canonical path unwritten in P3 | mirror into `PACT_HOME/projects`; sandbox `CLAUDE_PROJECT_DIR` | mirror creates a second writer (G-33 class); sandbox breaks the user's Working Memory; lanes get isolation without product breakage |
| D-C | G-12 is a new `pact migrate-memory` command | extend `migrate-state`; operator docs only | different preconditions (quiescence, symlink switch, rollback); a product refusal before the switch is what W5 assumes |
| D-D | Verify = byte identity + vendored `check_integrity` on the staging copy; per-project counts in the lane via `sqlite3` | harness SQL; per-project counts in product code | byte identity is stronger than counts and needs no schema knowledge; no vendored project-list API exists |
| D-E | Seam: no `sqlite3` import, no path composition, no cache; declared isolated shim may call two vendored functions on the copy only | full harness SQL; operator-only verification | preserves the invariant while making the refusal testable; test enforces the no-import rule |
| D-F | G-38 in scope; G-35 in scope; G-34 deferred to P3b | all three in P3; all deferred | G-38/G-35 are small and touch P3's surfaces; G-34 needs a 3-run lane and a product question (adoption trigger) |
| D-G | Sandbox = test-only env redirect; production keeps HOME and only `CLAUDE_CONFIG_DIR=PACT_HOME` | sandbox HOME in production | redirecting the user's HOME in production would break dotfiles and other tools |

## 2. PACT_HOME resolution and the claude-compat boundary

**2.1 Precedence (unchanged, ratified).** `PACT_HOME` > (Claude adapter only) `CLAUDE_CONFIG_DIR` > `~/.claude` for `claude-code`, `~/.pact` otherwise — `paths.py:170-196`. Two independent resolvers stay independent: `resolve_memory_dir()` = `home/.claude/pact-memory` (`paths.py:199-206`) and `resolve_backlog_dir()` = `home/.claude/pact-backlog` (`paths.py:209-212`). **They are not changed**; D1=C makes the memory path a compat symlink, so the vendor CLI's resolution still names it unchanged (vendor `config.py:186`).

**2.2 Compat-root layout** (built by the sandbox, and by G-12 for the one memory path):

```text
PACT_HOME/
  pact-sessions/  teams/  tasks/         canonical (vendor via CLAUDE_CONFIG_DIR)
  memory/memory.db                       canonical store (D1=C)
  memory/backups/<UTC-stamp>/            migration backups + backup.json
  logs/  cache/  venv/                   harness-owned
  projects/<slug>/memory.md              reserved (P4)
  claude-compat/home/.claude/            sandbox HOME
      pact-memory/memory.db -> /…/PACT_HOME/memory/memory.db   # compat #1 (absolute; the product writes an absolute link)
      pact-backlog/                                      # compat #3
      agent-memory/                                      # compat #4
  dsh/                                   sandbox DSH_HOME (HOST row)
```

**2.3 Which processes are redirected.**

| Environment | HOME | CLAUDE_CONFIG_DIR | Notes |
|---|---|---|---|
| Production DSH | untouched | `= PACT_HOME` (bridge export at activation; existing different value preserved with a warn) | `index.js:665-683`; hook children get the worker env (`index.js:1437`, `lib/worker.js:69`); agent bash children inherit it (G-30 proof) |
| Production Claude Code | untouched | honored as today | adapter default is `~/.claude` |
| Sandbox (W2/W3, test-only) | `PACT_HOME/claude-compat/home` | `PACT_HOME` | whole lane process tree inherits; nothing about prod changes |

**Exact sandbox env** (the lane exports this; W3 asserts it): `PACT_HOME=$WORK/state`, `HOME=$PACT_HOME/claude-compat/home`, `CLAUDE_CONFIG_DIR=$PACT_HOME`, `DSH_HOME=$PACT_HOME/dsh`, `XDG_CACHE_HOME=$PACT_HOME/cache/xdg`, `XDG_CONFIG_HOME=$PACT_HOME/config/xdg`, `npm_config_cache=$PACT_HOME/cache/npm`, `CLAUDE_PROJECT_DIR=$WORK/project`, cwd `$WORK/project`, `PYTHONPATH=$ROOT/python/src`, and **`PACT_TEST_MEMORY_DIR` unset** (W3 exercises production memory resolution; the G-06 lane keeps its D2 override). `TMPDIR` stays the system default: the lane workdir must stay on `/tmp` because of the AF_UNIX path limit (`tools/memory-lane.sh:80-84`).

## 3. G-11 witnesses

**3.1 W2 — report it.** The `compat_writes` resolver resolves each class through the same code path the vendor uses (memory: vendor `get_memory_dir()` in an isolated interpreter, as `memory.py:120-146` already does; backlog: `resolve_backlog_dir`; project memory: `CLAUDE_PROJECT_DIR`/cwd; agent memory: `Path.home()`-relative). `pact paths --json` in the sandbox must report memory/backlog/agent-memory **inside** the compat root and the canonical state root equal to `PACT_HOME`.

**3.2 W3 — the HOME-sandboxed lane (new `tools/state-contract-lane.sh`, new `.github/workflows/state-contract.yml`, PR trigger, `ubuntu-latest`, 30 min).** Reuses `tools/memory_lane_provider.py`; phases: install (`pact install dsh --profile …`) → bootstrap/seed a session → one teammate stores a HANDOFF and completes → harvest INPUT (`pact_harvest` resolves the lead session dir under the sandbox and the journal carries an `agent_handoff` row) → assert. The harvest SAVE runs in the G-06 memory lane, which is not HOME-sandboxed (§11). **The audit** runs after each phase over an explicit allowlist:

- allowed **outside** PACT_HOME: `$WORK/project/.claude/CLAUDE.md` (compat #2) and `$WORK/artifacts/**` only;
- allowed **inside** PACT_HOME: the canonical subtrees in §1; under `claude-compat/home/.claude/` only the three home compat classes (memory, backlog, agent-memory); `dsh/`, `logs/`, `cache/`, `venv/`, `projects/`;
- anything else under PACT_HOME is **UNATTRIBUTED** → FAIL with the path and the nearest declared class; any path outside the two allowlists → **ESCAPE** → FAIL.

Observation method: enumerate `PACT_HOME` and `$WORK/project` after each phase (everything there was created by the run — the lane starts them empty), plus a pre/post snapshot of the **live** stores (structural snapshot of `~/.pact/pact-sessions` and `~/.pact/tasks`, sha256 of this repo's `CLAUDE.md`, size+mtime of the live memory DB and backlog). **The proof bites in two directions:** (1) `--selftest` builds synthetic trees containing an escape path, a plain unattributed write, and a symlinked team directory, and the auditor must FAIL each with its code — this runs first in CI, so a broken auditor cannot report green; (2) the live phase asserts "no escape observed". **Stated limit, honestly:** the audit observes durable state under the env-derived roots listed here, not every `/tmp` write or the DSH app bundle — the same exclusions the G-06 lane already declares (`tools/memory-lane.sh:26-38`). The base-dir inventory that justifies the coverage is §3.2.1.

**3.2.1 Base-dir inventory (from code, not assumption).** Vendored writers derive the state root from `get_claude_config_dir()` (`hooks/shared/paths.py:20-57`; 36 hook modules, incl. the SSOT) or a direct `$CLAUDE_CONFIG_DIR` read (`bootstrap_gate.py:267`, `merge_guard_common.py:204`, `symlinks.py:104,145`, `compaction_owner.py:120`, `constants.py:64`, `teammate_mode.py:151-154`, `failure_log.py:59`, `session_registry.py:79-89`, `wait_filler_gate.py:61,417`, `track_files.py:50`). Home-derived paths are exactly: memory DB (`config.py:186`), backlog (`paths.py:60-84`), agent-memory ledger (harvest), user-global `~/.claude/CLAUDE.md` (read-only; `project_scope.py:1390`), `~/.claude.json` (`teammate_mode.py:157`, host-owned), and one transient `/tmp/pact_embedding_attempted_*` marker (`memory_init.py:330,367`) — a system-temp file, **not state**; it is listed here so the audit is not surprised by it. Everything else is CWD/project-derived (project memory) or vendored-script arguments.

**3.3 W4 — fresh-HOME-safe.** The lane pre-creates nothing the vendor is expected to have; every probe goes through helpers that either confirm the path exists or fail with a message naming the absolute path and the phase (the B1 lesson: `find` under `set -euo pipefail` aborted the P1 lane before any check ran — `docs/review/p1-event-memory.md` B1). The implemented `--selftest` proves the auditor refuses a seeded escape, unattributed write and symlinked team component (four cases with the clean control); it does not assert helper failure text — that remains a unit-test concern, corrected here from the design's earlier claim. CI's fresh runner is the real fresh HOME.

**3.4 Project memory — decision and witness.** Options: **mirror** (copy the vendor's `<repo>/.claude/CLAUDE.md` into `PACT_HOME/projects/<slug>/memory.md`) creates a second writer for one file and a drift window (the G-33 class of defect); **sandbox** (`CLAUDE_PROJECT_DIR` into the sandbox) makes the user's Working Memory stop updating — it breaks the product; **scratch-cwd + declared compat** keeps the vendor's mechanism intact, keeps the file's owner the project, and confines the relocation to lanes. **Chosen: declared compat #2, with scratch-cwd in every lane and `CLAUDE_PROJECT_DIR` pinned explicitly (G-38).** `PACT_HOME/projects/<slug>/memory.md` stays reserved and unwritten in P3. Witness (G-38 leg, added to the existing G-06 lane): pre/post sha256 of this repository's `.claude/CLAUDE.md` (the contract's project-memory path, plus its `.lock` when present) is identical; `$SCRATCH/.claude/CLAUDE.md` is written; the Current Session block appears only there; the lane exports `CLAUDE_PROJECT_DIR` rather than inheriting cwd.

## 4. G-12 — legacy memory DB migration

**4.1 Why `migrate-state` cannot move it.** `pact migrate-state` moves the entries of one *state root* (`cli.py:1438-1478`; refuses partial moves). The DB lives at `home/.claude/pact-memory` — outside every state root — and `paths.py:199-206` deliberately does not derive it from the state root. So a new command is required; overloading `migrate-state` would make its "moves a state root" contract ambiguous and its refusals wrong.

**4.2 Procedure (copy → verify → switch; source never moved before verification).**
1. **Preflight (read-only).** Source = the backend's reported location + `memory.db` (`CliMemoryBackend.status()`; never composed) unless `--from` (tests/ops only). Refuse if missing; refuse if `-wal`/`-shm` exist (**clean close required**; the harness runs no SQL and deliberately does not checkpoint); record size, mtime, sha256; verify free space ≥ 2.2× size.
2. **Backup first.** `copy2` source → `<to>/backups/<UTC-stamp>/memory.db`, chmod 0600; verify sha256; write `backup.json` {sha256, size, source, at}. Never delete the source; the backup is the rollback artifact.
3. **Copy to staging.** `copy2` source → `<to>/.memory.db.partial`; re-sha256 **both** sides equal; re-stat source (size/mtime/sha unchanged) — any movement aborts before the switch.
4. **Verify the staging copy.** Isolated-interpreter shim: vendored `database.check_integrity(conn)` must be true (`database.py:1714`); `get_memory_count(conn)` total for a sanity figure (`database.py:1674`); then re-sha256 the staging **file** — it must still equal the source; staging sidecars must be gone after close. Per-project parity is proven by **byte identity**, not by query: the copy is byte-identical, so every `project_id` count is identical by construction.
5. **Switch atomically.** Check no `<to>/memory.db` exists → `os.rename` staging → `<to>/memory.db`; create a temp symlink (`<pinned>.tmp`) in the pinned directory pointing at the absolute canonical path; `os.replace(tmp, pinned)` (rename replaces the link, never the target). Verify `pact memory status --json` reports the pinned location and `exists=true`, and that `stat` of the pinned path is the canonical file (same device+inode).
6. **Report + rollback line.** Print the backup dir, the exact rollback command, and the limitation note.

**4.3 CLI surface.** `pact migrate-memory --to DIR [--from FILE] [--dry-run|--apply] [--json]`; `pact migrate-memory --rollback BACKUP_DIR [--apply] [--json]`. Default is `--dry-run` (prints the plan + preflight facts, writes nothing). **D2 temp-root predicate, precisely:** `is_temp_root(state_root)` compares realpaths and is true when the resolved state root lies inside `tempfile.gettempdir()` **or** inside `/tmp` — the lane deliberately uses `/tmp` because of the AF_UNIX path limit (`tools/memory-lane.sh:80-84`), while macOS `TMPDIR` is `/var/folders/…`; a predicate that accepts only one of the two breaks the lane. Refusal codes (stable, exit `EXIT_PROBLEM`): `SOURCE_MISSING`, `SOURCE_NOT_QUIESCENT` (`-wal/-shm`), `SOURCE_CHANGED`, `TARGET_EXISTS`, `TARGET_INSIDE_SOURCE`, `PACT_HOME_UNRESOLVED`, `SYMLINK_UNSUPPORTED`, `COPY_UNVERIFIED`, `COPY_SIDECARS_LEFT`, `BACKUP_UNVERIFIED`, `NOTHING_TO_ROLLBACK`, `TEST_MEMORY_DIR_OUTSIDE_TEMP_ROOT`. Rollback = verify backup sha256 → copy to `<pinned>.restore.tmp` → `os.replace` over the pinned path → verify sha256 + status; the canonical target file is left in place (operator decides whether to delete it; documented). Exact commands: `pact migrate-memory --to "$PACT_HOME/memory" --dry-run` (plan), `pact migrate-memory --to "$PACT_HOME/memory" --apply` (act), `pact migrate-memory --rollback "$PACT_HOME/memory/backups/2026-...Z" --apply` (undo). A failed step never switches: the staging file stays `.partial`, the backup stays, the pinned path is untouched.

**4.4 The seam ruling (settles the open leg).** Invariant unchanged: *the harness product never imports `sqlite3`, never composes the vendor store path, never caches rows* (today true — no `sqlite3` import under `python/src`). Access stays: (1) the vendored CLI; (2) `get_memory_dir()` in an isolated interpreter (`memory.py:120-146`); (3) **new, declared**: an `inspect` shim that runs the vendored `database` module in an isolated interpreter and calls only the vendored public functions `check_integrity` / `get_memory_count` — **and only against the staging copy**, never the live store. No harness-authored SQL, no schema knowledge. Rejected alternatives: harness-side `sqlite3` (breaks the invariant), operator-only verification (W5 needs a repeatable product refusal before the switch), and per-project enumeration via vendored APIs (no such surface exists: `database.py` exposes counts per project but no project list). Per-project parity therefore lives in the **lane test** using the `sqlite3` CLI — the same split the P1 acceptance plan already uses (`docs/architecture/p1-event-memory.md` §7 assertion 4).

**4.5 W5/W6 lane proof (new `tools/state-contract-lane.sh --migration` leg).** Hermetic 100MB-shaped DB: generate rows with vendored `database.create_memory` (large text fields; no embedding model needed) until the file exceeds 100MB; run the product command `--apply`; assert with the `sqlite3` CLI: `select project_id,count(*) from memories group by 1` identical source vs target, `PRAGMA integrity_check` = ok, pinned path is a symlink, `pact memory status --json` location is the pinned dir; then run one vendored `cli.py save` and assert the row lands in the target and no regular file reappears at the pinned path; then `--rollback` and assert the original bytes return (sha256), `pact memory status` still resolves the restored store, and the canonical target file is left in place. W6: after a migration, `pact migrate-state --from … --to …` carries the canonical store with its root and atomically re-points the compat link (temp link + rename), verifies `pact memory status` at the new root, and a vendored save lands in the moved store; a failed verification restores the previous link and fails `MIGRATE_STATE_LINK_FAILED`. The README/plan sentence says state roots move with their canonical store, and the home-pinned DB is moved by `pact migrate-memory` (never by `migrate-state` alone before the migration).

## 5. Docs edits (lead-owned, at close)

- **plan.md:35 — exact amendment (D1):** "Memory stays at its upstream-pinned path; P3 makes that path a declared compat symlink into PACT_HOME and moves the data file behind it. The MemoryBackend seam and the CLI's path resolution are unchanged. PACT_TEST_MEMORY_DIR remains test-only (D2)."
- **plan.md:426 / README next to `migrate-state`:** state roots move; the home-pinned memory DB needs `pact migrate-memory`.
- **roadmap §7 table:** memory row becomes canonical `PACT_HOME/memory/memory.db` + compat symlink; compat root row marked built; §7 rules cite `docs/state-contract.md`.
- **roadmap §4:** G-11/G-12 DONE with evidence lines (W-numbers); G-38 DONE with the lane check name; G-35 DONE if in P3; G-34 stays IN PROGRESS (P3b).
- **docs/platforms/dsh.md state section:** the contract pointer, the compat classes, and the production redirect (`CLAUDE_CONFIG_DIR=PACT_HOME`, HOME untouched).
- **CHANGELOG:** P3 bullet (state contract + sandbox lane + migration command + tier note unchanged).

## 6. G-34 / G-35 / G-38 — ordering

| Gap | Call | Why |
|---|---|---|
| G-38 lane isolation | **In P3 (test + lane only)** | The P3 sandbox lane is the natural owner; no product change; required for W3's "live store untouched" claim. |
| G-35 mirror path/depth | **In P3 (bridge, small)** | Security hardening with named acceptance probes; disjoint JS scope; blocks nothing else. |
| G-34 dispatch durability | **Deferred to P3b** | Its leg needs three DSH runs + a provider resume branch + a product question (does adoption fire `agent/created`?); it is P1 residual, independent of state neutrality, and would put a 3-run lane inside P3's already-large witness set. The brief listed it as "carried in scope"; the lead accepted the P3b deferral (2026-12-02) and P3b is the immediate follow-up before P4. |

- **G-38:** pin `CLAUDE_PROJECT_DIR=$SCRATCH` explicitly in `tools/memory-lane.sh`; add a check that this repo's `CLAUDE.md` sha256 is unchanged and that the Current Session block exists only in the scratch file; keep the neutral cwd. Witness = the existing lane's 21 checks + 2 new ones.
- **G-35:** in `adapters/dsh/lib/tasks.js`, `lstat` every path component under the team dir before `mkdir/chmod/write` and refuse a symlinked component (`MIRROR_SYMLINKED_COMPONENT`), and cap `metadata` nesting depth next to the existing byte cap (`MIRROR_METADATA_TOO_DEEP`). Negative tests in `adapters/dsh/test/tasks.test.js` reproduce the two P1 review probes (NEW-1/NEW-2) and must fail before the fix.
- **G-34 (P3b outline):** implement `docs/plans/g34-durability-leg.md` exactly as specified (three runs, flag-file worker failure, adoption recovery, replay suppression), including the open question about duplicate `task_metadata_snapshot`; no vendor edits; product findings filed, not papered over.

## 7. Work split — two coders, disjoint scopes

**Python coder (owns):** `python/src/pact_harness/state_contract.py` (new: `ContractRow`, `CONTRACT`, `COMPAT_WRITES`, `resolved_compat_writes`, `is_temp_root`); `python/src/pact_harness/memory.py` (extend: temp-root guard in `_run`/`status`; `inspect_copy(path) -> {integrity_ok, total_count}` via the isolated shim); `python/src/pact_harness/memory_migration.py` (new: `plan`, `apply`, `rollback`, refusal codes, sha256, atomic switch); `python/src/pact_harness/paths.py` (add `resolve_compat_root`, `is_temp_root`; existing resolvers untouched); `python/src/pact_harness/cli.py` (migrate-memory parser/handler; `paths`/`doctor`/memory-status payload + print); `python/tests/test_state_contract.py`, `test_memory_migration.py` (new), `test_memory.py`, `test_paths.py` (extend); `tools/state-contract-lane.sh` (new, with `--selftest`, `--state`, `--migration`); `tools/memory-lane.sh` (G-38 pin + checks); `.github/workflows/state-contract.yml` (new); `docs/state-contract.md` (new table). **No install change required** — `venv_root` is already PACT_HOME-based (`install/venv.py:51-54`) and `profile_dir` is DSH_HOME-based (`install/dsh.py:338`); the coder confirms this with a test and does not widen the diff.

**Bridge coder (owns):** `adapters/dsh/lib/tasks.js` (G-35: lstat components + depth cap), `adapters/dsh/test/tasks.test.js` (negative tests + regression). The bridge needs **no** state change: `exportHarvestRoot` already exports CLAUDE_CONFIG_DIR (`index.js:665-683`) and the worker passes `process.env` to hook children (`index.js:1437`). If the coder finds a gap, it reports before editing `index.js`.

**Interface contract between them: none new.** The mirrored task-file JSON shape and the `CLAUDE_CONFIG_DIR` redirect are unchanged; G-35 is internal to `tasks.js`. **Neither may touch:** `vendor/pact-plugin/`, `docs/roadmap.md`, `docs/plan.md`, `CHANGELOG.md`, `docs/platforms/dsh.md` (lead-owned), or each other's files.

**Ordering:** Phase A (parallel) — Python: `state_contract.py` + paths/doctor (W1/W2) and the lane skeleton + `--selftest`; Bridge: G-35 + tests. Phase B — Python: memory seam + `memory_migration.py` + CLI + migration leg (needs Phase A's module). Phase C — independent test-engineer verification (do not accept the coder's own lane run as the proof): fresh-HOME run twice, `--selftest` mutation battery, the 100MB lane, and a hand-run of the rollback. Phase D — reviews (architect, security, test-integrity).

## 8. Witness map, risks, rollback, unsupported

**8.1 Per-gap witness map.**

| Gap | Change | Witness(es) |
|---|---|---|
| G-11 | contract artifact, compat root, sandbox env, project-memory decision | W1-W4, W7, W8; `test_state_contract.py`; `state-contract` CI job (`--selftest` + live phase) |
| G-12 | `migrate-memory`, compat symlink, quiescence + rollback | W5, W6; `test_memory_migration.py`; `state-contract-lane.sh --migration` |
| G-38 | lane `CLAUDE_PROJECT_DIR` pin + two checks | `memory-lane` checks `project-memory-pinned`, `live-claude-md-unchanged` |
| G-35 | mirror lstat hardening + depth cap | `tasks.test.js` NEW-1/NEW-2 negative tests; full Node suite |
| G-33 (not touched) | mirrored two-writer window | unchanged; must not be claimed closed by P3 |

**8.2 Risks.**

| Risk | Mitigation |
|---|---|
| Two aliases open the store → split WAL sets | Single-alias rule: only the pinned path is used; nothing in harness opens the canonical path except the migration's staging copy; the symlink probe showed SQLite realpaths a symlinked DB (sidecars land beside the canonical file), and W5 asserts same-inode via `stat`. If a real two-alias failure appears, fall back to D1=B and escalate (ratified contingency). |
| Audit blind spots (a writer deriving a base dir from elsewhere) | §3.2.1 inventory + unattributed-write FAIL + `--selftest` escape/unattributed/symlink cases; the honest scope limit is stated, not papered over. |
| 100MB copy: disk, time, HMR | free-space refusal (2.2×), staging + backup under PACT_HOME (same filesystem), lane timeout 30 min, byte-identity check. |
| Crypto/byte mismatch from copy | sha256 source (pre/post) + staging (pre/post-integrity); refuse on any movement; never switch without equality. |
| Fresh HOME (B1) | guarded probes that name the path and the phase; the `--selftest` proves the auditor refuses seeded cases (it does not assert helper text — see §11); CI's fresh runner is the real fresh HOME. |
| D2 guard not intercepting a direct vendor CLI call | guard lives at the harness surfaces (memory backend, `pact memory`, doctor) + lane header; the vendor CLI remains unwrapped and that is documented (no vendor edits). |
| Doctor/doc drift | doc↔code parity test (W1). |
| Symlink unsupported (Windows) | refuse `SYMLINK_UNSUPPORTED`; DSH/Claude targets are macOS/Linux today. |
| Rollback leaves the canonical file | documented; rollback restores the pinned path and prints the canonical file path; operator decides. |

**Explicitly unsupported after P3:** project-memory relocation/mirror (reserved path, P4), agent-memory provisioning (P4), `PACT_TEST_MEMORY_DIR` enforcement inside the unmodified vendor CLI, Windows symlinks, and G-34's exactly-once claim (P3b). **Rollback for the whole P3:** `pact migrate-memory --rollback <backup>`; the sandbox could be removed with a single `rm -rf` of the throwaway `PACT_HOME`; no product rollback is needed because no vendor edit exists.

## 9. HANDOFF plan

`metadata.handoff` on the work task: `produced` (this doc; the ratified-decision reconciliation; W1-W9), `decisions` (contract artifact = docs table + code table + parity test; project memory = declared compat + scratch-cwd; G-12 = new command with dry-run default; verify = byte identity + shim integrity; per-project parity in the lane; G-34 deferred), `reasoning_chain` (brief → evidence → seam ruling → contingency), `uncertainty` (audit completeness; whether the lead accepts the G-34 deferral; whether DSH's real HOME works in CI without the app bundle), `integration` (Python vs bridge scopes; lead-owned docs), `open_questions` (both are resolved by the lead rulings at the top of this document; any new question raised during implementation goes to the lead). Do not commit.
## 10. Implementation deviations (ratified 2026-12-02)

The implementation and the security/test-integrity/cold/architecture review round surfaced facts the design missed; the lead ratified all of them:

1. **Contract is 19 rows, not 15.** The review round added the `PACT_HOME/config` (XDG config) row to the three audit-found rows below, so the committed table has 19 rows. The W3 audit found three additional persisted paths: agent definitions (`PACT_HOME/agents/` symlinks), the protocols link (`PACT_HOME/protocols/pact-plugin`), and the bridge activation + worker socket (`PACT_HOME/pact-harness/`: `dsh-activation.json` + the transient socket). They are rows in `docs/state-contract.md`, not a new compat class.
2. **Auditor semantics.** A symlink that resolves into the read-only checkout is an **asset link** (a reference, not durable state) and is allowed only at the install-created locations listed in §11 (`agents`, `protocols`, `dsh`, and the Claude-shaped protocols link); every other such link is an ESCAPE. A dangling symlink under the declared cache class is allowed; a symlinked `tasks`/`tasks/<team>` component remains refused (`SYMLINKED_TEAM`).
3. **Sandbox env additions.** `PNPM_HOME`, `npm_config_store_dir`, `npm_config_state_dir`, `XDG_STATE_HOME`, `XDG_DATA_HOME` and `HF_HOME` are pinned under `PACT_HOME/cache`; they live in the declared cache class, so no new compat write.
4. **Inspect shim specifics.** `mode=ro&immutable=1` (a plain `mode=ro` fails `PRAGMA integrity_check` on a WAL database) and the **vendored module's own** `database.sqlite3` connection (the vendored `except` clause catches that class, not stdlib pysqlite3); still only the two declared vendored functions, only on the staging copy.
5. **Project-memory lock file.** The vendor writer leaves `.claude/.CLAUDE.md.lock` beside compat #2; it is part of that compat class, documented, not a new persisted store.
6. **Refusal list is 21 codes** (the design's 12 plus `INSUFFICIENT_SPACE`, `SWITCH_UNVERIFIED`, `PINNED_STORE_DIFFERS`, `TARGET_SYMLINKED`, `BACKUP_WRITE_FAILED`, `STAGING_WRITE_FAILED`, `RESTORE_WRITE_FAILED`, `RESTORE_UNVERIFIED`, and the production-target gate `TARGET_OUTSIDE_STATE_ROOT`); `migrate-state` reports a CLI-level `MIGRATE_STATE_LINK_FAILED` for a failed compat-link re-point. The state-contract workflow timeout is 30 minutes for the migration leg's first-run headroom.

Committed artifacts: `docs/state-contract.md` (the 19-row contract), `python/src/pact_harness/state_contract.py`, `memory_migration.py`, `tools/state-contract-lane.sh`, `.github/workflows/state-contract.yml`.

## 11. Review-round resolutions (2026-12-02)

- **Quiescence vs a compat symlink (arch B1).** The migration now refuses when `-wal`/`-shm` exist on EITHER the pinned path OR its resolved canonical, and copies/verifies the resolved canonical; a live-WAL-writer regression proves the refusal.
- **`migrate-state` and the canonical store (arch B2).** When `migrate-state` moves a root that owns `memory/memory.db`, it atomically re-points the compat symlink to the moved canonical (temp link in the pinned dir + rename), verifies `pact memory status`, and restores the previous link and fails with `MIGRATE_STATE_LINK_FAILED` if the verification does not hold. W6 now asserts the moved store, the re-pointed link and a resolvable status — not that the store is untouched.
- **W7 narrowed.** The state lane proves the harvest INPUT under the sandbox (resolver agrees + the journal carries `agent_handoff`); the harvest SAVE is proven by the G-06 memory lane, which is not HOME-sandboxed. The design's W7 sentence is narrowed to match.
- **Asset links (security S1 amendment).** Allowed only in `PACT_HOME/agents`, `PACT_HOME/protocols`, `PACT_HOME/dsh` (the installed profile's adapter link) and `claude-compat/home/.claude/protocols` (the vendor's Claude-shaped link); a cache→checkout link still ESCAPEs. The auditor allowlist is bound to the contract in both directions by a test.
- **Other review fixes.** `--from` refuses a live pinned store (`PINNED_STORE_DIFFERS`); target/backups/staging symlinks refuse (`TARGET_SYMLINKED`, `BACKUP/STAGING/RESTORE_WRITE_FAILED`); `contract_problems` requires containment and a non-symlink canonical (doctor now owns 6 contract errors); the D2 guard consumes the resolved state root and is tested through `pact memory`; the per-phase lane completeness check (totals selftest 8, state 20, migration 21) fails an aborted leg; the migration leg audits itself; dry-run is read-only; the inspect URI is percent-encoded; the live journal/task digests are compared; the G-38 lock check precedes the absent-both branch; and a subprocess `sys.modules` check backs the no-product-`sqlite3` AST test.
### 8.3 Stated limits (from independent verification)

A hardlink inside an allowed subtree pointing at a victim file outside the sandbox is not detected by the auditor (the descriptor is not a symlink); exploiting it requires write access to `PACT_HOME`, i.e. the same trust domain the sandbox is protecting from itself, so it is accepted as a stated limit rather than papered over. The lane's live-project-memory check watches the contract path (`.claude/CLAUDE.md`), not a repo-root `CLAUDE.md`.