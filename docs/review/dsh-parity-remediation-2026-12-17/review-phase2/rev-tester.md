# Phase-2 independent test review — `rev-tester`

**Review target:** committed source `HEAD` `d5ae1625196406b6b6e0369b15019ad5dfe30a95` in worktree `dsh-parity-remediation-2026-12-16`.  
**Reviewer:** `rev-tester` (independent test-engineering review, task #87).  
**Scope boundary honored:** read-only against tracked source, official evidence namespace, closure artifacts and frozen inputs. Scratch files were written only under `/tmp/rvt*`. The only file written in the worktree is this report.

## Verdict at the reviewed snapshot

**Changes requested before the zero-residual closure is supportable.** I found no functional failure in the shipped DSH pin-alias behavior in my direct spot-check, and the full JavaScript suite passes in a clean environment. However, the closure makes a verification claim that the committed test suite does not contain, several newly committed Python tests fail from a clean exported `HEAD`, the plan's acceptance preamble deterministically fails under its own environment, and one new ownership-lock test is timing-sensitive. These are evidence-integrity and test-quality defects, not claims that the production code is broadly broken.

| ID | Severity | Area | Finding |
|---|---|---|---|
| T1 | **HIGH** | Closure evidence integrity | Mandated A06 real-writer oracle test is absent; closure nevertheless reports A06 verified and F-03 closed on “real pinned writer oracle hash matches”. |
| T2 | **HIGH** | Test portability / CI | Committed boundary/evidence tests fail from a clean `git archive HEAD` because they require untracked evidence and a sibling analysis worktree. |
| T3 | **MEDIUM** | Reproducibility | Plan §7.0 acceptance environment deterministically fails `test_paths_json_reports_separate_memory` because it exports `PACT_HOME` with a `/pact` basename; ambient `CLAUDE_CONFIG_DIR`, socket path length and import-path assumptions add further failures. |
| T4 | **MEDIUM** | Test determinism | `project_memory_guard.test.js` ownership-lock test asserts at least two contention attempts inside a 140 ms budget while each attempt may spawn `ps`; reproduced intermittently and deterministically with a slow `ps`. |

---

## T1 — HIGH — missing A06 acceptance witness and unsupported closure statement

### Required evidence

The plan at `docs/plans/dsh-behavioral-parity-remediation.md:316` requires both:

- the named tests `native_pin_alias_maps_skill`, `native_prune_alias_maps_skill`, `explicit_skill_wins`, `unrelated_skill_not_mapped`; and
- “real pinned writer oracle hash equality test `pin_marker_writer_alias_matches_raw_oracle` passes with fresh scratch state + full hash recorded by A31.”

The negative-control sentence also explicitly calls for real-writer outcomes on missing Pinned Context and already-pinned documents.

### Observations

1. Repo-wide search for `pin_marker_writer_alias_matches_raw_oracle` finds only the plan line above. No committed or untracked test defines or calls it.
2. `python/tests/test_dsh_adapter.py` is unchanged against `HEAD` and contains no pinned-writer oracle. There is no test in `python/tests/` or `adapters/dsh/test/` that invokes `vendor/pact-plugin/pact-plugin/hooks/pin_marker_writer.py` through the DSH normalized frame.
3. `adapters/dsh/lib/tools.js:77-78` defines `SKILL_HOOK_ALIASES`; `adapters/dsh/test/tool_normalization.test.js:119-159` tests the pure argument-map function only. Those tests did pass in the full Node run, but they are not the promised real pinned-writer hash equality witness.
4. The draft `docs/review/dsh-behavioral-parity-remediation-closure.json` (as observed at 09:21–09:24 local) lists A06 `status: verified` and its summary says “…with real pinned writer-oracle controls”. Its `closure_rows` entry F-03 says the real pinned writer oracle hash matches. The generated closure Markdown repeats the claim at lines 283 and 356.
5. The only external receipt A06 cites is `EV-L5-005`. That receipt's actual Node command reads `t.TOOL_ALIASES` (the three runtime tool-name aliases) and prints `aliasCount`, `aliasKeys`, `canonicalNamesCount`. It does not read `SKILL_HOOK_ALIASES`, run `normalizeArguments`, invoke `pin_marker_writer.py`, or compare any document hash. Its `aliasTableRead` control is unrelated to the pin-marker oracle.

### Independent functional spot-check (does not replace the missing test)

To distinguish “missing test / overstated evidence” from “feature broken”, I invoked the **real pinned writer** with isolated `HOME`, config, PACT_HOME and scratch projects. Fixture was a canonical managed document with a non-empty `## Pinned Context` section. Frames had the DSH-synthesized shape and the mapped `tool_input` was produced by the real `adapters/dsh/lib/tools.js::normalizeArguments('Skill', ..., 'skill')`:

- Raw upstream oracle frame, `tool_input.skill = "PACT:pin-memory"`: writer exit 0, 459 bytes, SHA-256 `29291965b64961691bb790b2fe25e3a06eb7a85fc0bf70c30ee7f9c5457eaf3b`; marker pair inserted around the pinned section, surrounding bytes intact.
- DSH native `{name: "pact-pin-memory"}` normalized to `{name: "pact-pin-memory", skill: "PACT:pin-memory"}`: exit 0, 459 bytes, same full SHA-256; `diff` against raw is empty.
- Unmapped DSH native `{name: "pact-pin-memory"}` control: exit 0, document stays at its pre-write 393 bytes, SHA-256 `74066c63931ae9eac080629b35e134db8a13103cbcd22edfb43c03d5b538d201`. This is the expected no-write control on this fixture.
- Repeated for `PACT:prune-memory`: raw and normalized frames both exit 0, both produce identical 418-byte documents with full SHA-256 `6b45a0e023ebfd2cbd1ecec958b72ec085c51670ec184f4fd7afbe08a8a9fa7f`.

Scratch evidence remains at `/tmp/rvt-a06/{raw,dsh,native}/.claude/CLAUDE.md` and `/tmp/rvt-a06-prune/{raw,dsh}/.claude/CLAUDE.md` during this session. This was a direct process-level probe with a hand-assembled frame matching the adapter, not a committed regression test and not a claim that the full worker dispatch path was exercised. It shows the behavior works for the two positive mapped commands on a realistic managed document; it does not cure the absent test or unsupported closure sentence.

### Impact and recommendation

The final gate can report A06 verified even if someone later removes or breaks the alias mapping with respect to actual pinned-hook side effects, because the promised oracle never runs. More immediately, the closure currently asserts a verification event that did not occur. Add the named oracle test (real pinned writer, raw-versus-normalized document full-hash equality for both aliases, absent-mapping control, fresh scratch state), re-emit whatever evidence/final binding governance requires, and only then retain the closure sentence. If the team instead changes the acceptance contract, it must do so explicitly through plan/claim governance rather than silently reporting the witness as passed.

---

## T2 — HIGH — committed boundary/evidence tests cannot pass from a clean checkout

### Reproduction

Export only committed bytes, then run the relevant committed tests with a clean environment and the exported tree on `PYTHONPATH`:

```sh
git archive HEAD | tar -x -C /tmp/rvt-clean
# cwd=/tmp/rvt-clean; env: isolated HOME/PACT_HOME/DSH_HOME/TMPDIR/XDG_CONFIG_HOME,
# PYTHONPATH=/tmp/rvt-clean/python/src, PACT_PLUGIN_ROOT=/tmp/rvt-clean/vendor/pact-plugin/pact-plugin,
# PYTHONDONTWRITEBYTECODE=1, CLAUDE_CONFIG_DIR unset
python3 -m pytest -q python/tests/test_parity_boundaries.py python/tests/test_parity_evidence.py \
  -k 'boundary_generated_receipts_mirrors_schema_and_honest_limits or ext_evidence_links or fca_scope_statements or dispositions_recompute_closed_counts or verify_closure_positive or cli_dispositions' --tb=short
```

Result (`/tmp/rvtc/clean-portability.log`): `1 failed, 31 deselected, 1 warning, 5 errors in 3.48s`, exit 1.

### Causes in the committed tree

- `python/tests/test_parity_boundaries.py:25` fixes `REAL_EVIDENCE` to `docs/review/dsh-parity-remediation-2026-12-17/evidence/provenance`, an untracked review artifact absent from a clean checkout. Selected boundary tests raise `FileNotFoundError` for that path.
- `tools/parity_evidence/dispositions.py:26` (`default_frozen_report`) resolves the frozen report through a sibling worktree of the current checkout. In `/tmp/rvt-clean` it looks for `/private/tmp/dsh-behavioral-parity-analysis-2026-12-16/docs/review/dsh-behavioral-parity-2026-12-16/...`, which does not exist. The CLI dispositions case reports `generate failed: frozen evidence namespace absent`, and disposition tests fail with `DispositionInputError: required frozen artifact unreadable/invalid`.

These files are tracked at `HEAD`; their green result in this review worktree depends on locally present untracked evidence and the neighboring analysis worktree. That is not a portable test suite and would be red in clean CI. Recommendation: make committed tests self-contained with small checked-in fixtures/temp trees (or mock the frozen-report root for unit coverage), and keep live evidence-namespace audits as a separate explicit operation. Do not silently skip the failures without documenting the intended CI contract.

---

## T3 — MEDIUM — plan §7.0 acceptance environment is not reproducible and deterministically fails

The plan's preamble (lines 258-267) exports `PACT_HOME="$PACT_TEST_ROOT/pact"` with basename `pact`, exports `CLAUDE_CONFIG_DIR="$PACT_TEST_ROOT/claude"`, uses `mktemp -d`, and adds no `PYTHONPATH`/`PACT_PLUGIN_ROOT`.

### T3a — deterministic failure caused by `PACT_HOME` basename

`python/tests/test_cli.py:209` asserts:

```python
assert payload["state_root"].endswith(".pact") or "CLAUDE_CONFIG_DIR" in payload["state_root_source"]
```

With the plan's environment, `pact paths --json` correctly reports the explicit `PACT_HOME` override: `state_root=/tmp/rvt-cli/pact`, `state_root_source=PACT_HOME`. The assertion rejects that valid override. Targeted run with the exact plan variables plus isolated `PYTHONPATH`: `1 failed, 1 warning in 0.05s`, exit 1. With `PACT_HOME` and `CLAUDE_CONFIG_DIR` unset (isolated HOME): `1 passed in 0.03s`, exit 0. Including `CLAUDE_CONFIG_DIR` does not rescue it because `PACT_HOME` takes precedence and the source string is `PACT_HOME`.

My full independent Python run used a clean environment with explicit `PACT_HOME=/tmp/rvtpy3/pact`, `CLAUDE_CONFIG_DIR` unset (to avoid the known harvest conflict), isolated HOME/DSH_HOME/TMPDIR/XDG, `PYTHONPATH=<WT>/python/src`, `PACT_PLUGIN_ROOT=<WT>/vendor/pact-plugin/pact-plugin`, `PYTHONDONTWRITEBYTECODE=1`:

```text
FAILED python/tests/test_cli.py::test_paths_json_reports_separate_memory
1 failed, 1289 passed, 1 skipped, 1 warning in 415.28s (0:06:55)
PYTEST_EXIT:1
```

Log: `/tmp/rvtpy3/pytest.log`. The test and CLI are unchanged at `HEAD` (`git diff HEAD -- python/tests/test_cli.py python/src/pact_harness/cli.py` is empty), so this is not a product regression introduced by remediation; it is a deterministic incompatibility between the documented acceptance environment and an existing tracked test. Closure action A31 reports a lead full-suite pass of 1290/1291 exit 0, so either the lead used a different environment than §7.0 specifies or that run is not reproducible from the documented procedure. Record the exact environment and align it with the plan.

### T3b — exported `CLAUDE_CONFIG_DIR` breaks a harvest test

`adapters/dsh/test/harvest_root.test.js:40` (`an agent-shell-equivalent process resolves the seeded session dir`) reads the ambient config dir. Targeted result with `CLAUDE_CONFIG_DIR=/tmp/rvth/claude`: exit 1, `pass 0 fail 1` (`/tmp/rvth/with.log`). Same test with `CLAUDE_CONFIG_DIR` unset: exit 0, `pass 1` (`/tmp/rvth/without.log`). A full JS run with that variable set failed this test; my clean full JS run without it passed all 388. The plan explicitly instructs the conflicting export.

### T3c — default scratch root can exceed AF_UNIX path limit

With a default-length `mktemp -d` root under `/private/tmp`, worker startup was observed to fail with `OSError: AF_UNIX path too long` (worker socket path exceeded platform limit). A short `/tmp/...` root avoids it. The plan's unconstrained `mktemp -d` root is therefore not reliably runnable on this host.

### T3d — import resolution relies on ambient editable install

Running from the worktree under the environment I inherited produced 8 collection `ImportError`s for symbols missing from the main checkout to which the ambient editable install pointed. Setting `PYTHONPATH=<WT>/python/src` resolved this. The plan exports no `PYTHONPATH`, so its procedure silently depends on which checkout the environment's editable installation happens to target.

**Recommendation:** make the acceptance procedure a checked-in or explicitly documented hermetic runner with exact env exports including import path and short scratch root; fix `test_paths_json_reports_separate_memory` to accept an explicit `PACT_HOME` override (or test relative to the expected source), and fix the harvest test's ambient-config coupling. Re-run from the documented procedure before final closure.

---

## T4 — MEDIUM — ownership-lock contention test is timing-sensitive

`adapters/dsh/test/project_memory_guard.test.js:331` asserts `blocked.attempts >= 2` after a contender with a short timeout. Observed as a real intermittent failure in an earlier full JS run: 386 passed, 2 failed (one was T3b), with this assertion false after roughly 356 ms; the assertion takes the contender's configured lock timeout. The clean full run passed the same test, so it is nondeterministic under normal host load.

**Mechanism:** `adapters/dsh/lib/project-memory-guard.js` `acquireOwnershipLock` (around lines 577-745) sets `deadline = Date.now() + timeout` and increments `attempts` at the loop top. On `EEXIST` it evaluates stored-lock staleness; on darwin `processStartIdentity(stored.pid)` calls `spawnSync('ps', ['-o', 'lstart=', '-p', String(pid)], {timeout: 1500})` (around line 540). After that probe returns, the loop checks `remaining = deadline - Date.now()` and returns `LOCK_TIMEOUT` when expired. The test's contender budget is 140 ms with 20 ms poll. If the first `ps` spawn alone consumes the budget, the function correctly times out but returns `attempts === 1`, failing the test's attempt-count expectation.

**Deterministic reproduction:** prepend `/tmp/rvt-ps/bin` to `PATH` with wrapper `#!/bin/sh\nsleep 0.2\nexec /bin/ps "$@"`; the targeted Node test exits 1 at the same assertion (`/tmp/rvt-ps/slowps.log`). A healthy product timeout is being mistaken for insufficient retry count. Recommendation: inject the clock/process-start lookup for this test (or a test-only short probe seam), or assert the blocked outcome and bounded timeout without requiring two completed `ps` probes inside 140 ms. I found no evidence that the lock fails open or loses exclusion; this finding is test determinism, not a lock-safety vulnerability.

---

## Process observation O1 — `verify-closure` pass is structural, not verification of test claims

Against the reviewed draft, the CLI `verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json` returned exit 0 and `pass: true`, `ok: true`, `rows_total/checked/passed: 41/41/41`, `report_schema_pass: true`, `action_checks_passed: true`, `frozen_mismatches: 0`, errors `[]` (captured `/tmp/rvt-closure.json`). That green result coexists with T1 because the verifier checks schema, references, pins and structural bindings, not whether a prose summary's claimed test exists. This is not itself a defect in a structural verifier, but closure consumers must not cite its green result as semantic proof that every acceptance witness ran. Adding a semantic cross-check for named acceptance tests, or at minimum manual evidence review, is advisable for the final gate.

---

## Confirmed passes and explicit nothing-found lines

- **Full JavaScript suite clean-environment PASS:** from `WT/adapters/dsh`, `node --test test/*.test.js` with isolated HOME/PACT_HOME/DSH_HOME/TMPDIR/XDG, `CLAUDE_CONFIG_DIR` unset, worktree `PYTHONPATH` and pinned `PACT_PLUGIN_ROOT`: tests 388, pass 388, fail 0, cancelled 0, skipped 0, duration 37990.538708 ms, exit 0 (`/tmp/rvt3/npmtest.log`). Includes the new normalization, turn-stop, advisories, guard, confinement, readiness and catalog tests.
- **Full Python suite:** 1291 collected; only failure was T3a, with 1289 passed and one skip. No second product/test failure surfaced. The full suite took materially longer here (415.28 s) than the 176.17 s reported in A31; timing alone is informational, the failed assertion is the actionable discrepancy.
- **A06 behavior:** positive direct raw-versus-DSH-normalized full-hash equality passed for both pin and prune commands as detailed under T1; the native unmapped control did not write. I did not find a functional alias-mapping bug in this spot-check. The missing committed oracle and overstatement remain.
- **No suspicious skipped coverage found in the reviewed inventory:** Node reported 0 skips; the single Python skip is the inventory-designated case cited by closure. I did not find a new test silently skipping the required A06 check—the reality is stronger: the required test does not exist at all.
- **No source remediation performed by this reviewer:** I made no tracked edits, no evidence-namespace edits, no frozen-artifact edits. Scratch probes and logs are under `/tmp/rvt*`; this report is the only worktree write.

## Suggested closure order

1. Add the real named oracle test and make it capable of failing if the normalized alias stops reaching the writer; record full hashes and re-emit bound evidence as required.
2. Make the committed boundary/evidence tests clean-checkout portable; keep live-evidence verification separate or fixture-backed.
3. Correct the hermetic test procedure and `test_cli` / harvest environment coupling, and reconcile the A31 report with a reproducible run.
4. Remove the timing dependency from the lock contention assertion and rerun the full JS suite several clean times if practical.
5. Update the closure prose only from the post-fix evidence actually observed, then re-run structural closure verification and independent semantic review.
