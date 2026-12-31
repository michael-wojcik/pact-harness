# Architecture: Absorb upstream PACT v4.9.12 — contracts, dispositions, pin governance, and CODE partition

Status: ARCHITECT-phase design specification for feature `absorb-upstream-v4.9.12` (`v4.9.9` `c56c722b` → `v4.9.12` `1e25abdf`).  
Worktree: `/home/ubuntu/projects/pact-harness/.worktrees/absorb-upstream-v4-9-12` (branch `absorb-upstream-v4-9-12`).  
Base `HEAD` at design time: `f2194a3cf20a7308110484b82a781b59ccd15c8c` (`v0.13.1`, PR #73).  
Vendored PACT at design time: **v4.9.9 (`c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9`)**. The pin has **not** been moved during ARCHITECT.  
Product code, tests, manifests, `vendor/pact-plugin`, and frozen review archives are completely untouched by this phase.

Inputs:
- `docs/preparation/absorb-v4.9.12-upstream-delta.md` (`prep-upstream`) — commit-by-commit delta (`v4.9.10` #1769, `v4.9.11` #1760, `v4.9.12` #1775), cross-adapter impact, scratch `v4.9.12` probes, decision register `D-01`..`D-16`.
- `docs/preparation/absorb-v4.9.12-harness-surface.md` (`prep-harness`) — intake conventions, living vs frozen pin inventory, post-`v0.12.0` PR-gate contract, fresh `f2194a3` multi-runtime baselines, ordered verification matrix.
- Precedent architecture record: `docs/architecture/absorb-upstream-v4.9.9.md`.
- Direct read-only ARCHITECT source verification on `f2194a3` and `git -C vendor/pact-plugin show v4.9.12:...` (including full 3-step no-touch pin grep sweep across `python/tests/`, `adapters/dsh/test/`, and `adapters/kimi-code/tests/`, SHA-256 verification of all 9 `PINNED_EXPECTED_SHA256` hook files at `v4.9.12`, `git show f2194a3`, and `tools/release_lane.py` `check_pr` inspection).

Scope rule: this document freezes every implementable and testable contract for CODE, concurrent `pact-auditor`, and TEST. Nothing here claims post-change execution; every contract carries an explicit deterministic or runtime witness to execute after `U0` moves the pin.

---

## 0. Executive Summary

Absorbing PACT `v4.9.9` → `v4.9.12` (`L2`, 21 classified manifest diffs: 3 string/constant-only hook edits + 18 markdown artifact edits; **zero** `hooks/hooks.json` or `hooks/shared/*` diffs; plus a 347 KB unmanifested rewrite of `scripts/review_scratch.py`) requires **five concrete harness fixes**, **living pin/matrix/doc reconciliation without disturbing frozen R38 or PR #65 history**, and an **isolated final `v0.13.2` PR-readiness commit** so `.github/workflows/contract.yml`'s `tools/release_lane.py check-pr` gate passes locally and in PR CI.

| Contract | Seam | Finding (source-verified) | Frozen Architectural Ruling | Owner Unit |
|---|---|---|---|---|
| **C1** | Core Python decode & Kimi renderer (`D-01`, `D-04`) | `v4.9.12` `wait_filler_gate._TIER3_REASON` grew from `2,115` → **`4,762–4,806+` chars** and silently truncates at `4,000` in `runtime/decode.py::DENY_REASON_MAX_CHARS` (dropping `schedule_wakeup`, `"never delivery evidence"`, recurring `CronCreate`, `own_write`, `other`) and independently in Kimi `pact_kimi/{render.py:185,identity.py:67,558}`. | Raise `DENY_REASON_MAX_CHARS = 8000` in `runtime/decode.py` (G-66 policy; inherited automatically by `_antigravity_config.py`, `antigravity_bridge.py`, DSH `decidePre`, and MCP) **and** raise Kimi `render.py` (`MAX_REFUSAL_CHARS = 8000`) + `identity.py` (`MAX_DEFERRED_REASON_CHARS = 8000`). Keep `BLOCK_REASON_MAX_CHARS = 4000`, DSH `ADVISORY_TEXT_MAX_CHARS = 4000`, and Kimi `board_worker.py:58` unchanged. | **U1** (Python/AGY) + **U3** (Kimi) + **U2** (DSH witness) |
| **C2** | Playbook prose declarations (`D-02`) | `#1769` added `+1` `ToolSearch` in `agents/pact-orchestrator.md` (`15 → 16`); `python3` stays `135`. Scratch `compile_playbook()` emits drift warnings on both `dsh` and `antigravity`. | Update `ToolSearch` `expected_count` from `15 → 16` for both `dsh` and `antigravity` in `playbook/prose_declarations.py` (+ rationale note); update **both** `test_prose_declarations.py:124-128` (`16 → 17` drift probe) **and** `test_antigravity_adapter.py:345` (`{"ToolSearch": 16, "python3": 135}`). Leave `kimi-code` undeclared-warning behavior unchanged (Kimi uses static checked-in assets). | **U1** |
| **C3** | Kimi Code static host tree (`D-03`, `D-05`) | `adapters/kimi-code/` ships checked-in `scripts/review_scratch.py` (`58,998` B, `v4.9.9`) and 84 adapted behavioral markdown files enforcing Kimi's `serial-identity` single-specialist invariant (`identity.py:189-204`, `test_assets.py:80-296`). | Sync `adapters/kimi-code/scripts/review_scratch.py` byte-identically to `v4.9.12` (`406,308` B). Selectively adapt exactly **6** Kimi markdown sources + **5** byte-identical flat skill mirrors (11 files total: #1760 into `{commands,skills}/{pause,refresh,peer-review,wrap-up}.md`, plus Kimi-safe #1775 into `agents/pact-secretary.md`, `{commands,skills}/wrap-up.md`, `{commands,skills}/comPACT.md`). **Reject** all parallel-spawn / REPL+Poll cron / raw-task-JSON prose across the remaining 12 upstream-changed markdown files. | **U3** |
| **C4** | DSH `pact_agent` vs #1775 `run_in_background` (`D-06`) | `pact_agent` (`adapters/dsh/index.js:458-480`) has `additionalProperties: false` and no `run_in_background` property; `_PLATFORM_NOTES["dsh"]` is byte-exact snapshot-pinned across 11 tests in `test_playbook_dsh_notes.py`. | **Stay strictly fail-closed** (lead-confirmed): keep `pact_agent`'s `additionalProperties: false` schema unchanged (do **not** add an ignored `run_in_background` property), keep `_PLATFORM_NOTES["dsh"]` byte-exact untouched, and add an explicit omission note in `DSH_NAMING_NOTES` (`adapters/dsh/index.js:52-70`) instructing models to omit `run_in_background` per upstream's schema rule. | **U2** |
| **C5** | Antigravity Tier T2 notes & packaging (`D-08`, `D-09`, `D-11`) | `agy 1.6.1` `invoke_subagent` has no `run_in_background`; `scripts/` stays unbundled (`{plugin_root}` global / `${PACT_PLUGIN_ROOT}` workspace); exact same 11 skills wrap (`<= 24,000` B); `rules/AGENTS.md` is 6,121 / 6,671 B; zero new broken markdown anchors. | Add a 1-sentence `invoke_subagent` `run_in_background`-omission clarification inside `antigravity_platform_notes()` (`compile.py`) while preserving `(PACT v4.9.9)` / `(PACT v4.9.5)` provenance headings, `agy 1.6.1`, `references/full-skill.md` count (2), and `_PLATFORM_NOTES["dsh"]` untouched. Keep `scripts/` unbundled (D-08) and `antigravity-parity-matrix.json` `host.cliVersion: "1.6.1"` untouched. | **U1** (notes/tests) + **U4** (matrix/docs) |
| **C6** | Living vs frozen pins, `PINNED_EXPECTED_SHA256`, `P8_COLLECTED` (`D-15`, `prep-harness`) | All 9 `PINNED_EXPECTED_SHA256` hook files in `boundaries.py:58-68` are **0/9 changed** at `v4.9.12` (verified). R38 archive bytes are SHA-256 pinned (`_verify_pinned_archived_r38_bytes`). PR #65 `test_docs_claims.py:5186-5187` requires `"PACT v4.9.9"` and `"c56c722b"` in 6 files including `README.md` and `docs/roadmap.md`. `docs/progress.md` regex requires every `harness/corpus/pact-*.json` path to equal `pin.pact_version`. | **Never** re-emit or modify `docs/review/dsh-parity-remediation-2026-12-17/**` or closure mirrors. **Never** modify `boundaries.py` (`0/9` unchanged). Update living matrices, docs, `test_parity_evidence.py:1679`, living `test_docs_claims.py` pins, and `P8_COLLECTED` + `docs/review/p8-evidence-ledger.md` §7 in **U4** after U1–U3 land, preserving historical `v4.9.9`/`c56c722b` PR #65 clauses and `P8_SKIP_INVENTORY == 119` (Zero-New-Skip-Site Invariant). | **U4** |
| **C7** | Isolated `v0.13.2` PR-readiness commit (lead policy, `contract.yml`) | Post-`v0.12.0` `contract.yml:48-55` runs `tools/release_lane.py check-pr`, failing closed on any PR targeting `main` whose manifests remain at `0.13.1`. | Execute a dedicated, isolated final CODE commit (**U5**, after U4) touching **only** the 5 PR #73 release-prep files: `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `adapters/dsh/package.json` (`0.13.2`), `CHANGELOG.md` (`## v0.13.2: ...` with exact **Preparation status** disclaimer — prepared candidate only, not tagged/released/published/merged), and `python/tests/test_docs_claims.py:5353`. | **U5** |

Core non-negotiable invariants binding every unit:
1. **Never patch `vendor/pact-plugin`** — all behavioral fixes land strictly in `pact-harness` seams.
2. **Never modify frozen R38 archive bytes** (`docs/review/dsh-parity-remediation-2026-12-17/**` and `docs/review/dsh-behavioral-parity-remediation-closure.{md,json}`).
3. **Zero-New-Skip-Site Invariant**: never add a `pytest.skip`, `pytest.mark.skip`, `pytest.mark.skipif`, or `pytest.mark.xfail` call under `python/tests/` (`P8_SKIP_INVENTORY == 119`, `P8_SKIP_REGISTRY == 1`, `xfail_sites == ()`).

---

## 1. System Context & Affected Seams

```
                         vendor/pact-plugin (v4.9.12 / 1e25abdf, UNMODIFIED)
                         ├── hooks/{session_init,task_lifecycle_gate,wait_filler_gate}.py
                         ├── scripts/review_scratch.py (406,308 B; new `sweep`, exit 5)
                         └── 18 updated markdown artifacts (#1769, #1760, #1775)
                                          │
          ┌───────────────────────────────┼───────────────────────────────┐
          ▼                               ▼                               ▼
   [Core Python Runtime]           [DSH Node Bridge]               [Kimi Code Static Tree]
   • runtime/decode.py (C1)        • adapters/dsh/index.js (C4)    • pact_kimi/render.py (C1/C3)
     DENY_REASON_MAX_CHARS=8000      DSH_NAMING_NOTES (omit flag)  • pact_kimi/identity.py (C1/C3)
     ├──▶ _antigravity_config.py     pact_agent strict schema      • scripts/review_scratch.py (C3)
     ├──▶ antigravity_bridge.py    • lib/decisions.js (inherits)   • 6 cmd/agent + 5 skill md (C3)
     ├──▶ DSH HarnessWorker        • _PLATFORM_NOTES["dsh"]          (serial-identity preserved)
     └──▶ MCP portable adapter       (BYTE-EXACT UNTOUCHED)
   • playbook/prose_declarations.py (C2: ToolSearch 15→16 dsh+agy)
   • playbook/compile.py (C5: antigravity_platform_notes() only)
          │                               │                               │
          └───────────────────────────────┼───────────────────────────────┘
                                          ▼
                   [Conformance, Living Docs & Release Control Plane]
                   • U4: antigravity/kimi parity matrices, living docs,
                         test_parity_evidence.py:1679, living test_docs_claims.py,
                         P8_COLLECTED + p8-evidence-ledger.md §7
                   • U5: isolated v0.13.2 PR-readiness (3 manifests, CHANGELOG.md,
                         test_docs_claims.py:5353) → tools/release_lane.py check-pr
```

Unchanged architectural layers (verified):
- `hooks/hooks.json` (13 events, 35 registrations, 29 modules, 4 async) and `hooks/shared/*`: **zero diff** between `v4.9.9` and `v4.9.12`.
- `state_contract.py` & `docs/state-contract.md`: **zero** new paths under `PACT_HOME` or `~/.claude` (`review_scratch.py` writes exclusively under `${TMPDIR:-/tmp}/pact-review-<8hex>`).
- `conformance/coverage.py` & `docs/platforms/unsupported.md`: **zero** new capabilities, events, or tool matchers; 5-adapter alignment (`antigravity`, `claude-code`, `dsh`, `kimi-code`, `mcp`) holds intact.
- `mcp/board.py:_validate_wait`: accepts arbitrary non-empty `reason` strings (both `awaiting_lead_takeover` and `awaiting_coder_output` pass cleanly).
- `install/claude_code.py`: `shutil.copytree()` copies updated hooks, 406 KB `review_scratch.py`, and all 18 markdown files verbatim; `conformance --parity` already verified 53/53 green on scratch `v4.9.12`.

---

## 2. Complete Decision Register Rulings (`D-01`..`D-16` + `prep-harness` Surfaces)

Vocabulary: **FIX** = product code/asset/note change; **VERIFY-ONLY** = no product change, witness required; **WAIVE-INERT** = upstream mechanism cannot fire on non-Claude hosts, documented; **DEFER** = explicit non-blocking follow-up; **DOCS/PINS** = living matrix/doc/test-pin update; **RELEASE-PREP** = isolated `v0.13.2` PR-gate unit.

| ID | Disposition | Unit | Frozen Ruling & Concrete Witness |
|---|---|---|---|
| **D-01** | **FIX (C1)** | **U1** (+ **U2** DSH witness) | Raise `DENY_REASON_MAX_CHARS = 8000` in `python/src/pact_harness/runtime/decode.py:88` (updating G-66 comment lines 84–88 to record `v4.9.12` `wait_filler_gate` Tier-3 lead max `4,806` chars alongside `v4.9.9` `2,135`). Automatically inherited by `_antigravity_config.py:797`, `antigravity_bridge.py:1841,1846,1884,2123`, DSH `decidePre`, and MCP. Keep `BLOCK_REASON_MAX_CHARS = 4000` and DSH `ADVISORY_TEXT_MAX_CHARS = 4000` untouched. **Witnesses**: `test_decode.py` + `test_antigravity_adapter.py` (including combined `deny + turn_stop`) + `adapters/dsh/test/v4912_absorption.test.js` (`decidePre`) feeding real `v4.9.12` `wait_filler_gate._TIER3_REASON` (`> 4,700` chars) and asserting zero truncation and intact tail clauses (`schedule_wakeup`, `never delivery evidence`, `CronCreate`, `own_write`, `other`). |
| **D-02** | **FIX (C2)** | **U1** | Update `ToolSearch` `expected_count` from `15 → 16` for both `dsh` and `antigravity` in `python/src/pact_harness/playbook/prose_declarations.py:106,131` (refreshing rationale wording from `"Fifteen"` → `"Sixteen"` and `:154` `PACT 4.9.9` → `PACT 4.9.12`; `python3` stays `135`). Update `test_prose_declarations.py:124-128` (`"ToolSearch " * 17`, `declared 16`, `measured 17`) and `test_antigravity_adapter.py:345` (`{"ToolSearch": 16, "python3": 135}`). Keep `kimi-code` out of `DECLARATIONS` (its 2 undeclared playbook-build warnings are expected because Kimi ships static adapted markdown under `adapters/kimi-code/`). **Witness**: `test_prose_declarations.py`, `test_antigravity_adapter.py`, and temp `playbook build --platform {dsh,antigravity}` reporting `warnings: []`. |
| **D-03** | **FIX (C3)** | **U3** | Copy `vendor/pact-plugin/pact-plugin/scripts/review_scratch.py` (`406,308` B) byte-identically to `adapters/kimi-code/scripts/review_scratch.py`. Adapt #1760 `sweep`/`prune`/10-minute-timeout/retry/root-in-use/aside/rebuild/4-day-notice procedures into `adapters/kimi-code/commands/{pause,refresh,peer-review,wrap-up}.md` and their byte-identical flat mirrors `adapters/kimi-code/skills/{pause,refresh,peer-review,wrap-up}.md`, strictly obeying `test_assets.py` & `test_command_assets.py` forbidden-phrase rules. **Witness**: `adapters/kimi-code/tests/test_assets.py` + `test_command_assets.py` + `review_scratch.py --help` & `sweep --dry-run` smoke in `0700` temp dir. |
| **D-04** | **FIX (C1/C3)** | **U3** | Raise Kimi's independent refusal ceiling from `4000 → 8000` in `adapters/kimi-code/pact_kimi/render.py:185` (`MAX_REFUSAL_CHARS = 8000`) and `adapters/kimi-code/pact_kimi/identity.py:67,558` (`MAX_DEFERRED_REASON_CHARS = 8000`). Keep `adapters/kimi-code/pact_kimi/board_worker.py:58` (`[:4000]`) untouched (exception diagnostics only). **Witness**: new regression tests in `adapters/kimi-code/tests/{test_render.py,test_identity.py}` proving a 5,000-char Tier-3 denial survives `_deny`, shadow notices, and `IdentityStore.defer()` / `_validate_state()` untruncated, while an 8,001-char payload truncates cleanly at 8,000. |
| **D-05** | **FIX (C3)** | **U3** | Strictly preserve Kimi's `serial-identity` single-specialist contract (`identity.py:189-204`, `test_assets.py:125-165,270-296`). **Do NOT** import #1775 parallel/same-message spawns, `run_in_background` templates, concurrent auditor warm-up, or Claude A–H Task-tool recovery into `adapters/kimi-code/`. Selectively adopt ONLY Kimi-safe #1775 improvements in Kimi MCP-board vocabulary across `agents/pact-secretary.md` (turn-2 Orphaned Handoff Recovery deferral + `sync_status`), `{commands,skills}/wrap-up.md` (wait/check once for secretary `sync_status` before `pact_member_remove`), and `{commands,skills}/comPACT.md` (post-commit serial audit coverage check). All other 12 upstream-changed markdown files stay unchanged on Kimi (§3.3). **Witness**: full `adapters/kimi-code/tests/` green (zero forbidden-phrase violations). |
| **D-06** | **FIX (C4)** | **U2** | **Fail-closed ruling (lead-confirmed)**: keep `pact_agent` (`adapters/dsh/index.js:458-480`) `additionalProperties: false` with ONLY `{subagent_type, prompt, name, description}` — do **not** add an ignored `run_in_background` property. Keep `_PLATFORM_NOTES["dsh"]` byte-exact untouched (`test_playbook_dsh_notes.py` 11/11 preserved). Clarify in `DSH_NAMING_NOTES` (`adapters/dsh/index.js:52-70`) that `pact_agent` has no `run_in_background` parameter and models must omit it per upstream's schema rule rather than copying `run_in_background: false`. **Witness**: `adapters/dsh/test/wire.test.js` + `v4912_absorption.test.js` verifying `DSH_NAMING_NOTES` wording and `pact_agent` schema `additionalProperties: false` excluding `run_in_background`. |
| **D-07** | **DEFER** | None (backlog) | Preserve `upstream-surface.v1.json` **schema v1** strictly on `hooks/**/*.py` + markdown artifacts for this pin bump (zero edits to `upstream/inspect.py`). Record adding `pact-plugin/scripts/*.py` hashing + env-scanning to `upstream/inspect.py` (schema v2 or additive field) as an explicit follow-up backlog item so `v4.9.12` absorption avoids schema-churn scope creep. **Witness**: `test_upstream.py` green against regenerated `harness/upstream-surface.v1.json`. |
| **D-08** | **VERIFY-ONLY (C5)** | **U1** | Keep `install/antigravity.py`'s current unbundled `scripts/` design (consistent with `archive_pin.py`, `check_pin_caps.py`, `memory_reachability.py`, and already documented in `docs/platforms/antigravity.md:68-78`). `review_scratch.py` reads neither `CLAUDE_CONFIG_DIR` nor `PACT_HOME`, so no env prefix is required. **Witness**: `test_install_antigravity.py` assertions confirming `pact-pause`, `pact-refresh`, `pact-peer-review`, and `pact-wrap-up` emit `{plugin_root}/scripts/review_scratch.py` (global) and `${PACT_PLUGIN_ROOT}/scripts/review_scratch.py` + `Portable workspace note` (workspace), and that `pact-wrap-up` includes `sweep`. |
| **D-09** | **FIX (C5)** | **U1** | Add a concise 1-sentence `invoke_subagent` `run_in_background`-omission clarification inside `antigravity_platform_notes()` (`python/src/pact_harness/playbook/compile.py:367`). **Do NOT** rename existing `(PACT v4.9.9)` or `(PACT v4.9.5)` provenance headings (`test_playbook.py:151,160`), **do NOT** alter `_PLATFORM_NOTES["dsh"]`, **do NOT** change `agy 1.6.1`, and keep `"swarm"` absent and `references/full-skill.md` count at `2`. Document the read-only auditor Phase A improvement in `docs/platforms/antigravity.md` (U4). **Witness**: `test_playbook.py` + `test_install_antigravity.py` green; `rules/AGENTS.md <= 24,000` B. |
| **D-10** | **VERIFY-ONLY** | **U2** | `task_lifecycle_gate._wait_arm_advisory` (`4,174` chars) requires **no code fix**: `runtime/decode.py` `CONTEXT_MAX_CHARS = 8000` passes it intact; DSH `tools/post-execute` (`adapters/dsh/index.js:2860-2863`) passes `injectionsOf()` directly to `makeMessage()` without `ADVISORY_TEXT_MAX_CHARS = 4000`; Antigravity declares `task_lifecycle_gate` `UNSUPPORTED_TOOLS`; Kimi drops `PostToolUse` `additionalContext`. **Witness**: deterministic regression test in `adapters/dsh/test/v4912_absorption.test.js` delivering a 4,174-char `_wait_arm_advisory` through DSH `PostToolUse` untruncated. |
| **D-11** | **VERIFY-ONLY (C5)** | **U1** / TEST | Zero installer logic changes required for the 24,000-byte skill body cap. Exact same **11 skills** wrap (`references/full.md`; 0 `references/full-skill.md`); largest unwrapped skill `worktree-setup` is 20,863 B (`pact-bootstrap` 17,752 / 17,140 B); `rules/AGENTS.md` is 6,121 / 6,671 B; broken-anchor allowlist (`test_install_antigravity.py:15900-15905`, 3 `#meta-block` links) verified unchanged on `v4.9.12` (only new anchor link `[Auditor Dispatch](#auditor-dispatch)` resolves cleanly in `comPACT.md`). **Witness**: full `test_install_antigravity.py` + temp `install antigravity` + `agy plugin validate --strict` (0 errors, 0 warnings, 34 skills, 0 symlinks). |
| **D-12** | **WAIVE-INERT** | TEST | `hooks/session_init.py:706` (`"remote_projects"` in `_NON_TTY_ENTRYPOINTS`) is a diagnostic `harness: "non_tty"` stamp reading Claude Code's transcript `entrypoint` field with zero new env reads and zero gate branching. Inert on DSH, Antigravity, and Kimi Code; native on Claude Code / bridged mode. **Witness**: `pact conformance --parity` (53/53 green). |
| **D-13** | **VERIFY-ONLY** | **U2** + **U3** | `scripts/review_scratch.py` is stdlib-only (`ctypes` `renameat2`/`renameatx_np` with fallback, `fcntl.flock`, `RLIMIT_NOFILE`, `/proc/self/fd`) and refuses world/group-writable non-sticky sweep parents (exit 2). No harness code change; TEST smoke probes use a `0700` temp parent. **Witness**: `review_scratch.py --help` and `sweep --dry-run --session 3f2a9c1e --parent <0700-tmp>` (using an 8-lowercase-hex session tag matching `SWEEP_TAG_RE = ^[0-9a-f]{8}$`) executed against both vendored `vendor/pact-plugin/pact-plugin/scripts/review_scratch.py` (U2) and `adapters/kimi-code/scripts/review_scratch.py` (U3), asserting exit `0` and valid JSON output. |
| **D-14** | **VERIFY-ONLY** | **U4** / TEST | Zero new `PACT_HOME`/`~/.claude` paths, zero new events/registrations/tools/capabilities; `mcp/board.py:_validate_wait` already accepts `awaiting_lead_takeover` and `awaiting_coder_output`. Preserve 5-adapter alignment untouched. **Witness**: `test_state_contract.py`, `tools/state-contract-lane.sh --selftest` (10/10 OK), `test_docs_unsupported.py`, `test_event_coverage.py`. |
| **D-15** | **DOCS/PINS (C6)** | **U0** + **U4** | U0 runs `tools/sync-upstream.sh v4.9.12` (updates gitlink, `pact-pin.json`, `upstream-surface.v1.json`, additive `harness/corpus/pact-4.9.12.json`). U4 refreshes `antigravity-parity-matrix.json` (`cliVersion: "1.6.1"` untouched), `kimi-code-parity-matrix.json`, living docs (`README.md`, `docs/roadmap.md`, `docs/progress.md`, `docs/latency.md`, `docs/platforms/{antigravity,kimi-code,dsh}.md`), `test_parity_evidence.py:1679`, living `test_docs_claims.py` literals, and `P8_COLLECTED` + `docs/review/p8-evidence-ledger.md` §7. **Witness**: `tools/check-vendor-pin.sh`, `upstream verify`, `conformance`, `corpus replay` (both `4.9.9` & `4.9.12`), `doctor` T0 & Antigravity T2, full docs/conformance test suites. |
| **D-16** | **VERIFY-ONLY** | None | Upstream promoted `task_lifecycle_gate` `BACKLOG_L2 → COVERED_L2` and added autouse `_restore_sigterm_handler` in upstream `conftest.py`. Grep confirms zero `BACKLOG_L2` mirror or bare in-process `pact_wait.main()` calls in `pact-harness`. No code change required. |
| **R38 & `PINNED_EXPECTED_SHA256`** | **NO-TOUCH (C6)** | **U4** (verify) | Four R38 archive files are byte-length & SHA-256 pinned (`test_claim_matrix.py:1052`, `test_gate_matrix.py:848`) — **never re-emit or edit**. All 9 upstream hook files in `tools/parity_evidence/boundaries.py:58-68` (`hooks.json`, `track_files.py`, `file_tracker.py`, `validate_handoff.py`, `acceptance_stall_gate.py`, `acceptance_stall_launcher.py`, `stop_background_gate.py`, `shared/turn_end_jobs.py`, `shared/turn_end_gate.py`) were SHA-256 verified against `v4.9.12` during ARCHITECT: **0/9 mismatches (100% byte-identical)** — keep `boundaries.py` untouched. |
| **PR-Gate `v0.13.2`** | **RELEASE-PREP (C7)** | **U5** | Dedicated final 5-file commit after U4 advancing manifests to `0.13.2`, adding `## v0.13.2: ...` to `CHANGELOG.md` with exact **Preparation status** disclaimer, and updating `test_docs_claims.py:5353`. **Witness**: `tools/release_lane.py check-pr` (`ready: true`), `tools/release_lane.py notes`, `test_version.py`, `test_release_lane.py`, `test_docs_claims.py`. |

---

## 3. Detailed Component Contracts (`C1`–`C7`)

### 3.1 C1 — Refusal-Reason Ceiling (`DENY_REASON_MAX_CHARS = 8000` + Kimi `8000`)

**Root cause (verified):** `#1769` expanded `hooks/wait_filler_gate.py`'s Tier-3 lead `permissionDecisionReason` from `2,115` chars (`v4.9.9`) to `4,762` chars (standard checkout path) and `4,806` chars (longer scratch path). Feeding this output to `decode_hook_output()` truncates at `4,000` chars (`runtime/decode.py:88`), dropping the `schedule_wakeup` rescheduling/expiry rule, the `"never delivery evidence"` invariant, the recurring `CronCreate` clause, and the `own_write`/`other` branches. Independently, Kimi Code's `pact_kimi/render.py:185` (`clean[:4000]`) and `pact_kimi/identity.py:67,558` (`4000`) truncate refusals at `4,000` chars even if `decode.py` is fixed.

**Constant selection (`8000`):**
- Matches `CONTEXT_MAX_CHARS = 8000` already established in `runtime/decode.py:90`.
- Provides `~3,194` chars of headroom above the `4,806`-char `v4.9.12` baseline — easily absorbing long plugin paths (`+300` chars) AND Antigravity's `_append_turn_stop_guidance` (`"\n\nTurn stop requested by wait_filler_gate: "` + `TURN_STOP_REASON_MAX_CHARS` suffix) without silent truncation.
- Per G-66 (`runtime/decode.py:84-87`), raising a policy bound records the new measured maximum (`4,806` chars) in the comment rather than silently truncating legitimate text.

**Exact file contracts:**
1. **`python/src/pact_harness/runtime/decode.py`** (U1):
   - Line 88: `DENY_REASON_MAX_CHARS = 8000  # deny + ask share; measured legitimate max 4,806 (v4.9.12 wait_filler_gate Tier-3 lead; was 2,135 at v4.9.9)`
   - Update comment lines 84–87 to record the `v4.9.12` measurement alongside the historical PREPARE baseline.
   - `PAYLOAD_EXTRACTION_SITES` (`:140`) references `DENY_REASON_MAX_CHARS` symbolically; `test_decode.py:570-587` AST validation passes automatically.
   - Downstream consumers inheriting `DENY_REASON_MAX_CHARS` automatically (no edits needed):
     - `python/src/pact_harness/adapters/_antigravity_config.py:40,797` (`_sanitize_reason`; line 804 scales pre-cap to `max(bound * 8, 8192) = 64000`).
     - `python/src/pact_harness/adapters/antigravity_bridge.py:62,1841,1846,1884,2123` (plain deny, combined `deny + turn_stop`, `ask`, CLI diagnostic).
     - `adapters/dsh/lib/decisions.js:593` (`decidePre` forwards `enforcedRefusal.reason` verbatim).
     - `python/src/pact_harness/adapters/portable.py` / `mcp/tools.py` (forwards `Directive.deny.reason`).
   - **Explicitly UNCHANGED caps:** `BLOCK_REASON_MAX_CHARS = 4000` (`decode.py:89`), DSH `ADVISORY_TEXT_MAX_CHARS = 4000` (`adapters/dsh/lib/decisions.js:562`, pinned by `pre_advisories.test.js:107`), and `adapters/kimi-code/pact_kimi/board_worker.py:58`.
2. **`adapters/kimi-code/pact_kimi/render.py` & `identity.py`** (U3):
   - `render.py`: define `MAX_REFUSAL_CHARS = 8000` (with brief comment citing `v4.9.12` `wait_filler_gate` Tier-3 lead denial `4,806` chars and parity with `DENY_REASON_MAX_CHARS`) and change line 185 from `return clean[:4000]` to `return clean[:MAX_REFUSAL_CHARS]`.
   - `identity.py`: define `MAX_DEFERRED_REASON_CHARS = 8000` and update line 67 (`deferred.append(clean[:MAX_DEFERRED_REASON_CHARS])`) and line 558 (`len(item) > MAX_DEFERRED_REASON_CHARS`). Keep stdlib + `pact_kimi` import discipline (`test_assets.py:67-78`).

**Witness contracts (Zero-New-Skip-Site compliant):**
- **U1 (`python/tests/test_decode.py`)**: Load `vendor/pact-plugin/pact-plugin/hooks/wait_filler_gate.py` via `paths.find_harness_root()` + `assert` (NO `pytest.skip`), render `OUTLET["lead"]` through `_TIER3_REASON` (or invoke `wait_filler_gate.py` with a Tier-3 lead frame), pass into `decode_hook_output()`, and assert `len(reason) > 4000`, `"[text truncated;" not in reason`, and survival of `"schedule_wakeup"`, `"never delivery evidence"`, `"CronCreate"`, `"own_write"`, `"other"`. Existing `test_decode.py:293-316` uses `DENY_REASON_MAX_CHARS` symbolically and automatically verifies `8001` truncates and `7999` passes.
- **U1 (`python/tests/test_antigravity_adapter.py`)**: Add a `PreToolUse` enforced-deny test (using existing helpers, NO new `pytest.skip`) verifying a `4,806+`-char Tier-3 denial AND combined `enforced_deny + enforced_turn_stop` (`_append_turn_stop_guidance`) both survive untruncated under `DENY_REASON_MAX_CHARS = 8000`.
- **U2 (`adapters/dsh/test/v4912_absorption.test.js`)**: Exercise real `HarnessWorker` + `decisions.decidePre` with real `v4.9.12` `wait_filler_gate` Tier-3 lead output and assert untruncated `> 4,000`-char denial with tail clauses intact.
- **U3 (`adapters/kimi-code/tests/test_render.py` & `test_identity.py`)**: Verify 5,000-char Tier-3 denial survives `render_success(..., mode="enforce")` (`permissionDecisionReason` + `stderr`), `render_success(..., mode="shadow")` (`systemMessage`), and `IdentityStore.defer()` / `_validate_state()` untruncated, while 8,001-char truncates cleanly at 8,000.

---

### 3.2 C2 — Playbook Prose Declarations (`ToolSearch` `15 → 16`)

**Root cause (verified):** `#1769` added one `ToolSearch` occurrence in `agents/pact-orchestrator.md` (`3 → 4`), moving total emitted-body occurrences across the 13 personas + 13 non-excluded commands from `15 → 16`. `python3` remains exact at `135` (`2` persona + `133` command).

**Exact file contracts (U1):**
1. **`python/src/pact_harness/playbook/prose_declarations.py`**:
   - Line 106 (`platform="dsh"`, `pattern="ToolSearch"`): `expected_count=16`, rationale `"Fifteen paragraph edits"` → `"Sixteen paragraph edits"`.
   - Line 131 (`platform="antigravity"`, `pattern="ToolSearch"`): `expected_count=16`, rationale `"Rewriting fifteen prose sites"` → `"Rewriting sixteen prose sites"`.
   - Line 154 (`platform="antigravity"`, `pattern="python3"`): update provenance note `"at PACT 4.9.9"` → `"at PACT 4.9.12"` (keeping `expected_count=135` and `dsh` `python3` rationale containing `"129"` for `test_prose_declarations.py:103`).
2. **`python/tests/test_prose_declarations.py:124-128`**:
   - Update `test_a_drifted_count_is_a_finding` from `["ToolSearch " * 16]` / `"declared 15"` / `"measured 16"` → `["ToolSearch " * 17]` / `"declared 16"` / `"measured 17"`.
3. **`python/tests/test_antigravity_adapter.py:345`** (caught by Architect pin grep sweep!):
   - Update `assert by_pattern == {"ToolSearch": 15, "python3": 135}` → `assert by_pattern == {"ToolSearch": 16, "python3": 135}`.
4. **Kimi Code playbook-build warnings:** Do **not** add `kimi-code` declarations to `prose_declarations.py`. Kimi Code ships a static rewritten plugin tree under `adapters/kimi-code/` rather than compiling raw Claude prose; its 2 undeclared warnings from `pact playbook build --platform kimi-code` (`16 ToolSearch`, `135 python3`) remain expected behavior.

---

### 3.3 C3 — Kimi Code Checked-In Asset Sync & Serial-Identity Enforcement (`D-03`, `D-05`)

**Core constraint:** Unlike DSH and Antigravity, Kimi Code ships committed copies in `adapters/kimi-code/` guarded by `adapters/kimi-code/tests/test_assets.py` (lines 80–296), `test_command_assets.py` (lines 47–219), and `python/tests/test_docs_claims.py:166-265` (`_assert_kimi_parity_inventory`). In particular:
- `test_command_assets.py:59` requires byte-identical bodies between `adapters/kimi-code/commands/<name>.md` and `adapters/kimi-code/skills/<name>.md` for all 14 commands.
- `test_assets.py:80-296` forbids Claude task/messaging tokens (`TaskCreate`, `TaskUpdate`, `TaskList`, `TaskGet`, `SendMessage`, `taskId`, `TeamCreate`, `TeamDelete`, `general-purpose`, `CLAUDE_CONFIG_DIR`, `CLAUDE_PLUGIN_ROOT`, `{config_dir}`, `pact-plugin/`, `Team config:`, `raw JSON read`), forbids **all** parallel/same-message multi-spawn wording (`"alongside coders"`, `"in parallel"`, `"in one response"`, `"in a single response"`, `"multiple specialists together"`, `"never hold the workflow waiting for its verdict"`, `"Agent(resume="`), and requires every behavioral file to carry `## Kimi Code execution contract`, `serial`, `resume=<agent-id>`, and `pact_member_add`.
- `pact_kimi/identity.py:189-204` already rejects `run_in_background: true` and forbids parallel/overlapping `Agent` dispatch at runtime.

**Exhaustive file-by-file disposition of all `v4.9.10–v4.9.12` non-hook upstream changes on Kimi Code (U3):**

| Upstream File (`pact-plugin/...`) | Upstream PR(s) | Kimi Disposition | Exact U3 Contract |
|---|---|---|---|
| `scripts/review_scratch.py` | #1760 | **COPY BYTE-IDENTICAL** | Replace `adapters/kimi-code/scripts/review_scratch.py` (`58,998` B) with `v4.9.12` (`406,308` B). Stdlib-only; reads no `CLAUDE_CONFIG_DIR`/`PACT_HOME`. |
| `commands/pause.md` (+ `skills/pause.md`) | #1760 | **ADAPT** | Absorb #1760 10-minute shell timeout, background/retry/root-in-use handling, verbatim warning reporting, and 4-day idle scratch-loss notice on `prune --keep 1`. Mirror body byte-identically into `skills/pause.md`. |
| `commands/refresh.md` (+ `skills/refresh.md`) | #1760 | **ADAPT** | Same #1760 `prune --keep 1` timeout/retry/lock/4-day-notice updates as `pause.md`. Mirror body byte-identically into `skills/refresh.md`. |
| `commands/peer-review.md` (+ `skills/peer-review.md`) | #1760, #1775 | **ADAPT #1760 ONLY** | Absorb #1760 `begin`/`end`/sweep/root-moved/aside/re-run-limit/rebuild procedures, 10-min timeouts, and cold-prompt sticky-bit/container-`/tmp` prohibitions using Kimi's existing serial/MCP-board spellings (`pact_member_remove`, `pact_message_send`, `Agent(description="Cold re-check", ...)`, `Agent(description=..., prompt=..., resume=<persisted-agent-id>)`). **Do NOT** import #1775 `run_in_background` warm/cold wording or parallel spawns. Mirror body byte-identically into `skills/peer-review.md`. |
| `commands/wrap-up.md` (+ `skills/wrap-up.md`) | #1760, #1775 | **ADAPT #1760 + KIMI-SAFE #1775** | Absorb #1760 `prune --keep 99` → aside user confirmation → `sweep --parent "${TMPDIR:-/tmp}"` → `prune --keep 0` (or `--keep 1` if live round) with 10-min timeouts, PLUS #1775 waiting/checking once for secretary `sync_status` before deactivating secretary last via `pact_member_remove` (in Kimi MCP-board vocabulary). Mirror body byte-identically into `skills/wrap-up.md`. |
| `agents/pact-secretary.md` | #1775 | **ADAPT KIMI-SAFE #1775** | Defer Orphaned Handoff Recovery from turn-1 briefing to end of turn 2 (skipped if consolidation/retrospective/propagate already ran) and report `sync_status` on Working Memory propagation. Omit Claude-specific missing-`Task`-tools branch-G text (Kimi uses MCP `pact_task_*` directly). |
| `commands/comPACT.md` (+ `skills/comPACT.md`) | #1775 | **ADAPT KIMI-SAFE #1775** | Add post-commit audit coverage check (`audit_summary` present or post-commit serial audit dispatched unless Auditor skipped), phrased strictly in Kimi's serial-audit contract (`required before TEST`, `parent Agent result`, `audit_summary` — NEVER using forbidden parallel/concurrent phrases). Mirror body byte-identically into `skills/comPACT.md`. |
| `agents/pact-orchestrator.md`, `agents/pact-auditor.md`, `commands/{bootstrap,orchestrate,plan-mode,rePACT,telegram-setup}.md`, `protocols/{pact-audit,pact-completion-authority,pact-protocols,pact-state-recovery}.md`, `skills/pact-agent-teams/SKILL.md` (12 files) | #1769, #1775 | **KEEP UNCHANGED** | Upstream deltas are REPL+Poll cron waits (#1769), `run_in_background: false` + batch parallel spawns + concurrent auditor Phase A + Claude A–H Task-tool recovery (#1775), or shell `$TOKEN` regex (`telegram-setup.md`, banned by `test_command_assets.py:173-204`). All contradict Kimi's `serial-identity` / MCP-board / secret-hygiene contracts. |

Asset count invariants preserved unchanged (`test_assets.py:55-60`, `test_docs_claims.py:208-262`): `13` agents, `14` commands, `14` flat command skills, `21` ordinary skills, `22` protocols, `84` core behavioral files, `134` reviewed markdown files, `0` symlinks.

---

### 3.4 C4 — DSH `pact_agent` Fail-Closed Schema & `DSH_NAMING_NOTES` (`D-06`)

**Contract (U2 — lead-confirmed):**
1. **`adapters/dsh/index.js:458-480` (`pact_agent` tool schema):** **DO NOT CHANGE.** Keep `additionalProperties: false` and `properties: { subagent_type, prompt, name, description }`. Do not weaken fail-closed schema validation by admitting an ignored `run_in_background` argument.
2. **`adapters/dsh/index.js:52-70` (`DSH_NAMING_NOTES`):** Append one crisp clarification to the existing `Agent(...) -> pact_agent` bullet (lines 56–57): state that `pact_agent` accepts only `{subagent_type, prompt, name, description}` and has **no `run_in_background` parameter** — per upstream PACT v4.9.12's spawn-flag schema rule, omit `run_in_background` on DSH rather than copying `run_in_background: false` from command templates (passing `run_in_background` is rejected by `additionalProperties: false`).
3. **`python/src/pact_harness/playbook/compile.py` `_PLATFORM_NOTES["dsh"]` & `python/tests/test_playbook_dsh_notes.py`:** **ZERO EDITS.** Preserves all 11 byte-exact snapshot tests untouched.
4. **Witnesses (U2):**
   - Extend `adapters/dsh/test/wire.test.js:1084-1094` (`the persona carries the DSH naming map for PACT prose`) to assert `DSH_NAMING_NOTES` names the `run_in_background` omission rule.
   - Add `adapters/dsh/test/v4912_absorption.test.js` covering:
     1. **D-06**: Registered `pact_agent` definition has `parameters.additionalProperties === false` and `!('run_in_background' in parameters.properties)`; valid `{subagent_type, prompt, name}` succeeds.
     2. **D-01**: Real `HarnessWorker` + vendored `v4.9.12` `wait_filler_gate` Tier-3 lead denial passes through `decisions.decidePre` untruncated (`len > 4000`, no `[text truncated;`, tail clauses preserved).
     3. **D-10**: DSH `PostToolUse` (`injectionsOf` path) delivers the `4,174`-char `v4.9.12` `task_lifecycle_gate._wait_arm_advisory` untruncated without `ADVISORY_TEXT_MAX_CHARS = 4000` cutting it.
     4. **D-13**: Vendored `vendor/pact-plugin/pact-plugin/scripts/review_scratch.py --help` and `sweep --dry-run` in a `0700` temp parent exit `0` and emit valid JSON (`swept`, `skipped`, `failed`, `dry_run`).

---

### 3.5 C5 — Antigravity Tier T2 Notes, Packaging, and Matrix (`D-08`, `D-09`, `D-11`)

**Contract (U1 + U4):**
1. **`python/src/pact_harness/playbook/compile.py::antigravity_platform_notes()`** (U1):
   - Append one sentence to the `Subagents:` bullet (line 367):
     `Antigravity's \`invoke_subagent\` schema has no \`run_in_background\` parameter; per upstream PACT v4.9.12's spawn-flag schema rule, omit \`run_in_background\` on Antigravity.`
     *(Note: avoids claiming `invoke_subagent` accepts "only" `{TypeName, Name, Prompt}`, because live `adapters/antigravity.py:452-490` also parses `Role`/`Description` and defensively forwards `RunInBackground`/`run_in_background` if ever provided.)*
   - **Strict preservation checks:**
     - `_PLATFORM_NOTES["dsh"]` (lines 114–190): **0 bytes changed.**
     - Existing headings `` `{config_dir}` on Antigravity (PACT v4.9.9) ``, `Team contract (PACT v4.9.5)`, `Boundary drain (PACT v4.9.5)`, `Peer-wait alarms & roster delivery (PACT v4.9.5)`: **verbatim unchanged** (`test_playbook.py:151-173`).
     - `agy 1.6.1`, `references/full-skill.md` count (`== 2`), `"swarm"` absent, `--no-mcp` / `--no-skills` / `state_root` invariants: **all unchanged**.
   - Extend existing `test_playbook.py::test_antigravity_platform_notes_publish_v495_guidance` (in place — adds 0 to `P8_COLLECTED`) asserting the `run_in_background` omission guidance.
2. **Unbundled `scripts/review_scratch.py` & 24,000-byte skill split** (U1):
   - Keep `install/antigravity.py` and `_antigravity_render.py` packaging logic unchanged (D-08, D-11).
   - Extend/add tests in `python/tests/test_install_antigravity.py` (ZERO new `pytest.skip` sites) verifying global `{plugin_root}/scripts/review_scratch.py`, workspace `${PACT_PLUGIN_ROOT}/scripts/review_scratch.py` + `Portable workspace note`, `sweep` present in `pact-wrap-up`, exact 11 wrapped skills, `rules/AGENTS.md <= 24,000` B, and unchanged 3-item `#meta-block` allowlist.
3. **`docs/conformance/antigravity-parity-matrix.json`** (U4):
   - Update ONLY `upstream.version` (`"4.9.9"` → `"4.9.12"`) and `upstream.commit` (`"c56c722b56cd37ea0517ef1e0ddc431a9ecfc8a9"` → `"1e25abdf3539feffca098786836c11925591a6dc"`).
   - **Keep `host.cliVersion: "1.6.1"` untouched** (`test_antigravity_conformance.py:578`). All counts (`13` events, `35` regs, `29` modules, `4` async, `13` agents, `14` commands, `13` compiledCommands, `21` skills, `34` packagedSkills, `22` protocols) verified unchanged.

---

### 3.6 C6 — Living vs Frozen Pins, `PINNED_EXPECTED_SHA256`, and `P8_COLLECTED` Governance (`U4`)

#### A. Verified `PINNED_EXPECTED_SHA256` (`tools/parity_evidence/boundaries.py:58-68`)

ARCHITECT directly computed SHA-256 digests of all 9 hook files at `v4.9.12` (`git -C vendor/pact-plugin show v4.9.12:pact-plugin/hooks/<rel>`):
- `hooks.json` (`de07243a...`), `track_files.py` (`21688d13...`), `file_tracker.py` (`812a88ab...`), `validate_handoff.py` (`4b7cec36...`), `acceptance_stall_gate.py` (`b2252800...`), `acceptance_stall_launcher.py` (`6b899323...`), `stop_background_gate.py` (`2b712bd9...`), `shared/turn_end_jobs.py` (`6df32181...`), `shared/turn_end_gate.py` (`017b66d0...`).
- **Result: 0/9 mismatches — all 9 files are byte-identical from `v4.9.9` to `v4.9.12`.**
- **Ruling:** Keep `tools/parity_evidence/boundaries.py` **completely untouched**. Disclose in `docs/platforms/dsh.md` that the opt-in macOS real-host boundary lane (`python/evidence/test_real_host_boundaries.py`) was not executed on this Linux host, while confirming its 9 upstream hook hashes remain unchanged on `v4.9.12`.

#### B. Frozen Surfaces (NEVER MODIFY)

| Frozen Surface | Enforcement Pin | Pin Type |
|---|---|---|
| `docs/review/dsh-parity-remediation-2026-12-17/**` & `docs/review/dsh-behavioral-parity-remediation-closure.{md,json}` | `test_claim_matrix.py:1052-1060`, `test_gate_matrix.py:848-857` (`_verify_pinned_archived_r38_bytes`), `gate-matrix.json:58`, `test_docs_claims.py:130` | Byte-length + SHA-256 (4 files) |
| `harness/corpus/pact-{4.8.39,4.8.42,4.9.1,4.9.4,4.9.5,4.9.9}.json` & `harness/corpus/upstream/pact-4.8.38.json` | Historical replay baselines + `test_docs_claims.py:388-401` (G-53: no `upstream/pact-4.9.12.json`) | Immutable verdict corpus |
| `python/tests/test_docs_claims.py:335-339` (`RELEASED_PIN_VERSIONS`), `:1022` (PR #66 `v4.9.9` paragraph), `:1088` (`absorb-upstream-v4.9.5.md`), frozen historical prose checks in `test_round35–38` (`:4603-4971`, excluding the 5 living current-tree `expected_sources` SHA-256 tuples on `adapters/dsh/index.js` and `python/tests/test_parity_evidence.py` at `:4472-4473,:4699,:4701,:4812,:4944`), `:5103-5271` (dated 2026-12-23 PR #65 snapshot requiring `"PACT v4.9.9"` & `"c56c722b"` in 6 files) | Historical truth guards | Presence-marker |
| `python/tests/test_docs_evidence_ledger.py:98-102` (`P8_PRE_SLICE_BASELINE = 866`, `P8_DELIVERED_* = 914/913/1`), `P8_SKIP_INVENTORY` (`len == 119`), `P8_SKIP_REGISTRY` (`len == 1`), `docs/review/p8-evidence-ledger.md` sections 1–6 | Tier-1 delivered ledger + AST skip census (`:1388-1406`) | Count + AST-shape |
| `docs/conformance/{claim-matrix,gate-matrix,witness-bindings}.json`, `docs/conformance/antigravity-{claim-matrix,gate-matrix,tool-catalog,witness-bindings}.json`, `docs/conformance/kimi-code-{claim-matrix,gate-matrix,tool-catalog,witness-bindings,workflow-receipts}.json` | Conformance schemas & frozen PR #65 prose blobs | Presence-marker + schema |
| `docs/preparation/absorb-upstream-v4.9.5.md`, `docs/preparation/absorb-v4.9.9-*.md`, `docs/architecture/absorb-upstream-v4.9.{5,9}.md`, `docs/plans/**`, `adapters/dsh/test/v499_*.test.js`, `python/tests/fixtures/frozen-baseline-98959a6.tar.gz` | Historical provenance & regression witnesses | Immutable |

#### C. Living Surfaces Updated in `U4` (Exact Surgical Rules)

1. **`docs/conformance/kimi-code-parity-matrix.json:13-14`** & **`docs/conformance/antigravity-parity-matrix.json:6-7`**: update `upstream.version` → `"4.9.12"` and `upstream.commit` → `"1e25abdf3539feffca098786836c11925591a6dc"`. Keep all other fields (`host.cliVersion: "1.6.1"`, `adapterAssets`, counts) untouched.
2. **`README.md`**:
   - `:436`: `"not been re-measured on PACT v4.9.12 and are not DSH runtime latency"` (keep `"PACT v4.8.36 on 2026-12-03"`).
   - `:466-472`: Update live absorbed-pin sentence to `**PACT v4.9.12** (pin \`1e25abdf\`)` and `[docs/architecture/absorb-upstream-v4.9.12.md](docs/architecture/absorb-upstream-v4.9.12.md)`, keeping `"not released and not verified as a release"` and `"must never be read as PACT v4.9.12 release parity"`. **CRITICAL TRAP (caught by Architect pin sweep):** `:466-472` is currently the **only** site in `README.md` containing `"PACT v4.9.9"` and `"c56c722b"`, both required by frozen PR #65 test `test_docs_claims.py:5186-5187`! Therefore append an explicit historical clause right beside it: `"The earlier PACT v4.9.9 absorption (PR #66, pin \`c56c722b\`) remains historical and likewise not a PACT release."`
3. **`docs/roadmap.md`**:
   - `:4` & `:48`: Update live clauses to `Pinned PACT plugin: v4.9.12` (`1e25abdf`), `PACT v4.9.12 is pinned/absorbed but not released`, `v0.11.1 evidence is not PACT v4.9.12 release parity`, and `docs/architecture/absorb-upstream-v4.9.12.md`, **while explicitly preserving** a dated historical reference containing `"PACT v4.9.9"` and `"c56c722b"` (so `test_docs_claims.py:5186-5187` passes without touching frozen assertions). Keep `:325` historical under the dated `v0.12.3` entry.
4. **`docs/progress.md`**:
   - `:81`: `harness/corpus/pact-4.9.12.json` (with measured cell/hook counts).
   - `:97`: `"the pin now follows upstream's latest, 4.9.12"`.
   - `:284`: `"the pin is now PACT v4.9.12"`.
   - `:375` (**regex trap `test_docs_claims.py:362-375`**): EVERY regex match of `harness/corpus/pact-([0-9][0-9A-Za-z.\-]*)\.json` anywhere in `docs/progress.md` MUST equal `pin.pact_version` (`4.9.12`). Rephrase `:375` from literal `` `harness/corpus/pact-4.9.9.json` `` to prose (`"The 4.9.9 **verdict** corpus was harvested and committed at that pin (53 cells)"`, matching `:351`'s v4.9.5 style), **while keeping `:380` verbatim** (required by BOTH `test_docs_claims.py:1022` and `:5186-5187`!).
   - Immediately after `:380` (and **before** line 382 `"Pin-dependent tests and the corpus baseline filename"` so the slice in `test_docs_claims.py:417-420` stays intact), append the new `v4.9.12` paragraph reporting measured post-U0 counts (`L2`, 21 diffs: 3 hook modules + 18 artifacts, 93 hashed hook modules, 35 regs / 14 env reads / 73 artifacts, 53 checks / 24 frames, `ToolSearch=16`, `python3=135`), naming `harness/corpus/pact-4.9.12.json`, and carrying the exact G-53 wording required by `test_docs_claims.py:404-411`:
     - `"upstream parity corpus is a CI/recorder artifact not committed for this pin"`
     - `` "`harness/corpus/upstream/` has no `pact-4.9.12.json`" ``
     - `"G-53 (DONE, PR #23) already harvests the upstream parity corpus when the optional \`PACT_UPSTREAM_REPO\` is set"`
     - `"that variable was unset during this sync, so the recorder skipped it"`
     plus the not-released / not-release-parity caveat.
5. **`docs/latency.md`**: `:4-5, :101` → `PACT v4.9.12` (preserving `PACT v4.8.36 on 2026-12-03` and historical `v4.9.4` notes).
6. **`docs/platforms/antigravity.md`**: `:7, :202` → `v4.9.12` (`1e25abdf`); extend `:562-595` with a concise `v4.9.12` bullet (`DENY_REASON_MAX_CHARS = 8000`, `invoke_subagent` `run_in_background`-omission note, unbundled `review_scratch.py` `sweep`, read-only auditor Phase A turn-1 end without polling). Keep `agy 1.6.1` untouched.
7. **`docs/platforms/kimi-code.md`**: `:23-24, :34` → `4.9.12` / `1e25abdf3539feffca098786836c11925591a6dc`; refresh `:75` vendor-pin row from post-U0 `tools/check-vendor-pin.sh`; note synced `review_scratch.py` (`406,308` B), `8000`-char refusal/deferred caps, and preserved `serial-identity` contract. Keep `:33`, `:68-74`, `:76-80`, `:196` historical receipts untouched.
8. **`docs/platforms/dsh.md`**: `:1535` → `v4.9.12`; add concise `v4.9.12` note after `:361` covering `DENY_REASON_MAX_CHARS = 8000`, fail-closed `pact_agent` `DSH_NAMING_NOTES`, `_wait_arm_advisory` 4,174-char delivery, and `0/9` unchanged `PINNED_EXPECTED_SHA256` hook files (disclosing opt-in macOS real-host boundary lane not re-run on Linux). Never touch frozen R38/PR #64/PR #65 blobs.
9. **`python/tests/test_parity_evidence.py:1679`**: `"4.9.9"` → `"4.9.12"`.
10. **`python/tests/test_docs_claims.py`** (living assertions ONLY — NOT `:5353`!):
    - `:704, :706` (`_RELEASE_REQUIRED`): `"PACT v4.9.12"`, `"must never be read as PACT v4.9.12 release parity"`.
    - `:713-720` (`_RELEASE_FORBIDDEN`): **keep** all 4 `v4.9.5` and all 4 `v4.9.9` entries, and **add** the 4 matching `v4.9.12` entries (`"pact v4.9.12 is released"`, `"pact v4.9.12 was released"`, `"pact v4.9.12 release parity is verified"`, `"v4.9.12 is verified as a release"`).
    - `:751, :753, :766, :768, :797`: `v4.9.9` → `v4.9.12` (keeping `:798` `v4.9.5` negative control; optionally adding `v4.9.9` negative control alongside `v4.9.12`).
    - `:1152, :1175, :1183`: `PACT v4.9.9` → `PACT v4.9.12`.
    - **Untouched:** `:1022`, `:1088`, `:5186-5187`, `:5353` (U5).
11. **`P8_COLLECTED` & `docs/review/p8-evidence-ledger.md` §7 discipline**:
    - Run `uv run --offline --no-project --isolated --python 3.12 --with pytest env PYTHONPATH=<wt>/python/src python -m pytest python/tests --collect-only -q -p no:cacheprovider` AFTER U1–U3 and all U4 test edits are complete.
    - Record the exact measured integer `<N>` (expected `2953 + <new U1 tests>`) in BOTH:
      - `python/tests/test_docs_evidence_ledger.py:103` (`P8_COLLECTED = <N>`)
      - `docs/review/p8-evidence-ledger.md` `## 7. Current-tree census` (matching BOTH exact regexes in `test_docs_evidence_ledger.py:985-994`: `` `pytest --collect-only -q python/tests -p no:cacheprovider` measured <N> collected tests `` and `` `P8_COLLECTED` pin in `python/tests/test_docs_evidence_ledger.py` records <N>, `` — preserving `"119 sites (117 skip calls + 2 module-level pytestmarks)"` and Tier-1 sections 1–6 untouched).

---

### 3.7 C7 — Isolated Final `v0.13.2` PR-Readiness Commit (`U5`)

**Why mandatory (verified from `tools/release_lane.py:233-250,439-453,524-553` and `.github/workflows/contract.yml:48-55`):**
`contract.yml` executes `python tools/release_lane.py check-pr --root . --tags-file "$RUNNER_TEMP/tags.remote"` on every `pull_request` targeting `main`. `check_pr()` enforces exactly three conditions:
1. All three manifests (`python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `adapters/dsh/package.json`) agree on one strict stable SemVer `X.Y.Z`.
2. `X.Y.Z` is strictly greater than the highest remote stable tag (`v0.13.1` → target **`0.13.2`**, matching PR #73 SemVer patch precedent and upstream patch bump `4.9.9 → 4.9.12`).
3. `CHANGELOG.md` contains exactly one `^## v0.13.2(?=$|\s|:(?:\s|$))` section with a nonempty body before the next `#`/`##` heading.

Additionally, `python/tests/test_docs_claims.py:5353` pins `changelog_lines[2]` (line 3 of `CHANGELOG.md`). Verified via `git show f2194a3` (PR #73 `v0.13.1`), **no other file** in the repository is coupled to `0.13.1`.

**Exact 5-file U5 write contract (isolated final CODE commit, after U4):**
1. **`python/pyproject.toml:7`**: `version = "0.13.1"` → `version = "0.13.2"`.
2. **`python/src/pact_harness/__init__.py:5`**: `__version__ = "0.13.1"` → `__version__ = "0.13.2"`.
3. **`adapters/dsh/package.json:3`**: `"version": "0.13.1"` → `"version": "0.13.2"`.
4. **`CHANGELOG.md`**: Insert `## v0.13.2: Absorb upstream PACT v4.9.12` at line 3 (above `## v0.13.1`, leaving all prior sections byte-identical). The opening paragraph MUST carry the exact **Preparation status** disclaimer modeled on `v0.13.1` (`CHANGELOG.md:5`):
   - Prepared release candidate `0.13.2` only, atop merged `v0.13.1`.
   - At preparation time `v0.13.2` was **not tagged, not created as a GitHub release, and not published to PyPI or npm**; this section makes no claim that `v0.13.2` has been published or that PACT `v4.9.12` has release parity.
   - Merging a reviewed PR into `main` is the publish authority (never merged without explicit user approval).
   - Summarize: vendored PACT pin `v4.9.9 → v4.9.12` (`1e25abdf`), `DENY_REASON_MAX_CHARS = 8000` + Kimi `8000`-char refusal/deferred caps, `ToolSearch` `15 → 16` prose declarations, Kimi `review_scratch.py` (`406,308` B) & selective #1760/#1775 asset sync preserving `serial-identity`, DSH fail-closed `pact_agent` `DSH_NAMING_NOTES`, Antigravity `invoke_subagent` `run_in_background`-omission note & parity matrix refresh (`cliVersion: "1.6.1"`), frozen R38 archive & `0/9` unchanged `PINNED_EXPECTED_SHA256` hook preservation, and exact measured `P8_COLLECTED` census.
5. **`python/tests/test_docs_claims.py:5353`**:
   - Update line 5353: `assert changelog_lines[2].startswith("## v0.13.2") and not changelog_lines[2].startswith("## v0.13.1")`.
   - Add `assert any(line.startswith("## v0.13.1") for line in changelog_lines)` beside lines 5365–5370 (zero new test functions → `P8_COLLECTED` remains unchanged!).

**U5 witness:**
- Generate a tab-separated tags file (`git ls-remote --tags origin` when online, or offline `git for-each-ref --format='%(objectname)%09%(refname)' refs/tags` verifying `v0.13.1` is present) and run `python3 tools/release_lane.py check-pr --root . --tags-file <tags>` → exit `0`, JSON `{"ready": true, "version": "0.13.2", "max_tag": "v0.13.1"}`.
- Run `python3 tools/release_lane.py notes --root . --version 0.13.2 --out /tmp/notes-0.13.2.md` → exit `0`, writes nonempty `v0.13.2` section to `/tmp/notes-0.13.2.md`.
- Run PyYAML-free pytest on `test_version.py`, `test_release_lane.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py` → all green, `P8_COLLECTED` unchanged.

---

## 4. No-Touch List & Sibling Structural Pin Audit (3-Step Sweep)

Every in-scope file stem was grepped across `python/tests/`, `adapters/dsh/test/`, and `adapters/kimi-code/tests/` and categorized by pin type BEFORE CODE:

| Pin Category | Pin Location | Target Surface | Pre-CODE Decision |
|---|---|---|---|
| **Byte-equality / SHA-256** | `test_claim_matrix.py:1052-1060`, `test_gate_matrix.py:848-857` | 4 archived R38 files under `docs/review/dsh-parity-remediation-2026-12-17/` | **NO-TOUCH** — preserve byte-identical. |
| **Byte-equality / SHA-256** | `tools/parity_evidence/boundaries.py:58-68` | 9 upstream hook files | **NO-TOUCH** — verified `0/9` mismatches at `v4.9.12`. |
| **Byte-equality / SHA-256** | `test_docs_claims.py:4472-4473,:4699,:4701,:4812,:4944` (`expected_sources` in `test_round35–38`) | Current-tree identities of `adapters/dsh/index.js` (3 sites) and `python/tests/test_parity_evidence.py` (2 sites) | **UPDATE IN U4** — living current-tree pins refreshed whenever `index.js` or `test_parity_evidence.py` changes (distinct from frozen R35–R38 historical prose checks and frozen R38 archive bytes, which stay **NO-TOUCH**). |
| **Byte-equality / snapshot** | `test_playbook_dsh_notes.py` (11 tests) | `_PLATFORM_NOTES["dsh"]` | **NO-TOUCH** — D-06 lands in `DSH_NAMING_NOTES` only. |
| **Byte-equality** | `adapters/kimi-code/tests/test_command_assets.py:59` | `commands/<name>.md` == `skills/<name>.md` body | **UPDATE IN U3** — mirror all 5 edited command bodies verbatim into `skills/`. |
| **Count pin** | `test_prose_declarations.py:73-128`, `test_antigravity_adapter.py:345` | `ToolSearch` (`15 → 16`), `python3` (`135`) | **UPDATE IN U1** — both test files updated in same commit. |
| **Count pin** | `test_docs_evidence_ledger.py:103,1052`, `docs/review/p8-evidence-ledger.md:211-223` | `P8_COLLECTED` (Tier-2 census) | **UPDATE IN U4** — measure exact final count after U1–U3 land; Tier-1 `866`/`914` **NO-TOUCH**. |
| **Count pin** | `test_docs_claims.py:181-222,261`, `test_antigravity_conformance.py:518-520,579`, `test_install_antigravity.py` | Registry/asset counts (`13/35/29/4`, `13/14/21/22/34/70/84/134`, `11` splits) | **PRESERVE UNCHANGED** — verified unchanged on `v4.9.12`. |
| **AST-shape pin** | `test_decode.py:570-600` (`PAYLOAD_EXTRACTION_SITES`) | `runtime/decode.py` extraction channels | **PRESERVED AUTOMATICALLY** — symbolic bound reference (`DENY_REASON_MAX_CHARS`). |
| **AST-shape pin** | `test_docs_evidence_ledger.py:1388-1406` (`P8_SKIP_INVENTORY == 119`, `xfail_sites == ()`) | Every `pytest.skip` / `xfail` in `python/tests/` | **NO-TOUCH** — Zero-New-Skip-Site Invariant across U1–U5. |
| **AST-shape pin** | `adapters/kimi-code/tests/test_assets.py:67-78` | Imports in `adapters/kimi-code/pact_kimi/*.py` | **PRESERVE UNCHANGED** — stdlib + `pact_kimi` only in U3. |
| **Character-budget pin** | `install/_antigravity_render.py:58,61`, `test_install_antigravity.py:16493,17057` | `MAX_RULE_BYTES = 24000`, `MAX_SKILL_BODY_BYTES = 24000` | **PRESERVE UNCHANGED** — verified `rules/AGENTS.md` 6,121/6,671 B, exact 11 splits, max unwrapped 20,863 B. |
| **Character-budget pin** | `runtime/decode.py:88`, `test_decode.py:293-316` | `DENY_REASON_MAX_CHARS` (`4000 → 8000`) | **UPDATE IN U1** (`test_decode.py` is symbolic); `BLOCK_REASON_MAX_CHARS = 4000` & DSH `ADVISORY_TEXT_MAX_CHARS = 4000` (`pre_advisories.test.js:107`) **NO-TOUCH**. |
| **Character-budget pin** | `adapters/kimi-code/pact_kimi/{render.py:185,identity.py:67,558}` | Kimi refusal & deferred caps (`4000 → 8000`) | **UPDATE IN U3**; `board_worker.py:58` **NO-TOUCH**. |
| **Presence-marker pin** | `test_playbook.py:151,160,176,187,232` | `antigravity_platform_notes()` provenance headings, `agy 1.6.1`, no `"swarm"`, `references/full-skill.md` × 2 | **PRESERVE UNCHANGED** in U1. |
| **Presence-marker pin** | `test_antigravity_conformance.py:578-589` | `host.cliVersion == "1.6.1"`, no `agy 1.6.0` | **PRESERVE UNCHANGED** in U4. |
| **Presence-marker pin** | `test_install_antigravity.py:15900-15905` | 3 upstream `#meta-block` broken links | **PRESERVE UNCHANGED** — verified zero new broken links in `v4.9.12`. |
| **Presence-marker / regex pin** | `test_docs_claims.py:362-420`, `:704-810`, `:1152-1185` | `docs/progress.md` corpus regex + G-53, living release/latency truth | **UPDATE IN U4** (keep `v4.9.5` + `v4.9.9` in `_RELEASE_FORBIDDEN`). |
| **Presence-marker pin** | `test_docs_claims.py:1022`, `:1088`, `:5186-5187` | Frozen PR #65/#66 `v4.9.9` / `c56c722b` snapshots in 6 files | **NO-TOUCH** — U4 preserves historical `"PACT v4.9.9"` & `"c56c722b"` clauses in `README.md`, `docs/roadmap.md`, `docs/progress.md`. |
| **Presence-marker pin** | `test_parity_evidence.py:1679` | `baseline["pactVersion"] == pin.pact_version == "4.9.9"` | **UPDATE IN U4** to `"4.9.12"`. |
| **Presence-marker pin** | `test_docs_claims.py:5353` | `CHANGELOG.md` line 3 heading | **UPDATE IN U5** (`## v0.13.2`, not `## v0.13.1`). |
| **Forbidden-phrase pin** | `adapters/kimi-code/tests/{test_assets.py:80-296,test_command_assets.py:47-219}` | All 84 Kimi behavioral markdown files | **PRESERVE UNCHANGED** — every U3 edit must satisfy all rules. |
| **Presence-marker pin** | `adapters/dsh/test/wire.test.js:1084-1094` | `DSH_NAMING_NOTES` | **PRESERVE & EXTEND** in U2. |

---

## 5. Disjoint CODE Unit Partition & Commit Sequence (S2 Boundaries)

Commit topology: **`U0`** (committed first) → **`U1` ∥ `U2` ∥ `U3`** (parallel, strictly file-disjoint) → **`U4`** (docs/matrices/living-pins/`P8_COLLECTED` integration) → **`U5`** (isolated `v0.13.2` PR-readiness commit) → **TEST phase**. Concurrent **`pact-auditor`** observes U0–U5 commits continuously.

| Unit | Owner Specialist | Depends On | Exclusive Allowed Write Paths (Disjoint S2 Scope) | Explicitly Prohibited Paths | Scoped Smoke Tests & Required Runtime Witnesses |
|---|---|---|---|---|---|
| **U0** Pin-sync & foundation | `pact-devops-engineer` (or lead integration) | None | `vendor/pact-plugin` (gitlink), `harness/pact-pin.json`, `harness/upstream-surface.v1.json`, `harness/corpus/pact-4.9.12.json`; commits `docs/preparation/absorb-v4.9.12-*.md` and `docs/architecture/absorb-upstream-v4.9.12.md` | `harness/corpus/pact-4.9.9.json`, `harness/corpus/upstream/**`, all `python/**`, `adapters/**`, `docs/conformance/**`, `docs/platforms/**`, `docs/review/**`, `README.md`, `CHANGELOG.md` | `PACT_PYTHON=/usr/bin/python3.12 tools/sync-upstream.sh v4.9.12` (inspect tree deliberately on exit 3); `tools/check-vendor-pin.sh`; `upstream verify`; `conformance`; `corpus replay` on `pact-4.9.9.json` & `pact-4.9.12.json`; `conformance --parity`. Record exact post-sync counts in HANDOFF. |
| **U1** Core Python decode, playbook & Antigravity | `pact-backend-coder` | **U0** committed | `python/src/pact_harness/runtime/decode.py`, `python/src/pact_harness/playbook/prose_declarations.py`, `python/src/pact_harness/playbook/compile.py` (`antigravity_platform_notes()` ONLY), `python/tests/test_decode.py`, `python/tests/test_prose_declarations.py`, `python/tests/test_playbook.py`, `python/tests/test_antigravity_adapter.py`, `python/tests/test_install_antigravity.py` | `_PLATFORM_NOTES["dsh"]`, `test_playbook_dsh_notes.py`, `adapters/**`, `docs/**`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_parity_evidence.py`, `vendor/**`, `CHANGELOG.md`, version manifests. **NO new `pytest.skip`/`xfail`.** | PyYAML-free Python 3.12 + 3.14 `-W error` on `test_decode.py`, `test_prose_declarations.py`, `test_playbook.py`, `test_playbook_dsh_notes.py`, `test_antigravity_adapter.py`, `test_install_antigravity.py`; temp `playbook build --platform {dsh,antigravity}` (`warnings: []`); temp `install antigravity` (global + workspace) + `agy plugin validate --strict` (34 skills, 11 splits, 0 symlinks, `rules/AGENTS.md <= 24,000` B). |
| **U2** DSH adapter & `v4.9.12` Node witnesses | `pact-backend-coder` (JS bridge) | **U0** committed (∥ U1, U3) | `adapters/dsh/index.js` (`DSH_NAMING_NOTES` lines 52–70 ONLY), `adapters/dsh/test/wire.test.js`, `adapters/dsh/test/v4912_absorption.test.js` (new) | `adapters/dsh/package.json`, `adapters/dsh/lib/**`, `python/**`, `adapters/kimi-code/**`, `docs/**`, `vendor/**` | `env -u CLAUDE_CONFIG_DIR -u PACT_ADAPTER PACT_HOME=/tmp/... HOME=/tmp/... node --test adapters/dsh/test/wire.test.js adapters/dsh/test/v4912_absorption.test.js adapters/dsh/test/v499_*.test.js`, then full `node --test adapters/dsh/test/*.test.js` (note: D-01 Tier-3 witness in `v4912_absorption.test.js` needs U1's `decode.py = 8000` on integration if U1 isn't merged yet; if running strictly parallel before U1 lands, either rebase onto U1 before final full run or sequence U2's final green run after U1 commits!). |
| **U3** Kimi Code static tree & refusal cap | `pact-backend-coder` | **U0** committed (∥ U1, U2) | `adapters/kimi-code/pact_kimi/{render.py,identity.py}`, `adapters/kimi-code/scripts/review_scratch.py`, `adapters/kimi-code/agents/pact-secretary.md`, `adapters/kimi-code/commands/{pause,refresh,peer-review,wrap-up,comPACT}.md`, `adapters/kimi-code/skills/{pause,refresh,peer-review,wrap-up,comPACT}.md`, `adapters/kimi-code/tests/{test_render.py,test_identity.py,test_assets.py}` | `adapters/kimi-code/hooks/**`, the 12 out-of-scope Kimi markdown files, `pact_kimi/board_worker.py`, `docs/**`, `python/**`, `adapters/dsh/**`, `vendor/**` | PyYAML-free Python 3.12 + 3.14 `-W error` on `adapters/kimi-code/tests/` (≥ 104 passed + new tests, 0 failures); `python3 adapters/kimi-code/scripts/review_scratch.py --help` & `sweep --dry-run` in `0700` temp parent. |
| **U4** Matrices, living docs, pins & `P8_COLLECTED` | `pact-backend-coder` (docs-truth) | **U1, U2, U3** committed | `docs/conformance/{antigravity,kimi-code}-parity-matrix.json`, `README.md`, `docs/roadmap.md`, `docs/progress.md`, `docs/latency.md`, `docs/platforms/{antigravity,kimi-code,dsh}.md`, `docs/review/p8-evidence-ledger.md` (§7 ONLY), `python/tests/test_parity_evidence.py` (`:1679` ONLY), `python/tests/test_docs_claims.py` (living pins + the 5 living current-tree `expected_sources` SHA-256 tuples for `adapters/dsh/index.js` and `python/tests/test_parity_evidence.py` at `:4472-4473,:4699,:4701,:4812,:4944` ONLY — NOT frozen prose checks or `:5353`), `python/tests/test_docs_evidence_ledger.py` (`:103` `P8_COLLECTED` ONLY) | `docs/review/dsh-parity-remediation-2026-12-17/**`, `docs/review/dsh-behavioral-parity-remediation-closure.{md,json}`, `tools/parity_evidence/boundaries.py`, `CHANGELOG.md`, `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `adapters/dsh/package.json`, `test_docs_claims.py:1022,1088,5186-5187,5353` (and frozen R35–R38 historical prose checks), `vendor/**` | Re-measure `pytest --collect-only -q python/tests -p no:cacheprovider` (PyYAML-free 3.12.3); update `P8_COLLECTED` + ledger §7 together; run `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_antigravity_conformance.py`, `test_kimi_code_conformance.py`, `test_parity_evidence.py`, `test_parity_runtime_witnesses.py`, `test_claim_matrix.py`, `test_gate_matrix.py`, `test_docs_unsupported.py`, `test_state_contract.py`, `test_version.py`; stripped `doctor --require-tier T0` & isolated `doctor --adapter antigravity --require-tier T2`. |
| **U5** Isolated `v0.13.2` PR-readiness | `pact-devops-engineer` (or lead integration) | **U4** committed | `python/pyproject.toml`, `python/src/pact_harness/__init__.py`, `adapters/dsh/package.json`, `CHANGELOG.md`, `python/tests/test_docs_claims.py` (`:5353` + `:5365` `## v0.13.1` presence check ONLY) | **Every other file in the repository** | `python3 tools/release_lane.py check-pr --root . --tags-file <tags>` (`ready: true`, `0.13.2 > v0.13.1`); `python3 tools/release_lane.py notes --root . --version 0.13.2 --out /tmp/notes-0.13.2.md`; PyYAML-free pytest on `test_version.py`, `test_release_lane.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py` (`P8_COLLECTED` unchanged!). |

**Cross-unit runtime note for U2 ↔ U1:** U2's file scope is 100% disjoint from U1, so U1, U2, and U3 can be authored and executed concurrently on the shared worktree immediately after U0 commits. Only U2's D-01 Tier-3 zero-truncation assertion in `adapters/dsh/test/v4912_absorption.test.js` depends at runtime on U1's `DENY_REASON_MAX_CHARS = 8000` edit in `runtime/decode.py`; therefore U2 should author and verify D-06/D-10/D-13 immediately in parallel and confirm D-01 turns green once U1's `decode.py` commit lands (prior to U4 starting).

**Concurrent `pact-auditor` checklist (active across U0–U5):**
1. Verify `git diff vendor/pact-plugin` is a pure gitlink move (`c56c722b` → `1e25abdf`) with zero dirty files inside the submodule.
2. Verify `git diff` touches ZERO bytes under `docs/review/dsh-parity-remediation-2026-12-17/**`, `docs/review/dsh-behavioral-parity-remediation-closure.{md,json}`, `tools/parity_evidence/boundaries.py`, `_PLATFORM_NOTES["dsh"]`, and `harness/corpus/pact-4.9.9.json`.
3. Verify `P8_SKIP_INVENTORY` stays `119` and `xfail_sites == ()` (Zero-New-Skip-Site Invariant).
4. Verify Kimi Code's 12 out-of-scope markdown files remain untouched and every edited Kimi command/skill body is byte-identical and passes all `test_assets.py` / `test_command_assets.py` forbidden-phrase guards.
5. Verify U5 touches strictly the 5 release-prep files and `CHANGELOG.md` carries the exact **Preparation status** disclaimer without claiming publication or `v4.9.12` release parity.

---

## 6. TEST Phase Ordered Verification Matrix (Final Frozen `HEAD` after `U5`)

All CLI invocations use `PYTHONPATH=<wt>/python/src` and isolated `/tmp` `HOME`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`, `DSH_HOME`, `ANTIGRAVITY_CONFIG_DIR` (cleaned up on exit). All Python `pytest` runs use `uv run --offline --no-project --isolated --python <3.12|3.14> --with pytest` to enforce a **100% PyYAML-free** environment (`importlib.util.find_spec("yaml") is None`) and avoid `.venv`'s stale main-checkout editable install.

| Order | Surface | Exact Command (from worktree root) | Acceptance Gate |
|---:|---|---|---|
| **1** | Vendor pin & manifest | `PACT_PYTHON=/usr/bin/python3.12 tools/check-vendor-pin.sh` and `PYTHONPATH=$PWD/python/src /home/ubuntu/projects/pact-harness/.venv/bin/python -m pact_harness upstream verify --plugin-root $PWD/vendor/pact-plugin/pact-plugin` | Pin OK `v4.9.12` (`1e25abdf...`); `0 errors`; 35 regs, 14 env reads, 73 artifacts. |
| **2** | Conformance, corpus replay & parity | `… -m pact_harness conformance`; `… corpus replay harness/corpus/pact-4.9.9.json --plugin-root …`; `… corpus replay harness/corpus/pact-4.9.12.json --plugin-root …`; `… conformance --parity` | 53/53 checks `0` failures, 35/35 exercised; 0 changes vs `4.9.9` & `4.9.12` corpora; 53/53 parity cells byte-identical. |
| **3** | Playbook build & Antigravity strict validate | `… playbook build --platform {dsh,antigravity,kimi-code} --out /tmp/... --json`; temp `install antigravity` (global & workspace) + `agy plugin validate --strict /tmp/.../plugins/pact` | `dsh` & `antigravity` `warnings: []`; `agy` passes with `skills 34 · agents 13 · rules 1 · hooks 1 · mcpServers 1`, 11 splits, 0 symlinks, `rules/AGENTS.md <= 24,000` B. |
| **4** | Release-lane PR readiness (`contract.yml`) | `python3 tools/release_lane.py check-pr --root . --tags-file <tab-separated-tags-with-v0.13.1>` and `python3 tools/release_lane.py notes --root . --version 0.13.2 --out /tmp/notes-0.13.2.md` | Exit `0`; `ready: true`, `version: "0.13.2"`, `max_tag: "v0.13.1"`; nonempty `v0.13.2` notes written to `--out`. |
| **5** | State-contract auditor selftest | `PACT_PYTHON=/usr/bin/python3.12 PACT_STATE_CONTRACT_LANE_OUT=/tmp/... tools/state-contract-lane.sh --selftest` | 10/10 checks OK, 0 failed, 0 not run. |
| **6** | Node / DSH full suite | `env -u CLAUDE_CONFIG_DIR -u PACT_ADAPTER PACT_HOME=/tmp/... HOME=/tmp/... node --test adapters/dsh/test/*.test.js` | `≥ 591 + new` pass, **0 fail**, ≤ 2 skipped (same 2 Linux macOS-ASAR skips). |
| **7** | Kimi Code host suite (PyYAML-free, 3.12 & 3.14 `-W error`) | `uv run --offline --no-project --isolated --python 3.12 --with pytest python -W error -m pytest adapters/kimi-code/tests -q -p no:cacheprovider` (and repeat `--python 3.14`) | `≥ 104 + new` passed, 0 warnings, 0 failed, 0 skipped on both 3.12.3 and 3.14.10. |
| **8** | Dual-Python `-W error` targeted smoke (`3.12.3` + `3.14.10`) | Isolated PyYAML-free `python -W error -m pytest` on `test_decode.py`, `test_prose_declarations.py`, `test_playbook.py`, `test_playbook_dsh_notes.py`, `test_antigravity_conformance.py`, `test_kimi_code_conformance.py`, `test_docs_claims.py`, `test_docs_evidence_ledger.py`, `test_version.py`, `test_release_lane.py`, `test_parity_evidence.py`, `test_claim_matrix.py`, `test_gate_matrix.py`, `test_docs_unsupported.py`, `test_state_contract.py` | 0 warnings, 0 failures on both 3.12.3 and 3.14.10; confirms `_verify_pinned_archived_r38_bytes` green and `yaml is None`. |
| **9** | Doctor tier gates (`contract.yml:150-154`) | Stripped `env -i … doctor --require-tier T0` AND isolated `doctor --adapter antigravity --require-tier T2` | Both exit `0` with `0 error(s)`, vendor `v4.9.12` (`1e25abdf`), Antigravity parity matrix valid. |
| **10** | Full Python suite (final frozen commit) | Quiet worktree (or pristine `/tmp` clone of final commit — prevents `test_parity_evidence.py` mid-fixture fingerprint shift), isolated `env -i`, PyYAML-free Python 3.12.3: `pytest python/tests -q -p no:cacheprovider -rs` (~18–20 min) | Collected `== P8_COLLECTED`; passed `== P8_COLLECTED - 1`; skipped `== 1` (`test_session_journal_invariants.py:445`); xfailed `== 0`; failed `== 0`. |
| **11** | Upstream PACT suite (`tools/run-upstream-tests.sh`) | Local only if `constraints-ci.txt` wheels + HF cache available; otherwise explicitly deferred to GitHub Actions `contract.yml` | **Honesty rule:** offline host lacks cached `pytest-randomly` and warm HF model cache — report truthfully as deferred to CI unless actually executed. |
| **12** | Final git & diff hygiene | `git status --short`, `git log --oneline f2194a3..HEAD`, `git diff --stat f2194a3..HEAD` | Clean working tree; no `/tmp` scratch tracked; clean commit sequence `U0 → U1/U2/U3 → U4 → U5`; frozen R38 bytes and `vendor/pact-plugin` working tree untouched. |

---

## 7. Risks, Trade-offs & Mitigations

1. **Concurrent worktree mutation during `test_parity_evidence.py`:** `closure_candidate` hashes the entire worktree via `_source_tree_fingerprint(ROOT)` at fixture setup and again during `test_verify_closure_*`. *Mitigation:* never run `test_parity_evidence.py` or the final full Python suite concurrently with file-writing CODE units; run final TEST Order 10 on a quiet frozen commit (or pristine `/tmp` clone).
2. **`tools/sync-upstream.sh` exit-3 partial mutation hazard:** `sync-upstream.sh:108-127` rewrites `pact-pin.json`, `upstream-surface.v1.json`, and `vendor/pact-plugin` before exiting `3`. *Mitigation:* U0 runs `sync-upstream.sh` alone, inspects `git status` / `git diff` unconditionally on non-zero exit, and commits U0 cleanly before parallel units spawn.
3. **Kimi Code prose drift against `test_assets.py` / `test_command_assets.py`:** Copying raw upstream #1760/#1775 paragraphs directly into `adapters/kimi-code/` would trip forbidden tokens (`TaskUpdate`, `SendMessage`, `CLAUDE_CONFIG_DIR`, `alongside coders`, bare `/wrap-up`, etc.) or break `skills/<name>.md == commands/<name>.md` body parity. *Mitigation:* C3 enumerates the exact 11 Kimi markdown files to adapt (and 12 files explicitly frozen), requires byte-identical command/skill mirrors, and gates U3 on the full Kimi host suite.
4. **Accidental deletion of dated PR #65 `"PACT v4.9.9"` / `"c56c722b"` snapshots:** Blind replacement in `README.md` or `docs/roadmap.md` would fail `test_docs_claims.py:5186-5187`, while leaving a literal `harness/corpus/pact-4.9.9.json` in `docs/progress.md` fails `test_docs_claims.py:362-375`. *Mitigation:* C6 spells out exact line-level retention and rephrasing contracts for every file.
5. **Accidental new `pytest.skip` site breaking `P8_SKIP_INVENTORY == 119`:** Introducing a new skip guard for vendored plugin discovery in new Python tests breaks `test_docs_evidence_ledger.py:1396`. *Mitigation:* Zero-New-Skip-Site Invariant enforced across U1–U5 and audited by `pact-auditor`.
6. **Unbundled `scripts/review_scratch.py` on Antigravity & `upstream/inspect.py` `scripts/` blind spot (D-07, D-08):** Retained intentionally for scope containment; global Antigravity installs continue resolving `{plugin_root}/scripts/review_scratch.py` via `SessionStart`, workspace installs use `${PACT_PLUGIN_ROOT}/scripts/review_scratch.py`, and `inspect.py` script hashing/env-scanning is tracked as a dedicated post-absorption follow-up.
7. **Auto-release on merge to `main`:** U5 prepares `v0.13.2` strictly so `contract.yml` `check-pr` passes on a pull request. Because merging a PR with `0.13.2` into `main` automatically triggers `.github/workflows/release.yml`, no teammate or orchestrator may push, open a PR, merge, or tag without explicit user approval.
