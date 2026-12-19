# Independent final verification — DSH behavioral parity remediation

**Reviewer:** rev-verifier (independent QA verifier; `pact-qa-engineer`)  
**Review time:** 2026-12-17 09:10–09:36 Asia/Shanghai  
**Reviewed worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`  
**Reviewed HEAD:** `d5ae1625196406b6b6e0369b15019ad5dfe30a95` (clean tracked tree; only untracked closure/review docs)  
**Reviewed closure artifacts:** `docs/review/dsh-behavioral-parity-remediation-closure.json` SHA-256 `7d644fb26852890f119c8c5371d6334f1e124d14f3300e81fc762b1be8970829`; `docs/review/dsh-behavioral-parity-remediation-closure.md` SHA-256 `1f3682128adbd7525394ef9af31a7f098638522b5d1045db1f777ea41684b734`

## Verdict

**FAIL — strict closure sign-off is blocked by one P1 (documentation truthfulness/reproducibility) finding.** The product remediation, evidence integrity, closure register and machine-verifiable claims all pass independent checks. However, the closure report's published reproduction preamble does not reproduce its claimed green full-suite results: two pre-existing tests conflict with environment variables that §3 says were exported to both suites. The green results are independently reproducible only after two environment deltas that the report does not disclose. A final report that claims zero failures under an unreproducible recipe is not truthful/complete as written.

| Gate | Result |
| --- | --- |
| Strict `verify-closure` (machine schema/audit/archive/fingerprint/frozen pins) | PASS |
| Closure register: 41 rows, allowed statuses only, zero open items | PASS |
| Action register: A01–A31 all verified, refs/commands present and resolvable | PASS |
| Fifteen frozen `DIFFERENT_ACTIONABLE` mappings | PASS |
| Evidence and claim-sidecar immutability | PASS (203 evidence/sidecar files unchanged) |
| Independent targeted remediation tests | PASS |
| Independent full Python suite with report's literal preamble | FAIL on one pre-existing hermeticity conflict (`test_cli.py:209`) |
| Independent full Node suite with report's literal preamble | FAIL on one pre-existing hermeticity conflict (`harvest_root.test.js:40`) |
| Full suites after recording the two environment deltas | PASS — Python 1290 passed/1 skipped; Node 388 passed |
| Closure report §3/§7 reproduction truthfulness | **FAIL — P1 below** |

## Findings (severity-ranked)

### P1 — Blocking: closure report's reproduction recipe cannot produce the claimed green full runs

**Locations:** `docs/review/dsh-behavioral-parity-remediation-closure.md:59-70` (§3 preamble and claim that Node inherits those roots), `:255-268` (§7 full-run table and logs), and closure JSON action `A31.summary`; upstream plan `docs/plans/dsh-behavioral-parity-remediation.md:258-267` (§7.0 preamble). Underlying pre-existing tests: `python/tests/test_cli.py:206-211` (assertion at line 209) and `adapters/dsh/test/harvest_root.test.js:32-41` (assertion at line 40), with production behavior at `adapters/dsh/index.js:724-731`.

**Scenario A — Python.** The closure preamble exports `PACT_HOME="$PACT_TEST_ROOT/pact-home"` and `CLAUDE_CONFIG_DIR="$PACT_TEST_ROOT/claude-config"`. `pact_harness.paths` gives `PACT_HOME` precedence; `pact paths --json` then reports `state_root_source: "PACT_HOME"` and a state root not ending in `.pact`. `test_paths_json_reports_separate_memory` requires `state_root.endswith('.pact') or 'CLAUDE_CONFIG_DIR' in state_root_source`, so the literal preamble fails. The assertion output is `assert (False or 'CLAUDE_CONFIG_DIR' in 'PACT_HOME')` at `python/tests/test_cli.py:209`.

**Scenario B — Node.** The same preamble exports a non-empty `CLAUDE_CONFIG_DIR`. `exportHarvestRoot` deliberately refuses to overwrite an operator-provided value (`index.js:724-731`: `if (existing) ... return { set: false, value: existing }`). The pre-existing test asserts `result.set === true` at `harvest_root.test.js:40` using a copy of `process.env`, so it fails whenever the parent has `CLAUDE_CONFIG_DIR` set — including the report's preamble. This is by-design preservation behavior, not a producer bug; the test simply assumes an unset variable.

**Exact independent reproduction (worktree package import verified).** Fresh short root under `/tmp`, literal closure preamble and `PYTHONPATH="$PWD/python/src:$PWD"` from the worktree root; `python3 -B -c 'import pact_harness; print(pact_harness.__file__)'` printed `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src/pact_harness/__init__.py`.

```text
$ python3 -B -m pytest -q -p no:cacheprovider python/tests/test_cli.py::test_paths_json_reports_separate_memory
FAILED ... AssertionError: assert (False or 'CLAUDE_CONFIG_DIR' in 'PACT_HOME')
E   AssertionError: assert (False or 'CLAUDE_CONFIG_DIR' in 'PACT_HOME')
python/tests/test_cli.py:209: AssertionError
1 failed, 1 warning in 0.11s   [exit 1]
$ env -u PACT_HOME python3 -B -m pytest -q -p no:cacheprovider python/tests/test_cli.py::test_paths_json_reports_separate_memory
1 passed, 1 warning in 0.08s   [exit 0]
$ cd adapters/dsh && node --test test/harvest_root.test.js
✖ an agent-shell-equivalent process resolves the seeded session dir (3.580666ms)
ℹ tests 4 / pass 3 / fail 1   [exit 1]
$ cd adapters/dsh && env -u CLAUDE_CONFIG_DIR node --test test/harvest_root.test.js
ℹ tests 4 / pass 4 / fail 0   [exit 0]
```

**Full-suite observations.**

* Independent full Python under plan-style isolated roots with `PACT_HOME` set to a non-`.pact` scratch directory, `PYTHONPATH="$PWD/python/src"`: `python3 -B -m pytest -q -p no:cacheprovider python/tests` → **exit 1, `1 failed, 1289 passed, 1 skipped, 1 warning in 492.07s`**. Sole failure: `python/tests/test_cli.py::test_paths_json_reports_separate_memory` at line 209. The closure preamble's `pact-home` ends the same way (the literal-preamble isolated run above confirms it); the green run below differs only by using a `.pact`-suffixed `PACT_HOME`.
* Independent full Node #1 under plan-style default `mktemp -d` root under `/var/folders/...`: `node --test test/*.test.js` → **exit 1, 388 tests, 362 passed, 26 failed, 0 cancelled, 0 skipped, 100365 ms**. 21 failures were `OSError: AF_UNIX path too long` from worker socket binds plus socket path `EINVAL` under the long macOS temp path. The closure report's short `/tmp/pact-closure-author-XXXXXX` root corrects this part of the plan preamble; this finding does not fault closure §3 for using `/tmp`, but the plan §7.0 preamble remains non-reproducible as written.
* Independent full Node #2 under a short `/tmp/rvjs.XXXXXX` root with closure-style isolation and `CLAUDE_CONFIG_DIR` exported: **exit 1, 388 tests, 387 passed, 1 failed, 0 cancelled, 0 skipped**; sole failure `test/harvest_root.test.js:40` (`result.set` actual `false`, expected `true`).
* **Green with explicitly recorded deltas.** Python, same short `/tmp` root and worktree `PYTHONPATH`, but `PACT_HOME="$ROOT/.pact"` (only change vs closure preamble; `CLAUDE_CONFIG_DIR` still exported): `python3 -B -m pytest -q -p no:cacheprovider python/tests` → **exit 0, `1290 passed, 1 skipped, 1 warning in 260.98s (0:04:20)`**, log `/tmp/rev-verifier-full-pytest-green.log`; import line in that log confirms the worktree package. Node, same short `/tmp` root and worktree `PYTHONPATH`, with `env -u CLAUDE_CONFIG_DIR node --test test/*.test.js` → **exit 0, tests 388, pass 388, fail 0, cancelled 0, skipped 0, 29017.096 ms**, log `/tmp/rev-verifier-full-jstest-green.log`.
* Both pre-existing tests are untouched by remediation (`git diff --stat b8c3f27..HEAD -- python/tests/test_cli.py adapters/dsh/test/harvest_root.test.js` is empty); these are not product regressions. The closure's own lead logs `/tmp/pact-lead-final-run5/python.log` (`1290 passed, 1 skipped ... in 176.17s`) and `node.log` (`tests 388 / pass 388 / fail 0`) genuinely show green observations, and the lead scratch directory contains `home-python/.pact`, consistent with a `.pact`-suffixed `PACT_HOME`. But the report nowhere states the differing `PACT_HOME` or that Node must run without `CLAUDE_CONFIG_DIR`; §3 instead says “Hermetic Python runs used this preamble” and “Node also inherits those isolated roots,” and §7 says “All commands below exited 0.” A reader applying §3 verbatim gets failures in both suites.
* The upstream plan §7.0 is worse as written: it also omits `PYTHONPATH` (without it an editable install resolves to the older primary checkout and produces 7 collection `ImportError`s, e.g. `PrivateDirError` at old `pact_harness.runtime.worker_identity`), sets `PACT_HOME=.../pact`, and selects a long default temp root. Closure §3 already fixes the first and third; it must also document the two remaining environment constraints and align JSON `A31` with them.

**Required correction before sign-off.** Either (a) amend closure report §3/§7 and JSON `A31` to publish the exact green-run environment (Python `.pact`-suffixed `PACT_HOME` or unset `PACT_HOME`; Node invoked with `CLAUDE_CONFIG_DIR` absent; short `/tmp` root; worktree `PYTHONPATH`), with the pre-existing test names and why they are environmental, and then re-run strict `verify-closure` to record the new report hash; or (b) change the tests/product to tolerate the preamble. Option (b) alters source/fingerprint and would require re-emitting evidence. Do not leave §3 claiming a single preamble reproduces all full runs when it does not.

### P3 — Advisory: full-suite logs are ephemeral and outside archived evidence

`closure.md:267-268` cites `/tmp/pact-lead-final-run5/python.log` and `node.log`. I confirmed both exist and match the quoted counts, but they are not under the worktree/archive and are not hashed evidence refs of `A31` (which references verify tool/tests/audit/manifest/runtime receipts). This does not invalidate closure because independent runs reproduce the results after the documented environment deltas; packaging the logs (or a hash/manifest) with closure would make `A31` durable. Related: strict `verify-closure` itself does not rerun tests (it says so at `closure.md:57,273`); test truthfulness rests on observed runs.

## Checks that passed

### 1. Strict closure verification (read-only)

Executed exactly from the reviewed worktree:

```bash
python3 -B -m tools.parity_evidence.cli verify-closure \
  --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence \
  --report docs/review/dsh-behavioral-parity-remediation-closure.json
```

Exit 0, stderr empty, stdout saved `/tmp/rev-verifier-verify-closure.json` (14,290 bytes). Result: `ok:true pass:true readOnly:true schema_audit_pass:true report_schema_pass:true errors:[]`; `closure_rows_checked:41`, `closure_rows_passed:41`, `closure_rows_total:41`, `closure_open_items:0`; counts `closed_fixed:32`, `closed_verified_not_a_defect:4`, `closed_documented_external_limit:5`; `actions_checked:31`, `action_checks_passed:true` (all 31 `status: verified`, all `errors:[]`). `reportSha256` equals `7d644fb26852890f119c8c5371d6334f1e124d14f3300e81fc762b1be8970829`; `verifiedAtUtc: 2026-12-17T01:24:01Z`.

Evidence audit: `receiptsAudited:75`, `auditedOwnedCount:68`, `auditedAdditiveCount:7`, `comparisonResults:{match:75}`, `schemaErrors:0`, `warningCount:0`, `warningsDispositioned:true`, `savedMatchesFresh:true`, `evidenceAuditSha256:e67bd2affa9f5e2c75701faa3ed6c487e59dbee7e586f4d98f8a5df0b6840ef6`; archive `archive_verify:true errors:0 objectCount:21 receiptReferenceCount:75`. Final code: `currentHead` = `baselineHead` = `head` = `d5ae1625196406b6b6e0369b15019ad5dfe30a95`, `headAccepted:true`, `sourceTreeFileCount:337`, `sourceTreeSha256:c6ae719622960259c5c5f82140467cf7a47560eeb308eaad373894e552b9db7a`, `manifestBaselineMatchesFinalSource:true`, `receiptsBoundToFinalSourceCount:70`, `staleReceipts:[]`. Seven additive receipts without a per-receipt source digest are explicitly disclosed (`EV-AF01-ORIGINAL`, `EV-AF01-RETRY`, `EV-BOUND-D08`, `EV-BOUND-EVIDENCE`, `EV-BOUND-F04`, `EV-BOUND-F05`, `EV-BOUND-F07`); verifier accepts them via inventory/owned audit/archive/owner hash evidence, not a fabricated digest. Frozen verification: `frozen_mismatches:0`, `frozenMismatches:[]`, 63 receipt files, 282 raw artifacts, 3,362,876 raw bytes verified. Runtime witnesses: present, 9 files / 693,789 bytes / digest `7173f5fad8aaa028e6ee93872835b2c65686076d439d9c7f28159991bd16fc81`, receipts `EV-RUNTIME-D7-CALLS` (209 predicates, match) and `EV-RUNTIME-F01-ARMS` (379 predicates, match), archive verify true, audit saved matches fresh.

### 2. Independent structural/truth audit of closure JSON

* 41 unique closure IDs exactly match the report's §8 traceability table in order and status. Every status belongs to the three allowed final statuses; no open/deferred/residual/follow-up status or missing closureEvidence/scope. String scan found no `deferred`, `residual`, `follow-up`, `followup`, or `unresolved`; `TODO` occurrences are only Node's `0 todo` count; `pending` refers only to historical npm registry propagation recorded by docs-truth row T-08; `UNKNOWN`/unknown occurrences are only disposition/historical caveats. `closure_open_items:0`.
* 31 unique actions exactly `A01`–`A31`; all `status:"verified"`, 60 command entries all `exitCode:0`, `cwd` only `.` or `adapters/dsh`, every referenced test path and cwd exists, every action has non-empty evidenceRefs and commands. All actions except A31 (the closure-verification action) are referenced by at least one row. No row references a missing action.
* Evidence refs: 101 artifact refs (77 distinct paths) all exist; 34 receipt refs (22 distinct IDs) all exist and belong either to the main audit's 75 receipts or the runtime-witness audit's 2 receipts. No dangling ref.
* `frozenVerdictMappings`: exactly the 15 expected frozen `DIFFERENT_ACTIONABLE` row IDs (`EVT-tool.fail`, `GATE-merge_guard_pre`, `GATE-dispatch_gate`, `GATE-task_claim_gate`, `GATE-handoff_ordering_gate`, `GATE-stop_background_gate`, `GATE-acceptance_stall_launcher`, `HOOK-merge_guard_post`, `HOOK-pin_marker_writer`, `TOOL-ralph`, `TOOL-workflow`, `BYPASS-UNCATALOGED-ALIAS`, `STATE-PROJECT-MEMORY`, `NFR-01-state-permissions`, `NFR-02-path-symlink-boundaries`), one mapping each, all closure targets/related IDs valid.
* `dispositions.json`: 4 findings (AF-03…AF-06), all closed, all verified-not-a-defect, verdict changes 0, existing-test-result dependencies 0. Claim corrections sidecar hash `53b700eda3974a7971e076827fdc05c7c3698929589cfa8847c6f067bd8bc505` matches the expected pin; `completeness:complete`, 8 corrections D1–D8. Frozen report pins and audit verified by the strict command above.
* These checks confirm the register is closed and internally consistent; they do not by themselves prove every narrative before/after sentence. Product behavior was independently exercised by the suites below, with prior independent lane reviews covering domain-specific before/after and docs-truth analysis.

### 3. Independent test execution

All runs used fresh scratch roots outside live user state and `PYTHONDONTWRITEBYTECODE=1`; worktree import/location was verified. Targeted run over the remediation contract/decoder/engine/worker/security modules with worktree `PYTHONPATH`: **231 passed, 1 warning in 35.63s**. Full runs: Python **1290 passed, 1 skipped, 1 warning in 260.98s**; Node **388 passed, 0 failed, 0 skipped in 29.017s**, under the recorded green environment described in the P1 finding. The one Python skip was not named by the quiet run; closure attributes it to the inventory-designated expected skip (the independent green pass count matches the closure's 1290 + 1 skipped and the lead log's count). Author-targeted counts in §7 are consistent with full-run pass counts; I did not separately rerun each of the six author groups/subsets.

### 4. Immutability and scope discipline

Initial SHA-256 snapshot covered all 204 files then under `docs/review/dsh-parity-remediation-2026-12-17/` (202 evidence files + claims sidecar + peer cold-review record). After all runs, all 202 evidence files and the claims sidecar still match; only the peer-owned `review-phase2/cold-r01-record.md` changed concurrently (not evidence). Evidence root file count remains 202. HEAD remained `d5ae1625…`; tracked source has no edits (`git status --short` shows only the untracked closure reports and review namespace). This verifier wrote only this file and scratch logs under `/tmp`; official receipts/evidence were never regenerated or modified. Reviewed closure JSON/MD hashes and mtimes (09:21:05 / 09:23:14 local) were unchanged at review end. If the remediation owner edits them for the P1 correction, strict verification and hash-bound sign-off must be refreshed.

## Coverage boundary

* Independently executed: strict machine verifier; structural/reference audit of all 41 rows, 31 actions, 15 mappings; complete hermetic Python and Node suites under both failing literal-preamble and adjusted green environments; targeted isolated reproductions of both preamble conflicts; evidence/sidecar hash immutability.
* Relied on the frozen validated artifacts and strict verifier for: exact frozen evidence provenance/lineage details, archive object content against pinned frozen report, and historical status semantics. Relied on the suite results for runtime witness behavior; did not manually re-derive every predicate in the two runtime receipts or regenerate official E receipts.
* Did not edit product code/tests/evidence, did not approve closure on behalf of the lead, and did not review other reviewers' reports before writing this verdict. No unresolved product regression was found; sign-off is blocked solely by the P1 report-reproducibility truth defect (plus the P3 durability advisory).
