# DSH Behavioral Parity Remediation — Round-38 Closure Report (Lead-Attested Signed Report)

**Status:** SIGNED LEAD-ATTESTED REPORT. **Generated (UTC):** 2026-12-22T08:32:33Z · **Lead reviewed, corrected and signed (UTC):** 2026-12-22T08:39:52Z
**Kind:** `dsh-parity-remediation-closure-report` · schema version 1 · closure_open_items 0 · closure_rows_total 41

> **Sign-off boundary.** This report was prepared by the remediation-architect teammate as an unsigned draft under explicit Round-38 authorization, then reviewed, corrected and signed by the Lead in excluded closure files only. It records the author's read-only inspections and fresh targeted hermetic test observations in §3 and the Lead-observed final suites in §3.1. The Lead's bounded attestation is not an independent reviewer verdict, not an independent technical certification, not a Round-38 GitHub CI result, and not merge or release authorization; §9 records that boundary. Fresh independent review is commissioned separately on the exact final signed bytes and its verdicts are recorded outside this report, not pre-filled. The sign-off block is not a remediation closure item.

## 1. Executive summary

All **41** closure register rows carry exactly one of the three authorized final statuses. `closure_open_items` is **0**. This is a bounded remediation closure statement, not a certification that every host behavior is equivalent.

| Final status | Rows | Meaning |
| --- | ---: | --- |
| `closed_fixed` | 32 | Product/reporting/tooling/test defect corrected and evidenced. |
| `closed_verified_not_a_defect` | 4 | Audit question reproduced; accounting or test dependency was already sound, so no defect verdict is manufactured. |
| `closed_documented_external_limit` | 5 | Reproducibly proven boundary of the installed host, upstream hook contract, or unrecoverable historical evidence; not claimed as a fixed product behavior. |
| **Total** | **41** | Exactly one status per row; no deferred or residual remediation statuses. |

The ten remediation-plan entries F-01 through F-10 are closed as product fixes. The 15 frozen `DIFFERENT_ACTIONABLE` verdicts map to remediation register rows in §6 without upgrading any frozen verdict. Eight shipped-documentation drift findings D1–D8 and eight truth corrections T-01–T-08 are fixed in tracked documentation/governance. Evidence-tooling/audit findings FCA-SCHEMA-01/AF-02, AF-01, AF-03–AF-06 and VERIFY-B-L8-PROVENANCE-01 are dispositioned; test hazards F1/F2 are closed. Five external-limit register rows record what the installed DSH host, pinned hook interface or historical evidence cannot provide and remain truthfully bounded.

### 1.1 Round-38 source and host identity

| Binding | Observed value |
| --- | --- |
| Frozen tracked HEAD | `81b8c7e2e969258da0562605cf88e554f34aaab7` |
| Canonical source fingerprint | `0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971` / 660 files |
| Plan controls | Plan Revision 41 Section 50; frozen Round-38 tracked tree; excluded reports authored unsigned by remediation-architect, then reviewed, corrected and signed by the Lead |
| Baseline recorded in official manifest | HEAD `81b8c7e2e969258da0562605cf88e554f34aaab7`; vendor `edfea49920a29789717c31c856e79e591fe76ab4`; PACT `4.9.5` |
| Harness / adapter | manifest framework `pact_harness 0.11.1`; tracked DSH adapter package version `0.12.0` |
| Installed DSH host | `0.3.0-rc.4`; ASAR SHA-256 `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314`, 246,219,346 bytes |
| Pinned hooks manifest | `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57` |
| Evidence audit SHA-256 bound by report | `dc9be2f59ffd45c83fad2b4f5f82aa713e3215ff75a990da7f357d6ae656c36e` |
| Final signed report JSON | SHA-256 `3d8cd035dad9a33b219d435de24821c1c171ee3c06ad79b2d28cdb94d0f6d1a4`, 156,321 bytes, mode 0600. The report is excluded from the canonical source fingerprint; its digest is recorded here in the Markdown report and in the delivery record. |

The official manifest records baseline `sourceTreeDirtyAtRun` = `true` and `sourceTreeStatusEntryCount` = 154 while its canonical source fingerprint covers 660 tracked source files. The official evidence namespace is excluded by declared prefix `docs/review/dsh-parity-remediation-2026-12-17/`; excluded closure paths are `docs/review/dsh-behavioral-parity-remediation-closure.md`, `docs/review/dsh-behavioral-parity-remediation-closure.json`. The strict verifier recomputes that canonical fingerprint while excluding declared evidence and closure-report paths; this is not a claim that the checkout was clean. Earlier report bytes are historical only and are never evidence for Round 38.

## 2. Scope, authority and method

- **Authored and signed scope:** only excluded root files `docs/review/dsh-behavioral-parity-remediation-closure.json` and `docs/review/dsh-behavioral-parity-remediation-closure.md`, installed mode 0600. remediation-architect authored the unsigned candidate and the Lead's review/correction/signature edits were confined to those same two files. No tracked source, test, vendor, verifier, official evidence aggregate, supplemental sidecar, or frozen-analysis file was edited by this author or during Lead signing.
- **Official evidence read-only:** Round-38 evidence under `docs/review/dsh-parity-remediation-2026-12-17/evidence` was measured read-only and never edited by this author. The prior frozen audit namespace was not rewritten.
- **Fresh author observations:** after teachback acceptance, the author ran the seven targeted hermetic groups in §3 from the frozen worktree with scratch `HOME`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`, `DSH_HOME` and `TMPDIR` under `/tmp`, `PYTHONDONTWRITEBYTECODE=1`, and `PYTHONPATH` pointing first to this worktree's `python/src`. Only actually exited-0 results are recorded.
- **Strict verification:** On the original unsigned author candidate (SHA-256 `7c8afd226202d49bd56f454dc8d60f2a382f12fa8089c33f379f67309ca0053b`, 153,879 bytes, now superseded and withdrawn), the Lead ran strict read-only verify-closure at 2026-12-22T08:37:49Z: exit code 0, pass=True, closure_open_items=0; the author also observed rc0 on its delivered candidate. After the Lead's excluded-only accuracy corrections to A08/A14 and signing edits, the final signed JSON SHA-256 `3d8cd035dad9a33b219d435de24821c1c171ee3c06ad79b2d28cdb94d0f6d1a4`, 156,321 bytes, was verified read-only at 2026-12-22T08:40:36Z: exit code 0, ok/pass/readOnly true, reportSha256 equal to this final signed digest, report_schema_pass true, schema_audit_pass true, 31/31 actions checked/passed, 41/41 closure rows checked/passed, closure_open_items=0, schema errors [], frozen_mismatches=0, receipts_final_code_hashes_match true, receipts_final_host_matches_actual true, host_binding_pass true. Lead capture `/tmp/pact-lead-r38-signed-verify.json`, 17,352 bytes, SHA-256 `d9ae3542c0b20b0f24615770d532a21b476966e811402910a9a2b254adece800`, records verifiedAtUtc 2026-12-22T08:40:36Z. This is bounded Lead verification, not independent certification.
- **Nothing inferred from silence:** Lead-observed final suites in §3.1 are explicitly attributed to the Lead and were not author-run. Author targeted observations in §3 remain attributed to the author. No Round-38 GitHub CI result, independent PHASE-4 reviewer verdict, independent certification or merge authorization is asserted by this signed report; prior-R37 CI provenance is attributed historical Lead observation only.

## 3. Fresh author-run verification (actual Round-38 observations)

| Label | CWD | Exit | Recorded observed tail |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |
| `P_DOCS` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 48.38s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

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

**Interpretation.** These are seven author-selected targeted groups, not the full test inventory. The Node command enumerates every tracked `adapters/dsh/test/*.test.js` file (29 files), with 557 tests executed. The six selected Python file lists enumerate 26 distinct tracked files (they are disjoint as files); source-module coverage across groups may overlap, and the targeted group totals are not an additive full-suite claim. No failed or superseded attempt is recorded as an accepted command.

### 3.1 Lead-observed final-suite results (not author-run)

On frozen Round-38 HEAD `81b8c7e2e969258da0562605cf88e554f34aaab7`, the Lead-observed final-suite results are recorded below. These are Lead-run observations supplied for the author draft, not author-run results; the author did not rerun them.

- **Lead-observed Node hermetic final suite (not author-run):** exited 0; tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0; duration_ms 17178.340875, elapsed about 18 seconds. Log `/tmp/pact-lead-r38-final-node.log`, 114,667 bytes / 3,377 lines, SHA-256 `4d6fadd029844f2458cdc0b105bd72917c42ed1bb71e0197df7269ad9103875d`, Node v26.13.1. This was supplied to the author and is not an author-run observation.
- **Lead-observed Python hermetic final suite (not author-run):** exited 0 / rc 0; wrapper elapsed 467 seconds; pytest summary "1851 passed, 1 skipped, 1 warning in 465.87s (0:07:45)". Measured census is 1852 collected = 1851 passed + 1 skipped; the pass count is 1851, not 1852. Physical log /tmp/pact-lead-r38-final-python.log, 3,413 bytes / 40 lines, SHA-256 5d63b61dd2f5c406a998fa7c9a9f8abae7357755ae3c70d6dd05afb78575533e. These facts were supplied to the author as Lead-observed and were not author-run. The one counted warning is third-party anyio PytestRemovedIn10Warning; raw startup also emits one uncounted pytest_asyncio PytestDeprecationWarning at lines 1-2/4 of the log. Earlier no-node Python attempt and malformed Node scratch attempt were invalid setup and discarded, not results.

The author did not run the full Python suite; the Lead-observed final-suite results above are attributed to the Lead and are not author-certified. The author draft made no Round-38 GitHub CI, independent-review, reviewer-verdict, merge or Lead-signature claim. This signed report adds only the Lead's bounded excluded-report attestation and asserts no Round-38 GitHub CI result, independent reviewer verdict or merge authorization.

## 4. Official Round-38 evidence identity

### 4.1 Aggregate artifacts

| Artifact | SHA-256 | Bytes / lines | Observed result |
| --- | --- | --- | --- |
| `manifest.json` | `302e36cca110473ef4d909c458e5a4a526112365e5a7dec9cf999343d28eb8b7` | 241,612 / 7,238 | schemaVersion 2; generated 2026-12-22T07:38:52Z; inventoryUpdated 2026-12-22T08:01:16Z; inventory count 75; digest `0b6fea1c508b2e42f03050a9fc4c5c28595b2527d4880693b89cdd5c818d7649`; generated owned 68 + additive 7 = total 75 |
| `audit.json` | `dc9be2f59ffd45c83fad2b4f5f82aa713e3215ff75a990da7f357d6ae656c36e` | 49,668 / 1,132 | schemaVersion 2; generated 2026-12-22T08:01:16Z; pass/audit_pass true/true; schema_errors 0; errors []; warnings []; warningCount 0; receiptsAudited 75 = owned 68 + additive 7; comparison {"divergence": 1, "match": 74}; manifestErrors [] |
| `dispositions.json` | `80bff55ae63b56d5ee53379e6185a4905ce41af3185c8778f515bccc182adbfe` | 23,765 / 524 | schemaVersion 1; generated 2026-12-22T08:01:21Z; findings 4, closed 4, verified not defect 4; verdictsChanged false; verdict dependency 0 |
| `provenance/ext-evidence.json` | `e862a5cb93ffca4e9b1ac686867343b91207e45ef704bbf72e6fb3ed0774d038` | 21,968 / 518 | schemaVersion 1; generated 2026-12-22T07:38:52Z; old receipts 9; affected old rows 5; archiveAbsent true; old verdicts upgraded 0; externalEvidenceClosure closed_documented_external_limit |
| `runtime-witnesses/audit.json` | `73b881b531b5b41c5cfcba9675b15017d569cdd61bb6a1e96fb52ec4e3e09e92` | 3,370 / 86 | schemaVersion 2; generated 2026-12-22T07:51:28Z; pass true; schema_errors 0; errors []; receiptsAudited 2; comparison {"match": 2}; nested archive objectCount 3 |
| `boundaries/host-contract-report.json` | `eae18981f870b2928bbcf538b9d141b7f8d1e37bf7cbbd6195793b92ccff9a85` | 308,132 / 2,416 | schemaVersion 1; timestampUtc 2026-12-22T07:49:00.531Z; installed host 0.3.0-rc.4 ASAR identity above; 70 checks across f04/f05/f07/d08, each section pass=true; the host report itself records no CLI digest; manifest.baseline.hostArtifact separately records installed CLI command `/usr/local/bin/dsh`, version `0.3.0-rc.4`, SHA-256 `40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb` / 699 bytes |

Recursive official evidence footprint measured read-only by the author: **228 regular files, 17,057,540 bytes, 83 directories including the evidence root, zero symlinks**. The outer archive audit reports **46 content-addressed objects**, all mode 0444, `hashMatchesName` true, `receiptReferenceCount` 75, `errors` [], total object bytes 2,168,768. Read-only verification of the archive is path-based and is not claimed as a concurrency-safe boundary.

The separate runtime-witness evidence root has 10 files / 1,397,227 bytes, inventory digest `8c92366eb65acb046c4b12d6f1770877f603cc5c20e97bd673098907b7fb57fb`; `separateEvidenceRoots` excludes it from the outer 75 receipt count and it reports its own nested audit above. Controlled synthetic/adapter-wire fixtures verify installed-contract behavior; they are not a live GUI, live-model, PTY or patch-execution demonstration.

### 4.2 Runtime, additive and boundary receipts

| Receipt | SHA-256 | Bytes / lines | Fresh observed comparison and scope |
| --- | --- | --- | --- |
| `EV-RUNTIME-F01-ARMS` | `9394fb8c9f3d006af5650fe16999db61bd6f6cfbe9b59bd2a4bd4fd5c346c625` | 404,761 / 9,447 | schemaVersion 2; 801 runtime predicates passed; all 27 arms matched pinned-hook expectations; window 2026-12-22T07:48:59Z to 2026-12-22T07:49:15Z |
| `EV-RUNTIME-D7-CALLS` | `5db5f876cd704eb1085bf9701fdca8de8c1b1dc1a9b5d2193e9f290d3652b3a1` | 193,620 / 2,554 | schemaVersion 2; 209 runtime predicates passed; enforce calls1-2 next, calls3-4 deny, calls5-6 deny+guidance; shadow all next with attributed v2 intent shadowed; structured intent/guidance diagnostics and validated origin attribution only, no claim of host graceful end; window 2026-12-22T07:49:15Z to 2026-12-22T07:49:16Z |
| `EV-AF01-ORIGINAL` | `c7915e6b274fbdbe67e5cabf747dc4562d83a163ee88b093e89f85614412a5fc` | 18,013 / 368 | schemaVersion 2; Original immutable probe raised AttributeError: 'NoneType' object has no attribute 'get' at scenarios_a.py:313 on controlled explicit forge None.; window 2026-12-22T07:48:36Z to 2026-12-22T07:48:36Z |
| `EV-AF01-RETRY` | `70b008b43fe0f13572937bb83a9af95c0fa267ce4e28b9b9db9ae2dddb92de97` | 18,461 / 411 | schemaVersion 2; Corrected fork returned explicit forge_absent typed not_applicable observation and typed timeout after bounded wait on controlled explicit forge=None; no exception or unhandled rejection.; window 2026-12-22T07:48:36Z to 2026-12-22T07:48:38Z |
| `EV-BOUND-F04` | `a1708006016ee58a8c809045ca321c931db68f338039f26f6fc27a9b7802776c` | 63,361 / 1,443 | schemaVersion 2; EV-BOUND-F04: fresh hashed boundary witness matched all 32 predicates; explicit external scope retained.; window 2026-12-22T07:48:58Z to 2026-12-22T07:49:05Z |
| `EV-BOUND-F05` | `85524ce6aaa57482ee2cf3109cf4221bc3cf38b80e3bf42fcaee7583877e9485` | 37,930 / 625 | schemaVersion 2; EV-BOUND-F05: fresh hashed boundary witness matched all 18 predicates; explicit external scope retained.; window 2026-12-22T07:48:58Z to 2026-12-22T07:49:05Z |
| `EV-BOUND-F07` | `60acbe77655cb41b973f2cca0304b2977e21a99349e14298cef4c43e44bc0f03` | 97,762 / 1,770 | schemaVersion 2; EV-BOUND-F07: fresh hashed boundary witness matched all 25 predicates; explicit external scope retained.; window 2026-12-22T07:48:58Z to 2026-12-22T07:49:05Z |
| `EV-BOUND-D08` | `672e8a4b4fb70a04a0845fb3c3e015e8e64f40044155b33576b1f04602ab184c` | 29,203 / 672 | schemaVersion 2; EV-BOUND-D08: fresh hashed boundary witness matched all 11 predicates; explicit external scope retained.; window 2026-12-22T07:48:58Z to 2026-12-22T07:49:05Z |
| `EV-BOUND-EVIDENCE` | `8c6bd62b3e9f324e3a7e48aab9128a0103970cead93a7f4f046280f908030f6e` | 34,455 / 701 | schemaVersion 2; EV-BOUND-EVIDENCE: fresh hashed boundary witness matched all 10 predicates; explicit external scope retained.; window 2026-12-22T07:48:58Z to 2026-12-22T07:49:05Z |

EV-AF01-ORIGINAL is the immutable original failure-lineage control: it reproduces the controlled explicit forge=None AttributeError at the frozen probe without changing frozen bytes. EV-AF01-RETRY is the corrected versioned fork and supersedes it; both attempts remain archived in lineage. It is controlled absence evidence, not observed installed-host readiness timing.

### 4.3 Supplemental claims snapshot (working-tree Round-38 provenance only, not authority)

`docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json` is a tracked-path supplementary snapshot modified in the working tree relative to HEAD and **not edited by this author**. Measured read-only actual working copy: SHA-256 `47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0`, 416,887 bytes / 870 lines, generated 2026-12-22T08:10:17.997Z, Plan Revision 41, run `final-round38-0aba5be1`, completeness `complete`, `codeBinding.verifiedAgainstCurrentFingerprint` true at HEAD `81b8c7e2e969258da0562605cf88e554f34aaab7` and canonical fingerprint `0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971` / 660, and records D1–D8 closed_fixed with `verdictChanged` false. It is supplementary provenance only, never an oracle, evidence-ref authority, eligibility certificate, tracked truth or closure authority; tracked governance and tests are authoritative. This supplemental snapshot is not a Round-38 test execution, CI result or verification authority; this report binds official Round-38 evidence identity and does not rely on the sidecar for any verdict or eligibility.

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

**Evidence and controls.** Official EV-RUNTIME-F01-ARMS SHA-256 9394fb8c9f3d006af5650fe16999db61bd6f6cfbe9b59bd2a4bd4fd5c346c625, schemaVersion2, comparison match, 801/801 predicates true across 27 arms (retireAfterPost 4, keepActiveAfterPostUntilNextAllowedCall 22, neverMintedAskCancel 1). Negative controls include non-affirmative terminal states, malformed/custom inputs, background launches, conflicting/unrelated/typed failures and known/unknown interruption. Real pinned merge_guard_pre/post and real Python worker: 4 immediate retirements, 22 retained active tokens with correct later allow/consume, 1 cancel/non-mint arm; legacy pre-fix normalizer discriminator retains token. Controlled rc.4-shaped fixtures only, not live GUI/tool/GitHub merge. Fresh author Round-38 contract204 passed, runtime69 passed, complete Node557 passed. D2 documentation/test alignment included A29.

#### F-02 — `closed_fixed` (A11, A12, A29)

**Before → fix / bounded outcome.** Before: DSH pre-execute could compute inject/notify directives without rendering them to the installed host, while normalized team_task_update could not express the pinned composite owner+dependency update. Fix: pure origin-aware decisions plus host delivery of admitted inject via exec.agent.inject and bounded notify warnings; refusal suppresses advisories; deny remains strict host deny, never deferContext; unsupported composite update is visibly refused without mutation; normalized service failures emit structured diagnostics.

**Evidence and controls.** A11/A12/A29 pure and real-wire tests plus fresh complete Node557 pass, including pre_advisories, lifecycle, approval, tool_catalog and turn_stop tests. Official D7 runtime fixture exercises attributed shadow/guidance diagnostics through real adapter wire/HarnessWorker/Python worker/pinned launcher. Inject delivery is advisory model-facing context only; notify is operator/developer warning, not a fabricated UI message or deferContext. All tracked claims/matrix rows aligned; no new host API or unsupported field is injected.

#### F-03 — `closed_fixed` (A06)

**Before → fix / bounded outcome.** Before: native skill calls with PACT pin/prune names did not reach pinned hook vocabulary. Fix: map only own native args.name pact-pin-memory/pact-prune-memory to PACT:pin-memory/PACT:prune-memory; strip client-forged args.skill; preserve unrelated names and types.

**Evidence and controls.** Fresh complete Node557 passed including tool_normalization/harvest_root; receipt EV-L5-005 real pinned writer oracle corroborates alias semantics and forged/absent/unrelated controls. Fresh contract204 passed for preserved adapter boundaries. No upstream hook edit.

#### F-04 — `closed_fixed` (A13, A28)

**Before → fix / bounded outcome.** Before: turn-stopping service lookup assumed optional jobs availability and did not fully bound invalid service results; background task projection could misreport stopping/ownership or silently hide absence. Fix: fail-safe ctx.get/try-catch resolution, bounded shape validation, caller-owned active filtering, installed kind/status mapping only for hook projection (stopping→running without mutating raw JobView), one-steer-per-turn guard, disposal cancellation and explicit structured JOBS_SERVICE_UNAVAILABLE on absent/throwing/rejecting/invalid/hanging service.

**Evidence and controls.** Fresh official EV-BOUND-F04 SHA-256 a1708006016ee58a8c809045ca321c931db68f338039f26f6fc27a9b7802776c, 63361 bytes, schemaVersion2 match, 32/32 predicates; real adapter wire plus real pinned worker controls installed-shaped optional service, absence, rejection, malformed list, hanging bounded list and caller filtering. Fresh author complete Node557 passed, boundaries 20 passed, runtime69 passed. Evidence is controlled fixture, not live PACT ctx reachability or live LLM steering; delivered warning is operator/developer logger.warn only, stronger user/model-visible warning F-ARCH-02 remains unmet external scope and is not promoted as delivered.

#### EXT-F04 — `closed_documented_external_limit` (A13, A28)

**Before → fix / bounded outcome.** External boundary attached to F-04: live installed plugin-context reachability of optional ctx.jobs and actual LLM response to steering were not directly observed. This is scope of the installed-shaped fixture, not an unfixed adapter action; absence/failure handling is fixed and tested in F-04.

**Evidence and controls.** EV-BOUND-F04 schemaVersion2 match32/32 explicitly records reachability and live LLM steering not observed and the service is injected as installed-shaped ctx.get('jobs') only through controlled real adapter/worker. Installed dsh-jobs contract is cited read-only from rc.4 ASAR. No claim of live steering success or fabricated session_crons; operator/developer warning limitation disclosed under F-04/A13.

#### F-05 — `closed_fixed` (A01, A02, A03, A04, A11, A14, A29)

**Before → fix / bounded outcome.** Before: pinned acceptance_stall_launcher emitted top-level continue:false/stopReason intent that v1 directives ignored. Fix: explicit strict envelope v2 with typed turn_stop, decoder recognizes top-level boolean continue=false plus bounded sanitized reason only, additive fold after refusals, capability negotiation fail-closed. Where a strict enforced deny already exists, emit visible PACT_TURN_STOP_GUIDANCE alongside it; never inject unsupported host fields or claim forced graceful end.

**Evidence and controls.** Official EV-RUNTIME-D7-CALLS SHA-256 5db5f876cd704eb1085bf9701fdca8de8c1b1dc1a9b5d2193e9f290d3652b3a1, schemaVersion2 match, 209/209 predicates true. Enforce calls1-2 next, calls3-4 strict deny without turn_stop, calls5-6 strict deny + v2 attributed turn_stop continue:false and guidance; shadow all six next with attributed intent shadowed only. Real adapter wire/HarnessWorker/Python worker/pinned launcher in controlled rc.4-shaped fixtures. Fresh author contract204 passed, runtime69 passed, Node557 passed, P_DOCS group 155 passed. EXT-F05 records the installed host's lack of graceful termination sink.

#### EXT-F05 — `closed_documented_external_limit` (A14, A28)

**Before → fix / bounded outcome.** Installed DSH PreToolDecision supports only allow/deny/cancel/ask; deny materializes a failed canonical result and concludeTurn is only for successful terminal results. The adapter therefore cannot turn a denied pre-execute call into a host-graceful end. Adapter fix is closed under F-05; this host API boundary is closed_documented_external_limit and explicitly warns the model/user through strict deny guidance.

**Evidence and controls.** EV-BOUND-F05 SHA-256 85524ce6aaa57482ee2cf3109cf4221bc3cf38b80e3bf42fcaee7583877e9485, schemaVersion2 match, 18/18 predicates; controlled canonical tool.pre through real adapter listener and real pinned worker validates strict deny reason/guidance, v2 attributed intent and structured warning, with negative controls on unsupported fields. D7 receipt independently confirms calls1-6. D7 gate remains shadow/blocked/ineligible, never upgraded to graceful-end enforcement. No live LLM/human obedience claimed.

#### F-06 — `closed_fixed` (A08, A09)

**Before → fix / bounded outcome.** Before: ralph/workflow were wrongly treated as canonical Agent subagent dispatch. Fix: preserve them as own raw tool names in their own catalog channel gated native_dispatch, emit matching event identities, keep Agent spawn policy separate, and bind alias/runtime/catalog conformance to a dated observed snapshot.

**Evidence and controls.** Fresh complete Node557 passed including tool_catalog/catalog_alias/event normalization; fresh catalog/evidence group251 passed including test_tool_catalog conformance. EV-L5-003 corroborates raw identity policy. ralph/workflow are catalog-declared raw dispatch channels, not fabricated canonical Agent calls.

#### F-07 — `closed_fixed` (A07, A09, A28)

**Before → fix / bounded outcome.** Before: apply_patch could bypass file-tracking because pinned hooks consume one canonical file_path while native apply_patch DTO offers one input string and may address multiple files. Fix: strict installed DTO admission and conservative single unambiguous Add/Update target reporting; refuse in enforce every multi-target, delete/move/copy/conflicting/malformed case before tracking with PATCH_TRACKING_LIMITED + split-file repair guidance and zero partial targets. Shadow/off receive honest mode-labelled warning only and never fake enforcement.

**Evidence and controls.** EV-BOUND-F07 SHA-256 60acbe77655cb41b973f2cca0304b2977e21a99349e14298cef4c43e44bc0f03 schemaVersion2 match, 25/25 predicates across single-target positive controls, multi-target/delete/move/rename/copy, conflicting/dual-key/forged path, wrong-type and shadow/off controls. Fresh author complete Node557 passed; boundaries 20 passed; catalog/evidence251 passed including alias contract. Controlled DTOs through real wire/worker only; no live patch executed. EXT-F07 documents pinned single-path limitation.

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

### 5.2 Evidence tooling, audit findings and test hazards

#### FCA-SCHEMA-01 / AF-02 — `closed_fixed` (A22)

**Before → fix / bounded outcome.** Before: frozen v1 receipts omitted required supersedes fields for four L7 receipts, used incomplete/imprecise environment/scope metadata, and audit pass was false. Fix: new versioned schema-v2 generator/auditor in new remediation namespace with explicit supersedes null/predecessors, factual child cwd, full forwarded whitelist and literal scope statements; archive lineage retained and frozen namespace never rewritten.

**Evidence and controls.** Official manifest SHA-256 302e36cca110473ef4d909c458e5a4a526112365e5a7dec9cf999343d28eb8b7/241612 bytes, generated2026-12-22T07:38:52Z inventoryUpdated 2026-12-22T08:01:16Z, inventory digest 0b6fea1c508b2e42f03050a9fc4c5c28595b2527d4880693b89cdd5c818d7649 count75. Audit SHA-256 dc9be2f59ffd45c83fad2b4f5f82aa713e3215ff75a990da7f357d6ae656c36e/49668 bytes pass=true audit_pass=true schema_errors0 errors[] warnings[] warningCount0 warningsDispositioned=true receiptsAudited75 manifestErrors[]; archive verification 46 objects/75 refs/errors[]. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27); boundaries exited 0: 20 passed, 1 warning in 53.58s.

#### AF-01 — `closed_fixed` (A15, A24)

**Before → fix / bounded outcome.** Before: evidence tooling had two independent defects: adapter forge readiness timer was invoked unawaited and could leak/unhandled-reject; frozen probe record_ok precedence raised AttributeError on controlled explicit forge absence. Fix: A15 awaited bounded typed readiness recording clearing timers/catching failures; A24 corrected versioned fork records explicit absent/timeout observation without changing frozen original bytes.

**Evidence and controls.** EV-AF01-ORIGINAL SHA-256 c7915e6b274fbdbe67e5cabf747dc4562d83a163ee88b093e89f85614412a5fc/18013 bytes match10 records the original immutable probe raising AttributeError at scenarios_a.py:313 under controlled forge=None, with frozen module interpreter binding to the executing driver runtime and frozen bytes unchanged. EV-AF01-RETRY SHA-256 70b008b43fe0f13572937bb83a9af95c0fa267ce4e28b9b9db9ae2dddb92de97/18461 bytes match12 supersedes original, explicit forge_absent/not_applicable typed bounded timeout. Controlled explicit forge=None evidence only, not live host timing. Fresh author complete Node 557 passed including forge_readiness; boundaries exited 0: 20 passed, 1 warning in 53.58s including probe regression and both AF01 receipts. This was evidence/probe tooling, not a DSH parity defect.

#### AF-03 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Audit question whether existing_test_result receipts improperly support accepted parity. Verified not a defect: IVR-L6-007 is corroboration only; 62 fresh deterministic results support its context and zero accepted non-UNKNOWN verdicts depend on existing test evidence.

**Evidence and controls.** Round-38 dispositions SHA-256 80bff55ae63b56d5ee53379e6185a4905ce41af3185c8778f515bccc182adbfe/23765 bytes, generated 2026-12-22T08:01:21Z: evidenceClassCounts existing_test_result1 fresh_deterministic_probe62, verdict_dependency_count0, flaggedDependencies[], verdictChanged false, closureStatus closed_verified_not_a_defect. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27), including audit/dispositions guards. No frozen verdict upgraded.

#### AF-04 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Catalog counts audited: 60 EQUIVALENT tool rows consist of 26 canonical-mapped and 34 raw-passthrough results; remaining raw categories are honestly separated rather than inflating parity. Verified not a defect in accounting or frozen verdicts.

**Evidence and controls.** Round-38 dispositions: rawCatalogRowCount64, equivalentToolRowCount60, canonicalMappedEquivalentCount26, rawPassthroughEquivalentCount34, unknownRawPassthroughCount2, actionableMismatchCount2; closure verified_not_a_defect and verdicts unchanged. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27) including conformance/tool catalog tests.

#### AF-05 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Audit of intentionally divergent receipts confirmed they are recorded as scope-limited intentional divergences with explicit rationale, not silently normalized or counted as EQUIVALENT. Verified not a defect.

**Evidence and controls.** Round-38 dispositions inventories intentionalDivergenceReceiptCount8 and preserves rationale per receipt; frozen verdicts and raw outputs unchanged. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27) including dispositions consistency checks.

#### AF-06 — `closed_verified_not_a_defect` (A27)

**Before → fix / bounded outcome.** Audit of nonzero-exit receipts confirmed the four are expected negative/keyless controls (for example doctor missing credentials), not unreported infrastructure failures. Verified not a defect.

**Evidence and controls.** Round-38 dispositions records nonzeroExitCount4, nonzeroReceiptCount4 and expected nonzero disposition; raw expected exit codes preserved without normalization. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27).

#### VERIFY-B-L8-PROVENANCE-01 — `closed_fixed` (A23)

**Before → fix / bounded outcome.** Before: nine receipts referenced earlier record.mjs revisions whose bytes were not archived, so provenance could not be reproduced. Fix: content-addressed execution-script archive stores every newly executed revision before run read-only; receipts bind retained bytes and final recorder. New tooling closed_fixed; unrecoverable external historical bytes are separately EXT-EVIDENCE.

**Evidence and controls.** Final audit archiveVerification verifiedAt2026-12-22T08:01:16Z: archive_verify true, 46 content-addressed objects all mode0444/readOnly/hashMatchesName true totalling2,168,768 bytes, receiptReferenceCount75, errors[]. Audit object total collection above. Final retained L8 recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975; fresh EV-L8-015..019 bind archived recorder revisions. Provenance file SHA-256 e862a5cb93ffca4e9b1ac686867343b91207e45ef704bbf72e6fb3ed0774d038/21968 bytes. R34 archive docstring correction does not change executable behavior. Fresh catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27); boundaries exited 0: 20 passed, 1 warning in 53.58s, including EV-BOUND-EVIDENCE.

#### EXT-EVIDENCE — `closed_documented_external_limit` (A23, A28)

**Before → fix / bounded outcome.** Nine old frozen L8 receipts referenced declared script hashes absent from the new content-addressed archive. Six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive; three are not retained. Missing bytes cannot be fabricated or retroactively archived; old verdicts are never upgraded. Proven with new tooling and recorded as closed_documented_external_limit.

**Evidence and controls.** provenance/ext-evidence.json SHA-256 e862a5cb93ffca4e9b1ac686867343b91207e45ef704bbf72e6fb3ed0774d038/21968 bytes, generated2026-12-22T07:38:52Z: frozenCommit98959a6f2682f71ee35c705dddbdfed29d3964b3, frozen_unchanged true, oldReceiptCount9, affectedOldRowCount5 (TASK-01-mirror-write-through,TASK-02-metadata-merge,LIF-01-stop-agent-taskstop,LIF-02-wake-ledger,LIF-03-adoption-reconcile), oldVerdictsUpgraded0, externalEvidenceClosure closed_documented_external_limit. EV-BOUND-EVIDENCE SHA-256 8c6bd62b3e9f324e3a7e48aab9128a0103970cead93a7f4f046280f908030f6e/34455 bytes match10 includes negative controls for nonexistent/fabricated old bytes and retained references not mislabeled as old receipt bytes. This is a transparent proven evidence limit, not an unfixed remediation action.

#### F1 — `closed_fixed` (A25)

**Before → fix / bounded outcome.** Before: test_doctor_github test_a_post_auth_timeout_is_unreachable relied on0.2s timeout against cold gh exec around0.28s, so correct product behavior could be flaky. Test now controls clock/subprocess boundary deterministically, keeps production timeout unchanged and separately asserts fast-success plus timeout returns typed unreachable rather than raising.

**Evidence and controls.** Fresh author Round-38 state group observed exit0 138 passed, 1 warning in 31.31s including test_doctor_github.py. Positive/negative branches retained; no production timeout weakened.

#### F2 — `closed_fixed` (A26)

**Before → fix / bounded outcome.** Before: test_the_unsupported_warning_reaches_the_doctor patched DSH_HOME but read live PACT activation state under real home, so host state could leak into assertions. Test now isolates all relevant HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR roots and seeds a hostile decoy live record proving isolation.

**Evidence and controls.** Fresh author Round-38 state group observed exit0 138 passed, 1 warning in 31.31s including test_event_coverage.py. Hostile decoy cannot affect measured T2/registration/warning counts.

### 5.3 Shipped documentation-claim drift D1–D8

#### D1 — `closed_fixed` (A29)

**Before → fix.** Claim drift: event.tool.fail honestLimit said only host isError reached the hook. Corrected claim-matrix to the actual typed frame tool.error={message,is_interrupt}, with bounded message and fail-closed interruption classification. Verdict stays DIFFERENT_ACTIONABLE with runtime-backed documented closure.

**Evidence.** Tracked docs/conformance/claim-matrix.json and witness bindings updated. The working-tree Round-38 supplemental snapshot claims/claim-corrections.json has SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0, 416887 bytes, generated 2026-12-22T08:10:17.997Z, Plan Revision 41, run final-round38-0aba5be1, completeness complete, codeBinding verifiedAgainstCurrentFingerprint true at HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7 and canonical fingerprint 0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971/660, and records D1–D8 closed_fixed with verdictChanged false. It is supplementary provenance only, never an oracle, evidenceRef authority, eligibility certificate or closure authority; tracked docs/governance/tests are authoritative and the author did not edit the sidecar. Fresh author hermetic P_DOCS six-module group on the frozen R38 tree exited 0: 155 passed, 1 warning in 48.38s, including test_claim_matrix/test_docs_claims.

#### D2 — `closed_fixed` (A29)

**Before → fix.** Claim drift/eligibility governance: merge_guard_pre actual enforced/proven mode persists, but promotion eligibility is a static human-maintained declaration justified only by exact current official F01 arm match on frozen source. Matrix/README/tests updated to current Round-38 receipt; old evidence confers no eligibility. Other modes unchanged.

**Evidence.** Round-38 EV-RUNTIME-F01-ARMS SHA-256 9394fb8c9f3d006af5650fe16999db61bd6f6cfbe9b59bd2a4bd4fd5c346c625, schemaVersion2, comparison match, 801/801 predicates true across 27 arms on exact canonical fingerprint 0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971/660 at HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7. gate-matrix and render-tested tables, witness bindings/current supplemental provenance/tests updated. Fresh author docs-truth group exited0: 155 passed, 1 warning in 48.38s. No automatic certification or policy mode changed.

#### D3 — `closed_fixed` (A29)

**Before → fix.** Claim drift: wait_filler_gate description was narrowed to deterministic-core parity actually probed, explicit host/policy/fault/doctor evidence blockers and low-priority rationale; remains shadow/blocked/ineligible rather than implying general parity.

**Evidence.** gate-matrix.json and rendered DSH documentation updated consistently; fresh author P_DOCS group 155 passed including test_gate_matrix and docs evidence ledger. Frozen verdict/mode/eligibility not upgraded.

#### D4 — `closed_fixed` (A29)

**Before → fix.** Claim drift: worktree_guard separates conditional deterministic hook parity when PACT_WORKTREE_PATH is present from installed-host activation reachability, which remains UNKNOWN; retains shadow/ineligible and UNVERIFIED-1 rather than claiming active host coverage.

**Evidence.** gate-matrix.json and rendered table/docs updated; fresh author P_DOCS group 155 passed. This is closure of a docs overclaim, not a product runtime change or upgrade of frozen UNKNOWN.

#### D5 — `closed_fixed` (A29)

**Before → fix.** Claim drift: dispatch_gate raw read list no longer claims team_name exists on agent.spawn.pre; actual pinned gate reads subagent_type/name/prompt and resolves session team/registered names/assigned tasks from scratch context and team config. Documentation/matrix aligned to that payload/resolver split.

**Evidence.** gate-matrix.json, rendered docs and tests aligned; the current working-tree Round-38 supplemental sidecar (SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0, 416887 bytes, generated 2026-12-22T08:10:17.997Z, Plan Revision 41, run final-round38-0aba5be1) records D5 closed_fixed with verdictChanged false, but is supplementary provenance only and confers no authority; tracked docs/tests are authoritative. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 48.38s, including tests pinning matrix rendering. No new host fields fabricated.

#### D6 — `closed_fixed` (A29)

**Before → fix.** Claim drift: handoff_ordering_gate raw composite owner+addBlockedBy is not expressible through normalized DSH team_task_update; raw variety-deny branch cannot fire from normalized frames. Docs now record this honestly; independent F-02 host fix visibly refuses unsupported composite update without mutation and renders inject diagnostics where supported.

**Evidence.** gate-matrix.json/docs and tests aligned; the current working-tree Round-38 supplemental sidecar (SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0, 416887 bytes, generated 2026-12-22T08:10:17.997Z, Plan Revision 41, run final-round38-0aba5be1) records D6 closed_fixed with verdictChanged false, but is supplementary provenance only and not authoritative; tracked docs/tests govern. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 48.38s, and real-wire F-02 verification is covered by the fresh author Node suite including turn_stop/turn_stopping/pre_advisories. Frozen gate mode/verdict unchanged; no false claim raw hook parity.

#### D7 — `closed_fixed` (A29)

**Before → fix.** Claim drift: acceptance_stall_launcher witness refreshed from stale Claude-only evidence to fresh deterministic real adapter bridge calls1-6 with pinned v4.9.5 launcher. Documentation records enforce thresholds and v2 attributed intent/guidance, shadow all-next diagnostics only, installed host graceful end external, gate shadow/ineligible.

**Evidence.** Official Round-38 EV-RUNTIME-D7-CALLS SHA-256 5db5f876cd704eb1085bf9701fdca8de8c1b1dc1a9b5d2193e9f290d3652b3a1 schemaVersion 2 match 209/209 predicates. Matrix/README/plan synchronized; the current working-tree Round-38 supplemental sidecar (SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0, generated 2026-12-22T08:10:17.997Z, Plan Revision 41) is supplementary provenance only, records D7 closed_fixed with verdictChanged false and confers no authority beyond tracked docs/tests. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 48.38s; official boundary receipt EV-BOUND-F05 is retained. No frozen verdict promoted and no claim shadow enforces.

#### D8 — `closed_fixed` (A29)

**Before → fix.** Claim drift/docs accuracy: validate_handoff unsupported DSH inputs/capability declared as explicit product-scope row citing docs, while keeping bounded verdict shadow/ineligible; no DSH SubagentStop control channel exists and observe-only subagent/end forwards no required transcript/final-message/job fields. Runtime warning is not claimed; external boundary in EXT-D08.

**Evidence.** docs/platforms/unsupported.md product-scope row, docs/platforms/dsh.md matrix and test_docs_unsupported/test_claim_matrix updated; the current working-tree Round-38 supplemental sidecar (SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0, 416887 bytes, generated 2026-12-22T08:10:17.997Z, Plan Revision 41, run final-round38-0aba5be1) notes D8 closed_fixed with verdictChanged false but is supplementary provenance only and not authoritative; tracked docs/tests govern. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 48.38s, including exact availability/literal citation guards. EV-BOUND-D08 receipt confirms docs-only visibility and discarded inputs; verdict unchanged.

### 5.4 Documentation truth T-01–T-08 and installed-host document boundary EXT-D08

#### T-01 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** README release status corrected: v0.11.1 is current released version with GitHub release artifacts and PyPI verified. Absorbed pinned PACT v4.9.5 is not released and not claimed verified as a release; prior README broad published/M0-M6 wording superseded while historical release evidence remains accurately scoped.

**Evidence.** README/docs roadmap/absorb architecture/CHANGELOG history aligned; fresh author author P_DOCS group 155 passed including test_docs_claims/test_docs_evidence_ledger.

#### T-02 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Latency figures labeled prominently historical PACT v4.8.36 measurements (4.1-4.8s first run, 201-380ms steady, 28-31ms warm, recorded2026-12-03 when five PreToolUse hooks existed; six since v4.9.4 acceptance_stall_launcher). Not presented as current v4.9.5 or DSH0.3.0-rc.4 performance.

**Evidence.** README inline historical label and docs/latency.md prominent qualification; fresh author P_DOCS group 155 passed including docs claims/ledger checks. No new latency measurement invented.

#### T-03 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Catalog evidence profile preserved as dated observed snapshot dshVersion0.2.2-rc.5/profile pact/agentPreset null/captureScope sdk-bindings at2026-12-02. Veto-capable count scoped to that capture (2 of14 historical gate/policy rows) rather than falsely claiming current15-row coverage; doctor old-version wording visibly dated.

**Evidence.** claim-matrix/profile/catalog-tests aligned to committed observed snapshot without fake restamp; fresh author P_DOCS group 155 passed and catalog conformance tests251 passed. Current independent runtime source/fingerprint is separately stated.

#### T-04 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** UNASSESSED raw catalog observations kept explicitly scoped as warning, not parity or release guarantees; roadmap catalog caveat retained.

**Evidence.** docs/platforms/dsh.md and roadmap text reconciled; fresh author P_DOCS group 155 passed. No verdict silently upgraded.

#### T-05 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Release evidence scope corrected: CHANGELOG v0.11.1 evidence verified on upstream PACT v4.9.4; pinned v4.9.5 absorbed but unreleased, so v0.11.1 is never cited as v4.9.5 release-parity proof. RELEASED_PIN_VERSIONS history remains accurate.

**Evidence.** CHANGELOG/roadmap/absorb-upstream-v4.9.5 docs/harness pin aligned; fresh author P_DOCS group 155 passed including truth ledger guards.

#### T-06 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Roadmap generic/MCP tier row corrected to agree with Tier0 implemented / Tier1 planned truth, matching G-17/plan; no T1 implementation implied.

**Evidence.** docs/roadmap.md amended and tier tests reconciled; fresh author P_DOCS group 155 passed including test_tier_declarations.

#### T-07 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Count claims scoped and dated: current matrix has15 rows (13 gates+2 policies;14 historical); G-03 fresh test enumerates35 registrations with doctor reporting34 reachable/1 declared unsupported on13 manifest event names (earlier34/33 historical); v0.10.0 recorded36 lifecycle checks/0 failures is historical, not fresh v4.9.5 tree count; G-41 historical35 lane checks retained as history.

**Evidence.** README/roadmap/dsh docs updated with measured/dated labels; CHANGELOG historical entries preserved. Fresh author P_DOCS group 155 passed including docs claims/evidence ledger. No new counts invented.

#### T-08 — `closed_fixed` (A30)

**Before → fix / bounded outcome.** Release publication wording made exact: v0.11.1 PyPI verified and GitHub release artifacts present; npm publish job succeeded but registry propagation recorded as awaiting confirmation at close-out, not claimed independently verified.

**Evidence.** README/CHANGELOG release wording reconciled without upgrading registry state; fresh author P_DOCS group 155 passed including test_docs_claims. Fresh authorized registry check is not fabricated.

#### EXT-D08 — `closed_documented_external_limit` (A28, A29)

**Before → fix / bounded outcome.** Installed DSH has no Claude-Code SubagentStop hook-control channel exposing transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. Observe-only Cordis subagent/end carries a distinct provider payload; validate_handoff cannot receive these inputs and adapter forwards only provider/stopReason, discarding the rest. Docs visibility only, no runtime warning. Closed as documented external product boundary; reporting defect D8 is separately fixed.

**Evidence.** EV-BOUND-D08 SHA-256 672e8a4b4fb70a04a0845fb3c3e015e8e64f40044155b33576b1f04602ab184c/29203 bytes schemaVersion2 match11/11 predicates validates installed rc.4 ASAR absence/observe-only shape and real-worker discarded inputs, with negative controls type mutation/token scan. Fresh boundaries exited 0: 20 passed, 1 warning in 53.58s; fresh P_DOCS group exited 0: 155 passed, 1 warning in 48.38s. Docs-only visibility limitation disclosed; no fake Capability enum or runtime diagnostic claimed.

**Engineering reading notes.** F-01 keeps genuine host errors and installed-tool normalization bounded and synchronous where required while closing probe/tooling defects; fresh contract, runtime and complete Node groups cover the paths. F-02 renders additive directives rather than misusing a pre-tool veto or successful-result channel. F-03 enumerates only documented hook-owned pin/prune aliases; raw oracle bytes are not rewritten. F-04 resolves optional host services fail-safely and emits a structured operator/developer logger.warn diagnostic for absence; it never manufactures an empty successful check. F-05 adds a versioned discriminating turn-stop directive and capability negotiation; it does not pass unsupported properties into the strict host schema. F-06 preserves distinct raw tool identities instead of pretending dispatch tools are generic Agent. F-07 safely tracks the pinned single-path interface and states the multi-target boundary. F-08 binds the pinned resolver and serializes/restores only the PACT-owned project-memory region coherently under lock, with transient external-writer visibility disclosed inside the fixed cooperative-clobber item. F-09/F-10/L10-ADJ-01 harden path confinement, state ownership/permissions and team names without claiming a parity verdict changed.

**Integrity limits carried with evidence dispositions.** The archive writer's guarantee is deliberately narrow: its first generator normalization pass validates the whole sorted scripts set read-only before any chmod, without inspecting or requiring initial mode 0444; only after whole-set success does a freshly reopened and revalidated sequential second pass fchmod the verified opened descriptor to 0444, with postchecks verifying exact mode. Exceptions are nonexhaustive and mixed: checked stat/open wrappers produce cause-chained ValueError, while direct descriptor operations may surface raw OSError; both fail closed. Normalization is generator-only, sequential and nontransactional, may leave partial progress and has no rollback. Read-only verify/audit is path-based and not concurrency-safe. AF-03–AF-06 reproduce sound accounting/dependency controls and are closed as verified not defects, not rewritten as parity improvements. Only four AF-06 nonzero exits are expected negative controls. F1/F2 change tests only, preserving production timeout and hostile-home isolation.

Documentation corrections do not upgrade frozen verdicts or create runtime capabilities. D4/D7/D8 and corresponding gates stay within their recorded scoped verdicts. T-01–T-08 correct shipped statements and preserve dated historical CHANGELOG/roadmap measurements. The current working-tree Round-38 supplemental claims snapshot (SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0) is supplementary provenance only, not an authority, oracle or eligibility certificate; tracked docs/governance/tests govern. The Round-38 source change includes a test-only project-memory fixture portability repair and bounded truth reconciliation recorded by the controlling tracked Plan Revision 41 Section 50, with production behavior unchanged; this author asserts no GitHub CI pass, final R38 fingerprint or post-emission final tracked status.
## 6. Frozen verdict crosswalk — all 15 DIFFERENT_ACTIONABLE rows

Each row below is a frozen remediation target, not a newly asserted verdict or an upgrade. `relatedRowIds` records additional register links without double-counting closure rows. Frozen UNKNOWN, EQUIVALENT and EBDM verdicts are not silently changed; the frozen files remain immutable historical evidence.

| Frozen actionable row ID | Primary closure row | Related closure rows |
| --- | --- | --- |
| `EVT-tool.fail` | `F-01` | — |
| `GATE-merge_guard_pre` | `F-01` | `D2` |
| `GATE-dispatch_gate` | `F-02` | — |
| `GATE-task_claim_gate` | `F-02` | — |
| `GATE-handoff_ordering_gate` | `F-02` | — |
| `GATE-stop_background_gate` | `F-04` | `EXT-F04` |
| `GATE-acceptance_stall_launcher` | `F-05` | `EXT-F05` |
| `HOOK-merge_guard_post` | `F-01` | — |
| `HOOK-pin_marker_writer` | `F-03` | — |
| `TOOL-ralph` | `F-06` | — |
| `TOOL-workflow` | `F-06` | — |
| `BYPASS-UNCATALOGED-ALIAS` | `F-07` | `EXT-F07` |
| `STATE-PROJECT-MEMORY` | `F-08` | — |
| `NFR-01-state-permissions` | `F-10` | — |
| `NFR-02-path-symlink-boundaries` | `F-09` | — |

## 7. Verified execution action registry — A01 through A31

All 31 actions are recorded with status `verified`; 30 are linked from closure rows and A31 is the cross-cutting final closure verification/delivery action. Evidence refs identify direct receipt IDs or canonical repository-relative artifacts validated by the strict verifier. Every listed command is an author-observed fresh Round-38 hermetic targeted group or nested author verification group that exited 0; the Lead-observed Node and Python full suites are attributed separately in §3.1 and are not misrepresented as author-run. Commands below are evidence bindings, not a claim that every artifact was changed in the final round.


### A01 — `verified`

Added the explicit envelope capability/version surface: public contract envelope version 2 is emitted only for typed turn_stop directives; turn_stop requires continue=false and a bounded sanitized stop_reason. Existing version-1 strictness is retained, and directive/envelope capabilities are advertised to the worker client so older consumers cannot silently receive or accept a v2 intent.

**Evidence refs.** artifact python/src/pact_harness/contract/directives.py; artifact python/src/pact_harness/contract/codec.py; artifact python/src/pact_harness/contract/__init__.py; artifact python/tests/test_turn_stop_contract.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A02 — `verified`

The pure hook-output decoder now recognizes only a top-level boolean continue=false with a bounded sanitized stopReason and emits typed turn_stop in addition to any ordinary refusal. stopReason alone, continue=true and non-boolean continue do not stop; AST payload-extraction coverage is extended to the new top-level sites and limits.

**Evidence refs.** artifact python/src/pact_harness/runtime/decode.py; artifact python/tests/test_decode.py; artifact python/tests/test_turn_stop_decoder.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |

### A03 — `verified`

The pure engine folds typed turn_stop as additive intent after ordinary refusals, preserving deny ordering and origin attribution without turning it into a new veto-capable decision. It emits strict v2 only when turn_stop is present; ordinary envelopes remain v1.

**Evidence refs.** artifact python/src/pact_harness/engine.py; artifact python/tests/test_engine.py; artifact python/tests/test_turn_stop_engine.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A04 — `verified`

The Python worker advertises supported envelope versions and the turn_stop directive capability. The JS worker negotiates v2, fails closed with explicit typed capability errors for missing or skewed capabilities instead of silently dropping intent, and the adapter package declares version 0.12.0 in this delivery tree.

**Evidence refs.** artifact python/src/pact_harness/runtime/warm.py; artifact adapters/dsh/lib/worker.js; artifact adapters/dsh/package.json; artifact python/tests/test_worker_capability.py; artifact adapters/dsh/test/turn_stop.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

### A05 — `verified`

DSH foreground/result normalization now uses descriptor-only raw admission: only original ordinary plain records with own enumerable string-key data descriptors (and dense ordinary arrays where consumed) are traversed; getters are never invoked and custom prototypes, symbols, non-enumerable fields, proxies and exotics are refused. Affirmative plain foreground success normalizes to flat Bash stdout/stderr/interrupted=false while uncertain terminal states remain conservatively wrapped; failure of raw admission cannot impersonate omitted input or mint/consume a merge token. Fresh official Round-38 EV-RUNTIME-F01-ARMS is schemaVersion 2, comparison match, SHA-256 9394fb8c9f3d006af5650fe16999db61bd6f6cfbe9b59bd2a4bd4fd5c346c625, 404761 bytes / 9447 lines, 801/801 predicates true across 27 arms: retireAfterPost=4, keepActiveAfterPostUntilNextAllowedCall=22, neverMintedAskCancelDoNotMint=1. Controls are five positive and twenty-four negative narrative notes, not extra arms; 801 predicates comprise 774 arm-scoped plus 25 legacy-control and 2 structure predicates. The receipt is controlled rc.4-shaped fixtures through real adapter wire/worker/pinned hooks, not a live GUI or live host tool invocation. Fresh author Round-38 contract group: 204 passed; runtime group: 69 passed; complete Node557 passed, zero fail/cancelled/skipped/todo.

**Evidence refs.** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/wire.test.js; receipt EV-RUNTIME-F01-ARMS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A06 — `verified`

Canonical Skill normalization maps only an own native args.name of pact-pin-memory or pact-prune-memory to the pinned hook vocabulary PACT:pin-memory or PACT:prune-memory. A client-forged args.skill is removed as untrusted and never wins; unrelated names/types are untouched, and the real pinned writer-oracle controls corroborate the mapping (EV-L5-005).

**Evidence refs.** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; receipt EV-L5-005

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |

### A07 — `verified`

apply_patch reporting is closed as a truthful single-target tracking fix over the pinned single-path hook contract. Descriptor-only raw admission and a strict installed-only native DTO own-key gate accept input:string plus optional non-addressing sandbox_permissions/justification strings; conflicts, legacy/forged addressing keys or extra own keys fail visibly. A conservative canonical recognizer maps only one unambiguous Add File or Update File target to args.file_path. In enforce mode every limited or malformed installed DTO returns strict deny PATCH_TRACKING_LIMITED with explicit split-into-single-Add/Update guidance before worker/ask and logs one structured warning, with raw native args untouched and zero partial tracked targets. In shadow/off no refusal is fabricated: raw args remain unchanged, zero partial tracking occurs and an honest mode-labelled warning is logged. Fresh EV-BOUND-F07 is match, SHA-256 60acbe77655cb41b973f2cca0304b2977e21a99349e14298cef4c43e44bc0f03, 97762 bytes, 25/25 predicates, with positive and negative controls over installed-shaped synthetic DTOs; this evidence does not execute a patch.

**Evidence refs.** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/apply_patch_oracle.test.js; artifact adapters/dsh/test/catalog_alias.test.js; receipt EV-BOUND-F07

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |

### A08 — `verified`

Installed-authoritative event projections preserve ralph and workflow as their own raw tool/event identities in their dispatch channel and keep canonical Agent spawn semantics separate. tool.fail maps to typed tool.error {message,is_interrupt}. The structured adapter classification is tri-state: is_interrupt is true when exec.signal.aborted === true, when error.info.name is 'AbortError', or when error.info.code is the installed code 'ABORTED' or 'ABORTED_BEFORE_DISPATCH' (the installed constants are ABORTED and ABORTED_BEFORE_DISPATCH, without a TOOL_ prefix); it is false when exec.signal is explicitly non-null with aborted === false or when error.info is an object with a non-empty string name or code that did not match; otherwise unknown or malformed evidence yields is_interrupt: null in the structured event. The Python legacy frame preserves a boolean is_interrupt and fails closed to true for a missing or non-boolean (including structured null) value, so an unknown failure does not retire a possibly-interrupted merge token. The canonical raw error contract remains untouched. Fresh official Round-38 EV-RUNTIME-F01-ARMS (SHA-256 9394fb8c9f3d006af5650fe16999db61bd6f6cfbe9b59bd2a4bd4fd5c346c625) is schemaVersion 2 match with all 27 arms, 801/801 predicates true, bound to frozen fingerprint 0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971 over 660 files at tracked HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7. Fresh author contract: 204 passed; runtime: 69 passed; complete Node557 passed.

**Evidence refs.** artifact adapters/dsh/lib/events.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/event_coverage.test.js; receipt EV-RUNTIME-F01-ARMS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A09 — `verified`

The tool catalog explicitly declares runtime-validated aliases (apply_patch, pwsh, str_replace_editor) and records ralph/workflow as own raw names in the tool channel gated native_dispatch rather than pretending they are canonical Agent dispatch. Conformance checks runtime/event/catalog equality, alias admission and the dated observed SDK-binding snapshot. Fresh author complete Node557 passed; catalog/evidence pytest: 251 passed.

**Evidence refs.** artifact adapters/dsh/lib/tool-catalog.json; artifact python/src/pact_harness/conformance/catalog.py; artifact adapters/dsh/test/catalog_alias.test.js; artifact python/tests/test_tool_catalog.py; receipt EV-L5-003

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). |

### A10 — `verified`

The Python DSH legacy hook frame flattens a structured error to its message string for pinned hook consumption and carries typed is_interrupt fail-closed when unknown, while the structured event contract remains separately typed. Fresh author contract group: 204 passed; runtime group: 69 passed.

**Evidence refs.** artifact python/src/pact_harness/adapters/dsh.py; artifact python/tests/test_dsh_legacy_frame.py; artifact python/tests/test_dsh_adapter.py; receipt EV-RUNTIME-F01-ARMS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A11 — `verified`

The pure decisions projection evaluates independent per-origin enforce/shadow/off/unattributed turn_stop intent ahead of block policy. Only a validated raw origin gate is authority; rendered hook/gate/reason diagnostics are sanitized and bounded. Enforced origin contributes stop guidance only alongside an existing enforced strict deny; shadow/off never fabricate or enforce, and missing/unattributed origin never suppresses an enforced block. Fresh official Round-38 EV-RUNTIME-D7-CALLS SHA-256 5db5f876cd704eb1085bf9701fdca8de8c1b1dc1a9b5d2193e9f290d3652b3a1, 193620 bytes / 2554 lines, schemaVersion 2 match, 209/209 predicates true, calls 1-6 in enforce and shadow through real adapter wire/HarnessWorker/Python worker/pinned launcher. Enforce: next,next,deny,deny,deny with guidance,deny with guidance; shadow: next for all six with attributed shadows only. The receipt asserts validated structured diagnostics/guidance, never host graceful ending. Fresh author complete Node557 passed; runtime: 69 passed.

**Evidence refs.** artifact adapters/dsh/lib/decisions.js; artifact adapters/dsh/test/turn_stop.test.js; artifact adapters/dsh/test/pre_advisories.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A12 — `verified`

Pre-execute admitted inject directives render once in order through exec.agent.inject; notify remains a bounded operator/developer warning rather than fabricated model injection. Refusal suppresses advisories. Absent/failing sinks produce structured not-delivered diagnostics, deny is never converted to deferContext, and unsupported composite owner+dependency team_task_update is visibly refused without mutation. EV-L5-008 and fresh complete Node557 passed corroborate this action; runtime receipt is in A11/A14.

**Evidence refs.** artifact adapters/dsh/index.js; artifact adapters/dsh/test/pre_advisories.test.js; receipt EV-L5-008

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

### A13 — `verified`

F-04 turn-stopping derivation and guarded delivery are adapter-owned. Optional Cordis services are read fail-safe through ctx.get inside try/catch (plain-object ctx.jobs only for tests), never by an unguarded undeclared property read. The jobs list is shape-validated and bounded with a timeout; only active caller-owned jobs map to canonical background_tasks. For the hook-facing projection installed stopping normalizes to running without mutating raw host JobView, and the pinned lead guard may steer at most once per turn; enforce may steer, shadow never steers. Absent, throwing, rejecting, invalid or hanging service logs visible structured JOBS_SERVICE_UNAVAILABLE and never invents an empty success; no session_crons schema is fabricated. Pending turn-stop handlers are disposed/cancelled with their retained turn-steer removed, avoiding stale cleanup or disposal leaks. Round-38 EV-BOUND-F04 SHA-256 a1708006016ee58a8c809045ca321c931db68f338039f26f6fc27a9b7802776c, 63361 bytes, match, 32/32 predicates, controls include absent service warning/no empty list, rejecting list, invalid shape and hanging timeout through real adapter worker with installed-shaped optional service. Live PACT plugin-context reachability and live LLM steering were not measured; the delivered warning is operator/developer logger.warn only, so the stronger user/model-visible warning criterion F-ARCH-02 remains unmet external scope. Fresh author complete Node557 passed; boundaries 20 passed; runtime 69 passed.

**Evidence refs.** artifact adapters/dsh/index.js; artifact adapters/dsh/test/turn_stopping.test.js; receipt EV-BOUND-F04; receipt EV-RUNTIME-D7-CALLS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A14 — `verified`

Enforced-origin turn_stop contributes explicit PACT_TURN_STOP_GUIDANCE only to an existing enforced strict deny; shadow/off/unattributed never produce guidance or host effects. Pre-execute attaches bounded sanitized rendered diagnostics to an enforced deny and logs attributed delivery; shadow emits attributed shadow warnings and does not steer. Turn-stopping origin is independently evaluated. Fresh official Round-38 EV-RUNTIME-D7-CALLS SHA-256 5db5f876cd704eb1085bf9701fdca8de8c1b1dc1a9b5d2193e9f290d3652b3a1, 193620 bytes, match 209/209 predicates: enforce calls 5-6 include strict deny plus structured v2 turn_stop gate acceptance_stall_launcher and guidance; shadow returns next and never enforces. The raw F trace has zero literal turn_stop_requested occurrences; the raw D trace contains sixteen literal turn_stop_requested occurrences across eight raw log entries, corresponding to four distinct (scenario, call) warning deliveries (enforce calls 5-6 and shadow calls 5-6) and two unique message texts (shadowed false/true). Fresh EV-BOUND-F05 SHA-256 85524ce6aaa57482ee2cf3109cf4221bc3cf38b80e3bf42fcaee7583877e9485, 37930 bytes, match 18/18 predicates validates strict host PreToolDecision shape and explicit guidance only. Neither receipt claims an installed-host graceful turn end; EXT-F05 retains that boundary. Fresh author complete Node557 passed; runtime 69 passed; boundaries 20 passed.

**Evidence refs.** artifact adapters/dsh/lib/decisions.js; artifact adapters/dsh/index.js; artifact adapters/dsh/test/turn_stop.test.js; receipt EV-RUNTIME-D7-CALLS; receipt EV-BOUND-F05

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |

### A15 — `verified`

Forge-readiness recording is awaited with a bounded typed outcome, clears timers of every kind (including an unref'd timer), catches/logs failures and never allows an unhandled readiness rejection or invents a record. Fresh EV-AF01-ORIGINAL retains the frozen probe baseline failure as predecessor evidence; corrected EV-AF01-RETRY records explicit typed forge_absent/not_applicable observation and typed bounded timeout separately. Fresh author complete Node557 passed; boundaries 20 passed.

**Evidence refs.** artifact adapters/dsh/lib/forge_readiness.js; artifact adapters/dsh/index.js; artifact adapters/dsh/test/forge_readiness.test.js; receipt EV-AF01-ORIGINAL; receipt EV-AF01-RETRY

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |

### A16 — `verified`

The Python project-memory RPC loads pinned upstream resolve_managed_document and claude_md_drift logic under plugin_root, validates the pinned baseline filename and enforces lexical then canonical strict-descendant confinement with OS symlink-loop detection for state root and baseline. It resolves the exact managed project document (including enclosing checkout or canonical root candidate) and the project baseline path rather than guessing user-global state; cyclic pinned session leaf yields typed pathless ERROR_MISMATCH resolver_mismatch before baselinePath, while generic non-loop RuntimeErrors retain distinct handling. Resolver validation is point-in-time and its returned assertions are revalidated by JS guard. Fresh EV-L7-005 and other L7 evidence; author state group included project_memory_resolver tests and observed 138 passed; complete Node557 passed.

**Evidence refs.** artifact python/src/pact_harness/runtime/project_memory.py; artifact python/src/pact_harness/runtime/warm.py; artifact adapters/dsh/lib/worker.js; artifact python/tests/test_project_memory_resolver.py; receipt EV-L7-005

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

### A17 — `verified`

The pure project-memory guard confines target/owner discovery, independently derives pinned project-slug and baseline identity instead of trusting RPC claims, and provides exact-byte managed ownership parsing, conservative live/unknown foreign-owner decisions, atomic readback and a manual-only orphan-guard error. Forged claims cannot redirect targets or overwrite docs/artifacts/baselines. Its conservative Markdown ownership rules avoid deleting or attributing unproven user content; cooperative merge preserves foreign managed blocks exactly while retaining latest bytes outside the block. Fresh author complete Node557 passed.

**Evidence refs.** artifact adapters/dsh/lib/project-memory-guard.js; artifact adapters/dsh/test/project_memory_guard.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

### A18 — `verified`

Lead session.start initialization is guarded before the ownership-mutating upstream hook. If verified resolution, locking or safe-target checks fail, the adapter skips that mutating upstream hook with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE while preserving the original fail-closed code/reason. Under a private per-state-root lock a live or unknown foreign owner's managed block is preserved byte-exact while latest host bytes outside it are retained, atomically written with mode preservation and readback, with coherent project baseline; verified own/reclaimable blocks are handled and restore errors are visible PACT_PROJECT_MEMORY_RESTORE_FAILED. In-flight teammates can transiently observe the upstream pre-guard write before restoration; cooperative PACT startups are serialized, but uncooperative external writers can race merge/write. That visibility race is disclosed inside this closed fix and is not claimed as cross-process atomic exclusion of uncooperative writers. Fresh author complete Node557 passed; state group 138 passed including real separate-process project-memory integration controls. EV-L7-001 etc.

**Evidence refs.** artifact adapters/dsh/index.js; artifact adapters/dsh/lib/project-memory-guard.js; artifact adapters/dsh/test/project_memory_integration.test.js; artifact python/tests/test_project_memory_resolver.py; receipt EV-L7-001

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |

### A19 — `verified`

Task state accesses use shared confinement and no-follow owned-regular-file checks: leaf or parent symlinks, dangling/non-regular nodes and escaped derivedBlocks are refused while writes/removals leave outside victim bytes unchanged. Root aliases are permitted only for the root itself, public task-id boundaries are canonicalized and bounded, metadata merge handles hostile names such as __proto__ as data, and task IDs with astral Unicode are truncated safely without splitting encoding. Fresh author complete Node557 passed; official EV-L10-002/003 remain supporting evidence.

**Evidence refs.** artifact adapters/dsh/lib/state_paths.js; artifact adapters/dsh/lib/tasks.js; artifact adapters/dsh/test/state_confinement.test.js; receipt EV-L10-002; receipt EV-L10-003

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

### A20 — `verified`

Adjacent team-state hardening only, not an established runtime-parity defect: team roster/inbox/removal paths enforce name allowlist [A-Za-z0-9_-]+, MAX_IDENTIFIER_LENGTH=255, INBOX_LEAF_EXTENSION='.json' and MAX_MEMBER_NAME_LENGTH=250; no-follow private checks refuse symlink/traversal and leave victims unchanged; safe temporary writes use private modes and round-trip boundary names. Fresh author complete Node557 passed, including team_confinement and state confinement tests.

**Evidence refs.** artifact adapters/dsh/lib/team.js; artifact adapters/dsh/test/team_confinement.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

### A21 — `verified`

Private worker state is hardened end to end: adapter-owned socket parents mode 0700, AF_UNIX sockets mode 0600 after bind, identity directories private and identity records written through an exclusive no-follow mode-0600 fd, fsynced and atomically replaced. Strict operator-configured paths are not silently repaired or relocated; bounded adapter-derived paths validate ownership. Typed non-retryable WORKER_SOCKET_PATH_TOO_LONG and HarnessWorker typed startup errors fail before unsafe filesystem changes. Fresh author complete Node557 passed including worker_private_state and worker_socket_path; state Python group 138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 remains supporting.

**Evidence refs.** artifact adapters/dsh/lib/worker.js; artifact python/src/pact_harness/runtime/warm.py; artifact python/src/pact_harness/runtime/worker_identity.py; artifact adapters/dsh/test/worker_private_state.test.js; artifact python/tests/test_worker_private_state.py; artifact python/tests/test_worker_identity_private.py; receipt EV-L10-001

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |

### A22 — `verified`

The versioned evidence schema-v2 generator/auditor emits only into the new remediation namespace, preserves the frozen audit namespace read-only, and corrects FCA-SCHEMA-01/AF-02: explicit supersedes (null or predecessor), factual cwd, full forwarded environment whitelist and literal scope statements. Final official Round-38 evidence measured on disk: manifest SHA-256 302e36cca110473ef4d909c458e5a4a526112365e5a7dec9cf999343d28eb8b7, 241612 bytes/7238 lines, generated 2026-12-22T07:38:52Z, inventoryUpdated 2026-12-22T08:01:16Z, schemaVersion 2, namespace docs/review/dsh-parity-remediation-2026-12-17/evidence, 68 owned receipts (63 freshEquivalent + 5 freshL8) plus 7 additive = 75, omittedReceipts []. Canonical receipt inventory digest 0b6fea1c508b2e42f03050a9fc4c5c28595b2527d4880693b89cdd5c818d7649/75. Independent audit SHA-256 dc9be2f59ffd45c83fad2b4f5f82aa713e3215ff75a990da7f357d6ae656c36e, 49668 bytes/1132 lines, generated 2026-12-22T08:01:16Z: pass/audit_pass true, schema_errors 0, errors [], warnings [], warningCount 0, warningsDispositioned true, receiptsAudited 75 = owned68 + additive7, comparison match74/divergence1 with EV-L8-016 raw divergence preserved, manifestErrors []. Archive verification at audit time: 46 content-addressed objects, sumBytes 2168768, errors [], all verified read-only mode 0444, hashMatchesName true, receiptReferenceCount75, errors []. Official evidence on disk is 228 regular files / 17,057,540 bytes and no symlinks. The frozen namespace was not edited. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27); boundaries exited 0: 20 passed, 1 warning in 53.58s.

**Evidence refs.** artifact tools/parity_evidence/receipts.py; artifact tools/parity_evidence/cli.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |

### A23 — `verified`

Every executed tool script revision is archived content-addressed before execution in mode 0444 by anchored point-in-time POSIX directory-descriptor operations below the intentionally resolved archive-root prefix. New objects use a same-directory exclusive random temporary, O_NOFOLLOW/O_CLOEXEC, full write/fsync, fchmod on the verified descriptor, anchored replace and postchecks; only an unpublished temporary is unlinked on failure. Symlinked, corrupt, hard-linked (st_nlink != 1) or wrongly identified existing objects are refused without replacement. The first generator normalization pass validates the whole sorted scripts set read-only before any chmod: regular file, st_nlink==1, expected device/inode identity and full digest matching the lowercase SHA-256 name; invalid, corrupt or changed entries raise before any chmod. Only after whole-set success does the sequential second pass freshly reopen and revalidate each entry whose initial observed mode is not exactly 0444, including regular/single-link/identity/digest checks. That prevalidation does NOT inspect or require initial mode 0444. Only after those checks does _archive_existing_object call os.fchmod(fd, 0444) on the checked descriptor rather than by pathname; postcheck verifies regularity, expected identity, nonzero single link, exact mode 0444, content digest and anchored pathname identity/regularity/link count/exact mode. Already-0444 entries are skipped untouched without a second-pass reopen or chmod. The active archive-writer contract corrects an earlier overbroad claim that exact mode was checked before fchmod. The exception contract is bounded and non-exhaustive: checked stat/open wrappers translate OSError into cause-chained ValueError (second-pass os.stat or os.open object-changed/symlink/nonregular/unsafe-open and _assert_anchored_object os.stat), preserving the original exception as cause; explicit validation/postcheck mismatches raise ValueError or IOError. Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close may surface raw OSError such as PermissionError. Neither universal raw OSError nor always-wrapped ValueError is claimed; both paths fail closed. Normalization is generator-only and explicitly not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave not-yet-processed entries unmodified by that pass, and the failing entry may already have been chmodded when a later postcheck raises. A same-user rename of the originally opened inode is not prevented. Read-only verify/audit are path-based, may report archive_object_writable or mismatch without chmod/replacement/repair, never invoke the anchored writer, and are not a concurrency-safe boundary. The caller-resolved root prefix is intentionally followed; only macOS Python 3.14.6 was exercised and Windows/concurrency/same-user-rename guarantees are unclaimed. Executable AST after stripping docstrings equals the established Round-34 baseline eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544. Round-38 authoritative archive.py SHA-256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27486 bytes/549 lines; receipts.py SHA-256 abbdddd2fe4bb44f1c1b2af4c02689aa69751ae9ff6d854df8411396e0f97e33, 213392 bytes/3454 lines; python/tests/test_parity_evidence.py SHA-256 ee627e65cf5187761e208d9ba47d01a573af00f1e35482ec109f79c44372c9c7, 312557 bytes/5406 lines. Focused owned regressions include test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped and test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw. Final official archiveVerification at 2026-12-22T08:01:16Z reports archive_verify true, 46 objects all read-only/hashMatchesName, 75 refs, errors []; provenance SHA-256 e862a5cb93ffca4e9b1ac686867343b91207e45ef704bbf72e6fb3ed0774d038/21968 bytes binds fresh L8 receipts to retained final recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975. EXT-EVIDENCE separately records the unrecoverable historical bytes. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27); boundaries exited 0: 20 passed, 1 warning in 53.58s.

**Evidence refs.** artifact tools/parity_evidence/archive.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance/ext-evidence.json; receipt EV-BOUND-EVIDENCE; receipt EV-L8-015; receipt EV-L8-016; receipt EV-L8-017; receipt EV-L8-018; receipt EV-L8-019; artifact python/tests/test_parity_evidence.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |

### A24 — `verified`

The versioned probe fork preserves frozen l1_core.py/scenarios_a.py bytes. On the Round-38 frozen tree the executing driver binds the loaded frozen module interpreter attribute to the driver runtime only; on-disk frozen bytes remain unchanged, and the receipt predicate frozenModuleInterpreterMatchesDriverRuntime records that binding. EV-AF01-ORIGINAL, SHA-256 c7915e6b274fbdbe67e5cabf747dc4562d83a163ee88b093e89f85614412a5fc/18013 bytes/368 lines, comparison match with 10/10 predicates true: the original immutable probe under controlled forge=None reproduces the AttributeError about NoneType.get at scenarios_a.py:313, with activation present and fixture/frozen hashes pinned. EV-AF01-RETRY, SHA-256 70b008b43fe0f13572937bb83a9af95c0fa267ce4e28b9b9db9ae2dddb92de97/18461 bytes/411 lines, comparison match 12/12, explicitly supersedes ORIGINAL: the corrected fork emits typed forge_absent/not_applicable with reason forge-service-absent, recordOk=false, and a bounded readiness wait that times out in a typed way without a live forge, unhandled rejection or observed error. Both receipts are retained with lineage. This is controlled explicit-absence evidence only; no live host readiness timing or live model behavior is claimed. Fresh author boundaries group exited 0: 20 passed, 1 warning in 53.58s.

**Evidence refs.** artifact tools/parity_evidence/probe_fork.py; receipt EV-AF01-ORIGINAL; receipt EV-AF01-RETRY

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |

### A25 — `verified`

F1 hazard test fix: the doctor-GitHub timeout regression now controls the clock/subprocess wait boundary deterministically, distinguishes cold process-start delay from post-auth timeout, and retains the production timeout. It asserts the post-auth timeout returns typed unreachable, not an exception; fast-success and timeout branches both pass. Fresh author Round-38 state group observed exit0 138 passed, 1 warning in 31.31s, including test_doctor_github.py.

**Evidence refs.** artifact python/tests/test_doctor_github.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |

### A26 — `verified`

F2 hazard test fix: test_the_unsupported_warning_reaches_the_doctor now isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and seeds a hostile decoy live activation record, proving measured coverage counts derive only from the test fixture. Fresh author Round-38 state group observed exit0 138 passed, 1 warning in 31.31s, including test_event_coverage.py.

**Evidence refs.** artifact python/tests/test_event_coverage.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |

### A27 — `verified`

Final Round-38 official dispositions SHA-256 80bff55ae63b56d5ee53379e6185a4905ce41af3185c8778f515bccc182adbfe, 23765 bytes/524 lines, generated 2026-12-22T08:01:21Z, retain all frozen verbatim verdicts (verdictsChanged false, verdict_change/upgrade count 0; frozen counts DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EBDM 9, UNKNOWN 44) and close four non-defect findings closed_verified_not_a_defect with zero verdict dependency. AF-03: IVR-L6-007 is existing_test_result corroboration only alongside 62 fresh deterministic results; existingTestResultDependencyCount 0 and flaggedDependencies []. AF-04: 64 raw tool rows, 60 EQUIVALENT = 26 canonical-mapped + 34 raw passthrough; 2 unknown raw passthrough and 2 actionable mismatches remain honestly separated. AF-05: eight receipts carrying intentional divergence are inventoried with rationale, not converted into parity. AF-06: four nonzero-exit receipts are expected keyless/negative controls; unexpectedNonzeroExitCount 0 and 59 other receipts exit zero. Fresh author catalog/evidence group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). No frozen verdict was rewritten or upgraded.

**Evidence refs.** artifact tools/parity_evidence/dispositions.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). |

### A28 — `verified`

Fresh final Round-38 boundary receipts are accepted official evidence. Host contract report SHA-256 eae18981f870b2928bbcf538b9d141b7f8d1e37bf7cbbd6195793b92ccff9a85, 308132 bytes/2416 lines, schemaVersion 1, timestampUtc 2026-12-22T07:49:00.531Z, records in installedHost the installed rc.4 ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314/246219346 bytes, pinned PACT v4.9.5 hooks manifest de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57 and the 70 recorded host-contract checks/booleans (f04 26, f05 14, f07 22, d08 8; each section pass true). The host report does not record the CLI digest. The official evidence manifest baseline.hostArtifact separately records the installed CLI command /usr/local/bin/dsh, executable /Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh, version 0.3.0-rc.4, CLI SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb/699 bytes, and the ASAR fields above. Additive receipts: EV-BOUND-F04 SHA-256 a1708006016ee58a8c809045ca321c931db68f338039f26f6fc27a9b7802776c/63361 bytes/1443 lines match32; EV-BOUND-F05 SHA-256 85524ce6aaa57482ee2cf3109cf4221bc3cf38b80e3bf42fcaee7583877e9485/37930 bytes/625 lines match18; EV-BOUND-F07 SHA-256 60acbe77655cb41b973f2cca0304b2977e21a99349e14298cef4c43e44bc0f03/97762 bytes/1770 lines match25; EV-BOUND-D08 SHA-256 672e8a4b4fb70a04a0845fb3c3e015e8e64f40044155b33576b1f04602ab184c/29203 bytes/672 lines match11; EV-BOUND-EVIDENCE SHA-256 8c6bd62b3e9f324e3a7e48aab9128a0103970cead93a7f4f046280f908030f6e/34455 bytes/701 lines match10. The five additive controlled boundary receipts ran 2026-12-22T07:48:58Z through 07:49:05Z. Nested runtime audit SHA-256 73b881b531b5b41c5cfcba9675b15017d569cdd61bb6a1e96fb52ec4e3e09e92/3370 bytes/86 lines generated 2026-12-22T07:51:28Z is pass true, schema_errors 0, errors [], auditedAdditiveCount 2/match 2, archive_verify true with 3 objects and 2 refs, errors []; nested inventory is 10 files/1,397,227 bytes, digest 8c92366eb65acb046c4b12d6f1770877f603cc5c20e97bd673098907b7fb57fb, kept outside the outer 75-receipt inventory. EV-RUNTIME-F01-ARMS comparison match proves 801/801 predicates true across 27 arms matching pinned-hook expectations (started 07:48:59Z, ended 07:49:15Z); EV-RUNTIME-D7-CALLS comparison match proves 209/209 predicates true for calls 1–6 on the real bridge (started 07:49:15Z, ended 07:49:16Z), with no host graceful-end claim. These controlled synthetic/adapter-wire fixtures are not a live GUI/LLM/PTY/patch execution or live jobs-service reachability; external limits EXT-F04/F05/F07/D08/EVIDENCE are recorded separately. Fresh author boundaries group exited 0: 20 passed, 1 warning in 53.58s; runtime group exited 0: 69 passed, 1 warning in 47.09s.

**Evidence refs.** artifact tools/parity_evidence/boundaries.py; artifact tools/parity_evidence/host_contract_probe.mjs; receipt EV-BOUND-F04; receipt EV-BOUND-F05; receipt EV-BOUND-F07; receipt EV-BOUND-D08; receipt EV-BOUND-EVIDENCE

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |

### A29 — `verified`

Tracked governance docs, matrices, witness bindings and their guides/tests remain synchronized to bounded truth; the Round-38 source change is a test-only project-memory fixture portability repair and bounded truth reconciliation, with production behavior unchanged. D1 claim-matrix event.tool.fail records typed tool.error {message,is_interrupt}; D2 merge_guard_pre actual enforced/proven eligible:true is justified only by newest official Round-38 EV-RUNTIME-F01-ARMS schemaVersion 2 match 801/801 predicates over all 27 arms on exact canonical fingerprint 0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971/660 and frozen HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7; older evidence confers no eligibility and other gates keep recorded modes/eligibility. D3 wait_filler_gate scopes deterministic core parity and records real P1/P4–P6 blockers with shadow/ineligible; D4 worktree_guard separates conditional deterministic hook parity from UNKNOWN installed-host activation reachability; D5 dispatch_gate raw fields versus resolver-derived session team is corrected; D6 composite owner+addBlockedBy is not expressible in normalized DSH team_task_update and raw variety-deny cannot fire from normalized frames; D7 acceptance_stall_launcher is measured by fresh official real-bridge calls 1–6 (209/209 predicates), host graceful end external, gate stays shadow/ineligible; D8 validate_handoff lack of DSH SubagentStop is declared product-scope unsupported with discarded-input disclosure while its bounded shadow/ineligible verdict stays. D1–D8 remain closed_fixed with zero frozen verdict upgrades. Truth reconciliation records bounded archive-writer-contract limits: prevalidation before fchmod does not inspect initial mode 0444; only post-fchmod verification checks exact 0444; normalization exceptions mix cause-chained ValueError and raw OSError from direct descriptor operations, both fail closed, with no universal raw-exception guarantee, whole-set read-only first pass, sequential non-transactional partial progress, no rollback, path-based read-only verifier and no cross-file-transaction/concurrency/same-user-rename guarantee. The current working-tree Round-38 supplemental snapshot claims/claim-corrections.json is supplementary provenance, not an oracle, evidenceRef authority, eligibility certificate, tracked truth or closure authority: SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0, 416887 bytes, 870 lines, generated 2026-12-22T08:10:17.997Z, Plan Revision 41, run final-round38-0aba5be1, completeness complete, codeBinding verifiedAgainstCurrentFingerprint true at HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7 and canonical fingerprint 0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971/660, D1–D8 closed_fixed with verdictChanged false. It is modified in the working tree and the author did not edit it; tracked docs/governance/tests are authoritative and this closure binds official Round-38 evidence, not the sidecar. Fresh author hermetic P_DOCS six-module group on the frozen R38 tree exited 0: 155 passed, 1 warning in 48.38s.

**Evidence refs.** artifact docs/conformance/claim-matrix.json; artifact docs/conformance/gate-matrix.json; artifact docs/conformance/witness-bindings.json; artifact docs/platforms/dsh.md; artifact docs/platforms/unsupported.md; artifact python/tests/test_claim_matrix.py; artifact python/tests/test_gate_matrix.py; artifact python/tests/test_docs_unsupported.py; receipt EV-RUNTIME-D7-CALLS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_DOCS` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 48.38s. |

### A30 — `verified`

T-01..T-08 documentation truth corrections remain in force: v0.11.1 is the current released package with GitHub release artifacts and PyPI verified, while absorbed PACT v4.9.5 pin is unreleased and not claimed verified as a release; PACT v4.8.36 latency figures are prominently historical (recorded 2026-12-03 when five PreToolUse hooks existed, six since v4.9.4 acceptance_stall_launcher) and not remeasured for v4.9.5/DSH; the catalog observed profile remains a dated snapshot and the veto-capable count is scoped accordingly; UNASSESSED raw-parity areas retain warning scope; release/pin evidence distinguishes v0.11.1 verified on upstream v4.9.4 from unreleased absorption v4.9.5; generic/MCP roadmap tier row agrees with T0 implementation truth; current matrix/lifecycle/coverage counts are qualified against dated historical counts; npm publish job succeeded with registry propagation recorded as awaiting confirmation at close-out and never upgraded to verified without fresh authorized registry evidence. Historical CHANGELOG entries are preserved as dated history. T-01–T-08 statements remain the documentation authority in the frozen R38 tree. The Round-38 truth reconciliation updates the maintenance-candidate status, test-only fixture portability facts, dated counts and closure evidence references without adding a product runtime feature or upgrading any frozen verdict. The controlling tracked Plan Revision 41 Section 50 records, as reported prior failure context and not an author-read CI log, that an earlier GitHub contract-and-pin Linux Node bridge run failed at the project-memory ownership-guard fixture sec_r2_01_alias_and_canonical_spellings_share_one_canonical_lock with a native-existing fixture assumption. The fixture creates root with the raw /tmp mkdtemp spelling and compared it with fs.realpathSync(root); on macOS that raw spelling is a lexical alias because /tmp is a symlink, while on Linux /tmp is already physical so raw root equals physicalRoot and only symlink variants are actual aliases. Lead-observed verified GitHub provenance for that prior Round-37 run: gh run 50993998394, job contract-and-pin on prior R37 head 8989bcb, Node summary tests 557, pass 554, fail 1, skipped 2; sole failure was test sec_r2_01_alias_and_canonical_spellings_share_one_canonical_lock, native-existing fixture must actually use an alias spelling (actual == expected /tmp/... existing-real/.claude/CLAUDE.md). These are Lead-observed prior-R37 GitHub facts, not author-read logs, not a Round-38 CI result and not an author-run suite. The controlling plan records the accepted candidate test as computing rawRootIsAlias = root !== physicalRoot, running the native-existing/native-absent assertions only in that branch, keeping symlink alias assertions unconditional, and leaving production adapters/dsh/lib/project-memory-guard.js and index.js unchanged. Controlling Section 50 also records dated scoped coder candidate observations, not fresh official evidence or GitHub CI of record: Linux Node v22.23.2 arm64 reproduced the original fixture failure then passed the targeted corrected test; macOS passed the targeted test and its full hermetic Node run recorded 557 of 557 passing; a richer unprivileged Linux run encountered unrelated missing-ps failures so no full Linux green is claimed. Plan Revision 41 Section 50 controls; P8_COLLECTED is 1852 versus R37 1851. Lead-observed final Round-38 results on this same frozen tracked HEAD, not author-run and not GitHub CI: Lead Node exited 0 with 557 tests, 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 17178.340875; Lead Python exited 0/rc 0 with pytest summary 1851 passed, 1 skipped, 1 warning in 465.87s (wrapper elapsed 467s), physical log SHA-256 5d63b61dd2f5c406a998fa7c9a9f8abae7357755ae3c70d6dd05afb78575533e, 3413 bytes/40 lines; measured census 1852 collected = 1851 passed + 1 skipped; the pass count is 1851, not 1852. The counted warning is third-party anyio PytestRemovedIn10Warning, with one additional uncounted raw-startup pytest_asyncio PytestDeprecationWarning. Earlier no-node Python and malformed Node scratch setups were invalid setup and discarded, not results. Durable evidence-binding posture: at frozen tracked HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7 the tracked README.md, docs/platforms/dsh.md and plan prose self-describe Round-38 as a maintenance-candidate test-only fixture-portability and truth-reconciliation delivery because tracked docs/matrix/test edits after official evidence emission would change the canonical source fingerprint and invalidate the emitted binding; the frozen tracked prose is deliberately not rewritten after emission and does not claim post-emission final status. Excluded official evidence and the Lead-attested closure are not canonical product-fingerprint inputs; the official Round-38 evidence is truthful for its emitted binding. This report asserts no independent reviewer verdict, actual Round-38 GitHub CI result or merge authorization. Fresh author hermetic P_DOCS six-module group on the frozen R38 tree exited 0: 155 passed, 1 warning in 48.38s.

**Evidence refs.** artifact README.md; artifact docs/latency.md; artifact docs/roadmap.md; artifact docs/architecture/abi.md; artifact python/tests/test_docs_claims.py; artifact python/tests/test_tier_declarations.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_DOCS` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 48.38s. |

### A31 — `verified`

ROUND-38 LEAD-ATTESTED SIGNED CLOSURE REPORT. This report was authored as an unsigned draft by remediation-architect and then reviewed, corrected, and signed by the Lead on 2026-12-22 under the Round-38 authorization on frozen tracked HEAD 81b8c7e2e969258da0562605cf88e554f34aaab7, canonical source fingerprint 0aba5be18836686ea76d82fea1349a10d51b7b2ec8c505c42eb2bfc3ff47a971/660, Plan Revision 41 Section 50. The Lead's signing changes were confined to the two excluded root closure files docs/review/dsh-behavioral-parity-remediation-closure.json and docs/review/dsh-behavioral-parity-remediation-closure.md, mode 0600. No tracked source, test, vendor, official evidence aggregate or receipt, supplemental sidecar, frozen audit or verifier file was edited during review and signing. The fresh official Round-38 evidence remains as emitted: manifest SHA-256 302e36cca110473ef4d909c458e5a4a526112365e5a7dec9cf999343d28eb8b7/241612 bytes generated 2026-12-22T07:38:52Z inventoryUpdated 2026-12-22T08:01:16Z; audit SHA-256 dc9be2f59ffd45c83fad2b4f5f82aa713e3215ff75a990da7f357d6ae656c36e/49668 bytes pass true audit_pass true schema_errors 0 errors [] warnings [] audited 75 owned 68 additive 7 archive_verify true objectCount 46 receiptReferenceCount 75 errors [], comparison match 74 with the single honest divergence EV-L8-016 preserved; dispositions SHA-256 80bff55ae63b56d5ee53379e6185a4905ce41af3185c8778f515bccc182adbfe/23765 bytes with all four findings closed_verified_not_a_defect and verdictsChanged false; provenance SHA-256 e862a5cb93ffca4e9b1ac686867343b91207e45ef704bbf72e6fb3ed0774d038/21968 bytes real read-only oracle frozen_unchanged true with no old verdict upgraded; nested runtime audit SHA-256 73b881b531b5b41c5cfcba9675b15017d569cdd61bb6a1e96fb52ec4e3e09e92 pass true. The Lead reviewed the unsigned author candidate, whose original bytes SHA-256 7c8afd226202d49bd56f454dc8d60f2a382f12fa8089c33f379f67309ca0053b/153879 bytes were verified read-only at 2026-12-22T08:37:49Z with exit code 0, pass true and closure_open_items 0. That unsigned candidate is superseded and withdrawn. Before signing, the Lead corrected excluded-report accuracy only: A08 now states the installed tri-state structured interruption classification and Python legacy fail-closed boolean mapping accurately; A14 now states the raw warning occurrence, delivery and unique-text counts accurately; and the author-draft A31 attestation is replaced by this Lead-signed attestation. The remaining factual conclusions and all official evidence were unchanged. Earlier report bytes and all Round-37 evidence are historical only and are not current proof. Lead-observed final hermetic suites on this frozen tracked HEAD: Node exited 0 with tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 17178.340875, elapsed about 18s, Node v26.13.1, physical log /tmp/pact-lead-r38-final-node.log 114667 bytes/3377 lines SHA-256 4d6fadd029844f2458cdc0b105bd72917c42ed1bb71e0197df7269ad9103875d. Python exited 0/rc 0 with pytest summary 1851 passed, 1 skipped, 1 warning in 465.87s (0:07:45), wrapper elapsed 467s; measured census 1852 collected = 1851 passed + 1 skipped, so the pass count is 1851 and not 1852. Physical log /tmp/pact-lead-r38-final-python.log 3413 bytes/40 lines SHA-256 5d63b61dd2f5c406a998fa7c9a9f8abae7357755ae3c70d6dd05afb78575533e. The counted warning is third-party anyio PytestRemovedIn10Warning; raw startup also emits one uncounted pytest_asyncio PytestDeprecationWarning at lines 1-2/4 of the log. Earlier malformed scratch and missing-node attempts were invalid setup and are discarded, not results. The seven author-run targeted groups and author observations recorded in §3 of the Markdown report are attributed to remediation-architect as author-observed; the Lead did not rerun those seven targeted groups as part of signing and does not present them as Lead runs. The prior Round-37 GitHub contract-and-pin failure provenance (run 50993998394 on head 8989bcb) is historical and attributed only to Lead observation; no Round-38 GitHub CI result, independent reviewer verdict, merge authorization or release approval is asserted by this report. Fresh independent technical certification, adversarial signed-byte accuracy review and source-diff review are commissioned separately on the exact final signed bytes; their verdicts are recorded outside this report and are not self-asserted here. The report carries 41 closure rows (32 closed_fixed, 4 closed_verified_not_a_defect, 5 closed_documented_external_limit), closure_open_items 0, 15 frozen verdict mappings and 31 verified actions bound to official receipts, artifacts and observed commands. No frozen verdict is upgraded. EXT-F04, EXT-F05, EXT-F07, EXT-D08 and EXT-EVIDENCE remain documented external limits, not fixed-behavior claims; turn_stop guidance is structured diagnostic/guidance intent and is not an installed-host graceful turn end; the jobs warning is an operator/developer logger diagnostic rather than a model-visible injection; runtime witnesses use bounded controlled fixtures and do not certify a live GUI, LLM, PTY, patch execution or every future host version. Carried documentation posture: at frozen tracked HEAD the tracked README.md, docs/platforms/dsh.md and plan prose self-describe Round-38 as a maintenance-candidate test-only fixture-portability and truth-reconciliation delivery because tracked docs/matrix/test edits after official evidence emission would change the canonical fingerprint and invalidate the emitted binding; that frozen tracked prose is deliberately not rewritten after emission and does not claim post-emission final status. Excluded official evidence and this Lead-attested closure report are not canonical product-fingerprint inputs, and the official Round-38 evidence is truthful for its emitted binding. This bounded Lead attestation is not independent certification, an independent review verdict, a Round-38 CI pass or merge authorization.

**Evidence refs.** artifact tools/parity_evidence/verify_closure.py; artifact python/tests/test_parity_evidence.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; receipt EV-RUNTIME-F01-ARMS; receipt EV-RUNTIME-D7-CALLS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.23s. |
| `P_STATE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 31.31s. |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 warning in 147.47s (0:02:27). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 53.58s. |
| `P_RUNTIME` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 warning in 47.09s. |
| `P_DOCS` | `.` | 0 | Author fresh Round-38 frozen-tree hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 48.38s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh Round-38 frozen-tree hermetic tracked Node suite over all 29 files: 557 passed, 0 failed/cancelled/skipped/todo; duration_ms 24637.905625. |

## 8. Honest limitations, external boundaries and interpretation

These limitations qualify evidence scope; they are not an alternative status vocabulary and create no additional remediation row or unresolved acceptance action. Each maps into an already classified register row above.

- **Installed host graceful turn end (EXT-F05, `closed_documented_external_limit`).** The strict installed pre-execute result contract has no supported top-level graceful-turn-end field. On a denial the host may only carry a denial/error post-result path; injecting extra properties would violate the supported schema and is not done. F-05's contract, decoder, version negotiation, additive rendering and model/user guidance are fixed product work (`closed_fixed`). Calls 1–2 allow, calls 3–4 deny, calls 5–6 deny plus structured guidance; this is not observation of actual live-model turn termination. Fresh installed-host checks and real-worker receipts ground the limitation.
- **Optional jobs service (EXT-F04, `closed_documented_external_limit`).** PACT uses `safeService(ctx,jobs)`-style guarded resolution, not an unsafe direct property access. Genuine `agent/turn-stopping` payload fields `{agent,turn,signal}` do not themselves provide job inventory. The installed host's optional jobs service was surveyed; reachability of that optional service from the PACT plugin context and live-model steering are not claimed as observed at runtime. When the service is available the adapter derives structured job state; when absent it emits a structured operator/developer logger.warn diagnostic (JOBS_SERVICE_UNAVAILABLE), not a model-facing injected warning, rather than a fabricated empty-success check. F-04 adapter derivation and directive behavior are `closed_fixed`; service reachability is bounded separately as EXT-F04.
- **Pinned single-path patch interface (EXT-F07, `closed_documented_external_limit`).** The upstream pinned hook accepts a single path, so multi-target patch partial tracking is not represented as supported parity. The product's single-target normalization, path extraction and explicit multi-target limitation are closed fixes (`F-07`, `closed_fixed`); no actual patch execution or partial multi-target tracking is claimed.
- **Observe-only subagent end and documentation boundary (EXT-D08, `closed_documented_external_limit`).** Installed DSH exposes no SubagentStop control channel. The adapter observes `subagent/end` without a validator control path and discards `transcript`, `last_assistant_message`, `background_tasks`, `stop_hook_active` and `hook_event_name` before the validator; only provider and stopReason are forwarded. The explicit product-scope unsupported declaration is shipped documentation, not a fabricated runtime capability or runtime diagnostic. `GATE-validate_handoff` remains scoped UNSUPPORTED/blocked/ineligible, not upgraded.
- **Unrecoverable historical recorder bytes (EXT-EVIDENCE, `closed_documented_external_limit`).** Nine frozen receipts (RCPT-L8-015..020, 025, 027, 029) declared earlier recorder hashes not retained as historical bytes. The final recorder SHA is `72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975`; evidence establishes six preserved historical references (`dc5bb46a…` rev1) remain in the frozen earlier commit, while three are unretained; no bytes are fabricated. The five affected EBDM rows TASK-01-mirror-write-through, TASK-02-metadata-merge, LIF-01-stop-agent-taskstop, LIF-02-wake-ledger and LIF-03-adoption-reconcile retain this caveat and old verdicts are not upgraded. New content-addressed archive tooling and new receipts are closed fixes; historical byte provenance itself remains an external evidence limit.
- **Project-memory transient visibility.** F-08's cooperative PACT startup clobber is fixed by pinned resolution, cross-process serialization, preserving foreign-owned regions and restoring PACT's region with read-back and coherent baseline. A non-cooperative external writer racing concurrently can still observe transient bytes during an uncooperative interleaving; that visibility caveat is disclosed within `closed_fixed` F-08 rather than claimed as atomic protection against arbitrary processes.
- **Runtime witnesses are bounded.** Fresh real-worker/pinned-hook contract and adapter-wire receipts demonstrate deterministic structured behaviors, including runtime predicates and negative controls. They do not certify a live GUI interaction, live model decision, attached PTY, production patch execution, or every possible host version. Test runs were hermetic targeted groups; full-suite results are Lead-observed only and no Round-38 GitHub CI status is author-certified.
- **Read-only archive and no remote attestation.** Archive verification is path-based, content-addressed and read-only; it is not a concurrency lock and does not establish remote CI provenance or reviewer independence. The current working-tree Round-38 supplemental claims snapshot (SHA-256 47928da84e17290d69b635040095c7681342342c635aa310df93b4b3457f39b0) is supplementary provenance only and not an oracle, eligibility certificate or closure authority; tracked docs/governance/tests are authoritative and the author did not edit the sidecar. This report asserts no independent Round-38 CI pass, remote attestation or reviewer verdict.
- **Output footprint.** The closure JSON and Markdown are Lead-reviewed signed excluded report artifacts, not canonical source-fingerprint inputs. The original unsigned candidate is superseded and withdrawn; Lead review/correction/signature edits changed excluded report bytes only and are recorded in this report and session records. This report is a bounded Lead source/evidence attestation and supplies no independent reviewer verdict, Round-38 CI pass, merge action or release assertion.

## 9. Lead sign-off and separate independent review

This section records the bounded Lead attestation and the separate independent-review boundary. No independent reviewer verdict, Round-38 GitHub CI result or merge assertion is self-asserted by this report; prior-R37 CI provenance is an attributed historical Lead observation only. Fresh independent read-only reviewers are commissioned on the exact final signed bytes after signing; their verdicts are recorded separately in Lead session records and are not filled in here.

| Role | Actor | Status | Statement / signature / UTC timestamp |
| --- | --- | --- | --- |
| Author delivery | remediation-architect | Original unsigned draft delivered; now superseded | Prepared the excluded R38 closure draft from measured official evidence, fresh targeted author observations in §3 and explicitly attributed Lead-observed final Node and Python results. Original unsigned bytes SHA-256 `7c8afd226202d49bd56f454dc8d60f2a382f12fa8089c33f379f67309ca0053b` / 153,879 bytes are withdrawn historical. No author full-Python-suite run, Round-38 CI pass or signature is claimed. |
| Separate independent review | Commissioned after signing | Verdicts recorded outside this report | Fresh independent read-only technical certification, adversarial signed-byte accuracy review and source-diff review are commissioned on the exact final signed bytes. Their verdicts are Lead session records and are neither prefilled nor self-asserted by this report. |
| Lead bounded attestation / signature | Lead | Signed 2026-12-22T08:39:52Z | Reviewed and corrected excluded report wording, then signed only the two excluded root closure files. Final signed JSON SHA-256 `3d8cd035dad9a33b219d435de24821c1c171ee3c06ad79b2d28cdb94d0f6d1a4` / 156,321 bytes / mode 0600. This Markdown's own digest cannot be embedded and is recorded in the separate delivery/session attestation. Strict read-only verification capture `/tmp/pact-lead-r38-signed-verify.json`, 17,352 bytes, SHA-256 `d9ae3542c0b20b0f24615770d532a21b476966e811402910a9a2b254adece800`, verifiedAtUtc 2026-12-22T08:40:36Z, rc0, reportSha256 equals the final JSON digest, all checks in §2 passed. Scope is bounded Lead source/evidence/report attestation; it is not independent certification, an independent reviewer verdict, a Round-38 CI pass, merge or release authorization. |

**End of Lead-attested signed Round-38 closure report.**
