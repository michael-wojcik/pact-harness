# Round-23 warm peer security review (verify-only)

- Reviewer lane: `r21-security-reviewer` / `pact-security-engineer` (warm verify-only security reviewer).
- Date: 2026-12-18 (America/New_York).
- Worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`.
- Branch: `fix/dsh-parity-remediation-2026-12-16`.
- Frozen tracked target inspected: `bbaee910c18d324385cd836d1ce56df091cbac52` (`git rev-parse HEAD`), parent `b813470bff8c8064d83efb4ec5cd2b125d69a15c`. The measured source fingerprint was `sha256:a249f99ec09af196dae1667267c9a7b03dfe37a45a4af05ee8ac9c640b1746a2`, 345 files. `git status --short --untracked-files=no` was empty before and after the probes. Round-22 `b813470b` and its proof are historical and superseded by this freeze.

## Verdict

- **READY for the assigned Round-23 security verify-only scope.**
- **Prior finding SEC-R21-01 remains RESOLVED.** The R22 ancestor-ownership hardening is still present at the frozen R23 source; independent foreign-UID-injection and positive-creation probes passed on JavaScript and on CPython 3.12.7, 3.13.14, and 3.14.6.
- **R23 S1 JavaScript matcher change: no confirmed security or correctness defect in the declared type-1 literal domain.** P0: 0; P1: 0; P2: 0; P3: 0. Generated classes agreed with the pinned Python oracle on all 12,232,704 tested scalar/letter pairs, and end-to-end pin classification agreed on all 1,057 probe documents.
- This is a targeted verify-only review of the R23 change, its documented security boundary, and prior SEC-R21-01. It is not a fresh full review, a full-suite result, or an independent audit of the official R23 evidence archive. This report is excluded review output, not official evidence or merge authorization.

## R23 change surface

`git diff b813470b..bbaee910` reports 11 tracked files, +828/-339. The only production-source change is `adapters/dsh/lib/project-memory-guard.js` (+28/-1), SHA-256 `4a4724324269703d25af6cd45ca1d398b9933cd4577a562a99390edfa4829529`. The other tracked changes are the guard test, five documentation/truth files, and four Python truth-test files. There is no R23 resolver production change and no change to `adapters/dsh/lib/state_paths.js`, `adapters/dsh/lib/worker.js`, `python/src/pact_harness/runtime/worker_identity.py`, or `warm.py`. The R23 documentation correction about resolver-test descriptions is a truth/evidence change, not a security-boundary change.

## R23 type-1 HTML matcher: construction, safety, and measured parity

### Source inspection

- `adapters/dsh/lib/project-memory-guard.js:1405-1438` replaces ECMAScript `/iu` behavior only for the four type-1 literal tokens `script`, `pre`, `style`, and `textarea`. `PYTHON_IGNORECASE_LITERAL_CLASSES` is frozen and contains only the three Python-specific folds: `i/iI\u0130\u0131`, `k/kK\u212a`, and `s/sS\u017f`. The helper expands lower-ASCII letters to explicit character classes and regex-escapes non-letters.
- `adapters/dsh/lib/project-memory-guard.js:1427-1432` calls that helper only on the fixed four-literal array, joins the results by alternation, and compiles two anchored, flagless `RegExp` objects at module initialization. `k` is present in the helper but unused by those four tokens, as documented. Types 2-5 at lines 1434-1437 remain fixed unchanged regex literals. No document text, file content, environment value, or user input is interpolated into a regex source.
- `adapters/dsh/lib/project-memory-guard.js:1467-1484` uses the fixed type-1 patterns for edge detection and fence suppression. `markdownTokenAtEdge` copies only an existing pattern's `.source` and adds the global scan flag; candidate document lines are passed to `exec`, never treated as pattern source. `bestEffortPinState` consumes the resulting classifier state. The changed patterns are short anchored literal/class patterns, not dynamically supplied or nested-quantifier expressions.
- Therefore the inspected R23 change introduces no new dynamic regex injection or attacker-controlled pattern construction. The parity obligation is limited to pinned Python `re.I` literal behavior for these type-1 tokens; it is not a claim about all Python regexes or all Markdown/Unicode handling.

### Independent matcher probe

The probe read and evaluated the actual guard definitions without editing the worktree, confirmed both type-1 regexes have flags `[]`, exercised the generated classes, and directly compared exported `bestEffortPinState` with the real pinned Python `shared.claude_md_markers._pin_state` under CPython 3.14.6. All assertions passed; the process exited 0.

- **Literal classes, exhaustive scalar domain for the letters used:** the 11 distinct letters across the four tokens are `a c e i l p r s t x y`. For each generated class, every Unicode scalar value (1,112,064 values per letter; 12,232,704 comparisons total) was matched against Python `re.fullmatch(letter, scalar, re.I)`. There were zero disagreements. Observed Python fold sets were `i: I i U+0130 U+0131`, `s: S s U+017F`, and ordinary ASCII upper/lower pairs for the other nine letters.
- **Whole-token and negative controls:** 400 complete-token variants (48 positive forms and 348 negative/confusable forms) agreed with the pinned oracle. Material included U+0130, U+0131, U+017F, and U+212A, visually similar Greek/Cyrillic/ligature/fullwidth/mathematical/Roman characters, malformed tokens, and placement variants. No false acceptance was observed among those negative controls.
- **Start/end patterns:** 25,326 regex-text comparisons against pinned `_HTML_BLOCKS` yielded 330 start matches and 180 end matches, with 0 start mismatches and 0 end mismatches. This includes every positive fold at opening and closing positions, leading-whitespace variants, malformed tokens, inline closers, and seeded mixed-Unicode lines.
- **End-to-end pin classification:** 1,057 generated documents were classified by the actual JavaScript export and the real pinned Python function. JavaScript mismatches: 0. There were 796 fixed structural expectations, all matching the oracle. The joint verdict distribution was 97 `found` count 2, 348 `found` count 1, 609 `not_found`, and 3 `no_markers`. The corpus included the named Unicode positives/negatives, combinations of supported confusables, heading/code/comment context, and deterministic seeded mixed-content cases.

This result supports the bounded statement that the measured type-1 literal behavior now agrees with the pinned Python oracle. It does not establish universal Unicode or regex parity outside those tokens and that measured domain.

## Prior SEC-R21-01: ownership hardening remains resolved

R23 did not edit the ownership code. I re-read the landed JavaScript and Python guards, then re-probed them directly against the frozen R23 HEAD rather than importing R22 conclusions.

- `adapters/dsh/lib/state_paths.js:156-158` permits only UID 0 or current UID through `sameUidOrRoot`; missing-root resolution checks that allowance at lines 217 and 233, while an existing final root is current-UID-only at lines 242-254. `ensurePrivateDir` refuses a non-owning/non-root canonical ancestor before create or repair at lines 358-395; strict final directories are checked without chmod. `adapters/dsh/lib/worker.js:103-137` still resolves the adapter root, requires canonical `pact-harness` via strict existing validation, and confirms raw-parent realpath agreement on the adapter-owned path.
- `python/src/pact_harness/runtime/worker_identity.py:461-505` still refuses the filesystem anchor, requires the nearest existing physical ancestor of a missing root to be owned by effective UID or root, and requires an existing root to be owned by effective UID. `ensure_private_dir` at lines 217-254 still refuses foreign non-root intermediates and validates final ownership/mode without repairing an existing broad directory. `ensure_adapter_socket_parent` at lines 508-551 still combines those typed checks.

### Foreign-ownership injection: method and limit

This single-user host (UID 501) cannot create a real directory owned by another non-root UID or launch the native helpers under a second kernel credential. As in the landed ownership tests, foreign ownership was presented through a scoped, restored stat seam: JavaScript wrapped `fs.lstatSync` with `syncBuiltinESMExports` and returned `st_uid = 1501` only for named fixture paths; Python replaced `worker_identity.os.lstat` with a view that changes only `st_uid` to 1501 on the named fixture targets. Real filesystem calls, actual inode/mode/ctime observations, and real UID 501 operations remained. Seams were restored in `finally`. Root-owned prefixes/aliases used the host's actual UID-0 `/tmp -> /private/tmp`. These probes test refusal logic before mutation; they are not a real cross-UID kernel run.

### JavaScript ownership probes (11 scenarios, exit 0)

Every refusal below was a typed `StatePathError` with `code === 'STATE_PATH_UNSAFE'`.

| ID | Scenario | Measured result |
|---|---|---|
| O1 | Missing state root beneath a nearest existing ancestor presented as UID 1501, through adapter-owned `preparePrivateSocketPath` | Refused: `state root ancestor is not owned by this user or root: <base>`. Ancestor inode/mode/ctime unchanged; missing root absent. |
| O2 | Existing own `0700` root with missing `pact-harness`, beneath a canonical ancestor presented as foreign | Refused: `existing state path ancestor is not owned by this user or root: <base>`. Base/root unchanged; private parent absent. |
| O3 | `ensurePrivateDir` with `strictExisting:false` on an existing own `0755` root under a foreign-presented ancestor | Refused with the existing-ancestor error. Root stayed `0755` with unchanged inode/ctime; private parent absent. Legacy repair did not bypass the ancestor guard. |
| O4 | Existing final root presented as foreign UID 1501 | Refused: `state root is not owned by this user: <root>`. Root unchanged; private parent absent. |
| O5 | Actual root-owned `/private/tmp` as an existing final root | Refused with the same ownership error citing `/private/tmp`; real UID 0 differs from 501. `/private/tmp/pact-harness` was absent before and after. |
| O6 | Positive case: missing unique root beneath actual root-owned `/tmp` symlink alias | Accepted; returned the raw `/tmp/<unique>/pact-harness/dsh-<pid>-1.sock` spelling unchanged. Physical root and `pact-harness` were created `0700` owned UID 501; parent empty; root-owned alias intact. Fixture removed. |
| O7 | Positive case: own operator symlink alias to an own private physical root | Accepted; returned raw alias spelling unchanged. Alias remained a symlink; physical parent `0700` UID 501 and empty. Raw socket was 87 bytes; the canonical physical leaf would be 105 bytes, over the 103-byte raw AF_UNIX budget, so raw-spelling behavior is material. Fixture removed. |
| O8 | Own alias to an own target with a missing suffix; target ownership presented foreign | Refused: `state root ancestor is not owned by this user or root: <physical target>`. Alias/target unchanged; missing suffix absent. |
| O9 | Own alias pointing to actual existing root-owned `/private/tmp` | Refused: `state root is not owned by this user: /private/tmp`. Alias preserved; derived platform parent absent. |
| O10 | Existing broad `s/pact-harness` mode `0777` with stale identity record mode `0644` | Refused: `existing directory is not private (mode 0777, expected 0700); refusing to chmod it; choose or create a private directory with mode 0700`. Parent stayed `0777`, old record stayed `0644`, both retained inode/ctime/content; only old record present. |
| O11 | Wrong leaf `worker.sock`; both mode flags; missing `stateRoot` | Wrong leaf: typed `STATE_PATH_UNSAFE`, `refusing a socket outside the derived adapter-owned pact-harness path`; no directory created. Both flags: `TypeError` `configured and adapter-owned socket modes are mutually exclusive`. Missing root: `TypeError` `adapter-owned socket parent requires a stateRoot`. |

### Python ownership probes (10 scenarios on each of three interpreters, exit 0)

Each interpreter exited 0 with identical classifications and assertions. Every refusal was a typed `PrivateDirError`.

| ID | Scenario | Measured result (3.12.7, 3.13.14, 3.14.6) |
|---|---|---|
| P1 | Missing root under nearest ancestor presented as foreign UID 1501 | Refused: `state-root ancestor is not owned by the current user or root`. Ancestor unchanged; root absent. |
| P2 | Existing own `0700` root with missing child under foreign-presented canonical ancestor | Refused: `directory is owned by another user`. Base/root unchanged; private parent absent. |
| P3 | Existing broad `pact-harness` `0777` plus stale record `0644` under own `0700` state root | Typed `existing directory is not private (mode 0777, expected 0700); refusing to chmod it; choose or create a private directory with mode 0700`. Parent mode/inode/ctime unchanged; old record mode/inode/ctime/content unchanged; only old record present. |
| P4 | Actual root-owned `/private/tmp` as existing final root | Refused: `existing adapter state root is not owned by the current user`. Real final-root UID 0; root inode/mode/owner unchanged; forbidden platform parent absent before/after. |
| P5 | Positive raw `/tmp/pact-r23-pysec-<pid>-<hex>/pact-harness/dsh-<pid>-5.sock` through actual root-owned `/tmp` alias | Accepted; returned canonical `/private/tmp/<unique>/pact-harness`. Physical root and parent created `0700` UID 501; root-owned alias preserved as a symlink; fixture removed. |
| P6 | Own alias pointing to actual root-owned `/private/tmp` | Refused with the existing-root ownership error. User alias preserved; target inode/mode/owner unchanged; forbidden parent absent. |
| P7 | Existing final root presented as foreign UID 1501 | Refused: `existing adapter state root is not owned by the current user`. Root unchanged; private parent absent. |
| P8 | Own operator symlink alias to own private physical root | Accepted; returned canonical physical `physical/pact-harness`; alias intact; parent `0700` UID 501. |
| P9 | Own alias to physical target presented foreign, with missing suffix | Refused: `state-root ancestor is not owned by the current user or root`. Alias target unchanged; suffix absent. |
| P10 | Wrong arbitrary socket shape beneath never-created root | Typed `refusing a socket outside the derived adapter-owned pact-harness path`; no directory created. |

The probes confirm both directions of the declared boundary: a missing own directory may be created beneath an actual root-owned platform prefix, but an existing root-owned final root or a foreign non-root ancestor is refused before mutation, including through aliases and the non-strict repair entry point. No bypass was found in the inspected paths.

## Focused landed tests rerun on R23 HEAD

All runs were from the frozen worktree with scratch `TMPDIR` inside the private review lane and `PYTHONDONTWRITEBYTECODE=1`; none wrote tracked files. Raw logs were capture-time scratch and were removed with the lane before handoff; the measured results are recorded here.

- Node `v26.13.1`, guard tests: targeted `--test-name-pattern` for `pin_state_differential_matches_real_pinned_python_oracle`, `pin_state_unicode_type1_token_matrix_matches_pinned_oracle_and_known_verdicts`, and `pin_state_deterministic_unicode_mixed_line_corpus_matches_real_pinned_oracle` in `adapters/dsh/test/project_memory_guard.test.js` — **exit 0, 3 passed, 0 failed/skipped/cancelled**. These exercise the real pinned Python oracle in addition to the independent probe above.
- Node `v26.13.1`, ownership tests: `node --test --test-name-pattern r22_ adapters/dsh/test/state_paths.test.js` — **exit 0, 2 passed, 0 failed/skipped/cancelled** (`r22_foreign_existing_ancestors_are_refused_before_creating_state_or_private_dirs`, `r22_current_uid_creation_beneath_root_owned_platform_prefix_stays_supported`).
- Node `v26.13.1`, worker boundary tests: `/Users/mj/n/bin/node --test adapters/dsh/test/worker_private_state.test.js` — **exit 0, 11 passed, 0 failed/skipped/cancelled**. This includes strict configured-path mode/refusal tests, adapter-owned short raw alias with real worker start, foreign-owner/symlink/non-directory refusal without mutation, and direct CLI opt-in/shape refusal. Together with O1-O11, this covers both helper behavior and the real worker launch path without relying on R22's historical run.
- CPython `3.12.7`, `3.13.14`, and `3.14.6`: direct independent ownership probes exited 0 with identical 10-scenario results; CPython `3.14.6` also ran the independent matcher-oracle probe (exit 0). Landed Python pytest was not rerun in this lane; the R23 diff changes only Python truth tests, not the Python ownership implementation.

## Documentation and overclaim check

- The R23 source-change description at `docs/platforms/dsh.md:357,635,1441`, `README.md:188,562`, and `docs/plans/dsh-behavioral-parity-remediation.md:1190` matches the diff: documentation truth correction plus the bounded JS type-1 matcher fix; no resolver production change, installed-host patch, gate promotion, or receipts-production change. The retained test description at plan line 1200 describes the landed test corpus rather than a universal parity claim.
- The explicit limitation is present at `docs/platforms/dsh.md:361,635,1445`, `README.md:566`, and plan lines 1196: the fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond the measured type-1 HTML token literals. These docs also disclose that the generic helper includes `k` although the four tokens do not use it. The independent exhaustive run over the 11 letters actually used, whole-token negative controls, and 1,057 end-to-end cases is consistent with that narrow wording; it does not support any broader headline.
- The ownership text remains accurate and conservative. `docs/platforms/dsh.md:635,1385` and `README.md:508` describe current-UID-or-root existing non-final ancestors, current-UID existing final adapter-owned roots, refusal of foreign ancestors before creation/repair, creation of missing own `0700` directories, and support for root-owned platform prefixes; the probes measured those distinctions. `docs/platforms/dsh.md:293,318,355,1405,1429` and `README.md:491,496,526,550` expressly limit checks to point-in-time pathname checks with no openat2, pinned-handle, privilege-separation, or TOCTOU-free guarantee. The plan's limitations at lines 440, 731, 755, 1106 likewise retain the same-UID rename residual. No reviewed security guarantee overstates the measured behavior.
- This documentation check targets the R23 parity wording and security-boundary claims. It is not an independent validation of every historical ledger entry or candidate test count in the truth documents; official evidence accounting belongs to the designated evidence/audit lanes.

## Residual risks, limits, and conclusion

- No confirmed P0-P3 defect was found in the assigned R23 scope, and no valid blocking finding is raised. SEC-R21-01 is resolved on the tested JavaScript and Python branches, including the non-strict repair route and actual root-owned platform prefix.
- The same-UID point-in-time pathname TOCTOU boundary is explicitly disclosed and unchanged, not a new defect or a claimed atomic sandbox. Foreign ownership could only be simulated through restored stat seams on this single-user host; actual cross-UID credentials, concurrent hostile rename races, and real socket binding under the helper-only O/P probes were not exercised. The landed worker test exercised real short-raw-alias worker startup and cleanup.
- Not performed in this lane: full Node or Python suites, a fresh exhaustive review of resolver/lifecycle behavior, or independent re-hashing/auditing of official R23 evidence receipts. The READY verdict is limited to the security verification described above and does not authorize merge.
