# Final independent peer review — Round 2 (r02)

- Review round: r02 (fresh verify-only re-review after Round-2 remediation at frozen final HEAD)
- Worktree: /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16
- Base: 949ea177dec34659740149205219693d4fe07c9f
- Head: dfaeb5a13a557dc3f2dc3891806387d738d8fc5b
- Round scratch dir: /tmp/pact-review-db331ca4/r02
- Warm lanes: round2-runtime-reviewer, round2-security-reviewer, round2-test-reviewer, round2-architect-reviewer
- Lead full Node suite on final HEAD: 417 passed, 0 failed, 0 skipped, duration 20366.252667 ms, EXIT:0 (isolated env; log /tmp/pact-lead-final-r03-SBJTVp/node.log).
- Lead full Python suite: pending/see appended results.

## Cold report (verbatim)

- agentId: "agent-3"
  (recorded immediately at dispatch; cold report held in lead context until all warm reviewers of this round release, per Cold Reviewer Lane)
- Dispatch prompt: filled verbatim template `/tmp/pact-review-db331ca4/r02/cold-prompt-r02.txt` (8389 chars incl newline)

🛠️: # Cold review of `949ea177…dfaeb5a`

## What the diff claims to do

From the diff and files at `dfaeb5a13a557dc3f2dc3891806387d738d8fc5b` alone, this is a parity-remediation change for the DSH adapter and its Python worker. It claims to:

- Strictly validate every hook envelope at the bridge boundary (`decisions.js`), add an envelope-v2 capability for `turn_stop`, decode top-level `continue: false` into that directive, negotiate worker capabilities, and map a turn-stop intent onto DSH's deny/steer surfaces (`engine.py`, `decode.py`, `warm.py`, `index.js`).
- Confine adapter state mirrors under the state root with ownership, symlink and mode checks (`state_paths.js`, `tasks.js`, `team.js`, `worker_identity.py`), and validate the worker socket directory and identity record.
- Guard the shared project `CLAUDE.md` against a live foreign session during lead session start: resolve the target through the pinned Python resolver (`project_memory.py`), verify it independently (`project-memory-guard.js`), take a cooperative lock, let the pinned hook run, then restore the foreign session block exactly and rewrite a coherent drift baseline (`index.js`).
- Normalize installed DSH tool shapes: shell/pwsh/pty-send job kinds, Bash result DTOs, apply-patch DTOs, task-write projections, native-dispatch policy, failure `is_interrupt`, and bounded forge-readiness probing.
- Add tests, conformance/evidence tooling, frozen fixtures, and documentation claims backing these behaviors.

## Findings

### Blocking

**1. Foreign-owner verification can only find owners under the *current* project slug, so ended/dead takeover never happens across the shared project document.**
`adapters/dsh/lib/project-memory-guard.js:362-448` (lookup at `:381-402`), called from `adapters/dsh/index.js:1281-1288`.

The caller derives `sessionsRoot` from `path.dirname(baselinePath)`, which is the current session's slug directory (`<stateRoot>/pact-sessions/<project_slug>/`). `verifyLiveForeignOwner` then looks for the foreign owner's context only under that same directory — using `basename(parsed.metadata.sessionDir)`, `owner.sessionId`, or `readdir(canonicalRoot)`.

But the pinned resolver shares one document, `/Users/mj/Sites/pact-harness/.claude/CLAUDE.md`, across the main checkout, repo subdirectories and linked worktrees, while their baseline roots use different slugs (my real-resolver probe returned `pact-sessions/dsh-parity-remediation-2026-12-16/...` for the worktree, `.../pact-sessions/pact-harness/...` for the main checkout, and `.../pact-sessions/python/...` for the `python` subdirectory). The foreign block's `- Session dir:` points into the *other* slug directory, which this code never reads.

Concrete failure, reproduced with the real guard function:

- Scratch layout: `sessions/pact-harness/<sidA>/pact-session-context.json` identifies team `session-aaaa` / `<sidA>`, and `session-journal.jsonl` ends with `session_end`; a valid managed block names that absolute session dir.
- `verifyLiveForeignOwner({block, sessionsRoot: <.../pact-harness>, projectSlug: 'pact-harness', ctx: {teamName:'session-bbbb', sessionId:'<sidB>'}})` → `ended identity_match_journal_session_end preserve=false`.
- Same block, `sessionsRoot: <.../my-worktree>, projectSlug: 'my-worktree'` → `unknown owner_session_context_missing preserve=true`.

So a lead started in a linked worktree or subdirectory (or a new main-checkout session facing a block written from a worktree) always treats the foreign owner as unverifiable, even when its journal is closed or its process is dead. It takes the preserve path: reruns the pinned hook, restores the old block and baseline, and warns `PACT_PROJECT_MEMORY_CONFLICT`. This is fail-safe for data, but the documented "ended or dead previous owner → takeover" behavior is unreachable whenever the two sessions have different project slugs. Fix by resolving/confining the block's own absolute session directory under the canonical state root, or discovering owner contexts across slug roots under the state root, rather than re-hosting its basename under the current slug.

**2. Prescribed Python suite fails intermittently on a wall-clock assertion in a new test.**
`python/tests/test_parity_boundaries.py:608`

Full prescribed run: `1 failed, 1316 passed, 1 skipped, 1 warning in 623.51s`, exit 1. Failure:

```text
assert 900 <= controls["hanging"]["elapsedMs"] < 2500 and controls["rejecting"]["elapsedMs"] < 900
```

Measured `f04.adapterControls` values in the generated report: `hanging=1469`, `rejecting=1002`, `invalidShape=774`, `unknownOnly=608`, `workflowOnly=531`, `present=366`, `absent=306` ms. The rejecting case — a `jobs.list` that throws immediately — took 1002 ms because the measurement in `tools/parity_evidence/host_contract_probe.mjs:322-324` wraps the whole `ctx.emit('agent/turn-stopping')`, including the first real worker start/hook evaluation. The probe's own check only requires `hanging` between 900 and 2500 ms (`host_contract_probe.mjs:377`); the Python test layers a hard `< 900 ms` threshold on another cold-start-sensitive case. A rerun of the same test alone with the same command and interpreter passed in 17.94 s. The file is new in this diff, so this is not a pre-existing failure: it is a brittle timing gate that can turn the configured full suite red under normal load. Assert the semantic diagnostic (`jobs-list-threw: jobs offline`) without a tight wall-clock upper bound, or warm the worker before timing.

### Suggestions

**3. A custom worker `socketPath` silently chmods an operator-owned directory to `0700`.**
`adapters/dsh/lib/worker.js:97` (also `:76`), `adapters/dsh/lib/state_paths.js:296-359` (chmod at `:332-337`).

`socketPath` is an exposed config option (`index.js:128`, `:3115`). When it is custom and lives outside `stateRoot`, `preparePrivateSocketPath` calls `ensurePrivateDir(parent, [], { mode: 0o700 })`; when it sits directly in `stateRoot`, `segments` is `[]`. With zero segments `ensurePrivateDir` chmods its canonical root itself. Probe against the real module: scratch `home` at `0755` + `state` at `0755`; `preparePrivateSocketPath(home/worker.sock, state)` changed `home` to `0700`; `preparePrivateSocketPath(state/worker.sock, state)` changed `state` to `0700`. A normal short-path workaround such as `socketPath: ~/pact/worker.sock`, `~/worker.sock`, or `~/.pact/worker.sock` therefore rewrites the permissions of an existing user/state directory on first hook, outside the adapter-owned subtree the module says it confines. The module refuses `/tmp` and `/`, but not `$HOME` or `stateRoot` itself. Only chmod directories the adapter created, or require the socket's parent to be new/private rather than tightening existing operator directories.

**4. `inspectPatchTargets` rejects patches the installed apply_patch parser accepts, and misreads two exotic targets, so `worktree_guard` enforcement denies valid calls or tracks the wrong file.**
`adapters/dsh/lib/tools.js:151-218`; deny at `adapters/dsh/index.js:2498-2507`.

The installed parser (extracted from app.asar: `@deepseek-ai/dsh-fs-patch/src/parse.ts:47-69,141-174`) trims the whole patch with Unicode `White_Space`, accepts literal `<<EOF`/`<<'EOF'`/`<<"EOF"` heredoc wrappers ending in `EOF`, and compares `trim(first) === '*** Begin Patch'` / `trim(last) === '*** End Patch'`. The adapter requires exact first/last lines and pops only empty trailing lines. Probe results against `inspectPatchTargets`:

- Plain single-file update → `{kind:'single', file_path:'src/a.ts', targetCount:1}`.
- Heredoc-wrapped patch, markers indented by two spaces (`  *** Begin Patch …`), trailing spaces on `*** End Patch`, or one leading blank line → all `{kind:'limited', reason:'malformed_patch', targetCount:0}`. Under `worktree_guard: enforce`, each is denied as `PATCH_TRACKING_LIMITED` even though the installed tool would apply exactly one file.

Additionally the installed parser's `trim` uses `\p{White_Space}`, which includes U+0085 NEL; the adapter's `/^\s*\*\*\*/` and `.trim()` use JS `\s`, which does not. Probe: `*** Begin Patch\n*** Add File: a.ts\n+x\n\u0085*** Add File: b.ts\n+y\n*** End Patch` is reported as `single a.ts, targetCount:1`, while the installed parser's `trim(line.text)` recognizes the NEL-prefixed line as a second `*** Add File: b.ts` operation; and `*** Update File: a.ts\u0085` is reported with `file_path:'a.ts\u0085'` whereas the installed parser targets `a.ts`. That contradicts the "only a single unambiguous target" claim and can make the guard track a different/nonexistent path. Mirror the installed `trim`/wrapper grammar (or validate with the installed parser) rather than a stricter approximation.

**5. The interrupt classifier checks a code literal the installed host never emits; the new test locks in the invented literal.**
`adapters/dsh/lib/events.js:236-253` (line `:241`), `adapters/dsh/test/tool_normalization.test.js:564`.

Installed `@deepseek-ai/dsh-tools/src/contracts.ts:371-375` defines `TOOL_ABORTED = 'ABORTED'` and `TOOL_ABORTED_BEFORE_DISPATCH = 'ABORTED_BEFORE_DISPATCH'`; canonical aborts in `pipeline.ts:897,911` and `batch.ts:279` carry `{ name: 'AbortError', code: 'ABORTED' | 'ABORTED_BEFORE_DISPATCH' }`. The adapter checks `info.code === 'TOOL_ABORTED_BEFORE_DISPATCH'`, a string the host does not produce; the test asserts `true` for `{ error: { info: { code: 'TOOL_ABORTED_BEFORE_DISPATCH' } } }`, and `python/tests/test_claim_matrix.py:903` pins the source line. Canonical aborts still classify as interrupts because the earlier `info.name === 'AbortError'` branch catches them, so the live impact is narrow, but the code-only branch is dead and any installed-shaped `{ code: 'ABORTED_BEFORE_DISPATCH' }` without `name: 'AbortError'` falls through `hasCode` to an explicit `false` rather than `true`. Check the installed constants (`ABORTED_BEFORE_DISPATCH`, and consider `ABORTED`) and fix the fixture.

### Nitpick

Nothing found.

## Merge-block statement

What would block a merge: finding 1 (the project-memory guard's foreign-owner lookup cannot verify owners from another project slug, so its ended/dead takeover claim does not hold for worktrees/subdirectories), and a red prescribed Python suite on a clean checkout as in finding 2 until the timing assertion is shown to be stable. Findings 3–5 are merge-worthy hardening/test corrections but would not by themselves block a functional merge if accepted as known limitations.

## Open questions

None outstanding that the diff and probes could settle. One external observation: after my single-test receipts were captured, the shared worktree acquired uncommitted modifications to `adapters/dsh/lib/project-memory-guard.js` and `adapters/dsh/test/project_memory_guard.test.js` (mtimes 13:07:14 and 13:08:19) from another actor; this review did not write them, and all findings cite the `dfaeb5a` content read before those edits.

## Coverage boundary and receipt

- **Artifact/receipts**: worktree `HEAD` was `dfaeb5a13a557dc3f2dc3891806387d738d8fc5b` before/after every run reported; status before/after contained only untracked `docs/` files. Lint gate `git diff --check 949ea177…dfaeb5a` exited 0. No mutation or staging was performed in the worktree; all probes/scripts live under `/tmp/pact-review-db331ca4/r02` (plus app.asar sources extracted there read-only).
- **Tests run**:
  - Node: `env -i … npm test` from `W/adapters/dsh` → 417/417 pass (~24.4 s).
  - Python full: prescribed `env -i … python3 -B -m pytest -q -p no:cacheprovider python/tests` → `1 failed, 1316 passed, 1 skipped, 1 warning in 623.51s`, exit 1; failure and report values above.
  - Python single retry: same interpreter/command for `test_parity_boundaries.py::test_boundary_installed_host_contracts_and_worker_controls_validated` → `1 passed in 17.94s`, exit 0 (`pytest-single.log`; the worktree status was checked again immediately before/after, only untracked `docs/`).
- **Commands not run / limitations**: no repo lint script exists; no merge-base clone was needed because HEAD/status receipts matched `dfaeb5a` with only untracked docs. I could not execute the extracted installed `parse.ts` directly under Node (`ERR_UNSUPPORTED_NODE_MODULES_TYPE_STRIPPING`); its grammar was read from the extracted source and the adapter's output was tested by probe. No live installed-host tool invocation was performed.
- **Paths read**: `adapters/dsh/index.js` (1000–1707, 2320–3041, 2600–2693, 2775–2865), `lib/decisions.js` (all), `lib/events.js` (tool/event sections), `lib/tools.js` (all), `lib/state_paths.js` (all), `lib/worker.js` (all), `lib/project-memory-guard.js` (all 1453 lines), `lib/forge_readiness.js` (35–70, 459–659), `lib/tasks.js` (85–324); Python diffs for `adapters/dsh.py`, `cli.py`, `contract/{__init__,codec,directives}.py`, `engine.py`, `runtime/{decode,project_memory,warm,worker_identity}.py`; installed DSH sources `dsh-jobs/src/view.ts`, `dsh-agent-loop/src/agent.ts`, `dsh-tools/src/{contracts,pipeline,batch}.ts`, `dsh-fs-patch/src/parse.ts`, `dsh-tool-fs/src/apply-patch.ts`; pinned `claude_md_drift.py`, `claude_md_manager.py`, `project_scope.py`, `pact_context.py`, `paths.py`, `session_resume.py`; `tools/parity_evidence/host_contract_probe.mjs` (280–393) and boundary checks; `adapters/dsh/test/turn_stopping.test.js` (1–280) plus targeted greps.
- **Paths not examined**: most of `adapters/dsh/test/*` beyond the above; `adapters/dsh/lib/team.js` current source in depth (only its diff summary); `python/src/pact_harness/conformance/catalog.py`; most Python test implementations (read failure site and greps only); `tools/parity_evidence/*.py` beyond greps in `boundaries.py`; `tools/parity_witnesses/*`; `docs/platforms/dsh.md`, `README.md`, `docs/latency.md`, `docs/roadmap.md`, docs conformance JSON, `docs/platforms/unsupported.md`.
- **Avoided by instruction (reason: prohibited path)**: `docs/architecture/abi.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, all of `docs/review/**`.
- **Changed paths whose diff hunk I did not read**: all documentation files listed above and the test/fixture/tooling files listed under "not examined" — reason: judged not review-relevant in depth after the core code was covered, or avoided as prohibited paths; `team.js` and `catalog.py` were not re-read in full (reason: review time; diff summary examined).
- **Reproduced-path bookkeeping**: clone status before/after each run in `W` was unchanged, so no reproduced path existed and no merge-base clone comparison was triggered.
[Cold review released and archived verbatim at 2026-12-17 after all four warm r02 reviewers released (architect task158, runtime task152, security task154, test task156 accepted).]

## Lead synthesis and dispositions (r02)

- **Cold finding 1 (blocking, valid):** cross-slug foreign-owner liveness lookup only searched current slug. Dispatched Round-3 `state-security` gate task171/work task172; canonical lock identity task168 already accepted separately.
- **Cold finding 2 (blocking, valid):** brittle rejecting elapsedMs<900 test threshold. Dispatched Round-3 `boundary-proof` gate task173/work task174.
- **Cold finding 3 (suggestion, valid hardening / SEC-R2-02):** custom socketPath chmods operator-owned parent. Dispatched Round-3 `contract-coder` gate task175/work task176.
- **Cold finding 4 (suggestion, valid):** installed-parser grammar divergence; warm runtime F-RR-01 and warm test F-R2T-01 independently proved NEL-hidden ops, trailing NEL target substitution, and extra-space target collapse as real-wire enforced bypasses. Assigned to `js-bridge` task170 alongside stopping-status steering. Conservative fail-closed wrapper/grammar limits to be stated honestly.
- **Cold finding 5 (suggestion, valid):** installed abort constants are ABORTED / ABORTED_BEFORE_DISPATCH, not invented TOOL_ABORTED_BEFORE_DISPATCH. Assigned to `js-bridge` task170 with fixture/claim pin correction.
- **Warm runtime F-RR-02 (valid P2):** owned installed stopping jobs must map to hook-facing running while raw JobView untouched. Assigned to `js-bridge` task170.
- **Warm architect P1 (valid):** closure prose wrongly describes pwsh as workflow rather than lead-steering. Authoritative evidence/code correct; remediation-architect held to re-author closure on new evidence with corrections.
- **Warm security SEC-R2-01 (valid P2):** canonical target/lock identity. Fixed task168 accepted; Round-3 verification required.
- **Round-2 frozen baseline dfaeb5a and its official evidence/closure are invalidated for final closure.** Round-3 fixes, new frozen HEAD/fingerprint, fresh official evidence, docs/matrix/sidecar/closure, full suites, and fresh independent verification are required.
