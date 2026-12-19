## What the diff claims to do

Derived from the diff alone, the change is a DSH parity remediation spanning five areas:

- **Versioned turn-stop protocol:** adds envelope v2 with a single typed `turn_stop` (`continue: false`, bounded `stop_reason`) across the Python contract, engine folding, decoder, worker capability negotiation, and JS validation/rendering. At `tools/pre-execute`, a deny can carry bounded guidance; at `agent/turn-stopping`, a stop is logged rather than steering another continuation.
- **DSH tool and result projection:** stricter descriptor-only snapshots and normalization of installed DSH payloads for Bash, PowerShell, terminal, `apply_patch`, `AskUserQuestion`, task tools, `SendMessage`, and `TaskStop`, including conservative patch recognizers and interruption classification.
- **State confinement and durability:** private directories and AF_UNIX socket paths, atomic state-file operations, normalized task/team paths, confined forge-readiness records, and hardened project-memory ownership, locking, merge, pin-state, and baseline handling.
- **Worker hardening:** bounded request reads/timeouts, capability checks, private socket-path validation, and typed resolver errors.
- **Witness and verification tooling:** expanded Node/Python tests, parity-evidence tools, runtime witness drivers, and conformance documentation.

## Severity-ranked findings

### Blocking

**B-1 — A `shadow` or `off` gate’s `turn_stop` still changes enforced decisions and suppresses an enforced steer.**  
Locations: `adapters/dsh/index.js:2600-2612`, `adapters/dsh/index.js:3051-3060`, `adapters/dsh/lib/decisions.js:462-468`.

`turnStopOf(envelope)` returns the stop intent from any validated v2 envelope without consulting per-gate settings. The pre-tool path consumes it before filtering directives through `visibleDirectives`/`shouldEnforce`; the turn-stopping path returns early before enforcing a `block` from another gate.

Concrete reproduction, executed in a scratch probe against HEAD:

- Configuration: global `mode: enforce`, `merge_guard_pre: enforce`, `acceptance_stall_launcher: shadow` (or `off`).
- A pre-tool envelope contains an enforced `merge_guard_pre` deny, plus the shadow/off acceptance-stall deny and `turn_stop`.
- Actual result: the enforced deny reason becomes:

  > `force-push needs approval`

  followed by:

  > `PACT_TURN_STOP_GUIDANCE (gate: merge_guard_pre): ... Stop now instead of retrying or calling more tools. Stop reason: STALL STOP`

- The control envelope without the acceptance-stall directives returns only `force-push needs approval`. The same leakage occurs with `acceptance_stall_launcher: off`.
- With the same shadow setting at `agent/turn-stopping`, a valid envelope carrying the shadowed stop plus an enforced `stop_background_gate` block produces **zero steers**. Removing only the `turn_stop` produces **one steer**.

This contradicts `docs/platforms/dsh.md:302-308` (“`off` means the bridge drops that gate’s directives at every render sink”) and `docs/platforms/dsh.md:451-453` (“shadow never enforces or steers”). It is not merely a diagnostic: it suppresses an enforced steer and can append a misleading instruction to stop to an unrelated enforced denial. The guidance also misattributes the stop to `merge_guard_pre`, because attribution is taken from the first refusal rather than from the hook that authored the stop.

`adapters/dsh/test/turn_stopping.test.js:332-353` exercises the unconditional early-return behavior with synthesized mixed directives but omits gate modes, so it encodes the defect rather than guarding the shadow/off contract. Fix requires preserving or deriving the stop’s originating gate through the envelope/fold, filtering it with the same gate-mode policy as its paired refuse directives, and adding mixed-envelope regression tests for `shadow` and `off`. The reproduction probe is `/private/tmp/pact-review-db331ca4/r16/probe_turnstop_gate.mjs`; HEAD and worktree status fingerprint were unchanged before and after the run.

### Suggestions

None found beyond fixing B-1 with regression coverage.

### Nitpicks

None reported.

## Merge-block sentence

**Merge-block: yes — B-1 should block merge until a shadowed or disabled gate can no longer append stop guidance to another gate’s enforced denial or suppress an enforced turn-end steer.**

## Open questions

no open questions

## Coverage boundary and receipt

**Test receipt.** The worktree remained at `c185e35a3bde3b0bc6e2dcfc924dc01d2829b6e1`; before/after status contained only untracked `docs/review/` paths.

- **Node full suite:** hermetic `env -i` invocation of `/Users/mj/n/bin/node --test adapters/dsh/test/*.test.js` in the worktree. Passed; no skipped tests. The exact total test count was not retained.
- **Python full suite:** hermetic `/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests` in the worktree. Result: **1416 passed, 1 skipped, 1 warning in 403.61s**; log at `/private/tmp/pact-review-db331ca4/r16/pytest-full.log`. The single skip is the apply-patch oracle’s explicitly gated installed-artifact test, which ran in the Node suite.
- **Differential pin-state probe:** 5000 generated markdown documents compared between JS `bestEffortPinState` and the pinned Python `_pin_state`: **0 mismatches**.
- **Shadow/off turn-stop probe:** outputs cited in B-1; HEAD and worktree status hash identical before and after.

**Paths whose changed source/diff I read:**

- Adapters: `adapters/dsh/index.js`, `adapters/dsh/lib/decisions.js`, `adapters/dsh/lib/events.js`, `adapters/dsh/lib/forge_readiness.js`, `adapters/dsh/lib/project-memory-guard.js`, `adapters/dsh/lib/state_paths.js`, `adapters/dsh/lib/tasks.js`, `adapters/dsh/lib/team.js`, `adapters/dsh/lib/tools.js`, `adapters/dsh/lib/worker.js`, `adapters/dsh/lib/tool-catalog.json`, `adapters/dsh/fixtures/fake_worker.mjs`, `adapters/dsh/package.json`.
- Python: `python/src/pact_harness/adapters/dsh.py`, `cli.py`, `conformance/catalog.py`, `contract/__init__.py`, `contract/codec.py`, `contract/directives.py`, `engine.py`, `runtime/decode.py`, `runtime/project_memory.py`, `runtime/warm.py`, `runtime/worker_identity.py`.
- Tests/documents read only partially: `adapters/dsh/test/apply_patch_oracle.test.js`, `adapters/dsh/test/turn_stopping.test.js`, `adapters/dsh/test/wire.test.js`, and relevant excerpts of `docs/platforms/dsh.md`.

**Changed paths whose diff hunks I did not read:**

- **Barred by the review prompt’s AVOID list:** `docs/architecture/abi.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/review/dsh-behavioral-parity-remediation/phase1-coordination.md`, `phase1-docs-integrity.md`, `phase1-runtime-normalization.md`, `phase1-state-security.md`, and the two tracked `phase1-evidence/*.tgz` archives.
- **Judged not review-relevant (documentation/evidence):** `README.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, `docs/conformance/witness-bindings.json`, `docs/latency.md`, `docs/platforms/unsupported.md`, `docs/roadmap.md`.
- **Node tests not diff-reviewed (time bounded; full suite executed):** `adapters/dsh/test/catalog_alias.test.js`, `event_coverage.test.js`, `forge_readiness.test.js`, `harvest_root.test.js`, `lifecycle.test.js`, `pre_advisories.test.js`, `project_memory_guard.test.js`, `project_memory_integration.test.js`, `state_confinement.test.js`, `state_paths.test.js`, `tasks.test.js`, `team_confinement.test.js`, `tool_catalog.test.js`, `tool_normalization.test.js`, `turn_stop.test.js`, `worker.test.js`, `worker_private_state.test.js`, `worker_socket_path.test.js`. The three partially read Node tests above were not reviewed as complete diff hunks either.
- **Python tests not diff-reviewed (time bounded; all executed in the full suite):** `python/tests/contract/spec_only_host.py`, `contract/test_abi_frame_equivalence.py`, `test_claim_matrix.py`, `test_cli.py`, `test_decode.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_docs_unsupported.py`, `test_doctor_github.py`, `test_doctor_lifecycle.py`, `test_dsh_adapter.py`, `test_dsh_legacy_frame.py`, `test_event_coverage.py`, `test_gate_matrix.py`, `test_memory.py`, `test_parity_boundaries.py`, `test_parity_evidence.py`, `test_parity_runtime_witnesses.py`, `test_project_memory_resolver.py`, `test_tool_catalog.py`, `test_turn_stop_contract.py`, `test_turn_stop_decoder.py`, `test_turn_stop_engine.py`, `test_version.py`, `test_warm_request_bounds.py`, `test_worker_capability.py`, `test_worker_identity_private.py`, `test_worker_private_state.py`, plus fixtures `python/tests/fixtures/dsh-parity-frozen-audit-98959a6.manifest.json`, `dsh-parity-frozen-audit-98959a6.tar.gz`, and `frozen-baseline-98959a6.tar.gz`.
- **Evidence tooling not substantively reviewed (time bounded; outside core runtime path, covered only by suite execution):** `tools/parity_evidence/__init__.py`, `archive.py`, `boundaries.py`, `cli.py`, `dispositions.py`, `frozen_fixture.py`, `host_contract_probe.mjs`, `probe_fork.py`, `receipts.py`, `verify_closure.py`, `tools/parity_witnesses/__init__.py`, `runtime_witness_driver.mjs`, `runtime_witness_runner.py`.

**Commands/checks not run and why:** No lint gate is configured. Targeted Python reruns and merge-base clone fallback were unnecessary because full suites already completed at the frozen HEAD and status matched the required conditions. I did not run an end-to-end installed desktop DSH session; verification used the hermetic Node/Python suites and scratch wire-level probes.
