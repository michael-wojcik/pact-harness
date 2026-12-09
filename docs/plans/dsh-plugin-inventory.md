# DSH builtin plugin inventory — integration seams for the PACT adapter

Status: research deliverable (no product change). Branch `dsh-plugin-inventory`, cut from main `18564f3`.
Evidence base: DeepSeek Harness app `0.2.2-rc.5` (`@deepseek-ai/dsh-desktop-runtime`), read from
`/Applications/DeepSeek Harness.app/Contents/Resources/app.asar`, and the harness repo at `18564f3`.
Plan-mode is excluded from the candidate work by instruction (task-227 verdict: `planMode` service `get`/`set`,
`plan/mode` event + `plan` projection, `exit_plan_mode` review ask — already recorded at
`docs/platforms/unsupported.md` "Plan-tool integration").

## 1. Frame and method

**What "the builtin plugin catalog" means here.** DSH ships 340 `@deepseek-ai/*` packages inside `app.asar`
under `dsh/node_modules/` (21,826 archived files, walked from the asar header). Most are internal libraries or
single-purpose services that a *bundle* mounts; they are not selectable units. The installation's own declared
catalog is the bundle list in `@deepseek-ai/dsh-official-bundles`:

| Declaration | Source | Count |
|---|---|---|
| `PROFILE_TEMPLATES` bundles | `dsh-official-bundles/src/bundles.ts` | 6 unique names across 5 templates |
| `OPTIONAL_BUNDLES` | same file | 16 |
| `ON_DEMAND_BUNDLES` | same file | 2 |
| `RETIRED_BUNDLES` | same file | 2 (absent from the app, by design) |

**Frame statement.** 26 bundle names are declared; **22 are installed** in the app (6 template + 16 optional).
The other **318 `@deepseek-ai` packages are excluded** as internal libraries or bundle-bound plugins, not as a
judgement that they lack value — a bundle that mounts them is the addressable unit, and this document does not
list them individually.

**Bundle → plugin composition** is declared, not guessed: every bundle package carries
`package.json.dsh.bundle.patch`, a cordis patch file whose `insert` rows name each plugin package it mounts
(schema: `dsh-package-manifest/src/types.ts::DshBundleManifest`). `dsh-base` mounts 99 plugin rows; each
optional bundle mounts 1–6.

**Evidence standard for "reachable" (lead ruling Q3).** Source presence is not runtime reachability. A surface
counts as reachable only when **both** hold:

1. its cordis context key is declared in a `declare module '@deepseek-ai/cordis'` block in the owning package
   (the public `Context` augmentation), and
2. the plugin that provides it is mounted in the profile under test.

The bridge resolves optional services through `safeService(ctx, name)` (`adapters/dsh/index.js:202`), which
calls `ctx.get(name)` and returns `undefined` when the service is absent. That function is the concrete
resolver a candidate must be reachable through. Anything I could not test at runtime is marked **UNVERIFIED**.

**Reproduction.** Extract with a header walk (`jsonLen = u32@12`, header JSON at 16, payload at `16+jsonLen`;
entries with `unpacked: true` live in `app.asar.unpacked`). Read `package.json.dsh.bundle.patch` of each
bundle package, then read the patch's `insert` rows and each plugin's `declare module` blocks.

## 2. The declared catalog, classified

Classes: **AI** already integrated · **SC** seam candidate · **PS** unsupported product scope (no plugin seam) ·
**UV** unverified.

| # | Bundle | v | What it provides | Class | Evidence |
|---|---|---|---|---|---|
| 1 | `dsh-base` | 0.2.2-rc.5 | 99 plugin rows: llm, session store/log/projection, tools, sandbox, skills, commands, plan-mode, agent-team, subagent, compaction, goal, PTC | **AI** | bridge consumes 7 services + 10 hook points (§3) |
| 2 | `dsh-web-app` | 0.2.2-rc.5 | browser surface over base: API controllers, client UI, workspace, schedule, office-kit, file references, session-log export | **AI** | runs the bridge; its tools are catalogued |
| 3 | `dsh-acp-app` | 0.2.2-rc.5 | automation-only JSON-RPC stdio profile | **PS** | profile variant; not a plugin seam |
| 4 | `dsh-headless` | 0.2.2-rc.5 | one-shot Agent/Session runner | **PS** | profile variant |
| 5 | `dsh-sdk-app` | 0.2.2-rc.5 | SDK JSON-RPC + office-kit + schedule + workspace + present/ask-user tools | **AI** | its tools are catalogued (`office_*` etc.) |
| 6 | `dsh-sdk-minimal` | 0.2.2-rc.5 | standalone minimal SDK profile | **PS** | profile variant |
| 7 | `dsh-personalized-recommendations` | 0.2.2-rc.5 | action cards, creation recommendations, plugin recommendations | **PS** | UI proposals; no PACT gate artifact |
| 8 | `dsh-cua-bundle` | 0.2.2-rc.5 | `computerUse`, `cuaAccess`, `cua` tool | **SC** C8 | tool catalogued; service unconsumed |
| 9 | `dsh-experimental-session-search` | 0.2.2-rc.5 | `sessionQuery` backend + `session_search`/`session_event_*`/`session_trace` tools | **SC** C3 | tools catalogued; retrieval not wired into PACT skills |
| 10 | `dsh-experimental-ralph-bundle` | 0.2.2-rc.5 | `ralph` tool over `workflow-ptc` | **AI** | `ralph` gated by `native_dispatch` in the catalog |
| 11 | `dsh-experimental-terminal-bundle` | 0.2.2-rc.5 | `terminals` service, `terminal_*`/`user_terminal_*` tools | **SC** C5 | tools catalogued; `terminals` service unused |
| 12 | `dsh-experimental-badge-skill-bundle` | 0.2.2-rc.5 | the `badge` skill (`dsh-skill-badge`) | **PS** | a host skill, not a PACT artifact |
| 13 | `dsh-experimental-session-titles-bundle` | 0.2.2-rc.5 | LLM-refreshed session titles | **PS** | no PACT surface |
| 14 | `dsh-experimental-voice-input-bundle` | 0.2.2-rc.5 | `speechToText` provider registry + UI | **PS** | input modality |
| 15 | `dsh-experimental-cot-translation-bundle` | 0.2.2-rc.5 | `translator` service + reasoning-translation UI | **PS** | display only |
| 16 | `dsh-experimental-auto-review` | 0.2.2-rc.5 | LLM authorization review on `tools/pre-execute` (Auto preset) | **SC** C9 | shares PACT's veto hook |
| 17 | `dsh-experimental-inspector-profile` | 0.2.2-rc.5 | `inspector` CDP hub, session-log/chat inspectors, stats | **PS** | debug/UI; its data source (`sessions`) is base |
| 18 | `dsh-experimental-liveshare` | 0.2.2-rc.5 | `liveshareShares` service, relay sharing, forking | **UV** | relay + opt-in; not probed |
| 19 | `dsh-experimental-plugin-market-bundle` | 0.2.2-rc.5 | `pluginMarket` service, `plugin_market` tool, Discover UI | **SC** C2 | PACT already ships as a bundle (§6.4) |
| 20 | `dsh-experimental-tool-worktree` | 0.2.2-rc.5 | `worktrees` service, `worktree/cleanup` event, `create_worktree` tool | **SC** C6 | tool catalogued; service unused |
| 21 | `dsh-experimental-forge-bundle` | 0.2.2-rc.5 | `forge` + `forgeSession` services, GitHub provider via `gh`, forge UI | **SC** C1 | the peer-review seam |
| 22 | `dsh-deepseek-chat-import` | 0.2.2-rc.5 | `deepseekChatImport` service + import UI | **PS** | session import |
| — | `dsh-subagent-claude-code`, `dsh-subagent-codex` | — | on-demand subagent providers | **UV** | **not installed** in this app; nothing to probe |
| — | `dsh-experimental-schedule-bundle`, `...-agent-team-profile` | — | retired by the installation | n/a | listed in `RETIRED_BUNDLES`; agent-team now in base |

Counts: 22 installed = **4 AI + 7 SC + 10 PS + 1 UV**, plus 2 on-demand UV.

## 3. Surface ledger — what the bridge already consumes

Services the bridge resolves today (`safeService`, 7): `tools`, `commands`, `skills`, `systemPrompt`,
`subagents`, `agentTeams`, `sandboxPolicy`. Events it subscribes (`index.js`): `session/event` :1515,
`tools/pre-execute` :1557, `tools/post-execute` :1604, `agent/pre-step` :1641, `agent/created` :1666,
`agent/turn-stopping` :1849, `agent/status` :1860, `session/disposed` :1877, `subagent/start` :1887,
`subagent/end` :1901.

Declared context keys across the extracted plugin sources and their consumption:

| ctx key | Owner | Consumed | ctx key | Owner | Consumed |
|---|---|---|---|---|---|
| `tools`, `commands`, `skills`, `systemPrompt`, `subagents`, `agentTeams`, `sandboxPolicy` | base/web | **yes** | `forge`, `forgeSession` | forge bundle | no (C1) |
| `sessions` | `dsh-session` | events only | `pluginMarket`, `pluginManager` | market/manager | no (C2) |
| `compaction` | `dsh-compaction` | **no** (C7) | `terminals` | terminal bundle | no (C5) |
| `goals`, `schedule`, `officeKit`, `userQuestions`, `fileReferences` | base/web | tools only | `worktrees` | worktree bundle | no (C6) |
| `planMode` | base | **no by decision** | `computerUse`, `cuaAccess` | cua bundle | no (C8) |
| `messageFeedback`, `sessionLogDownload` | web | no | `inspector`, `deepseekChatImport` | PS | no |
| `subagentModelSelection` | base | **no** (C4) | `speechToText`, `translator`, `liveshareShares` | PS/UV | no |

Declared but unsubscribed events: `forge/providers-changed`, `plugin-manager/*`, `plugin-market/changed`,
`worktree/cleanup`, `goal/changed`, `goal/activation-changed`, `schedule/changed`, `skills/change`,
`commands/change`, `subagent/provider-added`, `subagent/provider-removed`, `user-questions/request`,
`tools/ptc-dispatch-log`, `compaction/summary-error`, `feedback/committed`, `session/created`, `session/flush`.

## 4. Ranked seam candidates

Order = value to PACT ÷ cost. Each row names the **public surface**, the **PACT behavior** it changes, the
**capability** binding (from `python/src/pact_harness/capabilities.py`), a **witness** idea, and risk/effort.

| Rank | Candidate | Public surface | PACT behavior it improves | Capability | Witness | Risk/effort |
|---|---|---|---|---|---|---|
| 1 | **C3 session-search** (#9) | tools `session_search`, `session_event_search/read/trace` (already catalogued, policy `exempt`); `ctx.sessionQuery` backend | secretary / `request-more-context` can retrieve prior-session evidence directly instead of only the vendored memory DB | none (harness-internal retrieval) | a skill/dispatch test asserting the secretary cites a `session_search` hit; no bridge change | low / **S** |
| 2 | **C1 forge** (#21) | `ctx.forge`, `ctx.forgeSession`, event `forge/providers-changed`; GitHub provider runs `gh` | peer-review creates/tracks the change request natively; wrap-up can gate on observed PR state instead of parsing `gh` output | none in the enum — a `native.change_requests` member would need an enum + both adapters | bridge unit test with a fake provider registering on `forge/providers-changed`; assert status read without a shell; doctor row | medium (experimental; GitHub only) / **M** |
| 3 | **C2 plugin market/manager** (#19) | `ctx.pluginMarket`, `ctx.pluginManager`, tools `plugin_market` (:72), `plugin_manager` (:88), `plugin-manager/changed` | PACT is already a bundle (`@pact-harness/dsh` v0.6.1, symlinked in the desktop profile); this makes install/update/state first-class and lets `pact doctor` report the bundle row | none | install/update into a throwaway profile from the bridge; catalog rows for the two tools | medium / **M** |
| 4 | **C4 subagent model routing** | `ctx.subagentModelSelection` (`dsh-tool-subagent/src/model-selection-settings.ts:42`), `list_subagent_models` tool | `pact_agent` can route a specialist to a chosen provider/model/reasoning effort (cheap coders, strong architect) within the host allowlist | none (`native.subagents.named` already claimed) | extend the `pact_agent` schema (`index.js:404`) with `provider/model/reasoning_effort` and assert forwarding + refusal when outside `allowedModels` | low / **S** |
| 5 | **C6 worktrees** | `ctx.worktrees` (`dsh-experimental-worktree/src/index.ts:86`), event `worktree/cleanup`, tool `create_worktree` | `worktree_guard` facts and `/PACT:worktree-setup` could come from the host's worktree registry instead of shell `git` parsing | none | bridge test with a `worktrees` stub; guard test that an edit outside the created worktree is refused on host facts | low / **S** |
| 6 | **C9 auto-review co-existence** (#16) | `tools/pre-execute` waterfall (`dsh-experimental-auto-review/src/index.ts:741`) — same hook as the gate chain | prove ordering and that a PACT denial survives the LLM review; document the token cost on the Auto preset | `control.tool.veto` (already claimed) | extend `adapters/dsh/test/wire.test.js`: two listeners, assert PACT's deny wins and the reviewer sees the same call | low (host-internal semantics) / **S** |
| 7 | **C8 computer use** (#8) | `ctx.computerUse`, `ctx.cuaAccess`, `cua` tool (catalogued, exempt) | gives the conditional QA reviewer a real exploratory lane on UI changes | none | a QA lane runbook + one recorded run; tool already policy-exempt | medium (macOS permissions) / **M** |
| 8 | **C10 transcript** | `ctx.sessions` (base) + `sessionLogDownload` (web) | would bind `native.transcript`, today **unclaimed** — hooks that read a transcript path currently degrade | `native.transcript` | a test that resolves a session's durable log path and a hook reading it | medium — the durable transcript is **not** a documented API; mark reachability **UNVERIFIED** / **M** |
| 9 | **C5 terminals** | `ctx.terminals` (`dsh-terminal/src/index.ts:86`), `terminal_*` tools | the documented unattended-run stall (in-process teammate wake) could be backstopped by a PTY-backed channel; long lanes get a durable runner | none | hard: needs a real unattended run with a lost wake | high effort / **L** |
| 10 | **C7 compaction** (base) | `ctx.compaction` — `CompactionEngine` is abstract and is meant to be replaced ("Load one implementation per context as `ctx.compaction`", `dsh-compaction/src/index.ts:119`) | a delegating engine could inject PACT's pre-compaction reminder, binding the pair now declared unsupported | `event.compact.pre` + `ui.compact.instructions` | a compaction run that carries PACT instructions + a doctor row flipping the declaration | **high** — wraps a host-internal engine, summary prompt is private, and it reopens a ratified decision / **L** |

**Recommendation on C7:** do not pursue. The `CompactionEngine` replacement path is the only mechanism found
that could honestly deliver PreCompact on DSH, but it replaces host policy PACT does not own and reverses the
ratified declare-unsupported ruling. Record it as the known escape hatch, not a candidate to schedule.

## 5. Explicitly not seams (so silence is not read as parity)

- **PS rows** (#3,4,6,7,12,13,14,15,17,22): profile variants, UI/display, input modality, or the debug CDP hub.
  The inspector (#17) is a debugging hub — its session-log UI reads `sessions`, which is base and already
  reachable; the bundle adds no new seam.
- **UV rows**: `dsh-experimental-liveshare` (#18) — relay-based opt-in sharing; reachability of
  `liveshareShares` not probed. The two on-demand subagent providers are **not installed**, so a cross-harness
  dispatch seam (Claude Code / Codex as subagent providers) cannot be evaluated from this app — treated as a
  capability note, not a candidate.

## 6. Findings beyond the seam list

1. **Catalog gap (product).** `plugin_market` and `plugin_manager` are host tools from installed bundles but
   have **no row** in `adapters/dsh/lib/tool-catalog.json` (60 rows). Two live tools are therefore outside the
   catalog's claim; a future gate that matches them would not be policy-classified.
2. **Doc drift.** `docs/platforms/dsh.md:301` says "59 rows"; the catalog now has **60** unique rows. Minor,
   but the doc states the count as fact.
3. **Same-hook co-existence.** `dsh-experimental-auto-review` registers at `tools/pre-execute`, the exact
   waterfall PACT's gates answer on. Neither package documents ordering; this needs a witness (C9) before
   anyone enables the Auto preset with PACT gates.
4. **PACT is already a bundle.** `/Users/mj/.dsh/profiles/desktop/node_modules/@pact-harness/dsh` is a
   symlink to `adapters/dsh` (name `@pact-harness/dsh`, v0.6.1, `dsh.bundle.patch` present, npm public). The
   distribution seam (C2) is therefore an upgrade path, not a redesign.
5. **The `pact` profile is base-only.** `~/.dsh/profiles/pact/package.json` declares only `dsh-base`; the
   running desktop profile enables 18 bundle entries (16 platform bundles + `dsh-ce` + `@pact-harness/dsh`).
   The catalog's `observed.profile: "pact"` therefore describes a profile that does not carry the optional
   bundles whose tools it catalogues — check this before trusting `availability: live` on an optional-bundle row.

## 6a. P6 re-stamp — findings 1–5 and the capture correction (2026-12-05)

Milestone P6 closes or corrects the §6 findings. This note records the verdict per
finding rather than rewriting the research record.

1. **Catalog gap — closed before P6.** `plugin_market` and `plugin_manager` now have
   catalog rows (`availability: packaged`, `policy: exempt` with a reason). P6 adds
   `pluginMarket`/`pluginManager` to the activation record's `services` probe and a
   doctor `bundles` row that reports mounted vs declared-not-mounted; the bridge
   still never invokes either tool (bound by `python/tests/test_dsh_adapter.py`).
2. **Doc drift — closed.** `docs/platforms/dsh.md` no longer states a stale count: it
   states 64 rows (51 live, 9 packaged, 4 bridge) over the 52-name PTC bindings
   snapshot, with provenance.
3. **Same-hook co-existence — witnessed.** `adapters/dsh/test/c9_coexistence.test.js`
   (W-C9-1) covers the reviewer-prepend ordering, PACT's deny surviving a reviewer
   allow, `--approval-policy never` short-circuiting before the bridge, the
   reviewer's rejected ask, and the root `run_code` exemption. Class A synthetic
   witness; the real-runtime ordering remains a host-lane (class B/C) run.
4. **PACT is already a bundle — unchanged and confirmed.** The desktop profile still
   symlinks `@pact-harness/dsh` to `adapters/dsh`; the distribution seam remains an
   upgrade path, not a redesign.
5. **The `pact` profile is base-only — corrected by provenance, not by argument.**
   The catalog's `observed` block now records the composition explicitly:
   `captureScope: "sdk-bindings"` (the committed snapshot is the PTC SDK-binding
   list) and `agentPreset: null` — it is not an observation of "the pact profile". A
   `live` row can no longer be inferred from a profile-scoped observation; a live
   re-stamp requires a recorded agent-scope capture.

**Capture correction (design §8-C1).** The lane's P3 activation record contains
`exit_plan_mode` because the headless profile mounts tool plugins at deployment
scope, while the desktop/web composition mounts them through the agent preset. The
P3 record is therefore **not** evidence that the desktop capture is repaired: the
unscoped `captureToolCatalog(ctx)` is structurally blind to preset-scoped tools
regardless of plan-mode state. P6 repairs the capture by reading
`tools.definitions(agent)` at the lead's `agent/created` and by making a supplied
capture win over the global fallback; `adapters/dsh/test/wire.test.js` proves the
agent-scoped set and `scope: "agent"` survive a later record write.

6. **Post-P6 desktop capture (2026-12-08).** The desktop profile now has a real
   agent-scope activation capture (60 names incl. `exit_plan_mode`, sha256
   `ba90840d…`). It is recorded, not used to re-stamp: `exit_plan_mode` stays
   `packaged` by decision, because the capture's composition differs from the
   committed `sdk-bindings` block and is not a superset (`cua` absent, two
   unmapped names). See `docs/review/p7-catalog-capture.md` (G-56).

## 7. Top 3 and next actions

1. **session-search** — cheapest real gain: wire the secretary/context skill to the already-present tools.
2. **forge** — the only host surface that models change requests; the right foundation for peer-review/wrap-up.
3. **plugin market/manager** — makes the existing bundle installable and `doctor`-reportable.

Next actions for the lead: (a) decide whether any candidate enters the roadmap as a gap; (b) if C1 is wanted,
commission a probe of the GitHub provider against a throwaway repo first — the provider shells `gh`, so it is
only as available as the CLI and auth; (c) fold findings 1–2 (catalog gap, doc drift) into the next docs pass.
