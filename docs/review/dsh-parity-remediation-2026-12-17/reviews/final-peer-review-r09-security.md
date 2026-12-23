# Round-9 independent adversarial security and consent review

**Verdict: READY WITH P2 — no P0 or P1 found; not a zero-residual clean review.** The Round-8 duplicate-identity mint path is closed against plain JSON, the installed-host Recommended-label behavior is mirrored correctly, and the new recipient/task-result projections did not yield a privilege or attribution bypass. One low-severity defense-in-depth and documentation mismatch remains: nested array containers are read through ordinary indexed/iterator access, so accessors there can run and a crafted `selected` accessor can reach the real pinned merge guard. It is P2 because an accessor-bearing nested array is not expressible through the installed host's JSON tool boundary and requires a programmatic in-process value already inside the adapter boundary.

| Field | Value |
| --- | --- |
| Reviewer | `r09-security-reviewer` (fresh independent Round-9 review) |
| Work task | Task #236; TEACHBACK gate Task #235 accepted by lead |
| Candidate | `e6ca96a9701d8df6b51b1e23f300234e403c8419` (`fix: close Round-9 DSH consent bundle and task-result projection gaps`) |
| Parent | `2942478` |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Installed host reference | DeepSeek Harness `0.3.0-rc.4`, independently extracted read-only to `/tmp/r09-asar` for `QuestionComposer.tsx` |
| Reviewer edits | None to product, tests, docs, evidence, sidecar or closure. This excluded report plus `/tmp/r09-security-probe.mjs` and `/tmp/r09-security-pinned-probe.mjs` are the only reviewer-authored outputs. |
| Tracked worktree state | `HEAD` is still the candidate, but `python/tests/test_gate_matrix.py` is modified 1 insertion / 1 deletion by the separately authorized `docs-truth` correction. SHA-256 of that current file: `92b68e8e3b80c20a05bf99dddc28782705a017037c7e438ab54532677afb69a6`. |
| Unchanged reviewed JS hashes | `adapters/dsh/lib/tools.js` `5b069c3a538ce4b44d50956aebbe9a17287bfa33382cb1175cd7864a4707df3e`; `test/tool_normalization.test.js` `4c0db478e3fd1390f82dd5705e7d93e830c1b3924703a5283f62d2a674b1a4f6`; `test/worker_socket_path.test.js` `1b439f7d02a4d6955e9dd69d90eaae55b0abdf39e11b7fa904ac67e06983d36e`. |

## Scope and method

- Adversarially reviewed the Round-9 delta from `2942478` to `e6ca96a`: `adapters/dsh/lib/tools.js`, its event call site `adapters/dsh/lib/events.js:172-225`, added tests, and changed documentation claims. The change is 12 tracked files, 1756 insertions and 679 deletions; runtime product code changed only in `tools.js` (+230).
- Read the full consent path: strict top-level readers, `normalizeArguments`, `installedTaskViewProjection`, `normalizeToolResult`, `questionIdentityOf`, `offeredLabelsFromQuestion`, `answersByQuestion`, Recommended restoration, collision escaping, and the pinned consumer `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py` (`_selected_option_text` at `:182-200`, `_mint_context_by_reading` at `:477-508`, `main` at `:2244-2263`).
- Compared the adapter with installed rc.4 source independently extracted from `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar`. `dsh/node_modules/@deepseek-ai/dsh-client-ui-user-questions/src/client/QuestionComposer.tsx:42-99,289-294` strips a Recommended suffix on submission only when the stripped text is not itself another option's exact raw label; an exact-label collision preserves the original label. The adapter's exact-offered-label precedence followed by unique restoration matches that host behavior. I found no cross-option mint in the Recommended path, including the literal-`L` plus benign `L (Recommended)` collision.
- Ran fresh test suites and reviewer-authored probes, including frames consumed by the real pinned `merge_guard_post.main()` under an isolated temporary `TOKEN_DIR`. Probe output is reproduction evidence only, not promoted official evidence.

## SEC-R09-01 (P2, low) — Nested accessor arrays are not descriptor-only; a crafted `selected` accessor can be accepted and mint a real pinned approval token

### Summary

The Round-9 top-level admission is descriptor-only: an accessor on raw `args.questions` is rejected without invocation, question records and option records inspect own descriptors, duplicate/malformed plain identities fail the whole bundle, and tagged/custom encodings avoid the global offered-label union. However, the nested array containers holding questions, options, answers, and retained selections are never descriptor-validated or snapshotted. They are read with ordinary `.map`, `for...of`, `.filter`, and repeated `rawSelected[0]` property reads. Accessor indices therefore execute. A `selected` array whose getter yields `No` on the filter read and `Yes` on the later validation/submission reads is normalized to raw hook-facing `{"answers":{"Approve command?":"Yes"}}`, and the real pinned hook writes an active `--admin` merge token.

This is P2 rather than P1 because it requires an accessor-bearing JavaScript array at the in-process `tools/post-execute` result boundary (or equivalent direct call to `normalizeToolResult`). Model tool arguments and installed host results in the reviewed deployment are JSON/plain data and cannot encode getters. No installed-host evidence shows such a getter result. The defect is still real relative to the descriptor-only fail-closed contract and should be fixed or explicitly dispositioned before claiming an unqualified zero residual.

### Root cause in the candidate

1. `adapters/dsh/lib/tools.js:674-680` checks only `Array.isArray(args.questions)` and calls `.map(projectHookQuestion)`. There is no prototype/data-descriptor admission for the array or its indices; an index getter runs before `projectHookQuestion` receives the returned object.
2. `offeredLabelsFromQuestion` at `adapters/dsh/lib/tools.js:1001-1011` likewise only checks `Array.isArray(options)` and iterates options with ordinary `for...of` at `:1005`. An options-index accessor executes; a plain returned option is then accepted.
3. `answersByQuestion` at `adapters/dsh/lib/tools.js:1014-1020` checks only `Array.isArray` and nonempty `.length` for both question and answer bundles. Its `for...of` over questions at `:1033` and over answers at `:1058` uses ordinary iterator/index reads.
4. Most importantly, `adapters/dsh/lib/tools.js:1065-1069` derives `selected` with `rawSelected.filter(...)` and then validates `rawSelected[0]` twice more. At `:1085`, `submitted` is a fourth read of the same accessor index. The final direct exact-label branch at `:1087-1088` trusts `submitted` without reconciling it with the first `selected` snapshot. Changing getter results can therefore pass single-selection validation using one value while submitting another offered label.
5. `node:assert` is not the issue here; this is production `tools.js` behavior reached through exported `normalizeArguments`, `normalizeToolResult`, and `tools.toolEvent`. The normalization result is a plain fresh `{answers: ...}` object, so the pinned Python hook receives the submitted `Yes` as an apparently ordinary consent value.

### Documentation contradicted

- `docs/platforms/dsh.md:349-359` states descriptor-only plain JSON admission, accessors/proxies/exotic inputs fail closed without invoking getters, and malformed results do not flatten. `docs/platforms/dsh.md:365-371` calls both `questions` and `answers` nonempty plain arrays and says malformed or non-plain shapes fail closed / only ordinary proven clicks can mint.
- `README.md:221-232` states the same descriptor-only admission guarantee; `README.md:279-285` repeats the whole-bundle plain-record/preflight and mint boundaries. The missing qualification is nested array-container admission for `AskUserQuestion`.
- The existing accessor tests cover a top-level accessor and an accessor on a question's `id` (`tool_normalization.test.js` around `:1678` and `:2059`), but not accessor indices on the arrays themselves. A passing suite therefore does not test this boundary.

### Fresh deterministic reproduction

Probe `/tmp/r09-security-probe.mjs` imported the candidate's own `normalizeArguments` and `normalizeToolResult`. Its question was a plain single-select `{id:'q1', question:'Approve command?', options:[{label:'Yes',description:'Run `gh pr merge 42 --admin`'},{label:'No',description:'Do not merge'}]}`.

| Case | Crafted value | Observed getter calls | Candidate output |
| --- | --- | ---: | --- |
| A control | Accessor for top-level `rawArgs.questions` | 0 | `{}` — top-level rule works |
| B | Plain questions array with accessor at index `0` returning a plain valid question | 1 | Getter ran; projected question `q1` was accepted |
| C | Plain result `{answers: arr}` where `arr[0]` getter returns `{id:'q1',selected:['Yes']}` | 1 | Getter ran; output `{"answers":{"Approve command?":"Yes"}}` |
| D | One-question result `{answers:[{id:'q1',selected:sarr}]}` where `sarr[0]` getter returns `No` on call 1 and `Yes` thereafter | 4 | Getter ran; output `{"answers":{"Approve command?":"Yes"}}` |
| E | Plain answers array with accessor at index `0` returning malformed `{id:'q-bad',question:42}` | 1 | Getter ran; eventual raw `{value:...}` fallback |

For case D, `/tmp/r09-security-pinned-probe.mjs` fed the candidate-normalized arguments and result directly to the real pinned `merge_guard_post.main()` with a fresh temporary token directory. Observed:

- Adapter normalized result: `{"answers":{"Approve command?":"Yes"}}`, getter calls `4`.
- Pinned process exit code `0`, wrote one active token `merge-authorized-1797544145-601c344c`.
- Token context: `{"operation_type":"merge","bound_flags":["--admin"],"pr_number":42}`, `max_uses: 2`, `uses_remaining: 2`.
- Pinned advisory: `PACT merge-guard: an approval was recorded for a merge on PR #42 with --admin. It authorizes that command for 15 minutes, at most 2 times.`
- The first read (the filter) returned `No`; if the getter had remained `No`, it would normalize to the benign clicked option. The final read is what selects the command-bearing raw offered label, so the output is not even derived from a stable clicked value.

### Impact and recommended repair

- **Impact:** a programmatic nested accessor can execute getters and, in the crafted selected case, obtain a real pinned approval token despite the descriptor-only fail-closed guarantee. Ordinary DSH model JSON cannot express accessors, and no evidence indicates the installed host sends them in tool results; this is why severity is P2, not a blocker for ordinary merge-consent behavior.
- **Repair:** add a generic descriptor-only JSON array reader analogous to `readPlainJsonStringArray` (plain `Array.prototype` or null prototype, own data `length`, exactly dense own enumerable string-index data descriptors within bounds, no symbols/extra props/accessors/proxies, returning a fresh ordinary array), and use it for `questions`, each `options`, `answers`, and `selected` before any ordinary iteration or indexing. Snapshot `selected` once and use that snapshot for validation and `submitted`; never reread the accessor. Malformed nested arrays should fail closed to `{}`/raw `{value}` as appropriate.
- **Regression evidence to add:** index-getter questions/options/answers, toggling `selected` accessor with the real pinned hook, malformed identity behind an answer-accessor, and custom-prototype/non-data array controls. Alternatively, if this low-risk boundary is deliberately accepted, narrow the docs to state only records are descriptor-only and arrays are consumed through ordinary JS iteration; do not claim all accessors fail closed without invocation.

## Areas reviewed with no P0/P1 finding

- **Round-8 duplicate identity and cross-question tag collision (SEC-R08-01):** plain JSON questions now preflight unique own string id and exact nonempty question text across all questions, including unanswered/skipped entries. Any duplicate or malformed identity returns undefined from `answersByQuestion`; `normalizeToolResult` returns raw `{value}` and the pinned hook sees no top-level answers. Global offered-label collision suffixing prevents another question's raw offer from equaling a tagged/custom output. Fresh owned real-pinned tests covered duplicate text/id, malformed identities, duplicate offered labels both orders, global-union collisions, and safe controls; all passed.
- **Recommended suffix restoration:** installed rc.4 `submittedLabel` preserves an original label when stripping would collide with another raw offered label. The adapter's exact-label precedence then unique `parseRecommendedLabel` restoration is consistent for both click sources. Multi-label, ambiguous, duplicate-label, multi-select, off-label, malformed-mode, and custom-bearing answers remain tagged or refused and produced no token in owned real-pinned tests.
- **Task result projection:** `installedTaskViewProjection` (`tools.js:719-747`) uses strict own data descriptors, closed key set, type/status/revision/string-array checks, and constructs a fresh object. `TaskCreate` from `team_task_create` projects only a valid installed flat view; malformed/exotic/extra shapes stay wrapped. `TaskUpdate` deliberately remains wrapped so pinned disk-metadata fallback is not shadowed. The real-worker test shows valid TaskCreate journals `task_created`, malformed fabricates none, and TaskUpdate preserves `agent_handoff` metadata. No fabricated task or metadata path found.
- **Native recipient projection:** `normalizeArguments` removes model-forged `to` for native `send_message` and derives it only from a nonblank native `agent` string; native `stop_agent` removes forged `task_id`/`shell_id` and uses trimmed native agent. Malformed raw arguments/blank native recipients project none. Real pinned pre-execute tests confirm the projected recipient is what acceptance-stall sees and the gate remains shadow/ineligible. No recipient spoof via plain JSON found in reviewed code.
- **Worker socket path preflight:** Round-9 change there is tests only; no new product-code issue found or claimed in this review.

## Executed checks and live limitations

| Command | Result |
| --- | --- |
| `cd adapters/dsh && node --test test/tool_normalization.test.js` (Node `v26.13.1`) | exit 0; **57/57 pass**, 0 fail/skip |
| `cd adapters/dsh && node --test test/*.test.js` | exit 0; **482/482 pass**, 0 fail/skip/cancelled, 25.4 s |
| `node /tmp/r09-security-probe.mjs` | cases A–E as recorded above; exit 0 |
| `node /tmp/r09-security-pinned-probe.mjs` | real pinned post hook wrote active PR #42 `--admin` token from crafted selected accessor; exit 0 |

- These are fresh reviewer runs on the current candidate JS sources. The only uncommitted tracked change is `python/tests/test_gate_matrix.py` by `docs-truth`; no JS file changed during review and no reviewer test wrote into the repository.
- The official Round-9 E generation was emitted on frozen tracked candidate `e6ca96a` before the `docs-truth` test correction landed. With that tracked edit on disk, the current worktree is no longer byte-identical to the official E source binding; this report does not represent the old official receipts/sidecar as refreshed for the new disk state. Final governance evidence should be rebound/re-emitted by the authorized owners if the final commit includes that correction.
- Review is static plus deterministic local probes. No live human UI click was exercised; installed-host submission semantics were read from extracted rc.4 source. The full Python suite was not rerun by this reviewer. Probe scratch files under `/tmp` are not durable project artifacts.
