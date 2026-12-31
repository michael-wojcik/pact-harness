# Changelog

## v0.13.2: Absorb upstream PACT v4.9.12

**Preparation status (2026-12-29):** this section prepares release candidate `0.13.2` only, atop merged `v0.13.1`. At preparation time `v0.13.2` was not tagged, not created as a GitHub release, and not published to PyPI or npm; this section makes no claim that `v0.13.2` has been published or that PACT `v4.9.12` has release parity. Merging a reviewed pull request into protected `main` is the publish authority.

### Upstream pin, runtime & playbook

- **Vendored PACT-Plugin pin (`v4.9.9` → `v4.9.12`, commit `1e25abdf3539feffca098786836c11925591a6dc`).** Absorbed upstream PACT `v4.9.12` (L2 diff: 3 hook modules and 18 markdown artifacts changed; zero `hooks/hooks.json` or `hooks/shared/*` diffs), regenerated `harness/upstream-surface.v1.json` (13 events, 35 registrations, 29 registered hook modules, 93 hashed hook modules, 14 env reads, 73 artifacts), and harvested the additive verdict baseline `harness/corpus/pact-4.9.12.json` (53 cells, 29 hooks, 24 frames; zero verdict changes replaying both `pact-4.9.9.json` and `pact-4.9.12.json`; frozen `harness/corpus/pact-4.9.9.json` untouched).
- **Refusal-reason ceiling (`DENY_REASON_MAX_CHARS = 8000`).** Raised `DENY_REASON_MAX_CHARS` from `4000` to `8000` in `python/src/pact_harness/runtime/decode.py` (matching `CONTEXT_MAX_CHARS = 8000` and inherited by Antigravity, DSH `decidePre`, and MCP) so `v4.9.12`'s expanded `wait_filler_gate` Tier-3 lead denial (`4,762–4,806+` chars) passes without truncation; `BLOCK_REASON_MAX_CHARS = 4000` remains unchanged.
- **Playbook prose declarations, Antigravity Tier T2 notes & linear-time redaction.** Updated `ToolSearch` `expected_count` from `15` to `16` for both `dsh` and `antigravity` in `python/src/pact_harness/playbook/prose_declarations.py` (`python3` remains `135`), added an `invoke_subagent` `run_in_background`-omission clarification inside `antigravity_platform_notes()` (`python/src/pact_harness/playbook/compile.py`) keeping `_PLATFORM_NOTES["dsh"]` byte-exact untouched and `scripts/review_scratch.py` unbundled, and hardened secret redaction in `python/src/pact_harness/adapters/_antigravity_config.py` and `python/src/pact_harness/install/_antigravity_hook_shim.py` to linear-time atomic/possessive assignment scanning with no key-length bypass.

### DSH & Kimi Code adapters

- **DSH fail-closed `pact_agent` & `v4.9.12` witnesses.** Kept `pact_agent`'s `additionalProperties: false` schema unchanged without adding an ignored `run_in_background` property, hardened `pact_agent.execute()` with a runtime plain-object and sanitized/bounded unknown-parameter guard, clarified `run_in_background` omission in `DSH_NAMING_NOTES` (`adapters/dsh/index.js`), and added `adapters/dsh/test/v4912_absorption.test.js` covering fail-closed schema/runtime enforcement, untruncated `wait_filler_gate` Tier-3 denial delivery, 4,174-char `task_lifecycle_gate._wait_arm_advisory` delivery, and vendored `scripts/review_scratch.py` `sweep --dry-run`.
- **Kimi Code static tree, 8,000-char refusal ceilings & live worker protocol compatibility.** Synced `adapters/kimi-code/scripts/review_scratch.py` byte-identically to `v4.9.12` (`406,308` bytes), raised Kimi's independent refusal/deferred ceilings to `8000` chars in `adapters/kimi-code/pact_kimi/{render.py,identity.py}` (`MAX_REFUSAL_CHARS = 8000`, `MAX_DEFERRED_REASON_CHARS = 8000`; `board_worker.py` unchanged) while enforcing a `64 KiB` serialized deferred JSON budget (`MAX_DEFERRED_JSON_BYTES`) inside `IdentityStore`'s `256 KiB` state ceiling (`MAX_STATE_BYTES`) with accurate dynamic G-66 truncation markers and ZWNJ/ZWJ-preserving G-63 terminal-escape and control sanitization parity across `render.py` and `identity.py`, updated `adapters/kimi-code/pact_kimi/transport.py` to accept and validate optional `"protocol"` and error `"code"` fields from live warm-worker responses, and selectively adapted `#1760` and Kimi-safe `#1775` procedures across `agents/{pact-secretary,pact-auditor}.md` (secretary briefing deferral & wrap-up sync; serial-foreground auditor `intentional_wait` yield), `protocols/{pact-audit,pact-protocols}.md` (`comPACT` coverage & serial-foreground auditor Phase A), and body-identical `{commands,skills}/{comPACT,orchestrate,pause,peer-review,refresh,wrap-up}.md` (including `orchestrate.md`'s `Auditor skipped` carve-out and Kimi's `session-e` review-scratch `--session` fallback yielding `^[0-9a-f]{8}$` whenever `team_name` does not match `^session-[0-9a-f]{8}$`) while preserving Kimi's `serial-identity` single-specialist contract.

### Conformance, documentation & release lane

- **Living matrices, docs & Tier-2 census.** Refreshed `docs/conformance/antigravity-parity-matrix.json` (preserving `host.cliVersion: "1.6.1"`), `docs/conformance/kimi-code-parity-matrix.json`, living docs (`README.md`, `docs/roadmap.md`, `docs/progress.md`, `docs/latency.md`, `docs/platforms/{antigravity,dsh,kimi-code}.md`), living pin assertions in `python/tests/test_parity_evidence.py` and `python/tests/test_docs_claims.py`, and the Tier-2 current-tree census (`P8_COLLECTED = 2956` collected tests in `python/tests/test_docs_evidence_ledger.py` and `docs/review/p8-evidence-ledger.md` §7, keeping `P8_SKIP_INVENTORY == 119` and `xfail_sites == ()`).
- **Frozen archive & boundary-hash preservation.** Preserved the byte-pinned Round-38 archive (`docs/review/dsh-parity-remediation-2026-12-17/**` and closure mirrors) and `tools/parity_evidence/boundaries.py` untouched (0/9 `PINNED_EXPECTED_SHA256` upstream hook files changed between `v4.9.9` and `v4.9.12`).
- **Release-candidate manifests.** Prepared version `0.13.2` in lockstep across `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, and `adapters/dsh/package.json` (`engines.dsh` unchanged at `>=0.2.0`), updating the top changelog heading check in `python/tests/test_docs_claims.py` without changing the collected test count or skip inventory.

## v0.13.1: Lower-bound-only DSH engine range

**Preparation status (2026-12-28):** this section prepares release candidate `0.13.1` only, atop the merged `v0.13.0` preparation. At preparation time `v0.13.1` was not tagged, not created as a GitHub release, and not published to PyPI or npm; this section makes no claim that either `v0.13.0` or `v0.13.1` has been published. It removes the DSH adapter's upper engine cap so installed DSH release candidates and finals at or above `0.2.0` are admitted; this preparation verified the declared range with semver `includePrerelease: true`, not through a live installed-host DSH session.

### DSH adapter

- `adapters/dsh/package.json` now declares `engines.dsh` as the lower-bound-only range `>=0.2.0`, removing the `<0.4.0-0` upper cap and `0.4.0-alpha.1` exact prerelease allowlist. Installed DSH `0.4.0-rc.1` rejected published `@pact-harness/dsh@0.12.4` because DSH evaluates that range with `includePrerelease: true`; `>=0.2.0` admits `0.4.0-rc.1` and newer RCs and finals under the same evaluation while versions below `0.2.0` remain unsupported. Focused regression assertions in `python/tests/test_release_lane.py` pin the lower-bound-only range and reject upper caps or exact-prerelease allowlists. The DSH host-lane CI matrix keeps its historical `0.3.0-rc.4`, `0.3.0-rc.5` and `0.4.0-alpha.1` versions unchanged.

## v0.13.0: Antigravity native adapter (Tier T2)

### Antigravity adapter & plugin installer

- **Native Antigravity (`agy`) adapter — Tier T2 (PR #38).** Adds `pact_harness.adapters.antigravity` wiring all 6 Antigravity host hooks (`SessionStart`, `PreInvocation`, `PostInvocation`, `PreToolUse`, `PostToolUse`, `Stop`), exposing `pact antigravity hook`, and deriving honest Tier T2 limits (21 run / 8 disable vendored hook module applicability; 20 distinct runtime-reachable modules across 25 of 35 registrations covered, 10 declared unsupported; with explicit documentation in `docs/platforms/antigravity.md` and `docs/platforms/unsupported.md`).
- **Self-contained zero-symlink plugin installer.** `pact install antigravity` (global `~/.gemini/config/plugins/pact/` or portable `--scope workspace --target .` into `.agents/plugins/pact/`) and `pact uninstall antigravity` manage schema-clean `plugin.json`, `assets/logo.svg`, root `hooks.json`, a pure-stdlib fail-closed `./scripts/pact-hook.py` shim, `mcp_config.json`, `rules/AGENTS.md`, bundled `protocols/`, all 13 least-privilege personas in `agents/*.md` (`inheritMcp: false` on read-only reviewers), and 34 zero-symlink copied skills (wrapping oversized skills to `<= 24 KB` pointing to relative `references/full.md`, or `references/full-skill.md` when a vendored skill already ships `references/full.md`). Defaults to `shadow` mode enforcing `git_commit_check` with `defaultRole: "unknown"`, deterministic `rootConversationId` teammate identity, and `--mode enforce` auto-pinning Tier T2-incompatible `acceptance_stall_launcher`, `dispatch_gate`, and `merge_guard_pre` to `shadow` unless explicitly opted in.
- **Generalized 19-tool MCP PACT Board.** Extends the MCP server with the generalized executable PACT Board (`PACT_HOME/antigravity/board/`) across 19 MCP tools while retaining Kimi Code compatibility.

### Runtime, DSH containment & conformance

- **Warm-worker, identity & cross-Python launch hardening.** Adds plugin-root-scoped warm socket hashing (`ag-<sha256(resolved_plugin_root)[:12]>.sock` with legacy `antigravity.sock` fallback), deterministic worker identity checks, and cross-Python launch validation across `pact_harness.runtime`.
- **DSH `~//x` containment parity.** Hardens `adapters/dsh/lib/forge_readiness.js` against `~//x` path traversal spellings with focused regression coverage in `adapters/dsh/test/forge_readiness.test.js`.
- **Conformance matrices & `pact doctor --adapter antigravity`.** Ships all 5 validated Antigravity JSON artifacts under `docs/conformance/antigravity-*.json` (claim, gate, parity, tool-catalog, witness-bindings), updates `docs/architecture/abi.md`, `docs/state-contract.md`, and `README.md`, and synchronizes the Tier-2 current-tree census (`P8_COLLECTED = 2953`) without altering frozen historical evidence or archived PR #64/65/66/67 records.
- **Release-lane HTTP transport, framing & JSON parsing hardening.** Hardens `tools/release_lane.py` with four fail-closed updates: (1) guards `http.client.HTTPResponse.begin()` on patched CPython 3.12 (`conflicting Content-Length` backport) so leading-zero equivalent lengths normalize and true conflicts remain permanent `ReleaseError`; (2) enforces a `16 MiB` (`16,777,216` bytes, `MAX_HTTP_RESPONSE_BYTES`) response size cap across `Content-Length` framing validation (including non-2xx responses prior to status classification) and 2xx `Content-Length`, chunked, and close-delimited body reads, plus a `100` chunk-trailer cap (`_MAX_HTTP_CHUNK_TRAILERS`) on chunked responses, failing permanently with `ReleaseError` without retry (non-2xx responses with valid framing return an empty body without reading body bytes); (3) refuses sending `Authorization` over plaintext `http://` to non-loopback hosts with permanent `ReleaseError` (allowing loopback `localhost`, `127.0.0.1`, and `::1` for local tests) in both `http_get` and `fetch_github_release`; and (4) converts deeply nested JSON `RecursionError` to permanent `ReleaseError` across release-lane JSON parsing (`_decode_json`, `_read_json_file`, `read_json_version`, and `pack_npm`).

## v0.12.4: Explicit real-installed-host boundary evidence lane

**Preparation status (2026-12-27):** this section prepares release candidate `0.12.4` only. At preparation time `v0.12.4` was not tagged, not created as a GitHub release, and not published to PyPI or npm. It decouples the default Python regression suite from the auto-updating ambient DSH desktop install. No release tag, publication, hosted CI wiring, hash override or re-pinning is part of this preparation.

- Moved the seven ambient installed-host boundary witnesses, the shared module-scoped real-host run fixture and the inverted fail-closed prerequisite gate out of `python/tests/test_parity_boundaries.py` into the explicit opt-in `python/evidence/test_real_host_boundaries.py` module outside the default `testpaths`. Missing prerequisites raise a setup `RuntimeError` and a mismatched installed ASAR hash is rejected: the direct boundary validator raises the existing `BoundaryContractError`, while the documented pytest lane fails closed and may surface it carried by the `probe_fork` CLI broker's `RuntimeError`; the evidence lane never skips.
- Single-sourced the shared seed, absence and prerequisite-policy helpers in the non-test support module `python/tests/parity_boundary_support.py`; the support module is fully hermetic (verified-fixture mode derives the committed fixture, while real mode requires an explicit caller-supplied `frozen_root`), and no default test probes or skips on ambient installed-host paths. The default suite keeps its hermetic fixture, forge and prerequisite-policy tests, no longer carries any installed-host skip site, and its measured collection census is 2436 tests (from 2441); the declared skip inventory drops from 120 to 119 sites (117 skip calls plus two module-level pytestmarks), leaving the single legitimate opt-in session-journal skip registry entry.
- Documented the explicit evidence-lane command and pinned-host requirement in the README Development section; hosted CI remains on the default suite only.

## v0.12.3: Kimi Code Desktop 1.8.0 and embedded core 2.11.0 support

**Preparation status (2026-12-25):** this section prepares release candidate `0.12.3` only. At preparation time `v0.12.3` was not tagged, not created as a GitHub release, and not published to PyPI or npm. Merging the reviewed release pull request into protected `main` is the publish authority: `.github/workflows/release.yml` runs on that push, verifies tests, vendor pin and build, preflights both registries before tagging, creates and pushes the non-force annotated tag `v0.12.3` at the merged commit, creates the GitHub release from this section, and runs PyPI and npm publish jobs enabled by the `PYPI_PUBLISH` and `NPM_PUBLISH` repository variables. Within an enabled job, order checks, preflight and registry readback still run when `0.12.3` is already present, and upload runs only when preflight reports the target state missing. Registry publication is therefore never claimed from this pre-merge text.

### Kimi Code adapter

- Desktop support now pins supported Desktop-to-embedded-core pairs explicitly: `1.7.0` with core `2.10.0` and `1.8.0` with core `2.11.0` (`SUPPORTED_DESKTOP_CORES` in `python/src/pact_harness/install/kimi_code.py`). Standalone CLI support remains pinned to `2.10.0`; Desktop 1.8.0's embedded core `2.11.0` and the separate CLI `2.10.0` coexist and are checked independently.
- `_desktop_payload` now verifies both `CFBundleShortVersionString` from `/Applications/Kimi Code.app/Contents/Info.plist` and the embedded `serverVersion` literal in `/Applications/Kimi Code.app/Contents/Resources/app.asar`. Its payload reports `version`, `core_version`, `supported_core` and `supported`, so doctor verifies the Desktop/core combination rather than trusting app version text alone. Unknown Desktop versions fail with `unsupported Desktop '<v>'; expected ...`, core mismatches fail with `unsupported Desktop core '<v>' for Desktop '<d>'`, and unreadable archives or missing/ambiguous `serverVersion` literals fail closed. A host with no Desktop `Info.plist` still records an unprobed `note` rather than an error.

### Empirical receipts (2026-12-25, macOS, Python 3.12.7)

- Host artifacts inspected without mutation: Desktop `CFBundleShortVersionString` `1.8.0` (`CFBundleVersion` `1.8.0`), `Info.plist` SHA-256 `1bd17b8b8e2a99cbd3db1498c045e91b36614ee7c49006a4e160a47407abd983`, `app.asar` SHA-256 `f4ad39e5aa69758d84eb08e3813ffa6f72dffb2e01ee58494ae1d652a4a63cd9` (single `serverVersion` literal `2.11.0`), Electron `45.1.0`, Desktop main binary SHA-256 `cc22f6d6bc7331a0ba21c05d8711ad167cd858614c58b6cdf977be52fb59934a`. CLI `/Users/mj/.kimi-code/bin/kimi` reported `2.10.0` with unchanged SHA-256 `79689722e5d41b23d05fec4b566133e83f3a5a33a768a6c26ef0ee0459304391`. Pinned PACT plugin remained `v4.9.9` at `c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9` (pinned and absorbed, not itself a PACT release claim).
- Isolated Desktop 1.8.0 sandbox (`/tmp/m26-d18` with dedicated `HOME`, `KIMI_CODE_HOME`, `PACT_HOME`, `TMPDIR` and Electron `--user-data-dir`, `KIMI_DESKTOP_E2E=quiet`, local scripted OpenAI-compatible SSE provider `mock`, no forwarding to or instance discovery of the live app): embedded server advertised `host_version` `2.11.0` and `/api/v1/meta` `server_version` `2.11.0`, `product` `kimi-code-desktop`, KAP `1.0.0`. All 36 `pact-harness:*` skills were visible in session skills; the `pact` MCP server came from explicit `mcp.json`. Session `session_c9099d1c-01b4-42ab-bda6-1aeabe1a404b` completed create → prompt → wait → archive with all five main tool calls `completed` (`Skill` `pact-harness:pact-coding-standards`, `Skill` `pact-harness:pact-agent-teams`, `mcp__pact__pact_status`, `Bash` echo probe, `Agent` spawning plugin agent `pact-backend-coder` with `actual_subagent_type: pact-backend-coder` and child reply `M26_SUBAGENT_DONE`, main reply `M26_DESKTOP_DONE`), and `:archive` emitted `SessionEnd`. Recorded hooks for that session: `SessionStart` 1, `UserPromptSubmit` 1, `PreToolUse` 7, `PostToolUse` 7, `TurnStarted` 2, `SubagentStart` 1, `SubagentStop` 1, `Stop` 1, `SessionEnd` 1, `PostToolUseFailure` 0. An earlier script run (`session_503512d7-b8d8-46fa-a019-b7a75a33394b`) intentionally preserved as negative evidence recorded 5 `PostToolUseFailure` events caused by unnamespaced skill names and a child-attempted nested `Agent` outside host child policy (`coder`, `explore`, `plan`), confirming failure hooks fire on 1.8.0. Desktop lifecycle in core `2.11.0` runs over KAP HTTP; the embedded Desktop bundle contains no ACP stdio server.
- Real ACP lifecycle on CLI `2.10.0` (`kimi acp`) with the adapter in a separate isolated sandbox (`/tmp/m26-acp`): session `session_2ab918b3-5ce4-4a20-9f97-8acebd231203` completed `initialize` → `session/new` → `session/prompt` (stopReason `end_turn`, reply `M26_ACP_DONE`) → `session/close` with exit code 0; `SessionStart`, `UserPromptSubmit`, `PreToolUse` (3), `PostToolUse` (3), `TurnStarted`, `Stop` and `SessionEnd` fired with zero `PostToolUseFailure`. This uses a deterministic scripted provider and proves adapter choreography, hooks, MCP and native lifecycle transitions, not model-backed semantic review.
- Doctor and teardown receipts: with the patched adapter and `probe_host=True` against the running Desktop 1.8.0 sandbox and `KIMI_CLI` set to the real CLI binary, doctor returned `errors=[]` and `warnings=[]`, `desktop` `{version: '1.8.0', core_version: '2.11.0', supported_core: '2.11.0', supported: true}`, CLI `2.10.0` `config_ok: true`, warm worker `ok: true`, and 19 MCP tools with `pact_status` succeeding. Before the patch, the same sandbox doctor failed on `unsupported Desktop '1.8.0'; expected 1.7.0` (and `Kimi CLI ... was not found` when `KIMI_CLI` was unset on minimal PATH). Both sandboxes then uninstalled cleanly (`removed=262`, `activation_removed=True`; post-uninstall doctor reported `installed: False` with the expected not-installed error). Live Desktop PID `59004` and live PACT workers were never touched, live `~/.kimi-code` config, MCP and installed-plugin SHA-256 values were identical before and after (full digests recorded in `docs/platforms/kimi-code.md`), and every sandbox-owned process (including detached sandbox warm workers and crashpad helper) was stopped and verified absent.

### Live-install state-root guidance

- Live installs should set an explicit, dedicated `PACT_HOME` (for example `~/.pact-kimi-code`) that is distinct from `KIMI_CODE_HOME` and non-nested with it, because the default Kimi state sibling `~/.pact` on this host already holds a non-symlinked user memory store. The installer does not migrate or overwrite that store, and this release preserves all ownership-manifest, symlink-escape and state-root protections; unit tests cover leaving a pre-existing non-symlinked `.pact` memory store byte-identical when a dedicated `PACT_HOME` is used.

### Release lane

- Candidate version is `0.12.3`, strictly ahead of `v0.12.2` (PR #69, which merged to `main` as `v0.12.2` while this pull request was in review). Merging `origin/main` `d2cfefc` preserves both this `## v0.12.3` entry and the `## v0.12.2` release entry in newest-first order and places `## v0.12.3` first for `release_lane.py notes`. Version preparation keeps `python/pyproject.toml`, `python/src/pact_harness/__init__.py` and `adapters/dsh/package.json` at `0.12.3`, updates the changelog-heading assertion in `python/tests/test_docs_claims.py` to `v0.12.3`, and leaves main's current-tree collected test pin unchanged at 2441 with no new skip sites. Registry publication before the `v0.12.3` tag remains unclaimed; exact post-merge tag, GitHub release and PyPI/npm verification steps are recorded in the release pull request and `docs/platforms/kimi-code.md`.

## v0.12.2: standalone DSH support on current releases

### DSH standalone compatibility (issue #68)

- Admit the DSH release lines in `engines.dsh` (`>=0.2.0 <0.4.0-0 || 0.4.0-alpha.1`): the range admits the 0.2.x and 0.3.x lines — including npm `latest` `0.3.0-rc.4` and `next` `0.3.0-rc.5` — plus only `0.4.0-alpha.1`; untested `0.4.0-alpha.2+`, future 0.4 pre-releases and 0.5.x stay out of range. Only `0.3.0-rc.4`, `0.3.0-rc.5` and `0.4.0-alpha.1` are lane-tested; admission does not imply every admitted version is exercised.
- Capture the host-native tool-registry view for the lead with the host's `tools.getAll(agent)` after Agent Teams is enabled, so `dsh-activation.json` carries an agent-scoped `tools` block (and the refreshed `services.agentTeams` state). That capture is the host-native registry view and may not list every tool the model receives: on `0.4.0-alpha.1`, the model request carried 70 tools against 64 captured, including extra harness, web and `cua_run_code` tools. The legacy `definitions()` API remains available only as a fallback for older hosts.
- `pact doctor --adapter dsh` now fails closed when run on demand and the task board is mounted but the captured agent-scoped `tools` block for the lead is missing any of `team_task_create`, `team_task_get`, `team_task_list`, `team_task_update`, `send_message`, `list_agents` or `wait_agent`, naming the missing host tools; a record with no capture or only a global capture fails as `task tool readiness unverified`. Readiness is checked only when doctor is run after session start; no tool dispatch is gated on it.
- The generated DSH platform notes now state the task board and messaging tools are host-native with no harness fallback, and name the seven required tools.
- Added a real-host DSH lane exercising `0.3.0-rc.4`, `0.3.0-rc.5` and `0.4.0-alpha.1` on pull requests beside the existing `0.2.2-rc.5` regression lanes.

## v0.12.1: isolate PyPI publisher sidecars from release verification

### Release lane

- Stage the downloaded wheel and sdist in a fresh disposable `pypi-upload/` directory for PyPI publication, so the publisher's local attestation sidecars cannot land in the pristine `dist/` downloaded for verification. The post-publish `preflight-pypi --require-present` step continues to scan `dist/` with the existing strict filename allowlist and exact SHA-256 reconciliation; publisher side effects are isolated, not ignored.

## v0.12.0: automatic release on every merge to main

### Release lane

- Merging a pull request into the protected `main` branch triggers the release workflow: that merge is the normal release trigger and publish authority, and the lane changes no branch-protection or review requirements; only a push to `main` triggers the `release` workflow. A `v*` tag push triggers nothing and selects no code, so an unmerged tag can never run the write and OIDC permissions reserved for merged `main`. A tag pushed with `GITHUB_TOKEN` does not retrigger, so the trusted main run verifies, tags, creates the GitHub release and publishes in the same run.
- The lane creates a release only when all three manifests equal one strict stable `X.Y.Z` version strictly ahead of every existing stable `vN.N.N` tag (or when no stable tag exists yet), with a nonempty `## vX.Y.Z` CHANGELOG section. It runs both test suites, the vendor-pin check and `python -m build`, revalidates the checkout and remote tags after building, and pushes a non-force annotated tag only after preflights pass and before creating or verifying the GitHub release and attaching the exact built artifacts. Only byte-identical existing assets are skipped. `make_latest` is an explicit required boolean derived from freshly fetched remote tags for both the first release plan and final verification: the workflow fetches fresh `tags.plan` and `tags.verify`, validates `true` or `false`, and passes `gh release create --latest="$RELEASE_MAKE_LATEST"`; it is `true` only when the candidate equals the highest stable tag and older recovery uses `false`.
- Pre-tag registry preflights compare contents: PyPI reads the upload-purged PEP 691 JSON simple index (`application/vnd.pypi.simple.v1+json`); PyPI preflight validates every served project filename and rejects duplicate or malformed entries; exact SHA-256 is compared with the built wheel and sdist only for the target version, while historical versions are validated but not digest-compared. npm checks `dist.integrity` SHA-512 against the locally packed tarball only for the target version. Absent means publish-ready, an exact complete copy is verified and skipped, and missing, partial, extra, malformed or digest-mismatched contents fail closed. The separate PyPI and npm publish jobs are gated at job level only by the repository variables `PYPI_PUBLISH` and `NPM_PUBLISH` being `true`. Within an enabled job, publish-order checking, artifact preparation, preflight, readback and the other job steps still run when the version is already present; only the actual registry publish step is gated on that job's preflight reporting the version absent. After publishing, the lane verifies the served artifacts with `--require-present`. `preflight-pypi --root` defaults to `.` so relative `--dist` paths resolve against that root.
- Registry verification uses bounded exponential backoff: defaults are `--max-attempts 32`, `--wait-timeout 600` seconds, `--initial-delay 5` seconds and `--max-delay 60` seconds (delays 5, 10, 20, 40, then capped at 60, with the last delay clipped to the deadline). Only HTTP 408, 425, 429, 5xx and transport failures are retried, plus absence during post-publish readback; permanent mismatches, malformed metadata and authorization failures fail immediately. Registry transport uses direct origin-only connections through Python's standard-library socket/TLS support and `http.client.HTTPResponse`. `HTTP_PROXY` and `HTTPS_PROXY` are intentionally not consulted; the previous urllib opener honored them. One shared monotonic deadline covers registry retry waits and, within HTTP transport, address attempts, TLS setup, request writes, the status line, every response-header byte, body reads and final classification; every low-level `recv` receives only the remaining budget. A slow status, header or body drip that passes the deadline raises `TransientRegistryError` as a timeout. A response arriving at or after the deadline is a timeout even if it is a complete 200, 404 or 302. A complete 3xx response arriving before the deadline remains a permanent `ReleaseError`: redirects are refused and never followed, same-origin or cross-origin, and Authorization is never forwarded. A TLS certificate verification failure (`ssl.SSLCertVerificationError`) becomes a permanent plain `ReleaseError` ('TLS certificate verification failed for …') and is never retried or masked as a transient timeout, even near the deadline; an incomplete handshake that exhausts the total budget remains a transient timeout. HTTP response framing is validated fail-closed after the response begins and the deadline is checked (the deadline check remains first), including for non-2xx responses: parser header defects (`msg.defects`), conflicting, signed, non-digit or empty `Content-Length` values, `Transfer-Encoding` combined with `Content-Length`, unsupported, list, repeated or empty `Transfer-Encoding` values, `Transfer-Encoding` on HTTP 204 and nonzero `Content-Length` on 204 are rejected permanently. `Content-Length` is accepted only when every header line and comma-separated element is nonempty ASCII digits with one numerically identical value, and the validated normalized byte count is enforced; `Transfer-Encoding` is accepted only as exactly one case-insensitive `chunked` token without `Content-Length`; HTTP 204 is valid only with no `Transfer-Encoding` and absent or zero `Content-Length`; a close-delimited response without either header is accepted. Response bodies remain time-bounded with no byte cap. A non-finite clock fails closed with `ReleaseError`; a backwards clock cannot restore budget because the high-water observation is retained, and retry preflight uses the same high-water rule. Synchronous DNS resolution and an OS call that ignores the socket timeout cannot be synchronously preempted; the budget is enforced at the next observation or return. The registry URLs and CLI contract are unchanged, including the defaults above. The accepted pinned validation made no live HTTP registry call.
- Both publish jobs first run `check-publish-order` against the current remote tags: publishing is refused when the version is older than the highest stable tag or the target tag does not resolve to the workflow's event commit. The guard is fail-closed but not atomic with the registry write, so a concurrent newer release can still race an older job's publish; that residual is disclosed.
- Recovery is manual by re-running the failed jobs or whole workflow of the original trusted `main` run. An existing candidate tag at that event commit is reused without moving it, even when a higher stable tag now exists, so GitHub release assets can be repaired; registry jobs still refuse older versions. A lower stale version with no existing tag, a candidate tag at another commit, or any other conflict fails closed. There is no tag-push recovery, and a first release that failed before creating its tag is not automatically recovered after a newer merge — ship a forward fix with a new version. Tags are never force-moved or deleted; existing release assets and mismatched registry versions are never overwritten or republished. A rerun's `upload-artifact` uses `overwrite: true` only to carry that run's fresh dist build, not to overwrite release assets.
- Before merge, the required early PR guard in `contract-and-pin` checks every pull request and manual `workflow_dispatch` run on a non-main branch: all three manifests must agree on one strict stable candidate strictly ahead of every stable release tag and `CHANGELOG.md` must carry nonempty `## vX.Y.Z` release notes. Pushes to `main` and manual `workflow_dispatch` runs on `main` skip that strict-ahead guard because the release lane revalidates and tags at the commit; a manual main dispatch can rerun validation after a tag already exists, whereas applying the ahead guard there would reject normal release and same-commit recovery. The PR check does not reserve a version: if two PRs prepare the same version, the first merge releases it and the second merge fails closed as stale until a fresh bump PR.
- `tools/release_lane.py` centralizes manifest, version, tag, CHANGELOG, registry and release-asset decisions, including publish-order and bounded registry readback. `tools/auto-bump.py` guidance describes the merge-triggered automatic release instead of manual tagging, and its prepared PR body names the next tag and notes that merging triggers the release lane. If the auto-bump dispatch fails, the helper writes opened=false with a visible reason and exits nonzero; opened=true is reported only after a successful dispatch. Human review and merge remain mandatory: with `AUTO_BUMP=true`, auto-bump automation is mechanical preparation for L0/L1 only and at most opens a prepared pull request; it never merges that pull request or creates a tag. After a person reviews and merges it into `main`, the release lane automatically tags and publishes. The AUTO_BUMP change in `.github/workflows/upstream.yml` corrects only the explanatory comment; behavior is unchanged.
- Release-lane configuration truth: npm allowlist comments are forward-compatible and advisory under bundled npm 11, not an enforced security boundary. The workflow `queue:max` setting allows up to 100 pending runs in the concurrency group. Once that limit is reached, additional runs are canceled. Pending runs are processed FIFO by when they started waiting, not by dispatch order, and the ordering of pending runs is not guaranteed. The installed `actionlint` schema lacks `queue:max` and emits that only known warning. Legacy interactive `tools/publish-npm.sh` is unchanged and outside CI.
- Final accepted release-devops implementation validation under pinned Python 3.14.6 on 2026-12-23 recorded 513 passed for `python/tests/test_release_lane.py` plus `python/tests/test_version.py` (485 release-lane tests including 37 new selected cases, plus 28 version tests), one third-party warning, with the independent audit recording 46.43 seconds. `tools/release_lane.py` is 93623 bytes and 2295 lines with SHA-256 `c44e88b71247e0d61d07a2d5af7100d888aaa9474ad570b4aa015e3b6cd74c7a`; `python/tests/test_release_lane.py` is 208495 bytes and 4484 lines with SHA-256 `e89d5537014d6b9c593a688bfdf6ebf111088bb4daf63ad7fb7c858161e24b6f`; `.github/workflows/upstream.yml` is 6804 bytes and 158 lines with SHA-256 `d7057c8de38a8a9faada1ba3b680fbc35e7670f8c54b0fe7d0a52086bb0e05c3`; `.github/workflows/contract.yml` is 7083 bytes and 151 lines with SHA-256 `3f61bb94d278496764dd4b275b453df3c8780dd202ee5b69d2d7beb081245a12`. Earlier 475 and 504 counts are historical, not final. These are dated local validation observations, not live GitHub Actions, npm 12, live HTTP registry calls or actual publication proof, and no fresh official Round-39 receipt is claimed. Publish-order checks remain non-atomic with registry writes, and an untagged failed first release after a higher stable release is not automatically recovered — ship forward.
- Version preparation advances `python/pyproject.toml` and `python/src/pact_harness/__init__.py` to `0.12.0`; `adapters/dsh/package.json` already carries `0.12.0`.

### Portability and parity

- Includes the upstream PACT v4.9.5 absorption (PR #61) and PACT v4.9.9 absorption (PR #66, pin `c56c722b`, absorbed as pinned but not released and not verified as a release), the Kimi Code adapter integration (PR #47) and the DSH behavioral-parity remediation (PR #64).

## v0.11.1 — released (PR #60 → `edc9e2b`; tag `v0.11.1`; GitHub release published 2026-12-13 with wheel and sdist and a body generated from this section by the hardened lane, PyPI verified; npm publish job succeeded, registry propagation pending at close-out)

Patch release for what landed after the v0.11.0 tag. The only shipped behaviour change is PR #57's
doctor/worker-record guard; the rest is test, CI and release-lane hardening.

### Product

- **Guarded record read + dead-worker-record reaper (PR #57, merged `30a97da`).** The doctor's record
  read is handle-guarded, closing the FIFO/3.12 crash class, and the reaper removes dead worker
  records; these are the only product surfaces this patch changes.

### Test / CI / release-lane hardening

- **Node 24 unification + hardened release lane (PR #56, merged `8e346af`).** The release and PR
  contract workflows run Node 24; `npm test` and `publish-npm.sh` use the explicit `*.test.js` glob;
  the tag gate now covers all three version surfaces (pyproject, adapter and `__init__.__version__`),
  release notes come from the CHANGELOG section for the tag (colon and bare headings and `AnnAssign`
  forms accepted, computed values fail closed), and the README and dated records were aligned.
- **Actionlint SC2337 (PR #58, merged `fab8360`).** The release asset-upload loop uses a herestring
  instead of `printf | grep -q`, removing the pipefail/SIGPIPE race; actionlint 1.7.12 is clean.
- **Worker startup-timeout witness deflake (PR #59, merged `a0b9da1`).** The startup witnesses bind
  to the stale branch and a bounded retry budget, with a ping-gated stale fixture, so the lane no
  longer flakes.

### Evidence

- Python 1105 passed + 1 skipped (1106 collected, re-measured), node 283/283,
  `pact doctor --require-tier T0` exit 0, upstream verify on the pinned v4.9.4 tree 0 errors;
  manifests 0.11.1 across `python/pyproject.toml`, `adapters/dsh/package.json` and
  `python/src/pact_harness/__init__.py`.

## Unreleased — unified native Kimi adapter closeout (PR #47)

- **Integration restored and measured.** Rebased onto current main, restored the
  reviewed M12 production evaluator/conformance files omitted by the unified
  merge, retained current-main doctor behavior, corrected valid custom
  `PACT_HOME` reporting, and synchronized the current-tree ledger to 1,331
  collected tests with 105 skip sites and zero xfail. Immutable released
  evidence remains unchanged.
- **Current PACT 4.9.5 verification.** Two hermetic macOS Python 3.12.7 runs of
  all 1,331 tests each produced 1,329 passed + 1 default skip + 1 failure:
  `test_a_post_auth_timeout_is_unreachable` timed out its immediate fake-`gh`
  auth probe at the test's 0.2-second limit before the intended post-auth leg.
  The focused witness passed on rerun; the current 4.9.5 vendor pin is OK.
  Unprivileged Linux Docker Python 3.12.16 produced 1,329 passed + 1 default
  skip + 1 failure when `test_real_m4_exact_8mib_framed_drain_ack_and_resend`
  exceeded its board-worker deadline; the focused Linux witness passed in
  16.48 seconds on rerun.
- **Historical PACT 4.9.4 verification.** Python 3.12: 1,322 passed + 1 default
  skip with empty hermetic sentinels; Kimi host 104/104; DSH Node 283/283;
  zero-PyYAML ABI/import/frame 91/91; state-contract 34/34 with at most four
  compat writes; isolated shadow/enforce doctors both errors=[] with 19 real
  MCP tools and warm health. Clean unprivileged Linux Python 3.12.16 passed
  1,322 tests + 1 skip and all 104 host tests, including the seven former ACP
  CI failures; workflow receipts were repo-relative and sanitized, with rebound
  hashes and no machine-local evidence dependency. No closeout-owned workers
  remained and live config metadata was unchanged.
- **Historical PACT 4.9.4 native review and Desktop dogfood.** The unified ACP review completed four
  fresh serial warm lanes, revision 2, all 342 cold paths and same-round native
  resume with zero failures in its successful session. Two independent real
  Desktop 1.7.0 sandboxes each completed one permitted specialist and real MCP
  calls with zero failure hooks and native SessionEnd. These are
  scripted-provider adapter receipts, not real-model semantic approval; session
  IDs and boundaries are recorded in `docs/platforms/kimi-code.md`.

## v0.11.0 — released (PR #55 → `73445c6`; tag `v0.11.0`; GitHub release published 2026-12-12 with wheel and sdist, PyPI verified, npm verified — the registry serves 0.11.0 as latest)

Released from the merge commit `73445c6`; this close-out commit is the released-state record.
Minor release: two new doctor rows, the warm-worker identity contract, the journal adoption write
and the run-measured skip audit.

- **Warm worker tree identity (PR #43).** A host that spanned an upstream pin bump kept one warm
  worker: it had imported the old `hooks/shared` modules and the engine caches the registry per
  tree, so the new gates reached stale helpers and older gates failed open until a restart. The
  worker is now bound to the plugin-tree identity (digest over `<plugin root>/hooks/**` plus the
  pin): a changed tree answers `stale-tree`, the bridge refuses and respawns, evaluations are
  serialised so a concurrent call is never lost, a SIGKILLed worker is detected from `signalCode`,
  and `pact doctor` reports a live stale worker. Only provably pre-dispatch failures are retried —
  a post-dispatch transport error is surfaced instead of risking a duplicated hook run — and SIGTERM
  during a request unwinds the server so the identity record and socket are always removed. Limits
  and the doctor's coverage are documented in `docs/platforms/dsh.md` (Warm worker and plugin-tree
  identity), and the v0.10.1 line records the verified registry state.
- **G-69 — adopted session_start synthesis + scope declaration (PR #44, merged `3ebc029`).** On adoption, a lead session whose journal's last lifecycle event is a close gains one synthesized `session_start` (`source=adopted`, `synthesized=true`) through the vendored CLI; G-51 now keys end-repair on an OPEN interval with a per-interval O_EXCL marker, so the repaired interval can be closed again and count-less markers from earlier releases cannot keep it open. The journal-lifecycle rules' scope is declared — complete-anchor-stream assumption, doctor informational, `--strict-journal` not for the live store — and the recorded pre-adoption work (45 findings) stays unverifiable rather than repaired.
- **G-68 — skip census + run audit (PR #42, merged `ce67e906`).** The AST census now resolves import aliases, `pytest.param(marks=...)` and aliased `@mark.xfail` against a frozen exact-set inventory (96 at authoring; 102 after #43/#44 add skip sites), and a session-finish audit (`logreport` + `collectreport` + `sessionfinish`) compares the run's own skips and xfails with the counted registry — subset-safe, with declared reason-prefix allowances, a loud load failure and one visible truncation point — so a converted site reds by nodeid.
- **Doctor GitHub readiness (PR #45, merged `eebf022`).** `pact doctor` prints a read-only `github readiness` warning-class row (`ready` / `unauthenticated` / `unreachable` / `unavailable`) so an unverifiable ref is distinguishable from a broken network or auth; it probes only through a short-timeout `gh` subprocess (auth plus one independently corroborated reachability probe), never an HTTP client, and a bare 401/403 is not treated as GitHub evidence. G-58 remains OPEN and gated.
- **Dated-records closure (PR #53, merged `b7f24c0`).** Append-only 2026-12-11 closure notes were
  added to the roadmap v0.10.0 session-log row and `docs/review/p8-integration-review.md`; the
  dated prose is unchanged and the notes cite G-68 (PR #42, `ce67e906`), G-69 (PR #44,
  `3ebc029`) and the docs closure (PR #46, `f01bbb1`). The forge pointers name both the
  register's G-58 row and the changelog entry; G-58 remains OPEN (gated).
- **Forge read-only readiness consumer (PR #54, merged `c38cfa8`).** `pact doctor` gains a
  `forge_readiness` row for the DSH adapter, doctor-only: the bridge resolves repository identity
  fs-only, calls the host's `ctx.forge.readiness` once per lead activation, and writes one atomic
  sanitized record at `{stateRoot}/pact-harness/forge-readiness.json`. Absent is never green, a
  record older than 24 h is `stale`, and unauthenticated/unavailable/unknown/stale are exactly one
  warning each; there is no model-facing tool, no gate/hook/bridge decision reads the record, and
  G-58 stays gated (W7 live reachability remains unfaked evidence).
- **Evidence.** Python 1091 passed + 1 skipped (1092 collected, re-measured), node 283/283,
  `pact doctor --require-tier T0` exit 0, upstream verify on the pinned v4.9.4 tree 0 errors;
  manifests 0.11.0 across `python/pyproject.toml`, `adapters/dsh/package.json` and
  `python/src/pact_harness/__init__.py`.


## v0.10.1 — released (PR #41 → `fa04977`; tag `v0.10.1`; GitHub release, PyPI and npm verified — the npm registry serves 0.10.1 as latest)

Upstream maintenance release: absorb PACT-Plugin v4.9.4 (`25030f89`) and ship the PR A
matcher/vocabulary seam. Released from the merge commit `fa04977`; this close-out commit is the released-state record.

- **Matcher seam (PR #40).** One shared parser replaces five ad-hoc readers. The anchored
  alternation matcher is understood whole-string, so the runtime no longer silently misses
  `Agent` and `Write`; the gate language declares the twelve upstream-only names with reason,
  owner and counted/mutating provenance, and the exact delta against the bridge vocabulary is 14
  (the twelve plus the pre-existing `NotebookEdit` / `ToolSearch` baseline).
- **Absorb v4.9.4.** L2 / 73 classified differences: one new registration
  (`acceptance_stall_launcher`), one matcher group and 15 matcher tokens, two new modules, 49
  changed modules and five artifact texts. The plan's pre-PR-A estimate of 75 counted two parser
  artifacts that the matcher seam removed. `upstream verify` reports 0 errors; conformance is 53
  checks / 24 frames / 35-of-35 registrations / 0 failures; the verdict corpus
  `harness/corpus/pact-4.9.4.json` (53 cells) is harvested and replays with 0 changed cells; the
  surface manifest is re-inspected L0. (Measured at the absorb commit; after the inspect tool-set extension the same comparison is 75, the two additional entries being tool-set additions, not matcher tokens.)
- **Gate matrix.** `acceptance_stall_launcher` row: PreToolUse, the exact anchored matcher,
  control deny, `mode: shadow`, parity absent, promotion blocked pending a DSH-frame parity
  witness. The rendered `docs/platforms/dsh.md` block, `MATRIX_GATE_IDS` and the row/gate
  constants moved with it.
- **Known residual (deferred, not shipped).** Plan step 8b — refusing global-mode inheritance for
  a rule missing from the installed table — is not part of this release. Changing `modeOf`'s
  fallback for every unlisted rule is a second behavioural change that needs its own witness and
  security review; the shipped profile enforces `merge_guard_pre` and `git_commit_check`, so a
  missing row cannot go fully quiet in the default, and an all-shadow deployment keeps its warning
  path. The unlisted-rule fallback is a declared follow-up.
- **Evidence.** Python 1000 passed + 1 skipped (1001 collected, re-measured), Node 247/247,
  conformance 53 checks / 0 failures, doctor T0 exit 0, upstream verify on the pinned tree 0
  errors.

## v0.10.0 — 2026-12-10 (PR #39 → `e0006f2`; tag `v0.10.0`)

P8 residual close-out: the five evidence and diagnostics gaps left open by P7 are closed and the
G-67 registration gap is registered, each bound to a runnable or committed witness. Delivered
baseline: pre-slice 866; slice +48 collected tests; 914 collected / 913 passed + 1 skipped by default; opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → 914 passed; release line `v0.10.0`. Node 247/247; conformance 48 checks / 0 failures; doctor exit 0 (0 errors);
lifecycle lane 36 checks / 0 failed / 0 not run.

- **G-60 — claim level bound.** `docs/conformance/witness-bindings.json` is v2: each capability
  also binds `rung`, `evidenceClass` and `status`; the evaluator fails loudly on the retired v1
  array shape and on any level mismatch (`claim_matrix_bound_{rung,class,status}_mismatch`), while
  the committed pair stays COMPLETE and the runtime witness evaluator stays one-directional.
- **G-61 — journal lifecycle consumer.** The four-rule model moved to
  `python/src/pact_harness/journal_lifecycle.py` with three production changes: a non-string `source`
  is a finding rather than a TypeError, a per-file OSError is recorded in `unreadable`, and the
  default root follows `detect_adapter`; `pact doctor` reports a `journal` block (aggregated
  warning by default, `--strict-journal` promotes findings/unreadable journals to errors; no
  ignore-list) and the lifecycle lane carries the `doctor-journal-lifecycle` check.
- **G-63 — diagnostic scanner.** The sanitizer is a single-pass state machine: terminated and
  unterminated OSC/DCS are dropped (unterminated with a marker), and the targeted bidi/zero-width
  set is stripped while ZWNJ/ZWJ are preserved; the no-ESC/no-C0/C1 guarantee is kept.
- **G-64 — two-tier measurement and skip inventory.** The P7 released tuple is frozen apart from the
  current-tree pin; a counted skip registry (1 default-firing skip) derives PASSED from COLLECTED and
  a frozen 93-site inventory (92 skip calls + 1 module-level pytestmark; erratum recorded) is
  asserted by one shared AST scan; xfail is forbidden under `python/tests`.
- **G-66 — payload directive boundary.** Payload-supplied directive text is strip-then-head-bound
  per policy (deny/ask 4,000; block 4,000 policy-only; context 8,000; systemMessage 2,000;
  custom_instructions 2,000; launch_error 2,000) with no untrusted label; `launch_error` no longer
  becomes `DecodedHook.problem` (the fixed sentence is `hook launch failed`), and the
  `PAYLOAD_EXTRACTION_SITES` manifest is asserted by an AST boundary test. The G-62 stderr path is
  unchanged for the 11 pinned G-62 witnesses (the scanner's unterminated OSC/Cf changes are by design).
- **G-67 — registered (execution compliance).** The P7 peer-review workflow ran (12 dispatch rounds)
  and its `artifact_paths` emit was skipped; the gap is registered with the corrected causation and
  stays REGISTERED/OPEN — no new event type and no P8 mechanism test.

## v0.9.0 — 2026-12-09 (released; PR #37 → `1f60bbf`; tag `v0.9.0`; verified GitHub, PyPI and npm)

Released: PR #37 was squash-merged as `1f60bbf`, tag `v0.9.0` was created on
the merge commit, and the release workflow verified the tag, the manifests and
the suite, then published the GitHub release (wheel + sdist), PyPI and npm.
`v0.9.0` is the latest release; `v0.8.0` is history. Review record:
`docs/review/p7-integration-review.md`.

- **G-54 — witness-identity binding.** `docs/conformance/witness-bindings.json`
  binds each capability to the exact witness entries in
  `docs/conformance/claim-matrix.json`; `conformance/claims.py` fails with
  `claim_matrix_bound_witness_missing` when a bound entry is deleted, and
  `python/tests/test_claim_matrix.py` carries the RED case plus the M1b replay.
  No matrix schema change and no declaredBy pin bump. The committed pair is
  COMPLETE (any witness addition/removal/reword/duplicate requires the sidecar
  edit in the same change) while the runtime evaluator stays ONE-DIRECTIONAL (an
  added witness is green at evaluation time).
- **G-55 — class-C ledger re-pinned.** `docs/review/p7-evidence-ledger.md`
  records every U1–U7 row with its status and artifact/date, the drift
  measurement, and the re-pinned baselines (Python 821, Node 247,
  conformance 48/0, class-B 16/16); `python/tests/test_docs_evidence_ledger.py`
  binds each row and the capture identity.
- **G-56 — catalog capture decision.** `docs/review/p7-catalog-capture.md`
  records the desktop agent-scope capture identity and keeps `exit_plan_mode`
  `packaged`: the capture's composition differs from the committed observed
  block and is not a superset, so no catalog value is edited.
- **G-57 — hook diagnostics and journal invariant.** A failing hook's bounded
  stderr tail is sanitized (ANSI/ESC/CR stripped, newline/tab preserved), labelled
  `[untrusted hook stderr]`, and bounded AFTER sanitizing before it reaches the
  model-visible `hook_error` diagnostics (no vendor edit; G-62 closed, stricter
  OSC/DCS parsing registered as G-63), and a four-rule journal lifecycle
  **monitor** (`session_start_while_open`, `work_outside_session`,
  `duplicate_session_end`, `session_end_without_start`) runs test-side, not as
  enforcement of the vendor write path; the start rule is source-aware (recovery
  sources `resume`/`compact`/`clear`/`fork`/`prompt` legitimate while open, while
  `startup`, missing or unknown sources remain violations), a committed fixture
  reproduces the 8d763b06 terminal-gap shape, and the live-store leg is opt-in
  (`PACT_JOURNAL_LIVE_STORE=1`, default skip). Refusal reasons (exit-2 fallbacks,
  payload-less deny/ask/defer) take the same sanitize-and-label path; the
  sanitization scope is stderr-derived text only — a payload-supplied
  `permissionDecisionReason` is the hook's own message and passes through
  unsanitized and unbounded by design; the other payload channels
  (`systemMessage`, `additionalContext`, `custom_instructions`, top-level `reason`)
  share that boundary (registered as G-66). The stderr-tail guarantee covers
  non-zero exits and timeouts only — exit-0 malformed-stdout and unknown-decision
  hook_errors carry no tail. The surfaced ≤2,000-character tail persists
  in the model-visible transcript: sanitization removes control characters, not
  secrets — hooks must not print secrets.
- **Docs re-pin.** Roadmap header/snapshot/gap rows/milestone/session log,
  progress, this changelog, the two stale P6 baseline citations (818→821 and
  801→821), the inventory `6a capture note and the `docs/platforms/dsh.md`
  catalog sentence.

Honest limits: the sanitizer is not a terminal emulator (unterminated OSC/DCS
residue is possible even though no control character survives); the post-sanitize
budget measures surviving diagnostic text; the committed witness snapshot is
strict (a demotion must drop its binding) while the runtime evaluator is
one-directional; and the live journal leg reports the findings map, not store
cleanliness.

Baselines: pre-slice 821; slice +45 collected tests; 866 collected / 865 passed + 1 skipped by default; opt-in live journal leg `PACT_JOURNAL_LIVE_STORE=1` → 866 passed; release line `v0.9.0` (tag `v0.9.0` on `1f60bbf`); Node 247; conformance 48/0.
Evidence: `docs/review/p7-evidence-ledger.md`.

## v0.8.0 — 2026-12-07 (released; PR #33 → `c127aea`, PR #34 → `aec75af`, PR #35 → `f3cea0b`; tag `v0.8.0`; verified GitHub, PyPI and npm)

P6 — DSH plugin integration, and the PACT v4.9.1 absorption. Both are released
as `v0.8.0`.

- **P6 — DSH plugin integration (PR #33 → `c127aea`).** The milestone is
  evidence-first. The evidence base is corrected before anything is claimed:
  `exit_plan_mode` gains a catalog row bound to the runtime, `nativeAsk` is
  declared in the schema, the observed block captures
  `captureScope`/`agentPreset`, and the tool catalog pin moves 63 → 64. Claim
  evidence becomes a single source of truth: `docs/conformance/claim-matrix.json`
  (30 rows: 23 claimed, 7 declared-unsupported) with the `conformance/claims.py`
  evaluator, a doctor render (text and JSON) and both mutation controls. G-16's
  native-ask defer moves into `NATIVE_ASK_TOOLS` plus a pure `deferNativeAsk`
  after `decidePre` (ask-only: a deny never becomes a defer), witnessed at the
  wire sink and by the W-APR-3 seven-case fixture; the capture repair covers
  `definitions(agent)`, lead-only `agent`/`created` capture and `options.tools`
  precedence, with a class-B activation-record witness (`g16-b5`). C9 gets its
  two-listener witness (a PACT deny survives a reviewer allow; `approval=never`
  short-circuits) and the enforcement-residual note. C2 adds the
  `pluginMarket`/`pluginManager` presence probes and the doctor bundles row
  (declared or mounted, never guessed). The plan-mode evidence lane is the
  throwaway-profile lane that settles G-16 end-to-end and the C9 ordering, with
  its completeness guard self-tested in CI. Measured at merge: Node 247,
  Python 818, conformance 48/0, import hygiene pass, doctor 0 errors, claim
  matrix 30 rows (23 claimed / 0 unproven / 7 declared-unsupported).

- **PACT v4.9.1 absorption (PR #34 → `aec75af`).** The vendored pin moves
  `c9aebec` (v4.8.42) → `664a0e3` (v4.9.1), an L2 surface move with nineteen
  classified differences (twelve hook modules and seven artifact texts) that
  absorbs PACT-Plugin#1749 (the host session-retrieval guidance), #1724
  (project memory keyed by repository identity) and #1742. The regenerated
  surface manifest and the harvested verdict corpus
  (`harness/corpus/pact-4.9.1.json`, 48 cells) follow the pin; the upstream
  parity corpus remains a CI/recorder artifact (G-53). A new C3 test binds the
  vendored secretary's capability-keyed Host Session-Retrieval section, refuses
  the reclaimed "Claude Code has none" wording, and checks the manifest
  persona's on-disk sha256 and byte count. The contract and qualify lanes now
  warm and verify the embedding model before the upstream suite, so a cold
  runner fails loudly in an untimed step instead of racing a download inside a
  test child. Measured at merge: Python 821, conformance 48/0, import hygiene
  pass.

Release state: the manifests are `0.8.0`, the tag is `v0.8.0`, and the release
is verified on GitHub, PyPI and npm.

## v0.7.1 — 2026-12-04 (released; PR #32 → `a040809`; tag `v0.7.1`; verified GitHub, PyPI and npm)

Closes the two remaining declared residuals in-repo without changing their grade:
both stay DECLARED, now with a witness (G-41) or a mitigation (G-52).

- **G-52 — DECLARED + MITIGATED.** The new bridge tool
  `pact_agent_memory_append` writes the caller's own compat-#4 agent-memory index
  from the host process (no shell, no sandbox), with structural persona scoping,
  append-only behaviour that preserves foreign entries, a catalog row (62 → 63)
  and nine unit tests; the lifecycle lane's specialist leg uses the tool with the
  bash fallback declared only when it is unavailable. Upstream
  `Synaptic-Labs-AI/PACT-Plugin#1745` remains the clean-contract ask.
- **G-41 — DECLARED + WITNESSED.** The lifecycle lane now witnesses the real host
  board transitions (release → `pending`; reassign with owner → `in_progress`;
  reassign without owner → `pending`) plus the frame pin that the bridge carries
  no status for those actions; the lane is 35 checks and the mutation reds
  exactly `host-transition-release-pending`. The host still owns the transition —
  the bridge deliberately does not map it.

Independent verification: 6/6 RESOLVED — Python 775 / Node 228 / lane 35/35 (the
Node figure and the 6/6 are the verifier's reported results, not re-run here);
PR #31 → `0d4aee9` (head `d77e458`); docs close `f48bbdb`.

## v0.7.0 — 2026-12-04 (released; PR #25 → `129f2ed`; tag `v0.7.0`; verified GitHub, PyPI and npm)

Closes every declared residual in `docs/plans/residuals-close.md` as a fix with
its named witness, or as a declaration with reproducible evidence.

- **Install/mode (G-44, G-45, G-46) — PR #20.** A reinstall preserves the
  profile block's `mode`/`enforceGates` unless a flag or the new `--reset`
  changes them; an empty enforce list renders `enforceGates: []` rather than YAML
  null; and install/uninstall share `pact mode`'s symlink resolver and atomic
  writer, so a cycle or dangling link is refused cleanly and a read-only refusal
  names the resolved target.
- **Proofs (G-48, G-43) — PR #21.** The catalog's enum guards report
  `catalog_schema_invalid` for non-string values instead of raising `TypeError`,
  and the real-engine PreToolUse test is hermetic against
  `PACT_DISPATCH_VARIETY_MODE`.
- **Mirror (G-49, G-33) — PR #22.** The mirror read path refuses symlinked
  components and the doctor gains a mirror-integrity check; a board-SSOT
  merge-on-write makes the task board win a concurrent write.
- **Sync tooling (G-53) — PR #23.** `sync-upstream.sh` rewrites the pin before
  regenerating the surface manifest and harvests the corpus baselines, so a sync
  cannot leave a stale `pact` block or an unharvested baseline.
- **Gate semantics (G-39, G-40, G-41) — PR #24.** `owner` is scoped to the
  actions that wire it, the release/reassign statuses are declared with their
  consumer, and the alias and post-path parity proofs are in place.
- **Declared residuals (not fixes): G-50, G-51, G-52.** The vendored emitter's
  suppress-without-retry on an unpersisted session context (G-50), headless
  SessionEnd's at-most-once delivery (G-51) and the CI bash sandbox's inability
  to reach the compat-#4 agent-memory address (G-52) are host/vendor limits
  declared with reproducible evidence; they stay out of the fix set.

## v0.6.2 — 2026-12-03 (released; PR #19 → `d2a04c7`; tag `v0.6.2`)

- Absorbs upstream PACT 4.8.42 (c9aebec0). The surface diff is L1, and this
  release also carries the semantic harness delta the absorb exposed: the 4.8.42
  command prose adds four direct `python3` invocations, so the pinned prose count
  moves 131 → 135 and the declaration, its tests, `docs/plan.md`, the P5 design
  record and `docs/progress.md` follow. The pin, surface manifest, corpus baseline
  and version bump are already in this commit.
- Pre-qualification: `pact upstream verify` and the conformance suite are clean;
  the parity run needs the installed DSH profile, so a bare environment proves
  conformance, not parity.
- The verdict corpus baseline is `harness/corpus/pact-4.8.42.json` (48 cells); the
  upstream parity corpus remains a CI/recorder artifact not committed for this
  pin, with G-53 covering the sync pipeline's corpus-harvest gap.
- L1 artifact-changed: commands/pause.md
- L1 artifact-changed: commands/peer-review.md
- L1 artifact-changed: commands/refresh.md
- L1 artifact-changed: commands/wrap-up.md
- L1 artifact-changed: skills/pact-agent-teams/SKILL.md

- The release lane splits publishing into two jobs with their own environments:
  PyPI under the pypi environment and npm under the npm environment. Both use
  trusted publishing (OIDC); no registry token is stored. This is the path npm
  points at while it restricts 2FA-bypass tokens (account changes August 2026,
  direct publishing January 2027).

## v0.6.1 — 2026-12-03

### Platform generality and honest docs (milestone P5)

- **ABI contract suite (G-18).** `docs/architecture/abi.md` publishes the adapter protocol; a spec-only host drives the real engine and vendored hooks over the kind matrix; three negative controls prove the suite would catch DSH-specificity; an import-graph witness keeps the core adapter-free; and `engine.evaluate` now calls `adapter.hook_env` (the one product-code change), making all four ABI calls load-bearing. The two Claude divergences are recorded: raw-frame re-serialisation and the raw→normalized hook environment.
- **Approvals and G-47 (G-16).** Per-gate approval fixtures drive the real pre-execute sink; the G-47 precedence fix makes the first *enforced* deny outrank a preceding shadow deny, with a two-order `[shadow,enforce]`/`[enforce,shadow]` fixture (the closure is folded into the P5 row, not a separate gap).
- **Prose declarations (G-15).** Claude-only prose is pinned in a declaration registry with a rationale per occurrence; `pact playbook build` surfaces the declarations in its notes channel; a dsh build emits zero warnings and one note (the excluded `telegram-setup` command).
- **Honest tiers (G-17).** The shipped adapter id is `mcp`, `generic` is accepted as an alias, `detect_adapter()` returns `mcp`, and the amended T0 claim is what the docs report.
- **GUI install (G-19).** The Electron-managed desktop profile is a supported block-only target: no CLI template or boot, app-managed registration as a note, a restart instruction, and a byte-identical-restore witness with the two restore residuals declared.
- **Docs reconciliation and unsupported surfaces (G-23/24/25).** `docs/platforms/unsupported.md` is the declaration-typed canonical table (capability/event-coverage/product-scope, each bound to its evidence), the platform docs are reconciled to the landed state, and the cold-lane review corrections keep the claims honest.

Release note: the `v0.6.0` tag on `ed84298` carries `0.5.1` manifests (the bump was missed) and was never released; the P5 release is this `v0.6.1` (PR #14 `ed84298` plus the `0.5.1`→`0.6.1` manifest bump). Review record: `docs/review/p5-platform-generality.md`.

## v0.5.1 — 2026-12-03 (released; PR #13 → `433deac`)

### Upstream: PACT v4.8.41 (L2, review-only)

- Vendored plugin bumped **4.8.39 → 4.8.41** (pin `v4.8.41`, `683212d4`). The L2 delta is review-only: a **comment-only** hunk in `hooks/agent_handoff_emitter.py`, `reference/unattended-runs.md` config-root wording (L1), and the agent-teams skill retiring the `memory_saved` confirmation step (L1 — the harness reads nothing from it). Registrations/events/matchers/tool sets/env reads/decision tokens unchanged (34/13/28/14/73); `upstream verify` 0 errors; conformance 48 checks / 24 frames / 0 failures; the committed 4.8.39 verdict corpus replays unchanged.
- Post-sync consistency closes the two gaps `tools/sync-upstream.sh` leaves: the surface manifest is re-inspected **after** the pin rewrite so its `pact` block matches the tree (`upstream diff` now L0), and the **4.8.41 verdict corpus is harvested and committed** for the next sync.
- Follow-up registered: **G-53** (the script regenerates the manifest before rewriting the pin, and never harvests the corpus baselines).

## v0.5.0 — 2026-12-03

### Lifecycle parity (milestone P4)

- **Teammate stop (G-09).** `stop_agent` (canonical `TaskStop`) resolves the name, classifies by membership first (a live member is interrupted even with a stale tombstone; a non-member with a tombstone is `already_stopped`), interrupts with ancestor authority, and removes the roster entry and writes the tombstone in one atomic config write (the inbox witness removal is best-effort after it). A tombstoned non-member's later sends are refused unconditionally with a stable reason; a re-recorded (respawned) member clears the tombstone and is addressable again — the vendor's refresh→bootstrap secretary respawn depends on it. Only the vendor's not-found signal maps to `already_stopped`; an abort/transport error surfaces as `STOP_AGENT_RESOLVE_FAILED` and never tombstones a live teammate; stopping a non-resident target is lead-only (`UNAUTHORIZED` otherwise). The subagent session lingering until session end is declared in doctor/docs.
- **Wake visibility (G-09).** The bridge writes a per-team append-only wake ledger (`PACT_HOME/pact-harness/wake-ledger-<team>.jsonl`) with dispatch and consumption rows; one consumption confirms at most one dispatch (messageId-authoritative, else the oldest compatible send). `pact doctor` reports unconfirmed entries and a >900 s stale warning (visibility, not delivery proof), adapter-gated to DSH.
- **Worktrees, pause/refresh/resume (G-13).** The vendored worktree skills stay canonical and `create_worktree` is forbidden in PACT flows (it changes the session cwd); pause writes `session_consolidated` + `session_paused` with the worktree path; `dsh --session-id` adoption is proven (`SessionStart source=resume` and the vendored paused-state prompt); `/compact` remains a human GUI step and PreCompact stays declared unsupported.
- **Agent memory (G-14).** Provisioning stays under P3 compat #4 at `~/.claude/agent-memory/PACT-<persona>/` (0700 created dir, 0600 absent-only seed, symlinked-leaf refusal, traversal allowlist, idempotent), with the address injected per assembling agent (lead → own, mapped specialist → own, native/unmapped → nothing unless the label collides with a persona name, which matches the pre-existing name channel); doctor exposes the root and counts.
- **Acceptance lane.** A new `lifecycle-lane` workflow drives 30 checks over a throwaway DSH install: stop/wake, pause/resume/refresh, worktree create/reuse/prune/cleanup, agent-memory address/write/audit-class, doctor lifecycle lines and live isolation, with a completeness guard and an abort seam. Declared residual **G-51**: headless SessionEnd/`cleanup_summary` delivery is at-most-once; the lane declares it with the delivery ratio instead of flaking.
## v0.4.1 — 2026-12-03

### Dispatch durability (G-34)

- The lead-activation reconciliation now fires its `task.completed` re-dispatches only **after** the awaited `SessionStart` evaluation, so the first adoption of a persisted session no longer drops a mirrored HANDOFF through the vendored emitter's writability gate (previously it emitted only on the next adoption). `backfillTaskMirror` still seeds mirrors before `SessionStart`, and the content-keyed marker still suppresses replays.
- A new three-run durability lane (`tools/durability-lane.sh`, `.github/workflows/durability.yml`) proves injection → first-adoption recovery → replay suppression on one throwaway state root, and settles that a later activation does not duplicate `task_metadata_snapshot` (rows/markers/snapshot stay 1/1/1).
- Residual: the vendored emitter still suppresses without retry when a hook evaluates with an unpersisted session context (G-50).

## v0.4.0 — 2026-12-02

### State neutrality (milestone P3)

- **State contract (G-11).** `docs/state-contract.md` commits one owner per persisted path (19 rows) with a doc↔code parity test; `pact paths`/`pact doctor` report the canonical `PACT_HOME`, the `claude-compat` root and the four declared compat writes (memory DB, project memory, backlog, agent memory), and fail on drift.
- **Claude-compat sandbox.** A new `state-contract` CI lane redirects `HOME`/`CLAUDE_CONFIG_DIR` into a throwaway compat root, audits a real scripted DSH run, and fails any durable write outside `PACT_HOME` except the four declared classes. Its `--selftest` must fail seeded escape, unattributed-write and symlinked-team cases before the live phase runs; asset links into the read-only checkout and dangling cache links are allowed and documented, and the stated limits are recorded in the design.
- **Memory-DB migration (G-12).** `pact migrate-memory` (dry-run default, `--apply`, `--rollback`, 21 stable refusal codes) copies the legacy home-pinned store into `PACT_HOME/memory/memory.db`, verifies byte identity plus the vendored `check_integrity`/`get_memory_count` through a declared isolated read-only shim, and switches the pinned path to a compat symlink atomically; rollback restores the original bytes and verifies store resolution. `pact migrate-state` moves a root's canonical store with it and atomically re-points the compat link (restoring it and failing `MIGRATE_STATE_LINK_FAILED` if the post-move status does not resolve), so a moved root keeps working.
- **G-38.** The memory lane pins `CLAUDE_PROJECT_DIR` to its scratch project and verifies the live `.claude/CLAUDE.md` (and lock) is untouched; the state lane reports the same structural identity.
- **G-35.** The task mirror refuses symlinked `tasks`/`tasks/<team>` components before any mutation (`MIRROR_SYMLINKED_COMPONENT`, write and remove paths) and caps metadata depth (`MIRROR_METADATA_TOO_DEEP`, 64) before writing, with the two P1 review probes as failing-first tests.
- **Not closed.** G-34 (dispatch durability) is deferred to P3b by design; G-33 (two-writer mirror window) is unchanged.

## v0.3.0 — 2026-12-02

### Tool/agent coverage and enforcement (milestone P2)

- **Gate matrix (G-10).** `docs/conformance/gate-matrix.json` is the single source of truth: 12 hook gates + 2 policy rows with event, matcher, control, declared mode, parity and witness, plus the machine-readable P1–P6 promotion policy. `pact doctor` prints it (text and JSON) and fails when a matrix row claims enforce without proven parity.
- **Per-gate mode table (G-20).** `gates:` joins `mode`/`enforceGates` in the profile's managed block; `pact mode` reads, edits, prints and `--json`-emits the effective table, and the bridge applies it at every render sink. Directive kinds `inject`/`notify`/`block` now carry a `gate` attribution so `off`/`enforce` are reachable for them. The installer seeds and preserves the table; the doctor reports drift, env conflicts and runtime opt-in warnings.
- **Tool catalog (G-22/G-26).** `adapters/dsh/lib/tool-catalog.json` declares 59 rows over the 52-name snapshot plus packaged, bridge and unsupported rows; the doctor fails on an unmapped mutating canonical and warns on live drift. A binding test keeps each declared canonical equal to the bridge's canonicalizer, and `RunCode` joins the mutating canonical vocabulary.
- **Policy rules (G-07/G-08).** `run_code_capability` refuses the PTC transport in `enforce` mode: DSH bounds file writes only, while PTC command execution and network are neither gateable nor sandbox-bounded. `native_dispatch` allows `pact_agent` and the anonymous cold-reviewer lane and denies named/preset/PACT-token spawns, `subagent_fork`/`spawn_teammate`, `workflow`/`ralph` and other declared dispatch channels; spawn events carry the native tool name.
- **G-21 amendment.** The task-tool fallback is documented as unreachable on DSH (agent-team mounts unconditionally) with the reintroduction check: a profile without the packages reports `services.agentTeams: false` and the doctor errors, voiding the amendment.
- **Hardening.** `pact install` preserves an edited gates table, validates the profile id and refuses a corrupt/missing matrix in a checkout; `pact mode` writes atomically, follows symlinked profiles, preserves the target's mode and refuses read-only targets; symlink-cycle wording is version-independent so Python 3.12 (the CI interpreter) is supported.


## v0.2.0 — 2026-11-30

### Event and memory truth (milestone P1)

- DSH now emits PACT's `TaskCompleted` and `PostCompact` events: the bridge subscribes
  to DSH's `session/event` stream for `team/task` revisions and compaction summaries,
  so the vendored `agent_handoff_emitter.py` and `postcompact_archive.py` finally run.
  `PreCompact` is declared unsupported (its `custom_instructions` output has no DSH
  rendering seam) and the doctor prints the warning; `ui.compact.instructions` is no
  longer claimed.
- The DSH adapter's declared tier drops from the overstated T3 to T2: T3 requires
  `event.compact.pre`, which this platform cannot honestly provide. `pact doctor` no
  longer calls an emitter-less hook "run": it derives applicability and an
  `event_coverage` table from the same declaration the tests assert, and a registration
  that loses its emitter fails the doctor instead of silently never firing.
- New `pact_task_metadata` tool and a write-through task mirror: every shared-board
  revision is mirrored to `{CLAUDE_CONFIG_DIR}/tasks/{team}/{id}.json` (atomic write,
  metadata preserved verbatim), giving PACT's teachback/handoff/variety/intentional-wait
  metadata a real substrate for the vendored readers (the write-time task-gate
  vocabulary translation is a known gap: G-36). The mirror is the transition ledger: each observed
  completion transition dispatches `TaskCompleted` once, and a handoff stored or revised
  after completion dispatches again (the vendored emitter's content-keyed marker keeps
  identical content from duplicating). A crash or a failed hook dispatch between the mirror
  claim and the emit is reconciled at the next lead activation, so the durability claim is
  duplicate-safe at-most-once per session, not exactly-once (roadmap G-34).
- Memory chain end to end: the bridge exports its state root into the host environment
  at activation, so agent shells and hook children agree on `CLAUDE_CONFIG_DIR` and the
  harvest resolves the session journal (it previously composed an empty `~/.claude` path
  and returned zero events). Proven by `tools/memory-lane.sh`, a keyless throwaway lane
  that runs the real DSH runtime, bridge, vendored hooks, harvest scripts, memory DB and
  Working Memory file with a scripted model: 21/21 checks cover HANDOFF -> mirrored task
  file -> exactly one `agent_handoff` in the lead journal -> harvest -> pact-memory row
  -> Working Memory sync, plus `session_end{source:wrap-up}` and `session_consolidated`.
  The lane runs in CI as `.github/workflows/memory-lane.yml`.
- Docs: `docs/platforms/dsh.md` describes event coverage, the T2 tier, the metadata
  channel and the memory chain; `docs/roadmap.md` records P1 closure and the gaps found
  while closing it (G-29..G-35). Test suites: 397 Python (1 skipped), 100 Node.


### Follow-up parity fix (PR #6)

- DSH task-tool arguments now reach the vendored task gates: `task_id`→`taskId`, `action`→`status` for claim/complete/reopen/delete, with the native field authoritative and the `blocked_by` alias scoped to the actions DSH applies. Proven by a test that runs the real vendored `task_lifecycle_gate` (camelCase fires the advisories, snake_case suppresses) plus an engine-level deny probe that closes the composite-write false deny.
- Event coverage binds every declared hook to the kind it produces; a real declaration mutation fails three tests.
- G-36, G-37 and G-42 closed; G-39, G-40, G-41 and G-43 recorded as the remaining residuals. Platform doc, P2 plan/research and the review record updated.

## v0.1.9 — 2026-11-29

- DSH terminal commands now pass through PACT's Bash gates: terminal_send is
  canonicalised as a Bash call (submitted text becomes the command, a foreground
  result's viewport becomes the stdout shape), so the vendored merge guard, git
  commit check and related hooks evaluate agent-issued terminal commands instead
  of never seeing them. Staged text is not gated, background/promoted sends keep
  the opaque result shape, and user-typed terminal input remains outside the tool
  event path.

## v0.1.8 — 2026-11-29

- DSH child sessions are now classified as teammates by the bridge. A subagent
  session's header carries origin=subagent, but its own runtime can report the
  child as its own subagent-tree root and the child has no parentSession, so the
  structural answers classified every subagent as team lead: it mirrored a spurious
  team and the vendored session_init hook rewrote the managed .claude/CLAUDE.md
  Current Session block with the child's team id. roleOf now checks the header
  marker before the structural paths; unit tests cover the own-root adversarial
  case and assert actor semantics stay teammate, never pact-orchestrator.
- The bridge no longer mirrors DSH subagent sessions into child-named team
  directories: pact_agent.execute already records the real specialist under the
  lead's team, so the child agent/created event is a no-op for team mirrors.
- DSH merge approvals now mint PACT's merge-guard token: the bridge flattens
  ask_user_question answers into the canonical dict keyed by question text
  before building the hook frame, so a selected approving option authorizes the
  exact merge command instead of being refused as an unrecorded approval.
- docs: DSH task-board adaptations are documented (ownership order and the
  shadow-mode no_task_assigned observation, metadata-free teachback/HANDOFF
  transport over send_message, and the managed project-memory seam).

- Upstream automation completes the loop around the pin. The daily release radar
  now records a waiting release as an upstream-bump issue, and for L0/L1 bumps
  it prepares a pull request (pin, surface manifest, corpus baseline, version,
  changelog) that a person still merges and tags. A new on-demand qualify
  workflow runs PACT's own suite at any upstream tag, and PACT_UPSTREAM_TAG
  gives the local runner the same ability.
- PACT's own test frames can become parity cells: tools/upstream_recorder
  records the stdin of every hook invocation the suite makes, pact corpus
  harvest-upstream stores them, and pact conformance --upstream-corpus replays
  them through the direct and bridged paths. The qualify workflow records and
  uploads a corpus when asked.
- The first recorded corpus (131 frames at PACT v4.8.38) is committed under
  harness/corpus/upstream/. Replaying it exposed two harness gaps: the hook shim
  refused frames whose tool name matched no matcher group, and the parity report
  counted failure lines rather than diverged cells. Both are fixed, and the
  contract lane now replays the committed corpus on every push and pull request.
- DSH's team_task_* tools are opt-in per session: the agent-team service hides
  them until the lead selects Team mode, and headless has no toggle. The bridge
  now selects Agent Teams for a PACT lead (config teamTasks, default on), so the
  shared task board reaches the whole subagent tree and PACT's task-based
  vocabulary has a surface. The keyless acceptance lane exercises TaskCreate.
- The bootstrap ritual is proven with a real model too. The model-bootstrap-ritual
  CI job runs the same lane with the scripted provider disabled; the model
  invoked the bootstrap skill, created and updated the task, spawned the
  secretary, and the unmodified marker writer stamped bootstrap-complete.
- The DSH bridge beats PACT's session-start ritual end to end in a keyless
  acceptance lane: a scripted model provider drives the pact-bootstrap skill and
  a pact_agent secretary spawn, the mirrored roster unlocks the unmodified marker
  writer, and dsh exits 0 with PACT-OK. CI runs it as orchestration-bootstrap.
  Along the way the bridge now registers through ctx.inject (services mount
  after plugin load), and the installer pins the interpreter that can import
  pact_harness into the profile patch.
- The DSH bridge now maps PACT's Claude Code vocabulary instead of assuming it:
  command bodies are registered as model-invocable skills, the persona carries a
  tool-name map (TaskCreate, SendMessage, Agent, and the Skill namespace), and
  the bridge mirrors the Claude-shaped team roster PACT's unmodified bootstrap
  marker writer reads. Session ids are stripped of their DSH prefix so PACT mints
  one unique team name per session instead of the same degenerate one. A hook-level
  regression test proves the real marker writer stamps from that mirror.

## v0.1.7: upstream PACT v4.8.39

- Absorbs upstream PACT 4.8.39 (2b3c6688). The surface diff is L0, so this
  is the mechanical part only: pin, surface manifest, corpus baseline and version bump.
- Pre-qualification: verify clean, conformance/parity clean, corpus verdicts unchanged.

## v0.1.6: upstream PACT v4.8.38

- Absorbs upstream PACT v4.8.38 (1befafb3), a feature release. The surface diff
  is L2: two new hook modules (pact_wait.py, shared/wait_target.py), six changed
  gate modules (task_lifecycle_gate, wait_filler_gate, turn_end_gate,
  handoff_schema, hook_infra_classifier, task_utils), and seven changed artifacts.
- The classifier now hashes all 89 hook modules. Before this, a hook body edit was
  invisible to the diff: this release would have been graded L0, which is the one
  grade that releases without review. A changed module is L2, a removed module L3.
- Review: the structural-wait feature is deliberately not registered in hooks.json
  (still 34 registrations), so nothing new needs to run through the decoder. The
  lead launches it through its own Bash background task; DSH's Bash tool carries
  run_in_background and in-session completion notices, so the host contract maps.
  The gate changes are covered by conformance, parity, corpus replay and the
  upstream suite in the contract lane.
- The corpus baseline moved to pact-4.8.38.

## v0.1.5: upstream PACT v4.8.37

- Absorbs upstream PACT v4.8.37 (aa554aec). The surface diff is L3 by the
  classifier for one reason: TeammateIdle's hook now declares a 20-second
  timeout where it had none. The harness honors it. Three protocol/skill prose
  files also changed (L1).
- Everything that can be checked locally stayed green: 34/34 registrations
  exercised, conformance clean, corpus verdicts unchanged, verify reports no
  unclassified environment reads or tool names.
- The corpus baseline was regenerated for the new pin, and pin-dependent tests
  now read the pin of record instead of hardcoding a version, so the next
  upstream bump needs no test edits.

## v0.1.4: first npm release

- The bridge package is published to npm as @pact-harness/dsh, from the release
  lane, through trusted publishing (OIDC). No registry token is stored, and this
  is the path npm recommends as it restricts 2FA-bypass tokens.
- The release lane now has three jobs: verify-and-publish, publish-pypi
  (environment pypi) and publish-npm (environment npm). Both publish jobs are
  gated on repository variables so an ordinary tag release is unaffected.

## v0.1.3: first PyPI release

- pact-harness is published on PyPI through GitHub OIDC trusted publishing: no
  long-lived token is stored, and a version tag publishes to both PyPI and
  GitHub from the release lane.
- Repository hardening: main requires the contract lane (strict) and a pull
  request, force pushes and deletions are blocked, and secret scanning with push
  protection, Dependabot security updates and private vulnerability reporting are
  enabled.
- The bridge package is publish-ready; its npm publication waits on an automation
  token for the @pact-harness scope.

## v0.1.2: license, portable manifest, rewritten history

- The MIT license is now in the repository, and the bridge package declares it
  for npm consumers.
- The committed surface manifest no longer records the machine it was built on.
  `pact upstream inspect --portable` writes a placeholder, and the baseline was regenerated with it.
- Repository history was rewritten so no commit carries a local machine path.
  Commit hashes changed, and the v0.1.1 tag does not exist in the new history;
  this release supersedes it.
- Nightly model lane: an Ubuntu runner installs DSH from npm, installs the bridge
  into a headless profile, and runs a live model turn. First run green: dsh exit
  0, no error events, activation record written.

## v0.1.1: session-start fix and CI hardening

The first release's CI runs found three defects that local runs could not, all
fixed here.

- **A real DSH session aborted at session start** with "message "undefined" is
  already pending". The bridge prefers the host's createUserMessage, which
  assigns each message an id, but that import fails from the linked plugin
  directory, so it fell back to an id-less message; DSH's inbox rejects two
  pending messages sharing an id. The fallback now carries a unique id.
- **The bridged shim resolved its own interpreter** instead of inheriting its
  own, so a hook could report a different Python than a direct invocation.
- **Byte parity shared $HOME between the two runs**, so the first created the
  user-global links the second reported as present. Each path now has its own
  home, and HOME joins the normalised paths.

Also: the release lane publishes assets with the GitHub CLI and leaves existing
assets alone rather than deleting and re-uploading them, and the contract lane
installs upstream's hash-pinned environment rather than guessing at its test
dependencies.

## v0.1.0: first harness release

### Summary

PACT becomes a platform-neutral harness: the Claude Code plugin's own hooks run
unmodified behind a versioned contract, with adapters for DeepSeek Harness and
for any MCP client, plus a measured pipeline for absorbing upstream releases.

### What landed

- `pact.event.v1` and `pact.directive.v1`: hand-validated models, published JSON
  Schemas, and a decoder covering every output shape the 28 vendored modules
  emit.
- A hook runtime with a cold transport and a warm fork transport, driven by a
  capability model that derives tiers T0–T3.
- DeepSeek Harness: a cordis bridge for tool, prompt, agent and session events;
  shadow/enforce policy; the orchestrator persona as a system prompt section; 13
  commands; 21 skills; specialist personas for teammates.
- A portable MCP adapter with advisory tools and a memory backend seam.
- A playbook compiler that resolves plugin-relative references and replaces
  Claude's argument placeholder.
- An upstream pipeline: surface extraction, L0–L4 classification, verification,
  release-distance checking, and a sync script that never commits.
- A conformance suite covering all 34 registrations, plus a byte-parity proof
  (48 cells, stdout and exit code) that gates bridged Claude Code mode: the
  installer rewrites all 34 hook commands to call the harness, and refuses to
  install unless the bridged run is byte-identical to a direct one.
- A corpus verdict matrix (48 cells, 28 hooks) recorded for the pin and replayed
  after an upstream bump, and an upstream suite runner whose 19 macOS-only
  failures are inventoried with reasons rather than hidden.
- An advisory installer for `AGENTS.md` platforms and an MCP client surface whose
  tools say, in their own text, that nothing on that path can enforce a verdict.
- `pact dev link`, `pact hook`, `pact migrate-state`, and a doctor that prints the
  hook-module inventory, a derived applicability table, and the last activation
  record.

### Why

A port would have to re-derive ~90k lines and every implicit contract, and would
be stale within weeks. Treating the hook protocol as the ABI keeps one
implementation, one regression oracle, and an upstream bump that is measured
rather than suffered.
