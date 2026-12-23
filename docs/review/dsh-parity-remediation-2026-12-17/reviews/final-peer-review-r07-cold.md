# Cold diff-only review — final-peer-review-r07-cold

## Scope and verdict

- Reviewed branch `fix/dsh-parity-remediation-2026-12-16` against `origin/main` merge-base `1719b9cd75961d24376b44a4d0e7833355baa6be`; reviewed HEAD `758f0a2b47072c0df20acb6617bd82e69062cc8a`.
- Method: independent reading of the diff and surrounding code/tests, plus isolated execution. I did not read prior review reports, closure files, plans, task/session metadata, or vendor files outside the repository diff. No tracked file was modified.
- **Verdict: NOT APPROVE as-is.** No blocking product correctness or security defect was proven in the changed runtime logic. One blocking test-suite correctness issue remains: newly added Node tests depend on ambient host state and fail in an ordinary environment unless callers supply a special hermetic environment. The two product observations below are nonblocking; one is pre-existing in the touched area.

## Test evidence

- Python suite: **1339 passed, 1 skipped, 1 warning** (291.76s).
- Node suite in ambient environment (`cd adapters/dsh && node --test test/*.test.js`): **458 tests, 453 passed, 5 failed** (`/tmp/phr-node-tests.log`).
- Full Node suite with isolated environment:
  `env -u CLAUDE_CONFIG_DIR TMPDIR=/tmp GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 node --test test/*.test.js`
  → **458 passed, 0 failed** (20.6s; `/tmp/phr-node-hermetic-full.log`).
- The contrast isolates all five failures to test environment dependence, not to the production paths those tests exercise.

## Blocking finding

### B-01 — New Node tests are not hermetic; default suite fails on a normal host

**Where:** `adapters/dsh/test/harvest_root.test.js:38-40`; `adapters/dsh/test/project_memory_guard.test.js:652-653`; `adapters/dsh/test/project_memory_integration.test.js:24-31,437,471,590`.

**Impact:** The new tests report red on the documented default command under ordinary ambient settings, even though product code works. Each failure requires a different hidden environment override. README `README.md:406-412` and `docs/platforms/dsh.md:639-643` disclose these hermetic prerequisites, so this is not a false claim about production behavior; it is nevertheless a real correctness/usability defect in the added tests.

**Proof and corrections — three independent causes:**

1. **Ambient CLAUDE_CONFIG_DIR.** `harvest_root.test.js:38` copies `process.env`; line 40 requires `result.set === true`. In the ambient shell `CLAUDE_CONFIG_DIR=/Users/mj/.pact`. `exportHarvestRoot` at `adapters/dsh/index.js:724-731` deliberately preserves any existing value and returns `{set:false}`, so line 40 fails. Fix: use a controlled copy such as `const env = { ...process.env }; delete env.CLAUDE_CONFIG_DIR;` before line 39 (or pass the minimal explicit env object). Add a separate preservation assertion if desired; production behavior is correct.

2. **Ambient global Git excludes.** `project_memory_guard.test.js:652` runs `git add .` and line 653 commits. Ambient global git config has `core.excludesfile=/Users/mj/.gitignore_global`, which ignores `.claude/`; therefore the fixture `repo/.claude/CLAUDE.md` is never staged and the initial commit fails with status 1. Fix: force-add the fixture (`git add -f .claude/CLAUDE.md`) or make the helper pass `-c core.excludesFile=/dev/null` to every git call (or launch git with an isolated `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_NOSYSTEM=1`). Relying on a developer's global ignore configuration is incorrect for a repository fixture.

3. **Ambient macOS TMPDIR makes scratch socket paths exceed `sun_path`.** `project_memory_integration.test.js:24-31` places the scratch stateRoot under `os.tmpdir()`, which is the long `/var/folders/...` hierarchy on macOS. The worker derives its socket as `<stateRoot>/pact-harness/dsh-<pid>-<n>.sock` (`adapters/dsh/lib/worker.js:53-58`), exceeding the AF_UNIX limit in all three tests that start a real worker. The child exits with `OSError: AF_UNIX path too long` at `python/src/pact_harness/runtime/warm.py:487`, wrapped at `worker.js:213-221` and retried five times. Fix: have the test fixture create a short private root under `/tmp` (for example `fs.mkdtempSync('/tmp/pa-')` after ensuring it is a real directory), cleanup as today, so the test enforces its own portability rather than depending on caller-supplied `TMPDIR`.

## Nonblocking findings / suggestions

### N-01 — Long configured stateRoot yields AF_UNIX failure misclassified as retryable stale tree (pre-existing logic in a touched area)

**Where:** `adapters/dsh/lib/worker.js:53-58,213-221,232-239,342-344`; `python/src/pact_harness/runtime/warm.py:487`.

`socketPathFor` (unchanged from base) unconditionally places the generated socket under any configured stateRoot. The branch adds stricter validation for the parent but no length check or short-runtime fallback. A legitimate long configured stateRoot makes startup impossible on macOS. Additionally, `workerStartFailure` only types JS `StatePathError`; the Python bind `OSError` is wrapped as `staleTree: true`, causing four pointless retries and a misleading diagnostic. Suggest a pre-spawn `sun_path` length check and typed non-retry error, and/or a short private runtime fallback for adapter-derived sockets. This was not introduced by this diff (the old code also retried startup failures), hence nonblocking, but the new tests expose it.

## Areas reviewed without blocking findings

- Strict state/task/team confinement helpers and atomic writes; socket-parent validation and mode preservation.
- Envelope v1/v2 schema validation and JS/Python cross-language agreement; turn_stop decoding, folding, capability negotiation and adapter guidance.
- Tool alias/canonical argument projection, apply_patch conservative single-target recognition, native shell/terminal result flattening, answer encoding.
- Guarded project-memory ownership flow: independent project-scope derivation, resolver RPC provenance checks, locked narrow merge, liveness/ended decisions, baseline coherence, and fail-closed skip/notice paths. I found no concrete privilege escalation or state-bypass path beyond the same-uid path-based race residual that the code and docs explicitly acknowledge.

## Report digest

SHA-256 is computed over this file after writing and reported in the reviewer response.
