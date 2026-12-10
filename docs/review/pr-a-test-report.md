# PR A — independent test report: matcher semantics + declared upstream-only vocabulary

Status: **PASS** (two recorded divergences, neither blocking; no defect found in PR A scope)
Date: 2026-12-10
Branch: upstream-pin-maintenance @ 2cbe4a7 (93b942c parser + readers; 4aaf229 declared vocabulary; 2cbe4a7 contract corrections)
Pin: **unchanged** — harness/pact-pin.json pactVersion 4.9.1 / commit 664a0e33062b450bd4453af91637da0224d8418b / tag v4.9.1; submodule gitlink 664a0e33
Reviewer: test-engineer (independent; every count below was re-measured in this session, none carried from the coder HANDOFF)
Environment: macOS; pyenv Python 3.14.6; bundled DSH node v24.21.0; PYTHONPATH=python/src; node suite with env -u CLAUDE_CONFIG_DIR and the explicit v24 glob; v4.9.4 tree at /tmp/pact-up-v494 (HEAD 25030f89, version 4.9.4, tree clean — provenance checked before use)

## Verdict

PR A meets the plan's acceptance and the frozen contract's PR A obligations. The 14 -> 12 -> 0 chain is reproduced end to end from the real trees, the three required mutation controls were each shown RED with named failing tests and reverted, the no-touch list is empty and the gitlink is untouched, and the honesty invariants hold (W-B2 uncollected, v0.10.0 tuple frozen, current-tree collected = 991). Two divergences from the coder HANDOFF are recorded as findings; neither is a product defect and no fix was applied.

## 1. The plan's acceptance, measured

| Lane | Command | Result |
|---|---|---|
| Python suite | pytest python/tests -q (node on PATH, env -u CLAUDE_CONFIG_DIR) | **990 passed, 1 skipped, 991 collected**, 88.40 s |
| Node bridge suite | node --test adapters/dsh/test/*.test.js | **247/247 pass**, 2.914 s |
| verify, pinned tree | pact upstream verify --plugin-root vendor/pact-plugin | **ok=true, 0 errors**; 34 registrations / 13 events / 28 modules / 14 env reads / 0 unclassified |
| verify, v4.9.4 tree | pact upstream verify --plugin-root /tmp/pact-up-v494/pact-plugin | **ok=true, 0 errors**; 35 registrations / 13 events / 29 modules / 14 env reads / 0 unclassified |
| conformance | pact conformance | **48 checks across 24 frames; 34/34 registrations exercised; 0 failures** |
| doctor T0 | pact doctor --require-tier T0 (node on PATH) | **exit 0; 0 errors, 9 warnings, 0 notes**; hook modules 28; vendor 664a0e33 (v4.9.1) |
| focused witnesses | pytest test_matchers + test_matcher_bridge_witness + test_registry + test_upstream + test_event_coverage + test_tool_catalog + test_gate_matrix | **219 passed**, 3.38 s |
| collection | pytest python/tests --collect-only -q | **991 tests collected** |

Baseline note: with node absent from PATH the Python suite goes red because several witnesses read the JS declaration through node. The plan's environment rule stands: node on PATH is mandatory for a meaningful run. This is measured, not assumed (finding F1 is the sharper form of it).
## 2. Staged evidence reproduced independently (14 -> 12 -> 0)

The chain was reproduced in three separate trees; each tree was checked for provenance before a number was attributed to it.

| Tree | Pin | verify pinned | verify v4.9.4 | declared / gate_vocabulary |
|---|---|---|---|---|
| e9b2a8c (pre-PR base, main checkout) | 664a0e33 | 0 errors | **ok=false, 14 errors** (12 names + '^(Agent' + 'Write)$') | n/a (old readers) |
| 93b942c (throwaway worktree, parser + readers only) | 664a0e33 | 0 errors | **ok=false, exactly 12 errors** | declared empty (0) / gate_vocabulary 22 |
| 2cbe4a7 (PR head) | 664a0e33 | 0 errors | **ok=true, 0 errors** | declared 12 / gate_vocabulary 34 |

The 12 errors at 93b942c are exactly, in verify's own words: CronCreate, CronDelete, EnterWorktree, ExitWorktree, KillShell, MultiEdit, Poll, PushNotification, REPL, RemoteTrigger, Task, Workflow. The two artifacts are gone at 93b942c, which is what makes the split causal: parser first (14 -> 12), declarations second (12 -> 0).

**The worktree-submodule trap is real and was caught.** A detached worktree at 93b942c leaves vendor/pact-plugin unpopulated (submodule status shows a leading minus). Only after submodule update --init vendor/pact-plugin checked out 664a0e33 was verify run. The throwaway worktree was then removed (worktree remove --force, prune) and no longer appears in the worktree list.

Provenance of the v4.9.4 tree: its HEAD is 25030f89b95bc7575e80eb5fa68b39c1e29017db, its worktree status is clean, plugin.json version is 4.9.4, and the plugin root used is /tmp/pact-up-v494/pact-plugin.

## 3. Mutation controls — three, each RED and reverted

All mutations were applied in a separate throwaway worktree (/Users/mj/tmp-prA-mut, detached at 2cbe4a7, submodule populated at 664a0e33). The PR worktree was never mutated; after each control the file was restored with git checkout and the tree verified clean. The throwaway worktree was then removed.

| # | Mutation | Predicted ablated verdict | RED evidence (failing test ids, verbatim) |
|---|---|---|---|
| A | matchers.py: Matcher.matches uses pattern.fullmatch, replaced with the pre-fix rule (membership in the raw matcher string split on the pipe character) | Agent and Write stop matching, while the arm asserts they match | 12 failed, 56 passed, including: test_matcher_bridge_witness.py::test_the_frame_reaches_the_fixture_hook[Agent], test_matcher_bridge_witness.py::test_the_frame_reaches_the_fixture_hook[Write], test_matcher_bridge_witness.py::test_anchored_matcher_selects_exactly_its_tokens, test_registry.py::test_anchored_matcher_selects_its_tokens, and 8 parameterisations of test_matchers.py::test_fullmatch_is_exactly_set_membership_for_pinned_matchers |
| B | vocabulary.py: KillShell entry owner set to an empty string | the declared-structure witness reds; the doctor refuses an entry without an owner | 2 failed: test_event_coverage.py::test_the_declared_vocabulary_is_exactly_the_frozen_structure and test_event_coverage.py::test_the_unsupported_warning_reaches_the_doctor (assert code == 0; doctor exit 1). Direct probe of the cause: doctor --json emits **declared_name_without_owner: KillShell** (conformance/catalog.py:322-323) |
| C | vocabulary.py: KillShell entry deleted from DECLARED_UPSTREAM_ONLY | the exact-delta-14 assertion reds (delta becomes 13) | 3 failed: test_event_coverage.py::test_the_declared_gap_is_exactly_fourteen_names, test_event_coverage.py::test_the_declared_vocabulary_is_exactly_the_frozen_structure, test_event_coverage.py::test_coverage_membership_drift_is_red |

Restore verification after A/B/C: git status --porcelain empty; declared 12 / gate_vocabulary 34; matcher_matches for Agent and Write True again.

Mutation A is the control the arc exists for: it reproduces the exact defect class (Agent/Write silently unmatched) and the witnesses catch it both at selection and at execution (the fixture hook's marker file).
## 4. No-touch audit

    git diff e9b2a8c..HEAD -- adapters/ harness/ .github/ vendor/ docs/conformance/gate-matrix.json docs/platforms/dsh.md
    (empty)

    git ls-tree HEAD vendor/pact-plugin
    160000 commit 664a0e33062b450bd4453af91637da0224d8418b	vendor/pact-plugin

    jq '{pactVersion, commit, tag}' harness/pact-pin.json
    {"pactVersion": "4.9.1", "commit": "664a0e33...", "tag": "v4.9.1"}

The PR worktree was clean before the report commit; only docs/review/pr-a-test-report.md is added by this report.

## 5. Honesty checks

- **W-B2 is not collected in PR A (confirmed).** pytest --collect-only on test_matcher_bridge_witness.py lists exactly 6 tests: test_the_pre_fix_rule_would_have_missed_agent_and_write, test_anchored_matcher_selects_exactly_its_tokens, and test_the_frame_reaches_the_fixture_hook[Agent|Bash|Write|Edit]. No W-B2 node exists and no skip marker exists; the module docstring states it lands with the v4.9.4 absorb. The G-64 skip registry therefore keeps its single counted default-firing skip.
- **The v0.10.0 delivered tuple is frozen (confirmed).** test_docs_evidence_ledger.py holds P8_DELIVERED_COLLECTED = 914, P8_DELIVERED_PASSED = 913, P8_DELIVERED_SKIPPED = 1, independent of the current-tree pin.
- **The current-tree pin is the measured one (confirmed).** P8_COLLECTED = 991; my independent collection is 991 and the run is 990 passed + 1 skipped. There is no stale-pin error.
- **The exact-delta test needs node and is not silent (confirmed, with a divergence).** With node removed from PATH, test_the_declared_gap_is_exactly_fourteen_names FAILS with CoverageError: "node not found on PATH: event coverage needs node to read the bridge declaration (install node 20, or run the contract lane with setup-node)" (conformance/coverage.py:163-167). It does not pass silently. See F1 for the divergence from the HANDOFF wording.

## 6. Adversarial parser probing

A 48-check probe against the shipped parser, all passing (0 mismatches), plus a registry-load and verify-JSON check:

- **Accepted forms:** None / empty / whitespace-only -> tokens () and admits everything; plain name; plain list; whitespace-trimmed list; anchored alternation; anchored without group (the form ^Agent|Bash$); single-name group; a 256-character matcher (exact length bound); 64 alternatives (exact token bound).
- **Rejected forms, with reasons:** unanchored anchor (leading ^ only, trailing $ only); bare group (parenthesised list without anchors); unbalanced and nested groups; empty alternatives (double pipe, lone pipe, ^$ and ^()$); duplicate names (the same name twice); regex metacharacters (a dot-star suffix, a dot); non-ASCII and non-name tokens; over-length (257 chars -> "too long (257 > 256)"); over-count (65 alternatives -> "too many alternatives (65 > 64)").
- **Matching semantics:** whole-string only — prefixes, case variants, trailing newline and zero-width characters all fail; absent/empty matcher admits any tool; a matcher on an event with no tool name admits the call; parse_matcher is cached (identity check).
- **Real v4.9.4 matcher:** 21 tokens, no regex residue; 12 unknown against CANONICAL_TOOLS, 0 unknown against gate_vocabulary(); Agent, Write, Bash, Edit, TaskUpdate, CronCreate all match; AgentX, CronCreateX, schedule_create and the empty string do not. The two pre-fix artifacts appear only in a naive split on the pipe character, never in matcher_tokens.
- **Bounded cost:** 64-alternative fullmatch against a 200-character input measures 0.00 ms; the 256-character length cap plus the name-only token grammar leave no wildcard or nesting surface.
- **Fail-closed at load:** a synthetic hooks.json whose PreToolUse matcher is a lone leading-anchor pattern makes HookRegistry.from_plugin_root raise RegistryError: "hooks.json: group 0 matcher '^Agent': unanchored pattern".
- **Reader convergence:** the only remaining split on the pipe character in python/src is inside matchers.py itself (line 120, grammar); registry, verify, diff, coverage and gates import the shared module, catalog uses the re-exported matcher_matches, and no second tokenizer remains.
- **Lead's warning checked:** verify --json returns errors as a list of strings (list[str]), not dicts; the staged measurement above reads it as strings without crashing.
## 7. Findings (recorded, no fixes applied)

**F1 — LOW, claim divergence: node-absent behaviour of the exact-delta test.** The coder HANDOFF records "[MEDIUM] The exact-delta test reads the JS inventory through node; without node the suite skips it (harness_root/plugin_root skip paths)". Measured: it does not skip — it FAILS with a CoverageError naming node (section 5). This is not a defect of PR A (failing loudly is safer than a silent skip, and the plan already declares node on PATH mandatory), but the HANDOFF wording is wrong and would misdirect a node-less lane diagnosis: expect RED, not SKIPPED. Recommendation for PR B: the lane documentation should state the requirement as "node mandatory; its absence is a named failure", or the test may deliberately skip with a registry entry if the G-64 model is meant to cover it — a decision for the plan, not a change made here.

**F2 — INFO, pre-existing environment observation.** doctor prints "Python 3.13.7 is above the certified 3.12; upstream CI does not cover it" even when invoked with the pyenv 3.14.6 interpreter, and the same warning is present on the pre-PR main tree (measured at /Users/mj/Sites/pact-harness, e9b2a8c: 0 errors / 9 warnings, same warning). It is not a PR A regression; the doctor resolves a Python other than the run interpreter. Recorded so the warning is not attributed to PR A.

No other divergence: every contract-§6 witness, the exact-delta (14), the declared structure, the catalog boundary, the matrix-load validation and the registry fail-closed behaviour behave as the contract states.

## 8. Residual risk and PR B obligations (out of scope here, restated for the record)

- W-B2 (the real v4.9.4 acceptance-stall launcher through the DSH frame) does not exist in PR A by design; PR B must run it GREEN, not skip, and the §3.4 surface binding is vacuous until the bump.
- The gate-matrix row for acceptance_stall_launcher (mode shadow, promotion blocked, witness recorded) and the registration/module/reachable count literals are PR B work; this report measured none of them.
- Passing PR A does not imply the absorbed gate is correct on DSH; it proves the parser and the vocabulary membership, which is the contract's stated PR A boundary.

## 9. Environment recipe used (reproducible)

    PY=/Users/mj/.pyenv/versions/3.14.6/bin/python
    NODEBIN=/Users/mj/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin
    cd /Users/mj/Sites/pact-harness/.worktrees/upstream-pin-maintenance
    env -u CLAUDE_CONFIG_DIR PATH="$NODEBIN:$PATH" PYTHONPATH=python/src $PY -m pytest python/tests -q
    env -u CLAUDE_CONFIG_DIR $NODEBIN/node --test adapters/dsh/test/*.test.js
    PYTHONPATH=python/src $PY -m pact_harness upstream verify --plugin-root vendor/pact-plugin
    PYTHONPATH=python/src $PY -m pact_harness upstream verify --plugin-root /tmp/pact-up-v494/pact-plugin
    PYTHONPATH=python/src $PY -m pact_harness conformance
    PYTHONPATH=python/src $PY -m pact_harness doctor --require-tier T0
