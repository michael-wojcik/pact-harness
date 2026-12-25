# PR #69 review — DSH standalone host-tool readiness

> Review of branch `fix/dsh-standalone-compat` @ `7fa37dc722c0fa9a1f17fd12382af2c970b685a9`, base `origin/main` (`d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`). PR: https://github.com/michael-wojcik/pact-harness/pull/69

## Round r01

### Dispatch

| Lane | Gate / review tasks | Reviewer |
|---|---|---|
| Warm — architecture & policy conformance | task-3 / task-4 | rev-architect |
| Warm — test coverage | task-5 / task-8 | rev-test-engineer |
| Warm — implementation correctness | task-6 / task-9 | rev-backend-coder |
| Warm — CI & release policy | task-7 / task-10 | rev-devops-engineer |
| Cold — diff-only | none (anonymous subagent) | agent-1 |

Review parent: task-2.

### Cold report (verbatim)

- agentId: `agent-1`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `7fa37dc722c0fa9a1f17fd12382af2c970b685a9`
  - `{scratch_dir}` = `/tmp/review-cold-69`
  - `{operational_facts}` = "Work from git worktree /Users/mj/Sites/pact-harness. Node 26 is at /Users/mj/n/bin/node; run JS tests from the repo root with `env -u CLAUDE_CONFIG_DIR /Users/mj/n/bin/node --test adapters/dsh/test/wire.test.js` (add /Users/mj/n/bin to PATH if needed). Python 3.14 is at /Users/mj/.pyenv/versions/3.14.6/bin/python3; run Python tests from the repo root with `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <paths>`. `actionlint` is at /opt/homebrew/bin/actionlint. There is no configured lint gate; the test suites are the check. The full Python suite takes about 10 minutes and the full Node suite about 40 seconds; targeted modules are acceptable if you state the scope. origin/main is d1b86366e3f92a543d7fc0eaa7c2b6096ce81185."

Report (verbatim):

🛠️: **Cold review of `7fa37dc722c0fa9a1f17fd12382af2c970b685a9`**

## What the diff claims to do

The diff extends DSH compatibility to `>=0.2.0 <0.4.0-0 || 0.4.0-alpha.1` and bumps the harness to `0.12.2`. It replaces the old `tools.definitions()` projection with `tools.getAll(agent)`, captured after Agent Teams is enabled, so `dsh-activation.json` records the lead’s agent-scoped tool list. It makes `pact doctor` claim to fail closed when that capture is missing or lacks `team_task_create`, `team_task_get`, `team_task_list`, `team_task_update`, `send_message`, `list_agents`, or `wait_agent`. It also updates generated DSH notes, adds focused tests, and adds a real-host workflow matrix for DSH `0.3.0-rc.4`, `0.3.0-rc.5`, and `0.4.0-alpha.1`.

## Findings

### Blocking

**B-1 — Missing, unreadable, or structurally incomplete activation records bypass the new readiness gate.**  
At [python/src/pact_harness/cli.py:1177](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1177>) and [python/src/pact_harness/cli.py:1185-1190](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1185-L1190>), `_dsh_task_tool_readiness_errors()` returns `[]` whenever `activation_payload` is not a dict, `services` is not a dict, or `services.agentTeams` is not literally `True`. JSON parse failures at [python/src/pact_harness/cli.py:1445-1450](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1445-L1450>) leave `activation_payload` as `None` and record `activation_error` only in the diagnostic payload; at [python/src/pact_harness/cli.py:1673-1676](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1673-L1676>) the helper is the only source of readiness errors.

Concrete reproduced scenario: with `PACT_HOME=/tmp/review-cold-69/probe-corrupt` and `dsh-activation.json` containing truncated JSON `{"schemaVersion": 1, "services":`, running `doctor --adapter dsh --json` returned exit code `0` with `errors: []` and `activation: null`. An absent file, `{}`, or a record missing `services` follows the same fail-open paths. This contradicts [docs/platforms/dsh.md:1897-1899](</Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1897-L1899>) and [CHANGELOG.md:9](</Users/mj/Sites/pact-harness/CHANGELOG.md#L9>), which promise that a record without an agent-scoped capture fails as `task tool readiness unverified`. The new tests at [python/tests/test_cli_extra.py:506-655](</Users/mj/Sites/pact-harness/python/tests/test_cli_extra.py#L506-L655>) cover only valid records where `services.agentTeams` is explicitly `true`; none covers an unreadable or incomplete record. The workflow’s extra assertions mitigate this only for that CI lane, not for `pact doctor` users.

### Suggestion

No suggestion-level findings.

### Nitpick

No nitpick-level findings.

## Merge-block sentence

Merge is blocked by **B-1**: the change advertises a fail-closed task-tool readiness gate, but `pact doctor` still reports success when the activation record cannot be read or does not establish that the task board was mounted.

## Open questions

No open questions.

## Coverage boundary

- **Artifact and receipts:** Reviewed `git diff origin/main...7fa37dc722c0fa9a1f17fd12382af2c970b685a9` with `origin/main` at `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`. The worktree started at `7fa37dc7…` with clean status; I made no worktree edits. An untracked `docs/review/pr69-dsh-standalone-host-tools-review.md` appeared from outside the review during the session and is not attributed to the diff.
- **Paths read:** All 18 changed paths had their diff hunks read. Supporting host sources inspected were the installed DSH `0.4.0-alpha.1` `dsh-tools`, `dsh-agent-team`, and subagent-control sources, plus published rc.4/rc.5 source from npm tarballs. No changed path had an unread hunk.
- **Test clone:** Reported commands ran in `/tmp/review-cold-69/target`, a remote-less local clone checked out at `7fa37dc722c0fa9a1f17fd12382af2c970b685a9`; `HEAD` printed that value and `git status --porcelain --untracked-files=all` was empty before and after each reported run.
- **Node tests:** `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` → exit `0`, **583 passed, 0 failed** (`31.9s`). The ambient `CLAUDE_CODE_SESSION_ID` injected by this host was removed because it otherwise makes pre-existing warning-equality assertions see an unrelated environment warning.
- **Python tests:** `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q python/tests/test_cli_extra.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py python/tests/test_event_coverage.py python/tests/test_playbook_dsh_notes.py python/tests/test_release_lane.py` → exit `0`, **621 passed, 1 warning** (`92.15s`). The full Python suite was not run; targeted modules were used per the review instructions.
- **Real-host lane:** Running `tools/orchestration-lane.sh` in the clone against installed DSH `0.4.0-alpha.1` exited `0`; all seven bootstrap/board/roster/marker assertions passed, and the generated activation record had `tools.scope == "agent"` with all seven required tools.
- **Workflow lint:** `/opt/homebrew/bin/actionlint .github/workflows/dsh-host-lane.yml` in the clone → exit `0`.
- **Commands not run:** The GitHub Actions matrix was not executed locally, so the rc.4 and rc.5 real-host jobs remain unverified here; only their package sources were inspected, and the local real-host run used alpha.1. No mutation testing outside `/tmp/review-cold-69` was performed.

## Synthesis

Round r01 end state: the four warm HANDOFFs were accepted (task-4, task-8, task-9, task-10 completed) and the cold report was received. Verdict: **blocked on two findings**.

| ID | Severity | Finding | Sources | Disposition |
|---|---|---|---|---|
| F-01 | blocking | An already-enabled resumed lead misses the four `team_task_*` tools: PACT's capture runs inside its own serial `agent/created` listener before `dsh-tool-agent-team`'s `agent/created` sync, so `tools.getAll(agent)` returns 64 names without the team tools and `pact doctor` false-fails a healthy session. | rev-backend-coder P1 | accepted; fix in PR — recapture after the host's serial `agent/created` dispatch; add async/already-enabled regression and real-host resume witness |
| F-02 | blocking | Readiness gate fails open: an absent, unreadable, non-object, services-less or unknown-`agentTeams` activation record makes doctor exit 0 with `errors: []`, while docs promise a fail-closed readiness verdict. | cold B-1; rev-architect AR-01; rev-test-engineer T-04; rev-backend-coder P3 | accepted; fix in PR — treat an unverifiable dsh record as unverified readiness and pin absent/corrupt/legacy shapes with tests |
| F-03 | suggestion | `tools.getAll(agent)` is the host-native registry view, not the complete model-facing request (web_search/web_fetch/cua_run_code are absent); CHANGELOG/docs overstate "what the model sees". | rev-backend-coder P2 | accepted wording fix; qualify the claim and note catalog-scope limits |
| F-04 | suggestion | The single process-global activation record is overwritten by any root lead; doctor has no session/workspace binding. | rev-backend-coder P2 | future suggestion; pre-existing architecture; document limitation / follow-up |
| F-05 | suggestion | Tests rely on a fake `setEnabled` that mutates the tool list synchronously and have no already-enabled/resumed case. | rev-backend-coder P2; rev-test-engineer T-01 | accepted; tests as part of F-01 |
| F-06 | suggestion | Docs say readiness is enforced "before any work is dispatched"; nothing invokes doctor and dispatch is not gated. | rev-architect AR-02 | accepted; docs fix (on-demand check) |
| F-07 | suggestion | The new `if (captured || teams)` refresh branch (mounted board, empty/throwing capture) has no test. | rev-test-engineer T-02 | accepted; test |
| F-08 | suggestion | `REQUIRED_AGENT_TOOLS` in tests duplicates the production tuple without an equality binding; shrinking the tuple silently weakens doctor. | rev-test-engineer T-03 | accepted; bind and parametrize missing-tool tests |
| F-09 | suggestion | New workflow relies on implicit shallow-clone tag following for the vendor pin. | rev-devops-engineer | accepted; fetch the vendored tag explicitly |
| F-10 | nitpick | `engines.dsh` admits untested future 0.3.x; range is pinned only as literal text with no semver membership / matrix check. | rev-architect AR-03; rev-test-engineer T-05; rev-devops-engineer nitpick | wording adjusted; optional semver guard recorded as future |
| F-11 | nitpick | Old doctor message says "the fallback tools are required", contradicting the no-fallback contract. | rev-architect AR-04 | accepted; wording fix |
| F-12 | nitpick | Dated session prose says capture reads the "agent-scoped definitions view". | rev-architect AR-05 | future suggestion (dated historical prose) |

Open questions carried from the round:

- Post-publish: verify a fresh `DSH_HOME` registry install of `@pact-harness/dsh@0.12.2` on 0.3.0-rc.4, 0.3.0-rc.5 and 0.4.0-alpha.1 without allow-version exemptions.
- Whether `pact doctor --adapter dsh` should return nonzero when a record does not exist for the dsh adapter (F-02 resolves this as "unverified is an error").
- Whether admitting all 0.2.x / 0.3.x prereleases is intended policy versus enumerating only the tested versions.
- Whether PTC-root standalone profiles are in scope for the agent-scoped capture.
- Whether the activation record should eventually be keyed by session/agent instead of one process-global file (F-04).

## Round r02

Verify-only re-review after remediation cycle 1. Scope: `git diff 7fa37dc..2cf402a` (17 files); HEAD `2cf402a9a1980ec1856d84342be12072d598f3d0`; base `origin/main` (`d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`).

### Dispatch

| Lane | Review task | Reviewer |
|---|---|---|
| Warm — architecture & policy conformance | task-15 | rev-architect |
| Warm — test coverage | task-16 | rev-test-engineer |
| Warm — implementation correctness | task-17 | rev-backend-coder |
| Warm — CI & release policy | task-18 | rev-devops-engineer |
| Cold — diff-only | none (anonymous subagent) | agent-2 |

Review parent: task-2.

### Cold report (verbatim)

- agentId: `agent-2`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `2cf402a9a1980ec1856d84342be12072d598f3d0`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r02`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands; also unset DSH_HOME/DSH_SESSION_ID when running the state-contract doctor test. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. The repo has an untracked docs/review/ file (expected, not a finding). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r02/tmp for every test/lint command."

Report (verbatim):

## What this diff claims to do

Derived from the code, comments and tests at `2cf402a` alone:

- Makes the DSH adapter usable against a stock DSH host without CE/preset fallback task tools: `engines.dsh` admits `0.4.0-alpha.1`, `captureToolCatalog` now reads `tools.getAll(agent)` (with `definitions(agent)` retained as a legacy fallback), and `agent/created` enables Agent Teams for the lead before capturing the lead's tool view.
- Handles the resumed, already-enabled lead by recapturing the lead's tool view on a `setImmediate` macrotask, after the host's serial `agent/created` listeners (notably `dsh-tool-agent-team`) have synced `team_task_*` tools into the agent registry; only non-empty agent captures are written, and a mounted board triggers a record refresh even without one.
- Extends `pact doctor` with a fail-closed DSH readiness check (`DshAdapter.required_agent_tools`, `_dsh_task_tool_readiness_errors`): a readable activation record, mounted `agentTeams`, and an `agent`-scoped tool capture naming all seven native tools (`team_task_create/get/list/update`, `send_message`, `list_agents`, `wait_agent`). Missing, unreadable, malformed, global-only or incomplete evidence errors; only `mode == "off"` is exempt. Readiness is on-demand only — no runtime dispatch is gated.
- Adds a real-host GitHub lane for DSH `0.3.0-rc.4`, `0.3.0-rc.5`, `0.4.0-alpha.1`, bumps the release to `0.12.2`, updates playbook/CHANGELOG/docs, adds Node/Python tests (including seven new wire tests and 29 readiness/recapture tests in the ledger pin), and repins the collected-test count to 2441.

## Findings

### Blocking

1. **Existing unmodified doctor contract test now fails in the DSH environment** — [python/tests/test_state_contract.py:399-409](/Users/mj/Sites/pact-harness/python/tests/test_state_contract.py#L399-L409) vs [python/src/pact_harness/cli.py:1188-1193](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1188-L1193).
   - **Scenario:** In a DSH process (`DSH_PROFILE=desktop` is inherited; `detect_adapter()` in [registry.py:51-70](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/registry.py#L51-L70) selects `dsh` from `DSH_SESSION_ID` or `DSH_PROFILE`), the test points `PACT_HOME`/`HOME` at fresh temp directories and runs `cli.main(["doctor", "--json"])`. There is no `dsh-activation.json`, so the new readiness check returns `task tool readiness unverified: no readable DSH activation record was found for this state root; ... -- required tools: list_agents, send_message, team_task_create, team_task_get, team_task_list, team_task_update, wait_agent`, and `doctor` exits `1`. The test asserts `code == 0` and was not updated; the diff seeded activation records into the other legacy doctor tests but missed this one. The same failure hits a DSH terminal user running `pact doctor` before any PACT DSH session has written an activation record.
   - **Reproduced:** same targeted command/interpreter — head clone (`2cf402a`): `1 failed`, exit `1`; clean merge-base clone (`d1b8636`): `1 passed`, exit `0`. Clean status before and after both. Full-suite results below corroborate: this is the only head-only failure.

### Suggestion

2. **The F-07 tests exercise a hand-written replica of `recordActivation` that omits production's write-back, so they assert a state production never reaches** — [adapters/dsh/test/wire.test.js:2270-2296](/Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2270-L2296) vs [adapters/dsh/index.js:301-304](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L301-L304), [adapters/dsh/index.js:3439-3457](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3439-L3457).
   - **Mechanism:** The test stubs `recordActivation` as only `buildActivationExtras(ctx, settings, { tools: deps.activation?.tools })` and pushes the result to `extrasSeen`. Production's `activationExtra()` also does `if (extras.tools) deps.activation = { ...deps.activation, tools: extras.tools }` (line 3445) and writes the result to disk. When a lead view is `empty` or `throwing`, `captureToolCatalog(ctx, lead)` is rejected, but `buildActivationExtras` falls back to the **unscoped** `captureToolCatalog(ctx)` (line 301), which on a mounted tools service returns a non-empty `{scope:'global', names:[...]}`. The handler calls `recordActivation` because `teams` is mounted (lines 2994-2996).
   - **Concrete scenario:** With `agentTeams` and `tools` mounted and `tools.getAll(lead)` returning `[]` or throwing, real `apply()` calls the initial `record()` at line 3458 and again from `agent/created`; after the event `deps.activation.tools` becomes `{scope:'global', names:['bash', ...]}` and that global capture is written to `dsh-activation.json`. The test asserts `deps.activation?.tools === undefined` (lines 2288-2296) and passes only because its stub never assigns `extras.tools`. A probe replaying the production closure verbatim (`$TD/probe-record.mjs`, exit 0) printed `recordsWritten: 2` including the startup record, `afterEmitTools.scope: "global"`, and names `["bash","send_message","team_task_create"]` for both `empty` and `throwing` views, against `testExpectsAfterEmit: "undefined"`.
   - **Impact:** Doctor still fails closed on production's record (it rejects non-`agent` scope at [cli.py:1236-1242](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1236-L1242)), so this is not a merge blocker by itself; but the test gives false confidence and would not catch production writing the wrong scope or the previous capture. The stub should mirror production (assign `extras.tools` back to `deps.activation` and capture the written record), or drive the real `apply()`/`recordActivation` into a temp state root. The same abbreviated stub is used at lines 2144-2152, 2223-2231 and 2272-2281.

3. **DSH platform docs still describe the removed fallback and the old pre-standalone capture sequence** — [docs/platforms/dsh.md:1887-1893](/Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1887-L1893).
   - **Scenario:** With `services.agentTeams: false`, docs say `pact doctor` errors `task board unavailable: agentTeams is not mounted; the G-21 amendment is void and the fallback tools are required` and "resumes the fallback work". The code now emits `task board unavailable: agentTeams is not mounted; PACT provides no fallback task tools (G-21)` ([cli.py:1214-1219](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1214-L1219)), and the CHANGELOG/playbook say nothing registers a fallback. An operator matching the documented error text will not find it in logs. The same paragraph says the capture happens "after `agentTeams.setEnabled` has mounted the team tools"; for a resumed lead that is already enabled, `setEnabled` is not called ([index.js:2968](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L2968)) and the view is either already synced or captured by the deferred macrotask recapture ([index.js:3139-3162](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3139-L3162)). Documentation-only; suggestion to update the quoted message/fallback wording and the capture-ordering sentence.

### Nitpick

4. **`git diff --check` is not clean** — [docs/review/pr69-dsh-standalone-host-tools-review.md:41](/Users/mj/Sites/pact-harness/docs/review/pr69-dsh-standalone-host-tools-review.md#L41) has trailing whitespace. Mechanical check output only; this path is otherwise excluded from the review as inadmissible.

## Merge-block sentence

**Merge-blocking:** the existing unmodified doctor contract test at `python/tests/test_state_contract.py:399-409` fails at `2cf402a` and passes at the merge-base whenever the DSH environment is detected (as it is on a DSH host); it must be updated to seed a valid activation record (or otherwise isolate the environment), or the fail-closed behavior adjusted. Apart from that regression, nothing in this review would block a merge; findings 2–4 are non-blocking.

## Open questions

No substantive open question about the diff remains — the pre-existing failures required to be recorded by the rubric are:

- **Pre-existing under the merge-base and environment-sensitive** (same failing tests with the same command and interpreter in a remote-less clone of the local repo at merge-base `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`):
  - `python/tests/test_claim_matrix.py::test_every_dsh_claim_has_a_row_with_witness_class_and_limit` — its kimi-code `unittest discover` subprocess reports `Ran 104 tests ... FAILED (failures=4, errors=103)` in both head and base.
  - Setup errors `AF_UNIX path too long` in `python/tests/test_warm.py`: `test_warm_output_matches_cold_for_a_hook_with_rich_output`, `test_worker_starts_and_accepts`, `test_worker_evaluates_an_event`, `test_worker_reports_an_invalid_event`, `test_script_outside_the_plugin_root_is_refused`, `test_warm_output_matches_cold_for_a_cheap_hook`.
  - Setup errors (same `AF_UNIX path too long`) in `python/tests/test_parity_boundaries.py`: `test_boundary_mutated_installed_types_fail_parser_even_with_rehashed_fixture`, `test_boundary_ext_evidence_links_a23_absence_without_fabricating_bytes`, `test_boundary_installed_host_contracts_and_worker_controls_validated`, `test_f04_rejects_invented_status_mapping_unmapping_and_timing_overclaims`, `test_boundary_rejects_fabricated_live_reachability_host_concludeTurn_and_bad_pinned_hashes`, `test_boundary_generated_receipts_mirrors_schema_and_honest_limits`, `test_boundary_installed_type_parser_fails_closed_on_missing_or_hash_mismatched_sources`.
  - Command used in both clones: `TMPDIR=$TD/tmp env -u DSH_HOME -u DSH_SESSION_ID -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/Users/mj/n/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q python/tests` (head: `2 failed, 2425 passed, 1 skipped, 1 warning, 13 errors in 409.76s`; base: `1 failed, 2392 passed, 1 skipped, 1 warning, 13 errors in 372.28s`). The extra head failure is `test_state_contract.py::test_doctor_reports_the_contract_payload` — my blocking finding.
- Not settled by executing the real host lane here: actual runtime behavior of the legacy `definitions(agent)` path on `0.2.2-rc.5` and of the deferred recapture on `0.3.0-rc.4/rc.5`; I verified these only by static inspection of the published packages and the installed `0.4.0-alpha.1` sources (see below).

## Coverage boundary

**Receipt / repo state:** `TD=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r02`. Worktree `/Users/mj/Sites/pact-harness` at `2cf402a9a1980ec1856d84342be12072d598f3d0`, clean; all commands wrote only under `$TD` (clones `$TD/clone-2cf402a`, `$TD/clone-base`, `$TD/clone-base-check`, tarball extractions and probes). Reported test/collection/lint commands ran in `$TD/clone-2cf402a` (local clone at `2cf402a`, remote removed, `vendor/pact-plugin` populated) with `git rev-parse HEAD` = `2cf402a...` and `git status --porcelain --untracked-files=all` empty before and after; `$TD/clone-base` and `$TD/clone-base-check` are remote-less clones at merge-base `d1b863...` with the pinned vendor gitlink populated. Base full-suite run transiently created `.parity-evidence-l8-stage-*` files mid-run that were absent at its before/after endpoints, so there is no reproduced path.

**Commands run and results:**
- Node: `TMPDIR=$TD/tmp env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` — exit 0, 884 passed, 0 failed (head clone, clean before/after).
- Changed-area Python pytest selection during review — exit 0, 736 passed (head clone, clean before/after).
- Full Python suite head and base — results above.
- Targeted `pytest -q python/tests/test_state_contract.py::test_doctor_reports_the_contract_payload` with the same PATH/TMPDIR/env/interpreter — head clone: `1 failed`, exit 1, clean before/after; fresh `clone-base-check` at `d1b863...` (vendor populated): `1 passed`, exit 0, clean before/after.
- `pytest --collect-only -q python/tests -p no:cacheprovider` — exit 0, `2441 tests collected in 0.40s`, matching the updated ledger pin.
- `/opt/homebrew/bin/actionlint .github/workflows/dsh-host-lane.yml` — exit 0, no output.
- `git -C $TD/clone-2cf402a diff --check d1b86366e3f92a543d7fc0eaa7c2b6096ce81185...2cf402a9a1980ec1856d84342be12072d598f3d0` — exit 2, only `docs/review/pr69-dsh-standalone-host-tools-review.md:41: trailing whitespace.`
- `$TD/probe-record.mjs` — exit 0; replayed `activationExtra`/`record` verbatim with `wire()` on a fake host to compare with the F-07 test stub.
- Read-only host investigation: extracted the installed `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar` (`0.4.0-alpha.1`) packages `dsh-tools`, `dsh-tool-agent-team`, `dsh-agent-team`, `dsh-agent`, `dsh-tool-subagent*`, `dsh-base`, `dsh-plugin-manager`, `dsh-app-boot`, `dsh-package-manifest`; ran `npm view`/`npm pack` for `0.2.2-rc.5` and `0.3.0-rc.4` packages under `$TD/pkg022`/`$TD/pkg030`; checked `engines.dsh` with npm's bundled semver both plain and `{includePrerelease:true}`. Result: DSH's `evaluatePluginCompatibility` uses `semver.satisfies(version, range, {includePrerelease:true})` ([plugin-compatibility.ts:51-60] extracted from `dsh-app-boot`), under which the new range admits `0.3.0-rc.4/rc.5` and `0.4.0-alpha.1` and rejects `0.4.0-alpha.2`/`0.4.0`/`0.5.0`; the `engines.dsh` change is therefore not a finding. Extracted `0.3.0-rc.4` and `0.2.2-rc.5` sources show the same `getAll`/`AgentToolRegistry` listener/`setEnabled` morphology for rc.4 and only `definitions(scope, toolSet)` with per-tool `when: ({agent}) => enabled(agent)` for rc.5.

**Paths read:** all changed paths' diff hunks except the excluded `docs/review/*` files — [`.github/workflows/dsh-host-lane.yml`](/Users/mj/Sites/pact-harness/.github/workflows/dsh-host-lane.yml), [`CHANGELOG.md`](/Users/mj/Sites/pact-harness/CHANGELOG.md), [`adapters/dsh/index.js`](/Users/mj/Sites/pact-harness/adapters/dsh/index.js) (plus clone lines 236-340, 680-734, 2884-3013, 3380-3489), [`adapters/dsh/package.json`](/Users/mj/Sites/pact-harness/adapters/dsh/package.json), [`adapters/dsh/test/wire.test.js`](/Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js) (plus clone lines 1-129 and 2112-2311), [`docs/platforms/dsh.md`](/Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1878-L1913), [`python/pyproject.toml`](/Users/mj/Sites/pact-harness/python/pyproject.toml), [`python/src/pact_harness/__init__.py`](/Users/mj/Sites/pact-harness/python/src/pact_harness/__init__.py), [`python/src/pact_harness/adapters/dsh.py`](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/dsh.py), [`python/src/pact_harness/cli.py`](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1165-L1252), [`python/src/pact_harness/playbook/compile.py`](/Users/mj/Sites/pact-harness/python/src/pact_harness/playbook/compile.py), [`python/tests/test_cli_extra.py`](/Users/mj/Sites/pact-harness/python/tests/test_cli_extra.py), [`python/tests/test_docs_claims.py`](/Users/mj/Sites/pact-harness/python/tests/test_docs_claims.py), [`python/tests/test_docs_evidence_ledger.py`](/Users/mj/Sites/pact-harness/python/tests/test_docs_evidence_ledger.py), [`python/tests/test_doctor_forge.py`](/Users/mj/Sites/pact-harness/python/tests/test_doctor_forge.py), [`python/tests/test_doctor_github.py`](/Users/mj/Sites/pact-harness/python/tests/test_doctor_github.py), [`python/tests/test_doctor_lifecycle.py`](/Users/mj/Sites/pact-harness/python/tests/test_doctor_lifecycle.py), [`python/tests/test_event_coverage.py`](/Users/mj/Sites/pact-harness/python/tests/test_event_coverage.py), [`python/tests/test_playbook_dsh_notes.py`](/Users/mj/Sites/pact-harness/python/tests/test_playbook_dsh_notes.py), [`python/tests/test_release_lane.py`](/Users/mj/Sites/pact-harness/python/tests/test_release_lane.py). Unmodified context read: [`python/tests/test_state_contract.py:396-414`](/Users/mj/Sites/pact-harness/python/tests/test_state_contract.py#L396-L414), [`python/src/pact_harness/adapters/registry.py:51-70`](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/registry.py#L51-L70), [`tools/orchestration-lane.sh`](/Users/mj/Sites/pact-harness/tools/orchestration-lane.sh) (activation export/PACT_HOME/lane assertions), and the relevant installed/published host sources listed above.

**Changed paths whose diff hunk was not read:** [`docs/review/p8-evidence-ledger.md`](/Users/mj/Sites/pact-harness/docs/review/p8-evidence-ledger.md) and [`docs/review/pr69-dsh-standalone-host-tools-review.md`](/Users/mj/Sites/pact-harness/docs/review/pr69-dsh-standalone-host-tools-review.md) — reason: excluded by the prompt's AVOID-by-path rule as author/reviewer account; not relied on as evidence (only the mechanical whitespace result of `git diff --check` is reported). Every other changed path's diff hunk was read.

**Paths not examined:** `docs/plans/`, `docs/architecture/`, team task directory, handoff files, pact-memory stores, `CLAUDE.md` on disk, the PR/commit messages, and the untracked `docs/review/` file (expected, not a finding). Host extraction was limited to the packages relevant to `getAll`/Agent Teams/compatibility; the remaining ~380 host packages were not inspected.

**Commands not run and why:** the new real-host GitHub lane (`tools/orchestration-lane.sh`, including doctor check against a live DSH session) and the existing lanes for `0.2.2-rc.5`/`0.3.0-rc.4`/`0.3.0-rc.5` were not executed — they require installing and booting pinned DSH hosts with model/network setup and belong to hosted CI; static inspection of their published packages was used instead. No worktree-mutating or remote git commands, test runs inside the original worktree, or `gh` calls were made.

Re-check (verbatim, same-round resume of agent-2):

## B-1 — **Resolved** (does not reproduce at `2cf402a`; the described fail-open code is absent)

The code in the diff already fails closed in every branch B-1 describes as returning `[]`:

- [cli.py:1188-1193](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1188-L1193): when `activation_payload` is not a dict or is marked `{"unreadable": True}`, it returns `task tool readiness unverified: no readable DSH activation record was found for this state root; start or restart a PACT DSH session and re-run 'pact doctor' -- required tools: list_agents, send_message, team_task_create, team_task_get, team_task_list, team_task_update, wait_agent`.
- [cli.py:1199-1205](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1199-L1205): a missing or non-dict `services` block returns `readiness unverified: ... no services block ...`.
- [cli.py:1206-1227](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1206-L1227): missing `agentTeams` returns `does not report services.agentTeams`; `False` returns `task board unavailable: agentTeams is not mounted; PACT provides no fallback task tools (G-21)`; any non-boolean value returns `services.agentTeams observation is not a boolean`.
- The only `[]` paths are the deliberate exact `mode == "off"` exemption ([cli.py:1194-1198](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1194-L1198)), no required tools, or all seven required tools present ([cli.py:1228-1252](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1228-L1252)).

B-1's line references do not match the readiness path at this commit: `cli.py:1177` is a docstring and `cli.py:1185-1190` builds the required-tools tuple and error text — it never returns `[]`. `cli.py:1445-1450` is the Kimi event-coverage fallback, and `cli.py:1673-1676` is claim-matrix warning handling. Activation loading is at [cli.py:1478-1486](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1478-L1486) and the readiness check is invoked at [cli.py:1709-1712](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1709-L1712). Tests already cover the cases B-1 says are missing: absent record (`test_cli_extra.py:741-755`), garbled record (`758-771`), non-object records (`774-788`), absent `services` (`791-814`), and incomplete/non-boolean evidence (`817-842`); even B-1's cited range includes the `agentTeams: false` test at `516-554`.

**Black-box probe** (`$TD/repro-b1.py`, 16 cases, run in clean `clone-2cf402a` at `2cf402a`, status clean before/after):

| Record state | `doctor --adapter dsh --json` result |
|---|---|
| absent | exit `1`, `readiness unverified: no readable DSH activation record ...` |
| truncated JSON `{"schemaVersion": 1, "services":` | exit `1`, same readiness error; `activation: null`, `activation_error` set |
| `[]` / `null` | exit `1`, same readiness error |
| `{}` or missing `services` | exit `1`, `... no services block ...` |
| `services: {}` | exit `1`, `... does not report services.agentTeams ...` |
| `services: {"agentTeams": "true"}` or `null` | exit `1`, `... observation is not a boolean ...` |
| `services: {"agentTeams": false}` | exit `1`, `task board unavailable: agentTeams is not mounted; PACT provides no fallback task tools (G-21)` |
| no `tools` block | exit `1`, `... has no agent-scoped tool capture ...` |
| `tools.scope == "global"` | exit `1`, `... scope is 'global' instead of 'agent' ...` |
| missing `team_task_create` | exit `1`, `task tool readiness failed: ... missing required host tool(s): team_task_create ...` |
| all seven required names, scope `agent` | exit `0`, `errors: []` |
| exact `mode: "off"` with no other evidence | exit `0`, `errors: []` (deliberate exemption) |

The `required_agent_tools` vocabulary is present at [dsh.py:98-106](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/dsh.py#L98-L106); base `d1b863` has no `_dsh_task_tool_readiness_errors` definition. B-1 therefore does not apply to `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185...2cf402a9a1980ec1856d84342be12072d598f3d0`.

## New issues found in this review

### Blocking

1. **Existing `test_state_contract.py` test fails only with the diff — missing activation record now makes `doctor --json` exit 1.**  
   [test_state_contract.py:399-414](/Users/mj/Sites/pact-harness/python/tests/test_state_contract.py#L399-L414) sets fresh `PACT_HOME` and `HOME`, clears `PACT_TEST_MEMORY_DIR`, calls `cli.main(["doctor", "--json"])` and asserts `code == 0` at line 409. The test file is unmodified by the diff. In an environment where `detect_adapter()` selects `dsh` (here inherited `DSH_PROFILE=desktop`; [registry.py:51-70](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/registry.py#L51-L70)), the new gate at `cli.py:1188-1193` reports `task tool readiness unverified: no readable DSH activation record ...` and doctor returns `1`.  
   **Concrete failure:** running `pytest` on a DSH-configured developer/CI host fails `test_doctor_reports_the_contract_payload` even though the base commit passes.  
   **Fresh receipt** (same interpreter, env, `TMPDIR=$TD/tmp`, `-p no:cacheprovider`):
   - `clone-2cf402a` (`2cf402a`): `python3 -m pytest -q python/tests/test_state_contract.py::test_doctor_reports_the_contract_payload` → **1 failed, 1 warning in 2.09s**, exit `1`; status clean before/after.
   - `clone-base-check` (`d1b863`): same command → **1 passed, 1 warning in 0.32s**, exit `0`; status clean before/after.
   Fix by isolating the detected adapter in this test or seeding a ready/off activation record, as the new `test_cli_extra.py` helpers do.

### Suggestion

2. **New F-07 wire tests exercise a recording stub that does not match production recording.**  
   [wire.test.js:2270-2296](/Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2270-L2296) supplies a fake `recordActivation` that only reads `deps.activation?.tools` and asserts it stays `undefined` when the lead's `tools.getAll(agent)` view is empty or throws. In production, `recordActivation` at [index.js:3439-3447](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3439-L3447) computes `buildActivationExtras`; [index.js:301-305](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L301-L305) falls back to unscoped `captureToolCatalog(ctx)` when `options.tools` is absent, and line 3445 then writes `{ ...activation, tools: extras.tools }`. The handler's `if (captured || teams)` path ([index.js:2982-3003](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L2982-L3003)) therefore records a `scope: "global"` capture with names `bash`, `send_message`, `team_task_create`, not `undefined`, and records on startup plus deferred pass where the stub expects one record.  
   **Concrete failure/probe:** `$TD/probe-record.mjs` with production closure and mounted fake `agentTeams`/`tools` reports `recordsWritten=2` and `afterEmitTools.scope == "global"` / `afterDeferredTools.scope == "global"` for both empty and throwing agent views, while the new tests assert `records === 1` and `tools === undefined`. This is a test-fidelity defect rather than a fail-open doctor bug, because `cli.py:1237-1242` still rejects non-`agent` scope. Drive the tests through the production recording closure or make the stub mirror line 3445's fallback.

3. **Platform doc still states the retired fallback error and fallback behavior.**  
   [docs/platforms/dsh.md:1886-1893](/Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1886-L1893) says `pact doctor` errors `task board unavailable: agentTeams is not mounted; the G-21 amendment is void and the fallback tools are required` and that this "voids the amendment and resumes the fallback work." The code at [cli.py:1214-1219](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1214-L1219) now emits `task board unavailable: agentTeams is not mounted; PACT provides no fallback task tools (G-21)`, and no fallback exists. Lines 1890-1893 also say the capture happens after `agentTeams.setEnabled` has mounted team tools, but a resumed already-enabled lead skips `setEnabled` ([index.js:2962-2974](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L2962-L2974)) and depends on deferred recapture ([index.js:3139-3162](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3139-L3162)).  
   **Concrete failure:** an operator or test checking the documented error text for the unmounted-board case finds a message the product no longer emits, and the docs promise a fallback the implementation deliberately removed.

### Nitpick

4. `git diff --check d1b863...2cf402a` exits `2` for trailing whitespace at [pr69-dsh-standalone-host-tools-review.md:41](/Users/mj/Sites/pact-harness/docs/review/pr69-dsh-standalone-host-tools-review.md#L41). This is mechanical output only; the file is in the AVOID-by-path set and its prose was not used.

## Merge-block sentence

**Merge-blocking:** the diff makes the existing unmodified test `python/tests/test_state_contract.py::test_doctor_reports_the_contract_payload` fail on `2cf402a` (exit `1`) while it passes at the merge-base `d1b863` (exit `0`) in the same environment; B-1 itself would not block because it does not reproduce.

## Open questions

Pre-existing failures observed identically in the full-suite runs at merge-base and head, therefore **not** findings about this diff (full-suite command: `TMPDIR=$TD/tmp env -u DSH_HOME -u DSH_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID PYTHONPATH=python/src PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q python/tests`, run in `clone-2cf402a` and `clone-base`):

- `python/tests/test_claim_matrix.py::test_every_dsh_claim_has_a_row_with_witness_class_and_limit`
- Errors `AF_UNIX path too long` in `test_warm.py`: `test_warm_output_matches_cold_for_a_hook_with_rich_output`, `test_worker_starts_and_accepts`, `test_worker_evaluates_an_event`, `test_worker_reports_an_invalid_event`, `test_script_outside_the_plugin_root_is_refused`, `test_warm_output_matches_cold_for_a_cheap_hook`.
- Errors `AF_UNIX path too long` in `test_parity_boundaries.py`: `test_boundary_mutated_installed_types_fail_parser_even_with_rehashed_fixture`, `test_boundary_ext_evidence_links_a23_absence_without_fabricating_bytes`, `test_boundary_installed_host_contracts_and_worker_controls_validated`, `test_f04_rejects_invented_status_mapping_unmapping_and_timing_overclaims`, `test_boundary_rejects_fabricated_live_reachability_host_concludeTurn_and_bad_pinned_hashes`, `test_boundary_generated_receipts_mirrors_schema_and_honest_limits`, `test_boundary_installed_type_parser_fails_closed_on_missing_or_hash_mismatched_sources`.

No other open questions.

## Coverage boundary with receipt

- **Worktree state:** `/Users/mj/Sites/pact-harness` HEAD remained `2cf402a9a1980ec1856d84342be12072d598f3d0`, but at re-review time `git status --porcelain --untracked-files=all` showed ` M docs/review/pr69-dsh-standalone-host-tools-review.md` (AVOID-by-path; externally modified, not read, not a finding). Therefore all reported probes/tests were run in the clean remote-less clone `$TD/clone-2cf402a` at `2cf402a`, and the control test in `$TD/clone-base-check` at `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`; each clone's status was empty before and after. Writes were confined to `$TD/repro-b1.py`, `$TD/probe-b1/`, and `$TD/tmp`.
- **Paths/hunks read:** All changed paths' hunks were read except `docs/review/p8-evidence-ledger.md` and `docs/review/pr69-dsh-standalone-host-tools-review.md` — those two hunks were **not read** because they are excluded by the prompt's AVOID-by-path list (prior-review/author-account material); only their path names/stat and the mechanical `git diff --check` output were used. Read hunks: `.github/workflows/dsh-host-lane.yml`, `CHANGELOG.md`, `adapters/dsh/index.js`, `adapters/dsh/package.json`, `adapters/dsh/test/wire.test.js`, `docs/platforms/dsh.md`, `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `python/src/pact_harness/adapters/dsh.py`, `python/src/pact_harness/cli.py`, `python/src/pact_harness/playbook/compile.py`, and the ten test diffs `python/tests/test_cli_extra.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_doctor_forge.py`, `test_doctor_github.py`, `test_doctor_lifecycle.py`, `test_event_coverage.py`, `test_playbook_dsh_notes.py`, `test_release_lane.py`. Supporting reads: installed host sources extracted under `$TD/host`/`$TD/host-extra`, published npm tarballs under `$TD/pkg030` and `$TD/pkg022`, `$TD/clone-2cf402a` source/tests, `$TD/clone-base`/`$TD/clone-base-check`.
- **Not examined:** `docs/plans/`, `docs/architecture/`, `docs/review/` prose, team task directory, handoff files, pact-memory stores, `CLAUDE.md` on disk (AVOID-by-path); PR metadata/comments/commit-message text (barred); unrelated host/runtime code outside the tool-registry and Agent Teams registration path.
- **Commands run and receipts:**
  - `$TD/repro-b1.py` (16 doctor probes) in clean `clone-2cf402a`: harness exit `0`; per-case results above; clone status clean before/after.
  - `pytest -q python/tests/test_state_contract.py::test_doctor_reports_the_contract_payload -p no:cacheprovider`: `clone-2cf402a` → `1 failed, 1 warning in 2.09s`, exit `1`; `clone-base-check` → `1 passed, 1 warning in 0.32s`, exit `0`; both clean before/after.
  - Original review runs: Node `--test adapters/dsh/test/*.test.js` → `884 pass`, exit `0`; targeted Python changed-area selection → `736 passed`, exit `0`; `pytest --collect-only -q python/tests -p no:cacheprovider` → `2441 tests collected`; `actionlint .github/workflows/dsh-host-lane.yml` → exit `0`; full head Python suite → `2 failed, 2425 passed, 1 skipped, 13 errors in 409.76s`, exit `1`; full base Python suite → `1 failed, 2392 passed, 1 skipped, 13 errors in 372.28s`, exit `1`; `git diff --check d1b863...2cf402a` → exit `2`, only `docs/review/pr69-dsh-standalone-host-tools-review.md:41` trailing whitespace. Node and targeted runs were executed in `clone-2cf402a` with the stated node/python absolute paths and `TMPDIR=$TD/tmp`.
- **Commands not run:** The GitHub Actions `dsh-host-lane.yml` job, `tools/orchestration-lane.sh`, and a live installed-DSH session/tool-capture lane were not executed — they require installing the pinned DSH versions (`0.3.0-rc.4`, `0.3.0-rc.5`, `0.4.0-alpha.1`) from npm and running a real host; host claims were checked statically against extracted host source and published tarballs only. `actionlint` was run only on the changed workflow, not every workflow. No push, merge, close, branch-delete, checkout/reset, or worktree mutation was performed.


## Synthesis — round r02

Round r02 end state: the four warm HANDOFFs were accepted (tasks 15, 16, 17, 18 completed) and the cold first-round report plus its valid same-round re-check were received. Verdict: **blocked on one finding**.

| ID | Severity | Finding | Sources | Disposition |
|---|---|---|---|---|
| R02-F-01 | blocking | The unmodified `python/tests/test_state_contract.py::test_doctor_reports_the_contract_payload` fails only with the diff when the environment selects the `dsh` adapter: the new fail-closed readiness gate makes `doctor --json` exit 1 on the missing activation record, while the merge-base passes. | cold r02 blocking 1; cold re-check new blocking 1 | accepted; fix in PR — isolate the detected adapter in the test or seed a ready/off record |
| R02-F-02 | suggestion | The F-07 wire tests drive a hand-written `recordActivation` stub that omits production's write-back: production's `activationExtra()` records an unscoped global capture for empty/throwing agent views, so the tests assert a state production never reaches. | cold r02 suggestion 2; cold re-check suggestion 2 | accepted; fix in PR — drive the production recording closure or mirror its write-back |
| R02-F-03 | suggestion | `docs/platforms/dsh.md:1886-1893` still quotes the retired G-21 error ("fallback tools are required"), says the amendment "resumes the fallback work", and says capture happens after `agentTeams.setEnabled` although an already-enabled resumed lead skips it and depends on deferred recapture. | rev-architect; rev-test-engineer; rev-backend-coder; cold r02 suggestion 3; cold re-check suggestion 3 | accepted; fix in PR |
| R02-F-04 | suggestion | The generated DSH note in `python/src/pact_harness/playbook/compile.py:56-62` attributes the check to `pact doctor` but does not state that readiness is an on-demand check after session start with no runtime invocation or dispatch gate. | rev-architect (AR-02 residual) | accepted; clarify note and pin with a test |
| R02-F-05 | suggestion | The promised real-host resumed-session witness for F-01 is absent; the regression is covered by mocks only. | rev-test-engineer R02-T-02; reviewer open questions | follow-up; no fresh real-host resume run in this round; recorded as residual |
| R02-F-06 | nitpick | `git diff --check d1b863...2cf402a` exits 2 on trailing whitespace at `docs/review/pr69-dsh-standalone-host-tools-review.md:41`, the verbatim r01 cold report's Markdown hard break. | cold r02 nitpick 4; rev-test-engineer R02-T-03 | excluded from fix — the verbatim report is read-only evidence and cannot be edited |

Lead disposition — cold round r01 finding B-1 (synthesized as F-02, **blocking**): **resolved** — the valid same-round cold re-check report above (agent-2) marks B-1 resolved at `2cf402a`; its 16-case black-box probe now exits 1 for absent, truncated, non-object, services-less, non-boolean and missing/global/incomplete evidence, with only the deliberate exact `mode == "off"` exemption and a complete agent-scoped capture passing.

Round r01 blocking findings after round r02 verification:

- F-01 — resolved in code and by the r02 warm verify-only re-review (tasks 15, 16 and 17); the real-host resumed-session witness remains a follow-up (R02-F-05). Cycle state marks its class as closed.
- F-02 — resolved by the valid cold re-check above; cycle state marks its class as closed.

### Open questions and dispositions (round r02)

| Source | Open question | Disposition |
|---|---|---|
| rev-architect | Must the generated `compile.py` DSH note explicitly state that readiness is an on-demand `pact doctor` check after session start, with no runtime invocation or dispatch gate? | accepted — fix in PR as R02-F-04 and pin it in `test_playbook_dsh_notes.py` |
| rev-test-engineer | Does the installed real DSH host register all four `team_task_*` tools synchronously inside its own `agent/created` listener for an already-enabled resumed lead, so the macrotask recapture observes them and doctor reports ready? | deferred — settled only by a fresh real-host resumed-session run; recorded as R02-F-05 |
| rev-test-engineer | Is the real-host resumed witness required before merge or accepted as a recorded follow-up? | ruled — accepted as a recorded follow-up (R02-F-05); not a unit/contract checklist failure |
| rev-test-engineer | Should `docs/platforms/dsh.md:1888-1890` be corrected to quote the actual no-fallback error? | ruled — accepted; fixed in PR as R02-F-03 |
| rev-test-engineer | GitHub Actions matrix jobs on the three lane versions were not executed locally; workflow correctness was checked statically only. | ruled — CI-only; PR checks will settle after the next push |
| rev-backend-coder | Does HEAD produce a complete tools capture and green doctor on a real installed-host resumed session of an already Team-enabled lead? | deferred — same as R02-F-05, needs a fresh real-host resumed run |
| rev-backend-coder | Will the stale `docs/platforms/dsh.md:1886-1890` paragraph be corrected or explicitly deferred? | ruled — accepted; fixed in PR as R02-F-03 |
| rev-devops-engineer | (no open questions) | — |
| cold r02 (first round and re-check) | Pre-existing failures observed identically at merge-base and head: `test_claim_matrix.py::test_every_dsh_claim_has_a_row_with_witness_class_and_limit`; six `test_warm.py` AF_UNIX path-too-long setup errors; seven `test_parity_boundaries.py` AF_UNIX path-too-long setup errors | ruled — pre-existing under the merge-base with the same command/interpreter; not findings about this diff |
| cold r02 (first round) | Actual runtime behaviour of the legacy `definitions(agent)` path on `0.2.2-rc.5` and of the deferred recapture on `0.3.0-rc.4/rc.5` was verified only statically, not by executing the real host lane. | deferred — covered by the existing CI lanes/static inspection; R02-F-05 records the resume witness gap |

Round r01 open questions, dispositions now recorded:

- Post-publish registry install verification on 0.3.0-rc.4/rc.5/0.4.0-alpha.1 — deferred, post-release only.
- Whether `pact doctor --adapter dsh` should return nonzero when a record does not exist — ruled: yes, fail closed; implemented via F-02 and verified by the r02 cold re-check.
- Whether admitting all 0.2.x/0.3.x lines is intended — ruled: wording now states the admitted lines and the exercised versions; optional semver guard recorded as future.
- Whether PTC-root standalone profiles are in scope — deferred; the exercised default native-root profiles are covered.
- Whether the activation record should be keyed by session/agent instead of one process-global file — deferred as future (F-04).

## Round r03

Verify-only re-review after remediation cycle 2. Scope: `git diff 3f53a16..39546fc` (5 files); HEAD `39546fce37c80527b7a5645d811b3a4ff6c6d09c`; base `origin/main` (`d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`).

### Dispatch

| Lane | Review task | Reviewer |
|---|---|---|
| Warm — architecture & policy conformance | task-22 | rev-architect |
| Warm — test coverage | task-23 | rev-test-engineer |
| Warm — implementation correctness | task-24 | rev-backend-coder |
| Warm — CI & release policy | task-25 | rev-devops-engineer |
| Cold — diff-only | none (anonymous subagent) | agent-3 |

Review parent: task-2.

### Cold report (verbatim)

- agentId: `agent-3`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `39546fce37c80527b7a5645d811b3a4ff6c6d09c`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r03`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands. The state_contract doctor test now seeds PACT_ADAPTER=mcp itself. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. docs/review is tracked at this HEAD (no untracked files expected). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r03/tmp for every test/lint command."

Report (verbatim):

## What the diff claims to do

The change claims to make the standalone DSH adapter work on newer DSH releases (issue #68):

- Widen `engines.dsh` and add a CI lane for `0.3.0-rc.4`, `0.3.0-rc.5`, and `0.4.0-alpha.1`.
- Replace the legacy `tools.definitions(agent)` capture with `tools.getAll(agent)`, including a deferred recapture after the host adds its Agent Teams tools.
- Make `pact doctor --adapter dsh` fail closed unless the activation record contains the lead’s agent-scoped tool list with the required board, messaging, and roster tools.
- Update generated DSH notes, platform documentation, changelog, pinned test counts, and tests accordingly.

## Findings

### Blocking

**The new “mode off” readiness exemption is unreachable by the real adapter.**  
[python/src/pact_harness/cli.py:1188](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1188>) returns the missing-record error before the exemption at [python/src/pact_harness/cli.py:1194](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1194>) can run. But the adapter’s off mode returns at [adapters/dsh/index.js:3380](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3380>) before `recordActivation` is installed or called at [adapters/dsh/index.js:3457](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3457>). Consequently, an actual off-mode installation never writes `{"mode":"off"}`, and doctor cannot see the exemption.

Concrete scenario: configure `mode: off` in a fresh PACT state root, start DSH, then run `pact doctor --adapter dsh`. No activation record exists, so doctor reports:

> `task tool readiness unverified: no readable DSH activation record was found for this state root; start or restart a PACT DSH session and re-run`

Restarting cannot help because off mode always returns before writing. This directly contradicts the claim at [docs/platforms/dsh.md:1893](</Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1893>): “Only a record whose mode is exactly `off` is exempt, because off mode returns before … any activation-record write.” The docstring at [python/src/pact_harness/cli.py:1180](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1180>) makes the same contradictory assertion.

The tests mask the defect by hand-writing a record the production adapter never produces:

- [python/tests/test_cli_extra.py:859](</Users/mj/Sites/pact-harness/python/tests/test_cli_extra.py#L859>) uses `write_dsh_activation(state, mode="off", ...)` and expects success.
- [python/tests/test_doctor_lifecycle.py:70](</Users/mj/Sites/pact-harness/python/tests/test_doctor_lifecycle.py#L70>) fabricates `{"schemaVersion": 1, "mode": "off"}` for the static-catalog test.

Calling `_dsh_task_tool_readiness_errors(DshAdapter, None)` returned the missing-record error naming all seven required tools. The fix should make off mode produce an unambiguous exempt state that doctor can actually observe, or remove the claimed record-based exemption and define the expected off-mode behavior without fictional records. Tests should exercise output produced by the real off-mode lifecycle rather than hand-written evidence.

### Suggestion

Nothing found at suggestion severity.

### Nitpick

Nothing found at nitpick severity.

## Merge-block decision

I would block merge until off-mode readiness is made reachable from an actual off-mode run—or the exemption and its contradictory documentation/tests are removed. The rest of the evaluated change showed no merge-blocking defect.

## Open questions

No open question about the blocking finding. Runtime verification of the seven-tool capture on `0.3.0-rc.4` and `0.3.0-rc.5` was not executed locally; I inspected the installed `0.4.0-alpha.1` runtime and confirmed that `tools.getAll(agent)` is the scoped model-tool view and that `agent/created` dispatch is serial. The new CI matrix remains responsible for the two older releases.

## Coverage boundary and receipt

**Worktree.** Reviewed `origin/main...39546fce37c80527b7a5645d811b3a4ff6c6d09c`. The worktree was already at `39546fce37c80527b7a5645d811b3a4ff6c6d09c`, with only an externally modified `docs/review/pr69-dsh-standalone-host-tools-review.md`. Nothing was edited. Because the worktree was not clean apart from an untracked docs directory, reported test runs were made in a clone of the worktree’s local repository under the designated review temp directory, checked out at `39546fce37c80527b7a5645d811b3a4ff6c6d09c`, with `TMPDIR` set as required. Its status was clean before and after each reported run.

**Paths and diff hunks read.** All changed non-excluded paths had their diff hunks read: `.github/workflows/dsh-host-lane.yml`, `CHANGELOG.md`, `adapters/dsh/index.js`, `adapters/dsh/package.json`, `adapters/dsh/test/wire.test.js`, `docs/platforms/dsh.md`, `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `python/src/pact_harness/adapters/dsh.py`, `python/src/pact_harness/cli.py`, `python/src/pact_harness/playbook/compile.py`, and the changed files under `python/tests/`. I also read the relevant surrounding production code in the adapter and doctor, and inspected the installed DSH runtime’s tool-registry, Agent Teams, Cordis event, and plugin-compatibility modules.

**Not examined.** `docs/review/pr69-dsh-standalone-host-tools-review.md` and `docs/review/p8-evidence-ledger.md` were excluded from consideration under the AVOID rule. Vendored hook implementation, unrelated repository code, and DSH `0.3.0-rc.4`/`0.3.0-rc.5` runtime internals were not examined.

**Commands run in the clone.**

- Targeted new JS tests, run with `/Users/mj/n/bin/node --test --test-name-pattern=… adapters/dsh/test/wire.test.js`: **4 tests, 4 passed**, including the live `getAll(scope)` capture and resumed-lead recapture tests.
- `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q python/tests/test_cli_extra.py` after materializing the pinned local vendored submodule in the disposable clone and supplying Node on PATH: **65 passed**.

**Direct probe.** In the worktree, after confirming HEAD and the same pre-existing status, invoking `_dsh_task_tool_readiness_errors(DshAdapter, None)` returned the missing-activation-record error; HEAD and status were unchanged afterward.

**Commands not run.** The full Python suite, the real-host `tools/orchestration-lane.sh` bootstrap, and the GitHub Actions release matrix were not run locally; the latter requires network-installed DSH releases and hosted-runner setup.

### Cold re-check report (verbatim)

- agentId: `agent-3`
- `{base}` = `origin/main`; `{head}` = `39546fce37c80527b7a5645d811b3a4ff6c6d09c`

## Re-review status at `39546fce37c80527b7a5645d811b3a4ff6c6d09c`

### Finding 1 — Existing contract-doctor test fails in a DSH environment: **Resolved**

- [python/tests/test_state_contract.py:408–411](/Users/mj/Sites/pact-harness/python/tests/test_state_contract.py#L408-L411) now pins `PACT_ADAPTER=mcp` before invoking `doctor --json`.
- [registry.py:61–65](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/registry.py#L61-L65) checks explicit `PACT_ADAPTER` before the ambient `DSH_SESSION_ID`/`DSH_PROFILE` selectors, so the test is hermetic.
- I reproduced the previously failing path in the clean clone with both `DSH_PROFILE=desktop` and `DSH_SESSION_ID=ambient-dsh-selector` present: the test passed, exit code `0`.

### Finding 2 — F-07 tests used a replica omitting production’s write-back: **Resolved**

- [adapters/dsh/test/wire.test.js:2065–2088](/Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2065-L2088) now installs `installProductionRecorder`, which mirrors production’s write-back at line 2083, writes through `recordActivation`, and reads the resulting record back from disk.
- The F-07 cases at [adapters/dsh/test/wire.test.js:2263–2307](/Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2263-L2307) now assert the state production actually reaches when the lead view is empty or throwing: the unscoped global capture is stored and written with scope `global`. They no longer assert the impossible `tools === undefined` outcome.
- The relevant production behavior remains at [adapters/dsh/index.js:301–304](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L301-L304) and [adapters/dsh/index.js:3439–3457](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3439-L3457), and the new tests now match it.
- All seven newly added wire tests passed, including both F-07 cases and the assertion that a later unusable view does not replace an already-valid agent-scoped capture.

### Finding 3 — DSH docs still described the removed fallback and old capture sequence: **Resolved**

- [docs/platforms/dsh.md:1886–1904](/Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1886-L1904) now states the actual error text, `PACT provides no fallback task tools (G-21)`, matching [cli.py:1215–1219](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1215-L1219).
- The same docs now correctly explain that an already-enabled resumed lead skips the effective enable await ([index.js:2968](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L2968)) and relies on the deferred macrotask recapture ([index.js:3147–3161](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3147-L3161)).

### Finding 4 — `git diff --check` is not clean: **Not resolved**

- Severity: **nitpick**.
- [docs/review/pr69-dsh-standalone-host-tools-review.md:41](/Users/mj/Sites/pact-harness/docs/review/pr69-dsh-standalone-host-tools-review.md#L41) still has trailing whitespace. The current check also reports trailing whitespace at lines `233`, `234`, `235`, `243`, `244`, `247`, and `248` of that added file.
- Failure scenario: `git diff --check origin/main...39546fce37c80527b7a5645d811b3a4ff6c6d09c` exits `2` with those whitespace diagnostics. This is mechanical only; the path is otherwise excluded from substantive review.

## New issue outside the four checklist items

### Blocking — the `mode == "off"` doctor exemption is unreachable from a real off-mode installation

- [cli.py:1188–1198](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1188-L1198) returns the missing/unreadable-record error before the `activation_payload.get("mode") == "off"` exemption can run.
- A real off-mode run cannot supply such a record: [index.js:3380–3383](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3380-L3383) returns before `deps.recordActivation` and the startup `record()` at [index.js:3448–3457](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3448-L3457). Doctor reads only the on-disk record at [cli.py:1480–1486](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1480-L1486).
- Concrete scenario: configure `mode: off` against a fresh state root, start DSH so the bridge runs its off-mode exit, then run `pact doctor --adapter dsh`. No `dsh-activation.json` exists, so doctor returns exit `1` with `task tool readiness unverified: no readable DSH activation record was found…`. Restarting cannot help because every off-mode start returns before writing.
- This also contradicts [docs/platforms/dsh.md:1893–1895](/Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1893-L1895), which claims off mode is exempt because it returns before writing any record. The tests pass only because they hand-write the unreachable record.

## Merge-block sentence

**Block merge:** the blocking off-mode finding above affects every real off-mode installation and makes its documented readiness exemption impossible; finding 4 alone would not block merge.

## Open questions

No open questions.

## Coverage boundary and receipt

- **Tree:** Worktree HEAD was `39546fce37c80527b7a5645d811b3a4ff6c6d09c`; status showed only an externally modified `docs/review/pr69-dsh-standalone-host-tools-review.md`. I made no edits. Because the worktree was not clean apart from an untracked docs directory, test runs were performed in the clean local clone under the designated review temp directory, checked out at the same commit, with `TMPDIR` set as required.
- **Paths re-read this round:** production off-mode/readiness, activation capture, recorder, and doctor-reader code in [adapters/dsh/index.js](/Users/mj/Sites/pact-harness/adapters/dsh/index.js) and [python/src/pact_harness/cli.py](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py); [python/src/pact_harness/adapters/registry.py](/Users/mj/Sites/pact-harness/python/src/pact_harness/adapters/registry.py); [adapters/dsh/test/wire.test.js:2020–2310](/Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2020-L2310); [python/tests/test_state_contract.py:390–420](/Users/mj/Sites/pact-harness/python/tests/test_state_contract.py#L390-L420); [docs/platforms/dsh.md:1880–1905](/Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1880-L1905).
- **Paths not examined:** `docs/review/` and other AVOID paths were excluded from substantive reading; only the mechanical `git diff --check` diagnostics naming the review file were used. Older DSH `0.3.0-rc.4`/`0.3.0-rc.5` runtimes and the GitHub Actions matrix were not executed locally.
- **Commands and receipts:** All test commands ran in the clone with the specified interpreter and clean status before and after.
  - `DSH_PROFILE=desktop DSH_SESSION_ID=ambient-dsh-selector … python3 -m pytest -q python/tests/test_state_contract.py::test_doctor_reports_the_contract_payload`: **1 passed**, exit `0`.
  - `/Users/mj/n/bin/node --test --test-name-pattern='tool capture reads|agent/created waits for an async|resumed already-enabled|never replaces a valid lead capture|mounted board refreshes' adapters/dsh/test/wire.test.js`: **7 tests, 7 passed, 0 failed**, exit `0`.
  - `git diff --check origin/main...39546fce37c80527b7a5645d811b3a4ff6c6d09c`: exit `2`, trailing-whitespace diagnostics in `docs/review/pr69-dsh-standalone-host-tools-review.md`.
- **Changed-path hunk coverage:** In the first round I read the diff hunks of every changed non-excluded path; this delta pass re-read the changed hunks relevant to findings 1–4 and the off-mode issue. The only changed path whose hunk was not substantively read is `docs/review/pr69-dsh-standalone-host-tools-review.md`, because it is explicitly AVOID; its mechanical whitespace diagnostics are reported above.
- **Not run:** Full JS/Python suites and the hosted CI matrix were not rerun on this delta pass; they are unnecessary to reproduce the listed failures.

## Synthesis — round r03

Round r03 end state: the four warm HANDOFFs were accepted (tasks 22, 23, 24 and 25 completed) and the cold first-round report plus its valid same-round re-check were received; the re-check report is the round's end state. Verdict: **blocked on one new blocking finding**; remediation cycle 2 failed.

| ID | Severity | Finding | Sources | Disposition |
|---|---|---|---|---|
| R03-F-01 | blocking | The `mode: off` readiness exemption is unreachable from a real off-mode installation: `python/src/pact_harness/cli.py:1188-1198` returns the missing/unreadable-record error before the exemption at `:1194` can run, while a real off-mode start returns at `adapters/dsh/index.js:3380-3383` before `deps.recordActivation` and the startup `record()` at `:3448-3457`, so no `dsh-activation.json` is written and `pact doctor --adapter dsh` exits 1 with `task tool readiness unverified: no readable DSH activation record was found…`. The tests mask it by hand-writing the unreachable off record (`python/tests/test_cli_extra.py:859`, `python/tests/test_doctor_lifecycle.py:70`); it contradicts `docs/platforms/dsh.md:1893-1895`. | cold r03 first-round blocking; restated by the re-check as a new-issue blocking | blocking — remediation required |

Lead dispositions for the round r02 cold findings, after the valid same-round cold re-check at `39546fce37c80527b7a5645d811b3a4ff6c6d09c`:

- Lead disposition — cold round r02 finding 1 (blocking; synthesized as R02-F-01): **resolved** — the valid same-round cold re-check (agent-3) marks it resolved: `python/tests/test_state_contract.py:408-411` pins `PACT_ADAPTER=mcp`, `registry.py:61-65` checks the explicit selector before ambient DSH env, and the test passed with `DSH_PROFILE=desktop` and `DSH_SESSION_ID=ambient-dsh-selector` present.
- Lead disposition — cold round r02 finding 2 (suggestion; synthesized as R02-F-02): **resolved** — the valid cold re-check marks it resolved: `installProductionRecorder` at `adapters/dsh/test/wire.test.js:2065-2088` mirrors the write-back and reads the real record; F-07 cases at `:2263-2307` assert production's global capture and pass (7 new wire tests).
- Lead disposition — cold round r02 finding 3 (suggestion; synthesized as R02-F-03): **resolved** — the valid cold re-check marks it resolved: `docs/platforms/dsh.md:1886-1904` now quotes the actual `PACT provides no fallback task tools (G-21)` error and the resumed-lead macrotask recapture.
- Lead disposition — cold round r02 finding 4 (nitpick; synthesized as R02-F-06): **declined** — greedy-fix exclusion: the whitespace is in read-only verbatim evidence in this record (line 41, plus lines 233-248 added by the verbatim r02 reports); editing it would mutate the verbatim record and it has no behavioral effect.

Round r02 findings after round r03 verification:

- R02-F-01 (cold finding 1, blocking) — resolved by the valid cold re-check at `39546fc`.
- R02-F-02 (cold finding 2, suggestion) — resolved by the valid cold re-check at `39546fc`.
- R02-F-03 (cold finding 3, suggestion) — resolved by the valid cold re-check at `39546fc`.
- R02-F-04 (cold finding 4, nitpick) — declined via greedy-fix exclusion above.
- R02-F-05 (suggestion, real-host resumed-session witness) — accepted recorded follow-up; not performed in r03.
- R02-F-06 (nitpick, trailing whitespace) — same finding as R02-F-04; declined via greedy-fix exclusion above.

### Failed cycle and escalation

Remediation cycle 2 failed: its verify-only re-review leaves the blocking finding R03-F-01 open. This is the second failed remediation cycle (cycle 1 failed on R02-F-01; cycle 2 failed on R03-F-01). Per the peer-review protocol, after two failed cycles the review is blocked by a BLOCKER task and escalated via `/PACT:imPACT`; review task task-2 remains `in_progress` until merge-ready or the blocker resolves.

### Open questions and dispositions (round r03)

| Source | Open question | Disposition |
|---|---|---|
| rev-architect | (no open questions) | — |
| rev-test-engineer | Is a fresh real-host resumed-session witness (already Team-enabled lead, installed DSH host, doctor reports ready after recapture) required before merge? The current committed review text rules it an accepted recorded follow-up (R02-F-05). | deferred — accepted as the recorded follow-up R02-F-05; not required before merge, to be closed by a fresh installed-host resumed run |
| rev-backend-coder | Whether the full wire suite is 113/113 with a TMPDIR short enough for the AF_UNIX sun_path limit. | settled — the lead's full Node suite on `39546fc` passed 588 tests, 0 failed (no AF_UNIX failure under the lead's temp dir); the reviewer's mandatory long TMPDIR was the sole cause of the single baseline-identical failure |
| rev-devops-engineer | (no open questions) | — |
| cold r03 first round | Runtime verification of the seven-tool capture on `0.3.0-rc.4` and `0.3.0-rc.5` was not executed locally; the new CI matrix remains responsible for the two older releases. | deferred — CI-only; the `dsh-host-lane` matrix covers those releases after the next push, and local lane runs predate the r02/r03 commits |
| cold r03 re-check | No open questions. | — |


## Round r04

Verify-only re-review after imPACT resolution of R03-F-01 (remediation cycle 3). Scope: `git diff c031afa..771a6d4` (5 files); HEAD `771a6d4c145e4b290a59a83d16074cdf43fd021e`; base `origin/main` (`d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`).

### Dispatch

| Lane | Review task | Reviewer |
|---|---|---|
| Warm — architecture & policy conformance | task-28 | rev-architect |
| Warm — test coverage | task-29 | rev-test-engineer |
| Warm — implementation correctness | task-30 | rev-backend-coder |
| Warm — CI & release policy | task-31 | rev-devops-engineer |
| Cold — diff-only | none (anonymous subagent) | agent-4 |

Review parent: task-2.

### Cold report (verbatim)

- agentId: `agent-4`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `771a6d4c145e4b290a59a83d16074cdf43fd021e`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r04`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands. The state_contract doctor test now seeds PACT_ADAPTER=mcp itself. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. docs/review is tracked at this HEAD (no untracked files expected). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r04/tmp for every test/lint command."

Report (verbatim):

## What the diff claims to do

Derived from the diff at `771a6d4c145e4b290a59a83d16074cdf43fd021e`, the change bumps the harness to `0.12.2` and:

- Captures the lead’s agent-scoped tool registry through `tools.getAll(agent)`, retaining `definitions()` as a legacy fallback (`adapters/dsh/index.js:229-263`).
- Enables Agent Teams before capturing, records whenever a capture lands **or** the board service is mounted, and schedules a deferred recapture after the host’s own `agent/created` listeners finish (`adapters/dsh/index.js:2964-3003`, `adapters/dsh/index.js:3129-3162`).
- Makes on-demand `pact doctor --adapter dsh` fail closed unless an activation record proves a true `services.agentTeams`, an agent-scoped capture, and all seven required host tools (`python/src/pact_harness/cli.py:1165-1249`, `python/src/pact_harness/cli.py:1706-1710`).
- Updates platform notes, documentation, changelog, and adds a CI matrix for DSH `0.3.0-rc.4`, `0.3.0-rc.5`, and `0.4.0-alpha.1` (`.github/workflows/dsh-host-lane.yml`).

The engine range is intentionally `>=0.2.0 <0.4.0-0 || 0.4.0-alpha.1`; DSH evaluates it with `includePrerelease`, so the `0.3.0-rc.*` admission is not a semver defect.

## Findings

### Blocking

Nothing found.

### Suggestions

**S1 — A previously ready activation record survives restarting the same state root in `off` mode, so `doctor` can report task-tool readiness for a disabled install.**

- `adapters/dsh/index.js:3380-3383` returns immediately when `settings.mode === 'off'`, without removing or invalidating the existing `dsh-activation.json`.
- `python/src/pact_harness/cli.py:1477-1481` loads that old record, and `_dsh_task_tool_readiness_errors` (`cli.py:1165-1249`) never checks `mode`, so a complete stale `enforce`/`shadow` record passes.
- **Concrete failure:** run a healthy non-`off` session, producing a record with `services.agentTeams: true`, `tools.scope: "agent"`, and all seven required names. Change the adapter configuration to `mode: off` and restart DSH on the same state root. PACT registers nothing and writes nothing, but `pact doctor --adapter dsh --json` reads the old record and reports readiness as satisfied.
- The new test at `adapters/dsh/test/wire.test.js:718-742` asserts this only on a fresh state root; its stated rationale is that doctor “must never find fictional readiness evidence for an off install,” which does not hold after a prior healthy run. The docs partly disclose the shared last-writer record limitation, but not this false-ready `off`-restart case. Clearing the record on `off` startup or making readiness explicitly reject a record stale relative to a validated mode would close it.

**S2 — The new recapture/order tests exercise a hand-written replica of the production recording closure rather than the closure `apply()` installs.**

- `adapters/dsh/test/wire.test.js:2084-2114` defines `installProductionRecorder`, which independently rebuilds `buildActivationExtras`, the `deps.activation` write-back, and `recordActivation`, then assigns `deps.recordActivation` itself. Tests at `wire.test.js:2137`, `2195`, `2265`, and `2305` rely on this replica for the async-enable, resumed-lead recapture, unusable-later-view, and board-only refresh guarantees.
- The actual closure is `adapters/dsh/index.js:3439-3457`. Apart from one separate real-`apply` wiring test at `wire.test.js:2368-2423`, these tests would stay green if the production closure stopped preserving `deps.activation.tools`, wrote before updating it, swallowed an error differently, or otherwise drifted from the replica. The replica already omits production’s `try/catch` logging around recording.
- This is a test-fidelity weakness, not evidence that production’s current success path is broken. Exporting the closure or driving these cases through `apply()` would make the guarantees attributable to production.

### Nitpick

**N1 — The `captureToolCatalog` comment overstates what the registry view proves.**

- `adapters/dsh/index.js:232-236` says `getAll(agent)` is “the same view the host hands the model before each step.”
- The diff’s own documentation and changelog record that on `0.4.0-alpha.1` the model request carried 70 tools while the registry capture contained 64, excluding extra harness, web, and `cua_run_code` tools (`docs/platforms/dsh.md:1889-1913`). The comment should say it is the host-native tool-registry view and may not enumerate every model-delivered tool.

## Merge-block sentence

Nothing found in this review blocks merging the diff on correctness alone; S1 is the one correctness caveat I would want explicitly accepted or fixed before treating `doctor` readiness as fail-closed.

## Open questions

- Is S1’s stale-record `off`-restart behavior an accepted consequence of the documented shared last-lead-wins record, or a gap to fix? The diff documents the general single-record limitation but also claims no fictional readiness evidence for an `off` install.
- Do the new lane’s `0.3.0-rc.4` and `0.3.0-rc.5` arms pass on GitHub’s Linux/Node 24 runner? I confirmed `0.4.0-alpha.1` locally; the other two matrix arms were not executed here.

## Coverage boundary and receipt

**Repository state.** Reviewed worktree HEAD was `771a6d4c145e4b290a59a83d16074cdf43fd021e`. Its status included an externally modified forbidden path, `docs/review/pr69-dsh-standalone-host-tools-review.md`, so every reported test/lint command was run in a clean local clone at `$R/agent4-clone-771`, where `R=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r04`. The clone had its remote removed, HEAD `771a6d4c145e4b290a59a83d16074cdf43fd021e`, the vendored submodule populated at its exact gitlink, and empty `git status --porcelain --untracked-files=all` before and after each reported command.

**Commands run in the clone.**

| Command | Result |
|---|---|
| `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin TMPDIR=$R/tmp PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q python/tests/test_cli_extra.py -k '<tool-readiness, required-tools, mode/off, and global-off selection>'` | Exit 0; **33 passed, 32 deselected**. Log: `$R/agent4-pytest-tools.log`. |
| `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR TMPDIR=$R/tmp /Users/mj/n/bin/node --test --test-name-pattern='<activation/capture/task-board/off-mode subset>' adapters/dsh/test/wire.test.js` | Exit 0; **25 passed, 0 failed**. Log: `$R/agent4-node-wire-new.log`. |
| `TMPDIR=$R/tmp /opt/homebrew/bin/actionlint .github/workflows/dsh-host-lane.yml` | Exit 0, no diagnostics. |
| `git diff --check d1b86366e3f92a543d7fc0eaa7c2b6096ce81185 HEAD -- . ':(exclude)docs/review/**'` | Exit 0. |

I also executed `tools/orchestration-lane.sh` on the locally installed `0.4.0-alpha.1`: exit 0 with `PACT-OK`, 22 events and tool calls `skill`, `team_task_create`, `pact_agent` (`$R/agent4-lane.log`). Running the doctor against the resulting record with Node on `PATH` gave exit 0 and `errors: []`, `scope: agent`, 31 captured tools (`$R/agent4-doctor-real-node.json`). Warnings were environment/coverage warnings, not readiness failures.

**Diff paths read.** Full reviewed hunks for `.github/workflows/dsh-host-lane.yml`, `CHANGELOG.md`, `adapters/dsh/index.js`, `adapters/dsh/package.json`, `adapters/dsh/test/wire.test.js`, `docs/platforms/dsh.md`, `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `python/src/pact_harness/adapters/dsh.py`, `python/src/pact_harness/cli.py`, and `python/src/pact_harness/playbook/compile.py`.

**Changed paths whose hunks were not fully line-reviewed.**

- `docs/review/p8-evidence-ledger.md` and `docs/review/pr69-dsh-standalone-host-tools-review.md`: excluded by the `AVOID by path` instruction. Incidental fragments appeared in tool output; none were used as review evidence or cited in this report.
- `python/tests/test_cli_extra.py`: reviewed added test names and specific readiness/off-mode assertions; the remaining added lines were not all line-read, judged secondary once production behavior was traced. It was partially executed through the focused test selection.
- `python/tests/test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_doctor_forge.py`, `test_doctor_github.py`, `test_doctor_lifecycle.py`, `test_event_coverage.py`, `test_playbook_dsh_notes.py`, `test_release_lane.py`, `test_state_contract.py`: not fully line-reviewed; judged documentation/adjacent-test coverage after reviewing the production paths, and not executed as part of the reported focused selection.

**Commands not run.** I did not run the entire Python suite, every `adapters/dsh/test/*.test.js` file, or the GitHub Actions matrix for `0.3.0-rc.4`/`0.3.0-rc.5`. The full-suite and other-matrix claims therefore remain unverified; no finding above rests on those unrun checks.

Lead line of correction (r04, imPACT): `{operational_facts}` adds: every changed path outside `docs/review/` is review-relevant for this round and must have its full diff hunk line-read, including every changed test file (for example `python/tests/test_cli_extra.py`, `python/tests/test_doctor_lifecycle.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_doctor_forge.py`, `python/tests/test_doctor_github.py`, `python/tests/test_event_coverage.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_release_lane.py`, `python/tests/test_state_contract.py`). A coverage boundary that names any changed non-`docs/review/` path as only partially read or not line-read makes the report invalid; a path omitted as not review-relevant must be identified and justified. The review record itself (`docs/review/**`) is excluded by AVOID by path and the local modifications to it are expected and not a finding; use the clean `{head}` clone for reported test commands as the prompt provides.

Lead note (r04): this first-round report is a **blocker report** under the Cold Reviewer Lane. Its coverage boundary names changed, review-relevant paths whose hunks were not fully line-read (`python/tests/test_cli_extra.py` partially; `python/tests/test_doctor_lifecycle.py` and eight other changed test files not line-read), so it is not a valid report and the lane is not synthesized clean. imPACT triage entered.

### Cold report — fresh dispatch after imPACT blocker (verbatim)

- agentId: `agent-5`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `771a6d4c145e4b290a59a83d16074cdf43fd021e`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r04`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands. The state_contract doctor test now seeds PACT_ADAPTER=mcp itself. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. docs/review is tracked at this HEAD (no untracked files expected). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r04/tmp for every test/lint command. Every changed path outside `docs/review/` is review-relevant for this round and must have its full diff hunk line-read, including every changed test file (for example `python/tests/test_cli_extra.py`, `python/tests/test_doctor_lifecycle.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_doctor_forge.py`, `python/tests/test_doctor_github.py`, `python/tests/test_event_coverage.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_release_lane.py`, `python/tests/test_state_contract.py`). A coverage boundary that names any changed non-`docs/review/` path as only partially read or not line-read makes the report invalid; a path omitted as not review-relevant must be identified and justified. The review record itself (`docs/review/**`) is excluded by AVOID by path and the local modifications to it are expected and not a finding; use the clean clone at the reviewed HEAD for reported test commands as the prompt provides. The round scratch directory may contain another reviewer's prior clone and probe files; do not rely on or modify those — create your own subdirectories inside it."

Report (verbatim):

**What this diff claims to do (derived from the diff alone).** It is the v0.12.2 standalone-DSH compatibility change: widen `engines.dsh` to admit the 0.2.x/0.3.x lines plus `0.4.0-alpha.1`; switch the bridge's tool capture to the host's agent-scoped `tools.getAll(agent)`, await Agent Teams enablement, defer a second capture to the next macrotask so the host's serial `agent/created` sync can add `team_task_*`, and only record a capture that is non-empty; make `pact doctor --adapter dsh` fail closed unless the activation record shows `services.agentTeams: true` and an agent-scoped capture containing all seven required host tools; rewrite the generated DSH platform notes to say PACT supplies no fallback task/messaging tools and readiness is an on-demand doctor check only; add a real-host GitHub workflow matrix over `0.3.0-rc.4`, `0.3.0-rc.5`, `0.4.0-alpha.1`; and update the tests, version strings, changelog and manual.

## Findings

### Blocking
Nothing found.

### Suggestion
1. **Stale ready record survives an `off`-mode or non-PACT start, so doctor can still report task tools ready for a session that has none.** `adapters/dsh/index.js:3380-3382` returns before installing `deps.recordActivation`/calling `record()` at `adapters/dsh/index.js:3457-3458`, and the doctor side only reads whatever file is present (`python/src/pact_harness/cli.py:1477-1483`, `python/src/pact_harness/cli.py:1706-1709`). Concrete scenario: start a ready shadow-mode DSH session on state root S (the record contains `agentTeams: true` and the seven names); restart with `mode: off`, or with the plugin removed, on the same S. The old record is never overwritten or invalidated, and `PACT_HOME=S python -m pact_harness doctor --adapter dsh --json` still returns exit 0 with no readiness errors even though `docs/platforms/dsh.md:1895-1897` promises off mode offers no PACT task tools. I reproduced the positive doctor result from a real record written by a session that was no longer running (exit 0, `errors: []`, `tools.scope: "agent"`, 31 names). The docs disclose the shared-record/last-lead-wins limitation (`docs/platforms/dsh.md:1911-1913`) but only discuss the missing-record off-mode case. A pid-liveness/freshness check or clearing the record on off-mode start would make the fail-closed claim complete. Severity is suggestion because readiness is advisory only and gates no dispatch.

2. **The four new capture/recapture tests exercise a hand-maintained replica of `apply()`'s recording closure, not `apply()` itself.** `adapters/dsh/test/wire.test.js:2091-2114` (`installProductionRecorder`) reimplements the closure from `adapters/dsh/index.js:3439-3458`. The replica is faithful in the paths asserted today and calls the real `buildActivationExtras`/`recordActivation`, but it omits the initial `record()` that production performs at load and its `try/catch`; the tests at `adapters/dsh/test/wire.test.js:2116-2338` also drive a fake `emit` rather than Cordis serial dispatch. Concrete drift risk: a change to `apply()`'s wiring or to the load-time record (for example the pre-seeded deployment-global capture written before any lead exists) would leave these tests green because they install the recorder directly. Extracting the production recorder into an exported factory used by both `apply()` and the tests would remove the duplication.

### Nitpick
1. **The deferred recapture accepts any non-empty view, including a strictly smaller one.** `adapters/dsh/index.js:3151-3156` only rejects empty/throwing results, then overwrites `deps.activation.tools` and records. If the deferred view is non-empty but transiently reduced to base tools, the earlier complete agent capture is replaced and doctor then reports missing host tools despite the first capture having proved them; this also contradicts the "a later record write never downgrades a richer capture" statement at `docs/platforms/dsh.md:1341-1342`. Requiring the recapture to be a superset (or compare sizes) would make that sentence hold. Low likelihood in the installed host where the sync only adds tools.

**Merge-block sentence.** Nothing in this diff would block a merge on code correctness grounds: the production path and doctor pass end to end on the installed 0.4.0-alpha.1 host and every new test passes; if anything should be resolved or explicitly disclosed first, it is the stale-ready-record case in Suggestion 1 before the manual claims fail-closed readiness without qualification.

## Open questions
- **70-vs-64 measurement context.** `docs/platforms/dsh.md:1907-1910` and `CHANGELOG.md:8` state that on `0.4.0-alpha.1` the model request carried 70 tools against 64 captured. In my real lane run on the installed `0.4.0-alpha.1` the first model request carried 31 tools and the recorded agent-scoped capture also held 31 names, so the numbers are profile/composition-specific and not reproducible from the repository's own lane. The claim is probably from a richer desktop profile, but the docs do not say which composition produced 70/64; qualifying it would help.
- **Older matrix versions not exercised here.** I ran the real lane only against installed `0.4.0-alpha.1` on macOS. `0.3.0-rc.4` and `0.3.0-rc.5` compatibility is asserted by the new workflow and docs but not verified by this review; the workflow cannot be executed locally. I did verify that installed DSH's app-boot compatibility check uses `semver.satisfies(runtimeVersion, range, {includePrerelease: true})`, so the engine range admits the rc versions despite standard prerelease exclusion.
- **Pre-existing/environmental test failures (not findings about the diff).** All were reproduced identically in a clean clone of the worktree's local repository at merge-base `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`.
  - JS command (from each clone root): `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` with `TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r04/agent5/tmp`. The 23 tests failing with `WORKER_SOCKET_PATH_TOO_LONG` / `worker socket path requires … exceeding the AF_UNIX sun_path limit on darwin` in both clones: *a SIGKILLed worker is detected from signalCode and restarted*; *a forced retry cannot write a second handoff (G-50)*; *a post-dispatch worker death is not retried: one dispatch stays one marker*; *a real gate refuses a real force-push through the worker*; *a real gate refuses a staged secret through the worker*; *a real gate refuses a staged terminal force-push through the worker (B2)*; *a respawned worker sees a symbol that exists only in the new tree*; *a set_dependencies write carrying the owner cannot reach the dispatch-variety deny (G-40)*; *a stale startup ping is retried and later evaluations recover*; *a startup timeout is retried and later evaluations recover*; *a suppressed completion is retried once and emits exactly one handoff (G-50)*; *a write whose store discards blocked_by cannot reach the dispatch-variety deny*; *an emitted completion is not retried (G-50)*; *an unchanged tree reuses the warm worker with no respawn*; *concurrent evaluates are serialised: neither call is lost and no gate runs twice*; *stale-served control: a tree swap is refused and a new worker serves it*; *stop() is terminal: in-flight and queued evaluations fail fast with no respawn*; *test_legacy_client_gets_error_not_v2*; *test_new_pair_negotiates_v2*; *the bridged PreToolUse path agrees with the real handoff_ordering_gate (G-39)*; *the worker evaluates a DSH event end to end*; *worker_start_concurrent_callers_share_and_success_is_cached*; *worker_start_rejection_is_cleared_and_repaired_retry_spawns*.
  - Python command (from each clone root): `env PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/Users/mj/n/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin PYTHONPATH=python/src TMPDIR=…/agent5/tmp /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q python/tests`. In both clones the identical 14 IDs fail/error from `OSError: AF_UNIX path too long` under the mandated long `TMPDIR`: `python/tests/test_claim_matrix.py::test_every_dsh_claim_has_a_row_with_witness_class_and_limit` (its `adapters/kimi-code/tests` subprocess reports `FAILED (failures=4, errors=103)` solely from socket bind failures); ERROR at setup of `python/tests/test_warm.py::test_warm_output_matches_cold_for_a_cheap_hook`, `test_script_outside_the_plugin_root_is_refused`, `test_worker_starts_and_accepts`, `test_worker_evaluates_an_event`, `test_worker_reports_an_invalid_event`, `test_warm_output_matches_cold_for_a_hook_with_rich_output`; ERROR at setup of `python/tests/test_parity_boundaries.py::test_boundary_rejects_fabricated_live_reachability_host_concludeTurn_and_bad_pinned_hashes`, `test_boundary_ext_evidence_links_a23_absence_without_fabricating_bytes`, `test_boundary_generated_receipts_mirrors_schema_and_honest_limits`, `test_f04_rejects_invented_status_mapping_unmapping_and_timing_overclaims`, `test_boundary_installed_host_contracts_and_worker_controls_validated`, `test_boundary_mutated_installed_types_fail_parser_even_with_rehashed_fixture`, `test_boundary_installed_type_parser_fails_closed_on_missing_or_hash_mismatched_sources`.

## Coverage boundary
- **Reviewed at `771a6d4c145e4b290a59a83d16074cdf43fd021e`:** every diff hunk against merge-base `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185` for all changed paths outside `docs/review/`: `.github/workflows/dsh-host-lane.yml`, `CHANGELOG.md`, `adapters/dsh/index.js`, `adapters/dsh/package.json`, `adapters/dsh/test/wire.test.js`, `docs/platforms/dsh.md`, `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `python/src/pact_harness/adapters/dsh.py`, `python/src/pact_harness/cli.py`, `python/src/pact_harness/playbook/compile.py`, `python/tests/test_cli_extra.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_doctor_forge.py`, `python/tests/test_doctor_github.py`, `python/tests/test_doctor_lifecycle.py`, `python/tests/test_event_coverage.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_release_lane.py`, `python/tests/test_state_contract.py`. Surrounding production functions in `adapters/dsh/index.js` and `python/src/pact_harness/cli.py` were read in the clone.
- **Not examined / excluded:** `docs/review/p8-evidence-ledger.md` and `docs/review/pr69-dsh-standalone-host-tools-review.md` were excluded by AVOID; the local modification to the latter is expected and not a finding. Planning/architecture docs, task/handoff stores, pact-memory and on-disk `CLAUDE.md` were not used as evidence (incidental grep/diff-check output touching avoided paths was disregarded). Installed DSH runtime sources were inspected only as extracted copies in my scratch directory.
- **Test/lint receipts (every reported run performed in my own clones, never the dirty worktree; `TMPDIR=…/agent5/tmp` throughout):**
  - Full JS suite in `agent5/clone-771`: before HEAD `771a6d4c…`, porcelain lines 0 → after same HEAD, porcelain lines 0; exit 1, `tests 589 pass 566 fail 23`. Merge-base clone `agent5/clone-base`: before HEAD `d1b86366…`, porcelain 0 → after same HEAD, porcelain 0; exit 1, `tests 581 pass 558 fail 23`, same 23 names. All new capture/recapture tests passed.
  - Targeted Python set `pytest -q python/tests/test_docs_evidence_ledger.py python/tests/test_release_lane.py python/tests/test_playbook_dsh_notes.py python/tests/test_event_coverage.py python/tests/test_docs_claims.py python/tests/test_state_contract.py` in `clone-771`: before HEAD `771a6d4c…`, porcelain 0 → after same, porcelain 0; exit 0, `611 passed, 1 warning in 54.56s`.
  - Targeted doctor set `pytest -q python/tests/test_cli_extra.py python/tests/test_doctor_lifecycle.py python/tests/test_doctor_forge.py python/tests/test_doctor_github.py` in `clone-771`: before HEAD `771a6d4c…`, porcelain 0 → after same, porcelain 0; exit 0, `151 passed, 1 warning in 44.70s`.
  - Full `pytest -q python/tests` in `clone-771`: before HEAD `771a6d4c…`, porcelain 0 → after same, porcelain 0; exit 1, `1 failed, 2426 passed, 1 skipped, 6 warnings, 13 errors in 377.56s`. In `clone-base` at `d1b86366…`: porcelain 0 before and after, same HEAD; exit 1, `1 failed, 2392 passed, 1 skipped, 1 warning, 13 errors in 370.23s`; failing/error ID sets identical (34 more passing tests at HEAD).
  - `actionlint .github/workflows/dsh-host-lane.yml`: exit 0, no output, clone clean before/after. `pytest --collect-only -q python/tests -p no:cacheprovider`: `2441 tests collected`, matching the updated `P8_COLLECTED`. `git diff --check d1b86366… 771a6d4c…`: only trailing-whitespace warnings inside the excluded `docs/review/pr69-…` record; none in any reviewed path. `adapters/dsh/index.js` identity verified as 156317 bytes, 3530 lines, sha256 `8c35adfb48e12d2de9dc078033c7a5a662854453fd0b9fcfa3f4101f5371462a`, matching the updated test pins.
- **Real-host probe (supporting evidence, not a repository test command):** ran `tools/orchestration-lane.sh` from `clone-771` with `PACT_ORCH_OUT=…/agent5/lane-out-771`; lane exit 0 (`ok dsh exited 0`, `ok run ended with PACT-OK`, `ok pact-bootstrap skill called`, `ok team task board used`, `ok pact_agent called`, `ok team roster contains secretary`, `ok bootstrap marker written`; `dsh rc=0 events=22 toolCalls=['skill','team_task_create','pact_agent']`). Clone status was clean before and after. The real `dsh-activation.json` recorded `mode: "shadow"`, `services.agentTeams: true`, `tools.scope: "agent"`, 31 names including all seven required tools, zero missing. Replaying the workflow's doctor assertion on that record returned exit 0 with `errors: []` and the same 31 agent-scoped names; its only warnings were the expected py3.14-vs-3.12 notice, ambient profile ambiguity and catalog-drift notes.
- **Commands not run:** no GitHub Actions execution of the new Linux workflow or its three-version matrix; no shellcheck beyond actionlint; no Windows run; no type checker exists in the project config.

### Cold re-check report (verbatim)

## Re-review of Finding 1

**Status: resolved at `771a6d4c145e4b290a59a83d16074cdf43fd021e`.**

- **The unreachable `mode == "off"` exemption is gone.** `python/src/pact_harness/cli.py:1180-1185` now states “No mode label exempts a record”; the readiness function has no `mode` branch at all. A missing or unreadable record returns the error at `python/src/pact_harness/cli.py:1190-1195`; any readable record proceeds directly to the mounted-board and agent-scoped-tool evidence checks at `python/src/pact_harness/cli.py:1196-1249`. `python/src/pact_harness/cli.py:1706-1709` invokes that check for every `adapter == "dsh"` run.
- **The bridge and doctor now agree on real off-mode behavior.** `adapters/dsh/index.js:3380-3382` still returns before `deps.recordActivation = record` / `record()` at `adapters/dsh/index.js:3457-3458`, so a real off-mode start writes no record. The doctor now treats that as the missing-record error instead of expecting a fictional `{"mode":"off"}` file.
- **The documentation claim is corrected.** `docs/platforms/dsh.md:1893-1897` now says there is no mode-label exemption, an off-mode start writes no record, and `pact doctor --adapter dsh` reports the missing-record readiness error on demand. The contradictory “record whose mode is exactly off is exempt” wording is absent.
- **The tests no longer pass by fabricating a successful off record.** `python/tests/test_cli_extra.py:859-877` (`test_doctor_fails_closed_when_a_mode_off_record_lacks_task_board_evidence`) writes `mode="off"` with no evidence and now asserts non-zero exit plus `task tool readiness unverified` / `no services block`. `python/tests/test_doctor_lifecycle.py:70-76` no longer fabricates a record for static-catalog runs; it asserts no activation record exists so readiness fails closed while the catalog still renders.
- **Evidence:** the previously reported clean-clone run of `pytest -q python/tests/test_cli_extra.py python/tests/test_doctor_lifecycle.py python/tests/test_doctor_forge.py python/tests/test_doctor_github.py` at `771a6d4c145e4b290a59a83d16074cdf43fd021e` exited 0 with 151 passed, clone porcelain 0 before and after.

**New issues:** none introduced by this remediation. The stale-ready-record limitation and the test-replica observation from my earlier report are unchanged and remain suggestions, not blockers.

**Merge-block sentence.** Nothing in this diff blocks a merge: Finding 1 is resolved in code, tests and documentation, and the real off-mode path now produces exactly the fail-closed result doctor reports.

**Open questions:** no open questions about Finding 1.

## Coverage boundary
- **Read this round at `771a6d4c145e4b290a59a83d16074cdf43fd021e`:** `python/src/pact_harness/cli.py:1173-1216` and `:1704-1710`, `adapters/dsh/index.js:3378-3384` and `:3455-3459`, `docs/platforms/dsh.md:1890-1902`, `python/tests/test_cli_extra.py:859-886`, `python/tests/test_doctor_lifecycle.py:62-80`, plus a grep of off-mode references in both test files. Worktree HEAD was `771a6d4c145e4b290a59a83d16074cdf43fd021e`; the only worktree status entry is the expected local modification to the excluded `docs/review/pr69-dsh-standalone-host-tools-review.md`. The clean clone `agent5/clone-771` was also at `771a6d4c145e4b290a59a83d16074cdf43fd021e` with porcelain 0 before and after this round's reads.
- **Commands:** no new test or lint commands were run this round; the cited doctor-suite receipt is from the prior round in the same unchanged clean clone. Not run: GitHub Actions Linux matrix, actionlint rerun, or full suite rerun. Not examined: all AVOID paths (`docs/plans/`, `docs/architecture/`, `docs/review/`, task/handoff stores, pact-memory, on-disk `CLAUDE.md`). All changed paths relevant to this finding are named above with the lines read.

## Synthesis — round r04

Round r04 end state: the four warm HANDOFFs were accepted (tasks 28, 29, 30 and 31 completed) and the valid cold first-round report (fresh dispatch agent-5) plus its valid same-round re-check were received. The earlier agent-4 first-round report was a blocker report (coverage boundary) and is not a report of record for validity. Verdict: **no blocking finding; remediation cycle 3 passed**.

| ID | Severity | Finding | Sources | Disposition |
|---|---|---|---|---|
| R04-F-01 | suggestion | A previously ready activation record survives restarting the same state root in `off` mode (or with the plugin absent), so `pact doctor` can report task-tool readiness for a disabled install; off mode returns before any record write and the doctor has no freshness/presence binding. | cold r04 Suggestion 1 | excluded from fixing — greedy-fix exclusion: widely out of scope (record freshness/ownership across mode changes and restarts is the documented single-record design limitation, not the host-tool visibility fix; a real fix needs a record lifecycle/ownership design) |
| R04-F-02 | suggestion | The four new capture/recapture tests drive a hand-maintained replica of `apply()`'s recording closure (`installProductionRecorder`) rather than the closure `apply()` installs; the replica omits production's initial `record()` and `try/catch`. | cold r04 Suggestion 2 | accepted; fix in PR (remediation cycle 4) — make the tests exercise the production recorder |
| R04-F-03 | nitpick | The deferred recapture accepts any non-empty view, including a strictly smaller one, and overwrites a richer capture, contradicting "a later record write never downgrades a richer capture". | cold r04 Nitpick 1 | accepted; fix in PR (remediation cycle 4) — refuse a downgrade in the deferred recapture and pin it |
| R04-F-04 | suggestion | The corrected off-mode exemption prose in `docs/platforms/dsh.md:1893-1897` is not pinned by any test; restoring the old false sentence left all touched and docs suites green. | rev-test-engineer R04-T-01 | accepted; fix in PR (remediation cycle 4) — pin the off-mode docs truth with a focused assertion |

Lead disposition — cold round r03 finding 1 (blocking; synthesized as R03-F-01): **resolved** — the valid same-round cold re-check report above (agent-5) marks Finding 1 resolved at `771a6d4c145e4b290a59a83d16074cdf43fd021e`: the `mode == "off"` readiness exemption is gone from `python/src/pact_harness/cli.py:1180-1249`, off mode still returns before writing any record (`adapters/dsh/index.js:3380-3382`, `:3457-3458`), the docs state no mode-label exemption, and the updated `test_cli_extra.py` / `test_doctor_lifecycle.py` tests assert fail-closed off behaviour; the r04 warm reviewers (tasks 28, 29, 30, 31) all independently verify R03-F-01 addressed with no new blocking finding.

Round r03 blocking findings after round r04 verification:

- R03-F-01 — resolved by the valid cold re-check above; cycle state marks its class as closed ("A documented exact-off readiness exemption cannot be reached by a real off-mode installation, because off mode writes no activation record and the missing-record guard runs before the exemption.").

### Cycle state after round r04

Remediation cycle 3 passed: the verify-only re-review leaves no blocking finding open and raises no finding in a class an earlier cycle closed. The blocking classes closed by earlier cycles are now: (1) the resumed-lead capture-before-host-sync class (F-01), (2) the fail-open missing/unreadable evidence class (F-02), (3) the ambient-environment doctor-contract-test class (R02-F-01), and (4) the unreachable exact-off exemption class (R03-F-01). `remediation_cycle_count` moves to 4 for the greedy minor/future remediation batch (R04-F-02, R04-F-03, R04-F-04); the excluded R04-F-01 is not dispatched.

### Open questions and dispositions (round r04)

| Source | Open question | Disposition |
|---|---|---|
| rev-architect | (no open questions) | — |
| rev-test-engineer | Should R04-T-01 be accepted as an optional follow-up or waived? | accepted — fixed in PR cycle 4 as R04-F-04 |
| rev-backend-coder | (no open questions) | — |
| rev-devops-engineer | (no open questions) | — |
| cold r04 (agent-5 first round) | 70-vs-64 measurement context: docs `:1907-1910` and `CHANGELOG.md:8` state 70 model-delivered vs 64 captured tools on 0.4.0-alpha.1, but the reviewer's lane run measured 31/31; the docs do not say which composition produced 70/64. | deferred — non-blocking documentation-clarity follow-up; the wording is profile-specific and makes no behavioural claim; reviewed measurement from the author's desktop composition stands |
| cold r04 (agent-5 first round) | Older matrix versions not exercised here: only 0.4.0-alpha.1 was run locally; 0.3.0-rc.4 and 0.3.0-rc.5 compatibility is asserted by the workflow and docs, not verified by this review. | deferred — CI-only; the `dsh-host-lane` matrix covers those releases after the next push; DSH app-boot's `includePrerelease` semver check verified |
| cold r04 (agent-5 first round) | Pre-existing / environmental failures observed identically at merge-base and head (23 JS tests via AF_UNIX path length; 1 pytest failure, 1 skip and 13 errors; exact test IDs listed in the report). | ruled — pre-existing/environmental reproduced on a clean base clone with the same command/interpreter; not findings about this diff |
| cold r04 (agent-5 re-check) | No open questions. | — |


Lead disposition — cold round r04 finding 1 (suggestion; synthesized as R04-F-01): **declined** — greedy-fix exclusion: widely out of scope (record freshness/ownership across mode changes and restarts is the documented single-record design limitation, not the host-tool visibility fix; a real fix needs a record lifecycle/ownership design).

## Round r05

Verify-only re-review after cycle-4 remediation fixing cold r04 R04-F-02, R04-F-03 and warm R04-F-04. Scope: `git diff 1f639f6..61cfd27` (3 files: adapters/dsh/index.js, adapters/dsh/test/wire.test.js, python/tests/test_docs_claims.py); HEAD `61cfd27325045d1fce55cadf7cc2c684d83be693`; base `origin/main` (`d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`).

### Dispatch

| Lane | Review task | Reviewer |
|---|---|---|
| Warm — architecture & policy conformance | task-35 | rev-architect |
| Warm — test coverage | task-36 | rev-test-engineer |
| Warm — implementation correctness | task-37 | rev-backend-coder |
| Warm — CI & release policy | task-38 | rev-devops-engineer |
| Cold — diff-only | none (anonymous subagent) | agent-6 |

Review parent: task-2.

### Cold report (verbatim)

- agentId: `agent-6`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `61cfd27325045d1fce55cadf7cc2c684d83be693`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r05`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands. The state_contract doctor test now seeds PACT_ADAPTER=mcp itself. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. docs/review is tracked at this HEAD (no untracked files expected). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r05/tmp for every test/lint command. Lead line of correction (r04, imPACT): `{operational_facts}` adds: every changed path outside `docs/review/` is review-relevant for this round and must have its full diff hunk line-read, including every changed test file (for example `python/tests/test_cli_extra.py`, `python/tests/test_doctor_lifecycle.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_doctor_forge.py`, `python/tests/test_doctor_github.py`, `python/tests/test_event_coverage.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_release_lane.py`, `python/tests/test_state_contract.py`). A coverage boundary that names any changed non-`docs/review/` path as only partially read or not line-read makes the report invalid; a path omitted as not review-relevant must be identified and justified. The review record itself (`docs/review/**`) is excluded by AVOID by path and the local modifications to it are expected and not a finding; use the clean `{head}` clone for reported test commands as the prompt provides."

Report (verbatim):

**What the diff claims to do**

Derived from the diff alone: it repairs the DSH adapter’s activation-record capture for newer hosts, where the agent-scoped tool view must be read with `tools.getAll(agent)` rather than the retired `definitions()` API. It enables Agent Teams before capturing, routes recording through the production activation-recorder closure, and adds a deferred recapture after the host’s later `agent/created` listeners add the `team_task_*` tools. It also keeps a fail-closed DSH doctor readiness check requiring an agent-scoped capture naming all seven native task, messaging and roster tools, while updating host-version constraints, the host-lane workflow, documentation and test-fixture expectations.

## Findings

### Blocking

Nothing found.

### Suggestion

**S-1 — Deferred recovery is rejected when the immediate capture failed and the record still holds the global fallback.**  
[adapters/dsh/index.js:3185–3188](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3185)

The new downgrade guard requires every name in the previous capture to remain in the recaptured agent-scoped view. However, when the immediate capture at [adapters/dsh/index.js:3011–3024](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3011) returns an empty or unavailable view, `deps.activation.tools` remains the unscoped deployment-global fallback recorded at startup. That global capture includes tools outside the lead agent’s structural subset, as the capture contract itself notes at [adapters/dsh/index.js:231–239](/Users/mj/Sites/pact-harness/adapters/dsh/index.js#L231).

Concrete failure scenario, using the names from the diff’s own fixtures: startup records global `['bash', 'pact_agent']`; the immediate lead capture transiently returns `[]` or throws; host synchronization completes and the deferred capture returns the valid agent view `['bash', 'team_task_create', 'team_task_get', 'team_task_list', 'team_task_update', ...]`. The guard rejects it because `pact_agent` is absent, so the record remains `scope: "global"`. The doctor then rejects it at [python/src/pact_harness/cli.py:1236–1242](/Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1236) with “task tool readiness unverified: the tool capture scope is ‘global’ instead of ‘agent’,” even though a usable agent-scoped capture arrived.

Only apply the downgrade guard when the previous capture is already `scope: "agent"`; a valid agent-scoped capture should be allowed to replace the global fallback. Add a test where the immediate view is empty/throwing but the deferred view is valid. This is non-blocking because it requires transient registry unavailability during the immediate read.

### Nitpick

Nothing found.

## Merge-block sentence

Nothing in this diff blocks a merge; a demonstrated regression or breaking defect would, and I found none.

## Open questions

- **Pre-existing failure under the mandated temporary directory:** `the bridged PreToolUse path agrees with the real handoff_ordering_gate (G-39)` fails identically on the diff and merge-base clones because the long mandated `TMPDIR` produces a 131-byte worker socket path exceeding Darwin’s 103-byte limit. It is not a finding about the diff. Command, run first in the clean `61cfd273…` clone and then in a clean `d1b86366…` clone: `TMPDIR=$R/tmp env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/wire.test.js`. Head result: 116 tests, 115 pass, 1 fail. Base result: 106 tests, 105 pass, 1 fail. Both clones remained clean before and after.

## Coverage boundary and receipts

**Paths read:** Every changed path outside `docs/review/` had its full diff hunks line-read:

- `.github/workflows/dsh-host-lane.yml`
- `CHANGELOG.md`
- `adapters/dsh/index.js`
- `adapters/dsh/package.json`
- `adapters/dsh/test/wire.test.js`
- `docs/platforms/dsh.md`
- `python/pyproject.toml`
- `python/src/pact_harness/__init__.py`
- `python/src/pact_harness/adapters/dsh.py`
- `python/src/pact_harness/cli.py`
- `python/src/pact_harness/playbook/compile.py`
- `python/tests/test_cli_extra.py`
- `python/tests/test_docs_claims.py`
- `python/tests/test_docs_evidence_ledger.py`
- `python/tests/test_doctor_forge.py`
- `python/tests/test_doctor_github.py`
- `python/tests/test_doctor_lifecycle.py`
- `python/tests/test_event_coverage.py`
- `python/tests/test_playbook_dsh_notes.py`
- `python/tests/test_release_lane.py`
- `python/tests/test_state_contract.py`

I also read surrounding production and host-package code needed to verify the changed paths, including the installed DeepSeek Harness packages and extracted `0.3.0-rc.4`/`0.3.0-rc.5` DSH packages.

**Paths not examined:** `docs/review/p8-evidence-ledger.md` and `docs/review/pr69-dsh-standalone-host-tools-review.md` — excluded by the prompt’s `AVOID by path` rule. The worktree’s modification to the latter is expected and not a finding.

**Commands not run:** No full-suite JS or Python run is reported; the environment-incomplete JS attempt was discarded. The changed JS test file and all ten changed Python test modules were run. No live GUI DSH session was exercised; the installed host and versioned package behavior were inspected statically. Lint was limited to the changed workflow and non-review diff.

**Receipts — head clone `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r05/head-a6`, HEAD `61cfd27325045d1fce55cadf7cc2c684d83be693`, clean status before and after each run:**

- Changed Python modules, run with `TMPDIR=$R/tmp PATH=/Users/mj/n/bin:/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q` on the ten test files above: **RC 0, 762 passed, 1 warning in 93.66s**.
- Collection-count check: same interpreter/PATH/`TMPDIR` with `-m pytest --collect-only -q python/tests -p no:cacheprovider`: **RC 0, 2441 tests collected**, matching the newly pinned `P8_COLLECTED`.
- Changed wire test: command above with head clone as working directory: **RC 1, 116 tests / 115 pass / 1 fail**; only G-39, classified above as pre-existing.
- `/opt/homebrew/bin/actionlint .github/workflows/dsh-host-lane.yml`: **RC 0**.
- `git diff --check HEAD^...HEAD -- . ':(exclude)docs/review/**'`: **RC 0**.

**Base comparison receipt:** `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r05/base-a6`, HEAD `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185` (`git merge-base origin/main 61cfd273…`), clean before and after the wire command above; same single G-39 failure with the identical socket-length reason.### Cold re-check report — first response, superseded (verbatim)

Lead note (r05): the first re-check message accidentally quoted the superseded agent-4 report texts instead of the valid agent-5 finding texts. The response below is retained for the audit trail; it is not the round's end state. A corrected re-check message followed, and its report is recorded next.

- agentId: `agent-6`

🛠️: **Finding 1 — resolved.**

The tests now drive the production recorder factory rather than rebuilding its logic. [`createActivationRecorder`](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L727-L745>) owns the extras computation, `deps.activation.tools` write-back, `recordActivation` call, and `try/catch` logging; [`apply()`](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3474-L3478>) installs that same factory. [`installCountedActivationRecorder`](</Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2091-L2109>) now calls the exported factory and only wraps it to read back each written record for assertions. The new [recorder failure test](</Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2384-L2405>) also exercises production error handling directly.

**Finding 2 — not resolved; remains a nitpick.**

[adapters/dsh/index.js:234](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L234>) still describes `getAll(agent)` as “the same view the host hands the model before each step.” That contradicts the diff’s own measured evidence at [docs/platforms/dsh.md:1908–1911](</Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1908-L1911>): on `0.4.0-alpha.1`, the model request carried 70 tools while the registry capture contained 64, omitting extra harness, web and `cua_run_code` tools.

**Concrete failure scenario:** a maintainer trusts the comment and treats the 64-name activation capture as the complete model-visible tool set—for example, to diagnose a missing tool or tighten readiness checks. Tools absent from the registry view but delivered by the harness would be falsely classified as unavailable. The comment should say this is the host-native registry view and may not enumerate every model-delivered tool. Documentation-only inaccuracy; no runtime defect.

**New issues:** none found.

**Merge-block sentence:** Nothing blocks a merge; a reproducible runtime regression or false readiness verdict would block, and neither was found. The remaining nitpick is comment accuracy.

**Open questions:** The pre-existing G-39 wire-test failure remains attributable to the mandated long `TMPDIR` exceeding Darwin’s worker-socket path limit. It reproduces identically in clean head and merge-base clones, so it is not a finding about the diff.

**Coverage boundary and receipt:** Verified against `origin/main...61cfd27325045d1fce55cadf7cc2c684d83be693` and the working tree at that HEAD. Inspected the production recorder factory and its `apply()` wiring, all affected wire-test helpers and failure-handling tests, the capture comment, and the conflicting documentation measurement. All non-`docs/review/` changed paths were fully line-read in the preceding pass; `docs/review/**` remains excluded.

Reported runs were in the clean clone at `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r05/head-a6`, HEAD `61cfd27325045d1fce55cadf7cc2c684d83be693`, with clean status before and after:

- Ten changed Python test modules: **762 passed**, 1 warning, 93.66s.
- `adapters/dsh/test/wire.test.js`: **116 tests, 115 passed, 1 failed** — only pre-existing G-39.
- `actionlint .github/workflows/dsh-host-lane.yml`: **RC 0**.
- Non-review `git diff --check`: **RC 0**.

### Cold re-check report — corrected (verbatim)

- agentId: `agent-6`
- `{base}` = `origin/main`; `{head}` = `61cfd27325045d1fce55cadf7cc2c684d83be693`

🛠️: **Finding 1 — resolved.**

The hand-maintained recorder replica has been replaced by an exported production factory. [`createActivationRecorder`](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L727-L745>) computes extras, preserves and writes back `deps.activation.tools`, invokes `recordActivation`, and handles failures. [`apply()`](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3474-L3478>) builds that factory and performs the initial `record()`. [`installCountedActivationRecorder`](</Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2091-L2109>) now invokes the same factory rather than reconstructing it. A direct [production error-handling test](</Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2384-L2405>) covers logging without throwing, and the real-`apply` wiring test remains. The capture tests still use a fake event emitter, so they do not prove Cordis scheduling itself, but the identified recorder-closure drift risk is removed.

**Finding 2 — resolved.**

The deferred recapture no longer accepts every non-empty view. At [adapters/dsh/index.js:3185–3188](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3185-L3188>), it requires every name from the previous capture to remain present before updating `deps.activation.tools` or recording; a strictly smaller view returns without writing. The regression test [`a deferred non-empty smaller tool view never downgrades a richer capture`](</Users/mj/Sites/pact-harness/adapters/dsh/test/wire.test.js#L2244-L2282>) verifies the retained capture and disk record. This aligns with [docs/platforms/dsh.md:1341–1342](</Users/mj/Sites/pact-harness/docs/platforms/dsh.md#L1341-L1342>).

**New issue arising from the Finding 2 guard — suggestion (also reported in my first review as S-1).**

At [adapters/dsh/index.js:3185–3188](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3185-L3188>), the guard compares the deferred agent-scoped view against `deps.activation.tools` even when that previous capture is the deployment-global fallback. If the immediate capture at [adapters/dsh/index.js:3011–3024](</Users/mj/Sites/pact-harness/adapters/dsh/index.js#L3011-L3024>) transiently returned empty or threw, the record still contains the global capture, which includes tools outside the lead agent’s structural subset. A later valid agent view missing any global-only name is then rejected as a “downgrade,” leaving `scope: "global"` and causing the doctor to reject it at [cli.py:1236–1242](</Users/mj/Sites/pact-harness/python/src/pact_harness/cli.py#L1236-L1242>).

Concrete example using the tests’ names: global capture is `['bash', 'pact_agent']`; immediate agent capture fails; deferred agent capture is `['bash', 'team_task_create', ...]`. The guard refuses to replace global because `pact_agent` is absent. Apply the downgrade check only when the previous capture already has `scope: "agent"`, and add a test where an unavailable immediate view recovers to a valid agent view.

**Merge-block sentence:** Nothing blocks a merge; a reproducible runtime regression or false readiness result would block, and neither was found. The remaining suggestion concerns recovery from a transient immediate-capture failure and is non-blocking.

**Open questions:** The pre-existing G-39 wire-test failure still reproduces identically in clean head and merge-base clones solely because the mandated long `TMPDIR` exceeds Darwin’s worker-socket path limit.

**Coverage boundary and receipt:** Rechecked against `origin/main...61cfd27325045d1fce55cadf7cc2c684d83be693`. Inspected the exported recorder factory and its `apply()` install site, the counted test helper and production error-handling test, the deferred guard and its downgrade regression test, and the cited documentation statement. All non-`docs/review/` changed paths were fully line-read in the first pass; `docs/review/**` remains excluded.

Reported runs were at this unchanged HEAD in the clean clone `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r05/head-a6`, clean before and after: changed Python modules **762 passed**; `wire.test.js` **116 tests, 115 passed, 1 failed** (only pre-existing G-39); `actionlint` **RC 0**; non-review `git diff --check` **RC 0**.

## Synthesis — round r05

Round r05 end state: the four warm HANDOFFs were accepted (tasks 35, 36, 37 and 38 completed); the valid cold first-round report (agent-6) and its valid corrected same-round re-check were received. Verdict: **remediation cycle 4 passed — no blocking finding is open; two non-blocking findings are accepted for greedy-fix remediation in cycle 5.**

| ID | Severity | Finding | Sources | Disposition |
|---|---|---|---|---|
| R05-F-01 | suggestion | The R04-F-03 deferred-recapture downgrade guard is scope-blind: when the immediate agent capture was empty or threw and `deps.activation.tools` still holds the deployment-global fallback, a later valid agent-scoped view missing any global-only name is refused as a downgrade; the record stays `scope: "global"` and doctor rejects it as unverified, although a usable agent capture arrived. | rev-backend-coder P2 (their round-local R05-F-01); cold r05 Suggestion S-1; cold r05 re-check new issue | accepted; fix in PR (remediation cycle 5) — apply the downgrade guard only when the previous capture has `scope: "agent"`; add a regression for immediate empty/throw with a global fallback and a narrower valid deferred agent view |
| R05-F-02 | nitpick | `docs/platforms/dsh.md:1903-1906` still promises the deferred recapture “refreshes the record from any non-empty result”, contradicting the new guard `adapters/dsh/index.js:3182-3188` that refuses a strictly smaller non-empty view. | rev-architect (their round-local R05-F-01); canonical id assigned by lead | accepted; fix in PR (remediation cycle 5) — say the record refreshes from a non-empty result only when it includes every previously captured name |

Lead merge line — cold round r05 first-round report Suggestion S-1 and the cold round r05 re-check item “New issue arising from the Finding 2 guard — suggestion” (both at `adapters/dsh/index.js:3185-3188`) describe one finding, synthesized as R05-F-01; one disposition covers both.

Lead disposition — cold round r04 finding 2 (suggestion; synthesized as R04-F-02): **resolved** — the valid r05 cold re-check report (agent-6, corrected report above) marks Finding 1 resolved at `61cfd27325045d1fce55cadf7cc2c684d83be693`: `createActivationRecorder` at `adapters/dsh/index.js:727-745` is installed by `apply()` at `:3474-3478`, and the tests drive it via `installCountedActivationRecorder` at `adapters/dsh/test/wire.test.js:2091-2109`; a production error-handling test also exercises the real path.

Lead disposition — cold round r04 finding 3 (nitpick; synthesized as R04-F-03): **resolved** — the valid r05 cold re-check report (agent-6, corrected report above) marks Finding 2 resolved at `61cfd27325045d1fce55cadf7cc2c684d83be693`: the deferred recapture at `adapters/dsh/index.js:3185-3188` now requires every previously captured name to remain present, and `a deferred non-empty smaller tool view never downgrades a richer capture` at `adapters/dsh/test/wire.test.js:2244-2282` verifies the retained capture and disk record.

### Cycle state after round r05

Remediation cycle 4 passed: the verify-only re-review leaves no blocking finding open and raises no finding in a class an earlier cycle closed. The blocking classes closed by earlier cycles remain: (1) the resumed-lead capture-before-host-sync class (F-01), (2) the fail-open missing/unreadable evidence class (F-02), (3) the ambient-environment doctor-contract-test class (R02-F-01), and (4) the unreachable exact-off exemption class (R03-F-01). `remediation_cycle_count` moves to 5 for the greedy minor/future remediation batch (R05-F-01, R05-F-02).

### Open questions and dispositions (round r05)

| Source | Open question | Disposition |
|---|---|---|
| rev-architect | (no open questions) | — |
| rev-test-engineer | (no open questions) | — |
| rev-backend-coder | Lead adjudication: accept R05-F-01 as blocking P2 and route a minimal R04-F-03 guard scope correction/test, or explicitly record it as non-blocking residual. | accepted as a suggestion (P2 minor), not blocking — the defect needs a transient immediate-capture failure and yields no false readiness verdict or data corruption; routed to cycle 5 as R05-F-01 |
| rev-devops-engineer | (no open questions) | — |
| cold r05 (agent-6 first round) | Pre-existing G-39 wire-test failure under the mandated long `TMPDIR` (socket path limit); reproduced identically on diff and merge-base clones. | ruled — pre-existing/environmental, not a finding about this diff |
| cold r05 (agent-6 corrected re-check) | Same G-39 pre-existing failure question. | ruled — pre-existing/environmental, not a finding about this diff |

## Round r06

Verify-only re-review after cycle-5 remediation fixing R05-F-01 and R05-F-02. Scope: `git diff 61cfd27..85f03c8` excluding `docs/review/**` (4 files: adapters/dsh/index.js, adapters/dsh/test/wire.test.js, docs/platforms/dsh.md, python/tests/test_docs_claims.py); HEAD `85f03c898dd71b4b80b817a91464258f3f05340b`; base `origin/main` (`d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`). r05 reviewed head `61cfd27325045d1fce55cadf7cc2c684d83be693`.

### Dispatch

| Lane | Review task | Reviewer |
|---|---|---|
| Warm — architecture & policy conformance | task-41 | rev-architect |
| Warm — test coverage | task-42 | rev-test-engineer |
| Warm — implementation correctness | task-43 | rev-backend-coder |
| Warm — CI & release policy | task-44 | rev-devops-engineer |
| Cold — diff-only | none (anonymous subagent) | agent-7 |

Review parent: task-2.

### Cold report (verbatim)

- agentId: `agent-7`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `85f03c898dd71b4b80b817a91464258f3f05340b`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands. The state_contract doctor test now seeds PACT_ADAPTER=mcp itself. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. docs/review is tracked at this HEAD (no untracked files expected). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp for every test/lint command. Lead line of correction (r04, imPACT): `{operational_facts}` adds: every changed path outside `docs/review/` is review-relevant for this round and must have its full diff hunk line-read, including every changed test file (for example `python/tests/test_cli_extra.py`, `python/tests/test_doctor_lifecycle.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_doctor_forge.py`, `python/tests/test_doctor_github.py`, `python/tests/test_event_coverage.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_release_lane.py`, `python/tests/test_state_contract.py`). A coverage boundary that names any changed non-`docs/review/` path as only partially read or not line-read makes the report invalid; a path omitted as not review-relevant must be identified and justified. The review record itself (`docs/review/**`) is excluded by AVOID by path and the local modifications to it are expected and not a finding; use the clean `85f03c898dd71b4b80b817a91464258f3f05340b` clone for reported test commands as the prompt provides."

Report (verbatim): pending.

Lead note (r06): the first-round cold dispatch, agent-7, returned no report (subagent service failure: HTTP 502). Under "No report or an invalid one", one fresh cold dispatch follows as agent-8 with the placeholder values below.

### Cold report — fresh dispatch after no report (verbatim)

- agentId: `agent-8`
- placeholders:
  - `{worktree}` = `/Users/mj/Sites/pact-harness`
  - `{base}` = `origin/main`
  - `{head}` = `85f03c898dd71b4b80b817a91464258f3f05340b`
  - `{scratch_dir}` = `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06`
  - `{operational_facts}` = "Use /Users/mj/n/bin/node (v26) for JS tests: run from the repo root `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (unset those env vars; an inherited live PACT session id can break wire.test.js). Python: `PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q <files>` (pytest 9.2 is installed there; no venv needed). For doctor subprocess tests, make sure PATH does not include the `~/.pyenv/shims` directory (its python3.12 shim is broken): use `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` for those commands. The state_contract doctor test now seeds PACT_ADAPTER=mcp itself. actionlint is at /opt/homebrew/bin/actionlint for .github/workflows; there is no project lint/typecheck config; `git diff --check` is useful. docs/review is tracked at this HEAD (no untracked files expected). Use TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp for every test/lint command. Lead line of correction (r04, imPACT): every changed path outside `docs/review/` is review-relevant for this round and must have its full diff hunk line-read, including every changed test file (for example `python/tests/test_cli_extra.py`, `python/tests/test_doctor_lifecycle.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_doctor_forge.py`, `python/tests/test_doctor_github.py`, `python/tests/test_event_coverage.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_release_lane.py`, `python/tests/test_state_contract.py`). A coverage boundary that names any changed non-`docs/review/` path as only partially read or not line-read makes the report invalid; a path omitted as not review-relevant must be identified and justified. The review record itself (`docs/review/**`) is excluded by AVOID by path and the local modifications to it are expected and not a finding; use the clean `85f03c898dd71b4b80b817a91464258f3f05340b` clone for reported test commands as the prompt provides."

Report (verbatim):

## What the diff claims to do

From the diff alone, this change (version 0.12.2) claims to make standalone PACT on DeepSeek Harness rely on host-native Agent Teams tools rather than bridge-emulated ones:

- **Prefer an agent-scoped tool-registry capture.** `adapters/dsh/index.js` switches `captureToolCatalog` from the deployment-global `tools.definitions()` view to `tools.getAll(agent)`, retaining the old view only as a legacy fallback.
- **Handle asynchronous Agent Teams activation.** When enabling Agent Teams was required, the lead records an immediate capture and a deferred macrotask capture after the host's synchronous `agent/created` listener has installed the `team_task_*` tools. An already-agent-scoped capture is never replaced by a smaller or empty/throwing later view; a valid agent-scoped view may replace a global fallback.
- **Fail doctor closed.** `python/src/pact_harness/cli.py` and `DshAdapter.required_agent_tools` make `pact doctor --adapter dsh` reject absent/unreadable activation evidence, unproven or unmounted Agent Teams, missing or global-only captures, and captures lacking any of seven native tools: `team_task_create`, `team_task_get`, `team_task_list`, `team_task_update`, `send_message`, `list_agents`, or `wait_agent`.
- **Align documentation and generated playbook notes.** The diff documents the native vocabulary, on-demand nature of doctor, agent-scoped registry limitations, and recapture behavior.
- **Add coverage and a CI lane.** `adapters/dsh/test/wire.test.js` adds twelve tests for capture/recapture cases, and a GitHub Actions workflow exercises pinned DSH releases with the orchestration lane and doctor readiness assertions.

## Findings

### Blocking

None found.

### Suggestion

None found.

### Nitpick

- **`adapters/dsh/index.js:231-234` — the new comment overstates what `getAll(agent)` returns.** It says the agent-scoped capture is “the same view the host hands the model before each step.” The documentation added at `docs/platforms/dsh.md:1910-1914` explicitly records the measured counterexample: on `0.4.0-alpha.1`, the model request carried 70 tools while the registry capture contained 64, omitting harness, web, and `cua_run_code` tools. A maintainer relying on the comment could therefore diagnose a normal omission as capture drift, or weaken the doctor check while trying to make the registry match the request. Reword it to say this is the host tool-registry view reachable from the agent, which may omit tools supplied outside that registry. This is documentation-only and does not affect runtime behavior.

**Merge-block sentence:** Nothing in this diff blocks a merge; the sole finding is a comment-accuracy nitpick, and every failing Node test reproduced identically at the merge-base.

## Open questions

The complete Node suites expose 23 failures. Each listed test fails with the same command, interpreter, and environment in the target clone at `85f03c898dd71b4b80b817a91464258f3f05340b` and in the base clone at `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`; they are pre-existing under the review rules, not findings about this diff.

- **Command:** `env -u CLAUDE_CONFIG_DIR -u CLAUDE_CODE_SESSION_ID -u PACT_SESSION_ID -u PACT_PROJECT_DIR TMPDIR=/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/Users/mj/n/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js`
- **Target clone:** 593 tests, 570 passed, 23 failed.
- **Base clone:** 581 tests, 558 passed, 23 failed. The twelve newly added tests all pass in the target run.
- **Pre-existing failing tests:** `a write whose store discards blocked_by cannot reach the dispatch-variety deny`; `a set_dependencies write carrying the owner cannot reach the dispatch-variety deny (G-40)`; `a suppressed completion is retried once and emits exactly one handoff (G-50)`; `an emitted completion is not retried (G-50)`; `a forced retry cannot write a second handoff (G-50)`; `the bridged PreToolUse path agrees with the real handoff_ordering_gate (G-39)`; `the worker evaluates a DSH event end to end`; `a real gate refuses a real force-push through the worker`; `a real gate refuses a staged secret through the worker`; `a real gate refuses a staged terminal force-push through the worker (B2)`; `test_new_pair_negotiates_v2`; `test_legacy_client_gets_error_not_v2`; `worker_start_rejection_is_cleared_and_repaired_retry_spawns`; `worker_start_concurrent_callers_share_and_success_is_cached`; `stale-served control: a tree swap is refused and a new worker serves it`; `a respawned worker sees a symbol that exists only in the new tree`; `an unchanged tree reuses the warm worker with no respawn`; `a post-dispatch worker death is not retried: one dispatch stays one marker`; `stop() is terminal: in-flight and queued evaluations fail fast with no respawn`; `a stale startup ping is retried and later evaluations recover`; `a startup timeout is retried and later evaluations recover`; `concurrent evaluates are serialised: neither call is lost and no gate runs twice`; `a SIGKILLed worker is detected from signalCode and restarted`.

No other open questions.

## Coverage boundary

**Receipt**

- All test commands ran in the target clone at `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp/clone-85f`, checked out at `85f03c898dd71b4b80b817a91464258f3f05340b`. Its `git rev-parse HEAD` was that commit and `git status --porcelain --untracked-files=all` was empty before and after every final run.
- The main worktree was transiently on `main` after the harness restart; after the lead restored it, it was at `85f03c898dd71b4b80b817a91464258f3f05340b`. No reported result came from the transient worktree.
- The base clone is `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp/clone-base` at `d1b86366e3f92a543d7fc0eaa7c2b6096ce81185`, clean before and after the Node run.
- `TMPDIR` was set to `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp` for every test and lint command; no `--basetemp` was passed.

**Tests and lint run**

- The full Node command above produced the target/base counts and pre-existing failures listed under open questions.
- Targeted Python command: `env TMPDIR=<scratch>/tmp PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest -q` over the ten changed Python test files. Result: **753 passed, 9 failed**. All nine failures were because that sanitized PATH omitted the installed Node binary.
- Re-running those exact nine test nodeids with PATH `/Users/mj/.pyenv/versions/3.14.6/bin:/Users/mj/n/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` and the same TMPDIR/PYTHONPATH/interpreter produced **9 passed** in 3.03s. Thus all 762 collected checks over the ten changed test files pass with the required Node binary on PATH.
- `/opt/homebrew/bin/actionlint <target>/.github/workflows/dsh-host-lane.yml`: exit 0.
- `git diff --check d1b86366e3f92a543d7fc0eaa7c2b6096ce81185..HEAD -- . ':!docs/review'` in the target clone: exit 0.

**Changed paths whose diff hunks were read**

Every changed non-`docs/review/` path was line-read across its full diff hunk:

- `.github/workflows/dsh-host-lane.yml`
- `CHANGELOG.md`
- `adapters/dsh/index.js`
- `adapters/dsh/package.json`
- `adapters/dsh/test/wire.test.js`
- `docs/platforms/dsh.md`
- `python/pyproject.toml`
- `python/src/pact_harness/__init__.py`
- `python/src/pact_harness/adapters/dsh.py`
- `python/src/pact_harness/cli.py`
- `python/src/pact_harness/playbook/compile.py`
- `python/tests/test_cli_extra.py`
- `python/tests/test_docs_claims.py`
- `python/tests/test_docs_evidence_ledger.py`
- `python/tests/test_doctor_forge.py`
- `python/tests/test_doctor_github.py`
- `python/tests/test_doctor_lifecycle.py`
- `python/tests/test_event_coverage.py`
- `python/tests/test_playbook_dsh_notes.py`
- `python/tests/test_release_lane.py`
- `python/tests/test_state_contract.py`

**Paths excluded or not examined**

- `docs/review/**` was not read or used: excluded by the prompt’s AVOID-by-path rule. Its local modifications and the review record are intentionally outside this report.
- Other avoided planning, architecture, review, task, handoff, memory-store, and `CLAUDE.md` paths were not examined.

**Commands not run**

- The real multi-version DSH CI lane was not executed locally because it requires installing the pinned published DSH packages and running the matrix on the CI runner. Its YAML was statically checked with `actionlint`; the changed JavaScript and Python behavior was exercised through the target and base clones above.
- A full Python-suite attempt was interrupted by the harness restart and produced no final result; it is not relied on or reported as passing or failing. The complete targeted Python set over all ten changed test files was run to completion instead.

### Cold re-check report (verbatim)

- agentId: `agent-8`

## Re-review checklist

### S-1 — resolved

**Original finding:** the deferred downgrade guard rejected a valid narrower agent-scoped capture when the previous record was still the deployment-global fallback.

**Resolution:** `adapters/dsh/index.js:3188-3195` now restricts the name-superset guard to prior captures that are already agent-scoped:

```js
const priorTools = deps.activation?.tools;
if (
  priorTools?.scope === 'agent' &&
  Array.isArray(priorTools.names) &&
  !priorTools.names.every((name) => names.includes(name))
) {
  return;
}
```

A global fallback has `scope: "global"`, so it cannot trigger this branch. A valid, non-empty deferred agent capture replaces the fallback and is written through `deps.recordActivation()` at lines 3196-3197.

**Regression coverage:** `adapters/dsh/test/wire.test.js:2288-2337` covers both transient immediate-capture failures (`'empty'` and `'throwing'`). Its global fixture contains global-only names (`deployment_only`, `pact_agent`) absent from the narrower recovered agent view. It asserts that the deferred pass replaces the activation record and writes `scope: "agent"` with the recovered names. Both parameterized cases passed in the target-clone test run:

- `✔ a deferred narrower agent view replaces the global fallback (immediate empty, R05-F-01)`
- `✔ a deferred narrower agent view replaces the global fallback (immediate throwing, R05-F-01)`

The duplicate checklist entry describing the same guard behavior is likewise **resolved** for the same reason.

### New issues

None found. The fix is confined to the guard condition and preserves the existing refusal of narrower views when the prior capture is already `scope: "agent"`.

**Merge-block sentence:** Nothing blocks a merge; S-1 is resolved in code and covered by passing tests for both empty and throwing immediate captures.

**Open questions:** no open questions.

## Coverage boundary

**Receipt**

- Inspected the target clone `/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-review-3a7852fb/r06/tmp/clone-85f` at `85f03c898dd71b4b80b817a91464258f3f05340b`; `git status --porcelain --untracked-files=all` was empty.
- Confirmed the main worktree is restored to `85f03c898dd71b4b80b817a91464258f3f05340b`; its only local modification is the expected, excluded `docs/review/pr69-dsh-standalone-host-tools-review.md`.
- Read the full relevant diff hunk for the deferred guard at `adapters/dsh/index.js:3180-3198`, the regression tests at `adapters/dsh/test/wire.test.js:2284-2338`, and confirmed both passing test cases in the saved target-clone Node test output from this same HEAD.

**Paths examined this re-review**

- `adapters/dsh/index.js`
- `adapters/dsh/test/wire.test.js`

**Paths not examined**

- `docs/review/**` remains excluded by AVOID-by-path. No other non-review path changed relative to the previously reviewed full coverage.

**Commands not run**

- No new mutation or test command was needed for this re-review: the target and base full Node runs already completed at the same target HEAD, with the two new recovery cases passing. The real multi-release DSH CI matrix was not executed locally for the reasons given in the original report.

## Synthesis — round r06

Round r06 end state: the four warm HANDOFFs were accepted (tasks 41, 42, 43 and 44 completed); the valid cold first-round report (agent-8) and its valid same-round re-check were received. Verdict: **remediation cycle 5 passed — no blocking finding is open; one non-blocking nitpick is accepted and fixed in the follow-up commit on this branch.**

| ID | Severity | Finding | Sources | Disposition |
|---|---|---|---|---|
| R06-F-01 | nitpick | The `captureToolCatalog` comment at `adapters/dsh/index.js:231-234` called `getAll(agent)` “the same view the host hands the model before each step”, while the diff's own measurement records 70 model-visible tools versus 64 registry-captured names on DSH 0.4.0-alpha.1 (registry capture omits harness/web/Computer Use tools). | cold r06 first-round report (agent-8), Nitpick N-1 | accepted; fixed by lead in this follow-up commit by correcting the comment text and refreshing the three `adapters/dsh/index.js` identity pins in `python/tests/test_docs_claims.py` (comment-only change; no executable behavior change) |

Lead merge line — cold r06 first-round report Nitpick N-1 is R06-F-01. After the follow-up commit, the comment no longer claims that the registry view equals the model-visible tool set.

Lead disposition — cold round r05 finding S-1 (suggestion; synthesized as R05-F-01): **resolved** — the valid r06 cold re-check report (agent-8, above) marks S-1 resolved at `85f03c898dd71b4b80b817a91464258f3f05340b`: the downgrade guard at `adapters/dsh/index.js:3188-3195` now applies only when `priorTools?.scope === 'agent'` and the non-empty deferred agent view, including the narrower recovery cases at `adapters/dsh/test/wire.test.js:2288-2337`, replaces the global fallback and is recorded. Its duplicate checklist entry (the re-check's new issue arising from the guard) is resolved by the same code.

### Cycle state after round r06

Remediation cycle 5 passed: the verify-only re-review leaves no blocking finding open and raises no finding in a class an earlier cycle closed. The four blocking classes closed by earlier cycles remain as recorded after round r05. The only r06 finding is the non-blocking nitpick R06-F-01, fixed by the lead's comment-only follow-up commit; no new blocking remediation cycle was required.

### Open questions and dispositions (round r06)

| Source | Open question | Disposition |
|---|---|---|
| rev-architect | (no open questions) | — |
| rev-test-engineer | (no open questions) | — |
| rev-backend-coder | (no open questions) | — |
| rev-devops-engineer | (no open questions) | — |
| cold r06 (agent-8 first round) | 23 pre-existing full-Node failures (G-39 and the mandated long `TMPDIR`); reproduced identically on base and head clones. | ruled — pre-existing/environmental, not a finding about this diff |
| cold r06 (agent-8 re-check) | (no open questions) | — |
