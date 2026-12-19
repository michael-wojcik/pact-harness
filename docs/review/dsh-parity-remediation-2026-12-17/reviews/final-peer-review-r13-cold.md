## Cold Review Report — HEAD ea5596d202df19b1716f4b941fe5fb0749d0d841

**Verdict:** No blocking P0/P1 defect was confirmed in the reviewed tracked diff. One confirmed **P2 non-blocking safety defect** affects receipt-runner process cleanup. The runtime-witness supervisor’s identity-anchored ownership logic does not share this defect.

### Confirmed findings

#### P2 — Receipt cleanup signals a numeric PGID without verified ownership (`F-R13-01`)

**Where:** [tools/parity_evidence/receipts.py:922–982](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/tools/parity_evidence/receipts.py#L922-L982>), called on timeout, interruption, and normal exit by `_run_owned_process` at lines 1015, 1021, and 1026. The embedded archive runner contains the same implementation at lines 554–595 and 597–621.

**Mechanism:**
- Each command starts with `start_new_session=True`, making its fresh PGID equal to the leader PID.
- `_stop_owned_process` treats `p.pid` as permanently owned. `_group_alive(pgid)` only probes `os.killpg(pgid, 0)`, and `send()` directly calls `os.killpg(pgid, SIGTERM/SIGKILL)`.
- Once the leader has exited and been reaped, its group may be empty and the numeric PID/PGID may be recycled. If an unrelated group now occupies that PGID, `_group_alive()` returns true, the early return at line 974 does not fire, and the helper signals that unrelated group.
- Both copies explicitly clean up after normal exit as well as timeout/interruption, so the hazardous state is reachable without an infinite-running command. No process-start identity, pidfd, cgroup, or member-identity check protects the signal. Runtime-witness hardening was not applied here.

**Reproduced deterministically in `/tmp` against the tracked archive:**
It spawned a real unrelated process in its own session. A fake `Popen` whose `pid` was the victim’s PID and whose first `poll()` reported the already-reaped owned leader then invoked production `receipts._stop_owned_process()`. The actual helper called `os.killpg` on the victim’s group and returned `True`:

```text
victim_pid 26910 victim_pgid 26910 alive_before True
returned True victim_returncode -15 signalled_unrelated_group True
```

The test models a kernel PID/PGID reuse state deterministically; it does not claim a natural OS wrap occurred. All signalling was performed by the production helper, and the victim was reaped and scratch removed.

**Truth impact:** The helper docstring at lines 935–941 claims ownership is scoped to the process group created for `p`, while [README.md:424–430](</Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/README.md#L424-L430>) says cleanup confirms owned-group members are gone. The tracked disclosures describe only `setsid`/`start_new_session` escape, not PID/PGID reuse. `processGroupSupervised: true` therefore overstates the containment evidence.

**Why P2/non-blocking:** This is a real wrong-process signalling hazard, but requires the owned group to become empty and its numeric ID to be recycled before or during cleanup. It is confined to the evidence runners’ cleanup path, not the adapter worker’s hook enforcement. Recommended hardening is to never send numeric-group signals after the verified leader has been reaped unless a positively anchored surviving member is observed, or to use pidfd/cgroup ownership where available; otherwise fail closed and preserve scratch as unverified.

**P0 findings:** none.
**P1 findings:** none.
**P3 findings:** none separately confirmed.

### Disclosed limits not counted as findings

- Runtime-witness early-exit/transient-probe survivors, `lstart` one-second granularity, and the bounded empty-then-recycled PGID TOCTOU are explicitly documented at `runtime_witness_runner.py:939–1162` and README lines 432–497. Its forced fallback signals only the live unreaped root PID individually, and never-verified/revoked roots report non-ok `root_group_unverified`. No contradiction was found.
- Detached `setsid` descendants escaping receipt supervision are explicitly disclosed.
- Project-memory symlink/TOCTOU possibilities I considered require same-UID interference and did not produce a confirmed bridge defect.
- Matrix claims that `eligible: true` is justified by official Round-13 receipts were not verified: those artifacts are untracked and outside my permitted evidence. The matrices themselves disclaim dynamic or test-verified promotion.

### Checks actually run

- Exported tracked `HEAD` with `git archive` to private `/tmp`; exported pinned vendor gitlink `edfea49920a29789717c31c856e79e591fe76ab4` read-only. No worktree or vendor edits.
- `adapters/dsh`: `node --test test/*.test.js` → **489 passed, 0 failed, 0 skipped**, exit 0, 46.1s.
- `python`: targeted 12 modules covering project-memory resolver, worker identity/state bounds, capability and warm-request bounds, claim/gate matrices, docs claims/ledger, event coverage, tool catalog, and turn-stop contract → **249 passed, 8 failed**, 50.97s.
  - Failures were in `test_docs_claims` (1), `test_event_coverage` (2), `test_claim_matrix` (2), and `test_gate_matrix` (3). The event/docs failures report an unreadable vendored commit because the clean archive is not a Git checkout. The matrix/evidence failures depend on official final receipts or untracked evidence excluded from this review and absent from the tracked archive. These are environment/scope limitations, not a full-suite pass or confirmed product failure.
  - Deterministic receipts supervision repro: exit 0, output recorded.
- `git rev-parse HEAD` matched frozen HEAD; `git diff --quiet HEAD --` exited 0; `/tmp` archive and logs removed.

### Scope reviewed

Cumulative tracked diff against base `949ea177dec34659740149205219693d4fe07c9f`, focusing on adapter consent projection and token retirement, hook-facing task/result normalization, project-memory and path/lock guards, worker socket preflight and ownership, Python worker identity/resolver/warm paths, runtime-witness supervision, receipt process cleanup, and documentation/matrix claims against code and tests. Large test suites, fixtures, and repetitive matrix prose were not read line-by-line. No untracked review reports, official evidence, journals, task metadata, or lead summaries were inspected.
