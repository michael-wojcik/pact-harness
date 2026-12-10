# PR #40 review — upstream pin maintenance, PR A (matcher parser + declared vocabulary)

> Review of branch \`upstream-pin-maintenance\` @ \`aed9005\`, base \`origin/main\` (e9b2a8c). PR: https://github.com/michael-wojcik/pact-harness/pull/40

## Lanes

| Lane | Verdict | Blocking |
|---|---|---|
| architect-r1 (design coherence, §8.3 honesty) | PASS | none |
| test-engineer-r1 (witness validity) | PASS | none |
| security-engineer-r1 (enforcement/trust) | PASS WITH CONCERNS | none |
| cold reviewer (anonymous, diff-only) | no blocking findings | none |

## Findings and dispositions

| # | Lane | Severity | Finding | Disposition |
|---|---|---|---|---|
| A1 | test-r1 | suggestion | W-A took the pinned matcher set without asserting it is non-empty — the loop could run zero times and stay green | **resolved** in \`aa1c8cd\`: count asserted (8) |
| A2 | test-r1 / cold S2 / arch S2 | suggestion | W-A re-wraps every pinned matcher in \`^(...)\`; after the v4.9.4 absorb the anchored matcher becomes \`^(^(...)$)$\` and 22 cases raise | **resolved** in \`aa1c8cd\`: already-anchored matchers used as-is, double-wrap rejection probed |
| A3 | test-r1 | suggestion | Contract said the in-suite control proves deletion-red; it re-derives the delta instead | **resolved**: control rewritten to drive a coverage consumer (\`aa1c8cd\`), contract text corrected (\`c8b9639\`) |
| S1 | security-r1 / cold S1 | suggestion | MATCHER-GAP stopped carrying adapter-emittability: \`NotebookEdit\` (canonical, unemittable, present in the v4.9.4 matcher) read EMITTED | **resolved** in \`7f3b74e\` + \`aa1c8cd\`: membership stays gate-vocabulary; a non-failing \`; dsh adapter cannot emit: <names>\` row detail restores the signal, with a committed witness |
| S2 | security-r1 | suggestion | Declared \`mutating\` flags are correct against v4.9.4 but mechanically unbound (\`inspect\` reads only \`bootstrap_gate.py\`) | **deferred to PR B** (plan obligation: bind to the absorbed gate's counted set) |
| S3 | security-r1 | nitpick | Stale \`tools.js\` comment claims coverage reads the JS vocabulary | **deferred to PR B** (file is on the PR A no-touch list) |
| S4 | security-r1 / cold S3 | suggestion | Declared-name catalog guard only covered mutating declarations, leaving \`REPL\`/\`Poll\` unprotected | **resolved** in \`7f3b74e\`: all declared names guarded for catalog boundary/owner |
| S5 | cold N1 / arch S3 | nitpick | Two unreachable defensive branches duplicating the registry fail-closed path | **resolved** in \`7f3b74e\`, unreachability proof in the commit message |
| S6 | cold N2 | nitpick | Tautological mutation witness in \`test_event_coverage.py\` | **resolved** in \`aa1c8cd\`: rewritten to drive a consumer |
| S7 | cold N3 | nitpick | Vestigial \`BridgeInventory\` narrowing | **resolved** in \`aa1c8cd\` |
| S8 | cold N4 | nitpick | Unused \`P8_TEST_DELTA\` | **resolved** in \`aa1c8cd\`; stale \`p8-residual-closeout.md\` reference fixed in \`aed9005\` |
| S9 | cold N5 | nitpick | \`ANCHORED_V494\` triplicated across three test files | **resolved** in \`aa1c8cd\`: single shared fixture |
| S10 | cold N6 | nitpick | verify docstring/error labels said "canonical vocabulary" while the check is gate vocabulary | **resolved** in \`7f3b74e\` |
| S11 | arch-r1 | suggestion | Contract §3.4 claimed the surface binding is "written in PR A"; no code reads \`DeclaredName.source\` | **resolved** in \`c8b9639\`: §3.4 says PR B, §6.6 names it as an explicit PR B acceptance item |
| S12 | arch-r1 | nitpick | Four contract prose divergences from measured code | **resolved** in \`c8b9639\` |
| S13 | arch-r1 | nitpick | W-C asserted only a \`matcher:\` prefix, not the exact frozen source string | **resolved** in \`c8b9639\` (spec) + \`aa1c8cd\` (test) |

## Cold lane open questions

1. **Does a thrown pre-execute handler deny or continue?** Answered with measurement in \`c8b9639\` §1.5: the bridge never lets a load failure become a host throw — \`worker.js\` throws inside \`deps.evaluate\`, \`ask()\` catches it and returns a synthetic **deny** when any gate is enforcing; the shipped profile enforces \`merge_guard_pre\` + \`git_commit_check\`, so the shipped default **denies**. Only an all-shadow configuration warns and continues. Host listener-throw policy is recorded as unverified, not claimed.
2. **Is retiring the adapter-reachability half of MATCHER-GAP approved?** Yes — gate-vocabulary membership is the ruled semantics (§4.2), with emittability restored as a non-failing detail (S1).
3. **Declared vocabulary scope** — limited to the matcher plus the two tool-set surfaces by design; PR B binds it to the absorbed surface.

## Integration evidence (lead, on \`aed9005\`)

pytest 991 passed / 1 skipped (992 collected); node 247/247 (exit 0, 0 failed, 0 skipped); conformance 48 checks / 24 frames / 34-of-34 / 0 failures; doctor T0 exit 0; upstream verify pinned 0 errors; upstream verify v4.9.4 clone (25030f8) 0 errors; worktree clean.

## Merge readiness

No blocking finding from any lane. Eleven findings were resolved in-branch with witnesses (three fix commits plus this docs commit); two are carried to PR B as named obligations (mutating-flag binding, \`tools.js\` comment). Merge remains the user's decision.

## Cold report (verbatim)

# Cold review — origin/main...f7270fb (upstream pin maintenance, PR A)

## What the diff claims to do (from code, comments and tests only)

- One shared matcher grammar (python/src/pact_harness/runtime/matchers.py, new): a matcher is absent/empty (admits all), a pipe-separated list of exact tool names, or that list wrapped in ^...$ with at most one outer group. Bounds: 256 chars / 64 alternatives; tokens must match [A-Za-z][A-Za-z0-9_]*; duplicates and empty alternatives are rejected; the compiled alternation is applied with re.fullmatch, so matching is whole-string/set-membership. Every reader of hooks/hooks.json is meant to use it: registry (load + dispatch), coverage, gate matrix, inspect/verify/diff.
- Fail-closed at load (registry.py:197-204): a matcher the harness cannot interpret refuses the whole tree at load, "not become a gate that never fires".
- A declared upstream-only vocabulary (vocabulary.py): 12 names (Task, MultiEdit, REPL, Poll, KillShell, CronCreate, CronDelete, EnterWorktree, ExitWorktree, Workflow, RemoteTrigger, PushNotification) each with reason/owner/mutating/source; gate_vocabulary() = CANONICAL_TOOLS ∪ declared. Declared names are explicitly not canonical and no adapter is claimed to emit them. MUTATING_TOOLS must stay free of them; the adapter catalog must not cover them.
- Consumers reconciled: coverage's MATCHER-GAP now checks gate vocabulary; catalog/every consumer of matchers; verify errors on unparseable matcher strings and accepts declared tokens; inspect converts registry matcher failures into InspectError; diff reports an unparseable matcher as L3 matcher-unparseable; gate matrix validates hook-row matchers (policy rows' prose matchers are left alone).
- Witness tests: W-A grammar cases; W-B1 a synthetic anchored registration actually executes through the real adapter/registry/run_event; W-C declared structure; W-D membership drift (gate vocabulary green vs JS inventory red); catalog guards; P8 evidence pins re-measured (991 collected).

## Evidence established

- Python suite (worktree, HEAD f7270fb, git status --porcelain --untracked-files=all empty before and after): 990 passed, 1 skipped, exit 0, 142.67s — consistent with P8_COLLECTED = 991 / P8_PASSED = 990.
- Node bridge (env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js, same receipts): 247 pass, 0 fail, exit 0.
- Upstream claims verified independently against public tag v4.9.4: the anchored matcher in hooks.json is byte-for-byte the 205-char/21-token constant used in the tests; the 12 declared names are exactly _COUNTED_TOOL_NAMES minus the canonical members; REPL/Poll are exactly _WRAPPER_TOOLS; v4.9.4's bootstrap_gate tool sets are all canonical. So the vocabulary is accurate, not padded.
- Behavior probes (script at /tmp/prA-cold-scratch/probe_cold_review.py, run against the worktree package; worktree untouched).

## Findings

### Blocking — none found.

### Suggestions

S1. MATCHER-GAP silently stops meaning "the adapter can never emit this tool" — coverage.py:296-298, :330-339.
accepted = gate_vocabulary() accepts every canonical name whether or not the adapter can emit it, plus the 12 declared names. Concrete failure scenario (probe P1): a PreToolUse matcher NotebookEdit over the real DSH inventory reports EMITTED / "emitted by kinds tool.pre, agent.spawn.pre"; with the old inventory set it reports MATCHER-GAP / "not a canonical tool name: NotebookEdit". NotebookEdit is canonical and unemittable, and it is in the v4.9.4 launcher matcher this PR exists to absorb. So a gate on a tool this platform cannot emit now reads as reachable in pact doctor — exactly the "looks alive" class the module header says it exists to catch. The remaining gap class is only "name outside the gate vocabulary", which verify_surface already reports. If this retirement is intended (the inline comment says it is), the labels/docs are now wrong: coverage.py:272 check 2 says "every matcher token is a real canonical tool name"; test_event_coverage.py:273-276 still defines the row as "a registration whose gate would never fire on this platform". Either restore declared ∪ adapter-emittable as the accepted set (and declare the baseline names explicitly), or rename the verdict and update the three docstrings.

S2. A new test will error the moment the pin moves to the release this diff exists for — python/tests/test_matchers.py:132-140.
test_fullmatch_is_exactly_set_membership_for_pinned_matchers re-wraps every pinned matcher as f"^({matcher})$". Today the pinned tree (v4.9.1) has only plain matchers, so it passes. Once the pin is v4.9.4, the pinned set includes ^(Agent|Bash|…)$; wrapping gives ^(^(…)$)$, which the new grammar rejects — 22 parametrized cases raise MatcherSyntaxError: unbalanced group (probe P3). Since the bump is the next step of this workstream, this is a one-line fix now (skip wrapping when the matcher already starts with ^ / ends with $, or assert the anchored form directly).

S3. The declared-name catalog guard only covers mutating declarations — catalog.py:316-323.
The loop is for name in sorted(declared_mutating_names()), so REPL and Poll are unprotected. Probe P4: appending {"canonical": "REPL", …} (or "Poll") to unsupportedCanonical leaves evaluate_catalog green, while Task/CronCreate correctly fail with declared_name_in_catalog. Failure scenario: a contributor documents a wrapper in the catalog (the natural place to say "dsh can't emit it"), and the catalog then asserts a canonical name that is not canonical with no failure. Iterate all declared names for the catalog check (the mutating field can stay for the MUTATING_TOOLS guard).

### Nitpicks

N1. Dead guard, coverage side — coverage.py:317-329. evaluate_coverage loads the registry at :284; a bad matcher already raises RegistryError there (probe P2: hooks.json: group 0 matcher '^(A|B': unbalanced group), so the MatcherSyntaxError row branch can never run and has no test. Same redundancy on the inspect side: inspect.py:357-365 re-validates matchers the registry wrapper at :324-335 already validated — unreachable by construction.

N2. Tautological mutation witness — test_event_coverage.py:583-599. test_removing_a_declaration_breaks_the_delta pops Task, monkeypatches gate_vocabulary, then recomputes the delta in the test itself. It never calls coverage/verify/catalog, so it cannot fail for a production reason; test_verify_membership_drift_reads_the_wrong_set already performs the real consumer-level mutation. Delete or rewrite to drive a consumer.

N3. Vestigial setup — test_event_coverage.py:279-284. gapped = BridgeInventory(..., canonical_tools=inventory.canonical_tools - {"Bash"}) no longer affects the assertion.

N4. Dead pin — test_docs_evidence_ledger.py:104. P8_TEST_DELTA is now defined and unused (only occurrence, repo-wide); the delivered tuple uses P8_DELIVERED_TEST_DELTA. Remove it.

N5. Triplicated frozen constant. ANCHORED_V494 is duplicated verbatim in test_event_coverage.py:459, test_matchers.py:34, test_upstream.py:~573; a single shared fixture would keep W-B honest when the pin moves.

N6. Label drift in verify — verify.py:10-12, :145, :156. The module docstring still says an outside-vocabulary matcher/tool-set name "means a gate classifies a tool the adapters cannot map, which is a silent bypass", but declared names are adapter-unmappable by definition and are now accepted; the error strings still say "outside the canonical tool vocabulary" though the check is gate vocabulary.

## Merge-block sentence

Nothing here blocks a merge on f7270fb: the pinned tree is green in both suites and every finding is design, dead-guard, or latent-test. The one thing that would block is a policy call: if the team wants MATCHER-GAP to keep reporting adapter-unemittable tools (S1), that check must be restored before merge; if it is intentionally retired, the verdict/docstrings need to change first.

## Open questions

1. Does a thrown tools/pre-execute handler deny or continue? The new fail-closed registry load surfaces as a worker evaluation error (adapters/dsh/lib/worker.js:132-134), and the pre-execute handler awaits the envelope with no local try/catch (adapters/dsh/index.js:1797). If the DSH host logs and continues a throwing listener, "refuse the tree at load" is really "fail loud and open" — the whole tree's gates stop firing, which is the outcome the comment at registry.py:197-198 says it prevents.
2. Is retiring the adapter-reachability half of MATCHER-GAP approved in the architecture contract?
3. Is the declared vocabulary expected to cover tool names outside the two surfaces the diff wires up?

## Coverage boundary and receipt

- Read: every changed python/src hunk in full context (matchers.py whole file; vocabulary.py, registry.py, coverage.py, verify.py whole files; catalog.py evaluate/row-validation; gates.py head/row parsing; inspect.py relevant region + tool-set extraction; diff.py matcher region + aggregation); every changed test file/hunk and both new fixture files; the pinned v4.9.1 hooks/hooks.json matchers; upstream v4.9.4 hooks/hooks.json, acceptance_stall_gate.py, bootstrap_gate.py (network, public tag).
- Not examined: docs/plans/, docs/architecture/, docs/review/ — changed paths barred by path; therefore every changed path in docs/ has its hunk unread for that stated reason. Also not read: CLAUDE.md, task/handoff files, pact-memory, the P8 ledger pages themselves, unchanged python/src code outside the changed regions.
- Commands not run: no lint gate (none configured); no manual pact doctor/pact upstream CLI walkthrough; no clone needed because the first reported test command ran with HEAD f7270fb and empty status before and after.
- Test receipts: python before/after HEAD=f7270fb, status empty, 990 passed / 1 skipped, exit 0; node before/after HEAD=f7270fb, status empty, 247 pass / 0 fail, exit 0.

## Re-check dispositions (lead, 2026-12-10)

| # | Disposition |
|---|---|
| N7 | **resolved** in the follow-up docs commit: §6.2 uses the shared idempotent `anchored()` helper, §6.4 describes the coverage-consumer witness, §6.1 lists `matcher_fixtures.py`, §7.1 count is 9 files + 2 fixtures |
| N8 | **deferred to PR B**: stale MATCHER-GAP comment in test_event_coverage.py |
| N9 | **deferred to PR B**: redundant double-stub in the rewritten witness |

The cold re-check marks all nine round-1 findings resolved and states nothing blocks this merge.

## Cold re-check (verbatim) — origin/main...aed9005

**Head note:** the worktree HEAD moved to 2b486af mid-review. Its single extra commit adds only docs/review/pr40-upstream-pin-matcher-review.md (1 file, 112 insertions; no code or test changes). Per the cold rules I therefore built a clone of the worktree's local repository at /tmp/prA-cold-scratch/aed9005-clone (remote removed, checked out aed9005, vendor/pact-plugin at 664a0e3), and all test evidence below is from that clone. The moved-tree run was killed and is not reported.

### Findings status

| # | Status | Where it now stands (file:line at aed9005) |
|---|---|---|
| S1 | Resolved | coverage.py:16-24, :270-279 (_adapter_unemittable), :291-292, :336-357 (note rides the row detail; verdict still EMITTED), :447-450. verify.py:10-18, :149, :160 now say "gate vocabulary". Probe: NotebookEdit matcher over the real inventory -> EMITTED with "; dsh adapter cannot emit: NotebookEdit", no matcher_gap; v4.9.4 anchored matcher -> EMITTED with a note naming exactly 13 tokens. |
| S2 | Resolved | matcher_fixtures.py:21-30 idempotent anchored(); test_matchers.py:27,:32 (PINNED_MATCHER_COUNT = 8), :132-152. Probe: anchored(ANCHORED_V494) is a no-op; naive double-wrap still raises unbalanced group; loop passes on the current pin and on a simulated post-bump set. |
| S3 | Resolved | catalog.py:319-327: MUTATING_TOOLS guard on the mutating subset; covered/owner checks iterate every declared name. Probe: injecting REPL, Poll, Task, MultiEdit, CronCreate into unsupportedCanonical each yields declared_name_in_catalog:<name>. |
| N1 | Resolved | Dead branches removed: coverage.py:336-339 and inspect.py:354-360 (comments instead); imports gone. |
| N2 | Resolved | test_event_coverage.py:577-604 drives the real evaluate_coverage green->red after removing Task; no local delta arithmetic. |
| N3 | Resolved | test_event_coverage.py:274-297 no longer builds the Bash-narrowed inventory. |
| N4 | Resolved | test_docs_evidence_ledger.py:103: P8_TEST_DELTA deleted; P8_COLLECTED = 992; clone suite self-measured 992. |
| N5 | Resolved | One shared matcher_fixtures.ANCHORED_V494 imported at three sites; no local copies. |
| N6 | Resolved | verify.py:10-18, :149, :160 -> "gate vocabulary"; no old string remains in the changed consumers. |

### New issues

N7 [nitpick] — the frozen contract was not resynced with the remediation: docs/architecture/upstream-pin-matcher-vocabulary.md:400 (§6.2), :441 (§6.4), :482 (§7.1, with the §6.1 table at :379-392). §6.2 still prescribes "an anchored-wrapped version of each pinned matcher" — exactly the construction the new anchored() helper prevents; at the v4.9.4 pin the literal instruction yields ^(^(...)$)$ and raises unbalanced group (probe P2). §6.4 still says deleting a declaration makes "the exact-delta and structure tests RED", but the remediated witness drives the coverage consumer. §6.1/§7.1 omit the new matcher_fixtures.py seam. Concrete failure: a PR B implementer following §6.2 literally re-introduces the double-wrap failure, and a reviewer using §6.4 as the acceptance checklist finds no such red tests. N7 must be fixed before PR B (not necessarily before this merge).

N8 [nitpick] — stale MATCHER-GAP definition in the gap test comment: python/tests/test_event_coverage.py:275-277. It still says "a MATCHER-GAP row is a registration whose gate would never fire on this platform", contradicting the remediated semantics (the v4.9.4 anchored row is EMITTED despite 13/21 tokens being unemittable). Failure: a maintainer learns the retired reachability definition and may reintroduce adapter-emittable filtering.

N9 [nitpick] — the rewritten N2 witness double-stubs the narrowing: python/tests/test_event_coverage.py:594-598 patches both vocabulary.DECLARED_UPSTREAM_ONLY and coverage.gate_vocabulary. The declaration patch alone already flips the row; the lambda stub shadows the real gate_vocabulary(), so the production resolution path stays untested.

### Merge-block sentence

Nothing in aed9005 blocks a merge: all nine findings are resolved, the clone suite and bridge lane are green, and the only new items are documentation/comment nitpicks. The one thing that would block is treating the frozen contract as the PR B acceptance checklist unchanged — N7 must be fixed before PR B, not necessarily before this merge.

### Open questions

No open questions. (Round-1 OQ1 is settled by contract §1.5 and the code it cites: the registry failure is converted by the bridge's ask() into a synthetic pact-harness deny whenever any gate is enforcing — the shipped profile enforces merge_guard_pre and git_commit_check — and only logs/continues in an all-shadow configuration; the host's treatment of a genuinely thrown pre-execute listener is recorded as host-external and unverified.)

### Test receipt (clone at aed9005)

Python: 991 passed, 1 skipped, exit 0, 81.65 s; HEAD aed9005 before/after, status empty; no reproduced path. Node: 247 pass / 0 fail, exit 0, HEAD aed9005 before/after, status empty.
