# Round-21 Independent Architecture and Contract Peer Review

- Reviewer: `r21-architect-reviewer` (fresh warm architecture reviewer)
- Review task: `task-240` (read-only; this report is the only written output)
- Frozen worktree: `/Users/mj/Sites/pact-harness/.worktrees/dsh-parity-remediation-2026-12-16`
- Branch: `fix/dsh-parity-remediation-2026-12-16`
- Tracked HEAD: `4fc201d9a475d5c34dc06f23f62d8a8aa890ce9d`
- Independently recomputed source fingerprint: `bca79c29934db379c05a929cac2e6cc7b2aed3bcf3160b2c68a3ee5e83bb4c6a` (345 files, matching the assignment and official manifest)
- Date: 2026-12-18

## Verdict

**No blocking architecture, contract, security-boundary, or evidence-binding defect found. One confirmed LOW/P3 documentation-precision defect is recorded below; it is non-blocking and does not change any verdict, promotion, or the truthful security boundary.** The shipped R21 contracts themselves behaved as documented in every executable check performed, apart from the diagnostic wording edge described in F-ARCH-R21-01. The official R21 proof binding and the static `merge_guard_pre` eligibility rationale are factually supported and do not overclaim live-host proof.

## Confirmed finding

### F-ARCH-R21-01 — LOW/P3 (non-blocking): cyclic-session-leaf message is not unconditional for the baseline-filename collision

**Claim reviewed.** `README.md:525-535` says that a self or multi-step cyclic session leaf is refused with the stable message `cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory`, that a cyclic session leaf reports the session message, and that only baseline/parent and state-root loops keep the other messages. `docs/platforms/dsh.md:333-344` makes the same statement. The code comment at `python/src/pact_harness/runtime/project_memory.py:448-451` assumes a cyclic session leaf leaves the sibling baseline path intact.

**Mechanism.** The pinned builder sanitizes `sessionId` and places it as the final component under `<stateRoot>/pact-sessions/<safe_slug>/` (`python/src/pact_harness/runtime/project_memory.py:294-297` mirrors that derivation). The baseline is `<session_dir>.parent / drift._BASELINE`, where `drift._BASELINE == "claude-md-baseline.json"` (`python/src/pact_harness/runtime/project_memory.py:446`). The public request contract only requires `sessionId` to be a non-empty string. If its sanitized name equals the baseline constant, the session leaf and baseline pathname are the same filesystem entry. Both loop-classification paths test baseline/parent first: `_confined_baseline_path` probes it at line 335, reached at line 447 before the explicit session probe at line 452; the older-interpreter `RuntimeError` branch likewise probes `candidate.parent / drift._BASELINE` at line 428 before `candidate` at line 429. The refusal is therefore reported with baseline wording, not the dedicated session wording.

**Reproduction (independently run on CPython 3.14.6, no writes in the worktree).** Create a private scratch `HOME`, a `stateRoot`, and a project directory; create `stateRoot/pact-sessions/probe-project/`; create two scratch variants, one with a self-referential symlink named `sess-loop-control` and one named `claude-md-baseline.json`. Call `project_memory.resolve_project_memory(plugin_root, {cwd: project, projectDir: project, sessionId: <leaf name>, stateRoot: state, teamName: 'session-test'})`.

| Scratch leaf `sessionId` | `status` / `ok` / `code` | `error` | Mutation |
| --- | --- | --- | --- |
| `sess-loop-control` | `error` / `false` / `resolver_mismatch` | `cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory` | none observed |
| `claude-md-baseline.json` | `error` / `false` / `resolver_mismatch` | `cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components` | none observed |

Both variants remain typed, pathless refusals with no `baselinePath`/`sessionDir`; this is not a security bypass, crash, data-integrity, or availability defect. A normal UUID-like session id cannot collide. The defect is that the unconditional documentation wording and the 'sibling baseline' code assumption omit the reserved-name collision of a legal public input.

**Suggested correction (owner's choice; not applied by reviewer).** Either document the baseline-first precedence when the sanitized session component equals the reserved baseline filename, or explicitly detect `session_dir == baseline_path` and choose the intended diagnostic there, with one resolver test for that collision. Keep baseline/parent precedence for genuinely distinct paths.

## Verified clean areas and evidence

### 1. State-leaf taxonomy and non-mutation (Node)

Reviewed `adapters/dsh/lib/state_paths.js` (`ensurePrivateDir` / `resolveStateRoot` around lines 169-432, state reads around 439-525, `writeStateFileAtomic` lines 541-654) and `adapters/dsh/lib/worker.js:80-224,406-466`. Comments and docs consistently limit the guarantee to point-in-time pathname checks between cooperating same-UID agents; there is no openat2/inode-pinning or privilege-separation claim. `MIRROR_SYMLINKED_COMPONENT`, `STATE_PATH_UNSAFE`, `STATE_PATH_TOO_LARGE` and the distinct name refusal are not conflated in the tested paths.

Independent scratch probes against the worktree module observed:

- Existing directory leaf: `StatePathError` code `STATE_PATH_UNSAFE`, message `pact-dsh: state leaf is not a regular file: <canonical target>`; directory entry retained and no temp remained.
- Existing dangling symlink leaf: `StatePathError` code `MIRROR_SYMLINKED_COMPONENT`; symlink retained, no temp or target created.
- Regular leaf positive control: published content `ok`, mode `0600`, only the intended leaf present.
- Traversal component `..`: rejected `STATE_PATH_UNSAFE_NAME`; adjacent victim file content unchanged.
- Rename `EISDIR` normalization is narrowly restricted to native `EISDIR`; the original error is preserved as `cause`, all other errors are rethrown unchanged. Existing-dir preflight still produces the same typed refusal before any temp is created. The comments truthfully disclose that afterwards-same-UID substitution is not preventable with these pathname checks.

Earlier in this review, `node --test test/state_paths.test.js test/state_confinement.test.js test/worker_private_state.test.js` from `adapters/dsh` passed all 31 tests with zero failures, including real-worker R21 alias startup and below-root/foreign-owner/broad-parent refusal with non-mutation.

### 2. Explicit adapter-owned alias contract versus strict defaults

Reviewed `adapters/dsh/index.js:84-130,3199-3216`, `adapters/dsh/lib/forge_readiness.js:46-70`, `adapters/dsh/lib/worker.js:80-224,339-505`, `python/src/pact_harness/cli.py:3179,3527-3538`, `python/src/pact_harness/runtime/warm.py:450-612`, and `python/src/pact_harness/runtime/worker_identity.py:38-316,380-852`. `normalizeConfig` preserves the operator's raw stateRoot string; only `HarnessWorker` with omitted/null configured `socketPath` and a present `stateRoot` selects the narrow adapter-owned mode and adds the hidden `--adapter-state-root` argument. A configured `socketPath` remains strict. Direct CLI or Python default without opt-in retains prior strict/legacy behavior. The raw spelling is bind/identity/cleanup authority while physical canonical parent equality is validated before hooks import, after tree pin before bind, and around identity publication. This is consistently an opt-in point-in-time containment contract, not an inode-identity guarantee.

Independent Node probes on `/tmp` scratch with macOS `/private/tmp` canonicalization:

- Operator alias root with missing `pact-harness`: accepted; returned socket spelling stayed under raw alias `/tmp/.../alias/pact-harness/dsh-1-1.sock`; created canonical parent was `/private/tmp/.../physical/pact-harness`, mode `0700`.
- Real state root whose `pact-harness` is a symlink to a `0755` victim directory: `StatePathError MIRROR_SYMLINKED_COMPONENT`; victim mode remained `0755`.
- Alias root whose physical target's `pact-harness` is such a symlink: also `MIRROR_SYMLINKED_COMPONENT`, victim unchanged.
- Existing real `pact-harness` directory mode `0755`: `STATE_PATH_UNSAFE` (existing directory is not private, refusing to chmod); mode remained `0755`.

These results match the current README/dsh contract. No case was found where the R21 alias mode silently repaired a broad/foreign/mismatched parent or accepted a physical below-root symlink. The docs' explicit TOCTOU and supported-platform limits are adequate and truthful.

### 3. Cyclic loops across supported Python versions

Reviewed `python/src/pact_harness/runtime/project_memory.py:238-353,362-483` and the R21 resolver tests. The adapter does not classify by exception text: older-interpreter `RuntimeError` is attributed by operand probing; newer lenient `Path.resolve(strict=False)` is supplemented by an explicit strict realpath loop probe. Baseline/parent, state-root, and pinned-session messages are selected from operand class. In earlier direct probes on CPython 3.12.7, 3.13.18, 3.14.6 and 3.15.3, valid paths succeeded, and self-cycle/multi-step session leaf, cyclic slug parent and cyclic baseline all returned typed `resolver_mismatch` without uncaught exceptions or mutation; 3.12's `RuntimeError` normalization produced the same observable classification. The only classification imprecision found is the same-pathname collision in F-ARCH-R21-01. Metadata-only point-in-time limits are explicitly stated; no pinned-directory-handle or path-absence guarantee is claimed.

### 4. Official R21 emission/audit binding and promotion honesty

Independently inspected and hashed the excluded official evidence (read-only): `evidence/manifest.json` binds HEAD `4fc201d9…`, fingerprint `bca79c29…`, 68 owned receipts (63 fresh-equivalent + five fresh L8) plus seven additive boundary receipts = 75 total. `evidence/audit.json` independently hashes to `b980c6d9f5b5b9febc495db4e1d101dcaa3f222bad9645af5b0314eeeede335f`, reports `pass: true`, zero schema errors/errors/warnings, 75 audited receipts, 74 `match` and one divergence. The excluded closure JSON's `evidenceAuditSha256` equals that hash; closure metadata has 41/41 rows terminal, zero open items, actions all verified, and only the allowed terminal vocabularies. Frozen source, manifest, audit and closure agree.

The nested final receipts were checked beyond aggregate flags: `EV-RUNTIME-F01-ARMS` (SHA-256 `33f8080072f1bc8fb0b134c1a72bf3e6b4a895e7b680159ca80879490a803001`) has schemaVersion 2, correct baseline HEAD, `comparison.result: match`, all 801 emitted predicate booleans true, matching raw-trace/stderr hashes, and all 27 emitted arm names including the affirmative installed-terminal-looking DTO arm and seven uncertain terminal DTO controls. `EV-RUNTIME-D7-CALLS` (SHA-256 `5edf124abf49366c5fbd21b1a66192f011b656e1dc46f8341904b1b715ea2ad9`) likewise binds schemaVersion 2/correct HEAD/match with all 209 predicates true and matching raw/stderr hashes. These are deterministic installed-shaped fixtures exercising exported adapter surfaces, not live GUI clicks, native execution, or model steering; the receipts' limitations disclose that.

`docs/conformance/gate-matrix.json` keeps `merge_guard_pre` and `git_commit_check` as the only `enforce`/`proven`/eligible rows, with `merge_guard_pre`'s eligible declaration expressly human-maintained static governance metadata justified only by fresh emitted-and-audited matching schemaVersion 2 evidence at this exact source. The generic audit is explicitly not claimed to read gate-matrix or compute eligibility. Bound worktree guard, handoff validation, acceptance/stall launcher and other rows remain shadow/ineligible with documented external limits. Nothing inspected turns deterministic evidence into a live-host or promotion overclaim.

The final docs correctly describe `EV-L8-016` as the one bounded divergence (30/32 frozen recorder checks; create/update-claim aliases failure), state raw output is untouched and never an upgrade source, and distinguish the final Round-21 generation from historical Round-20 or local candidate observations. Disposition/provenance statements are consistent with the audit and closure mirrors. No evidence, ledger, sidecar, source or closure file was modified by this review.

## Review boundary

This was a focused architecture/contract and evidence-binding peer review, not a rerun of the entire official generator or a live-host exploratory test. The full generator was not re-emitted because that would mutate the frozen evidence and belongs only to the lead's frozen emission workflow. No tracked files changed; only this excluded report was created. Task-240 is not self-completed; its canonical HANDOFF is delivered through task metadata for lead acceptance.