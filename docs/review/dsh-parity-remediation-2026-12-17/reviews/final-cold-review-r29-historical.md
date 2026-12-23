🛠️: **Cold review — blocking evidence-integrity defect**

## What the diff claims to do

From the diff alone, it claims to deliver the DSH behavioral-parity remediation: strict v1/v2 envelope and `turn_stop` handling; consent-safe `AskUserQuestion` and tool-result normalization; confined ownership-checked state paths and atomic task/team/readiness writes; project-memory ownership locking and a pinned Python resolver; worker capability negotiation and bounded socket/startup handling; catalog/doctor updates; and parity evidence tooling, receipts and closure checks bound to the delivered source. The added tests explicitly demand dynamic binding: receipts and manifest must record the current source tree fingerprint.

## Findings

### Blocking

**F-01 — Added receipts and manifest are not bound to the delivered source, and three added tests fail deterministically.**

The changed assertions at [test_gate_matrix.py:827](/private/tmp/pact-review-db331ca4/r30/repo/python/tests/test_gate_matrix.py#L827), [:960](/private/tmp/pact-review-db331ca4/r30/repo/python/tests/test_gate_matrix.py#L960), and [:1081](/private/tmp/pact-review-db331ca4/r30/repo/python/tests/test_gate_matrix.py#L1081) compare `sourceTreeSha256` recorded in the newly added receipts/manifest against the live fingerprint from [receipts.py:2714](/private/tmp/pact-review-db331ca4/r30/repo/tools/parity_evidence/receipts.py#L2714).

- Recorded baseline: `ca643ec9b02d…`
- Actual fingerprint of clean `a072790421c957b10d7913f2067edc330e3c8b04` checkout: `ae2d5db4419a914f805070bebda35ce3a24d5b2e90bb9ef597d32e280c56d7b1` (346 files).
- The original worktree produces the same `ae2d5db4…` fingerprint and per-path contents as the clone.

Concrete failures from the full Python command:

- `test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt` — assertion at line 827.
- `test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts` — assertion at line 960.
- `test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope` — assertion at line 1081.

The manifest and receipts were added by this diff, as were the failing assertions; none of the three test functions exist at merge-base `1719b9cd…`. Therefore these are diff findings, not pre-existing failures. Any fresh checkout running the documented suite fails these tests, and the added evidence cannot be said to bind or verify the delivered tree.

**Merge-block:** This diff must not merge while the added suite has three failures and its receipts/manifest record a source fingerprint that differs from the delivered tree; regenerate and rebind the evidence to the final source (or otherwise make the tree match the recorded binding) and rerun the full suite cleanly.

### Suggestions

Nothing found.

### Nitpicks

Nothing found.

## Open questions

None affecting the verdict. The diff establishes the binding mismatch; which earlier tree produced the recorded hash is not determinable from the diff and is unnecessary to the finding.

## Coverage boundary and receipts

### Paths read

- DSH product source: `adapters/dsh/index.js`, `lib/decisions.js`, `lib/events.js`, `lib/forge_readiness.js`, `lib/project-memory-guard.js` (new, full), `lib/state_paths.js` (new, full), `lib/tasks.js`, `lib/team.js`, `lib/tools.js`, `lib/worker.js`.
- Python product source: `adapters/dsh.py`, `cli.py`, `conformance/catalog.py`, `contract/__init__.py`, `contract/codec.py`, `contract/directives.py`, `engine.py`, `runtime/decode.py`, `runtime/project_memory.py` (new, full), `runtime/warm.py`, `runtime/worker_identity.py`.
- Tests: [test_gate_matrix.py](/private/tmp/pact-review-db331ca4/r30/repo/python/tests/test_gate_matrix.py) lines 1–85 and 940–970 plus constants/assertions around the failures. Other tests were executed but not reviewed line-by-line.
- Tooling: only `source_tree_fingerprint` behavior in [receipts.py](/private/tmp/pact-review-db331ca4/r30/repo/tools/parity_evidence/receipts.py) was exercised/inspected to diagnose the mismatch.
- No file under the avoided paths was opened directly; receipt values came from the failing test assertions.

### Test receipts

All reported runs used the clean scratch clone `/private/tmp/pact-review-db331ca4/r30/repo`, because the original worktree already had 168 modified tracked `docs/review/**` files before testing. The clone was made from the worktree’s local repository, remote removed, detached at `a072790421c957b10d7913f2067edc330e3c8b04`.

- **Node:** Before/after `HEAD` = `a072790421c957b10d7913f2067edc330e3c8b04`; `git status --porcelain --untracked-files=all` empty before and after. Command: hermetic `env -i` with short `/tmp` scratch for `HOME`/`PACT_HOME`/`DSH_HOME`/XDG, `TMPDIR=/private/tmp/pact-review-db331ca4/r30/tmp`, `/Users/mj/n/bin/node --test test/*.test.js` from `adapters/dsh`. Result: **553 passed, 0 failed, 0 skipped, 0 todo, exit 0**, ~74s. The fresh clone initially had an empty gitlink submodule directory; hydrating the scratch clone with the worktree’s existing vendored plugin content (worktree untouched) was required. The earlier unhydrated attempt’s 41 fixture-missing failures are setup artifacts, not findings.
- **Python:** Before/after `HEAD` = `a072790421c957b10d7913f2067edc330e3c8b04`; status empty before and after. Command: hermetic `env -i`, same required `TMPDIR`, `PATH=/Users/mj/.pyenv/versions/3.14.6/bin:/Users/mj/n/bin:/usr/bin:/bin:/usr/sbin:/sbin`, `PYTHONPATH=<clone>:<clone>/python/src`, `PACT_PLUGIN_ROOT=<clone>/vendor/pact-plugin/pact-plugin`, `PYTHONDONTWRITEBYTECODE=1`, `/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests`. Result: **exit 1; 3 failed, 1549 passed, 1 skipped, 1 warning**, ~1111s. The skip is not counted as passed. No status paths changed, so no reproduced paths; the clone result stands for the diff. A merge-base clone was therefore not rerun.

### Commands not run / probes

- No lint gate is configured.
- No mutation probes were run.
- The full Python suite was not run in the worktree, per the dirty-status rule.
- No merge-base clone test run was needed because the clone status was unchanged and the failing tests/functions do not exist at merge-base.

### Changed paths whose diff hunks were not read

- **Metadata/test fixtures:** `.gitattributes`, `README.md`, `adapters/dsh/fixtures/fake_worker.mjs`, `adapters/dsh/lib/tool-catalog.json`, `adapters/dsh/package.json` — metadata/data or fixture; not line-reviewed, exercised indirectly by the suite.
- **Node tests (21):** `apply_patch_oracle`, `catalog_alias`, `event_coverage`, `forge_readiness`, `harvest_root`, `lifecycle`, `pre_advisories`, `project_memory_guard`, `project_memory_integration`, `state_confinement`, `state_paths`, `tasks`, `team_confinement`, `tool_catalog`, `tool_normalization`, `turn_stop`, `turn_stopping`, `wire`, `worker`, `worker_private_state`, `worker_socket_path` (all under `adapters/dsh/test/*.test.js`) — not read line-by-line; suite executed.
- **Python tests (31):** all changed paths under `python/tests/` listed by `git diff --name-only`: `contract/spec_only_host.py`, `contract/test_abi_frame_equivalence.py`, `fixtures/dsh-parity-frozen-audit-98959a6.manifest.json`, `fixtures/dsh-parity-frozen-audit-98959a6.tar.gz`, `fixtures/frozen-baseline-98959a6.tar.gz`, and `test_claim_matrix.py`, `test_cli.py`, `test_decode.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_docs_unsupported.py`, `test_doctor_github.py`, `test_doctor_lifecycle.py`, `test_dsh_adapter.py`, `test_dsh_legacy_frame.py`, `test_event_coverage.py`, `test_gate_matrix.py` (only excerpts read), `test_memory.py`, `test_parity_boundaries.py`, `test_parity_evidence.py`, `test_parity_runtime_witnesses.py`, `test_project_memory_resolver.py`, `test_tool_catalog.py`, `test_turn_stop_contract.py`, `test_turn_stop_decoder.py`, `test_turn_stop_engine.py`, `test_version.py`, `test_warm_request_bounds.py`, `test_worker_capability.py`, `test_worker_identity_private.py`, `test_worker_private_state.py` — executed but not read line-by-line, except failing test excerpts.
- **Evidence tooling (13):** `tools/parity_evidence/{__init__,archive,boundaries,cli,dispositions,frozen_fixture,host_contract_probe.mjs,probe_fork,verify_closure}.py`/`.mjs` equivalents, `tools/parity_evidence/receipts.py` (only fingerprint function inspected), and `tools/parity_witnesses/{__init__.py,runtime_witness_driver.mjs,runtime_witness_runner.py}` — not reviewed line-by-line; secondary evidence-production tooling, only fingerprint binding investigated. (Exact changed set: the 10 listed `parity_evidence` paths plus the 3 `parity_witnesses` paths.)
- **Documentation/evidence (348 paths):** all 339 changed paths under `docs/review/**`, plus `docs/architecture/abi.md`, `docs/conformance/{claim-matrix,gate-matrix,witness-bindings}.json`, `docs/latency.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/platforms/{dsh,unsupported}.md`, `docs/roadmap.md` — not read; excluded author/evidence narrative and outside code-review scope. No changed path was skipped for being unreadable.
