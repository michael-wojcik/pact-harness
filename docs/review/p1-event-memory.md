# Review — P1 event and memory truth (PR #5)

- Branch: `p1-event-memory-truth`
- Head: `67ff0dee510e95a7f9eb3530782a03f8d73bd5c5`
- Base: `origin/main` (`4a43159701507b0e985fb6c4f78941eed3c145f7`)
- Warm reviewers: `review-arch` (design coherence), `review-test` (test integrity), `review-backend` (implementation), `review-security` (security/trust boundaries)
- Cold reviewer: anonymous general-purpose subagent, diff-only, no task, no name

## Cold report — dispatch record

Dispatched as `agent-1`; its return is reproduced below with remediation-status annotations.

Placeholders the cold reviewer was dispatched with:

- `{worktree}` = `/Users/mj/Sites/pact-harness`
- `{base}` = `origin/main`
- `{head}` = `67ff0dee510e95a7f9eb3530782a03f8d73bd5c5`
- `{scratch_dir}` = `/tmp/p1-cold-scratch`
- `{operational_facts}` = tests: `python -m pytest python/tests -q`, `cd adapters/dsh && node --test test/`; acceptance lane: `bash tools/memory-lane.sh`; no lint gate configured; `pact doctor` shows tier + event coverage; `vendor/pact-plugin` is read-only.

<!-- cold reviewer's return below; status annotations added by the lead -->

## Warm findings

<!-- per-reviewer findings summarized after synthesis -->
## Cold report — agent-1, head 67ff0dee (reproduced, remediation status annotated)

### Cold review — diff `origin/main...67ff0dee` (worktree moved; all results are from a pristine clone at 67ff0dee)

## What the diff claims to do (from the diff alone)

- **Events**: emit `TaskCompleted` from DSH `session/event` `team/task` appends (root-session-only, the journal the harvest reads), and `PostCompact` by joining `compaction/summary` + `compaction/end`, with a lead-shaped `agent_type=pact-orchestrator` frame; declare `PreCompact` unsupported and drop the DSH adapter from T3 to T2.
- **Coverage**: `pact doctor`/tests compare the vendored 34-registration registry against a bridge declaration (`EMITTED_EVENTS`/`UNSUPPORTED_EVENTS`/`CANONICAL_TOOL_NAMES`) read over one `node` subprocess, with a mutation test.
- **Task mirror**: mirror every DSH board revision to `{state_root}/tasks/{team}/{id}.json` atomically (`0600`/`0700`), preserving bridge-owned `metadata` verbatim; register `pact_task_metadata` for teachback/handoff/variety/wait metadata; one `TaskCompleted` per completion; a handoff written after completion still dispatches once.
- **G-30**: export the state root as `CLAUDE_CONFIG_DIR` at bridge activation so agent shells and hook children agree on the state root.
- **Acceptance**: `tools/memory-lane.sh` (keyless, scripted model, 21 checks: HANDOFF → mirror → one journal row → harvest → pact-memory → Working Memory → `session_consolidated`), wired into `.github/workflows/memory-lane.yml`; version 0.2.0, docs/roadmap/changelog, "391 Python, 82 Node" tests.

## Findings

### Blocking

**B1 — The new CI acceptance lane cannot pass on a clean runner.** `tools/memory-lane.sh:123` ran `find "$HOME/.pact/pact-sessions" …` inside `live_state_hash()` under `set -euo pipefail` (`:26`). On any machine where `~/.pact/pact-sessions` does not exist (a fresh GitHub runner), `find` exits 1, the pipeline's status is 1, and the assignment at `:150` (`PRE_LIVE="$(live_state_hash)"`) aborted the script under `set -e` — before the profile install and before any check ran. Reproduced: `HOME=/tmp/…/fakehome bash tools/memory-lane.sh` → rc=1, output stops after the workdir line, zero checks. **Status: fixed at 0b8ac1f (portable hashlib snapshot) and further hardened in task-27 (structural identity + loud pre-flight).**

### Suggestions

**S1 — The Python tests exercise replicas of the production writers, not the writers.** `python/tests/test_task_mirror_emit.py:56-75` hand-wrote the "canonical" task JSON, duplicating `adapters/dsh/lib/tasks.js:114` (`canonicalTask`); a writer change (owner->ownerName, metadata dropped, team-dir derivation changed) would leave the test green while the vendored emitter saw a different file. `python/tests/test_event_coverage.py:39-87` carried frozen copies of `EMITTED_EVENTS`/`CANONICAL_TOOL_NAMES` for checks 1-6, which is the third copy `coverage.py:15` says is deliberately avoided. **Status: remediation dispatched (task-33: generate the fixture with the real writer; keep the real-declaration integration test as the drift guard).**

**S2 — The only test that binds the declaration to bridge code is not in PR CI.** `release.yml:66` ran the node suite only on tag pushes; `contract.yml:57` ran pytest only. **Status: fixed (contract.yml now runs `node --test adapters/dsh/test/`), and the new lane adds an e2e PR check.**

**S3 — Every mirrored task claims `blocks: []`, which disables the vendored variety-band check.** `lib/tasks.js:124` wrote `blocks: list(source?.blocks)`; the DSH snapshot has `blockedBy` but no `blocks`, so `task_lifecycle_gate.py:1396` can never find Task B and the required band resolves to `"unresolvable"` (`:2752`) — `reasoning_reconstruction` is never required at variety ≥ 11. **Status: remediation dispatched (task-32: invert `blockedBy` across the mirrored team when writing `blocks`).**

**S4 — Metadata written through the new channel is invisible to the write-time metadata gates.** `pact_task_metadata` was not canonicalised as `TaskUpdate` and its tool input carried no `metadata`, so the PostToolUse `task_lifecycle_gate` never ran for a metadata write. **Status: remediation dispatched (task-32: canonicalise to `TaskUpdate`, pass `metadata` through, test the canonical event).**

### Nitpicks

- **N1** — the lane's isolation header claimed it "refuses to run" with inherited env vars while the code overrides and proceeds. **Fixed in task-27.**
- **N2** — `tools/memory_lane_provider.py:20-22` documented a `--context-file PATH` option that `parse_args` (`:65-71`) did not implement. **Remediation dispatched (task-34).**
- **N3** — the lane advertises `PACT_PYTHON` (`tools/memory-lane.sh:23,29`) but the scripted bash leg hard-coded `python3` (`tools/memory_lane_provider.py:190`). **Remediation dispatched (task-34).**
- **N4** — the `dshHook` column was never verified: `event_coverage.test.js:242-251` only asserted that *some* listener exists for each declared hook prefix, so a wrong `dshHook` string passed. **Remediation dispatched (task-32).**
- **N5** — `conformance/coverage.py:408` counted `MATCHER_GAP` rows as reachable, so the summary line could print 34/34 while a matcher gap failed the command. **Partly fixed by AR-S2 (reachable = EMITTED only); pinned with a test in task-33.**

## Merge-block sentence

I would block the merge on **B1**: the new `memory-lane` workflow is red on every clean runner, so the acceptance evidence this diff introduces never runs in CI; with B1 fixed I would not block on anything else (S1–S4 are fix-before-merge/deferred-documentation issues, not merge blockers).

## Open questions

- Does the memory-lane pass on GitHub's `ubuntu-latest` with the npm-installed DSH 0.2.2-rc.5 once the `find` guard exists? (Later CI runs answered the install leg: npm skipped DSH's native install scripts; fixed with `--allow-scripts` in task-30.)
- Does DSH replay `session/event` for historical events on session resume? If so, the listener re-dispatches `TaskCompleted`/`PostCompact` on resume; the mirror ledger and the vendor's content marker make this mostly harmless, unverified from the diff.
- Is the write-time metadata-gate bypass (S4) intentional? No doc stated it; remediation maps the tool to `TaskUpdate`.
- Is `blocks: []` (S3) deliberately deferred to the roadmap's open G-32 dependency gap? The mirror docstring claimed to match "the shape every vendored reader understands"; remediation derives `blocks`.

## Coverage boundary and receipts

**Worktree movement.** At session start `git rev-parse HEAD` printed 67ff0dee with a clean status; while working, another actor moved the worktree to 0b8ac1f and then added uncommitted edits plus an untracked `adapters/dsh/test/tasks.test.js`. The reviewer made no writes. Because the worktree was no longer the 67ff0dee tree, every reported test command was re-run in `/tmp/p1-cold-scratch/clone-67ff0`, a clone of the worktree's local repository at 67ff0dee with its remote removed and the vendored submodule wired from the worktree's local module store (submodule HEAD `2b3c6688`, clean). Before/after status was empty for every reported run.

**Test commands run in the clone:** `node --test test/` → 82 pass; `PYTHONPATH=<clone>/python/src python -m pytest python/tests -q` → 391 passed, 1 skipped (environmental); `pact doctor --adapter dsh` → T2, 34/34 reachable, 2 warnings; `bash tools/memory-lane.sh` → 21/21 rc=0 with live HOME, rc=1 zero checks with empty HOME (B1), 21/21 with a clean HOME plus empty pre-created `~/.pact/pact-sessions`; `npm view @deepseek-ai/dsh@0.2.2-rc.5 version` → published.

**Paths read:** the diff hunks for all changed code/tests/workflows/config/docs except those listed below; plus `adapters/dsh/index.js` (full), `lib/events.js` (full), `lib/tasks.js`, `lib/tools.js`, `python/src/pact_harness/{paths.py, runtime/env.py, adapters/dsh.py, conformance/coverage.py, cli.py}`, vendored `hooks/hooks.json`, `hooks/agent_handoff_emitter.py` (full), `hooks/task_lifecycle_gate.py` (sections), `hooks/postcompact_archive.py` (head), and the installed DSH `app.asar` (read-only extraction: `session/event` signature, `team/task`/root-session append, compaction/SessionHeader/TeamTaskSnapshot types, team-service and `team_task_update` shapes).

**Not examined:** `docs/architecture/p1-event-memory.md` (avoided by path instruction); `docs/review/`; `docs/preparation/p1-platform-research.md`; `docs/preparation/p1-memory-research.md` except excerpts (§1 contract and §3.2 task shape); team task directory/handoffs/memory stores.

**Changed paths whose diff hunk was not read:** `docs/architecture/p1-event-memory.md` (avoided by path), `docs/preparation/p1-memory-research.md` (excerpts only), `docs/preparation/p1-platform-research.md` (research notes). All other changed paths' hunks were read.

**Commands not run, and why:** GitHub Actions themselves (cannot execute a runner; simulated the lane's clean-home behavior locally); a live DSH compaction (needs a model-driven compaction — the roadmap records this residual); `node --test` under Node 20/24 (local Node is 26.13.1); `tools/check-vendor-pin.sh`, `tools/run-upstream-tests.sh`, `pact doctor --require-tier T0` (the diff does not touch the vendor pin).
## Lead dispositions — cold findings (first round, head 67ff0dee)

Each line is the lead's disposition of one cold finding. Evidence is in the remediation commits 251b605 and 3efbe7d.

- B1 (lane cannot start on a clean runner): **resolved** — `tools/memory-lane.sh` now snapshots live state with a Python hashlib pass and fails loudly by name; the CI workflow installs DSH with `npm --allow-scripts=...` and uploads hidden artifacts. Runner verdict pending on head 3efbe7d.
- S1 (python tests exercise replicas of production writers): **resolved** — `python/tests/test_task_mirror_emit.py` generates its fixture by invoking node to call the production `tasks.canonicalTask`/`writeTaskFile`; a `MirrorFixtureError` fails loudly without node. The frozen declaration fixtures in `test_event_coverage.py` remain for unit checks behind a real-declaration integration test; judged adequate, recorded as a residual by design.
- S2 (node suite not a PR gate): **resolved** — `.github/workflows/contract.yml` runs `node --test adapters/dsh/test/`.
- S3 (mirror writes `blocks: []`): **resolved** — blocks are derived from the mirrored team graph at write time, Task A blocks Task B; maintained on rewrite and delete; tests added.
- S4 (metadata writes invisible to write-time gates): **resolved** — `pact_task_metadata` canonicalises as `TaskUpdate` and carries its metadata into the hook tool input; tested on pre- and post-execute.
- N1 (lane isolation header overclaim): **resolved** — the header states exactly what is checked, including what is not.
- N2 (provider docstring advertises a missing option): **resolved**.
- N3 (`PACT_PYTHON` not honoured): **resolved** — the interpreter is threaded to the vendored resolver.
- N4 (`dshHook` column unverified): **resolved** — the exact hook key and the `session/event` type each kind rides are asserted, and the fixture must actually observe the type.
- N5 (matcher-gap rows counted reachable): **resolved** — reachable counts EMITTED rows only; a MATCHER-GAP test pins it.

Coverage-note judgement: the cold report's unread `docs/architecture/p1-event-memory.md` is excluded by the cold prompt's own AVOID list (design narrative is the author's account), so the lead treats it as not review-relevant rather than as a blocker-report omission. `docs/preparation/**` is likewise research notes.
## Cold re-check — agent-1, delta 67ff0dee..3efbe7d (reproduced summary; the full return is in the session journal)

| Prior finding | Status | Evidence |
|---|---|---|
| B1 lane aborts on a fresh HOME | resolved | clean-HOME lane 21/21, hashlib snapshot + guarded call sites |
| S1 tests exercise replicas | resolved | mirror fixture generated by the production writer; writer path asserted against the vendored reader |
| S2 node suite not in PR CI | resolved | contract.yml runs `node --test adapters/dsh/test/`; 100 pass from the repo root |
| S3 mirror wrote `blocks: []` | resolved (data) | blocks derived from the mirrored dependency graph; refreshed on the next write of the blocking task |
| S4 metadata invisible to write-time gates | **NOT resolved in effect** | the tool is canonicalised and metadata carried, but the vendored gate reads camelCase `toolId`-style keys (`taskId`) and receives snake_case `task_id`, so it suppresses; probe: camel `taskId` fires the advisories, snake `task_id` does not |
| N1 lane header overclaim | resolved | |
| N2 phantom provider option | resolved | |
| N3 PACT_PYTHON not honoured | resolved | |
| N4 dshHook not verified | partially resolved | session-backed kinds now bind exactly; other 11 kinds still pass with a wrong-but-existing hook (mutation: agent.start -> subagent/end, 21/21 green) |
| N5 matcher-gap counted reachable | resolved | |

New issues from the re-check and their disposition:

- **S4 half-fix (task-tool vocabulary)** — verified correct by the lead's reading of `task_lifecycle_gate.py:2609` / `handoff_ordering_gate.py:180`. Disposition: recorded as roadmap **G-36** (translate DSH `task_id`/`action` to Claude's `taskId`/`status`/`owner` vocabulary and prove it by running the real vendored gate against a bridge-shaped event). Not fixed pre-merge because the cold lane reviewed product code at 3efbe7d and the merge will not carry unreviewed product-code edits.
- **N4 residual (wrong hook still passes for 11 kinds)** — recorded as roadmap **G-37** (drive each declared hook from its fixture and assert the declared kind follows).
- **Stale CHANGELOG counts** — fixed in de592c1 (397 Python, 100 Node).
- **Second-activation snapshot duplication** — added as an open question to docs/plans/g34-durability-leg.md.

Coverage boundary of the merged artifact: the cold lane reviewed product code at **3efbe7d**. The commits after it (`de592c1` and the final lane commit) touch `tools/` (the acceptance lane and its provider) and `docs/` only — no product code. The post-remediation lane delta was verified by the warm test-integrity reviewer and by the runner run itself; the vocabulary gap the re-check found is recorded as G-36 rather than claimed fixed.
## Runner verification (head 05fe3c5)

- `g06-memory-lane` run [46355035823](https://github.com/michael-wojcik/pact-harness/actions/runs/46355035823): **21/21, 0 failed, 0 not run**, all job steps success, artifact `memory-lane-46355035823` retained.
- In-child values parsed from the DSH tool result (no files written by the child): `LANE-BASH-PWD=<work>/scratch-repo`, `LANE-BASH-CLAUDE-CONFIG-DIR=<work>/state`, `LANE-BASH-RESOLVED=<work>/state/pact-sessions/scratch-repo/2a019fe7-...` — the resolved dir matches the lead session dir the lane harvests character for character.
- This closes the CI leg of G-06 and G-30 on Linux; the lane's pre-fix red runs (46351086257, 46351621963, 46353734959, 46354608296) are the recorded progression.

2026-12-12 note: the recorded directory-form command was valid on Node 20; Node 24 requires the explicit glob (node --test test/*.test.js), which also executed any non-test file under test/ — see PR #56.
