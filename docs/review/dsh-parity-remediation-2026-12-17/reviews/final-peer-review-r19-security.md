# Round-19 Final Security Peer Review

| Field | Value |
| --- | --- |
| Reviewer | `r19-security-reviewer` (read-only adversarial security peer-review lane) |
| Date | 2026-12-18 |
| Reviewed frozen tracked HEAD | `dff930cd27a2931b0be12a5f16c04b240465f0f9` |
| Parent | `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3` |
| Branch / worktree | `fix/dsh-parity-remediation-2026-12-16` / `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` |
| Independently recomputed canonical source fingerprint | `27b5300c30ab6f4e0390480dfbd7c998125e87ae2f9d94019fd1d21deb597b72` / `345` files |
| Round-19 tracked delta | 14 files changed, +648 / -229 |
| Verdict | **PASS / CLEAN / READY** |
| New confirmed findings | **None (P0: 0, P1: 0, P2: 0, P3: 0)** |
| Non-blocking observation | **O-R19-SEC-01** (Python 3.14 `Path.resolve(strict=False)` symlink-loop behavior; not an escape, write, or confirmed defect) |

## 1. Scope and frozen identity

This is a read-only adversarial review of the two Round-19 product corrections: closed descriptor-only legacy flat Bash affirmative normalization in `adapters/dsh/lib/tools.js`, and two-stage lexical-plus-canonical pinned-baseline containment in `python/src/pact_harness/runtime/project_memory.py`. The only file written inside the worktree by this lane is this new, excluded report. No tracked file, official receipt, aggregate, sidecar, closure report or commit was modified.

`git rev-parse HEAD` returned `dff930cd27a2931b0be12a5f16c04b240465f0f9` with parent `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3`. Independently calling `tools.parity_evidence.receipts.source_tree_fingerprint(Path.cwd())` at that HEAD returned SHA-256 `27b5300c30ab6f4e0390480dfbd7c998125e87ae2f9d94019fd1d21deb597b72` with `fileCount=345`, matching the assigned frozen identity. Its scope reported `trackedAndUntrackedNonIgnoredPaths=346` and excluded the review/closure artifacts. `git diff --check 5dbdd85e..HEAD` exited 0.

The actual tracked delta is 14 files (`git diff --numstat 5dbdd85e..HEAD`):

- Runtime product (2): `adapters/dsh/lib/tools.js` (+18/-15), `python/src/pact_harness/runtime/project_memory.py` (+65/-11).
- Adapter tests (2): `adapters/dsh/test/tool_normalization.test.js` (+105/-2), `adapters/dsh/test/project_memory_guard.test.js` (+7/-2).
- Python tests (5): `python/tests/test_project_memory_resolver.py` (+154/-2), `python/tests/test_claim_matrix.py` (+13/-13), `python/tests/test_docs_claims.py` (+101/-69), `python/tests/test_docs_evidence_ledger.py` (+1/-1), `python/tests/test_gate_matrix.py` (+26/-26).
- Documentation (5): `README.md` (+37/-7), `docs/platforms/dsh.md` (+43/-21), `docs/plans/dsh-behavioral-parity-remediation.md` (+66/-48), `docs/conformance/claim-matrix.json` (+3/-3), `docs/conformance/gate-matrix.json` (+9/-9).

The review tested the frozen source at this HEAD only. Lead-owned official runtime/boundary receipts and final aggregate/docs-sidecar acceptance were not treated as inputs to this security verdict; no pending or stale excluded artifact was reported as a source defect.

## 2. Findings

### New confirmed findings

**None.** No P0, P1, P2 or P3 security defect was confirmed in the reviewed product delta.

### O-R19-SEC-01 (non-blocking observation, not a confirmed defect): Python 3.14 returns a symlink-loop baseline path inside the root instead of raising

On the installed Python 3.14.6, `Path.resolve(strict=False)` does not raise for a baseline leaf that participates in a symlink loop; it returns the loop path unchanged. A real resolver call with `claude-md-baseline.json -> b-loop -> claude-md-baseline.json` therefore returned `status: "ok"` with `baselinePath` equal to `/private/tmp/.../state/pact-sessions/project/claude-md-baseline.json`. The returned path is still strictly inside the canonical state root (the canonical strict-descendant check passed), the resolver created and changed nothing, and opening the returned path failed with `OSError` errno 62 (`ELOOP`). Self-loops, inside-only multi-step loops, and an inside/outside/back-inside loop behaved the same way; an inside leaf pointing to a missing outside target was still rejected as a canonical escape.

The helper's `except (OSError, RuntimeError, ValueError)` at `python/src/pact_harness/runtime/project_memory.py:266-270` is reached when `resolve` actually raises. Controlled monkeypatched raises on either operand (`OSError(13)`, `RuntimeError`, `ValueError`) produced typed `resolver_mismatch` with no `baselinePath`, no change to the state tree, and no write; the real loop simply does not take that exception path on this Python version.

This is not a containment escape, write primitive, or memory-safety finding, and the documentation is not materially overclaimed: `README.md:483-492` and `docs/platforms/dsh.md:284-299` require the lexical check and the `resolve(strict=False)` strict-descendant check, and explicitly limit the result to point-in-time checks with no `openat2`, TOCTOU-free, existence or creation guarantee. They do not promise that every symlink loop is rejected. The phrase `canonical resolved baselinePath` is only a minor precision nuance for a non-raising loop result, which Python returns with loop spelling intact; optional future wording could qualify it, but no security correction is required. Downstream containment remains independent: the bridge guard derives the baseline itself, rejects symlink leaves at `adapters/dsh/lib/project-memory-guard.js:896-902` (`baseline_symlink_refused`), and `readBaseline` at `:1768-1785` checks `lstat.isSymbolicLink()` and opens with `O_NOFOLLOW`; an independent call `readBaseline(loopPath)` returned `null`. No finding is raised against the frozen source.

## 3. Security analysis and positive controls

### 3.1 Closed descriptor-only legacy flat Bash affirmative normalization

`adapters/dsh/lib/tools.js:890-908` admits the flat affirmative shape only when `native === 'bash'` and the record has no own `kind` (`:899`), its own keys are contained in `{stdout, stderr, exitCode, interrupted}` (`:900`), `stdout` and `stderr` are primitive strings (`:901`), `exitCode` is a finite primitive number exactly equal to numeric zero (`:902-903`, so `-0` is admitted and `NaN`, infinities, numeric strings, booleans, bigints and nonzero values are not), and optional own `interrupted` is exactly the boolean `false` (`:906`). A missing `interrupted` is normalized to `false`; the success result is a fresh flat object (`:907`). The record is read via the descriptor-only plain-JSON path (`:539-558`, `:772-827`); anything outside the closed shape returns the untouched wrapped raw value (`:819-822`).

Independent adversarial probe `/tmp/r19-sec-js-probe.mjs` imported the frozen module directly: 25 positive shapes admitted and **104 negative shapes rejected**, exit 0. Positive cases included plain three-field and four-field successes, null-prototype own data, frozen input left untouched with fresh output and unchanged descriptors, `-0` exit code, verified installed nested foreground DTOs, and legitimate sandbox whitelists. Negative cases included `error: true/false`, `isError: true/false`, `errorMessage`, `isInterrupt`, `is_interrupt`, a `signal` key, `aborted`, `timedOut`, `stopped`, `sandbox`, `truncated`, `status`, `jobId`, `durationMs`, `cwd`, explicit `kind`, unknown/extra keys even with `undefined` or `null` values, own `constructor` and own `__proto__` (literal and JSON-parsed), `interrupted` truthy/string/number/null/undefined/`NaN`/boxed, `exitCode` missing/null/string/boolean/`NaN`/infinities/negative/one/bigint/tiny nonzero/boxed, invalid `stdout`/`stderr`, sparse arrays, primitives/exotic/class instances, inherited-only fields, non-enumerable extras, symbol keys, and ordinary, revoked or throwing proxies. Custom-prototype getters and getters on `stdout`, `error`, `isError`, `interrupted`, `exitCode`, installed DTO nested fields and `Object.prototype` were never invoked where rejected; throwing getters did not escape. Legacy flat shapes were rejected for native `pwsh`, `terminal_send`, `Bash`, `powershell`, `sh`, null, versioned native and canonical `TaskUpdate` routes. Explicit `undefined` or omitted native fields were not mistaken for present affirmative fields. Benign string content including Unicode and NUL was preserved.

Independent end-to-end probe `/tmp/r19-sec-js-e2e.mjs` drove the frozen events adapter into the real pinned `hooks/shared/merge_guard_post` with an isolated approval-token directory: **10 cases**. Minting produced one active token per case. Only the clean legacy flat affirmative retired it (`active=0`, `consumed=1`); the nine uncertain/error-shaped cases (`error` string, `error:false`, `isError` true and false, `errorMessage`, `isInterrupt:false`, `interrupted:true`, an unknown extra key, and legacy flat on native `pwsh`) each kept the token active (`active=1`, `consumed=0`). A deep-frozen installed nested DTO was normalized to the hook-facing flat result with `JSON.stringify`, descriptors and frozen state unchanged (`installedDtoFrozenUntouched: true`). This is positive evidence that strict legacy admission did not weaken approval-token retirement or disturb installed-DTO handling.

The frozen repository tests `node --test adapters/dsh/test/tool_normalization.test.js adapters/dsh/test/project_memory_guard.test.js` produced **91 tests, 91 passed, 0 failed**, exit 0, including the Round-19 closed-shape and real pinned merge-guard cases.

### 3.2 Pinned-baseline two-stage containment and raw request preservation

`python/src/pact_harness/runtime/project_memory.py:238-283` first normalizes both operands lexically with `os.path.normpath` and requires `relative_to(raw_root)` with nonempty remaining parts (`:252-265`), then resolves both operands with `strict=False` and requires the resolved baseline to be a strict descendant of the resolved root (`:266-282`), returning that resolved path only after both checks (`:283`). Matching a lexical failure to a `ValueError` is the only lexical reject path; equality under the raw root is rejected separately at `:261-265`. Canonical escape and canonical equality have distinct reject branches (`:271-282`). Any `OSError`, `RuntimeError` or `ValueError` from resolving either operand becomes `ERROR_MISMATCH` with message `cannot canonicalise pinned baseline path: {exc}` (`:269-270`). In `_resolve_with_pinned`, the raw `inputs` are retained separately from the derived `session_dir.parent / claude-md-baseline.json` (`:292-358`), and the success response returns canonical `baselinePath` while preserving raw `request` echoes and pinned `sessionDir` (`:372-388`). Resolver errors are mapped to typed error responses without success fields (`:392-409`). The helper only reads path metadata and never opens or creates the baseline.

Independent probe `/tmp/r19-sec-pm-probe.py` exercised the real resolver and helper in isolated fresh `/tmp` trees after patching four probe-expectation bugs (not product changes): final output **`ok: true`, 182 checks, 14 rejected negative paths**, exit 0.

- **Positive behavior:** normal, symlink-alias, trailing-slash and dotted aliases resolved to the same canonical baseline under the canonical root; raw `request.stateRoot`, `cwd`, `projectDir`, `sessionId`, `teamName` and other raw inputs were echoed verbatim; pinned `sessionDir` preserved raw spelling (including `//tmp/...` double-slash and dotted forms); no files were created; an existing regular baseline was returned unchanged. Traversal-shaped `sessionId` values (`../../outside`, `..`, `../..`, `/etc/passwd`, `a/../../b`) still produced a pinned session shape with baseline confined inside the state root and no writes. An internal baseline symlink to another file inside the root returned that canonical inside target without writes.
- **Escape/refusal behavior:** symlinked `pact-sessions` outside, symlinked slug directory outside, baseline leaf symlink to an existing outside file, dangling baseline leaf pointing outside, baseline leaf symlink equal to the state root, and alias `stateRoot` with `pact-sessions` symlinked outside all returned typed `resolver_mismatch` (`status: "error"`, `ok: false`, `type: "resolve_project_memory"`) with no `baselinePath`, `target` or `sessionDir`. Parent trees were snapshot-identical (entries, symlink targets, modes, content hashes); outside secrets stayed unchanged; dangling outside targets were not created; no outside project directory or baseline was written.
- **Lexical-first ordering:** with `Path.resolve` patched to raise `AssertionError` if reached, lexical dot-dot escape, equality (`state/.` and root), sibling-prefix (`state-evil`), relative baseline and relative root cases all raised `ResolverError` with the expected lexical-equality or `after lexical normalization` wording and never entered canonicalization.
- **Canonicalization failures:** monkeypatched `Path.resolve` raising `OSError(13, ...)`, `RuntimeError(...)` or `ValueError(...)` on either the baseline or state-root operand produced typed `ResolverError`/`resolver_mismatch` from both helper and full resolver, with message prefix `cannot canonicalise pinned baseline path`, actual exception text, no `baselinePath`, and unchanged state snapshots.
- **Input validation:** blank, relative, embedded-NUL and non-string `stateRoot` returned typed `invalid_resolver_request` with no `baselinePath` and unchanged state.

The frozen repository test `PYTHONPATH=python/src python3 -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py` produced **17 passed**, 0 failed, one existing pytest-asyncio deprecation warning, exit 0.

### 3.3 Documentation and residual-limit audit

The installed foreground DTO, legacy flat compatibility fixture, raw argument admission and dual baseline-containment descriptions in `README.md:190-228`, `README.md:473-492`, `docs/platforms/dsh.md:284-299` and `docs/platforms/dsh.md:347-369` match the tested behavior. The legacy shape is explicitly labelled a pinned-worker compatibility fixture, not an installed-host emission claim. The docs explicitly state that any error/flag/token-like or unknown key, wrong type, non-finite/nonzero exit, non-boolean interruption (including falsy-but-nonboolean `0`), accessor, exotic/proxy value or native `pwsh` stays the untouched wrapped raw value and keeps the token active. They explicitly state raw native DTOs are never mutated and raw arguments are descriptor-only plain JSON.

The baseline documentation accurately states both required checks, raw request/session spelling preservation, typed mismatch without `baselinePath`, and the point-in-time non-`openat2` / TOCTOU / existence-creation limits. The only nuance found is O-R19-SEC-01 above; it does not promise more containment than the code delivers and does not block closure. The helper's docstring at `project_memory.py:238-250` truthfully identifies the return as `baseline_path.resolve(strict=False)` and its read-only behavior.

## 4. Independent commands and results

| Command (worktree root unless noted) | Result |
| --- | --- |
| `PYTHONPATH=.:python/src python3 -c '... source_tree_fingerprint(Path.cwd()) ...'` | `27b5300c30ab6f4e0390480dfbd7c998125e87ae2f9d94019fd1d21deb597b72`, `fileCount=345`, exit 0 |
| `git diff --check 5dbdd85e..HEAD` and `git diff --numstat 5dbdd85e..HEAD` | exit 0; 14 files, +648/-229 |
| `node --test adapters/dsh/test/tool_normalization.test.js adapters/dsh/test/project_memory_guard.test.js` | 91 tests, 91 passed, 0 failed, exit 0 |
| `node /tmp/r19-sec-js-probe.mjs` | `{ok: true, positives: 25, negatives: 104}`, exit 0 |
| `node /tmp/r19-sec-js-e2e.mjs` | `{ok: true, cases: 10, retired: ['legacy flat clean success'], tokenKeptActive: 9 cases, installedDtoFrozenUntouched: true}`, exit 0 |
| `PYTHONPATH=python/src python3 -m pytest -q -p no:cacheprovider python/tests/test_project_memory_resolver.py` | 17 passed, 1 existing third-party deprecation warning, exit 0 |
| `python3 --version`; `python3 /tmp/r19-sec-pm-probe.py` | Python 3.14.6; `{ok: true, checks: 182, negatives: 14}` with recorded loop observation, exit 0 |
| `node --input-type=module` importing `readBaseline` from frozen guard on a loop-leaf tree | `readBaseline(loop) = null`, `lstat.isSymbolicLink = true`, exit 0 |

The three `/tmp/r19-sec-*` probes are temporary independent review instruments outside the worktree; they are not product files or official evidence. Repository tests were run read-only with cache disabled; this lane did not rerun the entire Node/Python suites and makes no claim about other lanes' official counts.

## 5. Signoff and residual limits

**Security signoff: PASS / CLEAN / READY for frozen tracked HEAD `dff930cd27a2931b0be12a5f16c04b240465f0f9`, canonical fingerprint `27b5300c30ab6f4e0390480dfbd7c998125e87ae2f9d94019fd1d21deb597b72` (345 files).** Both Round-19 product corrections satisfy their stated security contracts under adversarial probing: legacy flat Bash admission is a closed affirmative native-Bash-only shape that leaves uncertain/error-shaped results untouched and does not regress approval-token retirement, and pinned-baseline containment rejects lexical and canonical escapes and fails typed on raised canonicalization errors without mutating state or weakening raw request echo. No confirmed P0-P3 finding blocks closure. O-R19-SEC-01 is a non-blocking Python 3.14 symlink-loop nuance with no demonstrated escape or write and an independent downstream symlink refusal.

Residual limits remain as documented: pinned-baseline confinement is point-in-time and does not use `openat2`, is not TOCTOU-free, and gives no existence or creation guarantee; other resolver paths were not refactored by Round-19. This report covers only the frozen source identified above, does not certify final evidence/aggregate/sidecar acceptance, and is an excluded review artifact rather than product evidence or official parity verdict.
