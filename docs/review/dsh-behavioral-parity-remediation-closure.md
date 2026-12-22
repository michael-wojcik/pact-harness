# DSH Behavioral Parity Remediation — Round-36 Closure Report (Lead-Corrected and Re-Signed)

## 1. Review Status — Lead-Signed Bounded Round-36 Closure on Frozen Source

This Round-36 closure report was authored by **remediation-architect** under task #83 following explicit Lead acceptance of the canonical teachback and Lead GO, and delivered as an unsigned author candidate. The Lead accepted task #83, reviewed the report and bindings, and recorded a first bounded sign-off at `2026-12-22T02:51:06Z` on excluded report bytes (JSON SHA-256 `959675a6d302c24483d19f55eeed75cfb66980421bfe14113a6cfb84cac00c38`, Markdown SHA-256 `5ee0ae607bef31a8e7dda4aceecf684b10038678a3e9126b32633d991200a220`). Independent adversarial review of those signed bytes identified **F-RA-01**: the author had inherited from Round 35 a 28-file Node argv in every command record, omitting tracked `test/activation_record_state.test.js`, so the recorded argv could not reproduce the observed three activation tests and 557-pass result. The Lead withdrew that signed revision and corrected only excluded closure records: all 18 Node `argv` records now carry all 29 discovered test files in sorted shell-glob order (including `test/activation_record_state.test.js`), the Markdown argv is aligned, overbroad excluded-path fingerprint wording is corrected, and the uncounted pytest_asyncio startup output is described as one warning event. The closure register/status, official evidence, frozen source and verdict mappings are unchanged. This is the revised signed report; fresh independent certification of these exact revised bytes is required. Earlier signed bytes, reviewer verdicts and test counts on them do not certify this revision. Other earlier-round reports remain historical. An intermediate correction commit (889d886) fixed the JSON command records and attestation but left the Markdown Node invocation lines stale (intermediate Markdown SHA-256 5ee9e10d78177d986dfdd09e3e04980e756b4675a01327896814ac142119a220). Fresh adversarial re-review detected that discrepancy. This final correction updates all 19 Markdown Node invocation lines (the §3.1 bullet plus 18 per-action command lines), fixes excluded-prefix precision wording, and re-signs the Markdown at 2026-12-22T03:07:14Z. The already-correct signed JSON remains byte-identical at SHA-256 fd53447e40b97f13ddeb9c43a96fa35e36b466b0d8dc48fb34255cdb3d1aa7ac.

| Binding | Observed value |
| --- | --- |
| Report identity | kind dsh-parity-remediation-closure-report, schema version 1, generated 2026-12-22T02:36:11Z |
| Excluded revised signed JSON | SHA-256 fd53447e40b97f13ddeb9c43a96fa35e36b466b0d8dc48fb34255cdb3d1aa7ac; 148985 bytes; mode 0600 |
| Bound official evidence audit | SHA-256 b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0 |
| Frozen tracked source | HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b; canonical fingerprint 9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689 over 660 canonical files |
| Closure register | 41 rows; zero open closure items; 32 closed_fixed, 4 closed_verified_not_a_defect, 5 closed_documented_external_limit |
| Action register | 31 actions A01–A31, all verified against official receipts/artifacts and author-observed exit-0 targeted commands |
| Frozen verdict mappings | 15 DIFFERENT_ACTIONABLE rows mapped; zero frozen verdicts upgraded or rewritten |

**Mechanical verification.** The author originally executed the strict read-only verifier on the pre-amendment unsigned candidate at 2026-12-22T02:38:18Z and recorded exit code 0. The Lead first verified the earlier signed revision at verifiedAtUtc 2026-12-22T02:52:05Z; those bytes were withdrawn after F-RA-01 and that earlier verification is historical only. After correcting the excluded report, the Lead re-executed the same strict read-only verifier on the revised JSON; its captured output reports verifiedAtUtc 2026-12-22T03:02:34Z and exit code 0 with ok true, pass true, readOnly true, reportSha256 equal to the revised signed JSON SHA-256 in the table above, report_schema_pass true, schema_audit_pass true, report_schema_errors empty, action_checks_passed true across 31/31 actions, closure_rows_passed 41/41, zero closure open items, frozen_mismatches 0, host_binding_pass true and receipts_final_code_hashes_match/receipts_final_host_matches_actual true, errors empty. The full machine output was captured by the Lead at /tmp/pact-lead-r36-revised-verify.json (17374 bytes, SHA-256 0add92a8919134f379e78bdfdcc530f58a989790f574889a50f260568e41949f). The verifier checks structure, schemas, audit/evidence bindings, hashes and frozen pins; it is not independent reviewer approval or merge authorization. The Markdown is the human-readable narrative derived from the verified JSON and official evidence; the JSON is the machine report.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m tools.parity_evidence.cli verify-closure \
  --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence \
  --report docs/review/dsh-behavioral-parity-remediation-closure.json
```

**Independent certification boundary.** The revised bounded Lead sign-off is recorded in §1.1 below. This revision had not yet received independent certification at signing. Fresh independent read-only certification of these exact revised signed bytes is required; any verdict is returned to and evaluated by the Lead and is not asserted or pre-filled in these signed bytes. Prior-round signoffs, reviewer verdicts and test counts do not certify or apply to this revision.

### 1.1 Lead bounded sign-off

**Revised Lead bounded sign-off and correction record — 2026-12-22T03:07:14Z.** I, `team-lead` (the PACT Lead for session `session-db331ca4`), record this revised bounded Round-36 sign-off on the excluded closure report. The author delivered an unsigned candidate; the Lead checked the official R36 evidence binding to frozen tracked source HEAD `4dd2d62250a36160fa0598209bb6e0d95d72937b` and canonical fingerprint `9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689` over 660 canonical files, reviewed the author report and its carried limits, commissioned fresh read-only technical certification of the unsigned source/evidence bindings, and ran the whole-suite observations recorded in §3.3 on frozen tracked source. The Lead recorded an initial bounded sign-off at `2026-12-22T02:51:06Z`. Independent adversarial review then returned a valid accuracy blocker, F-RA-01: the inherited 28-file Node argv omitted tracked `test/activation_record_state.test.js` in all 18 Node command records and could not produce the observed 557-pass author result, while the actual author log already contained all three activation tests first. The Lead withdrew the earlier signed bytes, corrected the excluded report by restoring the missing tracked file in sorted order in all 18 JSON Node argvs and the Markdown argv, replaced overbroad excluded-path fingerprint wording with the accurate tracked-versus-excluded distinction, and described the raw uncounted pytest_asyncio startup output as one warning event. The Lead verified the corrected argv against all 29 tracked `test/*.test.js` files on frozen tree 4dd2d62 and the author log evidence; no author or Lead test count changed, and the observed exit-0 results stand. No tracked product file, vendor/frozen state or official evidence changed after source freeze. This is a bounded Lead attestation of the closure register subject to the carried limits in §2 and frozen verdict provenance; it is not independent reviewer approval, not a claim of absolute assurance, and not authorization to merge. Fresh independent certification of these exact revised signed bytes is required; no verdict on this revision is asserted or pre-filled here. The tracked documentation candidate-posture limitation remains expressly disclosed. The first correction commit (889d886) corrected the JSON command records but, as fresh adversarial re-review then identified, still left the Markdown Node invocation lines stale. The Lead corrected all 19 Markdown Node invocation lines (the §3.1 bullet and 18 per-action command lines), restored the broader excluded-prefix precision wording in §4, and re-signed this final Markdown. The signed JSON fd53447e40b97f13ddeb9c43a96fa35e36b466b0d8dc48fb34255cdb3d1aa7ac was already correct and is unchanged. All observed test results remain unchanged.

**Lead mechanical verification of these revised signed bytes:** strict read-only verify-closure exit 0 with output verifiedAtUtc 2026-12-22T03:02:34Z; ok true, pass true, readOnly true, reportSha256 fd53447e40b97f13ddeb9c43a96fa35e36b466b0d8dc48fb34255cdb3d1aa7ac matching the revised JSON above, report_schema_pass true, schema_audit_pass true, 31/31 action checks passed, 41/41 closure rows passed, zero closure open items, zero frozen mismatches, empty errors. Subject to the carried limits in §2, this records the revised bounded Lead attestation; it is not independent reviewer approval or authorization to merge.

This revised signed report requires fresh independent certification of its exact revised bytes; no verdict on this revision is asserted or pre-filled at signing.

## 2. Executive Summary

- **Closure register:** 41 rows, zero open closure items. Only the three authorized final statuses appear: **32 `closed_fixed`**, **4 `closed_verified_not_a_defect`**, **5 `closed_documented_external_limit`**. External-limit rows are bounded properties of unchanged installed/pinned interfaces or unrecoverable historical evidence, not deferred remediation.
- **Action register:** A01–A31, all `verified`, each with non-empty receipt/artifact references and exact author-observed commands that exited 0 on the frozen Round-36 tree with isolated environments.
- **Frozen verdict honesty:** all 15 historical `DIFFERENT_ACTIONABLE` rows are mapped below. Frozen `UNKNOWN`, `EQUIVALENT_BY_DIFFERENT_MECHANISM`, `UNSUPPORTED_VERIFIED` and audit questions are not rewritten, promoted or turned into certification. Historical audit statuses are provenance, not remediation register rows.
- **Round-36 official evidence:** manifest SHA-256 `c81ed9ef09be8b7b2dc33bf547d8a70002804028948acac81fe2479d1b8dddc3` (241,612 bytes, 7,238 lines), independent audit SHA-256 `b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0` (48,883 bytes, 1,114 lines), `pass: true`, schema errors 0, warnings 0, 75 receipts audited (68 owned + 7 additive), comparison match 74 / raw divergence 1, archive verification true over 44 read-only mode-0444 objects totalling 2,113,853 bytes with 75 receipt references and no errors.
- **Fresh author observations:** seven hermetic targeted commands exited 0: six Python groups totalling **885 passed** (one third-party anyio warning per group) and the complete discovered Node adapter suite **557 passed**, zero failed/cancelled/skipped/todo. These are targeted author observations, not a whole-Python-suite run and not independent review.
- **Lead whole-suite observations on frozen Round-36 tracked source:** complete adapter Node suite over 29 files, **557 passed**, 0 failed/cancelled/skipped/todo, exit 0, payload duration_ms 37670.360541, elapsed wall 37s; full Python discovered suite, **1848 passed, 1 skipped** (not counted as passed), 1 counted third-party anyio warning in 604.27s (0:10:04), pytest exit 0, started 2026-12-22T02:37:56Z and ended 2026-12-22T02:48:01Z. The raw Python log also contains one uncounted third-party pytest_asyncio startup deprecation warning event (printed across source and warnings.warn lines); the auxiliary wrapper field elapsed_ms=-11 is invalid arithmetic timing metadata and is disregarded, not used as a duration. Log hashes and attribution are in §3.3. These are Lead observations on frozen source, distinct from author targeted observations; no historical count is substituted.
- **Installed/pinned environment:** DSH `0.3.0-rc.4`, ASAR SHA-256 `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314` (246,219,346 bytes), CLI SHA-256 `40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb` (699 bytes); pinned PACT 4.9.5 vendor commit prefix `edfea499`, hooks manifest `de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57`; framework `pact_harness 0.11.1`; adapter `@pact-harness/dsh 0.12.0`.

**Carried limits and non-goals — outside the zero-open register.** These are candid qualifications, not additional closure rows and not claims of a stronger result:

- **Tracked-document candidate posture (Round 36).** At frozen tracked HEAD `4dd2d62250a36160fa0598209bb6e0d95d72937b`, tracked documentation prose still self-describes Round-36 as a maintenance candidate / no final official round. The Lead has not authorized tracked documentation, matrix, or test edits after official evidence emission because such tracked edits would change the canonical product fingerprint and invalidate the emitted binding; excluded evidence, closure report, and supplemental sidecar edits do not change that canonical product fingerprint. The fixes described in tracked documents can be substantively correct while that status posture is not yet post-emission truth. This excluded revised signed report is bound to actual final Round-36 official evidence; it does not claim the tracked prose already records final emission or Lead sign-off.
- **PB-2:** the pre-existing Python warm-worker response to SIGTERM remains unfixed and outside this remediation register; no fix claim is made.
- **F-ARCH-02 and F-ARCH-04:** stronger user/model-visible warning goals are not claimed. Delivered warnings are operator/developer logger output or truthful weaker disclosures; logger-only output is not relabelled as the stronger user/model-visible outcome.
- **F-05 / EXT-F05 and D7:** `acceptance_stall_launcher` remains shadow/ineligible. Structured turn-stop intent, strict-deny guidance and diagnostics are never an installed-host graceful forced turn end. No unsupported host field is claimed.
- **EXT-F04:** live PACT plugin-context reachability of optional `ctx.jobs` and live model steering were not observed. Deterministic adapter behavior including a visible unavailable-service diagnostic and bounded optional-service handling is covered; live-host reachability and live steering are not claimed.
- **EXT-F07:** installed host `apply_patch` supports a single file target; the adapter safely handles that form and does not claim multi-target partial tracking.
- **EXT-D08:** the `validate_handoff` boundary is documentation-only. No runtime warning is claimed for discarded host inputs or the absent SubagentStop control channel.
- **Evidence limits:** EV-L8-016 is the sole honest raw divergence (raw exit 1, match 30/32); its raw output is preserved and never normalized, hidden or upgraded. EXT-EVIDENCE retains non-recoverable historical script revisions without upgrading old verdicts. Seven boundary additive receipts omit a per-receipt final-source digest and are disclosed as such; strict inventory/audit/archive and owner canonical hashes bind them.

| Final status | Rows | Meaning |
| --- | --- | --- |
| closed_fixed | 32 | Adapter, tooling, test or documentation defect corrected and verified by cited deterministic tests or official receipts. |
| closed_verified_not_a_defect | 4 | Audit accounting/resolution question established as not a defect, with frozen verdicts and counts retained. |
| closed_documented_external_limit | 5 | Concrete unchanged host/pinned-interface or irrecoverable-evidence boundary proved and disclosed; no unfixed remediation action is concealed behind it. |

## 3. Verification Record

### 3.1 Author hermetic targeted observations

Commands ran from frozen worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-pr64-ci-fix-2026-12-21` under fresh scratch-root isolation (`mktemp -d`, isolated `HOME`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`, `DSH_HOME`, `TMPDIR`, `PYTHONDONTWRITEBYTECODE=1`, worktree-first `PYTHONPATH="$PWD/python/src:$PWD"`; Node from `adapters/dsh`). The author wrote only excluded root closure JSON/MD, did not edit tracked source/tests/vendor/docs/sidecar or official evidence/audit/dispositions/provenance/verifier, and did not commit. After author delivery, the Lead edited only excluded closure records: first status/attestation wording, then the F-RA-01 command-record correction and related wording recorded in §1.1. The Lead records official R36 evidence and this revised signed report in excluded evidence-only commits atop frozen HEAD 4dd2d62; those paths remain excluded from the canonical product fingerprint. Before those commits, working-tree entries under the evidence namespace and root closure paths reflected official R36 emitted artifacts and the working deliverable; after the evidence-only commits those paths are committed on child commits while frozen HEAD remains 4dd2d62. The verifier independently proved manifest baseline and receipt bindings to the frozen canonical product source.

| Alias | Working directory | Fresh observed result (exit 0) |
| --- | --- | --- |
| P_CONTRACT | worktree root | 204 passed, 1 third-party anyio warning in 1.85s |
| P_RUNTIME | worktree root | 69 passed, 1 third-party anyio warning in 73.61s |
| P_STATE | worktree root | 138 passed, 1 third-party anyio warning in 28.07s |
| P_CATALOG_EVIDENCE | worktree root | 251 passed, 1 third-party anyio warning in 124.85s |
| P_BOUNDARIES | worktree root | 19 passed, 1 third-party anyio warning in 66.04s |
| P_DOCS | worktree root | 204 passed, 1 third-party anyio warning in 4.15s |
| NODE | adapters/dsh | tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 19867.635042, shell real 19.90s |

Six Python groups total 885 passed; none reports a skipped, deselected or failed test. Each group reports exactly one counted test warning, a third-party anyio `PytestRemovedIn10Warning`; this is disclosed, not described as zero-warning. Author Node ran all 29 discovered `test/*.test.js` files via clean-environment shell expansion; JSON records the expanded 31-token argv (node, --test, and 29 test paths) actually received by Node. `test/activation_record_state.test.js` is the first test path in that sorted list and is the only tracked file declaring the three `recordActivation…` tests, which appear first in the saved author Node log (lines 1–3). The omitted-entry defect in the withdrawn earlier signed revision is recorded in §1.1. Timings are observed author-run durations under load and are not Lead final measurements.

**Exact recorded command argv** (seven distinct command records across the action register):

- python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py

- python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py

- node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js

- python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py

- python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py

- python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py

- python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py

### 3.2 What the targeted groups cover

- **P_CONTRACT (204):** public directive/contract compatibility, turn_stop v2 contract, decoder/fold/engine and worker capability negotiation, DSH adapter/legacy frame normalization, typed interruption/error projection and strict compatibility controls.
- **P_RUNTIME (69):** fresh parity runtime witness/receipt consistency including official Round-36 F01 arms and D7 calls 1–6, guarded by binding/audit checks.
- **P_STATE (138):** pinned project-memory resolver, private worker state/identity, deterministic GitHub timeout hazard F1 and event-coverage isolation F2.
- **P_CATALOG_EVIDENCE (251):** catalog/runtime raw identities and alias declarations, schema-v2 evidence generation/audit, archive/provenance/disposition safeguards and truth guards.
- **P_BOUNDARIES (19):** installed-host contract report plus controlled boundary receipts and authoring, including corrected AF-01 original/retry lineage.
- **P_DOCS (204):** claims, gate matrix, unsupported declarations, tier declarations and evidence ledger checked against tracked documentation and the renewed excluded R36 sidecar candidate.
- **NODE (557):** complete discovered adapter suite across 29 files: normalization, turn-stop decoding/engine/bridge, turn stopping and advisories, project-memory guard and separate-process integration, state/team/worker confinement, worker sockets/identity, catalog aliases, forge readiness, lifecycle/approval/native ask, tasks and wire/worker.

### 3.3 Lead final whole-suite attribution

**Lead whole-suite attribution.** On frozen tracked source HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b before signing, the Lead observed the complete Node adapter suite over 29 discovered files: tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0, payload duration_ms 37670.360541, exit 0, elapsed wall 37s. Whole physical scratch log `/tmp/pact-lead-r36-final/node.log` is 115092 bytes, 3379 lines, SHA-256 `29674de46ecb639e2674a1852994e5855a4962d677963f20fa59eb890e9a6732`; it records Node v26.13.1, worktree head 4dd2d62250a36160fa0598209bb6e0d95d72937b, file_count 29 and NODE_RC=0. The Lead observed the full Python discovered python/tests suite with Python 3.14.6 and pytest invoked hermetically with -B -m pytest -q -p no:cacheprovider --tb=short python/tests: **1848 passed, 1 skipped** (not counted as passed), 1 counted third-party anyio PytestRemovedIn10Warning, pytest exit 0 in 604.27s (0:10:04), started 2026-12-22T02:37:56Z and ended 2026-12-22T02:48:01Z. Whole physical scratch log `/tmp/pact-lead-r36-final/python.log` is 3413 bytes, 40 lines, SHA-256 `4be0fabb997095b155b449b4343bca9d4ca61f9fa773803c27327da70deb1364`; its raw startup output also prints one uncounted third-party pytest_asyncio deprecation warning event (across the plugin warning and warnings.warn lines), distinct from the one warning pytest counts. The auxiliary wrapper metadata elapsed_ms=-11 is invalid arithmetic timing metadata and is disregarded; the authoritative durations are pytest reported 604.27s and the recorded UTC start/end. These Lead observations were made on frozen tracked source before signing and are distinct from the author targeted groups in §3.1; author group counts are not represented as Lead reruns, and no historical-round count is substituted. Logs are Lead scratch artifacts under /tmp, not repository deliverables.

## 4. Round-36 Evidence Truth Boundary and Measured Integrity

The frozen product basis is tracked HEAD `4dd2d62250a36160fa0598209bb6e0d95d72937b`, canonical fingerprint `9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689` over 660 canonical files. The official evidence namespace `docs/review/dsh-parity-remediation-2026-12-17/evidence/` and both root closure output paths are excluded from that product fingerprint. The manifest records `sourceTreeDirtyAtRun: true`, 154 status entries, and source-tree scope covering tracked plus untracked non-ignored paths while excluding the broader docs/review/dsh-parity-remediation-2026-12-17/ namespace and the two closure paths. The author did not commit during authoring; the Lead records official R36 evidence and this revised signed report in excluded evidence-only commits atop frozen HEAD 4dd2d62. Frozen tracked HEAD 4dd2d62 still contains earlier-round bytes at the closure paths; the revised signed report and evidence are not part of the canonical product source. Strict verification freshly checks canonical product baseline and final receipt bindings, not tracked closure prose.

| Official artifact (under the evidence namespace unless noted) | SHA-256 | Size / lines | Measured state |
| --- | --- | --- | --- |
| manifest.json | c81ed9ef09be8b7b2dc33bf547d8a70002804028948acac81fe2479d1b8dddc3 | 241,612 bytes / 7,238 lines | schemaVersion 2; generated 2026-12-21T23:38:01Z; inventoryUpdated 2026-12-21T23:54:20Z; 68 owned (63 freshEquivalent + 5 freshL8) + 7 additive = 75; omittedReceipts [] |
| audit.json | b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0 | 48,883 bytes / 1,114 lines | generated 2026-12-21T23:54:20Z; pass/audit_pass true; schema_errors 0; warnings 0; warningsDispositioned true; audited 75; comparison match 74, divergence 1; archive_verify true, 44 objects, 75 references, total 2,113,853 bytes, all mode 0444/readOnly/hashMatchesName true, errors [] |
| dispositions.json | 02f8ea21da8aa52d6db539478f9bf911ed4cb21a09074909db29f63fabeff258 | 23,765 bytes / 524 lines | generated 2026-12-21T23:54:20Z; four audit questions closed_verified_not_a_defect; allClosed true; verdict changes 0; existingTestResult dependency 0 |
| provenance/ext-evidence.json | b1e52bf149dcf834ec9690d5702b242f03fb55d2c132fa14fad0e722574fe83e | 21,968 bytes | historical excluded evidence provenance and archive verification; old missing script revisions not recoverable |
| runtime-witnesses/audit.json | 5b61f3df6f6f310d831bb161ed1b6a1de6c7f218c5d25149fad458e7e649bd99 | 3,370 bytes / 86 lines | generated 2026-12-21T23:44:10Z; pass true; auditedAdditiveCount 2, match 2; archive_verify true with 3 objects and 2 references; nested inventory 10 files, 1,396,746 bytes, digest 8220956895b5172309f1bd8b3c238ebe4d0a6f90636af0a2992b6a38b90ac27e |
| boundaries/host-contract-report.json | 20f496b8b463e478d77539edebd58183b70d21ffc9e65c13df46ab15894e0c27 | 308,132 bytes / 2,416 lines | schemaVersion 1 timestampUtc 2026-12-21T23:48:07.965Z; installed rc.4 ASAR/CLI and pinned source contract facts; read-only observation |
| claims/claim-corrections.json (excluded supplemental candidate, not evidenceRef) | 6a09505288a9c2231083a989b95e9cc36d1004a6f4c4b8a07958b87a879523a5 | 375,991 bytes, mode 0600 | generated 2026-12-22T02:12:58.461Z; Plan Revision 39; run final-round36-9ed4bd86; completeness complete; D1 closed_fixed, verdictChanged false; supplementary candidate only, never oracle, evidenceRef authority, certificate or closure authority |

Author read-only measurement of the official namespace before authoring found 226 regular files / 17,000,173 bytes. The sealed archive contains 44 content-addressed objects (mode 0444); the seven additive receipts have distinct lineage and remain included in the 75 audited references. The frozen original parity audit namespace was never edited by the author.

**Typed fresh runtime witnesses.** `EV-RUNTIME-F01-ARMS` (`7e2248af94fe3a5e6d7e25fe516f211e0ca3ea2954bb697f31b85396f48a60a6`, 404,381 bytes / 9,427 lines) is schemaVersion 2, comparison match, 801/801 predicates true over 27 arms (774 arm-scoped + 25 legacy-control + 2 structure predicates); controls are narrative positive/negative controls, not extra arms. `EV-RUNTIME-D7-CALLS` (`db84d9eefba06e6a5877a4914aace9cb2df4d0a47218256599c45fc9ae9091fe`, 193,620 bytes / 2,554 lines) is schemaVersion 2 match, 209/209 predicates true across calls 1–6 in enforce and shadow through real adapter wire, `HarnessWorker` and pinned hooks. Both bind final source and installed rc.4 host. They are controlled installed-shaped fixtures and real worker/pinned hooks, not a live GUI/model session; shadow/ineligible D7 is not promoted.

**Boundary additive receipts.** EV-BOUND-F04 `5cf624971c0dd5b9cca2977e73a2fc44e6c6cf6354f10681f266e9187962227e` / 63,361 bytes / 1,443 lines / match 32; EV-BOUND-F05 `8de8e429176a9a393abb9f3f8d67c73769fe8d47f69515519b6cafb006ea23dc` / 37,930 bytes / 625 lines / match 18; EV-BOUND-F07 `2a1a036415877c549c7c9e91cc4374ec50003c99776c9822fcc66f567fe16f66` / 97,762 bytes / 1,770 lines / match 25; EV-BOUND-D08 `0e6516bee1faad69394e53087c5d5c878694e02d5c17a30f6f1d2676ea242707` / 29,203 bytes / 672 lines / match 11; EV-BOUND-EVIDENCE `46e7b166a27968d3d79576e9eeea025f857a760785f9595a60e4c2c74b30623c` / 34,455 bytes / 701 lines / match 10. All five additive boundary receipts started 2026-12-21T23:48:07Z and ended 23:48:10Z; each records schemaVersion 2 and comparison match. EV-AF01-ORIGINAL (`c65611167f02f9d59e0897772f19d7fb3509a177fb9fd04bdcd3cff29842bdc4`, 16,962 bytes / 364 lines / match 9) is the immutable predecessor controlled explicit-absence probe that preserves the original AttributeError at frozen probe line 313; it does not claim live host readiness timing. EV-AF01-RETRY (`32f650ae364495f15cae4447699532ca0c15e2a61e213c03250d1536a267f286`, 18,461 bytes / 411 lines / match 12) explicitly supersedes it, returning typed forge_absent / not_applicable, recordOk false, bounded timeout 1000 ms after 19 polls of 0.05 s, elapsed 1001.897 ms, with no unhandled error. Both are controlled explicit-absence observations, not live-host readiness measurements. The original receipt is never erased.

**Disposition accounting.** AF-03 retains `IVR-L6-007` as existing-test-result corroboration only beside 62 fresh deterministic results; dependency count 0. AF-04: 64 raw tool rows, 60 EQUIVALENT = 26 canonical-mapped + 34 raw passthrough; two unknown raw passthrough rows and two actionable mismatches are not erased. AF-05 inventories eight receipts with intentional divergence rationale and does not convert them to parity. AF-06 records four nonzero-exit receipts as expected keyless/negative controls, not infrastructure failure. `EV-L8-016` remains raw exit-1 divergence match 30/32, the single official divergence.

## 5. Product Remediation F-01 through F-10 and Adjacent Hardening

Each heading gives the authorized final status, linked verified actions, and concrete before/fix/acceptance scope. Full machine evidence is in the JSON closure rows and actions.

### F-01 — closed_fixed

Official EV-RUNTIME-F01-ARMS SHA-256 7e2248af94fe3a5e6d7e25fe516f211e0ca3ea2954bb697f31b85396f48a60a6, schemaVersion2, comparison match, 801/801 predicates true across 27 arms (retireAfterPost 4, keepActiveAfterPostUntilNextAllowedCall 22, neverMintedAskCancel 1). Negative controls include non-affirmative terminal states, malformed/custom inputs, background launches, conflicting/unrelated/typed failures and known/unknown interruption. Real pinned merge_guard_pre/post and real Python worker: 4 immediate retirements, 22 retained active tokens with correct later allow/consume, 1 cancel/non-mint arm; legacy pre-fix normalizer discriminator retains token. Controlled rc.4-shaped fixtures only, not live GUI/tool/GitHub merge. Fresh author Round-36 contract204 passed, runtime69 passed, complete Node557 passed. D2 documentation/test alignment included A29.

*Scope:* Before: installed Bash foreground success and structured tool failure did not reach pinned hooks with pinned SDK-compatible flat frames, and merge_guard lifecycle state depended on ambiguous success interpretation. Fix: strict descriptor-only admission, affirmative normalized foreground success, conservative uncertainty, typed tool.error/is_interrupt fail-closed projection and separate raw contract; D2 eligibility is pinned to the newest fully matching official arm matrix.  
*Actions:* A05, A08, A10, A29

### F-02 — closed_fixed

A11/A12/A29 pure and real-wire tests plus fresh complete Node557 pass, including pre_advisories, lifecycle, approval, tool_catalog and turn_stop tests. Official D7 runtime fixture exercises attributed shadow/guidance diagnostics through real adapter wire/HarnessWorker/Python worker/pinned launcher. Inject delivery is advisory model-facing context only; notify is operator/developer warning, not a fabricated UI message or deferContext. All tracked claims/matrix rows aligned; no new host API or unsupported field is injected.

*Scope:* Before: DSH pre-execute could compute inject/notify directives without rendering them to the installed host, while normalized team_task_update could not express the pinned composite owner+dependency update. Fix: pure origin-aware decisions plus host delivery of admitted inject via exec.agent.inject and bounded notify warnings; refusal suppresses advisories; deny remains strict host deny, never deferContext; unsupported composite update is visibly refused without mutation; normalized service failures emit structured diagnostics.  
*Actions:* A11, A12, A29

### F-03 — closed_fixed

Fresh complete Node557 passed including tool_normalization/harvest_root; receipt EV-L5-005 real pinned writer oracle corroborates alias semantics and forged/absent/unrelated controls. Fresh contract204 passed for preserved adapter boundaries. No upstream hook edit.

*Scope:* Before: native skill calls with PACT pin/prune names did not reach pinned hook vocabulary. Fix: map only own native args.name pact-pin-memory/pact-prune-memory to PACT:pin-memory/PACT:prune-memory; strip client-forged args.skill; preserve unrelated names and types.  
*Actions:* A06

### F-04 — closed_fixed

Fresh official EV-BOUND-F04 SHA-256 5cf624971c0dd5b9cca2977e73a2fc44e6c6cf6354f10681f266e9187962227e, 63361 bytes, schemaVersion2 match, 32/32 predicates; real adapter wire plus real pinned worker controls installed-shaped optional service, absence, rejection, malformed list, hanging bounded list and caller filtering. Fresh author complete Node557 passed, boundaries19 passed, runtime69 passed. Evidence is controlled fixture, not live PACT ctx reachability or live LLM steering; delivered warning is operator/developer logger.warn only, stronger user/model-visible warning F-ARCH-02 remains unmet external scope and is not promoted as delivered.

*Scope:* Before: turn-stopping service lookup assumed optional jobs availability and did not fully bound invalid service results; background task projection could misreport stopping/ownership or silently hide absence. Fix: fail-safe ctx.get/try-catch resolution, bounded shape validation, caller-owned active filtering, installed kind/status mapping only for hook projection (stopping→running without mutating raw JobView), one-steer-per-turn guard, disposal cancellation and explicit structured JOBS_SERVICE_UNAVAILABLE on absent/throwing/rejecting/invalid/hanging service.  
*Actions:* A13, A28

### EXT-F04 — closed_documented_external_limit

EV-BOUND-F04 schemaVersion2 match32/32 explicitly records reachability and live LLM steering not observed and the service is injected as installed-shaped ctx.get('jobs') only through controlled real adapter/worker. Installed dsh-jobs contract is cited read-only from rc.4 ASAR. No claim of live steering success or fabricated session_crons; operator/developer warning limitation disclosed under F-04/A13.

*Scope:* External boundary attached to F-04: live installed plugin-context reachability of optional ctx.jobs and actual LLM response to steering were not directly observed. This is scope of the installed-shaped fixture, not an unfixed adapter action; absence/failure handling is fixed and tested in F-04.  
*Actions:* A13, A28

### F-05 — closed_fixed

Official EV-RUNTIME-D7-CALLS SHA-256 db84d9eefba06e6a5877a4914aace9cb2df4d0a47218256599c45fc9ae9091fe, schemaVersion2 match, 209/209 predicates true. Enforce calls1-2 next, calls3-4 strict deny without turn_stop, calls5-6 strict deny + v2 attributed turn_stop continue:false and guidance; shadow all six next with attributed intent shadowed only. Real adapter wire/HarnessWorker/Python worker/pinned launcher in controlled rc.4-shaped fixtures. Fresh author contract204 passed, runtime69 passed, Node557 passed, docs204 passed. EXT-F05 records the installed host's lack of graceful termination sink.

*Scope:* Before: pinned acceptance_stall_launcher emitted top-level continue:false/stopReason intent that v1 directives ignored. Fix: explicit strict envelope v2 with typed turn_stop, decoder recognizes top-level boolean continue=false plus bounded sanitized reason only, additive fold after refusals, capability negotiation fail-closed. Where a strict enforced deny already exists, emit visible PACT_TURN_STOP_GUIDANCE alongside it; never inject unsupported host fields or claim forced graceful end.  
*Actions:* A01, A02, A03, A04, A11, A14, A29

### EXT-F05 — closed_documented_external_limit

EV-BOUND-F05 SHA-256 8de8e429176a9a393abb9f3f8d67c73769fe8d47f69515519b6cafb006ea23dc, schemaVersion2 match, 18/18 predicates; controlled canonical tool.pre through real adapter listener and real pinned worker validates strict deny reason/guidance, v2 attributed intent and structured warning, with negative controls on unsupported fields. D7 receipt independently confirms calls1-6. D7 gate remains shadow/blocked/ineligible, never upgraded to graceful-end enforcement. No live LLM/human obedience claimed.

*Scope:* Installed DSH PreToolDecision supports only allow/deny/cancel/ask; deny materializes a failed canonical result and concludeTurn is only for successful terminal results. The adapter therefore cannot turn a denied pre-execute call into a host-graceful end. Adapter fix is closed under F-05; this host API boundary is closed_documented_external_limit and explicitly warns the model/user through strict deny guidance.  
*Actions:* A14, A28

### F-06 — closed_fixed

Fresh complete Node557 passed including tool_catalog/catalog_alias/event normalization; fresh catalog/evidence group251 passed including test_tool_catalog conformance. EV-L5-003 corroborates raw identity policy. ralph/workflow are catalog-declared raw dispatch channels, not fabricated canonical Agent calls.

*Scope:* Before: ralph/workflow were wrongly treated as canonical Agent subagent dispatch. Fix: preserve them as own raw tool names in their own catalog channel gated native_dispatch, emit matching event identities, keep Agent spawn policy separate, and bind alias/runtime/catalog conformance to a dated observed snapshot.  
*Actions:* A08, A09

### F-07 — closed_fixed

EV-BOUND-F07 SHA-256 2a1a036415877c549c7c9e91cc4374ec50003c99776c9822fcc66f567fe16f66 schemaVersion2 match, 25/25 predicates across single-target positive controls, multi-target/delete/move/rename/copy, conflicting/dual-key/forged path, wrong-type and shadow/off controls. Fresh author complete Node557 passed; boundaries19 passed; catalog/evidence251 passed including alias contract. Controlled DTOs through real wire/worker only; no live patch executed. EXT-F07 documents pinned single-path limitation.

*Scope:* Before: apply_patch could bypass file-tracking because pinned hooks consume one canonical file_path while native apply_patch DTO offers one input string and may address multiple files. Fix: strict installed DTO admission and conservative single unambiguous Add/Update target reporting; refuse in enforce every multi-target, delete/move/copy/conflicting/malformed case before tracking with PATCH_TRACKING_LIMITED + split-file repair guidance and zero partial targets. Shadow/off receive honest mode-labelled warning only and never fake enforcement.  
*Actions:* A07, A09, A28

### EXT-F07 — closed_documented_external_limit

EV-BOUND-F07 schemaVersion2 match25/25 records installed rc.4 apply_patch DTO shape and pinned tracker single-path sources read-only; controlled synthetic DTO execution through adapter wire + real Python worker confirms enforce strict deny guidance vs shadow/off honest pass-through warning. Fresh Node557/boundaries19. External limit is the unchanged pinned tracker contract/host shape, not an unfixed closure item; enforce is default offered policy and shadow mode limitation is disclosed.

*Scope:* Pinned PACT v4.9.5 track_files.py/file_tracker.py accept only one hook-facing file_path per call. Native installed DSH apply_patch is multi-target and this upstream contract does not admit an incremental target set. Closed as documented external boundary: enforce refuses untrackable forms visibly before execution, while shadow/off are honestly warning-only and may execute natively without tracking; no partial path or universal multi-target tracking is claimed.  
*Actions:* A07, A28

### F-08 — closed_fixed

Official final namespace receipts EV-L7-001, EV-L7-003..008 etc (owned68, fresh deterministic probes) exercise pinned upstream resolver and real separate-process integration including foreign block preservation, user-content retention, symlink/cyclic/baseline confinement, forged-claim rejection, orphan lock manual recovery and unavailable fail-safe. Fresh author complete Node557 passed including project_memory_guard/project_memory_integration; state138 passed including project_memory_resolver. Cooperative PACT startups are serialized. Caveat inside closed fix: in-flight observers may transiently see upstream pre-guard write until exact restoration, and uncooperative external writers can race merge/write; no cross-process atomicity against arbitrary non-PACT writers is claimed. Persistent clobber defect is closed_fixed.

*Scope:* Before: a foreign PACT session starting with cwd in a shared checkout could overwrite another session's managed project-memory block in .claude/CLAUDE.md. Fix: pinned resolver/baseline RPC confirms exact managed document and project baseline; pure guard independently validates canonical paths, slug, baseline and managed ownership; private per-state-root lock serializes cooperative PACT lead initialization; live/unknown foreign owner block is preserved byte-exact while latest bytes outside are retained, atomic same-dir mode-preserving write plus readback/baseline coherence. Resolver/lock/safety failure skips ownership-mutating upstream hook with visible guard-unavailable while retaining fail-closed code/reason; restoration errors are explicit.  
*Actions:* A16, A17, A18

### F-09 — closed_fixed

Fresh author complete Node557 passed including state_confinement/state_paths/tasks; official EV-L10-002/003 supporting evidence; negative controls cover leaf/parent/dangling symlinks, non-regular nodes, escaped derivedBlocks and hostile metadata names with outside victim bytes unchanged. Scope is DSH adapter task state under its state root, not OS sandbox against same-user malicious concurrent rename races.

*Scope:* Before: task state operations and derived blocks could follow symlinks or escape confined task roots, enabling outside-path writes/removals. Fix: shared state_paths confinement and no-follow owned-regular-file checks on reads/writes/removals/locks; derived block confinement, root-alias restricted to actual root, canonical bounded ids, safe metadata names and astral-Unicode truncation.  
*Actions:* A19

### F-10 — closed_fixed

Fresh author complete Node557 passed including worker_private_state, worker_socket_path and worker_identity; state138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 supporting evidence. Negative controls cover ambient umask0022/0777, pre-existing permissive operator paths not silently repaired, symlink/FIFO/hardlink victims untouched, path length including UTF-8+NUL and real AF_UNIX bind limit. Cross-user hostile parent tampering is outside ownership scope.

*Scope:* Before: worker socket parents/sockets and identity records were created under ambient umask/default file modes, allowing group/other access. Fix: private mode0700 adapter-owned socket parents, mode0600 AF_UNIX socket after bind, private identity parent and exclusive no-follow mode0600 identity temp fd write/fsync/fchmod then atomic replace/readback; strict configured paths fail typed without repair/relocation, overlong socket paths refused non-retryably before filesystem mutation.  
*Actions:* A21

### L10-ADJ-01 — closed_fixed

Fresh author complete Node557 passed including team_confinement/state_confinement; boundary round-trip names and oversized/astral controls. This is requested defense-in-depth for team state ownership/permissions; no parity verdict is upgraded and no reachability as an exploitable PACT runtime path is claimed.

*Scope:* Adjacent hardening, not an established runtime-parity defect: team roster/inbox/removal state now validates member names via [A-Za-z0-9_-]+, caps identifiers at255 and extension-adjusted member names at250, enforces private/no-follow confinement and temporary-file private modes, rejecting traversal/symlink attacks without touching victims.  
*Actions:* A20

### EXT-D08 — closed_documented_external_limit

EV-BOUND-D08 SHA-256 0e6516bee1faad69394e53087c5d5c878694e02d5c17a30f6f1d2676ea242707/29203 bytes schemaVersion2 match11/11 predicates validates installed rc.4 ASAR absence/observe-only shape and real-worker discarded inputs, with negative controls type mutation/token scan. Fresh boundaries19 passed; docs truth A29 tests204 passed. Docs-only visibility limitation disclosed; no fake Capability enum or runtime diagnostic claimed.

*Scope:* Installed DSH has no Claude-Code SubagentStop hook-control channel exposing transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. Observe-only Cordis subagent/end carries a distinct provider payload; validate_handoff cannot receive these inputs and adapter forwards only provider/stopReason, discarding the rest. Docs visibility only, no runtime warning. Closed as documented external product boundary; reporting defect D8 is separately fixed.  
*Actions:* A28, A29

## 6. Evidence Tooling, Audit Findings and Test Hazards

### FCA-SCHEMA-01 / AF-02 — closed_fixed

Official manifest SHA-256 c81ed9ef09be8b7b2dc33bf547d8a70002804028948acac81fe2479d1b8dddc3/241612 bytes, generated2026-12-21T23:38:01Z inventoryUpdated23:54:20Z, inventory digest c36659139dccd6535e26fd909730dc5868066cabb7758e0201a2a900bccda6c7 count75. Audit SHA-256 b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0/48883 bytes pass=true audit_pass=true schema_errors0 errors[] warnings[] warningCount0 warningsDispositioned=true receiptsAudited75 manifestErrors[]; archive verification44 objects/75 refs/errors[]. Fresh author catalog/evidence group251 passed; boundaries19 passed.

*Scope:* Before: frozen v1 receipts omitted required supersedes fields for four L7 receipts, used incomplete/imprecise environment/scope metadata, and audit pass was false. Fix: new versioned schema-v2 generator/auditor in new remediation namespace with explicit supersedes null/predecessors, factual child cwd, full forwarded whitelist and literal scope statements; archive lineage retained and frozen namespace never rewritten.  
*Actions:* A22

### AF-01 — closed_fixed

EV-AF01-ORIGINAL SHA-256 c65611167f02f9d59e0897772f19d7fb3509a177fb9fd04bdcd3cff29842bdc4/15974 bytes match9 preserves frozen AttributeError predecessor. EV-AF01-RETRY SHA-256 32f650ae364495f15cae4447699532ca0c15e2a61e213c03250d1536a267f286/17473 bytes match12 supersedes original, explicit forge_absent/not_applicable typed timeout1000ms19polls elapsed1000.254ms. Controlled explicit forge=None evidence only, not live host timing. Fresh author complete Node557 passed including forge_readiness; boundaries19 passed including probe regression. This was evidence/probe tooling, not a DSH parity defect.

*Scope:* Before: evidence tooling had two independent defects: adapter forge readiness timer was invoked unawaited and could leak/unhandled-reject; frozen probe record_ok precedence raised AttributeError on controlled explicit forge absence. Fix: A15 awaited bounded typed readiness recording clearing timers/catching failures; A24 corrected versioned fork records explicit absent/timeout observation without changing frozen original bytes.  
*Actions:* A15, A24

### VERIFY-B-L8-PROVENANCE-01 — closed_fixed

Final audit archiveVerification verifiedAt2026-12-21T23:54:20Z: archive_verify true, 44 content-addressed objects all mode0444/readOnly/hashMatchesName true totalling2,113,853 bytes, receiptReferenceCount75, errors[]. Audit object total collection above. Final retained L8 recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975; fresh EV-L8-015..019 bind archived recorder revisions. Provenance file SHA-256 b1e52bf149dcf834ec9690d5702b242f03fb55d2c132fa14fad0e722574fe83e/21968 bytes. R34 archive docstring correction does not change executable behavior. Fresh catalog/evidence251 passed; boundaries19 passed including EV-BOUND-EVIDENCE.

*Scope:* Before: nine receipts referenced earlier record.mjs revisions whose bytes were not archived, so provenance could not be reproduced. Fix: content-addressed execution-script archive stores every newly executed revision before run read-only; receipts bind retained bytes and final recorder. New tooling closed_fixed; unrecoverable external historical bytes are separately EXT-EVIDENCE.  
*Actions:* A23

### EXT-EVIDENCE — closed_documented_external_limit

provenance/ext-evidence.json SHA-256 b1e52bf149dcf834ec9690d5702b242f03fb55d2c132fa14fad0e722574fe83e/21968 bytes, generated2026-12-21T23:38:01Z: frozenCommit98959a6f2682f71ee35c705dddbdfed29d3964b3, frozen_unchanged true, oldReceiptCount9, affectedOldRowCount5 (TASK-01-mirror-write-through,TASK-02-metadata-merge,LIF-01-stop-agent-taskstop,LIF-02-wake-ledger,LIF-03-adoption-reconcile), oldVerdictsUpgraded0, externalEvidenceClosure closed_documented_external_limit. EV-BOUND-EVIDENCE SHA-256 46e7b166a27968d3d79576e9eeea025f857a760785f9595a60e4c2c74b30623c/34455 bytes match10 includes negative controls for nonexistent/fabricated old bytes and retained references not mislabeled as old receipt bytes. This is a transparent proven evidence limit, not an unfixed remediation action.

*Scope:* Nine old frozen L8 receipts referenced declared script hashes absent from the new content-addressed archive. Six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive; three are not retained. Missing bytes cannot be fabricated or retroactively archived; old verdicts are never upgraded. Proven with new tooling and recorded as closed_documented_external_limit.  
*Actions:* A23, A28

### AF-03 — closed_verified_not_a_defect

Round-36 dispositions SHA-256 02f8ea21da8aa52d6db539478f9bf911ed4cb21a09074909db29f63fabeff258/23765 bytes, generated2026-12-21T09:51:05Z: evidenceClassCounts existing_test_result1 fresh_deterministic_probe62, verdict_dependency_count0, flaggedDependencies[], verdictChanged false, closureStatus closed_verified_not_a_defect. Fresh author catalog/evidence group251 passed including audit/dispositions guards. No frozen verdict upgraded.

*Scope:* Audit question whether existing_test_result receipts improperly support accepted parity. Verified not a defect: IVR-L6-007 is corroboration only; 62 fresh deterministic results support its context and zero accepted non-UNKNOWN verdicts depend on existing test evidence.  
*Actions:* A27

### AF-04 — closed_verified_not_a_defect

Round-36 dispositions: rawCatalogRowCount64, equivalentToolRowCount60, canonicalMappedEquivalentCount26, rawPassthroughEquivalentCount34, unknownRawPassthroughCount2, actionableMismatchCount2; closure verified_not_a_defect and verdicts unchanged. Fresh catalog/evidence251 passed including conformance/tool catalog tests.

*Scope:* Catalog counts audited: 60 EQUIVALENT tool rows consist of 26 canonical-mapped and 34 raw-passthrough results; remaining raw categories are honestly separated rather than inflating parity. Verified not a defect in accounting or frozen verdicts.  
*Actions:* A27

### AF-05 — closed_verified_not_a_defect

Round-36 dispositions inventories intentionalDivergenceReceiptCount8 and preserves rationale per receipt; frozen verdicts and raw outputs unchanged. Fresh author catalog/evidence251 passed including dispositions consistency checks.

*Scope:* Audit of intentionally divergent receipts confirmed they are recorded as scope-limited intentional divergences with explicit rationale, not silently normalized or counted as EQUIVALENT. Verified not a defect.  
*Actions:* A27

### AF-06 — closed_verified_not_a_defect

Round-36 dispositions records nonzeroExitCount4, nonzeroReceiptCount4 and expected nonzero disposition; raw expected exit codes preserved without normalization. Fresh author catalog/evidence251 passed.

*Scope:* Audit of nonzero-exit receipts confirmed the four are expected negative/keyless controls (for example doctor missing credentials), not unreported infrastructure failures. Verified not a defect.  
*Actions:* A27

### F1 — closed_fixed

Fresh author Round-36 state group observed exit0 138 passed,1 warning in28.07s including test_doctor_github.py. Positive/negative branches retained; no production timeout weakened.

*Scope:* Before: test_doctor_github test_a_post_auth_timeout_is_unreachable relied on0.2s timeout against cold gh exec around0.28s, so correct product behavior could be flaky. Test now controls clock/subprocess boundary deterministically, keeps production timeout unchanged and separately asserts fast-success plus timeout returns typed unreachable rather than raising.  
*Actions:* A25

### F2 — closed_fixed

Fresh author Round-36 state group observed exit0 138 passed,1 warning in28.07s including test_event_coverage.py. Hostile decoy cannot affect measured T2/registration/warning counts.

*Scope:* Before: test_the_unsupported_warning_reaches_the_doctor patched DSH_HOME but read live PACT activation state under real home, so host state could leak into assertions. Test now isolates all relevant HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR roots and seeds a hostile decoy live record proving isolation.  
*Actions:* A26

## 7. Documentation Truth and Governance Corrections D1–D8 and T-01–T-08

### D1 — closed_fixed

Tracked docs/conformance/claim-matrix.json and witness bindings updated. Renewed excluded supplemental candidate claim-corrections.json SHA-256 6a09505288a9c2231083a989b95e9cc36d1004a6f4c4b8a07958b87a879523a5, 375991 bytes, generated 2026-12-22T02:12:58.461Z, Plan Revision 39, run final-round36-9ed4bd86, completeness complete, records D1 closed_fixed and verdictChanged false. It is a supplementary candidate only, never an oracle, evidenceRef authority, eligibility certificate or closure authority; the author did not edit it. Fresh author hermetic docs-truth group on this candidate exited 0: 204 passed, 1 third-party anyio warning in 4.15s, including test_claim_matrix/test_docs_claims.

*Scope:* Claim drift: event.tool.fail honestLimit said only host isError reached the hook. Corrected claim-matrix to the actual typed frame tool.error={message,is_interrupt}, with bounded message and fail-closed interruption classification. Verdict stays DIFFERENT_ACTIONABLE with runtime-backed documented closure.  
*Actions:* A29

### D2 — closed_fixed

Round-36 EV-RUNTIME-F01-ARMS SHA-256 7e2248af94fe3a5e6d7e25fe516f211e0ca3ea2954bb697f31b85396f48a60a6, schemaVersion2, comparison match, 801/801 predicates true across 27 arms on exact canonical fingerprint 9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689/660 at HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b. gate-matrix and render-tested tables, witness bindings/current supplemental provenance/tests updated. Fresh author docs-truth group exited0: 204 passed, 1 warning in 4.15s. No automatic certification or policy mode changed.

*Scope:* Claim drift/eligibility governance: merge_guard_pre actual enforced/proven mode persists, but promotion eligibility is a static human-maintained declaration justified only by exact current official F01 arm match on frozen source. Matrix/README/tests updated to current Round-36 receipt; old evidence confers no eligibility. Other modes unchanged.  
*Actions:* A29

### D3 — closed_fixed

gate-matrix.json and rendered DSH documentation updated consistently; fresh docs-truth204 passed including test_gate_matrix and docs evidence ledger. Frozen verdict/mode/eligibility not upgraded.

*Scope:* Claim drift: wait_filler_gate description was narrowed to deterministic-core parity actually probed, explicit host/policy/fault/doctor evidence blockers and low-priority rationale; remains shadow/blocked/ineligible rather than implying general parity.  
*Actions:* A29

### D4 — closed_fixed

gate-matrix.json and rendered table/docs updated; fresh docs-truth204 passed. This is closure of a docs overclaim, not a product runtime change or upgrade of frozen UNKNOWN.

*Scope:* Claim drift: worktree_guard separates conditional deterministic hook parity when PACT_WORKTREE_PATH is present from installed-host activation reachability, which remains UNKNOWN; retains shadow/ineligible and UNVERIFIED-1 rather than claiming active host coverage.  
*Actions:* A29

### D5 — closed_fixed

gate-matrix.json, rendered docs and renewed excluded R36 supplemental sidecar candidate aligned; fresh author docs-truth204 passed including tests pinning matrix rendering. No new host fields fabricated.

*Scope:* Claim drift: dispatch_gate raw read list no longer claims team_name exists on agent.spawn.pre; actual pinned gate reads subagent_type/name/prompt and resolves session team/registered names/assigned tasks from scratch context and team config. Documentation/matrix aligned to that payload/resolver split.  
*Actions:* A29

### D6 — closed_fixed

gate-matrix.json/docs and renewed excluded R36 sidecar candidate D6 closed_fixed, docs-truth204 passed; F-02 real-wire Node557 pass. Frozen gate mode/verdict unchanged; no false claim raw hook parity.

*Scope:* Claim drift: handoff_ordering_gate raw composite owner+addBlockedBy is not expressible through normalized DSH team_task_update; raw variety-deny branch cannot fire from normalized frames. Docs now record this honestly; independent F-02 host fix visibly refuses unsupported composite update without mutation and renders inject diagnostics where supported.  
*Actions:* A29

### D7 — closed_fixed

Official Round-36 EV-RUNTIME-D7-CALLS schemaVersion2 match209/209 predicates. Matrix/README/plan/sidecar updated, docs-truth204 passed; boundary receipt F05. No frozen verdict promoted and no claim shadow enforces.

*Scope:* Claim drift: acceptance_stall_launcher witness refreshed from stale Claude-only evidence to fresh deterministic real adapter bridge calls1-6 with pinned v4.9.5 launcher. Documentation records enforce thresholds and v2 attributed intent/guidance, shadow all-next diagnostics only, installed host graceful end external, gate shadow/ineligible.  
*Actions:* A29

### D8 — closed_fixed

docs/platforms/unsupported.md product-scope row, docs/platforms/dsh.md matrix and test_docs_unsupported/test_claim_matrix updated; sidecar D8 closed_fixed. Fresh docs-truth204 passed including exact availability/literal citation guards. EXT-D08 receipt confirms docs-only visibility and discarded inputs; verdict unchanged.

*Scope:* Claim drift/docs accuracy: validate_handoff unsupported DSH inputs/capability declared as explicit product-scope row citing docs, while keeping bounded verdict shadow/ineligible; no DSH SubagentStop control channel exists and observe-only subagent/end forwards no required transcript/final-message/job fields. Runtime warning is not claimed; external boundary in EXT-D08.  
*Actions:* A29

### T-01 — closed_fixed

README/docs roadmap/absorb architecture/CHANGELOG history aligned; fresh author docs-truth204 passed including test_docs_claims/test_docs_evidence_ledger.

*Scope:* README release status corrected: v0.11.1 is current released version with GitHub release artifacts and PyPI verified. Absorbed pinned PACT v4.9.5 is not released and not claimed verified as a release; prior README broad published/M0-M6 wording superseded while historical release evidence remains accurately scoped.  
*Actions:* A30

### T-02 — closed_fixed

README inline historical label and docs/latency.md prominent qualification; fresh docs-truth204 passed including docs claims/ledger checks. No new latency measurement invented.

*Scope:* Latency figures labeled prominently historical PACT v4.8.36 measurements (4.1-4.8s first run, 201-380ms steady, 28-31ms warm, recorded2026-12-03 when five PreToolUse hooks existed; six since v4.9.4 acceptance_stall_launcher). Not presented as current v4.9.5 or DSH0.3.0-rc.4 performance.  
*Actions:* A30

### T-03 — closed_fixed

claim-matrix/profile/catalog-tests aligned to committed observed snapshot without fake restamp; fresh docs-truth204 passed and catalog conformance tests251 passed. Current independent runtime source/fingerprint is separately stated.

*Scope:* Catalog evidence profile preserved as dated observed snapshot dshVersion0.2.2-rc.5/profile pact/agentPreset null/captureScope sdk-bindings at2026-12-02. Veto-capable count scoped to that capture (2 of14 historical gate/policy rows) rather than falsely claiming current15-row coverage; doctor old-version wording visibly dated.  
*Actions:* A30

### T-04 — closed_fixed

docs/platforms/dsh.md and roadmap text reconciled; fresh docs-truth204 passed. No verdict silently upgraded.

*Scope:* UNASSESSED raw catalog observations kept explicitly scoped as warning, not parity or release guarantees; roadmap catalog caveat retained.  
*Actions:* A30

### T-05 — closed_fixed

CHANGELOG/roadmap/absorb-upstream-v4.9.5 docs/harness pin aligned; fresh docs-truth204 passed including truth ledger guards.

*Scope:* Release evidence scope corrected: CHANGELOG v0.11.1 evidence verified on upstream PACT v4.9.4; pinned v4.9.5 absorbed but unreleased, so v0.11.1 is never cited as v4.9.5 release-parity proof. RELEASED_PIN_VERSIONS history remains accurate.  
*Actions:* A30

### T-06 — closed_fixed

docs/roadmap.md amended and tier tests reconciled; fresh docs-truth204 passed including test_tier_declarations.

*Scope:* Roadmap generic/MCP tier row corrected to agree with Tier0 implemented / Tier1 planned truth, matching G-17/plan; no T1 implementation implied.  
*Actions:* A30

### T-07 — closed_fixed

README/roadmap/dsh docs updated with measured/dated labels; CHANGELOG historical entries preserved. Fresh docs-truth204 passed including docs claims/evidence ledger. No new counts invented.

*Scope:* Count claims scoped and dated: current matrix has15 rows (13 gates+2 policies;14 historical); G-03 fresh test enumerates35 registrations with doctor reporting34 reachable/1 declared unsupported on13 manifest event names (earlier34/33 historical); v0.10.0 recorded36 lifecycle checks/0 failures is historical, not fresh v4.9.5 tree count; G-41 historical35 lane checks retained as history.  
*Actions:* A30

### T-08 — closed_fixed

README/CHANGELOG release wording reconciled without upgrading registry state; fresh docs-truth204 passed including test_docs_claims. Fresh authorized registry check is not fabricated.

*Scope:* Release publication wording made exact: v0.11.1 PyPI verified and GitHub release artifacts present; npm publish job succeeded but registry propagation recorded as awaiting confirmation at close-out, not claimed independently verified.  
*Actions:* A30

## 8. Closure Register — All 41 Rows

| Closure ID | Authorized final status | Actions | Scope |
| --- | --- | --- | --- |
| F-01 | `closed_fixed` | A05, A08, A10, A29 | Before: installed Bash foreground success and structured tool failure did not reach pinned hooks with pinned SDK-compatible flat frames, and merge_guard lifecycle state depended on ambiguous success interpretation. Fix: strict descriptor-only admission, affirmative normalized foreground success, conservative uncertainty, typed tool.error/is_interrupt fail-closed projection and separate raw contract; D2 eligibility is pinned to the newest fully matching official arm matrix. |
| F-02 | `closed_fixed` | A11, A12, A29 | Before: DSH pre-execute could compute inject/notify directives without rendering them to the installed host, while normalized team_task_update could not express the pinned composite owner+dependency update. Fix: pure origin-aware decisions plus host delivery of admitted inject via exec.agent.inject and bounded notify warnings; refusal suppresses advisories; deny remains strict host deny, never deferContext; unsupported composite update is visibly refused without mutation; normalized service failures emit structured diagnostics. |
| F-03 | `closed_fixed` | A06 | Before: native skill calls with PACT pin/prune names did not reach pinned hook vocabulary. Fix: map only own native args.name pact-pin-memory/pact-prune-memory to PACT:pin-memory/PACT:prune-memory; strip client-forged args.skill; preserve unrelated names and types. |
| F-04 | `closed_fixed` | A13, A28 | Before: turn-stopping service lookup assumed optional jobs availability and did not fully bound invalid service results; background task projection could misreport stopping/ownership or silently hide absence. Fix: fail-safe ctx.get/try-catch resolution, bounded shape validation, caller-owned active filtering, installed kind/status mapping only for hook projection (stopping→running without mutating raw JobView), one-steer-per-turn guard, disposal cancellation and explicit structured JOBS_SERVICE_UNAVAILABLE on absent/throwing/rejecting/invalid/hanging service. |
| EXT-F04 | `closed_documented_external_limit` | A13, A28 | External boundary attached to F-04: live installed plugin-context reachability of optional ctx.jobs and actual LLM response to steering were not directly observed. This is scope of the installed-shaped fixture, not an unfixed adapter action; absence/failure handling is fixed and tested in F-04. |
| F-05 | `closed_fixed` | A01, A02, A03, A04, A11, A14, A29 | Before: pinned acceptance_stall_launcher emitted top-level continue:false/stopReason intent that v1 directives ignored. Fix: explicit strict envelope v2 with typed turn_stop, decoder recognizes top-level boolean continue=false plus bounded sanitized reason only, additive fold after refusals, capability negotiation fail-closed. Where a strict enforced deny already exists, emit visible PACT_TURN_STOP_GUIDANCE alongside it; never inject unsupported host fields or claim forced graceful end. |
| EXT-F05 | `closed_documented_external_limit` | A14, A28 | Installed DSH PreToolDecision supports only allow/deny/cancel/ask; deny materializes a failed canonical result and concludeTurn is only for successful terminal results. The adapter therefore cannot turn a denied pre-execute call into a host-graceful end. Adapter fix is closed under F-05; this host API boundary is closed_documented_external_limit and explicitly warns the model/user through strict deny guidance. |
| F-06 | `closed_fixed` | A08, A09 | Before: ralph/workflow were wrongly treated as canonical Agent subagent dispatch. Fix: preserve them as own raw tool names in their own catalog channel gated native_dispatch, emit matching event identities, keep Agent spawn policy separate, and bind alias/runtime/catalog conformance to a dated observed snapshot. |
| F-07 | `closed_fixed` | A07, A09, A28 | Before: apply_patch could bypass file-tracking because pinned hooks consume one canonical file_path while native apply_patch DTO offers one input string and may address multiple files. Fix: strict installed DTO admission and conservative single unambiguous Add/Update target reporting; refuse in enforce every multi-target, delete/move/copy/conflicting/malformed case before tracking with PATCH_TRACKING_LIMITED + split-file repair guidance and zero partial targets. Shadow/off receive honest mode-labelled warning only and never fake enforcement. |
| EXT-F07 | `closed_documented_external_limit` | A07, A28 | Pinned PACT v4.9.5 track_files.py/file_tracker.py accept only one hook-facing file_path per call. Native installed DSH apply_patch is multi-target and this upstream contract does not admit an incremental target set. Closed as documented external boundary: enforce refuses untrackable forms visibly before execution, while shadow/off are honestly warning-only and may execute natively without tracking; no partial path or universal multi-target tracking is claimed. |
| F-08 | `closed_fixed` | A16, A17, A18 | Before: a foreign PACT session starting with cwd in a shared checkout could overwrite another session's managed project-memory block in .claude/CLAUDE.md. Fix: pinned resolver/baseline RPC confirms exact managed document and project baseline; pure guard independently validates canonical paths, slug, baseline and managed ownership; private per-state-root lock serializes cooperative PACT lead initialization; live/unknown foreign owner block is preserved byte-exact while latest bytes outside are retained, atomic same-dir mode-preserving write plus readback/baseline coherence. Resolver/lock/safety failure skips ownership-mutating upstream hook with visible guard-unavailable while retaining fail-closed code/reason; restoration errors are explicit. |
| F-09 | `closed_fixed` | A19 | Before: task state operations and derived blocks could follow symlinks or escape confined task roots, enabling outside-path writes/removals. Fix: shared state_paths confinement and no-follow owned-regular-file checks on reads/writes/removals/locks; derived block confinement, root-alias restricted to actual root, canonical bounded ids, safe metadata names and astral-Unicode truncation. |
| F-10 | `closed_fixed` | A21 | Before: worker socket parents/sockets and identity records were created under ambient umask/default file modes, allowing group/other access. Fix: private mode0700 adapter-owned socket parents, mode0600 AF_UNIX socket after bind, private identity parent and exclusive no-follow mode0600 identity temp fd write/fsync/fchmod then atomic replace/readback; strict configured paths fail typed without repair/relocation, overlong socket paths refused non-retryably before filesystem mutation. |
| L10-ADJ-01 | `closed_fixed` | A20 | Adjacent hardening, not an established runtime-parity defect: team roster/inbox/removal state now validates member names via [A-Za-z0-9_-]+, caps identifiers at255 and extension-adjusted member names at250, enforces private/no-follow confinement and temporary-file private modes, rejecting traversal/symlink attacks without touching victims. |
| FCA-SCHEMA-01 / AF-02 | `closed_fixed` | A22 | Before: frozen v1 receipts omitted required supersedes fields for four L7 receipts, used incomplete/imprecise environment/scope metadata, and audit pass was false. Fix: new versioned schema-v2 generator/auditor in new remediation namespace with explicit supersedes null/predecessors, factual child cwd, full forwarded whitelist and literal scope statements; archive lineage retained and frozen namespace never rewritten. |
| AF-01 | `closed_fixed` | A15, A24 | Before: evidence tooling had two independent defects: adapter forge readiness timer was invoked unawaited and could leak/unhandled-reject; frozen probe record_ok precedence raised AttributeError on controlled explicit forge absence. Fix: A15 awaited bounded typed readiness recording clearing timers/catching failures; A24 corrected versioned fork records explicit absent/timeout observation without changing frozen original bytes. |
| AF-03 | `closed_verified_not_a_defect` | A27 | Audit question whether existing_test_result receipts improperly support accepted parity. Verified not a defect: IVR-L6-007 is corroboration only; 62 fresh deterministic results support its context and zero accepted non-UNKNOWN verdicts depend on existing test evidence. |
| AF-04 | `closed_verified_not_a_defect` | A27 | Catalog counts audited: 60 EQUIVALENT tool rows consist of 26 canonical-mapped and 34 raw-passthrough results; remaining raw categories are honestly separated rather than inflating parity. Verified not a defect in accounting or frozen verdicts. |
| AF-05 | `closed_verified_not_a_defect` | A27 | Audit of intentionally divergent receipts confirmed they are recorded as scope-limited intentional divergences with explicit rationale, not silently normalized or counted as EQUIVALENT. Verified not a defect. |
| AF-06 | `closed_verified_not_a_defect` | A27 | Audit of nonzero-exit receipts confirmed the four are expected negative/keyless controls (for example doctor missing credentials), not unreported infrastructure failures. Verified not a defect. |
| VERIFY-B-L8-PROVENANCE-01 | `closed_fixed` | A23 | Before: nine receipts referenced earlier record.mjs revisions whose bytes were not archived, so provenance could not be reproduced. Fix: content-addressed execution-script archive stores every newly executed revision before run read-only; receipts bind retained bytes and final recorder. New tooling closed_fixed; unrecoverable external historical bytes are separately EXT-EVIDENCE. |
| EXT-EVIDENCE | `closed_documented_external_limit` | A23, A28 | Nine old frozen L8 receipts referenced declared script hashes absent from the new content-addressed archive. Six historical receipt/reference byte sets survive only as separately preserved frozen historical references outside the archive; three are not retained. Missing bytes cannot be fabricated or retroactively archived; old verdicts are never upgraded. Proven with new tooling and recorded as closed_documented_external_limit. |
| D1 | `closed_fixed` | A29 | Claim drift: event.tool.fail honestLimit said only host isError reached the hook. Corrected claim-matrix to the actual typed frame tool.error={message,is_interrupt}, with bounded message and fail-closed interruption classification. Verdict stays DIFFERENT_ACTIONABLE with runtime-backed documented closure. |
| D2 | `closed_fixed` | A29 | Claim drift/eligibility governance: merge_guard_pre actual enforced/proven mode persists, but promotion eligibility is a static human-maintained declaration justified only by exact current official F01 arm match on frozen source. Matrix/README/tests updated to current Round-36 receipt; old evidence confers no eligibility. Other modes unchanged. |
| D3 | `closed_fixed` | A29 | Claim drift: wait_filler_gate description was narrowed to deterministic-core parity actually probed, explicit host/policy/fault/doctor evidence blockers and low-priority rationale; remains shadow/blocked/ineligible rather than implying general parity. |
| D4 | `closed_fixed` | A29 | Claim drift: worktree_guard separates conditional deterministic hook parity when PACT_WORKTREE_PATH is present from installed-host activation reachability, which remains UNKNOWN; retains shadow/ineligible and UNVERIFIED-1 rather than claiming active host coverage. |
| D5 | `closed_fixed` | A29 | Claim drift: dispatch_gate raw read list no longer claims team_name exists on agent.spawn.pre; actual pinned gate reads subagent_type/name/prompt and resolves session team/registered names/assigned tasks from scratch context and team config. Documentation/matrix aligned to that payload/resolver split. |
| D6 | `closed_fixed` | A29 | Claim drift: handoff_ordering_gate raw composite owner+addBlockedBy is not expressible through normalized DSH team_task_update; raw variety-deny branch cannot fire from normalized frames. Docs now record this honestly; independent F-02 host fix visibly refuses unsupported composite update without mutation and renders inject diagnostics where supported. |
| D7 | `closed_fixed` | A29 | Claim drift: acceptance_stall_launcher witness refreshed from stale Claude-only evidence to fresh deterministic real adapter bridge calls1-6 with pinned v4.9.5 launcher. Documentation records enforce thresholds and v2 attributed intent/guidance, shadow all-next diagnostics only, installed host graceful end external, gate shadow/ineligible. |
| D8 | `closed_fixed` | A29 | Claim drift/docs accuracy: validate_handoff unsupported DSH inputs/capability declared as explicit product-scope row citing docs, while keeping bounded verdict shadow/ineligible; no DSH SubagentStop control channel exists and observe-only subagent/end forwards no required transcript/final-message/job fields. Runtime warning is not claimed; external boundary in EXT-D08. |
| T-01 | `closed_fixed` | A30 | README release status corrected: v0.11.1 is current released version with GitHub release artifacts and PyPI verified. Absorbed pinned PACT v4.9.5 is not released and not claimed verified as a release; prior README broad published/M0-M6 wording superseded while historical release evidence remains accurately scoped. |
| T-02 | `closed_fixed` | A30 | Latency figures labeled prominently historical PACT v4.8.36 measurements (4.1-4.8s first run, 201-380ms steady, 28-31ms warm, recorded2026-12-03 when five PreToolUse hooks existed; six since v4.9.4 acceptance_stall_launcher). Not presented as current v4.9.5 or DSH0.3.0-rc.4 performance. |
| T-03 | `closed_fixed` | A30 | Catalog evidence profile preserved as dated observed snapshot dshVersion0.2.2-rc.5/profile pact/agentPreset null/captureScope sdk-bindings at2026-12-02. Veto-capable count scoped to that capture (2 of14 historical gate/policy rows) rather than falsely claiming current15-row coverage; doctor old-version wording visibly dated. |
| T-04 | `closed_fixed` | A30 | UNASSESSED raw catalog observations kept explicitly scoped as warning, not parity or release guarantees; roadmap catalog caveat retained. |
| T-05 | `closed_fixed` | A30 | Release evidence scope corrected: CHANGELOG v0.11.1 evidence verified on upstream PACT v4.9.4; pinned v4.9.5 absorbed but unreleased, so v0.11.1 is never cited as v4.9.5 release-parity proof. RELEASED_PIN_VERSIONS history remains accurate. |
| T-06 | `closed_fixed` | A30 | Roadmap generic/MCP tier row corrected to agree with Tier0 implemented / Tier1 planned truth, matching G-17/plan; no T1 implementation implied. |
| T-07 | `closed_fixed` | A30 | Count claims scoped and dated: current matrix has15 rows (13 gates+2 policies;14 historical); G-03 fresh test enumerates35 registrations with doctor reporting34 reachable/1 declared unsupported on13 manifest event names (earlier34/33 historical); v0.10.0 recorded36 lifecycle checks/0 failures is historical, not fresh v4.9.5 tree count; G-41 historical35 lane checks retained as history. |
| T-08 | `closed_fixed` | A30 | Release publication wording made exact: v0.11.1 PyPI verified and GitHub release artifacts present; npm publish job succeeded but registry propagation recorded as awaiting confirmation at close-out, not claimed independently verified. |
| F1 | `closed_fixed` | A25 | Before: test_doctor_github test_a_post_auth_timeout_is_unreachable relied on0.2s timeout against cold gh exec around0.28s, so correct product behavior could be flaky. Test now controls clock/subprocess boundary deterministically, keeps production timeout unchanged and separately asserts fast-success plus timeout returns typed unreachable rather than raising. |
| F2 | `closed_fixed` | A26 | Before: test_the_unsupported_warning_reaches_the_doctor patched DSH_HOME but read live PACT activation state under real home, so host state could leak into assertions. Test now isolates all relevant HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR roots and seeds a hostile decoy live record proving isolation. |
| EXT-D08 | `closed_documented_external_limit` | A28, A29 | Installed DSH has no Claude-Code SubagentStop hook-control channel exposing transcript/last_assistant_message/background_tasks/stop_hook_active/hook_event_name. Observe-only Cordis subagent/end carries a distinct provider payload; validate_handoff cannot receive these inputs and adapter forwards only provider/stopReason, discarding the rest. Docs visibility only, no runtime warning. Closed as documented external product boundary; reporting defect D8 is separately fixed. |

All 41 unique rows are accounted for exactly once. Counts: closed_fixed 32, closed_verified_not_a_defect 4, closed_documented_external_limit 5; closure_open_items 0.

### Frozen DIFFERENT_ACTIONABLE verdict mappings — all 15

The frozen original analysis verdicts are preserved. A mapping identifies the remediation closure row addressing the finding, not an upgrade or rewrite of the frozen verdict.

| Frozen row ID | Remediation closure row | Related rows |
| --- | --- | --- |
| EVT-tool.fail | F-01 |  |
| GATE-merge_guard_pre | F-01 | D2 |
| GATE-dispatch_gate | F-02 |  |
| GATE-task_claim_gate | F-02 |  |
| GATE-handoff_ordering_gate | F-02 |  |
| GATE-stop_background_gate | F-04 | EXT-F04 |
| GATE-acceptance_stall_launcher | F-05 | EXT-F05 |
| HOOK-merge_guard_post | F-01 |  |
| HOOK-pin_marker_writer | F-03 |  |
| TOOL-ralph | F-06 |  |
| TOOL-workflow | F-06 |  |
| BYPASS-UNCATALOGED-ALIAS | F-07 | EXT-F07 |
| STATE-PROJECT-MEMORY | F-08 |  |
| NFR-01-state-permissions | F-10 |  |
| NFR-02-path-symlink-boundaries | F-09 |  |

## 9. Action Register — A01 through A31

### A01 — verified

Added the explicit envelope capability/version surface: public contract envelope version 2 is emitted only for typed turn_stop directives; turn_stop requires continue=false and a bounded sanitized stop_reason. Existing version-1 strictness is retained, and directive/envelope capabilities are advertised to the worker client so older consumers cannot silently receive or accept a v2 intent.

*Evidence references:* python/src/pact_harness/contract/directives.py, python/src/pact_harness/contract/codec.py, python/src/pact_harness/contract/__init__.py, python/tests/test_turn_stop_contract.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A02 — verified

The pure hook-output decoder now recognizes only a top-level boolean continue=false with a bounded sanitized stopReason and emits typed turn_stop in addition to any ordinary refusal. stopReason alone, continue=true and non-boolean continue do not stop; AST payload-extraction coverage is extended to the new top-level sites and limits.

*Evidence references:* python/src/pact_harness/runtime/decode.py, python/tests/test_decode.py, python/tests/test_turn_stop_decoder.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

### A03 — verified

The pure engine folds typed turn_stop as additive intent after ordinary refusals, preserving deny ordering and origin attribution without turning it into a new veto-capable decision. It emits strict v2 only when turn_stop is present; ordinary envelopes remain v1.

*Evidence references:* python/src/pact_harness/engine.py, python/tests/test_engine.py, python/tests/test_turn_stop_engine.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A04 — verified

The Python worker advertises supported envelope versions and the turn_stop directive capability. The JS worker negotiates v2, fails closed with explicit typed capability errors for missing or skewed capabilities instead of silently dropping intent, and the adapter package declares version 0.12.0 on this unpublished delivery branch.

*Evidence references:* python/src/pact_harness/runtime/warm.py, adapters/dsh/lib/worker.js, adapters/dsh/package.json, python/tests/test_worker_capability.py, adapters/dsh/test/turn_stop.test.js

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 2 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

### A05 — verified

DSH foreground/result normalization now uses descriptor-only raw admission: only original ordinary plain records with own enumerable string-key data descriptors (and dense ordinary arrays where consumed) are traversed; getters are never invoked and custom prototypes, symbols, non-enumerable fields, proxies and exotics are refused. Affirmative plain foreground success normalizes to flat flat Bash stdout/stderr/interrupted=false while uncertain terminal states remain conservatively wrapped; failure of raw admission cannot impersonate omitted input or mint/consume a merge token. Fresh official Round-36 EV-RUNTIME-F01-ARMS is schemaVersion 2, comparison match, SHA-256 7e2248af94fe3a5e6d7e25fe516f211e0ca3ea2954bb697f31b85396f48a60a6, 404381 bytes / 9427 lines, 801/801 predicates true across 27 arms: retireAfterPost=4, keepActiveAfterPostUntilNextAllowedCall=22, neverMintedAskCancelDoNotMint=1. Controls are five positive and twenty-four negative narrative notes, not extra arms; 801 predicates comprise 774 arm-scoped plus 25 legacy-control and 2 structure predicates. The receipt is controlled rc.4-shaped fixtures through real adapter wire/worker/pinned hooks, not a live GUI or live host tool invocation. Fresh author Round-36 contract group: 204 passed; runtime group: 69 passed; complete Node557 passed, zero fail/cancelled/skipped/todo.

*Evidence references:* adapters/dsh/lib/tools.js, adapters/dsh/test/tool_normalization.test.js, adapters/dsh/test/wire.test.js, receipt:EV-RUNTIME-F01-ARMS

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 3 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A06 — verified

Canonical Skill normalization maps only an own native args.name of pact-pin-memory or pact-prune-memory to the pinned hook vocabulary PACT:pin-memory or PACT:prune-memory. A client-forged args.skill is removed as untrusted and never wins; unrelated names/types are untouched, and the real pinned writer-oracle controls corroborate the mapping (EV-L5-005).

*Evidence references:* adapters/dsh/lib/tools.js, adapters/dsh/test/tool_normalization.test.js, receipt:EV-L5-005

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

### A07 — verified

apply_patch reporting is closed as a truthful single-target tracking fix over the pinned single-path hook contract. Descriptor-only raw admission and a strict installed-only native DTO own-key gate accept input:string plus optional non-addressing sandbox_permissions/justification strings; conflicts, legacy/forged addressing keys or extra own keys fail visibly. A conservative canonical recognizer maps only one unambiguous Add File or Update File target to args.file_path. In enforce mode every limited or malformed installed DTO returns strict deny PATCH_TRACKING_LIMITED with explicit split-into-single-Add/Update guidance before worker/ask and logs one structured warning, with raw native args untouched and zero partial tracked targets. In shadow/off no refusal is fabricated: raw args remain unchanged, zero partial tracking occurs and an honest mode-labelled warning is logged. Fresh EV-BOUND-F07 is match, SHA-256 2a1a036415877c549c7c9e91cc4374ec50003c99776c9822fcc66f567fe16f66, 97762 bytes, 25/25 predicates, with positive and negative controls over installed-shaped synthetic DTOs; this evidence does not execute a patch.

*Evidence references:* adapters/dsh/lib/tools.js, adapters/dsh/test/tool_normalization.test.js, adapters/dsh/test/apply_patch_oracle.test.js, adapters/dsh/test/catalog_alias.test.js, receipt:EV-BOUND-F07

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

### A08 — verified

Installed-authoritative event projections preserve ralph and workflow as their own raw tool/event identities in their dispatch channel and keep canonical Agent spawn semantics separate. tool.fail maps to typed tool.error {message,is_interrupt}: interruption true only for installed host abort signals, structured AbortError or installed TOOL_ABORTED/TOOL_ABORTED_BEFORE_DISPATCH codes; explicit non-abort errors and unknown/malformed values are fail-closed false while the canonical raw error contract remains structured. Fresh official Round-36 EV-RUNTIME-F01-ARMS (SHA-256 7e2248af94fe3a5e6d7e25fe516f211e0ca3ea2954bb697f31b85396f48a60a6) is schemaVersion 2 match with all 27 arms, 801/801 predicates true, bound to frozen fingerprint 9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689 over 660 files at tracked HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b. Fresh author contract: 204 passed; runtime: 69 passed; complete Node557 passed.

*Evidence references:* adapters/dsh/lib/events.js, adapters/dsh/test/tool_normalization.test.js, adapters/dsh/test/event_coverage.test.js, receipt:EV-RUNTIME-F01-ARMS

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 3 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A09 — verified

The tool catalog explicitly declares runtime-validated aliases (apply_patch, pwsh, str_replace_editor) and records ralph/workflow as own raw names in the tool channel gated native_dispatch rather than pretending they are canonical Agent dispatch. Conformance checks runtime/event/catalog equality, alias admission and the dated observed SDK-binding snapshot. Fresh author complete Node557 passed; catalog/evidence pytest: 251 passed.

*Evidence references:* adapters/dsh/lib/tool-catalog.json, python/src/pact_harness/conformance/catalog.py, adapters/dsh/test/catalog_alias.test.js, python/tests/test_tool_catalog.py, receipt:EV-L5-003

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

Author fresh Round-36 final-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 third-party anyio deprecation warning in 124.85s.

### A10 — verified

The Python DSH legacy hook frame flattens a structured error to its message string for pinned hook consumption and carries typed is_interrupt fail-closed when unknown, while the structured event contract remains separately typed. Fresh author contract group: 204 passed; runtime group: 69 passed.

*Evidence references:* python/src/pact_harness/adapters/dsh.py, python/tests/test_dsh_legacy_frame.py, python/tests/test_dsh_adapter.py, receipt:EV-RUNTIME-F01-ARMS

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A11 — verified

The pure decisions projection evaluates independent per-origin enforce/shadow/off/unattributed turn_stop intent ahead of block policy. Only a validated raw origin gate is authority; rendered hook/gate/reason diagnostics are sanitized and bounded. Enforced origin contributes stop guidance only alongside an existing enforced strict deny; shadow/off never fabricate or enforce, and missing/unattributed origin never suppresses an enforced block. Fresh official Round-36 EV-RUNTIME-D7-CALLS SHA-256 db84d9eefba06e6a5877a4914aace9cb2df4d0a47218256599c45fc9ae9091fe, 193620 bytes / 2554 lines, schemaVersion 2 match, 209/209 predicates true, calls 1-6 in enforce and shadow through real adapter wire/HarnessWorker/Python worker/pinned launcher. Enforce: next,next,deny,deny,deny with guidance,deny with guidance; shadow: next for all six with attributed shadows only. The receipt asserts validated structured diagnostics/guidance, never host graceful ending. Fresh author complete Node557 passed; runtime: 69 passed.

*Evidence references:* adapters/dsh/lib/decisions.js, adapters/dsh/test/turn_stop.test.js, adapters/dsh/test/pre_advisories.test.js

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A12 — verified

Pre-execute admitted inject directives render once in order through exec.agent.inject; notify remains a bounded operator/developer warning rather than fabricated model injection. Refusal suppresses advisories. Absent/failing sinks produce structured not-delivered diagnostics, deny is never converted to deferContext, and unsupported composite owner+dependency team_task_update is visibly refused without mutation. EV-L5-008 and fresh complete Node557 passed corroborate this action; runtime receipt is in A11/A14.

*Evidence references:* adapters/dsh/index.js, adapters/dsh/test/pre_advisories.test.js, receipt:EV-L5-008

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

### A13 — verified

F-04 turn-stopping derivation and guarded delivery are adapter-owned. Optional Cordis services are read fail-safe through ctx.get inside try/catch (plain-object ctx.jobs only for tests), never by an unguarded undeclared property read. The jobs list is shape-validated and bounded with a timeout; only active caller-owned jobs map to canonical background_tasks. For the hook-facing projection installed stopping normalizes to running without mutating raw host JobView, and the pinned lead guard may steer at most once per turn; enforce may steer, shadow never steers. Absent, throwing, rejecting, invalid or hanging service logs visible structured JOBS_SERVICE_UNAVAILABLE and never invents an empty success; no session_crons schema is fabricated. Pending turn-stop handlers are disposed/cancelled with their retained turn-steer removed, avoiding stale cleanup or disposal leaks. Round-36 EV-BOUND-F04 SHA-256 5cf624971c0dd5b9cca2977e73a2fc44e6c6cf6354f10681f266e9187962227e, 63361 bytes, match, 32/32 predicates, controls include absent service warning/no empty list, rejecting list, invalid shape and hanging timeout through real adapter worker with installed-shaped optional service. Live PACT plugin-context reachability and live LLM steering were not measured; the delivered warning is operator/developer logger.warn only, so the stronger user/model-visible warning criterion F-ARCH-02 remains unmet external scope. Fresh author complete Node557 passed; boundaries 19 passed; runtime 69 passed.

*Evidence references:* adapters/dsh/index.js, adapters/dsh/test/turn_stopping.test.js, receipt:EV-BOUND-F04, receipt:EV-RUNTIME-D7-CALLS

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

Command 3 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A14 — verified

Enforced-origin turn_stop contributes explicit PACT_TURN_STOP_GUIDANCE only to an existing enforced strict deny; shadow/off/unattributed never produce guidance or host effects. Pre-execute attaches bounded sanitized rendered diagnostics to an enforced deny and logs attributed delivery; shadow emits attributed shadow warnings and does not steer. Turn-stopping origin is independently evaluated. Fresh official Round-36 EV-RUNTIME-D7-CALLS SHA-256 db84d9eefba06e6a5877a4914aace9cb2df4d0a47218256599c45fc9ae9091fe, 193620 bytes, match 209/209 predicates: enforce calls 5-6 include strict deny plus structured v2 turn_stop gate acceptance_stall_launcher and guidance; raw adversarial F has zero emitted turn_stop, raw D has sixteen literal requested records collapsed to four structured attributed records; shadow never enforces. Fresh EV-BOUND-F05 SHA-256 8de8e429176a9a393abb9f3f8d67c73769fe8d47f69515519b6cafb006ea23dc, 37930 bytes, match 18/18 predicates validates strict host PreToolDecision shape and explicit guidance only. Neither receipt claims an installed-host graceful turn end; EXT-F05 retains that boundary. Fresh author complete Node557 passed; runtime 69 passed; boundaries 19 passed.

*Evidence references:* adapters/dsh/lib/decisions.js, adapters/dsh/index.js, adapters/dsh/test/turn_stop.test.js, receipt:EV-RUNTIME-D7-CALLS, receipt:EV-BOUND-F05

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

Command 3 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

### A15 — verified

Forge-readiness recording is awaited with a bounded typed outcome, clears timers of every kind (including an unref'd timer), catches/logs failures and never allows an unhandled readiness rejection or invents a record. Fresh EV-AF01-ORIGINAL retains the frozen probe baseline failure as predecessor evidence; corrected EV-AF01-RETRY records explicit typed forge_absent/not_applicable observation and typed bounded timeout separately. Fresh author complete Node557 passed; boundaries 19 passed.

*Evidence references:* adapters/dsh/lib/forge_readiness.js, adapters/dsh/index.js, adapters/dsh/test/forge_readiness.test.js, receipt:EV-AF01-ORIGINAL, receipt:EV-AF01-RETRY

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

### A16 — verified

The Python project-memory RPC loads pinned upstream resolve_managed_document and claude_md_drift logic under plugin_root, validates the pinned baseline filename and enforces lexical then canonical strict-descendant confinement with OS symlink-loop detection for state root and baseline. It resolves the exact managed project document (including enclosing checkout or canonical root candidate) and the project baseline path rather than guessing user-global state; cyclic pinned session leaf yields typed pathless ERROR_MISMATCH resolver_mismatch before baselinePath, while generic non-loop RuntimeErrors retain distinct handling. Resolver validation is point-in-time and its returned assertions are revalidated by JS guard. Fresh EV-L7-005 and other L7 evidence; author state group included project_memory_resolver tests and observed 138 passed; complete Node557 passed.

*Evidence references:* python/src/pact_harness/runtime/project_memory.py, python/src/pact_harness/runtime/warm.py, adapters/dsh/lib/worker.js, python/tests/test_project_memory_resolver.py, receipt:EV-L7-005

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

Author fresh Round-36 final-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 third-party anyio deprecation warning in 28.07s.

Command 2 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

### A17 — verified

The pure project-memory guard confines target/owner discovery, independently derives pinned project-slug and baseline identity instead of trusting RPC claims, and provides exact-byte managed ownership parsing, conservative live/unknown foreign-owner decisions, atomic readback and a manual-only orphan-guard error. Forged claims cannot redirect targets or overwrite docs/artifacts/baselines. Its conservative Markdown ownership rules avoid deleting or attributing unproven user content; cooperative merge preserves foreign managed blocks exactly while retaining latest bytes outside the block. Fresh author complete Node557 passed.

*Evidence references:* adapters/dsh/lib/project-memory-guard.js, adapters/dsh/test/project_memory_guard.test.js

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

### A18 — verified

Lead session.start initialization is guarded before the ownership-mutating upstream hook. If verified resolution, locking or safe-target checks fail, the adapter skips that mutating upstream hook with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE while preserving the original fail-closed code/reason. Under a private per-state-root lock a live or unknown foreign owner's managed block is preserved byte-exact while latest host bytes outside it are retained, atomically written with mode preservation and readback, with coherent project baseline; verified own/reclaimable blocks are handled and restore errors are visible PACT_PROJECT_MEMORY_RESTORE_FAILED. In-flight teammates can transiently observe the upstream pre-guard write before restoration; cooperative PACT startups are serialized, but uncooperative external writers can race merge/write. That visibility race is disclosed inside this closed fix and is not claimed as cross-process atomic exclusion of uncooperative writers. Fresh author complete Node557 passed; state group 138 passed including real separate-process project-memory integration controls. EV-L7-001 etc.

*Evidence references:* adapters/dsh/index.js, adapters/dsh/lib/project-memory-guard.js, adapters/dsh/test/project_memory_integration.test.js, python/tests/test_project_memory_resolver.py, receipt:EV-L7-001

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

Author fresh Round-36 final-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 third-party anyio deprecation warning in 28.07s.

### A19 — verified

Task state accesses use shared confinement and no-follow owned-regular-file checks: leaf or parent symlinks, dangling/non-regular nodes and escaped derivedBlocks are refused while writes/removals leave outside victim bytes unchanged. Root aliases are permitted only for the root itself, public task-id boundaries are canonicalized and bounded, metadata merge handles hostile names such as __proto__ as data, and task IDs with astral Unicode are truncated safely without splitting encoding. Fresh author complete Node557 passed; official EV-L10-002/003 remain supporting evidence.

*Evidence references:* adapters/dsh/lib/state_paths.js, adapters/dsh/lib/tasks.js, adapters/dsh/test/state_confinement.test.js, receipt:EV-L10-002, receipt:EV-L10-003

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

### A20 — verified

Adjacent team-state hardening only, not an established runtime-parity defect: team roster/inbox/removal paths enforce name allowlist [A-Za-z0-9_-]+, MAX_IDENTIFIER_LENGTH=255, INBOX_LEAF_EXTENSION='.json' and MAX_MEMBER_NAME_LENGTH=250; no-follow private checks refuse symlink/traversal and leave victims unchanged; safe temporary writes use private modes and round-trip boundary names. Fresh author complete Node557 passed, including team_confinement and state confinement tests.

*Evidence references:* adapters/dsh/lib/team.js, adapters/dsh/test/team_confinement.test.js

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

### A21 — verified

Private worker state is hardened end to end: adapter-owned socket parents mode 0700, AF_UNIX sockets mode 0600 after bind, identity directories private and identity records written through an exclusive no-follow mode-0600 fd, fsynced and atomically replaced. Strict operator-configured paths are not silently repaired or relocated; bounded adapter-derived paths validate ownership. Typed non-retryable WORKER_SOCKET_PATH_TOO_LONG and HarnessWorker typed startup errors fail before unsafe filesystem changes. Fresh author complete Node557 passed including worker_private_state and worker_socket_path; state Python group 138 passed including worker_private_state/worker_identity_private/worker_identity; official EV-L10-001 remains supporting.

*Evidence references:* adapters/dsh/lib/worker.js, python/src/pact_harness/runtime/warm.py, python/src/pact_harness/runtime/worker_identity.py, adapters/dsh/test/worker_private_state.test.js, python/tests/test_worker_private_state.py, python/tests/test_worker_identity_private.py, receipt:EV-L10-001

Command 1 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

Author fresh Round-36 final-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 third-party anyio deprecation warning in 28.07s.

### A22 — verified

The versioned evidence schema-v2 generator/auditor emits only into the new remediation namespace, preserves the frozen audit namespace read-only, and corrects FCA-SCHEMA-01/AF-02: explicit supersedes (null or predecessor), factual cwd, full forwarded environment whitelist and literal scope statements. Final official Round-36 evidence measured on disk: manifest SHA-256 c81ed9ef09be8b7b2dc33bf547d8a70002804028948acac81fe2479d1b8dddc3, 241612 bytes/7238 lines, generated 2026-12-21T23:38:01Z, inventoryUpdated 2026-12-21T23:54:20Z, schemaVersion 2, namespace docs/review/dsh-parity-remediation-2026-12-17/evidence, 68 owned receipts (63 freshEquivalent + 5 freshL8) plus 7 additive = 75, omittedReceipts []. Canonical receipt inventory digest c36659139dccd6535e26fd909730dc5868066cabb7758e0201a2a900bccda6c7/75. Independent audit SHA-256 b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0, 48883 bytes/1114 lines, generated 2026-12-21T23:54:20Z: pass/audit_pass true, schema_errors 0, errors [], warnings [], warningCount 0, warningsDispositioned true, receiptsAudited 75 = owned68 + additive7, comparison match74/divergence1 with EV-L8-016 raw divergence preserved, manifestErrors []. Archive verification at that time: 44 content-addressed objects, all verified read-only mode 0444, hashMatchesName true, receiptReferenceCount75, errors []. Official evidence on disk is 226 regular files / 17,000,173 bytes. The frozen namespace was not edited. Fresh author catalog/evidence group exited0: 251 passed, 1 warning in 124.85s (shell real 125.63s); boundaries exited0: 19 passed, 1 warning in 66.04s (shell real 67.03s).

*Evidence references:* tools/parity_evidence/receipts.py, tools/parity_evidence/cli.py, docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json, docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json, docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

Author fresh Round-36 final-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 third-party anyio deprecation warning in 124.85s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

### A23 — verified

Every executed tool script revision is archived content-addressed before execution in mode 0444 by anchored point-in-time POSIX directory-descriptor operations below the intentionally resolved archive-root prefix. New objects use a same-directory exclusive random temporary, O_NOFOLLOW/O_CLOEXEC, full write/fsync, fchmod on the verified descriptor, anchored replace and postchecks; only an unpublished temporary is unlinked on failure. Symlinked, corrupt, hard-linked (st_nlink != 1) or wrongly identified existing objects are refused without replacement. The first generator normalization pass validates the whole sorted scripts set read-only before any chmod: regular file, st_nlink==1, expected device/inode identity and full digest matching the lowercase SHA-256 name; invalid, corrupt or changed entries raise before any chmod. Only after whole-set success does the sequential second pass freshly reopen and revalidate each entry whose initial observed mode is not exactly 0444, including regular/single-link/identity/digest checks. That prevalidation does NOT inspect or require initial mode 0444. Only after those checks does _archive_existing_object call os.fchmod(fd, 0444) on the checked descriptor rather than by pathname; postcheck verifies regularity, expected identity, nonzero single link, exact mode 0444, content digest and anchored pathname identity/regularity/link count/exact mode. Already-0444 entries are skipped untouched without a second-pass reopen or chmod. The active archive-writer contract corrects the withdrawn claim that exact mode was checked before fchmod. The exception contract is bounded and non-exhaustive: checked stat/open wrappers translate OSError into cause-chained ValueError (second-pass os.stat or os.open object-changed/symlink/nonregular/unsafe-open and _assert_anchored_object os.stat), preserving the original exception as cause; explicit validation/postcheck mismatches raise ValueError or IOError. Direct descriptor operations such as os.fchmod, os.fstat, reads, seeks and os.close may surface raw OSError such as PermissionError. Neither universal raw OSError nor always-wrapped ValueError is claimed; both paths fail closed. Normalization is generator-only and explicitly not a cross-file transaction and has no rollback: a later failure can leave earlier normalized entries at 0444, leave not-yet-processed entries unmodified by that pass, and the failing entry may already have been chmodded when a later postcheck raises. A same-user rename of the originally opened inode is not prevented. Read-only verify/audit are path-based, may report archive_object_writable or mismatch without chmod/replacement/repair, never invoke the anchored writer, and are not a concurrency-safe boundary. The caller-resolved root prefix is intentionally followed; only macOS Python 3.14.6 was exercised and Windows/concurrency/same-user-rename guarantees are unclaimed. Executable AST after stripping docstrings equals the established Round-34 baseline eb3e3378fa84e54528e7988c5f54ee7328fbff72c21be8ea8352ca59ad787544. Round-36 authoritative archive.py SHA-256 0dc65b68288854d800d3e9d13ca0c3e7a421e1a3da56cf55a1a11f86d75da6ce, 27486 bytes/549 lines; receipts.py SHA-256 abbdddd2fe4bb44f1c1b2af4c02689aa69751ae9ff6d854df8411396e0f97e33, 213392 bytes/3454 lines; python/tests/test_parity_evidence.py SHA-256 ee627e65cf5187761e208d9ba47d01a573af00f1e35482ec109f79c44372c9c7, 312557 bytes/5406 lines. Focused owned regressions include test_generator_archive_normalization_second_pass_open_permission_error_is_wrapped and test_generator_archive_normalization_direct_fchmod_permission_error_escapes_raw. Final official archiveVerification at 2026-12-21T23:54:20Z reports archive_verify true, 44 objects all read-only/hashMatchesName, 75 refs, errors []; provenance SHA-256 b1e52bf149dcf834ec9690d5702b242f03fb55d2c132fa14fad0e722574fe83e/21968 bytes binds fresh L8 receipts to retained final recorder SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975. EXT-EVIDENCE separately records the unrecoverable historical bytes. Fresh author catalog/evidence group exited0: 251 passed, 1 warning in 124.85s (shell real 125.63s); boundaries exited0: 19 passed, 1 warning in 66.04s (shell real 67.03s).

*Evidence references:* tools/parity_evidence/archive.py, docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance/ext-evidence.json, receipt:EV-BOUND-EVIDENCE, receipt:EV-L8-015, receipt:EV-L8-016, receipt:EV-L8-017, receipt:EV-L8-018, receipt:EV-L8-019, python/tests/test_parity_evidence.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

Author fresh Round-36 final-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 third-party anyio deprecation warning in 124.85s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

### A24 — verified

The versioned probe fork preserves frozen l1_core.py/scenarios_a.py bytes and fixes record_ok precedence only in its separate helpers. Controlled explicit forge=None is recorded as typed forge_absent/not_applicable observation (source explicit-absent-observation, reason forge-service-absent, recordOk=false), with a bounded readiness wait recorded timing out at 1000 ms after 19 polls of 0.05s, elapsed 1001.897 ms, and no AttributeError, unhandled rejection or fabricated record. EV-AF01-ORIGINAL SHA-256 c65611167f02f9d59e0897772f19d7fb3509a177fb9fd04bdcd3c3ff29842bdc4/16962 bytes/364 lines, match9, retains original frozen AttributeError as predecessor. EV-AF01-RETRY SHA-256 32f650ae364495f15cae4447699532ca0c15e2a61e213c03250d1536a267f286/18461 bytes/411 lines, match12, explicitly supersedes ORIGINAL. Controlled explicit absence only: no live host readiness timing is claimed. Fresh author boundaries group exited0: 19 passed, 1 warning in 66.04s (shell real 67.03s).

*Evidence references:* tools/parity_evidence/probe_fork.py, receipt:EV-AF01-ORIGINAL, receipt:EV-AF01-RETRY

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

### A25 — verified

F1 hazard test fix: the doctor-GitHub timeout regression now controls the clock/subprocess wait boundary deterministically, distinguishes cold process-start delay from post-auth timeout, and retains the production timeout. It asserts the post-auth timeout returns typed unreachable, not an exception; fast-success and timeout branches both pass. Fresh author Round-36 state group observed exit0 138 passed, 1 warning in 28.07s, including test_doctor_github.py.

*Evidence references:* python/tests/test_doctor_github.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

Author fresh Round-36 final-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 third-party anyio deprecation warning in 28.07s.

### A26 — verified

F2 hazard test fix: test_the_unsupported_warning_reaches_the_doctor now isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and seeds a hostile decoy live activation record, proving measured coverage counts derive only from the test fixture. Fresh author Round-36 state group observed exit0 138 passed, 1 warning in 28.07s, including test_event_coverage.py.

*Evidence references:* python/tests/test_event_coverage.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

Author fresh Round-36 final-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 third-party anyio deprecation warning in 28.07s.

### A27 — verified

Final Round-36 official dispositions SHA-256 02f8ea21da8aa52d6db539478f9bf911ed4cb21a09074909db29f63fabeff258, 23765 bytes/524 lines, generated 2026-12-21T23:54:20Z, retain all frozen verdicts (verdictsChanged false, verdict_change/upgrade count0) and close four non-defect findings closed_verified_not_a_defect with zero verdict dependency. AF-03: IVR-L6-007 is existing_test_result corroboration only alongside 62 fresh deterministic results; dependency count0. AF-04: 64 raw tool rows, 60 EQUIVALENT = 26 canonical-mapped +34 raw passthrough; 2 unknown raw passthrough and 2 actionable mismatches are not erased. AF-05: eight receipts carrying an intentional divergence are inventoried with rationale, not converted into parity. AF-06: four nonzero-exit receipts are expected keyless/negative controls, not infrastructure failures. Fresh author catalog/evidence group exited0: 251 passed, 1 warning in 124.85s (shell real 125.63s). No frozen verdict was rewritten or upgraded.

*Evidence references:* tools/parity_evidence/dispositions.py, docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json, docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

Author fresh Round-36 final-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 third-party anyio deprecation warning in 124.85s.

### A28 — verified

Fresh final Round-36 boundary receipts are accepted official evidence. Host contract report SHA-256 20f496b8b463e478d77539edebd58183b70d21ffc9e65c13df46ab15894e0c27, 308132 bytes/2416 lines, schemaVersion1 timestampUtc 2026-12-21T23:48:07.965Z, records installed rc.4 ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314/246219346 bytes, CLI SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb/699 bytes, pinned PACT4.9.5 hooks manifest de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57, with recorded host contract booleans. Additive receipts: EV-BOUND-F04 SHA-256 5cf624971c0dd5b9cca2977e73a2fc44e6c6cf6354f10681f266e9187962227e/63361 bytes/1443 lines match32; EV-BOUND-F05 SHA-256 8de8e429176a9a393abb9f3f8d67c73769fe8d47f69515519b6cafb006ea23dc/37930 bytes/625 lines match18; EV-BOUND-F07 SHA-256 2a1a036415877c549c7c9e91cc4374ec50003c99776c9822fcc66f567fe16f66/97762 bytes/1770 lines match25; EV-BOUND-D08 SHA-256 0e6516bee1faad69394e53087c5d5c878694e02d5c17a30f6f1d2676ea242707/29203 bytes/672 lines match11; EV-BOUND-EVIDENCE SHA-256 46e7b166a27968d3d79576e9eeea025f857a760785f9595a60e4c2c74b30623c/34455 bytes/701 lines match10. The five additive receipts started 2026-12-21T23:48:07Z and ended 23:48:10Z. Nested runtime audit SHA-256 5b61f3df6f6f310d831bb161ed1b6a1de6c7f218c5d25149fad458e7e649bd99/3370 bytes/86 lines generated 2026-12-21T23:44:10Z is pass true, schema_errors0, errors[], auditedAdditiveCount2/match2, archive_verify true with 3 objects and 2 refs; nested inventory is 10 files/1,396,746 bytes, digest 8220956895b5172309f1bd8b3c238ebe4d0a6f90636af0a2992b6a38b90ac27e. Nested receipts EV-RUNTIME-F01-ARMS and EV-RUNTIME-D7-CALLS ran 2026-12-21T23:41:07Z through 23:41:18Z. These controlled synthetic/adapter-wire fixtures are not a live GUI/LLM/PTY/patch execution; external limits EXT-F04/F05/F07/D08/EVIDENCE are recorded separately. Fresh author boundaries group exited0: 19 passed, 1 warning in 66.04s (shell real 67.03s); runtime group exited0: 69 passed, 1 warning in 73.61s (shell real 75.80s).

*Evidence references:* tools/parity_evidence/boundaries.py, tools/parity_evidence/host_contract_probe.mjs, receipt:EV-BOUND-F04, receipt:EV-BOUND-F05, receipt:EV-BOUND-F07, receipt:EV-BOUND-D08, receipt:EV-BOUND-EVIDENCE

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

### A29 — verified

Tracked governance docs, matrices, witness bindings and their guides/tests are synchronized to Round-36 bounded truth. D1 claim-matrix event.tool.fail records typed tool.error {message,is_interrupt}; D2 merge_guard_pre actual enforced/proven eligible:true is justified only by newest official Round-36 EV-RUNTIME-F01-ARMS schemaVersion2 match 801/801 predicates over all 27 arms on exact fingerprint 9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689/660 and frozen HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b; other gates keep recorded modes/eligibility. D3 wait_filler_gate scopes deterministic core parity and records real P1/P4-P6 blockers with shadow/ineligible; D4 worktree_guard separates conditional deterministic hook parity from UNKNOWN installed-host activation reachability; D5 dispatch_gate raw-fields versus resolver-derived session team is corrected; D6 composite owner+addBlockedBy is not expressible in normalized DSH team_task_update and raw variety-deny cannot fire from normalized frames; D7 acceptance_stall_launcher is measured by fresh real-bridge calls1-6 with host graceful end external and remains shadow/ineligible; D8 validate_handoff lack of DSH SubagentStop is declared product-scope unsupported with discarded-input disclosure while its bounded shadow/ineligible verdict stays. D1-D8 remain closed_fixed with zero frozen verdict upgrades. Truth reconciliation records bounded archive-writer-contract limits: prevalidation before fchmod does not inspect initial mode0444; only post-fchmod verification checks exact0444; normalization exceptions mix cause-chained ValueError and raw OSError from direct descriptor operations, both fail closed, with no universal raw-exception guarantee, whole-set read-only first pass, sequential non-transactional partial progress, no rollback, path-based read-only verifier and no cross-file-transaction/concurrency/same-user-rename guarantee. Current excluded supplemental claims/claim-corrections.json is a renewed Round-36 candidate snapshot: SHA-256 6a09505288a9c2231083a989b95e9cc36d1004a6f4c4b8a07958b87a879523a5, 375991 bytes, generated 2026-12-22T02:12:58.461Z, Plan Revision39, run final-round36-9ed4bd86. It is supplementary provenance only, never an oracle, evidenceRef authority, tracked truth, eligibility certificate or closure authority; tracked docs and tests are authoritative and this closure binds official evidence, not the sidecar. Fresh author hermetic docs six-module group on renewed excluded R36 sidecar candidate exited 0: 204 passed, 1 third-party anyio deprecation warning in 4.15s.

*Evidence references:* docs/conformance/claim-matrix.json, docs/conformance/gate-matrix.json, docs/conformance/witness-bindings.json, docs/platforms/dsh.md, docs/platforms/unsupported.md, python/tests/test_claim_matrix.py, python/tests/test_gate_matrix.py, python/tests/test_docs_unsupported.py, receipt:EV-RUNTIME-D7-CALLS

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```

Author fresh Round-36 final-tree hermetic P_DOCS pytest group on the frozen tree and renewed excluded R36 sidecar candidate exited 0: 204 passed, 1 third-party anyio deprecation warning in 4.15s.

### A30 — verified

T-01..T-08 documentation truth corrections remain in force: v0.11.1 is the current released package with GitHub release artifacts and PyPI verified, while absorbed PACT v4.9.5 pin is unreleased and not claimed verified as a release; PACT4.8.36 latency figures are prominently historical (recorded 2026-12-03 when five PreToolUse hooks existed, six since v4.9.4 acceptance_stall_launcher) and not remeasured for v4.9.5/DSH; the catalog observed profile remains a dated snapshot and the veto-capable count is scoped accordingly; UNASSESSED raw-parity areas retain warning scope; release/pin evidence distinguishes v0.11.1 verified on upstream v4.9.4 from unreleased absorption v4.9.5; generic/MCP roadmap tier row agrees with T0 implementation truth; current matrix/lifecycle/coverage counts are qualified against dated historical counts; npm publish job succeeded with registry propagation recorded as awaiting confirmation at close-out and never upgraded to verified without fresh authorized registry evidence. Historical CHANGELOG entries are preserved as dated history. Fresh author hermetic docs six-module group on renewed excluded R36 sidecar candidate exited 0: 204 passed, 1 third-party anyio deprecation warning in 4.15s. Candid carried limitation: at frozen tracked HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b, the tracked documentation prose still self-describes Round-36 as a maintenance candidate / no final official round because Lead has not authorized tracked documentation, matrix, or test edits after official evidence emission; such tracked edits would change the canonical product fingerprint and invalidate the emitted binding. Excluded evidence, the closure report, and the supplemental sidecar are not part of that canonical product fingerprint. The official R36 evidence and this excluded revised signed report are truthful for the emitted evidence binding; no claim is made that tracked prose already states post-emission final status.

*Evidence references:* README.md, docs/latency.md, docs/roadmap.md, docs/architecture/abi.md, python/tests/test_docs_claims.py, python/tests/test_tier_declarations.py

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```

Author fresh Round-36 final-tree hermetic P_DOCS pytest group on the frozen tree and renewed excluded R36 sidecar candidate exited 0: 204 passed, 1 third-party anyio deprecation warning in 4.15s.

### A31 — verified

ROUND-36 CLOSURE — LEAD-CORRECTED AND RE-SIGNED BOUNDED REPORT. Authored unsigned by remediation-architect under explicit Lead GO. Lead reviewed the delivered report, verified the bindings, initially signed the excluded closure report, then corrected it after independent adversarial review finding F-RA-01 identified that every recorded Node argv omitted test/activation_record_state.test.js (inherited from the prior round) and therefore could not reproduce the observed three activation tests and 557-pass result. This revision corrects all 18 Node argv records to include all 29 discovered files, the Markdown argv, overbroad excluded-path fingerprint wording, and an uncounted-warning plurality note. The earlier signed bytes (JSON SHA-256 959675a6d302c24483d19f55eeed75cfb66980421bfe14113a6cfb84cac00c38 and Markdown SHA-256 5ee0ae607bef31a8e7dda4aceecf684b10038678a3e9126b32633d991200a220) are withdrawn historical bytes and are not the certification target. This revised signed report asserts no independent reviewer approval, no product sign-off beyond the Lead bounded attestation, and no merge authorization; fresh independent certification of these exact revised bytes is required and its verdict is not asserted or pre-filled here. The strict nine-key report binds to official Round-36 evidence on frozen tracked source HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b, canonical fingerprint 9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689/660 files, Plan Revision 39. Official evidence and both closure paths are excluded from that frozen canonical product fingerprint. Measured official artifacts: manifest SHA-256 c81ed9ef09be8b7b2dc33bf547d8a70002804028948acac81fe2479d1b8dddc3/241612 bytes generated 2026-12-21T23:38:01Z, inventoryUpdated 23:54:20Z; audit SHA-256 b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0/48883 bytes/1114 lines generated 2026-12-21T23:54:20Z, pass true, audited75, comparison match74/divergence1, archive 44 objects/2,113,853 bytes/75 refs; dispositions SHA-256 02f8ea21da8aa52d6db539478f9bf911ed4cb21a09074909db29f63fabeff258/23765 bytes/524 lines generated 2026-12-21T23:54:20Z; runtime-witnesses nested audit SHA-256 5b61f3df6f6f310d831bb161ed1b6a1de6c7f218c5d25149fad458e7e649bd99/3370 bytes/86 lines generated 2026-12-21T23:44:10Z, pass true, match2; provenance SHA-256 b1e52bf149dcf834ec9690d5702b242f03fb55d2c132fa14fad0e722574fe83e/21968 bytes; host contract report SHA-256 20f496b8b463e478d77539edebd58183b70d21ffc9e65c13df46ab15894e0c27/308132 bytes. The report has exactly 41 closure rows and zero unfixed register items (32 closed_fixed, 4 closed_verified_not_a_defect, 5 closed_documented_external_limit), exactly 31 verified actions A01-A31 with actually observed exit-0 author hermetic commands, and exactly 15 frozen verdict mappings with zero upgrades. Fresh author clean-group observations on this tree used isolated HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR, worktree-first PYTHONPATH, PYTHONDONTWRITEBYTECODE=1 and no cacheprovider: contract 204 passed/1 third-party anyio warning/1.85s (shell real2.32s); state 138 passed/1 warning/28.07s (shell real28.58s); catalog/evidence 251 passed/1 warning/124.85s (shell real125.63s); boundaries 19 passed/1 warning/66.04s (shell real67.03s); runtime 69 passed/1 warning/73.61s (shell real75.80s); complete Node 557 passed, zero failed/cancelled/skipped/todo, 29 discovered files, duration_ms19867.635042 (shell real19.90s). Fresh author hermetic docs six-module group on renewed excluded R36 sidecar candidate exited 0: 204 passed, 1 third-party anyio deprecation warning in 4.15s. These targeted groups are not a full-suite inventory. Lead final whole-suite reruns on frozen Round-36 tracked source before signing: complete Node adapter suite over 29 files, tests 557, pass 557, fail 0, cancelled 0, skipped 0, todo 0, payload duration_ms 37670.360541, exit 0, elapsed wall 37s, full physical log SHA-256 29674de46ecb639e2674a1852994e5855a4962d677963f20fa59eb890e9a6732 (115092 bytes); full Python discovered suite, 1848 passed, 1 skipped (not counted as passed), 1 counted third-party anyio warning in 604.27s (0:10:04), pytest exit 0, started 2026-12-22T02:37:56Z and ended 2026-12-22T02:48:01Z, full physical log SHA-256 4be0fabb997095b155b449b4343bca9d4ca61f9fa773803c27327da70deb1364 (3413 bytes); the raw Python log additionally contains an uncounted third-party pytest_asyncio startup deprecation warning, and auxiliary wrapper timing metadata elapsed_ms=-11 is an invalid arithmetic convenience that is disregarded rather than used as duration. These are Lead observations on the frozen source, distinct from the author targeted groups above and not independent reviewer reruns. Strict read-only verify-closure checks structural/evidence consistency, hashes, bindings and command shape; it is not independent reviewer approval or product sign-off. Reviewer verdicts are separate from these signed bytes. Candid carried limitation: at frozen tracked HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b, the tracked documentation prose still self-describes Round-36 as a maintenance candidate / no final official round because Lead has not authorized tracked documentation, matrix, or test edits after official evidence emission; such tracked edits would change the canonical product fingerprint and invalidate the emitted binding. Excluded evidence, the closure report, and the supplemental sidecar are not part of that canonical product fingerprint. The official R36 evidence and this excluded revised signed report are truthful for the emitted evidence binding; no claim is made that tracked prose already states post-emission final status.

*Evidence references:* tools/parity_evidence/verify_closure.py, python/tests/test_parity_evidence.py, docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json, docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json, receipt:EV-RUNTIME-F01-ARMS, receipt:EV-RUNTIME-D7-CALLS

Command 1 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_contract_directives.py python/tests/test_turn_stop_contract.py python/tests/test_decode.py python/tests/test_engine.py python/tests/test_turn_stop_decoder.py python/tests/test_turn_stop_engine.py python/tests/test_dsh_adapter.py python/tests/test_dsh_legacy_frame.py python/tests/test_worker_capability.py python/tests/test_contract_events.py
```

Author fresh Round-36 final-tree hermetic P_CONTRACT pytest group exited 0: 204 passed, 1 third-party anyio deprecation warning in 1.85s.

Command 2 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py python/tests/test_worker_private_state.py python/tests/test_worker_identity_private.py python/tests/test_worker_identity.py python/tests/test_doctor_github.py python/tests/test_event_coverage.py
```

Author fresh Round-36 final-tree hermetic P_STATE pytest group exited 0: 138 passed, 1 third-party anyio deprecation warning in 28.07s.

Command 3 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_tool_catalog.py python/tests/test_parity_evidence.py
```

Author fresh Round-36 final-tree hermetic P_CATALOG_EVIDENCE pytest group exited 0: 251 passed, 1 third-party anyio deprecation warning in 124.85s.

Command 4 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_boundaries.py
```

Author fresh Round-36 final-tree hermetic P_BOUNDARIES pytest group exited 0: 19 passed, 1 third-party anyio deprecation warning in 66.04s.

Command 5 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_parity_runtime_witnesses.py
```

Author fresh Round-36 final-tree hermetic P_RUNTIME pytest group exited 0: 69 passed, 1 third-party anyio deprecation warning in 73.61s.

Command 6 (cwd `.`, exit 0):

```bash
python3 -B -m pytest -q -p no:cacheprovider python/tests/test_docs_claims.py python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_unsupported.py python/tests/test_tier_declarations.py python/tests/test_docs_evidence_ledger.py
```

Author fresh Round-36 final-tree hermetic P_DOCS pytest group on the frozen tree and renewed excluded R36 sidecar candidate exited 0: 204 passed, 1 third-party anyio deprecation warning in 4.15s.

Command 7 (cwd `adapters/dsh`, exit 0):

```bash
node --test test/activation_record_state.test.js test/adoption_reconcile.test.js test/agent_memory_tool.test.js test/apply_patch_oracle.test.js test/approval.test.js test/c9_coexistence.test.js test/catalog_alias.test.js test/event_coverage.test.js test/forge_readiness.test.js test/handoff_verify.test.js test/harvest_root.test.js test/lifecycle.test.js test/native_ask.test.js test/pre_advisories.test.js test/project_memory_guard.test.js test/project_memory_integration.test.js test/state_confinement.test.js test/state_paths.test.js test/tasks.test.js test/team_confinement.test.js test/tool_catalog.test.js test/tool_normalization.test.js test/turn_stop.test.js test/turn_stopping.test.js test/wire.test.js test/worker.test.js test/worker_identity.test.js test/worker_private_state.test.js test/worker_socket_path.test.js
```

Node complete discovered adapters/dsh test suite: 557 passed, 0 failed/cancelled/skipped/todo, duration_ms 19867.635042 (observed shell real 19.90s).

## 10. Integrity Accounting and Candid Boundaries

- **Exact strict schema:** nine top-level keys only — closureReportSchemaVersion, kind, generatedAtUtc, evidenceAuditSha256, closure_open_items, closure_rows_total, closure_rows, actions, frozenVerdictMappings. No global limitations field is added to the machine schema; candid limits are carried in this narrative, targeted row evidence and action summaries.
- **Receipt/artifact bindings:** official 75 receipts (68 owned + 7 additive) recognized; strict verifier freshly checked manifest/audit/archive/receipts and baseline fingerprint, permissions, final host and nested runtime saved-versus-fresh equality. 70 receipts (68 owned + 2 runtime nested) are bound to the final product fingerprint; the seven boundary additive receipts predate/omit per-receipt final-source digest and are bound by strict inventory/audit/archive and canonical owner evidence, explicitly disclosed rather than overclaimed.
- **Runtime nested artifacts:** saved audit matches fresh recomputation; 2 additive runtime receipts verified; nested archive 3 objects; nested inventory 10 files/1,396,746 bytes with digest 8220956895b5172309f1bd8b3c238ebe4d0a6f90636af0a2992b6a38b90ac27e.
- **Historical provenance:** `EXT-EVIDENCE` and `VERIFY-B-L8-PROVENANCE-01` prove retained final-record bytes and disclose unavailable historical revisions; they do not upgrade old verdicts or claim recovery.
- **Scope of deterministic evidence:** receipts exercise installed-shaped controlled DTOs, the real adapter wire, actual `HarnessWorker`, real pinned upstream hooks and/or installed-host read-only contract probes as stated per receipt. They do not claim a live GUI/model interaction, live LLM steering, or installed-host graceful forced turn end.
- **Candidate-posture drift:** tracked docs at frozen HEAD 4dd remain Round-36 maintenance-candidate / no-final-official-round prose; the Lead deliberately did not authorize tracked documentation, matrix, or test edits after official evidence emission because such tracked edits would change the canonical product fingerprint and invalidate the emitted binding. Excluded evidence, closure and supplemental sidecar edits do not change that canonical product fingerprint. This revised signed excluded report makes no claim that tracked prose states post-emission finality. The renewed sidecar remains an accepted supplementary candidate only, not closure authority.
- **Review status:** Revised Lead-signed bounded report on frozen source, as recorded in §1.1, superseding the withdrawn earlier signed bytes after valid adversarial finding F-RA-01. The author delivered an unsigned candidate; Lead signing and correction amended only excluded closure records and this Markdown. Fresh independent read-only certification of these exact revised bytes is required; any verdict is returned to and evaluated by the Lead and is not asserted or pre-filled here. Prior-round signoffs and reviewer verdicts do not certify these revised bytes.

## 11. Definition-of-Done Accounting

| Requirement | Accounted result |
| --- | --- |
| Authorized final statuses only | 41/41 rows across closed_fixed, closed_verified_not_a_defect, closed_documented_external_limit |
| Remediation register closure | closure_open_items 0; closure_rows_total 41; all unique and structurally validated |
| Action verification | 31/31 actions verified with evidence references and observed exit-0 commands |
| Frozen verdict honesty | 15/15 DIFFERENT_ACTIONABLE mappings; frozen mismatches 0; verdict changes 0 |
| Official evidence binding | evidence audit SHA-256 b1cb2322b3b72261a507b45da7e61109393331ec641f5474581e0510ed95d8b0; manifest/audit/archive/receipt and host bindings pass |
| Source binding | frozen HEAD 4dd2d62250a36160fa0598209bb6e0d95d72937b; fingerprint 9ed4bd86622b5cfbab7c371e509a8d8a1e8f0465c56d40daeda8f761f6ddb689 / 660 canonical files |
| Lead mechanical verification | strict read-only verify-closure exit 0 with output verifiedAtUtc 2026-12-22T03:02:34Z; ok true, pass true, readOnly true; reportSha256 fd53447e40b97f13ddeb9c43a96fa35e36b466b0d8dc48fb34255cdb3d1aa7ac equal to revised signed JSON; 31/31 action checks passed, 41/41 closure rows passed, zero open items, zero frozen mismatches, errors [] |
| Lead bounded sign-off | Revised sign-off recorded in §1.1 on these revised signed bytes; fresh independent certification of these exact revised bytes is required and its verdict is not asserted or pre-filled; tracked candidate-posture limitation disclosed |
| Lead final whole-suite observations on frozen source before signing | Node 557 passed with zero non-passes; Python 1848 passed, 1 skipped (not counted as passed), 1 counted warning, pytest exit 0; details and log hashes in §3.3 |

