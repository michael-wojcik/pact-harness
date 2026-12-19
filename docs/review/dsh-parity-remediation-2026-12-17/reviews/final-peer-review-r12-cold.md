# Final peer review r12 — cold reviewer (anonymous, diff-only)

Verdict: no confirmed P0, P1, P2, or P3 findings.

## Tested scope
Reviewed tracked origin/main949ea..HEAD44939602 behavior only, using tracked source and private /tmp scratch. No forbidden untracked, evidence, report, task, journal, or teammate content was read.

- adapters/dsh/lib/tools.js: consent projection and descriptor-only snapshots, duplicate-question/answer-ID rejection, global offered-label collision handling, Recommended restoration, custom tagging, native pwsh/bash success normalization, terminal token retirement key selection, task argument/result projection, recipient aliases.
- worker socket preflight/path confinement, project-memory ownership guards and locks, runtime supervision in tools/parity_witnesses/runtime_witness_runner.py: root anchors, revocation, root_group_unverified propagated as non-ok, forced live-root individual-PID fallback, verified-group signalling, normal-exit residual cleanup, advertised limits.
- Final claims and stated limitations in README, docs/platforms/dsh.md, plan Revision14, embedded watchdog policy: no material overclaim or stale-finding found.

## Executed checks
- Node adapters/dsh/test/tool_normalization.test.js: 64 passed, 0 failed, including real pinned-hook tests after exporting pinned vendor gitlink.
- Python test_parity_runtime_witnesses.py -k 'supervisor or round11 or round12 or live_owned_targets': 19 passed, 24 deselected, one third-party warning, 14.83s.
- Independent synthetic supervisor probes: 5/5 passed. Never-anchored live root under forced termination only received individual-PID signalling after empty verified target sets; revoked roots authorized no ownership or direct signal; exited or poll()-raising roots received no fallback signal; normal-exit calls (fallback_root=False) never directly signalled root.

## Environment and limits
macOS, Node v26.13.1, Python 3.14.6; hermetic exported tracked tree. Targeted review/testing, not full suite. Official receipt emission/audit intentionally not inspected/performed; absence of a reported receipt is not proof. Tracked worktree unchanged; private scratch removed.
