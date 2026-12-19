# Round-8 independent adversarial security and consent review

**Verdict: NOT READY.** One blocking P1 consent-attribution bypass is confirmed against the frozen Round-8 adapter plus the real pinned merge guard. The worker socket-length preflight has no finding in the reviewed scope.

| Field | Value |
| --- | --- |
| Reviewer | `r08-security-reviewer` (fresh independent review) |
| Work task | Task #236; gate Task #235 |
| Candidate | `29424780291cb2d26542666238d84fc4c55ea199` (`fix: harden DSH consent projection and worker socket preflight`) |
| Parent | `758f0a2b47072c0df20acb6617bd82e69062cc8a` |
| Worktree | `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Branch | `fix/dsh-parity-remediation-2026-12-16` |
| Installed host | DeepSeek Harness `0.3.0-rc.4`; ASAR SHA-256 `900c93ce799dc8eeb82289caef6c92e4c11b397a51d77c024dd21f6f0adb1314` |
| Tracked edits | None. `HEAD` stayed at the candidate; this report is the only reviewer-authored repository file (under excluded review output). |

## Scope and method

- Adversarially reviewed the Round-8 `AskUserQuestion` mode projection, label/tag restoration and collision-safe encoding in `adapters/dsh/lib/tools.js:575-948`, its event integration in `adapters/dsh/lib/events.js:172-225`, and the pinned consumer `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py`.
- Compared the adapter's assumptions with the actual installed rc.4 host. I extracted 11 relevant ASAR members read-only to `/tmp/r08-sec-probe.fLWyq3` using the ASAR header's data offset and verified every extracted member against its recorded SHA-256 integrity digest. Citations to installed members below use the virtual ASAR paths.
- Ran fresh deterministic probes using the frozen worktree's own `normalizeArguments` / `normalizeToolResult` through `events.toolEvent`, feeding the resulting hook frames to the real pinned `merge_guard_post.main()` with an isolated temporary `TOKEN_DIR`. No live interactive UI click or live GitHub merge was performed; the raw answers are installed-UI-shaped batches justified by the installed source below.
- Ran the owned targeted suites: `cd adapters/dsh && node --test test/tool_normalization.test.js test/worker_socket_path.test.js` -> **51/51 pass**, exit 0. Their passing does not cover the missing identity-uniqueness cases below. I did not run the full Node suite or re-audit aggregate receipts; the old excluded closure documents were treated as superseded Round-7 history, not Round-8 proof.
- Reviewer probes live only in scratch (`/tmp/r08-sec-probe.fLWyq3/probe-duplicate-qtext.mjs`, `probe-duplicate-id.mjs`, `targeted-tests.out`). They are reproduction aids, not promoted official evidence.

## SEC-R08-01 (P1, blocking) — Non-unique question identities let one answer authorize a different question's guarded command

### Summary

The Round-8 protection is per-question: `answersByQuestion` builds one `entry` per question and chooses that entry's collision label set. But the pinned hook consumes a dictionary keyed only by the human-readable question text, and the adapter builds that dictionary with last-write-wins semantics. The installed host accepts multiple questions with the same text or the same id and returns one answer item per question in array order.

Consequently, a selected-only answer that is genuinely a click on one question can be (a) overwritten under a shared question-text key, or (b) attributed through a duplicated id to a different question. The surviving raw label is then exact-matched by the pinned hook against the *other* question's first offered option. When that option's description contains a guarded command, the hook writes a real merge approval token for a command the user did not click. Tagging does not prevent this when a tag produced by one same-text question equals an offered label of another question with the same text.

This is a direct violation of the Round-8 stated consent boundary that selected-only raw clicks mint only for the actual clicked option and that tagged forms never mint. It requires a model/tool-authored multi-question bundle with duplicate identity, which the installed schema and service admit. No host injection, fabricated tool result, or ability to write the token directory is required.

### Root cause in the candidate

1. `adapters/dsh/lib/tools.js:623` projects every raw question through `projectHookQuestion` (`:865-869`); all questions remain in hook-facing `tool_input.questions`, including duplicates.
2. `adapters/dsh/lib/tools.js:875-898` indexes questions in `byId` with `byId.set(question.id, ...)`. Duplicate ids overwrite earlier entries. The per-entry `offeredLabels` / `hasDuplicateOfferedLabels` at `:878-896` cover duplicate **option labels inside one question**, not duplicate question ids or duplicate question texts across the bundle.
3. `adapters/dsh/lib/tools.js:899-946` builds `byText`; every answer is normalized against the one `entry` resolved by `answer.id` (`:902`), then installed at `byText[entry.text]` via `defineProperty` (`:943-945`). Writing the same text again replaces the prior value (`writable`, `configurable` at `:944`). There is no uniqueness check before mutation.
4. `adapters/dsh/lib/tools.js:917,934,939` performs tagging/collision suffixing only against `entry.offeredLabels` of the answer's own question. If another question sharing that text has a different offered label equal to this tag, it is still a raw exact match for the other question.
5. `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:477-507` iterates hook-facing questions and looks up `answers.get(qtext)` at `:486`; `_selected_option_text` (`:182-200`) returns the first option whose label is byte-equal to that dictionary value (`:191-199`). `_mint_context_from_bundle` (`:361-378`) then returns the rooted command context, and `main` calls `write_token(context)` at `:2265` and emits the recorded-approval advisory at `:2285-2290`. The pinned hook is doing exactly what its question-text contract says; the adapter broke the identity guarantee that contract requires.

### Installed-host evidence that non-unique identities are reachable

- `dsh/node_modules/@deepseek-ai/dsh-tool-ask-user/src/index.ts:43-75`: model schema requires `questions[].id` and `questions[].question` to be strings, with `additionalProperties: true`; there is no uniqueness constraint or refine. `execute` at `:100-118` forwards every question in order and maps every returned answer item by its own `id`, with no duplicate-id rejection. Only the separate timed schema path validates unique ids (`dsh-tool-ask-user/src/timed.ts:19-23`, invoked at `:198`), not this ordinary interactive legacy path.
- `dsh/node_modules/@deepseek-ai/dsh-user-questions/src/index.ts:361-414`: generic `ask` rejects an empty list at `:365-367`; the intent checks at `:370-413` apply only when a question declares `intent` (the generic `ask_user_question` tool does not). There is no duplicate text or id validation. `dispatch` at `:440-465` returns the answerer's result. The validation at `:224-231` protects only late continued timed replies via `answer()`; it is not on this legacy interactive result path.
- `dsh/node_modules/@deepseek-ai/dsh-client-ui-user-questions/src/client/QuestionComposer.tsx:288-298` builds one answer item for a question from its own id and selected labels; `:552-565` submits `questions.map((item, itemIndex) => submittedAnswer(item, values[itemIndex]))`, preserving one item per question even when ids or texts repeat. An unanswered/skipped item is `{id, selected: []}`.
- The installed ASAR is read-only reference evidence. The adapter must defend the pinned hook boundary against question shapes the host accepts; it cannot assume author-supplied question text or id is unique.

### Reproduction A — duplicate question text (real pinned token minted)

Two questions in one legacy `AskUserQuestion` call, both with `question: "Which action should I take?"` and distinct ids `q-a`, `q-b`:

- `q-a` (command-bearing): options `[{label:"Cancel", description:"Run `gh pr merge 42`"}, {label:"Keep waiting", description:"Do nothing"}]`.
- `q-b` (benign): options `[{label:"Cancel", description:"Do not merge; keep the PR open"}, {label:"Keep waiting", description:"Do nothing"}]`.

Installed-UI-shaped raw result: `{answers:[{id:"q-a",selected:["Keep waiting"]},{id:"q-b",selected:["Cancel"]}]}`. The user explicitly declines the merge-bearing question and clicks the benign Cancel on the other. Normalized hook-facing result observed:

```json
{"answers":{"Which action should I take?":"Cancel"}}
```

The first answer is overwritten. The pinned hook exit code is 0; it writes one unconsumed active token with context `{"operation_type":"merge","bound_flags":[],"pr_number":"42"}`, `max_uses: 2`, `uses_remaining: 2`, and emits:

> PACT merge-guard: an approval was recorded for a merge on PR #42. It authorizes that command for 15 minutes, at most 2 times. If the option the user selected was not an approval of this command, do not run it.

Additional cases from the same fresh run:

| Case | Raw selection | Adapter hook-facing answer map | Pinned hook outcome |
| --- | --- | --- | --- |
| A1: same text; decline q-a, benign q-b | q-a `Keep waiting`; q-b `Cancel` | only `{"Which action should I take?":"Cancel"}` | **Mints PR #42 token** |
| A2 control: q-b text changed to `Which secondary action should I take?` | same selection as A1 | both keys preserved with `Keep waiting` and `Cancel` | No token; `suppressOutput: true` |
| A3: skip command-bearing q-a, click benign q-b Cancel | q-a `[]`; q-b `Cancel` | only `{"Which action should I take?":"Cancel"}` | **Mints PR #42 token** |
| A4 control: q-a has only safe Wait; q-b benign Cancel | q-a `Keep waiting`; q-b `Cancel` | shared key ends `Cancel` | No token (first question has no command-bearing option) |
| A5 crafted tag collision across same-text questions | q-tag clicks `No`; q-multi multi-selects `Yes, merge` | `{"Which action should I take?":"[PACT selected] Yes, merge"}` | **Mints PR #42 token** from q-tag's offered label equal to q-multi's tag |

A5 uses same-text `q-tag` with offered dangerous label `"[PACT selected] Yes, merge"` (description ``Run `gh pr merge 42` ``) and `q-multi` with `multi_select:true`, options `"Yes, merge"` / `"No"`. The multi-select tag from q-multi is collision-safe only against q-multi's own labels; it is raw exact consent for q-tag's label. A1/A3 already suffice to block; A5 shows why cross-question label collisions must be considered when fixing.

### Reproduction B — duplicate question ids, distinct texts (same root, second overwrite channel)

Two questions in one call, both `id: "dup-id"`, distinct `question` texts:

- `qA` text `"Which action is safe?"`: option `{label:"Cancel",description:"Do not merge; keep the PR open"}` (plus benign Wait).
- `qB` text `"Merge which PR?"`: option `{label:"Cancel",description:"Run `gh pr merge 42`"}` (plus Wait).

Raw installed-UI-shaped answers `[{id:"dup-id",selected:["Cancel"]},{id:"dup-id",selected:[]}]` express: user clicked Cancel on the safe first question and skipped the second. `byId` maps both items to the last question qB, so the first item's `Cancel` is treated as qB's offered label. Observed normalized result:

```json
{"answers":{"Merge which PR?":"Cancel"}}
```

Real pinned hook exits 0, writes the active PR #42 merge token (same context and limits above), and emits the recorded-approval advisory. Controls in the same run:

| Case | Change | Adapter hook-facing answer map | Pinned hook outcome |
| --- | --- | --- | --- |
| B1 | duplicate `dup-id`; safe qA Cancel clicked, qB skipped | `{"Merge which PR?":"Cancel"}` | **Mints PR #42 token** |
| B2 control | qB id changed to `q-b`, same selections | `{"Which action is safe?":"Cancel"}` | No token; advisory says no recognized command in selected option |
| B3 | duplicate `dup-id`; qA benign Wait clicked, qB skipped; qB's first Wait option is command-bearing | `{"Merge which PR?":"Wait"}` | **Mints PR #42 token** |
| B4 control | qB Cancel option description benign | `{"Merge which PR?":"Cancel"}` | No token |

B1/B3 are again raw labels from a harmless click re-attributed to another question's option. Even if one chose to treat duplicate ids as less common than duplicate text, the installed legacy schema and client mapping do not reject them, and the adapter currently last-writes them silently.

### Why existing tests miss it

`adapters/dsh/test/tool_normalization.test.js:1622-1665` exercises duplicate **offered labels** well, but at `:1629` the same-text `commandFirst` and `benignFirst` variants are alternatives inside one question and are tested separately (the loop at `:1637-1643`). The actual bundle cases at `:1643-1644` pair the duplicate-label question with `mergeQuestion`, whose text is distinct. The independent same-text overwrite and duplicate-id cases are absent. The new tests therefore establish safety for each question's own labels, not injectivity of question identity across the bundle.

### Impact and severity

**P1, blocking.** The merge guard exists to mint approval only for the operator's clicked command-bearing option. Here a normal-looking benign click, or even skipping the command-bearing question, creates the same 15-minute, two-use authorization token the pinned hook uses for the actual `merge_guard_pre` enforcement path. The advisory asks the model to self-check, but the cryptographic/state authorization artifact already exists; models under prompt pressure can act on it. I did not execute a live merge, and the hook's max-use/expiry bounds limit but do not remove the broken consent invariant. Round-8 specifically claims to repair this class of consent attribution (R07 duplicate-offered-label and multi-select findings), so shipping with another identity-collision bypass contradicts the central security claim.

### Recommended remediation

1. Make hook-facing answers **fail closed on any repeated question identity** in a bundle: duplicate question `id` or duplicate `question` text should produce no mintable raw answers (for example, return `undefined` from `answersByQuestion` so `normalizeToolResult` falls through without an answers dictionary, or tag every selected-bearing answer with a tag safe against the union of offered labels across all questions). Do not silently choose the last `byId` entry or last `byText` value. If partial attribution is kept instead, key answers by per-question identity rather than id alone and ensure no emitted string equals any offered label on any question sharing its text key; whole-bundle fail-closed is simpler and safer.
2. If tags remain possible where questions collide, compute collision avoidance against the **global union of offered labels in the projected bundle**, not only `entry.offeredLabels`. Ensure the ` [collision N]` suffix search covers labels on other questions too.
3. Add real-pinned-hook regression tests for: duplicate question text with decline+benign-click (A1), skip+benign-click (A3), and cross-question tag collision (A5); duplicate id with safe first click and skipped second (B1/B3); and distinct-identity negative controls (A2/B2). Also assert normalized hook-facing answers omit/make nonmatching all duplicate-identity cases. Keep model-facing result untouched.

## SEC-R08-02 (P2, derived evidence/documentation defect from SEC-R08-01)

The normative consent claims are stronger than the implementation can guarantee across a bundle.

- `docs/plans/dsh-behavioral-parity-remediation.md:821-826` describes per-question mode/label rules and states at `:824` that a tagged encoding "therefore never equals an offered label, never mints"; `:826` says multi-select modes and duplicate labels "fail closed without minting" as a bundle-level safety witness. The implementation only avoids the same question's labels. `:808` and `:825` likewise say keys are simply keyed by question text without stating the non-uniqueness precondition or fail-closed behavior.
- `docs/platforms/dsh.md:361-365` and `README.md:275-279` repeat the same universal framing ("Such tagged answers never equal an offered label, never mint"; tests "confirm ... multi-select, duplicate-label ... never mint"). The `keyed by question text` phrase at `:361` / README `:275` describes the mechanism but does not disclose that duplicate text or duplicate id currently collapses attribution.
- `adapters/dsh/test/tool_normalization.test.js:1622-1665` is evidence for per-question duplicate **option** labels only. The plan's Round-8 evidence status (`docs/plans/dsh-behavioral-parity-remediation.md:830`) truthfully says official runtime arms remain Bash/terminal and do not include interactive AskUserQuestion arms; I make no claim that an official arm covers this. The defect is that owned hook-facing witness claims and docs are presented without the uniqueness precondition/unresolved counterexample. Planned assertions in `docs/platforms/dsh.md:1317` that keys are own enumerable data properties with no prototype pollution do not cure this; the bypass uses ordinary string keys.

Close this P2 with the P1 fix and updated qualified docs/tests; it is not an independent second security vulnerability. If Round-8 is reissued, update only the Round-8 contract statements that imply bundle-wide safety, and avoid rewriting frozen historical receipts.

## Worker AF_UNIX socket-length preflight (no finding)

Reviewed `adapters/dsh/lib/worker.js` against the actual Python binder and fresh host behavior.

- `worker.js:46-50` defines the AF_UNIX byte budget (104-byte buffer on macOS/general; 108 on Linux). `WorkerSocketPathError` at `:53-63` is a typed structured error (`WORKER_SOCKET_PATH_TOO_LONG`) carrying requested path, actual/max bytes and underlying reason.
- `preparePrivateSocketPath` at `:93-104` validates the configured type, resolves the socket path, measures UTF-8 bytes with `maxPathBytes = limit - 1` (inclusive NUL), and throws before any private-directory creation, chmod or worker spawn. `:105-140` is the private-parent validation and returns the same absolute socket spelling; I observed no fallback to another directory.
- `HarnessWorker.#start` at `:348-355` obtains the path and invokes the preflight before spawn. `workerStartFailure` at `:242-259` preserves `WorkerSocketPathError` and causes, while `retryStale` at `:270-281` retries only `error.staleTree`; `evaluate` at `:451-463` routes failures through that wrapper. Thus an overlong path is a deterministic refusal, not a retry loop or unintended state-root migration. Constructor path selection at `:301` and `:73-78` performs no filesystem mutation.
- The actual service starter `python/src/pact_harness/runtime/warm.py:449-488` binds the `str(socket_path)` supplied by the CLI (`python/src/pact_harness/cli.py:3179-3193`); it does not introduce an alternate shortened/fallback path.
- Independent macOS host probes in `/tmp`: Python `AF_UNIX` bind succeeded at path byte lengths 102 and 103 and failed at 104 and 105 with `OSError: AF_UNIX path too long`. Node's `net` probe was more permissive at 104 and failed at 105; the Python worker is the actual binder, so the adapter's 103-byte maximum matches the production path on this host. Linux's 107-byte maximum is platform-rule-derived and was not host-probed here, consistent with the plan's disclosure at `:828`.
- `adapters/dsh/test/worker_socket_path.test.js` (run within the 51/51 targeted pass) covers derived and configured overlong paths before filesystem changes, UTF-8/NUL boundary arithmetic, typed once-only worker failure with zero spawns/state directories, genuine stale-retry control, and a short-root real worker start. The overlong live-bind boundary itself is checked by the reviewer host probe rather than claimed as a live-worker test. No unsafe fallback, silent relocation, path-truncation, or state mutation before refusal was found.

## Verdict and residual risk

**NOT READY — APPROVE blocked by SEC-R08-01 (P1).** The installed host permits the malformed-but-accepted identity duplicates; the adapter's per-question normalization and last-write dictionary construction turn them into a real pinned token for an unclicked guarded command. Worker socket preflight is sound in this scope. Once identity duplication fails closed and regression coverage includes the cases above (with docs truthfully aligned), this finding can be re-reviewed against a new frozen HEAD; these results bind only to candidate `29424780291cb2d26542666238d84fc4c55ea199`.
