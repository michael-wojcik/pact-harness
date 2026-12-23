/**
 * Normalising DSH extension-point payloads into pact.event.v1.
 *
 * Every field here is named deliberately. A platform that is not Claude Code
 * has no inherited frame, so a field this module forgets is a field the
 * vendored hooks will not see -- which is how a gate quietly stops applying.
 */

import { createHash } from 'node:crypto';

import { canonicalize, normalizeArguments, normalizeToolResult } from './tools.js';

const ID_ALLOWED = /[^A-Za-z0-9_-]/g;

/** Force any identifier into the contract's id alphabet. */
export function sanitizeId(value, fallback = 'unknown') {
  const text = String(value ?? '').replace(ID_ALLOWED, '_').slice(0, 64);
  if (!text) return fallback;
  return /[A-Za-z0-9]/.test(text[0]) ? text : 'x' + text;
}

/** A deterministic event id from a seed. */
export function eventId(seed) {
  const digest = createHash('sha256').update(String(seed)).digest('hex').slice(0, 16);
  return `evt_${digest}`;
}

/** The session id a DSH agent carries. */
export function sessionIdOf(agent, fallback = 'session') {
  // The session is agent.session, and its id is inside it: an earlier version of
  // this bridge read agent.sessionId, which does not exist on a DSH Agent, and
  // the resulting undefined silently disabled every session-scoped behaviour.
  const id = agent?.session?.id ?? agent?.sessionId;
  return sanitizeId(stripSessionPrefix(id), fallback);
}

/**
 * DSH session ids are "session-<uuid>"; Claude's (and PACT's team minting) are
 * bare UUIDs. Handing the prefix through makes generate_team_name keep only the
 * characters of "session-" that are hex-capable ("e-"), so every DSH session
 * would mint the same team name "session-e-". Stripping the prefix keeps the
 * derived team unique per session and matches the UUID shape upstream expects.
 */
export function stripSessionPrefix(value) {
  return String(value ?? '').replace(/^session-/, '');
}

/** The PACT team name generate_team_name would mint for a session id. */
export function teamNameForSession(sessionId) {
  const suffix = stripSessionPrefix(sessionId).replace(/[^a-f0-9-]/g, '').slice(0, 8);
  return 'session-' + (suffix || '00000000');
}

/**
 * Every event kind this bridge emits, and the DSH hook point that produces it.
 *
 * `dshHook` is either a whole hook name or `<hook>:<session event type>` for a
 * session/event append. This list is deliberately NOT the kind->manifest map:
 * that map lives in the Python runtime/manifest.py, which owns the hook
 * registry and the capability model, so the declaration cannot drift from the
 * frame map the way a second JS copy would. test/event_coverage.test.js drives
 * every entry here through the fakeCtx harness, which is what keeps the
 * declaration bound to code instead of a hopeful list.
 */
export const EMITTED_EVENTS = Object.freeze([
  { kind: 'session.start', dshHook: 'agent/created' },
  { kind: 'session.end', dshHook: 'session/disposed' },
  { kind: 'prompt.submit', dshHook: 'agent/pre-step' },
  { kind: 'tool.pre', dshHook: 'tools/pre-execute' },
  { kind: 'agent.spawn.pre', dshHook: 'tools/pre-execute' },
  { kind: 'tool.post', dshHook: 'tools/post-execute' },
  { kind: 'tool.fail', dshHook: 'tools/post-execute' },
  { kind: 'agent.start', dshHook: 'subagent/start' },
  { kind: 'agent.stop', dshHook: 'subagent/end' },
  { kind: 'agent.idle', dshHook: 'agent/status' },
  { kind: 'turn.stop', dshHook: 'agent/turn-stopping' },
  { kind: 'task.completed', dshHook: 'session/event:team/task' },
  { kind: 'compact.post', dshHook: 'session/event:compaction/end' },
]);

/**
 * Hook-point declarations this platform cannot honour, reported by `pact doctor`.
 *
 * PreCompact is declared unsupported rather than emitted-and-dropped: the
 * vendored hook's only output is `custom_instructions`, DSH's decision renderer
 * has no branch for it, and the summarizer prompt is module-private, so an
 * emitted compact.pre event would be a dead event that looks alive — exactly
 * what the event-coverage test exists to forbid.
 */
export const UNSUPPORTED_EVENTS = Object.freeze([
  {
    manifest: 'PreCompact',
    capability: 'event.compact.pre',
    reason:
      'custom_instructions has no DSH rendering seam (decisions.js renders deny/ask/cancel/block/inject/notify only; the summarizer prompt is module-private)',
    warning:
      'PreCompact hooks (precompact_state_reminder.py) cannot run on DSH; the custom_instructions channel is unsupported',
  },
]);

/** The working directory a DSH agent carries. */
export function cwdOf(agent, fallback = process.cwd()) {
  return agent?.session?.header?.cwd ?? agent?.cwd ?? fallback;
}

/** Whether this agent is the tree root, and therefore the team lead. */
export function roleOf(ctx, agent) {
  if (!agent) return 'unknown';
  // A DSH subagent session carries this marker in its session header. Check it
  // before the structural paths below: the child session's own runtime can
  // report the child as root of its own subagent tree, and the child has no
  // parentSession, so the structural answers classify every subagent as the
  // team lead -- making it mirror a team and write the managed CLAUDE.md block.
  // Only the literal 'subagent' value marks a child; every other origin value
  // falls through to the existing paths.
  if (agent?.session?.header?.origin === 'subagent') return 'teammate';
  // Read the service through ctx.get rather than the property: a cordis
  // context throws on a property read for a service the plugin did not
  // declare, and the team service is optional. The property path exists only
  // for plain objects in tests.
  let subagents;
  try {
    subagents = typeof ctx?.get === 'function' ? ctx.get('subagents') : ctx?.subagents;
  } catch {
    subagents = undefined;
  }
  if (subagents && typeof subagents.rootOf === 'function') {
    try {
      return subagents.rootOf(agent) === agent ? 'lead' : 'teammate';
    } catch {
      // Fall through to the structural answer rather than guessing at runtime.
    }
  }
  return agent?.parentSession || agent?.parentSessionId ? 'teammate' : 'lead';
}

/** The actor block for one event. */
export function actorOf(ctx, agent) {
  const role = roleOf(ctx, agent);
  const name = agent?.name;
  const actor = { role };
  if (name) actor.name = sanitizeId(name, 'agent');
  if (role === 'lead') actor.type = 'pact-orchestrator';
  else if (role === 'teammate') actor.type = name ? sanitizeId(name, 'agent') : 'pact-teammate';
  return actor;
}

/** The session block for one event. */
export function sessionOf(agent, extra = {}) {
  const session = { id: sessionIdOf(agent), cwd: cwdOf(agent) };
  if (extra.project_dir) session.project_dir = String(extra.project_dir);
  if (extra.transcript_path) session.transcript_path = String(extra.transcript_path);
  return session;
}

/** Extract plain text from a list of DSH content blocks. */
export function textOfContent(content) {
  if (!Array.isArray(content)) return '';
  return content
    .filter((block) => block && block.type === 'text' && typeof block.text === 'string')
    .map((block) => block.text)
    .join('\n');
}

/**
 * Build a tool event.
 *
 * A call to the delegation tool is reported as agent.spawn.pre rather than
 * tool.pre: the gates distinguish "delegate to a specialist" from "run a tool",
 * and collapsing them would apply tool gates to delegation.
 */
export function toolEvent(kind, exec, ctx, result) {
  const native = typeof exec?.name === 'string' ? exec.name : 'Unknown';
  const canonical = canonicalize(native);
  const args = normalizeArguments(canonical, exec?.arguments, native);
  const agent = exec?.agent;
  const spawn = canonical === 'Agent';
  const event = {
    v: 1,
    id: eventId(`${sessionIdOf(agent)}:${kind}:${exec?.callId ?? ''}:${native}`),
    kind: spawn && kind === 'tool.pre' ? 'agent.spawn.pre' : kind,
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: sessionOf(agent, { project_dir: cwdOf(agent) }),
    actor: actorOf(ctx, agent),
  };
  if (spawn && event.kind === 'agent.spawn.pre') {
    event.payload = {
      // The native name is exact where argument shape is ambiguous: it is what
      // lets native_dispatch tell pact_agent from subagent/subagent_fork (A7).
      native,
      subagent_type: args.subagent_type ?? args.type,
      name: args.name,
      agent_preset: args.agent_preset,
      prompt: args.prompt,
      description: args.description,
      run_in_background: args.run_in_background,
    };
    for (const key of Object.keys(event.payload)) {
      if (event.payload[key] === undefined) delete event.payload[key];
    }
  } else {
    const tool = {
      canonical,
      native,
      input: args,
      call_id: exec?.callId ? sanitizeId(exec.callId) : undefined,
      parent_call_id: exec?.parent?.callId ? sanitizeId(exec.parent.callId) : undefined,
      is_sub_dispatch: Boolean(exec?.parent),
    };
    if (result) {
      if (result.isError) {
        tool.error = {
          message: String(result.error?.message ?? result.error ?? ''),
          is_interrupt: classifyToolFailureInterrupt(exec, result),
        };
      }
      else if (result.value !== undefined) {
        tool.result = normalizeToolResult(canonical, args, result.value, native);
      }
    }
    for (const key of Object.keys(tool)) if (tool[key] === undefined) delete tool[key];
    event.tool = tool;
  }
  return event;
}

/**
 * Typed interruption classification for a failed tool call (A08/F-01).
 *
 * Only host truth counts: the execution signal and the structured error.info
 * name/code. Error prose is never inspected. Unknown stays null so the Python
 * legacy frame can fail closed to is_interrupt:true rather than retire a
 * merge token on an unproven non-interrupt failure.
 */
export function classifyToolFailureInterrupt(exec, result) {
  const info = result?.error?.info ?? result?.info;
  if (exec?.signal?.aborted === true) return true;
  if (info && typeof info === 'object') {
    if (info.name === 'AbortError') return true;
    // Installed dsh-tools contracts define TOOL_ABORTED='ABORTED' and
    // TOOL_ABORTED_BEFORE_DISPATCH='ABORTED_BEFORE_DISPATCH' (without the
    // TOOL_ prefix). Only these truthful codes classify as interrupts.
    if (info.code === 'ABORTED' || info.code === 'ABORTED_BEFORE_DISPATCH') return true;
  }
  if (exec && exec.signal !== undefined && exec.signal !== null
    && exec.signal.aborted === false) {
    return false;
  }
  if (info && typeof info === 'object') {
    const hasName = typeof info.name === 'string' && info.name.length > 0;
    const hasCode = typeof info.code === 'string' && info.code.length > 0;
    if (hasName || hasCode) return false;
  }
  return null;
}

/** Build a prompt event from an agent/pre-step payload. */
export function promptEvent(payload, ctx) {
  const agent = payload?.agent;
  const messages = Array.isArray(payload?.messages) ? payload.messages : [];
  const prompt = messages
    .map((message) => textOfContent(message?.content))
    .filter(Boolean)
    .join('\n');
  return {
    v: 1,
    id: eventId(`${sessionIdOf(agent)}:prompt:${payload?.turn ?? 0}:${payload?.step ?? 0}`),
    kind: 'prompt.submit',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: sessionOf(agent, { project_dir: cwdOf(agent) }),
    actor: actorOf(ctx, agent),
    payload: prompt ? { prompt } : {},
  };
}

/** Build a lifecycle event. */
export function lifecycleEvent(kind, agent, ctx, payload = {}) {
  const event = {
    v: 1,
    id: eventId(`${sessionIdOf(agent)}:${kind}:${payload.source ?? ''}`),
    kind,
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: sessionOf(agent, { project_dir: cwdOf(agent) }),
    actor: actorOf(ctx, agent),
  };
  if (Object.keys(payload).length) event.payload = payload;
  return event;
}

/** Build a session-end event from a disposed session. */
export function sessionEndEvent(session, ctx) {
  return {
    v: 1,
    id: eventId(`${sanitizeId(session?.id)}:session.end`),
    kind: 'session.end',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: {
      id: sanitizeId(stripSessionPrefix(session?.id)),
      cwd: session?.header?.cwd ?? process.cwd(),
    },
    actor: { role: 'unknown' },
  };
}

/**
 * The session block for a DSH `Session` (not an `Agent`).
 *
 * A Session carries `.id` and `.header.cwd` directly; `sessionIdOf()` reads
 * `agent.session.id` and would return its `'session'` fallback when handed a
 * Session. Team and compaction events are delivered with the Session, so this
 * is the only correct shape for them.
 */
export function sessionEventOf(session) {
  const cwd = session?.header?.cwd ?? process.cwd();
  return {
    id: sanitizeId(stripSessionPrefix(session?.id)),
    cwd,
    project_dir: String(cwd),
  };
}

/**
 * Build a task-completed event from a committed team task revision.
 *
 * The event belongs to the LEAD session (the one the post gates and the harvest
 * read), while the task attribution stays the owner (`task.owner`,
 * `task.teammate_name`). `teamName` is the session team minted from that same
 * lead session id; it is passed in so the caller never re-derives it from a
 * task snapshot that has no team field.
 *
 * The actor is the root-session SYSTEM projection of the mirrored ledger
 * revision, not a teammate-authored hook frame: the bridge synthesized it in
 * the lead session and no teammate hook process authored it. So it carries
 * `role: 'unknown'` and NO `type` -- the Python actor projection then omits
 * `agent_type`, which is what the vendored v4.9.9 `agent_handoff_emitter`
 * needs to emit the one `agent_handoff` row itself. A teammate-typed actor
 * here would present a synthesized lead-session frame as an in-process
 * teammate completion, and v4.9.9's step-aside would defer the row to the
 * lead-side emit that DSH's child-session TaskUpdate frames never reach.
 */
export function taskEvent(task, session, teamName) {
  const owner = String(task?.owner ?? task?.ownerName ?? '');
  return {
    v: 1,
    id: eventId(`${teamName}:${task?.id}:task.completed:${task?.revision ?? 0}`),
    kind: 'task.completed',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: sessionEventOf(session),
    actor: { role: 'unknown', name: sanitizeId(owner) },
    team: { name: String(teamName ?? '') },
    task: {
      id: sanitizeId(task?.id),
      subject: task?.subject,
      team_name: String(teamName ?? ''),
      teammate_name: owner,
      status: 'completed',
      owner,
    },
  };
}

/**
 * Build the post-compaction event.
 *
 * DSH emits compaction/end after the summary (or alone on a prune); the summary
 * belongs to the compaction id, not to the event, so the caller joins them.
 * An empty summary is legitimate (a prune-only compaction) and the vendored
 * archive no-ops on it rather than inventing content.
 *
 * `lead` marks the compacted session as the team lead's own session. The
 * vendored post-compaction archive only writes for a lead frame: it gates its
 * only side effect on `is_lead(stdin_data)`, and the adapter derives
 * `agent_type` from the actor role (lead -> pact-orchestrator). A non-lead
 * role leaves `agent_type` off the frame, so a teammate compaction runs the
 * hook and writes nothing instead of clobbering the lead's artifacts.
 *
 * The id seed uses the same stripped/sanitised session id as every other
 * builder, and a malformed compaction with no id gets a per-event fallback:
 * without one, two id-less compactions in one session would share an event id.
 */
let compactFallbackCounter = 0;
export function compactEvent(session, compactionId, compactSummary = '', { lead = false } = {}) {
  const sessionId = sessionEventOf(session).id;
  compactFallbackCounter += 1;
  const rawCompaction = String(compactionId ?? '').trim();
  const compactionKey = rawCompaction ? sanitizeId(rawCompaction) : 'missing-' + compactFallbackCounter;
  return {
    v: 1,
    id: eventId(`${sessionId}:compact.post:${compactionKey}`),
    kind: 'compact.post',
    at: new Date().toISOString(),
    adapter: 'dsh',
    session: sessionEventOf(session),
    actor: lead ? { role: 'lead' } : { role: 'unknown' },
    payload: { compact_summary: String(compactSummary ?? '') },
  };
}
