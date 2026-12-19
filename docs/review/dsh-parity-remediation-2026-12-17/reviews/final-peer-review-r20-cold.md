## What the diff claims to do

Derived from the code, comments, and tests at `a6e11169cac305dede364cd345ed0f851198aac1` only, this is a cross-language DSH behavioral-parity remediation:

- Confine adapter state writes and removal beneath a private state root, rejecting symlinked or foreign-owned components below it.
- Add strict envelope validation, capability negotiation, and `turn_stop` v2 origin-gate handling in both JavaScript and Python.
- Validate worker socket locations and advertise required worker capabilities.
- Project installed rc.4 DSH tool arguments and results into the legacy shapes consumed by pinned PACT hooks, without altering model-facing values.
- Guard the lead session's project-memory baseline with an ownership lock, preserving foreign blocks and restoring the baseline after the upstream hook runs.
- Harden forge-readiness probing, error interruption classification, task mirroring, and owned evidence/closure tooling.

## Findings

### Blocking

**F-01 — Default worker startup fails when `stateRoot` is a user-owned symlink root alias.**

- `adapters/dsh/lib/worker.js:93-140` (`preparePrivateSocketPath`)
- `adapters/dsh/lib/worker.js:351-356` (`HarnessWorker.#start`)
- `python/src/pact_harness/runtime/warm.py:449-462` (`serve`)
- `python/src/pact_harness/runtime/worker_identity.py:212`
- `python/src/pact_harness/cli.py:3192` (`_cmd_serve`)
- Related contract: `adapters/dsh/lib/state_paths.js:162-168`, `adapters/dsh/lib/forge_readiness.js:46-69`, `adapters/dsh/index.js:113-125,3209-3216`

Concrete scenario: an operator sets `PACT_HOME` or `config.stateRoot` to a user-owned symlink such as `~/.pact -> /Volumes/work/pact-state`, pointing at a real private directory. This is the alias form `resolveStateRoot` in `state_paths.js` explicitly documents and allows, and `normalizeConfig` passes the configured spelling through unchanged.

`HarnessWorker.#start` derives its default socket path under that spelling. `preparePrivateSocketPath` validates and creates the directory through `ensurePrivateDir`, which canonicalizes the root internally, but then returns the original alias-containing `absoluteSocket` (`worker.js:140`). The child is spawned as `python -m pact_harness serve --socket <alias>/pact-harness/dsh-...sock`. `_cmd_serve` calls `serve` with its default `strict_parent=True`; the Python helper refuses the user-owned symlink component and exits 1 with `unsafe private directory …: symlinked component refused`. The JavaScript caller retries probing until startup times out and never gets a worker.

Reproduced hermetically with an inline `HarnessWorker` probe (script only in the private temp tree):

- `stateRoot=<private-tmp>/real` (canonical root, default socket): **started**, worker bound and answered the startup ping.
- `stateRoot=<private-tmp>/alias -> real` (user-owned symlink, default socket): **failed during startup**, child stderr `pact: pact-harness: unsafe private directory /private/tmp/pact-review-db331ca4/r20/tmp/probe-alias-state/alias: symlinked component refused`; worker reported `worker exited during startup: … symlinked component refused`.
- Same alias root with an explicit socket outside the alias: **started**, showing the failure is specifically the adapter-derived socket path crossing into Python strict validation.

This blocks merge because a supported state-root configuration silently disables every bridge evaluation. The JavaScript and Python private-directory contracts need to agree for adapter-owned sockets, while preserving the configured-path strictness and the AF_UNIX path-length handling the comments describe.

### Suggestion

No findings.

### Nitpick

No findings.

## Merge block

F-01 blocks merging this diff until the default worker can start under a supported root alias (or the alias contract is consistently rejected earlier and changed everywhere). Absent F-01, nothing else found in this review would block merge; the coverage limit below means the review is not a certification that the full Python suite is green.

## Open questions

- Whether user-owned root aliases are intended to remain supported for adapter-owned worker sockets or are deliberately being narrowed. The JavaScript `resolveStateRoot` documentation/tests and Python alias-root resolver tests treat them as supported; Python strict socket-parent validation treats them as unsafe. Either policy could be intended, but the present default startup path cannot satisfy both.

## Coverage boundary and receipt

**Paths read.** Changed hunks plus relevant surrounding source were inspected for `adapters/dsh/index.js`, `lib/decisions.js`, `lib/events.js`, `lib/forge_readiness.js`, `lib/project-memory-guard.js`, `lib/state_paths.js`, `lib/tasks.js`, `lib/team.js`, `lib/tools.js`, `lib/worker.js`, and Python `adapters/dsh.py`, `cli.py`, `contract/__init__.py`, `contract/codec.py`, `contract/directives.py`, `engine.py`, `runtime/decode.py`, `runtime/project_memory.py`, `runtime/warm.py`, `runtime/worker_identity.py`. Targeted grep snippets were read from several test files; test diffs were not reviewed line-by-line.

**Changed paths whose diff hunks were not read, and why.**

- Avoid-by-path, not examined: `docs/architecture/abi.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/review/dsh-behavioral-parity-remediation/phase1-coordination.md`, `phase1-docs-integrity.md`, `phase1-runtime-normalization.md`, `phase1-state-security.md`, `phase1-evidence/coordination-raw-evidence.tgz`, `phase1-evidence/state-security-raw-evidence.tgz`.
- Not review-relevant to the runtime failure path / not prioritized: `README.md`, `adapters/dsh/fixtures/fake_worker.mjs`, `adapters/dsh/package.json`, `adapters/dsh/lib/tool-catalog.json`, `python/src/pact_harness/conformance/catalog.py`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, `docs/conformance/witness-bindings.json`, `docs/latency.md`, `docs/platforms/dsh.md`, `docs/platforms/unsupported.md`, `docs/roadmap.md`, all `tools/parity_evidence/*` and `tools/parity_witnesses/*` changed files.
- Test and fixture diffs not read line-by-line because time and context were spent tracing production behavior and reproducing F-01: all changed `adapters/dsh/test/*.test.js` files; `python/tests/contract/spec_only_host.py`, `contract/test_abi_frame_equivalence.py`, changed `python/tests/fixtures/*`, and all changed `python/tests/test_*.py` files.

For complete naming, the unread automated-test/tool paths are: `adapters/dsh/test/{apply_patch_oracle,catalog_alias,event_coverage,forge_readiness,harvest_root,lifecycle,pre_advisories,project_memory_guard,project_memory_integration,state_confinement,state_paths,tasks,team_confinement,tool_catalog,tool_normalization,turn_stop,turn_stopping,wire,worker,worker_private_state,worker_socket_path}.test.js`; `python/tests/contract/{spec_only_host.py,test_abi_frame_equivalence.py}`; `python/tests/fixtures/{dsh-parity-frozen-audit-98959a6.manifest.json,dsh-parity-frozen-audit-98959a6.tar.gz,frozen-baseline-98959a6.tar.gz}`; `python/tests/{test_claim_matrix,test_cli,test_decode,test_docs_claims,test_docs_evidence_ledger,test_docs_unsupported,test_doctor_github,test_doctor_lifecycle,test_dsh_adapter,test_dsh_legacy_frame,test_event_coverage,test_gate_matrix,test_memory,test_parity_boundaries,test_parity_evidence,test_parity_runtime_witnesses,test_project_memory_resolver,test_tool_catalog,test_turn_stop_contract,test_turn_stop_decoder,test_turn_stop_engine,test_version,test_warm_request_bounds,test_worker_capability,test_worker_identity_private,test_worker_private_state}.py`; and `tools/parity_evidence/{__init__,archive,boundaries,cli,dispositions,frozen_fixture,probe_fork,receipts,verify_closure}.py`, `tools/parity_evidence/host_contract_probe.mjs`, `tools/parity_witnesses/{__init__,runtime_witness_runner}.py`, `tools/parity_witnesses/runtime_witness_driver.mjs`. Node’s runner executed these changed test files, but executing them is not the same as reviewing their hunks.

**Commands run and receipt.**

- Worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`; `git rev-parse HEAD` before and after printed `a6e11169cac305dede364cd345ed0f851198aac1`. `git status --porcelain --untracked-files=all` before and after showed only untracked `docs/` paths (305 entries), with no tracked or other changes. No clone fallback was needed.
- Full Node suite, hermetic `env -i` recipe with private temp HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG dirs, frozen worktree `PYTHONPATH`/`PACT_PLUGIN_ROOT`, `PYTHONDONTWRITEBYTECODE=1`, and no `CLAUDE_CONFIG_DIR`: `node --test adapters/dsh/test/*.test.js` — exit 0, **517 tests, 517 passed, 0 failed**, about 19.3 s. No worktree status change.
- Custom read-only startup probe: hermetic `node /private/tmp/pact-review-db331ca4/r20/tmp/probe-alias.mjs`; result recorded above. Script and state existed only under `/private/tmp/pact-review-db331ca4/r20/tmp` and cleaned their scratch state; HEAD/status remained unchanged.
- Commands not run: full Python pytest (`python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests`) was not run; its stated ~8.5 minute runtime was not spent after the blocking defect was reproduced. No lint gate exists. No PR metadata, commit-message text, task tools, memory, messaging, or avoided documentation was accessed.
