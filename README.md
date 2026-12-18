# pact-harness

A platform-neutral harness that runs [PACT](https://github.com/Synaptic-Labs-AI/PACT-Plugin) on any agentic coding platform.

PACT is a Claude Code plugin: an orchestrator plus twelve specialists, a
PREPARE → ARCHITECT → CODE → TEST cycle, a task board, persistent memory, a
durable journal, and 35 hook registrations across 29 modules. This repository
makes that same core installable elsewhere — starting with DeepSeek Harness —
without forking or patching it.

## How it works

The harness treats Claude Code's hook protocol as the internal ABI:

1. A platform adapter normalises its native event into `pact.event.v1`.
2. The runtime synthesises Claude-shaped stdin and environment, then runs the
   **vendored, unmodified** hook.
3. The hook's stdout and exit code are decoded into `pact.directive.v1`.
4. The adapter renders those directives back into the platform's own decision
   model.

The core stays unmodified, so upstream's own suite remains the regression oracle
and an upstream release is a submodule bump plus a conformance run.

## Install

The harness runs on Python 3.12 or later. From a checkout:

```sh
git clone --recurse-submodules <this repo>
cd pact-harness
pip install -e python
pact doctor
```

From PyPI:

```
python -m pip install pact-harness
```

That installs the CLI and the Python library. The hooks themselves are the
vendored PACT tree, which is part of a harness checkout rather than the wheel, so
a bare pip install reports the plugin root as unresolved: use a checkout, or
point `PACT_PLUGIN_ROOT` at a PACT tree. `pip install -e python` installs the CLI and the bridge from source.

### DeepSeek Harness

```sh
pact install dsh --profile pact
dsh --profile pact "implement the feature"
```

That creates a bootable profile from the shipped `headless` template, links the
bridge into it, compiles PACT's personas, commands and skills next to the
profile, and writes a managed block into the profile's patch layer. A fresh
install enforces two gates; see [mode](#enforcement-mode). The profile, the
patch block and the compiled playbook are all removable with
`pact uninstall dsh --profile pact`.

The bridge bundle is also published on npm as `@pact-harness/dsh`, so a profile can add it
directly with `dsh plugin --profile <name> add @pact-harness/dsh`. `pact install dsh` additionally compiles the playbook
(personas, commands, skills) next to the profile and writes the enforcement block.

Full quickstart, including how to prove the installation without a model key:
[docs/platforms/dsh.md](docs/platforms/dsh.md).

### Antigravity

```sh
pact install antigravity
agy --agent pact-orchestrator
pact doctor --adapter antigravity
```

That installs a self-contained native Antigravity plugin (**Tier T2**, verified
on `agy 1.6.0`) into `~/.gemini/config/plugins/pact/` (or a portable workspace
plugin at `.agents/plugins/pact/` with `pact install antigravity --scope workspace --target .`),
bundling schema-clean `plugin.json`, 128×128 `assets/logo.svg`, root `hooks.json`
wiring all 6 host hooks (`SessionStart`, `PreInvocation`, `PostInvocation`,
`PreToolUse`, `PostToolUse`, `Stop`) via a pure-stdlib fail-closed
`./scripts/pact-hook.py` shim, a lazy detached warm worker
(`ag-<sha256(resolved_plugin_root)[:12]>.sock`, with legacy `antigravity.sock`
fallback when `pluginRoot` is unset),
`mcp_config.json` exposing 19 MCP tools including the generalized executable
**MCP PACT Board** (`PACT_HOME/antigravity/board/`), `rules/AGENTS.md`, bundled
`protocols/`, all 13 least-privilege personas in `agents/*.md` (`inheritMcp: false`
on read-only reviewers `pact-auditor` and `pact-security-engineer`), and **34
zero-symlink copied skills** (21 vendored + 13 compiled `/pact-*` commands, with
oversized skills split into `<= 24 KB` wrappers pointing to relative
`references/full.md` so `agy plugin validate --strict` exits 0 with 0 warnings).
A fresh install runs in `shadow` mode enforcing `git_commit_check` (proven
Claude/Antigravity verdict parity) with fail-safe `defaultRole: "unknown"`,
deterministic `rootConversationId` teammate identity, and `--mode enforce`
auto-pinning Tier T2-incompatible `acceptance_stall_launcher`, `dispatch_gate`,
and `merge_guard_pre` to `shadow` unless explicitly opted in. All 5 validated
Antigravity JSON artifacts (the 4 conformance matrices plus
`antigravity-parity-matrix.json` under `docs/conformance/antigravity-*.json`)
are checked by `pact doctor --adapter antigravity`; remove cleanly (preserving
user-owned skills) with `pact uninstall antigravity`.

Full guide, gate matrix, event/tool tables, and declared limits:
[docs/platforms/antigravity.md](docs/platforms/antigravity.md).

### Kimi Code

Kimi Code uses a per-user managed plugin and the warm PACT worker. The certified
host receipt is CLI 2.10.0 with Desktop 1.7.0 (embedded core 2.10.0); CLI binary
SHA-256 `79689722e5d41b23d05fec4b566133e83f3a5a33a768a6c26ef0ee0459304391`.
Start in an isolated home while evaluating an update:

```sh
WORK=$(mktemp -d /tmp/pact-kimi.XXXXXX)
mkdir -p "$WORK/home" "$WORK/kimi" "$WORK/state"
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" \
  PACT_HOME="$WORK/state" \
  pact install kimi-code --mode shadow --main-agent pact-orchestrator
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" \
  PACT_HOME="$WORK/state" pact doctor --adapter kimi-code
```

Launch the main session explicitly as `pact-orchestrator`, use ACP or Desktop for
the full Stop/SessionEnd lifecycle, and run exactly one specialist at a time.
The adapter derives **T2**. Native permission approval remains necessary for
high-assurance use because a hook that cannot launch or times out fails open.
Plugin commands are version-sensitive; the managed assets support explicit
command-shaped Skill invocation as the fallback. See
[docs/platforms/kimi-code.md](docs/platforms/kimi-code.md) for the parity
matrix, MCP coordination contract, update receipts and selective uninstall.

### MCP platforms

```sh
pact mcp serve
```

Any client that speaks MCP over stdio can call `pact_event`, `pact_gate`, the
memory tools and the journal tools. This is the honest advisory tier: the tools
report what PACT thinks, and nothing on this path can veto a tool call. See
[docs/platforms/mcp.md](docs/platforms/mcp.md).

Platforms that read an `AGENTS.md` file can also have the policy and the skills
installed into the project:

```sh
pact install generic --target .
```

See [docs/platforms/generic.md](docs/platforms/generic.md).

### Claude Code

The default is unchanged: keep using the PACT plugin as it is. The harness does
not replace it and does not intercept it; it ships the same pinned core and a
`pact` command that, invoked bare, still launches
`claude --agent PACT:pact-orchestrator` exactly as upstream's launcher does.

There is also an opt-in bridged mode that routes every hook through the harness,
gated on a byte-parity check across the 53-cell corpus:

```sh
pact install claude-code --mode bridged --target ~/.pact/claude-bridged
```

See [docs/platforms/claude-code.md](docs/platforms/claude-code.md).

## Commands

| Command | What it does |
|---|---|
| `pact doctor` | Report what is actually wired: adapter, tier, registry, pin, transport, and GitHub readiness. Exits non-zero when a claim cannot be backed; the GitHub row is warning-class and never an error. |
| `pact install dsh` / `pact uninstall dsh` | Install or remove the bridge in a DeepSeek Harness profile. |
| `pact install antigravity` / `pact uninstall antigravity` | Install or remove the native Antigravity plugin (global or `--scope workspace`). |
| `pact antigravity hook` | Run the Antigravity lifecycle hook bridge against one hook payload on stdin. |
| `pact install … --venv` | Also create the memory CLI's virtual environment under the state home. |
| `pact install generic` / `pact uninstall generic` | Write the managed `AGENTS.md` section and link the skills for an advisory platform. |
| `pact install claude-code` | Native mode (nothing to install) or `--mode bridged --target DIR`, gated on byte parity across the 53-cell corpus. |
| `pact install kimi-code` / `pact uninstall kimi-code` | Install or selectively remove the per-user Kimi managed plugin; use `--mode shadow|enforce` and `--main-agent pact-orchestrator` for lead-aware PACT operation. |
| `pact hook HOOK` | Run one hook against one frame and print what it did (add `--raw` for the process result). |
| `pact migrate-state --to DIR` | Move a state root, refusing a partial move; a canonical memory store moves with the root and the compat link is re-pointed atomically. |
| `pact migrate-memory --to DIR` | Move the legacy home-pinned memory DB behind a declared compat symlink (dry-run by default; `--apply`; `--rollback BACKUP_DIR` restores the original bytes and verifies resolution). |
| `pact capabilities` | The adapter's declared capability set and derived tier. |
| `pact paths` | Every resolved path, including the upstream-pinned memory location. |
| `pact memory status` | The memory backend's location and whether a store exists (never opens it). |
| `pact conformance` | Run every hook registration against the corpus; all 35 must be covered and understood. |
| `pact corpus harvest / replay` | Record the corpus verdict matrix for a tree, then replay it against another to name what moved. |
| `pact upstream inspect / diff / verify / check` | Extract the upstream surface, grade a change L0–L4, check a tree still fits, and report how far the pin is from the latest release. |
| `pact dev link --plugin DIR` / `pact dev unlink` | Run against a working checkout instead of the pin; `doctor` reports the override and whether that tree is dirty. |
| `pact playbook build --platform dsh --out DIR` | Compile personas, commands, skills and protocols for a platform. |
| `pact mcp serve` | Advisory tools over MCP stdio. |
| `pact serve` | The warm hook worker the bridge uses. |

`pact doctor` also reports a **github readiness** row, so an agent that sees an
unverifiable GitHub ref can tell "GitHub/auth is temporarily broken" apart from
"the thing genuinely is not there". It runs `gh` with a short timeout (no HTTP
client) and prints one of four states with a one-line reason:

- `ready` — `gh` is installed, authenticated, and a cheap reachability call
  answered. `ready` adds no warning: healthy GitHub leaves the doctor green.
- `unauthenticated` — the credentials are absent or rejected. A failed auth
  probe is never trusted on its own: the row re-probes reachability
  independently (`gh api --method GET /rate_limit`), and only a *reachable* API
  with failed auth is `unauthenticated`. *Reachable* means the API answered: a
  GitHub auth phrase, or an HTTP 401/403 corroborated by a GitHub URL in the same
  message — a bare 401/403 can be the proxy's own status and is not evidence that
  GitHub answered. When `gh` has no credentials at all it refuses client-side,
  the row says `unauthenticated` and records that reachability was not tested.
- `unreachable` — the network path failed: a timeout, a network-shaped `gh`
  error, or any failure after a successful auth check. A failure that is neither
  a network class nor GitHub auth evidence (for example a proxy 502, or a bare
  proxy-origin 401/403) is `unreachable` with the captured text, so the
  ambiguity is visible in the reason rather than guessed away.
- `unavailable` — no executable `gh` on `PATH`, or `gh` is present but cannot be
  executed (for example a file that fails to exec).

Every non-ready state is exactly one warning: the row is warning-class, never an
error, and never affects the tier gate. It is also doctor-only — no other command
runs it, no bridge decision consults it, and forge itself remains untracked.
`PACT_GH` overrides the command path (tests drive fake `gh` scripts through the
real classifier).

Two honest limits are recorded here rather than hidden: `gh`'s stderr wording is
version-dependent, so the classifier re-probes reachability instead of trusting
the auth probe's text and reports a labelled ambiguity when neither probe is
decisive; and the reachability probe assumes `gh api --method GET /rate_limit`
stays cheap and accessible (the endpoint answers anonymously upstream; `gh`
still needs credentials to issue the call).

Bare `pact`, or `pact` with flags only, passes through to the upstream Claude
Code launcher. That is deliberate: upstream documents symlinking its own `pact`
onto `PATH`, and a harness that claimed the name and then errored would break
every existing user.

## Enforcement mode

A fresh DeepSeek Harness install runs in `shadow`: every gate computes and
journals its verdict, and only two of them act. `merge_guard_pre` and
`git_commit_check` are enforced from the first session because both read
`tool_input.command`, which DSH supplies under the identical key — no name or
argument mapping sits between the gate and its input. Every other refusing gate
waits until the mapping is proven.

Kimi Code has the same shadow/enforce distinction: shadow reports refusals and
rewrites without applying them; enforce renders an explicit denial or native
rewrite. Its sibling gate matrix certifies individual gates independently, so
enabling the host-wide enforce mode does not promote an unproven parity row; the
matrix is a certification baseline, not a per-gate runtime selector. If the
Python shim itself cannot start or exceeds the host deadline, Kimi fails open.

## Measured decisions

- **Latency.** A single file edit ran five hooks when these numbers were
  measured (six since the v4.9.4 absorb added `acceptance_stall_launcher`). First
  run without bytecode caches: 4.1–4.8 s. Steady state: 201–380 ms. Warm
  transport: 28–31 ms. See [docs/latency.md](docs/latency.md).
- **Counts.** 35 registrations on **13** manifest event names (PACT's model folds
  `PostToolUseFailure` into `PostToolUse`), 29 registered modules, 4 async
  registrations (`pin_marker_writer` twice, `file_tracker`, and `session_end`).
- **Forking.** A transport that forks must never be called from several threads:
  a child forked from a worker thread can deadlock on a lock held at that
  instant. The runtime enforces this with `supports_parallel`.

## Status

Milestones M0–M6 are implemented: contract, adapters, warm transport, DSH
bridge, playbook compiler, MCP adapter, the upstream compatibility pipeline, and
the release surface. v0.1.6 is published on GitHub, PyPI and npm.

Four lanes guard it: contract (push, PR and tag: tests, pin invariant and
upstream's own suite), release (tags: build and publish to PyPI and npm over
OIDC), model-nightly (a real model-backed DSH session), and upstream (daily:
upstream main still fits, plus the release loop below).

The upstream loop is automated as far as judgement allows:

- The release radar runs pact upstream check, and when a PACT release is
  waiting it pre-qualifies that tag (diff, verify, conformance/parity, corpus
  drift), writes the L-level to the job summary, opens or updates an
  upstream-bump issue, and turns the lane red unless the bump is mechanical.
- With the repository variable AUTO_BUMP=true, an L0/L1 waiting release also
  gets a prepared pull request: pin, surface manifest, corpus baseline, harness
  version and changelog. The PR is never merged and no tag is created; a person
  merges it and tags the release.
- The model-nightly workflow also runs the orchestration lane twice: a keyless
run with a scripted provider, and a real-model run, both asserting the bootstrap
skill, the shared task board, the secretary spawn, the team roster and the marker.

The qualify workflow is on demand: give it an upstream tag and it runs
  PACT's own suite at that tag plus the harness compatibility probes, for when
  the radar's cheap evidence is not enough before an L2/L3 absorb. With
  record_corpus it also records the hook frames that suite exercises and uploads
  them, so upstream's own tests can become parity cells.

The qualify workflow is on demand: give it an upstream tag and it runs PACT's
own suite at that tag plus the harness's compatibility probes, which is the
expensive pre-qualification for an L2/L3 absorb.

The last assertion -- a live model-backed turn with the bridge mounted -- is
covered by `.github/workflows/model-nightly.yml`, which installs DSH from npm on an
Ubuntu runner and runs `tools/model-lane.sh` with the repository's
`DEEPSEEK_API_KEY` secret. First successful run: `dsh` exited 0, 223 events,
no error events, and the bridge wrote its activation record.

## Development

```sh
git submodule update --init
PYTHONPATH=python/src python3 -m pytest python/tests -q
(cd adapters/dsh && node --test test/*.test.js)
tools/check-vendor-pin.sh
```

To run against a working checkout instead of the pin — for testing an upstream
change before it is tagged — link it once:

```sh
pact dev link --plugin ../PACT-Plugin
pact doctor            # plugin root: ... (dev-link), reports a dirty tree
pact dev unlink
```

Precedence is `PACT_PLUGIN_ROOT` (one command), then the link, then the pin. A
link whose tree has moved or been deleted is ignored rather than breaking every
command, and `doctor` warns when the tree in use has uncommitted changes.

- [docs/plan.md](docs/plan.md) — the approved plan: contract, adapters, milestones.
- [docs/roadmap.md](docs/roadmap.md) — the living universalization roadmap: gap register, milestones, session protocol.
- [docs/progress.md](docs/progress.md) — where the implementation is, and what is next.
- [docs/architecture.md](docs/architecture.md) — subsystem map.

## Layout

- `vendor/pact-plugin` — PACT, pinned as a git submodule. Never edited.
- `harness/pact-pin.json` — the pin of record; CI compares it against the submodule.
- `harness/upstream-surface.v1.json` — the extracted surface baseline.
- `python/src/pact_harness/` — the runtime.
- `adapters/dsh/` — the cordis bridge.
- `adapters/kimi-code/` — the Python-standard-library Kimi host plugin and captured wire fixtures.
- `tools/` — repository tooling, including the upstream sync script.

## Publishing

A tag whose version matches every manifest triggers the release lane: both test
suites, the vendor-pin check, the build, a GitHub release, and optionally PyPI
and npm.

- **npm**: the bridge is published by the release lane with trusted publishing
  (OIDC), no stored token, under the `@pact-harness` scope. Register a trusted publisher on
  npmjs.com for `@pact-harness/dsh` (GitHub Actions, owner `michael-wojcik`, repository `pact-harness`, workflow
  `release.yml`, environment `npm`, direct publish allowed), then set the repository
  variable `NPM_PUBLISH=true`. The first publish must follow within two days of registering.
- **PyPI**: register a pending trusted publisher on PyPI (project
  `pact-harness`, owner `michael-wojcik`, repository `pact-harness`, workflow `release.yml`,
  environment `pypi`), then set the repository variable `PYPI_PUBLISH=true`. The lane exchanges
  OIDC for a short-lived token, so no PyPI secret is stored.

## License

MIT; see [LICENSE](LICENSE). PACT is MIT and remains the property of its authors;
see `vendor/pact-plugin/LICENSE`.
