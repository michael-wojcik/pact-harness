# Round-19 independent peer review — runtime and security-hardening lane

**Reviewer:** `r19-runtime-reviewer` (read-only peer reviewer)  
**Date:** 2026-12-18 (America/New_York)  
**Task:** task-234, team `session-db331ca4`  
**Frozen tracked HEAD:** `dff930cd27a2931b0be12a5f16c04b240465f0f9`  
**Parent (R18 accepted):** `5dbdd85e92a553ff08c8b4ce3ec0311ca9b068f3`  
**Canonical source fingerprint:** `27b5300c30ab6f4e0390480dfbd7c998125e87ae2f9d94019fd1d21deb597b72` / 345 files  
**Worktree / branch:** `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16` / `fix/dsh-parity-remediation-2026-12-16`

## Verdict

**NOT READY — one confirmed low-severity P3 runtime-contract and test-coverage gap in the R19 Python baseline hardening.** No P0, P1, or P2 defect was confirmed. The gap does not give an attacker an escape or an unauthorized write: the integrated adapter's JavaScript guard independently rejects the affected baseline with `baseline_symlink_refused` before locking or writing. The finding is that the Python resolver RPC itself does not consistently return the intended typed mismatch for a real cyclic baseline symlink on supported Python 3.13/3.14, while the owning test named for a symlink loop injects an exception rather than creating a loop and therefore misses this behavior.

This is a runtime-lane verdict on the frozen tracked source and its integrated behavior. It does not certify final excluded receipts, aggregate, closure, or sidecar; those were being regenerated concurrently and their transient state was not treated as a source defect. The lead owns final synthesis and disposition.

## R19-RT-01 (P3, confirmed) — Real cyclic baseline symlink is accepted by the Python resolver on Python 3.13/3.14; the “symlink loop” test only injects an exception

**Affected locations**

- `python/src/pact_harness/runtime/project_memory.py:266-283` (`_confined_baseline_path` canonical resolution, containment and return); the failing return is line 283, fed by line 268.
- `python/src/pact_harness/runtime/project_memory.py:358-379` (resolver emits the returned path as `baselinePath`).
- `python/tests/test_project_memory_resolver.py:304-327` (`test_baseline_canonicalization_failure_is_typed_mismatch`; the `RuntimeError("symlink loop")` parameter is an injected exception, not an OS loop).
- Related truth wording: `docs/platforms/dsh.md:284-296` and the plan's Round-19 dual-containment acceptance text.

**Mechanism.** The lexical strict-descendant check at lines 252-265 passes for a baseline located under `stateRoot`. The canonical step at line 268 calls `Path(state_root).resolve(strict=False)` and `baseline_path.resolve(strict=False)`. On Python 3.12, resolving a symlink cycle raises `RuntimeError` and the except clause at line 269 maps it to typed `ResolverError(ERROR_MISMATCH, "cannot canonicalise pinned baseline path: ...")`. On Python 3.13 and 3.14 (the installed interpreter is 3.14.6), `Path.resolve(strict=False)` does **not** raise for a cycle: it returns the physical parent spelling with the unresolved leaf name. That returned string is still a strict descendant of the canonical state root, so lines 271-283 accept it and `resolve_project_memory` returns `status: ok` with a `baselinePath` naming the cyclic entry. The same class was observed for a cyclic parent component under the state root. This is not an outside-root escape: combined cases with a symlink parent leading outside (including dangling and cyclic-back cases) are rejected by canonical containment, as detailed below. The defect is failure to produce the typed fail-closed result for a non-resolvable contained path and the false confidence supplied by the mocked loop test.

**Owning-test gap.** At lines 304-327, the parameter value `RuntimeError("symlink loop")` is merely a message. The test monkeypatches `Path.resolve` to raise that object whenever `self.name == "claude-md-baseline.json"`. It therefore passes on Python 3.14 even though the real filesystem loop does not raise there. The test name and parameter imply real loop coverage that it does not provide.

**Independent reproduction and captured evidence.** Private scratch probes only; no product edits.

1. Real leaf cycle under the derived baseline location: `state/pact-sessions/p/claude-md-baseline.json -> loop-b`, `loop-b -> claude-md-baseline.json`. Direct `_confined_baseline_path` and full Python `resolve_project_memory` results by installed interpreter:

| Python | `Path.resolve(strict=False)` on the cyclic baseline | `_confined_baseline_path` / resolver result |
|---|---|---|
| 3.12.7 | raises `RuntimeError: Symlink loop from '/private/tmp/r19loop-.../claude-md-baseline.json'` | typed `ResolverError resolver_mismatch`, message `cannot canonicalise pinned baseline path: ...` |
| 3.13.14 | returns `/private/tmp/r19loop-.../state/pact-sessions/p/claude-md-baseline.json` | returns that path (no exception) |
| 3.14.6 | returns the same parent-canonical, unresolved-leaf path | returns that path (no exception) |

   End-to-end Python probe on 3.14.6 recorded: `{'status': 'ok', 'ok': True, 'code': None, 'error': None, 'baselinePath': '/private/tmp/r19py-lnzlu0xp/escape-loop/state/pact-sessions/project/claude-md-baseline.json'}`. Scratch: `/tmp/r19-loop-inspect.py`, `/tmp/r19-python-probe.py`. Cross-version output was reproduced with each `~/.pyenv/versions/<version>/bin/python3`.

2. Real `HarnessWorker` (Python 3.14.6) and real JavaScript guard on the same cycle, scratch `/tmp/r19-loop-worker-probe.mjs`. RPC returned `status: ok` and `baselinePath` under the canonical physical state root. Passing that RPC to `ensureSafeTarget` returned `ok: false`, `reason: baseline_symlink_refused`. Afterward the leaf remained a symlink to `loop-b`, `loop-b` remained a symlink, and the project document bytes were unchanged. The adapter consumes only the guard's independent canonical paths (`adapters/dsh/index.js:1243-1265`; guard derivation/refusal at `adapters/dsh/lib/project-memory-guard.js:878-902`), so the integrated write path stays fail-closed.

3. Bound checks, not overclaims: An outside parent symlink containing a cyclic leaf was rejected with `resolver_mismatch` and canonical message `resolved pinned baseline path /private/tmp/.../outside/... escapes canonical adapter stateRoot /private/tmp/.../state`; an outside dangling parent and an outside parent cycle were likewise rejected. Only cycles whose returned unresolved spelling stays below the canonical state root were accepted. Scratch: `/tmp/r19-combo-inspect.py`.

**Impact and severity rationale.** The RPC is read-only and cannot create or edit a baseline; an actual write through the cyclic path fails at the OS, and the integrated adapter refuses at the JS guard before lock or write. No data loss, permission bypass, outside-state write, or token/gate impact was found. P3 reflects a real direct-API behavior mismatch with the intended typed fail-closed hardening plus a test that claims a loop witness it does not exercise. Under the project's zero-residual standard it still needs correction or explicit disposition rather than being reported CLEAN.

**Recommended remediation (for the owning coder/architect, not performed here).** Add a real filesystem cyclic-symlink fixture to `test_project_memory_resolver.py` instead of relying only on injected exceptions. Make `_confined_baseline_path` explicitly reject existing cyclic baseline/parent components with typed `ERROR_MISMATCH` on supported Python 3.13/3.14 (the current `resolve(strict=False)` no longer raises there), and keep the OSError/RuntimeError/ValueError mapping for interpreters that do raise. If, alternatively, acceptance of contained-but-unresolvable cycles is an intentional limit, state it explicitly in docs and rename/replace the misleading test parameter; product-side rejection is the stronger fail-closed choice. Then rerun the owning resolver and worker/guard witnesses. This review changed no tracked file.

## Verified clean runtime/security behavior

### 1. Closed legacy flat Bash admission (`adapters/dsh/lib/tools.js`)

The R19 delta adds only the legacy affirmative branch after the unchanged strict installed foreground DTO recognizer. `normalizeNativeShellSuccess` at lines 890-908 reads fields descriptor-only, tries `installedForegroundShellSuccess` first, then restricts legacy admission to native `bash`, no own `kind`, the closed legacy key set, string streams, finite numeric `exitCode === 0`, and optional own own-data `interrupted === false`. It returns fresh flat hook-facing data or null, and no input is mutated. Installed nested DTOs for `bash` and native `pwsh` still follow the pre-existing strict branch; `pwsh` is excluded from the legacy branch.

Independent exported-function probe `/tmp/r19-runtime-reviewer-probe.mjs` passed all 217 checks. It admitted plain/frozen/null-prototype legacy fixtures (including absent or false `interrupted`, signed zero, and fresh output) and installed bash/pwsh DTOs. It rejected/re-wrapped error-bearing, `isError`, `errorMessage`, interruption/signal/timeout/abort/status/jobId/unknown/extra shapes (including extra undefined), own `kind`, truthy/nonboolean `interrupted`, nonzero/NaN/Infinity/string/boxed/bigint exits, wrong/missing stream fields, accessors on output and error keys with zero getter calls, custom prototypes, symbol/non-enumerable fields, own `__proto__`, and hostile proxies with zero trap calls (the earlier probe expectation of three trap calls was corrected to the actual zero, not a product issue). Installed DTO mutation/negative cases and native restrictions remained wrapped. Raw native inputs were never mutated.

The same probe ran 11 real pinned `merge_guard_post.py` mint/post cases. Plain legacy success, legacy with `interrupted: false`, installed bash foreground DTO and installed pwsh DTO each retired the real token (`active=0`, `consumed=1`). Legacy with reported error/`isError`, extra `isError:false`, extra `kind:foreground`, `interrupted:true`, installed DTO with extra error, flat-on-pwsh, and installed DTO missing stderr each kept the token active (`active=1`, `consumed=0`). The docs' installed-versus-legacy distinction is accurate.

Owning tests run on frozen source: `node --test adapters/dsh/test/tool_normalization.test.js` — **65 passed, 0 failed**; `node --test adapters/dsh/test/project_memory_guard.test.js` — **26 passed, 0 failed**; `pytest -q python/tests/test_project_memory_resolver.py` — **17 passed, 0 failed**, one third-party warning.

### 2. Python dual lexical-plus-canonical confinement and preserved raw echo (`python/src/pact_harness/runtime/project_memory.py`)

Aside from the cycle behavior above, the R19 path logic behaved as documented in independent probe `/tmp/r19-python-probe.py`: **77 checks passed**, with the actual loop results recorded as the finding rather than counted as typed mismatch. Verified:

- Valid canonical/absent baseline returns the canonical absolute path and creates no baseline, symlink, directory, or other file.
- Normalized lexical escapes (`..`, parent traversal, sibling-prefix confusion, disjoint root), equality with the raw root, resolved equality via a symlink back to the root, embedded NUL canonicalization error, outside parent/slug symlinks, an existing outside baseline symlink, and a dangling outside baseline symlink all raise typed `ERROR_MISMATCH == resolver_mismatch` before exposing `baselinePath`. Existing outside victim bytes stayed unchanged; dangling outside targets were never created.
- A root spelling containing harmless `..` that normalizes inside, an embedded `..` that stays inside, and a legitimate symlink alias used consistently as raw state root and raw baseline are accepted and canonicalized. An internal symlink leaf leading to another file inside the state root is contained and canonicalized to that inside target.
- Actual /tmp raw alias through full Python resolver: `baselinePath` uses canonical `/private/tmp/...` under the physical state directory, while echoed `request.stateRoot`, `request.cwd`, `request.projectDir`, pinned `sessionDir`, and raw `target.path` keep their incoming spellings. `target.realpath`/`canonicalProjectRoot` are canonical physical paths.
- A real symlinked project directory with a distinct alias name returns the physical project basename as baseline slug, keeps raw alias echoes and raw `target.path`, reports canonical target fields, and is accepted end-to-end by the real JS guard.
- With `Path.resolve` monkeypatched to raise each of `OSError`, `RuntimeError`, and `ValueError` for the state root or baseline, the resolver returned typed `resolver_mismatch` with no `baselinePath` and left the fixture unchanged. This verifies the exception mapping itself for all three classes; it does not substitute for the real cyclic test missing at Python 3.13+.

Real worker/guard witnesses: `/tmp/r19-guard-alias-probe.mjs` exercised `/tmp/r19w-.../state` (raw alias `/tmp`, physical `/private/tmp`) through `HarnessWorker` and `ensureSafeTarget`: RPC ok, canonical physical baseline, raw request/session/target preserved, baseline absent, project/state tree unchanged aside from the worker RPC socket artifact; guard ok with canonical physical result; raw lexical alias claim also accepted; forged sibling slug and outside baseline refused `baseline_path_mismatch`. `/tmp/r19-loop-worker-probe.mjs` additionally exercised a real symlinked project directory with a different alias name through worker plus guard: guard ok, canonical target physical, physical project basename slug, baseline absent. These witnesses match the source-level compatibility between Python's canonical baseline and JS `verifyBaselineClaim`/derivation. The worker's pre-existing refusal of nested private symlink state directories was treated as existing state-confinement behavior, not an R19 regression; the supported raw `/tmp` alias works.

### 3. Documentation and test truth

The R19 `tools.js` paragraphs in `README.md:212-221`, `docs/platforms/dsh.md:346-369`, and the plan agree with code and the independent witness, including signed zero, optional `interrupted`, `truncated` as type-checked metadata, native-pwsh restrictions and no installed-host patch. The confinement wording at `docs/platforms/dsh.md:284-296` correctly describes the two checks, canonical baseline versus raw echo, and point-in-time non-TOCTOU-free limits. The only qualification is R19-RT-01: exception mapping is real, but on supported Python 3.13/3.14 a real loop does not take the exception path, so the test named for it overstates coverage. The remaining R19 docs/matrix edits are round re-binding and acceptance text; no gate verdict or promotion change was observed in this lane review. Final evidence and closure status are outside this lane's verdict.

## Scope and integrity

Read-only review. I inspected the R19 tracked delta and actual files, ran focused inherited and independent tests/probes in private `/tmp` scratch, and wrote only this own excluded report. No tracked file, evidence artifact, sidecar, closure document, other report, or commit was edited. Expected in-progress excluded evidence regeneration was not reported as a defect.
