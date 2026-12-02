# P2 tool/agent coverage and enforcement — review record

PR: #9 (https://github.com/michael-wojcik/pact-harness/pull/9) — branch `p2-enforcement`.
Round 1 artifact: head `ad6382d`, base `origin/main` (`addb087`). Fixes for this round are in flight as tasks 75/76; the remediation head is reviewed in round 2 (see the end of this file).

## Round 1 — warm reviewers

| Reviewer | Task | Blocking | Key findings | Disposition |
|---|---|---|---|---|
| `review-arch-p2` | 71 | none (see S2) | Design conformance verified; interfaces A–E match; real-hook `git_commit_check` witness genuine; no vendor edits; T2 held. S1 native_dispatch heuristic residual undeclared; S2 `enforceGates` ids unvalidated (reproduced: typo installs, doctor clean); S3 catalog undocumented in the platform doc; S4 roadmap P2 rows + G-07 criterion absent at close; N1–N6. | Accepted. S2 ruled **blocking-class** (unknown_gate_id's set covers enforceGates) and fixed in remediation; S1/S3/S4 + N1/N3/N4/N5/N6 fixed; A3 grandfathered fallback recorded as a schema gap. |
| `review-test-p2b` | 72 | **B1, B2** | B1 catalog canonical asserted against itself; six rows diverge from the bridge mapping (`office_convert`/`recalculate`, `workflow`, `ralph`, `web_fetch`, `web_search`); deleting `run_code` mapping leaves suites green. B2 the activation-record builder has no caller test — emptying gates/services/vendorModes or dropping the wiring leaves 136/136 green. S1–S8 (pre-pass ordering unwitnessed, availability one direction, RunCode missing from MUTATING_TOOLS, flaky capturedAt test, ambient DSH home in doctor tests, gate block not adapter-scoped, matrix-unavailable branch untested, dshHook unvalidated). | Accepted as blocking and folded into remediation (declared-only classification + general binding test; builder factored and unit-tested; S1–S8 accepted). |
| `review-backend-p2` | 73 | none | S1 per-gate enforce does not inherit P5 fail-closed (measured); S2 drift reports only changed values, added/removed entries unwitnessed, activation-only entries mislabelled `profile`; S3 pact mode edit non-atomic and OSError escapes as a traceback; S4 six catalog canonical claims diverge; N1–N6. | Accepted. S1 ruled **P5 = every effectively-enforced gate** and fixed; S2/S3 fixed; S4 → declared-only + binding test; N2/N4/N5/N6 fixed, N1/N3 recorded. |
| `review-security-p2` | 74 | **B1, B2** | B1 PTC's enforce-mode allowed band does not bound command execution or network: seatbelt is `(allow default) (deny file-write*)`, bwrap has no `--unshare-net`, so a PTC program can force-push with no gate verdict. B2 `terminal_send` staging: `submit:false` writes text without Enter, the later Enter executes it while the gate saw only the fragment. S1–S5 (renamed dispatch tool invisible, P5 per-gate, cua un-gated command channel, pact mode input handling, one-command downgrade); N1–N4. | Accepted. B1 ruled **fix by refusing the transport unconditionally in enforce** (exec/network declared unbounded); B2 fixed by synthesizing the gate-visible command from `text` even when `submit:false`; S2/S4/S5/N1/N4 fixed; S1/S3 and residuals declared in docs. |
| `test-p2` (verify-only) | 70 | resolved | F1 (reinstall clobbers the gates table) CONFIRMED RESOLVED at `ad6382d`; one test reclassified as a positive control; declined item 1 (reinstall also resets `mode`/`enforceGates`) registered as a new gap at close. | Accepted. |

## Round 1 — cold lane (verbatim)

Spawned as `agent-3`; placeholders: worktree `/Users/mj/Sites/pact-harness`, base `origin/main`, head `ad6382d`, scratch `/tmp/p2-cold-scratch`.

🛠️: Cold review of `ad6382d` (`git diff origin/main...ad6382d`, 25 files, +5551/−95), reviewed from the code/tests/docs at `ad6382d` only.

## What the diff claims to do

Derived from the diff alone:

1. **Per-gate enforcement table (G-20).** `gates: {gate: off|shadow|enforce}` joins `mode`/`enforceGates` in the bridge config (`adapters/dsh/index.js:56-88`). Resolution is "explicit entry wins, else global mode, `enforceGates` promotes only under shadow" (`adapters/dsh/lib/decisions.js:39-65`). `off` is claimed to drop that gate's directives at **every** render sink without logging (`decisions.js:71-80`); pre/post/pre-step/turn-stop all filter (`index.js:1106,1119,1144,1287`). Docs claim `pact mode` reads/edits the table in the DSH profile, install seeds `gates: {}`, and reinstall preserves edits (F1).
2. **Two policy rules before the hook round (G-07/G-08).** `run_code_capability` denies the PTC transport in enforce mode when the resolved sandbox is wider than workspace-write or unresolvable (fail-closed); `native_dispatch` denies native dispatch channels that carry PACT roster/persona semantics, allowing `pact_agent` and the anonymous subagent lane (`decisions.js:147-232`, `index.js:1085-1111`).
3. **Conformance SSOT (G-10).** `docs/conformance/gate-matrix.json` (12 hook gates + 2 policy rows, promotion policy P1–P6, mode/parity/witness) is rendered into `docs/platforms/dsh.md` and checked by `pact doctor` against the vendored `hooks.json` registry, emitted event kinds, profile/activation drift, and weakening `PACT_*_MODE` env knobs (`conformance/gates.py`).
4. **Tool catalog (G-22).** `adapters/dsh/lib/tool-catalog.json` + `conformance/catalog.py`: every mutating canonical is mapped to a gate or declared exempt with a reason; snapshot completeness; live drift warns; the JS test binds the catalog's `channel: dispatch` rows to `DISPATCH_CHANNELS`.
5. **Activation record (F8) + G-21.** Record gains `gates`, `tools {capturedAt,names}`, `services`, `vendorModes`; tool definitions captured on `agent/created`; doctor errors when `agentTeams` is not mounted.
6. **Tests:** real vendored hooks through the worker (force-push, staged secret), JS wire tests for mode/policy, Python tests for matrix/catalog/mode/install/doctor, docs-block equality, and a matrix mutation that must fail.

## Findings

### Blocking

**1. The per-gate table can only ever see `deny` directives, so most of the claimed `off`/`enforce` behavior is unreachable — and the tests that prove it exercise a wire shape the contract forbids.**
- `adapters/dsh/lib/decisions.js:77-80` filters/keys on `directive?.rule`; `index.js:1126` and `index.js:1287-1288` apply the per-gate rule to `block.rule`.
- In `pact.directive.v1`, `rule` is allowed **only** on `deny` (`python/src/pact_harness/contract/directives.py:69-79`; `contract/schema/directive.v1.json:35-40` vs `:63-92`). `python/src/pact_harness/runtime/decode.py:147-172` sets `rule=hook` for deny, but emits `block`, `inject` and `notify` with **no gate attribution at all** (inject carries only `source`; notify/block carry no hook).
- Consequently, in production `directive.rule === undefined` for those kinds, and `modeOf(undefined, settings)` resolves to the **global** mode (`decisions.js:47-65`).
- Concrete failures: with `pact mode --gate dispatch_gate=off`, the vendored dispatch_gate in its default WARN mode emits `additionalContext` (`dispatch_gate.py:1027-1032`) → decoded as `{kind:'inject', source:'dispatch_gate'}`, which `visibleDirectives` keeps, so the advisory the user silenced is still injected. `pact mode --gate stop_background_gate=enforce` steers nothing: the Stop hook emits `{"decision":"block"}` (`decode.py:158-160`), `block.rule` is undefined, `shouldEnforce` falls back to the shadow global mode, and the turn end is only logged. `pact mode --all off` still renders advisories and logs "would have refused the turn end".
- The tests that assert otherwise (`adapters/dsh/test/wire.test.js:1186-1268`) pass `rule` on `inject`/`block` envelope objects. That shape cannot come from the Python runtime: I confirmed `Directive(kind='block', reason=..., rule=...)` and `Directive(kind='inject', ..., rule=...)` raise "field(s) ['rule'] do not belong to kind ...". The tests therefore validate a replica, not production behavior. A fix requires either attributing addititive/block directives (inject already has `source`; block/notify would need a contract change) or withdrawing the "off drops at every sink" and "turn-stop honours the table" claims.

### Suggestions

**2. P5 fail direction only holds for global `mode: enforce`, not for the per-gate enforcement the matrix promotes.**
`index.js:821-831` denies on a harness-unavailable failure only when `settings.mode === 'enforce'`; otherwise it emits a notify. The default install runs `mode: shadow` with `enforceGates: [merge_guard_pre, git_commit_check]`, and the matrix lists those two as `mode: enforce, parity: proven` (`docs/conformance/gate-matrix.json:55-56,83-84`) under a promotion policy whose P5 is "an unreachable harness denies in enforce mode" (`:27-31`). Concrete scenario: worker cannot start; a force-push or staged secret passes with a notify, because the enforced gates are enforced per-gate, not by global mode. Either the fail-closed path should trigger when any gate is enforced, or P5 should be stated as global-mode-only.

**3. `pact doctor`/`pact mode` cannot report global-mode changes and mis-reports `mode: off` deployments.**
`gates.py:491-544` resolves an explicit profile entry first and otherwise takes the activation record's `__global__`/`__enforce_gates__`; `gates.py:620-630` only warns on drift for **per-gate explicit entries**. The docstring claims "the doctor compares the two and warns on drift" (`gates.py:9`), but profile `mode`/`enforceGates` are never compared. Reachable via the new F1 behavior: `install/dsh.py:336-341` preserves the gates table across reinstall, while `apply()` returns before writing any activation record when `mode: off` (`index.js:1344-1347`). So `pact install dsh --mode off` after `pact mode --all enforce` leaves `mode: off` plus 14 explicit enforce entries → `pact doctor` reports 14 enforced gates and exits 1 with `gate_enforced_without_parity`, even though the bridge never wires at all. I verified: `evaluate_matrix(profile={"mode":"off","gates":{"worktree_guard":"enforce"}})` yields `failures=('gate_enforced_without_parity: worktree_guard',)` and `enforced=('worktree_guard',)`. A stale activation record makes the same session report the previous run's modes instead of `off`.

**4. The tool catalog records "gated" for channels no gate can refuse.**
`tool-catalog.json:428-434` maps `send_message` → `bootstrap_gate`, but bootstrap_gate's `_BLOCKED_TOOLS` is `{Edit, Write, Agent, NotebookEdit}` (`vendor/.../bootstrap_gate.py:359-364,741-747`); `SendMessage` is always allowed. `tool-catalog.json:854-876` maps `office_convert`/`office_recalculate` to canonical `Write` and gate `bootstrap_gate`, but `adapters/dsh/lib/tools.js:11-45` has no `office_convert` mapping — `canonicalize('office_convert')` returns `'office_convert'` (I verified with node), so the hook frame carries an unclassified tool name and bootstrap_gate allows it. `conformance/catalog.py` only checks that the gate's matcher admits the declared canonical (`gate_does_not_match_tool`), and `bootstrap_gate` has a null matcher, which admits everything. The doctor therefore prints "gated 16" and `failures == []` for coverage that is assertion-only; the two office rows at least carry `evidence: unverified` (a warning), but `send_message` is `evidence: source` with no warning. This is the G-22 "coverage by assumption" failure class the catalog exists to catch.

### Nitpicks

**5. `agent/created` renders session-start directives without `visibleDirectives`** (`index.js:1253-1261`), contradicting `decisions.js:73` ("Every render sink goes through this"). Harmless today only because additive directives carry no gate id (finding 1); it is the same gap at a fifth sink.

**6. Dead/lenient code in the new conformance modules.** `Catalog` is never instantiated and `by_native` in `evaluate_catalog` is computed but unused (`conformance/catalog.py:78-95,266`); `evaluate_catalog`'s `source` parameter is unused; both new row parsers accept and silently ignore unknown keys (a typo in an optional matrix/catalog field like `sideEffects`/`reason` disappears). No runtime effect, but the SSOT claims strictness it doesn't implement.

**7. Source attribution for activation-recorded explicit modes** — `gates.py:519-521` returns an activation-recorded per-gate mode labelled `"profile"`, so `pact mode`/doctor can attribute a value to the current patch that the patch does not contain.

## Merge-block

**Finding 1 blocks merge**: the diff's central per-gate contract ("`off` drops the gate's directives at every render sink", "turn-stop honours the table") is not delivered for `block`/`inject`/`notify` directives, and the four tests that assert it pass an envelope shape the wire contract rejects. Either the directive contract/pipeline must carry gate attribution for those kinds, or the mode-table claim and those tests must be withdrawn. Nothing else independently blocks.

## Open questions I could not settle from the diff

- The host service contracts are unverifiable here: does `ctx.tools.definitions()` return the PTC SDK tool set (the 52 names in the catalog snapshot) or the outer model-facing set, and does `sandboxPolicy.resolve({session})` have that shape? If the latter is wrong, enforce mode denies every `run_code` call with "cannot resolve the DSH sandbox policy"; if the former is wrong, the doctor's live-drift warnings are noise.
- Is denying `subagent_fork`, `ralph` and `workflow` outright in enforce mode intended for non-PACT uses of those host channels, or should only PACT-marked spawns be refused? The diff's reason strings imply the former; nothing in the reviewed files settles the intent.
- When global `mode: off` and an explicit `gates[id]: enforce` coexist, which wins? `apply()` says off wins (no wiring); `modeOf`/`_resolve_mode` say the explicit entry wins. Docs (`docs/platforms/dsh.md`) state both in adjacent sentences.
- Is `send_message → bootstrap_gate` intended to mean "the hook is invoked" rather than "the gate can refuse"? The catalog schema has no field that distinguishes those, and the checker does not.

## Coverage boundary

**HEAD/status receipt:** before and after every reported test command, `git rev-parse HEAD` printed `ad6382db489874584a1608a531445acc6d3bf96e` and `git status --porcelain --untracked-files=all` printed only `?? docs/review/p2-enforcement.md`. Since HEAD was `ad6382d` and the only status entry is the untracked `docs/` tree, no `ad6382d` clone was needed and the worktree runs stand.

**Commands run:** Python — `env -u CLAUDE_CONFIG_DIR PATH=<node-bin>:$PATH PYTHONPATH=python/src /Users/mj/.pyenv/versions/3.14.6/bin/python -m pytest python/tests -q` → **459 passed, 1 skipped** (118.76s). JS — `env -u CLAUDE_CONFIG_DIR /Users/mj/.dsh/dsh-runtimes/dsh-primary-runtime/dependencies/node/bin/node --test 'adapters/dsh/test/*.test.js'` → **136 pass, 0 fail, 0 skipped** (2.0s). Both suites pass, including the four tests in finding 1 — they pass because their directive shape is synthetic.

**Read:** every changed code/test/data path except one: `adapters/dsh/{index.js,lib/decisions.js,lib/events.js,lib/tool-catalog.json,test/tool_catalog.test.js,test/wire.test.js,test/worker.test.js}`, `docs/conformance/gate-matrix.json`, `docs/plan.md` (diff), `docs/platforms/dsh.md` (diff), `python/src/pact_harness/{adapters/dsh.py,cli.py,conformance/catalog.py,conformance/gates.py,install/dsh.py,install/modes.py,runtime/vocabulary.py}`, and all seven changed/new Python test files; plus `contract/directives.py`, `contract/schema/directive.v1.json`, `runtime/decode.py`, `runtime/registry.py`, `adapters/dsh/lib/tools.js`, vendored `hooks.json`, `bootstrap_gate.py`, and `pact_config.py` for evidence. Node/python one-line probes (canonicalize, `visibleDirectives`, `Directive` construction, `evaluate_matrix` off-mode) were read-only and wrote no worktree files.

**Not examined:** `docs/architecture/p2-enforcement.md` — the one changed path whose diff hunk I did not read; barred by the brief's AVOID-by-path rule (author's design narrative). Also not read: the untracked `docs/review/p2-enforcement.md` (avoided path), and unchanged regions of large pre-existing files (`index.js`, `cli.py`, `install/dsh.py`) beyond the hunks and surrounding code needed.

**Not run:** no lint gate (none configured); `tools/memory-lane.sh` and `tools/orchestration-lane.sh` deliberately not run per the brief; no worktree mutation/staging/commit.

## Round 1 dispositions

All four warm reviews and the cold report were run on `ad6382d`; the worktree changes the test reviewer noticed mid-round were the in-flight remediation edits, not part of the reviewed artifact.

- **Cold blocking finding 1** (per-gate table sees only `deny`; tests use a shape the contract forbids): fixed by extending the directive contract with an optional `gate` attribution on `inject`/`notify`/`block`, decoded from the emitting hook (design A11); the bridge keys on `directive.gate ?? directive.rule`; the four tests were rewritten to the production shape.
- **Cold finding 4** (`send_message`/`office_*` "gated" claims assertion-only): fixed — those rows become exempt with reasons; office rows are catalog-declared only (no bridge canonical mapping), matching the design's updated A10.
- **Cold finding 2 / backend S1 / security S2** (P5 only for global enforce): fixed — `ask()` fails closed when any gate is effectively enforce.
- **Cold finding 3 / backend S2 / security N4 / cold nitpick 7** (drift only for changed per-gate values; activation-sourced rows labelled `profile`; `mode: off` mis-reported): fixed — added/removed entries warn, activation rows get their own source, global `mode`/`enforceGates` compared, and `mode: off` reports every gate off with per-entry warnings instead of parity errors.
- **Cold nitpick 5** (session.start sink): fixed.
- **Cold nitpick 6 / backend N1 / arch N5/N6** (dead code, lenient parsers, missing import): fixed.
- **Security B1/B2**: fixed as above; exec/network and PTY history-recall/control-sequence residuals are declared in the design and platform doc.
- **Security S1** (renamed dispatch tool invisible): declared residual beside the matrix row.
- **Security S3** (`cua` un-gated command channel): catalog reason states it.
- **Security S4** (pact mode traversal / unvalidated ids / YAML injection): hardened (single-component profile, id format validated without a matrix, YAML escaping).
- **Security S5** (one-command downgrade of a proven gate): `pact mode` refuses `off` for a `parity: proven` gate without `--force`; doctor warns.
- **Arch S3** (catalog undocumented): platform doc gains a catalog section.
- **Arch S4** (roadmap rows + G-07 criterion at close): flipped/amended in this PR before merge.
- **Arch S2** (enforceGates validation): fixed and ruled blocking-class.
- **Test B1/B2/S1–S8**: all accepted and folded into the remediation.
- **Backend N3/arch N3** (`run_code` availability `packaged`): row reason now says "reachable transport, absent from the PTC bindings snapshot".
- **F1 declined item 1** (reinstall resets `mode`/`enforceGates`): registered as gap **G-44** at close.

## NOT RUN (never asserted)

- The two model-lane live witnesses from design §9: the `wait_filler_gate` probe inside `run_code` and a native named spawn denied in a throwaway profile — no credential in this lane.
- The PTY root-side staging confirmation (open a terminal, send text with submit:false, send Enter, read it back) — subagents cannot open terminals; the fix is proven at the engine level instead.

## Round 2 (remediation)

Fixes land in tasks 75 (JS) and 76 (Python) plus the lead's design/doc edits; round 2 re-runs the four warm reviewers verify-only and the cold lane on the remediation head, whose receipts are appended below.
### Round 2 cold lane

Round 2 artifact: head `2e3a28e`, base `origin/main`. Cold first-round reviewer spawned as `agent-4`; placeholders: worktree `/Users/mj/Sites/pact-harness`, base `origin/main`, head `2e3a28e`, scratch `/tmp/p2-cold-scratch2`.

Warm verify-only re-review tasks: 77 (arch), 78 (test), 79 (backend), 80 (security).
