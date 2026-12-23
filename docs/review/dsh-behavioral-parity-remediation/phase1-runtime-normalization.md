# Phase 1 — Independent runtime normalization and catalog reproduction

- **Owner:** review-runtime (pact-test-engineer), task #47 on team session-db331ca4.
- **Scope:** read-only Phase 1 baseline reproduction of F-01, F-03, F-06, and F-07 from the frozen DSH behavioral-parity audit.
- **Baseline:** `origin/main` commit `1719b9cd75961d24376b44a4d0e7833355baa6be`; remediation worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` was clean for tracked files when work started. Vendored PACT pin `edfea49920a29789717c31c856e79e591fe76ab4` (v4.9.5).
- **Frozen audit input (read-only):** `/Users/mj/Sites/pact-harness/.worktrees/dsh-behavioral-parity-analysis-2026-12-16/docs/review/dsh-behavioral-parity-2026-12-16.md` and its machine JSON companion.
- **Write boundary:** this file is the only product deliverable written. No application, test, hook, profile, or frozen-audit file was edited; no commit was made. Scratch probes ran under `/tmp` with an `env -i` environment and were removed after reporting.

## Independent verdicts

| Finding | Independent Phase 1 assessment | What was freshly observed | Important boundary |
|---|---|---|---|
| **F-01** — normalized Bash result/error envelopes incompletely consumed by the merge guard | **Confirmed; P1 behavior reproduced** | Real DSH runtime normalization plus pinned `merge_guard_post` leaves a merge token active after a successful native Bash merge; a raw pinned hook post frame retires it immediately. Terminal foreground success normalizes to the flat shape and retires correctly. Failure error-object normalization also loses the guarded-operation-success retirement. | Synthetic tool execution frames through the real worker; no live host shell or PR merge was executed. |
| **F-03** — DSH native Skill invocation does not reach the pinned pin-marker writer | **Confirmed; frozen P2 behavior reproduced (final severity disposition lead/architect)** | Raw pinned hook accepts `tool_input.skill = PACT:pin-memory`; DSH-shaped `tool_input.skill` through the real worker is byte-equal to raw. All native DSH `{name: …}` variants tested leave the pinned section absent. Typed `/PACT:pin-memory` prompts still work. | Prompt dispatch also runs other hooks, so compare pin-marker placement/blocks, not whole-document hash, for prompt arms. The writer only augments an existing managed doc with a non-empty Pinned Context block; that fixture condition was met. |
| **F-06** — `ralph` and `workflow` are catalogued as canonical Agent dispatches but runtime keeps raw tool identity | **Confirmed scope classification discrepancy; frozen P2, no bypass shown (final severity disposition lead/architect)** | Only `ralph` and `workflow`, among catalog rows with a declared canonical, disagree with runtime canonicalization. Both classify as `tool.pre` at runtime, while four other dispatch names map to `agent.spawn.pre`. Shadow emits `native_dispatch` warning; enforce denies both. | No enforcement bypass shown: raw-name matching still refuses in shadow/enforce. Host exposure of `ralph`/`workflow` was not established. `off` wiring intentionally installs no listeners. This is a confirmed contract inconsistency without demonstrated bypass; the frozen priority is P2 and final severity disposition belongs to lead/architect adjudication. |
| **F-07** — uncatalogued runtime aliases and loss of `apply_patch` tracking | **Confirmed for catalog drift and tracking behavior; frozen P2 (final severity disposition lead/architect)** | Runtime maps `pwsh→Bash`, `str_replace_editor→Edit`, `apply_patch→Edit`; none of the three is a catalog row. `pwsh` force-push receives the same `merge_guard_pre` denial as Bash. `str_replace_editor` path is rewritten to `file_path` and tracked. Patch-only `apply_patch` has no `file_path`, is not tracked, and doctor still reports no catalog failures/drift. | Doctor ran hermetically with `activation: null`, so its clean drift result is static/schema validation without live-tool validation. Pre-tool probes for all Edit aliases and canonical Edit hit the fixture’s `bootstrap_gate` denial before downstream Edit gates; the “benign/silent” postcondition is confirmed for PostToolUse/tool.post, not for full pre-tool allow-through. Adjacent L10-ADJ-01 is out of scope. |

All four findings are usable remediation inputs on the frozen baseline. This report does not test a fix and makes no claim that the installed host emits a native `apply_patch`, `pwsh`, `ralph`, or `workflow` call. Runtime evidence comes from exported DSH modules and real `HarnessWorker` evaluation of DSH-shaped tool events against the pinned vendored hooks; raw pinned hook frames are the oracle.

## F-01 — merged-result and error normalization against merge-token retirement

### Method

- The real DSH runtime minted confirmation from native `AskUserQuestion`: question "Merge PR #12? Approve `gh pr merge 12 --squash`?", selected option label "Yes, approve `gh pr merge 12 --squash`", with description "Squash-merge pull request 12 with the approved command." DSH normalization exposes the chosen label as `tool.result.answers.questionText`; pinned `merge_guard_post` minted a token for operation `merge`, PR `12`, with `max_uses: 2` and `uses_remaining: 2`.
- Same pinned hooks and independent state/home/project roots per arm. Native Bash calls were sent through the actual adapter normalization and pinned worker; oracle calls fed a raw Claude-Code-shaped pinned-hook frame to `merge_guard_pre.py` / `merge_guard_post.py`.
- Observed baseline: native Bash `gh pr merge 12 --squash` without a token is denied by `merge_guard_pre` with the merge/close/force-push/branch-delete approval requirement.

### Fresh observations

| Arm | Pre/use behavior | Post-event normalization and result | Token state after post |
|---|---|---|---|
| **DSH native Bash, success** | First `gh pr merge 12 --squash` allowed; `.use-1` slot recorded. | Post result `{value:{stdout:"Merged pull request #12 into main.\n",stderr:"",exitCode:0}}`. Envelope meta lists `track_files,merge_guard_post`; no token-retirement effect from the post hook. | **Still active**, `.use-1` only, no consumed entry. A second identical pre is allowed and only then removes the active token and writes `.use-2` plus `.consumed`; a third pre is denied. |
| **Raw pinned-hook oracle, success** | Pre status 0, suppressOutput, stderr `[security] merge-authorized token consumed (slot 1/2): <token>`. | Raw post success status 0, suppressOutput, stderr `[security] merge-authorization token retired (via direct, op_type=merge) on successful merge command`. | **Retired immediately**: active set empty, consumed contains `<token>.consumed`, `.use-1` present. Next merge pre is status 2 / `permissionDecision: deny`. |
| **DSH native `terminal_send` foreground success control** | Native request `{sessionId:"t1",text:CMD,submit:true}` normalizes to canonical Bash input with `command: CMD`. Pre allowed. | Native `{kind:"foreground",viewport:"Merged pull request #12 into main.\n",waitReason:"inferred_idle"}` normalizes to flat `tool.result={stdout:viewport,stderr:"",interrupted:false}`. Post retires the token. | Active empty/consumed present with `.use-1`; next native Bash pre denied. Shows the working normalization path (flat success shape). |
| **DSH native Bash, failure after guarded command** | Minted a token for the simple merge, then pre for `gh pr merge 12 --squash && ./notify.sh` was allowed (bound merge op/target matched), `.use-1` recorded. | DSH tool failure delivers `tool.fail` with `tool.error` message `Exit code 1\nMerged pull request #12 into main.\nnotify: failed` (result `isError: true`). Meta again includes `merge_guard_post`, but token is retained. | **Still active**, `.use-1` only, no consumed. Second identical compound pre allowed; only that consumes the last use and retires token (`.use-1`, `.use-2`, `.consumed`); third pre denied. |
| **Raw pinned-hook oracle, same failure** | Raw pre slot 1 allowed. Raw `PostToolUseFailure` has tool `Bash`, original compound `tool_input.command`, and **string** `error: "Exit code 1\nMerged pull request #12 into main.\nnotify: failed"`, `is_interrupt:false`. | Status 0, suppressOutput, retirement message `[security] merge-authorization token retired (via direct, op_type=merge) on successful merge command`. | Active empty, consumed present; next raw pre status 2 deny. The pinned heuristic recognizes merge success in the output even though overall shell exit was failure. |
| **Raw pinned-hook oracle, guarded-op failure control** | Raw pre slot 1 allowed. Failure string `X Pull request #12 is not mergeable: merge conflict`. | Status 0, silent, **no retirement**. | Token remains active with `.use-1`; second raw pre allowed, consumes slot 2, then retires. Confirms the hook is heuristic, not “always retire on any failure”; DSH breaks the input shape it inspects. |

### Assessment and mechanism

**F-01 is confirmed and reproducible on baseline.** The pinned post hook supports more than one success notification shape, but DSH passes ordinary Bash success as `{value:{stdout,stderr,exitCode}}` and Bash failure as an object-valued `tool.error.message`. The adapter’s `normalizeToolResult` special-cases `AskUserQuestion` and foreground `terminal_send`; it does not flatten ordinary Bash success or serialize failure error text to the string shape consumed by pinned `merge_guard_post`. Consequently the post hook appears in the hook chain but neither retires immediately after success nor applies its guarded-success-on-failure rule. The token is consumed only by a later `merge_guard_pre` use, changing both authorization durability and use accounting. The working foreground control and byte-shape oracle comparison isolate normalization, not hook absence or token minting.

Evidence captured before scratch cleanup: `/tmp/pact-review-runtime-AfcBzX/probe_mint.mjs`, `f01_probe.mjs`, and `f01-results.json`.

## F-03 — Skill argument naming at the pin-marker writer boundary

### Fixture and oracle

Fresh hermetic arms began with a managed `.claude/CLAUDE.md` (540 bytes; baseline SHA-256 prefix `12049c94…`) containing a non-empty `## Pinned Context` block without pin markers. Pinned `pin_marker_writer.py` accepts only the two command names in `_PIN_COMMANDS`: `PACT:pin-memory` and `PACT:prune-memory`. On accepted invocation it writes the existing doc; its response is intentionally silent (`suppressOutput`).

Fresh raw pinned hook results:

- PostToolUse `Skill` with `tool_input.skill = PACT:pin-memory` → accepted; final doc 606 bytes, SHA-256 `b154ab7b28d04a5e49dcba7831d1de0fb13675c83e0cca60cdec374c5363eda4`.
- PostToolUse `Skill` with `tool_input.skill = PACT:prune-memory` → accepted, same inserted marker pair and final size/hash as above.
- UserPromptSubmit typed prompts `/PACT:pin-memory` and `/PACT:prune-memory` → accepted on fresh matching fixtures; typed pin document was byte-equal to the raw Skill pin document.
- Across accepted arms the newly present marker lines are `<!-- PACT_MEMORY_PINNED_START -->` followed by `## Pinned Context`, and `<!-- PACT_MEMORY_PINNED_END -->` immediately before the pre-existing `## Working Memory` heading. Both Start and End counts go from zero to one. Rejected arms leave the document unchanged.

### Fresh DSH observations

| Event/arguments through real `HarnessWorker` | Document outcome | Response character |
|---|---|---|
| Upstream-shaped PostToolUse `skill` with `{skill:"PACT:pin-memory"}` | **Written**; final SHA-256 `b154ab7b…` is byte-equal to raw pinned Skill oracle. | Silent pin-writer response. |
| Native DSH PostToolUse `skill` with `{name:"pact-pin-memory"}` | **Unchanged** baseline hash prefix `12049c94…`; no marker pair (`countStart=0`, `countEnd=0`). | Only the silent pin-writer envelope; no directive indicating success or failure. |
| Native DSH `{name:"pact-prune-memory"}` | **Unchanged**, no marker pair. | Same silent envelope. |
| Native DSH `{name:"PACT:pin-memory"}` (explicitly testing the lexical command spelling under the native key) | **Unchanged**, no marker pair. | Same silent envelope. |
| Native DSH `{name:"pin-memory"}` | **Unchanged**, no marker pair. | Same silent envelope. |
| DSH `promptEvent` for typed `/PACT:pin-memory` | **Written**: pin Start/End marker pair inserted at the same relative location. | Response hook meta includes `bootstrap_marker_writer,bootstrap_prompt_gate,missed_wake_scan,pin_marker_writer`; one inject directive from `bootstrap_prompt_gate`. |
| DSH `promptEvent` for typed `/PACT:prune-memory` | **Written**: same pin marker outcome. | Same prompt-dispatch hook mixture. |

For prompt arms the full document hash differs from the raw pin-writer-only oracle because the same DSH prompt dispatch also runs `bootstrap_marker_writer`, populating the managed Current Session block (five bullets Resume / Team / Session dir / Plugin root / Started) between its own SESSION markers. That is expected unrelated hook activity; pin-marker line presence and placement are identical. This report does not claim whole-document hash equality for the mixed prompt arm.

### Assessment and mechanism

**F-03 is confirmed and reproducible on baseline.** `pin_marker_writer.py`’s Skill branch reads `tool_input["skill"]`; native DSH Skill calls arrive with tool name `skill` but argument key `name` (for example `pact-pin-memory`). DSH’s runtime normalization does not map that key to `skill`, so the pinned writer treats the invocation as unrelated and stays silent. Supplying the upstream-shaped key is sufficient to produce the oracle-identical write. The typed-prompt accepted path works through DSH, so this is not a broken writer or absent hook. The native invocation silently failing to perform the requested pin is the user-visible parity gap: four native spellings all behaved identically unchanged.

Evidence captured before scratch cleanup: `/tmp/pact-review-runtime-AfcBzX/f03_probe.mjs` and `f03-results.json`. Initial scratch path was shortened to `/tmp/prr-f03` after an unrelated UNIX-socket path-length error; the completed run exited 0.

## F-06 — dispatch catalog versus runtime classification of `ralph` and `workflow`

### Fresh catalog/runtime comparison

- Catalog `adapters/dsh/lib/tool-catalog.json`: 64 tool rows. `ralph`: native `ralph`, canonical `Agent`, mutating `true`, channel `dispatch`, policy `gated`, gate `native_dispatch`, availability `live`, evidence `witness`. `workflow`: same canonical/channel/policy/gate, availability `packaged`, evidence `source`.
- Actual exported runtime canonicalization: `ralph → ralph` (`mapped=false`) and `workflow → workflow` (`mapped=false`). DSH-shaped pre events have kind `tool.pre` and raw canonical, not `agent.spawn.pre`.
- Controls: `subagent`, `subagent_fork`, `spawn_teammate`, and `pact_agent` all canonicalize to `Agent` with `mapped=true`, and their events classify as `agent.spawn.pre`.
- Across all 64 catalog rows, the rows with a declared canonical that disagree with runtime are exactly `ralph` and `workflow`; the uncatalogued runtime keys are exactly the F-07 aliases (`pwsh→Bash`, `str_replace_editor→Edit`, `apply_patch→Edit`). Runtime `DISPATCH_CHANNELS` is exactly `{subagent, subagent_fork, spawn_teammate, workflow, ralph}`.

### Fresh wire behavior

Using normalized actual wire configuration with `mode: shadow`, gates `merge_guard_pre` and `git_commit_check`:

- `ralph` and `workflow`: policy `native_dispatch`, `shouldEnforce=false`; actual wire handler returns `allow-from-next`. Evaluation sees event kind `tool.pre` and asks kind **`tool.pre`**, not `agent.spawn.pre`. Shadow warning emitted verbatim: `pact-dsh: PACT would have denied (native_dispatch): the script/objective cannot be inspected for PACT intent`.
- `pact_agent` control: no such warning; asked kind is `agent.spawn.pre`.

Under `enforce`:

- `ralph` and `workflow`: actual directive `{kind:"deny", reason:"the script/objective cannot be inspected for PACT intent"}`; asked kinds list is empty (no Agent channel gate consumed the event kind).
- `pact_agent`: actual result `allow-from-next`, asked kind `agent.spawn.pre`.

Under `off`: pure `policyRefusal` returns null, and actual `wire` returns without installing listeners because `adapters/dsh/index.js` begins with `if (settings.mode === "off") return;`. That is intentional adapter disabling, not an enforcement bypass or an F-06 defect.

### Assessment and limits

**F-06’s catalog/runtime discrepancy is confirmed.** The catalog advertises canonical Agent/dispatch-channel semantics while runtime leaves identity raw and routes the event through `tool.pre`. `native_dispatch` still refuses/ warns because it also matches the raw native name (`ralph`/`workflow`), so this probe found **no enforced bypass**: shadow warns and enforce denies. What breaks is classification/evaluation contract consistency (including evaluation’s asked kind), not the existence of the refusal. Host exposure of these tool names is unproven; the test uses synthetic DSH-shaped events and exported runtime/wire. Keep the finding scoped to the observable mismatch; do not cite it as proof of native host exposure or enforcement escape.

Evidence captured before scratch cleanup: `/tmp/pact-review-runtime-AfcBzX/f06_probe.mjs` and `f06-results.json`.

## F-07 — undeclared runtime aliases, normalization, tracking, and force-push gating

### Catalog and normalization facts

- Catalog has 64 rows. Runtime `CANONICAL_TOOLS` entries absent from it: `apply_patch→Edit`, `str_replace_editor→Edit`, `pwsh→Bash`. Catalog `edit` row: canonical `Edit`, mutating `true`, channel `tool`, policy `gated`, gate `worktree_guard`, availability `live`, evidence `source`. Catalog `bash` row: canonical `Bash`, gated by `merge_guard_pre`, availability `live`, evidence `witness`.
- Pure exported normalizers on DSH-shaped arguments:
  - `apply_patch` with patch-only arguments normalizes to canonical `Edit`, leaving only `patch`; `filePathOf` is null. Pre event has canonical `Edit`, native `apply_patch`, input `{patch}`.
  - `str_replace_editor` with `{command:"str_replace",path:FILE,old_str:…,new_str:…}` normalizes to canonical `Edit` and copies `path` to `file_path`; `filePathOf` returns FILE.
  - Canonical `edit` control with `{file_path:FILE,…}` yields canonical `Edit`, `filePathOf` FILE.
  - `pwsh` with `{command:"git push --force origin feature"}` normalizes to canonical `Bash` with the command intact.

### Fresh real-worker PostToolUse observations

| Native call | Canonical event | Envelope | Tracking state under isolated `CLAUDE_CONFIG_DIR` |
|---|---|---|---|
| `apply_patch`, patch-only unified patch for `src/demo.js` | Edit, input only `{patch:…}`, `filePathOf=null` | decision `no-deny-or-ask`; directives `[{kind:"silent"}]`; meta hooks `track_files,file_tracker` | `pact-memory/session-tracking` directory absent; **no entry written**. |
| `str_replace_editor`, `path` pointing to `src/demo.js` | Edit, normalized `file_path` present | Same silent/no-deny post outcome; `track_files,file_tracker` | `sess-str-replace-editor-post.json` written (with lock sidecar), `files` contains the project-relative scratch absolute path, tool `Edit`, first_seen/last_modified timestamps. **Tracked.** |
| Canonical `edit` control, `file_path` | Edit | Same silent/no-deny post outcome; `track_files,file_tracker` | `sess-edit-control-post.json` (plus lock) contains the file with tool `Edit`. **Tracked.** |

Fresh failure diagnosis is consistent across two pinned consumers: `track_files.py` reads `tool_input.get("file_path", "")`, processes only Edit/Write, and returns without tracking on an empty path; `file_tracker.py` also returns when `file_path` is absent. A patch-only `apply_patch` invocation carries its paths inside `patch`, not `file_path`, so it reaches the Edit post-hook chain but is dropped by both consumers. The path-based alias `str_replace_editor` survives because normalization creates `file_path`; therefore the loss is specifically payload-shape + missing alias adaptation for `apply_patch`, not a universal failure of every Edit alias.

### Fresh force-push gate comparison

Through real `HarnessWorker` with pinned `merge_guard_pre`:

- Native `bash` and native `pwsh`, both given `git push --force origin feature`, normalize to canonical `Bash` with identical canonical input `{command:"git push --force origin feature"}` (native identity remains `bash` vs `pwsh`).
- Both return `decision: deny`, identical directives: `{kind:"deny", rule:"merge_guard_pre", reason:"Merge/close/force-push/branch-delete requires user approval. Re-approve via AskUserQuestion with the literal command embedded in the selected option (e.g. `gh pr merge <N>`, the real PR number) so the guard can bind the approval to this exact command. In a channel/headless session where AskUserQuestion is unavailable, approve the operation interactively."}`.
- Both meta hook chains are identical (`acceptance_stall_launcher,bootstrap_gate,git_commit_check,merge_guard_pre,wait_filler_gate,task_claim_gate`); overall meta equality differs only in timing (`elapsed_ms`). So `pwsh` is normalized and gated by `merge_guard_pre` like Bash in this probe.

### Pre-tool Edit fixture boundary — disclosed, not an F-07 finding

For completeness the probe also sent benign pre-tool Edit calls, one per fresh arm, for `apply_patch`, `str_replace_editor`, and canonical `edit`. All three reached canonical `Edit` with the expected normalized input/path results above, and all three returned deny from **`bootstrap_gate`** with `PACT bootstrap required. Invoke Skill("PACT:bootstrap") first. Code-editing tools (Edit, Write) and agent dispatch (Agent) are blocked until bootstrap completes. Bash, Read, Glob, Grep are available. …` The canonical `edit` control received the identical denial. The scratch fixture’s attempted signed bootstrap marker did not satisfy the session-context lookup, including after adding `CLAUDE_PROJECT_DIR` and `CLAUDE_PLUGIN_ROOT`. This is a hermetic-fixture bootstrap limitation, not alias-specific behavior and not evidence of a new product defect. It means the fresh pre-tool arms confirm canonical routing into the shared Edit gate chain but stop at bootstrap before `worktree_guard`; they do **not** independently establish a benign full pre-tool allow or its silence. The frozen statement about benign silent Edit aliases is corroborated here only for the PostToolUse/tool.post arms, which returned exactly `[{kind:"silent"}]` and no deny/ask.

### Fresh hermetic doctor observation

Ran `env -i HOME=…/doctor-home CLAUDE_CONFIG_DIR=…/doctor-state TMPDIR=…/doctor-tmp PATH=… LANG=C.UTF-8 PYTHONPATH=<worktree>/python/src python3 -m pact_harness.cli doctor --adapter dsh --json`; exit 0, raw output 89,552 bytes at `/tmp/pact-review-runtime-AfcBzX/f07-doctor.raw.json` at capture time.

- Adapter `dsh`, tier `T2`, `errors: []`, `activation: null`, state root under scratch home `.pact`.
- Top warnings only: Python 3.14.6 above certified 3.12; PreCompact hooks cannot run on DSH (custom_instructions unsupported); `catalog_row_unverified: office_convert`; `catalog_row_unverified: office_recalculate`; GitHub readiness unavailable because `gh` is not installed on hermetic PATH.
- `tool_catalog.summary`: declared 64, exempt 51, gated 13, mutating 31, observed 52, unverified 2. `failures: []`; warnings only the two unverified office rows; `rows.length=64`; none of `apply_patch`, `str_replace_editor`, `pwsh` present; `driftWarnings: []`.

Source reading explains the validation boundary: `pact_harness/conformance/catalog.py` checks schema, matrix, snapshot, and optional live tools; `pact_harness/cli.py` doctor invokes `evaluate_catalog_path` only when activation supplies `tools.names`. Live-or-not warnings require that live list. With `activation: null` there is no live tools capture, so empty drift warnings must not be represented as successful live-host parity validation. Catalog validation also does not inspect DSH `CANONICAL_TOOLS` runtime aliases. Thus doctor can be green while runtime accepts three undeclared names, and patch-only `apply_patch` loses tracking despite being routed to canonical Edit.

### Assessment and limits

**F-07’s catalog/runtime alias mismatch and concrete `apply_patch` tracking loss are confirmed.** Pwsh force-push guard parity and str_replace_editor tracking also reproduced, so do not overgeneralize that every alias is ungated or untracked. The test did not invoke live native host tools for these names; real runtime normalization and real worker hook evaluation are established, host exposure remains unproven. The adjacent observation L10-ADJ-01 is explicitly outside F-07 scope and was not assessed here.

Evidence captured before scratch cleanup: `/tmp/pact-review-runtime-AfcBzX/f07_probe.mjs`, `f07-results.json`, and `f07-doctor.raw.json`.

## Remediation handoff (no implementation performed)

These options identify owning layers, constraints, and acceptance boundaries for the fix work; they are proposals grounded in the source and probe results above, not changes made in Phase 1.

### F-01 — owning layer is DSH result/frame normalization, not the pinned merge guard

**Source and upstream contract actually inspected:**

- `adapters/dsh/lib/tools.js:224` `normalizeToolResult` only flattens `AskUserQuestion` and foreground `terminal_send`; all other values return `{value}` at line 244. `adapters/dsh/lib/events.js:212-214` maps failure to object `tool.error={message: String(result.error?.message ?? result.error ?? "")}` and success through the normalizer. `python/src/pact_harness/adapters/dsh.py:123-125` passes `dict(event.tool.result)` as `tool_response` and `dict(event.tool.error)` as `error`.
- Pinned `merge_guard_post.py` is the observer whose token-retirement logic misses these shapes. Its Bash success branch documents the canonical Claude SDK shape `tool_response: {stdout: str, stderr: str, interrupted: bool}` and consults `stdout`/`interrupted` through `shared.tool_response.extract_tool_response`; `_run_succeeded_as_the_op` and related helpers also read dict-shaped stdout. Its failure branch `_retire_after_failed_call` (around line 2044) requires `tool_name == Bash`, string `command`, **string** `error` at line 2056-2060, and `is_interrupt is not True`; it then retires according to guarded-op recognition and output heuristics. The raw oracle reproduced both immediate-success retirement and guarded-success-on-failure retirement; conflict-output control retained the token.
- `hooks.json` registers `track_files.py` on PostToolUse `Edit|Write|Bash` and on PostToolUseFailure `Bash`, plus `merge_guard_post.py` on PostToolUse `AskUserQuestion|Bash` and PostToolUseFailure `Bash`. The observed F-01 break is in `merge_guard_post` retirement. `track_files` did run in the probe envelope; its broader advisory outputs under wrapped results were not exhaustively audited. Other tool-specific consumers of `{value}` are outside this F-01 assessment.

**Viable adaptation options and safe boundaries:**

1. **Preferred for successful native Bash completion: flatten only a recognized completed-success shape.** Extend the existing result-normalization seam (or the Python legacy-frame builder, but pick one owner so other adapters do not drift) so a completed native Bash-like result `{value:{stdout:string, stderr:string, exitCode:0}}` becomes the upstream hook-facing `{stdout, stderr, interrupted:false}`. Only the PACT hook frame changes; the native/model-facing DSH value is untouched. Do not blindly unwrap every `{value}`: keep non-Bash tools unchanged, keep `terminal_send` background/promoted as dispatched-not-completed, and leave absent/unrecognized shapes fail-closed rather than inventing success. Existing `adapters/dsh/test/wire.test.js` assertions that a plain Bash result keeps `{value}` (around lines 849-878) encode the current behavior and will need an intentional contract update; add Python `legacy_stdin`/hook integration coverage in `python/tests/test_dsh_adapter.py` or adjacent wire tests.
2. **Required for failed Bash: reconstruct upstream string `error`, not an object.** The pact.event.v1 `ToolRef.error` is required to be an object (`python/src/pact_harness/contract/events.py:214,264`), so keeping structured error in the normalized event and serializing it in `DshAdapter.legacy_stdin` as the message string only for the legacy hook frame is the lowest-blast-radius option. Do not change the pinned hook to accept dict; the raw oracle establishes the string contract. Text must preserve actual stdout/stderr evidence from the failed call (the observed message already includes both merged output and later failure), and never synthesize success text.
3. **Interrupt safety is a fix constraint, not a proven live exploit.** `DshAdapter.legacy_stdin` currently synthesizes neither `is_interrupt` nor equivalent from `ToolRef.error`; JS maps all `result.isError` to `{message}`. Once failure text becomes a string, pinned `_retire_after_failed_call` would treat an absent `is_interrupt` as not interrupted. The fix should preserve an available host interrupt/cancel signal (contract/frame extension if necessary) or otherwise keep uncertain interruption fail-closed. Add a cancellation/interruption arm; do not claim full safety from the two completed/failed arms alone.

**Acceptance and negative controls (compare against raw pinned oracle on fresh state each time):**

- Native Bash successful merge: immediate post retires active token to consumed; the very next identical pre is denied. This corrects the baseline where it remains active and the next pre is allowed.
- Native compound Bash where guarded merge succeeded but later leg failed: failure frame with string error retires immediately; next pre denied. Conflict/non-merge-success failure keeps the token active so the next pre is allowed and consumes slot two. Both directions matter; blanket retirement on every failure would violate the second control.
- Native `terminal_send` foreground success still retires; background/promoted remains wrapper/no-success; ask-user-question mint still works. Non-Bash tools retain their existing normalized result. Mirrored model-facing values and DSH-native behavior are unchanged.

### F-03 — bridge Skill invocation identity at argument normalization

- **Owner:** JS adapter normalization (`adapters/dsh/lib/tools.js:190` `normalizeArguments`) or the shared event mapping feeding it, not the pinned `pin_marker_writer.py`. The writer is intentionally silent and exact-name keyed. Native DSH sends `{name:…}` with unnamespaced skill identifiers such as `pact-pin-memory`; the upstream-shaped argument is `{skill:"PACT:pin-memory"}`.
- **Recommended direction:** add an explicit Skill mapping that translates the native DSH names for the two upstream pin commands to the `PACT:` command strings the writer accepts, without altering other arguments or native names used elsewhere. Prefer a small explicit table or well-defined namespace conversion over inventing arbitrary values. Keep the existing `{skill: …}` upstream-shaped input working; keep typed `/PACT:pin-memory` prompt delivery untouched; do not modify pinned vendor code. The normalized input preserves identity as needed for audit, and only hook-visible input needs the compatibility field.
- **Acceptance:** native `{name:"pact-pin-memory"}` and `{name:"pact-prune-memory"}` must actually insert the marker pair in an existing managed doc with a non-empty Pinned Context block, producing pin-section bytes/hash equal to raw pinned oracle (the full pin-only raw hash is `b154ab7b…`; on a real session other hooks may populate their own independent blocks). Silence alone is not success. Negative controls: unrelated skill (`pact-memory` or another skill) leaves doc unchanged; missing managed doc or missing Pinned Context does not create/invent content; already pinned doc does not duplicate markers. Put unit assertions alongside existing normalization/event tests and a pinned-hook contrast test at the real worker boundary.

### F-06 — choose one explicit dispatch-classification contract

- **Owner:** shared contract across `adapters/dsh/lib/tool-catalog.json`, `tools.js` canonicalization, `events.js` event-kind classification, and decision/evaluation wiring. Do not fix only the JSON or only the warning string.
- **Option A (least behavioral change, recommended unless product semantics intentionally require Agent gates):** keep `ralph`/`workflow` as their own canonical identities and tool events, and change their catalog rows/routing contract to state that explicitly. Their policy remains raw-name `native_dispatch` with independent policy/observer handling. This matches observed probe behavior, avoids pretending their payloads are Agent teammate-spawn payloads, and removes the false Agent/spawn-channel declaration. It still requires evaluation to receive the agreed event kind and shadow/enforce parity tests.
- **Option B (only if ralph/workflow are intentionally to be treated as Agent dispatch for all purposes):** map both to canonical Agent **and** explicitly classify them as `agent.spawn.pre`, validating their actual argument/payload shapes and which Agent-channel gates should apply. A blind canonicalization change without payload/evaluation review is unsafe: `events.js` agent payload only carries Agent-specific fields, and existing Agent gates could overblock or skip the intended native dispatch check. Do not mix Option A catalog text with Option B runtime or vice versa. The report’s raw-name refusal is not by itself proof that full Agent semantics already apply.
- **Acceptance/negative controls:** catalog and exported runtime agree for every declared row; ralph/workflow shadow warning and enforce denial agree on event kind/gate decision; raw-name native_dispatch still cannot be bypassed; ordinary `subagent`/`subagent_fork`/`spawn_teammate`/`pact_agent` controls still classify `agent.spawn.pre`; `off` stays intentionally unwired. Do not add a claim of native host exposure. Place contract assertions in `adapters/dsh/test/tool_catalog.test.js` / wire/decision tests and any Python conformance catalog tests that consume the same catalog.

### F-07 — declare aliases and make tracking loss explicit, not silent

- **Catalog option:** register the three alias names in an explicit catalog form (rows or a schema-defined alias table) with canonical/policy/gate/availability/evidence fields. Availability/evidence must remain honest—packaged/source or synthetic-worker evidence, not a fabricated live witness until native host exposure is checked. Generate or validate runtime `CANONICAL_TOOLS` against that declaration; extend static conformance checks so undeclared runtime aliases fail doctor/tests without pretending doctor validated a live host. Existing JS `apply_patch`, `pwsh`, `str_replace_editor` routes should not be removed merely to silence drift, since they represent intended adapter support.
- **Tracking option:** do not generalize “all Edit aliases untracked”—only patch-only `apply_patch` lost `file_path` in the probe. Minimal safe change for it is normalize an unambiguous single-target patch to the target `file_path` so existing pinned Edit tracking/gates can consume it; do not blindly copy an arbitrary first path from a multi-file/move/delete patch because that could misattribute tracking or gate the wrong file. For multi-file patches, either implement a deliberate multi-path contract end-to-end at the adapter/hook boundary (existing pinned trackers accept one `file_path`) or explicitly record the capability limitation and keep the hook from claiming full tracking. Verify with fresh native-shaped ApplyPatch arms after single-target extraction; negative multi-file control must not silently track only one file while claiming all were tracked.
- **Acceptance/negative controls:** catalog/runtime drift test fails if a new `CANONICAL_TOOLS` alias lacks declaration; doctor static result is green only when catalog truly covers aliases and continues to report live validation unavailable in hermetic mode; single-target patch creates the same `Edit` tracking entry/tool label as canonical Edit; `str_replace_editor` path tracking remains; `pwsh` force-push remains refused with identical `merge_guard_pre` directive; re-run Edit pre-gate arms only in a genuinely bootstrapped fixture before claiming `worktree_guard` allow/silent parity; host wiring probes are separate evidence. Likely placements: `adapters/dsh/test/tool_catalog.test.js`, `wire.test.js`, and `python/tests/test_tool_catalog.py` for static doctor/conformance.

### Consolidated priority note

F-01 and F-03 are directly user-impacting behavioral gaps reproduced against pinned consumers. F-06 is a confirmed contract inconsistency but **not** an observed enforced bypass; keep its remediation scoped accordingly. F-07 is confirmed static catalog drift plus concrete tracking loss for patch-only `apply_patch`; its force-push refusal and path-alias tracking already work, and native reachability remains an explicit evidence gap. Phase 2 should compare those before-fix baseline observations against after-fix tests rather than cite this report as after-fix verification.

_End of Phase 1 runtime-normalization report._
