# P8 residual close-out — PREPARE research

Status: PREPARE-phase research artifact for feature p8-residual-closeout.
Branch: p8-residual-closeout. Worktree: /Users/mj/Sites/pact-harness/.worktrees/p8-residual-closeout
Head at measurement time: a4ed0463c3c86d6cfbdf50f55267807b3b96d7b4 (clean worktree before this file was written).
Vendored PACT: v4.9.1, commit 664a0e33062b450bd4453af91637da0224d8418b.
Measured: 2026-12-09T21:44Z (session 360782bd-13d3-4236-bf7a-f8fc38bd8528).
Scope rule: this file is the deliverable. No product code was modified. Every number below carries the command that produced it.

## 1. Executive summary

All six research items completed. Go/no-go answers:

- Item 1 — matrix population CONFIRMED exactly as the plan assumed: 30 rows = 7 CP1 / 5 CP3 / 18 CP5, all class A, 23 claimed (5 CP3 + 18 CP5).
- Item 2 — payload bound: two channels already exceed the 2,000-char stderr anchor with legitimate producer output (permissionDecisionReason 2,135 chars; additionalContext 2,211 chars). A 2,000-char policy bound would truncate legitimate gate output today. Proposed per-channel policy bounds: deny/ask reason 4,000; block reason 4,000 (unmeasured — see limits); additionalContext 8,000; systemMessage 2,000; custom_instructions 2,000.
- Item 3 — G-67 causal question ANSWERED, and it contradicts the plan's working hypothesis: the peer-review command's dispatch block DID run in the P7 arc (12 review_dispatch events, all PR #37, every round listing "cold-reviewer"), so the artifact_paths emit instruction was in force and was not executed. There is no "workflow_trace" event type anywhere in the tree (0 occurrences), so that half of the question has no possible affirmative answer. Criteria must target execution compliance/observability, not "the command was never invoked".
- Item 4 — skip registry: exactly 1 test skips by default (the PACT_JOURNAL_LIVE_STORE opt-in leg); a static scan finds 92 unique skip sites in 43 files (20 test-attributable sites, 72 helper/fixture sites, 0 xfail). Registry semantics need one architect ruling: the counted entry set is 1, but the completeness assertion must cover 92 sites.
- Item 5 — G-60 premise HOLDS: all four mutations (CP3->CP5, CP3->CP4, CP5->CP3, class A->B) evaluate with an EMPTY failure-token set. Two unrelated-invariant controls (CP3->CP6, A->C) go red, proving the evaluator bites where it is wired.
- Item 6 — baseline is green AFTER initializing the worktree's uninitialized vendor submodule (disclosed below): doctor exit 0 with 0 errors / 8 warnings; Python 866 collected / 865 passed / 1 skipped in 77.93 s; Node 247/247; conformance 48 checks / 24 frames / 34 registrations / 0 failures.

One environment finding is load-bearing for every later lane: the worktree's vendor/pact-plugin submodule was NOT checked out at session start, and doctor reported 3 errors until it was initialized. The submodule is the pinned vendor tree (same gitlink); initializing it is workspace setup, not a product change, and the worktree git status stayed clean (the gitlink revision did not move).

## 2. Method and environment

- Pinned interpreter: /Users/mj/.pyenv/versions/3.14.6/bin/python3 (Python 3.14.6).
- Pinned node: the DSH bundled node at /Applications/DeepSeek Harness.app/Contents/Resources/runtime/primary-runtime/dependencies/node/bin/node (v24.21.0).
- PATH used for every measurement: pyenv 3.14.6 bin first, then the bundled node bin, then the inherited PATH.
- PYTHONPATH always: the worktree's python/src (so the measured package is the worktree, not an installed copy).
- Node suite invocation: env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js (explicit v24 glob form).
- Vendor submodule: git -C <worktree> submodule update --init vendor/pact-plugin -> checked out 664a0e33 (v4.9.1). Before this, doctor exited 1 with exactly these 3 errors:
    error: vendored commit a4ed0463... does not match pin 664a0e33...
    error: vendored commit carries no exact tag; pin names v4.9.1
    error: hook registry missing: .../vendor/pact-plugin/hooks/hooks.json
  After init: doctor exit 0, 0 errors, 8 warnings, vendor line 664a0e33 (v4.9.1).
- Evidence locality: the P7 journal evidence in item 3 is a machine-local store (~/.pact/pact-sessions). It is reported as a point-in-time observation, never as a committed witness.

## 3. Item 1 — committed claim-matrix population

Command (from the worktree root):

    jq -r '.capabilities | length' docs/conformance/claim-matrix.json
    jq -r '.capabilities | to_entries | group_by(.value.rung) | map({rung: .[0].value.rung, n: length})' docs/conformance/claim-matrix.json
    jq -r '.capabilities | to_entries | group_by(.value.status) | map({status: .[0].value.status, n: length})' docs/conformance/claim-matrix.json
    jq -r '.capabilities | to_entries | group_by(.value.evidenceClass) | map({class: .[0].value.evidenceClass, n: length})' docs/conformance/claim-matrix.json
    jq -r '.capabilities | to_entries | map(select(.value.status=="claimed")) | group_by(.value.rung) | map({rung: .[0].value.rung, n: length})' docs/conformance/claim-matrix.json

Results (exact, measured):

| Slice | Count |
|---|---|
| Total rows | 30 |
| CP1 | 7 (all declared-unsupported) |
| CP3 | 5 (all claimed) |
| CP5 | 18 (all claimed) |
| CP4 / CP6 | 0 / 0 |
| Status: claimed | 23 |
| Status: unproven | 0 |
| Status: declared-unsupported | 7 |
| Evidence class A / B / C | 30 / 0 / 0 |

The committed witness sidecar is still v1-shaped: a JSON object with 30 capability keys whose values are arrays of witness-entry strings (jq: type=object, keys=30, first value type=array). The v2 migration (D1-A) must therefore move all 30 entries in one change. See docs/conformance/claim-matrix.json:11-33 for a representative row and docs/conformance/witness-bindings.json:1-5 for the array-of-strings shape.

## 4. Item 2 — payload directive channels: measured maxima and policy bound

### 4.1 Extraction sites (harness side)

python/src/pact_harness/runtime/decode.py:
- :258 and :262 — permissionDecisionReason (hookSpecificOutput) -> deny/ask reason.
- :285 — top-level reason -> block reason.
- :293 — additionalContext (hookSpecificOutput or top-level) -> inject text.
- :299 — systemMessage -> notify text.
- :303 — custom_instructions -> compact_instructions text.

All five are passed through _string() only (strip/empty check): no sanitization, no bound (decode.py:117-118, :254-305). That is G-66.

### 4.2 Measurement method (reproducible)

The harness ships a representative frame corpus (python/src/pact_harness/conformance/corpus.py:46-291) and a runner that executes every registration against every matching frame (python/src/pact_harness/conformance/suite.py:146-226). I ran that runner against the worktree's pinned vendored plugin, then measured the decoded directive text lengths. The condensed script:

    import tempfile
    from pathlib import Path
    from pact_harness.conformance.suite import collect_corpus_runs
    from pact_harness.runtime.decode import STDERR_UNTRUSTED_MARKER

    root = Path(".").resolve()               # worktree root
    plugin = root / "vendor" / "pact-plugin" / "pact-plugin"
    runs, failures = collect_corpus_runs(plugin, adapter_id="claude-code",
                                        python=sys.executable,
                                        state_root=Path(tempfile.mkdtemp()))
    CH = {"deny": "permissionDecisionReason", "ask": "permissionDecisionReason",
          "block": "block.reason", "inject": "additionalContext",
          "notify": "systemMessage", "compact_instructions": "custom_instructions"}
    # for each run, for each decoded directive: take reason or text, skip
    # STDERR_UNTRUSTED_MARKER-prefixed text (stderr-derived, not payload),
    # map through CH, track max length + hook + frame.

Measured run: 48 registration runs over the 24-frame corpus, 0 frame-fidelity failures. Payload-supplied text only (stderr-derived text excluded by its [untrusted hook stderr] marker).

### 4.3 Measured maxima

| Channel (directive kind) | Max payload length | Producer (hook) | Corpus frame | Emissions observed |
|---|---|---|---|---|
| permissionDecisionReason (deny/ask) | 2,135 chars, 36 lines | dispatch_gate | pre-tool-agent | 4 (dispatch_gate 2,135; bootstrap_gate 367 x3) |
| block reason (block) | NOT MEASURED | validate_handoff / stop_background_gate / teammate_idle / missed_wake_scan | none | 0 (corpus never drives a refusing stop) |
| additionalContext (inject) | 2,211 chars, 8 lines | session_init | session-start | 2 (session_init 2,211; bootstrap_prompt_gate 396) |
| systemMessage (notify) | 734 chars, 1 line | session_init | session-start | 1 |
| custom_instructions | 150 chars, 5 lines | precompact_state_reminder | pre-compact | 1 |

Sample heads/tails (abbreviated):
- permissionDecisionReason: head "PACT dispatch_gate: no Task assigned to owner='architect' in team 'session-e-c'. Create Task A (teachback) + Task B (work)..."; tail "...This gate cannot distinguish an unreadable store from an empty one."
- additionalContext: head "YOUR PACT ROLE: orchestrator. / Invoke Skill(\"PACT:bootstrap\") immediately..."; tail ".../PACT:next writes, which records it."
- systemMessage: head "PACT: unattended runs may stall in in-process teammate mode...".
- custom_instructions: head "CRITICAL CONTEXT TO PRESERVE: / - Current phase: unknown / - Active agents: none found...".

### 4.4 Finding: two channels already exceed the 2,000-char stderr anchor

- permissionDecisionReason: 2,135 chars = 106.8 percent of 2,000. A 2,000-char bound truncates a legitimate dispatch_gate denial by 135 chars in the committed corpus itself. The real-team name in a live session is longer than the corpus's 'session-e-c', so live legitimate output is longer still.
- additionalContext: 2,211 chars = 110.6 percent of 2,000. A 2,000-char bound truncates the orchestrator session preamble produced by the committed corpus.

Neither is an adversarial or malformed sample: both come from the harness's own representative corpus with ordinary inputs. Therefore the 2,000-char stderr constant cannot be reused as-is for these two channels.

### 4.5 Interpolation sites that can grow beyond a frozen bound

| Channel | Site | Growth driver |
|---|---|---|
| additionalContext | vendor .../hooks/session_init.py:2860 (" \| ".join(context_parts)) | joins the cross-session backlog block (backlog_store.session_block) and pin surfacings; grows with backlog/pins |
| additionalContext | vendor .../hooks/missed_wake_scan.py:238 (build actionable context) | lists stale missed wakes; grows with task count |
| additionalContext | vendor .../hooks/task_lifecycle_gate.py:3199 ("\n\n".join(advisories)) | joins all pending advisories; grows with advisory count |
| additionalContext | vendor .../hooks/handoff_ordering_gate.py:641-646 (advisory) | dependency chains / ordering advisories |
| additionalContext | vendor .../hooks/shared/peer_context.py:110-160 (get_peer_context) | peer list lines; grows with team size (plus static prelude/charter text) |
| permissionDecisionReason | vendor .../hooks/dispatch_gate.py:515-519 | measured 2,135; team/owner names + task-store state |
| permissionDecisionReason | vendor .../hooks/dispatch_gate.py:528-534 | inline-mission message with prompt length and threshold |
| permissionDecisionReason | vendor .../hooks/handoff_ordering_gate.py:689 | per-dispatch variety-gap explanation |
| permissionDecisionReason | vendor .../hooks/worktree_guard.py:50 and :271 | exception type/message text |
| permissionDecisionReason | vendor .../hooks/validate_handoff.py (systemMessage instead on degradation) | missing-field joins |
| block reason | vendor .../hooks/validate_handoff.py:299-330 | joins one refusal per failed check, each with a fixed description list; grows with check count |
| block reason | vendor .../hooks/stop_background_gate.py:65 via shared/turn_end_gate.py:202 | format string interpolates describe_jobs(new); grows with unacknowledged job count |
| systemMessage | vendor .../hooks/task_lifecycle_gate.py:252-254 | mirrors the same advisory text as additionalContext |
| systemMessage | vendor .../hooks/validate_handoff.py:381 | degraded handoff warning, missing-field joins |
| custom_instructions | vendor .../hooks/precompact_state_reminder.py:78-116 | teammate/team-name lists; bounded small today |

### 4.6 Proposed policy bounds (decision D3 input)

These are POLICY bounds backed by the measurements, not measured maxima. Rationale for each: measured legitimate max + headroom for longer names/lists, with the truncation marker making a cut visible.

| Channel | Proposed bound | Basis |
|---|---|---|
| permissionDecisionReason (deny/ask) | 4,000 chars | measured legitimate max 2,135 (1.87x headroom); the 2,000 anchor is already exceeded |
| block reason | 4,000 chars | same refusal class as deny; NOT measured here — see 4.7 |
| additionalContext (inject) | 8,000 chars | measured 2,211 (3.6x headroom); context is a multi-source join (backlog, pins, peers, advisories) that grows with project/team/task counts |
| systemMessage (notify) | 2,000 chars | measured 734; producers mirror short notices/advisories |
| custom_instructions | 2,000 chars | measured 150; producer renders short state lines |

Requirements for whichever values are frozen: head-preserving cut (code-span continuity matters for paths/commands), explicit truncation marker derived from the bound (the stderr path already does this: decode.py:64-66, :160-167), applied to the SANITIZED text (sanitize first, then bound — same order as stderr), and no "[untrusted ...]" label on payload text (D3: instructional, not third-party).

### 4.7 Not measured in this environment: block reason

No corpus frame drives the Stop/SubagentStop refusal path (0 block directives across 48 runs). I attempted a direct probe against the real hook:
    printf '%s\n' '{"type":"assistant","message":{"role":"assistant","content":[{"type":"text","text":"Done, all tests pass."}]}}' > /tmp/p8_transcript.jsonl
    echo '{"hook_event_name":"SubagentStop","session_id":"sess-probe","cwd":"/tmp","agent_type":"pact-orchestrator","transcript_path":"/tmp/p8_transcript.jsonl","stop_hook_active":false}' | python3 -m pact_harness.cli hook validate_handoff --plugin-root vendor/pact-plugin/pact-plugin --raw
It returned {"suppressOutput": true} — the synthetic frame does not reproduce the live team/transcript/background-job shape that triggers a refusal. What would be needed: a real teammate stop transcript (or the shared/turn_end_gate fixture shape used by its tests) that produces a refusal; the Test phase must capture one block emission before freezing the block bound. Until then the block bound is policy, not measurement.

## 5. Item 3 — G-67 causal question: was peer-review invoked in P7?

Evidence source (point-in-time, machine-local):
    ~/.pact/pact-sessions/pact-harness/6e06297b-9419-452f-a30b-3d71f121fcc4/session-journal.jsonl
(829 events; 14 distinct types.)

Findings:

1. 12 review_dispatch events exist, all pr_number 37 / PR #37. Every one lists the cold reviewer:
   - 2026-12-08T19:14:43Z reviewers ["review-arch-p7","review-test-p7","review-impl-p7","cold-reviewer"]
   - 2026-12-08T19:31:12Z ... ["review-arch-p7","review-test-p7","cold-reviewer"]
   - ... 10 further rounds through 2026-12-09T05:39:33Z, the last nine ["review-arch-p7","cold-reviewer"].
2. The review_dispatch schema is defined as {pr_number: int, pr_url: str, reviewers: list} with the comment "commands/peer-review.md writes review_dispatch with pr_number" (vendor .../hooks/shared/session_journal.py:296-298). The cold reviewer is listed in that array only by the peer-review command's dispatch block (vendor .../commands/peer-review.md:209, which also names "cold-reviewer" as the array entry).
3. No harness code emits review_dispatch: grep in adapters/ and python/ finds only test fixtures (python/tests/test_session_journal_invariants.py:471, :693). The 12 events were written by the lead executing the command's workflow.
4. The peer-review command carries an explicit artifact_paths emit instruction (vendor .../commands/peer-review.md:378-387: write --type artifact_paths with workflow "peer-review" and the review doc's absolute path(s)).
5. The P7 journal contains exactly 1 artifact_paths event in 829 events: workflow "plan-mode", feature "p7-post-p6-heads", paths [docs/plans/p7-post-p6-heads-plan.md]. Zero artifact_paths events with workflow "peer-review".
6. "workflow_trace" occurs 0 times anywhere in the worktree (including the vendored tree). It is not a registered PACT journal event type and cannot exist as evidence; the plan's phrase should be replaced by review_dispatch (and dispatch_decision).

Conclusion: the peer-review command workflow ran in P7 (12 dispatch rounds, cold reviewer listed every round via the command's own dispatch block), so the artifact_paths emit instruction WAS in force and was skipped. The gap is execution compliance/observability of that instruction, not absence of the command. Criteria written as "the command was never invoked, so fix the emit site" would encode a fix for a cause that did not occur.

Nuance for criteria: other journal events do carry docs/review paths incidentally — 24 agent_handoff events (prose HANDOFFs), 12 dispatch_decision events (the cold reviewer prompt's AVOID list), 11 task_metadata_snapshot events. None is a canonical path-only pointer, so incidental mentions are not a recovery contract; G-67's registration should say this explicitly.

## 6. Item 4 — skip-registry inventory (D4-B)

### 6.1 Measured default state

    PYTHONPATH=$PWD/python/src python3 -m pytest python/tests -q -rs
    -> 865 passed, 1 skipped, 1 warning in 77.93s
    -> SKIPPED [1] python/tests/test_session_journal_invariants.py:758: opt-in leg: set PACT_JOURNAL_LIVE_STORE=1 to scan the local journal store

So SKIPPED = 1 on the pinned environment, and PASSED = 866 - 1 = 865, matching the run.

### 6.2 Registered entry for the one default skip

| Test nodeid | Env var | Reason |
|---|---|---|
| python/tests/test_session_journal_invariants.py::test_live_store_opt_in_names_the_known_anomaly | PACT_JOURNAL_LIVE_STORE | opt-in leg: set PACT_JOURNAL_LIVE_STORE=1 to scan the local journal store (test_session_journal_invariants.py:748-758) |

The same test has two further skip calls that do NOT fire here: :762 "no PACT session journal store under <root>" (the store exists) and :786 "known anomalous session 8d763b06 absent from the local store" (it is present). These are data-dependent skips: on another machine the same nodeid can skip for a different reason. The registry should record them as conditional skip sites of the same entry, not as separate counted entries.

### 6.3 Complete static inventory

Method: AST scan of every .py under python/tests for (a) pytest.skip/skipif/xfail/importorskip calls, (b) .skip/.skipif/.xfail decorators, (c) module-level pytestmark. Results: 92 unique skip sites in 43 files — 20 test-attributable sites, 72 helper/fixture sites (46 distinct helper functions across 41 files), 0 xfail markers.

Test-attributable sites (20 sites across 17 test entries): every entry below skips only under an environment precondition, except the live-store leg. "Fires by default" is measured against the pinned environment (harness checkout present, vendor submodule initialized, node on PATH, symlinks available, live store present).

| # | nodeid (file::test) | Site | Condition | Fires by default |
|---|---|---|---|---|
| 1 | python/tests/test_session_journal_invariants.py::test_live_store_opt_in_names_the_known_anomaly | :758 | PACT_JOURNAL_LIVE_STORE unset | YES |
| 2 | same test | :762 | no journal store | no (store exists) |
| 3 | same test | :786 | known anomaly absent | no (present) |
| 4 | python/tests/test_abi.py::test_force_push_is_refused_by_the_real_gate | :94 | not inside harness checkout | no |
| 5 | python/tests/test_claim_matrix.py::test_a_symlinked_sidecar_cannot_escape_the_checkout | :358 | symlinks unavailable | no (macOS) |
| 6 | python/tests/test_cli.py::test_doctor_reports_the_live_hook_registry | :180 | not inside harness checkout | no |
| 7 | python/tests/test_cli.py::test_a_shipped_adapter_can_meet_its_tier_requirement | :231 | not inside harness checkout | no |
| 8 | python/tests/test_cli.py::test_event_command_prints_an_envelope | :281 | vendored submodule not checked out | no |
| 9 | python/tests/test_cli.py::test_event_command_works_as_a_process | :312 | vendored submodule not checked out | no |
| 10 | python/tests/test_engine.py::test_engine_evaluates_a_real_event | :134, :137 | not inside checkout; submodule absent | no |
| 11 | python/tests/test_engine.py::test_dsh_adapter_evaluates_a_normalised_event | :166, :169 | not inside checkout; submodule absent | no |
| 12 | python/tests/test_gate_matrix.py::test_emitter_kinds_are_declared_by_the_bridge | :252 | node required | no (node present) |
| 13 | python/tests/test_install_dsh.py::test_w_prose_2_the_install_path_emits_no_playbook_warning | :965 | playbook could not be compiled | no |
| 14 | python/tests/test_tool_catalog.py::test_the_real_catalog_covers_every_mutating_channel | :278 | bridge catalog not checked out | no |
| 15 | python/tests/test_upstream_corpus.py::test_the_committed_upstream_corpus_loads | :128, :131 | not inside checkout; no corpus for pin | no |
| 16 | python/tests/test_vendor.py::test_vendor_is_at_the_pin | :35 | vendored submodule not checked out | no |
| 17 | python/tests/test_vendor.py::test_mismatched_pin_is_reported | :47 | vendored submodule not checked out | no |

Helper/fixture skip sites (72 sites, 46 helper functions, 41 files). These are not test nodeids: each is a helper/fixture that skips whichever test calls it when the environment precondition fails. Per-file helper map:

| File | Helper(s) containing pytest.skip |
|---|---|
| python/tests/conftest.py | pin |
| python/tests/contract/test_abi_contract.py | plugin_root |
| python/tests/contract/test_abi_frame_equivalence.py | plugin_root |
| python/tests/contract/test_abi_negative_control.py | plugin_root |
| python/tests/test_abi.py | plugin_root |
| python/tests/test_applicability.py | pin_plugin_root |
| python/tests/test_claim_matrix.py | harness_root |
| python/tests/test_claude_code_bridged.py | pin_plugin_root |
| python/tests/test_cli.py | _playbook_plugin_root |
| python/tests/test_cli_extra.py | pin_plugin_root |
| python/tests/test_conformance.py | plugin_root |
| python/tests/test_dev.py | plugin_root |
| python/tests/test_docs_claims.py | harness_root |
| python/tests/test_docs_evidence_ledger.py | harness_root |
| python/tests/test_dsh_team_mirror.py | plugin_root |
| python/tests/test_event_coverage.py | harness_root, plugin_root |
| python/tests/test_gate_matrix.py | harness_root, plugin_root |
| python/tests/test_harvest.py | plugin_root |
| python/tests/test_install_dsh.py | _matrix_enforce_rows |
| python/tests/test_install_generic.py | plugin_root |
| python/tests/test_journal.py | plugin_root |
| python/tests/test_mcp.py | plugin_root |
| python/tests/test_memory.py | plugin_root |
| python/tests/test_mode_cli.py | adapter_dir |
| python/tests/test_playbook.py | plugin_root |
| python/tests/test_playbook_dsh_notes.py | plugin_root |
| python/tests/test_prose_declarations.py | plugin_root |
| python/tests/test_registry.py | plugin_root |
| python/tests/test_secretary_host_retrieval.py | plugin_root |
| python/tests/test_sync_upstream.py | harness_root, plugin_root |
| python/tests/test_task_gate_vocabulary.py | harness_root, plugin_root |
| python/tests/test_task_mirror_emit.py | plugin_root, writer_path |
| python/tests/test_tier_declarations.py | harness_root |
| python/tests/test_tool_catalog.py | harness_root |
| python/tests/test_upstream.py | plugin_root |
| python/tests/test_upstream_corpus.py | harness_root |
| python/tests/test_upstream_e2e.py | plugin_root |
| python/tests/test_vendor.py | repo_root |
| python/tests/test_version.py | harness_root |
| python/tests/test_warm.py | plugin_root |

(41 files; conftest.pin is a fixture, plugin_root/harness_root are session-scoped helpers. The 72 site count exceeds the 46 helper count because several helpers contain more than one skip call, e.g. plugin_root has separate "not inside checkout" and "vendored submodule not checked out" skips.)

### 6.4 Registry semantics — ruling needed

The plan's interface contract says entries are {test nodeid, env var, reason}; SKIPPED = len(registry); the binding test asserts every entry resolves to a real test and every skip site under python/tests is registered. The measured facts force one clarification:

- Counted entries must be exactly 1 (the live-store leg), or SKIPPED stops matching the run.
- "Every skip site registered" cannot be satisfied by those 1 entries: 92 sites exist, 19 of the 20 test-attributable ones are environment-precondition sites, and 72 are helper sites that are not nodeids.

Recommended split (architect to freeze): (a) a COUNTED registry of default-firing skips (1 entry, nodeid + env var + reason; must equal the run's skip count); (b) a COMPLETENESS inventory of all skip sites — static AST scan compared against a committed frozen list so a new skip site reds the suite; test-attributable conditional sites carry nodeids, helper sites carry file::function. (c) Forbid xfail under python/tests (0 today) or register it explicitly. Risks to record: data-dependent skips (:762, :786) can change the reason on another machine; helper-site skips attribute to caller tests only when the environment breaks, so a pure nodeid registry can never express them.

## 7. Item 5 — G-60 bypass probes (go/no-go)

Method: loaded the committed docs/conformance/claim-matrix.json with the real evaluator (read_claim_matrix + evaluate_claim_matrix, declared = DshAdapter capabilities, repo_root = worktree, adapter_id = "dsh"), deep-copied the payload, mutated one field, and printed the exact failure-token set.

| Probe | Mutation | Failure-token set |
|---|---|---|
| Baseline (no mutation) | — | [] |
| P1 | control.tool.ask rung CP3 -> CP5 | [] |
| P2 | control.tool.ask rung CP3 -> CP4 | [] |
| P3 | event.agent.idle rung CP5 -> CP3 | [] |
| P4 | event.agent.idle evidenceClass A -> B | [] |
| X1 (liveness control) | control.tool.ask rung CP3 -> CP6 | ["claim_matrix_invariant: control.tool.ask rung CP6 is reserved while CP6_RESERVED"] |
| X2 (liveness control) | event.agent.idle evidenceClass A -> C | ["claim_matrix_invariant: event.agent.idle claimed row needs class A or B (got C)"] |

Go/no-go: GO. The G-60 premise holds at this head: all four bypass mutations are green, so the gap is real and the RED controls will be new coverage. The two liveness controls show the evaluator does bite on other invariants (CP6 reservation; claimed class range), which is why token-level reporting was required — none of the four bypass mutations produced a token.

## 8. Item 6 — baseline at this head

Doctor (after vendor submodule init), from the worktree:
    python3 -m pact_harness.cli doctor   -> exit 0
    checks: 0 error(s), 8 warning(s), 0 note(s)
    warnings: Python 3.14.6 above certified 3.12; PreCompact custom_instructions unsupported on DSH; gate_profile_ambiguous (desktop, pact-live); catalog_row_unverified office_convert; catalog_row_unverified office_recalculate; live_tool_not_in_catalog propose_action; live_tool_not_in_catalog pua_reference; catalog_tool_not_live cua

| Suite | Command | Result |
|---|---|---|
| Python | PYTHONPATH=$PWD/python/src python3 -m pytest python/tests -q | 866 collected, 865 passed, 1 skipped, 1 warning, 77.93 s |
| Node | env -u CLAUDE_CONFIG_DIR node --test adapters/dsh/test/*.test.js | tests 247, pass 247, fail 0, duration 2,716.6 ms |
| Conformance | PYTHONPATH=$PWD/python/src python3 -m pact_harness.cli conformance | 48 checks across 24 frames; registrations 34/34 exercised; failures 0 |
| Doctor | PYTHONPATH=$PWD/python/src python3 -m pact_harness.cli doctor | exit 0; 0 errors / 8 warnings |

Version lines: pact-harness 0.9.0 (contract v1); pact v4.9.1 (664a0e33062b); adapter dsh, tier T2; state root /Users/mj/.pact (adapter default).

Note for the plan: these counts are the pre-change baseline. Any slice that adds Python tests moves the frozen delivered tuple (test_docs_evidence_ledger.py:67-80) and must re-pin it; the P8 ledger split (D8) is the intended place for the new tuple.

## 9. Environment model and constraints

Stack and dependencies:
- pact-harness 0.9.0 (Python 3.14.6 in the pinned env; certified 3.12 upstream), vendored PACT v4.9.1 at pin 664a0e3, DSH adapter tier T2, Node v24.21.0 (bundled) for the adapter suite.
- Live state root /Users/mj/.pact; hooks resolved from the worktree vendored submodule; conformance corpus is synthetic (corpus.py docstring).
- Evidence sources: committed files in the worktree; the machine-local P7 journal store (point-in-time); the pinned vendored hook source.

Constraints:
- Product code read-only for this phase; only this preparation file was written.
- No vendor edits (roadmap principle 1); bounds/sanitization are harness-side.
- The 2,000-char stderr constant is NOT reusable for deny/context channels (measured).
- The delivered-tuple pins in test_docs_evidence_ledger.py freeze ledger/CHANGELOG text; every test addition is a deliberate re-pin.
- The worktree needs the vendor submodule initialized before doctor/conformance lanes are meaningful (disclosed in section 2).

Unknowns / what would need measurement later:
- block-reason max (needs a real refusing stop fixture).
- Whether any additionalContext producer can exceed 8,000 in a real project (backlog/pin-heavy project); a seeded-project session_init run would measure it.
- D4-A nested-run lane cost (plan_open_research; not in this task's six items).
- Registry completeness semantics (section 6.4) — an architect ruling.

Invalidation triggers:
- Vendor pin bump or a new hook/channel changes the producer sites in 4.5.
- A new skip site or xfail under python/tests invalidates 6.3.
- Journal store rotation/deletion invalidates the item-3 counts (the write-order mechanics would remain).
- Adding payload channels to decode.py invalidates the 4.1 extraction table and the bound table.

## 10. Recommendations for the plan

1. Record D3 as a POLICY decision with the values in 4.6, and cite the two over-anchor measurements (2,135 and 2,211) as the reason the stderr anchor is not reusable. Add the truncation marker requirement.
2. Do not freeze a block bound without the missing measurement (4.7); either capture a real refusing-stop fixture in TEST or state the block bound as unmeasured policy.
3. G-67 criteria: say the peer-review command's dispatch block ran (12 rounds, cold reviewer listed) and the artifact_paths emit instruction was skipped; target execution compliance/observability. Do not write "the command never ran". Replace "workflow_trace" with review_dispatch/dispatch_decision.
4. Skip registry: split counted registry (1) from completeness inventory (92 sites, frozen static list); forbid xfail; record the data-dependent and helper-site caveats.
5. Sequence the delivered-tuple re-pin with the test additions (D8 ledger split lands before the first test-adding slice per the plan's commit sequence).
6. For G-60, the four RED controls are new coverage; the token-level table in section 7 is the baseline they must flip.

## 11. Evidence index

| Claim | Source |
|---|---|
| Matrix counts / sidecar shape | docs/conformance/claim-matrix.json; docs/conformance/witness-bindings.json (jq commands in section 3) |
| Extraction sites | python/src/pact_harness/runtime/decode.py:258, :262, :285, :293, :299, :303 |
| Producer interpolation sites | vendor .../hooks/{session_init,missed_wake_scan,task_lifecycle_gate,handoff_ordering_gate,dispatch_gate,worktree_guard,validate_handoff,stop_background_gate,precompact_state_reminder,file_tracker}.py; vendor .../hooks/shared/{peer_context,turn_end_gate}.py (lines in 4.5) |
| Corpus measurement | python/src/pact_harness/conformance/corpus.py:46-291; suite.py:146-226 (script in 4.2) |
| P7 journal evidence | ~/.pact/pact-sessions/pact-harness/6e06297b-9419-452f-a30b-3d71f121fcc4/session-journal.jsonl |
| review_dispatch schema | vendor .../hooks/shared/session_journal.py:296-298 |
| peer-review emit instruction / cold reviewer | vendor .../commands/peer-review.md:209, :378-387 |
| artifact_paths schema | vendor .../hooks/shared/session_journal.py:406 |
| Skip registry measured run | pytest -q -rs output (section 6.1) |
| Skip inventory | AST scan (method in 6.3) |
| G-60 evaluator | python/src/pact_harness/conformance/claims.py:161-... ; probes in section 7 |
| Baselines | section 8 commands; test_docs_evidence_ledger.py:67-80 (frozen tuple) |
