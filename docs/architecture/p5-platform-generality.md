# P5 — platform generality and honest docs: implementation design

Status: **merged and released as `v0.6.1`** (PR #14 → `ed84298`, plus the `0.5.1`→`0.6.1` manifest bump on the close branch; review record: `docs/review/p5-platform-generality.md`), 2026-12-03. Design → code map: this doc `428bb82`; G-16 approval mapping `bc05f0c`; G-18 ABI spec + spec-only host + `hook_env` wiring `39b12c6`; G-15/G-17/G-19 `ebfacaf` plus the playbook-notes follow-up `30ef876`; the docs reconciliation `e55456f`; the PACT 4.8.41 sync merge `f37111e` (pin `683212d4`); and the landed-wording flip `ecfc6aa`. Rulings R1–R5 (§11) were accepted as recommended; the P5 architecture-review round reconciled five documentation claims in place — the witness file names, **the deviation that no dedicated `abi-contract` CI job was added** (the existing `contract-and-pin` job runs `pytest python/tests`, so the ABI witnesses run there), the missing W-ABI-5/W-ABI-6 rows in the ABI witness map, the Claude `hook_env` raw→normalized divergence, and the 131-vs-129 prose count — so the code, not the plan, is the record for those five. The sections below are the decision record, not a pending plan.
Inputs: `docs/roadmap.md` D6 and rows G-15..G-19/G-23..G-25 + §11 decision 2; `docs/plan.md` (tiers, install, M4, Phase-E); `docs/progress.md` M2/M5/M6; `docs/latency.md`; `python/src/pact_harness/` (engine, contract, runtime, adapters, playbook, install, capabilities); `adapters/dsh/` (bridge + lib); `python/tests/`; extracted DSH 0.2.2-rc.5 sources (`dsh-tools` contracts/pipeline); `docs/conformance/gate-matrix.json`.

## 0. Decision summary

| # | Decision | Why |
|---|---|---|
| D-P5-1 | **G-18: contract suite, not a second adapter** (roadmap §11 decision 2), delivered as a documented ABI spec + a spec-only fake host in the test suite. | The engine core is already platform-neutral (the specificity map in §1); the suite is the cheap proof, and a second host bridge is a much larger, different deliverable. |
| D-P5-2 | **No milestone split is needed.** The only extraction the map found is a small ABI inconsistency: `engine.evaluate` builds its hook env itself and ignores `adapter.hook_env`, so one ABI call is not load-bearing on the main path. Wire it through (§2.4). | Everything else platform-shaped is at the edges by design (adapter, bridge, installer, CLI, paths) and needs no surgery. If implementation finds a hidden core assumption, the split described in the teachback (suite + tier/docs now, true second adapter later) is the fallback. |
| D-P5-3 | G-16: **map `ask` to DSH correctly** (it is expressible: `PreToolDecision.ask`), with `defer` → normal flow and the deny channel for denials; per-gate tests. | DSH's pre-execute result union carries `ask` and the pipeline runs its approval after policy; the bridge already renders it. No shared-deny fallback is needed for the gates that emit ask; any unmappable gate is declared. |
| D-P5-4 | G-17: **amend the docs/tiers to T0 for generic/MCP**, reconcile the `generic` vs `mcp` adapter id drift, and add a declaration test. | MCP cannot observe the tool loop, so T1 ("platform reports tool activity") is not implementable; the plan's T1 claim is the defect. |
| D-P5-5 | G-15: **prose declaration registry with pinned counts**, not free-form rewriting; install warnings target 0. | Every Claude-only mention is classified (rewrite/declare/remove) and count-pinned so new prose cannot slip in unwarned; rewriting 129 python3 call sites is not a P5-sized change. |
| D-P5-6 | G-19: **support the desktop/GUI profile explicitly** through the block-only installer path (no CLI boot of the Electron profile), with a byte-restore uninstall witness; correct plan.md's "never touches the desktop profile" claim. | The installer is already block-only and reversible; the docs are what makes it unsupported today. |
| D-P5-7 | G-23/24/25 are **docs edits with enumerated lines** plus one new canonical unsupported-surfaces table; no code. | The gaps are honesty gaps. |
| D-P5-8 | A true second host adapter remains a **P6 candidate**, with the suite as its precondition. | D6 accepts the contract suite; shipping both in one milestone is not justified by the evidence. |

## 1. The DSH-specificity map (evidence, first task)

| Layer | Platform references | Verdict |
|---|---|---|
| `engine.py` | none (no DSH/Claude identifier) | neutral; takes `EventV1` + `EngineConfig` + adapter |
| `contract/`, `runtime/{abi,decode,transport,registry,manifest}.py` | none | neutral |
| `runtime/vocabulary.py` | Claude Code's canonical names, **documented as deliberate** ("an adapter's job is to translate its platform's names into it") | neutral-by-contract; the canonical vocabulary is the vendored gates' language, not a platform assumption |
| `runtime/env.py` | `CLAUDE_CONFIG_DIR`/`CLAUDE_PLUGIN_ROOT`/`CLAUDE_PID` derived, `CLAUDE_ENV_FILE`/`CLAUDE_CODE_TASK_LIST_ID` suppressed | neutral-by-contract: the vendored hooks' env is the target; the adapter decides how to derive it |
| `adapters/{dsh,claude_code,portable}.py` | DSH/Claude translation + frame synthesis | per-host by design (the ABI boundary) |
| `cli.py`, `paths.py`, `state_contract.py`, `install/`, `conformance/`, `playbook/` | platform-aware edges (ids, state-compat rows, installer, conformance catalogs, per-platform prose notes) | edges, declared as such |
| `adapters/dsh/` bridge (JS) | the DSH extension points and event taxonomy | per-host glue, **outside the ABI** |
| `adapters/portable.py` | `PortableAdapter(DshAdapter)` — inherits DSH frame synthesis | **not independence**; the reason the suite's fake host must be spec-only |
| `adapters/registry.py` | `detect_adapter({})` returns `generic`, but `get_adapter("generic")` raises `NotImplementedAdapterError` and the shipped id is `mcp` | id drift to reconcile (G-17): on a host with no DSH/Claude markers, doctor would report the platform as unimplemented |

**Conclusion:** the engine/contract/runtime core is platform-neutral by construction; platform specificity sits at the declared edges. No extraction beyond the `hook_env` wiring is needed, so P5 stays one milestone.

## 2. G-18 — the platform-neutral contract suite (core D6)

**2.1 Deliverable: a documented ABI spec + an executable contract suite.**
- **Spec:** new `docs/architecture/abi.md` defining the bridge↔harness contract precisely: `pact.event.v1` (fields, kinds, unknown-field rejection), the four adapter calls (`normalize`, `legacy_stdin`, `hook_env`, `render`) with their inputs/outputs, **the vendored stdin frame contract** (the synthesized frame's required fields `hook_event_name/session_id/cwd/tool_name/tool_input/...`), and the invariant "the engine core imports no adapter module". The frame contract is currently implicit between two adapters — a third party cannot implement `legacy_stdin` from `adapters/base.py` alone, which is the ABI gap this gap is about.
- **Fixture vocabulary:** adapter-neutral fixtures expressed as host-native frames from a fake host whose tool names are **not** Claude's (`shell`, `read_file`, `edit_file`, `delegate`), translated to canonical names by `SpecOnlyAdapter.normalize` — proving the translation job is expressible from the spec.
- **Spec-only adapter:** `python/tests/contract/spec_only_host.py` implements `PlatformAdapter` using only the spec; it imports nothing from `adapters/dsh` or `adapters/claude_code` (enforced by an import-graph test, W-ABI-4). Its `legacy_stdin` and `hook_env` are written from `docs/architecture/abi.md`, not copied.
- **Suite:** `python/tests/contract/test_abi_contract.py` drives the real engine against the real vendored hooks for a kind matrix (`tool.pre`, `tool.post`, `tool.fail`, `prompt.submit`, `session.start`, `turn.stop`, `task.completed`, `agent.spawn.pre`, `compact.post`), asserting: hooks ran (`meta.hook` non-empty), directives match the expected fold, and no DSH module was imported.

**2.2 Witnesses (must bite, not merely pass).**

| W | Where | What it proves |
|---|---|---|
| W-ABI-1 | `test_abi_contract.py` | The spec-only host drives the real engine + vendored hooks end to end for the kind matrix, with a non-Claude native vocabulary. |
| W-ABI-2 | `test_abi_frame_equivalence.py` | For the same neutral `EventV1` fixtures, the spec-only adapter's `legacy_stdin` and `hook_env` outputs are **equal** to the DSH adapter's (frame bytes + env map). This proves the published ABI spec is complete and that the frame is the vendored contract, not a DSH artifact. |
| W-ABI-3 | `test_abi_negative_control.py` | Three reintroductions of DSH-specificity must FAIL: (a) a fake adapter that raises unless `DSH_SESSION_ID` is set; (b) a monkeypatched engine that reads `DSH_PROFILE`; (c) a native frame carrying a DSH-only key, rejected by `EventV1`. The suite runs the same assertions and requires the failure. |
| W-ABI-4 | `test_abi_import_graph.py` | Static import-graph assertion: `engine.py`, `contract/`, `runtime/` import no `pact_harness.adapters.*` module. This is the structural half of "not DSH-specific". |
| W-ABI-5 | `python/tests/test_tier_declarations.py` | `doctor --adapter {mcp,dsh,claude-code} --json` reports T0/T2/T3 respectively, and `capabilities_for()` matches the docs (binds §4). |
| W-ABI-6 | `python/tests/contract/test_abi_contract.py:113-149` (`test_engine_honors_the_adapters_hook_env`) | A spec-only adapter's `hook_env` override is honored by `engine.evaluate` (after the §2.4 wiring), proving all four ABI calls are load-bearing. |

**2.3 CI lane.** No new workflow job was added: the existing `contract-and-pin` job already runs `pytest python/tests -q` (which includes `python/tests/contract/` and its mutation control, W-ABI-3) and the Node suite on every PR, so the ABI contract suite is covered there without a new lane.

**2.4 The one extraction: wire `hook_env`.** `engine.evaluate` currently calls `build_hook_env(...)` directly and never calls `adapter.hook_env` (used only by `pact hook`, `conformance/suite.py`, `conformance/parity.py`). The effective ABI is three calls on the bridge path. Change: construct `AdapterContext` from the engine config and call `resolved_adapter.hook_env(event, context)` — a few lines in `engine.py` — and it makes W-ABI-6 possible. The shipped adapters do not behave identically here, and the design records that: the DSH adapter derives the environment from the normalised event exactly as the engine did, while the Claude Code adapter normalises the raw frame's fields onto the contracted ones (`claude_code.py:271-284`; `docs/architecture/abi.md` §3.3 documents the raw-passthrough case), so a raw frame cannot change `CLAUDE_CODE_SESSION_ID` or `CLAUDE_PROJECT_DIR`. This is the only product-code change the P5 design requires; if the lead prefers design-only-forever for P5, the alternative is to declare `hook_env` conformance-only in the spec and weaken W-ABI-6 to the CLI path — not recommended, because the ABI would then misdescribe its own main path.

**2.5 Honest limit (declared, not hidden).** The suite proves the **harness-side ABI**: the declared event envelope, the adapter protocol, and the engine's independence. It does not prove any host's *bridge*; a bridge is per-host glue outside the ABI by design (`adapters/dsh/` is the DSH one). `docs/architecture/abi.md` and `docs/platforms/dsh.md` must state this so D6 is not overread; the true second adapter remains P6.

## 3. G-16 — approvals: map, then test per gate

**Facts.** DSH's pre-execute result union includes `{kind:'ask', reason?, displayReason?}` and the pipeline resolves approval after policy (`dsh-tools/src/contracts.ts:376-379`, `pipeline.ts:442-466`). The bridge already renders an ask directive as `{kind:'ask'}` (`adapters/dsh/lib/decisions.js:142-185`), and the decoder maps `permissionDecision` `ask` → `Directive.ask` and `defer` → `allow` (normal flow continues; `runtime/decode.py:147-154`). Of the 14 gate-matrix rows: 2 are enforced (**merge_guard_pre**, **git_commit_check**, `control: deny`); 11 are shadow with their own input-parity blockers (P2 rules, G-39/G-40/G-41); **task_claim_gate** never denies. Only **bootstrap_gate** emits an explicit `ask` (degraded-mode outbound tools, `hooks/bootstrap_gate.py:248-260`) and `defer` (read-only).

**Design: directive → DSH surface table, with per-gate witnesses.**

| PACT directive | DSH rendering | Test |
|---|---|---|
| deny | `{kind:'deny', reason}` | W-APR-1: `approval.test.js` drives per-gate synthetic deny directives through `decidePre` and the sinks and asserts the bridge returns `{kind:'deny'}`; the generic `permissionDecision:"deny"` decode is covered by `python/tests/test_decode.py`, not a per-gate round-trip |
| ask | `{kind:'ask', reason}` | W-APR-2: `approval.test.js` drives synthetic tagged directives and proves the ask renders and is never downgraded to allow/deny. The Python decode path emits a gate-less ask (`runtime/decode.py:151-152`) and the fold drops asks when a refusal is present, so no per-gate decode→`decidePre` round-trip is claimed; the evidence is the render/never-downgrade behavior, backed by the bridge tests. |
| defer | `{kind:'allow'}` (DSH's own approval policy runs after pre-execute) | W-APR-2: the read-only `defer→allow` mapping is covered by `python/tests/test_decode.py:86-99` (`test_defer_allows_and_surfaces_the_reason`) |
| block | `{kind:'block', feedback}` (turn/stop sinks, already implemented) | existing conformance; add one fixture per block gate |
| inject/notify | additive contexts/notices (already implemented) | existing conformance |

The matrix gains witness references for the approval rows (`docs/conformance/gate-matrix.json` `witness` arrays) — no schema change. Any gate that later emits ask but whose directive cannot be represented must be declared in the unsupported table (§7.3); today none is. The shadow gates stay shadow for their **own** blockers (P2 input parity, G-39/40/41), not because approval is unmappable — the design states this explicitly so G-16 is not credited with enforcement it does not have.

## 4. G-17 — tier honesty for generic/MCP

**Facts.** `docs/plan.md:389-397` declares generic/MCP **T1** ("no veto … doctor says so"), `plan.md:510` makes M4's exit "doctor reports T1", but `adapters/portable.py` sets `CapabilitySet()` (T0 by construction) and `doctor --adapter mcp` prints **T0**. `detect_adapter({})` returns `generic`, but `get_adapter("generic")` raises `NotImplementedAdapterError` while the shipped id is `mcp` — on a host with no DSH/Claude markers, `pact doctor` reports the platform as unimplemented even though the adapter ships (the exact drift to reconcile).

**Decision: amend to T0 (recommended) and reconcile the id.** T1 requires the platform to report tool activity; MCP is a client the model calls and cannot observe the tool loop, so T1 is not implementable without a new platform channel — declaring it T1 would be exactly the dishonesty D6 forbids. Changes: `docs/plan.md` §5c and M4 → T0 with the reason; a short `docs/platforms/mcp.md` statement (already T0 in spirit — verify); `adapters/registry.py` alias `generic` → `mcp` (or drop the id) so doctor/capabilities never disagree; and **W-TIER-1**: a declaration test asserting `capabilities_for("mcp")` has none of `{CONTROL_TOOL_VETO, CONTROL_TOOL_ASK, CONTROL_TURN_BLOCK}`, derives T0, and that the docs' declared tier equals the derived tier for every adapter. No T1 code.

## 5. G-15 — playbook prose declarations (install warnings → 0)

**Facts.** `playbook/compile.py` rewrites paths/placeholders and **deliberately does not rewrite** ToolSearch prose; it counts `ToolSearch` (`compile.py:149`) and direct `python3` calls, then emits two warnings (`compile.py:244-250`). The installer prints each as a `playbook warning:` note (`install/dsh.py:231-233`). Current counts: **15 ToolSearch mentions, 135 direct python3 invocations** across personas and commands (131 at PACT 4.8.41; the design's earlier 129 was the legacy command-only scope; 4.8.42 adds four command invocations).

**Design: a declaration registry with pinned counts.** New table (in `compile.py` or a sibling `playbook/prose_declarations.py`) keyed by (platform, pattern, expected_count, disposition, rationale):
- `ToolSearch` (DSH, 15): disposition **declare** with the platform-note override (all tools are loaded here) — no sentence surgery that could break meaning.
- `python3` (DSH, 135 at 4.8.42; 131 at 4.8.41; 129 was the legacy command-only scope): disposition **declare** ("absolute paths resolve; harness verbs are preferable") with a follow-up ledger for the highest-value rewrites; not a P5 sentence-rewrite project.
- Any occurrence not matching a declaration → the existing warning fires; a declaration whose count drifts → the build fails (so new prose cannot hide).
**W-PROSE-1:** `compile_playbook(platform="dsh")` returns **zero warnings** and the declared counts match the artifacts; **W-PROSE-2:** the install path emits no `playbook warning:` note for dsh (`test_install_dsh` extension). The warnings mechanism stays for undeclared prose.

## 6. G-19 — a supported GUI/desktop-profile install

**Facts.** `docs/plan.md:387` says the installer writes a profile (default `pact`) and "never touches the `desktop` profile — it is Electron-managed and cannot be CLI-booted" (repeated at `:490`), yet the live session's profile **is** `desktop` with the bridge installed. The installer itself is already block-only and reversible: it patches `cordis.patch.yml` via `apply_managed_block` (`install/modes.py:299-311`) and `uninstall_dsh` strips only its block + the generated playbook (`install/dsh.py:417-460`).

**Design: make the GUI profile a supported target with the right mechanics.**
- **Path:** `pact install dsh --profile desktop --no-base-profile` (the profile exists; never materialise a template for it and never invoke a CLI boot of the Electron profile). The installer patches the profile's `cordis.patch.yml`, writes `pact-playbook.json`, and leaves bundle registration to the app's plugin manager when `dsh plugin add` cannot target an Electron profile; the quickstart says "restart the app" instead of booting the profile.
- **Uninstall:** `pact uninstall dsh --profile desktop` removes the block and playbook; bundle removal is the app's or the CLI's, reported as a note.
- **W-GUI-1:** a Python test copies a representative GUI profile (pre-existing `cordis.patch.yml` rows, unrelated files) into a temp `DSH_HOME`, runs install with the desktop flags, asserts the managed block is appended and **every other byte is unchanged**, then uninstalls and asserts **byte-identical restoration** (the block-only contract).
- **W-GUI-2:** the install notes for the desktop profile contain the restart instruction and no `playbook warning`.
- **Docs:** correct `plan.md:387/490`, add the GUI quickstart + uninstall to `docs/platforms/dsh.md` and the README install section.
Ruling R3: if the lead prefers to keep the GUI profile out of scope, the alternative is to declare it explicitly unsupported (and remove the claim-conflict); the evidence says supporting it is a small, reversible step.

## 7. G-23 / G-24 / G-25 — docs reconciliation

**7.1 G-23 (progress.md is stale).** Enumerated edits: `docs/progress.md:77-97` "pin now follows upstream's latest, 4.8.39" → 4.8.41 and the corpus baseline sentence → `pact-4.8.41.json`; the M6/release section listing only v0.1.6/v0.1.7 (`:103+`, `:112`) → the v0.2.0..v0.5.1 line (or a pointer to the roadmap session log, which is canonical); `:161` The DSH evidence line that ends "reaching MISSING_CREDENTIAL and then AUTH" → the current keyless + real-model + lane proofs (memory-lane, state-contract, lifecycle, durability); `:209` "the pin is now PACT v4.8.39" → 4.8.41. M2's header is already complete — verify, do not rewrite.
**7.2 G-24 (latency.md omissions).** Two explicit declarations: (a) `docs/plan.md:514`'s Phase-E "pre-warm the interpreter in a daemon and fork per hook (POSIX only)" is **not committed and not enabled** — the shipped warm worker (`runtime/warm.py`) is the supported transport, and the daemon is an optional future optimization that changes no contract; (b) **L4 upstream changes are handled manually by policy** (roadmap §8: "L2/L3/L4 upstream changes are manual"), with the chain of custody being the radar issue + the sync plan + a human review, never an auto-absorb.
**7.3 G-25 (unsupported surfaces).** New canonical `docs/platforms/unsupported.md` table — Claude-only surfaces and their honest status: statusline, notifications via Claude channels, Telegram (excluded per `plan.md:33`), plan-tool integration, plus the already-declared PreCompact channel; columns: surface, what it is, available-on, what the user sees instead (doctor note / docs pointer), and the capability/event declaration that backs the claim. Linked from `docs/platforms/{dsh,generic,mcp}.md`. **W-DOCS-1:** a docs test asserts every row names a declaration in `capabilities.py` or the event-coverage unsupported table (so the table cannot drift from the code).
**W-DOCS-2:** a link/claim check (the existing docs tests extended) for G-23/G-24 statements that can be tied to a file/line.

## 8. Witness map (gap → command/lane)

| Gap | Witnesses | Lane/command |
|---|---|---|
| G-18 | W-ABI-1..6 | `pytest python/tests/contract -q` (already included in the `contract-and-pin` job's `pytest python/tests -q`) |
| G-16 | W-APR-1, W-APR-2 + per-gate matrix witness refs | Python decode tests + `node --test adapters/dsh/test/` |
| G-17 | W-TIER-1 | `pytest python/tests -q` + `pact doctor --adapter mcp --require-tier T0` |
| G-15 | W-PROSE-1, W-PROSE-2 | `playbook build` warnings assertion + install test |
| G-19 | W-GUI-1, W-GUI-2 | install/uninstall tests (temp `DSH_HOME`) |
| G-23/24/25 | W-DOCS-1, W-DOCS-2 | `pytest python/tests -q` (docs tests) |
| D6 close | the suite + the tier table + the unsupported table | contract lane + doctor + docs |

## 9. Work split (disjoint files)

| Specialist | Scope | Files |
|---|---|---|
| **coder-python-abi** | G-18 suite + spec + engine wiring; G-17 tier/id + tests; G-16 Python decode fixtures | `docs/architecture/abi.md` (new), `python/tests/contract/` (new), `engine.py` (hook_env wiring only), `adapters/registry.py` (id alias only), `python/tests/test_engine.py`, `python/tests/test_dsh_adapter.py` (+ new tests) |
| **coder-bridge** | G-16 JS rendering tests + matrix witness refs | `adapters/dsh/test/` (new approval test), `docs/conformance/gate-matrix.json` (witness arrays only) |
| **coder-python-install** | G-15 declaration registry + tests; G-19 desktop path + tests | `playbook/compile.py` (+ declarations module), `install/dsh.py` (desktop guard/notes), `python/tests/test_playbook*.py`, `test_install_dsh.py` |
| **docs owner** | G-23/24/25 + the doc edits produced by G-17/G-19/G-18 | `docs/progress.md`, `docs/latency.md`, `docs/platforms/unsupported.md` (new), `docs/platforms/{dsh,generic,mcp}.md`, `docs/plan.md`, `docs/architecture/abi.md` (joint with ABI coder) |
| **test-engineer** | independent verification: red-before-green for W-ABI-3/W-GUI-1/W-PROSE-1, lane runs, no coder-only proof | the new suites + CI jobs |
| **lead** | rulings R1–R5, merge, release | — |

No vendor edits. `docs/roadmap.md` and `CHANGELOG.md` stay lead-owned at close.

## 10. Sequencing and risks

**Sequence:** A — ABI spec + spec-only host + W-ABI-1/2/4 + engine `hook_env` wiring (the core; everything else can follow). B — G-16 tests + G-17 tier/id changes (small, parallel with A's tail). C — G-15 declarations and G-19 desktop path in parallel (different files). D — docs (G-23/24/25 + the edits B/C produce) last, against the final text. E — independent verification and the new CI lanes, then review and release (v0.6.0, D1-D8 close).

| Risk | Mitigation |
|---|---|
| The contract suite is a tautology (same designer, DSH-shaped fixtures) | Spec-only adapter written from the published spec; frame/env equivalence (W-ABI-2) rather than a hand-written fake frame; a **negative control that must fail** three ways (W-ABI-3); import-graph check (W-ABI-4) |
| `ask` is expressible in the type union but the live pipeline behavior differs | W-APR-2 proves the rendering; an optional live GUI approval check in the DSH lane; if the live check fails, the fallback is the lead-approved shared deny channel for that gate |
| Touching a user's GUI profile | Block-only patch (already), byte-identical restore witness (W-GUI-1), restart-instruction note, no template materialisation / no CLI boot of the Electron profile |
| Declarations hide prose regressions | Every declaration is count-pinned; a drift fails the build; undeclared occurrences still warn |
| Tier/docs drift returns | W-TIER-1 binds docs to `capabilities.py`; W-DOCS-1 binds the unsupported table to declarations |
| Docs churn invalidates other doc references | Docs phase last; the link/claim test (W-DOCS-2); roadmap/CHANGELOG written by the lead |

## 11. Rulings needed

| # | Question | Recommended |
|---|---|---|
| R1 | Is the `engine.evaluate` → `adapter.hook_env` wiring in scope (the one product-code change) so all four ABI calls are load-bearing? | **Yes** — otherwise the ABI spec would misdescribe the engine's own path; it is behavior-identical on the engine path after the Claude adapter normalization. |
| R2 | G-17: amend generic/MCP to **T0** and reconcile the `generic`/`mcp` id (recommended) vs attempt a T1 implementation? | **Amend** — MCP cannot observe the tool loop, so T1 would require a new platform channel, outside P5. |
| R3 | G-19: support the desktop/GUI profile via the block-only path + restart instruction (recommended) vs declare it unsupported and remove the conflicting claim? | **Support** — the installer is already reversible; the docs are the defect. |
| R4 | G-15: declaration registry with pinned counts (recommended) vs rewriting the ToolSearch/python3 prose? | **Declarations** — rewriting 135 call sites is not P5-sized and risks meaning drift; the registry keeps honesty and leaves a rewrite ledger. |
| R5 | A true second host adapter as a **P6 candidate** (recommended) with the suite as its precondition? | **Yes** — D6's contract route is satisfied; the suite tells a future adapter exactly what to implement. |

2026-12-12 note: the recorded directory-form command was valid on Node 20; Node 24 requires the explicit glob (node --test test/*.test.js), which also executed any non-test file under test/ — see PR #56.
