# Peer review — absorb-upstream-v4.9.5 (PR #61)

- PR: https://github.com/michael-wojcik/pact-harness/pull/61
- Review task: task-134
- Round 1 dispatched: 2026-12-15
- Base: `origin/main` (`8ba2224bbb5d4f3f64ab8df41d9a4e5cc9277376`)
- Head: `8f249f4441b81a3710b7e8c4be7e5a8051421441`

## Cold report (verbatim)

- Agent ID: `agent-15`
- Dispatch placeholders:
  - worktree: `/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5`
  - base: `origin/main`
  - head: `8f249f4441b81a3710b7e8c4be7e5a8051421441`
  - scratch_dir: `/tmp/pr61-cold-scratch`
  - operational_facts: Python is /Users/mj/.pyenv/versions/3.14.6/bin/python3. Run Python tests from the worktree root with PATH=/Users/mj/.pyenv/versions/3.14.6/bin:$PATH and PYTHONPATH=python/src. Targeted example: PATH=/Users/mj/.pyenv/versions/3.14.6/bin:$PATH PYTHONPATH=python/src python3 -m pytest python/tests/test_playbook_dsh_notes.py python/tests/test_playbook.py python/tests/test_docs_evidence_ledger.py -q. Full suite: same env python3 -m pytest python/tests -q (about 105 s; two pre-existing environmental failures may occur at head and are expected to be checked against a base clone as your rules require: test_doctor_github::test_a_post_auth_timeout_is_unreachable and test_event_coverage::test_the_unsupported_warning_reaches_the_doctor). Node adapter suite: env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js (requires Node 24+; bundled DSH node v24.22.3 or PATH node works). Pin check: bash tools/check-vendor-pin.sh. No dedicated repository lint gate is declared in pyproject; git diff --check is available for whitespace. There is no lint command required beyond tests.

## What the diff claims to do

Derived from the diff at `8f249f4441b81a3710b7e8c4be7e5a8051421441` alone: it absorbs upstream PACT v4.9.5 by moving the `vendor/pact-plugin` pin from `25030f8` to `edfea499`, updating the pin record and generated upstream surface/verdict corpus, and adding three generated DSH orchestrator-platform-note bullets in `python/src/pact_harness/playbook/compile.py`:

- `{team_config_path}` is literal and must be substituted manually from the DSH state root.
- Mirrored DSH inbox files are static existence witnesses and must be reported as unavailable, not empty.
- Stale `awaiting_peer_response` alarms arrive only at the next prompt or startup/resume; teammate rosters come only from lead-written task text because spawn-time `session_init` and SubagentStart `peer_inject` do not deliver them on DSH.

It documents those claims in `docs/platforms/dsh.md`, records G-70/G-71 in `docs/roadmap.md`, updates pin narrative in `docs/progress.md`, adds four substring-assertion tests in `python/tests/test_playbook_dsh_notes.py`, and raises `P8_COLLECTED` from 1106 to 1110.

## Findings

### Blocking
None found.

### Suggestions

1. **New state-root fallback description is wrong for an empty `stateRoot` config.**  
   [compile.py:100](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/python/src/pact_harness/playbook/compile.py#L100) says “the `stateRoot` config when set, else non-empty `PACT_HOME`, else `$HOME/.pact`”; [dsh.md:445–449](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/docs/platforms/dsh.md#L445-L449) and [dsh.md:628–629](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/docs/platforms/dsh.md#L628-L629) say “explicit non-empty `stateRoot` config, else non-empty `PACT_HOME`”. A fallback chain implies an empty/whitespace `stateRoot` is skipped. It is not: [forge_readiness.js:47–50](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/adapters/dsh/lib/forge_readiness.js#L47-L50) throws `TypeError('pact-dsh: stateRoot must be a non-empty path')`; only an omitted/`null`/`undefined` config falls through to `PACT_HOME`. Concrete scenario: with `{"stateRoot": ""}` and `PACT_HOME=/srv/pact`, the new documentation predicts `/srv/pact`, while `normalizeConfig` fails and the bridge never activates. State that a present-but-empty value is a configuration error.

2. **The prescribed boundary-drain string uses a reason outside the vendored enumeration while claiming it is the vendored form.**  
   [compile.py:115–117](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/python/src/pact_harness/playbook/compile.py#L115-L117) and [dsh.md:639–641](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/docs/platforms/dsh.md#L639-L641) tell every DSH teammate to emit `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages`, and assert this is the vendored `unavailable — <reason>` form. The vendored contract at [pact-agent-teams/SKILL.md:183–187](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/vendor/pact-plugin/pact-plugin/skills/pact-agent-teams/SKILL.md#L183-L187) defines `reason` as exactly `no team config path`, `missing file`, or `read error`. Concrete scenario: every Dispatch on DSH produces a boundary message that does not match the reason vocabulary the vendored prose requires. The DSH-specific explanation is meaningful and worth preserving, but the note/doc should say this is a DSH extension of the shape, or the vendored token should be chosen/adapted, rather than claiming exact conformance.

3. **“Leaves an operator-set value alone” is true only of host-process export, not of hook children.**  
   [compile.py:101–102](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/python/src/pact_harness/playbook/compile.py#L101-L102), [dsh.md:447–449](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/docs/platforms/dsh.md#L447-L449), and [dsh.md:628–629](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/docs/platforms/dsh.md#L628-L629) state the bridge leaves an operator-set `CLAUDE_CONFIG_DIR` alone and warns instead of correcting it. `exportHarvestRoot` does that for the host environment ([index.js:715–734](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/adapters/dsh/index.js#L715-L734)), but every hook child receives `CLAUDE_CONFIG_DIR=str(state_root)` unconditionally from [runtime/env.py:61](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/python/src/pact_harness/runtime/env.py#L61), overriding the inherited operator value. Concrete scenario: operator sets `CLAUDE_CONFIG_DIR=/opt/other` while the resolved state root is `~/.pact`; the orchestrator's Bash children see `/opt/other`, while hooks and team files use `~/.pact`. The new docs present the operator value as untouched without disclosing the split. They should qualify that the export is host-process-only and hook children always use the active state root.

4. **The new tests pin prose strings, not the behavior the prose claims, so they cannot detect bridge drift — and they currently bless finding 1.**  
   All four tests at [test_playbook_dsh_notes.py:119–230](/Users/mj/Sites/pact-harness/.worktrees/feat/absorb-upstream-v4.9.5/python/tests/test_playbook_dsh_notes.py#L119-L230) assert substrings in compiled notes or `docs/platforms/dsh.md`. For example, `test_v495_team_config_path_is_derived_from_the_dsh_state_root` asserts the literal phrase `` `stateRoot` config when set ``, while never exercising `resolveStateRoot`/`exportHarvestRoot`; `test_v495_boundary_drain_mirrored_inbox_is_only_a_witness` cannot fail if the bridge later starts populating mirrored inboxes. Concrete scenario: a later change makes `peer_inject` or mirrored-inbox population work, or changes precedence in `forge_readiness.js`, and all four tests remain green while the generated orchestrator instructions become false. At minimum add assertions against the bridge functions/adapter suite, or clearly call these documentation-snapshot tests rather than behavioral witnesses.

### Nitpick
None found beyond the wording points above.

## Merge-block sentence

No finding here would block a merge: the code and pin are coherent and all claims I could verify statically against the bridge/vendored hooks held except for the documentation imprecisions above; I would block a merge only if the new platform note instructed behavior that diverged from actual DSH bridge dispatch, and no such blocking divergence surfaced.

## Open questions

- **Pre-existing failures.** With the same command and interpreter, these two tests fail in the clean head clone and identically in the merge-base clone at `8ba2224bbb5d4f3f64ab8df41d9a4e5cc9277376`, so they are pre-existing under the review rules, not findings about the diff:
  - `python/tests/test_event_coverage.py::test_the_unsupported_warning_reaches_the_doctor`
  - `python/tests/test_doctor_github.py::test_a_post_auth_timeout_is_unreachable`  
  Command: `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:$PATH PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python3 -m pytest python/tests -q`.
- Does any downstream consumer parse boundary-drain reasons? A repo grep found only prose/skill references, no parser, which is why finding 2 is a suggestion rather than blocking.
- `docs/progress.md` counts such as 35 registrations, 73 artifacts, 29 hook modules, 53 conformance checks, and “verdicts unchanged” were not independently re-run via `pact upstream verify/conformance/replay`; they are consistent with the submodule diff counts (24 changed files; 3 changed hook modules plus 12 changed prose artifacts).

## Coverage boundary and receipt

**Worktree state:** HEAD at start and end `8f249f4441b81a3710b7e8c4be7e5a8051421441`; `git status --porcelain --untracked-files=all` at start and end showed only `?? docs/review/absorb-upstream-v4.9.5-peer-review.md`. All executed Python/Node tests ran in local clones under `/tmp/pr61-cold-scratch` built from the worktree's local repository path with remotes removed and the local vendor submodule checked out at the matching commit:

- `/tmp/pr61-cold-scratch/pr61-head-clone` at `8f249f4441b81a3710b7e8c4be7e5a8051421441`
- `/tmp/pr61-cold-scratch/pr61-base-clone` at merge-base `8ba2224bbb5d4f3f64ab8df41d9a4e5cc9277376`

Each clone's `git status --porcelain --untracked-files=all` was clean before and after every reported command; no reproduced changed paths were observed.

| Check | Result |
|---|---|
| Targeted pytest in head clone: `test_playbook_dsh_notes.py test_playbook.py test_docs_evidence_ledger.py -q` | 53 passed, 1 warning, exit 0 |
| Full pytest in head clone | 2 failed, 1107 passed, 1 skipped, 1 warning, 107.06 s |
| Full pytest in base clone, same command/interpreter | 2 failed, 1103 passed, 1 skipped, 1 warning, 119.62 s — same two tests |
| `pytest --collect-only python/tests -q` | 1110 collected, matching `P8_COLLECTED = 1110` |
| Node in head clone: `env -u CLAUDE_CONFIG_DIR PATH=/Users/mj/n/bin:$PATH node --test adapters/dsh/test/*.test.js` (Node v26.13.1) | 283 tests, 283 pass, 0 fail, exit 0 |
| `bash tools/check-vendor-pin.sh` | `check-vendor-pin: OK PACT v4.9.5 v4.9.5 edfea49920a2`, exit 0 |
| `git diff --check 8ba2224… 8f249f4…` | exit 0, no whitespace errors |

Logs: `/tmp/pr61-cold-scratch/full-head.out`, `/tmp/pr61-cold-scratch/full-base.out`, `/tmp/pr61-cold-scratch/node-run.out`, `/tmp/pr61-cold-scratch/collect.out`.

**Changed paths whose diff hunks I read in full:** `python/src/pact_harness/playbook/compile.py`, `python/tests/test_playbook_dsh_notes.py`, `python/tests/test_playbook.py`, `python/tests/test_docs_evidence_ledger.py`, `docs/platforms/dsh.md`, `docs/progress.md`, `docs/roadmap.md`, `harness/pact-pin.json`.

**Changed paths only partially read or not read:**

- `harness/corpus/pact-4.9.5.json`: not read line-by-line (538-line generated verdict baseline); judged generated data not review-relevant line-by-line, exercised by the full suite/pin tooling.
- `harness/upstream-surface.v1.json`: read diff stat and first 80 lines only; generated hash/size snapshot, not review-relevant line-by-line.
- `vendor/pact-plugin` gitlink and upstream contents: read submodule diff stat across all 24 files and selected upstream hunks (`hooks/peer_inject.py`, `hooks/shared/session_journal.py`, relevant `skills/pact-agent-teams/SKILL.md`, contract lines in `skills/pact-teachback/SKILL.md`, `hooks/missed_wake_scan.py`, `hooks/hooks.json`); did not read every upstream test/doc hunk — vendored release, reviewed adapter-facing claims.
- `docs/architecture/absorb-upstream-v4.9.5.md`, `docs/preparation/absorb-upstream-v4.9.5.md`, `docs/review/absorb-upstream-v4.9.5-test-report.md`: not read at all; AVOID-path author artifacts.

**Supporting paths inspected for claims:** `adapters/dsh/index.js`, `adapters/dsh/lib/events.js`, `adapters/dsh/lib/forge_readiness.js`, `adapters/dsh/lib/team.js`, `adapters/dsh/lib/decisions.js`, `adapters/dsh/lib/worker.js`, `python/src/pact_harness/runtime/env.py`, `python/src/pact_harness/runtime/warm.py`, `python/src/pact_harness/runtime/decode.py`, `python/src/pact_harness/paths.py`, and the vendored hook/contract files cited above.

**Commands not run:** `pact upstream verify`, `pact upstream conformance`, `pact upstream replay`, `git diff --check` against a remote URL, and any runtime mutation probe of boundary-drain or peer-roster behavior; I did not start a DSH session or message teammates, per the read-only/no-SendMessage constraints.

## Warm reviewers (round 1)

All four were freshly spawned under distinct names, reviewed read-only at HEAD `8f249f4441b81a3710b7e8c4be7e5a8051421441`, and their HANDOFFs were accepted on the notify payload.

### pr61-architect — task-136 (HANDOFF accepted)

**Verdict: BLOCKING finding B1; SUGGESTION S1; NITPICK N1.** Pin/vendor/progress/roadmap/release-state checks clean (vendor at edfea499 = tag v4.9.5; 15 classified differences; prepared-not-released honest; G-70/G-71 OPEN; no CHANGELOG/manifest/RELEASED_PIN_VERSIONS/adapter/vendor edits). Targeted 6 files: 105 passed.

- **B1 — BLOCKING — false 'lead-only delivery' premise.** `python/src/pact_harness/playbook/compile.py:106-110` says the platform notes reach only the orchestrator persona and teammates receive only their persona body; `docs/platforms/dsh.md:630-635`, `docs/architecture/absorb-upstream-v4.9.5.md:15,111,133,169,188,200`, the `python/tests/test_playbook_dsh_notes.py:120-122,133-134` assertions/comment, and the test report §6.1 (marks the claim TRUE) repeat it. A spawned DSH teammate receives the full `pact:orchestrator` system-prompt section, including the platform notes: `adapters/dsh/index.js:324-355` `registerPersona` registers `[orchestrator.body, playbook.platform_notes, DSH_NAMING_NOTES]` as section `pact:orchestrator`; `:496-503` `registerPactAgent` calls `subagents.startActivation({... parent: exec.agent ...})`, default provider `spawn`, and the host inherits the parent section into the child. Direct evidence: the spawned architect reviewer's own system prompt contained that persona and its notes. The mitigation (repeat resolved Team config path / `Your peers` / boundary-drain in every Task B and bootstrap secretary spawn) remains correct and necessary because the inherited note is static: no resolved path, no live roster. Reword the premise, update the listed docs/tests/report; no runtime change.
- **S1 — SUGGESTION.** `compile.py:117` calls the DSH-specific boundary-drain reason 'the vendored `unavailable — <reason>` form'; vendored `skills/pact-agent-teams/SKILL.md:183-187` enumerates only no team config path / missing file / read error. Keep the marker exact but describe it as a DSH-specific reason under the vendored `unavailable — <reason>` template. Update compile.py, `docs/architecture` (:16,:112,:134), `docs/platforms/dsh.md:636-642` (roadmap G-70 optional).
- **N1 — NITPICK.** `compile.py:98-102` should state explicitly that when an operator-set `CLAUDE_CONFIG_DIR` differs from the bridge state root, vendored `{config_dir}` substitution points at the operator value while the bridge state root still wins for PACT mirror derivation.

### pr61-test — task-138 (HANDOFF accepted)

**Verdict: PASS, zero blocking findings; non-blocking observations O1-O3.** Independently measured: targeted 7 files 161 passed; collect 1110; full suite 1107 passed, 2 failed (only pre-existing environmental F1/F2), 1 skipped; Node 283/283 (v26.13.1; bundled v24 also per earlier evidence); compiled notes 6428 chars; 15-arm mutation matrix reproduced controls (M1-M9,M12-M15 etc.).

- **O1.** `python/tests/test_playbook_dsh_notes.py:226,230` assert `Team config: {team_config_path}.` / `Team config: {` anywhere in `bootstrap.body`; bootstrap.md's own documentation prose quotes both, so a concrete relative substitution in the actual spawn prompt would not fail; only `:227-229` negative prefix checks catch `/ ~ <`. Strengthen to assert the actual launch fragment (e.g. `Team config: {team_config_path}. As your FIRST action`) or exact count.
- **O2.** The F4 live-doc guard at `test_playbook_dsh_notes.py:183-205` has no negative-control assertion for the withdrawn false roster/spawn-time claim in `docs/platforms/dsh.md`; re-inserting that false sentence inside the corrected bullet stays green (M11). Add a negative assertion.
- **O3.** `docs/architecture/absorb-upstream-v4.9.5.md:171` describes the F3 assertions but omits the F4 live-doc guard; doc drift.

### pr61-coder — task-140 (HANDOFF accepted)

**Verdict: changes recommended before merge — MEDIUM M1, LOW L1, NIT N1.** Targeted 7 files 161 passed; full Python 1107 passed / 2 pre-existing environmental failures / 1 skipped; worktree untouched; Node relied on prior evidence.

- **M1 — MEDIUM truthfulness.** `compile.py:121-131`, `docs/platforms/dsh.md:643-652`, `docs/roadmap.md:148` (G-71), `docs/architecture/absorb-upstream-v4.9.5.md:17,55,67,80,133,135`, `docs/preparation/absorb-upstream-v4.9.5.md:93`, `docs/review/absorb-upstream-v4.9.5-test-report.md:14`, and `python/tests/test_playbook_dsh_notes.py:178,205` (also :164-166,175-180) assert the lead's dispatch task-text `Your peers:` line is the 'only roster channel' on DSH. That absolute is false: native DSH `list_agents` exposes the live teammate roster to PACT teammates. Direct witness: this review teammate called `list_agents({})` and saw 48 entries including lead, secretary and the concurrent PR #61 reviewers. True narrower claim: vendored spawn-time `session_init` injects no peer list on DSH (child session id, no lead-derived mirror) and `SubagentStart` `peer_inject` output is discarded, so the task-text line is the PACT dispatch convention and must be repeated in every Task B description — not the only roster channel. Update all listed docs/tests and report wording.
- **L1 — LOW precision.** Same vocabulary issue as S1: the DSH boundary-drain reason is a DSH-specific extension under the vendored `unavailable — <reason>` form, not one of the vendored enumerated reasons; hooks never parse boundary-drain so no runtime break.
- **N1 — NIT test hygiene.** `test_v495_peer_wait_alarm_timing_is_stated_honestly` uses the skip-capable `dsh_notes` fixture yet asserts `paths.find_harness_root() is not None` and reads live checkout `docs/platforms/dsh.md` at `:187-189`: generated-notes test coupled to checkout docs. Skip live-doc assertions when no harness root, or move them to a docs test.

### pr61-devops — task-142 (HANDOFF accepted)

**Verdict: no blocking findings in pin provenance / sync outputs / CI-release-state safety; three non-blocking documentation-accuracy nitpicks.** Independent checks: gitlink/pin/manifest/surface/corpus all 4.9.5 edfea49920a2… v4.9.5; check-vendor-pin OK; upstream verify ok true 35 registrations/29 modules/73 artifacts; diff L0; conformance 53 checks/24 frames/35/35/0 failures; playbook 13/13/22/3/21 warnings []; manifests remain 0.11.1; no release/tag changes; release radar pin current; Python 1107 passed/2 known env failures/1 skipped; bundled Node v24.22.3 283/283; changed upstream tests 760 passed. Caveat: full pinned upstream suite not run locally due pre-existing UnicodeEncodeError under Python 3.14.6/macOS; CI Python 3.12 Ubuntu authoritative.

- **D1.** `docs/architecture/upstream-pin-matcher-vocabulary.md:8` still says 'Current pin after PR B: v4.9.4 (`25030f89`)' (untouched pre-existing live-status annotation in a frozen PR A contract). Refresh to v4.9.5 or reword historical so it no longer contradicts the current pin.
- **D2.** `docs/progress.md:325` 'prepared on this branch' becomes stale the moment PR #61 merges (same branch-relative class corrected for v4.9.4). Drop 'on this branch'; update `test_docs_claims.py` and report quotations if they pin the exact sentence.
- **D3.** `docs/progress.md:320-321` says 'G-53 covering the sync pipeline's corpus-harvest gap', but `docs/roadmap.md:113` marks G-53 DONE (PR #23; harvests parity corpus when `PACT_UPSTREAM_REPO` is set). The real cause here is the optional env var was unset during sync. Reword accurately and align the honest-state assertion in `test_docs_claims.py`.

## Lead disposition (warm findings)

Under the user's standing instruction that **every** peer-review finding is fixed regardless of severity, B1, S1, N1 (architect), O1, O2, O3 (test), M1, L1, N1 (coder), D1, D2, D3 (devops) are all accepted for remediation in this PR. L1 and S1 are the same vocabulary item. Remediation started only after the cold reviewer completed, so its reading was not raced by edits.

### Cold findings — all accepted for remediation

The cold reviewer reported no merge-blocking finding and four suggestions. The lead independently confirmed the cited code behavior and accepted all four under the same no-residual standard:

- **C1 — state-root fallback wording.** `resolveStateRoot` (`adapters/dsh/lib/forge_readiness.js:45-69`) throws `TypeError('pact-dsh: stateRoot must be a non-empty path')` for a present empty/whitespace/non-string `stateRoot`, and throws for `..`; only omitted/null falls through to `PACT_HOME`/`$HOME/.pact`. Reword `compile.py:100`, `docs/platforms/dsh.md:445-449,628-629` (and architecture) to say a present-but-empty `stateRoot` is a configuration error with no fallback.
- **C2 — boundary-drain reason vocabulary.** Same correction as S1/L1: keep the exact DSH marker, describe its reason as a DSH-specific extension in the vendored `unavailable — <reason>` shape/template rather than a vendored-enumerated reason.
- **C3 — operator-set `CLAUDE_CONFIG_DIR` is host-only.** `exportHarvestRoot` (`adapters/dsh/index.js:715-734`) preserves an operator-set value in the host process and warns, but `build_hook_env` (`python/src/pact_harness/runtime/env.py:61`) unconditionally sets `values["CLAUDE_CONFIG_DIR"] = str(state_root)` for hook children. Docs must state this split, that hooks/team files use the active bridge state root, and that the lead must derive the Team config path from the bridge state root rather than assume its shell value equals it. This also resolves architect N1.
- **C4 — prose-snapshot tests vs behavioral witnesses.** The four new tests assert compiled/doc strings only and cannot detect bridge drift. Label them explicitly as documentation-snapshot/drift guards and add behavioral coverage for the claimed runtime facts: state-root resolution/empty-config error, host-only export vs hook-env override, and mirrored-inbox witness behavior where the adapter harness can exercise it.

### Remediation assignment

Reused the warm backend-coder reviewer as fixer (`pr61-coder`): teachback gate task-143, work task-144, variety 10. The work brief maps every finding above (including devops D1-D3 and test O1-O3/N1) to required changes, verification and mutation witnesses. Fixer commits on top of 8f249f4441b81a3710b7e8c4be7e5a8051421441 without pushing; lead reviews before push, then verify-only re-review follows.

## Round 1 status

- Warm reviewers: all four HANDOFFs accepted (task-136, task-138, task-140, task-142 completed).
- Cold reviewer: report received verbatim above; no cold-held material remains.
- Round-1 verdict: **changes required before merge** — one BLOCKING truthfulness finding (B1) plus accepted suggestions/nitpicks; no finding deferred.
- Review task-134 stays in_progress through remediation and verification.

### Round-1 remediation verified (2026-12-15)

- Fixer: `pr61-coder`, task-144 (gate task-143 accepted). Remediation commit **`ee820cd3154ffb666849d3bdc214be4ccb1e7e31`** (`ee820cd`, amended from `0e20827` before any push) sits atop reviewed head `8f249f4`; 15 files, +574/-219; worktree clean.
- Every accepted finding is addressed: C1/A4 invalid present `stateRoot` throws and does not fall back; C2/S1/L1 and A3 describe the boundary-drain reason as a deliberate DSH-specific extension under the vendored template with the exact marker unchanged and no parser; C3/A5 distinguishes host-only conditional `CLAUDE_CONFIG_DIR` export from unconditional hook-child override; A1 corrects the lead-only premise (static generated notes are inherited by spawned teammates but contain no resolved path or live roster, so the lead carries resolved details into every Task B and bootstrap substitution); A2/M1 record native `list_agents` and rescope G-71 to missing PACT vendored roster delivery and deferred alarm timing; C4/B3/B4 decouple prose-snapshot tests from live docs and add behavioral adapter/runtime tests; B1/O1 guards the exact bootstrap secretary spawn line; O2/B2 adds negative controls; D1-D3 correct historical/current pin, branch-relative, and G-53 wording; B6 preserves dated corrections/errata and original report history.
- Lead's first re-review rejected the handoff on a residual weak assertion in `python/tests/test_docs_claims.py` (the roadmap guard still passed if G-71 dropped `not `). Fixer amended to `ee820cd`: requires `not the only discovery channel`, forbids `is the only discovery channel`, keeps `only roster channel` absent, and aligns architecture §6.2. Fixer's mutation witness: corrected wording passes, dropping `not ` fails at line 282, restored passes.
- Lead independent verification at `ee820cd`: `git diff --check 8f249f4..HEAD` exit 0; targeted docs/playbook/runtime pytest 66 passed, 1 warning; full Node suite 286/286 pass on Node v26.13.1. Fixer full Python report: 1111 passed, 1 skipped, 2 failed (only pre-existing baseline F1/F2 environmental tests); collection 1114 equals `P8_COLLECTED`; Node 286/286 on both v24.22.3 and v26.13.1; pin check and conformance OK; 11 mutation witnesses red as recorded in the handoff.
- Task-144 accepted and completed (rev 5). Product/docs remediation is merged into the PR branch; next is verify-only re-review of this remediation commit.

## Round 2 — verify-only re-review of round-1 remediation (2026-12-15)

- Reviewed HEAD: `337bc7afc49614dc2596407f196adc514d12cb29` (`337bc7a`, lead peer-review record atop remediation `ee820cd` atop original reviewed `8f249f4`). The four round-1 warm reviewers were reused (no respawn) and accepted after teachback gates task-145/147/149/151 and work tasks task-146/148/150/152.
- **pr61-architect — PASS, zero residual findings.** Verified B1, S1, N1 and C1-C3 fixed against bridge/runtime source, generated notes and live docs: static notes are inherited by spawned teammates but carry no resolved path/live roster, lead carries resolved details into every Task B and bootstrap spawn; boundary-drain reason is a deliberate DSH extension under vendored template, not enumerated, exact marker unchanged and no parser; present invalid `stateRoot` throws/does not activate with no fallback; host-only conditional export leaves mismatch, hook children always get active root; native `list_agents` distinguished and G-71 rescoped OPEN. Independent targeted 9-file pytest 213 passed; Node 286/286; playbook build 13/13/22/3/21, warnings [], 7360-char notes audited. Historical progress G-53 wording outside current paragraph is pre-existing history.
- **pr61-coder — CLEAN, zero residual findings.** Verified M1/L1/N1 fixed and C4 witnesses exercised shipped functions: `resolveStateRoot`/`normalizeConfig` throws and fallbacks, `exportHarvestRoot` host-only warning/preservation, `build_hook_env` override, and lifecycle wake-ledger with byte-identical static empty mirror honestly scoped to bridge behavior on a host success envelope (G-70 stays OPEN). Independent full Python 2 failed/1111 passed/1 skipped (only pre-existing F1/F2), Node 286/286 on v26.13.1 and v24.22.3; 12 mutation probes red as expected; playbook counts and literal placeholder correct; no runtime/vendor/release/scope violation.
- **pr61-test — NOT CLEAN; one MEDIUM residual O2.** O1 fixed (compiled secretary spawn-line mutation fails exact prefix assertion), O3 fixed, C4 behavioral witnesses sound and honestly scoped, 1114 collected equals P8_COLLECTED, skip registry unchanged, Node 286/286. Residual: `python/tests/test_docs_claims.py::test_dsh_v495_contract_docs_state_the_corrected_limits` forbidden list at lines 247-255 lacked the withdrawn positive roster sentence; inserting the original lowercase clause into the corrected alarm bullet let both live-doc tests pass (2 passed), and a capitalized standalone variant left all of test_docs_claims.py green (11 passed). The generated-notes guard caught only compile.py notes; live docs were uncovered.
- **pr61-devops — PASS with one non-blocking residual R2-D1.** D1/D2/D3 fixed; vendor/pin/corpus/surface consistent at v4.9.5 `edfea499`, `check-vendor-pin` OK, verify/conformance OK, playbook notes 3 v4.9.5 markers, full Python only pre-existing F1/F2 (1111 passed/1 skipped, 1114 collected), bundled Node v24.22.3 286/286, no release/tag/manifest/CHANGELOG/version change. Residual: living architecture §8 at line 209 said corrective commit atop `8f249f4` was 'not pushed', now stale after push to `337bc7a`. Lead found companion stale process wording at line 39 ('untracked review record', now committed by lead).
- Tasks task-146/148/150/152 accepted and completed. Under the user's zero-residual standard, both reported residuals and the companion wording are fixed before final re-review.

### Round-2 residual corrections verified (2026-12-15)

- Fixer: `pr61-coder`, gate task-153/work task-154 accepted and completed. Commit **`14349fb89ee5418bf2d15ee4e3ff3dac5acc9bad`** (`14349fb`) atop `337bc7a`, two files (+17/-7): `python/tests/test_docs_claims.py`, `docs/architecture/absorb-upstream-v4.9.5.md`; worktree clean; lead peer-review record untouched.
- O2 fixed: live-doc guard adds the unanchored withdrawn substring `a teammate's roster arrives through `session_init` at spawn` to forbidden and compares whitespace-normalized casefolded forms on both sides, so lowercase continuation, rewrapped text and capitalized standalone variants are rejected; all prior entries/guards stay intact. Architecture §6.1/§6.2 describe generated vs live guards accurately. Fixer's disposable mutation witnesses: restored lowercase clause and capitalized standalone sentence each fail at `test_docs_claims.py:264`; restored truthful docs pass. Lead independently inspected the casefold logic and ran targeted 66 tests passed, 1 warning, exit 0.
- R2-D1 and companion fixed: architecture line 39 is now timeless (lead maintains/commits the peer-review record; implementer does not edit it); §8 line 209 now records the actual pushed state of `ee820cd` with lead record `337bc7a`, no stale 'not pushed'/'untracked' current claim; dated round-2 amendment added. Targeted pytest 66 passed; collect-only 1114; `git diff --check` exit 0.
- Task-154 accepted and completed; commit pushed to PR #61 branch. Next: final verify-only check by the two reviewers who raised residuals.

## Round 3 — final verify-only re-review of round-2 corrections (2026-12-15)

- Reviewed HEAD `091bc53ad6579d8aa956fa3a3b4c805e641bd4e4` (`091bc53`). The two warm reviewers who raised round-2 residuals were reused (no respawn), each accepted after a teachback gate: pr61-test gate task-155/work task-156; pr61-devops gate task-157/work task-158. Both later accepted and completed.
- **pr61-test — PASS/CLEAN, zero residual product/test/doc-contract findings.** Verified `337bc7a..091bc53` touches only `python/tests/test_docs_claims.py`, `docs/architecture/absorb-upstream-v4.9.5.md`, and the lead review record; `14349fb` is test + architecture only (+17/-7), `091bc53` review record only (+17). Independently reproduced O2 red on a disposable copy: lowercase continuation, capitalized standalone, and rewrapped capitalized withdrawn roster-at-spawn each fail `python/tests/test_docs_claims.py:264` with hit `["a teammate's roster arrives through \`session_init\` at spawn"]`; prior `only roster channel` control also fails at `:264`; all seven prior forbidden entries and the distinct generated-notes guard are intact. Restored docs byte-identical (SHA-256), test file green, no tracked edits, worktree clean. Targeted 9 files 213 passed, 1 warning, 5.25 s; collect-only 1114 equals `P8_COLLECTED`, no new skip/xfail; full Python 2 failed/1111 passed/1 skipped in 103.88 s, only known environmental F1 `test_doctor_github.py::test_a_post_auth_timeout_is_unreachable` and F2 `test_event_coverage.py::test_the_unsupported_warning_reaches_the_doctor`; clean-env Node 286/286. Architecture lines 13, 41, 161, 168, 210-211 accurately describe the guard and pushed state.
- **Lead-owned hygiene item accepted.** Tester flagged `git show --check 091bc53` reports `docs/review/absorb-upstream-v4.9.5-peer-review.md:181: new blank line at EOF` (extra trailing blank lines from the lead's round-2 record commit). No product/test/doc-contract impact, but under the zero-residual standard the lead removes it in the round-3 record commit and verifies `git show --check` is clean.
- **pr61-devops — R2 findings fixed, one remaining low regression-guard gap R3-D1 accepted by lead.** Confirmed R2-D1 fixed: architecture line 211 records `ee820cd3154ffb666849d3bdc214be4ccb1e7e31` and lead record `337bc7afc49614dc2596407f196adc514d12cb29` as pushed after verification; `git log` and `git ls-remote` at `091bc53` prove both are pushed ancestors. Lead companion fixed: dated round-2 amendment at line 13 and scope at line 41 accurately state the lead maintains/commits its review record, distinguish live-doc guard from unchanged generated-notes guard, and reference completed task-154. Scope diff `337bc7a..HEAD` exactly architecture doc + test_docs_claims + lead record; diff for vendor/harness/adapters/python/src/tools/.github/CHANGELOG/docs/releases/manifests empty; versions remain 0.11.1, no tag at HEAD. `tools/check-vendor-pin.sh` exit 0 (`OK PACT v4.9.5 ... edfea49920a2`); conformance exit 0 (53 checks, 35 registrations exercised, 24 frames, 0 failures); targeted four files 64 passed. Live-doc guard witnessed red on three in-memory mutations at `test_docs_claims.py:264`. R3-D1: `python/tests/test_playbook_dsh_notes.py:213` generated-notes negative control was exact lowercase case-sensitive; injecting capitalized standalone `A teammate's roster arrives through \`session_init\` at spawn. ` before the truthful sentence in `compile._PLATFORM_NOTES['dsh']` gave 14 passed exit 0 with mutation present, while lowercase injection failed `:213`. Current generated notes are truthful and the then-current architecture honestly said the guard was unchanged/lowercase-only, so not a present false claim; but a future compile.py edit reintroducing the false guidance with capitalization/reflow would ship with the guard green. Lead accepted R3-D1 under the zero-residual standard and dispatched hardening rather than deferring it.

### Round-3 residual corrections verified (2026-12-15)

- Fixer: `pr61-coder`, gate task-159/work task-160 accepted and completed. Corrective commit **`12de9c67652d339b4d2f50224d3e61daafc9fb26`** (`12de9c6`) atop `091bc53`, exactly two files (+34/-14): `python/tests/test_playbook_dsh_notes.py` and `docs/architecture/absorb-upstream-v4.9.5.md`. Worktree clean; lead review record untouched; no runtime/compiler/vendor/pin/release/manifest/CHANGELOG edit; collect-only 1114 unchanged.
- R3-D1 fixed: module-local `_normalise_for_negative_control(text)` collapses whitespace and casefolds (`re.sub(r"\s+", " ", text).strip().casefold()`); the test applies it to both generated notes and all three withdrawn claims (roster-at-spawn and both channel-exclusivity phrases), then asserts the hits list is empty with offending claims named. Positive prose snapshots remain exact; the older unrelated line-184 negative control is unchanged. Architecture status, dated round-3 amendment, section 6.1 item 3 and section 6.2 wording updated truthfully; round-2 amendment preserved in past tense. Fixer's disposable-copy mutation witnesses: baseline and restored pass; lowercase continuation, capitalized standalone, and capitalized rewrapped roster-at-spawn injections into generated notes each fail the target test at line 233 naming the offending claim. Fixer verification: targeted four-file 64 passed; full Python 1111 passed/1 skipped/2 failed (only known F1/F2), 1114 collected; `git diff --check` exit 0.
- Lead pre-acceptance review: test hardening approved. The fixer's first local commit `80654b6` contained wording in its new architecture round-3 amendment/acceptance ('no amend and no push') that would turn stale once the lead publishes; lead requested a timeless actor/time statement before acceptance. Fixer amended the unpushed commit to `12de9c6` with test code unchanged, stating the fixer produced the commit atop `091bc53` without amending or pushing and the lead publishes it with the review record after verification. Lead inspected the diff, confirmed six-field handoff and `git show --check`/`git diff --check` exit 0, independently ran targeted four-file suite 64 passed, 1 warning, collect-only 1114. Lead's own trailing-blank-lines hygiene is fixed in this round-3 review-record commit.
- Task-160 accepted and completed. Commits `12de9c6` and this review-record update are pushed to PR #61 branch; next is a brief final verify-only confirmation by the two warm reviewers that round-3 residuals are closed.
