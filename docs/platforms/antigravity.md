# PACT on Antigravity

The Antigravity integration ships as a self-contained native Antigravity plugin
verified against **`agy 1.6.1`** that works across the Antigravity App, the
`agy` CLI, Antigravity IDE, and IDE extensions. It maps Antigravity's lifecycle
hooks onto `pact.event.v1`, evaluates every event against the **vendored,
unmodified** PACT `v4.9.12` (`1e25abdf`) Python hooks (via a lazy detached warm worker or cold
engine), pairs hooks with a generalized executable **MCP PACT Board**
(`PACT_HOME/antigravity/board/`), and renders directives back into strict
Antigravity protojson. All PACT policy remains in the vendored core; the bridge
contains no gate logic of its own.

## What the plugin bundles

`pact install antigravity` generates a self-contained, zero-symlink native
plugin directory containing:

| File / directory | Purpose |
|---|---|
| `plugin.json` | Schema-clean native Antigravity plugin manifest (`name: "pact"`, `displayName`, `version`, `description`, `author`, `homepage`, `repository`, `logo: "assets/logo.svg"`, `suggestedPrompts`) — passes `agy plugin validate --strict` with 0 errors and 0 warnings. |
| `assets/logo.svg` | Self-contained 128×128 SVG PACT icon (~10% margin) tracked in `.pact-antigravity.json` and removed cleanly on uninstall. |
| `hooks.json` | Lifecycle hooks placed directly at the **plugin root** (not `hooks/hooks.json`, which is never copied into `hooks/`, as required for native Antigravity plugins). Registers all **6** Antigravity host hooks (`SessionStart`, `PreInvocation`, `PostInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) invoking `<python> -P ./scripts/pact-hook.py --event <HookEventName>` (relative shim path because Antigravity runs plugin hooks with `cwd = <plugin_root>`). |
| `scripts/pact-hook.py` | Executable Python shim (`0755`) with a **pure-stdlib fail-closed safety net** (`F-02`): zero `pact_harness` imports execute before the stdlib guard is active, so any import, config, or startup crash during `PreToolUse` reads `pact-config.json` with stdlib `json` (treating unreadable config as enforced and honoring `mode == "off"`) and emits `{"decision": "deny", "reason": "PACT harness unavailable: ..."}` at exit `0`. |
| `pact-config.json` | Bridge configuration: enforcement `mode`, `enforceGates`, per-gate `gates`, `defaultRole` (default `"unknown"`), `warmWorker` (default `true`), optional `pluginRoot` (omitted on portable workspace installs), optional `stateRoot` and explicit `warmSocket`, and interpreter path. |
| `mcp_config.json` | Optional stdio MCP server entry (`pact`, invoked by Antigravity via `call_mcp_tool` on `pact_pact`) running `<python> -P -m pact_harness mcp serve --adapter antigravity` with `ANTIGRAVITY_PLUGIN_ROOT: "${PLUGIN_ROOT}"` and pinned `PACT_HOME` / `CLAUDE_CONFIG_DIR` env when `--state-root` is explicitly supplied (omitted on unpinned global/workspace installs so runtime `PACT_HOME` resolution applies, `F-31`) exposing all **19** tools (8 core advisory/journal/memory + 11 executable PACT Board tools; omitted with `--no-mcp`). |
| `rules/AGENTS.md` | Plain Markdown operating guide (no YAML frontmatter, strictly `<= 24,000` UTF-8 bytes) with dynamically computed agent/skill/command/hook counts, `agy 1.6.1` tool vocabulary map, MCP PACT Board usage, `CLAUDE_CONFIG_DIR` helper CLI guidance, and honest Tier T2 limits. |
| `protocols/` | Real copied vendored PACT protocol markdown files (plus `reference/` when present) so agent and skill cross-references resolve inside the plugin directory without machine-local checkout paths (`F-07`). |
| `hooks/` | Real copied vendored Python support modules (`hooks/**/*.py`, excluding `hooks/hooks.json`, Markdown docs, and `__pycache__`, zero symlinks; bundled when skills are enabled) so both copied skill scripts (`skills/pact-memory/scripts/cli.py`) and compiled commands/agents (`hooks/shared/session_journal.py`, `backlog.py`, `wrap_up_record.py`) resolve standalone inside the installed plugin on both global and workspace installs. |
| `agents/*.md` | All 13 compiled PACT personas with **omitted `commandExecutionPolicy`** (respecting host confirmation policy) and least-privilege role-scoped `tools:` + `inheritMcp`: `pact-orchestrator` (`mainAgent: true`, `subagent: false`, `inheritMcp: true`), strictly read-only reviewers (`pact-auditor` and `pact-security-engineer` with `read_file`, `search_web`, `send_message`, `ask_question` only and **`inheritMcp: false`** to block mutating MCP tools, `F-19`), and 10 build/research/memory/test specialists (`mainAgent: false`, `subagent: true`, `inheritMcp: true`). |
| `skills/` | All **34 skills** (21 copied vendored PACT skills + 13 compiled `/pact-*` command skills; Claude-only `telegram-setup` excluded) installed as **real files with zero symlinks** (`F-01`, because `agy 1.6.1` skips symlinked skills outside the plugin root). Any skill exceeding Antigravity's 24,000-byte inline `SKILL.md` cap is automatically wrapped into a concise `<= 24,000`-byte `SKILL.md` pointing to relative `references/full.md` (or `references/full-skill.md` when a vendored skill already ships `references/full.md`; sibling assets copied cleanly). |
| `.pact-antigravity.json` | Strict installer ownership manifest (`schemaVersion`, `scope`, `copiedVendoredSkills`, `ownedSkillFiles`, `bundledProtocols`, `bundledReferences`, `bundledHooks`, owned agents/assets) used for safe upgrade from legacy symlink installs and selective uninstall that preserves user-owned skills. |

## Install

Requires Python 3.12+ and a harness checkout (or `PACT_PLUGIN_ROOT` pointing at
a PACT tree).

### Global install (default)

```sh
pact install antigravity
```

Installs to `~/.gemini/config/plugins/pact/`.

> **CLI shorthand (`agy`):** `antigravity` is the canonical adapter ID; the CLI and adapter registry also accept `agy` as a shorthand alias (for example `pact install agy`, `pact doctor --adapter agy`, or `PACT_ADAPTER=agy`).

> **Installer override note (`ANTIGRAVITY_CONFIG_DIR`):** `--antigravity-home DIR`
> and the `ANTIGRAVITY_CONFIG_DIR` environment variable are **PACT installer
> destination overrides only** — `agy` itself does not natively read
> `ANTIGRAVITY_CONFIG_DIR` and loads global plugins from
> `~/.gemini/config/plugins/` unless explicitly registered in
> `~/.gemini/config/plugins.json`.

### Workspace install

```sh
pact install antigravity --scope workspace --target .
```

Installs a portable workspace plugin to `<target>/.agents/plugins/pact/` using
`"python3"` by default (unless `--python` is passed), relative
`./scripts/pact-hook.py`, relative `references/full.md` (or
`references/full-skill.md` when a vendored skill already ships
`references/full.md`), and bundled `protocols/` with zero host-user absolute
paths.

> **Workspace script paths (`PACT_PLUGIN_ROOT`):** Bundled `skills/*/scripts/*`
> and `hooks/**/*.py` helper commands resolve directly inside
> `.agents/plugins/pact/` without setting `PACT_PLUGIN_ROOT`. To avoid baking
> host-specific absolute paths into a git-tracked workspace tree, workspace
> installs rewrite truly unbundled vendored helper paths under `scripts/` (for
> example `/pact-prune-memory`, `/pact-pause`, `/pact-refresh`, `/pact-peer-review`,
> and `/pact-wrap-up` helper commands) to `${PACT_PLUGIN_ROOT}/...` and include a
> `Portable workspace note` in each affected command skill (wrapped or unwrapped).
> Before running those commands directly,
> set `PACT_PLUGIN_ROOT` from the `SessionStart` `PACT plugin: ... (root: <path>)` line or via
> `PACT_PLUGIN_ROOT="$(python3 -c 'from pact_harness.paths import resolve_plugin_root; p = resolve_plugin_root(); assert p; print(p)')" && export PACT_PLUGIN_ROOT`.

### Installer flags

| Flag | Default | Effect |
|---|---|---|
| `--scope global\|workspace` | `global` | Choose global (`~/.gemini/config/plugins/pact`) or workspace (`.agents/plugins/pact`) install. |
| `--target DIR` | `.` (workspace only) | Project root for `--scope workspace`. Rejected with exit code `2` (`EXIT_USAGE`) if combined with `--scope global`. |
| `--antigravity-home DIR` | `~/.gemini/config` | PACT installer destination override for global installs (also via `ANTIGRAVITY_CONFIG_DIR`; not natively read by `agy`). Rejected with exit code `2` if combined with `--scope workspace`. |
| `--mode off\|shadow\|enforce` | preserved / `shadow` | Set the global bridge enforcement mode. Under `--mode enforce`, the three Tier T2-incompatible gates (`acceptance_stall_launcher`, `dispatch_gate`, `merge_guard_pre`) are auto-pinned to `shadow` unless explicitly opted in via `--enforce-gate`. |
| `--enforce-gate GATE` | preserved / `git_commit_check` | Repeatable. Validated against known vendored gate IDs; clears any conflicting `gates[GATE]` `"off"`/`"shadow"` override so explicit CLI opt-ins always take effect. |
| `--role lead\|unknown` | preserved / `unknown` | Set `defaultRole` when hook stdin omits agent identity and no pinned role exists in `antigravity-roles.json`. |
| `--state-root DIR` | unset (follows runtime `PACT_HOME`) | Pin an explicit absolute, non-symlink PACT state root into `pact-config.json` (`stateRoot`) and `mcp_config.json` (`--state-root`, `PACT_HOME`, `CLAUDE_CONFIG_DIR`). Omit to let hooks and MCP follow runtime `PACT_HOME` dynamically. |
| `--python PATH` | preserved / current Python (global), `python3` (workspace) | Pin the Python 3.12+ interpreter used in `hooks.json`, `pact-config.json`, and `mcp_config.json`. |
| `--plugin-root DIR` | vendored PACT checkout | Override the upstream PACT plugin tree to install/compile from. |
| `--venv` | off | Also create/update the PACT memory CLI virtual environment under the resolved state root (`<state-root>/venv`). |
| `--no-mcp` | off | Do not write `mcp_config.json` (and remove any stale one on reinstall). |
| `--no-skills` | off | Skip installing/wrapping the 34 skills (and clean up previously installed owned skills on reinstall while leaving user-owned skill directories intact). |
| `--reset` | off | Discard preserved `pact-config.json` settings and restore fresh defaults. |

Reinstalling over an existing global PACT plugin preserves `mode`,
`enforceGates`, `gates` (including explicit `--mode enforce --enforce-gate`
opt-ins persisted as `gates[gate] = "enforce"`), `defaultRole`, validated
non-symlink `stateRoot` and `warmSocket`, and pinned `python` unless overridden
or cleared with `--reset`. Workspace reinstalls treat the workspace tree as
untrusted and always reset prior `pact-config.json` policy fields back to safe
defaults plus explicit CLI arguments.

Both install and uninstall enforce full ancestor-symlink containment from the
configured root down to the plugin directory, reject regular-file collisions on
generated subdirectories before mutating root files, roll back newly created
children cleanly while preserving a pre-existing empty destination directory on
mid-install error (`F-24`), prune legacy symlinks cleanly on upgrade, and
preserve user-owned skills.

### Verify the installation

```sh
agy plugin validate --strict ~/.gemini/config/plugins/pact
agy plugin list
agy --agent pact-orchestrator
pact doctor --adapter antigravity
```

- `agy plugin validate --strict` exits `0` with **0 errors and 0 warnings**.
- `agy plugin list` surfaces **`34 skills`**, **`13 agents`** (1 orchestrator +
  12 specialists), and **0 external symlinks** under `skills/`.
- `pact doctor --adapter antigravity` inspects the **global** plugin install
  (`~/.gemini/config/plugins/pact`, or `$ANTIGRAVITY_CONFIG_DIR/plugins/pact`;
  verify workspace installs with `agy plugin validate --strict .agents/plugins/pact`)
  and checks:
  - derived Tier T2, vendored registry counts, applicability, and event coverage;
  - all 4 conformance matrices (`antigravity-gate-matrix.json`,
    `antigravity-tool-catalog.json`, `antigravity-claim-matrix.json`,
    `antigravity-witness-bindings.json`) plus `antigravity-parity-matrix.json`;
  - installed global plugin health (`plugin.json`, 6-event `hooks.json`,
    `pact-config.json` vs activation drift, honoring `pact-config.json`
    `stateRoot` unless `--state-root` is passed, `mcp_config.json` live bounded
    subprocess `initialize` + `tools/list` 19-tool MCP probe, and zero symlinks
    across all eight bundled subdirectories (`skills/`, `hooks/`, `protocols/`,
    `reference/`, `agents/`, `rules/`, `scripts/`, `assets/`);
    - **Config, hook, and MCP interpreter trust rule:** `pact doctor` first
      settles `effective_state_root` from `pact-config.json` (`stateRoot`)
      unless `--state-root` is passed, and then enforces the same Python
      interpreter trust policy across **all three** surfaces: (1)
      `pact-config.json["python"]` (raw pre-strip whitespace, blank,
      control-character, dot-segment, and strict-tilde checks plus the shared
      trust validator), (2) `hooks.json` (explicit Python interpreter commands
      and direct-shim `./scripts/pact-hook.py` `#!/usr/bin/env python3`
      resolution plus POSIX execute-permission verification, including
      `--no-mcp` installs), and (3) `mcp_config.json` (before executing the live
      bounded MCP probe). To avoid executing untrusted binaries or PEP 405
      virtual environments referenced by tampered configs, `pact doctor` trusts
      only either the exact Python interpreter currently running `pact doctor`
      (`sys.executable`) or a root-owned, non-writable system Python outside
      temp/plugin/state directories (with every ancestor directory up to `/`
      root-owned and non-writable, no `pyvenv.cfg`, POSIX execute-bit
      enforcement via `os.X_OK` and non-Windows mode bits `st_mode & 0o111`, and
      rejection of CWD-relative `PATH` matches). When an untrusted or missing
      interpreter (such as a different venv configured via `--python`) is
      rejected, `pact doctor` reports the exact interpreter validation error and
      fails closed; on user-owned Python installs (Apple Silicon
      `/opt/homebrew`, `pyenv`, `uv python`, `conda`, or a custom venv
      configured via `--python`), run `pact doctor` with that same Python
      interpreter or configure a root-owned system Python (`pact install
      antigravity --venv` provisions `<state-root>/venv` solely for the vendored
      `pact-memory` CLI, not for `pact_harness`, `hooks.json`, or
      `mcp_config.json`).
  - warm worker tree-identity staleness (`worker_identity`);
  - `antigravity-activation.json` opened via `O_DIRECTORY | O_NOFOLLOW` and
    `O_NOFOLLOW | O_NONBLOCK` (`S_ISREG`, 64 KiB cap, allowlisted field
    projection), reporting oversized, unreadable (`EACCES`/`ENXIO`), corrupt
    UTF-8/JSON, and non-object activation files as doctor **errors** (exit `1`,
    `F-11`) while treating an absent file cleanly.

## Uninstall

```sh
pact uninstall antigravity
pact uninstall antigravity --scope workspace --target .
```

Uninstall checks ancestor-symlink containment before reading or deleting,
refuses any directory lacking a valid same-scope `.pact-antigravity.json`,
removes tracked copied skills, bundled protocols, and bundled `hooks/` `.py`
support modules (including their runtime `__pycache__` bytecode) cleanly,
preserves user-owned skill directories and non-installer files, and retains
durable `PACT_HOME` state.

## Capability tier and applicability

The Antigravity adapter declares **T2**. Tiers are derived directly from
`AntigravityAdapter.capabilities`, never configured:

- **Claimed (`16`, rung `CP3`, class `A`):** `event.session.start`,
  `event.prompt.submit`, `event.tool.pre`, `event.tool.post`,
  `event.tool.fail`, `event.agent.spawn.pre`, `event.turn.stop`,
  `control.tool.veto`, `control.tool.ask`, `control.turn.block`,
  `ui.context.inject`, `ui.notify`, `native.messaging`, `native.skills`,
  `native.commands`, and `native.subagents.named`.
- **Declared-unsupported (`14`, rung `CP1`, class `A`; `0` unproven):**
  enumerated verbatim in [Unsupported capability declarations](#unsupported-capability-declarations)
  below.

Across the vendored PACT `v4.9.12` (`1e25abdf`) hook registry (**35 registrations, 13 manifest
events, 29 registered hook modules**):

```text
hook registry: 35 registrations, 13 events, 29 modules
applicability: 8 disable, 21 run
event coverage: 25/35 registrations reachable, 10 declared unsupported (7 events, 2 tools)
```

- **Surfaced events (6 of 13 manifest events, 7 `pact.event.v1` kinds):**
  `SessionStart`, `UserPromptSubmit`, `PreToolUse` (`tool.pre` and
  `agent.spawn.pre`), `PostToolUse`, `PostToolUseFailure`, and `Stop` —
  covering **27/35** registrations, of which **25/35** are reachable and **2**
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
- **Module applicability note:** `roster_writer` registers on both
  `SubagentStart` and `PostToolUse`, so it is counted in the **8 `disable`**
  module rows while its `PostToolUse` (`Agent`) registration still executes at
  runtime. Conversely, `handoff_ordering_gate` and `task_lifecycle_gate` sit on
  surfaced events and show as `run` in module applicability while event coverage
  classifies both as `DECLARE-UNSUPPORTED` via `UNSUPPORTED_TOOLS`, and the
  generalized MCP PACT Board replaces their enforcement directly.

## Conformance gate matrix

The authoritative gate baseline lives in
[`docs/conformance/antigravity-gate-matrix.json`](../conformance/antigravity-gate-matrix.json)
(paired with [`antigravity-tool-catalog.json`](../conformance/antigravity-tool-catalog.json),
[`antigravity-claim-matrix.json`](../conformance/antigravity-claim-matrix.json),
[`antigravity-witness-bindings.json`](../conformance/antigravity-witness-bindings.json),
and [`antigravity-parity-matrix.json`](../conformance/antigravity-parity-matrix.json)).
The table below is generated directly from the JSON matrix and verified for
verbatim equality by `python/tests/test_antigravity_conformance.py`:

<!-- gate-matrix:begin -->
| gate | kind | event | matcher | control | mode | parity | witness / blockedBy |
|---|---|---|---|---|---|---|---|
| `git_commit_check` | hook | PreToolUse | `Bash` | deny | enforce | proven | python/tests/test_antigravity_conformance.py (direct Claude/Antigravity real vendored staged-secret verdict parity plus native PreToolUse deny); python/tests/test_install_antigravity.py (pure-stdlib fail-closed scripts/pact-hook.py shim denies PreToolUse on startup/import/config failure); python/tests/test_antigravity_adapter.py (fail-closed PreToolUse deny on argparse, stdin, and evaluation failures) |
| `merge_guard_pre` | hook | PreToolUse | `Bash` | deny | shadow | blocked | python/tests/test_antigravity_adapter.py (Probe C run_command PostToolUse.result stdout extraction for Layer-1 Bash retirement and generic deny/shadow rendering); blocked: P2/Probe E3: interactive TTY ask_question reply output format is unverified, so merge_guard_post cannot reliably mint approval tokens; missing is_interrupt provenance on non-zero run_command exits (_post_tool_outcome omits is_interrupt, so legacy_stdin fails closed with is_interrupt=True and merge_guard_post._retire_after_failed_call returns without retiring the token); auto-pinned to shadow under --mode enforce unless explicitly opted in |
| `bootstrap_gate` | hook | PreToolUse | — | deny | shadow | absent | python/tests/test_antigravity_adapter.py (Claim-on-Bootstrap /pact-bootstrap and /pact:pact-bootstrap lead promotion plus generic deny/shadow rendering); blocked: P3: no direct Claude/Antigravity bootstrap verdict parity witness; false-positive risk on non-PACT conversations; promote last |
| `wait_filler_gate` | hook | PreToolUse | `Bash` | deny | shadow | absent | python/tests/test_antigravity_adapter.py (generic Bash PreToolUse deny/shadow rendering only); blocked: P3: no direct Claude/Antigravity filler verdict parity witness; intentional-wait task state lives in the MCP PACT board rather than a native task board |
| `dispatch_gate` | hook | PreToolUse | `Agent` | deny | shadow | blocked | python/tests/test_antigravity_adapter.py (invoke_subagent and swarm(add) agent.spawn.pre normalization and deterministic rootConversationId teammate identity); blocked: no native Antigravity task board (TaskCreate/TaskUpdate); MCP PACT board owns durable team/task projection; P3: no direct Claude/Antigravity dispatch verdict parity witness; auto-pinned to shadow under --mode enforce unless explicitly opted in |
| `worktree_guard` | hook | PreToolUse | `Edit\|Write` | deny | shadow | blocked | python/tests/test_antigravity_adapter.py (edit_file/write_file path normalization and bridge ancestor-symlink containment, not upstream sibling-prefix parity); blocked: upstream sibling-prefix and resolution-failure holes are disarmed claims; P3 direct verdict parity witness absent and upstream worktree_guard sibling-prefix boundary edge cases remain unverified; Bash/out-of-tree mutation is outside this gate |
| `pin_staleness_gate` | hook | PreToolUse | `Edit\|Write` | deny | shadow | blocked | docs/conformance/antigravity-parity-matrix.json (explicit inert-upstream disposition); blocked: upstream writer ordering makes the gate inert; no positive stale-pin denial may be claimed until an upstream fix and witness |
| `pin_caps_gate` | hook | PreToolUse | `Edit\|Write` | deny | shadow | absent | python/tests/test_antigravity_adapter.py (CLAUDE.md multi-hunk edit, Append=True simulation, and F-27 symlink fail-closed refusal at input layer); blocked: P3: no direct Claude/Antigravity cap and failure-injection verdict witness; archive-before-delete is command/telemetry rather than this gate |
| `task_claim_gate` | hook | PreToolUse | `Edit\|Write\|Bash` | none | shadow | absent | python/tests/test_antigravity_adapter.py (Edit/Write/Bash frame synthesis only); blocked: control none is not promotable; MCP PACT board owns deterministic claim semantics |
| `handoff_ordering_gate` | hook | PreToolUse | `TaskUpdate` | deny | shadow | blocked | python/tests/test_antigravity_board.py (MCP pact_task_update enforces teachback/HANDOFF ordering, schema, and lead acceptance directly); blocked: no native Antigravity TaskUpdate tool (declared in UNSUPPORTED_TOOLS); MCP pact_task_update is not spoofed as TaskUpdate; MCP PACT board transaction owns ordering/schema/acceptance predicates directly |
| `stop_background_gate` | hook | Stop | — | block | shadow | blocked | python/tests/test_antigravity_adapter.py (Stop continuationActive and terminationReason gating without fabricating background_tasks from fullyIdle); blocked: P2: agy 1.6.1 Stop provides boolean fullyIdle rather than structured background_tasks[]/session_crons[]; P3: no direct Claude/Antigravity background-job Stop verdict witness |
| `validate_handoff` | hook | SubagentStop | — | block | shadow | blocked | python/tests/test_antigravity_board.py (MCP pact_task_update validates the 6-field HANDOFF format (5 required keys with non-empty produced; reasoning_chain optional) and writes canonical agent_handoff journal events); blocked: P1: SubagentStop is declared unsupported on Antigravity (UNSUPPORTED_EVENTS); validate_handoff.py excludes teammates using send_message from prose checks; MCP PACT board owns HANDOFF durability |
| `acceptance_stall_launcher` | hook | PreToolUse | `^(Agent\|Bash\|CronCreate\|CronDelete\|Edit\|EnterWorktree\|ExitWorktree\|KillShell\|MultiEdit\|NotebookEdit\|Poll\|PushNotification\|REPL\|RemoteTrigger\|SendMessage\|Task\|TaskCreate\|TaskStop\|TaskUpdate\|Workflow\|Write)$` | deny | shadow | blocked | python/tests/test_event_coverage.py (partial-support coverage accounting for TaskCreate/TaskUpdate and unemittable upstream tools); blocked: missing native task board and scheduler/notification channels (do not masquerade as Claude canonical tools); P2/P3 direct verdict parity absent; auto-pinned to shadow under --mode enforce unless explicitly opted in |
<!-- gate-matrix:end -->

## Event mapping

In `hooks.json`, `SessionStart`, `PreInvocation`, `PostInvocation`, and `Stop`
use **flat** handler arrays, while `PreToolUse` and `PostToolUse` use
**grouped** `{"matcher": "*", "hooks": [...]}` entries. Every hook output is
emitted as strict single-line protojson with exit code `0` and no unknown
top-level keys:

| Antigravity hook | `pact.event.v1` kind(s) | Stdin normalization & runtime behavior | Strict protojson stdout |
|---|---|---|---|
| `SessionStart` | `session.start` | `source` (`frame.source` or `"startup"`); writes `antigravity-activation.json`; determines role deterministically via `conversationId != rootConversationId` (teammate) or `antigravity-roles.json` (fallback spawn window when `rootConversationId` absent); mirrors `PACT_HOME/teams/{team}/config.json` tagged with `"mirroredBy": "antigravity-bridge"` (omitting ephemeral `leadProcess`, yielding per team once that team is board-owned so sibling projects coexist cleanly); drains unread MCP board messages and acknowledges them strictly after stdout flush. | `{"injectSteps": [...]}` when visible directives or board messages exist, else `{}`. |
| `PreInvocation` (`invocationNum == 0` or omitted) | `prompt.submit` | `payload.prompt` from `lastUserInput`. `/pact-bootstrap`, `/pact:bootstrap`, and `/pact:pact-bootstrap` claim the `lead` role for root conversations (`F-29`); `/pact-pin-memory`, `/pact:pin-memory`, `/pact:pact-pin-memory` (and `prune-memory` equivalents) rewrite cleanly to `/PACT:pin-memory` and `/PACT:prune-memory`. Lazily upgrades child role metadata from parent `PostToolUse` child-UUID mapping. | Evaluates `prompt.submit` first; when non-terminating, drains validated queued steps + unread MCP board messages (acked post-stdout flush). Returns `{"injectSteps": [...]}` (with `"terminationBehavior": "terminate"` and an `errorMessage` step on enforced block/deny, leaving queued steps and unread board messages intact; allowlist `{"", "terminate"}` per Probe B) or `{}`. |
| `PreInvocation` (`invocationNum > 0`) | *(none)* | Follow-up model call within the same turn; **never** re-runs `prompt.submit`. | Drains validated queued steps + unread MCP board messages (acked post-stdout flush), or `{}`. |
| `PostInvocation` | *(delivery hook; no `EventV1`)* | Turn-end delivery/drain hook (`F-16`); never invokes vendored hooks. | Drains pending queue + unread MCP board messages (acked post-stdout flush) into `{"injectSteps": [...]}` or `{}`; never emits invalid `terminationBehavior` strings. |
| `PreToolUse` | `tool.pre` or `agent.spawn.pre` | Maps all 19 live `agy 1.6.1` tools and 12 legacy IDE aliases into canonical PACT vocabulary (`F-13`). `invoke_subagent` (all `Subagents[]` entries) and `swarm(action="add")` upgrade to `agent.spawn.pre` with collision-free `EventV1.id` (`F-05`). `write_file(Append=True)` and cumulative/ranged `edit_file` / `replace_file_content` / `multi_replace_file_content` disk simulation on symlinked, non-regular, or `> 256 KiB` `CLAUDE.md` raises `ClaudeMdSimulationError` (`ValueError` subclass) scoped strictly to `pin_caps_gate` / `pin_staleness_gate` (`F-27`, `R30-S2`): fails closed (`decision: "deny"`) only when either pin gate is enforced, logs a shadow entry and falls back to `simulate_claude_md=False` (`decision: "allow"` unless another enforced gate denies) when shadowed, and skips disk simulation silently when both are `"off"`. | `{"decision": "allow"\|"deny"\|"ask", "reason": ...}` (exit `0`). Enforced `deny` returns before optional side-effect writes; visible gate-less `Directive.ask` renders directly as `"ask"`; shadowed `deny` logs redacted summaries to `antigravity-shadow.jsonl`. |
| `PostToolUse` | `tool.post` or `tool.fail` | **Probe C (`run_command`):** parses verified `Command exited with code N.` + `Command output:` wire format in `frame.result` — exit `0` sets `tool.result = {"stdout": ..., "interrupted": False}` (`tool.post`, enabling `merge_guard_post` Layer-1 retirement); exit `!= 0` sets `tool.error = {"message": ..., "exit_code": N}` (`tool.fail` -> `PostToolUseFailure:Bash`); unmatched/backgrounded/truncated results without a parsed exit status withhold `tool.result = None` fail-closed on uncertainty so `merge_guard_post` does not prematurely retire approval tokens (`R13-S2`). Other tools (including `ask_question`) keep `tool.result = None`. **Probe D2 (`invoke_subagent` / `swarm(add)`):** extracts spawned child conversation UUIDs from `frame.result` into `antigravity-roles.json` so child hooks upgrade from `"pact-teammate"` to exact `TypeName`/`agentName`. | Always `{}`. Visible `inject`/`notify` directives queue to `PACT_HOME/pact-harness/antigravity-pending-<session>.jsonl` and drain on `PostInvocation` / next `PreInvocation`. |
| `Stop` | `turn.stop` | Maps `continuationActive` to `payload.stop_hook_active`; preserves `terminationReason` and `fullyIdle` in `raw` **without** fabricating `background_tasks[]` from boolean `fullyIdle` (`F-03`). Queues visible diagnostics. | `{"decision": "continue", "reason": ...}` strictly on enforced block when `not continuationActive` AND `terminationReason in ("", "NO_TOOL_CALL")`; `{"decision": "allow"}` on all other paths (`F-03` / `Probe A2`). |

Directive rendering into `injectSteps` uses empirically verified `agy 1.6.1`
protojson shapes (`Probe A` / `F-21`):

- `inject` (model-visible `additionalContext`, bounded to `CONTEXT_MAX_CHARS` = 8,000 chars) → `{"systemMessage": {"systemMessage": "<sanitized>"}}`
- `notify` (user-facing status notice, bounded to `SYSTEM_MESSAGE_MAX_CHARS` = 2,000 chars) → `{"systemMessage": {"systemMessage": "", "metadata": {"user_markdown": "<sanitized>"}}}` (strictly allowlisting only `metadata.user_markdown`)
- Enforced `PreInvocation` deny/block → `{"errorMessage": {"userMessage": "<reason>"}}` paired with `"terminationBehavior": "terminate"`
- `Directive.turn_stop` (`EnvelopeV2`, governed strictly by its own origin gate — `off` is silent, `shadow` and unattributed/`None`/blank gates log fail-closed diagnostics to `stderr` only and never enforce/suppress/guide, and only attributed `enforce` acts, with warm == cold parity):
  - `PreInvocation`: appends bounded sanitized stop guidance (`Turn stop requested by <gate>: <stop_reason>`) to an enforced `deny`/`block` reason (bounded to `BLOCK_REASON_MAX_CHARS`), or terminates standalone with `terminationBehavior: "terminate"` and `{"errorMessage": {"userMessage": "<stop_reason>"}}` (re-queuing `late_steps` without draining pending/board queues).
  - `PreToolUse`: appends bounded stop guidance to an enforced `deny` reason (bounded to `DENY_REASON_MAX_CHARS`); on `allow`/`ask`, logs to `stderr` only without fabricating a denial or unknown keys.
  - `Stop`: logs `turn_stop_requested` to `stderr`, keeps queued `inject`/`notify` steps, and returns `{"decision": "allow"}` (suppressing any enforced `block`; shadowed/unattributed never suppresses a block).
  - `SessionStart` / `PostToolUse`: logs diagnostics to `stderr` only (`PostToolUse` always returns `{}`; no extra stdout keys).
  - `PostInvocation`: delivery-only queue/board drain hook (does not invoke `run_eval()`, so `turn_stop` does not execute here).

## Tool mapping

The adapter covers all **19 live `agy 1.6.1` built-in tools** (`LIVE_NATIVE_TOOLS`),
**12 legacy IDE compatibility aliases**, and **19 live MCP server tools**
(validated in [`docs/conformance/antigravity-tool-catalog.json`](../conformance/antigravity-tool-catalog.json),
covering 10/10 `MUTATING_TOOLS` with 0 `DECLARED_UPSTREAM_ONLY` collisions; note
that the conformance JSONs record `"dshVersion": "agy-1.6.1"` because
`dshVersion` is the shared conformance schema v1 host-version key validated by
`pact_harness.conformance.claims`).

### Live `agy 1.6.1` built-in tools (19)

| Antigravity tool | Canonical PACT tool | Argument mapping & notes |
|---|---|---|
| `run_command` | `Bash` | `CommandLine` → `command`, `IsDaemon` → `run_in_background` (`Cwd` propagated); `PostToolUse.result` parsed for stdout and exit code (`Probe C`), withholding `tool.result = None` when exit status is unmatched (`R13-S2`). |
| `manage_task` | `Bash` / `TaskStop` / unmapped | `Action == "send_input"` → `Bash` (`Input` → `command`); `Action == "kill"` → `TaskStop` (`TaskId` → `task_id`); `list`/`status` pass through unmapped. |
| `edit_file` | `Edit` | `Path` → `file_path`, `Target` → `old_string`, `Replacement` → `new_string`; `Edits` simulates simultaneous hunks on `CLAUDE.md`. |
| `write_file` | `Write` | `Path` → `file_path`, `Content` → `content`; `Append=True` simulates full `CLAUDE.md` content when `pin_caps_gate` or `pin_staleness_gate` is active (failing closed on symlinks, non-regular files, or `> 256 KiB` targets when either pin gate is enforced; `F-27`, `R30-S2`). |
| `read_file` | `Read` | `Path` → `file_path`; reading installed `skills/pact-bootstrap/SKILL.md` triggers Claim-on-Bootstrap lead promotion. |
| `search_web` | `WebSearch` | `query` → `query`. |
| `invoke_subagent` | `Agent` | Upgrades `PreToolUse` to `agent.spawn.pre` (one event per `Subagents[]` entry); `PostToolUse.result` extracts spawned child conversation UUIDs (`Probe D2`). |
| `swarm` | `Agent` / `TaskStop` / unmapped | `action == "add"` → `Agent` (`agent.spawn.pre`); `action == "kill"` → `TaskStop`; `list`/`status` pass through unmapped. |
| `send_message` | `SendMessage` | `Recipient` → `to` (plus `recipient` alias), `Message` → `message`. |
| `ask_question` | `AskUserQuestion` | `questions` → `questions`; native user interaction (`nativeAsk: true`). |
| `define_subagent`, `manage_subagents`, `run_workflow`, `schedule`, `update_steps`, `call_mcp_tool`, `list_resources`, `read_resource`, `generate_image` | *(unmapped)* | Pass through unchanged (never mapped onto `DECLARED_UPSTREAM_ONLY` names such as `Workflow` or `CronCreate`; `generate_image` is never granted to generated PACT agent frontmatter). |

### Legacy and extended IDE aliases (12, `declaredOnly: true`)

| Antigravity tool | Canonical PACT tool | Argument mapping |
|---|---|---|
| `send_command_input` | `Bash` | `Input` → `command` |
| `view_file` | `Read` | `AbsolutePath` → `file_path` |
| `write_to_file` | `Write` | `TargetFile` → `file_path`, `CodeContent` → `content` |
| `replace_file_content` | `Edit` | `TargetFile` → `file_path`, `TargetContent` → `old_string`, `ReplacementContent` → `new_string`, `AllowMultiple` → `replace_all` (with `StartLine`/`EndLine` simulation on `CLAUDE.md`) |
| `multi_replace_file_content` | `Edit` | `TargetFile` → `file_path`; `ReplacementChunks[*]` cumulative/ranged simulation on `CLAUDE.md` |
| `find_by_name` | `Glob` | `Pattern` → `pattern`, `SearchDirectory` → `path` |
| `list_dir` | `Glob` | `DirectoryPath` → `path` |
| `grep_search` | `Grep` | `Query` → `pattern`, `SearchPath` → `path` |
| `google_search` | `WebSearch` | `queries` → space-joined `query` |
| `read_url_content` | `WebFetch` | `Url` → `url` |
| `lookup_skill` / `lookup_skills` | `Skill` | `skill_name` (or `name`/`skill`) for `lookup_skill`; for `lookup_skills`, prioritizes any pin/prune-memory entry (`pact-pin-memory`, `pact-prune-memory`, or namespaced variants) before falling back to the first non-empty `skill_names` entry (or non-empty string `skill_names`) → `skill` (note: live `agy 1.6.1` sessions trigger `pin_marker_writer` via `PreInvocation` slash-command rewrite on `/pact-pin-memory`, `/pact:pact-pin-memory`, `/pact-prune-memory`, and `/pact:pact-prune-memory`; `PostToolUse:Skill` fires only via these legacy IDE aliases) |

## Generalized MCP PACT Board & CLI state root

Because Antigravity has no native Claude-style task board (`TaskCreate`/`TaskUpdate`),
`pact mcp serve --adapter antigravity` mounts the generalized executable **MCP
PACT Board** under `PACT_HOME/antigravity/board/projects/<project-hash>/`
(strictly isolated from Kimi Code's `PACT_HOME/kimi-code/board/`):

- **11 durable board tools** (`pact_team_create`, `pact_team_get`,
  `pact_member_add`, `pact_member_remove`, `pact_task_create`,
  `pact_task_update`, `pact_task_list`, `pact_task_get`, `pact_message_send`,
  `pact_message_list`, `pact_message_ack`) plus **8 core tools** (`pact_event`,
  `pact_gate`, `pact_status`, `pact_journal_append`, `pact_journal_read`,
  `pact_memory_status`, `pact_memory_save`, `pact_memory_search`).
- **Safe mirror adoption:** bridge-mirrored `teams/session-*/config.json` files
  are tagged `"mirroredBy": "antigravity-bridge"`. When `pact_team_create` runs
  for Antigravity on a state root containing only bridge-mirrored team files and
  an empty `tasks/`, `LegacyTransaction` adopts the matching team cleanly and
  writes `PACT_HOME/antigravity/legacy-project.json`; once a team is board-owned
  (no top-level `"mirroredBy": "antigravity-bridge"` tag), `ensure_team()` yields
  unconditionally, while `record_team_member()` appends slug-normalized per-member
  `"mirroredBy": "antigravity-bridge"` entries (using the verified canonical project
  `cwd`) and `inboxes/<member>.json` only for same-session, same-project Antigravity
  board-owned teams (`R13-S3` / `R14-B1` / `R14-B2`), yielding untouched on Kimi,
  Claude, cross-session, or cross-project board-owned teams as sibling bridge
  mirrors continue to coexist cleanly. Any foreign file or non-slug directory in `teams/` or
  `tasks/` fails closed with `legacy_root_unowned`.
- **Canonical journal & post-stdout message drain:** `pact_task_update` enforces
  teachback and 6-field HANDOFF format invariants (5 required keys with non-empty
  `produced`; `reasoning_chain` optional) and writes canonical `task_created`
  and `agent_handoff` events to
  `PACT_HOME/antigravity/board/projects/<hash>/sessions/<sid>/session-journal.jsonl`.
  Unread board messages are drained on `SessionStart`, `PreInvocation`, and
  `PostInvocation` into `injectSteps` and acknowledged strictly **after** stdout
  flushes (a stdout write failure leaves messages unacknowledged for retry).
- **Direct CLI helpers (`F-31`):** On explicit `--state-root`-pinned installs
  (or installs preserving a pinned `stateRoot`), `pact-config.json` pins
  `stateRoot`, `mcp_config.json` pins both `PACT_HOME` and `CLAUDE_CONFIG_DIR`,
  and generated `rules/AGENTS.md` and `agents/pact-orchestrator.md` emit the
  pinned `CLAUDE_CONFIG_DIR=<shell-quoted stateRoot>` prefix for
  `pact_harvest.py`, `session_journal.py`, and `pact-memory`. On unpinned
  installs, `mcp_config.json` omits both env overrides (so MCP tools inherit
  runtime `PACT_HOME` resolution) and generated `rules/AGENTS.md` and
  `agents/pact-orchestrator.md` emit
  `CLAUDE_CONFIG_DIR="${PACT_HOME:-$HOME/.pact}"` so helper CLIs share the
  runtime state root with hooks and MCP tools instead of defaulting to
  `~/.claude`.

## Enforcement mode, warm worker, and fail-closed `PreToolUse`

A fresh global install writes `pact-config.json` with:

```json
{
  "defaultRole": "unknown",
  "enforceGates": ["git_commit_check"],
  "gates": {},
  "mode": "shadow",
  "pluginRoot": "/path/to/pact-harness/vendor/pact-plugin/pact-plugin",
  "python": "/path/to/python3.12",
  "schemaVersion": 1,
  "warmWorker": true
}
```

Portable workspace installs omit `pluginRoot` and default `"python"` to
`"python3"` (unless `--python` is passed); optional `"stateRoot"` and
`"warmSocket"` keys are emitted when configured.

Mode resolution matches DSH and `conformance/gates.py`:

1. Global `mode: "off"` short-circuits everything first (`F-15` / `FIX 3`):
   per-gate `gates` and `enforceGates` entries are inert under `mode: "off"`.
2. Otherwise, an explicit `gates[rule]` entry (`off`, `shadow`, or `enforce`) wins.
3. Under `mode: "shadow"`, gates listed in `enforceGates` (default
   `["git_commit_check"]`) act while all other refusing gates log redacted
   verdicts to `PACT_HOME/pact-harness/antigravity-shadow.jsonl` and allow.
4. Under `mode: "enforce"`, the installer auto-pins the three Tier
   T2-incompatible gates (`acceptance_stall_launcher`, `dispatch_gate`,
   `merge_guard_pre`) to `"shadow"` unless explicitly opted in via
   `--enforce-gate`.
5. Visible gate-less `Directive.ask` directives render directly as
   `{"decision": "ask", ...}` without filtering through `should_enforce`.

### Lazy detached warm worker (`F-06`)

Because `agy 1.6.1` plugin `sidecars` are not launched in `--no-server` mode
(`Probe E1/E2`), the bridge uses a lazy detached warm worker by default
(`warmWorker: true`; setting `"warmWorker": false` or `PACT_ANTIGRAVITY_WARM=0`
disables warm-worker auto-spawning and default-socket routing — an explicitly
configured live `"warmSocket"` / `--warm-socket` still routes to that worker
until stopped or unset — while `PACT_ANTIGRAVITY_WARM=1` forces warm-worker
auto-spawn even when `warmWorker: false`) bound to a
per-plugin Unix socket
`<state_root>/pact-harness/ag-<sha256(resolved_plugin_root)[:12]>.sock`
(or legacy `<state_root>/pact-harness/antigravity.sock` when no `pluginRoot`
is scoped; mode `0600`, inside a non-sticky `0700` dir checked
component-by-component with `O_DIRECTORY | O_NOFOLLOW`, `F-26`, and same-UID
ownership verified):

- On first call when no worker is listening, the bridge acquires
  `.antigravity-worker.start.lock`, spawns detached `pact serve` with
  `--idle-timeout 600` (so idle workers exit cleanly after 10 minutes instead
  of lingering indefinitely), `stdin/stdout/stderr = os.devnull`, a scrubbed
  environment allowlist, and `start_new_session=True` (never holding
  Antigravity's stdout pipe open), and polls `ping`. Per-request worktree and
  gate-mode overrides (`PACT_WORKTREE_PATH`, `PACT_PR_GREEDY_FIX`,
  `PACT_AUTONOMOUS_SCOPE_DETECTION`, `PACT_DISPATCH_INLINE_MISSION_MODE`,
  `PACT_DISPATCH_VARIETY_MODE`, `GIT_CEILING_DIRECTORIES`,
  `GIT_DISCOVERY_ACROSS_FILESYSTEM`) are forwarded via the worker request
  envelope (`WARM_PER_REQUEST_ENV_KEYS`) and applied per call without leaking
  across sessions.
- Warm requests negotiate `EnvelopeV2` capability (`supported_envelope_versions=[1, 2]`,
  `required_capabilities=["turn_stop"]`) and decode both `EnvelopeV1` and
  `EnvelopeV2` replies via `envelope_from_dict()` so warm and cold evaluation
  maintain identical `Directive.turn_stop` parity.
- Before spawning or connecting, the bridge canonicalizes validated `0700`
  socket parents via `os.path.realpath` + `os.lstat` non-symlink directory
  verification pinned to the open `dir_fd`'s `(st_dev, st_ino)` (supporting
  symlinked mount ancestors cleanly under `worker_identity.ensure_private_dir()`).
  If the raw or canonical Unix socket path exceeds the portable `AF_UNIX`
  `sun_path` budget (`> 100` bytes), the bridge skips warm-worker spawn
  immediately and falls back cleanly to cold `engine.evaluate()` without
  stalling on `bind()` errors.
- On `stale-tree` error from `worker_identity`, the bridge respawns the worker
  **once** against the current `pluginRoot`, falling back cleanly to cold
  `engine.evaluate()` if respawn fails.
- `pact doctor --adapter antigravity` runs `worker_identity.stale_worker_findings()`
  across both `ag-<hash12>.sock` and legacy `antigravity.sock` identity records
  and warns if a live Antigravity worker outlived its `hooks/**` tree.

### Fail-closed `PreToolUse` (`F-02`, `F-25`, `F-27`, `R30-S2`)

Whenever any gate is enforced, startup/import/config crashes in
`scripts/pact-hook.py`, invalid CLI arguments (`argparse` `SystemExit`),
oversized (> 8 MiB) or malformed stdin, missing/mismatched `hookEventName`,
or general evaluation errors emit exit `0` with:

```json
{"decision": "deny", "reason": "PACT harness unavailable: ..."}
```

`ClaudeMdSimulationError` (symlinked, non-regular, unreadable, or `> 256 KiB`
`CLAUDE.md` during `write_file(Append=True)` or cumulative/ranged `edit_file` /
`replace_file_content` / `multi_replace_file_content` simulation) is scoped
strictly to `pin_caps_gate` and `pin_staleness_gate`:

- When `pin_caps_gate` or `pin_staleness_gate` is enforced, it fails closed
  (`{"decision": "deny", "reason": "PACT harness unavailable: ..."}`).
- When shadowed (including default `mode: "shadow"`,
  `enforceGates: ["git_commit_check"]`), it logs a redacted shadow entry to
  `antigravity-shadow.jsonl` and falls back to `simulate_claude_md=False` so
  the call returns `{"decision": "allow"}` while other enforced `PreToolUse`
  gates (such as `bootstrap_gate`) still evaluate normally.
- When both `pin_caps_gate` and `pin_staleness_gate` are `"off"`, `CLAUDE.md`
  disk simulation is skipped silently without logging or denying.

## Role identity: `rootConversationId`, child-UUID map, and Claim-on-Bootstrap

1. **Deterministic subagent detection (`F-08`):** whenever `rootConversationId`
   is present and `conversation_ids_differ(conversationId, rootConversationId)`
   is true (comparing raw extracted final `/`-delimited leaves via
   `conv_leaf != root_leaf` so remote path-prefixed IDs match while
   >64-character prefix collisions remain distinct), the actor role is
   deterministically `"teammate"` (zero race window) and its team resolves to
   the root conversation's team.
2. **Parent `PostToolUse` child-UUID persona upgrade (`Probe D2`):** parent
   `PostToolUse(invoke_subagent | swarm(add))` parses spawned child conversation
   UUIDs from `frame.result` and records exact `TypeName`/`agentName` in
   `PACT_HOME/pact-harness/antigravity-roles.json`. Because child `SessionStart`
   can fire ~23 ms before parent `PostToolUse` finishes, child `PreInvocation`
   and `PreToolUse` lazily re-read `antigravity-roles.json` to upgrade from
   `"pact-teammate"` to the exact persona before the first tool call.
3. **Claim-on-Bootstrap (`F-29`):** root conversations default to
   `defaultRole: "unknown"` (staying quiet on non-PACT chats) until the user
   runs `/pact-bootstrap`, `/pact:bootstrap`, or `/pact:pact-bootstrap` (or
   reads `skills/pact-bootstrap/SKILL.md`), promoting that root conversation to
   `lead`. Legacy 5-second spawn-window pinning remains only as fallback when
   `rootConversationId` is absent and never overwrites an existing pinned role.

## Unsupported capability declarations

Every capability omitted from `AntigravityAdapter.capabilities` (**14 of 30**,
all `rung: CP1`, `evidenceClass: A`, `status: declared-unsupported` in
`docs/conformance/antigravity-claim-matrix.json`) is bound here:

- `Capability.EVENT_SESSION_END` (`event.session.end`) — Antigravity
  `hooks.json` has no `SessionEnd` event (`session_end.py` disabled); checkpoint
  with `/pact-wrap-up` or `/pact-pause`.
- `Capability.EVENT_AGENT_START` (`event.agent.start`) — No `SubagentStart` hook
  (`peer_inject.py` and `SubagentStart` `roster_writer.py` disabled); mitigated
  by deterministic `rootConversationId` teammate pinning, parent `PostToolUse`
  child-UUID persona upgrade, and dispatch `Your peers:` lines.
- `Capability.EVENT_AGENT_STOP` (`event.agent.stop`) — No `SubagentStop` hook
  (`validate_handoff.py` disabled); replaced by MCP PACT Board `pact_task_update`
  6-field HANDOFF format validation (5 required keys with non-empty `produced`;
  `reasoning_chain` optional) and canonical journaling.
- `Capability.EVENT_AGENT_IDLE` (`event.agent.idle`) — No `TeammateIdle` hook
  (`teammate_idle.py` disabled); coordinate via native `send_message` and
  `PostInvocation`/`PreInvocation` MCP board message drain.
- `Capability.EVENT_TASK_COMPLETED` (`event.task.completed`) — No native task
  board or `TaskCompleted` hook (`agent_handoff_emitter.py` disabled); replaced
  by MCP board `board_journal.py` emitting `task_created` and `agent_handoff`
  under `PACT_HOME/antigravity/board/`.
- `Capability.EVENT_COMPACT_PRE` (`event.compact.pre`) — No `PreCompact` hook
  (`precompact_state_reminder.py` disabled); checkpoint manually with
  `/pact-refresh` or `/pact-pause`.
- `Capability.EVENT_COMPACT_POST` (`event.compact.post`) — No `PostCompact` hook
  (`postcompact_archive.py` disabled).
- `Capability.CONTROL_TOOL_CANCEL` (`control.tool.cancel`) — Pre-dispatch veto
  only; no hook cancels an already-running tool call.
- `Capability.CONTROL_TURN_STEER` (`control.turn.steer`) — No true mid-turn
  steering channel; feedback arrives at invocation and turn boundaries.
- `Capability.CONTROL_SPAWN_INJECT` (`control.spawn.inject`) — `PreToolUse`
  cannot rewrite `invoke_subagent` payloads in flight; supply context in the
  dispatch prompt, persona files, and child `SessionStart`/`PreInvocation`
  `injectSteps`.
- `Capability.UI_COMPACT_INSTRUCTIONS` (`ui.compact.instructions`) — No
  compaction `custom_instructions` channel.
- `Capability.NATIVE_TASK_BOARD` (`native.task.board`) — No native
  `TaskCreate`/`TaskUpdate` tools (`UNSUPPORTED_TOOLS`: `handoff_ordering_gate`
  and `task_lifecycle_gate` declared unsupported); replaced by the generalized
  MCP PACT Board under `PACT_HOME/antigravity/board/`.
- `Capability.NATIVE_TRANSCRIPT` (`native.transcript`) — Antigravity does not
  emit Claude Code's JSONL transcript format.
- `Capability.NATIVE_INSTRUCTION_FILE` (`native.instruction_file`) — Antigravity
  loads plugin `rules/AGENTS.md` and `GEMINI.md` rather than `.claude/CLAUDE.md`.

### PACT v4.9.5–v4.9.12 playbook notes, coordination, and turn-stop limits

- **`{config_dir}` authority (PACT v4.9.9):** `antigravity_platform_notes()`
  (`_PLATFORM_NOTES["antigravity"]`) defines `{config_dir}` as the bridge's
  active PACT state root (`stateRoot` in `pact-config.json` when configured,
  else `PACT_HOME`, else `~/.pact`), resolved from injected session context
  (`{session_dir}` minus its last three path segments) and never via upstream's
  `echo "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"` shell recipe. The plugin root is
  separate (the installed Antigravity plugin or vendored PACT tree, never
  `<state-root>/plugins/…`).
- **`wait_filler_gate` and `Directive.turn_stop` (PACT v4.9.9):** The warm
  worker (`EnvelopeV2`) and cold bridge decode and render `wait_filler_gate`'s
  `continue: false` / `stopReason` as `Directive.turn_stop`, strictly governed
  by `wait_filler_gate`'s configured mode (`shadow` by default logs diagnostics
  to `stderr` only; attributed `enforce` appends bounded stop guidance to the
  `PreToolUse` deny reason without emitting unknown protojson keys). **Honest
  `END-R` / `END-W` limitation:** because Antigravity does not supply Claude
  Code's JSONL `transcript_path` (`Capability.NATIVE_TRANSCRIPT` is declared
  unsupported), `wait_filler_gate`'s repeated-filler `END-R` transcript-tail
  branch never fires on Antigravity (repeated inert fillers remain plain denials
  without `turn_stop`), and `wait_filler_gate` stays `shadow` / `parity: absent`
  in `antigravity-gate-matrix.json` with no live `END-W` watcher parity claim.
- **Team config path substitution (`{team_config_path}`):** Substitute manually
  from the active state root (`<state-root>/teams/<team_name>/config.json`) when
  a team config exists, and include `Team config: <path>` plus `Your peers: ...`
  in specialist dispatch prompts.
- **Mirrored inbox existence witnesses (`boundary-drain`):** Bridge-mirrored
  `PACT_HOME/teams/<team>/inboxes/<name>.json` files are static empty existence
  witnesses (`{"name": "<member>", "team": "<team>", "messages": []}`), never
  populated from Antigravity's native `send_message`. Teammates should report
  `boundary-drain: unavailable — mirrored inbox is an existence witness only, not populated from native Antigravity messages`
  rather than `boundary-drain: inbox empty` unless using the MCP PACT Board
  (`pact_message_list` / `pact_message_ack`).
- **PACT v4.9.12 absorption updates:** `runtime/decode.py` raises
  `DENY_REASON_MAX_CHARS = 8000` (inherited automatically by
  `_antigravity_config.py` and `antigravity_bridge.py`) so `v4.9.12`
  `wait_filler_gate` Tier-3 lead denials (measured up to `4,806` chars) and
  combined `deny + turn_stop` guidance survive untruncated. Assignment secret
  redaction in both `_antigravity_config.py` and `_antigravity_hook_shim.py`
  uses linear-time atomic/possessive identifier-span matching so arbitrarily
  long key names remain redacted without quadratic backtracking under the
  64,000-char pre-cap (`bound * 8` for `DENY_REASON_MAX_CHARS = 8000`).
  `antigravity_platform_notes()` clarifies that Antigravity's `invoke_subagent`
  schema has no `run_in_background` parameter; per upstream PACT v4.9.12's
  spawn-flag schema rule, omit `run_in_background` on Antigravity. `scripts/review_scratch.py` (including `sweep` in `pact-wrap-up`) stays
  unbundled under `{plugin_root}/scripts/review_scratch.py` (global) or
  `${PACT_PLUGIN_ROOT}/scripts/review_scratch.py` (workspace), with the exact
  same `11` wrapped skills under the 24,000-byte body cap. Upstream's `v4.9.12`
  read-only `pact-auditor` Phase A guidance ends turn 1 without polling,
  matching Antigravity's reactive subagent wake model.

For cross-platform surface gaps and the formal harness ABI contract, see
[unsupported.md](unsupported.md) and [abi.md](../architecture/abi.md).
