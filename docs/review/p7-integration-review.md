# P7 integration review — evidence integrity

Scope: `p7-evidence-integrity` (base `origin/main` `922e89e`, final head `018d87b`),
merged as PR #37 → `1f60bbf`, tagged `v0.9.0` on the merge commit. This record
covers the review line only; the delivered measurements are pinned in
`docs/review/p7-evidence-ledger.md` §3.

## Method

Thirteen review rounds. Each round paired a warm architect verify-only lane
(read-only, checklist-based, mandated false-flag/declined-items disclosure)
with a fresh cold diff-only reviewer that received no plan, contract, or session
narrative — the diff and the tree were its only artifacts. Every blocking
finding was closed in a follow-up commit with a witness test or a mutation
probe; the warm lane then re-verified the delta against the committed tree.
Mutation probes were run on copies, never the worktree.

## Result

The final cold round found **no blocking finding**. Its residual items were
verification-claim gaps, and were closed rather than registered: the
2,000-character stderr bound is now pinned by a literal body-length assertion
independent of `STDERR_TAIL_CHARS`, and the U-row binder now rejects added rows
outside U1–U7 (`unexpected_row:<id>`). A warm verify of that final two-line
delta reported all items RESOLVED with no new issues.

## Blocking classes closed

- **Class-C ledger binding.** Each U1–U7 row is bound to its exact status,
  its own artifact tokens and dates, and an allowed path set; phantom paths,
  unexpected paths, missing dates and added U-rows fail the binder. The
  delivered tuple is self-measured (collected count) and byte-identical in
  the ledger and CHANGELOG.
- **Witness identity.** A committed sidecar (`docs/conformance/witness-bindings.json`)
  binds every matrix witness entry; deleting a bound entry fails the evaluator
  with `claim_matrix_bound_witness_missing` and doctor exits 1, while the
  runtime evaluator deliberately stays one-directional. The committed pair is
  complete: additions, removals, rewording and duplicates require the sidecar
  edit in the same change.
- **Hook diagnostics.** A failing or timed-out hook's stderr tail is sanitized
  (ESC/C0/C1 stripped, newline/tab preserved), labelled `[untrusted hook stderr]`,
  and bounded after sanitizing; the same treatment covers stderr-derived
  refusal reasons (exit-2 fallbacks, payload-less deny/ask/defer) at the single
  reason fold. `DecodedHook.problem` stays the bare outcome sentence so the
  gate-skip classifier cannot be poisoned. Payload-supplied reasons are the
  hook's own message and pass through by design (G-66).
- **Journal lifecycle monitor.** Test-side four-rule checker modelling the
  vendor's real completion shapes: trailing-set completion, source-aware starts,
  branch-C wrap-up, the terminal-gap bookkeeping allowance, and any-close
  terminality for work classification; the opt-in live leg reports anchored
  journals only, keys by base-relative path, and names excluded unanchored
  journals.
- **Docs consistency.** Baseline and tuple re-pins across every page, a
  stale-claim scan for delivered/prepared/in-preparation roadmap rows, snapshot
  labelling for every live-store count, and a measurement-environment note.

## Residuals (registered, not blockers)

G-60 (witness binding is not rung/class), G-61 (no production journal consumer),
G-63 (stricter OSC/DCS parser and Cf/bidi stripping), G-64 (the self-measured
tuple pins the collected count, not passed/skipped), G-65 (post-bare bookkeeping
and `compaction_attributed` volume), G-66 (payload-channel sanitizer boundary).
G-62 is closed by the sanitizer witness. Non-blocking test-binder polish noted by
review (substring stale-token scan, date-control ordering, a duplicate constant)
is recorded here and left to a future test-hygiene pass.

## Verification at the merged head

Python: 866 collected / 865 passed / 1 skipped by default; opt-in live journal
leg `PACT_JOURNAL_LIVE_STORE=1` → 866 passed. Node: 247/247. Conformance: 48
checks / 24 frames / 34-34 exercised / 0 failures. Doctor `--require-tier T0`:
exit 0, 8 warnings. Vendor pin: `664a0e3` unchanged, no vendor edit.
Measurement environment: Python 3.14.6 from pyenv; `node` on `PATH` (the
bundled v24.21.0 works for `node --test adapters/dsh/test/*.test.js` with
`env -u CLAUDE_CONFIG_DIR`; the directory form requires v26).

Live-store observations are snapshots at time of writing; the store grows.
