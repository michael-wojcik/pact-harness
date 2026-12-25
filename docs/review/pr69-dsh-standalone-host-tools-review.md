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
