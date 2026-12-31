/**
 * PACT for DeepSeek Harness.
 *
 * The plugin is a bridge, not a port. It maps DSH's extension points onto
 * pact.event.v1, asks the harness what PACT decided, and renders that answer
 * back into DSH's own decision types. All of PACT's policy lives in the
 * vendored Python; nothing in this file reimplements a gate.
 *
 * Failure policy. If the harness cannot be reached, shadow mode allows the
 * call and logs loudly, because a broken bridge must not wedge an editor.
 * Enforce mode denies instead, because silently allowing while claiming
 * enforcement is the one failure the harness exists to prevent.
 */

import fs, { readFileSync } from 'node:fs';
import { createHash, randomUUID } from 'node:crypto';
import { isDeepStrictEqual } from 'node:util';
import os from 'node:os';
import path from 'node:path';

import * as decisions from './lib/decisions.js';
import * as events from './lib/events.js';
import * as handoff from './lib/handoff.js';
import * as lifecycle from './lib/lifecycle.js';
import * as reconciliation from './lib/reconcile.js';
import * as tasks from './lib/tasks.js';
import * as team from './lib/team.js';
import * as tools from './lib/tools.js';
import {
  recordForgeReadinessWhenReady,
  resolveStateRoot,
} from './lib/forge_readiness.js';
import { HarnessWorker } from './lib/worker.js';
import { writeStateFileAtomic } from './lib/state_paths.js';

export const name = 'pact-dsh';

/** Modes the bridge accepts. */
export const MODES = Object.freeze(['off', 'shadow', 'enforce']);

/** The gates enforced when a fresh install runs in shadow mode. */
export const DEFAULT_ENFORCE_GATES = Object.freeze(['merge_guard_pre', 'git_commit_check']);

/**
 * How PACT's pristine prose maps onto DSH's names.
 *
 * Appended to the orchestrator persona section: the playbook notes carry the
 * platform-generic facts, these are the DSH-specific ones. Without it the model
 * reads Claude Code tool names, cannot find them, and improvises -- which is
 * exactly what a live smoke test showed before this note existed.
 */
const DSH_NAMING_NOTES = [
  'DSH naming notes (from the pact-dsh bridge).',
  '- PACT prose uses Claude Code tool names. On DSH use: TaskCreate -> team_task_create,',
  '  TaskUpdate -> team_task_update, TaskList -> team_task_list, TaskGet -> team_task_get,',
  '  SendMessage -> send_message, and Agent(subagent_type=<persona>, name=<short>,',
  '  prompt=<task>) -> pact_agent with the same arguments. pact_agent accepts only',
  '  {subagent_type, prompt, name, description} and has no `run_in_background` parameter;',
  "  per upstream PACT v4.9.12's spawn-flag schema rule, omit `run_in_background` on DSH",
  '  rather than copying `run_in_background: false` from command templates (passing',
  '  `run_in_background` is rejected by `additionalProperties: false`).',
  '- Skill("PACT:<name>") means the skill tool with the un-namespaced name: <name> when that',
  '  skill exists, otherwise pact-<name> (PACT command bodies are registered as skills here).',
  '  User-facing commands are registered as /pact-<name>.',
  '- TaskUpdate(metadata={...}) has no metadata argument on DSH: use',
  '  pact_task_metadata({task_id, metadata, replace?}) to store PACT task metadata',
  '  (teachback_submit, handoff, variety, intentional_wait).',
  '- Agent memory: append to your own compat #4 index with pact_agent_memory_append({text});',
  '  the bridge writes it in the host process, so no shell or sandbox path is needed.',
  '- The lead is addressable as `lead` on this host (the root agent name). The SessionStart',
  '  sentence names `team-lead`/`main`; PACT prose uses `{lead_address}`: all of',
  '  those mean `lead` here, and a send to `team-lead` is refused. Use `lead` in',
  '  spawn prompts and task text, and tell each teammate to send to `lead`.',
].join(String.fromCharCode(10));

const DEFAULTS = Object.freeze({
  mode: 'shadow',
  enforceGates: DEFAULT_ENFORCE_GATES,
  gates: {},
  timeoutMs: 60000,
  // PACT's orchestration vocabulary is task-based (TaskCreate/TaskUpdate/...).
  // On DSH those are the Agent Teams tools, which are per-session opt-in and
  // hidden from the model until the session selects Team mode. Headless has no
  // toggle, so the bridge selects it for a PACT lead unless configured off.
  teamTasks: true,
});

/** Validate and fill in a plugin config. */
export function normalizeConfig(config = {}, env = process.env) {
  const merged = { ...DEFAULTS, ...config };
  if (!MODES.includes(merged.mode)) {
    throw new TypeError(
      `pact-dsh: mode must be one of ${MODES.join(', ')}, got ${JSON.stringify(merged.mode)}`,
    );
  }
  if (!Array.isArray(merged.enforceGates) || merged.enforceGates.some((gate) => typeof gate !== 'string')) {
    throw new TypeError('pact-dsh: enforceGates must be an array of gate names');
  }
  if (merged.gates !== undefined) {
    if (!merged.gates || typeof merged.gates !== 'object' || Array.isArray(merged.gates)) {
      throw new TypeError('pact-dsh: gates must be an object of gate name -> off|shadow|enforce');
    }
    for (const [gate, mode] of Object.entries(merged.gates)) {
      if (!decisions.GATE_MODES.includes(mode)) {
        throw new TypeError(`pact-dsh: gate ${gate} must be one of ${decisions.GATE_MODES.join(', ')}`);
      }
    }
  }
  if (merged.timeoutMs !== undefined && (!Number.isFinite(merged.timeoutMs) || merged.timeoutMs <= 0)) {
    throw new TypeError('pact-dsh: timeoutMs must be a positive number');
  }
  if (typeof merged.teamTasks !== 'boolean') {
    throw new TypeError('pact-dsh: teamTasks must be a boolean');
  }
  // Resolved by the shared twin of the Python truth: an explicit config value,
  // then PACT_HOME (an empty value falls through, like resolve_state_root),
  // then ~/.pact. The cross-language agreement witness lives beside the twin.
  const stateRoot = resolveStateRoot({
    configStateRoot: config.stateRoot,
    env,
    home: os.homedir(),
  });
  if (typeof stateRoot !== 'string' || !stateRoot.trim()) {
    throw new TypeError('pact-dsh: stateRoot must be a non-empty path');
  }
  return {
    ...merged,
    python: config.python ?? env.PACT_DSH_PYTHON ?? env.PACT_PYTHON ?? 'python3',
    pluginRoot: config.pluginRoot ?? env.PACT_PLUGIN_ROOT ?? undefined,
    stateRoot,
    playbook: config.playbook ?? env.PACT_DSH_PLAYBOOK ?? undefined,
    subagentProvider: config.subagentProvider ?? 'spawn',
    socketPath: config.socketPath,
  };
}

/** Build the context-message factory, preferring the host's own helper. */
export async function loadMessageFactory(logger) {
  try {
    const llm = await importHostPackage('@deepseek-ai/dsh-llm');
    if (typeof llm.createUserMessage === 'function') {
      return (text) =>
        llm.createUserMessage({
          content: [{ type: 'text', text }],
          source: { kind: 'pact-dsh' },
        });
    }
  } catch (error) {
    logger?.warn?.(`pact-dsh: using plain context messages: ${error?.message ?? error}`);
  }
  // The fallback is a real message, not a stub: DSH's inbox requires every
  // pending message to carry a unique id, and two un-identified messages
  // (which session start injects) trip "message \"undefined\" is already
  // pending". The host helper is preferred because it also freezes the object.
  return (text) => ({
    id: randomUUID(),
    role: 'user',
    content: [{ type: 'text', text }],
    source: { kind: 'pact-dsh' },
  });
}

/** Read the compiled playbook the installer wrote, or null when absent. */
export function loadPlaybook(playbookPath) {
  if (!playbookPath) return null;
  const document = JSON.parse(readFileSync(playbookPath, 'utf8'));
  if (!document || typeof document !== 'object' || Array.isArray(document)) {
    throw new Error('playbook is not an object');
  }
  return document;
}

/** Read an optional service without tripping cordis's inject requirement. */
async function importHostPackage(specifier) {
  try {
    return await import(specifier);
  } catch (firstError) {
    const { createRequire } = await import('node:module');
    const { pathToFileURL } = await import('node:url');
    // A linked adapter lives outside the DSH install, so Node's resolver does
    // not search the host's node_modules. Try the roots the host exposes, in
    // order: its declared install dir, the CLI entrypoint that launched us, and
    // the profile directory the adapter is linked into.
    const anchors = [];
    if (process.env.DSH_INSTALL_DIR) {
      anchors.push(path.join(process.env.DSH_INSTALL_DIR, 'package.json'));
    }
    // A global npm install puts the host package under
    // <prefix>/lib/node_modules/@deepseek-ai/dsh; its dependencies resolve from
    // there, not from the profile. Walk up from the launcher path so the anchor
    // is a package.json in the host's own tree.
    if (process.argv[1]) {
      let anchor = path.resolve(process.argv[1]);
      for (let depth = 0; depth < 8; depth += 1) {
        anchor = path.dirname(anchor);
        anchors.push(path.join(anchor, 'package.json'));
      }
    }
    // The global bin directory is often a symlink, and the launcher path is not
    // guaranteed to resolve into the install tree. The Node prefix itself is: a
    // global install puts packages in <prefix>/lib/node_modules.
    const nodeBin = path.dirname(process.execPath);
    anchors.push(path.join(nodeBin, '..', 'lib', 'node_modules', 'package.json'));
    anchors.push(path.join(nodeBin, '..', 'node_modules', 'package.json'));
    const prefix = process.env.npm_config_prefix || process.env.NPM_CONFIG_PREFIX;
    if (prefix) anchors.push(path.join(prefix, 'lib', 'node_modules', 'package.json'));
    anchors.push(path.join(process.cwd(), 'package.json'));
    const attempts = [];
    for (const anchor of anchors) {
      try {
        const requireFromHost = createRequire(anchor);
        const resolved = requireFromHost.resolve(specifier);
        return import(pathToFileURL(resolved).href);
      } catch (error) {
        attempts.push(path.basename(path.dirname(anchor)) + ': ' + (error?.code ?? error?.message ?? 'error'));
      }
    }
    firstError.message = firstError.message + ' (tried ' + attempts.join('; ') + ')';
    throw firstError;
  }
}

export function safeService(ctx, name) {
  try {
    if (typeof ctx?.get === 'function') return ctx.get(name);
    return ctx?.[name];
  } catch {
    return undefined;
  }
}

/**
 * Capture the host's live tool-definition names for the activation record.
 *
 * With an agent (P6-0 capture repair), the agent's own scope is inspected:
 * `getAll(agent)` lists the tool definitions reachable from that agent,
 * including preset-scoped tools, without evaluating admission conditions.
 * This is the host tool-registry view, which can omit tools the model still
 * sees (the web, harness, or Computer Use tools). Without an agent the
 * deployment-global view is captured -- the init-time fallback the record
 * always has. `definitions()` is kept only as a legacy fallback for hosts
 * that still expose it. The scope travels with the capture so the doctor can
 * qualify drift instead of treating a structural subset as many per-row
 * findings.
 */
export function captureToolCatalog(ctx, agent = null) {
  const tools = safeService(ctx, 'tools');
  if (!tools) return null;
  const definitions = typeof tools.getAll === 'function'
    ? () => tools.getAll(agent ?? undefined)
    : typeof tools.definitions === 'function'
      ? () => tools.definitions(agent ?? undefined)
      : null;
  if (!definitions) return null;
  try {
    const entries = definitions();
    const names = (Array.isArray(entries) ? entries : [])
      .map((definition) => definition?.name)
      .filter((name) => typeof name === 'string' && name !== '')
      .sort();
    return { capturedAt: new Date().toISOString(), scope: agent ? 'agent' : 'global', names };
  } catch {
    return null;
  }
}

/** The vendor PACT_* mode knobs visible to the bridge process (A6). */
export function vendorModeEnv(env = process.env) {
  const modes = {};
  for (const [key, value] of Object.entries(env ?? {})) {
    if (/^PACT_.*_MODE$/.test(key) && typeof value === 'string') modes[key] = value;
  }
  return modes;
}

/**
 * Resolve the DSH sandbox policy for one execution (P2 F1).
 *
 * Returns `{mode}` on success and `{error}` when the service is absent or the
 * resolution throws; run_code_capability fails closed on every non-mode answer.
 */
export function resolveSandboxPolicy(ctx, exec) {
  const service = safeService(ctx, 'sandboxPolicy');
  if (!service || typeof service.resolve !== 'function') return { error: 'sandboxPolicy unavailable' };
  try {
    const policy = service.resolve({ session: exec?.agent?.session });
    return { mode: policy?.mode };
  } catch (error) {
    return { error: error?.message ?? String(error) };
  }
}

/**
 * Build the activation-record extras (P2 §8).
 *
 * Exported so the caller contract is testable: the four doctor-facing fields
 * (gates, tools, services, vendorModes) must be populated from the live context,
 * not assumed. apply() passes the previous capture as `options.tools` so an
 * unmounted service at plugin load cannot erase a later, richer capture.
 */
export function buildActivationExtras(ctx, settings = {}, options = {}) {
  // The supplied capture wins over this fresh global one: a caller that passed
  // a richer (agent-scoped) capture must not see it erased because the tools
  // service happened to be mounted at record() time. That is the precedence the
  // doc comment above has always promised (P6-0 capture repair).
  const capturedTools = captureToolCatalog(ctx);
  return {
    gates: { ...(settings.gates ?? {}) },
    tools: options.tools ?? capturedTools ?? null,
    // C2 (P6-5): presence probes only. The host owns plugin install/update
    // authority; the bridge records whether the services are mounted so the
    // doctor can report declared-but-not-mounted honestly, and never invokes
    // them (the static no-invocation test pins one safeService probe each and two occurrences).
    services: {
      agentTeams: Boolean(safeService(ctx, 'agentTeams')),
      subagents: Boolean(safeService(ctx, 'subagents')),
      tools: Boolean(safeService(ctx, 'tools')),
      sandboxPolicy: Boolean(safeService(ctx, 'sandboxPolicy')),
      pluginMarket: Boolean(safeService(ctx, 'pluginMarket')),
      pluginManager: Boolean(safeService(ctx, 'pluginManager')),
      // Presence only: the readiness probe reads ctx.forge separately.
      forge: Boolean(safeService(ctx, 'forge')),
    },
    vendorModes: vendorModeEnv(options.env ?? process.env),
    pluginRoot: settings.pluginRoot ?? null,
    python: settings.python,
    playbook: settings.playbook ?? null,
    registrations: options.registration,
  };
}

/**
 * Register the orchestrator persona as a system prompt section.
 *
 * This is the closest DSH analogue of Claude Code's --agent: the persona joins
 * the assembly at order 0, the deployment-persona convention. It is not
 * editable by the user and not loaded from the workspace, because PACT's own
 * threat model depends on the persona being authoritative rather than guidance.
 */
export function registerPersona(ctx, settings, logger) {
  if (!settings.playbook) {
    logger?.info?.('pact-dsh: no playbook configured; the orchestrator persona is not registered');
    return null;
  }
  let playbook;
  try {
    playbook = loadPlaybook(settings.playbook);
  } catch (error) {
    logger?.warn?.(`pact-dsh: cannot read the playbook: ${error?.message ?? error}`);
    return null;
  }
  const systemPrompt = safeService(ctx, 'systemPrompt');
  if (!systemPrompt || typeof systemPrompt.section !== 'function') {
    logger?.warn?.('pact-dsh: system prompt service unavailable; the orchestrator persona is not registered');
    return null;
  }
  const personas = Array.isArray(playbook.personas) ? playbook.personas : [];
  const orchestrator = personas.find((persona) => persona?.name === 'pact-orchestrator');
  if (!orchestrator || typeof orchestrator.body !== 'string') {
    logger?.warn?.('pact-dsh: the playbook has no orchestrator persona');
    return null;
  }
  const notes = typeof playbook.platform_notes === 'string' ? playbook.platform_notes : '';
  const text = [orchestrator.body, notes, DSH_NAMING_NOTES].filter(Boolean).join('\n\n').trim();
  const dispose = systemPrompt.section({ name: 'pact:orchestrator', order: 0, text });
  if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
    ctx.effect(() => dispose);
  }
  logger?.info?.(`pact-dsh: registered the orchestrator persona (${text.length} bytes)`);
  return text;
}

/**
 * Register PACT's commands from the compiled playbook.
 *
 * A DSH command handler returns UI text; it does not talk to the model. The
 * handler therefore injects the command body as a follow-up message, with the
 * user's text substituted for the platform placeholder, and returns a short
 * receipt. Returning the body as the result text instead would show it to the
 * human and leave the agent with nothing to act on.
 */
export function registerCommands(ctx, settings, deps, logger) {
  if (!settings.playbook) {
    logger?.info?.('pact-dsh: no playbook configured; commands are not registered');
    return 0;
  }
  let playbook;
  try {
    playbook = loadPlaybook(settings.playbook);
  } catch (error) {
    logger?.warn?.(`pact-dsh: cannot read the playbook: ${error?.message ?? error}`);
    return 0;
  }
  const service = safeService(ctx, 'commands');
  if (!service || typeof service.register !== 'function') {
    logger?.warn?.('pact-dsh: command service unavailable; commands are not registered');
    return 0;
  }
  const commands = Array.isArray(playbook.commands) ? playbook.commands : [];
  let registered = 0;
  for (const command of commands) {
    if (!command || typeof command.name !== 'string' || typeof command.body !== 'string') continue;
    const hint = typeof command.argument_hint === 'string' ? command.argument_hint.trim() : '';
    const definition = {
      definitionId: 'pact-harness',
      name: command.name,
      description: command.description || command.name,
      ...(hint ? { input: { hint } } : {}),
      handler: async (invocation) => {
        const supplied = String(invocation?.rawInput ?? '').trim();
        const body = command.body.split('{arguments}').join(supplied);
        invocation?.agent?.followup?.(deps.makeMessage(body));
        return { kind: 'success', text: `PACT ${command.name} delivered` };
      },
    };
    const dispose = service.register(definition);
    if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
      ctx.effect(() => dispose);
    }
    registered += 1;
  }
  logger?.info?.(`pact-dsh: registered ${registered} commands`);
  return registered;
}

/**
 * Register pact_agent: delegation that takes a PACT persona name.
 *
 * DSH's own subagent tool has no type parameter, so PACT's instruction
 * Agent(subagent_type="pact-architect", name="architect") cannot be followed
 * literally. This tool accepts that shape, resolves the persona name into a
 * child label, and starts an activation through the subagent service. The child
 * then receives its persona from the agent/created injection, matched by name.
 *
 * It is registered only when both services exist, and the tool DSL is loaded
 * dynamically so a profile without dsh-tools degrades to a log line rather than
 * a failed activation.
 */
const PACT_AGENT_ALLOWED_KEYS = new Set(['subagent_type', 'prompt', 'name', 'description']);
const PACT_AGENT_MAX_REFLECTED_KEYS = 8;
const PACT_AGENT_MAX_REFLECTED_KEY_CHARS = 64;

function sanitizeReflectedKey(key) {
  const cleaned = String(key)
    .replace(/\x1b\[[0-?]*[ -/]*[@-~]?/g, '')
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?/g, '')
    .replace(/\x1b[PX^_][^\x1b]*(?:\x1b\\)?/g, '')
    .replace(/\x1b.?/g, '')
    .replace(/[\x00-\x1f\x7f-\x9f\u061c\u200b\u200e\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff]/g, '')
    .trim();
  if (!cleaned) return '<empty>';
  const wellFormed = cleaned.replace(
    /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g,
    '\uFFFD',
  );
  const chars = Array.from(wellFormed);
  if (chars.length > PACT_AGENT_MAX_REFLECTED_KEY_CHARS) {
    return chars.slice(0, PACT_AGENT_MAX_REFLECTED_KEY_CHARS - 3).join('') + '...';
  }
  return wellFormed;
}

export async function registerPactAgent(ctx, settings, logger, deps = {}) {
  const tools = safeService(ctx, 'tools');
  const subagents = safeService(ctx, 'subagents');
  if (
    !tools ||
    typeof tools.register !== 'function' ||
    !subagents ||
    typeof subagents.startActivation !== 'function'
  ) {
    logger?.info?.('pact-dsh: tools or subagents service unavailable; pact_agent is not registered');
    return 0;
  }
  const provider = settings.subagentProvider ?? 'spawn';
  // Build the ToolDefinition directly instead of importing the tool DSL: that
  // package is not a guaranteed dependency of a global DSH install, and a linked
  // adapter cannot see the host node_modules. Relying on it made pact_agent
  // vanish on CI while it worked from the app bundle.
  const definition = {
    name: 'pact_agent',
    description:
      'Delegate to a PACT specialist. Use this when PACT instructions say ' +
      'Agent(subagent_type=<persona>, name=<short>, prompt=<task>). The child ' +
      'receives that persona automatically.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        subagent_type: {
          type: 'string',
          description: 'PACT persona name, for example pact-architect.',
        },
        prompt: {
          type: 'string',
          description: 'The complete task for the specialist.',
        },
        name: {
          type: 'string',
          description: 'Short child name; defaults to the persona without its pact- prefix.',
        },
        description: {
          type: 'string',
          description: 'Short description for display.',
        },
      },
      required: ['subagent_type', 'prompt'],
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          name: { type: 'string' },
          child_id: { type: 'string' },
        },
        required: ['name', 'child_id'],
      },
      render: (args, value) => [
        { type: 'text', text: 'started ' + String(value && value.name ? value.name : '') },
      ],
    },
    isConcurrencySafe: () => false,
    timeoutMs: settings.timeoutMs,
    execute: async (args, exec) => {
      if (args !== undefined && args !== null) {
        if (typeof args !== 'object' || Array.isArray(args)) {
          throw new Error('pact_agent: arguments must be a plain object');
        }
        const proto = Object.getPrototypeOf(args);
        if (proto !== Object.prototype && proto !== null) {
          throw new Error('pact_agent: arguments must be a plain object');
        }
      }
      if (args) {
        const disallowed = Object.keys(args)
          .filter((key) => !PACT_AGENT_ALLOWED_KEYS.has(key))
          .sort();
        if (disallowed.length > 0) {
          const suffix = disallowed.includes('run_in_background')
            ? '; omit run_in_background on DSH'
            : '';
          const shown = disallowed
            .slice(0, PACT_AGENT_MAX_REFLECTED_KEYS)
            .map(sanitizeReflectedKey);
          const overflow = disallowed.length > PACT_AGENT_MAX_REFLECTED_KEYS
            ? `, ... (+${disallowed.length - PACT_AGENT_MAX_REFLECTED_KEYS} more)`
            : '';
          throw new Error(
            'pact_agent does not accept unknown parameter(s): ' +
            shown.join(', ') +
            overflow +
            suffix,
          );
        }
      }
      const persona = String(args && args.subagent_type ? args.subagent_type : '').trim();
      if (!persona) throw new Error('pact_agent: subagent_type is required');
      if (!exec || !exec.agent) throw new Error('pact_agent: no calling agent to parent the child');
      const label = String((args && args.name) || persona.replace(/^pact-/, '') || 'specialist').slice(0, 32);
      // P4/G-10 delta: record the persona under the child's label before the
      // spawn (agent/created may fire first), then also under its session id.
      rememberChildPersona(deps, label, persona);
      // P4/G-14: provision the specialist's compat-#4 memory before the child
      // starts, so the address its agent/created injection names already exists.
      provisionMemoryFor(deps, logger, persona);
      const activation = await subagents.startActivation({
        provider,
        label,
        name: label,
        prompt: [{ type: 'text', text: String((args && args.prompt) || '') }],
        parent: exec.agent,
        signal: exec.signal,
        delivery: 'parent',
      });
      try {
        // The mirror is optional; a caller that omitted the state root must not
        // make it relative to whatever directory the process was started in.
        if (!settings.stateRoot) {
          logger?.warn?.('pact-dsh: no state root configured; the specialist team mirror was not written');
        } else {
          const parentSession = events.sessionIdOf(exec.agent);
          team.recordMember(settings.stateRoot, {
            teamName: events.teamNameForSession(parentSession),
            sessionId: parentSession,
            cwd: events.cwdOf(exec.agent),
            name: label,
            agentType: persona,
          });
        }
      } catch (error) {
        logger?.warn?.(
          'pact-dsh: could not mirror the spawned specialist: ' + (error?.message ?? error),
        );
      }
      if (activation && activation.childId) {
        rememberChildPersona(
          deps,
          events.sanitizeId(events.stripSessionPrefix(activation.childId)),
          persona,
        );
      }
      return {
        name: String(activation && activation.name ? activation.name : label),
        child_id: String(activation && activation.childId ? activation.childId : ''),
      };
    },
  };
  const dispose = tools.register(definition);
  if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
    ctx.effect(() => dispose);
  }
  logger?.info?.('pact-dsh: registered pact_agent (provider ' + provider + ')');
  return 1;
}

/** Remove a leading YAML frontmatter block from a skill body. */
export function stripFrontmatter(text) {
  if (typeof text !== 'string') return '';
  if (!text.startsWith('---\n')) return text;
  const closing = text.indexOf('\n---\n', 4);
  if (closing === -1) return text;
  return text.slice(closing + 5);
}

/**
 * Find the specialist persona for an agent name.
 *
 * DSH names a child agent with the short label the caller supplied ("architect"),
 * while PACT's personas are named "pact-architect". Matching on the prefixed
 * form first and then the bare form covers both spellings without guessing.
 */
export function findPersona(playbook, name) {
  const personas = Array.isArray(playbook?.personas) ? playbook.personas : [];
  if (!name) return undefined;
  const forms = new Set([name, `pact-${name}`, String(name).replace(/^pact-/, '')]);
  for (const form of forms) {
    const found = personas.find(
      (persona) => persona?.name === form || persona?.name === `pact-${form}`,
    );
    if (found) return found;
  }
  return undefined;
}

/**
 * Register PACT's skills over the vendored tree.
 *
 * Zero-copy: each skill is read from the path the compiler recorded, so a
 * skill edit is visible on the next load without reinstalling anything. The
 * provider ranks below project skills so a repository can override one, and
 * carries its directory as a resource base so relative references resolve.
 */
export function registerSkills(ctx, settings, logger) {
  if (!settings.playbook) {
    logger?.info?.('pact-dsh: no playbook configured; skills are not registered');
    return 0;
  }
  let playbook;
  try {
    playbook = loadPlaybook(settings.playbook);
  } catch (error) {
    logger?.warn?.(`pact-dsh: cannot read the playbook: ${error?.message ?? error}`);
    return 0;
  }
  const service = safeService(ctx, 'skills');
  if (!service || typeof service.registerProvider !== 'function') {
    logger?.warn?.('pact-dsh: skill service unavailable; skills are not registered');
    return 0;
  }
  const skills = (Array.isArray(playbook.skills) ? playbook.skills : []).filter(
    (skill) => skill && typeof skill.name === 'string' && typeof skill.path === 'string',
  );
  const commands = (Array.isArray(playbook.commands) ? playbook.commands : []).filter(
    (command) => command && typeof command.name === 'string' && typeof command.body === 'string',
  );
  if (!skills.length && !commands.length) {
    logger?.info?.('pact-dsh: the playbook has no skills or commands');
    return 0;
  }
  const commandRoot = settings.playbook ? path.dirname(settings.playbook) : process.cwd();
  const commandBodies = new Map(commands.map((command) => [command.name, command.body]));
  const provider = {
    name: 'pact',
    async list() {
      // Command bodies are registered as skills too. PACT's persona opens with
      // Skill(PACT:bootstrap), whose namespaced spelling DSH cannot represent;
      // the un-namespaced command name is the resolvable form, and the playbook
      // platform notes teach the mapping.
      return [
        ...skills.map((skill) => ({
          name: skill.name,
          description: skill.description ?? skill.name,
          path: skill.path,
          invocation: { modelInvocable: true, userInvocable: true },
          source: 'custom',
          provider: 'pact',
          rank: 300,
          locator: { path: skill.path },
          resourceBase: { kind: 'directory', path: skill.path },
        })),
        ...commands.map((command) => ({
          name: command.name,
          description: command.description ?? command.name,
          path: commandRoot,
          invocation: { modelInvocable: true, userInvocable: true },
          source: 'custom',
          provider: 'pact',
          rank: 300,
          locator: { kind: 'pact-command', name: command.name },
          resourceBase: { kind: 'directory', path: commandRoot },
        })),
      ];
    },
    async get(candidate) {
      if (candidate?.locator?.kind === 'pact-command') {
        const body = commandBodies.get(String(candidate.name));
        if (typeof body !== 'string') return undefined;
        return {
          name: candidate.name,
          description: candidate.description,
          path: commandRoot,
          invocation: candidate.invocation,
          source: candidate.source,
          provider: 'pact',
          resourceBase: candidate.resourceBase,
          content: stripFrontmatter(body),
        };
      }
      const directory = candidate?.locator?.path ?? candidate?.path;
      if (typeof directory !== 'string') return undefined;
      const raw = readFileSync(path.join(directory, 'SKILL.md'), 'utf8');
      return {
        name: candidate.name,
        description: candidate.description,
        path: candidate.path,
        invocation: candidate.invocation,
        source: candidate.source,
        provider: 'pact',
        resourceBase: candidate.resourceBase,
        content: stripFrontmatter(raw),
      };
    },
  };
  const dispose = service.registerProvider(() => provider);
  if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
    ctx.effect(() => dispose);
  }
  logger?.info?.(
    'pact-dsh: registered ' + skills.length + ' skills and ' + commands.length + ' command bodies',
  );
  return skills.length + commands.length;
}

/** Write a startup record so a boot can be proven without a model. */
export function recordActivation(settings, extra = {}) {
  const root = settings.stateRoot ?? path.join(os.homedir(), '.pact');
  const record = {
    schemaVersion: 1,
    activatedAt: new Date().toISOString(),
    pid: process.pid,
    mode: settings.mode,
    enforceGates: [...settings.enforceGates],
    ...extra,
  };
  // The adapter-owned socket parent lives in this directory and must already be
  // private when HarnessWorker validates it. Create it privately on first use
  // (and publish the record atomically 0600); never repair a pre-existing broad,
  // foreign or symlinked directory here -- strict validation refuses those.
  writeStateFileAtomic(
    String(root),
    ['pact-harness', 'dsh-activation.json'],
    JSON.stringify(record, null, 2),
    { strictExisting: true },
  );
  return record;
}

/**
 * Build the activation-record closure apply() installs on deps.recordActivation.
 *
 * Exported so tests drive the exact production closure: it folds the live
 * context into the extras, writes each capture back into deps.activation, and
 * logs rather than throws when the record cannot be written. The caller owns
 * the initial record() call and any later refreshes.
 */
export function createActivationRecorder(ctx, settings, deps, options = {}) {
  const { registration, logger } = options;
  const activationExtra = () => {
    const extras = buildActivationExtras(ctx, settings, {
      registration,
      env: process.env,
      tools: deps.activation?.tools,
    });
    if (extras.tools) deps.activation = { ...(deps.activation ?? {}), tools: extras.tools };
    return extras;
  };
  return () => {
    try {
      recordActivation(settings, activationExtra());
    } catch (error) {
      logger?.warn?.('pact-dsh: could not update the activation record: ' + (error?.message ?? error));
    }
  };
}

/**
 * Give the host process the state root PACT's hooks resolve.
 *
 * Hook children already receive CLAUDE_CONFIG_DIR from the worker, but an agent's
 * own bash child inherits the host process environment, where the variable is
 * absent — so the harvest (and every other agent-run PACT command) resolves no
 * session directory (G-30). Exporting the same root at bridge init makes both
 * kinds of child agree. DSH's subprocess layer scrubs only credential-shaped
 * names, so this variable survives into a bash child.
 *
 * The caller passes the env object so tests can use a copy. An explicit value is
 * never overwritten: the operator's CLAUDE_CONFIG_DIR is authoritative, and a
 * mismatch is logged loudly rather than silently corrected.
 */
export function exportHarvestRoot(settings = {}, env = process.env, logger) {
  if (!env || typeof env !== 'object') return { set: false, value: undefined };
  const stateRoot = String(settings?.stateRoot ?? '').trim();
  if (!stateRoot) {
    logger?.warn?.('pact-dsh: no state root to export as CLAUDE_CONFIG_DIR');
    return { set: false, value: env.CLAUDE_CONFIG_DIR };
  }
  const existing = env.CLAUDE_CONFIG_DIR;
  if (existing) {
    if (String(existing) !== stateRoot) {
      logger?.warn?.(
        'pact-dsh: CLAUDE_CONFIG_DIR is ' + String(existing) + ', not the harness state root ' + stateRoot + '; leaving it alone',
      );
    }
    return { set: false, value: existing };
  }
  env.CLAUDE_CONFIG_DIR = stateRoot;
  logger?.info?.('pact-dsh: exported CLAUDE_CONFIG_DIR=' + stateRoot);
  return { set: true, value: stateRoot };
}

/**
 * Give the host process the lead session id PACT's watcher gate looks for.
 *
 * Hook children already receive CLAUDE_CODE_SESSION_ID from the worker, but an
 * agent's own bash child inherits the host process environment, where the
 * variable is absent. `pact_wait` names its watcher lock from that variable
 * (`wait-<session>-<digest>.lock`), and `wait_filler_gate` scans for a lock
 * under the lead frame's canonical `session_id`; without the variable the
 * watcher writes `wait-<digest>.lock`, which the gate never opens, so END-W
 * cannot fire (D-06 / C2).
 *
 * The value is the canonical id the hook frames carry -- the DSH
 * `session-<uuid>` spelling stripped and sanitised exactly as
 * `events.sessionIdOf()` does -- never the raw host id. The caller passes the
 * env object so tests can use a copy. An explicit value is never overwritten:
 * an operator- or host-provided value is authoritative, and a mismatch is
 * logged loudly rather than silently corrected.
 */
export function exportSessionIdentity(leadSessionId, env = process.env, logger) {
  if (!env || typeof env !== 'object') return { set: false, value: undefined };
  const existing = env.CLAUDE_CODE_SESSION_ID;
  const raw = typeof leadSessionId === 'string' ? leadSessionId.trim() : '';
  const canonical = raw ? events.sanitizeId(events.stripSessionPrefix(raw), '') : '';
  if (!canonical) {
    logger?.warn?.('pact-dsh: no lead session id to export as CLAUDE_CODE_SESSION_ID');
    return { set: false, value: existing };
  }
  if (existing) {
    if (String(existing) !== canonical) {
      logger?.warn?.(
        'pact-dsh: CLAUDE_CODE_SESSION_ID is ' + String(existing) + ', not the lead session id ' + canonical + '; leaving it alone',
      );
    }
    return { set: false, value: existing };
  }
  env.CLAUDE_CODE_SESSION_ID = canonical;
  logger?.info?.('pact-dsh: exported CLAUDE_CODE_SESSION_ID=' + canonical);
  return { set: true, value: canonical };
}

/** True when metadata carries a non-empty handoff object (the emitter's input). */
function hasHandoff(metadata) {
  const handoff = metadata?.handoff;
  return Boolean(
    handoff && typeof handoff === 'object' && !Array.isArray(handoff) && Object.keys(handoff).length,
  );
}

/** Deterministic JSON, so a key-order change is not mistaken for a content change. */
function canonicalJson(value) {
  if (Array.isArray(value)) return '[' + value.map(canonicalJson).join(',') + ']';
  if (value && typeof value === 'object') {
    return (
      '{' +
      Object.keys(value)
        .sort()
        .map((key) => JSON.stringify(key) + ':' + canonicalJson(value[key]))
        .join(',') +
      '}'
    );
  }
  return JSON.stringify(value ?? null);
}

/** True when the task's handoff is present and its content actually changed. */
function handoffChanged(before, after) {
  if (!hasHandoff(after)) return false;
  return canonicalJson(before?.handoff ?? null) !== canonicalJson(after.handoff);
}

/** Serialised metadata size, saturating to Infinity when it cannot be measured. */
const MAX_METADATA_BYTES = 1024 * 1024;
function metadataSize(metadata) {
  try {
    return Buffer.byteLength(JSON.stringify(metadata), 'utf8');
  } catch {
    return Number.POSITIVE_INFINITY;
  }
}

/**
 * Ask the harness to run the TaskCompleted hooks; never throws.
 *
 * The event is built from the mirrored task (so it carries the owner and
 * revision the ledger just wrote) and the LEAD session (the journal the harvest
 * reads). A missing session or a harness failure is logged, not thrown: the
 * bridge must never fail the host tool call that completed the task.
 *
 * G-50: when the task carries a handoff (the emitter would emit for it), the
 * dispatch is verified against that lead journal and a suppressed emit is
 * retried once behind the persisted-context guard; see lib/handoff.js.
 */
async function dispatchTaskCompleted({ deps, settings, task, session, teamName, actorName }) {
  try {
    if (!session) {
      deps?.logger?.warn?.('pact-dsh: task.completed has no lead session; not dispatched');
      return;
    }
    const owner = tasks.ownerNameOf(task) || String(actorName ?? '');
    const shaped = { ...task, owner };
    const event = events.taskEvent(shaped, session, teamName);
    if (hasHandoff(task?.metadata)) {
      // G-50: a completion that should emit a HANDOFF is verified against the
      // lead session journal, and a suppressed emit is retried exactly once
      // behind the persisted-context guard. Non-handoff completions keep the
      // plain dispatch: the emitter suppresses them by design, so verifying
      // them would manufacture a declared failure on every task.
      return await handoff.dispatchVerified({
        dispatch: (payload) => ask(deps, settings, payload),
        stateRoot: settings.stateRoot,
        event,
        taskId: event.task.id,
        logger: deps?.logger,
      });
    }
    await ask(deps, settings, event);
    return undefined;
  } catch (error) {
    deps?.logger?.warn?.('pact-dsh: could not dispatch task.completed: ' + (error?.message ?? error));
    return undefined;
  }
}

/**
 * Mirror the task revision a team_task_* tool call just returned.
 *
 * This is the self-healing duplicate of the session/event listener, not a second
 * emission path: the mirrored file is the ledger, so this path dispatches only
 * when the listener did not already claim the transition (the file still shows
 * a pre-completed status). A failure here logs and returns; the host tool call
 * that succeeded must not fail because the mirror did.
 */
function mirrorToolTaskResult({ ctx, settings, deps, exec, result }) {
  try {
    const native = String(exec?.name ?? '');
    if (native !== 'team_task_create' && native !== 'team_task_update') return;
    if (result?.isError) return;
    const value = result?.value;
    if (!value || typeof value !== 'object' || typeof value.id !== 'string' || !value.status) return;
    const agent = exec?.agent;
    const subagents = safeService(ctx, 'subagents');
    let root = agent;
    if (subagents && typeof subagents.rootOf === 'function') {
      try {
        root = subagents.rootOf(agent) ?? agent;
      } catch {
        root = agent;
      }
    } else if (events.roleOf(ctx, agent) !== 'lead') {
      deps?.logger?.warn?.('pact-dsh: cannot resolve the task team for ' + native + '; the mirror was not written');
      return;
    }
    const teamName = events.teamNameForSession(events.sessionIdOf(root));
    const claim = tasks.claimCompletion(settings.stateRoot, teamName, value, deps?.logger);
    if (!claim?.transitioned) return;
    const session = root?.session ?? agent?.session ?? null;
    void dispatchTaskCompleted({ deps, settings, task: claim.task, session, teamName, actorName: claim.task?.owner });
  } catch (error) {
    deps?.logger?.warn?.('pact-dsh: could not mirror a task tool result: ' + (error?.message ?? error));
  }
}

/**
 * Reconcile the task mirror for tasks that predate this bridge version.
 *
 * Two jobs at lead activation. First, a board task created before the mirror
 * existed has no file; write it, preserving any metadata already mirrored.
 * Second, a task whose mirror already says completed with a handoff has a
 * dispatch that may never have landed: the mirror claim is followed by a
 * fire-and-forget evaluate, so a worker rejection or a process death before the
 * emitter appended leaves no other re-dispatch path (the tool path reads
 * prior=completed and skips). Re-dispatching is duplicate-safe: the vendored
 * emitter's content-keyed marker suppresses an identical HANDOFF, and a revised
 * handoff is supposed to re-emit.
 *
 * The re-dispatches are COLLECTED, not fired here. The caller fires them after
 * the session.start evaluation: the vendored emitter's #917 writability gate
 * suppresses (without retry) when the session context file does not exist yet,
 * and the first adoption of a persisted session is exactly the case where
 * session_init has not run before this point (G-34).
 */
function backfillTaskMirror({ ctx, settings, agent, teamName, logger }) {
  const pending = [];
  try {
    const board = safeService(ctx, 'agentTeams');
    if (!board || typeof board.listTasks !== 'function') return pending;
    const list = board.listTasks(agent);
    for (const task of Array.isArray(list) ? list : []) {
      if (!task || !task.id) continue;
      if (task.status === 'deleted') {
        tasks.removeTaskFile(settings.stateRoot, teamName, task.id);
        continue;
      }
      const claim = tasks.claimCompletion(settings.stateRoot, teamName, task, logger);
      if (claim?.task?.status === 'completed' && hasHandoff(claim.task.metadata)) {
        pending.push({
          task: claim.task,
          session: agent?.session ?? null,
          teamName,
          actorName: claim.task.owner,
        });
      }
    }
  } catch (error) {
    logger?.warn?.('pact-dsh: could not backfill the task mirror: ' + (error?.message ?? error));
  }
  return pending;
}

/**
 * G-51: reconcile a recent disposed session at adoption.
 *
 * Headless DSH delivers SessionEnd at most once, so a disposed session can be
 * left without its session_end event. Adoption is the reliable point to notice
 * and repair that: lib/reconcile.js scans the project's recent sibling sessions,
 * skips live or unreadable ones with a stable report, and writes one
 * synthesized session_end per disposed session (source=reconciled,
 * synthesized=true, reason=disposed-without-session_end), idempotent via an
 * O_EXCL marker. Fire-and-forget: a reconciliation failure must never fail the
 * session it runs on, so this wrapper never throws.
 */
function reconcileAdoptionSessions({ deps, settings, agent }) {
  try {
    return reconciliation.reconcileSessions({
      stateRoot: settings.stateRoot,
      projectDir: agent?.session?.header?.cwd,
      currentSessionId: events.sessionIdOf(agent),
      python: settings.python,
      pluginRoot: settings.pluginRoot,
      logger: deps?.logger,
    });
  } catch (error) {
    deps?.logger?.warn?.(
      'pact-dsh: session_end reconciliation failed: ' + (error?.message ?? error),
    );
    return null;
  }
}

/**
 * G-69: synthesize a missing session_start at adoption.
 *
 * The vendor writes session_start on the normal lead path (#877); a lost or
 * skipped SessionStart write on the adoption leaves the journal's last
 * lifecycle event a close. Adoption is the reliable repair point (mirroring
 * G-51): the current
 * session's journal is checked after the session.start hook has had its chance,
 * and a close-ending journal gains one synthesized start (source=adopted,
 * synthesized=true) through the vendored journal CLI. The write is a bounded
 * synchronous spawn (30 s timeout), so a slow write can delay this adoption by
 * up to that bound; the wrapper never throws, so a reconciliation failure
 * cannot fail the session it runs on.
 */
function reconcileAdoptionStart({ deps, settings, agent }) {
  try {
    return reconciliation.reconcileAdoptedStart({
      stateRoot: settings.stateRoot,
      projectDir: agent?.session?.header?.cwd,
      currentSessionId: events.sessionIdOf(agent),
      python: settings.python,
      pluginRoot: settings.pluginRoot,
      logger: deps?.logger,
    });
  } catch (error) {
    deps?.logger?.warn?.(
      'pact-dsh: adoption session_start reconciliation failed: ' +
        (error?.message ?? error),
    );
    return null;
  }
}

/** The bridge's dependency surface, injectable so it can be tested. */
export function dependenciesFor(ctx, worker) {
  const logger = ctx?.logger ?? {};
  return {
    logger,
    worker,
    evaluate: (event) => worker.evaluate(event),
    // DSH's inbox rejects two pending messages that share an id, and an
    // un-identified message is id `undefined` -- injecting two at once (which
    // session start does) trips that invariant. Every injection gets its own
    // identity.
    makeMessage: (text) => ({
      id: randomUUID(),
      role: 'user',
      content: [{ type: 'text', text }],
      source: { kind: 'pact-dsh' },
    }),
  };
}

/** Ask the harness, converting an infrastructure failure into a policy answer. */
function adapterEnvelopeMeta(event) {
  const kind = typeof event?.kind === 'string' && event.kind.trim() ? event.kind.trim() : 'unknown';
  return { hook: 'pact-dsh', event: kind.slice(0, 64), adapter: 'dsh' };
}

function adapterEmptyEnvelope(event) {
  return { v: 1, directives: [], meta: adapterEnvelopeMeta(event) };
}

async function ask(deps, settings, event, options = {}) {
  let raw;
  try {
    raw = await deps.evaluate(event);
  } catch (error) {
    const message = `PACT harness unavailable: ${error?.message ?? error}`;
    deps.logger?.warn?.(`pact-dsh: ${message}`);
    // P5 fail direction: if any gate is effectively enforcing, an unreachable
    // harness must deny. Testing only the global mode would silently allow a
    // single per-gate `enforce` entry under a global shadow.
    if (decisions.anyGateEnforced(settings)) {
      return {
        v: 1,
        meta: adapterEnvelopeMeta(event),
        directives: [{ kind: 'deny', reason: message, rule: 'pact-harness' }],
      };
    }
    return {
      v: 1,
      meta: adapterEnvelopeMeta(event),
      directives: [{ kind: 'notify', level: 'warning', text: message }],
    };
  }
  // Cold#4: the protocol boundary is the single gate for every consumer. A
  // response that is not a complete, strictly valid v1/v2 envelope contributes
  // no directives at all -- no embedded deny/ask/block is enforced, no text is
  // rendered or injected, and no block is used to steer.
  const checked = decisions.validateEnvelope(raw);
  if (!checked.ok) {
    const detail = decisions.boundAdvisoryText(checked.reason ?? 'invalid envelope', 512);
    const reason = 'ENVELOPE_REJECTED: the harness returned an invalid protocol envelope ('
      + detail + '); no embedded directive was trusted.';
    // Report the action actually taken: a prevent-gate denies only while some
    // gate is effectively enforcing; shadow/off and observe-only consumers
    // reject the untrusted response without enforcing or rendering it.
    const failClosed = options.failClosed === true && decisions.anyGateEnforced(settings);
    deps.logger?.warn?.('pact-dsh: ENVELOPE_REJECTED ' + JSON.stringify({
      code: 'ENVELOPE_REJECTED',
      event: adapterEnvelopeMeta(event).event,
      boundary: options.boundary ?? 'ask',
      reason: detail,
      embeddedDirectivesIgnored: true,
      failClosed,
    }));
    // Prevent-before-doing gates (tool execution and prompt admission) deny
    // with an adapter-authored reason while enforcement is active. Observe /
    // post-hoc gates receive an empty valid envelope: nothing is rendered or
    // steered from the rejected response.
    if (failClosed) {
      return {
        v: 1,
        meta: adapterEnvelopeMeta(event),
        directives: [{ kind: 'deny', reason, rule: 'pact-harness' }],
      };
    }
    return adapterEmptyEnvelope(event);
  }
  return raw;
}

/**
 * A17/A18 project-memory ownership guard for the lead's startup/resume path.
 *
 * The pinned SessionStart hook writes the managed block in CLAUDE.md. That is
 * only safe when the block belongs to this session, is unowned, or its owner is
 * provably gone. Before any ownership-mutating hook call we resolve the target
 * through the pinned Python resolver, verify it through the guard, and take the
 * cross-process lock. With a live or unverifiable foreign owner we still let
 * the pinned hook create this session's own artifacts, then restore the foreign
 * owner's exact block into the latest host document and rewrite a coherent
 * drift baseline. No step here invents a target path or a baseline digest.
 */
let projectMemoryGuardModulePromise = null;

async function loadProjectMemoryGuard(deps) {
  if (deps?.projectMemoryGuard) return deps.projectMemoryGuard;
  if (!projectMemoryGuardModulePromise) {
    projectMemoryGuardModulePromise = import('./lib/project-memory-guard.js').catch((error) => {
      projectMemoryGuardModulePromise = null;
      throw error;
    });
  }
  return projectMemoryGuardModulePromise;
}

function guardUnavailableError(code, reason, lockDiagnostic = null) {
  const error = new Error(String(reason ?? code));
  error.pactGuardCode = String(code || 'project_memory_guard_unavailable');
  if (lockDiagnostic) error.pactLockDiagnostic = lockDiagnostic;
  return error;
}

// O2: translate only the guard's bounded reclaim-guard diagnostic. Missing,
// malformed, or differently-kinded diagnostics are not invented here; the
// original fail-closed LOCK_TIMEOUT/reason still propagates in all cases.
function reclaimGuardLockDiagnostic(acquired) {
  if (!acquired || acquired.ok !== false || acquired.code !== 'LOCK_TIMEOUT' || acquired.reason !== 'stale_reclaim_in_progress') return null;
  const source = acquired.diagnostic;
  if (!source || typeof source !== 'object' || Array.isArray(source) || source.kind !== 'reclaim_guard_present' || source.automaticRecovery !== false) return null;
  const lockPath = boundedGuardField(source.lockPath, 1024);
  const guardPath = boundedGuardField(source.guardPath, 1024);
  const operatorAction = boundedGuardField(source.operatorAction, 128);
  const manualRecovery = boundedGuardField(source.manualRecovery, 1400);
  if (!lockPath || !guardPath || operatorAction !== 'verify_no_active_reclaimer_then_remove_leftover_reclaim_guard' || !manualRecovery) return null;
  return { kind: 'reclaim_guard_present', lockPath, guardPath, automaticRecovery: false, operatorAction, manualRecovery };
}

function boundedGuardField(value, max = 512) {
  return decisions.boundAdvisoryText(value ?? '', max).replace(/\s+/g, ' ').trim();
}

function structuredGuardWarning(logger, line, payload) {
  try {
    logger?.warn?.(line + ' ' + JSON.stringify(payload));
  } catch {
    // Logging must never turn a handled ownership failure into a thrown one.
  }
}

function appendEnvelopeNotice(envelope, notice) {
  const base = envelope && typeof envelope === 'object' && !Array.isArray(envelope) ? envelope : {};
  const directives = Array.isArray(base.directives) ? base.directives.slice() : [];
  directives.push(notice);
  return { ...base, directives };
}

function fsyncDirectorySync(directory) {
  let fd = null;
  try {
    fd = fs.openSync(directory, fs.constants.O_RDONLY);
    fs.fsyncSync(fd);
  } finally {
    if (fd !== null) fs.closeSync(fd);
  }
}

/** Atomic same-directory replace: private temp inode, exact mode, fsync, rename, verify. */
function atomicReplaceVerifiedSync(filePath, content, mode, verify) {
  const directory = path.dirname(filePath);
  const tempPath = path.join(
    directory,
    '.' + path.basename(filePath) + '.pact-' + process.pid + '-' + randomUUID() + '.tmp',
  );
  let fd = null;
  let tempExists = false;
  try {
    const flags = fs.constants.O_WRONLY | fs.constants.O_CREAT | fs.constants.O_EXCL
      | (fs.constants.O_NOFOLLOW ?? 0);
    fd = fs.openSync(tempPath, flags, mode);
    tempExists = true;
    fs.writeFileSync(fd, content, 'utf8');
    fs.fchmodSync(fd, mode);
    fs.fsyncSync(fd);
    fs.closeSync(fd);
    fd = null;
    fs.renameSync(tempPath, filePath);
    tempExists = false;
    fsyncDirectorySync(directory);
    verify?.(fs);
  } finally {
    if (fd !== null) {
      try { fs.closeSync(fd); } catch { /* fd already unusable */ }
    }
    if (tempExists) {
      try { fs.unlinkSync(tempPath); } catch { /* best-effort temp cleanup */ }
    }
  }
}

async function guardedLeadSessionStart({ ctx, settings, deps, payload, event }) {
  const logger = deps?.logger;
  let lock = null;
  let stage = 'preflight';
  let teamName = null;
  let sessionId = null;
  let targetPath = null;
  const releaseLock = () => {
    if (!lock) return;
    try { lock.release?.(); } catch (error) {
      structuredGuardWarning(logger, 'pact-dsh: project memory lock release failed', {
        code: 'PROJECT_MEMORY_LOCK_RELEASE_FAILED',
        reason: boundedGuardField(error?.message ?? String(error)),
      });
    }
    lock = null;
  };
  try {
    const stateRoot = typeof settings?.stateRoot === 'string' ? settings.stateRoot.trim() : '';
    if (!stateRoot) throw guardUnavailableError('state_root_unavailable', 'state root is not configured');
    const rawSessionId = payload?.agent?.session?.id ?? payload?.agent?.sessionId;
    if (typeof rawSessionId !== 'string' || !rawSessionId.trim()) {
      throw guardUnavailableError('session_id_unverified', 'agent carries no verified session id');
    }
    sessionId = events.sessionIdOf(payload.agent);
    teamName = events.teamNameForSession(sessionId);
    const rawCwd = payload?.agent?.session?.header?.cwd ?? payload?.agent?.cwd;
    if (typeof rawCwd !== 'string' || !rawCwd.trim()) {
      throw guardUnavailableError('project_directory_unavailable', 'agent carries no reported working directory');
    }
    const projectDir = rawCwd;
    const worker = deps?.worker;
    const resolverFn = worker && typeof worker.resolveProjectMemory === 'function'
      ? worker.resolveProjectMemory
      : typeof deps?.resolveProjectMemory === 'function' ? deps.resolveProjectMemory : null;
    if (!resolverFn) throw guardUnavailableError('resolver_unavailable', 'no pinned project-memory resolver is connected');
    let rpc;
    try {
      rpc = await resolverFn.call(worker ?? deps, {
        cwd: projectDir,
        projectDir,
        sessionId,
        stateRoot,
        teamName,
      });
    } catch (error) {
      throw guardUnavailableError('resolver_failed', error?.message ?? String(error));
    }
    if (!rpc || typeof rpc !== 'object' || Array.isArray(rpc)) {
      throw guardUnavailableError('resolver_mismatch', 'resolver returned no structured target');
    }
    if (rpc.status === 'error' || rpc.ok === false) {
      throw guardUnavailableError(
        rpc.code || rpc.error || 'resolver_unavailable',
        rpc.message || rpc.error || rpc.code || 'resolver refused the target',
      );
    }
    if (rpc.status !== 'ok' || rpc.ok !== true || (rpc.type && rpc.type !== 'resolve_project_memory')
      || !rpc.target || typeof rpc.target !== 'object'
      || typeof rpc.target.path !== 'string' || typeof rpc.target.canonicalProjectRoot !== 'string'
      || typeof rpc.baselinePath !== 'string' || !path.isAbsolute(rpc.baselinePath)) {
      throw guardUnavailableError('resolver_mismatch', 'resolver response lacks complete pinned target provenance');
    }
    let guard;
    try { guard = await loadProjectMemoryGuard(deps); } catch (error) {
      throw guardUnavailableError('guard_unavailable', error?.message ?? String(error));
    }
    const requiredGuardFns = [
      'ensureSafeTarget', 'acquireOwnershipLock', 'parseManagedOwnership',
      'verifyLiveForeignOwner', 'mergeOwnership', 'readBaseline',
    ];
    if (!guard || requiredGuardFns.some((name) => typeof guard[name] !== 'function')) {
      throw guardUnavailableError('guard_unavailable', 'project-memory guard module is incomplete');
    }
    let targetCheck;
    try {
      targetCheck = guard.ensureSafeTarget({
        target: rpc.target,
        resolverSource: rpc.resolverSource,
        trustedCwd: rawCwd,
        projectDir,
        stateRoot,
        homeDir: deps?.home ?? os.homedir(),
        expectedBaselinePath: rpc.baselinePath,
      });
    } catch (error) {
      throw guardUnavailableError('target_validation_failed', error?.message ?? String(error));
    }
    if (!targetCheck || targetCheck.ok !== true || targetCheck.safe !== true) {
      throw guardUnavailableError(targetCheck?.reason || 'target_unsafe', targetCheck?.reason || 'project memory target failed safety validation');
    }
    // Consume ONLY the guard's independently derived canonical paths. RPC
    // target/baseline claims were assertions inside ensureSafeTarget and are
    // never used as read/write locations, lock identities, or session slugs.
    const canonicalTargetPath = targetCheck.path;
    const canonicalBaselinePath = targetCheck.canonicalBaselinePath;
    const confirmedBase = targetCheck.base;
    if (typeof canonicalTargetPath !== 'string' || !path.isAbsolute(canonicalTargetPath) || canonicalTargetPath.includes('\0')
      || typeof canonicalBaselinePath !== 'string' || !path.isAbsolute(canonicalBaselinePath) || canonicalBaselinePath.includes('\0')
      || typeof confirmedBase !== 'string' || !path.isAbsolute(confirmedBase) || confirmedBase.includes('\0')
      || canonicalBaselinePath === canonicalTargetPath) {
      throw guardUnavailableError('target_validation_failed', 'guard did not return canonical target, baseline, and base paths');
    }
    targetPath = canonicalTargetPath;
    const baselinePath = canonicalBaselinePath;
    const expectedBase = confirmedBase;
    let acquired;
    try {
      acquired = guard.acquireOwnershipLock({ stateRoot, targetPath, timeoutMs: 5000, pollMs: 50 });
    } catch (error) {
      throw guardUnavailableError('lock_failed', error?.message ?? String(error));
    }
    if (!acquired || acquired.ok !== true || typeof acquired.release !== 'function') {
      throw guardUnavailableError(
        acquired?.code || 'LOCK_UNAVAILABLE',
        acquired?.reason || acquired?.code || 'could not acquire the project-memory ownership lock',
        reclaimGuardLockDiagnostic(acquired),
      );
    }
    lock = acquired;
    let document = null;
    try {
      document = fs.readFileSync(targetPath, 'utf8');
    } catch (error) {
      if (error?.code !== 'ENOENT') {
        throw guardUnavailableError('target_read_failed', error?.message ?? String(error));
      }
    }
    let parsed;
    if (document === null) {
      parsed = { ok: false, state: 'absent' };
    } else {
      try { parsed = guard.parseManagedOwnership(document); } catch (error) {
        throw guardUnavailableError('ownership_parse_failed', error?.message ?? String(error));
      }
    }
    const parsedState = parsed?.state ?? (parsed?.ok === true && typeof parsed?.block === 'string' ? 'found' : null);
    if (parsedState !== 'absent' && !(parsedState === 'found' && parsed?.ok === true && typeof parsed.block === 'string')) {
      throw guardUnavailableError('managed_ownership_unverifiable', parsed?.reason || ('managed block state: ' + String(parsedState ?? 'unknown')));
    }
    let preserve = false;
    let verification = null;
    if (parsedState === 'found') {
      const sessionsRoot = path.dirname(baselinePath);
      try {
        verification = guard.verifyLiveForeignOwner({
          block: parsed,
          sessionsRoot,
          projectSlug: path.basename(sessionsRoot),
          ctx: { teamName, sessionId },
        });
      } catch (error) {
        throw guardUnavailableError('ownership_verification_failed', error?.message ?? String(error));
      }
      if (!verification || verification.ok !== true) {
        throw guardUnavailableError('ownership_verification_failed', verification?.reason || 'owner verification did not complete');
      }
      const verdict = verification.verdict;
      const takeover = (verdict === 'self' || verdict === 'none' || verdict === 'ended' || verdict === 'dead')
        && verification.preserve !== true && verification.takeoverAllowed !== false;
      preserve = !takeover && (verification.preserve === true || verdict === 'live' || verdict === 'unknown');
      if (!takeover && !preserve) {
        throw guardUnavailableError('ownership_verification_ambiguous', verification.reason || ('owner verdict: ' + String(verdict ?? 'unknown')));
      }
    }
    let foreignBlock = null;
    let foreignOwner = null;
    let priorBaseline = null;
    let intendedMode = null;
    if (preserve) {
      let stat;
      try { stat = fs.lstatSync(targetPath); } catch (error) {
        throw guardUnavailableError('target_stat_failed', error?.message ?? String(error));
      }
      if (!stat.isFile() || stat.isSymbolicLink()) {
        throw guardUnavailableError('target_not_regular_file', 'project memory target must be an existing regular file');
      }
      intendedMode = stat.mode & 0o777;
      foreignBlock = parsed.block;
      const metadata = parsed.metadata && typeof parsed.metadata === 'object' ? parsed.metadata : {};
      foreignOwner = {
        team: parsed.team ?? metadata.team ?? verification.owner?.team ?? null,
        sessionId: parsed.sessionId ?? metadata.sessionId ?? verification.owner?.sessionId ?? null,
        sessionDir: parsed.sessionDir ?? metadata.sessionDir ?? verification.sessionDir ?? null,
      };
      try { priorBaseline = guard.readBaseline(baselinePath); } catch { priorBaseline = null; }
    }
    stage = 'upstream';
    if (!preserve) {
      // Own, unowned, or provably ended/dead previous owner: the pinned hook
      // performs its normal write and baseline update under the lock.
      return await ask(deps, settings, event);
    }
    let envelope = null;
    let askError = null;
    try {
      envelope = await ask(deps, settings, event);
    } catch (error) {
      askError = error;
      envelope = adapterEmptyEnvelope(event);
      if (askError) structuredGuardWarning(logger, 'pact-dsh: upstream session.start evaluation failed', {
        code: 'UPSTREAM_EVALUATE_FAILED',
        reason: boundedGuardField(askError?.message ?? String(askError), 512),
      });
    }
    const conflictRecord = {
      code: 'PACT_PROJECT_MEMORY_CONFLICT',
      boundary: 'agent/created',
      target: boundedGuardField(targetPath, 1024),
      verdict: verification.verdict ?? null,
      preservedOwner: {
        team: boundedGuardField(foreignOwner.team ?? 'unknown', 128) || 'unknown',
        sessionId: boundedGuardField(foreignOwner.sessionId ?? 'unknown', 128) || 'unknown',
      },
      currentOwner: { team: teamName, sessionId },
      action: 'preserved_foreign_owner',
      bSessionArtifacts: 'preserved',
    };
    try {
      const latestDocument = fs.readFileSync(targetPath, 'utf8');
      let afterBaseline = null;
      try { afterBaseline = guard.readBaseline(baselinePath); } catch { afterBaseline = null; }
      let merged;
      try {
        merged = guard.mergeOwnership({
          currentDocument: latestDocument,
          foreignBlock,
          bBaseline: afterBaseline ?? priorBaseline,
          snapshot: {
            baselinePath,
            baseline: priorBaseline,
            base: expectedBase,
            path: targetPath,
            mode: intendedMode,
            owner: typeof process.getuid === 'function' ? process.getuid() : null,
          },
        });
      } catch (error) {
        error.restoreCode = 'merge_failed';
        throw error;
      }
      if (!merged || merged.ok !== true || typeof merged.document !== 'string') {
        const error = new Error(merged?.reason || 'ownership merge refused the latest document');
        error.restoreCode = 'merge_refused';
        throw error;
      }
      const finalDocument = merged.document;
      if (!finalDocument.includes(foreignBlock)) {
        const error = new Error('merged document does not contain the preserved foreign block');
        error.restoreCode = 'foreign_block_not_preserved';
        throw error;
      }
      // Parity with the pinned guard's utf8/surrogatepass digest for WTF-8 host bytes.
      const finalHash = typeof guard.sha256Hex === 'function'
        ? guard.sha256Hex(finalDocument)
        : createHash('sha256').update(finalDocument, 'utf8').digest('hex');
      const baseline = merged.baseline;
      const baselineProblem = !baseline || typeof baseline !== 'object' || Array.isArray(baseline)
        ? 'baseline missing'
        : typeof baseline.base !== 'string' || baseline.base !== String(expectedBase)
          ? 'baseline base does not match the resolved target base'
          : typeof baseline.path !== 'string' || baseline.path !== targetPath
            ? 'baseline path does not match the final document path'
            : baseline.hash !== finalHash
              ? 'baseline hash does not match the final document'
              : !(baseline.count === null || Number.isInteger(baseline.count))
                ? 'baseline count is not null or an integer'
                : typeof baseline.state !== 'string'
                  ? 'baseline state is missing'
                  : null;
      if (baselineProblem) {
        const error = new Error(baselineProblem);
        error.restoreCode = 'baseline_incoherent';
        throw error;
      }
      if (merged.changed === true) {
        atomicReplaceVerifiedSync(targetPath, finalDocument, intendedMode, (fsp) => {
          const readback = fsp.readFileSync(targetPath, 'utf8');
          const stat = fsp.lstatSync(targetPath);
          if (readback !== finalDocument || !readback.includes(foreignBlock)) {
            const error = new Error('project memory read-back does not match the merged document');
            error.restoreCode = 'publish_readback_mismatch';
            throw error;
          }
          if (!stat.isFile() || stat.isSymbolicLink() || (stat.mode & 0o777) !== intendedMode) {
            const error = new Error('project memory mode or file type changed during restore');
            error.restoreCode = 'publish_mode_mismatch';
            throw error;
          }
        });
      } else {
        const readback = fs.readFileSync(targetPath, 'utf8');
        if (readback !== finalDocument || !readback.includes(foreignBlock)) {
          const error = new Error('project memory changed while restoring the foreign block');
          error.restoreCode = 'publish_readback_mismatch';
          throw error;
        }
      }
      try {
        fs.mkdirSync(path.dirname(baselinePath), { recursive: true, mode: 0o700 });
        const baselineText = JSON.stringify(baseline);
        atomicReplaceVerifiedSync(baselinePath, baselineText, 0o600, (fsp) => {
          let parsedBaseline;
          try { parsedBaseline = JSON.parse(fsp.readFileSync(baselinePath, 'utf8')); } catch {
            const error = new Error('baseline read-back is not valid JSON');
            error.restoreCode = 'baseline_readback_invalid';
            throw error;
          }
          const stat = fsp.lstatSync(baselinePath);
          if (!isDeepStrictEqual(parsedBaseline, baseline)) {
            const error = new Error('baseline read-back differs from the coherent baseline');
            error.restoreCode = 'baseline_readback_mismatch';
            throw error;
          }
          if (!stat.isFile() || stat.isSymbolicLink() || (stat.mode & 0o777) !== 0o600) {
            const error = new Error('baseline mode or file type is not private');
            error.restoreCode = 'baseline_mode_mismatch';
            throw error;
          }
        });
      } catch (error) {
        if (!error.restoreCode) error.restoreCode = 'baseline_write_failed';
        throw error;
      }
      structuredGuardWarning(logger, 'pact-dsh: PACT_PROJECT_MEMORY_CONFLICT', conflictRecord);
      if (askError) {
        structuredGuardWarning(logger, 'pact-dsh: session.start evaluation failed while ownership was preserved', {
          code: 'PROJECT_MEMORY_SESSION_START_ASK_FAILED',
          reason: boundedGuardField(askError?.message ?? String(askError)),
        });
      }
      const ownerLabel = conflictRecord.preservedOwner.team + '/' + conflictRecord.preservedOwner.sessionId;
      const conflictText = decisions.boundAdvisoryText(
        'PACT_PROJECT_MEMORY_CONFLICT: the project Current Session block remains owned by a foreign PACT team/session ('
        + ownerLabel + ') that is live or cannot be verified ended. This session (' + teamName + '/' + sessionId
        + ") kept its own session directory, journal, context and activation. The checkout's CLAUDE.md keeps the foreign owner's exact block plus all other host content. Use a separate checkout or state root for this session, or end the owning session before taking ownership.",
        decisions.ADVISORY_TEXT_MAX_CHARS,
      );
      return appendEnvelopeNotice(envelope, {
        kind: 'notify',
        level: 'warning',
        gate: 'project_memory_guard',
        text: conflictText,
      });
    } catch (error) {
      const reasonCode = error?.restoreCode || 'restore_failed';
      const failureRecord = {
        code: 'PACT_PROJECT_MEMORY_RESTORE_FAILED',
        boundary: 'agent/created',
        reasonCode,
        target: boundedGuardField(targetPath, 1024),
        verdict: verification?.verdict ?? null,
        preservedOwner: {
          team: boundedGuardField(foreignOwner?.team ?? 'unknown', 128) || 'unknown',
          sessionId: boundedGuardField(foreignOwner?.sessionId ?? 'unknown', 128) || 'unknown',
        },
        currentOwner: { team: teamName, sessionId },
        restored: false,
        reason: boundedGuardField(error?.message ?? String(error), 768),
      };
      structuredGuardWarning(logger, 'pact-dsh: PACT_PROJECT_MEMORY_RESTORE_FAILED', failureRecord);
      const failureText = decisions.boundAdvisoryText(
        'PACT_PROJECT_MEMORY_RESTORE_FAILED (' + reasonCode + '): could not restore or verify the foreign project-memory owner block or its drift baseline after session initialization. '
        + failureRecord.reason + ' Do not treat the shared project memory as owned by this session; use a separate checkout or state root.',
        decisions.ADVISORY_TEXT_MAX_CHARS,
      );
      return appendEnvelopeNotice(envelope, {
        kind: 'notify',
        level: 'warning',
        gate: 'project_memory_guard',
        text: failureText,
      });
    }
  } catch (error) {
    if (stage !== 'preflight') throw error;
    const cause = error?.pactGuardCode || 'project_memory_guard_unavailable';
    const reason = boundedGuardField(error?.message ?? String(error), 768);
    const lockDiagnostic = error?.pactLockDiagnostic ? reclaimGuardLockDiagnostic({ ok: false, code: cause, reason, diagnostic: error.pactLockDiagnostic }) : null;
    structuredGuardWarning(logger, 'pact-dsh: PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE', {
      code: 'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE',
      boundary: 'agent/created',
      cause,
      reason,
      teamName,
      sessionId,
      target: targetPath ? boundedGuardField(targetPath, 1024) : null,
      upstreamHookSkipped: true,
      projectMemoryChanged: false,
      ...(lockDiagnostic ? { diagnostic: lockDiagnostic } : {}),
    });
    const unavailableText = decisions.boundAdvisoryText(
      'PACT_PROJECT_MEMORY_GUARD_UNAVAILABLE (' + cause + '): the project-memory ownership guard could not be established, so the ownership-mutating session initialization hook was skipped and no project memory was changed. ' + reason
      + (lockDiagnostic
        ? ' A stale-lock reclaim guard was observed at ' + lockDiagnostic.guardPath + ' beside the canonical lock ' + lockDiagnostic.lockPath + ', preventing lock acquisition. Recovery is manual only: ' + lockDiagnostic.manualRecovery
        : '')
      + ' Use a healthy checkout/state root before retrying startup.',
      decisions.ADVISORY_TEXT_MAX_CHARS,
    );
    return {
      v: 1,
      meta: adapterEnvelopeMeta(event),
      directives: [{
        kind: 'notify',
        level: 'warning',
        gate: 'project_memory_guard',
        text: unavailableText,
      }],
    };
  } finally {
    releaseLock();
  }
}

/**
 * The home whose .claude/agent-memory tree compat #4 provisions.
 *
 * Explicitly injected by apply() (and by tests that exercise provisioning):
 * a bare wire() call must never write into the process's real home, so an
 * absent home means "provisioning is not wired" and the surface is skipped.
 */
function memoryHome(deps) {
  return String(deps?.home ?? '').trim() || undefined;
}

/** A native team_task_update that a canonical TaskUpdate cannot express. */
function compositeTaskWriteRefusal(native, rawArgs) {
  if (native !== 'team_task_update') return null;
  if (!rawArgs || typeof rawArgs !== 'object' || Array.isArray(rawArgs)) return null;
  const has = (key) => Object.prototype.hasOwnProperty.call(rawArgs, key)
    && rawArgs[key] !== undefined && rawArgs[key] !== null
    && !(typeof rawArgs[key] === 'string' && rawArgs[key].trim() === '')
    && !(Array.isArray(rawArgs[key]) && rawArgs[key].length === 0);
  const ownership = ['owner', 'user', 'agent'].some(has);
  const dependency = [
    'blocked_by', 'blockedBy', 'addBlocks', 'addBlockedBy', 'add_blocked_by',
    'dependencies', 'dependency', 'blockedByAdd', 'addDependencies', 'removeBlockedBy',
  ].some(has);
  if (!ownership || !dependency) return null;
  return 'COMPOSITE_TASK_WRITE_UNREPRESENTABLE: team_task_update combines an ownership change with a dependency mutation in one call; PACT cannot represent that composite write. The call was refused and no task state was changed. Issue separate supported writes (an owner-only update and a dependency-only update), or record explicit metadata instead.';
}

/** The caller's verified DSH session id, or null when no such path exists. */
function verifiedSessionIdOf(agent) {
  const id = agent?.session?.id;
  if (typeof id !== 'string' || id.trim() === '') return null;
  return id;
}

// Track in-flight turn-stopping continuations per verified raw session id.
// Each handler owns a record in the current Set for that id. Session disposal
// cancels every record in the Set and removes it from the Map; a record held
// by a still-running old handler never creates a tombstone or deletes a newer
// same-id Set. Completed handlers remove only their own record.
function beginTurnStopContinuation(inFlightBySession, sessionId) {
  if (!sessionId) return null;
  let batch = inFlightBySession.get(sessionId);
  if (!batch) {
    batch = new Set();
    inFlightBySession.set(sessionId, batch);
  }
  const continuation = { batch, cancelled: false };
  batch.add(continuation);
  return continuation;
}

function isTurnStopContinuationCancelled(continuation) {
  return continuation !== null && continuation.cancelled === true;
}

function endTurnStopContinuation(inFlightBySession, sessionId, continuation) {
  if (!continuation) return;
  const current = inFlightBySession.get(sessionId);
  if (current !== continuation.batch) return;
  current.delete(continuation);
  if (current.size === 0) inFlightBySession.delete(sessionId);
}

function cancelTurnStopContinuations(inFlightBySession, sessionId) {
  if (!sessionId) return;
  const batch = inFlightBySession.get(sessionId);
  if (!batch) return;
  for (const continuation of batch) continuation.cancelled = true;
  batch.clear();
  inFlightBySession.delete(sessionId);
}

const JOBS_LIST_TIMEOUT_MS = 1000;
const BACKGROUND_TASK_FIELD_MAX = 512;

function boundedTaskField(value, fallback = 'unknown') {
  if (value === undefined || value === null) return fallback;
  let text = String(value).replace(/[\u0000-\u001f\u007f]+/g, ' ').trim();
  if (!text) return fallback;
  if (text.length > BACKGROUND_TASK_FIELD_MAX) {
    // Reserve one UTF-16 code unit for the ellipsis. If that boundary falls
    // between a high and low surrogate of one astral character, exclude the
    // dangling high surrogate instead of emitting a lone one.
    let end = BACKGROUND_TASK_FIELD_MAX - 1;
    const boundaryCode = text.charCodeAt(end - 1);
    if (boundaryCode >= 0xd800 && boundaryCode <= 0xdbff) end -= 1;
    text = text.slice(0, end) + '…';
  }
  return text;
}

// Installed DSH rc.4 declares four built-in job producer kinds, and all four
// differ from (or need checking against) the pinned hook vocabulary:
// - tool-bash registers kind 'bash' for background commands;
// - tool-pwsh registers kind 'pwsh' for run_in_background and foreground
//   promotion;
// - tool-terminal registers kind 'pty-send' for background terminal commands;
// - tool-workflow registers kind 'workflow' for workflow jobs.
// The pinned hooks count only their own allowlisted labels (the lead counts
// 'shell'; own-process roles also count 'workflow'). Translate only for the
// hook-facing turn.stop background_tasks frame (never mutate the host JobView):
// the three shell-producing installed kinds bash, pwsh and pty-send become
// 'shell', while workflow already uses its pinned name. Genuine upstream
// vocabulary (shell, subagent, monitor, workflow, 'MCP task') passes through
// unchanged, as does an unknown kind -- which the pinned counter then leaves
// uncounted rather than inventing a countable kind.
const INSTALLED_HOOK_JOB_KIND = Object.freeze({
  bash: 'shell',
  pwsh: 'shell',
  'pty-send': 'shell',
  workflow: 'workflow',
});

function hookFacingJobKind(kind) {
  return typeof kind === 'string' && Object.prototype.hasOwnProperty.call(INSTALLED_HOOK_JOB_KIND, kind)
    ? INSTALLED_HOOK_JOB_KIND[kind]
    : kind;
}

/**
 * Installed JobViews report an active owned job being stopped as 'stopping'.
 * The pinned stop hook counts only exact status 'running'. Translate that one
 * active installed status for hook-facing installed kinds only; terminal
 * states were already excluded, and unknown kinds/statuses and upstream
 * vocabulary stay verbatim (observable, uncounted) rather than invented.
 */
function hookFacingJobStatus(kind, status) {
  const installedKind = typeof kind === 'string'
    && Object.prototype.hasOwnProperty.call(INSTALLED_HOOK_JOB_KIND, kind);
  return installedKind && status === 'stopping' ? 'running' : status;
}

/** Normalize one host JobView into a bounded background_tasks entry. */
function backgroundTaskEntryOf(job, sessionId) {
  if (!job || typeof job !== 'object' || Array.isArray(job)) return null;
  if (job.owner !== sessionId) return null;
  const rawStatus = job.status;
  const status = (typeof rawStatus === 'string' && rawStatus.trim()) ? rawStatus : 'unknown';
  // Terminal jobs are over; every other status (including an unrecognized one)
  // stays active so an unknown state is never silently reported as finished.
  if (status === 'completed' || status === 'killed' || status === 'failed') return null;
  return {
    id: boundedTaskField(job.id),
    type: boundedTaskField(hookFacingJobKind(job.kind)),
    status: boundedTaskField(hookFacingJobStatus(job.kind, status)),
    command: boundedTaskField(job.label, ''),
  };
}

/** Resolve ctx.jobs through the safe service accessor and validate list(). */
function jobsServiceOf(ctx) {
  if (ctx === null || ctx === undefined) return { ok: false, reason: 'jobs-service-unavailable' };
  let service;
  try {
    service = typeof ctx.get === 'function' ? ctx.get('jobs') : ctx['jobs'];
  } catch (error) {
    return { ok: false, reason: 'jobs-service-threw: ' + (error?.message ?? error) };
  }
  if (!service || typeof service !== 'object' || typeof service.list !== 'function') {
    return { ok: false, reason: 'jobs-service-unavailable' };
  }
  return { ok: true, service };
}

/** Await jobs.list(callerSessionId), bounded and never throwing. */
async function listBackgroundJobs(service, sessionId, timeoutMs = JOBS_LIST_TIMEOUT_MS) {
  let timer = null;
  try {
    const timeout = new Promise((resolve) => {
      timer = setTimeout(() => resolve({ __jobsTimeout: true }), timeoutMs);
      timer?.unref?.();
    });
    const listed = await Promise.race([
      Promise.resolve().then(() => service.list(sessionId)),
      timeout,
    ]);
    if (listed?.__jobsTimeout) return { ok: false, reason: 'jobs-list-timeout' };
    if (!Array.isArray(listed)) return { ok: false, reason: 'jobs-list-invalid-shape' };
    return { ok: true, records: listed };
  } catch (error) {
    return { ok: false, reason: 'jobs-list-threw: ' + (error?.message ?? error) };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/**
 * Remember which persona a pact_agent child was spawned as.
 *
 * The child's label is caller-chosen (the lifecycle lane proved the bridge
 * cannot assume it names the persona), and the child's agent/created event may
 * fire before startActivation resolves, so the mapping is recorded by label
 * BEFORE the spawn and refined by session id afterwards. The address injection
 * at agent/created then uses this mapping rather than guessing from the name.
 */
function rememberChildPersona(deps, key, persona) {
  const id = String(key ?? '').trim();
  const name = String(persona ?? '').trim();
  if (!deps || !id || !name) return;
  if (!(deps.childPersonas instanceof Map)) deps.childPersonas = new Map();
  deps.childPersonas.set(id, name);
}

/**
 * The persona whose compat-#4 index the CALLER may append to (G-52).
 *
 * Structurally scoped, never guessed: the lead's only alias is
 * pact-orchestrator, and a teammate must be a mapped child (the promoted,
 * session-id-keyed map the address injection uses). An unmapped or native
 * caller returns '' and the tool refuses.
 */
function callerPersonaForMemory(ctx, deps, caller) {
  if (!caller) return '';
  try {
    if (events.roleOf(ctx, caller) === 'lead') return 'pact-orchestrator';
  } catch {
    return '';
  }
  const mapped =
    deps?.childPersonas instanceof Map ? deps.childPersonas.get(events.sessionIdOf(caller)) : undefined;
  return typeof mapped === 'string' ? mapped.trim() : '';
}

/** Provision one persona's agent memory; never throws into an activation. */
function provisionMemoryFor(deps, logger, persona) {
  const home = memoryHome(deps);
  if (!home) return null;
  try {
    return lifecycle.provisionAgentMemory(home, persona);
  } catch (error) {
    logger?.warn?.(
      'pact-dsh: could not provision agent memory for ' +
        String(persona) +
        ': ' +
        (error?.message ?? error),
    );
    return null;
  }
}

/** The sanitized session id of an agent's direct creator, when known. */
function parentSessionOf(agent) {
  const raw = agent?.session?.header?.parentSession ?? agent?.parentSessionId ?? '';
  return raw ? events.sanitizeId(events.stripSessionPrefix(String(raw))) : '';
}

/** The team name one caller's tool call belongs to (the tree root's session). */
function teamNameForCaller(ctx, agent) {
  const subagents = safeService(ctx, 'subagents');
  let root = agent;
  if (subagents && typeof subagents.rootOf === 'function') {
    try {
      root = subagents.rootOf(agent) ?? agent;
    } catch {
      root = agent;
    }
  }
  return events.teamNameForSession(events.sessionIdOf(root));
}

/**
 * Refuse a send to a stopped teammate.
 *
 * DSH would wake a merely-interrupted teammate on the next send, which breaks
 * the vendor expectation that a send to an already-stopped teammate fails hard
 * (pause.md:125). The tombstone is the authority; the refusal is unconditional
 * because a shadowed refusal would still wake the stopped agent. Any failure to
 * read the mirror falls through to the normal path rather than blocking a send.
 */
function stoppedSendDenial({ ctx, settings, deps, event, exec }) {
  try {
    if (event?.tool?.canonical !== 'SendMessage') return null;
    const input = event?.tool?.input ?? {};
    const target = String(input.agent ?? input.to ?? '').trim();
    if (!target) return null;
    const config = team.readTeam(settings.stateRoot, teamNameForCaller(ctx, exec?.agent));
    // B1: a live, re-recorded member is addressable. The vendor respawns the
    // secretary under the same name after refresh->bootstrap, so a stale
    // tombstone alone must not refuse the send.
    const liveMember = Array.isArray(config?.members)
      ? config.members.some((entry) => entry && entry.name === target)
      : false;
    if (liveMember) return null;
    if (!lifecycle.isTombstoned(config, target)) return null;
    return {
      kind: 'deny',
      reason:
        'pact-dsh: agent ' + target + ' was stopped; its task is terminated; spawn a replacement',
    };
  } catch (error) {
    deps?.logger?.warn?.(
      'pact-dsh: could not check the stop tombstones: ' + (error?.message ?? error),
    );
    return null;
  }
}

/**
 * Append a wake-ledger dispatch row for a successful send to a team member.
 *
 * This is visibility, not delivery proof: it records that the host accepted the
 * message. A later agent/status running entry is the consumed signal. Best
 * effort by design — the ledger must never fail the tool call it observes.
 */
function recordWakeDispatch({ ctx, settings, deps, exec, result, flight, transitions }) {
  try {
    if (String(exec?.name ?? '') !== 'send_message') return;
    if (result?.isError) return;
    const target = String(exec?.arguments?.agent ?? '').trim();
    if (!target) return;
    const teamName = teamNameForCaller(ctx, exec?.agent);
    const config = team.readTeam(settings.stateRoot, teamName);
    const member = Array.isArray(config?.members)
      ? config.members.some((entry) => entry && entry.name === target)
      : false;
    if (!member) return;
    const messageId = String(result?.value?.messageId ?? '');
    const written = lifecycle.appendWakeRecord(settings.stateRoot, teamName, {
      at: new Date().toISOString(),
      from: String(exec?.agent?.name ?? 'lead'),
      to: target,
      messageId,
    });
    if (!written) return;
    // The woken teammate's running transition fires inside this tool call, so
    // it can predate the dispatch row appended above. Pair it now: a later
    // status event would find no unconfirmed row and be lost.
    const startTick = Number(flight?.tick ?? 0);
    const transitionTick = Number(transitions?.get?.(target) ?? 0);
    if (flight?.target === target && startTick && transitionTick > startTick) {
      lifecycle.appendWakeRecord(settings.stateRoot, teamName, {
        at: new Date().toISOString(),
        to: target,
        consumed: true,
        ...(messageId ? { messageId } : {}),
      });
      transitions.delete(target);
    }
  } catch (error) {
    deps?.logger?.warn?.(
      'pact-dsh: could not append the wake ledger: ' + (error?.message ?? error),
    );
  }
}

/** Mark the oldest unconfirmed dispatch to a woken agent as consumed. */
function recordWakeConsumed({ ctx, settings, deps, name, agent }) {
  try {
    const target = String(name ?? '').trim();
    if (!target) return;
    const teamName = teamNameForCaller(ctx, agent);
    const pending = lifecycle.unconfirmedWakes(settings.stateRoot, target, teamName);
    if (!pending.length) return;
    const oldest = pending[0];
    const messageId = String(oldest?.messageId ?? '');
    // Carry the dispatch's messageId when it has one: the doctor's exact-match
    // path then pairs the rows directly, and the target+time rule remains the
    // fallback for rows that predate this format.
    lifecycle.appendWakeRecord(settings.stateRoot, teamName, {
      at: new Date().toISOString(),
      to: target,
      consumed: true,
      ...(messageId ? { messageId } : {}),
    });
  } catch (error) {
    deps?.logger?.warn?.(
      'pact-dsh: could not record the wake ledger consumption: ' + (error?.message ?? error),
    );
  }
}

/**
 * Register pact_task_metadata: the bridge-owned metadata substrate (G-04).
 *
 * DSH's task board has no metadata field, so every PACT instruction of the form
 * TaskUpdate(metadata={...}) has nowhere to land. Rather than change the host's
 * tool schema (the board stays the SSOT for task fields), the bridge registers
 * one tool that writes into the mirrored task file, which is exactly where the
 * vendored hooks read metadata from. The tool is also the late-handoff repair:
 * a completion that raced ahead of the handoff write gets its TaskCompleted
 * dispatch when the handoff finally lands, and the vendor's content-keyed marker
 * keeps a repeated write from double-emitting.
 */
export function registerPactTaskMetadata(ctx, settings, logger, deps = {}) {
  const tools = safeService(ctx, 'tools');
  if (!tools || typeof tools.register !== 'function') {
    logger?.info?.('pact-dsh: tools service unavailable; pact_task_metadata is not registered');
    return 0;
  }
  const definition = {
    name: 'pact_task_metadata',
    description:
      'Store PACT task metadata (teachback_submit, handoff, variety, intentional_wait) in the ' +
      'bridge-owned mirrored task file. Use this where PACT prose says TaskUpdate(metadata={...}); ' +
      'DSH team_task_update has no metadata argument.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        task_id: {
          type: 'string',
          maxLength: 128,
          description: 'Shared task id, for example task-3.',
        },
        metadata: {
          type: 'object',
          additionalProperties: true,
          maxProperties: 64,
          description: 'Metadata to merge at the top level; a null value deletes that key.',
        },
        replace: {
          type: 'boolean',
          description: 'Replace the whole metadata object instead of merging.',
        },
      },
      required: ['task_id', 'metadata'],
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          task_id: { type: 'string' },
          revision: { type: 'number' },
          metadata_keys: { type: 'array', items: { type: 'string' } },
        },
        required: ['task_id', 'revision', 'metadata_keys'],
      },
      render: (args, value) => [
        { type: 'text', text: 'stored metadata for ' + String(value?.task_id ?? '') },
      ],
    },
    isConcurrencySafe: () => false,
    execute: async (args, exec) => {
      const taskId = String(args?.task_id ?? '').trim();
      if (!taskId) throw new Error('pact_task_metadata: task_id is required');
      const patch = args?.metadata;
      if (!patch || typeof patch !== 'object' || Array.isArray(patch)) {
        throw new Error('pact_task_metadata: metadata must be an object');
      }
      if (metadataSize(patch) > MAX_METADATA_BYTES) {
        throw new Error('pact_task_metadata: metadata exceeds the 1 MiB serialized limit');
      }
      const caller = exec?.agent;
      if (!caller) throw new Error('pact_task_metadata: no calling agent to resolve the task team');
      const subagents = safeService(ctx, 'subagents');
      if (!subagents || typeof subagents.rootOf !== 'function') {
        throw new Error('pact_task_metadata: the subagents service is unavailable, so the task team cannot be resolved');
      }
      let root;
      try {
        root = subagents.rootOf(caller) ?? caller;
      } catch (error) {
        throw new Error('pact_task_metadata: could not resolve the task team: ' + (error?.message ?? error));
      }
      const teamName = events.teamNameForSession(events.sessionIdOf(root));
      let current = tasks.readTaskFile(settings.stateRoot, teamName, taskId, logger);
      if (!current.id) {
        // No mirror yet: seed the canonical file from the board so the metadata
        // write lands on a complete task record instead of an id-only stub.
        const board = safeService(ctx, 'agentTeams');
        if (!board || typeof board.getTask !== 'function') {
          throw new Error(
            'pact_task_metadata: no mirrored task ' + taskId + ' and the shared task board is unavailable',
          );
        }
        const view = board.getTask(caller, taskId);
        if (!view) throw new Error('pact_task_metadata: task ' + taskId + ' was not found');
        if (view.status === 'deleted') throw new Error('pact_task_metadata: task ' + taskId + ' is deleted');
        current = tasks.canonicalTask(view, {});
      }
      if (current.status === 'deleted') throw new Error('pact_task_metadata: task ' + taskId + ' is deleted');
      const priorMetadata =
        current.metadata && typeof current.metadata === 'object' ? current.metadata : {};
      const metadata = tasks.mergeMetadata(priorMetadata, patch, { replace: Boolean(args?.replace) });
      if (metadataSize(metadata) > MAX_METADATA_BYTES) {
        throw new Error('pact_task_metadata: merged metadata exceeds the 1 MiB serialized limit');
      }
      const next = { ...current, id: taskId, metadata };
      // G-33: pass the snapshot this call read so writeTaskFile can tell a
      // concurrent vendor back-write's keys from a deliberate metadata delete.
      tasks.writeTaskFile(settings.stateRoot, teamName, next, { priorMetadata });
      // A completed task re-dispatches when its handoff CONTENT changes, not
      // merely when the prior handoff was absent: a revised handoff is supposed
      // to re-emit, while an identical re-write stays silent (the vendor marker
      // is the cross-process backstop). Teachback-only writes never change the
      // handoff and so never dispatch.
      if (next.status === 'completed' && handoffChanged(priorMetadata, metadata)) {
        if (typeof deps?.evaluate === 'function') {
          // Await the repair, bounded by the worker timeout: a one-shot session
          // must not end before the hook has its chance to run. dispatchTask-
          // Completed never throws, so this cannot fail the tool call.
          await dispatchTaskCompleted({
            deps,
            settings,
            task: next,
            session: root?.session ?? caller?.session ?? null,
            teamName,
            actorName: next.owner,
          });
        } else {
          logger?.warn?.('pact-dsh: no harness evaluator; the late handoff was stored but not dispatched');
        }
      }
      return {
        task_id: taskId,
        revision: next.revision,
        metadata_keys: Object.keys(metadata).sort(),
      };
    },
  };
  const dispose = tools.register(definition);
  if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
    ctx.effect(() => dispose);
  }
  logger?.info?.('pact-dsh: registered pact_task_metadata');
  return 1;
}

/**
 * Register pact_agent_memory_append: the host-process compat-#4 append (G-52).
 *
 * The specialist's memory index lives under the operator's home
 * (.claude/agent-memory/PACT-<persona>), which the CI bash sandbox cannot
 * reach; the lane had to fall back to a scripted same-address append. This
 * tool performs the same append from the host process: no shell, no sandbox,
 * no environment assumptions. Scope is enforced structurally -- the target
 * persona is resolved from the caller (the lead's only alias is
 * pact-orchestrator; a teammate must be a mapped child), an unmapped caller is
 * REFUSED rather than guessed, and the persona segment goes through the same
 * allowlist the provisioning path uses. The write itself is append-only, so a
 * foreign entry is never truncated, and the index is provisioned idempotently
 * first.
 */
export function registerPactAgentMemoryAppend(ctx, settings, logger, deps = {}) {
  const tools = safeService(ctx, 'tools');
  if (!tools || typeof tools.register !== 'function') {
    logger?.info?.('pact-dsh: tools service unavailable; pact_agent_memory_append is not registered');
    return 0;
  }
  const definition = {
    name: 'pact_agent_memory_append',
    description:
      'Append one entry to YOUR OWN compat #4 agent-memory index (MEMORY.md) from the host ' +
      'process; no shell and no sandbox path are involved. Use this where PACT prose says to ' +
      'append to your agent memory. The bridge refuses an unmapped caller and never writes ' +
      'another persona index.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        text: {
          type: 'string',
          minLength: 1,
          maxLength: 8192,
          description: 'The entry to append (a pointer/line). Existing entries are never rewritten.',
        },
      },
      required: ['text'],
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          path: { type: 'string' },
          created: { type: 'boolean' },
          appended_bytes: { type: 'number' },
        },
        required: ['path', 'created', 'appended_bytes'],
      },
      render: (args, value) => [
        {
          type: 'text',
          text:
            'appended ' +
            String(value?.appended_bytes ?? 0) +
            ' bytes to ' +
            String(value?.path ?? ''),
        },
      ],
    },
    isConcurrencySafe: () => false,
    execute: async (args, exec) => {
      const text = String(args?.text ?? '');
      if (!text.trim()) {
        throw new Error('pact_agent_memory_append: text is required');
      }
      const caller = exec?.agent;
      if (!caller) {
        throw new Error('pact_agent_memory_append: no calling agent to resolve an agent-memory index');
      }
      const persona = callerPersonaForMemory(ctx, deps, caller);
      if (!persona) {
        throw new Error(
          'pact_agent_memory_append: the caller has no mapped persona; refusing to guess an agent-memory directory',
        );
      }
      // The persona segment is a path component: the same allowlist the
      // provisioning path uses throws on an unsafe name before any I/O.
      lifecycle.memoryPersona(persona);
      const home = memoryHome(deps);
      if (!home) {
        throw new Error('pact_agent_memory_append: no agent-memory home is configured for this bridge');
      }
      try {
        return lifecycle.appendAgentMemory(home, persona, text);
      } catch (error) {
        throw new Error('pact_agent_memory_append: ' + (error?.message ?? error));
      }
    },
  };
  const dispose = tools.register(definition);
  if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
    ctx.effect(() => dispose);
  }
  logger?.info?.('pact-dsh: registered pact_agent_memory_append (compat #4, host-process)');
  return 1;
}

/**
 * Register stop_agent: the DSH spelling of Claude's TaskStop (P4/G-09).
 *
 * DSH has no per-teammate permanent teardown. The faithful equivalent is:
 * resolve the name, interrupt the live target with the caller's ancestor
 * authority, remove the mirrored roster entry + inbox witness and record a
 * tombstone (all in one mirrored-team write), and refuse later sends to the
 * name. A name that is already tombstoned, or that the mirror never contained,
 * returns the vendor's already-stopped success instead of interrupting
 * something else. The lingering subagent session until session end is the
 * design's declared residual, not a silent claim of teardown.
 */
export function registerStopAgent(ctx, settings, logger, deps = {}) {
  const tools = safeService(ctx, 'tools');
  const subagents = safeService(ctx, 'subagents');
  if (
    !tools ||
    typeof tools.register !== 'function' ||
    !subagents ||
    typeof subagents.interrupt !== 'function' ||
    typeof subagents.resolveName !== 'function'
  ) {
    logger?.info?.('pact-dsh: tools or subagents service unavailable; stop_agent is not registered');
    return 0;
  }
  const definition = {
    name: 'stop_agent',
    description:
      'Stop one PACT teammate (the DSH spelling of TaskStop). Interrupts the ' +
      'live target, removes it from the session roster and refuses later sends ' +
      'to its name. A name that is already stopped reports already_stopped.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        agent: {
          type: 'string',
          description: 'The teammate name to stop, for example architect.',
        },
      },
      required: ['agent'],
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          stopped: { type: 'boolean' },
          already_stopped: { type: 'boolean' },
        },
        required: ['stopped'],
      },
      render: (args, value) => [
        {
          type: 'text',
          text:
            (value?.already_stopped ? 'already stopped ' : 'stopped ') +
            String(args?.agent ?? ''),
        },
      ],
    },
    isConcurrencySafe: () => false,
    execute: async (args, exec) => {
      const name = String(args?.agent ?? '').trim();
      if (!name) throw new Error('stop_agent: an agent name is required');
      const caller = exec?.agent;
      if (!caller) throw new Error('stop_agent: no calling agent to authorize the stop');
      let root = caller;
      try {
        root = subagents.rootOf(caller) ?? caller;
      } catch {
        root = caller;
      }
      const teamName = events.teamNameForSession(events.sessionIdOf(root));
      const config = team.readTeam(settings.stateRoot, teamName);
      const known = Array.isArray(config?.members)
        ? config.members.some((entry) => entry && entry.name === name)
        : false;
      if (!known) {
        // The vendor contract treats a not-found teammate as already stopped
        // (pause.md/refresh.md/wrap-up.md). Never tombstone a name the mirror
        // never held: a later spawn under that name must stay addressable.
        return { stopped: true, already_stopped: true };
      }
      // B1: MEMBERSHIP decides. A live, re-recorded member (the vendor's
      // refresh->bootstrap secretary respawn) is stopped normally even when a
      // stale tombstone remains; a non-member above is the already-gone path.
      let targetId = null;
      let alreadyStopped = false;
      let nonResident = false;
      try {
        targetId = await subagents.resolveName(caller, name, exec?.signal);
      } catch (error) {
        // B2 (cold review): only the vendor's not-found / already-exited signal
        // may fabricate already_stopped. An abort, transport or unexpected
        // error surfaces as a stable failure and never removes or tombstones a
        // live teammate.
        if (error?.code === 'UNAUTHORIZED') throw error;
        if (error?.code !== 'AGENT_NAME_NOT_FOUND') {
          const failure = new Error(
            'stop_agent: could not resolve ' + name + ': ' + (error?.message ?? error),
          );
          failure.code = 'STOP_AGENT_RESOLVE_FAILED';
          failure.cause = error;
          throw failure;
        }
        alreadyStopped = true;
        nonResident = true;
      }
      // S3: resolveName hands back the branded token itself for an unresolved
      // simple name, and interrupt on that absent target is an accepted no-op,
      // so this is the already-gone path, not a live stop.
      if (targetId && String(targetId) === name) {
        alreadyStopped = true;
        nonResident = true;
      }
      // S2: interrupt's ancestor check never runs for an absent activation, so
      // finalising a non-resident target needs explicit authority: only the
      // tree root (the lead) may remove/tombstone a teammate the service
      // cannot resolve.
      if (nonResident && events.roleOf(ctx, caller) !== 'lead') {
        const error = new Error(
          'stop_agent: only the team lead may finalise a non-resident teammate',
        );
        error.code = 'UNAUTHORIZED';
        throw error;
      }
      if (targetId) {
        // The exact-live-ancestor authority is the service's contract; an
        // unauthorized interrupt propagates before anything is finalized.
        subagents.interrupt(targetId, { kind: 'ancestor', agent: caller });
      }
      team.removeMember(settings.stateRoot, teamName, name, {
        at: Date.now(),
        reason: 'stop_agent',
      });
      return alreadyStopped ? { stopped: true, already_stopped: true } : { stopped: true };
    },
  };
  const dispose = tools.register(definition);
  if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
    ctx.effect(() => dispose);
  }
  logger?.info?.('pact-dsh: registered stop_agent (interrupt + tombstone + send refusal)');
  return 1;
}

/** Register the bridge's listeners against a cordis context. */
export function wire(ctx, settings, deps) {
  if (!ctx || typeof ctx.on !== 'function') {
    throw new TypeError('pact-dsh: a cordis context with on() is required');
  }
  if (settings.mode === 'off') return;

  // Summaries of an in-flight compaction, keyed "<session id>:<compaction id>".
  // Bounded by construction: every entry is deleted on the matching end, a
  // restart of the same compaction, or the session's disposal.
  const compactionSummaries = new Map();
  // One adapter continuation per turn: stop_hook_active reports that the
  // adapter already steered a continuation for this session+turn. The guard
  // resets when the turn id changes or a new user step arrives for a turn-less
  // guard, and session disposal drops the session's retained entry and
  // cancels every in-flight turn-stopping continuation for that raw id.
  const turnSteerState = new Map();
  const turnStopsInFlight = new Map();

  // The team lead's session id, learned from the lead's agent/created or from a
  // team/task append (which the host writes to the lead's session only).
  // Compactions arrive as Sessions, not Agents, so this capture is the reliable
  // lead signal; an origin-unknown session that matches nothing stays non-lead.
  let leadSessionId = null;
  const isLeadSession = (session) => {
    if (!session || session?.header?.origin === 'subagent') return false;
    const id = events.sanitizeId(events.stripSessionPrefix(session?.id));
    return Boolean(leadSessionId) && id === leadSessionId;
  };
  // C2 (D-06): an agent-run bash child inherits the host process environment,
  // so publish the canonical lead id hook frames carry as
  // CLAUDE_CODE_SESSION_ID. `pact_wait` names its watcher lock from it and
  // `wait_filler_gate` scans for that lead-session lock; both ends need the
  // same canonical value. Only a lead's identity is published: a teammate's
  // frame carries its own child session id and must not overwrite or seed it.
  const publishLeadSessionIdentity = (agent) => {
    if (!agent || events.roleOf(ctx, agent) !== 'lead') return;
    const canonical = events.sessionIdOf(agent, '');
    if (canonical) exportSessionIdentity(canonical, process.env, deps?.logger);
  };

  // W-L2 ordering (lifecycle-lane finding): a waking delivery enters "running"
  // synchronously INSIDE the send that caused it, so the transition can land
  // before post-execute appends the dispatch row. Track in-flight sends and
  // running transitions, and pair them at post-execute. A transition arriving
  // after the row is still handled by unconfirmedWakes on the status path.
  const wakeTransitions = new Map();
  const inFlightSends = new Map();
  let sendSequence = 0;
  // A monotonic tick orders transitions against sends deterministically (two
  // events can share a millisecond; order, not the clock, is what pairs them).
  let wakeTick = 0;

  // The model-facing name of an agent. Status payloads carry an empty
  // agent.name on this platform (the lane proved it); the subagents service
  // reports the real name ("lead", "lane-teammate", ...). Fall back to the
  // agent's own name for hosts that do populate it.
  const agentNameOf = (agent) => {
    const direct = String(agent?.name ?? '').trim();
    if (direct) return direct;
    const subagents = safeService(ctx, 'subagents');
    if (subagents && typeof subagents.namesOf === 'function') {
      try {
        const names = subagents.namesOf(agent);
        const self = names && typeof names.self === 'string' ? names.self.trim() : '';
        if (self) return self;
      } catch {
        // an unnameable agent stays unnameable; the caller skips the write
      }
    }
    return '';
  };

  // P4/G-14: the lead's compat-#4 memory address, registered once per process.
  // systemPrompt.context is the DSH "in your own context" seam; a duplicate
  // name throws, so the guard makes a second activation in one process a no-op.
  let leadMemoryRegistered = false;
  const provideLeadMemory = (agent) => {
    if (leadMemoryRegistered) return;
    const provisioned = provisionMemoryFor(deps, deps.logger, 'pact-orchestrator');
    if (!provisioned) return;
    const address = lifecycle.memoryAddress(provisioned.path);
    const systemPrompt = safeService(ctx, 'systemPrompt');
    if (systemPrompt && typeof systemPrompt.context === 'function') {
      try {
        const base =
          typeof systemPrompt.getContextOrder === 'function'
            ? Number(systemPrompt.getContextOrder('SUBAGENT_DELEGATION'))
            : 120;
        const order = Number.isFinite(base) ? base + 5 : 125;
        // The context section is global to the plugin scope, so it must resolve
        // per assembling agent. This is also the delivery seam that reaches a
        // specialist's FIRST request: an injected message targets the next
        // step, but a one-turn scripted specialist (lifecycle lane) never takes
        // a second step, so the section is what makes its own address visible.
        // The lead's address must never appear in a specialist's assembly.
        const dispose = systemPrompt.context({
          name: 'pact:agent-memory',
          order,
          text: (assembly) => {
            const assembledAgent = assembly?.agent;
            if (!assembledAgent) return '';
            if (events.roleOf(ctx, assembledAgent) === 'lead') return address;
            if (!(deps.childPersonas instanceof Map)) return '';
            // S3 (security): key by the child's SESSION id, never by its label.
            // roleOf maps every subagent to 'teammate', so a label lookup would
            // hand a nested native subagent labelled like a PACT child its
            // sibling's address. The session id is recorded for PACT children
            // only (the pre-spawn label mapping is promoted to it at
            // agent/created before the child's first assembly).
            const mappedPersona = deps.childPersonas.get(events.sessionIdOf(assembledAgent));
            if (!mappedPersona) return '';
            const own = provisionMemoryFor(deps, deps.logger, mappedPersona);
            return own ? lifecycle.memoryAddress(own.path) : '';
          },
        });
        if (typeof dispose === 'function' && typeof ctx.effect === 'function') {
          ctx.effect(() => dispose);
        }
        leadMemoryRegistered = true;
        return;
      } catch (error) {
        deps.logger?.warn?.(
          'pact-dsh: could not register the agent-memory context: ' + (error?.message ?? error),
        );
      }
    }
    // Reported fallback: the same in-context channel the teammates use.
    try {
      if (typeof deps.makeMessage === 'function' && typeof agent?.inject === 'function') {
        agent.inject(deps.makeMessage(address));
        leadMemoryRegistered = true;
      }
    } catch (error) {
      deps.logger?.warn?.(
        'pact-dsh: could not inject the agent-memory address: ' + (error?.message ?? error),
      );
    }
  };

  /**
   * Mirror one board revision and dispatch when it enters completed.
   *
   * The mirror write is synchronous on purpose: it is the transition ledger and
   * it must land before the host tool call returns, so tools/post-execute and
   * the post gates read the completed file (and the tool-result path sees the
   * transition already claimed). The dispatch itself is fire-and-forget; the
   * hook evaluation is async and must not hold the host's team/task append.
   */
  const observeTaskRevision = (session, teamName, task) => {
    if (!task || !task.id) return;
    if (task.status === 'deleted') {
      tasks.removeTaskFile(settings.stateRoot, teamName, task.id);
      return;
    }
    let claim;
    try {
      claim = tasks.claimCompletion(settings.stateRoot, teamName, task, deps?.logger);
    } catch (error) {
      deps?.logger?.warn?.(
        'pact-dsh: could not mirror task ' + String(task.id) + ': ' + (error?.message ?? error),
      );
      return;
    }
    if (claim?.transitioned) {
      void dispatchTaskCompleted({
        deps,
        settings,
        task: claim.task,
        session,
        teamName,
        actorName: claim.task?.owner,
      });
    }
  };

  // Team and compaction events arrive only through session/event. A team/task
  // append lands in the LEAD session (the journal the harvest reads), so this
  // listener is the primary task-mirror + TaskCompleted path, and the
  // tools/post-execute hook below is its self-healing duplicate.
  ctx.on('session/event', (session, event) => {
    try {
      const type = event?.type;
      if (!type) return;
      if (type === 'team/task') {
        const data = event.data ?? {};
        const adminTeamId = String(data.teamId ?? session?.id ?? '');
        if (!leadSessionId && data.teamId) {
          // team/task appends land in the lead session only, so its teamId is a
          // second reliable lead capture (the first is the lead's agent/created).
          leadSessionId = events.sanitizeId(events.stripSessionPrefix(String(data.teamId)));
          exportSessionIdentity(leadSessionId, process.env, deps?.logger);
        }
        const teamName = events.teamNameForSession(adminTeamId);
        observeTaskRevision(session, teamName, data.task);
        return;
      }
      if (type === 'compaction/summary' || type === 'compaction/start' || type === 'compaction/end') {
        const data = event.data ?? {};
        const key = String(session?.id ?? '') + ':' + String(data.compactionId ?? '');
        if (type === 'compaction/summary') {
          compactionSummaries.set(key, events.textOfContent(data.summary));
          return;
        }
        if (type === 'compaction/start') {
          compactionSummaries.delete(key);
          return;
        }
        const summary = compactionSummaries.get(key) ?? '';
        compactionSummaries.delete(key);
        if (data.error) return; // a failed compaction archives nothing
        const compacted = events.compactEvent(session, data.compactionId, summary, {
          lead: isLeadSession(session),
        });
        void ask(deps, settings, compacted).catch((error) => {
          deps?.logger?.warn?.('pact-dsh: could not dispatch compact.post: ' + (error?.message ?? error));
        });
      }
    } catch (error) {
      deps?.logger?.warn?.('pact-dsh: session/event listener failed: ' + (error?.message ?? error));
    }
  });

  ctx.on('tools/pre-execute', async (exec, next) => {
    // C2 fallback: if the lead was already created before this listener saw
    // its agent/created (e.g. a resumed or reloaded bridge), its first tool
    // call still publishes the identity before the tool -- or any bash child
    // it launches -- runs.
    publishLeadSessionIdentity(exec?.agent);
    const event = events.toolEvent('tool.pre', exec, ctx);
    // A07: a native patch is projected to the pinned single-path trackers only
    // when it unambiguously names one Add/Update File target. Every limited
    // plan gets one structured warning and no fabricated file_path.
    let limitedPatch = null;
    if (exec?.name === 'apply_patch') {
      const patchPlan = tools.inspectPatchTargets(exec.name, exec.arguments);
      if (patchPlan.kind === 'limited') {
        limitedPatch = patchPlan;
        deps.logger?.warn?.('pact-dsh: PATCH_TRACKING_LIMITED ' + JSON.stringify({
          code: 'PATCH_TRACKING_LIMITED',
          boundary: 'tools/pre-execute',
          native: 'apply_patch',
          reason: patchPlan.reason,
          targetCount: patchPlan.targetCount,
          worktreeGuardMode: decisions.modeOf('worktree_guard', settings),
        }));
      }
    }
    // A stopped teammate must stay stopped: DSH would wake a merely-interrupted
    // agent on the next send, so the tombstone refusal runs before (and
    // independently of) every gate-mode decision.
    const stopped = stoppedSendDenial({ ctx, settings, deps, event, exec });
    if (stopped) return stopped;
    // A native composite write is invalid on this bridge: refuse it before any
    // normalization drops a field, with a visible warning and no task mutation.
    const composite = compositeTaskWriteRefusal(exec?.name, exec?.arguments);
    if (composite) {
      deps.logger?.warn?.('pact-dsh: ' + composite);
      return { kind: 'deny', reason: composite };
    }
    // Cold#2: a native patch whose target cannot be tracked unambiguously must
    // not slip past the pinned worktree guard by dodging file_path tracking.
    // Under enforcement it is refused before the tool executes; the reason is
    // adapter-authored and tells the caller how to make the call trackable.
    if (limitedPatch && decisions.shouldEnforce('worktree_guard', settings)) {
      return {
        kind: 'deny',
        reason: 'PATCH_TRACKING_LIMITED (' + limitedPatch.reason + '): this apply_patch call cannot be '
          + 'tracked as a single file target, so the worktree guard refused it before execution. '
          + 'Split the edit into separate apply_patch calls, each with exactly one unambiguous '
          + 'Add File or Update File header; do not use Delete File, Move to, Rename, Copy, or '
          + 'multiple files in one patch.',
      };
    }
    if (event?.tool?.canonical === 'SendMessage') {
      const target = String(event?.tool?.input?.agent ?? event?.tool?.input?.to ?? '').trim();
      if (target) {
        sendSequence += 1;
        wakeTick += 1;
        const key = String(exec?.callId ?? '') || 'send-' + sendSequence;
        inFlightSends.set(key, { target, tick: wakeTick, startedAt: Date.now() });
        // A denied or failed send leaves no post-execute; bound the map so a
        // long session cannot collect stale entries.
        for (const [id, entry] of inFlightSends) {
          if (Date.now() - entry.startedAt > 10 * 60 * 1000) inFlightSends.delete(id);
        }
      }
    }
    // Policy rows are declared bounds rather than vendored gates. Evaluate them
    // before the hook round so a refused transport never reaches it; the same
    // per-gate mode table governs them independently of every hook.
    const policy = decisions.policyRefusal(event, {
      settings,
      playbook: deps.playbook,
      sandboxPolicy:
        event?.tool?.native === 'run_code' ? resolveSandboxPolicy(ctx, exec) : undefined,
    });
    let policyShadowed = false;
    if (policy) {
      if (decisions.shouldEnforce(policy.rule, settings)) {
        return { kind: 'deny', reason: policy.reason };
      }
      if (decisions.modeOf(policy.rule, settings) === 'shadow') {
        policyShadowed = true;
        deps.logger?.warn?.(`pact-dsh: PACT would have denied (${policy.rule}): ${policy.reason}`);
      }
    }
    const envelope = await ask(deps, settings, event, { failClosed: true, boundary: 'tools/pre-execute' });
    const { decision, shadowed } = decisions.decidePre(
      decisions.visibleDirectives(envelope.directives ?? [], settings),
      settings,
    );
    if (shadowed) deps.logger?.warn?.(`pact-dsh: ${shadowed}`);
    // A valid v2 turn_stop intent may ride a deny decision, but only the stop's
    // own origin gate governs whether it is honored (R17b B-1). The host
    // PreToolDecision has one supported refusal shape: an enforced origin
    // appends explicit operator/model guidance to an existing hook deny reason;
    // never add continue/stopReason/concludeTurn properties. Shadow never
    // guides or suppresses an unrelated enforced deny, off is silent, and a
    // legacy stop with no origin is fail-closed: no guidance, no policy guess.
    const stopIntent = decisions.turnStopOf(envelope);
    if (stopIntent) {
      const attribution = decisions.turnStopAttribution(envelope, {});
      const hook = attribution.hook ?? null;
      const gate = attribution.gate ?? null;
      const reason = decisions.boundAdvisoryText(stopIntent.stopReason, decisions.TURN_STOP_REASON_MAX_CHARS);
      const originMode = stopIntent.gate === null ? null : decisions.modeOf(stopIntent.gate, settings);
      if (originMode === 'enforce') {
        if (decision && decision.kind === 'deny') {
          deps.logger?.warn?.('pact-dsh: turn_stop_requested ' + JSON.stringify({
            code: 'turn_stop_requested', boundary: 'tools/pre-execute', hook, gate, reason,
            shadowed: false,
          }));
          const guided = decisions.withTurnStopGuidance(decision.reason, stopIntent.stopReason, attribution);
          return { kind: 'deny', reason: guided };
        }
      } else if (originMode === 'shadow') {
        deps.logger?.warn?.('pact-dsh: turn_stop_requested ' + JSON.stringify({
          code: 'turn_stop_requested', boundary: 'tools/pre-execute', hook, gate, reason,
          shadowed: true,
        }));
      } else if (originMode !== 'off') {
        deps.logger?.warn?.('pact-dsh: turn_stop_unattributed ' + JSON.stringify({
          code: 'turn_stop_unattributed', boundary: 'tools/pre-execute', hook, gate, reason,
        }));
      }
    }
    // G-16: the host owns the approval interaction on a native-ask tool, and a
    // PACT ask would be resolved by the approval seam -- swallowing the host's
    // own plan review. The defer runs AFTER decidePre, so an enforced deny is
    // already a deny decision (not an ask) and cannot become a defer; only an
    // actual ask is rewritten to "no pre-execute decision" and the tool body
    // renders the host's ask. A defer is the designed behaviour, hence info,
    // not warn.
    const deferred = decisions.deferNativeAsk(decision, event?.tool?.native);
    if (deferred) {
      deps.logger?.info?.(
        `pact-dsh: deferred PACT ask on ${deferred.deferred.tool} (native ask)`,
      );
      return next();
    }
    // Additive advisories (inject/notify) are delivered only after the final
    // decision allowed the call: an enforced or shadowed refusal/defer wins and
    // suppresses them. Each inject is delivered once, in emitted order; notify
    // is logging only and is never injected.
    if (!decision && !shadowed && !policyShadowed) {
      const advisories = decisions.additivePre(envelope.directives ?? [], settings);
      const injects = advisories.filter((advisory) => advisory.kind === 'inject');
      const notices = advisories.filter((advisory) => advisory.kind === 'notify');
      for (const notice of notices) {
        deps.logger?.warn?.(
          `pact-dsh: PACT advisory (${notice.gate ?? 'unknown gate'}): ${notice.text}`,
        );
      }
      if (injects.length) {
        const sink = exec?.agent?.inject;
        if (typeof sink !== 'function' || typeof deps.makeMessage !== 'function') {
          deps.logger?.warn?.('pact-dsh: PACT inject advisory not delivered: exec.agent.inject unavailable ' + JSON.stringify({
            code: 'INJECT_SINK_UNAVAILABLE',
            gates: injects.map((item) => item.gate ?? null),
            textBound: decisions.ADVISORY_TEXT_MAX_CHARS,
            delivery: 'not_delivered',
          }));
        } else {
          for (const inject of injects) {
            try {
              await sink.call(exec.agent, deps.makeMessage(inject.text));
            } catch (error) {
              deps.logger?.warn?.('pact-dsh: PACT inject advisory not delivered: ' + JSON.stringify({
                code: 'INJECT_SINK_FAILED',
                gate: inject.gate ?? null,
                reason: String(error?.message ?? error),
                delivery: 'not_delivered',
              }));
            }
          }
        }
      }
    }
    return decision ?? next();
  });

  ctx.on('tools/post-execute', async (exec, result, next) => {
    // Mirror the board revision before asking the harness, so the post ToolUse
    // gates (handoff_ordering_gate) read the file this mutation produced.
    mirrorToolTaskResult({ ctx, settings, deps, exec, result });
    // Wake visibility (W-L2): a successful send to a mirrored member is a
    // dispatch; the member's next running status is the consumed signal. The
    // waking transition may already have landed (it fires inside the send), so
    // the in-flight entry is used to write the consumed row together.
    const flightKey = String(exec?.callId ?? '');
    const flight = flightKey ? inFlightSends.get(flightKey) : undefined;
    if (flightKey) inFlightSends.delete(flightKey);
    recordWakeDispatch({ ctx, settings, deps, exec, result, flight, transitions: wakeTransitions });
    const event = events.toolEvent(result?.isError ? 'tool.fail' : 'tool.post', exec, ctx, result);
    const envelope = await ask(deps, settings, event);
    const directives = decisions.visibleDirectives(envelope.directives ?? [], settings);
    const block = decisions.blockOf(directives);
    // F-R17-SEC-01: a diagnostic-only shadow block must not hide a later
    // enforced block. Enforce the first enforced block in emitted order; only
    // when none is enforced does the first visible shadow block diagnose.
    const enforcedBlock = directives.find(
      (directive) => directive?.kind === 'block'
        && decisions.shouldEnforce(decisions.directiveGate(directive), settings),
    );
    const messages = decisions
      .injectionsOf(directives)
      .concat(decisions.noticesOf(directives))
      .map((directive) => deps.makeMessage(directive.text));
    if (enforcedBlock) {
      return {
        kind: 'block',
        feedback: [{ type: 'text', text: enforcedBlock.reason }],
        additionalContexts: messages,
      };
    }
    if (block) {
      const gate = decisions.directiveGate(block);
      deps.logger?.warn?.(
        `pact-dsh: PACT would have blocked the tool result (${gate ?? 'unknown gate'}): ${block.reason}`,
      );
    }
    if (messages.length) return { kind: 'accept', additionalContexts: messages };
    return next();
  });

  ctx.on('agent/pre-step', async (payload, next) => {
    // A new user/pre-step entry resets a turn-less continuation guard; a guard
    // carrying a real turn id is reset by the turn id changing.
    const preStepSession = verifiedSessionIdOf(payload?.agent);
    if (preStepSession) {
      const prior = turnSteerState.get(preStepSession);
      if (prior && prior.turnKey.endsWith(':__no_turn__')) turnSteerState.delete(preStepSession);
    }
    const event = events.promptEvent(payload, ctx);
    const envelope = await ask(deps, settings, event, { failClosed: true, boundary: 'agent/pre-step' });
    const directives = decisions.visibleDirectives(envelope.directives ?? [], settings);
    const refusal = decisions.refusalOf(directives);
    const refusalGate = decisions.directiveGate(refusal);
    // Every enforced deny is authoritative, regardless of an earlier shadowed
    // deny (the same rule decidePre applies). The first shadow refusal is only
    // the diagnostic when no enforced refusal exists.
    const enforcedRefusal = directives.find(
      (directive) => directive?.kind === 'deny'
        && decisions.shouldEnforce(decisions.directiveGate(directive), settings),
    );
    if (enforcedRefusal) {
      return { kind: 'reject' };
    }
    if (refusal) {
      deps.logger?.warn?.(
        `pact-dsh: PACT would have rejected the step (${refusalGate ?? 'unknown gate'}): ${refusal.reason}`,
      );
    }
    const messages = decisions
      .injectionsOf(directives)
      .concat(decisions.noticesOf(directives))
      .map((directive) => deps.makeMessage(directive.text));
    if (messages.length) {
      const base = Array.isArray(payload?.messages) ? payload.messages : [];
      return { kind: 'enter', messages: [...base, ...messages] };
    }
    return next();
  });

  ctx.on('agent/created', async (payload) => {
    // Capture the team-lead session id here for the compaction path: the
    // post-compaction archive only writes for a lead frame, and a compaction
    // event carries a Session (no agent), so this is the reliable signal.
    if (payload?.agent && events.roleOf(ctx, payload.agent) === 'lead') {
      leadSessionId = events.sessionIdOf(payload.agent);
      // C2 (D-06): publish the canonical lead session id before the agent can
      // run any tool, so a `pact_wait` watcher armed from its bash inherits it.
      publishLeadSessionIdentity(payload.agent);
    }
    // G-34: reconciliation dispatches are collected here and fired only after
    // the session.start evaluation below, so the SessionStart hook has persisted
    // pact-session-context.json before the vendored emitter's #917 writability
    // gate is consulted. The first adoption of a persisted session is exactly
    // the case where that file does not exist yet.
    let activationDispatches = [];
    // Mirror the session team where PACT's unmodified hooks read it. Without
    // this file the bootstrap marker writer can never stamp (it verifies a
    // roster or inbox witness) and every dispatch gate treats the team as an
    // unknown one, refusing fail-closed.
    try {
      const mirrorSession = events.sessionIdOf(payload?.agent);
      const mirrorTeam = events.teamNameForSession(mirrorSession);
      const mirrorCwd = events.cwdOf(payload?.agent);
      // A DSH subagent runs in its own session, so its own agent/created would
      // otherwise mirror it under a team derived from the CHILD session id.
      // pact_agent.execute() already records the real specialist under the
      // lead session's team in the parent process (see registerPactAgent), so a
      // subagent-origin teammate must not create a child-named mirror.
      const isSubagentSession = payload?.agent?.session?.header?.origin === 'subagent';
      if (events.roleOf(ctx, payload?.agent) === 'lead') {
        team.ensureTeam(settings.stateRoot, {
          teamName: mirrorTeam,
          sessionId: mirrorSession,
          cwd: mirrorCwd,
        });
        // Tasks created before this bridge version have no mirrored file; seed
        // them now so a later handoff has somewhere to land. The collected
        // re-dispatches wait for the session context (see below).
        activationDispatches = backfillTaskMirror({
          ctx,
          settings,
          agent: payload?.agent,
          teamName: mirrorTeam,
          logger: deps.logger,
        });
        // P4/G-14: the lead's compat-#4 memory address, in its own context.
        provideLeadMemory(payload?.agent);
      } else if (!isSubagentSession && payload?.agent?.name) {
        const persona = findPersona(deps.playbook, payload.agent.name);
        team.recordMember(settings.stateRoot, {
          teamName: mirrorTeam,
          sessionId: mirrorSession,
          cwd: mirrorCwd,
          name: String(payload.agent.name),
          agentType: persona?.name ?? String(payload.agent.name),
        });
      }
    } catch (error) {
      deps.logger?.warn?.(
        'pact-dsh: could not mirror the session team: ' + (error?.message ?? error),
      );
    }

    // PACT's task vocabulary only reaches the model when Agent Teams is active.
    // Enable it for the lead of a PACT session; isEnabled/setEnabled are
    // idempotent and the mode is shared by the whole subagent tree.
    const teams = safeService(ctx, 'agentTeams');
    if (
      settings.teamTasks &&
      payload?.agent &&
      events.roleOf(ctx, payload.agent) === 'lead' &&
      teams &&
      typeof teams.isEnabled === 'function' &&
      typeof teams.setEnabled === 'function'
    ) {
      try {
        if (!teams.isEnabled(payload.agent)) await teams.setEnabled(payload.agent, true);
      } catch (error) {
        deps.logger?.warn?.(
          'pact-dsh: could not enable the shared task board: ' + (error?.message ?? error),
        );
      }
    }

    // The activation record is the doctor's live-state witness (F8): capture the
    // host's tool definitions when the LEAD agent is created so catalog drift and
    // a mounted-service change are visible without a model. Lead-only by design
    // (P6-0): the record is one shared file and a subagent's preset can differ,
    // so a non-lead creation captures nothing -- in particular it must NOT take
    // the deployment-global view, which would downgrade the richer record.
    if (payload?.agent && events.roleOf(ctx, payload.agent) === 'lead') {
      const capturedTools = captureToolCatalog(ctx, payload.agent);
      // An empty agent-scoped view is treated as no capture, not as an empty
      // record: writing it would pin a zero-tool record that the precedence
      // below then preserves, so a later deployment-global capture could never
      // land and the doctor would report the whole catalog as drift.
      const captured =
        Array.isArray(capturedTools?.names) && capturedTools.names.length > 0;
      if (captured) deps.activation = { ...(deps.activation ?? {}), tools: capturedTools };
      // Refresh the record when the capture landed or the board service is
      // mounted: either way the services block must describe this moment, not
      // the pre-enable state recorded at plugin load.
      if (captured || teams) {
        try {
          deps.recordActivation?.();
        } catch (error) {
          deps.logger?.warn?.(
            'pact-dsh: could not update the activation record: ' + (error?.message ?? error),
          );
        }
      }
    }

    const event = events.lifecycleEvent('session.start', payload?.agent, ctx, {
      source: payload?.source,
    });
    const envelope = events.roleOf(ctx, payload?.agent) === 'lead'
      ? await guardedLeadSessionStart({ ctx, settings, deps, payload, event })
      : await ask(deps, settings, event);
    // G-58: one doctor-visible forge readiness record per lead activation.
    // Awaited here (bounded by the readiness grace/probe deadlines), read-only,
    // and never a decision input: no gate or hook reads this record, and no
    // model-facing tool exposes it. It writes under the same state root the
    // Python doctor resolves. A typed failure is logged, never thrown onward.
    if (events.roleOf(ctx, payload?.agent) === 'lead') {
      try {
        // S7: only a session-reported cwd may be attributed. events.cwdOf()
        // falls back to process.cwd(), which on a missing header would claim
        // the host app's own checkout; an absent cwd degrades to
        // repository-unknown in the probe instead.
        const reportedCwd =
          payload?.agent?.session?.header?.cwd ?? payload?.agent?.cwd ?? null;
        const readiness = await recordForgeReadinessWhenReady({
          ctx,
          settings,
          cwd: typeof reportedCwd === 'string' && reportedCwd.trim() ? reportedCwd : null,
          sessionId: events.sessionIdOf(payload?.agent),
          logger: deps.logger,
        });
        if (readiness?.status === 'error') {
          deps.logger?.warn?.(
            'pact-dsh: forge readiness probe failed: ' + (readiness.reason ?? 'unknown error'),
          );
        }
      } catch (error) {
        deps.logger?.warn?.(
          'pact-dsh: forge readiness probe failed: ' + (error?.message ?? error),
        );
      }
    }
    // G-34: the session.start evaluation above runs the SessionStart hook, which
    // persists pact-session-context.json (lead-gated). Only now can the
    // activation reconciliation dispatch per surviving task: the vendored
    // emitter's writability gate suppresses, without retry, while that file is
    // absent, and on the first adoption of a persisted session it did not exist
    // when the mirror was seeded.
    for (const pending of activationDispatches) {
      void dispatchTaskCompleted({ deps, settings, ...pending });
    }
    // G-69: complete the anchor stream for an adopted LEAD session whose
    // journal still ends in a close (the vendor writes the start on the normal
    // lead path, #877; a lost/skipped SessionStart write leaves the close).
    // Lead-only, and AFTER the session.start evaluation above: a
    // successful hook write is already on disk, and no startup start can arrive
    // behind a synthesized one. The journal write is a bounded synchronous
    // spawn (30 s timeout), so it can delay this adoption by up to that bound;
    // the wrapper never throws.
    if (events.roleOf(ctx, payload?.agent) === 'lead') {
      void reconcileAdoptionStart({ deps, settings, agent: payload?.agent });
    }
    // G-51: recover a recent headless disposal that lost its at-most-once
    // SessionEnd write. Fire-and-forget: it never blocks the session and is
    // idempotent via a per-session marker.
    void reconcileAdoptionSessions({ deps, settings, agent: payload?.agent });
    const directives = decisions.visibleDirectives(envelope.directives ?? [], settings);
    const messages = decisions
      .injectionsOf(directives)
      .concat(decisions.noticesOf(directives))
      .map((directive) => deps.makeMessage(directive.text));
    const refusal = decisions.refusalOf(directives);
    if (refusal && typeof refusal.reason === 'string') {
      // P5: an unreachable harness denies at this sink too. Render the refusal
      // as an injected message (the same visible shape the other sinks use)
      // instead of dropping the only directive the event produced.
      messages.unshift(deps.makeMessage(refusal.reason));
    }

    // A teammate gets its specialist persona on creation. This is the DSH
    // analogue of Claude Code loading the agent file named by subagent_type:
    // the child starts with the role it was spawned as, not with a generic one.
    const agent = payload?.agent;
    if (agent && events.roleOf(ctx, agent) === 'teammate') {
      // S3 (security): the session id is the authoritative persona key for a
      // PACT child. The pre-spawn label mapping is the only evidence available
      // while agent/created fires inside startActivation, so it is accepted
      // ONLY for a direct child of the lead and is consumed here: a nested
      // native subagent (or any later agent reusing the label) finds nothing.
      const childSession = events.sessionIdOf(agent);
      const mappedBySession =
        deps.childPersonas instanceof Map ? deps.childPersonas.get(childSession) : undefined;
      const labelPersona =
        !mappedBySession && deps.childPersonas instanceof Map
          ? deps.childPersonas.get(String(agent.name ?? ''))
          : undefined;
      let mappedPersona = mappedBySession;
      if (
        !mappedPersona &&
        labelPersona &&
        leadSessionId &&
        parentSessionOf(agent) === leadSessionId
      ) {
        mappedPersona = labelPersona;
        deps.childPersonas.delete(String(agent.name ?? ''));
      }
      if (mappedPersona) {
        // Promote the persona to the session-id key BEFORE the child's first
        // assembly, so the per-assembly provider never has to trust the label.
        rememberChildPersona(deps, childSession, mappedPersona);
      }
      // A direct persona-named teammate still matches the playbook by name
      // (pre-existing, unchanged behaviour); only the SPAWN mapping is fenced.
      const persona =
        findPersona(deps.playbook, agent.name) ??
        (mappedPersona ? findPersona(deps.playbook, mappedPersona) : undefined);
      const personaName = persona?.name ?? mappedPersona;
      if (persona && typeof persona.body === 'string' && persona.body) {
        messages.unshift(deps.makeMessage(`PACT ROLE (${persona.name}):\n\n${persona.body}`));
      }
      if (personaName) {
        // P4/G-14: provision the specialist's OWN compat-#4 memory and hand it
        // the absolute address in the same in-context channel as its persona.
        const provisioned = provisionMemoryFor(deps, deps.logger, personaName);
        if (provisioned) {
          messages.unshift(deps.makeMessage(lifecycle.memoryAddress(provisioned.path)));
        }
      }
    }
    if (agent && events.roleOf(ctx, agent) === 'lead') {
      // Headless DSH delivers persona material as role messages rather than a
      // system-prompt section, so the naming map rides the same channel or the
      // model never sees it.
      messages.push(deps.makeMessage(DSH_NAMING_NOTES));
    }
    for (const message of messages) {
      agent?.inject?.(message);
    }

    // dsh-tool-agent-team brings its four team_task_* tools into the lead's
    // AgentToolRegistry from its own serial agent/created listener, which runs
    // only after this async listener returns. A resumed lead already has Team
    // mode enabled, so the enable await above is a no-op and the immediate
    // capture can predate that sync (64 names, no team_task_*). Re-observe on
    // the next macrotask, once the host's serial dispatch has completed, and
    // refresh the record from that capture. An empty or throwing later view is
    // not a capture: it never replaces a valid one and never records anything.
    // When the prior capture is agent-scoped, a non-empty view missing any of
    // its names is a downgrade, not a refresh: keep the richer capture and
    // record nothing. A global fallback is not an agent capture to protect by
    // name count: any valid non-empty agent view replaces it, because the agent
    // scope is what lets the doctor judge the tool catalog per row.
    if (teams && payload?.agent && events.roleOf(ctx, payload.agent) === 'lead') {
      const leadAgent = payload.agent;
      setImmediate(() => {
        try {
          const recaptured = captureToolCatalog(ctx, leadAgent);
          const names = recaptured?.names;
          const valid = Array.isArray(names) && names.length > 0;
          if (!valid) return;
          const priorTools = deps.activation?.tools;
          if (
            priorTools?.scope === 'agent' &&
            Array.isArray(priorTools.names) &&
            !priorTools.names.every((name) => names.includes(name))
          ) {
            return;
          }
          deps.activation = { ...(deps.activation ?? {}), tools: recaptured };
          deps.recordActivation?.();
        } catch (error) {
          deps.logger?.warn?.(
            'pact-dsh: could not refresh the agent tool capture: ' + (error?.message ?? error),
          );
        }
      });
    }
  });

  const runTurnStopping = async (payload, sessionId, continuation) => {
    const agent = payload?.agent;
    const hasTurn = payload?.turn !== undefined && payload?.turn !== null && String(payload.turn) !== '';
    const turnKey = sessionId
      ? sessionId + (hasTurn ? ':turn:' + String(payload.turn) : ':__no_turn__')
      : null;
    const priorGuard = sessionId ? turnSteerState.get(sessionId) : undefined;
    const stopHookActive = Boolean(priorGuard && priorGuard.turnKey === turnKey && priorGuard.steered);

    // Derive caller-owned background work from the host jobs service. Absence,
    // a throw, a rejected list or a wrong shape is an explicit unknown, never
    // an invented empty healthy list; the raw payload stays untouched.
    const turnPayload = { stop_hook_active: stopHookActive };
    if (Object.prototype.hasOwnProperty.call(payload ?? {}, 'session_crons')) {
      // Preserve only schedule data the host genuinely supplied; never invent it.
      turnPayload.session_crons = payload.session_crons;
    }
    let entries = null;
    if (!sessionId) {
      deps.logger?.warn?.('pact-dsh: JOBS_SERVICE_UNAVAILABLE ' + JSON.stringify({
        code: 'JOBS_SERVICE_UNAVAILABLE',
        boundary: 'agent/turn-stopping',
        reason: 'caller-session-id-unverified',
      }));
    } else {
      const service = jobsServiceOf(ctx);
      if (!service.ok) {
        deps.logger?.warn?.('pact-dsh: JOBS_SERVICE_UNAVAILABLE ' + JSON.stringify({
          code: 'JOBS_SERVICE_UNAVAILABLE',
          boundary: 'agent/turn-stopping',
          reason: service.reason,
        }));
      } else {
        const listed = await listBackgroundJobs(service.service, sessionId);
        if (isTurnStopContinuationCancelled(continuation)) return;
        if (!listed.ok) {
          deps.logger?.warn?.('pact-dsh: JOBS_SERVICE_UNAVAILABLE ' + JSON.stringify({
            code: 'JOBS_SERVICE_UNAVAILABLE',
            boundary: 'agent/turn-stopping',
            reason: listed.reason,
          }));
        } else {
          entries = [];
          for (const job of listed.records) {
            const entry = backgroundTaskEntryOf(job, sessionId);
            if (entry) entries.push(entry);
          }
          turnPayload.background_tasks = entries;
          const suppliedCrons = Array.isArray(turnPayload.session_crons) && turnPayload.session_crons.length > 0;
          if (entries.length > 0 && !suppliedCrons) {
            deps.logger?.warn?.('pact-dsh: CRON_COVERAGE_UNSUPPORTED ' + JSON.stringify({
              code: 'CRON_COVERAGE_UNSUPPORTED',
              boundary: 'agent/turn-stopping',
              reason: 'host session_crons/schedule coverage is not exposed by this adapter; absent or empty schedule data is not evidence that no follow-up is scheduled',
              activeJobs: entries.length,
            }));
          }
        }
      }
    }

    const event = events.lifecycleEvent('turn.stop', agent, ctx, turnPayload);
    const envelope = await ask(deps, settings, event);
    if (isTurnStopContinuationCancelled(continuation)) return;
    // At this boundary the host is already stopping. Only a turn_stop whose
    // own origin gate is enforcing suppresses steering (R17b B-1). A shadowed
    // origin is diagnostic-only: it never suppresses an enforced block's
    // steer. An off origin is silent. A legacy stop without origin attribution
    // fails closed: it is diagnosed distinctly and cannot suppress steering or
    // provide guidance.
    const stopIntent = decisions.turnStopOf(envelope);
    if (stopIntent) {
      const attribution = decisions.turnStopAttribution(envelope, {});
      const gate = attribution.gate ?? null;
      const reason = decisions.boundAdvisoryText(stopIntent.stopReason, decisions.TURN_STOP_REASON_MAX_CHARS);
      const originMode = stopIntent.gate === null ? null : decisions.modeOf(stopIntent.gate, settings);
      if (originMode === 'enforce') {
        deps.logger?.warn?.('pact-dsh: turn_stop_requested ' + JSON.stringify({
          code: 'turn_stop_requested', boundary: 'agent/turn-stopping',
          hook: attribution.hook ?? null, gate, reason,
          hostAlreadyStopping: true,
        }));
        return;
      }
      if (originMode === 'shadow') {
        deps.logger?.warn?.('pact-dsh: turn_stop_requested ' + JSON.stringify({
          code: 'turn_stop_requested', boundary: 'agent/turn-stopping',
          hook: attribution.hook ?? null, gate, reason,
          shadowed: true, hostAlreadyStopping: true,
        }));
      } else if (originMode !== 'off') {
        deps.logger?.warn?.('pact-dsh: turn_stop_unattributed ' + JSON.stringify({
          code: 'turn_stop_unattributed', boundary: 'agent/turn-stopping',
          hook: attribution.hook ?? null, gate, reason,
        }));
      }
    }
    const visible = decisions.visibleDirectives(envelope.directives ?? [], settings);
    const enforcedBlock = visible.find(
      (directive) => directive?.kind === 'block'
        && decisions.shouldEnforce(decisions.directiveGate(directive), settings),
    );
    const block = decisions.blockOf(visible);
    if (enforcedBlock) {
      const gate = decisions.directiveGate(enforcedBlock);
      if (stopHookActive) {
        deps.logger?.warn?.('pact-dsh: turn-end steer suppressed: adapter already continued this turn ' + JSON.stringify({
          code: 'TURN_STEER_LOOP_GUARD', gate: gate ?? null,
        }));
        return;
      }
      const steer = agent?.steer;
      if (typeof steer !== 'function' || typeof deps.makeMessage !== 'function') {
        deps.logger?.warn?.('pact-dsh: turn-end steer unavailable: agent.steer missing ' + JSON.stringify({
          code: 'STEER_SINK_UNAVAILABLE', gate: gate ?? null, delivery: 'not_delivered',
        }));
        return;
      }
      const boundedReason = decisions.boundAdvisoryText(enforcedBlock.reason, decisions.ADVISORY_TEXT_MAX_CHARS);
      if (isTurnStopContinuationCancelled(continuation)) return;
      try {
        await steer.call(agent, deps.makeMessage(boundedReason));
        if (isTurnStopContinuationCancelled(continuation)) return;
        if (sessionId && turnKey) turnSteerState.set(sessionId, { turnKey, steered: true });
      } catch (error) {
        deps.logger?.warn?.('pact-dsh: turn-end steer failed ' + JSON.stringify({
          code: 'STEER_SINK_FAILED', gate: gate ?? null, delivery: 'not_delivered',
          reason: String(error?.message ?? error),
        }));
      }
    } else if (block) {
      deps.logger?.warn?.(`pact-dsh: PACT would have refused the turn end: ${block.reason}`);
    }
  };

  ctx.on('agent/turn-stopping', async (payload) => {
    const sessionId = verifiedSessionIdOf(payload?.agent);
    const continuation = beginTurnStopContinuation(turnStopsInFlight, sessionId);
    try {
      return await runTurnStopping(payload, sessionId, continuation);
    } finally {
      endTurnStopContinuation(turnStopsInFlight, sessionId, continuation);
    }
  });

  ctx.on('agent/status', async (payload) => {
    // "Waking delivery enters running": a running member with an unconfirmed
    // dispatch row consumes it. Visibility only, not delivery proof.
    if (payload?.status === 'running') {
      const name = agentNameOf(payload?.agent);
      if (name) {
        wakeTick += 1;
        wakeTransitions.set(name, wakeTick);
      }
      recordWakeConsumed({ ctx, settings, deps, name, agent: payload?.agent });
      return;
    }
    if (payload?.status !== 'idle') return;
    const event = events.lifecycleEvent('agent.idle', payload?.agent, ctx);
    await ask(deps, settings, event);
  });

  ctx.on('session/disposed', async (session) => {
    // Drop any compaction summary this session never ended, so the map cannot
    // grow across long sessions.
    const prefix = String(session?.id ?? '') + ':';
    for (const key of compactionSummaries.keys()) {
      if (key.startsWith(prefix)) compactionSummaries.delete(key);
    }
    // Drop this disposed session's own continuation guard. The Session carries
    // its id directly, so resolve it through the same verified helper used for
    // set/get without widening the accepted shape or touching other sessions.
    const disposedSessionId = verifiedSessionIdOf({ session });
    if (disposedSessionId) {
      // Invalidate old continuations before deleting the retained guard; a
      // late resumption must not steer or reinsert state for a reused id.
      cancelTurnStopContinuations(turnStopsInFlight, disposedSessionId);
      turnSteerState.delete(disposedSessionId);
    }
    await ask(deps, settings, events.sessionEndEvent(session, ctx));
  });

  ctx.on('subagent/start', async (info) => {
    const event = {
      v: 1,
      id: events.eventId(`${info?.id}:agent.start`),
      kind: 'agent.start',
      at: new Date().toISOString(),
      adapter: 'dsh',
      session: { id: events.sanitizeId(info?.parentSessionId, 'session'), cwd: process.cwd() },
      actor: { role: 'unknown' },
      payload: { provider: info?.provider, runId: String(info?.runId ?? '') },
    };
    await ask(deps, settings, event);
  });

  ctx.on('subagent/end', async (info) => {
    const event = {
      v: 1,
      id: events.eventId(`${info?.id}:agent.stop`),
      kind: 'agent.stop',
      at: new Date().toISOString(),
      adapter: 'dsh',
      session: { id: events.sanitizeId(info?.parentSessionId, 'session'), cwd: process.cwd() },
      actor: { role: 'unknown' },
      payload: { provider: info?.provider, stopReason: String(info?.stopReason ?? '') },
    };
    await ask(deps, settings, event);
  });
}

/** Cordis entry point. */

export function apply(ctx, config = {}) {
  const settings = normalizeConfig(config);
  if (settings.mode === 'off') {
    ctx.logger?.info?.('pact-dsh: off');
    return;
  }
  // Before the worker snapshots the environment (and before any agent bash
  // child exists), make the host process agree with the hook children about the
  // state root, or the harvest resolves no session directory (G-30).
  exportHarvestRoot(settings, process.env, ctx.logger);
  const worker = new HarnessWorker({
    python: settings.python,
    pluginRoot: settings.pluginRoot,
    stateRoot: settings.stateRoot,
    socketPath: settings.socketPath,
    timeoutMs: settings.timeoutMs,
    logger: ctx.logger,
  });
  if (typeof ctx.effect === 'function') {
    ctx.effect(() => () => worker.stop(), 'pact-dsh worker');
  }
  const deps = dependenciesFor(ctx, worker);
  // Agent memory (P4/G-14) provisions under the operator's real home; inject it
  // explicitly so a bare wire() call (e.g. in a unit test) never writes there.
  try {
    deps.home = os.homedir();
  } catch (error) {
    ctx.logger?.warn?.('pact-dsh: could not resolve the home directory for agent memory: ' + (error?.message ?? error));
  }
  try {
    deps.playbook = loadPlaybook(settings.playbook);
  } catch (error) {
    deps.playbook = null;
    ctx.logger?.warn?.('pact-dsh: cannot read the playbook: ' + (error?.message ?? error));
  }
  loadMessageFactory(ctx.logger)
    .then((makeMessage) => {
      deps.makeMessage = makeMessage;
    })
    .catch(() => undefined);

  // Capture warnings so a degraded registration is diagnosable from the
  // activation record instead of vanishing into the host's log sink.
  const diagnostics = [];
  const logger = {
    info: (message) => ctx.logger?.info?.(message),
    warn: (message) => {
      diagnostics.push(String(message));
      ctx.logger?.warn?.(message);
    },
    error: (message) => ctx.logger?.error?.(message),
  };
  const registration = {
    persona: false,
    commands: 0,
    skills: 0,
    pactAgent: 0,
    pactTaskMetadata: 0,
    stopAgent: 0,
    diagnostics,
  };
  const record = createActivationRecorder(ctx, settings, deps, { registration, logger });
  // Wire captures the live tool catalog on agent/created and calls back here so
  // the record keeps up with a host whose services mount after plugin load.
  deps.recordActivation = record;
  record();
  ctx.logger?.info?.(
    'pact-dsh: ' + settings.mode + ' mode, enforcing ' + (settings.enforceGates.join(', ') || 'nothing'),
  );
  wire(ctx, settings, deps);

  // Services mount after plugin load, so registering eagerly here sees undefined
  // and silently degrades (the first live run reported three unavailable
  // services). ctx.inject waits for each group and runs the registration when
  // it can. Each group records its outcome in the activation diagnostics.
  const runWhenReady = (services, label, callback) => {
    try {
      if (typeof ctx.inject === 'function') {
        ctx.inject(services, () => {
          try {
            callback();
          } catch (error) {
            logger.warn('pact-dsh: ' + label + ' registration failed: ' + (error?.message ?? error));
          }
        });
        return;
      }
    } catch (error) {
      logger.warn('pact-dsh: could not wait for ' + label + ' services: ' + (error?.message ?? error));
    }
    try {
      callback();
    } catch (error) {
      logger.warn('pact-dsh: ' + label + ' registration failed: ' + (error?.message ?? error));
    }
  };
  runWhenReady(['systemPrompt'], 'persona', () => {
    if (registration.persona) return;
    registration.persona = Boolean(registerPersona(ctx, settings, logger));
    record();
  });
  runWhenReady(['commands'], 'commands', () => {
    if (registration.commands) return;
    registration.commands = registerCommands(ctx, settings, deps, logger);
    record();
  });
  runWhenReady(['skills'], 'skills', () => {
    if (registration.skills) return;
    registration.skills = registerSkills(ctx, settings, logger);
    record();
  });
  runWhenReady(['tools', 'subagents'], 'pact_agent', () => {
    if (registration.pactAgent) return;
    registerPactAgent(ctx, settings, logger, deps)
      .then((count) => {
        registration.pactAgent = count;
        record();
      })
      .catch((error) => {
        logger.warn('pact-dsh: pact_agent registration failed: ' + (error?.message ?? error));
      });
  });
  runWhenReady(['tools'], 'pact_task_metadata', () => {
    if (registration.pactTaskMetadata) return;
    registration.pactTaskMetadata = registerPactTaskMetadata(ctx, settings, logger, deps);
    record();
  });
  runWhenReady(['tools'], 'pact_agent_memory_append', () => {
    if (registration.pactAgentMemoryAppend) return;
    registration.pactAgentMemoryAppend = registerPactAgentMemoryAppend(ctx, settings, logger, deps);
    record();
  });
  runWhenReady(['tools', 'subagents'], 'stop_agent', () => {
    if (registration.stopAgent) return;
    registration.stopAgent = registerStopAgent(ctx, settings, logger, deps);
    record();
  });
}
