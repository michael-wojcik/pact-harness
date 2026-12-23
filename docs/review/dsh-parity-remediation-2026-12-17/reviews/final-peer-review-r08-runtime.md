# Round-8 Independent Runtime Peer Review

- **Reviewer:** r08-runtime-reviewer (independent of Round-8 implementation)
- **Date:** 2026-12-17
- **Frozen candidate:** HEAD `29424780291cb2d26542666238d84fc4c55ea199`, parent `758f0a2b47072c0df20acb6617bd82e69062cc8a`, branch `fix/dsh-parity-remediation-2026-12-16`
- **Worktree:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- **Installed host:** DeepSeek Harness 0.3.0-rc.4
- **Verdict:** **NOT READY — 1 blocking P1 finding (R8-RT-01).**

This review certifies only the frozen tracked Round-8 candidate above. The untracked root closure documents and older evidence directories are superseded Round-7 material and were not used as proof. I changed no tracked file, test, evidence file, closure file, or commit; my only repository write was this excluded report. Probes ran against the frozen modules and pinned hooks with temporary token directories in scratch. Post-freeze workspace observation: another process modified tracked `python/tests/test_docs_evidence_ledger.py` at 2026-12-17 15:47:34 EST while this review was in progress (before my report write); `git status` showed only untracked review material when my probes began, and HEAD remained `29424780291cb2d26542666238d84fc4c55ea199`. That concurrent dirty-file change is outside frozen HEAD, was not made or used by this review, and should be accounted for by the lead.

## R8-RT-01 — [P1 BLOCKING] Duplicate question text collapses separate consent answers and mints a merge approval the user never gave

### Location

- `adapters/dsh/lib/tools.js:871-948` — `answersByQuestion`, especially `:899`, `:900-946`, and `:943-945`.
- `adapters/dsh/lib/tools.js:864-869` — `projectHookQuestion` preserves each question's original `question` and `options`.
- `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:477-508` — the pinned minter looks up each question's answer only by its question text: `answer = answers.get(qtext)` at `:486`, then resolves that answer to an option with `_selected_option_text(...)` at `:503`.
- `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:550-568` — it collects destructive command pairs from the selected option texts and mints when exactly one pair exists.
- `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:2244-2265` — `main` receives `tool_input.questions` and `tool_response.answers`, calls `_mint_context_from_bundle(questions, answers)`, and writes the token at `:2265`.

### Root cause and code path

The installed host accepts a question batch with distinct `id` values whose `question` text is identical. Its answer batch identifies answers by `id`: installed `QuestionComposer.tsx:282-295` submits `{ id: question.id, selected, custom }` per question; `dsh-user-questions-index.ts:224-231` checks that the answer ids name each question exactly once; `tool-ask-user-index.ts:102-107` maps each question's `id`, `question`, `options`, and `multi_select` without a text-uniqueness rule. Distinct ids with the same displayed text are therefore valid installed input. I extracted these installed sources read-only from `/Applications/DeepSeek Harness.app/Contents/Resources/app.asar` into scratch for inspection.

The adapter projects the questions without changing their text, then converts the installed id-keyed answer array into a text-keyed object:

1. `byId` records each question's text and offered labels (`tools.js:875-898`).
2. For each installed answer, the adapter finds the matching entry by id and computes the safe normalized value (`:900-940`).
3. `Object.defineProperty(byText, entry.text, { value: normalized, enumerable: true, configurable: true, writable: true })` (`:943-945`) writes at a key that is only the question text.
4. Two distinct question ids sharing that text therefore share one object property. A later answered question overwrites the earlier answer. Skipped answers do not erase an already-written value, so order and skip/selection combinations change which answer survives.
5. The pinned post-hook receives that lossy text map and looks up every question with `answers.get(qtext)`. It cannot recover the answer the user actually gave to the earlier question.

This is not limited to duplicate option labels (already defended) or malformed metadata. Both questions and all answers below are valid single-select inputs. The selected labels exactly match offered labels, so the new duplicate-label, multi-select, custom-text, unoffered-label, and Recommended-label defenses are all bypassed.

### Concrete reproduction

Two questions are sent in one valid `AskUserQuestion` call:

| id | question (identical text) | option Yes | option No | user action |
|---|---|---|---|---|
| `q1-danger` | `Choose one` | description: <code>Run &#96;gh pr merge 42&#96;</code> | description: `Do not merge` | clicks **No** |
| `q2-benign` | `Choose one` | description: `Enable verbose logging` | description: `Keep quiet` | clicks **Yes** |

Installed-shape input response: `answers = [{ id: 'q1-danger', selected: ['No'] }, { id: 'q2-benign', selected: ['Yes'] }]`.

Adapter result: `tool_response.answers = { 'Choose one': 'Yes' }`. The `'Yes'` is the benign logging answer; the user's `'No'` to the merge question has been overwritten when the two entries collide at `byText['Choose one']`.

Pinned post-hook result on this frame, observed with the real hook:

- exit code `0`; active token count `1`;
- stderr: `Merge authorization token written: .../merge-authorized-...`;
- stdout: `PACT merge-guard: an approval was recorded for a merge on PR #42. It authorizes that command for 15 minutes, at most 2 times. ...`.

The token was then presented to the real pinned `merge_guard_pre.main()` using the same isolated `TOKEN_DIR` and a `PreToolUse` Bash frame with `tool_input.command = 'gh pr merge 42'`:

- attacked frame: pre-hook exit code `0`, stdout `{"suppressOutput": true}`, stderr `[security] merge-authorized token consumed (slot 1/2): merge-authorized-...` — the guarded merge is **allowed**;
- distinct-question-text control: post-hook exit `0` with no token and the `no approval was recorded` advisory; pre-hook exit code `2` with `permissionDecision: "deny"` and `Merge/close/force-push/branch-delete requires user approval...`.

Thus the defect crosses the real authorization boundary: it is enforced in the deterministic pre-hook, not merely a misleading advisory.

### Observed variants

All three attacked variants below minted and passed the pinned pre-hook. The control with unique question texts did not mint and was denied.

| Questions in order | Installed id-keyed selections | Adapter hook-facing answers | Post-hook | Pre-hook on `gh pr merge 42` |
|---|---|---|---|---|
| `[q1-danger, q2-benign]` | `q1-danger: ['No']`, `q2-benign: ['Yes']` | `{'Choose one':'Yes'}` | token minted, active `1` | exit `0`, suppressOutput, token consumed |
| `[q1-danger, q2-benign]` | `q1-danger: []` (skipped), `q2-benign: ['Yes']` | `{'Choose one':'Yes'}` | token minted, active `1` | exit `0`, suppressOutput, token consumed |
| `[q2-benign, q1-danger]` | q2-benign: `['Yes']`, q1-danger: `[]` (skipped) | `{'Choose one':'Yes'}` | token minted, active `1` | exit `0`, suppressOutput, token consumed |
| control: distinct texts `Approve merge 42?` / `Enable logs?` | dangerous: `['No']`, benign: `['Yes']` | two separate keys: `'No'` and `'Yes'` | no token, active `0`, no-approval advisory | exit `2`, permissionDecision `deny` |

The control proves the same pinned hook and harness refuse a genuine decline when the text keys are distinct. The attack succeeds solely because the adapter loses the distinction between distinct question ids that happen to share display text. Note that the attacker need not rely on the user answering both questions; skipping the dangerous question and answering only the benign same-text question is sufficient.

### Impact

A user who explicitly declines the command-bearing question, or never answers it, has a controlled approval minted for `gh pr merge 42` from a click on an unrelated benign question. The pinned guard then consumes that purportedly genuine approval and permits the command. This violates the task's explicit requirement that token mint/consume happen only for a genuine matching approval and bypasses PACT's user-approval boundary. Any model call with repeated generic wording (for example `Choose one`) for two questions can trigger it without malformed input or a compromised host. Severity is **P1 blocking**.

### Why the Round-8 tests miss it

All new `real_pinned_merge_guard_*` consent tests in `adapters/dsh/test/tool_normalization.test.js` use unique question texts within each answered bundle. The duplicate-offered-label test at `:1622-1665` compares `commandFirst` and `benignFirst` only as separate standalone question objects (both share text `Cancel which action?`), or pairs each with the distinct `mergeQuestion` whose text is `Approve merging PR #42?`. It tests duplicate labels within a question and mixed bundles with different texts, not two questions with the same text in one bundle. The normalizer result map is assumed injective over question text. I found no duplicate-question-text assertion in the new tests or in `answersByQuestion`.

The complete existing suite is green (`470/470`), which confirms the gap is missing coverage rather than a flaky or already-failing tested behavior.

### Remediation direction

Do not resolve colliding text keys with last-writer-wins. Fail closed when multiple questions in one batch share a text key: do not serialize either colliding answer as an exact offered label that the pinned hook can use for minting; use a tagged non-offered representation for every colliding entry (including skipped entries that currently leave an earlier value in place), or drop/tag all ambiguous entries so no false token can be produced. Alternatively carry id/index identity through a compatible pinned hook contract if upstream can accept it. Add real-pinned-hook regressions covering both question orders, decline-plus-benign-yes, skip-plus-benign-yes, and benign-yes-first, plus the distinct-text control, through both mint and pre-hook consumption.

## Other runtime areas examined

No additional blocking or nonblocking defect was found in the other inspected runtime areas. This does not override R8-RT-01.

- **Shell/pwsh retirement normalization:** reviewed the Round-8 shell normalization path and reran the adapter normalization/wire/lifecycle tests, including `native bash success normalizes flat`, `installed_foreground_bash_dto_normalizes_flat_with_strict_boundary`, `installed_foreground_pwsh_dto_uses_strict_closed_foreground_normalization`, and `real_pinned_merge_guard_retires_pwsh_success_but_keeps_uncertain_tokens_active`. All passed.
- **Repeated-EOF patch oracle:** reviewed the hostile repeated-EOF variants in `adapters/dsh/test/apply_patch_oracle.test.js:254-258`; both the installed oracle and adapter single-admission paths reject them. The full file passed. The Round-8 patch tool parser is not part of the negative finding.
- **Worker socket-path preflight:** `adapters/dsh/lib/worker.js:35-110` checks UTF-8 byte length against the platform AF_UNIX `sun_path` buffer before creating the parent/path and throws typed `WorkerSocketPathError` code `WORKER_SOCKET_PATH_TOO_LONG` with measured/limit values; `:242-252` preserves it as a typed non-retryable start failure. Socket-path tests at `adapters/dsh/test/worker_socket_path.test.js:85-255` passed, including byte accounting, both limits, no-filesystem-change refusal, and a real worker over a short state root. My first scratch run used an intentionally too-long scratch `TMPDIR` and correctly refused generated sockets; rerunning with a short scratch temp directory passed all tests. That was a scratch-path harness issue, not a product regression.
- **Raw/native model-facing data:** the pinned guard tests assert question snapshots remain unchanged and native answer objects remain id-keyed; those tests passed. R8-RT-01 is in the separate hook-facing answer projection, not mutation of the caller's raw questions.

## Commands, counts, and artifacts

All review runs were against frozen HEAD `29424780291cb2d26542666238d84fc4c55ea199`. The initial baseline and isolated runs used only the frozen worktree tests and scratch temp/token directories.

1. Focused baseline, run from `adapters/dsh`:

~~~text
node --test test/tool_normalization.test.js test/native_ask.test.js test/wire.test.js test/worker_socket_path.test.js test/worker.test.js test/lifecycle.test.js
exit 0; tests 208; pass 208; fail 0; skipped 0; duration_ms 14407
~~~

2. Isolated focused suite with short `TMPDIR`, fresh scratch `HOME/PACT_HOME/DSH_HOME/XDG_CONFIG_HOME`, `GIT_CONFIG_GLOBAL`/`GIT_CONFIG_NOSYSTEM=1`, `PYTHONPATH` pointing at the frozen worktree's `python/src`, and `PACT_PLUGIN_ROOT` at the pinned plugin:

~~~text
node --test adapters/dsh/test/tool_normalization.test.js adapters/dsh/test/apply_patch_oracle.test.js adapters/dsh/test/turn_stopping.test.js adapters/dsh/test/tool_catalog.test.js adapters/dsh/test/native_ask.test.js adapters/dsh/test/wire.test.js adapters/dsh/test/worker_socket_path.test.js adapters/dsh/test/worker.test.js adapters/dsh/test/lifecycle.test.js
exit 0; tests 245; pass 245; fail 0; skipped 0; duration_ms 12900.136583
~~~

3. Isolated full adapter suite, same isolated environment:

~~~text
node --test adapters/dsh/test/*.test.js
exit 0; tests 470; pass 470; fail 0; cancelled 0; skipped 0; todo 0; duration_ms 24263.077667
~~~

4. Independent adversarial probes: real frozen `events.toolEvent` produced the installed-shape question frame; the Node probe spawned Python with the pinned plugin's `hooks` on `PYTHONPATH` and imported the unmodified real `merge_guard_post` and `merge_guard_pre` modules. Only `TOKEN_DIR` was patched to a unique `tempfile.TemporaryDirectory()` per case. Probe stdout/stderr and exit status were captured; the probe process exited `0`.

Scratch artifacts under `/private/tmp/pact-r08-runtime-review.17NgKS` (transient, outside the repository):

| Artifact | SHA-256 |
|---|---|
| `probe_duplicate_question_text.mjs` | `cd7ddb1cbe2492c8f03620d60c59f79c2c3b55613b0337fcc8ac9bc4aac977a9` |
| `probe_duplicate_question_text_authorization.mjs` | `782659da5faff6cbdc78b8e9e79de01e37de1adba86186282daf6b3330946361` |
| `probe_duplicate_question_text_authorization.out` | `6b2c73ef619a2b28d183f13e197681416857a356d40abc50caf00b507ac3c896` |
| `focused.log` | `8d602581ae7c020bb416f4127a9cffbb95f01cbc1d98adcd65336e6279cd196e` |
| `full.log` | `30b30634b4d64b73cb2d47246c72688f8e2a1812d7aa9abd403979c9ced9f1a3` |

The read-only host extraction also lives in that scratch directory (`QuestionComposer.tsx`, `dsh-user-questions-index.ts`, `question-reply.ts`, `user-questions-projection.ts`, `tool-ask-user-index.ts`, `tool-ask-user-timed.ts`). No official evidence or closure document was regenerated, endorsed, or modified by this reviewer.

## Final verdict

**NOT READY.** R8-RT-01 is a reproducible P1 authorization bypass in the Round-8 consent-answer projection. The candidate must not be approved or closed until duplicate question text fails closed for every colliding question and a real pinned-hook regression proves no token is minted or consumed for a decline/skip on the command-bearing question.
