# Round-23 final-closure consistency check

**Verdict: CONSISTENT — PASS (narrow final-closure consistency check only).**

Reviewer: r17-independent-verifier. This is the separate short read-only check requested after the independent technical certification. It is not a new full recertification, not a cryptographic signature, and not authorization to push, open a PR, tag, merge remotely, or edit vendor, frozen, or live state.

## 1. Exact reviewed objects and frozen source

| Item | Independently measured value |
| --- | --- |
| Frozen tracked HEAD | bbaee910c18d324385cd836d1ce56df091cbac52 |
| Parent / branch | b813470bff8c8064d83efb4ec5cd2b125d69a15c / fix/dsh-parity-remediation-2026-12-16 |
| Canonical source fingerprint | a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2, 345 canonical files, 346 scoped paths |
| Tracked working tree | clean: git diff and git diff --cached both empty; status shows only the three excluded docs/review roots |
| Closure JSON | SHA-256 6d518c46484bf833e271ea565f1c147e27ed46ba740814fb67584923b630ebcf; 189,662 bytes; 2,735 lines; mode 0600; generatedAtUtc 2026-12-18T23:18:59Z |
| Closure Markdown | SHA-256 926c09606fe6da56a34a14668562a8c09dd78c2ba716666da6627315cd5e2a54; 201,417 bytes; 1,030 lines; mode 0600 |
| Prior r17 technical certification | final-independent-verification-r23.md, SHA-256 d6343a405e706ba55812e8164079534f843d7a51049c75e324d97c2d2f350b0c, 34,152 bytes, 121 lines, unchanged |

Both root closure files are excluded untracked artifacts, not tracked source or official evidence. Their bytes remained the candidate hashes above throughout this review. The source fingerprint was freshly recomputed with tools.parity_evidence.receipts.source_tree_fingerprint and unchanged after the read-only checks.

The verdict applies only to these exact candidate bytes. After this report is delivered, recording its outcome in the pending review-process row is expected to change the excluded closure files. Any such changed bytes are not covered by this hash-scoped verdict: Lead should rehash them and rerun the read-only strict verifier as the mechanical finish step. This report does not pre-certify an unread later revision.

## 2. Read-only strict verification

From the frozen worktree, with PYTHONDONTWRITEBYTECODE=1 and PYTHONPATH set to the worktree tools, python/src and root, I independently ran (without --write):

```text
/Users/mj/.pyenv/versions/3.14.6/bin/python3 -B -m tools.parity_evidence.cli verify-closure \
  --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence \
  --report docs/review/dsh-behavioral-parity-remediation-closure.json \
  --out /tmp/r17-indep-verify/r23-closure-check/verify-closure.json
```

Result: exit 0, empty stderr, stdout 17,288 bytes. Captured result SHA-256 d88979f311d69d501ebcbad554816c38cf07cde0feb3eead971a735477017e8d; verifiedAtUtc 2026-12-18T23:23:49Z. Key fields: readOnly=true, pass=true, ok=true, errors=[], report_schema_errors=[], closure_rows_checked=41, closure_rows_passed=41, closure_open_items=0, actions_checked=31, action_checks_passed=true, schema_audit_pass=true, report_schema_pass=true, receipts_final_code_hashes_match=true, receipts_final_host_matches_actual=true, host_binding_pass=true, frozen_mismatches=0.

- **Report/evidence binding.** reportSha256 equals the exact JSON hash above; evidenceAuditSha256 is b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82. The saved evidence audit matches fresh computation: pass=true, receiptsAudited=75 (68 owned + 7 additive), schemaErrors=0, warningCount=0, warningsDispositioned=true, comparisonResults match=74/divergence=1, archive_verify=true with 41 objects and 75 references and zero errors.
- **Final source and host binding.** Recorded, baseline and current head are the frozen bbaee910…; relation recorded; headAccepted=true; manifestBaselineMatchesFinalSource=true. receiptsBoundToFinalSourceCount=70 with staleReceipts=[]; the seven boundary additive receipts are explicitly disclosed as lacking a per-receipt final-source fingerprint, not silently counted as bound. Actual installed host is DeepSeek Harness 0.3.0-rc.4: CLI 699 bytes, SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb; ASAR 246,219,346 bytes, SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314. manifestMatchesActualHost=true, receiptsBoundToActualHostCount=70=expected, staleHostReceipts=[].
- **Nested runtime audit.** Saved audit SHA-256 25111ae9e1af69b85d066ba3067ed788083a691cd92ba9bae06270ceb33f5da2, pass=true, matchesFresh=true, receiptsAudited=2. Its separate inventory is 10 files, 1,398,069 bytes, digest 329b235e7b24d3747aac96a34843a7c97dfac227c82ae8ca1c8e32eb12162559; nested archive verifies 3 objects and 2 references with zero errors.
- **Frozen artifacts.** Three pinned artifacts match expected and actual hashes/bytes; declared and verified raw artifacts 282 / 3,362,876 bytes; receipt files 63 / 63; no frozen mismatch.

## 3. Semantic and wording consistency

### 3.1 Register, statuses and actions

The actual JSON and rendered Markdown agree on the closure register. There are 41 rows: 32 closed_fixed, 4 closed_verified_not_a_defect (AF-03, AF-04, AF-05, AF-06, matching the independent dispositions result with verdictChanges=0), and 5 closed_documented_external_limit (EXT-F04, EXT-F05, EXT-F07, EXT-D08, EXT-EVIDENCE). No row has another status and closure_open_items is 0. The Markdown has exactly 41 row headings and 31 action headings.

Every row has a nonempty actionIds list referring only to A01–A31. All 31 action records have status verified, nonempty evidenceRefs and nonempty recorded commands; all recorded command exitCode values are 0. The 15 frozen DIFFERENT_ACTIONABLE mappings map to their declared closure/related rows and do not upgrade frozen verdicts. The strict verifier separately resolved every evidence reference and checked the final-binding rules.

The independent hashes of the cited official artifacts agree with the report: manifest edace40b588fe9b736872d768d2beb3382f67344a556d0762ad291c31715526c (174,878 bytes), audit b85a418d… (47,717 bytes), dispositions dfc55ed1… (23,765 bytes), provenance 80f332c7… (21,968 bytes), and supplementary sidecar b329756755f5749f2cbb63950f2a3cb17a4ed1e9ba841111315ae65f7d4c1e52 (136,072 bytes). These are the same final artifacts checked afresh in the accepted technical certification, not candidate/pre-freeze counts.

### 3.2 Pending row and scope are truthful at these bytes

The report does not claim that independent closure consistency review has already happened. Its opening (Markdown lines 3–5, 13–18), section 9.4 table (line 1019), section 10, and JSON action A31 summary (JSON line 2472) explicitly state that the separate consistency check is PENDING / NOT YET COMPLETED, that no result or signature is claimed for it, and that it is a review-process step which does not reopen a remediation row. That is accurate for the reviewed candidate: the technical report excludes the root closure artifacts, and this check is the later review.

The title uses signed closure candidate. The report defines signed locally as completed independent outcomes plus Lead local acceptance, not a cryptographic signature, remote approval, or merge/push/tag authorization. It consistently limits acceptance to the local remediation branch. The reviewed candidate records Lead acceptance for the local closure only and expressly disclaims remote or vendor/frozen/live edits. The author also disclaims self-certification of the pending step. These qualifications make the stated scope internally consistent and do not convert excluded untracked reports into official evidence or tracked truth.

The substantive Round-23 descriptions agree with the accepted technical record: resolver production behavior is unchanged; the correction is to documentation/tests, separating typed pathless cyclic failures from the valid non-cyclic reserved-looking positive result; the landed JavaScript change is a bounded type-1 literal-fold classifier fix, not universal regex parity; no official arm, verdict, eligibility or promotion is upgraded. F-TR-01 remains a static human-maintained declaration, never computed by audit. D7, D8 and worktree_guard remain shadow/blocked/ineligible and EXT-F05 retains the external graceful-end limit. Section 7 timeliness and containment limits agree with the certified scope rather than claiming live-host or TOCTOU guarantees.

### 3.3 Cited measurements and reviews

- **Author targeted runs.** The cited scratch logs exist under /tmp/pact-r23-author-BfiuLL. Their status files all record exit=0. Independent reading gives: p_contract 203 passed, 1 warning, 5.05s; p_state 138 passed, 1 warning, 31.15s; p_catalog_evidence 217 passed, 1 warning, 146.61s; p_boundaries 14 passed, 1 warning, 49.65s; p_runtime 69 passed, 1 warning, 45.19s; p_docs 138 passed, 1 warning, 5.39s. Total 779 passed. Each warning is the third-party anyio PytestRemovedIn10Warning. node.out reports tests 524, pass 524, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 17452.035709; node.status exit=0. These match the report and are correctly labelled author targeted verification, not official evidence counts.
- **Lead final runs.** /tmp/pact-lead-r23-final-node.log hashes to 9dd76270…, 45,679 bytes, and ends tests 524 / pass 524 / fail 0 / cancelled 0 / skipped 0 / todo 0 / duration_ms 18153.978166. /tmp/pact-lead-r23-final-py.log hashes to f28a13c1…, 3,093 bytes, and ends 1542 passed, 1 skipped, 1 warning in 453.01s; the counted warning is third-party anyio, and the skip is not counted as a pass. The candidate accurately attributes these as Lead-owned results and notes the absence of a standalone exit marker in the scratch directories instead of pretending the author observed one. They are consistent with the accepted Lead reports and with my independent R23 full-suite results.
- **Technical and peer review records.** SHA-256, byte counts and line counts of the r17 technical report, all four named warm reports and the verbatim cold report match the candidate. The candidate describes their verdicts as scoped and preserves their limits.
- **Cold diff magnitude checked.** The cold report says 105 changed files and roughly 56k inserted lines. The branch three-dot diff from stated base 949ea177… to head bbaee910…, equivalently merge-base 1719b9cd… to HEAD, reports 105 files changed, 55,987 insertions and 659 deletions, matching that statement. A two-dot tip diff reports 446 files because it also counts unrelated branch-tip deletions; that is not the reviewed branch diff and does not contradict the report.

## 4. Conclusion and limits

No valid inconsistency was found in the exact closure JSON and Markdown candidate hashes above. The mechanical read-only verifier passes, the register/action/frozen-mapping bookkeeping agrees with the accepted evidence, cited measurements match the available logs, scope and limits are not overstated, and the pending independent-check row is explicitly and truthfully pending rather than falsely complete.

**Narrow verdict: CONSISTENT — PASS for candidate JSON 6d518c46484bf833e271ea565f1c147e27ed46ba740814fb67584923b630ebcf (189,662 bytes, 2,735 lines) and Markdown 926c09606fe6da56a34a14668562a8c09dd78c2ba716666da6627315cd5e2a54 (201,417 bytes, 1,030 lines), bound to frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 / fingerprint a249f99e….**

This short check reran the strict verifier read-only and checked wording, ledgers, log summaries and hashes; it did not rerun Node or Python suites or re-execute historical remediation tasks. Those outcomes rest on the accepted independent technical certification and fresh evidence audit, not on a new full audit here. The only repository write for this check is this excluded report. Any later edit to the excluded closure artifacts changes their identity and requires the Lead mechanical finish step described in section 1.
