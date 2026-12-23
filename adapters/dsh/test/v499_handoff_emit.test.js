/**
 * C1 for the pinned upstream v4.9.9 handoff emitter.
 *
 * v4.9.9 `agent_handoff_emitter.py` steps aside (defers to a lead-side emit)
 * when a TaskCompleted frame is canonical for the lead's journal AND carries a
 * teammate `agent_type`. The bridge synthesizes `task.completed` itself from
 * the mirrored ledger revision in the lead session -- no teammate hook authored
 * it -- so its actor is the system projection `{role: 'unknown', name}` and
 * the adapter omits `agent_type`. The vendored hook then emits the single
 * `agent_handoff` row itself.
 *
 * These tests drive the REAL vendored hooks through the REAL HarnessWorker
 * against a canonical DSH state root (persisted session context + team config
 * whose `leadSessionId` is the lead session the frame names). The canonical
 * config is load-bearing: without `leadSessionId`, v4.9.9's
 * `is_canonical_journal_frame` fails closed and even the pre-C1 typed-teammate
 * actor would emit, hiding the defect.
 *
 * Witnessed here:
 *   1. actor projection + frame normalization; the pre-C1 typed actor steps
 *      aside on a canonical fixture, the unknown-role actor emits exactly one
 *      row, and an identical replay is suppressed by the content-keyed marker;
 *   2. negative controls: no handoff / teachback-only / signal tasks emit
 *      nothing and claim no marker;
 *   3. the WIRED bridge (real `wire`) turns a host `team/task` completion into
 *      one vendored row with no retry warning;
 *   4. the `pact_task_metadata` repair path on an already-completed task:
 *      a late handoff is dispatched and verified once, an identical rewrite
 *      stays silent at the content gate, and a revised handoff re-emits;
 *   5. G-50 with the real worker: a first fire deferred before the context
 *      persisted converges to one row on the single retry; with the context
 *      never persisted the bridge declares `context-unpersisted`, warns, and
 *      never retries blindly.
 */
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { normalizeConfig, registerPactTaskMetadata, wire } from '../index.js';
import * as events from '../lib/events.js';
import * as handoff from '../lib/handoff.js';
import * as tasks from '../lib/tasks.js';
import { HarnessWorker } from '../lib/worker.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '../../..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const pythonRoot = path.join(repoRoot, 'python', 'src');

const LEAD_UUID = '9e8b24c7-a5c7-4472-be0d-9425427509d7';
const LEAD_SESSION = 'session-' + LEAD_UUID;
const CHILD_SESSION = 'session-c0de0000-1111-2222-3333-444444444444';
const TEAM = events.teamNameForSession(LEAD_UUID);
const OWNER = 'architect';
const TASK_SUBJECT = 'CODE: hand off through the vendored v4.9.9 emitter';

const HANDOFF = {
  produced: 'adapters/dsh/lib/events.js taskEvent actor projection',
  decisions: 'the synthesized task.completed actor is role unknown with no teammate type',
  reasoning_chain:
    'v4.9.9 agent_handoff_emitter defers a canonical frame authored by a typed teammate to a lead-side emit DSH never runs, so the synthesis must be the system projection',
  uncertainty: '[LOW] none flagged',
  integration: 'the vendored TaskCompleted hook reads the mirrored task file and writes the agent_handoff row',
  open_questions: 'None.',
};
const REVISED_HANDOFF = { ...HANDOFF, uncertainty: '[MEDIUM] a late revision changes the content key' };

/** The vendored tree plus the importable Python package, or the engine test skips. */
function engineAvailable() {
  if (!fs.existsSync(pluginRoot)) return false;
  const probe = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', 'import pact_harness'], {
    encoding: 'utf8',
    env: { ...process.env, PYTHONPATH: pythonRoot },
  });
  return probe.status === 0;
}

/**
 * Worker env: inherited PACT_* overrides dropped and ambient CLAUDE_* host
 * identity scrubbed so the fixture's state root and session id are the only
 * ones the hook sees. Dispatch-variety is pinned to deny (G-43).
 */
function workerEnv() {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(
      ([key]) => !key.startsWith('PACT_') && !key.startsWith('CLAUDE_'),
    ),
  );
  env.PYTHONPATH = pythonRoot;
  env.PACT_DISPATCH_VARIETY_MODE = 'deny';
  return env;
}

function makeWorker(stateRoot) {
  return new HarnessWorker({
    python: process.env.PACT_TEST_PYTHON ?? 'python3',
    pluginRoot,
    stateRoot,
    env: workerEnv(),
    timeoutMs: 60000,
  });
}

// The worker binds the hook socket under `<stateRoot>/pact-harness/`, so an
// inherited TMPDIR with a long macOS per-user path overflows AF_UNIX's
// 104-byte sun_path. Pin fixtures to a short root regardless of TMPDIR.
function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin' ? ['/private/tmp', '/tmp'] : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      if (fs.statSync(base).isDirectory()) return fs.mkdtempSync(path.join(base, prefix));
    } catch { /* try the next candidate */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function makeFixture(prefix = 'pact-v499') {
  const stateRoot = shortTempDir(prefix + '-');
  const projectDir = shortTempDir(prefix + '-p-');
  return {
    stateRoot,
    projectDir,
    cleanup() {
      fs.rmSync(stateRoot, { recursive: true, force: true });
      fs.rmSync(projectDir, { recursive: true, force: true });
    },
  };
}

/** Lead-session team config, as DSH persists it (top-level leadSessionId). */
function seedTeamConfig(stateRoot, { teamName = TEAM, leadSessionId = LEAD_UUID } = {}) {
  const dir = path.join(stateRoot, 'teams', teamName);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'config.json'),
    JSON.stringify(
      {
        name: teamName,
        createdAt: 0,
        leadSessionId,
        leadAgentId: 'team-lead',
        members: [
          { name: 'team-lead', agentType: 'pact-orchestrator' },
          { name: OWNER, agentType: 'pact-architect' },
        ],
      },
      null,
      2,
    ),
  );
}

/** Persisted session context at the path the runtime and the bridge derive. */
function writePersistedContext(
  stateRoot,
  projectDir,
  { sessionId = LEAD_UUID, teamName = TEAM } = {},
) {
  const dir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId });
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, 'pact-session-context.json'),
    JSON.stringify(
      {
        team_name: teamName,
        session_id: sessionId,
        project_dir: projectDir,
        plugin_root: pluginRoot,
      },
      null,
      2,
    ),
  );
}

function taskSource(id, overrides = {}) {
  return {
    id,
    subject: TASK_SUBJECT,
    description: 'mirrored board task for the v4.9.9 handoff emit witness',
    status: 'completed',
    owner: OWNER,
    blockedBy: [],
    blocks: [],
    writeScopes: [],
    revision: 4,
    ...overrides,
  };
}

/** Seed one mirrored task through the production writer, never a hand copy. */
function writeMirror(stateRoot, source, metadata) {
  const task = tasks.canonicalTask(source, metadata);
  tasks.writeTaskFile(stateRoot, TEAM, task);
  return tasks.readTaskFile(stateRoot, TEAM, source.id);
}

/** What the bridge hands `events.taskEvent` for a completed revision. */
function completedRevision(id, metadata, overrides = {}) {
  return {
    id,
    subject: TASK_SUBJECT,
    status: 'completed',
    owner: OWNER,
    revision: 4,
    metadata,
    ...overrides,
  };
}

/** A DSH lead Session: `.id` and `.header.cwd` directly. */
function leadSessionFor(projectDir) {
  return { id: LEAD_SESSION, header: { cwd: projectDir } };
}

function readJournal(stateRoot, projectDir, sessionId) {
  const dir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId });
  const file = path.join(dir, 'session-journal.jsonl');
  if (!fs.existsSync(file)) return [];
  return fs
    .readFileSync(file, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => {
      try {
        return JSON.parse(line);
      } catch {
        return null;
      }
    })
    .filter(Boolean);
}

function handoffRows(stateRoot, projectDir, taskId, sessionId = LEAD_UUID) {
  return readJournal(stateRoot, projectDir, sessionId).filter(
    (row) => row.type === 'agent_handoff' && row.task_id === taskId,
  );
}

function markerEntries(stateRoot, teamName = TEAM) {
  const dir = path.join(stateRoot, 'teams', teamName, '.agent_handoff_emitted');
  return fs.existsSync(dir) ? fs.readdirSync(dir).sort() : [];
}

/**
 * Translate one emitted event through the REAL Python adapter, the same way
 * the worker does, so frame assertions are about the hook's actual input.
 */
function adapterFrame(event) {
  const script = [
    'import json, sys',
    'from pact_harness.adapters.dsh import DshAdapter',
    'adapter = DshAdapter()',
    'parsed = adapter.normalize(json.load(sys.stdin))',
    'print(adapter.legacy_stdin(parsed).data.decode())',
  ].join('\n');
  const env = { ...process.env };
  env.PYTHONPATH = [pythonRoot, env.PYTHONPATH].filter(Boolean).join(path.delimiter);
  const child = spawnSync(process.env.PACT_TEST_PYTHON ?? 'python3', ['-c', script], {
    input: JSON.stringify(event),
    encoding: 'utf8',
    env,
  });
  assert.equal(child.status, 0, 'adapter subprocess failed: ' + String(child.stderr));
  return JSON.parse(child.stdout);
}

function fakeCtx(services = {}) {
  const listeners = new Map();
  const warnings = [];
  return {
    warnings,
    emitted: [],
    logger: {
      info() {},
      warn(message) {
        warnings.push(String(message));
      },
      error() {},
    },
    get(name) {
      return services[name];
    },
    on(event, listener) {
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(listener);
      return () => {};
    },
    listenersFor(event) {
      return listeners.get(event) ?? [];
    },
    async emit(event, ...args) {
      this.emitted.push({ event, args });
      const results = [];
      for (const listener of this.listenersFor(event)) results.push(await listener(...args));
      return results;
    },
    effect() {},
    services,
  };
}

const settings = (overrides = {}) => normalizeConfig({ mode: 'shadow', ...overrides });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(predicate, { timeoutMs = 20000, stepMs = 25 } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await predicate()) return true;
    await sleep(stepMs);
  }
  return Boolean(await predicate());
}

const HANDOFF_WARNING = /agent_handoff|G-50|ENVELOPE_REJECTED|task\.completed|late handoff/;

test('a canonical lead-session completion emits one handoff only for the unknown-role actor (C1)', { skip: !engineAvailable() }, async (t) => {
  assert.equal(TEAM, 'session-9e8b24c7');
  const fx = makeFixture('pact-v499');
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());
  t.after(() => fx.cleanup());
  seedTeamConfig(fx.stateRoot);
  writePersistedContext(fx.stateRoot, fx.projectDir, { sessionId: LEAD_UUID });
  writeMirror(fx.stateRoot, taskSource('task-41'), { handoff: HANDOFF });

  const event = events.taskEvent(
    completedRevision('task-41', { handoff: HANDOFF }),
    leadSessionFor(fx.projectDir),
    TEAM,
  );

  // The actor is the system projection: role unknown, no teammate type.
  assert.equal(event.kind, 'task.completed');
  assert.deepEqual(event.actor, { role: 'unknown', name: OWNER });
  assert.equal('type' in event.actor, false, 'the synthesized actor carries no teammate type');
  assert.equal(event.session.id, LEAD_UUID);
  assert.equal(event.session.project_dir, fx.projectDir);
  assert.equal(event.team.name, TEAM);
  assert.equal(event.task.id, 'task-41');
  assert.equal(event.task.owner, OWNER);
  assert.equal(event.task.teammate_name, OWNER);
  assert.equal(event.task.team_name, TEAM);
  assert.equal(event.task.status, 'completed');

  // The real adapter projects the role-unknown actor with NO agent_type key.
  const frame = adapterFrame(event);
  assert.equal(frame.hook_event_name, 'TaskCompleted');
  assert.equal('agent_type' in frame, false, 'the pin adapter omits agent_type for role unknown');
  assert.equal(frame.session_id, LEAD_UUID);
  assert.equal(frame.team_name, TEAM);
  assert.equal(frame.task_id, 'task-41');
  assert.equal(frame.task_owner, OWNER);
  assert.equal(frame.task_status, 'completed');
  assert.equal(frame.teammate_name, OWNER);
  assert.equal(frame.agent_name, OWNER);

  // Pre-C1 control: the exact actor the bridge used to synthesize. On this
  // canonical fixture v4.9.9 must step aside: no row, no marker claimed.
  const oldEvent = {
    ...event,
    id: event.id + '-pre-c1',
    actor: { role: 'teammate', name: OWNER, type: OWNER },
  };
  const oldFrame = adapterFrame(oldEvent);
  assert.equal(oldFrame.agent_type, OWNER, 'the pre-C1 actor projected a teammate agent_type');
  const oldEnvelope = await worker.evaluate(oldEvent);
  assert.match(String(oldEnvelope?.meta?.hook ?? ''), /agent_handoff_emitter/);
  assert.equal(
    handoffRows(fx.stateRoot, fx.projectDir, 'task-41').length,
    0,
    'v4.9.9 steps aside for a canonical typed-teammate frame (the C1 defect witness)',
  );
  assert.deepEqual(markerEntries(fx.stateRoot), [], 'a deferred frame claims no marker');

  // The fixed actor: the vendored hook emits the single row itself.
  const envelope = await worker.evaluate(event);
  assert.match(String(envelope?.meta?.hook ?? ''), /agent_handoff_emitter/);
  const rows = handoffRows(fx.stateRoot, fx.projectDir, 'task-41');
  assert.equal(rows.length, 1, 'exactly one agent_handoff row');
  assert.equal(rows[0].type, 'agent_handoff');
  assert.equal(rows[0].v, 1);
  assert.equal(rows[0].agent, OWNER);
  assert.equal(rows[0].team, TEAM);
  assert.equal(rows[0].task_id, 'task-41');
  assert.equal(rows[0].task_subject, TASK_SUBJECT);
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.equal(markerEntries(fx.stateRoot).length, 1, 'one content-keyed marker claimed');

  // Replay of the identical event: the vendor marker, not bridge memory,
  // keeps the journal at one row.
  const replay = await worker.evaluate(event);
  assert.match(String(replay?.meta?.hook ?? ''), /agent_handoff_emitter/);
  assert.equal(
    handoffRows(fx.stateRoot, fx.projectDir, 'task-41').length,
    1,
    'an identical replay stays at one row',
  );
  assert.equal(markerEntries(fx.stateRoot).length, 1);
});

test('completions without an emittable handoff emit no row and claim no marker', { skip: !engineAvailable() }, async (t) => {
  const fx = makeFixture('pact-v499');
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());
  t.after(() => fx.cleanup());
  seedTeamConfig(fx.stateRoot);
  writePersistedContext(fx.stateRoot, fx.projectDir, { sessionId: LEAD_UUID });

  const cases = [
    { id: 'task-42', label: 'no metadata at all', metadata: {} },
    {
      id: 'task-43',
      label: 'teachback-only task (no handoff key)',
      metadata: {
        teachback_submit: {
          understanding: 'x',
          most_likely_wrong: 'y',
          least_confident_item: 'z',
          first_action: 'read Task B',
          variety_acknowledgment: { rationale_articulates_this_dispatch: 'yes' },
        },
      },
    },
    {
      id: 'task-44',
      label: 'signal task that still carries a handoff',
      metadata: { type: 'algedonic', level: 'halt', category: 'ETHICS', handoff: HANDOFF },
    },
  ];

  for (const entry of cases) {
    writeMirror(fx.stateRoot, taskSource(entry.id), entry.metadata);
    const event = events.taskEvent(
      completedRevision(entry.id, entry.metadata),
      leadSessionFor(fx.projectDir),
      TEAM,
    );
    const envelope = await worker.evaluate(event);
    assert.match(
      String(envelope?.meta?.hook ?? ''),
      /agent_handoff_emitter/,
      entry.label + ': the TaskCompleted hook actually ran',
    );
    assert.equal(
      handoffRows(fx.stateRoot, fx.projectDir, entry.id).length,
      0,
      entry.label + ': no agent_handoff row may be written',
    );
  }
  assert.deepEqual(markerEntries(fx.stateRoot), [], 'no marker is claimed for a suppressed completion');
});

test('the wired bridge turns a host team/task completion into one vendored agent_handoff row', { skip: !engineAvailable() }, async (t) => {
  const fx = makeFixture('pact-v499');
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());
  t.after(() => fx.cleanup());
  seedTeamConfig(fx.stateRoot);
  writePersistedContext(fx.stateRoot, fx.projectDir, { sessionId: LEAD_UUID });
  // The teammate persisted its handoff on the in-flight mirrored task; the
  // host's team/task append is the completion transition.
  writeMirror(
    fx.stateRoot,
    taskSource('task-41', { status: 'in_progress', revision: 4 }),
    { handoff: HANDOFF },
  );

  const calls = [];
  const envelopes = [];
  const ctx = fakeCtx({
    tools: {
      register() {
        return () => {};
      },
    },
  });
  const deps = {
    logger: ctx.logger,
    evaluate: async (event) => {
      calls.push(event);
      const envelope = await worker.evaluate(event);
      envelopes.push(envelope);
      return envelope;
    },
    makeMessage: (text) => ({ role: 'user', content: [{ type: 'text', text }] }),
  };
  wire(ctx, settings({ stateRoot: fx.stateRoot }), deps);

  await ctx.emit('session/event', leadSessionFor(fx.projectDir), {
    type: 'team/task',
    data: {
      version: 2,
      teamId: LEAD_SESSION,
      task: {
        id: 'task-41',
        revision: 5,
        subject: TASK_SUBJECT,
        description: 'example',
        status: 'completed',
        ownerName: OWNER,
        blockedBy: [],
        writeScopes: [],
      },
    },
  });

  assert.equal(
    await waitFor(() => calls.length >= 1, { timeoutMs: 3000 }),
    true,
    'the completed transition dispatched one task.completed event',
  );
  assert.equal(calls.length, 1);
  assert.equal(
    await waitFor(() => envelopes.length >= 1),
    true,
    'the real worker evaluated the dispatched event',
  );
  // A retry would be dispatched synchronously once the first evaluation
  // settles, so a short settle after the envelope catches one.
  await sleep(200);
  assert.equal(calls.length, 1, 'the verified emit was never re-dispatched');

  const rows = handoffRows(fx.stateRoot, fx.projectDir, 'task-41');
  assert.equal(rows.length, 1, 'exactly one row on the lead-session journal');
  assert.equal(rows[0].agent, OWNER);
  assert.equal(rows[0].team, TEAM);
  assert.equal(rows[0].task_subject, TASK_SUBJECT);
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.equal(markerEntries(fx.stateRoot).length, 1);

  assert.equal(envelopes.length, 1);
  assert.match(String(envelopes[0]?.meta?.hook ?? ''), /agent_handoff_emitter/);
  assert.deepEqual(
    ctx.warnings.filter((message) => HANDOFF_WARNING.test(message)),
    [],
    'no retry or envelope warning was raised',
  );

  const sent = calls[0];
  assert.equal(sent.kind, 'task.completed');
  assert.deepEqual(sent.actor, { role: 'unknown', name: OWNER });
  assert.equal('type' in sent.actor, false);
  assert.equal(sent.session.id, LEAD_UUID);
  assert.equal(sent.session.project_dir, fx.projectDir);
  assert.equal(sent.team.name, TEAM);
  assert.equal(sent.task.id, 'task-41');
  assert.equal(sent.task.owner, OWNER);
  assert.equal(sent.task.teammate_name, OWNER);
  assert.equal(sent.task.team_name, TEAM);
  assert.equal(sent.task.status, 'completed');

  const mirror = tasks.readTaskFile(fx.stateRoot, TEAM, 'task-41');
  assert.equal(mirror.status, 'completed');
  assert.deepEqual(mirror.metadata.handoff, HANDOFF);
});

test('a late handoff stored on an already-completed task is dispatched once and re-emitted only when revised', { skip: !engineAvailable() }, async (t) => {
  const fx = makeFixture('pact-v499');
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());
  t.after(() => fx.cleanup());
  seedTeamConfig(fx.stateRoot);
  writePersistedContext(fx.stateRoot, fx.projectDir, { sessionId: LEAD_UUID });
  // The task is already completed with no handoff: the teammate stored the
  // handoff after the completion transition claimed the mirror.
  writeMirror(fx.stateRoot, taskSource('task-46', { status: 'completed', revision: 4 }), {});

  const registered = [];
  const leadRoot = { name: 'lead', session: leadSessionFor(fx.projectDir), inject() {} };
  const childCaller = {
    name: OWNER,
    session: { id: CHILD_SESSION, header: { cwd: fx.projectDir, origin: 'subagent' } },
    inject() {},
  };
  const ctx = fakeCtx({
    tools: {
      register(definition) {
        registered.push(definition);
        return () => {};
      },
    },
    subagents: {
      rootOf(agent) {
        return agent === childCaller ? leadRoot : agent;
      },
    },
  });
  const calls = [];
  const envelopes = [];
  const deps = {
    logger: ctx.logger,
    evaluate: async (event) => {
      calls.push(event);
      const envelope = await worker.evaluate(event);
      envelopes.push(envelope);
      return envelope;
    },
  };
  assert.equal(registerPactTaskMetadata(ctx, settings({ stateRoot: fx.stateRoot }), ctx.logger, deps), 1);
  const definition = registered.find((entry) => entry.name === 'pact_task_metadata');
  assert.ok(definition, 'pact_task_metadata was registered');

  // First late handoff: awaited by the tool, verified, one row.
  const first = await definition.execute(
    { task_id: 'task-46', metadata: { handoff: HANDOFF } },
    { agent: childCaller },
  );
  assert.equal(first.task_id, 'task-46');
  assert.deepEqual(first.metadata_keys, ['handoff']);
  assert.equal(typeof first.revision, 'number');
  assert.equal(calls.length, 1, 'the late handoff dispatched on the task.completed event');
  assert.equal(envelopes.length, 1);
  assert.match(String(envelopes[0]?.meta?.hook ?? ''), /agent_handoff_emitter/);
  assert.equal(calls[0].kind, 'task.completed');
  assert.deepEqual(calls[0].actor, { role: 'unknown', name: OWNER });
  assert.equal('type' in calls[0].actor, false);
  assert.equal(calls[0].session.id, LEAD_UUID);
  assert.equal(calls[0].team.name, TEAM);
  assert.equal(calls[0].task.id, 'task-46');
  assert.equal(calls[0].task.owner, OWNER);
  assert.equal(calls[0].task.team_name, TEAM);
  assert.equal(calls[0].task.teammate_name, OWNER);
  let rows = handoffRows(fx.stateRoot, fx.projectDir, 'task-46');
  assert.equal(rows.length, 1);
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.equal(rows[0].agent, OWNER);
  assert.equal(rows[0].team, TEAM);
  assert.equal(markerEntries(fx.stateRoot).length, 1);

  // Identical rewrite: the bridge's content gate stays silent and the marker
  // count is untouched -- no duplicate row and no second dispatch.
  const same = await definition.execute(
    { task_id: 'task-46', metadata: { handoff: HANDOFF } },
    { agent: childCaller },
  );
  assert.deepEqual(same.metadata_keys, ['handoff']);
  assert.equal(same.task_id, 'task-46');
  assert.equal(calls.length, 1, 'an identical handoff write does not re-dispatch');
  assert.equal(envelopes.length, 1);
  assert.equal(handoffRows(fx.stateRoot, fx.projectDir, 'task-46').length, 1);
  assert.equal(markerEntries(fx.stateRoot).length, 1);

  // Revised content: a new content key re-emits exactly one more row.
  const revisedResult = await definition.execute(
    { task_id: 'task-46', metadata: { handoff: REVISED_HANDOFF } },
    { agent: childCaller },
  );
  assert.deepEqual(revisedResult.metadata_keys, ['handoff']);
  assert.equal(calls.length, 2, 'a revised handoff dispatches again');
  assert.equal(envelopes.length, 2);
  assert.match(String(envelopes[1]?.meta?.hook ?? ''), /agent_handoff_emitter/);
  rows = handoffRows(fx.stateRoot, fx.projectDir, 'task-46');
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.deepEqual(rows[1].handoff, REVISED_HANDOFF);
  assert.equal(markerEntries(fx.stateRoot).length, 2, 'one marker per distinct handoff content');

  const mirror = tasks.readTaskFile(fx.stateRoot, TEAM, 'task-46');
  assert.equal(mirror.status, 'completed');
  assert.deepEqual(mirror.metadata.handoff, REVISED_HANDOFF);
  assert.deepEqual(
    ctx.warnings.filter((message) => HANDOFF_WARNING.test(message)),
    [],
    'no retry, envelope, or late-handoff warning was raised',
  );
});

test('G-50: a first fire deferred before the context persisted converges to one row on the single retry', { skip: !engineAvailable() }, async (t) => {
  const fx = makeFixture('pact-v499');
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());
  t.after(() => fx.cleanup());
  seedTeamConfig(fx.stateRoot);
  // No persisted context yet: the first TaskCompleted fire is suppressed by
  // the vendored writability gate without claiming a marker.
  writeMirror(fx.stateRoot, taskSource('task-47'), { handoff: HANDOFF });

  const event = events.taskEvent(
    completedRevision('task-47', { handoff: HANDOFF }),
    leadSessionFor(fx.projectDir),
    TEAM,
  );
  const warnings = [];
  const logger = { warn: (message) => warnings.push(String(message)) };
  const calls = [];
  const dispatch = async (payload) => {
    calls.push(payload);
    const envelope = await worker.evaluate(payload);
    if (calls.length === 1) {
      assert.equal(
        handoffRows(fx.stateRoot, fx.projectDir, 'task-47').length,
        0,
        'the unpersisted-context fire defers without a row',
      );
      assert.deepEqual(markerEntries(fx.stateRoot), [], 'the deferred fire claims no marker');
      // SessionStart persists the context after the suppressed fire and
      // before the bridge's guard-checked retry.
      writePersistedContext(fx.stateRoot, fx.projectDir, { sessionId: LEAD_UUID });
    }
    return envelope;
  };

  const result = await handoff.dispatchVerified({
    dispatch,
    stateRoot: fx.stateRoot,
    event,
    taskId: 'task-47',
    logger,
    waitMs: 2000,
    stepMs: 25,
  });

  assert.equal(calls.length, 2, 'the deferred fire plus exactly one retry');
  assert.equal(result.emitted, true);
  assert.equal(result.retried, true);
  assert.equal(result.declared, null);
  assert.equal(result.verified, true);
  assert.deepEqual(warnings, [], 'the retry converged without declaring a suppression');
  const rows = handoffRows(fx.stateRoot, fx.projectDir, 'task-47');
  assert.equal(rows.length, 1, 'exactly one handoff row across both fires');
  assert.equal(rows[0].agent, OWNER);
  assert.equal(rows[0].team, TEAM);
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.equal(markerEntries(fx.stateRoot).length, 1);
});

test('G-50: with the context never persisted the bridge declares context-unpersisted and never retries blindly', { skip: !engineAvailable() }, async (t) => {
  const fx = makeFixture('pact-v499');
  const worker = makeWorker(fx.stateRoot);
  t.after(() => worker.stop());
  t.after(() => fx.cleanup());
  seedTeamConfig(fx.stateRoot);
  // The context is never written in this fixture.
  writeMirror(fx.stateRoot, taskSource('task-48'), { handoff: HANDOFF });

  const event = events.taskEvent(
    completedRevision('task-48', { handoff: HANDOFF }),
    leadSessionFor(fx.projectDir),
    TEAM,
  );
  const calls = [];
  const envelopes = [];
  const warnings = [];
  const logger = { warn: (message) => warnings.push(String(message)) };
  const dispatch = async (payload) => {
    calls.push(payload);
    const envelope = await worker.evaluate(payload);
    envelopes.push(envelope);
    return envelope;
  };

  const result = await handoff.dispatchVerified({
    dispatch,
    stateRoot: fx.stateRoot,
    event,
    taskId: 'task-48',
    logger,
    waitMs: 120,
    stepMs: 30,
  });

  assert.equal(calls.length, 1, 'the guard refuses a blind retry');
  assert.equal(result.emitted, false);
  assert.equal(result.retried, false);
  assert.equal(result.declared, 'context-unpersisted');
  assert.equal(result.verified, true);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /context-unpersisted/);
  assert.match(warnings[0], /task-48/);
  assert.match(String(envelopes[0]?.meta?.hook ?? ''), /agent_handoff_emitter/);
  assert.equal(handoffRows(fx.stateRoot, fx.projectDir, 'task-48').length, 0);
  assert.deepEqual(markerEntries(fx.stateRoot), [], 'no marker survives the deferred fire');
});
