# Architecture and contract-coherence review — rev-architect (Phase 2)

**Reviewed snapshot:** branch `fix/dsh-parity-remediation-2026-12-16`, HEAD `d5ae1625196406b6b6e0369b15019ad5dfe30a95`, merge-base with `origin/main` `1719b9cd`. Review date 2026-12-17 (UTC).

**Verdict:** **Architecture/contract coherence passes; no blocking or suggestion-level defect found.** Two non-blocking nitpicks remain in low-traffic metadata/validation edges; neither reopens a parity finding, alters ownership bytes, nor justifies reopening F-01..F-10. Closure JSON passes the strict read-only verifier; closure Markdown is consistent with the implementation and evidence I examined. This is an independent code/evidence review in my lane, not a substitute for the lead's full-suite run or the other Phase 2 reviewers.

## 1. Scope and method

Read the accepted remediation plan Rev2, the Phase 2 task brief, code/test diffs at the final snapshot, pinned baseline helper for comparison, the final closure JSON, and the closure Markdown once it was authored. Focus: adapter parity under vendor immutability; Envelope v2 / `turn_stop` strictness and skew; F-08 project-memory merge/lock/baseline architecture; task/team confinement; evidence verifier honesty and external-limit separation; documentation truth. Runtime security details (lock attacks, permissions, TOCTOU) remain rev-security's lane; independent runtime re-execution remains rev-verifier/rev-tester's lane.

Only this report was written under the worktree. Test runs used ephemeral isolated roots under `/tmp` with `HOME`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`, `DSH_HOME`, `TMPDIR`, `PACT_TEST_ROOT` redirected and `PYTHONDONTWRITEBYTECODE=1`. No tracked source, frozen evidence, or new-namespace evidence was modified. `git status --short` after the review showed only the pre-existing untracked closure/review namespace.

## 2. Commands and observed results

### 2.1 Targeted Node rerun (independent)

From `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/adapters/dsh`, with the hermetic scratch root:

```sh
node --test test/turn_stop.test.js test/turn_stopping.test.js test/worker.test.js \
  test/worker_private_state.test.js test/project_memory_guard.test.js \
  test/project_memory_integration.test.js test/team_confinement.test.js \
  test/state_confinement.test.js test/forge_readiness.test.js \
  test/tool_normalization.test.js test/pre_advisories.test.js
```

Result: **exit 0; 113 tests passed, 113 pass, 0 failed, 0 skipped; duration 16215.904 ms**. Scratch log under `/tmp/rev-arch-node-V0bGnc`.

### 2.2 Targeted Python rerun (independent)

A first invocation from an unadjusted environment failed collection because the machine's stale editable install resolved `pact_harness` to the main checkout rather than the worktree. Re-running against the worktree source fixed collection; this is a local environment shadowing condition, not a product defect.

From `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python`, with the hermetic scratch root and `PYTHONPATH="/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src:/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16"`:

```sh
python3 -m pytest -q -p no:cacheprovider tests/test_turn_stop_contract.py \
  tests/test_worker_capability.py tests/test_project_memory_resolver.py \
  tests/test_worker_identity_private.py tests/test_worker_private_state.py \
  tests/test_warm.py tests/test_contract_directives.py tests/test_dsh_legacy_frame.py \
  tests/test_tool_catalog.py
```

Result: **exit 0; 169 passed, 1 warning, 10.20 s**. The warning is third-party `pytest_asyncio`/`anyio` deprecation noise, not a product failure. Scratch under `/tmp/rev-arch-py-M7z3CW`.

### 2.3 Strict closure verification (independent, read-only)

```sh
cd /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16
python3 -B -m tools.parity_evidence.cli verify-closure \
  --evidence /Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/docs/review/dsh-parity-remediation-2026-12-17/evidence \
  --report docs/review/dsh-behavioral-parity-remediation-closure.json
```

Result: **exit 0**; `pass:true`, `ok:true`, `errors:[]`, `readOnly:true`; `closure_rows_checked:41/41`, `closure_open_items:0`, `action_checks_passed:true`; status counts **32 closed_fixed / 4 closed_verified_not_a_defect / 5 closed_documented_external_limit**; `frozenMismatches:[]`.

Evidence grounding reported by the same run:

- `evidenceAudit`: `pass:true`, `savedMatchesFresh:true`, 75 receipts audited and matched, `receiptsAuditedSha256 = report.evidenceAuditSha256 = e67bd2affa9f5e2c75701faa3ed6c487e59dbee7e586f4d98f8a5df0b6840ef6`.
- `finalCode`: `headAccepted:true`, `manifestBaselineMatchesFinalSource:true`, 70 receipts bound to final source, `staleReceipts:[]`, source tree `c6ae719622960259c5c5f82140467cf7a47560eeb308eaad373894e552b9db7a`, 337 files.
- Archive: 21 objects and 75 reference checks verified; frozen raw artifacts 282/282 verified (3,362,876 bytes), 63 receipt files, 3 pinned artifacts OK.
- JSON SHA-256 rechecked as `7d644fb26852890f119c8c5371d6334f1e124d14f3300e81fc762b1be8970829`, matching the Markdown header and report size 100,376 bytes. The strict check first ran before the Markdown existed; it passed on the authored JSON, and the later Markdown authored at 09:23 UTC did not alter that JSON.

The verifier is honest about its limits: it checks assertions, schema, hashes, bindings and frozen pins, not product semantics, and does not itself rerun tests. Its output explicitly discloses 70 directly fingerprint-bound receipts and 7 additive boundary/probe receipts without a per-receipt final-source digest. I treated it as evidence-integrity ground truth only, not proof that the narrative is true; the code reads and reruns above are the basis for the architecture verdict.

## 3. Architecture and contract coherence confirmed

- **No blocking finding — F-01/A08,A10,A15 lifecycle and normalization.** Failure mapping is typed fail-closed (`tool.error {message,is_interrupt}`, unknown interrupt treated conservatively) while success normalization is narrowly shape-gated. Forge-readiness recording is awaited behind a bounded typed result; the race timer is unrefed and cleared on every completion path, late mounts and provider failures cannot leak an unawaited rejection or fabricate readiness. The merge-guard retirement evidence is consistent with docs D2. Coherent; nothing found beyond the lane evidence already listed in the closure register.
- **No blocking finding — F-05/A01–A04,A11,A14 Envelope v2 and capability skew.** v1 serialization/acceptance stays strict; only validated typed `turn_stop` selects v2; duplicate or unknown fields are rejected; `turnStopOf` exposes only typed `{continue:false, stopReason}`; missing/skewed worker capability fails explicitly instead of silently downgrading. Host denial remains the strict PreToolDecision shape with bounded guidance and structured warning; the host's inability to end a turn gracefully is honestly separated as EXT-F05, not claimed fixed. Only the bound-unit edge in N1 below.
- **No blocking finding — F-04/A13 turn-stopping.** Optional jobs resolution through caught `ctx.get('jobs')` with a caught plain-object fallback matches the accepted plan; the earlier suspicion that the fallback itself violated Cordis semantics did not hold and is not a finding. Missing/throwing/invalid/hanging services surface `JOBS_SERVICE_UNAVAILABLE`; only active caller-owned jobs map to background tasks; enforce steers at most once and shadow never steers. Live plugin-context reachability and live LLM steering are expressly unobserved in EXT-F04. The architecture does not overclaim that host observation.
- **No blocking finding — F-08/A16–A18 project-memory guard.** Pinned resolver and baseline helper are imported rather than guessed; guard reads/merges under an exclusive lock; live/unknown foreign ownership is conservative; the foreign managed region is spliced byte-exact (`current.before + foreignExact + current.after`) over the latest document so host bytes outside it survive; hash uses Python-compatible UTF-8 surrogatepass including lone surrogates; baseline readback, atomic write and typed `RESTORE_FAILED` diagnostics are genuine. Resolver/lock/unsafe failures skip the mutating upstream hook visibly. Only baseline metadata precision is qualified in N2 below; ownership preservation itself is sound.
- **No blocking finding — F-09/F-10 and adjacent state hardening.** Task state uses shared confined path primitives with no-follow owned-regular checks; team identifiers are allowlisted and confined; worker socket parent/socket/identity files are private. The adjacent hardening is labeled adjacent, not inflated into a pre-existing parity defect. Security depth is deferred to rev-security, but I found no architectural bypass in the reviewed changes.
- **No blocking finding — F-06/F-07 normalization/catalog.** Raw `ralph`/`workflow` keep their own identity and native gating; aliases are explicit catalog facts and are checked by production conformance code against the runtime table, not by a test-only assertion. `apply_patch` tracking is fail-closed on multiple/move/delete/missing targets and never selects a partial path; single-path pinned hook limitation is disclosed as EXT-F07. Coherent.
- **No contradictory claim found in documentation truth reviewed.** ABI, latency-history labeling, unsupported SubagentStop product-scope disclosure, dated catalog snapshots, corrected merge_guard/dispatch/handoff claims and the closure narrative do not assert a host capability or release status contradicted by the code/evidence read. The closure Markdown's external limits and additive-receipt disclosure match the verifier output. Its Phase 4 lead sign-off fields are explicitly pending governance, not product defects.

## 4. Severity-ranked findings

### Blocking (P0/P1): none found
### Suggestion (P2): none found
### Nitpicks (P3, non-blocking)

**N1 — `turn_stop.stop_reason` bound counts UTF-16 code units in JS but Unicode code points in Python.**

- Locations: `adapters/dsh/lib/decisions.js:228,300-308` (`.length > TURN_STOP_REASON_MAX_CHARS`), mirrored constant `python/src/pact_harness/contract/directives.py:89,177-186` (`len(self.stop_reason) > 2000`).
- Concrete scenario: a hook supplies a top-level `stopReason` made of 1001 astral characters (for example 🔥 repeated). Python's decoder/contract counts 1001 code points and emits a v2 `turn_stop`; the JS validator counts 2002 UTF-16 units and rejects the entire envelope as an invalid protocol response. I reproduced the divergence directly: Python `Directive.turn_stop('🔥'*1001)` was accepted with code points 1001 / UTF-16 units 2002; JS `validateEnvelope` returned `{"ok":false,"reason":"directives[0].stop_reason must be a non-empty string of at most 2000 characters"}`; 1000 emoji passed JS.
- Impact/why nitpick: only astral-heavy reasons in the 1001–2000 code-point band differ; ordinary hook text agrees. Rejection is explicit/fail-closed rather than silent acceptance, and server-side bounds still prevent unbounded input. No security or data-integrity impact. Suggested follow-up outside this closure: count code points consistently (for example iterator length) and make `boundAdvisoryText` truncation code-point-safe, with an astral boundary test. This does not reopen the F-05 contract/fold/negotiation closure.

**N2 — F-08 baseline `count`/`state` is best-effort heuristic metadata and can stay stale while `hash` is correct; closure prose should not be read as exact pinned pin-count parity.**

- Locations: `adapters/dsh/lib/project-memory-guard.js:780-810` (`bestEffortPinState`), `:817-830` (`computeBaseline`), `:871-878` (`mergeOwnership` prior merge); caller `adapters/dsh/index.js:1270,1300-1312` captures `priorBaseline` before the upstream ask and `afterBaseline` afterwards.
- Concrete scenario reproduced with the exported helper on a realistic managed block containing `<!-- PACT_MEMORY_PINNED_START -->`, heading `## Pinned Context`, two bullet pins and `PACT_MEMORY_PINNED_END`: `computeBaseline(..., prior:null)` returned `{state:'found', count:2}`, whereas the same final document with `prior:{state:'found',count:7}` returned `{state:'found', count:7}`; both produced the identical final-document hash `af9477888600…`. Why: line 798 returns the prior count unchanged whenever the heading is present, and `mergeOwnership` spreads the pre-ask snapshot over the post-ask baseline. The heuristic also estimates pins by counting prose list rows and never emits the pinned helper's `no_markers` state (the pinned `_pin_state` derives exact state/count from parsed pins).
- Impact/why nitpick: the ownership-critical properties are unaffected — foreign block bytes are exact, host bytes outside survive, digest/base/path are recomputed for the final document, and guard readback accepts the baseline by shape. Only baseline bookkeeping can misreport pin state/count on the rare preserve path (missing/unusable or changed prior baseline), potentially skewing downstream pinned drift advisories. Closure statements such as "keeps baseline digest/count coherent" / A18 "coherent baseline" are accurate for digest and schema but overbroad if read as exact pin-count fidelity to pinned `_pin_state`. Suggested follow-up outside this closure: share the pinned pin-count routine (or label these fields best-effort in the A18/closure wording) and add a stale-prior-count test. Does not reopen F-08's ownership-clobber fix.

## 5. Final assessment

The remediation is architecturally coherent with the accepted plan: the adapter owns derivation, guarded delivery, confinement and evidence integrity; host/pinned boundary limits are isolated as explicit external limits instead of fabricated behavior; vendor/frozen artifacts remain untouched; and the closure machine report passes strict independent binding verification with full disclosure of its narrower evidence scope. N1 and N2 are low-probability edge precision defects suitable for a follow-up or an explicit limitation note; neither is a blocker for lead acceptance of the remediation closure.
