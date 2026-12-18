# PACT on Antigravity

The Antigravity integration ships as a native Antigravity plugin that works
across the Antigravity App, the `agy` CLI, Antigravity IDE, and IDE extensions.
It maps Antigravity's lifecycle hooks onto `pact.event.v1`, evaluates every
event against the **vendored, unmodified** PACT Python hooks, and renders the
resulting directives back into strict Antigravity protojson. All PACT policy
remains in the vendored core; the bridge contains no gate logic of its own.

## What the plugin bundles

`pact install antigravity` generates a self-contained native plugin directory
containing:

| File / directory | Purpose |
|---|---|
| `plugin.json` | Native Antigravity plugin manifest (`name: "pact"`, `logo: "assets/logo.svg"`). |
| `assets/logo.svg` | Self-contained SVG PACT icon tracked in `.pact-antigravity.json` (removed cleanly on uninstall while leaving any user-owned assets intact). |
| `hooks.json` | Lifecycle hooks placed directly at the **plugin root** (not `hooks/hooks.json`, as required for native Antigravity plugins). Registers `SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, and `Stop`, invoking `<python> -P <abs_shim_path> --event <HookEventName>` so `PreToolUse` can fail closed even when stdin is oversized or malformed. |
| `scripts/pact-hook.py` | Executable Python shim (`0755`) that pins the checkout's `python/src` when installed from source, forwards `--event <HookEventName>` as `event_hint`, and invokes `pact_harness.adapters.antigravity_bridge.run_cli_hook`. |
| `pact-config.json` | Bridge configuration: enforcement `mode`, `enforceGates`, per-gate `gates`, `defaultRole` (default `"unknown"`), pinned `pluginRoot`, optional `stateRoot` and explicit `warmSocket`, and interpreter path. |
| `mcp_config.json` | Optional stdio MCP server entry running `<python> -P -m pact_harness mcp serve --adapter antigravity` (using `-P` so an untrusted workspace directory cannot shadow `pact_harness`) for advisory, memory, and journal tools (omitted with `--no-mcp`). |
| `rules/AGENTS.md` | Plain Markdown operating guide (no YAML frontmatter, strictly <= 24,000 UTF-8 bytes) describing the tier, mode-accurate gate enforcement summary, active Antigravity tool mapping, `/pact-bootstrap`, and dynamically derived hook/coverage counts. |
| `agents/*.md` | All 13 compiled PACT personas with **omitted `commandExecutionPolicy`** (so Antigravity respects the user's configured host command-approval policy) and least-privilege role-scoped `tools:`: `pact-orchestrator` (`mainAgent: true`, `subagent: false`, including `invoke_subagent` and `define_subagent` without unmapped `manage_subagents`/`schedule`), read-only reviewers (`pact-auditor` and `pact-security-engineer` with `read_file`, `search_web`, `send_message`, `ask_question` only — no `write_file`, `edit_file`, `run_command`, or `manage_task`), and 10 active build/research/memory/test specialists (`mainAgent: false`, `subagent: true`). |
| `skills/` | All 21 vendored PACT skills plus 13 compiled `/pact-*` command skills (`skills/pact-*/SKILL.md`; Claude-only `telegram-setup` is excluded). Any skill whose body exceeds Antigravity's 24,000-byte inline `SKILL.md` cap (11 of 34 PACT skills: 7 commands + 4 vendored skills `pact-agent-teams`, `pact-handoff-harvest`, `pact-memory`, `pact-testing-strategies`) is automatically wrapped into a concise `<= 24,000`-byte `SKILL.md` pointing to `references/full.md` (preserving vendored sibling symlinks such as `skills/pact-memory/scripts/` and existing `references/` entries) so `agy plugin validate --strict` passes with **0 errors, 0 warnings, and 0 info notes**. Skipped (and previously installed owned skills cleaned up on reinstall) with `--no-skills`. |
| `.pact-antigravity.json` | Strict installer ownership manifest (`schemaVersion` + `scope` + owned agents/skills inventory) used to protect foreign directories and user-owned skills during reinstall and uninstall. |

## Install

Requires Python 3.12+ and a harness checkout (or `PACT_PLUGIN_ROOT` pointing at
a PACT tree).

### Global install (default)

```sh
pact install antigravity
```

Installs to `~/.gemini/config/plugins/pact/`. Override the Antigravity config
root with `--antigravity-home DIR` or the `ANTIGRAVITY_CONFIG_DIR` environment
variable.

### Workspace install

```sh
pact install antigravity --scope workspace --target .
```

Installs to `<target>/.agents/plugins/pact/`.

### Installer flags

| Flag | Default | Effect |
|---|---|---|
| `--scope global\|workspace` | `global` | Choose global (`~/.gemini/config/plugins/pact`) or workspace (`.agents/plugins/pact`) install. |
| `--target DIR` | `.` (workspace only) | Project root for `--scope workspace`. Rejected with exit code `2` (`EXIT_USAGE`) if combined with `--scope global`. |
| `--antigravity-home DIR` | `~/.gemini/config` | Override the global Antigravity config directory (also via `ANTIGRAVITY_CONFIG_DIR`). Rejected with exit code `2` if combined with `--scope workspace`. |
| `--mode off\|shadow\|enforce` | preserved / `shadow` | Set the global bridge enforcement mode. Under `--mode enforce`, Tier T2-incompatible gates (`dispatch_gate`, `merge_guard_pre`) are auto-pinned to `shadow` unless explicitly opted in via `--enforce-gate`. |
| `--enforce-gate GATE` | preserved / `git_commit_check` | Repeatable. Validated against known vendored gate IDs; clears any conflicting `gates[GATE]` `"off"`/`"shadow"` override so explicit CLI opt-ins always take effect. |
| `--role lead\|unknown` | preserved / `unknown` | Set `defaultRole` when hook stdin omits agent identity and no pinned role exists in `antigravity-roles.json`. |
| `--no-mcp` | off | Do not write `mcp_config.json` (and remove any stale one on reinstall). |
| `--no-skills` | off | Skip installing/wrapping the 21 vendored skills and generating the 13 `/pact-*` command skills (and clean up previously installed owned skills on reinstall while leaving user-owned skill directories intact). |
| `--reset` | off | Discard preserved `pact-config.json` settings and restore fresh defaults. |

Reinstalling over an existing global PACT plugin preserves `mode`,
`enforceGates`, `gates` (including explicit `--mode enforce --enforce-gate`
opt-ins persisted as `gates[gate] = "enforce"`), `defaultRole`, validated
non-symlink `stateRoot` and `warmSocket`, and pinned `python` from
`pact-config.json` unless overridden on the command line or cleared with
`--reset`. For `--scope workspace` reinstalls, the installer treats the
workspace tree as untrusted and resets **all** prior `pact-config.json` policy
fields (`mode`, `enforceGates`, `gates`, `defaultRole`, `stateRoot`,
`warmSocket`, and `python`) back to fresh safe defaults plus any explicit CLI
arguments (emitting a note whenever prior workspace settings were discarded).

Both install and uninstall enforce full ancestor-symlink containment from the
configured root (`antigravity_home` or `target`) down to the plugin directory,
reject regular-file or non-directory collisions on generated subdirectories
(`assets`, `scripts`, `rules`, `agents`, `skills`) during pre-flight before
mutating any root files, validate `.pact-antigravity.json` strictly
(`schemaVersion` and `scope`), write generated files atomically (`mkstemp` +
`fchmod` + `os.replace`, refusing symlinks), prune stale owned agents and
skills on upgrade reinstall, and skip user-owned skill directories rather than
overwriting them.

### Verify the installation

```sh
agy plugin validate --strict ~/.gemini/config/plugins/pact
agy --agent pact-orchestrator
pact doctor --adapter antigravity
```

`agy plugin validate --strict` exits `0` with **0 errors, 0 warnings, and 0
info notes** (`assets/logo.svg` is bundled and all 34 skills stay within
Antigravity's 24,000-byte inline `SKILL.md` body limit).

On `SessionStart`, the bridge writes an activation record to
`~/.pact/pact-harness/antigravity-activation.json` (or under `PACT_HOME`).
`pact doctor --adapter antigravity` opens `pact-harness/` with
`O_DIRECTORY | O_NOFOLLOW` and opens `antigravity-activation.json` relative to
that directory descriptor with `O_NOFOLLOW | O_NONBLOCK` (`S_ISREG`, 64 KiB
cap, strict schema field projection) alongside the derived tier, registry
counts, event coverage, and applicability table, distinguishing an empty
projected activation object (`recorded (no allowlisted fields)`) from an absent
record (`none recorded for this adapter`) and surfacing any activation read or
symlink errors directly in both `--json` and text output.

## Uninstall

```sh
pact uninstall antigravity
pact uninstall antigravity --scope workspace --target .
```

Uninstall checks ancestor-symlink containment before reading or deleting,
refuses any directory lacking a valid same-scope `.pact-antigravity.json`,
refuses conflicting `--target` with `--scope global` (exit code `2`), and
preserves user-owned skill directories inside `skills/` rather than blindly
deleting them. When preserved user-owned entries keep the plugin directory
non-empty, uninstall rewrites `.pact-antigravity.json` atomically as a valid
empty ownership manifest (`installed: false`) so a subsequent
`pact install antigravity` cleanly reinstalls without touching those preserved
skills.

## Capability tier and applicability

The Antigravity adapter declares **T2**. Tiers are derived directly from the
adapter's `CapabilitySet`, never configured:

- **Earned for T2:** `event.tool.pre`, `event.tool.post`, and
  `control.tool.veto`, along with `event.session.start`,
  `event.prompt.submit`, `event.tool.fail`, `event.agent.spawn.pre`,
  `event.turn.stop`, `control.tool.ask`, `control.turn.block`,
  `ui.context.inject`, `ui.notify`, `native.messaging`, `native.skills`,
  `native.commands`, and `native.subagents.named`.
- **Unclaimed Claude-only capabilities:** `native.transcript` (Antigravity's
  transcript path uses its own schema rather than Claude Code's JSONL format)
  and `native.instruction_file` (Antigravity loads `rules/AGENTS.md` /
  `GEMINI.md`, not `.claude/CLAUDE.md`).
- **Missing for T3:** `event.agent.start`, `event.agent.stop`,
  `native.task.board`, `event.compact.pre`, and `event.compact.post`.
  Antigravity's `hooks.json` also does not expose `event.session.end`,
  `event.agent.idle`, `event.task.completed`, or `ui.compact.instructions`.

Across the vendored PACT hook registry (**35 registrations, 13 manifest events,
29 hook modules**):

```text
hook registry: 35 registrations, 13 events, 29 modules
applicability: 8 disable, 21 run
event coverage: 25/35 registrations reachable, 10 declared unsupported (7 events, 2 tools)
```

- **Surfaced events (6 of 13 manifest events, 7 `pact.event.v1` kinds):**
  `SessionStart`, `UserPromptSubmit`, `PreToolUse` (`tool.pre` and
  `agent.spawn.pre`), `PostToolUse`, `PostToolUseFailure`, and `Stop` —
  covering **27/35 registrations**, of which **25/35 are reachable** and **2**
  (`handoff_ordering_gate` on `TaskUpdate` and `task_lifecycle_gate` on
  `TaskCreate|TaskUpdate`) are declared unsupported via `UNSUPPORTED_TOOLS`
  (`native.task.board`).
- **Unsupported manifest events (7 of 13 manifest events, 8 registrations):**
  `SessionEnd` (`session_end`), `SubagentStart` (`peer_inject`,
  `roster_writer`), `SubagentStop` (`validate_handoff`), `TeammateIdle`
  (`teammate_idle`), `TaskCompleted` (`agent_handoff_emitter`), `PreCompact`
  (`precompact_state_reminder`), and `PostCompact` (`postcompact_archive`).
  Together with the 2 unsupported tool-matcher registrations, **10/35**
  registrations carry verdict `DECLARE-UNSUPPORTED` (`25 + 10 = 35`).
- **Module applicability note:** `applicability_for` marks a module `disable`
  whenever any of its required manifest events is unsurfaced. Because
  `roster_writer` registers on both `SubagentStart` and `PostToolUse`, it is
  counted in the **8 `disable`** module rows (alongside the 7 single-event
  unsupported modules), even though its `PostToolUse` (`Agent`) registration
  still runs at runtime when `invoke_subagent` completes. Conversely,
  `handoff_ordering_gate` (`PreToolUse`, `TaskUpdate`) and
  `task_lifecycle_gate` (`PostToolUse`, `TaskCreate|TaskUpdate`) sit on
  surfaced events and show as `run` in module applicability, while `pact doctor`
  event coverage explicitly classifies both as `DECLARE-UNSUPPORTED` because
  no native Antigravity task-board tool maps to `TaskCreate` or `TaskUpdate`.

## Event mapping

In `hooks.json`, `SessionStart`, `PreInvocation`, and `Stop` use **flat**
handler arrays, while `PreToolUse` and `PostToolUse` use **grouped**
`{"matcher": "*", "hooks": [...]}` entries. Every hook output is emitted as
strict single-line protojson with exit code `0` and no unknown top-level keys:

| Antigravity hook | `pact.event.v1` kind(s) | Stdin normalization | Strict protojson stdout |
|---|---|---|---|
| `SessionStart` | `session.start` | `source` (`frame.source` or `"startup"`); writes `antigravity-activation.json`, resolves conversation role via `antigravity-roles.json` (pinning conversations started inside an active spawn window as non-lead), and mirrors the session team under `PACT_HOME/teams/{team}/config.json` for leads only. | `{"injectSteps": [...]}` when visible `inject`/`notify` directives exist, else `{}`. |
| `PreInvocation` (`invocationNum == 0` or omitted) | `prompt.submit` | `payload.prompt` from `lastUserInput` (when non-empty). Submitting `/pact-bootstrap` claims the `lead` role for that conversation in `antigravity-roles.json`; `/pact-pin-memory` and `/pact-prune-memory` are translated to `/PACT:pin-memory` and `/PACT:prune-memory` so unmodified `pin_marker_writer.py` recognizes them. | Drains validated queued `PreToolUse`/`PostToolUse` steps, then evaluates `prompt.submit`. Returns `{"injectSteps": [...]}` (with `"terminationBehavior": "terminate"` and an `errorMessage` step on enforced block/deny) or `{}`. |
| `PreInvocation` (`invocationNum > 0`) | *(none)* | Follow-up model call within the same turn; **never** re-runs `prompt.submit`. | Drains validated queued `PreToolUse`/`PostToolUse` `injectSteps` only, or `{}` if the queue is empty. |
| `PreToolUse` | `tool.pre` or `agent.spawn.pre` | Maps `toolCall.name`/`args` to canonical PACT vocabulary. `invoke_subagent` upgrades to `agent.spawn.pre` (one event per `Subagents` entry; opens a spawn window in `antigravity-roles.json`), while `define_subagent` passes through unmapped since it defines a subagent template rather than spawning one. On `CLAUDE.md`, `edit_file(Edits=[...])` simulates all hunks simultaneously against pre-call content, `multi_replace_file_content(ReplacementChunks=[...])` and ranged `replace_file_content` simulate cumulative/ranged edits, and `write_file(Append=True)` simulates appended full content so pin gates inspect exact post-edit content; non-`CLAUDE.md` multi-hunk edits emit a single normalized `tool.pre` event without reading disk. Reading `skills/pact-bootstrap/SKILL.md` or calling `lookup_skill` for `pact-bootstrap` claims `lead` symmetrically before consulting spawn windows. Enforced denials return before optional side-effect writes. | `{"decision": "allow"\|"deny"\|"ask", "reason": ...}` (exit code `0`). Enforced `deny` returns immediately; visible gate-less `Directive.ask` renders directly as `"ask"` (never downgraded to `"allow"`, preserving G-16 / W-APR-2 parity); shadowed `deny` logs redacted summaries to `antigravity-shadow.jsonl`. |
| `PostToolUse` | `tool.post` (no error) / `tool.fail` (non-empty `error`) | Sets `tool.error` when `error` is non-empty; omits `tool.result` because Antigravity does not provide tool output. Multi-subagent `invoke_subagent` calls emit one event per `Subagents` entry; successful lead spawns of PACT specialists mirror into `PACT_HOME/teams/{team}/` (`config.json` + `inboxes/<name>.json`, `flock`-synchronized) before vendored hooks run so unmodified `bootstrap_marker_writer.py` stamps `bootstrap-complete`. Non-PACT `general-purpose` subagents are not mirrored into the PACT roster. | Always `{}`. Any visible `inject`/`notify` directives are queued to `PACT_HOME/pact-harness/antigravity-pending-<session>.jsonl` and drained on the next `PreInvocation`. |
| `Stop` | `turn.stop` | Maps `continuationActive` to `payload.stop_hook_active`; preserves `terminationReason` and `fullyIdle` in `raw`. Queues visible `inject`/`notify` diagnostics to `antigravity-pending-<session>.jsonl`. | `{"decision": "continue", "reason": ...}` on enforced block when `continuationActive` is false, else `{}`. |

Directive rendering into `injectSteps` uses Antigravity's nested step schema:

- `inject` and `notify` → `{"systemMessage": {"systemMessage": "<text>"}}` (plain `systemMessage` without `metadata.user_markdown`, which triggers a protojson type-mismatch in Antigravity and drops the entire `injectSteps` array). `inject` (`additionalContext`) directives keep the full `CONTEXT_MAX_CHARS` (8,000-character) budget, while `notify` directives are bounded at `SYSTEM_MESSAGE_MAX_CHARS` (2,000 characters).
- Enforced `PreInvocation` deny/block → `{"errorMessage": {"userMessage": "<reason>"}}` paired with `"terminationBehavior": "terminate"`

## Tool mapping

The adapter maps both active Antigravity tool names and legacy/extended names
into PACT's canonical tool vocabulary. Native argument keys are preserved
alongside canonical keys without mutating caller frames, and unmapped native
tool names pass through unchanged.

### Active Antigravity tools

| Antigravity tool | Canonical PACT tool | Argument mapping |
|---|---|---|
| `run_command` | `Bash` | `CommandLine` → `command` (propagates `Cwd` when supplied) |
| `manage_task` (`Action == "send_input"`) | `Bash` | `Input` → `command` (all other `Action` values pass through unmapped as `manage_task`) |
| `read_file` | `Read` | `Path` → `file_path` |
| `write_file` | `Write` | `Path` → `file_path`, `Content` → `content`; `Append=True` on `CLAUDE.md` runs in-memory append simulation so pin gates inspect the resulting full file |
| `edit_file` | `Edit` | `Path` → `file_path`, `Target` → `old_string`, `Replacement` → `new_string`, `replace_all: true`; `Edits` runs simultaneous pre-call multi-hunk simulation on `CLAUDE.md` (and emits a single normalized `tool.pre` event on non-`CLAUDE.md` files without reading disk) |
| `search_web` | `WebSearch` | `query` → `query` |
| `invoke_subagent` | `Agent` | Upgrades `PreToolUse` to `agent.spawn.pre`; `TypeName` → `subagent_type`, `Role` → `name` & `description`, `Prompt` → `prompt` |
| `send_message` | `SendMessage` | `Recipient` → `recipient`, `Message` → `message` |
| `ask_question` | `AskUserQuestion` | `questions` → `questions` |

`define_subagent` remains granted on `pact-orchestrator` to declare dynamic
subagent templates (such as the Cold Reviewer Lane), but passes through
unmapped rather than mapping to `Agent` because defining a template does not
spawn a subagent.

### Legacy and extended Antigravity tools

| Antigravity tool | Canonical PACT tool | Argument mapping |
|---|---|---|
| `send_command_input` | `Bash` | `Input` → `command` |
| `view_file` | `Read` | `AbsolutePath` → `file_path` |
| `write_to_file` | `Write` | `TargetFile` → `file_path`, `CodeContent` → `content` |
| `replace_file_content` | `Edit` | `TargetFile` → `file_path`, `TargetContent` → `old_string`, `ReplacementContent` → `new_string`, `AllowMultiple` → `replace_all`; ranged edits carrying `StartLine`/`EndLine` on `CLAUDE.md` run in-memory range simulation so pin gates inspect the exact target slice |
| `multi_replace_file_content` | `Edit` | `TargetFile` → `file_path`; `ReplacementChunks[*]` uses cumulative/ranged simulation on `CLAUDE.md` (`TargetContent` → `old_string`, `ReplacementContent` → `new_string`, `AllowMultiple` → `replace_all`) and emits a single normalized `tool.pre` event on non-`CLAUDE.md` files without reading disk |
| `find_by_name` | `Glob` | `Pattern` → `pattern`, `SearchDirectory` → `path` |
| `list_dir` | `Glob` | `DirectoryPath` → `path` |
| `grep_search` | `Grep` | `Query` → `pattern`, `SearchPath` → `path` |
| `google_search` | `WebSearch` | `queries` → space-joined `query` |
| `read_url_content` | `WebFetch` | `Url` → `url` |
| `lookup_skill` | `Skill` | `skill_name` → `skill` |
| `lookup_skills` | `Skill` | first `skill_names` entry → `skill` |

## Enforcement mode and honest defaults

A fresh install writes `pact-config.json` with:

```json
{
  "schemaVersion": 1,
  "mode": "shadow",
  "enforceGates": ["git_commit_check"],
  "gates": {},
  "defaultRole": "unknown"
}
```

Mode resolution follows the same precedence as the DSH bridge:

1. An explicit per-gate entry in `gates[rule]` (`off`, `shadow`, or `enforce`) wins.
2. Otherwise, under global `mode: "shadow"`, any gate listed in `enforceGates` is
   enforced while all other gates log their redacted shadowed verdict to
   `PACT_HOME/pact-harness/antigravity-shadow.jsonl` and allow execution.
3. Under global `mode: "enforce"`, every gate acts unless overridden in `gates`.
   When installing with `--mode enforce`, the installer automatically pins the
   two Tier T2-incompatible gates (`dispatch_gate` and `merge_guard_pre`) to
   `"shadow"` in `gates` (emitting an explicit warning) unless you opt into
   them via `--enforce-gate` (in which case `gates[gate] = "enforce"` is
   persisted so a subsequent plain global reinstall preserves the opt-in).
4. Under global `mode: "off"`, directives from disabled gates are dropped.
   Passing `--mode off` on reinstall also clears prior per-gate `gates`
   overrides (emitting a note) so stale pins from an earlier `--mode enforce`
   cannot keep hooks active or enforced. Explicitly switching to `--mode shadow`
   clears redundant `"shadow"` pins and stale installer-pinned
   `dispatch_gate`/`merge_guard_pre` entries; when `--enforce-gate` is not
   explicitly passed, it also strips Tier T2-incompatible gates from
   `enforceGates` and restores the default `git_commit_check` when returning
   from `--mode off` or when `enforceGates` would otherwise be empty.
5. **Approval parity (`Directive.ask`, G-16 / W-APR-2):** Because
   `pact.directive.v1` `ask` directives carry only `reason` (never a gate ID),
   visible `ask` directives are rendered directly as `{"decision": "ask", ...}`
   without filtering through `should_enforce`, so user approval prompts are
   never silently downgraded to `allow`.

### Role identity: `defaultRole: "unknown"`, Claim-on-Bootstrap, and spawn-window pinning

Antigravity hook stdin omits the active agent name and parent conversation ID.
Defaulting missing identity to `"lead"` would promote spawned subagents to
orchestrator privileges, clobber `.claude/CLAUDE.md`, and spawn rogue
`teams/session-*` directories. The bridge therefore uses a fail-safe default of
`defaultRole: "unknown"` paired with `PACT_HOME/pact-harness/antigravity-roles.json`
(mode `0600`, `flock`-locked, symlinks refused):

- **Claim-on-Bootstrap:** Submitting `/pact-bootstrap` on `PreInvocation`,
  reading the installed `skills/pact-bootstrap/SKILL.md` skill via `read_file`
  (not arbitrary reads of vendored `commands/bootstrap.md`), or loading
  `pact-bootstrap` via `lookup_skill` / `lookup_skills`, promotes that
  conversation ID to `lead` in `antigravity-roles.json` before consulting
  spawn windows (symmetrically on `PreInvocation` and `PreToolUse`, while
  preserving any already-persisted immutable `teammate` pin), activating lead
  hooks (`session_init`, team mirroring, `bootstrap_gate`, etc.) for that
  conversation only.
- **Spawn-window teammate pinning and immutability:** When a lead invokes
  `invoke_subagent` on `PreToolUse`, the bridge records an active spawn window
  in `antigravity-roles.json`. New conversations starting during that window
  are pinned as `teammate` rather than `lead`, preventing subagent
  `SessionStart` from clobbering `.claude/CLAUDE.md` or misclassifying
  teammates. Teammate role takes precedence over `LEAD_AGENT_TYPES`: an
  explicit `role: "teammate"`, a `parentConversationId`, or a pinned/spawned
  teammate record is never promoted to `lead` (and lead-typed `agentType`
  values are stripped from teammate records).
- **Explicit override:** Pass `--role lead` if you intentionally run single-agent
  sessions without `/pact-bootstrap` and accept the subagent trade-off.

### Why `dispatch_gate` and `merge_guard_pre` stay shadowed on Tier T2

- **`dispatch_gate`:** Rule ⑧ checks `PACT_HOME/tasks/{team}/*.json` for a task
  assigned to the spawned agent. Because Antigravity has no native task board,
  hard-enforcing `dispatch_gate` would permanently deadlock `/pact-bootstrap`
  (`pact-secretary`) and every subsequent specialist dispatch.
- **`merge_guard_pre`:** On DeepSeek Harness, `merge_guard_pre` is enforced on a
  fresh install because DSH delivers `ask_user_question` answers on
  `PostToolUse`, letting `merge_guard_post` mint a merge authorization token.
  Antigravity's `PostToolUse` payload **does not pass tool output on stdin**, so
  `merge_guard_post` cannot read `ask_question` responses to mint that token.

Both gates are therefore excluded from default enforcement and auto-pinned to
`"shadow"` under `pact install antigravity --mode enforce`. If you want hard
blocks anyway and accept those residuals, opt in explicitly:

```sh
pact install antigravity --enforce-gate git_commit_check --enforce-gate merge_guard_pre
```

### Explicit warm worker and fail-closed `PreToolUse`

`WarmTransport` is used **only when `warmSocket` is explicitly configured** in
`pact-config.json` (the bridge never auto-probes an unconfigured ambient
`worker.sock`). Before connecting, the bridge validates that the socket path is
not a symlink, is a real UNIX socket (`S_ISSOCK`), and is owned by the current
UID, and passes a hook-aligned `timeout_s` (`50s` for `PreToolUse`, `20s` for
all other hooks — leaving `5s` headroom below the `60s`/`30s` `hooks.json`
budgets after `WarmTransport`'s `5s` `RESPONSE_GRACE_S`) so slow or concurrent
tool calls do not trip a short client timeout or outlive the host hook budget.
When no `warmSocket` is configured or the configured socket refuses connections
(`ECONNREFUSED` on Linux/macOS or `ENOENT`), the bridge falls back cleanly to
cold `engine.evaluate()`.

If hook evaluation fails during `PreToolUse` — including oversized (> 8 MiB),
malformed JSON, or missing/mismatched `hookEventName` stdin detected via
`hooks.json`'s `--event PreToolUse` hint — while **any** gate is enforced, the
bridge fails closed by exiting `0` and emitting:

```json
{"decision": "deny", "reason": "PACT harness unavailable: ..."}
```

When no gate is enforced (`mode: "off"` or `shadow` with empty `enforceGates`),
an unavailable harness logs the error and emits `{"decision": "allow"}`.

## Declared residuals and honest limits

- **Seven unsupported manifest events (8 registrations) + 2 unsupported tool
  matchers (10/35 registrations total).** Antigravity `hooks.json` has no
  `SessionEnd`, `SubagentStart`, `SubagentStop`, `TeammateIdle`, `TaskCompleted`,
  `PreCompact`, or `PostCompact` hook events, and no native task-board tools
  (`TaskCreate`/`TaskUpdate`). All 7 Antigravity-absent capabilities are
  declared in [unsupported.md](unsupported.md).
- **`PostToolUse` omits tool output.** Antigravity does not supply the tool's
  output on `PostToolUse` stdin. The adapter withholds `tool_response` rather
  than guessing or fabricating it, which prevents `merge_guard_post` from
  reading `ask_question` answers or retiring tokens from `Bash` output.
- **Deferred `PostToolUse` and `Stop` context injection.** Because Antigravity
  `PostToolUse` only accepts `{}` or `{"overwriteResult": ...}`, visible
  `inject`/`notify` directives from `PostToolUse` (and diagnostics from `Stop`)
  are written to `PACT_HOME/pact-harness/antigravity-pending-<session>.jsonl`
  (mode `0600`, synchronized via a single shared `.antigravity-pending.lock`
  file with zero lock-file creation on quiet sessions, symlinks/FIFOs refused)
  and drained atomically on the next `PreInvocation` after strict schema/size
  validation (`CONTEXT_MAX_CHARS` 8,000-character bound).
- **24,000-byte inline `SKILL.md` body limit.** Antigravity loads only the first
  24,000 UTF-8 bytes of each `SKILL.md` body. The installer automatically wraps
  oversized command and vendored skills into `<= 24,000`-byte `SKILL.md` entry
  files referencing `references/full.md` so `agy plugin validate --strict`
  passes cleanly with zero silent truncation.
- **No active agent name or parent conversation id on hook stdin.** Standard
  Antigravity hook payloads omit which agent persona is running and whether a
  conversation is a child subagent. The bridge mitigates this via
  `defaultRole: "unknown"`, Claim-on-Bootstrap, and spawn-window pinning in
  `antigravity-roles.json`, while honoring explicit `parentConversationId`,
  `agentType`, or `role` fields whenever present.
- **Fail-open host behavior on non-zero exit.** Antigravity user and workspace
  `hooks.json` hooks fail open on non-zero exit codes, timeouts, or unknown
  protojson keys. The bridge therefore always exits `0` for handled hooks and
  emits strictly schema-valid protojson — including explicit `deny` decisions
  when failing closed.
- **Session ID normalization.** Remote Antigravity `conversationId` values may
  carry path prefixes (for example `v1/default/.../<uuid>`); the adapter takes
  the final non-empty `/` segment before `sanitize_id` so PACT session and team
  identifiers stay unique within the 64-character contract limit.

### PACT v4.9.5 peer coordination and boundary drain

- **Team config path substitution (`{team_config_path}`):** Compiled command and
  persona prose preserves the literal `{team_config_path}` placeholder. On
  Antigravity, substitute it manually from the bridge's active state root
  (`stateRoot` in `pact-config.json` when configured, else `PACT_HOME`, else
  `~/.pact` — never `~/.claude`): `<state-root>/teams/<team_name>/config.json`
  when a mirrored team config exists (`members[]` is a snapshot, not proof of a
  live subagent; omit `Team config: ...` when none exists). Because compiled
  platform notes are prepended only to `pact-orchestrator`, include the resolved
  `Team config: <path>`, a `Your peers: ...` line from your live roster, and the
  boundary-drain instruction below in every specialist dispatch prompt.
- **Mirrored inbox existence witnesses (`boundary-drain`):** The bridge writes
  `PACT_HOME/teams/<team>/inboxes/<name>.json` as a static empty stub
  (`{"name": ..., "team": ..., "messages": []}`) — an existence witness only,
  never populated from Antigravity's native `send_message` (which Antigravity
  delivers directly at turn start). Teammates should not report
  `boundary-drain: inbox empty`; instead report
  `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native Antigravity messages`
  at protocol boundaries and proceed fail-safe without marking directives
  reconciled from the stub.
- **Peer-wait alarms and peer roster (`missed_wake_scan`, `peer_inject`):**
  `missed_wake_scan` runs unmodified on `SessionStart` and `UserPromptSubmit`
  (`PreInvocation` when `invocationNum == 0`), but because Antigravity has no
  native task board (`TaskCreate`/`TaskUpdate`), `intentional_wait` task files
  under `<state-root>/tasks/<team>/` are not written natively; coordinate
  blocked `question:` waits directly via `send_message`. `SubagentStart`
  (`peer_inject`) and `PostCompact` are declared unsupported, so the lead's
  dispatch `Your peers:` line is the primary peer roster channel and no
  compaction-time alarm or roster refresh fires.

For cross-platform surface gaps and the formal harness ABI contract, see
[unsupported.md](unsupported.md) and [abi.md](../architecture/abi.md).
