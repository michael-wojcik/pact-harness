# Round-20 independent peer review — architecture, contract coherence and documentation truth

**Reviewer:** `r20-architect-reviewer` (independent, read-only peer reviewer)
**Date:** 2026-12-18 (America/New_York)
**Lane:** architecture, contract coherence and documentation truth of the Round-20 frozen tracked source
**Task:** task-240, team `session-db331ca4`

## Verdict

**NOT CLEAN — one confirmed P2 documentation/governance-truth finding (two occurrences in the same tracked matrix row). No confirmed P0 or P1 runtime, adapter or contract-coherence defect.**

The Round-20 product changes are narrow, internally coherent with their callers' contracts, and do not overstate their point-in-time guarantees. The blocking issue for a clean truth verdict is that `merge_guard_pre`'s tracked narrative still says, in the present tense, that final emitted-and-audited Round-19 receipts establish current counts. That sentence is rendered into the current public DSH platform page and is locked in by exact golden test expectations. The same row later says only Round-20 receipts supply current proof, so the published row contradicts both itself and the repaired README/plan. This is a documentation/governance defect, not a runtime defect.

This is a lane verdict only. It is not the lead's release verdict and does not assess or certify the excluded sidecar, closure report, or closure JSON; those were outside this lane and were not audited.

## Frozen source reviewed

| Item | Independently observed value |
|---|---|
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen tracked HEAD | `a6e11169cac305dede364cd345ed0f851198aac1` |
| Parent | `dff930cd27a2931b0be12a5f16c04b240465f0f9` |
| Recomputed canonical snapshot SHA-256 | `c6c8af0db40fc4aaf655bd192740ccbf0693dd0c5d11e6d59c14a85488c23113` |
| Canonical file count | 345 (snapshot scope 346 non-ignored tracked/untracked paths, excluding the review/evidence directory under the declared exclusion) |
| Tracked working-tree delta | clean; only the authorized excluded root closure MD/JSON and `docs/review/dsh-parity-remediation-2026-12-17/` were untracked |

The recomputed fingerprint was obtained by calling `tools/parity_evidence/receipts.py::source_tree_fingerprint` on the actual worktree and was reproduced on an isolated git-backed clone. The tracked Round-20 delta is 13 files. It consists of two product files (`python/src/pact_harness/runtime/project_memory.py`, `adapters/dsh/lib/state_paths.js`), their tests and related truth tests, two governance matrices, README, the platform page and the plan.

## Confirmed finding

### F-AR-01 — P2 — Stale present-tense Round-19 current-proof authority remains in `merge_guard_pre` witness and side effects, and is rendered publicly

**Affected tracked locations**

- `docs/conformance/gate-matrix.json:58`, parsed path `rows[0].witness[0]` (string length 41,077).
- `docs/conformance/gate-matrix.json:64`, parsed path `rows[0].sideEffects[1]` (string length 10,086; JSON only; not rendered into the Markdown table).
- Public rendering of the first occurrence: `docs/platforms/dsh.md:589` (the single generated `merge_guard_pre` table row, 41,362 characters, between the `gate-matrix:begin` / `gate-matrix:end` markers at lines 586 and 604). `render_markdown` in `python/src/pact_harness/conformance/gates.py:434-466` renders witness plus blockers, not side effects.
- Tests that currently lock the stale text as golden equality: `python/tests/test_gate_matrix.py:703` (`expected_witness`, also contains the new Round-20 statements) and `python/tests/test_gate_matrix.py:706` (`expected_side_effect`, also contains the new Round-20 statements).

**Stale text, verbatim**

In `rows[0].witness[0]`, immediately after the Round-19 product-description paragraph and immediately before the new Round-20 paragraph:

> These Round-19 product corrections install no host patch and change no parity verdict or promotion; dated owner candidate counts are not official evidence, and only final emitted and audited Round-19 receipts at the exact frozen source establish current measured counts.

In `rows[0].sideEffects[1]`, immediately before the new Round-20 paragraph:

> These product corrections change no parity verdict or promotion; only final audited Round-19 receipts establish current counts.

**Why this is a current-truth defect rather than harmless history**

- Both clauses use present tense (`establish current ...`) and are not marked historical or superseded at that point. They sit in the active Round-20 narrative for a row whose promotion is still `enforce` / `proven` / static `eligible: true`.
- Each same string later contradicts its own stale clause. `rows[0].witness[0]` ends by saying the static `eligible:true` declaration is justified only by the final emitted-and-audited Round-20 `EV-RUNTIME-F01-ARMS` receipt on the exact frozen Round-20 tree; `rows[0].sideEffects[1]` says only the final official emitted-and-audited Round-20 receipt on that exact tree supplies current proof, and classifies the Round-19 official generation as superseded historical evidence. The stale clauses say the opposite about which generation establishes current counts.
- The controlling Revision-23 addendum (`docs/plans/dsh-behavioral-parity-remediation.md:1082-1108`, especially §32.4) says current proof is only final official Round-20 evidence emitted and audited on the exact frozen Round-20 source tree. The README's Round-19 section was repaired correctly to past tense: `README.md:493-494` says Round-19 receipts `established` counts at that earlier freeze and are historical for current Round-20 status; `README.md:522` assigns current measured counts to Round-20 receipts. The matrix row is the outlier.
- This is public drift: `docs/platforms/dsh.md:584` states that the block is rendered from `gate-matrix.json`. A reader of the platform page sees the false current-authority sentence before the Round-20 paragraph. `sideEffects` is not rendered there, but it is tracked governance source truth in the same matrix and is bound by tests.
- The tests passing does not clear the defect. `test_gate_matrix.py` compares both fields to golden strings that were extended with Round-20 text without deleting the old Round-19 present-tense clauses. `test_docs_claims.py:1011-1035` checks that the new Round-20 statements are present; lines 1037 onward reject selected obsolete phrases, but not these stale `Round-19 receipts establish current ...` clauses. Its requirement list at line 1031 demands the Round-20 replacement sentence while leaving the contradictory Round-19 predecessor in the same string. Thus the current passing truth suite positively locks in the stale text.
- The copies of old matrix text inside `docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/` are immutable historical snapshots and are not the defect. The defect is in the tracked, current source file and its generated public rendering, plus the current tests asserting it.

**Read-only reproduction**

```bash
cd /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16
grep -n 'only final emitted and audited Round-19 receipts at the exact frozen source establish current measured counts' docs/conformance/gate-matrix.json docs/platforms/dsh.md python/tests/test_gate_matrix.py
grep -n 'only final audited Round-19 receipts establish current counts' docs/conformance/gate-matrix.json
PYTHONDONTWRITEBYTECODE=1 python3 - <<'PY'
import json
from pathlib import Path
g = json.loads(Path('docs/conformance/gate-matrix.json').read_text())
w, s = g['rows'][0]['witness'][0], g['rows'][0]['sideEffects'][1]
assert 'only final emitted and audited Round-19 receipts at the exact frozen source establish current measured counts' in w
assert 'only final audited Round-19 receipts establish current counts' in s
assert 'Round-20 tightens adapter-support confinement' in w and 'Round-20' in s
assert 'only final audited Round-20 receipts establish current counts' in s
assert 'only final emitted and audited Round-20 receipts' in g['rows'][0]['witness'][0][-4000:] or 'Round-20 EV-RUNTIME-F01-ARMS' in w
print('confirmed: stale Round-19 current-authority clauses coexist with Round-20 current-proof clauses')
PY
```

The Python assertion above is intentionally a read-only check of the observed strings, not a proposed test. The golden `test_gate_matrix.py` passing is also direct confirmation that the stale text is accepted.

**Correction scope**

Repair the two narrative strings in `docs/conformance/gate-matrix.json` to historical/past-tense language equivalent to the README (for example, Round-19 receipts established counts at that earlier freeze and are superseded for current Round-20 proof), then regenerate the rendered block in `docs/platforms/dsh.md` and update both golden expectations in `python/tests/test_gate_matrix.py`. Add a negative truth assertion against stale `Round-19 ... establish current` wording so the prose cannot regress while positive Round-20 checks still pass. Do not alter immutable evidence snapshots. Any tracked fix changes the canonical fingerprint, so final official evidence binding must be re-established for the corrected tree; this report does not instruct how closure should handle that consequence.

## Architecture and contract assessment (no other confirmed finding)

### 1. Python symlink-loop rejection closes the reported gap at the typed resolver boundary

`_reject_symlink_loop(path: Path, subject: str) -> None` in `python/src/pact_harness/runtime/project_memory.py:254-273` calls `os.path.realpath(path, strict=True)` only to detect an OS-reported `ELOOP`. It maps state-root and baseline loops to distinct fixed messages and raises `ResolverError(ERROR_MISMATCH, ...)`, so the public RPC takes its existing typed `resolver_mismatch` route. Other `OSError` classes are deliberately left to the existing lexical/resolve/availability logic rather than broadly reclassified. `_confined_baseline_path` calls the probe for the state root and baseline after strict lexical containment and before lenient `resolve(strict=False)` (lines ~310-311). `_resolve_with_pinned` probes the state root before the public `isdir` availability gate (line ~347). The `RuntimeError` handler around session-directory derivation (lines ~393-405) maps only the cyclic symlink-loop diagnostic to the baseline mismatch and keeps other derivation failures distinct. These choices are consistent with the documented typed mismatch payload, raw-request/session spelling preservation, no mutation, and point-in-time-only guarantees. The real loop tests, contained-alias affirmative test, and injected failure tests match that contract.

### 2. JavaScript regular-leaf publication closes the directory-leaf gap without widening error translation

`writeStateFileAtomic` in `adapters/dsh/lib/state_paths.js:556-654` now requires `existing.isFile()` at both existing-leaf checks (preflight at lines ~561-566 and post-fsync/pre-rename check at lines ~622-627), after the symlink refusal and before UID/mode handling. Existing directories or other non-regular leaves therefore take the typed `StatePathError(STATE_PATH_UNSAFE, 'pact-dsh: state leaf is not a regular file: ' + target)` route; an existing directory is not chmodded or replaced. The rename wrapper at lines ~628-643 normalizes only a native error whose `code === 'EISDIR'` to that same typed error with `cause` preserving the original native Error, and rethrows every other thrown value identically. The `created` flag stays false until a successful rename, and the `finally` block closes only the owned descriptor and unlinks only a temporary this call created; it cannot clean up the target/directory. The contract remains explicitly a pair of point-in-time path checks, not a directory-handle pin or rollback/prevention claim against same-UID substitution. Existing parent-directory normalization in `ensurePrivateDir` is retained pre-existing behavior; the new no-chmod assertion is about the rejected leaf, and tests check the leaf/placeholder metadata is untouched.

### 3. Proof labels and evidence metadata inspected are coherent apart from F-AR-01

The Round-20 change alters narrative/truth fields rather than the gate-mode or promotion declaration: `merge_guard_pre` remains an actual and declared `enforce` / `proven` row with static `eligible: true`; the other rows' shadow/blocked/ineligible statuses are not promoted. The plan's §32.4 correctly separates the human-maintained static declaration, the generic receipt auditor (which does not read the matrix or compute eligibility), and `gates.py` static parity/blocker checks. README and the current plan section correctly state the Round-20 exact-source evidence condition and no fresh complete measured predicate total is claimed in advance; §32.6 labels owner/lead counts as dated scoped candidate observations only. `docs/conformance/claim-matrix.json` and the other gate-matrix Round-19 mentions I inspected are either retained Round-20 behavior descriptions or explicitly superseded historical generations, not another current-authority claim. The current stale wording is confined to the two clauses in F-AR-01.

On the official evidence bundle I read the four top-level metadata files on the frozen tree (read-only inspection, not a re-execution of the receipt suite):

| Artifact | SHA-256 | Relevant observed metadata |
|---|---|---|
| `evidence/provenance/ext-evidence.json` | `95c0f2ba5c434edd55892df0534bf429f092a39adc237c7716b80cd0fa513266` | generation-time provenance |
| `evidence/manifest.json` | `6abe4f98fa07b88f26e6ec9e01240962ee925a646cf387d1453f72ad98474041` | schemaVersion 2; baseline HEAD `a6e11169…`; 346 source-tree entries; Round-20 generation timestamp |
| `evidence/audit.json` | `3ab9d7aa0d62378e4a57cca4328838863e11317029245c5cb574b57713f0b9dc` | structural audit pass; zero errors/warnings; 75 receipts audited = 68 owned + 7 additive |
| `evidence/dispositions.json` | `86f82a4a3e1a30d06056fd90fd9d42d4056932cc03102294e181d04ddf757ecd` | all closed as verified-not-a-defect; zero verdict changes; no existing-test-result dependency |

These facts are consistent with the Round-20 narrative counts. Runtime receipt truth, the one bounded L8 divergence, security properties and full-suite test adequacy belong to the other lanes; this report does not convert this metadata inspection into an independent certification of them.

## Tests and probes actually run

All execution used isolated copies under `/tmp/pact-r20-arch.S8cvYv` outside the reviewed worktree. The git-backed verification clone included the vendored upstream at its recorded commit and the untracked Round-20 evidence directory, matched the canonical fingerprint above, and was used for freshness-sensitive tests. The actual worktree was read only. Scratch state was removed after the runs.

| Environment / command | Result |
|---|---|
| Python 3.14.6 / pytest 9.2.0, `python/tests/test_project_memory_resolver.py` | 24 passed, 1 third-party warning, 15.40s |
| Python 3.12.7 / pytest 9.0.2, `python/tests/test_project_memory_resolver.py` | 24 passed, 11.44s |
| Python 3.14.6 / pytest 9.2.0 in git-backed fingerprint-matching clone, `python/tests/test_gate_matrix.py` | 42 passed, 1 third-party warning, 0.95s; passes while locking the F-AR-01 strings |
| Python 3.14.6 / pytest 9.2.0 in same clone, `python/tests/test_docs_claims.py` | 16 passed, 1 third-party warning, 1.87s; positive Round-20 checks do not reject F-AR-01 |
| Python 3.14.6 / pytest 9.2.0 in same clone, `python/tests/test_docs_evidence_ledger.py` | 25 passed, 1 third-party warning, 8.60s |
| Node v26.13.1, `node --test --test-name-pattern='R20b' adapters/dsh/test/state_confinement.test.js` | 5 top-level R20b tests passed, 0 failed, 193ms |
| Read-only Python matrix/page/text assertions described in F-AR-01 reproduction | confirmed both stale clauses and their coexistence with Round-20 clauses |

A first extraction without git metadata produced expected environment-only failures in the doctor/gate freshness tests; using the repository-shaped clone with the vendor git repository and evidence removed those, so they are not reported as product failures. I did not rerun the complete Node adapter suite or the entire Python suite; therefore I neither reproduce nor dispute the plan's dated scoped owner reports of 20 targeted Node tests, 517 full Node tests, or 93 Python tests. No product/test failure was observed in the owning tests I ran.

## Residual uncertainty

- This lane confirms one tracked/public truth defect and finds the two product code changes contract-coherent; it is not a claim that all other lanes are clean.
- Full Node suite, complete Python suite, fresh official evidence re-emission and cross-platform native errno behavior beyond the two tested Python versions and the macOS host were not independently re-executed in this lane.
- Scope was deliberately limited to the frozen tracked source, its tests/docs and read-only inspection of official evidence metadata. Excluded closure reports/sidecars were not audited, consistent with task-240.
