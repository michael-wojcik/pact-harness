# Round 19 independent test and truth-discipline review

- Reviewer: `r19-test-reviewer` (pact-test-engineer persona), read-only peer reviewer for the team lead.
- Reviewed revision: `dff930cd27a2931b0be12a5f16c04b240465f0f9` (parent `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3`), working tree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- Closed at: 2026-12-18 11:11:50 EST.

## Verdict

**READY / CLEAN for the assigned test and truth-discipline lane.** No confirmed P0, P1, P2 or P3 defect was found in the Round-19 tests, documentation truth reconciliation, or the two product corrections as exercised by those tests. This is a scoped peer-review verdict on the frozen revision, not a substitute for the lead's final official evidence emission/audit or a claim that I ran every suite.

## Scope checked

- Product delta: `adapters/dsh/lib/tools.js` (strict closed affirmative native-bash legacy flat shape; installed foreground nested DTO path retained) and `python/src/pact_harness/runtime/project_memory.py` (normalized lexical and canonical-resolved strict-descendant checks on the pinned baseline).
- Tests and truth assertions: `adapters/dsh/test/tool_normalization.test.js`, `adapters/dsh/test/project_memory_guard.test.js`, `python/tests/test_project_memory_resolver.py`, `python/tests/test_claim_matrix.py`, `python/tests/test_docs_claims.py`, `python/tests/test_docs_evidence_ledger.py`, `python/tests/test_gate_matrix.py`.
- Documentation: `README.md`, `docs/platforms/dsh.md`, `docs/plans/dsh-behavioral-parity-remediation.md` (Revision 22, Section 31; historical Sections 30 and earlier marked superseded) and the rebinding-related updates in the truth tests.

## Evidence and assessment

### 1. Legacy-flat Bash normalization (F-RC-01 / F-01 hardening)

The R19 test `r19_legacy_flat_bash_success_is_a_strict_closed_affirmative_shape` exercises both the public normalizer and the `tool.pre` event projection. Its positive controls are plain/null-prototype/frozen own-data records with string `stdout` and `stderr`, finite numeric `exitCode` exactly zero (including signed zero), and optional own `interrupted: false`; the normalized result is the exact flat `{stdout, stderr, interrupted:false}` shape. Negatives cover reported errors (`error`, `isError` true/false, `errorMessage`), extra/unknown and interruption-like fields, mistyped/truthy/string/null/undefined `interrupted`, missing/null/string/boolean/non-finite/nonzero/out-of-range/bigint exit codes, malformed streams, accessors, symbols, non-enumerables, exotic prototypes and throwing Proxies; each must return only `{value}`, preserve raw identity and leave the source unmodified. Native `pwsh`, `terminal_send` and other native producers do not admit the legacy flat form. I found no weakened or overfitted assertion. The deliberate conservative refusal of extra benign keys on the synthetic legacy fixture is consistent with the documented closed affirmative policy, not a defect.

Independent scratch probe against the parent implementation (archived with `git archive` to `/tmp`, no worktree mutation) and current source, calling `normalizeToolResult('Bash', {}, value, 'bash')`:

- Cold finding shape `{stdout:'', stderr:'failed', exitCode:0, error:'failed', isError:true}`: parent returned `{stdout:'', stderr:'failed', interrupted:false}`; current returns `{value:<same raw object>}`.
- Closed affirmative flat fixture `{stdout:'ok', stderr:'', exitCode:0}`: both return `{stdout:'ok', stderr:'', interrupted:false}`.
- Truthy `interrupted:true`, string `interrupted:'false'`, and native `pwsh` with the flat fixture: both revisions return `{value:<same raw object>}`; these are valid boundary controls retained in the new test, not claimed as newly introduced parent failures.

### 2. Pinned-baseline containment hardening

The resolver now accepts an affirmative symlink-alias stateRoot only after both containment checks and returns the canonical physical baseline while preserving the raw `request.stateRoot`, pinned `sessionDir`, and target fields. The new tests construct actual filesystem layouts under `tmp_path`: symlinked parent directory and symlinked baseline file escaping outside the state root, lexical `..` escape, equality and canonical equality refusals, and `Path.resolve` failures (typed `ERROR_MISMATCH` / `resolver_mismatch` before any `baselinePath`). They assert no baseline is created or changed outside, and the updated writer parity guard expects the canonical physical baseline. The implementation's `resolve(strict=False)` canonicalization and documentation explicitly limit this to a point-in-time check; no openat2/TOCTOU-free guarantee is claimed. That residual race is documented and is not an R19 regression.

As an additional red/green check, I ran the revised resolver test module from the current worktree while prioritizing an archived parent `python/src` on `PYTHONPATH` in `/tmp` (current unchanged harness/vendor symlinked for fixture resolution): 8 failed and 9 passed. Failures include the newly introduced private `_confined_baseline_path` direct units being absent on parent (expected for new helper tests) and behavioral assertions where the old code returned `ok` for a symlink escape the revised tests require to be refused. With current source, the same module is green as part of the focused run below.

### 3. Truth reconciliation, counts and limits

- Revision references were advanced consistently (plan revision 21→22, audit round 18→19, title/control wording and proof labels); historical sections are explicitly superseded. Proof-label updates are exact expected-string replacements rather than relaxing assertions, and `_missing` mutation checks still reject removed or stale proof language. No future final HEAD, fingerprint or mutable receipt hash was hardcoded into tracked docs in the reviewed delta.
- `P8_COLLECTED = 1517` is not merely asserted: I independently ran the same hermetic collection command as the test (`python/tests -q --collect-only`, worktree package first) and measured **1517 tests collected in 0.62s**, exit 0.
- Plan Revision 22 Section 31, line 1081, labels the owner counts (js-bridge full hermetic Node candidate 513 passed/0 failed; runtime-witness focused resolver 17; adjacent resolver/worker 86 with one existing third-party warning; targeted normalizer/catalog/worker 95; project-memory guard 26) as dated, scoped owner candidate observations only, not official evidence, receipt predicates or a fresh complete evidence-suite pass. I did not rerun those exact owner groupings and make no independent claim for 513/86/95/26; my independent counts below are differently scoped. README/platform documentation state Round-19 semantics and limits without upgrading any gate verdict or promotion. The plan's static eligibility statement remains conditional on final official Round-19 receipts emitted and audited on the exact frozen source; checked-in docs do not claim already-measured official totals.

## Independent focused execution (current frozen HEAD, read-only)

| Check | Command summary | Result |
|---|---|---|
| Node regression files | `node --test adapters/dsh/test/tool_normalization.test.js adapters/dsh/test/project_memory_guard.test.js` | **91 tests, 91 pass, 0 fail, 0 skipped**, exit 0 (~9.2 s). |
| Python resolver + truth files | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<WT>/python/src:<WT>/tools python3 -m pytest -p no:cacheprovider -q python/tests/test_project_memory_resolver.py python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_docs_evidence_ledger.py python/tests/test_gate_matrix.py` | **134 passed, 1 warning in 8.05 s**, exit 0. Warning is the pre-existing third-party `pytest_asyncio` fixture-loop-scope deprecation. |
| Collection count | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<WT>/python/src python3 -m pytest python/tests -q --collect-only` | **1517 tests collected in 0.62 s**, exit 0. |
| Parent red/green probes | Scratch `/tmp` only: archived parent Node module and Python package compared with frozen current code | Cold exploit flattened by parent and wrapped by current; revised resolver module rejects parent (8 failed/9 passed). Scratch removed; no tracked or product files modified by reviewer. |

Mid-review my first Python run had exactly two failures in `test_claim_matrix.py` (`test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`, `test_stale_receipt_or_code_hash_cannot_keep_eligibility`) because the excluded claims sidecar still bound the previous snapshot while official runtime receipt was already final-bound. I did not treat that transient as a source defect. After the excluded sidecar was rebound, both targeted tests passed and the full focused Python run above reported 134 passed with zero failures.

## Limits and non-findings

- I did not run the complete Node adapter suite or complete Python suite and do not certify the owner-reported full candidate counts; the lead owns the final full gate. All results above are directly executed observations on this frozen source, not official receipt predicates.
- I did not edit product code, tracked tests, docs, official evidence, sidecar, closure files or git history. My only write is this excluded peer-review report.
- No blocking test/truth-discipline findings. No verdict upgrade, installed-host behavior claim or TOCTOU-free guarantee is implied.
