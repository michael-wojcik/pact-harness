## What the diff claims to do

Derived from `git diff origin/main...5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3` and the touched files only, the change claims to:

- confine DSH adapter state and worker sockets to validated, private directories, with atomic ownership-checked writes (`adapters/dsh/lib/state_paths.js`, `adapters/dsh/lib/worker.js`, `python/src/pact_harness/runtime/worker_identity.py`);
- negotiate worker envelope/directive capabilities, adding envelope v2 and an additive `turn_stop` directive through decode, engine, codec and the JS adapter (`python/src/pact_harness/runtime/warm.py`, `python/src/pact_harness/contract/directives.py`, `adapters/dsh/index.js`);
- normalize installed DSH tool arguments and results into the shapes PACT hooks expect, using strict descriptor-only snapshots and refusing to project malformed or ambiguous values (`adapters/dsh/lib/tools.js`);
- resolve project memory through the pinned plugin code behind an isolated runtime (`python/src/pact_harness/runtime/project_memory.py`);
- add supporting changes to decisions, tasks, team coordination, readiness checks, evidence/receipt tooling, witnesses, tests and documentation.

## Findings

### Blocking
No blocking findings.

### Suggestion
- **Legacy flat shell success admission has no key allowlist** — [tools.js:894–905](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh/lib/tools.js#L894-L905>). The installed nested DTO is validated against a closed key set, but the legacy flat bash branch only checks `stdout`, `stderr`, `exitCode === 0`, absence of own `kind`, and the recognized interrupt fields. A legacy-shaped result such as `{stdout:"", stderr:"failed", exitCode:0, error:"failed", isError:true}` would still be projected to `{interrupted:false}`, which can count as affirmative completion for approval-token retirement. This is not reachable through the documented installed bash DTO (which always carries `kind`), so it is hardening rather than a demonstrated production failure.

### Nitpick
- **Baseline containment check is lexical** — [project_memory.py:301–307](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/pact_harness/runtime/project_memory.py#L301-L307>). `baseline_path.relative_to(Path(state_root))` checks spelling, not the resolved target, and accepts `..` components. The value is derived from the pinned resolver with `CLAUDE_CONFIG_DIR` set to the validated state root, so I found no concrete escape path in this diff; resolving both operands before comparison would make the check match its error message unconditionally.

## Merge-block statement

Nothing in this diff would block a merge based on this review; the one suggestion concerns a legacy-only branch and the operational Python command below is a collection/config failure, not an established defect in the diff.

## Open questions

- Is accepting unallowlisted keys on the synthetic legacy flat bash result deliberate test-fixture compatibility, or should it use the same closed-schema check as the installed DTO?
- The supplied full Python command fails collection in the documented environment; whether CI invokes a different command or the `pytest-randomly`/vendor-conftest interaction is environmental could not be settled from the diff.

## Test runs and receipt

| Check | Before | After | Result |
|---|---|---|---|
| Node suite, documented command in worktree | `HEAD=5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3`; only untracked `docs/` | Same HEAD; only untracked `docs/` | **512 tests, 512 passed, 0 failed, exit 0** |
| Documented full Python command including `.` in worktree | Same HEAD; only untracked `docs/` | Same HEAD; only untracked `docs/` | **Failed at collection, exit 2, 0.85s**: 2 errors. `vendor/pact-plugin/bench/tests/test_cli.py` import file mismatch against `python/tests/test_cli.py`; `vendor/pact-plugin/pact-plugin/conftest.py` raises `pytest.UsageError` from `randomly_seed_gate.refuse_unseeded` because `pytest-randomly` is loaded without an integer seed. |
| Follow-up Python run in worktree, same environment and interpreter, target `python/tests` only | Same HEAD; only untracked `docs/` | Same HEAD; only untracked `docs/` | **1508 passed, 1 skipped, 1 warning, exit 0** in 514.03s |

- No dedicated lint gate is configured; none run. No clone was needed because the worktree precondition held (exact HEAD, only untracked `docs/`).
- The only status delta was an increase from 295 to 296 in the count of untracked files under `docs/`; nothing outside `docs/` was tracked, modified, staged or deleted. Two untracked `docs/review/` files were freshly modified alongside the run, but they are under `docs/` and I did not read them or attribute the change to the diff.
- Logs: `/private/tmp/pact-review-db331ca4/r18/node-suite.log`, `/private/tmp/pact-review-db331ca4/r18/python-suite.log`, `/private/tmp/pact-review-db331ca4/r18/python-suite2.log`.

## Coverage boundary

**Paths read or diff-read:** `adapters/dsh/lib/state_paths.js` (full); `adapters/dsh/lib/tools.js` (patch/argument normalization, result normalization, task and answer projections); `adapters/dsh/index.js` (diff hunks plus surrounding pre-step and turn-stopping paths); `adapters/dsh/lib/worker.js` (first ~220 diff lines and socket/capability code); `python/src/pact_harness/runtime/project_memory.py` (full); `python/src/pact_harness/runtime/warm.py`; `python/src/pact_harness/runtime/worker_identity.py`; `python/src/pact_harness/contract/{codec,directives}.py`; `python/src/pact_harness/{engine.py,adapters/dsh.py,cli.py,runtime/decode.py}`; `python/pyproject.toml` pytest configuration.

**Changed paths not examined line-by-line:** `adapters/dsh/lib/project-memory-guard.js`, `decisions.js`, `events.js`, `forge_readiness.js`, `tasks.js`, `team.js`, `tool-catalog.json`; `python/src/pact_harness/conformance/catalog.py` and remaining Python contract/version changes; new `tools/parity_evidence/*` and `tools/parity_witnesses/*`; the large new and changed test files; `README.md`, `docs/conformance/*.json`, `docs/latency.md`, `docs/platforms/{dsh,unsupported}.md`, `docs/roadmap.md`; `docs/architecture/abi.md` was not read because it is on the prompt's avoid-by-path list. Reason: time and review focus on executable runtime paths; the test suites were executed rather than audited exhaustively.

**Commands not run:** no lint (none configured); no mutation probes under `/private/tmp/pact-review-db331ca4/r18`; no targeted mutation or differential runs for the two minor observations. The worktree was never edited.
