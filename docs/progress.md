# Progress

See [roadmap.md](roadmap.md) for the living plan and gap register; this file records milestone history.

Updated as milestones land. This file is the handover point: a fresh session
reads this and [plan.md](plan.md) before touching code.

## Where we are

- **M0 — complete.** Contract v1, capability model, vendor pin, CLI, doctor, CI.
- **M1 — complete.** Bridged Claude Code mode is implemented and gated: the
  installer re-runs byte parity (48 cells, stdout and exit code) and refuses to
  install unless it holds, then copies the tree and rewrites all 34 commands to
  call the shim; uninstall refuses a directory it did not make. The planned CLI surface is closed: `pact hook`
  runs one registration against one frame with `--raw`, `pact migrate-state`
  moves a state root and refuses a partial move, and `pact install claude-code`
  reports native mode while refusing bridged mode with its reason. `doctor` now
  prints the hook-module inventory (28 modules, the 3 async ones), an
  applicability table derived from each adapter's capability set (claude-code and
  dsh: 28 run; mcp: 28 disable, each naming the event capability it lacks), and
  the last activation record. `tools/run-upstream-tests.sh`
  runs upstream's own suite unmodified against a local clone of the submodule (a
  plain copy fails tests that shell out to git) and the contract lane runs it on
  every pull request. Measured here: 21 of ~28,000 fail on macOS, 19 after
  installing upstream's pinned pytest, and all 19 are platform assumptions --
  invalid-UTF-8 filenames APFS refuses, /bin/true, and CI-only seams -- recorded
  with reasons in `tools/upstream-known-macos-gaps.txt`; with those deselected
  the affected files pass 627/627. The contract lane runs the suite on Ubuntu
  and Python 3.12, upstream's certified platform, with no deselects. See
  [docs/upstream-suite.md](upstream-suite.md). Registry, decoder, child environment, launcher, transport
  seam, concurrency, Claude Code adapter, and a real refusal proven end to end.
  The conformance suite exercises **all 34 registrations** across 24 corpus
  frames and asserts two things per registration: the adapter re-delivers the
  original frame unchanged, and the hook's output decodes with no problem, no
  fatal decode error, and a refusal whenever the hook exits 2. Judgement is
  covered by negative controls (refusal without a directive, decode problem,
  fatal error, bad exit, launch failure, timeout).
- **M2 — complete.** Warm transport, event engine, directive folding, the Python
  DSH adapter, the cordis bridge, install/uninstall, and a real DSH profile that
  composes and boots are done. A model-backed turn is proven: the
  model-bootstrap-ritual CI job drives a real model through bootstrap, the shared
  task board, the secretary spawn and the marker; the keyless orchestration lane
  proves the same sequence deterministically.
- **M3 — complete.** The playbook compiler extracts 13 personas, 13 commands
  (Telegram excluded), 21 skills, 22 protocols and 3 references, resolves every
  plugin-relative reference to an absolute path, and replaces Claude's
  `$ARGUMENTS` with the platform placeholder. The installer compiles it next to
  the profile and the bridge registers the orchestrator persona as a system
  prompt section at order 0, registers the 13 `/pact-*` commands (handlers
  inject the compiled body with the user's text substituted), registers the 21
  skills as a zero-copy provider, and gives a teammate agent its specialist
  persona on creation. The `pact_agent` tool closes the last gap: DSH's delegation tool has no type
  parameter, so the tool accepts PACT's `subagent_type` shape and starts an
  activation whose label is the persona without its prefix. Its definition was
  compiled by the real `defineTool` (required: subagent_type and prompt) and its
  execute path exercised against the real service shape.

- **M4 — complete.** `pact install generic` writes the managed AGENTS.md
  section and symlinks the 21 skills into the shared skills root, with uninstall
  removing only the links it can prove it made. `pact dev link` records a working
  checkout for the whole harness: precedence is PACT_PLUGIN_ROOT, then the link,
  then the pin, a deleted tree degrades to the pin, and `doctor` reports the
  override and whether the tree is dirty. The M5 exit criterion is proven against
  scratch copies of the real tree: an artifact-only edit is L1 and the playbook
  still compiles with no code change, a new tool name and a new environment read
  are L2 and verify names each one, a removed registration is L3, and an emptied
  registry is L4. The generic MCP adapter serves newline-delimited
  JSON-RPC on stdio: initialize, ping, tools/list and tools/call for
  `pact_event`, `pact_gate` and `pact_status`. It is the honest T0 — the tools
  say "advisory only" in their text, and `pact_status` reports tier T0 and the
  live registry. The memory backend seam is in: location resolved through the
  skill's own config module in an isolated interpreter, presence reported by
  stat rather than by opening the store, and save/search routed through the
  vendor CLI. The journal tools give a foreign agent a namespace of its own under the harness
  state root; writing into a PACT session directory would make harness events
  indistinguishable from a real session's history.
- **M5 — complete.** `pact corpus harvest` records every registration's verdict
  (exit code, directive kinds, decode health) for all 24 frames; `replay`
  compares a tree against a baseline and names each changed, added or removed
  cell. The baseline for the pin is committed at
  `harness/corpus/pact-4.9.12.json` (53 cells, 29 hooks) and a test fails if the
  tree stops reproducing it. `sync-upstream.sh` replays it after a bump, because
  conformance asks whether every registration is understood while replay asks
  whether any of them now answers differently. `pact upstream inspect` extracts the surface: 35
  registrations, the matcher vocabulary, the five gate tool-sets, 14
  environment reads with their sites (including reads that go through a module
  constant), 73 hashed artifacts and the decision-token counts. A baseline is
  committed at `harness/upstream-surface.v1.json` and a test fails if the pin
  moves without regenerating it. `pact upstream verify` classifies each read and
  each tool name against the harness's contract and names the gaps. A nightly
  lane runs verify against upstream `main`. `pact upstream diff OLD NEW`
  classifies a change L0-L4 and is keyed by (event, hook, matcher) rather than
  manifest position, so a reordering is not a wave of removals; matcher strings
  and matcher tokens are both compared, because grouping changes stop hooks
  running on a tool while every token survives. `pact upstream check` reads the
  repository's tags and reports how far the pin is from the latest release
  (the pin now follows upstream's latest, 4.9.12).
  `tools/sync-upstream.sh` performs the whole absorb: fetch, checkout,
  regenerate, classify, verify, conformance, rewrite the pin — and never
  commits, so a human reviews what moved. A guard test compiles the script's
  embedded Python, because a mangled heredoc escape is a real defect this
  session hit.
- **M6 — complete.** `pact install --venv` creates the memory
  CLI's environment under the state home (PEP 668 is why it exists), and
  `tools/harness-compat.yml` is a template upstream can drop into its own CI to
  run `pact upstream verify` on pull requests. Release docs landed: a rewritten README with an install
  path per platform, [docs/architecture.md](architecture.md), per-platform
  quickstarts, a changelog, a version-identity test that holds pyproject,
  package and schemas to one number, and a tag-triggered release lane that
  refuses a tag which disagrees with any manifest.
  The first tagged release published through that lane: v0.1.6 first, then
  v0.1.7 and onward from a tagged remote under trusted publishing; the release
  line has since reached v0.5.0, then v0.5.1 (PR #13 → `433deac`) with the PACT
  4.8.41 absorption, the P5 release is `v0.6.1` (PR #14 → `ed84298` plus the
  `0.5.1`→`0.6.1` manifest bump). The PACT 4.8.42 absorption is released as
  v0.6.2 (PR #19 → `d2a04c7`; tag `v0.6.2`).

- **P1–P5 (universalization).** P1 event/memory truth (v0.2.0), P2 tool/agent
  coverage and enforcement (v0.3.0), P3 state neutrality (v0.4.0), P3b dispatch
  durability (v0.4.1) and P4 lifecycle parity (v0.5.0) are closed and released;
  The PACT 4.8.41 absorption is released as v0.5.1 (PR #13 → `433deac`), and the
  PACT 4.8.42 absorption is released as v0.6.2 (PR #19 → `d2a04c7`). **P5 platform
  generality** is closed and released as `v0.6.1` (PR #14 → `ed84298` plus the
  `0.5.1`→`0.6.1` manifest bump): G-16 approvals, G-18's ABI contract suite and
  spec, G-15/G-17/G-19, plus the G-47 close among the review fixes.
- **P6 — DSH plugin integration** (released as `v0.8.0`) is followed by **P7 — evidence integrity** (released as `v0.9.0`), the last released milestone before the D1–D8 close:
  merged as PR #33 → `c127aea` (corrected evidence base, the 30-row claim-matrix
  SSOT with its doctor render, the G-16 native-ask defer, the C9 two-listener
  witness, the C2 bundle row and the plan-mode evidence lane) and, with the PACT
  v4.9.1 absorption (PR #34 → `aec75af`), released as `v0.8.0`
  (PR #35 → `f3cea0b`; tag `v0.8.0`; verified GitHub, PyPI and npm).
- **P8 — residual close-out** (released as `v0.10.0`, PR #39 → `e0006f2`; tag `v0.10.0`): closes the five
  evidence/diagnostics gaps P7 left open — G-60 claim-level binding, G-61 journal
  lifecycle consumer, G-63 diagnostic scanner, G-64 two-tier measurement + skip
  inventory, G-66 payload directive boundary — and registers G-67
  (artifact_paths execution compliance; no new event type). Delivered baseline:
  pre-slice 866; slice +48 collected tests; 914 collected / 913 passed + 1
  skipped by default; Node 247/247; conformance 48/0; doctor exit 0; lifecycle
  lane 36 checks / 0 failed / 0 not run. Evidence record:
  `docs/review/p8-evidence-ledger.md`.
- **M17 — unified Kimi adapter closeout complete.** Rebased the unified branch
  onto `origin/main` `a0b9da1`; verified integration `d48490d` has code parent
  `3fa7f9e`. The integration restored the reviewed M12 production files lost
  by the integration merge while retaining current-main doctor fixes, corrected
  custom `PACT_HOME` reporting, and re-pinned the actual tree at 1,331 collected
  tests / 105 skip sites / zero xfail. Current PACT 4.9.5 verification: two
  hermetic macOS Python 3.12.7 full runs each produced 1,329 passed + 1 default
  skip + 1 failure when the post-auth timeout witness timed out its immediate
  fake-`gh` auth probe at 0.2 seconds; the focused witness passed on rerun, and
  the current vendor pin is OK. Unprivileged Linux Docker Python 3.12.16 produced
  1,329 passed + 1 default skip + 1 failure when the real 8 MiB board drain/ack
  witness exceeded its worker deadline; its focused Linux rerun passed in 16.48
  seconds. Historical PACT 4.9.4 verification: Python 3.12
  1,322 passed + 1 default skip; Kimi host 104/104; DSH Node 283/283;
  zero-PyYAML ABI/import/frame 91/91; state-contract 34/34 with at most four
  compat writes; shadow and enforce doctors both errors=[] with 19 real MCP
  tools and warm health. The unified ACP review completed four fresh serial warm
  lanes, revision 2, all 342 cold paths and same-ID native resume with zero
  failures in its successful session. Two independent real Desktop 1.7.0
  sandboxes each completed one permitted specialist and real MCP calls with
  zero failure hooks and native SessionEnd. These are scripted-provider adapter
  receipts, not real-model semantic approval. No closeout-owned workers remain
  and live config metadata is unchanged. Clean unprivileged Linux Python 3.12.16
  also passes 1,322 tests + 1 skip and all 104 host tests, including the seven
  former ACP CI failures, with repo-relative sanitized workflow receipts,
  rebound hashes and no machine-local evidence dependency. Full evidence and session IDs are in
  [docs/platforms/kimi-code.md](platforms/kimi-code.md#m17-unified-integration-closeout).

### DSH end-to-end evidence (current)

- The session-start ritual is proven twice: the keyless orchestration lane
  (`tools/orchestration-lane.sh`) drives the real DSH runtime, bridge and hooks
  with a scripted provider through the bootstrap skill and a `pact_agent`
  secretary spawn, and the `model-bootstrap-ritual` CI job does the same with a
  real model; both end with the unmodified marker writer stamping
  `bootstrap-complete`.
- A real gate refuses a real command through the bridge's worker:
  `merge_guard_pre` denies `git push --force origin main` and carries its rule
  and reason into the envelope; agent-issued terminal commands reach the same
  Bash gates since v0.1.9.
- Since v0.2.0 (milestone P1) the bridge also emits `TaskCompleted` and
  `PostCompact`, mirrors the shared task board into the vendored task-file
  contract, and exposes `pact_task_metadata` for the metadata the host board
  cannot carry. `g06-memory-lane` proves the result end to end on the runner:
  HANDOFF -> one `agent_handoff` in the lead journal -> harvest -> pact-memory
  row -> Working Memory -> `session_consolidated`, 21/21 checks, with the
  in-child bash leg certifying `CLAUDE_CONFIG_DIR` on Linux; the memory lane runs
  23/23 checks after P3's project-memory pin.
- P3, P3b and P4 added their own end-to-end lanes on the runner: `state-contract`
  (HOME-sandboxed write audit with a biting selftest; the committed 19-row state
  contract and the memory-DB migration, 20+21 checks), `durability` (the three-run
  dispatch-recovery lane, 12 checks) and `lifecycle` (30 checks over stop/wake,
  pause/resume/refresh, worktrees, agent memory and doctor). At the P5 release head
  the suites stand at 724 Python passed and 192 Node.
- The DSH adapter declares tier **T2** honestly: every `hooks.json`
  registration is emitted or declared unsupported, and `pact doctor` prints the
  per-registration coverage table (34/35 reachable, PreCompact unsupported).


## Universalization (P1 — event and memory truth, v0.2.0)

Closed 2026-11-30. Gaps closed: **G-01** `TaskCompleted` emitter, **G-02**
`PostCompact` emitter with PreCompact declared unsupported, **G-03** event-coverage
test plus a doctor table that cannot call an emitter-less hook "run", **G-04**
metadata channel (`pact_task_metadata`) for teachback/handoff/variety/wait, **G-05**
write-through task-file mirror, **G-06** memory chain end to end, **G-30** harvest
root. The DSH tier claim moved from the overstated T3 to **T2**. Residuals found
while closing it are recorded in the roadmap as G-33..G-37 rather than claimed away.

Evidence: 401 Python tests (1 skipped), 107 Node tests from the repo root and the
adapter directory, `g06-memory-lane` 21/21 on the GitHub runner (run 46355035823)
with the Linux bash leg certifying `CLAUDE_CONFIG_DIR` and the real session-dir
resolution, `pact doctor` reporting T2 / 33/34 reachable / 0 errors, and the
verbatim review record with dispositions in docs/review/p1-event-memory.md.

## Defects found by measuring, not by reading

| Symptom | Cause | Fix |
|---|---|---|
| Decisions silently missing from a forked hook | `os._exit` skips interpreter shutdown, discarding buffered stdout | flush before exit |
| Decisions written into the embedder's buffer | the child inherited the parent's `sys.stdout` object | rebind the child's stdio to its descriptors |
| A caller timeout with no error | a pipe's EOF waits on every process holding the write end | temp file plus polled `waitpid` |
| A boot with the bridge active died as `message "undefined" is already pending` | the fallback context message had no `id`, and DSH's inbox requires unique ids for every pending message; the host's `createUserMessage` import (which assigns one) failed from the linked plugin directory | prefer the host helper, and give the fallback a unique id; verified by a real boot reaching MISSING_CREDENTIAL and then AUTH |
| An evaluation hung about 1 in 5 | forking from thread-pool workers deadlocks the child on a lock held at fork time | `supports_parallel` is false for forking transports |

## Measured facts that corrected the plan

| Claim in the plan | Measured |
|---|---|
| 34 registrations across 12 events | **13** event names in `hooks.json`; PACT's own model has 12 because it folds PostToolUseFailure into PostToolUse |
| four async hooks | **three**: `pin_marker_writer`, `session_end`, `file_tracker` |
| ~0.7 s for a three-hook event | first run without bytecode cache: **4.1–4.8 s**; steady state: **201–380 ms**; warm: **28–31 ms** |
| warm transport is a Phase-E optimization | it is still the better default: 7–10x in steady state, and it removes the first-run penalty a read-only tree always pays |

## Standing conventions

- `vendor/pact-plugin` is never edited. `tools/check-vendor-pin.sh` enforces it.
- One commit per slice, tests green before the commit.
- `pact doctor` must claim only what is wired. If a capability is not proven,
  the tier says so.
- New measured facts go in a test or in this file, not only in a commit message.

## Verify

```sh
PYTHONPATH=python/src python3 -m pytest python/tests -q
tools/check-vendor-pin.sh
PYTHONPATH=python/src python3 -m pact_harness doctor --adapter claude-code
```

## Repository and release

The project is public at https://github.com/michael-wojcik/pact-harness. The MIT
license is in the repository. At the 2026-12-13 close-out, the last verified
release recorded in this dated snapshot was v0.11.1 (PyPI verified; the npm
publish job succeeded, registry propagation pending at close-out, so v0.11.1
npm availability was not claimed verified then). Release status is live external
state: this maintained page is not a live release-status feed and publishing does
not rewrite it, so consult GitHub Releases, PyPI and npm for the current latest
version and availability. The release history in [CHANGELOG.md](../CHANGELOG.md) is
preceded by
v0.11.0/v0.10.1/v0.10.0/v0.9.0/v0.8.0/v0.7.1/v0.7.0/
v0.6.2/v0.6.1/v0.5.1/v0.5.0/v0.4.1/v0.4.0/v0.3.0/v0.2.0/v0.1.x;
the PACT 4.8.41 absorption was released as v0.5.1 (PR #13 → `433deac`), the P5
release is v0.6.1 (PR #14 → `ed84298` plus the `0.5.1`→`0.6.1` manifest bump), the
PACT 4.8.42 absorption is released as v0.6.2 (PR #19 → `d2a04c7`), and the
residuals close-out is released as `v0.7.0` (PR #25 → `129f2ed`; tag `v0.7.0`; verified GitHub, PyPI and npm). The G-41/G-52 in-repo close is released as `v0.7.1` (PR #32 → `a040809`; tag `v0.7.1`; verified GitHub, PyPI and npm). **P6 — DSH plugin integration** and the **PACT v4.9.1 absorption** are merged (PR #33 → `c127aea`, PR #34 → `aec75af`) and released as `v0.8.0` (PR #35 → `f3cea0b`; tag `v0.8.0`; verified GitHub, PyPI and npm). The PACT 4.9.4 absorption is released as v0.10.1 (PR #41 → `fa04977`; tag `v0.10.1`; GitHub release and PyPI verified; the npm publish step succeeded, registry propagation unconfirmed at close-out). The v0.11.0 release is released as v0.11.0 (PR #55 → `73445c6`; tag `v0.11.0`; GitHub release published 2026-12-12 with wheel and sdist, PyPI verified, npm verified — the registry serves 0.11.0 as latest). The v0.11.1 release is released as v0.11.1 (PR #60 → `edc9e2b`; tag `v0.11.1`; GitHub release published 2026-12-13 with wheel and sdist and a body generated from the CHANGELOG section by the hardened lane, PyPI verified; the npm publish job succeeded, registry propagation pending at close-out).

History was rewritten to remove the one local machine path that had been
committed inside the surface manifest: branches and tags now carry no such
string, and the tree is byte-identical to the pre-rewrite tree (same tree hash).
Commit hashes changed and v0.1.1's tag/release were removed; v0.1.2 supersedes
it. GitHub can still serve the pre-rewrite commits by exact SHA until its
housekeeping collects them, so a guaranteed purge would mean recreating the
repository.

Every lane is green: contract (including upstream's unmodified suite), release,
model-nightly, and the keyless `memory-lane`, `state-contract`, `lifecycle` and
`durability` acceptance lanes. A live model-backed
PACT turn has been proven both in CI and locally.

## Upstream absorption

The harness follows upstream's releases; the pin is now PACT v4.9.12 and nothing
is behind.

v0.1.5 absorbed v4.8.37, whose only classified change was a 20-second timeout on
TeammateIdle's hook. v0.1.6 absorbed v4.8.38, a feature release that the old
surface diff would have graded L0, because that diff hashed artifacts but not
hook code. The classifier now hashes every hook module (89 files): a changed
module is L2, a removed module L3, and an added module L2. With that in place
v4.8.38 is honestly L2: two new modules and six changed gate modules, plus seven
artifacts. Nothing new is registered (still 34), so no decoder work was needed;
the structural-wait feature rides the host's Bash background-task contract, which
DSH has.

v4.8.40 and v4.8.41 were absorbed as one L2 release: v4.8.40 adds the Track B
PTY outcome baseline (bench fixtures and tests only), and v4.8.41 retires the
`memory_saved` flag (a comment-only module change plus two L1 artifact-text
changes). v4.8.42 is an L1 surface change with a semantic harness delta: the
command prose adds four direct `python3` invocations, so the pinned prose count
moves 131 → 135 and the declaration, its tests, `docs/plan.md`, the P5 design
record and this page follow. The surface manifest is re-inspected after the pin
rewrite because its `pact` block is filled from the pin.

v4.9.1 is an L2 surface change with 19 classified differences: twelve hook
modules change and seven artifact texts (the secretary persona gains the C3
host-retrieval guidance, #1749; the remainder are text changes in one command,
two protocols, the reference and two skills). Nothing new is registered (still
34), so no decoder work is needed. The 4.9.1 **verdict** corpus was harvested
and committed (48 cells at that pin); the **upstream parity corpus is a
CI/recorder artifact not committed for this pin** (no upstream corpus is
committed for that pin), with G-53 covering the sync pipeline's corpus-harvest
gap. `pact upstream verify` reports 0 errors and replay shows 0 changed cells
against the 4.9.1 baseline. The PACT 4.9.1 absorption is
released as `v0.8.0` (tag `v0.8.0`; PR #35 → `f3cea0b`; verified GitHub, PyPI and
npm).

v4.9.4 is an L2 surface change with 73 classified differences: one new
registration (the `acceptance_stall_launcher` PreToolUse hook), one matcher
group and 15 matcher tokens (the 12 declared upstream-only names plus
`NotebookEdit`, `SendMessage` and `TaskStop`), two new hook modules, 49 changed
modules and five artifact texts. The plan's pre-PR-A estimate of 75 counted two
parser artifacts (`^(Agent`, `Write)$`) that the shared matcher parser removed;
73 is the measured count. The absorbed gate gets a gate-matrix row at
`mode: shadow` with promotion blocked pending a DSH-frame parity witness, and
`tools/sync-upstream.sh` exits 3 on the added-only corpus delta by design; the
reviewed completion harvests the new baseline. The 4.9.4 **verdict** corpus was
harvested and committed at that pin (53 cells); the **upstream parity
corpus is a CI/recorder artifact not committed for that pin**
(`harness/corpus/upstream/` has no `pact-4.9.4.json`), with G-53 covering the
sync pipeline's corpus-harvest gap. `pact upstream verify` reports 0 errors,
conformance exercises 35/35 registrations, and replay shows 0 changed cells
against the 4.9.4 baseline. The PACT 4.9.4 absorption was released as v0.10.1
(PR #41 → `fa04977`; tag `v0.10.1`), as recorded in the release history above.

v4.9.5 is an L2 surface change with 15 classified differences: three changed
modules and twelve artifact texts. Only `hooks/missed_wake_scan.py` changes
behavior (the single-waiter peer-wait alarm: `awaiting_peer_response` waits,
keyed dedup on `(task_id, since, reason)`, and a `covers_since`-anchored
staleness clock); `hooks/peer_inject.py` is docstring-only, and
`hooks/shared/session_journal.py` is comments plus a behavior-equivalent
timezone-guard refactor. The twelve prose artifacts cover peer discovery, the
split consultation cap (`update:` is one message per peer per task, capped;
`question:` exchanges are uncapped), the who-to-ask table,
`awaiting_peer_response` waits, the single-waiter missed-wake alarm, and
dispatches naming peers and the team-config path. No new registry, matcher,
environment-read, event or artifact surface appears (35 registrations, 73
artifacts, 29 hook modules); `pact upstream verify` reports 0 errors,
conformance exercises 35/35 registrations across 24 frames (53 checks) with 0
failures, and verdicts are unchanged from 4.9.4. The 4.9.5 **verdict** corpus was
harvested and committed at that pin (53 cells); the **upstream parity
corpus is a CI/recorder artifact not committed for this pin**
(`harness/corpus/upstream/` has no `pact-4.9.5.json`): G-53 (DONE, PR #23)
already harvests the upstream parity corpus when the optional
`PACT_UPSTREAM_REPO` is set, and that variable was unset during this sync, so
the recorder skipped it. The playbook compiles with unchanged counts
— 13 commands, 13 personas, 22 protocols, 3 references, 21 skills, with
`telegram-setup` the one excluded command, warnings `[]`, and the prose
declaration counts still `ToolSearch`=15 and `python3`=135. The PACT 4.9.5
pin absorption is not itself a release and establishes no PACT v4.9.5 release
parity; there is no separate manual tag or release-close step — merging a pull
request that carries the next version in all three manifests and CHANGELOG notes
triggers the release lane automatically.

v4.9.9 is an L2 surface change with 41 classified differences: fourteen changed
hook modules, two added shared modules (`frame_role`, `turn_scope`) — 93 hashed
hook modules, up from 91 — and twenty-five changed artifact texts. No new
registrations, matchers, environment reads, events or artifact counts appear
(35 registrations, 14 environment reads, 73 artifacts; `pact upstream verify`
reports 0 errors). Conformance exercises 35/35 registrations across 24 frames
(53 checks) with 0 failures, corpus replay shows 0 changed cells against the
4.9.9 baseline, and the playbook builds with unchanged counts — 13 commands, 13
personas, 22 protocols, 3 references, 21 skills, warnings `[]`. The 4.9.9
**verdict** corpus was harvested and committed at that pin (53 cells);
the **upstream parity corpus is a CI/recorder artifact not committed for this
pin** (`harness/corpus/upstream/` has no `pact-4.9.9.json`): G-53 (DONE, PR #23)
already harvests the upstream parity corpus when the optional
`PACT_UPSTREAM_REPO` is set, and that variable was unset during this sync, so
the recorder skipped it. The PACT v4.9.9 absorption (PR #66, pin `c56c722b`) is not itself a release and establishes no PACT v4.9.9 release parity; it is not released and not verified as a release, and v0.11.1 release evidence is not v4.9.9 release parity. There is no separate manual tag or release-close step: merging a pull request that carries the next version in all three manifests and CHANGELOG notes triggers the release lane automatically.

v4.9.12 is an L2 surface change with 21 classified differences: three changed
hook modules (`hooks/session_init.py`, `hooks/task_lifecycle_gate.py`,
`hooks/wait_filler_gate.py`) — still 93 hashed hook modules — and eighteen
changed artifact texts (plus an unmanifested rewrite of
`scripts/review_scratch.py` to 406,308 bytes adding `sweep`). No new
registrations, matchers, environment reads, events or artifact counts appear
(35 registrations, 14 environment reads, 73 artifacts; `pact upstream verify`
reports 0 errors). Conformance exercises 35/35 registrations across 24 frames
(53 checks) with 0 failures, `conformance --parity` passes 53/53 with 0
mismatches, corpus replay shows 0 changed cells against both the 4.9.9 and
4.9.12 baselines, and the playbook compiles with unchanged counts — 13 commands,
13 personas, 22 protocols, 3 references, 21 skills, warnings `[]`, with prose
declarations updated to `ToolSearch`=16 (up from 15) and `python3`=135. The
4.9.12 **verdict** corpus is committed at `harness/corpus/pact-4.9.12.json`
(53 cells); the **upstream parity corpus is a CI/recorder artifact not
committed for this pin** (`harness/corpus/upstream/` has no
`pact-4.9.12.json`): G-53 (DONE, PR #23) already harvests the upstream parity
corpus when the optional `PACT_UPSTREAM_REPO` is set, and that variable was
unset during this sync, so the recorder skipped it. The PACT v4.9.12 absorption
(pin `1e25abdf`) is not itself a release and establishes no PACT v4.9.12 release
parity; it is not released and not verified as a release, and v0.11.1 release
evidence is not v4.9.12 release parity. There is no separate manual tag or
release-close step: merging a pull request that carries the next version in all
three manifests and CHANGELOG notes triggers the release lane automatically.

Pin-dependent tests and the corpus baseline filename follow the pin of record,
so the next upstream bump needs no test edits; the release history stays static
on this page and a new release line is written only when the tag exists.

The DSH adapter now translates the orchestration vocabulary as well as the hook
ABI: command bodies are skills, the persona carries the tool-name map, and the
bridge mirrors the Claude-shaped team roster (lead, specialists, secretary inbox
witness) that PACT's unmodified marker writer reads. Session-id prefix stripping
fixed the degenerate shared team name. The ritual is now proven end to end in a keyless acceptance lane: a scripted
model provider drives the real DSH runtime, the real bridge and the real hooks
through the pact-bootstrap skill and a pact_agent secretary spawn, and the
unmodified marker writer stamps bootstrap-complete (tools/orchestration-lane.sh,
CI job orchestration-bootstrap). What remains is (a) how a real model chooses
its tools on this surface, and (b) the task-board half: DSH's headless profile
does not expose the team_task_* tools PACT's prose maps to, so the full
orchestrator workflow needs either those tools in the profile or a bridge
adapter for them.

The upstream loop is now end-to-end except for the decisions. The daily radar
pre-qualifies a waiting release, reports its L-level, and tracks it in an
upstream-bump issue (opened, updated and closed automatically). With the
AUTO_BUMP repository variable set, an L0/L1 release also gets a prepared PR
(pin, manifest, baseline, version, changelog) that a person merges; the merge
triggers the automatic release lane, and the PR body names the next tag and the
merge-triggered release. If dispatching the auto-bump workflow fails, the helper
writes opened=false with a visible reason and exits nonzero; opened=true is
reported only after a successful dispatch. Human review and merge remain mandatory: with `AUTO_BUMP=true`, auto-bump automation is mechanical preparation for L0/L1 only and at most opens a prepared pull request; it never merges that pull request or creates a tag. After a person reviews and merges it into `main`, the release lane automatically tags and publishes. The AUTO_BUMP change in `.github/workflows/upstream.yml` corrects only the explanatory comment; behavior is unchanged. The on-demand qualify workflow runs
PACT's own suite at a tag that is not pinned yet, and can record the hook frames
that suite exercises into a parity corpus (pact corpus harvest-upstream /
pact conformance --upstream-corpus), so the parity lane can grow beyond the 24
hand-written frames. The first harvested corpus is committed for PACT v4.8.38
(131 frames, harness/corpus/upstream/), and replaying it found two real gaps the
synthetic corpus missed: the shim refused frames whose tool name matched no
matcher group, and the parity report counted failure lines instead of diverged
cells. Both are fixed. The radar's failure rule is now
"red when a release needs a human": mechanical bumps stay green once their PR is
open, L2/L3 bumps stay red until reviewed.

The daily upstream lane also runs a release radar: when the pin is behind
upstream's latest tag it pre-qualifies that tag in a throwaway checkout (surface
diff, verify, conformance/parity, corpus replay) and fails with the L-level and
the named changes, so a waiting release turns the lane red with a work order
instead of going unnoticed.

## Next

**P8 — residual close-out** shipped as `v0.10.0` (PR #39 → `e0006f2`; tag `v0.10.0`): it closes the five evidence and diagnostics gaps P7 left open — the claim-level
binding, the journal lifecycle consumer, the diagnostic scanner, the two-tier measurement + skip
inventory, and the payload directive boundary — registers G-67, and records the delivered baseline
in `docs/review/p8-evidence-ledger.md` (Python 914 collected / 913 passed + 1 skipped; Node
247/247; conformance 48/0; doctor exit 0; lifecycle lane 36/36). The prepare commit bumps the
manifests and the tag follows merge.

**P7 — evidence integrity** (G-54..G-57) is complete and **released as `v0.9.0`**: PR #37 → `1f60bbf`, tag `v0.9.0` on the merge commit, release workflow green, GitHub release + PyPI + npm published. It binds each claim-matrix witness to its identity, re-pins the class-C evidence ledger to the delivered tree (`docs/review/p7-evidence-ledger.md`: pre-slice 821 / +45 collected / 866 collected / 865 passed + 1 skipped / opt-in live leg 866 / conformance 48/0, no sha pin), records the desktop agent-scope catalog capture decision without a flip (`docs/review/p7-catalog-capture.md`), and makes a failing hook diagnosable with a journal lifecycle monitor; the review line is `docs/review/p7-integration-review.md`. P7 is the last released milestone before the D1–D8 close; `v0.8.0` is history.

Everything in plan.md is implemented and published; the universalization roadmap
(docs/roadmap.md) is the live plan from here. P1–P4 are closed and released
(v0.2.0–v0.5.0), the PACT 4.8.41 absorption is released as v0.5.1 (PR #13 →
`433deac`), and **P5 — platform generality and honest docs** (G-15..G-19,
G-23..G-25) is closed and released as `v0.6.1` (PR #14 → `ed84298` plus the
`0.5.1`→`0.6.1` manifest bump), the PACT 4.8.42 absorption is released as
v0.6.2 (PR #19 → `d2a04c7`), and the residuals close-out is released as `v0.7.0` (PR #25 → `129f2ed`; tag `v0.7.0`; verified GitHub, PyPI and npm):
every declared residual is fixed with its named witness or declared with
reproducible evidence (`docs/plans/residuals-close.md`), completing the
universalization roadmap before the D1–D8 close. The G-41/G-52 in-repo close is released as `v0.7.1` (PR #32 → `a040809`; tag `v0.7.1`; verified GitHub, PyPI and npm), keeping both declared (G-41 witnessed, G-52 mitigated). **P6 — DSH plugin integration** (PR #33 → `c127aea`) and the **PACT v4.9.1 absorption** (PR #34 → `aec75af`) are merged and released as `v0.8.0` (PR #35 → `f3cea0b`; tag `v0.8.0`; verified GitHub, PyPI and npm).

Releases publish to three places: GitHub release, PyPI (trusted publishing) and
npm (trusted publishing). Merging a pull request into the protected `main`
branch is the normal release trigger and the publish authority; the lane changes
no branch-protection or review requirements. Only pushes to `main` trigger the
`release` workflow: a `v*` tag push triggers nothing and selects no code, so an
unmerged tag can never run the write/OIDC code. Every push to `main` runs the
release lane, whose trusted main run verifies and builds the merged commit,
checks both registries, tags without force and creates the GitHub release, then
publishes to enabled PyPI/npm jobs in the same run because a tag pushed with
`GITHUB_TOKEN` does not trigger another workflow.

The lane releases only when all three manifests equal one strict stable version
strictly ahead of every existing stable release tag, or when there are no stable
tags yet, and `CHANGELOG.md` has a nonempty `## vX.Y.Z` release-notes section;
it runs both test suites, the vendor-pin check and `python -m build`, then
revalidates the checkout and remote tags after building. Pre-tag preflight reads
the PyPI upload-purged PEP 691 JSON simple index (`application/vnd.pypi.simple.v1+json`): PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared. npm checks `dist.integrity` SHA-512 against the locally packed tarball only for the target version. Absence means
publish-ready; an exact complete copy is verified and skipped; partial, extra,
malformed or digest-mismatched contents fail closed. `preflight-pypi --root`
defaults to `.`, so relative `--dist` paths resolve relative to that root. The
separate PyPI and npm publish jobs are gated at job level only by the
repository variables `PYPI_PUBLISH` and `NPM_PUBLISH` being `true`. Within an
enabled job, publish-order checking, artifact preparation, preflight, readback
and the other job steps still run when the version is already present; only
the actual registry publish step is gated on that job's preflight reporting
the version absent. After publishing, the lane verifies the served artifacts
with `--require-present`. Registry retries cover only
HTTP 408/425/429/5xx and transport failures, plus absence during post-publish
readback; permanent mismatches and authorization failures fail immediately.
Defaults are `--max-attempts 32`, `--wait-timeout 600` seconds, `--initial-delay 5`
and `--max-delay 60`, delaying 5, 10, 20, 40, then capping at 60 seconds with the
last delay clipped to the deadline. Registry transport uses direct origin-only
connections through Python's standard-library socket/TLS support and
`http.client.HTTPResponse`. `HTTP_PROXY` and `HTTPS_PROXY` are intentionally
not consulted; the previous urllib opener honored them. One shared monotonic
deadline covers registry retry waits and, within HTTP transport, address
attempts, TLS setup, request writes, the status line, every response-header
byte, body reads and final classification; every low-level `recv` receives only
the remaining budget. A slow status, header or body drip that passes the
deadline raises `TransientRegistryError` as a timeout. A response arriving at or
after the deadline is a timeout even if it is a complete 200, 404 or 302. A
complete 3xx response arriving before the deadline remains a permanent
`ReleaseError`: redirects are refused and never followed, same-origin or
cross-origin, and `Authorization` is never forwarded. A TLS certificate verification failure (`ssl.SSLCertVerificationError`) becomes a permanent plain `ReleaseError` ('TLS certificate verification failed for …') and is never retried or masked as a transient timeout, even near the deadline; an incomplete handshake that exhausts the total budget remains a transient timeout. HTTP response framing is validated fail-closed after the response begins and the deadline is checked (the deadline check remains first), including for non-2xx responses: parser header defects (`msg.defects`), conflicting, signed, non-digit or empty `Content-Length` values, `Transfer-Encoding` combined with `Content-Length`, unsupported, list, repeated or empty `Transfer-Encoding` values, `Transfer-Encoding` on HTTP 204 and nonzero `Content-Length` on 204 are rejected permanently. `Content-Length` is accepted only when every header line and comma-separated element is nonempty ASCII digits with one numerically identical value, and the validated normalized byte count is enforced; `Transfer-Encoding` is accepted only as exactly one case-insensitive `chunked` token without `Content-Length`; HTTP 204 is valid only with no `Transfer-Encoding` and absent or zero `Content-Length`; a close-delimited response without either header is accepted. Response bodies remain time-bounded with no byte cap. A non-finite clock fails
closed with `ReleaseError`; a backwards clock cannot restore budget because the
high-water observation is retained, and retry preflight uses the same high-water
rule. Synchronous DNS resolution and an OS call that ignores the socket timeout
cannot be synchronously preempted; the budget is enforced at the next
observation or return. The registry URLs and CLI contract are unchanged,
including the defaults above. The accepted pinned validation made no live HTTP
registry call. Only
byte-identical existing release assets are skipped.

Tags never move. An existing candidate tag at the event commit can be reused by
a manual rerun of that trusted main workflow to repair GitHub assets, even when
a higher stable tag now exists, but every publish job first runs
`check-publish-order` against the current remote tags and refuses to publish an
older version or when the target tag does not resolve to the event commit. That
guard is fail-closed but not atomic with the registry write, so a concurrent
newer release could still race an older job; the residual is disclosed. A lower
stale version with no existing tag, or a candidate tag at another commit, fails
closed; there is no tag-push recovery. If the original run failed before creating
any tag and a newer stable release has since merged, that commit is not
automatically recovered — ship a forward fix with a new version. A rerun may
re-upload its workflow dist artifact with `overwrite: true`; that is not a
release asset or registry overwrite.

The explicit required `make_latest` boolean is derived from freshly fetched
remote tags for both the first release plan and final verification. The workflow
fetches fresh `tags.plan` and `tags.verify` and passes
`gh release create --latest="$RELEASE_MAKE_LATEST"` after validating `true` or
`false`; `true` applies only when the candidate equals the highest stable tag
and older recovery uses `false`. npm allowlist comments are forward-compatible
and advisory under bundled npm 11, not an enforced security boundary. The
workflow `queue:max` setting allows up to 100 pending runs in the concurrency
group. Once that limit is reached, additional runs are canceled. Pending runs
are processed FIFO by when they started waiting, not by dispatch order, and the
ordering of pending runs is not guaranteed. Final accepted release-devops implementation validation under pinned Python 3.14.6 on 2026-12-23 recorded 513 passed for `python/tests/test_release_lane.py` plus `python/tests/test_version.py` (485 release-lane tests including 37 new selected cases, plus 28 version tests), one third-party warning, with the independent audit recording 46.43 seconds. `tools/release_lane.py` is 93623 bytes and 2295 lines with SHA-256 `c44e88b71247e0d61d07a2d5af7100d888aaa9474ad570b4aa015e3b6cd74c7a`; `python/tests/test_release_lane.py` is 208495 bytes and 4484 lines with SHA-256 `e89d5537014d6b9c593a688bfdf6ebf111088bb4daf63ad7fb7c858161e24b6f`; `.github/workflows/upstream.yml` is 6804 bytes and 158 lines with SHA-256 `d7057c8de38a8a9faada1ba3b680fbc35e7670f8c54b0fe7d0a52086bb0e05c3`; `.github/workflows/contract.yml` is 7083 bytes and 151 lines with SHA-256 `3f61bb94d278496764dd4b275b453df3c8780dd202ee5b69d2d7beb081245a12`. Earlier 475 and 504 counts are historical, not final. These are dated local validation observations, not live GitHub Actions, npm 12, live HTTP registry calls or actual publication proof, and no fresh official Round-39 receipt is claimed. Legacy interactive
`tools/publish-npm.sh` is unchanged and outside CI. The installed `actionlint`
schema lacks `queue:max` and produces only that known warning. The non-atomic
publish-order race and forward-fix rule for an untagged failed first release
after a newer stable remain disclosed; no live publication, CI green or merge is
claimed.

Before merge, the required early PR guard in `contract-and-pin` checks every pull request and manual `workflow_dispatch` run on a non-main branch: all three manifests must agree on one strict stable candidate strictly ahead of every stable release tag and `CHANGELOG.md` must carry nonempty `## vX.Y.Z` release notes. Pushes to `main` and manual `workflow_dispatch` runs on `main` skip that strict-ahead guard because the release lane revalidates and tags at the commit; a manual main dispatch can rerun validation after a tag already exists, whereas applying the ahead guard there would reject normal release and same-commit recovery. The PR check does not reserve a version: if two PRs prepare the same version, the first merge releases it and the second merge fails closed as stale until a fresh bump PR. At the 2026-12-23 snapshot recording, v0.12.0
was prepared in the manifests and CHANGELOG as the first automatic release
candidate and had not yet been tagged, released or published; status after that
is live in GitHub Releases, PyPI and npm, and publishing does not rewrite this
dated page. No registry token is stored; both registries use OIDC. v0.1.4 is the
first release on every channel.

Two operational notes:

- A brand-new npm package serves its full metadata immediately but its
  abbreviated install metadata can lag by about a quarter hour, so pnpm-based
  installs may report 404 for the first few minutes after publish.
- Rotate or remove the DEEPSEEK_API_KEY repository secret if the nightly model
  lane is ever retired.

## v0.12.3 preparation record (2026-12-25, dated snapshot)

Release status is live external state; consult GitHub Releases, PyPI and npm for
current latest version and availability, because publication does not rewrite
this dated page. v0.12.1 was tagged at `d1b8636` and has a GitHub release with
wheel and sdist assets; this v0.12.3 preparation record is a pre-merge candidate
snapshot and does not assert tag, GitHub release or registry publication of
`0.12.3` before the trusted `main` release workflow creates them.

- Version note: bumped to `0.12.3` from an initial `0.12.2` draft per tower decision to avoid collision with then-unmerged PR #69 carrying `0.12.2` (PR #69 has since merged to `main` as `v0.12.2` at merge commit `d2cfefc`).
- Scope: adds verified Kimi Code Desktop `1.8.0` / embedded core `2.11.0` support
  alongside Desktop `1.7.0` / core `2.10.0`, retaining CLI `2.10.0`. Doctor now
  checks the plist app version and the embedded `serverVersion` in `app.asar` as
  an explicit supported pair and fails closed on unknown versions, core
  mismatches or unverifiable archives.
- Empirical evidence: isolated Desktop `1.8.0` sandbox (`server_version` `2.11.0`)
  passed skills, MCP (`pact_status` plus 19-tool listing), `pact-backend-coder`
  subagent, hook events (`SessionEnd` on archive, zero `PostToolUseFailure` in the
  corrected run), KAP session create/prompt/wait/archive and doctor `errors=[]`
  with host probes on; real `kimi acp` lifecycle in a separate isolated sandbox
  completed `initialize` → `session/new` → `session/prompt` → `session/close` with
  exit 0 and zero failure hooks. Full receipts and hashes are in
  `docs/platforms/kimi-code.md` and `CHANGELOG.md` under `v0.12.3`.
- State-root safety: live install guidance uses a dedicated `PACT_HOME` (for
  example `~/.pact-kimi-code`) because default sibling `~/.pact` holds an existing
  non-symlinked memory store; no user data migration is performed and ownership,
  non-nested root and symlink protections are unchanged.
- Release path: manifests `python/pyproject.toml`, `python/src/pact_harness/__init__.py`
  and `adapters/dsh/package.json` are bumped to `0.12.3` with nonempty `## v0.12.3`
  notes. Merging the reviewed PR into protected `main` runs `release.yml`, which
  creates tag `v0.12.3` at the merge commit, the GitHub release and (with publish
  variables enabled; `PYPI_PUBLISH` and `NPM_PUBLISH` were both `true` when read on
  2026-12-25) PyPI and npm publication. Exact verification commands are in
  `docs/platforms/kimi-code.md`.
- Local validation (2026-12-25, Python 3.12.7 on macOS): DSH Node 581/581 passed
  (0 skipped), Kimi adapter stdlib tests 104/104 passed, vendor pin OK at
  `c56c722b`, `release_lane.py check-pr` reported `ready: true` for `0.12.3`
  (pre-PR-#69-merge snapshot: max remote tag was then `v0.12.1`), release notes extracted cleanly, and `python -m build`
  produced `pact_harness-0.12.3` wheel and sdist. Clean Python run of all
  macOS-runnable non-host-bound tests: `2085 passed, 1 skipped, 0 failed` (exit 0,
  zero skip-audit problems; pre-merge collected count on that draft tree was 2407).
- Post-PR-#69 merge resolution: after merging `origin/main` `d2cfefc` (PR #69, `v0.12.2`) into this branch, the three manifests remain at `0.12.3`, `CHANGELOG.md` carries `## v0.12.3` at line 3 immediately followed by main's `## v0.12.2` release entry, and `python/tests/test_docs_claims.py` asserts the `## v0.12.3` first heading. Re-verified `release_lane.py check-pr` against remote tags reports `ready: true` for `0.12.3` with `max_tag` `v0.12.2`, and `pytest --collect-only` measures 2441 collected tests, matching main's `P8_COLLECTED = 2441` pin.
  The remaining 90 local macOS failures (55 failed + 33 errored nodeids in the
  three host-bound parity files caused by the Dec 23 installed DSH ASAR hash
  update, plus 2 Linux-only `os.waitid` supervisor tests unavailable on macOS
  Python) reproduce with byte-identical failure nodeid sets on pristine base
  `d1b8636` (231 of 319 host-parity tests also pass on both). Final tag creation
  is left to the GitHub `release` lane on Linux, which runs full `python/tests`,
  DSH Node, vendor pin and build on the exact merge commit before tagging.
