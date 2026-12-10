# PR B — independent test report: v4.9.4 absorb + 0.10.1 release prep

Status: **PASS** (one recorded documentation divergence, not blocking; no product defect found in PR B scope)
Date: 2026-12-10
Branch: upstream-pin-absorb @ 1b5906a
Pin: **v4.9.4 / 25030f89b95bc7575e80eb5fa68b39c1e29017db / tag v4.9.4**; submodule gitlink 25030f89
Reviewer: test-engineer (independent; every count below was re-measured in this session, none carried from the coder HANDOFF)
Environment: macOS; pyenv Python 3.14.6; bundled DSH node v24.21.0; PYTHONPATH=python/src; node suite with env -u CLAUDE_CONFIG_DIR and the explicit v24 glob; v4.9.4 comparison tree at /tmp/pact-up-v494 (HEAD 25030f89, clean, version 4.9.4).

## Verdict

PR B meets the plan's nine-item acceptance. The absorb is real: pin, gitlink and submodule are all 25030f89 (v4.9.4), the surface manifest matches the tree at L0, the new verdict baseline replays clean and the old baseline shows an added-only delta naming exactly the five launcher cells. W-B2 collects and RUNS green against the real vendored launcher (no skip, no stub). The shadow matrix row is enforced by the runtime loader: flipping it to enforce in a scratch copy makes the loader refuse it as `gate_enforced_without_parity` and the doctor exits 1. Three mutation controls were shown RED with named failing tests and reverted. One divergence is recorded: the "L2 / 73" count is absorb-commit-scoped, while the same comparison at HEAD yields L2 / 75 because the inspect extension adds two tool-set entries; the plan's "75" is a different number from a different cause.

## 1. Acceptance, measured

| Item | Command | Result |
|---|---|---|
| Pin + gitlink | `jq '{pactVersion,commit,tag}' harness/pact-pin.json`; `git ls-tree HEAD vendor/pact-plugin`; `git submodule status` | 4.9.4 / 25030f89 / v4.9.4; gitlink 25030f89; submodule v4.9.4 |
| Registry facts | HookRegistry over the resolved plugin root | **35 registrations / 13 events / 29 modules**; 9 distinct matchers; 35 commands |
| Python suite | `pytest python/tests -q` (node on PATH, env -u CLAUDE_CONFIG_DIR) | **994 passed, 1 skipped, 995 collected**, 228.84 s |
| Node bridge | `node --test adapters/dsh/test/*.test.js` | **247/247 pass**, 3.54 s |
| Conformance | `pact conformance` | **53 checks across 24 frames; 35/35 registrations; 0 failures** |
| Doctor T0 | `pact doctor --require-tier T0` | **exit 0**; registry 35/13/29; coverage 34/35 reachable (1 declared unsupported); vendor 25030f89 (v4.9.4) |
| verify, pinned tree | `pact upstream verify --plugin-root vendor/pact-plugin --json` | **ok=true, 0 errors** |
| verify, v4.9.4 clone | `pact upstream verify --plugin-root /tmp/pact-up-v494/pact-plugin --json` | **ok=true, 0 errors** |
| Manifest vs tree | `pact upstream diff harness/upstream-surface.v1.json vendor/pact-plugin --json` | **L0**, 0 differences |
| Surface diff | old manifest (`dba3e25^:harness/upstream-surface.v1.json`) vs the absorb commit manifest | **L2 / 73** (breakdown below) |
| Commands count | `test_claude_code_bridged.py` + registry | **35**, not 34 |
| Collection pin | `P8_COLLECTED` | **995** = 994 passed + 1 skipped |
| Release prep | manifests + CHANGELOG | **0.10.1** in `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `adapters/dsh/package.json`; CHANGELOG `v0.10.1 — prepared (not tagged; PR pending)` |

The 1 default-firing skip remains the G-64 opt-in live-store leg; no new default skip was introduced.

## 2. Corpus baseline replay

Convention read at `docs/upstream-suite.md` "What a green replay means across a pin bump": a new registration adds cells under `added` with `changes` and `removed` empty; that is a review signal, not a failure; a changed existing verdict is the red; `tools/sync-upstream.sh` exits 3 on the added-only case.

| Replay | Command | Result |
|---|---|---|
| New baseline | `pact corpus replay harness/corpus/pact-4.9.4.json --plugin-root vendor/pact-plugin --json` | **ok=true**, changes 0 / added 0 / removed 0, **53 cells**; baseline header pactVersion 4.9.4, pactCommit 25030f89 |
| Old baseline | `pact corpus replay harness/corpus/pact-4.9.1.json --plugin-root vendor/pact-plugin --json` | **ok=false by design**, changes `[]`, removed `[]`, added exactly **5** cells: `pre-tool-{agent,bash,edit,task-update,write}|PreToolUse|acceptance_stall_launcher` |

The documented convention matches what the tool computes. The script's exit-3 path was read in `tools/sync-upstream.sh` (old-baseline replay nonzero → `STATUS=3`, "review required; nothing was committed"). The old baseline file was not modified by the absorb commit.

## 3. W-B2 — collected and RUNNING, not skipped

`pytest python/tests/test_matcher_bridge_witness.py --collect-only -q` lists 7 tests including `test_the_real_stall_gate_receives_agent_and_write`. Running that node:

    env -u CLAUDE_CONFIG_DIR PATH=<node-v24>:... PYTHONPATH=python/src python -m pytest \
      python/tests/test_matcher_bridge_witness.py::test_the_real_stall_gate_receives_agent_and_write -q
    -> 1 passed in 2.71 s

The test resolves the real plugin root, asserts `vendor/pact-plugin/pact-plugin/hooks/acceptance_stall_launcher.py` is a file (measured 1118 bytes, launcher docstring imports `acceptance_stall_gate.py` and calls its main), builds the frame through `ClaudeCodeAdapter` on the harness ABI path (it does not exercise the DSH bridge), selects through `HookRegistry.from_plugin_root`, executes through `run_event`, and asserts the launcher's registration ran with `launch_error is None`, `timed_out is False`, `exit == 0` and no `Traceback` for both Agent and Write. No skip marker and no stub path: a missing launcher is an assertion failure.

## 4. Shadow matrix row and runtime enforcement

The SSOT row (`docs/conformance/gate-matrix.json`) is present with gate/hook `acceptance_stall_launcher`, event PreToolUse, the exact anchored v4.9.4 matcher, control `deny`, `mode: shadow`, `parity: absent`, witness W-B2 + W-APR-1, and `promotion.eligible: false` with the P2/P3 blockers. Constants are **15 rows / 13 gates / 2 policies**; `adapters/dsh/test/approval.test.js` asserts `rows.length == 15` and maps `acceptance_stall_launcher: 'deny'`; the rendered `docs/platforms/dsh.md` block contains the row and `test_the_docs_block_equals_the_rendered_matrix` binds it.

Runtime-loader probe (scratch copy at HEAD): setting the row's `mode` to `enforce` (parity still absent) makes the loader read `mode=enforce, parity=absent` and `evaluate_matrix` report `gate_enforced_without_parity: acceptance_stall_launcher`; `pact doctor --require-tier T0` exits 1. The row cannot be silently promoted to enforcement from shadow without a parity witness — which is why shadow is safe today.

## 5. Bindings and mutation controls

The surface binding asserts every candidate (matcher tokens + tool-set values) is in `gate_vocabulary()`, every declared `source` resolves to a registration carrying the name, and every declared name is carried by the surface. The mutating binding asserts each `mutating` flag equals the absorbed `_COUNTED_TOOL_NAMES` membership (wrappers are exactly `{REPL, Poll}` and disjoint).

All controls ran in a detached scratch worktree at 1b5906a with the submodule at 25030f89; the PR worktree was never mutated. Each was restored with `git checkout` and the tree verified clean.

| # | Mutation | Predicted | RED evidence (failing test ids, verbatim) |
|---|---|---|---|
| A | Drop the `acceptance_stall_launcher` row from the matrix (15 → 14) | matrix completeness/comparison reds | 4 failed: `test_the_matrix_has_the_fifteen_declared_rows`, `test_hook_rows_match_the_vendored_registry`, `test_every_control_surface_registration_has_a_row`, `test_the_docs_block_equals_the_rendered_matrix` |
| B | Resolve one declared source to a nonexistent hook (`matcher:PreToolUse:no_such_hook`) | surface binding reds | `test_the_pinned_surface_is_bound_to_the_gate_vocabulary` failed; the frozen-structure test also failed |
| C | Flip `REPL.mutating` False → True | mutating binding reds | `test_the_declared_mutating_flags_are_bound_to_the_absorbed_gate` failed; the frozen-structure test also failed |

## 6. Coder claim corrections, checked

- **L2 / 73 vs plan 75 — both numbers are right for different trees, and the plan's 75 is not vindicated.** At the absorb commit (`dba3e25`) the old-vs-new surface diff is L2 with **73** differences: 1 registration-added, 1 matcher-group-added, 15 matcher-added, 2 module-added, 49 module-changed, 5 artifact-changed. The plan's pre-PR-A 75 included two bogus tokens (`'^(Agent'`, `'Write)$'`) from the naive split, so the coder's 73 is the correct absorb-scoped number. At HEAD, the same comparison is L2 / **75** because the inspect extension (`8481992`) adds `_COUNTED_TOOL_NAMES` and `_WRAPPER_TOOLS` as 2 tool-set-added differences. See F1.
- **Commands 35 not 34 — confirmed.** The registry has 35 hook commands, `test_claude_code_bridged.py` asserts `result.commands == 35`, and the plan Appendix A "do not touch commands == 34" note was the false friend the coder recorded.
- **P8_COLLECTED 995 — confirmed** by collection and by the self-measuring test.

## 7. Findings

**F1 — LOW, documentation accuracy: the "L2 / 73" sentence is absorb-scoped.** The CHANGELOG prepared entry and the absorb commit message state "L2 / 73 classified differences" without scope. Measured: 73 at `dba3e25`; 75 at HEAD (the same comparison including the inspect extension's 2 tool-set additions). The PR's total surface delta is therefore 75, with 73 attributable to the absorb and 2 to the tool-set extraction. Recommend qualifying the sentence at release-close (e.g. "73 at the absorb commit; 75 including the inspect extension's two tool-set entries") or extending the breakdown. Not a product defect.

**F2 — INFO: suite duration.** The full Python suite took 228.84 s here (coder measured ~190 s); the real launcher now runs on every matched PreToolUse frame. Counts, not timings, are the evidence. Not a regression signal.

No blocking or suggestion findings. Every contract-§6 witness and the §3.4/§5.4 bindings behave as the contract states.

## 8. Residual risk and release-close obligations (out of scope here, restated for the record)

- The acceptance-stall gate is registered and shadow-only; its DSH-frame parity is unproven, so promotion remains blocked. Do not flip the row to enforce without a parity witness — the loader will refuse it.
- Tag and release-close are a separate user decision; this report verified the prepared tree only. Plan step 8b (global-mode inheritance fallback) is deferred, not shipped.
- The branch report commit is local until the lead pushes; the PR must include it.

## 9. Environment recipe used (reproducible)

    PY=/Users/mj/.pyenv/versions/3.14.6/bin/python
    NODEBIN=/Users/mj/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin
    cd /Users/mj/Sites/pact-harness/.worktrees/upstream-pin-absorb
    env -u CLAUDE_CONFIG_DIR PATH="$NODEBIN:$PATH" PYTHONPATH=python/src $PY -m pytest python/tests -q
    env -u CLAUDE_CONFIG_DIR $NODEBIN/node --test adapters/dsh/test/*.test.js
    env -u CLAUDE_CONFIG_DIR PYTHONPATH=python/src $PY -m pact_harness conformance
    env -u CLAUDE_CONFIG_DIR PATH="$NODEBIN:$PATH" PYTHONPATH=python/src $PY -m pact_harness doctor --require-tier T0
    env -u CLAUDE_CONFIG_DIR PYTHONPATH=python/src $PY -m pact_harness upstream verify --plugin-root vendor/pact-plugin --json
    env -u CLAUDE_CONFIG_DIR PYTHONPATH=python/src $PY -m pact_harness upstream verify --plugin-root /tmp/pact-up-v494/pact-plugin --json
    env -u CLAUDE_CONFIG_DIR PYTHONPATH=python/src $PY -m pact_harness corpus replay harness/corpus/pact-4.9.4.json --plugin-root vendor/pact-plugin --json
    env -u CLAUDE_CONFIG_DIR PYTHONPATH=python/src $PY -m pact_harness corpus replay harness/corpus/pact-4.9.1.json --plugin-root vendor/pact-plugin --json
    env -u CLAUDE_CONFIG_DIR PYTHONPATH=python/src $PY -m pact_harness upstream diff harness/upstream-surface.v1.json vendor/pact-plugin --json
