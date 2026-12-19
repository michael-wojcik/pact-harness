# PACT on DeepSeek Harness

The bridge is a cordis plugin. It maps DSH's extension points onto
`pact.event.v1`, evaluates through a warm worker, and renders the answer back
into DSH's own decision types. All of PACT's policy stays in the vendored
Python; the bridge contains no gate logic.

## Install

Requires Python 3.12+ and the `dsh` CLI.

**The full installer needs a harness checkout** (`harness/pact-pin.json` and
`adapters/dsh`): a pip/uv-tool-only install cannot satisfy `pact install dsh`.
Run it from a clone (editable install or `PYTHONPATH=python/src`), or install
the bundle registry-only with `dsh plugin --profile <name> add
@pact-harness/dsh` and compile the playbook from a clone. When no checkout is
found the installer names that remedy.

```sh
pact install dsh --profile pact
```

What that does, in order:

1. Materialises a bootable profile from the shipped `headless` template.
   Registering a bundle alone composes but cannot boot, so the template comes
   first.
2. Links the bridge into the profile with `dsh plugin add`.
3. Compiles PACT's artifacts next to the profile (`pact-playbook.json`).
4. Writes a delimited managed block into the profile's patch layer with the
   enforcement policy and the playbook path.

### From the registry

The bridge package is published as `@pact-harness/dsh` for earlier releases. For
**v0.11.1**, the npm publish job succeeded but registry propagation was pending at
close-out, so v0.11.1 npm availability is not claimed verified
(see [CHANGELOG.md](../../CHANGELOG.md)); the registry command below is not a
v0.11.1 availability claim. A profile can install the package directly:

```
dsh plugin --profile pact add @pact-harness/dsh
```

That installs the bundle and its default patch (shadow mode, the two command
gates). `pact install dsh` does the rest of the setup: it compiles the playbook and writes the
enforcement block, so use it when you have a harness checkout.

Verify the composition without mounting anything:

```sh
dsh --profile pact --dump-config | grep -A8 'id: pact-dsh'
```

### The GUI (desktop) profile

The Electron-managed `desktop` profile is supported (P5 G-19, landed):

```sh
pact install dsh --profile desktop --no-base-profile
```

The installer recognizes app-owned profiles (`GUI_PROFILES = {"desktop"}`). It
refuses to create a missing one — start the DeepSeek Harness app once, then
re-run — never materialises a template for it, never boots or dumps it from the
CLI, and writes only the managed patch block plus the compiled playbook. If the
`dsh plugin add` registration cannot target the Electron profile, the refusal is
reported as a note pointing at the app's plugin manager instead of failing the
install. It finishes with a **restart DeepSeek Harness** note; every other row
and file in the profile is left unchanged, and the representative profile test
asserts a byte-identical restore. Two restore residuals are declared rather than
hidden: a patch file that did not end with a trailing newline gains one when the
managed block is appended (uninstall cannot know it was absent), and an empty
patch restores as the canonical empty sequence (`[]` plus a newline);
`test_install_dsh.py:570-597` names both.

```sh
pact uninstall dsh --profile desktop
```

removes only PACT's block and playbook and returns the same app-managed
registration guidance; restart the app to pick up the removal.

## Prove it without a model key

Boot the profile and read the activation record the plugin writes during
`apply()`, before any request reaches a model:

```sh
dsh --profile pact --json "Reply with exactly: PACT-OK"
cat ~/.pact/pact-harness/dsh-activation.json
```

Without a key the run stops at `MISSING_CREDENTIAL`. The activation record is
still written, and it is the proof that the plugin loaded, chose its mode and
registered the gates. A model-backed turn needs `DEEPSEEK_API_KEY` and is the
only assertion this recipe does not cover.

## What the bridge registers

| DSH surface | What PACT gets |
|---|---|
| `tools/pre-execute`, `tools/post-execute` | Tool events, and the only place a gate can refuse or correct |
| `agent/pre-step` | Prompt events, and context injection before a step |
| `agent/created` | Session start, the orchestrator persona, and a specialist persona for each teammate |
| `agent/turn-stopping` | Turn-end refusal, delivered as steering |
| `subagent/start`, `subagent/end`, `agent/status`, `session/disposed` | Lifecycle events, observed |
| `session/event` | Team-task completions (mirrored to PACT task files and dispatched as `TaskCompleted`) and compaction summaries (dispatched as `PostCompact`) |
| `systemPrompt.section` | The orchestrator persona at order 0 |
| `commands.register` | The 13 `/pact-*` commands |
| `skills.registerProvider` | The 21 skills, read from the vendored tree with no copying |
| `tools.register` | `pact_agent`, whose `subagent_type` argument resolves to the child's name, which is what selects its persona |
| `tools.register` | `pact_task_metadata`, the metadata channel the host task board lacks (teachback, handoff, variety, intentional waits) |

`pact_agent` exists because DSH's own delegation tool has no type parameter, so
PACT's `Agent(subagent_type="pact-architect", name="architect", ...)` cannot be
followed literally. The tool takes that shape and starts an activation whose
label is the persona without its `pact-` prefix; the child then receives its
persona from the `agent/created` injection.

## Capability tier and event coverage

The DSH adapter declares **T2**. T3 requires `event.compact.pre`, and that channel
is not honestly available: `precompact_state_reminder.py` produces only
`custom_instructions`, DSH's decision renderer has no branch for a compaction
instruction, and the summarizer's prompt is module-private. Emitting a PreCompact
that cannot render its instruction would be a dead event that looks alive, so the
registration is **declared unsupported** and `pact doctor` warns about it.

Event coverage is verified rather than claimed. Every `hooks.json` registration is
bound to a bridge emitter (or to the unsupported declaration) by a test that
enumerates the manifest and reads the bridge's single emitted-kind list, and
`pact doctor` prints the same table the test asserts:

```text
hook registry: 35 registrations, 13 events, 29 modules
applicability: 1 disable, 28 run
event coverage: 34/35 registrations reachable, 1 declared unsupported
```

| Declaration | Effect |
|---|---|
| 13 emitted event kinds | Every registration for those manifests runs through the real vendored hooks |
| `PreCompact` unsupported | `precompact_state_reminder.py` is reported `disable`; the doctor prints the warning |
| `ui.compact.instructions` unclaimed | The tier model no longer credits a rendering surface that does not exist |

The doctor payload carries the whole per-registration table under
`event_coverage`, and any registration that loses its emitter becomes a failing
doctor check rather than a silently dead hook.

Surfaces PACT does not claim on this host — statusline, notifications via
Claude channels, PreCompact, custom_instructions rendering, native
transcript/instruction files, and the control capabilities no adapter claims —
are declared canonically in [unsupported.md](unsupported.md), each with its
declaring code or document reference. DSH does ship a native **plan mode**
(`/plan`; the `planMode` service with `get`/`set`; a logged `plan/mode` session
event with a `plan` projection; the `exit_plan_mode` tool presenting a native
plan-review ask), so the plan-tool seam is observable and drivable — but PACT's
plan workflow is not bridged to it, and unsupported.md records exactly that gap.
The host seam is witnessed end to end by `tools/p6-host-lane.sh` (class B,
throwaway headless profile; the GUI panel stays class C, so the claim ends at the
host seam; evidence record
[`docs/review/p6-plan-mode-lane.md`](../review/p6-plan-mode-lane.md)): exactly one
native plan-review ask fires, it is answered, and no PACT ask is rendered on that
path. That lane is **not** evidence of P6-1's defer rule — no PACT gate asks about
`exit_plan_mode` today (gate matrix), so there is no PACT ask it could observe being
deferred. The defer itself is witnessed class-A at the sink
(`adapters/dsh/test/native_ask.test.js` and the `tools/pre-execute` sink case in
`adapters/dsh/test/wire.test.js`).

## Memory chain

PACT's memory pipeline is a filesystem contract: hooks read task state from
`{CLAUDE_CONFIG_DIR}/tasks/{team}/{id}.json` and append journal events to
`{CLAUDE_CONFIG_DIR}/pact-sessions/{slug}/{session}/session-journal.jsonl`. The
bridge now supplies both halves:

- **Task mirror.** Every shared-board revision is written through to the mirrored
  task file (`.tmp` + rename, mode `0700`/`0600`), preserving the bridge-owned
  `metadata` object verbatim across board rewrites. A deleted revision removes the
  file. The file, not a second table, is the transition ledger used to emit
  `TaskCompleted` once per observed transition; a crash between the claim and the emit is
  reconciled at the next lead activation rather than claimed as exactly-once. The mirror
  is also a two-writer file: vendored gates rewrite it whole (`task_claim_gate`,
  `task_lifecycle_gate`), which can drop an interleaved update and recreates the file
  under the hook process umask. That window was closed by PR #22 (G-33, board-SSOT merge-on-write: the writer re-reads, board fields win, hook-added metadata survives via the prior-snapshot rule, and the file modes are restored).
- **Metadata channel.** `pact_task_metadata` merges the metadata the host board
  cannot carry, and the mirror is what the vendored readers open. The bridge projects only installed-authoritative task arguments, leaving raw host
  arguments untouched. Installed `team_task_create` creates an unowned pending task and
  copies only its own `subject`, `description`, `blocked_by`, `write_scopes`; only an actual
  array `blocked_by` derives `addBlockedBy`. Installed `team_task_update` copies only its
  installed fields `task_id`, `expected_revision`, `action`, `subject`, `description`,
  `blocked_by`, `write_scopes`; `taskId` derives only from a string `task_id`, status only
  from the actual string `action` (`claim`→`in_progress`, `complete`→`completed`,
  `reopen`→`pending`, `delete`→`deleted`), `addBlockedBy` only from `blocked_by` on
  `set_dependencies`, and `owner` only from `owner` on `reassign`. Forged raw `status`,
  `taskId`, `addBlockedBy`, `owner` or extra fields cannot spoof a transition or wiring.
  `release`/`reassign` lifecycle status semantics are deliberately unmapped (DECLARED,
  G-41; the only vendored read site keying on the transition is
  `task_lifecycle_gate.py:3110-3136`). Installed `pact_task_metadata` is metadata-only:
  it copies `task_id`, `metadata`, `replace`, derives `taskId` only from a string
  `task_id`, and never writes owner, status or blocker fields. These projections sync
  the task mirror the vendored gates read and are exercised end to end by the real gate
  (G-36); legacy synthetic task shapes are compatibility fixtures, not installed-host
  evidence. The vendored advisory that suggests `addBlocks=[…]` has no DSH
  spelling: the platform equivalent is to set the dependent task's `blocked_by` before
  reassigning the teachback task, and the mirror's derived `blocks` then satisfies the gate.
  A handoff stored after the task already completed still dispatches, and a
  revised handoff dispatches again, so completion cannot race a HANDOFF away. Attribution
  is PACT-parity: one team is one trust domain, so the bridge does not add per-task write
  authorization beyond what a Claude Code teammate already has. Concretely, any team member
  can write or delete any team task's `handoff` through `pact_task_metadata`, the journal's
  `agent` field follows the TASK OWNER rather than the writer, and the revised-handoff rule
  lets a teammate produce repeated `agent_handoff` rows for one completed task.
- **Harvest root.** DSH spawned agent shells without `CLAUDE_CONFIG_DIR` while hook
  children received it, so the harvest resolved a session directory that did not
  exist and read zero events. The bridge exports its state root into the host
  process environment at activation, and a test proves the real vendored resolver
  finds the seeded session directory from a child process.

With those three links in place the chain runs end to end: a teammate's HANDOFF
lands in the mirrored task file, the completion appends one `agent_handoff` event
to the lead's journal, the secretary's harvest saves it to pact-memory, and
wrap-up's consolidation emits `session_consolidated` and propagates Working Memory.

`pact doctor` also reports a `task_mirror` block: the mirror root and each team
directory must be real directories — absent is normal, a symlink or a
non-directory is an error (`_task_mirror_report`, G-49).

**Project-memory write guard.** A lead's `session.start` write through the bridge
is ownership-guarded before upstream runs. Foreign-owner liveness is decided by the
journal's final lifecycle event through the guard's own confined, bounded, no-follow
read, but discovery is confined to the canonical shared `<stateRoot>/pact-sessions`
container (a real same-uid non-symlink directory). An untrusted metadata `sessionDir`
is only a validated hint mapped into that container; the guard reads allowlisted
relative components and never follows the hinted leaf. Bounded sorted cross-slug
discovery (4096 total entries) requires a unique identity match: ambiguous matches,
unsafe or unreadable entries, confinement refusal, a symlink or non-regular journal
leaf, an unreadable or oversized journal, PID reuse or unresolved identity are
unknown and preserved, never inferred dead from age or mtime. A confinement refusal
or unreadable journal preserves the owner even under PID ESRCH. A readable final
`session_end` with matching identity proves ended; definite dead PID without a
settled end follows the guarded ordering; an alive PID with readable final
`session_start` (including a resumed start after an older end) is live. The trusted
project root and document base are derived independently from `trustedCwd`,
`projectDir` and the real on-disk `.git` layout (normal checkout or subdirectory,
linked-worktree gitfile/admin/commondir/back-pointer checks). The project slug
and canonical baseline location are derived independently with the same
replacement rule as the pinned vendor derivation; resolver RPC path and baseline
claims are assertions checked against that independently derived scope, never
authority over it. Forged claims cannot overwrite document artifacts or the
baseline, and malformed, exotic or symlink pointer layouts and mismatches fail
closed. The guard recomputes its baseline on every write
from the final merged document (path, base, content hash, ownership, count and state);
it preserves unrelated prior keys but never carries forward a stale prior count or
state. Baseline pin classification has pinned-parser parity: markers and prose `###`
headings inside the uniquely located Pinned Context section are counted, returning
`found` with a count or honest `no_markers`/`not_found`; bullet rows and fenced
headings are not pins. Ownership-lock acquisition canonicalizes the target first:
an existing target must be a real regular non-symlink file resolved through its
physical path; an absent target requires a real owned existing ancestor plus plain
safe missing tail components; symlink (including dangling), non-regular and
unresolvable targets fail closed with `LOCK_UNSAFE` before any artifacts. Alias and
canonical spellings share one canonical lock key and exact stored-target comparison.
Mixed-version legacy alias-hash locks are not followed or double-locked; an old
alias-owned lock may remain. Acquisition uses a private 0700 state directory and
same-directory 0600 `O_EXCL|O_NOFOLLOW` temp file, fsync and atomic link publication.
Valid records require token/PID/start/target identity; malformed or wrong-target locks
are preserved, dead PID and reused PID are distinguished using stored process-start
identity, and reclaim is serialized under a separate exclusive guard. Multi-process
guard tests use real separate child processes synchronized by causal handshake
barriers with injected liveness/time seams, not wall-clock race assumptions.
Disclosed lock residual (O2): orphaned-reclaim recovery fails closed — when a stale
`.reclaim` marker cannot be resolved, the dead owner's lock is preserved and never
stolen; recovery is not race-free. An unresolved reclaim guard returns a
`LOCK_TIMEOUT` diagnostic with `kind: reclaim_guard_present`,
`automaticRecovery: false`, a bounded single-line (at most 1024 characters)
manual-recovery instruction to verify no active reclaimer, remove the leftover
guard and retry, and an explicit statement that the adapter did not automatically
remove or recover the lock or guard. The adapter never automatically deletes a
guard to break the deadlock. When the guard is unavailable
(`PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE`), the ownership-mutating lead
`session.start` hook is skipped without changing project memory and the
original fail-closed code and reason are preserved. Round-19 hardens the Python resolver's pinned-baseline confinement for this same
project-memory boundary. `_confined_baseline_path` requires a normalized lexical
strict-descendant check of `baselinePath` under raw request `stateRoot` and a canonical
`resolve(strict=False)` strict-descendant check under the canonical state root; only
after both pass does it return the canonical resolved `baselinePath`. A symlink-alias
`stateRoot` is accepted while raw `request.stateRoot` echo and pinned `sessionDir`
spelling and target are preserved. Equality or escape in either check, or
canonicalization `OSError`, `RuntimeError` or `ValueError`, raises typed
`ERROR_MISMATCH` `resolver_mismatch` before any `baselinePath` is returned. These are
point-in-time checks, not `openat2`, TOCTOU-free, existence or creation guarantees, and
no other resolver paths are refactored. Real guard tests assert the canonical physical
baseline location under `fs.realpathSync(stateRoot)` while retaining the raw request
echo.

Historical Round-20 record, superseded by Round-21 and later rounds and retained for provenance only: at
that earlier freeze Round-20 corrected two further landed product seams with no
installed-host patch and no gate verdict or promotion change. For project-memory
pinned-baseline confinement, after normalized lexical strict-descendant checks and
before lenient canonical resolve(strict=False), the resolver then probed each operand
with os.path.realpath(strict=True) solely to detect an OS-reported symlink loop (ELOOP).
A loop while resolving raw stateRoot or baselinePath or its parent components failed as
typed ERROR_MISMATCH resolver_mismatch with no baselinePath returned. The exact
state-root message was `cannot canonicalise state root: symlink loop detected while
resolving state root`; the exact baseline message was `cannot canonicalise pinned
baseline path: symlink loop detected while resolving baseline or its parent components`.
State-root loop rejection ran before the public stateRoot availability isdir gate. At
Round-20 a cyclic pinned session-directory derivation RuntimeError containing a symlink
loop mapped to the baseline loop mismatch while other RuntimeErrors kept their distinct
pinned-derivation diagnostic; Round-21 superseded that session-leaf classification with the dedicated typed session-directory message and operand probing; Round-22 retains that behavior and records F-ARCH-R21-01 as verified not a defect.
Non-loop OSError, RuntimeError or ValueError retained the canonicalization mismatch,
real symlink aliases of stateRoot and contained leaf symlinks to existing targets
remained accepted where the existing checks allowed them, raw request echoes and pinned
sessionDir spelling remained untouched, and the error payload kept the same pathless
typed mismatch keys with no baselinePath and no mutation. Those checks were
point-in-time only, added no pinned directory handle or openat2 and made no TOCTOU-free,
existence or creation guarantee; other resolver paths were not refactored. For adapter
state publication, an existing directory or other non-regular leaf was rejected in
preflight and the second check as described above with no chmod of an existing file and
cleanup of only the owned temporary, while at rename only a native EISDIR error mapped
to typed STATE_PATH_UNSAFE preserving its original cause; other errnos were rethrown
identically and neither broad errno guessing nor prevention or rollback of same-UID
substitution was claimed. Round-20 changed no parity verdict or promotion status; only
final emitted and audited Round-20 receipts at that earlier freeze established its
then-current measured counts, and that authority statement and its receipts are historical only and superseded by Round-21 and later rounds. The earlier Round-19 statements above and this Round-20 record describe superseded authority; current proof is only the final official emitted-and-audited Round-24 evidence on the exact frozen Round-24 source tree.

Historical Round-22 record, accepted at that earlier freeze and retained for provenance
only: its product behavior remains landed, while its inaccurate universal description of
all new resolver tests is withdrawn and corrected by the Round-23 paragraph below.
Round-22 retains Round-21's dedicated cyclic pinned-session-leaf rejection and records
architectural concern F-ARCH-R21-01 as verified not a defect, with no production
resolver change. The pinned PACT v4.9.5 session-directory derivation sanitizes every
character outside [A-Za-z0-9_-] to underscore, including dots; a raw public session id
claude-md-baseline.json therefore maps to the distinct underscore leaf
claude-md-baseline_json and cannot name the dotted baseline leaf
claude-md-baseline.json. A cycle at the actual dotted baseline with a reserved-looking
raw id truthfully reports the baseline message; a cycle at the actual sanitized
underscore session leaf reports the dedicated message cannot canonicalise pinned session
directory: symlink loop detected while resolving the pinned session directory, even when
the raw id contains dots. New Round-22 tests cover cyclic dotted baseline self and
multi-step cases with a reserved-looking raw id, cyclic sanitized underscore
session-leaf self and multi-step cases with that raw dotted id, and valid baseline
resolution with the session id landing at its distinct sanitized leaf. The cyclic
negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no
baselinePath and no tree or state mutation. The separate valid non-cyclic
baseline-resolution case returns status ok and ok true with baselinePath present at the
resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct
sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized
leaf and leaves the tree and state unchanged. Earlier R21 behavior remains landed:
baseline/parent and state-root cyclic messages are retained; RuntimeError classification
probes operands rather than matching exception text, keeps a distinct generic
pinned-derivation diagnostic for non-loop or unattributable failures, and reads metadata
only point-in-time without openat2, pinned handles or path-absence guarantees. This Round-22 product behavior remains landed; the Round-23 paragraphs below govern its test description and official proof authority. The separate Round-23 S1 product fix addresses the JavaScript pin-state classifier with the bounded type-1 HTML scope stated below.

Historical Round-23 record, superseded by Round-24 and retained for provenance only: Round-23 comprised two changes on the same tracked source: first, correction of the inaccurate Round-22 pinned-session resolver documentation truth; second, the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. The pinned-session resolver tests were always correct; the earlier Round-22 universal statement that all new resolver tests were pathless typed errors is withdrawn. Round-23 did not change receipts-production behavior or installed-host code, patched no installed host, and changed no gate verdict, parity verdict or promotion. Round-22 product behavior and the F-ARCH-R21-01 verified-not-defect record remain landed and continue to govern socket-parent and pinned-session-leaf classification.

The cyclic negative resolver cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged.

The S1 product defect was in adapters/dsh/lib/project-memory-guard.js: JS bestEffortPinState matched HTML type-1 block tokens with ECMAScript /iu rather than following the pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds. Counterexamples measured against that pinned oracle include the opening <scrİpt> (U+0130), which drove pinned pin-state found with count 2 while the old JS classifier returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. The Round-23 S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 start and end recognition for the four tokens script, pre, style and textarea in adapters/dsh/lib/project-memory-guard.js, replacing /iu with explicit flag-free character classes built from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and the internal helper also encodes k/K with U+212A although the four type-1 tokens do not use k. The generic helper and tokens list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. The fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured type-1 HTML token literals.

Round-23 JS tests are added only in adapters/dsh/test/project_memory_guard.test.js. The existing pinned-oracle differential is extended with 10 named Unicode type-1 cases. A type-1 token matrix covers 228 documents: 60 distinct positive variants plus 168 negative fold controls, each with fixed independently derived verdicts cross-checked against the real pinned Python oracle. A deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases, verified against the real pinned oracle. As dated, scoped pre-freeze owner and lead candidate observations only, the owning product owner reported the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green. These are not official Round-23 evidence, receipt predicates, eligibility or final frozen-suite results. No official Round-23 receipt count or hash is claimed here.

At that earlier Round-23 freeze, proof authority was only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree. Dated owner candidate observations were not official evidence and established no measured count or eligibility; only final emitted and audited Round-23 receipts at the exact frozen Round-23 source tree established that freeze's measured counts.

Current proof authority is only the final official emitted-and-audited Round-24 receipts on the exact frozen Round-24 source tree; no final Round-24 measured count or eligibility is anticipated here.

Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion. Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token; the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged. F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict. Other landed corrections are bounded: boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate; task-mirror hook additions preserve an own metadata key named __proto__ as an own data property; HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup; foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve; project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries; mergeOwnership accepts only an exact validated canonical foreign block before splice. These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees. Only the final official emitted-and-audited Round-24 receipts on the exact frozen Round-24 source tree establish current measured counts or eligibility; no final Round-24 count, fingerprint or receipt hash is anticipated here. As dated, scoped pre-freeze candidate observations only, the lead accepted the frozen product candidate at uncommitted baseline b4d3c9a: the owning implementers reported Node 535 tests, 535 passed, 0 failed, 0 skipped, exit 0 for the hermetic js-bridge suite (31230.54 ms) and a separate state-security hermetic --test-concurrency=1 run passed with duration 103825.486 ms; focused JavaScript runs passed 135/135 and guard-plus-integration 46/46 (guard 31, integration 15). Those are dated scoped candidate results, not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count; lead final full hermetic suites run after docs freeze/commit, and official evidence is emitted and audited on the final frozen tree. No Python product or test logic changed in this round. Measured candidate source hashes are tools.js 9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059, worker.js a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059, tasks.js 2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5, index.js 9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0 and project-memory-guard.js 96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff. The JS worker startup repair covers the warm-spawn hardening only: a typed stable WorkerSpawnError, immediate permanent child error listener, startup race waking on error or exit without unhandled rejection, cleared owned state, bounded timeout/cleanup and working repaired retry; post-warm errors are logged without discarding a healthy child. PB-2, Python warm SIGTERM SystemExit, is a pre-existing defect left untouched and out of scope in Round-24: it is not fixed, not closed_fixed and no verdict is upgraded. Process-key verification is POSIX darwin/linux/freebsd only; real ps lstart has one-second coarse resolution and a same-second PID recycle can match and fail safe as live/preserve, never as unsafe takeover. reconcile.js is unchanged; G-69 liveness reuse suppresses only optional reconciliation and grants no ownership, so no fix to reconciled PID identity is claimed. The managed-block guard matches the pinned locator for common ABSENT and canonical FOUND cases and is intentionally more conservative in three tested classes: a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries; it does not claim exhaustive equivalence beyond tested classifications. mergeOwnership rejects leading/trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice. The surgical tracked .gitattributes rules cover 153 immutable historical artifact whitespace findings without changing archived bytes; the excluded closure markdown's blank line at EOF remains its author's correction, and no final clean triple-dot diff-check or official closure result is claimed here.

See
`adapters/dsh/lib/project-memory-guard.js` and
`adapters/dsh/test/project_memory_guard.test.js`.

## Enforcement mode

```yaml
- id: pact-dsh
  config:
    mode: shadow        # off | shadow | enforce
    enforceGates:
      - merge_guard_pre
      - git_commit_check
    gates:              # per-gate override; edited by `pact mode`
      worktree_guard: enforce
      bootstrap_gate: off
```

In `shadow` every gate runs and journals, but only the gates that `enforceGates`
names act. Resolution per gate: an explicit `gates[id]` wins; otherwise under a
shadow global mode `enforceGates` membership selects enforce-or-shadow; under
`enforce` every gate acts unless its `gates[id]` says `shadow`/`off`; under `off`
nothing acts. `off` means the bridge drops that gate's directives at every render
sink (the hook still runs — the contract cannot skip one registration), so such a
gate's non-directive side effects still happen; the matrix records them. Vendor
`PACT_*` mode knobs compose as an AND constraint with the table and are recorded
in the activation record.

Both default enforced gates have `parity: proven` in the
[gate matrix](conformance/gate-matrix.json). `git_commit_check` reads
`tool_input.command`, which DSH supplies under the identical key; no mapping sits
between that gate and its input. `merge_guard_pre` reads the same key but its
proven parity also rests on a one-use approval lifecycle that ends in
`merge_guard_post`, not on key identity alone. Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested `AskUserQuestion` input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result and native-recipient projections, whole-bundle `AskUserQuestion` identity fail-closed handling and global offered-label collision protection, Round-8 hook-facing `AskUserQuestion` consent-projection corrections and deterministic refusal of overlong worker `AF_UNIX` socket paths, together with Round-7 repeated-EOF refusal and fail-closed handling, native `pwsh` result normalization and answer-projection changes, the Round-6 external installed-host re-baseline from rc.3 to rc.4 without a patch from this worktree, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes, remain landed behavior. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. The Round-13 test-only evidence-fixture startup-readiness robustness corrections, with no product, receipts/runtime-production or behavior change, changed the tracked source and, together with the landed corrections above, invalidated earlier official receipts and bindings. Current proof is the final official Round-24 `EV-RUNTIME-F01-ARMS` receipt only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, `comparison.result: match`, all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current proof. The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, The Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, Round-8 official, Round-7 official, Round-6 official, Round-5 staged (never official) and Round-4/older receipts are superseded historical evidence and cannot retain eligibility. Round-12 root-anchor verification, fail-closed reporting and candidate-inventory corrections, together with retained Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, have owned runtime-supervisor unit and real-worker-handshake witnesses, retained alongside Round-10 nested-consent, raw-answer identity and process-supervision corrections and the Round-9 task/recipient and whole-bundle protections; none adds a dedicated task-result/pwsh/custom-answer arm or a runtime-witness arm to this deterministic emitted arm/predicate list. Round 13 changed only owned evidence-test fixture startup readiness and wall-clock tolerances, with no product or runtime-production behavior change, and adds no runtime predicate or arm to that deterministic emitted contract. Round-17c/d refines the Round-17 receipt report classification, origin-gate and task/atomic-path corrections without patching the installed host or adding a runtime-witness arm or predicate. It shares across JavaScript and Python the raw policy admission rule for a present turn_stop gate: at most 200 Unicode code points with at least one code point outside the 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank; host trim or strip is not the contract; the raw validated gate drives policy and provenance while separate diagnostic sanitization may omit control characters from rendered attribution. Block and refusal selection is enforced-first: post-execute selects the first visible enforced block even after earlier shadow or off blocks and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced. At agent/turn-stopping, a validated turn_stop is first handled by its own origin gate independently of any block directives: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately suppressing steering regardless of whether any enforced block exists, using the stop directive sanitized attribution hook and gate and bounded reason rather than any block; a shadow origin always logs turn_stop_requested with shadowed:true and hostAlreadyStopping:true then continues regardless of any enforced block without suppressing that block steering; off is silent and continues; missing or null origin logs turn_stop_unattributed with gate:null and continues. A legacy, off or unattributed stop does not itself suppress later block policy. Only after those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off entry and that block alone steers using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers. The same block branch applies when no turn_stop is present. The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. The D7 runtime receipt retains its 209 predicates. The fresh controlled rc4 F05 boundary probe exercises 14 checks and the Round-24 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof. Earlier Round-17 initially centralized report classification with accurate ownership-proof propagation, added validated optional origin-gate attribution and per-origin policy for v2 turn_stop, bounded task ids and dependency references, compacted overlong atomic temporary names fail-closed, and tightened fresh D7/F05 validator gates without changing the deterministic runtime-witness contract. Round 16 hardened receipt interruption lifecycles and accurate owned-group proof propagation in owned evidence tooling, and separately hardened adapter-support forge-readiness persistence and task-mirror path handling; it added no installed-host adapter runtime or runtime-witness behavior and no runtime predicate or arm. Round 15 changed receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retained identity-anchored non-reaping supervision and added no installed-host adapter or runtime behavior, no runtime predicate or arm. As dated, scoped development observations only, the js-bridge owner reported the Round-9 full Node adapter candidate at 482/482 and the runtime-witness owner reported the Round-11 owned runtime test module at 39 passed in 36.66s with one third-party warning, while the Round-12 candidate adds four owned runtime-supervision tests for 43 in that module; no fresh complete Round-12 passing count is claimed here and neither observation is official evidence. The earlier Round-13 test-only correction had a dated evidence-core owner report of the owned evidence suite at 39 passed in 96 seconds and six CPU-saturation stress iterations returning zero; no fresh complete Round-13 passing count was claimed there. The earlier Round-14 receipt-supervision hardening had a dated evidence-core owner report of the owned evidence module at 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning, and targeted ownership tests passing across three CPU-stress runs. These were dated, scoped development observations only; no fresh complete Round-14 passing count was claimed there and those owner reports were neither official evidence nor receipt predicates. The earlier Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure hardening had a dated evidence-core owner report of the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and a dated lead report of an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning. Those were scoped development observations only; no fresh complete Round-15 passing count was claimed there and those owner reports were neither official evidence nor receipt predicates. The earlier Round 16 record-only interruption lifecycle, accurate ownership-proof reporting and separate forge-readiness/task-mirror adapter-support hardening had a dated evidence-core owner report of the owned evidence suite at 97 passed in 98.97 seconds with one third-party warning, and a dated lead precommit report of the Node suite at 496 passed; that report followed an accepted test-only fixture timing and cleanup correction that added four collected tests and changed no production receipt behavior. Those were scoped development observations only; no fresh complete Round-16 passing count was claimed there and those owner reports were neither official evidence nor receipt predicates. Earlier Round-17 receipt report authority, optional origin-gate attribution, canonical task/atomic-path bounds and fresh D7/F05 validator hardening was reported by the evidence-core owner as the candidate owned evidence suite at 129 passed in 106.03 seconds with one third-party warning; that report is a dated, scoped observation of that earlier candidate only. For Round-19, the js-bridge owner reported the full hermetic Node adapter candidate at 513 passed and 0 failed, and the runtime-witness owner reported focused Python project-memory resolver tests at 17 passed, adjacent resolver/worker suites at 86 passed with one existing third-party warning, targeted tool normalization/catalog/worker tests at 95 passed, and project-memory guard tests at 26 passed. Those are dated, scoped owner candidate observations only, not official evidence or receipt predicates. For Round-20, dated scoped owner and lead candidate observations reported the owning Python project-memory resolver tests at 24 passed with one warning in 3.35s on Python 3.14.6 and 24 passed in 4.58s on Python 3.12.7; the owner reported relevant six Python files at 93 passed on Python 3.14 and a direct real symlink-loop witness on Python 3.13.14 (Python 3.13 had no pytest module). For adapter state confinement, the owner reported with Node v26.13.1 the targeted state_confinement and state_paths candidate at 20 passed, 0 failed, exit 0 in 182.323541ms, the full hermetic Node adapter candidate at 517 passed, 0 failed in 19980.039333ms, both node --check passes, and git diff --check clean. For Round-21, dated scoped candidate observations report the owning product full hermetic Node adapter candidate at 520 passed, 0 failed; the lead's targeted Node worker_private_state candidate at 11 passed; and the Python project-memory resolver candidate at 27 passed on Python 3.14.6 and 27 passed on Python 3.12.7. On Python 3.13.14 where the pytest module was unavailable the disclosed fallback was a direct real symlink-loop witness. For Round-22, dated scoped candidate observations report the owning product full hermetic Node adapter candidate at 522 passed, 0 failed in 18,732.28 ms; the targeted state_paths candidate at 7 passed; the relevant Python group of 13 files on CPython 3.14.6 at 233 passed with one third-party warning in 26.92 seconds; the two owning Python test files on CPython 3.12.7 at 55 passed in 5.28 seconds; and a direct CPython 3.13.14 script at exit 0 reporting DIRECT_313_OK where the pytest module was unavailable, as a disclosed fallback. These are dated, scoped candidate observations only, not official evidence or receipt predicates; The earlier Round-23 truth reconciliation did not assert a fresh complete evidence-suite passing count here; earlier Round-21 and other historical owner reports are neither official evidence nor receipt predicates. The runtime-witness deterministic suite exercises its full emitted arm set: the affirmative
installed terminal arm plus exactly seven uncertain terminal arms — (a) exited
with nonzero `exitCode: 1`, (b) still-running `inferred_idle`, (c) `waitReason:
"timeout"` while running, (d) timeout with exited status `kind: "exited"` and
`exitCode: 0` (non-`session_exit` `waitReason`), (e) exited with non-null signal
`SIGTERM`, (f) explicit input `submit: false`, and (g) contradictory
`waitReason: "session_exit"` with exited running status. Each uncertain arm
carries a success-looking viewport and preserves the wrapped raw DTO and the
active real token. Direct owned tests additionally cover broader negative shapes:
present own `submit: undefined`, `null`, `0`, `1`, `"true"` or `false`,
inherited or non-object submit; missing, extra or mistyped keys; non-plain or
prototype records; nonzero or non-integer exit; non-null signal; wrong kind,
waitReason or status; and non-string viewport or non-boolean `truncated`.
These are the deterministic measures a matching official receipt verifies.

The canonical `Bash` route covers both native `bash` and native `pwsh` shell
results after argument normalization. A strict descriptor-only installed
foreground success DTO for either native tool is normalized to the canonical
`{stdout, stderr, interrupted: false}` shape, so a successful `pwsh` command can
satisfy the pinned `merge_guard_post` lifecycle and retire its token just as a
native `bash` success does. The affirmative nested foreground shape is stopped-free: any own `stopped` property on that rich installed DTO, even a string such as `user` or `tool call aborted` accompanying `exitCode: 0`, is non-affirmative and stays the untouched wrapped raw value, so it never retires a pinned merge token. `terminal_send` instead has its own closed five-field foreground schema, which rejects `stopped` as an unknown key; the other strict descriptor, closed-field, stream and sandbox rules are unchanged. Both require a closed plain foreground DTO with
numeric zero exit, null signal, false timeout/abort flags and strict stream
objects; their sandbox whitelists differ. Native `bash` admits
`mode`, `denied`, `enforcement`, `runnerFailed` and `remote` (when present,
with their installed types), whereas native `pwsh` admits only `mode`,
`denied`, `enforcement` and `runnerFailed` and rejects the extra `remote`
field. The legacy flat compatibility fixture is a closed affirmative native-`bash`-only
shape: a plain own-data record with no own `kind`, keys restricted to `stdout` and
`stderr` strings, `exitCode` a finite number exactly equal to `0`, and optional
own `interrupted` exactly `false`. Missing `interrupted` is allowed and the
normalized success returns `interrupted: false`; any other, unknown or extra key
(including `error`, `isError`, `errorMessage`, `interruption` or `signal`), wrong
type, nonzero or non-finite exit, truthy or nonboolean `interrupted`, accessor,
exotic or proxy value, or native `pwsh` remains the untouched wrapped raw value.
That is a legacy pinned-worker compatibility fixture, not a claim that the
installed host emits that shape. Malformed, mistyped, accessor, exotic, legacy-on-`pwsh`, background,
promoted or uncertain results stay wrapped as raw `{ value }` and keep the token
active; raw native DTOs are never mutated. Terminal commands retain their
separate strict installed rc.4 `terminal_send` foreground contract below.

Raw argument admission is descriptor-only plain JSON: a non-array object with
`Object.prototype` or a `null` prototype may expose only own enumerable
string-key data descriptors. Custom prototypes/classes, symbols, non-enumerable
fields, accessors and proxy/exotic inputs fail closed without invoking getters or
throwing. Malformed raw arguments normalize to `{}` and cannot impersonate an
omitted terminal submit; recognized fields are snapshotted with prototype-named
keys installed as own data properties, without prototype pollution, and raw
native values stay untouched. Installed Bash and terminal result admission is
also descriptor-only plain JSON: inherited, accessor, symbol-keyed,
non-enumerable, exotic-prototype or malformed results never flatten and never
execute a getter, leaving the raw `{ value }` wrapper.

That nested descriptor-only and getter-free snapshot guarantee is scoped to the
structures the hook-facing `AskUserQuestion` projection consumes; it is not a
universal deep clone. `normalizeTaskArguments` still passes nested `blocked_by` and
`write_scopes` arrays by reference, and shallow snapshots retain other nested
references.

The Round-9 task-result projection, retained through Round-24, keeps hook-facing `TaskCreate` truthful without shadowing `TaskUpdate` disk fallback. Only a strict descriptor-only plain closed installed flat `team_task_create` task view projects fresh as `{task: {...}}`: own nonempty-after-trim string `id`; safe integer `revision >= 0`; string `subject` and `description`; `status` one of `pending`, `in_progress`, `completed` or `deleted`; strict plain string arrays `blockedBy`, `writeScopes` and `writeScopeWarnings`; boolean `ready`; and optional string `owner` only. Missing, extra, unknown, mistyped, accessor, exotic or non-plain shapes remain wrapped as `{value}`. No metadata, timestamps, `updatedFields` or `statusChange` is invented. `TaskUpdate` is deliberately not projected and remains the honest raw `{value}` wrapper, so pinned `task_lifecycle_gate` still reads stored disk metadata: real pinned-worker tests show a valid `team_task_create` journals `task_created` and lifecycle allows, malformed results fabricate no `task_created`, and real `team_task_update` injects the missing-handoff advisory from disk metadata and preserves `agent_handoff` metadata.

Native recipient normalization is separate and hook-facing only. `SendMessage` from native `send_message` snapshots descriptor-only plain raw args, deletes any forged raw `to`, then only for a nonblank string native `agent` adopts that exact string as hook-facing `to`. `TaskStop` from native `stop_agent` deletes forged raw `task_id` and `shell_id`, then for a nonblank native `agent` adopts its trimmed identity as hook-facing `task_id`. Native `agent`, message and other fields and model-facing values remain untouched; malformed raw args become `{}` without a forged recipient and a blank native agent projects none. Real pinned pre-execute acceptance-stall tests see projected recipients while the gate stays shadow and ineligible; these tests add no runtime-witness arm.

The hook-facing `AskUserQuestion` approval projection is part of the merge lifecycle; the pinned hook sees a fresh hook-facing projection and dict keyed by question text, while native/model-facing args and result remain untouched. Round-10 strengthens the Round-9 whole-bundle validation and descriptor-only input handling. The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: `questions`, each question's optional `options` array and each option record, `answers`, each raw answer record and each optional raw `selected` array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with `options` snapshotted and `multiSelect` projected), while raw-answer fields beyond `id`, `selected` and `custom` are ignored for projection. Any failure returns the whole original result as `{value}`, with no partial dictionary, mint or consumption. That scoped guarantee applies only to these consumed `AskUserQuestion` structures; it is not a universal deep clone, and `normalizeTaskArguments` still passes nested `blocked_by` and `write_scopes` arrays by reference while shallow snapshots retain other nested references.

`questions` and `answers` must both be nonempty plain arrays and every question must be a strict descriptor-only plain record with own nonempty string `id` and own nonempty string `question` text. Any malformed, non-plain or empty identity anywhere, or any duplicate `id` or duplicate exact question text anywhere in the bundle including unanswered or skipped entries, makes the whole projection return raw `{value}` with no partial dict, mint or consumption. Each raw answer must also be a strict plain record with an own nonempty string `id`; any malformed answer record, missing, blank, non-string, duplicate or unknown answer `id` fails the whole bundle closed to raw `{value}`, never a partial mapping or fallback to the first duplicate. Only after that whole-bundle question and answer identity preflight are answers matched to unique question identities.

Among own plain-data descriptor mode fields on those snapshotted strict plain records, only both `multi_select` and `multiSelect` absent or literal boolean false is proven single-select; any true, nonboolean/null/number/string, conflicting value or malformed/non-plain mode record fails closed to hook-facing `multiSelect: true`. Valid installed snake_case true/false projects camelCase true/false without mutating native records. Offered string option labels from all plain projected questions, answered or unanswered, form one global offered-label union for collision protection, so tagged output for one question never becomes raw exact-label consent for another. Raw `selected` is read once from its strict array snapshot and retains only truthy strings; an explicitly present `selected` that is not a strict plain array fails the whole bundle closed. Nonblank string `custom` is preserved verbatim including surrounding whitespace; absent, non-string or whitespace-only custom is absent; an answer with neither retained selections nor nonblank custom is skipped.

Without custom, raw selected-only becomes an ordinary clicked offered label only when that answered question is proven single-select, has no duplicate offered string labels and the raw `selected` snapshot has exactly one nonempty string. An exact offered label wins; otherwise it is restored only if exactly one offered label strips to the submitted string under installed rc.4's Recommended-suffix regex `/\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i`. Zero or multiple normalized matches are tagged; duplicate offered labels never raw-click. Every other selected-bearing answer, including multi-select even with one clicked label, multi-element/mixed/trailing-empty or malformed selected, unoffered or ambiguous labels and duplicate-label questions, is tagged. Tagged selected-only uses `[PACT selected] ` plus retained selections joined with `, `; custom-only uses `[PACT custom answer] ` plus raw custom text; mixed uses `[PACT selected] ` plus `selected.join(', ')`, then `; [PACT custom answer] `, then raw custom text. If a tagged or custom base equals any label in the global offered union, append ` [collision N]` for the smallest integer `N` starting at 2 that avoids the whole global union. Tagged answers never equal an offered label and selected-bearing answers are never omitted; pinned mismatch refusal neither mints nor consumes.

An ordinary proven single-select click on an exact offered label, or an unambiguous Recommended restoration to the original offered label, can mint, and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint. Real pinned `merge_guard_post` and real pinned-worker tests confirm these behaviors, including duplicate/malformed identity bundles returning raw and minting nothing, safe distinct controls, global-union collision protection, and Round-10 nested accessor/proxy/exotic-array and raw-answer identity failures that return raw without invoking getters, minting or consuming. These are hook-facing tests, not live UI clicks or a claim that the installed host emits those malformed shapes. Dict keys including prototype-named question text are own enumerable data properties with no prototype pollution.

`promotion.eligible` in `gates.py` is declarative static metadata. The row keeps its actual default enforced/proven mode. Its human-maintained static `eligible: true` declaration is justified only when the final official emitted-and-audited Round-24 `EV-RUNTIME-F01-ARMS` receipt establishes schemaVersion 2, `comparison.result: match`, all emitted predicates true, the full emitted arm matrix matched and binding to the exact frozen Round-24 source tree. The stored declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it. This is not an executable runtime rollback: stale evidence never rewrites live gate behavior. Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by `audit_receipts`. The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads `gate-matrix.json` or checks per-receipt gate coverage or promotion eligibility. `gates.py` checks static parity/blocker consistency only, not measured evidence coverage. Audit success therefore says nothing about whether `eligible: true` is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify `eligible: true`. Owned tests, local counts or superseded receipts are not that receipt.

Every other refusing gate remains `shadow` and promotion-ineligible for the
reason recorded per row; a matching deterministic runtime receipt does not
promote a gate whose host control channel is an external limit.

### Background-job projection at turn stopping (F-04, Round 3)

Pinned turn-stopping consumes derived `background_tasks` entries, so the adapter projects
only installed rc.4 background-job producer kinds through `hookFacingJobKind`: `bash`,
`pwsh` and `pty-send` map to hook-facing type `shell`; `workflow` maps to `workflow`.
Round 3 adds `hookFacingJobStatus(kind, status)`: for those installed mapped kinds only,
an observed `stopping` status projects to hook-facing `running`. Terminal statuses stay
excluded; other and unknown statuses and genuine upstream or unknown kinds pass through
verbatim. Raw host/service/job arguments and raw `JobView` values remain untouched; a
genuine upstream `shell` with raw `stopping` stays raw and is uncounted. For lead
turn-stopping steering, mapped `bash`/`pwsh`/`pty-send` jobs (including installed
`stopping` projected to `running`) and genuine upstream `shell` jobs only in exact raw
`running` state are countable owned active work. A running lead-owned `workflow` remains
type `workflow` and does **not** trigger a lead steering decision (it yields no steer).
Unknown raw kinds and statuses are observable but uncounted. The teammate-role
own-process set is broader and includes workflow; that is a different role/path, is not
exercised here, and is not a claim that workflow triggers lead steer. Controlled
installed-shaped witnesses and real pinned-worker controls cover the four type mappings,
the installed `stopping`→`running` projection, real pinned guard refusal/steer once for
mapped `bash`/`pwsh`/`pty-send`, and negative controls for workflow, upstream `shell`, unknown
kinds/statuses and terminal jobs. Live installed-host jobs and live LLM steering remain
UNOBSERVED external limits; no parity claim is made for them. Missing, throwing or rejecting job services emit only structured operator/developer `deps.logger.warn` diagnostics (`JOBS_SERVICE_UNAVAILABLE`); job entries remain null and `background_tasks` is simply omitted, never fabricated absence and never a user/model-visible message. No notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. The earlier expectation that these services remain visible to the user or model is not retroactively weakened but is honestly UNMET as delivered: installed DSH provides no safe non-waking idle warning channel, so this stronger visibility requirement is recorded as an unmet external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair; it changes no verdict, parity or promotion. Current boundary evidence is the final official emitted-and-audited Round-24 `EV-BOUND-F04` receipt only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, `comparison.result: match`, all 32 emitted predicates true and bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current boundary. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested `AskUserQuestion` input snapshots and strict raw-answer identity validation with owned process-group supervision scope, Round-9 task lifecycle result and native-recipient projection corrections, whole-bundle `AskUserQuestion` duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing consent-projection corrections and overlong worker socket-path refusal, Round-7 parser, native `pwsh` normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, The Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official and Round-2 receipts are superseded historical evidence and cannot retain eligibility. A matching receipt confirms the controlled
installed-shaped and real pinned-worker behavior above; live installed-host jobs
and LLM steering remain external UNOBSERVED limits.
### Protocol envelopes, turn-stop validation and bounds

The adapter protocol boundary validates every harness response against the full
versioned envelope contract before any consumer acts: envelope and metadata own
keys and types, per-kind allowed/required directive fields and enums, version and
required-capability authorization, non-empty strings, `continue: false`,
`stop_reason` length and at most one `turn_stop`. An invalid envelope contributes
no directive at all: no embedded deny, ask, block, steer, inject, notify, compact,
hook error or turn stop is enforced, rendered or used. The boundary logs a
bounded structured `ENVELOPE_REJECTED` warning. At prevent-before-doing
boundaries (`tools/pre-execute` and `agent/pre-step`), when any gate is enforced,
it returns an adapter-authored strict v1 deny with rule `pact-harness` and a
reason beginning `ENVELOPE_REJECTED: the harness returned an invalid protocol
envelope (`, stating that no embedded directive was trusted. Observe and post-hoc
consumers receive only a valid empty v1 envelope. Under shadow the invalid
response still contributes nothing, but the adapter manufactures no deny of its
own. Infrastructure evaluation errors retain their existing typed fail-closed
behavior.

Envelope v2 permits at most one typed `turn_stop` directive per envelope;
construction and decoding reject a second stop. Its `stop_reason` is bounded to
2000 Unicode code points in both Python and JavaScript, not 2000 UTF-16 code
units: JavaScript iterates code points (`Array.from`) for length, validation and
code-point-safe truncation, never splitting an astral character, and Python
`len` counts code points. Directive validation accepts an authored `stop_reason`
of up to 2000 code points. Decoder sanitization reserves its visible truncation
marker inside the same wire budget: up to 1952 code points pass unchanged, while
a longer reason becomes its first 1952 code points plus the marker, exactly 2000
code points and never splitting an astral character. An emitted `stop_reason`
is therefore always valid and at most 2000 code points. Bounded advisory and
diagnostic text follows the same code-point-safe rule. When several hooks emit
stops, the fold preserves one additive slot in hook order and keeps the first
authored reason in decoded hook order. Authored provenance comes from the raw
payload: a non-empty string that survives sanitization counts as authored even if
its text literally equals the fixed fallback. Missing, non-string or
sanitized-empty reasons get the generated fallback for that hook; a later
hook's authored reason fills the slot only when no earlier hook authored one,
and the fallback is used only when no hook authored any reason.

Round 17 adds an optional additive `gate` to the v2 `turn_stop` directive naming
the hook that authored the stop. Absence or null on legacy wire remains
schema-valid and unattributed: it carries no authority, guidance or steering
suppression. Round-17c/d makes the gate admission rule a shared raw policy contract. A present gate
must be a string of at most 200 Unicode code points (TURN_STOP_GATE_MAX_CHARS) with at
least one code point outside the shared 30-code-point blank set: U+0009 through U+000D,
U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029,
U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank and host trim or strip is not the
contract. The raw validated gate is preserved unchanged for policy and provenance;
separate diagnostic rendering sanitization may omit control characters from the rendered
attribution or guidance even though those raw code points still drive admission and
policy selection. An absent or null gate remains legacy unattributed as before. The
adapter's turnStopOf still returns only continue:false, stopReason and gate string-or-
null; turnStopAttribution uses only the validated stop directive's own gate, never
meta.hook, deny or block rule or gate, fallback metadata, or stop text. The mirrored
Python contract exposes the same 30-code-point set and admits a present raw nonblank
gate of at most 200 code points; the decoder stamps the actual emitting hook including
generated missing-reason fallback; the fold preserves the first authored winner and a
later authored stop replacing an earlier fallback carries its own gate. Version-1 wire
bytes remain unchanged and cannot carry turn_stop; older strict readers reject the
additive field so version skew fails closed without a new handshake.

The turn_stop origin policy is evaluated independently of block selection. At
tools/pre-execute, the raw validated gate selects origin policy and is preserved for
provenance while emitted log fields are sanitized, bounded renderings rather than raw
values. An enforce origin appends bounded visible guidance once only to an existing
enforced deny and logs turn_stop_requested with shadowed:false carrying sanitized,
bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason,
never the raw gate or necessarily the verbatim actual hook; it never fabricates a deny
or guidance when no enforced deny exists. Rendering may omit control characters,
normalize line endings, truncate overlong fields or show a pure-control raw gate as
empty without replacing or changing the raw gate used for policy or provenance. A shadow
origin logs turn_stop_requested with shadowed:true and those same rendered attribution
and reason fields as diagnostic only without guidance or altering unrelated enforced
decisions; off is silent and inert; a missing or null origin logs distinct bounded
turn_stop_unattributed with gate:null and rendered attribution hook and sanitized,
bounded reason and gives no guidance or suppression. At agent/turn-stopping, when a
validated turn_stop exists, the adapter first evaluates that stop directive's own origin
gate independently of any block directives. An enforce origin logs turn_stop_requested
with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately
without steering, regardless of whether any enforced block exists; its emitted hook and
gate fields are sanitized, bounded turn_stop attribution renderings and its reason is a
sanitized, bounded stopReason rendering, never raw fields and never from a block; the
raw validated gate still drives origin policy and provenance even when its rendered form
is empty. A shadow origin always logs turn_stop_requested with those same rendered
attribution and reason fields, shadowed:true and hostAlreadyStopping:true, then
continues regardless of any enforced block and does not suppress that block's steering.
Off is silent and continues; missing or null origin logs turn_stop_unattributed with
gate:null and rendered attribution hook and sanitized, bounded reason and continues. A
legacy, off or unattributed stop does not itself suppress later block policy. Only after
those origin decisions, the separate block branch selects the first visible enforced
block even after an earlier shadow or off block; that block alone steers using its own
gate and sanitized, bounded reason unless loop guard or an unavailable or failing sink
prevents it. If no enforced block is visible, a visible shadow block yields only the
existing would-have-refused-turn-end diagnostic and never steers. The same block branch
applies when no turn_stop is present. Post-execute selects the first visible enforced
block even after an earlier shadow or off block and uses the first visible shadow
diagnostic only if none is enforced; pre-step rejects on the first visible enforced deny
and logs a shadow only when none is enforced. The agent/turn-stopping origin log is
either shadowed:true or omits shadowed and never reports shadowed:false, and a block
gate or reason is never the source of an origin log. Existing block, loop and sink
behavior is otherwise preserved.

Fresh D7 acceptance for `acceptance_stall_launcher` requires the real additive
gate on the validated v2 stop and rejects missing, null, blank, overlong,
non-string, wrong-origin or cross-mode-differing gates; it verifies controlled
calls 1–6, shadow never steering enforcement, and structured intent plus
diagnostic guidance only. Fresh F05 boundary validation likewise requires the real additive gate.
The fresh controlled rc4 F05 probe exercises 14 checks and the Round-24 F05
boundary receipt carries 18 emitted predicates, adding two positive attribution
controls beyond the historical 16; historical Round-16 evidence remains 16 and
is never substituted for current proof. No installed live host or model turn is ended gracefully:
D7 remains shadow, blocked and ineligible, and EXT-F05 remains the documented
external host limit without a graceful turn-end control channel.

`pact mode` prints the effective table (`gate | event | control | mode | source |
parity | eligible`), `pact mode --json` the machine form, and edits are written
into the profile's managed block; an edit needs `--profile` when more than one
`pact-dsh` block exists.

## Gate matrix and promotion policy

`docs/conformance/gate-matrix.json` is the single source of truth for every
refusal-capable gate and policy row: its event, matcher, control, declared
baseline mode, parity status and the witness that proves it. `pact doctor`
prints the matrix (text and JSON) and fails when a gate is enforced without
proven parity or when the profile names an unknown gate. The block below is
rendered from that file; a stale block fails `test_gate_matrix.py`.

<!-- gate-matrix:begin -->
| gate | kind | event | matcher | control | mode | parity | witness / blockedBy |
|---|---|---|---|---|---|---|---|
| `merge_guard_pre` | hook | PreToolUse | `Bash` | deny | enforce | proven | The Round-24 runtime contract and promotion condition records the row's actual enforced/proven mode. Its human-maintained static eligible:true declaration is justified only when the final official runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-F01-ARMS.json is emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that final source. Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by audit_receipts. The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads gate-matrix.json or checks per-receipt gate coverage or promotion eligibility. gates.py checks static parity/blocker consistency only, not measured evidence coverage. Audit success therefore says nothing about whether eligible:true is justified; missing, stale, unaudited or mismatching evidence supplies no current proof and cannot justify eligible:true, and stale evidence never rewrites live gate behavior. The runtime-witness deterministic suite exercises its full emitted arm set: the affirmative installed terminal arm plus exactly seven uncertain terminal arms (nonzero exitCode 1; still-running inferred_idle; timeout while running; timeout with exited status and exitCode 0 under a non-session_exit waitReason; exited with non-null signal SIGTERM; explicit submit:false; contradictory session_exit with exited running status), each carrying a success-looking viewport and preserving the wrapped raw DTO and active real token, with broader direct-test negatives covered separately; these are the deterministic measures the official final receipt verifies. Round-12 makes root-group verification explicit in runtime-witness termination diagnostics: root identity is captured only while proc.poll() is None from a successful snapshot with pid==pgid==root_pid and a ps-start; rootAnchorState is never_verified, anchored, verified_empty or revoked, rootIdentityVerified and rootAnchorCaptured report the condition, and rootUnverifiedReason is transientSnapshotOrFastExit or rootIdentityMismatchRevoked. A normal exit whose root was never verified or was revoked is non-ok root_group_unverified with groupGone:false even if observed residual targets disappear. Verified anchored PGIDs are intentionally cleaned with killpg, including unsampled surviving same-group members after an observed detached leader exits; only verified anchors authorize numeric-group targeting and unverified numeric PGIDs are never signalled. termination.treeSnapshot.groups is candidate pre-signal inventory, not verified anchors or proof of signalling. Forced inactivity, hard-ceiling or output-limit fallback directly signals only the live unreaped root's individual PID; a forced run that never verifies root remains non-ok, root_group_unverified when gone and reaped is confirmed and otherwise termination_failed. External limits remain, including transient first-sample or early-exit quiet same-root-group survivors and bounded PGID-reuse TOCTOU. Receipt command cleanup is identity-anchored non-reaping supervision of the fresh owned session/process group. The leader is anchored only while unreaped (live or zombie) by C-locale ps pid==pgid==leader plus its start token; its exit is observed with os.waitid WEXITED\|WNOHANG\|WNOWAIT without reaping. Numeric os.killpg TERM or KILL is sent only after positive fresh ps snapshot revalidation while Popen.returncode is still None. An exited zombie leader is retained until a fresh snapshot proves it exited or is a zombie and no live non-zombie same-group members remain; only then does Popen.wait reap it. Unanchored, unverifiable, missing or malformed ps, already-reaped or mismatched leaders raise ProcessCleanupError without numeric signalling and preserve producer scratch/stage; the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import. There is no numeric PGID liveness check or signalling after reaping and no fallback. Descendants that call setsid or start_new_session remain unobserved and outside receipt cleanup; a detached pipe holder surfaces OwnedProcessTimeout rather than false success. Binary reader threads drain stdout/stderr, preserving large output, invalid UTF-8 by replacement and partial timeout output. Receipts disclose processGroupSupervised:true, processGroupAnchoring:identity_anchored_non_reaping_unreaped_leader and processGroupScope for that verified fresh group only, with no broader process-tree guarantee. ps lstart is a coarse textual start marker, not pidfd or cgroup ownership; if verification is unavailable, cleanup may need operator action from the preserved scratch. Round-17 initially updated receipt report authority and ownership-proof propagation while retaining identity-anchored, non-reaping cleanup and the Round-16 interruption lifecycle. The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable. Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust. The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86. Active-child and sticky-unverified accounting is retained. A public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started; wrappers copy or conservatively downgrade that proof, the producer propagates verified versus unconfirmed diagnostics and always preserves scratch, and exit 86 stays reserved. Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it. A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety. Round-17c/d introduced a bounded embedded reporting stdout delivery observer at that active Python-level reporting seam; Round-18 documentation-only corrections state its lifecycle and character-count semantics accurately without changing receipts-production behavior. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. Earlier Round-17 staged stdout, SIGTERM masking, termination dominance, cleanup-reporting masks and failsafe, narrow RuntimeError pass-through, accurate owned_group_verified proof propagation and preserved scratch remain retained. Retained Round-14 to Round-16 boundaries: cleanup attempts use anchored TERM, grace and KILL under fixed absolute deadlines never reset, finite interruption budgets fail closed as unverified ProcessCleanupError with preserved scratch beside possibly live owned processes that may need external operator cleanup, and interrupted verified drain or reap reports failure with verified proof rather than success. Process snapshots decode strictly as UTF-8 and fail closed; a racing PermissionError permits drained success only after a fresh anchored snapshot shows an exited or zombie leader with zero live non-zombie same-group members; other signal errors fail closed; unverified PGIDs are never numeric-signalled and there is no numeric liveness or signal after leader reaping and no fallback. Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment. Round-17c/d refines the product and Python-contract side of turn_stop origin-gate admission and selection. A present gate must be a string of at most 200 Unicode code points with at least one code point outside the shared 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank and host trim or strip is not the contract. A non-string, overlong or raw-blank gate rejects the whole envelope. The raw validated gate is preserved unchanged for policy and provenance even when a pure control such as U+0001 is admitted raw, drives policy and is omitted by separate diagnostic rendering sanitization; rendered attribution is not a claim of visual gate exactness. The optional additive gate exists only on validated v2 turn_stop; absent or null legacy wire stays wire-valid but unattributed with no authority, guidance or steering suppression. turnStopOf returns only {continue:false, stopReason, gate:string\|null}; turnStopAttribution uses only the validated stop directive's own gate and never meta.hook, a deny or block rule/gate, fallback metadata or stop text. The mirrored Python contract uses the same raw blank set and optional gate; the current decoder stamps the actual registered emitting hook including missing-reason fallback, and the fold preserves the first authored winning directive and its own gate while a later authored stop replacing an earlier fallback carries its own gate. Version-1 wire bytes are unchanged and cannot carry turn_stop; legacy unattributed v2 wire bytes remain unchanged while current output emits the additive gate, and older strict readers reject the field fail-closed without a new handshake. Block and refusal selection is enforced-first, while agent/turn-stopping turn_stop origin handling is independent of and evaluated before block selection. At tools/pre-execute the raw validated gate selects origin policy and is preserved for provenance while emitted turn_stop_requested and turn_stop_unattributed hook, gate and reason fields are sanitized, bounded renderings rather than raw values; rendering may omit control characters, normalize line endings, truncate overlong fields or show a pure-control raw gate as empty without replacing or changing the raw gate used for policy. An enforced origin appends bounded visible guidance once only to an existing enforced strict deny and logs turn_stop_requested with shadowed:false carrying sanitized, bounded attribution hook and gate fields and a sanitized, bounded reason, never the raw gate or necessarily the verbatim actual hook; it never fabricates a deny or guidance when none exists. A shadow origin logs turn_stop_requested with shadowed:true and those same rendered attribution and reason fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent and inert; missing or null origin logs distinct bounded turn_stop_unattributed with gate:null and rendered attribution hook and sanitized, bounded reason and no guidance or suppression. At agent/turn-stopping, when a validated turn_stop exists the adapter first evaluates its own stop origin gate independently of any block directives: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately suppressing steering regardless of whether any enforced block exists, using sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason rather than any block; the raw validated gate still drives policy and provenance even when its rendered form is empty; a shadow origin always logs turn_stop_requested carrying those same sanitized, bounded attribution and reason fields with shadowed:true and hostAlreadyStopping:true and continues regardless of any enforced block, without suppressing that block steering; off is silent and continues; missing or null origin logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues. A legacy, off or unattributed stop does not itself suppress later block policy. After those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off entry and that block alone steers using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers. The same block branch applies when no turn_stop is present. Post-execute selects the first visible enforced block even after an earlier shadow or off entry and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced. The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log. Existing block, loop and sink behavior is otherwise preserved, and no graceful host turn end, steering capability or enforcement promotion is claimed. Fresh D7 validation requires the real additive gate naming acceptance_stall_launcher and rejects missing, null, raw-blank, overlong, non-string, wrong-origin and cross-mode-differing gates while retaining its deterministic 209 emitted predicates and controlled calls 1–6 shadow-never-steering evidence. Fresh F05 boundary validation likewise requires that real gate; the fresh controlled rc4 probe exercises 14 checks and the fresh Round-24 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16, which remains 16 and is never substituted. This remains structured intent and diagnostic guidance only: no installed live host or model turn is ended gracefully, D7 stays shadow, blocked and ineligible, and EXT-F05 remains a documented external limit. These turn-stop and policy corrections are product/contract changes separate from owned receipts observation tooling and change no installed host, gate verdict, parity verdict or promotion status. Round-17 also extended the separate adapter-support hardening with no gate verdict, parity claim or promotion change. Confined atomic state writes retain predictable normal temporary names only while the component fits, and otherwise shorten only the temporary name to a hidden compact 128-bit-random same-directory name while leaving target and returned paths unchanged; the same O_EXCL\|O_NOFOLLOW, owned regular same-UID leaf, mode 0600, fsync and rename checks apply, automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit legacy temporarySuffix behavior is unchanged. For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal. An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or a new persistent directory, with only the owned temporary cleaned up. At rename only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping. Existing compact temporary names, collision refusal, O_EXCL\|O_NOFOLLOW, owned same-UID regular leaf, mode 0600, fsync, cleanup and explicit suffix behavior remain retained. These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back. EISDIR mapping was directly observed only on the macOS host; other errnos are synthetic injected objects only, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof. Task-mirror ids are bounded to at most 250 trimmed safe characters; dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion, inverse blocks derive only from valid sibling references, and canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched. Earlier Round-16 forge-readiness private-directory repair, unpredictable atomic write, symlink and foreign-entry refusal, one-hour stale-temp cleanup restricted to regular same-UID files, nonfatal readiness warning, legacy returned-path alias and case-insensitive Git remote section/key parsing with exact remote-name fallback remain retained, as do canonical padded-id task operations, quiet invalid reads and removals, absent-claim no-ops and fail-closed invalid nonempty claims. For audit provenance, provenance/ext-evidence.json is a Phase-A generation-time snapshot: its archiveVerification.objectCount is computed at generatedAtUtc before the boundary lane later archives its scripts, so that snapshot count can be lower than the final manifest and audit archive count. The final accepted manifest and audit are authoritative for the delivered evidence bundle, closure is assessed separately, and no fixed future object count is claimed in advance. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. The Round-22 official generation, The Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final, flat-only and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The runtime-witness suite covers real adapter wire to real HarnessWorker to Python worker to pinned merge_guard_pre and merge_guard_post in fresh-state arms with synthetic DSH-shaped tool envelopes and a scratch merge approval. Raw-argument admission is descriptor-only plain JSON: non-array Object.prototype or null-prototype records with only own enumerable string-key data descriptors; custom-prototype/class records, symbols, non-enumerable fields, accessors and proxy/exotic inputs fail closed without invoking getters or throwing. Malformed raw arguments normalize to {} and cannot impersonate an omitted terminal submit; recognized fields are snapshotted with prototype-named keys installed as own data properties, without prototype pollution, and raw native values remain untouched. Result admission is likewise descriptor-only plain JSON for installed Bash and terminal DTOs: inherited, accessor, symbol-keyed, non-enumerable, exotic-prototype or malformed results never flatten and never execute a getter, leaving the raw { value } wrapper. Installed foreground bash success is accepted only as its strict nested DTO (kind foreground, cwd, finite zero exitCode, signal null, timedOut false, aborted false, timeoutMs, strict plain nested stdout/stderr {text, truncated} with optional string spillPath, strict optional fields; either boolean value of truncated is accepted stream metadata on an otherwise verified success and is not an interruption signal) and projected hook-facing to flat {stdout, stderr, interrupted:false}; the native value is untouched. Canonical Bash from native pwsh is normalized by the same strict closed foreground-success contract and an affirmative pwsh success therefore retires the token. The sandbox optional-field whitelist is native-specific: both allow mode string, denied boolean and optional enforcement string and runnerFailed boolean, but only native bash also allows optional remote boolean; pwsh rejects remote, unknown keys and mistyped optionals. Historical earlier-round record, superseded by Round-21 and later Round-22 and retained for provenance only: The legacy flat bash success compatibility fixture is only a closed affirmative native-bash-only shape: a plain own-data record with no own kind, keys restricted to stdout and stderr strings, exitCode a finite number exactly equal to 0, and optional own interrupted exactly false; missing interrupted is allowed, and the normalized success sets interrupted:false. Any other, unknown or extra key (including error, isError, errorMessage, interruption or signal), wrong type, nonzero or non-finite exitCode, truthy or nonboolean interrupted, accessor, exotic or proxy value, or native pwsh remains the untouched raw value; strict installed foreground DTO normalization and descriptor-only JSON argument admission are unchanged. Round-19 project-memory pinned baseline containment requires both a normalized lexical strict-descendant check of baselinePath under raw request stateRoot and a canonical resolved(strict=False) strict-descendant check under the canonical stateRoot; only after both pass does the resolver return the canonical resolved baselinePath. A symlink-alias stateRoot is accepted while raw request.stateRoot echo, pinned sessionDir spelling and target are preserved. Equality or escape in either check, or canonicalization OSError, RuntimeError or ValueError, fails as typed ERROR_MISMATCH resolver_mismatch before returning any baselinePath; these are point-in-time checks without openat2, TOCTOU-free, existence or creation guarantees. Those Round-19 product corrections installed no host patch and changed no parity verdict or promotion; dated owner candidate counts were not official evidence. Only a final emitted and audited Round-19 receipt at that earlier exact frozen source established the then-current measured counts; that Round-19 authority statement and its receipts are historical only and superseded by Round-21. Round-20 tightens adapter-support confinement without an installed-host patch or any parity verdict or promotion change. After normalized lexical strict-descendant checks and before lenient resolve(strict=False), project-memory pinned-baseline resolution probes raw stateRoot and baselinePath with os.path.realpath(strict=True) solely to detect an OS-reported symlink loop (ELOOP), raising typed ERROR_MISMATCH resolver_mismatch before any baselinePath is returned. Exact state-root message: cannot canonicalise state root: symlink loop detected while resolving state root. Exact baseline message: cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components. State-root ELOOP rejection runs before the public isdir availability gate; a cyclic pinned session-directory RuntimeError containing symlink loop maps to the baseline mismatch while other RuntimeErrors keep their distinct pinned-derivation diagnostic. Non-loop canonicalization OSError, RuntimeError or ValueError retains the existing typed mismatch; contained symlink-alias roots and contained leaf symlinks to existing targets remain accepted where the existing checks allow them, raw echoes and pinned sessionDir spelling remain untouched, and the same pathless error keys apply with no baselinePath and no mutation. Checks are point-in-time only, with no pinned handle or openat2, no TOCTOU-free, existence or creation guarantee, and no other resolver paths refactored. For adapter atomic state publication, both the existing-leaf preflight before temporary creation and the second leaf check after fsync and close require a regular file after symlink refusal. An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with exact message pact-dsh: state leaf is not a regular file: <canonical target>, without chmod, replacement or a new persistent directory, with only the owned temporary cleaned up. At rename only a native error whose code is EISDIR is normalized to typed StatePathError STATE_PATH_UNSAFE with the same exact canonical-target message and original native Error preserved as cause; every other rename error is rethrown as the identical original object without guessed errno mapping. Existing compact temporary names, collision refusal, O_EXCL\|O_NOFOLLOW, owned same-UID regular leaf, mode 0600, fsync, cleanup and explicit suffix behavior remain retained. These are point-in-time path guards without a pinned directory handle: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back. EISDIR mapping was directly observed only on the macOS host; other errnos are synthetic injected objects only, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof. Those Round-20 product corrections changed no installed host, parity verdict or promotion. Dated owner and lead candidate observations were not official evidence. Only a final emitted and audited Round-20 receipt at that earlier exact frozen source established the then-current measured counts; that Round-20 authority statement and its receipts are historical only and superseded by Round-21. Round-21 supersedes the earlier Round-20 default derived adapter socket-parent repair description and its session-leaf loop classification; those earlier statements were later superseded or refined and do not describe the then-current Round-22 startup or resolver classification; Round-22 further refines ancestor ownership and records F-ARCH-R21-01 as verified not a defect. Historical Round-21 record, retained as accepted at that earlier freeze for provenance only; its product behavior remains landed except where Round-22 ownership qualifications refine it, and its official proof authority is superseded by Round-22. Round-21 adds a narrow adapter-owned socket-parent mode for HarnessWorker's default derived path with stateRoot. preparePrivateSocketPath(socketPath, stateRoot, {configured, adapterOwned}) requires mutually exclusive booleans; explicit configured socketPath, direct/default CLI without opt-in and unopted helpers retain prior strict or legacy contracts without this alias allowance. adapterOwned requires string/String stateRoot, raw absolute parent equal to path.resolve(String(stateRoot))/pact-harness and a derived dsh-<pid>-<counter>.sock leaf. It resolves the operator state-root alias to its physical root, refuses the filesystem anchor, requires the canonical pact-harness parent to already be a real same-UID exact-0700 directory or creates only missing directories 0700 beneath the resolved prefix, never chmods or repairs an existing broad, foreign, symlinked or mismatched leaf, requires canonical parent equality with expected parent and observed raw-parent realpath, and returns raw absolute alias spelling so a short operator symlink alias can start a real worker within AF_UNIX limits. Existing below-root symlinked parents are refused with typed StatePathError MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves are refused with typed StatePathError STATE_PATH_UNSAFE without victim mutation. HarnessWorker passes hidden optional --adapter-state-root only for this opt-in default. warm.serve(strict_parent=True, adapter_state_root=...) validates before hooks import, revalidates after tree pin before unlink/bind requiring the same canonical parent path, and write_identity_record(adapter_state_root=..., expected_parent=validated_parent) revalidates before payload and again before dead-record pruning or temp creation. Raw spelling is kept for bind, identity and cleanup. These point-in-time same-UID cooperating-agent pathname checks compare canonical paths, not inodes or directory-handle identities; they give no openat2 atomicity or privilege separation and cannot prevent concurrent same-UID rename between validation and bind/write. Round-21 also extends project-memory symlink-loop refusal to the pinned session-directory leaf under <stateRoot>/pact-sessions/<safe_slug>/<safe_session>. A self or multi-step cyclic session leaf is refused deterministically as typed ERROR_MISMATCH resolver_mismatch with the stable message cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory on supported Python versions. The earlier baseline/parent and state-root cyclic messages remain retained. On the pinned derivation RuntimeError path the adapter classifies a real loop by probing the operands baseline/parent first and then the pinned session candidate, mirroring pinned slug/session sanitization only to identify which component loops and never matching exception text; a baseline or parent loop keeps its stable baseline diagnosis, a cyclic session leaf reports the session message, and a valid sibling baseline still resolves when only the session leaf loops. A non-loop pinned-derivation RuntimeError, and the Python 3.12-style loop normalization that is not attributable to a real loop by operand probing, keeps the distinct generic typed diagnosis pinned session directory derivation failed: RuntimeError: ... rather than the cyclic session message; other canonicalization errors retain their prior handling. The failure is typed and pathless with no baselinePath, no tree or state mutation, and existing point-in-time metadata-only reading without openat2, pinned directory handles or path-absence guarantees remains unchanged. The earlier Round-19 and Round-20 proof-authority sentences and Round-20 default-socket-repair or session-leaf classifications are historical records of superseded generations only. At that earlier Round-21 freeze, proof authority was only the final official emitted-and-audited Round-21 receipts on the exact frozen Round-21 source tree. Those Round-21 product corrections changed no installed host, parity verdict or promotion. Dated owner candidate observations are not official evidence and establish no measured count or eligibility; at that earlier freeze only final emitted and audited Round-21 receipts at the exact frozen Round-21 source tree established the then-current measured counts. Round-22 superseded that Round-21 official proof authority and its earlier ancestor-ownership wording at that earlier freeze; those Round-22 rules no longer govern current proof. Historical Round-22 record, accepted at that earlier freeze and retained for provenance only: its product behavior remains landed, while its inaccurate universal description of all new resolver tests is withdrawn and corrected by the Round-23 authority below. Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode without adding an installed-host patch or widening legacy helpers. In JS strict existing-state validation, existing non-final ancestors may be owned by the current uid or root uid 0 (for example root-owned /private/tmp platform aliases); foreign-owned ancestors are refused before creating state or private directories or repairing them, while the final existing adapter-owned state root must be owned by the current uid and newly created directories are owned by the current user with mode 0700. A missing canonical root beneath a root-owned platform prefix is supported; root-owned existing final state roots and foreign roots or ancestors are refused. Python _canonical_adapter_root refuses the filesystem root, requires an existing physical canonical root to be a real directory owned by the current effective uid, and for a missing root requires its nearest existing physical ancestor to be owned by the current effective uid or root; foreign ancestors are refused before creation. The retained Round-21 guarantees remain: adapter-owned mode requires the exact raw derived parent and dsh-<pid>-<counter>.sock leaf shape; explicit configured paths, direct/default CLI without opt-in and unopted helpers retain prior contracts; raw alias spelling is returned for bind, identity and cleanup; JS and Python validations occur before hooks import, after tree pin before unlink/bind, and before identity payload, dead-record pruning or temp creation. Existing below-root symlinked parents remain typed MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation. These remain point-in-time cooperating same-UID pathname checks, not inode or directory-handle identity, openat2 atomicity, privilege separation, or TOCTOU immunity. Round-22 retains Round-21's dedicated cyclic pinned-session-leaf rejection and records architectural concern F-ARCH-R21-01 as verified not a defect, with no production resolver change. The pinned PACT v4.9.5 session-directory derivation sanitizes every character outside [A-Za-z0-9_-] to underscore, including dots; a raw public session id claude-md-baseline.json therefore maps to the distinct underscore leaf claude-md-baseline_json and cannot name the dotted baseline leaf claude-md-baseline.json. A cycle at the actual dotted baseline with a reserved-looking raw id truthfully reports the baseline message; a cycle at the actual sanitized underscore session leaf reports the dedicated message cannot canonicalise pinned session directory: symlink loop detected while resolving the pinned session directory, even when the raw id contains dots. New Round-22 tests cover cyclic dotted baseline self and multi-step cases with a reserved-looking raw id, cyclic sanitized underscore session-leaf self and multi-step cases with that raw dotted id, and valid baseline resolution with the session id landing at its distinct sanitized leaf. The cyclic negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged. Earlier R21 behavior remains landed: baseline/parent and state-root cyclic messages are retained; RuntimeError classification probes operands rather than matching exception text, keeps a distinct generic pinned-derivation diagnostic for non-loop or unattributable failures, and reads metadata only point-in-time without openat2, pinned handles or path-absence guarantees. The earlier Round-21 official proof authority and its dated ownership wording are historical after Round-22 source changes; Round-22's ancestor-ownership refinement and verified-not-defect correction governed the then-current Round-22 socket-parent and pinned-session-leaf classification. At that earlier freeze, Round-22 proof authority was only the final official emitted-and-audited Round-22 receipts on the exact frozen Round-22 source tree. These corrections change no installed host, parity verdict or promotion. Dated owner candidate observations are not official evidence and establish no measured count or eligibility; only final emitted and audited Round-22 receipts at the exact frozen Round-22 source tree established that freeze measured counts. Malformed, accessor/exotic, mistyped, uncertain, non-foreground, background/promoted or disallowed-field results stay wrapped and keep the token active. Behavior measured by the official receipt and covered by owned tests: native successful guarded merge for bash or pwsh retires immediately and the next identical pre is denied; a compound guarded merge followed by a later-leg failure carrying a string error and is_interrupt:false retires; conflict/non-merge failure keeps the token active; known interruption and unknown typed-null interruption fail closed to is_interrupt:true and keep it active; terminal_send command projection always deletes raw command and derives tool_input.command only from its own string text, including submit:false and staged calls; result retirement is separate and requires the strict affirmative installed rc.4 foreground DTO with exactly own keys kind, viewport, waitReason, sessionStatus, truncated (kind foreground, string viewport, boolean truncated, waitReason session_exit) and plain sessionStatus with exactly own keys kind, exitCode, signal where kind is exited, integer exitCode exactly zero and signal null; native input must be a trustable original plain JSON record read descriptor-only from raw arguments, with own string text and either own submit === true or no own submit property at all (lookup yields undefined, so the installed default true submits); a present own submit: undefined, inherited value, false or any other value is not affirmative, and untrusted accessor/proxy/exotic raw arguments never qualify. The exactly seven uncertain terminal arms in the runtime-witness suite are: exited with nonzero exitCode 1; still-running inferred_idle; waitReason timeout while running; timeout with exited status kind exited and exitCode 0 (non-session_exit waitReason); exited with non-null signal SIGTERM; explicit input submit:false; and contradictory waitReason session_exit with exited running status. Each uncertain arm carries a success-looking viewport and preserves the wrapped raw DTO and the active real token. Direct owned tests additionally cover broader negative shapes: present own submit: undefined, null, 0, 1, string true or false, inherited or non-object submit; missing, extra or mistyped keys; non-plain or prototype records; nonzero or non-integer exit; non-null signal; wrong kind, waitReason or status; non-string viewport or non-boolean truncated; malformed or disallowed pwsh fields or legacy-flat pwsh shapes. These negatives stay wrapped and keep the token active; background/promoted keep it. The Round-9 task-result projection keeps hook-facing TaskCreate truthful without shadowing TaskUpdate's disk metadata fallback. normalizeToolResult projects canonical TaskCreate from native team_task_create only when the installed flat task view is a strict descriptor-only plain closed record: required own nonempty-after-trim string id, safe integer revision >= 0, string subject and description, status pending/in_progress/completed/deleted, strict plain string arrays blockedBy, writeScopes and writeScopeWarnings, boolean ready, and optional string owner only. A valid view returns fresh {task: {...}} without inventing metadata, timestamps, updatedFields or statusChange; missing/extra/mistyped/accessor/exotic shapes stay wrapped as {value}. Canonical TaskUpdate is deliberately not projected and stays the honest raw {value} wrapper, so pinned task_lifecycle_gate still reads stored disk metadata: real pinned-worker tests confirm valid team_task_create journals task_created and lifecycle allows, malformed results fabricate no task_created, and real team_task_update injects the missing-handoff advisory from disk metadata while preserving agent_handoff metadata. Argument recipient projection is native-specific: canonical SendMessage from send_message snapshots descriptor-only plain raw args, deletes any forged raw to, and only for a nonblank native agent string sets hook-facing to to that exact native agent string; canonical TaskStop from stop_agent deletes forged raw task_id and shell_id, then only for a nonblank native agent string sets hook-facing task_id to the trimmed native agent identity. Native agent and message fields and model-facing values remain untouched; malformed raw args normalize to {} without a forged recipient and a blank native agent projects none. Round-10 strengthens the Round-9 AskUserQuestion hook-facing projection, still starting only from strict descriptor-only plain input and value while leaving native and model-facing data untouched. The nested structures actually consumed by this projection are snapshotted descriptor-only and read once: the questions array, each question's optional options array and each option record, the answers array, each raw answer record and each optional raw selected array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with options snapshotted and multiSelect projected), while raw-answer fields beyond id, selected and custom are ignored for projection. Any failure returns the whole original result as {value}, with no partial dictionary, mint or consumption. This guarantee is limited to those consumed AskUserQuestion structures; it is not a universal deep clone, and normalizeTaskArguments still passes nested blocked_by and write_scopes arrays by reference while its shallow snapshots retain other nested references. Questions and answers must both be nonempty plain arrays. Every question must have a strict plain identity carrying an own nonempty string id and own nonempty string question text; any malformed, nonplain or empty identity, or any duplicate id or duplicate exact question text anywhere in the bundle, fails the whole projection closed to the raw {value} with no partial dictionary, mint or consumption, including for skipped or unanswered entries. Each raw answer must also be a strict plain record with an own nonempty string id; any malformed answer record, malformed, missing, blank or non-string answer id, duplicate answer id, or unknown answer id fails the whole bundle closed to the raw {value}, never a partial mapping or fallback to the first duplicate. Only after that whole-bundle question and answer identity preflight are answer ids matched to unique question ids. Offered labels are string option labels from all plain projected questions, answered or unanswered; global offered-label union protects every tagged and custom encoding, so an answer for one question never becomes raw exact-label consent for another question. Both mode fields absent or literal boolean false on a strict plain descriptor record prove single-select; any true, nonboolean, null, number, string, conflicting value or malformed/nonplain mode record fails closed as hook-facing multiSelect:true. A valid installed snake_case multi_select projects camelCase multiSelect:true or false without mutating native question records. Raw selected is read once from its strict array snapshot and filtered to truthy strings. Nonblank string custom is preserved verbatim including whitespace; absent, non-string or whitespace-only custom is null. With nonblank custom, custom-only or mixed answers are always tagged. Without custom, a raw selected-only answer stays an ordinary clicked offered label only when that question is proven single-select, has no duplicate offered string labels, and raw selected is exactly one nonempty string. Under that condition an exact offered label wins; otherwise, only if exactly one offered label strips under installed regex /\s*(?:\((?:recommended\|推荐)\)\|（(?:recommended\|推荐)）)\s*$/i to the submitted string, restore that original offered label. Zero or multiple normalized matches are tagged; raw-click never occurs for duplicate offered labels. Every other selected-bearing shape, including multi-select even with one selected label, multi-element, mixed, trailing-empty or malformed selected, unoffered or ambiguous labels, and duplicate offered labels in any order, is tagged. Tagged selected-only is [PACT selected] followed by retained truthy strings joined ', '; custom-only is [PACT custom answer] followed by raw custom text; mixed is [PACT selected] followed by joined selections, then '; [PACT custom answer] ' and raw custom text. If a tagged or custom base equals any label in the global offered union, append ' [collision N]' for the smallest integer N starting at 2 that avoids the whole global union. Tagged answers therefore never equal any offered label and selected-bearing answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes. An ordinary proven single-select click on an exact offered label, or unambiguous Recommended restoration to the original offered label, can mint, and a successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous or custom-bearing answers cannot mint. Fully empty or blank-custom-only answers without selected values skip. Output keys including prototype-named question text are own enumerable data properties and never pollute prototypes. These are real pinned-hook and pinned-worker test facts, not live UI claims. Negative controls for nonzero/non-numeric exit codes, present signal, timedOut/aborted true, malformed, disallowed or unknown fields keep the token active. The row keeps its actual enforced/proven mode, and its human-maintained static eligible:true declaration is justified only when the final official emitted-and-audited Round-24 EV-RUNTIME-F01-ARMS receipt establishes that condition: schemaVersion 2, comparison.result: match, every emitted predicate true, the full emitted arm matrix matched, and binding to the exact frozen Round-24 source tree. The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it. Missing, stale, unaudited or mismatching evidence, any schema, predicate or missing-arm mismatch supplies no current proof and cannot support or justify eligible:true. Owned tests, dated candidate counts such as the js-bridge-reported full Node candidate and superseded receipts alone never supply that eligibility. Runtime-witness arms use deterministic real pinned hooks through the real worker, not a live GitHub merge or an installed-host/model run. The earlier Round-22 official proof authority was historical and superseded by Round-23; the Round-23 two-part scope rules that follow are historical and superseded by Round-24. Round-23 comprises two changes on the same tracked source: first, correction of the inaccurate Round-22 pinned-session resolver documentation truth, withdrawing the universal statement that all new resolver tests were pathless typed errors; second, the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. The pinned-session resolver tests were always correct; Round-23 does not change resolver production code, receipts-production behavior or installed-host code, patches no installed host, and changes no gate verdict, parity verdict or promotion. The resolver documentation correction retains the accurate cyclic pathless typed-error description and the valid positive baseline-resolution description recorded above. The S1 defect was in adapters/dsh/lib/project-memory-guard.js: bestEffortPinState matched type-1 HTML block tokens with ECMAScript /iu rather than following pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds. The opening <scrİpt> (U+0130) counterexample drove pinned pin-state found with count 2 while the old JS classifier returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. The Round-23 S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 start and end recognition for the four tokens script, pre, style and textarea in adapters/dsh/lib/project-memory-guard.js, replacing /iu with explicit flag-free character classes built from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and the internal helper also encodes k/K with U+212A although the four type-1 tokens do not use k. The generic helper and tokens list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. The fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured type-1 HTML token literals. No installed host is patched. Round-23 adds JavaScript tests only in adapters/dsh/test/project_memory_guard.test.js: the existing real pinned-oracle differential gains 10 named Unicode type-1 cases; a type-1 token matrix covers 228 documents, comprising 60 distinct positive variants plus 168 negative fold controls with fixed independently derived verdicts cross-checked against the real pinned Python oracle; and a deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases verified against the real pinned oracle. As dated, scoped pre-freeze owner and lead candidate observations only, the owning product owner reported the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green. Those candidate results are not official Round-23 evidence, receipt predicates, eligibility or final frozen-suite results, and they add no predicates or arms to the deterministic runtime-witness contract. At that earlier Round-23 freeze, proof authority was only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree. Dated owner candidate observations were not official evidence and established no measured count or eligibility; only final emitted and audited Round-23 receipts at the exact frozen Round-23 source tree established that freeze's measured counts. Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion. Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token; the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged. F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict. Other landed corrections are bounded: boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate; task-mirror hook additions preserve an own metadata key named __proto__ as an own data property; HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup; foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve; project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries; mergeOwnership accepts only an exact validated canonical foreign block before splice. These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees. Only the final official emitted-and-audited Round-24 receipts on the exact frozen Round-24 source tree establish current measured counts or eligibility; no final Round-24 count, fingerprint or receipt hash is anticipated here. As dated, scoped pre-freeze candidate observations only, the lead accepted the frozen product candidate at uncommitted baseline b4d3c9a: the owning implementers reported Node 535 tests, 535 passed, 0 failed, 0 skipped, exit 0 for the hermetic js-bridge suite (31230.54 ms) and a separate state-security hermetic --test-concurrency=1 run passed with duration 103825.486 ms; focused JavaScript runs passed 135/135 and guard-plus-integration 46/46 (guard 31, integration 15). Those are dated scoped candidate results, not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count; lead final full hermetic suites run after docs freeze/commit, and official evidence is emitted and audited on the final frozen tree. No Python product or test logic changed in this round. Measured candidate source hashes are tools.js 9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059, worker.js a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059, tasks.js 2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5, index.js 9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0 and project-memory-guard.js 96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff. The JS worker startup repair covers the warm-spawn hardening only: a typed stable WorkerSpawnError, immediate permanent child error listener, startup race waking on error or exit without unhandled rejection, cleared owned state, bounded timeout/cleanup and working repaired retry; post-warm errors are logged without discarding a healthy child. PB-2, Python warm SIGTERM SystemExit, is a pre-existing defect left untouched and out of scope in Round-24: it is not fixed, not closed_fixed and no verdict is upgraded. Process-key verification is POSIX darwin/linux/freebsd only; real ps lstart has one-second coarse resolution and a same-second PID recycle can match and fail safe as live/preserve, never as unsafe takeover. reconcile.js is unchanged; G-69 liveness reuse suppresses only optional reconciliation and grants no ownership, so no fix to reconciled PID identity is claimed. The managed-block guard matches the pinned locator for common ABSENT and canonical FOUND cases and is intentionally more conservative in three tested classes: a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries; it does not claim exhaustive equivalence beyond tested classifications. mergeOwnership rejects leading/trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice. The surgical tracked .gitattributes rules cover 153 immutable historical artifact whitespace findings without changing archived bytes; the excluded closure markdown's blank line at EOF remains its author's correction, and no final clean triple-dot diff-check or official closure result is claimed here.; adapters/dsh/test/worker.test.js (real vendored hook, real force-push denied through the DSH frame); adapters/dsh/test/approval.test.js (W-APR-1 merge_guard_pre: deny rendered only when enforced) |
| `git_commit_check` | hook | PreToolUse | `Bash` | deny | enforce | proven | adapters/dsh/test/worker.test.js (real vendored hook, staged secret denied through the DSH frame; P2 case); adapters/dsh/test/approval.test.js (W-APR-1 git_commit_check: deny rendered only when enforced) |
| `bootstrap_gate` | hook | PreToolUse | — | deny | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 bootstrap_gate: deny rendered only when enforced); adapters/dsh/test/approval.test.js (W-APR-2 bootstrap_gate: ask round-trip; never downgraded to allow/deny); blocked: P2 input parity: unproven; P3 verdict parity: no witness; false-positive risk; promote last |
| `wait_filler_gate` | hook | PreToolUse | `Bash` | deny | shadow | blocked | docs/review/dsh-behavioral-parity-2026-12-16/probes/l3-gates-file-shell/lane-findings.json (GATE-wait_filler_gate, RCPT-L3-006: historical frozen deterministic probe, not a fresh final-code receipt; scoped deterministic core parity only for probed commands — native bash tool_input.command and native terminal_send canonicalized to Bash command matched direct-oracle filler denies, tier-3 FILLER-LOCK wording and safe controls; shadow/enforce/off decisions matched decisions.js); adapters/dsh/test/approval.test.js (W-APR-1 wait_filler_gate: deny rendered only when enforced); blocked: scoped deterministic core parity covers probed commands only; no blanket P2/P3 parity claim; P1 emitter/host policy evidence: genuine DSH host tool-call emission not captured — events.toolEvent supplied synthetic tool.pre only (UNKNOWN); P4 host rendering/policy evidence: genuine host enforcement and model-visible denial not witnessed — deterministic decisions.js only (UNKNOWN); P5 fail-direction evidence: not exercised by a fresh witness (UNKNOWN); P6 doctor-visibility evidence: not exercised by a fresh witness (UNKNOWN); independent verification of the scoped probe as a promotion witness is outstanding; low value: prioritization only, not parity evidence |
| `dispatch_gate` | hook | PreToolUse | `Agent` | deny | shadow | absent | docs/review/dsh-behavioral-parity-2026-12-16/probes/l4-gates-coordination/receipts/RCPT-L4-002.json (historical frozen deterministic bridge probe, not a fresh final-code receipt: the observed agent.spawn.pre payload carried native, subagent_type, name, prompt and description — no team_name; core deny legality matched the direct hook for probed frames; the long-inline-mission WARN was an upstream inject advisory lost by the baseline renderer, reconciled under F-02/A11-A12); vendor/pact-plugin/pact-plugin/hooks/dispatch_gate.py:365-371,483-519 (pinned v4.9.5 actual reads: subagent_type and name drive deny legality; prompt drives only the advisory inline-mission heuristic; no team_name local exists — session team is resolved from pact-session-context.json via get_team_name(), then registered member names and assigned tasks are checked against that resolved team); adapters/dsh/test/approval.test.js (W-APR-1 dispatch_gate: deny rendered only when enforced); blocked: P2 input parity beyond the probed frames: unproven; P3 verdict parity beyond the probed frames: no complete DSH-frame witness; P4-P6 host rendering, fail direction and doctor visibility: not established as a promotion witness |
| `worktree_guard` | hook | PreToolUse | `Edit\|Write` | deny | shadow | blocked | docs/review/dsh-behavioral-parity-2026-12-16/probes/l3-gates-file-shell/lane-findings.json (GATE-worktree_guard, RCPT-L3-007: historical frozen deterministic probe, not a fresh final-code receipt; conditional deterministic hook parity only when the probe harness injects PACT_WORKTREE_PATH into the worker environment — probed native edit/write and str_replace_editor alias canonicalized to file_path matched the oracle allow/deny actions and reasons, raw and enforce; without the injected env both are a silent no-op); adapters/dsh/test/approval.test.js (W-APR-1 worktree_guard: deny rendered only when enforced); Round-17 F07 adapter fail-closed boundary (conservative canonical recognizer with repeated-EOF refusal; installed-ASAR differential coverage is test-only; the final official Round-24 boundary receipt is the only current receipt proof), not pinned hook-side multi-file tracking: adapters/dsh/lib/tools.js (inspectPatchTargets and normalizeArguments) validates raw arguments only as descriptor-only plain JSON. A non-array Object.prototype or null-prototype record must expose only own enumerable string-key data descriptors; accessors, custom prototypes/classes, symbols, non-enumerables and proxy/exotic records are rejected as limited without invoking getters or throwing. For an installed native apply_patch DTO, raw own keys must all be string keys in {input, sandbox_permissions, justification}; any other own key, including legacy or forged patch or file_path, returns limited with reason conflicting_native_fields and targetCount 0 before input is read; optional keys must be strings. input must be an own string admitted only by a deliberately conservative canonical Begin Patch subset, not a claim to full installed grammar: canonical LF/CRLF, fixed required header spaces, Unicode White_Space trailing header trim, exact path identity after the required prefix, valid Add content/Update hunks and correctly anchored EOF placement. Missing or extra header spaces, obfuscated Unicode indentation, NEL-hidden headers, wrappers/heredocs, malformed forms and unsupported variants fail closed to limited counts and are never first-path guesses. At most one *** End of File anchor is allowed per hunk. A repeated EOF marker after a hunk is already EOF-anchored makes the whole patch malformed: the recognizer returns limited with reason malformed_patch, bounded targetCount and no file_path, never a second anchor or a guessed target. Plain repeated markers, spaced markers and repeated markers separated by a blank line are all limited; valid single-EOF controls and canonical single-target patches remain admitted. Only one unambiguous admitted Add or Update File target is projected as file_path. Zero/multiple targets, Delete, Move/Rename/Copy, malformed, content-outside-target or ambiguous headers and unsupported native payloads return a limited plan with no path and never pick the first target; a synthetic legacy {patch} fixture is never accepted as an installed DTO. adapters/dsh/index.js logs one structured PATCH_TRACKING_LIMITED warning at tools/pre-execute; when worktree_guard is enforced the bridge refuses before policy, worker, ask or next with a strict PreToolDecision deny whose reason starts PATCH_TRACKING_LIMITED and directs separate calls with exactly one unambiguous Add File or Update File header, no Delete/Move/Rename/Copy or multiple files. A hostile dual-key bypass carrying both valid input and forged patch/file_path is denied before worker/ask/next. Under shadow or mode off the call may proceed with only that honest warning and is never claimed as tracked. adapters/dsh/test/tool_normalization.test.js and adapters/dsh/test/pre_advisories.test.js cover the classifier, projection, strict conflict refusal, enforced denial, single Add/Update allowed tracking and shadow/off warning behavior; native arguments and values stay untouched. Test-only installed-ASAR coverage reads installed rc.4 parsePatch from the ASAR read-only in memory without extraction or writing and executes that real installed parser by default over a deterministic generated corpus in two real-oracle lanes: measured read-only identity and admitted-single soundness. Every adapter-admitted single plan must be accepted by the installed parser with the same sole target. Real-oracle repeated-EOF agreement controls record that both the adapter recognizer and installed rc.4 parser reject plain, spaced and blank-line repeated-EOF forms, while valid single-EOF controls remain admitted. The installed parser may accept more shapes than the deliberately conservative recognizer, so this is one-sided admitted-single soundness coverage over the deterministic corpus, not full grammar parity or a complete adversarial proof. Conservative false negatives, repeated malformed syntax and hidden multi-op inputs remain deliberately limited. When the ASAR is absent or unreadable, those two real-oracle lanes explicitly skip while a separate static observed snapshot/fixture test still runs without executing the parser. This real installed-parser differential oracle is test-only, not a live installed-host invocation, native tool execution or enforcement claim, a production path or a change to adapter behavior, and it does not promote worktree_guard. The pinned hooks still accept one file_path per call. The current boundary proof condition is the final official Round-24 real-worker boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F07.json emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all 25 emitted predicates true and bound to that final source. Missing, stale, unaudited or mismatching evidence proves no current boundary. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. The Round-22 official generation, The Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official and earlier Round-2 receipts are superseded historical evidence and cannot retain eligibility. The receipt confirms the controlled synthetic conservative canonical installed rc.4 apply_patch boundary: admitted single unambiguous Add/Update inputs reach the real pinned worker with one tracked path; limited and hostile/malformed installed DTOs, including repeated-EOF malformed patches, are refused before worker/ask/next under enforce with strict deny repair guidance, while separately wired shadow/off controls are not refused and retain raw DTO arguments with no partial file_path, only warning honestly. These conservative false negatives are deliberate. This proves adapter fail-closed behavior only on controlled synthetic tool.pre events, not a live installed-host invocation or filesystem edit, and worktree_guard remains shadow, blocked and ineligible for its separate unproven hook-side promotion facts regardless of matching evidence.; blocked: UNVERIFIED-1: actual DSH host activation supplying and propagating PACT_WORKTREE_PATH to hook children is UNKNOWN — conditional probe parity used harness-injected env only; P1 emitter/host environment: genuine host tool.pre emission and host activation env not captured (UNKNOWN); P4 host rendering/policy evidence: genuine host enforcement of worktree_guard not witnessed — decisions.js only (UNKNOWN); P5 fail-direction evidence: not exercised by a fresh witness (UNKNOWN); P6 doctor-visibility evidence: not exercised by a fresh witness (UNKNOWN); independent verification of the conditional deterministic probe as a promotion witness is outstanding; the F07 adapter fail-closed refusal is a separate boundary control and is not a hook-enforcement parity witness |
| `pin_staleness_gate` | hook | PreToolUse | `Edit\|Write` | deny | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 pin_staleness_gate: deny rendered only when enforced); blocked: P2 input parity: unproven; P3 verdict parity: no witness; inert: the marker writer is never reached (#1651) |
| `pin_caps_gate` | hook | PreToolUse | `Edit\|Write` | deny | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 pin_caps_gate: deny rendered only when enforced); blocked: P2 input parity: unproven; P3 verdict parity: no witness; promote after worktree_guard |
| `task_claim_gate` | hook | PreToolUse | `Edit\|Write\|Bash` | none | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 task_claim_gate: no-deny row; additive directives render nothing); blocked: never denies (control: none); not promotable |
| `handoff_ordering_gate` | hook | PreToolUse | `TaskUpdate` | deny | shadow | blocked | docs/review/dsh-behavioral-parity-2026-12-16/probes/l4-gates-coordination/receipts/RCPT-L4-004.json (historical frozen deterministic coordination probe, not a fresh final-code receipt: normalized DSH team_task_update cannot express the composite owner-plus-dependency write, so the shipped variety-deny branch is unreachable from normalized frames; a raw direct composite still reaches the hook and is denied, while the normalized real-worker path is silent); adapters/dsh/index.js:1557-1570,2444-2452,2461-2464,2470-2479,2503-2595 (bridge refuses a native composite ownership-plus-dependency team_task_update before evaluation, mode-independent, logging one warning and returning deny without calling next or mutating; admitted pre-execute inject directives render once in order through exec.agent.inject only when no decision, shadowed refusal or policy-shadow refusal exists, notify only logs a warning, and an absent or failing sink emits structured INJECT_SINK_UNAVAILABLE or INJECT_SINK_FAILED with delivery:not_delivered); adapters/dsh/test/pre_advisories.test.js (A12 composite_warns_and_mutates_nothing: four composite spellings are refused COMPOSITE_TASK_WRITE_UNREPRESENTABLE with next() never invoked and no mutation, while owner-only and dependency-only writes proceed; inject_once_on_allowed, notify_logged_not_injected, absent_sink_warns_once, failed_sink_warns_not_delivered_and_keeps_allow, refusal_suppresses_inject_and_keeps_deny and off_emits_nothing: admitted injects render once in emitted order, notify is never injected, an absent sink warns once structured not_delivered, a throwing sink warns per failed attempt structured not_delivered while keeping the allow decision, refusals suppress advisories, off renders nothing; policy_shadow_refusal_suppresses_additive_advisories: a policy-shadow refusal suppresses every additive inject and notify advisory); adapters/dsh/test/approval.test.js (W-APR-1 handoff_ordering_gate: deny rendered only when enforced); blocked: normalized team_task_update frames cannot express the composite owner-plus-dependency write; the bridge refuses it before evaluation so the raw variety-deny branch cannot fire from normalized frames — in docs/roadmap.md G-39 and G-40 are DONE and G-41 is DECLARED + WITNESSED; those historical tracker states are not parity proof; P4 inject/notify rendering gap from the frozen baseline is reconciled under F-02: admitted injects render once in order, notify only warns, and absent/failing sinks emit structured warnings; policy-shadow refusals suppress every additive inject/notify advisory; that reconciliation is not a complete verdict-parity witness; P2 input parity beyond the probed normalized frames: unproven; P3 complete verdict parity: no DSH-frame promotion witness for the shipped normalized surface; P5 fail-direction and P6 doctor-visibility promotion evidence: outstanding; independent verification of a promotion witness is outstanding |
| `stop_background_gate` | hook | Stop | — | block | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 stop_background_gate: block rendered only when enforced); blocked: P2 input parity: unproven; P3 verdict parity: no witness |
| `validate_handoff` | hook | SubagentStop | — | block | shadow | blocked | The current boundary proof condition is the final official Round-24 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-d08.json regenerated from the same evidence. Missing, stale, unaudited or mismatching evidence proves no current boundary. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: installed DSH provides no Claude-Code SubagentStop hook-control channel and its observe-only subagent/end supplies no transcript, last_assistant_message, background_tasks, stop_hook_active or hook_event_name; the real worker adapter forwards only provider and stopReason and discards transcript, last message, background jobs and loop-guard inputs before validate_handoff; installed optional camelCase lastAssistantMessage is not forwarded either; the adapter emits no runtime warning — the product-scope limit is documentation-level only. This proves the external host boundary, not semantic HANDOFF validation parity. Only that final official emitted and audited Round-24 receipt bound to the exact frozen source proves the current boundary; it binds the external host limit and does not promote the gate. This external product-scope limit remains shadow, blocked and ineligible regardless of matching evidence.; adapters/dsh/test/approval.test.js (W-APR-1 validate_handoff: block rendered only when enforced); blocked: P4 product-scope external limit: current boundary evidence is the final official Round-24 EV-BOUND-D08 (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-D08.json, schemaVersion 2, comparison.result: match, all 11 emitted predicates true and bound to the exact frozen Round-24 source) only when emitted and audited on that source; missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: no DSH SubagentStop hook-control channel; observe-only subagent/end discards transcript, last_assistant_message, background_tasks, stop_hook_active (and hook_event_name/agent_type/session_crons) before validate_handoff; upstream v4.9.5 SubagentStop inputs never reach the hook and are never supplied; adapter emits no runtime warning and docs-only visibility is deliberate; not promotable on this host; frozen verdict remains scoped UNSUPPORTED_VERIFIED; semantic HANDOFF validation parity is not achievable on this host: the inputs validate_handoff reads are never supplied, so it stays shadow / parity blocked and is not promotable; frozen verdict remains the scoped UNSUPPORTED_VERIFIED (external host limit, not a fabricated capability) |
| `acceptance_stall_launcher` | hook | PreToolUse | `^(Agent\|Bash\|CronCreate\|CronDelete\|Edit\|EnterWorktree\|ExitWorktree\|KillShell\|MultiEdit\|NotebookEdit\|Poll\|PushNotification\|REPL\|RemoteTrigger\|SendMessage\|Task\|TaskCreate\|TaskStop\|TaskUpdate\|Workflow\|Write)$` | deny | shadow | blocked | Current deterministic evidence is the final official Round-24 runtime receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/runtime-witnesses/receipts/EV-RUNTIME-D7-CALLS.json only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof. This gate stays shadow, parity blocked and ineligible even when the receipt matches, because the external host limit below is independent of evidence freshness. The runtime-witness suite exercises real adapter wire → real HarnessWorker → Python worker → pinned acceptance_stall_launcher in fresh state for calls 1–6 under enforce and shadow paths, and the matching official receipt confirms the measured calls 1–6 behavior. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 runtime receipts are superseded historical evidence and cannot retain eligibility. Enforce: calls 1–2 return next (allowed warm-up); calls 3–4 pinned deny without turn_stop in envelope v1; calls 5–6 pinned deny plus validated envelope v2 with exactly one turn_stop {continue:false, stop_reason}; bridge returns only strict PreToolDecision deny {kind, reason}, appends bounded PACT_TURN_STOP_GUIDANCE at calls 5–6 and logs structured turn_stop_requested, with no early guidance or turn_stop at calls 1–4. Shadow: all calls 1–6 return next and never enforce, steer or end a turn, despite identical counts/latch and the validated v2 intent shadowed at calls 5–6. Envelopes are strictly validated before any consumer; stop_reason is bounded by Unicode code points and invalid envelopes contribute no directive (ENVELOPE_REJECTED adapter diagnostic at enforced prevent boundaries; never used to steer). The final official emitted and audited Round-24 receipt meeting that condition confirms the real-bridge + pinned-launcher behavior on the exact frozen Round-24 source tree; it is never a live installed-host/model turn. Earlier runtime generations are superseded historical evidence and cannot retain eligibility.; Current boundary evidence is the final official Round-24 boundary receipt docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json for EXT-F05 only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all 18 emitted predicates true and bound to that final source, with its identical mirror boundaries/ext-f05.json regenerated from the same evidence. Missing, stale, unaudited or mismatching evidence proves no current boundary; the external host limit below remains ineligible regardless. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: installed DSH PreToolDecision accepts only allow/deny/cancel/ask; deny materializes a failed canonical result; concludeTurn is available only on ToolExecutionSuccess; there is no graceful forced turn-end channel from a denied pre-execute. The real pinned worker call 5 preserves deny + v2 turn_stop, and the adapter enforce wire emits the strict deny reason containing the explicit bounded PACT_TURN_STOP_GUIDANCE telling the model/user to stop; this is an honest diagnostic, not host-managed graceful turn end. The earlier calls 1–4 in this boundary fixture had incidental bootstrap_gate co-denial and are not claimed allowed there; the matching final emitted audited Round-24 runtime receipt separately proves calls 1–2 allowed and calls 3–4 pinned deny only. Earlier Round-1 rc.3, Round-2 final, Round-3 official and Round-4 official receipts are superseded historical evidence and cannot retain eligibility.; adapters/dsh/test/approval.test.js (W-APR-1 acceptance_stall_launcher: deny rendered only when enforced); blocked: P4 / EXT-F05 external host limit: current boundary evidence is the final official Round-24 EV-BOUND-F05 (docs/review/dsh-parity-remediation-2026-12-17/evidence/receipts/EV-BOUND-F05.json, schemaVersion 2, comparison.result: match, all 18 emitted predicates true and bound to the exact frozen Round-24 source) only when emitted and audited on that source; missing, stale or mismatching evidence proves no current boundary and this external limit remains ineligible regardless. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 final and Round-1 rc.3 receipts are superseded historical evidence and cannot retain eligibility. The host-boundary facts remain: installed DSH admits only allow/deny/cancel/ask PreToolDecision, deny materializes a failed result and concludeTurn exists only on ToolExecutionSuccess; no graceful turn-end control channel exists, so the adapter diagnostic guidance cannot itself end the turn (closed_documented_external_limit, not parity promotion); stays shadow, parity blocked and ineligible, never a claim of host-managed graceful termination; Current deterministic runtime evidence is the final official Round-24 EV-RUNTIME-D7-CALLS only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, comparison.result: match, all 209 emitted predicates true and bound to that final source; missing, stale, unaudited or mismatching evidence supplies no current proof. A matching receipt confirms the deterministic 209-predicate suite for threshold/reason, strictly validated single v2 turn_stop intent, strict deny plus bounded diagnostic guidance and shadow never steering. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes;  Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change; Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change; Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projection corrections, whole-bundle AskUserQuestion duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing AskUserQuestion consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, native pwsh normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts; the Round-22 official generation, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, the Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official, Round-2 and rc.3 receipts are superseded historical evidence and cannot retain eligibility. Even a deterministic receipt cannot witness an installed live host/model turn actually ending after guidance, so the external host limit keeps the gate shadow, parity blocked and ineligible.; P5 fail-direction and P6 doctor-visibility promotion evidence remain outstanding alongside live-host P1/P4 facts; independent verification of a promotion witness is outstanding; stays shadow, parity blocked and ineligible: the final stop is only explicit truthful guidance to the model/user, never a claim of host-managed graceful termination |
| `run_code_capability` | policy | tool.pre | `run_code` | deny | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 run_code_capability: policyRefusal + per-gate mode; sink evidence: wire.test.js); blocked: P2 input parity: unproven; P3 verdict parity: wire.test.js policy cases are the witness |
| `native_dispatch` | policy | agent.spawn.pre / tool.pre | `dispatch channels` | deny | shadow | absent | adapters/dsh/test/approval.test.js (W-APR-1 native_dispatch: policyRefusal + per-gate mode; sink evidence: wire.test.js); blocked: P2 input parity: unproven; P3 verdict parity: wire.test.js allow/deny matrix is the witness |
<!-- gate-matrix:end -->




**Product-scope limit: SubagentStop validation on DSH.** DSH has no SubagentStop control channel; subagent/end discards transcript, last_assistant_message, background_tasks and stop_hook_active before validate_handoff. Current boundary evidence is the final official Round-24 boundary receipt `EV-BOUND-D08` only when emitted and audited on the exact frozen Round-24 source tree: schemaVersion 2, `comparison.result: match`, all 11 emitted predicates true and bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current boundary and cannot change this product-scope external limit. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested `AskUserQuestion` input snapshots with strict raw-answer identity validation and owned process-group supervision scope, Round-9 task lifecycle result and native-recipient projection corrections, whole-bundle `AskUserQuestion` duplicate/malformed identity fail-closed handling and global offered-label collision boundary, and Round-8 hook-facing consent-projection corrections and overlong worker socket-path refusal, Round-7 parser, native `pwsh` normalization and answer-projection corrections, the Round-6 external installed-host rc.3 to rc.4 re-baseline without a worktree host patch, and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes invalidated earlier official receipts. The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, The Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, Round-7 official generation, Round-6 official generation, Round-5 staged generation (never official), Round-4 official, Round-3 official Round-2 final and Round-1 `rc.3` receipts are superseded historical evidence and cannot retain eligibility. The installed host API boundary it establishes is unchanged: DSH is not the Claude Code SubagentStop hook-control channel: its observe-only `subagent/end` supplies none of the transcript, last assistant message, background tasks, stop-hook or hook-event inputs (including `hook_event_name`, `agent_type` and `transcript_path`). The real worker adapter forwards only `provider` and `stopReason`; it discards transcript, last message, background jobs and loop-guard inputs before `validate_handoff`, and does not forward the installed optional camelCase `lastAssistantMessage` either. The pinned upstream v4.9.5 SubagentStop hook inputs therefore never reach validate_handoff on DSH, so `validate_handoff` stays shadow and parity blocked and cannot be promoted on this host. PACT declares this surface as **product scope**, not as a fabricated capability: it is listed in [`docs/platforms/unsupported.md`](unsupported.md) and in the `event.agent.stop` row's honest limit in `docs/conformance/claim-matrix.json`, with literal citations bound by `test_docs_unsupported.py`. This is a documentation declaration only: the adapter deliberately emits no runtime warning for this boundary, and the installed optional camelCase `lastAssistantMessage` on the Cordis `subagent/end` event payload is not forwarded either (its absence is not overclaimed as meaningful). The frozen audit verdict for this boundary stays the scoped `UNSUPPORTED_VERIFIED`; this declaration documents the external host limit rather than claiming parity.

**Promotion policy (all must hold).**

- **P1 emitter witness** — the event kind is declared in `adapters/dsh/lib/events.js` and emitted by the bridge
- **P2 input parity** — every reads key is produced by the bridge's argument normalisation (or the synthetic frame)
- **P3 verdict parity** — the same operation through a direct Claude frame and the DSH-synthesised frame yields the same directive set; the witness names the test
- **P4 control rendering** — a DSH sink exists for the directive kind
- **P5 fail direction** — an unreachable harness denies in enforce mode
- **P6 doctor visibility** — the row prints mode, parity and witness

No **matrix row** may claim `enforce` without `parity: proven`; a fixture that promotes one
with `parity: absent` must fail `test_gate_matrix.py`. A **runtime** profile or
activation entry may opt in to enforcing a gate the matrix has not promoted: the
gate then acts, `pact doctor` exits 0, and it reports
`gate_enforced_without_parity_runtime: <gate> (source: profile|activation|enforceGates|global)`
as a warning — runtime truth is the deployment's, while the matrix stays honest.

**Round-24 final evidence status.** Current official evidence is the final Round-24 evidence generation only when emitted and audited on the exact frozen Round-24 source tree. The installed DSH host was externally re-baselined from rc.3 to rc.4 during verification without a patch from this worktree. Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion. Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token; the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged. F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict. Other landed corrections are bounded: boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate; task-mirror hook additions preserve an own metadata key named __proto__ as an own data property; HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup; foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve; project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries; mergeOwnership accepts only an exact validated canonical foreign block before splice. These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees. Only the final official emitted-and-audited Round-24 receipts on the exact frozen Round-24 source tree establish current measured counts or eligibility; no final Round-24 count, fingerprint or receipt hash is anticipated here. As dated, scoped pre-freeze candidate observations only, the lead accepted the frozen product candidate at uncommitted baseline b4d3c9a: the owning implementers reported Node 535 tests, 535 passed, 0 failed, 0 skipped, exit 0 for the hermetic js-bridge suite (31230.54 ms) and a separate state-security hermetic --test-concurrency=1 run passed with duration 103825.486 ms; focused JavaScript runs passed 135/135 and guard-plus-integration 46/46 (guard 31, integration 15). Those are dated scoped candidate results, not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count; lead final full hermetic suites run after docs freeze/commit, and official evidence is emitted and audited on the final frozen tree. No Python product or test logic changed in this round. Measured candidate source hashes are tools.js 9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059, worker.js a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059, tasks.js 2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5, index.js 9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0 and project-memory-guard.js 96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff. The JS worker startup repair covers the warm-spawn hardening only: a typed stable WorkerSpawnError, immediate permanent child error listener, startup race waking on error or exit without unhandled rejection, cleared owned state, bounded timeout/cleanup and working repaired retry; post-warm errors are logged without discarding a healthy child. PB-2, Python warm SIGTERM SystemExit, is a pre-existing defect left untouched and out of scope in Round-24: it is not fixed, not closed_fixed and no verdict is upgraded. Process-key verification is POSIX darwin/linux/freebsd only; real ps lstart has one-second coarse resolution and a same-second PID recycle can match and fail safe as live/preserve, never as unsafe takeover. reconcile.js is unchanged; G-69 liveness reuse suppresses only optional reconciliation and grants no ownership, so no fix to reconciled PID identity is claimed. The managed-block guard matches the pinned locator for common ABSENT and canonical FOUND cases and is intentionally more conservative in three tested classes: a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries; it does not claim exhaustive equivalence beyond tested classifications. mergeOwnership rejects leading/trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice. The surgical tracked .gitattributes rules cover 153 immutable historical artifact whitespace findings without changing archived bytes; the excluded closure markdown's blank line at EOF remains its author's correction, and no final clean triple-dot diff-check or official closure result is claimed here. Historical Round-23 record, superseded by Round-24 and retained for provenance only: at that earlier freeze Round-23 comprised correction of the inaccurate Round-22 pinned-session resolver documentation truth, withdrawing the universal description that all new resolver tests were pathless typed errors, and the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. Round-23 did not change resolver production code, receipts-production behavior or installed-host code, patched no installed host, and changed no gate verdict, parity verdict or promotion. The S1 defect was in JS bestEffortPinState type-1 HTML start/end recognition using ECMAScript /iu instead of pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds: the opening <scrİpt> (U+0130) drove pinned found count 2 versus old JS found count 1, with closing and no_markers variants diverging and risking a wrong stored pin state or count. The S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 recognition for script, pre, style and textarea using explicit flag-free character classes built from Python re.I literal folds (i/I with U+0130/U+0131, s/S with U+017F, helper also k/K with U+212A though type-1 tokens do not use k); other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged, and no universal or full Python-versus-JavaScript regex or Unicode parity beyond measured type-1 literals is claimed. JS tests are added only in adapters/dsh/test/project_memory_guard.test.js: 10 named differential cases, a token matrix of 228 documents (60 positive variants plus 168 negative controls) and a deterministic corpus of 180 seeded mixed documents plus two structured positive found cases, verified against the real pinned oracle. Dated scoped pre-freeze owner and lead observations only: the owning product owner reported the targeted two-file Node run at 43 passed and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green; these are not official evidence, receipt predicates or eligibility. The cyclic negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged. The pinned-session resolver tests were always correct; Round-22 product behavior and the F-ARCH-R21-01 verified-not-defect record remain landed. Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode and records architectural concern F-ARCH-R21-01 as verified not a defect, with no installed-host patch and no gate verdict or promotion change. Existing non-final state ancestors may be owned by the current uid or root uid 0 in strict JS validation, while the final existing adapter-owned state root must still belong to the current uid and newly created directories are owned by the current user at mode 0700; a missing root beneath a root-owned platform prefix is supported, whereas root-owned existing final roots and foreign roots or ancestors are refused. Python refuses the filesystem root, requires an existing physical canonical root to be a real directory owned by the current effective uid, and permits a missing root only beneath an existing physical ancestor owned by the current effective uid or root; foreign ancestors are refused before creation. Round-21's dedicated cyclic pinned session-leaf rejection remains landed: the pinned sanitizer maps dots to underscores, so raw claude-md-baseline.json lands on the distinct underscore leaf claude-md-baseline_json and cannot collide with the dotted baseline constant; production resolver is unchanged and new tests cover both truthful classifications. Round-21's earlier same-UID-only ancestor wording and dated proof authority are historical and superseded by Round-22; Round-20's regular-leaf checks and raw baseline-loop rejection remain landed, while its withdrawn default repair and cyclic mapping remain historical. Round-19 landed strict closed affirmative legacy flat bash success compatibility admission and dual lexical-plus-canonical project-memory pinned-baseline containment; those corrections remain retained. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. Round-13 test-only evidence-fixture startup-readiness robustness corrections, with no product, receipts/runtime-production or behavior change, changed the tracked source and, together with the landed corrections below, invalidated the Round-12 official generation and earlier bindings. Round-12 root-anchor verification, `root_group_unverified` fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested `AskUserQuestion` input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result/recipient projections and whole-bundle `AskUserQuestion` identity fail-closed plus global offered-label collision protections, Round-8 hook-facing consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 repeated-EOF refusal and fail-closed handling, strict native pwsh foreground normalization and answer-projection changes remain landed behavior. The Round-21 official generation, The Round-20 official generation, The Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, The Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), the Round-4 official and older receipts, manifests, audits, dispositions, provenance and sidecar bindings are superseded historical evidence and cannot retain current eligibility. Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes remain landed behavior, as do the Round-6 external re-baseline and all Round-7/8/9/10/11/12 corrections. Round-12 root-anchor verification and fail-closed reporting corrections and retained Round-11 identity-anchored supervision and timeout live-root fallback corrections have owned runtime-supervisor unit and real-worker-handshake witnesses; Round-10 nested consent snapshots, raw-answer identity rejection, task/recipient and process-supervision corrections retain their owned JS, real-pinned-hook, real-pinned-worker and evidence witnesses; none adds a dedicated task-result/pwsh/custom-answer arm or a runtime-witness arm. Round 13 changed only owned evidence-test fixture startup readiness and wall-clock tolerances, adding no product or runtime-production behavior change, runtime predicate or arm. Round-17c/d refines the Round-17 receipt report classification, origin-gate and task/atomic-path corrections without patching the installed host or adding a runtime-witness arm or predicate. It shares across JavaScript and Python the raw policy admission rule for a present turn_stop gate: at most 200 Unicode code points with at least one code point outside the 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank; host trim or strip is not the contract; the raw validated gate drives policy and provenance while separate diagnostic sanitization may omit control characters from rendered attribution. Block and refusal selection is enforced-first: post-execute selects the first visible enforced block even after earlier shadow or off blocks and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced. At agent/turn-stopping, a validated turn_stop is first handled by its own origin gate independently of any block directives: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately suppressing steering regardless of whether any enforced block exists, using the stop directive sanitized attribution hook and gate and bounded reason rather than any block; a shadow origin always logs turn_stop_requested with shadowed:true and hostAlreadyStopping:true then continues regardless of any enforced block without suppressing that block steering; off is silent and continues; missing or null origin logs turn_stop_unattributed with gate:null and continues. A legacy, off or unattributed stop does not itself suppress later block policy. Only after those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off entry and that block alone steers using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers. The same block branch applies when no turn_stop is present. The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. The D7 runtime receipt retains its 209 predicates. The fresh controlled rc4 F05 boundary probe exercises 14 checks and the Round-24 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof. Earlier Round-17 initially centralized report classification with accurate ownership-proof propagation, added validated optional origin-gate attribution and per-origin policy for v2 turn_stop, bounded task ids and dependency references, compacted overlong atomic temporary names fail-closed, and tightened fresh D7/F05 validator gates without changing the deterministic runtime-witness contract. Round 16 hardened receipt interruption lifecycles and accurate owned-group proof propagation in owned evidence tooling, and separately hardened adapter-support forge-readiness persistence and task-mirror path handling; it added no installed-host adapter runtime or runtime-witness behavior and no runtime predicate or arm. Round 15 changed receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retained identity-anchored non-reaping supervision, added no installed-host adapter or runtime behavior, runtime predicate or arm, and left the deterministic emitted contract unchanged. As dated, scoped development observations only, the js-bridge owner reported the Round-9 full Node adapter candidate at 482/482 and the runtime-witness owner reported the Round-11 owned runtime test module at 39 passed in 36.66s with one third-party warning, while the Round-12 candidate adds four owned runtime-supervision tests for 43 in that module; no fresh complete Round-12 passing count is claimed here and neither observation is official evidence. The earlier Round-13 test-only correction had a dated evidence-core owner report of the owned evidence suite at 39 passed in 96 seconds and six CPU-saturation stress iterations returning zero; no fresh complete Round-13 passing count was claimed there. The earlier Round-14 receipt-supervision hardening had a dated evidence-core owner report of the owned evidence module at 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning, and targeted ownership tests passing across three CPU-stress runs. These were dated, scoped development observations only; no fresh complete Round-14 passing count was claimed there and those owner reports were neither official evidence nor receipt predicates. The earlier Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure hardening had a dated evidence-core owner report of the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and a dated lead report of an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning. Those were scoped development observations only; no fresh complete Round-15 passing count was claimed there and those owner reports were neither official evidence nor receipt predicates. The earlier Round 16 record-only interruption lifecycle, accurate ownership-proof reporting and separate forge-readiness/task-mirror adapter-support hardening had a dated evidence-core owner report of the owned evidence suite at 97 passed in 98.97 seconds with one third-party warning, and a dated lead precommit report of the Node suite at 496 passed; that report followed an accepted test-only fixture timing and cleanup correction that added four collected tests and changed no production receipt behavior. Those were scoped development observations only; no fresh complete Round-16 passing count was claimed there and those owner reports were neither official evidence nor receipt predicates. Earlier Round-17 receipt report authority, optional origin-gate attribution, canonical task/atomic-path bounds and fresh D7/F05 validator hardening was reported by the evidence-core owner as the candidate owned evidence suite at 129 passed in 106.03 seconds with one third-party warning; that report is a dated, scoped observation of that earlier candidate only. For Round-19, the js-bridge owner reported the full hermetic Node adapter candidate at 513 passed and 0 failed, and the runtime-witness owner reported focused Python project-memory resolver tests at 17 passed, adjacent resolver/worker suites at 86 passed with one existing third-party warning, targeted tool normalization/catalog/worker tests at 95 passed, and project-memory guard tests at 26 passed. Those are dated, scoped owner candidate observations only, not official evidence or receipt predicates. For Round-20, dated scoped owner and lead candidate observations reported the owning Python project-memory resolver tests at 24 passed with one warning in 3.35s on Python 3.14.6 and 24 passed in 4.58s on Python 3.12.7; the owner reported relevant six Python files at 93 passed on Python 3.14 and a direct real symlink-loop witness on Python 3.13.14 (Python 3.13 had no pytest module). For adapter state confinement, the owner reported with Node v26.13.1 the targeted state_confinement and state_paths candidate at 20 passed, 0 failed, exit 0 in 182.323541ms, the full hermetic Node adapter candidate at 517 passed, 0 failed in 19980.039333ms, both node --check passes, and git diff --check clean. For Round-21, dated scoped candidate observations report the owning product full hermetic Node adapter candidate at 520 passed, 0 failed; the lead's targeted Node worker_private_state candidate at 11 passed; and the Python project-memory resolver candidate at 27 passed on Python 3.14.6 and 27 passed on Python 3.12.7. On Python 3.13.14 where the pytest module was unavailable the disclosed fallback was a direct real symlink-loop witness. For Round-22, dated scoped candidate observations report the owning product full hermetic Node adapter candidate at 522 passed, 0 failed in 18,732.28 ms; the targeted state_paths candidate at 7 passed; the relevant Python group of 13 files on CPython 3.14.6 at 233 passed with one third-party warning in 26.92 seconds; the two owning Python test files on CPython 3.12.7 at 55 passed in 5.28 seconds; and a direct CPython 3.13.14 script at exit 0 reporting DIRECT_313_OK where the pytest module was unavailable, as a disclosed fallback. These are dated, scoped candidate observations only, not official evidence or receipt predicates; The earlier Round-23 truth reconciliation did not assert a fresh complete evidence-suite passing count here; earlier Round-21 and other historical owner reports are neither official evidence nor receipt predicates. The current measured arm and predicate inventory is only what the final emitted and audited Round-24 receipts record; earlier counts are never substituted for it.

The deterministic generation contract is 68 owned receipts (63 fresh-equivalent and five fresh L8) plus seven additive boundary receipts, 75 in total, with zero schema errors: 74 comparisons `match` and one honest bounded divergence `EV-L8-016` (30 of 32 frozen recorder checks passed; only `create-aliases` and `update-claim-aliases-and-drops-unapplied` failed; raw exit 1 outputs remain untouched, never rewritten as all-match or used to upgrade frozen verdicts). The separate nested runtime-witness inventory contract records just the receipts actually emitted and audited for the current final Round-24 generation as matching; local or superseded counts are not measured current evidence. Dispositions close all four audit findings as `closed_verified_not_a_defect` with zero verdict changes; external-evidence provenance records `closed_documented_external_limit`, `frozen_unchanged: true`, nine old receipts and five affected rows with zero old verdicts upgraded. Frozen audit verdicts remain unchanged. These counts and behaviors define the binding receipt only when that final official Round-24 emission exists and is audited; missing, stale, unaudited or mismatching evidence is not current proof. Actual measured results are only those in the final emitted and audited Round-24 receipts, never anticipated counts or earlier-generation values.

`merge_guard_pre` keeps its actual `enforce`/`proven` mode. Its human-maintained static `eligible: true` declaration is justified only when the final official emitted-and-audited Round-24 `EV-RUNTIME-F01-ARMS` schemaVersion 2 receipt establishes `comparison.result: match`, all emitted predicates true, the full emitted arm matrix matched pinned-hook expectations and binding to the exact frozen Round-24 source tree. The declaration is static governance metadata, never a dynamically computed result; stale evidence leaves it unjustified without rewriting it. A matching receipt is the only current proof that the deterministic fixture exercises the affirmative installed terminal arm plus exactly seven uncertain terminal arms, each carrying a success-looking viewport and preserving the wrapped raw DTO and active real token, with the broader direct-test negatives covered separately by owned tests. The Round-12 root-anchor verification and fail-closed reporting corrections, together with retained Round-11 identity-anchored supervision corrections, have owned runtime-supervisor unit and real-worker-handshake witnesses only and do not add or substitute an arm in this deterministic emitted arm matrix. The Round-13 test-only fixture-readiness change added no product or runtime-production behavior, predicate or arm. Round-17c/d refines the Round-17 receipt report classification, origin-gate and task/atomic-path corrections without patching the installed host or adding a runtime-witness arm or predicate. It shares across JavaScript and Python the raw policy admission rule for a present turn_stop gate: at most 200 Unicode code points with at least one code point outside the 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank; host trim or strip is not the contract; the raw validated gate drives policy and provenance while separate diagnostic sanitization may omit control characters from rendered attribution. Block and refusal selection is enforced-first: post-execute selects the first visible enforced block even after earlier shadow or off blocks and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced. At agent/turn-stopping, a validated turn_stop is first handled by its own origin gate independently of any block directives: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely and returns immediately suppressing steering regardless of whether any enforced block exists, using the stop directive sanitized attribution hook and gate and bounded reason rather than any block; a shadow origin always logs turn_stop_requested with shadowed:true and hostAlreadyStopping:true then continues regardless of any enforced block without suppressing that block steering; off is silent and continues; missing or null origin logs turn_stop_unattributed with gate:null and continues. A legacy, off or unattributed stop does not itself suppress later block policy. Only after those origin decisions, the separate block branch selects the first visible enforced block even after an earlier shadow or off entry and that block alone steers using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers. The same block branch applies when no turn_stop is present. The agent/turn-stopping origin log is either shadowed:true or omits shadowed and never reports shadowed:false, and a block gate or reason is never the source of an origin log. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. The D7 runtime receipt retains its 209 predicates. The fresh controlled rc4 F05 boundary probe exercises 14 checks and the Round-24 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof. Earlier Round-17 initially centralized report classification with accurate ownership-proof propagation, added validated optional origin-gate attribution and per-origin policy for v2 turn_stop, bounded task ids and dependency references, compacted overlong atomic temporary names fail-closed, and tightened fresh D7/F05 validator gates without changing the deterministic runtime-witness contract. Round 16 hardened receipt interruption lifecycles and accurate owned-group proof propagation in owned evidence tooling, and separately hardened adapter-support forge-readiness persistence and task-mirror path handling; it added no installed-host adapter runtime or runtime-witness behavior and no runtime predicate or arm. Round 15 changed receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retained identity-anchored non-reaping supervision, added no installed-host adapter or runtime behavior, predicate or arm. Missing, stale, unaudited or mismatching evidence, or any schema, predicate, missing arm or missing/stale binding mismatch, supplies no current proof and cannot justify `eligible: true`. Promotion eligibility is a human-maintained static declaration in the governance matrix, bound by owned governance docs and tests rather than enforced or verified by `audit_receipts`. The generic evidence audit validates receipt, schema, manifest, inventory, archive and closure structure only; it never reads `gate-matrix.json` or checks per-receipt gate coverage or promotion eligibility. `gates.py` checks static parity/blocker consistency only, not measured evidence coverage. Audit success therefore says nothing about whether `eligible: true` is justified, and stale evidence never rewrites live gate behavior. Owned tests, local candidate counts such as the dated js-bridge-reported Round-9 482/482 candidate or the dated runtime-witness-reported Round-11 runtime-module 39-test candidate, the superseded Round-16/15/14/13/12/11/10/9/8/7/6 official generations and earlier receipts never supply current eligibility.

External limits remain `closed_documented_external_limit` and their bounded scope does not change with the promotion of `merge_guard_pre`. `acceptance_stall_launcher` stays shadow, blocked and ineligible: a matching final official Round-24 `EV-RUNTIME-D7-CALLS` receipt verifies its emitted deterministic calls 1–6 thresholds, bounded turn-stop guidance and shadow-never-steers behavior, while a matching final official Round-24 `EV-BOUND-F05` receipt verifies the external host limit of no graceful turn-end control channel; live host/model steering remains UNOBSERVED. Each receipt is current only when emitted and audited on the exact frozen Round-24 source tree with schemaVersion 2, `comparison.result: match`, every emitted predicate true and exact-source binding; missing, stale, unaudited or mismatching evidence supplies no current deterministic proof. A matching receipt never promotes this gate given the external host limit. `validate_handoff` stays shadow, blocked and ineligible: a matching final official Round-24 `EV-BOUND-D08` receipt verifies the emitted product-scope external-limit predicates with docs-only visibility and no runtime warning. A matching final official Round-24 `EV-BOUND-F04` receipt verifies the emitted predicates for controlled installed-shaped projections, real pinned-worker controls, mapped producer kinds, installed `stopping`→`running` and workflow/upstream/unknown negative controls; live host jobs and live LLM steering remain UNOBSERVED. A matching final official Round-24 `EV-BOUND-F07` receipt verifies the emitted predicates for the adapter's conservative canonical recognizer with repeated-EOF refusal and fail-closed handling and the enforced limited-patch boundary; it covers the controlled synthetic adapter boundary only and does not upgrade `worktree_guard`, which stays shadow, blocked and ineligible for separate unproven hook-side host facts. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. Round-13 test-only evidence-fixture startup-readiness robustness corrections with no product, receipts/runtime-production or behavior change, Round-12 root-anchor verification, root_group_unverified fail-closed reporting and candidate-inventory corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 nested consent/raw-answer identity changes, retained Round-9 task/recipient and consent-bundle corrections, the Round-21 official generation, the Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official generation, the Round-16 official generation, the Round-15 official generation, the Round-14 official generation, the Round-13 official generation, the Round-12 official generation, the Round-11 official generation, the Round-10 official generation, the Round-9 official generation, the Round-8 official generation, Round-7 official generation, Round-6 official generation, the superseded Round-5 staged generation, Round-4 official and every older receipt cannot retain eligibility. The excluded claims sidecar is a supplementary Round-24 witness/provenance snapshot bound to the final official emitted-and-audited Round-24 generation when current, under plan revision 28 with audit run name `final-round24-` plus the first eight hexadecimal characters of the current frozen source fingerprint; it is never evidence, an oracle or a source of truth for the tracked matrices.

**Test and receipt-isolation boundaries.** Installed rc.4 ASAR coverage
in `adapters/dsh/test/apply_patch_oracle.test.js` is test-only. By default it
reads the installed rc.4 `parsePatch` function from the ASAR read-only in memory,
without extraction or writing, and executes that real installed parser over a
deterministic generated corpus in two real-oracle lanes: measured read-only
identity and admitted-single soundness. Every adapter-admitted single plan must be
accepted by the installed parser with the same sole target. Real-oracle
repeated-EOF agreement controls verify that both the adapter recognizer and the
installed rc.4 parser reject plain, spaced and repeated markers separated by a
blank line after an EOF-anchored hunk, while valid single-EOF controls remain
admitted. The installed parser may accept more shapes than the deliberately
conservative recognizer, so this is one-sided admitted-single soundness coverage
over the deterministic corpus, not full installed-grammar parity or a complete
adversarial proof, production behavior or gate promotion. It is a real
installed-parser differential oracle, not a live installed-host invocation,
native tool execution or host-enforcement claim. When the ASAR is absent or
unreadable, those two real-oracle lanes explicitly skip while a separate static
observed snapshot/fixture test still runs without executing the installed parser.
The Round-8 AskUserQuestion consent rules, Round-9 whole-bundle identity and
global offered-label collision protections, and Round-10 dense descriptor-only
nested snapshots and strict raw-answer identity rejection are likewise exercised
through the real pinned hooks against the adapter's hook-facing projection, not a
live desktop UI click or installed model reasoner; the projection guarantees no
universal deep clone of other nested task-argument references. Receipt fingerprinting and L8 staging
use an advisory POSIX `flock` on the worktree directory inode shared by cooperating
PACT callers (shared for discovery/hashing, exclusive for the full staging run and
cleanup), with no lock artifact written into the tree. This is advisory
isolation, not universal filesystem snapshot atomicity: non-cooperating readers or
writers can still observe the transient staging or change files during a run.
Hermetic test portability uses short socket-safe scratch `TMPDIR` roots under
`/tmp` for the macOS `AF_UNIX` path limit; production worker startup is not
exempt from that limit and now refuses overlong paths as described below. Clean
isolated test environments must explicitly use scratch user/state/XDG roots, this
checkout's absolute `python/src` on `PYTHONPATH`, the vendored plugin root, no
inherited ambient `CLAUDE_CONFIG_DIR` for Node commands and Git config isolation.
The excluded claims sidecar is a supplementary Round-24 witness/provenance
snapshot bound to the final official emitted-and-audited Round-24 generation when
current, under plan revision 28 and audit run “final-round24-” plus the first
eight hexadecimal characters of the current source fingerprint; it is never
evidence, an oracle or a source of truth for the tracked matrices.

**Round-5 hardening and process boundaries (scoped through Round-24).**
Argument and installed-result admission are descriptor-only plain JSON as
recorded in the enforcement contract and matrix: hostile accessors, exotic
prototypes/classes, proxy records, symbols and non-enumerable fields fail closed
without invoking getters or throwing, and malformed arguments cannot impersonate
an omitted terminal submit. The nested descriptor-only, read-once snapshot
guarantee is scoped to the structures consumed by the hook-facing
`AskUserQuestion` projection only; it is not a universal deep clone.
`normalizeTaskArguments` still passes nested `blocked_by` and `write_scopes` arrays by
reference, and shallow snapshots retain other nested references.

Archived receipt commands run in a fresh owned session/process group under
identity-anchored, non-reaping supervision. The leader is anchored only while
unreaped (live or zombie) by C-locale `ps` evidence `pid == pgid == leader` plus
its start token. Root exit is observed with `os.waitid(WEXITED|WNOHANG|WNOWAIT)`
without reaping. Numeric `os.killpg` TERM/KILL is sent only after positive fresh
`ps` snapshot revalidation while `Popen.returncode` is still `None`. An exited
zombie leader is retained until a fresh snapshot proves it exited or is a zombie
and no live non-zombie same-group members remain; only then does `Popen.wait`
reap it. There is no numeric PGID liveness check or signalling after reaping and
no fallback.

Earlier Round-17 updated receipt report authority and ownership-proof propagation while
retaining identity-anchored, non-reaping cleanup and the Round-16 interruption
lifecycle. The embedded runner uses one reporting classification and emission authority:
ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending
OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates
ordinary success or errors including the emit step; ordinary output is withheld whenever
termination was observed or proof is unavailable. Cleanup-failure reporting masks
SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust.
The prior broad RuntimeError pass-through is narrowed to cleanup-classified
ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait,
finalization or reporting checkpoints enters bounded anchored cleanup and produces a
truthful ProcessCleanupError or embedded reserved exit 86. Active-child and
sticky-unverified accounting is retained. A public ProcessCleanupError has
owned_group_verified True only from a fresh verified drain, actual reap, or an early
ordinary failure before the child started; wrappers copy or conservatively downgrade
that proof, the producer propagates verified versus unconfirmed diagnostics and always
preserves scratch, and exit 86 stays reserved. Only catchable handled SIGTERM and
injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native
crash, direct file-descriptor writes and hard termination remain outside it. A narrow
final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are
not universal asynchronous-signal safety.

Round-17c/d introduced a bounded embedded reporting stdout delivery observer at that
active Python-level reporting seam; Round-18 documentation-only corrections state its
lifecycle and character-count semantics accurately without changing receipts-production
behavior. In owned evidence tooling, payload serialization and the literal cleanup
failsafe are bounded in memory before attaching the embedded reporting stdout delivery
observer, which wraps only the active Python-level stdout text seam. It records
Python-level write and flush outcomes, counts Python str characters returned by strict
built-in int counts against the staged text length, and confirms delivery only after at
least one write, exact complete character counts, and a clean unambiguous flush. These
are character counts, not byte measurements: the active json.dumps default ASCII
escaping makes them coincide with UTF-8 byte counts for that active serialized payload
only, and this fact does not generalize to arbitrary Unicode text or native streams.
After attachment, failed attempts retry only while the observer reports the stream
untouched, with zero characters forwarded and no ambiguity; only a rejected write
returning strict integer zero can leave it untouched for bounded retry, whereas an
exception, non-integer, None, out-of-range or short positive count, or non-None flush
result is ambiguous and suppresses any further write. Complete confirmed delivery
returns immediately and is never retried. A writer seam claiming success without
observer confirmation while untouched breaks to a single checked direct cleanup
failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once
any positive character count was forwarded or an attempt is ambiguous, cleanup append is
suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous
ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86
without a cleanup suffix even if complete-looking characters were forwarded; partial
cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor,
pre-bound native or external writes, SIGKILL, os._exit, native crash and hard
termination are outside the observer; it is not transactional and gives no exactly-once
guarantee on a broken stream.

Retained Round-14 to Round-16 boundaries: cleanup attempts use anchored TERM, grace and
KILL under fixed absolute deadlines never reset, finite interruption budgets fail closed
as unverified ProcessCleanupError with preserved scratch beside possibly live owned
processes that may need external operator cleanup, and interrupted verified drain or
reap reports failure with verified proof rather than success. Process snapshots decode
strictly as UTF-8 and fail closed; a racing PermissionError permits drained success only
after a fresh anchored snapshot shows an exited or zombie leader with zero live
non-zombie same-group members; other signal errors fail closed; unverified PGIDs are
never numeric-signalled and there is no numeric liveness or signal after leader reaping
and no fallback. Internal retry bounds and deadlines are implementation limits, not
public timing guarantees, and this is not universal process-tree containment.

Unanchored, unverifiable, missing or malformed `ps`, already-reaped or
mismatched leaders raise `ProcessCleanupError` without numeric signalling and
preserve producer scratch/stage; the embedded runner reports cleanup failure as structured JSON
with reserved exit 86, including handled catchable interruption, and installs no
SIGTERM handler on module import. A descendant that calls `setsid` or
`start_new_session` remains unobserved and outside receipt cleanup; a detached
pipe holder surfaces `OwnedProcessTimeout`, not false success. Binary reader
threads drain stdout/stderr, preserving large output, invalid UTF-8 in captured
stdout/stderr by replacement and partial timeout output. Receipts disclose
`processGroupSupervised: true`, `processGroupAnchoring:
identity_anchored_non_reaping_unreaped_leader` and `processGroupScope` for that
verified fresh group only, with no broader process-tree guarantee. `ps` `lstart`
is a coarse textual start marker, not `pidfd` or `cgroup` ownership; if
verification is unavailable, cleanup may need operator action from the preserved
scratch. For non-L8 actual `gh` readiness probes only `GH_TELEMETRY=false` is set;
readiness is never faked with stub executables.

Earlier Round-17 also extended the separate adapter-support hardening with no gate verdict,
parity claim or promotion change. Confined atomic state writes retain predictable normal
temporary names only while the component fits, and otherwise shorten only the temporary
name to a hidden compact 128-bit-random same-directory name while leaving target and
returned paths unchanged; the same O_EXCL|O_NOFOLLOW, owned regular same-UID leaf, mode
0600, fsync and rename checks apply, automatic compact-name collision fails closed as
typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit
legacy temporarySuffix behavior is unchanged. Task-mirror ids are bounded to at most 250
trimmed safe characters; dependency references retain only valid canonical ids in
original order including duplicates and drop invalid, non-string or overlong entries
without coercion, inverse blocks derive only from valid sibling references, and
canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched.
Earlier Round-16 forge-readiness private-directory repair, unpredictable atomic write,
symlink and foreign-entry refusal, one-hour stale-temp cleanup restricted to regular
same-UID files, nonfatal readiness warning, legacy returned-path alias and
case-insensitive Git remote section/key parsing with exact remote-name fallback remain
retained, as do canonical padded-id task operations, quiet invalid reads and removals,
absent-claim no-ops and fail-closed invalid nonempty claims.

Round-20 without an installed-host
patch and with no parity, gate-verdict or promotion change. Both the existing-leaf
preflight before any temporary is created and the second leaf check after fsync and
close require a regular file after symlink refusal. An existing directory or other
non-regular leaf is rejected as typed `STATE_PATH_UNSAFE` with message `pact-dsh: state
leaf is not a regular file: <canonical target>`, without chmod, replacement or a new
persistent directory; only the owned temporary is cleaned up. At rename publication only
a native error whose code is `EISDIR` is normalized to typed `StatePathError`
`STATE_PATH_UNSAFE` with the same exact canonical-target message and the original native
`Error` preserved as `cause`; every other rename error is rethrown as the identical
original object with no guessed errno mapping. Existing compact temporary naming,
collision refusal, `O_EXCL|O_NOFOLLOW`, regular same-UID owned leaf, mode 0600, fsync,
cleanup and explicit suffix behavior remain retained. These are point-in-time path
guards without a pinned directory handle: same-UID substitution can still make
publication fail typed on the host, but it is neither prevented nor rolled back. The
`EISDIR` mapping was directly observed only on the macOS host; other errnos are
exercised only as synthetic injected objects, and deterministic instrumentation at the
fsync or rename seam is not a scheduler or multiprocess race proof.

Receipt cleanup is identity-anchored and scoped to what is actually owned or verified,
as detailed above: non-reaping anchoring only while the leader stays unreaped, numeric
signalling only after fresh revalidation while Popen.returncode is still None,
fail-closed preservation of scratch if verification is unavailable or mismatched,
Earlier Round-17 centralized receipt report classification with accurate ownership-proof
propagation and bounded interruption handling, strict UTF-8 process snapshots, reserved
exit-86 cleanup-failure reporting, and no numeric PGID liveness check or signal after
reaping or fallback. Round-17c/d corrects the turn-stop policy and shared blank-gate
contract in adapter and Python product code with no installed-host patch and no gate
verdict or promotion change. The shared raw blank set admits only a present gate with at
least one code point outside the listed 30 code points; raw validated attribution is
preserved for policy and provenance even when separate rendering sanitization drops
control characters. Emitted turn-stop log hook, gate and reason fields are sanitized,
bounded renderings rather than raw values; they may omit control characters, normalize
line endings, truncate overlong text or render a pure-control raw gate empty without
changing raw policy. At tools/pre-execute, an enforced origin logs turn_stop_requested
with shadowed:false carrying those rendered attribution hook and gate fields and a
sanitized, bounded reason only when an existing enforced deny receives bounded visible
guidance, and never fabricates a deny or guidance; a shadow origin logs
turn_stop_requested with those same rendered fields shadowed:true as diagnostic only
without guidance or altering unrelated enforced decisions; off is silent; missing or
null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a
sanitized, bounded reason. Pre-step and post-execute select enforced blocks before
shadow or off entries. At agent/turn-stopping, a validated turn_stop is handled first by
its own origin gate independently of any block: an enforce origin logs
turn_stop_requested carrying those rendered attribution and reason fields with
hostAlreadyStopping:true, omits the shadowed field and returns immediately suppressing
steering regardless of any block; a shadow origin always logs turn_stop_requested
carrying those same rendered attribution and reason fields with shadowed:true and
hostAlreadyStopping:true and continues regardless of any enforced block; off is silent
and continues; missing or null logs turn_stop_unattributed gate:null carrying rendered
attribution hook and a sanitized, bounded reason and continues. Only after those origin
decisions, the separate block branch steers with the first visible enforced block using
its own gate and sanitized bounded reason; with no enforced block, a visible shadow
block logs only the existing would-have-refused diagnostic and never steers. The
agent/turn-stopping origin log never reports shadowed:false, a block gate or reason is
never the source of an origin log, and a legacy, off or unattributed stop does not
itself suppress later block policy. The separate R17a atomic compact-name and bounded
canonical task-reference hardening remains retained as described above. These
product-support corrections are separate from receipts observation tooling and change no
parity or promotion status.

Evidence provenance is a generation-time snapshot rather than a guarantee of the final archive count. The provenance/ext-evidence.json file is produced in the earlier generation phase: its archiveVerification.objectCount is computed at generatedAtUtc before the boundary lane later archives its scripts, so it can be lower than the final bundle count. For example, the initial Round-17 provenance snapshot recorded 38 objects while the final accepted manifest and audit recorded 40. The final accepted manifest and audit are authoritative for the delivered evidence bundle, and external-evidence closure is assessed separately by dispositions and provenance. No fixed future provenance or archive count is claimed in advance, and a provenance snapshot count is never substituted for final manifest or audit counts.

The runtime-witness supervisor separately samples the process table continuously at a default 100 ms interval. Root identity is recorded only from a successful snapshot while `proc.poll() is None` positively confirms the original unreaped Popen root is live and a row has `pid==pgid==root_pid` with a ps-start; a poll status or exception skips all new root, descendant and anchor discovery for that sample while retaining earlier verified identities, anchors and accounting. The structured diagnostics distinguish `rootAnchorState: never_verified` (`rootAnchorCaptured: false`, `rootIdentityVerified: false`), `anchored` and `verified_empty` (captured and not revoked, `rootIdentityVerified: true`, including a verified-empty clear on normal exit), and `revoked` (captured but a visible root leader identity mismatch, `rootIdentityVerified: false`). `rootUnverifiedReason` is `transientSnapshotOrFastExit` when never captured and `rootIdentityMismatchRevoked` when revoked; any residual `observationError` is preserved. A normal exit whose root was never verified or was revoked is non-ok `root_group_unverified` with `groupGone: false` even when observed residual targets disappear; a final probe failure is `observation_failed`. Each observed detached group leader with `pid==pgid`, excluding our own and root groups, anchors its numeric PGID to that leader's ps-start; an observed non-leader member contributes only its exact pid+start identity, never blanket PGID ownership. Every snapshot revalidates an anchor: a visible leader PID with a different start revokes it immediately, a successful complete snapshot with no live member clears it so a known later reuse is not targeted, and PGID expansion occurs only under an anchor that still matches identity evidence. Numeric membership alone never grants ownership or adds a target. Verified anchored PGIDs are intentionally cleaned with `killpg`, including a surviving same-group member after its observed detached leader exits even if that member was never sampled itself, because the kernel reserves the PGID while live members remain. Only verified anchors authorize that numeric-group targeting; unverified numeric PGIDs are never signalled as targets. `termination.treeSnapshot.groups` is a candidate inventory of numeric groups from the pre-signal snapshot, not a list of verified anchors or proof that every entry was signalled. During forced termination for inactivity, hard ceiling or output limit overflow only, while `proc.poll()` is still `None` and the root anchor was not visibly mismatched/revoked, the supervisor directly signals the live owned root's individual PID when verified targets are unavailable or omit it. That PID is this supervisor's own unreaped child and cannot yet have been reused; this fallback never signals a numeric PGID. It is not used after root exit or reap, when poll returns a status or raises, after visible mismatch or revocation, or during normal-exit residual cleanup. A forced run whose probes never verify the root remains non-ok with `groupGone` false even if the direct individual signal killed and reaped the owned root: it reports `root_group_unverified` when disappearance and reaping are confirmed, or `termination_failed` when probes cannot confirm them. A normal exit that never established a live root anchor, or whose anchor was revoked, sends no PID fallback and no numeric PGID signal. An early exit or transient first-sample probe failure can leave a quiet same-root-group survivor unreported; the non-ok `root_group_unverified` status is fail-closed reporting, not proof of cleanup. Diagnostics include `termination.rootIdentityVerified`, `termination.rootAnchorCaptured`, `termination.rootAnchorState`, `termination.rootUnverifiedReason`, `termination.descendantObservation`, `termination.residualObservedTargets` and `termination.observationError`. This is not universal containment or absolute PID/PGID-reuse immunity. Three explicit limits remain. A descendant that detaches and is orphaned wholly between samples can survive with status `ok`. An early exit or transient first-sample failure before root capture can leave a quiet same-root-group survivor, reported non-ok `root_group_unverified` rather than as verified cleanup or a containment proof. Also, if a verified group becomes completely empty and its numeric PGID is recycled to an unrelated group whose visible leader also exits entirely between snapshots, only unrelated surviving same-PGID members remain visible; with portable `ps`/`lstart` and `killpg` they are indistinguishable from our unsampled same-group members and may be attributed to the anchored group or signalled by group until a successful snapshot observes an empty group or a differing leader. The same bounded kernel TOCTOU residual applies to both the anchored root group and observed detached-leader anchors. `ps` `lstart` is a textual one-second-granularity portable start marker, not `pidfd` or `cgroup` ownership. The supervisor still resets inactivity only on actual captured forward progress (stdout/stderr, including structured `PACT_RUNTIME_PROGRESS` lines), enforces a fixed absolute hard ceiling, preserves raw partial stdout plus a progress/watchdog diagnostic on timeout, and confines scratch to the canonical `/tmp` root while rejecting a false root-mutation claim. These are deterministic tooling facts with the disclosed external limits, not an installed-host model execution or live steering claim.

`handoff_ordering_gate` remains shadow, parity blocked and ineligible. In [`docs/roadmap.md`](../roadmap.md) the tracker rows G-39 and G-40 are DONE and G-41 is DECLARED + WITNESSED; those historical tracker states are not parity proof. DSH's normalized `team_task_update` cannot express the composite owner-plus-dependency write that the raw hook's variety branch treats as dispatch wiring. The bridge refuses that composite before evaluation (`COMPOSITE_TASK_WRITE_UNREPRESENTABLE`, independent of mode) and ordinary single-field writes proceed, so the raw variety-deny branch cannot fire from normalized frames. The F-02 advisory rendering gap is reconciled at the pre-execute sink: admitted `inject` directives render once in order through the bridge's message sink, `notify` directives only warn, and an absent or failing sink emits structured `INJECT_SINK_UNAVAILABLE` or `INJECT_SINK_FAILED` records instead of failing silently. Only a call with no pre-execute decision, no shadowed refusal and no policy-shadow refusal reaches the additive advisory sink. The landed tests in `adapters/dsh/test/pre_advisories.test.js` cover both the absent sink and a throwing sink: a throwing sink falls back to structured `INJECT_SINK_FAILED` records and keeps the allow decision; a policy-shadow refusal suppresses every additive inject and notify advisory (`adapters/dsh/index.js:1557-1570,2444-2452,2461-2464,2470-2479,2503-2595`). That reconciliation does not establish full verdict parity: P2 input parity beyond the probed frames and P3 complete DSH-frame verdict parity remain unproven, and fail-direction and doctor-visibility promotion evidence is still outstanding.

### Declared enforcement residuals

No gate is a security boundary on this platform; these are the gaps the matrix
and policy rows know about and declare rather than hide:

- **PTC (`run_code`).** DSH's sandbox confines *file writes only*: the PTC worker
  can still spawn processes and reach the network (macOS seatbelt
  `(allow default) (deny file-write*)`; Linux bwrap has no `--unshare-net`). A
  PTC program can run a force-push with no `tool.pre` event and no PACT verdict,
  so no session policy makes the channel bounded. `run_code_capability`
  therefore refuses the transport **unconditionally** in `enforce` mode; the
  default `shadow` keeps PTC usable and logs the would-deny. Direct file I/O
  inside PTC is sandbox-bounded; execution and network are not.
- **`terminal_send` staging.** The bridge always deletes any raw `command` from
  the installed argument projection and derives the gate-visible command only
  from its own string `text`, including when `submit` is false or the call is
  staged/pending, because the text is a pending execution (without that,
  stage-then-Enter would execute an ungated command; a forged raw `command` is
  never authoritative). PTY history recall and control-sequence input remain
  invisible to the gates.
- **Native dispatch.** `native_dispatch` is name-keyed and prompt-heuristic: a
  renamed host dispatch tool is invisible until live drift warns, and an
  anonymous prompt shaped like a PACT dispatch without a marker can slip. The
  heuristic also has a false-positive direction: a legitimate anonymous prompt
  that merely mentions a persona name (for example cites `pact-architect.md`)
  is denied in `enforce` mode — keep anonymous prompts free of persona tokens.
  It closes accidental bypass, not a hostile author; `pact_agent` is the
  supported path and stays rostered.
- **`cua`.** Desktop input can drive a terminal or editor that runs commands;
  the catalog marks the row exempt with that reason. Do not treat a PACT gate as
  a bound on desktop automation.
- **Auto preset co-existence (C9).** `dsh-experimental-auto-review` registers
  `tools/pre-execute` with `{prepend: true}` and runs PACT inside its `next()`.
  The reviewer's tokens are paid before PACT's gates decide, but the verdicts
  stay authoritative: a PACT deny survives a reviewer allow (the result is PACT's
  refusal), and a reviewer deny under `--approval-policy never` short-circuits
  before the bridge, so PACT's gates do not run for that call — declared, not a
  defect. In the allow/allow branch under `never` the call executes with zero
  `approval/asked` events on DSH 0.2.2-rc.5: the reviewer's ask branch is
  unreachable there, so `APPROVAL_REJECTED` is not observed (recorded in
  [`docs/review/p6-plan-mode-lane.md`](../review/p6-plan-mode-lane.md) §6). Root
  `run_code` is exempted from the reviewer by the host, so `run_code_capability`
  still sees it.
  `adapters/dsh/test/c9_coexistence.test.js` witnesses this ordering
  synthetically (class A); the real-runtime ordering remains a host-lane witness.

## Tool catalog

`adapters/dsh/lib/tool-catalog.json` declares every host tool the bridge sees:
64 tool rows (50 live, 10 packaged, 4 bridge) over the 52-name PTC bindings snapshot plus packaged,
bridge and unsupported entries. Each row records `native`, the canonical Claude tool it
maps to (or null), whether it mutates, its channel (`tool`, `dispatch`,
`ptc-transport`, `bridge`), and its policy: **gated** (some named gate's matcher
admits it and can refuse it) or **exempt** with a reason. `evidence` is
`witness`, `source` or `unverified`; the two `office_*` rows that return a temp
artifact are catalog-declared only (the copy into place is a gated Bash call)
and are the unverified rows a fresh `pact doctor` warns about. `pact doctor`
fails when a mutating canonical is neither mapped nor exempt, and warns on live
drift between the catalog and the tool definitions the bridge actually saw.

The row set also carries the native-ask surface. `exit_plan_mode` is declared
with `canonical: ExitPlanMode`, `mutating: false`, `channel: tool`,
`policy: exempt` and `nativeAsk: true`: the host owns the plan-review ask, so
PACT must not render a second one (G-16). It is `availability: packaged` and
`evidence: source` because the committed snapshot is the PTC SDK-binding list,
which structurally cannot observe a preset-scoped host tool; a `live` re-stamp
requires a recorded agent-scope capture. `nativeAsk` is a binding artifact, not
runtime config — the bridge never reads the catalog. The runtime source of truth
is `NATIVE_ASK_TOOLS` in `adapters/dsh/lib/decisions.js`, bound to these rows in
both directions by `adapters/dsh/test/tool_catalog.test.js`.

The catalog also carries `aliases[]`, three rows with the same fields as a tool
row plus their canonical target: `pwsh` → `Bash` (gated by
`merge_guard_pre`), `str_replace_editor` → `Edit` and `apply_patch` → `Edit`
(both gated by `worktree_guard`). Each is `mutating: true`, channel `tool`,
`policy: gated`, `availability: packaged` and `evidence: source`; the route
matches the canonical row, and no alias is claimed as a live observation.
`apply_patch` uses only its installed native DTO: raw arguments must be
descriptor-only plain JSON as above, a non-array `Object.prototype` or
`null`-prototype object exposing only own enumerable string-key data
descriptors; accessors, custom prototypes/classes, symbols, non-enumerables and
proxy/exotic records are rejected as limited without invoking getters or
throwing. Raw own string keys must all be in `{input, sandbox_permissions,
justification}`. Any other own key, including a legacy or forged `patch` or
`file_path`, is limited with reason `conflicting_native_fields` and zero target
**before `input` is read**; optional keys present must be strings. `input` must
be an own string recognized only through a deliberately conservative canonical
`Begin Patch` subset for one unambiguous single Add File or Update File target;
this is not a claim to accept the full installed grammar. The recognizer admits
canonical LF/CRLF lines, fixed single required header spaces, Unicode White_Space
trailing header trim (including NEL), exact path identity where characters after
the required prefix are path characters, valid Add content and Update hunks, and
correctly anchored `*** End of File` placement. At most one `*** End of File`
anchor is allowed per hunk. A repeated EOF marker after a hunk is already
EOF-anchored makes the whole patch malformed: the recognizer returns a limited
plan with reason `malformed_patch`, a bounded `targetCount` and no
`file_path`, never a second anchor or a guessed target. Plain repeated markers,
spaced markers and repeated markers separated by a blank line are all limited;
valid single-EOF controls and canonical single-target patches remain admitted. It
projects that exact path as hook-facing `file_path`. Multi-target plans,
Move/Rename/Copy/Delete, zero-target or missing/extra-space headers, leading
Unicode indentation, obfuscated NEL-hidden target lines, wrappers/heredocs,
malformed hunks/content outside a target and unsupported variants are explicitly
limited with bounded counts and never projected onto the first path. These
conservative false negatives fail closed. A synthetic legacy `{patch}` fixture is
never accepted as an installed DTO. Round-1 review showed that a warning alone
still let the native patch execute without `file_path` tracking. The corrected
bridge checks the limited plan at `tools/pre-execute` before worker, ask or next:
when `worktree_guard` is enforced it refuses with a strict
`PreToolDecision` deny whose reason starts `PATCH_TRACKING_LIMITED (` and gives
visible split-edit guidance (separate `apply_patch` calls, each with exactly one
unambiguous Add File or Update File header; no Delete/Move/Rename/Copy or
multiple files), and logs the structured `PATCH_TRACKING_LIMITED` warning. The
deny precedes worker/ask/next and covers a hostile dual-key bypass carrying both
valid `input` and a forged `patch` or `file_path`, so no native mutation occurs.
Native arguments and values stay untouched. Under shadow or mode off the call may
proceed and the adapter emits only the honest structured warning, never claiming
it was tracked. Test-only installed-ASAR coverage in
`adapters/dsh/test/apply_patch_oracle.test.js` reads the installed rc.4
`parsePatch` function from the ASAR read-only in memory, without extraction or
writing, and executes it by default over a deterministic generated corpus. Two
real-oracle lanes (measured read-only identity and admitted-single soundness)
verify that every adapter-admitted single plan is accepted by the installed
parser with the same sole target. Real-oracle repeated-EOF agreement controls
record that both the adapter recognizer and the installed rc.4 parser reject
plain, spaced and blank-line repeated-EOF forms, while valid single-EOF controls
remain admitted. The installed parser may accept more shapes than the
deliberately conservative recognizer, so this is one-sided admitted-single
soundness coverage over the deterministic corpus; conservative false negatives,
repeated malformed syntax and hidden multi-op patches remain deliberately limited,
and this is not full installed-grammar parity or a complete adversarial proof.
When the ASAR is absent or unreadable, those two real-oracle lanes explicitly skip
while a separate static observed snapshot/fixture test still runs without
executing the installed parser. This real installed-parser differential is
test-only: it is not a live installed-host invocation, native tool execution or
enforcement claim, a production path or a reason to track more files or promote
`worktree_guard`.
The runtime table `TOOL_ALIASES` exported by `adapters/dsh/lib/tools.js`
and the catalog `aliases` set must be identical: the validator rejects an
undeclared runtime alias, a catalog-only alias and a target mismatch. `pact
doctor` prints the static declaration (`tool aliases : 3 declared (...) ;
static export agreement only, live validation unavailable`) and still reports
that no fresh activation record exists, so live validation is unavailable for
that run. `ralph` and `workflow` stay their own raw `tool`-channel rows
(canonical equal to native), mutating and gated by `native_dispatch`, with
`availability: packaged` and `evidence: witness` (synthetic worker only) or
`source` respectively; neither claims native host exposure.

The `observed` block is the composition the dated snapshot came from — not the
last time the doctor ran and not a current behaviour claim: `dshVersion`
`0.2.2-rc.5`, `profile` `pact`, `agentPreset` null (deployment-scoped
mounting), `captureScope` `sdk-bindings` and `at` `2026-12-02`.
**Dated snapshot and scope warning.** The committed observation is older than
the current runtime and is **UNASSESSED** against it; it supports no current
behaviour claim and was not recaptured or re-stamped by this remediation. P6
recorded no post-repair agent-scope capture. The bridge pairs the observation
with the activation record's `tools.scope`: the
lead's `agent/created` capture reads the agent-scoped definitions view, the
`apply()` write falls back to the deployment-global view, and a later record
write never downgrades a richer capture. The scope is what lets the doctor
qualify drift — an `agent` capture makes per-row `catalog_tool_not_live`
findings meaningful, a `global` capture is reported as one structural
`catalog_capture_global_scope` warning rather than N row findings, and a legacy
record without a scope keeps the old per-row behaviour with a
`catalog_capture_scope_unknown` note. P7 recorded a real desktop agent-scope
capture (60 names incl. `exit_plan_mode`) in `docs/review/p7-catalog-capture.md`;
that P7 capture is likewise an **older catalog observation and UNASSESSED**
against the current runtime, with no current behaviour claim. `exit_plan_mode`
stays `packaged` by decision, so the committed observed block is unchanged.

## Claim matrix

`docs/conformance/claim-matrix.json` is the capability-claim SSOT: one row per
member of the `Capability` enum, recording the rung its evidence reaches
(CP1–CP6), the evidence class, the witness paths that exist today, the honest
limit, and one of three statuses — `claimed`, `unproven` or
`declared-unsupported`. It records capabilities, not gates: a row key that named
a gate, a parity value or a gate mode is rejected by the evaluator
(`python/src/pact_harness/conformance/claims.py`), so the file cannot drift into
a second `docs/conformance/gate-matrix.json`.

The committed backfill is 30 rows: 23 claimed (18 at CP5, 5 at CP3) and 7
`declared-unsupported` at CP1. The `unproven` state is defined and enforced but
empty today, because every current claim has a class-A or class-B witness run;
CP6 is reserved for the first *new* claim, so the doctor render is that rung's
mechanism while no backfilled row is stamped CP6.

`pact doctor` prints a `claim matrix` header — row counts, the rung spread, and
the **dated evidence-profile label** from the committed matrix (`pact @
0.2.2-rc.5, sdk-bindings capture`, observed 2026-12-02) — followed by one line
per row, and `--json` carries the full `claim_matrix` payload with its
`rows`, `failures`, `warnings` and `summary`. The label is the static
backfill's recorded profile (`dshVersion` 0.2.2-rc.5, `profile` pact,
`agentPreset` null, `captureScope` sdk-bindings, `at` 2026-12-02), retained
exactly and not re-stamped; it is not a fresh observation of the current host
and does not turn the dated catalog snapshot into current behaviour evidence.
Evaluator failures are doctor errors and evaluator warnings stay warnings; an
unreadable matrix is a warning, never a crash.

Since P7, `docs/conformance/witness-bindings.json` (committed, never auto-derived)
binds each capability's witness entries to their exact text: the evaluator fails
with `claim_matrix_bound_witness_missing` when a bound entry is deleted, with
`claim_matrix_bound_unknown_capability` when a binding names an unknown
capability, and with `claim_matrix_bound_schema_invalid` when a witnessed row has
no binding. The binding is enforced by
`pact doctor` (exit 1) and by the Python tests (`python/tests/test_claim_matrix.py`);
the `conformance` subcommand does not include the claim-matrix evaluator, so a
green `pact conformance` says nothing about witness identity. The binding is a
two-file contract: deleting a bound witness requires removing it from both the
matrix row and the sidecar, so a reviewer treats the sidecar edit as the evidence
deletion — it detects drift, not an authorized retraction. The two surfaces differ
in direction on purpose: the committed pair is **complete** (any witness
addition, removal, reword or duplicate requires the sidecar edit in the same
change, else a later deletion is invisible), while the **runtime evaluator stays
one-directional** (an added witness is green at evaluation time).

## State neutrality

PACT on DSH has one canonical state root, `PACT_HOME` (default `~/.pact`, or the
`PACT_HOME` variable). `docs/state-contract.md` is the committed contract: one
owner per persisted path, with the four declared Claude-compat classes being
the only writes allowed outside `PACT_HOME` for the unmodified plugin:

- `~/.claude/pact-memory/memory.db` — a compat **symlink** to
  `PACT_HOME/memory/memory.db` after migration (the vendored CLI keeps
  resolving its pinned path; rollback restores the original bytes);
- `<project>/.claude/CLAUDE.md` (and its lock) — the project memory the
  vendored hooks rewrite; lanes pin `CLAUDE_PROJECT_DIR` to a scratch project;
- `~/.claude/pact-backlog` — deliberately home-pinned by the vendored
  `get_backlog_dir()`, declared as-is;
- `~/.claude/agent-memory/` — the platform-given agent-memory root.

`pact paths` and `pact doctor` print the canonical root, the compat root
(`PACT_HOME/claude-compat`) and the resolved compat writes. Doctor owns six
state-contract errors: a memory symlink missing behind an existing canonical
store, a dangling compat link, a compat target outside `PACT_HOME`, a symlinked
canonical file or `PACT_HOME/memory` directory, a canonical store outside
`PACT_HOME`, and `PACT_TEST_MEMORY_DIR` pointing outside a temp root. `pact migrate-memory` moves
the legacy store (dry-run by default; `--apply` copies, verifies byte identity
and the vendored integrity check through a declared read-only shim, then
switches the pinned path atomically; `--rollback BACKUP_DIR` restores it).
The `state-contract` CI lane audits a fresh-HOME run with a self-test and
fails any durable write outside `PACT_HOME` except the four classes; it also
drives the migration leg on a 100 MB-shaped store. The bridge resolves its
state root from an explicit `stateRoot` config when present (not null): it must
be a non-empty string without `..` segments, otherwise a `TypeError` is thrown
and the bridge does not activate — there is no fallback. Only an omitted or
null `stateRoot` falls through to `PACT_HOME` (trimmed; empty is absent;
`..` is refused; `~` and `~/` expand against `HOME`), else `$HOME/.pact`.
The bridge exports the active root as `CLAUDE_CONFIG_DIR` only in the host
process when the variable is unset, and leaves an operator-set value alone,
logging a mismatch warning without correcting it. Hook children are different:
`runtime/env.py` `build_hook_env` always sets `CLAUDE_CONFIG_DIR` to the active
state root, overriding any inherited operator value. An operator-set value can
therefore survive in the lead's Bash environment while hooks and mirrored team
files use the active bridge state root; derive `Team config` paths and PACT
state from the active state root, never assume the shell's
`CLAUDE_CONFIG_DIR` equals it. The user's `HOME` is untouched. The
full `HOME` redirect is a test-only device (D-G), used by that lane to sandbox
every home-derived writer.

## Nightly model lane

Everything above is proven without a model. The one assertion that needs one is
a live turn with the bridge mounted, and that is what the model lane exists for:

```sh
DEEPSEEK_API_KEY=... tools/model-lane.sh pact
```

It runs one `dsh --json` turn, then requires three things: exit 0, no error
event, and the bridge's activation record. The event stream, the activation
record and the newest session transcript are copied to `.model-lane/` so a
failure can be read afterwards.

CI runs the same script nightly (`.github/workflows/model-nightly.yml`) using a
`DEEPSEEK_API_KEY` repository secret, after installing DSH from npm. Without the
secret the lane fails honestly at `MISSING_CREDENTIAL`; it is scheduled rather
than per-commit for that reason.

## Uninstall

```sh
pact uninstall dsh --profile pact
```

That removes the managed block, the compiled playbook and the bundle. The
profile directory itself is left in place because it may contain more than PACT.
For the GUI/desktop profile the same command applies
(`pact uninstall dsh --profile desktop`); only PACT's block and playbook are
removed.

## Lifecycle

**Teammate stop.** DSH exposes no host `TaskStop` tool, but the subagent service is
mounted, so the bridge maps `TaskStop` to `stop_agent`: it resolves the name,
classifies by membership first (a **live member is interrupted even with a stale
tombstone**; a non-member with a tombstone is `already_stopped`), interrupts with
ancestor authority, and removes the roster entry and writes the tombstone in one
atomic team-config write (the inbox witness removal is best-effort after it). A later send to a stopped non-member is
refused unconditionally with a stable reason; a **re-recorded (respawned) member
clears the tombstone** and is addressable again — the vendor's refresh →
`/PACT:bootstrap` secretary respawn depends on it. Only the vendor's not-found
signal maps to `already_stopped`; any other resolve error surfaces as
`STOP_AGENT_RESOLVE_FAILED` and never tombstones a live teammate. Stopping a
**non-resident** target (already gone or unresolvable) is **lead-only**: a non-lead
caller gets `UNAUTHORIZED` and the roster/tombstone are untouched. The stopped
subagent session lingers until session end (declared; `pact doctor` says so).

**Wake visibility.** Sends to mirrored members and their consumption are appended
to a per-team ledger (`PACT_HOME/pact-harness/wake-ledger-<team>.jsonl`); one
consumption confirms at most one dispatch (`messageId`-authoritative, else the
oldest compatible send). `pact doctor` reports unconfirmed wakes and a **>900 s
stale warning** — this is **visibility, not delivery proof**; DSH has no
`--teammate-mode tmux` mitigation, so the orchestrator uses a bounded `wait_agent`
protocol (list, bounded wait, at most one redundant confirm, report evidence).

**Worktrees.** The vendored worktree setup/cleanup skills are canonical on DSH.
`create_worktree` is forbidden in PACT flows because it changes the session cwd
and splits the project slug; pause records `session_paused.worktree_path`, and the
cleanup summary comes from the real `session_end` hook when the platform delivers
it (at-most-once, G-51).

**Pause, refresh, resume.** Pause writes `session_consolidated` + `session_paused`;
refresh writes their journal records and leaves `/compact` as a **human GUI step**
(then `/PACT:bootstrap`); the model cannot call the compaction service. Resume is
proven: `dsh --session-id <id>` adopts the persisted session, `SessionStart` is
emitted with `source=resume`, and the vendored `session_init`/`session_resume`
chain surfaces the paused work. PreCompact stays **declared unsupported** (no
instruction channel) and doctor prints it; recovery means re-orientation from the
journal and durable state, **not** in-context survival.

**Agent memory.** P3's declared compat #4 is the root: `~/.claude/agent-memory/PACT-<persona>/`
(0700 when created, `MEMORY.md` 0600 and seeded only when absent, symlinked leaf
refused, traversal allowlisted, idempotent). The absolute address is injected per
assembling agent — the lead sees its own, a mapped specialist its own, native or
unmapped assemblies nothing (a label colliding with a persona name still matches the
pre-existing name channel; the address itself is **session-id-keyed**, with a
**lead-direct parent-gated** pre-spawn label used once and promoted before the first
assembly). Appends go through the bridge-owned `pact_agent_memory_append` tool (G-52):
the write happens in the host process, is scope-limited to the caller's own
`PACT-<persona>` index (an unmapped caller is refused, never guessed), is
append-only so a foreign entry is never truncated, and needs no shell or sandbox
path — the CI-safe route the lifecycle lane uses instead of a scripted bash append.
`pact doctor` reports `agent_memory_root` and counts.

The acceptance lane is `tools/lifecycle-lane.sh` (+ `.github/workflows/lifecycle-lane.yml`).
Its recorded v0.10.0 close-out result was **36 checks, 0 failed / 0 not run** over a
throwaway DSH install (G-61 historical evidence), covering stop/wake,
pause/resume/refresh, host transitions (G-41: release/reassign and the declared
frame omission), worktrees, agent memory, doctor and live isolation, with a
completeness guard and an abort seam. That recorded result is historical: it is
not a fresh lane run on the current pinned v4.9.5 tree, and this document makes
no current green-run claim. Declared residuals: **G-51** (headless SessionEnd delivery at-most-once; a lost end is synthesized at the next adoption) and **G-69** (when an adopted lead session's journal last lifecycle event is a close, the bridge synthesizes the missing start -- source=adopted, synthesized=true -- so the anchor stream is complete only from that adoption forward; historical journals stay incomplete, and the synthesized start also flips the vendor liveness predicate so realign/resume-census consumers treat the session as live until G-51 reconciles the lost end, a fail-safe direction).

## Warm worker and plugin-tree identity

The bridge evaluates hooks through one warm Python worker per session. That
worker imports `<plugin root>/hooks` once and the engine caches the hook
registry for the tree, so a tree swap under a live host would otherwise be
served with stale shared modules and a stale registry. Through v0.10.1 a host
that spanned an upstream pin bump kept running the previous tree until restart;
this fix closes that gap.

The worker is now bound to a tree identity: a stat-first content digest of
`<plugin root>/hooks/**` (the registry plus the shared modules) and the pin
from a parent `harness/pact-pin.json`. A tree stamp is captured before the
import and re-checked after it; the identity itself is taken after the import,
so the worker record carries the validated post-import identity. Every request
then re-checks the cheap stamp before dispatching. When the digest or the pin moves, the worker answers
`stale-tree` and exits; the bridge stops it, starts a new worker (a fresh
socket generation unless a fixed path was configured) and retries the
evaluation once or more. An unchanged tree keeps the one warm worker, so the
warm path is unchanged in the steady state.

The worker writes `<socket>.identity.json` beside its socket for diagnostics.
`pact doctor --adapter dsh` reports a `stale_worker` warning for a live pid
whose recorded digest, pin or plugin root differs from the current tree. The
record is removed on a clean exit, including SIGTERM.

Limits, stated rather than hidden: the identity covers `hooks/**` only (an
environment read, adapter code or installed-package change is outside it); it
is a point-in-time observation (a tree that moves after the check is served
until the next request notices); the doctor sees records under its own resolved
state root, so a worker started under a different `PACT_HOME` is out of view; a
caller-configured socket path is honoured under strict parent validation below, but its namespace is the caller's;
pid ownership is checked through the recorded socket in the process command,
with liveness only where the platform cannot report it.

### Configured socket parents and operator strictness (Round 3)

Missing private state components are created mode `0700` independent of umask.
`ensurePrivateDir(..., {strictExisting})` in `adapters/dsh/lib/state_paths.js`
originally distinguished adapter-owned repair from configured operator parents; that repair default applies only to unopted low-level callers and is not current Round-24 adapter-derived startup behavior. With
`strictExisting: true`, an existing final socket parent must already be a real,
non-symlink directory owned by this user with exact mode `0700`; broader or more
restrictive modes throw typed `STATE_PATH_UNSAFE` without `chmod`. User-owned symlink
ancestors in the configured chain are refused, while root-owned platform alias
ancestors are canonicalized and never chmod'd. The low-level default `strictExisting: false` retains validation-and-repair only for
callers that do not opt into strict validation. It is not the current Round-24
HarnessWorker stateRoot-derived startup path: that path opts into the narrow
adapter-owned strict mode below, which never repairs or chmods an existing broad,
foreign, symlinked or mismatched leaf. Earlier statements treating broad derived-path
repair as the current adapter startup behavior are historical only and superseded by
Round-22.

`HarnessWorker` treats a supplied non-null/non-undefined `options.socketPath` as
configured and applies strict existing-parent validation on every worker generation,
including beneath the state root or reserved directories. Since Round-21, an
omitted/null socket path with a present `stateRoot` opts into the narrow adapter-owned
derived mode described below: it validates the canonical physical parent strictly, never
repairs or chmods an existing broad or foreign directory, and returns the raw absolute
alias spelling. The earlier broad derived-default repair statement for that current
`stateRoot` startup path is historical only and superseded by Round-22. An omitted/null
socket path without `stateRoot` retains the prior adapter-owned temporary or default
derivation without this narrow alias mode. `preparePrivateSocketPath` defaults
`configured: false` and `adapterOwned: false`; the two options are mutually exclusive
booleans. Explicit `configured` callers, direct or default CLI without opt-in and
unopted low-level helpers retain their prior strict, temporary or legacy contracts
without this alias allowance. `StatePathError` surfaces at worker start with its typed
code, path and cause through the start-failure path, not as a retryable stale-tree
response.

**Overlong socket path refusal (Round 8, N-01).** `preparePrivateSocketPath` resolves
and measures the UTF-8 byte length of the socket path before creating directories,
changing modes or spawning a worker. The OS buffer includes the terminating NUL:
the macOS/Darwin limit is 104 bytes giving at most 103 path bytes, Linux uses a
108-byte buffer giving at most 107 path bytes, and other platforms conservatively
use the 104-byte/103-byte bound. The Linux value is the platform-rule constant,
not a host probe run on this macOS machine. An overlong derived or configured path
throws the typed `WORKER_SOCKET_PATH_TOO_LONG` / `WorkerSocketPathError` naming the
path, actual bytes, buffer limit and permitted maximum bytes with guidance to
configure a shorter `stateRoot` or `socketPath`. There is no relocation, insecure
fallback directory or partial creation before refusal. `HarnessWorker` preserves
this deterministic typed refusal as a non-retryable start failure (including its
cause), so `retryStale` never retries it; valid short roots and genuine stale-tree
retries keep their previous behavior. Owned source tests witness derived and
configured overlong refusal before filesystem changes, UTF-8/NUL byte counting,
typed non-retryable start failure and real-worker startup on a short root. This is
a refusal-and-guidance safety repair, not a relaxation of the parent or scratch
boundaries and not a live-host or Linux runtime-witness claim.

Python `worker_identity.ensure_private_dir(path, *, strict_existing=False)` and
`write_identity_record(..., strict_parent=False)` retain the legacy
adapter-owned repair default only for unopted low-level callers. Since Round-21 the
adapter-derived socket startup opts into strict adapter-owned validation through
`adapter_state_root`; `write_identity_record` accepts that opt-in plus `expected_parent`
(which requires `adapter_state_root`), while operator and custom callers opt in explicitly.
`warm.serve(..., *, strict_parent=True)` is the strict operator and CLI default and
validates an existing final parent through `lstat` plus no-follow directory fd `fstat`
for effective-owner/mode without `chmod`; `pact serve` catches `PrivateDirError`, reports
it on stderr and exits `EXIT_PROBLEM` instead of repairing. `warm.spawn_worker(...,
strict_parent=False)` retains that legacy default only for unopted or generic callers.
Current Round-24 adapter-derived startup opts into strict validation and refuses an
existing broad or mismatched parent instead of repairing it. Existing same-uid
path-based TOCTOU exposure remains a disclosed
residual: these checks do not claim fd-relative atomic protection against a concurrent
same-user actor. A configured socket parent and its existing ancestors are also
operator-controlled preconditions: the operator must choose a chain that hostile
other UIDs cannot rename or replace. Earlier existing ancestors are traversed
without mode/ownership enforcement for root-owned platform alias compatibility
(such as macOS `/tmp` → `/private/tmp`); final parent checks do not secure an
attacker-writable non-sticky user-owned ancestor from a hostile local UID between
check and bind. Strict validation refuses unsafe final parents and symlinks; it
does not turn an untrusted configured directory chain into a fd-relative sandbox. Focused landed tests cover missing-parent creation under umask,
broader/restrictive/symlink/foreign refusal without chmod, and real child/CLI
propagation. Landed strict-parent behavior and separately retained legacy-repair helpers
for unopted callers are covered by owned tests with the disclosed same-uid TOCTOU
residual; no separate live-host socket-safety claim is made here.

Historical Round-22 record, accepted at that earlier freeze and retained for provenance
only: its product behavior remains landed, while its inaccurate universal description of
all new resolver tests is withdrawn and corrected by the Round-23 paragraph below.
Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent
mode without adding an installed-host patch or widening legacy helpers. In JS strict
existing-state validation, existing non-final ancestors may be owned by the current uid
or root uid 0 (for example root-owned /private/tmp platform aliases); foreign-owned
ancestors are refused before creating state or private directories or repairing them,
while the final existing adapter-owned state root must be owned by the current uid and
newly created directories are owned by the current user with mode 0700. A missing
canonical root beneath a root-owned platform prefix is supported; root-owned existing
final state roots and foreign roots or ancestors are refused. Python
_canonical_adapter_root refuses the filesystem root, requires an existing physical
canonical root to be a real directory owned by the current effective uid, and for a
missing root requires its nearest existing physical ancestor to be owned by the current
effective uid or root; foreign ancestors are refused before creation. The retained
Round-21 guarantees remain: adapter-owned mode requires the exact raw derived parent and
dsh-<pid>-<counter>.sock leaf shape; explicit configured paths, direct/default CLI
without opt-in and unopted helpers retain prior contracts; raw alias spelling is
returned for bind, identity and cleanup; JS and Python validations occur before hooks
import, after tree pin before unlink/bind, and before identity payload, dead-record
pruning or temp creation. Existing below-root symlinked parents remain typed
MIRROR_SYMLINKED_COMPONENT, while existing broad, foreign-owned, non-directory or
bad-shape leaves remain typed STATE_PATH_UNSAFE without victim mutation. These remain
point-in-time cooperating same-UID pathname checks, not inode or directory-handle
identity, openat2 atomicity, privilege separation, or TOCTOU immunity. Round-22 retains
Round-21's dedicated cyclic pinned-session-leaf rejection and records architectural
concern F-ARCH-R21-01 as verified not a defect, with no production resolver change. The
pinned PACT v4.9.5 session-directory derivation sanitizes every character outside
[A-Za-z0-9_-] to underscore, including dots; a raw public session id
claude-md-baseline.json therefore maps to the distinct underscore leaf
claude-md-baseline_json and cannot name the dotted baseline leaf
claude-md-baseline.json. A cycle at the actual dotted baseline with a reserved-looking
raw id truthfully reports the baseline message; a cycle at the actual sanitized
underscore session leaf reports the dedicated message cannot canonicalise pinned session
directory: symlink loop detected while resolving the pinned session directory, even when
the raw id contains dots. New Round-22 tests cover cyclic dotted baseline self and
multi-step cases with a reserved-looking raw id, cyclic sanitized underscore
session-leaf self and multi-step cases with that raw dotted id, and valid baseline
resolution with the session id landing at its distinct sanitized leaf. The cyclic
negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no
baselinePath and no tree or state mutation. The separate valid non-cyclic
baseline-resolution case returns status ok and ok true with baselinePath present at the
resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct
sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized
leaf and leaves the tree and state unchanged. Earlier R21 behavior remains landed:
baseline/parent and state-root cyclic messages are retained; RuntimeError classification
probes operands rather than matching exception text, keeps a distinct generic
pinned-derivation diagnostic for non-loop or unattributable failures, and reads metadata
only point-in-time without openat2, pinned handles or path-absence guarantees. The
earlier Round-21 official proof authority and its dated ownership wording are historical
after Round-22 source changes; Round-22's ancestor-ownership refinement and
verified-not-defect correction governed the then-current Round-22 socket-parent and
pinned-session-leaf classification. At that earlier freeze, Round-22 proof authority was
only the final official emitted-and-audited Round-22 receipts on the exact frozen
Round-22 source tree. These corrections change no installed host, parity verdict or
promotion. Dated owner candidate observations are not official evidence and establish no
measured count or eligibility; only final emitted and audited Round-22 receipts at the
exact frozen Round-22 source tree established that freeze measured counts. That Round-22
official proof authority was historical and superseded by Round-23; the Round-23 pinned-session resolver documentation rules that follow are historical and superseded by Round-24.

Historical Round-23 record, superseded by Round-24 and retained for provenance only: Round-23 comprised two changes on the same tracked source: first, correction of the inaccurate Round-22 pinned-session resolver documentation truth; second, the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. The pinned-session resolver tests were always correct; the earlier Round-22 universal statement that all new resolver tests were pathless typed errors is withdrawn. Round-23 did not change receipts-production behavior or installed-host code, patched no installed host, and changed no gate verdict, parity verdict or promotion. Round-22 product behavior and the F-ARCH-R21-01 verified-not-defect record remain landed and continue to govern socket-parent and pinned-session-leaf classification.

The cyclic negative resolver cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged.

The S1 product defect was in adapters/dsh/lib/project-memory-guard.js: JS bestEffortPinState matched HTML type-1 block tokens with ECMAScript /iu rather than following the pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds. Counterexamples measured against that pinned oracle include the opening <scrİpt> (U+0130), which drove pinned pin-state found with count 2 while the old JS classifier returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. The Round-23 S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 start and end recognition for the four tokens script, pre, style and textarea in adapters/dsh/lib/project-memory-guard.js, replacing /iu with explicit flag-free character classes built from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and the internal helper also encodes k/K with U+212A although the four type-1 tokens do not use k. The generic helper and tokens list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. The fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured type-1 HTML token literals.

Round-23 JS tests are added only in adapters/dsh/test/project_memory_guard.test.js. The existing pinned-oracle differential is extended with 10 named Unicode type-1 cases. A type-1 token matrix covers 228 documents: 60 distinct positive variants plus 168 negative fold controls, each with fixed independently derived verdicts cross-checked against the real pinned Python oracle. A deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases, verified against the real pinned oracle. As dated, scoped pre-freeze owner and lead candidate observations only, the owning product owner reported the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green. These are not official Round-23 evidence, receipt predicates, eligibility or final frozen-suite results. No official Round-23 receipt count or hash is claimed here.

At that earlier Round-23 freeze, proof authority was only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree. Dated owner candidate observations were not official evidence and established no measured count or eligibility; only final emitted and audited Round-23 receipts at the exact frozen Round-23 source tree established that freeze's measured counts.

## Troubleshooting

- **`did not activate` on stderr** — the profile composed but a plugin failed to
  load. Run `pact doctor --adapter dsh` and check the profile's patch block.
- **A gate that never fires** — the tool name is outside the canonical
  vocabulary. `pact upstream verify` names it.
- **`PACT harness unavailable`** — the warm worker could not start. Shadow mode
  allows the call and logs; enforce mode denies. Confirm `pact serve` can start
  with the same interpreter.

## PACT's Claude Code vocabulary on DSH

PACT's artifacts are pristine: they say Skill(PACT:bootstrap), TaskCreate,
SendMessage, Agent(subagent_type=...), and they read a Claude-shaped team roster.
The bridge maps that vocabulary instead of rewriting the artifacts:

- **Skills and commands.** The 13 command bodies are registered with the skills
  service as model-invocable skills under their un-namespaced names
  (pact-bootstrap, pact-compact, ...), and the 21 skills are registered as before.
  A generated note in the orchestrator persona tells the model that
  Skill(PACT:<name>) means the un-namespaced skill name, and that user-facing
  commands are /pact-<name>.
- **Tool names.** The same note maps TaskCreate to team_task_create,
  TaskUpdate to team_task_update, TaskList and TaskGet to their DSH names,
  SendMessage to send_message, and Agent(...) to pact_agent. Hook decoding
  already translates those names back to the canonical vocabulary.
- **Team state.** PACT's unmodified hooks read
  {CLAUDE_CONFIG_DIR}/teams/{team}/config.json and accept an inboxes/<name>.json
  witness. The bridge mirrors the session team there: the lead on session start,
  every specialist spawned through pact_agent, and the secretary inbox witness.
  A regression test proves the real bootstrap marker writer stamps
  bootstrap-complete from that mirror.
- **Session ids.** DSH ids are session-<uuid>; PACT mints team names by keeping
  only [a-f0-9-] from the first eight characters, so the prefix used to collapse
  every session to the same team. The bridge strips the prefix before
  synthesising the Claude frame, which restores uniqueness.

### Peer consultation, team config and boundary drain (PACT v4.9.5)

PACT v4.9.5 introduces peer consultation prose: teammates can discover peers,
send `update:` and `question:` messages, and wait on `awaiting_peer_response`,
whose missed-wake alarm is the vendored `missed_wake_scan` hook. On DSH these
are the adapter's declared limits, with an interim mitigation in the generated
DSH platform note, not bridge enforcement.
- **Team config path.** Compiled v4.9.5 prose keeps the `{team_config_path}`
  placeholder literal because DSH has no template engine. The lead substitutes
  `<state-root>/teams/<team_name>/config.json` manually when a team config
  exists, omits the `Team config: ...` sentence when none exists, never
  hardcodes `~/.claude`, and never assumes a fixed member count: `members[]` is
  a snapshot. Resolve the state root from the active bridge configuration: a
  present, non-null `stateRoot` must be a non-empty string without `..`
  segments or activation throws (no fallback); only omitted/null falls through
  to trimmed `PACT_HOME` (empty absent; `..` refused) and then `$HOME/.pact`.
  The host bridge exports the state root as `CLAUDE_CONFIG_DIR` only when
  unset and warns without correcting an operator-set value; hook children
  always receive the active state root (`build_hook_env` overrides an inherited
  value). An operator value can therefore persist in the lead's Bash shell, so
  derive this path from the active state root, never assume the shell's
  `CLAUDE_CONFIG_DIR` equals it.
- **Static notes, lead-carried dispatch details.** The generated DSH platform
  note is appended as a system-prompt section to the orchestrator persona
  (`registerPersona`), and a spawned DSH teammate inherits the parent's prompt
  section, so teammates do see the generated notes. The notes are static: they
  contain the literal placeholder and no resolved team-config path and no live
  roster. The lead therefore puts the concrete `Team config: <path>` line, the
  live-roster `Your peers: ...` line, and the boundary-drain instruction in
  every dispatch's task text (the Task B description), and keeps the bootstrap
  secretary spawn's `Team config: <path>` substituted too.
- **Mirrored inbox (G-70).** The `inboxes/<name>.json` files under the team
  directory are existence witnesses only and are never populated from native
  DSH messages. A teammate who sees a static empty stub must not report
  `boundary-drain: inbox empty`; they report the deliberate DSH-specific reason
  `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native DSH messages`
  and proceed without blocking. That reason extends the vendored
  `unavailable — <reason>` template/shape; it is not one of the vendored
  enumeration's listed cases (no team-config path, missing file, read error),
  and no hook parses `boundary-drain`, so the extension breaks no runtime
  parser. This is not a real drain; the lead's Directive-Reflection Check
  remains the backstop.
- **Peer-wait alarm timing and teammate roster (G-71).** The vendored
  `missed_wake_scan` hook runs on `UserPromptSubmit` and `SessionStart`. DSH
  delivers its output at the lead's next prompt and at startup/resume, not at
  the compaction instant: `PostCompact` directives and the `SubagentStart`
  `peer_inject` output are discarded. A stale wait can therefore arrive deferred
  at the next prompt/startup. PACT's vendored spawn-time `session_init` injects
  no peer roster on DSH: the hook runs under the child session id and resolves
  no lead-derived mirrored team config, so no peer list is injected at spawn,
  and no compaction-time roster refresh is promised. DSH's native
  `list_agents` tool remains available to a PACT teammate for peer discovery,
  but it is not PACT roster delivery; the lead's dispatch task-text
  `Your peers: ...` line from the live roster is a PACT dispatch convention
  that must be repeated in every Task B description.

**Known Claude-only prose is declared, not silently rewritten (P5, G-15,
landed).** The compiled playbook carries 15 ToolSearch mentions and 135 direct
`python3` invocations at PACT 4.8.42 (131 at 4.8.41) — 15 in the compiled bodies, while
`playbook.json` shows 16 because the generated platform note adds one. The
compiler pins both counts in a declaration registry
(`playbook/prose_declarations.py`): declared occurrences are absorbed with a
rationale and undeclared ones still warn; a count change fails the test suite,
not `pact playbook build` (which still exits successfully). A dsh build now emits **zero warnings** and one note (the excluded
`telegram-setup` command), so the install warnings are zero.

The live end-to-end ritual is proven. A real model, given PACT's persona in a
fresh DSH profile, invokes the bootstrap skill, creates and updates the shared
task, spawns the secretary through pact_agent, and the unmodified marker writer
stamps bootstrap-complete; the run ends with the secretary briefing delivered.
CI asserts this on every dispatch in the model-bootstrap-ritual job.

## Orchestration acceptance

tools/orchestration-lane.sh installs a throwaway profile and runs one real dsh
turn, in one of two modes:

- **Keyless (default).** A scripted Anthropic-Messages provider answers the
  transport, so the sequence is deterministic and needs no key. It asserts: dsh
  exits 0 with PACT-OK; the run called the pact-bootstrap skill; it used the
  shared task board; it called pact_agent; the mirrored roster contains the
  secretary; the marker writer wrote bootstrap-complete. CI runs it as
  orchestration-bootstrap.
- **Real model (PACT_ORCH_REAL=1).** The same lane with the scripted provider
  disabled, against DEEPSEEK_API_KEY. CI runs it as model-bootstrap-ritual and it
  passes: the model invoked the bootstrap skill, created and updated the task,
  spawned the secretary, and the marker was written.

Two DSH facts this lane exposed, both now handled by the bridge: DSH mounts its
services after plugin load, so registrations wait with ctx.inject; and the
team_task_* tools are per-session opt-in, so the bridge selects Agent Teams for a
PACT lead (config teamTasks). The profile patch also pins the interpreter that
can import pact_harness.

### Goal loops and long waits

PACT's bootstrap cadence is **per session and per re-attach** (resume,
compaction, team-config loss) — it is not re-run per goal round. When the lead
waits on a long external job (e.g. a CI lane taking 40-50 minutes), it must wait
on a **structural watcher** that fires on the job's completion; answering each
goal round with a no-op turn spams the trajectory and burns context without
advancing the work. When the wait is long, the user-side lever is to **pause the
goal**.

## DSH task-board adaptations

DSH Agent Teams task board is close to PACT task model, but three seams need an
explicit adaptation on this platform:

- **Task-tool fallback is deliberately absent (G-21).** DSH mounts
  `dsh-agent-team`/`dsh-tool-agent-team` unconditionally in every dsh-base
  profile, so PACT's fallback trigger never fires; with Team mode off the board
  itself raises `TEAM_DISABLED`, so a bridge-owned board could only compete with
  the host board. The bridge never emulates it. If a profile ever lacks the
  packages, the activation record reports `services.agentTeams: false` and
  `pact doctor` errors `task board unavailable: agentTeams is not mounted; the
  G-21 amendment is void and the fallback tools are required` — which voids the
  amendment and resumes the fallback work.
- **Ownership order.** The board only reassigns a task to an owner that is
  already a continuable descendant of the lead. PACT canonical order (create a
  task, assign it to the named specialist, then spawn that specialist) cannot be
  executed literally for a not-yet-spawned agent: the lead creates the task and
  spawns the specialist first, then assigns the task or lets the specialist
  claim it. In shadow mode the dispatch gate records the ordering as
  no_task_assigned and does not block, and bootstrap still completes with the
  marker on disk.
- **Managed project memory.** DSH runs each subagent as its own session, and all
  sessions share the checkout, so the vendored session_init hook rewrites the
  Current Session block of .claude/CLAUDE.md. The bridge classifies an agent
  whose session header origin is subagent as a teammate, so the hook lead-only
  writes stay with the lead and a child session no longer replaces the block
  with its own team id. The bridge also no longer mirrors a subagent-origin
  child into a child-named team: pact_agent records the real specialist under
  the lead team, and the child agent/created event is a no-op for team mirrors.
- **Merge approvals.** PACT’s vendored merge guard mints an authorization token
  only when the hook-facing `AskUserQuestion` result carries an exact selected offered
  approval for its question. DSH’s native tool returns an array of `{id, selected}`
  answers plus optional free-text custom answers. The adapter creates a fresh
  hook-facing projection and leaves native/model-facing arguments and result untouched.
  Round-10 snapshots descriptor-only and reads once the nested structures
  actually consumed by this projection: `questions`, each question's optional `options` array
  and each option record, `answers`, each raw answer record and each optional raw
  `selected` array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with `options` snapshotted and `multiSelect` projected), while raw-answer fields beyond `id`, `selected` and `custom` are ignored for projection. Any failure returns the
  whole original result as `{value}`, with no partial dictionary, mint or consumption.
  This scoped guarantee is not a universal deep clone: `normalizeTaskArguments` still
  passes nested `blocked_by` and `write_scopes` arrays by reference and shallow
  snapshots retain other nested references. Round-9 whole-bundle validation is
  retained and strengthened in Round-10: `questions` and `answers` must both be nonempty
  plain arrays, and every question must be a strict plain descriptor-only record
  with own nonempty string `id` and own nonempty string `question` text. Any malformed,
  non-plain or empty identity anywhere, or any duplicate `id` or duplicate exact
  question text anywhere in the bundle including unanswered or skipped entries,
  makes the whole projection return the raw `{value}` with no partial dict, mint or
  consumption. Each raw answer must also be a strict plain record with an own
  nonempty string `id`; any malformed answer record, missing, blank, non-string,
  duplicate or unknown answer `id` fails the whole bundle closed to raw `{value}`, never
  a partial mapping or fallback to the first duplicate. Only after that whole-bundle
  question and answer identity preflight are answers matched to unique question
  identities.
- **Merge approvals (continued).** Among own plain-data descriptor mode fields, only
  both `multi_select` and `multiSelect` absent or literal boolean false is proven
  single-select; any true, nonboolean/null/number/string, conflicting value or
  malformed/non-plain question fails closed to hook-facing `multiSelect: true`. Valid
  snake_case true/false projects camelCase true/false without mutating native records.
  Offered string option labels from all plain projected questions, answered or
  unanswered, form one global offered-label union used for collision protection, so
  tagged output for one question never becomes raw exact-label consent for another.
  Raw `selected` is read once from its strict descriptor-only array snapshot and
  retains only truthy strings; an explicitly present `selected` that is not a strict plain
  array fails the whole bundle closed. Nonblank string `custom` is preserved
  verbatim including surrounding whitespace; absent, non-string or whitespace-only
  custom is absent, and an answer with neither retained selected strings nor nonblank
  custom is skipped. Without custom, raw selected-only becomes an ordinary clicked
  offered label only when the answered question is proven single-select, has no
  duplicate offered string labels and the raw `selected` snapshot has exactly one
  nonempty string. An exact offered label wins; otherwise it is restored only if
  exactly one offered label strips to the submitted string under installed rc.4’s
  case-insensitive Recommended-suffix regular expression accepting ASCII parentheses or
  fullwidth parentheses and recommended or 推荐 with optional surrounding whitespace.
  Zero or multiple normalized matches are tagged; duplicate offered labels never permit
  raw-click. Every other selected-bearing answer, including multi-select even with one
  clicked label, multi-element/mixed/trailing-empty or malformed selected, unoffered or
  ambiguous labels and duplicate-label questions, is tagged. Tagged selected-only uses
  `[PACT selected] ` plus retained selections joined with comma-space; custom-only uses
  `[PACT custom answer] ` plus raw custom text; mixed uses `[PACT selected] ` plus
  `selected.join(', ')`, then `; [PACT custom answer] `, then raw custom text. If a
  tagged or custom base equals any label in the global offered union, append
  ` [collision N]` for the smallest integer N starting at 2 that avoids the whole global
  union. Tagged answers therefore never equal an offered label and selected-bearing
  answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes
  a token. An ordinary proven single-select click on an exact offered label, or an
  unambiguous Recommended restoration to the original offered label, can mint, and
  successful guarded Bash merge consumes the token; multi-select, duplicate-label,
  ambiguous or custom-bearing answers cannot mint and pinned refusal mints or consumes
  nothing. Real pinned `merge_guard_post` and real pinned-worker tests confirm these
  cases, including duplicate/malformed identity bundles returning raw and minting
  nothing, safe distinct controls, collision protection against global offered
  labels, and Round-10 nested accessor/proxy/exotic-array and raw-answer identity
  failures that return raw without invoking getters, minting or consuming. These are
  hook-facing tests, not live UI clicks or a claim that the installed host emits
  those malformed shapes. Dict keys including prototype-named question text are own
  enumerable data properties with no prototype pollution.

- **Teachback and HANDOFF transport.** The native team_task tools expose no
  metadata field, so the bridge registers `pact_task_metadata`, which merges PACT
  metadata (teachback_submit, handoff, variety, intentional_wait, signal types) into
  the mirrored task file. The mirror is write-through from the board and preserves
  metadata verbatim across later board revisions, so a teachback or HANDOFF written
  before a completion survives the completion that consumes it. A handoff written
  after completion still dispatches once. The remaining seam is dispatch ordering:
  the board only reassigns to an existing descendant, so the lead creates and spawns
  before assigning; shadow mode records that ordering as `no_task_assigned` without
  blocking bootstrap.
- **Dependency semantics are not authoritative.** The task projection derives
  dependency wiring only from authoritative installed fields (`blocked_by` array on
  `set_dependencies`, `blocked_by` on create); other raw dependency claims are
  ignored. DSH does not resolve a
  completed blocker: a dependent task can stay `ready:false` with a completed id
  in `blockedBy`, and reassignment pre-sets `in_progress` regardless of the
  dependency edges. The bridge therefore treats `blocked_by` as declared intent,
  scopes it to `team_task_create`/`set_dependencies` (G-42), and never claims the
  host will resolve the graph.

## Terminal commands

DSH's terminal tool drives a PTY, so an agent-issued terminal command is a shell
command that PACT's Bash gates must see. The bridge canonicalises `terminal_send`
as a Bash call and always deletes raw `command` before deriving
`tool_input.command` from its own string `text` alone — including
`submit: false` and staged pending calls — so pre-execute gates see the command
that will run. This command projection does not assert completion.

Result retirement is a separate affirmative-result contract. For that strict
affirmative installed foreground success DTO with affirmative native input, the
adapter retires the token immediately. A foreground `terminal_send` result's
viewport becomes the canonical Bash stdout shape only for the strict plain
installed rc.4 DTO with exactly `kind`, `viewport`,
`waitReason`, `sessionStatus`, `truncated`: `kind: "foreground"`, string
`viewport`, boolean `truncated`, `waitReason: "session_exit"`, and a plain
`sessionStatus` with exactly `kind`, `exitCode`, `signal` where `kind` is
`"exited"`, `exitCode` is integer zero and `signal` is `null`. The native input
must be a trustable original plain JSON record read descriptor-only from raw
arguments, with own string `text` and either own `submit === true` or no own
`submit` property at all (lookup yields `undefined`, so the installed default
`true` submits); a present own `submit: undefined`, inherited value, `false`,
any other value or untrusted accessor/proxy/exotic raw arguments does not qualify.

The exactly seven uncertain terminal arms exercised by the official runtime-witness
receipt contract are: (a) exited with nonzero `exitCode: 1`; (b) still-running
`inferred_idle`; (c) `waitReason: "timeout"` while running; (d) timeout with
exited status `kind: "exited"` and `exitCode: 0` (non-`session_exit`
`waitReason`); (e) exited with non-null signal `SIGTERM`; (f) explicit input
`submit: false`; and (g) contradictory `waitReason: "session_exit"` with exited
running status. Each uncertain arm carries a success-looking viewport and
preserves the wrapped raw DTO and active real token. Direct owned tests additionally
cover broader negative shapes: present own `submit: undefined`, `null`, `0`,
`1`, `"true"` or `false`, inherited or non-object submit; missing, extra or
mistyped keys; non-plain or prototype records; nonzero or non-integer exit;
non-null signal; wrong kind, waitReason or status; and non-string viewport or
non-boolean `truncated`. All non-affirmative results stay wrapped and never
retire the token. Background, promoted and other calls keep the opaque value
wrapper on purpose: a dispatched command is not a completed run and must not be
read as a successful one. Raw native arguments and results remain untouched.

Three limits are inherent to this path and are not defects: text the user types
directly into a terminal is outside the tool event path; a PTY can change
directory after the frame's cwd is recorded, so a hook that consults cwd sees the
session cwd; and interactive programs continue running between sends, which no
per-send frame can represent.
