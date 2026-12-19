## Cold review — `949ea177…bbaee910`

### What the diff claims to do

Derived from the changed code, tests, and comments alone, the diff is a broad DSH parity remediation. It:

- confines adapter state writes and removals to validated, owned paths; rejects symlinked components and unsafe identifiers; and tightens file and directory permissions;
- changes the task and team mirrors to normalize IDs and dependency references, preserve hook-added task metadata during board rewrites, impose a metadata-depth cap, and avoid mutating unsafe targets;
- extends tool projection, cataloging, `apply_patch` tracking, and turn/interruption normalization;
- adds project-memory resolution and guarded CLAUDE.md updates, worker identity and private-state handling, and warm-request bounds;
- adds extensive Node and Python behavioral tests and parity evidence/closure tooling.

### Findings

**Blocking:** nothing found in the code I inspected that I can support with a concrete failure scenario.

**Suggestion:** nothing found.

**Nitpick:** nothing found.

### Merge-block statement

No merge-blocking defect was established within the reviewed scope. A reproducible failure in the code, a test that writes a new path in the target tree but not in the merge-base tree, or a defect in the substantially unexamined remainder would block a merge; the passing suites are behavioral evidence, not a substitute for that review.

### Open questions

- None about the reviewed behavior.
- During the Python run, the worktree status gained `docs/review/dsh-parity-remediation-2026-12-17/reviews/final-peer-review-r23-architect.md`. It remained present through the later lint run, which made no further status change. This appears to be concurrent outside-run material, not a test-written path or a finding about the diff.

### Tests and checks — receipts

Before the first reported test, worktree HEAD printed `bbaee910c18d324385cd836d1ce56df091cbac52`; status showed only untracked `docs/` material, so no clone was required.

- **Node tests**, from `adapters/dsh`, with the prescribed clean environment and `/Users/mj/n/bin/node --test test/*.test.js`: **exit 0; 524 passed, 0 failed**. Status before and after was identical: 323 untracked `docs/` entries. Log: `/private/tmp/pact-review-db331ca4/r23/node-test.log`.
- **Python tests**, from the repository root, with the prescribed clean environment, `PYTHONDONTWRITEBYTECODE=1`, and `/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests`: **exit 0; 1542 passed, 1 skipped, 1 warning**. Status changed from 323 to 324 untracked `docs/` entries due to the concurrently appearing review document above; no tracked or non-docs path changed. Log: `/private/tmp/pact-review-db331ca4/r23/python-test.log`.
- **Whitespace gate**, from the worktree with `TMPDIR=/private/tmp/pact-review-db331ca4/r23/tmp`, `git diff --check 949ea177dec34659740149205219693d4fe07c9f...bbaee910c18d324385cd836d1ce56df091cbac52`: **exit 0, empty output**. Status before and after was identical at 324 entries.

Both test commands used absolute interpreter paths and the exact clean environment specified in the assignment. No test failed. No clone was needed, because the worktree HEAD and pre-test status met the stated condition.

### Coverage boundary

**Source inspected in retained working context**

- `adapters/dsh/lib/project-memory-guard.js`: targeted ownership, baseline, pin-state, merge, fence, and scope-validation logic.
- `adapters/dsh/lib/tools.js`: targeted `apply_patch` grammar, projected arguments, and enforce/shadow handling.
- `adapters/dsh/lib/tasks.js`: target lines 1–430.
- `adapters/dsh/lib/events.js`: full diff hunk, including interruption classification.
- `adapters/dsh/lib/team.js`: full diff hunk, including identifier validation and confined mirror operations.
- Read-only comparisons against pinned vendored Python session-block, pin-state, and managed-document logic.
- The tests and lint gate above supplied behavioral checks across the wider repository.

**Not examined**

- The diff contains 105 changed files and roughly 56k inserted lines. I did not complete a line-by-line review of the remaining production, test, documentation, or evidence-tooling paths, including the bulk of `adapters/dsh/index.js`, `worker.js`, `decisions.js`, `forge_readiness.js`, Python runtime and contract modules, `tools/parity_evidence/*`, `tools/parity_witnesses/*`, and their tests. Reason: scope and time boundary, not a judgment that they are unrelated to the change.
- I did not read changed documentation, plan, architecture, or review prose as evidence for the diff's claims. Avoided paths were not used to determine behavior.
- I read only portions of several large inspected files; unread hunks in those files were not assessed.
- **Commands not run:** mutation probes, installed-host runtime witnesses, archive/fixture regeneration, evidence verification, or remote CI. Mutation probes were unnecessary because no candidate defect needed confirmation; host witnesses require the installed runtime outside this static review's coverage. No test or lint output files were written to the worktree beyond ignored caches through normal tooling.