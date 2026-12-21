# pact-harness

A platform-neutral harness that runs [PACT](https://github.com/Synaptic-Labs-AI/PACT-Plugin) on any agentic coding platform.

PACT is a Claude Code plugin: an orchestrator plus twelve specialists, a
PREPARE → ARCHITECT → CODE → TEST cycle, a task board, persistent memory, a
durable journal, and 35 hook registrations across 29 modules. This repository
makes that same core installable elsewhere — starting with DeepSeek Harness —
without forking or patching it.

## How it works

The harness treats Claude Code's hook protocol as the internal ABI:

1. A platform adapter normalises its native event into `pact.event.v1`.
2. The runtime synthesises Claude-shaped stdin and environment, then runs the
   **vendored, unmodified** hook.
3. The hook's stdout and exit code are decoded into `pact.directive.v1`.
4. The adapter renders those directives back into the platform's own decision
   model.

The core stays unmodified, so upstream's own suite remains the regression oracle
and an upstream release is a submodule bump plus a conformance run.

## Install

The harness runs on Python 3.12 or later. From a checkout:

```sh
git clone --recurse-submodules <this repo>
cd pact-harness
pip install -e python
pact doctor
```

From PyPI:

```
python -m pip install pact-harness
```

That installs the CLI and the Python library. The hooks themselves are the
vendored PACT tree, which is part of a harness checkout rather than the wheel, so
a bare pip install reports the plugin root as unresolved: use a checkout, or
point `PACT_PLUGIN_ROOT` at a PACT tree. `pip install -e python` installs the CLI and the bridge from source.

### DeepSeek Harness

```sh
pact install dsh --profile pact
dsh --profile pact "implement the feature"
```

That creates a bootable profile from the shipped `headless` template, links the
bridge into it, compiles PACT's personas, commands and skills next to the
profile, and writes a managed block into the profile's patch layer. A fresh
install runs in `shadow` with its default `enforceGates` selector naming two
proven gates, `merge_guard_pre` and `git_commit_check`; see
[mode](#enforcement-mode). The profile, the
patch block and the compiled playbook are all removable with
`pact uninstall dsh --profile pact`.

The bridge bundle is published on npm as `@pact-harness/dsh` for earlier releases; for
**v0.11.1** the npm publish job succeeded but registry propagation was pending at
close-out, so v0.11.1 npm availability is not claimed verified (see
[CHANGELOG.md](CHANGELOG.md)). A profile adds the package directly with
`dsh plugin --profile <name> add @pact-harness/dsh`. `pact install dsh` additionally
compiles the playbook (personas, commands, skills) next to the profile and writes the
enforcement block.

Full quickstart, including how to prove the installation without a model key:
[docs/platforms/dsh.md](docs/platforms/dsh.md).

### Kimi Code

Kimi Code uses a per-user managed plugin and the warm PACT worker. The certified
host receipt is CLI 2.10.0 with Desktop 1.7.0 (embedded core 2.10.0); CLI binary
SHA-256 `79689722e5d41b23d05fec4b566133e83f3a5a33a768a6c26ef0ee0459304391`.
Start in an isolated home while evaluating an update:

```sh
WORK=$(mktemp -d /tmp/pact-kimi.XXXXXX)
mkdir -p "$WORK/home" "$WORK/kimi" "$WORK/state"
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" \
  PACT_HOME="$WORK/state" \
  pact install kimi-code --mode shadow --main-agent pact-orchestrator
HOME="$WORK/home" KIMI_CODE_HOME="$WORK/kimi" \
  PACT_HOME="$WORK/state" pact doctor --adapter kimi-code
```

Launch the main session explicitly as `pact-orchestrator`, use ACP or Desktop for
the full Stop/SessionEnd lifecycle, and run exactly one specialist at a time.
The adapter derives **T2**. Native permission approval remains necessary for
high-assurance use because a hook that cannot launch or times out fails open.
Plugin commands are version-sensitive; the managed assets support explicit
command-shaped Skill invocation as the fallback. See
[docs/platforms/kimi-code.md](docs/platforms/kimi-code.md) for the parity
matrix, MCP coordination contract, update receipts and selective uninstall.

### MCP platforms

```sh
pact mcp serve
```

Any client that speaks MCP over stdio can call `pact_event`, `pact_gate`, the
memory tools and the journal tools. This is the honest advisory tier: the tools
report what PACT thinks, and nothing on this path can veto a tool call. See
[docs/platforms/mcp.md](docs/platforms/mcp.md).

Platforms that read an `AGENTS.md` file can also have the policy and the skills
installed into the project:

```sh
pact install generic --target .
```

See [docs/platforms/generic.md](docs/platforms/generic.md).

### Claude Code

The default is unchanged: keep using the PACT plugin as it is. The harness does
not replace it and does not intercept it; it ships the same pinned core and a
`pact` command that, invoked bare, still launches
`claude --agent PACT:pact-orchestrator` exactly as upstream's launcher does.

There is also an opt-in bridged mode that routes every hook through the harness,
gated on a byte-parity check across the 53-cell corpus:

```sh
pact install claude-code --mode bridged --target ~/.pact/claude-bridged
```

See [docs/platforms/claude-code.md](docs/platforms/claude-code.md).

## Commands

| Command | What it does |
|---|---|
| `pact doctor` | Report what is actually wired: adapter, tier, registry, pin, transport, and GitHub readiness. Exits non-zero when a claim cannot be backed; the GitHub row is warning-class and never an error. |
| `pact install dsh` / `pact uninstall dsh` | Install or remove the bridge in a DeepSeek Harness profile. |
| `pact install … --venv` | Also create the memory CLI's virtual environment under the state home. |
| `pact install generic` / `pact uninstall generic` | Write the managed `AGENTS.md` section and link the skills for an advisory platform. |
| `pact install claude-code` | Native mode (nothing to install) or `--mode bridged --target DIR`, gated on byte parity across the 53-cell corpus. |
| `pact install kimi-code` / `pact uninstall kimi-code` | Install or selectively remove the per-user Kimi managed plugin; use `--mode shadow|enforce` and `--main-agent pact-orchestrator` for lead-aware PACT operation. |
| `pact hook HOOK` | Run one hook against one frame and print what it did (add `--raw` for the process result). |
| `pact migrate-state --to DIR` | Move a state root, refusing a partial move; a canonical memory store moves with the root and the compat link is re-pointed atomically. |
| `pact migrate-memory --to DIR` | Move the legacy home-pinned memory DB behind a declared compat symlink (dry-run by default; `--apply`; `--rollback BACKUP_DIR` restores the original bytes and verifies resolution). |
| `pact capabilities` | The adapter's declared capability set and derived tier. |
| `pact paths` | Every resolved path, including the upstream-pinned memory location. |
| `pact memory status` | The memory backend's location and whether a store exists (never opens it). |
| `pact conformance` | Run every hook registration against the corpus; all 35 must be covered and understood. |
| `pact corpus harvest / replay` | Record the corpus verdict matrix for a tree, then replay it against another to name what moved. |
| `pact upstream inspect / diff / verify / check` | Extract the upstream surface, grade a change L0–L4, check a tree still fits, and report how far the pin is from the latest release. |
| `pact dev link --plugin DIR` / `pact dev unlink` | Run against a working checkout instead of the pin; `doctor` reports the override and whether that tree is dirty. |
| `pact playbook build --platform dsh --out DIR` | Compile personas, commands, skills and protocols for a platform. |
| `pact mcp serve` | Advisory tools over MCP stdio. |
| `pact serve` | The warm hook worker the bridge uses. |

`pact doctor` also reports a **github readiness** row, so an agent that sees an
unverifiable GitHub ref can tell "GitHub/auth is temporarily broken" apart from
"the thing genuinely is not there". It runs `gh` with a short timeout (no HTTP
client) and prints one of four states with a one-line reason:

- `ready` — `gh` is installed, authenticated, and a cheap reachability call
  answered. `ready` adds no warning: healthy GitHub leaves the doctor green.
- `unauthenticated` — the credentials are absent or rejected. A failed auth
  probe is never trusted on its own: the row re-probes reachability
  independently (`gh api --method GET /rate_limit`), and only a *reachable* API
  with failed auth is `unauthenticated`. *Reachable* means the API answered: a
  GitHub auth phrase, or an HTTP 401/403 corroborated by a GitHub URL in the same
  message — a bare 401/403 can be the proxy's own status and is not evidence that
  GitHub answered. When `gh` has no credentials at all it refuses client-side,
  the row says `unauthenticated` and records that reachability was not tested.
- `unreachable` — the network path failed: a timeout, a network-shaped `gh`
  error, or any failure after a successful auth check. A failure that is neither
  a network class nor GitHub auth evidence (for example a proxy 502, or a bare
  proxy-origin 401/403) is `unreachable` with the captured text, so the
  ambiguity is visible in the reason rather than guessed away.
- `unavailable` — no executable `gh` on `PATH`, or `gh` is present but cannot be
  executed (for example a file that fails to exec).

Every non-ready state is exactly one warning: the row is warning-class, never an
error, and never affects the tier gate. It is also doctor-only — no other command
runs it, no bridge decision consults it, and forge itself remains untracked.
`PACT_GH` overrides the command path (tests drive fake `gh` scripts through the
real classifier).

Two honest limits are recorded here rather than hidden: `gh`'s stderr wording is
version-dependent, so the classifier re-probes reachability instead of trusting
the auth probe's text and reports a labelled ambiguity when neither probe is
decisive; and the reachability probe assumes `gh api --method GET /rate_limit`
stays cheap and accessible (the endpoint answers anonymously upstream; `gh`
still needs credentials to issue the call).

Bare `pact`, or `pact` with flags only, passes through to the upstream Claude
Code launcher. That is deliberate: upstream documents symlinking its own `pact`
onto `PATH`, and a harness that claimed the name and then errored would break
every existing user.

## Enforcement mode

A fresh DeepSeek Harness install runs in global `shadow` with a default
`enforceGates` selector naming two gates: every gate computes and journals its
verdict, and only `merge_guard_pre` and `git_commit_check` act from the first
session. Both have `parity: proven` in the
[gate matrix](docs/conformance/gate-matrix.json). `git_commit_check` reads
`tool_input.command`, which DSH supplies under the identical key.

`merge_guard_pre` reads that key too, but its parity is not inferred from key
identity: a merge approval is one-use and its retirement happens in
`merge_guard_post` after the guarded tool result. Its actual default runtime mode is
enforced and the adapter lifecycle behavior is proven by landed tests. The
installed DSH executable was externally re-baselined from `rc.3` to `rc.4`.
Round-31 is the controlling truth and truth-test reconciliation for the merged PR #64 delivery. It integrates origin/main's Kimi Code host support and current contracts into this DSH behavioral parity remediation branch while preserving both sides: main's Kimi adapter, parity inventory, documentation and tests remain in force alongside the branch's DSH adapter, runtime contract, parity witnesses, remediation record and carried limits. Round-31 introduces no new gate verdict, parity verdict or promotion: merge_guard_pre retains enforced/proven, the shadow and blocked gates retain their recorded modes and eligibility, and all frozen verdicts, closure vocabulary and dispositions remain unchanged. Before this documentation and truth-test reconciliation, landed commit b55e481 aligned Kimi Code legacy failure framing with the DshAdapter boundary: a mapping tool error with a string message projects that string verbatim under error and sets is_interrupt to the boolean is_interrupt when present or true otherwise, including empty or whitespace-only string messages and without leaking extra error metadata; a non-mapping error or a mapping without a string message contributes neither error nor is_interrupt key so the failure frame stays fail-closed and cannot retire through a malformed failure or fabricate tool output. The canonical event retains its original error mapping untouched. That is a bounded Python Kimi adapter serialization correction with contract and adapter tests, not a new installed-host capability, not a DSH hook-parity claim for Kimi, and not a promotion of any DSH gate. The contract tests bind Kimi and DSH legacy failure frames to byte-identical output, confirm non-mapping inputs are omitted defensively and confirm no tool_response is fabricated. The Round-31 merged-tree truth reconciliation itself changes documentation, canonical matrices, truth tests and the measured Python collection ledger only after that landed product fix; it claims no fresh installed-host, live UI, LLM, model or merge observation. Round-30 official receipts, audited bundle, supplementary sidecar and all earlier official generations are historical and withdrawn as current proof or eligibility after these merged-tree edits; the excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization. Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen merged delivery source tree and commit. A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. Sidecar handling fails closed on claimed-current mismatches and recognizes history only for explicitly superseded or verified older self-consistent snapshots; it never supplies current proof. Its generic post-emission name is final-round NN with the live fingerprint first eight hexadecimal characters as suffix for the actual final round; no future fingerprint, label, receipt hash, count or eligibility is hardcoded or anticipated as evidence here. The Python collect-only count is freshly re-measured after these truth edits and recorded only in the test ledger and handoff; pre-emission receipt and fingerprint freshness failures from edited tracked truth are expected consequences of invalidation and reported candidly, never suppressed or worked around. All earlier accepted limits are carried unchanged. The F-ARCH-02/F-04 original stronger user/model-visible warning requirement remains UNMET as delivered because the installed host lacks a safe non-waking idle warning channel; only structured operator/developer logger.warn diagnostics exist and F-ARCH-02/F-04 remains documentation-only. PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of scope, neither closed_fixed nor upgraded. D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible: structured intent and guidance diagnostics only, never an installed-host graceful turn end. D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning. EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades. merge_guard_pre keeps its actual enforced/proven mode and its human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all emitted predicates true, the full emitted arm matrix matched and exact-source binding. Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative. The official deterministic F01 and D7 fixtures do not positively exercise the Kimi legacy failure projection or the Round-29 disposal-race and malformed-custom cases. Live installed-host jobs, live LLM steering, interactive UI clicks and other explicitly unobserved reach remain unobserved; none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.

**Historical Round-30 record, superseded by the Round-31 record above and retained for provenance only.** At the earlier Round-30 freeze, Round-30 was the controlling truth and truth-test reconciliation for the accepted documentation-only correction RT29-DOC-01, which corrects stale malformed-custom AskUserQuestion consent prose so controlling truth matches the already-landed and correct Round-29 adapters/dsh/lib/tools.js behavior. It changes no product code in JavaScript or Python, no installed-host behavior, no receipts-production behavior, no runtime arm, predicate or witness, no gate verdict, no parity verdict, no promotion and no closure verdict. Python and JavaScript product behavior are unchanged; no fresh product test pass or final official evidence count is claimed or invented for Round-30. At the Round-29 freeze the product behavior was already correctly described by the Round-29 active summary and matrix note, but older living reference paragraphs in README.md, the manual portion of docs/platforms/dsh.md and the retained non-historical product-design Acceptance paragraph in docs/plans/dsh-behavioral-parity-remediation.md, together with old narrative inside gate row merge_guard_pre witness and claim veto honestLimit, still treated every non-string custom as absent. Round-30 corrects only those active truth passages, canonical matrices and truth tests; explicitly historical older revisions in the plan remain unchanged as dated historical record, and truthful labelled Round-29 product records remain retained. The corrected contract is exact. Only an omitted/undefined custom, null, or a string custom that is empty, blank or whitespace-only is absent for raw-click eligibility. Nonblank string custom is preserved verbatim including surrounding whitespace and is tagged alone or with selections, never raw-clicked. A malformed non-string, non-null custom value such as an object, number, boolean or array is distinct from absence: alone with no retained selected strings it is skipped and unmapped; beside any retained selected string, including a genuine single-select exact offered label, it bypasses both exact offered-label raw submission and Recommended-suffix raw restoration and falls through to the existing collision-safe selected-only tag beginning [PACT selected]. Collision suffix safety against all offered labels across the bundle is retained, the malformed custom value is never serialized into the answer, and tagged output never emits the raw offered label so pinned merge_guard_post exact-label handling cannot treat it as a user click or mint consent. Recommended-suffix restoration is valid only when custom is omitted/undefined, null or an empty/blank/whitespace-only string. Nonblank string custom alone or mixed is preserved and tagged as before, multi-select remains tagged, input and answer DTO snapshots remain deterministic and unchanged, and native/model-facing DTOs remain untouched. A fully empty answer with neither retained selected strings nor nonblank string custom is skipped. This is JavaScript adapter normalization only and does not change merge authority, enforce policy or gate verdict; no new live host, model, UI or merge claim is made, and the earlier controlled consent arms do not claim a new malformed-kind runtime witness. The Round-29 accepted JavaScript-only product corrections remain in force unchanged, including the bounded turnStopsInFlight cleanup of in-flight turn-stopping continuations on session disposal before retained turnSteerState guard deletion and the malformed-custom consent hardening in answersByQuestion; the Round-28 synchronous disposal deletion remains historical and incomplete for the asynchronous race. The official deterministic runtime fixtures F01 and D7 do not positively exercise the Round-29 disposal race or malformed-custom kinds; Round-29 dated candidate JavaScript observations are historical and nonofficial, and no new runtime arm, predicate, witness, durable host graceful ending or fresh Round-30 product test count is supplied. Truth tests now assert the corrected absent-versus-malformed distinction positively across active docs and matrices and reject as stale the old assertions that non-string custom is absent or that malformed custom beside a selection returns a raw offered label; negative controls forbid upgraded witness or official counts. This documentation-only correction changes the tracked truth tree fingerprint, so the Round-29 official receipts, audited bundle, supplementary sidecar and all earlier official generations are historical and withdrawn as current proof or eligibility after these edits. No final Round-30 count, fingerprint, receipt hash or run binding is anticipated or invented here. Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit. A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. Its generic post-emission sidecar name is final-round NN with the live fingerprint first eight hexadecimal characters as suffix for the actual final round; no future fingerprint or label is hardcoded as evidence, and no future receipt hash or eligibility is anticipated in advance. The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization. All earlier accepted limits are carried unchanged. F-ARCH-02/F-04 original stronger user/model-visible warning requirement remains UNMET as delivered, with only structured operator/developer logger.warn diagnostics and the documentation-only classification. PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains unfixed and out of scope, neither closed nor upgraded. D7 and acceptance_stall_launcher under EXT-F05 remain shadow, blocked and ineligible with structured intent and guidance diagnostics only, never an installed-host graceful turn end. D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning. EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades, and all frozen verdicts and closure vocabulary remain unchanged. merge_guard_pre keeps its actual enforced/proven mode and its human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all predicates true, the full emitted arm matrix matched and exact-source binding. Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative. Live installed-host jobs, live LLM steering, UI clicks and other explicitly unobserved reach remain unobserved; none of these bounded truth corrections is a generic absolute parity or universal guarantee claim.

**Historical Round-29 record, superseded by the Round-30 record above and retained for provenance only.** At the earlier Round-29 freeze, Round-29 was the controlling truth and truth-test reconciliation for the accepted JavaScript-only remediation hardening of two bounded adapter paths: in-flight turn-stopping continuation cleanup on session disposal and malformed custom answer consent normalization. It adds no new installed-host capability, graceful turn ending, authority, denial, guidance, steering-policy, merge-policy, gate-verdict, parity-verdict or promotion change. Python product is unchanged and no full Python pass is claimed for Round-29. In adapters/dsh/index.js, wire keeps a turnStopsInFlight Map from a verified raw session id to the Set of records for that id's currently pending agent/turn-stopping handlers. Each invocation registers its own local record; its finally block removes only that record while the Map still points to the record's own Set, deleting the Map entry only when that current Set is empty. On a verified session/disposed event, cancellation synchronously marks every record in that id's current Set cancelled, clears the Set and removes the Map entry before deleting the retained turnSteerState loop guard. A running old handler checks cancellation after awaiting listBackgroundJobs, after awaiting the hook ask/evaluation, immediately before calling steer, and after awaiting steer before inserting a guard. A disposed old pending handler discards late job or ask results, never steers the disposed agent and never reinserts or overwrites the guard or tracking for a fresh session reusing the same verified raw session id and turn. Fresh same-id tracking stays independent even while multiple old handlers remain pending, and one sibling handler finishing cannot untrack another handler. There are no per-id tombstones or permanent cancellation entries after disposal: only a still-running handler retains its local cancelled record, and the Map entry is already removed. Unverified, null or blank ids retain the prior no-guess behavior. An already-dispatched steer cannot be retracted through the host API; if it rejects the adapter may log the sink failure and sets no guard. An already-invoked steer promise that never settles holds only the cancelled local record until settlement, while its Map entry is already gone, so this is not a per-id Map leak. There is no new adapter timeout, host cancellation or graceful installed-host turn ending. Existing hook authority, denial, guidance, steering policy and live-session loop-guard semantics are unchanged. The Round-28 synchronous key deletion on disposal is historical and superseded as incomplete for this asynchronous race by the bounded Round-29 in-flight cancellation; Round-29 still removes only the verified disposed id's own exact turnSteerState key and retains separate compactionSummaries cleanup. In adapters/dsh/lib/tools.js, answersByQuestion now treats only omitted/undefined, null, or a string custom value, including a blank or whitespace string, as absent for raw-click eligibility. An explicit malformedCustom condition rawCustom!==undefined && rawCustom!==null && typeof rawCustom!=='string' guards that path. A malformed non-string, non-null custom value such as an object, number, boolean or array beside a valid selected offered label bypasses both exact offered-label raw submission and recommended-suffix raw restoration. It falls through to the existing collision-safe selected tag beginning [PACT selected], without serializing the malformed custom content into the answer, and retains collision suffix safety against all offered labels across the bundle. It therefore never emits the raw offered label, so pinned merge_guard_post exact-label handling cannot treat it as a user click or mint consent. Malformed custom with no valid selection stays skipped and unmapped. Omitted, null or blank-string custom with a genuine single-select exact offered label still produces the raw click; recommended-suffix restoration remains valid only when custom is absent, null or blank string. Nonblank string custom remains preserved and tagged as before, multi-select remains tagged, input and answer DTO snapshots remain unchanged and deterministic, and the raw native DTO is untouched. This is JavaScript adapter normalization only: it does not change merge authority or enforce policy. Prior controlled consent arms do not claim a new malformed-kind runtime witness; owned unit tests cover the Round-29 hardening. No new live host, model, UI or merge claim is made. Coverage is deliberately bounded. Deterministic controlled async tests with fakeCtx and owned and full JavaScript regressions, including the malformed custom unit cases, exercise these two JavaScript-only changes. The official deterministic runtime fixtures F01 and D7 do not positively exercise the new disposal race or the new malformed-custom kinds; Round-29 adds no runtime arm, predicate or live-host witness. The D7/F05 lane remains shadow, blocked and ineligible under its external host limit: structured intent and guidance diagnostics only, never an installed-host graceful turn end. Accepted dated candidate files are adapters/dsh/index.js, 150977 bytes, SHA-256 c938b16891e31ea7cf0922525ec895fcb1978a67e01eec5a2a5a19bc41958bb2, +62/-4; adapters/dsh/test/turn_stopping.test.js, 69860 bytes, SHA-256 6c3b614754fd7dd726b7f1344682191a5fd223bb97357bcf97ecaecc56c003c3, +165/-0; adapters/dsh/lib/tools.js, 54457 bytes, SHA-256 2f0a29358485369d41a798e8114fc731408047c46faf98f3d73150f9417c70e4, +13/-9; and adapters/dsh/test/tool_normalization.test.js, 222815 bytes, SHA-256 5318c34d69c4d7b2267697767d82543d5c5aaef43379d7f9ff077c790c11233d, +95/-0. These are dated accepted-candidate observations, not official proof. Reported observations: five new async disposal-race tests were recorded failing before the fix; the final hermetic full Node run passed 553 tests with 0 failed, 0 cancelled, 0 skipped and 0 todo, exit 0 and duration 27110.3045 milliseconds, up from the prior 546; focused tool_normalization passed 68, exit 0, duration 4375.32 milliseconds, and focused turn_stopping plus turn_stop passed 49 when measured before the disjoint tools edit. Python collection is re-measured after truth edits and recorded only in the ledger and handoff; candidate JavaScript counts are nonofficial and no self-measured test output establishes official evidence. All earlier truth and limits are retained. The F-ARCH-02/F04 original stronger user/model-visible warning requirement remains UNMET as delivered with only operator/developer logger.warn diagnostics and no visible warning, steering or prompt. PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains unfixed and out of scope, neither closed nor upgraded. D08 validate_handoff remains a product-scope documentation-only external limit with no runtime warning. EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades. merge_guard_pre keeps its actual enforced/proven mode and its human-maintained static eligible:true declaration is justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all predicates true, the full emitted arm matrix matched and exact-source binding. Generic audit is structural only and never certifies eligibility; stale evidence never rewrites live modes; F-TR-01 remains declarative. The excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization. The Round-28 official receipts and supplementary sidecar are historical after these tracked Round-29 edits and supply no current proof or eligibility. Current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit. A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. No final Round-29 count, fingerprint or receipt hash is anticipated here.

**Historical Round-28 record, superseded by the Round-29 record above and retained for provenance only.** At the earlier Round-28 freeze, Round-28 was the controlling truth and truth-test reconciliation for the accepted JavaScript-only session-disposal cleanup, correcting an internal turn-steer loop-guard lifecycle leak with no new installed-host capability, authority, guidance, steering-policy, gate-verdict, parity-verdict or promotion change. At session/disposed the adapter now derives disposedSessionId only through verifiedSessionIdOf({session}), accepting only the raw nonblank string at agent.session.id, and deletes that exact verified key from turnSteerState; the existing compact-on-disposal cleanup of the separate compactionSummaries prefix map is retained. The turnSteerState guard deletes only the exact verified disposed Session.id: there is no prefix sweep for this guard, no cross-session deletion and no widened identifier, fallback or sanitization rule; prefix-overlapping live session ids keep their independent entries. Live-session loop-guard behavior is unchanged: the guard remains keyed by the verified session id plus current turn state, stop_hook_active is true only for an already-steered guard in that same live turn, the turnless guard resets at pre-step, and a successful enforced steer records that steer. After its own session is disposed, a later stop bearing that disposed session's old turn identifier is fresh again because its entry is gone and an enforced block may steer again; disposal emits its existing session.end notification and changes no policy branch. The accepted fakeCtx regression session_disposal_drops_only_its_own_retained_turn_steer_guard proves both a disposed session and a prefix-overlapping live session start fresh, steer once, and become guarded on their second same-turn stop; disposal then permits the disposed session's old-turn enforced steer again while the prefix-overlapping live session still retains its guard without a second live steer. This is unit-level context behavior only: it creates no new installed-host graceful turn-end control, no live-host or model turn is ended gracefully, and no runtime-witness predicate or installed-host disposal claim is added. Accepted candidate files are adapters/dsh/index.js, 148576 bytes, SHA-256 d5a1f8a8a23e5bf2af162a33bb46cf6c1bac30499b0a143d4eceda5e61f551bf, and adapters/dsh/test/turn_stopping.test.js, 62430 bytes, SHA-256 164424db6cad0fb49fcae16ebad60292370005619f84622f6a0b7376edcddb3e; both are dated accepted-candidate observations, not official proof. Reported candidate observations: the pre-fix targeted witness failed because post-disposal stop_hook_active was true rather than false; post-fix focused agent checks passed 44, and the full hermetic Node run passed 546 of 546 tests with zero failed, skipped, todo or cancelled and duration 15500.901083 milliseconds, exit 0 and empty stderr, one more test than the prior 545. Python product was not changed and no full Python pass is claimed for Round-28; the final measured Python collection count after truth-test edits does not alter product behavior or establish official evidence. The previously accepted Round-27 official receipts and supplementary sidecar are historical after these tracked truth edits and supply no current proof or eligibility; current proof remains only the newest final official emitted-and-audited evidence on the exact frozen delivery source tree and commit. All earlier truth and limits are retained: the F-ARCH-02/F04 original stronger user/model-visible warning requirement remains UNMET as delivered with only operator/developer logger.warn diagnostics and no visible warning, steering or prompt; PB-2 pre-existing Python warm SIGTERM SystemExit remains unfixed and out of scope, neither closed nor upgraded; D7/F05 stays shadow, blocked and ineligible external guidance only with no graceful installed-host end; D08 remains docs-only external without runtime warning; EV-L8-016 remains the sole honest raw divergence; AF03 through AF06 remain verified-not-defect without upgrades. merge_guard_pre keeps its actual enforced/proven mode and human-maintained static eligible:true declaration justified only by newest final official emitted-and-audited F01 schemaVersion 2 evidence with comparison.result match, all predicates true, the full emitted arm matrix matched and exact-source binding; generic audit is structural only and never certifies eligibility, stale evidence never rewrites live modes, and the excluded supplementary sidecar is never proof, oracle, truth, closure or eligibility authority and requires separate post-emission authorization. No final Round-28 count, fingerprint or receipt hash is anticipated here.

**Historical Round-27 record, superseded by the Round-28 record above and retained for provenance only.** At the earlier Round-27 freeze, Round-27 was the controlling truth reconciliation for the accepted JavaScript-only turn-stop diagnostic provenance correction. The product defect was diagnostic only: at tools/pre-execute the turn_stop_unattributed branch hardcoded gate:null even though the attribution gate was already validated, sanitized and bounded; it now logs that existing gate. At agent/turn-stopping one const gate = attribution.gate ?? null is declared once and reused by requested enforce, requested shadow and unattributed diagnostics; requested fields are identical and only the unattributed hardcoded null changes to that validated attribution gate. The same bounded fields code, boundary, hook, gate and reason and the same enforce/shadow/off/unattributed branches, originMode selection, decisions, guidance, steering, deny and sink behavior remain unchanged. A missing or null legacy stop gate still logs gate:null. The logged gate is the rendered attribution: controls may be omitted, a pure-control gate renders as empty, mixed gates retain non-control text and a valid 200-code-point astral emoji gate remains intact. Raw policy attribution still selects origin policy. This is diagnostic provenance only, grants no authority, promotes no gate and adds no graceful host turn-end capability. Scope qualification: normalizeConfig rejects invalid configured gate modes including null or an unrecognized value; the defect required an embedder-held or mutated already-normalized runtime settings object trusted by wire(), not a normal configuration acceptance claim, and the fix relaxes no validation. Named regressions unattributed_pre_execute_reports_validated_gate_without_granting_invalid_mode_authority and unattributed_turn_stopping_reports_validated_gate_without_suppressing_enforced_steer cover explicit null and unrecognized runtime modes while an existing enforced deny still refuses without fabricated guidance and an unrelated enforced block still steers once. The accepted product change is JavaScript-only: adapters/dsh/index.js (148122 bytes, sha256 4f4539dbadeb96e0e6af63be4c875ff5fdb151e921485a5f431ecb7fddc41a0b, +5/-4), adapters/dsh/test/turn_stop.test.js (66086 bytes, sha256 041f607f9b4f5a2bd79c1c15d3cc3cc72c8b4a3bc0c66bd8a8a8c2dc18b7b011, +114) and adapters/dsh/test/turn_stopping.test.js (60467 bytes, sha256 0122787711bb754339faf9d6245d31503079cf34d68a62b7a2f4277fec77bad1, +123/-1): three files, +242/-5. Reported dated candidate observations before these truth edits are scoped history and nonofficial: agent hermetic focused run 43 passed; agent full Node suite 545 of 545 passed, 0 failed, 0 skipped, 0 todo, 0 cancelled, exit 0, duration 19762.982834 milliseconds, two tests above the prior 543 baseline; Python collection is re-measured on the final truth-test candidate and reported only as a measured candidate census. This truth reconciliation changes owned documentation, matrices and truth tests only and itself causes no product, installed-host, gate verdict, parity verdict or promotion change. Round-24 and Round-26 substantive landed truth is carried forward; PB-2 remains explicitly unfixed and out of scope, not closed_fixed or upgraded, and F-ARCH-02/F-04 remains truthful documentation of operator/developer logging only with the original stronger user/model-visible warning criterion UNMET. Evidence from the Round-26 final generation and its corrected supplementary sidecar is historical after these tracked edits and supplies no current proof or eligibility until a fresh final emission. Current proof and eligibility still rest only on the newest final official emitted-and-audited receipts bound to the exact frozen delivery source tree and commit; missing, stale, unaudited, dirty or mismatching evidence supplies none, and dated candidate counts above are not official evidence or promotion proof.

Historical Round-26 evidence and landed-behavior record, superseded by the Round-27 record above and retained for provenance only. Round-26 was the controlling truth and governance reconciliation after fresh review of the delivered Round-24/Round-25 record. This docs-truth reconciliation itself changes owned documentation, matrices and truth tests only: no product or installed-host behavior change from these truth edits, no gate verdict or parity verdict change and no promotion. Separately, state-security accepted a bounded ownership-lock product correction in the same delivery (F-COLD25-01, below); it changes no gate or parity verdict and claims no closure or promotion. Round-24 bounded landed corrections and truthful external limits are carried forward as delivered behavior; PB-2, the pre-existing Python warm SIGTERM SystemExit defect, remains explicitly unfixed and out of Round-24 scope, not closed_fixed and not upgraded. The original stronger requirement for a user/model-visible honest warning when the optional jobs service is missing, throws or rejects is UNMET as delivered: installed DSH offers no safe non-waking idle user/model-visible channel. The adapter delivers only structured operator/developer deps.logger.warn diagnostics with code JOBS_SERVICE_UNAVAILABLE; entries remain null, background_tasks is omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Operator/developer CRON_COVERAGE_UNSUPPORTED and steer-sink or refusal diagnostics are likewise not user/model-visible warnings. Agent.steer is supported continuation for a real enforced pinned block, not a missing-service warning. This is truthful documentation remediation, not an implemented visible-warning repair; the original criterion is not retroactively weakened, and no verdict is renamed or promoted. Generic current proof and eligibility rest only on the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit; a later final generation supersedes earlier official proof as historical, while missing, stale, unaudited, dirty or mismatching evidence supplies no current proof or eligibility. A test-only truth-expectation alignment may be re-emitted as a new final generation of the same delivery round; Round-25 two test-only alignments are historical examples. merge_guard_pre keeps its actual enforce/proven mode; its human-maintained static eligible:true declaration is justified only by that newest final official emission establishing the schemaVersion 2 EV-RUNTIME-F01-ARMS receipt, comparison.result match, all emitted predicates true, its full emitted arm matrix matching pinned-hook expectations and binding to the exact frozen delivery source. Eligibility is static governance metadata bound by owned docs and tests, never enforced or verified by audit_receipts; the generic audit is structural only and never reads gate-matrix.json or certifies eligibility. Stale evidence never rewrites live modes. Receipt-fingerprint mode canonicalization covers regular files only: a regular file uses Git-style mode 100755 when its lstat mode has the owner-execute bit (S_IXUSR) and 100644 otherwise, so raw read/write permissions, group/other execute bits, setuid/setgid/sticky bits and checkout umask do not alter that class. Every other recorded kind, including symlinks, directories/gitlinks and absent entries, retains its original raw worktree mode or absent marker verbatim; portability across clean checkouts is therefore scoped to regular files and same-layout nonregular modes, and a real gitlink mode may vary with checkout umask and is not normalized by this rule. The supplementary excluded sidecar is never proof, oracle, truth or closure authority; truth tests no longer silently demote a mismatched artifact claiming a current final generation, and recognize historical status only when the artifact explicitly declares it superseded. Dated candidate observations below remain scoped, nonofficial history; only the newest final official receipts on the exact frozen delivery source establish current measured counts. Accepted Round-26 state-security product correction (F-COLD25-01, separate from this docs-truth reconciliation): a real pre-fix reproduction showed a New York holder being stolen by a Tokyo contender because processStartIdentity inherited TZ in ps lstart. On darwin/freebsd processStartIdentity now delegates to the bounded pinned LC_ALL=C TZ=UTC observeProcessStartToken and emits ps-lstart-utc:<validated canonical token>; new recognized lock records use identityKind=process-start-canonical. Linux numeric /proc starttime remains linux-starttime:<digits> (leading-zero-free, bounded to at most 30 digits), and legacy numeric Linux process-start remains comparable. Legacy unpinned ps or arbitrary or wallclock alive records fail closed as held_by_live_or_reused_owner. A canonical holder whose live observer returns null or malformed data, throws, or reports a different family yields held_by_live_owner; only definite ESRCH or a same-family canonical token mismatch can reclaim. If the probe is unavailable at creation, the record uses wallclock-fallback wall:<now>, which never becomes stale while the owner is alive. The public API, release token and atomic guard paths are unchanged. Accepted files: adapters/dsh/lib/project-memory-guard.js sha256 b542d84d4f0929be42b31abc69b43fc10c75e3d0e7050a231714b88abe7ee6a2, 103699 bytes, +56/-17; adapters/dsh/test/project_memory_guard.test.js sha256 71eb19d52952c3393a7bd7f9f494cbb4f1e08e6f39834c090f6f4f06df0b7246, 192222 bytes, +312. Accepted tests add four Round-26 regressions plus a canonical assertion: a real child New York/Tokyo holder survives; legacy, unknown, probe-unavailable, real reuse and dead-owner cases are covered including conditional Linux branches. Owned guard+integration tests reported 50 passed exit 0; the agent full Node suite reported 539 passed exit 0 and the lead independently reran the owned 50/50 green. Runtime was measured on macOS darwin; Linux numeric branches are conditional and unexecuted here, and no Linux runtime claim is made. This is a bounded ownership-lock correction, not a universal guarantee, closure or promotion claim.

Historical Round-23 record, superseded by Round-24 and retained for provenance only: Round-23 comprised two changes on the same tracked source: correction of the inaccurate Round-22 pinned-session resolver documentation truth and the S1 JavaScript pin-state type-1 HTML block Unicode parity fix described below. It did not change resolver production code, receipts-production behavior or installed-host code, patched no installed host, and changed no gate verdict, parity verdict or promotion. The cyclic negative cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged. The pinned-session resolver tests were always correct; Round-22 product behavior and the F-ARCH-R21-01 verified-not-defect record remain landed. Round-22 refines ownership checks for the Round-21 adapter-owned strict socket-parent mode and records architectural concern F-ARCH-R21-01 as verified not a defect, with no installed-host patch and no gate verdict or promotion change. Existing non-final state ancestors may be owned by the current uid or root uid 0 in strict JS validation, while the final existing adapter-owned state root must still belong to the current uid and newly created directories are owned by the current user at mode 0700; a missing root beneath a root-owned platform prefix is supported, whereas root-owned existing final roots and foreign roots or ancestors are refused. Python refuses the filesystem root, requires an existing physical canonical root to be a real directory owned by the current effective uid, and permits a missing root only beneath an existing physical ancestor owned by the current effective uid or root; foreign ancestors are refused before creation. Round-21's dedicated cyclic pinned session-leaf rejection remains landed: the pinned sanitizer maps dots to underscores, so raw claude-md-baseline.json lands on the distinct underscore leaf claude-md-baseline_json and cannot collide with the dotted baseline constant; production resolver is unchanged and new tests cover both truthful classifications. Round-21's earlier same-UID-only ancestor wording and dated proof authority are historical and superseded by Round-22; Round-20's regular-leaf checks and raw baseline-loop rejection remain landed, while its withdrawn default repair and cyclic mapping remain historical. Round-19 landed the strict closed legacy flat bash success compatibility admission and dual lexical-plus-canonical project-memory pinned-baseline containment corrections retained below. Round-17c/d refines Round-17 with the shared raw blank turn_stop gate admission code-point set, enforced-first block/refusal selection and independent per-origin turn-stopping policy with truthful host-enforcement logging, and bounded embedded stdout delivery observation with partial or ambiguous delivery reported as cleanup failure at reserved exit 86 in owned evidence tooling, with no installed-host patch, no graceful-turn-end claim and no gate verdict or promotion changes; Round-17 adds strict optional origin-gate attribution on v2 turn_stop with per-origin policy handling in the adapter/Python contract and runtime, bounds and canonicalizes task-mirror ids and dependency references while making overlong atomic temporary names compact and fail-closed in adapter support code, and centralizes receipt report classification with accurate ownership-proof propagation and strict fresh D7/F05 validator gates in owned evidence tooling, with no installed host patch, no graceful-turn-end claim and no gate verdict or promotion changes. Round-16 adds record-only receipt interruption checkpoints with accurate owned-group proof propagation in owned evidence tooling and hardens confined atomic forge-readiness persistence and canonical task-mirror path handling in adapter support code, with no installed host patch and no gate verdict or promotion changes. Round-15 adds receipt process-group cleanup interruption-boundedness, strict process-snapshot decoding and reserved cleanup-failure exit handling corrections with no installed-host adapter or runtime behavior change. Round-14 adds identity-anchored non-reaping receipt process-group supervision corrections with no installed-host adapter or runtime behavior change. Round-13 test-only evidence-fixture startup-readiness robustness corrections, with no product, receipts/runtime-production or behavior change, Round-12 explicit root-anchor verification state and truthful root_group_unverified reporting corrections, Round-11 identity-anchored runtime supervision and timeout live-root fallback corrections, Round-10 descriptor-only nested AskUserQuestion input snapshots, strict raw-answer identity validation, owned process-group supervision scope and observed-descendant runtime cleanup corrections, Round-9 task lifecycle result and native-recipient projections, whole-bundle AskUserQuestion identity fail-closed handling and global offered-label collision protection, Round-8 hook-facing consent-projection corrections and deterministic refusal of overlong worker AF_UNIX socket paths, Round-7 parser, pwsh and answer-projection changes, the Round-6 external host re-baseline and Round-5 descriptor-only argument admission, owned-process cleanup, progress-aware runtime supervision and reclaim-guard safety changes changed the source and invalidated earlier official receipts and bindings. Under the generic proof policy, current proof is the newest final official emitted-and-audited `EV-RUNTIME-F01-ARMS` evidence bound to the exact frozen delivery source tree and commit, establishing: schemaVersion 2, `comparison.result: match`, all emitted predicates true and its full emitted arm matrix matched pinned-hook expectations, bound to that source. Missing, stale, unaudited or mismatching evidence supplies no current proof. The runtime-witness deterministic suite exercises its full emitted arm set: the affirmative installed terminal arm plus exactly seven uncertain terminal arms, each carrying a success-looking viewport and preserving the wrapped raw DTO and active real token; the exact seven arm shapes and the broader direct-test negatives are listed below. These are the deterministic measures a matching official receipt verifies. The Round-22 official generation, The Round-21 official generation, The Round-20 official generation, the Round-19 official generation, the Round-18 official generation, the Round-17c/d official generation, the Round-17 initial official, the Round-16 official, the Round-15 official, the Round-14 official, the Round-13 official, the Round-12 official, the Round-11 official, the Round-10 official, the Round-9 official, the Round-8 official, the Round-7 official, the Round-6 official, the Round-5 staged (never official), Round-4 official, Round-3 official, Round-2, Round-1 `rc.3` and flat-only receipts are superseded historical evidence and cannot retain eligibility. The receipt runs the real adapter wire through the real `HarnessWorker` and pinned pre/post hooks against fresh-state synthetic DSH-shaped envelopes and covers the full arm matrix. Round-12 explicit root-anchor verification state and truthful root_group_unverified reporting corrections and retained Round-11 identity-anchored runtime ownership corrections have owned runtime-supervisor unit and real-worker-handshake witnesses; Round-10 nested-consent, raw-answer identity and process-supervision corrections and the retained Round-9 task/recipient and consent-bundle corrections have owned JS, real-pinned-hook and real-worker witnesses. Round 13 changed only owned evidence-test fixture startup readiness and wall-clock tolerances, with no product or runtime-production behavior, no runtime predicate or arm. Round 16 hardened receipt interruption lifecycles and accurate owned-group proof propagation in owned evidence tooling, and separately hardened forge-readiness and task-mirror adapter support code; it added no installed-host adapter runtime or runtime-witness behavior and no runtime predicate or arm. Round-17c/d refines the Round-17 receipt report classification, origin-gate and task/atomic-path corrections without patching the installed host or adding a runtime-witness arm or predicate. It shares across JavaScript and Python the raw policy admission rule for a present turn_stop gate: at most 200 Unicode code points with at least one code point outside the 30-code-point blank set U+0009 through U+000D, U+001C through U+0020, U+0085, U+00A0, U+1680, U+2000 through U+200A, U+2028, U+2029, U+202F, U+205F, U+3000 and U+FEFF. U+200B is nonblank; host trim or strip is not the contract; the raw validated gate drives policy and provenance while emitted turn-stop log hook, gate and reason fields are sanitized and bounded renderings rather than raw values: they may omit control characters, normalize line endings, truncate overlong text or render a pure-control raw gate empty, without changing the raw gate used for policy. At tools/pre-execute, an enforced origin appends bounded visible guidance once only to an existing enforced deny and logs turn_stop_requested with shadowed:false carrying those rendered attribution hook and gate fields and a sanitized, bounded reason, never the raw gate, and never fabricates a deny or guidance when none exists; a shadow origin logs turn_stop_requested shadowed:true as diagnostic only without guidance or altering unrelated enforced decisions; off is silent; missing or null origin logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and gives no guidance or suppression. Block/refusal selection is enforced-first: post-execute selects the first visible enforced block even after earlier shadow or off blocks and uses the first visible shadow only as fallback diagnostic; pre-step rejects on the first visible enforced deny and logs a shadow only when none is enforced. At agent/turn-stopping, turn_stop origin handling is independent of and happens before block selection. When a validated turn_stop exists, the adapter evaluates its own stop origin gate first: an enforce origin logs turn_stop_requested with hostAlreadyStopping:true, omits the shadowed field entirely, and returns immediately suppressing steering regardless of whether any enforced block exists, using the sanitized, bounded turn_stop attribution hook and gate fields and a sanitized, bounded reason rather than any block, while the raw validated gate still drives policy and provenance even when rendered fields omit characters or a pure-control raw gate renders empty; a shadow origin always logs turn_stop_requested carrying those same rendered attribution and reason fields with shadowed:true and hostAlreadyStopping:true, then continues regardless of an enforced block so that block can still steer; off is silent and continues; missing/null logs turn_stop_unattributed with gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues. A legacy, off or unattributed stop does not itself suppress later block policy. After those origin decisions, the separate block branch steers alone with the first visible enforced block using its own gate and sanitized bounded reason unless loop guard or an unavailable or failing sink prevents it; with no visible enforced block, a visible shadow block yields only the existing would-have-refused-turn-end diagnostic and never steers. The same block branch applies when no turn_stop is present. The agent/turn-stopping origin log never reports shadowed:false, and a block gate or reason is never the source of an origin log. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. The D7 runtime receipt retains its 209 predicates. The fresh controlled rc4 F05 boundary probe exercises 14 checks and the Round-23 F05 boundary receipt carries 18 emitted predicates, adding two positive attribution controls beyond the historical 16; historical Round-16 evidence remains 16 and is never substituted for current proof. Earlier Round-17 initially centralized report classification with accurate ownership-proof propagation, added validated optional origin-gate attribution and per-origin policy for v2 turn_stop, bounded task ids and dependency references, compacted overlong atomic temporary names fail-closed, and tightened fresh D7/F05 validator gates without changing the deterministic runtime-witness contract. Round 15 changed receipt process-group cleanup interruption handling, strict process-snapshot decoding and reserved cleanup-failure exit handling in owned evidence tooling; it retained the identity-anchored non-reaping supervision and added no runtime predicate or arm. Together they add no dedicated task-result/pwsh/custom-answer arm and no new runtime-witness arm to that deterministic contract. As dated, scoped development observations only, the js-bridge owner reported the Round-9 full Node adapter candidate at 482/482, and the runtime-witness owner previously reported the Round-11 owned runtime test module at 39 passed in 36.66 seconds with one third-party warning; the Round-12 candidate source adds four owned runtime-supervisor tests, collected as 43 in that module, without claiming a fresh pass result. The earlier Round-13 test-only correction had a dated evidence-core owner report of the owned evidence suite at 39 passed in 96 seconds and six CPU-saturation stress iterations returning zero. The earlier Round-14 receipt-supervision hardening had a dated evidence-core owner report of the owned evidence module at 43 passed in 121.80 seconds (wall 122.85 seconds) with one third-party warning, and targeted ownership tests passing across three CPU-stress runs. For Round-15 receipt cleanup-interruption, strict snapshot-decoding and reserved cleanup-failure hardening, the evidence-core owner reported the owned evidence suite candidate at 63 passed in 86.67 seconds with one third-party warning, and the lead reported an isolated regression run at 19 passed, 44 deselected, in 17.62 seconds with one third-party warning. The earlier Round 16 record-only interruption lifecycle and adapter-support hardening had a dated evidence-core owner report of the owned evidence suite at 97 passed in 98.97 seconds with one third-party warning, and a dated lead precommit report of the Node suite at 496 passed. That report followed an accepted test-only fixture timing and cleanup correction that added four collected tests and changed no production receipt behavior. Earlier Round-17 receipt-report classification, origin-gate, task/atomic-path and D7/F05 validator hardening was reported by the evidence-core owner as the candidate owned evidence suite at 129 passed in 106.03 seconds with one third-party warning; that report is a dated, scoped observation of that earlier candidate only. For Round-19, the js-bridge owner reported the full hermetic Node adapter candidate at 513 passed, 0 failed, and the runtime-witness owner reported focused Python project-memory resolver tests at 17 passed, adjacent resolver/worker suites at 86 passed with one existing third-party warning, targeted tool normalization/catalog/worker tests at 95 passed, and project-memory guard tests at 26 passed. Those were dated, scoped owner candidate observations only, not official evidence or receipt predicates. For Round-20, dated scoped owner and lead candidate observations report the owning Python project-memory resolver tests at 24 passed with one warning in 3.35s on Python 3.14.6 and 24 passed in 4.58s on Python 3.12.7; the owner reported relevant six Python files at 93 passed on Python 3.14 and a direct real symlink-loop witness on Python 3.13.14 (Python 3.13 had no pytest module). For adapter state confinement, the owner reported with Node v26.13.1 the targeted state_confinement and state_paths candidate at 20 passed, 0 failed, exit 0 in 182.323541ms, the full hermetic Node adapter candidate at 517 passed, 0 failed in 19980.039333ms, both node --check passes, and git diff --check clean. For Round-21, dated scoped candidate observations report the owning product full hermetic Node adapter candidate at 520 passed, 0 failed; the lead's targeted Node worker_private_state candidate at 11 passed; and the Python project-memory resolver candidate at 27 passed on Python 3.14.6 and 27 passed on Python 3.12.7. On Python 3.13.14 where the pytest module was unavailable the disclosed fallback was a direct real symlink-loop witness. For Round-22, dated scoped candidate observations report the owning product full hermetic Node adapter candidate at 522 passed, 0 failed in 18,732.28 ms; the targeted state_paths candidate at 7 passed; the relevant Python group of 13 files on CPython 3.14.6 at 233 passed with one third-party warning in 26.92 seconds; the two owning Python test files on CPython 3.12.7 at 55 passed in 5.28 seconds; and a direct CPython 3.13.14 script at exit 0 reporting DIRECT_313_OK where the pytest module was unavailable, as a disclosed fallback. These are dated, scoped candidate observations only, not official evidence or receipt predicates; For Round-23, dated scoped pre-freeze candidate observations report the S1 owning product owner measured the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused Unicode matrix green. These are dated, scoped candidate observations only, not official evidence or receipt predicates; Round-23 asserts no fresh complete official Round-23 runtime-witness or evidence-suite passing count here. Earlier Round-21 and other owner reports are historical dated observations only; none of those owner reports or earlier candidate observations is official evidence or a receipt predicate.

The installed-host re-baseline audit confirmed the rc.4 foreground terminal result
uses the closed five-key schema with default `submit: true`, and the installed-
shaped native Bash nested foreground, `pwsh` promoted and workflow fixtures remain
valid under rc.4. A promoted result is a bash/pwsh tool-output kind, not a
`terminal_send` result or a `JobStatus`. These deterministic fixtures validate
installed-shaped contracts; they do not exercise in-process input schemas or a
complete Bash argument matrix.

A successful guarded merge retires the token immediately (the next identical
call is denied); a compound command whose guarded merge succeeded and whose later
leg failed as a typed non-interruption (`is_interrupt: false`) also retires.
An installed DSH foreground result for native `bash` or `pwsh` is a nested DTO:
`stdout` and `stderr` are `{text, truncated}` objects inside a verified
completed foreground result. Both natives map to canonical Bash; only a strict
verified installed foreground success DTO is projected at the adapter boundary to
the flat `{stdout, stderr, interrupted: false}` hook-facing result the pinned
post-hook reads, so an affirmative native `pwsh` success retires the pinned merge
token just as native `bash` does. The affirmative nested foreground shape is stopped-free: any own `stopped` property on that rich installed DTO, even a string such as `user` or `tool call aborted` accompanying `exitCode: 0`, is non-affirmative and stays the untouched wrapped raw value, so it never retires a pinned merge token. `terminal_send` has its own closed five-field foreground schema, which rejects `stopped` as an unknown key; the other strict descriptor, field, stream and sandbox rules are unchanged. The native result stays untouched. When a
`sandbox` field is present it uses a closed native-specific whitelist: both accept
`mode` (string), `denied` (boolean), optional `enforcement` (string) and
optional `runnerFailed` (boolean); only native `bash` also accepts optional
`remote` (boolean). Native `pwsh` rejects `remote` and any unknown or mistyped
sandbox field. The legacy flat compatibility fixture is a closed affirmative native-`bash`-only
shape: a plain own-data record with no own `kind`, keys restricted to `stdout`
and `stderr` strings, `exitCode` a finite number exactly equal to `0`, and
optional own `interrupted` exactly `false`. Missing `interrupted` is allowed and
the normalized success returns `interrupted: false`; any other, unknown or extra
key (including `error`, `isError`, `errorMessage`, `interruption` or `signal`),
wrong type, nonzero or non-finite exit, truthy or nonboolean `interrupted`,
accessor, exotic or proxy value, or native `pwsh` stays the untouched wrapped
raw value. This is a legacy pinned-worker compatibility fixture, not a claim
that the installed host emits that shape.
Nonzero or non-numeric exit codes, a present signal, any own `stopped` property, timeout/abort/interruption,
missing or mistyped stream or optional fields, non-foreground results and unknown
fields stay wrapped and keep the token active. `truncated` is a boolean metadata
flag, so a verified completed DTO may carry either boolean value; it is not an
interruption signal.

Raw argument admission is descriptor-only plain JSON: a non-array object with
`Object.prototype` or a `null` prototype may expose only own enumerable string-key
data descriptors. Custom-prototype or class instances, symbols, non-enumerable
fields, accessors and proxy/exotic inputs fail closed without invoking getters or
throwing. Malformed raw arguments normalize to `{}` and cannot impersonate an
omitted terminal submit; recognized fields are snapshotted with prototype-named
keys installed as own data properties, without prototype pollution, and raw native
values remain untouched. Result admission is likewise descriptor-only plain JSON
for installed native `bash` and `pwsh` foreground results and terminal DTOs:
inherited, accessor, symbol-keyed, non-enumerable, exotic-prototype or malformed
results never flatten and never execute a getter, leaving the raw `{ value }`
wrapper.

Descriptor-only nested snapshotting is scoped to the structures consumed by the
hook-facing `AskUserQuestion` projection, not a universal deep clone.
`normalizeTaskArguments` still passes nested `blocked_by` and `write_scopes`
arrays by reference, and shallow snapshots retain other nested references.

The `terminal_send` command projection and result retirement are separate
contracts. Canonical Bash args always delete raw `command` and derive
`tool_input.command` from the native string `text` alone, including
`submit: false` and staged pending calls, so pre-execute gates see the command.
Result retirement requires the strict affirmative installed rc.4 foreground terminal
DTO and an affirmative native input: a plain object with exactly `kind`, `viewport`,
`waitReason`, `sessionStatus` and `truncated`; `kind: "foreground"`; string
`viewport`; boolean `truncated`; `waitReason: "session_exit"`; a plain
`sessionStatus` with exactly `kind`, `exitCode`, `signal`; and
`sessionStatus.kind: "exited"`, integer zero `exitCode` and `signal: null`.
The native input must be a trustable original plain JSON record read
descriptor-only from raw arguments, with own string `text` and either own
`submit === true` or no own `submit` property at all (lookup yields `undefined`,
so the installed default `true` submits); a present own `submit: undefined`,
inherited value, `false`, any other value or untrusted accessor/proxy/exotic raw
arguments is not affirmative. Only then does the foreground viewport become the
canonical Bash stdout shape.

The exactly seven uncertain terminal arms in the runtime-witness suite are:
(a) exited with nonzero `exitCode: 1`; (b) still-running `inferred_idle`;
(c) `waitReason: "timeout"` while running; (d) timeout with exited status
`kind: "exited"` and `exitCode: 0` (non-`session_exit` waitReason); (e) exited
with non-null signal `SIGTERM`; (f) explicit input `submit: false`; and
(g) contradictory `waitReason: "session_exit"` with exited running status. Each
uncertain arm carries a success-looking viewport and preserves the wrapped raw
DTO and the active real token. Direct owned tests additionally cover broader
negative shapes: present own `submit: undefined`, `null`, `0`, `1`, `"true"`
or `false`, inherited or non-object submit; missing, extra or mistyped keys;
non-plain or prototype records; nonzero or non-integer exit; non-null signal;
wrong kind, waitReason or status; and non-string viewport or non-boolean
truncated. These direct-test negatives also stay wrapped and keep the token
active.

Round-9 added two hook-facing projections, retained through Round-31, while leaving native/model-facing values untouched. For `TaskCreate` from native `team_task_create`, only a strict descriptor-only plain closed installed flat task view is projected fresh as `{task: {...}}`: own nonempty-after-trim string `id`; safe integer `revision >= 0`; string `subject` and `description`; `status` in `pending`/`in_progress`/`completed`/`deleted`; strict plain string arrays `blockedBy`, `writeScopes`, `writeScopeWarnings`; boolean `ready`; and optional string `owner` only. Missing, extra, unknown, mistyped, accessor or exotic shapes stay wrapped as `{value}`. No metadata, timestamps, `updatedFields` or `statusChange` is invented. `TaskUpdate` is deliberately not projected and stays the honest raw `{value}` wrapper so pinned `task_lifecycle_gate` still falls back to stored disk metadata: real-worker tests show a valid `team_task_create` journals `task_created` and lifecycle allows, malformed results fabricate no `task_created`, while real `team_task_update` injects the missing-handoff advisory from disk metadata and preserves `agent_handoff` metadata.

Native recipient normalization is separate. `SendMessage` from native `send_message` snapshots descriptor-only plain raw args, deletes any forged raw `to`, then adopts a nonblank string native `agent` as that exact hook-facing `to`; `TaskStop` from native `stop_agent` deletes forged raw `task_id` and `shell_id`, then adopts a nonblank native `agent`'s trimmed identity as hook-facing `task_id`. Native `agent`/message fields stay untouched; malformed raw args become `{}` without a forged recipient and a blank native agent projects none. These are pinned-gate and real-pinned-worker test facts; no new runtime-witness arm is claimed.

The raw native result and arguments stay untouched. Background, promoted and
absent session exit statuses keep the token. Conflict/non-merge failure, known
interruption, unknown interruption (fail-closed `is_interrupt: true`) and
un-normalized shapes keep it active; an ordinary proven single-select click on
one exact offered label or an unambiguous Recommended restoration can mint the
token, while cancellation and every tagged form does not. The narrower consent
rules are stated below.

For `AskUserQuestion`, the pinned hook sees a fresh hook-facing projection and
dict keyed by question text; native/model-facing args and result stay untouched.
Round-10 strengthens the Round-9 whole-bundle validation and descriptor-only
input handling. The nested structures actually consumed by this projection are
snapshotted descriptor-only and read once: `questions`, each question's optional
`options` array and each option record, `answers`, each raw answer record and each
optional raw `selected` array. Consumed nested records must be ordinary or null-prototype plain records with only own enumerable string-key data descriptors (no accessors, proxies, exotic prototypes, symbols or non-enumerable properties), while consumed nested arrays must be dense strict plain arrays with exact index keys, no sparse slots, accessors, proxies, exotic prototypes, symbols or extra properties. Extra own enumerable string-key data fields on records are allowed: question records and option records retain them as copied own data properties in the hook-facing projection (with `options` snapshotted and `multiSelect` projected), while raw-answer fields beyond `id`, `selected` and `custom` are ignored for projection. Any
failure returns the whole original result as `{value}`, with no partial
dictionary, mint or consumption. That scoped descriptor-only guarantee is not a
universal deep clone of every tool argument or nested metadata; it applies only to
these consumed `AskUserQuestion` structures.

`questions` and `answers` must both be nonempty plain arrays and every question
must be a strict plain descriptor-only record with own nonempty string `id` and
own nonempty string `question` text. Any malformed, non-plain or empty identity
anywhere, or any duplicate `id` or duplicate exact question text anywhere in the
bundle including unanswered or skipped entries, makes the whole projection return
the raw `{value}` with no partial dict, mint or consumption. Each raw answer must
also be a strict plain record with an own nonempty string `id`; any malformed
answer record, missing, blank, non-string, duplicate or unknown answer `id` fails
the whole bundle closed to the raw `{value}`, never a partial mapping or fallback
to the first duplicate. Only after that whole-bundle question and answer identity
preflight are answer ids matched to unique question identities.

Mode and label rules retain the earlier boundaries with that strengthened whole-bundle protection; mode inspection applies only to strict plain descriptor records already snapshotted by the projection. Among own plain-data descriptor mode fields, only both `multi_select` and `multiSelect` absent or literal boolean false is proven single-select; any true, nonboolean/null/number/string, conflicting value or malformed/non-plain question fails closed to hook-facing `multiSelect: true`. Valid snake_case true/false projects camelCase true/false without mutating native records. Offered string option labels from all plain projected questions, answered or unanswered, form one global offered-label union used for collision protection, so tagged output for one question never becomes raw exact-label consent for another. Raw `selected` is read once from its strict array snapshot and retains only truthy strings. An answer with an explicit present `selected` that is not a strict plain array fails the whole bundle closed. Non-blank string `custom` is preserved verbatim including surrounding whitespace. Only an omitted/`undefined` `custom`, `null`, or a string `custom` that is empty, blank or whitespace-only is absent for raw-click eligibility; a malformed non-string, non-null custom value is not absence. An answer with neither retained selected strings nor nonblank string custom is skipped; malformed non-string custom with no retained selection is likewise skipped and unmapped.

Raw selected-only becomes an ordinary clicked offered label only when `custom` is omitted/`undefined`, `null`, or an empty, blank or whitespace-only string, and only when the answered question is proven single-select, has no duplicate offered string labels and the raw `selected` snapshot has exactly one nonempty string. An exact offered label wins; otherwise it is restored only if exactly one offered label strips to the submitted string under installed rc.4's Recommended-suffix regex `\s*(?:\((?:recommended|推荐)\)|（(?:recommended|推荐)）)\s*$/i`. Zero or multiple normalized matches are tagged; duplicate offered labels never permit raw-click. Every other selected-bearing answer, including multi-select even with one clicked label, multi-element/mixed/trailing-empty or malformed selected, unoffered or ambiguous labels and duplicate-label questions, is tagged. A malformed non-string, non-null `custom` beside any retained selected string likewise never raw-clicks and never uses Recommended-suffix restoration: it falls through to the collision-safe selected-only tag beginning `[PACT selected] `, without serializing the malformed custom value into the answer. Tagged selected-only uses `[PACT selected] ` plus retained selections joined with `, `; for a nonblank string custom, custom-only uses `[PACT custom answer] ` plus that raw custom text and mixed uses `[PACT selected] ` plus `selected.join(', ')`, then `; [PACT custom answer] `, then raw custom text. If a tagged or custom base equals any label in the global offered union, append ` [collision N]` for the smallest integer `N` starting at 2 that avoids the whole global union. Tagged answers therefore never equal an offered label and selected-bearing answers are never omitted; pinned hook refusal on mismatch neither mints nor consumes a token.

An ordinary proven single-select click on an exact offered label, or an unambiguous Recommended restoration to the original offered label, can mint only when `custom` is omitted/`undefined`, `null`, or an empty, blank or whitespace-only string, and successful guarded Bash merge consumes the token; multi-select, duplicate-label, ambiguous, malformed-custom-bearing or nonblank string custom-bearing answers cannot mint and pinned refusal mints or consumes nothing. Real pinned `merge_guard_post` and real pinned-worker tests confirm these cases, including duplicate/malformed identity bundles returning raw and minting nothing, safe distinct controls, collision protection against global offered labels, and Round-10 nested accessor/proxy/exotic-array and raw-answer identity failures that return raw without invoking getters, minting or consuming. These are hook-facing tests, not live UI clicks or a claim that the installed host emits those malformed shapes. Dict keys including prototype-named question text are own enumerable data properties with no prototype pollution.

The matrix row keeps its actual enforced/proven mode. Its human-maintained static
`eligible: true` declaration is justified only while the newest final official
emitted-and-audited evidence on the exact frozen delivery source tree and commit
establishes, through the `EV-RUNTIME-F01-ARMS` schemaVersion 2 receipt,
`comparison.result: match`, all emitted predicates true, its full emitted arm matrix
matching pinned-hook expectations and binding to that exact frozen delivery source. The
stored declaration is static governance metadata, never a dynamically computed
result; stale evidence leaves it unjustified without rewriting it. Promotion
eligibility is a human-maintained static declaration in the governance matrix,
bound by owned governance docs and tests rather than enforced or verified by
`audit_receipts`. The generic evidence audit validates receipt, schema, manifest,
inventory, archive and closure structure only; it never reads
`gate-matrix.json` or checks per-receipt gate coverage or promotion eligibility.
`gates.py` checks static parity/blocker consistency only, not measured evidence
coverage. Audit success therefore says nothing about whether `eligible: true` is
justified; missing, stale, unaudited or mismatching evidence supplies no current
proof and cannot justify `eligible: true`, and stale evidence never rewrites live
gate behavior. Owned tests, local candidate counts or superseded receipts alone
never supply that eligibility.

Every other gate remains `shadow` and
promotion-ineligible for the reasons recorded per row in the matrices; a matching
deterministic runtime receipt does not promote a gate whose host control channel
remains an external limit.

Kimi Code has the same shadow/enforce distinction: shadow reports refusals and
rewrites without applying them; enforce renders an explicit denial or native
rewrite. Its sibling gate matrix certifies individual gates independently, so
enabling the host-wide enforce mode does not promote an unproven parity row; the
matrix is a certification baseline, not a per-gate runtime selector. If the
Python shim itself cannot start or exceeds the host deadline, Kimi fails open.

## Measured decisions

- **Latency (historical measurement).** In a measurement of **PACT v4.8.36 on
  2026-12-03**, a single file edit ran five hooks (six since the v4.9.4 absorb
  added `acceptance_stall_launcher`). Those first-run, steady-state and warm
  figures (4.1–4.8 s; 201–380 ms; 28–31 ms) are historical: they have not been
  re-measured on PACT v4.9.5 and are not DSH runtime latency. See
  [docs/latency.md](docs/latency.md).
- **Counts.** Measured in an isolated hermetic `pact doctor` run on 2026-12-17
  (harness 0.11.1): 35 registrations on **13** manifest event names (PACT's
  model folds `PostToolUseFailure` into `PostToolUse`), 29 registered modules,
  4 async registrations (`pin_marker_writer` twice, `file_tracker`, and
  `session_end`). Counted by module instead of by registration, the same run
  reports 29 modules, 3 async and event coverage 34/35 registrations reachable,
  1 declared unsupported.
- **Forking.** A transport that forks must never be called from several threads:
  a child forked from a worker thread can deadlock on a lock held at that
  instant. The runtime enforces this with `supports_parallel`.

## Status

Milestones M0–M6 are implemented: contract, adapters, warm transport, DSH
bridge, playbook compiler, MCP adapter, the upstream compatibility pipeline, and
the release surface.

The current released harness version is **v0.11.1** (PR #60 → `edc9e2b`; tag
`v0.11.1`; GitHub release published 2026-12-13 with wheel and sdist); v0.11.1
is verified on **PyPI**. Its npm publish job succeeded, but registry propagation
was pending at close-out — v0.11.1 npm availability is not claimed verified
here. **PACT v4.9.5** (pin `edfea499`) is absorbed as the pinned plugin, but it is
**not released and not verified as a release**; v0.11.1's release evidence (and
its upstream verification against the pinned tree) must never be read as PACT
v4.9.5 release parity or as evidence that v4.9.5 was released. See
[CHANGELOG.md](CHANGELOG.md) and
[docs/architecture/absorb-upstream-v4.9.5.md](docs/architecture/absorb-upstream-v4.9.5.md).

Four lanes guard it: contract (push, PR and tag: tests, pin invariant and
upstream's own suite), release (tags: build and publish to PyPI and npm over
OIDC), model-nightly (a real model-backed DSH session), and upstream (daily:
upstream main still fits, plus the release loop below).

The upstream loop is automated as far as judgement allows:

- The release radar runs pact upstream check, and when a PACT release is
  waiting it pre-qualifies that tag (diff, verify, conformance/parity, corpus
  drift), writes the L-level to the job summary, opens or updates an
  upstream-bump issue, and turns the lane red unless the bump is mechanical.
- With the repository variable AUTO_BUMP=true, an L0/L1 waiting release also
  gets a prepared pull request: pin, surface manifest, corpus baseline, harness
  version and changelog. The PR is never merged and no tag is created; a person
  merges it and tags the release.
- The model-nightly workflow also runs the orchestration lane twice: a keyless
run with a scripted provider, and a real-model run, both asserting the bootstrap
skill, the shared task board, the secretary spawn, the team roster and the marker.

The qualify workflow is on demand: give it an upstream tag and it runs
  PACT's own suite at that tag plus the harness compatibility probes, for when
  the radar's cheap evidence is not enough before an L2/L3 absorb. With
  record_corpus it also records the hook frames that suite exercises and uploads
  them, so upstream's own tests can become parity cells.

The qualify workflow is on demand: give it an upstream tag and it runs PACT's
own suite at that tag plus the harness's compatibility probes, which is the
expensive pre-qualification for an L2/L3 absorb.

The last assertion -- a live model-backed turn with the bridge mounted -- is
covered by `.github/workflows/model-nightly.yml`, which installs DSH from npm on an
Ubuntu runner and runs `tools/model-lane.sh` with the repository's
`DEEPSEEK_API_KEY` secret. First successful run: `dsh` exited 0, 223 events,
no error events, and the bridge wrote its activation record.

## Development

```sh
git submodule update --init
PYTHONPATH=python/src python3 -m pytest python/tests -q
(cd adapters/dsh && node --test test/*.test.js)
tools/check-vendor-pin.sh
```

Those are portable examples, not a promise that ambient user state is isolated.
Hermetic acceptance runs require a clean isolated environment with scratch
`HOME`, `PACT_HOME` (suffix `.pact`), `DSH_HOME`, XDG directories and a short
socket-safe `TMPDIR` under `/tmp` (macOS `AF_UNIX` path limit), explicit
`PYTHONPATH` pointing at this checkout's absolute `python/src`, and no inherited
`CLAUDE_CONFIG_DIR` for Node commands. Keep Git configuration and other ambient
state out of tests; short test-only socket roots remain a hermetic test portability constraint. Production worker startup also fails closed on an overlong path: Round-8 `preparePrivateSocketPath` preflights the resolved socket path UTF-8 byte length before creating directories, changing modes or spawning. Including the terminating NUL, macOS/Darwin permits at most 103 path bytes in a 104-byte buffer and Linux at most 107 in a 108-byte buffer; other platforms conservatively use the 104-byte/103-byte bound, and the Linux constant is not host-probed here. An overlong path raises the typed `WORKER_SOCKET_PATH_TOO_LONG` / `WorkerSocketPathError` naming actual and permitted bytes with guidance to configure a shorter `stateRoot` or `socketPath`. `HarnessWorker` preserves it as a non-retryable start failure, so `retryStale` never retries it. There is no silent relocation or insecure fallback directory, while valid short roots and genuine stale-tree retries are unchanged.

Process cleanup claims are scoped to what is actually owned or verified. Receipt
commands run in a fresh owned session/process group under identity-anchored, non-reaping
supervision. The leader is anchored only while unreaped (live or zombie) by C-locale
`ps` evidence `pid == pgid == leader` plus its start token. Root exit is observed
with `os.waitid(WEXITED|WNOHANG|WNOWAIT)` without reaping. Numeric `os.killpg`
TERM/KILL is sent only after positive fresh `ps` snapshot revalidation while
`Popen.returncode` is still `None`; an exited zombie leader is retained until a fresh
snapshot proves it exited or is a zombie and no live non-zombie same-group members
remain, and only then does `Popen.wait` reap it. There is no numeric PGID liveness
check or signalling after reaping and no fallback.

Round 16 revised the interruption lifecycle and ownership-proof reporting of receipt cleanup while preserving that same identity-anchored, non-reaping boundary. The embedded probe runner's catchable SIGTERM handler is record-only: it records a pending termination observed only at explicit safe checkpoints, never raises asynchronously, and is installed only when that embedded runner executes as `__main__`. Importing the module installs no process signal handler; callers or import users supply their own. Only catchable handled SIGTERM and injected `BaseException` are within this mechanism; this is not universal asynchronous-signal safety. `SIGKILL`, `os._exit`, native crash, hard termination and detached `setsid` descendants remain outside its protection.



Cleanup is attempted at entry and transient interruptions and drives anchored TERM, grace and verification through KILL. Fixed absolute deadlines are independent per forwarding stage and independent of successful signal bookkeeping; finite interruption budgets are maintained per stage against deadlines that are never reset. Exhausting a budget or deadline before proof fails closed with `ProcessCleanupError` and `owned_group_verified: false`, preserving producer scratch beside possibly live owned processes that may need external operator cleanup; cleanup is never ordinary success and there is no infinite retry. For an owned child, only a fresh verified drain or actual reap establishes proof; `owned_group_verified` is `true` only when that proof exists and is propagated accurately through wrappers for normal exit, timeout, setup, wait, finalization and reserved exit 86. Interrupted cleanup that still verified drain and reap reports cleanup failure with `owned_group_verified: true`, not success. A handled interruption during setup, wait, cleanup, finalization or reporting becomes a structured `ProcessCleanupError` cleanup failure in the embedded runner with reserved exit 86 and is never downgraded to ordinary success or timeout. Pre-cleanup wait interruption is likewise converted to `ProcessCleanupError` with accurate proof, not the former original-exception re-raise. Exit code 86 remains reserved for cleanup-failure reporting and even a child that naturally exits 86 on a normal or timed-out path is a cleanup failure, never ordinary success or timeout. Embedded failure reporting is robust to catchable SIGTERM. Internal retry bounds and fixed deadlines are implementation limits, not public timing guarantees.



Process snapshots still decode strictly as UTF-8 and fail closed without numeric signalling when unavailable, malformed, duplicated, non-numeric, invalid UTF-8 or mismatched. A `PermissionError` while sending to a racing group triggers an immediate fresh anchored snapshot; only proof of an exited or zombie leader with no live non-zombie same-group members permits drained success, and other signal errors fail closed. Timeout diagnostics preserve best-effort pre-cleanup partial output, which may omit tail or late writes; this is not complete output capture or universal signal immunity.


Earlier Round-17 updated receipt report authority and ownership-proof propagation while retaining identity-anchored, non-reaping cleanup and the Round-16 interruption lifecycle. The embedded runner uses one reporting classification and emission authority: ordinary stdout is staged in memory, SIGTERM is masked for emission, handled or pending OS signals and ownership proof are checked, and handled or deferred SIGTERM dominates ordinary success or errors including the emit step; ordinary output is withheld whenever termination was observed or proof is unavailable. Cleanup-failure reporting masks SIGTERM, retries structured JSON serialization and uses a failsafe when retries exhaust. The prior broad RuntimeError pass-through is narrowed to cleanup-classified ProcessCleanupError only; raw RuntimeError or other unexpected BaseException at wait, finalization or reporting checkpoints enters bounded anchored cleanup and produces a truthful ProcessCleanupError or embedded reserved exit 86. Active-child and sticky-unverified accounting is retained. A public ProcessCleanupError has owned_group_verified True only from a fresh verified drain, actual reap, or an early ordinary failure before the child started; wrappers copy or conservatively downgrade that proof, the producer propagates verified versus unconfirmed diagnostics and always preserves scratch, and exit 86 stays reserved. Only catchable handled SIGTERM and injected BaseException at controlled checkpoints are covered; SIGKILL, os._exit, native crash, direct file-descriptor writes and hard termination remain outside it. A narrow final ordinary-stdout underlying-delivery race remains inherent, and Python handlers are not universal asynchronous-signal safety. Round-17c/d introduced a bounded embedded reporting stdout delivery observer at that active Python-level reporting seam; Round-18 documentation-only corrections state its lifecycle and character-count semantics accurately without changing receipts-production behavior. In owned evidence tooling, payload serialization and the literal cleanup failsafe are bounded in memory before attaching the embedded reporting stdout delivery observer, which wraps only the active Python-level stdout text seam. It records Python-level write and flush outcomes, counts Python str characters returned by strict built-in int counts against the staged text length, and confirms delivery only after at least one write, exact complete character counts, and a clean unambiguous flush. These are character counts, not byte measurements: the active json.dumps default ASCII escaping makes them coincide with UTF-8 byte counts for that active serialized payload only, and this fact does not generalize to arbitrary Unicode text or native streams. After attachment, failed attempts retry only while the observer reports the stream untouched, with zero characters forwarded and no ambiguity; only a rejected write returning strict integer zero can leave it untouched for bounded retry, whereas an exception, non-integer, None, out-of-range or short positive count, or non-None flush result is ambiguous and suppresses any further write. Complete confirmed delivery returns immediately and is never retried. A writer seam claiming success without observer confirmation while untouched breaks to a single checked direct cleanup failsafe, or fails the ordinary commit; bounded retry exhaustion also fails closed. Once any positive character count was forwarded or an attempt is ambiguous, cleanup append is suppressed and cleanup failure is reported at reserved exit 86. Partial or ambiguous ordinary delivery raises delivery_error ProcessCleanupError mapped to reserved exit 86 without a cleanup suffix even if complete-looking characters were forwarded; partial cleanup JSON may leave only a prefix and still exits 86. Direct file-descriptor, pre-bound native or external writes, SIGKILL, os._exit, native crash and hard termination are outside the observer; it is not transactional and gives no exactly-once guarantee on a broken stream. Retained Round-14 to Round-16 boundaries: cleanup attempts use anchored TERM, grace and KILL under fixed absolute deadlines never reset, finite interruption budgets fail closed as unverified ProcessCleanupError with preserved scratch beside possibly live owned processes that may need external operator cleanup, and interrupted verified drain or reap reports failure with verified proof rather than success. Process snapshots decode strictly as UTF-8 and fail closed; a racing PermissionError permits drained success only after a fresh anchored snapshot shows an exited or zombie leader with zero live non-zombie same-group members; other signal errors fail closed; unverified PGIDs are never numeric-signalled and there is no numeric liveness or signal after leader reaping and no fallback. Internal retry bounds and deadlines are implementation limits, not public timing guarantees, and this is not universal process-tree containment.

Unanchored, unverifiable, missing or malformed `ps`, already-reaped or mismatched
leaders raise `ProcessCleanupError` without numeric signalling and preserve producer
scratch/stage; the embedded runner reports cleanup failure as structured JSON with reserved exit 86, including handled catchable interruption, and it installs no SIGTERM handler on module import. A descendant that calls `setsid` or `start_new_session` remains unobserved
and outside receipt cleanup; a detached pipe holder surfaces `OwnedProcessTimeout`,
not false success. Binary reader threads drain stdout/stderr, preserving large output,
invalid UTF-8 in captured stdout/stderr by replacement and partial timeout output.
Receipts disclose `processGroupSupervised: true`, `processGroupAnchoring:
identity_anchored_non_reaping_unreaped_leader` and `processGroupScope` for that verified
fresh group only, with no broader process-tree guarantee. `ps` `lstart` is a coarse
textual start marker, not `pidfd` or `cgroup` ownership; if verification is unavailable,
cleanup may need operator action from the preserved scratch.

Round 16 separately hardened DSH adapter support code, not receipt supervision. Forge-readiness persistence uses the hardened private state-path helpers: it validates and repairs a same-UID existing `pact-harness` directory to mode 0700, writes the JSON record atomically through a cryptographically unpredictable `O_EXCL|O_NOFOLLOW` temporary file with owned-descriptor mode 0600, fsync and rename, and fails closed with typed errors for symlinked, foreign or non-directory parents or record leaves without fabricating a record. Stale-temp cleanup runs only inside that validated private directory and unlinks only regular same-UID files older than one hour, skipping symlinks, foreign-owned entries and fresh files, so predictable legacy temporary names cannot redirect cleanup. Readiness is nonfatal: a refused write warns and leaves the record undefined rather than claiming success. The public return path keeps its legacy root-relative shape and may be an alias through a symlinked state root whose actual record lives in the repaired real private directory. Forge Git-config remote discovery treats section names and the `url` key case-insensitively while matching the remote-name subsection exactly, prefers lowercase exact `origin` and falls back to the first URL, aligned with the real git oracle. Task-mirror support normalizes string task ids by trimming at each public boundary, so padded ids map to one canonical filename, read, write, derived-block, claim and removal path without ever creating padded names. Non-string or trimmed-invalid ids fail closed with `TypeError` and create no files or directories; reads of invalid ids return `{}` and removals are quietly ignored, while absent tasks or null/undefined claim ids are no-ops and invalid nonempty claim ids throw. Task writes use unpredictable atomic temporary names and mode 0600. Those product-support hardenings changed no gate verdict, parity claim or promotion status.

Earlier Round-17 also extended the separate adapter-support hardening with no gate verdict, parity claim or promotion change. Confined atomic state writes retain predictable normal temporary names only while the component fits, and otherwise shorten only the temporary name to a hidden compact 128-bit-random same-directory name while leaving target and returned paths unchanged; the same O_EXCL|O_NOFOLLOW, owned regular same-UID leaf, mode 0600, fsync and rename checks apply, automatic compact-name collision fails closed as typed STATE_PATH_UNSAFE without replacing or deleting the existing entry, and explicit legacy temporarySuffix behavior is unchanged. Round-20 tightens that same atomic-publication confinement: both the existing-leaf preflight before any temporary is created and the second leaf check after fsync and close require a regular file after symlink refusal. An existing directory or other non-regular leaf is rejected as typed STATE_PATH_UNSAFE with message `pact-dsh: state leaf is not a regular file: <canonical target>`, without chmod, replacement or new persistent directory, and any owned temporary is cleaned up. At the rename publication step only a native error whose code is EISDIR is normalized to the same typed STATE_PATH_UNSAFE message and canonical target, preserving the original native Error as cause; any other rename error is rethrown as the identical original object without guessed errno mapping. This is a point-in-time path guard, not a directory-handle pin: same-UID substitution can still make publication fail typed on the host, but it is neither prevented nor rolled back. The EISDIR mapping was directly observed on the macOS host only; other errnos are exercised only as synthetic injected objects, and deterministic instrumentation at the fsync or rename seam is not a scheduler or multiprocess race proof. Task-mirror ids are bounded to at most 250 trimmed safe characters; dependency references retain only valid canonical ids in original order including duplicates and drop invalid, non-string or overlong entries without coercion, inverse blocks derive only from valid sibling references, and canonical writes normalize id, blockedBy and blocks while leaving writeScopes untouched. Earlier Round-16 forge-readiness private-directory repair, unpredictable atomic write, symlink and foreign-entry refusal, one-hour stale-temp cleanup restricted to regular same-UID files, nonfatal readiness warning, legacy returned-path alias and case-insensitive Git remote section/key parsing with exact remote-name fallback remain retained, as do canonical padded-id task operations, quiet invalid reads and removals, absent-claim no-ops and fail-closed invalid nonempty claims.

Round-17c/d corrects the turn-stop policy and shared blank-gate contract in adapter and Python product code with no installed-host patch and no gate verdict or promotion change. The shared raw blank set admits only a present gate with at least one code point outside the listed 30 code points; raw validated attribution is preserved for policy and provenance even when separate rendering sanitization drops control characters. Emitted turn-stop log hook, gate and reason fields are sanitized, bounded renderings rather than raw values; they may omit control characters, normalize line endings, truncate overlong text or render a pure-control raw gate empty without changing raw policy. At tools/pre-execute, an enforced origin logs turn_stop_requested with shadowed:false carrying those rendered attribution hook and gate fields and a sanitized, bounded reason only when an existing enforced deny receives bounded visible guidance, and never fabricates a deny or guidance; a shadow origin logs turn_stop_requested shadowed:true with those same rendered fields as diagnostic only without guidance or altering unrelated enforced decisions; off is silent; missing or null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason. Round-27 qualifies that legacy clause: a missing or null legacy gate still logs gate:null, while a validated attribution gate whose runtime mode is explicitly null or unrecognized in an embedder-held or mutated already-normalized runtime settings object trusted by wire() reports that sanitized, bounded attribution gate actually received in this unattributed diagnostic (a pure-control gate renders as empty), provenance only without granting authority, guidance or suppression, fabricating steering, appending guidance or suppressing an unrelated enforced block; normalizeConfig rejects invalid configured modes and the requested enforce and shadow branches reuse the same local attribution gate with identical fields. Pre-step and post-execute select enforced blocks before shadow or off entries. At agent/turn-stopping, a validated turn_stop is handled first by its own origin gate, independently of any block: an enforce origin logs turn_stop_requested carrying those rendered attribution and reason fields with hostAlreadyStopping:true, omits the shadowed field and returns immediately suppressing steering regardless of any block; a shadow origin always logs turn_stop_requested carrying those rendered attribution and reason fields with shadowed:true and hostAlreadyStopping:true and continues regardless of any enforced block; off is silent and continues; missing or null logs turn_stop_unattributed gate:null carrying rendered attribution hook and a sanitized, bounded reason and continues. Round-27 qualifies that legacy clause: a missing or null legacy gate still logs gate:null, while a validated attribution gate whose runtime mode is explicitly null or unrecognized in an embedder-held or mutated already-normalized runtime settings object trusted by wire() reports that sanitized, bounded attribution gate actually received in this unattributed diagnostic (a pure-control gate renders as empty), provenance only without granting authority, guidance or suppression, fabricating steering, appending guidance or suppressing an unrelated enforced block; normalizeConfig rejects invalid configured modes and the requested enforce and shadow branches reuse the same local attribution gate with identical fields. Only after those origin decisions, the separate block branch steers with the first visible enforced block using its own gate and sanitized bounded reason; with no enforced block, a visible shadow block logs only the existing would-have-refused diagnostic and never steers. A legacy, off or unattributed stop does not itself suppress later block policy, and the same block branch applies with no turn_stop. The agent/turn-stopping origin log never reports shadowed:false. The separate R17a atomic compact-name and bounded canonical task-reference hardening remains retained as described above. These product-support corrections are separate from receipts observation tooling and change no parity or promotion status.

Round-31 is the merged-tree truth reconciliation after integrating origin/main's Kimi Code host support into this DSH parity branch. The merged delivery retains both Kimi and DSH contracts, tests and documentation; no DSH gate, parity or promotion verdict is broadened by Kimi support. The only product correction committed on this branch after the merge and before these truth edits is b55e481, which aligns Kimi Code legacy failure projection with the existing DshAdapter failure boundary: a mapping tool error contributes error only when its message is a string, preserving that string verbatim including empty or whitespace-only text, and adds is_interrupt only as the supplied boolean or fail-closed true otherwise; non-mapping errors and mappings without a string message omit both keys. Extra error metadata is dropped rather than serialized, the canonical event mapping remains untouched, no tool_response is fabricated, and contract tests prove byte-identical Kimi and DSH failure frames with fail-closed omission for malformed non-mapping inputs. This is bounded Python adapter serialization behavior, not a new installed-host feature, Kimi hook-parity or DSH promotion claim. Round-30 official proof and its excluded sidecar are historical provenance only; only a future final official emitted-and-audited generation on the exact frozen merged source establishes current proof or eligibility. All carried F-ARCH-02/F-04, PB-2, EXT-F05, D08, EV-L8-016, AF03 through AF06, conditional merge_guard_pre and F-TR-01 limits remain as recorded above. No generic absolute parity or universal guarantee is claimed.

**Historical Round-30 technical note, superseded by the Round-31 record above and retained for provenance only.** At the earlier Round-30 freeze, Round-30 was a documentation-only truth correction, RT29-DOC-01, for malformed non-string custom values in AskUserQuestion consent normalization. It changes no product code in JavaScript or Python, no receipts production, no installed host, no gate or parity verdict, no promotion and no runtime-witness arm or predicate; Round-29 official evidence is historical after these tracked edits, and no fresh Round-30 product count or official artifact hash is anticipated. Older general reference paragraphs in README.md, the manual below and the retained plan Acceptance paragraph had lagged behind the already-correct Round-29 adapters/dsh/lib/tools.js behavior by describing non-string custom as absent. The controlling rule is corrected everywhere in active prose and canonical matrices: only an omitted/undefined custom, null, or an empty, blank or whitespace-only string custom is absent for raw-click eligibility. A nonblank string custom is preserved verbatim including surrounding whitespace and tagged alone or with selections, never raw-clicked. A malformed non-string, non-null custom value such as an object, number, boolean or array is distinct from absence: with no retained selected string it is skipped and unmapped; beside any retained selected string, including a proven single-select exact offered label, it bypasses both exact offered-label submission and Recommended-suffix restoration and falls through to the existing collision-safe selected-only tag beginning [PACT selected]. That tag never serializes the malformed custom content, retains collision-suffix safety against the global offered-label union, never equals an offered label and cannot mint or consume through pinned merge_guard_post exact-label handling. Recommended-suffix restoration remains valid only when custom is omitted/undefined, null or an empty, blank or whitespace-only string. Multi-select stays tagged; nonblank string custom alone or mixed stays preserved and tagged; input and answer DTO snapshots remain deterministic and native/model-facing DTOs remain untouched; fully empty answers are skipped. This is JavaScript-only adapter normalization already present at Round 29: it changes no merge authority, enforce policy or gate verdict, and no new live host, model, UI or merge claim is made. The substantive Round-29 product corrections remain in force unchanged, including turnStopsInFlight cancellation of in-flight turn-stopping continuations on verified session disposal before retained turnSteerState guard deletion, without per-id tombstones, a new adapter timeout, host cancellation or installed-host graceful turn end; the Round-28 synchronous disposal deletion remains historical and incomplete for that asynchronous race. The official F01 and D7 fixtures do not positively exercise those disposal-race or malformed-custom cases, and dated Round-29 candidate test observations remain historical nonofficial product observations, not fresh Round-30 measurements or official counts. Truth tests now enforce the absent-versus-malformed distinction and reject the old stale claims as negative controls. All earlier limits remain unchanged: F-ARCH-02/F-04 original stronger visible-warning criterion stays UNMET with operator/developer logs only and documentation-only classification; PB-2 remains unfixed and out of scope; D7/F05 remains shadow, blocked and ineligible external diagnostic guidance only without graceful host end; D08 remains docs-only external without runtime warning; EV-L8-016 stays the sole honest raw divergence; AF03 through AF06 remain verified-not-defect; merge_guard_pre remains actual enforced/proven with static eligible:true only conditional on the newest final official emitted-and-audited F01 schemaVersion 2 receipt matching all 27 arms, all emitted predicates true, comparison.result match and exact frozen source; generic audit is structural only, F-TR-01 declarative, and live host jobs, live LLM steering and interactive UI remain unobserved. No generic absolute parity is claimed.

**Historical Round-29 technical note, superseded by the Round-30 record above and retained for provenance only.** Round-29 hardens two adapter paths in JavaScript only, with no new installed-host capability, graceful turn ending, hook authority, denial, guidance, steering-policy, merge-policy, gate-verdict, parity-verdict or promotion change. First, adapters/dsh/index.js keeps a turnStopsInFlight Map from a verified raw session id to the Set of records for its currently pending agent/turn-stopping handlers. Each invocation owns a local record; its finally removes only that own record while the Map still points to the record's own Set, deleting the Map entry only when that current Set is empty. On session/disposed for a verified raw id, cancellation synchronously marks every record in that id's current Set cancelled, clears the Set and removes the Map entry before deleting the exact retained turnSteerState loop guard. Checks after awaited listBackgroundJobs, after awaited hook ask/evaluation, immediately before steer and after awaited steer before guard insertion make a stale old handler discard late job or ask results, never steer the disposed agent and never reinsert or overwrite a guard or fresh tracking. Fresh sessions reusing the same verified raw id and turn are independent even while multiple old handlers remain pending, and one sibling's completion cannot untrack another handler. Disposal leaves no per-id tombstone or permanent cancellation Map entry; only a still-running handler retains its local cancelled record until settlement. Unverified, null or blank ids keep prior no-guess behavior. An already-dispatched steer cannot be retracted by the host API; a rejection may log sink failure and sets no guard. There is no new adapter timeout, host cancellation or installed-host graceful turn end. Existing live loop-guard and steering policy are unchanged; the Round-28 synchronous key deletion is superseded as incomplete for this asynchronous race, and Round-29 still removes only the verified disposed id's exact key and retains separate compactionSummaries cleanup. Second, adapters/dsh/lib/tools.js answersByQuestion admits raw-click handling only when custom is omitted/undefined, null, or a string, including blank or whitespace strings. The explicit malformedCustom predicate rawCustom!==undefined && rawCustom!==null && typeof rawCustom!=='string' makes a malformed non-string, non-null custom value beside a valid selection bypass both exact offered-label raw submission and recommended-suffix restoration. Such an answer falls through to the collision-safe selected tag beginning [PACT selected] without serializing malformed custom content, never equals an offered label and cannot mint consent through pinned merge_guard_post exact-label handling. Malformed custom without a valid selection stays skipped and unmapped. Genuine single-select raw clicks with omitted, null or blank string custom remain raw; recommended-suffix restoration remains limited to absent, null or blank string custom, nonblank strings stay preserved and tagged, multi-select stays tagged, input snapshots remain deterministic and native DTOs untouched. These are bounded JavaScript adapter changes only. Controlled async/fakeCtx and malformed-kind unit tests plus owned and full JavaScript regressions exercise them; the official F01 and D7 deterministic runtime fixtures do not positively exercise the new disposal race or malformed custom kinds and Round-29 adds no runtime arm, predicate or live-host witness. D7/F05 remains shadow, blocked and ineligible external guidance diagnostics only without graceful installed-host ending; D08 stays docs-only external; F04's original visible-warning criterion remains UNMET with operator-only logs; PB-2 stays unfixed and out of scope; all verdicts, sole raw divergence EV-L8-016 and verified-not-defect AF03 through AF06 are unchanged. Dated accepted candidate observations, not official proof: four changed JavaScript files with hashes and line deltas recorded in the active reconciliation; the hermetic full Node run passed 553 with none failed, cancelled, skipped or todo, duration 27110.3045 milliseconds, focused tool_normalization passed 68 and focused turn_stopping plus turn_stop passed 49 when measured before the disjoint tools edit. Python product is unchanged and no full Python pass is claimed; Round-28 official evidence and sidecar are historical after these tracked edits.

**Historical Round-28 technical note, superseded by the Round-29 record above and retained for provenance only.** Round-28 cleans up the adapter's retained turn-steer loop guard when a session is disposed. The session/disposed handler derives disposedSessionId only through verifiedSessionIdOf({session}), which accepts only the raw nonblank string at agent.session.id, and, when nonblank, calls turnSteerState.delete(disposedSessionId). It deletes only that exact verified key: there is no prefix sweep for the turn-steer map, no widened identifier or sanitization fallback, and no cross-session deletion. Existing compactionSummaries prefix cleanup remains separate and unchanged. Live-session loop-guard behavior remains keyed by the verified session id and current turn; stop_hook_active remains true only for a retained already-steered guard in that same live turn, the turnless guard still resets at pre-step, and a successful enforced steer still records the guard. Disposing one session removes only its own entry, so a later stop on that disposed session's old turn is fresh and an enforced block may steer again. Prefix-overlapping live session ids keep their independent guards. The fakeCtx regression session_disposal_drops_only_its_own_retained_turn_steer_guard verifies this cleanup; it is context-level unit evidence only, adds no installed-host graceful turn-end capability and supplies no runtime-witness predicate.

Round-27 refines only the diagnostic provenance of genuinely unattributed turn-stop records. A missing or null legacy stop gate still logs gate:null. Where a validated gate is present but its runtime mode is explicitly null or unrecognized in an embedder-held or mutated already-normalized runtime settings object trusted by wire(), turn_stop_unattributed reports the sanitized, bounded attribution gate rather than hardcoded null; a pure-control gate renders as empty. This provenance fix changes no originMode selection, deny, guidance, steering or authority and grants no graceful host turn-end capability. normalizeConfig itself still rejects invalid configured modes; the reproduction is bounded to that runtime-settings trust boundary.
Round-19 corrects two landed product seams with no installed-host patch and no gate
verdict or promotion change. Legacy flat bash success recovery is a closed affirmative
native-`bash`-only shape: a plain own-data record with no own `kind`, keys restricted to
`stdout` and `stderr` strings, `exitCode` a finite number exactly equal to `0`, and
optional own `interrupted` exactly `false`. Missing `interrupted` is allowed and the
normalized success returns `interrupted: false`; any other, unknown or extra key
(including `error`, `isError`, `errorMessage`, `interruption` or `signal`), wrong type,
nonzero or non-finite exit, truthy or nonboolean `interrupted`, accessor, exotic or
proxy value, or native `pwsh` remains the untouched wrapped raw value. Strict installed
foreground DTO normalization and descriptor-only JSON argument admission are unchanged.
Project-memory pinned-baseline containment requires both a normalized lexical
strict-descendant check of `baselinePath` under raw request `stateRoot` and a canonical
`resolve(strict=False)` strict-descendant check under the canonical state root; only
after both pass does the resolver return the canonical resolved `baselinePath`. A
symlink-alias `stateRoot` is accepted while raw `request.stateRoot` echo, pinned
`sessionDir` spelling and target are preserved. Equality or escape in either check, or
canonicalization `OSError`, `RuntimeError` or `ValueError`, fails as typed
`ERROR_MISMATCH` `resolver_mismatch` before any `baselinePath` is returned. These are
point-in-time checks with no `openat2`, TOCTOU-free, existence or creation guarantee,
and other resolver paths are not refactored. Round-19 changed no parity verdict or
promotion status; only final emitted and audited Round-19 receipts at that earlier
freeze established the measured counts then. Those Round-19 receipts and counts are
historical only and supply no current proof or eligibility; current proof is only the
newest final official emitted-and-audited evidence bound to the exact frozen delivery
source tree and commit.

Historical Round-20 record, superseded by Round-21 and later rounds and retained for provenance only: at that earlier freeze Round-20 corrected two further landed product seams with no installed-host patch and no gate verdict or promotion change. For project-memory pinned-baseline confinement, after normalized lexical strict-descendant checks and before lenient canonical resolve(strict=False), the resolver then probed each operand with os.path.realpath(strict=True) solely to detect an OS-reported symlink loop (ELOOP). A loop while resolving raw stateRoot or baselinePath or its parent components failed as typed ERROR_MISMATCH resolver_mismatch with no baselinePath returned. The exact state-root message was `cannot canonicalise state root: symlink loop detected while resolving state root`; the exact baseline message was `cannot canonicalise pinned baseline path: symlink loop detected while resolving baseline or its parent components`. State-root loop rejection ran before the public stateRoot availability isdir gate. At Round-20 a cyclic pinned session-directory derivation RuntimeError containing a symlink loop mapped to the baseline loop mismatch while other RuntimeErrors kept their distinct pinned-derivation diagnostic; Round-21 superseded that session-leaf classification with the dedicated typed session-directory message and operand probing; Round-22 retains that behavior and records F-ARCH-R21-01 as verified not a defect. Non-loop OSError, RuntimeError or ValueError retained the canonicalization mismatch, real symlink aliases of stateRoot and contained leaf symlinks to existing targets remained accepted where the existing checks allowed them, raw request echoes and pinned sessionDir spelling remained untouched, and the error payload kept the same pathless typed mismatch keys with no baselinePath and no mutation. Those checks were point-in-time only, added no pinned directory handle or openat2 and made no TOCTOU-free, existence or creation guarantee; other resolver paths were not refactored. For adapter state publication, an existing directory or other non-regular leaf was rejected in preflight and the second check as described above with no chmod of an existing file and cleanup of only the owned temporary, while at rename only a native EISDIR error mapped to typed STATE_PATH_UNSAFE preserving its original cause; other errnos were rethrown identically and neither broad errno guessing nor prevention or rollback of same-UID substitution was claimed. Round-20 changed no parity verdict or promotion status; only final emitted and audited Round-20 receipts at that earlier freeze established its then-current measured counts, and that authority statement and its receipts and are historical only and superseded by Round-21 and later rounds. The earlier Round-19 statements above and this Round-20 record describe superseded authority; current proof is only the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit; the earlier dated generations are historical.

Historical Round-22 record, accepted at that earlier freeze and retained for provenance
only: its product behavior remains landed, while its inaccurate universal description of
all new resolver tests is withdrawn and corrected by the Round-23 paragraph below.
Round-22 makes no installed-host patch and no gate verdict or promotion change. It
refines Round-21 ownership checks for the adapter-owned strict socket-parent mode and
records F-ARCH-R21-01 as verified not a defect while retaining the dedicated cyclic
session-leaf rejection. Round-22 refines ownership checks for the Round-21 adapter-owned
strict socket-parent mode without adding an installed-host patch or widening legacy
helpers. In JS strict existing-state validation, existing non-final ancestors may be
owned by the current uid or root uid 0 (for example root-owned /private/tmp platform
aliases); foreign-owned ancestors are refused before creating state or private
directories or repairing them, while the final existing adapter-owned state root must be
owned by the current uid and newly created directories are owned by the current user
with mode 0700. A missing canonical root beneath a root-owned platform prefix is
supported; root-owned existing final state roots and foreign roots or ancestors are
refused. Python _canonical_adapter_root refuses the filesystem root, requires an
existing physical canonical root to be a real directory owned by the current effective
uid, and for a missing root requires its nearest existing physical ancestor to be owned
by the current effective uid or root; foreign ancestors are refused before creation. The
retained Round-21 guarantees remain: adapter-owned mode requires the exact raw derived
parent and dsh-<pid>-<counter>.sock leaf shape; explicit configured paths,
direct/default CLI without opt-in and unopted helpers retain prior contracts; raw alias
spelling is returned for bind, identity and cleanup; JS and Python validations occur
before hooks import, after tree pin before unlink/bind, and before identity payload,
dead-record pruning or temp creation. Existing below-root symlinked parents remain typed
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
official proof authority is historical and superseded by Round-23.

Round-23 comprised two changes on the same tracked source: first, correction of the inaccurate Round-22 pinned-session resolver documentation truth; second, the S1 JavaScript pin-state classifier Unicode parity fix for type-1 HTML block tokens. The pinned-session resolver tests were always correct; the earlier Round-22 universal statement that all new resolver tests were pathless typed errors is withdrawn. Round-23 did not change receipts-production behavior or installed-host code, patched no installed host, and changed no gate verdict, parity verdict or promotion. Round-22 product behavior and the F-ARCH-R21-01 verified-not-defect record remain landed and continue to govern socket-parent and pinned-session-leaf classification.

The cyclic negative resolver cases return typed pathless ERROR_MISMATCH resolver_mismatch with no baselinePath and no tree or state mutation. The separate valid non-cyclic baseline-resolution case returns status ok and ok true with baselinePath present at the resolved existing dotted baseline claude-md-baseline.json and sessionDir at the distinct sanitized underscore leaf claude-md-baseline_json; it does not create that sanitized leaf and leaves the tree and state unchanged.

The S1 product defect was in adapters/dsh/lib/project-memory-guard.js: JS bestEffortPinState matched HTML type-1 block tokens with ECMAScript /iu rather than following the pinned Python shared.claude_md_markers._HTML_BLOCKS re.I literal folds. Counterexamples measured against that pinned oracle include the opening <scrİpt> (U+0130), which drove pinned pin-state found with count 2 while the old JS classifier returned found with count 1; closing and no_markers variants also diverged, risking a wrong stored pin state or count. The Round-23 S1 fix changes only MARKDOWN_HTML_BLOCKS type-1 start and end recognition for the four tokens script, pre, style and textarea in adapters/dsh/lib/project-memory-guard.js, replacing /iu with explicit flag-free character classes built from Python re.I literal folds: i/I with U+0130 and U+0131, s/S with U+017F, and the internal helper also encodes k/K with U+212A although the four type-1 tokens do not use k. The generic helper and tokens list are internal; other Markdown parsing, pin counting, types 2-5, exports and dependencies are unchanged. The fix makes no claim of universal or full Python-versus-JavaScript regex or Unicode parity beyond these measured type-1 HTML token literals.

Round-23 JS tests were added only in adapters/dsh/test/project_memory_guard.test.js. The existing pinned-oracle differential is extended with 10 named Unicode type-1 cases. A type-1 token matrix covers 228 documents: 60 distinct positive variants plus 168 negative fold controls, each with fixed independently derived verdicts cross-checked against the real pinned Python oracle. A deterministic corpus covers 180 seeded Unicode mixed documents plus two structured positive found cases, verified against the real pinned oracle. As dated, scoped pre-freeze owner and lead candidate observations only, the owning product owner reported the targeted two-file Node run at 43 passed for project_memory_guard.test.js and project_memory_integration.test.js, and the full Node tests/*.test.js suite at 524 passed, 0 failed, 0 skipped and 0 cancelled; the lead independently re-ran the focused matrix green. These are not official Round-23 evidence, receipt predicates, eligibility or final frozen-suite results. No official Round-23 receipt count or hash is claimed here.

At that earlier freeze, Round-23 proof authority was only the final official emitted-and-audited Round-23 receipts on the exact frozen Round-23 source tree. Dated owner candidate observations were not official evidence and established no measured count or eligibility; only final emitted and audited Round-23 receipts at the exact frozen Round-23 source tree established that freeze's measured counts.

Current proof and eligibility are generic: only the newest final official emitted-and-audited evidence bound to the exact frozen delivery source tree and commit supplies current measured counts, proof or eligibility. A later final generation supersedes earlier official proof as historical; missing, stale, unaudited, dirty or mismatching evidence supplies none. Candidate observations, earlier official generations and superseded snapshots establish no current proof or eligibility.

Round-24 records PR #64 peer-review truth remediation and its landed tracked corrections without changing any gate verdict, parity verdict or promotion. Foreground shell result normalization is affirmative only for a stopped-free rich DTO: any own stopped property on the nested installed bash or pwsh foreground result, regardless of value or type (including strings such as user or tool call aborted with exitCode 0), fails closed to the untouched raw wrapped result and never retires a pinned merge token; the strict descriptor-only, closed-field, stream, sandbox and legacy affirmative contracts and terminal_send's separate closed five-field foreground schema are unchanged. F-ARCH-02 is corrected without weakening its original user/model-visible honesty requirement: missing, throwing or rejecting job services emit only structured operator/developer deps.logger.warn diagnostics (JOBS_SERVICE_UNAVAILABLE); job entries remain null and background_tasks is simply omitted, and no notify, inject, steer, prompt or other user/model-visible nonfatal diagnostic is delivered. Installed DSH provides no safe non-waking idle user/model-visible warning channel, so that original stronger requirement remains UNMET as delivered and is recorded as a documented external host/channel limitation alongside EXT-F04 live reachability. This is truthful documentation remediation, not an implemented visible-warning repair, and it does not rename or upgrade any verdict. Other landed corrections are bounded: boundedTaskField truncation excludes a dangling high surrogate before the ellipsis instead of emitting a lone surrogate; task-mirror hook additions preserve an own metadata key named __proto__ as an own data property; HarnessWorker spawn errors reject startup with a typed WorkerSpawnError (reasonCode worker_spawn_failed) without crashing the host, with per-attempt owned-child cleanup; foreign pinned-owner verification compares a valid recorded process_key start token with the observed live start and treats a valid mismatch as positive PID reuse while malformed, ambiguous or unobservable token evidence remains unknown/preserve; project-memory guard managed-block recognition follows the pinned Markdown boundary grammar for HTML blocks and fences conservatively and never writes through uncertain boundaries; mergeOwnership accepts only an exact validated canonical foreign block before splice. These are bounded corrections and claims, not universal regex, process-tree, host-visibility or product-parity guarantees. At that earlier Round-24 freeze, only the then-final official emitted-and-audited receipts on the exact frozen source tree established that freeze measured counts or eligibility. They are historical under the generic policy above, and no final Round-24 count, fingerprint or receipt hash is anticipated here. As dated, scoped pre-freeze candidate observations only, the lead accepted the frozen product candidate at uncommitted baseline b4d3c9a: the owning implementers reported Node 535 tests, 535 passed, 0 failed, 0 skipped, exit 0 for the hermetic js-bridge suite (31230.54 ms) and a separate state-security hermetic --test-concurrency=1 run passed with duration 103825.486 ms; focused JavaScript runs passed 135/135 and guard-plus-integration 46/46 (guard 31, integration 15). Those are dated scoped candidate results, not official Round-24 evidence, receipt predicates, eligibility or a fresh complete official Round-24 pass count; lead final full hermetic suites run after docs freeze/commit, and official evidence is emitted and audited on the final frozen tree. No Python product or test logic changed in this round. Measured candidate source hashes are tools.js 9f311a1f45ee32bc36c7af1e0ac68b509cf5d7d6f59e0eea365e502bda060059, worker.js a26ecedf84752ac900a7d9c4c2e01b9ee99c7cba83582775373abe06800d7059, tasks.js 2b7482e6d7cbbe9be8bed3499087450910c8d2f4958ac30a902ae637d31cdfb5, index.js 9212d48f2d1ff4a6584fd15d12ec07951aa7c14aa7101cff5b6521301f1cb6a0 and project-memory-guard.js 96f81a8f118b4696e722c50939d9a8c9139079272c17aa74ef03f179880beaff. The JS worker startup repair covers the warm-spawn hardening only: a typed stable WorkerSpawnError, immediate permanent child error listener, startup race waking on error or exit without unhandled rejection, cleared owned state, bounded timeout/cleanup and working repaired retry; post-warm errors are logged without discarding a healthy child. PB-2, Python warm SIGTERM SystemExit, is a pre-existing defect left untouched and out of scope in Round-24: it is not fixed, not closed_fixed and no verdict is upgraded. Process-key verification is POSIX darwin/linux/freebsd only; real ps lstart has one-second coarse resolution and a same-second PID recycle can match and fail safe as live/preserve, never as unsafe takeover. reconcile.js is unchanged; G-69 liveness reuse suppresses only optional reconciliation and grants no ownership, so no fix to reconciled PID identity is claimed. The managed-block guard matches the pinned locator for common ABSENT and canonical FOUND cases and is intentionally more conservative in three tested classes: a managed block wrapped in multiline HTML, a complete leading valid block followed by an unclosed fence, and uncertain boundaries; it does not claim exhaustive equivalence beyond tested classifications. mergeOwnership rejects leading/trailing injected junk, BOM, duplicate or malformed foreign blocks with foreign_block_not_canonical_exact before any splice. The surgical tracked .gitattributes rules cover 153 immutable historical artifact whitespace findings without changing archived bytes; the excluded closure markdown's blank line at EOF remains its author's correction, and no final clean triple-dot diff-check or official closure result is claimed here.

Evidence provenance is a generation-time snapshot rather than a guarantee of the final archive count. The provenance/ext-evidence.json file is produced in the earlier generation phase: its archiveVerification.objectCount is computed at generatedAtUtc before the boundary lane later archives its scripts, so it can be lower than the final bundle count. For example, the initial Round-17 provenance snapshot recorded 38 objects while the final accepted manifest and audit recorded 40. The final accepted manifest and audit are authoritative for the delivered evidence bundle, and external-evidence closure is assessed separately by dispositions and provenance. No fixed future provenance or archive count is claimed in advance, and a provenance snapshot count is never substituted for final manifest or audit counts.

The runtime-witness supervisor separately samples the process table continuously at
a default 100 ms interval. Root identity is recorded only from a successful snapshot
while `proc.poll() is None` positively confirms the original unreaped Popen root is
live and a row has `pid==pgid==root_pid` with a ps-start; a poll status or exception
skips all new root, descendant and anchor discovery for that sample while retaining
earlier verified identities, anchors and accounting. The structured diagnostics
distinguish `rootAnchorState: never_verified` (`rootAnchorCaptured: false`,
`rootIdentityVerified: false`), `anchored` and `verified_empty` (captured and not
revoked, `rootIdentityVerified: true`, including a verified-empty clear on normal
exit), and `revoked` (captured but a visible root leader identity mismatch,
`rootIdentityVerified: false`). `rootUnverifiedReason` is
`transientSnapshotOrFastExit` when never captured and
`rootIdentityMismatchRevoked` when revoked; any residual `observationError` is
preserved. A normal exit whose root was never verified or was revoked is non-ok
`root_group_unverified` with `groupGone: false` even when observed residual targets
disappear; a final probe failure is `observation_failed`.

Each observed detached group leader with `pid==pgid`, excluding our own and root
groups, anchors its numeric PGID to that leader's ps-start; an observed non-leader
member contributes only its exact pid+start identity, never blanket PGID ownership.
Every snapshot revalidates an anchor: a visible leader PID with a different start
revokes it immediately, a successful complete snapshot with no live member clears it
so a known later reuse is not targeted, and PGID expansion occurs only under an
anchor that still matches identity evidence. Numeric membership alone never grants
ownership or adds a target. Verified anchored PGIDs are intentionally cleaned with
`killpg`, including a surviving same-group member after its observed detached
leader exits even if that member was never sampled itself, because the kernel
reserves the PGID while live members remain. Only verified anchors authorize that
numeric-group targeting; unverified numeric PGIDs are never signalled as targets.
`termination.treeSnapshot.groups` is a candidate inventory of numeric groups from
the pre-signal snapshot, not a list of verified anchors or proof that every entry
was signalled.

During forced termination for inactivity, hard ceiling or output limit overflow only,
while `proc.poll()` is still `None` and the root anchor was not visibly
mismatched/revoked, the supervisor directly signals the live owned root's individual
PID when verified targets are unavailable or omit it. That PID is this supervisor's
own unreaped child and cannot yet have been reused; this fallback never signals a
numeric PGID. It is not used after root exit or reap, when poll returns a status or
raises, after visible mismatch or revocation, or during normal-exit residual cleanup.
A forced run whose probes never verify the root remains non-ok with `groupGone`
false even if the direct individual signal killed and reaped the owned root: it
reports `root_group_unverified` when disappearance and reaping are confirmed, or
`termination_failed` when probes cannot confirm them. A normal exit that never
established a live root anchor, or whose anchor was revoked, sends no PID fallback
and no numeric PGID signal. An early exit or transient first-sample probe failure can
leave a quiet same-root-group survivor unreported; the non-ok `root_group_unverified`
status is fail-closed reporting, not proof of cleanup.

Diagnostics include `termination.rootIdentityVerified`, `termination.rootAnchorCaptured`,
`termination.rootAnchorState`, `termination.rootUnverifiedReason`,
`termination.descendantObservation`, `termination.residualObservedTargets` and
`termination.observationError`. This is not universal containment or absolute
PID/PGID-reuse immunity. Three explicit limits remain. A descendant that detaches and
is orphaned wholly between samples can survive with status `ok`. An early exit or
transient first-sample failure before root capture can leave a quiet same-root-group
survivor, reported non-ok `root_group_unverified` rather than as verified cleanup or
a containment proof. Also, if a verified group becomes completely empty and its
numeric PGID is recycled to an unrelated group whose visible leader also exits
entirely between snapshots, only unrelated surviving same-PGID members remain
visible; with portable `ps`/`lstart` and `killpg` they are indistinguishable from our
unsampled same-group members and may be attributed to the anchored group or
signalled by group until a successful snapshot observes an empty group or a differing
leader. The same bounded kernel TOCTOU residual applies to both the anchored root
group and observed detached-leader anchors. `ps` `lstart` is a textual
one-second-granularity portable start marker, not `pidfd` or `cgroup` ownership. The
supervisor still resets inactivity only on actual captured forward progress
(stdout/stderr, including structured `PACT_RUNTIME_PROGRESS` lines), enforces a fixed
absolute hard ceiling, preserves raw partial stdout plus a progress/watchdog
diagnostic on timeout, and confines scratch to the canonical `/tmp` root while
rejecting a false root-mutation claim. These are deterministic tooling facts with
the disclosed external limits, not an installed-host model execution or live
steering claim.

Test-only installed-ASAR coverage in `adapters/dsh/test/apply_patch_oracle.test.js`
reads the installed rc.4 `parsePatch` function from the ASAR read-only in memory,
without extraction or writing, and executes that real installed parser by default
over a deterministic generated corpus. The recognizer admits at most one
`*** End of File` anchor per hunk; repeated EOF markers after an anchored hunk
make the whole patch `limited` with reason `malformed_patch`, bounded
`targetCount` and no `file_path`, never an additional anchor or picked target.
Single valid EOF anchors and the other canonical controls remain accepted. Two
real-oracle lanes (measured read-only identity and admitted-single soundness) check
that every adapter-admitted single plan is accepted by the installed parser with
the same sole target; real-oracle controls also record agreement where both the
recognizer and the installed parser reject the repeated-EOF forms. The installed
parser may accept more shapes than the deliberately conservative recognizer, so
this is one-sided soundness coverage over the deterministic corpus, not full
installed-grammar parity or a complete adversarial grammar proof. When the
ASAR is absent or unreadable, those two real-oracle lanes explicitly skip while a
separate static observed snapshot/fixture test still runs without executing the
installed parser. This is a real installed-parser differential oracle, not a live
installed-host invocation, native tool execution or enforcement claim, production
behavior or a reason to promote `worktree_guard`.

To run against a working checkout instead of the pin — for testing an upstream
change before it is tagged — link it once:

```sh
pact dev link --plugin ../PACT-Plugin
pact doctor            # plugin root: ... (dev-link), reports a dirty tree
pact dev unlink
```

Precedence is `PACT_PLUGIN_ROOT` (one command), then the link, then the pin. A
link whose tree has moved or been deleted is ignored rather than breaking every
command, and `doctor` warns when the tree in use has uncommitted changes.

- [docs/plan.md](docs/plan.md) — the approved plan: contract, adapters, milestones.
- [docs/roadmap.md](docs/roadmap.md) — the living universalization roadmap: gap register, milestones, session protocol.
- [docs/progress.md](docs/progress.md) — where the implementation is, and what is next.
- [docs/architecture.md](docs/architecture.md) — subsystem map.

## Layout

- `vendor/pact-plugin` — PACT, pinned as a git submodule. Never edited.
- `harness/pact-pin.json` — the pin of record; CI compares it against the submodule.
- `harness/upstream-surface.v1.json` — the extracted surface baseline.
- `python/src/pact_harness/` — the runtime.
- `adapters/dsh/` — the cordis bridge.
- `adapters/kimi-code/` — the Python-standard-library Kimi host plugin and captured wire fixtures.
- `tools/` — repository tooling, including the upstream sync script.

## Publishing

A tag whose version matches every manifest triggers the release lane: both test
suites, the vendor-pin check, the build, a GitHub release, and optionally PyPI
and npm.

- **npm**: the bridge is published by the release lane with trusted publishing
  (OIDC), no stored token, under the `@pact-harness` scope. Register a trusted publisher on
  npmjs.com for `@pact-harness/dsh` (GitHub Actions, owner `michael-wojcik`, repository `pact-harness`, workflow
  `release.yml`, environment `npm`, direct publish allowed), then set the repository
  variable `NPM_PUBLISH=true`. The first publish must follow within two days of registering.
- **PyPI**: register a pending trusted publisher on PyPI (project
  `pact-harness`, owner `michael-wojcik`, repository `pact-harness`, workflow `release.yml`,
  environment `pypi`), then set the repository variable `PYPI_PUBLISH=true`. The lane exchanges
  OIDC for a short-lived token, so no PyPI secret is stored.

## License

MIT; see [LICENSE](LICENSE). PACT is MIT and remains the property of its authors;
see `vendor/pact-plugin/LICENSE`.
