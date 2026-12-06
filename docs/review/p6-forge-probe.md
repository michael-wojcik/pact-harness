# P6 — C1 forge probe record (readiness, bridge viability, cleanup)

> P6 commit 7 (`docs: C1 forge probe record`). **Docs only — no code.** Base
> `38b3b82`. Inputs: [`docs/preparation/p6-probes.md`](../preparation/p6-probes.md)
> §1 (the PREPARE probe) and
> [`docs/architecture/p6-design.md`](../architecture/p6-design.md) §7.2/§7.3
> (P6-6: probe-only deliverable).
>
> **Verdict: GO as a probe-only deliverable.** Forge readiness is literally
> `gh auth status --hostname <host>` → `ready`; a bridge-side status read is
> service-callable (`ctx.forge.readiness/watch/latest`) with the `gh` child
> host-side; **no PACT-owned consumer exists, so P6 ships no forge tool** (the
> plan's C1 decision stands). The throwaway probe repository is **absent and
> verified absent** (§4).

## 1. Readiness (P6-6) — re-verified for this record

The GitHub provider's readiness is exactly one host command
(`dsh-experimental-forge-github/src/provider.ts:343-354`): a configured-host
check, then `gh auth status --hostname <host>`; exit 0 ⇒ `{state: 'ready'}`,
non-zero ⇒ `unauthenticated` with the first stderr/stdout line, and a missing
`gh` ⇒ `unavailable`. The child is `execa` with a **scrubbed environment**
(`gh.ts`: `env: {...scrubbedParentEnv(), ...}`, `extendEnv: false`), so
`GH_TOKEN`/`GITHUB_TOKEN` never reach it and gh uses its own credential store.

Recorded 2026-12-05 (this tree's base):

```text
$ gh auth status --hostname github.com
github.com
  ✓ Logged in to github.com account michael-wojcik (keyring)
  - Active account: true
  - Git operations protocol: ssh
  - Token: gho_************************************
  - Token scopes: 'admin:public_key', 'delete_repo', 'gist', 'read:org', 'repo', 'workflow'
$ echo $?        # provider readiness mapping: 0 => {state:'ready'}
0
```

The token value is masked by gh and is not recorded here. `repo` and `workflow`
cover the provider's read paths (pull requests/GraphQL, check runs).
**Scope drift vs the PREPARE probe:** the probe recorded scopes
`'admin:public_key', 'gist', 'read:org', 'repo', 'workflow'`; the current store
also carries `delete_repo`. Readiness semantics are unchanged (the probe is
`gh auth status`, not a scope check), but the recorded scope list is refreshed
here so a later reader is not surprised by the extra grant.

## 2. Registration in the host profile (source evidence)

- The desktop profile's bundle list contains `@deepseek-ai/dsh-experimental-forge-bundle`
  (`~/.dsh/profiles/desktop/package.json` → `dsh.profile.bundles`).
- That bundle's patch mounts the registry and the GitHub provider unconditionally
  (`dsh-experimental-forge-bundle/cordis.patch.yml` → `@deepseek-ai/dsh-experimental-forge`,
  `@deepseek-ai/dsh-experimental-forge-github`).
- The registry registers a provider (`dsh-experimental-forge/src/index.ts:113`)
  and announces `forge/providers-changed` (`:121` registers the listener; `:564`
  emits `ctx.parallel('forge/providers-changed', …)`; `:29` is the event-type
  declaration); `readiness(repository, signal)` delegates to the provider by
  forge family (`:193-195`).

**Honest limit:** a subagent has no seam to introspect the live `ctx.forge` instance
in the app process (the activation record's `services` block covers only
agent-teams/subagents/tools/sandbox policy). "The provider is registered in the
running session" is therefore profile + bundle source evidence, not an observed
registration; a headless mount or a recorded doctor service row would upgrade it.

## 3. Bridge-side viability — service-callable, but no consumer today

The forge service is **provider-neutral**: a bridge consumer would call
`ctx.forge.readiness(repository, signal)`, open a watch, and read
`watch.latest` (`ChangeRequestUpdate | undefined`). The `gh` child stays
host-side — the bridge spawns no shell for status.

```ts
// dsh-experimental-forge/src/index.ts (shape, not an API contract)
readiness(repository: ForgeRepository, signal: AbortSignal): Promise<ForgeReadiness>
// ... watching a change request shares one polling loop per forge; the
// per-watch state carries `latest: ChangeRequestUpdate | undefined`.
```

**P6 ships no forge tool.** There is no PACT-owned consumer for a forge status
read today (plan C1); adding a tool with no consumer would create a claim without
a behavior witness. Post-P6 entry condition (unchanged): an approved consumer plus
a read-only status shape; any forge **mutation** still needs an enforced gate —
a native merge bypasses `merge_guard_pre` (a Bash-only matcher), so the probe is
read-only by decision.

## 4. Cleanup — the throwaway probe repository

The PREPARE probe created one private, empty repository for repo-scoped reads
(`michael-wojcik/p6-probe-20261205-2128`, recorded in
[`p6-probes.md`](../preparation/p6-probes.md) §1.2/§1.4) and left it marked for
deletion. **At this record's time it no longer exists**, verified with three
independent reads (this commit ran no delete command — the repository was already
absent, so no destructive action was performed):

```text
$ gh repo view michael-wojcik/p6-probe-20261205-2128 --json name,visibility,isEmpty
GraphQL: Could not resolve to a Repository with the name 'michael-wojcik/p6-probe-20261205-2128'. (repository)
$ echo $?        # view
1
$ gh api repos/michael-wojcik/p6-probe-20261205-2128
{"message":"Not Found","documentation_url":"https://docs.github.com/rest/repos/repos#get-a-repository","status":"404"}
$ echo $?        # api
1
$ gh repo list michael-wojcik --limit 100 --json name   # filtered for 'p6-probe'
[]                                                         # (100 repos listed)
```

Resolution: the repository is **deleted and verified deleted**. The PREPARE
record's "left in place, marked for deletion" line is superseded by this section;
the deletion happened after PREPARE and is not attributed here (no session log in
this commit records it). No remote or checkout of this project was ever pointed
at that repository.

## 5. Honest limits

- Readiness proves **credentials**, not per-repository permissions; the PREPARE
  repo-scoped reads were the compensating evidence and cannot be re-run against a
  deleted repository. A future probe should re-create a throwaway repo, exercise
  the read paths, then delete it **within one recorded session**.
- The live `ctx.forge` instance in a running app session was not observed (§2).
- The token-scope list drifted since PREPARE (`delete_repo` added); the readiness
  command and its exit-0 mapping are unchanged.
- No change request was exercised before deletion (the PREPARE probe's PR list was
  empty); "no status snapshot" remains accurate.
- This record is **not** a capability claim: the claim matrix carries no forge row,
  and this commit adds none.

## 6. Reproduction index

| Command | Purpose |
|---|---|
| `gh auth status --hostname github.com` | provider readiness (exit 0 ⇒ ready) |
| `gh repo view michael-wojcik/p6-probe-20261205-2128 --json name` | deletion check (exit 1, GraphQL not found) |
| `gh api repos/michael-wojcik/p6-probe-20261205-2128` | deletion check (HTTP 404) |
| `node /tmp/asar-read.js read dsh/node_modules/@deepseek-ai/dsh-experimental-forge/src/index.ts` | registry readiness/delegation source |
| `node /tmp/asar-read.js read dsh/node_modules/@deepseek-ai/dsh-experimental-forge-github/src/provider.ts` | readiness command source |
| `cat ~/.dsh/profiles/desktop/package.json` | bundle registration evidence |
| `grep -R "p6-probe" docs/preparation/p6-probes.md` | the PREPARE provenance |
