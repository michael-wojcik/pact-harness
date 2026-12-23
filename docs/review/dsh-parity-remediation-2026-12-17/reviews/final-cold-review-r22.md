# Round-22 anonymous cold diff review — historical record

Recorded verbatim from the anonymous cold reviewer's closing message (agent-17), 2026-12-18. Reviewed frozen tracked HEAD b813470bff8c8064d83efb4ec5cd2b125d69a15c. This report is excluded reviewer material, not official evidence or a final certification. Its non-blocking suggestion S1 required triage before any final freeze.

🛠️: Review complete. I found one non-blocking parity defect; no blocking defect was established.

## What the diff claims to do

Derived from the diff, tests, and comments at `b813470bff8c8064d83efb4ec5cd2b125d69a15c`, this change set claims to close DSH/PACT behavioral gaps by:

- Confining adapter-owned state files, task mirrors, team state, worker sockets, and forged evidence beneath validated directories using owned, non-symlink components, private modes, and atomic replacement.
- Adding an explicit worker capability handshake and envelope v2 `turn_stop` support across the JS client, Python worker, decoder, engine, and DSH adapter, including stop steering, loop guarding, and caller-owned background-job reporting.
- Normalizing installed DSH tool arguments and results into the canonical PACT shapes, including strict installed-result projections for task, terminal, shell, and patch tools.
- Resolving project-memory targets from the pinned Python resolver, locking ownership, retaining a live or unknown foreign session block while preserving newer host edits elsewhere, atomically restoring the merged document and baseline, and reproducing the pinned pin-state calculation.
- Adding extensive JS/Python regression coverage and evidence/matrix artifacts asserting these behaviors.

## Findings

### Blocking — nothing found

No blocking finding was established from the diff.

### Suggestion

**S1. The JS pin-state classifier is not Unicode-equivalent to the pinned Python oracle, producing a wrong baseline count.**

- Location: `adapters/dsh/lib/project-memory-guard.js:1406`, used through `bestEffortPinState:1731` and `computeBaseline:1756`.
- Cause: the port models Python `re.IGNORECASE` with JS `/iu`. Python matches `<scrİpt>` as `<script>` because `İ` case-folds to `i`; JS `/iu` does not. Consequently Python classifies the following HTML block as type 1, while JS reads its contents as ordinary Markdown and can treat later fence lines as `CODE`. Python’s pinned `find_lines` still counts PROSE `### ` rows inside that HTML block; JS excludes the same rows as fenced code.
- Reproduced minimal document:

```markdown
<!-- PACT_MEMORY_START -->
## Pinned Context
### One
<scrİpt>
```
### Two
```
</script>
<!-- PACT_MEMORY_END -->
```

- Actual result: pinned `shared.claude_md_drift._pin_state` returns `("found", 2)`; JS `bestEffortPinState` returns `{"state":"found","count":1}`.
- Failure scenario: when the guard writes a merged document and its baseline, it records the JS count `1`. A live/unknown foreign block can remain preserved while the guard owns writing this baseline. The pinned drift consumer then compares its independently calculated count against the wrong stored count; pinned code uses this count for growth/pin-cap decisions and advisory wording in `claude_md_drift.py:189-197,243-257`. A second minimized case returns pinned `("not_found", None)` versus JS `{"state":"no_markers","count":null}`, also changing stored state.
- Evidence: a scratch-only differential probe over 25,000 generated documents reported 35 mismatches; replacing the exotic `<scrİpt>` token with `<script>` reduced mismatches to zero. The existing official suites do not catch this.
- Suggested fix: use a Python-equivalent case-folding matcher for the ASCII named tokens, including the four extra Python `[A-Za-z]` case-insensitive matches, and add this document as an oracle regression vector.

### Nitpick — nothing found

## Merge-block sentence

This review establishes no merge-blocking defect; the ordinary merge gates still apply—required approval, green tests, and clean lint—and S1 should ideally be corrected or explicitly accepted as a narrow Unicode edge-case limitation before merge.

## Open questions

No open questions. No pre-existing failing tests were observed; both prescribed suites and the whitespace gates passed.

## Coverage boundary and receipts

### Worktree identity and test receipts

- Reviewed commit/worktree HEAD throughout: `b813470bff8c8064d83efb4ec5cd2b125d69a15c`.
- Before the Node suite, `git status --porcelain --untracked-files=all` showed only untracked `docs/` review output. After the Node suite: same, 318 status entries.
- Node command, from `adapters/dsh` with the prescribed PATH and fresh private HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG_CONFIG_HOME under the scratch directory and without `CLAUDE_CONFIG_DIR`:

```text
node --test test/*.test.js
exit 0 — 522 tests passed, 0 failed, 0 skipped (duration about 20.4 s)
```

- Before the Python suite: same HEAD and untracked-docs-only status, 318 entries. After it: 322 entries; the increase was four externally created untracked `docs/review/...final-peer-review-r22-{architect,runtime,security,test}.md` files. No test-generated worktree artifact appeared.
- Python command, from the worktree root with the same fresh environment and prescribed `PYTHONPATH`, `PACT_PLUGIN_ROOT`, `PYTHONDONTWRITEBYTECODE`, absolute interpreter:

```text
/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m pytest -q -p no:cacheprovider --tb=short python/tests
exit 0 — 1542 passed, 1 skipped in 449.26 s
```

- Lint: before and after the checks, HEAD remained correct and status showed only untracked docs (322 entries). `git diff --check` and `git diff --check origin/main...b813470bff8c8064d83efb4ec5cd2b125d69a15c` both exited 0.
- `TMPDIR` was `/private/tmp/pact-review-db331ca4/r22/tmp`; no `--basetemp` was supplied.
- Later read-only scratch probes recorded HEAD still at the reviewed commit. The worktree status had meanwhile gained externally made tracked changes confined to `README.md` and `docs/**`, plus more untracked `docs/**` files. They were not written by this review; no reviewed adapter or Python source path appeared modified. Because those edits were external and postdated the official suite receipts, clone attribution was neither needed nor performed for the official runs, which matched the reviewed tree when executed.
- No files were staged, edited, checked out, or reset in the worktree. Probe scripts were written only under `/private/tmp/pact-review-db331ca4/r22`. No PR, PR comments, commit-message text, task tools, `SendMessage`, or pact-memory were used.

### Paths read or examined

Diff hunks and/or resulting source were examined for:

- JS runtime: `adapters/dsh/index.js`, `adapters/dsh/fixtures/fake_worker.mjs`, `adapters/dsh/lib/decisions.js`, `events.js`, `project-memory-guard.js`, `state_paths.js`, `tasks.js`, `tools.js`, `worker.js`, `tool-catalog.json`, `package.json`.
- JS partial review: `adapters/dsh/lib/forge_readiness.js` and `adapters/dsh/lib/team.js` (material changed regions read; remaining diff hunks not read).
- Python runtime/contract: `python/src/pact_harness/adapters/dsh.py`, `cli.py`, `conformance/catalog.py`, `contract/__init__.py`, `contract/codec.py`, `contract/directives.py`, `engine.py`, `runtime/decode.py`, `runtime/project_memory.py`, `runtime/warm.py`, `runtime/worker_identity.py`.
- Tests inspected selectively, not their complete diffs: `adapters/dsh/test/project_memory_guard.test.js` lines 1460–1605 and targeted interrupt/tool tests via grep; pinned oracle sources `vendor/pact-plugin/pact-plugin/hooks/shared/claude_md_markers.py`, `claude_md_drift.py`, `claude_md_manager.py`, `pin_caps.py`, `staleness.py`, and turn-end job logic were read as oracle material, not as author claims.

### Changed paths whose diff hunk was not read

- **Explicitly avoided by the task:** `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/architecture/abi.md`, `docs/review/**` including the three compaction/closure reports and tarballs, `CLAUDE.md`, task and memory stores. Reason: forbidden by the review boundary.
- **Other documentation/config additions, judged review-not-relevant after code review:** `README.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, `docs/conformance/witness-bindings.json`, `docs/latency.md`, `docs/platforms/dsh.md`, `docs/platforms/unsupported.md`, `docs/roadmap.md`. Their executed claim tests passed, but I did not independently audit documentary claims.
- **JS test files — diff hunks not read; entire JS suite executed:** `adapters/dsh/test/apply_patch_oracle.test.js`, `catalog_alias.test.js`, `event_coverage.test.js`, `forge_readiness.test.js`, `harvest_root.test.js`, `lifecycle.test.js`, `pre_advisories.test.js`, `project_memory_guard.test.js` (only selected portions read), `project_memory_integration.test.js`, `state_confinement.test.js`, `state_paths.test.js`, `tasks.test.js`, `team_confinement.test.js`, `tool_catalog.test.js`, `tool_normalization.test.js`, `turn_stop.test.js`, `turn_stopping.test.js`, `wire.test.js`, `worker.test.js`, `worker_private_state.test.js`, `worker_socket_path.test.js`.
- **Python tests — entire Python suite executed:** `python/tests/contract/spec_only_host.py`, `python/tests/contract/test_abi_frame_equivalence.py`, `python/tests/test_claim_matrix.py`, `test_cli.py`, `test_decode.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_docs_unsupported.py`, `test_doctor_github.py`, `test_doctor_lifecycle.py`, `test_dsh_adapter.py`, `test_dsh_legacy_frame.py`, `test_event_coverage.py`, `test_gate_matrix.py`, `test_memory.py`, `test_parity_boundaries.py`, `test_parity_evidence.py`, `test_parity_runtime_witnesses.py`, `test_project_memory_resolver.py`, `test_tool_catalog.py`, `test_turn_stop_contract.py`, `test_turn_stop_decoder.py`, `test_turn_stop_engine.py`, `test_version.py`, `test_warm_request_bounds.py`, `test_worker_capability.py`, `test_worker_identity_private.py`, `test_worker_private_state.py`.
- **Fixtures:** `python/tests/fixtures/dsh-parity-frozen-audit-98959a6.manifest.json`, `python/tests/fixtures/dsh-parity-frozen-audit-98959a6.tar.gz`, `python/tests/fixtures/frozen-baseline-98959a6.tar.gz`. Reason: large frozen evidence assets; judging their provenance was outside this code review.
- **Parity evidence/witness tooling — diff hunks not read:** `tools/parity_evidence/__init__.py`, `archive.py`, `boundaries.py`, `cli.py`, `dispositions.py`, `frozen_fixture.py`, `host_contract_probe.mjs`, `probe_fork.py`, `receipts.py`, `verify_closure.py`; `tools/parity_witnesses/__init__.py`, `runtime_witness_driver.mjs`, `runtime_witness_runner.py`. Reason: auxiliary evidence generation/integrity machinery; exercised indirectly by the Python suite, but not independently reviewed here, so this report makes no independent assurance about their closure claims.

### Commands not run

No real installed-DSH end-to-end host interaction, Git/GitHub provisioning command, mutation of the worktree, or evidence-archive regeneration was run. The review used the prescribed Node/Python suites, whitespace gates, source inspection, and a scratch differential oracle probe described above.
