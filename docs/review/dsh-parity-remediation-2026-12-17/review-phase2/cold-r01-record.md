# Cold Reviewer Record — Round r01

## Cold report (verbatim)

- agentId: `agent-1`
- worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- base: `origin/main` (merge-base `1719b9cd75961d24376b44a4d0e7833355baa6be`)
- head: `d5ae1625196406b6b6e0369b15019ad5dfe30a95`
- scratch_dir: `/private/tmp/pact-review-db331ca4/r01`
- operational_facts: macOS; Node `node --test adapters/dsh/test/*.test.js`; Python `/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider python/tests` with PYTHONPATH=<artifact>/python/src, PACT_PLUGIN_ROOT=<artifact>/vendor/pact-plugin/pact-plugin, PYTHONDONTWRITEBYTECODE=1, no CLAUDE_CONFIG_DIR, isolated scratch HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG; lint/check `git diff --check`.

Status: complete (report received 2026-12-17 09:25 +08:00; appended verbatim).

## Review report — cold diff review at `d5ae1625196406b6b6e0369b15019ad5dfe30a95`

I inspected only the worktree, its local repository objects, and the pinned vendor source. I did not read PR descriptions, comments, commit messages, plans, reviews, handoff files, memory stores, or `CLAUDE.md`.

### What the diff claims to do

Derived from the code, comments, and tests in the diff:

- Bring the DSH adapter into behavioural parity with pinned PACT: typed `turn_stop` envelope-v2 directives, worker capability negotiation, forge-probe timeout handling, and correction of tool failure/result normalization.
- Confine adapter-owned state: private `0700` directories, symlink-refusing reads/writes for tasks and teams, and a guarded project-memory restore path with ownership checks.
- Canonicalize runtime tool aliases (`pwsh`, `str_replace_editor`, `apply_patch`) and align the packaged tool catalog with the runtime and a dated SDK snapshot.
- Add a substantial offline parity-evidence apparatus: witnesses, receipts, archives, boundary proofs, disposition records, and closure verification.

### Blocking findings

1. **The new parity-boundary test fails, and its probe depends on an external worktree and incomplete scratch materialization.**
   - Failure: `python/tests/test_parity_boundaries.py::test_forge_real_run_original_attributeerror_then_corrected_absent_with_lineage`, at [test_parity_boundaries.py:180](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/tests/test_parity_boundaries.py#L180).
   - Full Python suite result: **1 failed, 1289 passed, 1 skipped**.
   - [probe_fork.py:24](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/tools/parity_evidence/probe_fork.py#L24) hardcodes `FROZEN_BASELINE_WT` to `/Users/mj/Sites/pact-harness/.worktrees/dsh-behavioral-parity-analysis-2026-12-16`, another worktree outside the artifact. This path happened to exist in the review environment; a clean checkout would not have it.
   - [probe_fork.py:386](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/tools/parity_evidence/probe_fork.py#L386) materializes the snapshot without the frozen scripts, and [probe_fork.py:440](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/tools/parity_evidence/probe_fork.py#L440) launches drivers that need them. The original run produced:
     - `forgePresent=true`, `activationPresent=true`;
     - `observed_error.type="FileNotFoundError"` for `/private/tmp/pact-af01-original.cypr8era/baseline/scripts/probe_l1.py`;
     - predicate results `forgesNone=false`, `attributeErrorObserved=false`.
   - The corrected run also diverged: its predicates were `explicitForgeAbsent=false`, `recordOkFalse=false`, while the actual host returned a ready `not-applicable` / `forge-service-absent` record, and the driver’s `produced_ok` at [probe_fork.py:337](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/tools/parity_evidence/probe_fork.py#L337) requires the explicit-`None`/timeout branch instead.
   - Concrete consequence: the added test cannot pass from the repository alone, and currently does not pass even where the external worktree exists. The evidence produced cannot support the closure claims it is meant to prove.

2. **Limited `apply_patch` payloads silently bypass the enforced `worktree_guard` boundary.**
   - [tools.js:186](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tools.js#L186)–196 returns a `limited` plan for any Delete, Move/Rename/Copy, malformed, zero-target, or multi-target patch. [tools.js:333](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tools.js#L333)–337 then only adds `file_path` for `kind === "single"`; it neither refuses nor otherwise marks the patch.
   - [events.js:175](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/events.js#L175) forwards those arguments as `tool.input`. A grep of the changed adapter finds `inspectPatchTargets` only inside `tools.js`; the limited reason is never enforced or surfaced by `index.js`.
   - The pinned [worktree_guard.py:249](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/vendor/pact-plugin/pact-plugin/hooks/worktree_guard.py#L249)–252 explicitly suppresses and exits successfully when `file_path` is missing.
   - Failure scenario: with `worktree_guard` enforced, a native `apply_patch` containing `*** Delete File: <main-checkout>/src/app.py`, or one patch containing an Add/Update inside the worktree plus an Update outside it, yields no `file_path`. The guard treats the call as allowed and the edit outside the active worktree proceeds. A single-file Delete or Move is enough; this is not only a multi-target limitation. Saying the plan is “explicitly limited” in the catalog does not turn the bypass into a refusal.

### Suggestion findings

3. **Python and JavaScript disagree on multiple `turn_stop` directives, inverting the stop request when a block is also present.**
   - Python validates each directive’s capability but does not enforce a maximum of one `turn_stop` in [directives.py:525](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/pact_harness/contract/directives.py#L525)–538. [engine.py:133](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/pact_harness/engine.py#L133)–137 appends every hook’s `turn_stop` to `additive`, and [directives.py:565](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/pact_harness/contract/directives.py#L565) emits v2 whenever any is present.
   - JavaScript [decisions.js:264](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/decisions.js#L264) rejects the whole envelope on the second `turn_stop`; [turnStopOf at line 319](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/decisions.js#L319) therefore returns `null`.
   - Failure scenario: two hooks emit `continue:false`, with another hook emitting a `block`. Python returns a valid v2 envelope whose stop intent is additive. At `agent/turn-stopping`, JavaScript discards both stops, finds the block, and calls `agent.steer` to continue the turn. At pre-execute, a deny still applies but the stop guidance and `turn_stop_requested` log are lost. No shipped vendor hook currently produces `turn_stop`, so this is latent for custom or future hooks, but it contradicts the v2 wire contract the diff introduces.

4. **Envelope validation does not run before non-`turn_stop` directives are acted on, contrary to its comment.**
   - [decisions.js:257](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/decisions.js#L257)–264 says to validate before any directive is trusted, but `validateEnvelope` is called only by `turnStopOf`.
   - [index.js:2437](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/index.js#L2437)–2440 feeds `envelope.directives` directly to `visibleDirectives`/`decidePre`; the same unvalidated path feeds additive rendering and the `blockOf` steering path.
   - Failure scenario: an envelope declaring an unsupported version (`v:3`) or carrying unknown envelope fields, but containing a `deny`, `ask`, `cancel`, `block`, or `inject`, is still enforced or rendered. Only the `turn_stop` portion is rejected. The strict version-key boundary exists syntactically but is not a gate for the other directive actions.

5. **The project-memory guard’s “expected root” check is self-referential and does not confine `projectDir` to the resolver root.**
   - [index.js:1180](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/index.js#L1180) passes `expectedProjectRoot: rpc.target.canonicalProjectRoot`, the same untrusted field the guard reads as `rawRoot`. The comparison at [project-memory-guard.js:445](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/project-memory-guard.js#L445) is tautological for this caller.
   - [project-memory-guard.js:447](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/project-memory-guard.js#L447) checks `projectDir` only against `base`, not `rootReal`.
   - Failure scenario: a malformed or compromised resolver RPC supplies a `canonicalProjectRoot` unrelated to the request or project directory. The guard accepts it as its own expectation. Actual target writes remain confined to the allowed document under `baseReal`, so this weakens an RPC integrity check rather than directly escaping the base; it should not be described as independently verifying the expected project root.

### Nitpick

6. **Unreachable alias validation branch.** [catalog.py:614](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/pact_harness/conformance/catalog.py#L614) checks `alias.availability == "live"`, but the immediately preceding condition requires `availability == "packaged"` and `evidence == "source"` or records a failure. The `live` branch can only run on an already-rejected row and adds no independent protection.

### Merge-block sentence

This diff should not merge while the newly added parity-boundary test is failing and non-self-contained, or while limited `apply_patch` operations can bypass an enforced `worktree_guard`; the cross-runtime `turn_stop` disagreement should also be reconciled before anyone relies on the new v2 parity claim.

### Open questions / pre-existing failures

- **Pre-existing Node failure — `an agent-shell-equivalent process resolves the seeded session dir`**, [harvest_root.test.js:32](/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/test/harvest_root.test.js#L32), fails at line 40 because the review environment already exports `CLAUDE_CONFIG_DIR`; `exportHarvestRoot` correctly preserves it, so `result.set` is `false`.
  - Artifact command: `TMPDIR=/private/tmp/pact-review-db331ca4/r01/tmp PATH=/Users/mj/n/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin node --test adapters/dsh/test/*.test.js` → **387 passed, 1 failed**.
  - Same command and interpreter in the baseline clone at merge-base `1719b9cd75961d24376b44a4d0e7833355baa6be`, with its vendor submodule populated from the local pinned checkout → **285 passed, 1 failed**, same test and line-40 assertion. This file is not changed by the diff.
  - I did not execute a live native `apply_patch` through DSH to observe the bypass dynamically; finding 2 is a direct static trace from normalized arguments to the pinned guard’s missing-path branch.
  - I found no `turn_stop` producer in the pinned vendor hooks. Whether custom or future hooks are expected to emit more than one stop remains a contract question, but the two runtimes currently disagree.

### Coverage boundary and receipts

**Artifact state:** every reported worktree run had `HEAD=d5ae1625196406b6b6e0369b15019ad5dfe30a95`; `git status --porcelain --untracked-files=all` showed only untracked `docs/` paths before and after, with zero non-`docs/` entries. No tracked file was modified.

**Baseline clone:** `/private/tmp/pact-review-db331ca4/r01/baseline`, cloned from the worktree’s local repository path, remote removed, checked out at `1719b9cd75961d24376b44a4d0e7833355baa6be`. Its status was empty before and after the reported Node runs. Its vendor submodule was populated locally at `edfea49920a29789717c31c856e79e591fe76ab4`.

**Executed checks:**

| Check | Result |
|---|---|
| `git diff --check origin/main...HEAD` | exit 0; clean before/after |
| Node full suite in artifact | 387 pass, 1 fail — `harvest_root.test.js:32` |
| Node full suite in baseline clone | 285 pass, 1 fail — same pre-existing test |
| Python full suite in artifact | 1289 pass, 1 skipped, 1 fail — `test_forge_real_run_original_attributeerror_then_corrected_absent_with_lineage` |
| Baseline Python suite | not run; the sole failing Python test is new in this diff and absent at baseline |

Python command: `/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider python/tests`, with the artifact’s `PYTHONPATH`, `PACT_PLUGIN_ROOT`, `PYTHONDONTWRITEBYTECODE=1`, isolated `TMPDIR=/private/tmp/pact-review-db331ca4/r01/tmp`, no `CLAUDE_CONFIG_DIR` assignment, and no `--basetemp`. Duration 586.50 s.

**Examined substantially:**  
`adapters/dsh/lib/{tools,decisions,events,forge_readiness,project-memory-guard,state_paths,tasks,team,worker}.js`, `adapters/dsh/lib/tool-catalog.json`; `python/src/pact_harness/{adapters/dsh.py,cli.py,conformance/catalog.py,contract/__init__.py,contract/codec.py,contract/directives.py,engine.py,runtime/decode.py,runtime/project_memory.py,runtime/warm.py,runtime/worker_identity.py}`; relevant new sections of `adapters/dsh/index.js`; `tools/parity_evidence/probe_fork.py` sections for the failing fixture; `adapters/dsh/test/turn_stop.test.js`, new sections of `turn_stopping.test.js`, `harvest_root.test.js`, and the failing region of `python/tests/test_parity_boundaries.py`; selected lines of `test_turn_stop_engine.py`, `test_turn_stop_contract.py`, and `tool_normalization.test.js`.

**Changed hunks not read (reason stated):**

```text
Judged not review-relevant to runtime behaviour (documentation/planning/evidence prose and archives):
README.md
docs/architecture/abi.md
docs/conformance/{claim-matrix.json,gate-matrix.json,witness-bindings.json}
docs/latency.md
docs/plans/dsh-behavioral-parity-remediation.md
docs/platforms/{dsh.md,unsupported.md}
docs/review/dsh-behavioral-parity-remediation/*.md
docs/review/dsh-behavioral-parity-remediation/phase1-evidence/*.tgz
docs/roadmap.md

Another reason — context/time budgeted to runtime paths and the observed failure; full suites were executed but these tests/fixtures were not individually reviewed:
adapters/dsh/fixtures/fake_worker.mjs
adapters/dsh/package.json
adapters/dsh/test/{catalog_alias,event_coverage,forge_readiness,lifecycle,pre_advisories,project_memory_guard,project_memory_integration,state_confinement,team_confinement,tool_catalog,tool_normalization,wire,worker,worker_private_state}.test.js
python/tests/contract/spec_only_host.py
python/tests/contract/test_abi_frame_equivalence.py
python/tests/test_{claim_matrix,decode,docs_claims,docs_evidence_ledger,docs_unsupported,doctor_github,doctor_lifecycle,dsh_legacy_frame,event_coverage,gate_matrix,memory,parity_evidence,parity_runtime_witnesses,project_memory_resolver,tool_catalog,turn_stop_decoder,version,worker_capability,worker_identity_private,worker_private_state}.py
# test_turn_stop_engine.py, test_turn_stop_contract.py and tool_normalization.test.js were only grep-excerpted.

Another reason — large offline evidence/witness tooling; only probe_fork.py's failing path was examined:
tools/parity_evidence/{__init__.py,archive.py,boundaries.py,cli.py,dispositions.py,host_contract_probe.mjs,receipts.py,verify_closure.py}
tools/parity_witnesses/{__init__.py,runtime_witness_driver.mjs,runtime_witness_runner.py}

Partial paths where not every changed hunk was read:
adapters/dsh/index.js
tools/parity_evidence/probe_fork.py
python/tests/test_parity_boundaries.py
```

**Commands not run and why:**

- No live native `apply_patch`, `turn_stop`, or project-memory RPC mutation probe: the review was read-only and those findings were established from source; writing into the artifact was prohibited.
- No standalone `tools.parity_evidence.cli` or witness-driver invocation: the probe ran through the pytest fixture, which already exposed its failure.
- No formatter/type-checker/other linters beyond the prescribed `git diff --check`.
- No baseline Python run: unnecessary to classify the new failing Python test, which does not exist at the merge-base.
