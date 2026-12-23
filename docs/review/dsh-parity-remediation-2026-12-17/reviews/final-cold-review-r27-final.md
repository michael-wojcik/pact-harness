## What the diff claims to do

Derived from the changed code, comments and tests at `190e36526caf76d1824ec861a7e564fb71b0b9e2` alone:

- Harden the DSH host bridge’s private state: confined, symlink-refusing reads and atomic writes for tasks and team state; bounded worker socket paths; validated task IDs and dependency references.
- Protect a project’s `CLAUDE.md` from a newly activated PACT lead overwriting the session block of another live or unknown-ownership session, with baseline and restore-failure handling.
- Align tool normalization and projection with the installed DSH host: shell results, background jobs, task views, terminal results and error/interrupt classification.
- Add the optional `turn_stop` directive to the v2 envelope contract and implement it end to end: validation, hook decoding, authored-reason precedence in the engine, and host turn-stopping steering with loop guards.
- Add a doctor-visible forge-readiness record at lead activation, without making it a gate or decision authority.
- Add Python worker capability negotiation, private worker-identity handling, project-memory resolution and catalog evaluation, plus extensive parity evidence, receipts, documentation and tests.

## Findings

### Blocking
Nothing found.

### Suggestion
Nothing found.

### Nitpick
- **`adapters/dsh/index.js:2326`, `:2743–2744`, `:3025`, `:3138`** — `turnSteerState` retains one entry per session ID for the life of the plugin. It is populated when a turn is steered and deleted only when a later `pre-step` observes the `__no_turn__` key; session-end/disposal paths do not delete the entry. Concrete scenario: a long-lived host process serving many short sessions accumulates one small steering record for every session that ever reached enforced turn stopping. The growth is bounded per session but unbounded across sessions. This is low-impact housekeeping, not a correctness or privacy failure.

## Merge-block sentence

Nothing I verified would block a merge; an unresolved correctness or security defect in the reviewed host integration, a reproduced diff-caused test or state-file failure, or a mismatch between the adapter projections and the installed host schema would block it.

## Open questions

- **Forge record scope:** `adapters/dsh/lib/forge_readiness.js:406–420` and `adapters/dsh/index.js:2860–2925` write one `forge-readiness.json` per state root, overwritten on each lead activation. The module explicitly describes this as “one durable record,” so it is consistent with its stated design, but I did not establish whether two concurrent repositories sharing a state root are supposed to retain separate records or whether the doctor intentionally shows only the most recent activation.
- **Unreviewed Python and evidence code:** the Python project-memory resolver, warm transport, worker-identity implementation, catalog evaluator, and parity evidence/witness generators passed the suites but were not line-audited by me; I cannot rule out defects there.
- **Skipped Python coverage:** the run reported one skipped test and one warning whose cause I did not inspect.
- No test failed, so there are no failing tests to classify as pre-existing.

## Coverage boundary and receipt

**Artifact condition.** Worktree HEAD was `190e36526caf76d1824ec861a7e564fb71b0b9e2`, but `git status --porcelain --untracked-files=all` showed tracked modifications to `docs/review/dsh-behavioral-parity-remediation-closure.json` and `.md`. That directory was avoided per instructions. Tests were therefore run in a clone of the worktree’s local repository, remote removed, checked out at `190e36526caf76d1824ec861a7e564fb71b0b9e2`, under `/private/tmp/pact-review-db331ca4/r28/pr64-cold-reviewer/clone`. Its `vendor/pact-plugin` content was populated from the worktree’s local submodule repository at `edfea49920a29789717c31c856e79e591fe76ab4` to match the worktree.

**Node suite — passed.**
- Before: clone HEAD `190e36526caf76d1824ec861a7e564fb71b0b9e2`; clone status empty.
- Command: `env -i … PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/Users/mj/n/bin:/usr/bin:/bin:/usr/sbin:/sbin PYTHONDONTWRITEBYTECODE=1 /Users/mj/n/bin/node --test test/*.test.js`, run from `clone/adapters/dsh`, with isolated `HOME`/XDG/`PACT_HOME`/`DSH_HOME` and `TMPDIR=/private/tmp/pact-review-db331ca4/r28/tmp`.
- Result: **545 tests, 545 passed, 0 failed, 0 skipped, exit 0.**
- After: HEAD unchanged; clone status empty.

**Python suite — passed.**
- Before: clone HEAD `190e36526caf76d1824ec861a7e564fb71b0b9e2`; clone status empty.
- Command: `env -i … PATH=… PYTHONPATH=<clone>/python/src PACT_PLUGIN_ROOT=<clone>/vendor/pact-plugin/pact-plugin PYTHONDONTWRITEBYTECODE=1 /Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests`, run from `clone`, with the same isolated directories and `TMPDIR=/private/tmp/pact-review-db331ca4/r28/tmp`; `CLAUDE_CONFIG_DIR` unset.
- Result: **1550 passed, 1 skipped, 1 warning in 315.18s, exit 0.**
- After: HEAD unchanged; clone status empty. No reproduced status path, so the clone run stands for the diff.

**Paths read.**
- Host bridge: `adapters/dsh/index.js` (guarded session start, pre-execute, turn-stopping, forge call and steering-map sections), `lib/events.js`, `lib/forge_readiness.js` in full, `lib/project-memory-guard.js` lines 1–694 and 1939–2012 plus earlier ownership sections, `lib/state_paths.js` in full, `lib/tasks.js`, `lib/team.js`, `lib/decisions.js` turn-stop/validation sections, `lib/tools.js` normalization and projection sections, and `lib/worker.js` capability/socket sections.
- Python: `adapters/dsh.py`, `cli.py`, `contract/codec.py`, `contract/directives.py`, `engine.py`, `runtime/decode.py`.
- Tests read for replica concerns: `adapters/dsh/test/apply_patch_oracle.test.js` and `python/tests/contract/spec_only_host.py`. The former loads the actual installed patch parser and skips only if unavailable; Node reported zero skips. The latter is explicitly an independent spec-only host double, not a copy of production adapter logic.
- Installed host evidence read only from `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar`: Bash foreground result schema, terminal/job views, and `team_task_*` projection schema. The Bash DTO, terminal foreground DTO, task view and job-kind handling checked were consistent with those installed definitions. No `allowedPatchKinds` claim was relied on.

**Paths not examined / diff hunks unread.**
- `docs/plans/**`, `docs/architecture/**`, `docs/review/**`, team/task/handoff/memory stores and on-disk `CLAUDE.md`: avoided by instruction.
- `docs/evidence/**`, `docs/conformance/**`, `python/tests/fixtures/**`, `tools/parity_evidence/**`, `tools/parity_witnesses/**`: large frozen-evidence and evidence-generation paths; not review-relevant to product behaviour in the available budget.
- `README.md`, `docs/platforms/dsh.md`, `docs/platforms/unsupported.md`, `docs/latency.md`, `docs/roadmap.md`: documentation hunks not line-reviewed.
- `python/src/pact_harness/runtime/project_memory.py`, `runtime/warm.py`, `runtime/worker_identity.py`, `conformance/catalog.py`: function inventory reviewed, but diff hunks not line-audited; residual risk is stated above.
- Remaining sections of `adapters/dsh/index.js`, `lib/decisions.js`, `lib/project-memory-guard.js`, `lib/tasks.js`, `lib/team.js`, `lib/tools.js`, `lib/worker.js`, `lib/tool-catalog.json`, `fixtures/fake_worker.mjs`, `package.json`, and `.gitattributes`: not every hunk was read line-by-line. The main changed paths were prioritized; passing suites exercised the remainder.
- All changed test files other than the two named above were executed but not individually audited for replicas of production logic.
- Python tests beyond the two files: unread line-by-line.

**Commands not run.** No separate lint command exists for this adapter; no mutation probes were needed or performed; no push, merge or branch operations were issued.
