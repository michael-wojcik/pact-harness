# Round-21 cold diff-only review (historical after Round-22 tracked changes)

- Reviewer: anonymous general-purpose subagent `agent-16`, completed 2026-12-18 14:46:52 +08:00.
- Reviewed diff: `origin/main...4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d`.
- Verdict: **Blocking findings: none. Suggestions: none. Nitpicks: none.**

## Merge-block sentence

Nothing I confirmed would block a merge; a merge should still be blocked if the unreviewed witness/evidence tooling is relied upon as an independent production guarantee, because this review did not verify that tooling beyond executing the repository test suites.

## Open questions carried by the reviewer

- Actual installed-host integration remains unverified by this review. The Node suite exercises the real installed patch parser read-only and passes, but the reviewer did not drive an actual DSH session through hook dispatch, worker RPC, and project-memory recovery end to end.
- Project-memory race resistance is best-effort at the Node boundary; the code acknowledges point-in-time path inspection. The reviewer found no exploit under the ownership lock and did not establish whether adversarial same-user concurrent symlink substitution is inside the threat model.
- One Python test was skipped; the reviewer did not identify which from output inspected.

## Verification receipts reported by reviewer

- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- HEAD before and after: `4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d`.
- Hermetic Node: 520 passed, 0 skipped, exit 0, 21.9 s; before/after status receipts identical except normal untracked `docs/review/` entries.
- Hermetic Python: 1526 passed, 1 skipped, 1 warning, exit 0, 429.66 s. Warning is installed AnyIO deprecation of a pytest alias. HEAD unchanged; no tracked path changed. Excluded untracked `docs/review/` count increased 311 to 315, not a finding under supplied operational rules.
- No separate lint gate exists; none run.
- Read-only differential probe compared new JS pinned-markdown classifier against vendored Python `_pin_state` over 8000 generated documents with 0 mismatches. Probes/logs only under `/private/tmp/pact-review-db331ca4/r21`; no worktree files edited.

## Scope boundary reported by reviewer

- Read in full or material changed logic: `adapters/dsh/index.js` (guarded session-start path; other changed blocks partially inspected), `lib/decisions.js`, `lib/events.js`, `lib/forge_readiness.js`, `lib/project-memory-guard.js`, `lib/state_paths.js` (containment/writer), `lib/tools.js` (argument normalization and patch parsing), `python/src/pact_harness/engine.py`, `runtime/decode.py`, `contract/directives.py`, `runtime/project_memory.py`, `adapters/dsh/test/apply_patch_oracle.test.js` first 220 lines.
- Not read line-by-line: excluded docs/plans/frozen evidence; broader production modules listed by reviewer including tasks.js, team.js partly, worker.js, catalog, fixtures, other Python modules; tests except oracle excerpt; witness/evidence tooling not independently validated.
- Commands not run: installed-host interactive session, live foreign-session takeover, adversarial concurrent filesystem race, mutation probes against frozen worktree, separate Python targeted reruns.

Historical Round-21 record only; it does not certify any Round-22 source, evidence, or closure.