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
