# Independent TEST report — absorb upstream PACT v4.9.5

Status: **FAIL — one MEDIUM, merge-blocking finding (F3)**
Date: 2026-12-15
Branch: `feat/absorb-upstream-v4.9.5`
Tested commit: `99e336f0ce72bdd5d8536cbf08523c1f91cf84cc` (parent `8ba2224bbb5d4f3f64ab8df41d9a4e5cc9277376`)
Pin: **v4.9.5 / edfea49920a29789717c31c856e79e591fe76ab4 / tag v4.9.5**; gitlink `edfea499`
Reviewer: test-engineer-2 (independent; every measurement below was re-taken in this session, none copied from the coder HANDOFF)

## Verdict

The mechanical pin absorption is sound: the four synced pin paths agree, the surface manifest matches the vendored tree, the new verdict corpus matches the pin and preserves all 53 verdicts, the generated playbook gains exactly the three intended notes, the four new tests and the extended test are effective under mutation, and the skip/evidence-ledger pins are unchanged. Node passes on both the PATH Node 26 and the DSH bundled Node 24.

The commit is **not acceptable to merge yet**. F3 is a false claim, generated into the shipped DSH orchestrator platform note and repeated in live docs, a new test that pins it as truth, the roadmap G-71 row, and the architecture/preparation contract that mandated it: **a teammate's peer roster does not arrive through `session_init` at spawn on DSH.** The only working roster channel on DSH today is the lead putting the live-roster `Your peers: ...` line in every dispatch's task text. A teammate's actual `SessionStart` frame uses its child session id, while the mirrored team config lives under the lead-derived team name, so `session_init` finds no team config and emits no peer block. The mitigation is real and already instructed in the same note; the false claim that a second, automatic roster path exists is not.

Two failures in the full Python run are real but pre-existing and environmental: both reproduce identically at the parent commit in a detached baseline worktree, and neither is caused by the v4.9.5 commit (section 8). No product code or tests were edited by this TEST task; this report is the only file it adds.

## 1. Scope and changed surface

`git diff --name-status 8ba2224..99e336f` contains 13 paths:

| Area | Paths |
|---|---|
| Pin / surface / submodule | `harness/pact-pin.json`, `harness/upstream-surface.v1.json`, `vendor/pact-plugin` (gitlink only) |
| Verdict baseline | new `harness/corpus/pact-4.9.5.json` |
| Playbook and tests | `python/src/pact_harness/playbook/compile.py`, `python/tests/test_playbook.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_docs_evidence_ledger.py` |
| Docs | `docs/platforms/dsh.md`, `docs/progress.md`, `docs/roadmap.md`; new `docs/preparation/absorb-upstream-v4.9.5.md`, new `docs/architecture/absorb-upstream-v4.9.5.md` |

Not changed by the commit: `adapters/dsh/` (zero paths), vendor files other than the gitlink (nested repository clean at `edfea499`), `CHANGELOG.md`, package/version manifests, `docs/releases/`, and the `RELEASED_PIN_VERSIONS` map at `python/tests/test_docs_claims.py:60-64` (still `{4.8.42: v0.6.2, 4.9.1: v0.8.0, 4.9.4: v0.10.1}`). No historical release record was rewritten; the v4.9.4 paragraph in `docs/progress.md:285-301` was corrected as the contract required and its release facts check out (merge `fa04977` is PR #41; tag `v0.10.1` exists, pointing at `5115b0a`).

## 2. Environment, commands, measured results

All commands ran from `/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5` with:

    export PATH=/Users/mj/.pyenv/versions/3.14.6/bin:$PATH
    export PYTHONPATH=python/src

Host is macOS. Python: `/Users/mj/.pyenv/versions/3.14.6/bin/python`, **Python 3.14.6**. `gh`: `/opt/homebrew/bin/gh`, **gh version 2.107.0 (2026-12-10)**. Node on PATH: `/Users/mj/n/bin/node`, **v26.13.1**. DSH bundled Node: `/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node`, **v24.22.3** (the `runtime/bin/node` wrapper script fails with `exec: : not found` on this host, so the bundled binary was invoked directly). The harness environment exports `CLAUDE_CONFIG_DIR=/Users/mj/.pact`; both Node runs below deliberately use `env -u CLAUDE_CONFIG_DIR`.

| # | Check | Exit | Measured result |
|---|---|---|---|
| 1 | Targeted pytest: `PYTHONPATH=python/src python -m pytest python/tests/test_playbook_dsh_notes.py python/tests/test_playbook.py python/tests/test_install_dsh.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py python/tests/test_gate_matrix.py python/tests/test_tier_declarations.py -q` | 0 | **161 passed**, 1 warning (anyio `PytestRemovedIn10Warning`), 2.55 s |
| 2 | Full Python suite: `PYTHONPATH=python/src python -m pytest python/tests -q` | 1 | **2 failed, 1107 passed, 1 skipped**, 1 warning, **99.12 s**; collected 1110 |
| 3 | Collection on committed tree: `PYTHONPATH=python/src python -m pytest python/tests --collect-only -q` | 0 | **1110 tests collected** in 0.18 s (1110 node ids) |
| 4 | Node on PATH, clean env: `env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js` | 0 | tests **283**, pass **283**, fail **0**, cancelled 0, skipped 0; duration_ms **14834.849291** |
| 5 | DSH bundled Node, clean env: `env -u CLAUDE_CONFIG_DIR "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node" --test adapters/dsh/test/*.test.js` | 0 | tests **283**, pass **283**, fail **0**, cancelled 0, skipped 0; duration_ms **15729.905375** |
| 6 | Pin check: `bash tools/check-vendor-pin.sh` | 0 | `check-vendor-pin: OK  PACT v4.9.5 v4.9.5 edfea49920a2` |
| 7 | Upstream verification: `python -m pact_harness.cli upstream verify` | 0 | registrations **35**, env reads **14**, artifacts **{agents: 13, commands: 14, protocols: 22, reference: 3, skills: 21}** (73), errors **0** |
| 8 | Committed surface vs vendor: `python -m pact_harness.cli upstream diff harness/upstream-surface.v1.json vendor/pact-plugin --json` | 0 | **L0**, 0 differences, automatic true |
| 9 | Parent surface vs vendor: same diff with `git show 8ba2224:harness/upstream-surface.v1.json` as the manifest | 0 | **L2**, **15 differences**: 3 `module-changed` (`hooks/missed_wake_scan.py`, `hooks/peer_inject.py`, `hooks/shared/session_journal.py`) and 12 `artifact-changed` prose artifacts (1 agent, 6 commands, 3 protocols, 2 skills) |
| 10 | Conformance: `python -m pact_harness.cli conformance` | 0 | **53 checks across 24 frames**, registrations **35/35 exercised**, failures **0** |
| 11 | Playbook build: `python -m pact_harness.cli playbook build --platform dsh --out <tmpdir> --json` | 0 | commands **13**, personas **13**, protocols **22**, references **3**, skills **21**; warnings `[]`; notes `["excluded commands/telegram-setup.md: not applicable off Claude Code"]`; platform_notes has 16 bullets (13 existing + the 3 new v4.9.5 bullets) |
| 12 | Doctor, isolated state: `env -u CLAUDE_CONFIG_DIR HOME=$D/home PACT_HOME=$D/state python -m pact_harness.cli doctor --adapter dsh --json` (`$D` a fresh temp dir) | 0 | tier **T2**, errors **[]**, event_coverage registrations **35**; warnings: Python 3.14.6 above certified 3.12; PreCompact hooks unsupported; `gate_profile_ambiguous` profiles desktop/pact-live; `catalog_row_unverified` office_convert and office_recalculate; GitHub readiness unauthenticated (`gh` has no credentials) |
| 13 | Doctor, inherited live harness env | 1 | Same live-host contamination as failure F2 below (reads `/Users/mj/.pact/pact-harness/dsh-activation.json` with `agentTeams: false`); not a clean-state doctor failure |

Node environment observation: without `env -u CLAUDE_CONFIG_DIR`, `node --test adapters/dsh/test/*.test.js` on Node 26 gives 282 pass and 1 fail, `adapters/dsh/test/harvest_root.test.js:32` ("an agent-shell-equivalent process resolves the seeded session dir") at assertion line 40 (`false !== true`). The harness exports `CLAUDE_CONFIG_DIR=/Users/mj/.pact`, and `exportHarvestRoot` deliberately preserves an operator-set value instead of overwriting it with the seeded root. This is an existing test-environment prerequisite (clean `CLAUDE_CONFIG_DIR`), not a change or regression from `99e336f`; the coder's reported clean-env command is the right one.

## 3. Pin, surface and corpus consistency

- `harness/pact-pin.json` declares `pactVersion: 4.9.5`, `commit: edfea49920a29789717c31c856e79e591fe76ab4`, `tag: v4.9.5`, `submodulePath: vendor/pact-plugin` and repository `https://github.com/Synaptic-Labs-AI/PACT-Plugin.git`.
- `git ls-tree HEAD vendor/pact-plugin` is `160000 commit edfea49920a29789717c31c856e79e591fe76ab4`; the nested repository is clean at `edfea499`, tag `v4.9.5`, and `git submodule status` agrees. The previous pin was v4.9.4 at `25030f89b95bc7575e80eb5fa68b39c1e29017db`.
- `harness/upstream-surface.v1.json` differs from the parent only in the pact fields (commit/tag/version) and the hashes/bytes of the three changed hook modules and twelve changed prose artifacts. The new manifest compares against the vendored tree at **L0 / 0 differences**. The parent manifest compares against the same vendored tree at **L2 / 15**, so the "L2, 15 classified differences" claim is the measured parent-to-v4.9.5 delta, not a claim about the committed manifest versus vendor.
- `harness/corpus/pact-4.9.5.json` has `schemaVersion: 1`, `pactVersion: 4.9.5`, `pactCommit: edfea499...`, and **53 cells**. A Python comparison confirms its `cells` are **exactly equal** to the prior pinned v4.9.4 verdict cells: no verdict changed. `harness/corpus/upstream/` still contains only `README.md` and the old 4.8.38 baseline; no v4.9.5 upstream parity corpus was harvested or claimed (G-53).
- Upstream diff detail confirms only `hooks/missed_wake_scan.py` changes behavior. `hooks/peer_inject.py` is a two-line docstring change; `hooks/shared/session_journal.py` is comments plus a refactor of `_ts_supersedes` into equivalent `if tzinfo is None: replace(tzinfo=timezone.utc)` statements. The 12 prose artifacts are the 1 agent, 6 commands, 3 protocols and 2 skills listed by the surface diff above. No new registration, matcher, event, environment read or artifact count appears (35/73/29).
- No vendor file was hand-edited and no `adapters/dsh` file was touched by the commit.

## 4. Architecture §8 acceptance checklist

| §8 item | Result | Evidence |
|---|---|---|
| 1. Synced pin paths, gitlink, matching corpus | **PASS** | Section 3: pin JSON, gitlink HEAD `edfea499`, nested v4.9.5 tree; manifest L0 against vendor; corpus 53 cells, version/commit match; `upstream verify` 0 errors |
| 2. Exactly three new lead-phrased DSH note bullets; old text and prose counts unchanged | **PASS (mechanical)** | `compile.py:97-128` adds exactly Team contract, Boundary drain, Peer-wait alarms; 13 prior bullets untouched; compiled build has 16 notes; `ToolSearch`=15 and `python3`=135 preserved. The third bullet's roster clause is false — see F3 |
| 3. Four new tests + extended `test_playbook` pass, reuse fixtures, no new skip sites, compiled-output placeholder check | **FAIL (truthfulness); mechanics PASS** | All tests pass; mutation controls in section 5 prove the four new tests and the extended assertion are effective; no new skip site; literal `Team config: {team_config_path}.` checked in compiled output. But `test_playbook_dsh_notes.py:163-175` asserts the false `session_init` roster claim as truth — F3 |
| 4. `P8_COLLECTED == 1110`, frozen ledger constants untouched, skip inventory unchanged | **PASS** | `--collect-only` reports 1110 collected; `test_docs_evidence_ledger.py` passes in the targeted run; diff changes only `P8_COLLECTED = 1110` at line 103 with its comment; raw skip/skipif/xfail inventory remains 102 call sites; the four new tests add none |
| 5. `docs/platforms/dsh.md` truthful state-root sentence and complete v4.9.5 subsection; counts preserved | **FAIL** | State-root/export rule at :445-451 is truthful; subsection at :615-649 covers path, placeholder, lead-only delivery, mirrored-inbox witness/G-70 marker/fail-safe/backstop and deferred alarm; counts preserved. Lines 648-649 falsely say the teammate roster arrives through `session_init` at spawn — F3 |
| 6. `docs/progress.md` pin/corpus/4.9.4 correction/new paragraph satisfy tests, honest upstream-corpus state, no release claim for 4.9.5 | **PASS** | Lines 81, 97, 250, 303-326 pass all `test_docs_claims.py` assertions; no stale live v4.9.4 pin claim; corpus mentions are only v4.9.5; upstream parity corpus stated absent; says "prepared... not released", no forbidden released claim |
| 7. Roadmap line 4 v4.9.5 (`edfea499`); G-70/G-71 rows recorded | **FAIL** | Line 4 is correct and current release v0.11.1 unchanged; G-70 line 147 is truthful; G-71 line 148 falsely says a teammate roster is refreshed at spawn and rests its target on being superseded by spawn-time `session_init` — F3 |
| 8. Target tests and full Python suite green on committed state; HANDOFF fields | **FAIL (literal; no commit-caused regression)** | Target 161 pass; full suite has 2 pre-existing environmental failures reproducing at baseline (1107 pass, 1 skip, 2 fail; section 8). HANDOFF fields are stored on task-122 and notified separately with this report |

## 5. Adversarial witnesses (mutation controls)

All mutations ran in a disposable copy `/tmp/te2-mut.B0UKZi` (copied from the worktree, outer `.git` removed); the real worktree and vendored repository were never edited. The baseline detached comparison worktree was `/tmp/te2-baseline-8ba2224` at `8ba2224`. These temp directories were removed after measurement.

| Control | Mutation | Exit | Measured result |
|---|---|---|---|
| Baseline copy | None | 0 | `python -m pytest python/tests/test_playbook_dsh_notes.py python/tests/test_playbook.py -q`: **28 passed** |
| Revert compiler hunk | Replace `compile.py` in the copy with `git show 8ba2224:python/src/pact_harness/playbook/compile.py` | 1 | **5 failed, 23 passed**: `test_playbook.py::test_platform_notes_explain_the_substitutions` fails at :126 on the new `{team_config_path}` assertion; all four new tests fail (team-config at `test_playbook_dsh_notes.py:123`, boundary at :148, peer-wait at :167, compiled at :186) |
| Delete Team contract bullet only (1338 chars) | Restore compiler, remove only that bullet, run `test_playbook_dsh_notes.py` (14 tests); `py_compile` accepted the edit | 1 | **2 failed, 12 passed**: `test_v495_team_config_path_is_derived_from_the_dsh_state_root` and `test_compiled_playbook_keeps_team_config_placeholder_and_publishes_v495_notes` |
| Delete Boundary drain bullet only (933 chars) | Restore, remove only that bullet, same 14-test module | 1 | **2 failed, 12 passed**: `test_v495_boundary_drain_mirrored_inbox_is_only_a_witness` and the compiled test |
| Delete Peer-wait alarms bullet only (691 chars) | Restore, remove only that bullet, same 14-test module | 1 | **2 failed, 12 passed**: `test_v495_peer_wait_alarm_timing_is_stated_honestly` and the compiled test |
| Placeholder contract | Restore compiler; in the copy's vendored `commands/bootstrap.md` replace `Team config: {team_config_path}.` with a concrete `/tmp/example-state/teams/session-12345678/config.json.` | 1 | Compiled-output test fails at `test_playbook_dsh_notes.py:196` on `assert "Team config: {team_config_path}." in bootstrap.body` |

Conclusions: the four new tests are genuine (each fails when its subject is absent), each of the three bullets is independently necessary to its dedicated test, the `test_playbook.py` assertion is effective, the compiled-output test really checks the literal placeholder in the compiled bootstrap body, and deleting any one bullet fails the compiled test that pins all three new notes. Passing tests are not vacuous. (For the peer-wait test, being effective is exactly the F3 problem: it effectively pins a false statement.)

## 6. Claim-to-witness audit

### 6.1 Generated DSH platform notes (`compile.py:97-128`) and `docs/platforms/dsh.md` subsection

| Claim | Witness | Verdict |
|---|---|---|
| Compiled bodies keep literal `{team_config_path}`; no template engine; lead substitutes manually; omit the `Team config` sentence when no config exists | Upstream `commands/bootstrap.md:25-27,96-108` declares the placeholder as manual substitution derived from `{config_dir}+{team_name}`, present only when a config exists and dropped otherwise. `rewrite_text` does not transform it; compiled build and tests show the literal sentence in the bootstrap body and the literal in `platform_notes`. Docs explicitly call this a generated-note interim mitigation, not bridge enforcement; no harness substitution helper exists. | TRUE as protocol instruction |
| State root is explicit non-empty `stateRoot` config, else non-empty `PACT_HOME`, else `$HOME/.pact`; bridge exports it as `CLAUDE_CONFIG_DIR` only when unset, warns but leaves operator-set value alone; `HOME` untouched | `adapters/dsh/lib/forge_readiness.js:45-71` resolves that precedence (config value must be non-empty string without `..` segments; env value trimmed; `~` expands; otherwise home/.pact). `adapters/dsh/index.js:111-114` calls it. `index.js:715-733` exports only when `env.CLAUDE_CONFIG_DIR` is falsy, otherwise logs the mismatch and returns without changing it; `index.js:2234` calls the export. | TRUE |
| Team config path is `<state-root>/teams/<team_name>/config.json`; `members[]` is a snapshot, fixed member list/count not assumed, listed member is not proof of live process | `adapters/dsh/lib/team.js:36-40,58-61` builds the path; `:83-143` writes `{name, createdAt, leadAgentId, leadSessionId, leadProcess, members: [{agentId, name, agentType, ...}], stopped?}`; `recordMember` updates the persisted roster and `removeMember` removes/tombstones. No bridge liveness probe backs `members[]`; it is a mirrored JSON snapshot. | TRUE |
| Platform notes reach only the orchestrator persona; teammates receive their persona body, not this note; lead must therefore put resolved `Team config`, live-roster `Your peers` line and boundary-drain instruction in every dispatch's Task B text, and keep the bootstrap secretary spawn substituted | `adapters/dsh/index.js:324-355` `registerPersona` appends `playbook.platform_notes` only when persona name is `pact-orchestrator` (lines 347-348 compose `[orchestrator.body, notes, DSH_NAMING_NOTES]`); the teammate injection at `:2086-2140` (`:2134`) carries only `persona.body` (plus role/provisioned memory address), never `platform_notes`. The instruction to carry the roster line is a lead model obligation, not an enforced runtime channel. | TRUE |
| Mirrored `inboxes/<name>.json` under the team directory are existence witnesses only; no bridge code ever populates them from native DSH messages; treat as unavailable, never `empty` | `adapters/dsh/lib/team.js:139-140` is the only write: if absent, write `{name, team, messages: []}`. `ensureTeam` creates the directory (`:98`), `removeMember` removes the file (`:176`). A grep of non-test `adapters/dsh` finds no code writing delivered messages into those files. Native DSH messages travel through native messaging, not this mirror. | TRUE |
| Boundary-drain report form `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages` is the vendored `unavailable — <reason>` form (em dash U+2014), may proceed fail-safe without blocking or skipping the drain line, and reconciled directives are never derived from the stub; lead's Directive-Reflection Check is the backstop | Upstream v4.9.5 `skills/pact-agent-teams/SKILL.md:184-186` accepts `inbox empty` / `reconciled n` / `unavailable — <reason>`; `skills/pact-teachback/SKILL.md:142` carries the same `unavailable — <reason>` form. The vendored text uses the U+2014 em dash; the compiled note and `docs/platforms/dsh.md` reproduce that exact marker, and tests assert it. Fail-safe semantics and lead backstop are stated in upstream prose. G-70 row matches architecture §5.5 and the code. | TRUE |
| Vendored `missed_wake_scan` surfaces a stale `awaiting_peer_response` wait on `UserPromptSubmit` and `SessionStart`; DSH delivers that lead-facing output at the lead's next prompt and at startup/resume | `hooks/missed_wake_scan.py:112` defines [[BT]_PEER_WAIT_REASON = "awaiting_peer_response"`; `:116` [[BT]_SURFACE_EVENTS = ("UserPromptSubmit", "SessionStart")`; `:520-530` wait-age logic uses `covers_since` carried forward on re-SET; `find_stale_peer_waits` at :600, `_anchor_keyed` at :656, dedup comment at :660 keyed on `(task_id, since, reason)`, `run_surface` at :818, frames at :896/:904 are lead-facing. `hooks.json` registers it under both events (~:24 and ~:51). DSH maps `prompt.submit` to `UserPromptSubmit` and `session.start` to `SessionStart` (`python/src/pact_harness/runtime/manifest.py`); `adapters/dsh/index.js:1897-1921` injects prompt directives/notices at `agent/pre-step`, and `:1923-2154` injects `SessionStart` output at `agent/created` (session_init and missed_wake_scan). | TRUE |
| DSH does not deliver hook directives at the compaction instant: `PostCompact` directives and `peer_inject` `SubagentStart` output are discarded; no compaction-time alarm or roster refresh promised; an already-stale wait can arrive deferred at the next prompt/startup/resume | `adapters/dsh/index.js:1758-1796` handles `session/event:compaction/end` with fire-and-forget `void ask(deps, settings, compacted).catch(...)` and ignores the returned envelope; it emits only `compact.post` (mapped to `PostCompact`) and never synthesizes `SessionStart`/`SubagentStart` for compaction. `index.js:2194-2221` awaits the `agent.start` (`SubagentStart`) envelope at `subagent/start` without rendering/injecting it. | TRUE |
| "a teammate's roster arrives through `session_init` at spawn and the task-text `Your peers:` line" (`compile.py:127-128`, `docs/platforms/dsh.md:648-649`) | Independent hook witness and code trace in section 7 show `session_init` delivers **no** peer block on an actual DSH teammate `SessionStart` frame. Only the task-text `Your peers:` line reaches the teammate. | **FALSE — F3** |

### 6.2 `docs/progress.md` v4.9.5 record and corrected v4.9.4 history

| Claim | Witness | Verdict |
|---|---|---|
| Pin is v4.9.5, edfea499; upstream range 24 files +2013/-127; L2 with 15 differences, 3 changed hook modules and 12 prose artifacts; only `missed_wake_scan.py` changes behavior, `peer_inject.py` docstring-only, `session_journal.py` comments plus equivalent tz refactor; peer-discovery/split-cap prose description | Measured section 1 and 3; nested v4.9.4..v4.9.5 diff reports 24 files changed, +2013/-127; upstream diff L2/15 and hook diffs inspected; upstream CHANGELOG/prose confirm peer discovery, split update/question caps, routing guidance | TRUE |
| Surface counts 35 registrations, 73 artifacts, 29 hook modules; `upstream verify` 0 errors; conformance 35/35 across 24 frames, 53 checks, 0 failures; verdicts unchanged from 4.9.4; verdict corpus committed at `harness/corpus/pact-4.9.5.json` (53 cells); upstream parity corpus absent for this pin, G-53 | Commands 7-10 in section 2; corpus comparison exact equal cells; `harness/corpus/upstream/` contents checked; docs tests pass | TRUE |
| Playbook unchanged counts 13/13/22/3/21, telegram-setup sole excluded command, warnings `[]`, prose counts ToolSearch 15 and python3 135 | Command 11 and targeted playbook/prose tests | TRUE |
| "The PACT 4.9.5 absorption is prepared on this branch; it is not released, and the tag and release-close remain a separate user decision." | `docs/progress.md:324-326` contains exactly that honest state; no 4.9.5 entry in `RELEASED_PIN_VERSIONS`; no CHANGELOG/manifests/releases change; `test_docs_claims.py` passes | TRUE |
| v4.9.4 paragraph corrected: released as v0.10.1, PR #41 to `fa04977`, tag `v0.10.1` | `git show fa04977` is merge of PR #41; tag `v0.10.1` exists; release map still records 4.9.4 to v0.10.1 | TRUE |

### 6.3 Roadmap

- Line 4: pinned PACT plugin **v4.9.5 (edfea499)**; current release **v0.11.1** (PR #60 -> edc9e2b, tag v0.11.1) remains accurate — TRUE.
- G-70 line 147: mirrored inbox empty witness, P1 OPEN, note directs exact `unavailable — ...` marker and lead backstop; acceptance requires a real bridge witness or machine-visible declared limit — matches architecture §5.5 and runtime evidence — TRUE.
- G-71 line 148: alarm timing part (PostCompact discarded, peer_inject SubagentStart envelope discarded, stale alarms surface on lead's next UserPromptSubmit or SessionStart/startup-resume) is TRUE; the clause "a teammate's roster is refreshed at spawn", the implication that roster refresh surfaces at the lead's next prompt/startup, and the target alternative "declare it superseded by spawn-time `session_init`" are FALSE — part of F3. The acceptance premise must not rely on spawn-time `session_init` roster delivery.

### 6.4 Other docs and stale-claim sweep

A repo-wide grep across `docs/`, `python/src`, `python/tests`, `adapters/dsh` and `README.md` for `session_init/spawn-time/at spawn` near `roster/peer` finds the false roster claim only in the new commit's artifacts listed under F3 below. Older v4.9.4 mentions in `docs/platforms/dsh.md:267` (historical matcher witness), `README.md:180` and the historical plan are not current-pin claims. No other live doc claims the pin is v4.9.4. `docs/platforms/dsh.md` still carries the 15 ToolSearch / 135 python3 and gate-matrix/tier statements, and the targeted gate-matrix/tier tests pass. The generated third note's alarm-timing assertions are genuinely tested; only the roster sentence is false.

## 7. Finding F3 — MEDIUM, merge-blocking: false teammate roster-at-spawn claim

### 7.1 What is wrong

The commit states as fact that DSH delivers a teammate's peer roster through `session_init` at spawn. It does not. On a real DSH teammate spawn, the vendored `session_init` hook receives a frame whose `session_id` is the teammate's **child** session id; the DSH team mirror is stored under the **lead-derived** team directory `teams/session-<lead8>/`. The hook derives a different team name from the child id, finds no config there, and emits no `Active teammates`/peer block. The mitigation the same note tells the lead to perform — write the live-roster `Your peers: ...` line into every dispatch's Task B text — is therefore the only working channel, not a duplicate of an automatic path. Because a passing new test pins the false sentence and the roadmap/architecture base G-71's "superseded by session_init" option on it, this is a correctness defect in the shipped prompt/docs and test oracle, not a cosmetic wording nit. No runtime code changed in this commit, so the defect is in generated guidance, documentation and contract artifacts; per the user's standing rule every finding, regardless of severity, must be fixed before merge.

### 7.2 All locations in commit `99e336f`

Shipped playbook and live documentation:

1. `python/src/pact_harness/playbook/compile.py:127-128` — Peer-wait alarms bullet: "a teammate's roster arrives through `session_init` at spawn and the task-text `Your peers:` line." This text is compiled into the DSH orchestrator `platform_notes`.
2. `docs/platforms/dsh.md:648-649` — "and a teammate's roster arrives through `session_init` at spawn." (the preceding alarm-timing sentences in the same bullet are true).
3. `docs/roadmap.md:148` — G-71 row: "and a teammate's roster is refreshed at spawn" and target "deliver SubagentStart `peer_inject` context (or declare it superseded by spawn-time `session_init`)". The spawn-refresh claim is false and the supersession option is unavailable on the current adapter.
4. `python/tests/test_playbook_dsh_notes.py:163-175` — `test_v495_peer_wait_alarm_timing_is_stated_honestly`: comment at :165-166 says the roster "arrives through session_init at spawn"; assertion at :174 (``assert "`session_init` at spawn" in dsh_notes``) locks the false claim in as the expected content. (The test's alarm-timing checks are valid and should be kept.)

New architecture and preparation artifacts created by this commit (they mandate/codify the false claim; they are plan artifacts, not runtime, but must be corrected so the next fix follows truth):

5. `docs/architecture/absorb-upstream-v4.9.5.md`:
   - :65 — "the existing injected spawn-time roster (`session_init`) remains the teammate's peer source";
   - :94 — "A teammate's roster is injected through `session_init` at spawn (and native prompts at each turn).";
   - :95 — "roster refresh is at spawn. Teammates find the resolved peer line in their task text and spawn-time `session_init`.";
   - :96 — "declare it superseded by spawn-time `session_init`";
   - :111 — the mandated §5.2 third bullet ends with the same false roster clause now in `compile.py`;
   - :120 — wording constraint names "the spawn-time `session_init` roster path";
   - :133 — docs requirement says "teammate roster arrives via `session_init` at spawn";
   - :158 — proposed G-71 row "a teammate's roster is refreshed at spawn" and "superseded by spawn-time `session_init`";
   - :169 — test design requires asserting "`session_init` at spawn".
6. `docs/preparation/absorb-upstream-v4.9.5.md`:
   - :83 — matrix row "Teammate gets peer roster at spawn | Satisfied" with the empirical-probe account claiming a 2137-char `session_init` injection ("Active teammates on your team: team-lead, preparer, architect, ..."); this probe is not representative (section 7.4);
   - :84 — "Neither `session_init` roster injection nor DSH playbook platform notes include the concrete config path" (the first premise is false on real teammate frames);
   - :85 — "This is benign for PACT-spawned teammates today because `session_init` supplies the roster above";
   - :90 — "a roster lost to compaction is not refreshed until respawn" (implies the false spawn refresh; no teammate roster is delivered at either point through DSH hooks);
   - :109 — recommendation says "`session_init` supplies roster to teammates at spawn";
   - :12 and :110 cite the flawed `/tmp/peereval-out.json` probe as evidence (and :117's open-question suggestion says docs should state "alerts/roster refresh occur at next prompt/startup/resume", which is likewise not true for a teammate roster). These probe-reliant lines should be corrected or explicitly annotated as a non-representative probe when the plan docs are amended.

### 7.3 Independent witness and code trace

Disposable witness (temp state only, no repo edits): ran the vendored `vendor/pact-plugin/pact-plugin/hooks/session_init.py` with a clean environment (`env -i`, temp `HOME`/`PROJECT`, temp `CLAUDE_CONFIG_DIR`=`PACT_HOME`=state root, `CLAUDE_PLUGIN_ROOT`=vendored plugin root) and a stdin `SessionStart` (startup) frame shaped like DshAdapter's teammate frame: `session_id: 22222222-2222-4222-8222-222222222222`, `cwd`/`project_dir` temp project, `agent_type: pact-test-engineer`, `agent_name: worker`.

- **Case T1 (real DSH mirror layout).** State contained only `teams/session-11111111/config.json` — the lead-derived mirror directory, with `leadSessionId` starting `11111111` and members `lead`, `worker`, `peer` (the shape and naming DSH writes). Result: exit 0, stdout 792 chars, keys `hookSpecificOutput` and `systemMessage`, **no "Active teammates" text and no peer roster** (the string "peer" appears nowhere); only the protocols-linked notice and the tmux/unattended caveat. The hook found no team config under the child-derived team name and emitted no peer context.
- **Case T2 (positive control).** Copied the same config to `teams/session-22222222/config.json` (child-derived team name). Result: exit 0, stdout 1868 chars, includes `Active teammates on your team: lead, peer` and `You can message them via SendMessage...`. This proves the vendored hook does emit the peer block when a config sits under the resolved team name, and that the missing piece in a real DSH teammate frame is the team-name/location mismatch.
- Live state check: `/Users/mj/.pact/teams` contains only lead-derived directories (for example this session team has members including test-engineer-2); there are no child-session-derived team directories.

Code path confirming this is the actual adapter behavior, not an artifact of the synthetic frame:

- `python/src/pact_harness/adapters/dsh.py:113-167` (`DshAdapter.legacy_stdin`) builds the frame with `session_id = event.session.id` and `agent_type = _agent_type_for(event)`; for a teammate it is a non-lead type (`event.actor.type` or name, e.g. `pact-test-engineer`) and `agent_name = event.actor.name`. In `adapters/dsh/lib/events.js:138-146`, a teammate actor's type is the sanitized agent name. The `session.start` lifecycle event (`events.js:244-257`) takes `sessionOf(agent)`, which for a spawn is the child agent's own `session.id`.
- `hooks/session_init.py` (call `generate_team_name(input_data)` around :1915, aligned-name resolution around :2103; resolver in `hooks/shared/pact_context.py:1213+`) derives the default team name `session-<session_id first 8 hex>` and matches a team directory by identity (`leadSessionId`) when possible. A teammate's child id does not equal the lead's session id, so none of the lead-derived mirror directories match and the child-derived name has no config. `hooks/shared/peer_context.py:146-159` returns no peer context when `teams/<team_name>/config.json` is absent.
- The DSH mirror is created under the lead-derived team: `adapters/dsh/lib/events.js:49-52` `teamNameForSession`, `adapters/dsh/lib/team.js:83-99` `ensureTeam` setting `leadSessionId` to the lead session and creating `teams/<that team>/config.json`, and `adapters/dsh/index.js:507-520` recording members under the parent/lead team (including the agent's own session metadata). No code writes a second mirror under the teammate child-derived session name.

### 7.4 Why the preparation probe misled

The probe artifacts remain at `/tmp/peereval-out.json` and `/tmp/peereval/teams/session-49731c69/config.json`. The saved output is a `session.start` dsh inject whose text lists the live team roster (`Active teammates on your team: team-lead, preparer, architect, ...`) with meta hook `session_init,missed_wake_scan`. The state config is the live mirror under the lead-derived directory `session-49731c69`, with `leadSessionId: 49731c69-8b16-4552-a484-a7653ce05bc4` and the full live member list. For `session_init` to emit that peer block, its input must resolve to team `session-49731c69`, i.e. it was given the lead session id that matches that directory, not the child session id DshAdapter actually passes on a real teammate's `SessionStart`. Our T1/T2 witness isolates the exact difference. The probe is therefore not evidence that DSH's teammate spawn satisfies the "roster at spawn" row; it accidentally reproduced the Claude Code-like case where the frame's session id and team directory agree.

### 7.5 Suggested correction

1. **Generated note / contract bullet.** Rewrite the end of the Peer-wait alarms bullet in `compile.py:121-128` and the binding wording in `docs/architecture/absorb-upstream-v4.9.5.md` so the alarm-timing facts stay, while the roster clause states the truth: on DSH a teammate does not receive a peer roster from `session_init` at spawn (the teammate frame resolves a child-derived team name while the mirror config lives under the lead team; `peer_inject` `SubagentStart` output is discarded); the roster reaches teammates only when the lead puts the live-roster `Your peers: ...` line into every dispatch's Task B text. Do not replace one false promise with another (do not say the roster refreshes at compaction or at next prompt either).
2. **Live docs.** In `docs/platforms/dsh.md:648-649` replace the roster-at-spawn sentence with the same truthful limit and keep the verified deferred-alarm timing. In `docs/roadmap.md:148` remove "a teammate's roster is refreshed at spawn" and the "declare it superseded by spawn-time `session_init`" alternative; either keep G-71 focused on the real alarm timing plus a separate follow-up/backlog for peer-roster delivery, or restate the roster gap accurately (child-session team-name mismatch and discarded `peer_inject`) with an acceptance that could actually prove the chosen channel. Because the G-71 row was architecture-directed, architect/lead should approve the corrected row and update `docs/architecture/absorb-upstream-v4.9.5.md` lines 65, 94-96, 111, 120, 133, 158 and 169 to match; amend the `docs/preparation/absorb-upstream-v4.9.5.md` claims at 83-85, 90, 109 (and probe reliance at 12, 110, 117) to record the empirical probe as non-representative and the spawn-roster row as not satisfied on DSH. The architecture's alarm-timing assertions and the true roster mitigation (lead writes the line into Task B) do not need to change.
3. **Test oracle.** Update `python/tests/test_playbook_dsh_notes.py:163-175` so the comment and assertion pin the truthful note instead of `session_init` at spawn: keep the alarm-timing assertions; assert the generated note discloses that `session_init`/`peer_inject` do not deliver the teammate roster on DSH and that the lead must carry the `Your peers:` line in dispatch task text (and does not promise compaction-time or spawn roster refresh). If the test edit changes collection count, re-measure and update `P8_COLLECTED` and the P8 ledger together; a pure assertion/comment rewrite should leave the pin at 1110.
4. **Re-verification.** After the fix, run the targeted playbook/doc tests, the full Python suite, and Node clean-env suite; re-run the T1 witness against final wording if text references `session_init` changed, and update this report with a verify-only addendum. This finding is fixable as a documentation/generated-note/test-truthfulness correction without adding runtime peer-roster delivery to this pin-absorb commit, provided the docs, roadmap and contract stop claiming delivery that does not exist and record any runtime delivery gap honestly as backlog/G-71 work.

## 8. Full-suite failures: investigation and attribution (pre-existing, not caused by 99e336f)

The full Python run on `99e336f` has exactly two failures. Both were reproduced identically at the parent commit `8ba2224` in detached worktree `/tmp/te2-baseline-8ba2224`, so neither is introduced by this commit. Both are test-environment issues, not product regressions from the pin bump.

### F1 (pre-existing test timing assumption) — `python/tests/test_doctor_github.py:473` `test_a_post_auth_timeout_is_unreachable`

Symptom on 99e336f: `AssertionError: assert 'after a successful auth check' in 'gh auth status timed out after 0.2s'`. The test isolates config/home and points `PACT_GH` at a fake script whose `auth` exits 0 but whose `api` sleeps 30 s, then monkeypatches `cli.GITHUB_READINESS_TIMEOUT_SECONDS = 0.2`. `_github_readiness` at `python/src/pact_harness/cli.py:746-855` uses that same 0.2 s timeout for both the auth probe (~:769) and the reachability probe (~:704-731). Measured cold subprocess startup for the fake script after a fresh isolate was ~0.282 s on this macOS host (with a 2.0 s probe; later calls were 0.005-0.011 s), so the first auth probe times out before producing a successful-auth result. After priming the process, calling `_github_readiness` directly yields the expected `unreachable` state/reason ("gh api failed after a successful auth check: gh api timed out after 0.2s"). At HEAD the single test failed 3/3 fresh runs; at baseline `8ba2224` it fails the same way. Production uses a 5.0 s timeout and the test is expected to pass on faster CI hosts. Not commit-related; no product risk from v4.9.5. Suggested separate test fix: raise the monkeypatched timeout to e.g. 1.0 s (still far below the 30 s fake sleep) or prime/split the auth and API timeouts. Optional backlog note for test determinism.

### F2 (pre-existing test isolation gap) — `python/tests/test_event_coverage.py:236` `test_the_unsupported_warning_reaches_the_doctor`

Symptom on 99e336f: expected/actual exit code `1 == 0`, doctor errors include `task board unavailable: agentTeams is not mounted; the G-21 amendment is void and the fallback tools are required`. The test sets only `DSH_HOME` and monkeypatches `coverage.read_bridge_inventory`; it leaves inherited `CLAUDE_CONFIG_DIR`/`HOME`/`PACT_HOME` in place. Doctor resolves the state root at `python/src/pact_harness/cli.py:1369-1375` and reads the live harness activation file `/Users/mj/.pact/pact-harness/dsh-activation.json`, written by the running DSH host with `"services": {"agentTeams": false, ...}`, which triggers the doctor error at `cli.py:1557-1562`. With a clean isolated environment, `env -u CLAUDE_CONFIG_DIR HOME=$D/home PACT_HOME=$D/state PYTHONPATH=python/src python -m pytest python/tests/test_event_coverage.py::test_the_unsupported_warning_reaches_the_doctor -q` passes (1 passed in 0.59 s); the same failure occurs at baseline `8ba2224`. This is the same contamination explaining the live-env doctor exit 1 in section 2 (isolated doctor exits 0). Not commit-related; clean CI HOME passes. Suggested separate test fix: isolate `HOME`/`PACT_HOME`/`CLAUDE_CONFIG_DIR`/`DSH_HOME` the way `test_doctor_github.isolate()` does. Optional backlog note for test hermeticity.

### Assessment for backlog/product risk

Neither F1 nor F2 is a product defect and neither should block the pin absorption on its own; they are existing test-suite hygiene issues exposed by this developer host's timing and live DSH state. A short backlog entry (test determinism and isolation) is reasonable if desired, but no product behavior changed under v4.9.5 causes them. The only commit-scoped failure is the documentation/generated-note/test-oracle falsehood F3, which is merge-blocking.

## 9. Findings summary

| ID | Severity | Status | Summary |
|---|---|---|---|
| F3 | **MEDIUM — merge-blocking** | OPEN at commit `99e336f` | False claim that a DSH teammate's peer roster arrives through `session_init` at spawn; present in generated orchestrator notes, live docs, test oracle, roadmap G-71, and architecture/preparation artifacts. All locations in section 7.2; fix in section 7.5 |

No BLOCKING, HIGH, LOW or NIT findings were found in the commit scope. The only other observed issues are the pre-existing environmental test failures F1/F2 above, which are not regressions of `99e336f`.


---

## Final verification addendum — 2026-12-15

Status: **PASS — F3 and F4 both RESOLVED; zero open commit-scoped findings**
Verified HEAD: `99a5f1b8d2a22f2dc1532e914cd0bee5fa7ab0af` (`docs: correct v4.9.5 DSH roster contract (F3, F4)`)
Parent: `c00a1d25638b6f32d66e98eeea905a10b3e82efa` (`docs(test): independent test report for v4.9.5 absorb (F3 open)`)
Superseded F3-only commit (old SHA): `7befc746a9e036f2cea56616c1cae06c4bbc7023`
Branch: `feat/absorb-upstream-v4.9.5`; worktree clean at verification; HEAD is contained in no remote-tracking branch and was not pushed
Reviewer: test-engineer-2 (final verify-only at the amended HEAD; every result below was measured in this session)

This addendum supersedes only the merge verdict and finding statuses in the original report above. The original report body (42,481 bytes, 213 lines, SHA-256 `ac9c271c5e5ded65aef0e5ab4421f45a5bf3c8c85111bf6dc29f8633069112ff`) is preserved byte-for-byte as the audit history of `99e336f`; its verdict was **FAIL** because of F3. The final amended tree at `99a5f1b` is **PASS** to merge: F3 is resolved and F4, discovered by TEST during verify-only on the intermediate F3-only commit, is also resolved. No BLOCKING, HIGH, MEDIUM, LOW or NIT finding remains open in the commit scope. F1/F2 remain pre-existing environmental test-suite issues (section 8), not regressions of this work and out of scope for this commit.

### A.1 Scope of the final amendment

`git diff --name-status c00a1d2..HEAD` contains exactly six files; `git diff --shortstat c00a1d2..HEAD` is **6 files changed, 70 insertions(+), 30 deletions(-)**. No product runtime, adapter, vendor gitlink, manifest, corpus, ledger constant or progress record changed in the fix.

| File | + | - | Final change |
|---|---:|---:|---|
| `docs/architecture/absorb-upstream-v4.9.5.md` | 17 | 15 | Binding F3 roster-contract amendment |
| `docs/platforms/dsh.md` | 10 | 7 | Corrected DSH roster/lifecycle subsection; F4 orphan removal |
| `docs/preparation/absorb-upstream-v4.9.5.md` | 2 | 0 | Dated withdrawal/correction block; historical narrative retained explicitly withdrawn |
| `docs/roadmap.md` | 1 | 1 | G-71 row corrected to actual DSH behavior; remains OPEN |
| `python/src/pact_harness/playbook/compile.py` | 6 | 3 | Corrected third v4.9.5 platform-note bullet |
| `python/tests/test_playbook_dsh_notes.py` | 34 | 4 | F3 truth assertions + F4 docs regression assertions in existing test |

The delta from the superseded F3-only commit `7befc746..HEAD` is only `docs/platforms/dsh.md` **0 insertions / 1 deletion** (the orphan old line) and `python/tests/test_playbook_dsh_notes.py` **23 insertions / 0 deletions** (the F4 regression assertions). `git diff --check c00a1d2..HEAD` exits 0. `docs/progress.md` is untouched by the fix.

### A.2 F3 verification — resolved

- **Generated guidance corrected.** `python/src/pact_harness/playbook/compile.py:121-131` now ends the Peer-wait alarms bullet with the truthful contract: a teammate's roster does not arrive through spawn-time `session_init` on DSH — the hook runs under the child session id and resolves no lead-derived mirrored team config — so the lead's dispatch task-text `Your peers:` line from the live roster is the only roster channel and must be repeated in every Task B description. The preliminary wording in `compile.py` was replaced, not supplemented with a contradictory promise.
- **Runtime compiled output verified at final HEAD.** `playbook build --platform dsh --json` exits 0 at `99a5f1b`. Output counts are commands 13, personas 13, protocols 22, references 3, skills 21; warnings `[]`; notes `['excluded commands/telegram-setup.md: not applicable off Claude Code']`; `platform_notes` is 6,428 characters and contains a single Peer-wait alarms v4.9.5 bullet. Direct substring checks confirm the compiled notes contain “does not arrive through spawn-time `session_init` on DSH”, `resolves no lead-derived mirrored team config`, and `only roster channel`, and do not contain the old false sentence. The same factual clauses were confirmed earlier in the session's runtime `session_init` witness: with the DSH mirror layout under `teams/session-11111111/config.json` and a teammate frame carrying child session `22222222-...`, `session_init.py` exits 0 with no peer block; copying the same config under `teams/session-22222222/config.json` makes the positive-control peer block appear. The final amendment changes only docs and a test after `7befc746`; it does not change the vendored hook or DSH adapter that witness exercises.
- **Docs/contract corrected everywhere flagged by F3.** Architecture sections cited in 7.2 now state the child-session/no-config limitation and the lead's Task B message as the only working channel; the preparation document retains its original narrative only as historical text explicitly withdrawn by a dated correction block at line 93; `docs/platforms/dsh.md:648-652` and the roadmap G-71 row match the amendment. A repository-wide search finds the old positive roster claim only in this report's historical failure record, the withdrawn preparation history, and the test's negative-control literal.
- **Tests address the positive truth, not only absence.** `python/tests/test_playbook_dsh_notes.py:175` asserts the generated note contains the positive child-session truth; line 182 asserts the old false sentence is absent. Both were shown effective under mutation (A.4). The F3 status is **RESOLVED** at `99a5f1b`.

### A.3 F4 verification — resolved

- **History.** During verify-only on the intermediate F3-only commit `7befc746` (then at `docs/platforms/dsh.md:643`), TEST found an orphaned old first line, ``- **Peer-wait alarm timing (G-71).** The vendored `missed_wake_scan` hook runs``, immediately above the corrected alarm bullet. It left a malformed duplicate heading fragment visible in shipped documentation. TEST reported it immediately; lead registered it as merge-blocking and the fix was folded into the amended commit `99a5f1b`, replacing the intermediate commit on the branch.
- **Final shape.** `docs/platforms/dsh.md:643-652` now has exactly one Peer-wait alarm bullet: line 643 starts `- **Peer-wait alarm timing and teammate roster (G-71).** The vendored`; lines 644-647 keep the verified `UserPromptSubmit`/`SessionStart` deferred alarm timing and the discarded `PostCompact`/`SubagentStart` directive behavior; lines 648-650 state “A teammate's roster does not arrive through spawn-time `session_init` on DSH”, explain the child-session-id / no-lead-derived-config mismatch, and say no peer list is injected; lines 651-652 name the lead's dispatch `Your peers:` line as the only roster channel and promise no compaction-time roster refresh. No truncated old lead-in or duplicate fragment remains in active wording.
- **Newlines and neighbouring facts preserved.** `docs/platforms/dsh.md` is 50,382 bytes, ends with the bytes `\nper-send frame can represent.` and still has no trailing newline, exactly as at the base. `docs/roadmap.md:147` G-70 and `:148` G-71 are both still `OPEN`; G-71's target and acceptance require the corrected behavior/machine-visible declaration. `docs/progress.md` is unchanged. ToolSearch/python3 counts and other pre-existing docs text were not disturbed.
- **Regression coverage is live-repo, in place.** `python/tests/test_playbook_dsh_notes.py:163-205` remains the same single test function `test_v495_peer_wait_alarm_timing_is_stated_honestly`; no test function or skip site was added. Lines 183-205 obtain `paths.find_harness_root()` (which walks upward from the imported module path to the directory containing `harness/pact-pin.json`), read the actual `docs/platforms/dsh.md` from that root — not a fixture — assert exactly one line starts with the alarm heading prefix, assert the corrected heading, assert the old orphan prefix is absent, then whitespace-normalize the live document and assert the positive truth phrases “does not arrive through spawn-time `session_init` on DSH”, `resolves no lead-derived mirrored team config`, and `only roster channel`.
- **Sensitivity proved on the real old blob.** The witness below ran the committed corrected test against the actual `7befc746:docs/platforms/dsh.md` blob in a disposable copy and failed at the single-bullet assertion (`assert 2 == 1`, listing both the orphan heading and the corrected heading). It also fails when the orphan line is reinserted, and fails when the positive truth wording is weakened. The F4 status is **RESOLVED** at `99a5f1b`.

### A.4 Independent mutation witnesses at final HEAD

All mutations were made only in a disposable copy under `/tmp` (verified to import `pact_harness` from that copy); the real worktree was never edited for mutations. The temp copy was removed afterward.

| Arm | Predicted | Observed (exit / assertion) |
|---|---|---|
| Committed `99a5f1b` docs + test against corrected notes | pass | exit 0, 1 passed, 1 warning (0.74 s) |
| F4-A: actual old `7befc746:docs/platforms/dsh.md` blob replaces final doc | fail | exit 1; `test_playbook_dsh_notes.py:194`: `assert len(alarm_bullets) == 1` → `assert 2 == 1` (orphan + corrected heading) |
| F4-B: final doc with old orphan lead-in reinserted above line 643 | fail | exit 1; same line 194 `assert 2 == 1` |
| F4-C: final doc weakened `the only roster channel` → `one roster channel` | fail | exit 1; line 205: `assert 'only roster channel' in normalized_doc` fails |
| F3-A: pre-F3 `c00a1d2:python/src/pact_harness/playbook/compile.py` generates notes | fail | exit 1; line 175: positive “does not arrive through spawn-time `session_init` on DSH” assertion fails; old notes end with the false roster-at-spawn clause |
| F3-B: corrected compile plus appended old false sentence | fail | exit 1; line 182: negative-control assertion that the old phrase is not in generated notes fails (old phrase shown contained) |
| Restored compile.py from HEAD, positive control | pass | exit 0, 1 passed, 1 warning (0.02 s); restored compile/test/docs hashes match the real worktree |

**Honest scope of the prose guard (not an open defect):** these tests are natural-language contract guards, not an exhaustive prose validator. The F4 assertions catch the observed defect class — a second/orphan alarm heading matching the bullet prefix, the corrected heading requirement, the exact old orphan fragment, and three positive truth phrases in the normalized doc. They would not catch every hypothetical mutation that avoids those prefixes/phrases. Inspection of active final wording found no such residual fragment, and generated-note assertions independently pin the alarm-timing and roster truths. No residual defect was observed at `99a5f1b`.

### A.5 Final measurements on clean committed `99a5f1b`

Python environment: `/Users/mj/.pyenv/versions/3.14.6/bin/python` (Python 3.14.6), `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:$PATH`, `PYTHONPATH=python/src`, host `CLAUDE_CONFIG_DIR=/Users/mj/.pact`, `HOME=/Users/mj`, `PACT_HOME` unset. Node environments as listed. Worktree status was clean before and after.

| Check | Command | Exit | Measured result |
|---|---|---:|---|
| Targeted playbook/docs suite | `PYTHONPATH=python/src python -m pytest python/tests/test_playbook_dsh_notes.py python/tests/test_playbook.py python/tests/test_install_dsh.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py python/tests/test_gate_matrix.py python/tests/test_tier_declarations.py -q` | 0 | **161 passed**, 1 warning (anyio pytest plugin), 4.05 s |
| Collection count | `PYTHONPATH=python/src python -m pytest python/tests --collect-only -q` | 0 | **1,110 tests collected** in 0.17 s; 1,110 node ids with `::`; `P8_COLLECTED = 1110` unchanged; no new test functions or skip sites |
| Full Python suite | `PYTHONPATH=python/src python -m pytest python/tests -q` | 1 | **2 failed, 1,107 passed, 1 skipped**, 1 warning, 104.92 s; failures only F1 and F2 below |
| Node on PATH | `env -u CLAUDE_CONFIG_DIR /Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` (v26.13.1) | 0 | tests 283, pass 283, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 15679.048625 |
| DSH bundled Node | same with `/Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node` (v24.22.3) | 0 | tests 283, pass 283, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 15100.085625 |
| Vendor pin | `bash tools/check-vendor-pin.sh` | 0 | `check-vendor-pin: OK  PACT v4.9.5 v4.9.5 edfea49920a2` |
| Upstream manifest check | `PYTHONPATH=python/src python -m pact_harness.cli upstream verify` | 0 | registrations 35, env reads 14, artifacts agents 13 / commands 14 / protocols 22 / reference 3 / skills 21, errors 0 |
| Conformance | `PYTHONPATH=python/src python -m pact_harness.cli conformance` | 0 | 53 checks across 24 frames, registrations 35/35 exercised, failures 0 |
| DSH playbook build | `PYTHONPATH=python/src python -m pact_harness.cli playbook build --platform dsh --out <temp> --json` | 0 | counts 13/13/22/3/21; warnings `[]`; notes exclude `telegram-setup.md`; `platform_notes` 6,428 chars; F3 truth assertions true; old false phrase absent; one Peer-wait alarms bullet |

Full-suite failures at final HEAD are exactly the two pre-existing environmental failures already investigated and attributed in section 8: `python/tests/test_doctor_github.py::test_a_post_auth_timeout_is_unreachable` (F1: 0.2 s cold-exec timeout assumption) and `python/tests/test_event_coverage.py::test_the_unsupported_warning_reaches_the_doctor` (F2: reads the live `~/.pact` activation record). Both also reproduced on the untouched parent baseline `8ba2224` and on earlier HEADs in this session, while isolated F2 passes with a clean environment. The final delta changes only Python playbook note text, documentation and one test assertion; no product code path implicated by F1/F2 was changed. They are not regressions of `99e336f` or `99a5f1b`, are not commit-scoped findings, and remain recorded test-hygiene backlog items.

Evidence logs retained under `/tmp`: `/tmp/te2-final-targeted.txt`, `/tmp/te2-final-collect.txt`, `/tmp/te2-final-full-pytest.txt`, `/tmp/te2-final-node26.txt`, `/tmp/te2-final-node24.txt`, `/tmp/te2-final-upstream-verify.txt`, `/tmp/te2-final-conformance.txt`, `/tmp/te2-final-playbook.json`, `/tmp/te2-final-f4-baseline.txt`, `/tmp/te2-final-f4-oldblob.txt`, `/tmp/te2-final-f4-orphan.txt`, `/tmp/te2-final-f4-positive.txt`, `/tmp/te2-final-f3-precompile.txt`, `/tmp/te2-final-f3-negctrl.txt`, `/tmp/te2-final-f3-restored.txt`, plus earlier witness logs `/tmp/te2-v2-witness.txt` and `/tmp/te2-v2-build.json`. All disposable worktrees, temp copies and temp playbook outputs were removed; the real worktree is clean.

### A.6 Final checklist and findings status

| Architecture §8 commit acceptance item | Final status | Evidence |
|---|---|---|
| 1. Pin/surface/corpus unchanged and matching | **PASS** | Untouched by fix; final vendor pin check, upstream verify, conformance and playbook build agree |
| 2. Exactly three lead-phrased DSH notes; old notes/counts untouched | **PASS** | `compile.py` only corrects the third v4.9.5 bullet; final build shows correct counts and warnings `[]` |
| 3. Four new tests + extension, no new skips; literal placeholder in compiled output | **PASS** | Test list unchanged, only existing fixture skips; corrected F3 truths and in-place F4 live-doc assertions all pass and mutate red as predicted |
| 4. `P8_COLLECTED` measured 1,110; frozen constants untouched | **PASS** | Collect-only measured 1,110; final test count unchanged; test extension adds no function |
| 5. DSH docs truthful state root, placeholder, lead-only delivery, G-70/G-71 limits | **PASS** | Corrected final bullet at `docs/platforms/dsh.md:643-652`; orphan removed; G-70/G-71 rows accurate and OPEN |
| 6. Progress claims/corpus references truthful; prepared not released | **PASS** | `docs/progress.md` verified earlier and untouched by fix |
| 7. Roadmap pin and G-70/G-71 rows | **PASS** | Pin line unchanged; G-71 row now truthful, OPEN; G-70 OPEN |
| 8. Target/full suites green or honestly attributed; HANDOFF fields | **PASS (commit-scoped)** | Targeted 161 passed; Node both versions 283 passed; full Python only two pre-existing environmental F1/F2 failures, unchanged from baseline; HANDOFF records all fields |

| ID | Severity | Final status | Summary |
|---|---|---|---|
| F3 | MEDIUM — was merge-blocking at `99e336f` | **RESOLVED at `99a5f1b`** | False DSH roster-at-spawn claim corrected in generated guidance, docs, architecture, preparation record, roadmap and tests; positive truth and negative control proved by mutation |
| F4 | MEDIUM — was merge-blocking at intermediate `7befc746` | **RESOLVED at `99a5f1b`** | Orphan old alarm-bullet lead-in in `docs/platforms/dsh.md:643` removed in amended commit; live-doc regression guard proven against actual old blob, orphan reinsertion and weakened positive wording |

**Final conclusion: PASS at `99a5f1b8d2a22f2dc1532e914cd0bee5fa7ab0af`.** F3 and F4 are both resolved; zero open BLOCKING, HIGH, MEDIUM, LOW or NIT findings remain in the commit scope. F1/F2 are pre-existing environmental test-hygiene issues outside this commit's scope, not regressions. The verified mechanical absorption and the corrected truthful DSH guidance are acceptable to merge.
