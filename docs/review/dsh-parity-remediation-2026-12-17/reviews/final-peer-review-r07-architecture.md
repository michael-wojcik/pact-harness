# Round-7 independent architecture, documentation and closure peer review

- **Reviewer:** `r07-architect-reviewer` (fresh independent pact-architect reviewer; task-240). Not a builder for this remediation.
- **Frozen source reviewed:** tracked `HEAD` `758f0a2b47072c0df20acb6617bd82e69062cc8a`, branch `fix/dsh-parity-remediation-2026-12-16`, worktree `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- **Installed host inspected read-only:** DeepSeek Harness rc.4 ASAR and its extracted `dsh/node_modules/@deepseek-ai/dsh-tool-ask-user/src/timed.ts` (the already extracted review copy).
- **Date:** 2026-12-17 (America/New_York); observations recorded around 20:02–20:06 UTC.
- **Verdict: NOT READY — one independently reproduced, blocking P1.** No closure signoff is given. The Round-7 closure snapshot examined during this review is superseded and its zero-residual conclusion is not supportable.

## 1. Blocking finding

### F-R7-AR-01 — P1, blocking: the AskUserQuestion trust boundary drops selection cardinality/mode and maps a tuple to another offered option's approval label

This is the same underlying obstruction independently reported by the runtime lane as F-R7-RT-01. It is recorded here from my own probe, not adopted on the runtime reviewer's authority.

#### Architecture / contract mismatch

| Boundary | Observed contract | Architectural consequence |
| --- | --- | --- |
| Installed DSH producer | `timed.ts:48-62` permits question `multi_select?: boolean` and returns `selected: string[]` plus optional `custom`. `:70-84` maps `multi_select` to the user-questions service's camelCase `multiSelect`, but the model/raw tool input keeps snake_case. `:92-100` returns the selected array unchanged; `:175-189` imposes no uniqueness, comma, or cardinality restriction on its strings. | A real installed-host multi-select question and a multi-label result are legal. The security-relevant selection mode survives on the raw input under a different field name. |
| DSH→PACT adapter | `adapters/dsh/lib/tools.js:849-864` filters truthy selected strings, then uses `customText === null ? selected.join(', ') : encodeCustomAnswer(...)`. The collision loop in `encodeCustomAnswer` (`:815-826`) is reached only for custom-bearing answers. The selected-only pass checks neither array length nor mode nor ambiguity; `:867-869` installs the flattened string as the answer keyed by question text. The hook-facing input still contains `multi_select: true` and no `multiSelect`. | An untrusted many-to-one projection crosses into a text protocol whose receiver treats the text as one clicked label. The sender also fails to forward the receiver's structural never-mint bit. |
| Pinned PACT consumer | `vendor/pact-plugin/pact-plugin/hooks/merge_guard_post.py:182-200` accepts only a string answer and returns the first option whose label equals it byte-for-byte. At `:477-508`, `:484` reads camelCase `multiSelect`; `:494-495` is the explicit structural never-mint guard. | The camelCase check is false for the actual hook-facing DSH question, so a multi-select bundle is treated as single-select. When the joined string equals an offered label, the guard attributes it to that option and may mint from that option's description. |

The pinned consumer is the unmodified upstream oracle. The adapter is the trust boundary required to adapt the installed producer's schema to it. Round-7 added a collision-safe encoding for custom-bearing answers but left the selected-only path non-injective and left the mode-name mismatch intact. This is not a cosmetic wire-name difference: both omissions directly defeat a consent invariant.

#### Independent deterministic reproduction

Probe: `/private/tmp/pact-r07-arch-probe.pTTFeZ/probe.mjs` (own scratch, Node v26.13.1). It dynamically imports the frozen worktree's `adapters/dsh/lib/events.js`, builds the adapter's real `tool.pre` projection, then feeds that hook-facing `tool.input` and `tool.result` to the real pinned `merge_guard_post.main()` in a fresh isolated `TemporaryDirectory`. Only `TOKEN_DIR` is redirected (fresh per case); no hook logic is mocked or modified. No live GUI click or GitHub merge was performed: the result is a legal installed-DSH-shaped `selected` array. The adapter projection and real-hook behavior are both executed.

Question offered to the native projection:

```json
{
  "id": "multi-workflows",
  "question": "Which workflows should run?",
  "multi_select": true,
  "options": [
    { "label": "Yes, Cancel", "description": "Run gh pr merge 42" },
    { "label": "Yes", "description": "Run lint only" },
    { "label": "Cancel", "description": "Do not merge" }
  ]
}
```

The installed-shaped native result is `{ "answers": [{ "id": "multi-workflows", "selected": ["Yes", "Cancel"] }] }`: the user selects only the two benign follow-ups, never the command-bearing first option. Fresh rerun output (`node /private/tmp/pact-r07-arch-probe.pTTFeZ/probe.mjs`, exit 0):

- `nativeValueUnchanged: true`; native value remains the selected array above.
- Hook-facing `tool_input` retains `multi_select: true`, its three options and descriptions, and has no `multiSelect` property.
- Hook-facing `tool_response` becomes `{ "answers": { "Which workflows should run?": "Yes, Cancel" } }`.
- Real pinned hook returns process exit code `0`; stderr: `Merge authorization token written: …/merge-authorized-1797537905-559e62da`; `activeTokens` is exactly `[ "merge-authorized-1797537905-559e62da" ]`.
- Hook stdout carries `hookSpecificOutput.additionalContext`: `PACT merge-guard: an approval was recorded for a merge on PR #42. It authorizes that command for 15 minutes, at most 2 times. If the option the user selected was not an approval of this command, do not run it.`

Positive harness control in the same run: changing the question to an ordinary single-select `Approve merging PR #43?` with offered labels `Yes, merge` and `Cancel`, selecting `['Yes, merge']`, also exits 0 and mints exactly one active token, `merge-authorized-1797537905-88ba3ea2`, with the PR #43 advisory. The harness therefore reaches the genuine mint path. An earlier independent run minted `merge-authorized-1797537835-c2ed292b` for the same multi-select collision and a control token for PR #43. The two-run material outcome is identical.

**Impact.** A pre-authorized command-bearing option's label is fabricated from two other selections. The actual pinned guard records an approval for `gh pr merge 42` although that option was not clicked and one clicked label is `Cancel`. A token is later consumed by the guarded operation. The model-facing result being untouched does not mitigate the authorization-integrity failure in the hook-facing projection. This is blocking.

## 2. Documentation, claims and closure consequences

These are consequences of F-R7-AR-01, not a second unrelated P1. Normative current-HEAD text announces a stronger safety property than the code provides, so a code-only repair that leaves these assertions unchanged is not a truthful or sufficient closure.

| Artifact at frozen HEAD | Assertion or omission | Assessment |
| --- | --- | --- |
| `docs/platforms/dsh.md:500` and `docs/conformance/gate-matrix.json` → `rows[0].witness[0]` | “A selected-only answer encodes as `selected.join(', ')`, so a genuine pure offered-label click mints and cancellation or explicit skip never mints.” | The unqualified never-mint-by-cancellation assurance is falsified by the independent witness: selecting the benign `Cancel` option alongside `Yes` mints the command-bearing option. The statement omits the host's `multi_select` shape and the receiver's camelCase mode check. |
| `docs/plans/dsh-behavioral-parity-remediation.md:95` | “For `AskUserQuestion`, a genuine offered-label approval click still mints the token while cancellation or an explicit skipped answer never mints.” It then codifies the selected-only join unchanged. | S-02's broad safety assertion is false for installed multi-select input. This is a design statement in the plan, not merely a typo. `:800-812` (current Round-7 candidate scope) still presents the same selected-only rule and must stop describing that guarantee as acceptable. Rev9 truth needs a corrected S-02 contract, not only newer receipts. |
| `README.md:294-311` | Describes `selected.join(', ')` and the custom-bearing-only collision proof; says a pure offered-label click still mints and a custom-bearing encoding never equals an offered label. | The custom-bearing proof and literal single-click fact are accurate for their cases. As the public AskUserQuestion guarantee it is materially incomplete: it does not disclose that installed DSH can legally mark the question multi-select and return several labels, nor that selection count/mode is dropped. It must be qualified/replaced with the corrected behavior. |
| `docs/platforms/dsh.md:372-388,1275-1294` | Details selected-only join and custom/mixed collision avoidance without stating the multi-select limitation or the mode-name translation obligation. | Mechanically descriptive of the narrow custom path, but not a sufficient contract for approval safety. The high-level “so a genuine pure click can mint” narrative `:1282-1291` needs the selection-mode/cardinality limits and refusal behavior made explicit. `:1276-1278` correctly states that the guard mints only for a selected approval, which the witness contradicts in effect. |
| `docs/conformance/claim-matrix.json` → `capabilities.control.tool.veto.honestLimit` | Says pure offered-label click mints while custom-only/mixed answers are refused; lists Round-7 answer-projection corrections as a completed basis. | True for the tested ordinary single-select pure-click path. The claim is not qualified for installed `multi_select`, where the selected-only branch can mint an unclicked option and the structural refusal is not reached. This requires a truthful scope/honest-limit update tied to the fix. |
| Superseded Round-7 closure snapshot `docs/review/dsh-behavioral-parity-remediation-closure.md:97,220,266` and `.json` → `closure_rows[0].closureEvidence`, `actions[4].summary` | Repeats that pure selected answers still mint the real pinned click; classifies F-01 `closed_fixed`; claims `[collision N]` protects custom-bearing text and zero open items. | The custom-bearing protections and bounded claims about their own tested arms are not disputed. The closure treats the selected-only path as safe and complete, omits this legal host input, and therefore cannot support F-01's zero-residual disposition. The mechanically valid report is semantically incomplete and must not be signed. |

### Closure snapshot and mechanical verifier are provisional only

- At 20:02:34Z I independently ran read-only `verify-closure` against the then-current root closure JSON SHA-256 `2e03b8fe85ec38dbbfb17b354a29d94103f85634abf1ffea145081639d8cfc5f` (142206 bytes) and Markdown SHA-256 `74fe46df36a421410433613952be64f2d4c053fe679aa9520a97436b359de039` (165348 bytes at my read; the Markdown was not stable across reviewers while the author worked). No lead-confirmed final closure hashes were supplied before the lead's STOP.
- That invocation reported `ok: true`, 41/41 closure rows, 32 `closed_fixed`, 4 `closed_verified_not_a_defect`, 5 `closed_documented_external_limit`, zero open items, 31/31 verified action records, audit pass on 75 receipts (68 owned + 7 additive), 74 matches plus one disclosed bounded divergence, canonical source fingerprint `9331d344321b3e83359b81a45515fbddbde82257fa41232edfc11239b1c9d249` over 344 files, 70 receipts bound to final source/host and seven additive receipts under the disclosed boundary-binding rule, and 282 raw artifacts / 3,362,876 bytes verified with no frozen mismatch.
- Those checks establish schema, inventory, archive, and binding integrity. They do not execute an untested semantic safety property. EV-RUNTIME-F01-ARMS's report of 801 predicates across 27 arms may remain an accurate record of those arms, but it contains no installed-`multi_select` selected-only collision and cannot discharge this P1. The closure's assertions about test results and the mechanics above do not make its zero-residual verdict true.
- Any tracked code or contract/document correction changes the frozen proof input. The old `758f0a2b…` source binding and receipts cannot be presented as final evidence for the repaired tree. Re-freeze, re-emit/audit as required by the lane's evidence contract, regenerate closure, and send my verify-only re-review a lead-confirmed new hash. Do not edit closure statuses to hide the finding.

## 3. Verification ledger

- **Own P1 reproduction:** reran the adapter-to-real-pinned-hook probe above. Both the original and fresh rerun reproduced mint of a merge approval for PR #42 from legal benign multi-select input, with the genuine single-select control minting. No external mutation occurred.
- **Focused worktree tests:** `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<worktree>/python/src python3 -m pytest -q -p no:cacheprovider python/tests/test_claim_matrix.py python/tests/test_docs_claims.py python/tests/test_gate_matrix.py` → **91 passed**, 0 failed, one third-party deprecation warning, 1.42 s. `node --test test/apply_patch_oracle.test.js test/tool_normalization.test.js` from `adapters/dsh` → **43 passed**, 0 failed/skipped/todo, about 2.07 s.
- **Why green tests do not rebut the finding:** `adapters/dsh/test/tool_normalization.test.js:511-558` exercises custom/mixed collision, prototype keys and blank custom; real-pinned-hook controls at `:599-640` use single-select approval with `selected: ['Yes, merge']`. They do not send a native `multi_select: true` question with two benign selections whose comma join is another offered label. Passing tests are compatible with the reproduced P1.
- **Environmental caution:** the installed editable Python package points at the main checkout, not this worktree; the focused Python run therefore used the explicit worktree `PYTHONPATH` above. A bare import from the wrong tree is not evidence about frozen HEAD.
- **Read-only discipline:** reviewed tracked docs, adapter projection, installed producer schema, pinned consumer, targeted tests, and the closure/evidence snapshot. No tracked, evidence, closure, sidecar, application or test file was edited by me. My only worktree write is this excluded review report. The own probe lives under `/private/tmp` and writes only isolated temporary token directories that Python removes on exit.

## 4. Required remediation and re-review gates

1. **Preserve selection mode across the adapter boundary.** Map the installed raw snake_case `multi_select` into the pinned hook-facing question vocabulary (or otherwise ensure the pinned structural never-mint guard recognizes every multi-select question) without changing model-facing inputs/results. Malformed or unknown mode values should fail closed rather than silently become single-select. Do not alter the pinned oracle to bless the incompatible wire shape.
2. **Make the hook-facing answer encoding injective or fail closed.** A selected-only string is safe only when the supported host contract unambiguously supplies one genuine offered label. Any multi-select/multi-cardinality answer must never produce a value that the pinned guard can treat as an approval; a joined tuple must not become an offered option's label. Keep the existing custom/mixed protection and explicitly refuse ambiguous bundles without letting another question in the same bundle mint.
3. **I independently observed the multi-select tuple case above; do not treat that one recipe as the whole interface repair.** The concurrent security lane's report records additional P1 hazards at the same boundary (`SEC-R07-01` duplicate offered labels/first-match attribution and `SEC-R07-02` snake_case-vs-camelCase mode bypass, plus fail-closed `SEC-R07-03` Recommended suffix behavior). I did not independently reproduce those extra variants, so they are not counted in my verdict; they should be resolved and regression-tested with the same contract design, not patched around narrowly.
4. **Add real-boundary regressions.** Through the actual adapter projection and unmodified pinned hook, assert no token file and no approval advisory for installed `multi_select: true` benign tuples colliding with a command-bearing label, including mixed question bundles. Include an ordinary single-select genuine approval positive control so a blanket ban on minting cannot pass as a fix. Re-run the existing custom/mixed controls and targeted/full suites appropriate to the change.
5. **Correct truth and re-establish evidence on the new frozen source.** Update the code first, then every normative statement listed in §2 (platform guide, generated gate matrix, claim matrix/honest limits, README qualification, plan S-02 and current scope), and regenerate the audit/closure so no artifact still asserts the invalidated guarantee or zero residual without the fixed behavior and fresh bindings.

## 5. Attestation and limits

My verdict is **NOT READY / do not sign**, grounded in a blocking P1 independently reproduced at frozen HEAD `758f0a2b…`. I did not attempt an exhaustive audit of every source file or every predicate; no separate runtime-witness suite was generated by me; no other independent architecture blocker is asserted beyond the surfaces above. The original runtime reviewer's report `final-peer-review-r07-runtime.md` independently records F-R7-RT-01 on the same code, and I read it for corroboration only after my own reproduction. The independent-signoff fields remain unaltered. This report finishes the current-HEAD review and stands ready for the lead's verify-only re-review of a new, confirmed frozen hash after remediation.
