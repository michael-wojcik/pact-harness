# Kimi Code: evidence-bound PACT parity

Kimi Code declares **T2**. The tier is derived from `KimiCodeAdapter.capabilities`:
native tool pre/post events plus an explicit pre-dispatch veto earn T2; the absence
of a native PACT task board prevents T3. This page does not treat packaging an
asset, accepting a hook name, or returning exit 0 as proof of behavior.

The machine-readable companions are the source for detailed claims:

- `docs/conformance/kimi-code-parity-matrix.json` — every upstream event,
  registration, hook module and packaged asset, plus workflows, state, MCP,
  security and uninstall dispositions.
- `docs/conformance/kimi-code-gate-matrix.json` — per-gate mode, parity and
  promotion evidence.
- `docs/conformance/kimi-code-tool-catalog.json` — every observed or documented
  native tool and every mutating channel.
- `docs/conformance/kimi-code-claim-matrix.json` and
  `docs/conformance/kimi-code-witness-bindings.json` — all 30 Capability rows,
  their honest limits and their bound evidence identities.

## Certified host and evidence window

The current integration pin is PACT 4.9.12 at submodule
`1e25abdf3539feffca098786836c11925591a6dc`. The Kimi CLI/Desktop empirical
receipts in this section are historical and were captured against PACT 4.9.4 at
`25030f89b95bc7575e80eb5fa68b39c1e29017db`:

| Surface | Certified receipt | Update-sensitive boundary |
|---|---|---|
| Kimi CLI | 2.10.0; binary SHA-256 `79689722e5d41b23d05fec4b566133e83f3a5a33a768a6c26ef0ee0459304391` | Re-run wire, decision and command probes when the binary hash changes. |
| Kimi Desktop | app/version build 1.7.0; embedded core `serverVersion` 2.10.0; Electron 45.1.0 observed | Record app version, embedded core and payload captures independently of the separate CLI binary. |
| CLI runtime | Node single-executable application; Node 24.16.0 identified in the binary | This is an implementation detail, not a supported plugin runtime. The adapter uses Python 3.12 stdlib. |
| PACT historical host evidence | 4.9.4; 13 events, 35 registrations, 29 registered modules, 13 agents, 14 commands, 21 skills, 22 protocols | Re-run registry and upstream-surface checks on every pin move. |
| PACT current integration | 4.9.12; 13 events, 35 registrations, 29 registered modules, 13 agents, 14 commands, 21 skills, 22 protocols | Bound to `1e25abdf3539feffca098786836c11925591a6dc` and the current-tree registry checks; checked-in `scripts/review_scratch.py` synced byte-identically (406,308 B), refusal/deferred caps raised to 8,000 chars (`MAX_REFUSAL_CHARS` / `MAX_DEFERRED_REASON_CHARS`), selective #1760/#1775 command/secretary adaptations preserving the `serial-identity` contract, and pre-existing `envelope v1`-only `WorkerClient` raising `TransportError` on `envelope_capability_required` worker error responses (exiting 2 in `enforce` mode on blockable events, or exiting 0 with a `systemMessage` in default `shadow` mode; wire validation, `WorkerClient` rejection, and `enforce`/`shadow` rendering pinned in `adapters/kimi-code/tests/test_transport.py`). |

M3 observed the CLI binary being replaced during a Desktop background-update
window while `kimi --version` continued to report 2.10.0. Version text alone is
therefore insufficient evidence. Desktop 1.7.0 and CLI 2.10.0 shared the observed
core version, but M3 did not create an isolated Desktop session. Desktop payload
parity is a separate dogfood receipt, not an inference from the embedded version.

The adapter's supported host pin is per surface: standalone CLI `2.10.0` and
Desktop pairs `(1.7.0, core 2.10.0)` and `(1.8.0, core 2.11.0)`
(`SUPPORTED_DESKTOP_CORES`). Desktop 1.8.0 embeds core `2.11.0` while the separate
installed CLI remains `2.10.0`; doctor verifies the plist version and the
`app.asar` embedded `serverVersion` for the pair rather than requiring Desktop's
embedded core to equal CLI. Empirical receipts for 1.8.0/core 2.11.0 are recorded
in the M26 section below and in `CHANGELOG.md` under `v0.12.3`.

Evidence classes used by the matrices are A (committed harness/host tests and
captured fixtures), B (real headless runtime with a scripted provider) and C
(recorded real application run requiring a durable artifact). M4's real CLI
sandbox dogfood proved install, doctor, SessionStart, PreToolUse, PostToolUse and
harmless Bash execution. M6's real shadow/enforce doctor runs reported zero
errors and its post-uninstall doctor failed as expected. Neither receipt proves
an uncaptured Desktop lifecycle or a complete PACT workflow.

## M17 unified integration closeout

The unified closeout is bound to `origin/main` `a0b9da1`. The verified
integration is `d48490d` on `feat/kimicloseout-verify-unified-adapter-end`,
with code parent `3fa7f9e`; later closeout documentation commits do not change
that integration identity. It restores the reviewed M12 production evaluator/conformance files
that the unified merge had omitted, retains current-main forge-readiness and
record-safety behavior, accepts a valid custom `PACT_HOME` exactly as resolved,
and re-pins the current tree at 1,331 collected tests with 105 skip sites and
zero xfail. The immutable P7/P8 released ledgers were not rewritten.

| Lane | Final receipt |
|---|---|
| Python 3.12.7, historical PACT 4.9.5 receipt, hermetic roots | Two full macOS runs: each 1,329 passed + 1 default skip + 1 failure (`test_a_post_auth_timeout_is_unreachable` timed out the immediate fake-`gh` auth probe at 0.2 seconds); focused rerun passed |
| Kimi stdlib host, historical PACT 4.9.4 receipt | 104/104 tests |
| DSH Node with Python 3.12 pinned, historical PACT 4.9.4 receipt | 283/283 tests, zero skips |
| Zero-PyYAML ABI/import/frame, historical PACT 4.9.4 receipt | 91/91 tests |
| Vendor pin | Current PACT v4.9.12 pin OK at `1e25abdf3539feffca098786836c11925591a6dc` (`check-vendor-pin: OK PACT v4.9.12 v4.9.12 1e25abdf3539`) |
| State contract, historical PACT 4.9.4 receipt | 34/34 checks, zero failed/not-run, at most four declared compat writes |
| Shadow and enforce install/doctor, historical PACT 4.9.4 receipt | Both errors=[]; 19 real MCP tools, real `pact_status`, warm health, CLI 2.10.0 and Desktop 1.7.0 |
| Live isolation, historical PACT 4.9.4 receipt | No closeout-owned workers or crash handlers remained; live Desktop was not forwarded and live config metadata was unchanged |
| Linux Docker, historical PACT 4.9.5 receipt | Full unprivileged Python 3.12.16: 1,329 passed + 1 default skip + 1 failure (`test_real_m4_exact_8mib_framed_drain_ack_and_resend` exceeded its board-worker deadline); focused Linux rerun passed in 16.48 seconds |
| Linux CI portability, historical PACT 4.9.4 receipt | Full unprivileged Python 3.12.16: 1,322 passed + 1 skip; host 104/104; targeted installer 25 + bridge 25, including all seven former ACP failures |

The portability correction compares canonical interpreter paths and binds every
captured ACP frame to its real temporary project directory, so symlinked Python
installations and CI hosts without earlier M3 capture directories execute the
same assertions. The six workflow ACP logs, their cross-session replay and the
plan artifact are committed under `docs/conformance/kimi-code-workflow-receipts/`
with credential fields and host-local paths removed, rebound SHA-256 values and
intact native Agent sequences, so clean CI needs no machine-local evidence.

The unified ACP review at
`/tmp/pact-m17-review/artifacts` used session
`session_fc711552-1de0-4aa5-ae4d-e2015ffcf642`: fresh serial architect,
backend-coder, test-engineer and security-engineer lanes, board
teachback/HANDOFF acceptance, test revision 2, all 342 changed paths in the cold
lane, and same-round native resume of cold `agent-5`. Its session has zero
PostToolUseFailure events. Earlier failed setup attempts share the appended
hook log; the final receipt is filtered by this session ID, not by the driver's
stale-log count. This is scripted-provider adapter choreography with real tool,
MCP and native-Agent transitions, not real-model semantic approval.

Two real Desktop 1.7.0 sandboxes, `/tmp/pact-m17-desktop10-close` and
`/tmp/pact-m17-desktop11`, ran separately with no forwarding to the live app.
Sessions `session_860feb94-894a-4dde-b2c6-7e264b7c0a91` and
`session_3cd7e852-de4e-49e6-9642-240586dda4a5` each completed one permitted
`coder` specialist and real MCP team/member/status calls with zero failure
hooks. Native archive/disposal emitted SessionEnd before normal process exit.
The host policy permitted one child per default main session, so the serial
receipt uses two independent sessions rather than claiming two children in one
main. The mock provider supplied deterministic diff checks, not model-backed
semantic review. Raw wire, hook and provider logs plus the assertion receipts
in `/tmp/pact-m17-closeout` preserve these boundaries.

## Install, doctor and uninstall

From a checkout with the vendored submodule initialized, use distinct fresh roots
while evaluating the adapter:

```sh
WORK=$(mktemp -d /tmp/pact-kimi.XXXXXX)
mkdir -p "$WORK/home" "$WORK/kimi" "$WORK/state"
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" PACT_HOME="$WORK/state" \
  PYTHONPATH=python/src python3.12 -m pact_harness install kimi-code \
  --mode shadow --main-agent pact-orchestrator
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" PACT_HOME="$WORK/state" \
  PYTHONPATH=python/src python3.12 -m pact_harness doctor --adapter kimi-code
```

The installer materializes real files at
`$KIMI_CODE_HOME/plugins/managed/pact-harness`; project-local plugins and project
hook files are not supported by the certified host. It verifies and pins an
absolute Python 3.12 interpreter, rewrites hook and MCP commands, aligns
`PACT_HOME` with `CLAUDE_CONFIG_DIR`, keeps `KIMI_CODE_HOME` distinct, scrubs
inherited session/workspace identity and secrets, and writes an ownership manifest
at `$PACT_HOME/pact-harness/kimi-code-install.json`.

The sibling matrices are committed and production-evaluated conformance evidence.
M12's integrated `28563f8` tree carries all seven production files and real CLI
doctor runs in both managed modes: 35 registrations/34 reachable, 14 gate rows,
48 catalog rows, 30 claim rows, 19 live MCP tools and warm worker health. Owned
production is 18 tests, host 104 and board 61, with cold shadow/enforce errors=[]
and zero leftover workers. Negative receipts cover deleted/truncated captures,
live MCP drift, missing gate evidence and corrupt claims. Required named captures
fail closed on identity/count mismatches, and doctor teardown validates managed
PID/socket ownership. M12's supported-adapter review is clean on `26bd337`. Production now restricts
matrices to DSH and Kimi Code, preserving mcp T0 null matrices and passing
auto-detection, paths and state-contract doctor. Its production suite passed 18
tests, and M9's rerun passed the other 141 owned tests before this closure.
Claim rungs remain CP1/CP3 as recorded; CP6 is not inferred from this visibility
alone.

Reinstall uses staged swaps and hash-selective preservation. A user-modified
asset remains modified and produces a warning; unexpected modification of an
otherwise untouched owned asset is an error. Repeated installs preserve the prior
mode and main-agent choice unless explicitly changed. Doctor validates ownership,
activation, configuration, interpreter, hook/MCP drift and state-root alignment;
with host probes enabled it also checks CLI/Desktop versions, warm-worker health
and real MCP initialize/tools/list.

Remove only adapter-owned state with:

```sh
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" PACT_HOME="$WORK/state" \
  PYTHONPATH=python/src python3.12 -m pact_harness uninstall kimi-code
```

Uninstall refuses foreign roots and symlink escapes, preserves user configuration,
other plugins, MCP entries and user-modified assets, rolls back attempted writes
on failure, and leaves durable PACT journals/memory/task state alone. Upstream
PACT has no automated uninstaller or ownership manifest, so this is an adapter
mitigation rather than cloned upstream behavior.

For a live install, always pass a dedicated `PACT_HOME` that is distinct from
`KIMI_CODE_HOME` and non-nested with it (for example
`PACT_HOME="$HOME/.pact-kimi-code"`). Without an explicit `PACT_HOME`, Kimi state
defaults to the `KIMI_CODE_HOME` sibling `.pact` directory (`~/.pact`), which on a
host with another PACT installation can already contain a non-symlinked memory
store. The adapter never migrates, adopts or deletes that pre-existing store;
using a dedicated `PACT_HOME` keeps its state and `ownership` manifest separate.

## Desktop 1.8.0 / core 2.11.0 verification and v0.12.3 release runbook

### Supported Desktop and CLI combinations

| Surface | Supported version(s) | How doctor verifies |
|---|---|---|
| Standalone CLI | `2.10.0` | Runs `kimi --version` and `kimi doctor config` in scrubbed env with explicit `KIMI_CODE_HOME` and `PACT_HOME`. |
| Desktop 1.7.0 | app `1.7.0` + embedded core `2.10.0` | Reads `CFBundleShortVersionString` from `Info.plist` and extracts the unique `serverVersion` literal from `app.asar`. |
| Desktop 1.8.0 | app `1.8.0` + embedded core `2.11.0` | Same dual plist + `app.asar` check; core `2.11.0` is verified independently of CLI `2.10.0`. |

Unknown Desktop versions, a core version that does not match its supported pair,
a missing/unreadable `app.asar` when Desktop is installed, or zero/multiple
distinct `serverVersion` literals all produce `supported: false` and a specific
`error`. Only a missing Desktop `Info.plist` (non-macOS or Desktop absent) stays
an unprobed `note`.

### Empirical receipts (2026-12-25, macOS, Python 3.12.7, PACT pin `c56c722b`)

Artifact identities inspected without writes: Desktop `1.8.0` (`CFBundleVersion`
`1.8.0`, Electron `45.1.0`), `Info.plist` SHA-256
`1bd17b8b8e2a99cbd3db1498c045e91b36614ee7c49006a4e160a47407abd983`, `app.asar`
SHA-256 `f4ad39e5aa69758d84eb08e3813ffa6f72dffb2e01ee58494ae1d652a4a63cd9` (single
`serverVersion` literal `2.11.0`), Desktop executable SHA-256
`cc22f6d6bc7331a0ba21c05d8711ad167cd858614c58b6cdf977be52fb59934a`. Standalone CLI
`~/.kimi-code/bin/kimi` reported `2.10.0` with SHA-256
`79689722e5d41b23d05fec4b566133e83f3a5a33a768a6c26ef0ee0459304391`.

| Check | Receipt |
|---|---|
| Isolated Desktop launch | `/tmp/m26-d18` roots for `HOME`, `KIMI_CODE_HOME`, dedicated `PACT_HOME`, `TMPDIR` and Electron `--user-data-dir`; `KIMI_DESKTOP_E2E=quiet`; separate single-instance lock; mock local OpenAI SSE provider `mock`. Main PID `86231` bound `127.0.0.1:50510`; `/api/v1/meta` reported `server_version` `2.11.0`, `product` `kimi-code-desktop`, KAP `1.0.0`. Live Desktop PID `59004` was never contacted. |
| Plugin, skills, MCP | 36 `pact-harness:*` skills present in session skill listing; explicit `mcp.json` registered `pact` server; warm worker health `ok` and 19 MCP tools via `_mcp_probe`. |
| KAP session and agent lifecycle | Session `session_c9099d1c-01b4-42ab-bda6-1aeabe1a404b`: 5/5 main tool calls `completed` — `Skill` `pact-harness:pact-coding-standards`, `Skill` `pact-harness:pact-agent-teams`, `mcp__pact__pact_status`, `Bash` echo, `Agent` spawning plugin agent `pact-backend-coder` (`actual_subagent_type: pact-backend-coder`, child reply `M26_SUBAGENT_DONE`, main reply `M26_DESKTOP_DONE`). `:archive` returned `archived: true` and emitted `SessionEnd`. |
| Native hooks in that session | `SessionStart` 1, `UserPromptSubmit` 1, `PreToolUse` 7, `PostToolUse` 7, `TurnStarted` 2, `SubagentStart` 1, `SubagentStop` 1, `Stop` 1, `SessionEnd` 1; `PostToolUseFailure` 0. Prior script run `session_503512d7-b8d8-46fa-a019-b7a75a33394b` produced 5 `PostToolUseFailure` events from script-chosen unnamespaced skill names and a child-attempted nested `Agent` outside allowed child subagent types (`coder`, `explore`, `plan`) — negative control that failure hooks fire on 1.8.0. |
| ACP lifecycle (CLI `kimi acp` 2.10.0) | Separate isolated `/tmp/m26-acp` sandbox; session `session_2ab918b3-5ce4-4a20-9f97-8acebd231203` completed `initialize` → `session/new` → `session/prompt` (`end_turn`, `M26_ACP_DONE`) → `session/close` with process exit 0. Hooks: `SessionStart`, `UserPromptSubmit`, `PreToolUse` 3, `PostToolUse` 3, `TurnStarted` 1, `Stop` 1, `SessionEnd` 1; `PostToolUseFailure` 0. Core 2.11.0's embedded Desktop server bundle has no ACP stdio endpoint (`session/prompt` absent); Desktop session lifecycle runs over KAP, and ACP lifecycle runs on `kimi acp` plus the adapter's ACP bridge tests. |
| Doctor before and after patch | Before patch, doctor reported `unsupported Desktop '1.8.0'; expected 1.7.0` (plus `Kimi CLI 2.10.0 was not found; set KIMI_CLI` on minimal PATH). After patch with `probe_host=True` and `KIMI_CLI=/Users/mj/.kimi-code/bin/kimi`: `errors=[]`, `warnings=[]`, `desktop` `{version: 1.8.0, core_version: 2.11.0, supported_core: 2.11.0, supported: true}`, CLI `2.10.0` `config_ok: true`, warm `ok: true`, 19 MCP tools and `pact_status` call ok. |
| Teardown and live isolation | Both sandboxes uninstalled cleanly (`removed=262`, `activation_removed=True`, post-uninstall doctor `installed=False` with expected `not installed` error). Sandbox Desktop exited on SIGTERM; detached sandbox warm workers, mock provider and sandbox crashpad handler were terminated and verified absent. Live `~/.kimi-code/config.toml`, `mcp.json`, `plugins/installed.json` SHA-256 values were unchanged before and after: `95e047a6d11aaeba19cb3777e645f2df5b73cc0139919e088502f7a95dd4ae28`, `5bba0218482ddea5b868a98a3a322f3094da785dbcec5e10324020048588efaa`, `f2e098d5985be9106eaf5981eeb84199ed806526be49a6fd50541bffb0d1ab37`. |

Scripted-provider boundary: these receipts prove plugin loading, native hook
invocation and PACT warm evaluation, MCP round-trips, skill execution, specialist
agent spawn and session lifecycle choreography. They do not claim model-backed
semantic review quality.

### Live install after release with a dedicated PACT_HOME

After `0.12.3` is published and verified on PyPI, install into an isolated virtual
environment and point it at a fresh dedicated `PACT_HOME` rather than the default
`~/.pact` sibling (which on this host holds an existing non-symlinked memory
store). These commands are for the user-approved live step and were not run by
the release preparation worker:

```sh
PY312=/path/to/python3.12
VENV="$HOME/.kimi-code-pact-venv"
"$PY312" -m venv "$VENV"
"$VENV/bin/python" -m pip install --no-cache-dir "pact-harness==0.12.3"

export KIMI_CODE_HOME="$HOME/.kimi-code"
export PACT_HOME="$HOME/.pact-kimi-code"
export CLAUDE_CONFIG_DIR="$PACT_HOME"
export KIMI_CLI="$HOME/.kimi-code/bin/kimi"
export PATH="$VENV/bin:$PATH"

"$VENV/bin/pact" install kimi-code --mode shadow
"$VENV/bin/pact" doctor --adapter kimi-code
```

Expect `errors=[]` when the live `Info.plist` is `1.8.0` with embedded core
`2.11.0` and the CLI is `2.10.0`. Keep `--main-agent pact-orchestrator` optional as
before. Uninstall with the same `KIMI_CODE_HOME` and `PACT_HOME` environment using
`"$VENV/bin/pact" uninstall kimi-code`. Never point `PACT_HOME` at the pre-existing
`~/.pact` store to try to merge or reuse it.

### Exact v0.12.3 release and verification steps (post-review, not executed here)

M26 performs no push, merge, tag or publish. Releases in this repository are
automatic on merge to protected `main`: a manual tag push triggers nothing.
Repository variables `PYPI_PUBLISH` and `NPM_PUBLISH` were read-only observed as
`true` on 2026-12-25 (re-check them before relying on registry publication).

1. Push the branch and open the pull request (after M25's merge serialization
   dependency is resolved; if another release lands first and `0.12.3` is no
   longer ahead of every remote `v*` tag, bump forward to a fresh patch version):

   ```sh
   git push -u origin feat/kimidesktop182-patch-desktop-1-8-support
   gh pr create --repo michael-wojcik/pact-harness --base main \
     --title "release: v0.12.3 (Kimi Code Desktop 1.8.0 / core 2.11.0 support)" \
     --body "Bumps manifests to 0.12.3 and adds ## v0.12.3 notes; merging triggers release.yml."
   ```

2. Wait for the required PR check `contract-and-pin` (its early `release_lane.py
   check-pr` guard checks all three manifests agree on `0.12.3`, that `0.12.3` is
   strictly ahead of every remote stable tag, and that `CHANGELOG.md` has nonempty
   `## v0.12.3` notes). Obtain independent release review and human approval, then
   merge the PR to `main`. Record the merge commit SHA:

   ```sh
   gh pr checks <PR_NUMBER> --repo michael-wojcik/pact-harness --watch
   gh pr merge <PR_NUMBER> --repo michael-wojcik/pact-harness --merge
   git fetch origin main
   MERGE_SHA=$(git rev-parse origin/main)
   gh variable get PYPI_PUBLISH --repo michael-wojcik/pact-harness
   gh variable get NPM_PUBLISH --repo michael-wojcik/pact-harness
   ```

3. Watch the trusted `release` workflow run triggered by that push to `main` (not a
   tag push, not `workflow_dispatch` on a branch). Confirm `verify-and-publish`
   and the enabled `publish-pypi` / `publish-npm` jobs succeed:

   ```sh
   gh run list --repo michael-wojcik/pact-harness --workflow release.yml \
     --branch main --event push --limit 5
   gh run watch <RUN_ID> --repo michael-wojcik/pact-harness --exit-status
   gh run view <RUN_ID> --repo michael-wojcik/pact-harness --json conclusion,headSha,jobs \
     --jq '{conclusion,headSha,jobs:[.jobs[]|{name,conclusion}]}'
   ```

   `headSha` must equal `$MERGE_SHA`. If a job fails after tag creation, do not
   delete or move the tag and do not push a replacement tag: rerun failed jobs of
   that same `main` run (`gh run rerun <RUN_ID> --failed --repo michael-wojcik/pact-harness`).
   If it failed before creating the tag and a newer stable version has already
   merged, ship a forward fix version.

4. Verify tag identity and GitHub release assets against `$MERGE_SHA`:

   ```sh
   git ls-remote --tags origin refs/tags/v0.12.3 refs/tags/v0.12.3^{}
   # Peeled tag commit (second line) must equal $MERGE_SHA.
   gh release view v0.12.3 --repo michael-wojcik/pact-harness \
     --json tagName,isDraft,isPrerelease,assets,url \
     --jq '{tag: .tagName, draft: .isDraft, prerelease: .isPrerelease, assets: [.assets[].name], url}'
   # Assets must include pact_harness-0.12.3-py3-none-any.whl and pact_harness-0.12.3.tar.gz.
   ```

5. Verify PyPI and npm contents and exact digests/integrity with the release
   lane's own preflight commands (`--require-present` retries bounded transients
   and fails on missing, partial, extra, malformed or digest-mismatched data):

   ```sh
   PY312=python3.12
   WORK=$(mktemp -d /tmp/pact-v0123-verify.XXXXXX)
   mkdir -p "$WORK/dist" "$WORK/pkg"
   gh release download v0.12.3 --repo michael-wojcik/pact-harness \
     --pattern 'pact_harness-0.12.3-py3-none-any.whl' \
     --pattern 'pact_harness-0.12.3.tar.gz' \
     --dir "$WORK/dist"
   git fetch origin tag v0.12.3 --no-tags
   git archive v0.12.3^{} adapters/dsh | tar -x -C "$WORK/pkg"
   "$PY312" tools/release_lane.py notes --root . --version 0.12.3 --out "$WORK/release-notes.md"
   "$PY312" tools/release_lane.py preflight-pypi --version 0.12.3 --dist "$WORK/dist" --require-present
   "$PY312" tools/release_lane.py preflight-npm --version 0.12.3 --package-dir "$WORK/pkg/adapters/dsh" --require-present
   ```

6. Optional clean-install smoke check from registries (only after step 5 passes;
   PyPI must match the built wheel SHA-256 and npm must match the packed tarball
   integrity already verified above):

   ```sh
   "$PY312" -m venv "$WORK/venv"
   "$WORK/venv/bin/python" -m pip install --no-cache-dir pact-harness==0.12.3
   "$WORK/venv/bin/python" -c "import pact_harness; assert pact_harness.__version__ == '0.12.3'"
   rm -rf "$WORK"
   ```

   Note npm abbreviated metadata can lag full metadata briefly for a fresh
   package version (documented operational note in `docs/progress.md`).

## Runtime architecture and operating contract

Each managed hook performs these steps:

1. Read one bounded UTF-8 native JSON object and reject malformed, oversized or
   duplicate-key input.
2. Resolve role from explicit main-agent configuration and the single-active-
   specialist binding; scrub inherited `KIMI_CODE_SESSION_ID` and
   `KIMI_CODE_WORKSPACE_ID`.
3. Normalize once to `pact.event.v1`, retaining the complete native payload in
   `raw` and normalized call identity separately from raw identity.
4. Send one strict, bounded request over a private Unix socket to the warm PACT
   worker. Never retry after dispatch.
5. The independent Python adapter validates EventV1, synthesizes vendored-hook
   stdin/environment, runs the unmodified PACT registrations and returns the
   closed directive union. `agent.spawn.pre` is veto-capable, so a fatal dispatch
   hook failure becomes an explicit denial rather than a notification.
6. Render native `additionalContext`, explicit deny/exit 2, full `updatedInput`,
   full `updatedToolOutput`, Stop blocking or bounded `systemMessage` notices.

The host process runs on macOS/Linux with Python 3.12+ and `-P -S`; host-side
code uses only the standard library and the warm transport requires POSIX fork.
Measured M3 cold medians were 15.590 ms for isolated Python 3.12 versus
27.342 ms for external Node 26, with no warm advantage for Node. Existing PACT
warm transport, not shim language, dominates the warm path.

### Required main-agent selection

Launch the main session explicitly with the `pact-orchestrator` agent and install
with `--main-agent pact-orchestrator`:

```sh
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" PACT_HOME="$WORK/state" \
  kimi --agent pact-orchestrator
```

Use the interactive/Desktop or ACP lifecycle rather than `kimi -p` for PACT work.
Kimi 2.10.0 reports `profile:"agent"` even for that launch.
`PACT_KIMI_MAIN_AGENT=pact-orchestrator` is the deliberate
adapter declaration that maps the main actor to the lead role. With no declaration,
or with another/plain main, the actor remains unknown. `KIMI_CODE_HOME` and the
generic profile value never promote an actor to lead.

### Required specialist serialization

Run exactly one PACT specialist at a time and wait for its parent `Agent` result
before dispatching another. Do not use `AgentSwarm`, nested delegation, overlapping
background specialists or parallel same-profile specialists for PACT work.

Parallel explore captures share one `session_id`; early start/stop and child tool
frames lack stable agent IDs and even `tool_call_id`. The late parent result's
`agent-0`/`agent-1` identity cannot retroactively authorize an earlier tool call.
The binder accepts one pending/active Agent call, matches type and prompt digest,
and refuses overlap, nesting, duplicate IDs, unmatched starts/stops and ambiguous
ownership. Unknown frames never inherit lead or specialist privileges.

### Shadow and enforce operation

`shadow` computes and journals decisions but emits refusals and native rewrites as
notices. `enforce` applies explicit deny/exit 2 and supported native rewrites.
The managed host setting is global: it can render any computed vendored denial,
including a gate whose matrix row is shadow. Matrix `mode` is the certification
baseline, not a per-gate runtime selector, and the current Kimi configuration has
no per-gate mode table. Setting host-wide enforce does not make an unproven row
proven. Start in shadow and review every applicable gate before enabling global
enforce; use native manual approval for operations outside the certified rows.

Malformed native input, worker/parser/transport failures and identity refusals
become explicit denials on blockable events in enforce mode. Observation-only
events retain visible notices; a SubagentStop refusal is stored and consumed at
the next PreToolUse, UserPromptSubmit or Stop. A repeated Stop with
`stop_hook_active=true` downgrades the block to a notice to prevent a loop.

Kimi exit 1 and hook timeout allowed the tool in the live probes. Explicit denies
work only while the shim is running and answers before its deadline. Keep Kimi
permission approval in manual mode for high-assurance use; `--auto` cannot be
combined with print mode and disables AskUserQuestion in the observed auto-mode
probe.

## Gate evidence matrix

<!-- gate-matrix:begin -->
| gate | kind | event | matcher | control | mode | parity | witness / blockedBy |
|---|---|---|---|---|---|---|---|
| `merge_guard_pre` | hook | PreToolUse | `Bash` | deny | enforce | proven | python/tests/test_gate_matrix.py (direct Claude/Kimi real vendored force-push verdict parity plus native deny/exit 2); adapters/kimi-code/tests/test_bridge.py (enforced worker/malformed-response/timeout failures explicitly deny before host deadline) |
| `git_commit_check` | hook | PreToolUse | `Bash` | deny | enforce | proven | python/tests/test_gate_matrix.py (direct Claude/Kimi real vendored staged-secret verdict parity plus native deny/exit 2); adapters/kimi-code/tests/test_bridge.py (enforced worker/malformed-response/timeout failures explicitly deny before host deadline) |
| `bootstrap_gate` | hook | PreToolUse | — | deny | shadow | absent | adapters/kimi-code/tests/test_render.py (generic deny/shadow rendering only; no bootstrap marker verdict witness); blocked: P2/P3: no direct Claude/Kimi bootstrap verdict witness; M10/M4: canonical team and secretary completion are prerequisites; false-positive risk; promote last |
| `wait_filler_gate` | hook | PreToolUse | `Bash` | deny | shadow | absent | adapters/kimi-code/tests/test_render.py (generic deny/shadow rendering only); blocked: P3: no direct Claude/Kimi filler verdict witness; M10: intentional-wait state must be available through the executable board |
| `dispatch_gate` | hook | PreToolUse | `Agent` | deny | shadow | blocked | adapters/kimi-code/tests/test_identity.py (single-active binding and ambiguous-role refusal, not vendored dispatch verdict parity); blocked: M10: real team/A-B task surface is required; P3: no direct Claude/Kimi dispatch verdict witness; PACT_KIMI_MAIN_AGENT and serial specialists are mandatory |
| `worktree_guard` | hook | PreToolUse | `Edit\|Write` | deny | shadow | blocked | adapters/kimi-code/tests/test_bridge.py (adapter state-root containment, not upstream sibling-prefix parity); blocked: upstream sibling-prefix and resolution-failure holes are disarmed claims; PACT_WORKTREE_PATH delivery and direct verdict witness absent; Bash/out-of-tree mutation is outside this gate |
| `pin_staleness_gate` | hook | PreToolUse | `Edit\|Write` | deny | shadow | blocked | docs/conformance/kimi-code-parity-matrix.json (explicit inert-upstream disposition); blocked: upstream writer ordering makes the gate inert; no positive stale-pin denial may be claimed until an upstream fix and witness |
| `pin_caps_gate` | hook | PreToolUse | `Edit\|Write` | deny | shadow | absent | adapters/kimi-code/tests/test_render.py (generic deny/shadow rendering only); blocked: P3: no direct Claude/Kimi cap and failure-injection witness; archive-before-delete is command/telemetry rather than this gate |
| `task_claim_gate` | hook | PreToolUse | `Edit\|Write\|Bash` | none | shadow | absent | python/tests/test_kimi_code_adapter.py (frame synthesis only); blocked: control none is not promotable; M10 owns deterministic claim semantics |
| `handoff_ordering_gate` | hook | PreToolUse | `TaskUpdate` | deny | shadow | blocked | docs/conformance/kimi-code-parity-matrix.json (MCP replacement disposition); blocked: MCP board tool names are not spoofed as canonical TaskUpdate; M10 transaction owns ordering/schema/acceptance predicates; P3 direct verdict parity is not applicable until an executable bridge witness exists |
| `stop_background_gate` | hook | Stop | — | block | shadow | absent | adapters/kimi-code/tests/test_render.py (native Stop block and repeat suppression only); blocked: native Stop does not supply vendored background_tasks/session_crons; ordinary print mode can omit Stop; P2/P3 direct verdict parity absent |
| `validate_handoff` | hook | SubagentStop | — | block | shadow | blocked | adapters/kimi-code/tests/test_render.py (observation-only refusal persisted for next blockable event); blocked: P4: no immediate SubagentStop block channel; deferred enforcement is the declared replacement; P3: no direct Claude/Kimi HANDOFF verdict witness; M10 owns metadata completion predicates |
| `acceptance_stall_launcher` | hook | PreToolUse | `^(Agent\|Bash\|CronCreate\|CronDelete\|Edit\|EnterWorktree\|ExitWorktree\|KillShell\|MultiEdit\|NotebookEdit\|Poll\|PushNotification\|REPL\|RemoteTrigger\|SendMessage\|Task\|TaskCreate\|TaskStop\|TaskUpdate\|Workflow\|Write)$` | deny | shadow | blocked | adapters/kimi-code/tests/test_events.py (only native Agent/Bash/Edit/Write-style frames; no universal matcher or verdict claim); blocked: native scheduler/notification/task channels do not masquerade as Claude canonical tools; M10 acceptance/wake semantics are prerequisite; P2/P3 direct verdict parity absent |
| `native_dispatch` | policy | agent.spawn.pre / tool.pre | `dispatch channels` | deny | enforce | proven | adapters/kimi-code/tests/test_identity.py (AgentSwarm, background, overlap, nesting, duplicate and unmatched identity refusal); adapters/kimi-code/tests/test_render.py (local identity issue becomes native deny/exit 2) |
<!-- gate-matrix:end -->

## Lifecycle, directives and plugin limits

| Surface | Verified behavior | Operational disposition |
|---|---|---|
| ACP/Desktop lifecycle | ACP session/prompt plus session/close supplied Stop and SessionEnd; manual PreCompact/PostCompact were captured | Use ACP or Desktop for full-lifecycle PACT work; repeat the isolated Desktop payload dogfood before certifying an update. |
| Ordinary `kimi -p` | Successful print runs omitted main Stop and SessionEnd; `--auto` cannot combine with `-p` | Do not claim cleanup or turn-blocking parity from print mode. Use an ACP wrapper or accept a bounded, explicitly incomplete lifecycle. |
| PreToolUse | Exit-2/stderr and JSON deny both prevented Bash; full `updatedInput` replaced the input | Enforced adapter/worker failures return explicit deny before timeout. |
| PostToolUse / failure | Observation works; `updatedToolOutput` replaced the model/UI result; failure carries an error object | Do not invent `tool_response` or a numeric shell `exit_code`; shell exit 7 appeared in message text. |
| Stop | ACP exit 2 caused a `stop_hook` continuation; the next Stop had `stop_hook_active=true` and ignored a repeated block | Translate vendored `decision:block` to native deny/exit 2 and suppress the repeated block visibly. |
| SubagentStop | Native observation, no immediate vendored-style block | Journal and defer refusal to the next blockable event. |
| Context injection | SessionStart and UserPromptSubmit `additionalContext` reached the provider | Other event kinds use notices/state; compact custom instructions are unsupported. |
| Async | Manifest has no per-hook async key; matching hooks may run in parallel | Execute the four upstream async registrations as bounded synchronous observers; never claim detached async delivery or async stdout. |
| Plugin commands | Manifest commands are user-wide; ACP advertised a plugin skill but omitted the plugin command; headless slash text reached the provider unchanged | Use `Skill(skill="pact-harness:<name>")` as the command-shaped fallback. Interactive TUI expansion requires a fresh receipt after updates. |
| Plugin executable tools | Manifest `tools`/`apps`/`inject`/`configFile` did not provide executable tools | Use MCP for executable behavior. |
| Project scope | Managed plugin assets/hooks are user-wide; project plugins/hooks unsupported | Install per user. Project agents, skills, permissions and trust-gated MCP retain their separate host rules. |
| Questions | AskUserQuestion worked only where the host interaction mode permits it; auto mode returned failure | Use ACP elicitation or manual mode; PACT asks defer to native permission decisions rather than claiming a second ask channel. |

## MCP coordination and executable workflows

The PACT board is a harness-owned MCP surface keyed by canonical project, session,
team and role. Kimi native background tasks and Tower missions/worktrees/inboxes
are different products and are never relabelled as PACT teams or tasks. Tower
comms may be used only when Tower is explicitly active.

Full board-dependent workflows require real MCP tools for teams, members, tasks,
dependencies, metadata, ownership, teachback, HANDOFF, revisions, completion/
dispute and message wake/drain: `pact_team_create`, `pact_team_get`,
`pact_member_add`, `pact_member_remove`, `pact_task_create`, `pact_task_update`,
`pact_task_list`, `pact_task_get`, `pact_message_send`, `pact_message_list`, and
`pact_message_ack`. Team creation and member addition return one-time actor
bindings; all other calls require canonical project/session/team/actor context.
The executable contract must preserve A-before-B
wiring, two-sided blocks, whole nested-object metadata replacement, pull-only
blockedBy behavior, lead-only acceptance/rejection, secretary/signal carve-outs,
revision counting, raw evidence and task-ID reuse protections. Teachback requires
understanding, most_likely_wrong, least_confident_item, first_action and
variety_acknowledgment; reasoning reconstruction is required at variety 11+.
HANDOFF carries produced, decisions, reasoning_chain, uncertainty, integration
and open_questions. Rejections increment revisions and three or more cycles
META-BLOCK. Intentional waits carry reason, expected_resolver, since and
covers_since, with 30-minute stale reconciliation. M4 surfaces board
messages through `drain_session(state_root, project_dir, session_id, profile,
member_name=<bound member>, limit=100)`, injects each complete message verbatim
as native additionalContext, and calls `acknowledge_session` with that same member
identity only after successful context emission. Omitting member_name is safe only
when exactly one binding matches; duplicates are an error. A drain or
render failure leaves messages unacknowledged for retry and denies a blockable
prompt in enforce mode. This does not invent TeammateIdle.

**Final dependency status:** independent reviews are clean for M4 `df6d2ca`,
M10 `909dda0`, M14 `cead5b30`, M15 `c00e564`, and M16 `e911322`. The
M10 KIMIBOARD final receipt is 61 focused board/MCP tests, 80 M4 host tests
with 51 subtests, 26 M8 state tests, and 1187 full-suite passes with one skip;
its only full-suite
failure is the base-owned P8 ledger drift. The integrated M14/M15/M16 receipt is
102 host/asset tests, 72 board/legacy-projection/MCP tests, 132 warm/worker/
contract/codec/decode tests, and 145 adapter/ABI/contract/codec/doctor tests.
M16 also passed 85 adapter tests with 145 subtests. M15's own clean review adds
61 focused projection tests, 95 host tests, 39 state/conformance tests, and
9/9 plus 34/34 state-lane checks. These final receipts supersede the earlier
interim counts and close the former corrected-tip review requirements.

**Board and lifecycle receipts:** M4's real isolated dogfood listed 19 tools,
created a team/member/task/message, delivered the complete message in
SessionStart additionalContext, then observed an empty inbox after
acknowledgement. A separate enforce run showed an observation socket failure
exit 0 followed by a restored PreToolUse exit 2 with `PACT deferred refusal`.
M10 independently proved exact 8 MiB newline framing, 34 real drain/context/ack
cycles, overflow rejection with byte-identical state, and resend recovery. The
final integrated ACP lifecycle completed four accepted specialist HANDOFFs,
test-engineer revision 2, cold same-ID resume, Stop and SessionEnd with process
0 and zero PostToolUseFailure events. These are scripted-provider real-host
receipts, not a real-model or isolated-Desktop full-workflow claim. Mocked doctor
tool names were not used as evidence.

**Six workflow ACP receipts:** fresh enforce-from-start sessions now exercise the
actual M14 wrappers for rePACT, imPACT, plan-mode, pause/resume, refresh/compact,
and wrap-up/cleanup. rePACT completes four serial nested specialist lanes;
imPACT resolves a canonical signal blocker through an architect retry; plan-mode
completes two consultations, writes a nonempty plan, and drains consolidation.
Pause performs a real ACP `session/resume` followed by fresh serial native Agents.
Probe `session_02d9b895-c625-47ee-b3b8-80c630b9b508` at `docs/conformance/kimi-code-workflow-receipts/cross-session-replay/artifacts/acp-workflow.jsonl`
found that same-ID Agent resume after ACP close/session-resume replayed the prior
child result without executing the new prompt; fresh dispatch after member
reactivation is the operational cross-session route, while M16 retains
same-ID resume evidence within a live ACP session. Refresh captures native
PreCompact/PostCompact before bootstrap and fresh serial Agents.
Wrap-up drains before removing a disposable `.worktrees/m9-cleanup` worktree and
safely deleting its merged local branch. Every accepted receipt has real MCP
transitions, ACP close, zero PostToolUseFailure events, and no surviving worker.
`docs/conformance/kimi-code-workflow-receipts.json` binds the session IDs, raw
artifact roots, action counts, state outcomes, and log hashes. These remain
scripted-provider adapter receipts, not real-model semantic approval.

The MCP server also exposes event/gate evaluation, journal, memory and status
surfaces. External n8n-mcp and browser/Playwright automation are not bundled;
their skills remain guidance-only until separately installed and probed. The
upstream Telegram server surface (`telegram_notify`, `telegram_ask`,
`telegram_check_replies`, `telegram_status`) is likewise unbundled; only
`telegram_status` is fully functional without configuration. Project
MCP with the same server name overrode user MCP in the live probe and was trust-
gated, so doctor must identify the effective server rather than assuming the user
entry won.

**Activation boundary and receipt:** explicit `$KIMI_CODE_HOME/mcp.json` is the
permanent MCP activation path on the current 2.10.0 evidence. Manifest-only
sessions settled zero PACT tools and `mcp__pact__pact_status` returned
tool-not-found; explicit config settled all 19 and returned real T2 status JSON.
Earlier M3 plugin MCP evidence was confounded by an unconditional user config
write. M6 commits `532bac6` and `28cde52` provide selective/sticky updates,
atomic rollback/uninstall, actual-config doctor probes and bounded slow-host
health checks, with 123 integrated tests and a clean activation review. Cold
shadow/enforce doctors passed with real `pact_status`; uninstall removed the
plugin and managed config entry and doctor failed. Desktop 1.7.0 was checked by
version/layout, without forwarding a live Desktop session.

## Upstream inventory and event mapping

The vendored registry is authoritative. The adapter's single Kimi manifest hook
per native event fans out to matching vendored registrations in original order;
it does not spoof unsupported host event names.

| Claude event (registrations) | Kimi route | Behavior and mitigation |
|---|---|---|
| UserPromptSubmit (4) | Native UserPromptSubmit | Prompt content parts are flattened for the vendored frame and retained raw; bootstrap/missed-wake/pin observers run in registry order; async pin becomes synchronous. |
| SessionStart (2) | Native SessionStart | Startup source and additionalContext verified; session init and missed-wake scan run with normalized identity. |
| PreCompact (1) | Native PreCompact | Observation only; token/trigger retained. Compact instructions become an explicit unsupported notice, with journal/task recovery as the operative path. |
| PostCompact (1) | Native PostCompact | Observation only; estimated token count retained and missing summary stays missing. |
| PreToolUse (11) | Native PreToolUse; Agent becomes agent.spawn.pre | Exact canonical matcher names and full input object are preserved; all refusing gates remain subject to their own parity row. |
| SubagentStop (1) | Native SubagentStop | HANDOFF observation and durable deferred refusal; no immediate block claim. |
| Stop (1) | Native Stop on ACP/Desktop | Native deny/exit 2 and repeat suppression; print-mode omission is declared. |
| SubagentStart (2) | Native SubagentStart | Single-active-specialist binding precedes roster/peer behavior; ambiguous identity refuses instead of guessing. |
| SessionEnd (1) | Native SessionEnd on ACP close | Synchronous bounded cleanup; ordinary print mode may omit it. |
| TaskCompleted (1) | Validated TurnStarted background-task XML | Advisory background completion only; category/type/source/id must agree. It is not a PACT board transition or Notification-hook event. |
| TeammateIdle (1) | No native or clean general-session event | Reconcile through SubagentStop/Stop and MCP wake/drain; `teammate_idle` itself remains disabled rather than spoofed. |
| PostToolUse (7) | Native PostToolUse | Output stays optional and raw; async file/pin observers become synchronous; post refusal is advisory. |
| PostToolUseFailure (2) | Native PostToolUseFailure | Native error object preserved; no result or numeric shell exit is fabricated. |

The detailed parity JSON lists all 35 registrations individually and all 29
modules: 28 run or have an explicit deferred/observation route; `teammate_idle`
is disabled with an MCP reconciliation replacement. Four unregistered upstream
modules are also accounted for: `acceptance_stall_gate` is invoked by its
launcher, `pact_wait` is a lead-launched watcher CLI, and `pin_caps`/`staleness`
are helpers, so none changes the 29-registration-module count.

## Assets and workflows

The managed plugin contains real copies, not escaping symlinks: 13 agents, 14
commands, 21 skills and 22 protocols. The parity matrix names every file. M14's
`cead5b30` source review scanned 129 Markdown files; the unified M14/M15/M16
integration contains 134 reviewed Markdown files. Those are distinct source and
integrated provenance counts, with 84 core behavioral files in both views.

- Agents: orchestrator, preparer, architect, backend coder, frontend coder,
  database engineer, DevOps engineer, n8n specialist, test engineer, security
  engineer, QA engineer, auditor and secretary. All specialist dispatch is serial;
  frontmatter skill bindings load at spawn, while bodies still require explicit
  Skill invocation. Main-agent lead identity requires the explicit configuration
  above.
- Commands: bootstrap, orchestrate, comPACT, rePACT, imPACT, peer-review,
  plan-mode, wrap-up, pause, refresh, next, pin-memory, telegram-setup and
  prune-memory. Every command has the explicit Skill fallback; Telegram setup is
  documentation-only until its unbundled dependencies/configuration are supplied.
- Skills: the 14 PACT skills and seven n8n skills are packaged. Worktree setup and
  cleanup remain user-invocable; their destructive steps retain user approval.
  n8n and QA execution depends on external MCP/browser prerequisites.
- Protocols: all 22 are packaged as readable coordination/policy documents.
  Protocol presence is not executable proof; the linked workflow and gate rows
  determine what is certified.

Workflow routing and state transitions retain upstream rules: variety 4–6 selects
comPACT, 7–10 orchestrate, 11–14 plan-mode then orchestrate, and 15–16 a research
spike. Novelty/uncertainty ≥3 locks PREPARE, scope/risk ≥3 locks ARCHITECT, total
≥10 locks both, CODE never skips, and TEST requires all four skip criteria.
Any workflow that needs teams/tasks/messages is gated on the MCP board closure
receipt. Pause looks back three sessions with 14-day claim expiry; refresh
downgrades claims stale beyond 48 hours. Cold review remains fresh, diff-only,
taskless and read-only; at least three warm reviewers are fresh per first round;
irreversible merge/delete operations retain explicit user approval. Where
concurrent coders are prescribed, execute them sequentially on Kimi and record
that scheduling mitigation without weakening independence or review freshness.

## State, durability and dependencies

`PACT_HOME` and `CLAUDE_CONFIG_DIR` identify the PACT state root;
`KIMI_CODE_HOME` is separate host configuration. Do not assume one environment
variable relocates every upstream store: memory DB/backlog/Telegram historically
follow HOME, teams/tasks/session/tracking follow the config root, and
`PACT_TEST_MEMORY_DIR` can split the DB again. The state contract and lane own
canonicalization and the four permitted compat writes; team/task symlinks and
escaping memory links are refused. The vendored `pact-filler-state` store is an
explicit PACT_HOME-owned state-contract row with no fifth compatibility write;
it is not allowed to leak into an inherited HOME.

Journals use append/flock semantics and private permissions, with OS-buffer
durability only—no fsync, cross-host atomicity or exactly-once delivery claim.
Unknown event types bypass per-type upstream validation, so adapter-emitted types
must be registered and malformed lines must not be treated as clean absence.
SessionEnd reaps normal/filler state after 30 days, paused/refreshed state after
180 days and watcher locks after 1 day, while preserving current and unharvested
HANDOFF evidence and never deleting platform `session-*` teams.
Pause/refresh recovery and harvest consume durable journal/task evidence; a lost
print-mode SessionEnd is reconciled only where a later real lifecycle/board event
supports it.

Memory semantic search may lazily install `pysqlite3`, `sqlite-vec` and
`model2vec` and download `minishlab/potion-base-8M`; Telegram may install
`mcp>=1.25,<2` and `httpx>=0.27` into user site-packages. These are network- and interpreter-mutating
operations with version ranges rather than a hermetic adapter dependency lock.
Preinstall/approve them explicitly or use keyword memory and no-Telegram
fallbacks. First memory CLI use can create a DB and update vectors even for a
read-shaped operation; hermetic runs isolate HOME, PACT_HOME, KIMI_CODE_HOME,
XDG/cache roots and model caches.

## Security and vendored upstream dispositions

PACT coordination identity is not authentication: every actor has the same OS-user
filesystem privileges, and the bootstrap marker is a public-input fingerprint,
not a MAC. Merge guards prevent honest mistakes, not adversarial shell evasion.
The adapter adds strict identity binding, contained state, ownership manifests
and explicit deny rendering; it does not convert the vendored core into a sandbox.

| Upstream defect or limit | Adapter disposition and operational mitigation |
|---|---|
| Pin-staleness gate is inert because its writer cannot create the marker before resolution | Preserve the upstream row as shadow/inert; never advertise stale-pin denial. Use doctor/pin checks and the pin-cap command workflow until a positive upstream fix and denial witness exist. |
| Worktree guard uses a sibling-prefix check, allows resolution failure and covers only Edit/Write | Do not certify the upstream guard. Installer/state writes use component-relative dir_fd/O_NOFOLLOW containment; keep PACT edits inside declared roots and treat Bash/out-of-tree edits as outside this guard. |
| Commit staged enumeration/content failures and runtime exceptions can fail open | Certify only witnessed denial paths; surface git/read failures for native approval and do not claim a complete secret scanner. Deletions and obfuscated/direct API forms remain outside the upstream guarantee. |
| Lifecycle misses non-dict HANDOFF, tmux/non-lead/earlier-owner cases and mostly advises after writes | Use MCP board lead-only predicates and durable disputes; do not infer universal completion authority from personas or PostToolUse advice. |
| Handoff-ordering comment says never deny while dispatch-variety deny ships | Registry/code and gate matrix are authoritative; certify the executable deny path separately from the stale comment. |
| Marker and same-user task/registry identity are forgeable | Never use them for authorization. MCP role/project/session keys plus host identity binding are coordination boundaries; native approval protects privileged operations. |
| Upstream locked state update has resolve/open race | Adapter-owned writes use trusted-anchor dir_fd/O_NOFOLLOW and atomic replacement; upstream residual is not presented as adversarial containment proof. |
| State roots split across HOME/config/test overrides | Align PACT/Claude roots deliberately, declare every store in the state contract and run dual-project/host-home sentinel checks. |
| Memory reads can create/update stores and fetch model dependencies | Treat first use as mutation, isolate caches and use explicit read-only immutable inspection where required. |
| Lazy unpinned pip/model/Telegram dependencies | Predeclare and approve installation or disable optional semantic/Telegram paths; no runtime network access is silently required by the host shim. |
| Roster/topology timing is partial; tmux and parallel identity differ | Require serialized specialists and deterministic binding; unknown roles stay unknown and deferred observation is consumed at a blockable event. |
| Merge guard misses obfuscation/httpie and unresolved-session tokens can be accepted | Preserve honest-mistake scope, bind exact operation/target/command to a 15-minute token with at most two same-context uses, retire successful merges immediately, and retain native manual approval for irreversible operations. |
| Full memory IDs are project-blind; folder buckets can collide; empty search is ambiguous | Use canonical project identity; IDs are 32 hex chars, prefixes of at least 7 are project-scoped, and full IDs are project-blind. Verify same-name dual projects and never infer an empty project from an empty result. |
| Packaged CLAUDE.md install step names a missing file; upstream has no uninstall oracle | Launch with the explicit main agent and managed systemPrompt; use the adapter ownership manifest and preservation tests. |
| Async stdout is discarded; background completion/wake delivery is loss-prone | Run async registrations synchronously, validate TurnStarted completion, and use MCP wake/drain plus Stop/SubagentStop reconciliation. |
| Journal has no fsync and unknown event types bypass schema checks | Claim OS-buffer durability only, register emitted types, fsync only where separately implemented/witnessed, and surface malformed evidence. |
| Pin caps can fail open; archive-before-delete is command/telemetry, not hook-enforced | Keep cap gate shadow until failure-injection proof. Upstream caps are 12 pins and 1500 chars/body, with a single-line override rationale ≤120 and stale-block threshold 2. Prune outcomes are ARCHIVED/ARCHIVED_DELETE_UNSAFE/NOT_ARCHIVED/UNEVALUABLE; only ARCHIVED permits automatic deletion after read-back, and unevaluable requires explicit acknowledgement. |
| Lead completion is largely instruction/advisory and disputes do not reverse writes | Enforce acceptance in the MCP board transaction and preserve completion-disputed writeback semantics for vendored observers. |
| n8n-mcp and browser automation are external prerequisites | Declare guidance-only behavior until those servers are installed and live-probed; do not bundle their capabilities into T2. |
| Bare `python3` below 3.12 can turn deny gates into parse failures | Installer pins a verified absolute interpreter and doctor rejects bare/drifted commands; never fall back to ambient Python. |

## Unsupported capability declarations

The following non-claims are bound to the sibling claim matrix. Each has an
operational mitigation above or in the detailed parity JSON.

| Capability | Declaration and replacement |
|---|---|
| `Capability.EVENT_AGENT_IDLE` | No native TeammateIdle; reconcile at SubagentStop/Stop and MCP wake/drain. |
| `Capability.CONTROL_TOOL_ASK` | No second PACT ask channel; defer to native permission/ACP elicitation. |
| `Capability.CONTROL_TOOL_CANCEL` | Pre-dispatch denial only; native TaskStop applies to host background tasks, not a running PACT tool call. |
| `Capability.CONTROL_TURN_STEER` | No true mid-turn steering channel; use block feedback and subsequent turns. |
| `Capability.CONTROL_SPAWN_INJECT` | No spawn-time context directive; use agent prompt/systemPrompt and later supported context. |
| `Capability.UI_NOTIFY` | No claimed user notification channel; bounded systemMessage/context is the delivery surface. |
| `Capability.UI_COMPACT_INSTRUCTIONS` | PreCompact custom instructions unsupported; preserve state through journal/board recovery. |
| `Capability.NATIVE_TASK_BOARD` | Native tasks/Tower are different; use the MCP PACT board after its executable receipt. |
| `Capability.NATIVE_MESSAGING` | No general native teammate SendMessage; use MCP messages with wake/drain. |
| `Capability.NATIVE_COMMANDS` | Command expansion is version-sensitive/unverified in ACP/headless; use explicit command-shaped Skill invocation. |
| `Capability.NATIVE_INSTRUCTION_FILE` | Use managed systemPrompt, agent files and skills instead of Claude CLAUDE.md scaffolding. |

## Revalidation checklist

On every CLI binary, Desktop app/core or PACT pin change:

1. Pin versions and hashes; run the owned Python conformance/docs tests and the
   Kimi stdlib host tests under fresh HOME/KIMI_CODE_HOME/PACT_HOME sentinels.
2. Replay native captures, then collect fresh ACP wire captures for every
   supported event and failure shape; separately dogfood isolated Desktop.
3. Prove shadow and enforce denial/rewrite behavior, worker crash, malformed
   response, deadline and identity ambiguity; verify harmless operations are not
   spuriously denied.
4. Run real MCP initialize/tools/list/call and the complete board lifecycle,
   including two projects, concurrent writers, role escalation, revisions,
   recovery and wake/drain.
5. Re-run install/reinstall/interrupted uninstall and foreign/symlink preservation
   checks; verify zero writes outside the sandboxes.
6. Promote or demote matrix rows only with the new receipts, keeping unsupported
   declarations and honest limits visible in doctor and review.
