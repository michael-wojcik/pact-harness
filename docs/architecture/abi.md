# The adapter ABI: pact.event.v1 and the four adapter calls

Status: G-18 deliverable for P5. This document is derived from the code and is
load-bearing: the spec-only host in `python/tests/contract/` implements it without
importing either shipped adapter, and the ABI witness suite proves the claims here.

## 1. Scope and the honest limit

This is the harness-side ABI. It specifies what a platform adapter must do and what
the harness guarantees in return: the event envelope, the four adapter calls, the
vendored stdin frame, and the hook child environment.

It does **not** specify or prove a host bridge. A bridge -- the thing that receives
a platform's native callbacks, decides what is worth reporting, and renders a
directive back into the platform's decision shape -- is per-host glue outside this
ABI by design; `adapters/dsh/` is the DSH bridge, `adapters/kimi-code/` is the
Kimi Code bridge, and `python/src/pact_harness/adapters/antigravity_bridge.py` is
the Antigravity bridge. All three shipped non-Claude hosts share this ABI and
its §4/§5 isolation contract.

Anything a platform needs to know about PACT is in this document. Anything PACT
needs to know about a platform is data: the capability declaration and the
applicability table.

## 2. The event envelope (pact.event.v1)

`EventV1` is a frozen dataclass; `EventV1.from_dict` is the decoding entry point.
`v` is the integer contract version and must be 1.

| field | required | content |
|---|---|---|
| `v` | yes | contract version, exactly 1 |
| `id` | yes | event id, `[A-Za-z0-9_-]`, at most 64 characters |
| `kind` | yes | one of the 14 kinds below |
| `at` | yes | RFC 3339 timestamp string (a naive timestamp is rejected) |
| `adapter` | yes | the platform id that produced the event (`dsh`, `claude-code`, `kimi-code`, `antigravity`, ...) |
| `session` | yes | `{id, cwd}` required; `project_dir`, `transcript_path` optional |
| `actor` | no | `{role, name, id, type}`; role is `lead`, `teammate` or `unknown` (default) |
| `team` | no | `{name}` or null |
| `tool` | by kind | `ToolRef` or null; **required** for `tool.pre`, `tool.post`, `tool.fail`; forbidden otherwise |
| `task` | by kind | `TaskRef` or null; **required** for `task.completed`; forbidden otherwise |
| `payload` | no | platform payload fields the contract can carry; default `{}` |
| `raw` | no | the platform's native frame, opaque to the harness; default `{}` |

A `ToolRef` carries `canonical` and `native` (both required), `input` (mapping,
default `{}`), and optional `result`, `error`, `call_id`, `parent_call_id`,
`is_sub_dispatch`. A `TaskRef` requires `id` and may carry `subject`, `team_name`,
`teammate_name`, `status`, `owner`.

### 2.1 Kinds and the manifest map

The 14 kinds are `session.start`, `session.end`, `prompt.submit`, `tool.pre`,
`tool.post`, `tool.fail`, `agent.spawn.pre`, `agent.start`, `agent.stop`,
`agent.idle`, `task.completed`, `compact.pre`, `compact.post`, `turn.stop`.

`runtime.manifest.MANIFEST_BY_KIND` is the single map from kind to the vendored
manifest event; it is the one source both adapters and the engine import:

| kind | manifest event |
|---|---|
| `session.start` | `SessionStart` |
| `session.end` | `SessionEnd` |
| `prompt.submit` | `UserPromptSubmit` |
| `tool.pre` | `PreToolUse` |
| `tool.post` | `PostToolUse` |
| `tool.fail` | `PostToolUseFailure` |
| `agent.spawn.pre` | `PreToolUse` |
| `agent.start` | `SubagentStart` |
| `agent.stop` | `SubagentStop` |
| `agent.idle` | `TeammateIdle` |
| `task.completed` | `TaskCompleted` |
| `compact.pre` | `PreCompact` |
| `compact.post` | `PostCompact` |
| `turn.stop` | `Stop` |

### 2.2 Validation rules

* Every contract-defined object level rejects unknown keys (`reject_unknown`).
  The free-form payloads (`payload`, `raw`, `tool.input`, `result`, `error`) are
  optional objects and do not reject unknown keys. A platform-specific key in a
  native frame is therefore a contract error, not an ignored field. This
  is deliberate: silent drift is how a harness quietly stops understanding its
  input.
* `id` values (event, session, actor, tool call ids) use the `[A-Za-z0-9_-]`
  alphabet and are at most 64 characters; adapters map native identifiers into it.
* Unknown `kind` values are rejected; the set is closed.
* `tool` is required for the three tool kinds and forbidden elsewhere; `task` is
  required for `task.completed` and forbidden elsewhere.

### 2.3 The canonical tool vocabulary

`runtime.vocabulary.CANONICAL_TOOLS` is the contract's vocabulary, and it is Claude
Code's vocabulary because the vendored gates are written against it. Translation is
an adapter's job: `shell` -> `Bash`, `read_file` -> `Read`, `edit_file` -> `Edit`,
`delegate` -> `Agent`. An unmapped native name is passed through unchanged rather
than dropped: the gates treat it as unclassified (which conformance reports), and
dropping it would look like a pass.

## 3. The adapter protocol

`adapters.base.PlatformAdapter` is a runtime-checkable Protocol with an `id`, a
`CapabilitySet`, and four calls. An adapter does these four things and nothing else.

### 3.1 normalize(native: Mapping) -> EventV1

Turn one native event into `pact.event.v1`. The adapter is responsible for:

* mapping its native event names onto the 14 kinds and its native tool names onto
  the canonical vocabulary;
* translating its native role model into `actor` (`lead` / `teammate` / `unknown`);
* populating `session`, `tool`, `task`, `team` and the documented payload fields;
* preserving the native frame in `raw`.

It must fail on input it cannot understand; `EventV1` performs the contract
validation.

### 3.2 legacy_stdin(event: EventV1) -> LegacyFrame

Produce the bytes the vendored hooks read on stdin (section 4). `LegacyFrame` is
`(data: bytes, source: str)`; `source` is a short human-readable provenance label.

A raw passthrough is permitted: when the platform already delivered a frame the
vendored hooks can parse, an adapter may pass that frame through (with
`source` = `raw-frame`) instead of synthesising one: the bytes are the platform's
frame re-serialised unchanged in content, not a byte-for-byte copy (the Claude
Code adapter re-emits `event.raw` through `json.dumps`, `claude_code.py:240-242`). The Claude Code adapter
does exactly this whenever `event.raw` is non-empty -- that is the CLI hook shim
path. A passthrough frame is the platform's own frame, so its fields are
authoritative over the normalised event where they overlap.

Declared exception -- the Claude synthetic fallback. When `event.raw` is empty the
Claude Code adapter synthesises a legacy-compatibility frame that is NOT the
section 4 contract: it emits `tool.native` rather than the canonical tool name,
copies every `event.payload` key instead of the documented list, omits
`project_dir`, `task_status` and `task_owner`, and overwrites `team_name` with
`event.task.team_name` even when that is null (so a team name can be dropped).
This fallback is deliberately outside sections 3.2/4: aligning it to section 4
would change Claude hook input and is not part of P5. It is pinned by
`python/tests/contract/test_abi_claude_fallback.py`; new adapters implement
section 4, not this fallback.

Declared boundary -- DSH typed failure serialization (A10 / F-01). The neutral
`EventV1` model keeps `ToolRef.error` as the original mapping (`tool.error` is a
free-form object; unknown keys are preserved and survive a round trip).
`DshAdapter.legacy_stdin` does not copy that mapping into the hook-facing frame.
On a `tool.fail` whose `tool.error` is present, it emits `error` as the typed
string `tool.error["message"]` only when that value is a string, and emits
`is_interrupt` as the stored boolean when `tool.error["is_interrupt"]` is a
boolean. A missing or non-boolean flag (including `null`) fails closed to `true`.
Extra metadata such as a structured error code stays on the neutral event and is
not copied into the legacy frame. If `message` is absent or not a string, neither
`error` nor `is_interrupt` is emitted, so the hook cannot retire a merge token on
it. This is the hook-facing boundary, not a native failure taxonomy: the bridge
classifies the neutral `{message, is_interrupt}` from the host result and abort
truth signals, while the pinned failure branch reads a string `error` and a typed
`is_interrupt`. Sections 4.4 and the claim matrix's `event.tool.fail` honest
limit state the same boundary, and the frozen verdict stays `DIFFERENT_ACTIONABLE`.
Pinned by `python/tests/test_dsh_legacy_frame.py` and the DSH spec host in
`python/tests/contract/test_abi_frame_equivalence.py`.

### 3.3 hook_env(event: EventV1, context: AdapterContext) -> HookEnv

Produce the child process environment (section 5). `AdapterContext` carries
`plugin_root`, `state_root`, `python`, `harness_pid` and `base_env`;
`context.env_values()` returns `base_env` when non-empty, else the process
environment. `HookEnv` is `(values: Mapping[str, str], suppressed: tuple[str, ...])`.

The environment must be derived from the **normalized event**, never from raw-frame
fields: the engine has always built the child environment from `session.id` and
`session.project_dir or session.cwd`, and every adapter must reproduce exactly that
mapping. (P5 fixed the Claude Code adapter here: it had been reconstructing the
session id and project dir from the raw frame, which changed
`CLAUDE_CODE_SESSION_ID` for a sanitized id and `CLAUDE_PROJECT_DIR` when
`project_dir` differed from the raw `cwd`.)

### 3.4 render(directives: Sequence[Directive], event: EventV1) -> list[Directive]

Adjust the decoded directive list for the platform's own decision model. The
directive envelope is `pact.directive.v1` with kinds `deny`, `ask`, `cancel`,
`allow`, `inject`, `notify`, `block`, `compact_instructions`, `silent` and
`hook_error`. A host whose decision union accepts those shapes returns them
unchanged.

## 4. The vendored stdin frame contract

The vendored hooks read a Claude-Code-shaped JSON object on stdin. This frame was
implicit between the two shipped adapters; this section makes it implementable from
the spec alone.

### 4.1 Event name

`hook_event_name` is the manifest event for the kind, from the table in 2.1.
`tool.pre` and `agent.spawn.pre` both run `PreToolUse`; the kind distinction is
carried by the payload shape, not the name.

### 4.2 Identity fields (in this order)

| frame key | source |
|---|---|
| `hook_event_name` | the kind's manifest event |
| `session_id` | `session.id` (already normalized) |
| `cwd` | `session.cwd` |
| `project_dir` | `session.project_dir`, when present |
| `transcript_path` | `session.transcript_path`, when present |
| `team_name` | `team.name`, when a team is present |
| `agent_type` | the role label, see 4.3 |
| `agent_name` | `actor.name`, when present |
| `agent_id` | `actor.id`, when present |

The table describes a synthesised frame. A passed-through raw frame (section
3.2) may carry the platform's original identifiers: its `session_id` can differ
from `session.id`, which was sanitised into the contract's id alphabet. That is
a documented residual: the child environment always uses the sanitised
`session.id` (`CLAUDE_CODE_SESSION_ID`), while a passed-through frame carries the
raw id. The DSH bridge always synthesises its frames, and the CLI hook shim --
the only raw-passthrough path today -- is the shipped bridged mode (`pact install
claude-code`'s bridged option; `install/claude_code.py:70`, `plan.md:345`), so the
residual applies to that mode rather than a diagnostic-only path. A future bridge that passes raw frames through must
either accept this residual or map the raw id itself.

### 4.3 The role label

The vendored hooks classify a lead by the literal value `pact-orchestrator` in
`agent_type` (the Claude adapter's `LEAD_AGENT_TYPES` also accepts the prefixed
form `PACT:pact-orchestrator`). A host must map its own lead role to
`pact-orchestrator`. For a teammate the label is `actor.type`, else `actor.name`,
else the fallback `pact-teammate`. For an unknown role the field is omitted.

### 4.4 Tool block

For `tool.pre`, `tool.post` and `tool.fail`, after the identity fields:

* `tool_name` = `tool.canonical` (the canonical vocabulary, never the native name);
* `tool_input` = `tool.input`;
* `tool_response` = `tool.result`, when present;
* `error` and `is_interrupt` on `tool.fail` are serialized from the neutral
  `tool.error` mapping; they are not a copy of that mapping. The neutral
  `ToolRef.error` remains the original free-form mapping (section 2.2). The DSH
  adapter, as declared in section 3.2, emits `error` as the string
  `tool.error["message"]` only when it is a string, plus a boolean
  `is_interrupt` from `tool.error["is_interrupt"]` that fails closed to `true`
  when missing or not a boolean (including `null`). Extra keys are not copied,
  and without a string `message` neither field is emitted. The Claude synthetic
  fallback instead emits the mapping as `error` and is outside this section's
  contract; a raw passthrough frame keeps its own failure fields as authoritative;
* `tool_use_id` = `tool.call_id`, when present.

For `agent.spawn.pre`, the frame carries the synthetic Agent call: `tool_name` is
`Agent` and `tool_input` is built from the payload keys `subagent_type`, `name`,
`prompt`, `description`, `run_in_background`, in that order, including only the
keys present.

### 4.5 Task block

For `task.completed`, after the tool block: `task_id` = `task.id`, `task_subject`,
`team_name` (`task.team_name` overrides the identity value when present),
`teammate_name`, `task_status`, `task_owner` -- each included only when present.

### 4.6 Payload fields

Copy these fields from `event.payload` when present, in this order:

`source`, `compact_summary`, `last_assistant_message`, `background_tasks`,
`session_crons`, `stop_hook_active`, `prompt`, `subagent_type`, `name`,
`description`, `run_in_background`.

### 4.7 Serialization

* UTF-8 JSON, one line.
* Compact separators: `json.dumps(..., ensure_ascii=False, separators=(',', ':'))`.
* Fields whose value is null (None) are omitted; empty containers are kept.
* Keys are emitted in the documented order. Order is part of the contract: the
  W-ABI-2 witness compares frame **bytes** against the DSH adapter for the same
  neutral event.

### 4.8 Required keys and degrading on absence

A valid frame carries `hook_event_name`, `session_id` and `cwd`. Every other field
is conditional, and the vendored hooks degrade when it is absent. The harness
deliberately withholds data it cannot honour rather than guessing a plausible value
(section 5); a frame must not reintroduce a field just because a platform has it.

Section 4 describes the conforming synthesised frame. The Claude Code adapter's
synthetic fallback is the declared exception described in section 3.2: it is
pinned by `python/tests/contract/test_abi_claude_fallback.py` and no witness
claims section-4 equality for it.

## 5. The hook environment contract

`runtime.env.build_hook_env` defines the child environment. An adapter's `hook_env`
must produce its output, derived from the normalized event:

| variable | value |
|---|---|
| (base) | `base_env`, or the process environment when `base_env` is empty |
| removed | `CLAUDE_ENV_FILE`, `CLAUDE_CODE_TASK_LIST_ID` |
| `CLAUDE_CONFIG_DIR` | `state_root` |
| `CLAUDE_PLUGIN_ROOT` | `plugin_root` |
| `CLAUDE_PID` | `harness_pid` (the harness process) |
| `CLAUDE_PROJECT_DIR` | `session.project_dir or session.cwd` |
| `CLAUDE_CODE_SESSION_ID` | `session.id` |

`HookEnv.suppressed` names the removed variables. Their absence is honest: a hook
sees a value it cannot honour as missing and degrades, rather than as a
plausible-looking wrong value. `CLAUDE_ENV_FILE` is the canonical example -- Claude
Code's channel for exporting variables into later Bash environments has no
cross-platform equivalent, so the harness drops it.

## 6. The engine path and the import invariant

`engine.evaluate(event, config, adapter=None)` resolves the adapter (the explicit
argument, else `adapters.registry.get_adapter(config.adapter_id)`), calls
`legacy_stdin` once and `hook_env` once, runs every vendored hook registration for
the kind's manifest event with those bytes and that environment, folds the hook
outcomes into directives, and calls `render`.

All four calls are load-bearing on this path. In particular the contract suite
proves that an adapter's `hook_env` override reaches the hook child environment
(`test_engine_honors_the_adapters_hook_env`); before P5 the engine path used
three of its four calls — `hook_env` existed in the protocol in
`adapters/base.py`, but `engine.evaluate` built the environment itself.

### 6.1 Import invariant

`engine.py`, `contract/` and `runtime/` never import a concrete platform adapter
(`adapters.dsh`, `adapters.claude_code`, `adapters.kimi_code`, `adapters.portable`,
`adapters.antigravity`, `adapters.antigravity_bridge`). Module-level adapter
imports are forbidden in the core; function-local imports are allowed only for the
composition seam (`adapters.registry`) and the ABI interface (`adapters.base`).
`runtime/warm.py` uses the registry seam inside its evaluation child, and the engine
does the same when it has to resolve an adapter by id. The witness
(`test_abi_import_graph.py`) checks this statically with an AST walk and at runtime
in a fresh interpreter.

## 7. Implementing a new host adapter

1. Implement the four calls (`normalize`, `legacy_stdin`, `hook_env`, `render`).
2. Map native event names onto the 14 kinds and native tool names onto the
   canonical vocabulary; pass unmapped names through unchanged.
3. Map the native role model onto `lead` / `teammate` / `unknown` and the lead
   label `pact-orchestrator`.
4. Preserve the native frame in `raw`; do not put platform-only keys anywhere the
   contract validates.
5. Emit the frame exactly as section 4 specifies (field set, order, compact JSON,
   None omission).
6. Build the child environment exactly as section 5 specifies, from the normalized
   event.
7. Declare capabilities and applicability data; claim only what the platform can
   observe.
8. Run the contract suite with an adapter that imports no shipped adapter module.
   The bridge that delivers the platform's callbacks and renders the decisions is
   separate glue outside this ABI.

## 8. Versioning

The envelope version is the integer `v` (currently 1) and is checked on every
event. Additive changes are still contract changes: unknown keys are rejected, so
adding a field is a versioned change, not a silent extension. The frame and
environment contracts in sections 4 and 5 are versioned with the harness; the
vendored hooks are the reference implementation of what the frame must satisfy.

## 9. Witness map

| witness | file | what it proves |
|---|---|---|
| W-ABI-1 | `test_abi_contract.py` | the spec-only host drives the real engine and vendored hooks over the kind matrix, with a non-Claude native vocabulary, and the outcome matches the DSH adapter |
| W-ABI-2 | `test_abi_frame_equivalence.py` | for the same neutral event, the spec-only frame bytes and environment map equal the DSH adapter's; the Claude Code adapter is pinned to the same environment contract, including raw-vs-normalized divergence |
| W-ABI-3 | `test_abi_negative_control.py` | three DSH-specificity reintroductions fail for their stated reason: an adapter requiring `DSH_SESSION_ID`, an engine reading `DSH_PROFILE`, a DSH-only event key rejected by `EventV1` |
| W-ABI-4 | `test_abi_import_graph.py` | the core imports no concrete adapter (static AST plus a fresh-interpreter runtime check), and the spec-only host imports only the ABI interface |
| W-ABI-5 | `python/tests/test_tier_declarations.py` | the declared tier (T0/T2/T3) derives from each adapter's capabilities, and the docs' tier statement matches the derived value for every shipped adapter |
| W-ABI-6 | `python/tests/contract/test_abi_contract.py` (`test_engine_honors_the_adapters_hook_env`) | a spec-only adapter's `hook_env` override reaches the hook child environment, proving all four ABI calls are load-bearing on the engine path |

The suite is **bridge-free and model-free**: it runs without the bridge and
needs no model, and it imports both shipped adapters only where the
frame-equivalence witness compares their outputs. The honest limit of section 1
is part of the deliverable, not a footnote.
