# P3 — state neutrality: decision brief and contract draft

Status: planning input written 2026-12-02 while the v0.3.0 release lane ran; no P3 code started. Uncommitted, new file.
Sources: docs/roadmap.md §7/§11 (lines 163-177, 216), docs/plan.md:35/249-258/426, docs/preparation/p1-memory-research.md:128, docs/architecture/p1-event-memory.md:96/172-190, docs/review/p1-event-memory.md:42, docs/platforms/dsh.md:118-146/327, and pact-memory 020e282522ff39d9ebb08af1a521195d + 3fad5ac1a9962bbd82f50e87a9eac56e.

## 1. State-contract table (draft)

One row per persisted path. "Owner" = who legitimately decides the location. Every row must end with a mechanism and current evidence.

| Path | Current location | Owner | Compat mechanism | Evidence it works today |
|---|---|---|---|---|
| sessions | {CLAUDE_CONFIG_DIR}/pact-sessions = ~/.pact | PACT_HOME via env redirect | bridge exports state root as CLAUDE_CONFIG_DIR | P1 lane 21/21; harvest resolves the lead dir (3fad5ac1 lesson g); dsh.md:142-146 |
| teams | {CLAUDE_CONFIG_DIR}/teams (+ roster mirror) | PACT_HOME via env redirect + mirror | Claude-shaped roster mirror for vendored readers | dsh.md:327; bootstrap marker regression test |
| tasks | {CLAUDE_CONFIG_DIR}/tasks/{team}/{id}.json | PACT_HOME via env redirect + mirror | bridge writes the vendor task-file contract | dsh.md:118-126; test_task_mirror_emit + test_task_gate_vocabulary; G-05/G-36 proofs |
| team state | same as teams row (config + inbox witnesses) | PACT_HOME | mirror | dsh.md:327-332 |
| memory DB | ~/.claude/pact-memory/memory.db (home-pinned) | VENDOR-HARDCODED (pact-memory config) | none yet — HOME sandbox or compat symlink (G-12) | observed: cli.py status db_path=~/.claude/pact-memory/memory.db, 103,682,048 B; research doc line 128 |
| project memory | <repo>/.claude/CLAUDE.md (vendor writes) | VENDOR-HARDCODED file name | none yet — scratch-cwd isolation today, mirror or sandbox in P3 | p1-event-memory.md:179 (lane uses /tmp/p1-proof-repo) |
| agent memory | ~/.claude/agent-memory/{agent}/ (observed) | vendor-hardcoded, P4 scope | none yet | p1-memory-research.md:126 (ledger path) |
| logs/caches | PACT_HOME/logs, PACT_HOME/cache | PACT_HOME | none needed | plan.md:253 state-root policy |
| backlog | ~/.claude/pact-backlog (home-pinned by design) | VENDOR-HARDCODED, declared quirk | none — declared compat | plan.md:256; this session's banner shows the resolution failure |
| compat root | PACT_HOME/claude-compat | PACT_HOME | HOME/CLAUDE_CONFIG_DIR point here when sandboxing | planned (roadmap §7); not yet built |

Rules to ratify with the table (roadmap:177): one owner per path; every vendor-hardcoded path lists its override; CI runs with a sandboxed HOME and fails a write outside PACT_HOME except declared compat; migration takes a backup and documents rollback.

## 2. Claude-compat boundary definition

Declared compat = paths the unmodified vendored plugin still resolves under the user's home, allowed only because the plugin hardcodes them. Until each is migrated or sandboxed, exactly these may be written outside PACT_HOME:

1. ~/.claude/pact-memory/memory.db (and its -wal/-shm) — the store the pact-memory CLI resolves; declared compat until G-12 lands.
2. <project>/.claude/CLAUDE.md — the project-memory file the vendored hooks rewrite; declared compat until the mirror/sandbox lands.
3. ~/.claude/pact-backlog — deliberately home-pinned by get_backlog_dir(); declared compat (D3).
4. ~/.claude/agent-memory/ — the platform-given agent-memory/ledger root; P4 provisions it.

The sandbox must cover: (a) hook children and agent shells run with HOME and CLAUDE_CONFIG_DIR pointing under PACT_HOME/claude-compat; (b) the state-contract test fails on any write outside PACT_HOME that is not on the declared list — the list is explicit, not "anything under ~/.claude"; (c) nothing may create a new compat write implicitly; adding a path is a docs change reviewed with the table.

## 3. Decisions to ratify

### D1 — Memory location: plan.md:35 vs roadmap §7/G-12
plan.md:35 says memory stays where upstream pins it; roadmap §7/G-12 says migrate the legacy store to PACT_HOME/memory/memory.db.
- **A. Roadmap governs** — canonical PACT_HOME/memory/memory.db; amend plan.md:35 accordingly.
- **B. Plan governs** — no migration; amend roadmap §7/G-12 to "declared compat + HOME sandbox only" and drop G-12's migration clause.
- **C. Hybrid (recommended)** — keep the pinned path as the CLI's resolution point, make it a compat symlink to PACT_HOME/memory/memory.db, move the data file behind it. Accepts A's canonical ownership while preserving B's zero-vendor-edit property; matches roadmap 11.1 "symlink + sandbox tests first, upstream issue second".
Proposed amendment sentence for plan.md:35: "Memory stays at its upstream-pinned path; P3 makes that path a declared compat symlink into PACT_HOME and moves the data file behind it. The MemoryBackend seam and the CLI's path resolution are unchanged. PACT_TEST_MEMORY_DIR remains test-only (D2)."

### D2 — PACT_TEST_MEMORY_DIR reading for tests
plan.md:35 says it "is never repurposed"; P1's acceptance lane used it as a throwaway DB override (p1-event-memory.md:179,190).
- **A. Test-only override, throwaway lanes only (recommended)** — "never repurposed" means it is never a production relocation channel; a throwaway HOME/PACT_HOME lane may set it. Add a guard: refuse when the resolved PACT_HOME is not a temp root.
- **B. Forbid entirely** — isolate the DB via HOME sandbox only; simplest doctrine, but reworks the running P1 lane and loses its cheap DB isolation.
- **C. Promote to a supported override** — contradicts plan.md:35 and changes product behavior; needs its own reviewed change.
Recommendation: A, with the guard and one sentence in the lane's header stating the throwaway constraint.

### D3 — get_backlog_dir home-pinned quirk
Only documented at plan.md:256; no memory row records it; the session banner shows the resolution failure for this checkout.
- **A. Declared compat (recommended)** — keep ~/.claude/pact-backlog home-pinned, list it in the table's declared-compat set, and allow that path explicitly in the sandbox test's audit.
- **B. Sandbox it** — point HOME into the compat root; the backlog then lands in the sandbox and /PACT:next writes become invisible to real sessions. Rejected.
- **C. Upstream ask** — request a configurable backlog dir; keep A until it lands, and never block P3 on it.
Recommendation: A, plus C as a non-blocking upstream item.

## 4. G-12 migration design (legacy memory DB)

Facts. The DB is ~100MB (observed 103,682,048 bytes), home-pinned, and shared across projects; `pact migrate-state --to DIR` moves a *state root* (plan.md:426; progress.md:15 "refuses a partial move") and the DB is outside every state root, so **migrate-state alone cannot move the home-pinned DB**. SQLite WAL sidecars and the in-file embedding tables must be handled.

Design (copy, verify, symlink, rollback):
1. Pre-flight: no writers running; record size + sha256; check -wal/-shm absent or checkpointed; `PRAGMA integrity_check` and per-project row counts; back up to PACT_HOME/memory/backups/<ts>/ (sha256 recorded). A pre-existing ~83MB backup exists; do not rely on it.
2. Copy (not move) to PACT_HOME/memory/memory.db; re-run integrity_check + per-project counts and compare with the source. Never delete the source before the copy is verified.
3. Switch: write a temp symlink and rename it over ~/.claude/pact-memory/memory.db (atomic). Verify `cli.py status` still reports the pinned path, and search/get return the same rows.
4. Rollback: unlink the symlink, restore the backup in place, verify counts. Document the exact commands; keep the backup until a P3 witness run passes.
5. Prove: P1-style throwaway lane with sandboxed HOME writes one memory row; it lands in PACT_HOME/memory/memory.db and no fresh non-symlink DB reappears.
6. Record the limitation in README/plan next to migrate-state: state roots move; the home-pinned memory DB needs this migration.

## 5. Witness list P3 should close

- **W1** State-contract table committed (this brief finalized into docs + roadmap §7 rules).
- **W2** `pact paths`/doctor report the resolved state root and the declared-compat writes.
- **W3** HOME-sandboxed CI test: install + bootstrap + harvest with a throwaway HOME; fails on any write outside PACT_HOME except the four declared compat paths (memory DB until W5, project memory, backlog, agent-memory).
- **W4** That test is fresh-HOME-safe (B1 lesson: no assumption of existing $HOME subpaths; loud pre-flight failure by name — docs/review/p1-event-memory.md:42).
- **W5** Migration + rollback test on a copied 100MB-shaped DB: backup, integrity, per-project count parity, symlink switch, CLI resolution, rollback.
- **W6** migrate-state limitation proven: moving a state root leaves the DB intact and the compat symlink still resolves.
- **W7** Compat-root run: hooks and agent shells run with HOME/CLAUDE_CONFIG_DIR under PACT_HOME/claude-compat; a team/task/harvest flow passes.
- **W8** The backlog quirk is declared in the table and allowed explicitly in W3's audit.
- **W9** Docs closure: roadmap G-11/G-12 DONE with evidence lines; plan.md amendment (D1); CHANGELOG bullet.
- Carried in scope: **G-34** durability lever (docs/plans/g34-durability-leg.md), **G-35** mirror symlink/depth, **G-38** lane isolation.

## 6. Risks and open items

- 100MB shared DB: other projects' rows must survive; count parity per project_id, not just a total.
- Embeddings/vec tables and model dimension must survive the copy; verify after migration.
- WAL sidecars + symlinked DB file: checkpoint before switching; test a reader during a killed writer.
- Two locations for one subsystem today: session-tracking lives under ~/.pact/pact-memory while the DB is home-pinned (observed) — table should record both.
- No P3 preparation/architecture doc exists yet; this brief plus the architect's design is the input, and the table is the contract frozen before code.
## 7. Lead rulings (ratified 2026-12-02)

- **D1 → C (hybrid), ratified.** PACT_HOME/memory/memory.db is canonical; the upstream-pinned `~/.claude/pact-memory/memory.db` becomes a declared compat symlink to it. The plan.md:35 amendment uses the proposed sentence, and the roadmap's G-12 clause stays as written (migration). Zero vendor edits.
- **D2 → A, ratified.** `PACT_TEST_MEMORY_DIR` stays a test-only throwaway-lane override; the guard refusing it when the resolved PACT_HOME is not a temp root is required, plus the lane-header constraint sentence. It is never a production relocation channel.
- **D3 → A + C, ratified.** `~/.claude/pact-backlog` stays home-pinned and is listed in the declared-compat set (excluded from the sandbox audit); a configurable backlog dir is a non-blocking upstream ask.

Constraints carried into the P3 dispatch: the four declared compat writes are the ceiling (a new one needs a docs change); G-12 must proceed by copy → verify → atomic symlink switch with a documented rollback and a throwaway-lane proof before the source is touched; `migrate-state` cannot move the DB and must say so; G-34/G-35/G-38 are in scope; every witness W1–W9 must be linked in the roadmap at close.
