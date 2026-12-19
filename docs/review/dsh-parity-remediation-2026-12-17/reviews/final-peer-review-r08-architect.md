# Round-8 independent architecture, contract-truth and documentation review

**Reviewer:** `r08-architect-reviewer` (fresh independent reviewer; task-240)  
**Date:** 2026-12-17 (America/New_York)  
**Verdict: NOT READY — one independently reproduced blocking P1 defect at the consent-attribution boundary.**

## 1. Scope and basis of the verdict

- Frozen tracked candidate: HEAD `29424780291cb2d26542666238d84fc4c55ea199` (`fix: harden DSH consent projection and worker socket preflight`), branch `fix/dsh-parity-remediation-2026-12-16`, parent `758f0a2b47072c0df20acb6617bd82e69062cc8a`, worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` (WT below).
- I reviewed only that tracked source and its actual behavior, plus installed DeepSeek Harness `0.3.0-rc.4` read-only as the producer of native tool data. I inspected the Round-8 commit's 17-file diff against its parent and the surrounding pinned-hook implementation.
- I did **not** certify the old excluded Round-7 closure, sidecar, receipts or prior official evidence on disk. They were and remain superseded historical artifacts. The final official Round-8 closure/evidence is outside this review's signoff; a fix to the finding below changes the frozen source and requires a new freeze and evidence binding in any event.
- I made no tracked edits, committed nothing, weakened no test, and ran no real merge or guarded command. My only writes were this excluded report, isolated `/tmp/pact-r08-arch-review` scratch and small `/tmp/r08-*` probe files. The merge-guard probes used fresh temporary token directories and synthetic `AskUserQuestion` frames.

## 2. F-R8-AR-01 (P1, blocking) — the hook-facing answers dict is not injective for question text; a declined administrative approval becomes an escalated approval

### 2.1 What the producer and consumer contract actually allow

| Boundary | Authoritative shape or behavior | Consequence |
|---|---|---|
| Installed rc.4 `ask_user_question` schema, extracted read-only to `/tmp/r08_tool_ask_user_index.ts:44-70` | `questions` is an array of objects with required string `id` and `question`, optional labels/options and boolean `multi_select`. Neither ids nor question text are constrained to be unique. | Two distinct questions may legitimately carry the same visible text. |
| Installed rc.4 execution and authoring UI, extracted `/tmp/r08_QuestionComposer.tsx:286-296,344-362,564-567` | Execution maps each question to `{id, question, options?, multiSelect}`; the UI records and submits `{id, selected, custom?}` per question id; result answers are a list of those per-id records. | The native contract preserves distinct answers by question identity. Repeated text alone does not merge them at the producer. |
| DSH→PACT adapter, `adapters/dsh/lib/tools.js:871-948` | `byId` maps answers to questions by id. Each question is then normalized independently and written into one hook-facing record with `Object.defineProperty(byText, entry.text, {value: normalized, ...})` (`:941-945`). There is no duplicate-text or duplicate-id rejection for the bundle. | This is a lossy many-to-one projection. The later answer replaces the earlier value at the same property; the earlier answer is silently omitted from the dict the pinned hook receives. |
| Pinned PACT consumer, `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:477-511` | For every question the minter reads `answer = answers.get(q.get('question',''))` (`:480-486`) and matches it exactly to that question's option labels through `_selected_option_text` (`:182-200`, `:503`). | Both same-text questions are evaluated with the single winning answer string. The value that was actually clicked for one question is attributed to the other question too. |
| Pinned command extraction, `merge_guard_post.py:256-270,608-613` | Question command regions are keyed by `(operation_type, target)` with `setdefault`, so the first same-target region wins; the flag scan joins **all** selected option texts. The main `AskUserQuestion` branch (`:2238-2309`) then mints from that bundle. | If the first region is the declined `--admin` option and the later genuine click is the plain merge option, the first region names PR #42 while the later clicked text contributes `--admin`. The minted token is specifically bound to the escalated flag. |

This is an architectural producer/consumer mismatch, not merely a documentation wording issue: the adapter's stated purpose is to sanitize the native result into a conservative hook-facing contract, but its output key is coarser than the identity used for per-question consent. The pinned hook is entitled to rely on its own text-keyed dict; the adapter chose that dict and must not collapse two answered questions into one entry.

### 2.2 Independent deterministic reproduction against frozen code and real pinned hooks

Probe: `/tmp/r08-dup-q-probe.mjs`, executed as:

```sh
TMPDIR=/tmp/pact-r08-arch-review PYTHONDONTWRITEBYTECODE=1 node /tmp/r08-dup-q-probe.mjs
```

It imports the real frozen `adapters/dsh/lib/tools.js` and `events.js`, creates an actual `events.toolEvent(...)` for a neutral AskUserQuestion execution context, and feeds the normalized hook-facing input/result to the real pinned `merge_guard_post.main()` in a fresh temporary token directory. Only the token directory is redirected for isolation.

Two questions share the visible text `Approve the merge?` but have distinct ids:

- `q-admin`: option **Yes** has description `Run `gh pr merge 42 --admin``; option **No** has description `Do not merge with admin override`.
- `q-plain`: option **Yes** has description `Run `gh pr merge 42``; option **No** has description `Do not merge`.

Installed-shaped native answers in scenario A:

```json
[{"id":"q-admin","selected":["No"]},{"id":"q-plain","selected":["Yes"]}]
```

The operator explicitly declines the administrative option and approves only the plain option. The frozen adapter produces this hook-facing result instead:

```json
{"answers":{"Approve the merge?":"Yes"}}
```

Observed results (exit 0 for the driver; hook behavior below):

1. **Real pinned post-hook mints.** `merge_guard_post.main()` exits 0 and writes an active merge authorization token. Stderr reports `Merge authorization token written: ...`. Its token context is exactly `{"operation_type":"merge","bound_flags":["--admin"],"pr_number":"42"}`.
2. Its stdout observer warning explicitly describes the escalation: `PACT merge-guard: an approval was recorded for a merge on PR #42 with --admin. It authorizes that command for 15 minutes, at most 2 times. If the option the user selected was not an approval of this command, do not run it.`
3. **Real pinned pre-hook consumes and permits.** `/tmp/r08-dup-q-main-probe.py` (started by `/tmp/r08-dup-q-pre-probe.mjs`) then invokes the actual pinned `merge_guard_pre.main()` with a normal PreToolUse Bash frame whose command is `gh pr merge 42 --admin`, patching only the token directory. Result: exit 0, stdout `{"suppressOutput": true}`, stderr `[security] merge-authorized token consumed (slot 1/2): merge-authorized-…`. The consumed marker appears beside the remaining token file.
4. **Control on the same minted context.** Substituting the non-escalated command `gh pr merge 42` makes the real pinned pre-hook exit 2 with `permissionDecision: deny` and reason beginning `An authorization token exists but its approved operation does not match this command. The approved command and the executed command must be identical.` The token is not consumed. Thus the collision-created token is not a generic merge approval: it specifically authorizes the administrative command that the operator refused.

Other cases from the same driver show the attribution is the later answer regardless of meaning: genuine admin Yes + plain No normalizes to `No` and mints no approval (the real admin approval is lost); both No stays No; plain No first and admin Yes second normalizes to Yes and legitimately mints the admin context because the operator really clicked admin Yes. The defect is loss of per-question identity, producing both false-positive and false-negative consent outcomes.

These are deterministic tests of the frozen adapter output and the genuine pinned hook logic, not a live UI click or evidence that the exploit was exercised in a real GUI session. The installed source contract independently establishes that the producer can emit the duplicate-text shape. No user token directory or real repository was touched.

### 2.3 Impact

- **P1, blocking.** A user who explicitly answered **No** to an option offering `gh pr merge 42 --admin`, and separately clicked **Yes** only for `gh pr merge 42`, can cause PACT's own pinned guard to mint and then allow the administrative override for 15 minutes/two uses. The warning even names `--admin`, but the authorization decision has already misattributed consent.
- The same collision can authorize any privileged flag or command content in a declined option's description that the pinned extractor attributes to the `(operation_type,target)` pair or scans from the joined selected text. It can also silently discard a legitimate approval of the command-bearing question (real admin Yes lost when a same-text later question says No), or misattribute an approval to the first question's command region.
- This violates the Round-8 stated fail-closed boundary and undermines the security value of the very consent projection it hardens. No separate threat-model escalation is required: two ordinary distinct questions with the same prompt are accepted by the native interface.

### 2.4 Why the Round-8 tests miss it

- The ordinary Round-8 projection/duplicate-label tests in `adapters/dsh/test/tool_normalization.test.js` exercise each single question in isolation or distinct-text bundles. They verify per-question multi-select, duplicate offered labels, unoffered/tagged values and Recommended restoration, but not injectivity of the final dict across questions.
- In `real_pinned_merge_guard_duplicate_offered_labels_fail_closed_both_orders_and_bundle` (`:1622-1665`), the same-text assertions at `:1629` compare separate standalone question variants; each bundle uses different text. The bundled cases (`:1642-1655`) pair a `mergeQuestion` whose text is `Approve merging PR #42?` with a duplicate-label `Cancel which action?` question. They therefore never present two answered questions with identical text to the real pinned hook.
- Tests asserting a tagged answer is never omitted likewise use no colliding text. A tag on the earlier entry does not survive assignment to the same `byText[entry.text]` property.

### 2.5 Contract-truth / documentation consequence (P2-F-R8-AR-02, derived from F-R8-AR-01)

`docs/platforms/dsh.md:361-365` promises that answers match by `id`, tagged answers `never equal an offered label, never mint, and are never omitted as answers`, and custom/tagged answers `never mints or consumes a token`. The repeated qualification block at `:1286-1317` repeats these guarantees for the hook-facing projection (including `:1312` `is never omitted and never mints or consumes a token`). These statements are true per normalized entry but false for the hook-facing bundle as delivered: a same-text earlier answer is overwritten and omitted regardless of whether it was a plain offered label or would have been tagged. The docs mention that the dict is keyed by question text but do not state any uniqueness precondition or fail-closed behavior for collisions; the implementation has none. This is one root cause with two faces — P1 authorization behavior and P2 inaccurate normative contract — not two independent vulnerabilities. It should be corrected with the fix, not merely documented as a limitation.

## 3. Nonblocking observation (P3, historical editorial residue)

`docs/plans/dsh-behavioral-parity-remediation.md:810` is inside §18 explicitly headed `Revision 9 Addendum (historical; superseded by §19)`, and `:802` says Round-7 eligibility statements are historical and §19 controls. Its opening sentences now correctly describe static, human-maintained eligibility and generic audit limits. Its final sentences nevertheless retain present-tense `its matrix records eligible: true only when ... Round-7 EV-RUNTIME-F01-ARMS ... exact frozen Round-7 source.` The controlling Round-8 Revision 10 text at `:817-821` correctly states the Round-8 condition. Mitigated by the prominent historical/superseded labels and should not control any engineer or evidence reading; editorial cleanup only, not a blocking or independent finding.

## 4. Areas examined with no blocking architectural finding

- **Unique-identity consent normalization.** For unique question text/ids, `tools.js:623-630,830-948` projects snake_case mode into fresh camelCase hook-facing records while leaving native/model-facing arguments untouched; exact unique offered-label click, unambiguous Recommended restoration, conservative multi/malformed/ambiguous/custom/duplicate-label tagging, and collision-safe `[collision N]` behavior match the stated hook-facing contract and pinned consumer. Installed rc.4's producer code confirms the need for snake_case projection and Recommended restoration. The missing whole-bundle identity guard is the P1 above.
- **Worker AF_UNIX path preflight.** `adapters/dsh/lib/worker.js:35,46-63,93-104,242-260,270-281,328-354` measures the resolved path in UTF-8 bytes against the platform `sun_path` maximum before directory validation/creation/chmod; raises a typed `WorkerSocketPathError` carrying typed limit metadata; wraps startup failure without stale-tree retry; only genuine stale-tree errors retry. `adapters/dsh/index.js:1000-1022` fails the ask closed as `pact-harness` when gates are enforced rather than falling back to another directory. Tests in `worker_socket_path.test.js` give deterministic refusal-before-filesystem evidence, typed non-retry, retry positive control and short-root real-worker control. No production defect found here. The limit is source-derived from platform constants and tests derive boundaries from it; the docs/tests do not claim a Linux kernel probe or an exact-maximum real bind. Not promoted to live-host evidence by this review.
- **Truthful evidence limits.** The Round-8 docs/matrices, read alongside `tools/parity_evidence`, distinguish statically declared human-maintained promotion eligibility from what generic receipt/schema/manifest/audit validation actually checks; audit success is not represented as gate coverage or eligibility proof. External host limits remain shadow/blocked/ineligible and no host graceful-turn-end enforcement is claimed. This is accurate in the reviewed unique-identity scope and not a replacement for fixing the consent contract above.
- **Test-only isolation changes.** The touched `harvest_root`, `project_memory_guard`, `project_memory_integration` and `wire` test adjustments isolate ambient environment/realpath sockets and update raw multi-select join expectations to the new tagged vocabulary; I found no production weakening or test skip introduced to hide a failure. They do not cover the colliding-text bundle.

## 5. Verification ledger (read-only, candidate's frozen behavior)

All commands ran from WT with isolated `TMPDIR=/tmp/pact-r08-arch-review`, `PYTHONDONTWRITEBYTECODE=1`; Node runs also used `PYTHONPATH="$WT/python/src"`. Counts are observed results, not inferred totals.

| Command | Observed result |
|---|---|
| `node --test adapters/dsh/test/tool_normalization.test.js` | exit 0; tests 46, pass 46, fail 0, skipped 0. Includes the new real-pinned-hook consent tests. |
| `node --test adapters/dsh/test/worker_socket_path.test.js` | exit 0; tests 5, pass 5, fail 0, skipped 0. Includes short-root real Python worker control. |
| `node --test adapters/dsh/test/harvest_root.test.js adapters/dsh/test/project_memory_guard.test.js adapters/dsh/test/project_memory_integration.test.js adapters/dsh/test/wire.test.js adapters/dsh/test/native_ask.test.js` | exit 0; tests 158, pass 158, fail 0, skipped 0. |
| `python3 -m pytest -q python/tests/test_claim_matrix.py python/tests/test_gate_matrix.py python/tests/test_docs_claims.py python/tests/test_parity_runtime_witnesses.py` | exit 0; 119 passed, 1 warning in 37.71s. Warning was an external pytest-asyncio deprecation notice, not a test result. |
| `TMPDIR=/tmp/pact-r08-arch-review PYTHONDONTWRITEBYTECODE=1 node /tmp/r08-dup-q-probe.mjs` | exit 0; deterministic finding reproduction described in §2.2; real pinned post minted admin-bound token for declined admin option. |
| `PYTHONDONTWRITEBYTECODE=1 TMPDIR=/tmp/pact-r08-arch-review PYTHONPATH="$WT/vendor/pact-plugin/pact-plugin/hooks" node /tmp/r08-dup-q-pre-probe.mjs` | exit 0; real pinned pre `main` consumed and allowed the declined-option token for `gh pr merge 42 --admin`; denied the same minted context for plain `gh pr merge 42`. |

**State hygiene.** HEAD and branch remained `29424780291cb2d26542666238d84fc4c55ea199` / `fix/dsh-parity-remediation-2026-12-16`. The reviewer changed no tracked file. At the final check, `python/tests/test_docs_evidence_ledger.py` showed an unstaged 5-insertion/4-deletion concurrent modification timestamped 15:47:34 (collection/skip-inventory counts), not made by this reviewer and not part of the reviewed commit; I neither reverted nor relied on it. My finding and probes use the tracked `tools.js`/`events.js` and pinned hook files, unaffected by that concurrent edit. Existing excluded review/closure documents were not edited or certified by me.

## 6. Required remediation and exit criteria

1. In the hook-facing projection (`adapters/dsh/lib/tools.js`), make non-unique question identity fail closed for the **entire** bundle before any mintable answer dictionary is delivered. Repeated question `id` or repeated normalized question `text` must suppress all projected answers for that bundle (not merely the colliding entry), so neither a later genuine click nor the winning value can mint from a malformed bundle. Do not mutate native/model-facing arguments or results.
2. Add real pinned merge-guard regressions, not only pure normalizer assertions: duplicate text decline-admin + click-plain must not mint and must not create/allow an admin token; skip/decline admin + benign later click; duplicate-text tag/collision cases; duplicate-id distinct-text cases including answered-first/skipped-second. Retain positive controls that genuinely unique questions still mint/consume, and genuine admin approval with a distinct plain question is not falsely refused.
3. Correct `docs/platforms/dsh.md:361-365,1286-1317`, the Revision 10 plan text and any affected claim/gate-matrix or test descriptions to state the whole-bundle uniqueness precondition and fail-closed behavior; remove unqualified `never omitted` wording. Keep the evidence-limit wording as is; it is honest.
4. Re-freeze the changed tracked candidate and regenerate/audit official evidence for that new source before any closure report claims zero residual blockers. This review is **NOT READY / APPROVE blocked by F-R8-AR-01**.
