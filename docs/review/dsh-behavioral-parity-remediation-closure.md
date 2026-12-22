# DSH Behavioral Parity Remediation — Round-37 Closure Report (Lead-Reviewed Signed Attestation)

**Status:** LEAD-REVIEWED SIGNED CLOSURE ATTESTATION — authored by remediation-architect, reviewed, corrected and re-signed by the Lead at 2026-12-22T06:34:47Z. Bounded technical closure record; not independent reviewer certification, CI evidence or merge authorization. **Generated (UTC):** 2026-12-22T05:07:53Z<br>
**Kind:** `dsh-parity-remediation-closure-report` · schema version 1 · closure_open_items 0 · closure_rows_total 41

> **Sign-off boundary.** This report was prepared by the remediation-architect teammate under explicit Round-37 authorization, then reviewed and signed by the Lead in the excluded report bytes only. It records the author's read-only inspections and fresh targeted hermetic test observations, plus Lead-observed final-suite facts explicitly attributed in §3.1. It asserts no author full-suite run, no GitHub CI result and no independent reviewer approval embedded here; independent signed-byte review is commissioned separately. The Lead sign-off in §9 is a bounded attestation of this excluded report's evidence binding, not a remediation closure row, merge authorization or claim of universal host parity.

## 1. Executive summary

All **41** closure register rows carry exactly one of the three authorized final statuses. `closure_open_items` is **0**. This is a bounded remediation closure statement, not a certification that every host behavior is equivalent.

| Final status | Rows | Meaning |
| --- | ---: | --- |
| `closed_fixed` | 32 | Product/reporting/tooling/test defect corrected and evidenced. |
| `closed_verified_not_a_defect` | 4 | Audit question reproduced; accounting or test dependency was already sound, so no defect verdict is manufactured. |
| `closed_documented_external_limit` | 5 | Reproducibly proven boundary of the installed host, upstream hook contract, or unrecoverable historical evidence; not claimed as a fixed product behavior. |
| **Total** | **41** | Exactly one status per row; no deferred or residual remediation statuses. |

The ten remediation-plan entries F-01 through F-10 are closed as product fixes. The 15 frozen `DIFFERENT_ACTIONABLE` verdicts map to remediation register rows in §6 without upgrading any frozen verdict. Eight shipped-documentation drift findings D1–D8 and eight truth corrections T-01–T-08 are fixed in tracked documentation/governance. Evidence-tooling/audit findings FCA-SCHEMA-01/AF-02, AF-01, AF-03–AF-06 and VERIFY-B-L8-PROVENANCE-01 are dispositioned; test hazards F1/F2 are fixed. Five external-limit register rows record what the installed DSH host or historical evidence cannot provide and remain truthfully bounded.

### 1.1 Round-37 source and host identity

| Binding | Observed value |
| --- | --- |
| Frozen tracked HEAD | `8c8c95529b369f353846b15f2041b95727793016` |
| Canonical source fingerprint | `1ac3b116623064cb19d3db26331a6529a073e802e42ccc08f249efaff8e04695` / 660 files |
| Plan / run | Plan Revision 40; `final-round37-1ac3b116` |
| Baseline manifest | worktree; sourceTreeDirtyAtRun true; statusEntryCount 154; official evidence excluded from canonical source fingerprint |
| Harness / PACT | pact_harness 0.11.1; PACT framework 4.9.5; vendor commit `edfea499` |
| Installed DSH host | 0.3.0-rc.4; ASAR SHA-256 `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314`, 246,219,346 bytes |
| Pinned hooks manifest | `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57` |
| Error envelope audit SHA-256 | `53c53a3609a16cf638936aa9b49f9e730ecde787bc3611874deeac4c98bb0c7c` |
| Final signed report JSON SHA-256 | `97db823cc14c879fb44ad511791aeba009b47e090658d51f6e8405ac111c6914` / 154,844 bytes; excluded report bytes do not enter the canonical source fingerprint. |

The source tree was intentionally dirty during official evidence generation because the excluded evidence namespace differs from HEAD in the working tree. The strict verifier recomputes the canonical fingerprint while excluding the declared evidence and closure-report paths; this is not a claim that the checkout was clean.

## 2. Scope, authority and method

- **Authored scope:** only excluded root files `docs/review/dsh-behavioral-parity-remediation-closure.json` and `docs/review/dsh-behavioral-parity-remediation-closure.md`. No tracked source, test, vendor, verifier, official evidence aggregate, supplemental sidecar, or frozen-analysis file was edited by this author.
- **Official evidence read-only:** Round-37 evidence under `docs/review/dsh-parity-remediation-2026-12-17/evidence` was inspected as immutable inputs. Corrected receipts were produced under this new remediation namespace; the prior frozen audit namespace was never rewritten.
- **Fresh author observations:** after teachback acceptance, the author ran the seven targeted hermetic groups below from the frozen worktree with scratch `HOME`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`, `DSH_HOME` and `TMPDIR` under `/tmp`, `PYTHONDONTWRITEBYTECODE=1`, and `PYTHONPATH` pointing first to this worktree's `python/src`. Only actually exited-0 results are recorded.
- **Strict verification:** Observed by the author on the unsigned candidate (SHA-256 `d5c6d73f…`): strict read-only verify-closure exited 0 with pass=true, ok=true, readOnly=true, report_schema_pass=true, schema_audit_pass=true, action_checks_passed=true (31/31 actions), closure_rows_passed=41/41, closure_open_items=0; evidenceAudit pass=true, savedMatchesFresh=true, schemaErrors=0, warningCount=0, audited 75 receipts (68 owned + 7 additive), archive archive_verify=true, objectCount=46; frozen_mismatches=0 across 282 raw artifacts, 63 primary receipts and 3 pinned artifacts; receipts_final_code_hashes_match=true; receipts_final_host_matches_actual=true; host_binding_pass=true. The Lead independently re-ran the same strict read-only verifier on the unsigned candidate at 2026-12-22T05:10:30Z (capture `/tmp/pact-lead-r37-unsigned-verify.json`, SHA-256 `df8695b3…`). For provenance, the Lead's verification at 2026-12-22T05:13:53Z of the withdrawn originally signed JSON bytes (capture `/tmp/pact-lead-r37-signed-verify.json`, 17,365 bytes, SHA-256 `2b8be1842416e70a7dfea2da83c5c57a3b2c90af5df741bc7899c4754e1c3e46`), the Lead's verification at 2026-12-22T05:28:20Z of the withdrawn first-corrected re-signed JSON bytes (capture `/tmp/pact-lead-r37-resigned-verify.json`, 17,374 bytes, SHA-256 `b90b4503af961471de7538c30a30f3b994913b3da502d84f3b3d35580c28b1ca`), and the Lead's verification at 2026-12-22T05:36:32Z of the withdrawn second corrected re-signed JSON bytes (capture `/tmp/pact-lead-r37-final2-verify.json`, 17,361 bytes, SHA-256 `500f346825ee8977dca3ab1990b7183b17063864759371ad7320c17e6eb8dee3`) are explicitly historical only and are not verification of the current report. The Lead re-ran the same strict read-only verifier on the finally corrected signed JSON bytes at 2026-12-22T06:34:55Z (capture `/tmp/pact-lead-r37-final3-verify.json`, 17,361 bytes, SHA-256 `3a7b4ac4c39f7e395b84ee4243af810ab7d14f2bc2e72438d72486809610b822`); it exited 0 with reportSha256 equal to the signed JSON SHA-256, all checks above passing, errors [] and no frozen mismatch. The final signed JSON SHA-256 is `97db823cc14c879fb44ad511791aeba009b47e090658d51f6e8405ac111c6914` (154,844 bytes).
- **Nothing inferred from silence:** Lead-observed final-suite observations are explicitly attributed in §3.1 and were not author-run. No GitHub CI result or independent reviewer verdict is asserted by these signed bytes; fresh independent signed-byte reviews are commissioned separately. Earlier excluded R36 report bytes, the withdrawn originally signed R37 excluded bytes (JSON `d266eb093b82853ba9390e14bc1431e17e315901125107ada7b9a31332bf6560`, Markdown `7f3ee02de09863d62e842ed9aaf8e8d9f29f9fb89b47886f2cc79c9a935f9e7a`), the withdrawn first-corrected re-signed R37 excluded bytes (JSON `5a86d26ceffea6bde4a84de8ffb904021ea068d5aa630957258bb01061b6ec43`, 152,375 bytes; Markdown `665445bdd2253eccfed5d87cc626d73d5575273a1ea4d18dd78ef5884335aec1`, 113,445 bytes; retained in local commit history and /tmp backup copies), the withdrawn second corrected re-signed R37 excluded bytes (JSON `f5d2d961adf3b180da7c6ee92d6385ae92b3512d360a311b0f283f6a8166f9a7`, 153,565 bytes; Markdown `7ab6712185f67e67655f3477d2b959613b1f14197067e1044762c5b1a7386e2a`, 116,587 bytes; retained in local commit history and /tmp backup copies), and the unsigned R37 author candidate are historical only and are not current evidence for Round 37.

## 3. Fresh author-run verification (actual Round-37 observations)

| Label | CWD | Exit | Recorded observed tail |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-37 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 11.25s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-37 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 176.67s (0:02:56). |
| `P_STATE` | `.` | 0 | Author fresh Round-37 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 72.17s (0:01:12). |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-37 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 287.05s (0:04:47). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-37 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 97.20s (0:01:37). |
| `P_DOCS` | `.` | 0 | Author fresh Round-37 frozen-tree hermetic P_DOCS pytest group exited 0: 154 passed, 1 warning in 94.69s (0:01:34). |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-37 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 47726.986708; observed wall 48s (2026-12-22T04:51:46Z–04:52:34Z). |

Exact argv for each observed group:

```text
P_CONTRACT: python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

```text
P_RUNTIME: python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

```text
P_STATE: python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

```text
P_CATALOG_EVIDENCE: python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

```text
P_BOUNDARIES: python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

```text
P_DOCS: python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```

```text
NODE: node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

**Interpretation.** These are seven author-selected targeted groups, not the full test inventory. The Node command enumerates every tracked `adapters/dsh/test/*.test.js` file (29 files), with 557 tests executed. The six selected Python file lists are disjoint (26 distinct tracked files); source-module coverage may overlap across groups. Totals are not an additive full-suite claim. A transient earlier grouping attempt is not evidence and is not recorded as an accepted command.

### 3.1 Lead-observed final-suite results (measured by Lead on frozen Round-37 HEAD; not author-run)

Lead state on frozen Round-37 HEAD 8c8c95529b369f353846b15f2041b95727793016, measured independently by the Lead; the author did not run these full suites:

- **Lead Node hermetic full suite:** exited 0; tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0; duration_ms 15640.251458. Log /tmp/pact-lead-r37-final-node.log, 114,663 bytes, SHA-256 `d07bb16f83ba1c24e3086b2aa9307ced8fe6a3beeb53d46f7f9a68b9b25256e2`.
- **Lead Python hermetic full pytest:** exited 0; 1850 passed, 1 skipped, 1 warning in 1010.17s (0:16:50). Log /tmp/pact-lead-r37-final-python.log, 3,414 bytes / 40 lines, SHA-256 `67809024947c2037fbaef8c06b056e2079a4a702c83e2baca6a0debd26d9f8ee`; rc file contains 0. Raw warnings include startup pytest_asyncio PytestDeprecationWarning(s) plus one counted anyio PytestRemovedIn10Warning.

These are **Lead-observed**, not author-run, measurements. The author did not rerun the full suite; the Lead's signature attests the bounded closure record on these final bytes, not an independent review, GitHub CI result, merge approval or author full-suite run. The authorization scope for author measurements remains the targeted hermetic groups above.

## 4. Official Round-37 evidence identity

### 4.1 Aggregate artifacts

| Artifact | SHA-256 | Bytes / lines | Observed result |
| --- | --- | --- | --- |
| `manifest.json` | `509458cadcb7e2798ed15f5717040a58a632079d07c4ebec3f9a217a6c2c55c8` | 241,612 / 7,238 | generated 2026-12-22T04:19:06Z; inventoryUpdated 2026-12-22T04:37:33Z; inventory count 75; digest `7ecb9db6b18302d7d479af9dfc999ef0449c7878b67c16e2d6beb0a949677e4f` |
| `audit.json` | `53c53a3609a16cf638936aa9b49f9e730ecde787bc3611874deeac4c98bb0c7c` | 49,668 / 1,132 | generated 2026-12-22T04:37:33Z; pass/audit_pass true; schema_errors 0; errors []; warnings []; audited 75 = 68 owned + 7 additive; comparison match 74, divergence 1; manifestErrors [] |
| `dispositions.json` | `1819b05008b53e632980eb438b475256c5e55166fae3218a80474b34712fa71b` | 23,765 / 524 | generated 2026-12-22T04:37:43Z; four findings closed_verified_not_a_defect; verdictsChanged false; verdict dependency 0 |
| `provenance/ext-evidence.json` | `b759bbfe6254d3834fea37bf8ee3f5b99c66d1f8d6d8503337c8d49cb692b6d5` | 21,968 / 518 | generated 2026-12-22T04:19:06Z; nine old receipts; affected old rows five; old verdicts upgraded 0; externalEvidenceClosure closed_documented_external_limit |
| `runtime-witnesses/audit.json` | `b1ff0961fd3be5f7babb6269ac327f7826a96a37a6f805096a13e3d8a0b2d967` | 3,370 / 86 | generated 2026-12-22T04:28:50Z; pass true; schema_errors 0; errors []; audited additive 2; comparison match 2; archive 3 objects/2 refs |
| `boundaries/host-contract-report.json` | `cecf0246e299fe919c1c6e499322c85c359b22f9c3d544b31bc4ae2d7c6e621f` | 308,128 / 2,416 | schemaVersion 1; timestampUtc 2026-12-22T04:31:36.157Z; installed rc.4 ASAR identity above |

Recursive official evidence footprint measured read-only by the author: **228 regular files, 17,058,588 bytes, zero symlinks**. The archive audit reports **46 content-addressed objects**, all mode 0444, `hashMatchesName` true, `receiptReferenceCount` 75, `sumBytes` 2,168,768, errors []. Read-only verification of the archive is path-based and is not claimed as a concurrency-safe boundary.

### 4.2 Runtime and boundary receipts

| Receipt | SHA-256 | Bytes / lines | Comparison and scope |
| --- | --- | --- | --- |
| `EV-RUNTIME-F01-ARMS` | `939c00b55dca582e9e573099f86a3357387b66df976f45d3271f02ff1b48e8ef` | 405,622 / 9,492 | schemaVersion 2; comparison.result match; 801/801 predicates true; 27 arms matched pinned-hook expectations; started 04:27:51Z, ended 04:28:12Z |
| `EV-RUNTIME-D7-CALLS` | `73c0abe34b8ed6414393a7ad85bb88b3105ce455163b52c83c7202455af8f650` | 193,719 / 2,559 | schemaVersion 2; match; 209/209 predicates true; calls 1–6: enforce calls 1–2 allow/next, calls 3–4 deny, calls 5–6 deny + attributed v2 guidance; shadow all next/diagnostic intent; no host graceful-end claim; started 04:28:12Z, ended 04:28:14Z |
| `EV-AF01-ORIGINAL` | `02275cafd4a4acbe032ed31ff0fde011209785c0f8f08788736af26536d3896b` | 18,013 / 368 | match; 10/10 predicates; original immutable probe reproduces controlled forge=None AttributeError at scenarios_a.py:313; driver binds runtime interpreter attribute without changing frozen bytes |
| `EV-AF01-RETRY` | `ddf654cddba4e3ad3d181d27ba447d83d82f1fc660ba1bf7206ecb36c04dfd37` | 18,461 / 411 | match; 12/12 predicates; supersedes ORIGINAL; corrected fork emits explicit typed forge_absent/not_applicable, recordOk=false, bounded typed timeout; no original unhandled error |
| `EV-BOUND-F04` | `e4fd87fc03d44fad8bcc6bda020a16c2b36ecf5f55025d027b6c972661510544` | 63,357 / 1,443 | schemaVersion 2; match; 32/32 predicates; optional jobs service absence visible, never fabricated empty success |
| `EV-BOUND-F05` | `6b1742e87b3314afac51190f33b0ec7891cfba5e3738c932484a2f93fb82f09c` | 37,930 / 625 | schemaVersion 2; match; 18/18 predicates; no installed host channel for graceful forced turn-end on denied pre-execute; guidance truthful |
| `EV-BOUND-F07` | `367c9c46e1875abc07f5717baf54fe4526848701a1e970a450947359d375232a` | 97,762 / 1,770 | schemaVersion 2; match; 25/25 predicates; pinned single-path hook contract, honest single-target tracking, no partial multi-target claim |
| `EV-BOUND-D08` | `b9ac3f3e8d0bfed1e76d9a4abb0d1cce126581699dc13c40a52861db199570c1` | 29,203 / 672 | schemaVersion 2; match; 11/11 predicates; installed host has no SubagentStop control channel and discards required inputs; docs-only visibility |
| `EV-BOUND-EVIDENCE` | `0f202eceb701c5a0c789777c156954f264a8bb2fe2eb0a6a39561bfd0860f5bc` | 34,455 / 701 | schemaVersion 2; match; 10/10 predicates; missing historical bytes proven unrecoverable, no fabricated archive object; negative controls included |

The five `EV-BOUND-*` receipts ran 2026-12-22T04:31:35Z–04:31:39Z. The runtime witnesses are under `docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/`; manifest `separateEvidenceRoots` keeps their inventory (10 files, 1,398,256 bytes, digest `59e293ce4277a36654d6a2d0b7dfcfd5f4b6c0455fbddb1683a1bffb5ae1c7b2`) explicit and excluded from the outer 75-receipt count. Controlled synthetic/adapter-wire fixtures verify installed-contract behavior; they are not a live GUI, live-model, PTY or patch-execution demonstration.

### 4.3 Supplemental claims snapshot (not authority)

`docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json` is excluded supplemental provenance: SHA-256 `27b86bb1537226afef0b84e5f92244b6d3c991044bdde896487f4b99a870d37b`, 396,239 bytes, generated 2026-12-22T04:44:39.489Z, Plan Revision 40, run `final-round37-1ac3b116`, completeness complete, D1–D8 closed_fixed, verdictChanged false. It is never an oracle, evidence-ref authority, eligibility certificate, tracked truth or closure authority. Tracked governance and tests are authoritative; this report binds official evidence identity, not the sidecar.

## 5. Remediation closure register — all 41 rows

| Closure ID | Final status | Action IDs |
| --- | --- | --- |
| `F-01` | `closed_fixed` | A05, A08, A10, A29 |
| `F-02` | `closed_fixed` | A11, A12, A29 |
| `F-03` | `closed_fixed` | A06 |
| `F-04` | `closed_fixed` | A13, A28 |
| `EXT-F04` | `closed_documented_external_limit` | A13, A28 |
| `F-05` | `closed_fixed` | A01, A02, A03, A04, A11, A14, A29 |
| `EXT-F05` | `closed_documented_external_limit` | A14, A28 |
| `F-06` | `closed_fixed` | A08, A09 |
| `F-07` | `closed_fixed` | A07, A09, A28 |
| `EXT-F07` | `closed_documented_external_limit` | A07, A28 |
| `F-08` | `closed_fixed` | A16, A17, A18 |
| `F-09` | `closed_fixed` | A19 |
| `F-10` | `closed_fixed` | A21 |
| `L10-ADJ-01` | `closed_fixed` | A20 |
| `FCA-SCHEMA-01 / AF-02` | `closed_fixed` | A22 |
| `AF-01` | `closed_fixed` | A15, A24 |
| `AF-03` | `closed_verified_not_a_defect` | A27 |
| `AF-04` | `closed_verified_not_a_defect` | A27 |
| `AF-05` | `closed_verified_not_a_defect` | A27 |
| `AF-06` | `closed_verified_not_a_defect` | A27 |
| `VERIFY-B-L8-PROVENANCE-01` | `closed_fixed` | A23 |
| `EXT-EVIDENCE` | `closed_documented_external_limit` | A23, A28 |
| `D1` | `closed_fixed` | A29 |
| `D2` | `closed_fixed` | A29 |
| `D3` | `closed_fixed` | A29 |
| `D4` | `closed_fixed` | A29 |
| `D5` | `closed_fixed` | A29 |
| `D6` | `closed_fixed` | A29 |
| `D7` | `closed_fixed` | A29 |
| `D8` | `closed_fixed` | A29 |
| `T-01` | `closed_fixed` | A30 |
| `T-02` | `closed_fixed` | A30 |
| `T-03` | `closed_fixed` | A30 |
| `T-04` | `closed_fixed` | A30 |
| `T-05` | `closed_fixed` | A30 |
| `T-06` | `closed_fixed` | A30 |
| `T-07` | `closed_fixed` | A30 |
| `T-08` | `closed_fixed` | A30 |
| `F1` | `closed_fixed` | A25 |
| `F2` | `closed_fixed` | A26 |
| `EXT-D08` | `closed_documented_external_limit` | A28, A29 |

### 5.1 Product remediation and explicitly bounded host contracts

#### F-01 — `closed_fixed` (A05, A08, A10, A29)

**Before → fix / bounded outcome.** Before: installed Bash foreground success and structured tool failure did not reach pinned hooks with pinned SDK-compatible flat frames, and merge_guard lifecycle state depended on ambiguous success interpretation. Fix: strict descriptor-only admission, affirmative normalized foreground success, conservative uncertainty, typed tool.error/is_interrupt fail-closed projection and separate raw contract; D2 eligibility is pinned to the newest fully matching official arm matrix.

**Evidence and controls.** Official EV-RUNTIME-F01-ARMS SHA-256 939c00b55dca582e9e573099f86a3357387b66df976f45d3271f02ff1b48e8ef, schemaVersion2, comparison match, 801/801 predicates true across 27 arms (retireAfterPost 4, keepActiveAfterPostUntilNextAllowedCall 22, neverMintedAskCancel 1). Negative controls include non-affirmative terminal states, malformed/custom inputs, background launches, conflicting/unrelated/typed failures and known/unknown interruption. Real pinned merge_guard_pre/post and real Python worker: 4 immediate retirements, 22 retained active tokens with correct later allow/consume, 1 cancel/non-mint arm; legacy pre-fix normalizer discriminator retains token. Controlled rc.4-shaped fixtures only, not live GUI/tool/GitHub merge. Fresh author Round-37 contract204 passed, runtime69 passed, complete Node557 passed. D2 documentation/test alignment included A29.

#### F-02 — `closed_fixed` (A11, A12, A29)

**Before → fix / bounded outcome.** Before: DSH pre-execute could compute inject/notify directives without rendering them to the installed host, while normalized team_task_update could not express the pinned composite owner+dependency update. Fix: pure origin-aware decisions plus host delivery of admitted inject via exec.agent.inject and bounded notify warnings; refusal suppresses advisories; deny remains strict host deny, never deferContext; unsupported composite update is visibly refused without mutation; normalized service failures emit structured diagnostics.

**Evidence and controls.** A11/A12/A29 pure and real-wire tests plus fresh complete Node557 pass, including pre_advisories, lifecycle, approval, tool_catalog and turn_stop tests. Official D7 runtime fixture exercises attributed shadow/guidance diagnostics through real adapter wire/HarnessWorker/Python worker/pinned launcher. Inject delivery is advisory model-facing context only; notify is operator/developer warning, not a fabricated UI message or deferContext. All tracked claims/matrix rows aligned; no new host API or unsupported field is injected.

#### F-03 — `closed_fixed` (A06)

**Before → fix / bounded outcome.** Before: native skill calls with PACT pin/prune names did not reach pinned hook vocabulary. Fix: map only own native args.name pact-pin-memory/pact-prune-memory to PACT:pin-memory/PACT:prune-memory; strip client-forged args.skill; preserve unrelated names and types.

**Evidence and controls.** Fresh complete Node557 passed including tool_normalization/harvest_root; receipt EV-L5-005 real pinned writer oracle corroborates alias semantics and forged/absent/unrelated controls. Fresh contract204 passed for preserved adapter boundaries. No upstream hook edit.

#### F-04 — `closed_fixed` (A13, A28)

**Before → fix / bounded outcome.** Before: turn-stopping service lookup assumed optional jobs availability and did not fully bound invalid service results; background task projection could misreport stopping/ownership or silently hide absence. Fix: fail-safe ctx.get/try-catch resolution, bounded shape validation, caller-owned active filtering, installed kind/status mapping only for hook projection (stopping→running without mutating raw JobView), one-steer-per-turn guard, disposal cancellation and explicit structured JOBS_SERVICE_UNAVAILABLE on absent/throwing/rejecting/invalid/hanging service.

**Evidence and controls.** Fresh official EV-BOUND-F04 SHA-256 e4fd87fc03d44fad8bcc6bda020a16c2b36ecf5f55025d027b6c972661510544, 63357 bytes, schemaVersion2 match, 32/32 predicates; real adapter wire plus real pinned worker controls installed-shaped optional service, absence, rejection, malformed list, hanging bounded list and caller filtering. Fresh author complete Node557 passed, boundaries 20 passed, runtime69 passed. Evidence is controlled fixture, not live PACT ctx reachability or live LLM steering; delivered warning is operator/developer logger.warn only, stronger user/model-visible warning F-ARCH-02 remains unmet external scope and is not promoted as delivered.

#### EXT-F04 — `closed_documented_external_limit` (A13, A28)

**Before → fix / bounded outcome.** External boundary attached to F-04: live installed plugin-context reachability of optional ctx.jobs and actual LLM response to steering were not directly observed. This is scope of the installed-shaped fixture, not an unfixed adapter action; absence/failure handling is fixed and tested in F-04.

**Evidence and controls.** EV-BOUND-F04 schemaVersion2 match32/32 explicitly records reachability and live LLM steering not observed and the service is injected as installed-shaped ctx.get('jobs') only through controlled real adapter/worker. Installed dsh-jobs contract is cited read-only from rc.4 ASAR. No claim of live steering success or fabricated session_crons; operator/developer warning limitation disclosed under F-04/A13.

#### F-05 — `closed_fixed` (A01, A02, A03, A04, A11, A14, A29)

**Before → fix / bounded outcome.** Before: pinned acceptance_stall_launcher emitted top-level continue:false/stopReason intent that v1 directives ignored. Fix: explicit strict envelope v2 with typed turn_stop, decoder recognizes top-level boolean continue=false plus bounded sanitized reason only, additive fold after refusals, capability negotiation fail-closed. Where a strict enforced deny already exists, emit visible PACT_TURN_STOP_GUIDANCE alongside it; never inject unsupported host fields or claim forced graceful end.

**Evidence and controls.** Official EV-RUNTIME-D7-CALLS SHA-256 73c0abe34b8ed6414393a7ad85bb88b3105ce455163b52c83c7202455af8f650, schemaVersion2 match, 209/209 predicates true. Enforce calls1-2 next, calls3-4 strict deny without turn_stop, calls5-6 strict deny + v2 attributed turn_stop continue:false and guidance; shadow all six next with attributed intent shadowed only. Real adapter wire/HarnessWorker/Python worker/pinned launcher in controlled rc.4-shaped fixtures. Fresh author contract204 passed, runtime69 passed, Node557 passed, P_DOCS group 154 passed. EXT-F05 records the installed host's lack of graceful termination sink.

#### EXT-F05 — `closed_documented_external_limit` (A14, A28)

**Before → fix / bounded outcome.** Installed DSH PreToolDecision supports only allow/deny/cancel/ask; deny materializes a failed canonical result and concludeTurn is only for successful terminal results. The adapter therefore cannot turn a denied pre-execute call into a host-graceful end. Adapter fix is closed under F-05; this host API boundary is closed_documented_external_limit and explicitly warns the model/user through strict deny guidance.

**Evidence and controls.** EV-BOUND-F05 SHA-256 6b1742e87b3314afac51190f33b0ec7891cfba5e3738c932484a2f93fb82f09c, schemaVersion2 match, 18/18 predicates; controlled canonical tool.pre through real adapter listener and real pinned worker validates strict deny reason/guidance, v2 attributed intent and structured warning, with negative controls on unsupported fields. D7 receipt independently confirms calls1-6. D7 gate remains shadow/blocked/ineligible, never upgraded to graceful-end enforcement. No live LLM/human obedience claimed.

#### F-06 — `closed_fixed` (A08, A09)

**Before → fix / bounded outcome.** Before: ralph/workflow were wrongly treated as canonical Agent subagent dispatch. Fix: preserve them as own raw tool names in their own catalog channel gated native_dispatch, emit matching event identities, keep Agent spawn policy separate, and bind alias/runtime/catalog conformance to a dated observed snapshot.

**Evidence and controls.** Fresh complete Node557 passed including tool_catalog/catalog_alias/event normalization; fresh catalog/evidence group251 passed including test_tool_catalog conformance. EV-L5-003 corroborates raw identity policy. ralph/workflow are catalog-declared raw dispatch channels, not fabricated canonical Agent calls.

#### F-07 — `closed_fixed` (A07, A09, A28)

**Before → fix / bounded outcome.** Before: apply_patch could bypass file-tracking because pinned hooks consume one canonical file_path while native apply_patch DTO offers one input string and may address multiple files. Fix: strict installed DTO admission and conservative single unambiguous Add/Update target reporting; refuse in enforce every multi-target, delete/move/copy/conflicting/malformed case before tracking with PATCH_TRACKING_LIMITED + split-file repair guidance and zero partial targets. Shadow/off receive honest mode-labelled warning only and never fake enforcement.

**Evidence and controls.** EV-BOUND-F07 SHA-256 367c9c46e1875abc07f5717baf54fe4526848701a1e970a450947359d375232a schemaVersion2 match, 25/25 predicates across single-target positive controls, multi-target/delete/move/rename/copy, conflicting/dual-key/forged path, wrong-type and shadow/off controls. Fresh author complete Node557 passed; boundaries 20 passed; catalog/evidence251 passed including alias contract. Controlled DTOs through real wire/worker only; no live patch executed. EXT-F07 documents pinned single-path limitation.

#### EXT-F07 — `closed_documented_external_limit` (A07, A28)

**Before → fix / bounded outcome.** Pinned PACT v4.9.5 track_files.py/file_tracker.py accept only one hook-facing file_path per call. Native installed DSH apply_patch is multi-target and this upstream contract does not admit an incremental target set. Closed as documented external boundary: enforce refuses untrackable forms visibly before execution, while shadow/off are honestly warning-only and may execute natively without tracking; no partial path or universal multi-target tracking is claimed.

**Evidence and controls.** EV-BOUND-F07 schemaVersion2 match25/25 records installed rc.4 apply_patch DTO shape and pinned tracker single-path sources read-only; controlled synthetic DTO execution through adapter wire + real Python worker confirms enforce strict deny guidance vs shadow/off honest pass-through warning. Fresh Node557/boundaries 20. External limit is the unchanged pinned tracker contract/host shape, not an unfixed closure item; enforce is default offered policy and shadow mode limitation is disclosed.

#### F-08 — `closed_fixed` (A16, A17, A18)

**Before → fix / bounded outcome.** Before: a foreign PACT session starting with cwd in a shared checkout could overwrite another session's managed project-memory block in .claude/CLAUDE.md. Fix: pinned resolver/baseline RPC confirms exact managed document and project baseline; pure guard independently validates canonical paths, slug, baseline and managed ownership; private per-state-root lock serializes cooperative PACT lead initialization; live/unknown foreign owner block is preserved byte-exact while latest bytes outside are retained, atomic same-dir mode-preserving write plus readback/baseline coherence. Resolver/lock/safety failure skips ownership-mutating upstream hook with visible guard-unavailable while retaining fail-closed code/reason; restoration errors are explicit.

**Evidence and controls.** Official final namespace receipts EV-L7-001, EV-L7-003..008 etc (owned68, fresh deterministic probes) exercise pinned upstream resolver and real separate-process integration including foreign block preservation, user-content retention, symlink/cyclic/baseline confinement, forged-claim rejection, orphan lock manual recovery and unavailable fail-safe. Fresh author complete Node557 passed including project_memory_guard/project_memory_integration; state138 passed including project_memory_resolver. Cooperative PACT startups are serialized. Caveat inside closed fix: in-flight observers may transiently see upstream pre-guard write until exact restoration, and uncooperative external writers can race merge/write; no cross-process atomicity against arbitrary non-PACT writers is claimed. Persistent clobber defect is closed_fixed.

#### F-09 — `closed_fixed` (A19)

**Before → fix / bounded outcome.** Before: task state operations and derived blocks could follow symlinks or escape confined task roots, enabling outside-path writes/removals. Fix: shared state_paths confinement and no-follow owned-regular-file checks on reads/writes/removals/locks; derived block confinement, root-alias restricted to actual root, canonical bounded ids, safe metadata names and astral-Unicode truncation.

**Evidence and controls.** Fresh author complete Node557 passed including state_confinement/state_paths/tasks; official EV-L10-002/003 supporting evidence; negative controls cover leaf/parent/dangling symlinks, non-regular nodes, escaped derivedBlocks and hostile metadata names with outside victim bytes unchanged. Scope is DSH adapter task state under its state root, not OS sandbox against same-user malicious concurrent rename races.

#### F-10 — `closed_fixed` (A21)

**Before → fix / bounded outcome.** Before: worker socket parents/sockets and identity records were created under ambient umask/default file modes, allowing group/other access. Fix: private mode0700 adapter-owned socket parents, mode0600 AF_UNIX socket after bind, private identity parent and exclusive no-follow mode0600 identity temp fd write/fsync/fchmod then atomic replace/readback; strict configured paths fail typed without repair/relocation, overlong socket paths refused non-retryably before filesystem mutation.

**Evidence and controls.** Fresh author complete Node557 passed including worker_private_state, worker_socket_path and worker_identity; state138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 supporting evidence. Negative controls cover ambient umask0022/0777, pre-existing permissive operator paths not silently repaired, symlink/FIFO/hardlink victims untouched, path length including UTF-8+NUL and real AF_UNIX bind limit. Cross-user hostile parent tampering is outside ownership scope.

#### L10-ADJ-01 — `closed_fixed` (A20)

**Before → fix / bounded outcome.** Adjacent hardening, not an established runtime-parity defect: team roster/inbox/removal state now validates member names via [A-Za-z0-9_-]+, caps identifiers at255 and extension-adjusted member names at250, enforces private/no-follow confinement and temporary-file private modes, rejecting traversal/symlink attacks without touching victims.

**Evidence and controls.** Fresh author complete Node557 passed including team_confinement/state_confinement; boundary round-trip names and oversized/astral controls. This is requested defense-in-depth for team state ownership/permissions; no parity verdict is upgraded and no reachability as an exploitable PACT runtime path is claimed.

**Engineering reading notes.** F-01 keeps the genuine host-error path typed and synchronous where required while removing the unawaited readiness race; the corrected frame is exercised by all 27 arms, including the non-Bash and merge-guard-post paths. F-02 renders additive directives rather than misusing a pre-tool veto or successful-result channel. F-03 enumerates only the documented hook-owned pin/prune aliases; raw oracle bytes are not rewritten. F-04 uses safely resolved optional host services and reports service absence; it never manufactures an empty successful check. F-05 adds a versioned discriminating turn-stop directive and capability negotiation; it does not pass unsupported properties into the strict host schema. F-06 preserves distinct raw tool identities instead of pretending dispatch tools are generic Agent. F-07 safely tracks the pinned single-path patch interface and states the multi-target boundary. F-08 binds the pinned resolver and serializes/restores only the PACT-owned project-memory region coherently under lock, with transient external-writer visibility disclosed inside the fixed item. F-09/F-10/L10-ADJ-01 harden path confinement, state ownership/permissions and team names without claiming a parity verdict changed.

### 5.2 Evidence tooling, audit findings and test hazards

#### FCA-SCHEMA-01 / AF-02 — `closed_fixed` (A22)

**Before → fix / bounded outcome.** Before: frozen v1 receipts omitted required supersedes fields for four L7 receipts, used incomplete/imprecise environment/scope metadata, and audit pass was false. Fix: new versioned schema-v2 generator/auditor in new remediation namespace with explicit supersedes null/predecessors, factual child cwd, full forwarded whitelist and literal scope statements; archive lineage retained and frozen namespace never rewritten.

**Evidence and controls.** Official manifest SHA-256 509458cadcb7e2798ed15f5717040a58a632079d07c4ebec3f9a217a6c2c55c8/241612 bytes, generated2026-12-22T04:19:06Z inventoryUpdated 2026-12-22T04:37:33Z, inventory digest 7ecb9db6b18302d7d479af9dfc999ef0449c7878b67c16e2d6beb0a949677e4f count75. Audit SHA-256 53c53a3609a16cf638936aa9b49f9e730ecde787bc3611874deeac4c98bb0c7c/49668 bytes pass=true audit_pass=true schema_errors0 errors[] warnings[] warningCount0 warningsDispositioned=true receiptsAudited75 manifestErrors[]; archive verification 46 objects/75 refs/errors[]. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47); boundaries exited 0: 20 passed, 1 warning in 97.20s (0:01:37).

#### AF-01 — `closed_fixed` (A15, A24)

**Before → fix / bounded outcome.** Before: evidence tooling had two independent defects: adapter forge readiness timer was invoked unawaited and could leak/unhandled-reject; frozen probe record_ok precedence raised AttributeError on controlled explicit forge absence. Fix: A15 awaited bounded typed readiness recording clearing timers/catching failures; A24 corrected versioned fork records explicit absent/timeout observation without changing frozen original bytes.

**Evidence and controls.** EV-AF01-ORIGINAL SHA-256 02275cafd4a4acbe032ed31ff0fde011209785c0f8f08788736af26536d3896b/18013 bytes match10 records the original immutable probe raising AttributeError at scenarios_a.py:313 under controlled forge=None, with frozen module interpreter binding to the executing driver runtime and frozen bytes unchanged. EV-AF01-RETRY SHA-256 ddf654cddba4e3ad3d181d27ba447d83d82f1fc660ba1bf7206ecb36c04dfd37/18461 bytes match12 supersedes original, explicit forge_absent/not_applicable typed bounded timeout. Controlled explicit forge=None evidence only, not live host timing. Fresh author complete Node 557 passed including forge_readiness; boundaries exited 0: 20 passed, 1 warning in 97.20s (0:01:37) including probe regression and both AF01 receipts. This was evidence/probe tooling, not a DSH parity defect.

#### AF-03 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Audit question whether existing_test_result receipts improperly support accepted parity. Verified not a defect: IVR-L6-007 is corroboration only; 62 fresh deterministic results support its context and zero accepted non-UNKNOWN verdicts depend on existing test evidence.

**Evidence and controls.** Round-37 dispositions SHA-256 1819b05008b53e632980eb438b475256c5e55166fae3218a80474b34712fa71b/23765 bytes, generated 2026-12-22T04:37:43Z: evidenceClassCounts existing_test_result1 fresh_deterministic_probe62, verdict_dependency_count0, flaggedDependencies[], verdictChanged false, closureStatus closed_verified_not_a_defect. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47), including audit/dispositions guards. No frozen verdict upgraded.

#### AF-04 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Catalog counts audited: 60 EQUIVALENT tool rows consist of 26 canonical-mapped and 34 raw-passthrough results; remaining raw categories are honestly separated rather than inflating parity. Verified not a defect in accounting or frozen verdicts.

**Evidence and controls.** Round-37 dispositions: rawCatalogRowCount64, equivalentToolRowCount60, canonicalMappedEquivalentCount26, rawPassthroughEquivalentCount34, unknownRawPassthroughCount2, actionableMismatchCount2; closure verified_not_a_defect and verdicts unchanged. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47) including conformance/tool catalog tests.

#### AF-05 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Audit of intentionally divergent receipts confirmed they are recorded as scope-limited intentional divergences with explicit rationale, not silently normalized or counted as EQUIVALENT. Verified not a defect.

**Evidence and controls.** Round-37 dispositions inventories intentionalDivergenceReceiptCount8 and preserves rationale per receipt; frozen verdicts and raw outputs unchanged. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47) including dispositions consistency checks.

#### AF-06 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Audit of nonzero-exit receipts confirmed the four are expected negative/keyless controls (for example doctor missing credentials), not unreported infrastructure failures. Verified not a defect.

**Evidence and controls.** Round-37 dispositions records nonzeroExitCount4, nonzeroReceiptCount4 and expected nonzero disposition; raw expected exit codes preserved without normalization. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47).

#### VERIFY-B-L8-PROVENANCE-01 — `closed_fixed` (A23)

**Before → fix / bounded outcome.** Before: nine receipts referenced earlier record.mjs revisions whose bytes were not archived, so provenance could not be reproduced. Fix: content-addressed execution-script archive stores every newly executed revision before run read-only; receipts bind retained bytes and final recorder. New tooling closed_fixed; unrecoverable external historical bytes are separately EXT-EVIDENCE.

**Evidence and controls.** Final audit archiveVerification verifiedAt2026-12-22T04:37:33Z: archive_verify true, 46 content-addressed objects all mode0444/readOnly/hashMatchesName true totalling2,168,768 bytes, receiptReferenceCount75, errors[]. Audit object total collection above. Final retained L8 recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975; fresh EV-L8-015..019 bind archived recorder revisions. Provenance file SHA-256 b759bbfe6254d3834fea37bf8ee3f5b99c66d1f8d6d8503337c8d49cb692b6d5/21968 bytes. R34 archive docstring correction does not change executable behavior. Fresh catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47); boundaries exited 0: 20 passed, 1 warning in 97.20s (0:01:37), including EV-BOUND-EVIDENCE.

#### EXT-EVIDENCE — `closed_documented_external_limit` (A23, A28)

**Before → fix / bounded outcome.** Nine old frozen L8 receipts referenced declared script hashes absent from the new content-addressed archive. Six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive; three are not retained. Missing bytes cannot be fabricated or retroactively archived; old verdicts are never upgraded. Proven with new tooling and recorded as closed_documented_external_limit.

**Evidence and controls.** provenance/ext-evidence.json SHA-256 b759bbfe6254d3834fea37bf8ee3f5b99c66d1f8d6d8503337c8d49cb692b6d5/21968 bytes, generated2026-12-22T04:19:06Z: frozenCommit98959a6f2682f71ee35c705dddbdfed29d3964b3, frozen_unchanged true, oldReceiptCount9, affectedOldRowCount5 (TASK-01-mirror-write-through,TASK-02-metadata-merge,LIF-01-stop-agent-taskstop,LIF-02-wake-ledger,LIF-03-adoption-reconcile), oldVerdictsUpgraded0, externalEvidenceClosure closed_documented_external_limit. EV-BOUND-EVIDENCE SHA-256 0f202eceb701c5a0c789777c156954f264a8bb2fe2eb0a6a39561bfd0860f5bc/34455 bytes match10 includes negative controls for nonexistent/fabricated old bytes and retained references not mislabeled as old receipt bytes. This is a transparent proven evidence limit, not an unfixed remediation action.

#### F1 — `closed_fixed` (A25)

**Before → fix / bounded outcome.** Before: test_doctor_github test_a_post_auth_timeout_is_unreachable relied on0.2s timeout against cold gh exec around0.28s, so correct product behavior could be flaky. Test now controls clock/subprocess boundary deterministically, keeps production timeout unchanged and separately asserts fast-success plus timeout returns typed unreachable rather than raising.

**Evidence and controls.** Fresh author Round-37 state group observed exit0 138 passed, 1 warning in 72.17s (0:01:12) including test_doctor_github.py. Positive/negative branches retained; no production timeout weakened.

#### F2 — `closed_fixed` (A26)

**Before → fix / bounded outcome.** Before: test_the_unsupported_warning_reaches_the_doctor patched DSH_HOME but read live PACT activation state under real home, so host state could leak into assertions. Test now isolates all relevant HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR roots and seeds a hostile decoy live record proving isolation.

**Evidence and controls.** Fresh author Round-37 state group observed exit0 138 passed, 1 warning in 72.17s (0:01:12) including test_event_coverage.py. Hostile decoy cannot affect measured T2/registration/warning counts.

**Integrity limits carried with these dispositions.** The content-addressed archive writer's guarantee is deliberately narrow: it normalizes script objects read-only before execution; its whole-set validation precedes chmod, postchecks verify exact 0444 on the opened descriptor, exception paths can surface raw OSError or cause-chained ValueError and both fail closed, sequential normalization is not a cross-file transaction and has no rollback, and read-only audit is not concurrency-safe. The four AF findings were already sound accounting/dependency controls; they are closed as verified not defects, not rewritten as parity improvements. Only four AF-06 nonzero exits are expected negative controls, not infrastructure failures. F1/F2 change tests only, preserving production timeout and hostile-home isolation.

### 5.3 Shipped documentation-claim drift D1–D8

#### D1 — `closed_fixed` (A29)

**Before → fix.** Claim drift: event.tool.fail honestLimit said only host isError reached the hook. Corrected claim-matrix to the actual typed frame tool.error={message,is_interrupt}, with bounded message and fail-closed interruption classification. Verdict stays DIFFERENT_ACTIONABLE with runtime-backed documented closure.

**Evidence.** Tracked docs/conformance/claim-matrix.json and witness bindings updated. Renewed excluded supplemental candidate claim-corrections.json SHA-256 27b86bb1537226afef0b84e5f92244b6d3c991044bdde896487f4b99a870d37b, 396239 bytes, generated 2026-12-22T04:44:39.489Z, Plan Revision 40, run final-round37-1ac3b116, completeness complete, records D1 closed_fixed and verdictChanged false. It is a supplementary candidate only, never an oracle, evidenceRef authority, eligibility certificate or closure authority; the author did not edit it. Fresh author hermetic docs-truth group on this candidate exited 0: 154 passed, 1 warning in 94.69s (0:01:34), including test_claim_matrix/test_docs_claims.

#### D2 — `closed_fixed` (A29)

**Before → fix.** Claim drift/eligibility governance: merge_guard_pre actual enforced/proven mode persists, but promotion eligibility is a static human-maintained declaration justified only by exact current official F01 arm match on frozen source. Matrix/README/tests updated to current Round-37 receipt; old evidence confers no eligibility. Other modes unchanged.

**Evidence.** Round-37 EV-RUNTIME-F01-ARMS SHA-256 939c00b55dca582e9e573099f86a3357387b66df976f45d3271f02ff1b48e8ef, schemaVersion2, comparison match, 801/801 predicates true across 27 arms on exact canonical fingerprint 1ac3b116623064cb19d3db26331a6529a073e802e42ccc08f249efaff8e04695/660 at HEAD 8c8c95529b369f353846b15f2041b95727793016. gate-matrix and render-tested tables, witness bindings/current supplemental provenance/tests updated. Fresh author docs-truth group exited0: 154 passed, 1 warning in 94.69s (0:01:34). No automatic certification or policy mode changed.

#### D3 — `closed_fixed` (A29)

**Before → fix.** Claim drift: wait_filler_gate description was narrowed to deterministic-core parity actually probed, explicit host/policy/fault/doctor evidence blockers and low-priority rationale; remains shadow/blocked/ineligible rather than implying general parity.

**Evidence.** gate-matrix.json and rendered DSH documentation updated consistently; fresh author P_DOCS group 154 passed including test_gate_matrix and docs evidence ledger. Frozen verdict/mode/eligibility not upgraded.

#### D4 — `closed_fixed` (A29)

**Before → fix.** Claim drift: worktree_guard separates conditional deterministic hook parity when PACT_WORKTREE_PATH is present from installed-host activation reachability, which remains UNKNOWN; retains shadow/ineligible and UNVERIFIED-1 rather than claiming active host coverage.

**Evidence.** gate-matrix.json and rendered table/docs updated; fresh author P_DOCS group 154 passed. This is closure of a docs overclaim, not a product runtime change or upgrade of frozen UNKNOWN.

#### D5 — `closed_fixed` (A29)

**Before → fix.** Claim drift: dispatch_gate raw read list no longer claims team_name exists on agent.spawn.pre; actual pinned gate reads subagent_type/name/prompt and resolves session team/registered names/assigned tasks from scratch context and team config. Documentation/matrix aligned to that payload/resolver split.

**Evidence.** gate-matrix.json, rendered docs and renewed excluded R37 supplemental sidecar candidate aligned; fresh author P_DOCS group 154 passed including tests pinning matrix rendering. No new host fields fabricated.

#### D6 — `closed_fixed` (A29)

**Before → fix.** Claim drift: handoff_ordering_gate raw composite owner+addBlockedBy is not expressible through normalized DSH team_task_update; raw variety-deny branch cannot fire from normalized frames. Docs now record this honestly; independent F-02 host fix visibly refuses unsupported composite update without mutation and renders inject diagnostics where supported.

**Evidence.** gate-matrix.json/docs and renewed excluded R37 sidecar candidate D6 closed_fixed, author P_DOCS group 154 passed; F-02 real-wire Node557 pass. Frozen gate mode/verdict unchanged; no false claim raw hook parity.

#### D7 — `closed_fixed` (A29)

**Before → fix.** Claim drift: acceptance_stall_launcher witness refreshed from stale Claude-only evidence to fresh deterministic real adapter bridge calls1-6 with pinned v4.9.5 launcher. Documentation records enforce thresholds and v2 attributed intent/guidance, shadow all-next diagnostics only, installed host graceful end external, gate shadow/ineligible.

**Evidence.** Official Round-37 EV-RUNTIME-D7-CALLS schemaVersion2 match209/209 predicates. Matrix/README/plan/sidecar updated, author P_DOCS group 154 passed; boundary receipt F05. No frozen verdict promoted and no claim shadow enforces.

#### D8 — `closed_fixed` (A29)

**Before → fix.** Claim drift/docs accuracy: validate_handoff unsupported DSH inputs/capability declared as explicit product-scope row citing docs, while keeping bounded verdict shadow/ineligible; no DSH SubagentStop control channel exists and observe-only subagent/end forwards no required transcript/final-message/job fields. Runtime warning is not claimed; external boundary in EXT-D08.

**Evidence.** docs/platforms/unsupported.md product-scope row, docs/platforms/dsh.md matrix and test_docs_unsupported/test_claim_matrix updated; sidecar D8 closed_fixed. Fresh author P_DOCS group 154 passed including exact availability/literal citation guards. EXT-D08 receipt confirms docs-only visibility and discarded inputs; verdict unchanged.

### 5.4 Documentation truth T-01–T-08 and installed-host document boundary EXT-D08

#### T-01 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** README release status corrected: v0.11.1 is current released version with GitHub release artifacts and PyPI verified. Absorbed pinned PACT v4.9.5 is not released and not claimed verified as a release; prior README broad published/M0-M6 wording superseded while historical release evidence remains accurately scoped.

**Evidence.** README/docs roadmap/absorb architecture/CHANGELOG history aligned; fresh author P_DOCS group 154 passed including test_docs_claims/test_docs_evidence_ledger.

#### T-02 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Latency figures labeled prominently historical PACT v4.8.36 measurements (4.1-4.8s first run, 201-380ms steady, 28-31ms warm, recorded2026-12-03 when five PreToolUse hooks existed; six since v4.9.4 acceptance_stall_launcher). Not presented as current v4.9.5 or DSH0.3.0-rc.4 performance.

**Evidence.** README inline historical label and docs/latency.md prominent qualification; fresh author P_DOCS group 154 passed including docs claims/ledger checks. No new latency measurement invented.

#### T-03 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Catalog evidence profile preserved as dated observed snapshot dshVersion0.2.2-rc.5/profile pact/agentPreset null/captureScope sdk-bindings at2026-12-02. Veto-capable count scoped to that capture (2 of14 historical gate/policy rows) rather than falsely claiming current15-row coverage; doctor old-version wording visibly dated.

**Evidence.** claim-matrix/profile/catalog-tests aligned to committed observed snapshot without fake restamp; fresh author P_DOCS group 154 passed and catalog conformance tests251 passed. Current independent runtime source/fingerprint is separately stated.

#### T-04 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** UNASSESSED raw catalog observations kept explicitly scoped as warning, not parity or release guarantees; roadmap catalog caveat retained.

**Evidence.** docs/platforms/dsh.md and roadmap text reconciled; fresh author P_DOCS group 154 passed. No verdict silently upgraded.

#### T-05 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Release evidence scope corrected: CHANGELOG v0.11.1 evidence verified on upstream PACT v4.9.4; pinned v4.9.5 absorbed but unreleased, so v0.11.1 is never cited as v4.9.5 release-parity proof. RELEASED_PIN_VERSIONS history remains accurate.

**Evidence.** CHANGELOG/roadmap/absorb-upstream-v4.9.5 docs/harness pin aligned; fresh author P_DOCS group 154 passed including truth ledger guards.

#### T-06 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Roadmap generic/MCP tier row corrected to agree with Tier0 implemented / Tier1 planned truth, matching G-17/plan; no T1 implementation implied.

**Evidence.** docs/roadmap.md amended and tier tests reconciled; fresh author P_DOCS group 154 passed including test_tier_declarations.

#### T-07 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Count claims scoped and dated: current matrix has15 rows (13 gates+2 policies;14 historical); G-03 fresh test enumerates35 registrations with doctor reporting34 reachable/1 declared unsupported on13 manifest event names (earlier34/33 historical); v0.10.0 recorded36 lifecycle checks/0 failures is historical, not fresh v4.9.5 tree count; G-41 historical35 lane checks retained as history.

**Evidence.** README/roadmap/dsh docs updated with measured/dated labels; CHANGELOG historical entries preserved. Fresh author P_DOCS group 154 passed including docs claims/evidence ledger. No new counts invented.

#### T-08 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Release publication wording made exact: v0.11.1 PyPI verified and GitHub release artifacts present; npm publish job succeeded but registry propagation recorded as awaiting confirmation at close-out, not claimed independently verified.

**Evidence.** README/CHANGELOG release wording reconciled without upgrading registry state; fresh author P_DOCS group 154 passed including test_docs_claims. Fresh authorized registry check is not fabricated.

#### EXT-D08 — `closed_documented_external_limit` (A28, A29)

**Before → fix / bounded outcome.** Installed DSH has no Claude-Code SubagentStop hook-control channel exposing transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. Observe-only Cordis subagent/end carries a distinct provider payload; validate_handoff cannot receive these inputs and adapter forwards only provider/stopReason, discarding the rest. Docs visibility only, no runtime warning. Closed as documented external product boundary; reporting defect D8 is separately fixed.

**Evidence.** EV-BOUND-D08 SHA-256 b9ac3f3e8d0bfed1e76d9a4abb0d1cce126581699dc13c40a52861db199570c1/29203 bytes schemaVersion2 match11/11 predicates validates installed rc.4 ASAR absence/observe-only shape and real-worker discarded inputs, with negative controls type mutation/token scan. Fresh boundaries exited 0: 20 passed, 1 warning in 97.20s (0:01:37); fresh P_DOCS group exited 0: 154 passed, 1 warning in 94.69s (0:01:34). Docs-only visibility limitation disclosed; no fake Capability enum or runtime diagnostic claimed.

Documentation corrections do not upgrade frozen verdicts or create runtime capabilities. In particular D4/D7/D8 and the corresponding gates stay within their recorded shadow/UNKNOWN/ineligible verdict scopes. T-01–T-08 correct shipped statements and preserve historical CHANGELOG/roadmap measurements as dated history.

## 6. Frozen verdict traceability — 15 DIFFERENT_ACTIONABLE rows

| Frozen row ID | Closure register row | Related governance rows |
| --- | --- | --- |
| `EVT-tool.fail` | `F-01` |  |
| `GATE-merge_guard_pre` | `F-01` | `D2` |
| `GATE-dispatch_gate` | `F-02` |  |
| `GATE-task_claim_gate` | `F-02` |  |
| `GATE-handoff_ordering_gate` | `F-02` |  |
| `GATE-stop_background_gate` | `F-04` | `EXT-F04` |
| `GATE-acceptance_stall_launcher` | `F-05` | `EXT-F05` |
| `HOOK-merge_guard_post` | `F-01` |  |
| `HOOK-pin_marker_writer` | `F-03` |  |
| `TOOL-ralph` | `F-06` |  |
| `TOOL-workflow` | `F-06` |  |
| `BYPASS-UNCATALOGED-ALIAS` | `F-07` | `EXT-F07` |
| `STATE-PROJECT-MEMORY` | `F-08` |  |
| `NFR-01-state-permissions` | `F-10` |  |
| `NFR-02-path-symlink-boundaries` | `F-09` |  |

The frozen report remains an immutable prior audit. Its 15 actionable verdicts map to these fixes/documented boundaries; they are not relabeled EQUIVALENT. The full frozen verdict distribution recorded by dispositions is DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EBDM 9, UNKNOWN 44. Frozen UNKNOWN, declared G-70/G-71/V495 gaps and other historical audit statuses belong to that prior report's evidence scope, not to this remediation register as open work; no remediation row carries an open/deferred status.

## 7. Verified action register — A01 through A31

Every action below has status `verified`, nonempty evidence refs and only commands actually observed exit 0 in the recorded author groups. Command labels map to exact argv in §3. Summaries are intentionally specific about before/fix/evidence and about what is not claimed.

### A01 — verified

**Evidence refs:** artifact python/src/pact_harness/contract/directives.py; artifact python/src/pact_harness/contract/codec.py; artifact python/src/pact_harness/contract/__init__.py; artifact python/tests/test_turn_stop_contract.py<br>
**Observed command groups:** `P_CONTRACT`, `P_RUNTIME`

Added the explicit envelope capability/version surface: public contract envelope version 2 is emitted only for typed turn_stop directives; turn_stop requires continue=false and a bounded sanitized stop_reason. Existing version-1 strictness is retained, and directive/envelope capabilities are advertised to the worker client so older consumers cannot silently receive or accept a v2 intent.

### A02 — verified

**Evidence refs:** artifact python/src/pact_harness/runtime/decode.py; artifact python/tests/test_decode.py; artifact python/tests/test_turn_stop_decoder.py<br>
**Observed command groups:** `P_CONTRACT`

The pure hook-output decoder now recognizes only a top-level boolean continue=false with a bounded sanitized stopReason and emits typed turn_stop in addition to any ordinary refusal. stopReason alone, continue=true and non-boolean continue do not stop; AST payload-extraction coverage is extended to the new top-level sites and limits.

### A03 — verified

**Evidence refs:** artifact python/src/pact_harness/engine.py; artifact python/tests/test_engine.py; artifact python/tests/test_turn_stop_engine.py<br>
**Observed command groups:** `P_CONTRACT`, `P_RUNTIME`

The pure engine folds typed turn_stop as additive intent after ordinary refusals, preserving deny ordering and origin attribution without turning it into a new veto-capable decision. It emits strict v2 only when turn_stop is present; ordinary envelopes remain v1.

### A04 — verified

**Evidence refs:** artifact python/src/pact_harness/runtime/warm.py; artifact adapters/dsh/lib/worker.js; artifact adapters/dsh/package.json; artifact python/tests/test_worker_capability.py; artifact adapters/dsh/test/turn_stop.test.js<br>
**Observed command groups:** `P_CONTRACT`, `NODE`

The Python worker advertises supported envelope versions and the turn_stop directive capability. The JS worker negotiates v2, fails closed with explicit typed capability errors for missing or skewed capabilities instead of silently dropping intent, and the adapter package declares version 0.12.0 on this unpublished delivery branch.

### A05 — verified

**Evidence refs:** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/wire.test.js; receipt EV-RUNTIME-F01-ARMS<br>
**Observed command groups:** `NODE`, `P_CONTRACT`, `P_RUNTIME`

DSH foreground/result normalization now uses descriptor-only raw admission: only original ordinary plain records with own enumerable string-key data descriptors (and dense ordinary arrays where consumed) are traversed; getters are never invoked and custom prototypes, symbols, non-enumerable fields, proxies and exotics are refused. Affirmative plain foreground success normalizes to flat Bash stdout/stderr/interrupted=false while uncertain terminal states remain conservatively wrapped; failure of raw admission cannot impersonate omitted input or mint/consume a merge token. Fresh official Round-37 EV-RUNTIME-F01-ARMS is schemaVersion 2, comparison match, SHA-256 939c00b55dca582e9e573099f86a3357387b66df976f45d3271f02ff1b48e8ef, 405622 bytes / 9492 lines, 801/801 predicates true across 27 arms: retireAfterPost=4, keepActiveAfterPostUntilNextAllowedCall=22, neverMintedAskCancelDoNotMint=1. Controls are five positive and twenty-four negative narrative notes, not extra arms; 801 predicates comprise 774 arm-scoped plus 25 legacy-control and 2 structure predicates. The receipt is controlled rc.4-shaped fixtures through real adapter wire/worker/pinned hooks, not a live GUI or live host tool invocation. Fresh author Round-37 contract group: 204 passed; runtime group: 69 passed; complete Node557 passed, zero fail/cancelled/skipped/todo.

### A06 — verified

**Evidence refs:** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; receipt EV-L5-005<br>
**Observed command groups:** `NODE`, `P_CONTRACT`

Canonical Skill normalization maps only an own native args.name of pact-pin-memory or pact-prune-memory to the pinned hook vocabulary PACT:pin-memory or PACT:prune-memory. A client-forged args.skill is removed as untrusted and never wins; unrelated names/types are untouched, and the real pinned writer-oracle controls corroborate the mapping (EV-L5-005).

### A07 — verified

**Evidence refs:** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/apply_patch_oracle.test.js; artifact adapters/dsh/test/catalog_alias.test.js; receipt EV-BOUND-F07<br>
**Observed command groups:** `NODE`, `P_BOUNDARIES`

apply_patch reporting is closed as a truthful single-target tracking fix over the pinned single-path hook contract. Descriptor-only raw admission and a strict installed-only native DTO own-key gate accept input:string plus optional non-addressing sandbox_permissions/justification strings; conflicts, legacy/forged addressing keys or extra own keys fail visibly. A conservative canonical recognizer maps only one unambiguous Add File or Update File target to args.file_path. In enforce mode every limited or malformed installed DTO returns strict deny PATCH_TRACKING_LIMITED with explicit split-into-single-Add/Update guidance before worker/ask and logs one structured warning, with raw native args untouched and zero partial tracked targets. In shadow/off no refusal is fabricated: raw args remain unchanged, zero partial tracking occurs and an honest mode-labelled warning is logged. Fresh EV-BOUND-F07 is match, SHA-256 367c9c46e1875abc07f5717baf54fe4526848701a1e970a450947359d375232a, 97762 bytes, 25/25 predicates, with positive and negative controls over installed-shaped synthetic DTOs; this evidence does not execute a patch.

### A08 — verified

**Evidence refs:** artifact adapters/dsh/lib/events.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/event_coverage.test.js; receipt EV-RUNTIME-F01-ARMS<br>
**Observed command groups:** `NODE`, `P_CONTRACT`, `P_RUNTIME`

Installed-authoritative event projections preserve ralph and workflow as their own raw tool/event identities in their dispatch channel and keep canonical Agent spawn semantics separate. tool.fail maps to typed tool.error {message,is_interrupt}: interruption true only for installed host abort signals, structured AbortError or installed TOOL_ABORTED/TOOL_ABORTED_BEFORE_DISPATCH codes; explicit non-abort errors and unknown/malformed values are fail-closed false while the canonical raw error contract remains structured. Fresh official Round-37 EV-RUNTIME-F01-ARMS (SHA-256 939c00b55dca582e9e573099f86a3357387b66df976f45d3271f02ff1b48e8ef) is schemaVersion 2 match with all 27 arms, 801/801 predicates true, bound to frozen fingerprint 1ac3b116623064cb19d3db26331a6529a073e802e42ccc08f249efaff8e04695 over 660 files at tracked HEAD 8c8c95529b369f353846b15f2041b95727793016. Fresh author contract: 204 passed; runtime: 69 passed; complete Node557 passed.

### A09 — verified

**Evidence refs:** artifact adapters/dsh/lib/tool-catalog.json; artifact python/src/pact_harness/conformance/catalog.py; artifact adapters/dsh/test/catalog_alias.test.js; artifact python/tests/test_tool_catalog.py; receipt EV-L5-003<br>
**Observed command groups:** `NODE`, `P_CATALOG_EVIDENCE`

The tool catalog explicitly declares runtime-validated aliases (apply_patch, pwsh, str_replace_editor) and records ralph/workflow as own raw names in the tool channel gated native_dispatch rather than pretending they are canonical Agent dispatch. Conformance checks runtime/event/catalog equality, alias admission and the dated observed SDK-binding snapshot. Fresh author complete Node557 passed; catalog/evidence pytest: 251 passed.

### A10 — verified

**Evidence refs:** artifact python/src/pact_harness/adapters/dsh.py; artifact python/tests/test_dsh_legacy_frame.py; artifact python/tests/test_dsh_adapter.py; receipt EV-RUNTIME-F01-ARMS<br>
**Observed command groups:** `P_CONTRACT`, `P_RUNTIME`

The Python DSH legacy hook frame flattens a structured error to its message string for pinned hook consumption and carries typed is_interrupt fail-closed when unknown, while the structured event contract remains separately typed. Fresh author contract group: 204 passed; runtime group: 69 passed.

### A11 — verified

**Evidence refs:** artifact adapters/dsh/lib/decisions.js; artifact adapters/dsh/test/turn_stop.test.js; artifact adapters/dsh/test/pre_advisories.test.js<br>
**Observed command groups:** `NODE`, `P_RUNTIME`

The pure decisions projection evaluates independent per-origin enforce/shadow/off/unattributed turn_stop intent ahead of block policy. Only a validated raw origin gate is authority; rendered hook/gate/reason diagnostics are sanitized and bounded. Enforced origin contributes stop guidance only alongside an existing enforced strict deny; shadow/off never fabricate or enforce, and missing/unattributed origin never suppresses an enforced block. Fresh official Round-37 EV-RUNTIME-D7-CALLS SHA-256 73c0abe34b8ed6414393a7ad85bb88b3105ce455163b52c83c7202455af8f650, 193719 bytes / 2559 lines, schemaVersion 2 match, 209/209 predicates true, calls 1-6 in enforce and shadow through real adapter wire/HarnessWorker/Python worker/pinned launcher. Enforce: next,next,deny,deny,deny with guidance,deny with guidance; shadow: next for all six with attributed shadows only. The receipt asserts validated structured diagnostics/guidance, never host graceful ending. Fresh author complete Node557 passed; runtime: 69 passed.

### A12 — verified

**Evidence refs:** artifact adapters/dsh/index.js; artifact adapters/dsh/test/pre_advisories.test.js; receipt EV-L5-008<br>
**Observed command groups:** `NODE`

Pre-execute admitted inject directives render once in order through exec.agent.inject; notify remains a bounded operator/developer warning rather than fabricated model injection. Refusal suppresses advisories. Absent/failing sinks produce structured not-delivered diagnostics, deny is never converted to deferContext, and unsupported composite owner+dependency team_task_update is visibly refused without mutation. EV-L5-008 and fresh complete Node557 passed corroborate this action; runtime receipt is in A11/A14.

### A13 — verified

**Evidence refs:** artifact adapters/dsh/index.js; artifact adapters/dsh/test/turn_stopping.test.js; receipt EV-BOUND-F04; receipt EV-RUNTIME-D7-CALLS<br>
**Observed command groups:** `NODE`, `P_BOUNDARIES`, `P_RUNTIME`

F-04 turn-stopping derivation and guarded delivery are adapter-owned. Optional Cordis services are read fail-safe through ctx.get inside try/catch (plain-object ctx.jobs only for tests), never by an unguarded undeclared property read. The jobs list is shape-validated and bounded with a timeout; only active caller-owned jobs map to canonical background_tasks. For the hook-facing projection installed stopping normalizes to running without mutating raw host JobView, and the pinned lead guard may steer at most once per turn; enforce may steer, shadow never steers. Absent, throwing, rejecting, invalid or hanging service logs visible structured JOBS_SERVICE_UNAVAILABLE and never invents an empty success; no session_crons schema is fabricated. Pending turn-stop handlers are disposed/cancelled with their retained turn-steer removed, avoiding stale cleanup or disposal leaks. Round-37 EV-BOUND-F04 SHA-256 e4fd87fc03d44fad8bcc6bda020a16c2b36ecf5f55025d027b6c972661510544, 63357 bytes, match, 32/32 predicates, controls include absent service warning/no empty list, rejecting list, invalid shape and hanging timeout through real adapter worker with installed-shaped optional service. Live PACT plugin-context reachability and live LLM steering were not measured; the delivered warning is operator/developer logger.warn only, so the stronger user/model-visible warning criterion F-ARCH-02 remains unmet external scope. Fresh author complete Node557 passed; boundaries 20 passed; runtime 69 passed.

### A14 — verified

**Evidence refs:** artifact adapters/dsh/lib/decisions.js; artifact adapters/dsh/index.js; artifact adapters/dsh/test/turn_stop.test.js; receipt EV-RUNTIME-D7-CALLS; receipt EV-BOUND-F05<br>
**Observed command groups:** `NODE`, `P_RUNTIME`, `P_BOUNDARIES`

Enforced-origin turn_stop contributes explicit PACT_TURN_STOP_GUIDANCE only to an existing enforced strict deny; shadow/off/unattributed never produce guidance or host effects. Pre-execute attaches bounded sanitized rendered diagnostics to an enforced deny and logs attributed delivery; shadow emits attributed shadow warnings and does not steer. Turn-stopping origin is independently evaluated. Fresh official Round-37 EV-RUNTIME-D7-CALLS SHA-256 73c0abe34b8ed6414393a7ad85bb88b3105ce455163b52c83c7202455af8f650, 193719 bytes, match 209/209 predicates: enforce calls 5-6 include strict deny plus structured v2 turn_stop gate acceptance_stall_launcher and guidance; the official raw F01 trace f01-arms.trace.json has zero literal turn_stop_requested token occurrences, while the official raw D7 trace d7-calls.trace.json has 16 literal turn_stop_requested token occurrences across eight raw log entries, corresponding to four distinct (scenario, call) warning deliveries (enforce calls 5-6 and shadow calls 5-6) and two unique message texts (shadowed false/true); shadow never enforces. Fresh EV-BOUND-F05 SHA-256 6b1742e87b3314afac51190f33b0ec7891cfba5e3738c932484a2f93fb82f09c, 37930 bytes, match 18/18 predicates validates strict host PreToolDecision shape and explicit guidance only. Neither receipt claims an installed-host graceful turn end; EXT-F05 retains that boundary. Fresh author complete Node557 passed; runtime 69 passed; boundaries 20 passed.

### A15 — verified

**Evidence refs:** artifact adapters/dsh/lib/forge_readiness.js; artifact adapters/dsh/index.js; artifact adapters/dsh/test/forge_readiness.test.js; receipt EV-AF01-ORIGINAL; receipt EV-AF01-RETRY<br>
**Observed command groups:** `NODE`, `P_BOUNDARIES`

Forge-readiness recording is awaited with a bounded typed outcome, clears timers of every kind (including an unref'd timer), catches/logs failures and never allows an unhandled readiness rejection or invents a record. Fresh EV-AF01-ORIGINAL retains the frozen probe baseline failure as predecessor evidence; corrected EV-AF01-RETRY records explicit typed forge_absent/not_applicable observation and typed bounded timeout separately. Fresh author complete Node557 passed; boundaries 20 passed.

### A16 — verified

**Evidence refs:** artifact python/src/pact_harness/runtime/project_memory.py; artifact python/src/pact_harness/runtime/warm.py; artifact adapters/dsh/lib/worker.js; artifact python/tests/test_project_memory_resolver.py; receipt EV-L7-005<br>
**Observed command groups:** `P_STATE`, `NODE`

The Python project-memory RPC loads pinned upstream resolve_managed_document and claude_md_drift logic under plugin_root, validates the pinned baseline filename and enforces lexical then canonical strict-descendant confinement with OS symlink-loop detection for state root and baseline. It resolves the exact managed project document (including enclosing checkout or canonical root candidate) and the project baseline path rather than guessing user-global state; cyclic pinned session leaf yields typed pathless ERROR_MISMATCH resolver_mismatch before baselinePath, while generic non-loop RuntimeErrors retain distinct handling. Resolver validation is point-in-time and its returned assertions are revalidated by JS guard. Fresh EV-L7-005 and other L7 evidence; author state group included project_memory_resolver tests and observed 138 passed; complete Node557 passed.

### A17 — verified

**Evidence refs:** artifact adapters/dsh/lib/project-memory-guard.js; artifact adapters/dsh/test/project_memory_guard.test.js<br>
**Observed command groups:** `NODE`

The pure project-memory guard confines target/owner discovery, independently derives pinned project-slug and baseline identity instead of trusting RPC claims, and provides exact-byte managed ownership parsing, conservative live/unknown foreign-owner decisions, atomic readback and a manual-only orphan-guard error. Forged claims cannot redirect targets or overwrite docs/artifacts/baselines. Its conservative Markdown ownership rules avoid deleting or attributing unproven user content; cooperative merge preserves foreign managed blocks exactly while retaining latest bytes outside the block. Fresh author complete Node557 passed.

### A18 — verified

**Evidence refs:** artifact adapters/dsh/index.js; artifact adapters/dsh/lib/project-memory-guard.js; artifact adapters/dsh/test/project_memory_integration.test.js; artifact python/tests/test_project_memory_resolver.py; receipt EV-L7-001<br>
**Observed command groups:** `NODE`, `P_STATE`

Lead session.start initialization is guarded before the ownership-mutating upstream hook. If verified resolution, locking or safe-target checks fail, the adapter skips that mutating upstream hook with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE while preserving the original fail-closed code/reason. Under a private per-state-root lock a live or unknown foreign owner's managed block is preserved byte-exact while latest host bytes outside it are retained, atomically written with mode preservation and readback, with coherent project baseline; verified own/reclaimable blocks are handled and restore errors are visible PACT_PROJECT_MEMORY_RESTORE_FAILED. In-flight teammates can transiently observe the upstream pre-guard write before restoration; cooperative PACT startups are serialized, but uncooperative external writers can race merge/write. That visibility race is disclosed inside this closed fix and is not claimed as cross-process atomic exclusion of uncooperative writers. Fresh author complete Node557 passed; state group 138 passed including real separate-process project-memory integration controls. EV-L7-001 etc.

### A19 — verified

**Evidence refs:** artifact adapters/dsh/lib/state_paths.js; artifact adapters/dsh/lib/tasks.js; artifact adapters/dsh/test/state_confinement.test.js; receipt EV-L10-002; receipt EV-L10-003<br>
**Observed command groups:** `NODE`

Task state accesses use shared confinement and no-follow owned-regular-file checks: leaf or parent symlinks, dangling/non-regular nodes and escaped derivedBlocks are refused while writes/removals leave outside victim bytes unchanged. Root aliases are permitted only for the root itself, public task-id boundaries are canonicalized and bounded, metadata merge handles hostile names such as __proto__ as data, and task IDs with astral Unicode are truncated safely without splitting encoding. Fresh author complete Node557 passed; official EV-L10-002/003 remain supporting evidence.

### A20 — verified

**Evidence refs:** artifact adapters/dsh/lib/team.js; artifact adapters/dsh/test/team_confinement.test.js<br>
**Observed command groups:** `NODE`

Adjacent team-state hardening only, not an established runtime-parity defect: team roster/inbox/removal paths enforce name allowlist [A-Za-z0-9_-]+, MAX_IDENTIFIER_LENGTH=255, INBOX_LEAF_EXTENSION='.json' and MAX_MEMBER_NAME_LENGTH=250; no-follow private checks refuse symlink/traversal and leave victims unchanged; safe temporary writes use private modes and round-trip boundary names. Fresh author complete Node557 passed, including team_confinement and state confinement tests.

### A21 — verified

**Evidence refs:** artifact adapters/dsh/lib/worker.js; artifact python/src/pact_harness/runtime/warm.py; artifact python/src/pact_harness/runtime/worker_identity.py; artifact adapters/dsh/test/worker_private_state.test.js; artifact python/tests/test_worker_private_state.py; artifact python/tests/test_worker_identity_private.py; receipt EV-L10-001<br>
**Observed command groups:** `NODE`, `P_STATE`

Private worker state is hardened end to end: adapter-owned socket parents mode 0700, AF_UNIX sockets mode 0600 after bind, identity directories private and identity records written through an exclusive no-follow mode-0600 fd, fsynced and atomically replaced. Strict operator-configured paths are not silently repaired or relocated; bounded adapter-derived paths validate ownership. Typed non-retryable WORKER_SOCKET_PATH_TOO_LONG and HarnessWorker typed startup errors fail before unsafe filesystem changes. Fresh author complete Node557 passed including worker_private_state and worker_socket_path; state Python group 138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 remains supporting.

### A22 — verified

**Evidence refs:** artifact tools/parity_evidence/receipts.py; artifact tools/parity_evidence/cli.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json<br>
**Observed command groups:** `P_CATALOG_EVIDENCE`, `P_BOUNDARIES`

The versioned evidence schema-v2 generator/auditor emits only into the new remediation namespace, preserves the frozen audit namespace read-only, and corrects FCA-SCHEMA-01/AF-02: explicit supersedes (null or predecessor), factual cwd, full forwarded environment whitelist and literal scope statements. Final official Round-37 evidence measured on disk: manifest SHA-256 509458cadcb7e2798ed15f5717040a58a632079d07c4ebec3f9a217a6c2c55c8, 241612 bytes/7238 lines, generated 2026-12-22T04:19:06Z, inventoryUpdated 2026-12-22T04:37:33Z, schemaVersion 2, namespace docs/review/dsh-parity-remediation-2026-12-17/evidence, 68 owned receipts (63 freshEquivalent + 5 freshL8) plus 7 additive = 75, omittedReceipts []. Canonical receipt inventory digest 7ecb9db6b18302d7d479af9dfc999ef0449c7878b67c16e2d6beb0a949677e4f/75. Independent audit SHA-256 53c53a3609a16cf638936aa9b49f9e730ecde787bc3611874deeac4c98bb0c7c, 49668 bytes/1132 lines, generated 2026-12-22T04:37:33Z: pass/audit_pass true, schema_errors 0, errors [], warnings [], warningCount 0, warningsDispositioned true, receiptsAudited 75 = owned68 + additive7, comparison match74/divergence1 with EV-L8-016 raw divergence preserved, manifestErrors []. Archive verification at audit time: 46 content-addressed objects, sumBytes 2168768, errors [], all verified read-only mode 0444, hashMatchesName true, receiptReferenceCount75, errors []. Official evidence on disk is 228 regular files / 17,058,588 bytes and no symlinks. The frozen namespace was not edited. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47); boundaries exited 0: 20 passed, 1 warning in 97.20s (0:01:37).

### A23 — verified

**Evidence refs:** artifact tools/parity_evidence/archive.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance/ext-evidence.json; receipt EV-BOUND-EVIDENCE; receipt EV-L8-015; receipt EV-L8-016; receipt EV-L8-017; receipt EV-L8-018; receipt EV-L8-019; artifact python/tests/test_parity_evidence.py<br>
**Observed command groups:** `P_CATALOG_EVIDENCE`, `P_BOUNDARIES`

Every executed tool script revision is archived content-addressed before execution in mode 0444 by anchored point-in-time POSIX directory-descriptor operations below the intentionally resolved archive-root prefix. New objects use a same-directory exclusive random temporary, O_NOFOLLOW/O_CLOEXEC, full write/fsync, fchmod on the verified descriptor, anchored replace and postchecks; only an unpublished temporary is unlinked on failure. Symlinked, corrupt, hard-linked (st_nlink != 1) or wrongly identified existing objects are refused without replacement. The first generator normalization pass validates the whole sorted scripts set read-only before any chmod: regular file, st_nlink==1, expected device/inode identity and full digest matching the lowercase SHA-256 name; invalid, corrupt or changed entries raise before any chmod. Only after whole-set success does the sequential second pass freshly reopen and revalidate each entry whose initial observed mode is not exactly 0444, including regular/single-link/identity/digest checks. That prevalidation does NOT inspect or require initial mode 0444. Only after those checks does _archive_existing_object call os.fchmod(fd, 0444) on the checked descriptor rather than by pathname; postcheck verifies regularity, expected identity, nonzero single link, exact mode 0444, content digest and anchored pathname identity/regularity/link count/exact mode. Already-0444 entries are skipped untouched without a second-pass reopen or chmod. The active archive-writer contract corrects an earlier overbroad claim that exact mode was checked before fchmod. The exception contract is bounded and non-exhaustive: checked stat/open wrappers translate OSError into cause-chained ValueError (second-pass os.stat or os.open object-changed/symlink/nonregular/unsafe-open and _assert_anchored_object os.stat), preserving the original exception as cause; explicit validation/postcheck mismatches raise ValueError or IOError. Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close may surface raw OSError such as PermissionError. Neither universal raw OSError nor always-wrapped ValueError is claimed; both paths fail closed. Normalization is generator-only and explicitly not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave not-yet-processed entries unmodified by that pass, and the failing entry may already have been chmodded when a later postcheck raises. A same-user rename of the originally opened inode is not prevented. Read-only verify/audit are path-based, may report archive_object_writable or mismatch without chmod/replacement/repair, never invoke the anchored writer, and are not a concurrency-safe boundary. The caller-resolved root prefix is intentionally followed; only macOS Python 3.14.6 was exercised and Windows/concurrency/same-user-rename guarantees are unclaimed. Executable AST after stripping docstrings equals the established Round-34 baseline eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544. Round-37 authoritative archive.py SHA-256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27486 bytes/549 lines; receipts.py SHA-256 abbdddd2fe4bb44f1c1b2af4c02689aa69751ae9ff6d854df8411396e0f97e33, 213392 bytes/3454 lines; python/tests/test_parity_evidence.py SHA-256 ee627e65cf5187761e208d9ba47d01a573af00f1e35482ec109f79c44372c9c7, 312557 bytes/5406 lines. Focused owned regressions include test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped and test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw. Final official archiveVerification at 2026-12-22T04:37:33Z reports archive_verify true, 46 objects all read-only/hashMatchesName, 75 refs, errors []; provenance SHA-256 b759bbfe6254d3834fea37bf8ee3f5b99c66d1f8d6d8503337c8d49cb692b6d5/21968 bytes binds fresh L8 receipts to retained final recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975. EXT-EVIDENCE separately records the unrecoverable historical bytes. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47); boundaries exited 0: 20 passed, 1 warning in 97.20s (0:01:37).

### A24 — verified

**Evidence refs:** artifact tools/parity_evidence/probe_fork.py; receipt EV-AF01-ORIGINAL; receipt EV-AF01-RETRY<br>
**Observed command groups:** `P_BOUNDARIES`

The versioned probe fork preserves frozen l1_core.py/scenarios_a.py bytes. On the Round-37 frozen tree the executing driver binds the loaded frozen module interpreter attribute to the driver runtime only; on-disk frozen bytes stay unchanged, and the receipt predicate frozenModuleInterpreterMatchesDriverRuntime records that binding. EV-AF01-ORIGINAL, SHA-256 02275cafd4a4acbe032ed31ff0fde011209785c0f8f08788736af26536d3896b/18013 bytes/368 lines, has comparison match with 10/10 predicates true: the original immutable probe under controlled forge=None raises the reproduced AttributeError about NoneType.get at scenarios_a.py:313, with activation present and fixture/frozen hashes pinned. EV-AF01-RETRY, SHA-256 ddf654cddba4e3ad3d181d27ba447d83d82f1fc660ba1bf7206ecb36c04dfd37/18461 bytes/411 lines, comparison match 12/12, explicitly supersedes ORIGINAL: the corrected fork emits typed forge_absent/not_applicable with reason forge-service-absent, recordOk=false, and a bounded readiness wait that times out in a typed way without a live forge, unhandled rejection or observed error. Both receipts are retained. This is controlled explicit-absence evidence only; no live host readiness timing or live model behavior is claimed. Fresh author boundaries group exited 0: 20 passed, 1 warning in 97.20s (0:01:37).

### A25 — verified

**Evidence refs:** artifact python/tests/test_doctor_github.py<br>
**Observed command groups:** `P_STATE`

F1 hazard test fix: the doctor-GitHub timeout regression now controls the clock/subprocess wait boundary deterministically, distinguishes cold process-start delay from post-auth timeout, and retains the production timeout. It asserts the post-auth timeout returns typed unreachable, not an exception; fast-success and timeout branches both pass. Fresh author Round-37 state group observed exit0 138 passed, 1 warning in 72.17s (0:01:12), including test_doctor_github.py.

### A26 — verified

**Evidence refs:** artifact python/tests/test_event_coverage.py<br>
**Observed command groups:** `P_STATE`

F2 hazard test fix: test_the_unsupported_warning_reaches_the_doctor now isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and seeds a hostile decoy live activation record, proving measured coverage counts derive only from the test fixture. Fresh author Round-37 state group observed exit0 138 passed, 1 warning in 72.17s (0:01:12), including test_event_coverage.py.

### A27 — verified

**Evidence refs:** artifact tools/parity_evidence/dispositions.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json<br>
**Observed command groups:** `P_CATALOG_EVIDENCE`

Final Round-37 official dispositions SHA-256 1819b05008b53e632980eb438b475256c5e55166fae3218a80474b34712fa71b, 23765 bytes/524 lines, generated 2026-12-22T04:37:43Z, retain all frozen verbatim verdicts (verdictsChanged false, verdict_change/upgrade count 0; frozen counts DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EBDM 9, UNKNOWN 44) and close four non-defect findings closed_verified_not_a_defect with zero verdict dependency. AF-03: IVR-L6-007 is existing_test_result corroboration only alongside 62 fresh deterministic results; existingTestResultDependencyCount 0 and flaggedDependencies []. AF-04: 64 raw tool rows, 60 EQUIVALENT = 26 canonical-mapped + 34 raw passthrough; 2 unknown raw passthrough and 2 actionable mismatches remain honestly separated. AF-05: eight receipts carrying intentional divergence are inventoried with rationale, not converted into parity. AF-06: four nonzero-exit receipts are expected keyless/negative controls; unexpectedNonzeroExitCount 0 and 59 other receipts exit zero. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 287.05s (0:04:47). No frozen verdict was rewritten or upgraded.

### A28 — verified

**Evidence refs:** artifact tools/parity_evidence/boundaries.py; artifact tools/parity_evidence/host_contract_probe.mjs; receipt EV-BOUND-F04; receipt EV-BOUND-F05; receipt EV-BOUND-F07; receipt EV-BOUND-D08; receipt EV-BOUND-EVIDENCE<br>
**Observed command groups:** `P_BOUNDARIES`, `P_RUNTIME`

Fresh final Round-37 boundary receipts are accepted official evidence. Host contract report SHA-256 cecf0246e299fe919c1c6e499322c85c359b22f9c3d544b31bc4ae2d7c6e621f, 308128 bytes/2416 lines, schemaVersion1 timestampUtc 2026-12-22T04:31:36.157Z, records installed rc.4 ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314/246219346 bytes, pinned PACT4.9.5 hooks manifest de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57, with recorded host contract booleans; the official evidence manifest baseline.hostArtifact separately records CLI SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb/699 bytes. Additive receipts: EV-BOUND-F04 SHA-256 e4fd87fc03d44fad8bcc6bda020a16c2b36ecf5f55025d027b6c972661510544/63357 bytes/1443 lines match32; EV-BOUND-F05 SHA-256 6b1742e87b3314afac51190f33b0ec7891cfba5e3738c932484a2f93fb82f09c/37930 bytes/625 lines match18; EV-BOUND-F07 SHA-256 367c9c46e1875abc07f5717baf54fe4526848701a1e970a450947359d375232a/97762 bytes/1770 lines match25; EV-BOUND-D08 SHA-256 b9ac3f3e8d0bfed1e76d9a4abb0d1cce126581699dc13c40a52861db199570c1/29203 bytes/672 lines match11; EV-BOUND-EVIDENCE SHA-256 0f202eceb701c5a0c789777c156954f264a8bb2fe2eb0a6a39561bfd0860f5bc/34455 bytes/701 lines match10. The five additive receipts started 2026-12-22T04:31:35Z and ended 04:31:39Z. Nested runtime audit SHA-256 b1ff0961fd3be5f7babb6269ac327f7826a96a37a6f805096a13e3d8a0b2d967/3370 bytes/86 lines generated 2026-12-22T04:28:50Z is pass true, schema_errors0, errors[], auditedAdditiveCount2/match2, archive_verify true with 3 objects and 2 refs; nested inventory is 10 files/1,398,256 bytes, digest 59e293ce4277a36654d6a2d0b7dfcfd5f4b6c0455fbddb1683a1bffb5ae1c7b2. EV-RUNTIME-F01-ARMS has comparison match with 801/801 predicates true across 27 arms matching pinned-hook expectations; EV-RUNTIME-D7-CALLS has comparison match with 209/209 predicates true for calls 1–6 on the real bridge, with no host graceful-end claim. Both ran 2026-12-22T04:27:51Z through 04:28:14Z. These controlled synthetic/adapter-wire fixtures are not a live GUI/LLM/PTY/patch execution; external limits EXT-F04/F05/F07/D08/EVIDENCE are recorded separately. Fresh author boundaries group exited 0: 20 passed, 1 warning in 97.20s (0:01:37); runtime group exited 0: 69 passed, 1 warning in 176.67s (0:02:56).

### A29 — verified

**Evidence refs:** artifact docs/conformance/claim-matrix.json; artifact docs/conformance/gate-matrix.json; artifact docs/conformance/witness-bindings.json; artifact docs/platforms/dsh.md; artifact docs/platforms/unsupported.md; artifact python/tests/test_claim_matrix.py; artifact python/tests/test_gate_matrix.py; artifact python/tests/test_docs_unsupported.py; receipt EV-RUNTIME-D7-CALLS<br>
**Observed command groups:** `P_DOCS`

Tracked governance docs, matrices, witness bindings and their guides/tests are synchronized to Round-37 bounded truth. D1 claim-matrix event.tool.fail records typed tool.error {message,is_interrupt}; D2 merge_guard_pre actual enforced/proven eligible:true is justified only by newest official Round-37 EV-RUNTIME-F01-ARMS schemaVersion2 match 801/801 predicates over all 27 arms on exact fingerprint 1ac3b116623064cb19d3db26331a6529a073e802e42ccc08f249efaff8e04695/660 and frozen HEAD 8c8c95529b369f353846b15f2041b95727793016; other gates keep recorded modes/eligibility. D3 wait_filler_gate scopes deterministic core parity and records real P1/P4–P6 blockers with shadow/ineligible; D4 worktree_guard separates conditional deterministic hook parity from UNKNOWN installed-host activation reachability; D5 dispatch_gate raw-fields versus resolver-derived session team is corrected; D6 composite owner+addBlockedBy is not expressible in normalized DSH team_task_update and raw variety-deny cannot fire from normalized frames; D7 acceptance_stall_launcher is measured by fresh real-bridge calls 1–6 with host graceful end external and remains shadow/ineligible; D8 validate_handoff lack of DSH SubagentStop is declared product-scope unsupported with discarded-input disclosure while its bounded shadow/ineligible verdict stays. D1–D8 remain closed_fixed with zero frozen verdict upgrades. Truth reconciliation records bounded archive-writer-contract limits: prevalidation before fchmod does not inspect initial mode 0444; only post-fchmod verification checks exact 0444; normalization exceptions mix cause-chained ValueError and raw OSError from direct descriptor operations, both fail closed, with no universal raw-exception guarantee, whole-set read-only first pass, sequential non-transactional partial progress, no rollback, path-based read-only verifier and no cross-file-transaction/concurrency/same-user-rename guarantee. The excluded supplemental claims/claim-corrections.json is a Round-37 candidate snapshot: SHA-256 27b86bb1537226afef0b84e5f92244b6d3c991044bdde896487f4b99a870d37b, 396239 bytes, generated 2026-12-22T04:44:39.489Z, Plan Revision 40, run final-round37-1ac3b116, completeness complete, D1–D8 closed_fixed with verdictChanged false. It is supplementary provenance only, never an oracle, evidenceRef authority, tracked truth, eligibility certificate or closure authority; tracked docs and tests are authoritative and this closure binds official evidence, not the sidecar. Fresh author hermetic P_DOCS six-module group on the frozen R37 tree and renewed excluded sidecar candidate exited 0: 154 passed, 1 warning in 94.69s (0:01:34).

### A30 — verified

**Evidence refs:** artifact README.md; artifact docs/latency.md; artifact docs/roadmap.md; artifact docs/architecture/abi.md; artifact python/tests/test_docs_claims.py; artifact python/tests/test_tier_declarations.py<br>
**Observed command groups:** `P_DOCS`

T-01..T-08 documentation truth corrections remain in force: v0.11.1 is the current released package with GitHub release artifacts and PyPI verified, while absorbed PACT v4.9.5 pin is unreleased and not claimed verified as a release; PACT v4.8.36 latency figures are prominently historical (recorded 2026-12-03 when five PreToolUse hooks existed, six since v4.9.4 acceptance_stall_launcher) and not remeasured for v4.9.5/DSH; the catalog observed profile remains a dated snapshot and the veto-capable count is scoped accordingly; UNASSESSED raw-parity areas retain warning scope; release/pin evidence distinguishes v0.11.1 verified on upstream v4.9.4 from unreleased absorption v4.9.5; generic/MCP roadmap tier row agrees with T0 implementation truth; current matrix/lifecycle/coverage counts are qualified against dated historical counts; npm publish job succeeded with registry propagation recorded as awaiting confirmation at close-out and never upgraded to verified without fresh authorized registry evidence. Historical CHANGELOG entries are preserved as dated history. Fresh author hermetic P_DOCS six-module group on the frozen R37 tree and renewed excluded sidecar candidate exited 0: 154 passed, 1 warning in 94.69s (0:01:34). Candid carried limitation: at frozen tracked HEAD 8c8c95529b369f353846b15f2041b95727793016, the tracked documentation prose still self-describes Round-37 as a maintenance candidate because tracked documentation, matrix, or test edits after official evidence emission would change the canonical product fingerprint and invalidate the emitted binding; that frozen prose was deliberately not rewritten after emission. Excluded evidence, this Lead-attested closure report, and the supplemental sidecar are not part of that canonical product fingerprint. The official Round-37 evidence is truthful for the emitted evidence binding, and the Lead's bounded attestation in this excluded signed report records review and signature of these bytes; no claim is made that tracked prose already states post-emission final status, and no independent reviewer verdict or merge authorization is asserted here.

### A31 — verified

**Evidence refs:** artifact tools/parity_evidence/verify_closure.py; artifact python/tests/test_parity_evidence.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; receipt EV-RUNTIME-F01-ARMS; receipt EV-RUNTIME-D7-CALLS<br>
**Observed command groups:** `P_CONTRACT`, `P_STATE`, `P_CATALOG_EVIDENCE`, `P_BOUNDARIES`, `P_RUNTIME`, `P_DOCS`, `NODE`

ROUND-37 LEAD-REVIEWED SIGNED CLOSURE ATTESTATION — a bounded technical closure record, not independent reviewer certification, CI evidence or merge authorization. Authored by remediation-architect as an unsigned candidate on frozen tracked HEAD 8c8c95529b369f353846b15f2041b95727793016, canonical source fingerprint 1ac3b116623064cb19d3db26331a6529a073e802e42ccc08f249efaff8e04695/660, Plan Revision 40, run final-round37-1ac3b116; the unsigned author candidate had JSON SHA-256 d5c6d73fa69a1477dccb5d11e79f0bb16922b4aba04610a5552857eb1fc5daa6 / 149335 bytes (2757 lines) and Markdown SHA-256 c1f28d1c0c54523a1824459db0d8a332600ddab5fac9f68e4b83b7af15186534 / 106411 bytes (706 lines). The Lead reviewed the candidate and signed only the two excluded root closure files (JSON and Markdown) at 2026-12-22T05:13:38Z. Those originally signed excluded bytes (JSON SHA-256 d266eb093b82853ba9390e14bc1431e17e315901125107ada7b9a31332bf6560 / 151027 bytes; Markdown SHA-256 7f3ee02de09863d62e842ed9aaf8e8d9f29f9fb89b47886f2cc79c9a935f9e7a / 110753 bytes) were withdrawn after an independent adversarial accuracy review identified localized numeric receipt-description inconsistencies and imprecise raw-trace wording in excluded report action summaries A05/A11/A14. The Lead corrected only those excluded report summaries and attestation/status wording, updating the measured EV-RUNTIME-F01-ARMS receipt size/line count to 405622 bytes / 9492 lines, the measured EV-RUNTIME-D7-CALLS receipt size/line count to 193719 bytes / 2559 lines, and A14 raw-trace wording to the literal token counts and raw log-entry distribution in the named official raw traces; the Lead re-signed the corrected excluded JSON and Markdown at 2026-12-22T05:27:58Z. Those first corrected re-signed excluded bytes (JSON SHA-256 5a86d26ceffea6bde4a84de8ffb904021ea068d5aa630957258bb01061b6ec43 / 152375 bytes; Markdown SHA-256 665445bdd2253eccfed5d87cc626d73d5575273a1ea4d18dd78ef5884335aec1 / 113445 bytes) were then withdrawn after fresh final technical certification and adversarial accuracy review found a residual active withdrawn-certificate sentence in Markdown section 2 and imprecise raw-record wording in A14. The Lead corrected only those excluded report wording and attestation/status items, rewriting the strict-verification statement to bind the current signed JSON and verifier capture while retaining the withdrawn verification only as explicitly historical and clarifying the raw-trace delivery/message counts; the Lead re-signed the corrected excluded JSON and Markdown at 2026-12-22T05:35:35Z. Those second corrected re-signed excluded bytes (JSON SHA-256 f5d2d961adf3b180da7c6ee92d6385ae92b3512d360a311b0f283f6a8166f9a7 / 153565 bytes; Markdown SHA-256 7ab6712185f67e67655f3477d2b959613b1f14197067e1044762c5b1a7386e2a / 116587 bytes / 707 lines) were withdrawn after fresh adversarial accuracy review found A28 misattributed the installed CLI SHA-256/699-byte fingerprint to host-contract-report.json, although the official evidence manifest baseline.hostArtifact separately records it; the host report records the ASAR identity, pinned PACT 4.9.5 hooks manifest/sources and host contract booleans. The Lead corrected only excluded report provenance wording in A28 (plus duplicate-word phrasing in A05 and Markdown organization wording) and attestation/status items, and re-signed the corrected excluded JSON and Markdown at 2026-12-22T06:34:47Z. No tracked source, test, vendor, verifier, official evidence aggregate, verdict, supplemental sidecar or frozen-analysis file was changed by any Lead signing pass or correction. Reads, verification and test execution were read-only with respect to tracked source and official evidence. The Round-37 official evidence remains unchanged on disk: manifest SHA-256 509458cadcb7e2798ed15f5717040a58a632079d07c4ebec3f9a217a6c2c55c8/241612 bytes generated 2026-12-22T04:19:06Z inventoryUpdated 2026-12-22T04:37:33Z; audit SHA-256 53c53a3609a16cf638936aa9b49f9e730ecde787bc3611874deeac4c98bb0c7c/49668 bytes pass true audit_pass true schema_errors 0 errors [] warnings [] audited 75 owned 68 additive 7 archive_verify true objectCount 46 receiptReferenceCount 75 errors []; dispositions SHA-256 1819b05008b53e632980eb438b475256c5e55166fae3218a80474b34712fa71b/23765 bytes all four findings closed_verified_not_a_defect verdictsChanged false; nested runtime audit SHA-256 b1ff0961fd3be5f7babb6269ac327f7826a96a37a6f805096a13e3d8a0b2d967 pass true. Fresh author-only targeted hermetic pytest/node observations on this frozen tree, using /tmp scratch and PYTHONDONTWRITEBYTECODE=1, all exited 0: P_CONTRACT 204 passed, 1 warning in 11.25s; P_RUNTIME 69 passed, 1 warning in 176.67s (0:02:56); P_STATE 138 passed, 1 warning in 72.17s (0:01:12); P_CATALOG_EVIDENCE 251 passed, 1 warning in 287.05s (0:04:47); P_BOUNDARIES 20 passed, 1 warning in 97.20s (0:01:37); P_DOCS 154 passed, 1 warning in 94.69s (0:01:34); tracked Node suite over all 29 test files 557 passed, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 47726.986708. These are seven targeted author groups only, not an inventory of the full Python suite. Lead-observed final-suite results on the same frozen tracked HEAD, measured independently by the Lead and not author-run: Lead Node hermetic exited 0, tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 15640.251458, log /tmp/pact-lead-r37-final-node.log, 114663 bytes, SHA-256 d07bb16f83ba1c24e3086b2aa9307ced8fe6a3beeb53d46f7f9a68b9b25256e2; Lead full hermetic Python pytest exited 0, 1850 passed, 1 skipped, 1 warning in 1010.17s (0:16:50), log /tmp/pact-lead-r37-final-python.log, 3414 bytes/40 lines, SHA-256 67809024947c2037fbaef8c06b056e2079a4a702c83e2baca6a0debd26d9f8ee, rc file containing 0; raw warnings include startup pytest_asyncio PytestDeprecationWarning(s) plus one counted anyio PytestRemovedIn10Warning. The author did not rerun the full suite; these are Lead whole-suite observations, not GitHub CI results. Read-only strict verifier before signing: the Lead independently ran strict read-only verify-closure on the unsigned author candidate d5c6d73fa69a1477dccb5d11e79f0bb16922b4aba04610a5552857eb1fc5daa6 at 2026-12-22T05:10:30Z; it exited 0 with pass=true, ok=true, readOnly=true, reportSha256 equal to that candidate SHA, report_schema_pass=true, schema_audit_pass=true, action_checks_passed=true (31/31 actions), closure_rows_passed=41/41, closure_open_items=0; evidenceAudit pass=true, savedMatchesFresh=true, schemaErrors=0, warningCount=0, audited 75 receipts (68 owned + 7 additive), archive archive_verify=true, objectCount=46; frozen_mismatches=0 across 282 raw artifacts, 63 primary receipts and 3 pinned artifacts; receipts_final_code_hashes_match=true; receipts_final_host_matches_actual=true; host_binding_pass=true. The unsigned-candidate verifier capture was written outside the repository to /tmp/pact-lead-r37-unsigned-verify.json, SHA-256 df8695b31365124b0f96e9ee8202ce043b1cf05da5648014e0354470782e9793. After the Lead signed the excluded report bytes, the Lead re-ran the same strict read-only verifier on the final signed JSON and it again exited 0 with reportSha256 equal to the final signed JSON SHA-256; because embedding a report's own final digest would be self-referential, the final signed JSON SHA-256 and the post-signing verifier capture identity are recorded in the sibling signed Markdown and in the Lead session attestation, not in this JSON. Lead signing and correction edits changed excluded report bytes only, not official evidence, closure verdicts or the canonical product fingerprint. The report has 41 closure rows (32 closed_fixed, 4 closed_verified_not_a_defect, 5 closed_documented_external_limit), closure_open_items 0, 15 frozen verdict mappings and 31 verified actions bound to official receipts/artifacts and observed commands. Earlier excluded R36 report bytes, the withdrawn originally signed R37 excluded report bytes, the withdrawn first-corrected re-signed R37 excluded report bytes (JSON SHA-256 5a86d26ceffea6bde4a84de8ffb904021ea068d5aa630957258bb01061b6ec43; Markdown SHA-256 665445bdd2253eccfed5d87cc626d73d5575273a1ea4d18dd78ef5884335aec1), the withdrawn second corrected re-signed R37 excluded report bytes (JSON SHA-256 f5d2d961adf3b180da7c6ee92d6385ae92b3512d360a311b0f283f6a8166f9a7 / 153565 bytes; Markdown SHA-256 7ab6712185f67e67655f3477d2b959613b1f14197067e1044762c5b1a7386e2a / 116587 bytes), and the unsigned R37 author candidate bytes are historical only and are not current proof. Honest limits: the author ran targeted groups; the Lead whole-suite runs and strict verification are Lead observations, not GitHub CI, independent certification or merge approval. External limits EXT-F04/F05/F07/D08/EVIDENCE are documented boundaries not fixed claims. Independent technical certification and adversarial accuracy review of these corrected signed bytes are commissioned separately; their verdicts, CI status and merge authorization are not embedded or pre-filled here and belong in separate reports and explicit user authorization. Earlier technical certifications and adversarial accuracy reviews examined only withdrawn signed or interim re-signed bytes (including the technical PASS certification and adversarial accuracy FAIL review of the second corrected bytes), are not represented as approval of these final corrected bytes, and their findings prompted these corrections and re-signings.

## 8. Honest limitations and negative results

- **Installed host lacks a graceful forced-end channel on a denied pre-execute candidate (EXT-F05).** The fix supplies truthful guidance and versioned intent; the adapter does not inject unsupported host fields or claim the host ends the turn gracefully. This is proven by installed-contract inspection and real-worker/bridge receipts.
- **Optional jobs service (EXT-F04).** F-04's adapter derivation/diagnostic path is fixed and tested including absence and presence shapes. Whether a live PACT plugin context can reach the installed jobs service in every deployment was not observed as a live-host witness; service absence is surfaced, not hidden. No session-cron schema or fake empty result is invented.
- **Pinned multi-target patch contract (EXT-F07).** The mapper safely tracks the single-path oracle contract and rejects/does not pretend partial support for multi-target patches. The limitation is documented and proven rather than counted as fixed multi-target semantics.
- **validate_handoff inputs (EXT-D08).** Installed DSH exposes no SubagentStop control channel with the required final message/transcript/job/stop inputs. The observation surface discards them before the validator. The remediation closes the reporting defect by explicit documentation; it does not add a runtime warning channel that the host does not provide.
- **Unrecoverable historical script bytes (EXT-EVIDENCE).** Nine old frozen receipts referred to prior recorder revisions not retained in the new archive; the provenance receipt proves the limit without fabricating or upgrading evidence. New revisions are content-addressed before execution and new receipts bind retained bytes. Six old historical sets survive only as frozen references outside the archive; three are unretained.
- **F-08 transient visibility.** Cooperative PACT startups are serialized under the project-memory lock with exact-region protection, merge and readback. An uncooperative external writer racing between snapshot/restore could still observe a transient window; this is disclosed within the fixed cooperative-clobber remediation, not asserted away.
- **Bounded evidence-tooling semantics.** Archive guarantees are the narrow POSIX/macOS path below an intentionally followed caller prefix, not cross-file transactions or same-user-rename defenses. Read-only audits can report a writable/corrupt object without repairing it. Only the tested macOS/Python/Node/host configuration is claimed.
- **Report status.** Author targeted observations and Lead whole-suite observations are separately labelled in §3.1; Lead measurements are not author-run. The Lead first reviewed and signed these excluded bytes at 2026-12-22T05:13:38Z; those originally signed bytes were withdrawn after an independent adversarial accuracy review identified localized numeric receipt-description errors and imprecise raw-trace wording in excluded action summaries A05/A11/A14. The Lead corrected only excluded report summaries and attestation/status wording and re-signed at 2026-12-22T05:27:58Z; those first-corrected re-signed bytes were then withdrawn after fresh final technical certification and adversarial accuracy review found a residual active withdrawn-certificate verification sentence in §2 and imprecise raw-record wording in A14. The Lead corrected only excluded report wording and attestation/status items and re-signed the corrected JSON and Markdown at 2026-12-22T05:35:35Z. Those second corrected re-signed bytes were withdrawn after fresh adversarial accuracy review found a localized provenance misattribution in A28 (CLI SHA-256/byte size attributed to the host contract report instead of the official evidence manifest baseline.hostArtifact). The Lead corrected only excluded report wording (A28 provenance attribution, A05 duplicate-word phrasing and the Python-groups narrative wording) and attestation/status items, and re-signed the finally corrected JSON and Markdown at 2026-12-22T06:34:47Z. No GitHub CI result, independent reviewer approval, merge approval or universal host-parity claim is embedded here; independent signed-byte review is commissioned separately on these finally corrected bytes. Signing and correction are review workflow states, not a closure row or residual remediation task.

## 9. Independent review and Lead sign-off — bounded Lead attestation

**Current state: LEAD-REVIEWED, CORRECTED AND RE-SIGNED.** The Lead reviewed the excluded report authored by remediation-architect, signed its bounded technical attestation at **2026-12-22T05:13:38Z**, withdrew those originally signed bytes after an independent adversarial accuracy review found localized numeric receipt-description errors and imprecise raw-trace wording, corrected only the excluded report summaries and attestation/status wording, and re-signed at **2026-12-22T05:27:58Z**. Those first-corrected re-signed bytes were then withdrawn after fresh final technical certification and adversarial accuracy review found a residual active withdrawn-certificate sentence in §2 and imprecise raw-record wording in A14; the Lead corrected only the excluded report wording and attestation/status items and re-signed the corrected bytes at **2026-12-22T05:35:35Z**. Those second corrected re-signed bytes were then withdrawn after fresh adversarial accuracy review found a localized provenance misattribution in A28; the Lead corrected only excluded report wording (A28 provenance attribution, A05 duplicate-word phrasing and the Python-groups narrative wording) and attestation/status items and re-signed the finally corrected bytes at **2026-12-22T06:34:47Z**. This signature is not independent reviewer certification, GitHub CI, merge authorization or a claim that every installed-host behavior is equivalent; independent technical certification and adversarial signed-byte accuracy review are commissioned separately on these finally corrected signed bytes. Earlier review records concern withdrawn bytes only, not approval of these finally corrected bytes.

| Sign-off field | Lead entry |
| --- | --- |
| Independent review outcome | _Commissioned separately on these exact signed bytes; reviewer verdicts are not pre-filled or embedded here._ |
| Signed JSON SHA-256 / bytes | `97db823cc14c879fb44ad511791aeba009b47e090658d51f6e8405ac111c6914` / 154,844 bytes; strict read-only verify-closure at 2026-12-22T06:34:55Z exited 0 with `reportSha256` equal to this digest, `pass=true`, `ok=true`, `readOnly=true`, actions 31/31, rows 41/41, open items 0, frozen mismatches 0, errors []. Capture `/tmp/pact-lead-r37-final3-verify.json`, 17,361 bytes, SHA-256 `3a7b4ac4c39f7e395b84ee4243af810ab7d14f2bc2e72438d72486809610b822`. |
| Signed Markdown SHA-256 | Recorded in the separate Lead delivery attestation; a file cannot embed its own final digest without changing those bytes. |
| Lead bounded approval / signature | Lead reviewed the author candidate, independently ran the whole suites and strict read-only verifier, and attests the bounded technical closure record on frozen tracked HEAD `8c8c95529b369f353846b15f2041b95727793016`, canonical fingerprint `1ac3b116623064cb19d3db26331a6529a073e802e42ccc08f249efaff8e04695`/660, official audit SHA-256 `53c53a3609a16cf638936aa9b49f9e730ecde787bc3611874deeac4c98bb0c7c`. This is not merge authorization and does not upgrade external-limit verdicts. |
| Date (UTC) | 2026-12-22 |

---

Signed and re-signed by the Lead on excluded Round-37 closure artifacts produced from the frozen worktree. The originally signed excluded bytes (JSON `d266eb09…`, Markdown `7f3ee02d…`) were withdrawn after independent adversarial accuracy review found localized excluded-report measurement and wording errors; the first corrected re-signed bytes (JSON `5a86d26c…`, Markdown `665445bd…`) were then withdrawn after fresh final signed-byte certification and adversarial accuracy review found a residual active withdrawn-certificate verification sentence and imprecise raw-record wording; the second corrected re-signed bytes (JSON `f5d2d961…`, Markdown `7ab67121…`) were then withdrawn after fresh adversarial accuracy review found a localized provenance misattribution in A28. The finally corrected excluded report was re-signed at 2026-12-22T06:34:47Z. Earlier R36 signed bytes and the unsigned R37 author candidate `d5c6d73f…` / `c1f28d1c…` are withdrawn historical records, not current proof. Official evidence and tracked source were unchanged by signing or correction.
