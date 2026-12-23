# Round-23 independent runtime peer review

- Reviewer: `r21-runtime-reviewer`, warm verify-only runtime lane.
- Date: 2026-12-18 (America/New_York).
- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- Branch: `fix/dsh-parity-remediation-2026-12-16`.
- Tracked HEAD reviewed and freshly checked with `git rev-parse HEAD`: `bbaee910c18d324385cd836d1ce56df091cbac52`; parent `b813470bff8c8064d83efb4ec5cd2b125d69a15c`.
- Frozen canonical source fingerprint supplied by the lead's assignment: `a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2` / 345 files. The runtime lane verified the tracked HEAD above and tested that working tree; it did not regenerate the canonical fingerprint artifact.

## Verdict

**READY for the scoped Round-23 runtime review; no confirmed runtime or containment findings (P0, P1, P2, P3, or nonblocking).** The R23 JavaScript pin-state classifier change matches the real pinned Python oracle across the measured bounded domain below. The earlier `R21-RT-01` concern remains resolved at this HEAD: both worker implementations refuse root-owned existing final state roots and foreign ancestors before mutation, while accepting legitimate owned and missing owned roots.

This is a verify-only review of the R23 delta and the relevant prior ownership behavior, not recertification of the whole release, all 75 receipts, all gates, or every documentation claim.

## Scope and frozen-tree checks

`git diff --numstat b813470..bbaee910` covers 11 tracked files, +828/-339. The only product-code change is `adapters/dsh/lib/project-memory-guard.js` (+28/-1) and its only tests are added in `adapters/dsh/test/project_memory_guard.test.js` (+156). The other changed tracked files are docs and Python truth tests: `README.md`, `docs/plans/dsh-behavioral-parity-remediation.md`, `docs/platforms/dsh.md`, `docs/conformance/claim-matrix.json`, `docs/conformance/gate-matrix.json`, and four `python/tests/` files. No resolver, worker, state-path, receipts-production, installed-host, gate implementation, or evidence-tooling file changed.

Fresh `git status --short` at the start and end showed only the expected untracked excluded artifacts: `docs/review/dsh-behavioral-parity-remediation-closure.json`, `docs/review/dsh-behavioral-parity-remediation-closure.md`, and `docs/review/dsh-parity-remediation-2026-12-17/`. This lane wrote only its excluded report below and private scratch under `/private/tmp/pact-review-db331ca4/r23/runtime`; no tracked, evidence, sidecar, closure, or installed-host file was modified. No commit, push, or PR was made.

## Findings

None confirmed in this lane. In particular there is no new P0-P3 or nonblocking runtime defect in the R23 classifier patch, and `R21-RT-01` is **resolved / verified closed for this HEAD**.

## Evidence 1: bounded type-1 HTML Unicode parity

### Source contract inspected

- `adapters/dsh/lib/project-memory-guard.js:1405-1438` replaces the `/iu` type-1 start/end expressions with flag-free regexes built from explicit literal classes: `i/I` also accept U+0130 and U+0131; `s/S` also accept U+017F; the internal helper also maps `k/K` with U+212A, though none of the four actual tokens uses `k`. The surrounding `bestEffortPinState` path is unchanged.
- The real pinned oracle is `vendor/pact-plugin/pact-plugin/hooks/shared/claude_md_markers.py`: type-1 `_HTML_BLOCKS[0]` at lines 156-176 uses `re.I` for `script|pre|style|textarea`; `_token_at_edge` at 493-498 strips spaces/tabs and recognizes an end token only at either edge; `_starts_structure` at 501-509; `_classify` at 512-569 handles fences, comments, covered/uncovered HTML, and unclosed structures. The JavaScript classifier at `adapters/dsh/lib/project-memory-guard.js:1468-1559` remains behaviorally aligned for these cases. The oracle called was pinned `shared.claude_md_drift._pin_state`, returning `(found|not_found|no_markers, count-or-null)`.
- No universal Python/JavaScript regex or Unicode claim is made here beyond these measured token literals.

### Exhaustive accepted-literal scan against the pinned Python regex

Reviewer scratch script `oracle_type1_domain.py` imported the real pinned `shared.claude_md_markers`, asserted the actual compiled type-1 start/end pattern sources, and tried every non-surrogate Unicode scalar at every ASCII letter position of all four tokens (22 positions total), in both opening and closing directions, using the compiled `re.I` start/end expressions. Exit 0, Python 3.14.6, 44.16 s.

The complete accepted sets were:

- positions corresponding to `s`: `{s, S, U+017F LONG S}` (3 accepted characters);
- positions corresponding to `i`: `{i, I, U+0130 LATIN CAPITAL LETTER I WITH DOT ABOVE, U+0131 LATIN SMALL LETTER DOTLESS I}` (4 accepted characters);
- every other token letter: only its lowercase and uppercase ASCII forms (2 accepted characters);
- no other scalar was accepted at any tested position. `k` does not occur in these four literals.

This gives 48 accepted substitutions per direction, 96 substitution cases, and 60 distinct positive token variants after duplicate canonical forms are deduplicated. The implementation's classes match those measured sets, including the surprising Python folds that ECMAScript `/iu` did not provide.

### Independent end-to-end differential with the real pinned oracle

Reviewer scratch harness `independent_oracle_diff.mjs` imported the frozen JavaScript `bestEffortPinState` and generated complete Markdown documents, not just token regex matches. It invoked the real pinned Python `_pin_state` in subprocesses with bytecode disabled. Final runs with `ORACLE_PYTHON=python3` (3.14.6) and `ORACLE_PYTHON=python3.12` (3.12.7) both exited 0 with identical results:

| Case family | Cases | JS vs pinned oracle mismatches |
| --- | ---: | ---: |
| Accepted exotic/opening substitutions | 48 | 0 |
| Accepted exotic/closing substitutions | 48 | 0 |
| Rejected related-case/confusable/ASCII/astral substitutions at opening positions | 1,888 | 0 |
| Rejected related-case/confusable/ASCII/astral substitutions at closing positions | 1,888 | 0 |
| Opening delimiter and indentation context | 1,216 | 0 |
| Embedded/closing token edge context | 665 | 0 |
| Closing near-miss context | 114 | 0 |
| Structured state variants (markers, prose, fences, comments, unclosed cases) | 16 | 0 |
| Independent seeded mixed Unicode corpus | 400 | 0 |
| **Total** | **6,283** | **0** |

Verdict totals from the real oracle were stable across both Python versions: `found:2` 845, `found:1` 2,720, `not_found:null` 2,693, `no_markers:null` 25. All 5,799 independently precomputed semantic expectations matched; the remaining seeded comparison cases were checked JS-against-oracle only. Positive documents with exotic accepted opening/closing tokens returned `found` count 2 through the actual pinned classifier; rejected controls remained at their independently derived expected states.

During harness development, reviewer-authored expectation rules were corrected against the actual pinned `_classify` behavior: a rejected `?` substituted at position 0 creates a type-3 processing-instruction opener; a closing regex can match embedded in a row but hides rows only when it is a token at an edge; and an unclosed HTML block that covered no fence/structure does not itself hide a heading. Those were reviewer expectation errors, not JavaScript/oracle mismatches. The final runs above are the corrected complete runs.

### Committed R23 regression cases actually run

From `adapters/dsh`, with `TMPDIR=/private/tmp/pact-review-db331ca4/r23/runtime/tmp` and `PYTHONDONTWRITEBYTECODE=1`:

```text
node --test --test-name-pattern='pin_state_differential_matches_real_pinned_python_oracle|pin_state_unicode_type1_token_matrix_matches_pinned_oracle_and_known_verdicts|pin_state_deterministic_unicode_mixed_line_corpus_matches_real_pinned_oracle' test/project_memory_guard.test.js
```

Exit 0, Node v26.13.1: 3 tests passed, 0 failed/cancelled/skipped/todo; total duration 1,057.88 ms (individual durations about 347 ms, 338 ms, 295 ms). These committed tests include the extended named cases, the 228-document token matrix (60 positive variants plus 168 negative fold controls), and the 182-document seeded/structured corpus against the real pinned oracle. Only those three selected tests were run; the whole file was not rerun in this lane.

## Evidence 2: R21-RT-01 ownership parity recheck at R23 HEAD

The relevant files are unchanged by the R23 diff. I re-read and freshly exercised them rather than relying on the Round-22 reports.

- Python `python/src/pact_harness/runtime/worker_identity.py:461-505` refuses the filesystem root, requires an existing canonical root to be a real directory owned by the current effective uid, and for a missing root requires the nearest existing physical ancestor to be owned by that uid or root. The full `ensure_adapter_socket_parent` path at 508-551 still runs strict private-directory validation on the canonical physical chain and checks the raw spelling resolves to it.
- JavaScript `adapters/dsh/lib/state_paths.js:149-158,176-...` accepts current-uid or root ownership for existing ancestors but only the current uid for the final existing root; strict validation at 358-442 refuses non-private existing final directories rather than repairing/chmodding them. `adapters/dsh/lib/worker.js:103-137,139-159,409-419` shows the actual `HarnessWorker` derived-socket mode calls this validation, passes canonical root to strict leaf creation, and retains the raw caller spelling for the socket path; Python receives the explicit `--adapter-state-root` opt-in.

### Fresh Python regressions

With `PYTHONDONTWRITEBYTECODE=1`, `PYTHONPATH=<WT>/python/src`, and `TMPDIR=/private/tmp/pact-review-db331ca4/r23/runtime/tmp`:

```text
python3 -m pytest -q -p no:cacheprovider python/tests/test_worker_private_state.py -k 'r22 and not missing_root_under_root_owned_platform'
python3.12 -m pytest -q -p no:cacheprovider python/tests/test_worker_private_state.py -k 'r22 and not missing_root_under_root_owned_platform'
```

Both exited 0. Python 3.14.6: **10 passed, 13 deselected** in 0.12 s, one third-party deprecation warning. Python 3.12.7: **10 passed, 13 deselected** in 0.32 s. The excluded committed case directly creates a test directory beneath the platform `/private/tmp`; it was not run because that would write outside the authorized lane. The selected cases cover existing-root ownership refusal, missing ancestry validation, owned and mismatched roots, socket-parent acceptance/refusal, identity-record revalidation before prune/temp, and warm serve revalidation before import/unlink/bind. The Python runner also emits an unrelated pytest-asyncio configuration deprecation warning on 3.14; it is not a test failure.

### Independent Python ownership probe

Reviewer scratch `ownership_probe.py` ran at the frozen HEAD under Python 3.14.6 with real euid 501. Exit 0:

- Platform facts: `/tmp` is a uid-0 symlink to `/private/tmp`; `/private/tmp` is uid-0 mode 01777; `/private` and `/` are uid-0 directories. `_canonical_adapter_root` refused `/tmp` and `/private/tmp` with `existing adapter state root is not owned by the current user` at `/private/tmp`; refused `/private` similarly; refused `/` with `refusing the filesystem root as an adapter state root`. A missing raw root below `/tmp` canonicalized to the same nonexistent `/private/tmp` leaf without creating it.
- In an owned private scratch: an existing owned root produced `pact-harness` uid 501 mode 0700 and empty; a wholly missing owned state root produced both root and leaf uid 501 mode 0700; an explicit owned short alias pointing to an owned physical 0700 root validated and created the physical leaf mode 0700 uid 501 while leaving the alias symlink target intact.
- Foreign-process simulation used a temporary `os.geteuid` override to real uid + 4242 while wrapping real `os.mkdir` as a counter. Existing real-owned mode-0755 root was refused as `existing adapter state root is not owned by the current user`; a missing root below real-owned scratch was refused as `state-root ancestor is not owned by the current user or root`. Real mkdir call count was 0. The existing root and its parent retained exact mode/inode/ctime, and the requested missing paths remained absent. The override was restored and the reviewer scratch removed.

### Independent Node ownership probe

Reviewer scratch `ownership_probe.mjs` imported the frozen `state_paths.js` and actual `worker.js` `preparePrivateSocketPath` under Node v26.13.1 on darwin, uid 501. Exit 0:

- `resolveStateRoot` refused `/tmp`, `/private/tmp`, `/private`, and `/` with `StatePathError` code `STATE_PATH_UNSAFE` and `state root is not owned by this user: <resolved root>`. Read-only resolution of a missing raw root below `/tmp` returned the matching nonexistent `/private/tmp/...` path and created nothing.
- Actual `preparePrivateSocketPath(socket, root, {adapterOwned:true})` with an existing owned root returned the derived raw socket spelling (89 UTF-8 bytes) and created physical `pact-harness` owned by 501 mode 0700 empty. A wholly missing owned state root created both levels 0700 owned by 501. With an owned physical root and owned short alias, it returned the raw alias socket spelling, validated/created the physical leaf 0700 uid 501, left the alias link intact, and `resolveStateRoot(alias)` resolved to the physical directory. This exercises the adapter-owned path that retains the short raw spelling rather than bypassing it via the low-level helper.
- Foreign-process simulation temporarily overrode `process.getuid` to real uid + 4242. Existing real-owned mode-0755 root was refused with `STATE_PATH_UNSAFE` (`state root is not owned by this user`); missing root below real-owned scratch was refused with `STATE_PATH_UNSAFE` (`state root ancestor is not owned by this user or root`). Existing root and parent mode/inode/ctime were unchanged and the missing path was absent. The override was restored and the reviewer scratch removed.

These fresh cross-language probes agree on the ownership boundary and show no regression of the earlier Python/JavaScript containment parity. Both are point-in-time pathname checks; neither this review nor these tests establish openat2/dirfd or concurrent same-uid TOCTOU immunity.

## Evidence 3: Round-23 documentation truth checked in this lane

- `docs/platforms/dsh.md:357-365` and its later duplicate at `1441-1449`, plus controlling plan Revision 27 section 36 at `docs/plans/dsh-behavioral-parity-remediation.md:1186-1206`, accurately withdraw the earlier universal description of resolver tests while stating that the pinned resolver always used distinct baseline/session leaves. Fresh `PYTHONPATH=<WT>/python/src TMPDIR=<lane>/tmp python3 -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py` at Python 3.14.6 exited 0: **32 passed, one third-party deprecation warning**, 4.50 s. The diff confirms no resolver production file changed.
- The R23 guard documentation matches the inspected source, accepted-literal scan, oracle differential, and committed targeted tests: explicit bounded folds only for type-1 start/end recognition of the four tokens; no broader parser or receipts-production change; no universal Unicode/regex equivalence claim.
- The documents label the reported 43-targeted/524-full Node owner counts and lead matrix rerun as dated pre-freeze candidate observations, not official Round-23 evidence or predicates. I did not adopt those counts as my own and did not run those broad suites. I also did not emit/audit receipts, regenerate the fingerprint, modify verdicts, or validate matrix-wide governance statements outside the runtime lane. Nothing inspected in this lane contradicted the controlling text.

## Limits and residual uncertainty

- No full-suite claim: this lane's fresh executed tests are exactly the three targeted R23 committed cases, ten selected R22 Python cases on each of two interpreters, the full Python resolver file once, and two independent ownership probes plus the oracle scans/harness above. Unrun suites and receipt matrices are not certified here.
- The POSIX foreign-owner positive/refusal probes simulate the process identity with euid/getuid overrides over real files owned by uid 501; they do not create another OS user's files or claim real multi-user separation. Actual refused platform roots are genuinely uid-0. Positive creation happened inside authorized uid-501 scratch beneath the real root-owned `/tmp` alias and `/private/tmp` platform prefix. The excluded hard-coded platform-prefix creation test was not rerun, and pristine committed JavaScript ownership tests were not run in this lane because their scratch path writes under `/tmp`; the actual Node worker path was exercised independently in the lane instead.
- All scratch was lane-confined, and both independent probe scripts removed their own temporary directories.
