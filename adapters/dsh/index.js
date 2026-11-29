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

import { writeFileSync, mkdirSync, readFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';

import * as decisions from './lib/decisions.js';
import * as events from './lib/events.js';
import * as team from './lib/team.js';
import { HarnessWorker } from './lib/worker.js';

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
  '  prompt=<task>) -> pact_agent with the same arguments.',
  '- Skill("PACT:<name>") means the skill tool with the un-namespaced name: <name> when that',
  '  skill exists, otherwise pact-<name> (PACT command bodies are registered as skills here).',
  '  User-facing commands are registered as /pact-<name>.',
].join(String.fromCharCode(10));

const DEFAULTS = Object.freeze({
  mode: 'shadow',
  enforceGates: DEFAULT_ENFORCE_GATES,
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
  if (merged.timeoutMs !== undefined && (!Number.isFinite(merged.timeoutMs) || merged.timeoutMs <= 0)) {
    throw new TypeError('pact-dsh: timeoutMs must be a positive number');
  }
  if (typeof merged.teamTasks !== 'boolean') {
    throw new TypeError('pact-dsh: teamTasks must be a boolean');
  }
  return {
    ...merged,
    python: config.python ?? env.PACT_DSH_PYTHON ?? env.PACT_PYTHON ?? 'python3',
    pluginRoot: config.pluginRoot ?? env.PACT_PLUGIN_ROOT ?? undefined,
    // The same default the Python side resolves: a DSH install keeps its state
    // under ~/.pact, separate from Claude Code's ~/.claude. A record written to
    // the temporary directory instead would be invisible to pact doctor.
    stateRoot: config.stateRoot ?? env.PACT_HOME ?? path.join(os.homedir(), '.pact'),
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
      const persona = String(args && args.subagent_type ? args.subagent_type : '').trim();
      if (!persona) throw new Error('pact_agent: subagent_type is required');
      if (!exec || !exec.agent) throw new Error('pact_agent: no calling agent to parent the child');
      const label = String((args && args.name) || persona.replace(/^pact-/, '') || 'specialist').slice(0, 32);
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
        const parentSession = events.sessionIdOf(exec.agent);
        team.recordMember(settings.stateRoot, {
          teamName: events.teamNameForSession(parentSession),
          sessionId: parentSession,
          cwd: events.cwdOf(exec.agent),
          name: label,
          agentType: persona,
        });
      } catch (error) {
        logger?.warn?.(
          'pact-dsh: could not mirror the spawned specialist: ' + (error?.message ?? error),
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
  const directory = path.join(String(root), 'pact-harness');
  mkdirSync(directory, { recursive: true });
  const record = {
    schemaVersion: 1,
    activatedAt: new Date().toISOString(),
    pid: process.pid,
    mode: settings.mode,
    enforceGates: [...settings.enforceGates],
    ...extra,
  };
  writeFileSync(path.join(directory, 'dsh-activation.json'), JSON.stringify(record, null, 2));
  return record;
}

/** The bridge's dependency surface, injectable so it can be tested. */
export function dependenciesFor(ctx, worker) {
  const logger = ctx?.logger ?? {};
  return {
    logger,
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
async function ask(deps, settings, event) {
  try {
    return await deps.evaluate(event);
  } catch (error) {
    const message = `PACT harness unavailable: ${error?.message ?? error}`;
    deps.logger?.warn?.(`pact-dsh: ${message}`);
    if (settings.mode === 'enforce') {
      return { v: 1, directives: [{ kind: 'deny', reason: message, rule: 'pact-harness' }] };
    }
    return { v: 1, directives: [{ kind: 'notify', level: 'warning', text: message }] };
  }
}

/** Register the bridge's listeners against a cordis context. */
export function wire(ctx, settings, deps) {
  if (!ctx || typeof ctx.on !== 'function') {
    throw new TypeError('pact-dsh: a cordis context with on() is required');
  }
  if (settings.mode === 'off') return;

  ctx.on('tools/pre-execute', async (exec, next) => {
    const event = events.toolEvent('tool.pre', exec, ctx);
    const envelope = await ask(deps, settings, event);
    const { decision, shadowed } = decisions.decidePre(envelope.directives ?? [], settings);
    if (shadowed) deps.logger?.warn?.(`pact-dsh: ${shadowed}`);
    return decision ?? next();
  });

  ctx.on('tools/post-execute', async (exec, result, next) => {
    const event = events.toolEvent(result?.isError ? 'tool.fail' : 'tool.post', exec, ctx, result);
    const envelope = await ask(deps, settings, event);
    const directives = envelope.directives ?? [];
    const block = decisions.blockOf(directives);
    const messages = decisions
      .injectionsOf(directives)
      .concat(decisions.noticesOf(directives))
      .map((directive) => deps.makeMessage(directive.text));
    if (block) {
      return {
        kind: 'block',
        feedback: [{ type: 'text', text: block.reason }],
        additionalContexts: messages,
      };
    }
    if (messages.length) return { kind: 'accept', additionalContexts: messages };
    return next();
  });

  ctx.on('agent/pre-step', async (payload, next) => {
    const event = events.promptEvent(payload, ctx);
    const envelope = await ask(deps, settings, event);
    const directives = envelope.directives ?? [];
    const refusal = decisions.refusalOf(directives);
    if (refusal && decisions.shouldEnforce(refusal.rule, settings)) {
      return { kind: 'reject' };
    }
    if (refusal) {
      deps.logger?.warn?.(
        `pact-dsh: PACT would have rejected the step (${refusal.rule ?? 'unknown gate'}): ${refusal.reason}`,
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

    const event = events.lifecycleEvent('session.start', payload?.agent, ctx, {
      source: payload?.source,
    });
    const envelope = await ask(deps, settings, event);
    const directives = envelope.directives ?? [];
    const messages = decisions
      .injectionsOf(directives)
      .concat(decisions.noticesOf(directives))
      .map((directive) => deps.makeMessage(directive.text));

    // A teammate gets its specialist persona on creation. This is the DSH
    // analogue of Claude Code loading the agent file named by subagent_type:
    // the child starts with the role it was spawned as, not with a generic one.
    const agent = payload?.agent;
    if (agent && events.roleOf(ctx, agent) === 'teammate') {
      const persona = findPersona(deps.playbook, agent.name);
      if (persona && typeof persona.body === 'string' && persona.body) {
        messages.unshift(deps.makeMessage(`PACT ROLE (${persona.name}):\n\n${persona.body}`));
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
  });

  ctx.on('agent/turn-stopping', async (payload) => {
    const event = events.lifecycleEvent('turn.stop', payload?.agent, ctx);
    const envelope = await ask(deps, settings, event);
    const block = decisions.blockOf(envelope.directives ?? []);
    if (block && settings.mode !== 'shadow') {
      payload?.agent?.steer?.(deps.makeMessage(block.reason));
    } else if (block) {
      deps.logger?.warn?.(`pact-dsh: PACT would have refused the turn end: ${block.reason}`);
    }
  });

  ctx.on('agent/status', async (payload) => {
    if (payload?.status !== 'idle') return;
    const event = events.lifecycleEvent('agent.idle', payload?.agent, ctx);
    await ask(deps, settings, event);
  });

  ctx.on('session/disposed', async (session) => {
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
    diagnostics,
  };
  const activationExtra = () => ({
    pluginRoot: settings.pluginRoot ?? null,
    python: settings.python,
    playbook: settings.playbook ?? null,
    registrations: registration,
  });
  try {
    recordActivation(settings, activationExtra());
  } catch (error) {
    logger.warn('pact-dsh: could not write the activation record: ' + (error?.message ?? error));
  }
  ctx.logger?.info?.(
    'pact-dsh: ' + settings.mode + ' mode, enforcing ' + (settings.enforceGates.join(', ') || 'nothing'),
  );
  wire(ctx, settings, deps);

  // Services mount after plugin load, so registering eagerly here sees undefined
  // and silently degrades (the first live run reported three unavailable
  // services). ctx.inject waits for each group and runs the registration when
  // it can. Each group records its outcome in the activation diagnostics.
  const record = () => {
    try {
      recordActivation(settings, activationExtra());
    } catch (error) {
      logger.warn('pact-dsh: could not update the activation record: ' + (error?.message ?? error));
    }
  };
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
}
