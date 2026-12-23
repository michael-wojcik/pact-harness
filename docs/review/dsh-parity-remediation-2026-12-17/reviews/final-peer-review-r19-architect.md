# Round-19 independent peer review — architecture and contract coherence

**Reviewer:** `r19-architect-reviewer` (read-only peer reviewer)
**Date:** 2026-12-18 (America/New_York)
**Lane:** architecture and contract-coherence review of the Round-19 frozen tracked source
**Task:** task-240, team `session-db331ca4`

## Verdict

**READY / CLEAN — no confirmed P0, P1, P2, or P3 architecture or contract-coherence finding in the frozen tracked source.**

This is a lane verdict on tracked source and its documented/integrated contracts. It is not the lead's final release verdict and does not certify final excluded receipts, aggregate, closure, or sidecar. Official evidence and sidecar were being finalized while this review ran; their transient excluded state is not a tracked source defect.

## Frozen source reviewed

| Item | Independently observed value |
|---|---|
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Frozen tracked HEAD | `dff930cd27a2931b0be12a5f16c04b240465f0f9` |
| Parent (R18 accepted) | `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3` |
| Recomputed canonical snapshot SHA-256 | `27b5300c30ab6f4e0390480dfbd7c998125e87ae2f9d94019fd1d21deb597b72` |
| Canonical file count | 345 (snapshot scope 346 non-ignored tracked/untracked paths, excluding the review directory under the declared exclusion) |
| Tracked working-tree delta at review time | clean; only the authorized excluded root closure markdown/JSON and `docs/review/dsh-parity-remediation-2026-12-17/` were untracked |

The R19 tracked delta is 14 files, +648/−229: five product/test-related source files and nine documentation/matrix files. The only two product files changed are `adapters/dsh/lib/tools.js` and `python/src/pact_harness/runtime/project_memory.py`; the other files are tests, matrices, plan/platform docs, and README. There is no installed-host patch, no worker RPC schema widening, no new resolver route, and no gate promotion change.

## Architecture and contract findings

### 1. Legacy flat Bash admission is a closed descriptor-only seam — coherent and not widened

`normalizeToolResult` in `adapters/dsh/lib/tools.js` continues to route only canonical `Bash` calls whose installed native vocabulary is exactly `bash` or `pwsh` (around lines 772–819). Within that route, `normalizeNativeShellSuccess` first tries the strict installed nested foreground-shell DTO recognizer; that path is unchanged. Only after that fails does the R19 legacy fallback run (around lines 890–907).

The fallback is defensibly narrow:

- native must be exactly `bash`; `pwsh`, unknown, null, empty, or non-string native names never obtain legacy normalization;
- any own `kind` property blocks the fallback, so installed-looking, partially shaped, or unknown DTO variants do not fall through to the legacy branch;
- the own-property key set must be exactly the closed affirmative set `{stdout, stderr, exitCode}` plus optional `interrupted`; unknown, error-bearing, interrupt-bearing, signal/timeout, or DTO-shaped extra keys remain raw;
- `stdout` and `stderr` must be strings; `exitCode` must be a finite JavaScript number equal to `0` (so signed zero is accepted, consistently with the documented finite-number zero predicate);
- `interrupted` is optional and must be own data equal to exactly `false`; the successful result always returns a fresh string-only `{stdout, stderr, interrupted: false}` object and never forwards the input object;
- arguments are read through the existing plain-JSON-descriptor reader, which refuses proxies, inherited/custom prototypes, arrays, accessors, non-enumerable, boxed or symbol-keyed shapes without invoking getters. This is appropriate because tool arguments are data, not behavior.

Error-bearing legacy shapes, interrupt-true or interrupt-nonboolean shapes, wrong field types, missing fields, extra fields, non-finite/negative/nonzero exit codes, and `pwsh` forms fail closed to the existing raw `{value}` result. Installed nested DTO normalization and non-Bash behavior are untouched. The tests named in the source tree exercise both admitted affirmative fixtures and these rejection classes. Thus the compatibility seam is not a general permissive normalizer or a new cross-platform contract; it is a documented, intentionally narrower affirmative admission of legacy installed Bash result shapes.

Relevant documentation agrees: `docs/platforms/dsh.md` distinguishes installed native nested results from the closed legacy affirmative fixture, including absent `interrupted` becoming `false` and unknown/error/interrupt shapes remaining raw; the plan's controlling Revision 22 §31.1 states the same boundary.

### 2. Project-memory lexical plus canonical containment is coherent, preserves raw inputs, and is honestly point-in-time

`python/src/pact_harness/runtime/project_memory.py` adds `_confined_baseline_path(baseline_path: Path, state_root: str | Path) -> Path` (around lines 238–283). The resolver uses it only after the existing state-root/pinned-state checks. The boundary has two ordered gates:

1. **Lexical containment:** normalize both the raw baseline spelling and raw state-root spelling; require the normalized baseline to be relative to the normalized root, reject empty relative components / equality with the root, and raise the typed resolver mismatch error on escape. This keeps raw RPC spellings meaningful and prevents an alias-spelled baseline from silently being reinterpreted as another spelling.
2. **Canonical containment:** resolve both root and baseline without requiring a leaf to exist; catch `OSError`, `RuntimeError`, and `ValueError` from canonicalization as typed resolver mismatch; then require the canonical baseline to be a strict descendant of the canonical root and return that canonical baseline path. This catches symlink alias parents escaping elsewhere, symlinked baseline leaves pointing outside, and symlink-loop/canonicalization failures without creating the baseline or probing by opening it.

The state-root canonicalization in the outer resolver similarly converts those failure classes to a typed mismatch. The returned RPC preserves the raw request `stateRoot` echo, the raw pinned `sessionDir`, and the pinned target spelling, while exposing the canonical `baselinePath`. That is a coherent contract: the consumer does not trust client-supplied baseline claims, but uses the canonical path it receives from this resolver boundary and then re-derives/validates it in the project-memory guard.

The unchanged JavaScript integration supports that reading. The worker request carries the raw stateRoot/projectDir/sessionId; the adapter validates the response shape and absolute canonical project/baseline fields; `ensureSafeTarget` receives the RPC baseline claim only as an assertion, independently derives the canonical baseline from canonical state root plus pinned slug, and returns the canonical baseline actually used for subsequent reads/writes. The guard's canonical-parent alias logic and foreign-owner discovery already account for canonical sessions directories and allowlisted slug/session mapping. No R19 delta in `adapters/dsh/index.js` or `adapters/dsh/lib/project-memory-guard.js` widens these consumers.

The stated limits are honest and important: this is path containment at a point in time, not an `openat2`-style race-free confinement, not a guarantee that a missing baseline exists, and not a guarantee against a concurrent filesystem actor swapping an ancestor after validation. `project_memory.py` top docstring and resolver docstring, `docs/platforms/dsh.md`, and plan §31.2 disclose the dual check, raw echo/canonical baseline split, typed failure, no creation/no host writes, and point-in-time/non-TOCTOU-free boundary. The change is a hardening and clearer contract, not an overclaim of sandbox-grade security.

### 3. Earlier accepted worker/observer/turn-stop architecture is unaffected by R19

No R19 product edits land in worker dispatch, observer, project-memory guard, or turn-stop code. The adapter's existing canonical-baseline consumption remains consistent with the resolver change described above. The delta does not alter the JS/Python worker envelope versions, directive handling, ownership/state confinement, or accepted turn-stop/observer semantics. Matrices retain their prior row identities, modes, parity classes, promotions, and witness counts; only the specifically described documentation/evidence-binding text changes.

### 4. Matrices and controlling docs state the correct static-versus-final proof distinction; no verdict is promoted

I compared the parsed matrices at parent `5dbdd85e` and frozen `dff930cd`. The `gate-matrix` row set and promotion fields are unchanged. Static eligibility for `merge_guard_pre` (`F-TR-01`) remains an enforce/proven row with `eligible: true` and no blockers, as before. R19 changes its rationale to make proof explicitly conditional on final official Round-19 emissions audited against this exact frozen source: schemaVersion 2 runtime receipt for the full arm matrix, all emitted predicates and comparison result matching, and the pinned arm expectations matched. Generic evidence-audit structure checks do not read readiness/eligibility, and static gates do not dynamically rewrite promotion; stale, missing, unaudited or mismatching evidence supplies no proof and cannot justify eligibility.

The other rows are not promoted. In particular `worktree_guard`, `validate_handoff`, and the D7 acceptance/stall launcher remain shadow/blocked and ineligible in the static matrix; a future or measured match of D7 predicate calls or its larger predicate set does not override its recorded shadow/blocked status, and the external-limit item is not rewritten as a passing parity verdict. `claim-matrix` changes only honest-limit text for the tool-veto boundary and round pins for turn-block/stop rows; capability verdicts are not upgraded. The gate count is documented as 68 owned runtime/state receipts plus 7 boundary receipts (75 total), with only final emitted artifacts establishing the measured comparison counts; the plan explicitly attributes any single bounded divergence to its existing item rather than erasing it.

`docs/plans/dsh-behavioral-parity-remediation.md` is Revision 22. Its §30 preserves the former Revision-21 Round-18 text as explicitly historical/superseded; §31 is the current controlling contract for the two product corrections. The historical text is therefore not current drift. Sections §31.1–§31.6 agree with the actual `tools.js` and `project_memory.py` code and with the platform documentation/README on: installed behavior unchanged and no host patch; native DTO precedence and closed legacy shape; dual path containment and honest non-race-free limits; preserved observer limits; conditional static eligibility for F-TR-01; excluded sidecar as a derived snapshot requiring separate final freeze/audit authorization rather than source truth/oracle/evidence; and dated owner observations not being official evidence. `docs/platforms/dsh.md` and `README.md` R19 paragraphs are consistent with those limits and do not claim a new gate verdict or a completed final phase out of order.

## Verification performed

- Inspected the complete tracked R19 diff and actual product/doc/matrix files; independently recomputed the canonical HEAD fingerprint and file count with the repository's own canonical snapshot procedure; confirmed tracked tree clean.
- Compared parsed gate/claim matrices between parent and frozen HEAD to isolate semantic changes from formatting.
- Traced resolver → RPC → adapter validation → guard assertion/independent derivation → canonical baseline use through the actual source; traced native/legacy Bash normalization through all branches and its JSDoc/tests/docs.
- Ran targeted JavaScript tests in private scratch TMPDIR: `node --test test/tool_normalization.test.js test/project_memory_guard.test.js` from the worktree's `adapters/dsh`: **91 passed, 0 failed, 0 skipped**.
- Ran standalone `python/tests/test_project_memory_resolver.py` against worktree sources with private scratch TMPDIR, `PYTHONDONTWRITEBYTECODE=1`, `-B`, and cache disabled: **17 passed, 0 failed** (one third-party pytest-asyncio deprecation warning only).
- Ran the broader five-file Python docs/claim/gate/resolver set twice: each run **132 passed, 2 failed**. Both failures are in `test_claim_matrix.py` (stale-receipt and sidecar-binding tests) and arise only because the live excluded official receipt had already been rebound to the current frozen fingerprint while the excluded claims sidecar still held the prior binding during concurrent Phase-B finalization. The tests' stale-snapshot branch expects the receipt to differ from live source in that interim state. This is not a tracked source defect and is excluded from findings, consistent with the lead's explicit instruction not to treat expected stale/pending excluded artifacts as source defects. The docs-only assertions preceding that branch, the resolver tests, and all other tests in the set passed.
- Executed an independent stdin JS probe against exported `normalizeToolResult`: **52 checks passed, zero getter/trap invocations**. It admitted plain/frozen/null-prototype affirmative fixtures for native `bash` only (including `-0` and optional `interrupted:false`) and verified fresh output; rejected interrupt/error/signal/timeout/unknown/extra-kind/wrong-type/missing-field/negative-or-nonfinite-exit-code fixtures and own `__proto__` data; rejected all legacy forms for `pwsh`/terminal/unknown native names; accepted unchanged installed nested DTOs for `bash` and `pwsh`; left DTOs with error fields raw; and refused inherited, non-enumerable, symbol-keyed, accessor, class-instance, boxed-string, proxy-trap fixtures without invoking behavior. Non-Bash canonical tools remained raw.
- Executed an independent Python probe of `_confined_baseline_path` in private temporary directories: **11 checks passed**. Confirmed canonical output for physical and alias-spelled roots, lexical normalization inside root, raw alias-vs-physical spelling mismatch rejection, `..` escape rejection, root equality rejection, no baseline creation, symlinked slug-parent escape rejection, symlinked baseline-leaf escape rejection with outside victim unchanged, and canonical typed rejection including symlink-loop canonicalization. Read the existing tests that also exercise typed failure for injected `OSError`/`RuntimeError`/`ValueError` from canonicalization.

## Non-defect notes and limits

These are explicitly **not** P0–P3 findings and do not block acceptance:

1. The internal `_confined_baseline_path` helper wraps either canonical-root or canonical-baseline resolve exceptions with a message mentioning the pinned baseline path. In the real resolver the state root has already been canonicalized by the outer state-root check with its own more precise message; the helper's combined wording is only an internal edge diagnostic, and the typed error class/code is stable. Editorial polish at most, not a contract defect.
2. Legacy Bash fallback accepts finite numeric `-0` as zero and treats an absent optional `interrupted` field as normalized `false`. Both are intentional, disclosed boundary choices for the closed affirmative fixture; they do not admit error/interrupt shapes or non-Bash tools.
3. The resolver boundary is explicitly point-in-time and not a substitute for holding directory descriptors across concurrent hostile mutation. Its tests and docs do not claim otherwise; no stronger guarantee should be attributed to it.
4. This review did not rewrite or bless official runtime/boundary receipts, closure reports, or the excluded sidecar. Their final consistency and the lead's final aggregate/audit remain the responsible finalization gate; the two transient excluded-artifact test failures above are reported transparently rather than silently omitted.

## Handoff summary

No source changes were requested or made by this reviewer. The frozen tracked Round-19 source is architecturally coherent and contract-consistent in this lane: **CLEAN / READY**. Only this excluded reviewer report was written.
