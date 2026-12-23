## What the diff claims to do

Derived from the changed code, tests, and fixtures alone:

- Adds a `turn_stop` directive under envelope v2, including worker capability negotiation, decoding, engine folding, and DSH adapter enforcement/advisory handling.
- Projects installed DSH tools and background jobs into the hook-facing vocabulary, adds patch-target inspection and composite task-write refusal, and confines task/team state to bounded, private paths.
- Adds a guarded lead `SessionStart` path that resolves the canonical project memory document through pinned PACT code, coordinates ownership with other live sessions, preserves a foreign session block, and verifies atomic writes.
- Adds parity-evidence tooling, frozen fixtures, conformance tests, witness receipts, and closure documentation intended to bind the compatibility claims to reproducible evidence.

## Findings

### Blocking

**1. Ownership locking can be stolen from a live holder when processes have different time zones.**

- `adapters/dsh/lib/project-memory-guard.js:1101-1118` — `processStartIdentity()` obtains macOS/FreeBSD `ps -o lstart=` output using the inherited environment.
- `adapters/dsh/lib/project-memory-guard.js:1242-1248` — `storedLockStaleness()` compares that stored string with a fresh unpinned observation and declares PID reuse on any mismatch.
- `adapters/dsh/lib/project-memory-guard.js:1317` and `:1409` use these functions when creating and testing locks.

Concrete failure: on macOS, holder process A under `TZ=America/New_York` stores `ps-lstart:Sat Dec 19 12:25:32 2026`. Live contender B under `TZ=Asia/Tokyo` observes `ps-lstart:Sun Dec 20 02:25:33 2026`, treats the live holder as a reused PID, and reclaims its lock. A direct reproducer against the exported lock API reproduced it: the contender acquired and released the lock while the holder PID was alive. The concurrent critical sections can both modify `CLAUDE.md` and the baseline, defeating the guard's ownership guarantee.

The same file already pins `LC_ALL=C` and `TZ=UTC` in `observeProcessStartToken()` at `:1184-1187`, but lock creation and comparison do not use it. Both sides must use one canonical representation; on Linux this branch uses the numeric `/proc/<pid>/stat` start time and is unaffected.

**2. Three official gate-matrix checks fail at the reviewed HEAD because their recorded source fingerprint does not match the checked-out tree.**

Run in the clean HEAD clone, these fail identically on `sourceTreeSha256`:

- `python/tests/test_gate_matrix.py:827` — `test_d2_merge_guard_rows_match_the_fresh_final_runtime_receipt`
- `python/tests/test_gate_matrix.py:960` — `test_d7_acceptance_stall_launcher_matches_fresh_runtime_and_ext_f05_receipts`
- `python/tests/test_gate_matrix.py:1081` — `test_d8_validate_handoff_matches_the_fresh_boundary_receipt_and_product_scope`

Recorded baseline: `a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2`, file count 345. Current tree: `e5d87d66ecf27ee48e928870262b362d5d118a50ea88619719d38cf171abcde5`, file count 346. The recorded baseline names `bbaee910c18d324385cd836d1ce56df091cbac52`, not HEAD `76146c7a…`. `.gitattributes` is absent from the inventory and present in the current tree, and multiple tracked files differ in content, so this is not merely a clone mode artifact. The checked-in receipts therefore do not establish their claims for the tree being reviewed.

**3. Two newly added claim-matrix tests are not self-contained and fail before testing the product when a sibling checkout is absent.**

- `python/tests/test_claim_matrix.py:922` — requires `/private/tmp/pact-review-db331ca4/r25/dsh-behavioral-parity-analysis-2026-12-16/docs/review/dsh-behavioral-parity-2026-12-16.json`.
- `python/tests/test_claim_matrix.py:945-947`, called from `:1049` — requires the sibling `dsh-behavioral-parity-analysis-2026-12-16` directory as a frozen worktree.

Both fail in the clean HEAD clone because that external directory does not exist. This is a test portability defect, not evidence that the underlying product behavior is wrong; the test-only failures in the full Python run are these two plus finding 2.

**4. The repository whitespace gate fails.**

`git diff --check 1719b9cd75961d24376b44a4d0e7833355baa6be...HEAD` exits 2 with:

```text
docs/review/dsh-behavioral-parity-remediation-closure.md:1032: new blank line at EOF.
```

The path was not opened; the finding comes solely from the prescribed lint command.

### Suggestion

Nothing found beyond the blocking items above.

### Nitpick

Nothing found.

**Merge-block sentence:** These findings block a merge: a live ownership lock can be reclaimed across normal environment differences, the full Python suite is red, the official receipts do not bind the reviewed source, and the whitespace gate fails.

## Open questions

- I did not build or run a clone at merge-base, so I do not claim any failing test is pre-existing. The five failing functions are in files/tests added or changed by this diff.
- I did not supply the missing sibling analysis checkout, so I cannot say whether the two claim-matrix tests would pass with that external oracle present; their failure in a clean clone is settled.
- Whether the stale gate-matrix receipts are intended as historical pinned evidence for an earlier candidate is not something the diff alone resolves; as checked in, they assert equality with the current tree and fail.

## Coverage boundary and receipt

**Tree used.** Worktree HEAD was `76146c7a9d210e793e123fae5b428890d5def733`, but `git status --porcelain --untracked-files=all` showed 166 modified tracked paths under `docs/review/`. All inspection and reported commands therefore used a detached clone of the worktree's local repository under my scratch directory, checked out at that HEAD, with `vendor/pact-plugin` populated from the local worktree at its gitlink. Reads were from that clone. No worktree files were edited or staged.

**Commands and results.**

- Node suite in the populated clean HEAD clone, isolated `HOME/TMPDIR/PACT_HOME/DSH_HOME/XDG_CONFIG_HOME`, prescribed `env -i … /Users/mj/n/bin/node --test test/*.test.js .` from `adapters/dsh`:
  - HEAD before/after: `76146c7a9d210e793e123fae5b428890d5def733`; status before/after empty.
  - Exit 0: **535 passed, 0 failed, 0 skipped**.
- Python suite in the populated clean HEAD clone using the prescribed interpreter and isolated environment, with `PYTHONPATH=<clone>/python/src`, `PACT_PLUGIN_ROOT=<clone>/vendor/pact-plugin/pact-plugin`, `PYTHONDONTWRITEBYTECODE=1`, plus `--ignore=vendor/pact-plugin`:
  - HEAD before/after: `76146c7a9d210e793e123fae5b428890d5def733`; status before/after empty.
  - Exit 1: **1537 passed, 5 failed, 1 skipped** in 484.70s.
  - Output stored at `/private/tmp/pact-review-db331ca4/r25/python-test-populated.out`.
- The literal Python command without the ignore was not usable as a reported result: in the populated clone pytest aborted during collection because `.` descended into vendored upstream tests; in an empty-vendor clean clone it failed extensively for the missing vendored plugin. The ignore is the only deviation in the reported Python command.
- `git diff --check 1719b9cd75961d24376b44a4d0e7833355baa6be...HEAD` in the clean clone: HEAD `76146c7a…`, status clean before and after, exit 2, message above.
- Lock finding: direct two-process reproducer under `/private/tmp/pact-review-db331ca4/r25` against `acquireOwnershipLock`; controlled run used holder PID 31822 in `America/New_York` and contender PID 31850 in `Asia/Tokyo`, with the contender acquiring in two attempts while `ps` confirmed the holder still alive. Reproducer copies/prose were kept outside the worktree.

**Paths inspected.** Full contents of `adapters/dsh/lib/project-memory-guard.js` and `adapters/dsh/lib/state_paths.js`; diff and substantial implementation sections of `adapters/dsh/index.js` (including notifications/jobs/turn-stop plumbing and `guardedLeadSessionStart`/atomic writer); `python/src/pact_harness/runtime/worker_identity.py` in full; changed implementation code for Python `contract/directives.py`, `contract/codec.py` and exports, `engine.py`, `runtime/decode.py`, `runtime/warm.py`, `adapters/dsh.py`, `cli.py`; `runtime/project_memory.py:86-255`; pinned `vendor/.../hooks/shared/claude_md_drift.py:170-346`; `tools/parity_evidence/receipts.py` baseline and source-fingerprint functions. Tests were inspected only through failure tracebacks/recorded output, not as a full test-source review.

**Changed paths whose diff hunks were not read.**

- *Not reviewed for time/scope after the confirmed blocking findings:* `adapters/dsh/lib/tasks.js`, `team.js`, `events.js`, `forge_readiness.js`, `tools.js`, `worker.js`, `tool-catalog.json`, `adapters/dsh/fixtures/fake_worker.mjs`, `adapters/dsh/package.json`; `python/src/pact_harness/conformance/catalog.py`; the remainder of `python/src/pact_harness/runtime/project_memory.py`.
- *Not reviewed — test code/fixtures; only failure output consulted:* every changed `adapters/dsh/test/**` path and `python/tests/**` path, including `test_claim_matrix.py`, `test_gate_matrix.py`, `test_parity_evidence.py`, `test_parity_runtime_witnesses.py`, `test_parity_boundaries.py`, `test_project_memory_guard`-related JS tests, `python/tests/contract/spec_only_host.py`, and the changed/new frozen fixture archives/manifests.
- *Not reviewed in depth — evidence tooling left after reviewing fingerprint functions in `receipts.py`:* the remainder of `tools/parity_evidence/receipts.py`, and all changed files under `tools/parity_evidence/` (`archive.py`, `boundaries.py`, `cli.py`, `dispositions.py`, `frozen_fixture.py`, `host_contract_probe.mjs`, `probe_fork.py`, `verify_closure.py`, `__init__.py`) and `tools/parity_witnesses/**`.
- *Not opened as prose — documentation/configuration:* `.gitattributes`, `README.md`, all `docs/conformance/**`, `docs/platforms/**`, `docs/latency.md`, `docs/roadmap.md`, and all `docs/review/**` content. Avoided paths were excluded per instructions; the lint diagnostic was used without reading the named document.
- No browser/UI, external network, or mutation probes inside the worktree were performed.