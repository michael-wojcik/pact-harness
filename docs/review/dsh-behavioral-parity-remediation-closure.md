# DSH behavioral parity remediation — Round-23 final-source signed closure candidate

> **FINAL-SOURCE SIGNED CLOSURE CANDIDATE (H2 administrative insertion) — Lead accepted the exact H1 predecessor for local remediation-branch zero-residual closure only; Lead independent final mechanical verification/acceptance and any commit of H2 are pending. NOT authorization for push, PR, tag, remote merge or edits to vendor, frozen or live state.**
>
> The frozen Round-23 source, official Round-23 evidence, bounded technical certification, four warm peer reviews, anonymous cold review and completed H1-scoped final-closure consistency check are recorded in section 9. Lead accepted the exact H1 predecessor as the local closure candidate. The technical certification expressly excludes these root closure files. The independent final-closure consistency check returned **CONSISTENT — PASS** only for the exact H1 bytes it reviewed (JSON SHA-256 6d518c46484bf833e271ea565f1c147e27ed46ba740814fb67584923b630ebcf; Markdown SHA-256 926c09606fe6da56a34a14668562a8c09dd78c2ba716666da6627315cd5e2a54). This H2 administrative insertion changes both files and is outside that H1-scoped verdict: Lead independent final mechanical verification/acceptance and any commit of H2 are separate and pending, and no Lead verification or commit of H2 is claimed.

| Binding | Value |
| --- | --- |
| Closure JSON generated (UTC) | 2026-12-18T23:30:31Z |
| Frozen tracked HEAD | bbaee910c18d324385cd836d1ce56df091cbac52 |
| Canonical source fingerprint / files | a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2 / 345 canonical files (346 scoped paths) |
| Plan authority | docs/plans/dsh-behavioral-parity-remediation.md, Revision 27 section 36 |
| Installed host | DeepSeek Harness 0.3.0-rc.4; ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314 |
| Official aggregate audit SHA-256 | b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82 |
| Closure rows | 41 total; 32 closed_fixed; 4 closed_verified_not_a_defect; 5 closed_documented_external_limit |
| Open closure items | 0 |
| Actions / frozen mappings | 31 verified actions / 15 frozen row mappings |
| Record status | FINAL-SOURCE SIGNED CLOSURE CANDIDATE (H2 administrative insertion) — completed reviews, H1-scoped closure consistency PASS and Lead local acceptance of H1 recorded; author strict verification of H2 complete; Lead independent final mechanical verification/acceptance and any commit of H2 pending and not claimed complete |

The machine-readable companion is docs/review/dsh-behavioral-parity-remediation-closure.json. Both root closure files are excluded untracked authored report artifacts, not official evidence, not an oracle and not tracked product truth. Here signed means that completed independent review outcomes and Lead acceptance of the H1 predecessor are recorded; it is not a cryptographic signature or authorization for remote actions. The author does not self-certify a consistency verdict for H2: the completed independent check applies only to the exact H1 predecessor bytes and does not cover this H2 administrative insertion.

## 1. Executive closure

The closure register accounts for every planned remediation and every required traceability target with exactly one allowed final disposition. closed_fixed means the adapter/product/test or documentation defect was changed and verified on the frozen final source. closed_verified_not_a_defect means a provenance or evidence-review finding was proved to be a truthful non-defect rather than a product change. closed_documented_external_limit means a measured boundary outside this product change was documented and proved, not left as unfinished work. There are zero open, deferred, residual, failed, skipped or follow-up remediation rows.

The 41 rows are the ten planned F-01 through F-10 remediation entries, L10-ADJ-01, the five external-boundary recordings EXT-F04, EXT-F05, EXT-F07, EXT-D08 and EXT-EVIDENCE, the evidence and tool findings FCA-SCHEMA-01 / AF-02, AF-01, AF-03..AF-06 and VERIFY-B-L8-PROVENANCE-01, all eight documentation-drift findings D1..D8, all eight truth corrections T-01..T-08, and the two test hazards F1/F2. The 15 frozen DIFFERENT_ACTIONABLE verdicts map to their closure rows in section 5. Historical frozen UNKNOWN, UNSUPPORTED_VERIFIED or other audit statuses are not reopened remediation statuses and no frozen verdict is upgraded by this report.

This H2 candidate records the outcomes of the completed reviews, the Lead acceptance for local closure of H1 and the completed H1-scoped independent consistency check, as detailed in section 9. The r17 independent technical certification excludes the root closure files. The H1 consistency verdict applies only to the exact H1 bytes it reviewed; this administrative H2 insertion changed the closure files solely to record that outcome and is outside the verdict. Section 9.5 records the author strict verification of H2. Lead independent final mechanical verification/acceptance and any commit of H2 remain separate and pending at author HANDOFF; that review-process step does not reopen any remediation closure row.

### 1.1 What Round 23 changes and retains

- **Resolver truth correction, no production resolver change.** Round 23 corrects inaccurate Round-22 documentation of the pinned-session resolver tests; the tests were always correct. Negative cyclic cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. Separately, the valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the existing resolved dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it creates nothing and leaves tree and state unchanged. The earlier Round-22 universal statement grouping all the new resolver tests as pathless errors is withdrawn. The F-ARCH-R21-01 verified-not-defect ruling stands, with no production resolver change and no verdict upgrade.
- **Bounded S1 JavaScript pin-state Unicode parity fix.** adapters/dsh/lib/project-memory-guard.js bestEffortPinState previously recognized HTML type-1 block tokens using ECMAScript /iu, which does not follow the pinned Python shared.claude_md_markers._HTML_BLOCKS re.I non-ASCII literal folds. The measured counterexample opening <scrİpt> U+0130 made the pinned oracle report found count 2 where old JS returned found count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. Only MARKDOWN_HTML_BLOCKS type-1 start/end recognition for script, pre, style and textarea changed, to explicit flag-free character classes derived from Python re.I literal folds: i/I includes U+0130 and U+0131, s/S includes U+017F, and internal helper k/K includes U+212A although those four type-1 tokens do not use k. Other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. This is bounded literal-fold correspondence, not a universal or full Python-versus-JavaScript regex or Unicode parity claim.
- **Round-23 tests are deterministic real-oracle differentials.** Changes are only in adapters/dsh/test/project_memory_guard.test.js: 10 named Unicode type-1 cases added to the existing oracle differential; a token matrix over 228 documents, namely 60 distinct positive variants plus 168 negative fold controls with fixed independently derived verdicts cross-checked against the real pinned Python oracle; and a deterministic corpus of 180 seeded Unicode mixed documents plus two structured positive found cases verified against the oracle. The dated pre-freeze candidate observations (43 targeted and 524 Node) are not official proof or final-suite counts. No installed-host patch, receipt-production change, official predicate or arm, gate verdict, parity verdict, eligibility or promotion is added by these tests.
- **Round-22 ownership validation remains landed baseline.** adapters/dsh/lib/state_paths.js sameUidOrRoot accepts existing non-final platform ancestors owned by the current uid or root uid 0 (for example root-owned /private/tmp), refuses a foreign existing ancestor before any state/private mkdir, chmod or repair, requires the final existing canonical state root to be owned by the current user, creates new directories current-user owned mode 0700, and supports missing canonical roots beneath root-owned platform prefixes. Python runtime/worker_identity.py _canonical_adapter_root refuses the filesystem root, requires an existing physical root to be a real directory owned by effective uid, allows only effective-uid or root ownership on the nearest existing ancestor of a missing root, refuses foreign ancestors before creating anything, and requires effective-uid ownership rather than root ownership for an existing final physical root. Owned JS and Python tests cover refusals with no victim mutation and supported creation beneath root-owned prefixes.
- **Rounds 19-22 remain landed baseline behavior.** Earlier hardening remains in the frozen source: bounded canonical task ids, compact atomic temporary names and state confinement; independent per-origin turn_stop gate validation and sanitized diagnostics with raw gate authority; bounded truthful receipt reporting and reserved exit-86 cleanup semantics; adapter-owned hidden --adapter-state-root derived worker-socket confinement within AF_UNIX limits without repairing unsafe existing nodes; canonical path validation with symlink-loop and typed cyclic pinned-session refusal; and Round-22 ownership validation refined above. These corrections add no installed-host patch, new graceful turn-end capability or gate promotion. The F-ARCH-R21-01 ruling remains recorded in the Lead-approved excluded addendum reviews/final-peer-review-r21-architect-lead-correction.md; the original immutable Round-21 review is unchanged and the addendum is supplementary only, never evidence, oracle or an upgraded verdict.
- **Governance truth is static and current for Round 23.** Shipped claim/gate matrices, witness bindings and governance tests remain synchronized with the final tree, including the corrected resolver positive/negative test truth and the bounded S1 pin-state Unicode fix. F-TR-01 is human-maintained static declaration: generic audit_receipts and gates never compute eligibility. Only the final emitted-and-audited Round-23 official receipt on the exact frozen tree justifies current eligible:true declarations. D7, D8 and worktree_guard remain shadow/blocked/ineligible; EXT-F05 remains a documented external graceful-turn-end limit. The excluded claims sidecar is supplementary only.
- **Evidence tooling only and unchanged official counts.** Rounds 12-15 receipt/runtime supervision hardening and later evidence-fixture/test corrections do not alter installed adapter/runtime product behavior or add an official predicate or arm. Official Round-23 F01 remains 801 predicates across 27 unique arms and D7 remains 209 predicates; boundary counts remain F04 32, F05 18, F07 25, D08 11 and EVIDENCE 10. No dedicated official installed-host runtime arm exists for later deterministic ownership, projected-tool, parser, classifier or consent tests; the report states that scope without upgrading them.

## 2. Frozen evidence binding and provenance

All values below were measured directly from the final excluded evidence tree on the frozen tracked HEAD. E is docs/review/dsh-parity-remediation-2026-12-17/evidence and is the accepted final official evidence namespace; frozen earlier audit trees are read-only and were never edited.

| Evidence artifact | Measured SHA-256 / size | Key facts |
| --- | --- | --- |
| evidence/manifest.json | edace40b588fe9b736872d768d2beb3382f67344a556d0762ad291c31715526c / 174,878 bytes | schemaVersion 2; generated 2026-12-18T22:24:42Z; inventory updated 2026-12-18T22:32:31Z; 75 total receipts = 68 owned + 7 additive; owned = 63 fresh equivalent + 5 fresh L8. Inventory digest 5e00c4124f0c25c01b86f61e48b2b917e7782d0be8d78e777bb5ce4bfe0169da |
| evidence/audit.json | b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82 / 47,717 bytes | generated 2026-12-18T22:32:31Z; pass and audit_pass true; schema_errors 0; errors 0; warningCount 0; audited 75 (68 owned + 7 additive); 74 match + 1 disclosed divergence EV-L8-016; archive_verify true, 41 mode-0444 objects, 75 receipt references |
| evidence/dispositions.json | dfc55ed1d1f9202a1f1f74112ff1e3c3970dec632ffb5ee9e2c71208bacf1a17 / 23,765 bytes | generated 2026-12-18T22:32:31Z; allClosed True; AF-03..AF-06 all closed_verified_not_a_defect; verdictChanges 0; existing-test-result dependency count 0 |
| evidence/provenance/ext-evidence.json | 80f332c78a381f20e8dc98f4ba2b21ce8c40c9a99d72dd3a6d5ddbcc3105df4f / 21,968 bytes | generated 2026-12-18T22:24:42Z; frozen oracle commit 98959a6f2682f71ee35c705dddbdfed29d3964b3 unchanged; 9 historical receipts; 4 unique declared missing hashes; affected old rows 5; old verdicts upgraded 0; EXT-EVIDENCE closed_documented_external_limit; final archive snapshot 41 objects |
| runtime-witnesses/audit.json (nested) | 25111ae9e1af69b85d066ba3067ed788083a691cd92ba9bae06270ceb33f5da2 / 3,384 bytes | generated 2026-12-18T22:27:31Z; pass and audit_pass true; audited 2, both match; schema errors 0, warnings 0; archive_verify true, 3 objects / 2 references |
| runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json | fba7c7cdca52d825162da095bce015055ceb76a60a488857d01d25654179193e / 405,488 bytes | schemaVersion 2; comparison result match; 801/801 predicates true; all 27 arms matched pinned-hook expectations; 5 affirmative and 24 negative/uncertain controls; observed allPredicatesPassed true, failedPredicates empty |
| runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json | 934e74e6e38c9c80b8865cf9e35614dcb1a767d9a62ec3bf833c9ee968a3440a / 193,642 bytes | schemaVersion 2; comparison result match; 209/209 predicates true; enforce calls 1-2 next, calls 3-4 deny, calls 5-6 deny plus guidance; shadow all next; additive validated gate acceptance_stall_launcher; structured intent and diagnostics only, no live host graceful turn end |
| boundaries/host-contract-report.json | 1e04edbb2a7626e40429b59bd9772f434317ae7d4593719116719a06eeaa5615 / 308,227 bytes | installed rc.4 ASAR 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314 / 246,219,346 bytes; timestamp 2026-12-18T22:27:46.645Z; contract facts separate from emitted boundary receipt totals |
| receipts/EV-BOUND-F04.json | ce8955685e338fecb64d33901aeb8dacd99bbb7cb4694b7d8154afe50e94b339 / 63,545 bytes | emitted controlled-boundary receipt; comparison result match; predicateResults all true (32) |
| receipts/EV-BOUND-F05.json | bf3d85674bf96d62edc6eb76e017a0c7eb7a884ecbcae0b6c163098ec523b08f / 38,115 bytes | emitted controlled-boundary receipt; comparison result match; predicateResults all true (18) |
| receipts/EV-BOUND-F07.json | 11a6276811c2836c0d233f004b0b1476c7e1e642a86f925fcadde9045ce1e337 / 98,073 bytes | emitted controlled-boundary receipt; comparison result match; predicateResults all true (25) |
| receipts/EV-BOUND-D08.json | b29b8fbb898707753004680c905464ae3eebee7606bbfe7f12fc3408accf7aae / 29,395 bytes | emitted controlled-boundary receipt; comparison result match; predicateResults all true (11) |
| receipts/EV-BOUND-EVIDENCE.json | 7555fea091cfb38f4f6b6b8ad72f3ef78cedbde3d80fbbc3b03541d8ff86601c / 34,607 bytes | emitted controlled-boundary receipt; comparison result match; predicateResults all true (10) |
| receipts/EV-AF01-ORIGINAL.json | 3d730f28d66c4e067a808e0be7a3622d8a098123235d0bd817befe1c1cafeb94 / 15,984 bytes | additive forge-readiness original/retry lineage; explicit absent observation after corrected bounded wait, not a parity defect |
| receipts/EV-AF01-RETRY.json | cc3bd59598567202d49e0bdb047d9c0f5cfadaf3edd3c549c986840fb954439b / 17,483 bytes | additive forge-readiness original/retry lineage; explicit absent observation after corrected bounded wait, not a parity defect |

The seven additive receipts are owned boundary artifacts without the core baseline.hostArtifact field; the final manifest and all 68 owned plus both runtime-witness receipts bind the installed host and final source. The nested runtime inventory is 10 files, 1,398,069 bytes, digest 329b235e7b24d3747aac96a34843a7c97dfac227c82ae8ca1c8e32eb12162559. The 41-object archive is verified read-only mode 0444 with object hashes matching names and all 75 receipt references mapped to archived scripts. The final L8 recorder is pinned at SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975.

The excluded claims sidecar docs/review/dsh-parity-remediation-2026-12-17/claims/claim-corrections.json was measured at generation time: SHA-256 b329756755f5749f2cbb63950f2a3cb17a4ed1e9ba841111315ae65f7d4c1e52, bytes 136072, plan revision 27, completeness complete, generated 2026-12-18T22:43:51.357Z. It is supplementary excluded reporting only, never an oracle, tracked truth or closure evidenceRef, and contributes no official proof or verdict upgrade.

### 2.1 Installed host and pinned oracle identity

The installed DeepSeek Harness is 0.3.0-rc.4 at /Applications/DeepSeek Harness.app. Its read-only ASAR is 246,219,346 bytes with SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314; the installed CLI artifact is 699 bytes with SHA-256 40b68f325593278f02a6e8192a2426636fe71123e4baf531daa6cedcfc5979cb. Final evidence host version is 0.3.0-rc.4, framework pact_harness 0.11.1, adapter @pact-harness/dsh 0.12.0. The pinned upstream oracle is PACT 4.9.5 at vendor commit edfea49920a29789717c31c856e79e591fe76ab4 with hooks manifest SHA-256 de07243a95790ed87bcb5a8d71532bd9126c3bee4a07db297dcf439405ce8b57. The frozen analysis oracle was not modified.

### 2.2 Evidence findings and provenance truth

- **FCA-SCHEMA-01 / AF-02 — closed_fixed.** The versioned evidence generator emits explicit null or predecessor supersedes, actual scratch cwd, complete forwarded environment whitelist and literal scope statements. Final R23 audit: pass/audit_pass true, schema errors 0, errors/warnings empty, warningCount 0, warningsDispositioned true, 75 receipts audited, 74 match plus one honestly measured divergence EV-L8-016 at 30/32 raw checks, never normalized or verdict-upgraded. The historical IVR receipts were not rewritten.
- **AF-01 — closed_fixed.** Forge readiness failure came from probe logic and asynchronous invocation, not product parity: the original attempt record is preserved and the corrected retry explicitly records a typed absent/not-applicable observation with bounded wait and lineage. Both additive receipts are audited.
- **AF-03 — closed_verified_not_a_defect.** Only one of 75 receipts, old IVR-L6-007, used existing_test_result as corroboration. No accepted verdict depends on it: dependency count is zero, with fresh observation carrying the evidence. Classification is retained without pretending it was fresh.
- **AF-04 — closed_verified_not_a_defect.** Of 64 raw equivalent rows, 60 equivalent values derive as 26 canonical observations plus 34 raw passthroughs; raw and canonical are not double-counted as independent product proof.
- **AF-05 — closed_verified_not_a_defect.** Eight receipts carry intentional divergence rationales already dispositioned in dispositions.json. They are not accidental mismatches or grounds to rewrite receipts.
- **AF-06 — closed_verified_not_a_defect.** Nonzero exits in four receipts are expected negative probes, not suite failures; actual outcome is recorded and dispositioned.
- **VERIFY-B-L8-PROVENANCE-01 — closed_fixed; historical byte loss recorded as EXT-EVIDENCE external limit.** The archive now retains every executed script revision content-addressed read-only before use; final R23 audit verifies 41 objects and pins all receipts. Earlier revision bytes declared by nine old receipts are not invented: four unique hashes are absent from the new archive, six rev1 bytes exist only as frozen historical references outside the new archive, and three intermediate hashes are unretained. Five historical EBDM rows TASK-01, TASK-02, LIF-01, LIF-02 and LIF-03 carry the caveat; zero old verdicts are upgraded. New receipts pin retained bytes only.

## 3. Final verification ledger

### 3.1 Author fresh hermetic targeted runs on frozen source

Environment: fresh scratch root /tmp/pact-r23-author-BfiuLL with HOME, PACT_HOME, DSH_HOME and TMPDIR isolated beneath it, CLAUDE_CONFIG_DIR unset, PYTHONDONTWRITEBYTECODE=1, PYTHONPATH set to the worktree python/src and worktree root, PACT_PLUGIN_ROOT pointed at the pinned vendored plugin. Python groups used python3 -B -m pytest -q -p no:cacheprovider from the worktree root. Node ran from adapters/dsh with clean scratch environment using node --test over test/*.test.js (28 final files). All author commands exited 0.

| Author targeted group | Result on frozen source | Exit |
| --- | --- | --- |
| P_CONTRACT: contract directives/events, decode, engine, turn-stop decoder/engine, DSH adapter/legacy frame, worker capability | 203 passed, 1 warning in 5.05s | 0 |
| P_STATE: project-memory resolver, worker private state/identity, doctor GitHub, event coverage | 138 passed, 1 warning in 31.15s | 0 |
| P_CATALOG_EVIDENCE: tool catalog and parity evidence | 217 passed, 1 warning in 146.61s (0:02:26) | 0 |
| P_BOUNDARIES: parity boundary proofs | 14 passed, 1 warning in 49.65s | 0 |
| P_RUNTIME: parity runtime witnesses | 69 passed, 1 warning in 45.19s | 0 |
| P_DOCS: docs claims, claim matrix, gate matrix, unsupported docs, tier declarations, evidence ledger | 138 passed, 1 warning in 5.39s | 0 |
| Complete Node test/*.test.js | tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709 | 0 |

Author totals: 779 passed Python tests across the six targeted groups (203+138+217+14+69+138) and 524 passed Node tests. Each Python group reported one unrelated third-party deprecation warning; no skip occurred in the author Python targeted groups. Node reported zero failures, cancellations, skips or todo. The worktree installed-parser oracle ran against the real read-only installed rc.4 ASAR in memory; an intentional absent-artifact child fixture reports typed skip only in its nested oracle lanes and is not counted as proof. These are author observations on the frozen source, separate from the Lead measurements below.

### 3.2 Lead final runs on the exact frozen source

| Suite | Measured final result | Log and scratch binding |
| --- | --- | --- |
| Lead final hermetic Node | exit 0; tests 524; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 18153.978166 | /tmp/pact-lead-r23-final-node.log SHA-256 9dd762701beec38996392583ff3689edcb206074e59e1eb9e269ebccf8a93421, 45,679 bytes; scratch /tmp/pact-lead-r23-final-node.MUYrw2 |
| Lead final hermetic full Python | exit 0; 1542 passed; 1 skipped (not counted as a pass); 1 unrelated third-party anyio PytestRemovedIn10 deprecation warning; duration 453.01s (0:07:33) | /tmp/pact-lead-r23-final-py.log SHA-256 f28a13c1b25697d41260abe292216c4d7f060ae941fc29da6d9cd0b3fe94bc25, 3,093 bytes; scratch /tmp/pact-lead-r23-final-py.XNs9p6 |

The Lead reported these final full-suite runs exited 0 on exact frozen tracked HEAD bbaee910c18d324385cd836d1ce56df091cbac52. The author independently rehashed both final logs, checked their byte lengths and confirmed their summary output on disk. No standalone exit-marker file was found in the Lead scratch directories, so exit-0 status is recorded from the Lead final measurement rather than claimed as an independent author observation. These full-suite measurements are Lead-owned and recorded separately from the author targeted groups; durations are not mixed across runners. The single inventory-designated skipped test is not counted or claimed as passed.

### 3.3 Official evidence scope and nonclaims

Official Round-23 evidence is the emitted-and-audited manifest above: F01 801/801 predicates across 27 unique arms; D7 209/209 predicates; boundary receipts F04 32/32, F05 18/18 including two positive attribution controls, F07 25/25, D08 11/11 and EVIDENCE 10/10. All emitted predicates true and all receipt comparisons match except the single honestly measured EV-L8-016 divergence retained. Official counts and eligibility are not enlarged by author tests. In particular there is no dedicated official runtime arm for the later deterministic native pwsh/terminal/AskUserQuestion/TaskCreate/SendMessage/TaskStop projections, installed-parser F07 tests, R21 derived socket-parent/cyclic-leaf corrections, R22 ownership corrections or R23 pin-state Unicode classifier tests. Those rest on landed code, real pinned-hook/worker owned tests, installed-contract static reads, the real pinned Python oracle in deterministic owned JS tests, and deterministic negatives; they do not claim live GUI clicks, native host edits, live LLM steering/obedience or installed-host graceful turn-end capability. Earlier official or candidate generations are superseded and cannot establish current eligibility.

## 4. Closure register — all 41 rows

Each row below is reproduced from the machine JSON with one allowed final status and its registered action IDs. Scope and evidence are stated in before/after terms; no closure row has an open or deferred action.

### F-01 — closed_fixed

**Actions:** A05, A08, A10, A29

**Scope.** Strict installed rc.4 nested foreground Bash/pwsh and affirmative terminal_send success contracts under descriptor-only raw argument/result admission; typed is_interrupt/tool.error mapping in JS events and the Python legacy frame; hook-facing AskUserQuestion whole-bundle consent/answer projection and TaskCreate/SendMessage/TaskStop native-result projections; conservative fail-closed behavior with real pinned-hook and real-worker evidence.

**Closure evidence.** Before normalizer/frame/renderer diverged on success, failure and interrupt shape: a success-looking terminal viewport could be treated as completed, native pwsh success was not normalized through the installed foreground contract, and custom/mixed AskUserQuestion responses could collide with offered labels for pinned hooks. After the final adapter admits only original ordinary plain records with own enumerable string-key data descriptors and dense strict plain arrays where nested snapshots are consumed; accessors are never invoked, and custom prototypes/classes, symbols, non-enumerable properties, proxies and exotic values are refused. Extra own enumerable string-key data fields are allowed and projected as documented, not treated as a universal deep clone. Failure of raw admission cannot impersonate omitted input or mint/consume a token. For native Bash and pwsh, only the strict closed installed foreground-success DTO projects to canonical hook-facing completion: foreground kind, integer exitCode 0, null signal, timedOut:false, aborted:false, finite nonnegative timeoutMs, string cwd, validated plain nested stdout/stderr {text:string,truncated:boolean,optional string spillPath} records, and closed optional sandbox whitelists with kind-specific fields. Native pwsh rejects bash-only remote and unknown or mistyped fields. Synthetic flat legacy {stdout:string,stderr:string,exitCode:0} is accepted only for native Bash without its own kind and never for native pwsh. Malformed, accessor/exotic, mistyped, uncertain, nonforeground, background and promoted values stay wrapped raw. Affirmative native pwsh success retires the real pinned merge_guard_post token; uncertain shapes keep it active. For native terminal_send, the Bash post-hook token is retired only for an affirmative installed foreground DTO (foreground/viewport/waitReason=session_exit/sessionStatus shape with exited status, zero exit, null signal, string viewport and boolean truncated) plus trusted submitted input (explicit own submit:true or no own submit property). Only a trusted own string text derives the Bash command, including submit:false/staged input. Running, inferred-idle, timed-out, stdin-read, nonzero/signaled, malformed, unknown-field, background, promoted and staged submit:false results remain wrapped raw with the token active. The native/model-facing AskUserQuestion result is untouched. The hook-facing projection validates the whole questions+answers bundle: questions and answers must be nonempty plain arrays; every question must be a strict plain record with own nonempty string id and question text, including unanswered/skipped entries; duplicate ids, exact duplicate question text anywhere, malformed/accessor/exotic values or unknown answer ids fail the whole projection to raw {value} with no partial dict, mint or consume. Consumed nested questions/options/option records/answers/selected snapshots are descriptor-only dense ordinary or null-prototype plain records/arrays with exact dense index keys and no symbols, accessors, proxies or exotics. Only multi_select or multiSelect absent or literal false proves single-select; any other value fails closed to hook-facing multiSelect:true; valid snake case projects to camelCase. A raw selected-only click is admitted only for proven single-select, no duplicate offered labels, no custom value and exactly one nonempty selected string. An exact offered string wins; otherwise an unoffered submitted label is normalized to an offered label only when exactly one offered label strips to it under the installed Recommended regex, restoring that original offered label. Zero or multiple matches remain unoffered/ambiguous and tagged. Other selected-bearing answers encode "[PACT selected] " plus retained nonempty strings joined by ", " with a deterministic " [collision N]" suffix, smallest N>=2 avoiding every offered label across the global union from all answered and unanswered questions, if the base equals an offered label. Duplicate offered labels fail closed. A nonblank string custom value is preserved verbatim including surrounding whitespace: custom-only encodes "[PACT custom answer] " + raw custom; mixed encodes "[PACT selected] " + selected.join(", ") + "; [PACT custom answer] " + raw custom. Custom-bearing values never equal an offered label and never mint; neither selected nor custom is skipped. Prototype-named keys remain own data. The real pinned merge_guard_post mints a pure selected click, consumes it, and refuses custom/mixed encodings; this is deterministic hook-facing evidence, not live UI clicking. Final hook-facing result projections for native TaskCreate/team_task_create, SendMessage/send_message and TaskStop/stop_agent preserve the pinned lifecycle contract: a fresh strict closed {task:{...}} view with own nonempty trimmed id, safe integer revision>=0, string subject/description, valid status, strict plain string arrays blockedBy/writeScopes/writeScopeWarnings, boolean ready and optional string owner, with no fabricated metadata/timestamps/statusChange; malformed or extra fields wrap raw. TaskUpdate deliberately stays raw-wrapped so the pinned task_lifecycle_gate reads disk metadata and can inject its advisory without overwriting agent_handoff metadata. Native send_message removes forged raw "to" and adopts a nonblank native agent as hook-facing "to"; native stop_agent removes forged raw task_id/shell_id and adopts trimmed nonblank native agent as "task_id"; raw arguments remain untouched and malformed values project nothing. Real pinned-worker tests cover journaling task_created and the missing-handoff advisory. EV-RUNTIME-F01-ARMS is schemaVersion2 on the exact final source: comparison result match, 801/801 predicates true across 27 unique arms, all 27 matched pinned-hook expectations, including 5 affirmative and 24 negative/uncertain controls. EV-BOUND-EVIDENCE/F07 corroborate adjacent boundaries. The official matrix is not relabeled as adding dedicated pwsh, custom-answer, native projection or live interactive UI arms; those later consent/projection repairs rest on landed code and owned deterministic real-pinned-hook/worker tests. The core F01 normalization/consent/projection contract is unchanged by later Rounds 8-21. Round-17 additive origin attribution tightens only validated turn_stop guidance policy under F-05. Final source and receipts are bound by the audited manifest and codeBinding.

### F-02 — closed_fixed

**Actions:** A11, A12, A29

**Scope.** Deterministic pre-execute inject/notify renderer, refusal-safe delivery, and visible refusal of the unrepresentable composite task write.

**Closure evidence.** Before admitted inject/notify intents were dropped or could not be delivered and normalized coordination limits were under-documented. After pure/real-wire tests prove ordered once-only inject, notify warn-only, refusal suppression, absent/failing sink diagnostics, and no-mutation composite warning; D6 docs reconciled.

### F-03 — closed_fixed

**Actions:** A06

**Scope.** Native Skill hook-alias argument mapping for the two pinned pin-marker writer commands, derived only from the native args.name and never from forged hook-facing properties.

**Closure evidence.** Before native pact-pin-memory/pact-prune-memory names did not reach tool_input.skill. After only those own native args.name values map to pinned PACT:pin-memory/PACT:prune-memory; any client-supplied skill property is removed as untrusted, unrelated names/types are negative controls, and the real pinned pin_marker_writer oracle matches.

### F-04 — closed_fixed

**Actions:** A13, A28

**Scope.** Adapter-owned turn-stopping derivation and delivery: caught optional jobs resolution through jobsServiceOf(ctx), installed JobView kind/status projection without mutating raw host values, caller-owned active filtering and guarded lead steering, visible unavailable diagnostics, shadow suppression; host service availability is separately EXT-F04.

**Closure evidence.** Before genuine turn-stopping payloads lacked effective jobs derivation and steering safeguards. After jobsServiceOf(ctx) uses caught ctx.get("jobs") with caught plain-object fallback, validates service.list and bounds invocation; hookFacingJobKind/hookFacingJobStatus project only installed rc.4 producer kinds bash/pwsh/pty-send to hook shell and workflow to workflow, with installed active stopping projected to hook-facing running without mutating raw JobView. Mapped bash/pwsh/pty-send and genuine upstream shell in raw running are lead-countable; installed workflow-only never triggers lead steering; unknown raw kinds/statuses remain raw and uncounted, not excluded. Terminal completed/killed/failed and foreign/unowned entries are excluded. Host session_crons are preserved if supplied and never synthesized. Enforced block guards one steer per turn and shadow never steers. EV-BOUND-F04 records 32/32 controlled installed-shaped predicates including stopping→running projection, workflow-only non-steering and single-steer controls. Live PACT plugin ctx reachability and live LLM steering remain the separate EXT-F04 non-claims. Timing controls await worker.start before measurement so cold worker startup is excluded from per-emit elapsed values; this final receipt records adapterJobsListTimeoutMs 1000, coldStartupIncludedInElapsedMs false and liveHostTimingMeasured false. Its fixture timing numbers are controlled diagnostics, not installed-host runtime measurements.

### EXT-F04 — closed_documented_external_limit

**Actions:** A13, A28

**Scope.** Installed DSH exposes the optional dsh-jobs registry API, but this evidence did not observe live PACT plugin context reachability or live LLM steering; that scope is explicitly not claimed.

**Closure evidence.** Fresh read-only installed ASAR type/API evidence and the controlled real-adapter-wire plus real pinned-worker EV-BOUND-F04 receipt (32/32 predicates) prove the adapter handles the service contract: installed bash/pwsh/pty-send active and stopping shapes reach the pinned lead guard and steer once, workflow-only maps to workflow without lead steering, unknown/upstream raw controls stay uncounted, terminal/foreign/unowned are excluded, and absent/throwing/rejecting/invalid/hanging service yields visible JOBS_SERVICE_UNAVAILABLE without fabricated empty success. The fixtures are installed-shaped controlled services, not the live PACT runtime registry; live PACT plugin ctx service reachability and live LLM steering were not observed and are explicitly not claimed. This is a scoped external service-availability boundary, not an unfixed adapter defect.

### F-05 — closed_fixed

**Actions:** A01, A02, A03, A04, A11, A14, A29

**Scope.** Strict versioned turn_stop contract/decoding/folding/negotiation and honest enforced strict-deny diagnostic whose bounded reason carries stop guidance; host graceful-end inability is separately EXT-F05. Final Round-17 additive origin attribution: validated optional gate naming the emitting hook on v2 turn_stop, honored only when that origin gate mode is enforce; shadow, off and unattributed/missing-origin intent never authorizes stop guidance or suppresses enforced steering.

**Closure evidence.** Before top-level continue=false/stopReason was ignored and no typed stop intent crossed phases. After v2 carries only validated turn_stop, capability skew fails explicitly, and EV-RUNTIME-D7-CALLS real pinned calls 1-2 return next, 3-4 deny without stop, 5-6 deny plus v2 turn_stop; enforce emits only strict deny whose bounded reason carries PACT_TURN_STOP_GUIDANCE; shadow emits non-enforcing structured shadowed diagnostic intent only, with no model-facing stop guidance or steering. Controlled receipts prove emitted payloads, not receipt or obedience by a live model/user. EV-BOUND-F05 controlled synthetic canonical inputs through the real wire and pinned worker independently exercise the boundary. Round-17 closes origin-attribution ambiguity. An optional additive gate names the actual emitting hook on validated v2 turn_stop only. Gate absent or null is legacy wire-valid but unattributed: no authority, guidance or steering suppression. A present gate must be a nonblank string of at most 200 Unicode code points (astral characters count once); non-string, empty, whitespace-only or overlong rejects the whole envelope. Python and JS contracts mirror keyword-only validation. decisions.js turnStopOf returns only {continue:false,stopReason,gate:string|null}; turnStopAttribution relies only on the validated stop directive own gate, never inferred from meta.hook, a deny/block rule or fallback text. The decoder stamps the actual registered emitting hook as gate on every decoded v2 stop including generated missing-reason fallback; the engine fold retains the first winning stop directive and its own gate, and a later authored stop replacing a fallback carries that winning hook gate. Version-1 wire bytes are unchanged and cannot carry turn_stop; legacy unattributed v2 bytes are unchanged. Current output emits the additive gate and old JS consumers reject it fail-closed without inventing a handshake. Pre-execute policy is per-origin: an enforced origin appends bounded PACT_TURN_STOP_GUIDANCE once only to an existing enforced strict deny and logs turn_stop_requested shadowed:false, never fabricating deny or guidance when no enforced deny exists. A shadow origin logs structured requested shadowed:true only, never guides an enforced deny or alters unrelated enforced decisions. Off is silent. Missing origin logs distinct bounded turn_stop_unattributed gate:null with no guidance or suppression. In agent/turn-stopping, an enforced origin logs shadowed:false hostAlreadyStopping:true and suppresses steering; a shadow origin logs shadowed:true hostAlreadyStopping:true then continues existing block policy; unattributed legacy logs then continues block policy; off is silent. Existing block/loop/sink behavior is otherwise retained. Final EV-RUNTIME-D7-CALLS is schemaVersion2 on the exact final source: 209/209 predicates, match, enforce calls 1-2 next, 3-4 deny, 5-6 deny plus validated origin gate acceptance_stall_launcher and bounded stop-now guidance; shadow returns next all six while logging structured attributed intent at calls 5-6; it also rejects missing/null/blank/overlong/nonstring/wrong-origin or cross-mode-differing gates. This is structured intent and diagnostic guidance only. acceptance_stall_launcher stays shadow, blocked and ineligible; no installed live host/model gracefully ended. Controlled EV-BOUND-F05 and host-contract report are rc.4-shaped direct-emit fixtures, not a live host invocation.

### EXT-F05 — closed_documented_external_limit

**Actions:** A14, A28

**Scope.** Installed DSH PreToolDecision is allow/deny/cancel/ask only; deny is a failed result and concludeTurn exists only on successful tool results, so pre-execute denial cannot gracefully force turn end. The adapter returns an honest strict deny whose bounded reason carries guidance telling the model/caller to stop and never injects unsupported host fields; this is not a claim that a live model/user received or obeyed that guidance.

**Closure evidence.** Fresh installed host-contract proof and real-worker EV-RUNTIME-D7-CALLS/EV-BOUND-F05 receipts demonstrate the honest adapter boundary: PACT_TURN_STOP_GUIDANCE is carried in the strict deny reason; automatic host turn termination is neither claimed nor available at this boundary. EV-BOUND-F05 uses controlled synthetic direct-emit canonical inputs through the real wire and pinned worker, not a live installed-host invocation (liveInstalledHostInvocation false); calls 1–4 include incidental bootstrap_gate co-denials and are not claimed allowed. EV-RUNTIME-D7-CALLS separately proves real pinned calls 1–2 allowed and 3–4 denied only, calls 5–6 strict deny carrying structured turn_stop intent and bounded guidance. Receipt of that guidance by a live model/user and obedience are not measured. Shadow mode records structured non-enforcing diagnostic intent only and never steers. Round-17 origin attribution changes who may attach guidance or suppress steering, not the installed host graceful-end boundary: D7 and acceptance_stall_launcher remain shadow/blocked/ineligible, and receipt or obedience by a live model is not claimed.

### F-06 — closed_fixed

**Actions:** A08, A09

**Scope.** Installed-authoritative ralph/workflow event projections and catalog rows use their own raw tool identity and channel gated by native_dispatch; no DSH-native Agent exposure or canonical dispatch identity is asserted.

**Closure evidence.** Before projections/catalog identity claimed canonical Agent mapping. After events.js authoritative installed projections, catalog validator and tests assert own-name gated raw tool channels, runtime/event/catalog equality and snapshot preservation; negative controls prevent silent Agent-identity or exposure drift.

### F-07 — closed_fixed

**Actions:** A07, A09, A28

**Scope.** Explicit runtime-validated catalog aliases apply_patch/pwsh/str_replace_editor and strict installed-only apply_patch DTO tracking under descriptor-only raw argument admission, via a conservative canonical single-file Add/Update recognizer with at most one anchored End of File marker per hunk; repeated EOF markers yield a whole-patch malformed_patch limitation with bounded targetCount and no target. No partial selection on multi-target/move/delete/ambiguous/unsupported patches; pinned single-path hook boundary is separately EXT-F07.

**Closure evidence.** Before apply_patch was uncataloged and could bypass pinned tracking or forge hook fields. After only original trustable ordinary plain records with own enumerable string-key data descriptors are inspected; accessors are never invoked, and proxies/custom prototypes/classes/symbols/non-enumerables/exotics or malformed arguments are treated as empty without impersonation. Only the installed native DTO with own keys input/sandbox_permissions/justification is admitted; any conflicting key including legacy patch or forged file_path returns limited conflicting_native_fields with zero targets before input is read. The conservative canonical subset recognizes exactly one unambiguous Add File or Update File target with required header spaces, LF/CRLF, Unicode White_Space trailing header trim, valid hunk/content markers and anchored EOF placement; extra path whitespace remains path, unsupported variants are deliberate conservative false negatives, and synthetic legacy {patch} is never accepted. The final recognizer closes the repeated-EOF defect: each hunk admits at most one End of File anchor, repeated EOF after an already-anchored hunk (plain, spaced or blank-line separated) limits the whole patch as malformed_patch with bounded targetCount and no own file_path or partial target, while valid single-EOF and canonical controls remain admitted. On the admitted single plan only, the exact path maps to hook file_path and reaches the real pinned tracker in EV-BOUND-F07 controls (25/25 predicates). Multi/move/rename/copy/delete/conflict/malformed/repeated-EOF inputs warn PATCH_TRACKING_LIMITED; under enforce the adapter refuses with strict deny and repair guidance before worker/ask/next, while shadow/off only emits honest mode-labelled warning with raw args unchanged and no partial path or fabricated enforcement. The final source includes the test-only installed-parser oracle adapters/dsh/test/apply_patch_oracle.test.js. The observed read-only installed oracle reports the read-only installed rc.4 ASAR (246219346 bytes, SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314), dsh-fs-patch 0.3.0-rc.4, parser entry dsh/node_modules/@deepseek-ai/dsh-fs-patch/lib/index.js SHA-256 c70df243ca6524ef1f2209736a4c1b4609b683f35ff6f031d35c22397379ca8a, read in memory without extraction or writes. Deterministic generated corpus totals: 316 inputs, 150 adapter-admitted singles, 303 installed-parser accepted, 150 oracle single-target agreements, 153 conservative adapter false negatives accepted by the installed parser, and 13 inputs limited or rejected by both. The repeated-EOF family has 3 inputs, 0 adapter-admitted singles and 0 installed-parser accepted, so both reject. Every adapter-admitted single was accepted by the installed parser for the same target; this is one-sided soundness on the deterministic corpus, not a full grammar or adversarial proof, native host edit, enforcement path or verdict promotion. An explicit absent-artifact control reports typed skips only in its nested real-oracle lanes while static observed snapshot and fixture controls still run.

### EXT-F07 — closed_documented_external_limit

**Actions:** A07, A28

**Scope.** Pinned v4.9.5 track_files.py/file_tracker.py accept only one hook-facing file_path per call; multi-target, move/rename and delete tracking cannot be fully represented through that pinned single-path hook.

**Closure evidence.** Fresh pinned source hashes and real-worker EV-BOUND-F07 controls prove the single path tracks correctly and every ambiguous/multi/move/delete case emits PATCH_TRACKING_LIMITED, leaves native args untouched and tracks no partial path. This is an explicit pinned-hook limit, not an unfixed normalization defect.

### F-08 — closed_fixed

**Actions:** A16, A17, A18

**Scope.** Serialized lead session.start project-memory ownership guard using the pinned resolver/baseline contract, canonical lock-target identity, private locks, conservative owner liveness from process evidence plus own journal/final lifecycle events across confined bounded discovery, independent pinned project-slug and baseline derivation, validation rather than trust of resolver claims, pinned-parser baseline recomputation from the final document, byte-exact block preservation, atomic readback/restore diagnostics, coherent baseline and manual-only unresolved orphan-reclaim handling. Python pinned-baseline resolver confinement with both normalized lexical and canonical-resolved strict-descendant checks and OS symlink-loop detection before returning a baseline path. Round-21 adds deterministic typed refusal of a cyclic pinned session-directory leaf while preserving a distinct diagnosis for non-loop pinned-derivation RuntimeErrors. Round-22 records the reserved-looking session-id sanitization ruling F-ARCH-R21-01 as verified not a defect, with deterministic sanitized-leaf and dotted-baseline-cycle tests and no production resolver change. Round-23 corrects inaccurate Round-22 resolver documentation truth without changing production code: negative cyclic cases return typed pathless ERROR_MISMATCH while the separate valid positive resolution returns status ok and ok true with baselinePath at the existing dotted claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json. Round-23 also fixes the bounded S1 JavaScript pin-state classifier for HTML type-1 tokens against the real pinned Python oracle.

**Closure evidence.** Before unguarded session_init could overwrite a shared project CLAUDE.md or a foreign live PACT owner block. After pinned resolver RPC and independent trusted-scope derivation, canonicalizeLockTarget resolves only real regular non-symlink existing targets or real existing ancestors plus safe missing tails and refuses unsafe targets before artifacts; alias and canonical spellings share one canonical lock key and exact stored-target comparison (legacy mixed-version alias-hash locks are not followed or double-locked). The guard independently derives the pinned project slug and baseline replacement rules; resolver path/base/baseline claims are assertions validated against that independent derivation, never authority, so forged claims cannot overwrite documents, artifacts or baseline. Private cross-process lock causal tests, live/unknown/dead-owner branches, symlink/user-global refusal, independent-project separation, confined bounded same-uid discovery, pinned baseline and real separate-process contention/merge/readback tests prove preservation or visible fail-closed refusal. Baseline path/base/hash/count/state are recomputed from the final merged document with pinned-parser parity and honest found/no_markers/not_found classification, never stale prior counts. An unresolved orphan-reclaim guard fails closed with a bounded single-line LOCK_TIMEOUT diagnostic (kind reclaim_guard_present, automaticRecovery false) and manual operator instructions: verify no active reclaimer, remove the leftover guard, then retry. The adapter never automatically deletes that guard or steals an unresolved dead-owner lock. When the guard is unavailable the lead ownership-mutating session-start hook is skipped with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE, preserving the original fail-closed code and reason. Disclosed fixed-item caveat: the lock serializes cooperative PACT startups and cannot prevent a non-cooperative external writer racing the narrow merge/write window; a legacy alias-owned lock can remain. Round-19 Python resolver hardening returns only the canonical physical baseline after two independent checks: the normpath baseline is strictly below the raw stateRoot, and resolved(strict=False) baseline is strictly below resolved stateRoot; symlink-aliased state roots remain accepted only where confinement permits, preserving raw request echo and pinned sessionDir spelling/target. Round-20 adds real OS symlink-loop detection with os.path.realpath(path, strict=True) after lexical strict-descendant validation and before lenient resolution, for the state root before the public isdir availability gate and for the pinned baseline. A real cyclic baseline symlink ELOOP raises typed ERROR_MISMATCH resolver_mismatch before any baselinePath; a cyclic pinned sessionDir RuntimeError caused by a symlink loop maps to that baseline mismatch while unrelated RuntimeErrors keep their distinct pinned-derivation diagnostic. Confinement remains point-in-time: no openat2, fd-relative handle pin, TOCTOU-free, existence or creation guarantee is claimed. Owned resolver/guard tests passed on the final source. Round-21 extends loop refusal to a cyclic pinned session-directory leaf beneath <stateRoot>/pact-sessions/<safe_slug>/<safe_session>, including self and multi-step cycles. The adapter receives a typed, pathless ERROR_MISMATCH resolver_mismatch with the stable pinned-session symlink-loop diagnostic and no baselinePath or state/tree mutation. On a pinned-derivation RuntimeError the adapter probes baseline/parent then the pinned candidate using the pinned sanitization rules only to identify the looping component, never by matching exception text: a baseline/parent loop retains the baseline diagnosis, a cyclic session leaf yields the session diagnosis, and a valid sibling baseline still resolves when only the session leaf loops. Non-loop RuntimeError (including a platform-normalized loop not attributable to a real probed loop) retains the distinct generic pinned-derivation diagnostic; other canonicalization errors keep prior handling. This metadata-only path check is point-in-time, with no openat2, handle pin or path-absence guarantee. Owned resolver/guard tests passed on the final frozen source. Round-22 Round-21 architectural follow-up F-ARCH-R21-01 is verified not a defect and makes no production resolver change. The pinned resolver sanitizes every character outside [A-Za-z0-9_-] to underscore; a raw dotted id such as claude-md-baseline.json therefore names the distinct public session leaf claude-md-baseline_json and cannot name the dotted claude-md-baseline.json baseline file. A self or multi-step loop on the dotted baseline with a reserved-looking raw id truthfully reports the baseline-loop diagnosis; a loop at the sanitized underscore session leaf reports the dedicated pinned-session symlink-loop diagnosis even when the raw id contains dots. Added tests cover reserved-looking raw ids sanitized away from baseline leaf, sanitized session leaf self and multi-step cycles, and valid baseline resolution to a distinct sanitized leaf. Typed pathless ERROR_MISMATCH resolver_mismatch without baselinePath or state/tree mutation is retained. The original immutable Round-21 architectural review is untouched; the Lead-approved excluded addendum reviews/final-peer-review-r21-architect-lead-correction.md records the ruling without upgrading any frozen verdict or status. It is supplementary prose only, never evidence, an oracle or a closure evidenceRef. Round-23 corrects the inaccurate Round-22 pinned-session resolver documentation truth; resolver production code is unchanged and the tests were always correct. The earlier Round-22 universal statement that all the new resolver tests were pathless typed errors is withdrawn. Cyclic negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. Separately, the valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the existing resolved dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it creates nothing and leaves the tree and state unchanged. Round-22 product behavior and the F-ARCH-R21-01 verified-not-defect ruling remain landed and govern current socket-parent and pinned-session-leaf classification. Round-23 fixes the bounded S1 JavaScript pin-state classifier defect in adapters/dsh/lib/project-memory-guard.js bestEffortPinState. The old JS matched HTML type-1 block tokens with ECMAScript /iu, which does not follow the pinned Python shared.claude_md_markers._HTML_BLOCKS re.I non-ASCII literal folds. The measured counterexample opening <scrİpt> (U+0130) made the pinned oracle report found with count 2 while old JS returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. Only MARKDOWN_HTML_BLOCKS type-1 start/end recognition for the four tokens script, pre, style and textarea changed, replacing /iu with explicit flag-free character classes derived from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and internal helper k/K with U+212A although those four tokens do not use k. The generic helper and token list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. This claims no universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured literals; there is no installed-host patch, no receipts-production change and no gate verdict, parity verdict or promotion change. Round-23 adds JavaScript tests only in adapters/dsh/test/project_memory_guard.test.js: the existing real pinned-oracle differential is extended with 10 named Unicode type-1 cases; a token matrix covers 228 documents, namely 60 distinct positive variants plus 168 negative fold controls with fixed independently derived verdicts cross-checked against the real pinned Python oracle; and a deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases verified against that oracle. The dated pre-freeze owner/Lead candidate observations (targeted two-file 43 passed and candidate Node 524 passed) are not official evidence, predicates, eligibility, permanent counts or final-suite results. The final author fresh Round-23 complete clean-environment Node run over 28 test files exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709. No dedicated official runtime arm was added for this fix: final R23 official F01 remains 801/801 predicates across all 27 matched arms and D7 remains 209/209. Final official Round-23 evidence is bound to this exact frozen source and supersedes all earlier official generations; its receipts show F01 801 predicates across 27 arms and D7 209 predicates, with no dedicated arm for the new deterministic JS classifier cases. Author fresh Round-23 P_STATE on this frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 exited 0: 138 passed, 1 warning in 31.15s, including test_project_memory_resolver.py; the fresh complete Node result including project_memory_guard.test.js is recorded above. F-TR-01 remains controlling: promotion eligibility is human-maintained static governance metadata bound by docs/tests, never computed by audit_receipts or generic gate/audit checks, and only the final emitted-and-audited R23 receipt on the exact frozen tree justifies the current eligible:true declaration.

### F-09 — closed_fixed

**Actions:** A19

**Scope.** Task-state confinement and no-follow regular-file verification across reads, writes, removals and derived block addresses. Final bounded canonical task-mirror ids/dependency refs, trimmed-id canonical paths and compact unpredictable exclusive temporary names when ordinary atomic-write temp names exceed filesystem limits.

**Closure evidence.** Before symlinked leaves/parents could escape task state or touch outside victims. After state_paths/tasks use owned no-follow/fstat containment and scoped removals; tests cover outside/inside leaf, parent, dangling/nonregular, root alias, victim preservation and derivedBlocks sibling blocking. Later adapter-support hardening retains original confinement guarantees. Round 16 normalizes task ids by trimming at every public boundary so padded forms map to one canonical filename and never create padded paths; invalid/non-string ids fail closed without side effects. Forge-readiness persistence uses hardened private same-UID directory repair/validation and atomic O_EXCL|O_NOFOLLOW owned-leaf writes with fsync and rename; symlink/foreign components fail typed without fabricating a record, and stale temp cleanup is confined to regular same-UID files in the verified private directory older than one hour. Git remote section/key parsing is case-insensitive while exact origin subsection preference is retained. Round 17 bounds canonical task-mirror ids to at most 250 trimmed safe characters at every public boundary; canonical writes use the trimmed id for both path and payload. Dependency refs retain only valid canonical ids in original order including duplicates and drop invalid/non-string/overlong entries without coercion; inverse blocks derive only valid sibling refs. Canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched; invalid reads remain {}, removals quiet, absent claims no-op and invalid nonempty claims throw. State_paths atomic writes retain predictable temporary names only while the component fits and otherwise shorten only the temporary name to a hidden compact 128-bit-random same-directory name, leaving target and returned path unchanged. The same O_EXCL|O_NOFOLLOW owned regular same-UID leaf, mode 0600, fsync and rename checks apply; compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing/deleting the existing entry. Explicit legacy temporarySuffix slash/backslash/NUL rejection is unchanged. These are adapter-support hardening changes, not installed-host patches or gate/promotion changes. Round-20 adapter atomic state publication hardening preflights the existing destination leaf before owned temporary creation and checks the leaf again after fsync and close: after symlink refusal it requires a regular file, and a non-regular leaf raises typed STATE_PATH_UNSAFE with the canonical target without chmod, replacement or a persistent directory; only its owned temporary is cleaned. At rename publication only a native rename error whose code is EISDIR is normalized to that typed STATE_PATH_UNSAFE message and canonical target with the original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping. Existing compact collision-safe temporary names, O_EXCL/O_NOFOLLOW, same-owner mode 0600, fsync, explicit legacy temporarySuffix behavior and narrow cleanup remain. This is a point-in-time guard without a pinned directory handle; same-UID substitution can still fail typed on the host and is neither prevented nor rolled back. These are adapter-support hardening changes, not installed-host patches or gate/promotion changes.

### F-10 — closed_fixed

**Actions:** A21

**Scope.** Private worker socket-parent/socket/identity state permissions with strict validation for operator/configured paths, bounded opt-in adapter-owned derived socket-parent handling without repairing existing broad or foreign nodes, and symlink/foreign-node validation in both JS and Python. Deterministic typed refusal before creation/spawn for overlong AF_UNIX socket paths, with shorter-home guidance and no insecure fallback. Round-22 clarifies adapter-owned ownership validation: existing non-final ancestors may belong to current uid or root, foreign ancestors are refused before creating state/private directories, and the final existing state root must be current-user owned. Round-23 retains this ownership validation unchanged; its only product change is the bounded JS pin-state Unicode classifier correction.

**Closure evidence.** Before umask-dependent 0755/0777 socket parents and 0644/0666 identity writes were too broad. After mode-0700 creation, mode-0600 sockets, mode-0600 identity fd writes, fsync and atomic replace cover permissive and zero umasks. Operator-facing strictness is explicit: a supplied non-null JS options.socketPath is configured for every generation and an existing parent must be a real owned exact-0700 directory or STATE_PATH_UNSAFE is raised without chmod; Python serve defaults strict_parent=True, catches PrivateDirError at the CLI and returns EXIT_PROBLEM without repairing broader/restrictive modes; missing configured parents are still created 0700. Before Round-21, adapter-owned derived parents used legacy repair defaults for owned broader parents while rejecting symlink/foreign nodes; those defaults remain only for unopted low-level callers, never for the new adapter-owned derived mode. Concurrent starts preserve modes and test coverage includes strict refusal, repair-default compatibility and CLI propagation. Same-uid path-based TOCTOU is a disclosed caveat of this fixed mode/owner validation, not claimed fd-relative atomic protection. Round-8 adds N-01: preparePrivateSocketPath preflights the resolved socket path in UTF-8 bytes before any directory creation, chmod or worker spawn. It exports WORKER_SOCKET_PATH_TOO_LONG and WorkerSocketPathError; the macOS limit is 103 bytes (104-byte sockaddr buffer including NUL), Linux is conservatively bounded from the platform rule at 107 bytes (108 buffer), other platforms at 103, with actual/permitted byte counts and guidance to shorten stateRoot or socketPath. The refusal is typed and nonretryable, HarnessWorker preserves it through start failure, retryStale does not retry it, and no insecure path relocation or fallback is attempted. The Linux bound is derived from the kernel rule and was not host-probed on macOS; worker_socket_path.test.js deterministically exercises the refusal. Round-21 adds the adapter-owned HarnessWorker derived socket-parent mode. preparePrivateSocketPath(socketPath,stateRoot,{configured,adapterOwned}) uses mutually exclusive flags; explicit configured socket paths, direct/default CLI without opt-in and unopted helpers retain their prior strict or legacy contracts without alias allowance. adapterOwned requires a stateRoot string or String object, raw absolute parent equal to path.resolve(String(stateRoot))/pact-harness and a derived dsh-<pid>-<counter>.sock leaf. It resolves an operator state-root alias to its physical root, refuses a filesystem anchor, and requires the canonical pact-harness parent to be a real same-UID exact-0700 directory or creates only missing directories 0700 beneath the resolved prefix. It never chmods or repairs an existing broad, foreign, restrictive, symlinked or mismatched leaf; canonical parent equality with both the expected parent and observed raw-parent realpath is required. It returns the raw absolute alias spelling so a short operator symlink alias can start a real worker within AF_UNIX limits. Existing below-root symlinked parents remain typed StatePathError MIRROR_SYMLINKED_COMPONENT; unsafe existing leaves raise typed StatePathError STATE_PATH_UNSAFE without victim mutation. HarnessWorker passes the hidden optional --adapter-state-root only for this opt-in default. warm.serve(strict_parent=True,adapter_state_root=...) validates before hooks import and revalidates after tree pin before unlink/bind, requiring the same canonical parent; write_identity_record(adapter_state_root=...,expected_parent=validated_parent) revalidates before payload and again before dead-record pruning or temporary creation. Raw spelling is retained for bind, identity and cleanup. The check is point-in-time canonical-pathname validation for cooperating same-UID agents, not inode/dir-handle identity, openat2 atomicity or privilege separation; a concurrent same-UID rename between validation and bind/write cannot be prevented and is disclosed. Round-22 refines adapter-owned ownership validation for both JS and Python. In adapters/dsh/lib/state_paths.js, new sameUidOrRoot(stat) accepts existing non-final platform ancestors owned by the current user or uid 0, such as root-owned /private/tmp, while foreign existing ancestors are refused before any state/private mkdir, chmod or repair. The final existing canonical state root must still be owned by the current user; newly created directories are current-user owned mode 0700; missing canonical roots beneath a root-owned platform prefix remain supported; root-owned or foreign final state roots are refused. Python worker_identity._canonical_adapter_root refuses the filesystem root, requires an existing physical adapter root to be a real directory owned by effective uid, requires the nearest existing physical ancestor of a missing root to be owned by effective uid or root, and refuses foreign ancestors before any creation. Owned R22 tests cover root-owned platform-prefix creation, foreign and root-owned existing final roots, foreign missing ancestors, private-root aliases and mismatched raw parents before prune/temp/unlink/bind/identity. All Round-21 raw derived shape dsh-<pid>-<counter>.sock, opt-in gates, raw alias spelling for bind/identity/cleanup and below-root symlink refusal remain. Validation is point-in-time for cooperating same-UID agents, not inode identity, openat2 atomicity or protection against concurrent same-UID substitution. Round-23 leaves both the JS and Python adapter-owned path validation and derived socket-parent behavior unchanged; no new host patch, predicate or runtime arm is claimed.

### L10-ADJ-01 — closed_fixed

**Actions:** A20

**Scope.** Adjacent team roster/inbox confinement hardening and name allowlist; explicitly not counted as established runtime-parity reachability or a separate parity finding.

**Closure evidence.** Before team paths relied on string joins without the new allowlist/no-follow defenses. After traversal names are rejected without filesystem access, symlinked inbox/member targets cannot cause outside writes or victim deletion, while normal team inbox roundtrip and legitimate removals pass.

### FCA-SCHEMA-01 / AF-02 — closed_fixed

**Actions:** A22

**Scope.** Corrected evidence schema/emission in a new versioned namespace with mandatory supersedes semantics, factual environment/cwd and literal scope claims; independent audit green.

**Closure evidence.** Before frozen IVR-L7-004..007 omitted required supersedes and some descriptors were incomplete. After new schema v2 generator emits explicit null or predecessor IDs, actual cwd/full 13-key forwarded environment and literal scope statements; final Round-23 independent audit SHA-256 b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82 reports pass/audit_pass true, schema errors 0, errors/warnings 0, 75 receipts audited (68 owned + 7 additive): 74 comparisons match and one bounded measured divergence EV-L8-016 is reported honestly, never normalized to match. Archive verification passes over final 41 mode-0444 objects and maps all 75 receipt references to archived scripts; object hashes match their names and are read-only. Frozen namespace not edited.

### AF-01 — closed_fixed

**Actions:** A15, A24

**Scope.** Awaited bounded typed forge-readiness recording in production and corrected new fork probe that records forge=None explicitly without AttributeError, with original failed-attempt and corrected-retry receipts both retained.

**Closure evidence.** Before the scheduler promise was unawaited and frozen probe_g58 raised AttributeError for forge None. After bounded await/typed outcomes/caught timer errors pass and EV-AF01-ORIGINAL preserves the original AttributeError (9/9 controlled baseline predicates) while EV-AF01-RETRY is the corrected successor (12/12): typed forge_absent/not_applicable with reason forge-service-absent, recordOk=false, bounded 1000 ms fixture wait timing out at 1000.254 ms after 19 attempts, no exception or unhandled rejection, and validated predecessor hash/path lineage. This is a controlled explicit-absent fixture, not live DSH/forge timing.

### AF-03 — closed_verified_not_a_defect

**Actions:** A27

**Scope.** Audit classification verified not a defect: IVR-L6-007 existing_test_result is corroboration only and no accepted non-UNKNOWN verdict depends on it.

**Closure evidence.** Derived dispositions report existingTestResultDependencyCount 0, one existing_test_result receipt versus 62 fresh deterministic probes, flaggedDependencies empty and verdictChanges 0.

### AF-04 — closed_verified_not_a_defect

**Actions:** A27

**Scope.** Audit informational classification verified not a defect: the 60 equivalent tool rows comprise 26 canonical mapped and 34 raw passthrough rows.

**Closure evidence.** Derived counts record rawCatalogRowCount 64, equivalentToolRowCount 60, canonicalMappedEquivalentCount 26, rawPassthrough34, unknownRawPassthrough2 and actionableMismatch2; no defect inflation or verdict change.

### AF-05 — closed_verified_not_a_defect

**Actions:** A27

**Scope.** Audit informational classification verified not a defect: eight receipts record intentional divergence with rationale rather than an unreported parity defect.

**Closure evidence.** Derived dispositions enumerate intentionalDivergenceReceiptCount 8 with per-receipt scope/rationale and verdictChanges 0.

### AF-06 — closed_verified_not_a_defect

**Actions:** A27

**Scope.** Audit informational classification verified not a defect: non-zero exits are expected negative controls, not test failures.

**Closure evidence.** Derived dispositions record four expected non-zero exits/non-zero receipts, including keyless dsh documented missing-credential boundary, all expected=true, with verdictChanges 0.

### VERIFY-B-L8-PROVENANCE-01 — closed_fixed

**Actions:** A23

**Scope.** New recorder/archive provenance binds every executed script revision by content-addressed read-only bytes before run; fresh L8 receipts reference retained final recorder and final archive verification succeeds with an explicit honest measured-divergence scope.

**Closure evidence.** Before nine frozen receipts declared earlier recorder hashes without any execution-time content-addressed archive. After final archive verification passes over 41 mode-0444 objects and maps all 75 receipt references to archived script objects; hashMatchesName is asserted for the 41 archive objects themselves, not for every receipt reference. Fresh L8 receipts EV-L8-015..019 bind retained recorder bytes, including final record.mjs SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975. EV-L8-016 reports 30/32 raw predicates matched with the two failed fresh aliases create-aliases and update-claim-aliases-and-drops-unapplied: a bounded divergence between the frozen recorder legacy/phantom projection and installed-authoritative behavior, reported unchanged without normalization or verdict upgrade. The nine frozen receipts were not rewritten; earlier-revision retention is the separate EXT-EVIDENCE limit.

### EXT-EVIDENCE — closed_documented_external_limit

**Actions:** A23, A28

**Scope.** Nine historical frozen L8 receipts declare four unique earlier recorder hashes without an execution-time content-addressed archive: the rev1 hash referenced by six receipts RCPT-L8-015..020 has exact bytes retained only as frozen historical reference artifacts outside any archive; the three intermediate hashes referenced by RCPT-L8-025/027/029 are absent and unrecoverable.

**Closure evidence.** Fresh provenance proof finds archivePresent false for all nine declared receipts (four unique hashes). The rev1 hash dc5bb46aa8ece0a51511b2fff7ed4f613a65ae213e07819a31e5a3612e426f7a declared by six receipts RCPT-L8-015..020 is retained only in frozen historical reference files scripts/record-rev1.mjs and verification/second/replay-l8/source-scripts/record-rev1.mjs; they are outside any execution-time archive, are not new archive objects, do not prove pre-run retention and are not substituted for that proof. The declared hashes of RCPT-L8-025 (5b408569...), RCPT-L8-027 (0178108b...) and RCPT-L8-029 (422e8960...) are absent/unrecoverable. No bytes were synthesized; frozen evidence and old verdicts are untouched. The provenance caveat stays attached to the five affected historical EBDM rows TASK-01, TASK-02, LIF-01, LIF-02 and LIF-03; fresh archive-bound receipts EV-L8-015..019 establish the fixed archive path.

### D1 — closed_fixed

**Actions:** A29

**Scope.** Claim/gate documentation corrected for event.tool.fail: honestLimit now describes actual tool.error {message,is_interrupt} typed mapping and legacy string frame instead of only an isError boolean.

**Closure evidence.** Before claim-matrix wording understated structured failure mapping. After docs/conformance/claim-matrix.json, witness/rung wording and test_claim_matrix.py D1 test match code and final evidence; frozen DIFFERENT_ACTIONABLE verdict is unchanged.

### D2 — closed_fixed

**Actions:** A29

**Scope.** merge_guard_pre/post lifecycle and eligibility documentation corrected to one-use approval token/retirement evidence rather than inferred safety from a shared command key; governance assertions deliberately refreshed from final receipt.

**Closure evidence.** Before gate prose was stale relative to final F-01 retirement behavior. After claim/gate matrices, witness bindings, README and tests reflect the fresh real pinned arm receipt and explicitly keep frozen report truth unchanged.

### D3 — closed_fixed

**Actions:** A29

**Scope.** wait_filler_gate scope corrected: deterministic core parity is claimed only for probed commands, with genuine host/policy/fail-direction/doctor and independent-verification blockers separated from low-value prioritization.

**Closure evidence.** Before shorthand parity-absent wording obscured scoped deterministic corroboration. After gate/claim matrices and tests state the scoped result and blockers accurately; gate remains shadow/ineligible and no frozen verdict changes.

### D4 — closed_fixed

**Actions:** A29

**Scope.** worktree_guard distinguishes conditional deterministic hook parity when the harness supplies PACT_WORKTREE_PATH from unproven actual DSH host activation/environment propagation.

**Closure evidence.** Before docs blurred conditional hook parity with host activation. After gate/claim matrices and tests separate the two; host activation stays UNKNOWN/ineligible with UNVERIFIED-1 and frozen UNKNOWN verdict unchanged.

### D5 — closed_fixed

**Actions:** A29

**Scope.** dispatch_gate actual payload reads corrected to subagent_type/name/prompt without team_name; prompt is advisory and pinned resolution uses scratch pact-session-context team plus registered names/assigned tasks.

**Closure evidence.** Before matrix listed team_name as read from agent.spawn.pre. After gate/claim matrices and tests reflect actual payload, advisory routing and pinned resolution.

### D6 — closed_fixed

**Actions:** A29

**Scope.** handoff_ordering_gate docs record that normalized team_task_update cannot express composite owner+dependency mutation, raw variety-deny cannot fire from normalized frames, the bridge visibly refuses composites, advisory-rule reconciliation and actual roadmap states.

**Closure evidence.** Before blocked-on-tracker wording was stale and advisory rendering gap was not reconciled. After D6 matrix/README/DSH docs and tests match A12 behavior; frozen DIFFERENT_ACTIONABLE verdict remains unchanged.

### D7 — closed_fixed

**Actions:** A29

**Scope.** acceptance_stall_launcher matrix/docs replace stale Claude-Code-shaped witness with fresh final-code real-worker calls 1-6 threshold/reason evidence, v2 turn-stop intent and honest deny-only reason guidance.

**Closure evidence.** Before witness provenance was stale and omitted measured behavior. After gate/claim matrices, witness bindings and DSH docs cite EV-RUNTIME-D7-CALLS (209/209 predicates) and EV-BOUND-F05. Enforce calls 1-2 next, 3-4 deny, 5-6 strict deny carrying structured turn_stop intent plus bounded PACT_TURN_STOP_GUIDANCE in the deny reason. Shadow yields only structured diagnostic intent and never enforces, emits model-facing stop guidance or steers; gate stays shadow/ineligible and the frozen verdict is unchanged. EV-RUNTIME-D7-CALLS is structured intent/diagnostic evidence only, not installed-host graceful end or live LLM steering, and live model/user receipt or obedience of guidance is not claimed.

### D8 — closed_fixed

**Actions:** A29

**Scope.** Added an explicit product-scope unsupported documentation row with literal path citations disclosing no DSH SubagentStop hook-control channel and discarded transcript/last_assistant_message/background_tasks/stop inputs; parser/tests extended without fabricating a capability.

**Closure evidence.** Before the validate_handoff boundary lacked a named product-scope declaration. After docs/platforms/unsupported.md and DSH matrix docs state the boundary and test_docs_unsupported.py enforces literal citations/label direction; frozen scoped UNSUPPORTED_VERIFIED remains; EXT-D08 owns the external host proof.

### T-01 — closed_fixed

**Actions:** A30

**Scope.** README release status corrected: v0.11.1 is current released version verified on PyPI, npm publish job succeeded with propagation pending at close-out; PACT v4.9.5 is absorbed pinned but unreleased/not verified as a release.

**Closure evidence.** Before README wording blurred current release and absorbed pin. After README/roadmap/absorb docs align with CHANGELOG/release evidence and docs-claims tests; v0.11.1 evidence is never represented as v4.9.5 release parity.

### T-02 — closed_fixed

**Actions:** A30

**Scope.** Latency numbers explicitly labelled historical measurement of PACT v4.8.36 on 2026-12-03 with five hooks then versus six since v4.9.4, not current v4.9.5 or DSH latency.

**Closure evidence.** Before README latency table could be read as current. After README and docs/latency.md carry prominent historical scope and docs-claims tests pin the labels.

### T-03 — closed_fixed

**Actions:** A30

**Scope.** Committed catalog observed profile preserved exactly as dated snapshot (dshVersion 0.2.2-rc.5, profile pact, agentPreset null, captureScope sdk-bindings, 2026-12-02); veto count scoped to capture date/current 15-row matrix and stale doctor wording removed.

**Closure evidence.** Before dated profile/count were presented as current. After claim matrix, DSH docs and tests keep exact snapshot equality, scope old 2-of-14 claim to capture date and 15 current rows; no recapture/restamp.

### T-04 — closed_fixed

**Actions:** A30

**Scope.** Older catalog observation is explicitly marked UNASSESSED as a scoped warning only, with no current behavior claim.

**Closure evidence.** Before docs/platforms/dsh.md and roadmap warning could be read as current evidence. After docs tests pin the warning scope.

### T-05 — closed_fixed

**Actions:** A30

**Scope.** Release evidence consistently distinguishes v4.9.4 release proof from pinned-but-unreleased v4.9.5; CHANGELOG/pin/absorb sources and historical released-pin list retained.

**Closure evidence.** Before release wording risked conflating pin and release. After README, roadmap, architecture/absorb docs and docs-claims tests agree on release history.

### T-06 — closed_fixed

**Actions:** A30

**Scope.** Roadmap generic/MCP tier row states T0 implemented / T1 planned and G-17 DONE is scoped to T0, matching plan and tier tests.

**Closure evidence.** Before roadmap could imply T1 implemented. After roadmap wording aligns plan declarations and test_tier_declarations.py pins it.

### T-07 — closed_fixed

**Actions:** A30

**Scope.** Current-facing counts reconciled with fresh isolated measurements or explicitly dated as historical: gate matrix 15 rows, lifecycle 36-check result labelled v0.10.0 historical, event coverage fresh 34/35 reachable across 35 registrations on 13 manifest names with 1 unsupported warning; historical CHANGELOG counts preserved.

**Closure evidence.** Before README/roadmap/DSH docs mixed old and current counts. After docs tests compare fresh isolated doctor/test output where current and retain historical labels where not.

### T-08 — closed_fixed

**Actions:** A30

**Scope.** Publication wording states exactly: v0.11.1 PyPI verified; npm publish job succeeded but registry propagation was pending at close-out, so npm availability is not claimed verified.

**Closure evidence.** Before broad published wording could overclaim npm availability. After README/docs wording and docs-claims tests pin the exact claim with no fresh unauthorized registry assertion.

### F1 — closed_fixed

**Actions:** A25

**Scope.** Flaky cold-gh timeout test made deterministic at clock/runner boundary while production timeout remains unchanged and timeout is still asserted as typed unreachable rather than exception.

**Closure evidence.** Before a 0.2s real subprocess timeout raced about 0.28s cold gh startup. After fake-clock/runner control deterministically exercises fast-success and timeout branches; timeout still returns typed unreachable rather than an exception, and production timeout is unchanged. Final Round-23 final-tree targeted P_STATE on frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 exited 0: 138 passed, 1 warning in 31.15s, including test_doctor_github.py in its hermetic six-module group. See the measured verification ledger in the Markdown closure.

### F2 — closed_fixed

**Actions:** A26

**Scope.** Event-coverage doctor warning test fully isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and uses a hostile decoy live activation record.

**Closure evidence.** Before monkeypatching only DSH_HOME allowed reading live ~/.pact activation state. After all roots are scratch-isolated and a hostile decoy live activation record cannot affect assertions. Final Round-23 final-tree targeted P_STATE on frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 exited 0: 138 passed, 1 warning in 31.15s, including test_event_coverage.py in its hermetic six-module group. Hostile decoy activation data cannot influence measured counts.

### EXT-D08 — closed_documented_external_limit

**Actions:** A28, A29

**Scope.** Installed DSH has no Claude-Code SubagentStop hook-control channel; observe-only provider end does not supply transcript/last_assistant_message/background_tasks/stop_hook_active inputs, which the real adapter discards before validate_handoff.

**Closure evidence.** Fresh ASAR hash and real-worker EV-BOUND-D08 controls prove the external interface boundary; docs-only warning discloses the limit with literal citations and runtimeWarnings is empty (the adapter forwards only provider/stopReason and discards semantic inputs). This is not semantic HANDOFF validation parity and the frozen scoped UNSUPPORTED_VERIFIED verdict is retained.

## 5. Frozen verdict traceability — all 15 DIFFERENT_ACTIONABLE mappings

| Frozen row ID | Closure row | Related row IDs |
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

These mappings attribute the frozen audit's 15 DIFFERENT_ACTIONABLE rows to remediation closure; they do not change the frozen verdict or counts. Frozen UNKNOWN, UNSUPPORTED_VERIFIED and other historical audit values stay as recorded in the immutable frozen oracle.

## 6. Action register — all 31 verified actions

Every action is status verified with nonempty evidence references and full observed commands. Commands are reproduced exactly from the machine report; cwd is relative to the frozen worktree root. Durations in summaries are the command runner's own reported durations.

### A01 — verified

Added strict envelope v2 and the typed turn_stop directive (continue=false plus bounded stop_reason), explicit directive capabilities and v2-only envelope construction while preserving v1 strictness.

**Evidence references:** artifact: python/src/pact_harness/contract/directives.py; artifact: python/src/pact_harness/contract/codec.py; artifact: python/src/pact_harness/contract/__init__.py; artifact: python/tests/test_turn_stop_contract.py.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A02 — verified

Decoder now recognizes only a top-level boolean continue=false with a bounded, sanitized stopReason and emits turn_stop; stopReason alone or non-boolean continue does not stop, and AST payload-bound coverage is extended.

**Evidence references:** artifact: python/src/pact_harness/runtime/decode.py; artifact: python/tests/test_decode.py; artifact: python/tests/test_turn_stop_decoder.py.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

### A03 — verified

Engine folds turn_stop explicitly as additive intent after refusals and emits v2 only for envelopes carrying turn_stop; ordinary envelopes remain v1.

**Evidence references:** artifact: python/src/pact_harness/engine.py; artifact: python/tests/test_engine.py; artifact: python/tests/test_turn_stop_engine.py.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A04 — verified

Python worker advertises envelope versions and turn_stop capability; JS negotiates v2, rejects missing/skew capabilities explicitly and fail-closed, and the unreleased adapter package version is 0.12.0.

**Evidence references:** artifact: python/src/pact_harness/runtime/warm.py; artifact: adapters/dsh/lib/worker.js; artifact: adapters/dsh/package.json; artifact: python/tests/test_worker_capability.py; artifact: adapters/dsh/test/turn_stop.test.js.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

### A05 — verified

Under descriptor-only raw admission, normalizes strict installed rc.4 foreground-success DTOs for native Bash and pwsh into canonical hook-facing completion. The closed DTO requires foreground kind, integer exitCode 0, null signal, timedOut:false, aborted:false, finite nonnegative timeoutMs, string cwd, validated plain nested stdout/stderr {text:string,truncated:boolean,optional string spillPath} records and kind-specific closed optional sandbox metadata. Native pwsh rejects bash-only remote and unknown/mistyped fields; synthetic flat legacy {stdout:string,stderr:string,exitCode:0} is confined to native Bash without its own kind. Real pinned merge_guard_post token retirement follows affirmative pwsh success only; malformed, accessor/exotic, uncertain, nonforeground, background and promoted values remain wrapped raw and keep the token active. Native terminal_send retires the Bash token only for the affirmative installed foreground DTO and trusted submitted input; derived Bash command text requires a trusted own string text. Running, inferred-idle, timed-out, stdin-read, nonzero/signaled, malformed, unknown-field, background, promoted and staged submit:false values stay wrapped raw. AskUserQuestion native/model output is untouched. Its hook-facing projection validates the entire bundle: nonempty plain arrays questions/answers; every question strict plain own nonempty string id and question text including unanswered/skipped entries; duplicate ids or duplicate exact question text anywhere fail closed. Raw answers require strict plain own nonempty string id, uniqueness and membership in the projected questions. Consumed nested snapshots are descriptor-only dense plain/null-prototype records and arrays with only own enumerable string-key data descriptors; extra enumerable data fields are allowed and projected as documented. Any malformed/accessor/exotic/proxy/unknown-id/dangling structure returns the whole raw {value} without partial dict, mint or consume. Not a universal deep clone: other task-argument normalizers remain shallow where documented. Only both multi_select and multiSelect absent or literal false proves single-select; any other value fails closed hook-facing multiSelect:true, and valid snake case projects camelCase. A raw selected-only click mints/consumes only when single-select is proven, no offered labels are duplicated, no custom is present, and selected is exactly one nonempty string. Exact offered labels win; otherwise an unoffered label is restored to the sole offered label that strips to it under the installed Recommended regex, and zero/multiple matches remain tagged ambiguous. Other selected-bearing responses are prefixed "[PACT selected] " with retained nonempty strings joined by ", " and collision suffix " [collision N]" (smallest N>=2 avoiding the global offered-label union across answered and unanswered questions) when needed. Nonblank string custom is preserved verbatim including surrounding whitespace; custom-only is "[PACT custom answer] " + raw custom; mixed is "[PACT selected] " + selected.join(", ") + "; [PACT custom answer] " + raw custom; neither selected nor custom is skipped. Custom-bearing values never equal offered labels and never mint. Prototype-named keys are own data. Real pinned merge_guard_post refuses custom/mixed encodings and still mints/consumes a pure selected click. Final native-result projections for hook-facing TaskCreate/team_task_create produce a fresh closed strict plain {task:{...}} view (own nonempty trimmed id, safe integer revision>=0, strings subject/description, status pending/in_progress/completed/deleted, strict plain string arrays blockedBy/writeScopes/writeScopeWarnings, boolean ready, optional string owner); missing/extra/mistyped/accessor/exotic results wrap raw and no metadata/timestamps/statusChange are invented. TaskUpdate remains raw-wrapped deliberately so pinned task_lifecycle_gate reads disk metadata and injects its advisory while preserving agent_handoff metadata; real pinned-worker tests verify task_created journaling and the advisory. Native send_message deletes forged raw "to" and adopts nonblank native agent as hook-facing "to"; stop_agent removes forged raw task_id/shell_id and adopts trimmed nonblank native agent as "task_id"; raw arguments stay untouched and malformed/blank values contribute nothing. EV-RUNTIME-F01-ARMS final schemaVersion2 receipt records 801/801 predicates across 27 arms, all expected pinned-hook matches. Owned deterministic JS tests exercise strict pwsh normalization/wrapping, whole-bundle custom/mixed/collision and native projection behavior with the real pinned hooks/worker. The official receipt is not claimed to contain dedicated new arms for these later repairs; live UI interaction is not claimed.

**Evidence references:** artifact: adapters/dsh/lib/tools.js; artifact: adapters/dsh/test/tool_normalization.test.js; artifact: adapters/dsh/test/wire.test.js; receipt: EV-RUNTIME-F01-ARMS.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A06 — verified

Maps only own native args.name values pact-pin-memory/pact-prune-memory to pinned hook vocabulary PACT:pin-memory/PACT:prune-memory; any client-forged args.skill is removed as untrusted, explicit forged skill never wins, and unrelated names/types are untouched with real pinned writer-oracle controls.

**Evidence references:** artifact: adapters/dsh/lib/tools.js; artifact: adapters/dsh/test/tool_normalization.test.js; receipt: EV-L5-005.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

### A07 — verified

Descriptor-only raw admission plus strict installed-only apply_patch own-key gate: accepts only the installed native DTO input/sandbox_permissions/justification; any conflicting key including legacy patch or forged file_path returns limited conflicting_native_fields with zero targets before reading input. A conservative canonical single-file recognizer admits one unambiguous Add File or Update File target with required header spaces, LF/CRLF, Unicode White_Space trailing header trim, valid hunk/content markers and at most one anchored End of File marker per hunk. The final recognizer closes repeated-EOF ambiguity: a second End of File marker after an already-anchored hunk, plain, spaced or blank-line separated, limits the entire patch with reason malformed_patch, bounded targetCount and no own file_path; valid single-EOF and canonical controls remain admitted. Unsupported obfuscated/wrapped forms remain deliberate conservative false negatives. Only the admitted single path maps to hook file_path for canonical Edit and reaches the real pinned tracker; multiple/move/rename/copy/delete/repeated-EOF/malformed/ambiguous patches remain untracked. Under enforce, limited/conflicting calls are denied with strict PATCH_TRACKING_LIMITED guidance before worker/ask/next; shadow/off only warns honestly, raw native args unchanged. EV-BOUND-F07 controlled installed-shaped DTO and real-worker evidence 25/25. Accessors are never invoked; proxies/custom prototypes/classes/symbols/non-enumerables/exotic or malformed arguments normalize to empty and cannot forge tracking fields or invent enforcement. The final test-only installed rc.4 parser oracle (ASAR SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314; dsh-fs-patch 0.3.0-rc.4 parser SHA-256 c70df243ca6524ef1f2209736a4c1b4609b683f35ff6f031d35c22397379ca8a) reads parser bytes in memory without extraction or writes. The deterministic corpus observation is deterministic corpus total316, adapterSingle150, oracleAccepted303, oracleSingleAgrees150, conservativeFalseNegatives153 and bothLimitedOrRejected13; repeated-EOF family total3 had adapterSingle0 and oracleAccepted0. This is one-sided soundness on a deterministic corpus, not full grammar/adversarial proof, native edit, live enforcement or promotion. Absent-artifact controls explicitly skip only nested real-oracle lanes.

**Evidence references:** artifact: adapters/dsh/lib/tools.js; artifact: adapters/dsh/test/tool_normalization.test.js; artifact: adapters/dsh/test/apply_patch_oracle.test.js; artifact: adapters/dsh/test/catalog_alias.test.js; receipt: EV-BOUND-F07.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

### A08 — verified

Installed-authoritative event projections preserve ralph/workflow own raw identities/events and keep canonical Agent spawn semantics separate. tool.fail maps to typed tool.error {message,is_interrupt}: true only for host exec.signal.aborted, structured name AbortError, or installed TOOL_ABORTED/TOOL_ABORTED_BEFORE_DISPATCH codes ABORTED and ABORTED_BEFORE_DISPATCH; false for an explicit non-aborted signal or structured non-abort with an unknown name/code; otherwise null/fail-closed, never inferred from prose. EV-RUNTIME-F01-ARMS real pinned oracle records 801/801 predicates across 27 arms (5 affirmative controls, 24 negative/uncertain controls).

**Evidence references:** artifact: adapters/dsh/lib/events.js; artifact: adapters/dsh/test/tool_normalization.test.js; artifact: adapters/dsh/test/event_coverage.test.js; receipt: EV-RUNTIME-F01-ARMS.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A09 — verified

Catalog declares explicit runtime-validated aliases (apply_patch/pwsh/str_replace_editor), records ralph/workflow as own raw names in their own tool channel gated native_dispatch rather than canonical Agent dispatch, preserves the dated observed snapshot, and conformance validates runtime/event/catalog equality.

**Evidence references:** artifact: adapters/dsh/lib/tool-catalog.json; artifact: python/src/pact_harness/conformance/catalog.py; artifact: adapters/dsh/test/catalog_alias.test.js; artifact: python/tests/test_tool_catalog.py; receipt: EV-L5-003.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 217 passed, 1 warning in 146.61s (0:02:26).

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_tool_catalog.py", "python/tests/test_parity_evidence.py"]

### A10 — verified

The Python DSH legacy frame flattens a structured error to its message string for hooks, carries typed is_interrupt fail-closed when unknown, and retains the structured event contract separately; the real pinned F-01 oracle arms agree.

**Evidence references:** artifact: python/src/pact_harness/adapters/dsh.py; artifact: python/tests/test_dsh_legacy_frame.py; artifact: python/tests/test_dsh_adapter.py; receipt: EV-RUNTIME-F01-ARMS.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A11 — verified

Pure decisions validate strict envelopes, accept typed turn_stop only from version 2, and additivePre exposes only mode-admitted deterministic inject/notify intents in emitted order while off/shadow policy and strict host decision schema stay unchanged. Typed turn_stop is kept distinct from host PreToolDecision fields. Optional additive turn_stop.gate is admitted on envelope v2 only as a string of at most 200 Unicode code points containing at least one code point outside the shared Python/JS 30-codepoint blank set (U+0009-U+000D, U+001C-U+0020, U+0085, U+00A0, U+1680, U+2000-U+200A, U+2028, U+2029, U+202F, U+205F, U+3000, U+FEFF; U+200B is nonblank). Non-string, overlong, raw-blank or otherwise malformed values reject the whole envelope; absent/null is legacy unattributed. The validated raw gate is preserved for policy and provenance, even a pure control character; rendered diagnostics are sanitized and bounded, omitting controls, normalizing line endings and truncating, never emitting raw untrusted text. turnStopOf exposes only continue:false, stopReason and gate:string|null; turnStopAttribution uses only that directive own validated gate, never meta.hook or deny/block rule fallback. The final Round-23 official D7 receipt remains 209/209 predicates with validated origin attribution at calls 5-6; later ownership/documentation corrections do not change these policy semantics. The Round-23 S1 JavaScript pin-state Unicode correction and resolver documentation truth correction do not alter decisions policy, raw validated gate authority or the 209/209 structured intent/diagnostic evidence scope.

**Evidence references:** artifact: adapters/dsh/lib/decisions.js; artifact: adapters/dsh/test/turn_stop.test.js; artifact: adapters/dsh/test/pre_advisories.test.js.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A12 — verified

Pre-execute admitted inject advisories render once in order through exec.agent.inject and notify only logs a warning; refusal suppresses advisories, absent/failing sinks emit structured not-delivered diagnostics, deny never becomes deferContext, and composite owner+dependency team_task_update is refused visibly without mutation.

**Evidence references:** artifact: adapters/dsh/index.js; artifact: adapters/dsh/test/pre_advisories.test.js; receipt: EV-L5-008.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

### A13 — verified

Only agent/turn-stopping resolves the verified caller session, awaits a bounded list through jobsServiceOf(ctx) (caught ctx.get("jobs") or caught plain-object fallback, validates callable list, never a bare direct optional-chain assumption), and uses hookFacingJobKind/hookFacingJobStatus without mutating raw JobViews. Installed bash/pwsh/pty-send map to hook shell and installed workflow to workflow; installed active stopping projects to hook-facing running only for those installed producer kinds, while raw upstream/unknown kinds and other statuses remain raw. Owned active mapped bash/pwsh/pty-send and genuine raw-running upstream shell are lead-countable and reach the pinned lead guard steer path; installed workflow-only maps workflow but never triggers lead steering; unknown raw kinds/statuses remain observable but uncounted, not silently excluded. Terminal completed/killed/failed and foreign/unowned entries are excluded; host session_crons preserved, never synthesized. Absent/throwing/rejecting/invalid-shape/hanging resolution emits visible JOBS_SERVICE_UNAVAILABLE, never fake empty success. Enforced block uses loop guard and at most one guarded steer; shadow never steers. EV-BOUND-F04 controlled installed-shaped real-wire/pinned-worker proof matches 32/32 predicates; live PACT ctx reachability and live LLM steering remain unobserved EXT-F04 scope. Timing controls explicitly await worker.start before measurement, excluding cold startup from emitted elapsed values; the final receipt records adapterJobsListTimeoutMs 1000 and liveHostTimingMeasured false, and its fixture elapsed numbers are diagnostics only, not installed-host timing. Raw service fixtures remain unchanged.

**Evidence references:** artifact: adapters/dsh/index.js; artifact: adapters/dsh/test/turn_stopping.test.js; receipt: EV-BOUND-F04; receipt: EV-RUNTIME-D7-CALLS.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A14 — verified

Enforced typed turn_stop returns only strict host deny whose bounded reason carries PACT_TURN_STOP_GUIDANCE and a structured turn_stop_requested log; it never sends unsupported concludeTurn, continue or stopReason fields in the host decision. Shadow emits only non-enforcing structured v2 shadowed diagnostic intent and never enforces, emits model-facing stop guidance or steers. EV-RUNTIME-D7-CALLS real pinned oracle matches 209/209 predicates: enforce calls 1-2 next, 3-4 deny, 5-6 deny plus validated v2 turn_stop intent with bounded guidance in the deny reason; shadow all next with structured diagnostic intent only. The three receipts prove emitted adapter/worker payloads; live model/user receipt or obedience of guidance is not measured. EV-BOUND-F05 independently checks strict deny-only host shape using controlled synthetic direct-emit canonical inputs through the real wire and pinned worker (not a live installed-host invocation); calls 1-4 incidental bootstrap_gate co-denials are disclosed and not claimed allowed. Final Round-17 per-origin policy: pre-execute attaches bounded guidance and turn_stop_requested shadowed:false only to an existing enforced strict deny when the attributed origin gate is enforced; a shadow origin only logs structured shadowed:true intent, off is silent, and unattributed legacy logs turn_stop_unattributed gate:null without guidance or suppression. In turn-stopping an enforced origin suppresses steering with a shadowed:false diagnostic; shadow still logs then follows existing block policy; unattributed legacy continues block policy; off is silent. D7 on exact final source passes 209/209 with additive gate acceptance_stall_launcher at calls 5-6; still structured diagnostics only, shadow/blocked/ineligible, no live host graceful end. Rounds 22-23 retain this independent per-origin behavior and raw validated gate authority: origin policy is evaluated before the block branch, enforced denies add bounded guidance once without fabricating a deny or guidance, shadow origin diagnostics never suppress an enforced sibling, and turn-stopping suppresses steering regardless of enforced block only when turn_stop itself is enforced. The official D7 receipt on the final Round-23 frozen source remains 209/209 predicates, additive gate acceptance_stall_launcher at calls 5-6; no live installed-host graceful end, model/user obedience or promotion is claimed. Rounds 19-23 product and documentation refinements leave this independent per-origin behavior, raw validated gate authority and the 209/209 evidence scope unchanged. Round-23 changes only the bounded JS pin-state Unicode classifier, its tests and documentation truth; the final R23 D7 receipt remains 209/209 with additive validated gate acceptance_stall_launcher at calls 5-6, D7 stays shadow/blocked/ineligible and EXT-F05 remains a documented external limit with no live host graceful turn end or promotion.

**Evidence references:** artifact: adapters/dsh/lib/decisions.js; artifact: adapters/dsh/index.js; artifact: adapters/dsh/test/turn_stop.test.js; receipt: EV-RUNTIME-D7-CALLS; receipt: EV-BOUND-F05.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

### A15 — verified

Forge-readiness recording is awaited with a bounded typed outcome, clears timers of all kinds, catches/logs failures, and never lets an unawaited readiness promise escape or fabricates a record. Controlled EV-AF01-ORIGINAL preserves the frozen probe AttributeError baseline and corrected EV-AF01-RETRY records explicit typed absence separately.

**Evidence references:** artifact: adapters/dsh/lib/forge_readiness.js; artifact: adapters/dsh/index.js; artifact: adapters/dsh/test/forge_readiness.test.js; receipt: EV-AF01-ORIGINAL; receipt: EV-AF01-RETRY.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

### A16 — verified

Added a read-only project-memory resolver RPC that imports the pinned resolve_managed_document and claude_md_drift baseline contract and returns the verified target/base/realpath/existence/session root/baseline path/source identity or typed refusal; no cwd guessing. Round 19 returns only the canonical physical baseline after independent normalized lexical and canonical-resolved strict-descendant containment under stateRoot; symlink-aliased state roots accepted only where permitted, preserving raw request echo and pinned sessionDir spelling/target. Round 20 detects real OS symlink loops with os.path.realpath(..., strict=True) after lexical validation and before lenient resolution for both state root and pinned baseline; ELOOP or a cyclic pinned sessionDir symlink-loop RuntimeError raises typed ERROR_MISMATCH resolver_mismatch before any baselinePath, while unrelated pinned-derivation RuntimeErrors keep their different diagnostic. Confinement is point-in-time, not an openat2/TOCTOU-free/handle-pin/existence guarantee. Owned resolver and guard tests exercise cyclic real symlinks and alias/escape negatives. Round 21 extends deterministic OS symlink-loop refusal to the pinned session-directory leaf beneath <stateRoot>/pact-sessions/<safe_slug>/<safe_session>. A self or multi-step cyclic pinned leaf produces typed pathless ERROR_MISMATCH resolver_mismatch with the stable pinned-session symlink-loop message before any baselinePath or state/tree mutation. The adapter identifies a real loop by probing baseline/parent then the pinned candidate using pinned sanitization only as attribution, never exception-text matching: baseline/parent cycles retain their baseline diagnosis and a valid sibling baseline still resolves when only the session leaf loops. Non-loop pinned-derivation RuntimeErrors retain a distinct generic typed diagnostic and other canonicalization errors keep prior handling. Metadata-only path checking remains point-in-time without openat2, handle pin or path-absence guarantees. Owned resolver and guard tests exercise self/multi-step cyclic leaves, baseline/parent cycles, valid sibling baseline, unrelated RuntimeError and alias/escape negatives. Round-22 verifies reserved-looking session-id attribution as F-ARCH-R21-01 not a defect with no production resolver change. The pinned resolver sanitizes every character outside [A-Za-z0-9_-] to underscore; raw dotted id claude-md-baseline.json names distinct sanitized session leaf claude-md-baseline_json, never the dotted baseline file. A dotted-baseline loop with reserved-looking raw id keeps the truthful baseline diagnosis; a self or multi-step cycle at the sanitized underscore session leaf reports the dedicated pinned-session directory loop error even for dotted raw input. Added tests cover reserved-looking session ids sanitized away from the baseline leaf, sanitized-leaf self/multi-step cycles and distinct valid sanitized-leaf resolution. Typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath or state/tree mutation is retained. The original architectural review is immutable; the Lead-approved excluded supplementary addendum records the ruling without any evidence or verdict upgrade and is not an evidenceRef. Round-23 corrects inaccurate Round-22 resolver documentation truth without changing resolver production code; the tests were always correct. The earlier Round-22 universal statement grouping all new resolver tests as pathless typed errors is withdrawn. Cyclic negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree/state mutation. Separately, the valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it creates nothing and leaves the tree and state unchanged. The F-ARCH-R21-01 verified-not-defect ruling and no-production-resolver-change record stand, with no verdict upgrade. Author fresh Round-23 P_STATE on frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 exited 0: 138 passed, 1 warning in 31.15s, including the project-memory resolver suite.

**Evidence references:** artifact: python/src/pact_harness/runtime/project_memory.py; artifact: python/src/pact_harness/runtime/warm.py; artifact: adapters/dsh/lib/worker.js; artifact: python/tests/test_project_memory_resolver.py; receipt: EV-L7-005.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 31.15s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_project_memory_resolver.py", "python/tests/test_worker_private_state.py", "python/tests/test_worker_identity_private.py", "python/tests/test_worker_identity.py", "python/tests/test_doctor_github.py", "python/tests/test_event_coverage.py"]

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

### A17 — verified

Pure guard primitives parse exact managed markers; conservative foreign owner detection uses process evidence plus confined bounded cross-slug own-journal/final lifecycle evidence (later final session_end proves ended, alive PID with resolved final session_start stays protected, ambiguity/unreadable/PID reuse preserves unknown); canonicalizeLockTarget resolves physical regular non-symlink targets or real ancestor plus safe missing tail and refuses unsafe targets before artifacts; aliases share one canonical lock key and exact stored target. ensureSafeTarget independently derives trusted project scope and the pinned project slug/baseline replacement rules, validates pinned resolver path/base/baseline claims as assertions rather than authority so forged claims cannot overwrite documents/artifacts/baseline, and recomputes baseline path/base/hash/count/state from the final merged document with pinned-parser parity including prose ### headings in the uniquely located Pinned Context section and honest found/no_markers/not_found. Private 0700 lock state uses exclusive 0600 temp/fsync/atomic publication, dead-owner reclamation only under a separate guard and fails closed when unresolved with bounded single-line LOCK_TIMEOUT, kind reclaim_guard_present and automaticRecovery false; no guard is automatically deleted and no dead lock is stolen. Byte-exact mergeOwnership preserves foreign block and latest outside bytes. Real separate-process causal lock tests prove contention; mixed-version legacy alias locks are not followed/double-locked and non-cooperative external writers remain the disclosed transient-visibility caveat. Round-23 fixes the bounded S1 classifier defect in adapters/dsh/lib/project-memory-guard.js bestEffortPinState: HTML type-1 start/end recognition for script, pre, style and textarea now uses explicit flag-free Python re.I literal-fold character classes instead of ECMAScript /iu. The pinned oracle reported found count 2 for opening <scrİpt> U+0130 where old JS reported count 1, with closing/no_markers variants also diverging. i/I now includes U+0130 and U+0131, s/S includes U+017F, and internal k/K includes U+212A even though the four type-1 tokens do not use k. Other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged; no universal Python-versus-JavaScript parity is claimed beyond measured literals. Owned JS tests add 10 named Unicode type-1 differential cases, a 228-document matrix (60 positive variants plus 168 negative fold controls) and a deterministic 180-document seeded Unicode corpus plus two structured positive found cases against the real pinned Python oracle. Final author fresh complete Node exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709. These are deterministic owned tests, not a new official runtime arm; F01 remains 801/801 predicates and 27 arms. Baseline pin-state recomputation and failing-fetch fail-closed behavior otherwise retain their previously documented semantics.

**Evidence references:** artifact: adapters/dsh/lib/project-memory-guard.js; artifact: adapters/dsh/test/project_memory_guard.test.js.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

### A18 — verified

Lead session.start initialization is guarded before the mutating upstream hook: verified resolver/lock/unsafe failure skips the ownership-mutating upstream hook with visible PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE while preserving the original fail-closed code/reason; a live/unknown foreign owner preserves its managed block byte-exact while retaining latest host bytes outside it, atomically replaces same-directory inode with intended mode and readback/fsync verification, recomputes and restores baseline coherently from the final merged document with pinned-parser parity, warns visibly with non-destructive conflict notice, and emits PACT_PROJECT_MEMORY_RESTORE_FAILED on restore/merge/baseline/hash faults. Integration and resolver tests cover independent project scope, alias lock identity, dead/ended vs resumed live owner, malicious journals and atomic fault diagnostics. Unresolved orphan-reclaim guards fail closed and are manual-only: the operator verifies no active reclaimer, removes the leftover guard and retries; the adapter never auto-deletes it or steals a dead lock.

**Evidence references:** artifact: adapters/dsh/index.js; artifact: adapters/dsh/lib/project-memory-guard.js; artifact: adapters/dsh/test/project_memory_integration.test.js; artifact: python/tests/test_project_memory_resolver.py; receipt: EV-L7-001.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 31.15s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_project_memory_resolver.py", "python/tests/test_worker_private_state.py", "python/tests/test_worker_identity_private.py", "python/tests/test_worker_identity.py", "python/tests/test_doctor_github.py", "python/tests/test_event_coverage.py"]

### A19 — verified

Task state accesses now use shared confinement and no-follow owned-regular-file checks: leaf or parent symlinks, dangling/non-regular nodes and escaped derivedBlocks are refused while writes/removals leave outside victim bytes unchanged and root aliases are allowed only for the root itself. Final Round-16/17 support hardening canonicalizes trimmed task ids at every public boundary, bounds ids to 250 safe characters, filters dependency refs in original order to valid canonical ids, derives inverse blocks only from valid refs, normalizes canonical id/blockedBy/blocks while leaving writeScopes untouched, and fails closed on invalid nonempty claims. Atomic state writes shorten only an overlong temporary filename to a hidden compact 128-bit-random same-directory name while keeping target/returned paths unchanged; collision raises typed STATE_PATH_UNSAFE without replacing or deleting an existing entry. Existing exclusive O_NOFOLLOW owned-leaf, mode0600, fsync and rename checks remain. Round-20 adds atomic public-leaf preflight before owned temporary creation and post-fsync/close revalidation: the existing destination leaf must be regular after symlink refusal, otherwise typed STATE_PATH_UNSAFE carries the canonical target without chmod, replacement or persistent directory, cleaning only its owned temporary. At rename, only native EISDIR is normalized to that typed unsafe error with original Error as cause; all other rename errors rethrow the identical original object without errno guessing. Compact collision-safe temp names, O_EXCL/O_NOFOLLOW, owned mode0600 leaf, fsync, explicit legacy temporarySuffix and narrow cleanup remain. This is point-in-time without a pinned directory handle; same-UID substitution is neither prevented nor rolled back.

**Evidence references:** artifact: adapters/dsh/lib/state_paths.js; artifact: adapters/dsh/lib/tasks.js; artifact: adapters/dsh/test/state_confinement.test.js; receipt: EV-L10-002; receipt: EV-L10-003.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

### A20 — verified

Hardened team member names with an allowlist and confined roster/inbox/removal paths using no-follow checks and private temporary files; symlinked inbox or member targets and traversal names cannot write outside or delete symlink victims. This is adjacent hardening, not a claimed runtime parity defect fix.

**Evidence references:** artifact: adapters/dsh/lib/team.js; artifact: adapters/dsh/test/team_confinement.test.js.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

### A21 — verified

Worker socket parents use private owned state independent of umask: sockets mode 0600, identity records written through an exclusive no-follow mode-0600 descriptor with fchmod/fsync and atomic replace plus owned-temporary cleanup. Supplied non-null JS options.socketPath is configured strict: an existing parent must be a real owned exact-0700 directory or typed STATE_PATH_UNSAFE is raised without chmod. Python operator serve defaults strict_parent=True and maps PrivateDirError to visible stderr and EXIT_PROBLEM; missing configured parents are created 0700. Low-level unopted Python helpers retain legacy repair only for owned broad parents while rejecting symlink or foreign nodes. Round 21 adds the bounded adapter-owned HarnessWorker derived mode: adapterOwned requires a stateRoot string or String object and the raw absolute parent path.resolve(String(stateRoot))/pact-harness with a derived dsh-<pid>-<counter>.sock leaf, resolves an operator state-root alias to its physical root, refuses filesystem anchors, and requires the canonical parent to be a real same-UID exact-0700 directory or creates only missing directories 0700 beneath the resolved prefix. It never repairs a broad, foreign, restrictive, symlinked or mismatched existing leaf; raw spelling is returned for bind, identity and cleanup. HarnessWorker forwards hidden optional --adapter-state-root only for this opt-in default. warm.serve validates before hooks import and again after tree pin before unlink/bind; write_identity_record validates before payload and before dead-record pruning/temp creation with expected parent equality. Existing below-root symlink components remain typed MIRROR_SYMLINKED_COMPONENT and unsafe leaves STATE_PATH_UNSAFE without victim mutation. Point-in-time canonical-path validation for cooperating same-UID agents is not openat2, inode identity or privilege separation and cannot prevent concurrent same-UID rename between validation and bind/write. Round 8 AF_UNIX preflight remains: UTF-8 byte length before directory creation/chmod/spawn, macOS maximum 103 bytes in its 104-byte buffer, Linux rule-derived maximum 107 bytes in its 108-byte buffer, other platforms conservative 103; typed nonretryable WorkerSocketPathError code WORKER_SOCKET_PATH_TOO_LONG with actual/permitted bytes and shorter stateRoot/socketPath guidance, no insecure relocation or fallback. Linux limits were not host-probed on macOS. worker_socket_path.test.js covers preflight and failure propagation; owned R21 worker_private_state tests cover adapter-owned alias, strict refusal and unopted compatibility. Round-22 refines adapter-owned ownership validation. JS sameUidOrRoot accepts existing non-final ancestors owned by current uid or root 0 such as root-owned /private/tmp, while resolveStateRoot and ensurePrivateDir refuse foreign existing ancestors before creating state or private directories, chmod or repair; final existing state roots must remain current-user owned, newly created directories are current-user owned mode0700 and missing roots beneath root-owned prefixes remain supported. Python _canonical_adapter_root refuses filesystem root, requires an existing physical adapter root real directory owned by effective uid, allows the nearest existing physical ancestor of a missing root only when owned by effective uid or root, and refuses foreign ancestors before creation. Raw derived dsh-<pid>-<counter>.sock shape, explicit/default/unopted contracts, raw alias spelling for bind/identity/cleanup and point-in-time cooperating same-UID limits remain. New owned R22 Python and JS tests cover root-owned prefix creation, foreign existing ancestors refused with no victim mutation, root-owned or foreign final roots, private-root alias, and revalidation before prune/temp/unlink/bind/identity; these deterministic tests add no installed-host patch or official runtime arm. Round-23 retains the final Round-21/22 state-path, ownership and derived socket-parent behavior unchanged; its only product change is the bounded JavaScript pin-state Unicode classifier correction with deterministic tests and no installed-host patch, predicate or arm.

**Evidence references:** artifact: adapters/dsh/lib/worker.js; artifact: python/src/pact_harness/runtime/warm.py; artifact: python/src/pact_harness/runtime/worker_identity.py; artifact: adapters/dsh/test/worker_private_state.test.js; artifact: python/tests/test_worker_private_state.py; artifact: python/tests/test_worker_identity_private.py; receipt: EV-L10-001.

**Observed commands (exit 0):**

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 31.15s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_project_memory_resolver.py", "python/tests/test_worker_private_state.py", "python/tests/test_worker_identity_private.py", "python/tests/test_worker_identity.py", "python/tests/test_doctor_github.py", "python/tests/test_event_coverage.py"]

### A22 — verified

New evidence generator/schema v2 in a new namespace emits explicit null or predecessor supersedes values, actual scratch cwd and full forwarded environment whitelist, literal scope-claim statements and validation; frozen evidence is never rewritten. Final official independent Round-23 audit SHA-256 b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82 (47717 bytes), generated 2026-12-18T22:32:31Z: pass and audit_pass true, schema_errors 0, errors and warnings empty, warningCount 0, warningsDispositioned true, 75 receipts audited (68 owned plus 7 additive), comparison 74 match plus one bounded honestly reported measured divergence EV-L8-016 (30/32 raw checks; never normalized or verdict-upgraded). Archive verification passes over all 41 mode-0444 content-addressed objects, hashMatchesName and readOnly true, and maps all 75 receipt references to archived scripts. The manifest inventory has 75 receipts (68 owned = 63 fresh equivalent + 5 fresh L8, plus 7 additive) with digest 5e00c4124f0c25c01b86f61e48b2b917e7782d0be8d78e777bb5ce4bfe0169da. Runtime witnesses are a separate nested inventory of 10 files, 1398069 bytes, digest 329b235e7b24d3747aac96a34843a7c97dfac227c82ae8ca1c8e32eb12162559, with nested audit generated 2026-12-18T22:27:31Z, pass and audit_pass true, both receipts matching, schema errors 0, warnings 0 and archive_verify true over 3 objects / 2 references. Receipt/runtime-witness supervision hardening is evidence-tooling only and adds no installed-host adapter/runtime behavior, predicate or arm. Root identity ownership is recorded only from a successful live snapshot whose root pid, pgid and ps-start match; unverified numeric PGIDs are never signalled, verified anchored PGID killpg is intentional, and the sole forced fallback is the live unreaped owned root PID. Identity-anchored non-reaping waitid WNOWAIT supervision, strict UTF-8 decoding, anchored revalidation, interruption-bounded cleanup and reserved exit-86 ProcessCleanupError remain. owned_group_verified true requires verified drain or actual reap, or early pre-child failure; otherwise false. Boundaries remain disclosed: handled catchable SIGTERM or injected exceptions at controlled checkpoints only, not SIGKILL, os._exit, native crash, direct fd/prebound/external streams; setsid/detached descendants can escape the owned group, between-sample orphans and recycled verified-empty PGIDs remain possible. No numeric signal is sent without positive anchor revalidation. Rounds 19-23 product, evidence-fixture and test corrections add no installed-host patch and do not alter official predicate counts or gate eligibility. Round-23 adds only bounded deterministic JS pin-state classifier tests and documentation truth corrections; the final R23 official evidence is freshly emitted and audited on the exact frozen source, superseding earlier generations.

**Evidence references:** artifact: tools/parity_evidence/receipts.py; artifact: tools/parity_evidence/cli.py; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 217 passed, 1 warning in 146.61s (0:02:26).

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_tool_catalog.py", "python/tests/test_parity_evidence.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

### A23 — verified

Archive stores every executed script revision content-addressed read-only mode 0444 before run. Final Round-23 audit archive verification passes 41 mode-0444 content-addressed objects (hashMatchesName/readOnly true) and maps all 75 receipt references to archived scripts. Fresh L8 receipts EV-L8-015..019 pin retained final recorder bytes SHA-256 72ba13720d7aa1a827af9a6d900ee3c72851903e171e78690e9dc6457048f975; EV-L8-016 bounded honest divergence remains visible. Earlier-revision history is not fabricated: six frozen receipts declared rev1 bytes exist only as frozen historical references outside any archive and three intermediate hashes are unretained; separate EXT-EVIDENCE records that external limit. The provenance record final archive snapshot reports objectCount 41 and archive_verify true with the declared historical objects absent, consistent with the final Round-23 audit and frozen provenance record; no lost historical bytes are reconstructed.

**Evidence references:** artifact: tools/parity_evidence/archive.py; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance/ext-evidence.json; receipt: EV-BOUND-EVIDENCE; receipt: EV-L8-015; receipt: EV-L8-016; receipt: EV-L8-017; receipt: EV-L8-018; receipt: EV-L8-019.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 217 passed, 1 warning in 146.61s (0:02:26).

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_tool_catalog.py", "python/tests/test_parity_evidence.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

### A24 — verified

New fork probe corrects frozen record_ok precedence: controlled explicit forge absence (forge=None) is recorded as typed forge_absent/not_applicable with source explicit-absent-observation and reason forge-service-absent, recordOk=false, bounded fixture readiness wait timing out at 1000 ms (19 attempts, elapsed 1000.254 ms, poll 0.05s), with no AttributeError, exception or unhandled rejection. EV-AF01-ORIGINAL preserves the frozen probe AttributeError baseline (9/9 predicates); EV-AF01-RETRY supersedes it as corrected successor (12/12 predicates) with validated predecessor hash/path lineage and archived inputs. Controlled explicit-absence fixture is disclosed, not live DSH/forge timing or production A15 behavior (liveHostTimingMeasured false).

**Evidence references:** artifact: tools/parity_evidence/probe_fork.py; receipt: EV-AF01-ORIGINAL; receipt: EV-AF01-RETRY.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

### A25 — verified

The cold-exec timeout test controls the clock/runner boundary deterministically while preserving production timeout and the assertion that timeout returns typed unreachable, not an exception; fast-success and timeout branches pass. Final Round-23 final-tree P_STATE on frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 observed exit 0: 138 passed, 1 warning in 31.15s, including test_doctor_github.py.

**Evidence references:** artifact: python/tests/test_doctor_github.py.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 31.15s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_project_memory_resolver.py", "python/tests/test_worker_private_state.py", "python/tests/test_worker_identity_private.py", "python/tests/test_worker_identity.py", "python/tests/test_doctor_github.py", "python/tests/test_event_coverage.py"]

### A26 — verified

The unsupported-warning event-coverage test isolates HOME/PACT_HOME/CLAUDE_CONFIG_DIR/DSH_HOME/TMPDIR and seeds a hostile decoy live activation record, proving measured counts come only from its fixture. Final Round-23 final-tree P_STATE on frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 observed exit 0: 138 passed, 1 warning in 31.15s, including test_event_coverage.py.

**Evidence references:** artifact: python/tests/test_event_coverage.py.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 31.15s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_project_memory_resolver.py", "python/tests/test_worker_private_state.py", "python/tests/test_worker_identity_private.py", "python/tests/test_worker_identity.py", "python/tests/test_doctor_github.py", "python/tests/test_event_coverage.py"]

### A27 — verified

Derived dispositions close the four non-defect audit findings without changing frozen verdicts: AF-03 existing_test_result IVR-L6-007 is corroboration only with verdict_dependency_count 0; AF-04 informational 60 equivalent tool rows = 26 canonical + 34 raw passthrough; AF-05 records 8 intentional-divergence receipts; AF-06 records 4 expected-negative non-zero exits.

**Evidence references:** artifact: tools/parity_evidence/dispositions.py; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/dispositions.json; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 217 passed, 1 warning in 146.61s (0:02:26).

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_tool_catalog.py", "python/tests/test_parity_evidence.py"]

### A28 — verified

Fresh Round-23 boundary receipts prove controlled external limits using read-only installed rc.4 ASAR hashes (SHA-256 900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314, 246219346 bytes), pinned source hashes and real-worker controls. EV-BOUND-F04 SHA-256 ce8955685e338fecb64d33901aeb8dacd99bbb7cb4694b7d8154afe50e94b339 (63545 bytes) matches 32/32 controlled installed-shaped predicates covering hook-facing kind/status projection including stopping to running, single guarded steer, workflow-only non-steering, unknown raw uncounted and visible unavailable diagnostics; live PACT ctx.jobs reachability and live LLM steering are not claimed. EV-BOUND-F05 SHA-256 bf3d85674bf96d62edc6eb76e017a0c7eb7a884ecbcae0b6c163098ec523b08f (38115 bytes) matches 18/18 emitted predicates including two positive attribution controls, using controlled synthetic direct-emit canonical tools/pre-execute inputs through the real wire and pinned worker. It validates the additive gate acceptance_stall_launcher on the strict deny-only graceful-end boundary with bounded guidance carried in the deny reason; this is an rc.4-shaped controlled probe, not a live installed-host invocation/model/PTY, and no live graceful turn end or model/user receipt is claimed. EV-BOUND-F07 SHA-256 11a6276811c2836c0d233f004b0b1476c7e1e642a86f925fcadde9045ce1e337 (98073 bytes) matches 25/25 for the pinned single-path boundary and conservative strict installed-DTO denial/warning controls, not live edits or multi-target implementation. EV-BOUND-D08 SHA-256 b29b8fbb898707753004680c905464ae3eebee7606bbfe7f12fc3408accf7aae (29395 bytes) matches 11/11 for installed rc.4 ASAR no SubagentStop channel and discarded semantic inputs, docs-only warning with runtimeWarnings empty. EV-BOUND-EVIDENCE SHA-256 7555fea091cfb38f4f6b6b8ad72f3ef78cedbde3d80fbbc3b03541d8ff86601c (34607 bytes) matches 10/10 linking provenance and old unretained hashes without rerun or fabrication. Additive AF-01 receipts EV-AF01-ORIGINAL SHA-256 3d730f28d66c4e067a808e0be7a3622d8a098123235d0bd817befe1c1cafeb94 (15984 bytes) and EV-AF01-RETRY SHA-256 cc3bd59598567202d49e0bdb047d9c0f5cfadaf3edd3c549c986840fb954439b (17483 bytes) match 9/9 and 12/12 respectively, preserving the original absent observation and corrected retry lineage. Host contract report SHA-256 1e04edbb2a7626e40429b59bd9772f434317ae7d4593719116719a06eeaa5615 (308227 bytes), timestamp 2026-12-18T22:27:46.645Z, records installed and pinned contract facts; emitted receipt predicate totals above are reported separately from raw report predicates. All are controlled evidence, not live GUI, merge, PTY or model observations. Round-23 deterministic JS pin-state Unicode and documentation corrections add no host patch, runtime predicate or arm and do not upgrade these external limits; R23 boundary receipts are freshly emitted on the frozen source.

**Evidence references:** artifact: tools/parity_evidence/boundaries.py; artifact: tools/parity_evidence/host_contract_probe.mjs; receipt: EV-BOUND-F04; receipt: EV-BOUND-F05; receipt: EV-BOUND-F07; receipt: EV-BOUND-D08; receipt: EV-BOUND-EVIDENCE.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

### A29 — verified

Corrected all eight shipped documentation-drift findings D1-D8 across tracked claim/gate matrices, witness bindings, README, DSH and unsupported docs plus governance tests/renderer, and kept those tracked facts synchronized through final Round-23. F-TR-01 governance is truthful and static: promotion eligibility is a human-maintained declaration in the governance matrix bound by owned docs/tests; generic audit_receipts validates receipt/schema/manifest/inventory/archive/closure structure only, never reads the matrix or computes eligibility, and gates.py checks declarative consistency only. merge_guard_pre and merge_guard_post eligible:true are justified only by the final official emitted-and-audited Round-23 EV-RUNTIME-F01-ARMS receipt on the exact frozen source (schemaVersion 2, result match, all emitted predicates true, full emitted arm matrix matched pinned-hook expectations); earlier official generations including Round 22, staged/flat-only candidates and earlier-round generations cannot establish eligibility, and stale or missing evidence never rewrites live gate behavior. D7 acceptance_stall_launcher remains shadow/blocked/ineligible regardless matching deterministic evidence; D8 validate_handoff and worktree_guard remain shadow/blocked/ineligible too, and EXT-F05 remains the documented external graceful-turn-end limit. Tracked docs describe strict descriptor-only nested snapshots, whole-bundle AskUserQuestion custom/mixed/collision/multiSelect fail-closed projection, native lifecycle projections, raw validated optional turn_stop.gate origin attribution and independent per-origin enforce/shadow/off/unattributed policy, enforced-first visible block selection and guidance, bounded canonical task ids/state paths/compact temp names, public-leaf atomic state publication, deterministic AF_UNIX socket-path refusal, evidence-tooling-only receipt supervision and corrected bounded observer scope, project-memory lexical/canonical confinement and symlink-loop refusal, adapter-owned derived socket-parent/cyclic pinned-session-leaf diagnostics, and Round-22 ownership validation retained in Round 23 for root-owned existing non-final platform ancestors with foreign-ancestor refusal and current-user-owned final state roots. Round-23 governance truth corrects the pinned-session resolver record: cyclic negative cases are typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath or mutation, while the separate valid positive returns status ok and ok true with baselinePath at the existing resolved dotted claude-md-baseline.json and sessionDir at distinct sanitized leaf claude-md-baseline_json, creates nothing and leaves tree/state unchanged. It also documents the bounded S1 JavaScript pin-state type-1 HTML token Unicode parity correction and its real pinned-oracle differential/matrix/corpus tests only in adapters/dsh/test/project_memory_guard.test.js, with no universal Python/JS parity claim and no official arm or verdict upgrade. The F-ARCH-R21-01 verified-not-defect ruling remains; the original immutable review and the Lead-approved excluded addendum stay supplementary and never become evidence or an oracle. The fresh hermetic final-tree docs-truth command (all six modules) on frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 exited 0: 138 passed, 1 warning in 5.39s. The excluded claims sidecar remains supplementary only, never an oracle, tracked truth or evidenceRef.

**Evidence references:** artifact: docs/conformance/claim-matrix.json; artifact: docs/conformance/gate-matrix.json; artifact: docs/conformance/witness-bindings.json; artifact: docs/platforms/dsh.md; artifact: docs/platforms/unsupported.md; artifact: python/tests/test_claim_matrix.py; artifact: python/tests/test_gate_matrix.py; artifact: python/tests/test_docs_unsupported.py; receipt: EV-RUNTIME-D7-CALLS.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 5.39s. All six modules ran in full.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_docs_claims.py", "python/tests/test_claim_matrix.py", "python/tests/test_gate_matrix.py", "python/tests/test_docs_unsupported.py", "python/tests/test_tier_declarations.py", "python/tests/test_docs_evidence_ledger.py"]

### A30 — verified

Corrected T-01..T-08 tracked docs truth: released v0.11.1/PyPI verified and absorbed-but-unreleased v4.9.5 pin distinguished; npm publish job succeeded with propagation pending at close-out; v4.8.36 latency labelled historical; catalog observed profile dated and exact; veto count scoped; UNASSESSED warning retained; tiers/counts aligned with dated history and fresh final counts. Recorded fresh hermetic full docs-truth group on final frozen HEAD bbaee910c18d324385cd836d1ce56df091cbac52 exited 0: 138 passed, 1 warning in 5.39s; the six-module group includes evidence-ledger/governance tests as well as T-01..T-08 truth. Final governance documents and their owned truth tests were updated for Round-23 corrected resolver positive/negative test truth, the bounded JavaScript pin-state type-1 Unicode parity fix and static F-TR-01 proof eligibility; round-specific historical claims are dated, never restated as current counts. The approved Lead architectural correction addendum is excluded supplementary prose, not official evidence or an upgraded verdict.

**Evidence references:** artifact: README.md; artifact: docs/latency.md; artifact: docs/roadmap.md; artifact: docs/architecture/abi.md; artifact: python/tests/test_docs_claims.py; artifact: python/tests/test_tier_declarations.py.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 5.39s. All six modules ran in full.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_docs_claims.py", "python/tests/test_claim_matrix.py", "python/tests/test_gate_matrix.py", "python/tests/test_docs_unsupported.py", "python/tests/test_tier_declarations.py", "python/tests/test_docs_evidence_ledger.py"]

### A31 — verified

ROUND-23 FINAL-SOURCE SIGNED CLOSURE CANDIDATE — author H2 administrative insertion; the local remediation-branch zero-residual closure and recorded Lead acceptance apply only to the exact H1 predecessor bytes, and no push, PR, tag, remote merge or vendor/frozen/live-state edit is authorized or claimed. Assembled on frozen tracked HEAD bbaee910c18d324385cd836d1ce56df091cbac52, canonical source fingerprint a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2 over 345 canonical files, installed host 0.3.0-rc.4. Author fresh hermetic targeted evidence on this exact frozen source comprises 779 passed Python tests across six full groups, each exiting 0 with one third-party deprecation warning: 203 passed, 1 warning in 5.05s; 138 passed, 1 warning in 31.15s; 217 passed, 1 warning in 146.61s (0:02:26); 14 passed, 1 warning in 49.65s; 69 passed, 1 warning in 45.19s; 138 passed, 1 warning in 5.39s. Author fresh clean-environment complete Node run across 28 final test files: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709, exit 0. Lead final hermetic Node on the exact frozen source is green: exit 0, tests 524, pass 524, fail 0, cancelled 0, skipped 0, todo 0, duration_ms 18153.978166; log /tmp/pact-lead-r23-final-node.log SHA-256 9dd762701beec38996392583ff3689edcb206074e59e1eb9e269ebccf8a93421, 45679 bytes, scratch /tmp/pact-lead-r23-final-node.MUYrw2. Lead final hermetic full Python on this exact frozen source is green: exit 0, 1542 passed, 1 skipped (not counted as a pass), 1 unrelated third-party anyio PytestRemovedIn10 deprecation warning, duration 453.01s (0:07:33); log /tmp/pact-lead-r23-final-py.log SHA-256 f28a13c1b25697d41260abe292216c4d7f060ae941fc29da6d9cd0b3fe94bc25, 3093 bytes, scratch /tmp/pact-lead-r23-final-py.XNs9p6. The author independently rehashed both final logs, confirmed their byte counts and summary output, and records the exit-0 full-suite results as Lead-owned measurements separate from the author targeted groups. Official Round-23 evidence is freshly emitted and audited on the exact frozen source: manifest SHA-256 edace40b588fe9b736872d768d2beb3382f67344a556d0762ad291c31715526c, audit SHA-256 b85a418db202986526125a81b402ceb0122366db6526a5405605dc03928ebe82, F01 801 predicates across 27 unique arms, D7 209 predicates, and boundary receipts F04 32, F05 18, F07 25, D08 11, EVIDENCE 10, all emitted predicates true; nested runtime audit passes both receipts. Round-23 has two parts: (1) it corrects the inaccurate Round-22 resolver documentation truth with unchanged production resolver code: cyclic negatives are typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath or mutation, while the separate valid positive returns status ok and ok true with baselinePath at the existing resolved dotted claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json, creates nothing and leaves tree/state unchanged; and (2) it fixes the bounded S1 JavaScript project-memory bestEffortPinState HTML type-1 token classifier in adapters/dsh/lib/project-memory-guard.js with explicit Python re.I literal-fold character classes for script/pre/style/textarea, plus deterministic real pinned-oracle differential/matrix/corpus tests only in adapters/dsh/test/project_memory_guard.test.js. No universal Python/JS regex parity beyond measured literals is claimed. These deterministic tests and landed code corrections add no installed-host patch, no official runtime arm/predicate count and no gate verdict, parity verdict, eligibility or promotion change beyond final R23 proof binding. F-TR-01 remains controlling: eligibility is human-maintained static declaration; audit/gates never compute it, and only final emitted-audited R23 receipts on this exact tree justify current measured counts/eligibility. D7, D8 and worktree_guard remain shadow/blocked/ineligible; EXT-F05 remains a documented external limit with no installed-host graceful turn ending. Frozen oracle verdicts are unchanged; earlier official evidence including Round 22 and all candidate/pre-freeze observations are superseded and historical. Completed independent review and acceptance outcomes recorded at finalization: (1) r17-independent-verifier report docs/review/dsh-parity-remediation-2026-12-17/reviews/final-independent-verification-r23.md, SHA-256 d6343a405e706ba55812e8164079534f843d7a51049c75e324d97c2d2f350b0c, 34152 bytes, 121 lines: CERTIFIED — CLEAN (PASS) for frozen tracked source, accepted official evidence aggregate and accepted rebound supplementary sidecar. This is a bounded technical certification based on its own hermetic Node 524 passed and Python 1542 passed / 1 skipped / 1 warning plus independent bounded oracle, regression, lifecycle, ownership, resolver and shell-admission probes. It expressly EXCLUDES the root closure files and did not review or certify them. (2) r21-architect-reviewer report final-peer-review-r23-architect.md, SHA-256 2a82531f6c524b99b65a3a0f3ca9d5aae395573ed0530f37f769008248acd234, 16242 bytes, 61 lines: CLEAN / READY; no new confirmed defects and no blocking, high, medium or low finding; F-ARCH-R21-01 remains closed_verified_not_a_defect; bounded JS type-1 Unicode correction and docs truth verified. (3) r21-security-reviewer report final-peer-review-r23-security.md, SHA-256 89d25e42589a6b429c00a8c9a583e4f81633a049df3f1d68ef4cd68f35772ebb, 19948 bytes, 108 lines: READY for the assigned security verify-only scope; no confirmed P0-P3 defect; SEC-R21-01 remains RESOLVED. (4) r21-runtime-reviewer report final-peer-review-r23-runtime.md, SHA-256 6bc4820316c55b7f2013cb26bc8049fee0d107c95c0bf5dc29c240454b3d76e3, 17006 bytes, 124 lines: READY for the scoped runtime review; no confirmed runtime or containment findings P0-P3 or nonblocking; R21-RT-01 remains resolved and verified closed for this HEAD. (5) r21-test-reviewer report final-peer-review-r23-test.md, SHA-256 4080b38d699b7eca1b9dfd21e4207be244a09aab92b460b7e760a94b4ab12351, 15642 bytes, 86 lines: PASS for the tests-and-truth lane; no confirmed P0-P3 defect; R22-DOC-TRUTH-01 and R21-T-01 resolved; this is not merge authorization or installed-host promotion. (6) anonymous general-purpose cold diff-only review archived verbatim as final-cold-review-r23.md, SHA-256 66a0974ab093e028cbaa4bbbc555e308c96ded63ce6cb3eaf5c7f8f4a4f1185d, 5240 bytes, 56 lines, reviewed base 949ea177dec34659740149205219693d4fe07c9f…head bbaee910: blocking nothing found in the inspected code that could be supported with a concrete failure scenario; suggestion nothing found; nitpick nothing found; no merge-blocking defect established within the reviewed scope. Lead accepted this cold review as clean. Its limits are explicit: the static diff review inspected only parts/subsets of 105 changed files and roughly 56k inserted lines and did not complete a line-by-line review of the remainder; it ran Node 524 passed and Python 1542 passed / 1 skipped / 1 warning plus git diff --check exit 0, but did not run mutation probes, installed-host runtime witnesses, archive/fixture regeneration, evidence verification or remote CI; passing suites are behavioral evidence, not a substitute for a full audit or host evidence. Its observed untracked warm-review document appearing under docs during the Python run was concurrent outside-run activity; no tracked or non-docs path changed and it is not a test-written path or defect. (7) Lead accepts the frozen Round-23 source, official R23 evidence and completed technical and peer review outcomes; Lead-owned final runs recorded above remain exit-0 Node 524 passed with zero failures/skips and full hermetic Python 1542 passed with one retained inventory-designated skip not counted as a pass and one unrelated third-party warning. Lead final acceptance is for the local zero-residual closure candidate on the remediation branch only and is NOT authorization for push, PR, tag, remote merge or edits to vendor, frozen or live state; none was performed or authorized. All 41 remediation closure rows remain final with zero open items. The separate short independent final-closure consistency check of the H1 predecessor is COMPLETED and was accepted by Lead: report docs/review/dsh-parity-remediation-2026-12-17/reviews/final-closure-consistency-r23.md, SHA-256 389bcb2178161a3b9fbbbba4a143067f215fed447fa9ebec54f5b91d36fc9458, 12007 bytes, 72 lines, returned the narrow verdict CONSISTENT — PASS only for the exact H1 candidate bytes it reviewed (closure JSON SHA-256 6d518c46484bf833e271ea565f1c147e27ed46ba740814fb67584923b630ebcf, 189662 bytes, 2735 lines; closure Markdown SHA-256 926c09606fe6da56a34a14668562a8c09dd78c2ba716666da6627315cd5e2a54, 201417 bytes, 1030 lines). That check is not a new full recertification and reran no suites. This H2 administrative insertion was made after that check to record its outcome and changes generatedAtUtc and this A31 summary; the changed H2 bytes are outside the H1-scoped verdict. The author strict read-only verification of this H2 JSON is recorded in the companion Markdown; Lead independent final mechanical verification/acceptance and any commit of H2 are separate and pending at author HANDOFF. No result, verdict or signature beyond the completed H1-scoped report is claimed for H2.

**Evidence references:** artifact: tools/parity_evidence/verify_closure.py; artifact: python/tests/test_parity_evidence.py; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/audit.json; artifact: docs/review/dsh-parity-remediation-2026-12-17/evidence/manifest.json; receipt: EV-RUNTIME-F01-ARMS; receipt: EV-RUNTIME-D7-CALLS.

**Observed commands (exit 0):**

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 203 passed, 1 warning in 5.05s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_contract_directives.py", "python/tests/test_turn_stop_contract.py", "python/tests/test_decode.py", "python/tests/test_engine.py", "python/tests/test_turn_stop_decoder.py", "python/tests/test_turn_stop_engine.py", "python/tests/test_dsh_adapter.py", "python/tests/test_dsh_legacy_frame.py", "python/tests/test_worker_capability.py", "python/tests/test_contract_events.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 31.15s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_project_memory_resolver.py", "python/tests/test_worker_private_state.py", "python/tests/test_worker_identity_private.py", "python/tests/test_worker_identity.py", "python/tests/test_doctor_github.py", "python/tests/test_event_coverage.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 217 passed, 1 warning in 146.61s (0:02:26).

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_tool_catalog.py", "python/tests/test_parity_evidence.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 14 passed, 1 warning in 49.65s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_boundaries.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 69 passed, 1 warning in 45.19s.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_parity_runtime_witnesses.py"]

- cwd .; exitCode 0; Author fresh Round-23 final-tree hermetic pytest run exited 0: 138 passed, 1 warning in 5.39s. All six modules ran in full.

        ["python3", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests/test_docs_claims.py", "python/tests/test_claim_matrix.py", "python/tests/test_gate_matrix.py", "python/tests/test_docs_unsupported.py", "python/tests/test_tier_declarations.py", "python/tests/test_docs_evidence_ledger.py"]

- cwd adapters/dsh; exitCode 0; Author fresh Round-23 final-tree clean-environment complete Node run exited 0: tests 524; suites 0; pass 524; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 17452.035709.

        ["node", "--test", "test/adoption_reconcile.test.js", "test/agent_memory_tool.test.js", "test/apply_patch_oracle.test.js", "test/approval.test.js", "test/c9_coexistence.test.js", "test/catalog_alias.test.js", "test/event_coverage.test.js", "test/forge_readiness.test.js", "test/handoff_verify.test.js", "test/harvest_root.test.js", "test/lifecycle.test.js", "test/native_ask.test.js", "test/pre_advisories.test.js", "test/project_memory_guard.test.js", "test/project_memory_integration.test.js", "test/state_confinement.test.js", "test/state_paths.test.js", "test/tasks.test.js", "test/team_confinement.test.js", "test/tool_catalog.test.js", "test/tool_normalization.test.js", "test/turn_stop.test.js", "test/turn_stopping.test.js", "test/wire.test.js", "test/worker.test.js", "test/worker_identity.test.js", "test/worker_private_state.test.js", "test/worker_socket_path.test.js"]

## 7. Documented external limits and honest boundaries

The following limits are closed_documented_external_limit: measured, bounded and owned by external host/pinned-contract behavior, not untriaged remediation work. They are not described as fixed or promoted.

- **EXT-F04 — closed_documented_external_limit.** Fresh read-only installed ASAR type/API evidence and the controlled real-adapter-wire plus real pinned-worker EV-BOUND-F04 receipt (32/32 predicates) prove the adapter handles the service contract: installed bash/pwsh/pty-send active and stopping shapes reach the pinned lead guard and steer once, workflow-only maps to workflow without lead steering, unknown/upstream raw controls stay uncounted, terminal/foreign/unowned are excluded, and absent/throwing/rejecting/invalid/hanging service yields visible JOBS_SERVICE_UNAVAILABLE without fabricated empty success. The fixtures are installed-shaped controlled services, not the live PACT runtime registry; live PACT plugin ctx service reachability and live LLM steering were not observed and are explicitly not claimed. This is a scoped external service-availability boundary, not an unfixed adapter defect.

- **EXT-F05 — closed_documented_external_limit.** Fresh installed host-contract proof and real-worker EV-RUNTIME-D7-CALLS/EV-BOUND-F05 receipts demonstrate the honest adapter boundary: PACT_TURN_STOP_GUIDANCE is carried in the strict deny reason; automatic host turn termination is neither claimed nor available at this boundary. EV-BOUND-F05 uses controlled synthetic direct-emit canonical inputs through the real wire and pinned worker, not a live installed-host invocation (liveInstalledHostInvocation false); calls 1–4 include incidental bootstrap_gate co-denials and are not claimed allowed. EV-RUNTIME-D7-CALLS separately proves real pinned calls 1–2 allowed and 3–4 denied only, calls 5–6 strict deny carrying structured turn_stop intent and bounded guidance. Receipt of that guidance by a live model/user and obedience are not measured. Shadow mode records structured non-enforcing diagnostic intent only and never steers. Round-17 origin attribution changes who may attach guidance or suppress steering, not the installed host graceful-end boundary: D7 and acceptance_stall_launcher remain shadow/blocked/ineligible, and receipt or obedience by a live model is not claimed.

- **EXT-F07 — closed_documented_external_limit.** Fresh pinned source hashes and real-worker EV-BOUND-F07 controls prove the single path tracks correctly and every ambiguous/multi/move/delete case emits PATCH_TRACKING_LIMITED, leaves native args untouched and tracks no partial path. This is an explicit pinned-hook limit, not an unfixed normalization defect.

- **EXT-D08 — closed_documented_external_limit.** Fresh ASAR hash and real-worker EV-BOUND-D08 controls prove the external interface boundary; docs-only warning discloses the limit with literal citations and runtimeWarnings is empty (the adapter forwards only provider/stopReason and discards semantic inputs). This is not semantic HANDOFF validation parity and the frozen scoped UNSUPPORTED_VERIFIED verdict is retained.

- **EXT-EVIDENCE — closed_documented_external_limit.** Fresh provenance proof finds archivePresent false for all nine declared receipts (four unique hashes). The rev1 hash dc5bb46aa8ece0a51511b2fff7ed4f613a65ae213e07819a31e5a3612e426f7a declared by six receipts RCPT-L8-015..020 is retained only in frozen historical reference files scripts/record-rev1.mjs and verification/second/replay-l8/source-scripts/record-rev1.mjs; they are outside any execution-time archive, are not new archive objects, do not prove pre-run retention and are not substituted for that proof. The declared hashes of RCPT-L8-025 (5b408569...), RCPT-L8-027 (0178108b...) and RCPT-L8-029 (422e8960...) are absent/unrecoverable. No bytes were synthesized; frozen evidence and old verdicts are untouched. The provenance caveat stays attached to the five affected historical EBDM rows TASK-01, TASK-02, LIF-01, LIF-02 and LIF-03; fresh archive-bound receipts EV-L8-015..019 establish the fixed archive path.

Additional boundaries disclosed inside closed_fixed items include: canonical pathname validation is point-in-time for cooperating same-UID agents and not inode/openat2/TOCTOU immunity; state_paths strict validation allows only intended current-uid or root-owned existing ancestors and refuses foreign ones before mutation; final existing state roots still require current-user ownership. Receipt/runtime supervision covers only commands through its owned supervisor; descendants that detach into another session/group and between-sample orphans can escape, and handled interruption is not protection against SIGKILL, os._exit or native crash. The bounded stdout reporting observer does not make direct fd, prebound or external writes transactional. AF-03..AF-06 are evidence-reading rulings, not claims that old corroborative data was freshly observed. None of these caveats leaves an open remediation row.

## 8. Rollback, compatibility and migration

Round 23 is a tracked source/test/documentation commit over its Round-22 ancestor b813470bff8c8064d83efb4ec5cd2b125d69a15c. Its product change is confined to the JavaScript pin-state Markdown type-1 classifier in adapters/dsh/lib/project-memory-guard.js; resolver production code is unchanged, and no data migration, persisted schema migration, feature flag, installed-host patch or on-disk upgrade step exists. Reverting the Round-23 commit restores the prior Round-22 behavior; rollback is not performed in this report and any replacement evidence binding would be required for the reverted tree. Earlier register actions retain their documented conservative compatibility: turn_stop schema capability is version-gated so older strict consumers reject incompatible envelopes instead of silently accepting them; unopted low-level worker helpers retain prior contracts; evidence is append-only in a new namespace with corrected receipts never overwriting frozen material; frozen earlier official evidence is never rewritten. The two excluded untracked closure report files may be replaced or removed without changing tracked source, official evidence or the frozen oracle; no rollback, push, PR, tag, remote merge or vendor/frozen/live-state edit is performed or authorized by this report.

## 9. Independent review, technical certification and Lead sign-off

The finalization author recorded the completed review outcomes after Lead finalization GO and, for the H2 insertion, the completed follow-up independent consistency check on the H1 predecessor. The author freshly measured the report files on disk: names, SHA-256 digests, byte counts and line counts below. All seven reports reside in the excluded review directory docs/review/dsh-parity-remediation-2026-12-17/reviews/ and are excluded review outputs, not official evidence receipts, oracle inputs or tracked truth. Each verdict is bounded to its assigned lane; none is a universal full-repository audit, installed-host live evidence or authorization for a remote merge. The technical certification in section 9.1 expressly excludes these root closure files; the final closure-consistency report in section 9.4 is narrower still and covers only the exact H1 predecessor bytes it reviewed, not H2.

### 9.1 Bounded technical certification — r17-independent-verifier

- **Report and measured identity.** final-independent-verification-r23.md; SHA-256 d6343a405e706ba55812e8164079534f843d7a51049c75e324d97c2d2f350b0c; 34,152 bytes; 121 lines.
- **Verdict.** **CERTIFIED — CLEAN (PASS)** for the frozen Round-23 tracked source, its accepted final official evidence aggregate and the accepted rebound supplementary sidecar.
- **Basis measured by that independent lane.** Its own hermetic runs reported Node 524 passed and full Python 1542 passed, 1 skipped, 1 warning; it also performed independent bounded oracle differentials, regression, lifecycle, ownership, resolver and shell-admission probes, and matched the actual official aggregate and sidecar bindings to disk. These are the verifier's lane results, separate from the author and Lead runs in section 3.
- **Explicit exclusion.** The report states that the root closure files were then still unaccepted author/lead-owned drafts, were not relied on to certify, and were not reviewed or independently certified. It states that a separate short closure consistency check may be requested after finalization and is outside that technical certification. Such a separate check was subsequently completed on the exact H1 predecessor bytes and is recorded in section 9.4; it does not alter or expand this technical certification and does not cover the H2 insertion.

### 9.2 Warm independent verify-only peer reviews

These four reports were produced by warm reviewers continuing their earlier independent lanes. All were accepted by Lead for the stated scoped outcomes.

- **Architecture and contract — r21-architect-reviewer.** final-peer-review-r23-architect.md; SHA-256 2a82531f6c524b99b65a3a0f3ca9d5aae395573ed0530f37f769008248acd234; 16,242 bytes; 61 lines. Verdict: **CLEAN — ready** for the frozen Round-23 architecture/contract surface, with no new confirmed defects and no blocking, high, medium or low finding. F-ARCH-R21-01 remains closed_verified_not_a_defect; the pinned sanitizer separation is real, the corrected resolvers documentation states the separate negative and positive contract outcomes accurately, and the bounded R23 S1 JavaScript pin-state fix is narrow, correct for the measured Python literal folds, tested against the real pinned oracle and explicitly not a universal parity claim. No architecture or contract change was requested. At its review cutoff it observed that the excluded closure mirrors were still bound to an older audit and required final publication to refresh to the final R23 audit; this finalized candidate does so.
- **Security — r21-security-reviewer.** final-peer-review-r23-security.md; SHA-256 89d25e42589a6b429c00a8c9a583e4f81633a049df3f1d68ef4cd68f35772ebb; 19,948 bytes; 108 lines. Verdict: **READY for the assigned Round-23 security verify-only scope**, with no confirmed P0-P3 defect in that scope; prior finding SEC-R21-01 remains RESOLVED on the tested JavaScript and Python branches, including non-strict repair and the actual root-owned platform prefix. It independently probed the matcher and ownership behavior on JavaScript and CPython 3.12.7, 3.13.14 and 3.14.6. Limits: targeted verify-only review, not a fresh full review, full-suite result or independent audit of the official evidence archive; its excluded report is not official evidence or merge authorization.
- **Runtime — r21-runtime-reviewer.** final-peer-review-r23-runtime.md; SHA-256 6bc4820316c55b7f2013cb26bc8049fee0d107c95c0bf5dc29c240454b3d76e3; 17,006 bytes; 124 lines. Verdict: **READY for the scoped Round-23 runtime review**, with no confirmed runtime or containment findings at P0-P3 or nonblocking level; R21-RT-01 remains resolved and verified closed for this HEAD. It reports that both worker implementations refuse root-owned existing final state roots and foreign ancestors before mutation while accepting legitimate owned and missing owned roots, and that the corrected classifier matches the pinned Python oracle over the measured bounded domain. Limits: the POSIX positive/refusal probes simulate process identity with euid/getuid overrides over files actually owned by uid 501; they do not create another OS user's files or claim real multi-user separation. Refused platform roots are genuinely uid 0. The excluded hard-coded platform-prefix creation test and pristine committed JavaScript ownership tests were not run in that lane because of its scratch-path restriction; the actual Node worker path was exercised independently instead.
- **Tests and truth — r21-test-reviewer.** final-peer-review-r23-test.md; SHA-256 4080b38d699b7eca1b9dfd21e4207be244a09aab92b460b7e760a94b4ab12351; 15,642 bytes; 86 lines. Verdict: **PASS for the tests-and-truth lane**, with no confirmed P0-P3 defect in the Round-23 scope. It reports the two tracked changes sound and their evidence non-vacuous: the new classifier tests fail against the prior JavaScript, the public resolver documentation truthfully separates cyclic negative outcomes from the separate valid positive baseline-resolution outcome, and R22-DOC-TRUTH-01 and R21-T-01 are resolved. Its review-time description of the closure as awaiting sign-off matched the earlier author draft state; the completed independent outcomes and Lead local acceptance are now recorded in this finalized candidate. Limits: tests-and-truth lane only, not merge authorization, other lanes' sign-off or installed-host promotion.

### 9.3 Anonymous cold diff-only review

The anonymous general-purpose cold reviewer report was archived verbatim as final-cold-review-r23.md; SHA-256 66a0974ab093e028cbaa4bbbc555e308c96ded63ce6cb3eaf5c7f8f4a4f1185d; 5,240 bytes; 56 lines. It reviewed the diff from base 949ea177dec34659740149205219693d4fe07c9f to head bbaee910c18d324385cd836d1ce56df091cbac52.

- **Reported findings.** Blocking: nothing found in the inspected code that could be supported with a concrete failure scenario. Suggestion: nothing found. Nitpick: nothing found. Merge-block statement: no merge-blocking defect established within the reviewed scope. Lead accepted this cold review as clean.
- **Coverage boundary.** The static diff review inspected only targeted parts/subsets, including listed hunks of the project-memory guard, tools, tasks, events and team libraries plus read-only comparisons to pinned Python logic. It states that the diff contains 105 changed files and roughly 56k inserted lines and that it did not complete a line-by-line review of the remainder, including bulk of several runtime, worker, evidence-tooling and test paths; it did not treat changed documentation or review prose as evidence. Passing suites are behavioral checks, not a substitute for that unexhausted review.
- **Checks it ran.** Its own logs record Node 524 passed, 0 failed, exit 0; Python 1542 passed, 1 skipped, 1 warning, exit 0; and git diff --check over the reviewed range exit 0 with empty output. It explicitly did not run mutation probes, installed-host runtime witnesses, archive or fixture regeneration, evidence verification, or remote CI.
- **Open question resolved as concurrent activity.** During its Python run an excluded warm review document appeared under untracked docs, changing the untracked docs count from 323 to 324. The cold report treated this as concurrent outside-run material, not a test-written path or a finding about the diff; no tracked or non-docs path changed. The author records it as concurrent review-output activity and not a product defect.

### 9.4 Lead final acceptance of the local closure candidate

Lead accepts the frozen Round-23 source, official Round-23 evidence and the completed technical and peer review outcomes recorded above. The recorded Lead final acceptance applies to the H1 predecessor of this local zero-residual closure candidate on the remediation branch only: exact H1 JSON SHA-256 6d518c46484bf833e271ea565f1c147e27ed46ba740814fb67584923b630ebcf (189,662 bytes, 2,735 lines) and exact H1 Markdown SHA-256 926c09606fe6da56a34a14668562a8c09dd78c2ba716666da6627315cd5e2a54 (201,417 bytes, 1,030 lines). It is **not** authorization for push, PR, tag, remote merge or edits to vendor, frozen or live state; none was performed or authorized. The author records this acceptance from the Lead finalization authorization; no cryptographic signature, remote-service approval or additional reviewer identity is fabricated. The H2 administrative insertion was authored afterwards to record the completed H1-scoped consistency check and update current hashes and generated time. Lead independent final mechanical verification/acceptance and any commit of H2 are separate and pending at author HANDOFF; the author does not claim Lead has already verified or committed H2. Lead-owned final runs remain the green measurements in section 3.2: Node exit 0 with 524 passed and zero failures or skips; full hermetic Python exit 0 with 1542 passed, 1 inventory-designated skipped test not counted as a pass, and 1 unrelated third-party warning.

| Role or review step | Final status at candidate generation |
| --- | --- |
| r17-independent-verifier technical certification | COMPLETED — CERTIFIED / CLEAN / PASS for frozen source, official aggregate and supplementary sidecar; explicitly excludes root closure files |
| r21-architect-reviewer warm review | COMPLETED — CLEAN / READY; no new defects; F-ARCH-R21-01 remains verified_not_a_defect |
| r21-security-reviewer warm review | COMPLETED — READY in scoped verify-only lane; no new P0-P3; SEC-R21-01 remains RESOLVED |
| r21-runtime-reviewer warm review | COMPLETED — READY in scoped runtime lane; no new findings; R21-RT-01 remains resolved |
| r21-test-reviewer warm review | COMPLETED — PASS tests-and-truth lane; R22-DOC-TRUTH-01 and R21-T-01 resolved |
| Anonymous cold diff-only reviewer | COMPLETED — no blocking, suggestion or nitpick found in inspected code; accepted by Lead as clean within disclosed bounded static scope |
| Lead final acceptance of local closure candidate | COMPLETED for H1 predecessor only — ACCEPTED local remediation branch; exact H1 hashes recorded in section 9.4; no push, PR, tag, remote merge or vendor/frozen/live-state edit authorized; does not assert Lead verification, acceptance or commit of H2 |
| Independent final-closure consistency check of H1 predecessor | COMPLETED and accepted by Lead — narrow verdict CONSISTENT — PASS only for exact H1 bytes; report final-closure-consistency-r23.md SHA-256 389bcb2178161a3b9fbbbba4a143067f215fed447fa9ebec54f5b91d36fc9458, 12,007 bytes, 72 lines; not a new full recertification, no suite reruns and no coverage of H2 |
| Author strict mechanical verification of H2 JSON | COMPLETED — read-only strict verifier exit 0; reportSha256 2fc076e42a6f9869a4af050d346fb09f4f8c68461e6933aabd8e0741f84b2326; details in section 9.5; author mechanical check only, not Lead acceptance or independent sign-off of H2 prose |
| Lead independent final mechanical verification/acceptance and any commit of H2 | PENDING / NOT CLAIMED at author HANDOFF — separate Lead follow-up after the H2 administrative insertion; the completed H1 consistency verdict does not cover H2 bytes |

The completed H1-scoped consistency check and the author mechanical verification of H2 concern only the excluded root report; they do not reopen any of the 41 remediation closure rows, alter any action status or evidence verdict, or extend the H1 verdict to H2. Lead independent final mechanical verification/acceptance and any commit of H2 remain Lead-owned and pending. The author has stored a canonical HANDOFF for Lead acceptance of H2 and does not self-complete the task.

### 9.5 Mechanical strict verification of finalized JSON

The read-only strict verifier tools.parity_evidence.cli verify-closure was run by the author against the finalized H2 JSON at 2026-12-18T23:30:37Z and exited 0 with pass true, ok true and readOnly true. It reports reportSha256 2fc076e42a6f9869a4af050d346fb09f4f8c68461e6933aabd8e0741f84b2326, 41 of 41 closure rows passed, 31 action checks passed, schema_audit_pass true, report_schema_pass true, closure_open_items 0, zero report schema errors, zero frozen mismatches, receipts final code hashes match true, receipts final host matches actual true, and host binding pass true. It confirms saved evidence audit equals fresh computation, with 75 receipts audited (68 owned plus 7 additive), 74 match plus one disclosed divergence, zero schema errors and zero warnings, and archive verification true for 41 objects and 75 references. The nested runtime audit passes with both receipts bound, and 70 receipts are bound to the final source and actual installed host; the seven boundary additive disclosures are unchanged. This section records the author mechanical verification of H2; it does not satisfy or replace Lead independent final mechanical verification/acceptance or any commit of H2, which remain separate and pending.

## 10. Finalization provenance

This H2 Markdown was rendered from the finalized machine-readable H2 closure JSON and directly rehashed final evidence artifacts at finalization time; its predecessor was H1. The closure JSON was generated at 2026-12-18T23:30:31Z with SHA-256 2fc076e42a6f9869a4af050d346fb09f4f8c68461e6933aabd8e0741f84b2326, 190,709 bytes and 2,735 lines. The SHA-256 digest and byte length of this Markdown file are reported to Lead and in the final HANDOFF after generation because a file cannot embed its own final digest. The H2 insertion updated only generatedAtUtc and the A31 summary in the excluded untracked JSON plus the matching narrative and self-references in this excluded untracked Markdown; tracked source, official evidence, the claims sidecar, the frozen oracle, the verifier and the H1-scoped review report were not modified by the author. No commit, push, PR, tag, remote merge or vendor/frozen/live-state edit was performed by this insertion. The record states the completed H1-scoped consistency PASS truthfully and keeps Lead independent final mechanical verification/acceptance and any commit of H2 pending.

