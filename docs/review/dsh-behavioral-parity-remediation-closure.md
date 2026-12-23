# DSH Behavioral Parity Remediation — Round-38 Post-Absorption Closure Report (Lead-Reviewed Refresh)

**Status:** LEAD-REVIEWED REFRESHED CLOSURE — authored by `closure-author` under task-23, reviewed and accepted by the team-lead on 2026-12-23T11:22:02Z. Not an independent external reviewer verdict, GitHub CI result, merge or release authorization. **Generated (UTC):** 2026-12-23T11:20:08Z
**Kind:** `dsh-parity-remediation-closure-report` · closure report schema version 1 · `closure_open_items` 0 · `closure_rows_total` 41

> **Sign-off boundary.** This report was refreshed by the `closure-author` teammate under explicit team-lead task-23 assignment and then reviewed and accepted by the team-lead on 2026-12-23T11:22:02Z. The team-lead independently reran strict read-only `verify-closure` on the refreshed JSON (exit 0, pass true; log `/tmp/lead-u7-verify-closure-accepted.log`) and separately ran the full Python suite on committed HEAD `9877e010` (1887 passed, 1 skipped, 1 warning in 625.95s). The refreshed report supersedes the earlier Round-38 Lead-signed report bytes; that earlier signature is historical and is not carried forward as an independent review of these bytes. No independent external reviewer verdict, GitHub CI green, merge, release or live-model certification is asserted. Only the two excluded root closure files were refreshed; they are committed by the team-lead after review.

## 1. Executive summary

All **41** closure register rows carry exactly one of the three authorized final statuses. `closure_open_items` is **0**. This is a bounded remediation closure statement, not a certification that every host behavior is equivalent.

| Final status | Rows | Meaning |
| --- | ---: | --- |
| `closed_fixed` | 32 | Product, reporting, tooling or test defect corrected and evidenced. |
| `closed_verified_not_a_defect` | 4 | Audit question reproduced; accounting or test dependency was already sound, so no defect verdict is manufactured. |
| `closed_documented_external_limit` | 5 | Reproducibly proven boundary of the installed host, upstream hook contract, or unrecoverable historical evidence; not claimed as a fixed product behavior. |
| **Total** | **41** | Exactly one status per row; no deferred or residual remediation statuses. |

The ten remediation-plan entries F-01 through F-10 are closed as product fixes. The 15 frozen `DIFFERENT_ACTIONABLE` verdicts map to closure rows in §6 without upgrading any frozen verdict. Eight shipped-documentation drift findings D1–D8 and eight doc-truth findings T-01–T-08 plus EXT-D08 complete the register alongside evidence-tooling/audit findings and two deterministic test-hazard fixes. Fresh official post-absorption evidence and fresh author targeted observations are recorded below; no frozen verdict is promoted.

### 1.1 Fresh source and host identity

| Binding | Observed value |
| --- | --- |
| Report generated (UTC) | `2026-12-23T11:20:08Z` |
| Worktree git HEAD at refresh | `9877e0102d80af566ffd48cc3e8249e780688868` (evidence re-emission commit; excluded closure files left uncommitted) |
| Official manifest baseline HEAD | `8ae220f4a3f669dd4ac28525344f09c622465565` |
| Canonical source fingerprint | `22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a` / 669 files |
| Baseline vendor / pinned PACT | `c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9`; PACT `4.9.9` absorbed pin (unreleased) |
| Harness / adapter | manifest framework `pact_harness 0.11.1`; tracked DSH adapter package `0.12.0` |
| Installed DSH host | `0.3.0-rc.4`; ASAR SHA-256 `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314`, 246,219,346 bytes; CLI SHA-256 `40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb`, 699 bytes |
| Pinned hooks manifest | `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57` |
| Official evidence manifest SHA-256 | `05e11df6cfdbd03016ef74bf36d63fbe83d1ed8e8dad5bcfd6f34f8540de6a30`, 243,445 bytes, 7,292 lines |
| Official evidence audit SHA-256 | `575c3519acb202016f222850a6ecb736f5391146888b2737cfbdccde3e0b1b1a`, 50,461 bytes, 1,150 lines |
| Refreshed closure JSON | SHA-256 `2fda8fd8f21a454535c9ffd53c90a37753f242f383065f54f57042f33a72d794`, 159,231 bytes, 2,757 lines, mode 0644, reviewed and accepted by the team-lead and committed |

The official manifest records `sourceTreeDirtyAtRun` = `true` and `sourceTreeStatusEntryCount` = 185 while its canonical source fingerprint covers 669 tracked source files. The official evidence namespace and the two excluded closure report files are excluded from that fingerprint by declared scope in the verifier. The excluded closure JSON/Markdown are not canonical source inputs.

## 2. Scope, authority and method

- **Authored scope and acceptance:** only excluded root files `docs/review/dsh-behavioral-parity-remediation-closure.json` and `docs/review/dsh-behavioral-parity-remediation-closure.md` were edited, by `closure-author` on explicit team-lead task-23 assignment. The team-lead reviewed and accepted both files and committed them on 2026-12-23T11:22:02Z; the earlier Round-38 Lead-signed bytes are superseded historical evidence only.
- **Official evidence read-only:** the official post-absorption evidence under `docs/review/dsh-parity-remediation-2026-12-17/evidence` was measured read-only and never edited by this author. The earlier frozen audit namespace and frozen verdict files were not rewritten. The pre-existing modified excluded claims snapshot was not edited.
- **Fresh author observations:** the author ran the targeted hermetic groups in §3 on the frozen post-absorption worktree with scratch `HOME`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`, `DSH_HOME` and `TMPDIR` under `/tmp`, `PYTHONDONTWRITEBYTECODE=1`, Python 3.14.6 and Node v26.15.1. Every group exited 0. Each pytest group reported exactly one warning; no warning was suppressed or edited. These are targeted author observations, not a full Python suite or GitHub CI run.
- **Strict read-only verification:** after the author finished the refresh, `closure-author` ran `tools/parity_evidence/verify_closure.py` through its CLI in read-only mode against the official evidence and then-current author draft JSON. That pre-review result is preserved at `/tmp/u7-closure-verify-final.json`: exit 0, `pass` true, `ok` true, `errors` [], `report_schema_errors` [], `verifiedAtUtc` 2026-12-23T11:20:11Z. The author draft was then reviewed by the team-lead, annotated to record that review and the separately observed Lead-run full Python suite, and committed. The binding verification for the final reviewed bytes is the team-lead rerun in §4.3 and §9 (verifiedAtUtc 2026-12-23T11:23:25Z, exit 0, pass true, `reportSha256` `2fda8fd8f21a454535c9ffd53c90a37753f242f383065f54f57042f33a72d794`, 159,231 bytes). All 41 rows passed schema/status checks, all 31 actions passed command/evidence checks, schema/evidence audit aggregates passed, all 70 bound receipts match the final source, host bindings passed, and frozen mismatches are 0.
- **Nothing inferred from silence:** no independent external reviewer verdict, GitHub CI result, release, npm verification or merge is claimed. Lead review was completed on 2026-12-23T11:22:02Z from the fresh official evidence, freshly observed author groups, the Lead rerun of strict read-only `verify-closure`, and the separately recorded Lead-run full Python suite. Independent external verification remains outside this report.

## 3. Fresh author-run verification (post-absorption frozen source)

All observations below were made by the author on the frozen post-absorption source named in §1.1. Results are copied from the observed command output logs; they are not inherited from prior Round-38 narrative.

| Group | Scope / modules | Observed result (exit 0) |
| --- | --- | --- |
| `P_CONTRACT` | contract/directive/codec, adapter, legacy frame, worker capability, contract events and turn-stop tests | 204 passed, 1 warning in 3.04s |
| `P_RUNTIME` | `python/tests/test_parity_runtime_witnesses.py` | 101 passed, 1 warning in 70.39s (0:01:10) |
| `P_STATE` | state, confinement, project memory, worker identity/socket and test-hazard modules | 138 passed, 1 warning in 38.18s |
| `P_CATALOG_EVIDENCE` | catalog/tool conformance, evidence generation, audit, archive and dispositions | 255 passed, 1 warning in 170.98s (0:02:50) |
| `P_BOUNDARIES` | controlled host-contract boundary receipts, probe-fork regression, AF-01 receipts | 20 passed, 1 warning in 52.67s |
| `P_DOCS` | six-module hermetic group: `test_docs_claims`, `test_claim_matrix`, `test_gate_matrix`, `test_docs_unsupported`, `test_tier_declarations`, `test_docs_evidence_ledger` | 155 passed, 1 warning in 44.21s |
| `NODE` | tracked DSH adapter Node suite, all 34 `adapters/dsh/test/*.test.js` files, cwd `adapters/dsh` | tests 580, pass 580, fail 0, cancelled 0, skipped 0, todo 0; duration_ms 21857.127125 |
| Targeted post-refresh six-module group | `test_claim_matrix`, `test_gate_matrix`, `test_docs_evidence_ledger`, `test_docs_claims`, `test_version`, `test_docs_unsupported` | 149 passed, 1 warning in 36.28s |
| Targeted post-refresh claim-matrix group | claim-matrix verification after refreshing the closure on the final refreshed report | 35 passed, 1 warning in 23.87s |

No full Python suite was run by this author. Separately, the team-lead ran the complete Python suite once on committed HEAD `9877e010` in the final worktree (`python -m pytest -q -p no:cacheprovider python/tests`): exit 0, **1887 passed, 1 skipped, 1 warning in 625.95s**, log `/tmp/final-full-python-9877e01.log`. That is a Lead-run observation, not author-certified, not a hermetic rerun of the author groups above, and not GitHub CI. No new latency measurement, release, registry verification or live GUI/model/jobs-service observation was produced by these runs.

## 4. Official post-absorption evidence identity

### 4.1 Aggregate artifacts

| Artifact (under `docs/review/dsh-parity-remediation-2026-12-17/evidence/`) | SHA-256 | Bytes / lines | Fresh observed facts |
| --- | --- | ---: | --- |
| `manifest.json` | `05e11df6cfdbd03016ef74bf36d63fbe83d1ed8e8dad5bcfd6f34f8540de6a30` | 243,445 / 7,292 | schemaVersion 2; generated 2026-12-23T10:42:45Z; inventoryUpdated 2026-12-23T10:44:26Z; 68 owned receipts (63 freshEquivalent + 5 freshL8) plus 7 additive = 75; `omittedReceipts` []; canonical receipt inventory digest `5f4aae351c90e19ef0408f912e20be1a56c7b01a7936479503db2d7c7b785d14` over 75. |
| `audit.json` | `575c3519acb202016f222850a6ecb736f5391146888b2737cfbdccde3e0b1b1a` | 50,461 / 1,150 | Independent audit generated 2026-12-23T10:44:26Z; pass/audit_pass true; schema_errors 0; errors []; warnings []; warningCount 0; warningsDispositioned true; receiptsAudited 75 = owned 68 + additive 7; comparison match 74 / divergence 1 with EV-L8-016 raw divergence preserved; manifestErrors []. |
| `dispositions.json` | `92d5b5200f6fa4d82e8ffdf0c9d75aeaaa4863e351996c1c061ef0c6ca1e5e53` | 23,765 / 524 | Generated 2026-12-23T10:44:31Z; frozen counts retained verbatim: DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EBDM 9, UNKNOWN 44; verdictsChanged false; verdict upgrade count 0; AF-03 through AF-06 closed_verified_not_a_defect. |
| `provenance/ext-evidence.json` | `bf88144840fa583c19fc6883dd2db19ebaab44f279b97c2a8595de59d7dc61f4` | 21,968 / 518 | Generated 2026-12-23T10:42:45Z; frozenCommit `98959a6f2682f71ee35c705dddbdfed29d3964b3`; frozen_unchanged true; oldReceiptCount 9; affectedOldRowCount 5; oldVerdictsUpgraded 0; externalEvidenceClosure closed_documented_external_limit. |
| `claims/claim-corrections.json` (supplemental, not official oracle) | `fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1` | 426,785 / 883 | Generated 2026-12-23T10:53:06.325Z; Plan Revision 41; run `final-round38-22f60e0b`; completeness complete; codeBinding verifiedAgainstCurrentFingerprint true at HEAD `8ae220f4a3f669dd4ac28525344f09c622465565` and canonical fingerprint `22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a`/669; D1–D8 closed_fixed with verdictChanged false. Supplementary provenance only: never an oracle, evidenceRef authority, eligibility certificate or closure authority. Not edited by this author. |

Official evidence on disk is **230 regular files / 17,283,378 bytes**, with no symlinks. The frozen namespace was not edited.

**Outer archive verification** at audit time (2026-12-23T10:44:26Z): `archive_verify` true, 48 content-addressed objects, all mode 0444 / readOnly / hashMatchesName true, summed object bytes **2,386,759**, receiptReferenceCount 75, errors []. The archive is path-based, read-only, content-addressed and not a concurrency lock or remote attestation.

### 4.2 Runtime, additive and boundary receipts

| Receipt | SHA-256 | Bytes | Schema / comparison | Predicates / role |
| --- | --- | ---: | --- | --- |
| `runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json` | `3d2cee368fc21d6e16370d0f7d5d4773814155d77e2617efcdcec04ba019b92c` | 405,481 | schemaVersion 2, comparison match | 801/801 predicates true across 27 arms (retireAfterPost 4, keepActiveAfterPostUntilNextAllowedCall 22, neverMintedAskCancel 1); failedPredicates 0. |
| `runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json` | `515e9f2331f2e8e15d4e3c4edc947afde52cd544c6817c9cc8a356cc24332089` | 194,878 | schemaVersion 2, comparison match | 209/209 predicates true for enforce/shadow calls 1–6; failedPredicates 0; pinned v4.9.9 launcher in controlled host-shaped fixtures. |
| `receipts/EV-BOUND-F04.json` | `e4cbdfe45218967bb529294796cc47e51f8a9f6ce31268373f3f66301376511d` | 63,441 | schemaVersion 2, match | 32/32 predicates; 26 recorded oracle checks all true. |
| `receipts/EV-BOUND-F05.json` | `74345e3d58a10002ccbc39ffb6e4c543e1b39157c55fabd69071ba0e3ec280ac` | 38,011 | schemaVersion 2, match | 18/18 predicates; 14 recorded oracle checks all true. |
| `receipts/EV-BOUND-F07.json` | `436650f4d2fb2c61c791961b236b0ec82dfea5117cf82ed966399b1db83b4569` | 97,902 | schemaVersion 2, match | 25/25 predicates; 22 recorded oracle checks all true. |
| `receipts/EV-BOUND-D08.json` | `f1ac8fd78951ade1c2fd423d78b7d5f8d8e77870beabc8335f2f4f91858abbdc` | 29,287 | schemaVersion 2, match | 11/11 predicates; 8 recorded oracle checks all true. |
| `receipts/EV-BOUND-EVIDENCE.json` | `8d5d94f53806349760dac162c24775c1b0b7583e41db95e221ae83612fa97026` | 34,518 | schemaVersion 2, match | 10 predicates; records provenance SHA-256 `bf88144840fa583c19fc6883dd2db19ebaab44f279b97c2a8595de59d7dc61f4` and archive-verifier controls. |
| `receipts/EV-AF01-ORIGINAL.json` | `a96ca5805f4ccd2bd96f7cb2b12c9cc82a762f612b75c9cb90bb9b7f4ee4d8f6` | 18,028 | schemaVersion 2, match | 368 lines; 10 predicates; immutable original probe reproduces controlled AttributeError at `scenarios_a.py:313`. |
| `receipts/EV-AF01-RETRY.json` | `8fb184353a13e2d33b9e364624011a861a5f0428413d5d6b6fe5c317feec35a2` | 18,474 | schemaVersion 2, match | 411 lines; 12 predicates; explicitly supersedes ORIGINAL with typed forge_absent/not_applicable and bounded readiness. |

The five additive receipts were freshly re-emitted on the post-absorption source. Their recorded oracle checks are 26 (F04), 14 (F05), 22 (F07), 8 (D08) and those four sets are all true, totalling 70; EV-BOUND-EVIDENCE records the separate provenance and archive-verifier controls. Receipt baselines record HEAD `8ae220f4a3f669dd4ac28525344f09c622465565`, vendor `c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9`, PACT `4.9.9`, frameworkVersion `0.12.0`, host `0.3.0-rc.4`, hooks manifest `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57`. Their raw-artifact reference records `boundaries/host-contract-report.json` of 308,178 bytes with SHA-256 `ca8de3d56fe68124879102ce039eec53e6962e321c8a2ffeaef4f47be3c7a381`; that report itself is not on disk and its earlier Lead/timestamp narrative is historical, not current proof.

**Nested runtime witnesses** (kept outside the outer 75-receipt inventory): nested audit SHA-256 `d065728418e1302607a95fda5a9359c7c5319e086d19c13b9d6011e60db2e571`, 3,376 bytes / 86 lines, generated 2026-12-23T10:44:10Z, reports pass/audit_pass true, schema_errors 0, warningCount 0, receiptsAudited 2, auditedAdditiveCount 2, comparison match 2, archive_verify true with 3 objects and 2 refs, errors []. Nested inventory: **10 files / 1,401,917 bytes**, digest `e38d0c5e3ed007615eb3c6ab9783f169fd39a1858912dc166a3ce5bc81928722`. The verifier independently recomputed this inventory and the nested audit on the frozen source.

**D7 acceptance_stall_launcher log expectations and one-time C2 allowance.** The fresh official EV-RUNTIME-D7-CALLS receipt measures thirteen structured log entries across the twelve enforce and shadow calls. Enforce call 1 emits exactly two entries: one `info` entry `pact-dsh: exported CLAUDE_CODE_SESSION_ID=aaaaaaaa-0000-4000-8000-000000000101` (the intentional one-time C2 session-identity export for the synthetic fixture lead session) and one unrelated `warn` entry for the shadowed `bootstrap_gate`. Enforce call 2 emits only that bootstrap shadow warning; enforce calls 3–4 emit no logs; enforce calls 5–6 each emit one attributed `warn` `turn_stop_requested` entry. Shadow calls emit `warn` entries only: one bootstrap shadow warning each on calls 1–2 (no info export), one acceptance-stall advisory warning each on calls 3–6, and calls 5–6 each additionally emit one attributed `turn_stop_requested` warning alongside that advisory (two warn entries on each). Only enforce call 1 may contain the single info-level session-export entry; missing, duplicated, retitled, wrong-session, wrong-level or extra info entries there, and any info entry on any other call, fail the receipt log expectations. All remaining entries are warn-level structured diagnostics. `acceptance_stall_launcher` stays shadow/blocked/ineligible diagnostic guidance only and never forces a graceful end.
### 4.3 Strict verifier result on the final Lead-reviewed JSON

| Field | Observed value |
| --- | --- |
| Final verifier result (Lead rerun) | `/tmp/lead-u7-verify-closure-accepted.log`; verifiedAtUtc `2026-12-23T11:23:25Z`; readOnly `true`; pass `true`; ok `true`; errors []; report_schema_errors []. The author draft rerun at 11:20:11Z is historical pre-review evidence only. |
| Bound report | `reportSha256` `2fda8fd8f21a454535c9ffd53c90a37753f242f383065f54f57042f33a72d794` equals SHA-256 of the final 159,231-byte JSON on disk; `evidenceAuditSha256` `575c3519acb202016f222850a6ecb736f5391146888b2737cfbdccde3e0b1b1a` equals official `audit.json` hash |
| Register and actions | closure_open_items 0; rows 41/41 passed; status counts closed_fixed 32, closed_verified_not_a_defect 4, closed_documented_external_limit 5; action_checks_passed true; actions_checked 31; report_schema_pass true; schema_audit_pass true |
| Final-code binding | headAccepted true, relation `descendant_commit`; baselineHead `8ae220f4a3f669dd4ac28525344f09c622465565`; currentHead `9877e0102d80af566ffd48cc3e8249e780688868`; fingerprint `22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a` / 669 files; receiptsBoundToFinalSourceCount 70; additiveReceiptsWithoutSourceFingerprintCount 7; receipts_final_code_hashes_match true; manifestBaselineMatchesFinalSource true |
| Host binding | live host `0.3.0-rc.4`; manifestMatchesActualHost true; receiptsBoundToActualHostCount 70 / expected 70; receipts_final_host_matches_actual true; host_binding_pass true |
| Fresh evidence audit aggregate | pass true; receiptsAudited 75; owned 68 + additive 7; comparison match 74 / divergence 1 preserved; archive_verify true; 48 objects; 75 refs; errors 0; savedMatchesFresh true |
| Frozen artifacts | frozen_mismatches 0; pinned artifacts 3 verified; raw artifacts 282/282 verified (3,362,876 bytes); receipt files 63/63 verified |

The author draft verification at 2026-12-23T11:20:11Z was a read-only author check. After the Lead review annotation, the team-lead independently reran strict read-only `verify-closure` on the final JSON bytes on 2026-12-23T11:23:25Z: exit 0, pass true, `reportSha256` `2fda8fd8f21a454535c9ffd53c90a37753f242f383065f54f57042f33a72d794`, log `/tmp/lead-u7-verify-closure-accepted.log`. Neither run is an independent external reviewer verdict, GitHub CI result or merge authorization.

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

### 5.1 Row scope and closure evidence (in machine-report order)

#### F-01 — `closed_fixed` (A05, A08, A10, A29)

**Scope / bounded outcome.** Before: installed Bash foreground success and structured tool failure did not reach pinned hooks with pinned SDK-compatible flat frames, and merge_guard lifecycle state depended on ambiguous success interpretation. Fix: strict descriptor-only admission, affirmative normalized foreground success, conservative uncertainty, typed tool.error/is_interrupt fail-closed projection and separate raw contract; D2 eligibility is pinned to the newest fully matching official arm matrix.

**Evidence and controls.** Official EV-RUNTIME-F01-ARMS SHA-256 3d2cee368fc21d6e16370d0f7d5d4773814155d77e2617efcdcec04ba019b92c, schemaVersion2, comparison match, 801/801 predicates true across 27 arms (retireAfterPost 4, keepActiveAfterPostUntilNextAllowedCall 22, neverMintedAskCancel 1). Negative controls include non-affirmative terminal states, malformed/custom inputs, background launches, conflicting/unrelated/typed failures and known/unknown interruption. Real pinned merge_guard_pre/post and real Python worker: 4 immediate retirements, 22 retained active tokens with correct later allow/consume, 1 cancel/non-mint arm; legacy pre-fix normalizer discriminator retains token. Controlled rc.4-shaped fixtures only, not live GUI/tool/GitHub merge. Fresh author post-absorption contract204 passed, runtime101 passed, complete Node 580 passed. D2 documentation/test alignment included A29.


#### F-02 — `closed_fixed` (A11, A12, A29)

**Scope / bounded outcome.** Before: DSH pre-execute could compute inject/notify directives without rendering them to the installed host, while normalized team_task_update could not express the pinned composite owner+dependency update. Fix: pure origin-aware decisions plus host delivery of admitted inject via exec.agent.inject and bounded notify warnings; refusal suppresses advisories; deny remains strict host deny, never deferContext; unsupported composite update is visibly refused without mutation; normalized service failures emit structured diagnostics.

**Evidence and controls.** A11/A12/A29 pure and real-wire tests plus fresh complete Node 580 pass, including pre_advisories, lifecycle, approval, tool_catalog and turn_stop tests. Official D7 runtime fixture exercises attributed shadow/guidance diagnostics through real adapter wire/HarnessWorker/Python worker/pinned launcher. Inject delivery is advisory model-facing context only; notify is operator/developer warning, not a fabricated UI message or deferContext. All tracked claims/matrix rows aligned; no new host API or unsupported field is injected.


#### F-03 — `closed_fixed` (A06)

**Scope / bounded outcome.** Before: native skill calls with PACT pin/prune names did not reach pinned hook vocabulary. Fix: map only own native args.name pact-pin-memory/pact-prune-memory to PACT:pin-memory/PACT:prune-memory; strip client-forged args.skill; preserve unrelated names and types.

**Evidence and controls.** Fresh complete Node 580 passed including tool_normalization/harvest_root; receipt EV-L5-005 real pinned writer oracle corroborates alias semantics and forged/absent/unrelated controls. Fresh contract204 passed for preserved adapter boundaries. No upstream hook edit.


#### F-04 — `closed_fixed` (A13, A28)

**Scope / bounded outcome.** Before: turn-stopping service lookup assumed optional jobs availability and did not fully bound invalid service results; background task projection could misreport stopping/ownership or silently hide absence. Fix: fail-safe ctx.get/try-catch resolution, bounded shape validation, caller-owned active filtering, installed kind/status mapping only for hook projection (stopping→running without mutating raw JobView), one-steer-per-turn guard, disposal cancellation and explicit structured JOBS_SERVICE_UNAVAILABLE on absent/throwing/rejecting/invalid/hanging service.

**Evidence and controls.** Fresh official EV-BOUND-F04 SHA-256 e4cbdfe45218967bb529294796cc47e51f8a9f6ce31268373f3f66301376511d, 63441 bytes, schemaVersion2 match, 32/32 predicates; real adapter wire plus real pinned worker controls installed-shaped optional service, absence, rejection, malformed list, hanging bounded list and caller filtering. Fresh author complete Node 580 passed, boundaries 20 passed, runtime101 passed. Evidence is controlled fixture, not live PACT ctx reachability or live LLM steering; delivered warning is operator/developer logger.warn only, stronger user/model-visible warning F-ARCH-02 remains unmet external scope and is not promoted as delivered.


#### EXT-F04 — `closed_documented_external_limit` (A13, A28)

**Scope / bounded outcome.** External boundary attached to F-04: live installed plugin-context reachability of optional ctx.jobs and actual LLM response to steering were not directly observed. This is scope of the installed-shaped fixture, not an unfixed adapter action; absence/failure handling is fixed and tested in F-04.

**Evidence and controls.** EV-BOUND-F04 schemaVersion2 match32/32 explicitly records reachability and live LLM steering not observed and the service is injected as installed-shaped ctx.get('jobs') only through controlled real adapter/worker. Installed dsh-jobs contract is cited read-only from rc.4 ASAR. No claim of live steering success or fabricated session_crons; operator/developer warning limitation disclosed under F-04/A13.


#### F-05 — `closed_fixed` (A01, A02, A03, A04, A11, A14, A29)

**Scope / bounded outcome.** Before: pinned acceptance_stall_launcher emitted top-level continue:false/stopReason intent that v1 directives ignored. Fix: explicit strict envelope v2 with typed turn_stop, decoder recognizes top-level boolean continue=false plus bounded sanitized reason only, additive fold after refusals, capability negotiation fail-closed. Where a strict enforced deny already exists, emit visible PACT_TURN_STOP_GUIDANCE alongside it; never inject unsupported host fields or claim forced graceful end. The one-time C2 session-identity export is an intentional probe-environment allowance on enforce call1 only, never enforcement.

**Evidence and controls.** Official EV-RUNTIME-D7-CALLS SHA-256 515e9f2331f2e8e15d4e3c4edc947afde52cd544c6817c9cc8a356cc24332089, schemaVersion2 match, 209/209 predicates true. Enforce calls1-2 next, calls3-4 strict deny without turn_stop, calls5-6 strict deny + v2 attributed turn_stop continue:false and guidance; shadow all six next with attributed intent shadowed only. Measured log expectations: enforce call1 is the only call permitted the single one-time structured info C2 session-identity export (exported CLAUDE_CODE_SESSION_ID), alongside an unrelated bootstrap shadow warning; enforce call2 only that bootstrap warning; enforce calls3-4 no logs; enforce calls5-6 one attributed turn_stop_requested warning each. Shadow calls are warn-only: one bootstrap warning each on calls1-2; one acceptance-stall advisory each on calls3-6; and each of calls5-6 also carries an attributed turn_stop_requested warning in addition to its advisory (two warn entries each). Any info entry on another call, or missing/duplicate/retitled/wrong-session/wrong-level/extra info on enforce call1, is rejected. Real adapter wire/HarnessWorker/Python worker/pinned launcher in controlled rc.4-shaped fixtures. Fresh author contract204 passed, runtime101 passed, Node 580 passed, P_DOCS group 155 passed. EXT-F05 records the installed host's lack of graceful termination sink.


#### EXT-F05 — `closed_documented_external_limit` (A14, A28)

**Scope / bounded outcome.** Installed DSH PreToolDecision supports only allow/deny/cancel/ask; deny materializes a failed canonical result and concludeTurn is only for successful terminal results. The adapter therefore cannot turn a denied pre-execute call into a host-graceful end. Adapter fix is closed under F-05; this host API boundary is closed_documented_external_limit and explicitly warns the model/user through strict deny guidance.

**Evidence and controls.** EV-BOUND-F05 SHA-256 74345e3d58a10002ccbc39ffb6e4c543e1b39157c55fabd69071ba0e3ec280ac, schemaVersion2 match, 18/18 predicates; controlled canonical tool.pre through real adapter listener and real pinned worker validates strict deny reason/guidance, v2 attributed intent and structured warning, with negative controls on unsupported fields. D7 receipt independently confirms calls1-6. D7 gate remains shadow/blocked/ineligible, never upgraded to graceful-end enforcement. No live LLM/human obedience claimed.


#### F-06 — `closed_fixed` (A08, A09)

**Scope / bounded outcome.** Before: ralph/workflow were wrongly treated as canonical Agent subagent dispatch. Fix: preserve them as own raw tool names in their own catalog channel gated native_dispatch, emit matching event identities, keep Agent spawn policy separate, and bind alias/runtime/catalog conformance to a dated observed snapshot.

**Evidence and controls.** Fresh complete Node 580 passed including tool_catalog/catalog_alias/event normalization; fresh catalog/evidence group255 passed including test_tool_catalog conformance. EV-L5-003 corroborates raw identity policy. ralph/workflow are catalog-declared raw dispatch channels, not fabricated canonical Agent calls.


#### F-07 — `closed_fixed` (A07, A09, A28)

**Scope / bounded outcome.** Before: apply_patch could bypass file-tracking because pinned hooks consume one canonical file_path while native apply_patch DTO offers one input string and may address multiple files. Fix: strict installed DTO admission and conservative single unambiguous Add/Update target reporting; refuse in enforce every multi-target, delete/move/copy/conflicting/malformed case before tracking with PATCH_TRACKING_LIMITED + split-file repair guidance and zero partial targets. Shadow/off receive honest mode-labelled warning only and never fake enforcement.

**Evidence and controls.** EV-BOUND-F07 SHA-256 436650f4d2fb2c61c791961b236b0ec82dfea5117cf82ed966399b1db83b4569 schemaVersion2 match, 25/25 predicates across single-target positive controls, multi-target/delete/move/rename/copy, conflicting/dual-key/forged path, wrong-type and shadow/off controls. Fresh author complete Node 580 passed; boundaries 20 passed; catalog/evidence255 passed including alias contract. Controlled DTOs through real wire/worker only; no live patch executed. EXT-F07 documents pinned single-path limitation.


#### EXT-F07 — `closed_documented_external_limit` (A07, A28)

**Scope / bounded outcome.** Pinned PACT v4.9.9 track_files.py/file_tracker.py accept only one hook-facing file_path per call. Native installed DSH apply_patch is multi-target and this upstream contract does not admit an incremental target set. Closed as documented external boundary: enforce refuses untrackable forms visibly before execution, while shadow/off are honestly warning-only and may execute natively without tracking; no partial path or universal multi-target tracking is claimed.

**Evidence and controls.** EV-BOUND-F07 schemaVersion2 match25/25 records installed rc.4 apply_patch DTO shape and pinned tracker single-path sources read-only; controlled synthetic DTO execution through adapter wire + real Python worker confirms enforce strict deny guidance vs shadow/off honest pass-through warning. Fresh Node 580/boundaries 20. External limit is the unchanged pinned tracker contract/host shape, not an unfixed closure item; enforce is default offered policy and shadow mode limitation is disclosed.


#### F-08 — `closed_fixed` (A16, A17, A18)

**Scope / bounded outcome.** Before: a foreign PACT session starting with cwd in a shared checkout could overwrite another session's managed project-memory block in .claude/CLAUDE.md. Fix: pinned resolver/baseline RPC confirms exact managed document and project baseline; pure guard independently validates canonical paths, slug, baseline and managed ownership; private per-state-root lock serializes cooperative PACT lead initialization; live/unknown foreign owner block is preserved byte-exact while latest bytes outside are retained, atomic same-dir mode-preserving write plus readback/baseline coherence. Resolver/lock/safety failure skips ownership-mutating upstream hook with visible guard-unavailable while retaining fail-closed code/reason; restoration errors are explicit.

**Evidence and controls.** Official final namespace receipts EV-L7-001, EV-L7-003..008 etc (owned68, fresh deterministic probes) exercise pinned upstream resolver and real separate-process integration including foreign block preservation, user-content retention, symlink/cyclic/baseline confinement, forged-claim rejection, orphan lock manual recovery and unavailable fail-safe. Fresh author complete Node 580 passed including project_memory_guard/project_memory_integration; state138 passed including project_memory_resolver. Cooperative PACT startups are serialized. Caveat inside closed fix: in-flight observers may transiently see upstream pre-guard write until exact restoration, and uncooperative external writers can race merge/write; no cross-process atomicity against arbitrary non-PACT writers is claimed. Persistent clobber defect is closed_fixed.


#### F-09 — `closed_fixed` (A19)

**Scope / bounded outcome.** Before: task state operations and derived blocks could follow symlinks or escape confined task roots, enabling outside-path writes/removals. Fix: shared state_paths confinement and no-follow owned-regular-file checks on reads/writes/removals/locks; derived block confinement, root-alias restricted to actual root, canonical bounded ids, safe metadata names and astral-Unicode truncation.

**Evidence and controls.** Fresh author complete Node 580 passed including state_confinement/state_paths/tasks; official EV-L10-002/003 supporting evidence; negative controls cover leaf/parent/dangling symlinks, non-regular nodes, escaped derivedBlocks and hostile metadata names with outside victim bytes unchanged. Scope is DSH adapter task state under its state root, not OS sandbox against same-user malicious concurrent rename races.


#### F-10 — `closed_fixed` (A21)

**Scope / bounded outcome.** Before: worker socket parents/sockets and identity records were created under ambient umask/default file modes, allowing group/other access. Fix: private mode0700 adapter-owned socket parents, mode0600 AF_UNIX socket after bind, private identity parent and exclusive no-follow mode0600 identity temp fd write/fsync/fchmod then atomic replace/readback; strict configured paths fail typed without repair/relocation, overlong socket paths refused non-retryably before filesystem mutation.

**Evidence and controls.** Fresh author complete Node 580 passed including worker_private_state, worker_socket_path and worker_identity; state138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 supporting evidence. Negative controls cover ambient umask0022/0777, pre-existing permissive operator paths not silently repaired, symlink/FIFO/hardlink victims untouched, path length including UTF-8+NUL and real AF_UNIX bind limit. Cross-user hostile parent tampering is outside ownership scope.


#### L10-ADJ-01 — `closed_fixed` (A20)

**Scope / bounded outcome.** Adjacent hardening, not an established runtime-parity defect: team roster/inbox/removal state now validates member names via [A-Za-z0-9_-]+, caps identifiers at255 and extension-adjusted member names at250, enforces private/no-follow confinement and temporary-file private modes, rejecting traversal/symlink attacks without touching victims.

**Evidence and controls.** Fresh author complete Node 580 passed including team_confinement/state_confinement; boundary round-trip names and oversized/astral controls. This is requested defense-in-depth for team state ownership/permissions; no parity verdict is upgraded and no reachability as an exploitable PACT runtime path is claimed.


#### FCA-SCHEMA-01 / AF-02 — `closed_fixed` (A22)

**Scope / bounded outcome.** Before: frozen v1 receipts omitted required supersedes fields for four L7 receipts, used incomplete/imprecise environment/scope metadata, and audit pass was false. Fix: new versioned schema-v2 generator/auditor in new remediation namespace with explicit supersedes null/predecessors, factual child cwd, full forwarded whitelist and literal scope statements; archive lineage retained and frozen namespace never rewritten.

**Evidence and controls.** Official manifest SHA-256 05e11df6cfdbd03016ef74bf36d63fbe83d1ed8e8dad5bcfd6f34f8540de6a30/243445 bytes, generated2026-12-23T10:42:45Z inventoryUpdated 2026-12-23T10:44:26Z, inventory digest 5f4aae351c90e19ef0408f912e20be1a56c7b01a7936479503db2d7c7b785d14 count75. Audit SHA-256 575c3519acb202016f222850a6ecb736f5391146888b2737cfbdccde3e0b1b1a/50461 bytes pass=true audit_pass=true schema_errors0 errors[] warnings[] warningCount0 warningsDispositioned=true receiptsAudited75 manifestErrors[]; archive verification 48 objects/75 refs/errors[]. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50); boundaries exited 0: 20 passed, 1 warning in 52.67s.


#### AF-01 — `closed_fixed` (A15, A24)

**Scope / bounded outcome.** Before: evidence tooling had two independent defects: adapter forge readiness timer was invoked unawaited and could leak/unhandled-reject; frozen probe record_ok precedence raised AttributeError on controlled explicit forge absence. Fix: A15 awaited bounded typed readiness recording clearing timers/catching failures; A24 corrected versioned fork records explicit absent/timeout observation without changing frozen original bytes.

**Evidence and controls.** EV-AF01-ORIGINAL SHA-256 a96ca5805f4ccd2bd96f7cb2b12c9cc82a762f612b75c9cb90bb9b7f4ee4d8f6/18028 bytes match10 records the original immutable probe raising AttributeError at scenarios_a.py:313 under controlled forge=None, with frozen module interpreter binding to the executing driver runtime and frozen bytes unchanged. EV-AF01-RETRY SHA-256 8fb184353a13e2d33b9e364624011a861a5f0428413d5d6b6fe5c317feec35a2/18474 bytes match12 supersedes original, explicit forge_absent/not_applicable typed bounded timeout. Controlled explicit forge=None evidence only, not live host timing. Fresh author complete Node 580 passed including forge_readiness; boundaries exited 0: 20 passed, 1 warning in 52.67s including probe regression and both AF01 receipts. This was evidence/probe tooling, not a DSH parity defect.


#### AF-03 — `closed_verified_not_a_defect` (A27)

**Scope / bounded outcome.** Audit question whether existing_test_result receipts improperly support accepted parity. Verified not a defect: IVR-L6-007 is corroboration only; 62 fresh deterministic results support its context and zero accepted non-UNKNOWN verdicts depend on existing test evidence.

**Evidence and controls.** post-absorption dispositions SHA-256 92d5b5200f6fa4d82e8ffdf0c9d75aeaaa4863e351996c1c061ef0c6ca1e5e53/23765 bytes, generated 2026-12-23T10:44:31Z: evidenceClassCounts existing_test_result1 fresh_deterministic_probe62, verdict_dependency_count0, flaggedDependencies[], verdictChanged false, closureStatus closed_verified_not_a_defect. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50), including audit/dispositions guards. No frozen verdict upgraded.


#### AF-04 — `closed_verified_not_a_defect` (A27)

**Scope / bounded outcome.** Catalog counts audited: 60 EQUIVALENT tool rows consist of 26 canonical-mapped and 34 raw-passthrough results; remaining raw categories are honestly separated rather than inflating parity. Verified not a defect in accounting or frozen verdicts.

**Evidence and controls.** post-absorption dispositions: rawCatalogRowCount64, equivalentToolRowCount60, canonicalMappedEquivalentCount26, rawPassthroughEquivalentCount34, unknownRawPassthroughCount2, actionableMismatchCount2; closure verified_not_a_defect and verdicts unchanged. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50) including conformance/tool catalog tests.


#### AF-05 — `closed_verified_not_a_defect` (A27)

**Scope / bounded outcome.** Audit of intentionally divergent receipts confirmed they are recorded as scope-limited intentional divergences with explicit rationale, not silently normalized or counted as EQUIVALENT. Verified not a defect.

**Evidence and controls.** post-absorption dispositions inventories intentionalDivergenceReceiptCount8 and preserves rationale per receipt; frozen verdicts and raw outputs unchanged. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50) including dispositions consistency checks.


#### AF-06 — `closed_verified_not_a_defect` (A27)

**Scope / bounded outcome.** Audit of nonzero-exit receipts confirmed the four are expected negative/keyless controls (for example doctor missing credentials), not unreported infrastructure failures. Verified not a defect.

**Evidence and controls.** post-absorption dispositions records nonzeroExitCount4, nonzeroReceiptCount4 and expected nonzero disposition; raw expected exit codes preserved without normalization. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50).


#### VERIFY-B-L8-PROVENANCE-01 — `closed_fixed` (A23)

**Scope / bounded outcome.** Before: nine receipts referenced earlier record.mjs revisions whose bytes were not archived, so provenance could not be reproduced. Fix: content-addressed execution-script archive stores every newly executed revision before run read-only; receipts bind retained bytes and final recorder. New tooling closed_fixed; unrecoverable external historical bytes are separately EXT-EVIDENCE.

**Evidence and controls.** Final audit archiveVerification verifiedAt2026-12-23T10:44:26Z: archive_verify true, 48 content-addressed objects all mode0444/readOnly/hashMatchesName true totalling2,386,759 bytes, receiptReferenceCount75, errors[]. Audit object total collection above. Final retained L8 recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975; fresh EV-L8-015..019 bind archived recorder revisions. Provenance file SHA-256 bf88144840fa583c19fc6883dd2db19ebaab44f279b97c2a8595de59d7dc61f4/21968 bytes. R34 archive docstring correction does not change executable behavior. Fresh catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50); boundaries exited 0: 20 passed, 1 warning in 52.67s, including EV-BOUND-EVIDENCE.


#### EXT-EVIDENCE — `closed_documented_external_limit` (A23, A28)

**Scope / bounded outcome.** Nine old frozen L8 receipts referenced declared script hashes absent from the new content-addressed archive. Six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive; three are not retained. Missing bytes cannot be fabricated or retroactively archived; old verdicts are never upgraded. Proven with new tooling and recorded as closed_documented_external_limit.

**Evidence and controls.** provenance/ext-evidence.json SHA-256 bf88144840fa583c19fc6883dd2db19ebaab44f279b97c2a8595de59d7dc61f4/21968 bytes, generated2026-12-23T10:42:45Z: frozenCommit98959a6f2682f71ee35c705dddbdfed29d3964b3, frozen_unchanged true, oldReceiptCount9, affectedOldRowCount5 (TASK-01-mirror-write-through,TASK-02-metadata-merge,LIF-01-stop-agent-taskstop,LIF-02-wake-ledger,LIF-03-adoption-reconcile), oldVerdictsUpgraded0, externalEvidenceClosure closed_documented_external_limit. EV-BOUND-EVIDENCE SHA-256 8d5d94f53806349760dac162c24775c1b0b7583e41db95e221ae83612fa97026/34518 bytes match10 includes negative controls for nonexistent/fabricated old bytes and retained references not mislabeled as old receipt bytes. This is a transparent proven evidence limit, not an unfixed remediation action.


#### D1 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift: event.tool.fail honestLimit said only host isError reached the hook. Corrected claim-matrix to the actual typed frame tool.error={message,is_interrupt}, with bounded message and fail-closed interruption classification. Verdict stays DIFFERENT_ACTIONABLE with runtime-backed documented closure.

**Evidence and controls.** Tracked docs/conformance/claim-matrix.json and witness bindings updated. The working-tree post-absorption supplemental snapshot claims/claim-corrections.json has SHA-256 fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1, 426785 bytes, generated 2026-12-23T10:53:06.325Z, Plan Revision 41, run final-round38-22f60e0b, completeness complete, codeBinding verifiedAgainstCurrentFingerprint true at HEAD 8ae220f4a3f669dd4ac28525344f09c622465565 and canonical fingerprint 22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a/669, and records D1–D8 closed_fixed with verdictChanged false. It is supplementary provenance only, never an oracle, evidenceRef authority, eligibility certificate or closure authority; tracked docs/governance/tests are authoritative and the author did not edit the sidecar. Fresh author hermetic P_DOCS six-module group on the frozen post-absorption tree exited 0: 155 passed, 1 warning in 44.21s, including test_claim_matrix/test_docs_claims.


#### D2 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift/eligibility governance: merge_guard_pre actual enforced/proven mode persists, but promotion eligibility is a static human-maintained declaration justified only by exact current official F01 arm match on frozen source. Matrix/README/tests updated to current post-absorption receipt; old evidence confers no eligibility. Other modes unchanged.

**Evidence and controls.** post-absorption EV-RUNTIME-F01-ARMS SHA-256 3d2cee368fc21d6e16370d0f7d5d4773814155d77e2617efcdcec04ba019b92c, schemaVersion2, comparison match, 801/801 predicates true across 27 arms on exact canonical fingerprint 22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a/669 at HEAD 8ae220f4a3f669dd4ac28525344f09c622465565. gate-matrix and render-tested tables, witness bindings/current supplemental provenance/tests updated. Fresh author docs-truth group exited0: 155 passed, 1 warning in 44.21s. No automatic certification or policy mode changed.


#### D3 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift: wait_filler_gate description was narrowed to deterministic-core parity actually probed, explicit host/policy/fault/doctor evidence blockers and low-priority rationale; remains shadow/blocked/ineligible rather than implying general parity.

**Evidence and controls.** gate-matrix.json and rendered DSH documentation updated consistently; fresh author P_DOCS group 155 passed including test_gate_matrix and docs evidence ledger. Frozen verdict/mode/eligibility not upgraded.


#### D4 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift: worktree_guard separates conditional deterministic hook parity when PACT_WORKTREE_PATH is present from installed-host activation reachability, which remains UNKNOWN; retains shadow/ineligible and UNVERIFIED-1 rather than claiming active host coverage.

**Evidence and controls.** gate-matrix.json and rendered table/docs updated; fresh author P_DOCS group 155 passed. This is closure of a docs overclaim, not a product runtime change or upgrade of frozen UNKNOWN.


#### D5 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift: dispatch_gate raw read list no longer claims team_name exists on agent.spawn.pre; actual pinned gate reads subagent_type/name/prompt and resolves session team/registered names/assigned tasks from scratch context and team config. Documentation/matrix aligned to that payload/resolver split.

**Evidence and controls.** gate-matrix.json, rendered docs and tests aligned; the current working-tree post-absorption supplemental sidecar (SHA-256 fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1, 426785 bytes, generated 2026-12-23T10:53:06.325Z, Plan Revision 41, run final-round38-22f60e0b) records D5 closed_fixed with verdictChanged false, but is supplementary provenance only and confers no authority; tracked docs/tests are authoritative. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s, including tests pinning matrix rendering. No new host fields fabricated.


#### D6 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift: handoff_ordering_gate raw composite owner+addBlockedBy is not expressible through normalized DSH team_task_update; raw variety-deny branch cannot fire from normalized frames. Docs now record this honestly; independent F-02 host fix visibly refuses unsupported composite update without mutation and renders inject diagnostics where supported.

**Evidence and controls.** gate-matrix.json/docs and tests aligned; the current working-tree post-absorption supplemental sidecar (SHA-256 fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1, 426785 bytes, generated 2026-12-23T10:53:06.325Z, Plan Revision 41, run final-round38-22f60e0b) records D6 closed_fixed with verdictChanged false, but is supplementary provenance only and not authoritative; tracked docs/tests govern. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s, and real-wire F-02 verification is covered by the fresh author Node suite including turn_stop/turn_stopping/pre_advisories. Frozen gate mode/verdict unchanged; no false claim raw hook parity.


#### D7 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift: acceptance_stall_launcher witness refreshed from stale Claude-only evidence to fresh deterministic real adapter bridge calls1-6 with pinned v4.9.9 launcher. Documentation records enforce thresholds and v2 attributed intent/guidance, shadow all-next diagnostics only, installed host graceful end external, gate shadow/ineligible. Measured logs permit one one-time structured info C2 session-identity export only on enforce call1; every other call expects warn-level/turn diagnostics with no info entry.

**Evidence and controls.** Official post-absorption EV-RUNTIME-D7-CALLS SHA-256 515e9f2331f2e8e15d4e3c4edc947afde52cd544c6817c9cc8a356cc24332089 schemaVersion 2 match 209/209 predicates. Measured log expectations: only enforce call1 may carry the single structured info C2 session-identity export (exported CLAUDE_CODE_SESSION_ID), alongside an unrelated bootstrap shadow warning; enforce call2 only that warning; enforce calls3-4 no logs; enforce calls5-6 one attributed turn_stop_requested warning each. Shadow emits warn-only diagnostics: one bootstrap warning each on calls1-2; one acceptance-stall advisory each on calls3-6; and calls5-6 each carry both that advisory and an attributed turn_stop_requested warning (two entries each); all info entries outside the one enforce-call1 C2 allowance are rejected as unexpected. acceptance_stall_launcher remains shadow/blocked/ineligible diagnostic guidance only, never steering or forced graceful end. Matrix/README/plan synchronized; the current working-tree post-absorption supplemental sidecar (SHA-256 fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1, generated 2026-12-23T10:53:06.325Z, Plan Revision 41) is supplementary provenance only, records D7 closed_fixed with verdictChanged false and confers no authority beyond tracked docs/tests. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s; official boundary receipt EV-BOUND-F05 is retained. No frozen verdict promoted and no claim shadow enforces.


#### D8 — `closed_fixed` (A29)

**Scope / bounded outcome.** Claim drift/docs accuracy: validate_handoff unsupported DSH inputs/capability declared as explicit product-scope row citing docs, while keeping bounded verdict shadow/ineligible; no DSH SubagentStop control channel exists and observe-only subagent/end forwards no required transcript/final-message/job fields. Runtime warning is not claimed; external boundary in EXT-D08.

**Evidence and controls.** docs/platforms/unsupported.md product-scope row, docs/platforms/dsh.md matrix and test_docs_unsupported/test_claim_matrix updated; the current working-tree post-absorption supplemental sidecar (SHA-256 fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1, 426785 bytes, generated 2026-12-23T10:53:06.325Z, Plan Revision 41, run final-round38-22f60e0b) notes D8 closed_fixed with verdictChanged false but is supplementary provenance only and not authoritative; tracked docs/tests govern. Fresh author P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s, including exact availability/literal citation guards. EV-BOUND-D08 receipt confirms docs-only visibility and discarded inputs; verdict unchanged.


#### T-01 — `closed_fixed` (A30)

**Scope / bounded outcome.** README release status corrected and refreshed for the post-absorption source: v0.11.1 is the current released version with GitHub release artifacts and PyPI verified. Absorbed pinned PACT v4.9.9 (vendor c56c722b) is not released and not claimed verified as a release; v0.11.1 release evidence is never cited as PACT v4.9.9 release parity. Prior README broad published/M0-M6 wording remains superseded while historical release evidence stays accurately scoped.

**Evidence and controls.** README, docs/roadmap.md, docs/latency.md and docs/architecture/absorb-upstream-v4.9.9.md aligned; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s, including test_docs_claims/test_docs_evidence_ledger.


#### T-02 — `closed_fixed` (A30)

**Scope / bounded outcome.** Latency figures labeled prominently historical PACT v4.8.36 measurements (4.1-4.8s first run, 201-380ms steady, 28-31ms warm, recorded 2026-12-03 when five PreToolUse hooks existed; six since v4.9.4 acceptance_stall_launcher). Not presented as current PACT v4.9.9 or DSH 0.3.0-rc.4 performance; docs/latency.md and README state the figures have not been re-measured on PACT v4.9.9.

**Evidence and controls.** README inline historical label and docs/latency.md prominent qualification aligned; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s including docs claims/ledger checks. No new latency measurement invented.


#### T-03 — `closed_fixed` (A30)

**Scope / bounded outcome.** Catalog evidence profile preserved as dated observed snapshot dshVersion 0.2.2-rc.5 / profile pact / agentPreset null / captureScope sdk-bindings at 2026-12-02. Veto-capable count scoped to that capture (2 of 14 historical gate/policy rows) rather than falsely claiming current 15-row coverage; doctor old-version wording visibly dated. Current independent runtime source/fingerprint is separately stated.

**Evidence and controls.** claim-matrix/profile/catalog tests aligned to the dated observed snapshot without fake restamp; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s and fresh P_CATALOG_EVIDENCE group exited 0: 255 passed, 1 warning in 170.98s including test_tool_catalog conformance.


#### T-04 — `closed_fixed` (A30)

**Scope / bounded outcome.** UNASSESSED raw catalog observations kept explicitly scoped as warning, not parity or release guarantees; roadmap catalog caveat retained.

**Evidence and controls.** docs/platforms/dsh.md and roadmap text reconciled; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s. No verdict silently upgraded.


#### T-05 — `closed_fixed` (A30)

**Scope / bounded outcome.** Release evidence scope corrected and refreshed: CHANGELOG v0.11.1 evidence was verified on upstream PACT v4.9.4; absorbed pinned PACT v4.9.9 (vendor c56c722b) is unreleased, so v0.11.1 is never cited as v4.9.9 release-parity proof. RELEASED_PIN_VERSIONS history remains accurate.

**Evidence and controls.** CHANGELOG, docs/roadmap.md, README, docs/latency.md and docs/architecture/absorb-upstream-v4.9.9.md pinned v4.9.9 source/evidence labels aligned; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s including truth ledger guards.


#### T-06 — `closed_fixed` (A30)

**Scope / bounded outcome.** Roadmap generic/MCP tier row corrected to agree with Tier0 implemented / Tier1 planned truth, matching G-17/plan; no T1 implementation implied.

**Evidence and controls.** docs/roadmap.md amended and tier tests reconciled; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s including test_tier_declarations.


#### T-07 — `closed_fixed` (A30)

**Scope / bounded outcome.** Count claims scoped and dated: current matrix has 15 rows (13 gates + 2 policies; 14 historical); G-03 enumerates 35 registrations with doctor reporting 34 reachable / 1 declared unsupported on 13 manifest event names (earlier 34/33 historical); README/roadmap current harness 0.11.1 pinned to PACT v4.9.9 records 35 hook registrations on 13 manifest event names across 29 PACT modules; python/tests/test_docs_evidence_ledger.py pins P8_COLLECTED = 1888 freshly collected tests at the current source pin (collected count, not passed count; skip inventory unchanged); v0.10.0 recorded 36 lifecycle checks / 0 failures is historical, not a fresh v4.9.9 tree count; G-41 historical 35 lane checks retained as history.

**Evidence and controls.** README/docs roadmap/latency/absorb-upstream-v4.9.9/CHANGELOG current labels reconciled; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s including docs claims/evidence ledger, and fresh targeted six-module group exited 0: 149 passed, 1 warning in 36.28s including test_docs_evidence_ledger and test_claim_matrix. No new counts invented.


#### T-08 — `closed_fixed` (A30)

**Scope / bounded outcome.** Release publication wording made exact: v0.11.1 PyPI verified and GitHub release artifacts present; npm publish job succeeded but registry propagation recorded as awaiting confirmation at close-out, not claimed independently verified.

**Evidence and controls.** README/CHANGELOG release wording reconciled without upgrading registry state; fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s including test_docs_claims. Fresh authorized registry check is not fabricated.


#### F1 — `closed_fixed` (A25)

**Scope / bounded outcome.** Before: test_doctor_github test_a_post_auth_timeout_is_unreachable relied on0.2s timeout against cold gh exec around0.28s, so correct product behavior could be flaky. Test now controls clock/subprocess boundary deterministically, keeps production timeout unchanged and separately asserts fast-success plus timeout returns typed unreachable rather than raising.

**Evidence and controls.** Fresh author post-absorption state group observed exit0 138 passed, 1 warning in 38.18s including test_doctor_github.py. Positive/negative branches retained; no production timeout weakened.


#### F2 — `closed_fixed` (A26)

**Scope / bounded outcome.** Before: test_the_unsupported_warning_reaches_the_doctor patched DSH_HOME but read live PACT activation state under real home, so host state could leak into assertions. Test now isolates all relevant HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR roots and seeds a hostile decoy live record proving isolation.

**Evidence and controls.** Fresh author post-absorption state group observed exit0 138 passed, 1 warning in 38.18s including test_event_coverage.py. Hostile decoy cannot affect measured T2/registration/warning counts.


#### EXT-D08 — `closed_documented_external_limit` (A28, A29)

**Scope / bounded outcome.** Installed DSH has no Claude-Code SubagentStop hook-control channel exposing transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. Observe-only Cordis subagent/end carries a distinct provider payload; validate_handoff cannot receive these inputs and adapter forwards only provider/stopReason, discarding the rest. Docs visibility only, no runtime warning. Closed as documented external product boundary; reporting defect D8 is separately fixed.

**Evidence and controls.** EV-BOUND-D08 SHA-256 f1ac8fd78951ade1c2fd423d78b7d5f8d8e77870beabc8335f2f4f91858abbdc/29287 bytes schemaVersion2 match11/11 predicates validates installed rc.4 ASAR absence/observe-only shape and real-worker discarded inputs, with negative controls type mutation/token scan. Fresh boundaries exited 0: 20 passed, 1 warning in 52.67s; fresh P_DOCS group exited 0: 155 passed, 1 warning in 44.21s. Docs-only visibility limitation disclosed; no fake Capability enum or runtime diagnostic claimed.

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

All 31 actions are recorded with status `verified`; 30 are linked from closure rows and A31 is the cross-cutting final closure-verification/delivery action. Evidence refs identify direct receipt IDs or repository-relative artifacts validated by the strict verifier. Every listed command is an author-observed fresh post-absorption frozen-source hermetic targeted group; exit codes and summaries are copied from measured output. The command tables below were checked against the machine JSON by the closure report renderer.

### A01 — `verified`

Added the explicit envelope capability/version surface: public contract envelope version 2 is emitted only for typed turn_stop directives; turn_stop requires continue=false and a bounded sanitized stop_reason. Existing version-1 strictness is retained, and directive/envelope capabilities are advertised to the worker client so older consumers cannot silently receive or accept a v2 intent.

**Evidence refs.** artifact python/src/pact_harness/contract/directives.py; artifact python/src/pact_harness/contract/codec.py; artifact python/src/pact_harness/contract/__init__.py; artifact python/tests/test_turn_stop_contract.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A02 — `verified`

The pure hook-output decoder now recognizes only a top-level boolean continue=false with a bounded sanitized stopReason and emits typed turn_stop in addition to any ordinary refusal. stopReason alone, continue=true and non-boolean continue do not stop; AST payload-extraction coverage is extended to the new top-level sites and limits.

**Evidence refs.** artifact python/src/pact_harness/runtime/decode.py; artifact python/tests/test_decode.py; artifact python/tests/test_turn_stop_decoder.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |

### A03 — `verified`

The pure engine folds typed turn_stop as additive intent after ordinary refusals, preserving deny ordering and origin attribution without turning it into a new veto-capable decision. It emits strict v2 only when turn_stop is present; ordinary envelopes remain v1.

**Evidence refs.** artifact python/src/pact_harness/engine.py; artifact python/tests/test_engine.py; artifact python/tests/test_turn_stop_engine.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A04 — `verified`

The Python worker advertises supported envelope versions and the turn_stop directive capability. The JS worker negotiates v2, fails closed with explicit typed capability errors for missing or skewed capabilities instead of silently dropping intent, and the adapter package declares version 0.12.0 in this delivery tree.

**Evidence refs.** artifact python/src/pact_harness/runtime/warm.py; artifact adapters/dsh/lib/worker.js; artifact adapters/dsh/package.json; artifact python/tests/test_worker_capability.py; artifact adapters/dsh/test/turn_stop.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

### A05 — `verified`

DSH foreground/result normalization now uses descriptor-only raw admission: only original ordinary plain records with own enumerable string-key data descriptors (and dense ordinary arrays where consumed) are traversed; getters are never invoked and custom prototypes, symbols, non-enumerable fields, proxies and exotics are refused. Affirmative plain foreground success normalizes to flat Bash stdout/stderr/interrupted=false while uncertain terminal states remain conservatively wrapped; failure of raw admission cannot impersonate omitted input or mint/consume a merge token. Fresh official post-absorption EV-RUNTIME-F01-ARMS is schemaVersion 2, comparison match, SHA-256 3d2cee368fc21d6e16370d0f7d5d4773814155d77e2617efcdcec04ba019b92c, 405481 bytes / 9476 lines, 801/801 predicates true across 27 arms: retireAfterPost=4, keepActiveAfterPostUntilNextAllowedCall=22, neverMintedAskCancelDoNotMint=1. Controls are five positive and twenty-four negative narrative notes, not extra arms; 801 predicates comprise 774 arm-scoped plus 25 legacy-control and 2 structure predicates. The receipt is controlled rc.4-shaped fixtures through real adapter wire/worker/pinned hooks, not a live GUI or live host tool invocation. Fresh author post-absorption contract group: 204 passed; runtime group: 101 passed; complete Node 580 passed, zero fail/cancelled/skipped/todo.

**Evidence refs.** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/wire.test.js; receipt EV-RUNTIME-F01-ARMS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A06 — `verified`

Canonical Skill normalization maps only an own native args.name of pact-pin-memory or pact-prune-memory to the pinned hook vocabulary PACT:pin-memory or PACT:prune-memory. A client-forged args.skill is removed as untrusted and never wins; unrelated names/types are untouched, and the real pinned writer-oracle controls corroborate the mapping (EV-L5-005).

**Evidence refs.** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; receipt EV-L5-005

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |

### A07 — `verified`

apply_patch reporting is closed as a truthful single-target tracking fix over the pinned single-path hook contract. Descriptor-only raw admission and a strict installed-only native DTO own-key gate accept input:string plus optional non-addressing sandbox_permissions/justification strings; conflicts, legacy/forged addressing keys or extra own keys fail visibly. A conservative canonical recognizer maps only one unambiguous Add File or Update File target to args.file_path. In enforce mode every limited or malformed installed DTO returns strict deny PATCH_TRACKING_LIMITED with explicit split-into-single-Add/Update guidance before worker/ask and logs one structured warning, with raw native args untouched and zero partial tracked targets. In shadow/off no refusal is fabricated: raw args remain unchanged, zero partial tracking occurs and an honest mode-labelled warning is logged. Fresh EV-BOUND-F07 is match, SHA-256 436650f4d2fb2c61c791961b236b0ec82dfea5117cf82ed966399b1db83b4569, 97902 bytes, 25/25 predicates, with positive and negative controls over installed-shaped synthetic DTOs; this evidence does not execute a patch.

**Evidence refs.** artifact adapters/dsh/lib/tools.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/apply_patch_oracle.test.js; artifact adapters/dsh/test/catalog_alias.test.js; receipt EV-BOUND-F07

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |

### A08 — `verified`

Installed-authoritative event projections preserve ralph and workflow as their own raw tool/event identities in their dispatch channel and keep canonical Agent spawn semantics separate. tool.fail maps to typed tool.error {message,is_interrupt}. The structured adapter classification is tri-state: is_interrupt is true when exec.signal.aborted === true, when error.info.name is 'AbortError', or when error.info.code is the installed code 'ABORTED' or 'ABORTED_BEFORE_DISPATCH' (the installed constants are ABORTED and ABORTED_BEFORE_DISPATCH, without a TOOL_ prefix); it is false when exec.signal is explicitly non-null with aborted === false or when error.info is an object with a non-empty string name or code that did not match; otherwise unknown or malformed evidence yields is_interrupt: null in the structured event. The Python legacy frame preserves a boolean is_interrupt and fails closed to true for a missing or non-boolean (including structured null) value, so an unknown failure does not retire a possibly-interrupted merge token. The canonical raw error contract remains untouched. Fresh official post-absorption EV-RUNTIME-F01-ARMS (SHA-256 3d2cee368fc21d6e16370d0f7d5d4773814155d77e2617efcdcec04ba019b92c) is schemaVersion 2 match with all 27 arms, 801/801 predicates true, bound to frozen fingerprint 22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a over 669 files at tracked HEAD 8ae220f4a3f669dd4ac28525344f09c622465565. Fresh author contract: 204 passed; runtime: 101 passed; complete Node 580 passed.

**Evidence refs.** artifact adapters/dsh/lib/events.js; artifact adapters/dsh/test/tool_normalization.test.js; artifact adapters/dsh/test/event_coverage.test.js; receipt EV-RUNTIME-F01-ARMS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A09 — `verified`

The tool catalog explicitly declares runtime-validated aliases (apply_patch, pwsh, str_replace_editor) and records ralph/workflow as own raw names in the tool channel gated native_dispatch rather than pretending they are canonical Agent dispatch. Conformance checks runtime/event/catalog equality, alias admission and the dated observed SDK-binding snapshot. Fresh author complete Node 580 passed; catalog/evidence pytest: 255 passed.

**Evidence refs.** artifact adapters/dsh/lib/tool-catalog.json; artifact python/src/pact_harness/conformance/catalog.py; artifact adapters/dsh/test/catalog_alias.test.js; artifact python/tests/test_tool_catalog.py; receipt EV-L5-003

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 170.98s (0:02:50). |

### A10 — `verified`

The Python DSH legacy hook frame flattens a structured error to its message string for pinned hook consumption and carries typed is_interrupt fail-closed when unknown, while the structured event contract remains separately typed. Fresh author contract group: 204 passed; runtime group: 101 passed.

**Evidence refs.** artifact python/src/pact_harness/adapters/dsh.py; artifact python/tests/test_dsh_legacy_frame.py; artifact python/tests/test_dsh_adapter.py; receipt EV-RUNTIME-F01-ARMS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A11 — `verified`

The pure decisions projection evaluates independent per-origin enforce/shadow/off/unattributed turn_stop intent ahead of block policy. Only a validated raw origin gate is authority; rendered hook/gate/reason diagnostics are sanitized and bounded. Enforced origin contributes stop guidance only alongside an existing enforced strict deny; shadow/off never fabricate or enforce, and missing/unattributed origin never suppresses an enforced block. Fresh official post-absorption EV-RUNTIME-D7-CALLS SHA-256 515e9f2331f2e8e15d4e3c4edc947afde52cd544c6817c9cc8a356cc24332089, 194878 bytes / 2566 lines, schemaVersion 2 match, 209/209 predicates true, calls 1-6 in enforce and shadow through real adapter wire/HarnessWorker/Python worker/pinned launcher. Enforce returns next,next,deny,deny,deny,deny: calls1-2 next; calls3-4 strict deny without turn_stop; calls5-6 strict deny plus structured v2 turn_stop and PACT_TURN_STOP_GUIDANCE. Shadow returns next for all six with attributed shadow intent only, never enforcement. Measured log expectations: enforce call1 contains exactly the one-time structured info C2 session-identity export (exported CLAUDE_CODE_SESSION_ID for the lead session) plus an unrelated bootstrap shadow warning; enforce call2 only that bootstrap warning; enforce calls3-4 have no logs; enforce calls5-6 each have one attributed turn_stop_requested warning. Shadow emits warn-level diagnostics only: one bootstrap warning each on calls1-2; one acceptance-stall advisory warning each on calls3-6; and calls5-6 each additionally carry one attributed turn_stop_requested warning alongside that advisory (two warn entries on each of shadow calls5-6). The single info-level session-export entry is allowed only on enforce call1; any info entry on any other call, or missing/duplicate/retitled/wrong-session/wrong-level/extra info on enforce call1, is rejected. Remaining entries must be warn-level structured diagnostics. The receipt asserts validated structured diagnostics/guidance, never host graceful ending. Fresh author complete Node 580 passed; runtime: 101 passed.

**Evidence refs.** artifact adapters/dsh/lib/decisions.js; artifact adapters/dsh/test/turn_stop.test.js; artifact adapters/dsh/test/pre_advisories.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A12 — `verified`

Pre-execute admitted inject directives render once in order through exec.agent.inject; notify remains a bounded operator/developer warning rather than fabricated model injection. Refusal suppresses advisories. Absent/failing sinks produce structured not-delivered diagnostics, deny is never converted to deferContext, and unsupported composite owner+dependency team_task_update is visibly refused without mutation. EV-L5-008 and fresh complete Node 580 passed corroborate this action; runtime receipt is in A11/A14.

**Evidence refs.** artifact adapters/dsh/index.js; artifact adapters/dsh/test/pre_advisories.test.js; receipt EV-L5-008

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

### A13 — `verified`

F-04 turn-stopping derivation and guarded delivery are adapter-owned. Optional Cordis services are read fail-safe through ctx.get inside try/catch (plain-object ctx.jobs only for tests), never by an unguarded undeclared property read. The jobs list is shape-validated and bounded with a timeout; only active caller-owned jobs map to canonical background_tasks. For the hook-facing projection installed stopping normalizes to running without mutating raw host JobView, and the pinned lead guard may steer at most once per turn; enforce may steer, shadow never steers. Absent, throwing, rejecting, invalid or hanging service logs visible structured JOBS_SERVICE_UNAVAILABLE and never invents an empty success; no session_crons schema is fabricated. Pending turn-stop handlers are disposed/cancelled with their retained turn-steer removed, avoiding stale cleanup or disposal leaks. post-absorption EV-BOUND-F04 SHA-256 e4cbdfe45218967bb529294796cc47e51f8a9f6ce31268373f3f66301376511d, 63441 bytes, match, 32/32 predicates, controls include absent service warning/no empty list, rejecting list, invalid shape and hanging timeout through real adapter worker with installed-shaped optional service. Live PACT plugin-context reachability and live LLM steering were not measured; the delivered warning is operator/developer logger.warn only, so the stronger user/model-visible warning criterion F-ARCH-02 remains unmet external scope. Fresh author complete Node 580 passed; boundaries 20 passed; runtime 101 passed.

**Evidence refs.** artifact adapters/dsh/index.js; artifact adapters/dsh/test/turn_stopping.test.js; receipt EV-BOUND-F04; receipt EV-RUNTIME-D7-CALLS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A14 — `verified`

Enforced-origin turn_stop contributes explicit PACT_TURN_STOP_GUIDANCE only to an existing enforced strict deny; shadow/off/unattributed never produce guidance or host effects. Pre-execute attaches bounded sanitized rendered diagnostics to an enforced deny and logs attributed delivery; shadow emits attributed shadow warnings and does not steer. Turn-stopping origin is independently evaluated. Fresh official post-absorption EV-RUNTIME-D7-CALLS SHA-256 515e9f2331f2e8e15d4e3c4edc947afde52cd544c6817c9cc8a356cc24332089, 194878 bytes, match 209/209 predicates: enforce calls 5-6 include strict deny plus structured v2 turn_stop gate acceptance_stall_launcher and guidance; shadow returns next and never enforces. The raw F trace has zero literal turn_stop_requested occurrences; the raw D trace contains sixteen literal turn_stop_requested occurrences across eight raw log entries, corresponding to four distinct (scenario, call) warning deliveries (enforce calls 5-6 and shadow calls 5-6) and two unique message texts (shadowed false/true). Measured D7 logs allow exactly one info-level entry: the intentional one-time structured C2 session-identity export (CLAUDE_CODE_SESSION_ID) on enforce call1 only, alongside an unrelated bootstrap shadow warning. Enforce call2 logs only that bootstrap warning, enforce calls3-4 emit no logs, and enforce calls5-6 emit one attributed turn_stop_requested warning each. Shadow calls are warn-only: one bootstrap warning each on calls1-2; one acceptance-stall advisory each on calls3-6; and calls5-6 each carry both that advisory and one attributed turn_stop_requested warning (two warn entries each). Any info entry on another call, or missing/duplicate/retitled/wrong-session/wrong-level/extra info on enforce call1, is rejected; all remaining entries must be warn-level/turn as measured. Fresh EV-BOUND-F05 SHA-256 74345e3d58a10002ccbc39ffb6e4c543e1b39157c55fabd69071ba0e3ec280ac, 38011 bytes, match 18/18 predicates validates strict host PreToolDecision shape and explicit guidance only. Neither receipt claims an installed-host graceful turn end; EXT-F05 retains that boundary. Fresh author complete Node 580 passed; runtime 101 passed; boundaries 20 passed.

**Evidence refs.** artifact adapters/dsh/lib/decisions.js; artifact adapters/dsh/index.js; artifact adapters/dsh/test/turn_stop.test.js; receipt EV-RUNTIME-D7-CALLS; receipt EV-BOUND-F05

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |

### A15 — `verified`

Forge-readiness recording is awaited with a bounded typed outcome, clears timers of every kind (including an unref'd timer), catches/logs failures and never allows an unhandled readiness rejection or invents a record. Fresh EV-AF01-ORIGINAL retains the frozen probe baseline failure as predecessor evidence; corrected EV-AF01-RETRY records explicit typed forge_absent/not_applicable observation and typed bounded timeout separately. Fresh author complete Node 580 passed; boundaries 20 passed.

**Evidence refs.** artifact adapters/dsh/lib/forge_readiness.js; artifact adapters/dsh/index.js; artifact adapters/dsh/test/forge_readiness.test.js; receipt EV-AF01-ORIGINAL; receipt EV-AF01-RETRY

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |

### A16 — `verified`

The Python project-memory RPC loads pinned upstream resolve_managed_document and claude_md_drift logic under plugin_root, validates the pinned baseline filename and enforces lexical then canonical strict-descendant confinement with OS symlink-loop detection for state root and baseline. It resolves the exact managed project document (including enclosing checkout or canonical root candidate) and the project baseline path rather than guessing user-global state; cyclic pinned session leaf yields typed pathless ERROR_MISMATCH resolver_mismatch before baselinePath, while generic non-loop RuntimeErrors retain distinct handling. Resolver validation is point-in-time and its returned assertions are revalidated by JS guard. Fresh EV-L7-005 and other L7 evidence; author state group included project_memory_resolver tests and observed 138 passed; complete Node 580 passed.

**Evidence refs.** artifact python/src/pact_harness/runtime/project_memory.py; artifact python/src/pact_harness/runtime/warm.py; artifact adapters/dsh/lib/worker.js; artifact python/tests/test_project_memory_resolver.py; receipt EV-L7-005

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_STATE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 38.18s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

### A17 — `verified`

The pure project-memory guard confines target/owner discovery, independently derives pinned project-slug and baseline identity instead of trusting RPC claims, and provides exact-byte managed ownership parsing, conservative live/unknown foreign-owner decisions, atomic readback and a manual-only orphan-guard error. Forged claims cannot redirect targets or overwrite docs/artifacts/baselines. Its conservative Markdown ownership rules avoid deleting or attributing unproven user content; cooperative merge preserves foreign managed blocks exactly while retaining latest bytes outside the block. Fresh author complete Node 580 passed.

**Evidence refs.** artifact adapters/dsh/lib/project-memory-guard.js; artifact adapters/dsh/test/project_memory_guard.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

### A18 — `verified`

Lead session.start initialization is guarded before the ownership-mutating upstream hook. If verified resolution, locking or safe-target checks fail, the adapter skips that mutating upstream hook with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE while preserving the original fail-closed code/reason. Under a private per-state-root lock a live or unknown foreign owner's managed block is preserved byte-exact while latest host bytes outside it are retained, atomically written with mode preservation and readback, with coherent project baseline; verified own/reclaimable blocks are handled and restore errors are visible PACT_PROJECT_MEMORY_RESTORE_FAILED. In-flight teammates can transiently observe the upstream pre-guard write before restoration; cooperative PACT startups are serialized, but uncooperative external writers can race merge/write. That visibility race is disclosed inside this closed fix and is not claimed as cross-process atomic exclusion of uncooperative writers. Fresh author complete Node 580 passed; state group 138 passed including real separate-process project-memory integration controls. EV-L7-001 etc.

**Evidence refs.** artifact adapters/dsh/index.js; artifact adapters/dsh/lib/project-memory-guard.js; artifact adapters/dsh/test/project_memory_integration.test.js; artifact python/tests/test_project_memory_resolver.py; receipt EV-L7-001

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_STATE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 38.18s. |

### A19 — `verified`

Task state accesses use shared confinement and no-follow owned-regular-file checks: leaf or parent symlinks, dangling/non-regular nodes and escaped derivedBlocks are refused while writes/removals leave outside victim bytes unchanged. Root aliases are permitted only for the root itself, public task-id boundaries are canonicalized and bounded, metadata merge handles hostile names such as __proto__ as data, and task IDs with astral Unicode are truncated safely without splitting encoding. Fresh author complete Node 580 passed; official EV-L10-002/003 remain supporting evidence.

**Evidence refs.** artifact adapters/dsh/lib/state_paths.js; artifact adapters/dsh/lib/tasks.js; artifact adapters/dsh/test/state_confinement.test.js; receipt EV-L10-002; receipt EV-L10-003

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

### A20 — `verified`

Adjacent team-state hardening only, not an established runtime-parity defect: team roster/inbox/removal paths enforce name allowlist [A-Za-z0-9_-]+, MAX_IDENTIFIER_LENGTH=255, INBOX_LEAF_EXTENSION='.json' and MAX_MEMBER_NAME_LENGTH=250; no-follow private checks refuse symlink/traversal and leave victims unchanged; safe temporary writes use private modes and round-trip boundary names. Fresh author complete Node 580 passed, including team_confinement and state confinement tests.

**Evidence refs.** artifact adapters/dsh/lib/team.js; artifact adapters/dsh/test/team_confinement.test.js

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

### A21 — `verified`

Private worker state is hardened end to end: adapter-owned socket parents mode 0700, AF_UNIX sockets mode 0600 after bind, identity directories private and identity records written through an exclusive no-follow mode-0600 fd, fsynced and atomically replaced. Strict operator-configured paths are not silently repaired or relocated; bounded adapter-derived paths validate ownership. Typed non-retryable WORKER_SOCKET_PATH_TOO_LONG and HarnessWorker typed startup errors fail before unsafe filesystem changes. Fresh author complete Node 580 passed including worker_private_state and worker_socket_path; state Python group 138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 remains supporting.

**Evidence refs.** artifact adapters/dsh/lib/worker.js; artifact python/src/pact_harness/runtime/warm.py; artifact python/src/pact_harness/runtime/worker_identity.py; artifact adapters/dsh/test/worker_private_state.test.js; artifact python/tests/test_worker_private_state.py; artifact python/tests/test_worker_identity_private.py; receipt EV-L10-001

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |
| `P_STATE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 38.18s. |

### A22 — `verified`

The versioned evidence schema-v2 generator/auditor emits only into the new remediation namespace, preserves the frozen audit namespace read-only, and corrects FCA-SCHEMA-01/AF-02: explicit supersedes (null or predecessor), factual cwd, full forwarded environment whitelist and literal scope statements. Final official post-absorption evidence measured on disk: manifest SHA-256 05e11df6cfdbd03016ef74bf36d63fbe83d1ed8e8dad5bcfd6f34f8540de6a30, 243445 bytes/7292 lines, generated 2026-12-23T10:42:45Z, inventoryUpdated 2026-12-23T10:44:26Z, schemaVersion 2, namespace docs/review/dsh-parity-remediation-2026-12-17/evidence, 68 owned receipts (63 freshEquivalent + 5 freshL8) plus 7 additive = 75, omittedReceipts []. Canonical receipt inventory digest 5f4aae351c90e19ef0408f912e20be1a56c7b01a7936479503db2d7c7b785d14/75. Independent audit SHA-256 575c3519acb202016f222850a6ecb736f5391146888b2737cfbdccde3e0b1b1a, 50461 bytes/1150 lines, generated 2026-12-23T10:44:26Z: pass/audit_pass true, schema_errors 0, errors [], warnings [], warningCount 0, warningsDispositioned true, receiptsAudited 75 = owned68 + additive7, comparison match74/divergence1 with EV-L8-016 raw divergence preserved, manifestErrors []. Archive verification at audit time: 48 content-addressed objects, sumBytes 2386759, errors [], all verified read-only mode 0444, hashMatchesName true, receiptReferenceCount75, errors []. Official evidence on disk is 230 regular files / 17,283,378 bytes and no symlinks. The frozen namespace was not edited. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50); boundaries exited 0: 20 passed, 1 warning in 52.67s.

**Evidence refs.** artifact tools/parity_evidence/receipts.py; artifact tools/parity_evidence/cli.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 170.98s (0:02:50). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |

### A23 — `verified`

Every executed tool script revision is archived content-addressed before execution in mode 0444 by anchored point-in-time POSIX directory-descriptor operations below the intentionally resolved archive-root prefix. New objects use a same-directory exclusive random temporary, O_NOFOLLOW/O_CLOEXEC, full write/fsync, fchmod on the verified descriptor, anchored replace and postchecks; only an unpublished temporary is unlinked on failure. Symlinked, corrupt, hard-linked (st_nlink != 1) or wrongly identified existing objects are refused without replacement. The first generator normalization pass validates the whole sorted scripts set read-only before any chmod: regular file, st_nlink==1, expected device/inode identity and full digest matching the lowercase SHA-256 name; invalid, corrupt or changed entries raise before any chmod. Only after whole-set success does the sequential second pass freshly reopen and revalidate each entry whose initial observed mode is not exactly 0444, including regular/single-link/identity/digest checks. That prevalidation does NOT inspect or require initial mode 0444. Only after those checks does _archive_existing_object call os.fchmod(fd, 0444) on the checked descriptor rather than by pathname; postcheck verifies regularity, expected identity, nonzero single link, exact mode 0444, content digest and anchored pathname identity/regularity/link count/exact mode. Already-0444 entries are skipped untouched without a second-pass reopen or chmod. The active archive-writer contract corrects an earlier overbroad claim that exact mode was checked before fchmod. The exception contract is bounded and non-exhaustive: checked stat/open wrappers translate OSError into cause-chained ValueError (second-pass os.stat or os.open object-changed/symlink/nonregular/unsafe-open and _assert_anchored_object os.stat), preserving the original exception as cause; explicit validation/postcheck mismatches raise ValueError or IOError. Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close may surface raw OSError such as PermissionError. Neither universal raw OSError nor always-wrapped ValueError is claimed; both paths fail closed. Normalization is generator-only and explicitly not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave not-yet-processed entries unmodified by that pass, and the failing entry may already have been chmodded when a later postcheck raises. A same-user rename of the originally opened inode is not prevented. Read-only verify/audit are path-based, may report archive_object_writable or mismatch without chmod/replacement/repair, never invoke the anchored writer, and are not a concurrency-safe boundary. The caller-resolved root prefix is intentionally followed; only macOS Python 3.14.6 was exercised and Windows/concurrency/same-user-rename guarantees are unclaimed. Executable AST after stripping docstrings equals the established Round-34 baseline eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544. post-absorption authoritative archive.py SHA-256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27486 bytes/549 lines; receipts.py SHA-256 637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f, 213481 bytes/3456 lines; python/tests/test_parity_evidence.py SHA-256 8b73d9c27820dd05f39dff0eb4b53e5fa6a13438bcc125da57410ce0c6b9019a, 314252 bytes/5445 lines. Focused owned regressions include test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped and test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw. Final official archiveVerification at 2026-12-23T10:44:26Z reports archive_verify true, 48 objects all read-only/hashMatchesName, 75 refs, errors []; provenance SHA-256 bf88144840fa583c19fc6883dd2db19ebaab44f279b97c2a8595de59d7dc61f4/21968 bytes binds fresh L8 receipts to retained final recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975. EXT-EVIDENCE separately records the unrecoverable historical bytes. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50); boundaries exited 0: 20 passed, 1 warning in 52.67s.

**Evidence refs.** artifact tools/parity_evidence/archive.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance/ext-evidence.json; receipt EV-BOUND-EVIDENCE; receipt EV-L8-015; receipt EV-L8-016; receipt EV-L8-017; receipt EV-L8-018; receipt EV-L8-019; artifact python/tests/test_parity_evidence.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 170.98s (0:02:50). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |

### A24 — `verified`

The versioned probe fork preserves frozen l1_core.py/scenarios_a.py bytes. On the post-absorption frozen tree the executing driver binds the loaded frozen module interpreter attribute to the driver runtime only; on-disk frozen bytes remain unchanged, and the receipt predicate frozenModuleInterpreterMatchesDriverRuntime records that binding. EV-AF01-ORIGINAL, SHA-256 a96ca5805f4ccd2bd96f7cb2b12c9cc82a762f612b75c9cb90bb9b7f4ee4d8f6/18028 bytes/368 lines, comparison match with 10/10 predicates true: the original immutable probe under controlled forge=None reproduces the AttributeError about NoneType.get at scenarios_a.py:313, with activation present and fixture/frozen hashes pinned. EV-AF01-RETRY, SHA-256 8fb184353a13e2d33b9e364624011a861a5f0428413d5d6b6fe5c317feec35a2/18474 bytes/411 lines, comparison match 12/12, explicitly supersedes ORIGINAL: the corrected fork emits typed forge_absent/not_applicable with reason forge-service-absent, recordOk=false, and a bounded readiness wait that times out in a typed way without a live forge, unhandled rejection or observed error. Both receipts are retained with lineage. This is controlled explicit-absence evidence only; no live host readiness timing or live model behavior is claimed. Fresh author boundaries group exited 0: 20 passed, 1 warning in 52.67s.

**Evidence refs.** artifact tools/parity_evidence/probe_fork.py; receipt EV-AF01-ORIGINAL; receipt EV-AF01-RETRY

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |

### A25 — `verified`

F1 hazard test fix: the doctor-GitHub timeout regression now controls the clock/subprocess wait boundary deterministically, distinguishes cold process-start delay from post-auth timeout, and retains the production timeout. It asserts the post-auth timeout returns typed unreachable, not an exception; fast-success and timeout branches both pass. Fresh author post-absorption state group observed exit0 138 passed, 1 warning in 38.18s, including test_doctor_github.py.

**Evidence refs.** artifact python/tests/test_doctor_github.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_STATE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 38.18s. |

### A26 — `verified`

F2 hazard test fix: test_the_unsupported_warning_reaches_the_doctor now isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and seeds a hostile decoy live activation record, proving measured coverage counts derive only from the test fixture. Fresh author post-absorption state group observed exit0 138 passed, 1 warning in 38.18s, including test_event_coverage.py.

**Evidence refs.** artifact python/tests/test_event_coverage.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_STATE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 38.18s. |

### A27 — `verified`

Final post-absorption official dispositions SHA-256 92d5b5200f6fa4d82e8ffdf0c9d75aeaaa4863e351996c1c061ef0c6ca1e5e53, 23765 bytes/524 lines, generated 2026-12-23T10:44:31Z, retain all frozen verbatim verdicts (verdictsChanged false, verdict_change/upgrade count 0; frozen counts DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EBDM 9, UNKNOWN 44) and close four non-defect findings closed_verified_not_a_defect with zero verdict dependency. AF-03: IVR-L6-007 is existing_test_result corroboration only alongside 62 fresh deterministic results; existingTestResultDependencyCount 0 and flaggedDependencies []. AF-04: 64 raw tool rows, 60 EQUIVALENT = 26 canonical-mapped + 34 raw passthrough; 2 unknown raw passthrough and 2 actionable mismatches remain honestly separated. AF-05: eight receipts carrying intentional divergence are inventoried with rationale, not converted into parity. AF-06: four nonzero-exit receipts are expected keyless/negative controls; unexpectedNonzeroExitCount 0 and 59 other receipts exit zero. Fresh author catalog/evidence group exited 0: 255 passed, 1 warning in 170.98s (0:02:50). No frozen verdict was rewritten or upgraded.

**Evidence refs.** artifact tools/parity_evidence/dispositions.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 170.98s (0:02:50). |

### A28 — `verified`

Fresh final post-absorption boundary receipts are accepted official evidence on committed source HEAD 8ae220f4a3f669dd4ac28525344f09c622465565 (vendor c56c722b, pinned PACT v4.9.9). The five additive controlled boundary receipts EV-BOUND-F04/F05/F07/D08/EVIDENCE were freshly re-emitted on the post-absorption source. Their recorded oracle checks are 26 (F04), 14 (F05), 22 (F07) and 8 (D08), all true, totalling 70; EV-BOUND-EVIDENCE oracle records provenance SHA-256 bf88144840fa583c19fc6883dd2db19ebaab44f279b97c2a8595de59d7dc61f4. EV-BOUND-F04 SHA-256 e4cbdfe45218967bb529294796cc47e51f8a9f6ce31268373f3f66301376511d, 63441 bytes, schemaVersion 2 comparison match, 32/32 predicates. EV-BOUND-F05 SHA-256 74345e3d58a10002ccbc39ffb6e4c543e1b39157c55fabd69071ba0e3ec280ac, 38011 bytes, schemaVersion 2 match, 18/18 predicates. EV-BOUND-F07 SHA-256 436650f4d2fb2c61c791961b236b0ec82dfea5117cf82ed966399b1db83b4569, 97902 bytes, schemaVersion 2 match, 25/25 predicates. EV-BOUND-D08 SHA-256 f1ac8fd78951ade1c2fd423d78b7d5f8d8e77870beabc8335f2f4f91858abbdc, 29287 bytes, schemaVersion 2 match, 11/11 predicates. EV-BOUND-EVIDENCE SHA-256 8d5d94f53806349760dac162c24775c1b0b7583e41db95e221ae83612fa97026, 34518 bytes, schemaVersion 2 match, 10 predicates, retains provenance and archive-verifier controls. Their receipt baselines record installed host 0.3.0-rc.4, installedHost ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314/246219346 bytes, pinned hooks manifest de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57 and the official manifest separately records CLI SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb/699 bytes. Fresh host-contract report bytes are recorded by receipt rawArtifacts with SHA-256 ca8de3d56fe68124879102ce039eec53e6962e321c8a2ffeaef4f47be3c7a381; the report itself is not on disk and its earlier Lead/timestamp narrative is historical, not current proof. Fresh nested runtime audit SHA-256 d065728418e1302607a95fda5a9359c7c5319e086d19c13b9d6011e60db2e571, 3376 bytes/86 lines, reports pass true, schema_errors 0, errors [], auditedAdditiveCount 2/match 2, archive_verify true with 3 objects and 2 refs, errors []; nested inventory is 10 files / 1,401,917 bytes, digest e38d0c5e3ed007615eb3c6ab9783f169fd39a1858912dc166a3ce5bc81928722, kept outside the outer 75-receipt inventory. EV-RUNTIME-F01-ARMS SHA-256 3d2cee368fc21d6e16370d0f7d5d4773814155d77e2617efcdcec04ba019b92c comparison match proves 801/801 predicates true across 27 arms against pinned-hook expectations; EV-RUNTIME-D7-CALLS SHA-256 515e9f2331f2e8e15d4e3c4edc947afde52cd544c6817c9cc8a356cc24332089 comparison match proves 209/209 predicates true for calls 1-6 on the real bridge, with no host graceful-end claim. These controlled synthetic/adapter-wire fixtures are not a live GUI/LLM/PTY/patch execution or live jobs-service reachability; external limits EXT-F04/F05/F07/D08/EVIDENCE are recorded separately. Fresh author post-absorption frozen-source hermetic P_BOUNDARIES group exited 0: 20 passed, 1 warning in 52.67s; P_RUNTIME group exited 0: 101 passed, 1 warning in 70.39s.

**Evidence refs.** artifact tools/parity_evidence/boundaries.py; artifact tools/parity_evidence/host_contract_probe.mjs; receipt EV-BOUND-F04; receipt EV-BOUND-F05; receipt EV-BOUND-F07; receipt EV-BOUND-D08; receipt EV-BOUND-EVIDENCE

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |

### A29 — `verified`

Tracked governance docs, matrices, witness bindings and their guides/tests remain synchronized to bounded truth on the post-absorption source. The current delivery absorbs upstream PACT v4.9.9 (vendor c56c722b) with README, roadmap, latency, CHANGELOG and docs/architecture/absorb-upstream-v4.9.9.md reconciled to that pin; no production behavior is upgraded by documentation. D1 claim-matrix event.tool.fail records typed tool.error {message,is_interrupt}; D2 merge_guard_pre actual enforced/proven eligible:true is justified only by the newest official post-absorption EV-RUNTIME-F01-ARMS schemaVersion 2 match 801/801 predicates over all 27 arms on exact canonical fingerprint 22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a/669 and frozen source baseline HEAD 8ae220f4a3f669dd4ac28525344f09c622465565; older evidence confers no eligibility and other gates keep recorded modes/eligibility. D3 wait_filler_gate scopes deterministic core parity and records real P1/P4-P6 blockers with shadow/ineligible; D4 worktree_guard separates conditional deterministic hook parity from UNKNOWN installed-host activation reachability; D5 dispatch_gate raw fields versus resolver-derived session team is corrected; D6 composite owner+addBlockedBy is not expressible in normalized DSH team_task_update and raw variety-deny cannot fire from normalized frames; D7 acceptance_stall_launcher is measured by fresh official real-bridge calls 1-6 (209/209 predicates) with pinned v4.9.9 launcher, host graceful end external, gate stays shadow/ineligible; measured logs permit the single structured info C2 session-identity export only on enforce call1 and require warn-level/turn expectations with no info entry on every other call; D8 validate_handoff lack of DSH SubagentStop is declared product-scope unsupported with discarded-input disclosure while its bounded shadow/ineligible verdict stays. D1-D8 remain closed_fixed with zero frozen verdict upgrades. Truth reconciliation records bounded archive-writer-contract limits: prevalidation before fchmod does not inspect initial mode 0444; only post-fchmod verification checks exact 0444; normalization exceptions mix cause-chained ValueError and raw OSError from direct descriptor operations, both fail closed, with no universal raw-exception guarantee, whole-set read-only first pass, sequential non-transactional partial progress, no rollback, path-based read-only verifier and no cross-file-transaction/concurrency/same-user-rename guarantee. The current working-tree post-absorption supplemental snapshot claims/claim-corrections.json is supplementary provenance, not an oracle, evidenceRef authority, eligibility certificate, tracked truth or closure authority: SHA-256 fd38a76b91593e57a1d3dc09796c6d864ec7fd1428f561d1a1ae77efc42dbcb1, 426785 bytes, 883 lines, generated 2026-12-23T10:53:06.325Z, Plan Revision 41, run final-round38-22f60e0b, completeness complete, codeBinding verifiedAgainstCurrentFingerprint true at HEAD 8ae220f4a3f669dd4ac28525344f09c622465565 and canonical fingerprint 22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a/669, D1-D8 closed_fixed with verdictChanged false. It is modified in the working tree and the author did not edit it; tracked docs/governance/tests are authoritative and this closure binds fresh official post-absorption evidence, not the sidecar. Fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s; fresh author targeted six-module group exited 0: 149 passed, 1 warning in 36.28s; fresh author claim-matrix group exited 0: 35 passed, 1 warning in 23.87s.

**Evidence refs.** artifact docs/conformance/claim-matrix.json; artifact docs/conformance/gate-matrix.json; artifact docs/conformance/witness-bindings.json; artifact docs/platforms/dsh.md; artifact docs/platforms/unsupported.md; artifact python/tests/test_claim_matrix.py; artifact python/tests/test_gate_matrix.py; artifact python/tests/test_docs_unsupported.py; receipt EV-RUNTIME-D7-CALLS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_DOCS` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 44.21s. |

### A30 — `verified`

Authoritative tracked documentation was reconciled to bounded measured truth and then refreshed for the post-absorption source; no documentation claim is upgraded into a runtime capability or frozen verdict change. T-01/T-05/T-08 release and release-evidence wording: v0.11.1 is the current released package with GitHub release artifacts and PyPI verified; the npm publish job succeeded but registry propagation was recorded as awaiting confirmation at close-out and is not claimed independently verified. Absorbed pinned PACT v4.9.9 (vendor c56c722b) is unreleased and not claimed verified as a release; v0.11.1 release evidence was verified on upstream PACT v4.9.4 and is never cited as v4.9.9 release parity. CHANGELOG history and RELEASED_PIN_VERSIONS remain accurately scoped. T-02 latency figures are labeled prominently historical PACT v4.8.36 measurements on 2026-12-03 when five PreToolUse hooks existed (six since v4.9.4 acceptance_stall_launcher); README and docs/latency.md state they have not been re-measured on PACT v4.9.9 and are not current PACT v4.9.9 or DSH 0.3.0-rc.4 latency. No new latency number is invented. T-03 catalog evidence profile remains a dated observed snapshot dshVersion 0.2.2-rc.5 / profile pact / agentPreset null / captureScope sdk-bindings at 2026-12-02; its veto-capable count is scoped to that capture (2 of 14 historical gate/policy rows), not falsely current 15-row coverage. T-04 raw catalog observations remain UNASSESSED warnings, not parity or release guarantees. T-06 roadmap generic/MCP tier agrees Tier0 implemented / Tier1 planned; no T1 implementation is implied. T-07 count claims are scoped and dated: matrix has 15 rows (13 gates + 2 policies; 14 historical); G-03 enumerates 35 registrations on 13 manifest event names with doctor reporting 34 reachable / 1 declared unsupported; README/roadmap current harness 0.11.1 pinned PACT v4.9.9 records 35 hook registrations on 13 manifest event names across 29 PACT modules; python/tests/test_docs_evidence_ledger.py pins P8_COLLECTED = 1888 freshly collected tests at the current pin (collected count, not passed count; declared skip inventory unchanged); v0.10.0's 36 lifecycle checks / 0 failures and G-41's 35 lane checks are dated history. Current docs also reconcile PACT v4.9.9 identity pins, vendor source summaries and the test ledger without inventing release, registry, latency or full-suite results. Evidence: fresh author post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 44.21s (test_docs_claims, test_claim_matrix, test_gate_matrix, test_docs_unsupported, test_tier_declarations, test_docs_evidence_ledger); fresh author targeted six-module group exited 0: 149 passed, 1 warning in 36.28s (test_claim_matrix, test_gate_matrix, test_docs_evidence_ledger, test_docs_claims, test_version, test_docs_unsupported); fresh author claim-matrix group exited 0: 35 passed, 1 warning in 23.87s. These are hermetic author runs only; no full Python suite, GitHub CI, release, npm verification or merge is claimed.

**Evidence refs.** artifact README.md; artifact docs/latency.md; artifact docs/roadmap.md; artifact docs/architecture/abi.md; artifact python/tests/test_docs_claims.py; artifact python/tests/test_tier_declarations.py

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_DOCS` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 44.21s. |

### A31 — `verified`

LEAD-REVIEWED REFRESHED CLOSURE STATEMENT - authored by closure-author under explicit team-lead task-23 assignment, reviewed and accepted by the team-lead on 2026-12-23T11:22:02Z. closure-author refreshed only the two excluded root closure files docs/review/dsh-behavioral-parity-remediation-closure.json and docs/review/dsh-behavioral-parity-remediation-closure.md as an author draft for Lead review. The team-lead committed the two files after review; the author did not edit official evidence, tracked source, tests, documentation or the excluded claims snapshot. Fresh official evidence recorded in the manifest has baseline HEAD 8ae220f4a3f669dd4ac28525344f09c622465565 (vendor c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9, pinned PACT v4.9.9), canonical source fingerprint 22f60e0b0a49e3631ffd5733d8aadb6ac8a4df1d76df779523f5cd5be3d4a57a/669 files, and on-disk audit SHA-256 575c3519acb202016f222850a6ecb736f5391146888b2737cfbdccde3e0b1b1a (50461 bytes) is the evidenceAuditSha256 bound by this report. Author fresh hermetic observations on this frozen source: P_CONTRACT 204 passed, 1 warning in 3.04s; P_RUNTIME 101 passed, 1 warning in 70.39s (0:01:10); P_STATE 138 passed, 1 warning in 38.18s; P_CATALOG_EVIDENCE 255 passed, 1 warning in 170.98s (0:02:50); P_BOUNDARIES 20 passed, 1 warning in 52.67s; P_DOCS 155 passed, 1 warning in 44.21s; tracked Node suite over all 34 files: tests 580, pass 580, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 21857.127125; every group exited 0. Post-refresh targeted verification (2026-12-23T11:18:50Z–2026-12-23T11:19:51Z): six-module Python group exited 0 with 149 passed, 1 warning in 36.28s; claim-matrix group exited 0 with 35 passed, 1 warning in 23.87s. The author did not run the full Python suite, did not run GitHub CI, and did not observe live GUI, live-model or live jobs-service behavior; the author draft itself asserted no signature, independent review verdict, CI green, merge or release, while the separate team-lead review and acceptance is recorded in this statement and in the companion Markdown report. Separately, the team-lead ran the complete Python suite once on committed HEAD 9877e0102d80af566ffd48cc3e8249e780688868 in the final worktree: exit 0, 1887 passed, 1 skipped, 1 warning in 625.95s (log /tmp/final-full-python-9877e01.log); this is a Lead-run observation, not author-certified and not GitHub CI. Strict read-only verification with tools/parity_evidence/verify_closure.py against these refreshed closure bytes exited 0 with pass true after this draft was written; earlier Lead-signed Round-38 report bytes are superseded historical evidence and their signature is not carried forward. For D7, the receipt's only info-level entry is the one-time structured C2 session-identity export (exported CLAUDE_CODE_SESSION_ID) permitted exclusively on enforce call1; every other call expects no info entries and only the measured warn-level/turn diagnostics (enforce: call1 has two entries, the info export plus an unrelated bootstrap shadow warning; call2 only that warning; calls3-4 none; calls5-6 one attributed turn_stop_requested warning each; shadow: one bootstrap warning each on calls1-2, one acceptance-stall advisory each on calls3-6, and calls5-6 each additionally carry one attributed turn_stop_requested warning, two warn entries each). Acceptance_stall_launcher remains shadow/blocked/ineligible diagnostic guidance only and never forces a graceful end. Team-lead review was completed on 2026-12-23T11:22:02Z: the team-lead independently reran strict read-only verify-closure on the refreshed JSON (exit 0, pass true, exit 0, pass true on the final reviewed JSON bytes, recorded in /tmp/lead-u7-verify-closure-accepted.log), inspected the refreshed measured identities, recorded the separate Lead-run full Python suite observation, and accepted the report for commit. No independent external reviewer verdict, GitHub CI run, merge or release is asserted; the earlier Round-38 signature is historical and is not an independent review of these refreshed bytes.

**Evidence refs.** artifact tools/parity_evidence/verify_closure.py; artifact python/tests/test_parity_evidence.py; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; receipt EV-RUNTIME-F01-ARMS; receipt EV-RUNTIME-D7-CALLS

| Command group | CWD | Exit | Actual recorded result |
| --- | --- | ---: | --- |
| `P_CONTRACT` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 3.04s. |
| `P_STATE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 38.18s. |
| `P_CATALOG_EVIDENCE` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 170.98s (0:02:50). |
| `P_BOUNDARIES` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 52.67s. |
| `P_RUNTIME` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 70.39s. |
| `P_DOCS` | `.` | 0 | Author fresh post-absorption frozen-source hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 44.21s. |
| `NODE` | `adapters/dsh` | 0 | Author fresh post-absorption frozen-source hermetic tracked Node suite over all 34 files: 580 passed, 0 failed/cancelled/skipped/todo; duration_ms 21857.127125. |

## 8. Honest limitations, external boundaries and interpretation

These limitations qualify evidence scope; they are not an alternative status vocabulary and create no additional remediation row or unresolved acceptance action. Each maps into an already classified register row above.

- **Installed host graceful turn end (EXT-F05, `closed_documented_external_limit`).** Installed DSH pre-execute decisions support only allow/deny/cancel/ask; deny is not a host-graceful turn end. The adapter emits visible strict-deny guidance and v2 attributed turn_stop intent where supported, never unsupported host fields; the D7 gate remains shadow/blocked/ineligible and is never upgraded to forced graceful-end enforcement. D7 logs follow measured strict expectations: the single one-time structured info C2 session-identity export is permitted only on enforce call 1, and every other call uses warn-level/turn diagnostics only with no info entries.
- **Optional jobs service and warning visibility (EXT-F04, `closed_documented_external_limit`).** F-04 fixes guarded resolution and fail-safe handling for absent/throwing/rejecting/invalid/hanging services, witnessed with installed-shaped controlled fixtures through the real adapter wire and worker. Live installed-plugin reachability of optional `ctx.jobs`, live LLM response to one-steer-per-turn guidance, and a user/model-visible stronger warning were not directly observed; the delivered warning is operator/developer logger.warn only. F-ARCH-02 remains external scope and is not promoted as delivered.
- **Pinned single-path patch interface (EXT-F07, `closed_documented_external_limit`).** Pinned PACT v4.9.9 track_files.py/file_tracker.py accept one hook-facing file_path per call, while installed native apply_patch may be multi-target. Enforce refuses untrackable multi-target/delete/move/copy/conflicting/malformed forms visibly before execution; shadow/off modes are honest warning-only pass-through and may execute natively without tracking. No partial path or universal multi-target tracking is claimed, and no live patch was executed in the controlled DTO witness.
- **Observe-only subagent end and documentation boundary (EXT-D08, `closed_documented_external_limit`).** Installed DSH exposes no SubagentStop hook-control channel carrying transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. `validate_handoff` stays bounded shadow/ineligible; the adapter forwards only observed provider/stopReason and discards the rest. This is docs-only visibility, no runtime warning is claimed, and the reporting defect D8 is separately closed_fixed.
- **Unrecoverable historical recorder bytes (EXT-EVIDENCE, `closed_documented_external_limit`).** Nine old frozen L8 receipts referenced earlier recorder revisions absent from the new content-addressed archive; six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive and three are not retained. Missing bytes cannot be fabricated or retroactively archived. New tooling for fresh executions is closed_fixed under VERIFY-B-L8-PROVENANCE-01, old verdicts are upgraded 0 times, and EXT-EVIDENCE is a transparent proven evidence limit rather than an unfixed remediation action.
- **Project-memory transient visibility and cooperative scope (F-08 caveat inside `closed_fixed`).** The persistent cross-session clobber is fixed by pinned resolution, cross-process cooperative serialization, foreign-owner preservation and restoration with read-back and coherent baseline. In-flight observers may transiently see the upstream pre-guard write until exact restoration, and uncooperative external writers can race merge/write; no arbitrary-non-PACT cross-process atomicity is claimed.
- **Runtime witnesses are bounded controlled evidence.** Fresh real-worker/adapter-wire/pinned-hook fixtures demonstrate deterministic structured behavior, including runtime predicates and negative controls. They do not certify a live GUI interaction, live model behavior, live LLM steering, live PTY/patch execution, live jobs-service reachability, release artifacts or GitHub CI. EXT-F04/F05/F07/D08/EVIDENCE state the external boundaries separately.
- **Read-only archive and no remote attestation.** Archive verification is path-based, read-only and content-addressed; it is not a concurrency lock and does not establish remote CI provenance or reviewer independence. Archive-writer normalization is generator-only, non-transactional and non-rollback; earlier normalized entries may remain mode 0444 if a later step fails, and same-user rename of the originally opened inode is not prevented.
- **Output footprint and review status.** The closure JSON and Markdown are excluded report artifacts, not canonical source-fingerprint inputs. Both were refreshed by `closure-author`, reviewed and accepted by the team-lead on 2026-12-23T11:22:02Z, and committed by the team-lead. The earlier Round-38 Lead-signed report bytes are superseded historical evidence; their signature is not carried forward as an independent review of these refreshed bytes.

## 9. Authorship, review and acceptance

| Role | Actor | Status | Statement |
| --- | --- | --- | --- |
| Refreshed author draft | `closure-author` | Delivered under task-23; reviewed and accepted by Lead | Refreshed both excluded closure files under explicit team-lead task-23 assignment from freshly measured official evidence and freshly observed author targeted runs in §3. Did not edit official evidence, tracked source, tests or the excluded claims snapshot. |
| Lead review and acceptance | Team-lead | Completed 2026-12-23T11:22:02Z | Independently reran strict read-only `verify-closure` on the final refreshed JSON: exit 0, pass true, verifiedAtUtc 2026-12-23T11:23:25Z, reportSha256 `2fda8fd8f21a454535c9ffd53c90a37753f242f383065f54f57042f33a72d794`, log `/tmp/lead-u7-verify-closure-accepted.log`. Inspected fresh measured identities, recorded the separate Lead-run full Python suite in §3, and accepted the refreshed report for commit. The prior Round-38 signature does not carry forward to these bytes. |
| Independent external review | Not commissioned | Not asserted | No independent external reviewer verdict exists in this report; author and Lead observations are not an external audit, GitHub CI, merge or release authorization. |

**End of Lead-reviewed refreshed closure report (JSON SHA-256 `2fda8fd8f21a454535c9ffd53c90a37753f242f383065f54f57042f33a72d794`) — authored by `closure-author`, reviewed and accepted by the team-lead on 2026-12-23T11:22:02Z.**
