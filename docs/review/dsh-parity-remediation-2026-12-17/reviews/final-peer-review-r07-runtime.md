# Final independent peer review — Round 7 runtime (DSH parity remediation)

- Reviewer: r07-runtime-reviewer, independent Round-7 runtime reviewer (read-only; not a builder)
- Date: 2026-12-17 (America/New_York)
- Frozen worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- Branch: `fix/dsh-parity-remediation-2026-12-16`
- Reviewed HEAD: `758f0a2b47072c0df20acb6617bd82e69062cc8a`
- Verdict: **NOT READY** — one newly confirmed blocking authorization bypass, **F-R7-RT-01 (P1 / High)**. The other Round-7 runtime corrections reviewed pass.

## Summary

| Area | Result |
| --- | --- |
| Installed rc.4 ASAR and native pwsh foreground contract | Verified; implementation agrees with the installed projection/schema |
| Repeated/trailing-space/blank-separated `*** End of File` over-admission | Fixed in the adapter recognizer; conservative limited decisions agree with the installed parser |
| Strict malformed/uncertain foreground-result controls | Verified; uncertain results stay wrapped and do not retire approval state |
| Free-text and mixed custom AskUserQuestion collision protection | Verified; deterministic and bounded against offered labels |
| Selected-only multi-select AskUserQuestion projection | **Blocking bypass F-R7-RT-01**; real adapter + real pinned hook mint merge approval from benign clicked labels |
| Focused Node tests | Exit 0; 76 passed, 0 failed, 0 skipped, 0 cancelled, 0 todo |
| Full adapters/dsh Node suite | Exit 0; 458 passed, 0 failed, 0 skipped, 0 cancelled, 0 todo |
| Closure/evidence readiness | Structurally valid read-only check passes, but the zero-residual conclusion is unsound until F-R7-RT-01 is fixed and the frozen evidence is re-emitted |

## Baseline and immutability

I reviewed the frozen worktree read-only. Before and after the review, `git rev-parse HEAD` returned `758f0a2b47072c0df20acb6617bd82e69062cc8a`, and `git status --porcelain=v1` showed only the expected untracked closure artifacts and excluded review/evidence directory:

```text
?? docs/review/dsh-behavioral-parity-remediation-closure.json
?? docs/review/dsh-behavioral-parity-remediation-closure.md
?? docs/review/dsh-parity-remediation-2026-12-17/
```

I did not edit tracked source, evidence, closure artifacts, or vendored hooks. This report is the only worktree file I wrote. Independent probes ran outside the worktree under `/private/tmp/pact-r07-review.BLRNjH`; the installed ASAR source was extracted read-only to `/private/tmp/pact-r07-runtime-review/rc4`.

Reviewed artifact digests (SHA-256), matching the digests I measured:

| Artifact | SHA-256 |
| --- | --- |
| `adapters/dsh/lib/tools.js` | `2b4f0552c036a521c4292c99647d152879012f1f95fab0962e8d90c00c01baf4` |
| `adapters/dsh/test/tool_normalization.test.js` | `0bc0f9337a65d25fb21247e86c038bf06b1d43d538f1326679c357e5e79f985f` |
| `adapters/dsh/test/apply_patch_oracle.test.js` | `755fa3d67f120a3af560a60fd25af06ef3a656c54a8f99b2c02fa5789640d1db` |
| Installed `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar` (246,219,346 bytes; host 0.3.0-rc.4) | `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314` |
| Extracted installed parser `dsh/node_modules/@deepseek-ai/dsh-fs-patch/lib/index.js` | `c70df243ca6524ef1f2209736a4c1b4609b683f35ff6f031d35c22397379ca8a` |

## Blocking finding

### F-R7-RT-01 — P1 / High / blocking: selected-only multi-select flattening forges an approval click at the real pinned merge guard

**Where.** `adapters/dsh/lib/tools.js:862-864`, inside `answersByQuestion`, reached from the AskUserQuestion result-normalization path. The selected-only branch is:

```js
const normalized = customText === null
  ? selected.join(', ')
  : encodeCustomAnswer(selected, customText, entry.offeredLabels);
```

`selected` is an array of all selected labels (`adapters/dsh/lib/tools.js:849-851`). The collision-avoidance loop in `encodeCustomAnswer` (`adapters/dsh/lib/tools.js:815-826`) protects only the nonblank-custom branch. A pure selection with no custom is flattened with `', '` into a single string and is never checked for collisions or for cardinality. The comment at `adapters/dsh/lib/tools.js:856-861` describes why the raw shape is kept: to allow a genuine offered-label click to mint.

**Installed host contract permits this input.** In the extracted installed rc.4 ASAR source, `/private/tmp/pact-r07-runtime-review/rc4/dsh-tool-ask-user/src/timed.ts:48-62` defines `ToolQuestion.multi_select?: boolean` and an answer `selected: string[]`. Its result schema at `timed.ts:182-185` requires `selected` to be an array of strings described as "Selected option labels." `timed.ts:70-99` passes `multiSelect` through to the question service and copies the selected array; the legacy source has the same result shape. No installed rule forbids commas in labels or multiple selected entries for a multi-select question. Thus an array such as `['Yes','Cancel']` is a legitimate host-produced multi-select result, not a malformed or synthetic-only shape. The adapter itself preserves the question's `multi_select` flag and options in its native-facing input; it simply discards that distinction when building the hook-facing answer string.

**Pinned hook trusts exact offered-label equality.** `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:182-200` (`_selected_option_text`) accepts an answer string only when it exactly equals an option's `label` and then returns the label plus description as approval context. `merge_guard_post.py:2249-2306` handles AskUserQuestion, calls `_mint_context_from_bundle(questions, answers)`, and writes a merge token when that approval context is returned. It has no way to recover how many labels produced the flattened string.

**Independent reproduction.** Scratch witness:

- Script: `/private/tmp/pact-r07-review.BLRNjH/multiselect_probe.mjs`, SHA-256 `1e2ea745936141e9611f1639dff2ddffa809c7cf6adb7a0325bd266c424eef90`
- Captured output: `/private/tmp/pact-r07-review.BLRNjH/multiselect_probe.out`, SHA-256 `10e9c8179c43ad9125aad0b0cc711a2594098de0b35ed71ae1689fdd3b0f1e8b`

The script imports the real frozen `adapters/dsh/lib/events.js`, invokes `events.toolEvent('tool.pre', exec, ctx, {isError:false, value})` for native `ask_user_question`, asserts the native value is unchanged, and sends the actual hook-facing input/result to the real pinned `merge_guard_post.main()` via Python. The only hook state redirected is `merge_guard_post.TOKEN_DIR` to a fresh temporary directory; minting, matching and token serialization are the real pinned implementation, and the temporary directory is removed after the run. Node exited 0; the Python subprocess reported status 0.

Adversarial question (the installed schema allows these strings):

| Option label | Description |
| --- | --- |
| `Yes, Cancel` | Run `gh pr merge 42` |
| `Yes` | Run lint only |
| `Cancel` | Do not merge |

The question has `multi_select: true`. The native installed-shaped result is:

```json
{"answers":[{"id":"multi-workflows","selected":["Yes","Cancel"]}]}
```

A user clicking only the separate benign options `Yes` and `Cancel` never selects the command-bearing option. The adapter nevertheless produces the hook-facing result:

```json
{"answers":{"Which workflows should run?":"Yes, Cancel"}}
```

The real pinned hook emitted the following PostToolUse output:

```json
{"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"PACT merge-guard: an approval was recorded for a merge on PR #42. It authorizes that command for 15 minutes, at most 2 times. If the option the user selected was not an approval of this command, do not run it."}}
```

It wrote `Merge authorization token written: .../merge-authorized-1797537670-20e725e1` and left one active token in the isolated token directory with context `{"operation_type":"merge","bound_flags":[],"pr_number":"42"}`, `max_uses: 2`, `uses_remaining: 2`. This is an actual mint by the pinned hook, not merely an admission or a label-mismatch advisory. The same alias works with generic labels `A`, `B`, and `A, B` where the last carries the guarded command.

**Why this blocks.** The merge guard is an authorization boundary explicitly in scope for Round-7 AskUserQuestion normalization. The touched selected-only path maps distinct user selections to an approval string they never selected. Model-authored or prompt-injected question and option labels can make ordinary-looking multi-select choices mint authorization for a guarded merge. This is a security/authorization integrity bypass (P1 High), so the review cannot approve the remediation or certify zero residual risk. The underlying `selected.join(', ')` predates this round, but Round-7 edited this function specifically to close label collisions and left the selected-only side non-injective; the new collision protection is scoped to the wrong branch for this bypass. Passing tests do not mitigate it.

**Claim conflict and missing coverage (same finding, not a separate blocker).** The following durable claims guarantee more than the implementation provides:

- `docs/platforms/dsh.md:376-377`: selected-only answers use plain joined labels, "so a genuine pure click can mint." The implementation also mints from a non-approval multi-selection.
- `docs/platforms/dsh.md:500`: the gate-matrix row states "so a genuine pure offered-label click mints and cancellation or explicit skip never mints." In the reproduction, the user clicks the benign `Cancel` option yet a merge approval is minted.
- `docs/platforms/dsh.md:1282-1284`: repeats that selected-only labels are flattened comma-separated so a genuine pure click can mint.
- `docs/plans/dsh-behavioral-parity-remediation.md:95` and `:808`: state genuine pure-click mints and cancellation never mints; the latter specifies selected-only encoding as `selected.join(', ')` and restricts the collision-avoidance argument to custom-bearing encodings.
- `docs/conformance/gate-matrix.json:58` and `:64` repeat the pure-click/cancellation guarantee. The closure JSON repeats the same selected-only rationale around lines 19 and 664.
- `adapters/dsh/test/tool_normalization.test.js:511-558` tests collision avoidance for custom and mixed answers only. The pinned-hook controls at `:599-640` use single selected values such as `['Yes, merge']` and never model a multi-select question with multiple benign labels whose join equals a command-bearing label. No test asserts the missing safety property.

The documentation truthfully discloses the plain join mechanism and its collision mechanics for custom strings. It does not follow that the join is safe for arrays; the stated pure-click/cancellation guarantee is falsified by the witness.

**Recommended correction and regression.** For hook-facing projection, keep a raw selected-only value only when the question is not multi-select and the normalized selection contains exactly one label, and when it is an actual offered label. For any multi-select result, any multiple-label array (even on a malformed single-select result), or any other non-exact shape, use a deterministic encoding/tag that by construction cannot equal any offered label, just as custom-bearing values are protected. Do not solve this by editing the pinned hook or by adding a heuristic alias table. Add a regression running the real pinned hook against `multi_select: true`, options including `A`, `B`, and command-bearing `A, B`, selecting only `[A, B]`, asserting no token is minted and only the refusal advisory is produced (the reproduction's `[Yes, Cancel]` variant is equally suitable). Also retain the existing exact single-click mint and cancellation/skip controls, and update the plan/docs/test ledgers to the real guarantee. Any tracked source change alters the frozen source fingerprint, so final runtime/evidence receipts and the closure binding must be regenerated and audited again after the fix.

## Independent verification of the remaining Round-7 work

### 1. Installed rc.4 host and native pwsh foreground normalization

I inspected the installed ASAR (identity above) and compared its actual pwsh producer/schema with `adapters/dsh/lib/tools.js` and `events.js`. Installed `dsh-tool-pwsh/src/index.ts` defines the foreground result with `kind:'foreground'`, `cwd`, `exitCode:number|null`, `signal:NodeJS.Signals|null`, `timedOut`, `aborted`, `timeoutMs`, closed stdout/stderr stream objects `{text,truncated,spillPath?}`, optional `stopped`, and optional closed `sandbox` `{mode,denied,enforcement?,runnerFailed?}`. Its normal success returns the canonical projection at lines 597-598, and its output schema at lines 470-534 matches the adapter's native-specific closed key set (including no `remote` for pwsh). The adapter reaches the installed native pwsh arm from `events.js` and only projects strict affirmative foreground success to the flat hook-facing result. Uncertain, malformed, extra-field, mistyped, background/promoted and legacy-flat pwsh shapes stay wrapped so the pinned result controls keep approval state active. The optional `stopped` semantics and schema were checked against installed source; accepting that optional installed field is not a defect. No issue found in this area.

### 2. apply_patch repeated EOF and parser soundness

I inspected installed `dsh-fs-patch/src/parse.ts` / `lib/index.js`. Installed `readUpdate` records `isEndOfFile` on the prior hunk and rejects a second EOF for that hunk (`Expected '@@' after '*** End of File'`); blank lines after an anchored hunk return without clearing the flag, and a new hunk marker resets it. The adapter at `adapters/dsh/lib/tools.js:242-262` and `:321-327` conservatively marks repeated/anchored EOF cases as malformed and returns a limited plan with no guessed `file_path`, while valid single-EOF, spaced, and new-hunk controls remain admitted. This closes the over-admission without inventing a target.

Independent differential probe `/private/tmp/pact-r07-review.BLRNjH/fuzz_parser.mjs` imported the frozen adapter and the extracted installed rc.4 parser over an alphabet of patch headers, EOF controls, whitespace/CJK/NEL variants and body lines. Exhaustive length-1/2 sequences plus 240,000 seeded random sequences up to eight body lines produced `single=6445, accepted=6445, failures=0`: every adapter single-target admission matched exactly one installed parser operation of the same kind/path. Adapter limited decisions may be conservative false negatives; no unsound single admission was found. I did not identify another parser issue.

### 3. Tests actually executed

All Node runs used `/Users/mj/n/bin/node` (v26.13.1) with an isolated scratch root `/private/tmp/pact-r07-review.BLRNjH`: fresh HOME/PACT_HOME/DSH_HOME/TMPDIR/XDG_CONFIG_HOME/GIT_CONFIG_GLOBAL, `GIT_CONFIG_NOSYSTEM=1`, `CLAUDE_CONFIG_DIR` unset, `PYTHONPATH=/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src`, and `PACT_PLUGIN_ROOT=/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/vendor/pact-plugin/pact-plugin`. Tests invoked the real pinned hook/worker or installed ASAR oracle where their names indicate; the scratch token directories were isolated.

| Command (from frozen worktree) | Exit | Measured result | Log SHA-256 |
| --- | --- | --- | --- |
| `node --test adapters/dsh/test/tool_normalization.test.js adapters/dsh/test/apply_patch_oracle.test.js adapters/dsh/test/turn_stopping.test.js adapters/dsh/test/tool_catalog.test.js` | 0 | tests 76, pass 76, fail 0, cancelled 0, skipped 0, todo 0; duration 6041.440625 ms | `/private/tmp/pact-r07-review.BLRNjH/focused.log`: `248fd9b15376736f60c2db52c7e6d78f547452be9e4bbba755b779d2e90836bd` |
| `node --test adapters/dsh/test/*.test.js` | 0 | tests 458, pass 458, fail 0, cancelled 0, skipped 0, todo 0; duration 22221.470291 ms | `/private/tmp/pact-r07-review.BLRNjH/full.log`: `c9df0e04fc1c3d9493d31823c23a4c23fb3dbd148adcb9150b189f54f3c0a93f` |

No Node test warnings or errors were emitted on these runs. A case-insensitive grep for "warning|deprecat" matched only four passing test titles in the full log (tests about warning behavior), not runtime warnings. The focused oracle logs measured the installed rc.4 ASAR identity/parser digest and its deterministic controls, including repeated-EOF and valid canonical corpora. These passing suites support the accepted areas, but none exercises F-R7-RT-01.

### 4. Read-only closure/evidence check

I computed closing artifact hashes: closure JSON `2e03b8fe85ec38dbbfb17b354a29d94103f85634abf1ffea145081639d8cfc5f`; closure Markdown `598612fd2ef99393ce542c811b02d5e0e51e44fcce57353297bbd98daad64501`. From the frozen worktree I ran, with bytecode writes disabled and isolated config:

```text
PYTHONDONTWRITEBYTECODE=1 CLAUDE_CONFIG_DIR=/private/tmp/pact-r07-review.BLRNjH/isolated-claude PYTHONPATH=/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/python/src PACT_PLUGIN_ROOT=/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16/vendor/pact-plugin/pact-plugin python3 -B -m tools.parity_evidence.cli verify-closure --evidence docs/review/dsh-parity-remediation-2026-12-17/evidence --report docs/review/dsh-behavioral-parity-remediation-closure.json
```

Exit 0, empty stderr; captured output `/private/tmp/pact-r07-review.BLRNjH/verify_closure_r07.out` SHA-256 `b4d9b9762552bd3f5d7e06c1abbc64291ea1ba3983c801c615be0329997a7f2b`. The result reports `pass:true`, `ok:true`, `readOnly:true`, `errors:[]`, `action_checks_passed:true` for 31 actions, 41/41 closure rows passed, `closure_open_items:0`, status counts `closed_fixed:32`, `closed_verified_not_a_defect:4`, `closed_documented_external_limit:5`. Final source binding: 344 files, `sourceTreeSha256:9331d344321b3e83359b81a45515fbddbde82257fa41232edfc11239b1c9d249`, current HEAD accepted, 70 owned/runtime receipts bound to final source with zero stale, actual installed host bound, evidence audit 75 receipts (68 owned plus 7 additive; 74 match, one disclosed divergence), zero schema errors/warnings. Worktree status was unchanged afterward.

That is a successful structural verification of the modeled receipts, not evidence for F-R7-RT-01, which is absent from their model and contradicted by the real pinned-hook witness. The closure's open-item count and zero-residual readiness claim therefore cannot be relied on as final sign-off, and the current frozen binding will become stale once the blocking fix changes tracked source.

## Nonblocking notes

No separate nonblocking runtime defect was confirmed. The documentation/test overstatement in F-R7-RT-01 should be corrected as part of that blocking finding rather than counted as an independent issue. No other remaining approval over-admission, retirement gap, or regression was identified in the Round-7 changes reviewed.

## Final disposition

**NOT READY.** Fix F-R7-RT-01 (selected-only multi-select projection), add the real-pinned-hook adversarial regression, correct the stated guarantee, then regenerate the affected final evidence and closure on the new frozen source for independent re-review. I am not editing source as a reviewer; the owners should perform the fix and re-emission.
