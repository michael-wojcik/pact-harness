# DSH Behavioral Parity Remediation — Fresh post-absorption closure report (Lead-Reviewed Final)

**Status:** LEAD-REVIEWED FINAL CLOSURE — authored by `closure-seal-2` under lead task-41, reviewed and accepted by the team-lead on 2026-12-23T12:36:55Z. Not an independent external reviewer verdict, GitHub CI result, merge or release authorization. **Generated (UTC):** 2026-12-23T12:34:05Z

> **Sign-off boundary.** This final closure report was authored by `closure-seal-2` from fresh evidence on frozen post-absorption source baseline `f72a58898b6908eefdf7f7346b34060e946cab91`, committed with its tracked supplemental sidecar in evidence commit `dab9d3710bc630e46354a7decf198d3a8ea3b6b6`. Authoritative review remediation landed in code commits `7489d8b` and `f72a58898b6908eefdf7f7346b34060e946cab91`. Fresh evidence emission, tracked sidecar rebinding, and the evidence commit were performed by `evidence-seal-2`. `closure-seal-2` edited only the two excluded root closure files and did not commit; it did not rerun the evidence owner's test campaigns recorded in §3; its separate local P_DOCS validation is disclosed there and in §5. The fresh official evidence audit is `aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f`. Strict read-only `verify-closure` on the final accepted JSON exited 0 with `report_schema_pass: true`, zero errors, and report SHA-256 `4b30255209aad6b81881b3a7886a66b21ea9f9de68314b1b8cb02616d7fbb391`. After updating only the sign-off wording in the two closure files, the team-lead independently reran strict read-only `verify-closure` on the accepted JSON bytes (exit 0, pass true, `report_schema_pass: true`; 41/41 rows, 31/31 actions, 0 open items, 0 errors; log `/tmp/lead-closure-accept-verify.log`) and independently reran the six-module P_DOCS group on the accepted bytes (exit 0, `155 passed, 1 warning`; log `/tmp/lead-closure-accept-docs.log`), then accepted and committed both files on 2026-12-23T12:36:55Z. The team-lead did not rerun the other five Python groups or Node during acceptance; those remain transcribed evidence-owner observations. The earlier Lead-reviewed refresh and its observation receipts are superseded historical records; no earlier review acceptance is carried forward or claimed as current. No independent external reviewer verdict, GitHub CI result, merge authorization or release authorization is asserted.

## 1. Executive summary

| Closure state | Count |
|---|---:|
| `closed_fixed` | 32 |
| `closed_verified_not_a_defect` | 4 |
| `closed_documented_external_limit` | 5 |
| **Open** | **0** |
| **Total closureEvidence rows** | **41** |

The previously reported 41 closed rows and all 31 verification actions have been re-audited against fresh official evidence and the evidence owner's fresh test runs on frozen post-absorption source `f72a588`. All 41 rows and 31 actions bind to that fresh evidence; the strict read-only closure verifier passes. No row was reopened and no frozen machine verdict was changed. The evidence owner rebuilt the sealed evidence namespace on `f72a588` and supplied the fresh test-group results in §3; `closure-seal-2` transcribed those results and ran the read-only closure verifier, but did not produce the evidence, execute those suites, or claim independent reviewer, CI, merge, or release authority. The team-lead then reviewed and accepted this final report on 2026-12-23T12:36:55Z, as recorded in the sign-off boundary and the A31 summary.

### 1.1 Identity and freshness anchors

| Anchor | Fresh value at this refresh |
|---|---|
| Report generated | `2026-12-23T12:34:05Z` |
| Worktree HEAD at refresh | `dab9d3710bc630e46354a7decf198d3a8ea3b6b6` (fresh evidence and tracked sidecar commit; `closure-seal-2` authored the two excluded closure files uncommitted, and the team-lead reviewed, accepted, and committed them on 2026-12-23T12:36:55Z) |
| Official evidence manifest baseline HEAD | `f72a58898b6908eefdf7f7346b34060e946cab91` |
| Canonical source-tree identity | `a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b` / **670** files |
| Pinned upstream baseline | `vendor/pact-plugin/pact-plugin`, absorbed upstream PACT v4.9.9 pin at vendor commit `c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9`; verified against the installed host and pinned-hook contracts |
| Installed DSH host under test | DeepSeek Harness `0.3.0-rc.4`, observed directly from the installed host executable/ASAR |
| Installed CLI / ASAR | CLI `/usr/local/bin/dsh` → `/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh`, SHA-256 `40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb` / 699 bytes; ASAR SHA-256 `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314` / 246219346 bytes |
| Harness / adapter identity | Manifest framework `pact_harness` 0.11.1; tracked DSH adapter package `0.12.0`; pinned hooks manifest SHA-256 `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57` |
| Official evidence manifest SHA-256 | `f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1` (243645 bytes, 7298 lines) |
| Official evidence audit SHA-256 | `aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f` (50461 bytes, 1150 lines) |
| Refreshed closure JSON SHA-256 | `4b30255209aad6b81881b3a7886a66b21ea9f9de68314b1b8cb02616d7fbb391` (159,279 bytes, 2757 lines; authored by `closure-seal-2`, reviewed and accepted by the team-lead on 2026-12-23T12:36:55Z) |

The manifest records emission-time `sourceTreeDirtyAtRun: true` with 181 baseline status entries and a separately inventoried nested runtime-witness root (10 files, 1,400,363 bytes, audited independently); the canonical fingerprint describes the 670 tracked source files and independently equals the live frozen source. The evidence commit `dab9d37` snapshots the evidence and tracked sidecar on top of source baseline `f72a588`. Excluded closure reports and evidence-namespace paths are not canonical source inputs. The official evidence is self-contained under `docs/review/dsh-parity-remediation-2026-12-17/evidence/`; both closure files are excluded from canonical source inputs.

## 2. Scope, authority and independence

- **Authored scope.** `closure-seal-2` edited only `docs/review/dsh-behavioral-parity-remediation-closure.json` and `docs/review/dsh-behavioral-parity-remediation-closure.md`, under lead task-41, and left them uncommitted for lead review. The team-lead reviewed and accepted both files and committed them on 2026-12-23T12:36:55Z. Authoritative review remediation landed in `7489d8b` and `f72a58898b6908eefdf7f7346b34060e946cab91`; fresh evidence emission, sidecar rebinding, and evidence commit `dab9d3710bc630e46354a7decf198d3a8ea3b6b6` were performed by `evidence-seal-2`.
- **Official evidence and sidecar are read-only to this refresh.** `closure-seal-2` did not edit official evidence, implementation, tests, other documentation, or `docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json`. That tracked supplemental sidecar sits sibling to the evidence directory and was rebound and committed by `evidence-seal-2` in `dab9d37`. Frozen verdicts were not rewritten. `git show --stat dab9d37` lists 166 changed files, all under the remediation evidence namespace plus that one claims sidecar.
- **Fresh evidence-owner observations.** `evidence-seal-2` ran the six Python groups and Node suite in §3 on frozen post-absorption source; its fresh logs are under `/tmp/u6h-verify/` (`run_group.sh`, per-group output, `node`, and `all-groups.log`). `closure-seal-2` transcribed those evidence-owner measurements and did not rerun the other five Python groups or the Node suite; its only local test-group validation was the separate P_DOCS run disclosed below. The measurements in §3 remain fresh post-absorption evidence-owner observations, not earlier observations carried forward.
- **Strict read-only verifier.** Under lead task-41, `closure-seal-2` ran `python3 -m tools.parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json --out /tmp/closure-seal2-final-verify.json`. It exited 0 with empty stderr; `verifiedAtUtc` is `2026-12-23T12:34:05Z`. It recomputed evidence file hashes, audits, all 41 rows, remediation actions, and final-source receipt bindings. A passing local deterministic verifier does not replace independent human or reviewer acceptance.
- **No inferences from silence.** No independent external legal/ethics sign-off, GitHub-hosted CI run, npm publication, merge, tag, or release occurred. Earlier Lead-approved observation receipts and the superseded Lead-reviewed refresh are historical only. The closure-seal-2 author draft asserted no acceptance by the lead; that draft was then reviewed and accepted by the team-lead on 2026-12-23T12:36:55Z as recorded in this report and the JSON A31 summary. No independent external reviewer acceptance is claimed.

## 3. Fresh evidence-owner verification on post-absorption source

Measurements below are fresh successful groups run by `evidence-seal-2` from `/tmp/u6h-verify/` on frozen source `f72a588`; `closure-seal-2` transcribed the evidence-owner logs. After refreshing these two files it separately ran only the six-module P_DOCS group as a local validation in a clean temporary environment (`/tmp/closure-seal2-final-docs-env`, log `/tmp/closure-seal2-docs-tests-final.log`): exit 0, `155 passed, 1 warning in 33.47s`, matching the evidence owner's fresh P_DOCS count. It did not rerun the other five Python groups or the Node suite, and did not alter the evidence-owner logs.

| Fresh measured group | Result |
|---|---|
| `P_CONTRACT` | `Ran 204 tests`, `OK`, 1.58s |
| `P_RUNTIME` | `Ran 101 tests`, `OK`, 32.14s |
| `P_STATE` | `Ran 138 tests`, `OK`, 18.33s |
| `P_CATALOG_EVIDENCE` | `Ran 255 tests`, `OK`, 103.08s (0:01:43) |
| `P_BOUNDARIES` | `Ran 20 tests`, `OK`, 31.06s |
| `P_DOCS` | `Ran 155 tests`, `OK`, 34.12s |
| Node suite | 34 files, 581 passed, 0 failed, duration_ms `15795.761209` |

Fresh aggregate: **873 Python tests passed** across six Python groups (204 + 101 + 138 + 255 + 20 + 155) and **581 Node tests passed** across 34 files with zero failures. No single-command full Python suite was run. Earlier round totals are not active evidence for this fresh tree. These local runs are not GitHub-hosted CI.

## 4. Fresh official evidence authority and exact bindings

### 4.1 Official evidence artifacts

Paths below are relative to `docs/review/dsh-parity-remediation-2026-12-17/`.

| Artifact | Fresh measured value |
|---|---|
| Official manifest `evidence/manifest.json` | SHA-256 `f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1`, 243645 bytes / 7298 lines; generated `2026-12-23T12:05:46Z`, inventory updated `2026-12-23T12:06:24Z`; baseline HEAD `f72a588…`; 68 owned + 7 additive = 75 receipts; receipt inventory digest `87b6246b74f6c7000881f3e74b465110bf41457c512bf1ef9515e03507c7d09c` |
| Official evidence tree | **230 regular files, 17320751 bytes**, no symlinks; includes the outer manifest and its separately audited nested runtime-witness root. The tracked supplemental claims sidecar is a sibling outside this count. |
| Official audit `evidence/audit.json` | **PASS**, 0 errors, 0 schema errors, 0 warnings, `warningCount: 0`, `warningsDispositioned: true`, `manifestErrors: []`; generated `2026-12-23T12:06:24Z`; SHA-256 `aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f`, 50461 bytes / 1150 lines; `receiptsAudited: 75`, `comparisonResults: {match: 74, divergence: 1}`; archive `archive_verify: true`, 48 objects, 75 receipt references, 0 errors; separately `frozenChecked.rawBytesVerified: 3362876` |
| Dispositions `evidence/dispositions.json` | SHA-256 `775a36ef470f836685624b2e5518478f2c2f65ad9d596512b7fc4026af7a3341`, 23765 bytes / 524 lines, generated `2026-12-23T12:06:28Z`; `verdictsChanged: false`, `verdictChanges: 0`, frozen findings 4 all `closed_verified_not_a_defect`, all closed, zero existing-test-result dependencies |
| Provenance `evidence/provenance/ext-evidence.json` | SHA-256 `b09dd2906aaee9e606d3f30d998f85a683c9e36b70d317bc16a822db1b845af0`, 21968 bytes / 518 lines, generated `2026-12-23T12:05:46Z`; retained read-only frozen historical analysis commit `98959a6f2682f71ee35c705dddbdfed29d3964b3`; `frozen_unchanged: true`, `oldReceiptCount: 9`, `affectedOldRowCount: 5`, `oldVerdictsUpgraded: 0`, `externalEvidenceClosure: "closed_documented_external_limit"`; embedded archive snapshot verified, 48 objects, declared historical objects absent |
| Nested runtime audit `evidence/runtime-witnesses/audit.json` | SHA-256 `5235a3ae2ddd5914719d8be7e6908206ca6ec10f6c17b42d96dfa7ff780a366d`, 3376 bytes / 86 lines, generated `2026-12-23T12:06:20Z`; `pass: true`, `schema_errors: 0`, 2 additive runtime receipts audited and matched, archive 3 objects / 2 references, errors 0; nested inventory **10 files / 1400363 bytes**, digest `87f8caff722aaf4fb5d0e7324d13078902c35d1f80d42efff341ea2c35fc7824` |
| Supplemental claims sidecar `claims/claim-corrections.json` | SHA-256 `3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905`, 436994 bytes / 901 lines, generated `2026-12-23T12:10:18.000Z`; completeness `complete`; plan revision 41, run `final-round38-a1bf7105`; bound at HEAD `f72a588…`, canonical `a1bf7105…/670`; D1–D8 recorded closed in the supplemental snapshot with zero frozen verdict changes; supplementary provenance only, never an oracle or closure authority. Tracked and committed by `evidence-seal-2` in evidence commit `dab9d37`; not edited by `closure-seal-2`. |

The outer manifest and audit account for 75 shared receipts (68 owned, 7 additive); the nested runtime root is excluded from that shared total and audited separately. These are distinct accounting scopes, not 77 shared receipts. The one accepted raw divergence remains preserved rather than normalized or upgraded. The stale and frozen verdict dispositions remain unchanged.

### 4.2 Freshly re-emitted official artifacts

Paths are relative to `docs/review/dsh-parity-remediation-2026-12-17/evidence/`. The complete fresh closed set is in `manifest.json` and every hash bound by the closure JSON passes the read-only verifier. Principal changed artifacts are:

| Fresh artifact | Bytes | SHA-256 |
|---|---:|---|
| `boundaries/ext-f04.json` = `receipts/EV-BOUND-F04.json` | 67271 | `0d67bb73e9ee8f339c2f1655c9551bdad8bf983b5d586f705d6cfd083f41391f` |
| `boundaries/ext-f05.json` = `receipts/EV-BOUND-F05.json` | 41845 | `1bd93bdc8312896bab12048e435a7198e5104380847942a49471d67932f0a7ad` |
| `boundaries/ext-f07.json` = `receipts/EV-BOUND-F07.json` | 101736 | `2dac303c99f7c34b05dfcc6ef0d84853ef33eaecce9529fcfad2522d8b3388c4` |
| `boundaries/ext-d08.json` = `receipts/EV-BOUND-D08.json` | 33121 | `3aa586f841d7d05ed4420e09fdeb950b916211598e3970ec56d0a5577c92557a` |
| `boundaries/ext-evidence.json` = `receipts/EV-BOUND-EVIDENCE.json` | 38212 | `112bb68f17ce2583635a0fbe0058d0429938517e1b28fca52eca04bf65b2ff01` |
| `boundaries/host-contract-report.json` | 308174 | `b1d00fddc606220ff771d89dd01e5fc2e173a8e2cf13e4b8a029a48f1249ab05` |
| `raw/EV-AF01-ORIGINAL/report.json` | 2678 | `0642b894fc1930dc5dcd3aae2996907be24dcfbbd1e14ad28f1fe53c6d5efa49` |
| `raw/EV-AF01-RETRY/report.json` | 3763 | `c7a0f5ca334a9ad211e0507ededb242212e131a079b80c1f3ba9a574728fca2a` |
| `raw/EV-AF01-RETRY/lineage.json` | 593 | `366c23e7d41e437665970429b4064ddafc7807dcc889eb5205c22125a97507cf` |
| `raw/EV-BOUND-EVIDENCE/provenance.ext-evidence.json` | 21968 | `b09dd2906aaee9e606d3f30d998f85a683c9e36b70d317bc16a822db1b845af0` |
| `receipts/EV-AF01-ORIGINAL.json` | 21862 | `c71525159e5d607f49c8c37ea5778809565bd55788f9bc19bd1da50cab20189a` |
| `receipts/EV-AF01-RETRY.json` | 22310 | `473651fd06190b6fb1743b96995b1dbfd57a249a6912f069771be1e2f36cf44a` |
| `runtime-witnesses/raw/f01-arms.trace.json` | 396197 | `0259e1f19d493974d965275e2e767dcbbb28ea9d2a51832362bbd7431290f3e2` |
| `runtime-witnesses/raw/f01-arms.stderr.txt` | 70834 | `5d7a6a57c4d453535a924cc19ce7f0124591ec41d35055063170842b3e5db9be` |
| `runtime-witnesses/raw/d7-calls.trace.json` | 117600 | `2faf121377bd2f5886bdc57a70750b608868ba021840b160359ce402a633d482` |
| `runtime-witnesses/raw/d7-calls.stderr.txt` | 8109 | `0e7e7c0dff435726087c4648fb6d77dc2386b385508025d39821490c89cab660` |
| `runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json` | 404634 | `794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66` |
| `runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json` | 194850 | `b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5` |

The fresh boundary `host-contract-report.json` is an actual raw report in the `boundaries/` namespace, generated `2026-12-23T12:05:56.808Z`, schemaVersion 1, 2416 lines. Its measured sections pass: `f04.pass: true` with 26 checks, `f05.pass: true` with 14 checks, `f07.pass: true` with 22 checks, and `d08.pass: true` with 8 checks (70 total), with installed host, pinned upstream sources, adapter, tool, and token-scan metadata. It is raw evidence, not an independent oracle or closure authority. The official emission manifest separately binds these reports to frozen source `f72a588` and the actual installed host. The fresh runtime-witness receipts remain controlled deterministic synthetic/adapter-wire evidence: they are not a live GUI/LLM/PTY/patch execution or live jobs-service reachability. External limits recorded in the closure rows remain unchanged. Earlier-round raw receipts are superseded historical evidence and are not counted as fresh proof merely because their saved outcomes passed.

### 4.3 Read-only verifier result on refreshed closure JSON

Exact CLI: `python3 -m tools.parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json --out /tmp/closure-seal2-final-verify.json`. Final read-only invocation recorded `2026-12-23T12:34:05Z`: exit 0, stderr empty.

| Verifier field | Result on refreshed JSON |
|---|---|
| `kind` / `schemaVersion` / `readOnly` | `dsh-parity-closure-verification` / 1 / `true` |
| `report_schema_pass` / `report_schema_errors` | **`true`** / `[]` |
| `errors` / `pass` / `ok` / `schema_audit_pass` | `[]` / **`true`** / `true` / `true` |
| `reportSha256` | `c22e9b4b67ce42c941d06bea916f0be760878591b00cba42cfaf08221484a948` |
| `evidenceAuditSha256` / `evidenceAudit.pass` | `aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f` / `true` |
| `evidenceAudit.schemaErrors` / `warningCount` / `warningsDispositioned` | `0` / `0` / `true` |
| `evidenceAudit.receiptsAudited` / `auditedOwnedCount` / `auditedAdditiveCount` | `75` / `68` / `7` |
| `evidenceAudit.comparisonResults` / `savedMatchesFresh` | `{match: 74, divergence: 1}` / `true` |
| `evidenceAudit.archive` | `archive_verify: true`, `objectCount: 48`, `receiptReferenceCount: 75`, `errors: 0` |
| `runtimeWitnesses.present` | `true`, receipt IDs `EV-RUNTIME-D7-CALLS`, `EV-RUNTIME-F01-ARMS` |
| `runtimeWitnesses.audit.pass` / `matchesFresh` / `receiptsAudited` | `true` / `true` / `2` |
| `runtimeWitnesses.archive` | `archive_verify: true`, `objectCount: 3`, `receiptReferenceCount: 2`, `errors: 0` |
| `runtimeWitnesses.files` | `fileCount: 10`, `totalBytes: 1400363`, digest `87f8caff722aaf4fb5d0e7324d13078902c35d1f80d42efff341ea2c35fc7824` |
| `closure_rows_total` / `closure_rows_checked` / `closure_rows_passed` | `41` / `41` / `41` |
| `closure_status_counts` | `closed_fixed: 32`, `closed_verified_not_a_defect: 4`, `closed_documented_external_limit: 5` |
| `actions_checked` / `action_checks_passed` | `31` / `true` (all 31 `action_checks` entries have `pass: true`, `errors: []`) |
| `closure_open_items` | `0` |
| `host_binding_pass` | `true` |
| `hostBinding.liveHost.version` / `command` | `0.3.0-rc.4` / `/usr/local/bin/dsh` |
| `hostBinding.liveHost.cliSha256` / `cliBytes` | `40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb` / 699 |
| `hostBinding.liveHost.asarSha256` / `asarBytes` | `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314` / 246219346 |
| `hostBinding.manifestMatchesActualHost` | `true` |
| `hostBinding.receiptsBoundToActualHostCount` / `expectedReceiptCount` | `70` / `70` |
| `hostBinding.staleHostReceipts` | `[]` |
| `finalCode.head` / `currentHead` | `dab9d3710bc630e46354a7decf198d3a8ea3b6b6` (fresh evidence commit) |
| `finalCode.baselineHead` | `f72a58898b6908eefdf7f7346b34060e946cab91` |
| `finalCode.headRelation` / `headAccepted` | `descendant_commit` / `true` |
| `finalCode.sourceTreeSha256` / `sourceTreeFileCount` | `a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b` / `670` |
| `finalCode.receiptsBoundToFinalSourceCount` / `staleReceipts` | `70` / `[]` |
| `finalCode.additiveReceiptsWithoutSourceFingerprintCount` | `7` (named in `additiveReceiptsWithoutSourceFingerprint`, disclosed below) |
| `finalCode.receipts_final_code_hashes_match` / `manifestBaselineMatchesFinalSource` | `true` / `true` |
| `frozenChecked.pinnedArtifacts` | 3 pinned artifact paths |
| `frozenChecked.rawArtifactsDeclared` / `rawArtifactsVerified` | `282` / `282` |
| `frozenChecked.rawBytesDeclared` / `rawBytesVerified` | `3362876` / `3362876` |
| `frozenChecked.receiptFilesDeclared` / `receiptFilesVerified` | `63` / `63` |
| `frozen_mismatches` / `frozenMismatches` | `0` / `[]` |
| `receipts_final_host_matches_actual` / `receipts_final_code_hashes_match` | `true` / `true` |

The seven additive receipts intentionally lack a `baseline.sourceTreeSha256` field in their receipt schema; all are inventory-verified, owned-audited, archived, and bound by the canonical owner hash. All 68 owned receipts carry the fresh final source binding. The verifier was initially run locally by the closure author on the author draft, and the team-lead independently reran it on the accepted final JSON bytes; it is deterministic self-check evidence, not independent external verification or release authority.

## 5. Frozen verdict mapping and carried limits

The closure report does not replace the frozen official parity verdicts. Its 15 `frozenVerdictMappings` entries map machine rows to this remediation closure as stored in the JSON. Frozen verified verdict counts remain `DIFFERENT_ACTIONABLE: 7`, `EQUIVALENT: 88`, `EQUIVALENT_BY_DIFFERENT_MECHANISM: 9`, `UNKNOWN: 44`; `verdictsChanged: false`. The closure statuses in §1 are remediation dispositions, not upgrades of any frozen machine verdict.

Carried external limits and verification boundaries:

- Five rows remain `closed_documented_external_limit` (`EXT-F04`, `EXT-F05`, `EXT-F07`, `EXT-EVIDENCE`, `EXT-D08`): documented host/product limits, not parity defects resolved by production code.
- Four frozen observations (`AF-03`, `AF-04`, `AF-05`, `AF-06`) remain `closed_verified_not_a_defect`, with zero verdict changes and no upgrades.
- Controlled boundary and runtime-witness receipts are deterministic synthetic/adapter-wire evidence. They do not establish live GUI, LLM, PTY, or patch execution, live jobs-service reachability, or generic absolute parity; those limits remain explicit in the closure rows and official evidence.
- The fresh evidence manifest is not a clean-worktree assertion: it records the measured dirty baseline status entries. The canonical source fingerprint independently identifies the frozen source files. Archive verification does not synthesize missing historical bytes or upgrade old receipts.
- The tracked claims sidecar is supplemental provenance only, never an oracle, evidence eligibility certificate, or closure authority. Authoritative tracked documentation and tests remain separate. `closure-seal-2` did not modify the sidecar; `evidence-seal-2` rebound and committed it before this closure refresh.
- No independent external reviewer acceptance, hosted CI pass, GitHub PR merge, release, or tag is claimed. The team-lead's separate acceptance review and P_DOCS rerun are recorded in the sign-off boundary and A31 summary. The evidence-owner fresh measurements are transcribed in §3. Independently of those logs, after refreshing these two files `closure-seal-2` ran only the six-module P_DOCS group as local validation: exit 0, `155 passed, 1 warning in 33.47s` (`/tmp/closure-seal2-docs-tests-final.log`). That corroborates the docs group only; it did not rerun the evidence owner's other five Python groups or Node suite. The read-only closure verifier was run by the same author and is not independent sign-off.

## 6. Historical provenance and superseded claims

Freshness was repaired by distinguishing active claims from historical records:

- All active artifact hash, generation-time, run, audit, test-count, source-tree, receipt-binding, and closure-verification claims were rebound to the fresh post-absorption official evidence and logs above. The previous refresh's active fingerprints, audit hashes, test totals, and receipt hashes are not represented as current.
- Honest historical references retained in the JSON remain history only: superseded prior-round narratives, earlier accepted observations quoted as earlier, older official evidence generations, and frozen verdicts intentionally preserved. They confer no current proof or eligibility merely because they were once accepted.
- The previous Lead-reviewed refresh and its receipts are superseded by this fresh evidence on frozen source `f72a588`; no earlier `Lead-reviewed` label is carried forward to these bytes. This refreshed report was separately reviewed and accepted by the team-lead on 2026-12-23T12:36:55Z, as recorded in this report and the A31 summary.
- The fresh evidence and tracked sidecar were committed by `evidence-seal-2` as `dab9d3710bc630e46354a7decf198d3a8ea3b6b6` on frozen baseline `f72a58898b6908eefdf7f7346b34060e946cab91`. `closure-seal-2` changed only these two excluded root closure files and left them uncommitted; the team-lead reviewed, accepted, and committed them on 2026-12-23T12:36:55Z.

## 7. Closure row register — JSON mirror

The following register is rendered directly from the refreshed JSON `closure_rows`: identifier, status, referenced action IDs, scope, and exact closure evidence text.

### F-01 — `closed_fixed`

**Action IDs:** `A05`, `A08`, `A10`, `A29`

**Scope:**

Before: installed Bash foreground success and structured tool failure did not reach pinned hooks with pinned SDK-compatible flat frames, and merge_guard lifecycle state depended on ambiguous success interpretation. Fix: strict descriptor-only admission, affirmative normalized foreground success, conservative uncertainty, typed tool.error/is_interrupt fail-closed projection and separate raw contract; D2 eligibility is pinned to the newest fully matching official arm matrix.

**Closure evidence:**

Official EV-RUNTIME-F01-ARMS SHA-256 794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66, schemaVersion2, comparison match, 801/801 predicates true across 27 arms (retireAfterPost 4, keepActiveAfterPostUntilNextAllowedCall 22, neverMintedAskCancel 1). Negative controls include non-affirmative terminal states, malformed/custom inputs, background launches, conflicting/unrelated/typed failures and known/unknown interruption. Real pinned merge_guard_pre/post and real Python worker: 4 immediate retirements, 22 retained active tokens with correct later allow/consume, 1 cancel/non-mint arm; legacy pre-fix normalizer discriminator retains token. Controlled rc.4-shaped fixtures only, not live GUI/tool/GitHub merge. Fresh Round-38 post-absorption contract204 passed, runtime101 passed, complete Node 581 passed. D2 documentation/test alignment included A29.

### F-02 — `closed_fixed`

**Action IDs:** `A11`, `A12`, `A29`

**Scope:**

Before: DSH pre-execute could compute inject/notify directives without rendering them to the installed host, while normalized team_task_update could not express the pinned composite owner+dependency update. Fix: pure origin-aware decisions plus host delivery of admitted inject via exec.agent.inject and bounded notify warnings; refusal suppresses advisories; deny remains strict host deny, never deferContext; unsupported composite update is visibly refused without mutation; normalized service failures emit structured diagnostics.

**Closure evidence:**

A11/A12/A29 pure and real-wire tests plus fresh complete Node 581 pass, including pre_advisories, lifecycle, approval, tool_catalog and turn_stop tests. Official D7 runtime fixture exercises attributed shadow/guidance diagnostics through real adapter wire/HarnessWorker/Python worker/pinned launcher. Inject delivery is advisory model-facing context only; notify is operator/developer warning, not a fabricated UI message or deferContext. All tracked claims/matrix rows aligned; no new host API or unsupported field is injected.

### F-03 — `closed_fixed`

**Action IDs:** `A06`

**Scope:**

Before: native skill calls with PACT pin/prune names did not reach pinned hook vocabulary. Fix: map only own native args.name pact-pin-memory/pact-prune-memory to PACT:pin-memory/PACT:prune-memory; strip client-forged args.skill; preserve unrelated names and types.

**Closure evidence:**

Fresh complete Node 581 passed including tool_normalization/harvest_root; receipt EV-L5-005 real pinned writer oracle corroborates alias semantics and forged/absent/unrelated controls. Fresh contract204 passed for preserved adapter boundaries. No upstream hook edit.

### F-04 — `closed_fixed`

**Action IDs:** `A13`, `A28`

**Scope:**

Before: turn-stopping service lookup assumed optional jobs availability and did not fully bound invalid service results; background task projection could misreport stopping/ownership or silently hide absence. Fix: fail-safe ctx.get/try-catch resolution, bounded shape validation, caller-owned active filtering, installed kind/status mapping only for hook projection (stopping→running without mutating raw JobView), one-steer-per-turn guard, disposal cancellation and explicit structured JOBS_SERVICE_UNAVAILABLE on absent/throwing/rejecting/invalid/hanging service.

**Closure evidence:**

Fresh official EV-BOUND-F04 SHA-256 0d67bb73e9ee8f339c2f1655c9551bdad8bf983b5d586f705d6cfd083f41391f, 67271 bytes, schemaVersion2 match, 32/32 predicates; real adapter wire plus real pinned worker controls installed-shaped optional service, absence, rejection, malformed list, hanging bounded list and caller filtering. Fresh Round-38 complete Node 581 passed, boundaries 20 passed, runtime101 passed. Evidence is controlled fixture, not live PACT ctx reachability or live LLM steering; delivered warning is operator/developer logger.warn only, stronger user/model-visible warning F-ARCH-02 remains unmet external scope and is not promoted as delivered.

### EXT-F04 — `closed_documented_external_limit`

**Action IDs:** `A13`, `A28`

**Scope:**

External boundary attached to F-04: live installed plugin-context reachability of optional ctx.jobs and actual LLM response to steering were not directly observed. This is scope of the installed-shaped fixture, not an unfixed adapter action; absence/failure handling is fixed and tested in F-04.

**Closure evidence:**

EV-BOUND-F04 schemaVersion2 match32/32 explicitly records reachability and live LLM steering not observed and the service is injected as installed-shaped ctx.get('jobs') only through controlled real adapter/worker. Installed dsh-jobs contract is cited read-only from rc.4 ASAR. No claim of live steering success or fabricated session_crons; operator/developer warning limitation disclosed under F-04/A13.

### F-05 — `closed_fixed`

**Action IDs:** `A01`, `A02`, `A03`, `A04`, `A11`, `A14`, `A29`

**Scope:**

Before: pinned acceptance_stall_launcher emitted top-level continue:false/stopReason intent that v1 directives ignored. Fix: explicit strict envelope v2 with typed turn_stop, decoder recognizes top-level boolean continue=false plus bounded sanitized reason only, additive fold after refusals, capability negotiation fail-closed. Where a strict enforced deny already exists, emit visible PACT_TURN_STOP_GUIDANCE alongside it; never inject unsupported host fields or claim forced graceful end. The one-time C2 session-identity export is an intentional probe-environment allowance on enforce call1 only, never enforcement.

**Closure evidence:**

Official EV-RUNTIME-D7-CALLS SHA-256 b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5, schemaVersion2 match, 209/209 predicates true. Enforce calls1-2 next, calls3-4 strict deny without turn_stop, calls5-6 strict deny + v2 attributed turn_stop continue:false and guidance; shadow all six next with attributed intent shadowed only. Measured log expectations: enforce call1 is the only call permitted the single one-time structured info C2 session-identity export (exported CLAUDE_CODE_SESSION_ID), alongside an unrelated bootstrap shadow warning; enforce call2 only that bootstrap warning; enforce calls3-4 no logs; enforce calls5-6 one attributed turn_stop_requested warning each. Shadow calls are warn-only: one bootstrap warning each on calls1-2; one acceptance-stall advisory each on calls3-6; and each of calls5-6 also carries an attributed turn_stop_requested warning in addition to its advisory (two warn entries each). Any info entry on another call, or missing/duplicate/retitled/wrong-session/wrong-level/extra info on enforce call1, is rejected. Real adapter wire/HarnessWorker/Python worker/pinned launcher in controlled rc.4-shaped fixtures. Fresh Round-38 contract204 passed, runtime101 passed, Node 581 passed, P_DOCS group 155 passed. EXT-F05 records the installed host's lack of graceful termination sink.

### EXT-F05 — `closed_documented_external_limit`

**Action IDs:** `A14`, `A28`

**Scope:**

Installed DSH PreToolDecision supports only allow/deny/cancel/ask; deny materializes a failed canonical result and concludeTurn is only for successful terminal results. The adapter therefore cannot turn a denied pre-execute call into a host-graceful end. Adapter fix is closed under F-05; this host API boundary is closed_documented_external_limit and explicitly warns the model/user through strict deny guidance.

**Closure evidence:**

EV-BOUND-F05 SHA-256 1bd93bdc8312896bab12048e435a7198e5104380847942a49471d67932f0a7ad, schemaVersion2 match, 18/18 predicates; controlled canonical tool.pre through real adapter listener and real pinned worker validates strict deny reason/guidance, v2 attributed intent and structured warning, with negative controls on unsupported fields. D7 receipt independently confirms calls1-6. D7 gate remains shadow/blocked/ineligible, never upgraded to graceful-end enforcement. No live LLM/human obedience claimed.

### F-06 — `closed_fixed`

**Action IDs:** `A08`, `A09`

**Scope:**

Before: ralph/workflow were wrongly treated as canonical Agent subagent dispatch. Fix: preserve them as own raw tool names in their own catalog channel gated native_dispatch, emit matching event identities, keep Agent spawn policy separate, and bind alias/runtime/catalog conformance to a dated observed snapshot.

**Closure evidence:**

Fresh complete Node 581 passed including tool_catalog/catalog_alias/event normalization; fresh catalog/evidence group255 passed including test_tool_catalog conformance. EV-L5-003 corroborates raw identity policy. ralph/workflow are catalog-declared raw dispatch channels, not fabricated canonical Agent calls.

### F-07 — `closed_fixed`

**Action IDs:** `A07`, `A09`, `A28`

**Scope:**

Before: apply_patch could bypass file-tracking because pinned hooks consume one canonical file_path while native apply_patch DTO offers one input string and may address multiple files. Fix: strict installed DTO admission and conservative single unambiguous Add/Update target reporting; refuse in enforce every multi-target, delete/move/copy/conflicting/malformed case before tracking with PATCH_TRACKING_LIMITED + split-file repair guidance and zero partial targets. Shadow/off receive honest mode-labelled warning only and never fake enforcement.

**Closure evidence:**

EV-BOUND-F07 SHA-256 2dac303c99f7c34b05dfcc6ef0d84853ef33eaecce9529fcfad2522d8b3388c4 schemaVersion2 match, 25/25 predicates across single-target positive controls, multi-target/delete/move/rename/copy, conflicting/dual-key/forged path, wrong-type and shadow/off controls. Fresh Round-38 complete Node 581 passed; boundaries 20 passed; catalog/evidence255 passed including alias contract. Controlled DTOs through real wire/worker only; no live patch executed. EXT-F07 documents pinned single-path limitation.

### EXT-F07 — `closed_documented_external_limit`

**Action IDs:** `A07`, `A28`

**Scope:**

Pinned PACT v4.9.9 track_files.py/file_tracker.py accept only one hook-facing file_path per call. Native installed DSH apply_patch is multi-target and this upstream contract does not admit an incremental target set. Closed as documented external boundary: enforce refuses untrackable forms visibly before execution, while shadow/off are honestly warning-only and may execute natively without tracking; no partial path or universal multi-target tracking is claimed.

**Closure evidence:**

EV-BOUND-F07 schemaVersion2 match25/25 records installed rc.4 apply_patch DTO shape and pinned tracker single-path sources read-only; controlled synthetic DTO execution through adapter wire + real Python worker confirms enforce strict deny guidance vs shadow/off honest pass-through warning. Fresh Node 581/boundaries 20. External limit is the unchanged pinned tracker contract/host shape, not an unfixed closure item; enforce is default offered policy and shadow mode limitation is disclosed.

### F-08 — `closed_fixed`

**Action IDs:** `A16`, `A17`, `A18`

**Scope:**

Before: a foreign PACT session starting with cwd in a shared checkout could overwrite another session's managed project-memory block in .claude/CLAUDE.md. Fix: pinned resolver/baseline RPC confirms exact managed document and project baseline; pure guard independently validates canonical paths, slug, baseline and managed ownership; private per-state-root lock serializes cooperative PACT lead initialization; live/unknown foreign owner block is preserved byte-exact while latest bytes outside are retained, atomic same-dir mode-preserving write plus readback/baseline coherence. Resolver/lock/safety failure skips ownership-mutating upstream hook with visible guard-unavailable while retaining fail-closed code/reason; restoration errors are explicit.

**Closure evidence:**

Official final namespace receipts EV-L7-001, EV-L7-003..008 etc (owned68, fresh deterministic probes) exercise pinned upstream resolver and real separate-process integration including foreign block preservation, user-content retention, symlink/cyclic/baseline confinement, forged-claim rejection, orphan lock manual recovery and unavailable fail-safe. Fresh Round-38 complete Node 581 passed including project_memory_guard/project_memory_integration; state138 passed including project_memory_resolver. Cooperative PACT startups are serialized. Caveat inside closed fix: in-flight observers may transiently see upstream pre-guard write until exact restoration, and uncooperative external writers can race merge/write; no cross-process atomicity against arbitrary non-PACT writers is claimed. Persistent clobber defect is closed_fixed.

### F-09 — `closed_fixed`

**Action IDs:** `A19`

**Scope:**

Before: task state operations and derived blocks could follow symlinks or escape confined task roots, enabling outside-path writes/removals. Fix: shared state_paths confinement and no-follow owned-regular-file checks on reads/writes/removals/locks; derived block confinement, root-alias restricted to actual root, canonical bounded ids, safe metadata names and astral-Unicode truncation.

**Closure evidence:**

Fresh Round-38 complete Node 581 passed including state_confinement/state_paths/tasks; official EV-L10-002/003 supporting evidence; negative controls cover leaf/parent/dangling symlinks, non-regular nodes, escaped derivedBlocks and hostile metadata names with outside victim bytes unchanged. Scope is DSH adapter task state under its state root, not OS sandbox against same-user malicious concurrent rename races.

### F-10 — `closed_fixed`

**Action IDs:** `A21`

**Scope:**

Before: worker socket parents/sockets and identity records were created under ambient umask/default file modes, allowing group/other access. Fix: private mode0700 adapter-owned socket parents, mode0600 AF_UNIX socket after bind, private identity parent and exclusive no-follow mode0600 identity temp fd write/fsync/fchmod then atomic replace/readback; strict configured paths fail typed without repair/relocation, overlong socket paths refused non-retryably before filesystem mutation.

**Closure evidence:**

Fresh Round-38 complete Node 581 passed including worker_private_state, worker_socket_path and worker_identity; state138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 supporting evidence. Negative controls cover ambient umask0022/0777, pre-existing permissive operator paths not silently repaired, symlink/FIFO/hardlink victims untouched, path length including UTF-8+NUL and real AF_UNIX bind limit. Cross-user hostile parent tampering is outside ownership scope.

### L10-ADJ-01 — `closed_fixed`

**Action IDs:** `A20`

**Scope:**

Adjacent hardening, not an established runtime-parity defect: team roster/inbox/removal state now validates member names via [A-Za-z0-9_-]+, caps identifiers at255 and extension-adjusted member names at250, enforces private/no-follow confinement and temporary-file private modes, rejecting traversal/symlink attacks without touching victims.

**Closure evidence:**

Fresh Round-38 complete Node 581 passed including team_confinement/state_confinement; boundary round-trip names and oversized/astral controls. This is requested defense-in-depth for team state ownership/permissions; no parity verdict is upgraded and no reachability as an exploitable PACT runtime path is claimed.

### FCA-SCHEMA-01 / AF-02 — `closed_fixed`

**Action IDs:** `A22`

**Scope:**

Before: frozen v1 receipts omitted required supersedes fields for four L7 receipts, used incomplete/imprecise environment/scope metadata, and audit pass was false. Fix: new versioned schema-v2 generator/auditor in new remediation namespace with explicit supersedes null/predecessors, factual child cwd, full forwarded whitelist and literal scope statements; archive lineage retained and frozen namespace never rewritten.

**Closure evidence:**

Official manifest SHA-256 f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1/243645 bytes, generated2026-12-23T12:05:46Z inventoryUpdated 2026-12-23T12:06:24Z, inventory digest 87b6246b74f6c7000881f3e74b465110bf41457c512bf1ef9515e03507c7d09c count75. Audit SHA-256 aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f/50461 bytes pass=true audit_pass=true schema_errors0 errors[] warnings[] warningCount0 warningsDispositioned=true receiptsAudited75 manifestErrors[]; archive verification 48 objects/75 refs/errors[]. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43); boundaries exited 0: 20 passed, 1 warning in 31.06s.

### AF-01 — `closed_fixed`

**Action IDs:** `A15`, `A24`

**Scope:**

Before: evidence tooling had two independent defects: adapter forge readiness timer was invoked unawaited and could leak/unhandled-reject; frozen probe record_ok precedence raised AttributeError on controlled explicit forge absence. Fix: A15 awaited bounded typed readiness recording clearing timers/catching failures; A24 corrected versioned fork records explicit absent/timeout observation without changing frozen original bytes.

**Closure evidence:**

EV-AF01-ORIGINAL SHA-256 c71525159e5d607f49c8c37ea5778809565bd55788f9bc19bd1da50cab20189a/21862 bytes match10 records the original immutable probe raising AttributeError at scenarios_a.py:313 under controlled forge=None, with frozen module interpreter binding to the executing driver runtime and frozen bytes unchanged. EV-AF01-RETRY SHA-256 473651fd06190b6fb1743b96995b1dbfd57a249a6912f069771be1e2f36cf44a/22310 bytes match12 supersedes original, explicit forge_absent/not_applicable typed bounded timeout. Controlled explicit forge=None evidence only, not live host timing. Fresh Round-38 complete Node 581 passed including forge_readiness; boundaries exited 0: 20 passed, 1 warning in 31.06s including probe regression and both AF01 receipts. This was evidence/probe tooling, not a DSH parity defect.

### AF-03 — `closed_verified_not_a_defect`

**Action IDs:** `A27`

**Scope:**

Audit question whether existing_test_result receipts improperly support accepted parity. Verified not a defect: IVR-L6-007 is corroboration only; 62 fresh deterministic results support its context and zero accepted non-UNKNOWN verdicts depend on existing test evidence.

**Closure evidence:**

post-absorption dispositions SHA-256 775a36ef470f836685624b2e5518478f2c2f65ad9d596512b7fc4026af7a3341/23765 bytes, generated 2026-12-23T12:06:28Z: evidenceClassCounts existing_test_result1 fresh_deterministic_probe62, verdict_dependency_count0, flaggedDependencies[], verdictChanged false, closureStatus closed_verified_not_a_defect. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43), including audit/dispositions guards. No frozen verdict upgraded.

### AF-04 — `closed_verified_not_a_defect`

**Action IDs:** `A27`

**Scope:**

Catalog counts audited: 60 EQUIVALENT tool rows consist of 26 canonical-mapped and 34 raw-passthrough results; remaining raw categories are honestly separated rather than inflating parity. Verified not a defect in accounting or frozen verdicts.

**Closure evidence:**

post-absorption dispositions: rawCatalogRowCount64, equivalentToolRowCount60, canonicalMappedEquivalentCount26, rawPassthroughEquivalentCount34, unknownRawPassthroughCount2, actionableMismatchCount2; closure verified_not_a_defect and verdicts unchanged. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43) including conformance/tool catalog tests.

### AF-05 — `closed_verified_not_a_defect`

**Action IDs:** `A27`

**Scope:**

Audit of intentionally divergent receipts confirmed they are recorded as scope-limited intentional divergences with explicit rationale, not silently normalized or counted as EQUIVALENT. Verified not a defect.

**Closure evidence:**

post-absorption dispositions inventories intentionalDivergenceReceiptCount8 and preserves rationale per receipt; frozen verdicts and raw outputs unchanged. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43) including dispositions consistency checks.

### AF-06 — `closed_verified_not_a_defect`

**Action IDs:** `A27`

**Scope:**

Audit of nonzero-exit receipts confirmed the four are expected negative/keyless controls (for example doctor missing credentials), not unreported infrastructure failures. Verified not a defect.

**Closure evidence:**

post-absorption dispositions records nonzeroExitCount4, nonzeroReceiptCount4 and expected nonzero disposition; raw expected exit codes preserved without normalization. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43).

### VERIFY-B-L8-PROVENANCE-01 — `closed_fixed`

**Action IDs:** `A23`

**Scope:**

Before: nine receipts referenced earlier record.mjs revisions whose bytes were not archived, so provenance could not be reproduced. Fix: content-addressed execution-script archive stores every newly executed revision before run read-only; receipts bind retained bytes and final recorder. New tooling closed_fixed; unrecoverable external historical bytes are separately EXT-EVIDENCE.

**Closure evidence:**

Final audit archiveVerification verifiedAt2026-12-23T12:06:24Z: archive_verify true, 48 content-addressed objects all mode0444/readOnly/hashMatchesName true totalling2,386,759 bytes, receiptReferenceCount75, errors[]. Audit object total collection above. Final retained L8 recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975; fresh EV-L8-015..019 bind archived recorder revisions. Provenance file SHA-256 b09dd2906aaee9e606d3f30d998f85a683c9e36b70d317bc16a822db1b845af0/21968 bytes. R34 archive docstring correction does not change executable behavior. Fresh catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43); boundaries exited 0: 20 passed, 1 warning in 31.06s, including EV-BOUND-EVIDENCE.

### EXT-EVIDENCE — `closed_documented_external_limit`

**Action IDs:** `A23`, `A28`

**Scope:**

Nine old frozen L8 receipts referenced declared script hashes absent from the new content-addressed archive. Six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive; three are not retained. Missing bytes cannot be fabricated or retroactively archived; old verdicts are never upgraded. Proven with new tooling and recorded as closed_documented_external_limit.

**Closure evidence:**

provenance/ext-evidence.json SHA-256 b09dd2906aaee9e606d3f30d998f85a683c9e36b70d317bc16a822db1b845af0/21968 bytes, generated2026-12-23T12:05:46Z: frozenCommit98959a6f2682f71ee35c705dddbdfed29d3964b3, frozen_unchanged true, oldReceiptCount9, affectedOldRowCount5 (TASK-01-mirror-write-through,TASK-02-metadata-merge,LIF-01-stop-agent-taskstop,LIF-02-wake-ledger,LIF-03-adoption-reconcile), oldVerdictsUpgraded0, externalEvidenceClosure closed_documented_external_limit. EV-BOUND-EVIDENCE SHA-256 112bb68f17ce2583635a0fbe0058d0429938517e1b28fca52eca04bf65b2ff01/38212 bytes match10 includes negative controls for nonexistent/fabricated old bytes and retained references not mislabeled as old receipt bytes. This is a transparent proven evidence limit, not an unfixed remediation action.

### D1 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift: event.tool.fail honestLimit said only host isError reached the hook. Corrected claim-matrix to the actual typed frame tool.error={message,is_interrupt}, with bounded message and fail-closed interruption classification. Verdict stays DIFFERENT_ACTIONABLE with runtime-backed documented closure.

**Closure evidence:**

Tracked docs/conformance/claim-matrix.json and witness bindings updated. The tracked post-absorption supplemental snapshot claims/claim-corrections.json, committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6, has SHA-256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905, 436994 bytes, generated 2026-12-23T12:10:18.000Z, Plan Revision 41, run final-round38-a1bf7105, completeness complete, codeBinding verifiedAgainstCurrentFingerprint true at HEAD f72a58898b6908eefdf7f7346b34060e946cab91 and canonical fingerprint a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b/670, and records D1–D8 closed_fixed with verdictChanged false. It is supplementary provenance only, never an oracle, evidenceRef authority, eligibility certificate or closure authority; tracked docs/governance/tests are authoritative and the closure author did not edit the sidecar; evidence-seal-2 rebound it before the evidence commit. Fresh Round-38 hermetic P_DOCS six-module group on the frozen post-absorption tree exited 0: 155 passed, 1 warning in 34.12s, including test_claim_matrix/test_docs_claims.

### D2 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift/eligibility governance: merge_guard_pre actual enforced/proven mode persists, but promotion eligibility is a static human-maintained declaration justified only by exact current official F01 arm match on frozen source. Matrix/README/tests updated to current post-absorption receipt; old evidence confers no eligibility. Other modes unchanged.

**Closure evidence:**

post-absorption EV-RUNTIME-F01-ARMS SHA-256 794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66, schemaVersion2, comparison match, 801/801 predicates true across 27 arms on exact canonical fingerprint a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b/670 at HEAD f72a58898b6908eefdf7f7346b34060e946cab91. gate-matrix and render-tested tables, witness bindings/current supplemental provenance/tests updated. Fresh Round-38 docs-truth group exited0: 155 passed, 1 warning in 34.12s. No automatic certification or policy mode changed.

### D3 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift: wait_filler_gate description was narrowed to deterministic-core parity actually probed, explicit host/policy/fault/doctor evidence blockers and low-priority rationale; remains shadow/blocked/ineligible rather than implying general parity.

**Closure evidence:**

gate-matrix.json and rendered DSH documentation updated consistently; fresh Round-38 P_DOCS group 155 passed including test_gate_matrix and docs evidence ledger. Frozen verdict/mode/eligibility not upgraded.

### D4 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift: worktree_guard separates conditional deterministic hook parity when PACT_WORKTREE_PATH is present from installed-host activation reachability, which remains UNKNOWN; retains shadow/ineligible and UNVERIFIED-1 rather than claiming active host coverage.

**Closure evidence:**

gate-matrix.json and rendered table/docs updated; fresh Round-38 P_DOCS group 155 passed. This is closure of a docs overclaim, not a product runtime change or upgrade of frozen UNKNOWN.

### D5 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift: dispatch_gate raw read list no longer claims team_name exists on agent.spawn.pre; actual pinned gate reads subagent_type/name/prompt and resolves session team/registered names/assigned tasks from scratch context and team config. Documentation/matrix aligned to that payload/resolver split.

**Closure evidence:**

gate-matrix.json, rendered docs and tests aligned; the tracked post-absorption supplemental sidecar committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6 (SHA-256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905, 436994 bytes, generated 2026-12-23T12:10:18.000Z, Plan Revision 41, run final-round38-a1bf7105) records D5 closed_fixed with verdictChanged false, but is supplementary provenance only and confers no authority; tracked docs/tests are authoritative. Fresh Round-38 P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s, including tests pinning matrix rendering. No new host fields fabricated.

### D6 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift: handoff_ordering_gate raw composite owner+addBlockedBy is not expressible through normalized DSH team_task_update; raw variety-deny branch cannot fire from normalized frames. Docs now record this honestly; independent F-02 host fix visibly refuses unsupported composite update without mutation and renders inject diagnostics where supported.

**Closure evidence:**

gate-matrix.json/docs and tests aligned; the tracked post-absorption supplemental sidecar committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6 (SHA-256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905, 436994 bytes, generated 2026-12-23T12:10:18.000Z, Plan Revision 41, run final-round38-a1bf7105) records D6 closed_fixed with verdictChanged false, but is supplementary provenance only and not authoritative; tracked docs/tests govern. Fresh Round-38 P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s, and real-wire F-02 verification is covered by the fresh Round-38 Node suite including turn_stop/turn_stopping/pre_advisories. Frozen gate mode/verdict unchanged; no false claim raw hook parity.

### D7 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift: acceptance_stall_launcher witness refreshed from stale Claude-only evidence to fresh deterministic real adapter bridge calls1-6 with pinned v4.9.9 launcher. Documentation records enforce thresholds and v2 attributed intent/guidance, shadow all-next diagnostics only, installed host graceful end external, gate shadow/ineligible. Measured logs permit one one-time structured info C2 session-identity export only on enforce call1; every other call expects warn-level/turn diagnostics with no info entry.

**Closure evidence:**

Official post-absorption EV-RUNTIME-D7-CALLS SHA-256 b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5 schemaVersion 2 match 209/209 predicates. Measured log expectations: only enforce call1 may carry the single structured info C2 session-identity export (exported CLAUDE_CODE_SESSION_ID), alongside an unrelated bootstrap shadow warning; enforce call2 only that warning; enforce calls3-4 no logs; enforce calls5-6 one attributed turn_stop_requested warning each. Shadow emits warn-only diagnostics: one bootstrap warning each on calls1-2; one acceptance-stall advisory each on calls3-6; and calls5-6 each carry both that advisory and an attributed turn_stop_requested warning (two entries each); all info entries outside the one enforce-call1 C2 allowance are rejected as unexpected. acceptance_stall_launcher remains shadow/blocked/ineligible diagnostic guidance only, never steering or forced graceful end. Matrix/README/plan synchronized; the tracked post-absorption supplemental sidecar committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6 (SHA-256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905, generated 2026-12-23T12:10:18.000Z, Plan Revision 41) is supplementary provenance only, records D7 closed_fixed with verdictChanged false and confers no authority beyond tracked docs/tests. Fresh Round-38 P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s; official boundary receipt EV-BOUND-F05 is retained. No frozen verdict promoted and no claim shadow enforces.

### D8 — `closed_fixed`

**Action IDs:** `A29`

**Scope:**

Claim drift/docs accuracy: validate_handoff unsupported DSH inputs/capability declared as explicit product-scope row citing docs, while keeping bounded verdict shadow/ineligible; no DSH SubagentStop control channel exists and observe-only subagent/end forwards no required transcript/final-message/job fields. Runtime warning is not claimed; external boundary in EXT-D08.

**Closure evidence:**

docs/platforms/unsupported.md product-scope row, docs/platforms/dsh.md matrix and test_docs_unsupported/test_claim_matrix updated; the tracked post-absorption supplemental sidecar committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6 (SHA-256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905, 436994 bytes, generated 2026-12-23T12:10:18.000Z, Plan Revision 41, run final-round38-a1bf7105) notes D8 closed_fixed with verdictChanged false but is supplementary provenance only and not authoritative; tracked docs/tests govern. Fresh Round-38 P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s, including exact availability/literal citation guards. EV-BOUND-D08 receipt confirms docs-only visibility and discarded inputs; verdict unchanged.

### T-01 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

README release status corrected and refreshed for the post-absorption source: v0.11.1 is the current released version with GitHub release artifacts and PyPI verified. Absorbed pinned PACT v4.9.9 (vendor c56c722b) is not released and not claimed verified as a release; v0.11.1 release evidence is never cited as PACT v4.9.9 release parity. Prior README broad published/M0-M6 wording remains superseded while historical release evidence stays accurately scoped.

**Closure evidence:**

README, docs/roadmap.md, docs/latency.md and docs/architecture/absorb-upstream-v4.9.9.md aligned; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s, including test_docs_claims/test_docs_evidence_ledger.

### T-02 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

Latency figures labeled prominently historical PACT v4.8.36 measurements (4.1-4.8s first run, 201-380ms steady, 28-31ms warm, recorded 2026-12-03 when five PreToolUse hooks existed; six since v4.9.4 acceptance_stall_launcher). Not presented as current PACT v4.9.9 or DSH 0.3.0-rc.4 performance; docs/latency.md and README state the figures have not been re-measured on PACT v4.9.9.

**Closure evidence:**

README inline historical label and docs/latency.md prominent qualification aligned; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s including docs claims/ledger checks. No new latency measurement invented.

### T-03 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

Catalog evidence profile preserved as dated observed snapshot dshVersion 0.2.2-rc.5 / profile pact / agentPreset null / captureScope sdk-bindings at 2026-12-02. Veto-capable count scoped to that capture (2 of 14 historical gate/policy rows) rather than falsely claiming current 15-row coverage; doctor old-version wording visibly dated. Current independent runtime source/fingerprint is separately stated.

**Closure evidence:**

claim-matrix/profile/catalog tests aligned to the dated observed snapshot without fake restamp; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s and fresh P_CATALOG_EVIDENCE group exited 0: 255 passed, 1 warning in 103.08s including test_tool_catalog conformance.

### T-04 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

UNASSESSED raw catalog observations kept explicitly scoped as warning, not parity or release guarantees; roadmap catalog caveat retained.

**Closure evidence:**

docs/platforms/dsh.md and roadmap text reconciled; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s. No verdict silently upgraded.

### T-05 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

Release evidence scope corrected and refreshed: CHANGELOG v0.11.1 evidence was verified on upstream PACT v4.9.4; absorbed pinned PACT v4.9.9 (vendor c56c722b) is unreleased, so v0.11.1 is never cited as v4.9.9 release-parity proof. RELEASED_PIN_VERSIONS history remains accurate.

**Closure evidence:**

CHANGELOG, docs/roadmap.md, README, docs/latency.md and docs/architecture/absorb-upstream-v4.9.9.md pinned v4.9.9 source/evidence labels aligned; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s including truth ledger guards.

### T-06 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

Roadmap generic/MCP tier row corrected to agree with Tier0 implemented / Tier1 planned truth, matching G-17/plan; no T1 implementation implied.

**Closure evidence:**

docs/roadmap.md amended and tier tests reconciled; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s including test_tier_declarations.

### T-07 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

Count claims scoped and dated: current matrix has 15 rows (13 gates + 2 policies; 14 historical); G-03 enumerates 35 registrations with doctor reporting 34 reachable / 1 declared unsupported on 13 manifest event names (earlier 34/33 historical); README/roadmap current harness 0.11.1 pinned to PACT v4.9.9 records 35 hook registrations on 13 manifest event names across 29 PACT modules; python/tests/test_docs_evidence_ledger.py pins P8_COLLECTED = 1888 freshly collected tests at the current source pin (collected count, not passed count; skip inventory unchanged); v0.10.0 recorded 36 lifecycle checks / 0 failures is historical, not a fresh v4.9.9 tree count; G-41 historical 35 lane checks retained as history.

**Closure evidence:**

README/docs roadmap/latency/absorb-upstream-v4.9.9/CHANGELOG current labels reconciled; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s including test_docs_claims and test_docs_evidence_ledger. No new counts invented.

### T-08 — `closed_fixed`

**Action IDs:** `A30`

**Scope:**

Release publication wording made exact: v0.11.1 PyPI verified and GitHub release artifacts present; npm publish job succeeded but registry propagation recorded as awaiting confirmation at close-out, not claimed independently verified.

**Closure evidence:**

README/CHANGELOG release wording reconciled without upgrading registry state; fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s including test_docs_claims. Fresh authorized registry check is not fabricated.

### F1 — `closed_fixed`

**Action IDs:** `A25`

**Scope:**

Before: test_doctor_github test_a_post_auth_timeout_is_unreachable relied on0.2s timeout against cold gh exec around0.28s, so correct product behavior could be flaky. Test now controls clock/subprocess boundary deterministically, keeps production timeout unchanged and separately asserts fast-success plus timeout returns typed unreachable rather than raising.

**Closure evidence:**

Fresh Round-38 post-absorption state group observed exit0 138 passed, 1 warning in 18.33s including test_doctor_github.py. Positive/negative branches retained; no production timeout weakened.

### F2 — `closed_fixed`

**Action IDs:** `A26`

**Scope:**

Before: test_the_unsupported_warning_reaches_the_doctor patched DSH_HOME but read live PACT activation state under real home, so host state could leak into assertions. Test now isolates all relevant HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR roots and seeds a hostile decoy live record proving isolation.

**Closure evidence:**

Fresh Round-38 post-absorption state group observed exit0 138 passed, 1 warning in 18.33s including test_event_coverage.py. Hostile decoy cannot affect measured T2/registration/warning counts.

### EXT-D08 — `closed_documented_external_limit`

**Action IDs:** `A28`, `A29`

**Scope:**

Installed DSH has no Claude-Code SubagentStop hook-control channel exposing transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. Observe-only Cordis subagent/end carries a distinct provider payload; validate_handoff cannot receive these inputs and adapter forwards only provider/stopReason, discarding the rest. Docs visibility only, no runtime warning. Closed as documented external product boundary; reporting defect D8 is separately fixed.

**Closure evidence:**

EV-BOUND-D08 SHA-256 3aa586f841d7d05ed4420e09fdeb950b916211598e3970ec56d0a5577c92557a/33121 bytes schemaVersion2 match11/11 predicates validates installed rc.4 ASAR absence/observe-only shape and real-worker discarded inputs, with negative controls type mutation/token scan. Fresh boundaries exited 0: 20 passed, 1 warning in 31.06s; fresh P_DOCS group exited 0: 155 passed, 1 warning in 34.12s. Docs-only visibility limitation disclosed; no fake Capability enum or runtime diagnostic claimed.

## 8. Verification action registry — JSON mirror

The JSON `actions` array contains **31** entries, all with status `verified`; all are reproduced below with exact evidence references, summaries, and recorded commands. Commands are the evidence owner's fresh measured targeted groups for this refresh, transcribed into the JSON. The strict read-only verifier validates action structure and evidence refs; running these commands is not attributed to `closure-seal-2`.

### A01 — `verified`

**Evidence references:**
  - artifact `python/src/pact_harness/contract/directives.py`
  - artifact `python/src/pact_harness/contract/codec.py`
  - artifact `python/src/pact_harness/contract/__init__.py`
  - artifact `python/tests/test_turn_stop_contract.py`

**Summary:**

Added the explicit envelope capability/version surface: public contract envelope version 2 is emitted only for typed turn_stop directives; turn_stop requires continue=false and a bounded sanitized stop_reason. Existing version-1 strictness is retained, and directive/envelope capabilities are advertised to the worker client so older consumers cannot silently receive or accept a v2 intent.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A02 — `verified`

**Evidence references:**
  - artifact `python/src/pact_harness/runtime/decode.py`
  - artifact `python/tests/test_decode.py`
  - artifact `python/tests/test_turn_stop_decoder.py`

**Summary:**

The pure hook-output decoder now recognizes only a top-level boolean continue=false with a bounded sanitized stopReason and emits typed turn_stop in addition to any ordinary refusal. stopReason alone, continue=true and non-boolean continue do not stop; AST payload-extraction coverage is extended to the new top-level sites and limits.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

### A03 — `verified`

**Evidence references:**
  - artifact `python/src/pact_harness/engine.py`
  - artifact `python/tests/test_engine.py`
  - artifact `python/tests/test_turn_stop_engine.py`

**Summary:**

The pure engine folds typed turn_stop as additive intent after ordinary refusals, preserving deny ordering and origin attribution without turning it into a new veto-capable decision. It emits strict v2 only when turn_stop is present; ordinary envelopes remain v1.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A04 — `verified`

**Evidence references:**
  - artifact `python/src/pact_harness/runtime/warm.py`
  - artifact `adapters/dsh/lib/worker.js`
  - artifact `adapters/dsh/package.json`
  - artifact `python/tests/test_worker_capability.py`
  - artifact `adapters/dsh/test/turn_stop.test.js`

**Summary:**

The Python worker advertises supported envelope versions and the turn_stop directive capability. The JS worker negotiates v2, fails closed with explicit typed capability errors for missing or skewed capabilities instead of silently dropping intent, and the adapter package declares version 0.12.0 in this delivery tree.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


2. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

### A05 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/tools.js`
  - artifact `adapters/dsh/test/tool_normalization.test.js`
  - artifact `adapters/dsh/test/wire.test.js`
  - receipt `EV-RUNTIME-F01-ARMS`

**Summary:**

DSH foreground/result normalization now uses descriptor-only raw admission: only original ordinary plain records with own enumerable string-key data descriptors (and dense ordinary arrays where consumed) are traversed; getters are never invoked and custom prototypes, symbols, non-enumerable fields, proxies and exotics are refused. Affirmative plain foreground success normalizes to flat Bash stdout/stderr/interrupted=false while uncertain terminal states remain conservatively wrapped; failure of raw admission cannot impersonate omitted input or mint/consume a merge token. Fresh official post-absorption EV-RUNTIME-F01-ARMS is schemaVersion 2, comparison match, SHA-256 794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66, 404634 bytes / 9439 lines, 801/801 predicates true across 27 arms: retireAfterPost=4, keepActiveAfterPostUntilNextAllowedCall=22, neverMintedAskCancelDoNotMint=1. Controls are five positive and twenty-four negative narrative notes, not extra arms; 801 predicates comprise 774 arm-scoped plus 25 legacy-control and 2 structure predicates. The receipt is controlled rc.4-shaped fixtures through real adapter wire/worker/pinned hooks, not a live GUI or live host tool invocation. Fresh Round-38 post-absorption contract group: 204 passed; runtime group: 101 passed; complete Node 581 passed, zero fail/cancelled/skipped/todo.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


3. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A06 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/tools.js`
  - artifact `adapters/dsh/test/tool_normalization.test.js`
  - receipt `EV-L5-005`

**Summary:**

Canonical Skill normalization maps only an own native args.name of pact-pin-memory or pact-prune-memory to the pinned hook vocabulary PACT:pin-memory or PACT:prune-memory. A client-forged args.skill is removed as untrusted and never wins; unrelated names/types are untouched, and the real pinned writer-oracle controls corroborate the mapping (EV-L5-005).

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

### A07 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/tools.js`
  - artifact `adapters/dsh/test/tool_normalization.test.js`
  - artifact `adapters/dsh/test/apply_patch_oracle.test.js`
  - artifact `adapters/dsh/test/catalog_alias.test.js`
  - receipt `EV-BOUND-F07`

**Summary:**

apply_patch reporting is closed as a truthful single-target tracking fix over the pinned single-path hook contract. Descriptor-only raw admission and a strict installed-only native DTO own-key gate accept input:string plus optional non-addressing sandbox_permissions/justification strings; conflicts, legacy/forged addressing keys or extra own keys fail visibly. A conservative canonical recognizer maps only one unambiguous Add File or Update File target to args.file_path. In enforce mode every limited or malformed installed DTO returns strict deny PATCH_TRACKING_LIMITED with explicit split-into-single-Add/Update guidance before worker/ask and logs one structured warning, with raw native args untouched and zero partial tracked targets. In shadow/off no refusal is fabricated: raw args remain unchanged, zero partial tracking occurs and an honest mode-labelled warning is logged. Fresh EV-BOUND-F07 is match, SHA-256 2dac303c99f7c34b05dfcc6ef0d84853ef33eaecce9529fcfad2522d8b3388c4, 101736 bytes, 25/25 predicates, with positive and negative controls over installed-shaped synthetic DTOs; this evidence does not execute a patch.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

### A08 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/events.js`
  - artifact `adapters/dsh/test/tool_normalization.test.js`
  - artifact `adapters/dsh/test/event_coverage.test.js`
  - receipt `EV-RUNTIME-F01-ARMS`

**Summary:**

Installed-authoritative event projections preserve ralph and workflow as their own raw tool/event identities in their dispatch channel and keep canonical Agent spawn semantics separate. tool.fail maps to typed tool.error {message,is_interrupt}. The structured adapter classification is tri-state: is_interrupt is true when exec.signal.aborted === true, when error.info.name is 'AbortError', or when error.info.code is the installed code 'ABORTED' or 'ABORTED_BEFORE_DISPATCH' (the installed constants are ABORTED and ABORTED_BEFORE_DISPATCH, without a TOOL_ prefix); it is false when exec.signal is explicitly non-null with aborted === false or when error.info is an object with a non-empty string name or code that did not match; otherwise unknown or malformed evidence yields is_interrupt: null in the structured event. The Python legacy frame preserves a boolean is_interrupt and fails closed to true for a missing or non-boolean (including structured null) value, so an unknown failure does not retire a possibly-interrupted merge token. The canonical raw error contract remains untouched. Fresh official post-absorption EV-RUNTIME-F01-ARMS (SHA-256 794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66) is schemaVersion 2 match with all 27 arms, 801/801 predicates true, bound to frozen fingerprint a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b over 670 files at tracked HEAD f72a58898b6908eefdf7f7346b34060e946cab91. Fresh Round-38 contract: 204 passed; runtime: 101 passed; complete Node 581 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


3. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A09 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/tool-catalog.json`
  - artifact `python/src/pact_harness/conformance/catalog.py`
  - artifact `adapters/dsh/test/catalog_alias.test.js`
  - artifact `python/tests/test_tool_catalog.py`
  - receipt `EV-L5-003`

**Summary:**

The tool catalog explicitly declares runtime-validated aliases (apply_patch, pwsh, str_replace_editor) and records ralph/workflow as own raw names in the tool channel gated native_dispatch rather than pretending they are canonical Agent dispatch. Conformance checks runtime/event/catalog equality, alias admission and the dated observed SDK-binding snapshot. Fresh Round-38 complete Node 581 passed; catalog/evidence pytest: 255 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 103.08s (0:01:43).

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

### A10 — `verified`

**Evidence references:**
  - artifact `python/src/pact_harness/adapters/dsh.py`
  - artifact `python/tests/test_dsh_legacy_frame.py`
  - artifact `python/tests/test_dsh_adapter.py`
  - receipt `EV-RUNTIME-F01-ARMS`

**Summary:**

The Python DSH legacy hook frame flattens a structured error to its message string for pinned hook consumption and carries typed is_interrupt fail-closed when unknown, while the structured event contract remains separately typed. Fresh Round-38 contract group: 204 passed; runtime group: 101 passed.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A11 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/decisions.js`
  - artifact `adapters/dsh/test/turn_stop.test.js`
  - artifact `adapters/dsh/test/pre_advisories.test.js`

**Summary:**

The pure decisions projection evaluates independent per-origin enforce/shadow/off/unattributed turn_stop intent ahead of block policy. Only a validated raw origin gate is authority; rendered hook/gate/reason diagnostics are sanitized and bounded. Enforced origin contributes stop guidance only alongside an existing enforced strict deny; shadow/off never fabricate or enforce, and missing/unattributed origin never suppresses an enforced block. Fresh official post-absorption EV-RUNTIME-D7-CALLS SHA-256 b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5, 194850 bytes / 2565 lines, schemaVersion 2 match, 209/209 predicates true, calls 1-6 in enforce and shadow through real adapter wire/HarnessWorker/Python worker/pinned launcher. Enforce returns next,next,deny,deny,deny,deny: calls1-2 next; calls3-4 strict deny without turn_stop; calls5-6 strict deny plus structured v2 turn_stop and PACT_TURN_STOP_GUIDANCE. Shadow returns next for all six with attributed shadow intent only, never enforcement. Measured log expectations: enforce call1 contains exactly the one-time structured info C2 session-identity export (exported CLAUDE_CODE_SESSION_ID for the lead session) plus an unrelated bootstrap shadow warning; enforce call2 only that bootstrap warning; enforce calls3-4 have no logs; enforce calls5-6 each have one attributed turn_stop_requested warning. Shadow emits warn-level diagnostics only: one bootstrap warning each on calls1-2; one acceptance-stall advisory warning each on calls3-6; and calls5-6 each additionally carry one attributed turn_stop_requested warning alongside that advisory (two warn entries on each of shadow calls5-6). The single info-level session-export entry is allowed only on enforce call1; any info entry on any other call, or missing/duplicate/retitled/wrong-session/wrong-level/extra info on enforce call1, is rejected. Remaining entries must be warn-level structured diagnostics. The receipt asserts validated structured diagnostics/guidance, never host graceful ending. Fresh Round-38 complete Node 581 passed; runtime: 101 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A12 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/index.js`
  - artifact `adapters/dsh/test/pre_advisories.test.js`
  - receipt `EV-L5-008`

**Summary:**

Pre-execute admitted inject directives render once in order through exec.agent.inject; notify remains a bounded operator/developer warning rather than fabricated model injection. Refusal suppresses advisories. Absent/failing sinks produce structured not-delivered diagnostics, deny is never converted to deferContext, and unsupported composite owner+dependency team_task_update is visibly refused without mutation. EV-L5-008 and fresh complete Node 581 passed corroborate this action; runtime receipt is in A11/A14.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

### A13 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/index.js`
  - artifact `adapters/dsh/test/turn_stopping.test.js`
  - receipt `EV-BOUND-F04`
  - receipt `EV-RUNTIME-D7-CALLS`

**Summary:**

F-04 turn-stopping derivation and guarded delivery are adapter-owned. Optional Cordis services are read fail-safe through ctx.get inside try/catch (plain-object ctx.jobs only for tests), never by an unguarded undeclared property read. The jobs list is shape-validated and bounded with a timeout; only active caller-owned jobs map to canonical background_tasks. For the hook-facing projection installed stopping normalizes to running without mutating raw host JobView, and the pinned lead guard may steer at most once per turn; enforce may steer, shadow never steers. Absent, throwing, rejecting, invalid or hanging service logs visible structured JOBS_SERVICE_UNAVAILABLE and never invents an empty success; no session_crons schema is fabricated. Pending turn-stop handlers are disposed/cancelled with their retained turn-steer removed, avoiding stale cleanup or disposal leaks. post-absorption EV-BOUND-F04 SHA-256 0d67bb73e9ee8f339c2f1655c9551bdad8bf983b5d586f705d6cfd083f41391f, 67271 bytes, match, 32/32 predicates, controls include absent service warning/no empty list, rejecting list, invalid shape and hanging timeout through real adapter worker with installed-shaped optional service. Live PACT plugin-context reachability and live LLM steering were not measured; the delivered warning is operator/developer logger.warn only, so the stronger user/model-visible warning criterion F-ARCH-02 remains unmet external scope. Fresh Round-38 complete Node 581 passed; boundaries 20 passed; runtime 101 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```


3. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A14 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/decisions.js`
  - artifact `adapters/dsh/index.js`
  - artifact `adapters/dsh/test/turn_stop.test.js`
  - receipt `EV-RUNTIME-D7-CALLS`
  - receipt `EV-BOUND-F05`

**Summary:**

Enforced-origin turn_stop contributes explicit PACT_TURN_STOP_GUIDANCE only to an existing enforced strict deny; shadow/off/unattributed never produce guidance or host effects. Pre-execute attaches bounded sanitized rendered diagnostics to an enforced deny and logs attributed delivery; shadow emits attributed shadow warnings and does not steer. Turn-stopping origin is independently evaluated. Fresh official post-absorption EV-RUNTIME-D7-CALLS SHA-256 b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5, 194850 bytes, match 209/209 predicates: enforce calls 5-6 include strict deny plus structured v2 turn_stop gate acceptance_stall_launcher and guidance; shadow returns next and never enforces. The raw F trace has zero literal turn_stop_requested occurrences; the raw D trace contains sixteen literal turn_stop_requested occurrences across eight raw log entries, corresponding to four distinct (scenario, call) warning deliveries (enforce calls 5-6 and shadow calls 5-6) and two unique message texts (shadowed false/true). Measured D7 logs allow exactly one info-level entry: the intentional one-time structured C2 session-identity export (CLAUDE_CODE_SESSION_ID) on enforce call1 only, alongside an unrelated bootstrap shadow warning. Enforce call2 logs only that bootstrap warning, enforce calls3-4 emit no logs, and enforce calls5-6 emit one attributed turn_stop_requested warning each. Shadow calls are warn-only: one bootstrap warning each on calls1-2; one acceptance-stall advisory each on calls3-6; and calls5-6 each carry both that advisory and one attributed turn_stop_requested warning (two warn entries each). Any info entry on another call, or missing/duplicate/retitled/wrong-session/wrong-level/extra info on enforce call1, is rejected; all remaining entries must be warn-level/turn as measured. Fresh EV-BOUND-F05 SHA-256 1bd93bdc8312896bab12048e435a7198e5104380847942a49471d67932f0a7ad, 41845 bytes, match 18/18 predicates validates strict host PreToolDecision shape and explicit guidance only. Neither receipt claims an installed-host graceful turn end; EXT-F05 retains that boundary. Fresh Round-38 complete Node 581 passed; runtime 101 passed; boundaries 20 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```


3. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

### A15 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/forge_readiness.js`
  - artifact `adapters/dsh/index.js`
  - artifact `adapters/dsh/test/forge_readiness.test.js`
  - receipt `EV-AF01-ORIGINAL`
  - receipt `EV-AF01-RETRY`

**Summary:**

Forge-readiness recording is awaited with a bounded typed outcome, clears timers of every kind (including an unref'd timer), catches/logs failures and never allows an unhandled readiness rejection or invents a record. Fresh EV-AF01-ORIGINAL retains the frozen probe baseline failure as predecessor evidence; corrected EV-AF01-RETRY records explicit typed forge_absent/not_applicable observation and typed bounded timeout separately. Fresh Round-38 complete Node 581 passed; boundaries 20 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

### A16 — `verified`

**Evidence references:**
  - artifact `python/src/pact_harness/runtime/project_memory.py`
  - artifact `python/src/pact_harness/runtime/warm.py`
  - artifact `adapters/dsh/lib/worker.js`
  - artifact `python/tests/test_project_memory_resolver.py`
  - receipt `EV-L7-005`

**Summary:**

The Python project-memory RPC loads pinned upstream resolve_managed_document and claude_md_drift logic under plugin_root, validates the pinned baseline filename and enforces lexical then canonical strict-descendant confinement with OS symlink-loop detection for state root and baseline. It resolves the exact managed project document (including enclosing checkout or canonical root candidate) and the project baseline path rather than guessing user-global state; cyclic pinned session leaf yields typed pathless ERROR_MISMATCH resolver_mismatch before baselinePath, while generic non-loop RuntimeErrors retain distinct handling. Resolver validation is point-in-time and its returned assertions are revalidated by JS guard. Fresh EV-L7-005 and other L7 evidence; fresh Round-38 P_STATE group included project_memory_resolver tests and observed 138 passed; complete Node 581 passed.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 18.33s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```


2. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

### A17 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/project-memory-guard.js`
  - artifact `adapters/dsh/test/project_memory_guard.test.js`

**Summary:**

The pure project-memory guard confines target/owner discovery, independently derives pinned project-slug and baseline identity instead of trusting RPC claims, and provides exact-byte managed ownership parsing, conservative live/unknown foreign-owner decisions, atomic readback and a manual-only orphan-guard error. Forged claims cannot redirect targets or overwrite docs/artifacts/baselines. Its conservative Markdown ownership rules avoid deleting or attributing unproven user content; cooperative merge preserves foreign managed blocks exactly while retaining latest bytes outside the block. Fresh Round-38 complete Node 581 passed.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

### A18 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/index.js`
  - artifact `adapters/dsh/lib/project-memory-guard.js`
  - artifact `adapters/dsh/test/project_memory_integration.test.js`
  - artifact `python/tests/test_project_memory_resolver.py`
  - receipt `EV-L7-001`

**Summary:**

Lead session.start initialization is guarded before the ownership-mutating upstream hook. If verified resolution, locking or safe-target checks fail, the adapter skips that mutating upstream hook with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE while preserving the original fail-closed code/reason. Under a private per-state-root lock a live or unknown foreign owner's managed block is preserved byte-exact while latest host bytes outside it are retained, atomically written with mode preservation and readback, with coherent project baseline; verified own/reclaimable blocks are handled and restore errors are visible PACT_PROJECT_MEMORY_RESTORE_FAILED. In-flight teammates can transiently observe the upstream pre-guard write before restoration; cooperative PACT startups are serialized, but uncooperative external writers can race merge/write. That visibility race is disclosed inside this closed fix and is not claimed as cross-process atomic exclusion of uncooperative writers. Fresh Round-38 complete Node 581 passed; state group 138 passed including real separate-process project-memory integration controls. EV-L7-001 etc.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 18.33s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

### A19 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/state_paths.js`
  - artifact `adapters/dsh/lib/tasks.js`
  - artifact `adapters/dsh/test/state_confinement.test.js`
  - receipt `EV-L10-002`
  - receipt `EV-L10-003`

**Summary:**

Task state accesses use shared confinement and no-follow owned-regular-file checks: leaf or parent symlinks, dangling/non-regular nodes and escaped derivedBlocks are refused while writes/removals leave outside victim bytes unchanged. Root aliases are permitted only for the root itself, public task-id boundaries are canonicalized and bounded, metadata merge handles hostile names such as __proto__ as data, and task IDs with astral Unicode are truncated safely without splitting encoding. Fresh Round-38 complete Node 581 passed; official EV-L10-002/003 remain supporting evidence.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

### A20 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/team.js`
  - artifact `adapters/dsh/test/team_confinement.test.js`

**Summary:**

Adjacent team-state hardening only, not an established runtime-parity defect: team roster/inbox/removal paths enforce name allowlist [A-Za-z0-9_-]+, MAX_IDENTIFIER_LENGTH=255, INBOX_LEAF_EXTENSION='.json' and MAX_MEMBER_NAME_LENGTH=250; no-follow private checks refuse symlink/traversal and leave victims unchanged; safe temporary writes use private modes and round-trip boundary names. Fresh Round-38 complete Node 581 passed, including team_confinement and state confinement tests.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

### A21 — `verified`

**Evidence references:**
  - artifact `adapters/dsh/lib/worker.js`
  - artifact `python/src/pact_harness/runtime/warm.py`
  - artifact `python/src/pact_harness/runtime/worker_identity.py`
  - artifact `adapters/dsh/test/worker_private_state.test.js`
  - artifact `python/tests/test_worker_private_state.py`
  - artifact `python/tests/test_worker_identity_private.py`
  - receipt `EV-L10-001`

**Summary:**

Private worker state is hardened end to end: adapter-owned socket parents mode 0700, AF_UNIX sockets mode 0600 after bind, identity directories private and identity records written through an exclusive no-follow mode-0600 fd, fsynced and atomically replaced. Strict operator-configured paths are not silently repaired or relocated; bounded adapter-derived paths validate ownership. Typed non-retryable WORKER_SOCKET_PATH_TOO_LONG and HarnessWorker typed startup errors fail before unsafe filesystem changes. Fresh Round-38 complete Node 581 passed including worker_private_state and worker_socket_path; state Python group 138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 remains supporting.

**Recorded commands:**


1. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 18.33s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

### A22 — `verified`

**Evidence references:**
  - artifact `tools/parity_evidence/receipts.py`
  - artifact `tools/parity_evidence/cli.py`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json`

**Summary:**

The versioned evidence schema-v2 generator/auditor emits only into the new remediation namespace, preserves the frozen audit namespace read-only, and corrects FCA-SCHEMA-01/AF-02: explicit supersedes (null or predecessor), factual cwd, full forwarded environment whitelist and literal scope statements. Final official post-absorption evidence measured on disk: manifest SHA-256 f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1, 243645 bytes/7298 lines, generated 2026-12-23T12:05:46Z, inventoryUpdated 2026-12-23T12:06:24Z, schemaVersion 2, namespace docs/review/dsh-parity-remediation-2026-12-17/evidence, 68 owned receipts (63 freshEquivalent + 5 freshL8) plus 7 additive = 75, omittedReceipts []. Canonical receipt inventory digest 87b6246b74f6c7000881f3e74b465110bf41457c512bf1ef9515e03507c7d09c/75. Independent audit SHA-256 aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f, 50461 bytes/1150 lines, generated 2026-12-23T12:06:24Z: pass/audit_pass true, schema_errors 0, errors [], warnings [], warningCount 0, warningsDispositioned true, receiptsAudited 75 = owned68 + additive7, comparison match74/divergence1 with EV-L8-016 raw divergence preserved, manifestErrors []. Archive verification at audit time: 48 content-addressed objects, sumBytes 2386759, errors [], all verified read-only mode 0444, hashMatchesName true, receiptReferenceCount75, errors []. Official evidence on disk is 230 regular files / 17,320,751 bytes and no symlinks. The frozen namespace was not edited. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43); boundaries exited 0: 20 passed, 1 warning in 31.06s.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 103.08s (0:01:43).

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

### A23 — `verified`

**Evidence references:**
  - artifact `tools/parity_evidence/archive.py`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance/ext-evidence.json`
  - receipt `EV-BOUND-EVIDENCE`
  - receipt `EV-L8-015`
  - receipt `EV-L8-016`
  - receipt `EV-L8-017`
  - receipt `EV-L8-018`
  - receipt `EV-L8-019`
  - artifact `python/tests/test_parity_evidence.py`

**Summary:**

Every executed tool script revision is archived content-addressed before execution in mode 0444 by anchored point-in-time POSIX directory-descriptor operations below the intentionally resolved archive-root prefix. New objects use a same-directory exclusive random temporary, O_NOFOLLOW/O_CLOEXEC, full write/fsync, fchmod on the verified descriptor, anchored replace and postchecks; only an unpublished temporary is unlinked on failure. Symlinked, corrupt, hard-linked (st_nlink != 1) or wrongly identified existing objects are refused without replacement. The first generator normalization pass validates the whole sorted scripts set read-only before any chmod: regular file, st_nlink==1, expected device/inode identity and full digest matching the lowercase SHA-256 name; invalid, corrupt or changed entries raise before any chmod. Only after whole-set success does the sequential second pass freshly reopen and revalidate each entry whose initial observed mode is not exactly 0444, including regular/single-link/identity/digest checks. That prevalidation does NOT inspect or require initial mode 0444. Only after those checks does _archive_existing_object call os.fchmod(fd, 0444) on the checked descriptor rather than by pathname; postcheck verifies regularity, expected identity, nonzero single link, exact mode 0444, content digest and anchored pathname identity/regularity/link count/exact mode. Already-0444 entries are skipped untouched without a second-pass reopen or chmod. The active archive-writer contract corrects an earlier overbroad claim that exact mode was checked before fchmod. The exception contract is bounded and non-exhaustive: checked stat/open wrappers translate OSError into cause-chained ValueError (second-pass os.stat or os.open object-changed/symlink/nonregular/unsafe-open and _assert_anchored_object os.stat), preserving the original exception as cause; explicit validation/postcheck mismatches raise ValueError or IOError. Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close may surface raw OSError such as PermissionError. Neither universal raw OSError nor always-wrapped ValueError is claimed; both paths fail closed. Normalization is generator-only and explicitly not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave not-yet-processed entries unmodified by that pass, and the failing entry may already have been chmodded when a later postcheck raises. A same-user rename of the originally opened inode is not prevented. Read-only verify/audit are path-based, may report archive_object_writable or mismatch without chmod/replacement/repair, never invoke the anchored writer, and are not a concurrency-safe boundary. The caller-resolved root prefix is intentionally followed; only macOS Python 3.14.6 was exercised and Windows/concurrency/same-user-rename guarantees are unclaimed. Executable AST after stripping docstrings equals the established Round-34 baseline eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544. post-absorption authoritative archive.py SHA-256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27486 bytes/549 lines; receipts.py SHA-256 637e8ab6603aa4e5e669f2d0eb715c0392e19a1ed3a1d7a0d6c7625dcc0c717f, 213481 bytes/3456 lines; python/tests/test_parity_evidence.py SHA-256 8b73d9c27820dd05f39dff0eb4b53e5fa6a13438bcc125da57410ce0c6b9019a, 314252 bytes/5445 lines. Focused owned regressions include test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped and test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw. Final official archiveVerification at 2026-12-23T12:06:24Z reports archive_verify true, 48 objects all read-only/hashMatchesName, 75 refs, errors []; provenance SHA-256 b09dd2906aaee9e606d3f30d998f85a683c9e36b70d317bc16a822db1b845af0/21968 bytes binds fresh L8 receipts to retained final recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975. EXT-EVIDENCE separately records the unrecoverable historical bytes. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43); boundaries exited 0: 20 passed, 1 warning in 31.06s.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 103.08s (0:01:43).

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

### A24 — `verified`

**Evidence references:**
  - artifact `tools/parity_evidence/probe_fork.py`
  - receipt `EV-AF01-ORIGINAL`
  - receipt `EV-AF01-RETRY`

**Summary:**

The versioned probe fork preserves frozen l1_core.py/scenarios_a.py bytes. On the post-absorption frozen tree the executing driver binds the loaded frozen module interpreter attribute to the driver runtime only; on-disk frozen bytes remain unchanged, and the receipt predicate frozenModuleInterpreterMatchesDriverRuntime records that binding. EV-AF01-ORIGINAL, SHA-256 c71525159e5d607f49c8c37ea5778809565bd55788f9bc19bd1da50cab20189a/21862 bytes/368 lines, comparison match with 10/10 predicates true: the original immutable probe under controlled forge=None reproduces the AttributeError about NoneType.get at scenarios_a.py:313, with activation present and fixture/frozen hashes pinned. EV-AF01-RETRY, SHA-256 473651fd06190b6fb1743b96995b1dbfd57a249a6912f069771be1e2f36cf44a/22310 bytes/411 lines, comparison match 12/12, explicitly supersedes ORIGINAL: the corrected fork emits typed forge_absent/not_applicable with reason forge-service-absent, recordOk=false, and a bounded readiness wait that times out in a typed way without a live forge, unhandled rejection or observed error. Both receipts are retained with lineage. This is controlled explicit-absence evidence only; no live host readiness timing or live model behavior is claimed. Fresh Round-38 boundaries group exited 0: 20 passed, 1 warning in 31.06s.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

### A25 — `verified`

**Evidence references:**
  - artifact `python/tests/test_doctor_github.py`

**Summary:**

F1 hazard test fix: the doctor-GitHub timeout regression now controls the clock/subprocess wait boundary deterministically, distinguishes cold process-start delay from post-auth timeout, and retains the production timeout. It asserts the post-auth timeout returns typed unreachable, not an exception; fast-success and timeout branches both pass. Fresh Round-38 post-absorption state group observed exit0 138 passed, 1 warning in 18.33s, including test_doctor_github.py.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 18.33s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

### A26 — `verified`

**Evidence references:**
  - artifact `python/tests/test_event_coverage.py`

**Summary:**

F2 hazard test fix: test_the_unsupported_warning_reaches_the_doctor now isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and seeds a hostile decoy live activation record, proving measured coverage counts derive only from the test fixture. Fresh Round-38 post-absorption state group observed exit0 138 passed, 1 warning in 18.33s, including test_event_coverage.py.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 18.33s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

### A27 — `verified`

**Evidence references:**
  - artifact `tools/parity_evidence/dispositions.py`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json`

**Summary:**

Final post-absorption official dispositions SHA-256 775a36ef470f836685624b2e5518478f2c2f65ad9d596512b7fc4026af7a3341, 23765 bytes/524 lines, generated 2026-12-23T12:06:28Z, retain all frozen verbatim verdicts (verdictsChanged false, verdict_change/upgrade count 0; frozen counts DIFFERENT_ACTIONABLE 7, EQUIVALENT 88, EBDM 9, UNKNOWN 44) and close four non-defect findings closed_verified_not_a_defect with zero verdict dependency. AF-03: IVR-L6-007 is existing_test_result corroboration only alongside 62 fresh deterministic results; existingTestResultDependencyCount 0 and flaggedDependencies []. AF-04: 64 raw tool rows, 60 EQUIVALENT = 26 canonical-mapped + 34 raw passthrough; 2 unknown raw passthrough and 2 actionable mismatches remain honestly separated. AF-05: eight receipts carrying intentional divergence are inventoried with rationale, not converted into parity. AF-06: four nonzero-exit receipts are expected keyless/negative controls; unexpectedNonzeroExitCount 0 and 59 other receipts exit zero. Fresh Round-38 catalog/evidence group exited 0: 255 passed, 1 warning in 103.08s (0:01:43). No frozen verdict was rewritten or upgraded.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 103.08s (0:01:43).

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

### A28 — `verified`

**Evidence references:**
  - artifact `tools/parity_evidence/boundaries.py`
  - artifact `tools/parity_evidence/host_contract_probe.mjs`
  - receipt `EV-BOUND-F04`
  - receipt `EV-BOUND-F05`
  - receipt `EV-BOUND-F07`
  - receipt `EV-BOUND-D08`
  - receipt `EV-BOUND-EVIDENCE`

**Summary:**

Fresh final post-absorption boundary receipts are accepted official evidence emitted on frozen source baseline HEAD f72a58898b6908eefdf7f7346b34060e946cab91 (vendor c56c722b, pinned PACT v4.9.9) and committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6. Their emission manifest records sourceTreeDirtyAtRun true with statusEntryCount 181 and canonical source fingerprint a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b/670; the receipts and manifest bind that measured state without substituting a clean-tree claim. The five additive controlled boundary receipts EV-BOUND-F04/F05/F07/D08/EVIDENCE were freshly re-emitted on the post-absorption source. Their recorded oracle checks are 26 (F04), 14 (F05), 22 (F07) and 8 (D08), all true, totalling 70; EV-BOUND-EVIDENCE oracle records provenance SHA-256 b09dd2906aaee9e606d3f30d998f85a683c9e36b70d317bc16a822db1b845af0. EV-BOUND-F04 SHA-256 0d67bb73e9ee8f339c2f1655c9551bdad8bf983b5d586f705d6cfd083f41391f, 67271 bytes, schemaVersion 2 comparison match, 32/32 predicates. EV-BOUND-F05 SHA-256 1bd93bdc8312896bab12048e435a7198e5104380847942a49471d67932f0a7ad, 41845 bytes, schemaVersion 2 match, 18/18 predicates. EV-BOUND-F07 SHA-256 2dac303c99f7c34b05dfcc6ef0d84853ef33eaecce9529fcfad2522d8b3388c4, 101736 bytes, schemaVersion 2 match, 25/25 predicates. EV-BOUND-D08 SHA-256 3aa586f841d7d05ed4420e09fdeb950b916211598e3970ec56d0a5577c92557a, 33121 bytes, schemaVersion 2 match, 11/11 predicates. EV-BOUND-EVIDENCE SHA-256 112bb68f17ce2583635a0fbe0058d0429938517e1b28fca52eca04bf65b2ff01, 38212 bytes, schemaVersion 2 match, 10 predicates, retains provenance and archive-verifier controls. Their receipt baselines record installed host 0.3.0-rc.4, installedHost ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314/246219346 bytes, pinned hooks manifest de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57 and the official manifest separately records CLI SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb/699 bytes. Fresh host-contract report bytes are recorded by receipt rawArtifacts with SHA-256 b1d00fddc606220ff771d89dd01e5fc2e173a8e2cf13e4b8a029a48f1249ab05 and are preserved on disk at boundaries/host-contract-report.json (308174 bytes, 2416 lines, timestampUtc 2026-12-23T12:05:56.808Z); the report bytes are evidence only, not an independent oracle or closure authority. Fresh nested runtime audit SHA-256 5235a3ae2ddd5914719d8be7e6908206ca6ec10f6c17b42d96dfa7ff780a366d, 3376 bytes/86 lines, reports pass true, schema_errors 0, errors [], auditedAdditiveCount 2/match 2, archive_verify true with 3 objects and 2 refs, errors []; nested inventory is 10 files / 1,400,363 bytes, digest 87f8caff722aaf4fb5d0e7324d13078902c35d1f80d42efff341ea2c35fc7824, kept outside the outer 75-receipt inventory. EV-RUNTIME-F01-ARMS SHA-256 794519efe43e11696ba073d68098737c13942692e3aaad4fc740905feb4fbf66 comparison match proves 801/801 predicates true across 27 arms against pinned-hook expectations; EV-RUNTIME-D7-CALLS SHA-256 b0b942f86881786bdd064a554a2fe65ba8f8c14aefedab16a752134aeecf38c5 comparison match proves 209/209 predicates true for calls 1-6 on the real bridge, with no host graceful-end claim. These controlled synthetic/adapter-wire fixtures are not a live GUI/LLM/PTY/patch execution or live jobs-service reachability; external limits EXT-F04/F05/F07/D08/EVIDENCE are recorded separately. Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES group exited 0: 20 passed, 1 warning in 31.06s; P_RUNTIME group exited 0: 101 passed, 1 warning in 32.14s.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

### A29 — `verified`

**Evidence references:**
  - artifact `docs/conformance/claim-matrix.json`
  - artifact `docs/conformance/gate-matrix.json`
  - artifact `docs/conformance/witness-bindings.json`
  - artifact `docs/platforms/dsh.md`
  - artifact `docs/platforms/unsupported.md`
  - artifact `python/tests/test_claim_matrix.py`
  - artifact `python/tests/test_gate_matrix.py`
  - artifact `python/tests/test_docs_unsupported.py`
  - receipt `EV-RUNTIME-D7-CALLS`

**Summary:**

Tracked governance docs, matrices, witness bindings and their guides/tests remain synchronized to bounded truth on the post-absorption source. The current delivery absorbs upstream PACT v4.9.9 (vendor c56c722b) with README, roadmap, latency, CHANGELOG and docs/architecture/absorb-upstream-v4.9.9.md reconciled to that pin; no production behavior is upgraded by documentation. D1 claim-matrix event.tool.fail records typed tool.error {message,is_interrupt}; D2 merge_guard_pre actual enforced/proven eligible:true is justified only by the newest official post-absorption EV-RUNTIME-F01-ARMS schemaVersion 2 match 801/801 predicates over all 27 arms on exact canonical fingerprint a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b/670 and frozen source baseline HEAD f72a58898b6908eefdf7f7346b34060e946cab91; older evidence confers no eligibility and other gates keep recorded modes/eligibility. D3 wait_filler_gate scopes deterministic core parity and records real P1/P4-P6 blockers with shadow/ineligible; D4 worktree_guard separates conditional deterministic hook parity from UNKNOWN installed-host activation reachability; D5 dispatch_gate raw fields versus resolver-derived session team is corrected; D6 composite owner+addBlockedBy is not expressible in normalized DSH team_task_update and raw variety-deny cannot fire from normalized frames; D7 acceptance_stall_launcher is measured by fresh official real-bridge calls 1-6 (209/209 predicates) with pinned v4.9.9 launcher, host graceful end external, gate stays shadow/ineligible; measured logs permit the single structured info C2 session-identity export only on enforce call1 and require warn-level/turn expectations with no info entry on every other call; D8 validate_handoff lack of DSH SubagentStop is declared product-scope unsupported with discarded-input disclosure while its bounded shadow/ineligible verdict stays. D1-D8 remain closed_fixed with zero frozen verdict upgrades. Truth reconciliation records bounded archive-writer-contract limits: prevalidation before fchmod does not inspect initial mode 0444; only post-fchmod verification checks exact 0444; normalization exceptions mix cause-chained ValueError and raw OSError from direct descriptor operations, both fail closed, with no universal raw-exception guarantee, whole-set read-only first pass, sequential non-transactional partial progress, no rollback, path-based read-only verifier and no cross-file-transaction/concurrency/same-user-rename guarantee. The current tracked post-absorption supplemental snapshot claims/claim-corrections.json, committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6, is supplementary provenance, not an oracle, evidenceRef authority, eligibility certificate, tracked truth or closure authority: SHA-256 3b22f8ecda39d68e1e613128cdd88110e8e6adfc601b97d23ea62606ad3d5905, 436994 bytes, 901 lines, generated 2026-12-23T12:10:18.000Z, Plan Revision 41, run final-round38-a1bf7105, completeness complete, codeBinding verifiedAgainstCurrentFingerprint true at HEAD f72a58898b6908eefdf7f7346b34060e946cab91 and canonical fingerprint a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b/670, D1-D8 closed_fixed with verdictChanged false. It was rebound by evidence-seal-2 on the frozen source and committed in evidence commit dab9d3710bc630e46354a7decf198d3a8ea3b6b6; the closure author did not edit it; tracked docs/governance/tests are authoritative and this closure binds fresh official post-absorption evidence, not the sidecar. Fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s (test_docs_claims, test_claim_matrix, test_gate_matrix, test_docs_unsupported, test_tier_declarations, test_docs_evidence_ledger).

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 34.12s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```

### A30 — `verified`

**Evidence references:**
  - artifact `README.md`
  - artifact `docs/latency.md`
  - artifact `docs/roadmap.md`
  - artifact `docs/architecture/abi.md`
  - artifact `python/tests/test_docs_claims.py`
  - artifact `python/tests/test_tier_declarations.py`

**Summary:**

Authoritative tracked documentation was reconciled to bounded measured truth and then refreshed for the post-absorption source; no documentation claim is upgraded into a runtime capability or frozen verdict change. T-01/T-05/T-08 release and release-evidence wording: v0.11.1 is the current released package with GitHub release artifacts and PyPI verified; the npm publish job succeeded but registry propagation was recorded as awaiting confirmation at close-out and is not claimed independently verified. Absorbed pinned PACT v4.9.9 (vendor c56c722b) is unreleased and not claimed verified as a release; v0.11.1 release evidence was verified on upstream PACT v4.9.4 and is never cited as v4.9.9 release parity. CHANGELOG history and RELEASED_PIN_VERSIONS remain accurately scoped. T-02 latency figures are labeled prominently historical PACT v4.8.36 measurements on 2026-12-03 when five PreToolUse hooks existed (six since v4.9.4 acceptance_stall_launcher); README and docs/latency.md state they have not been re-measured on PACT v4.9.9 and are not current PACT v4.9.9 or DSH 0.3.0-rc.4 latency. No new latency number is invented. T-03 catalog evidence profile remains a dated observed snapshot dshVersion 0.2.2-rc.5 / profile pact / agentPreset null / captureScope sdk-bindings at 2026-12-02; its veto-capable count is scoped to that capture (2 of 14 historical gate/policy rows), not falsely current 15-row coverage. T-04 raw catalog observations remain UNASSESSED warnings, not parity or release guarantees. T-06 roadmap generic/MCP tier agrees Tier0 implemented / Tier1 planned; no T1 implementation is implied. T-07 count claims are scoped and dated: matrix has 15 rows (13 gates + 2 policies; 14 historical); G-03 enumerates 35 registrations on 13 manifest event names with doctor reporting 34 reachable / 1 declared unsupported; README/roadmap current harness 0.11.1 pinned PACT v4.9.9 records 35 hook registrations on 13 manifest event names across 29 PACT modules; python/tests/test_docs_evidence_ledger.py pins P8_COLLECTED = 1888 freshly collected tests at the current pin (collected count, not passed count; declared skip inventory unchanged); v0.10.0's 36 lifecycle checks / 0 failures and G-41's 35 lane checks are dated history. Current docs also reconcile PACT v4.9.9 identity pins, vendor source summaries and the test ledger without inventing release, registry, latency or full-suite results. Evidence: fresh Round-38 post-absorption frozen-source hermetic P_DOCS six-module group exited 0: 155 passed, 1 warning in 34.12s (test_docs_claims, test_claim_matrix, test_gate_matrix, test_docs_unsupported, test_tier_declarations, test_docs_evidence_ledger). These logged measurements are the hermetic Round-38 evidence-owner runs only and are not attributed to the closure author, whose post-refresh local P_DOCS validation is disclosed separately; no single-command full Python suite, GitHub CI, release, npm verification or merge is claimed.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 34.12s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```

### A31 — `verified`

**Evidence references:**
  - artifact `tools/parity_evidence/verify_closure.py`
  - artifact `python/tests/test_parity_evidence.py`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json`
  - artifact `docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json`
  - receipt `EV-RUNTIME-F01-ARMS`
  - receipt `EV-RUNTIME-D7-CALLS`

**Summary:**

LEAD-REVIEWED FINAL CLOSURE STATEMENT — authored by closure-seal-2 under team-lead task-41 and reviewed and accepted by the team-lead on 2026-12-23T12:36:55Z. Fresh Round-38 closure evidence audit completed by closure-seal-2 under lead task-41 on frozen source baseline HEAD f72a58898b6908eefdf7f7346b34060e946cab91 and committed evidence in dab9d3710bc630e46354a7decf198d3a8ea3b6b6 (vendor c56c722b, pinned PACT v4.9.9). The exact read-only CLI `python3 -m tools.parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json --out /tmp/closure-seal2-final-verify.json` (dispatching to tools/parity_evidence/verify_closure.py) exited 0 with report_schema_pass true (the requested reportSchemaPass check) and zero errors against evidence audit aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f (50461 bytes, 1150 lines). That fresh audit binds generated evidence manifest f66703a9056fda1083cc254102d7e2223ccfde71e9c17a55cd240c018e645eb1 (243645 bytes, 7298 lines), schema-validates all 230 files totalling 17320751 bytes, completes archive verification (48 objects, 75 references, errors []), and reports comparison match on 74 receipts with the single recorded expected divergence. Older audit and source-fingerprint values are superseded historical measurements, not active bindings or current proof. Authoritative review remediation landed in code commits 7489d8b and f72a58898b6908eefdf7f7346b34060e946cab91; evidence emission, tracked supplemental sidecar rebinding, and the evidence commit landed in dab9d3710bc630e46354a7decf198d3a8ea3b6b6. Fresh measured evidence-owner results are Python 873 passed across the six separately executed hermetic groups (204+101+138+255+20+155) plus Node 581 passed, 0 failed/cancelled/skipped/todo; this is not a single full-suite invocation and not GitHub CI. Separately from the evidence-owner logs, closure-seal-2 ran only the six-module P_DOCS group as a post-refresh local validation: exit 0, 155 passed, 1 warning in 33.47s (log /tmp/closure-seal2-docs-tests-final.log); it did not rerun the other five Python groups or Node. The closure author edited only the two excluded root closure report files and did not commit. Team-lead review and acceptance were completed on 2026-12-23T12:36:55Z: the team-lead inspected the closure diff against the measured fresh evidence, independently reran strict read-only verify-closure on the accepted JSON bytes (exit 0, pass true, report_schema_pass true; 41/41 closure rows, 31/31 actions, 0 open items, 0 errors; log /tmp/lead-closure-accept-verify.log), independently reran the six-module P_DOCS group on the accepted bytes (exit 0, 155 passed, 1 warning in 33.73s; log /tmp/lead-closure-accept-docs.log), and committed the two accepted files. The team-lead did not rerun the other five Python groups or Node during acceptance; those remain transcribed evidence-owner observations. No independent external reviewer verdict, GitHub CI result, merge authorization or release authorization is asserted.

**Recorded commands:**


1. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 warning in 1.58s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```


2. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_STATE pytest group exited 0: 138 passed, 1 warning in 18.33s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```


3. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_CATALOG_EVIDENCE pytest group exited 0: 255 passed, 1 warning in 103.08s (0:01:43).

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```


4. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_BOUNDARIES pytest group exited 0: 20 passed, 1 warning in 31.06s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```


5. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_RUNTIME pytest group exited 0: 101 passed, 1 warning in 32.14s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```


6. `cwd`: `.`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic P_DOCS pytest group exited 0: 155 passed, 1 warning in 34.12s.

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```


7. `cwd`: `adapters/dsh`; recorded `exitCode`: `0`; recorded summary: Fresh Round-38 post-absorption frozen-source hermetic tracked Node suite over all 34 files: 581 passed, 0 failed/cancelled/skipped/todo; duration_ms 15795.761209.

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

## 9. Final closure verifier record

Final read-only result file: `/tmp/closure-seal2-final-verify.json` (the output of the exact CLI in §4.3, generated at `2026-12-23T12:34:05Z`, process exit 0). Its `reportSha256` equals the SHA-256 of the final closure JSON bytes `c22e9b4b67ce42c941d06bea916f0be760878591b00cba42cfaf08221484a948`.

```json
{
  "schemaVersion": 1,
  "kind": "dsh-parity-closure-verification",
  "verifiedAtUtc": "2026-12-23T12:34:05Z",
  "readOnly": true,
  "pass": true,
  "ok": true,
  "worktree": "/Users/mj/Sites/pact-harness/.agents/worktrees/absorb-upstream-v4-9-9",
  "evidenceRoot": "/Users/mj/Sites/pact-harness/.agents/worktrees/absorb-upstream-v4-9-9/docs/review/dsh-parity-remediation-2026-12-17/evidence",
  "reportPath": "/Users/mj/Sites/pact-harness/.agents/worktrees/absorb-upstream-v4-9-9/docs/review/dsh-behavioral-parity-remediation-closure.json",
  "frozenRoot": "/private/var/folders/j_/hw1bt3vs0mgdq0q3cwc309t00000gn/T/pact-dsh-parity-frozen-audit-0bw60msv",
  "closure_open_items": 0,
  "closure_rows_total": 41,
  "closure_rows_checked": 41,
  "closure_rows_passed": 41,
  "closure_status_counts": {
    "closed_documented_external_limit": 5,
    "closed_fixed": 32,
    "closed_verified_not_a_defect": 4
  },
  "action_checks": [
    {
      "actionId": "A01",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 4,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A02",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A03",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A04",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A05",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 4,
      "commandCount": 3,
      "errors": []
    },
    {
      "actionId": "A06",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A07",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A08",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 4,
      "commandCount": 3,
      "errors": []
    },
    {
      "actionId": "A09",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A10",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 4,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A11",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A12",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A13",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 4,
      "commandCount": 3,
      "errors": []
    },
    {
      "actionId": "A14",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 3,
      "errors": []
    },
    {
      "actionId": "A15",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A16",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A17",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 2,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A18",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A19",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A20",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 2,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A21",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 7,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A22",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 5,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A23",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 9,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A24",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A25",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 1,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A26",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 1,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A27",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 3,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A28",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 7,
      "commandCount": 2,
      "errors": []
    },
    {
      "actionId": "A29",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 9,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A30",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 6,
      "commandCount": 1,
      "errors": []
    },
    {
      "actionId": "A31",
      "pass": true,
      "status": "verified",
      "evidenceRefCount": 6,
      "commandCount": 7,
      "errors": []
    }
  ],
  "action_checks_passed": true,
  "schema_audit_pass": true,
  "report_schema_pass": true,
  "receipts_final_code_hashes_match": true,
  "receipts_final_host_matches_actual": true,
  "host_binding_pass": true,
  "frozen_mismatches": 0,
  "frozenMismatches": [],
  "frozenChecked": {
    "pinnedArtifacts": [
      {
        "path": "docs/review/dsh-behavioral-parity-2026-12-16.md",
        "expectedBytes": 1007763,
        "expectedSha256": "47197b71130cf7f1ff3e64db7dd66afdbcbf60c6bc028b2566aa7630f400e8d7",
        "actualBytes": 1007763,
        "actualSha256": "47197b71130cf7f1ff3e64db7dd66afdbcbf60c6bc028b2566aa7630f400e8d7",
        "ok": true
      },
      {
        "path": "docs/review/dsh-behavioral-parity-2026-12-16.json",
        "expectedBytes": 2433717,
        "expectedSha256": "9f225323efa7fda8860a8c994d3d8fa3c8c8ae4d97e1bbaddf1977e3434bc878",
        "actualBytes": 2433717,
        "actualSha256": "9f225323efa7fda8860a8c994d3d8fa3c8c8ae4d97e1bbaddf1977e3434bc878",
        "ok": true
      },
      {
        "path": "docs/review/dsh-behavioral-parity-2026-12-16/verification/verification-report.json",
        "expectedBytes": 545575,
        "expectedSha256": "aea0ba1e72ad3dc96113b6ba75c0c0c6a82e91f023516cd40bc223656e9c5a9e",
        "actualBytes": 545575,
        "actualSha256": "aea0ba1e72ad3dc96113b6ba75c0c0c6a82e91f023516cd40bc223656e9c5a9e",
        "ok": true
      }
    ],
    "rawArtifactsDeclared": 282,
    "rawArtifactsVerified": 282,
    "rawBytesDeclared": 3362876,
    "rawBytesVerified": 3362876,
    "receiptFilesDeclared": 63,
    "receiptFilesVerified": 63,
    "byLane": {
      "L1": {
        "receiptIds": [
          "IVR-L1-001",
          "IVR-L1-002",
          "IVR-L1-003",
          "IVR-L1-004",
          "IVR-L1-005",
          "IVR-L1-006",
          "IVR-L1-007",
          "IVR-L1-008",
          "IVR-L1-009",
          "IVR-L1-010",
          "IVR-L1-011",
          "IVR-L1-012"
        ],
        "rawArtifacts": 98,
        "rawBytes": 2037126
      },
      "L10": {
        "receiptIds": [
          "IVR-L10-001",
          "IVR-L10-002",
          "IVR-L10-003",
          "IVR-L10-004",
          "IVR-L10-005",
          "IVR-L10-006",
          "IVR-L10-007",
          "IVR-L10-008",
          "IVR-L10-009",
          "IVR-L10-010"
        ],
        "rawArtifacts": 30,
        "rawBytes": 120234
      },
      "L2": {
        "receiptIds": [
          "IVR-L2-001",
          "IVR-L2-002",
          "IVR-L2-003",
          "IVR-L2-004",
          "IVR-L2-005"
        ],
        "rawArtifacts": 10,
        "rawBytes": 89176
      },
      "L5": {
        "receiptIds": [
          "IVR-L5-001",
          "IVR-L5-002",
          "IVR-L5-003",
          "IVR-L5-004",
          "IVR-L5-005",
          "IVR-L5-006",
          "IVR-L5-007",
          "IVR-L5-008"
        ],
        "rawArtifacts": 17,
        "rawBytes": 546198
      },
      "L6": {
        "receiptIds": [
          "IVR-L6-001",
          "IVR-L6-002",
          "IVR-L6-003",
          "IVR-L6-004",
          "IVR-L6-005",
          "IVR-L6-006",
          "IVR-L6-007"
        ],
        "rawArtifacts": 16,
        "rawBytes": 91697
      },
      "L7": {
        "receiptIds": [
          "IVR-L7-001",
          "IVR-L7-003",
          "IVR-L7-004",
          "IVR-L7-005",
          "IVR-L7-006",
          "IVR-L7-007",
          "IVR-L7-008"
        ],
        "rawArtifacts": 80,
        "rawBytes": 195046
      },
      "L9": {
        "receiptIds": [
          "IVR-L9-001",
          "IVR-L9-002",
          "IVR-L9-003",
          "IVR-L9-004",
          "IVR-L9-005",
          "IVR-L9-006",
          "IVR-L9-007",
          "IVR-L9-008",
          "IVR-L9-009",
          "IVR-L9-010",
          "IVR-L9-011",
          "IVR-L9-012",
          "IVR-L9-013",
          "IVR-L9-014"
        ],
        "rawArtifacts": 31,
        "rawBytes": 283399
      }
    }
  },
  "reportSha256": "c22e9b4b67ce42c941d06bea916f0be760878591b00cba42cfaf08221484a948",
  "evidenceAuditSha256": "aa92f568f30a60303631d10ed18bfe410e2dc632e37ba15a206d3ffa94d5299f",
  "actions_checked": 31,
  "report_schema_errors": [],
  "evidenceAudit": {
    "pass": true,
    "schemaErrors": 0,
    "warningCount": 0,
    "warningsDispositioned": true,
    "receiptsAudited": 75,
    "auditedOwnedCount": 68,
    "auditedAdditiveCount": 7,
    "comparisonResults": {
      "divergence": 1,
      "match": 74
    },
    "savedMatchesFresh": true,
    "archive": {
      "archive_verify": true,
      "objectCount": 48,
      "receiptReferenceCount": 75,
      "errors": 0
    }
  },
  "runtimeWitnesses": {
    "root": "runtime-witnesses",
    "present": true,
    "receiptIds": [
      "EV-RUNTIME-D7-CALLS",
      "EV-RUNTIME-F01-ARMS"
    ],
    "files": {
      "fileCount": 10,
      "totalBytes": 1400363,
      "digest": "87f8caff722aaf4fb5d0e7324d13078902c35d1f80d42efff341ea2c35fc7824"
    },
    "audit": {
      "savedSha256": "5235a3ae2ddd5914719d8be7e6908206ca6ec10f6c17b42d96dfa7ff780a366d",
      "root": "/Users/mj/Sites/pact-harness/.agents/worktrees/absorb-upstream-v4-9-9/docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses",
      "pass": true,
      "matchesFresh": true,
      "receiptsAudited": 2
    },
    "archive": {
      "archive_verify": true,
      "objectCount": 3,
      "receiptReferenceCount": 2,
      "errors": 0
    }
  },
  "hostBinding": {
    "liveHost": {
      "command": "/usr/local/bin/dsh",
      "executable": "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
      "version": "0.3.0-rc.4",
      "cliSha256": "40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb",
      "cliBytes": 699,
      "asarPath": "/Applications/DeepSeek Harness.app/Contents/Resources/app.asar",
      "asarSha256": "900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314",
      "asarBytes": 246219346
    },
    "recordedManifestHost": {
      "command": "/usr/local/bin/dsh",
      "executable": "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
      "version": "0.3.0-rc.4",
      "cliSha256": "40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb",
      "cliBytes": 699,
      "asarPath": "/Applications/DeepSeek Harness.app/Contents/Resources/app.asar",
      "asarSha256": "900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314",
      "asarBytes": 246219346
    },
    "manifestMatchesActualHost": true,
    "receiptsBoundToActualHost": [
      "EV-L1-001",
      "EV-L1-002",
      "EV-L1-003",
      "EV-L1-004",
      "EV-L1-005",
      "EV-L1-006",
      "EV-L1-007",
      "EV-L1-008",
      "EV-L1-009",
      "EV-L1-010",
      "EV-L1-011",
      "EV-L1-012",
      "EV-L10-001",
      "EV-L10-002",
      "EV-L10-003",
      "EV-L10-004",
      "EV-L10-005",
      "EV-L10-006",
      "EV-L10-007",
      "EV-L10-008",
      "EV-L10-009",
      "EV-L10-010",
      "EV-L2-001",
      "EV-L2-002",
      "EV-L2-003",
      "EV-L2-004",
      "EV-L2-005",
      "EV-L5-001",
      "EV-L5-002",
      "EV-L5-003",
      "EV-L5-004",
      "EV-L5-005",
      "EV-L5-006",
      "EV-L5-007",
      "EV-L5-008",
      "EV-L6-001",
      "EV-L6-002",
      "EV-L6-003",
      "EV-L6-004",
      "EV-L6-005",
      "EV-L6-006",
      "EV-L6-007",
      "EV-L7-001",
      "EV-L7-003",
      "EV-L7-004",
      "EV-L7-005",
      "EV-L7-006",
      "EV-L7-007",
      "EV-L7-008",
      "EV-L8-015",
      "EV-L8-016",
      "EV-L8-017",
      "EV-L8-018",
      "EV-L8-019",
      "EV-L9-001",
      "EV-L9-002",
      "EV-L9-003",
      "EV-L9-004",
      "EV-L9-005",
      "EV-L9-006",
      "EV-L9-007",
      "EV-L9-008",
      "EV-L9-009",
      "EV-L9-010",
      "EV-L9-011",
      "EV-L9-012",
      "EV-L9-013",
      "EV-L9-014",
      "EV-RUNTIME-D7-CALLS",
      "EV-RUNTIME-F01-ARMS"
    ],
    "receiptsBoundToActualHostCount": 70,
    "expectedReceiptCount": 70,
    "staleHostReceipts": [],
    "boundaryAdditiveDisclosure": "The seven boundary additive receipts are authored by boundary-proof and do not carry this core baseline.hostArtifact field; the final manifest and all 68 evidence-core receipts plus both runtime-witness receipts must bind the actual installed host measured afresh."
  },
  "finalCode": {
    "worktree": "/Users/mj/Sites/pact-harness/.agents/worktrees/absorb-upstream-v4-9-9",
    "head": "dab9d3710bc630e46354a7decf198d3a8ea3b6b6",
    "baselineHead": "f72a58898b6908eefdf7f7346b34060e946cab91",
    "currentHead": "dab9d3710bc630e46354a7decf198d3a8ea3b6b6",
    "headRelation": "descendant_commit",
    "headAccepted": true,
    "sourceTreeSha256": "a1bf7105b4c53a9d261cc0ef801e1abfbdbb90a6d98919578778e2cd1db91c7b",
    "sourceTreeFileCount": 670,
    "sourceTreeScope": {
      "trackedAndUntrackedNonIgnoredPaths": 671,
      "excludedPrefix": "docs/review/dsh-parity-remediation-2026-12-17/",
      "excludedPaths": [
        "docs/review/dsh-behavioral-parity-remediation-closure.md",
        "docs/review/dsh-behavioral-parity-remediation-closure.json"
      ],
      "algorithm": "sha256 over sorted length-delimited (kind, mode, relativePath, contentSha256) records; regular-file mode canonicalized to Git-style 100755 iff S_IXUSR else 100644; nonregular/absent modes preserved"
    },
    "receiptsBoundToFinalSource": [
      "EV-L1-001",
      "EV-L1-002",
      "EV-L1-003",
      "EV-L1-004",
      "EV-L1-005",
      "EV-L1-006",
      "EV-L1-007",
      "EV-L1-008",
      "EV-L1-009",
      "EV-L1-010",
      "EV-L1-011",
      "EV-L1-012",
      "EV-L10-001",
      "EV-L10-002",
      "EV-L10-003",
      "EV-L10-004",
      "EV-L10-005",
      "EV-L10-006",
      "EV-L10-007",
      "EV-L10-008",
      "EV-L10-009",
      "EV-L10-010",
      "EV-L2-001",
      "EV-L2-002",
      "EV-L2-003",
      "EV-L2-004",
      "EV-L2-005",
      "EV-L5-001",
      "EV-L5-002",
      "EV-L5-003",
      "EV-L5-004",
      "EV-L5-005",
      "EV-L5-006",
      "EV-L5-007",
      "EV-L5-008",
      "EV-L6-001",
      "EV-L6-002",
      "EV-L6-003",
      "EV-L6-004",
      "EV-L6-005",
      "EV-L6-006",
      "EV-L6-007",
      "EV-L7-001",
      "EV-L7-003",
      "EV-L7-004",
      "EV-L7-005",
      "EV-L7-006",
      "EV-L7-007",
      "EV-L7-008",
      "EV-L8-015",
      "EV-L8-016",
      "EV-L8-017",
      "EV-L8-018",
      "EV-L8-019",
      "EV-L9-001",
      "EV-L9-002",
      "EV-L9-003",
      "EV-L9-004",
      "EV-L9-005",
      "EV-L9-006",
      "EV-L9-007",
      "EV-L9-008",
      "EV-L9-009",
      "EV-L9-010",
      "EV-L9-011",
      "EV-L9-012",
      "EV-L9-013",
      "EV-L9-014",
      "EV-RUNTIME-D7-CALLS",
      "EV-RUNTIME-F01-ARMS"
    ],
    "receiptsBoundToFinalSourceCount": 70,
    "additiveReceiptsWithoutSourceFingerprint": [
      "EV-AF01-ORIGINAL",
      "EV-AF01-RETRY",
      "EV-BOUND-D08",
      "EV-BOUND-EVIDENCE",
      "EV-BOUND-F04",
      "EV-BOUND-F05",
      "EV-BOUND-F07"
    ],
    "additiveReceiptsWithoutSourceFingerprintCount": 7,
    "staleReceipts": [],
    "boundaryBindingDisclosure": "The seven additive boundary receipts predate/omit baseline.sourceTreeSha256. They are verified by strict inventory + owned independent audit + archive bindings and their owner's canonical pre/post hash evidence, not by a per-receipt final-source digest. All 68 owned and two runtime receipts must match the fresh final source fingerprint.",
    "manifestBaselineMatchesFinalSource": true
  },
  "errors": []
}
```

## 10. Reproduction commands

Run from the worktree root:

```bash
python3 -m tools.parity_evidence.cli verify-closure \
  --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence \
  --report docs/review/dsh-behavioral-parity-remediation-closure.json \
  --out /tmp/closure-seal2-final-verify.json
```

The verifier is read-only and does not re-run the Python or Node test suites. Fresh evidence-owner logs for the suites were read from `/tmp/u6h-verify/`; `closure-seal-2` additionally ran only the six-module P_DOCS group after the refresh (exit 0, `155 passed, 1 warning in 33.47s`, log `/tmp/closure-seal2-docs-tests-final.log`; clean environment under `/tmp/closure-seal2-final-docs-env`). This file was authored under task-41 and reviewed and accepted by the team-lead on 2026-12-23T12:36:55Z (see the sign-off boundary and A31 summary); merge and release decisions remain with the user.

### Frozen verdict mappings — JSON mirror

| rowId | closureRowId | relatedRowIds |
|---|---|---|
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
