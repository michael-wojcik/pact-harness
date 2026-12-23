# Phase-2 independent review — adapter & runtime implementation correctness (rev-coder)

- **Reviewer:** rev-coder (independent reviewer; no implementation edits in this review)
- **Task:** #89 — rev-coder: adapter and runtime implementation correctness
- **Worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- **Reviewed HEAD:** `d5ae1625196406b6b6e0369b15019ad5dfe30a95`; merge-base with `origin/main`: `1719b9cd75961d24376b44a4d0e7833355baa6be`
- **Date:** 2026-12-17 (Asia/Shanghai)
- **Verdict:** **NOT READY for closure.** One P1 correctness/security-semantics defect directly contradicts the claimed closure of F-01, plus two P2 runtime defects. The green adapter suite does not cover any of the three.

## Findings (severity ranked)

### F-RC-01 · P1 · Native successful Bash results bypass merge-token retirement (F-01 is not closed)

**Location:** `adapters/dsh/lib/tools.js:391-404` (`normalizeToolResult`, native-bash arm), consumed by `adapters/dsh/lib/events.js` (`toolEvent`).

`normalizeToolResult` recognizes a successful native Bash call only when the tool value is a synthetic flat object with **string** `stdout`/`stderr` and `exitCode === 0` (lines 391-403). The installed DSH host does not emit that shape. Its foreground Bash result is a canonical nested DTO:

```json
{
  "kind": "foreground",
  "cwd": "/tmp",
  "exitCode": 0,
  "signal": null,
  "timedOut": false,
  "aborted": false,
  "timeoutMs": 120000,
  "stdout": { "text": "Merged pull request #123", "truncated": false },
  "stderr": { "text": "", "truncated": false }
}
```

**Host evidence.** Extracted from the installed `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar`, member `dsh/node_modules/@deepseek-ai/dsh-tool-bash/src/index.ts` (scratch copy `/tmp/rev-coder-review/dsh__node_modules____deepseek-ai__dsh-tool-bash__src__index.ts`): `canonicalBashResult` lines 197-221 always boxes both streams as `{text, truncated, ...}`; the foreground return at line 487 is `{kind: 'foreground', ...canonicalBashResult(...)}`; the output schema at lines 520-548 requires them as objects. There is no downstream flattening before `normalizeToolResult`: the real DTO falls through the strict flat test to line 404's fallback `{ value }`.

**Direct probe.** `/tmp/rev-coder-review/probe_bash_normalization.mjs` invoked the worktree normalizer with the actual DTO above:

```text
REAL_NATIVE_SHAPE {"value":{"kind":"foreground",...,"stdout":{"text":"Merged pull request #123","truncated":false},"stderr":{"text":"","truncated":false}}}
FLAT_SYNTHETIC {"stdout":"Merged pull request #123","stderr":"","interrupted":false}
```

**End-to-end hook effect.** `/tmp/rev-coder-review/probe_merge_retire.py` ran the pinned hook in a subprocess with isolated `HOME`/`CLAUDE_CONFIG_DIR`/`PATH` (no `gh` on PATH) and a fixture merge-authorization token (`merge-authorized-1700000000-deadbeef`; context `operation_type=merge`, `command_text='gh pr merge 123'`, `pr_number='123'`, `bound_flags=[]`, TTL now/+900s, `max_uses=2`, `uses_remaining=2`). It passed the PostToolUse Bash `tool_response` in the shape emitted by the adapter:

| Response shape | Exit | Token retired? | `.consumed` exists? | Token remaining | Hook stderr |
| --- | --- | --- | --- | --- | --- |
| adapter-normalized real DTO (`{value: …}`) | 0 | **false** | **false** | original token | empty |
| synthetic flat control | 0 | true | true | `.consumed` | `[security] merge-authorization token retired (via direct, op_type=merge) on successful merge command` |

**Concrete failure scenario and impact.** A native `bash` call runs an authorized successful merge (`gh pr merge 123`, exit 0). Because the real DTO is not flattened, the pinned hook's success-retirement branch never runs. The single-use terminal retirement required by F-01 does not happen; the token stays usable until its TTL or remaining-use budget is exhausted. This affects every real successful native Bash merge, not a rare malformed input. A successful command being treated as non-success by a security observer is not a cosmetic normalization difference.

**Closure claim contradicted.** `docs/plans/dsh-behavioral-parity-remediation.md:85-95` (§4.1) claims F-01 is `closed_fixed`, asserts the native result is `{value:{stdout,stderr,exitCode:0}}`, and prescribes a flat string check at line 90. The installed host produces the nested DTO above. The acceptance claim at line 95 (native successful merge retires immediately; the next identical merge pre is denied) therefore does not hold. F-01 must be reopened and the closure/evidence record corrected.

**Why the green tests miss it.** `adapters/dsh/test/tool_normalization.test.js:30-45` (`native bash success normalizes flat`) and `:73-102` feed only hand-built flat native shapes. The real host DTO is never placed in a tool event. Passing these tests validates the synthetic contract, not the installed runtime.

**Required correction.** In the native-bash arm accept the actual foreground DTO (`kind === 'foreground'`, nested streams with string `text`), and synthesize flat `stdout`/`stderr` strings only for a genuinely completed non-interrupted non-timed-out success. Do not treat background/promoted results or failed/aborted calls as completed success. Add a regression using a verbatim installed-DTO fixture through the tool-event path, and an end-to-end pinned-hook probe showing retirement from that shape.

### F-RC-02 · P2 · Late Forge mount is passed a Context as if it were the Forge service; readiness always resolves unavailable/probe-error

**Location:** `adapters/dsh/lib/forge_readiness.js:603-612` (`lateAttempt`), registered at `:640`; probe at `:456-532`, record path `:539-653`.

```js
// :603-612 (abridged)
const lateAttempt = (service) => {
  let forge = service;
  if (!forge) forge = serviceOf(ctx, 'forge');
  ... runProbe(ctx, forge) ...
};
ctx.inject(['forge'], (service) => { lateAttempt(service); }); // :640
```

Installed Cordis defines `inject(inject, callback)` as plugin apply shorthand: the callback is invoked with a **derived Context** `(ctx, config)`, not with the resolved service. Evidence from installed Cordis extracted to `/tmp/rev-coder-review/cordis__src__registry.ts`: lines 167-176 document `(ctx, config)`; lines 297-301 implement `inject(...callback) { return this.plugin({ inject, apply: callback, ... }) }` (the bundled `cordis__lib__index.js` agrees). The callback's first argument is always a truthy Context object, so `if (!forge)` never reaches `serviceOf`; `runProbe` then calls methods on the Context. The probe throws `forge.repositoryFromRemote is not a function`, caught as `probe-error`, and an `unknown` record is returned/written with `service.mounted: true` but no actual readiness observation.

**Direct probe.** `/tmp/rev-coder-review/probe_forge_late_inject.mjs`: temporary git repository with origin `https://github.com/acme/widget.git`; `stateRoot` temporary; root ctx exposes getter `forge` and an `inject` capturing the callback. The stub service supplies `pluginVersion`, `repositoryFromRemote` returning `{owner:'acme', name:'widget', remote}`, and async `readiness` returning `{state:'ready', message:'probe-ready'}`. `recordForgeReadinessWhenReady` was called with `delayMs:5000, timeoutMs:200`, `env:{}`. At 20 ms (well before either deadline) the stub was mounted on ctx and the captured callback invoked with the derived Context, as Cordis does. Result:

```json
{ "status": "unavailable", "reason": "probe-error",
  "record": { "status": "unknown", "detail": "probe-error",
    "message": "forge.repositoryFromRemote is not a function", "repository": null,
    "service": { "mounted": true, "pluginVersion": null } } }
```

`repositoryFromRemote` calls = **0**, `readiness` calls = **0**. The available service is never queried. Without a late mount the bounded timer still returns typed `not_applicable`; the defect is that the late-mount branch, the very case it exists for, cannot succeed under the real Cordis callback contract and persists a misleading unknown/probe-error record.

**Why the green test misses it.** `adapters/dsh/test/forge_readiness.test.js:561-590` captures the injected callback at line 567, but advances the timer to settlement first (lines 574-576), then invokes `injected(fakeForgeObject)` *after* settlement at line 586 to assert no probe runs. It neither mounts the service before the deadline nor models Cordis's Context callback argument. Passing a forge-shaped object as the first argument bakes in the wrong API assumption.

**Required correction and test.** Treat the callback parameter as the injected Context (or ignore it) and obtain the service from that context's `forge`/service accessor — never use the first argument itself as the service. Add a late-mount-before-deadline test with a Cordis-shaped callback receiving a derived context exposing `forge`, asserting one repository lookup, one readiness call, `status: ready`, and no `probe-error` record.

### F-RC-03 · P2 · A rejected worker-start promise is cached forever; repair/retry after a startup validation or filesystem error cannot recover

**Location:** `adapters/dsh/lib/worker.js:269-285` (`start` / `#start`), `:213-224` (`retryStale`), `:382-394` (`#evaluateOnce`); single long-lived instance created at `adapters/dsh/lib/index.js:3006`.

`start()` caches `this.starting = this.#start()` at line 277. `#start` calls `preparePrivateSocketPath` at line 285 before any child spawn or exit listener is attached. A synchronous validation/mkdir/chmod failure inside async `#start` becomes a rejected promise, and no rejection handler clears `this.starting`. Every later `start()` returns that same rejected promise. `retryStale` believes it is retrying, and `#evaluateOnce` wraps the repeated rejection as a stale-worker failure. Because no child was spawned or watcher attached, no lifecycle event resets the cache. Only plugin reload/reconstruction recovers.

**Direct probe.** `/tmp/rev-coder-review/probe_worker_start_reject.mjs` created `HarnessWorker` with a valid temporary `stateRoot`, a deliberately unconfined `socketPath` (`/tmp/rev-coder-unconfined-probe.sock`), fake `python`, empty env:

1. First `start()` rejects: `pact-dsh: state root is not owned by this user: /private/tmp`.
2. The probe then corrected `w.optionsSocketPath` to a path inside the owned state root — the configuration/repair that should make startup possible.
3. Second `start()` rejected again with the **same cached error object** (`same_rejection_object: true`).

Observed final state: `generation: 1`, `starting_is_cached_rejection: true`, `child: null`, `respawns: 0`. The retry never re-entered preparation and never attempted a spawn.

**Concrete failure scenario and impact.** A first launch encounters a transient startup-time condition (operator/config path corrected, a stale owned directory fixed, or a filesystem permission error repaired). The long-lived worker instance remains permanently poisoned; evaluations keep surfacing the original stale error instead of starting. This breaks effective retry/recovery and is a reliability defect, though it requires a first-start rejection to trigger (P2).

**Required correction and test.** Clear `this.starting` when that particular start promise rejects, guarding identity so a late rejection cannot erase a newer attempt (or handle the failure inside a wrapper before caching). Cover: first start rejects; repair; second start spawns successfully; concurrent callers share one in-flight attempt; successful start remains cached. Existing `stop()` behavior should remain terminal by design and is not the defect.

## Non-blocking observations (not counted as confirmed findings)

- **Policy-shadow advisory gating:** `adapters/dsh/lib/index.js:2422-2434` records a policy-shadow refusal but does not feed the `shadowed` gate at `:2480-2484`; hook `inject` advisories could therefore still be delivered on a call that policy would deny under enforce mode. In shadow mode the call executes, so impact is limited to misleading advisory presentation. Not rated above.
- **Conservative pin-count fallback:** `adapters/dsh/lib/project_memory_guard.js:780-810` maps an unknown/unclosed-fence scan to `not_found` with a null count even if pins were previously seen. The code comments make this intentional conservatism; no upstream contract violation or concrete misbehavior was established, so it is not reported as a bug.
- **Forge probe abort classification:** `adapters/dsh/lib/forge_readiness.js:429` treats a provider-originated `AbortError` as the probe timeout. Edge classification only; the provider contract does not clearly distinguish the two, so not counted independently of F-RC-02.

## Checks with no confirmed defect

- **Wire framing and lifecycle glue:** no confirmed correctness defect found in the inspected adapter↔host framing, event mapping, or guarded session-start/stop-render paths beyond the findings above.
- **Tool normalization outside native-Bash success:** terminal foreground `viewport` mapping and interruption detection were inspected; no additional confirmed defect beyond F-RC-01's native Bash arm.
- **Decisions/advisory envelope handling:** inspected validation and gate-mode behavior; no confirmed correctness defect beyond the non-blocking shadow observation.
- **State confinement and ownership:** inspected `state_paths.js` atomic write/permission handling, tasks/team ownership checks, worker identity and private-state rules; no confirmed defect found beyond F-RC-03's promise lifecycle. The custom-socket-path parent tightening in `worker.js:88-98` is explicit in code/tests and not counted as unintended confinement damage.
- **Project-memory guard:** lock validation, best-effort pin state, GC/merge helpers inspected; no confirmed correctness defect found. The conservative unknown-fence count is listed as an observation above.
- **Worker warm/identity integration:** no separate confirmed defect beyond F-RC-03.

## Test and probe record

- **Focused tests** (from `adapters/dsh`, isolated temp HOME/config): `tool_normalization`, `forge_readiness`, `worker`, `project_memory_guard` — exit 0, 53 passed, 0 failed (7.6 s).
- **Full adapter suite**, final valid isolation:

```sh
T=$(mktemp -d /tmp/rev-rt.XXXXXX); mkdir -p "$T/home" "$T/pact"
env -u CLAUDE_CONFIG_DIR TMPDIR=/tmp HOME="$T/home" PACT_HOME="$T/pact" \
  node --test test/*.test.js
```

  Result: **exit 0, 388 tests, 388 passed, 0 failed, 0 skipped** (~21.3 s); output captured at `/tmp/rev-coder-review/full-suite.log`. Green status is consistent with the identified fixture gaps and is not evidence that F-01's native path works.
- **Adversarial probes:** `/tmp/rev-coder-review/probe_bash_normalization.mjs`, `probe_merge_retire.py`, `probe_forge_late_inject.mjs`, `probe_worker_start_reject.mjs`. All ran against the reviewed worktree/installed host, outside repository state; no tracked source or evidence artifact was modified.

## Coverage limits

This review targeted adapter/runtime implementation correctness and the runtime paths most likely to invalidate remediation closure claims. Python-side evidence/closure tooling and the full pinned vendor hook implementation were not exhaustively audited beyond their direct role as evidence/oracle; no “nothing found” claim is made for those areas. Static reading alone was not treated as proof: each reported finding was reproduced with adversarial execution, and tests were run only in an isolated environment that does not write the live PACT activation state.
