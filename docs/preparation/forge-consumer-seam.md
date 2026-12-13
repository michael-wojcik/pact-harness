# Forge read-only consumer seam (G-58) — can the DSH bridge reach ctx.forge, and what would a doctor row read?

> Run 2026-12-11 on branch `feat/kimi-code-adapter` (HEAD `00d2770`, main-at-dispatch `f01bbb1`), vendored PACT `v4.9.4` (`25030f89`), host DSH `0.2.2-rc.5` (desktop profile).
> Research only: no product code, no commits. Writes made: this file, and read-only extraction of the installed host sources to `/tmp/g58-forge` (paths below are relative to `dsh/node_modules/@deepseek-ai/` inside `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar`, extracted with a local asar-header reader).
> Evidence classes follow `docs/preparation/p6-probes.md`: **A** harness-side source/unit evidence · **B** host-side but CI-reproducible · **C** host-internal, recorded real-app lane.

## Verdict table

| # | Question | Verdict | Key evidence | Class | Honest limit |
|---|----------|---------|--------------|-------|--------------|
| 1 | Is there a legitimate seam to `ctx.forge.readiness`? | **YES, with a bridge-side shape** — the forge registry is a cordis service named `forge`; it is mounted in the same profile composition as the PACT bridge; `ForgeService.readiness(repository, signal)` is callable and delegates to the provider's `gh auth status`. The Python hook worker is a separate process, so the seam is **bridge call + durable record + doctor read**, never a hook-context call. | `dsh-experimental-forge/src/index.ts:17-22` (Context.forge), `:193-195` (readiness), `dsh-experimental-forge-github/src/index.ts:9-10` (inject ['forge']), `.../forge-github/src/provider.ts:343-354` (readiness command); profile `~/.dsh/profiles/desktop/package.json:19` | A (source) for API + composition; **C required** for "mounted in a live session" (W7) | The P6 honest limit stands until a live activation record shows the service: registration rests on profile + bundle source, not an observed registration (`docs/review/p6-forge-probe.md:61-65`). |
| 2 | Can a doctor row consume `watch.latest` instead? | **NO, not for this consumer** — `watch(ref, listener)` opens a per-change-request polling loop and `latest(ref)` is undefined without a watch. A doctor row cannot own a watch across processes. | `forge/src/index.ts:479-497` (watch), `:515-521` (latest), `:36-45` (Watch.latest) | A | No claim is made about change-request status; future consumer question. |
| 3 | Is repository identity available without a shell? | **YES, fs-only** — the session header carries only `cwd`; from it the bridge walks to the git config (dir or `gitdir:` file, worktree-aware via `commondir`), reads the remote URL with `node:fs`, and maps it with `ForgeService.repositoryFromRemote(url)` → `ForgeRepository` or undefined. No subprocess, no shell. | `dsh-session/src/types.ts:95-106`, `forge/src/index.ts:138-148`, `forge-github/src/provider.ts:96-100`, `forge/src/types.ts:6-15`; bridge already imports `node:fs` (`adapters/dsh/index.js:15`) | A (algorithm + API); B (fixture store proves the walk) | Submodules, bare repos, `GIT_DIR` overrides and unserved hosts degrade to `not-applicable` (stated, not guessed). Answers the G-58 entry condition "repository-identity API answered" for this consumer. |
| 4 | Is a doctor-visible row feasible with the current doctor shape? | **YES** — the doctor already reads a bridge-written record for the DSH adapter (`dsh-activation.json`) and has a per-signal row precedent (`github_readiness`). | `python/src/pact_harness/cli.py:1065-1075,1300-1305,1338,1593` | A | The record is not authority (an agent with bash could write the same path); it is an availability signal, never a gate input (§7). |

**One-line answer:** a legitimate seam exists — **bridge-side `ctx.forge.readiness` at lead session activation, written to a bridge-owned state record, read by a doctor-only row**. Read-only, non-advisory, no model-facing tool. The live-mount witness (W7) is the remaining evidence gap before claiming it works end to end.

## 1. The concrete seam

### 1.1 Who calls what, and where it runs
- **Caller:** `adapters/dsh/index.js` — the PACT bridge plugin, loaded in the host app process with cordis `ctx`. It resolves sibling services via `safeService(ctx, name)` → `ctx.get(name)` (`index.js:210-212`) and records presence at activation (`index.js:272-300`).
- **Service:** `ctx.forge` — `ForgeService extends Service`; the module augmentation declares `interface Context { forge: ForgeService }` (`forge/src/index.ts:17-22`), so it is addressable by name. The GitHub provider requires it (`inject = ['forge']`, `forge-github/src/index.ts:9-10`), and `ForgeSessionService` injects `['forge','sessions','sessionProjections']` (`forge-session/src/index.ts:43`) — two plugins in this composition require `forge` as an injected dependency, so a composition that failed to mount it would fail those plugins visibly rather than silently degrade.
- **Same composition as PACT:** the desktop profile lists both `@deepseek-ai/dsh-experimental-forge-bundle` (`~/.dsh/profiles/desktop/package.json:19`) and the linked `@pact-harness/dsh` in `dsh.profile.bundles`; `cordis.yml` is intentionally an empty patch root, so both compose into one app. The forge bundle's patch inserts `forge`, `forge-github`, `forge-session`, `forge-panel` and the worktree plugins (`dsh-experimental-forge-bundle/cordis.patch.yml`).
- **Not a hook-context call:** vendored hooks run in the Python warm worker, which forks per hook and holds the vendored tree in a separate process (`adapters/dsh/lib/worker.js:1-17`; `python/src/pact_harness/runtime/warm.py:1-27`). A hook cannot see the JS `ctx`; a bridge→worker channel would be a new ABI and is not needed for a doctor row.
- **When it runs:** at lead session activation — the `session.start` handler already has the session cwd (`events.cwdOf(agent)`, `lib/events.js:102-104`), evaluates the vendored SessionStart hook, and writes/re-records the activation record (`index.js:1934-1944`, `:2262-2266`). Readiness is an async fire-and-forget probe in that path (mirroring `reconcileAdoptionSessions`, `index.js:909-925`), gated by `ctx.inject(['forge'], ...)` so a late-mounting service is not missed (existing `runWhenReady`, `index.js:2282-2300`). One writer: lead sessions only (`events.roleOf(ctx, agent) === 'lead'`).
- **Frequency:** once per lead session start/adoption, never per tool call and never inside a hook. Freshness is bounded by session activity; the record carries `checkedAt` and the doctor states its age.

### 1.2 The three-call shape (source-verified API)
```ts
// 1) presence — no invocation
const forge = safeService(ctx, 'forge');                 // ctx.get('forge')

// 2) identity — fs-only (§2)
const url = readGitRemoteUrl(cwd);                       // node:fs, worktree-aware
const repository = forge.repositoryFromRemote(url);      // ForgeRepository | undefined

// 3) readiness — provider-neutral, gh child stays host-side
const result = await forge.readiness(repository, AbortSignal.timeout(5000));
// result: { state: 'ready' | 'unauthenticated' | 'unavailable', message: string | null }
```
Signatures checked in the installed sources: `readiness(repository: ForgeRepository, signal: AbortSignal): Promise<ForgeReadiness>` (`forge/src/index.ts:193-195`); provider `readiness(host, signal)` runs `gh auth status --hostname <host>` with a scrubbed environment (`forge-github/src/provider.ts:343-354`; scrubbing recorded in `docs/review/p6-forge-probe.md:20-24`). `ForgeReadiness.state` is exactly `'ready' | 'unauthenticated' | 'unavailable'` (`forge/src/types.ts:477-482`). `repositoryFromRemote` returns undefined when no provider serves the URL (`forge/src/index.ts:138-148`).

## 2. Repository identity without a shell (G-58 sub-question)

**Settled: yes, with a declared residual.** The session header exposes only `cwd` (`dsh-session/src/types.ts:95-106`), so identity must come from the checkout's git metadata. The bridge already has `node:fs` (`index.js:15`) and needs no subprocess:

1. Start at the session cwd (worktrees are the normal PACT case; `worktree-setup` puts the session in one).
2. Walk up for `.git`: a directory → that is the git dir; a file → read its first line `gitdir: <path>`, resolve it, then read `<gitdir>/commondir` if present (worktrees point back to the main `.git`); the config lives at `<common>/config` or `<gitdir>/config`.
3. Parse `[remote "origin"] url = ...`; fall back to the first remote when `origin` is absent.
4. `ctx.forge.repositoryFromRemote(url)` → `{forge, host, owner, name}` (`forge/src/types.ts:6-15`) or undefined.

No shell is spawned; the only process the readiness path starts is the provider's own `gh` child, host-side, as designed by the probe. Alternatives considered and not recommended: (a) `ctx.subprocess` + `git config --get remote.origin.url` — host-sanctioned but a child process per activation for data that is a file read; (b) a session-record field — does not exist on this pin. Residual (declared, degrades to `not-applicable`): submodule `.git` files pointing into `.git/modules`, bare repositories, `GIT_DIR`/`GIT_WORK_TREE` overrides, and remotes no provider serves.

## 3. The read-only status shape

### 3.1 Record (bridge-written, `{stateRoot}/pact-harness/forge-readiness.json`)
```json
{
  "schemaVersion": 1,
  "kind": "forge-readiness",
  "source": "dsh-bridge",
  "checkedAt": "2026-12-11T23:40:00Z",
  "service": { "mounted": true, "pluginVersion": "0.2.2-rc.5" },
  "repository": { "forge": "github", "host": "github.com", "owner": "michael-wojcik", "name": "pact-harness" },
  "repositorySource": "git-config",
  "session": { "id": "sess-1a2b3c", "cwd": "/Users/mj/Sites/pact-harness" },
  "status": "ready",
  "message": null,
  "detail": null
}
```
- `status` vocabulary: the provider's three states (`ready`, `unauthenticated`, `unavailable`) plus two **consumer-side** states: `not-applicable` (forge service not mounted, no git repository, or no provider serves the remote) and `unknown` (probe threw, or record invalid). Consumer-side states stay distinct from provider states: "the host has no forge bundle" must never read as "GitHub is down".
- `detail` carries the reason for consumer-side states (`forge-service-absent`, `repository-unknown`, `no-provider-for-remote`, `probe-error`) and a bounded error string for `unknown`.
- `message` is the provider's first-line text (`provider.ts:345-350`). It is untrusted text: bounded and stripped at display time (the G-62/G-66 pattern); the record must contain no token-shaped value (W5).
- `session` records the activating session (`id`, `cwd`) and the doctor row appends it. The record is one global last-writer-wins file, so the row must say which session and checkout wrote it.
- Write rules: atomic temp+rename, mode 0600, one writer (lead session activation); a failed write keeps the previous record rather than deleting it.

### 3.2 State and absence semantics the doctor must apply
| Record state | Doctor rendering |
|---|---|
| absent | `not reported (no bridge record)` — informational, never green |
| `ready` | `ready (host owner/name, checked <age>)` |
| `unauthenticated` / `unavailable` | the state + provider message, plus one warning line |
| `not-applicable` | `not applicable (<detail reason>)` — informational |
| `unknown` / unreadable JSON | `unknown (record unreadable or probe error)` — never green |
| `checkedAt` older than the freshness bound (proposal: 24h) | `stale (checked <age>)` |

## 4. How the Python doctor reports it

- **Read path:** `_cmd_doctor` (`python/src/pact_harness/cli.py`) reads `{state.path}/pact-harness/forge-readiness.json` when `adapter == "dsh"` — the same shape as the activation-record read (`:1065-1075`) and the worker-identity check (`:936-964`).
- **Payload:** `"forge_readiness": { ...record fields..., "display": "<derived state line>" }` beside `github_readiness` (`:1338`) and `worker_identity` (`:1340`).
- **Human output:** a row beside `github       : ...` (`:1593`): `forge        : ready (github.com owner/name, checked 12m ago)`. When not ready, one warning `forge readiness: <status> -- <message>` mirroring `:1305`. When absent or not-applicable, the row prints the reason and adds **no warning** — a host without the forge bundle is not a defect.
- **Exit code:** unchanged (warning-class at most), matching the github row's contract (`python/tests/test_doctor_github.py:1-13`). This is the non-advisory consumer the security ruling allows.
- **Explicitly not this:** the doctor must not shell `gh` itself for this row. That is what the generic `github readiness` row already does (`cli.py:744-790`); duplicating it under a forge label would not exercise the forge service and would not upgrade the P6 honest limit. The forge row's value is that it reports **what the host's forge service saw**.

## 5. Degradation matrix (host without forge → "not applicable", never a fake pass)

| Condition | record | Doctor |
|---|---|---|
| Desktop profile, forge bundle mounted, gh ready | mounted / `ready` | ready row |
| Mounted, credentials missing | mounted / `unauthenticated` | state row + warning |
| Mounted, gh missing or host unreachable | mounted / `unavailable` | state row + warning |
| Headless / profile without the forge bundle | `not-applicable` (`forge-service-absent`) | "not applicable" row, no warning |
| Session cwd is not a git checkout, or no remote | `not-applicable` (`repository-unknown`) | "not applicable" row |
| Remote not served by a registered provider | `not-applicable` (`no-provider-for-remote`) | "not applicable" row |
| Probe throws / times out | `unknown` (`probe-error`) | "unknown" row, warning |
| Old host, bridge never wrote the record | absent | "not reported" row |
| Record corrupt/unreadable | `unknown` | "unknown (record unreadable)" |
| Record older than the freshness bound | last state + age | "stale" row |
| Non-DSH adapter | row not rendered | — |

## 6. Witnesses the implementation must carry

| ID | Witness | Mutation that must red | Negative control |
|----|---------|------------------------|------------------|
| W1 | Bridge calls `ctx.forge.readiness` with the resolved `ForgeRepository` and an AbortSignal, then writes the record (fake `ctx` + temp state root; JS test beside `wire.test.js:1829-1920`) | delete the call → record absent → red | `ctx` without forge → `not-applicable` record, no throw |
| W2 | Repository resolution is fs-only: `.git` dir, `.git` file + `commondir` worktree, no origin → first remote, no remote → `repository-unknown`; assert **no** spawn/subprocess on the path | swap in a shell-based resolver → the no-spawn assertion reds | non-git cwd → `not-applicable` |
| W3 | Doctor renders each record state: ready/unauthenticated/unavailable/not-applicable/unknown/absent/stale/corrupt, exact strings + payload keys (fake state root, no network) | remove the absent-record branch → "not reported" becomes a fake ready → red | **no record must never render ready**; ready must be silent in warnings (`test_doctor_github.py:212-236`) |
| W4 | Degradation: no record and host without the service both produce a none-error row; doctor exit 0; no warning for not-applicable | make absent an error → red | mounted-but-unauthenticated still warns |
| W5 | Record hygiene: no token-shaped string in the fixture record; `message` stripped/bounded at display; mode 0600; atomic write leaves no partial JSON | embed a token-shaped value → red | hostile `message` with ESC/OSC reds the sanitizer witness |
| W6 | Non-advisory invariant: no bridge decision/gate/hook reads the record or its key; no model-facing forge tool registered (tool snapshot unchanged); static test like `test_doctor_github.py:693` | reference the record from a gate → red | catalog/tool snapshot stays byte-identical |
| W7 | **Live reachability (class C, required before promotion):** a real activation record from this profile shows `services.forge: true` **and** a `forge-readiness.json` with a real `repository`/`status`; this is the observation the P6 probe could not take (`p6-forge-probe.md:61-65`) | fabricated record → the witness must name the recording | a profile without the bundle produces `services.forge: false` + `not-applicable` |

Security C1–C6/W1–W7: those IDs are cited in `docs/plans/p7-post-p6-heads-plan.md:26,91,115` and the G-58 row but **their enumerated text is not committed in this repo**. The implementation must obtain the security engineer's list at review; the witness set above is proposed to cover it (read-only surface, no credentials, no shell for identity, no bridge decision, no model-facing tool, sanitized untrusted text, degraded hosts).

## 7. Boundary (lead ruling, recorded explicitly)

- **Doctor-visible readiness row only.** No model-facing forge tool, no `pact_forge_status`, no new hook decision, and no gate or bridge decision reads the record or the readiness state. This is the "non-advisory consumer" the security ruling conditions on (`docs/plans/p7-post-p6-heads-plan.md:91,217`); a model-facing status tool is a **different approval that has not been given**.
- **No forge mutation path.** `merge_guard_pre` remains Bash-only; a native forge merge still bypasses it; this consumer reads readiness and nothing else.
- **Not a claim.** No claim-matrix row is added and no G-58 promotion is asserted; promotion remains the lead's decision after the witnesses land.
- **Not authority.** The record is written by the bridge process but its path is writable by any agent-run shell; the doctor treats its content as reported evidence (untrusted text, sanitized, bounded), never as a gate input — the same limit the activation record already carries.

## 8. Options ranked by cost

| Rank | Option | Cost | Why / why not |
|---|---|---|---|
| 1 | **A — bridge-written `forge-readiness.json` + doctor row + `services.forge` presence in the activation record** | S: ~1 new lib module in `adapters/dsh/lib/`, one handler in `index.js`, one record-read block in `cli.py`, two test files, docs | Uses the real service, answers the P6 honest limit, matches the approved doctor-row boundary, mirrors existing activation/github patterns |
| 2 | **B — extend `dsh-activation.json` with the readiness block instead of a new file** | S− | No new file, but couples readiness freshness to activation-record semantics (written late and re-recorded as services mount; a stale readiness inside an "activation" record reads fresher than it is). The `services.forge` boolean belongs there regardless. |
| 3 | **C — Python doctor shells `gh auth status` for a forge row (duplicate of github readiness)** | S | Does not use the forge service, does not observe registration, answers "GitHub works" under a forge label — the claim-without-witness class the entry condition forbids. Already effectively exists as `github readiness`. |
| 4 | **D — no consumer; return G-58 to gated** | 0 | The fallback if no seam existed. It does exist; keep as the honest floor if W7 cannot be recorded. |
| — | **E — model-facing forge status tool** | out of boundary | Different approval, not given; not considered here. |

## 9. Honest limits

- **Reachability is source + composition evidence (A).** No live `ctx.forge` introspection is possible from this subagent; W7 upgrades it. Until W7 exists, the seam is "viable in principle" exactly as the P6 record said (`docs/review/p6-forge-probe.md:67-72`).
- The forge API is experimental at `0.2.2-rc.5`; the record pins the plugin version. The doctor whitelists the fields it knows (repository `forge/host/owner/name`, service `mounted/pluginVersion`, session `id/cwd`) and drops unknown record fields; unknown states render `unknown`, never ready.
- Readiness proves credentials, not per-repository permissions (unchanged from `p6-forge-probe.md:118-121`).
- `watch.latest` is deliberately not consumed; no change-request status is claimed.
- Freshness is bounded by session starts; long sessions show age, and the doctor must print it (the implemented row applies staleness to every state except an absent record).
- An explicit plugin `config.stateRoot` has no Python twin: the state-root agreement claim covers env-derived resolution (PACT_HOME, `~`, the adapter default) only. A deployment that sets the config override must also give the doctor the same PACT_HOME, or the doctor resolves a different state root and reads no record.
- A `..` segment in `PACT_HOME` or `config.stateRoot` is rejected by the bridge. JS path folding is lexical while the OS resolves symlinks before `..`; with a symlinked HOME the two sides can disagree on the target, so the bridge refuses to load rather than writing a record the doctor would not read. Python still resolves such paths; the rejection is bridge-side honesty, not a Python change.
- The C1–C6/W1–W7 enumeration is not in-repo; security supplies it at review.

## Evidence index

| What | Where |
|---|---|
| Forge service declaration + readiness/watch/latest APIs | `dsh-experimental-forge/src/index.ts:17-22,193-195,479-497,515-521` |
| Readiness states and repository type | `dsh-experimental-forge/src/types.ts:6-15,477-482` |
| Provider readiness command + remote mapping | `dsh-experimental-forge-github/src/provider.ts:96-100,343-354` |
| Provider requires the service | `dsh-experimental-forge-github/src/index.ts:9-10`; `dsh-experimental-forge-session/src/index.ts:43` |
| Bundle mount + profile composition | `dsh-experimental-forge-bundle/cordis.patch.yml`; `~/.dsh/profiles/desktop/package.json:19`; `cordis.yml` (empty root; composition is all patches) |
| Session header (cwd only) | `dsh-session/src/types.ts:95-106` |
| Bridge service pattern + activation record | `adapters/dsh/index.js:15,210-212,272-300,677-690,1934-1944,2262-2266,2282-2300` |
| Doctor record/row patterns | `python/src/pact_harness/cli.py:936-964,1065-1075,1300-1305,1338,1593` |
| Host sources extraction | asar header reader (local, read-only) → `/tmp/g58-forge`; commands recorded in the session journal |
| Consumer option in the plan | `docs/plans/p7-post-p6-heads-plan.md:26,91,115,217`; `docs/roadmap.md:135` |
| P6 probe verdict + honest limits | `docs/review/p6-forge-probe.md:9-14,61-72,118-128` |
