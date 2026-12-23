# Round-17 architecture and contract peer review

| Field | Value |
| --- | --- |
| Reviewer | `r17-architect-reviewer` |
| Review kind | Read-only architecture and contract coherence peer review |
| Frozen final HEAD | `edf252ba771f74b5df9b145a6425d66821ce175d` |
| Parent reviewed snapshot | `a332d471b72632b86fb6194ff570dbe1eaff770f` |
| Frozen canonical fingerprint | `6aded3435b3a7a919a82d7d7fc04961e4a7b7df9d664eaa7df958b8dab5619ba` / 345 files |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Final commit subject | `fix: harden turn-stop origin and receipt delivery reporting` |
| Final commit authored time | 2026-12-18T08:17:37-05:00 |
| Target status | Tracked tree clean; only the excluded review directory and excluded closure reports are untracked |
| Reviewer writes | This excluded review file only; no tracked, evidence, aggregate, sidecar, closure or commit changes |

## Verdict

**CLEAN for architecture and contract coherence on the frozen final source. ACCEPT the remediation.**

No confirmed P0, P1 or P2 architecture, contract or implementation defect remains on `edf252ba771f74b5df9b145a6425d66821ce175d`. Both previously reported defects are resolved on this source: the shared raw `turn_stop.gate` admission contract now agrees between JavaScript and Python, and the plan's enforced turn-stopping log no longer claims a `shadowed:false` field that the code does not emit.

Two **non-blocking P3 documentation findings** remain (below). They do not change runtime behavior or the parity verdict, but a literal zero-known-defect claim needs either their correction or explicit editorial-debt acceptance. This report is an architecture/contract sign-off, **not** certification of official evidence, closure arithmetic or final aggregate hashes; that evidence was still being emitted and audited when this review ran.

## Scope and method

- Confirmed `git rev-parse HEAD` is the frozen final SHA and that no tracked or staged changes exist. Reviewed the final diff from `a332d471...` to `edf252ba...`: 16 files, 1801 insertions and 450 deletions.
- Read the final adapter and contract code, the relevant tests, plan Revision 20 (especially the controlling section 29, lines 1035-1053), platform documentation, and README status text. Treated the frozen tracked source and declared contract as the oracle. Excluded review artifacts and work-in-progress official evidence were not treated as product source.
- Ran targeted Node and Python contract, policy, evidence-reporting, matrix and docs tests against the final worktree with private scratch directories and bytecode/cache writes disabled. Did not edit any test or product file.
- Official Round-17c/d evidence emission was concurrent with this review. No intermediate or final official hash observed in excluded artifacts is reproduced or endorsed here. The three docs-test failures below are reported exactly as observed.

## Open confirmed findings

### R17-ARCH-FINAL-01 (P3): observer retry and unit wording is inverted or imprecise

**Locations:**
- `docs/plans/dsh-behavioral-parity-remediation.md:1043`: `Cleanup-failure serialization retries only while delivery remains confirmed and untouched.`
- `docs/platforms/dsh.md:686-690`: `Cleanup-failure serialization retries only while delivery is confirmed; any touched partial or ambiguous write sets unrecoverable and suppresses further cleanup append`.

**Reproduction (static, final source):** read `tools/parity_evidence/receipts.py` `_RunnerDeliveryObserver`, `_emit_cleanup_runner_payload`, and `_main_exit_code`. Serialization is attempted in memory **before** attaching the observer; it cannot be retrying while delivery is already confirmed. There are eight ordinary serialization attempts and eight cleanup attempts before any stream write. After attachment, retries occur only while the observer reports the stream untouched (zero bytes forwarded, no ambiguity); a confirmed complete write plus clean flush succeeds and stops, while any touched/ambiguous outcome makes delivery unrecoverable rather than retrying. Thus the code is appropriately fail-closed, but the stated precondition is the reverse of the implemented lifecycle and could mislead a maintainer about the safety invariant.

The same plan paragraph describes strict integer counts as covering `expected bytes`, while the helper counts Python `str` characters (`len(text)`, `forwarded += written`). The active JSON serialization uses ASCII escapes (`ensure_ascii` is not disabled), so for the actual observer payload character count and UTF-8 byte count coincide; I found no runtime divergence for emitted payloads. Prefer calling these serialized characters or explicitly stating the ASCII-payload equivalence when editing the paragraph.

**Impact:** Documentation accuracy only; no observed product or reporting regression. The fail-closed implementation and its tests are stronger than the sentence. **Fix:** say serialization retries occur before delivery, and write attempts retry only while the stream is confirmed untouched/unconfirmed-zero-forward; a confirmed stream is never retried.

### R17-ARCH-FINAL-02 (P3): superseded gate paragraph remains duplicated in platform documentation

**Location:** `docs/platforms/dsh.md:464-483`, immediately following the current Round-17c/d gate contract at lines 452-463.

**Reproduction:** read the two contiguous passages. The older explanation beginning `The adapter's turnStopOf returns only` repeats the return shape, attribution source, decoder hook stamping, fallback-fold behavior, v1 immutability and cross-version rejection already stated in modern terms in the first passage. Its wording also differs stylistically (older backtick/handshake prose). I compared its claims with the current source and do not find a substantive contradiction: the facts it states remain accurate. The defect is duplicated, superseded documentation with two divergent descriptions of one contract.

**Impact:** Maintenance and claim-drift risk: a future correction to one paragraph can leave the duplicate stale. **Fix:** delete the obsolete duplicate at lines 464-483 and retain one canonical explanation in the Round-17c/d section (and, if desired, the controlled plan text).

## Previously reported findings: verified disposition

### R17-ARCH-01 (was P2, blocking): JavaScript/Python disagreement on blank raw gates — RESOLVED

On `a332d471...`, `adapters/dsh/lib/decisions.js` used ECMAScript `.trim()` while `python/src/pact_harness/contract/directives.py` used Unicode `.strip()`. A raw U+0085 or U+001C gate was accepted by JavaScript and rejected by Python; U+FEFF had the opposite result. JavaScript also accepted raw NUL/control gates, selected raw `enforce` policy, then rendered the diagnostic attribution gate as `""` via C0/C1 sanitization. The claims of mirrored strict admission were therefore false at that snapshot.

On frozen final `edf252ba...`:
- `adapters/dsh/lib/decisions.js:229-250` exports a frozen 30-code-point whitespace set and `isBlankTurnStopGate`; validation at approximately lines 430-448 uses that predicate before retaining the raw gate and enforcing the 200-code-point bound.
- `python/src/pact_harness/contract/directives.py:113-131` defines the same set and `isBlankTurnStopGate`; `Directive.turn_stop` uses it in place of `.strip()`.
- The union is U+0009-000D, U+001C-0020, U+0085, U+00A0, U+1680, U+2000-200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. Every code point must be blank to reject; at least one nonblank code point admits within the length bound. U+200B remains nonblank.
- Raw nonblank values still drive policy. Rendering separately strips controls and bounds fields, but both the plan and platform docs now disclose that rendered attribution is not a claim of visual/raw byte exactness; provenance remains the raw validated value. No new misattribution was found.

Direct final-head probes, using the same eight raw gate values in both runtimes:

| Raw gate code point(s) | JavaScript `validateEnvelope` | Python `Directive.turn_stop` | JavaScript attribution rendering after admission |
| --- | --- | --- | --- |
| U+0085, U+001C, U+FEFF, U+0020 | reject | reject (`ContractError`, blank gate) | unavailable |
| U+0000, U+0001 | accept | accept, raw preserved | empty after control sanitization |
| U+200B | accept | accept, raw preserved | U+200B preserved |
| ASCII `starter` | accept | accept, raw preserved | `starter` |

The existing `r17c` shared-set and cross-language-vector tests passed in the final targeted runs. The prior blocking finding is closed.

### R17-ARCH-02 (was P3): plan claimed `shadowed:false` on enforced turn-stopping logs — RESOLVED

The earlier plan text at lines 159 and 1027 said the enforced origin at `agent/turn-stopping` logs `shadowed:false hostAlreadyStopping:true`; `a332d471` code logged no `shadowed` key on that branch. Final `adapters/dsh/index.js:3079-3103` still omits the key entirely for enforced turn-stopping, which is truthful for a non-shadow diagnostic; pre-execute logs retain explicit `shadowed:false` where applicable. Revision 20 at `docs/plans/dsh-behavioral-parity-remediation.md:1041` now accurately says the turn-stopping enforce origin logs with `hostAlreadyStopping:true` and omits `shadowed`, and explicitly says it never reports `shadowed:false`. The platform doc and final `turn_stopping` tests agree. The stale plan assertion is gone.

## Final contract and architecture assessment

- **Origin policy and block policy are separate and truthful.** `adapters/dsh/index.js` takes turn-stopping origin mode from the validated stop's own raw gate; an enforced stop logs only owned, bounded stop attribution/reason with `hostAlreadyStopping:true`, omits `shadowed`, and suppresses steering. Shadow logs `shadowed:true`, then continues. Off is silent and null logs unattributed without authority. A block's hook/gate/reason is never substituted into the origin diagnostic. No graceful host turn-end capability is claimed.
- **Enforced-first selection is applied at each affected boundary.** Pre-execute already honored the strongest enforced decision; final post-execute (`index.js:2705-2718`) and pre-step (`:2746-2753`) now find and honor a later enforced block/deny even when an earlier shadow/off directive exists. At turn-stopping (`:3105-3138`), the first visible enforced block is chosen regardless of earlier shadow/off blocks and steers with its own bounded gate/reason; an earlier shadow origin's log does not suppress that steering. Shadow-only fallback remains diagnostic, not enforcement promotion. Retained behavior and new `r17c` tests match the plan.
- **Wire compatibility stays fail-closed.** `gate` is an optional additive only on v2 `turn_stop`; absent/null is schema-valid legacy with no authority. Strict malformed/non-string/overlong/blank-present gates reject the envelope. v1 bytes and strict-reader rejection of the additive field on older versions are unchanged. `turnStopOf` returns only `{continue:false, stopReason, gate}` with gate string-or-null; only the stop directive's own typed field contributes.
- **Receipt reporting observer is fail-closed and preserves proof semantics.** Final `tools/parity_evidence/receipts.py` checks strict integer complete writes and clean flush, tracks partial/ambiguous outcomes, suppresses cleanup append once touched, permits one checked direct failsafe only on confirmed untouched zero-forward failure, maps delivery failure to exit 86, and mirrors the logic in the embedded probe runner. Embedded/module AST parity passed its targeted checks. A verified ownership drain can intentionally report verified proof even when the leader return code is unavailable; `docs/platforms/dsh.md` documents this accurately, so I do not count it as a defect.
- **Retained task-id and state-path contracts show no regression.** Canonical task ids/dependencies remain trimmed ASCII bounded identifiers with invalid references dropped rather than coerced; all public path operations normalize. The bounded compact atomic temporary name is used only when the ordinary temporary leaf would exceed the filesystem bound, draws the same-dir unpredictable name from 128 random bits, preserves O_EXCL/O_NOFOLLOW/mode/fsync/rename checks, and fails closed on collision or unsafe existing entry. Explicit legacy suffix behavior is unchanged. These were already accepted on the predecessor and no contradictory final change was found.
- **Documentation, matrices and evidence eligibility are substantially truthful.** Revision 20 section 29 is the controlling contract and correctly supersedes the initial Round-17 generation. D7 records 209 emitted predicates; F05 records 18 emitted predicates (16 formerly emitted plus two attribution controls) while preserving historical 16 in the superseded snapshot. F-TR-01's static `eligible:true` is justified only by the final official runtime receipt emitted and audited on the exact frozen tree; the matrix is human-maintained governance input, not something the generic evidence audit reads or promotes. D7, D8 and worktree_guard remain shadow/ineligible; EXT-F05 remains external guidance-only P4 without verdict upgrade. Old timing/count observations are explicitly dated historical facts, not current proof. No installed DSH host patch or unsupported graceful-end claim was found.

The two open P3 findings are confined to documentation wording/redundancy; they do not alter these conclusions.

## Tests actually executed on frozen final source

All Python runs used `PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`, `PYTHONPATH=${WT}/python/src:${WT}/tools`, and a private `TMPDIR`; Node used a private `TMPDIR`.

| Target | Result |
| --- | --- |
| Node `turn_stop`, `turn_stopping`, `tasks`, `state_confinement`, `worker` | exit 0; **94 passed, 0 failed**; 10.635 s |
| Python contract `test_turn_stop_contract.py`, decoder and engine | exit 0; **46 passed**, 1 warning; 0.26 s |
| Python reporting/observer selected tests in `test_parity_evidence.py` (13 selection terms covering writer/ordinary/cleanup partial, false-success, exhausted retry, ambiguous stream, raw interruption, failsafe and formatter paths) | exit 0; **33 passed, 127 deselected**, 1 warning; 1.28 s |
| Python `test_claim_matrix.py`, `test_gate_matrix.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py` | exit 1; **114 passed, 3 failed**, 1 warning; 5.53 s |
| Direct Node/Python eight-value raw-gate probes described above | admission decisions match in both runtimes |

The three docs-suite failures are official-evidence freshness/binding failures during concurrent re-emission, **not** product or gate-policy regressions:

1. `test_claim_matrix.py::test_claim_corrections_sidecar_binds_frozen_truth_and_final_receipts`, line 1222: the excluded sidecar's `codeBinding` still identified the old `a332d471...` / `8e339...` truth, so `final_bound` was false, while a concurrently written official manifest already carried the live `6aded.../345` baseline; the non-final negative assertion `manifest_pin != current` consequently failed with both equal to `(6aded..., 345)`. The preceding live runtime predicate check (801 predicates) passed. This is an in-progress excluded-artifact mismatch, not a stable final evidence tuple.
2. `test_gate_matrix.py::test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt`, line 823: expected live baseline `6aded...`, observed official receipt/manifest baseline still `8e339...` (superseded predecessor).
3. `test_gate_matrix.py::test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts`, line 956: same stale `8e339...` official baseline against live `6aded...`.

The previously stale hard-coded gate-test assertions at lines 942/947 are corrected on final HEAD: the fresh F05 wording is lowercase as emitted and the current emitted predicate count is 18. They were not among the failures. These docs-suite results must not be summarized as a full pass. Final official evidence must finish emission and independent audit before those binding assertions can be rerun meaningfully; this review neither fabricates nor pins the pending final aggregate/manifest/audit hashes.

## Limits

- This is an independent read-only peer review of architecture/contract coherence and targeted executable evidence, not a rerun of the complete Node/Python suites, not the official evidence generator and not the independent closure verifier.
- Official final evidence emission/audit was pending during the review; excluded receipts, aggregate hashes and closure dispositions are outside this reviewer's write authority and are not certified here.
- Findings above are reproduced from frozen source inspection and direct commands/targeted tests. No tracked or application files were changed to obtain them.
