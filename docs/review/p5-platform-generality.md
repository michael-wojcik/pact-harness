# P5 — platform generality review record (G-15..G-19, G-23..G-25)

Review of the P5 implementation on branch `p5-platform-generality` (base `c8f3c98`; head `c508243` at this record). Design: `docs/architecture/p5-platform-generality.md`; ABI spec: `docs/architecture/abi.md`.

**Status:** merged in PR #14 (`ed84298`) and released as `v0.6.1` (with the `0.5.1`→`0.6.1` manifest bump on `p5-close-docs`). The `v0.6.0` tag on `ed84298` carries `0.5.1` manifests and was never released — see the release state in `docs/roadmap.md`; the P5 release is `v0.6.1`. Release counts: `docs/progress.md`.

## 1. Scope reviewed

- **G-15** playbook prose declarations (`playbook/prose_declarations.py`, `compile.py`, `pact playbook build` notes) and the 131/15 pinned counts.
- **G-16** approval mapping (bridge `decisions.js`, `approval.test.js`, gate-matrix witness tokens) — including the G-47 precedence fix.
- **G-17** tier honesty (`generic`→`mcp` alias, T0 amendment, declaration tests).
- **G-18** the ABI contract suite (`docs/architecture/abi.md`, spec-only host, engine `hook_env` wiring, negative controls, import-graph and kind-map witnesses).
- **G-19** supported desktop/GUI install path (`install/dsh.py`, `cli.py`, restore witness).
- **G-23/24/25** docs reconciliation (`progress.md`, `latency.md`, `plan.md`, `dsh.md`, `mcp.md`, `generic.md`, `claude-code.md`) and the canonical declaration-typed `docs/platforms/unsupported.md` bound by `test_docs_unsupported.py` and `test_docs_claims.py`.

## 2. Review round (head `6117670`)

| Lens | Verdict | Headline findings |
|---|---|---|
| Architecture | **BLOCKERS: 1** | W-ABI-3 control (b) was a local fake engine, not a control on the suite (B1); five NIT/stale-witness items (N1-N5). |
| Test integrity | **BLOCKERS: 1** | Same control-B vacuity, proven by M1-vs-M12 separation; policy-sink, synthetic-ask, W-DOCS-2, CI-job and count findings (non-blocking). |
| Python implementation | BLOCKERS: NONE | CLI-path `hook_env` change verified as intended alignment (raw→normalized, doc+test pinned); control-B tautology (non-blocking) + 3 NITs. |
| JS bridge / approval | BLOCKERS: NONE | G-47 **real reachable defect** found (shadow deny preceding an enforced deny → allow+log, reachable via bootstrap_gate's null matcher/degraded deny) + 5 NITs. |
| Cold (anonymous, diff-only) | BLOCKERS: NONE | 7 non-blocking: Claude synthetic fallback vs ABI §4 (no witness), 'both corpora' overclaim + weak corpus binding, gate-less ask vs W-APR-2, prose classification breadth, 15-vs-16 ToolPrint count, v0.5.1 forward claims, unsupported per-host claim; nits. |

The two blockers were the same defect caught independently: the third negative control could not fail. The G-47 defect was a shipped-bridge correctness finding the warm architecture test would not have reached.

## 3. Fix round (commits on the branch)

| Commit | Fix |
|---|---|
| `abe8f3d` | G-47: first-enforced-deny scan before the ask branch; two-order `[shadow,enforce]`/`[enforce,shadow]` fixture (red-first); four NITs; matrix witness tokens refreshed. |
| `205b686` | Gate-matrix docs block regenerated from the generator; G-47 row → DONE; live residuals trimmed; historical mentions untouched. |
| `d9bcafd` | Control B monkeypatches the REAL `engine.run_event` seam (zero-dispatch proof); alias normalisation (behaviour-neutral, state-root checked); `compact.pre` + doc-sourced kind map; raw-passthrough/residual documented; two real Claude divergences (raw session id, raw cwd) fixed earlier and pinned. |
| `732ea65` | Policy-row sink fixture (shadow log / enforce deny, warning-absence; two mutants kill exactly it). |
| `50c33b8` | Gate-table renderer `witness; blocked: <blockedBy>` (+ witness-only/neither cases); docs block regenerated (12/12 shadow rows carry `blocked:`); W-DOCS-2 claims test landed (8 tests, mutation-red). |
| `bc4ed33` | Design record: real witness paths, no-ABI-job deviation, Claude normalization record, 131-with-129 rationale, honest five-item status note; `abi.md` §6/§9 corrections + W-ABI-5/6 rows; progress counts refreshed (710/191 at that head). |
| `4afed06` | NIT wording residuals: §11 R1 'engine path after the Claude normalization'; §3 deny/defer whole-cell honesty. |
| `6462e60` | W-APR-2 models the real gate-less decoded ask (per-gate entries inert; global `off` the only switch, rule-level drop + sink zero-listener behavior documented). |
| `03b8d5f` | Cold-lane honesty: corpora claim corrected (verdict committed; upstream corpus is a CI/recorder artifact not committed for this pin — G-53); **all seven** v0.5.1 forward claims → 'prepared (PR #13, tag pending)'; `unsupported.md` states the Claude-vs-DSH difference and that `mcp` claims nothing; ABI object-level/re-serialisation/bridged-mode wording; 15-body/16-document ToolSearch distinction (registry untouched); G-47 reachability and stale roadmap lines refreshed. |
| `c508243` | Claude synthetic fallback DECLARED outside §3.2/§4 with a 3-test witness pinning its current shape and asserting it is **not** §4-equal; verdict-corpus binding now asserts `pactVersion` AND `pactCommit` (the cold probe goes red); honest upstream-state test; registry typo-passthrough docstring + tier case; redundant import removed. |

## 4. Delta verification (d9bcafd → 50c33b8, then the cold-lane fixes)

- **Test-integrity delta: BLOCKERS: NONE, all five items RESOLVED** — re-mutated independently: broken engine reds control B and the real matrix; dropping the enforce deny or the shadow log reds the sink fixture; pin/corpus/Phase-E drift reds the claims test (not tautological); renderer revert drops `blocked:` to 0. Counts reconcile exactly: Python 720 = 710 + 8 + 2; Node 192 = 191 + 1.
- **Architecture delta: BLOCKERS: NONE** — B1/N3/N4/N5 RESOLVED on property-level receipts (real-engine mutation reds the matrix; weakened control reds control B; 12/12 rendered blockers; abi.md corrections). N1/N2 remained NIT-level wording residuals, fixed in `4afed06` and **CONFIRMED** by the reviewer against its quoted sentences.
- **Cold-lane fixes** were reviewed by the owners; the ask-shape fix carried the probe receipt (tagged vs real shape), and the docs fixes re-checked the tag/PR state at edit time.

## 5. Final evidence (head `c508243`)

| Check | Result |
|---|---|
| Python suite | **724 passed** (0 failed/skipped) |
| Node suite | **192 passed** (0 failed/skipped; `CLAUDE_CONFIG_DIR` unset as in CI) |
| Contract suite | 57 passed |
| `pact conformance` | 48 checks / 24 frames / 0 failures (cold lane) |
| `check-vendor-pin` | OK PACT v4.8.41 v4.8.41 683212d4 |
| Docs/gate tests | gate-matrix 32, docs-claims 8, docs-unsupported 5, tier 9, GUI/install 10, prose 13 — all green |

## 6. Residuals and declared limits (carried into the release notes)

- **W-ABI-2** proves the spec-only host and the DSH adapter agree, not that each matches `abi.md` independently; the cold provenance audit traced every frame constant to the doc (mitigation), and the spec-only host's `legacy_stdin` remains the witness.
- **Claude synthetic fallback** is declared outside §3.2/§4 and pinned as unequal to the conforming frame; the raw passthrough is the other legacy path. No §4-equality claim is made.
- **W-APR-2 / gate-less ask**: the decoded ask has no gate; per-gate entries cannot control it; global mode is the only switch. Per-gate ask control is NOT claimed. The bridge's pre-step/turn-stop single-refusal sinks remain single-refusal (no multi-deny prompt.submit event exists today; factor before one does).
- **Upstream corpus**: `harness/corpus/upstream/` has no `pact-4.8.41.json`; the committed-upstream replay skips for this pin. **G-53** covers the sync-script harvest gap; the verdict corpus is committed.
- **Node 20 vs 26**: CI pins Node 20; local results ran on v26.13.1 — count/behaviour parity assumed, not proven.
- **GUI app-ownership** (Electron profile behavior) is UNVERIFIED — the app cannot be booted in this session; the block-only install and byte-identical restore are witnessed on copied profiles.
- **W-PROSE-1** independence = body assembly; the measurement reuses the compiler's frontmatter/exclusion helpers; the drift mutation bites.
- **Claim-list maintenance**: the W-DOCS-2 claim list is coupled to the pages' prose; a legitimate rewrite must update it (deliberate trade for a binding that can fail).
- **`harvest_root.test.js`** is not hermetic against an inherited `CLAUDE_CONFIG_DIR` (pre-existing, G-43 class; CI unsets it).

## 7. Record integrity notes

- **Shared-checkout race**: the Python coder's `abi.md` hunk was staged into the docs owner's `03b8d5f` commit. HEAD contains the declared-exception content once (verified: no duplication; the Python coder's `c508243` records the race). Reviewer must read `abi.md` at `03b8d5f`/`c508243`, not at the intermediate head.
- The two review blockers were the same defect; both were fixed by one commit (`d9bcafd`) and independently re-verified by both reviewers.
- **Board hygiene (G-32 class)**: tasks repeatedly stayed `blockedBy`/not-ready after their gate completed; the owners proceeded on explicit release. The recurring stale-edge symptom is recorded here as evidence, not fixed in P5.

## 8. Merge state

PR for P5 is opened from `p5-platform-generality` (base `main`). The branch also contains the PACT 4.8.41 absorption (merged from the sync branch) — if PR #13 (`v0.5.1`) merges first, the P5 PR diff excludes the sync material; otherwise the P5 merge carries it and #13 can be closed as superseded. **Merge is a guarded action awaiting the user's approval.** P5's own release version is `v0.6.0`.
