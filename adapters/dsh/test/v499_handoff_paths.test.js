/**
 * U4 (D-03, D-16, D-13 observation): the v4.9.9 agent-handoff paths driven
 * through the real DSH HarnessWorker and the real vendored hooks.
 *
 * Measured through real journal rows:
 * - A lead PostToolUse TaskUpdate completion with a handoff already on the
 *   task emits exactly one `agent_handoff` row through the task_lifecycle_gate
 *   route, and an identical replay adds none.
 * - The late pact_task_metadata handoff write on a completed task is the
 *   backstop: one row, identical rewrite suppressed by content key, revised
 *   content adds a second row while the old marker stays.
 * - The bridge's TaskCompleted dispatch (task.completed -> agent_handoff_emitter)
 *   and the gate tool.post route deduplicate to one row in BOTH arrival orders.
 * - D-13 observation: with no persisted session context the real hook defers
 *   emission, the envelope stays silent with no warnings field, no row lands,
 *   and the pinned failure log records classification handoff_emit_deferred.
 *
 * The journal rows carry no `source` field; the emitting route is visible in
 * each envelope's meta.hook and in the emitted marker's occupant/content keys.
 * All state lives under isolated temp roots; the operator's ~/.pact is never
 * addressed.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { HarnessWorker } from '../lib/worker.js';
import * as events from '../lib/events.js';
import * as handoff from '../lib/handoff.js';
import * as tasks from '../lib/tasks.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, '..', '..', '..');
const pluginRoot = path.join(repoRoot, 'vendor', 'pact-plugin', 'pact-plugin');
const pythonRoot = path.join(repoRoot, 'python', 'src');
const TEST_PYTHON = process.env.PACT_TEST_PYTHON ?? 'python3';

const LEAD_UUID = '9e8b24c7-a5c7-4472-be0d-9425427509d7';
const TEAM = events.teamNameForSession(LEAD_UUID);
const OWNER = 'architect';
const TASK_SUBJECT = 'CODE: hand off through the vendored v4.9.9 emitter';

const HANDOFF = {
  produced: 'p',
  decisions: 'd',
  reasoning_chain: 'r',
  uncertainty: 'u',
  integration: 'i',
  open_questions: 'None.',
};
const REVISED = { ...HANDOFF, uncertainty: '[MEDIUM] revised' };

// Measured occupant/content marker keys for OWNER + TASK_SUBJECT above and the
// canonical JSON of HANDOFF / REVISED (pinned shared/agent_handoff_marker.py).
const OCCUPANT_KEY = 'bf61974da2e413d9';
const HANDOFF_KEY = '8ba3f877';
const REVISED_KEY = '31a1a00f';

// The exact journal row key set measured from the pinned v4.9.9 emitter:
// there is NO `source` field on the row.
const ROW_KEYS = ['agent', 'handoff', 'task_id', 'task_subject', 'team', 'ts', 'type', 'v'];

function shortTempDir(prefix) {
  const candidates = process.platform === 'darwin' ? ['/private/tmp', '/tmp'] : ['/tmp', '/private/tmp'];
  for (const base of candidates) {
    try {
      if (fs.statSync(base).isDirectory()) return fs.mkdtempSync(path.join(base, prefix));
    } catch { /* try the next candidate */ }
  }
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function baseEnv(home) {
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([key]) => !key.startsWith('PACT_') && !key.startsWith('CLAUDE_')),
  );
  env.HOME = home;
  env.PYTHONPATH = pythonRoot;
  env.PYTHONDONTWRITEBYTECODE = '1';
  env.PACT_DISPATCH_VARIETY_MODE = 'deny';
  return env;
}

function taskView(id, revision, status) {
  return {
    id, revision, subject: TASK_SUBJECT, description: 'd', status,
    blockedBy: [], writeScopes: [], ready: false, writeScopeWarnings: [], owner: OWNER,
  };
}

/**
 * Isolated team/session state for real workers. The persisted session context
 * is what the pinned handoff emitter resolves its team and journal directory
 * from; the bridge normally writes it at session start.
 */
function fixture(t) {
  const root = shortTempDir('pact-v499-ho-');
  const stateRoot = path.join(root, 'state');
  const projectDir = path.join(root, 'project');
  const home = path.join(root, 'home');
  fs.mkdirSync(stateRoot, { recursive: true });
  fs.mkdirSync(projectDir, { recursive: true });
  fs.mkdirSync(home, { recursive: true });

  const teamDir = path.join(stateRoot, 'teams', TEAM);
  fs.mkdirSync(teamDir, { recursive: true });
  fs.writeFileSync(path.join(teamDir, 'config.json'), JSON.stringify({
    name: TEAM,
    createdAt: 0,
    leadSessionId: LEAD_UUID,
    leadAgentId: 'team-lead',
    members: [
      { name: 'team-lead', agentType: 'pact-orchestrator' },
      { name: OWNER, agentType: 'pact-architect' },
    ],
  }));

  const sessionDir = handoff.sessionDirFor({ stateRoot, projectDir, sessionId: LEAD_UUID });
  fs.mkdirSync(sessionDir, { recursive: true });
  const contextFile = path.join(sessionDir, 'pact-session-context.json');
  fs.writeFileSync(contextFile, JSON.stringify({
    team_name: TEAM, session_id: LEAD_UUID, project_dir: projectDir, plugin_root: pluginRoot,
  }));

  const env = baseEnv(home);
  const fx = {
    root, stateRoot, projectDir, home, env, teamDir, sessionDir, contextFile,
    markerDir: path.join(teamDir, '.agent_handoff_emitted'),
    workers: [],
  };
  fx.newWorker = () => {
    const worker = new HarnessWorker({
      python: TEST_PYTHON, pluginRoot, stateRoot, env, timeoutMs: 60000,
    });
    fx.workers.push(worker);
    return worker;
  };
  fx.worker = fx.newWorker();

  fx.writeMirror = (id, overrides, metadata) => {
    const src = {
      id, subject: TASK_SUBJECT, description: 'd', status: 'completed', owner: OWNER,
      blockedBy: [], blocks: [], writeScopes: [], revision: 4, ...overrides,
    };
    const task = tasks.canonicalTask(src, metadata);
    tasks.writeTaskFile(stateRoot, TEAM, task);
    return tasks.readTaskFile(stateRoot, TEAM, id);
  };
  fx.readJournal = () => {
    const file = path.join(sessionDir, 'session-journal.jsonl');
    if (!fs.existsSync(file)) return [];
    return fs.readFileSync(file, 'utf8').split('\n').filter(Boolean).map((line) => JSON.parse(line));
  };
  fx.rowsFor = (id) => fx.readJournal().filter((row) => row.type === 'agent_handoff' && row.task_id === id);
  fx.markers = () => (fs.existsSync(fx.markerDir) ? fs.readdirSync(fx.markerDir).sort() : []);
  fx.leadAgent = {
    session: { id: 'session-' + LEAD_UUID, header: { cwd: projectDir } },
    name: 'lead',
    inject() {},
  };
  fx.leadSession = { id: 'session-' + LEAD_UUID, header: { cwd: projectDir } };
  fx.completeExec = (id, callId) => ({
    name: 'team_task_update',
    arguments: { task_id: id, expected_revision: 4, action: 'complete' },
    callId,
    agent: fx.leadAgent,
  });

  t.after(async () => {
    for (const worker of fx.workers) {
      try { await worker.stop(); } catch { /* already stopped */ }
    }
    fs.rmSync(root, { recursive: true, force: true });
  });
  return fx;
}

function assertOneRow(row, id) {
  assert.deepEqual(Object.keys(row).sort(), ROW_KEYS,
    'agent_handoff row keys are the measured pinned set; there is no source field');
  assert.equal('source' in row, false, 'the pinned row carries no source key');
  assert.equal(row.v, 1);
  assert.equal(row.type, 'agent_handoff');
  assert.equal(row.agent, OWNER);
  assert.equal(row.task_id, id);
  assert.equal(row.task_subject, TASK_SUBJECT);
  assert.equal(row.team, TEAM);
  assert.match(row.ts, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
}

function assertSilentGate(envelope, hook, eventKind) {
  assert.equal(envelope.v, 1);
  assert.deepEqual(envelope.directives, [{ kind: 'silent' }]);
  assert.equal(envelope.meta.hook, hook);
  assert.equal(envelope.meta.event, eventKind);
  assert.equal(envelope.meta.adapter, 'dsh');
}

test('lead TaskUpdate completion emits exactly one agent_handoff row via task_lifecycle_gate; an identical replay adds none (D-03/D-16)', async (t) => {
  const fx = fixture(t);
  fx.writeMirror('101', { status: 'completed', revision: 5 }, { handoff: HANDOFF });

  const exec = fx.completeExec('101', 'call-a1');
  const event = events.toolEvent('tool.post', exec, {}, { isError: false, value: taskView('101', 5, 'completed') });
  assert.equal(event.kind, 'tool.post');
  assert.equal(event.tool.canonical, 'TaskUpdate');
  assert.equal(event.tool.native, 'team_task_update');
  assert.equal(event.tool.input.taskId, '101');
  assert.equal(event.tool.input.status, 'completed');

  const envelope = await fx.worker.evaluate(event);
  assertSilentGate(envelope, 'task_lifecycle_gate', 'tool.post');

  const rows = fx.rowsFor('101');
  assert.equal(rows.length, 1, 'the gate completion route emitted one row');
  assertOneRow(rows[0], '101');
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.deepEqual(fx.markers(), ['101-' + OCCUPANT_KEY + '-' + HANDOFF_KEY],
    'the emitted marker keys on occupant hash plus canonical handoff content hash');

  // Identical replay of the same PostToolUse completion adds nothing.
  const replay = await fx.worker.evaluate(event);
  assertSilentGate(replay, 'task_lifecycle_gate', 'tool.post');
  assert.equal(fx.rowsFor('101').length, 1, 'identical replay is suppressed');
  assert.deepEqual(fx.markers(), ['101-' + OCCUPANT_KEY + '-' + HANDOFF_KEY]);
});

test('late pact_task_metadata handoff is a backstop; identical content is suppressed and revised content adds one row (D-16)', async (t) => {
  const fx = fixture(t);
  // Task completed without a handoff on the task file when the completion
  // was observed; the handoff arrives afterwards via pact_task_metadata.
  fx.writeMirror('102', { status: 'completed', revision: 5 }, {});

  const metaExec = (handoffValue, callId) => ({
    name: 'pact_task_metadata',
    arguments: { task_id: '102', metadata: { handoff: handoffValue } },
    callId,
    agent: fx.leadAgent,
  });
  const backstop = events.toolEvent(
    'tool.post',
    metaExec(HANDOFF, 'call-b1'),
    {},
    { isError: false, value: { task_id: '102', revision: 6, metadata_keys: ['handoff'] } },
  );
  assert.equal(backstop.tool.canonical, 'TaskUpdate');
  assert.equal(backstop.tool.native, 'pact_task_metadata');
  assert.equal(backstop.tool.input.taskId, '102');
  assert.deepEqual(backstop.tool.input.metadata, { handoff: HANDOFF });

  const firstEnvelope = await fx.worker.evaluate(backstop);
  assertSilentGate(firstEnvelope, 'task_lifecycle_gate', 'tool.post');
  let rows = fx.rowsFor('102');
  assert.equal(rows.length, 1, 'post-completion metadata write is emitted by the gate backstop');
  assertOneRow(rows[0], '102');
  assert.deepEqual(rows[0].handoff, HANDOFF);
  assert.deepEqual(fx.markers(), ['102-' + OCCUPANT_KEY + '-' + HANDOFF_KEY]);

  // Same content under a fresh call id: the content key suppresses the rewrite.
  const identicalRewrite = events.toolEvent(
    'tool.post',
    metaExec(HANDOFF, 'call-b1-again'),
    {},
    { isError: false, value: { task_id: '102', revision: 6, metadata_keys: ['handoff'] } },
  );
  const rewriteEnvelope = await fx.worker.evaluate(identicalRewrite);
  assertSilentGate(rewriteEnvelope, 'task_lifecycle_gate', 'tool.post');
  rows = fx.rowsFor('102');
  assert.equal(rows.length, 1, 'identical handoff content is suppressed by content key, not by call id');
  assert.deepEqual(fx.markers(), ['102-' + OCCUPANT_KEY + '-' + HANDOFF_KEY]);

  // Revised content: the task file now carries REVISED; a new row lands and a
  // second marker with a distinct content key sits beside the old one.
  fx.writeMirror('102', { status: 'completed', revision: 6 }, { handoff: REVISED });
  const revisedEvent = events.toolEvent(
    'tool.post',
    metaExec(REVISED, 'call-b2'),
    {},
    { isError: false, value: { task_id: '102', revision: 7, metadata_keys: ['handoff'] } },
  );
  const revisedEnvelope = await fx.worker.evaluate(revisedEvent);
  assertSilentGate(revisedEnvelope, 'task_lifecycle_gate', 'tool.post');
  rows = fx.rowsFor('102');
  assert.equal(rows.length, 2, 'revised handoff content adds exactly one row');
  assert.deepEqual(rows.map((row) => row.handoff), [HANDOFF, REVISED]);
  for (const row of rows) {
    assertOneRow(row, '102');
    assert.equal('source' in row, false);
  }
  assert.notEqual(HANDOFF_KEY, REVISED_KEY);
  assert.deepEqual(fx.markers(), [
    '102-' + OCCUPANT_KEY + '-' + REVISED_KEY,
    '102-' + OCCUPANT_KEY + '-' + HANDOFF_KEY,
  ].sort(), 'old and revised content markers coexist; the occupant key is unchanged');
});

test('bridge TaskCompleted and the lead gate route deduplicate to one row in both arrival orders (D-03)', async (t) => {
  const fx = fixture(t);

  // Order 1: bridge task.completed arrives first, then the lead tool.post.
  const mirrorA = fx.writeMirror('201', { status: 'completed', revision: 5 }, { handoff: HANDOFF });
  const bridgeFirst = events.taskEvent(mirrorA, fx.leadSession, TEAM);
  assert.equal(bridgeFirst.kind, 'task.completed');
  assert.equal(bridgeFirst.actor.name, OWNER);
  const bridgeEnvelopeA = await fx.worker.evaluate(bridgeFirst);
  assertSilentGate(bridgeEnvelopeA, 'agent_handoff_emitter', 'task.completed');
  assert.equal(fx.rowsFor('201').length, 1, 'bridge TaskCompleted emits the first row');
  assertOneRow(fx.rowsFor('201')[0], '201');

  const gateA = events.toolEvent(
    'tool.post', fx.completeExec('201', 'call-o1'), {},
    { isError: false, value: taskView('201', 5, 'completed') },
  );
  const gateEnvelopeA = await fx.worker.evaluate(gateA);
  assertSilentGate(gateEnvelopeA, 'task_lifecycle_gate', 'tool.post');
  assert.equal(fx.rowsFor('201').length, 1, 'the later gate route adds no duplicate');

  // Order 2: gate tool.post arrives first, then the bridge task.completed.
  const mirrorB = fx.writeMirror('202', { status: 'completed', revision: 5 }, { handoff: HANDOFF });
  const gateB = events.toolEvent(
    'tool.post', fx.completeExec('202', 'call-o2'), {},
    { isError: false, value: taskView('202', 5, 'completed') },
  );
  const gateEnvelopeB = await fx.worker.evaluate(gateB);
  assertSilentGate(gateEnvelopeB, 'task_lifecycle_gate', 'tool.post');
  assert.equal(fx.rowsFor('202').length, 1, 'gate completion emits the first row');

  const bridgeSecond = events.taskEvent(mirrorB, fx.leadSession, TEAM);
  const bridgeEnvelopeB = await fx.worker.evaluate(bridgeSecond);
  assertSilentGate(bridgeEnvelopeB, 'agent_handoff_emitter', 'task.completed');
  assert.equal(fx.rowsFor('202').length, 1, 'the later bridge TaskCompleted adds no duplicate');

  // Exactly one row per task, one marker per task, and both hooks reported.
  const allRows = fx.readJournal().filter((row) => row.type === 'agent_handoff');
  assert.deepEqual(allRows.map((row) => row.task_id).sort(), ['201', '202']);
  for (const row of allRows) assertOneRow(row, row.task_id);
  assert.deepEqual(fx.markers(), [
    '201-' + OCCUPANT_KEY + '-' + HANDOFF_KEY,
    '202-' + OCCUPANT_KEY + '-' + HANDOFF_KEY,
  ]);
});

test('D-13 observation: a context-missing lead completion stays silent, writes no row, and records the pinned handoff_emit_deferred failure (D-13)', async (t) => {
  const fx = fixture(t);
  await fx.worker.stop();
  fs.rmSync(fx.contextFile, { force: true });

  // Fresh worker process: pact_context caches its first resolution per process.
  const worker2 = fx.newWorker();
  fx.writeMirror('203', { status: 'completed', revision: 5 }, { handoff: HANDOFF });
  const event = events.toolEvent(
    'tool.post', fx.completeExec('203', 'call-d13'), {},
    { isError: false, value: taskView('203', 5, 'completed') },
  );
  const envelope = await worker2.evaluate(event);

  assert.equal(envelope.v, 1);
  assert.deepEqual(envelope.directives, [{ kind: 'silent' }]);
  assert.equal(envelope.meta.hook, 'task_lifecycle_gate');
  assert.equal(envelope.meta.event, 'tool.post');
  assert.equal('warnings' in envelope, false, 'the deferral surfaces nothing in the envelope warnings field');
  assert.equal(fx.rowsFor('203').length, 0, 'no journal row is fabricated without a resolvable session context');
  assert.equal(fs.existsSync(fx.markerDir), false, 'no emitted marker is left without a row');

  const failureLog = path.join(fx.stateRoot, 'pact-sessions', '_session_init_failures.log');
  assert.equal(fs.existsSync(failureLog), true, 'the deferral is recorded in the pinned failure log');
  const entries = fs.readFileSync(failureLog, 'utf8').split('\n').filter(Boolean).map((line) => JSON.parse(line));
  assert.equal(entries.length, 1);
  const entry = entries[0];
  assert.deepEqual(Object.keys(entry).sort(), ['classification', 'cwd', 'dedupe_key', 'error', 'source', 'ts']);
  assert.equal(entry.classification, 'handoff_emit_deferred');
  assert.equal(entry.error,
    'PACT handoff emit deferred: reason=session_context_missing frame=lead source=task_lifecycle_gate task_id=203');
  assert.equal(entry.cwd, fx.projectDir);
  assert.equal(entry.source, null);
  assert.match(entry.dedupe_key, /^[0-9a-f]{64}$/);
  assert.match(entry.ts, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
});
