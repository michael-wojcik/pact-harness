# Phase-2 adversarial security review — `rev-security`

- **Reviewer**: `rev-security` (pact-security-engineer), team session-db331ca4
- **Task**: #91
- **Date**: 2026-12-17 (Asia/Shanghai)
- **Worktree reviewed**: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- **HEAD**: `d5ae1625196406b6b6e0369b15019ad5dfe30a95` (unchanged during review)
- **Runtime**: Node v26.13.1
- **Overall verdict**: **FAIL** — the project-memory ownership guard, whose purpose is to stop a second PACT session from overwriting a live foreign session's `CLAUDE.md` block, classifies a **resumed live owner** as `ended` and permits takeover. The rest of the reviewed security scope contains no confirmed vulnerability; two low-severity availability/robustness observations are recorded below.

## Scope and method

Read-only review of the remediation diff at the HEAD above, focused on runtime attack surfaces:

- `adapters/dsh/lib/project-memory-guard.js` — ownership guard, confined reads, lock acquisition/stale reclaim, verdict construction, foreign-owner verification.
- `adapters/dsh/index.js` — lead `SessionStart` project-memory path (takeover/preserve decision, upstream hook dispatch).
- `adapters/dsh/lib/reconcile.js` — `journalState` and session reconciliation liveness rules.
- `adapters/dsh/lib/state_paths.js`, `worker_private_state` / worker socket path preparation, project resolver RPC target verification (state confinement, permissions, symlink handling).
- `adapters/dsh/lib/events.js` (`classifyToolFailureInterrupt`, A08/F-01), `adapters/dsh/lib/forge_readiness.js` (probe race/timeout), `adapters/dsh/lib/tools.js` (`normalizeToolResult`, `inspectPatchTargets`, skill aliases), `adapters/dsh/lib/decisions.js` (`boundAdvisoryText`).
- `adapters/dsh/warm.py` (worker accept loop and private state), archive/verify scripts and `tools/parity_evidence/verify_closure.py` (offline evidence tooling).
- Pinned upstream hook sources used only as reachability evidence: `vendor/pact-plugin/pact-plugin/hooks/session_init.py`, `session_end.py`, `shared/session_journal.py`.

Method: line-by-line diff review, reachability tracing into the pinned hooks, execution of the existing security suites on the worktree, and an **independent probe** (`/private/tmp/rev-security-probe/probe.mjs`) that imports the guard and reconcile modules directly and builds synthetic session directories under an `fs.mkdtempSync` scratch root outside the evidence tree. The probe live PID is `process.pid` of the probe process itself.

**Boundary respected**: this report is the only file written inside the worktree. No source, test, witness, or evidence-root changes. All scratch state lives under `/private/tmp/rev-security-probe` and `/private/tmp/revsec-state-*` (probe cleans its own fixture directory).

---

## Findings (severity-ranked)

### S1 — HIGH (integrity / ownership confinement bypass): resumed live foreign owner is classified `ended`, allowing its project-memory block to be clobbered

**Location**
- `adapters/dsh/lib/project-memory-guard.js:379-390` (`verifyLiveForeignOwner`, identity-matched candidate)
- `adapters/dsh/lib/project-memory-guard.js:282-290` (`verdictResult` maps `ended` → `preserve:false`, `takeoverAllowed:true`)
- `adapters/dsh/lib/reconcile.js:118-149` (`journalState`: `ended = rows.some(session_end)`)
- `adapters/dsh/index.js:1243-1245`, `index.js:1273-1277` (takeover decision and upstream dispatch)

**Issue**
The guard treats a session as ended if its journal contains **any** `session_end` row:

```js
// project-memory-guard.js:379-390
const journal = journalState(candidateDir);
const diagnostics = { identityMatch: true, pid, pidAlive: alive, journal, dirName };
base.sessionDir = candidateDir;
if (journal && journal.readable === true && journal.ended === true) {
  return verdictResult(base, 'ended', 'identity_match_journal_session_end', owner, diagnostics);
}
if (alive === false) { return verdictResult(base, 'dead', 'identity_match_pid_esrch', owner, diagnostics); }
if (alive === true && journal && journal.readable === true) {
  return verdictResult(base, 'live', 'identity_match_pid_alive_journal_open', owner, diagnostics);
}
```

The `ended` branch is evaluated **before** the PID-alive check, and `ended` is a takeover-permitted verdict (`preserve:false`, `takeoverAllowed:true`). Resuming a session (`claude --resume`) reuses the same session journal and appends a new `session_start`, producing `[session_start, session_end, session_start(resume)]`. `journalState` reports `ended:true` because a historical `session_end` row exists, while the same object reports `lastLifecycle:'session_start'`. The adapter's own `reconcileSessions` (`reconcile.js:345-350`, comment on G-69/B1) explicitly defines an open interval by the **last** lifecycle event being `session_start`; the new guard contradicts that liveness rule.

**Attack vector / reachability (normal operation, no attacker tooling required)**
1. Session A (team/session identity X) runs in a shared checkout and writes its project-memory block. It ends; the pinned `SessionEnd` hook (`vendor/pact-plugin/pact-plugin/hooks/session_end.py:1768-1773`) appends `session_end` to A's journal.
2. Session A is resumed. The pinned `SessionStart` hook (`vendor/pact-plugin/pact-plugin/hooks/session_init.py:2222-2256`) appends `session_start` with `source='resume'` to the same journal; the live process updates its session context record with its current PID/process key.
3. Session B starts in the same project while A is live. `index.js:1230-1235` calls `verifyLiveForeignOwner`; the guard reads A's identity-matched context, finds A's PID alive, but returns `verdict:'ended'`, `reason:'identity_match_journal_session_end'`, `preserve:false`, `takeoverAllowed:true`.
4. `index.js:1243-1245` computes `takeover=true`; `index.js:1273-1277` calls `return await ask(deps, settings, event)` with no preservation. The pinned `session_init` hook then performs its normal write and baseline update, overwriting live session A's `CLAUDE.md` Current Session block and baseline — the exact cross-session clobbering the guard was built to prevent.

**Independent evidence** (verbatim probe output; scratch `/private/tmp/revsec-state-1JBoeb`, exit 0):

```text
A live-open (control) {"verdict":"live","reason":"identity_match_pid_alive_journal_open","preserve":true,"takeoverAllowed":false,"pidAlive":true,"journal":{"readable":true,"ended":false,"lastLifecycle":"session_start","startCount":1},"reconcileLastLifecycle":"session_start","reconcileEnded":false}
B resumed-live (session_end then session_start, pid alive) {"verdict":"ended","reason":"identity_match_journal_session_end","preserve":false,"takeoverAllowed":true,"pidAlive":true,"journal":{"readable":true,"ended":true,"lastLifecycle":"session_start","startCount":2},"reconcileLastLifecycle":"session_start","reconcileEnded":true}
C resumed-live again {"verdict":"ended","reason":"identity_match_journal_session_end","preserve":false,"takeoverAllowed":true,"pidAlive":true,"journal":{"readable":true,"ended":true,"lastLifecycle":"session_start","startCount":2},"reconcileLastLifecycle":"session_start","reconcileEnded":true}
D ended (control) {"verdict":"ended","reason":"identity_match_journal_session_end","preserve":false,"takeoverAllowed":true,"pidAlive":true,"journal":{"readable":true,"ended":true,"lastLifecycle":"session_end","startCount":1},"reconcileLastLifecycle":"session_end","reconcileEnded":true}
E live-but-journal-symlinked-to-outside-file {"verdict":"ended","reason":"identity_match_journal_session_end","preserve":false,"takeoverAllowed":true,"pidAlive":true,"journal":{"readable":true,"ended":true,"lastLifecycle":"session_start","startCount":1},"reconcileLastLifecycle":"session_end","reconcileEnded":true}
```

Row A (open, live) is correctly preserved. Row B is the defect: live PID, `lastLifecycle:'session_start'`, adapter reconcile sees it as open (`reconcileLastLifecycle:'session_start'`), yet the guard says `ended` and permits takeover. Row C confirms determinism. Row D is the legitimate ended case. End-to-end takeover in steps 3–4 is derived from the cited `index.js:1243-1277` code path; the probe exercises the guard verdict directly and does not itself spawn two real PACT sessions.

**Why the existing tests miss it**
`test/project_memory_guard.test.js:131-146` only exercises `[session_start, session_end]` expecting `ended` (even with a live PID), and `test/project_memory_integration.test.js:263-273` simulates the ended mode by appending only `session_end`. No test constructs `[session_start, session_end, session_start]` with a live PID. All existing guard/integration tests pass (see below).

**Remediation**
- Make the guard's liveness decision use the same rule as reconcile: an owner is ended only when the **last** lifecycle event is `session_end` (e.g. use the journal's `lastLifecycle`/open-interval field, not a sticky `ended` flag). While the owner PID is alive, a historical `session_end` must never yield `ended`/takeover-allowed.
- In `reconcile.js` `journalState`, consider exposing `ended` as final-state (or add `everEnded` separately) so consumers cannot reintroduce the same semantic drift.
- Add a regression test: context with live PID + journal `[session_start, session_end, session_start(resume)]` → `verdict:'live'`, `preserve:true`, `takeoverAllowed:false`; and an integration case driving the guard path with the resumed owner.

---

### S2 — LOW (defense-in-depth / state-confinement invariant): journal read follows a symlink leaf outside the session-state confinement

**Location**
- `adapters/dsh/lib/project-memory-guard.js:379` (calls `journalState(candidateDir)` on a plain path)
- `adapters/dsh/lib/reconcile.js:118-149` (`journalState` uses plain `fs.readFileSync(path.join(sessionDir,'session-journal.jsonl'))`)
- Contrast: `adapters/dsh/lib/project-memory-guard.js:292-299` (`readConfinedContext` uses `readStateText(sessionsRoot, [dirName, 'pact-session-context.json'], {maxBytes: 64*1024})`, which rejects symlinked/non-regular leaves).

**Issue**
The guard confines the session-context read through `readStateText`, but passes the journal read to `reconcile.journalState`, which follows symlinks. A symlinked `session-journal.jsonl` can therefore feed arbitrary out-of-root content into the liveness decision. Probe row E: owner context with live PID and a real start-only journal; `session-journal.jsonl` replaced by a symlink to an outside file containing a `session_end` row → guard returns `ended`/`takeoverAllowed:true` with `lastLifecycle:'session_end'`. (In a real attack this would also depend on the S1 semantics; even with S1 fixed, an outside symlinked journal still bypasses the confinement invariant and could suppress or forge lifecycle evidence.)

**Attack vector and impact**
A same-UID local actor able to create that symlink inside the victim's session directory could likely write the `CLAUDE.md` block or session context directly, so the marginal privilege gained is low; the finding is rated LOW for that reason. It is still an inconsistency with the module's stated confinement model, and should be closed while touching this code.

**Remediation**
Read the journal through the confined helper (`readStateText(canonicalRoot, [dirName, 'session-journal.jsonl'], {maxBytes: <bound>})`) or `lstat`/`O_NOFOLLOW` and treat a symlink or non-regular leaf as `journal.readable:false` → `unknown` (preserve), never as evidence of death. Consider bounding journal bytes parsed.

---

## Observations (not rated as vulnerabilities)

1. **LOW availability (same-UID): worker `serve()` accept loop can be wedged by a partial frame.** `adapters/dsh/warm.py` processes connections sequentially in one thread and performs blocking `recv` with no per-connection read timeout. A same-UID client that connects and never finishes its frame header/body blocks the worker for all clients; the worker timeouts observed in the client code do not bound the server's blocking read. Threat requires same-UID code execution, which already allows direct state tampering, so this is availability/robustness rather than a boundary break. Suggested hardening: `settimeout` on accepted sockets or a framed length-prefix read with deadline, and reject oversized frames.
2. **LOW availability: stale-lock reclamation can wedge on crash inside the reclaim window.** `project-memory-guard.js` `acquireOwnershipLock` uses a sidecar `lockFile + '.reclaim'` guard. If the reclaimer crashes after creating `.reclaim` and before unlinking the stale main lock, the lock appears held forever and subsequent starts fail closed with `LOCK_TIMEOUT`. Fail-closed is the right direction; recovery requires the stale-reclaim sidecar to also be bounded/aged so a later process can finish reclamation. No bypass, only availability.
3. **INFO: `boundAdvisoryText` (`decisions.js`) strips C0 control characters but not Unicode bidi/line controls** (U+202A–202E, U+2066–2069, U+2028–2029). Advisory text in the reviewed path originates from trusted pinned hooks and is bounded to 4000 characters, so this is not rated a finding; if advisories ever carry untrusted content, strip or escape bidi overrides at the boundary.
4. **INFO (no finding): `contextIdentity(ctx)` fallback** reads `pact-session-context.json` without confinement only when `ctx` lacks identity; `index.js` passes `{teamName, sessionId}` on the production path, so the fallback is not reachable there. Removing or confining the fallback would make the module uniformly safe for future callers.

## Explicit nothing-found lines

- **State confinement / path safety (`state_paths.js`, project slug/dir derivation, safe target checks)**: no traversal or root-escape found. Candidate targets, baseline paths and session directories are validated under the canonical state root before creation; worker private state directories are created/validated with owner-only modes. The only confinement gap found is the journal read in S2.
- **Worker socket and private-state permissions**: no world/group-readable socket or private-state exposure found under the reviewed setup. The socket lives under an owner-only directory; `chmod(0o600)` is applied to the bound socket (short pre-chmod window is inside the 0700 parent). File modes on created state are owner-only.
- **Project resolver RPC target verification**: no weakness found in target validation; RPC target must match the allowed project-memory/store endpoint before guarded writes, and mismatches fail closed.
- **`events.js` `classifyToolFailureInterrupt` (A08/F-01)**: no finding. Classification is structural (exec signal flag, `AbortError`, `TOOL_ABORTED_BEFORE_DISPATCH`, explicit `signal.aborted === false`), never inferred from error prose; ambiguous cases return `null`.
- **`forge_readiness.js` (probe race/timeout)**: no finding. Probe races provider against a deadline with `AbortController`; timer cleared in `finally`; timeout maps to typed `unknown`/`probe-timeout`; readiness recorder is awaited, bounded, resolves typed status and clears timers.
- **`tools.js` normalization (`normalizeToolResult`, skill aliases, `inspectPatchTargets`)**: no finding. Bash happy path is gated on native `bash` with string streams, `exitCode === 0`, and absence of recognized interrupt keys; skill alias map is limited to the two hook skills and only when `args.skill` is absent. `inspectPatchTargets` is deliberately conservative — a `file_path` is emitted only for a single unambiguous `Add/Update File` target; multi-target, `Delete`, `Move`, indented or ambiguous markers and content lines outside hunks yield no target (limiting automatic file tracking rather than enabling traversal).
- **Offline evidence tooling (`archive.py` `archive_script`/`verify_archive`, `tools/parity_witnesses`, `tools/parity_evidence/*`, `verify_closure.py`)**: no exploitable issue found within the reviewed scope. Archive verification checks sha256 against the pinned name, rejects symlinks/non-regular/writable objects and enforces read-only mode. `verify_closure.py` is read-only: it validates the closure report against the plan register, rehashes frozen artifacts and declared receipts, checks archive bindings and git ancestry (`merge-base --is-ancestor`, full hashes), rejects stale manifest/receipt fingerprints, and does not refresh the manifest, rewrite receipts or write evidence. These are operator-run tools consuming repository-local evidence, not runtime-exposed attack surface.
- **`decisions.js` advisory bounding**: C0 stripping and 4000-char bound behave as intended; residual bidi note is Observation 3, not a finding.

## Tests executed

All commands run from the worktree at `d5ae1625196406b6b6e0369b15019ad5dfe30a95` with `TMPDIR=/private/tmp/revsec-tmp`, Node v26.13.1:

1. `node --test test/project_memory_guard.test.js test/state_confinement.test.js test/team_confinement.test.js test/worker_private_state.test.js` → **29 tests, 29 pass, 0 fail** (guard 10 including resolver RPC contract; state_confinement 8; team_confinement 7; worker_private_state 4).
2. `node --test test/project_memory_integration.test.js` → **12 tests, 12 pass, 0 fail** (includes `dead_or_ended_takeover_diagnosed`, `real_resolver_rpc_drives_solo_guard_and_records_baseline`, `real_two_process_startups_one_coherent_owner`).
3. `node /private/tmp/rev-security-probe/probe.mjs` → **exit 0**, output in S1/S2 above.

The green suites do not cover the resumed-owner journal shape (`start, end, start(resume)`) with a live PID, which is why S1 passes CI despite being reachable on the normal resume path. Python witness suites were exercised by the owning witnesses, not re-run in this review; findings S1/S2 are derived from Node guard code and a fresh independent Node probe.

## Verdict

**FAIL** — one HIGH integrity finding (S1: live resumed foreign session owner is treated as ended and its project-memory block can be overwritten by the next session) and one LOW confinement inconsistency (S2: unconfined journal read). All other reviewed security surfaces: nothing found beyond two low-severity availability observations.
